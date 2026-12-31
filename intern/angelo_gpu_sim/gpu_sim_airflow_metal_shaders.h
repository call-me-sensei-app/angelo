/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later
 *
 * Embedded Apple Metal MSL compute shaders for Angelo v4.1.0 Coupled Airflow Solver.
 * Implements exact staggered-MAC RK2/BFECC advection, per-substep nozzle forcing,
 * implicit Jacobi viscous diffusion (zero uniform-jet decay), Fedkiw vorticity
 * confinement, and physical-Pa RBGS/SOR pressure projection with directional
 * zero-leak thin-sheet openness & surface-velocity boundary conditions.
 */

#pragma once

static const char *kAngeloAirflowMetalSource = R"MSL(
#include <metal_stdlib>
using namespace metal;

struct AirGpuParams {
  int nx, ny, nz;
  int use_bfecc;
  int color;
  int axis;
  float dt;
  float dx;
  float inv_dx;
  float inv_2dx;
  float rho;
  float vorticity;
  float visc_alpha;
  float omega;
  float amb_x, amb_y, amb_z;
  int project_only;
};

inline float air_clamp_finite(float v, float lo, float hi) {
  return isfinite(v) ? clamp(v, lo, hi) : lo;
}

inline float air_sample(device const float *f, int nx, int ny, int nz, float gx, float gy, float gz) {
  gx = air_clamp_finite(gx, 0.0f, float(nx - 1) - 1e-4f);
  gy = air_clamp_finite(gy, 0.0f, float(ny - 1) - 1e-4f);
  gz = air_clamp_finite(gz, 0.0f, float(nz - 1) - 1e-4f);
  int i0 = int(gx), j0 = int(gy), k0 = int(gz);
  int i1 = min(i0 + 1, nx - 1);
  int j1 = min(j0 + 1, ny - 1);
  int k1 = min(k0 + 1, nz - 1);
  float tx = gx - float(i0), ty = gy - float(j0), tz = gz - float(k0);
  int sy = nx, sz = nx * ny;
  float c000 = f[k0 * sz + j0 * sy + i0];
  float c100 = f[k0 * sz + j0 * sy + i1];
  float c010 = f[k0 * sz + j1 * sy + i0];
  float c110 = f[k0 * sz + j1 * sy + i1];
  float c001 = f[k1 * sz + j0 * sy + i0];
  float c101 = f[k1 * sz + j0 * sy + i1];
  float c011 = f[k1 * sz + j1 * sy + i0];
  float c111 = f[k1 * sz + j1 * sy + i1];
  float c00 = mix(c000, c100, tx);
  float c10 = mix(c010, c110, tx);
  float c01 = mix(c001, c101, tx);
  float c11 = mix(c011, c111, tx);
  return mix(mix(c00, c10, ty), mix(c01, c11, ty), tz);
}

inline void air_minmax(device const float *f, int nx, int ny, int nz, float gx, float gy, float gz,
                       thread float &lo, thread float &hi) {
  gx = air_clamp_finite(gx, 0.0f, float(nx - 1) - 1e-4f);
  gy = air_clamp_finite(gy, 0.0f, float(ny - 1) - 1e-4f);
  gz = air_clamp_finite(gz, 0.0f, float(nz - 1) - 1e-4f);
  int i0 = int(gx), j0 = int(gy), k0 = int(gz);
  int i1 = min(i0 + 1, nx - 1);
  int j1 = min(j0 + 1, ny - 1);
  int k1 = min(k0 + 1, nz - 1);
  int sy = nx, sz = nx * ny;
  float v0 = f[k0 * sz + j0 * sy + i0];
  float v1 = f[k0 * sz + j0 * sy + i1];
  float v2 = f[k0 * sz + j1 * sy + i0];
  float v3 = f[k0 * sz + j1 * sy + i1];
  float v4 = f[k1 * sz + j0 * sy + i0];
  float v5 = f[k1 * sz + j0 * sy + i1];
  float v6 = f[k1 * sz + j1 * sy + i0];
  float v7 = f[k1 * sz + j1 * sy + i1];
  lo = min(min(min(v0, v1), min(v2, v3)), min(min(v4, v5), min(v6, v7)));
  hi = max(max(max(v0, v1), max(v2, v3)), max(max(v4, v5), max(v6, v7)));
}

