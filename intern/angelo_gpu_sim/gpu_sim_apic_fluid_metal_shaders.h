/* SPDX-FileCopyrightText: 2026 espresso-pour-sim contributors (MIT reference math)
 * SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later
 *
 * Embedded Metal Shading Language (MSL) compute kernels for Angelo v4.1.0:
 *  - Sparse 8x8x8-Tiled APIC Liquid (P2G, forces/foam, viscosity, blur/curvature,
 *    Ghost-Fluid Capillary Pressure MGPCG, velocity extrapolation, RK2 G2P advection)
 *  - Dense 3D BFECC/MacCormack Steam & Smoke (liquid-surface wisps, curl noise,
 *    vorticity confinement, stream entrainment, Neumann Jacobi projection, BFECC clamp)
 */

#pragma once

static const char *const kAngeloApicFluidMSL = R"MSL(
#include <metal_stdlib>
using namespace metal;

constant int kTileSide = 8;
constant int kTileCells = 512;

struct ApicGpuParams {
  int nx, ny, nz;
  int bx, by, bz;
  int active_tiles;
  int count;
  int particles_per_cell;
  int has_solid;
  int spout_on;
  int rb_color;
  float dx;
  float inv_dx;
  float dt;
  float dmin_x, dmin_y, dmin_z;
  float dmax_x, dmax_y, dmax_z;
  float gx, gy, gz;
  float rest_density;
  float surface_tension;
  float sigma_coeff;
  float nu;
  float foam_nu;
  float foam_drag_lin;
  float foam_drag_quad;
  float foam_reach;
  float foam_ramp;
  float pool_z;
  float vol_k;
  float inflow_x, inflow_y, inflow_z;
  float inflow_r;
  float inflow_vx, inflow_vy, inflow_vz;
  float pcg_tol;
  float _pad0;
};

struct ApicPcgState {
  float rz;
  float dAp;
  float alpha;
  float beta;
  float r0_inf;
  float r_inf;
  float max_div;
  float max_speed2;
  int converged;
  int iters;
  int total_iters;
  int num_groups;
  uint collider_hits;
  uint _pad[3];
};

struct SteamGpuParams {
  int nx, ny, nz;
  int emitter_kind;
  int stream_active;
  int is_fire;
  int seed;
  int use_bfecc;
  float dx;
  float inv_dx;
  float dt;
  float sim_time;
  float dmin_x, dmin_y, dmin_z;
  float buoyancy;
  float vorticity;
  float curl_strength;
  float fuel_rate;
  float decay_d;
  float decay_t;
  float decay_f;
  float drift_x, drift_y, drift_z;
  float em_x, em_y, em_z;
  float em_r;
  float emit_dens;
  float emit_temp;
  float st_x, st_y;
  float st_r;
  float st_vz;
  float liq_z;
};

inline void atomic_add_f32(device atomic_uint *addr, float val) {
  if (val == 0.0f || !isfinite(val)) return;
  uint expected = atomic_load_explicit(addr, memory_order_relaxed);
  while (true) {
    float next_f = as_type<float>(expected) + val;
    if (!isfinite(next_f)) return;
    uint next_u = as_type<uint>(next_f);
    if (atomic_compare_exchange_weak_explicit(addr, &expected, next_u,
                                              memory_order_relaxed, memory_order_relaxed)) {
      return;
    }
  }
}

inline float ss_f(float a, float b, float x) {
  if (fabs(b - a) < 1e-12f) return x >= b ? 1.0f : 0.0f;
  float t = clamp((x - a) / (b - a), 0.0f, 1.0f);
  return t * t * (3.0f - 2.0f * t);
}

inline int cell_slot_gpu(constant ApicGpuParams &P, device const int *tile_map, int i, int j, int k) {
  if (i < 0 || j < 0 || k < 0 || i >= P.nx || j >= P.ny || k >= P.nz) return -1;
  int tx = i >> 3, ty = j >> 3, tz = k >> 3;
  int tid = tile_map[(tz * P.by + ty) * P.bx + tx];
  if (tid < 0) return -1;
  int local = ((k & 7) << 6) | ((j & 7) << 3) | (i & 7);
  return tid * kTileCells + local;
}

inline float solid_open_gpu(constant ApicGpuParams &P, device const float *solid_open, int i, int j, int k) {
  if (!P.has_solid) return 1.0f;
  if (i < 0 || j < 0 || k < 0 || i >= P.nx || j >= P.ny || k >= P.nz) return 0.0f;
  return solid_open[(k * P.ny + j) * P.nx + i];
}

/* ==================== SPARSE APIC KERNELS ==================== */

kernel void k_apic_mark_tiles(
    device const float *pos [[buffer(0)]],
    device atomic_uint *mark_buf [[buffer(1)]],
    constant ApicGpuParams &P [[buffer(2)]],
    uint gid [[thread_position_in_grid]])
{
  int p = int(gid);
  if (p >= P.count) return;
  float px = pos[p * 3 + 0];
  float py = pos[p * 3 + 1];
  float pz = pos[p * 3 + 2];
  if (!isfinite(px) || !isfinite(py) || !isfinite(pz)) return;
  float inv_tile = P.inv_dx * 0.125f;
  int tx = clamp(int(floor((px - P.dmin_x) * inv_tile)), 0, P.bx - 1);
  int ty = clamp(int(floor((py - P.dmin_y) * inv_tile)), 0, P.by - 1);
  int tz = clamp(int(floor((pz - P.dmin_z) * inv_tile)), 0, P.bz - 1);
  for (int dz = -1; dz <= 1; ++dz) {
    int nz = tz + dz;
    if (nz < 0 || nz >= P.bz) continue;
    for (int dy = -1; dy <= 1; ++dy) {
      int ny = ty + dy;
      if (ny < 0 || ny >= P.by) continue;
      for (int dx_ = -1; dx_ <= 1; ++dx_) {
        int nx_ = tx + dx_;
        if (nx_ < 0 || nx_ >= P.bx) continue;
        int idx = (nz * P.by + ny) * P.bx + nx_;
        atomic_store_explicit(&mark_buf[idx], 1u, memory_order_relaxed);
      }
    }
  }
}

kernel void k_apic_zero_tiles(
    device float *u [[buffer(0)]],
    device float *v [[buffer(1)]],
    device float *w [[buffer(2)]],
    device float *uw [[buffer(3)]],
    device float *vw [[buffer(4)]],
    device float *ww [[buffer(5)]],
    device float *rho [[buffer(6)]],
    device float *age_g [[buffer(7)]],
    constant ApicGpuParams &P [[buffer(8)]],
    uint gid [[thread_position_in_grid]])
{
  int n = P.active_tiles * kTileCells;
  if (int(gid) >= n) return;
  u[gid] = 0.0f; v[gid] = 0.0f; w[gid] = 0.0f;
  uw[gid] = 0.0f; vw[gid] = 0.0f; ww[gid] = 0.0f;
  rho[gid] = 0.0f; age_g[gid] = 0.0f;
}

kernel void k_apic_p2g(
    device const float *pos [[buffer(0)]],
    device const float *vel [[buffer(1)]],
    device const float *C [[buffer(2)]],
    device const float *age [[buffer(3)]],
    device const int *tile_map [[buffer(4)]],
    device atomic_uint *u [[buffer(5)]],
    device atomic_uint *v [[buffer(6)]],
    device atomic_uint *w [[buffer(7)]],
    device atomic_uint *uw [[buffer(8)]],
    device atomic_uint *vw [[buffer(9)]],
    device atomic_uint *ww [[buffer(10)]],
    device atomic_uint *rho [[buffer(11)]],
    device atomic_uint *age_g [[buffer(12)]],
    constant ApicGpuParams &P [[buffer(13)]],
    uint gid [[thread_position_in_grid]])
{
  int p = int(gid);
  if (p >= P.count) return;
  float px_c = (pos[p * 3 + 0] - P.dmin_x) * P.inv_dx;
  float py_c = (pos[p * 3 + 1] - P.dmin_y) * P.inv_dx;
  float pz_c = (pos[p * 3 + 2] - P.dmin_z) * P.inv_dx;
  float vx = vel[p * 3 + 0], vy = vel[p * 3 + 1], vz = vel[p * 3 + 2];
  float c0 = C[p * 9 + 0], c1 = C[p * 9 + 1], c2 = C[p * 9 + 2];
  float c3 = C[p * 9 + 3], c4 = C[p * 9 + 4], c5 = C[p * 9 + 5];
  float c6 = C[p * 9 + 6], c7 = C[p * 9 + 7], c8 = C[p * 9 + 8];
  float pa = age[p];

  /* U faces */
  {
    float gx = px_c, gy = py_c - 0.5f, gz = pz_c - 0.5f;
    int i0 = int(floor(gx)), j0 = int(floor(gy)), k0 = int(floor(gz));
    float fx = gx - float(i0), fy = gy - float(j0), fz = gz - float(k0);
    float wx[2] = {1.0f - fx, fx}, wy[2] = {1.0f - fy, fy}, wz[2] = {1.0f - fz, fz};
    for (int dk = 0; dk < 2; ++dk)
      for (int dj = 0; dj < 2; ++dj)
        for (int di = 0; di < 2; ++di) {
          int s = cell_slot_gpu(P, tile_map, i0 + di, j0 + dj, k0 + dk);
          if (s < 0) continue;
          float wt = wx[di] * wy[dj] * wz[dk];
          float dxf = (float(i0 + di) - px_c) * P.dx;
          float dyf = (float(j0 + dj) + 0.5f - py_c) * P.dx;
          float dzf = (float(k0 + dk) + 0.5f - pz_c) * P.dx;
          atomic_add_f32(&u[s], wt * (vx + c0 * dxf + c1 * dyf + c2 * dzf));
          atomic_add_f32(&uw[s], wt);
        }
  }
  /* V faces */
  {
    float gx = px_c - 0.5f, gy = py_c, gz = pz_c - 0.5f;
    int i0 = int(floor(gx)), j0 = int(floor(gy)), k0 = int(floor(gz));
    float fx = gx - float(i0), fy = gy - float(j0), fz = gz - float(k0);
    float wx[2] = {1.0f - fx, fx}, wy[2] = {1.0f - fy, fy}, wz[2] = {1.0f - fz, fz};
    for (int dk = 0; dk < 2; ++dk)
      for (int dj = 0; dj < 2; ++dj)
        for (int di = 0; di < 2; ++di) {
          int s = cell_slot_gpu(P, tile_map, i0 + di, j0 + dj, k0 + dk);
          if (s < 0) continue;
          float wt = wx[di] * wy[dj] * wz[dk];
          float dxf = (float(i0 + di) + 0.5f - px_c) * P.dx;
          float dyf = (float(j0 + dj) - py_c) * P.dx;
          float dzf = (float(k0 + dk) + 0.5f - pz_c) * P.dx;
          atomic_add_f32(&v[s], wt * (vy + c3 * dxf + c4 * dyf + c5 * dzf));
          atomic_add_f32(&vw[s], wt);
        }
  }
  /* W faces */
  {
    float gx = px_c - 0.5f, gy = py_c - 0.5f, gz = pz_c;
    int i0 = int(floor(gx)), j0 = int(floor(gy)), k0 = int(floor(gz));
    float fx = gx - float(i0), fy = gy - float(j0), fz = gz - float(k0);
    float wx[2] = {1.0f - fx, fx}, wy[2] = {1.0f - fy, fy}, wz[2] = {1.0f - fz, fz};
    for (int dk = 0; dk < 2; ++dk)
      for (int dj = 0; dj < 2; ++dj)
        for (int di = 0; di < 2; ++di) {
          int s = cell_slot_gpu(P, tile_map, i0 + di, j0 + dj, k0 + dk);
          if (s < 0) continue;
          float wt = wx[di] * wy[dj] * wz[dk];
          float dxf = (float(i0 + di) + 0.5f - px_c) * P.dx;
          float dyf = (float(j0 + dj) + 0.5f - py_c) * P.dx;
          float dzf = (float(k0 + dk) - pz_c) * P.dx;
          atomic_add_f32(&w[s], wt * (vz + c6 * dxf + c7 * dyf + c8 * dzf));
          atomic_add_f32(&ww[s], wt);
        }
  }
  /* Cell center rho & age */
  {
    float p_vol = 1.0f / float(max(1, P.particles_per_cell));
    float cx = px_c - 0.5f, cy = py_c - 0.5f, cz = pz_c - 0.5f;
    int i0 = int(floor(cx)), j0 = int(floor(cy)), k0 = int(floor(cz));
    float fx = cx - float(i0), fy = cy - float(j0), fz = cz - float(k0);
    float wx[2] = {1.0f - fx, fx}, wy[2] = {1.0f - fy, fy}, wz[2] = {1.0f - fz, fz};
    for (int dk = 0; dk < 2; ++dk)
      for (int dj = 0; dj < 2; ++dj)
        for (int di = 0; di < 2; ++di) {
          int s = cell_slot_gpu(P, tile_map, i0 + di, j0 + dj, k0 + dk);
          if (s < 0) continue;
          float wt = wx[di] * wy[dj] * wz[dk] * p_vol;
          atomic_add_f32(&rho[s], wt);
          atomic_add_f32(&age_g[s], wt * pa);
        }
  }
}

