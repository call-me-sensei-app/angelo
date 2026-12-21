/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "angelo_gpu_sim_api.h"
#include "gpu_sim_internal.h"
#include "gpu_sim_parallel.hh"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <thread>
#include <vector>

#ifdef __APPLE__
extern "C" {
int32_t angelo_gpu_sim_metal_available(char *name_out, int32_t name_cap, int32_t *max_tpg_out);
int32_t angelo_gpu_sim_metal_smoke(const AngeloSmokeDesc *desc,
                                   float *out_dens,
                                   float *out_temp,
                                   float *out_max_div);
int32_t angelo_gpu_sim_metal_liquid(const AngeloLiquidDesc *desc,
                                    float *inout_pos,
                                    float *inout_vel,
                                    const float *collider_tris,
                                    int32_t num_collider_tris,
                                    int32_t *out_col_hits);
int32_t angelo_gpu_sim_metal_erosion(const AngeloErosionDesc *desc,
                                     float *inout_h,
                                     float *out_flow,
                                     float *out_cliff,
                                     float *out_sed);
int32_t angelo_gpu_sim_metal_proctex(const AngeloProcTexDesc *desc,
                                     float *out_alb,
                                     float *out_h,
                                     float *out_rgh,
                                     float *out_nrm);
}
#endif

#ifdef ANGELO_GPUSIM_HAS_CUDA
extern "C" {
int32_t angelo_gpu_sim_cuda_available(char *name_out, int32_t name_cap, int32_t *max_tpg_out);
int32_t angelo_gpu_sim_cuda_smoke(const AngeloSmokeDesc *desc,
                                  float *out_dens,
                                  float *out_temp,
                                  float *out_max_div);
int32_t angelo_gpu_sim_cuda_liquid(const AngeloLiquidDesc *desc,
                                   float *inout_pos,
                                   float *inout_vel,
                                   const float *collider_tris,
                                   int32_t num_collider_tris,
                                   int32_t *out_col_hits);
int32_t angelo_gpu_sim_cuda_erosion(const AngeloErosionDesc *desc,
                                    float *inout_h,
                                    float *out_flow,
                                    float *out_cliff,
                                    float *out_sed);
int32_t angelo_gpu_sim_cuda_proctex(const AngeloProcTexDesc *desc,
                                    float *out_alb,
                                    float *out_h,
                                    float *out_rgh,
                                    float *out_nrm);
}
#endif