/* Sample staggered MAC velocity at domain grid coordinate (fx, fy, fz) in cell units. */
inline float3 sample_mac_vel(device const float *u, device const float *v, device const float *w,
                             int nx, int ny, int nz, float3 fpos) {
  return float3(
      air_sample(u, nx, ny, nz, fpos.x, fpos.y - 0.5f, fpos.z - 0.5f),
      air_sample(v, nx, ny, nz, fpos.x - 0.5f, fpos.y, fpos.z - 0.5f),
      air_sample(w, nx, ny, nz, fpos.x - 0.5f, fpos.y - 0.5f, fpos.z));
}

inline float3 axis_offset(int axis) {
  return float3(axis == 0 ? 0.0f : 0.5f, axis == 1 ? 0.0f : 0.5f, axis == 2 ? 0.0f : 0.5f);
}

inline bool face_is_solid(device const uchar *solid, int nx, int ny, int nz, int i, int j, int k, int axis) {
  int sy = nx, sz = nx * ny;
  int idx = k * sz + j * sy + i;
  if (solid[idx]) return true;
  if (axis == 0 && i > 0 && solid[idx - 1]) return true;
  if (axis == 1 && j > 0 && solid[idx - sy]) return true;
  if (axis == 2 && k > 0 && solid[idx - sz]) return true;
  return false;
}

kernel void k_air_advect_rk2(
    device const float *src [[buffer(0)]],
    device const float *u [[buffer(1)]],
    device const float *v [[buffer(2)]],
    device const float *w [[buffer(3)]],
    device const uchar *solid [[buffer(4)]],
    device float *fwd [[buffer(5)]],
    constant AirGpuParams &P [[buffer(6)]],
    constant float &amb_val [[buffer(7)]],
    uint3 gid [[thread_position_in_grid]])
{
  int i = int(gid.x), j = int(gid.y), k = int(gid.z);
  if (i >= P.nx || j >= P.ny || k >= P.nz) return;
  int idx = (k * P.ny + j) * P.nx + i;
  if (face_is_solid(solid, P.nx, P.ny, P.nz, i, j, k, P.axis)) { fwd[idx] = src[idx]; return; }
  float3 off = axis_offset(P.axis);
  float3 fpos = float3(float(i), float(j), float(k)) + off;
  float3 v0 = sample_mac_vel(u, v, w, P.nx, P.ny, P.nz, fpos);
  float3 mid = fpos - 0.5f * P.dt * P.inv_dx * v0;
  float3 vm = sample_mac_vel(u, v, w, P.nx, P.ny, P.nz, mid);
  float3 bp = fpos - P.dt * P.inv_dx * vm - off;
  if (bp.x < 0.0f || bp.y < 0.0f || bp.z < 0.0f ||
      bp.x > float(P.nx - 1) || bp.y > float(P.ny - 1) || bp.z > float(P.nz - 1)) {
    fwd[idx] = amb_val;
  } else {
    fwd[idx] = air_sample(src, P.nx, P.ny, P.nz, bp.x, bp.y, bp.z);
  }
}