kernel void k_apic_norm_forces(
    device const int *tile_coords [[buffer(0)]],
    device float *u [[buffer(1)]],
    device float *v [[buffer(2)]],
    device float *w [[buffer(3)]],
    device const float *uw [[buffer(4)]],
    device const float *vw [[buffer(5)]],
    device const float *ww [[buffer(6)]],
    device const float *rho [[buffer(7)]],
    device float *age_g [[buffer(8)]],
    device uchar *vu [[buffer(9)]],
    device uchar *vv [[buffer(10)]],
    device uchar *vw_f [[buffer(11)]],
    device float *c2 [[buffer(12)]],
    device const float *solid_open [[buffer(13)]],
    constant ApicGpuParams &P [[buffer(14)]],
    uint gid [[thread_position_in_grid]])
{
  int slot = int(gid);
  if (slot >= P.active_tiles * kTileCells) return;
  int tid = slot / kTileCells;
  int local = slot - tid * kTileCells;
  int i = tile_coords[tid * 3 + 0] * kTileSide + (local & 7);
  int j = tile_coords[tid * 3 + 1] * kTileSide + ((local >> 3) & 7);
  int k = tile_coords[tid * 3 + 2] * kTileSide + ((local >> 6) & 7);

  float wz = P.dmin_z + (float(k) + 0.5f) * P.dx;
  float reach = max(P.dx, P.foam_reach);
  float in_pool = P.foam_ramp * ss_f(P.pool_z + reach, P.pool_z - reach * 0.5f, wz);

  if (uw[slot] > 1e-6f) {
    float val = u[slot] / uw[slot] + P.dt * P.gx;
    if (in_pool > 1e-4f) val /= (1.0f + P.dt * in_pool * (P.foam_drag_lin + P.foam_drag_quad * fabs(val)));
    u[slot] = val; vu[slot] = 1;
  } else { u[slot] = 0.0f; vu[slot] = 0; }
  if (vw[slot] > 1e-6f) {
    float val = v[slot] / vw[slot] + P.dt * P.gy;
    if (in_pool > 1e-4f) val /= (1.0f + P.dt * in_pool * (P.foam_drag_lin + P.foam_drag_quad * fabs(val)));
    v[slot] = val; vv[slot] = 1;
  } else { v[slot] = 0.0f; vv[slot] = 0; }
  if (ww[slot] > 1e-6f) {
    float val = w[slot] / ww[slot] + P.dt * P.gz;
    if (in_pool > 1e-4f) val /= (1.0f + P.dt * in_pool * (P.foam_drag_lin + P.foam_drag_quad * fabs(val)));
    w[slot] = val; vw_f[slot] = 1;
  } else { w[slot] = 0.0f; vw_f[slot] = 0; }
  if (rho[slot] > 1e-6f) age_g[slot] /= rho[slot];
  float oc = solid_open_gpu(P, solid_open, i, j, k);
  c2[slot] = min(1.0f, rho[slot]) * oc;
}

kernel void k_apic_viscosity(
    device const int *tile_coords [[buffer(0)]],
    device const int *tile_map [[buffer(1)]],
    device const float *u [[buffer(2)]],
    device const float *v [[buffer(3)]],
    device const float *w [[buffer(4)]],
    device const uchar *vu [[buffer(5)]],
    device const uchar *vv [[buffer(6)]],
    device const uchar *vw_f [[buffer(7)]],
    device float *u2 [[buffer(8)]],
    device float *v2 [[buffer(9)]],
    device float *w2 [[buffer(10)]],
    constant ApicGpuParams &P [[buffer(11)]],
    uint gid [[thread_position_in_grid]])
{
  int slot = int(gid);
  if (slot >= P.active_tiles * kTileCells) return;
  int tid = slot / kTileCells;
  int local = slot - tid * kTileCells;
  int i = tile_coords[tid * 3 + 0] * kTileSide + (local & 7);
  int j = tile_coords[tid * 3 + 1] * kTileSide + ((local >> 3) & 7);
  int k = tile_coords[tid * 3 + 2] * kTileSide + ((local >> 6) & 7);
  float wz = P.dmin_z + (float(k) + 0.5f) * P.dx;
  float reach = max(P.dx, P.foam_reach);
  float in_pool = P.foam_ramp * ss_f(P.pool_z + reach, P.pool_z - reach * 0.5f, wz);
  float nu = P.nu + in_pool * (P.foam_nu - P.nu);
  float coeff = clamp(nu * P.dt * P.inv_dx * P.inv_dx, 0.0f, 0.14f);

  const int3 offs[6] = {int3(1,0,0), int3(-1,0,0), int3(0,1,0), int3(0,-1,0), int3(0,0,1), int3(0,0,-1)};
  float uc = u[slot], vc = v[slot], wc = w[slot];
  float lu = 0.0f, lv = 0.0f, lw = 0.0f;
  for (int m = 0; m < 6; ++m) {
    int ns = cell_slot_gpu(P, tile_map, i + offs[m].x, j + offs[m].y, k + offs[m].z);
    if (ns >= 0) {
      if (vu[slot] && vu[ns]) lu += (u[ns] - uc);
      if (vv[slot] && vv[ns]) lv += (v[ns] - vc);
      if (vw_f[slot] && vw_f[ns]) lw += (w[ns] - wc);
    }
  }
  u2[slot] = vu[slot] ? (uc + coeff * lu) : uc;
  v2[slot] = vv[slot] ? (vc + coeff * lv) : vc;
  w2[slot] = vw_f[slot] ? (wc + coeff * lw) : wc;
}

kernel void k_apic_extrapolate(
    device const int *tile_coords [[buffer(0)]],
    device const int *tile_map [[buffer(1)]],
    device const float *u [[buffer(2)]],
    device const float *v [[buffer(3)]],
    device const float *w [[buffer(4)]],
    device const uchar *vu [[buffer(5)]],
    device const uchar *vv [[buffer(6)]],
    device const uchar *vw_f [[buffer(7)]],
    device float *u2 [[buffer(8)]],
    device float *v2 [[buffer(9)]],
    device float *w2 [[buffer(10)]],
    device uchar *vu2 [[buffer(11)]],
    device uchar *vv2 [[buffer(12)]],
    device uchar *vw2 [[buffer(13)]],
    constant ApicGpuParams &P [[buffer(14)]],
    uint gid [[thread_position_in_grid]])
{
  int slot = int(gid);
  if (slot >= P.active_tiles * kTileCells) return;
  int tid = slot / kTileCells;
  int local = slot - tid * kTileCells;
  int i = tile_coords[tid * 3 + 0] * kTileSide + (local & 7);
  int j = tile_coords[tid * 3 + 1] * kTileSide + ((local >> 3) & 7);
  int k = tile_coords[tid * 3 + 2] * kTileSide + ((local >> 6) & 7);
  const int3 offs[6] = {int3(1,0,0), int3(-1,0,0), int3(0,1,0), int3(0,-1,0), int3(0,0,1), int3(0,0,-1)};

  if (vu[slot]) { u2[slot] = u[slot]; vu2[slot] = 1; }
  else {
    float s = 0.0f; int c = 0;
    for (int m = 0; m < 6; ++m) {
      int ns = cell_slot_gpu(P, tile_map, i + offs[m].x, j + offs[m].y, k + offs[m].z);
      if (ns >= 0 && vu[ns]) { s += u[ns]; ++c; }
    }
    u2[slot] = c > 0 ? (s / float(c)) : 0.0f; vu2[slot] = c > 0 ? 1 : 0;
  }
  if (vv[slot]) { v2[slot] = v[slot]; vv2[slot] = 1; }
  else {
    float s = 0.0f; int c = 0;
    for (int m = 0; m < 6; ++m) {
      int ns = cell_slot_gpu(P, tile_map, i + offs[m].x, j + offs[m].y, k + offs[m].z);
      if (ns >= 0 && vv[ns]) { s += v[ns]; ++c; }
    }
    v2[slot] = c > 0 ? (s / float(c)) : 0.0f; vv2[slot] = c > 0 ? 1 : 0;
  }
  if (vw_f[slot]) { w2[slot] = w[slot]; vw2[slot] = 1; }
  else {
    float s = 0.0f; int c = 0;
    for (int m = 0; m < 6; ++m) {
      int ns = cell_slot_gpu(P, tile_map, i + offs[m].x, j + offs[m].y, k + offs[m].z);
      if (ns >= 0 && vw_f[ns]) { s += w[ns]; ++c; }
    }
    w2[slot] = c > 0 ? (s / float(c)) : 0.0f; vw2[slot] = c > 0 ? 1 : 0;
  }
}