namespace {

constexpr float kPi = 3.14159265358979323846f;
constexpr int32_t kHashSize = 16384;
constexpr int32_t kHashMask = kHashSize - 1;
constexpr int32_t kMaxBucket = 32;

inline float clampf(float v, float lo, float hi)
{
  return v < lo ? lo : (v > hi ? hi : v);
}

inline int32_t idx3(int32_t x, int32_t y, int32_t z, int32_t n)
{
  return (z * n + y) * n + x;
}

inline uint32_t hash3(int32_t gx, int32_t gy, int32_t gz)
{
  uint32_t h = uint32_t(gx) * 73856093u ^ uint32_t(gy) * 19349663u ^ uint32_t(gz) * 83492791u;
  return h & uint32_t(kHashMask);
}

static void advect_trilinear_cpu(const std::vector<float> &src,
                                 const std::vector<float> &u,
                                 const std::vector<float> &v,
                                 const std::vector<float> &w,
                                 std::vector<float> &dst,
                                 float dt,
                                 int32_t n,
                                 float cell,
                                 float decay)
{
  const float inv_c = dt / std::max(1e-6f, cell);
  const float fmax = float(n - 1);
  angelo_gpu_sim::parallel_for(n, [&](int32_t zs, int32_t ze) {
    for (int32_t z = zs; z < ze; ++z) {
      for (int32_t y = 0; y < n; ++y) {
        for (int32_t x = 0; x < n; ++x) {
          const int32_t i = idx3(x, y, z, n);
          const float sx = clampf(float(x) - inv_c * u[i], 0.0f, fmax);
          const float sy = clampf(float(y) - inv_c * v[i], 0.0f, fmax);
          const float sz = clampf(float(z) - inv_c * w[i], 0.0f, fmax);
          const int32_t x0 = std::min(int32_t(sx), std::max(0, n - 2));
          const int32_t y0 = std::min(int32_t(sy), std::max(0, n - 2));
          const int32_t z0 = std::min(int32_t(sz), std::max(0, n - 2));
          const int32_t x1 = std::min(x0 + 1, n - 1);
          const int32_t y1 = std::min(y0 + 1, n - 1);
          const int32_t z1 = std::min(z0 + 1, n - 1);
          const float tx = sx - float(x0);
          const float ty = sy - float(y0);
          const float tz = sz - float(z0);
          const float c00 = src[idx3(x0, y0, z0, n)] * (1.0f - tx) + src[idx3(x1, y0, z0, n)] * tx;
          const float c10 = src[idx3(x0, y1, z0, n)] * (1.0f - tx) + src[idx3(x1, y1, z0, n)] * tx;
          const float c01 = src[idx3(x0, y0, z1, n)] * (1.0f - tx) + src[idx3(x1, y0, z1, n)] * tx;
          const float c11 = src[idx3(x0, y1, z1, n)] * (1.0f - tx) + src[idx3(x1, y1, z1, n)] * tx;
          const float c0 = c00 * (1.0f - ty) + c10 * ty;
          const float c1 = c01 * (1.0f - ty) + c11 * ty;
          dst[i] = (c0 * (1.0f - tz) + c1 * tz) * decay;
        }
      }
    }
  }, 2);
}

static float project_cpu(std::vector<float> &u,
                         std::vector<float> &v,
                         std::vector<float> &w,
                         std::vector<float> &div,
                         std::vector<float> &p0,
                         std::vector<float> &p1,
                         int32_t n,
                         float cell,
                         int32_t iters)
{
  const int32_t n3 = n * n * n;
  std::fill(div.begin(), div.end(), 0.0f);
  std::fill(p0.begin(), p0.end(), 0.0f);
  const float inv_2c = 0.5f / std::max(1e-6f, cell);
  const float h_half = -0.5f * cell;
  if (n > 2) {
    for (int32_t z = 1; z < n - 1; ++z) {
      for (int32_t y = 1; y < n - 1; ++y) {
        for (int32_t x = 1; x < n - 1; ++x) {
          div[idx3(x, y, z, n)] = h_half * (
              (u[idx3(x + 1, y, z, n)] - u[idx3(x - 1, y, z, n)]) +
              (v[idx3(x, y + 1, z, n)] - v[idx3(x, y - 1, z, n)]) +
              (w[idx3(x, y, z + 1, n)] - w[idx3(x, y, z - 1, n)]));
        }
      }
    }
    for (int32_t it = 0; it < iters; ++it) {
      for (int32_t z = 0; z < n; ++z) {
        for (int32_t y = 0; y < n; ++y) {
          for (int32_t x = 0; x < n; ++x) {
            if (x > 0 && x < n - 1 && y > 0 && y < n - 1 && z > 0 && z < n - 1) {
              const int32_t i = idx3(x, y, z, n);
              p1[i] = (div[i] + p0[idx3(x - 1, y, z, n)] + p0[idx3(x + 1, y, z, n)] +
                       p0[idx3(x, y - 1, z, n)] + p0[idx3(x, y + 1, z, n)] +
                       p0[idx3(x, y, z - 1, n)] + p0[idx3(x, y, z + 1, n)]) *
                      (1.0f / 6.0f);
            }
            else {
              const int32_t cx = clampf(float(x), 1.0f, float(n - 2));
              const int32_t cy = clampf(float(y), 1.0f, float(n - 2));
              const int32_t cz = clampf(float(z), 1.0f, float(n - 2));
              p1[idx3(x, y, z, n)] = p0[idx3(cx, cy, cz, n)];
            }
          }
        }
      }
      p0.swap(p1);
    }
    for (int32_t z = 0; z < n; ++z) {
      for (int32_t y = 0; y < n; ++y) {
        for (int32_t x = 0; x < n; ++x) {
          const int32_t i = idx3(x, y, z, n);
          if (x > 0 && x < n - 1 && y > 0 && y < n - 1 && z > 0 && z < n - 1) {
            u[i] -= inv_2c * (p0[idx3(x + 1, y, z, n)] - p0[idx3(x - 1, y, z, n)]);
            v[i] -= inv_2c * (p0[idx3(x, y + 1, z, n)] - p0[idx3(x, y - 1, z, n)]);
            w[i] -= inv_2c * (p0[idx3(x, y, z + 1, n)] - p0[idx3(x, y, z - 1, n)]);
          }
          else {
            u[i] = v[i] = w[i] = 0.0f;
          }
        }
      }
    }
  }
  else {
    for (int32_t i = 0; i < n3; ++i) {
      u[i] = v[i] = w[i] = 0.0f;
    }
  }
  float max_div = 0.0f;
  for (int32_t z = 1; z < n - 1; ++z) {
    for (int32_t y = 1; y < n - 1; ++y) {
      for (int32_t x = 1; x < n - 1; ++x) {
        const float d = std::fabs(inv_2c * (
            (u[idx3(x + 1, y, z, n)] - u[idx3(x - 1, y, z, n)]) +
            (v[idx3(x, y + 1, z, n)] - v[idx3(x, y - 1, z, n)]) +
            (w[idx3(x, y, z + 1, n)] - w[idx3(x, y, z - 1, n)])));
        if (d > max_div) {
          max_div = d;
        }
      }
    }
  }
  return max_div;
}

static int32_t smoke_cpu(const AngeloSmokeDesc *d, float *out_dens, float *out_temp, float *out_max_div)
{
  const int32_t n = d->grid_res;
  const int32_t n3 = n * n * n;
  const float cell = d->domain_size_m / float(n);
  const float inv_2c = 0.5f / std::max(1e-6f, cell);
  const float er = std::max(cell * 1.1f, d->emitter_radius);
  const float er2 = er * er;
  const float dt = d->dt;
  const float decay_d = std::exp(-0.1f * dt);
  const float decay_t = std::exp(-std::max(0.0f, d->cooling_rate) * dt);
  const float decay_f = std::exp(-0.15f * dt);

  std::vector<float> u(n3, 0.0f), v(n3, 0.0f), w(n3, 0.0f);
  std::vector<float> u2(n3, 0.0f), v2(n3, 0.0f), w2(n3, 0.0f);
  std::vector<float> dens(n3, 0.0f), temp(n3, 0.0f), fuel(n3, 0.0f);
  std::vector<float> tmp_s(n3, 0.0f), div(n3, 0.0f), p0(n3, 0.0f), p1(n3, 0.0f);
  std::vector<float> wx(n3, 0.0f), wy(n3, 0.0f), wz(n3, 0.0f), omag(n3, 0.0f);

  float max_div = 0.0f;
  for (int32_t f = 0; f < d->frames; ++f) {
    const float inj = (!d->is_fire || f < std::max(4, d->frames / 2)) ? 1.0f : 0.25f;
    for (int32_t z = 0; z < n; ++z) {
      const float zz = (float(z) + 0.5f) * cell;
      for (int32_t y = 0; y < n; ++y) {
        const float yy = -0.5f * d->domain_size_m + (float(y) + 0.5f) * cell;
        for (int32_t x = 0; x < n; ++x) {
          const float xx = -0.5f * d->domain_size_m + (float(x) + 0.5f) * cell;
          const int32_t i = idx3(x, y, z, n);
          const float dx = xx - d->emitter_pos[0];
          const float dy = yy - d->emitter_pos[1];
          const float dz = zz - d->emitter_pos[2];
          if (dx * dx + dy * dy + dz * dz <= er2) {
            dens[i] = clampf(dens[i] + 0.65f * inj, 0.0f, 2.0f);
            temp[i] = clampf(temp[i] + (d->is_fire ? 1.8f : 0.9f) * inj, 0.0f, 4.0f);
            if (d->is_fire) {
              fuel[i] = clampf(fuel[i] + d->fuel_rate * 0.4f * inj, 0.0f, 2.0f);
            }
          }
          if (d->is_fire) {
            const float burn = std::min(fuel[i], temp[i] > 0.2f ? 0.35f : 0.0f);
            fuel[i] -= burn;
            temp[i] += burn * 2.2f;
            dens[i] += burn * 0.35f;
            u[i] += dx * burn * 1.4f;
            v[i] += dy * burn * 1.4f;
            w[i] += dz * burn * 1.4f;
          }
          w[i] += dt * (d->buoyancy * temp[i] - 0.35f * dens[i]);
        }
      }
    }

    if (d->vorticity > 1e-4f && n > 2) {
      std::fill(wx.begin(), wx.end(), 0.0f);
      std::fill(wy.begin(), wy.end(), 0.0f);
      std::fill(wz.begin(), wz.end(), 0.0f);
      std::fill(omag.begin(), omag.end(), 1e-5f);
      for (int32_t z = 1; z < n - 1; ++z) {
        for (int32_t y = 1; y < n - 1; ++y) {
          for (int32_t x = 1; x < n - 1; ++x) {
            const int32_t i = idx3(x, y, z, n);
            const float cx = inv_2c * ((w[idx3(x, y + 1, z, n)] - w[idx3(x, y - 1, z, n)]) -
                                       (v[idx3(x, y, z + 1, n)] - v[idx3(x, y, z - 1, n)]));
            const float cy = inv_2c * ((u[idx3(x, y, z + 1, n)] - u[idx3(x, y, z - 1, n)]) -
                                       (w[idx3(x + 1, y, z, n)] - w[idx3(x - 1, y, z, n)]));
            const float cz = inv_2c * ((v[idx3(x + 1, y, z, n)] - v[idx3(x - 1, y, z, n)]) -
                                       (u[idx3(x, y + 1, z, n)] - u[idx3(x, y - 1, z, n)]));
            wx[i] = cx;
            wy[i] = cy;
            wz[i] = cz;
            omag[i] = std::sqrt(cx * cx + cy * cy + cz * cz) + 1e-5f;
          }
        }
      }
      const float sv = dt * d->vorticity * cell;
      for (int32_t z = 1; z < n - 1; ++z) {
        for (int32_t y = 1; y < n - 1; ++y) {
          for (int32_t x = 1; x < n - 1; ++x) {
            const int32_t i = idx3(x, y, z, n);
            float nx = inv_2c * (omag[idx3(x + 1, y, z, n)] - omag[idx3(x - 1, y, z, n)]);
            float ny = inv_2c * (omag[idx3(x, y + 1, z, n)] - omag[idx3(x, y - 1, z, n)]);
            float nz = inv_2c * (omag[idx3(x, y, z + 1, n)] - omag[idx3(x, y, z - 1, n)]);
            const float inv_l = 1.0f / (std::sqrt(nx * nx + ny * ny + nz * nz) + 1e-5f);
            nx *= inv_l;
            ny *= inv_l;
            nz *= inv_l;
            u[i] += sv * (ny * wz[i] - nz * wy[i]);
            v[i] += sv * (nz * wx[i] - nx * wz[i]);
            w[i] += sv * (nx * wy[i] - ny * wx[i]);
          }
        }
      }
    }

    max_div = project_cpu(u, v, w, div, p0, p1, n, cell, std::max(1, d->jacobi_iters_a));
    advect_trilinear_cpu(u, u, v, w, u2, dt, n, cell, 1.0f);
    advect_trilinear_cpu(v, u, v, w, v2, dt, n, cell, 1.0f);
    advect_trilinear_cpu(w, u, v, w, w2, dt, n, cell, 1.0f);
    u.swap(u2);
    v.swap(v2);
    w.swap(w2);
    max_div = project_cpu(u, v, w, div, p0, p1, n, cell, std::max(1, d->jacobi_iters_b));

    advect_trilinear_cpu(dens, u, v, w, tmp_s, dt, n, cell, decay_d);
    dens.swap(tmp_s);
    advect_trilinear_cpu(temp, u, v, w, tmp_s, dt, n, cell, decay_t);
    temp.swap(tmp_s);
    if (d->is_fire) {
      advect_trilinear_cpu(fuel, u, v, w, tmp_s, dt, n, cell, decay_f);
      fuel.swap(tmp_s);
    }
  }

  std::memcpy(out_dens, dens.data(), size_t(n3) * sizeof(float));
  std::memcpy(out_temp, temp.data(), size_t(n3) * sizeof(float));
  if (out_max_div) {
    *out_max_div = max_div;
  }
  return ANGELO_GPUSIM_BACKEND_CPU;
}

static void closest_point_tri(const float p[3],
                              const float a[3],
                              const float b[3],
                              const float c[3],
                              float out_q[3],
                              float out_n[3])
{
  const float ab[3] = {b[0] - a[0], b[1] - a[1], b[2] - a[2]};
  const float ac[3] = {c[0] - a[0], c[1] - a[1], c[2] - a[2]};
  const float ap[3] = {p[0] - a[0], p[1] - a[1], p[2] - a[2]};
  float nx = ab[1] * ac[2] - ab[2] * ac[1];
  float ny = ab[2] * ac[0] - ab[0] * ac[2];
  float nz = ab[0] * ac[1] - ab[1] * ac[0];
  const float nl = std::sqrt(nx * nx + ny * ny + nz * nz);
  if (nl > 1e-8f) {
    out_n[0] = nx / nl;
    out_n[1] = ny / nl;
    out_n[2] = nz / nl;
  }
  else {
    out_n[0] = 0.0f;
    out_n[1] = 0.0f;
    out_n[2] = 1.0f;
  }
  const float d1 = ab[0] * ap[0] + ab[1] * ap[1] + ab[2] * ap[2];
  const float d2 = ac[0] * ap[0] + ac[1] * ap[1] + ac[2] * ap[2];
  if (d1 <= 0.0f && d2 <= 0.0f) {
    out_q[0] = a[0];
    out_q[1] = a[1];
    out_q[2] = a[2];
    return;
  }
  const float bp[3] = {p[0] - b[0], p[1] - b[1], p[2] - b[2]};
  const float d3 = ab[0] * bp[0] + ab[1] * bp[1] + ab[2] * bp[2];
  const float d4 = ac[0] * bp[0] + ac[1] * bp[1] + ac[2] * bp[2];
  if (d3 >= 0.0f && d4 <= d3) {
    out_q[0] = b[0];
    out_q[1] = b[1];
    out_q[2] = b[2];
    return;
  }
  const float vc = d1 * d4 - d3 * d2;
  if (vc <= 0.0f && d1 >= 0.0f && d3 <= 0.0f) {
    const float v = d1 / std::max(1e-8f, d1 - d3);
    out_q[0] = a[0] + v * ab[0];
    out_q[1] = a[1] + v * ab[1];
    out_q[2] = a[2] + v * ab[2];
    return;
  }
  const float cp[3] = {p[0] - c[0], p[1] - c[1], p[2] - c[2]};
  const float d5 = ab[0] * cp[0] + ab[1] * cp[1] + ab[2] * cp[2];
  const float d6 = ac[0] * cp[0] + ac[1] * cp[1] + ac[2] * cp[2];
  if (d6 >= 0.0f && d5 <= d6) {
    out_q[0] = c[0];
    out_q[1] = c[1];
    out_q[2] = c[2];
    return;
  }
  const float vb = d5 * d2 - d1 * d6;
  if (vb <= 0.0f && d2 >= 0.0f && d6 <= 0.0f) {
    const float w = d2 / std::max(1e-8f, d2 - d6);
    out_q[0] = a[0] + w * ac[0];
    out_q[1] = a[1] + w * ac[1];
    out_q[2] = a[2] + w * ac[2];
    return;
  }
  const float va = d3 * d6 - d5 * d4;
  if (va <= 0.0f && (d4 - d3) >= 0.0f && (d5 - d6) >= 0.0f) {
    const float w = (d4 - d3) / std::max(1e-8f, (d4 - d3) + (d5 - d6));
    out_q[0] = b[0] + w * (c[0] - b[0]);
    out_q[1] = b[1] + w * (c[1] - b[1]);
    out_q[2] = b[2] + w * (c[2] - b[2]);
    return;
  }
  const float denom = 1.0f / std::max(1e-8f, va + vb + vc);
  const float v = vb * denom;
  const float w = vc * denom;
  out_q[0] = a[0] + ab[0] * v + ac[0] * w;
  out_q[1] = a[1] + ab[1] * v + ac[1] * w;
  out_q[2] = a[2] + ab[2] * v + ac[2] * w;
}

static int32_t liquid_cpu(const AngeloLiquidDesc *d,
                          float *pos,
                          float *vel,
                          const float *collider_tris,
                          int32_t num_tris,
                          int32_t *out_col_hits)
{
  const int32_t np = d->particle_count;
  const float h = d->h;
  const float h2 = h * h;
  const float inv_h = 1.0f / std::max(1e-6f, h);
  const float poly6_c = 315.0f / (64.0f * kPi * std::pow(h, 9.0f));
  const float spiky_c = -45.0f / (kPi * std::pow(h, 6.0f));
  const float m_over_rho = d->mass / std::max(1e-4f, d->rest_density);
  const float dt = d->dt;
  const float inv_dt = 1.0f / std::max(1e-6f, dt);

  std::vector<float> pred(size_t(np) * 3);
  std::vector<float> dp(size_t(np) * 3);
  std::vector<float> lam(np, 0.0f);
  std::vector<float> v_new(size_t(np) * 3);
  std::vector<int32_t> bucket_counts(kHashSize, 0);
  std::vector<int32_t> bucket_items(size_t(kHashSize) * kMaxBucket, 0);

  int32_t col_hits = 0;
  for (int32_t f = 0; f < d->frames; ++f) {
    for (int32_t s = 0; s < d->substeps; ++s) {
      std::fill(bucket_counts.begin(), bucket_counts.end(), 0);
      for (int32_t i = 0; i < np; ++i) {
        vel[i * 3 + 2] -= 9.81f * dt;
        pred[i * 3 + 0] = pos[i * 3 + 0] + vel[i * 3 + 0] * dt;
        pred[i * 3 + 1] = pos[i * 3 + 1] + vel[i * 3 + 1] * dt;
        pred[i * 3 + 2] = pos[i * 3 + 2] + vel[i * 3 + 2] * dt;
        const int32_t gx = int32_t(std::floor(pred[i * 3 + 0] * inv_h));
        const int32_t gy = int32_t(std::floor(pred[i * 3 + 1] * inv_h));
        const int32_t gz = int32_t(std::floor(pred[i * 3 + 2] * inv_h));
        const uint32_t slot = hash3(gx, gy, gz);
        if (bucket_counts[slot] < kMaxBucket) {
          bucket_items[slot * kMaxBucket + bucket_counts[slot]++] = i;
        }
      }

      for (int32_t it = 0; it < d->pbf_iters; ++it) {
        for (int32_t i = 0; i < np; ++i) {
          const float px = pred[i * 3 + 0], py = pred[i * 3 + 1], pz = pred[i * 3 + 2];
          const int32_t gx = int32_t(std::floor(px * inv_h));
          const int32_t gy = int32_t(std::floor(py * inv_h));
          const int32_t gz = int32_t(std::floor(pz * inv_h));
          float rho = 0.0f;
          float gix = 0.0f, giy = 0.0f, giz = 0.0f;
          float sum_g2 = 0.0f;
          for (int32_t dz = -1; dz <= 1; ++dz) {
            for (int32_t dy = -1; dy <= 1; ++dy) {
              for (int32_t dx = -1; dx <= 1; ++dx) {
                const uint32_t slot = hash3(gx + dx, gy + dy, gz + dz);
                const int32_t cnt = bucket_counts[slot];
                for (int32_t k = 0; k < cnt; ++k) {
                  const int32_t j = bucket_items[slot * kMaxBucket + k];
                  const float rx = px - pred[j * 3 + 0];
                  const float ry = py - pred[j * 3 + 1];
                  const float rz = pz - pred[j * 3 + 2];
                  const float r2 = rx * rx + ry * ry + rz * rz;
                  if (r2 < h2) {
                    const float df = h2 - r2;
                    rho += d->mass * poly6_c * df * df * df;
                    if (r2 > 1e-12f) {
                      const float r = std::sqrt(r2);
                      const float hr = h - r;
                      const float coeff = spiky_c * (hr * hr / r) * m_over_rho;
                      const float gx_j = coeff * rx;
                      const float gy_j = coeff * ry;
                      const float gz_j = coeff * rz;
                      gix += gx_j;
                      giy += gy_j;
                      giz += gz_j;
                      sum_g2 += gx_j * gx_j + gy_j * gy_j + gz_j * gz_j;
                    }
                  }
                }
              }
            }
          }
          const float ci = std::max(0.0f, rho / d->rest_density - 1.0f);
          if (ci > 0.0f) {
            const float denom = gix * gix + giy * giy + giz * giz + sum_g2 + 1e-3f;
            lam[i] = -ci / denom;
          }
          else {
            lam[i] = 0.0f;
          }
        }

        for (int32_t i = 0; i < np; ++i) {
          const float px = pred[i * 3 + 0], py = pred[i * 3 + 1], pz = pred[i * 3 + 2];
          const int32_t gx = int32_t(std::floor(px * inv_h));
          const int32_t gy = int32_t(std::floor(py * inv_h));
          const int32_t gz = int32_t(std::floor(pz * inv_h));
          float dpx = 0.0f, dpy = 0.0f, dpz = 0.0f;
          const float li = lam[i];
          for (int32_t dz = -1; dz <= 1; ++dz) {
            for (int32_t dy = -1; dy <= 1; ++dy) {
              for (int32_t dx = -1; dx <= 1; ++dx) {
                const uint32_t slot = hash3(gx + dx, gy + dy, gz + dz);
                const int32_t cnt = bucket_counts[slot];
                for (int32_t k = 0; k < cnt; ++k) {
                  const int32_t j = bucket_items[slot * kMaxBucket + k];
                  const float rx = px - pred[j * 3 + 0];
                  const float ry = py - pred[j * 3 + 1];
                  const float rz = pz - pred[j * 3 + 2];
                  const float r2 = rx * rx + ry * ry + rz * rz;
                  if (r2 > 1e-12f && r2 < h2) {
                    const float r = std::sqrt(r2);
                    const float hr = h - r;
                    const float coeff = m_over_rho * (li + lam[j]) * spiky_c * (hr * hr / r);
                    dpx += coeff * rx;
                    dpy += coeff * ry;
                    dpz += coeff * rz;
                  }
                }
              }
            }
          }
          const float lim = 0.35f * h;
          dp[i * 3 + 0] = clampf(dpx, -lim, lim);
          dp[i * 3 + 1] = clampf(dpy, -lim, lim);
          dp[i * 3 + 2] = clampf(dpz, -lim, lim);
        }

        for (int32_t i = 0; i < np; ++i) {
          float p_cur[3] = {
              pred[i * 3 + 0] + dp[i * 3 + 0],
              pred[i * 3 + 1] + dp[i * 3 + 1],
              pred[i * 3 + 2] + dp[i * 3 + 2],
          };
          if (collider_tris && num_tris > 0) {
            float best_d2 = (h * 1.2f) * (h * 1.2f);
            float best_q[3] = {0.0f, 0.0f, 0.0f};
            float best_n[3] = {0.0f, 0.0f, 1.0f};
            bool hit = false;
            for (int32_t t = 0; t < num_tris; ++t) {
              const float *tri = collider_tris + size_t(t) * 9;
              float q[3], nrm[3];
              closest_point_tri(p_cur, tri, tri + 3, tri + 6, q, nrm);
              const float dx = p_cur[0] - q[0], dy = p_cur[1] - q[1], dz = p_cur[2] - q[2];
              const float d2 = dx * dx + dy * dy + dz * dz;
              if (d2 < best_d2) {
                best_d2 = d2;
                best_q[0] = q[0];
                best_q[1] = q[1];
                best_q[2] = q[2];
                best_n[0] = nrm[0];
                best_n[1] = nrm[1];
                best_n[2] = nrm[2];
                hit = true;
              }
            }
            if (hit) {
              const float sd = (p_cur[0] - best_q[0]) * best_n[0] +
                               (p_cur[1] - best_q[1]) * best_n[1] +
                               (p_cur[2] - best_q[2]) * best_n[2];
              if (sd < h * 0.45f) {
                p_cur[0] = best_q[0] + best_n[0] * (h * 0.48f);
                p_cur[1] = best_q[1] + best_n[1] * (h * 0.48f);
                p_cur[2] = best_q[2] + best_n[2] * (h * 0.48f);
                col_hits += 1;
              }
            }
          }
          for (int c = 0; c < 3; ++c) {
            pred[i * 3 + c] = clampf(p_cur[c], d->domain_min[c] + d->margin[c], d->domain_max[c] - d->margin[c]);
          }
        }
      }

      for (int32_t i = 0; i < np; ++i) {
        for (int c = 0; c < 3; ++c) {
          vel[i * 3 + c] = (pred[i * 3 + c] - pos[i * 3 + c]) * inv_dt;
        }
      }
      if (d->viscosity > 1e-5f) {
        const float v_scale = std::min(0.5f, d->viscosity * dt * 12.0f) * m_over_rho;
        for (int32_t i = 0; i < np; ++i) {
          const float px = pred[i * 3 + 0], py = pred[i * 3 + 1], pz = pred[i * 3 + 2];
          const int32_t gx = int32_t(std::floor(px * inv_h));
          const int32_t gy = int32_t(std::floor(py * inv_h));
          const int32_t gz = int32_t(std::floor(pz * inv_h));
          float dvx = 0.0f, dvy = 0.0f, dvz = 0.0f;
          for (int32_t dz = -1; dz <= 1; ++dz) {
            for (int32_t dy = -1; dy <= 1; ++dy) {
              for (int32_t dx = -1; dx <= 1; ++dx) {
                const uint32_t slot = hash3(gx + dx, gy + dy, gz + dz);
                const int32_t cnt = bucket_counts[slot];
                for (int32_t k = 0; k < cnt; ++k) {
                  const int32_t j = bucket_items[slot * kMaxBucket + k];
                  const float rx = px - pred[j * 3 + 0];
                  const float ry = py - pred[j * 3 + 1];
                  const float rz = pz - pred[j * 3 + 2];
                  const float r2 = rx * rx + ry * ry + rz * rz;
                  if (r2 > 1e-12f && r2 < h2) {
                    const float df = h2 - r2;
                    const float wij = poly6_c * df * df * df;
                    dvx += (vel[j * 3 + 0] - vel[i * 3 + 0]) * wij;
                    dvy += (vel[j * 3 + 1] - vel[i * 3 + 1]) * wij;
                    dvz += (vel[j * 3 + 2] - vel[i * 3 + 2]) * wij;
                  }
                }
              }
            }
          }
          v_new[i * 3 + 0] = vel[i * 3 + 0] + v_scale * dvx;
          v_new[i * 3 + 1] = vel[i * 3 + 1] + v_scale * dvy;
          v_new[i * 3 + 2] = vel[i * 3 + 2] + v_scale * dvz;
        }
        std::memcpy(vel, v_new.data(), size_t(np) * 3 * sizeof(float));
      }
      std::memcpy(pos, pred.data(), size_t(np) * 3 * sizeof(float));
    }
  }
  if (out_col_hits) {
    *out_col_hits = col_hits;
  }
  return ANGELO_GPUSIM_BACKEND_CPU;
}

static int32_t erosion_cpu(const AngeloErosionDesc *d,
                           float *h_io,
                           float *out_flow,
                           float *out_cliff,
                           float *out_sed)
{
  const int32_t n = d->grid_res;
  const int32_t n2 = n * n;
  const float cell_m = std::max(1e-3f, d->cell_m);
  const float dt = d->dt;
  const float pipe_k = 9.81f * dt / cell_m;
  const float evap_mul = std::max(0.05f, 1.0f - d->evaporation);
  const float inv_cell = 1.0f / cell_m;

  std::vector<float> h(h_io, h_io + n2), h2(n2, 0.0f);
  std::vector<float> water(n2, 0.0f), water2(n2, 0.0f);
  std::vector<float> sed(n2, 0.0f), sed_tmp(n2, 0.0f);
  std::vector<float> fl(n2, 0.0f), fr(n2, 0.0f), ft(n2, 0.0f), fb(n2, 0.0f);
  std::vector<float> vx(n2, 0.0f), vy(n2, 0.0f);
  std::vector<float> flow_acc(n2, 0.0f), dep_acc(n2, 0.0f);

  for (int32_t step = 0; step < d->hydraulic_steps; ++step) {
    for (int32_t i = 0; i < n2; ++i) {
      water[i] += d->rain_rate;
    }
    for (int32_t y = 0; y < n; ++y) {
      for (int32_t x = 0; x < n; ++x) {
        const int32_t i = y * n + x;
        const float sc = h[i] + water[i];
        const float dhl = (x > 0) ? (sc - (h[i - 1] + water[i - 1])) : 0.0f;
        const float dhr = (x + 1 < n) ? (sc - (h[i + 1] + water[i + 1])) : 0.0f;
        const float dht = (y > 0) ? (sc - (h[i - n] + water[i - n])) : 0.0f;
        const float dhb = (y + 1 < n) ? (sc - (h[i + n] + water[i + n])) : 0.0f;
        float nl = std::max(0.0f, fl[i] + pipe_k * dhl);
        float nr = std::max(0.0f, fr[i] + pipe_k * dhr);
        float nt = std::max(0.0f, ft[i] + pipe_k * dht);
        float nb = std::max(0.0f, fb[i] + pipe_k * dhb);
        const float osum = nl + nr + nt + nb;
        const float k = (osum > 1e-6f) ? std::min(1.0f, water[i] / (osum * dt + 1e-6f)) : 0.0f;
        fl[i] = nl * k;
        fr[i] = nr * k;
        ft[i] = nt * k;
        fb[i] = nb * k;
      }
    }
    for (int32_t y = 0; y < n; ++y) {
      for (int32_t x = 0; x < n; ++x) {
        const int32_t i = y * n + x;
        const float inl = (x > 0) ? fr[i - 1] : 0.0f;
        const float inr = (x + 1 < n) ? fl[i + 1] : 0.0f;
        const float int_ = (y > 0) ? fb[i - n] : 0.0f;
        const float inb = (y + 1 < n) ? ft[i + n] : 0.0f;
        const float w_new = std::max(0.0f, water[i] + dt * ((inl + inr + int_ + inb) - (fl[i] + fr[i] + ft[i] + fb[i])));
        const float vxi = 0.5f * (inl - fl[i] + fr[i] - inr);
        const float vyi = 0.5f * (int_ - ft[i] + fb[i] - inb);
        const float spd = std::sqrt(vxi * vxi + vyi * vyi);
        vx[i] = vxi;
        vy[i] = vyi;
        flow_acc[i] += spd;

        const float gx = (x == 0) ? (h[i + 1] - h[i]) * inv_cell :
                         (x == n - 1) ? (h[i] - h[i - 1]) * inv_cell :
                                        0.5f * (h[i + 1] - h[i - 1]) * inv_cell;
        const float gy = (y == 0) ? (h[i + n] - h[i]) * inv_cell :
                         (y == n - 1) ? (h[i] - h[i - n]) * inv_cell :
                                        0.5f * (h[i + n] - h[i - n]) * inv_cell;
        const float slope = clampf(std::sqrt(gx * gx + gy * gy), 0.04f, 4.0f);
        const float cap = d->kc * slope * spd;
        float er = (cap > sed[i]) ? d->ks * (cap - sed[i]) : 0.0f;
        const float dep = (cap <= sed[i]) ? d->kd * (sed[i] - cap) : 0.0f;
        er = std::min(er, h[i] * 0.25f);
        h2[i] = h[i] - er + dep;
        sed_tmp[i] = std::max(0.0f, sed[i] + er - dep);
        dep_acc[i] += dep;
        water2[i] = w_new * evap_mul;
      }
    }
    const float adv_c = dt * inv_cell;
    for (int32_t y = 0; y < n; ++y) {
      for (int32_t x = 0; x < n; ++x) {
        const int32_t i = y * n + x;
        const float sx = clampf(float(x) - adv_c * vx[i], 0.0f, float(n - 1));
        const float sy = clampf(float(y) - adv_c * vy[i], 0.0f, float(n - 1));
        const int32_t x0 = std::min(int32_t(sx), std::max(0, n - 2));
        const int32_t y0 = std::min(int32_t(sy), std::max(0, n - 2));
        const int32_t x1 = std::min(x0 + 1, n - 1);
        const int32_t y1 = std::min(y0 + 1, n - 1);
        const float tx = sx - float(x0);
        const float ty = sy - float(y0);
        const float top = sed_tmp[y0 * n + x0] * (1.0f - tx) + sed_tmp[y0 * n + x1] * tx;
        const float bot = sed_tmp[y1 * n + x0] * (1.0f - tx) + sed_tmp[y1 * n + x1] * tx;
        sed[i] = top * (1.0f - ty) + bot * ty;
      }
    }
    h.swap(h2);
    water.swap(water2);
  }

  const float talus_rad = d->talus_angle_deg * (kPi / 180.0f);
  const float talus_dz = std::tan(talus_rad) * cell_m;
  for (int32_t step = 0; step < d->thermal_steps; ++step) {
    for (int32_t y = 0; y < n; ++y) {
      for (int32_t x = 0; x < n; ++x) {
        const int32_t i = y * n + x;
        const float hc = h[i];
        float delta = 0.0f;
        const int32_t offs[4][2] = {{-1, 0}, {1, 0}, {0, -1}, {0, 1}};
        for (int k = 0; k < 4; ++k) {
          const int32_t nx = x + offs[k][0], ny = y + offs[k][1];
          if (nx >= 0 && nx < n && ny >= 0 && ny < n) {
            const float hn = h[ny * n + nx];
            delta -= std::max(0.0f, (hc - hn) - talus_dz) * 0.12f;
            delta += std::max(0.0f, (hn - hc) - talus_dz) * 0.12f;
          }
        }
        h2[i] = hc + delta;
      }
    }
    h.swap(h2);
  }

  const float cliff_den = std::max(0.2f, std::tan(talus_rad));
  for (int32_t y = 0; y < n; ++y) {
    for (int32_t x = 0; x < n; ++x) {
      const int32_t i = y * n + x;
      const float gx = (x == 0) ? (h[i + 1] - h[i]) * inv_cell :
                       (x == n - 1) ? (h[i] - h[i - 1]) * inv_cell :
                                      0.5f * (h[i + 1] - h[i - 1]) * inv_cell;
      const float gy = (y == 0) ? (h[i + n] - h[i]) * inv_cell :
                       (y == n - 1) ? (h[i] - h[i - n]) * inv_cell :
                                      0.5f * (h[i + n] - h[i - n]) * inv_cell;
      out_cliff[i] = clampf(std::sqrt(gx * gx + gy * gy) / cliff_den, 0.0f, 1.0f);
    }
  }
  std::memcpy(h_io, h.data(), size_t(n2) * sizeof(float));
  std::memcpy(out_flow, flow_acc.data(), size_t(n2) * sizeof(float));
  std::memcpy(out_sed, dep_acc.data(), size_t(n2) * sizeof(float));
  return ANGELO_GPUSIM_BACKEND_CPU;
}

inline float torus_noise_cpu(float u, float v, float freq, float phase)
{
  const float a = u * 2.0f * kPi * freq;
  const float b = v * 2.0f * kPi * freq;
  return 0.5f + 0.25f * std::sin(a + phase) * std::cos(b - phase) +
         0.25f * std::cos(a * 2.0f - b + phase * 1.7f);
}

static int32_t proctex_cpu(const AngeloProcTexDesc *d,
                           float *out_alb,
                           float *out_h,
                           float *out_rgh,
                           float *out_nrm)
{
  const int32_t res = d->resolution;
  const float inv_res = 1.0f / float(res);
  const float f1 = std::max(1.0f, std::round(d->scale));
  const float f2 = std::max(2.0f, std::round(d->scale * 2.0f));
  const float ph1 = float(d->seed) * 0.37f;
  const float ph2 = float(d->seed) * 1.13f;

  for (int32_t y = 0; y < res; ++y) {
    const float vv = float(y) * inv_res;
    for (int32_t x = 0; x < res; ++x) {
      const float uu = float(x) * inv_res;
      const int32_t idx = y * res + x;
      const float n1 = torus_noise_cpu(uu, vv, f1, ph1);
      const float n2 = torus_noise_cpu(uu, vv, f2, ph2);
      float h = 0.5f;
      float r = 0.5f, g = 0.5f, b = 0.5f;

      if (d->pattern_id == 0) { /* BRICK_MORTAR */
        const float rows = std::max(2.0f, std::round(d->scale));
        const float cols = std::max(2.0f, std::round(d->scale * 0.5f));
        const float ub = std::fmod(uu * cols + 0.5f * std::floor(vv * rows), 1.0f);
        const float vb = std::fmod(vv * rows, 1.0f);
        const float mortar = clampf(std::min(std::min(ub, 1.0f - ub), std::min(vb, 1.0f - vb)) / 0.08f, 0.0f, 1.0f);
        h = clampf(0.15f + 0.78f * mortar + 0.07f * d->detail * n2, 0.0f, 1.0f);
        r = 0.22f + 0.45f * mortar;
        g = 0.20f + 0.14f * mortar;
        b = 0.19f + 0.08f * mortar;
      }
      else if (d->pattern_id == 1) { /* FABRIC_WEAVE */
        const float k = std::max(2.0f, std::round(d->scale * 2.0f));
        const float warp = 0.5f + 0.5f * std::sin(uu * 2.0f * kPi * k);
        const float weft = 0.5f + 0.5f * std::sin(vv * 2.0f * kPi * k);
        const int32_t chk = (int32_t(std::floor(uu * k)) + int32_t(std::floor(vv * k))) & 1;
        h = clampf(chk ? warp : weft, 0.0f, 1.0f);
        r = 0.22f + 0.25f * h;
        g = 0.30f + 0.25f * h;
        b = 0.48f + 0.22f * h;
      }
      else if (d->pattern_id == 2) { /* WOOD_GRAIN */
        h = clampf(0.3f + 0.6f * (0.5f + 0.5f * std::sin((uu * std::round(d->scale) + 0.18f * n1) * 2.0f * kPi)) +
                       0.1f * d->detail * n2,
                   0.0f,
                   1.0f);
        r = 0.32f + 0.34f * h;
        g = 0.19f + 0.20f * h;
        b = 0.10f + 0.10f * h;
      }
      else if (d->pattern_id == 3) { /* HEX_SCALES */
        const float k = std::max(2.0f, std::round(d->scale));
        const float gx = uu * k, gy = vv * k;
        const float gxs = std::fmod(gx + 0.5f * std::floor(gy), 1.0f) - 0.5f;
        const float gys = std::fmod(gy, 1.0f) - 0.5f;
        h = clampf(1.0f - std::sqrt(gxs * gxs + gys * gys) * 2.1f + 0.08f * d->detail * n2, 0.0f, 1.0f);
        r = 0.16f + 0.22f * h;
        g = 0.42f + 0.30f * h;
        b = 0.48f + 0.28f * h;
      }
      else if (d->pattern_id == 4 && d->voronoi_pts && d->voronoi_count > 0) { /* COBBLESTONE */
        const float k = std::max(2.0f, std::round(d->scale));
        const float gx = uu * k, gy = vv * k;
        float d1 = 1e9f, d2 = 1e9f;
        for (int32_t vi = 0; vi < d->voronoi_count; ++vi) {
          float dx = std::fabs(gx - d->voronoi_pts[vi * 2 + 0]);
          float dy = std::fabs(gy - d->voronoi_pts[vi * 2 + 1]);
          dx = std::min(dx, k - dx);
          dy = std::min(dy, k - dy);
          const float dist = std::sqrt(dx * dx + dy * dy);
          if (dist < d1) {
            d2 = d1;
            d1 = dist;
          }
          else if (dist < d2) {
            d2 = dist;
          }
        }
        const float gap = clampf((d2 - d1) / 0.14f, 0.0f, 1.0f);
        const float dome = 0.55f + 0.45f * clampf(1.0f - d1 * 1.15f, 0.0f, 1.0f);
        h = clampf(0.12f + 0.72f * gap * dome + 0.10f * d->detail * n2, 0.0f, 1.0f);
        r = 0.30f + 0.28f * h;
        g = 0.29f + 0.26f * h;
        b = 0.27f + 0.24f * h;
      }
      else { /* PERLIN_ROCK */
        h = clampf(0.65f * n1 + 0.35f * d->detail * n2, 0.0f, 1.0f);
        r = 0.35f + 0.28f * h;
        g = 0.34f + 0.27f * h;
        b = 0.33f + 0.25f * h;
      }
      out_h[idx] = h;
      out_rgh[idx] = clampf(0.85f - 0.55f * h, 0.12f, 0.95f);
      out_alb[idx * 3 + 0] = r;
      out_alb[idx * 3 + 1] = g;
      out_alb[idx * 3 + 2] = b;
    }
  }
  for (int32_t y = 0; y < res; ++y) {
    const int32_t ym = (y + res - 1) % res;
    const int32_t yp = (y + 1) % res;
    for (int32_t x = 0; x < res; ++x) {
      const int32_t xm = (x + res - 1) % res;
      const int32_t xp = (x + 1) % res;
      const float dhx = (out_h[y * res + xp] - out_h[y * res + xm]) * 2.4f;
      const float dhy = (out_h[yp * res + x] - out_h[ym * res + x]) * 2.4f;
      const float inv_l = 1.0f / std::sqrt(dhx * dhx + dhy * dhy + 1.0f);
      const int32_t idx = (y * res + x) * 3;
      out_nrm[idx + 0] = 0.5f * (-dhx * inv_l) + 0.5f;
      out_nrm[idx + 1] = 0.5f * (-dhy * inv_l) + 0.5f;
      out_nrm[idx + 2] = 0.5f * inv_l + 0.5f;
    }
  }
  return ANGELO_GPUSIM_BACKEND_CPU;
}

}  // namespace