kernel void k_air_advect_bwd(
    device const float *fwd [[buffer(0)]],
    device const float *u [[buffer(1)]],
    device const float *v [[buffer(2)]],
    device const float *w [[buffer(3)]],
    device const uchar *solid [[buffer(4)]],
    device float *bwd [[buffer(5)]],
    constant AirGpuParams &P [[buffer(6)]],
    uint3 gid [[thread_position_in_grid]])
{
  int i = int(gid.x), j = int(gid.y), k = int(gid.z);
  if (i >= P.nx || j >= P.ny || k >= P.nz) return;
  int idx = (k * P.ny + j) * P.nx + i;
  if (face_is_solid(solid, P.nx, P.ny, P.nz, i, j, k, P.axis)) { bwd[idx] = fwd[idx]; return; }
  float3 off = axis_offset(P.axis);
  float3 fpos = float3(float(i), float(j), float(k)) + off;
  float3 v0 = sample_mac_vel(u, v, w, P.nx, P.ny, P.nz, fpos);
  float3 mid = fpos + 0.5f * P.dt * P.inv_dx * v0;
  float3 vm = sample_mac_vel(u, v, w, P.nx, P.ny, P.nz, mid);
  float3 fp = fpos + P.dt * P.inv_dx * vm - off;
  bwd[idx] = air_sample(fwd, P.nx, P.ny, P.nz, fp.x, fp.y, fp.z);
}

kernel void k_air_bfecc_clamp(
    device const float *src [[buffer(0)]],
    device const float *fwd [[buffer(1)]],
    device const float *bwd [[buffer(2)]],
    device const float *u [[buffer(3)]],
    device const float *v [[buffer(4)]],
    device const float *w [[buffer(5)]],
    device const uchar *solid [[buffer(6)]],
    device float *dst [[buffer(7)]],
    constant AirGpuParams &P [[buffer(8)]],
    uint3 gid [[thread_position_in_grid]])
{
  int i = int(gid.x), j = int(gid.y), k = int(gid.z);
  if (i >= P.nx || j >= P.ny || k >= P.nz) return;
  int idx = (k * P.ny + j) * P.nx + i;
  if (face_is_solid(solid, P.nx, P.ny, P.nz, i, j, k, P.axis)) { dst[idx] = src[idx]; return; }
  float3 off = axis_offset(P.axis);
  float3 fpos = float3(float(i), float(j), float(k)) + off;
  float3 v0 = sample_mac_vel(u, v, w, P.nx, P.ny, P.nz, fpos);
  float3 mid = fpos - 0.5f * P.dt * P.inv_dx * v0;
  float3 vm = sample_mac_vel(u, v, w, P.nx, P.ny, P.nz, mid);
  float3 bp = fpos - P.dt * P.inv_dx * vm - off;
  if (bp.x < 0.0f || bp.y < 0.0f || bp.z < 0.0f ||
      bp.x > float(P.nx - 1) || bp.y > float(P.ny - 1) || bp.z > float(P.nz - 1)) {
    dst[idx] = fwd[idx];
    return;
  }
  float lo = 0.0f, hi = 0.0f;
  air_minmax(src, P.nx, P.ny, P.nz, bp.x, bp.y, bp.z, lo, hi);
  float corr = fwd[idx] + 0.5f * (src[idx] - bwd[idx]);
  dst[idx] = air_clamp_finite(corr, lo, hi);
}

/* Implicit Jacobi viscous diffusion sweep: (I - alpha * Laplacian) dst = rhs.
 * Uniform velocity fields are exact fixed points (zero spurious jet damping). */
