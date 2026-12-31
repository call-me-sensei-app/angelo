/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later
 *
 * NVIDIA CUDA (and zero-drift AMD HIP via gpu_sim_hip.hip shims) GPU backend
 * for Angelo v4.1.0 Coupled Airflow Solver.
 * Mirrors CPU & Metal kernels identically: MAC-staggered RK2/BFECC advection,
 * implicit Jacobi viscous diffusion, per-substep nozzle forcing, Fedkiw vorticity,
 * and physical-Pa RBGS/SOR projection with directional zero-leak sheet faces.
 */

#ifdef ANGELO_GPUSIM_HAS_CUDA

#ifndef ANGELO_GPUSIM_HIP_BUILD
#  include <cuda_runtime.h>
#endif

#include "gpu_sim_airflow_internal.h"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <new>

namespace {

struct AirCuParams {
  int32_t nx, ny, nz;
  int32_t use_bfecc;
  int32_t color;
  int32_t axis;
  float dt;
  float dx;
  float inv_dx;
  float inv_2dx;
  float rho;
  float vorticity;
  float visc_alpha;
  float omega;
  float amb_x, amb_y, amb_z;
  int32_t project_only;
};

__device__ __forceinline__ float cu_air_clamp(float v, float lo, float hi)
{
  if (!isfinite(v)) return lo;
  return v < lo ? lo : (v > hi ? hi : v);
}

__device__ __forceinline__ float cu_air_sample(const float *f, int nx, int ny, int nz,
                                               float gx, float gy, float gz)
{
  gx = cu_air_clamp(gx, 0.0f, float(nx - 1) - 1e-4f);
  gy = cu_air_clamp(gy, 0.0f, float(ny - 1) - 1e-4f);
  gz = cu_air_clamp(gz, 0.0f, float(nz - 1) - 1e-4f);
  int i0 = int(gx), j0 = int(gy), k0 = int(gz);
  int i1 = (i0 + 1 < nx) ? (i0 + 1) : (nx - 1);
  int j1 = (j0 + 1 < ny) ? (j0 + 1) : (ny - 1);
  int k1 = (k0 + 1 < nz) ? (k0 + 1) : (nz - 1);
  float tx = gx - float(i0), ty = gy - float(j0), tz = gz - float(k0);
  int sy = nx, sz = nx * ny;
  float c000 = f[k0 * sz + j0 * sy + i0], c100 = f[k0 * sz + j0 * sy + i1];
  float c010 = f[k0 * sz + j1 * sy + i0], c110 = f[k0 * sz + j1 * sy + i1];
  float c001 = f[k1 * sz + j0 * sy + i0], c101 = f[k1 * sz + j0 * sy + i1];
  float c011 = f[k1 * sz + j1 * sy + i0], c111 = f[k1 * sz + j1 * sy + i1];
  float c00 = c000 + (c100 - c000) * tx;
  float c10 = c010 + (c110 - c010) * tx;
  float c01 = c001 + (c101 - c001) * tx;
  float c11 = c011 + (c111 - c011) * tx;
  float c0 = c00 + (c10 - c00) * ty;
  float c1 = c01 + (c11 - c01) * ty;
  return c0 + (c1 - c0) * tz;
}

__device__ __forceinline__ void cu_air_minmax(const float *f, int nx, int ny, int nz,
                                              float gx, float gy, float gz, float &lo, float &hi)
{
  gx = cu_air_clamp(gx, 0.0f, float(nx - 1) - 1e-4f);
  gy = cu_air_clamp(gy, 0.0f, float(ny - 1) - 1e-4f);
  gz = cu_air_clamp(gz, 0.0f, float(nz - 1) - 1e-4f);
  int i0 = int(gx), j0 = int(gy), k0 = int(gz);
  int i1 = (i0 + 1 < nx) ? (i0 + 1) : (nx - 1);
  int j1 = (j0 + 1 < ny) ? (j0 + 1) : (ny - 1);
  int k1 = (k0 + 1 < nz) ? (k0 + 1) : (nz - 1);
  int sy = nx, sz = nx * ny;
  float v0 = f[k0 * sz + j0 * sy + i0], v1 = f[k0 * sz + j0 * sy + i1];
  float v2 = f[k0 * sz + j1 * sy + i0], v3 = f[k0 * sz + j1 * sy + i1];
  float v4 = f[k1 * sz + j0 * sy + i0], v5 = f[k1 * sz + j0 * sy + i1];
  float v6 = f[k1 * sz + j1 * sy + i0], v7 = f[k1 * sz + j1 * sy + i1];
  lo = fminf(fminf(fminf(v0, v1), fminf(v2, v3)), fminf(fminf(v4, v5), fminf(v6, v7)));
  hi = fmaxf(fmaxf(fmaxf(v0, v1), fmaxf(v2, v3)), fmaxf(fmaxf(v4, v5), fmaxf(v6, v7)));
}

__device__ __forceinline__ void cu_sample_mac_vel(const float *u, const float *v, const float *w,
                                                  int nx, int ny, int nz,
                                                  float fx, float fy, float fz,
                                                  float &ou, float &ov, float &ow)
{
  ou = cu_air_sample(u, nx, ny, nz, fx, fy - 0.5f, fz - 0.5f);
  ov = cu_air_sample(v, nx, ny, nz, fx - 0.5f, fy, fz - 0.5f);
  ow = cu_air_sample(w, nx, ny, nz, fx - 0.5f, fy - 0.5f, fz);
}

__device__ __forceinline__ bool cu_face_solid(const uint8_t *solid, int nx, int ny, int nz,
                                              int i, int j, int k, int axis)
{
  int sy = nx, sz = nx * ny;
  int idx = k * sz + j * sy + i;
  if (solid[idx]) return true;
  if (axis == 0 && i > 0 && solid[idx - 1]) return true;
  if (axis == 1 && j > 0 && solid[idx - sy]) return true;
  if (axis == 2 && k > 0 && solid[idx - sz]) return true;
  return false;
}

__global__ void cu_air_advect_rk2(const float *src, const float *u, const float *v, const float *w,
                                  const uint8_t *solid, float *fwd, AirCuParams P, float amb_val)
{
  int i = blockIdx.x * blockDim.x + threadIdx.x;
  int j = blockIdx.y * blockDim.y + threadIdx.y;
  int k = blockIdx.z * blockDim.z + threadIdx.z;
  if (i >= P.nx || j >= P.ny || k >= P.nz) return;
  int idx = (k * P.ny + j) * P.nx + i;
  if (cu_face_solid(solid, P.nx, P.ny, P.nz, i, j, k, P.axis)) { fwd[idx] = src[idx]; return; }
  float ox = (P.axis == 0) ? 0.0f : 0.5f;
  float oy = (P.axis == 1) ? 0.0f : 0.5f;
  float oz = (P.axis == 2) ? 0.0f : 0.5f;
  float fx = float(i) + ox, fy = float(j) + oy, fz = float(k) + oz;
  float u0, v0, w0, um, vm, wm;
  cu_sample_mac_vel(u, v, w, P.nx, P.ny, P.nz, fx, fy, fz, u0, v0, w0);
  cu_sample_mac_vel(u, v, w, P.nx, P.ny, P.nz,
                    fx - 0.5f * P.dt * P.inv_dx * u0,
                    fy - 0.5f * P.dt * P.inv_dx * v0,
                    fz - 0.5f * P.dt * P.inv_dx * w0, um, vm, wm);
  float bx = fx - P.dt * P.inv_dx * um - ox;
  float by = fy - P.dt * P.inv_dx * vm - oy;
  float bz = fz - P.dt * P.inv_dx * wm - oz;
  if (bx < 0.0f || by < 0.0f || bz < 0.0f ||
      bx > float(P.nx - 1) || by > float(P.ny - 1) || bz > float(P.nz - 1))
  {
    fwd[idx] = amb_val;
  }
  else {
    fwd[idx] = cu_air_sample(src, P.nx, P.ny, P.nz, bx, by, bz);
  }
}

__global__ void cu_air_advect_bwd(const float *fwd, const float *u, const float *v, const float *w,
                                  const uint8_t *solid, float *bwd, AirCuParams P)
{
  int i = blockIdx.x * blockDim.x + threadIdx.x;
  int j = blockIdx.y * blockDim.y + threadIdx.y;
  int k = blockIdx.z * blockDim.z + threadIdx.z;
  if (i >= P.nx || j >= P.ny || k >= P.nz) return;
  int idx = (k * P.ny + j) * P.nx + i;
  if (cu_face_solid(solid, P.nx, P.ny, P.nz, i, j, k, P.axis)) { bwd[idx] = fwd[idx]; return; }
  float ox = (P.axis == 0) ? 0.0f : 0.5f;
  float oy = (P.axis == 1) ? 0.0f : 0.5f;
  float oz = (P.axis == 2) ? 0.0f : 0.5f;
  float fx = float(i) + ox, fy = float(j) + oy, fz = float(k) + oz;
  float u0, v0, w0, um, vm, wm;
  cu_sample_mac_vel(u, v, w, P.nx, P.ny, P.nz, fx, fy, fz, u0, v0, w0);
  cu_sample_mac_vel(u, v, w, P.nx, P.ny, P.nz,
                    fx + 0.5f * P.dt * P.inv_dx * u0,
                    fy + 0.5f * P.dt * P.inv_dx * v0,
                    fz + 0.5f * P.dt * P.inv_dx * w0, um, vm, wm);
  bwd[idx] = cu_air_sample(fwd, P.nx, P.ny, P.nz,
                           fx + P.dt * P.inv_dx * um - ox,
                           fy + P.dt * P.inv_dx * vm - oy,
                           fz + P.dt * P.inv_dx * wm - oz);
}

__global__ void cu_air_bfecc_clamp(const float *src, const float *fwd, const float *bwd,
                                   const float *u, const float *v, const float *w,
                                   const uint8_t *solid, float *dst, AirCuParams P)
{
  int i = blockIdx.x * blockDim.x + threadIdx.x;
  int j = blockIdx.y * blockDim.y + threadIdx.y;
  int k = blockIdx.z * blockDim.z + threadIdx.z;
  if (i >= P.nx || j >= P.ny || k >= P.nz) return;
  int idx = (k * P.ny + j) * P.nx + i;
  if (cu_face_solid(solid, P.nx, P.ny, P.nz, i, j, k, P.axis)) { dst[idx] = src[idx]; return; }
  float ox = (P.axis == 0) ? 0.0f : 0.5f;
  float oy = (P.axis == 1) ? 0.0f : 0.5f;
  float oz = (P.axis == 2) ? 0.0f : 0.5f;
  float fx = float(i) + ox, fy = float(j) + oy, fz = float(k) + oz;
  float u0, v0, w0, um, vm, wm;
  cu_sample_mac_vel(u, v, w, P.nx, P.ny, P.nz, fx, fy, fz, u0, v0, w0);
  cu_sample_mac_vel(u, v, w, P.nx, P.ny, P.nz,
                    fx - 0.5f * P.dt * P.inv_dx * u0,
                    fy - 0.5f * P.dt * P.inv_dx * v0,
                    fz - 0.5f * P.dt * P.inv_dx * w0, um, vm, wm);
  float bx = fx - P.dt * P.inv_dx * um - ox;
  float by = fy - P.dt * P.inv_dx * vm - oy;
  float bz = fz - P.dt * P.inv_dx * wm - oz;
  if (bx < 0.0f || by < 0.0f || bz < 0.0f ||
      bx > float(P.nx - 1) || by > float(P.ny - 1) || bz > float(P.nz - 1))
  {
    dst[idx] = fwd[idx];
    return;
  }
  float lo = 0.0f, hi = 0.0f;
  cu_air_minmax(src, P.nx, P.ny, P.nz, bx, by, bz, lo, hi);
  dst[idx] = cu_air_clamp(fwd[idx] + 0.5f * (src[idx] - bwd[idx]), lo, hi);
}

__global__ void cu_air_visc_jacobi(const float *rhs, const float *cur, const uint8_t *solid,
                                   float *dst, AirCuParams P)
{
  int i = blockIdx.x * blockDim.x + threadIdx.x;
  int j = blockIdx.y * blockDim.y + threadIdx.y;
  int k = blockIdx.z * blockDim.z + threadIdx.z;
  if (i >= P.nx || j >= P.ny || k >= P.nz) return;
  int sy = P.nx, sz = P.nx * P.ny;
  int idx = k * sz + j * sy + i;
  if (i <= 0 || j <= 0 || k <= 0 || i >= P.nx - 1 || j >= P.ny - 1 || k >= P.nz - 1 ||
      cu_face_solid(solid, P.nx, P.ny, P.nz, i, j, k, P.axis))
  {
    dst[idx] = cur[idx];
    return;
  }
  float sum_n = 0.0f, cnt = 0.0f;
  if (!cu_face_solid(solid, P.nx, P.ny, P.nz, i + 1, j, k, P.axis)) { sum_n += cur[idx + 1]; cnt += 1.0f; }
  if (!cu_face_solid(solid, P.nx, P.ny, P.nz, i - 1, j, k, P.axis)) { sum_n += cur[idx - 1]; cnt += 1.0f; }
  if (!cu_face_solid(solid, P.nx, P.ny, P.nz, i, j + 1, k, P.axis)) { sum_n += cur[idx + sy]; cnt += 1.0f; }
  if (!cu_face_solid(solid, P.nx, P.ny, P.nz, i, j - 1, k, P.axis)) { sum_n += cur[idx - sy]; cnt += 1.0f; }
  if (!cu_face_solid(solid, P.nx, P.ny, P.nz, i, j, k + 1, P.axis)) { sum_n += cur[idx + sz]; cnt += 1.0f; }
  if (!cu_face_solid(solid, P.nx, P.ny, P.nz, i, j, k - 1, P.axis)) { sum_n += cur[idx - sz]; cnt += 1.0f; }
  dst[idx] = (rhs[idx] + P.visc_alpha * sum_n) / (1.0f + P.visc_alpha * cnt);
}

__global__ void cu_air_boundary_nozzle(float *u, float *v, float *w, const uint8_t *solid,
                                       const float *su, const float *sv, const float *sw,
                                       const float *fox, const float *foy, const float *foz,
                                       const float *fvx, const float *fvy, const float *fvz,
                                       const float *noz_w, const float *noz_u,
                                       const float *noz_v, const float *noz_wz,
                                       AirCuParams P)
{
  int i = blockIdx.x * blockDim.x + threadIdx.x;
  int j = blockIdx.y * blockDim.y + threadIdx.y;
  int k = blockIdx.z * blockDim.z + threadIdx.z;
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
      float alpha = cu_air_clamp(nw, 0.0f, 1.0f);
      u[idx] += alpha * (noz_u[idx] - u[idx]);
      v[idx] += alpha * (noz_v[idx] - v[idx]);
      w[idx] += alpha * (noz_wz[idx] - w[idx]);
    }
  }
  if (i > 0 && solid[idx - 1]) {
    u[idx] = su[idx - 1];
  }
  else {
    float ox = cu_air_clamp(fox[idx], 0.0f, 1.0f);
    if (ox < 0.9999f) u[idx] = ox * u[idx] + (1.0f - ox) * fvx[idx];
  }
  if (j > 0 && solid[idx - sy]) {
    v[idx] = sv[idx - sy];
  }
  else {
    float oy = cu_air_clamp(foy[idx], 0.0f, 1.0f);
    if (oy < 0.9999f) v[idx] = oy * v[idx] + (1.0f - oy) * fvy[idx];
  }
  if (k > 0 && solid[idx - sz]) {
    w[idx] = sw[idx - sz];
  }
  else {
    float oz = cu_air_clamp(foz[idx], 0.0f, 1.0f);
    if (oz < 0.9999f) w[idx] = oz * w[idx] + (1.0f - oz) * fvz[idx];
  }
}

