/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later */

#ifdef ANGELO_GPUSIM_HAS_CUDA

#include "angelo_gpu_sim_api.h"

#if !defined(ANGELO_GPUSIM_HIP_BUILD) && !defined(__HIP_PLATFORM_AMD__)
#  include <cuda_runtime.h>
#endif
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <mutex>
#include <vector>

namespace {

constexpr float kPi = 3.14159265358979323846f;
constexpr uint32_t kHashSize = 16384u;
constexpr uint32_t kHashMask = 16383u;
constexpr uint32_t kMaxBucket = 32u;

__device__ __forceinline__ uint32_t d_idx3(int x, int y, int z, int n)
{
  return uint32_t((z * n + y) * n + x);
}

__device__ __forceinline__ float d_clamp(float v, float lo, float hi)
{
  return v < lo ? lo : (v > hi ? hi : v);
}

__device__ __forceinline__ uint32_t d_hash3(int gx, int gy, int gz)
{
  return (uint32_t(gx) * 73856093u ^ uint32_t(gy) * 19349663u ^ uint32_t(gz) * 83492791u) & kHashMask;
}

__global__ void cu_smoke_inject_burn(float *u, float *v, float *w, float *dens, float *temp, float *fuel,
                                     int n, int is_fire, float dom, float cell, float dt, float buoy,
                                     float fuel_rate, float inj, float er2, float ep0, float ep1, float ep2)
{
  int x = blockIdx.x * blockDim.x + threadIdx.x;
  int y = blockIdx.y * blockDim.y + threadIdx.y;
  int z = blockIdx.z * blockDim.z + threadIdx.z;
  if (x >= n || y >= n || z >= n) return;
  uint32_t i = d_idx3(x, y, z, n);
  float dx = -0.5f * dom + (float(x) + 0.5f) * cell - ep0;
  float dy = -0.5f * dom + (float(y) + 0.5f) * cell - ep1;
  float dz = (float(z) + 0.5f) * cell - ep2;
  float d = dens[i], t = temp[i];
  float fl = (is_fire && fuel) ? fuel[i] : 0.0f;
  if (dx * dx + dy * dy + dz * dz <= er2) {
    d = d_clamp(d + 0.65f * inj, 0.0f, 2.0f);
    t = d_clamp(t + (is_fire ? 1.8f : 0.9f) * inj, 0.0f, 4.0f);
    if (is_fire) fl = d_clamp(fl + fuel_rate * 0.4f * inj, 0.0f, 2.0f);
  }
  float ui = u[i], vi = v[i], wi = w[i];
  if (is_fire) {
    float burn = fminf(fl, t > 0.2f ? 0.35f : 0.0f);
    fl -= burn; t += burn * 2.2f; d += burn * 0.35f;
    ui += dx * burn * 1.4f; vi += dy * burn * 1.4f; wi += dz * burn * 1.4f;
  }
  wi += dt * (buoy * t - 0.35f * d);
  u[i] = ui; v[i] = vi; w[i] = wi;
  dens[i] = d; temp[i] = t;
  if (is_fire && fuel) fuel[i] = fl;
}

__global__ void cu_smoke_vort_curl(const float *u, const float *v, const float *w,
                                   float *wx, float *wy, float *wz, float *omag, int n, float cell)
{
  int x = blockIdx.x * blockDim.x + threadIdx.x;
  int y = blockIdx.y * blockDim.y + threadIdx.y;
  int z = blockIdx.z * blockDim.z + threadIdx.z;
  if (x >= n || y >= n || z >= n) return;
  uint32_t i = d_idx3(x, y, z, n);
  if (x == 0 || x == n - 1 || y == 0 || y == n - 1 || z == 0 || z == n - 1) {
    wx[i] = 0.0f; wy[i] = 0.0f; wz[i] = 0.0f; omag[i] = 1e-5f;
    return;
  }
  float inv_2c = 0.5f / fmaxf(1e-6f, cell);
  float cx = inv_2c * ((w[d_idx3(x, y + 1, z, n)] - w[d_idx3(x, y - 1, z, n)]) -
                       (v[d_idx3(x, y, z + 1, n)] - v[d_idx3(x, y, z - 1, n)]));
  float cy = inv_2c * ((u[d_idx3(x, y, z + 1, n)] - u[d_idx3(x, y, z - 1, n)]) -
                       (w[d_idx3(x + 1, y, z, n)] - w[d_idx3(x - 1, y, z, n)]));
  float cz = inv_2c * ((v[d_idx3(x + 1, y, z, n)] - v[d_idx3(x - 1, y, z, n)]) -
                       (u[d_idx3(x, y + 1, z, n)] - u[d_idx3(x, y - 1, z, n)]));
  wx[i] = cx; wy[i] = cy; wz[i] = cz;
  omag[i] = sqrtf(cx * cx + cy * cy + cz * cz) + 1e-5f;
}

__global__ void cu_smoke_vort_force(float *u, float *v, float *w, const float *wx, const float *wy,
                                    const float *wz, const float *omag, int n, float cell, float dt, float vort)
{
  int x = blockIdx.x * blockDim.x + threadIdx.x;
  int y = blockIdx.y * blockDim.y + threadIdx.y;
  int z = blockIdx.z * blockDim.z + threadIdx.z;
  if (x <= 0 || x >= n - 1 || y <= 0 || y >= n - 1 || z <= 0 || z >= n - 1) return;
  uint32_t i = d_idx3(x, y, z, n);
  float inv_2c = 0.5f / fmaxf(1e-6f, cell);
  float nx = inv_2c * (omag[d_idx3(x + 1, y, z, n)] - omag[d_idx3(x - 1, y, z, n)]);
  float ny = inv_2c * (omag[d_idx3(x, y + 1, z, n)] - omag[d_idx3(x, y - 1, z, n)]);
  float nz = inv_2c * (omag[d_idx3(x, y, z + 1, n)] - omag[d_idx3(x, y, z - 1, n)]);
  float inv_l = 1.0f / (sqrtf(nx * nx + ny * ny + nz * nz) + 1e-5f);
  nx *= inv_l; ny *= inv_l; nz *= inv_l;
  float sv = dt * vort * cell;
  u[i] += sv * (ny * wz[i] - nz * wy[i]);
  v[i] += sv * (nz * wx[i] - nx * wz[i]);
  w[i] += sv * (nx * wy[i] - ny * wx[i]);
}

__global__ void cu_smoke_div(const float *u, const float *v, const float *w, float *div, float *p0, int n, float cell)
{
  int x = blockIdx.x * blockDim.x + threadIdx.x;
  int y = blockIdx.y * blockDim.y + threadIdx.y;
  int z = blockIdx.z * blockDim.z + threadIdx.z;
  if (x >= n || y >= n || z >= n) return;
  uint32_t i = d_idx3(x, y, z, n);
  p0[i] = 0.0f;
  if (x == 0 || x == n - 1 || y == 0 || y == n - 1 || z == 0 || z == n - 1) { div[i] = 0.0f; return; }
  div[i] = -0.5f * cell * ((u[d_idx3(x + 1, y, z, n)] - u[d_idx3(x - 1, y, z, n)]) +
                           (v[d_idx3(x, y + 1, z, n)] - v[d_idx3(x, y - 1, z, n)]) +
                           (w[d_idx3(x, y, z + 1, n)] - w[d_idx3(x, y, z - 1, n)]));
}

__global__ void cu_smoke_jacobi(const float *div, const float *pin, float *pout, int n)
{
  int x = blockIdx.x * blockDim.x + threadIdx.x;
  int y = blockIdx.y * blockDim.y + threadIdx.y;
  int z = blockIdx.z * blockDim.z + threadIdx.z;
  if (x >= n || y >= n || z >= n) return;
  uint32_t i = d_idx3(x, y, z, n);
  if (x > 0 && x < n - 1 && y > 0 && y < n - 1 && z > 0 && z < n - 1) {
    pout[i] = (div[i] + pin[d_idx3(x - 1, y, z, n)] + pin[d_idx3(x + 1, y, z, n)] +
               pin[d_idx3(x, y - 1, z, n)] + pin[d_idx3(x, y + 1, z, n)] +
               pin[d_idx3(x, y, z - 1, n)] + pin[d_idx3(x, y, z + 1, n)]) * (1.0f / 6.0f);
  } else {
    int cx = max(1, min(x, max(1, n - 2)));
    int cy = max(1, min(y, max(1, n - 2)));
    int cz = max(1, min(z, max(1, n - 2)));
    pout[i] = pin[d_idx3(cx, cy, cz, n)];
  }
}

__global__ void cu_smoke_grad_sub(float *u, float *v, float *w, const float *p, int n, float cell)
{
  int x = blockIdx.x * blockDim.x + threadIdx.x;
  int y = blockIdx.y * blockDim.y + threadIdx.y;
  int z = blockIdx.z * blockDim.z + threadIdx.z;
  if (x >= n || y >= n || z >= n) return;
  uint32_t i = d_idx3(x, y, z, n);
  if (x > 0 && x < n - 1 && y > 0 && y < n - 1 && z > 0 && z < n - 1) {
    float inv_2c = 0.5f / fmaxf(1e-6f, cell);
    u[i] -= inv_2c * (p[d_idx3(x + 1, y, z, n)] - p[d_idx3(x - 1, y, z, n)]);
    v[i] -= inv_2c * (p[d_idx3(x, y + 1, z, n)] - p[d_idx3(x, y - 1, z, n)]);
    w[i] -= inv_2c * (p[d_idx3(x, y, z + 1, n)] - p[d_idx3(x, y, z - 1, n)]);
  } else {
    u[i] = 0.0f; v[i] = 0.0f; w[i] = 0.0f;
  }
}

__global__ void cu_smoke_advect(const float *src, const float *u, const float *v, const float *w,
                                float *dst, int n, float dt, float cell, float decay)
{
  int x = blockIdx.x * blockDim.x + threadIdx.x;
  int y = blockIdx.y * blockDim.y + threadIdx.y;
  int z = blockIdx.z * blockDim.z + threadIdx.z;
  if (x >= n || y >= n || z >= n) return;
  uint32_t i = d_idx3(x, y, z, n);
  float inv_c = dt / fmaxf(1e-6f, cell);
  float sx = d_clamp(float(x) - inv_c * u[i], 0.0f, float(n - 1));
  float sy = d_clamp(float(y) - inv_c * v[i], 0.0f, float(n - 1));
  float sz = d_clamp(float(z) - inv_c * w[i], 0.0f, float(n - 1));
  int x0 = min(int(sx), max(0, n - 2)), y0 = min(int(sy), max(0, n - 2)), z0 = min(int(sz), max(0, n - 2));
  int x1 = min(x0 + 1, n - 1), y1 = min(y0 + 1, n - 1), z1 = min(z0 + 1, n - 1);
  float tx = sx - float(x0), ty = sy - float(y0), tz = sz - float(z0);
  float c00 = src[d_idx3(x0, y0, z0, n)] * (1.0f - tx) + src[d_idx3(x1, y0, z0, n)] * tx;
  float c10 = src[d_idx3(x0, y1, z0, n)] * (1.0f - tx) + src[d_idx3(x1, y1, z0, n)] * tx;
  float c01 = src[d_idx3(x0, y0, z1, n)] * (1.0f - tx) + src[d_idx3(x1, y0, z1, n)] * tx;
  float c11 = src[d_idx3(x0, y1, z1, n)] * (1.0f - tx) + src[d_idx3(x1, y1, z1, n)] * tx;
  dst[i] = ((c00 * (1.0f - ty) + c10 * ty) * (1.0f - tz) + (c01 * (1.0f - ty) + c11 * ty) * tz) * decay;
}

__device__ __forceinline__ void cu_closest_point_tri(
    float px, float py, float pz,
    float ax, float ay, float az, float bx, float by, float bz, float cx, float cy, float cz,
    float &qx, float &qy, float &qz, float &nx, float &ny, float &nz)
{
  float abx = bx - ax, aby = by - ay, abz = bz - az;
  float acx = cx - ax, acy = cy - ay, acz = cz - az;
  float apx = px - ax, apy = py - ay, apz = pz - az;
  float cnx = aby * acz - abz * acy, cny = abz * acx - abx * acz, cnz = abx * acy - aby * acx;
  float nl = sqrtf(cnx * cnx + cny * cny + cnz * cnz);
  if (nl > 1e-8f) { nx = cnx / nl; ny = cny / nl; nz = cnz / nl; }
  else { nx = 0.0f; ny = 0.0f; nz = 1.0f; }
  float d1 = abx * apx + aby * apy + abz * apz, d2 = acx * apx + acy * apy + acz * apz;
  if (d1 <= 0.0f && d2 <= 0.0f) { qx = ax; qy = ay; qz = az; return; }
  float bpx = px - bx, bpy = py - by, bpz = pz - bz;
  float d3 = abx * bpx + aby * bpy + abz * bpz, d4 = acx * bpx + acy * bpy + acz * bpz;
  if (d3 >= 0.0f && d4 <= d3) { qx = bx; qy = by; qz = bz; return; }
  float vc = d1 * d4 - d3 * d2;
  if (vc <= 0.0f && d1 >= 0.0f && d3 <= 0.0f) {
    float v = d1 / fmaxf(1e-8f, d1 - d3);
    qx = ax + v * abx; qy = ay + v * aby; qz = az + v * abz; return;
  }
  float cpx = px - cx, cpy = py - cy, cpz = pz - cz;
  float d5 = abx * cpx + aby * cpy + abz * cpz, d6 = acx * cpx + acy * cpy + acz * cpz;
  if (d6 >= 0.0f && d5 <= d6) { qx = cx; qy = cy; qz = cz; return; }
  float vb = d5 * d2 - d1 * d6;
  if (vb <= 0.0f && d2 >= 0.0f && d6 <= 0.0f) {
    float w = d2 / fmaxf(1e-8f, d2 - d6);
    qx = ax + w * acx; qy = ay + w * acy; qz = az + w * acz; return;
  }
  float va = d3 * d6 - d5 * d4;
  if (va <= 0.0f && (d4 - d3) >= 0.0f && (d5 - d6) >= 0.0f) {
    float w = (d4 - d3) / fmaxf(1e-8f, (d4 - d3) + (d5 - d6));
    qx = bx + w * (cx - bx); qy = by + w * (cy - by); qz = bz + w * (cz - bz); return;
  }
  float denom = 1.0f / fmaxf(1e-8f, va + vb + vc);
  float v = vb * denom, w = vc * denom;
  qx = ax + abx * v + acx * w; qy = ay + aby * v + acy * w; qz = az + abz * v + acz * w;
}

__global__ void cu_pbf_predict_hash(const float *pos, float *vel, float *pred,
                                    unsigned int *counts, int *items, int np, float dt, float inv_h)
{
  int i = blockIdx.x * blockDim.x + threadIdx.x;
  if (i >= np) return;
  float vx = vel[i * 3 + 0], vy = vel[i * 3 + 1], vz = vel[i * 3 + 2] - 9.81f * dt;
  vel[i * 3 + 2] = vz;
  float px = pos[i * 3 + 0] + vx * dt, py = pos[i * 3 + 1] + vy * dt, pz = pos[i * 3 + 2] + vz * dt;
  pred[i * 3 + 0] = px; pred[i * 3 + 1] = py; pred[i * 3 + 2] = pz;
  uint32_t slot = d_hash3(int(floorf(px * inv_h)), int(floorf(py * inv_h)), int(floorf(pz * inv_h)));
  unsigned int c = atomicAdd(&counts[slot], 1u);
  if (c < kMaxBucket) items[slot * kMaxBucket + c] = i;
}

__global__ void cu_pbf_density_lambda(const float *pred, const unsigned int *counts, const int *items,
                                      float *lam, int np, float h, float h2, float inv_h,
                                      float mass, float rest_rho, float m_over_rho, float poly6_c, float spiky_c)
{
  int i = blockIdx.x * blockDim.x + threadIdx.x;
  if (i >= np) return;
  float px = pred[i * 3 + 0], py = pred[i * 3 + 1], pz = pred[i * 3 + 2];
  int gx = int(floorf(px * inv_h)), gy = int(floorf(py * inv_h)), gz = int(floorf(pz * inv_h));
  float rho = 0.0f, gix = 0.0f, giy = 0.0f, giz = 0.0f, sum_g2 = 0.0f;
  for (int dz = -1; dz <= 1; ++dz) {
    for (int dy = -1; dy <= 1; ++dy) {
      for (int dx = -1; dx <= 1; ++dx) {
        uint32_t slot = d_hash3(gx + dx, gy + dy, gz + dz);
        unsigned int cnt = min(counts[slot], kMaxBucket);
        for (unsigned int k = 0u; k < cnt; ++k) {
          int j = items[slot * kMaxBucket + k];
          float rx = px - pred[j * 3 + 0], ry = py - pred[j * 3 + 1], rz = pz - pred[j * 3 + 2];
          float r2 = rx * rx + ry * ry + rz * rz;
          if (r2 < h2) {
            float df = h2 - r2;
            rho += mass * poly6_c * df * df * df;
            if (r2 > 1e-12f) {
              float dist = sqrtf(r2), hr = h - dist;
              float s = spiky_c * (hr * hr / dist) * m_over_rho;
              float gjx = s * rx, gjy = s * ry, gjz = s * rz;
              gix += gjx; giy += gjy; giz += gjz;
              sum_g2 += gjx * gjx + gjy * gjy + gjz * gjz;
            }
          }
        }
      }
    }
  }
  float ci = fmaxf(0.0f, rho / rest_rho - 1.0f);
  lam[i] = (ci > 0.0f) ? (-ci / (gix * gix + giy * giy + giz * giz + sum_g2 + 1e-3f)) : 0.0f;
}

__global__ void cu_pbf_delta_collide(const float *pred_in, float *pred_out, const float *lam,
                                     const unsigned int *counts, const int *items, const float *tris,
                                     unsigned int *col_hits, int np, int ntris, float h, float h2, float inv_h,
                                     float m_over_rho, float spiky_c,
                                     float dmin0, float dmin1, float dmin2, float dmax0, float dmax1, float dmax2)
{
  int i = blockIdx.x * blockDim.x + threadIdx.x;
  if (i >= np) return;
  float px = pred_in[i * 3 + 0], py = pred_in[i * 3 + 1], pz = pred_in[i * 3 + 2];
  int gx = int(floorf(px * inv_h)), gy = int(floorf(py * inv_h)), gz = int(floorf(pz * inv_h));
  float dpx = 0.0f, dpy = 0.0f, dpz = 0.0f, li = lam[i];
  for (int dz = -1; dz <= 1; ++dz) {
    for (int dy = -1; dy <= 1; ++dy) {
      for (int dx = -1; dx <= 1; ++dx) {
        uint32_t slot = d_hash3(gx + dx, gy + dy, gz + dz);
        unsigned int cnt = min(counts[slot], kMaxBucket);
        for (unsigned int k = 0u; k < cnt; ++k) {
          int j = items[slot * kMaxBucket + k];
          float rx = px - pred_in[j * 3 + 0], ry = py - pred_in[j * 3 + 1], rz = pz - pred_in[j * 3 + 2];
          float r2 = rx * rx + ry * ry + rz * rz;
          if (r2 > 1e-12f && r2 < h2) {
            float dist = sqrtf(r2), hr = h - dist;
            float s = m_over_rho * (li + lam[j]) * spiky_c * (hr * hr / dist);
            dpx += s * rx; dpy += s * ry; dpz += s * rz;
          }
        }
      }
    }
  }
  float lim = 0.35f * h;
  float cx = px + d_clamp(dpx, -lim, lim), cy = py + d_clamp(dpy, -lim, lim), cz = pz + d_clamp(dpz, -lim, lim);
  if (tris && ntris > 0) {
    float best_d2 = (h * 1.2f) * (h * 1.2f);
    float bqx = 0.0f, bqy = 0.0f, bqz = 0.0f, bnx = 0.0f, bny = 0.0f, bnz = 1.0f;
    bool hit = false;
    for (int t = 0; t < ntris; ++t) {
      int o = t * 9;
      float qx, qy, qz, nx, ny, nz;
      cu_closest_point_tri(cx, cy, cz, tris[o + 0], tris[o + 1], tris[o + 2],
                           tris[o + 3], tris[o + 4], tris[o + 5], tris[o + 6], tris[o + 7], tris[o + 8],
                           qx, qy, qz, nx, ny, nz);
      float dx = cx - qx, dy = cy - qy, dz = cz - qz, d2 = dx * dx + dy * dy + dz * dz;
      if (d2 < best_d2) { best_d2 = d2; bqx = qx; bqy = qy; bqz = qz; bnx = nx; bny = ny; bnz = nz; hit = true; }
    }
    if (hit) {
      float sd = (cx - bqx) * bnx + (cy - bqy) * bny + (cz - bqz) * bnz;
      if (sd < h * 0.45f) {
        cx = bqx + bnx * (h * 0.48f); cy = bqy + bny * (h * 0.48f); cz = bqz + bnz * (h * 0.48f);
        atomicAdd(col_hits, 1u);
      }
    }
  }
  pred_out[i * 3 + 0] = d_clamp(cx, dmin0, dmax0);
  pred_out[i * 3 + 1] = d_clamp(cy, dmin1, dmax1);
  pred_out[i * 3 + 2] = d_clamp(cz, dmin2, dmax2);
}

__global__ void cu_pbf_vel_update(const float *pos, const float *pred, float *vel, int np, float inv_dt)
{
  int i = blockIdx.x * blockDim.x + threadIdx.x;
  if (i >= np) return;
  vel[i * 3 + 0] = (pred[i * 3 + 0] - pos[i * 3 + 0]) * inv_dt;
  vel[i * 3 + 1] = (pred[i * 3 + 1] - pos[i * 3 + 1]) * inv_dt;
  vel[i * 3 + 2] = (pred[i * 3 + 2] - pos[i * 3 + 2]) * inv_dt;
}

__global__ void cu_pbf_xsph(const float *pred, const float *vel_in, float *vel_out, float *pos_out,
                            const unsigned int *counts, const int *items, int np,
                            float h2, float inv_h, float poly6_c, float v_scale)
{
  int i = blockIdx.x * blockDim.x + threadIdx.x;
  if (i >= np) return;
  float px = pred[i * 3 + 0], py = pred[i * 3 + 1], pz = pred[i * 3 + 2];
  float vix = vel_in[i * 3 + 0], viy = vel_in[i * 3 + 1], viz = vel_in[i * 3 + 2];
  float dvx = 0.0f, dvy = 0.0f, dvz = 0.0f;
  if (v_scale > 1e-8f) {
    int gx = int(floorf(px * inv_h)), gy = int(floorf(py * inv_h)), gz = int(floorf(pz * inv_h));
    for (int dz = -1; dz <= 1; ++dz) {
      for (int dy = -1; dy <= 1; ++dy) {
        for (int dx = -1; dx <= 1; ++dx) {
          uint32_t slot = d_hash3(gx + dx, gy + dy, gz + dz);
          unsigned int cnt = min(counts[slot], kMaxBucket);
          for (unsigned int k = 0u; k < cnt; ++k) {
            int j = items[slot * kMaxBucket + k];
            float rx = px - pred[j * 3 + 0], ry = py - pred[j * 3 + 1], rz = pz - pred[j * 3 + 2];
            float r2 = rx * rx + ry * ry + rz * rz;
            if (r2 > 1e-12f && r2 < h2) {
              float df = h2 - r2, wij = poly6_c * df * df * df;
              dvx += (vel_in[j * 3 + 0] - vix) * wij;
              dvy += (vel_in[j * 3 + 1] - viy) * wij;
              dvz += (vel_in[j * 3 + 2] - viz) * wij;
            }
          }
        }
      }
    }
  }
  vel_out[i * 3 + 0] = vix + v_scale * dvx;
  vel_out[i * 3 + 1] = viy + v_scale * dvy;
  vel_out[i * 3 + 2] = viz + v_scale * dvz;
  pos_out[i * 3 + 0] = px; pos_out[i * 3 + 1] = py; pos_out[i * 3 + 2] = pz;
}

__global__ void cu_ero_rain_flux(const float *h, const float *water, float *fl, float *fr, float *ft, float *fb,
                                 int n, float pipe_k, float rain, float dt)
{
  int x = blockIdx.x * blockDim.x + threadIdx.x;
  int y = blockIdx.y * blockDim.y + threadIdx.y;
  if (x >= n || y >= n) return;
  int i = y * n + x;
  float wc = water[i] + rain, sc = h[i] + wc;
  float dhl = (x > 0) ? (sc - (h[i - 1] + water[i - 1] + rain)) : 0.0f;
  float dhr = (x + 1 < n) ? (sc - (h[i + 1] + water[i + 1] + rain)) : 0.0f;
  float dht = (y > 0) ? (sc - (h[i - n] + water[i - n] + rain)) : 0.0f;
  float dhb = (y + 1 < n) ? (sc - (h[i + n] + water[i + n] + rain)) : 0.0f;
  float nl = fmaxf(0.0f, fl[i] + pipe_k * dhl), nr = fmaxf(0.0f, fr[i] + pipe_k * dhr);
  float nt = fmaxf(0.0f, ft[i] + pipe_k * dht), nb = fmaxf(0.0f, fb[i] + pipe_k * dhb);
  float os = nl + nr + nt + nb;
  float k = (os > 1e-6f) ? fminf(1.0f, wc / (os * dt + 1e-6f)) : 0.0f;
  fl[i] = nl * k; fr[i] = nr * k; ft[i] = nt * k; fb[i] = nb * k;
}

__global__ void cu_ero_water_erode(const float *h, float *h2, const float *water, float *water2,
                                   const float *sed, float *sed_tmp, const float *fl, const float *fr,
                                   const float *ft, const float *fb, float *vx, float *vy,
                                   float *flow_acc, float *dep_acc, int n, float inv_cell, float dt,
                                   float rain, float evap_mul, float ks, float kd, float kc)
{
  int x = blockIdx.x * blockDim.x + threadIdx.x;
  int y = blockIdx.y * blockDim.y + threadIdx.y;
  if (x >= n || y >= n) return;
  int i = y * n + x;
  float wc = water[i] + rain;
  float inl = (x > 0) ? fr[i - 1] : 0.0f, inr = (x + 1 < n) ? fl[i + 1] : 0.0f;
  float int_ = (y > 0) ? fb[i - n] : 0.0f, inb = (y + 1 < n) ? ft[i + n] : 0.0f;
  float wn = fmaxf(0.0f, wc + dt * ((inl + inr + int_ + inb) - (fl[i] + fr[i] + ft[i] + fb[i])));
  float vxi = 0.5f * (inl - fl[i] + fr[i] - inr), vyi = 0.5f * (int_ - ft[i] + fb[i] - inb);
  float spd = sqrtf(vxi * vxi + vyi * vyi);
  vx[i] = vxi; vy[i] = vyi; flow_acc[i] += spd;
  float gx = (x == 0) ? (h[i + 1] - h[i]) * inv_cell : (x == n - 1) ? (h[i] - h[i - 1]) * inv_cell : 0.5f * (h[i + 1] - h[i - 1]) * inv_cell;
  float gy = (y == 0) ? (h[i + n] - h[i]) * inv_cell : (y == n - 1) ? (h[i] - h[i - n]) * inv_cell : 0.5f * (h[i + n] - h[i - n]) * inv_cell;
  float cap = kc * d_clamp(sqrtf(gx * gx + gy * gy), 0.04f, 4.0f) * spd;
  float er = (cap > sed[i]) ? fminf(ks * (cap - sed[i]), h[i] * 0.25f) : 0.0f;
  float dep = (cap <= sed[i]) ? kd * (sed[i] - cap) : 0.0f;
  h2[i] = h[i] - er + dep; sed_tmp[i] = fmaxf(0.0f, sed[i] + er - dep);
  dep_acc[i] += dep; water2[i] = wn * evap_mul;
}

__global__ void cu_ero_advect_sed(const float *sed_tmp, const float *vx, const float *vy, float *sed_out,
                                  int n, float adv_c)
{
  int x = blockIdx.x * blockDim.x + threadIdx.x;
  int y = blockIdx.y * blockDim.y + threadIdx.y;
  if (x >= n || y >= n) return;
  int i = y * n + x;
  float sx = d_clamp(float(x) - adv_c * vx[i], 0.0f, float(n - 1));
  float sy = d_clamp(float(y) - adv_c * vy[i], 0.0f, float(n - 1));
  int x0 = min(int(sx), max(0, n - 2)), y0 = min(int(sy), max(0, n - 2));
  int x1 = min(x0 + 1, n - 1), y1 = min(y0 + 1, n - 1);
  float tx = sx - float(x0), ty = sy - float(y0);
  float top = sed_tmp[y0 * n + x0] * (1.0f - tx) + sed_tmp[y0 * n + x1] * tx;
  float bot = sed_tmp[y1 * n + x0] * (1.0f - tx) + sed_tmp[y1 * n + x1] * tx;
  sed_out[i] = top * (1.0f - ty) + bot * ty;
}

__global__ void cu_ero_thermal(const float *h, float *h2, int n, float talus_dz)
{
  int x = blockIdx.x * blockDim.x + threadIdx.x;
  int y = blockIdx.y * blockDim.y + threadIdx.y;
  if (x >= n || y >= n) return;
  int i = y * n + x;
  float hc = h[i], d = 0.0f;
  if (x > 0)     { float hn = h[i - 1]; d += (fmaxf(0.0f, (hn - hc) - talus_dz) - fmaxf(0.0f, (hc - hn) - talus_dz)) * 0.12f; }
  if (x + 1 < n) { float hn = h[i + 1]; d += (fmaxf(0.0f, (hn - hc) - talus_dz) - fmaxf(0.0f, (hc - hn) - talus_dz)) * 0.12f; }
  if (y > 0)     { float hn = h[i - n]; d += (fmaxf(0.0f, (hn - hc) - talus_dz) - fmaxf(0.0f, (hc - hn) - talus_dz)) * 0.12f; }
  if (y + 1 < n) { float hn = h[i + n]; d += (fmaxf(0.0f, (hn - hc) - talus_dz) - fmaxf(0.0f, (hc - hn) - talus_dz)) * 0.12f; }
  h2[i] = hc + d;
}

__global__ void cu_ero_cliff(const float *h, float *cliff, int n, float inv_cell, float cliff_den)
{
  int x = blockIdx.x * blockDim.x + threadIdx.x;
  int y = blockIdx.y * blockDim.y + threadIdx.y;
  if (x >= n || y >= n) return;
  int i = y * n + x;
  float gx = (x == 0) ? (h[i + 1] - h[i]) * inv_cell : (x == n - 1) ? (h[i] - h[i - 1]) * inv_cell : 0.5f * (h[i + 1] - h[i - 1]) * inv_cell;
  float gy = (y == 0) ? (h[i + n] - h[i]) * inv_cell : (y == n - 1) ? (h[i] - h[i - n]) * inv_cell : 0.5f * (h[i + n] - h[i - n]) * inv_cell;
  cliff[i] = d_clamp(sqrtf(gx * gx + gy * gy) / cliff_den, 0.0f, 1.0f);
}

__device__ __forceinline__ float cu_torus_noise(float u, float v, float freq, float phase)
{
  float a = u * 2.0f * kPi * freq, b = v * 2.0f * kPi * freq;
  return 0.5f + 0.25f * sinf(a + phase) * cosf(b - phase) + 0.25f * cosf(a * 2.0f - b + phase * 1.7f);
}

__global__ void cu_proctex_pattern(float *alb, float *out_h, float *rgh, const float *vpts,
                                   int pat, int res, int vcnt, float scale, float detail, float ph1, float ph2)
{
  int x = blockIdx.x * blockDim.x + threadIdx.x;
  int y = blockIdx.y * blockDim.y + threadIdx.y;
  if (x >= res || y >= res) return;
  float uu = float(x) / float(res), vv = float(y) / float(res);
  float n1 = cu_torus_noise(uu, vv, fmaxf(1.0f, roundf(scale)), ph1);
  float n2 = cu_torus_noise(uu, vv, fmaxf(2.0f, roundf(scale * 2.0f)), ph2);
  float h = 0.5f, r = 0.5f, g = 0.5f, b = 0.5f;
  if (pat == 0) {
    float rows = fmaxf(2.0f, roundf(scale)), cols = fmaxf(2.0f, roundf(scale * 0.5f));
    float ub = uu * cols + 0.5f * floorf(vv * rows); ub -= floorf(ub);
    float vb = vv * rows; vb -= floorf(vb);
    float m = d_clamp(fminf(fminf(ub, 1.0f - ub), fminf(vb, 1.0f - vb)) / 0.08f, 0.0f, 1.0f);
    h = d_clamp(0.15f + 0.78f * m + 0.07f * detail * n2, 0.0f, 1.0f);
    r = 0.22f + 0.45f * m; g = 0.20f + 0.14f * m; b = 0.19f + 0.08f * m;
  } else if (pat == 1) {
    float k = fmaxf(2.0f, roundf(scale * 2.0f));
    int chk = (int(floorf(uu * k)) + int(floorf(vv * k))) & 1;
    h = d_clamp(chk ? (0.5f + 0.5f * sinf(uu * 2.0f * kPi * k)) : (0.5f + 0.5f * sinf(vv * 2.0f * kPi * k)), 0.0f, 1.0f);
    r = 0.22f + 0.25f * h; g = 0.30f + 0.25f * h; b = 0.48f + 0.22f * h;
  } else if (pat == 2) {
    h = d_clamp(0.3f + 0.6f * (0.5f + 0.5f * sinf((uu * roundf(scale) + 0.18f * n1) * 2.0f * kPi)) + 0.1f * detail * n2, 0.0f, 1.0f);
    r = 0.32f + 0.34f * h; g = 0.19f + 0.20f * h; b = 0.10f + 0.10f * h;
  } else if (pat == 3) {
    float k = fmaxf(2.0f, roundf(scale)), gx = uu * k, gy = vv * k;
    float gxs = gx + 0.5f * floorf(gy); gxs = (gxs - floorf(gxs)) - 0.5f;
    float gys = (gy - floorf(gy)) - 0.5f;
    h = d_clamp(1.0f - sqrtf(gxs * gxs + gys * gys) * 2.1f + 0.08f * detail * n2, 0.0f, 1.0f);
    r = 0.16f + 0.22f * h; g = 0.42f + 0.30f * h; b = 0.48f + 0.28f * h;
  } else if (pat == 4 && vpts && vcnt > 0) {
    float k = fmaxf(2.0f, roundf(scale)), gx = uu * k, gy = vv * k, d1 = 1e9f, d2 = 1e9f;
    for (int vi = 0; vi < vcnt; ++vi) {
      float dx = fabsf(gx - vpts[vi * 2 + 0]), dy = fabsf(gy - vpts[vi * 2 + 1]);
      dx = fminf(dx, k - dx); dy = fminf(dy, k - dy);
      float dist = sqrtf(dx * dx + dy * dy);
      if (dist < d1) { d2 = d1; d1 = dist; } else if (dist < d2) { d2 = dist; }
    }
    h = d_clamp(0.12f + 0.72f * d_clamp((d2 - d1) / 0.14f, 0.0f, 1.0f) * (0.55f + 0.45f * d_clamp(1.0f - d1 * 1.15f, 0.0f, 1.0f)) + 0.10f * detail * n2, 0.0f, 1.0f);
    r = 0.30f + 0.28f * h; g = 0.29f + 0.26f * h; b = 0.27f + 0.24f * h;
  } else {
    h = d_clamp(0.65f * n1 + 0.35f * detail * n2, 0.0f, 1.0f);
    r = 0.35f + 0.28f * h; g = 0.34f + 0.27f * h; b = 0.33f + 0.25f * h;
  }
  int idx = y * res + x;
  out_h[idx] = h; rgh[idx] = d_clamp(0.85f - 0.55f * h, 0.12f, 0.95f);
  alb[idx * 3 + 0] = r; alb[idx * 3 + 1] = g; alb[idx * 3 + 2] = b;
}

__global__ void cu_proctex_normal(const float *h, float *nrm, int res)
{
  int x = blockIdx.x * blockDim.x + threadIdx.x;
  int y = blockIdx.y * blockDim.y + threadIdx.y;
  if (x >= res || y >= res) return;
  int xm = (x + res - 1) % res, xp = (x + 1) % res;
  int ym = (y + res - 1) % res, yp = (y + 1) % res;
  float dhx = (h[y * res + xp] - h[y * res + xm]) * 2.4f;
  float dhy = (h[yp * res + x] - h[ym * res + x]) * 2.4f;
  float inv_l = 1.0f / sqrtf(dhx * dhx + dhy * dhy + 1.0f);
  int idx = (y * res + x) * 3;
  nrm[idx + 0] = 0.5f * (-dhx * inv_l) + 0.5f;
  nrm[idx + 1] = 0.5f * (-dhy * inv_l) + 0.5f;
  nrm[idx + 2] = 0.5f * inv_l + 0.5f;
}

}  // namespace