extern "C" {

ANGELO_GPUSIM_API void angelo_gpu_sim_backend_info(AngeloGpuSimBackendInfo *out)
{
  if (!out) {
    return;
  }
  std::memset(out, 0, sizeof(*out));
  out->cpu_cores = int32_t(std::max(1u, std::thread::hardware_concurrency()));
  out->recommended_backend = ANGELO_GPUSIM_BACKEND_CPU;
  std::snprintf(out->device_name, sizeof(out->device_name), "CPU C++17");
#ifdef __APPLE__
  int32_t tpg = 0;
  char name[128] = {0};
  if (angelo_gpu_sim_metal_available(name, sizeof(name), &tpg)) {
    out->has_metal = 1;
    out->max_threads_per_group = tpg;
    out->recommended_backend = ANGELO_GPUSIM_BACKEND_METAL;
    std::snprintf(out->device_name, sizeof(out->device_name), "%.127s", name);
  }
#endif
#ifdef ANGELO_GPUSIM_HAS_CUDA
  int32_t tpg = 0;
  char name[128] = {0};
  if (angelo_gpu_sim_cuda_available(name, sizeof(name), &tpg)) {
    out->has_cuda = 1;
    out->max_threads_per_group = tpg;
    if (!out->has_metal) {
      out->recommended_backend = ANGELO_GPUSIM_BACKEND_CUDA;
      std::snprintf(out->device_name, sizeof(out->device_name), "%.127s", name);
    }
  }
#endif
  if (out->recommended_backend == ANGELO_GPUSIM_BACKEND_CPU) {
    try {
      if (const AngeloGpuSimBackendVTable *hip = angelo_gpu_sim_hip_vtable()) {
        int32_t tpg = 0;
        char name[128] = {0};
        if (hip->available && hip->available(name, sizeof(name), &tpg)) {
          out->max_threads_per_group = tpg;
          out->recommended_backend = ANGELO_GPUSIM_BACKEND_HIP;
          std::snprintf(out->device_name, sizeof(out->device_name), "%.127s", name);
        }
      }
    }
    catch (...) {
    }
  }
  if (out->recommended_backend == ANGELO_GPUSIM_BACKEND_CPU) {
    try {
      if (const AngeloGpuSimBackendVTable *oa = angelo_gpu_sim_oneapi_vtable()) {
        int32_t tpg = 0;
        char name[128] = {0};
        if (oa->available && oa->available(name, sizeof(name), &tpg)) {
          out->max_threads_per_group = tpg;
          out->recommended_backend = ANGELO_GPUSIM_BACKEND_ONEAPI;
          std::snprintf(out->device_name, sizeof(out->device_name), "%.127s", name);
        }
      }
    }
    catch (...) {
    }
  }
}

ANGELO_GPUSIM_API int32_t angelo_gpu_sim_smoke_run(const AngeloSmokeDesc *desc,
                                                   float *out_dens,
                                                   float *out_temp,
                                                   float *out_max_div,
                                                   int32_t backend)
{
  if (!desc || !out_dens || !out_temp || desc->grid_res < 4 || desc->grid_res > 128 ||
      desc->frames < 1 || desc->frames > 240 || !std::isfinite(desc->domain_size_m) ||
      desc->domain_size_m <= 1e-4f || !std::isfinite(desc->dt) || desc->dt <= 0.0f)
  {
    return -1;
  }
#ifdef __APPLE__
  if (backend == ANGELO_GPUSIM_BACKEND_AUTO || backend == ANGELO_GPUSIM_BACKEND_METAL) {
    int32_t rc = angelo_gpu_sim_metal_smoke(desc, out_dens, out_temp, out_max_div);
    if (rc > 0) {
      return rc;
    }
    if (backend == ANGELO_GPUSIM_BACKEND_METAL) {
      return rc;
    }
  }
#endif
#ifdef ANGELO_GPUSIM_HAS_CUDA
  if (backend == ANGELO_GPUSIM_BACKEND_AUTO || backend == ANGELO_GPUSIM_BACKEND_CUDA) {
    int32_t rc = angelo_gpu_sim_cuda_smoke(desc, out_dens, out_temp, out_max_div);
    if (rc > 0) {
      return rc;
    }
    if (backend == ANGELO_GPUSIM_BACKEND_CUDA) {
      return rc;
    }
  }
#endif
  if (backend == ANGELO_GPUSIM_BACKEND_AUTO || backend == ANGELO_GPUSIM_BACKEND_HIP) {
    if (const AngeloGpuSimBackendVTable *hip = angelo_gpu_sim_hip_vtable()) {
      if (hip->smoke) {
        int32_t rc = hip->smoke(desc, out_dens, out_temp, out_max_div);
        if (rc > 0) return rc;
        if (backend == ANGELO_GPUSIM_BACKEND_HIP) return rc;
      }
    }
    else if (backend == ANGELO_GPUSIM_BACKEND_HIP) {
      return -20;
    }
  }
  if (backend == ANGELO_GPUSIM_BACKEND_AUTO || backend == ANGELO_GPUSIM_BACKEND_ONEAPI) {
    if (const AngeloGpuSimBackendVTable *oa = angelo_gpu_sim_oneapi_vtable()) {
      if (oa->smoke) {
        int32_t rc = oa->smoke(desc, out_dens, out_temp, out_max_div);
        if (rc > 0) return rc;
        if (backend == ANGELO_GPUSIM_BACKEND_ONEAPI) return rc;
      }
    }
    else if (backend == ANGELO_GPUSIM_BACKEND_ONEAPI) {
      return -21;
    }
  }
  return smoke_cpu(desc, out_dens, out_temp, out_max_div);
}

ANGELO_GPUSIM_API int32_t angelo_gpu_sim_liquid_run(const AngeloLiquidDesc *desc,
                                                    float *inout_pos,
                                                    float *inout_vel,
                                                    const float *collider_tris,
                                                    int32_t num_collider_tris,
                                                    int32_t *out_col_hits,
                                                    int32_t backend)
{
  if (!desc || !inout_pos || !inout_vel || desc->particle_count < 1 || desc->particle_count > 131072 ||
      desc->frames < 1 || desc->frames > 240 || desc->substeps < 1 || desc->substeps > 16 ||
      desc->pbf_iters < 1 || desc->pbf_iters > 8 || !std::isfinite(desc->dt) || desc->dt <= 0.0f ||
      !std::isfinite(desc->h) || desc->h <= 1e-5f || num_collider_tris < 0)
  {
    return -1;
  }
#ifdef __APPLE__
  if (backend == ANGELO_GPUSIM_BACKEND_AUTO || backend == ANGELO_GPUSIM_BACKEND_METAL) {
    int32_t rc = angelo_gpu_sim_metal_liquid(
        desc, inout_pos, inout_vel, collider_tris, num_collider_tris, out_col_hits);
    if (rc > 0) {
      return rc;
    }
    if (backend == ANGELO_GPUSIM_BACKEND_METAL) {
      return rc;
    }
  }
#endif
#ifdef ANGELO_GPUSIM_HAS_CUDA
  if (backend == ANGELO_GPUSIM_BACKEND_AUTO || backend == ANGELO_GPUSIM_BACKEND_CUDA) {
    int32_t rc = angelo_gpu_sim_cuda_liquid(
        desc, inout_pos, inout_vel, collider_tris, num_collider_tris, out_col_hits);
    if (rc > 0) {
      return rc;
    }
    if (backend == ANGELO_GPUSIM_BACKEND_CUDA) {
      return rc;
    }
  }
#endif
  if (backend == ANGELO_GPUSIM_BACKEND_AUTO || backend == ANGELO_GPUSIM_BACKEND_HIP) {
    if (const AngeloGpuSimBackendVTable *hip = angelo_gpu_sim_hip_vtable()) {
      if (hip->liquid) {
        int32_t rc = hip->liquid(desc, inout_pos, inout_vel, collider_tris, num_collider_tris, out_col_hits);
        if (rc > 0) return rc;
        if (backend == ANGELO_GPUSIM_BACKEND_HIP) return rc;
      }
    }
    else if (backend == ANGELO_GPUSIM_BACKEND_HIP) {
      return -20;
    }
  }
  if (backend == ANGELO_GPUSIM_BACKEND_AUTO || backend == ANGELO_GPUSIM_BACKEND_ONEAPI) {
    if (const AngeloGpuSimBackendVTable *oa = angelo_gpu_sim_oneapi_vtable()) {
      if (oa->liquid) {
        int32_t rc = oa->liquid(desc, inout_pos, inout_vel, collider_tris, num_collider_tris, out_col_hits);
        if (rc > 0) return rc;
        if (backend == ANGELO_GPUSIM_BACKEND_ONEAPI) return rc;
      }
    }
    else if (backend == ANGELO_GPUSIM_BACKEND_ONEAPI) {
      return -21;
    }
  }
  return liquid_cpu(desc, inout_pos, inout_vel, collider_tris, num_collider_tris, out_col_hits);
}

ANGELO_GPUSIM_API int32_t angelo_gpu_sim_erosion_run(const AngeloErosionDesc *desc,
                                                     float *inout_h,
                                                     float *out_flow,
                                                     float *out_cliff,
                                                     float *out_sed,
                                                     int32_t backend)
{
  if (!desc || !inout_h || !out_flow || !out_cliff || !out_sed || desc->grid_res < 4 ||
      desc->grid_res > 1024 || desc->hydraulic_steps < 0 || desc->hydraulic_steps > 500 ||
      desc->thermal_steps < 0 || desc->thermal_steps > 500 || !std::isfinite(desc->cell_m) ||
      desc->cell_m <= 1e-5f)
  {
    return -1;
  }
#ifdef __APPLE__
  if (backend == ANGELO_GPUSIM_BACKEND_AUTO || backend == ANGELO_GPUSIM_BACKEND_METAL) {
    int32_t rc = angelo_gpu_sim_metal_erosion(desc, inout_h, out_flow, out_cliff, out_sed);
    if (rc > 0) {
      return rc;
    }
    if (backend == ANGELO_GPUSIM_BACKEND_METAL) {
      return rc;
    }
  }
#endif
#ifdef ANGELO_GPUSIM_HAS_CUDA
  if (backend == ANGELO_GPUSIM_BACKEND_AUTO || backend == ANGELO_GPUSIM_BACKEND_CUDA) {
    int32_t rc = angelo_gpu_sim_cuda_erosion(desc, inout_h, out_flow, out_cliff, out_sed);
    if (rc > 0) {
      return rc;
    }
    if (backend == ANGELO_GPUSIM_BACKEND_CUDA) {
      return rc;
    }
  }
#endif
  if (backend == ANGELO_GPUSIM_BACKEND_AUTO || backend == ANGELO_GPUSIM_BACKEND_HIP) {
    if (const AngeloGpuSimBackendVTable *hip = angelo_gpu_sim_hip_vtable()) {
      if (hip->erosion) {
        int32_t rc = hip->erosion(desc, inout_h, out_flow, out_cliff, out_sed);
        if (rc > 0) return rc;
        if (backend == ANGELO_GPUSIM_BACKEND_HIP) return rc;
      }
    }
    else if (backend == ANGELO_GPUSIM_BACKEND_HIP) {
      return -20;
    }
  }
  if (backend == ANGELO_GPUSIM_BACKEND_AUTO || backend == ANGELO_GPUSIM_BACKEND_ONEAPI) {
    if (const AngeloGpuSimBackendVTable *oa = angelo_gpu_sim_oneapi_vtable()) {
      if (oa->erosion) {
        int32_t rc = oa->erosion(desc, inout_h, out_flow, out_cliff, out_sed);
        if (rc > 0) return rc;
        if (backend == ANGELO_GPUSIM_BACKEND_ONEAPI) return rc;
      }
    }
    else if (backend == ANGELO_GPUSIM_BACKEND_ONEAPI) {
      return -21;
    }
  }
  return erosion_cpu(desc, inout_h, out_flow, out_cliff, out_sed);
}

ANGELO_GPUSIM_API int32_t angelo_gpu_sim_proc_texture(const AngeloProcTexDesc *desc,
                                                      float *out_alb,
                                                      float *out_h,
                                                      float *out_rgh,
                                                      float *out_nrm,
                                                      int32_t backend)
{
  if (!desc || !out_alb || !out_h || !out_rgh || !out_nrm || desc->resolution < 16 ||
      desc->resolution > 2048 || desc->pattern_id < 0 || desc->pattern_id > 5 ||
      !std::isfinite(desc->scale) || desc->scale <= 0.0f)
  {
    return -1;
  }
#ifdef __APPLE__
  if (backend == ANGELO_GPUSIM_BACKEND_AUTO || backend == ANGELO_GPUSIM_BACKEND_METAL) {
    int32_t rc = angelo_gpu_sim_metal_proctex(desc, out_alb, out_h, out_rgh, out_nrm);
    if (rc > 0) {
      return rc;
    }
    if (backend == ANGELO_GPUSIM_BACKEND_METAL) {
      return rc;
    }
  }
#endif
#ifdef ANGELO_GPUSIM_HAS_CUDA
  if (backend == ANGELO_GPUSIM_BACKEND_AUTO || backend == ANGELO_GPUSIM_BACKEND_CUDA) {
    int32_t rc = angelo_gpu_sim_cuda_proctex(desc, out_alb, out_h, out_rgh, out_nrm);
    if (rc > 0) {
      return rc;
    }
    if (backend == ANGELO_GPUSIM_BACKEND_CUDA) {
      return rc;
    }
  }
#endif
  if (backend == ANGELO_GPUSIM_BACKEND_AUTO || backend == ANGELO_GPUSIM_BACKEND_HIP) {
    if (const AngeloGpuSimBackendVTable *hip = angelo_gpu_sim_hip_vtable()) {
      if (hip->proctex) {
        int32_t rc = hip->proctex(desc, out_alb, out_h, out_rgh, out_nrm);
        if (rc > 0) return rc;
        if (backend == ANGELO_GPUSIM_BACKEND_HIP) return rc;
      }
    }
    else if (backend == ANGELO_GPUSIM_BACKEND_HIP) {
      return -20;
    }
  }
  if (backend == ANGELO_GPUSIM_BACKEND_AUTO || backend == ANGELO_GPUSIM_BACKEND_ONEAPI) {
    if (const AngeloGpuSimBackendVTable *oa = angelo_gpu_sim_oneapi_vtable()) {
      if (oa->proctex) {
        int32_t rc = oa->proctex(desc, out_alb, out_h, out_rgh, out_nrm);
        if (rc > 0) return rc;
        if (backend == ANGELO_GPUSIM_BACKEND_ONEAPI) return rc;
      }
    }
    else if (backend == ANGELO_GPUSIM_BACKEND_ONEAPI) {
      return -21;
    }
  }
  return proctex_cpu(desc, out_alb, out_h, out_rgh, out_nrm);
}

}  // extern "C"