__global__ void cu_air_vort_curl(const float *u, const float *v, const float *w,
                                 const uint8_t *solid, float *wx, float *wy, float *wz,
                                 float *omag, AirCuParams P)
{
  int i = blockIdx.x * blockDim.x + threadIdx.x;
  int j = blockIdx.y * blockDim.y + threadIdx.y;
  int k = blockIdx.z * blockDim.z + threadIdx.z;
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
  omag[idx] = sqrtf(ox * ox + oy * oy + oz * oz);
}

__global__ void cu_air_vort_force(float *u, float *v, float *w, const uint8_t *solid,
                                  const float *fox, const float *foy, const float *foz,
                                  const float *wx, const float *wy, const float *wz,
                                  const float *omag, AirCuParams P)
{
  int i = blockIdx.x * blockDim.x + threadIdx.x;
  int j = blockIdx.y * blockDim.y + threadIdx.y;
  int k = blockIdx.z * blockDim.z + threadIdx.z;
  if (i <= 1 || j <= 1 || k <= 1 || i >= P.nx - 2 || j >= P.ny - 2 || k >= P.nz - 2) return;
  int sy = P.nx, sz = P.nx * P.ny;
  int idx = k * sz + j * sy + i;
  if (solid[idx]) return;
  float gx = P.inv_2dx * (omag[idx + 1] - omag[idx - 1]);
  float gy = P.inv_2dx * (omag[idx + sy] - omag[idx - sy]);
  float gz = P.inv_2dx * (omag[idx + sz] - omag[idx - sz]);
  float gl = sqrtf(gx * gx + gy * gy + gz * gz) + 1e-6f;
  float nx_v = gx / gl, ny_v = gy / gl, nz_v = gz / gl;
  float eps = P.vorticity * P.dx * P.dt;
  if (!solid[idx - 1] && fox[idx] > 0.05f) u[idx] += fox[idx] * cu_air_clamp(eps * (ny_v * wz[idx] - nz_v * wy[idx]), -8.0f, 8.0f);
  if (!solid[idx - sy] && foy[idx] > 0.05f) v[idx] += foy[idx] * cu_air_clamp(eps * (nz_v * wx[idx] - nx_v * wz[idx]), -8.0f, 8.0f);
  if (!solid[idx - sz] && foz[idx] > 0.05f) w[idx] += foz[idx] * cu_air_clamp(eps * (nx_v * wy[idx] - ny_v * wx[idx]), -8.0f, 8.0f);
}