kernel void k_air_visc_jacobi(
    device const float *rhs [[buffer(0)]],
    device const float *cur [[buffer(1)]],
    device const uchar *solid [[buffer(2)]],
    device float *dst [[buffer(3)]],
    constant AirGpuParams &P [[buffer(4)]],
    uint3 gid [[thread_position_in_grid]])
{
  int i = int(gid.x), j = int(gid.y), k = int(gid.z);
  if (i >= P.nx || j >= P.ny || k >= P.nz) return;
  int sy = P.nx, sz = P.nx * P.ny;
  int idx = k * sz + j * sy + i;
  if (i <= 0 || j <= 0 || k <= 0 || i >= P.nx - 1 || j >= P.ny - 1 || k >= P.nz - 1 ||
      face_is_solid(solid, P.nx, P.ny, P.nz, i, j, k, P.axis)) {
    dst[idx] = cur[idx];
    return;
  }
  float sum_n = 0.0f;
  float cnt = 0.0f;
  if (!face_is_solid(solid, P.nx, P.ny, P.nz, i + 1, j, k, P.axis)) { sum_n += cur[idx + 1]; cnt += 1.0f; }
  if (!face_is_solid(solid, P.nx, P.ny, P.nz, i - 1, j, k, P.axis)) { sum_n += cur[idx - 1]; cnt += 1.0f; }
  if (!face_is_solid(solid, P.nx, P.ny, P.nz, i, j + 1, k, P.axis)) { sum_n += cur[idx + sy]; cnt += 1.0f; }
  if (!face_is_solid(solid, P.nx, P.ny, P.nz, i, j - 1, k, P.axis)) { sum_n += cur[idx - sy]; cnt += 1.0f; }
  if (!face_is_solid(solid, P.nx, P.ny, P.nz, i, j, k + 1, P.axis)) { sum_n += cur[idx + sz]; cnt += 1.0f; }
  if (!face_is_solid(solid, P.nx, P.ny, P.nz, i, j, k - 1, P.axis)) { sum_n += cur[idx - sz]; cnt += 1.0f; }
  dst[idx] = (rhs[idx] + P.visc_alpha * sum_n) / (1.0f + P.visc_alpha * cnt);
}

/* Apply per-substep nozzle forcing, domain rim relaxation, solid faces, and directional sheet faces. */
kernel void k_air_boundary_nozzle(
    device float *u [[buffer(0)]],
    device float *v [[buffer(1)]],
    device float *w [[buffer(2)]],
    device const uchar *solid [[buffer(3)]],
    device const float *su [[buffer(4)]],
    device const float *sv [[buffer(5)]],
    device const float *sw [[buffer(6)]],
    device const float *fox [[buffer(7)]],
    device const float *foy [[buffer(8)]],
    device const float *foz [[buffer(9)]],
    device const float *fvx [[buffer(10)]],
    device const float *fvy [[buffer(11)]],
    device const float *fvz [[buffer(12)]],
    device const float *noz_w [[buffer(13)]],
    device const float *noz_u [[buffer(14)]],
    device const float *noz_v [[buffer(15)]],
    device const float *noz_wz [[buffer(16)]],
    constant AirGpuParams &P [[buffer(17)]],
    uint3 gid [[thread_position_in_grid]])
{
  int i = int(gid.x), j = int(gid.y), k = int(gid.z);
  if (i >= P.nx || j >= P.ny || k >= P.nz) return;
  int sy = P.nx, sz = P.nx * P.ny;
  int idx = k * sz + j * sy + i;
  if (solid[idx]) {
    u[idx] = su[idx]; v[idx] = sv[idx]; w[idx] = sw[idx];
    return;
  }
  if (P.project_only == 0) {
    if (i == 0 || j == 0 || k == 0 || i == P.nx - 1 || j == P.ny - 1 || k == P.nz - 1) {
      u[idx] = P.amb_x + (u[idx] - P.amb_x) * 0.85f;
      v[idx] = P.amb_y + (v[idx] - P.amb_y) * 0.85f;
      w[idx] = P.amb_z + (w[idx] - P.amb_z) * 0.85f;
    }
    float nw = noz_w[idx];
    if (nw > 1e-6f) {
      float alpha = air_clamp_finite(nw, 0.0f, 1.0f);
      u[idx] += alpha * (noz_u[idx] - u[idx]);
      v[idx] += alpha * (noz_v[idx] - v[idx]);
      w[idx] += alpha * (noz_wz[idx] - w[idx]);
    }
  }
  if (i > 0 && solid[idx - 1]) {
    u[idx] = su[idx - 1];
  } else {
    float ox = air_clamp_finite(fox[idx], 0.0f, 1.0f);
    if (ox < 0.9999f) u[idx] = ox * u[idx] + (1.0f - ox) * fvx[idx];
  }
  if (j > 0 && solid[idx - sy]) {
    v[idx] = sv[idx - sy];
  } else {
    float oy = air_clamp_finite(foy[idx], 0.0f, 1.0f);
    if (oy < 0.9999f) v[idx] = oy * v[idx] + (1.0f - oy) * fvy[idx];
  }
  if (k > 0 && solid[idx - sz]) {
    w[idx] = sw[idx - sz];
  } else {
    float oz = air_clamp_finite(foz[idx], 0.0f, 1.0f);
    if (oz < 0.9999f) w[idx] = oz * w[idx] + (1.0f - oz) * fvz[idx];
  }
}

