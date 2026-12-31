/* SPDX-FileCopyrightText: 2026 espresso-pour-sim contributors (MIT reference math)
 * SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later
 *
 * NVIDIA CUDA & AMD HIP (via gpu_sim_hip.hip shim) GPU compute backend for Angelo v4.1.0:
 *  - Sparse 8x8x8-Tiled APIC Liquid (P2G w/ atomicAdd, forces/foam, viscosity, blur/curvature,
 *    Ghost-Fluid Capillary Pressure RBGS, velocity extrapolation, RK2 G2P advection)
 *  - Dense 3D BFECC/MacCormack Steam & Smoke (liquid-surface wisps, curl noise,
 *    vorticity confinement, stream entrainment, Neumann Jacobi projection, BFECC clamp)
 */

#ifdef ANGELO_GPUSIM_HAS_CUDA

#include "angelo_apic_fluid_api.h"
#include "gpu_sim_apic_fluid_internal.h"

#if !defined(ANGELO_GPUSIM_HIP_BUILD) && !defined(__HIP_PLATFORM_AMD__)
#  include <cuda_runtime.h>
#endif

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <new>
#include <vector>

namespace angelo_apic_cu {

constexpr int32_t kTileSide = 8;
constexpr int32_t kTileCells = 512;
constexpr float kPi = 3.14159265358979323846f;

struct ApicCuParams {
  int32_t nx, ny, nz;
  int32_t bx, by, bz;
  int32_t active_tiles;
  int32_t count;
  int32_t particles_per_cell;
  int32_t has_solid;
  int32_t spout_on;
  int32_t rb_color;
  float dx, inv_dx, dt;
  float dmin_x, dmin_y, dmin_z;
  float dmax_x, dmax_y, dmax_z;
  float gx, gy, gz;
  float rest_density, surface_tension, sigma_coeff;
  float nu, foam_nu, foam_drag_lin, foam_drag_quad, foam_reach, foam_ramp;
  float pool_z, vol_k;
  float inflow_x, inflow_y, inflow_z, inflow_r;
  float inflow_vx, inflow_vy, inflow_vz;
  float pcg_tol;
  float _pad0;
};

struct ApicCuPcgState {
  float rz;
  float dAp;
  float alpha;
  float beta;
  float r0_inf;
  float r_inf;
  float max_div;
  float max_speed2;
  int32_t converged;
  int32_t iters;
  int32_t total_iters;
  int32_t num_groups;
  uint32_t collider_hits;
  uint32_t slow_count;
  uint32_t _pad[2];
};

struct SteamCuParams {
  int32_t nx, ny, nz;
  int32_t emitter_kind, stream_active, is_fire, seed, use_bfecc;
  float dx, inv_dx, dt, sim_time;
  float dmin_x, dmin_y, dmin_z;
  float buoyancy, vorticity, curl_strength, fuel_rate;
  float decay_d, decay_t, decay_f;
  float drift_x, drift_y, drift_z;
  float em_x, em_y, em_z, em_r, emit_dens, emit_temp;
  float st_x, st_y, st_r, st_vz, liq_z;
};

__device__ __forceinline__ float clamp_d(float x, float lo, float hi)
{
  return x < lo ? lo : (x > hi ? hi : x);
}

__device__ __forceinline__ float ss_d(float a, float b, float x)
{
  if (fabsf(b - a) < 1e-12f) return x >= b ? 1.0f : 0.0f;
  float t = clamp_d((x - a) / (b - a), 0.0f, 1.0f);
  return t * t * (3.0f - 2.0f * t);
}

__device__ __forceinline__ int cell_slot_d(const ApicCuParams &P, const int *tile_map, int i, int j, int k)
{
  if (i < 0 || j < 0 || k < 0 || i >= P.nx || j >= P.ny || k >= P.nz) return -1;
  int tid = tile_map[((k >> 3) * P.by + (j >> 3)) * P.bx + (i >> 3)];
  if (tid < 0) return -1;
  return tid * kTileCells + (((k & 7) << 6) | ((j & 7) << 3) | (i & 7));
}

__device__ __forceinline__ float solid_open_d(const ApicCuParams &P, const float *so, int i, int j, int k)
{
  if (!P.has_solid) return 1.0f;
  if (i < 0 || j < 0 || k < 0 || i >= P.nx || j >= P.ny || k >= P.nz) return 0.0f;
  return so[(k * P.ny + j) * P.nx + i];
}

__global__ void cu_apic_mark_tiles(const float *pos, uint32_t *mark_buf, ApicCuParams P)
{
  int p = blockIdx.x * blockDim.x + threadIdx.x;
  if (p >= P.count) return;
  float px = pos[p * 3 + 0], py = pos[p * 3 + 1], pz = pos[p * 3 + 2];
  if (!isfinite(px) || !isfinite(py) || !isfinite(pz)) return;
  float inv_tile = P.inv_dx * 0.125f;
  int tx = max(0, min(P.bx - 1, int(floorf((px - P.dmin_x) * inv_tile))));
  int ty = max(0, min(P.by - 1, int(floorf((py - P.dmin_y) * inv_tile))));
  int tz = max(0, min(P.bz - 1, int(floorf((pz - P.dmin_z) * inv_tile))));
  for (int dz = -1; dz <= 1; ++dz) {
    int nz = tz + dz;
    if (nz < 0 || nz >= P.bz) continue;
    for (int dy = -1; dy <= 1; ++dy) {
      int ny = ty + dy;
      if (ny < 0 || ny >= P.by) continue;
      for (int dx_ = -1; dx_ <= 1; ++dx_) {
        int nx_ = tx + dx_;
        if (nx_ < 0 || nx_ >= P.bx) continue;
        mark_buf[(nz * P.by + ny) * P.bx + nx_] = 1u;
      }
    }
  }
}

__global__ void cu_apic_zero(float *u, float *v, float *w, float *uw, float *vw, float *ww,
                             float *rho, float *age_g, int n)
{
  int idx = blockIdx.x * blockDim.x + threadIdx.x;
  if (idx >= n) return;
  u[idx] = 0.0f; v[idx] = 0.0f; w[idx] = 0.0f;
  uw[idx] = 0.0f; vw[idx] = 0.0f; ww[idx] = 0.0f;
  rho[idx] = 0.0f; age_g[idx] = 0.0f;
}

__global__ void cu_apic_p2g(const float *pos, const float *vel, const float *C, const float *age,
                            const int *tile_map, float *u, float *v, float *w,
                            float *uw, float *vw, float *ww, float *rho, float *age_g,
                            ApicCuParams P)
{
  int p = blockIdx.x * blockDim.x + threadIdx.x;
  if (p >= P.count) return;
  float px_c = (pos[p * 3 + 0] - P.dmin_x) * P.inv_dx;
  float py_c = (pos[p * 3 + 1] - P.dmin_y) * P.inv_dx;
  float pz_c = (pos[p * 3 + 2] - P.dmin_z) * P.inv_dx;
  float vx = vel[p * 3 + 0], vy = vel[p * 3 + 1], vz = vel[p * 3 + 2];
  const float *Cp = C + p * 9;
  float pa = age[p];

  /* U */
  {
    float gx = px_c, gy = py_c - 0.5f, gz = pz_c - 0.5f;
    int i0 = int(floorf(gx)), j0 = int(floorf(gy)), k0 = int(floorf(gz));
    float fx = gx - float(i0), fy = gy - float(j0), fz = gz - float(k0);
    float wx[2] = {1.0f - fx, fx}, wy[2] = {1.0f - fy, fy}, wz[2] = {1.0f - fz, fz};
    for (int dk = 0; dk < 2; ++dk)
      for (int dj = 0; dj < 2; ++dj)
        for (int di = 0; di < 2; ++di) {
          int s = cell_slot_d(P, tile_map, i0 + di, j0 + dj, k0 + dk);
          if (s < 0) continue;
          float wt = wx[di] * wy[dj] * wz[dk];
          float dxf = (float(i0 + di) - px_c) * P.dx;
          float dyf = (float(j0 + dj) + 0.5f - py_c) * P.dx;
          float dzf = (float(k0 + dk) + 0.5f - pz_c) * P.dx;
          atomicAdd(&u[s], wt * (vx + Cp[0] * dxf + Cp[1] * dyf + Cp[2] * dzf));
          atomicAdd(&uw[s], wt);
        }
  }
  /* V */
  {
    float gx = px_c - 0.5f, gy = py_c, gz = pz_c - 0.5f;
    int i0 = int(floorf(gx)), j0 = int(floorf(gy)), k0 = int(floorf(gz));
    float fx = gx - float(i0), fy = gy - float(j0), fz = gz - float(k0);
    float wx[2] = {1.0f - fx, fx}, wy[2] = {1.0f - fy, fy}, wz[2] = {1.0f - fz, fz};
    for (int dk = 0; dk < 2; ++dk)
      for (int dj = 0; dj < 2; ++dj)
        for (int di = 0; di < 2; ++di) {
          int s = cell_slot_d(P, tile_map, i0 + di, j0 + dj, k0 + dk);
          if (s < 0) continue;
          float wt = wx[di] * wy[dj] * wz[dk];
          float dxf = (float(i0 + di) + 0.5f - px_c) * P.dx;
          float dyf = (float(j0 + dj) - py_c) * P.dx;
          float dzf = (float(k0 + dk) + 0.5f - pz_c) * P.dx;
          atomicAdd(&v[s], wt * (vy + Cp[3] * dxf + Cp[4] * dyf + Cp[5] * dzf));
          atomicAdd(&vw[s], wt);
        }
  }
  /* W */
  {
    float gx = px_c - 0.5f, gy = py_c - 0.5f, gz = pz_c;
    int i0 = int(floorf(gx)), j0 = int(floorf(gy)), k0 = int(floorf(gz));
    float fx = gx - float(i0), fy = gy - float(j0), fz = gz - float(k0);
    float wx[2] = {1.0f - fx, fx}, wy[2] = {1.0f - fy, fy}, wz[2] = {1.0f - fz, fz};
    for (int dk = 0; dk < 2; ++dk)
      for (int dj = 0; dj < 2; ++dj)
        for (int di = 0; di < 2; ++di) {
          int s = cell_slot_d(P, tile_map, i0 + di, j0 + dj, k0 + dk);
          if (s < 0) continue;
          float wt = wx[di] * wy[dj] * wz[dk];
          float dxf = (float(i0 + di) + 0.5f - px_c) * P.dx;
          float dyf = (float(j0 + dj) + 0.5f - py_c) * P.dx;
          float dzf = (float(k0 + dk) - pz_c) * P.dx;
          atomicAdd(&w[s], wt * (vz + Cp[6] * dxf + Cp[7] * dyf + Cp[8] * dzf));
          atomicAdd(&ww[s], wt);
        }
  }
  /* Rho & age */
  {
    float p_vol = 1.0f / float(P.particles_per_cell > 0 ? P.particles_per_cell : 1);
    float cx = px_c - 0.5f, cy = py_c - 0.5f, cz = pz_c - 0.5f;
    int i0 = int(floorf(cx)), j0 = int(floorf(cy)), k0 = int(floorf(cz));
    float fx = cx - float(i0), fy = cy - float(j0), fz = cz - float(k0);
    float wx[2] = {1.0f - fx, fx}, wy[2] = {1.0f - fy, fy}, wz[2] = {1.0f - fz, fz};
    for (int dk = 0; dk < 2; ++dk)
      for (int dj = 0; dj < 2; ++dj)
        for (int di = 0; di < 2; ++di) {
          int s = cell_slot_d(P, tile_map, i0 + di, j0 + dj, k0 + dk);
          if (s < 0) continue;
          float wt = wx[di] * wy[dj] * wz[dk] * p_vol;
          atomicAdd(&rho[s], wt);
          atomicAdd(&age_g[s], wt * pa);
        }
  }
}

__global__ void cu_apic_norm_forces(const int *tile_coords, float *u, float *v, float *w,
                                    const float *uw, const float *vw, const float *ww,
                                    const float *rho, float *age_g,
                                    uint8_t *vu, uint8_t *vv, uint8_t *vw_f,
                                    float *c2, const float *solid_open, ApicCuParams P)
{
  int slot = blockIdx.x * blockDim.x + threadIdx.x;
  if (slot >= P.active_tiles * kTileCells) return;
  int tid = slot / kTileCells;
  int local = slot - tid * kTileCells;
  int i = tile_coords[tid * 3 + 0] * kTileSide + (local & 7);
  int j = tile_coords[tid * 3 + 1] * kTileSide + ((local >> 3) & 7);
  int k = tile_coords[tid * 3 + 2] * kTileSide + ((local >> 6) & 7);
  float wz = P.dmin_z + (float(k) + 0.5f) * P.dx;
  float reach = fmaxf(P.dx, P.foam_reach);
  float in_pool = P.foam_ramp * ss_d(P.pool_z + reach, P.pool_z - reach * 0.5f, wz);

  if (uw[slot] > 1e-6f) {
    float val = u[slot] / uw[slot] + P.dt * P.gx;
    if (in_pool > 1e-4f) val /= (1.0f + P.dt * in_pool * (P.foam_drag_lin + P.foam_drag_quad * fabsf(val)));
    u[slot] = val; vu[slot] = 1;
  } else { u[slot] = 0.0f; vu[slot] = 0; }
  if (vw[slot] > 1e-6f) {
    float val = v[slot] / vw[slot] + P.dt * P.gy;
    if (in_pool > 1e-4f) val /= (1.0f + P.dt * in_pool * (P.foam_drag_lin + P.foam_drag_quad * fabsf(val)));
    v[slot] = val; vv[slot] = 1;
  } else { v[slot] = 0.0f; vv[slot] = 0; }
  if (ww[slot] > 1e-6f) {
    float val = w[slot] / ww[slot] + P.dt * P.gz;
    if (in_pool > 1e-4f) val /= (1.0f + P.dt * in_pool * (P.foam_drag_lin + P.foam_drag_quad * fabsf(val)));
    w[slot] = val; vw_f[slot] = 1;
  } else { w[slot] = 0.0f; vw_f[slot] = 0; }
  if (rho[slot] > 1e-6f) age_g[slot] /= rho[slot];
  c2[slot] = fminf(1.0f, rho[slot]) * solid_open_d(P, solid_open, i, j, k);
}

__global__ void cu_apic_viscosity(const int *tile_coords, const int *tile_map,
                                  const float *u, const float *v, const float *w,
                                  const uint8_t *vu, const uint8_t *vv, const uint8_t *vw_f,
                                  float *u2, float *v2, float *w2, ApicCuParams P)
{
  int slot = blockIdx.x * blockDim.x + threadIdx.x;
  if (slot >= P.active_tiles * kTileCells) return;
  int tid = slot / kTileCells, local = slot - tid * kTileCells;
  int i = tile_coords[tid * 3 + 0] * kTileSide + (local & 7);
  int j = tile_coords[tid * 3 + 1] * kTileSide + ((local >> 3) & 7);
  int k = tile_coords[tid * 3 + 2] * kTileSide + ((local >> 6) & 7);
  float wz = P.dmin_z + (float(k) + 0.5f) * P.dx;
  float reach = fmaxf(P.dx, P.foam_reach);
  float in_pool = P.foam_ramp * ss_d(P.pool_z + reach, P.pool_z - reach * 0.5f, wz);
  float nu = P.nu + in_pool * (P.foam_nu - P.nu);
  float coeff = clamp_d(nu * P.dt * P.inv_dx * P.inv_dx, 0.0f, 0.14f);
  const int ox[6] = {1,-1,0,0,0,0}, oy[6] = {0,0,1,-1,0,0}, oz[6] = {0,0,0,0,1,-1};
  float uc = u[slot], vc = v[slot], wc = w[slot], lu = 0.0f, lv = 0.0f, lw = 0.0f;
  for (int m = 0; m < 6; ++m) {
    int ns = cell_slot_d(P, tile_map, i + ox[m], j + oy[m], k + oz[m]);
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

__global__ void cu_apic_extrapolate(const int *tile_coords, const int *tile_map,
                                    const float *u, const float *v, const float *w,
                                    const uint8_t *vu, const uint8_t *vv, const uint8_t *vw_f,
                                    float *u2, float *v2, float *w2,
                                    uint8_t *vu2, uint8_t *vv2, uint8_t *vw2, ApicCuParams P)
{
  int slot = blockIdx.x * blockDim.x + threadIdx.x;
  if (slot >= P.active_tiles * kTileCells) return;
  int tid = slot / kTileCells;
  int local = slot - tid * kTileCells;
  int i = tile_coords[tid * 3 + 0] * kTileSide + (local & 7);
  int j = tile_coords[tid * 3 + 1] * kTileSide + ((local >> 3) & 7);
  int k = tile_coords[tid * 3 + 2] * kTileSide + ((local >> 6) & 7);
  const int ox[6] = {1,-1,0,0,0,0}, oy[6] = {0,0,1,-1,0,0}, oz[6] = {0,0,0,0,1,-1};
  if (vu[slot]) { u2[slot] = u[slot]; vu2[slot] = 1; }
  else {
    float s = 0.0f; int c = 0;
    for (int m = 0; m < 6; ++m) { int ns = cell_slot_d(P, tile_map, i + ox[m], j + oy[m], k + oz[m]); if (ns >= 0 && vu[ns]) { s += u[ns]; ++c; } }
    u2[slot] = c ? (s / float(c)) : 0.0f; vu2[slot] = c ? 1 : 0;
  }
  if (vv[slot]) { v2[slot] = v[slot]; vv2[slot] = 1; }
  else {
    float s = 0.0f; int c = 0;
    for (int m = 0; m < 6; ++m) { int ns = cell_slot_d(P, tile_map, i + ox[m], j + oy[m], k + oz[m]); if (ns >= 0 && vv[ns]) { s += v[ns]; ++c; } }
    v2[slot] = c ? (s / float(c)) : 0.0f; vv2[slot] = c ? 1 : 0;
  }
  if (vw_f[slot]) { w2[slot] = w[slot]; vw2[slot] = 1; }
  else {
    float s = 0.0f; int c = 0;
    for (int m = 0; m < 6; ++m) { int ns = cell_slot_d(P, tile_map, i + ox[m], j + oy[m], k + oz[m]); if (ns >= 0 && vw_f[ns]) { s += w[ns]; ++c; } }
    w2[slot] = c ? (s / float(c)) : 0.0f; vw2[slot] = c ? 1 : 0;
  }
}

__global__ void cu_apic_solid_bc(const int *tile_coords, const float *solid_open,
                                 float *u, float *v, float *w, ApicCuParams P)
{
  int slot = blockIdx.x * blockDim.x + threadIdx.x;
  if (slot >= P.active_tiles * kTileCells) return;
  int tid = slot / kTileCells;
  int local = slot - tid * kTileCells;
  int i = tile_coords[tid * 3 + 0] * kTileSide + (local & 7);
  int j = tile_coords[tid * 3 + 1] * kTileSide + ((local >> 3) & 7);
  int k = tile_coords[tid * 3 + 2] * kTileSide + ((local >> 6) & 7);
  float oc = solid_open_d(P, solid_open, i, j, k);
  if (i <= 1 || i >= P.nx - 1 || oc < 0.05f || solid_open_d(P, solid_open, i - 1, j, k) < 0.05f) u[slot] = 0.0f;
  if (j <= 1 || j >= P.ny - 1 || oc < 0.05f || solid_open_d(P, solid_open, i, j - 1, k) < 0.05f) v[slot] = 0.0f;
  if (k <= 1 || k >= P.nz - 1 || oc < 0.05f || solid_open_d(P, solid_open, i, j, k - 1) < 0.05f) w[slot] = 0.0f;
  if (P.spout_on) {
    float wx = P.dmin_x + (float(i) + 0.5f) * P.dx;
    float wy = P.dmin_y + (float(j) + 0.5f) * P.dx;
    float wz = P.dmin_z + float(k) * P.dx;
    float rx = wx - P.inflow_x, ry = wy - P.inflow_y, rr = P.inflow_r + P.dx;
    if ((rx * rx + ry * ry) <= rr * rr && fabsf(wz - P.inflow_z) <= 1.5f * P.dx) w[slot] = P.inflow_vz;
  }
}

__global__ void cu_apic_blur(const int *tile_coords, const int *tile_map, const float *solid_open,
                             const float *src, float *dst, uint8_t *fmask, ApicCuParams P)
{
  int slot = blockIdx.x * blockDim.x + threadIdx.x;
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
        float oc = solid_open_d(P, solid_open, i + dx, j + dy, k + dz);
        den += wt * oc;
        int ns = cell_slot_d(P, tile_map, i + dx, j + dy, k + dz);
        if (ns >= 0) num += wt * src[ns];
      }
    }
  }
  float val = (den > 1e-4f) ? clamp_d(num / den, 0.0f, 1.0f) : 0.0f;
  dst[slot] = (P.rb_color == 2) ? clamp_d(0.5f * src[slot] + 0.5f * val, 0.0f, 1.0f) : val;
  if (P.rb_color == 0) fmask[slot] = (val >= 0.5f && solid_open_d(P, solid_open, i, j, k) > 0.05f) ? 1 : 0;
}