__global__ void cu_air_div(const float *u, const float *v, const float *w,
                           const uint8_t *solid, float *div, float *p, AirCuParams P)
{
  int i = blockIdx.x * blockDim.x + threadIdx.x;
  int j = blockIdx.y * blockDim.y + threadIdx.y;
  int k = blockIdx.z * blockDim.z + threadIdx.z;
  if (i >= P.nx || j >= P.ny || k >= P.nz) return;
  int sy = P.nx, sz = P.nx * P.ny;
  int idx = k * sz + j * sy + i;
  if (i <= 0 || j <= 0 || k <= 0 || i >= P.nx - 1 || j >= P.ny - 1 || k >= P.nz - 1 || solid[idx]) {
    div[idx] = 0.0f; p[idx] = 0.0f; return;
  }
  div[idx] = P.inv_dx * ((u[idx + 1] - u[idx]) +
                         (v[idx + sy] - v[idx]) +
                         (w[idx + sz] - w[idx]));
}

__global__ void cu_air_rbgs(const float *div, const uint8_t *solid,
                            const float *fox, const float *foy, const float *foz,
                            float *p, AirCuParams P)
{
  int i = blockIdx.x * blockDim.x + threadIdx.x;
  int j = blockIdx.y * blockDim.y + threadIdx.y;
  int k = blockIdx.z * blockDim.z + threadIdx.z;
  if (i <= 0 || j <= 0 || k <= 0 || i >= P.nx - 1 || j >= P.ny - 1 || k >= P.nz - 1) return;
  if (((i + j + k) & 1) != P.color) return;
  int sy = P.nx, sz = P.nx * P.ny;
  int idx = k * sz + j * sy + i;
  if (solid[idx]) { p[idx] = 0.0f; return; }
  float wxp = solid[idx + 1] ? 0.0f : cu_air_clamp(fox[idx + 1], 0.0f, 1.0f);
  float wxm = solid[idx - 1] ? 0.0f : cu_air_clamp(fox[idx], 0.0f, 1.0f);
  float wyp = solid[idx + sy] ? 0.0f : cu_air_clamp(foy[idx + sy], 0.0f, 1.0f);
  float wym = solid[idx - sy] ? 0.0f : cu_air_clamp(foy[idx], 0.0f, 1.0f);
  float wzp = solid[idx + sz] ? 0.0f : cu_air_clamp(foz[idx + sz], 0.0f, 1.0f);
  float wzm = solid[idx - sz] ? 0.0f : cu_air_clamp(foz[idx], 0.0f, 1.0f);
  float wsum = wxp + wxm + wyp + wym + wzp + wzm;
  if (wsum < 1e-6f) { p[idx] = 0.0f; return; }
  float rhs_scale = (P.rho * P.dx * P.dx) / fmaxf(1e-6f, P.dt);
  float psum = wxp * p[idx + 1] + wxm * p[idx - 1] +
               wyp * p[idx + sy] + wym * p[idx - sy] +
               wzp * p[idx + sz] + wzm * p[idx - sz];
  float p_gs = (psum - div[idx] * rhs_scale) / wsum;
  p[idx] = p[idx] + P.omega * (p_gs - p[idx]);
}