/* Vorticity curl evaluated from cell-centered reconstructed MAC velocities. */
kernel void k_air_vort_curl(
    device const float *u [[buffer(0)]],
    device const float *v [[buffer(1)]],
    device const float *w [[buffer(2)]],
    device const uchar *solid [[buffer(3)]],
    device float *wx [[buffer(4)]],
    device float *wy [[buffer(5)]],
    device float *wz [[buffer(6)]],
    device float *omag [[buffer(7)]],
    constant AirGpuParams &P [[buffer(8)]],
    uint3 gid [[thread_position_in_grid]])
{
  int i = int(gid.x), j = int(gid.y), k = int(gid.z);
  if (i >= P.nx || j >= P.ny || k >= P.nz) return;
  int sy = P.nx, sz = P.nx * P.ny;
  int idx = k * sz + j * sy + i;
  if (i <= 0 || j <= 0 || k <= 0 || i >= P.nx - 1 || j >= P.ny - 1 || k >= P.nz - 1 || solid[idx]) {
    wx[idx] = wy[idx] = wz[idx] = omag[idx] = 0.0f;
    return;
  }
  float uc_zp = 0.5f * (u[idx + sz] + u[idx + sz + 1]), uc_zm = 0.5f * (u[idx - sz] + u[idx - sz + 1]);
  float uc_yp = 0.5f * (u[idx + sy] + u[idx + sy + 1]), uc_ym = 0.5f * (u[idx - sy] + u[idx - sy + 1]);
  float vc_xp = 0.5f * (v[idx + 1] + v[idx + 1 + sy]),  vc_xm = 0.5f * (v[idx - 1] + v[idx - 1 + sy]);
  float vc_zp = 0.5f * (v[idx + sz] + v[idx + sz + sy]), vc_zm = 0.5f * (v[idx - sz] + v[idx - sz + sy]);
  float wc_yp = 0.5f * (w[idx + sy] + w[idx + sy + sz]), wc_ym = 0.5f * (w[idx - sy] + w[idx - sy + sz]);
  float wc_xp = 0.5f * (w[idx + 1] + w[idx + 1 + sz]),  wc_xm = 0.5f * (w[idx - 1] + w[idx - 1 + sz]);
  float ox = P.inv_2dx * ((wc_yp - wc_ym) - (vc_zp - vc_zm));
  float oy = P.inv_2dx * ((uc_zp - uc_zm) - (wc_xp - wc_xm));
  float oz = P.inv_2dx * ((vc_xp - vc_xm) - (uc_yp - uc_ym));
  wx[idx] = ox; wy[idx] = oy; wz[idx] = oz;
  omag[idx] = sqrt(ox * ox + oy * oy + oz * oz);
}

