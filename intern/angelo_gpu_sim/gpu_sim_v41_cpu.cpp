/* SPDX-FileCopyrightText: 2026 David Xu (dxu/wobble-fx, MIT reference math)
 * SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later
 *
 * v4.1.0 Cross-Platform Dirty-Tile Snow Tracks Heightfield Solver (CPU + 5-backend dispatch).
 * Channels in inout_state_rgba[res * res * 4]:
 *   R = heightDelta (m), G = compaction (0..1), B = loose snow (0..1), A = wetness (0..1).
 */

#include "angelo_gpu_sim_api.h"
#include "gpu_sim_internal.h"
#include "gpu_sim_parallel.hh"

#include <algorithm>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <vector>

/* Cross-platform ABI layout locks matching gpu_sim_v41_bridge.py ctypes structs & MSL SnowStampGPU. */
static_assert(sizeof(AngeloSnowStamp) == 48, "AngeloSnowStamp ABI size mismatch");
static_assert(offsetof(AngeloSnowStamp, radius) == 12, "AngeloSnowStamp.radius offset mismatch");
static_assert(offsetof(AngeloSnowStamp, end_xyz) == 16, "AngeloSnowStamp.end_xyz offset mismatch");
static_assert(offsetof(AngeloSnowStamp, yaw_rad) == 28, "AngeloSnowStamp.yaw_rad offset mismatch");
static_assert(offsetof(AngeloSnowStamp, pressure) == 32, "AngeloSnowStamp.pressure offset mismatch");
static_assert(sizeof(AngeloSnowTracksDesc) == 64, "AngeloSnowTracksDesc ABI size mismatch");
static_assert(offsetof(AngeloSnowTracksDesc, area_center_xy) == 20, "AngeloSnowTracksDesc.area_center_xy offset mismatch");
static_assert(offsetof(AngeloSnowTracksDesc, repose_scale) == 48, "AngeloSnowTracksDesc.repose_scale offset mismatch");