extern "C" {

int32_t angelo_gpu_sim_cuda_available(char *name_out, int32_t name_cap, int32_t *max_tpg_out)
{
  int count = 0;
  if (cudaGetDeviceCount(&count) != cudaSuccess || count <= 0) return 0;
  cudaDeviceProp prop{};
  if (cudaGetDeviceProperties(&prop, 0) != cudaSuccess) return 0;
  if (name_out && name_cap > 0) std::snprintf(name_out, size_t(name_cap), "%.127s", prop.name);
  if (max_tpg_out) *max_tpg_out = prop.maxThreadsPerBlock;
  return 1;
}

struct CudaPoolEntry {
  void *ptr;
  size_t bytes;
};

struct CudaPoolState {
  std::mutex mtx;
  std::vector<CudaPoolEntry> entries;
  size_t cached_bytes = 0;
  static constexpr size_t kMaxCachedBytes = 512ull * 1024ull * 1024ull;

  void *acquire(size_t need_bytes)
  {
    const size_t req = std::max<size_t>(256, need_bytes);
    {
      std::lock_guard<std::mutex> lk(mtx);
      size_t best_i = entries.size();
      size_t best_sz = SIZE_MAX;
      for (size_t i = 0; i < entries.size(); ++i) {
        if (entries[i].bytes >= req && entries[i].bytes <= req * 2 && entries[i].bytes < best_sz) {
          best_i = i;
          best_sz = entries[i].bytes;
        }
      }
      if (best_i < entries.size()) {
        void *p = entries[best_i].ptr;
        cached_bytes -= entries[best_i].bytes;
        entries.erase(entries.begin() + ptrdiff_t(best_i));
        return p;
      }
    }
    void *p = nullptr;
    if (cudaMalloc(&p, req) != cudaSuccess) {
      return nullptr;
    }
    return p;
  }

  void release(void *ptr, size_t alloc_bytes)
  {
    if (!ptr) return;
    const size_t sz = std::max<size_t>(256, alloc_bytes);
    std::lock_guard<std::mutex> lk(mtx);
    if (cached_bytes + sz <= kMaxCachedBytes) {
      entries.push_back({ptr, sz});
      cached_bytes += sz;
      return;
    }
    cudaFree(ptr);
  }

  void purge()
  {
    std::lock_guard<std::mutex> lk(mtx);
    for (auto &e : entries) {
      if (e.ptr) cudaFree(e.ptr);
    }
    entries.clear();
    cached_bytes = 0;
    cudaDeviceSynchronize();
  }
};

CudaPoolState &cuda_pool()
{
  static CudaPoolState st;
  return st;
}

int32_t angelo_gpu_sim_cuda_smoke(const AngeloSmokeDesc *d, float *out_dens, float *out_temp, float *out_max_div)
{
  const int n = d->grid_res;
  const size_t n3 = size_t(n) * size_t(n) * size_t(n);
  const size_t bytes = n3 * sizeof(float);
  const float cell = d->domain_size_m / float(n);
  const float er = std::max(cell * 1.1f, d->emitter_radius);
  const bool need_fire = (d->is_fire != 0);
  const bool need_vort = (d->vorticity > 1e-5f && n > 2);
  float *u = nullptr, *v = nullptr, *w = nullptr, *u2 = nullptr, *v2 = nullptr, *w2 = nullptr;
  float *dens = nullptr, *temp = nullptr, *fuel = nullptr, *tmp = nullptr, *div = nullptr, *p0 = nullptr, *p1 = nullptr;
  float *wx = nullptr, *wy = nullptr, *wz = nullptr, *omag = nullptr;
  auto free_all = [&]() {
    auto &pool = cuda_pool();
    for (float *ptr : {u, v, w, u2, v2, w2, dens, temp, fuel, tmp, div, p0, p1, wx, wy, wz, omag}) {
      if (ptr) pool.release(ptr, bytes);
    }
  };
  auto alloc_z = [&](float **pp) -> bool {
    void *p = cuda_pool().acquire(bytes);
    if (!p) return false;
    *pp = static_cast<float *>(p);
    return cudaMemset(*pp, 0, bytes) == cudaSuccess;
  };
  if (!alloc_z(&u) || !alloc_z(&v) || !alloc_z(&w) || !alloc_z(&u2) || !alloc_z(&v2) || !alloc_z(&w2) ||
      !alloc_z(&dens) || !alloc_z(&temp) || (need_fire && !alloc_z(&fuel)) || !alloc_z(&tmp) || !alloc_z(&div) ||
      !alloc_z(&p0) || !alloc_z(&p1) ||
      (need_vort && (!alloc_z(&wx) || !alloc_z(&wy) || !alloc_z(&wz) || !alloc_z(&omag))))
  {
    free_all();
    return -21;
  }
  dim3 blk(4, 4, 4), grd((n + 3) / 4, (n + 3) / 4, (n + 3) / 4);
  const float dec_d = std::exp(-0.1f * d->dt), dec_t = std::exp(-std::max(0.0f, d->cooling_rate) * d->dt), dec_f = std::exp(-0.15f * d->dt);
  for (int f = 0; f < d->frames; ++f) {
    float inj = (!d->is_fire || f < std::max(4, d->frames / 2)) ? 1.0f : 0.25f;
    cu_smoke_inject_burn<<<grd, blk>>>(u, v, w, dens, temp, fuel, n, d->is_fire, d->domain_size_m, cell, d->dt,
                                       d->buoyancy, d->fuel_rate, inj, er * er, d->emitter_pos[0], d->emitter_pos[1], d->emitter_pos[2]);
    if (need_vort) {
      cu_smoke_vort_curl<<<grd, blk>>>(u, v, w, wx, wy, wz, omag, n, cell);
      cu_smoke_vort_force<<<grd, blk>>>(u, v, w, wx, wy, wz, omag, n, cell, d->dt, d->vorticity);
    }
    cu_smoke_div<<<grd, blk>>>(u, v, w, div, p0, n, cell);
    for (int it = 0; it < std::max(1, d->jacobi_iters_a); ++it) {
      cu_smoke_jacobi<<<grd, blk>>>(div, p0, p1, n);
      std::swap(p0, p1);
    }
    cu_smoke_grad_sub<<<grd, blk>>>(u, v, w, p0, n, cell);
    cu_smoke_advect<<<grd, blk>>>(u, u, v, w, u2, n, d->dt, cell, 1.0f);
    cu_smoke_advect<<<grd, blk>>>(v, u, v, w, v2, n, d->dt, cell, 1.0f);
    cu_smoke_advect<<<grd, blk>>>(w, u, v, w, w2, n, d->dt, cell, 1.0f);
    std::swap(u, u2); std::swap(v, v2); std::swap(w, w2);
    cu_smoke_div<<<grd, blk>>>(u, v, w, div, p0, n, cell);
    for (int it = 0; it < std::max(1, d->jacobi_iters_b); ++it) {
      cu_smoke_jacobi<<<grd, blk>>>(div, p0, p1, n);
      std::swap(p0, p1);
    }
    cu_smoke_grad_sub<<<grd, blk>>>(u, v, w, p0, n, cell);
    cu_smoke_advect<<<grd, blk>>>(dens, u, v, w, tmp, n, d->dt, cell, dec_d); std::swap(dens, tmp);
    cu_smoke_advect<<<grd, blk>>>(temp, u, v, w, tmp, n, d->dt, cell, dec_t); std::swap(temp, tmp);
    if (d->is_fire) { cu_smoke_advect<<<grd, blk>>>(fuel, u, v, w, tmp, n, d->dt, cell, dec_f); std::swap(fuel, tmp); }
  }
  if (cudaGetLastError() != cudaSuccess || cudaDeviceSynchronize() != cudaSuccess) {
    free_all();
    return -22;
  }
  bool ok = (cudaMemcpy(out_dens, dens, bytes, cudaMemcpyDeviceToHost) == cudaSuccess &&
             cudaMemcpy(out_temp, temp, bytes, cudaMemcpyDeviceToHost) == cudaSuccess);
  if (ok && out_max_div) {
    /* Compute actual final velocity divergence (parity with Metal/CPU). */
    cu_smoke_div<<<grd, blk>>>(u, v, w, div, p0, n, cell);
    std::vector<float> hdiv(n3, 0.0f);
    if (cudaDeviceSynchronize() == cudaSuccess &&
        cudaMemcpy(hdiv.data(), div, bytes, cudaMemcpyDeviceToHost) == cudaSuccess)
    {
      float md = 0.0f;
      const float inv_c = 1.0f / std::max(1e-6f, cell);
      for (size_t i = 0; i < n3; ++i) {
        float vabs = std::fabs(hdiv[i]) * inv_c;
        if (vabs > md) md = vabs;
      }
      *out_max_div = md;
    }
    else {
      *out_max_div = 0.0f;
    }
  }
  free_all();
  return ok ? ANGELO_GPUSIM_BACKEND_CUDA : -23;
}

int32_t angelo_gpu_sim_cuda_liquid(const AngeloLiquidDesc *d, float *pos, float *vel,
                                   const float *tris, int32_t ntris, int32_t *hits)
{
  const int np = d->particle_count;
  const size_t pbytes = size_t(np) * 3 * sizeof(float);
  const float h = std::max(1e-3f, d->h);
  const float h2 = h * h, inv_h = 1.0f / h;
  const float rest_rho = std::max(1e-4f, d->rest_density);
  const float poly6_c = 315.0f / (64.0f * kPi * std::pow(h, 9.0f));
  const float spiky_c = -45.0f / (kPi * std::pow(h, 6.0f));
  const float mass = d->mass;
  const float m_over_rho = mass / rest_rho;
  const float dt = d->dt;
  const float inv_dt = 1.0f / std::max(1e-6f, dt);
  const float v_scale = (d->viscosity > 1e-5f) ? (std::min(0.5f, d->viscosity * dt * 12.0f) * m_over_rho) : 0.0f;
  const float dmin0 = d->domain_min[0] + d->margin[0], dmin1 = d->domain_min[1] + d->margin[1], dmin2 = d->domain_min[2] + d->margin[2];
  const float dmax0 = d->domain_max[0] - d->margin[0], dmax1 = d->domain_max[1] - d->margin[1], dmax2 = d->domain_max[2] - d->margin[2];
  float *d_pos = nullptr, *d_vel = nullptr, *d_vel2 = nullptr, *d_pred = nullptr, *d_pred2 = nullptr, *d_lam = nullptr, *d_tris = nullptr;
  unsigned int *d_cnt = nullptr, *d_hits = nullptr;
  int *d_items = nullptr;
  auto free_all = [&]() {
    for (float *p : {d_pos, d_vel, d_vel2, d_pred, d_pred2, d_lam, d_tris}) if (p) cudaFree(p);
    if (d_cnt) cudaFree(d_cnt);
    if (d_hits) cudaFree(d_hits);
    if (d_items) cudaFree(d_items);
  };
  bool ok = (cudaMalloc(&d_pos, pbytes) == cudaSuccess &&
             cudaMalloc(&d_vel, pbytes) == cudaSuccess &&
             cudaMalloc(&d_vel2, pbytes) == cudaSuccess &&
             cudaMalloc(&d_pred, pbytes) == cudaSuccess &&
             cudaMalloc(&d_pred2, pbytes) == cudaSuccess &&
             cudaMalloc(&d_lam, size_t(np) * sizeof(float)) == cudaSuccess &&
             cudaMalloc(&d_cnt, size_t(kHashSize) * sizeof(unsigned int)) == cudaSuccess &&
             cudaMalloc(&d_items, size_t(kHashSize) * size_t(kMaxBucket) * sizeof(int)) == cudaSuccess &&
             cudaMalloc(&d_hits, sizeof(unsigned int)) == cudaSuccess &&
             cudaMemcpy(d_pos, pos, pbytes, cudaMemcpyHostToDevice) == cudaSuccess &&
             cudaMemcpy(d_vel, vel, pbytes, cudaMemcpyHostToDevice) == cudaSuccess &&
             cudaMemset(d_hits, 0, sizeof(unsigned int)) == cudaSuccess);
  if (ok && tris && ntris > 0) {
    size_t tbytes = size_t(ntris) * 9 * sizeof(float);
    ok = (cudaMalloc(&d_tris, tbytes) == cudaSuccess &&
          cudaMemcpy(d_tris, tris, tbytes, cudaMemcpyHostToDevice) == cudaSuccess);
  }
  if (!ok) { free_all(); return -21; }
  dim3 blk(128), grd((np + 127) / 128);
  const int iters = std::max(1, d->pbf_iters);
  const int substeps = std::max(1, d->substeps);
  for (int f = 0; f < d->frames; ++f) {
    for (int sub = 0; sub < substeps; ++sub) {
      cudaMemset(d_cnt, 0, size_t(kHashSize) * sizeof(unsigned int));
      cu_pbf_predict_hash<<<grd, blk>>>(d_pos, d_vel, d_pred, d_cnt, d_items, np, dt, inv_h);
      for (int it = 0; it < iters; ++it) {
        cu_pbf_density_lambda<<<grd, blk>>>(d_pred, d_cnt, d_items, d_lam, np, h, h2, inv_h, mass, rest_rho, m_over_rho, poly6_c, spiky_c);
        cu_pbf_delta_collide<<<grd, blk>>>(d_pred, d_pred2, d_lam, d_cnt, d_items, d_tris, d_hits, np, ntris,
                                           h, h2, inv_h, m_over_rho, spiky_c, dmin0, dmin1, dmin2, dmax0, dmax1, dmax2);
        std::swap(d_pred, d_pred2);
      }
      cu_pbf_vel_update<<<grd, blk>>>(d_pos, d_pred, d_vel, np, inv_dt);
      cu_pbf_xsph<<<grd, blk>>>(d_pred, d_vel, d_vel2, d_pos, d_cnt, d_items, np, h2, inv_h, poly6_c, v_scale);
      std::swap(d_vel, d_vel2);
    }
  }
  if (cudaGetLastError() != cudaSuccess || cudaDeviceSynchronize() != cudaSuccess) {
    free_all();
    return -22;
  }
  unsigned int h_hits = 0u;
  ok = (cudaMemcpy(pos, d_pos, pbytes, cudaMemcpyDeviceToHost) == cudaSuccess &&
        cudaMemcpy(vel, d_vel, pbytes, cudaMemcpyDeviceToHost) == cudaSuccess &&
        cudaMemcpy(&h_hits, d_hits, sizeof(unsigned int), cudaMemcpyDeviceToHost) == cudaSuccess);
  if (hits) *hits = int32_t(h_hits);
  free_all();
  return ok ? ANGELO_GPUSIM_BACKEND_CUDA : -23;
}

int32_t angelo_gpu_sim_cuda_erosion(const AngeloErosionDesc *d, float *inout_h,
                                    float *out_flow, float *out_cliff, float *out_sed)
{
  const int n = d->grid_res;
  const size_t bytes = size_t(n) * size_t(n) * sizeof(float);
  const float cell_m = std::max(1e-3f, d->cell_m);
  const float talus_rad = d->talus_angle_deg * (kPi / 180.0f);
  float *h = nullptr, *h2 = nullptr, *w = nullptr, *w2 = nullptr, *sed = nullptr, *stmp = nullptr;
  float *fl = nullptr, *fr = nullptr, *ft = nullptr, *fb = nullptr, *vx = nullptr, *vy = nullptr;
  float *facc = nullptr, *dacc = nullptr, *cliff = nullptr;
  auto free_all = [&]() {
    for (float *p : {h, h2, w, w2, sed, stmp, fl, fr, ft, fb, vx, vy, facc, dacc, cliff}) {
      if (p) cudaFree(p);
    }
  };
  auto alloc_z = [&](float **pp) -> bool {
    return cudaMalloc(pp, bytes) == cudaSuccess && cudaMemset(*pp, 0, bytes) == cudaSuccess;
  };
  if (!alloc_z(&h) || !alloc_z(&h2) || !alloc_z(&w) || !alloc_z(&w2) || !alloc_z(&sed) || !alloc_z(&stmp) ||
      !alloc_z(&fl) || !alloc_z(&fr) || !alloc_z(&ft) || !alloc_z(&fb) || !alloc_z(&vx) || !alloc_z(&vy) ||
      !alloc_z(&facc) || !alloc_z(&dacc) || !alloc_z(&cliff) ||
      cudaMemcpy(h, inout_h, bytes, cudaMemcpyHostToDevice) != cudaSuccess) {
    free_all();
    return -21;
  }
  dim3 blk(16, 16), grd((n + 15) / 16, (n + 15) / 16);
  const float pipe_k = 9.81f * d->dt / cell_m, evap = std::max(0.05f, 1.0f - d->evaporation);
  for (int s = 0; s < d->hydraulic_steps; ++s) {
    cu_ero_rain_flux<<<grd, blk>>>(h, w, fl, fr, ft, fb, n, pipe_k, d->rain_rate, d->dt);
    cu_ero_water_erode<<<grd, blk>>>(h, h2, w, w2, sed, stmp, fl, fr, ft, fb, vx, vy, facc, dacc,
                                     n, 1.0f / cell_m, d->dt, d->rain_rate, evap, d->ks, d->kd, d->kc);
    cu_ero_advect_sed<<<grd, blk>>>(stmp, vx, vy, sed, n, d->dt / cell_m);
    std::swap(h, h2); std::swap(w, w2);
  }
  const float talus_dz = std::tan(talus_rad) * cell_m;
  for (int s = 0; s < d->thermal_steps; ++s) {
    cu_ero_thermal<<<grd, blk>>>(h, h2, n, talus_dz);
    std::swap(h, h2);
  }
  cu_ero_cliff<<<grd, blk>>>(h, cliff, n, 1.0f / cell_m, std::max(0.2f, std::tan(talus_rad)));
  if (cudaGetLastError() != cudaSuccess || cudaDeviceSynchronize() != cudaSuccess) {
    free_all();
    return -22;
  }
  bool ok = (cudaMemcpy(inout_h, h, bytes, cudaMemcpyDeviceToHost) == cudaSuccess &&
             cudaMemcpy(out_flow, facc, bytes, cudaMemcpyDeviceToHost) == cudaSuccess &&
             cudaMemcpy(out_cliff, cliff, bytes, cudaMemcpyDeviceToHost) == cudaSuccess &&
             cudaMemcpy(out_sed, dacc, bytes, cudaMemcpyDeviceToHost) == cudaSuccess);
  free_all();
  return ok ? ANGELO_GPUSIM_BACKEND_CUDA : -23;
}

int32_t angelo_gpu_sim_cuda_proctex(const AngeloProcTexDesc *d, float *out_alb, float *out_h, float *out_rgh, float *out_nrm)
{
  const int res = d->resolution;
  const size_t b1 = size_t(res) * size_t(res) * sizeof(float), b3 = b1 * 3;
  float *alb = nullptr, *h = nullptr, *rgh = nullptr, *nrm = nullptr, *vpts = nullptr;
  auto free_all = [&]() { for (float *p : {alb, h, rgh, nrm, vpts}) if (p) cudaFree(p); };
  if (cudaMalloc(&alb, b3) != cudaSuccess || cudaMalloc(&h, b1) != cudaSuccess ||
      cudaMalloc(&rgh, b1) != cudaSuccess || cudaMalloc(&nrm, b3) != cudaSuccess) {
    free_all();
    return -21;
  }
  int vcnt = (d->voronoi_pts && d->voronoi_count > 0) ? d->voronoi_count : 0;
  if (vcnt > 0) {
    if (cudaMalloc(&vpts, size_t(vcnt) * 2 * sizeof(float)) != cudaSuccess ||
        cudaMemcpy(vpts, d->voronoi_pts, size_t(vcnt) * 2 * sizeof(float), cudaMemcpyHostToDevice) != cudaSuccess) {
      free_all();
      return -21;
    }
  }
  dim3 blk(16, 16), grd((res + 15) / 16, (res + 15) / 16);
  cu_proctex_pattern<<<grd, blk>>>(alb, h, rgh, vpts, d->pattern_id, res, vcnt, d->scale, d->detail,
                                   float(d->seed) * 0.37f, float(d->seed) * 1.13f);
  cu_proctex_normal<<<grd, blk>>>(h, nrm, res);
  if (cudaGetLastError() != cudaSuccess || cudaDeviceSynchronize() != cudaSuccess) {
    free_all();
    return -22;
  }
  bool ok = (cudaMemcpy(out_alb, alb, b3, cudaMemcpyDeviceToHost) == cudaSuccess &&
             cudaMemcpy(out_h, h, b1, cudaMemcpyDeviceToHost) == cudaSuccess &&
             cudaMemcpy(out_rgh, rgh, b1, cudaMemcpyDeviceToHost) == cudaSuccess &&
             cudaMemcpy(out_nrm, nrm, b3, cudaMemcpyDeviceToHost) == cudaSuccess);
  free_all();
  return ok ? ANGELO_GPUSIM_BACKEND_CUDA : -23;
}

/* ==================== 5-7. CUDA MLS-MPM, XPBD STRANDS & RVO2 CROWD ==================== */

struct CuMpmP {
  int np, n, material_id;
  float dx, inv_dx, dt, p_vol, p_mass, mu0, lam0, hardening;
  float dp_alpha, yield_stress, bound_fric, domain_size;
  float dmin0, dmin1, dmin2, g0, g1, g2;
};

__device__ inline void cu_mpm_svd3x3(const float F[9], float U[9], float sig[3], float V[9]) {
  float S[9];
  for (int r = 0; r < 3; ++r)
    for (int c = 0; c < 3; ++c)
      S[r * 3 + c] = F[0 * 3 + r] * F[0 * 3 + c] + F[1 * 3 + r] * F[1 * 3 + c] + F[2 * 3 + r] * F[2 * 3 + c];
  for (int k = 0; k < 9; ++k) V[k] = (k % 4 == 0) ? 1.0f : 0.0f;
  const int p0[3] = {0, 0, 1}, q0[3] = {1, 2, 2};
  for (int sw = 0; sw < 6; ++sw) {
    for (int pi = 0; pi < 3; ++pi) {
      int p = p0[pi], q = q0[pi];
      float spq = S[p * 3 + q];
      if (fabsf(spq) < 1e-10f) continue;
      float tau = (S[q * 3 + q] - S[p * 3 + p]) / (2.0f * spq);
      float t = (tau >= 0.0f) ? (1.0f / (tau + sqrtf(1.0f + tau * tau)))
                              : (-1.0f / (-tau + sqrtf(1.0f + tau * tau)));
      float cs = 1.0f / sqrtf(1.0f + t * t), sn = t * cs;
      float spp = S[p * 3 + p], sqq = S[q * 3 + q];
      S[p * 3 + p] = cs * cs * spp - 2.0f * sn * cs * spq + sn * sn * sqq;
      S[q * 3 + q] = sn * sn * spp + 2.0f * sn * cs * spq + cs * cs * sqq;
      S[p * 3 + q] = S[q * 3 + p] = 0.0f;
      int k = 3 - p - q;
      float spk = S[p * 3 + k], sqk = S[q * 3 + k];
      S[p * 3 + k] = S[k * 3 + p] = cs * spk - sn * sqk;
      S[q * 3 + k] = S[k * 3 + q] = sn * spk + cs * sqk;
      for (int r = 0; r < 3; ++r) {
        float vp = V[r * 3 + p], vq = V[r * 3 + q];
        V[r * 3 + p] = cs * vp - sn * vq;
        V[r * 3 + q] = sn * vp + cs * vq;
      }
    }
  }
  float detV = V[0]*(V[4]*V[8]-V[5]*V[7]) - V[1]*(V[3]*V[8]-V[5]*V[6]) + V[2]*(V[3]*V[7]-V[4]*V[6]);
  if (detV < 0.0f) { V[2] = -V[2]; V[5] = -V[5]; V[8] = -V[8]; }
  float FV[9];
  for (int r = 0; r < 3; ++r)
    for (int c = 0; c < 3; ++c)
      FV[r * 3 + c] = F[r * 3 + 0] * V[0 * 3 + c] + F[r * 3 + 1] * V[1 * 3 + c] + F[r * 3 + 2] * V[2 * 3 + c];
  for (int c = 0; c < 3; ++c)
    sig[c] = sqrtf(fmaxf(1e-10f, FV[0 * 3 + c]*FV[0 * 3 + c] + FV[1 * 3 + c]*FV[1 * 3 + c] + FV[2 * 3 + c]*FV[2 * 3 + c]));
  /* Sort singular values descending (preserving det(V) = +1) so U[:,0], U[:,1] use largest modes */
  const int sp[3][2] = {{0, 1}, {1, 2}, {0, 1}};
  for (int k = 0; k < 3; ++k) {
    int a = sp[k][0], b = sp[k][1];
    if (sig[a] < sig[b]) {
      float ts = sig[a]; sig[a] = sig[b]; sig[b] = ts;
      for (int r = 0; r < 3; ++r) {
        float tv = V[r * 3 + a]; V[r * 3 + a] = V[r * 3 + b]; V[r * 3 + b] = -tv;
        float tf = FV[r * 3 + a]; FV[r * 3 + a] = FV[r * 3 + b]; FV[r * 3 + b] = -tf;
      }
    }
  }
  if (sig[0] <= 1e-5f) {
    U[0] = 1.0f; U[1] = 0.0f; U[2] = 0.0f;
    U[3] = 0.0f; U[4] = 1.0f; U[5] = 0.0f;
    U[6] = 0.0f; U[7] = 0.0f; U[8] = 1.0f;
  } else {
    float inv0 = 1.0f / sig[0];
    U[0] = FV[0] * inv0; U[3] = FV[3] * inv0; U[6] = FV[6] * inv0;
    float inv1 = 1.0f / fmaxf(1e-5f, sig[1]);
    U[1] = FV[1] * inv1; U[4] = FV[4] * inv1; U[7] = FV[7] * inv1;
    float d01 = U[0]*U[1] + U[3]*U[4] + U[6]*U[7];
    U[1] -= d01 * U[0]; U[4] -= d01 * U[3]; U[7] -= d01 * U[6];
    float n1 = sqrtf(U[1]*U[1] + U[4]*U[4] + U[7]*U[7]);
    if (n1 > 1e-6f) { U[1] /= n1; U[4] /= n1; U[7] /= n1; }
    else {
      float ax = (fabsf(U[0]) < 0.9f) ? 1.0f : 0.0f, ay = 1.0f - ax;
      U[1] = -U[6] * ay; U[4] = U[6] * ax; U[7] = U[0] * ay - U[3] * ax;
      float nn = sqrtf(U[1]*U[1] + U[4]*U[4] + U[7]*U[7]);
      if (nn > 1e-6f) { U[1] /= nn; U[4] /= nn; U[7] /= nn; }
    }
    U[2] = U[3]*U[7] - U[6]*U[4];
    U[5] = U[6]*U[1] - U[0]*U[7];
    U[8] = U[0]*U[4] - U[3]*U[1];
  }
  float detF = F[0]*(F[4]*F[8]-F[5]*F[7]) - F[1]*(F[3]*F[8]-F[5]*F[6]) + F[2]*(F[3]*F[7]-F[4]*F[6]);
  if (detF < 0.0f) sig[2] = -sig[2];
}

__global__ void cu_mpm_p2g(const float *pos, const float *vel, float *Fbuf, const float *Cbuf,
                           float *Jpbuf, float *pstrain, float *gm, float *gv, CuMpmP P)
{
  int p = blockIdx.x * blockDim.x + threadIdx.x;
  if (p >= P.np) return;
  int n = P.n;
  float xp0 = fminf(float(n) - 3.01f, fmaxf(2.0f, (pos[p * 3 + 0] - P.dmin0) * P.inv_dx));
  float xp1 = fminf(float(n) - 3.01f, fmaxf(2.0f, (pos[p * 3 + 1] - P.dmin1) * P.inv_dx));
  float xp2 = fminf(float(n) - 3.01f, fmaxf(2.0f, (pos[p * 3 + 2] - P.dmin2) * P.inv_dx));
  int bx0 = int(floorf(xp0 - 0.5f)), bx1 = int(floorf(xp1 - 0.5f)), bx2 = int(floorf(xp2 - 0.5f));
  float fx0 = xp0 - float(bx0), fx1 = xp1 - float(bx1), fx2 = xp2 - float(bx2);
  float wx[3] = {0.5f * (1.5f - fx0) * (1.5f - fx0), 0.75f - (fx0 - 1.0f) * (fx0 - 1.0f), 0.5f * (fx0 - 0.5f) * (fx0 - 0.5f)};
  float wy[3] = {0.5f * (1.5f - fx1) * (1.5f - fx1), 0.75f - (fx1 - 1.0f) * (fx1 - 1.0f), 0.5f * (fx1 - 0.5f) * (fx1 - 0.5f)};
  float wz[3] = {0.5f * (1.5f - fx2) * (1.5f - fx2), 0.75f - (fx2 - 1.0f) * (fx2 - 1.0f), 0.5f * (fx2 - 0.5f) * (fx2 - 0.5f)};

  float Fo[9], Cp[9], Fp[9], tau[9];
  for (int k = 0; k < 9; ++k) { Fo[k] = Fbuf[p * 9 + k]; Cp[k] = Cbuf[p * 9 + k]; }
  for (int r = 0; r < 3; ++r)
    for (int c = 0; c < 3; ++c) {
      float acc = 0.0f;
      for (int k = 0; k < 3; ++k) acc += (((r == k) ? 1.0f : 0.0f) + P.dt * Cp[r * 3 + k]) * Fo[k * 3 + c];
      Fp[r * 3 + c] = acc;
    }
  if (P.material_id == 3) {
    float Jv = fminf(2.0f, fmaxf(0.5f, Jpbuf[p] * (1.0f + P.dt * (Cp[0] + Cp[4] + Cp[8]))));
    Jpbuf[p] = Jv;
    float pres = fmaxf(0.0f, 0.25f * P.lam0 * (powf(Jv, -3.0f) - 1.0f));
    float visc = fmaxf(5.0f, P.mu0 * 0.08f);
    for (int r = 0; r < 3; ++r)
      for (int c = 0; c < 3; ++c)
        tau[r * 3 + c] = visc * (Cp[r * 3 + c] + Cp[c * 3 + r]) - ((r == c) ? pres : 0.0f);
    for (int k = 0; k < 9; ++k) Fp[k] = (k % 4 == 0) ? 1.0f : 0.0f;
  } else {
    float U[9], V[9], sig[3];
    cu_mpm_svd3x3(Fp, U, sig, V);
    for (int k = 0; k < 3; ++k) sig[k] = fminf(3.0f, fmaxf(0.15f, sig[k]));
    float hard = (P.material_id == 0) ? expf(fminf(3.5f, fmaxf(-1.5f, P.hardening * (1.0f - Jpbuf[p])))) : 1.0f;
    float mu = P.mu0 * hard, lam = P.lam0 * hard;
    if (P.material_id == 0) {
      float ratio = 1.0f;
      for (int k = 0; k < 3; ++k) {
        float sc = fminf(1.0f + 0.0075f, fmaxf(1.0f - 0.025f, sig[k]));
        ratio *= sig[k] / sc;
        pstrain[p] += fabsf(sig[k] - sc);
        sig[k] = sc;
      }
      Jpbuf[p] = fminf(2.5f, fmaxf(0.4f, Jpbuf[p] * ratio));
    } else if (P.material_id == 1) {
      float e0 = logf(sig[0]), e1 = logf(sig[1]), e2 = logf(sig[2]), tr = e0 + e1 + e2;
      if (tr > 0.0f) { pstrain[p] += tr; sig[0] = sig[1] = sig[2] = 1.0f; }
      else {
        float mn = tr / 3.0f, d0 = e0 - mn, d1 = e1 - mn, d2 = e2 - mn;
        float dn = sqrtf(d0 * d0 + d1 * d1 + d2 * d2);
        float dg = dn + ((3.0f * lam + 2.0f * mu) / fmaxf(1.0f, 2.0f * mu)) * P.dp_alpha * tr;
        if (dg > 0.0f && dn > 1e-6f) {
          float sc = fmaxf(0.0f, 1.0f - dg / dn);
          pstrain[p] += dg;
          sig[0] = expf(mn + d0 * sc); sig[1] = expf(mn + d1 * sc); sig[2] = expf(mn + d2 * sc);
        }
      }
    } else if (P.material_id == 2) {
      float e0 = logf(sig[0]), e1 = logf(sig[1]), e2 = logf(sig[2]), mn = (e0 + e1 + e2) / 3.0f;
      float d0 = e0 - mn, d1 = e1 - mn, d2 = e2 - mn;
      float dn = sqrtf(d0 * d0 + d1 * d1 + d2 * d2);
      float max_dn = fmaxf(0.01f, P.yield_stress / fmaxf(1.0f, 2.0f * mu));
      if (dn > max_dn && dn > 1e-6f) {
        float sc = max_dn / dn;
        pstrain[p] += (dn - max_dn);
        sig[0] = expf(mn + d0 * sc); sig[1] = expf(mn + d1 * sc); sig[2] = expf(mn + d2 * sc);
      }
    }
    for (int r = 0; r < 3; ++r)
      for (int c = 0; c < 3; ++c)
        Fp[r * 3 + c] = U[r * 3 + 0] * sig[0] * V[c * 3 + 0] + U[r * 3 + 1] * sig[1] * V[c * 3 + 1] + U[r * 3 + 2] * sig[2] * V[c * 3 + 2];
    float B[9];
    for (int r = 0; r < 3; ++r)
      for (int c = 0; c < 3; ++c)
        B[r * 3 + c] = Fp[r * 3 + 0] * Fp[c * 3 + 0] + Fp[r * 3 + 1] * Fp[c * 3 + 1] + Fp[r * 3 + 2] * Fp[c * 3 + 2];
    float vt = lam * logf(fminf(4.0f, fmaxf(0.15f, sig[0] * sig[1] * sig[2])));
    for (int r = 0; r < 3; ++r)
      for (int c = 0; c < 3; ++c)
        tau[r * 3 + c] = mu * (B[r * 3 + c] - (r == c ? 1.0f : 0.0f)) + (r == c ? vt : 0.0f);
  }
  for (int k = 0; k < 9; ++k) Fbuf[p * 9 + k] = Fp[k];
  float sk = -P.dt * P.p_vol * 4.0f * P.inv_dx * P.inv_dx, aff[9];
  for (int k = 0; k < 9; ++k) aff[k] = sk * tau[k] + P.p_mass * Cp[k];
  float vx = vel[p * 3 + 0], vy = vel[p * 3 + 1], vz = vel[p * 3 + 2];
  for (int oz = 0; oz < 3; ++oz) {
    int gz = bx2 + oz; if (gz < 0 || gz >= n) continue;
    float dz_m = (float(oz) - fx2) * P.dx;
    for (int oy = 0; oy < 3; ++oy) {
      int gy = bx1 + oy; if (gy < 0 || gy >= n) continue;
      float wyz = wy[oy] * wz[oz], dy_m = (float(oy) - fx1) * P.dx;
      for (int ox = 0; ox < 3; ++ox) {
        int gx = bx0 + ox; if (gx < 0 || gx >= n) continue;
        float wt = wx[ox] * wyz, dx_m = (float(ox) - fx0) * P.dx;
        int idx = (gz * n + gy) * n + gx;
        atomicAdd(&gm[idx], wt * P.p_mass);
        atomicAdd(&gv[idx * 3 + 0], wt * (P.p_mass * vx + aff[0] * dx_m + aff[1] * dy_m + aff[2] * dz_m));
        atomicAdd(&gv[idx * 3 + 1], wt * (P.p_mass * vy + aff[3] * dx_m + aff[4] * dy_m + aff[5] * dz_m));
        atomicAdd(&gv[idx * 3 + 2], wt * (P.p_mass * vz + aff[6] * dx_m + aff[7] * dy_m + aff[8] * dz_m));
      }
    }
  }
}

__global__ void cu_mpm_grid_op(const float *gm, float *gv, CuMpmP P)
{
  int idx = blockIdx.x * blockDim.x + threadIdx.x;
  int n = P.n, n3 = n * n * n;
  if (idx >= n3) return;
  float m = gm[idx];
  if (m <= 1e-12f) { gv[idx * 3 + 0] = gv[idx * 3 + 1] = gv[idx * 3 + 2] = 0.0f; return; }
  int gz = idx / (n * n), rem = idx - gz * n * n, gy = rem / n, gx = rem - gy * n;
  float vx = gv[idx * 3 + 0] / m + P.dt * P.g0;
  float vy = gv[idx * 3 + 1] / m + P.dt * P.g1;
  float vz = gv[idx * 3 + 2] / m + P.dt * P.g2;
  float bf = 1.0f - P.bound_fric;
  if (gx < 2 && vx < 0.0f) { vx = 0.0f; vy *= bf; vz *= bf; }
  if (gx > n - 3 && vx > 0.0f) { vx = 0.0f; vy *= bf; vz *= bf; }
  if (gy < 2 && vy < 0.0f) { vy = 0.0f; vx *= bf; vz *= bf; }
  if (gy > n - 3 && vy > 0.0f) { vy = 0.0f; vx *= bf; vz *= bf; }
  if (gz < 2 && vz < 0.0f) { vz = 0.0f; vx *= bf; vy *= bf; }
  if (gz > n - 3 && vz > 0.0f) { vz = 0.0f; vx *= bf; vy *= bf; }
  gv[idx * 3 + 0] = fminf(20.0f, fmaxf(-20.0f, vx));
  gv[idx * 3 + 1] = fminf(20.0f, fmaxf(-20.0f, vy));
  gv[idx * 3 + 2] = fminf(20.0f, fmaxf(-20.0f, vz));
}

__global__ void cu_mpm_g2p(float *pos, float *vel, float *Cbuf, const float *gv, CuMpmP P)
{
  int p = blockIdx.x * blockDim.x + threadIdx.x;
  if (p >= P.np) return;
  int n = P.n;
  float xp0 = fminf(float(n) - 3.01f, fmaxf(2.0f, (pos[p * 3 + 0] - P.dmin0) * P.inv_dx));
  float xp1 = fminf(float(n) - 3.01f, fmaxf(2.0f, (pos[p * 3 + 1] - P.dmin1) * P.inv_dx));
  float xp2 = fminf(float(n) - 3.01f, fmaxf(2.0f, (pos[p * 3 + 2] - P.dmin2) * P.inv_dx));
  int bx0 = int(floorf(xp0 - 0.5f)), bx1 = int(floorf(xp1 - 0.5f)), bx2 = int(floorf(xp2 - 0.5f));
  float fx0 = xp0 - float(bx0), fx1 = xp1 - float(bx1), fx2 = xp2 - float(bx2);
  float wx[3] = {0.5f * (1.5f - fx0) * (1.5f - fx0), 0.75f - (fx0 - 1.0f) * (fx0 - 1.0f), 0.5f * (fx0 - 0.5f) * (fx0 - 0.5f)};
  float wy[3] = {0.5f * (1.5f - fx1) * (1.5f - fx1), 0.75f - (fx1 - 1.0f) * (fx1 - 1.0f), 0.5f * (fx1 - 0.5f) * (fx1 - 0.5f)};
  float wz[3] = {0.5f * (1.5f - fx2) * (1.5f - fx2), 0.75f - (fx2 - 1.0f) * (fx2 - 1.0f), 0.5f * (fx2 - 0.5f) * (fx2 - 0.5f)};
  float nv0 = 0.0f, nv1 = 0.0f, nv2 = 0.0f, nC[9] = {0}, ak = 4.0f * P.inv_dx * P.inv_dx;
  for (int oz = 0; oz < 3; ++oz) {
    int gz = bx2 + oz; if (gz < 0 || gz >= n) continue;
    float dz_m = (float(oz) - fx2) * P.dx;
    for (int oy = 0; oy < 3; ++oy) {
      int gy = bx1 + oy; if (gy < 0 || gy >= n) continue;
      float wyz = wy[oy] * wz[oz], dy_m = (float(oy) - fx1) * P.dx;
      for (int ox = 0; ox < 3; ++ox) {
        int gx = bx0 + ox; if (gx < 0 || gx >= n) continue;
        float wt = wx[ox] * wyz, dx_m = (float(ox) - fx0) * P.dx;
        int idx = (gz * n + gy) * n + gx;
        float gvx = gv[idx * 3 + 0], gvy = gv[idx * 3 + 1], gvz = gv[idx * 3 + 2];
        nv0 += wt * gvx; nv1 += wt * gvy; nv2 += wt * gvz;
        float k = wt * ak;
        nC[0] += k * gvx * dx_m; nC[1] += k * gvx * dy_m; nC[2] += k * gvx * dz_m;
        nC[3] += k * gvy * dx_m; nC[4] += k * gvy * dy_m; nC[5] += k * gvy * dz_m;
        nC[6] += k * gvz * dx_m; nC[7] += k * gvz * dy_m; nC[8] += k * gvz * dz_m;
      }
    }
  }
  vel[p * 3 + 0] = nv0; vel[p * 3 + 1] = nv1; vel[p * 3 + 2] = nv2;
  for (int k = 0; k < 9; ++k) Cbuf[p * 9 + k] = nC[k];
  pos[p * 3 + 0] = fminf(P.dmin0 + P.domain_size - 2.01f * P.dx, fmaxf(P.dmin0 + 2.0f * P.dx, pos[p * 3 + 0] + P.dt * nv0));
  pos[p * 3 + 1] = fminf(P.dmin1 + P.domain_size - 2.01f * P.dx, fmaxf(P.dmin1 + 2.0f * P.dx, pos[p * 3 + 1] + P.dt * nv1));
  pos[p * 3 + 2] = fminf(P.dmin2 + P.domain_size - 2.01f * P.dx, fmaxf(P.dmin2 + 2.0f * P.dx, pos[p * 3 + 2] + P.dt * nv2));
}

/* Global-memory ping-pong avoids 3 KB/thread local-memory register spill on CUDA/HIP. */
__global__ void cu_xpbd_strand_substep(float *pos, float *vel, float *old_pos,
                                       const float *rest_lens, const float *spheres,
                                       int ns, int np, int iters, int nsph, float dt, float inv_dt, float damp,
                                       float alpha_s, float alpha_b, float floor_z,
                                       float gx, float gy, float gz, float wx, float wy, float wz)
{
  int s = blockIdx.x * blockDim.x + threadIdx.x;
  if (s >= ns) return;
  int base = s * np * 3, rbase = s * (np - 1);
  for (int i = 0; i < np; ++i) {
    float x = pos[base + i * 3 + 0];
    float y = pos[base + i * 3 + 1];
    float z = pos[base + i * 3 + 2];
    old_pos[base + i * 3 + 0] = x;
    old_pos[base + i * 3 + 1] = y;
    old_pos[base + i * 3 + 2] = z;
    if (i > 0) {
      float vx = (vel[base + i * 3 + 0] + (gx + wx) * dt) * damp;
      float vy = (vel[base + i * 3 + 1] + (gy + wy) * dt) * damp;
      float vz = (vel[base + i * 3 + 2] + (gz + wz) * dt) * damp;
      pos[base + i * 3 + 0] = x + vx * dt;
      pos[base + i * 3 + 1] = y + vy * dt;
      pos[base + i * 3 + 2] = z + vz * dt;
    }
  }
  for (int it = 0; it < iters; ++it) {
    for (int i = 0; i < np - 1; ++i) {
      float w0 = (i == 0) ? 0.0f : 1.0f;
      int i0 = base + i * 3, i1 = base + (i + 1) * 3;
      float dx = pos[i1] - pos[i0], dy = pos[i1 + 1] - pos[i0 + 1], dz = pos[i1 + 2] - pos[i0 + 2];
      float len = sqrtf(dx * dx + dy * dy + dz * dz);
      if (len > 1e-6f) {
        float err = (len - rest_lens[rbase + i]) / ((w0 + 1.0f + alpha_s) * len);
        pos[i0] += w0 * err * dx; pos[i0 + 1] += w0 * err * dy; pos[i0 + 2] += w0 * err * dz;
        pos[i1] -= err * dx; pos[i1 + 1] -= err * dy; pos[i1 + 2] -= err * dz;
      }
    }
    for (int i = 0; i < np - 2; ++i) {
      float w0 = (i == 0) ? 0.0f : 1.0f;
      int i0 = base + i * 3, i2 = base + (i + 2) * 3;
      float rest2 = rest_lens[rbase + i] + rest_lens[rbase + i + 1];
      float dx = pos[i2] - pos[i0], dy = pos[i2 + 1] - pos[i0 + 1], dz = pos[i2 + 2] - pos[i0 + 2];
      float len = sqrtf(dx * dx + dy * dy + dz * dz);
      if (len > 1e-6f && len < rest2) {
        float err = (len - rest2) / ((w0 + 1.0f + alpha_b) * len);
        pos[i0] += w0 * err * dx; pos[i0 + 1] += w0 * err * dy; pos[i0 + 2] += w0 * err * dz;
        pos[i2] -= err * dx; pos[i2 + 1] -= err * dy; pos[i2 + 2] -= err * dz;
      }
    }
    for (int i = 1; i < np; ++i) {
      int ii = base + i * 3;
      if (pos[ii + 2] < floor_z) pos[ii + 2] = floor_z;
      for (int k = 0; k < nsph; ++k) {
        float cx = spheres[k * 4 + 0], cy = spheres[k * 4 + 1], cz = spheres[k * 4 + 2], cr = spheres[k * 4 + 3];
        float rx = pos[ii] - cx, ry = pos[ii + 1] - cy, rz = pos[ii + 2] - cz;
        float d = sqrtf(rx * rx + ry * ry + rz * rz);
        if (d < cr && d > 1e-6f) {
          float sc = cr / d;
          pos[ii] = cx + rx * sc; pos[ii + 1] = cy + ry * sc; pos[ii + 2] = cz + rz * sc;
        }
      }
    }
  }
  for (int i = 1; i < np; ++i) {
    int ii = base + i * 3;
    vel[ii + 0] = fminf(25.0f, fmaxf(-25.0f, (pos[ii + 0] - old_pos[ii + 0]) * inv_dt));
    vel[ii + 1] = fminf(25.0f, fmaxf(-25.0f, (pos[ii + 1] - old_pos[ii + 1]) * inv_dt));
    vel[ii + 2] = fminf(25.0f, fmaxf(-25.0f, (pos[ii + 2] - old_pos[ii + 2]) * inv_dt));
  }
}

__global__ void cu_crowd_rvo_step(const float *pos_in, const float *vel_in, const float *goals, const float *obs,
                                  float *pos_out, float *vel_out, float *traj_out, int32_t *viol_cnt,
                                  int na, int no, int fidx, int write_traj, float dt, float radius,
                                  float max_speed, float neighbor_dist, float time_horizon)
{
  int i = blockIdx.x * blockDim.x + threadIdx.x;
  if (i >= na) return;
  float px = pos_in[i * 2 + 0], py = pos_in[i * 2 + 1];
  float vx = vel_in[i * 2 + 0], vy = vel_in[i * 2 + 1];
  float gx = goals[i * 2 + 0] - px, gy = goals[i * 2 + 1] - py, gd = sqrtf(gx * gx + gy * gy);
  float pvx = (gd > 1e-4f) ? (gx / gd) * fminf(max_speed, gd / fmaxf(0.05f, dt)) : 0.0f;
  float pvy = (gd > 1e-4f) ? (gy / gd) * fminf(max_speed, gd / fmaxf(0.05f, dt)) : 0.0f;
  float avx = pvx, avy = pvy, nd2 = neighbor_dist * neighbor_dist, r2_min = (2.0f * radius) * (2.0f * radius);
  float inv_tau = 1.0f / fmaxf(0.05f, time_horizon), comb_r = 2.0f * radius * 1.12f;
  for (int j = 0; j < na; ++j) {
    if (j == i) continue;
    float rx = pos_in[j * 2 + 0] - px, ry = pos_in[j * 2 + 1] - py, d2 = rx * rx + ry * ry;
    if (d2 > nd2) continue;
    if (d2 < 1e-9f) {
      if (i < j) atomicAdd(viol_cnt, 1);
      float ang = float((i * 131 + j * 17) & 255) * (2.0f * kPi / 256.0f);
      avx -= cosf(ang) * comb_r * inv_tau; avy -= sinf(ang) * comb_r * inv_tau;
      continue;
    }
    float dist = sqrtf(d2);
    if (d2 < r2_min * 0.85f && i < j) atomicAdd(viol_cnt, 1);
    float rvx = vx - vel_in[j * 2 + 0], rvy = vy - vel_in[j * 2 + 1], nx = rx / dist, ny = ry / dist;
    float app = rvx * nx + rvy * ny;
    if (dist < comb_r) { float push = (comb_r - dist) * inv_tau * 1.4f; avx -= nx * push; avy -= ny * push; }
    else if (app > 0.0f) {
      float ttc = (dist - comb_r) / fmaxf(1e-4f, app);
      if (ttc < time_horizon) {
        float w = 0.5f * (time_horizon - ttc) * inv_tau * max_speed;
        avx += (-nx * 0.7f - ny * 0.7f) * w; avy += (-ny * 0.7f + nx * 0.7f) * w;
      }
    }
  }
  for (int k = 0; k < no; ++k) {
    float ox = obs[k * 3 + 0] - px, oy = obs[k * 3 + 1] - py, orad = obs[k * 3 + 2] + radius * 1.15f;
    float dist = sqrtf(ox * ox + oy * oy);
    if (dist < orad + radius && dist > 1e-5f) {
      float nx = ox / dist, ny = oy / dist, push = fmaxf(0.0f, orad + radius - dist) * inv_tau * 2.0f;
      avx += (-nx * 0.85f - ny * 0.52f) * push; avy += (-ny * 0.85f + nx * 0.52f) * push;
    }
  }
  float nvx = vx * 0.35f + avx * 0.65f, nvy = vy * 0.35f + avy * 0.65f, sp = sqrtf(nvx * nvx + nvy * nvy);
  if (sp > max_speed && sp > 1e-6f) { nvx *= max_speed / sp; nvy *= max_speed / sp; }
  float npx = px + nvx * dt, npy = py + nvy * dt;
  vel_out[i * 2 + 0] = nvx; vel_out[i * 2 + 1] = nvy;
  pos_out[i * 2 + 0] = npx; pos_out[i * 2 + 1] = npy;
  if (write_traj != 0) { traj_out[(fidx * na + i) * 2 + 0] = npx; traj_out[(fidx * na + i) * 2 + 1] = npy; }
}

int32_t angelo_gpu_sim_cuda_mpm(const AngeloMpmDesc *d, float *inout_pos, float *inout_vel, float *out_pstrain)
{
  const int np = d->particle_count, n = d->grid_res, n3 = n * n * n;
  const float dx = d->domain_size_m / float(n), p_vol = (dx * 0.5f) * (dx * 0.5f) * (dx * 0.5f);
  const float p_rho = (d->material_id == 0) ? 400.0f : (d->material_id == 1) ? 1600.0f :
                      (d->material_id == 2) ? 1450.0f : (d->material_id == 3) ? 1050.0f : 1000.0f;
  const float E0 = std::max(100.0f, d->youngs_modulus), nu = std::max(0.05f, std::min(0.48f, d->poissons_ratio));
  const float mu0 = E0 / (2.0f * (1.0f + nu)), lam0 = E0 * nu / ((1.0f + nu) * (1.0f - 2.0f * nu));
  const float c_wave = std::sqrt((lam0 + 2.0f * mu0) / p_rho);
  const int cfl_sub = int(std::ceil(d->dt * c_wave / std::max(1e-4f, 0.45f * dx)));
  const int eff_sub = std::min(48, std::max(d->substeps, cfl_sub));
  const float phi = std::max(1.0f, std::min(80.0f, d->friction_angle_deg)) * (kPi / 180.0f);
  CuMpmP P{np, n, d->material_id, dx, 1.0f / dx, d->dt / float(eff_sub), p_vol, p_vol * p_rho,
           mu0, lam0, d->hardening,
           std::sqrt(2.0f / 3.0f) * (2.0f * std::sin(phi)) / std::max(0.1f, 3.0f - std::sin(phi)),
           d->yield_stress, (d->material_id == 3) ? 0.05f : 0.45f, d->domain_size_m,
           d->domain_min[0], d->domain_min[1], d->domain_min[2], d->gravity[0], d->gravity[1], d->gravity[2]};
  float *pos = nullptr, *vel = nullptr, *F = nullptr, *C = nullptr, *Jp = nullptr, *ps = nullptr, *gm = nullptr, *gv = nullptr;
  auto free_all = [&]() { for (float *p : {pos, vel, F, C, Jp, ps, gm, gv}) if (p) cudaFree(p); };
  std::vector<float> hF(size_t(np) * 9, 0.0f), hJp(size_t(np), 1.0f);
  for (int i = 0; i < np; ++i) hF[i * 9 + 0] = hF[i * 9 + 4] = hF[i * 9 + 8] = 1.0f;
  if (cudaMalloc(&pos, size_t(np) * 3 * sizeof(float)) != cudaSuccess ||
      cudaMalloc(&vel, size_t(np) * 3 * sizeof(float)) != cudaSuccess ||
      cudaMalloc(&F, size_t(np) * 9 * sizeof(float)) != cudaSuccess ||
      cudaMalloc(&C, size_t(np) * 9 * sizeof(float)) != cudaSuccess ||
      cudaMalloc(&Jp, size_t(np) * sizeof(float)) != cudaSuccess ||
      cudaMalloc(&ps, size_t(np) * sizeof(float)) != cudaSuccess ||
      cudaMalloc(&gm, size_t(n3) * sizeof(float)) != cudaSuccess ||
      cudaMalloc(&gv, size_t(n3) * 3 * sizeof(float)) != cudaSuccess) { free_all(); return -21; }
  if (cudaMemcpy(pos, inout_pos, size_t(np) * 3 * sizeof(float), cudaMemcpyHostToDevice) != cudaSuccess ||
      cudaMemcpy(vel, inout_vel, size_t(np) * 3 * sizeof(float), cudaMemcpyHostToDevice) != cudaSuccess ||
      cudaMemcpy(F, hF.data(), size_t(np) * 9 * sizeof(float), cudaMemcpyHostToDevice) != cudaSuccess ||
      cudaMemset(C, 0, size_t(np) * 9 * sizeof(float)) != cudaSuccess ||
      cudaMemcpy(Jp, hJp.data(), size_t(np) * sizeof(float), cudaMemcpyHostToDevice) != cudaSuccess ||
      cudaMemset(ps, 0, size_t(np) * sizeof(float)) != cudaSuccess) { free_all(); return -21; }
  for (int s = 0; s < d->frames * eff_sub; ++s) {
    if (cudaMemset(gm, 0, size_t(n3) * sizeof(float)) != cudaSuccess ||
        cudaMemset(gv, 0, size_t(n3) * 3 * sizeof(float)) != cudaSuccess) { free_all(); return -22; }
    cu_mpm_p2g<<<(np + 255) / 256, 256>>>(pos, vel, F, C, Jp, ps, gm, gv, P);
    cu_mpm_grid_op<<<(n3 + 255) / 256, 256>>>(gm, gv, P);
    cu_mpm_g2p<<<(np + 255) / 256, 256>>>(pos, vel, C, gv, P);
  }
  if (cudaGetLastError() != cudaSuccess || cudaDeviceSynchronize() != cudaSuccess) { free_all(); return -22; }
  bool ok = (cudaMemcpy(inout_pos, pos, size_t(np) * 3 * sizeof(float), cudaMemcpyDeviceToHost) == cudaSuccess &&
             cudaMemcpy(inout_vel, vel, size_t(np) * 3 * sizeof(float), cudaMemcpyDeviceToHost) == cudaSuccess &&
             (!out_pstrain || cudaMemcpy(out_pstrain, ps, size_t(np) * sizeof(float), cudaMemcpyDeviceToHost) == cudaSuccess));
  free_all();
  return ok ? ANGELO_GPUSIM_BACKEND_CUDA : -23;
}

int32_t angelo_gpu_sim_cuda_xpbd_strands(const AngeloXpbdStrandsDesc *d, float *inout_pos, float *inout_vel,
                                         const float *rest_lens, const float *spheres, int32_t nsph)
{
  if (!d || d->pts_per_strand < 2 || d->pts_per_strand > 128) return -1;
  const size_t bp = size_t(d->num_strands) * size_t(d->pts_per_strand) * 3 * sizeof(float);
  const size_t br = size_t(d->num_strands) * size_t(d->pts_per_strand - 1) * sizeof(float);
  float *pos = nullptr, *vel = nullptr, *old_pos = nullptr, *rl = nullptr, *sph = nullptr;
  auto free_all = [&]() { for (float *p : {pos, vel, old_pos, rl, sph}) if (p) cudaFree(p); };
  if (cudaMalloc(&pos, bp) != cudaSuccess || cudaMalloc(&vel, bp) != cudaSuccess ||
      cudaMalloc(&old_pos, bp) != cudaSuccess || cudaMalloc(&rl, br) != cudaSuccess) {
    free_all(); return -21;
  }
  if (cudaMemcpy(pos, inout_pos, bp, cudaMemcpyHostToDevice) != cudaSuccess ||
      cudaMemcpy(vel, inout_vel, bp, cudaMemcpyHostToDevice) != cudaSuccess ||
      cudaMemcpy(rl, rest_lens, br, cudaMemcpyHostToDevice) != cudaSuccess) {
    free_all(); return -21;
  }
  int ns_c = (spheres && nsph > 0) ? nsph : 0;
  if (ns_c > 0) {
    if (cudaMalloc(&sph, size_t(ns_c) * 4 * sizeof(float)) != cudaSuccess ||
        cudaMemcpy(sph, spheres, size_t(ns_c) * 4 * sizeof(float), cudaMemcpyHostToDevice) != cudaSuccess) {
      free_all(); return -21;
    }
  }
  const float sdt = d->dt / float(d->substeps), inv_dt = 1.0f / std::max(1e-6f, sdt);
  const float damp = std::exp(-std::max(0.0f, d->damping) * sdt);
  const float as = d->compliance_stretch / (sdt * sdt), ab = d->compliance_bend / (sdt * sdt);
  for (int s = 0; s < d->frames * d->substeps; ++s) {
    cu_xpbd_strand_substep<<<(d->num_strands + 127) / 128, 128>>>(
        pos, vel, old_pos, rl, sph, d->num_strands, d->pts_per_strand, d->iters, ns_c, sdt, inv_dt, damp, as, ab, d->floor_z,
        d->gravity[0], d->gravity[1], d->gravity[2], d->wind[0], d->wind[1], d->wind[2]);
  }
  if (cudaGetLastError() != cudaSuccess || cudaDeviceSynchronize() != cudaSuccess) { free_all(); return -22; }
  bool ok = (cudaMemcpy(inout_pos, pos, bp, cudaMemcpyDeviceToHost) == cudaSuccess &&
             cudaMemcpy(inout_vel, vel, bp, cudaMemcpyDeviceToHost) == cudaSuccess);
  free_all();
  return ok ? ANGELO_GPUSIM_BACKEND_CUDA : -23;
}

int32_t angelo_gpu_sim_cuda_crowd_rvo(const AngeloCrowdRvoDesc *d, float *inout_pos, float *inout_vel,
                                      const float *goals, const float *obs, float *out_traj, int32_t *out_viol)
{
  const int na = d->agent_count, no = (obs && d->obstacle_count > 0) ? d->obstacle_count : 0;
  const size_t ba = size_t(na) * 2 * sizeof(float);
  const size_t bt = out_traj ? (size_t(d->frames) * size_t(na) * 2 * sizeof(float)) : 16;
  float *p0 = nullptr, *v0 = nullptr, *p1 = nullptr, *v1 = nullptr, *g = nullptr, *o = nullptr, *tr = nullptr;
  int32_t *vc = nullptr;
  auto free_all = [&]() {
    for (float *p : {p0, v0, p1, v1, g, o, tr}) if (p) cudaFree(p);
    if (vc) cudaFree(vc);
  };
  if (cudaMalloc(&p0, ba) != cudaSuccess || cudaMalloc(&v0, ba) != cudaSuccess ||
      cudaMalloc(&p1, ba) != cudaSuccess || cudaMalloc(&v1, ba) != cudaSuccess ||
      cudaMalloc(&g, ba) != cudaSuccess || cudaMalloc(&tr, bt) != cudaSuccess ||
      cudaMalloc(&vc, sizeof(int32_t)) != cudaSuccess) { free_all(); return -21; }
  if (cudaMemcpy(p0, inout_pos, ba, cudaMemcpyHostToDevice) != cudaSuccess ||
      cudaMemcpy(v0, inout_vel, ba, cudaMemcpyHostToDevice) != cudaSuccess ||
      cudaMemcpy(g, goals, ba, cudaMemcpyHostToDevice) != cudaSuccess ||
      cudaMemset(vc, 0, sizeof(int32_t)) != cudaSuccess) { free_all(); return -21; }
  if (no > 0) {
    if (cudaMalloc(&o, size_t(no) * 3 * sizeof(float)) != cudaSuccess ||
        cudaMemcpy(o, obs, size_t(no) * 3 * sizeof(float), cudaMemcpyHostToDevice) != cudaSuccess) {
      free_all(); return -21;
    }
  }
  for (int f = 0; f < d->frames; ++f) {
    cu_crowd_rvo_step<<<(na + 127) / 128, 128>>>(p0, v0, g, o, p1, v1, tr, vc, na, no, f, out_traj ? 1 : 0,
                                                  d->dt, d->radius, d->max_speed, d->neighbor_dist, d->time_horizon);
    std::swap(p0, p1); std::swap(v0, v1);
  }
  if (cudaGetLastError() != cudaSuccess || cudaDeviceSynchronize() != cudaSuccess) { free_all(); return -22; }
  bool ok = (cudaMemcpy(inout_pos, p0, ba, cudaMemcpyDeviceToHost) == cudaSuccess &&
             cudaMemcpy(inout_vel, v0, ba, cudaMemcpyDeviceToHost) == cudaSuccess &&
             (!out_traj || cudaMemcpy(out_traj, tr, bt, cudaMemcpyDeviceToHost) == cudaSuccess) &&
             (!out_viol || cudaMemcpy(out_viol, vc, sizeof(int32_t), cudaMemcpyDeviceToHost) == cudaSuccess));
  free_all();
  return ok ? ANGELO_GPUSIM_BACKEND_CUDA : -23;
}

/* ==================== v3.1.0 CUDA KERNELS (GEODESIC, RETOPO, UV PACK, PROC DAG) ==================== */

__global__ void cu_geodesic_relax(const uint8_t *solid, const float *dist_in, float *dist_out,
                                  uint32_t *changed, int n, float vs)
{
  int x = blockIdx.x * blockDim.x + threadIdx.x;
  int y = blockIdx.y * blockDim.y + threadIdx.y;
  int z = blockIdx.z * blockDim.z + threadIdx.z;
  if (x >= n || y >= n || z >= n) return;
  int n2 = n * n;
  int idx = z * n2 + y * n + x;
  float best = dist_in[idx];
  if (!solid[idx]) { dist_out[idx] = best; return; }
  float orig = best;
  for (int dz = -1; dz <= 1; ++dz) {
    int nz = z + dz; if (nz < 0 || nz >= n) continue;
    for (int dy = -1; dy <= 1; ++dy) {
      int ny = y + dy; if (ny < 0 || ny >= n) continue;
      for (int dx = -1; dx <= 1; ++dx) {
        if (!dx && !dy && !dz) continue;
        int nx = x + dx; if (nx < 0 || nx >= n) continue;
        int nidx = nz * n2 + ny * n + nx;
        if (!solid[nidx]) continue;
        int manh = abs(dx) + abs(dy) + abs(dz);
        if (manh > 1) {
          bool bridge = (dx && solid[z * n2 + y * n + nx]) ||
                        (dy && solid[z * n2 + ny * n + x]) ||
                        (dz && solid[nz * n2 + y * n + x]);
          if (!bridge) continue;
        }
        float step = (manh == 1) ? vs : ((manh == 2) ? (vs * 1.41421356f) : (vs * 1.73205081f));
        float cand = dist_in[nidx] + step;
        if (cand < best) best = cand;
      }
    }
  }
  dist_out[idx] = best;
  if (best + 1e-6f < orig && *changed == 0u) atomicExch(changed, 1u);
}

__global__ void cu_retopo_smooth_orient(const int32_t *csr_row, const int32_t *csr_nbr,
                                        const int32_t *color_verts, const float *normals,
                                        const uint8_t *fixed_mask, float *orient,
                                        int nv, int c0, int cnt, float damp)
{
  int tid = blockIdx.x * blockDim.x + threadIdx.x;
  if (tid >= cnt) return;
  int v = color_verts[c0 + tid];
  if (v < 0 || v >= nv || (fixed_mask && fixed_mask[v])) return;
  int r0 = csr_row[v], r1 = csr_row[v + 1];
  if (r1 <= r0) return;
  float nx = normals[v * 3], ny = normals[v * 3 + 1], nz = normals[v * 3 + 2];
  float rx = orient[v * 3], ry = orient[v * 3 + 1], rz = orient[v * 3 + 2];
  float ax = rx * (1.0f - damp), ay = ry * (1.0f - damp), az = rz * (1.0f - damp);
  float wn = damp / float(r1 - r0);
  for (int e = r0; e < r1; ++e) {
    int nb = csr_nbr[e];
    float ox = orient[nb * 3], oy = orient[nb * 3 + 1], oz = orient[nb * 3 + 2];
    float dn = ox * nx + oy * ny + oz * nz;
    float c0x = ox - nx * dn, c0y = oy - ny * dn, c0z = oz - nz * dn;
    float l0 = sqrtf(c0x * c0x + c0y * c0y + c0z * c0z);
    if (l0 > 1e-7f) { c0x /= l0; c0y /= l0; c0z /= l0; } else { c0x = rx; c0y = ry; c0z = rz; }
    float c1x = ny * c0z - nz * c0y, c1y = nz * c0x - nx * c0z, c1z = nx * c0y - ny * c0x;
    float d0 = rx * c0x + ry * c0y + rz * c0z;
    float d1 = rx * c1x + ry * c1y + rz * c1z;
    if (fabsf(d0) >= fabsf(d1)) {
      float s = (d0 >= 0.0f) ? wn : -wn;
      ax += c0x * s; ay += c0y * s; az += c0z * s;
    } else {
      float s = (d1 >= 0.0f) ? wn : -wn;
      ax += c1x * s; ay += c1y * s; az += c1z * s;
    }
  }
  float dn = ax * nx + ay * ny + az * nz;
  ax -= nx * dn; ay -= ny * dn; az -= nz * dn;
  float len = sqrtf(ax * ax + ay * ay + az * az);
  if (len > 1e-7f) { orient[v * 3] = ax / len; orient[v * 3 + 1] = ay / len; orient[v * 3 + 2] = az / len; }
}

__global__ void cu_retopo_smooth_pos(const int32_t *csr_row, const int32_t *csr_nbr,
                                     const int32_t *color_verts, const float *normals,
                                     const uint8_t *fixed_mask, const float *orient, float *pos,
                                     int nv, int c0, int cnt, float sc, float isc, float damp)
{
  int tid = blockIdx.x * blockDim.x + threadIdx.x;
  if (tid >= cnt) return;
  int v = color_verts[c0 + tid];
  if (v < 0 || v >= nv || (fixed_mask && fixed_mask[v])) return;
  int r0 = csr_row[v], r1 = csr_row[v + 1];
  if (r1 <= r0) return;
  float nx = normals[v * 3], ny = normals[v * 3 + 1], nz = normals[v * 3 + 2];
  float ox = orient[v * 3], oy = orient[v * 3 + 1], oz = orient[v * 3 + 2];
  float tx = ny * oz - nz * oy, ty = nz * ox - nx * oz, tz = nx * oy - ny * ox;
  float px = pos[v * 3], py = pos[v * 3 + 1], pz = pos[v * 3 + 2];
  float ax = 0.0f, ay = 0.0f, az = 0.0f;
  for (int e = r0; e < r1; ++e) {
    int nb = csr_nbr[e];
    float pnx = pos[nb * 3], pny = pos[nb * 3 + 1], pnz = pos[nb * 3 + 2];
    float dx = px - pnx, dy = py - pny, dz = pz - pnz;
    float ku = rintf((dx * ox + dy * oy + dz * oz) * isc);
    float kv = rintf((dx * tx + dy * ty + dz * tz) * isc);
    ax += pnx + (ku * ox + kv * tx) * sc;
    ay += pny + (ku * oy + kv * ty) * sc;
    az += pnz + (ku * oz + kv * tz) * sc;
  }
  float inv_u = 1.0f / float(r1 - r0);
  float ddx = (ax * inv_u - px) * damp, ddy = (ay * inv_u - py) * damp, ddz = (az * inv_u - pz) * damp;
  float dn = ddx * nx + ddy * ny + ddz * nz;
  pos[v * 3] = px + ddx - nx * dn;
  pos[v * 3 + 1] = py + ddy - ny * dn;
  pos[v * 3 + 2] = pz + ddz - nz * dn;
}

__global__ void cu_uv_pack_scan(const uint32_t *canvas, const uint32_t *bm, uint32_t *best_packed,
                                int res, int cw, int bw, int bh, int bwords, int step, int mux, int muy)
{
  int ox = (blockIdx.x * blockDim.x + threadIdx.x) * step;
  int oy = (blockIdx.y * blockDim.y + threadIdx.y) * step;
  if (ox + bw > res || oy + bh > res) return;
  int ws = ox >> 5, bs = ox & 31;
  for (int y = 0; y < bh; ++y) {
    int crow = (oy + y) * cw, brow = y * bwords;
    for (int w = 0; w < bwords; ++w) {
      uint32_t m = bm[brow + w];
      if (!m) continue;
      int dw = ws + w;
      if (bs == 0) { if (canvas[crow + dw] & m) return; }
      else {
        if (canvas[crow + dw] & (m << bs)) return;
        if (dw + 1 < cw && (canvas[crow + dw + 1] & (m >> (32 - bs)))) return;
      }
    }
  }
  uint32_t ext = uint32_t(max(muy, oy + bh) + max(mux, ox + bw));
  uint32_t key = ((ext & 0xFFFu) << 20u) | ((uint32_t(oy) & 0x3FFu) << 10u) | (uint32_t(ox) & 0x3FFu);
  atomicMin(best_packed, key);
}

__device__ inline uint32_t cu_pcg(uint32_t x) {
  uint32_t s = x * 747796405u + 2891336453u;
  uint32_t w = ((s >> ((s >> 28u) + 4u)) ^ s) * 277803737u;
  return (w >> 22u) ^ w;
}
__device__ inline float cu_h2f(int ix, int iy, uint32_t seed) {
  uint32_t h = cu_pcg(uint32_t(ix) * 374761393u + uint32_t(iy) * 668265263u + seed * 1442695041u);
  return float(h & 0x00FFFFFFu) * (1.0f / 16777216.0f);
}
__device__ inline float cu_tnoise(float u, float v, int per, uint32_t seed) {
  float x = u * float(per), y = v * float(per);
  int x0 = int(floorf(x)), y0 = int(floorf(y));
  float fx = x - float(x0), fy = y - float(y0);
  float sx = fx * fx * (3.0f - 2.0f * fx), sy = fy * fy * (3.0f - 2.0f * fy);
  int wx0 = ((x0 % per) + per) % per, wx1 = (wx0 + 1) % per;
  int wy0 = ((y0 % per) + per) % per, wy1 = (wy0 + 1) % per;
  float nx0 = cu_h2f(wx0, wy0, seed) * (1.0f - sx) + cu_h2f(wx1, wy0, seed) * sx;
  float nx1 = cu_h2f(wx0, wy1, seed) * (1.0f - sx) + cu_h2f(wx1, wy1, seed) * sx;
  return nx0 * (1.0f - sy) + nx1 * sy;
}
__device__ inline float cu_sample_wrap(const float *img, int res, float u, float v) {
  float fu = u - floorf(u), fv = v - floorf(v);
  float x = fu * float(res), y = fv * float(res);
  int x0 = int(floorf(x)) % res, y0 = int(floorf(y)) % res;
  int x1 = (x0 + 1) % res, y1 = (y0 + 1) % res;
  float tx = x - floorf(x), ty = y - floorf(y);
  float c0 = img[y0 * res + x0] * (1.0f - tx) + img[y0 * res + x1] * tx;
  float c1 = img[y1 * res + x0] * (1.0f - tx) + img[y1 * res + x1] * tx;
  return c0 * (1.0f - ty) + c1 * ty;
}

__global__ void cu_proc_dag_op(const float *in_a, const float *in_b, float *out_buf,
                               int op_kind, int res, uint32_t seed, int octaves, int blend_mode,
                               float scale, float p0, float p1, float p2, float p3, float p4)
{
  int x = blockIdx.x * blockDim.x + threadIdx.x;
  int y = blockIdx.y * blockDim.y + threadIdx.y;
  if (x >= res || y >= res) return;
  int idx = y * res + x;
  float inv_res = 1.0f / float(res), u = float(x) * inv_res, v = float(y) * inv_res;
  if (op_kind == 0) {
    int oct = max(1, min(8, octaves));
    float pers = fminf(0.95f, fmaxf(0.1f, p0 > 0.0f ? p0 : 0.5f));
    float lac = fminf(4.0f, fmaxf(1.2f, p1 > 0.0f ? p1 : 2.0f));
    int per = max(2, int(rintf(fmaxf(1.0f, scale))));
    float amp = 1.0f, norm = 0.0f, acc = 0.0f;
    for (int o = 0; o < oct; ++o) {
      acc += amp * cu_tnoise(u, v, per, seed + uint32_t(o) * 97u);
      norm += amp; amp *= pers;
      per = max(per + 1, int(rintf(float(per) * lac)));
    }
    out_buf[idx] = fminf(1.0f, fmaxf(0.0f, acc / fmaxf(1e-6f, norm)));
  } else if (op_kind == 1) {
    int cells = max(2, int(rintf(fmaxf(1.0f, scale))));
    float jitter = fminf(1.0f, fmaxf(0.0f, p3 > 0.0f ? p3 : 0.85f));
    float gx = u * float(cells), gy = v * float(cells);
    int cx = int(floorf(gx)), cy = int(floorf(gy));
    float d1 = 1e9f, d2 = 1e9f;
    for (int oy = -1; oy <= 1; ++oy)
      for (int ox = -1; ox <= 1; ++ox) {
        int nx = ((cx + ox) % cells + cells) % cells, ny = ((cy + oy) % cells + cells) % cells;
        float px = float(cx + ox) + 0.5f + (cu_h2f(nx, ny, seed) - 0.5f) * jitter;
        float py = float(cy + oy) + 0.5f + (cu_h2f(nx, ny, seed + 19937u) - 0.5f) * jitter;
        float dist = hypotf(gx - px, gy - py);
        if (dist < d1) { d2 = d1; d1 = dist; } else if (dist < d2) { d2 = dist; }
      }
    out_buf[idx] = fminf(1.0f, fmaxf(0.0f, (p0 >= 0.5f) ? (d2 - d1) : d1));
  } else if (op_kind == 2) {
    int xp = (x + 1) % res, xm = (x + res - 1) % res, yp = (y + 1) % res, ym = (y + res - 1) % res;
    float gx = (in_b[y * res + xp] - in_b[y * res + xm]) * 0.5f;
    float gy = (in_b[yp * res + x] - in_b[ym * res + x]) * 0.5f;
    out_buf[idx] = fminf(1.0f, fmaxf(0.0f, cu_sample_wrap(in_a, res, u + gx * p0 * 0.1f, v + gy * p0 * 0.1f)));
  } else if (op_kind == 3) {
    float intensity = p0 * 0.02f;
    int samples = max(2, min(16, int(rintf(p2))));
    float cu = u, cv = v, acc = in_a[idx];
    for (int s = 1; s < samples; ++s) {
      int ix = int(floorf((cu - floorf(cu)) * float(res))) % res;
      int iy = int(floorf((cv - floorf(cv)) * float(res))) % res;
      float gx = (in_b[iy * res + ((ix + 1) % res)] - in_b[iy * res + ((ix + res - 1) % res)]) * 0.5f;
      float gy = (in_b[((iy + 1) % res) * res + ix] - in_b[((iy + res - 1) % res) * res + ix]) * 0.5f;
      cu += gx * intensity; cv += gy * intensity;
      acc += cu_sample_wrap(in_a, res, cu, cv);
    }
    out_buf[idx] = fminf(1.0f, fmaxf(0.0f, acc / float(samples)));
  } else if (op_kind == 4) {
    float t = fminf(1.0f, fmaxf(0.0f, (in_a[idx] - p0) / fmaxf(1e-5f, p1 - p0)));
    t = powf(t, 1.0f / fminf(10.0f, fmaxf(0.05f, p2 > 0.0f ? p2 : 1.0f)));
    out_buf[idx] = fminf(1.0f, fmaxf(0.0f, p3 + t * (p4 - p3)));
  } else if (op_kind == 5) {
    float hw = fmaxf(1e-4f, (1.0f - fminf(0.999f, fmaxf(0.0f, p1))) * 0.5f);
    out_buf[idx] = fminf(1.0f, fmaxf(0.0f, (in_a[idx] - (p0 - hw)) / fmaxf(1e-5f, 2.0f * hw)));
  } else if (op_kind == 6) {
    float a = in_a ? in_a[idx] : 0.0f, b = in_b ? in_b[idx] : 0.0f, f = fminf(1.0f, fmaxf(0.0f, p2));
    float rv = b;
    if (blend_mode == 1) rv = a + b;
    else if (blend_mode == 2) rv = a * b;
    else if (blend_mode == 3) rv = 1.0f - (1.0f - a) * (1.0f - b);
    else if (blend_mode == 4) rv = fmaxf(a, b);
    else if (blend_mode == 5) rv = fminf(a, b);
    else if (blend_mode == 6) rv = (a < 0.5f) ? (2.0f * a * b) : (1.0f - 2.0f * (1.0f - a) * (1.0f - b));
    out_buf[idx] = fminf(1.0f, fmaxf(0.0f, a * (1.0f - f) + rv * f));
  } else if (op_kind == 7) {
    float str = (p0 > 0.0f) ? p0 : 2.4f;
    int xp = (x + 1) % res, xm = (x + res - 1) % res, yp = (y + 1) % res, ym = (y + res - 1) % res;
    float dhx = (in_a[y * res + xp] - in_a[y * res + xm]) * str;
    float dhy = (in_a[yp * res + x] - in_a[ym * res + x]) * str;
    float il = rsqrtf(dhx * dhx + dhy * dhy + 1.0f);
    out_buf[idx * 3 + 0] = 0.5f * (-dhx * il) + 0.5f;
    out_buf[idx * 3 + 1] = 0.5f * (-dhy * il) + 0.5f;
    out_buf[idx * 3 + 2] = 0.5f * il + 0.5f;
  } else if (op_kind == 8) {
    float str = (p0 > 0.0f) ? p0 : 1.0f;
    int rad = max(1, min(32, int(rintf(p1 > 0.0f ? p1 : 8.0f))));
    float h0 = in_a[idx], occ = 0.0f;
    for (int dir = 0; dir < 8; ++dir) {
      float ang = float(dir) * (2.0f * kPi / 8.0f);
      float dx = cosf(ang), dy = sinf(ang), ms = 0.0f;
      for (int step = 1; step <= rad; ++step) {
        int sx = ((x + int(rintf(dx * float(step)))) % res + res) % res;
        int sy = ((y + int(rintf(dy * float(step)))) % res + res) % res;
        float sl = (in_a[sy * res + sx] - h0) / (float(step) * inv_res * 8.0f + 1e-4f);
        if (sl > ms) ms = sl;
      }
      occ += ms * rsqrtf(1.0f + ms * ms);
    }
    out_buf[idx] = fminf(1.0f, fmaxf(0.0f, 1.0f - (occ * 0.125f) * str));
  }
}

void angelo_gpu_sim_cuda_purge_pool(void)
{
  cuda_pool().purge();
}

void angelo_gpu_sim_cuda_pool_stats(int64_t *bytes_cached, int32_t *buffers_cached)
{
  auto &pool = cuda_pool();
  std::lock_guard<std::mutex> lk(pool.mtx);
  if (bytes_cached) *bytes_cached = int64_t(pool.cached_bytes);
  if (buffers_cached) *buffers_cached = int32_t(pool.entries.size());
}

int32_t angelo_gpu_sim_cuda_geodesic_voxel(const AngeloGeodesicVoxelDesc *d, const uint8_t *solid_mask,
                                           const int32_t *bone_seed_voxels, const int32_t *bone_seed_offsets,
                                           const float *vert_pos, float *out_weights)
{
  const int n = d->grid_res, n2 = n * n, n3 = n2 * n, nb = d->num_bones, nv = d->num_verts;
  const float inv_vs = 1.0f / std::max(1e-6f, d->voxel_size);
  std::vector<int32_t> vert_vox(size_t(nv), 0);
  for (int v = 0; v < nv; ++v) {
    const float vx = vert_pos[v * 3 + 0];
    const float vy = vert_pos[v * 3 + 1];
    const float vz = vert_pos[v * 3 + 2];
    int gx = int(std::clamp((vx - d->domain_min[0]) * inv_vs, 0.0f, float(n - 1)));
    int gy = int(std::clamp((vy - d->domain_min[1]) * inv_vs, 0.0f, float(n - 1)));
    int gz = int(std::clamp((vz - d->domain_min[2]) * inv_vs, 0.0f, float(n - 1)));
    int idx = gz * n2 + gy * n + gx;
    if (!solid_mask[idx]) {
      float best = 1e30f;
      for (int oz = -2; oz <= 2; ++oz) {
        const int nz = gz + oz;
        if (nz < 0 || nz >= n) continue;
        const float dz = (d->domain_min[2] + (float(nz) + 0.5f) * d->voxel_size) - vz;
        for (int oy = -2; oy <= 2; ++oy) {
          const int ny = gy + oy;
          if (ny < 0 || ny >= n) continue;
          const float dy = (d->domain_min[1] + (float(ny) + 0.5f) * d->voxel_size) - vy;
          for (int ox = -2; ox <= 2; ++ox) {
            const int nx = gx + ox;
            if (nx < 0 || nx >= n) continue;
            const int ni = nz * n2 + ny * n + nx;
            if (solid_mask[ni]) {
              const float dx = (d->domain_min[0] + (float(nx) + 0.5f) * d->voxel_size) - vx;
              const float dd = dx * dx + dy * dy + dz * dz;
              if (dd < best) { best = dd; idx = ni; }
            }
          }
        }
      }
    }
    vert_vox[v] = idx;
  }
  uint8_t *d_solid = nullptr;
  float *d_d0 = nullptr, *d_d1 = nullptr;
  uint32_t *d_chg = nullptr;
  auto free_all = [&]() {
    if (d_solid) cudaFree(d_solid); if (d_d0) cudaFree(d_d0);
    if (d_d1) cudaFree(d_d1); if (d_chg) cudaFree(d_chg);
  };
  if (cudaMalloc(&d_solid, size_t(n3)) != cudaSuccess ||
      cudaMalloc(&d_d0, size_t(n3) * sizeof(float)) != cudaSuccess ||
      cudaMalloc(&d_d1, size_t(n3) * sizeof(float)) != cudaSuccess ||
      cudaMalloc(&d_chg, sizeof(uint32_t)) != cudaSuccess ||
      cudaMemcpy(d_solid, solid_mask, size_t(n3), cudaMemcpyHostToDevice) != cudaSuccess) {
    free_all(); return -21;
  }
  dim3 blk(4, 4, 4), grd((n + 3) / 4, (n + 3) / 4, (n + 3) / 4);
  std::vector<float> hdist(static_cast<size_t>(n3)), raw_w(size_t(nv) * size_t(nb), 0.0f);
  const float pwr = std::clamp(d->falloff, 0.5f, 8.0f);
  const int max_waves = std::min(n * 3, 256);
  for (int b = 0; b < nb; ++b) {
    std::fill(hdist.begin(), hdist.end(), 1e20f);
    int s0 = std::max(0, std::min(d->num_seeds, bone_seed_offsets[b]));
    int s1 = std::max(s0, std::min(d->num_seeds, bone_seed_offsets[b + 1]));
    for (int s = s0; s < s1; ++s) {
      int vi = bone_seed_voxels[s];
      if (vi >= 0 && vi < n3) hdist[vi] = 0.0f;
    }
    if (cudaMemcpy(d_d0, hdist.data(), size_t(n3) * sizeof(float), cudaMemcpyHostToDevice) != cudaSuccess) {
      free_all(); return -21;
    }
    float *cur = d_d0, *nxt = d_d1;
    for (int w = 0; w < max_waves; w += 12) {
      if (cudaMemset(d_chg, 0, sizeof(uint32_t)) != cudaSuccess) {
        free_all(); return -22;
      }
      for (int k = 0; k < std::min(12, max_waves - w); ++k) {
        cu_geodesic_relax<<<grd, blk>>>(d_solid, cur, nxt, d_chg, n, d->voxel_size);
        std::swap(cur, nxt);
      }
      uint32_t hchg = 0;
      if (cudaGetLastError() != cudaSuccess ||
          cudaMemcpy(&hchg, d_chg, sizeof(uint32_t), cudaMemcpyDeviceToHost) != cudaSuccess)
      {
        free_all(); return -22;
      }
      if (hchg == 0u) break;
    }
    if (cudaMemcpy(hdist.data(), cur, size_t(n3) * sizeof(float), cudaMemcpyDeviceToHost) != cudaSuccess) {
      free_all(); return -23;
    }
    for (int v = 0; v < nv; ++v) {
      float gd = hdist[vert_vox[v]];
      raw_w[size_t(v) * size_t(nb) + size_t(b)] = (gd < 1e10f) ? (1.0f / std::pow(gd + d->voxel_size * 0.25f, pwr)) : 0.0f;
    }
  }
  free_all();
  bool any_unreached = false;
  for (int v = 0; v < nv && !any_unreached; ++v) {
    float s = 0.0f;
    for (int b = 0; b < nb; ++b) s += raw_w[size_t(v) * size_t(nb) + size_t(b)];
    if (s <= 1e-12f) any_unreached = true;
  }
  if (any_unreached) {
    std::vector<float> bctr(size_t(nb) * 3, 0.0f);
    std::vector<uint8_t> has_seed(size_t(nb), 0);
    for (int b = 0; b < nb; ++b) {
      int s0 = std::max(0, std::min(d->num_seeds, bone_seed_offsets[b]));
      int s1 = std::max(s0, std::min(d->num_seeds, bone_seed_offsets[b + 1]));
      int cnt_s = 0;
      for (int s = s0; s < s1; ++s) {
        int vi = bone_seed_voxels[s];
        if (vi < 0 || vi >= n3) continue;
        int sz = vi / n2, srem = vi - sz * n2, sy = srem / n, sx = srem - sy * n;
        bctr[size_t(b) * 3 + 0] += d->domain_min[0] + (float(sx) + 0.5f) * d->voxel_size;
        bctr[size_t(b) * 3 + 1] += d->domain_min[1] + (float(sy) + 0.5f) * d->voxel_size;
        bctr[size_t(b) * 3 + 2] += d->domain_min[2] + (float(sz) + 0.5f) * d->voxel_size;
        cnt_s++;
      }
      if (cnt_s > 0) {
        has_seed[size_t(b)] = 1;
        bctr[size_t(b) * 3 + 0] /= float(cnt_s);
        bctr[size_t(b) * 3 + 1] /= float(cnt_s);
        bctr[size_t(b) * 3 + 2] /= float(cnt_s);
      }
    }
    for (int v = 0; v < nv; ++v) {
      float s = 0.0f;
      for (int b = 0; b < nb; ++b) s += raw_w[size_t(v) * size_t(nb) + size_t(b)];
      if (s > 1e-12f) continue;
      for (int b = 0; b < nb; ++b) {
        if (!has_seed[size_t(b)]) continue;
        float ex = vert_pos[v * 3 + 0] - bctr[size_t(b) * 3 + 0];
        float ey = vert_pos[v * 3 + 1] - bctr[size_t(b) * 3 + 1];
        float ez = vert_pos[v * 3 + 2] - bctr[size_t(b) * 3 + 2];
        float ed = std::sqrt(ex * ex + ey * ey + ez * ez);
        raw_w[size_t(v) * size_t(nb) + size_t(b)] = 1.0f / std::pow(ed + d->voxel_size * 0.25f, pwr);
      }
    }
  }
  for (int v = 0; v < nv; ++v) {
    float s = 0.0f;
    for (int b = 0; b < nb; ++b) s += raw_w[size_t(v) * size_t(nb) + size_t(b)];
    float inv_s = (s > 1e-12f) ? (1.0f / s) : 0.0f;
    for (int b = 0; b < nb; ++b) out_weights[size_t(v) * size_t(nb) + size_t(b)] = raw_w[size_t(v) * size_t(nb) + size_t(b)] * inv_s;
  }
  return ANGELO_GPUSIM_BACKEND_CUDA;
}

int32_t angelo_gpu_sim_cuda_retopo_smooth(const AngeloRetopoSmoothDesc *d, const int32_t *csr_row_ptr,
                                          const int32_t *csr_nbrs, const int32_t *color_offsets,
                                          const int32_t *color_verts, const float *normals,
                                          const uint8_t *fixed_mask, float *inout_orient, float *inout_pos)
{
  const int nv = d->num_verts, ne = csr_row_ptr[nv], ncv = color_offsets[d->num_colors];
  int32_t *d_row = nullptr, *d_nbr = nullptr, *d_cv = nullptr;
  float *d_nrm = nullptr, *d_ori = nullptr, *d_pos = nullptr;
  uint8_t *d_fix = nullptr;
  auto free_all = [&]() {
    if (d_row) cudaFree(d_row); if (d_nbr) cudaFree(d_nbr); if (d_cv) cudaFree(d_cv);
    if (d_nrm) cudaFree(d_nrm); if (d_ori) cudaFree(d_ori); if (d_pos) cudaFree(d_pos);
    if (d_fix) cudaFree(d_fix);
  };
  if (cudaMalloc(&d_row, size_t(nv + 1) * sizeof(int32_t)) != cudaSuccess ||
      cudaMalloc(&d_nbr, size_t(std::max(1, ne)) * sizeof(int32_t)) != cudaSuccess ||
      cudaMalloc(&d_cv, size_t(std::max(1, ncv)) * sizeof(int32_t)) != cudaSuccess ||
      cudaMalloc(&d_nrm, size_t(nv) * 3 * sizeof(float)) != cudaSuccess ||
      cudaMalloc(&d_ori, size_t(nv) * 3 * sizeof(float)) != cudaSuccess ||
      (d->mode == 1 && cudaMalloc(&d_pos, size_t(nv) * 3 * sizeof(float)) != cudaSuccess) ||
      (fixed_mask && cudaMalloc(&d_fix, size_t(nv)) != cudaSuccess)) {
    free_all(); return -21;
  }
  cudaMemcpy(d_row, csr_row_ptr, size_t(nv + 1) * sizeof(int32_t), cudaMemcpyHostToDevice);
  if (ne > 0) cudaMemcpy(d_nbr, csr_nbrs, size_t(ne) * sizeof(int32_t), cudaMemcpyHostToDevice);
  if (ncv > 0) cudaMemcpy(d_cv, color_verts, size_t(ncv) * sizeof(int32_t), cudaMemcpyHostToDevice);
  cudaMemcpy(d_nrm, normals, size_t(nv) * 3 * sizeof(float), cudaMemcpyHostToDevice);
  cudaMemcpy(d_ori, inout_orient, size_t(nv) * 3 * sizeof(float), cudaMemcpyHostToDevice);
  if (d->mode == 1) cudaMemcpy(d_pos, inout_pos, size_t(nv) * 3 * sizeof(float), cudaMemcpyHostToDevice);
  if (fixed_mask) cudaMemcpy(d_fix, fixed_mask, size_t(nv), cudaMemcpyHostToDevice);
  const float sc = std::max(1e-6f, d->scale), isc = d->inv_scale > 0.0f ? d->inv_scale : (1.0f / sc);
  const float damp = std::clamp(d->damping, 0.1f, 1.0f);
  for (int it = 0; it < d->iterations; ++it) {
    for (int c = 0; c < d->num_colors; ++c) {
      int c0 = color_offsets[c], cnt = color_offsets[c + 1] - c0;
      if (cnt <= 0) continue;
      if (d->mode == 0)
        cu_retopo_smooth_orient<<<(cnt + 255) / 256, 256>>>(d_row, d_nbr, d_cv, d_nrm, d_fix, d_ori, nv, c0, cnt, damp);
      else
        cu_retopo_smooth_pos<<<(cnt + 255) / 256, 256>>>(d_row, d_nbr, d_cv, d_nrm, d_fix, d_ori, d_pos, nv, c0, cnt, sc, isc, damp);
    }
  }
  bool ok = (cudaGetLastError() == cudaSuccess && cudaDeviceSynchronize() == cudaSuccess);
  if (ok) {
    if (d->mode == 0) ok = (cudaMemcpy(inout_orient, d_ori, size_t(nv) * 3 * sizeof(float), cudaMemcpyDeviceToHost) == cudaSuccess);
    else ok = (cudaMemcpy(inout_pos, d_pos, size_t(nv) * 3 * sizeof(float), cudaMemcpyDeviceToHost) == cudaSuccess);
  }
  free_all();
  return ok ? ANGELO_GPUSIM_BACKEND_CUDA : -23;
}

int32_t angelo_gpu_sim_cuda_uv_pack(const AngeloUvPackDesc *d, const float *uv_tris,
                                    const int32_t *island_tri_offsets, const int32_t *island_order,
                                    float *out_transforms, float *out_efficiency)
{
  const int ni = d->num_islands, res = std::clamp(d->grid_res, 64, 1024);
  const int rot_steps = d->allow_rotate ? std::clamp(d->rotation_steps, 1, 16) : 1;
  const float margin = std::clamp(d->margin, 0.0f, 0.1f);
  const int margin_px = std::max(0, int(std::ceil(margin * float(res) * 0.5f)));
  const int cw = (res + 31) / 32, step = (res >= 256) ? 2 : 1;
  uint32_t *d_canvas = nullptr, *d_bm = nullptr, *d_best = nullptr;
  auto free_all = [&]() { if (d_canvas) cudaFree(d_canvas); if (d_bm) cudaFree(d_bm); if (d_best) cudaFree(d_best); };
  if (cudaMalloc(&d_canvas, size_t(res) * size_t(cw) * sizeof(uint32_t)) != cudaSuccess ||
      cudaMalloc(&d_bm, size_t(res) * size_t(cw) * sizeof(uint32_t)) != cudaSuccess ||
      cudaMalloc(&d_best, sizeof(uint32_t)) != cudaSuccess) { free_all(); return -21; }
  double total_area = 0.0; float max_span = 1e-6f;
  std::vector<float> areas(size_t(ni), 0.0f);
  for (int i = 0; i < ni; ++i) {
    float mnu = 1e20f, mnv = 1e20f, mxu = -1e20f, mxv = -1e20f; double a = 0.0;
    for (int t = island_tri_offsets[i]; t < island_tri_offsets[i + 1]; ++t) {
      const float *tp = uv_tris + t * 6;
      a += 0.5 * std::fabs(double(tp[2] - tp[0]) * double(tp[5] - tp[1]) - double(tp[4] - tp[0]) * double(tp[3] - tp[1]));
      for (int k = 0; k < 3; ++k) {
        mnu = std::min(mnu, tp[k * 2]); mnv = std::min(mnv, tp[k * 2 + 1]);
        mxu = std::max(mxu, tp[k * 2]); mxv = std::max(mxv, tp[k * 2 + 1]);
      }
    }
    areas[i] = float(a); total_area += a;
    if (island_tri_offsets[i + 1] > island_tri_offsets[i]) max_span = std::max(max_span, std::max(mxu - mnu, mxv - mnv));
  }
  std::vector<int32_t> order(static_cast<size_t>(ni));
  for (int i = 0; i < ni; ++i) order[i] = island_order ? island_order[i] : i;
  if (!island_order) std::sort(order.begin(), order.end(), [&](int a, int b) { return areas[a] > areas[b]; });
  float base_sc = std::min(total_area > 1e-9 ? float(std::sqrt(0.88 / total_area)) : 1.0f, (1.0f - 2.0f * margin) / max_span);
  float lo = base_sc * 0.15f, hi = base_sc * 1.15f, best_sc = lo;
  bool found = false;
  std::vector<float> best_x(size_t(ni) * 4, 0.0f), trial_x(size_t(ni) * 4, 0.0f);
  std::vector<uint32_t> hcanvas(size_t(res) * size_t(cw), 0u), hbm(size_t(res) * size_t(cw), 0u), win_bits;
  for (int iter = 0; iter < 6; ++iter) {
    float mid = (iter == 0) ? base_sc : 0.5f * (lo + hi);
    float sc_px = mid * float(res);
    std::fill(hcanvas.begin(), hcanvas.end(), 0u);
    bool all_fit = true; int mux = 0, muy = 0;
    for (int idx = 0; idx < ni; ++idx) {
      int isl = order[idx], t0 = island_tri_offsets[isl], t1 = island_tri_offsets[isl + 1];
      cudaMemcpy(d_canvas, hcanvas.data(), hcanvas.size() * sizeof(uint32_t), cudaMemcpyHostToDevice);
      uint32_t win_key = 0xFFFFFFFFu; float win_ang = 0.0f, win_mnu = 0.0f, win_mnv = 0.0f;
      int win_bw = 0, win_bh = 0, win_bwords = 0;
      for (int r = 0; r < rot_steps; ++r) {
        float ang = float(r) * (2.0f * kPi / float(rot_steps)), ca = std::cos(ang), sa = std::sin(ang);
        float mnu = 1e20f, mnv = 1e20f, mxu = -1e20f, mxv = -1e20f;
        for (int t = t0; t < t1; ++t) {
          const float *tp = uv_tris + t * 6;
          for (int k = 0; k < 3; ++k) {
            float ru = tp[k * 2] * ca - tp[k * 2 + 1] * sa, rv = tp[k * 2] * sa + tp[k * 2 + 1] * ca;
            mnu = std::min(mnu, ru); mnv = std::min(mnv, rv); mxu = std::max(mxu, ru); mxv = std::max(mxv, rv);
          }
        }
        int bw = std::clamp(int(std::ceil((mxu - mnu) * sc_px)) + margin_px * 2 + 1, 1, res);
        int bh = std::clamp(int(std::ceil((mxv - mnv) * sc_px)) + margin_px * 2 + 1, 1, res);
        int bwords = (bw + 31) / 32;
        std::fill_n(hbm.begin(), size_t(bh) * size_t(bwords), 0u);
        for (int t = t0; t < t1; ++t) {
          const float *tp = uv_tris + t * 6; float px[3], py[3];
          for (int k = 0; k < 3; ++k) {
            px[k] = ((tp[k * 2] * ca - tp[k * 2 + 1] * sa) - mnu) * sc_px + float(margin_px);
            py[k] = ((tp[k * 2] * sa + tp[k * 2 + 1] * ca) - mnv) * sc_px + float(margin_px);
          }
          int x0 = std::max(0, int(std::floor(std::min({px[0], px[1], px[2]}))) - margin_px);
          int x1 = std::min(bw - 1, int(std::ceil(std::max({px[0], px[1], px[2]}))) + margin_px);
          int y0 = std::max(0, int(std::floor(std::min({py[0], py[1], py[2]}))) - margin_px);
          int y1 = std::min(bh - 1, int(std::ceil(std::max({py[0], py[1], py[2]}))) + margin_px);
          for (int y = y0; y <= y1; ++y)
            for (int x = x0; x <= x1; ++x)
              hbm[size_t(y) * size_t(bwords) + size_t(x >> 5)] |= (1u << (x & 31));
        }
        uint32_t init_k = 0xFFFFFFFFu;
        cudaMemcpy(d_bm, hbm.data(), size_t(bh) * size_t(bwords) * sizeof(uint32_t), cudaMemcpyHostToDevice);
        cudaMemcpy(d_best, &init_k, sizeof(uint32_t), cudaMemcpyHostToDevice);
        dim3 b2(16, 16), g2(((res - bw) / step + 16) / 16, ((res - bh) / step + 16) / 16);
        cu_uv_pack_scan<<<g2, b2>>>(d_canvas, d_bm, d_best, res, cw, bw, bh, bwords, step, mux, muy);
        uint32_t key = 0xFFFFFFFFu;
        cudaMemcpy(&key, d_best, sizeof(uint32_t), cudaMemcpyDeviceToHost);
        if (key < win_key) {
          win_key = key; win_ang = ang; win_mnu = mnu; win_mnv = mnv;
          win_bw = bw; win_bh = bh; win_bwords = bwords;
          win_bits.assign(hbm.begin(), hbm.begin() + size_t(bh) * size_t(bwords));
        }
      }
      if (win_key == 0xFFFFFFFFu) { all_fit = false; break; }
      int ox = int(win_key & 0x3FFu), oy = int((win_key >> 10u) & 0x3FFu), ws = ox >> 5, bs = ox & 31;
      for (int y = 0; y < win_bh; ++y)
        for (int w = 0; w < win_bwords; ++w) {
          uint32_t m = win_bits[size_t(y) * size_t(win_bwords) + size_t(w)];
          if (!m) continue;
          if (bs == 0) hcanvas[size_t(oy + y) * size_t(cw) + size_t(ws + w)] |= m;
          else {
            hcanvas[size_t(oy + y) * size_t(cw) + size_t(ws + w)] |= (m << bs);
            if (ws + w + 1 < cw) hcanvas[size_t(oy + y) * size_t(cw) + size_t(ws + w + 1)] |= (m >> (32 - bs));
          }
        }
      mux = std::max(mux, ox + win_bw); muy = std::max(muy, oy + win_bh);
      float inv_r = 1.0f / float(res);
      trial_x[isl * 4 + 0] = float(ox + margin_px) * inv_r - win_mnu * mid;
      trial_x[isl * 4 + 1] = float(oy + margin_px) * inv_r - win_mnv * mid;
      trial_x[isl * 4 + 2] = win_ang; trial_x[isl * 4 + 3] = mid;
    }
    if (all_fit) { found = true; best_sc = mid; best_x = trial_x; lo = mid; } else hi = mid;
  }
  free_all();
  if (!found) return -25;
  std::memcpy(out_transforms, best_x.data(), size_t(ni) * 4 * sizeof(float));
  if (out_efficiency) *out_efficiency = std::clamp(float(total_area * double(best_sc) * double(best_sc)), 0.0f, 1.0f);
  return ANGELO_GPUSIM_BACKEND_CUDA;
}

int32_t angelo_gpu_sim_cuda_proc_dag(const AngeloProcDagOpDesc *d, const float *in_a,
                                     const float *in_b, float *out_buf)
{
  if ((d->op_kind == ANGELO_PROCDAG_WARP || d->op_kind == ANGELO_PROCDAG_SLOPE_BLUR) && (!in_a || !in_b)) {
    return -2;
  }
  if ((d->op_kind == ANGELO_PROCDAG_LEVELS || d->op_kind == ANGELO_PROCDAG_HISTOGRAM_SCAN ||
       d->op_kind == ANGELO_PROCDAG_HEIGHT_TO_NORMAL || d->op_kind == ANGELO_PROCDAG_HEIGHT_TO_AO) &&
      !in_a)
  {
    return -2;
  }
  const int res = d->resolution;
  const size_t n2 = size_t(res) * size_t(res);
  const size_t in_bytes = n2 * sizeof(float);
  const size_t out_bytes = (d->op_kind == ANGELO_PROCDAG_HEIGHT_TO_NORMAL) ? (n2 * 3 * sizeof(float)) : in_bytes;
  float *da = nullptr, *db = nullptr, *dout = nullptr;
  auto free_all = [&]() {
    auto &pool = cuda_pool();
    if (da) pool.release(da, in_bytes);
    if (db) pool.release(db, in_bytes);
    if (dout) pool.release(dout, out_bytes);
  };
  if (in_a) da = static_cast<float *>(cuda_pool().acquire(in_bytes));
  if (in_b) db = static_cast<float *>(cuda_pool().acquire(in_bytes));
  dout = static_cast<float *>(cuda_pool().acquire(out_bytes));
  if ((in_a && !da) || (in_b && !db) || !dout) { free_all(); return -21; }
  if ((in_a && cudaMemcpy(da, in_a, in_bytes, cudaMemcpyHostToDevice) != cudaSuccess) ||
      (in_b && cudaMemcpy(db, in_b, in_bytes, cudaMemcpyHostToDevice) != cudaSuccess))
  {
    free_all(); return -21;
  }
  dim3 blk(16, 16), grd((res + 15) / 16, (res + 15) / 16);
  cu_proc_dag_op<<<grd, blk>>>(da, db, dout, d->op_kind, res, uint32_t(d->seed), d->octaves, d->blend_mode,
                               d->scale, d->param0, d->param1, d->param2, d->param3, d->param4);
  bool ok = (cudaGetLastError() == cudaSuccess && cudaDeviceSynchronize() == cudaSuccess &&
             cudaMemcpy(out_buf, dout, out_bytes, cudaMemcpyDeviceToHost) == cudaSuccess);
  free_all();
  return ok ? ANGELO_GPUSIM_BACKEND_CUDA : -23;
}

/* ==================== v4.0.0 CUDA / AMD HIP KERNELS ==================== */

__device__ static inline float cu_clamp01(float v)
{
  return v < 0.0f ? 0.0f : (v > 1.0f ? 1.0f : v);
}

__device__ static inline float cu_ww_ramp(float val, float lo, float hi)
{
  return cu_clamp01((val - lo) / fmaxf(1e-5f, hi - lo));
}

__global__ static void cu_whitewater_eval(
    const float *liq_pos, const float *liq_vel,
    const int32_t *cell_head, const int32_t *cell_next,
    float *out_score, int32_t *out_kind, float *out_nrm,
    int32_t np, float h, float inv_h, float h2,
    float ta_lo, float ta_hi, float wc_lo, float wc_hi, float ke_lo, float ke_hi)
{
  int32_t i = int32_t(blockIdx.x * blockDim.x + threadIdx.x);
  if (i >= np) return;
  float px = liq_pos[i * 3 + 0], py = liq_pos[i * 3 + 1], pz = liq_pos[i * 3 + 2];
  float vx = liq_vel[i * 3 + 0], vy = liq_vel[i * 3 + 1], vz = liq_vel[i * 3 + 2];
  float speed2 = vx * vx + vy * vy + vz * vz;
  float ke_pot = cu_ww_ramp(speed2, ke_lo, ke_hi);
  int32_t cx0 = int32_t(floorf(px * inv_h));
  int32_t cy0 = int32_t(floorf(py * inv_h));
  int32_t cz0 = int32_t(floorf(pz * inv_h));
  float vdiff_sum = 0.0f, nx = 0.0f, ny = 0.0f, nz = 0.0f;
  int32_t nbr_count = 0;
  for (int32_t dz = -1; dz <= 1; ++dz) {
    for (int32_t dy = -1; dy <= 1; ++dy) {
      for (int32_t dx = -1; dx <= 1; ++dx) {
        uint32_t hsh = (uint32_t(cx0 + dx) * 73856093u ^ uint32_t(cy0 + dy) * 19349663u ^ uint32_t(cz0 + dz) * 83492791u) & 16383u;
        int32_t j = cell_head[hsh];
        int32_t guard = 0;
        while (j >= 0 && guard < 48) {
          if (j != i) {
            float rx = px - liq_pos[j * 3 + 0];
            float ry = py - liq_pos[j * 3 + 1];
            float rz = pz - liq_pos[j * 3 + 2];
            float r2 = rx * rx + ry * ry + rz * rz;
            if (r2 > 1e-10f && r2 < h2) {
              float r = sqrtf(r2);
              float inv_r = 1.0f / r;
              float w = 1.0f - r * inv_h;
              float dvx = vx - liq_vel[j * 3 + 0];
              float dvy = vy - liq_vel[j * 3 + 1];
              float dvz = vz - liq_vel[j * 3 + 2];
              float dvm = sqrtf(dvx * dvx + dvy * dvy + dvz * dvz);
              float align = (dvm > 1e-5f) ? (1.0f - (dvx * rx + dvy * ry + dvz * rz) * inv_r / dvm) : 0.0f;
              vdiff_sum += dvm * fmaxf(0.0f, align) * w;
              nx += rx * inv_r * w; ny += ry * inv_r * w; nz += rz * inv_r * w;
              nbr_count++;
            }
          }
          j = cell_next[j];
          ++guard;
        }
      }
    }
  }
  float nlen = sqrtf(nx * nx + ny * ny + nz * nz);
  if (nlen > 1e-5f) { nx /= nlen; ny /= nlen; nz /= nlen; } else { nz = 1.0f; }
  out_nrm[i * 3 + 0] = nx; out_nrm[i * 3 + 1] = ny; out_nrm[i * 3 + 2] = nz;
  float curv_sum = 0.0f;
  float v_dot_n = vx * nx + vy * ny + vz * nz;
  if (nbr_count < 14 && v_dot_n > 0.0f) {
    curv_sum = (1.0f - float(nbr_count) / 14.0f) * fmaxf(0.0f, nz) * (0.4f + v_dot_n);
  }
  float ta_pot = cu_ww_ramp(vdiff_sum, ta_lo, ta_hi);
  float wc_pot = cu_ww_ramp(curv_sum, wc_lo, wc_hi);
  out_score[i] = ke_pot * (0.65f * ta_pot + 0.85f * wc_pot) + 0.25f * wc_pot;
  out_kind[i] = (nbr_count <= 5 && (vz > 0.25f || speed2 > ke_hi)) ? 1 : (nbr_count >= 16 ? 2 : 0);
}

int32_t angelo_gpu_sim_cuda_whitewater(const AngeloWhitewaterDesc *d,
                                       const float *liq_pos,
                                       const float *liq_vel,
                                       float *out_ww_pos,
                                       float *out_ww_vel,
                                       int32_t *out_ww_type,
                                       float *out_ww_life,
                                       int32_t *out_ww_count)
{
  if (!angelo_gpu_sim_cuda_available(nullptr, 0, nullptr)) return -20;
  const int32_t np = d->num_liquid;
  const float h = fmaxf(0.02f, d->h);
  const float inv_h = 1.0f / h;
  const uint32_t kHS = 16384u;
  std::vector<int32_t> head(kHS, -1), next_p(size_t(np), -1);
  auto safe_cell = [](float v, float ih) -> int32_t {
    if (!std::isfinite(v) || !std::isfinite(ih)) return 0;
    float s = v * ih;
    if (!std::isfinite(s)) return 0;
    return static_cast<int32_t>(fmaxf(-100000.0f, fminf(100000.0f, floorf(s))));
  };
  for (int32_t i = 0; i < np; ++i) {
    int32_t cx = safe_cell(liq_pos[i * 3 + 0], inv_h);
    int32_t cy = safe_cell(liq_pos[i * 3 + 1], inv_h);
    int32_t cz = safe_cell(liq_pos[i * 3 + 2], inv_h);
    uint32_t b = (uint32_t(cx) * 73856093u ^ uint32_t(cy) * 19349663u ^ uint32_t(cz) * 83492791u) & (kHS - 1u);
    next_p[i] = head[b]; head[b] = i;
  }
  const size_t p3b = size_t(np) * 3 * sizeof(float);
  const size_t i1b = size_t(np) * sizeof(int32_t);
  const size_t f1b = size_t(np) * sizeof(float);
  const size_t hb = kHS * sizeof(int32_t);
  float *dpos = nullptr, *dvel = nullptr, *dscore = nullptr, *dnrm = nullptr;
  int32_t *dhead = nullptr, *dnext = nullptr, *dkind = nullptr;
  auto free_all = [&]() {
    auto &pool = cuda_pool();
    if (dpos) pool.release(dpos, p3b);
    if (dvel) pool.release(dvel, p3b);
    if (dhead) pool.release(dhead, hb);
    if (dnext) pool.release(dnext, i1b);
    if (dscore) pool.release(dscore, f1b);
    if (dkind) pool.release(dkind, i1b);
    if (dnrm) pool.release(dnrm, p3b);
  };
  dpos = static_cast<float *>(cuda_pool().acquire(p3b));
  dvel = static_cast<float *>(cuda_pool().acquire(p3b));
  dhead = static_cast<int32_t *>(cuda_pool().acquire(hb));
  dnext = static_cast<int32_t *>(cuda_pool().acquire(i1b));
  dscore = static_cast<float *>(cuda_pool().acquire(f1b));
  dkind = static_cast<int32_t *>(cuda_pool().acquire(i1b));
  dnrm = static_cast<float *>(cuda_pool().acquire(p3b));
  if (!dpos || !dvel || !dhead || !dnext || !dscore || !dkind || !dnrm) { free_all(); return -21; }
  if (cudaMemcpy(dpos, liq_pos, p3b, cudaMemcpyHostToDevice) != cudaSuccess ||
      cudaMemcpy(dvel, liq_vel, p3b, cudaMemcpyHostToDevice) != cudaSuccess ||
      cudaMemcpy(dhead, head.data(), hb, cudaMemcpyHostToDevice) != cudaSuccess ||
      cudaMemcpy(dnext, next_p.data(), i1b, cudaMemcpyHostToDevice) != cudaSuccess) {
    free_all(); return -21;
  }
  const float ta_lo = fmaxf(0.05f, d->trapped_air_thresh);
  const float wc_lo = fmaxf(0.05f, d->wave_crest_thresh);
  const float ke_lo = fmaxf(0.05f, d->kinetic_thresh);
  cu_whitewater_eval<<<(np + 255) / 256, 256>>>(
      dpos, dvel, dhead, dnext, dscore, dkind, dnrm,
      np, h, inv_h, h * h, ta_lo, ta_lo * 2.6f, wc_lo, wc_lo * 2.5f, ke_lo, ke_lo * 3.0f);
  std::vector<float> scores(static_cast<size_t>(np)), nrms(static_cast<size_t>(np) * 3);
  std::vector<int32_t> kinds(static_cast<size_t>(np));
  bool ok = (cudaGetLastError() == cudaSuccess && cudaDeviceSynchronize() == cudaSuccess &&
             cudaMemcpy(scores.data(), dscore, f1b, cudaMemcpyDeviceToHost) == cudaSuccess &&
             cudaMemcpy(kinds.data(), dkind, i1b, cudaMemcpyDeviceToHost) == cudaSuccess &&
             cudaMemcpy(nrms.data(), dnrm, p3b, cudaMemcpyDeviceToHost) == cudaSuccess);
  free_all();
  if (!ok) return -23;
  int32_t count = 0;
  const int32_t max_ww = d->max_whitewater;
  const float dt = fmaxf(1e-4f, d->dt);
  const int32_t steps = std::max(1, std::min(16, d->advect_steps));
  const float drag = fmaxf(0.0f, fminf(1.0f, d->drag));
  const float buoy = fmaxf(0.0f, d->foam_buoyancy);
  for (int32_t i = 0; i < np && count < max_ww; ++i) {
    float sc = scores[i];
    if (sc < 0.08f) continue;
    int32_t n_emit = std::min(max_ww - count, std::max(1, int32_t(roundf(sc * 3.0f))));
    for (int32_t k = 0; k < n_emit; ++k) {
      uint32_t hs = uint32_t(i * 2654435761u) ^ uint32_t((k + 1) * 2246822519u);
      float px = liq_pos[i * 3 + 0] + ((float(hs & 1023u) / 1023.0f) - 0.5f) * h * 0.45f + nrms[i * 3 + 0] * (h * 0.12f);
      float py = liq_pos[i * 3 + 1] + ((float((hs >> 10) & 1023u) / 1023.0f) - 0.5f) * h * 0.45f + nrms[i * 3 + 1] * (h * 0.12f);
      float pz = liq_pos[i * 3 + 2] + ((float((hs >> 20) & 1023u) / 1023.0f) - 0.5f) * h * 0.35f + nrms[i * 3 + 2] * (h * 0.12f);
      float vx = liq_vel[i * 3 + 0] + nrms[i * 3 + 0] * (0.25f * sc);
      float vy = liq_vel[i * 3 + 1] + nrms[i * 3 + 1] * (0.25f * sc);
      float vz = liq_vel[i * 3 + 2] + nrms[i * 3 + 2] * (0.35f * sc);
      int32_t kind = kinds[i];
      for (int32_t s = 0; s < steps; ++s) {
        if (kind == 1) { vz -= 9.81f * dt; vx *= (1.0f - drag * 0.15f); vy *= (1.0f - drag * 0.15f); }
        else if (kind == 2) { vz += buoy * 4.5f * dt; vx *= (1.0f - drag * 0.45f); vy *= (1.0f - drag * 0.45f); }
        else { vx *= (1.0f - drag * 0.35f); vy *= (1.0f - drag * 0.35f); vz *= (1.0f - drag * 0.65f); }
        px = fmaxf(d->domain_min[0], fminf(d->domain_max[0], px + vx * dt));
        py = fmaxf(d->domain_min[1], fminf(d->domain_max[1], py + vy * dt));
        pz = fmaxf(d->domain_min[2], fminf(d->domain_max[2], pz + vz * dt));
      }
      out_ww_pos[count * 3 + 0] = px; out_ww_pos[count * 3 + 1] = py; out_ww_pos[count * 3 + 2] = pz;
      out_ww_vel[count * 3 + 0] = vx; out_ww_vel[count * 3 + 1] = vy; out_ww_vel[count * 3 + 2] = vz;
      out_ww_type[count] = kind;
      out_ww_life[count] = fmaxf(0.0f, fminf(1.0f, 0.35f + 0.65f * sc));
      ++count;
    }
  }
  *out_ww_count = count;
  return ANGELO_GPUSIM_BACKEND_CUDA;
}

__device__ static inline float cu_pbr_blend(float dst, float src, int32_t mode)
{
  if (mode == 1) return dst * src;
  if (mode == 2) return cu_clamp01(dst + src);
  if (mode == 3) return 1.0f - (1.0f - dst) * (1.0f - src);
  if (mode == 4) return (dst < 0.5f) ? (2.0f * dst * src) : (1.0f - 2.0f * (1.0f - dst) * (1.0f - src));
  return src;
}

__global__ static void cu_pbr_dirty_tiles(
    const int32_t *dirty_tiles, const AngeloPbrLayerDesc *layers,
    const float *curv_map, const float *ao_map, const float *thick_map, const float *world_up_map,
    const float *paint_rgba, const float *paint_rmh,
    float *out_color, float *out_rough, float *out_metal, float *out_height,
    int32_t res, int32_t ts, int32_t n_tiles, int32_t n_layers, int32_t n_slots,
    float base_r, float base_g, float base_b, float base_rough, float base_metal, float base_height)
{
  int32_t ti = int32_t(blockIdx.z);
  if (ti >= n_tiles) return;
  int32_t lx = int32_t(blockIdx.x * blockDim.x + threadIdx.x);
  int32_t ly = int32_t(blockIdx.y * blockDim.y + threadIdx.y);
  if (lx >= ts || ly >= ts) return;
  int32_t x = dirty_tiles[ti * 2 + 0] * ts + lx;
  int32_t y = dirty_tiles[ti * 2 + 1] * ts + ly;
  if (x < 0 || y < 0 || x >= res || y >= res) return;

  size_t idx = size_t(y) * size_t(res) + size_t(x);
  size_t n_px = size_t(res) * size_t(res);
  float v_norm = float(y) / float(max(1, res - 1));
  float cr = base_r, cg = base_g, cb = base_b, rgh = base_rough, mtl = base_metal, hgt = base_height;
  for (int32_t li = 0; li < n_layers; ++li) {
    AngeloPbrLayerDesc L = layers[li];
    float mask = 1.0f;
    float thr = cu_clamp01(L.mask_threshold), ctr = fmaxf(0.05f, L.mask_contrast);
    if (L.mask_kind == 1 && curv_map) mask = cu_clamp01(((curv_map[idx] - thr) / fmaxf(0.05f, 1.0f - thr)) * ctr);
    else if (L.mask_kind == 2 && ao_map) mask = cu_clamp01(((thr - ao_map[idx]) / fmaxf(0.05f, thr)) * ctr);
    else if (L.mask_kind == 3 && thick_map) mask = cu_clamp01(thick_map[idx] * ctr);
    else if (L.mask_kind == 4 && world_up_map) mask = cu_clamp01(((world_up_map[idx] - thr) / fmaxf(0.05f, 1.0f - thr)) * ctr);
    else if (L.mask_kind == 5 && curv_map) {
      float streak = 0.5f + 0.5f * sinf(float(x) * 0.23f + float(li) * 1.7f);
      mask = cu_clamp01(((curv_map[idx] - thr * 0.85f) * (1.0f - 0.35f * v_norm) * (0.65f + 0.35f * streak)) * ctr);
    }
    if (L.mask_invert) mask = 1.0f - mask;
    float sr = L.base_rgb[0], sg = L.base_rgb[1], sb = L.base_rgb[2];
    float s_rgh = L.roughness, s_mtl = L.metallic, s_hgt = L.height_val;
    if (L.has_paint_rgba && paint_rgba && L.paint_slot >= 0 && L.paint_slot < n_slots) {
      size_t base = (size_t(L.paint_slot) * n_px + idx) * 4u;
      sr = paint_rgba[base + 0]; sg = paint_rgba[base + 1]; sb = paint_rgba[base + 2];
      mask *= cu_clamp01(paint_rgba[base + 3]);
    }
    if (L.has_paint_rmh && paint_rmh && L.paint_slot >= 0 && L.paint_slot < n_slots) {
      size_t base = (size_t(L.paint_slot) * n_px + idx) * 4u;
      s_rgh = paint_rmh[base + 0]; s_mtl = paint_rmh[base + 1]; s_hgt = paint_rmh[base + 2];
    }
    float alpha = cu_clamp01(mask * L.opacity);
    if (L.blend_mode == 5) {
      float band = fmaxf(0.01f, L.height_blend_contrast);
      float hs = s_hgt + alpha, hd = hgt + (1.0f - alpha);
      float mh = fmaxf(hs, hd) - band;
      float ws = fmaxf(0.0f, hs - mh), wd = fmaxf(0.0f, hd - mh);
      alpha = (ws + wd > 1e-6f) ? (ws / (ws + wd)) : alpha;
    }
    if (alpha <= 1e-6f) continue;
    float inv_a = 1.0f - alpha;
    cr = cu_clamp01(cr * inv_a + cu_pbr_blend(cr, sr, L.blend_mode) * alpha);
    cg = cu_clamp01(cg * inv_a + cu_pbr_blend(cg, sg, L.blend_mode) * alpha);
    cb = cu_clamp01(cb * inv_a + cu_pbr_blend(cb, sb, L.blend_mode) * alpha);
    rgh = cu_clamp01(rgh * inv_a + cu_pbr_blend(rgh, s_rgh, L.blend_mode) * alpha);
    mtl = cu_clamp01(mtl * inv_a + cu_pbr_blend(mtl, s_mtl, L.blend_mode) * alpha);
    hgt = cu_clamp01(hgt * inv_a + cu_pbr_blend(hgt, s_hgt, L.blend_mode) * alpha);
  }
  out_color[idx * 3 + 0] = cr; out_color[idx * 3 + 1] = cg; out_color[idx * 3 + 2] = cb;
  out_rough[idx] = rgh; out_metal[idx] = mtl; out_height[idx] = hgt;
}

__global__ static void cu_pbr_dirty_normals(
    const int32_t *norm_tiles, const float *in_height, float *out_normal,
    int32_t res, int32_t ts, int32_t n_tiles, float nrm_str)
{
  int32_t ti = int32_t(blockIdx.z);
  if (ti >= n_tiles) return;
  int32_t lx = int32_t(blockIdx.x * blockDim.x + threadIdx.x);
  int32_t ly = int32_t(blockIdx.y * blockDim.y + threadIdx.y);
  if (lx >= ts || ly >= ts) return;
  int32_t x = norm_tiles[ti * 2 + 0] * ts + lx;
  int32_t y = norm_tiles[ti * 2 + 1] * ts + ly;
  if (x < 0 || y < 0 || x >= res || y >= res) return;
  int32_t xm = max(0, x - 1), xp = min(res - 1, x + 1);
  int32_t ym = max(0, y - 1), yp = min(res - 1, y + 1);
  float dhx = (in_height[size_t(y) * res + xp] - in_height[size_t(y) * res + xm]) * nrm_str;
  float dhy = (in_height[size_t(yp) * res + x] - in_height[size_t(ym) * res + x]) * nrm_str;
  float inv_l = rsqrtf(dhx * dhx + dhy * dhy + 1.0f);
  size_t idx = size_t(y) * size_t(res) + size_t(x);
  out_normal[idx * 3 + 0] = cu_clamp01(0.5f * (-dhx * inv_l) + 0.5f);
  out_normal[idx * 3 + 1] = cu_clamp01(0.5f * (-dhy * inv_l) + 0.5f);
  out_normal[idx * 3 + 2] = cu_clamp01(0.5f * inv_l + 0.5f);
}

int32_t angelo_gpu_sim_cuda_pbr_dirty_tiles(const AngeloPbrDirtyTilesDesc *d,
                                            const int32_t *dirty_tiles,
                                            const AngeloPbrLayerDesc *layers,
                                            const float *curv_map,
                                            const float *ao_map,
                                            const float *thick_map,
                                            const float *world_up_map,
                                            const float *paint_rgba_stack,
                                            const float *paint_rmh_stack,
                                            float *inout_color_rgb,
                                            float *inout_rough,
                                            float *inout_metal,
                                            float *inout_height,
                                            float *inout_normal_rgb)
{
  if (!angelo_gpu_sim_cuda_available(nullptr, 0, nullptr)) return -20;
  const int32_t res = d->resolution;
  const int32_t ts = std::max(16, d->tile_size);
  const int32_t tiles_per_side = (res + ts - 1) / ts;
  /* Deduplicate valid dirty tiles and build disjoint 1-ring normal tiles (zero parallel write races). */
  std::vector<uint8_t> dirty_seen(size_t(tiles_per_side) * size_t(tiles_per_side), 0);
  std::vector<uint8_t> norm_seen(size_t(tiles_per_side) * size_t(tiles_per_side), 0);
  std::vector<int32_t> valid_dt, norm_dt;
  valid_dt.reserve(size_t(d->num_dirty_tiles) * 2);
  for (int32_t i = 0; i < d->num_dirty_tiles; ++i) {
    int32_t tx = dirty_tiles[i * 2 + 0], ty = dirty_tiles[i * 2 + 1];
    if (tx < 0 || ty < 0 || tx >= tiles_per_side || ty >= tiles_per_side) continue;
    size_t k = size_t(ty) * size_t(tiles_per_side) + size_t(tx);
    if (!dirty_seen[k]) {
      dirty_seen[k] = 1;
      valid_dt.push_back(tx);
      valid_dt.push_back(ty);
      for (int32_t oy = -1; oy <= 1; ++oy) {
        for (int32_t ox = -1; ox <= 1; ++ox) {
          int32_t nx = tx + ox, ny = ty + oy;
          if (nx < 0 || ny < 0 || nx >= tiles_per_side || ny >= tiles_per_side) continue;
          size_t nk = size_t(ny) * size_t(tiles_per_side) + size_t(nx);
          if (!norm_seen[nk]) {
            norm_seen[nk] = 1;
            norm_dt.push_back(nx);
            norm_dt.push_back(ny);
          }
        }
      }
    }
  }
  const int32_t n_tiles = static_cast<int32_t>(valid_dt.size() / 2);
  const int32_t n_norm_tiles = static_cast<int32_t>(norm_dt.size() / 2);
  if (n_tiles < 1) return ANGELO_GPUSIM_BACKEND_CUDA;
  const size_t n_px = size_t(res) * size_t(res);
  const size_t sb = n_px * sizeof(float), rb = n_px * 3 * sizeof(float);
  const size_t dtb = size_t(n_tiles) * 2 * sizeof(int32_t);
  const size_t ntb = size_t(n_norm_tiles) * 2 * sizeof(int32_t);
  const size_t lb = size_t(d->num_layers) * sizeof(AngeloPbrLayerDesc);
  const size_t pb = (d->num_paint_slots > 0) ? (size_t(d->num_paint_slots) * n_px * 4 * sizeof(float)) : 0;

  int32_t *ddt = nullptr, *dnt = nullptr; AngeloPbrLayerDesc *dlay = nullptr;
  float *dc = nullptr, *dao = nullptr, *dth = nullptr, *dwu = nullptr, *dpr = nullptr, *dpm = nullptr;
  float *dcol = nullptr, *drgh = nullptr, *dmtl = nullptr, *dhgt = nullptr, *dnrm = nullptr;
  auto free_all = [&]() {
    auto &pool = cuda_pool();
    if (ddt) pool.release(ddt, dtb);
    if (dnt) pool.release(dnt, ntb);
    if (dlay) pool.release(dlay, lb);
    if (dc) pool.release(dc, sb);
    if (dao) pool.release(dao, sb);
    if (dth) pool.release(dth, sb);
    if (dwu) pool.release(dwu, sb);
    if (dpr) pool.release(dpr, pb);
    if (dpm) pool.release(dpm, pb);
    if (dcol) pool.release(dcol, rb);
    if (drgh) pool.release(drgh, sb);
    if (dmtl) pool.release(dmtl, sb);
    if (dhgt) pool.release(dhgt, sb);
    if (dnrm) pool.release(dnrm, rb);
  };
  ddt = static_cast<int32_t *>(cuda_pool().acquire(dtb));
  if (inout_normal_rgb && n_norm_tiles > 0) dnt = static_cast<int32_t *>(cuda_pool().acquire(ntb));
  dlay = static_cast<AngeloPbrLayerDesc *>(cuda_pool().acquire(lb));
  dcol = static_cast<float *>(cuda_pool().acquire(rb));
  drgh = static_cast<float *>(cuda_pool().acquire(sb));
  dmtl = static_cast<float *>(cuda_pool().acquire(sb));
  dhgt = static_cast<float *>(cuda_pool().acquire(sb));
  if (curv_map) dc = static_cast<float *>(cuda_pool().acquire(sb));
  if (ao_map) dao = static_cast<float *>(cuda_pool().acquire(sb));
  if (thick_map) dth = static_cast<float *>(cuda_pool().acquire(sb));
  if (world_up_map) dwu = static_cast<float *>(cuda_pool().acquire(sb));
  if (paint_rgba_stack && pb) dpr = static_cast<float *>(cuda_pool().acquire(pb));
  if (paint_rmh_stack && pb) dpm = static_cast<float *>(cuda_pool().acquire(pb));
  if (inout_normal_rgb) dnrm = static_cast<float *>(cuda_pool().acquire(rb));
  if (!ddt || !dlay || !dcol || !drgh || !dmtl || !dhgt ||
      (inout_normal_rgb && (!dnrm || !dnt)) ||
      (curv_map && !dc) || (ao_map && !dao) || (thick_map && !dth) || (world_up_map && !dwu) ||
      (paint_rgba_stack && pb && !dpr) || (paint_rmh_stack && pb && !dpm))
  {
    free_all();
    return -21;
  }
  bool up = (cudaMemcpy(ddt, valid_dt.data(), dtb, cudaMemcpyHostToDevice) == cudaSuccess &&
             (!dnt || cudaMemcpy(dnt, norm_dt.data(), ntb, cudaMemcpyHostToDevice) == cudaSuccess) &&
             cudaMemcpy(dlay, layers, lb, cudaMemcpyHostToDevice) == cudaSuccess &&
             cudaMemcpy(dcol, inout_color_rgb, rb, cudaMemcpyHostToDevice) == cudaSuccess &&
             cudaMemcpy(drgh, inout_rough, sb, cudaMemcpyHostToDevice) == cudaSuccess &&
             cudaMemcpy(dmtl, inout_metal, sb, cudaMemcpyHostToDevice) == cudaSuccess &&
             cudaMemcpy(dhgt, inout_height, sb, cudaMemcpyHostToDevice) == cudaSuccess &&
             (!dc || cudaMemcpy(dc, curv_map, sb, cudaMemcpyHostToDevice) == cudaSuccess) &&
             (!dao || cudaMemcpy(dao, ao_map, sb, cudaMemcpyHostToDevice) == cudaSuccess) &&
             (!dth || cudaMemcpy(dth, thick_map, sb, cudaMemcpyHostToDevice) == cudaSuccess) &&
             (!dwu || cudaMemcpy(dwu, world_up_map, sb, cudaMemcpyHostToDevice) == cudaSuccess) &&
             (!dpr || cudaMemcpy(dpr, paint_rgba_stack, pb, cudaMemcpyHostToDevice) == cudaSuccess) &&
             (!dpm || cudaMemcpy(dpm, paint_rmh_stack, pb, cudaMemcpyHostToDevice) == cudaSuccess) &&
             (!dnrm || cudaMemcpy(dnrm, inout_normal_rgb, rb, cudaMemcpyHostToDevice) == cudaSuccess));
  if (!up) { free_all(); return -21; }
  dim3 blk(16, 16, 1);
  dim3 grd((ts + 15) / 16, (ts + 15) / 16, n_tiles);
  cu_pbr_dirty_tiles<<<grd, blk>>>(
      ddt, dlay, dc, dao, dth, dwu, dpr, dpm, dcol, drgh, dmtl, dhgt,
      res, ts, n_tiles, d->num_layers, d->num_paint_slots,
      d->base_rgb[0], d->base_rgb[1], d->base_rgb[2], d->base_rough, d->base_metal, d->base_height);
  if (dnrm && dnt) {
    float nstr = (d->normal_strength > 0.0f) ? d->normal_strength : 2.4f;
    dim3 grd_n((ts + 15) / 16, (ts + 15) / 16, n_norm_tiles);
    cu_pbr_dirty_normals<<<grd_n, blk>>>(dnt, dhgt, dnrm, res, ts, n_norm_tiles, nstr);
  }
  bool ok = (cudaGetLastError() == cudaSuccess && cudaDeviceSynchronize() == cudaSuccess &&
             cudaMemcpy(inout_color_rgb, dcol, rb, cudaMemcpyDeviceToHost) == cudaSuccess &&
             cudaMemcpy(inout_rough, drgh, sb, cudaMemcpyDeviceToHost) == cudaSuccess &&
             cudaMemcpy(inout_metal, dmtl, sb, cudaMemcpyDeviceToHost) == cudaSuccess &&
             cudaMemcpy(inout_height, dhgt, sb, cudaMemcpyDeviceToHost) == cudaSuccess &&
             (!dnrm || cudaMemcpy(inout_normal_rgb, dnrm, rb, cudaMemcpyDeviceToHost) == cudaSuccess));
  free_all();
  return ok ? ANGELO_GPUSIM_BACKEND_CUDA : -23;
}

/* ==================== v4.1.0 SNOW TRACKS HEIGHTFIELD KERNELS (CUDA + HIP) ==================== */

__device__ inline float cu_st_clamp(float x, float lo, float hi) { return x < lo ? lo : (x > hi ? hi : x); }
__device__ inline float cu_st_ss(float a, float b, float x) {
  float t = cu_st_clamp((x - a) / (b - a), 0.0f, 1.0f);
  return t * t * (3.0f - 2.0f * t);
}
__device__ inline float cu_st_hash2(int32_t x, int32_t y) {
  uint32_t h = uint32_t(x) * 374761393u + uint32_t(y) * 668265263u;
  h = (h ^ (h >> 13u)) * 1274126177u;
  return float((h ^ (h >> 16u)) & 0x00FFFFFFu) / 16777216.0f;
}
__device__ inline float cu_st_wave(float px, float py) {
  int32_t ix = int32_t(floorf(px)), iy = int32_t(floorf(py));
  float fx = px - float(ix), fy = py - float(iy);
  float ux = fx * fx * (3.0f - 2.0f * fx), uy = fy * fy * (3.0f - 2.0f * fy);
  float a = cu_st_hash2(ix, iy), b = cu_st_hash2(ix + 1, iy);
  float c = cu_st_hash2(ix, iy + 1), d = cu_st_hash2(ix + 1, iy + 1);
  return ((a + (b - a) * ux) + ((c + (d - c) * ux) - (a + (b - a) * ux)) * uy) * 2.0f - 1.0f;
}
__device__ inline float cu_st_layered(float px, float py, int32_t oct) {
  float sum = 0.0f, amp = 0.5f, freq = 1.0f;
  for (int32_t i = 0; i < oct; ++i) {
    sum += amp * cu_st_wave(px * freq + 17.3f * float(i), py * freq + 31.7f * float(i));
    freq *= 2.03f; amp *= 0.5f;
  }
  return sum;
}
__device__ inline float cu_st_boot_sole(float qx, float qy) {
  float tx = qx - 0.006f * (1.0f - qy * 6.0f), ty = fmaxf(0.0f, fabsf(qy - 0.062f) - 0.045f);
  float toe = sqrtf(tx * tx + ty * ty) - 0.048f;
  float hy = fmaxf(0.0f, fabsf(qy + 0.098f) - 0.018f);
  float heel = sqrtf(qx * qx + hy * hy) - 0.036f;
  float arch = fmaxf(fabsf(qx) - 0.027f, fabsf(qy + 0.03f) - 0.06f);
  return fminf(fminf(toe, heel), arch);
}

__global__ void cu_snow_tracks_press(const int32_t *tiles, const AngeloSnowStamp *stamps,
                                     const float *base_h, float *state_rgba,
                                     int32_t res, int32_t ts, int32_t n_tiles, int32_t n_stamps,
                                     float cx, float cy, float area, float wet_amb)
{
  int32_t bt = (ts + 15) / 16;
  int32_t ti = int32_t(blockIdx.x) / bt;
  if (ti >= n_tiles) return;
  int32_t lx = (int32_t(blockIdx.x) % bt) * 16 + int32_t(threadIdx.x);
  int32_t ly = int32_t(blockIdx.y) * 16 + int32_t(threadIdx.y);
  if (lx >= ts || ly >= ts) return;
  int32_t x = tiles[ti * 2 + 0] * ts + lx, y = tiles[ti * 2 + 1] * ts + ly;
  if (x < 0 || y < 0 || x >= res || y >= res) return;
  size_t idx = size_t(y) * size_t(res) + size_t(x);
  float px = ((float(x) + 0.5f) / float(res) - 0.5f) * area + cx;
  float py = ((float(y) + 0.5f) / float(res) - 0.5f) * area + cy;
  float base = base_h ? base_h[idx] : 0.0f;
  float height = base + state_rgba[idx * 4 + 0], comp = state_rgba[idx * 4 + 1];
  float loose = state_rgba[idx * 4 + 2], wet = state_rgba[idx * 4 + 3];
  float rough = 0.30f + 1.15f * cu_st_ss(-0.5f, 0.6f, cu_st_layered(px * 3.6f, py * 3.6f, 3)) +
                0.30f * cu_st_layered(px * 11.0f, py * 11.0f, 3);
  for (int32_t si = 0; si < n_stamps; ++si) {
    AngeloSnowStamp S = stamps[si];
    float radius = S.radius, pres = cu_st_clamp(S.pressure > 0.0f ? S.pressure : 1.0f, 0.1f, 4.0f);
    if (radius < 0.0f) {
      float cs = cosf(S.yaw_rad), sn = sinf(S.yaw_rad);
      float dx = px - S.start_xyz[0], dy = py - S.start_xyz[1];
      float qx = cs * dx + sn * dy, qy = -sn * dx + cs * dy;
      if (radius < -1.5f) qx = -qx;
      float edge = cu_st_boot_sole(qx, qy) + 0.006f * cu_st_wave(px * 13.0f, py * 13.0f) +
                   0.0012f * cu_st_wave(px * 41.0f, py * 41.0f);
      float ahead = cu_st_ss(0.0f, 0.16f, qy);
      float tread = 0.006f * cu_st_ss(0.0f, 0.5f, sinf(qy * 260.0f + 2.2f * fabsf(qx) * 60.0f)) *
                    cu_st_ss(0.0f, -0.010f, edge);
      float floor1 = S.start_xyz[2] + tread + 0.05f * qy - 0.015f * (pres - 1.0f);
      if (edge < 0.0f && height > floor1) {
        float sink = height - floor1;
        comp = fmaxf(comp, cu_st_ss(0.0f, 0.05f, sink) * cu_st_clamp(pres, 0.5f, 1.5f));
        height = height + (floor1 - height) * cu_st_ss(0.0f, -0.016f, edge);
        wet = fmaxf(wet, cu_st_clamp(wet_amb + 0.25f * sink * 10.0f, 0.0f, 1.0f));
      } else if (edge < 0.13f && edge > 0.0f) {
        float outward = edge / (0.026f + 0.022f * ahead);
        float ragged = 0.25f + 0.55f * fminf(1.7f, rough * rough) +
                       0.7f * fmaxf(0.0f, cu_st_layered(px * 34.0f, py * 34.0f, 2));
        ragged *= cu_st_ss(0.13f, 0.035f, edge + 0.03f * cu_st_layered(px * 9.0f, py * 9.0f, 2));
        height += (0.007f + 0.009f * ahead) * outward * expf(1.0f - outward) * ragged * pres;
        loose = fminf(1.0f, loose + 0.60f * expf(-outward * 0.7f) * ragged);
      }
      continue;
    }
    float wx = S.end_xyz[0] - S.start_xyz[0], wy = S.end_xyz[1] - S.start_xyz[1];
    float wlen2 = wx * wx + wy * wy;
    float along = cu_st_clamp(((px - S.start_xyz[0]) * wx + (py - S.start_xyz[1]) * wy) / fmaxf(wlen2, 1e-9f), 0.0f, 1.0f);
    float mx = S.start_xyz[0] + wx * along, my = S.start_xyz[1] + wy * along;
    float mz = S.start_xyz[2] + (S.end_xyz[2] - S.start_xyz[2]) * along;
    float dist = sqrtf((px - mx) * (px - mx) + (py - my) * (py - my));
    dist += 0.06f * cu_st_layered(px * 3.1f, py * 3.1f, 3) * cu_st_ss(0.45f, 0.95f, dist / fmaxf(radius, 1e-4f));
    float moved = sqrtf(wlen2), dropped = fmaxf(0.0f, S.start_xyz[2] - S.end_xyz[2]);
    float deep = fmaxf(0.0f, base - (S.end_xyz[2] - radius)) * pres;
    float rd = fmaxf(0.0f, radius - deep);
    float mouth = sqrtf(fmaxf(1e-6f, radius * radius - rd * rd));
    if (dist < radius) {
      float under = mz - sqrtf(fmaxf(0.0f, radius * radius - dist * dist));
      if (height > under) {
        float sink = height - under;
        comp = fmaxf(comp, 0.35f * cu_st_ss(0.0f, 0.06f, sink) * pres);
        loose *= 0.82f; height = under;
        wet = fmaxf(wet, cu_st_clamp(wet_amb + 0.18f * sink * 10.0f, 0.0f, 1.0f));
      }
    }
    float outward = (dist - mouth * 0.96f) / (0.012f + mouth * 0.54f);
    if (outward > 0.0f && outward < 6.0f && deep > 0.002f) {
      float pile = outward * expf(1.0f - outward) * fmaxf(0.0f, rough);
      float share = deep * moved / (2.0f * mouth) * 0.17f + dropped * 0.26f;
      height += pile * share;
      loose = fminf(1.0f, loose + pile * share * 40.0f);
    }
  }
  state_rgba[idx * 4 + 0] = height - base;
  state_rgba[idx * 4 + 1] = cu_st_clamp(comp, 0.0f, 1.0f);
  state_rgba[idx * 4 + 2] = cu_st_clamp(loose, 0.0f, 1.0f);
  state_rgba[idx * 4 + 3] = cu_st_clamp(wet, 0.0f, 1.0f);
}

__global__ void cu_snow_tracks_slump(const int32_t *tiles, const float *base_h,
                                     const float *in_st, float *out_st,
                                     int32_t res, int32_t ts, int32_t n_tiles,
                                     float cx, float cy, float area, float repose_scale)
{
  int32_t bt = (ts + 15) / 16;
  int32_t ti = int32_t(blockIdx.x) / bt;
  if (ti >= n_tiles) return;
  int32_t lx = (int32_t(blockIdx.x) % bt) * 16 + int32_t(threadIdx.x);
  int32_t ly = int32_t(blockIdx.y) * 16 + int32_t(threadIdx.y);
  if (lx >= ts || ly >= ts) return;
  int32_t x = tiles[ti * 2 + 0] * ts + lx, y = tiles[ti * 2 + 1] * ts + ly;
  if (x < 0 || y < 0 || x >= res || y >= res) return;
  size_t idx = size_t(y) * size_t(res) + size_t(x);
  float cell = area / float(res);
  float px = ((float(x) + 0.5f) / float(res) - 0.5f) * area + cx;
  float py = ((float(y) + 0.5f) / float(res) - 0.5f) * area + cy;
  float h_here = (base_h ? base_h[idx] : 0.0f) + in_st[idx * 4 + 0];
  float c_here = in_st[idx * 4 + 1], l_here = in_st[idx * 4 + 2];
  const int32_t dx[8] = {1, -1, 0, 0, 1, -1, 1, -1};
  const int32_t dy[8] = {0, 0, 1, -1, 1, -1, -1, 1};
  const float ds[8] = {1.0f, 1.0f, 1.0f, 1.0f, 1.41421356f, 1.41421356f, 1.41421356f, 1.41421356f};
  float gained = 0.0f;
  for (int32_t k = 0; k < 8; ++k) {
    int32_t nx = max(0, min(res - 1, x + dx[k])), ny = max(0, min(res - 1, y + dy[k]));
    size_t nidx = size_t(ny) * size_t(res) + size_t(nx);
    float drop = ((base_h ? base_h[nidx] : 0.0f) + in_st[nidx * 4 + 0]) - h_here;
    float firm = fmaxf(c_here, in_st[nidx * 4 + 1]);
    float loose = cu_st_ss(0.15f, 0.7f, fmaxf(l_here, in_st[nidx * 4 + 2])) * (1.0f - firm);
    float holds = 0.8f + 0.55f * cu_st_ss(-0.4f, 0.4f,
        cu_st_layered((px + float(dx[k]) * cell * 0.5f) * 3.5f + 9.0f,
                      (py + float(dy[k]) * cell * 0.5f) * 3.5f + 9.0f, 3));
    float lim = ((holds + 2.2f * firm * firm) * (1.0f - loose) + 0.72f * loose) * repose_scale * cell * ds[k];
    float slides = fmaxf(0.0f, fabsf(drop) - lim) * 0.12f;
    gained += (drop >= 0.0f ? slides : -slides);
  }
  out_st[idx * 4 + 0] = in_st[idx * 4 + 0] + gained;
  out_st[idx * 4 + 1] = c_here;
  out_st[idx * 4 + 2] = cu_st_clamp(l_here + fabsf(gained) * 90.0f, 0.0f, 1.0f);
  out_st[idx * 4 + 3] = in_st[idx * 4 + 3];
}

__global__ void cu_snow_tracks_refill(const int32_t *tiles, const float *in_st, float *out_st,
                                      int32_t res, int32_t ts, int32_t n_tiles,
                                      float cx, float cy, float area, float wx, float wy,
                                      float refill, float wet_amb)
{
  int32_t bt = (ts + 15) / 16;
  int32_t ti = int32_t(blockIdx.x) / bt;
  if (ti >= n_tiles) return;
  int32_t lx = (int32_t(blockIdx.x) % bt) * 16 + int32_t(threadIdx.x);
  int32_t ly = int32_t(blockIdx.y) * 16 + int32_t(threadIdx.y);
  if (lx >= ts || ly >= ts) return;
  int32_t x = tiles[ti * 2 + 0] * ts + lx, y = tiles[ti * 2 + 1] * ts + ly;
  if (x < 0 || y < 0 || x >= res || y >= res) return;
  size_t idx = size_t(y) * size_t(res) + size_t(x);
  float cell = area / float(res);
  float px = ((float(x) + 0.5f) / float(res) - 0.5f) * area + cx;
  float py = ((float(y) + 0.5f) / float(res) - 0.5f) * area + cy;
  float tr = in_st[idx * 4 + 0], tg = in_st[idx * 4 + 1], tb = in_st[idx * 4 + 2], ta = in_st[idx * 4 + 3];
  float around = 0.0f;
  for (int32_t k = 0; k < 8; ++k) {
    float a = float(k) * 0.78539816f;
    int32_t nx = max(0, min(res - 1, int32_t(rintf(float(x) + cosf(a) * 3.0f))));
    int32_t ny = max(0, min(res - 1, int32_t(rintf(float(y) + sinf(a) * 3.0f))));
    around += in_st[(size_t(ny) * size_t(res) + size_t(nx)) * 4 + 0] * 0.125f;
  }
  float shelter = 0.0f;
  for (int32_t s = 1; s <= 5; ++s) {
    float dp = (float(s) * 0.035f) / cell;
    int32_t nx = max(0, min(res - 1, int32_t(rintf(float(x) - wx * dp))));
    int32_t ny = max(0, min(res - 1, int32_t(rintf(float(y) - wy * dp))));
    shelter = fmaxf(shelter, in_st[(size_t(ny) * size_t(res) + size_t(nx)) * 4 + 0] - tr);
  }
  float fill = refill * (0.35f + 5.0f * cu_st_ss(0.0f, 0.09f, shelter)) * (1.0f + 0.6f * cu_st_wave(px * 5.0f, py * 5.0f));
  tr = tr + (around - tr) * fminf(0.6f, refill * 2.4f);
  tr += (tr < 0.0f) ? fminf(-tr, fill * 0.085f) : -fminf(tr, refill * tr * 0.55f);
  out_st[idx * 4 + 0] = tr;
  out_st[idx * 4 + 1] = fmaxf(0.0f, tg - refill * 1.4f);
  out_st[idx * 4 + 2] = fmaxf(0.0f, tb - refill * 1.5f);
  out_st[idx * 4 + 3] = fmaxf(wet_amb, ta - refill * 0.8f);
}

int32_t angelo_gpu_sim_cuda_snow_tracks(const AngeloSnowTracksDesc *d,
                                        const int32_t *dirty_tiles,
                                        const AngeloSnowStamp *stamps,
                                        const float *base_height,
                                        float *inout_state_rgba)
{
  if (!d || !inout_state_rgba || d->res < 16 || d->res > 4096) return -1;
  int dev_count = 0;
  if (cudaGetDeviceCount(&dev_count) != cudaSuccess || dev_count < 1) return -20;
  const int32_t res = d->res;
  const int32_t ts = std::max(8, std::min(128, d->tile_size > 0 ? d->tile_size : 32));
  const int32_t grid_tiles = (res + ts - 1) / ts;
  std::vector<int32_t> valid_dt;
  if (dirty_tiles && d->num_dirty_tiles > 0) {
    std::vector<uint8_t> seen(size_t(grid_tiles) * size_t(grid_tiles), 0u);
    for (int32_t i = 0; i < d->num_dirty_tiles; ++i) {
      int32_t tx = dirty_tiles[i * 2 + 0], ty = dirty_tiles[i * 2 + 1];
      if (tx < 0 || ty < 0 || tx >= grid_tiles || ty >= grid_tiles) continue;
      size_t k = size_t(ty) * size_t(grid_tiles) + size_t(tx);
      if (!seen[k]) { seen[k] = 1u; valid_dt.push_back(tx); valid_dt.push_back(ty); }
    }
  } else {
    for (int32_t ty = 0; ty < grid_tiles; ++ty)
      for (int32_t tx = 0; tx < grid_tiles; ++tx) { valid_dt.push_back(tx); valid_dt.push_back(ty); }
  }
  const int32_t n_tiles = int32_t(valid_dt.size() / 2u);
  if (n_tiles < 1) return ANGELO_GPUSIM_BACKEND_CUDA;
  if (d->num_stamps > 256) return -2;
  const int32_t n_stamps = (stamps && d->num_stamps > 0) ? d->num_stamps : 0;
  const size_t n_px = size_t(res) * size_t(res);
  const size_t st_b = n_px * 4u * sizeof(float), dt_b = size_t(n_tiles) * 2u * sizeof(int32_t);
  const size_t sp_b = std::max<size_t>(sizeof(AngeloSnowStamp), size_t(n_stamps) * sizeof(AngeloSnowStamp));
  const size_t bh_b = base_height ? (n_px * sizeof(float)) : 0u;
  int32_t *ddt = static_cast<int32_t *>(cuda_pool().acquire(dt_b));
  AngeloSnowStamp *dsp = static_cast<AngeloSnowStamp *>(cuda_pool().acquire(sp_b));
  float *dbh = base_height ? static_cast<float *>(cuda_pool().acquire(bh_b)) : nullptr;
  float *da = static_cast<float *>(cuda_pool().acquire(st_b));
  float *db = static_cast<float *>(cuda_pool().acquire(st_b));
  auto free_all = [&]() {
    auto &pool = cuda_pool();
    if (ddt) pool.release(ddt, dt_b);
    if (dsp) pool.release(dsp, sp_b);
    if (dbh) pool.release(dbh, bh_b);
    if (da) pool.release(da, st_b);
    if (db) pool.release(db, st_b);
  };
  if (!ddt || !dsp || !da || !db || (base_height && !dbh)) { free_all(); return -21; }
  bool up = (cudaMemcpy(ddt, valid_dt.data(), dt_b, cudaMemcpyHostToDevice) == cudaSuccess &&
             (n_stamps == 0 || cudaMemcpy(dsp, stamps, size_t(n_stamps) * sizeof(AngeloSnowStamp), cudaMemcpyHostToDevice) == cudaSuccess) &&
             (!dbh || cudaMemcpy(dbh, base_height, bh_b, cudaMemcpyHostToDevice) == cudaSuccess) &&
             cudaMemcpy(da, inout_state_rgba, st_b, cudaMemcpyHostToDevice) == cudaSuccess &&
             cudaMemcpy(db, inout_state_rgba, st_b, cudaMemcpyHostToDevice) == cudaSuccess);
  if (!up) { free_all(); return -21; }
  float wx = d->wind_xy[0], wy = d->wind_xy[1], wl = std::sqrt(wx * wx + wy * wy);
  if (wl < 1e-5f) { wx = 0.93f; wy = 0.37f; wl = 1.0f; }
  wx /= wl; wy /= wl;
  const float area = std::max(0.1f, d->area_size_m);
  const float wet_amb = std::max(0.0f, std::min(1.0f, d->snow_wetness));
  const float repose = std::max(0.4f, std::min(2.5f, d->repose_scale > 0.0f ? d->repose_scale : 1.0f));
  const float refill = std::max(0.0f, std::min(1.0f, d->refill_amount));
  const int32_t slump_steps = std::max(0, std::min(8, d->slump_steps));
  const int32_t bt = (ts + 15) / 16;
  dim3 blk(16, 16, 1), grd(uint32_t(bt * n_tiles), uint32_t(bt), 1u);
  float *cur = da, *nxt = db;
  bool ok = true;
  if (n_stamps > 0) {
    cu_snow_tracks_press<<<grd, blk>>>(ddt, dsp, dbh, cur, res, ts, n_tiles, n_stamps,
                                       d->area_center_xy[0], d->area_center_xy[1], area, wet_amb);
    ok = ok && (cudaGetLastError() == cudaSuccess);
    if (ok && (slump_steps > 0 || refill > 1e-6f)) {
      ok = (cudaMemcpy(nxt, cur, st_b, cudaMemcpyDeviceToDevice) == cudaSuccess);
    }
  }
  for (int32_t s = 0; ok && s < slump_steps; ++s) {
    cu_snow_tracks_slump<<<grd, blk>>>(ddt, dbh, cur, nxt, res, ts, n_tiles,
                                       d->area_center_xy[0], d->area_center_xy[1], area, repose);
    ok = ok && (cudaGetLastError() == cudaSuccess);
    std::swap(cur, nxt);
  }
  if (ok && refill > 1e-6f) {
    cu_snow_tracks_refill<<<grd, blk>>>(ddt, cur, nxt, res, ts, n_tiles,
                                        d->area_center_xy[0], d->area_center_xy[1], area, wx, wy, refill, wet_amb);
    ok = ok && (cudaGetLastError() == cudaSuccess);
    std::swap(cur, nxt);
  }
  const cudaError_t sync_err = cudaDeviceSynchronize();
  ok = ok && (sync_err == cudaSuccess);
  if (ok) {
    ok = (cudaMemcpy(inout_state_rgba, cur, st_b, cudaMemcpyDeviceToHost) == cudaSuccess);
  }
  free_all();
  return ok ? ANGELO_GPUSIM_BACKEND_CUDA : -23;
}

}  // extern "C"

#endif  /* ANGELO_GPUSIM_HAS_CUDA */