__global__ void cu_air_grad_sub(float *u, float *v, float *w, const float *p,
                                const uint8_t *solid, const float *su,
                                const float *sv, const float *sw,
                                const float *fox, const float *foy, const float *foz,
                                const float *fvx, const float *fvy, const float *fvz,
                                AirCuParams P)
{
  int i = blockIdx.x * blockDim.x + threadIdx.x;
  int j = blockIdx.y * blockDim.y + threadIdx.y;
  int k = blockIdx.z * blockDim.z + threadIdx.z;
  if (i <= 0 || j <= 0 || k <= 0 || i >= P.nx || j >= P.ny || k >= P.nz) return;
  int sy = P.nx, sz = P.nx * P.ny;
  int idx = k * sz + j * sy + i;
  if (solid[idx]) { u[idx] = su[idx]; v[idx] = sv[idx]; w[idx] = sw[idx]; return; }
  float grad_scale = P.dt / fmaxf(1e-6f, P.rho * P.dx);
  if (j < P.ny - 1 && k < P.nz - 1) {
    if (!solid[idx - 1]) {
      float wx = cu_air_clamp(fox[idx], 0.0f, 1.0f);
      if (wx <= 1e-6f) u[idx] = fvx[idx];
      else u[idx] -= wx * grad_scale * (p[idx] - p[idx - 1]);
    }
    else {
      u[idx] = su[idx - 1];
    }
  }
  if (i < P.nx - 1 && k < P.nz - 1) {
    if (!solid[idx - sy]) {
      float wy = cu_air_clamp(foy[idx], 0.0f, 1.0f);
      if (wy <= 1e-6f) v[idx] = fvy[idx];
      else v[idx] -= wy * grad_scale * (p[idx] - p[idx - sy]);
    }
    else {
      v[idx] = sv[idx - sy];
    }
  }
  if (i < P.nx - 1 && j < P.ny - 1) {
    if (!solid[idx - sz]) {
      float wz = cu_air_clamp(foz[idx], 0.0f, 1.0f);
      if (wz <= 1e-6f) w[idx] = fvz[idx];
      else w[idx] -= wz * grad_scale * (p[idx] - p[idx - sz]);
    }
    else {
      w[idx] = sw[idx - sz];
    }
  }
}