kernel void k_air_vort_force(
    device float *u [[buffer(0)]],
    device float *v [[buffer(1)]],
    device float *w [[buffer(2)]],
    device const uchar *solid [[buffer(3)]],
    device const float *fox [[buffer(4)]],
    device const float *foy [[buffer(5)]],
    device const float *foz [[buffer(6)]],
    device const float *wx [[buffer(7)]],
    device const float *wy [[buffer(8)]],
    device const float *wz [[buffer(9)]],
    device const float *omag [[buffer(10)]],
    constant AirGpuParams &P [[buffer(11)]],
    uint3 gid [[thread_position_in_grid]])
{
  int i = int(gid.x), j = int(gid.y), k = int(gid.z);
  if (i <= 1 || j <= 1 || k <= 1 || i >= P.nx - 2 || j >= P.ny - 2 || k >= P.nz - 2) return;
  int sy = P.nx, sz = P.nx * P.ny;
  int idx = k * sz + j * sy + i;
  if (solid[idx]) return;
  float gx = P.inv_2dx * (omag[idx + 1] - omag[idx - 1]);
  float gy = P.inv_2dx * (omag[idx + sy] - omag[idx - sy]);
  float gz = P.inv_2dx * (omag[idx + sz] - omag[idx - sz]);
  float gl = sqrt(gx * gx + gy * gy + gz * gz) + 1e-6f;
  float nx_v = gx / gl, ny_v = gy / gl, nz_v = gz / gl;
  float eps = P.vorticity * P.dx * P.dt;
  if (!solid[idx - 1] && fox[idx] > 0.05f) u[idx] += fox[idx] * clamp(eps * (ny_v * wz[idx] - nz_v * wy[idx]), -8.0f, 8.0f);
  if (!solid[idx - sy] && foy[idx] > 0.05f) v[idx] += foy[idx] * clamp(eps * (nz_v * wx[idx] - nx_v * wz[idx]), -8.0f, 8.0f);
  if (!solid[idx - sz] && foz[idx] > 0.05f) w[idx] += foz[idx] * clamp(eps * (nx_v * wy[idx] - ny_v * wx[idx]), -8.0f, 8.0f);
}

kernel void k_air_div(
    device const float *u [[buffer(0)]],
    device const float *v [[buffer(1)]],
    device const float *w [[buffer(2)]],
    device const uchar *solid [[buffer(3)]],
    device float *div [[buffer(4)]],
    device float *p [[buffer(5)]],
    constant AirGpuParams &P [[buffer(6)]],
    uint3 gid [[thread_position_in_grid]])
{
  int i = int(gid.x), j = int(gid.y), k = int(gid.z);
  if (i >= P.nx || j >= P.ny || k >= P.nz) return;
  int sy = P.nx, sz = P.nx * P.ny;
  int idx = k * sz + j * sy + i;
  if (i <= 0 || j <= 0 || k <= 0 || i >= P.nx - 1 || j >= P.ny - 1 || k >= P.nz - 1 || solid[idx]) {
    div[idx] = 0.0f;
    p[idx] = 0.0f;
    return;
  }
  div[idx] = P.inv_dx * ((u[idx + 1] - u[idx]) +
                         (v[idx + sy] - v[idx]) +
                         (w[idx + sz] - w[idx]));
}