__device__ __forceinline__ void grad_norm_d(const ApicCuParams &P, const int *tile_map, const float *c2,
                                            int i, int j, int k, float &nx, float &ny, float &nz)
{
  int sxp = cell_slot_d(P, tile_map, i + 1, j, k), sxm = cell_slot_d(P, tile_map, i - 1, j, k);
  int syp = cell_slot_d(P, tile_map, i, j + 1, k), sym = cell_slot_d(P, tile_map, i, j - 1, k);
  int szp = cell_slot_d(P, tile_map, i, j, k + 1), szm = cell_slot_d(P, tile_map, i, j, k - 1);
  float gx = ((sxp >= 0 ? c2[sxp] : 0.0f) - (sxm >= 0 ? c2[sxm] : 0.0f)) * (0.5f * P.inv_dx);
  float gy = ((syp >= 0 ? c2[syp] : 0.0f) - (sym >= 0 ? c2[sym] : 0.0f)) * (0.5f * P.inv_dx);
  float gz = ((szp >= 0 ? c2[szp] : 0.0f) - (szm >= 0 ? c2[szm] : 0.0f)) * (0.5f * P.inv_dx);
  float m = sqrtf(gx * gx + gy * gy + gz * gz);
  if (m > 0.05f * P.inv_dx) { nx = gx / m; ny = gy / m; nz = gz / m; }
  else { nx = ny = nz = 0.0f; }
}

__global__ void cu_apic_curv(const int *tile_coords, const int *tile_map,
                             const float *c1, const float *c2, float *kap, ApicCuParams P)
{
  int slot = blockIdx.x * blockDim.x + threadIdx.x;
  if (slot >= P.active_tiles * kTileCells) return;
  float cv = c1[slot];
  if (P.surface_tension <= 1e-7f || cv <= 0.02f || cv >= 0.98f) { kap[slot] = 0.0f; return; }
  int tid = slot / kTileCells, local = slot - tid * kTileCells;
  int i = tile_coords[tid * 3 + 0] * kTileSide + (local & 7);
  int j = tile_coords[tid * 3 + 1] * kTileSide + ((local >> 3) & 7);
  int k = tile_coords[tid * 3 + 2] * kTileSide + ((local >> 6) & 7);
  float ax, ay, az, bx, by, bz;
  grad_norm_d(P, tile_map, c2, i + 1, j, k, ax, ay, az);
  grad_norm_d(P, tile_map, c2, i - 1, j, k, bx, by, bz);
  float dnx = (ax - bx) * (0.5f * P.inv_dx);
  grad_norm_d(P, tile_map, c2, i, j + 1, k, ax, ay, az);
  grad_norm_d(P, tile_map, c2, i, j - 1, k, bx, by, bz);
  float dny = (ay - by) * (0.5f * P.inv_dx);
  grad_norm_d(P, tile_map, c2, i, j, k + 1, ax, ay, az);
  grad_norm_d(P, tile_map, c2, i, j, k - 1, bx, by, bz);
  float dnz = (az - bz) * (0.5f * P.inv_dx);
  float lim = 2.0f * P.inv_dx;
  kap[slot] = clamp_d(-(dnx + dny + dnz), -lim, lim);
}

__global__ void cu_apic_kap_smooth(const int *tile_coords, const int *tile_map,
                                   const float *c1, const float *kap, float *kap2, ApicCuParams P)
{
  int slot = blockIdx.x * blockDim.x + threadIdx.x;
  if (slot >= P.active_tiles * kTileCells) return;
  if (P.surface_tension <= 1e-7f) { kap2[slot] = 0.0f; return; }
  int tid = slot / kTileCells, local = slot - tid * kTileCells;
  int i = tile_coords[tid * 3 + 0] * kTileSide + (local & 7);
  int j = tile_coords[tid * 3 + 1] * kTileSide + ((local >> 3) & 7);
  int k = tile_coords[tid * 3 + 2] * kTileSide + ((local >> 6) & 7);
  float sum = 0.0f, wsum = 0.0f;
  for (int dz = -1; dz <= 1; ++dz)
    for (int dy = -1; dy <= 1; ++dy)
      for (int dx = -1; dx <= 1; ++dx) {
        int ns = cell_slot_d(P, tile_map, i + dx, j + dy, k + dz);
        if (ns >= 0) {
          float cv = c1[ns];
          if (cv > 0.02f && cv < 0.98f) {
            float wt = 1.0f - fabsf(cv - 0.5f) * 1.8f;
            if (wt > 0.0f) { sum += wt * kap[ns]; wsum += wt; }
          }
        }
      }
  kap2[slot] = (wsum > 1e-5f) ? (sum / wsum) : kap[slot];
}

__global__ void cu_apic_build_rhs(const int *tile_coords, const int *tile_map, const float *solid_open,
                                  const uint8_t *fmask, const float *u, const float *v, const float *w,
                                  const float *rho, const float *c1, const float *kap,
                                  float *rhs, float *p_out, ApicCuParams P)
{
  int slot = blockIdx.x * blockDim.x + threadIdx.x;
  if (slot >= P.active_tiles * kTileCells) return;
  p_out[slot] = 0.0f;
  if (!fmask[slot]) { rhs[slot] = 0.0f; return; }
  int tid = slot / kTileCells, local = slot - tid * kTileCells;
  int i = tile_coords[tid * 3 + 0] * kTileSide + (local & 7);
  int j = tile_coords[tid * 3 + 1] * kTileSide + ((local >> 3) & 7);
  int k = tile_coords[tid * 3 + 2] * kTileSide + ((local >> 6) & 7);
  int sxp = cell_slot_d(P, tile_map, i + 1, j, k);
  int syp = cell_slot_d(P, tile_map, i, j + 1, k);
  int szp = cell_slot_d(P, tile_map, i, j, k + 1);
  float div = ((sxp >= 0 ? u[sxp] : 0.0f) - u[slot]) +
              ((syp >= 0 ? v[syp] : 0.0f) - v[slot]) +
              ((szp >= 0 ? w[szp] : 0.0f) - w[slot]);
  float b = -div * P.inv_dx;
  if (P.vol_k > 1e-6f) {
    float ex = clamp_d(rho[slot] - solid_open_d(P, solid_open, i, j, k), -0.35f, 0.35f);
    b += P.vol_k * ex / fmaxf(1e-5f, P.dt);
  }
  if (P.sigma_coeff > 0.0f) {
    const int ox[6] = {1,-1,0,0,0,0}, oy[6] = {0,0,1,-1,0,0}, oz[6] = {0,0,0,0,1,-1};
    float ch = c1[slot], kh = kap[slot];
    for (int m = 0; m < 6; ++m) {
      int ni = i + ox[m], nj = j + oy[m], nk = k + oz[m];
      if (ni <= 0 || nj <= 0 || nk <= 0 || ni >= P.nx - 1 || nj >= P.ny - 1 || nk >= P.nz - 1) continue;
      if (solid_open_d(P, solid_open, ni, nj, nk) < 0.05f) continue;
      int ns = cell_slot_d(P, tile_map, ni, nj, nk);
      if (ns >= 0 && fmask[ns]) continue;
      float c_nb = ns >= 0 ? c1[ns] : 0.0f;
      float th = clamp_d((ch - 0.5f) / fmaxf(ch - c_nb, 1e-4f), 0.1f, 1.0f);
      float k_nb = ns >= 0 ? kap[ns] : kh;
      b += P.sigma_coeff * (kh + th * (k_nb - kh)) / th;
    }
  }
  rhs[slot] = b;
}

__global__ void cu_apic_rbgs(const int *tile_coords, const int *tile_map, const float *solid_open,
                             const uint8_t *fmask, const float *c1, const float *rhs,
                             float *x, const ApicCuPcgState *state, ApicCuParams P)
{
  if (state->converged != 0) return;
  int slot = blockIdx.x * blockDim.x + threadIdx.x;
  if (slot >= P.active_tiles * kTileCells || !fmask[slot]) return;
  int tid = slot / kTileCells, local = slot - tid * kTileCells;
  int i = tile_coords[tid * 3 + 0] * kTileSide + (local & 7);
  int j = tile_coords[tid * 3 + 1] * kTileSide + ((local >> 3) & 7);
  int k = tile_coords[tid * 3 + 2] * kTileSide + ((local >> 6) & 7);
  if (((i + j + k) & 1) != P.rb_color) return;
  const int ox[6] = {1,-1,0,0,0,0}, oy[6] = {0,0,1,-1,0,0}, oz[6] = {0,0,0,0,1,-1};
  float diag = 0.0f, off = 0.0f, ch = c1[slot];
  for (int m = 0; m < 6; ++m) {
    int ni = i + ox[m], nj = j + oy[m], nk = k + oz[m];
    if (ni <= 0 || nj <= 0 || nk <= 0 || ni >= P.nx - 1 || nj >= P.ny - 1 || nk >= P.nz - 1) continue;
    if (solid_open_d(P, solid_open, ni, nj, nk) < 0.05f) continue;
    int ns = cell_slot_d(P, tile_map, ni, nj, nk);
    if (ns >= 0 && fmask[ns]) { diag += 1.0f; off += x[ns]; }
    else {
      float c_nb = ns >= 0 ? c1[ns] : 0.0f;
      diag += 1.0f / clamp_d((ch - 0.5f) / fmaxf(ch - c_nb, 1e-4f), 0.1f, 1.0f);
    }
  }
  if (diag > 1e-6f) x[slot] = (rhs[slot] + off) / diag;
}

__global__ void cu_apic_matvec(const int *tile_coords, const int *tile_map, const float *solid_open,
                               const uint8_t *fmask, const float *c1, const float *d_in,
                               float *Ap_out, const ApicCuPcgState *state, ApicCuParams P)
{
  if (state->converged != 0) return;
  int slot = blockIdx.x * blockDim.x + threadIdx.x;
  if (slot >= P.active_tiles * kTileCells) return;
  if (!fmask[slot]) { Ap_out[slot] = 0.0f; return; }
  int tid = slot / kTileCells, local = slot - tid * kTileCells;
  int i = tile_coords[tid * 3 + 0] * kTileSide + (local & 7);
  int j = tile_coords[tid * 3 + 1] * kTileSide + ((local >> 3) & 7);
  int k = tile_coords[tid * 3 + 2] * kTileSide + ((local >> 6) & 7);
  const int ox[6] = {1,-1,0,0,0,0}, oy[6] = {0,0,1,-1,0,0}, oz[6] = {0,0,0,0,1,-1};
  float diag = 0.0f, off = 0.0f, ch = c1[slot];
  for (int m = 0; m < 6; ++m) {
    int ni = i + ox[m], nj = j + oy[m], nk = k + oz[m];
    if (ni <= 0 || nj <= 0 || nk <= 0 || ni >= P.nx - 1 || nj >= P.ny - 1 || nk >= P.nz - 1) continue;
    if (solid_open_d(P, solid_open, ni, nj, nk) < 0.05f) continue;
    int ns = cell_slot_d(P, tile_map, ni, nj, nk);
    if (ns >= 0 && fmask[ns]) { diag += 1.0f; off += d_in[ns]; }
    else {
      float c_nb = ns >= 0 ? c1[ns] : 0.0f;
      diag += 1.0f / clamp_d((ch - 0.5f) / fmaxf(ch - c_nb, 1e-4f), 0.1f, 1.0f);
    }
  }
  Ap_out[slot] = diag * d_in[slot] - off;
}