kernel void k_apic_solid_bc(
    device const int *tile_coords [[buffer(0)]],
    device const float *solid_open [[buffer(1)]],
    device float *u [[buffer(2)]],
    device float *v [[buffer(3)]],
    device float *w [[buffer(4)]],
    constant ApicGpuParams &P [[buffer(5)]],
    uint gid [[thread_position_in_grid]])
{
  int slot = int(gid);
  if (slot >= P.active_tiles * kTileCells) return;
  int tid = slot / kTileCells;
  int local = slot - tid * kTileCells;
  int i = tile_coords[tid * 3 + 0] * kTileSide + (local & 7);
  int j = tile_coords[tid * 3 + 1] * kTileSide + ((local >> 3) & 7);
  int k = tile_coords[tid * 3 + 2] * kTileSide + ((local >> 6) & 7);
  float oc = solid_open_gpu(P, solid_open, i, j, k);
  if (i <= 1 || i >= P.nx - 1 || oc < 0.05f || solid_open_gpu(P, solid_open, i - 1, j, k) < 0.05f) u[slot] = 0.0f;
  if (j <= 1 || j >= P.ny - 1 || oc < 0.05f || solid_open_gpu(P, solid_open, i, j - 1, k) < 0.05f) v[slot] = 0.0f;
  if (k <= 1 || k >= P.nz - 1 || oc < 0.05f || solid_open_gpu(P, solid_open, i, j, k - 1) < 0.05f) w[slot] = 0.0f;
  if (P.spout_on) {
    float wx = P.dmin_x + (float(i) + 0.5f) * P.dx;
    float wy = P.dmin_y + (float(j) + 0.5f) * P.dx;
    float wz = P.dmin_z + float(k) * P.dx;
    float rx = wx - P.inflow_x, ry = wy - P.inflow_y;
    float rr = P.inflow_r + P.dx;
    if ((rx * rx + ry * ry) <= rr * rr && fabs(wz - P.inflow_z) <= 1.5f * P.dx) {
      w[slot] = P.inflow_vz;
    }
  }
}

kernel void k_apic_blur_c1(
    device const int *tile_coords [[buffer(0)]],
    device const int *tile_map [[buffer(1)]],
    device const float *solid_open [[buffer(2)]],
    device const float *src [[buffer(3)]],
    device float *dst [[buffer(4)]],
    device uchar *fluid_mask [[buffer(5)]],
    constant ApicGpuParams &P [[buffer(6)]],
    uint gid [[thread_position_in_grid]])
{
  int slot = int(gid);
  if (slot >= P.active_tiles * kTileCells) return;
  int tid = slot / kTileCells;
  int local = slot - tid * kTileCells;
  int i = tile_coords[tid * 3 + 0] * kTileSide + (local & 7);
  int j = tile_coords[tid * 3 + 1] * kTileSide + ((local >> 3) & 7);
  int k = tile_coords[tid * 3 + 2] * kTileSide + ((local >> 6) & 7);
  float num = 0.0f, den = 0.0f;
  for (int dz = -1; dz <= 1; ++dz) {
    float wz = (dz == 0) ? 0.5f : 0.25f;
    for (int dy = -1; dy <= 1; ++dy) {
      float wy = (dy == 0) ? 0.5f : 0.25f;
      for (int dx = -1; dx <= 1; ++dx) {
        float wx = (dx == 0) ? 0.5f : 0.25f;
        float wt = wx * wy * wz;
        float oc = solid_open_gpu(P, solid_open, i + dx, j + dy, k + dz);
        den += wt * oc;
        int ns = cell_slot_gpu(P, tile_map, i + dx, j + dy, k + dz);
        if (ns >= 0) num += wt * src[ns];
      }
    }
  }
  float val = (den > 1e-4f) ? clamp(num / den, 0.0f, 1.0f) : 0.0f;
  dst[slot] = (P.rb_color == 2) ? clamp(0.5f * src[slot] + 0.5f * val, 0.0f, 1.0f) : val;
  if (P.rb_color == 0) {
    fluid_mask[slot] = (val >= 0.5f && solid_open_gpu(P, solid_open, i, j, k) > 0.05f) ? 1 : 0;
  }
}

inline float3 color_grad_norm(constant ApicGpuParams &P, device const int *tile_map,
                              device const float *c2, int i, int j, int k) {
  int sxp = cell_slot_gpu(P, tile_map, i + 1, j, k), sxm = cell_slot_gpu(P, tile_map, i - 1, j, k);
  int syp = cell_slot_gpu(P, tile_map, i, j + 1, k), sym = cell_slot_gpu(P, tile_map, i, j - 1, k);
  int szp = cell_slot_gpu(P, tile_map, i, j, k + 1), szm = cell_slot_gpu(P, tile_map, i, j, k - 1);
  float gx = ((sxp >= 0 ? c2[sxp] : 0.0f) - (sxm >= 0 ? c2[sxm] : 0.0f)) * (0.5f * P.inv_dx);
  float gy = ((syp >= 0 ? c2[syp] : 0.0f) - (sym >= 0 ? c2[sym] : 0.0f)) * (0.5f * P.inv_dx);
  float gz = ((szp >= 0 ? c2[szp] : 0.0f) - (szm >= 0 ? c2[szm] : 0.0f)) * (0.5f * P.inv_dx);
  float m = sqrt(gx * gx + gy * gy + gz * gz);
  return (m > 0.05f * P.inv_dx) ? (float3(gx, gy, gz) / m) : float3(0.0f);
}

kernel void k_apic_curvature(
    device const int *tile_coords [[buffer(0)]],
    device const int *tile_map [[buffer(1)]],
    device const float *c1 [[buffer(2)]],
    device const float *c2 [[buffer(3)]],
    device float *kap [[buffer(4)]],
    constant ApicGpuParams &P [[buffer(5)]],
    uint gid [[thread_position_in_grid]])
{
  int slot = int(gid);
  if (slot >= P.active_tiles * kTileCells) return;
  float cv = c1[slot];
  if (P.surface_tension <= 1e-7f || cv <= 0.02f || cv >= 0.98f) {
    kap[slot] = 0.0f;
    return;
  }
  int tid = slot / kTileCells;
  int local = slot - tid * kTileCells;
  int i = tile_coords[tid * 3 + 0] * kTileSide + (local & 7);
  int j = tile_coords[tid * 3 + 1] * kTileSide + ((local >> 3) & 7);
  int k = tile_coords[tid * 3 + 2] * kTileSide + ((local >> 6) & 7);
  float dnx = (color_grad_norm(P, tile_map, c2, i + 1, j, k).x - color_grad_norm(P, tile_map, c2, i - 1, j, k).x) * (0.5f * P.inv_dx);
  float dny = (color_grad_norm(P, tile_map, c2, i, j + 1, k).y - color_grad_norm(P, tile_map, c2, i, j - 1, k).y) * (0.5f * P.inv_dx);
  float dnz = (color_grad_norm(P, tile_map, c2, i, j, k + 1).z - color_grad_norm(P, tile_map, c2, i, j, k - 1).z) * (0.5f * P.inv_dx);
  float lim = 2.0f * P.inv_dx;
  kap[slot] = clamp(-(dnx + dny + dnz), -lim, lim);
}

kernel void k_apic_kap_smooth(
    device const int *tile_coords [[buffer(0)]],
    device const int *tile_map [[buffer(1)]],
    device const float *c1 [[buffer(2)]],
    device const float *kap [[buffer(3)]],
    device float *kap2 [[buffer(4)]],
    constant ApicGpuParams &P [[buffer(5)]],
    uint gid [[thread_position_in_grid]])
{
  int slot = int(gid);
  if (slot >= P.active_tiles * kTileCells) return;
  if (P.surface_tension <= 1e-7f) { kap2[slot] = 0.0f; return; }
  int tid = slot / kTileCells;
  int local = slot - tid * kTileCells;
  int i = tile_coords[tid * 3 + 0] * kTileSide + (local & 7);
  int j = tile_coords[tid * 3 + 1] * kTileSide + ((local >> 3) & 7);
  int k = tile_coords[tid * 3 + 2] * kTileSide + ((local >> 6) & 7);
  float sum = 0.0f, wsum = 0.0f;
  for (int dz = -1; dz <= 1; ++dz)
    for (int dy = -1; dy <= 1; ++dy)
      for (int dx = -1; dx <= 1; ++dx) {
        int ns = cell_slot_gpu(P, tile_map, i + dx, j + dy, k + dz);
        if (ns >= 0) {
          float cv = c1[ns];
          if (cv > 0.02f && cv < 0.98f) {
            float wt = 1.0f - fabs(cv - 0.5f) * 1.8f;
            if (wt > 0.0f) { sum += wt * kap[ns]; wsum += wt; }
          }
        }
      }
  kap2[slot] = (wsum > 1e-5f) ? (sum / wsum) : kap[slot];
}

kernel void k_apic_build_rhs(
    device const int *tile_coords [[buffer(0)]],
    device const int *tile_map [[buffer(1)]],
    device const float *solid_open [[buffer(2)]],
    device const uchar *fluid_mask [[buffer(3)]],
    device const float *u [[buffer(4)]],
    device const float *v [[buffer(5)]],
    device const float *w [[buffer(6)]],
    device const float *rho [[buffer(7)]],
    device const float *c1 [[buffer(8)]],
    device const float *kap2 [[buffer(9)]],
    device float *rhs [[buffer(10)]],
    device float *p_out [[buffer(11)]],
    constant ApicGpuParams &P [[buffer(12)]],
    uint gid [[thread_position_in_grid]])
{
  int slot = int(gid);
  if (slot >= P.active_tiles * kTileCells) return;
  p_out[slot] = 0.0f;
  if (!fluid_mask[slot]) { rhs[slot] = 0.0f; return; }
  int tid = slot / kTileCells;
  int local = slot - tid * kTileCells;
  int i = tile_coords[tid * 3 + 0] * kTileSide + (local & 7);
  int j = tile_coords[tid * 3 + 1] * kTileSide + ((local >> 3) & 7);
  int k = tile_coords[tid * 3 + 2] * kTileSide + ((local >> 6) & 7);
  int sxp = cell_slot_gpu(P, tile_map, i + 1, j, k);
  int syp = cell_slot_gpu(P, tile_map, i, j + 1, k);
  int szp = cell_slot_gpu(P, tile_map, i, j, k + 1);
  float div = ((sxp >= 0 ? u[sxp] : 0.0f) - u[slot]) +
              ((syp >= 0 ? v[syp] : 0.0f) - v[slot]) +
              ((szp >= 0 ? w[szp] : 0.0f) - w[slot]);
  float b = -div * P.inv_dx;
  if (P.vol_k > 1e-6f) {
    float oc = solid_open_gpu(P, solid_open, i, j, k);
    float excess = clamp(rho[slot] - oc, -0.35f, 0.35f);
    b += P.vol_k * excess / max(1e-5f, P.dt);
  }
  if (P.sigma_coeff > 0.0f) {
    const int3 offs[6] = {int3(1,0,0), int3(-1,0,0), int3(0,1,0), int3(0,-1,0), int3(0,0,1), int3(0,0,-1)};
    float ch = c1[slot], kh = kap2[slot];
    for (int m = 0; m < 6; ++m) {
      int ni = i + offs[m].x, nj = j + offs[m].y, nk = k + offs[m].z;
      if (ni <= 0 || nj <= 0 || nk <= 0 || ni >= P.nx - 1 || nj >= P.ny - 1 || nk >= P.nz - 1) continue;
      if (solid_open_gpu(P, solid_open, ni, nj, nk) < 0.05f) continue;
      int ns = cell_slot_gpu(P, tile_map, ni, nj, nk);
      if (ns >= 0 && fluid_mask[ns]) continue;
      float c_nb = (ns >= 0) ? c1[ns] : 0.0f;
      float theta = clamp((ch - 0.5f) / max(ch - c_nb, 1e-4f), 0.1f, 1.0f);
      float k_nb = (ns >= 0) ? kap2[ns] : kh;
      b += P.sigma_coeff * (kh + theta * (k_nb - kh)) / theta;
    }
  }
  rhs[slot] = b;
}