/* Physical-Pa RBGS/SOR solve using directional MAC face openness (0 = impermeable wall/sheet). */
kernel void k_air_rbgs(
    device const float *div [[buffer(0)]],
    device const uchar *solid [[buffer(1)]],
    device const float *fox [[buffer(2)]],
    device const float *foy [[buffer(3)]],
    device const float *foz [[buffer(4)]],
    device float *p [[buffer(5)]],
    constant AirGpuParams &P [[buffer(6)]],
    uint3 gid [[thread_position_in_grid]])
{
  int i = int(gid.x), j = int(gid.y), k = int(gid.z);
  if (i <= 0 || j <= 0 || k <= 0 || i >= P.nx - 1 || j >= P.ny - 1 || k >= P.nz - 1) return;
  if (((i + j + k) & 1) != P.color) return;
  int sy = P.nx, sz = P.nx * P.ny;
  int idx = k * sz + j * sy + i;
  if (solid[idx]) { p[idx] = 0.0f; return; }
  float wxp = solid[idx + 1] ? 0.0f : clamp(fox[idx + 1], 0.0f, 1.0f);
  float wxm = solid[idx - 1] ? 0.0f : clamp(fox[idx], 0.0f, 1.0f);
  float wyp = solid[idx + sy] ? 0.0f : clamp(foy[idx + sy], 0.0f, 1.0f);
  float wym = solid[idx - sy] ? 0.0f : clamp(foy[idx], 0.0f, 1.0f);
  float wzp = solid[idx + sz] ? 0.0f : clamp(foz[idx + sz], 0.0f, 1.0f);
  float wzm = solid[idx - sz] ? 0.0f : clamp(foz[idx], 0.0f, 1.0f);
  float wsum = wxp + wxm + wyp + wym + wzp + wzm;
  if (wsum < 1e-6f) { p[idx] = 0.0f; return; }
  float rhs_scale = (P.rho * P.dx * P.dx) / max(1e-6f, P.dt);
  float psum = wxp * p[idx + 1] + wxm * p[idx - 1] +
               wyp * p[idx + sy] + wym * p[idx - sy] +
               wzp * p[idx + sz] + wzm * p[idx - sz];
  float p_gs = (psum - div[idx] * rhs_scale) / wsum;
  p[idx] = p[idx] + P.omega * (p_gs - p[idx]);
}

kernel void k_air_grad_sub(
    device float *u [[buffer(0)]],
    device float *v [[buffer(1)]],
    device float *w [[buffer(2)]],
    device const float *p [[buffer(3)]],
    device const uchar *solid [[buffer(4)]],
    device const float *su [[buffer(5)]],
    device const float *sv [[buffer(6)]],
    device const float *sw [[buffer(7)]],
    device const float *fox [[buffer(8)]],
    device const float *foy [[buffer(9)]],
    device const float *foz [[buffer(10)]],
    device const float *fvx [[buffer(11)]],
    device const float *fvy [[buffer(12)]],
    device const float *fvz [[buffer(13)]],
    constant AirGpuParams &P [[buffer(14)]],
    uint3 gid [[thread_position_in_grid]])
{
  int i = int(gid.x), j = int(gid.y), k = int(gid.z);
  if (i <= 0 || j <= 0 || k <= 0 || i >= P.nx || j >= P.ny || k >= P.nz) return;
  int sy = P.nx, sz = P.nx * P.ny;
  int idx = k * sz + j * sy + i;
  if (solid[idx]) { u[idx] = su[idx]; v[idx] = sv[idx]; w[idx] = sw[idx]; return; }
  float grad_scale = P.dt / max(1e-6f, P.rho * P.dx);
  if (j < P.ny - 1 && k < P.nz - 1) {
    if (!solid[idx - 1]) {
      float wx = clamp(fox[idx], 0.0f, 1.0f);
      if (wx <= 1e-6f) u[idx] = fvx[idx];
      else u[idx] -= wx * grad_scale * (p[idx] - p[idx - 1]);
    } else {
      u[idx] = su[idx - 1];
    }
  }
  if (i < P.nx - 1 && k < P.nz - 1) {
    if (!solid[idx - sy]) {
      float wy = clamp(foy[idx], 0.0f, 1.0f);
      if (wy <= 1e-6f) v[idx] = fvy[idx];
      else v[idx] -= wy * grad_scale * (p[idx] - p[idx - sy]);
    } else {
      v[idx] = sv[idx - sy];
    }
  }
  if (i < P.nx - 1 && j < P.ny - 1) {
    if (!solid[idx - sz]) {
      float wz = clamp(foz[idx], 0.0f, 1.0f);
      if (wz <= 1e-6f) w[idx] = fvz[idx];
      else w[idx] -= wz * grad_scale * (p[idx] - p[idx - sz]);
    } else {
      w[idx] = sw[idx - sz];
    }
  }
}
)MSL";