namespace {

static inline float st_clamp(float x, float lo, float hi)
{
  return x < lo ? lo : (x > hi ? hi : x);
}

static inline float st_ss(float a, float b, float x)
{
  float t = st_clamp((x - a) / (b - a), 0.0f, 1.0f);
  return t * t * (3.0f - 2.0f * t);
}

static inline float st_hash2(int32_t x, int32_t y)
{
  uint32_t h = uint32_t(x) * 374761393u + uint32_t(y) * 668265263u;
  h = (h ^ (h >> 13u)) * 1274126177u;
  return float((h ^ (h >> 16u)) & 0x00FFFFFFu) / 16777216.0f;
}

static inline float st_wave(float px, float py)
{
  int32_t ix = int32_t(std::floor(px)), iy = int32_t(std::floor(py));
  float fx = px - float(ix), fy = py - float(iy);
  float ux = fx * fx * (3.0f - 2.0f * fx), uy = fy * fy * (3.0f - 2.0f * fy);
  float a = st_hash2(ix, iy), b = st_hash2(ix + 1, iy);
  float c = st_hash2(ix, iy + 1), d = st_hash2(ix + 1, iy + 1);
  return ((a + (b - a) * ux) + ((c + (d - c) * ux) - (a + (b - a) * ux)) * uy) * 2.0f - 1.0f;
}

static inline float st_layered(float px, float py, int32_t oct)
{
  float sum = 0.0f, amp = 0.5f, freq = 1.0f;
  for (int32_t i = 0; i < oct; ++i) {
    sum += amp * st_wave(px * freq + 17.3f * float(i), py * freq + 31.7f * float(i));
    freq *= 2.03f;
    amp *= 0.5f;
  }
  return sum;
}

static inline float st_boot_sole(float qx, float qy)
{
  float tx = qx - 0.006f * (1.0f - qy * 6.0f);
  float ty = std::max(0.0f, std::fabs(qy - 0.062f) - 0.045f);
  float toe = std::sqrt(tx * tx + ty * ty) - 0.048f;
  float hy = std::max(0.0f, std::fabs(qy + 0.098f) - 0.018f);
  float heel = std::sqrt(qx * qx + hy * hy) - 0.036f;
  float arch = std::max(std::fabs(qx) - 0.027f, std::fabs(qy + 0.03f) - 0.06f);
  return std::min(std::min(toe, heel), arch);
}

static std::vector<int32_t> collect_tiles(const AngeloSnowTracksDesc *d,
                                          const int32_t *dirty_tiles,
                                          int32_t ts)
{
  const int32_t grid_tiles = (d->res + ts - 1) / ts;
  std::vector<int32_t> out;
  if (dirty_tiles && d->num_dirty_tiles > 0) {
    std::vector<uint8_t> seen(size_t(grid_tiles) * size_t(grid_tiles), 0u);
    out.reserve(size_t(d->num_dirty_tiles) * 2u);
    for (int32_t i = 0; i < d->num_dirty_tiles; ++i) {
      int32_t tx = dirty_tiles[i * 2 + 0], ty = dirty_tiles[i * 2 + 1];
      if (tx < 0 || ty < 0 || tx >= grid_tiles || ty >= grid_tiles) continue;
      size_t k = size_t(ty) * size_t(grid_tiles) + size_t(tx);
      if (!seen[k]) {
        seen[k] = 1u;
        out.push_back(tx);
        out.push_back(ty);
      }
    }
  }
  else {
    out.reserve(size_t(grid_tiles) * size_t(grid_tiles) * 2u);
    for (int32_t ty = 0; ty < grid_tiles; ++ty) {
      for (int32_t tx = 0; tx < grid_tiles; ++tx) {
        out.push_back(tx);
        out.push_back(ty);
      }
    }
  }
  return out;
}

static int32_t snow_tracks_cpu(const AngeloSnowTracksDesc *d,
                               const int32_t *dirty_tiles,
                               const AngeloSnowStamp *stamps,
                               const float *base_height,
                               float *inout_state)
{
  const int32_t res = d->res;
  const int32_t ts = std::max(8, std::min(128, d->tile_size > 0 ? d->tile_size : 32));
  const float area = std::max(0.1f, d->area_size_m);
  const float cell = area / float(res);
  const float cx = d->area_center_xy[0], cy = d->area_center_xy[1];
  const float repose_scale = st_clamp(d->repose_scale > 0.0f ? d->repose_scale : 1.0f, 0.4f, 2.5f);
  const float wet_amb = st_clamp(d->snow_wetness, 0.0f, 1.0f);
  if (d->num_stamps > 256) return -2;
  const int32_t n_stamps = (stamps && d->num_stamps > 0) ? d->num_stamps : 0;
  const std::vector<int32_t> tiles = collect_tiles(d, dirty_tiles, ts);
  const int32_t n_tiles = int32_t(tiles.size() / 2u);
  if (n_tiles < 1) return ANGELO_GPUSIM_BACKEND_CPU;

  /* 1) Pressing pass: swept spheres/wheels + anatomical boot-sole SDF + displaced rims. */
  if (n_stamps > 0) {
    angelo_gpu_sim::parallel_for(n_tiles, [&](int32_t t0, int32_t t1) {
      for (int32_t ti = t0; ti < t1; ++ti) {
      const int32_t x0 = tiles[ti * 2 + 0] * ts;
      const int32_t y0 = tiles[ti * 2 + 1] * ts;
      const int32_t x1 = std::min(res, x0 + ts);
      const int32_t y1 = std::min(res, y0 + ts);
      for (int32_t y = y0; y < y1; ++y) {
        const float py = ((float(y) + 0.5f) / float(res) - 0.5f) * area + cy;
        for (int32_t x = x0; x < x1; ++x) {
          const float px = ((float(x) + 0.5f) / float(res) - 0.5f) * area + cx;
          const size_t idx = size_t(y) * size_t(res) + size_t(x);
          const float base = base_height ? base_height[idx] : 0.0f;
          float dh = inout_state[idx * 4 + 0];
          float comp = inout_state[idx * 4 + 1];
          float loose = inout_state[idx * 4 + 2];
          float wet = inout_state[idx * 4 + 3];
          float height = base + dh;
          const float rough = 0.30f + 1.15f * st_ss(-0.5f, 0.6f, st_layered(px * 3.6f, py * 3.6f, 3)) +
                              0.30f * st_layered(px * 11.0f, py * 11.0f, 3);

          for (int32_t si = 0; si < n_stamps; ++si) {
            const AngeloSnowStamp &S = stamps[si];
            const float radius = S.radius;
            const float pres = st_clamp(S.pressure > 0.0f ? S.pressure : 1.0f, 0.1f, 4.0f);
            if (radius < 0.0f) {
              const float cs = std::cos(S.yaw_rad), sn = std::sin(S.yaw_rad);
              const float dx = px - S.start_xyz[0], dy = py - S.start_xyz[1];
              float qx = cs * dx + sn * dy;
              float qy = -sn * dx + cs * dy;
              if (radius < -1.5f) qx = -qx;
              const float edge = st_boot_sole(qx, qy) + 0.006f * st_wave(px * 13.0f, py * 13.0f) +
                                 0.0012f * st_wave(px * 41.0f, py * 41.0f);
              const float ahead = st_ss(0.0f, 0.16f, qy);
              const float tread = 0.006f * st_ss(0.0f, 0.5f, std::sin(qy * 260.0f + 2.2f * std::fabs(qx) * 60.0f)) *
                                  st_ss(0.0f, -0.010f, edge);
              const float floor1 = S.start_xyz[2] + tread + 0.05f * qy - 0.015f * (pres - 1.0f);
              if (edge < 0.0f && height > floor1) {
                const float sink = height - floor1;
                comp = std::max(comp, st_ss(0.0f, 0.05f, sink) * st_clamp(pres, 0.5f, 1.5f));
                height = height + (floor1 - height) * st_ss(0.0f, -0.016f, edge);
                wet = std::max(wet, st_clamp(wet_amb + 0.25f * sink * 10.0f, 0.0f, 1.0f));
              }
              else if (edge < 0.13f && edge > 0.0f) {
                const float outward = edge / (0.026f + 0.022f * ahead);
                float ragged = 0.25f + 0.55f * std::min(1.7f, rough * rough) +
                               0.7f * std::max(0.0f, st_layered(px * 34.0f, py * 34.0f, 2));
                ragged *= st_ss(0.13f, 0.035f, edge + 0.03f * st_layered(px * 9.0f, py * 9.0f, 2));
                height += (0.007f + 0.009f * ahead) * outward * std::exp(1.0f - outward) * ragged * pres;
                loose = std::min(1.0f, loose + 0.60f * std::exp(-outward * 0.7f) * ragged);
              }
              continue;
            }
            const float wx = S.end_xyz[0] - S.start_xyz[0];
            const float wy = S.end_xyz[1] - S.start_xyz[1];
            const float wlen2 = wx * wx + wy * wy;
            const float along = st_clamp(((px - S.start_xyz[0]) * wx + (py - S.start_xyz[1]) * wy) /
                                         std::max(wlen2, 1e-9f), 0.0f, 1.0f);
            const float mx = S.start_xyz[0] + wx * along;
            const float my = S.start_xyz[1] + wy * along;
            const float mz = S.start_xyz[2] + (S.end_xyz[2] - S.start_xyz[2]) * along;
            float dist = std::sqrt((px - mx) * (px - mx) + (py - my) * (py - my));
            dist += 0.06f * st_layered(px * 3.1f, py * 3.1f, 3) * st_ss(0.45f, 0.95f, dist / std::max(radius, 1e-4f));
            const float moved = std::sqrt(wlen2);
            const float dropped = std::max(0.0f, S.start_xyz[2] - S.end_xyz[2]);
            const float deep = std::max(0.0f, base - (S.end_xyz[2] - radius)) * pres;
            const float rd = std::max(0.0f, radius - deep);
            const float mouth = std::sqrt(std::max(1e-6f, radius * radius - rd * rd));
            if (dist < radius) {
              const float under = mz - std::sqrt(std::max(0.0f, radius * radius - dist * dist));
              if (height > under) {
                const float sink = height - under;
                comp = std::max(comp, 0.35f * st_ss(0.0f, 0.06f, sink) * pres);
                loose *= 0.82f;
                height = under;
                wet = std::max(wet, st_clamp(wet_amb + 0.18f * sink * 10.0f, 0.0f, 1.0f));
              }
            }
            const float outward = (dist - mouth * 0.96f) / (0.012f + mouth * 0.54f);
            if (outward > 0.0f && outward < 6.0f && deep > 0.002f) {
              const float pile = outward * std::exp(1.0f - outward) * std::max(0.0f, rough);
              const float share = deep * moved / (2.0f * mouth) * 0.17f + dropped * 0.26f;
              height += pile * share;
              loose = std::min(1.0f, loose + pile * share * 40.0f);
            }
          }
          inout_state[idx * 4 + 0] = height - base;
          inout_state[idx * 4 + 1] = st_clamp(comp, 0.0f, 1.0f);
          inout_state[idx * 4 + 2] = st_clamp(loose, 0.0f, 1.0f);
          inout_state[idx * 4 + 3] = st_clamp(wet, 0.0f, 1.0f);
        }
      }
      }
    }, 1);
  }

  /* 2) Angle-of-repose slumping passes (8-neighbor avalanche transfer). */
  const int32_t slump_steps = std::max(0, std::min(8, d->slump_steps));
  const float refill = st_clamp(d->refill_amount, 0.0f, 1.0f);
  std::vector<float> scratch;
  if (slump_steps > 0 || refill > 1e-6f) {
    scratch.resize(size_t(res) * size_t(res) * 4u);
  }
  static constexpr int32_t kDx[8] = {1, -1, 0, 0, 1, -1, 1, -1};
  static constexpr int32_t kDy[8] = {0, 0, 1, -1, 1, -1, -1, 1};
  static constexpr float kDist[8] = {1.0f, 1.0f, 1.0f, 1.0f, 1.41421356f, 1.41421356f, 1.41421356f, 1.41421356f};

  for (int32_t step = 0; step < slump_steps; ++step) {
    std::memcpy(scratch.data(), inout_state, scratch.size() * sizeof(float));
    angelo_gpu_sim::parallel_for(n_tiles, [&](int32_t t0, int32_t t1) {
      for (int32_t ti = t0; ti < t1; ++ti) {
      const int32_t x0 = tiles[ti * 2 + 0] * ts;
      const int32_t y0 = tiles[ti * 2 + 1] * ts;
      const int32_t x1 = std::min(res, x0 + ts);
      const int32_t y1 = std::min(res, y0 + ts);
      for (int32_t y = y0; y < y1; ++y) {
        const float py = ((float(y) + 0.5f) / float(res) - 0.5f) * area + cy;
        for (int32_t x = x0; x < x1; ++x) {
          const float px = ((float(x) + 0.5f) / float(res) - 0.5f) * area + cx;
          const size_t idx = size_t(y) * size_t(res) + size_t(x);
          const float h_here = (base_height ? base_height[idx] : 0.0f) + scratch[idx * 4 + 0];
          const float c_here = scratch[idx * 4 + 1];
          const float l_here = scratch[idx * 4 + 2];
          float gained = 0.0f;
          for (int32_t k = 0; k < 8; ++k) {
            const int32_t nx = std::max(0, std::min(res - 1, x + kDx[k]));
            const int32_t ny = std::max(0, std::min(res - 1, y + kDy[k]));
            const size_t nidx = size_t(ny) * size_t(res) + size_t(nx);
            const float h_there = (base_height ? base_height[nidx] : 0.0f) + scratch[nidx * 4 + 0];
            const float drop = h_there - h_here;
            const float gap = cell * kDist[k];
            const float firm = std::max(c_here, scratch[nidx * 4 + 1]);
            const float loose = st_ss(0.15f, 0.7f, std::max(l_here, scratch[nidx * 4 + 2])) * (1.0f - firm);
            const float holds = 0.8f + 0.55f * st_ss(-0.4f, 0.4f,
                st_layered((px + float(kDx[k]) * cell * 0.5f) * 3.5f + 9.0f,
                           (py + float(kDy[k]) * cell * 0.5f) * 3.5f + 9.0f, 3));
            const float lim_slope = ((holds + 2.2f * firm * firm) * (1.0f - loose) + 0.72f * loose) * repose_scale;
            const float slides = std::max(0.0f, std::fabs(drop) - lim_slope * gap) * 0.12f;
            gained += (drop >= 0.0f ? slides : -slides);
          }
          inout_state[idx * 4 + 0] = scratch[idx * 4 + 0] + gained;
          inout_state[idx * 4 + 2] = st_clamp(l_here + std::fabs(gained) * 90.0f, 0.0f, 1.0f);
        }
      }
      }
    }, 1);
  }

  /* 3) Wind-sheltered snow refill & rim erosion pass. */
  if (refill > 1e-6f) {
    std::memcpy(scratch.data(), inout_state, scratch.size() * sizeof(float));
    float wx = d->wind_xy[0], wy = d->wind_xy[1];
    float wlen = std::sqrt(wx * wx + wy * wy);
    if (wlen < 1e-5f) { wx = 0.93f; wy = 0.37f; wlen = 1.0f; }
    wx /= wlen; wy /= wlen;

    angelo_gpu_sim::parallel_for(n_tiles, [&](int32_t t0, int32_t t1) {
      for (int32_t ti = t0; ti < t1; ++ti) {
      const int32_t x0 = tiles[ti * 2 + 0] * ts;
      const int32_t y0 = tiles[ti * 2 + 1] * ts;
      const int32_t x1 = std::min(res, x0 + ts);
      const int32_t y1 = std::min(res, y0 + ts);
      for (int32_t y = y0; y < y1; ++y) {
        const float py = ((float(y) + 0.5f) / float(res) - 0.5f) * area + cy;
        for (int32_t x = x0; x < x1; ++x) {
          const float px = ((float(x) + 0.5f) / float(res) - 0.5f) * area + cx;
          const size_t idx = size_t(y) * size_t(res) + size_t(x);
          float tr = scratch[idx * 4 + 0];
          float tg = scratch[idx * 4 + 1];
          float tb = scratch[idx * 4 + 2];
          float ta = scratch[idx * 4 + 3];
          float around = 0.0f;
          for (int32_t k = 0; k < 8; ++k) {
            const float a = float(k) * 0.78539816f;
            const int32_t nx = std::max(0, std::min(res - 1, int32_t(std::lround(float(x) + std::cos(a) * 3.0f))));
            const int32_t ny = std::max(0, std::min(res - 1, int32_t(std::lround(float(y) + std::sin(a) * 3.0f))));
            around += scratch[(size_t(ny) * size_t(res) + size_t(nx)) * 4 + 0] * 0.125f;
          }
          float shelter = 0.0f;
          for (int32_t s = 1; s <= 5; ++s) {
            const float dist_px = (float(s) * 0.035f) / cell;
            const int32_t nx = std::max(0, std::min(res - 1, int32_t(std::lround(float(x) - wx * dist_px))));
            const int32_t ny = std::max(0, std::min(res - 1, int32_t(std::lround(float(y) - wy * dist_px))));
            shelter = std::max(shelter, scratch[(size_t(ny) * size_t(res) + size_t(nx)) * 4 + 0] - tr);
          }
          const float fill = refill * (0.35f + 5.0f * st_ss(0.0f, 0.09f, shelter)) *
                             (1.0f + 0.6f * st_wave(px * 5.0f, py * 5.0f));
          const float mix_t = std::min(0.6f, refill * 2.4f);
          tr = tr + (around - tr) * mix_t;
          if (tr < 0.0f) {
            tr += std::min(-tr, fill * 0.085f);
          }
          else {
            tr -= std::min(tr, refill * tr * 0.55f);
          }
          inout_state[idx * 4 + 0] = tr;
          inout_state[idx * 4 + 1] = std::max(0.0f, tg - refill * 1.4f);
          inout_state[idx * 4 + 2] = std::max(0.0f, tb - refill * 1.5f);
          inout_state[idx * 4 + 3] = std::max(wet_amb, ta - refill * 0.8f);
        }
      }
      }
    }, 1);
  }
  return ANGELO_GPUSIM_BACKEND_CPU;
}

}  // namespace