kernel void k_apic_rbgs(
    device const int *tile_coords [[buffer(0)]],
    device const int *tile_map [[buffer(1)]],
    device const float *solid_open [[buffer(2)]],
    device const uchar *fluid_mask [[buffer(3)]],
    device const float *c1 [[buffer(4)]],
    device const float *rhs [[buffer(5)]],
    device float *x [[buffer(6)]],
    device const ApicPcgState *state [[buffer(7)]],
    constant ApicGpuParams &P [[buffer(8)]],
    uint gid [[thread_position_in_grid]])
{
  if (state->converged != 0) return;
  int slot = int(gid);
  if (slot >= P.active_tiles * kTileCells || !fluid_mask[slot]) return;
  int tid = slot / kTileCells;
  int local = slot - tid * kTileCells;
  int i = tile_coords[tid * 3 + 0] * kTileSide + (local & 7);
  int j = tile_coords[tid * 3 + 1] * kTileSide + ((local >> 3) & 7);
  int k = tile_coords[tid * 3 + 2] * kTileSide + ((local >> 6) & 7);
  if (((i + j + k) & 1) != P.rb_color) return;
  const int3 offs[6] = {int3(1,0,0), int3(-1,0,0), int3(0,1,0), int3(0,-1,0), int3(0,0,1), int3(0,0,-1)};
  float diag = 0.0f, off = 0.0f;
  float ch = c1[slot];
  for (int m = 0; m < 6; ++m) {
    int ni = i + offs[m].x, nj = j + offs[m].y, nk = k + offs[m].z;
    if (ni <= 0 || nj <= 0 || nk <= 0 || ni >= P.nx - 1 || nj >= P.ny - 1 || nk >= P.nz - 1) continue;
    if (solid_open_gpu(P, solid_open, ni, nj, nk) < 0.05f) continue;
    int ns = cell_slot_gpu(P, tile_map, ni, nj, nk);
    if (ns >= 0 && fluid_mask[ns]) { diag += 1.0f; off += x[ns]; }
    else {
      float c_nb = (ns >= 0) ? c1[ns] : 0.0f;
      diag += 1.0f / clamp((ch - 0.5f) / max(ch - c_nb, 1e-4f), 0.1f, 1.0f);
    }
  }
  if (diag > 1e-6f) x[slot] = (rhs[slot] + off) / diag;
}

kernel void k_apic_matvec(
    device const int *tile_coords [[buffer(0)]],
    device const int *tile_map [[buffer(1)]],
    device const float *solid_open [[buffer(2)]],
    device const uchar *fluid_mask [[buffer(3)]],
    device const float *c1 [[buffer(4)]],
    device const float *d_in [[buffer(5)]],
    device float *Ap_out [[buffer(6)]],
    device const ApicPcgState *state [[buffer(7)]],
    constant ApicGpuParams &P [[buffer(8)]],
    uint gid [[thread_position_in_grid]])
{
  if (state->converged != 0) return;
  int slot = int(gid);
  if (slot >= P.active_tiles * kTileCells) return;
  if (!fluid_mask[slot]) { Ap_out[slot] = 0.0f; return; }
  int tid = slot / kTileCells;
  int local = slot - tid * kTileCells;
  int i = tile_coords[tid * 3 + 0] * kTileSide + (local & 7);
  int j = tile_coords[tid * 3 + 1] * kTileSide + ((local >> 3) & 7);
  int k = tile_coords[tid * 3 + 2] * kTileSide + ((local >> 6) & 7);
  const int3 offs[6] = {int3(1,0,0), int3(-1,0,0), int3(0,1,0), int3(0,-1,0), int3(0,0,1), int3(0,0,-1)};
  float diag = 0.0f, off = 0.0f;
  float ch = c1[slot];
  for (int m = 0; m < 6; ++m) {
    int ni = i + offs[m].x, nj = j + offs[m].y, nk = k + offs[m].z;
    if (ni <= 0 || nj <= 0 || nk <= 0 || ni >= P.nx - 1 || nj >= P.ny - 1 || nk >= P.nz - 1) continue;
    if (solid_open_gpu(P, solid_open, ni, nj, nk) < 0.05f) continue;
    int ns = cell_slot_gpu(P, tile_map, ni, nj, nk);
    if (ns >= 0 && fluid_mask[ns]) { diag += 1.0f; off += d_in[ns]; }
    else {
      float c_nb = (ns >= 0) ? c1[ns] : 0.0f;
      diag += 1.0f / clamp((ch - 0.5f) / max(ch - c_nb, 1e-4f), 0.1f, 1.0f);
    }
  }
  Ap_out[slot] = diag * d_in[slot] - off;
}

kernel void k_apic_pcg_init(
    device const uchar *fluid_mask [[buffer(0)]],
    device const float *rhs [[buffer(1)]],
    device float *p [[buffer(2)]],
    device float *r [[buffer(3)]],
    device float *z [[buffer(4)]],
    device float *d [[buffer(5)]],
    device float *Ap [[buffer(6)]],
    device ApicPcgState *state [[buffer(7)]],
    constant ApicGpuParams &P [[buffer(8)]],
    uint gid [[thread_position_in_grid]])
{
  int n = P.active_tiles * kTileCells;
  if (gid == 0u) {
    state->rz = 0.0f;
    state->dAp = 0.0f;
    state->alpha = 0.0f;
    state->beta = 0.0f;
    state->r0_inf = 0.0f;
    state->r_inf = 0.0f;
    state->converged = 0;
    state->iters = 0;
    state->num_groups = (n + 255) / 256;
  }
  int slot = int(gid);
  if (slot >= n) return;
  p[slot] = 0.0f;
  r[slot] = fluid_mask[slot] ? rhs[slot] : 0.0f;
  z[slot] = 0.0f;
  d[slot] = 0.0f;
  Ap[slot] = 0.0f;
}

kernel void k_apic_pcg_init_d(
    device const uchar *fluid_mask [[buffer(0)]],
    device const float *z [[buffer(1)]],
    device float *d [[buffer(2)]],
    constant ApicGpuParams &P [[buffer(3)]],
    uint gid [[thread_position_in_grid]])
{
  int slot = int(gid);
  if (slot >= P.active_tiles * kTileCells) return;
  d[slot] = fluid_mask[slot] ? z[slot] : 0.0f;
}

kernel void k_apic_pcg_reduce_dot_max(
    device const float *a [[buffer(0)]],
    device const float *b [[buffer(1)]],
    device const uchar *fluid_mask [[buffer(2)]],
    device float *part_dot [[buffer(3)]],
    device float *part_max [[buffer(4)]],
    device const ApicPcgState *state [[buffer(5)]],
    constant ApicGpuParams &P [[buffer(6)]],
    uint gid [[thread_position_in_grid]],
    uint tid [[thread_index_in_threadgroup]],
    uint group_id [[threadgroup_position_in_grid]])
{
  if (state->converged != 0) return;
  threadgroup float s_dot[256];
  threadgroup float s_max[256];
  int n = P.active_tiles * kTileCells;
  float v_dot = 0.0f;
  float v_max = 0.0f;
  if (int(gid) < n && fluid_mask[gid]) {
    float av = a[gid];
    float bv = b[gid];
    v_dot = av * bv;
    v_max = fabs(av);
  }
  s_dot[tid] = v_dot;
  s_max[tid] = v_max;
  threadgroup_barrier(mem_flags::mem_threadgroup);
  for (uint s = 128u; s > 0u; s >>= 1u) {
    if (tid < s) {
      s_dot[tid] += s_dot[tid + s];
      s_max[tid] = max(s_max[tid], s_max[tid + s]);
    }
    threadgroup_barrier(mem_flags::mem_threadgroup);
  }
  if (tid == 0u) {
    part_dot[group_id] = s_dot[0];
    part_max[group_id] = s_max[0];
  }
}

kernel void k_apic_pcg_fin_init(
    device const float *part_dot [[buffer(0)]],
    device const float *part_max [[buffer(1)]],
    device ApicPcgState *state [[buffer(2)]],
    constant ApicGpuParams &P [[buffer(3)]],
    uint tid [[thread_index_in_threadgroup]])
{
  threadgroup float s_dot[256];
  threadgroup float s_max[256];
  int ng = state->num_groups;
  float v_dot = 0.0f, v_max = 0.0f;
  for (int g = int(tid); g < ng; g += 256) {
    v_dot += part_dot[g];
    v_max = max(v_max, part_max[g]);
  }
  s_dot[tid] = v_dot;
  s_max[tid] = v_max;
  threadgroup_barrier(mem_flags::mem_threadgroup);
  for (uint s = 128u; s > 0u; s >>= 1u) {
    if (tid < s) {
      s_dot[tid] += s_dot[tid + s];
      s_max[tid] = max(s_max[tid], s_max[tid + s]);
    }
    threadgroup_barrier(mem_flags::mem_threadgroup);
  }
  if (tid == 0u) {
    float rz = s_dot[0];
    float r0 = s_max[0];
    state->rz = rz;
    state->r0_inf = r0;
    state->r_inf = r0;
    if (r0 <= 1e-8f || !(rz > 1e-30f) || !isfinite(rz) || !isfinite(r0)) {
      state->converged = 1;
    }
  }
}

kernel void k_apic_pcg_fin_alpha(
    device const float *part_dot [[buffer(0)]],
    device ApicPcgState *state [[buffer(1)]],
    uint tid [[thread_index_in_threadgroup]])
{
  if (state->converged != 0) return;
  threadgroup float s_dot[256];
  int ng = state->num_groups;
  float v_dot = 0.0f;
  for (int g = int(tid); g < ng; g += 256) {
    v_dot += part_dot[g];
  }
  s_dot[tid] = v_dot;
  threadgroup_barrier(mem_flags::mem_threadgroup);
  for (uint s = 128u; s > 0u; s >>= 1u) {
    if (tid < s) s_dot[tid] += s_dot[tid + s];
    threadgroup_barrier(mem_flags::mem_threadgroup);
  }
  if (tid == 0u) {
    float dAp = s_dot[0];
    state->dAp = dAp;
    if (!(dAp > 1e-30f) || !isfinite(dAp)) {
      state->alpha = 0.0f;
      state->converged = 1;
    } else {
      state->alpha = state->rz / dAp;
    }
  }
}

kernel void k_apic_pcg_update_pr(
    device const uchar *fluid_mask [[buffer(0)]],
    device const float *d [[buffer(1)]],
    device const float *Ap [[buffer(2)]],
    device float *p [[buffer(3)]],
    device float *r [[buffer(4)]],
    device float *z [[buffer(5)]],
    device const ApicPcgState *state [[buffer(6)]],
    constant ApicGpuParams &P [[buffer(7)]],
    uint gid [[thread_position_in_grid]])
{
  if (state->converged != 0) return;
  int slot = int(gid);
  if (slot >= P.active_tiles * kTileCells) return;
  if (fluid_mask[slot]) {
    float a = state->alpha;
    p[slot] += a * d[slot];
    r[slot] -= a * Ap[slot];
  }
  z[slot] = 0.0f;
}