struct CudaAirflowContext {
  AngeloAirflowDesc desc{};
  size_t n3 = 0;
  float *d_u = nullptr, *d_v = nullptr, *d_w = nullptr;
  float *d_u2 = nullptr, *d_v2 = nullptr, *d_w2 = nullptr;
  float *d_fwd = nullptr, *d_bwd = nullptr;
  float *d_div = nullptr, *d_p = nullptr;
  float *d_wx = nullptr, *d_wy = nullptr, *d_wz = nullptr, *d_omag = nullptr;
  uint8_t *d_solid = nullptr;
  float *d_su = nullptr, *d_sv = nullptr, *d_sw = nullptr;
  float *d_fox = nullptr, *d_foy = nullptr, *d_foz = nullptr;
  float *d_fvx = nullptr, *d_fvy = nullptr, *d_fvz = nullptr;
  float *d_nw = nullptr, *d_nu = nullptr, *d_nv = nullptr, *d_nwz = nullptr;
  uint8_t *h_solid = nullptr;
  float *h_div = nullptr;
};

static void cu_air_free_ctx(CudaAirflowContext *c)
{
  if (!c) return;
  cudaFree(c->d_u); cudaFree(c->d_v); cudaFree(c->d_w);
  cudaFree(c->d_u2); cudaFree(c->d_v2); cudaFree(c->d_w2);
  cudaFree(c->d_fwd); cudaFree(c->d_bwd);
  cudaFree(c->d_div); cudaFree(c->d_p);
  cudaFree(c->d_wx); cudaFree(c->d_wy); cudaFree(c->d_wz); cudaFree(c->d_omag);
  cudaFree(c->d_solid); cudaFree(c->d_su); cudaFree(c->d_sv); cudaFree(c->d_sw);
  cudaFree(c->d_fox); cudaFree(c->d_foy); cudaFree(c->d_foz);
  cudaFree(c->d_fvx); cudaFree(c->d_fvy); cudaFree(c->d_fvz);
  cudaFree(c->d_nw); cudaFree(c->d_nu); cudaFree(c->d_nv); cudaFree(c->d_nwz);
  delete[] c->h_solid;
  delete[] c->h_div;
  delete c;
}