__global__ void cu_apic_pcg_init(const uint8_t *fmask, const float *rhs, float *p, float *r,
                                 float *z, float *d, float *Ap, ApicCuPcgState *state,
                                 ApicCuParams P)
{
  int n = P.active_tiles * kTileCells;
  int slot = blockIdx.x * blockDim.x + threadIdx.x;
  if (slot == 0) {
    state->rz = 0.0f; state->dAp = 0.0f; state->alpha = 0.0f; state->beta = 0.0f;
    state->r0_inf = 0.0f; state->r_inf = 0.0f;
    state->converged = 0; state->iters = 0;
    state->num_groups = (n + 255) / 256;
  }
  if (slot >= n) return;
  p[slot] = 0.0f;
  r[slot] = fmask[slot] ? rhs[slot] : 0.0f;
  z[slot] = 0.0f; d[slot] = 0.0f; Ap[slot] = 0.0f;
}

__global__ void cu_apic_pcg_init_d(const uint8_t *fmask, const float *z, float *d, int n)
{
  int slot = blockIdx.x * blockDim.x + threadIdx.x;
  if (slot >= n) return;
  d[slot] = fmask[slot] ? z[slot] : 0.0f;
}

__global__ void cu_apic_pcg_reduce_dot_max(const float *a, const float *b, const uint8_t *fmask,
                                           float *part_dot, float *part_max,
                                           const ApicCuPcgState *state, int n)
{
  if (state->converged != 0) return;
  __shared__ float s_dot[256];
  __shared__ float s_max[256];
  int tid = threadIdx.x;
  int gid = blockIdx.x * blockDim.x + tid;
  float v_dot = 0.0f, v_max = 0.0f;
  if (gid < n && fmask[gid]) {
    float av = a[gid], bv = b[gid];
    v_dot = av * bv;
    v_max = fabsf(av);
  }
  s_dot[tid] = v_dot; s_max[tid] = v_max;
  __syncthreads();
  for (int s = 128; s > 0; s >>= 1) {
    if (tid < s) {
      s_dot[tid] += s_dot[tid + s];
      s_max[tid] = fmaxf(s_max[tid], s_max[tid + s]);
    }
    __syncthreads();
  }
  if (tid == 0) {
    part_dot[blockIdx.x] = s_dot[0];
    part_max[blockIdx.x] = s_max[0];
  }
}

__global__ void cu_apic_pcg_fin_init(const float *part_dot, const float *part_max,
                                     ApicCuPcgState *state)
{
  __shared__ float s_dot[256];
  __shared__ float s_max[256];
  int tid = threadIdx.x;
  int ng = state->num_groups;
  float v_dot = 0.0f, v_max = 0.0f;
  for (int g = tid; g < ng; g += 256) {
    v_dot += part_dot[g];
    v_max = fmaxf(v_max, part_max[g]);
  }
  s_dot[tid] = v_dot; s_max[tid] = v_max;
  __syncthreads();
  for (int s = 128; s > 0; s >>= 1) {
    if (tid < s) {
      s_dot[tid] += s_dot[tid + s];
      s_max[tid] = fmaxf(s_max[tid], s_max[tid + s]);
    }
    __syncthreads();
  }
  if (tid == 0) {
    float rz = s_dot[0], r0 = s_max[0];
    state->rz = rz; state->r0_inf = r0; state->r_inf = r0;
    if (r0 <= 1e-8f || !(rz > 1e-30f) || !isfinite(rz) || !isfinite(r0)) state->converged = 1;
  }
}