kernel void k_apic_pcg_fin_beta(
    device const float *part_dot [[buffer(0)]],
    device const float *part_max [[buffer(1)]],
    device ApicPcgState *state [[buffer(2)]],
    constant ApicGpuParams &P [[buffer(3)]],
    uint tid [[thread_index_in_threadgroup]])
{
  if (state->converged != 0) return;
  threadgroup float s_dot[256];
  threadgroup float s_max[256];
  int ng = state->num_groups;
  float v_dot = 0.0f, v_max = 0.0f;
  for (int g = int(tid); g < ng; g += 256) {
    v_dot += part_dot[g];
    v_max = max(v_max, part_max[g]);
  }
  s_dot[tid] = v_dot;
  s_max[tid] = v_max;
  threadgroup_barrier(mem_flags::mem_threadgroup);
  for (uint s = 128u; s > 0u; s >>= 1u) {
    if (tid < s) {
      s_dot[tid] += s_dot[tid + s];
      s_max[tid] = max(s_max[tid], s_max[tid + s]);
    }
    threadgroup_barrier(mem_flags::mem_threadgroup);
  }
  if (tid == 0u) {
    float rz_new = s_dot[0];
    float r_inf = s_max[0];
    state->iters += 1;
    state->total_iters += 1;
    state->r_inf = r_inf;
    float tol_lim = P.pcg_tol * max(1.0f, state->r0_inf);
    if (!isfinite(rz_new) || !isfinite(r_inf) || r_inf <= tol_lim || !(rz_new > 1e-30f)) {
      state->beta = 0.0f;
      state->converged = 1;
    } else {
      state->beta = rz_new / max(1e-30f, state->rz);
      state->rz = rz_new;
    }
  }
}

kernel void k_apic_pcg_update_d(
    device const uchar *fluid_mask [[buffer(0)]],
    device const float *z [[buffer(1)]],
    device float *d [[buffer(2)]],
    device const ApicPcgState *state [[buffer(3)]],
    constant ApicGpuParams &P [[buffer(4)]],
    uint gid [[thread_position_in_grid]])
{
  if (state->converged != 0) return;
  int slot = int(gid);
  if (slot >= P.active_tiles * kTileCells) return;
  if (fluid_mask[slot]) {
    d[slot] = z[slot] + state->beta * d[slot];
  }
}

kernel void k_apic_max_div(
    device const int *tile_coords [[buffer(0)]],
    device const int *tile_map [[buffer(1)]],
    device const uchar *fluid_mask [[buffer(2)]],
    device const float *u [[buffer(3)]],
    device const float *v [[buffer(4)]],
    device const float *w [[buffer(5)]],
    device float *part_max [[buffer(6)]],
    constant ApicGpuParams &P [[buffer(7)]],
    uint gid [[thread_position_in_grid]],
    uint tid [[thread_index_in_threadgroup]],
    uint group_id [[threadgroup_position_in_grid]])
{
  threadgroup float s_max[256];
  int n = P.active_tiles * kTileCells;
  float md = 0.0f;
  int slot = int(gid);
  if (slot < n && fluid_mask[slot]) {
    int t = slot / kTileCells;
    int local = slot - t * kTileCells;
    int i = tile_coords[t * 3 + 0] * kTileSide + (local & 7);
    int j = tile_coords[t * 3 + 1] * kTileSide + ((local >> 3) & 7);
    int k = tile_coords[t * 3 + 2] * kTileSide + ((local >> 6) & 7);
    int sxp = cell_slot_gpu(P, tile_map, i + 1, j, k);
    int syp = cell_slot_gpu(P, tile_map, i, j + 1, k);
    int szp = cell_slot_gpu(P, tile_map, i, j, k + 1);
    if (sxp >= 0 && syp >= 0 && szp >= 0 &&
        fluid_mask[sxp] && fluid_mask[syp] && fluid_mask[szp]) {
      md = fabs((u[sxp] - u[slot]) + (v[syp] - v[slot]) + (w[szp] - w[slot])) * P.inv_dx;
    }
  }
  s_max[tid] = md;
  threadgroup_barrier(mem_flags::mem_threadgroup);
  for (uint s = 128u; s > 0u; s >>= 1u) {
    if (tid < s) s_max[tid] = max(s_max[tid], s_max[tid + s]);
    threadgroup_barrier(mem_flags::mem_threadgroup);
  }
  if (tid == 0u) part_max[group_id] = s_max[0];
}

kernel void k_apic_fin_max_div(
    device const float *part_max [[buffer(0)]],
    device ApicPcgState *state [[buffer(1)]],
    uint tid [[thread_index_in_threadgroup]])
{
  threadgroup float s_max[256];
  int ng = state->num_groups;
  float v_max = 0.0f;
  for (int g = int(tid); g < ng; g += 256) v_max = max(v_max, part_max[g]);
  s_max[tid] = v_max;
  threadgroup_barrier(mem_flags::mem_threadgroup);
  for (uint s = 128u; s > 0u; s >>= 1u) {
    if (tid < s) s_max[tid] = max(s_max[tid], s_max[tid + s]);
    threadgroup_barrier(mem_flags::mem_threadgroup);
  }
  if (tid == 0u) state->max_div = s_max[0];
}

kernel void k_apic_surf_zero(
    device float *rho [[buffer(0)]],
    device float *age_g [[buffer(1)]],
    constant ApicGpuParams &P [[buffer(2)]],
    uint gid [[thread_position_in_grid]])
{
  int slot = int(gid);
  if (slot >= P.active_tiles * kTileCells) return;
  rho[slot] = 0.0f;
  age_g[slot] = 0.0f;
}

kernel void k_apic_surf_splat(
    device const float *pos [[buffer(0)]],
    device const float *age [[buffer(1)]],
    device const int *tile_map [[buffer(2)]],
    device atomic_uint *rho [[buffer(3)]],
    device atomic_uint *age_g [[buffer(4)]],
    constant ApicGpuParams &P [[buffer(5)]],
    uint gid [[thread_position_in_grid]])
{
  int p = int(gid);
  if (p >= P.count) return;
  float px_c = (pos[p * 3 + 0] - P.dmin_x) * P.inv_dx;
  float py_c = (pos[p * 3 + 1] - P.dmin_y) * P.inv_dx;
  float pz_c = (pos[p * 3 + 2] - P.dmin_z) * P.inv_dx;
  float pa = age[p];
  float p_vol = 1.0f / float(max(1, P.particles_per_cell));
  float cx = px_c - 0.5f, cy = py_c - 0.5f, cz = pz_c - 0.5f;
  int i0 = int(floor(cx)), j0 = int(floor(cy)), k0 = int(floor(cz));
  float fx = cx - float(i0), fy = cy - float(j0), fz = cz - float(k0);
  float wx[2] = {1.0f - fx, fx}, wy[2] = {1.0f - fy, fy}, wz[2] = {1.0f - fz, fz};
  for (int dk = 0; dk < 2; ++dk)
    for (int dj = 0; dj < 2; ++dj)
      for (int di = 0; di < 2; ++di) {
        int s = cell_slot_gpu(P, tile_map, i0 + di, j0 + dj, k0 + dk);
        if (s < 0) continue;
        float wt = wx[di] * wy[dj] * wz[dk] * p_vol;
        atomic_add_f32(&rho[s], wt);
        atomic_add_f32(&age_g[s], wt * pa);
      }
}

kernel void k_apic_surf_norm(
    device const int *tile_coords [[buffer(0)]],
    device const float *solid_open [[buffer(1)]],
    device const float *rho [[buffer(2)]],
    device float *age_g [[buffer(3)]],
    device float *c2 [[buffer(4)]],
    constant ApicGpuParams &P [[buffer(5)]],
    uint gid [[thread_position_in_grid]])
{
  int slot = int(gid);
  if (slot >= P.active_tiles * kTileCells) return;
  int tid = slot / kTileCells;
  int local = slot - tid * kTileCells;
  int i = tile_coords[tid * 3 + 0] * kTileSide + (local & 7);
  int j = tile_coords[tid * 3 + 1] * kTileSide + ((local >> 3) & 7);
  int k = tile_coords[tid * 3 + 2] * kTileSide + ((local >> 6) & 7);
  if (rho[slot] > 1e-6f) age_g[slot] /= rho[slot];
  c2[slot] = min(1.0f, rho[slot]) * solid_open_gpu(P, solid_open, i, j, k);
}

kernel void k_apic_project(
    device const int *tile_coords [[buffer(0)]],
    device const int *tile_map [[buffer(1)]],
    device const float *solid_open [[buffer(2)]],
    device const uchar *fluid_mask [[buffer(3)]],
    device const float *c1 [[buffer(4)]],
    device const float *kap2 [[buffer(5)]],
    device const float *p_in [[buffer(6)]],
    device float *u [[buffer(7)]],
    device float *v [[buffer(8)]],
    device float *w [[buffer(9)]],
    device uchar *vu [[buffer(10)]],
    device uchar *vv [[buffer(11)]],
    device uchar *vw_f [[buffer(12)]],
    device const float *uw [[buffer(13)]],
    device const float *vw [[buffer(14)]],
    device const float *ww [[buffer(15)]],
    constant ApicGpuParams &P [[buffer(16)]],
    uint gid [[thread_position_in_grid]])
{
  int slot = int(gid);
  if (slot >= P.active_tiles * kTileCells) return;
  int tid = slot / kTileCells;
  int local = slot - tid * kTileCells;
  int i = tile_coords[tid * 3 + 0] * kTileSide + (local & 7);
  int j = tile_coords[tid * 3 + 1] * kTileSide + ((local >> 3) & 7);
  int k = tile_coords[tid * 3 + 2] * kTileSide + ((local >> 6) & 7);
  bool fl_c = (fluid_mask[slot] != 0);
  float oc = solid_open_gpu(P, solid_open, i, j, k);

  /* X face */
  {
    int ps = cell_slot_gpu(P, tile_map, i - 1, j, k);
    if (oc < 0.05f || solid_open_gpu(P, solid_open, i - 1, j, k) < 0.05f) { u[slot] = 0.0f; vu[slot] = 0; }
    else {
      bool fl_p = (ps >= 0 && fluid_mask[ps] != 0);
      if (!fl_c && !fl_p) { vu[slot] = (uw[slot] > 1e-6f) ? 1 : 0; }
      else {
        float phi = fl_c ? p_in[slot] : 0.0f;
        float plo = fl_p ? p_in[ps] : 0.0f;
        float grad = phi - plo;
        if (fl_c != fl_p) {
          float cfl = fl_c ? c1[slot] : c1[ps];
          float car = fl_c ? (ps >= 0 ? c1[ps] : 0.0f) : c1[slot];
          float th = clamp((cfl - 0.5f) / max(cfl - car, 1e-4f), 0.1f, 1.0f);
          float kj = 0.0f;
          if (P.sigma_coeff > 0.0f) {
            float kfl = fl_c ? kap2[slot] : kap2[ps];
            float kar = fl_c ? (ps >= 0 ? kap2[ps] : kfl) : kap2[slot];
            kj = P.sigma_coeff * (kfl + th * (kar - kfl));
          }
          grad = fl_c ? ((phi - kj) / th) : (-(plo - kj) / th);
        }
        u[slot] -= P.dx * grad; vu[slot] = 1;
      }
    }
  }
  /* Y face */
  {
    int ps = cell_slot_gpu(P, tile_map, i, j - 1, k);
    if (oc < 0.05f || solid_open_gpu(P, solid_open, i, j - 1, k) < 0.05f) { v[slot] = 0.0f; vv[slot] = 0; }
    else {
      bool fl_p = (ps >= 0 && fluid_mask[ps] != 0);
      if (!fl_c && !fl_p) { vv[slot] = (vw[slot] > 1e-6f) ? 1 : 0; }
      else {
        float phi = fl_c ? p_in[slot] : 0.0f;
        float plo = fl_p ? p_in[ps] : 0.0f;
        float grad = phi - plo;
        if (fl_c != fl_p) {
          float cfl = fl_c ? c1[slot] : c1[ps];
          float car = fl_c ? (ps >= 0 ? c1[ps] : 0.0f) : c1[slot];
          float th = clamp((cfl - 0.5f) / max(cfl - car, 1e-4f), 0.1f, 1.0f);
          float kj = 0.0f;
          if (P.sigma_coeff > 0.0f) {
            float kfl = fl_c ? kap2[slot] : kap2[ps];
            float kar = fl_c ? (ps >= 0 ? kap2[ps] : kfl) : kap2[slot];
            kj = P.sigma_coeff * (kfl + th * (kar - kfl));
          }
          grad = fl_c ? ((phi - kj) / th) : (-(plo - kj) / th);
        }
        v[slot] -= P.dx * grad; vv[slot] = 1;
      }
    }
  }
  /* Z face */
  {
    int ps = cell_slot_gpu(P, tile_map, i, j, k - 1);
    if (oc < 0.05f || solid_open_gpu(P, solid_open, i, j, k - 1) < 0.05f) { w[slot] = 0.0f; vw_f[slot] = 0; }
    else {
      bool fl_p = (ps >= 0 && fluid_mask[ps] != 0);
      if (!fl_c && !fl_p) { vw_f[slot] = (ww[slot] > 1e-6f) ? 1 : 0; }
      else {
        float phi = fl_c ? p_in[slot] : 0.0f;
        float plo = fl_p ? p_in[ps] : 0.0f;
        float grad = phi - plo;
        if (fl_c != fl_p) {
          float cfl = fl_c ? c1[slot] : c1[ps];
          float car = fl_c ? (ps >= 0 ? c1[ps] : 0.0f) : c1[slot];
          float th = clamp((cfl - 0.5f) / max(cfl - car, 1e-4f), 0.1f, 1.0f);
          float kj = 0.0f;
          if (P.sigma_coeff > 0.0f) {
            float kfl = fl_c ? kap2[slot] : kap2[ps];
            float kar = fl_c ? (ps >= 0 ? kap2[ps] : kfl) : kap2[slot];
            kj = P.sigma_coeff * (kfl + th * (kar - kfl));
          }
          grad = fl_c ? ((phi - kj) / th) : (-(plo - kj) / th);
        }
        w[slot] -= P.dx * grad; vw_f[slot] = 1;
      }
    }
  }
}

