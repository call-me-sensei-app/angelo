/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later */

#ifdef ANGELO_GPUSIM_HAS_CUDA

#include "angelo_gpu_sim_api.h"

#include <cuda_runtime.h>
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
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
  float d = dens[i], t = temp[i], fl = fuel[i];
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
  dens[i] = d; temp[i] = t; fuel[i] = fl;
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

int32_t angelo_gpu_sim_cuda_smoke(const AngeloSmokeDesc *d, float *out_dens, float *out_temp, float *out_max_div)
{
  const int n = d->grid_res;
  const size_t bytes = size_t(n) * size_t(n) * size_t(n) * sizeof(float);
  const float cell = d->domain_size_m / float(n);
  const float er = std::max(cell * 1.1f, d->emitter_radius);
  float *u = nullptr, *v = nullptr, *w = nullptr, *u2 = nullptr, *v2 = nullptr, *w2 = nullptr;
  float *dens = nullptr, *temp = nullptr, *fuel = nullptr, *tmp = nullptr, *div = nullptr, *p0 = nullptr, *p1 = nullptr;
  float *wx = nullptr, *wy = nullptr, *wz = nullptr, *omag = nullptr;
  auto free_all = [&]() {
    for (float *ptr : {u, v, w, u2, v2, w2, dens, temp, fuel, tmp, div, p0, p1, wx, wy, wz, omag}) {
      if (ptr) cudaFree(ptr);
    }
  };
  auto alloc_z = [&](float **pp) -> bool {
    return cudaMalloc(pp, bytes) == cudaSuccess && cudaMemset(*pp, 0, bytes) == cudaSuccess;
  };
  if (!alloc_z(&u) || !alloc_z(&v) || !alloc_z(&w) || !alloc_z(&u2) || !alloc_z(&v2) || !alloc_z(&w2) ||
      !alloc_z(&dens) || !alloc_z(&temp) || !alloc_z(&fuel) || !alloc_z(&tmp) || !alloc_z(&div) ||
      !alloc_z(&p0) || !alloc_z(&p1) || !alloc_z(&wx) || !alloc_z(&wy) || !alloc_z(&wz) || !alloc_z(&omag)) {
    free_all();
    return -21;
  }
  dim3 blk(4, 4, 4), grd((n + 3) / 4, (n + 3) / 4, (n + 3) / 4);
  const float dec_d = std::exp(-0.1f * d->dt), dec_t = std::exp(-std::max(0.0f, d->cooling_rate) * d->dt), dec_f = std::exp(-0.15f * d->dt);
  for (int f = 0; f < d->frames; ++f) {
    float inj = (!d->is_fire || f < std::max(4, d->frames / 2)) ? 1.0f : 0.25f;
    cu_smoke_inject_burn<<<grd, blk>>>(u, v, w, dens, temp, fuel, n, d->is_fire, d->domain_size_m, cell, d->dt,
                                       d->buoyancy, d->fuel_rate, inj, er * er, d->emitter_pos[0], d->emitter_pos[1], d->emitter_pos[2]);
    if (d->vorticity > 1e-5f) {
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
  if (out_max_div) *out_max_div = 0.0f;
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

__global__ void cu_xpbd_strand_substep(float *pos, float *vel, const float *rest_lens, const float *spheres,
                                       int ns, int np, int iters, int nsph, float dt, float inv_dt, float damp,
                                       float alpha_s, float alpha_b, float floor_z,
                                       float gx, float gy, float gz, float wx, float wy, float wz)
{
  int s = blockIdx.x * blockDim.x + threadIdx.x;
  if (s >= ns) return;
  int base = s * np * 3, rbase = s * (np - 1);
  float px[128], py[128], pz[128], ox[128], oy[128], oz[128];
  for (int i = 0; i < np; ++i) {
    ox[i] = px[i] = pos[base + i * 3 + 0];
    oy[i] = py[i] = pos[base + i * 3 + 1];
    oz[i] = pz[i] = pos[base + i * 3 + 2];
    if (i > 0) {
      float vx = (vel[base + i * 3 + 0] + (gx + wx) * dt) * damp;
      float vy = (vel[base + i * 3 + 1] + (gy + wy) * dt) * damp;
      float vz = (vel[base + i * 3 + 2] + (gz + wz) * dt) * damp;
      px[i] += vx * dt; py[i] += vy * dt; pz[i] += vz * dt;
    }
  }
  for (int it = 0; it < iters; ++it) {
    for (int i = 0; i < np - 1; ++i) {
      float w0 = (i == 0) ? 0.0f : 1.0f;
      float dx = px[i + 1] - px[i], dy = py[i + 1] - py[i], dz = pz[i + 1] - pz[i];
      float len = sqrtf(dx * dx + dy * dy + dz * dz);
      if (len > 1e-6f) {
        float err = (len - rest_lens[rbase + i]) / ((w0 + 1.0f + alpha_s) * len);
        px[i] += w0 * err * dx; py[i] += w0 * err * dy; pz[i] += w0 * err * dz;
        px[i + 1] -= err * dx; py[i + 1] -= err * dy; pz[i + 1] -= err * dz;
      }
    }
    for (int i = 0; i < np - 2; ++i) {
      float w0 = (i == 0) ? 0.0f : 1.0f;
      float rest2 = rest_lens[rbase + i] + rest_lens[rbase + i + 1];
      float dx = px[i + 2] - px[i], dy = py[i + 2] - py[i], dz = pz[i + 2] - pz[i];
      float len = sqrtf(dx * dx + dy * dy + dz * dz);
      if (len > 1e-6f && len < rest2) {
        float err = (len - rest2) / ((w0 + 1.0f + alpha_b) * len);
        px[i] += w0 * err * dx; py[i] += w0 * err * dy; pz[i] += w0 * err * dz;
        px[i + 2] -= err * dx; py[i + 2] -= err * dy; pz[i + 2] -= err * dz;
      }
    }
    for (int i = 1; i < np; ++i) {
      if (pz[i] < floor_z) pz[i] = floor_z;
      for (int k = 0; k < nsph; ++k) {
        float cx = spheres[k * 4 + 0], cy = spheres[k * 4 + 1], cz = spheres[k * 4 + 2], cr = spheres[k * 4 + 3];
        float rx = px[i] - cx, ry = py[i] - cy, rz = pz[i] - cz, d = sqrtf(rx * rx + ry * ry + rz * rz);
        if (d < cr && d > 1e-6f) { float sc = cr / d; px[i] = cx + rx * sc; py[i] = cy + ry * sc; pz[i] = cz + rz * sc; }
      }
    }
  }
  for (int i = 0; i < np; ++i) {
    pos[base + i * 3 + 0] = px[i]; pos[base + i * 3 + 1] = py[i]; pos[base + i * 3 + 2] = pz[i];
    if (i > 0) {
      vel[base + i * 3 + 0] = fminf(25.0f, fmaxf(-25.0f, (px[i] - ox[i]) * inv_dt));
      vel[base + i * 3 + 1] = fminf(25.0f, fmaxf(-25.0f, (py[i] - oy[i]) * inv_dt));
      vel[base + i * 3 + 2] = fminf(25.0f, fmaxf(-25.0f, (pz[i] - oz[i]) * inv_dt));
    }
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
    if (dist < orad + radius * 2.0f && dist > 1e-5f) {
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
  float *pos = nullptr, *vel = nullptr, *rl = nullptr, *sph = nullptr;
  auto free_all = [&]() { for (float *p : {pos, vel, rl, sph}) if (p) cudaFree(p); };
  if (cudaMalloc(&pos, bp) != cudaSuccess || cudaMalloc(&vel, bp) != cudaSuccess || cudaMalloc(&rl, br) != cudaSuccess) {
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
        pos, vel, rl, sph, d->num_strands, d->pts_per_strand, d->iters, ns_c, sdt, inv_dt, damp, as, ab, d->floor_z,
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

}  // extern "C"

#endif  /* ANGELO_GPUSIM_HAS_CUDA */