__global__ void cu_apic_pcg_fin_alpha(const float *part_dot, ApicCuPcgState *state)
{
  if (state->converged != 0) return;
  __shared__ float s_dot[256];
  int tid = threadIdx.x;
  int ng = state->num_groups;
  float v_dot = 0.0f;
  for (int g = tid; g < ng; g += 256) v_dot += part_dot[g];
  s_dot[tid] = v_dot;
  __syncthreads();
  for (int s = 128; s > 0; s >>= 1) {
    if (tid < s) s_dot[tid] += s_dot[tid + s];
    __syncthreads();
  }
  if (tid == 0) {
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

__global__ void cu_apic_pcg_update_pr(const uint8_t *fmask, const float *d, const float *Ap,
                                      float *p, float *r, float *z,
                                      const ApicCuPcgState *state, int n)
{
  if (state->converged != 0) return;
  int slot = blockIdx.x * blockDim.x + threadIdx.x;
  if (slot >= n) return;
  if (fmask[slot]) {
    float a = state->alpha;
    p[slot] += a * d[slot];
    r[slot] -= a * Ap[slot];
  }
  z[slot] = 0.0f;
}

__global__ void cu_apic_pcg_fin_beta(const float *part_dot, const float *part_max,
                                     ApicCuPcgState *state, float tol)
{
  if (state->converged != 0) return;
  __shared__ float s_dot[256];
  __shared__ float s_max[256];
  int tid = threadIdx.x;
  int ng = state->num_groups;
  float v_dot = 0.0f, v_max = 0.0f;
  for (int g = tid; g < ng; g += 256) {
    v_dot += part_dot[g];
    v_max = fmaxf(v_max, part_max[g]);
  }
  s_dot[tid] = v_dot; s_max[tid] = v_max;
  __syncthreads();
  for (int s = 128; s > 0; s >>= 1) {
    if (tid < s) {
      s_dot[tid] += s_dot[tid + s];
      s_max[tid] = fmaxf(s_max[tid], s_max[tid + s]);
    }
    __syncthreads();
  }
  if (tid == 0) {
    float rz_new = s_dot[0], r_inf = s_max[0];
    state->iters += 1;
    state->total_iters += 1;
    state->r_inf = r_inf;
    float tol_lim = tol * fmaxf(1.0f, state->r0_inf);
    if (!isfinite(rz_new) || !isfinite(r_inf) || r_inf <= tol_lim || !(rz_new > 1e-30f)) {
      state->beta = 0.0f;
      state->converged = 1;
    } else {
      state->beta = rz_new / fmaxf(1e-30f, state->rz);
      state->rz = rz_new;
    }
  }
}

__global__ void cu_apic_pcg_update_d(const uint8_t *fmask, const float *z, float *d,
                                     const ApicCuPcgState *state, int n)
{
  if (state->converged != 0) return;
  int slot = blockIdx.x * blockDim.x + threadIdx.x;
  if (slot >= n) return;
  if (fmask[slot]) d[slot] = z[slot] + state->beta * d[slot];
}

__global__ void cu_apic_max_div(const int *tile_coords, const int *tile_map, const uint8_t *fmask,
                                const float *u, const float *v, const float *w,
                                float *part_max, ApicCuParams P)
{
  __shared__ float s_max[256];
  int tid = threadIdx.x;
  int slot = blockIdx.x * blockDim.x + tid;
  int n = P.active_tiles * kTileCells;
  float md = 0.0f;
  if (slot < n && fmask[slot]) {
    int t = slot / kTileCells, local = slot - t * kTileCells;
    int i = tile_coords[t * 3 + 0] * kTileSide + (local & 7);
    int j = tile_coords[t * 3 + 1] * kTileSide + ((local >> 3) & 7);
    int k = tile_coords[t * 3 + 2] * kTileSide + ((local >> 6) & 7);
    int sxp = cell_slot_d(P, tile_map, i + 1, j, k);
    int syp = cell_slot_d(P, tile_map, i, j + 1, k);
    int szp = cell_slot_d(P, tile_map, i, j, k + 1);
    if (sxp >= 0 && syp >= 0 && szp >= 0 && fmask[sxp] && fmask[syp] && fmask[szp]) {
      md = fabsf((u[sxp] - u[slot]) + (v[syp] - v[slot]) + (w[szp] - w[slot])) * P.inv_dx;
    }
  }
  s_max[tid] = md;
  __syncthreads();
  for (int s = 128; s > 0; s >>= 1) {
    if (tid < s) s_max[tid] = fmaxf(s_max[tid], s_max[tid + s]);
    __syncthreads();
  }
  if (tid == 0) part_max[blockIdx.x] = s_max[0];
}

__global__ void cu_apic_fin_max_scalar(const float *part_max, int ng, float *out_val)
{
  __shared__ float s_max[256];
  int tid = threadIdx.x;
  float v_max = 0.0f;
  for (int g = tid; g < ng; g += 256) v_max = fmaxf(v_max, part_max[g]);
  s_max[tid] = v_max;
  __syncthreads();
  for (int s = 128; s > 0; s >>= 1) {
    if (tid < s) s_max[tid] = fmaxf(s_max[tid], s_max[tid + s]);
    __syncthreads();
  }
  if (tid == 0) *out_val = s_max[0];
}

__global__ void cu_apic_surf_zero(float *rho, float *age_g, int n)
{
  int idx = blockIdx.x * blockDim.x + threadIdx.x;
  if (idx >= n) return;
  rho[idx] = 0.0f; age_g[idx] = 0.0f;
}

__global__ void cu_apic_surf_splat(const float *pos, const float *age, const int *tile_map,
                                   float *rho, float *age_g, ApicCuParams P)
{
  int p = blockIdx.x * blockDim.x + threadIdx.x;
  if (p >= P.count) return;
  float px_c = (pos[p * 3 + 0] - P.dmin_x) * P.inv_dx;
  float py_c = (pos[p * 3 + 1] - P.dmin_y) * P.inv_dx;
  float pz_c = (pos[p * 3 + 2] - P.dmin_z) * P.inv_dx;
  float pa = age[p];
  float p_vol = 1.0f / float(P.particles_per_cell > 0 ? P.particles_per_cell : 1);
  float cx = px_c - 0.5f, cy = py_c - 0.5f, cz = pz_c - 0.5f;
  int i0 = int(floorf(cx)), j0 = int(floorf(cy)), k0 = int(floorf(cz));
  float fx = cx - float(i0), fy = cy - float(j0), fz = cz - float(k0);
  float wx[2] = {1.0f - fx, fx}, wy[2] = {1.0f - fy, fy}, wz[2] = {1.0f - fz, fz};
  for (int dk = 0; dk < 2; ++dk)
    for (int dj = 0; dj < 2; ++dj)
      for (int di = 0; di < 2; ++di) {
        int s = cell_slot_d(P, tile_map, i0 + di, j0 + dj, k0 + dk);
        if (s < 0) continue;
        float wt = wx[di] * wy[dj] * wz[dk] * p_vol;
        atomicAdd(&rho[s], wt);
        atomicAdd(&age_g[s], wt * pa);
      }
}

__global__ void cu_apic_surf_norm(const int *tile_coords, const float *solid_open,
                                  const float *rho, float *age_g, float *c2, ApicCuParams P)
{
  int slot = blockIdx.x * blockDim.x + threadIdx.x;
  if (slot >= P.active_tiles * kTileCells) return;
  int tid = slot / kTileCells, local = slot - tid * kTileCells;
  int i = tile_coords[tid * 3 + 0] * kTileSide + (local & 7);
  int j = tile_coords[tid * 3 + 1] * kTileSide + ((local >> 3) & 7);
  int k = tile_coords[tid * 3 + 2] * kTileSide + ((local >> 6) & 7);
  if (rho[slot] > 1e-6f) age_g[slot] /= rho[slot];
  c2[slot] = fminf(1.0f, rho[slot]) * solid_open_d(P, solid_open, i, j, k);
}

__global__ void cu_apic_sample_stats(const float *pos, const float *vel, int count, int stride,
                                     float nozzle_cap, float *out_slow_z, int max_slow,
                                     ApicCuPcgState *state, float *part_spd2)
{
  __shared__ float s_max[256];
  int tid = threadIdx.x;
  int sample_idx = blockIdx.x * blockDim.x + tid;
  int p = sample_idx * stride;
  float s2 = 0.0f;
  if (p < count) {
    float vx = vel[p * 3 + 0], vy = vel[p * 3 + 1], vz = vel[p * 3 + 2];
    float pz = pos[p * 3 + 2];
    float cand = vx * vx + vy * vy + vz * vz;
    if (isfinite(cand)) s2 = cand;
    if (isfinite(pz) && fabsf(vz) < 0.30f && pz <= nozzle_cap) {
      uint32_t slot = atomicAdd(&state->slow_count, 1u);
      if (int(slot) < max_slow) out_slow_z[slot] = pz;
    }
  }
  s_max[tid] = s2;
  __syncthreads();
  for (int s = 128; s > 0; s >>= 1) {
    if (tid < s) s_max[tid] = fmaxf(s_max[tid], s_max[tid + s]);
    __syncthreads();
  }
  if (tid == 0) part_spd2[blockIdx.x] = s_max[0];
}

__global__ void cu_apic_project(const int *tile_coords, const int *tile_map, const float *solid_open,
                                const uint8_t *fmask, const float *c1, const float *kap, const float *p_in,
                                float *u, float *v, float *w, uint8_t *vu, uint8_t *vv, uint8_t *vw_f,
                                const float *uw, const float *vw, const float *ww, ApicCuParams P)
{
  int slot = blockIdx.x * blockDim.x + threadIdx.x;
  if (slot >= P.active_tiles * kTileCells) return;
  int tid = slot / kTileCells, local = slot - tid * kTileCells;
  int i = tile_coords[tid * 3 + 0] * kTileSide + (local & 7);
  int j = tile_coords[tid * 3 + 1] * kTileSide + ((local >> 3) & 7);
  int k = tile_coords[tid * 3 + 2] * kTileSide + ((local >> 6) & 7);
  bool fl_c = fmask[slot] != 0;
  float oc = solid_open_d(P, solid_open, i, j, k);
  int dirs[3][3] = {{i - 1, j, k}, {i, j - 1, k}, {i, j, k - 1}};
  float *vf[3] = {u, v, w};
  const float *wf[3] = {uw, vw, ww};
  uint8_t *valf[3] = {vu, vv, vw_f};
  for (int a = 0; a < 3; ++a) {
    int pi = dirs[a][0], pj = dirs[a][1], pk = dirs[a][2];
    if (oc < 0.05f || solid_open_d(P, solid_open, pi, pj, pk) < 0.05f) {
      vf[a][slot] = 0.0f; valf[a][slot] = 0; continue;
    }
    int ps = cell_slot_d(P, tile_map, pi, pj, pk);
    bool fl_p = (ps >= 0 && fmask[ps] != 0);
    if (!fl_c && !fl_p) { valf[a][slot] = (wf[a][slot] > 1e-6f) ? 1 : 0; continue; }
    float phi = fl_c ? p_in[slot] : 0.0f;
    float plo = fl_p ? p_in[ps] : 0.0f;
    float grad = phi - plo;
    if (fl_c != fl_p) {
      float cfl = fl_c ? c1[slot] : c1[ps];
      float car = fl_c ? (ps >= 0 ? c1[ps] : 0.0f) : c1[slot];
      float th = clamp_d((cfl - 0.5f) / fmaxf(cfl - car, 1e-4f), 0.1f, 1.0f);
      float kj = 0.0f;
      if (P.sigma_coeff > 0.0f) {
        float kfl = fl_c ? kap[slot] : kap[ps];
        float kar = fl_c ? (ps >= 0 ? kap[ps] : kfl) : kap[slot];
        kj = P.sigma_coeff * (kfl + th * (kar - kfl));
      }
      grad = fl_c ? ((phi - kj) / th) : (-(plo - kj) / th);
    }
    vf[a][slot] -= P.dx * grad;
    valf[a][slot] = 1;
  }
}

__device__ __forceinline__ void sample_face_d(const ApicCuParams &P, const int *tile_map, const float *field,
                                              float gx, float gy, float gz,
                                              float &val, float &gx_o, float &gy_o, float &gz_o)
{
  int i0 = int(floorf(gx)), j0 = int(floorf(gy)), k0 = int(floorf(gz));
  float fx = gx - float(i0), fy = gy - float(j0), fz = gz - float(k0);
  float wx[2] = {1.0f - fx, fx}, dwx[2] = {-P.inv_dx, P.inv_dx};
  float wy[2] = {1.0f - fy, fy}, dwy[2] = {-P.inv_dx, P.inv_dx};
  float wz[2] = {1.0f - fz, fz}, dwz[2] = {-P.inv_dx, P.inv_dx};
  val = gx_o = gy_o = gz_o = 0.0f;
  for (int dk = 0; dk < 2; ++dk)
    for (int dj = 0; dj < 2; ++dj)
      for (int di = 0; di < 2; ++di) {
        int s = cell_slot_d(P, tile_map, i0 + di, j0 + dj, k0 + dk);
        float q = s >= 0 ? field[s] : 0.0f;
        val += wx[di] * wy[dj] * wz[dk] * q;
        gx_o += dwx[di] * wy[dj] * wz[dk] * q;
        gy_o += wx[di] * dwy[dj] * wz[dk] * q;
        gz_o += wx[di] * wy[dj] * dwz[dk] * q;
      }
}

__global__ void cu_apic_g2p(float *pos, float *vel, float *C, const int *tile_map,
                            const float *u, const float *v, const float *w,
                            const float *solid_phi, ApicCuPcgState *state, ApicCuParams P)
{
  int p = blockIdx.x * blockDim.x + threadIdx.x;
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
  float vx, vy, vz, *Cp = C + p * 9;
  sample_face_d(P, tile_map, u, px_c, py_c - 0.5f, pz_c - 0.5f, vx, Cp[0], Cp[1], Cp[2]);
  sample_face_d(P, tile_map, v, px_c - 0.5f, py_c, pz_c - 0.5f, vy, Cp[3], Cp[4], Cp[5]);
  sample_face_d(P, tile_map, w, px_c - 0.5f, py_c - 0.5f, pz_c, vz, Cp[6], Cp[7], Cp[8]);
  if (!isfinite(vx)) vx = 0.0f;
  if (!isfinite(vy)) vy = 0.0f;
  if (!isfinite(vz)) vz = 0.0f;
  for (int m = 0; m < 9; ++m) if (!isfinite(Cp[m])) Cp[m] = 0.0f;
  float mx_c = (wx + 0.5f * P.dt * vx - P.dmin_x) * P.inv_dx;
  float my_c = (wy + 0.5f * P.dt * vy - P.dmin_y) * P.inv_dx;
  float mz_c = (wz + 0.5f * P.dt * vz - P.dmin_z) * P.inv_dx;
  float mvx, mvy, mvz, d0, d1, d2;
  sample_face_d(P, tile_map, u, mx_c, my_c - 0.5f, mz_c - 0.5f, mvx, d0, d1, d2);
  sample_face_d(P, tile_map, v, mx_c - 0.5f, my_c, mz_c - 0.5f, mvy, d0, d1, d2);
  sample_face_d(P, tile_map, w, mx_c - 0.5f, my_c - 0.5f, mz_c, mvz, d0, d1, d2);
  if (!isfinite(mvx)) mvx = vx;
  if (!isfinite(mvy)) mvy = vy;
  if (!isfinite(mvz)) mvz = vz;
  wx += P.dt * mvx; wy += P.dt * mvy; wz += P.dt * mvz;

  if (P.has_solid) {
    float fx = clamp_d((wx - P.dmin_x) * P.inv_dx - 0.5f, 0.0f, float(P.nx - 1) - 1e-4f);
    float fy = clamp_d((wy - P.dmin_y) * P.inv_dx - 0.5f, 0.0f, float(P.ny - 1) - 1e-4f);
    float fz = clamp_d((wz - P.dmin_z) * P.inv_dx - 0.5f, 0.0f, float(P.nz - 1) - 1e-4f);
    int i0 = int(fx), j0 = int(fy), k0 = int(fz);
    int i1 = min(P.nx - 1, i0 + 1), j1 = min(P.ny - 1, j0 + 1), k1 = min(P.nz - 1, k0 + 1);
    float tx = fx - float(i0), ty = fy - float(j0), tz = fz - float(k0);
    int sy = P.nx, sz = P.nx * P.ny;
    float c000 = solid_phi[k0 * sz + j0 * sy + i0], c100 = solid_phi[k0 * sz + j0 * sy + i1];
    float c010 = solid_phi[k0 * sz + j1 * sy + i0], c110 = solid_phi[k0 * sz + j1 * sy + i1];
    float c001 = solid_phi[k1 * sz + j0 * sy + i0], c101 = solid_phi[k1 * sz + j0 * sy + i1];
    float c011 = solid_phi[k1 * sz + j1 * sy + i0], c111 = solid_phi[k1 * sz + j1 * sy + i1];
    float c00 = c000 + (c100 - c000) * tx, c10 = c010 + (c110 - c010) * tx;
    float c01 = c001 + (c101 - c001) * tx, c11 = c011 + (c111 - c011) * tx;
    float c0v = c00 + (c10 - c00) * ty, c1v = c01 + (c11 - c01) * ty;
    float phi = c0v + (c1v - c0v) * tz;
    float pad = 0.35f * P.dx;
    if (phi < pad) {
      float nx_g = ((c100 - c000) * (1.0f - ty) + (c110 - c010) * ty) * (1.0f - tz) +
                   ((c101 - c001) * (1.0f - ty) + (c111 - c011) * ty) * tz;
      float ny_g = (c10 - c00) * (1.0f - tz) + (c11 - c01) * tz;
      float nz_g = c1v - c0v;
      float len = sqrtf(nx_g * nx_g + ny_g * ny_g + nz_g * nz_g);
      float nx = len > 1e-8f ? nx_g / len : 0.0f;
      float ny = len > 1e-8f ? ny_g / len : 0.0f;
      float nz = len > 1e-8f ? nz_g / len : 1.0f;
      float push = pad - phi;
      wx += nx * push; wy += ny * push; wz += nz * push;
      float vn = vx * nx + vy * ny + vz * nz;
      if (vn < 0.0f) { vx -= vn * nx; vy -= vn * ny; vz -= vn * nz; }
      vx *= 0.96f; vy *= 0.96f; vz *= 0.96f;
      atomicAdd(&state->collider_hits, 1u);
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

/* ==================== CUDA / HIP BFECC STEAM KERNELS ==================== */

__device__ __forceinline__ uint32_t hash_u_sd(uint32_t x)
{
  x ^= x >> 16u; x *= 0x7feb352du;
  x ^= x >> 15u; x *= 0x846ca68bu;
  return x ^ (x >> 16u);
}

__device__ __forceinline__ float h3_sd(int a, int b, int c, uint32_t seed)
{
  uint32_t k = uint32_t(a) * 374761393u ^ uint32_t(b) * 668265263u ^ uint32_t(c) * 2147483647u ^ (seed * 1597334677u);
  return float(hash_u_sd(k) & 0x00FFFFFFu) / 16777216.0f * 2.0f - 1.0f;
}

__device__ __forceinline__ float vnoise3_sd(float x, float y, float z, uint32_t seed)
{
  int ix = int(floorf(x)), iy = int(floorf(y)), iz = int(floorf(z));
  float fx = x - float(ix), fy = y - float(iy), fz = z - float(iz);
  float ux = fx * fx * (3.0f - 2.0f * fx);
  float uy = fy * fy * (3.0f - 2.0f * fy);
  float uz = fz * fz * (3.0f - 2.0f * fz);
  float c00 = h3_sd(ix, iy, iz, seed) + (h3_sd(ix + 1, iy, iz, seed) - h3_sd(ix, iy, iz, seed)) * ux;
  float c10 = h3_sd(ix, iy + 1, iz, seed) + (h3_sd(ix + 1, iy + 1, iz, seed) - h3_sd(ix, iy + 1, iz, seed)) * ux;
  float c01 = h3_sd(ix, iy, iz + 1, seed) + (h3_sd(ix + 1, iy, iz + 1, seed) - h3_sd(ix, iy, iz + 1, seed)) * ux;
  float c11 = h3_sd(ix, iy + 1, iz + 1, seed) + (h3_sd(ix + 1, iy + 1, iz + 1, seed) - h3_sd(ix, iy + 1, iz + 1, seed)) * ux;
  float c0 = c00 + (c10 - c00) * uy;
  float c1 = c01 + (c11 - c01) * uy;
  return c0 + (c1 - c0) * uz;
}

__device__ __forceinline__ void curl_noise_2oct_sd(float x, float y, float z, float t, uint32_t seed,
                                                   float &ox, float &oy, float &oz)
{
  const float eps = 0.04f;
  const float inv2 = 0.5f / eps;
  ox = oy = oz = 0.0f;
  float amp = 1.0f, freq = 1.0f;
  for (int oct = 0; oct < 2; ++oct) {
    float sx = x * freq + t * 0.45f * freq;
    float sy = y * freq - t * 0.35f * freq;
    float sz = z * freq + t * 0.55f * freq;
    uint32_t sd = seed + uint32_t(oct) * 97u;
    float dpsi_z_dy = (vnoise3_sd(sx, sy + eps, sz, sd + 53u) - vnoise3_sd(sx, sy - eps, sz, sd + 53u)) * inv2;
    float dpsi_y_dz = (vnoise3_sd(sx, sy, sz + eps, sd + 29u) - vnoise3_sd(sx, sy, sz - eps, sd + 29u)) * inv2;
    float dpsi_x_dz = (vnoise3_sd(sx, sy, sz + eps, sd + 11u) - vnoise3_sd(sx, sy, sz - eps, sd + 11u)) * inv2;
    float dpsi_z_dx = (vnoise3_sd(sx + eps, sy, sz, sd + 53u) - vnoise3_sd(sx - eps, sy, sz, sd + 53u)) * inv2;
    float dpsi_y_dx = (vnoise3_sd(sx + eps, sy, sz, sd + 29u) - vnoise3_sd(sx - eps, sy, sz, sd + 29u)) * inv2;
    float dpsi_x_dy = (vnoise3_sd(sx, sy + eps, sz, sd + 11u) - vnoise3_sd(sx, sy - eps, sz, sd + 11u)) * inv2;
    ox += amp * (dpsi_z_dy - dpsi_y_dz);
    oy += amp * (dpsi_x_dz - dpsi_z_dx);
    oz += amp * (dpsi_y_dx - dpsi_x_dy);
    amp *= 0.5f;
    freq *= 2.1f;
  }
}

__device__ __forceinline__ bool cu_steam_solid(const SteamCuParams &P, const uint8_t *solid, int i, int j, int k)
{
  if (i <= 0 || j <= 0 || k <= 0 || i >= P.nx - 1 || j >= P.ny - 1 || k >= P.nz - 1) return true;
  if (solid[(k * P.ny + j) * P.nx + i] != 0) return true;
  if (P.emitter_kind == 1) {
    float pz = P.dmin_z + (float(k) + 0.5f) * P.dx;
    float px = P.dmin_x + (float(i) + 0.5f) * P.dx - P.em_x;
    float py = P.dmin_y + (float(j) + 0.5f) * P.dx - P.em_y;
    if (pz < P.liq_z && (px * px + py * py) <= P.em_r * P.em_r) return true;
  }
  return false;
}

__device__ __forceinline__ float cu_steam_sample(const float *f, int nx, int ny, int nz, float gx, float gy, float gz)
{
  gx = clamp_d(gx, 0.0f, float(nx - 1) - 1e-4f);
  gy = clamp_d(gy, 0.0f, float(ny - 1) - 1e-4f);
  gz = clamp_d(gz, 0.0f, float(nz - 1) - 1e-4f);
  int i0 = int(gx), j0 = int(gy), k0 = int(gz);
  int i1 = min(nx - 1, i0 + 1), j1 = min(ny - 1, j0 + 1), k1 = min(nz - 1, k0 + 1);
  float tx = gx - float(i0), ty = gy - float(j0), tz = gz - float(k0);
  int sy = nx, sz = nx * ny;
  float c00 = f[k0 * sz + j0 * sy + i0] + (f[k0 * sz + j0 * sy + i1] - f[k0 * sz + j0 * sy + i0]) * tx;
  float c10 = f[k0 * sz + j1 * sy + i0] + (f[k0 * sz + j1 * sy + i1] - f[k0 * sz + j1 * sy + i0]) * tx;
  float c01 = f[k1 * sz + j0 * sy + i0] + (f[k1 * sz + j0 * sy + i1] - f[k1 * sz + j0 * sy + i0]) * tx;
  float c11 = f[k1 * sz + j1 * sy + i0] + (f[k1 * sz + j1 * sy + i1] - f[k1 * sz + j1 * sy + i0]) * tx;
  return (c00 + (c10 - c00) * ty) + ((c01 + (c11 - c01) * ty) - (c00 + (c10 - c00) * ty)) * tz;
}

__global__ void cu_steam_inject(float *u, float *v, float *w, float *dens, float *temp, float *fuel,
                                const uint8_t *solid, SteamCuParams P)
{
  int i = blockIdx.x * blockDim.x + threadIdx.x;
  int j = blockIdx.y * blockDim.y + threadIdx.y;
  int k = blockIdx.z * blockDim.z + threadIdx.z;
  if (i >= P.nx || j >= P.ny || k >= P.nz) return;
  int idx = (k * P.ny + j) * P.nx + i;
  if (cu_steam_solid(P, solid, i, j, k)) { u[idx] = v[idx] = w[idx] = 0.0f; return; }
  float px = P.dmin_x + (float(i) + 0.5f) * P.dx;
  float py = P.dmin_y + (float(j) + 0.5f) * P.dx;
  float pz = P.dmin_z + (float(k) + 0.5f) * P.dx;
  float emit_w = 0.0f;
  if (P.emitter_kind == 1) {
    float rx = px - P.em_x, ry = py - P.em_y, r2 = rx * rx + ry * ry, dz = pz - P.liq_z;
    if (r2 <= P.em_r * P.em_r && dz >= 0.0f && dz <= P.dx * 4.0f) {
      float n = 0.55f + 0.45f * vnoise3_sd(px / fmaxf(P.dx * 6.0f, 1e-4f) + P.sim_time * 0.9f,
                                           py / fmaxf(P.dx * 6.0f, 1e-4f) - P.sim_time * 0.7f,
                                           P.sim_time * 1.3f, uint32_t(P.seed));
      emit_w = ss_d(P.em_r, P.em_r * 0.25f, sqrtf(r2)) * ss_d(P.dx * 4.0f, 0.0f, dz) * clamp_d(n, 0.15f, 1.35f);
    }
  } else {
    float rx = px - P.em_x, ry = py - P.em_y, rz = pz - P.em_z;
    if (rx * rx + ry * ry + rz * rz <= P.em_r * P.em_r) emit_w = 1.0f;
  }
  if (emit_w > 0.0f) {
    dens[idx] = clamp_d(dens[idx] + P.emit_dens * emit_w * P.dt * 12.0f, 0.0f, 5.0f);
    temp[idx] = clamp_d(temp[idx] + P.emit_temp * emit_w * P.dt * 12.0f, 0.0f, 4.0f);
    if (P.is_fire) fuel[idx] = clamp_d(fuel[idx] + P.fuel_rate * emit_w * P.dt * 8.0f, 0.0f, 2.0f);
  }
  if (P.is_fire && fuel[idx] > 1e-4f && temp[idx] > 0.2f) {
    float burn = fminf(fuel[idx], 0.35f * P.dt * 24.0f);
    fuel[idx] -= burn; temp[idx] += burn * 2.2f; dens[idx] += burn * 0.35f;
  }
  float th = fminf(temp[idx], 2.0f);
  w[idx] += P.dt * (P.buoyancy * th - 0.12f * dens[idx]);
  u[idx] += P.dt * P.drift_x; v[idx] += P.dt * P.drift_y; w[idx] += P.dt * P.drift_z;
  if (P.curl_strength > 1e-5f && (dens[idx] > 0.01f || th > 0.05f)) {
    float sc = 1.0f / fmaxf(P.dx * 10.0f, 1e-4f);
    float cx, cy, cz;
    curl_noise_2oct_sd(px * sc, py * sc, pz * sc, P.sim_time, uint32_t(P.seed), cx, cy, cz);
    u[idx] += P.dt * P.curl_strength * cx;
    v[idx] += P.dt * P.curl_strength * cy;
    w[idx] += P.dt * P.curl_strength * cz;
  }
  if (P.stream_active && P.st_r > 1e-5f && pz > P.liq_z) {
    float sx = px - P.st_x, sy_ = py - P.st_y;
    if (sx * sx + sy_ * sy_ <= P.st_r * P.st_r) w[idx] += clamp_d(P.dt * 12.0f, 0.0f, 0.7f) * (P.st_vz - w[idx]);
  }
}

__global__ void cu_steam_vort_curl(const float *u, const float *v, const float *w,
                                   float *wx, float *wy, float *wz, float *omag, SteamCuParams P)
{
  int i = blockIdx.x * blockDim.x + threadIdx.x;
  int j = blockIdx.y * blockDim.y + threadIdx.y;
  int k = blockIdx.z * blockDim.z + threadIdx.z;
  if (i <= 0 || j <= 0 || k <= 0 || i >= P.nx - 1 || j >= P.ny - 1 || k >= P.nz - 1) return;
  int sy = P.nx, sz = P.nx * P.ny, idx = k * sz + j * sy + i;
  float inv2 = 0.5f * P.inv_dx;
  float ox = inv2 * ((w[idx + sy] - w[idx - sy]) - (v[idx + sz] - v[idx - sz]));
  float oy = inv2 * ((u[idx + sz] - u[idx - sz]) - (w[idx + 1] - w[idx - 1]));
  float oz = inv2 * ((v[idx + 1] - v[idx - 1]) - (u[idx + sy] - u[idx - sy]));
  wx[idx] = ox; wy[idx] = oy; wz[idx] = oz;
  omag[idx] = sqrtf(ox * ox + oy * oy + oz * oz) + 1e-6f;
}

__global__ void cu_steam_vort_force(float *u, float *v, float *w,
                                    const float *wx, const float *wy, const float *wz,
                                    const float *omag, const uint8_t *solid, SteamCuParams P)
{
  int i = blockIdx.x * blockDim.x + threadIdx.x;
  int j = blockIdx.y * blockDim.y + threadIdx.y;
  int k = blockIdx.z * blockDim.z + threadIdx.z;
  if (i >= P.nx || j >= P.ny || k >= P.nz) return;
  if (cu_steam_solid(P, solid, i, j, k)) return;
  int sy = P.nx, sz = P.nx * P.ny, idx = k * sz + j * sy + i;
  float inv2 = 0.5f * P.inv_dx;
  float gx = inv2 * (omag[idx + 1] - omag[idx - 1]);
  float gy = inv2 * (omag[idx + sy] - omag[idx - sy]);
  float gz = inv2 * (omag[idx + sz] - omag[idx - sz]);
  float gl = sqrtf(gx * gx + gy * gy + gz * gz) + 1e-6f;
  gx /= gl; gy /= gl; gz /= gl;
  float sv = P.dt * P.vorticity * P.dx;
  u[idx] += sv * (gy * wz[idx] - gz * wy[idx]);
  v[idx] += sv * (gz * wx[idx] - gx * wz[idx]);
  w[idx] += sv * (gx * wy[idx] - gy * wx[idx]);
}

__global__ void cu_steam_max_div(const float *u, const float *v, const float *w,
                                 const uint8_t *solid, float *part_max, SteamCuParams P)
{
  __shared__ float s_max[256];
  int tid = threadIdx.x;
  int idx = blockIdx.x * blockDim.x + tid;
  int n3 = P.nx * P.ny * P.nz;
  float md = 0.0f;
  if (idx < n3) {
    int sy = P.nx, sz = P.nx * P.ny;
    int k = idx / sz;
    int rem = idx - k * sz;
    int j = rem / sy;
    int i = rem - j * sy;
    if (!cu_steam_solid(P, solid, i, j, k)) {
      float inv2 = 0.5f * P.inv_dx;
      float d = fabsf(inv2 * ((u[idx + 1] - u[idx - 1]) +
                              (v[idx + sy] - v[idx - sy]) +
                              (w[idx + sz] - w[idx - sz])));
      if (isfinite(d)) md = d;
    }
  }
  s_max[tid] = md;
  __syncthreads();
  for (int s = 128; s > 0; s >>= 1) {
    if (tid < s) s_max[tid] = fmaxf(s_max[tid], s_max[tid + s]);
    __syncthreads();
  }
  if (tid == 0) part_max[blockIdx.x] = s_max[0];
}

__global__ void cu_steam_div(const float *u, const float *v, const float *w, const uint8_t *solid,
                             float *div, float *p0, SteamCuParams P)
{
  int i = blockIdx.x * blockDim.x + threadIdx.x;
  int j = blockIdx.y * blockDim.y + threadIdx.y;
  int k = blockIdx.z * blockDim.z + threadIdx.z;
  if (i >= P.nx || j >= P.ny || k >= P.nz) return;
  int sy = P.nx, sz = P.nx * P.ny, idx = k * sz + j * sy + i;
  p0[idx] = 0.0f;
  if (cu_steam_solid(P, solid, i, j, k)) { div[idx] = 0.0f; return; }
  div[idx] = -0.5f * P.dx * ((u[idx + 1] - u[idx - 1]) + (v[idx + sy] - v[idx - sy]) + (w[idx + sz] - w[idx - sz]));
}

__global__ void cu_steam_jacobi(const float *div, const float *p_in, float *p_out,
                                const uint8_t *solid, SteamCuParams P)
{
  int i = blockIdx.x * blockDim.x + threadIdx.x;
  int j = blockIdx.y * blockDim.y + threadIdx.y;
  int k = blockIdx.z * blockDim.z + threadIdx.z;
  if (i >= P.nx || j >= P.ny || k >= P.nz) return;
  int sy = P.nx, sz = P.nx * P.ny, idx = k * sz + j * sy + i;
  if (cu_steam_solid(P, solid, i, j, k)) { p_out[idx] = 0.0f; return; }
  float pc = p_in[idx], s = div[idx];
  s += cu_steam_solid(P, solid, i - 1, j, k) ? pc : p_in[idx - 1];
  s += cu_steam_solid(P, solid, i + 1, j, k) ? pc : p_in[idx + 1];
  s += cu_steam_solid(P, solid, i, j - 1, k) ? pc : p_in[idx - sy];
  s += cu_steam_solid(P, solid, i, j + 1, k) ? pc : p_in[idx + sy];
  s += cu_steam_solid(P, solid, i, j, k - 1) ? pc : p_in[idx - sz];
  s += cu_steam_solid(P, solid, i, j, k + 1) ? pc : p_in[idx + sz];
  p_out[idx] = s / 6.0f;
}

__global__ void cu_steam_grad_sub(float *u, float *v, float *w, const float *p,
                                  const uint8_t *solid, SteamCuParams P)
{
  int i = blockIdx.x * blockDim.x + threadIdx.x;
  int j = blockIdx.y * blockDim.y + threadIdx.y;
  int k = blockIdx.z * blockDim.z + threadIdx.z;
  if (i >= P.nx || j >= P.ny || k >= P.nz) return;
  int sy = P.nx, sz = P.nx * P.ny, idx = k * sz + j * sy + i;
  if (cu_steam_solid(P, solid, i, j, k)) { u[idx] = v[idx] = w[idx] = 0.0f; return; }
  float pc = p[idx], inv2 = 0.5f * P.inv_dx;
  u[idx] -= inv2 * ((cu_steam_solid(P, solid, i + 1, j, k) ? pc : p[idx + 1]) - (cu_steam_solid(P, solid, i - 1, j, k) ? pc : p[idx - 1]));
  v[idx] -= inv2 * ((cu_steam_solid(P, solid, i, j + 1, k) ? pc : p[idx + sy]) - (cu_steam_solid(P, solid, i, j - 1, k) ? pc : p[idx - sy]));
  w[idx] -= inv2 * ((cu_steam_solid(P, solid, i, j, k + 1) ? pc : p[idx + sz]) - (cu_steam_solid(P, solid, i, j, k - 1) ? pc : p[idx - sz]));
}

__global__ void cu_steam_advect_vel(const float *u, const float *v, const float *w,
                                    float *u2, float *v2, float *w2, const uint8_t *solid, SteamCuParams P)
{
  int i = blockIdx.x * blockDim.x + threadIdx.x;
  int j = blockIdx.y * blockDim.y + threadIdx.y;
  int k = blockIdx.z * blockDim.z + threadIdx.z;
  if (i >= P.nx || j >= P.ny || k >= P.nz) return;
  int idx = (k * P.ny + j) * P.nx + i;
  if (cu_steam_solid(P, solid, i, j, k)) { u2[idx] = v2[idx] = w2[idx] = 0.0f; return; }
  float mx = float(i) - 0.5f * P.dt * P.inv_dx * u[idx];
  float my = float(j) - 0.5f * P.dt * P.inv_dx * v[idx];
  float mz = float(k) - 0.5f * P.dt * P.inv_dx * w[idx];
  float mu = cu_steam_sample(u, P.nx, P.ny, P.nz, mx, my, mz);
  float mv = cu_steam_sample(v, P.nx, P.ny, P.nz, mx, my, mz);
  float mw = cu_steam_sample(w, P.nx, P.ny, P.nz, mx, my, mz);
  float bx = float(i) - P.dt * P.inv_dx * mu;
  float by = float(j) - P.dt * P.inv_dx * mv;
  float bz = float(k) - P.dt * P.inv_dx * mw;
  u2[idx] = cu_steam_sample(u, P.nx, P.ny, P.nz, bx, by, bz);
  v2[idx] = cu_steam_sample(v, P.nx, P.ny, P.nz, bx, by, bz);
  w2[idx] = cu_steam_sample(w, P.nx, P.ny, P.nz, bx, by, bz);
}

__global__ void cu_steam_fwd(const float *src, const float *u, const float *v, const float *w,
                             const uint8_t *solid, float *fwd, SteamCuParams P)
{
  int i = blockIdx.x * blockDim.x + threadIdx.x;
  int j = blockIdx.y * blockDim.y + threadIdx.y;
  int k = blockIdx.z * blockDim.z + threadIdx.z;
  if (i >= P.nx || j >= P.ny || k >= P.nz) return;
  int idx = (k * P.ny + j) * P.nx + i;
  if (cu_steam_solid(P, solid, i, j, k)) { fwd[idx] = 0.0f; return; }
  fwd[idx] = cu_steam_sample(src, P.nx, P.ny, P.nz,
                             float(i) - P.dt * P.inv_dx * u[idx],
                             float(j) - P.dt * P.inv_dx * v[idx],
                             float(k) - P.dt * P.inv_dx * w[idx]) * (P.use_bfecc ? 1.0f : P.decay_d);
}

__global__ void cu_steam_bwd(const float *fwd, const float *u, const float *v, const float *w,
                             float *bwd, SteamCuParams P)
{
  int i = blockIdx.x * blockDim.x + threadIdx.x;
  int j = blockIdx.y * blockDim.y + threadIdx.y;
  int k = blockIdx.z * blockDim.z + threadIdx.z;
  if (i >= P.nx || j >= P.ny || k >= P.nz) return;
  int idx = (k * P.ny + j) * P.nx + i;
  bwd[idx] = cu_steam_sample(fwd, P.nx, P.ny, P.nz,
                             float(i) + P.dt * P.inv_dx * u[idx],
                             float(j) + P.dt * P.inv_dx * v[idx],
                             float(k) + P.dt * P.inv_dx * w[idx]);
}

__global__ void cu_steam_bfecc(const float *src, const float *fwd, const float *bwd,
                               const float *u, const float *v, const float *w,
                               const uint8_t *solid, float *dst, SteamCuParams P)
{
  int i = blockIdx.x * blockDim.x + threadIdx.x;
  int j = blockIdx.y * blockDim.y + threadIdx.y;
  int k = blockIdx.z * blockDim.z + threadIdx.z;
  if (i >= P.nx || j >= P.ny || k >= P.nz) return;
  int idx = (k * P.ny + j) * P.nx + i;
  if (cu_steam_solid(P, solid, i, j, k)) { dst[idx] = 0.0f; return; }
  float bx = clamp_d(float(i) - P.dt * P.inv_dx * u[idx], 0.0f, float(P.nx - 1) - 1e-4f);
  float by = clamp_d(float(j) - P.dt * P.inv_dx * v[idx], 0.0f, float(P.ny - 1) - 1e-4f);
  float bz = clamp_d(float(k) - P.dt * P.inv_dx * w[idx], 0.0f, float(P.nz - 1) - 1e-4f);
  int i0 = int(bx), j0 = int(by), k0 = int(bz);
  int i1 = min(P.nx - 1, i0 + 1), j1 = min(P.ny - 1, j0 + 1), k1 = min(P.nz - 1, k0 + 1);
  int sy = P.nx, sz = P.nx * P.ny;
  float lo = 1e30f, hi = -1e30f;
  for (int ck = k0; ck <= k1; ++ck)
    for (int cj = j0; cj <= j1; ++cj)
      for (int ci = i0; ci <= i1; ++ci) {
        float val = src[ck * sz + cj * sy + ci];
        if (val < lo) lo = val;
        if (val > hi) hi = val;
      }
  dst[idx] = clamp_d(fwd[idx] + 0.5f * (src[idx] - bwd[idx]), lo, hi) * P.decay_d;
}

static bool has_cuda_device()
{
  int dev_cnt = 0;
  return (cudaGetDeviceCount(&dev_cnt) == cudaSuccess && dev_cnt > 0);
}

static inline uint32_t hash_u32_c(uint32_t x)
{
  x ^= x >> 16u; x *= 0x7feb352du;
  x ^= x >> 15u; x *= 0x846ca68bu;
  return x ^ (x >> 16u);
}

static inline float hash_f01_c(uint32_t x)
{
  return float(hash_u32_c(x) & 0x00FFFFFFu) / 16777216.0f;
}

struct CuApicContext {
  AngeloApicFluidDesc desc{};
  int32_t nx = 0, ny = 0, nz = 0, bx = 0, by = 0, bz = 0;
  int32_t max_tiles = 0, active_tiles = 0, last_tiles_required = 0;
  int32_t particle_count = 0, step_counter = 0;
  uint64_t emit_seq = 0;
  double volume_debt = 0.0;
  float pool_z = 0.0f;
  bool pool_valid = false;
  bool has_solid = false;

  float *d_pos = nullptr, *d_vel = nullptr, *d_C = nullptr, *d_age = nullptr;
  int32_t *d_tmap = nullptr, *d_tcrd = nullptr;
  uint32_t *d_mark = nullptr;
  float *d_u = nullptr, *d_v = nullptr, *d_w = nullptr;
  float *d_u2 = nullptr, *d_v2 = nullptr, *d_w2 = nullptr;
  float *d_uw = nullptr, *d_vw = nullptr, *d_ww = nullptr;
  float *d_rho = nullptr, *d_c1 = nullptr, *d_c2 = nullptr, *d_kap = nullptr, *d_kap2 = nullptr;
  float *d_p = nullptr, *d_rhs = nullptr, *d_r = nullptr, *d_z = nullptr, *d_d = nullptr, *d_Ap = nullptr;
  float *d_part_dot = nullptr, *d_part_max = nullptr, *d_slow_z = nullptr;
  ApicCuPcgState *d_state = nullptr;
  float *d_age_g = nullptr;
  uint8_t *d_fmask = nullptr, *d_vu = nullptr, *d_vv = nullptr, *d_vw_f = nullptr;
  uint8_t *d_vu2 = nullptr, *d_vv2 = nullptr, *d_vw2 = nullptr;
  float *d_sphi = nullptr, *d_sopen = nullptr;
  std::vector<float> h_emit_pos, h_emit_vel, h_emit_C, h_emit_age;
  std::vector<uint32_t> h_mark;
  std::vector<int32_t> h_tmap, h_tcrd;
};

struct CuSteamContext {
  AngeloSteamSimDesc desc{};
  float *d_u = nullptr, *d_v = nullptr, *d_w = nullptr;
  float *d_u2 = nullptr, *d_v2 = nullptr, *d_w2 = nullptr;
  float *d_dens = nullptr, *d_temp = nullptr, *d_fuel = nullptr;
  float *d_fwd = nullptr, *d_bwd = nullptr, *d_tmp = nullptr;
  float *d_div = nullptr, *d_p0 = nullptr, *d_p1 = nullptr;
  float *d_wx = nullptr, *d_wy = nullptr, *d_wz = nullptr, *d_omag = nullptr;
  float *d_part_max = nullptr, *d_max_div = nullptr;
  uint8_t *d_solid = nullptr;
};

template <typename T>
static bool cu_alloc_zero(T **ptr, size_t count)
{
  size_t bytes = std::max<size_t>(16u, count * sizeof(T));
  if (cudaMalloc(reinterpret_cast<void **>(ptr), bytes) != cudaSuccess) return false;
  if (cudaMemset(*ptr, 0, bytes) != cudaSuccess) { cudaFree(*ptr); *ptr = nullptr; return false; }
  return true;
}

static void cu_apic_destroy(AngeloApicGpuContext *gctx)
{
  auto *c = reinterpret_cast<CuApicContext *>(gctx);
  if (!c) return;
  auto F = [](void *p) { if (p) cudaFree(p); };
  F(c->d_pos); F(c->d_vel); F(c->d_C); F(c->d_age);
  F(c->d_tmap); F(c->d_tcrd); F(c->d_mark);
  F(c->d_u); F(c->d_v); F(c->d_w); F(c->d_u2); F(c->d_v2); F(c->d_w2);
  F(c->d_uw); F(c->d_vw); F(c->d_ww);
  F(c->d_rho); F(c->d_c1); F(c->d_c2); F(c->d_kap); F(c->d_kap2);
  F(c->d_p); F(c->d_rhs); F(c->d_r); F(c->d_z); F(c->d_d); F(c->d_Ap);
  F(c->d_part_dot); F(c->d_part_max); F(c->d_slow_z); F(c->d_state);
  F(c->d_age_g);
  F(c->d_fmask); F(c->d_vu); F(c->d_vv); F(c->d_vw_f);
  F(c->d_vu2); F(c->d_vv2); F(c->d_vw2);
  F(c->d_sphi); F(c->d_sopen);
  delete c;
}

static AngeloApicGpuContext *cu_apic_create(const AngeloApicFluidDesc *desc, int32_t nx, int32_t ny, int32_t nz)
{
  if (!has_cuda_device() || !desc) return nullptr;
  auto *c = new (std::nothrow) CuApicContext();
  if (!c) return nullptr;
  c->desc = *desc;
  c->nx = nx; c->ny = ny; c->nz = nz;
  c->bx = nx / kTileSide; c->by = ny / kTileSide; c->bz = nz / kTileSide;
  c->max_tiles = std::min(desc->max_tiles, c->bx * c->by * c->bz);
  c->pool_z = desc->domain_min[2];
  const size_t cap = size_t(desc->max_particles);
  const size_t pool_cells = size_t(c->max_tiles) * size_t(kTileCells);
  const size_t n_blocks = size_t(c->bx) * size_t(c->by) * size_t(c->bz);
  const size_t max_groups = std::max<size_t>(16u, (pool_cells + 255u) / 256u);
  bool ok = cu_alloc_zero(&c->d_pos, cap * 3u) && cu_alloc_zero(&c->d_vel, cap * 3u) &&
            cu_alloc_zero(&c->d_C, cap * 9u) && cu_alloc_zero(&c->d_age, cap) &&
            cu_alloc_zero(&c->d_tmap, n_blocks) && cu_alloc_zero(&c->d_tcrd, size_t(c->max_tiles) * 3u) &&
            cu_alloc_zero(&c->d_mark, n_blocks) &&
            cu_alloc_zero(&c->d_u, pool_cells) && cu_alloc_zero(&c->d_v, pool_cells) && cu_alloc_zero(&c->d_w, pool_cells) &&
            cu_alloc_zero(&c->d_u2, pool_cells) && cu_alloc_zero(&c->d_v2, pool_cells) && cu_alloc_zero(&c->d_w2, pool_cells) &&
            cu_alloc_zero(&c->d_uw, pool_cells) && cu_alloc_zero(&c->d_vw, pool_cells) && cu_alloc_zero(&c->d_ww, pool_cells) &&
            cu_alloc_zero(&c->d_rho, pool_cells) && cu_alloc_zero(&c->d_c1, pool_cells) && cu_alloc_zero(&c->d_c2, pool_cells) &&
            cu_alloc_zero(&c->d_kap, pool_cells) && cu_alloc_zero(&c->d_kap2, pool_cells) &&
            cu_alloc_zero(&c->d_p, pool_cells) && cu_alloc_zero(&c->d_rhs, pool_cells) &&
            cu_alloc_zero(&c->d_r, pool_cells) && cu_alloc_zero(&c->d_z, pool_cells) &&
            cu_alloc_zero(&c->d_d, pool_cells) && cu_alloc_zero(&c->d_Ap, pool_cells) &&
            cu_alloc_zero(&c->d_part_dot, max_groups) && cu_alloc_zero(&c->d_part_max, max_groups) &&
            cu_alloc_zero(&c->d_slow_z, 4096u) && cu_alloc_zero(&c->d_state, 1u) &&
            cu_alloc_zero(&c->d_age_g, pool_cells) && cu_alloc_zero(&c->d_fmask, pool_cells) &&
            cu_alloc_zero(&c->d_vu, pool_cells) && cu_alloc_zero(&c->d_vv, pool_cells) && cu_alloc_zero(&c->d_vw_f, pool_cells) &&
            cu_alloc_zero(&c->d_vu2, pool_cells) && cu_alloc_zero(&c->d_vv2, pool_cells) && cu_alloc_zero(&c->d_vw2, pool_cells);
  if (!ok) { cu_apic_destroy(reinterpret_cast<AngeloApicGpuContext *>(c)); return nullptr; }
  c->h_mark.assign(n_blocks, 0u);
  c->h_tmap.assign(n_blocks, -1); c->h_tcrd.assign(size_t(c->max_tiles) * 3u, 0);
  return reinterpret_cast<AngeloApicGpuContext *>(c);
}

static int32_t cu_apic_upload_solid(AngeloApicGpuContext *gctx, const float *sphi, const float *sopen, int32_t n)
{
  auto *c = reinterpret_cast<CuApicContext *>(gctx);
  if (!c || n <= 0) return ANGELO_APIC_ERR_INVALID_ARG;
  if (c->d_sphi) cudaFree(c->d_sphi);
  if (c->d_sopen) cudaFree(c->d_sopen);
  c->d_sphi = nullptr; c->d_sopen = nullptr;
  if (!cu_alloc_zero(&c->d_sphi, size_t(n)) || !cu_alloc_zero(&c->d_sopen, size_t(n))) return ANGELO_APIC_ERR_DEVICE_FAIL;
  if (cudaMemcpy(c->d_sphi, sphi, size_t(n) * sizeof(float), cudaMemcpyHostToDevice) != cudaSuccess ||
      cudaMemcpy(c->d_sopen, sopen, size_t(n) * sizeof(float), cudaMemcpyHostToDevice) != cudaSuccess)
    return ANGELO_APIC_ERR_DEVICE_FAIL;
  c->has_solid = true;
  return 0;
}

static int32_t cu_apic_upload_particles(AngeloApicGpuContext *gctx, const float *pos, const float *vel,
                                        const float *C, const float *age, int32_t count)
{
  auto *c = reinterpret_cast<CuApicContext *>(gctx);
  if (!c || count < 0 || count > c->desc.max_particles) return ANGELO_APIC_ERR_INVALID_ARG;
  c->particle_count = count;
  if (count > 0) {
    if (cudaMemcpy(c->d_pos, pos, size_t(count) * 3u * sizeof(float), cudaMemcpyHostToDevice) != cudaSuccess ||
        cudaMemcpy(c->d_vel, vel, size_t(count) * 3u * sizeof(float), cudaMemcpyHostToDevice) != cudaSuccess ||
        cudaMemcpy(c->d_C, C, size_t(count) * 9u * sizeof(float), cudaMemcpyHostToDevice) != cudaSuccess ||
        cudaMemcpy(c->d_age, age, size_t(count) * sizeof(float), cudaMemcpyHostToDevice) != cudaSuccess)
      return ANGELO_APIC_ERR_DEVICE_FAIL;
  }
  return 0;
}

static int32_t cu_apic_retile(CuApicContext *c, int32_t count, const AngeloApicFrameParams *fp,
                              int32_t *out_required)
{
  const size_t n_blocks = size_t(c->bx) * size_t(c->by) * size_t(c->bz);
  if (cudaMemset(c->d_mark, 0, n_blocks * sizeof(uint32_t)) != cudaSuccess) return ANGELO_APIC_ERR_DEVICE_FAIL;
  if (count > 0) {
    ApicCuParams Pm{};
    Pm.nx = c->nx; Pm.ny = c->ny; Pm.nz = c->nz;
    Pm.bx = c->bx; Pm.by = c->by; Pm.bz = c->bz;
    Pm.count = count; Pm.dx = c->desc.dx; Pm.inv_dx = 1.0f / c->desc.dx;
    Pm.dmin_x = c->desc.domain_min[0]; Pm.dmin_y = c->desc.domain_min[1]; Pm.dmin_z = c->desc.domain_min[2];
    const dim3 blk{256u};
    const dim3 grd{static_cast<uint32_t>((count + 255) / 256)};
    cu_apic_mark_tiles<<<grd, blk>>>(c->d_pos, c->d_mark, Pm);
    if (cudaGetLastError() != cudaSuccess) return ANGELO_APIC_ERR_DEVICE_FAIL;
  }
  if (cudaMemcpy(c->h_mark.data(), c->d_mark, n_blocks * sizeof(uint32_t), cudaMemcpyDeviceToHost) != cudaSuccess) {
    return ANGELO_APIC_ERR_DEVICE_FAIL;
  }
  if (fp && c->desc.emitter_mode == ANGELO_APIC_EMITTER_POUR_STREAM && fp->emit_active) {
    const float inv_tile = 1.0f / (c->desc.dx * float(kTileSide));
    int32_t tx = std::max(0, std::min(c->bx - 1, int32_t(std::floor((fp->inflow_pos[0] - c->desc.domain_min[0]) * inv_tile))));
    int32_t ty = std::max(0, std::min(c->by - 1, int32_t(std::floor((fp->inflow_pos[1] - c->desc.domain_min[1]) * inv_tile))));
    int32_t tz = std::max(0, std::min(c->bz - 1, int32_t(std::floor((fp->inflow_pos[2] - c->desc.domain_min[2]) * inv_tile))));
    for (int32_t dz = -1; dz <= 1; ++dz)
      for (int32_t dy = -1; dy <= 1; ++dy)
        for (int32_t dx_ = -1; dx_ <= 1; ++dx_) {
          int32_t nx_ = tx + dx_, ny_ = ty + dy, nz_ = tz + dz;
          if (nx_ >= 0 && ny_ >= 0 && nz_ >= 0 && nx_ < c->bx && ny_ < c->by && nz_ < c->bz)
            c->h_mark[(size_t(nz_) * size_t(c->by) + size_t(ny_)) * size_t(c->bx) + size_t(nx_)] = 1u;
        }
  }
  std::fill(c->h_tmap.begin(), c->h_tmap.end(), -1);
  int32_t required = 0, act = 0;
  for (int32_t tz = 0; tz < c->bz; ++tz)
    for (int32_t ty = 0; ty < c->by; ++ty)
      for (int32_t tx = 0; tx < c->bx; ++tx) {
        size_t idx = (size_t(tz) * size_t(c->by) + size_t(ty)) * size_t(c->bx) + size_t(tx);
        if (c->h_mark[idx] != 0u) {
          ++required;
          if (act < c->max_tiles) {
            c->h_tmap[idx] = act;
            c->h_tcrd[size_t(act) * 3 + 0] = tx;
            c->h_tcrd[size_t(act) * 3 + 1] = ty;
            c->h_tcrd[size_t(act) * 3 + 2] = tz;
            ++act;
          }
        }
      }
  c->active_tiles = act;
  c->last_tiles_required = required;
  if (out_required) *out_required = required;
  if (required > c->max_tiles) return ANGELO_APIC_ERR_TILE_OVERFLOW;
  if (cudaMemcpy(c->d_tmap, c->h_tmap.data(), n_blocks * sizeof(int32_t), cudaMemcpyHostToDevice) != cudaSuccess)
    return ANGELO_APIC_ERR_DEVICE_FAIL;
  if (act > 0 && cudaMemcpy(c->d_tcrd, c->h_tcrd.data(), size_t(act) * 3u * sizeof(int32_t), cudaMemcpyHostToDevice) != cudaSuccess)
    return ANGELO_APIC_ERR_DEVICE_FAIL;
  return 0;
}

static int32_t cu_apic_step_substeps(AngeloApicGpuContext *gctx, const AngeloApicFrameParams *fp,
                                     int32_t num_substeps, float sub_dt, int32_t *inout_count,
                                     int32_t *out_active_tiles, int32_t *out_tiles_required,
                                     int32_t *out_mgpcg_iters, int32_t *out_pool_valid,
                                     int32_t *out_collider_hits, int32_t *out_pressure_solver,
                                     float *out_pool_z, float *out_max_speed, float *out_max_div)
{
  auto *c = reinterpret_cast<CuApicContext *>(gctx);
  if (!c || !fp || !inout_count) return ANGELO_APIC_ERR_INVALID_ARG;
  int32_t count = *inout_count;
  const float dx = c->desc.dx, inv_dx = 1.0f / dx;
  float t_now = fp->sim_time;

  if (cudaMemset(c->d_state, 0, sizeof(ApicCuPcgState)) != cudaSuccess) return ANGELO_APIC_ERR_DEVICE_FAIL;

  for (int32_t sub = 0; sub < num_substeps; ++sub) {
    /* Continuous pour inflow emission with flutter, wander, and parabolic velocity profile. */
    if (c->desc.emitter_mode == ANGELO_APIC_EMITTER_POUR_STREAM && fp->emit_active &&
        fp->flow_rate_m3_s > 0.0f && fp->inflow_radius_m > 0.0f && count < c->desc.max_particles)
    {
      float flutter = 1.0f;
      if (fp->flutter_amp > 1e-5f) {
        float s = 0.0f;
        for (int32_t m = 1; m <= 6; ++m) {
          float freq = 1.7f * float(m) * float(m) * 0.55f + 0.9f * float(m);
          float ph = float(hash_u32_c(uint32_t(c->desc.seed + m * 97))) * (2.0f * kPi / 4294967296.0f);
          s += std::sin(2.0f * kPi * freq * t_now + ph) / float(m);
        }
        flutter = std::max(0.6f, std::min(1.4f, 1.0f + fp->flutter_amp * 0.45f * s));
      }
      float wx_o = (fp->wander_amp_m > 1e-7f) ? (fp->wander_amp_m * std::sin(2.0f * kPi * 1.15f * t_now + 0.4f)) : 0.0f;
      float wy_o = (fp->wander_amp_m > 1e-7f) ? (fp->wander_amp_m * std::cos(2.0f * kPi * 0.87f * t_now + 1.7f)) : 0.0f;
      const double vp = (double(dx) * double(dx) * double(dx)) / double(std::max(1, c->desc.particles_per_cell));
      const double target_vol = double(fp->flow_rate_m3_s) * double(flutter) * double(sub_dt) + c->volume_debt;
      int32_t n_emit = int32_t(std::floor(target_vol / std::max(1e-18, vp)));
      if (n_emit > 0) {
        n_emit = std::min(n_emit, c->desc.max_particles - count);
        c->volume_debt = std::max(0.0, target_vol - double(n_emit) * vp);
        const int32_t start_id = count;
        c->h_emit_pos.resize(size_t(n_emit) * 3u);
        c->h_emit_vel.resize(size_t(n_emit) * 3u);
        c->h_emit_C.assign(size_t(n_emit) * 9u, 0.0f);
        c->h_emit_age.resize(size_t(n_emit));
        const float dz_slab = std::max(dx * 0.5f, std::fabs(fp->inflow_vel[2]) * sub_dt);
        constexpr float kGA = 2.39996322972865332f;
        for (int32_t k = 0; k < n_emit; ++k) {
          uint64_t seq = c->emit_seq++;
          float rad = fp->inflow_radius_m * std::sqrt(std::min(0.995f, hash_f01_c(uint32_t(seq * 3u + 1u))));
          float ang = float(seq) * kGA + hash_f01_c(uint32_t(seq * 3u + 2u)) * 0.35f;
          c->h_emit_pos[size_t(k) * 3 + 0] = fp->inflow_pos[0] + wx_o + rad * std::cos(ang);
          c->h_emit_pos[size_t(k) * 3 + 1] = fp->inflow_pos[1] + wy_o + rad * std::sin(ang);
          c->h_emit_pos[size_t(k) * 3 + 2] = fp->inflow_pos[2] - ((float(k) + 0.5f) / float(n_emit)) * dz_slab;
          float rr = rad / std::max(1e-6f, fp->inflow_radius_m);
          float par = 1.0f + 0.15f * (1.0f - rr * rr);
          c->h_emit_vel[size_t(k) * 3 + 0] = fp->inflow_vel[0];
          c->h_emit_vel[size_t(k) * 3 + 1] = fp->inflow_vel[1];
          c->h_emit_vel[size_t(k) * 3 + 2] = fp->inflow_vel[2] * par;
          c->h_emit_age[size_t(k)] = t_now;
          ++count;
        }
        if (cudaMemcpy(c->d_pos + size_t(start_id) * 3u, c->h_emit_pos.data(), size_t(n_emit) * 3u * sizeof(float), cudaMemcpyHostToDevice) != cudaSuccess ||
            cudaMemcpy(c->d_vel + size_t(start_id) * 3u, c->h_emit_vel.data(), size_t(n_emit) * 3u * sizeof(float), cudaMemcpyHostToDevice) != cudaSuccess ||
            cudaMemcpy(c->d_C + size_t(start_id) * 9u, c->h_emit_C.data(), size_t(n_emit) * 9u * sizeof(float), cudaMemcpyHostToDevice) != cudaSuccess ||
            cudaMemcpy(c->d_age + size_t(start_id), c->h_emit_age.data(), size_t(n_emit) * sizeof(float), cudaMemcpyHostToDevice) != cudaSuccess)
        {
          return ANGELO_APIC_ERR_DEVICE_FAIL;
        }
      }
      else {
        c->volume_debt = target_vol;
      }
    }
    c->particle_count = count;
    if (count == 0) { t_now += sub_dt; continue; }

    /* GPU-side sparse tile marking + explicit overflow check (no 60 MB particle D2H copy!). */
    const int32_t rint = std::max(1, c->desc.retile_interval);
    if (c->active_tiles == 0 || (c->step_counter % rint) == 0) {
      int32_t req = 0;
      int32_t rrc = cu_apic_retile(c, count, fp, &req);
      if (rrc < 0) {
        *inout_count = count;
        if (out_active_tiles) *out_active_tiles = c->active_tiles;
        if (out_tiles_required) *out_tiles_required = req;
        return rrc;
      }
    }
    if (c->active_tiles <= 0) { t_now += sub_dt; continue; }

    const int32_t n_cells = c->active_tiles * kTileCells;
    const int32_t n_groups = (n_cells + 255) / 256;
    const dim3 blk{256u};
    const dim3 g_cells{static_cast<uint32_t>(n_groups)};
    const dim3 g_parts{static_cast<uint32_t>((count + 255) / 256)};

    ApicCuParams P{};
    P.nx = c->nx; P.ny = c->ny; P.nz = c->nz;
    P.bx = c->bx; P.by = c->by; P.bz = c->bz;
    P.active_tiles = c->active_tiles; P.count = count;
    P.particles_per_cell = c->desc.particles_per_cell;
    P.has_solid = c->has_solid ? 1 : 0;
    P.spout_on = (c->desc.emitter_mode == ANGELO_APIC_EMITTER_POUR_STREAM && fp->emit_active) ? 1 : 0;
    P.dx = dx; P.inv_dx = inv_dx; P.dt = sub_dt;
    P.dmin_x = c->desc.domain_min[0]; P.dmin_y = c->desc.domain_min[1]; P.dmin_z = c->desc.domain_min[2];
    P.dmax_x = c->desc.domain_max[0]; P.dmax_y = c->desc.domain_max[1]; P.dmax_z = c->desc.domain_max[2];
    P.gx = c->desc.gravity[0] - fp->container_accel[0];
    P.gy = c->desc.gravity[1] - fp->container_accel[1];
    P.gz = c->desc.gravity[2] - fp->container_accel[2];
    P.rest_density = c->desc.rest_density; P.surface_tension = c->desc.surface_tension;
    P.sigma_coeff = (c->desc.surface_tension > 1e-7f)
                        ? (c->desc.surface_tension / std::max(1.0f, c->desc.rest_density)) * (sub_dt * inv_dx * inv_dx)
                        : 0.0f;
    P.nu = c->desc.kinematic_viscosity; P.foam_nu = c->desc.foam_viscosity;
    P.foam_drag_lin = c->desc.foam_drag_linear; P.foam_drag_quad = c->desc.foam_drag_quad;
    P.foam_reach = c->desc.foam_reach_m; P.foam_ramp = std::max(0.0f, std::min(1.0f, fp->foam_ramp));
    P.pool_z = c->pool_z; P.vol_k = std::max(0.0f, std::min(0.25f, c->desc.volume_correction));
    P.inflow_x = fp->inflow_pos[0]; P.inflow_y = fp->inflow_pos[1]; P.inflow_z = fp->inflow_pos[2];
    P.inflow_r = fp->inflow_radius_m;
    P.inflow_vx = fp->inflow_vel[0]; P.inflow_vy = fp->inflow_vel[1]; P.inflow_vz = fp->inflow_vel[2];
    P.pcg_tol = (c->desc.mgpcg_tol > 0.0f) ? c->desc.mgpcg_tol : 1e-4f;

    cu_apic_zero<<<g_cells, blk>>>(c->d_u, c->d_v, c->d_w, c->d_uw, c->d_vw, c->d_ww, c->d_rho, c->d_age_g, n_cells);
    cu_apic_p2g<<<g_parts, blk>>>(c->d_pos, c->d_vel, c->d_C, c->d_age, c->d_tmap,
                                  c->d_u, c->d_v, c->d_w, c->d_uw, c->d_vw, c->d_ww, c->d_rho, c->d_age_g, P);
    cu_apic_norm_forces<<<g_cells, blk>>>(c->d_tcrd, c->d_u, c->d_v, c->d_w, c->d_uw, c->d_vw, c->d_ww,
                                          c->d_rho, c->d_age_g, c->d_vu, c->d_vv, c->d_vw_f, c->d_c2, c->d_sopen, P);
    if (std::max(P.nu, P.foam_nu) > 1e-8f) {
      cu_apic_viscosity<<<g_cells, blk>>>(c->d_tcrd, c->d_tmap, c->d_u, c->d_v, c->d_w,
                                          c->d_vu, c->d_vv, c->d_vw_f, c->d_u2, c->d_v2, c->d_w2, P);
      std::swap(c->d_u, c->d_u2); std::swap(c->d_v, c->d_v2); std::swap(c->d_w, c->d_w2);
    }
    for (int32_t ex = 0; ex < 2; ++ex) {
      cu_apic_extrapolate<<<g_cells, blk>>>(c->d_tcrd, c->d_tmap, c->d_u, c->d_v, c->d_w, c->d_vu, c->d_vv, c->d_vw_f,
                                            c->d_u2, c->d_v2, c->d_w2, c->d_vu2, c->d_vv2, c->d_vw2, P);
      std::swap(c->d_u, c->d_u2); std::swap(c->d_v, c->d_v2); std::swap(c->d_w, c->d_w2);
      std::swap(c->d_vu, c->d_vu2); std::swap(c->d_vv, c->d_vv2); std::swap(c->d_vw_f, c->d_vw2);
    }
    cu_apic_solid_bc<<<g_cells, blk>>>(c->d_tcrd, c->d_sopen, c->d_u, c->d_v, c->d_w, P);
    P.rb_color = 0;
    cu_apic_blur<<<g_cells, blk>>>(c->d_tcrd, c->d_tmap, c->d_sopen, c->d_c2, c->d_c1, c->d_fmask, P);
    if (P.surface_tension > 1e-7f) {
      P.rb_color = 1;
      cu_apic_blur<<<g_cells, blk>>>(c->d_tcrd, c->d_tmap, c->d_sopen, c->d_c1, c->d_c2, c->d_fmask, P);
      cu_apic_curv<<<g_cells, blk>>>(c->d_tcrd, c->d_tmap, c->d_c1, c->d_c2, c->d_kap, P);
      cu_apic_kap_smooth<<<g_cells, blk>>>(c->d_tcrd, c->d_tmap, c->d_c1, c->d_kap, c->d_kap2, P);
    }
    cu_apic_build_rhs<<<g_cells, blk>>>(c->d_tcrd, c->d_tmap, c->d_sopen, c->d_fmask, c->d_u, c->d_v, c->d_w,
                                        c->d_rho, c->d_c1, c->d_kap2, c->d_rhs, c->d_p, P);

    /* Zero-sync GPU Symmetric-RBGS Preconditioned Conjugate Gradient (PCG_RBGS). */
    auto run_sym_rbgs = [&](const float *rhs_d, float *x_d) {
      const int32_t seq[3] = {0, 1, 0};
      for (int32_t k = 0; k < 3; ++k) {
        P.rb_color = seq[k];
        cu_apic_rbgs<<<g_cells, blk>>>(c->d_tcrd, c->d_tmap, c->d_sopen, c->d_fmask,
                                       c->d_c1, rhs_d, x_d, c->d_state, P);
      }
    };
    cu_apic_pcg_init<<<g_cells, blk>>>(c->d_fmask, c->d_rhs, c->d_p, c->d_r, c->d_z, c->d_d, c->d_Ap, c->d_state, P);
    run_sym_rbgs(c->d_r, c->d_z);
    cu_apic_pcg_init_d<<<g_cells, blk>>>(c->d_fmask, c->d_z, c->d_d, n_cells);
    cu_apic_pcg_reduce_dot_max<<<g_cells, blk>>>(c->d_r, c->d_z, c->d_fmask, c->d_part_dot, c->d_part_max, c->d_state, n_cells);
    cu_apic_pcg_fin_init<<<1u, blk>>>(c->d_part_dot, c->d_part_max, c->d_state);

    const int32_t max_pcg_it = std::max(4, std::min(64, c->desc.mgpcg_max_iters));
    for (int32_t it = 0; it < max_pcg_it; ++it) {
      cu_apic_matvec<<<g_cells, blk>>>(c->d_tcrd, c->d_tmap, c->d_sopen, c->d_fmask,
                                       c->d_c1, c->d_d, c->d_Ap, c->d_state, P);
      cu_apic_pcg_reduce_dot_max<<<g_cells, blk>>>(c->d_d, c->d_Ap, c->d_fmask, c->d_part_dot, c->d_part_max, c->d_state, n_cells);
      cu_apic_pcg_fin_alpha<<<1u, blk>>>(c->d_part_dot, c->d_state);
      cu_apic_pcg_update_pr<<<g_cells, blk>>>(c->d_fmask, c->d_d, c->d_Ap, c->d_p, c->d_r, c->d_z, c->d_state, n_cells);
      run_sym_rbgs(c->d_r, c->d_z);
      cu_apic_pcg_reduce_dot_max<<<g_cells, blk>>>(c->d_r, c->d_z, c->d_fmask, c->d_part_dot, c->d_part_max, c->d_state, n_cells);
      cu_apic_pcg_fin_beta<<<1u, blk>>>(c->d_part_dot, c->d_part_max, c->d_state, P.pcg_tol);
      cu_apic_pcg_update_d<<<g_cells, blk>>>(c->d_fmask, c->d_z, c->d_d, c->d_state, n_cells);
    }

    cu_apic_project<<<g_cells, blk>>>(c->d_tcrd, c->d_tmap, c->d_sopen, c->d_fmask, c->d_c1, c->d_kap2, c->d_p,
                                      c->d_u, c->d_v, c->d_w, c->d_vu, c->d_vv, c->d_vw_f,
                                      c->d_uw, c->d_vw, c->d_ww, P);
    if (sub == num_substeps - 1) {
      cu_apic_max_div<<<g_cells, blk>>>(c->d_tcrd, c->d_tmap, c->d_fmask, c->d_u, c->d_v, c->d_w, c->d_part_max, P);
      cu_apic_fin_max_scalar<<<1u, blk>>>(c->d_part_max, n_groups, &c->d_state->max_div);
    }
    for (int32_t ex = 0; ex < 3; ++ex) {
      cu_apic_extrapolate<<<g_cells, blk>>>(c->d_tcrd, c->d_tmap, c->d_u, c->d_v, c->d_w, c->d_vu, c->d_vv, c->d_vw_f,
                                            c->d_u2, c->d_v2, c->d_w2, c->d_vu2, c->d_vv2, c->d_vw2, P);
      std::swap(c->d_u, c->d_u2); std::swap(c->d_v, c->d_v2); std::swap(c->d_w, c->d_w2);
      std::swap(c->d_vu, c->d_vu2); std::swap(c->d_vv, c->d_vv2); std::swap(c->d_vw_f, c->d_vw2);
    }
    cu_apic_solid_bc<<<g_cells, blk>>>(c->d_tcrd, c->d_sopen, c->d_u, c->d_v, c->d_w, P);
    cu_apic_g2p<<<g_parts, blk>>>(c->d_pos, c->d_vel, c->d_C, c->d_tmap, c->d_u, c->d_v, c->d_w, c->d_sphi, c->d_state, P);
    t_now += sub_dt;
    ++c->step_counter;
  }

  /* Lightweight GPU telemetry sampling (<= 16 KB D2H instead of 60 MB!). */
  if (count > 0) {
    const int32_t stride = std::max(1, count / 4096);
    const int32_t n_samples = (count + stride - 1) / stride;
    const int32_t n_sg = std::max(1, (n_samples + 255) / 256);
    const float nozzle_cap = fp->emit_active ? (fp->inflow_pos[2] - dx * 4.0f) : (c->desc.domain_max[2] + 1.0f);
    cu_apic_sample_stats<<<uint32_t(n_sg), 256u>>>(
        c->d_pos, c->d_vel, count, stride, nozzle_cap, c->d_slow_z, 4096, c->d_state, c->d_part_max);
    cu_apic_fin_max_scalar<<<1u, 256u>>>(c->d_part_max, n_sg, &c->d_state->max_speed2);
  }
  if (cudaGetLastError() != cudaSuccess || cudaDeviceSynchronize() != cudaSuccess) {
    return ANGELO_APIC_ERR_DEVICE_FAIL;
  }

  ApicCuPcgState h_st{};
  if (cudaMemcpy(&h_st, c->d_state, sizeof(h_st), cudaMemcpyDeviceToHost) != cudaSuccess) {
    return ANGELO_APIC_ERR_DEVICE_FAIL;
  }
  const int32_t slow_n = std::min<int32_t>(4096, int32_t(h_st.slow_count));
  if (slow_n >= 8) {
    std::vector<float> slow_z(static_cast<size_t>(slow_n), 0.0f);
    if (cudaMemcpy(slow_z.data(), c->d_slow_z, size_t(slow_n) * sizeof(float), cudaMemcpyDeviceToHost) == cudaSuccess) {
      size_t k90 = (size_t(slow_n) * 90u) / 100u;
      std::nth_element(slow_z.begin(), slow_z.begin() + ptrdiff_t(k90), slow_z.end());
      c->pool_z = slow_z[k90];
      c->pool_valid = true;
    }
  }

  *inout_count = count;
  c->particle_count = count;
  if (out_active_tiles) *out_active_tiles = c->active_tiles;
  if (out_tiles_required) *out_tiles_required = c->last_tiles_required;
  if (out_mgpcg_iters) *out_mgpcg_iters = num_substeps > 0 ? (h_st.total_iters / num_substeps) : 0;
  if (out_pool_valid) *out_pool_valid = c->pool_valid ? 1 : 0;
  if (out_collider_hits) *out_collider_hits = int32_t(h_st.collider_hits);
  if (out_pressure_solver) *out_pressure_solver = ANGELO_APIC_PRESSURE_PCG_RBGS;
  if (out_pool_z) *out_pool_z = c->pool_z;
  if (out_max_speed) *out_max_speed = std::isfinite(h_st.max_speed2) ? std::sqrt(std::max(0.0f, h_st.max_speed2)) : 0.0f;
  if (out_max_div) *out_max_div = std::isfinite(h_st.max_div) ? h_st.max_div : 0.0f;
  return ANGELO_GPUSIM_BACKEND_CUDA;
}

static int32_t cu_apic_read_particles(AngeloApicGpuContext *gctx, int32_t count,
                                      float *out_pos, float *out_vel, float *out_C, float *out_age)
{
  auto *c = reinterpret_cast<CuApicContext *>(gctx);
  if (!c || count <= 0) return 0;
  if (out_pos && cudaMemcpy(out_pos, c->d_pos, size_t(count) * 3u * sizeof(float), cudaMemcpyDeviceToHost) != cudaSuccess)
    return ANGELO_APIC_ERR_DEVICE_FAIL;
  if (out_vel && cudaMemcpy(out_vel, c->d_vel, size_t(count) * 3u * sizeof(float), cudaMemcpyDeviceToHost) != cudaSuccess)
    return ANGELO_APIC_ERR_DEVICE_FAIL;
  if (out_C && cudaMemcpy(out_C, c->d_C, size_t(count) * 9u * sizeof(float), cudaMemcpyDeviceToHost) != cudaSuccess)
    return ANGELO_APIC_ERR_DEVICE_FAIL;
  if (out_age && cudaMemcpy(out_age, c->d_age, size_t(count) * sizeof(float), cudaMemcpyDeviceToHost) != cudaSuccess)
    return ANGELO_APIC_ERR_DEVICE_FAIL;
  return 0;
}

static int32_t cu_apic_read_surface_grid(AngeloApicGpuContext *gctx,
                                         float *out_c1, float *out_u, float *out_v, float *out_w, float *out_age,
                                         int32_t *out_active_tiles, int32_t *out_tile_coords, int32_t *out_tile_map)
{
  auto *c = reinterpret_cast<CuApicContext *>(gctx);
  if (!c) return ANGELO_APIC_ERR_INVALID_ARG;
  /* Zero-lag post-advection surface reconstruction from FINAL particle positions! */
  if (c->particle_count > 0) {
    if (c->active_tiles <= 0) {
      int32_t req = 0;
      int32_t rrc = cu_apic_retile(c, c->particle_count, nullptr, &req);
      if (rrc < 0) return rrc;
    }
    if (c->active_tiles > 0) {
      const int32_t n_cells = c->active_tiles * kTileCells;
      const dim3 blk{256u};
      const dim3 g_cells{static_cast<uint32_t>((n_cells + 255) / 256)};
      const dim3 g_parts{static_cast<uint32_t>((c->particle_count + 255) / 256)};
      ApicCuParams P{};
      P.nx = c->nx; P.ny = c->ny; P.nz = c->nz;
      P.bx = c->bx; P.by = c->by; P.bz = c->bz;
      P.active_tiles = c->active_tiles; P.count = c->particle_count;
      P.particles_per_cell = c->desc.particles_per_cell;
      P.has_solid = c->has_solid ? 1 : 0; P.rb_color = 2;
      P.dx = c->desc.dx; P.inv_dx = 1.0f / c->desc.dx;
      P.dmin_x = c->desc.domain_min[0]; P.dmin_y = c->desc.domain_min[1]; P.dmin_z = c->desc.domain_min[2];
      P.dmax_x = c->desc.domain_max[0]; P.dmax_y = c->desc.domain_max[1]; P.dmax_z = c->desc.domain_max[2];
      cu_apic_surf_zero<<<g_cells, blk>>>(c->d_rho, c->d_age_g, n_cells);
      cu_apic_surf_splat<<<g_parts, blk>>>(c->d_pos, c->d_age, c->d_tmap, c->d_rho, c->d_age_g, P);
      cu_apic_surf_norm<<<g_cells, blk>>>(c->d_tcrd, c->d_sopen, c->d_rho, c->d_age_g, c->d_c2, P);
      cu_apic_blur<<<g_cells, blk>>>(c->d_tcrd, c->d_tmap, c->d_sopen, c->d_c2, c->d_c1, c->d_fmask, P);
      if (cudaGetLastError() != cudaSuccess || cudaDeviceSynchronize() != cudaSuccess) {
        return ANGELO_APIC_ERR_DEVICE_FAIL;
      }
    }
  }
  if (out_active_tiles) *out_active_tiles = c->active_tiles;
  if (out_tile_map) std::memcpy(out_tile_map, c->h_tmap.data(), c->h_tmap.size() * sizeof(int32_t));
  if (c->active_tiles <= 0) return 0;
  const size_t n_cells = size_t(c->active_tiles) * size_t(kTileCells);
  if (out_tile_coords) std::memcpy(out_tile_coords, c->h_tcrd.data(), size_t(c->active_tiles) * 3u * sizeof(int32_t));
  if (out_c1 && cudaMemcpy(out_c1, c->d_c1, n_cells * sizeof(float), cudaMemcpyDeviceToHost) != cudaSuccess)
    return ANGELO_APIC_ERR_DEVICE_FAIL;
  if (out_u && cudaMemcpy(out_u, c->d_u, n_cells * sizeof(float), cudaMemcpyDeviceToHost) != cudaSuccess)
    return ANGELO_APIC_ERR_DEVICE_FAIL;
  if (out_v && cudaMemcpy(out_v, c->d_v, n_cells * sizeof(float), cudaMemcpyDeviceToHost) != cudaSuccess)
    return ANGELO_APIC_ERR_DEVICE_FAIL;
  if (out_w && cudaMemcpy(out_w, c->d_w, n_cells * sizeof(float), cudaMemcpyDeviceToHost) != cudaSuccess)
    return ANGELO_APIC_ERR_DEVICE_FAIL;
  if (out_age && cudaMemcpy(out_age, c->d_age_g, n_cells * sizeof(float), cudaMemcpyDeviceToHost) != cudaSuccess)
    return ANGELO_APIC_ERR_DEVICE_FAIL;
  return 0;
}

static void cu_steam_destroy(AngeloSteamGpuContext *gctx)
{
  auto *c = reinterpret_cast<CuSteamContext *>(gctx);
  if (!c) return;
  auto F = [](void *p) { if (p) cudaFree(p); };
  F(c->d_u); F(c->d_v); F(c->d_w); F(c->d_u2); F(c->d_v2); F(c->d_w2);
  F(c->d_dens); F(c->d_temp); F(c->d_fuel); F(c->d_fwd); F(c->d_bwd); F(c->d_tmp);
  F(c->d_div); F(c->d_p0); F(c->d_p1);
  F(c->d_wx); F(c->d_wy); F(c->d_wz); F(c->d_omag);
  F(c->d_part_max); F(c->d_max_div); F(c->d_solid);
  delete c;
}

static AngeloSteamGpuContext *cu_steam_create(const AngeloSteamSimDesc *desc)
{
  if (!has_cuda_device() || !desc) return nullptr;
  auto *c = new (std::nothrow) CuSteamContext();
  if (!c) return nullptr;
  c->desc = *desc;
  const size_t n3 = size_t(desc->nx) * size_t(desc->ny) * size_t(desc->nz);
  const size_t n_groups = std::max<size_t>(1u, (n3 + 255u) / 256u);
  bool ok = cu_alloc_zero(&c->d_u, n3) && cu_alloc_zero(&c->d_v, n3) && cu_alloc_zero(&c->d_w, n3) &&
            cu_alloc_zero(&c->d_u2, n3) && cu_alloc_zero(&c->d_v2, n3) && cu_alloc_zero(&c->d_w2, n3) &&
            cu_alloc_zero(&c->d_dens, n3) && cu_alloc_zero(&c->d_temp, n3) && cu_alloc_zero(&c->d_fuel, n3) &&
            cu_alloc_zero(&c->d_fwd, n3) && cu_alloc_zero(&c->d_bwd, n3) && cu_alloc_zero(&c->d_tmp, n3) &&
            cu_alloc_zero(&c->d_div, n3) && cu_alloc_zero(&c->d_p0, n3) && cu_alloc_zero(&c->d_p1, n3) &&
            cu_alloc_zero(&c->d_wx, n3) && cu_alloc_zero(&c->d_wy, n3) && cu_alloc_zero(&c->d_wz, n3) &&
            cu_alloc_zero(&c->d_omag, n3) && cu_alloc_zero(&c->d_part_max, n_groups) &&
            cu_alloc_zero(&c->d_max_div, 1u) && cu_alloc_zero(&c->d_solid, n3);
  if (!ok) { cu_steam_destroy(reinterpret_cast<AngeloSteamGpuContext *>(c)); return nullptr; }
  return reinterpret_cast<AngeloSteamGpuContext *>(c);
}

static int32_t cu_steam_upload_solid(AngeloSteamGpuContext *gctx, const uint8_t *solid_mask, int32_t n)
{
  auto *c = reinterpret_cast<CuSteamContext *>(gctx);
  if (!c || !solid_mask || n <= 0) return ANGELO_APIC_ERR_INVALID_ARG;
  return (cudaMemcpy(c->d_solid, solid_mask, size_t(n), cudaMemcpyHostToDevice) == cudaSuccess) ? 0 : ANGELO_APIC_ERR_DEVICE_FAIL;
}

static int32_t cu_steam_step_frame(AngeloSteamGpuContext *gctx, const AngeloSteamFrameParams *fp,
                                   float *out_density, float *out_temperature, float *out_max_div)
{
  auto *c = reinterpret_cast<CuSteamContext *>(gctx);
  if (!c || !fp) return ANGELO_APIC_ERR_INVALID_ARG;
  const int32_t nx = c->desc.nx, ny = c->desc.ny, nz = c->desc.nz;
  const size_t n3 = size_t(nx) * size_t(ny) * size_t(nz);
  const int32_t n_groups = int32_t((n3 + 255u) / 256u);
  const int32_t subs = std::max(1, std::min(12, c->desc.substeps > 0 ? c->desc.substeps : 3));
  const int32_t piters = std::max(4, std::min(60, c->desc.pressure_iters > 0 ? c->desc.pressure_iters : 20));
  const float dt = std::max(1e-5f, fp->frame_dt) / float(subs);
  dim3 blk(8u, 8u, 4u);
  dim3 grd(uint32_t((nx + 7) / 8), uint32_t((ny + 7) / 8), uint32_t((nz + 3) / 4));

  SteamCuParams P{};
  P.nx = nx; P.ny = ny; P.nz = nz;
  P.emitter_kind = fp->emitter_kind; P.stream_active = fp->stream_active;
  P.is_fire = c->desc.is_fire; P.seed = c->desc.seed;
  P.use_bfecc = (c->desc.advection_mode == ANGELO_STEAM_ADVECT_BFECC) ? 1 : 0;
  P.dx = c->desc.dx; P.inv_dx = 1.0f / std::max(1e-6f, c->desc.dx); P.dt = dt;
  P.dmin_x = c->desc.domain_min[0]; P.dmin_y = c->desc.domain_min[1]; P.dmin_z = c->desc.domain_min[2];
  P.buoyancy = c->desc.buoyancy; P.vorticity = c->desc.vorticity;
  P.curl_strength = c->desc.curl_strength; P.fuel_rate = c->desc.fuel_rate;
  P.decay_d = std::exp(-std::max(0.0f, c->desc.density_decay) * dt);
  P.decay_t = std::exp(-std::max(0.0f, c->desc.cooling_rate) * dt);
  P.decay_f = std::exp(-0.15f * dt);
  P.drift_x = c->desc.ambient_drift[0]; P.drift_y = c->desc.ambient_drift[1]; P.drift_z = c->desc.ambient_drift[2];
  P.em_x = fp->emitter_pos[0]; P.em_y = fp->emitter_pos[1]; P.em_z = fp->emitter_pos[2];
  P.em_r = fp->emitter_radius_m; P.emit_dens = fp->emit_density; P.emit_temp = fp->emit_temp;
  P.st_x = fp->stream_axis_xy[0]; P.st_y = fp->stream_axis_xy[1];
  P.st_r = fp->stream_radius_m; P.st_vz = fp->stream_drag_vel_z; P.liq_z = fp->liquid_level_z;

  auto advect_s = [&](float *&field, float dec) {
    SteamCuParams Q = P; Q.decay_d = dec;
    cu_steam_fwd<<<grd, blk>>>(field, c->d_u, c->d_v, c->d_w, c->d_solid, c->d_fwd, Q);
    if (Q.use_bfecc) {
      cu_steam_bwd<<<grd, blk>>>(c->d_fwd, c->d_u, c->d_v, c->d_w, c->d_bwd, Q);
      cu_steam_bfecc<<<grd, blk>>>(field, c->d_fwd, c->d_bwd, c->d_u, c->d_v, c->d_w, c->d_solid, c->d_tmp, Q);
      std::swap(field, c->d_tmp);
    } else {
      std::swap(field, c->d_fwd);
    }
  };

  for (int32_t s = 0; s < subs; ++s) {
    P.sim_time = fp->sim_time + float(s) * dt;
    cu_steam_inject<<<grd, blk>>>(c->d_u, c->d_v, c->d_w, c->d_dens, c->d_temp, c->d_fuel, c->d_solid, P);
    if (P.vorticity > 1e-4f) {
      cu_steam_vort_curl<<<grd, blk>>>(c->d_u, c->d_v, c->d_w, c->d_wx, c->d_wy, c->d_wz, c->d_omag, P);
      cu_steam_vort_force<<<grd, blk>>>(c->d_u, c->d_v, c->d_w, c->d_wx, c->d_wy, c->d_wz, c->d_omag, c->d_solid, P);
    }
    /* Advect velocity BEFORE pressure projection so scalars advect on div-free velocity! */
    cu_steam_advect_vel<<<grd, blk>>>(c->d_u, c->d_v, c->d_w, c->d_u2, c->d_v2, c->d_w2, c->d_solid, P);
    std::swap(c->d_u, c->d_u2); std::swap(c->d_v, c->d_v2); std::swap(c->d_w, c->d_w2);

    cu_steam_div<<<grd, blk>>>(c->d_u, c->d_v, c->d_w, c->d_solid, c->d_div, c->d_p0, P);
    for (int32_t it = 0; it < piters; ++it) {
      cu_steam_jacobi<<<grd, blk>>>(c->d_div, c->d_p0, c->d_p1, c->d_solid, P);
      std::swap(c->d_p0, c->d_p1);
    }
    cu_steam_grad_sub<<<grd, blk>>>(c->d_u, c->d_v, c->d_w, c->d_p0, c->d_solid, P);
    advect_s(c->d_dens, P.decay_d);
    advect_s(c->d_temp, P.decay_t);
    if (P.is_fire) advect_s(c->d_fuel, P.decay_f);
  }
  if (out_max_div) {
    cu_steam_max_div<<<uint32_t(n_groups), 256u>>>(c->d_u, c->d_v, c->d_w, c->d_solid, c->d_part_max, P);
    cu_apic_fin_max_scalar<<<1u, 256u>>>(c->d_part_max, n_groups, c->d_max_div);
  }
  if (cudaGetLastError() != cudaSuccess || cudaDeviceSynchronize() != cudaSuccess) {
    return ANGELO_APIC_ERR_DEVICE_FAIL;
  }
  if (out_density && cudaMemcpy(out_density, c->d_dens, n3 * sizeof(float), cudaMemcpyDeviceToHost) != cudaSuccess)
    return ANGELO_APIC_ERR_DEVICE_FAIL;
  if (out_temperature && cudaMemcpy(out_temperature, c->d_temp, n3 * sizeof(float), cudaMemcpyDeviceToHost) != cudaSuccess)
    return ANGELO_APIC_ERR_DEVICE_FAIL;
  if (out_max_div) {
    float md = 0.0f;
    if (cudaMemcpy(&md, c->d_max_div, sizeof(float), cudaMemcpyDeviceToHost) != cudaSuccess)
      return ANGELO_APIC_ERR_DEVICE_FAIL;
    *out_max_div = std::isfinite(md) ? md : 0.0f;
  }
  return ANGELO_GPUSIM_BACKEND_CUDA;
}

static const AngeloApicBackendVTable kCudaApicVTable = {
    ANGELO_APIC_VTABLE_ABI_VERSION,
    static_cast<uint32_t>(sizeof(AngeloApicBackendVTable)),
    ANGELO_GPUSIM_BACKEND_CUDA,
    cu_apic_create,
    cu_apic_destroy,
    cu_apic_upload_solid,
    cu_apic_upload_particles,
    cu_apic_step_substeps,
    cu_apic_read_particles,
    cu_apic_read_surface_grid,
    cu_steam_create,
    cu_steam_destroy,
    cu_steam_upload_solid,
    cu_steam_step_frame,
};

}  // namespace angelo_apic_cu

extern "C" {

const AngeloApicBackendVTable *angelo_gpu_sim_cuda_apic_vtable(void)
{
  return angelo_apic_cu::has_cuda_device() ? &angelo_apic_cu::kCudaApicVTable : nullptr;
}

}  // extern "C"

#endif /* ANGELO_GPUSIM_HAS_CUDA */