static bool cu_air_device_ready()
{
  int cnt = 0;
  if (cudaGetDeviceCount(&cnt) != cudaSuccess || cnt <= 0) return false;
  cudaFuncAttributes attr{};
  if (cudaFuncGetAttributes(&attr, reinterpret_cast<const void *>(cu_air_div)) != cudaSuccess) {
    return false;
  }
  return attr.maxThreadsPerBlock >= 128;
}

static AngeloAirflowGpuContext *cuda_airflow_create(const AngeloAirflowDesc *desc)
{
  if (!desc || !cu_air_device_ready()) return nullptr;
  auto *c = new (std::nothrow) CudaAirflowContext();
  if (!c) return nullptr;
  c->desc = *desc;
  c->n3 = size_t(desc->nx) * size_t(desc->ny) * size_t(desc->nz);
  const size_t fb = c->n3 * sizeof(float);
  bool ok = (cudaMalloc(&c->d_u, fb) == cudaSuccess &&
             cudaMalloc(&c->d_v, fb) == cudaSuccess &&
             cudaMalloc(&c->d_w, fb) == cudaSuccess &&
             cudaMalloc(&c->d_u2, fb) == cudaSuccess &&
             cudaMalloc(&c->d_v2, fb) == cudaSuccess &&
             cudaMalloc(&c->d_w2, fb) == cudaSuccess &&
             cudaMalloc(&c->d_fwd, fb) == cudaSuccess &&
             cudaMalloc(&c->d_bwd, fb) == cudaSuccess &&
             cudaMalloc(&c->d_div, fb) == cudaSuccess &&
             cudaMalloc(&c->d_p, fb) == cudaSuccess &&
             cudaMalloc(&c->d_wx, fb) == cudaSuccess &&
             cudaMalloc(&c->d_wy, fb) == cudaSuccess &&
             cudaMalloc(&c->d_wz, fb) == cudaSuccess &&
             cudaMalloc(&c->d_omag, fb) == cudaSuccess &&
             cudaMalloc(&c->d_solid, c->n3) == cudaSuccess &&
             cudaMalloc(&c->d_su, fb) == cudaSuccess &&
             cudaMalloc(&c->d_sv, fb) == cudaSuccess &&
             cudaMalloc(&c->d_sw, fb) == cudaSuccess &&
             cudaMalloc(&c->d_fox, fb) == cudaSuccess &&
             cudaMalloc(&c->d_foy, fb) == cudaSuccess &&
             cudaMalloc(&c->d_foz, fb) == cudaSuccess &&
             cudaMalloc(&c->d_fvx, fb) == cudaSuccess &&
             cudaMalloc(&c->d_fvy, fb) == cudaSuccess &&
             cudaMalloc(&c->d_fvz, fb) == cudaSuccess &&
             cudaMalloc(&c->d_nw, fb) == cudaSuccess &&
             cudaMalloc(&c->d_nu, fb) == cudaSuccess &&
             cudaMalloc(&c->d_nv, fb) == cudaSuccess &&
             cudaMalloc(&c->d_nwz, fb) == cudaSuccess);
  if (ok) {
    c->h_solid = new (std::nothrow) uint8_t[c->n3];
    c->h_div = new (std::nothrow) float[c->n3];
    ok = (c->h_solid != nullptr && c->h_div != nullptr);
  }
  if (!ok) {
    cu_air_free_ctx(c);
    return nullptr;
  }
  return reinterpret_cast<AngeloAirflowGpuContext *>(c);
}

static void cuda_airflow_destroy(AngeloAirflowGpuContext *gctx)
{
  cu_air_free_ctx(reinterpret_cast<CudaAirflowContext *>(gctx));
}