inline void sample_face_gpu(constant ApicGpuParams &P, device const int *tile_map,
                            device const float *field, float gx, float gy, float gz,
                            thread float &val, thread float &gx_o, thread float &gy_o, thread float &gz_o) {
  int i0 = int(floor(gx)), j0 = int(floor(gy)), k0 = int(floor(gz));
  float fx = gx - float(i0), fy = gy - float(j0), fz = gz - float(k0);
  float wx[2] = {1.0f - fx, fx}, dwx[2] = {-P.inv_dx, P.inv_dx};
  float wy[2] = {1.0f - fy, fy}, dwy[2] = {-P.inv_dx, P.inv_dx};
  float wz[2] = {1.0f - fz, fz}, dwz[2] = {-P.inv_dx, P.inv_dx};
  val = gx_o = gy_o = gz_o = 0.0f;
  for (int dk = 0; dk < 2; ++dk)
    for (int dj = 0; dj < 2; ++dj)
      for (int di = 0; di < 2; ++di) {
        int s = cell_slot_gpu(P, tile_map, i0 + di, j0 + dj, k0 + dk);
        float q = (s >= 0) ? field[s] : 0.0f;
        val += wx[di] * wy[dj] * wz[dk] * q;
        gx_o += dwx[di] * wy[dj] * wz[dk] * q;
        gy_o += wx[di] * dwy[dj] * wz[dk] * q;
        gz_o += wx[di] * wy[dj] * dwz[dk] * q;
      }
}

kernel void k_apic_g2p_advect(
    device float *pos [[buffer(0)]],
    device float *vel [[buffer(1)]],
    device float *C [[buffer(2)]],
    device const int *tile_map [[buffer(3)]],
    device const float *u [[buffer(4)]],
    device const float *v [[buffer(5)]],
    device const float *w [[buffer(6)]],
    device const float *solid_phi [[buffer(7)]],
    device atomic_uint *collider_hits [[buffer(8)]],
    constant ApicGpuParams &P [[buffer(9)]],
    uint gid [[thread_position_in_grid]])
{
  int p = int(gid);
  if (p >= P.count) return;
  float wx = pos[p * 3 + 0], wy = pos[p * 3 + 1], wz = pos[p * 3 + 2];
  if (!isfinite(wx) || !isfinite(wy) || !isfinite(wz)) {
    wx = 0.5f * (P.dmin_x + P.dmax_x);
    wy = 0.5f * (P.dmin_y + P.dmax_y);
    wz = 0.5f * (P.dmin_z + P.dmax_z);
  }
  float px_c = (wx - P.dmin_x) * P.inv_dx;
  float py_c = (wy - P.dmin_y) * P.inv_dx;
  float pz_c = (wz - P.dmin_z) * P.inv_dx;

  float vx, vy, vz, g0, g1, g2, g3, g4, g5, g6, g7, g8;
  sample_face_gpu(P, tile_map, u, px_c, py_c - 0.5f, pz_c - 0.5f, vx, g0, g1, g2);
  sample_face_gpu(P, tile_map, v, px_c - 0.5f, py_c, pz_c - 0.5f, vy, g3, g4, g5);
  sample_face_gpu(P, tile_map, w, px_c - 0.5f, py_c - 0.5f, pz_c, vz, g6, g7, g8);

  if (!isfinite(vx)) vx = 0.0f;
  if (!isfinite(vy)) vy = 0.0f;
  if (!isfinite(vz)) vz = 0.0f;
  C[p * 9 + 0] = isfinite(g0) ? g0 : 0.0f; C[p * 9 + 1] = isfinite(g1) ? g1 : 0.0f; C[p * 9 + 2] = isfinite(g2) ? g2 : 0.0f;
  C[p * 9 + 3] = isfinite(g3) ? g3 : 0.0f; C[p * 9 + 4] = isfinite(g4) ? g4 : 0.0f; C[p * 9 + 5] = isfinite(g5) ? g5 : 0.0f;
  C[p * 9 + 6] = isfinite(g6) ? g6 : 0.0f; C[p * 9 + 7] = isfinite(g7) ? g7 : 0.0f; C[p * 9 + 8] = isfinite(g8) ? g8 : 0.0f;

  /* RK2 midpoint */
  float mx_c = (wx + 0.5f * P.dt * vx - P.dmin_x) * P.inv_dx;
  float my_c = (wy + 0.5f * P.dt * vy - P.dmin_y) * P.inv_dx;
  float mz_c = (wz + 0.5f * P.dt * vz - P.dmin_z) * P.inv_dx;
  float mvx, mvy, mvz, d0, d1, d2;
  sample_face_gpu(P, tile_map, u, mx_c, my_c - 0.5f, mz_c - 0.5f, mvx, d0, d1, d2);
  sample_face_gpu(P, tile_map, v, mx_c - 0.5f, my_c, mz_c - 0.5f, mvy, d0, d1, d2);
  sample_face_gpu(P, tile_map, w, mx_c - 0.5f, my_c - 0.5f, mz_c, mvz, d0, d1, d2);
  if (!isfinite(mvx)) mvx = vx;
  if (!isfinite(mvy)) mvy = vy;
  if (!isfinite(mvz)) mvz = vz;

  wx += P.dt * mvx; wy += P.dt * mvy; wz += P.dt * mvz;

  if (P.has_solid) {
    float fx = clamp((wx - P.dmin_x) * P.inv_dx - 0.5f, 0.0f, float(P.nx - 1) - 1e-4f);
    float fy = clamp((wy - P.dmin_y) * P.inv_dx - 0.5f, 0.0f, float(P.ny - 1) - 1e-4f);
    float fz = clamp((wz - P.dmin_z) * P.inv_dx - 0.5f, 0.0f, float(P.nz - 1) - 1e-4f);
    int i0 = int(fx), j0 = int(fy), k0 = int(fz);
    int i1 = min(P.nx - 1, i0 + 1), j1 = min(P.ny - 1, j0 + 1), k1 = min(P.nz - 1, k0 + 1);
    float tx = fx - float(i0), ty = fy - float(j0), tz = fz - float(k0);
    int sy = P.nx, sz = P.nx * P.ny;
    float c000 = solid_phi[k0 * sz + j0 * sy + i0], c100 = solid_phi[k0 * sz + j0 * sy + i1];
    float c010 = solid_phi[k0 * sz + j1 * sy + i0], c110 = solid_phi[k0 * sz + j1 * sy + i1];
    float c001 = solid_phi[k1 * sz + j0 * sy + i0], c101 = solid_phi[k1 * sz + j0 * sy + i1];
    float c011 = solid_phi[k1 * sz + j1 * sy + i0], c111 = solid_phi[k1 * sz + j1 * sy + i1];
    float c00 = mix(c000, c100, tx), c10 = mix(c010, c110, tx);
    float c01 = mix(c001, c101, tx), c11 = mix(c011, c111, tx);
    float c0v = mix(c00, c10, ty), c1v = mix(c01, c11, ty);
    float phi = mix(c0v, c1v, tz);
    float pad = 0.35f * P.dx;
    if (phi < pad) {
      float nx_g = mix(mix(c100 - c000, c110 - c010, ty), mix(c101 - c001, c111 - c011, ty), tz);
      float ny_g = mix(c10 - c00, c11 - c01, tz);
      float nz_g = c1v - c0v;
      float len = sqrt(nx_g * nx_g + ny_g * ny_g + nz_g * nz_g);
      float3 n = (len > 1e-8f) ? (float3(nx_g, ny_g, nz_g) / len) : float3(0.0f, 0.0f, 1.0f);
      float push = pad - phi;
      wx += n.x * push; wy += n.y * push; wz += n.z * push;
      float vn = vx * n.x + vy * n.y + vz * n.z;
      if (vn < 0.0f) { vx -= vn * n.x; vy -= vn * n.y; vz -= vn * n.z; }
      vx *= 0.96f; vy *= 0.96f; vz *= 0.96f;
      atomic_fetch_add_explicit(collider_hits, 1u, memory_order_relaxed);
    }
  }

  float bmin_x = P.dmin_x + P.dx * 1.5f, bmax_x = P.dmax_x - P.dx * 1.5f;
  float bmin_y = P.dmin_y + P.dx * 1.5f, bmax_y = P.dmax_y - P.dx * 1.5f;
  float bmin_z = P.dmin_z + P.dx * 1.5f, bmax_z = P.dmax_z - P.dx * 1.5f;
  if (!isfinite(wx)) wx = 0.5f * (bmin_x + bmax_x);
  if (!isfinite(wy)) wy = 0.5f * (bmin_y + bmax_y);
  if (!isfinite(wz)) wz = 0.5f * (bmin_z + bmax_z);
  if (wx < bmin_x) { wx = bmin_x; if (vx < 0.0f) vx = 0.0f; }
  if (wx > bmax_x) { wx = bmax_x; if (vx > 0.0f) vx = 0.0f; }
  if (wy < bmin_y) { wy = bmin_y; if (vy < 0.0f) vy = 0.0f; }
  if (wy > bmax_y) { wy = bmax_y; if (vy > 0.0f) vy = 0.0f; }
  if (wz < bmin_z) { wz = bmin_z; if (vz < 0.0f) vz = 0.0f; }
  if (wz > bmax_z) { wz = bmax_z; if (vz > 0.0f) vz = 0.0f; }

  pos[p * 3 + 0] = wx; pos[p * 3 + 1] = wy; pos[p * 3 + 2] = wz;
  vel[p * 3 + 0] = isfinite(vx) ? vx : 0.0f;
  vel[p * 3 + 1] = isfinite(vy) ? vy : 0.0f;
  vel[p * 3 + 2] = isfinite(vz) ? vz : 0.0f;
}