extern "C" {

ANGELO_GPUSIM_API int32_t angelo_gpu_sim_snow_tracks_run(
    const AngeloSnowTracksDesc *desc,
    const int32_t *dirty_tiles,
    const AngeloSnowStamp *stamps,
    const float *base_height,
    float *inout_state_rgba,
    int32_t backend)
{
  if (!desc || !inout_state_rgba || desc->res < 16 || desc->res > 4096) {
    return -1;
  }
  if (desc->num_stamps < 0 || desc->num_stamps > 256) {
    return -2;
  }
#ifdef __APPLE__
  if (backend == ANGELO_GPUSIM_BACKEND_AUTO || backend == ANGELO_GPUSIM_BACKEND_METAL) {
    int32_t rc = angelo_gpu_sim_metal_snow_tracks(
        desc, dirty_tiles, stamps, base_height, inout_state_rgba);
    if (rc > 0) return rc;
    if (backend == ANGELO_GPUSIM_BACKEND_METAL) return rc;
  }
#endif
#ifdef ANGELO_GPUSIM_HAS_CUDA
  if (backend == ANGELO_GPUSIM_BACKEND_AUTO || backend == ANGELO_GPUSIM_BACKEND_CUDA) {
    int32_t rc = angelo_gpu_sim_cuda_snow_tracks(
        desc, dirty_tiles, stamps, base_height, inout_state_rgba);
    if (rc > 0) return rc;
    if (backend == ANGELO_GPUSIM_BACKEND_CUDA) return rc;
  }
#endif
  if (backend == ANGELO_GPUSIM_BACKEND_AUTO || backend == ANGELO_GPUSIM_BACKEND_HIP) {
    if (const AngeloGpuSimBackendVTable *hip = angelo_gpu_sim_hip_vtable()) {
      if (hip->snow_tracks) {
        int32_t rc = hip->snow_tracks(desc, dirty_tiles, stamps, base_height, inout_state_rgba);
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
      if (oa->snow_tracks) {
        int32_t rc = oa->snow_tracks(desc, dirty_tiles, stamps, base_height, inout_state_rgba);
        if (rc > 0) return rc;
        if (backend == ANGELO_GPUSIM_BACKEND_ONEAPI) return rc;
      }
    }
    else if (backend == ANGELO_GPUSIM_BACKEND_ONEAPI) {
      return -21;
    }
  }
  return snow_tracks_cpu(desc, dirty_tiles, stamps, base_height, inout_state_rgba);
}

}  // extern "C"