static int32_t cuda_airflow_upload_state(AngeloAirflowGpuContext *gctx,
                                         const float *u, const float *v, const float *w,
                                         const float *p, const uint8_t *solid,
                                         const float *su, const float *sv, const float *sw,
                                         const float *fox, const float *foy, const float *foz,
                                         const float *fvx, const float *fvy, const float *fvz,
                                         const float *noz_w, const float *noz_u,
                                         const float *noz_v, const float *noz_wz,
                                         int32_t num_cells)
{
  auto *c = reinterpret_cast<CudaAirflowContext *>(gctx);
  if (!c || size_t(num_cells) != c->n3) return -1;
  const size_t fb = c->n3 * sizeof(float);
  std::memcpy(c->h_solid, solid, c->n3);
  if (cudaMemcpy(c->d_u, u, fb, cudaMemcpyHostToDevice) != cudaSuccess ||
      cudaMemcpy(c->d_v, v, fb, cudaMemcpyHostToDevice) != cudaSuccess ||
      cudaMemcpy(c->d_w, w, fb, cudaMemcpyHostToDevice) != cudaSuccess ||
      cudaMemcpy(c->d_p, p, fb, cudaMemcpyHostToDevice) != cudaSuccess ||
      cudaMemcpy(c->d_solid, solid, c->n3, cudaMemcpyHostToDevice) != cudaSuccess ||
      cudaMemcpy(c->d_su, su, fb, cudaMemcpyHostToDevice) != cudaSuccess ||
      cudaMemcpy(c->d_sv, sv, fb, cudaMemcpyHostToDevice) != cudaSuccess ||
      cudaMemcpy(c->d_sw, sw, fb, cudaMemcpyHostToDevice) != cudaSuccess ||
      cudaMemcpy(c->d_fox, fox, fb, cudaMemcpyHostToDevice) != cudaSuccess ||
      cudaMemcpy(c->d_foy, foy, fb, cudaMemcpyHostToDevice) != cudaSuccess ||
      cudaMemcpy(c->d_foz, foz, fb, cudaMemcpyHostToDevice) != cudaSuccess ||
      cudaMemcpy(c->d_fvx, fvx, fb, cudaMemcpyHostToDevice) != cudaSuccess ||
      cudaMemcpy(c->d_fvy, fvy, fb, cudaMemcpyHostToDevice) != cudaSuccess ||
      cudaMemcpy(c->d_fvz, fvz, fb, cudaMemcpyHostToDevice) != cudaSuccess ||
      cudaMemcpy(c->d_nw, noz_w, fb, cudaMemcpyHostToDevice) != cudaSuccess ||
      cudaMemcpy(c->d_nu, noz_u, fb, cudaMemcpyHostToDevice) != cudaSuccess ||
      cudaMemcpy(c->d_nv, noz_v, fb, cudaMemcpyHostToDevice) != cudaSuccess ||
      cudaMemcpy(c->d_nwz, noz_wz, fb, cudaMemcpyHostToDevice) != cudaSuccess)
  {
    return -11;
  }
  return 0;
}