/* ==================== BFECC STEAM & SMOKE KERNELS ==================== */

inline uint hash_u_s(uint x) {
  x ^= x >> 16u; x *= 0x7feb352du;
  x ^= x >> 15u; x *= 0x846ca68bu;
  return x ^ (x >> 16u);
}

inline float h3_s(int a, int b, int c, uint seed) {
  uint k = uint(a) * 374761393u ^ uint(b) * 668265263u ^ uint(c) * 2147483647u ^ (seed * 1597334677u);
  return float(hash_u_s(k) & 0x00FFFFFFu) / 16777216.0f * 2.0f - 1.0f;
}

inline float vnoise3_s(float x, float y, float z, uint seed) {
  int ix = int(floor(x)), iy = int(floor(y)), iz = int(floor(z));
  float fx = x - float(ix), fy = y - float(iy), fz = z - float(iz);
  float ux = fx * fx * (3.0f - 2.0f * fx);
  float uy = fy * fy * (3.0f - 2.0f * fy);
  float uz = fz * fz * (3.0f - 2.0f * fz);
  float c00 = mix(h3_s(ix, iy, iz, seed), h3_s(ix + 1, iy, iz, seed), ux);
  float c10 = mix(h3_s(ix, iy + 1, iz, seed), h3_s(ix + 1, iy + 1, iz, seed), ux);
  float c01 = mix(h3_s(ix, iy, iz + 1, seed), h3_s(ix + 1, iy, iz + 1, seed), ux);
  float c11 = mix(h3_s(ix, iy + 1, iz + 1, seed), h3_s(ix + 1, iy + 1, iz + 1, seed), ux);
  return mix(mix(c00, c10, uy), mix(c01, c11, uy), uz);
}

inline float3 curl_noise_2oct_s(float x, float y, float z, float t, uint seed) {
  const float eps = 0.04f;
  const float inv2 = 0.5f / eps;
  float3 out = float3(0.0f);
  float amp = 1.0f, freq = 1.0f;
  for (int oct = 0; oct < 2; ++oct) {
    float sx = x * freq + t * 0.45f * freq;
    float sy = y * freq - t * 0.35f * freq;
    float sz = z * freq + t * 0.55f * freq;
    uint sd = seed + uint(oct) * 97u;
    float dpsi_z_dy = (vnoise3_s(sx, sy + eps, sz, sd + 53u) - vnoise3_s(sx, sy - eps, sz, sd + 53u)) * inv2;
    float dpsi_y_dz = (vnoise3_s(sx, sy, sz + eps, sd + 29u) - vnoise3_s(sx, sy, sz - eps, sd + 29u)) * inv2;
    float dpsi_x_dz = (vnoise3_s(sx, sy, sz + eps, sd + 11u) - vnoise3_s(sx, sy, sz - eps, sd + 11u)) * inv2;
    float dpsi_z_dx = (vnoise3_s(sx + eps, sy, sz, sd + 53u) - vnoise3_s(sx - eps, sy, sz, sd + 53u)) * inv2;
    float dpsi_y_dx = (vnoise3_s(sx + eps, sy, sz, sd + 29u) - vnoise3_s(sx - eps, sy, sz, sd + 29u)) * inv2;
    float dpsi_x_dy = (vnoise3_s(sx, sy + eps, sz, sd + 11u) - vnoise3_s(sx, sy - eps, sz, sd + 11u)) * inv2;
    out += amp * float3(dpsi_z_dy - dpsi_y_dz, dpsi_x_dz - dpsi_z_dx, dpsi_y_dx - dpsi_x_dy);
    amp *= 0.5f;
    freq *= 2.1f;
  }
  return out;
}

inline bool steam_solid(constant SteamGpuParams &P, device const uchar *solid, int i, int j, int k) {
  if (i <= 0 || j <= 0 || k <= 0 || i >= P.nx - 1 || j >= P.ny - 1 || k >= P.nz - 1) return true;
  int idx = (k * P.ny + j) * P.nx + i;
  if (solid[idx] != 0) return true;
  if (P.emitter_kind == 1) {
    float pz = P.dmin_z + (float(k) + 0.5f) * P.dx;
    float px = P.dmin_x + (float(i) + 0.5f) * P.dx - P.em_x;
    float py = P.dmin_y + (float(j) + 0.5f) * P.dx - P.em_y;
    if (pz < P.liq_z && (px * px + py * py) <= P.em_r * P.em_r) return true;
  }
  return false;
}

inline float steam_sample(device const float *f, int nx, int ny, int nz, float gx, float gy, float gz) {
  gx = clamp(gx, 0.0f, float(nx - 1) - 1e-4f);
  gy = clamp(gy, 0.0f, float(ny - 1) - 1e-4f);
  gz = clamp(gz, 0.0f, float(nz - 1) - 1e-4f);
  int i0 = int(gx), j0 = int(gy), k0 = int(gz);
  int i1 = min(nx - 1, i0 + 1), j1 = min(ny - 1, j0 + 1), k1 = min(nz - 1, k0 + 1);
  float tx = gx - float(i0), ty = gy - float(j0), tz = gz - float(k0);
  int sy = nx, sz = nx * ny;
  float c00 = mix(f[k0 * sz + j0 * sy + i0], f[k0 * sz + j0 * sy + i1], tx);
  float c10 = mix(f[k0 * sz + j1 * sy + i0], f[k0 * sz + j1 * sy + i1], tx);
  float c01 = mix(f[k1 * sz + j0 * sy + i0], f[k1 * sz + j0 * sy + i1], tx);
  float c11 = mix(f[k1 * sz + j1 * sy + i0], f[k1 * sz + j1 * sy + i1], tx);
  return mix(mix(c00, c10, ty), mix(c01, c11, ty), tz);
}

kernel void k_steam_inject_forces(
    device float *u [[buffer(0)]],
    device float *v [[buffer(1)]],
    device float *w [[buffer(2)]],
    device float *dens [[buffer(3)]],
    device float *temp [[buffer(4)]],
    device float *fuel [[buffer(5)]],
    device const uchar *solid [[buffer(6)]],
    constant SteamGpuParams &P [[buffer(7)]],
    uint3 gid [[thread_position_in_grid]])
{
  int i = int(gid.x), j = int(gid.y), k = int(gid.z);
  if (i >= P.nx || j >= P.ny || k >= P.nz) return;
  int idx = (k * P.ny + j) * P.nx + i;
  if (steam_solid(P, solid, i, j, k)) { u[idx] = v[idx] = w[idx] = 0.0f; return; }
  float px = P.dmin_x + (float(i) + 0.5f) * P.dx;
  float py = P.dmin_y + (float(j) + 0.5f) * P.dx;
  float pz = P.dmin_z + (float(k) + 0.5f) * P.dx;
  float emit_w = 0.0f;
  if (P.emitter_kind == 1) {
    float rx = px - P.em_x, ry = py - P.em_y;
    float r2 = rx * rx + ry * ry;
    float dz = pz - P.liq_z;
    if (r2 <= P.em_r * P.em_r && dz >= 0.0f && dz <= P.dx * 4.0f) {
      float n = 0.55f + 0.45f * vnoise3_s(px / max(P.dx * 6.0f, 1e-4f) + P.sim_time * 0.9f,
                                          py / max(P.dx * 6.0f, 1e-4f) - P.sim_time * 0.7f,
                                          P.sim_time * 1.3f, uint(P.seed));
      emit_w = ss_f(P.em_r, P.em_r * 0.25f, sqrt(r2)) * ss_f(P.dx * 4.0f, 0.0f, dz) * clamp(n, 0.15f, 1.35f);
    }
  } else {
    float rx = px - P.em_x, ry = py - P.em_y, rz = pz - P.em_z;
    if (rx * rx + ry * ry + rz * rz <= P.em_r * P.em_r) emit_w = 1.0f;
  }
  if (emit_w > 0.0f) {
    dens[idx] = clamp(dens[idx] + P.emit_dens * emit_w * P.dt * 12.0f, 0.0f, 5.0f);
    temp[idx] = clamp(temp[idx] + P.emit_temp * emit_w * P.dt * 12.0f, 0.0f, 4.0f);
    if (P.is_fire) fuel[idx] = clamp(fuel[idx] + P.fuel_rate * emit_w * P.dt * 8.0f, 0.0f, 2.0f);
  }
  if (P.is_fire && fuel[idx] > 1e-4f && temp[idx] > 0.2f) {
    float burn = min(fuel[idx], 0.35f * P.dt * 24.0f);
    fuel[idx] -= burn; temp[idx] += burn * 2.2f; dens[idx] += burn * 0.35f;
  }
  float th = min(temp[idx], 2.0f);
  w[idx] += P.dt * (P.buoyancy * th - 0.12f * dens[idx]);
  u[idx] += P.dt * P.drift_x; v[idx] += P.dt * P.drift_y; w[idx] += P.dt * P.drift_z;
  if (P.curl_strength > 1e-5f && (dens[idx] > 0.01f || th > 0.05f)) {
    float sc = 1.0f / max(P.dx * 10.0f, 1e-4f);
    float3 cn = curl_noise_2oct_s(px * sc, py * sc, pz * sc, P.sim_time, uint(P.seed));
    u[idx] += P.dt * P.curl_strength * cn.x;
    v[idx] += P.dt * P.curl_strength * cn.y;
    w[idx] += P.dt * P.curl_strength * cn.z;
  }
  if (P.stream_active && P.st_r > 1e-5f && pz > P.liq_z) {
    float sx = px - P.st_x, sy_ = py - P.st_y;
    if (sx * sx + sy_ * sy_ <= P.st_r * P.st_r) {
      w[idx] += clamp(P.dt * 12.0f, 0.0f, 0.7f) * (P.st_vz - w[idx]);
    }
  }
}

kernel void k_steam_vort_curl(
    device const float *u [[buffer(0)]],
    device const float *v [[buffer(1)]],
    device const float *w [[buffer(2)]],
    device float *wx [[buffer(3)]],
    device float *wy [[buffer(4)]],
    device float *wz [[buffer(5)]],
    device float *omag [[buffer(6)]],
    constant SteamGpuParams &P [[buffer(7)]],
    uint3 gid [[thread_position_in_grid]])
{
  int i = int(gid.x), j = int(gid.y), k = int(gid.z);
  if (i <= 0 || j <= 0 || k <= 0 || i >= P.nx - 1 || j >= P.ny - 1 || k >= P.nz - 1) return;
  int sy = P.nx, sz = P.nx * P.ny;
  int idx = k * sz + j * sy + i;
  float inv2 = 0.5f * P.inv_dx;
  float ox = inv2 * ((w[idx + sy] - w[idx - sy]) - (v[idx + sz] - v[idx - sz]));
  float oy = inv2 * ((u[idx + sz] - u[idx - sz]) - (w[idx + 1] - w[idx - 1]));
  float oz = inv2 * ((v[idx + 1] - v[idx - 1]) - (u[idx + sy] - u[idx - sy]));
  wx[idx] = ox; wy[idx] = oy; wz[idx] = oz;
  omag[idx] = sqrt(ox * ox + oy * oy + oz * oz) + 1e-6f;
}

kernel void k_steam_vort_force(
    device float *u [[buffer(0)]],
    device float *v [[buffer(1)]],
    device float *w [[buffer(2)]],
    device const float *wx [[buffer(3)]],
    device const float *wy [[buffer(4)]],
    device const float *wz [[buffer(5)]],
    device const float *omag [[buffer(6)]],
    device const uchar *solid [[buffer(7)]],
    constant SteamGpuParams &P [[buffer(8)]],
    uint3 gid [[thread_position_in_grid]])
{
  int i = int(gid.x), j = int(gid.y), k = int(gid.z);
  if (steam_solid(P, solid, i, j, k)) return;
  int sy = P.nx, sz = P.nx * P.ny;
  int idx = k * sz + j * sy + i;
  float inv2 = 0.5f * P.inv_dx;
  float gx = inv2 * (omag[idx + 1] - omag[idx - 1]);
  float gy = inv2 * (omag[idx + sy] - omag[idx - sy]);
  float gz = inv2 * (omag[idx + sz] - omag[idx - sz]);
  float gl = sqrt(gx * gx + gy * gy + gz * gz) + 1e-6f;
  gx /= gl; gy /= gl; gz /= gl;
  float sv = P.dt * P.vorticity * P.dx;
  u[idx] += sv * (gy * wz[idx] - gz * wy[idx]);
  v[idx] += sv * (gz * wx[idx] - gx * wz[idx]);
  w[idx] += sv * (gx * wy[idx] - gy * wx[idx]);
}

kernel void k_steam_div(
    device const float *u [[buffer(0)]],
    device const float *v [[buffer(1)]],
    device const float *w [[buffer(2)]],
    device const uchar *solid [[buffer(3)]],
    device float *div [[buffer(4)]],
    device float *p0 [[buffer(5)]],
    constant SteamGpuParams &P [[buffer(6)]],
    uint3 gid [[thread_position_in_grid]])
{
  int i = int(gid.x), j = int(gid.y), k = int(gid.z);
  if (i >= P.nx || j >= P.ny || k >= P.nz) return;
  int sy = P.nx, sz = P.nx * P.ny;
  int idx = k * sz + j * sy + i;
  p0[idx] = 0.0f;
  if (steam_solid(P, solid, i, j, k)) { div[idx] = 0.0f; return; }
  div[idx] = -0.5f * P.dx * ((u[idx + 1] - u[idx - 1]) + (v[idx + sy] - v[idx - sy]) + (w[idx + sz] - w[idx - sz]));
}

kernel void k_steam_jacobi(
    device const float *div [[buffer(0)]],
    device const float *p_in [[buffer(1)]],
    device float *p_out [[buffer(2)]],
    device const uchar *solid [[buffer(3)]],
    constant SteamGpuParams &P [[buffer(4)]],
    uint3 gid [[thread_position_in_grid]])
{
  int i = int(gid.x), j = int(gid.y), k = int(gid.z);
  if (i >= P.nx || j >= P.ny || k >= P.nz) return;
  int sy = P.nx, sz = P.nx * P.ny;
  int idx = k * sz + j * sy + i;
  if (steam_solid(P, solid, i, j, k)) { p_out[idx] = 0.0f; return; }
  float pc = p_in[idx];
  float s = div[idx];
  s += steam_solid(P, solid, i - 1, j, k) ? pc : p_in[idx - 1];
  s += steam_solid(P, solid, i + 1, j, k) ? pc : p_in[idx + 1];
  s += steam_solid(P, solid, i, j - 1, k) ? pc : p_in[idx - sy];
  s += steam_solid(P, solid, i, j + 1, k) ? pc : p_in[idx + sy];
  s += steam_solid(P, solid, i, j, k - 1) ? pc : p_in[idx - sz];
  s += steam_solid(P, solid, i, j, k + 1) ? pc : p_in[idx + sz];
  p_out[idx] = s / 6.0f;
}

kernel void k_steam_grad_sub(
    device float *u [[buffer(0)]],
    device float *v [[buffer(1)]],
    device float *w [[buffer(2)]],
    device const float *p [[buffer(3)]],
    device const uchar *solid [[buffer(4)]],
    constant SteamGpuParams &P [[buffer(5)]],
    uint3 gid [[thread_position_in_grid]])
{
  int i = int(gid.x), j = int(gid.y), k = int(gid.z);
  if (i >= P.nx || j >= P.ny || k >= P.nz) return;
  int sy = P.nx, sz = P.nx * P.ny;
  int idx = k * sz + j * sy + i;
  if (steam_solid(P, solid, i, j, k)) { u[idx] = v[idx] = w[idx] = 0.0f; return; }
  float pc = p[idx], inv2 = 0.5f * P.inv_dx;
  u[idx] -= inv2 * ((steam_solid(P, solid, i + 1, j, k) ? pc : p[idx + 1]) - (steam_solid(P, solid, i - 1, j, k) ? pc : p[idx - 1]));
  v[idx] -= inv2 * ((steam_solid(P, solid, i, j + 1, k) ? pc : p[idx + sy]) - (steam_solid(P, solid, i, j - 1, k) ? pc : p[idx - sy]));
  w[idx] -= inv2 * ((steam_solid(P, solid, i, j, k + 1) ? pc : p[idx + sz]) - (steam_solid(P, solid, i, j, k - 1) ? pc : p[idx - sz]));
}

kernel void k_steam_advect_vel_rk2(
    device const float *u [[buffer(0)]],
    device const float *v [[buffer(1)]],
    device const float *w [[buffer(2)]],
    device float *u2 [[buffer(3)]],
    device float *v2 [[buffer(4)]],
    device float *w2 [[buffer(5)]],
    device const uchar *solid [[buffer(6)]],
    constant SteamGpuParams &P [[buffer(7)]],
    uint3 gid [[thread_position_in_grid]])
{
  int i = int(gid.x), j = int(gid.y), k = int(gid.z);
  if (i >= P.nx || j >= P.ny || k >= P.nz) return;
  int idx = (k * P.ny + j) * P.nx + i;
  if (steam_solid(P, solid, i, j, k)) { u2[idx] = v2[idx] = w2[idx] = 0.0f; return; }
  float mx = float(i) - 0.5f * P.dt * P.inv_dx * u[idx];
  float my = float(j) - 0.5f * P.dt * P.inv_dx * v[idx];
  float mz = float(k) - 0.5f * P.dt * P.inv_dx * w[idx];
  float mu = steam_sample(u, P.nx, P.ny, P.nz, mx, my, mz);
  float mv = steam_sample(v, P.nx, P.ny, P.nz, mx, my, mz);
  float mw = steam_sample(w, P.nx, P.ny, P.nz, mx, my, mz);
  float bx = float(i) - P.dt * P.inv_dx * mu;
  float by = float(j) - P.dt * P.inv_dx * mv;
  float bz = float(k) - P.dt * P.inv_dx * mw;
  u2[idx] = steam_sample(u, P.nx, P.ny, P.nz, bx, by, bz);
  v2[idx] = steam_sample(v, P.nx, P.ny, P.nz, bx, by, bz);
  w2[idx] = steam_sample(w, P.nx, P.ny, P.nz, bx, by, bz);
}

kernel void k_steam_advect_fwd(
    device const float *src [[buffer(0)]],
    device const float *u [[buffer(1)]],
    device const float *v [[buffer(2)]],
    device const float *w [[buffer(3)]],
    device const uchar *solid [[buffer(4)]],
    device float *fwd [[buffer(5)]],
    constant SteamGpuParams &P [[buffer(6)]],
    uint3 gid [[thread_position_in_grid]])
{
  int i = int(gid.x), j = int(gid.y), k = int(gid.z);
  if (i >= P.nx || j >= P.ny || k >= P.nz) return;
  int idx = (k * P.ny + j) * P.nx + i;
  if (steam_solid(P, solid, i, j, k)) { fwd[idx] = 0.0f; return; }
  float bx = float(i) - P.dt * P.inv_dx * u[idx];
  float by = float(j) - P.dt * P.inv_dx * v[idx];
  float bz = float(k) - P.dt * P.inv_dx * w[idx];
  fwd[idx] = steam_sample(src, P.nx, P.ny, P.nz, bx, by, bz) * (P.use_bfecc ? 1.0f : P.decay_d);
}

kernel void k_steam_advect_bwd(
    device const float *fwd [[buffer(0)]],
    device const float *u [[buffer(1)]],
    device const float *v [[buffer(2)]],
    device const float *w [[buffer(3)]],
    device float *bwd [[buffer(4)]],
    constant SteamGpuParams &P [[buffer(5)]],
    uint3 gid [[thread_position_in_grid]])
{
  int i = int(gid.x), j = int(gid.y), k = int(gid.z);
  if (i >= P.nx || j >= P.ny || k >= P.nz) return;
  int idx = (k * P.ny + j) * P.nx + i;
  float fx = float(i) + P.dt * P.inv_dx * u[idx];
  float fy = float(j) + P.dt * P.inv_dx * v[idx];
  float fz = float(k) + P.dt * P.inv_dx * w[idx];
  bwd[idx] = steam_sample(fwd, P.nx, P.ny, P.nz, fx, fy, fz);
}

kernel void k_steam_bfecc_clamp(
    device const float *src [[buffer(0)]],
    device const float *fwd [[buffer(1)]],
    device const float *bwd [[buffer(2)]],
    device const float *u [[buffer(3)]],
    device const float *v [[buffer(4)]],
    device const float *w [[buffer(5)]],
    device const uchar *solid [[buffer(6)]],
    device float *dst [[buffer(7)]],
    constant SteamGpuParams &P [[buffer(8)]],
    uint3 gid [[thread_position_in_grid]])
{
  int i = int(gid.x), j = int(gid.y), k = int(gid.z);
  if (i >= P.nx || j >= P.ny || k >= P.nz) return;
  int idx = (k * P.ny + j) * P.nx + i;
  if (steam_solid(P, solid, i, j, k)) { dst[idx] = 0.0f; return; }
  float bx = clamp(float(i) - P.dt * P.inv_dx * u[idx], 0.0f, float(P.nx - 1) - 1e-4f);
  float by = clamp(float(j) - P.dt * P.inv_dx * v[idx], 0.0f, float(P.ny - 1) - 1e-4f);
  float bz = clamp(float(k) - P.dt * P.inv_dx * w[idx], 0.0f, float(P.nz - 1) - 1e-4f);
  int i0 = int(bx), j0 = int(by), k0 = int(bz);
  int i1 = min(P.nx - 1, i0 + 1), j1 = min(P.ny - 1, j0 + 1), k1 = min(P.nz - 1, k0 + 1);
  int sy = P.nx, sz = P.nx * P.ny;
  float lo = 1e30f, hi = -1e30f;
  for (int ck = k0; ck <= k1; ++ck)
    for (int cj = j0; cj <= j1; ++cj)
      for (int ci = i0; ci <= i1; ++ci) {
        float val = src[ck * sz + cj * sy + ci];
        lo = min(lo, val); hi = max(hi, val);
      }
  float corr = fwd[idx] + 0.5f * (src[idx] - bwd[idx]);
  dst[idx] = clamp(corr, lo, hi) * P.decay_d;
}
)MSL";