static int32_t cuda_airflow_step_fluid(AngeloAirflowGpuContext *gctx,
                                       const AngeloAirflowGpuStepArgs *args,
                                       float *out_u, float *out_v, float *out_w, float *out_p,
                                       float *out_max_div, float *out_residual)
{
  auto *c = reinterpret_cast<CudaAirflowContext *>(gctx);
  if (!c || !args || args->struct_size != uint32_t(sizeof(AngeloAirflowGpuStepArgs)) ||
      !out_u || !out_v || !out_w || !out_p)
  {
    return -10;
  }
  const int32_t nx = c->desc.nx, ny = c->desc.ny, nz = c->desc.nz;
  const float inv_dx = 1.0f / std::max(1e-5f, args->dx);
  AirCuParams P{};
  P.nx = nx; P.ny = ny; P.nz = nz;
  P.use_bfecc = args->use_bfecc ? 1 : 0;
  P.color = 0; P.axis = 0;
  P.dt = args->dt; P.dx = args->dx; P.inv_dx = inv_dx; P.inv_2dx = 0.5f * inv_dx;
  P.rho = std::max(1e-4f, args->rho);
  P.vorticity = args->vorticity;
  P.visc_alpha = std::max(0.0f, args->viscosity) * args->dt * inv_dx * inv_dx;
  P.omega = 1.65f;
  P.amb_x = args->ambient_wind[0]; P.amb_y = args->ambient_wind[1]; P.amb_z = args->ambient_wind[2];
  P.project_only = args->project_only ? 1 : 0;

  dim3 blk(8, 4, 4);
  dim3 grd((nx + blk.x - 1) / blk.x, (ny + blk.y - 1) / blk.y, (nz + blk.z - 1) / blk.z);

  auto advect_one = [&](float *src, float *dst, float amb_val, int32_t axis) {
    P.axis = axis;
    cu_air_advect_rk2<<<grd, blk>>>(src, c->d_u, c->d_v, c->d_w, c->d_solid,
                                    P.use_bfecc ? c->d_fwd : dst, P, amb_val);
    if (P.use_bfecc) {
      cu_air_advect_bwd<<<grd, blk>>>(c->d_fwd, c->d_u, c->d_v, c->d_w, c->d_solid, c->d_bwd, P);
      cu_air_bfecc_clamp<<<grd, blk>>>(src, c->d_fwd, c->d_bwd, c->d_u, c->d_v, c->d_w,
                                       c->d_solid, dst, P);
    }
  };

  auto diffuse_one = [&](float *&vel, float *&tmp, int32_t axis) {
    P.axis = axis;
    float *rhs = vel;
    float *cur = vel;
    float *dst = tmp;
    for (int it = 0; it < 6; ++it) {
      cu_air_visc_jacobi<<<grd, blk>>>(rhs, cur, c->d_solid, dst, P);
      if (it == 0) {
        cur = dst;
        dst = c->d_fwd;
      }
      else {
        std::swap(cur, dst);
      }
    }
    if (cur != vel) {
      if (cur == tmp) std::swap(vel, tmp);
      else std::swap(vel, c->d_fwd);
    }
  };

  const int32_t subs = P.project_only ? 1 : std::max(1, std::min(128, args->substeps));
  const int32_t piters = std::max(8, std::min(120, args->pressure_iters));
  for (int32_t sub = 0; sub < subs; ++sub) {
    if (!P.project_only) {
      advect_one(c->d_u, c->d_u2, P.amb_x, 0);
      advect_one(c->d_v, c->d_v2, P.amb_y, 1);
      advect_one(c->d_w, c->d_w2, P.amb_z, 2);
      std::swap(c->d_u, c->d_u2);
      std::swap(c->d_v, c->d_v2);
      std::swap(c->d_w, c->d_w2);

      if (P.visc_alpha > 1e-8f) {
        diffuse_one(c->d_u, c->d_u2, 0);
        diffuse_one(c->d_v, c->d_v2, 1);
        diffuse_one(c->d_w, c->d_w2, 2);
      }
    }

    cu_air_boundary_nozzle<<<grd, blk>>>(c->d_u, c->d_v, c->d_w, c->d_solid,
                                         c->d_su, c->d_sv, c->d_sw,
                                         c->d_fox, c->d_foy, c->d_foz,
                                         c->d_fvx, c->d_fvy, c->d_fvz,
                                         c->d_nw, c->d_nu, c->d_nv, c->d_nwz, P);
    if (!P.project_only && P.vorticity > 1e-5f) {
      cu_air_vort_curl<<<grd, blk>>>(c->d_u, c->d_v, c->d_w, c->d_solid,
                                     c->d_wx, c->d_wy, c->d_wz, c->d_omag, P);
      cu_air_vort_force<<<grd, blk>>>(c->d_u, c->d_v, c->d_w, c->d_solid,
                                      c->d_fox, c->d_foy, c->d_foz,
                                      c->d_wx, c->d_wy, c->d_wz, c->d_omag, P);
    }
    cu_air_div<<<grd, blk>>>(c->d_u, c->d_v, c->d_w, c->d_solid, c->d_div, c->d_p, P);
    for (int32_t it = 0; it < piters; ++it) {
      P.color = 0;
      cu_air_rbgs<<<grd, blk>>>(c->d_div, c->d_solid, c->d_fox, c->d_foy, c->d_foz, c->d_p, P);
      P.color = 1;
      cu_air_rbgs<<<grd, blk>>>(c->d_div, c->d_solid, c->d_fox, c->d_foy, c->d_foz, c->d_p, P);
    }
    cu_air_grad_sub<<<grd, blk>>>(c->d_u, c->d_v, c->d_w, c->d_p, c->d_solid,
                                  c->d_su, c->d_sv, c->d_sw,
                                  c->d_fox, c->d_foy, c->d_foz,
                                  c->d_fvx, c->d_fvy, c->d_fvz, P);
  }

  if (cudaDeviceSynchronize() != cudaSuccess || cudaGetLastError() != cudaSuccess) return -14;
  const size_t fb = c->n3 * sizeof(float);
  if (cudaMemcpy(out_u, c->d_u, fb, cudaMemcpyDeviceToHost) != cudaSuccess ||
      cudaMemcpy(out_v, c->d_v, fb, cudaMemcpyDeviceToHost) != cudaSuccess ||
      cudaMemcpy(out_w, c->d_w, fb, cudaMemcpyDeviceToHost) != cudaSuccess ||
      cudaMemcpy(out_p, c->d_p, fb, cudaMemcpyDeviceToHost) != cudaSuccess ||
      cudaMemcpy(c->h_div, c->d_div, fb, cudaMemcpyDeviceToHost) != cudaSuccess)
  {
    return -15;
  }

  const size_t sy = size_t(nx), sz = size_t(nx) * size_t(ny);
  float max_d = 0.0f;
  double rhs2 = 0.0, res2 = 0.0;
  for (int32_t k = 1; k < nz - 1; ++k) {
    for (int32_t j = 1; j < ny - 1; ++j) {
      for (int32_t i = 1; i < nx - 1; ++i) {
        const size_t idx = size_t(k) * sz + size_t(j) * sy + size_t(i);
        if (c->h_solid[idx]) continue;
        const float pd = P.inv_dx * ((out_u[idx + 1] - out_u[idx]) +
                                     (out_v[idx + sy] - out_v[idx]) +
                                     (out_w[idx + sz] - out_w[idx]));
        const float ad = std::fabs(pd);
        if (ad > max_d) max_d = ad;
        rhs2 += double(c->h_div[idx]) * double(c->h_div[idx]);
        res2 += double(pd) * double(pd);
      }
    }
  }
  if (out_max_div) *out_max_div = max_d;
  if (out_residual) {
    *out_residual = (rhs2 > 1e-12) ? float(std::sqrt(res2 / rhs2))
                                   : (max_d > 1e-5f ? float(std::sqrt(res2)) : 0.0f);
  }
  return 0;
}

static const AngeloAirflowBackendVTable kCudaAirflowVTable = {
    ANGELO_AIRFLOW_VTABLE_ABI_VERSION,
    uint32_t(sizeof(AngeloAirflowBackendVTable)),
    ANGELO_GPUSIM_BACKEND_CUDA,
    cuda_airflow_create,
    cuda_airflow_destroy,
    cuda_airflow_upload_state,
    cuda_airflow_step_fluid,
};

}  // namespace

extern "C" const AngeloAirflowBackendVTable *angelo_gpu_sim_cuda_airflow_vtable(void)
{
  return cu_air_device_ready() ? &kCudaAirflowVTable : nullptr;
}

#endif  /* ANGELO_GPUSIM_HAS_CUDA */
