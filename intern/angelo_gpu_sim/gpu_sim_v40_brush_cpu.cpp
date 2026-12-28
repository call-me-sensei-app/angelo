/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later
 *
 * Angelo v4.0.0 Deterministic Tile-Binned Parallel CPU Painterly Brush Dab Kernel.
 * Compiled with -ffp-contract=off -fno-fast-math (Clang/GCC) or /fp:precise (MSVC/ClangCL);
 * zero FMA, zero trig, strictly validated ABI v2.
 */

#include "angelo_gpu_sim_api.h"
#include "gpu_sim_parallel.hh"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <vector>

namespace {

static constexpr size_t kMaxBinEntries = 16777216u; /* 64 MiB cap on tile-dab index buffer */

static inline float clamp01(float v)
{
  return v < 0.0f ? 0.0f : (v > 1.0f ? 1.0f : v);
}

static inline float hash01_u32(uint32_t x, uint32_t y, uint32_t udim, uint32_t seed)
{
  uint32_t h = x * 374761393u + y * 668265263u + udim * 2147483647u + seed * 1442695041u;
  h = (h ^ (h >> 13u)) * 1274126177u;
  h = h ^ (h >> 16u);
  return float(h & 0x00FFFFFFu) * (1.0f / 16777216.0f);
}

static inline bool finite3(const float v[3])
{
  return std::isfinite(v[0]) && std::isfinite(v[1]) && std::isfinite(v[2]);
}

static inline bool valid_dab(const AngeloPbrBrushDab &d, int32_t num_tips)
{
  if (d.struct_size != 0u && d.struct_size < sizeof(AngeloPbrBrushDab)) {
    return false;
  }
  if (d.tip < 0 || d.tip >= num_tips) {
    return false;
  }
  if (!finite3(d.center) || !finite3(d.inv_u) || !finite3(d.inv_v) || !finite3(d.normal) ||
      !finite3(d.color) || !finite3(d.rmh) || !finite3(d.lo) || !finite3(d.hi))
  {
    return false;
  }
  return std::isfinite(d.inv_depth) && std::isfinite(d.flow) && std::isfinite(d.opacity) &&
         std::isfinite(d.hardness);
}

static inline bool valid_tip(const AngeloPbrBrushTip &tip)
{
  if (tip.struct_size != 0u && tip.struct_size < sizeof(AngeloPbrBrushTip)) {
    return false;
  }
  if (tip.analytic) {
    return true;
  }
  if (!tip.texels || tip.num_mips < 1 || tip.num_mips > 12 || tip.texels_count <= 0) {
    return false;
  }
  for (int32_t m = 0; m < tip.num_mips; ++m) {
    const int32_t w = tip.mip_w[m];
    const int32_t h = tip.mip_h[m];
    const int64_t off = tip.mip_offset[m];
    if (w <= 0 || h <= 0 || w > 4096 || h > 4096 || off < 0) {
      return false;
    }
    const int64_t elems = int64_t(w) * int64_t(h);
    if (off > tip.texels_count - elems) {
      return false;
    }
  }
  return true;
}

static inline float sample_tip_u16(const AngeloPbrBrushTip &tip,
                                   int32_t mip,
                                   float qx,
                                   float qy,
                                   float hardness)
{
  if (tip.analytic) {
    const float r2 = qx * qx + qy * qy;
    if (r2 >= 1.0f) {
      return 0.0f;
    }
    const float dist = std::sqrt(r2);
    const float inner = clamp01(hardness < 0.99f ? hardness : 0.99f);
    const float fall = clamp01((1.0f - dist) / std::max(1e-4f, 1.0f - inner));
    return fall * fall * (3.0f - 2.0f * fall);
  }
  if (!tip.texels || mip < 0 || mip >= tip.num_mips || mip >= 12) {
    return 0.0f;
  }
  const int32_t w = tip.mip_w[mip];
  const int32_t h = tip.mip_h[mip];
  const int64_t off = tip.mip_offset[mip];
  if (w <= 0 || h <= 0 || off < 0 || off > tip.texels_count - int64_t(w) * int64_t(h)) {
    return 0.0f;
  }
  const float fx = (qx + 1.0f) * 0.5f * float(w) - 0.5f;
  const float fy = (1.0f - qy) * 0.5f * float(h) - 0.5f;
  const float fx_c = std::max(-2.0f, std::min(float(w + 2), fx));
  const float fy_c = std::max(-2.0f, std::min(float(h + 2), fy));
  const int32_t x0 = int32_t(std::floor(fx_c));
  const int32_t y0 = int32_t(std::floor(fy_c));
  const float tx = fx_c - float(x0);
  const float ty = fy_c - float(y0);
  const uint16_t *base = tip.texels + off;

  auto fetch = [&](int32_t ix, int32_t iy) -> float {
    if (ix < 0 || iy < 0 || ix >= w || iy >= h) {
      return 0.0f;
    }
    return float(base[size_t(iy) * size_t(w) + size_t(ix)]) * (1.0f / 65535.0f);
  };
  const float v00 = fetch(x0, y0);
  const float v10 = fetch(x0 + 1, y0);
  const float v01 = fetch(x0, y0 + 1);
  const float v11 = fetch(x0 + 1, y0 + 1);
  const float vx0 = v00 + (v10 - v00) * tx;
  const float vx1 = v01 + (v11 - v01) * tx;
  return vx0 + (vx1 - vx0) * ty;
}

static inline int32_t clamp_floor_i32(float v, int32_t lo, int32_t hi)
{
  if (!std::isfinite(v)) {
    return lo;
  }
  const float f = std::floor(v);
  if (f <= float(lo)) {
    return lo;
  }
  if (f >= float(hi)) {
    return hi;
  }
  return int32_t(f);
}

static inline int32_t clamp_ceil_i32(float v, int32_t lo, int32_t hi)
{
  if (!std::isfinite(v)) {
    return hi;
  }
  const float c = std::ceil(v);
  if (c <= float(lo)) {
    return lo;
  }
  if (c >= float(hi)) {
    return hi;
  }
  return int32_t(c);
}

static inline bool overlap_aabb3(const float a_lo[3],
                                 const float a_hi[3],
                                 const float b_lo[3],
                                 const float b_hi[3])
{
  return !(a_hi[0] < b_lo[0] || a_lo[0] > b_hi[0] || a_hi[1] < b_lo[1] || a_lo[1] > b_hi[1] ||
           a_hi[2] < b_lo[2] || a_lo[2] > b_hi[2]);
}

}  // namespace

extern "C" {

ANGELO_GPUSIM_API int32_t angelo_gpu_sim_pbr_brush_dabs(
    const AngeloPbrBrushBatchDesc *desc,
    const AngeloPbrBrushTip *tips,
    const AngeloPbrBrushDab *dabs,
    AngeloPbrStrokeTile *tiles,
    uint8_t *out_tile_changed,
    int32_t backend)
{
  if (!desc || !tips || !dabs || !tiles || !out_tile_changed) {
    return -1;
  }
  if (desc->struct_size < sizeof(AngeloPbrBrushBatchDesc) ||
      desc->abi_version != ANGELO_PBR_BRUSH_ABI_VERSION)
  {
    return -3;
  }
  if (backend != ANGELO_GPUSIM_BACKEND_AUTO && backend != ANGELO_GPUSIM_BACKEND_CPU) {
    return -2;
  }
  const int32_t ts = desc->tile_size;
  const int32_t res = desc->resolution;
  const int32_t nt = desc->num_tiles;
  const int32_t nd = desc->num_dabs;
  const int32_t ntips = desc->num_tips;
  if (ts < 32 || ts > 256 || res < 64 || res > 8192 || nt < 1 || nt > 4096 || nd < 1 ||
      nd > 65536 || ntips < 1 || ntips > 8)
  {
    return -1;
  }
  for (int32_t i = 0; i < ntips; ++i) {
    if (!valid_tip(tips[i])) {
      return -1;
    }
  }
  const bool is_surface = (desc->footprint == 1);
  for (int32_t t = 0; t < nt; ++t) {
    const AngeloPbrStrokeTile &tl = tiles[t];
    if (tl.struct_size != 0u && tl.struct_size < sizeof(AngeloPbrStrokeTile)) {
      return -1;
    }
    if (!tl.planes || tl.tx < 0 || tl.ty < 0 || tl.tx * ts >= res || tl.ty * ts >= res) {
      return -1;
    }
    if (is_surface && (!tl.position || !tl.normal || !finite3(tl.aabb_lo) || !finite3(tl.aabb_hi))) {
      return -1;
    }
  }

  const bool has_op = (desc->plane_flags & 1) != 0;
  const bool has_s = (desc->plane_flags & 2) != 0;
  const int32_t op_idx = has_op ? 7 : -1;
  const int32_t s_idx = has_s ? (has_op ? 8 : 7) : -1;
  const bool has_col = (desc->channels & 1) != 0;
  const bool has_rmh = (desc->channels & 2) != 0;
  const size_t plane_stride = size_t(ts) * size_t(ts);

  std::vector<int32_t> order;
  order.reserve(size_t(nd));
  for (int32_t i = 0; i < nd; ++i) {
    if (valid_dab(dabs[i], ntips)) {
      order.push_back(i);
    }
  }
  if (order.empty()) {
    std::fill(out_tile_changed, out_tile_changed + nt, uint8_t(0));
    return ANGELO_GPUSIM_BACKEND_CPU;
  }
  std::sort(order.begin(), order.end(), [&](int32_t a, int32_t b) {
    return dabs[a].seq < dabs[b].seq;
  });

  std::vector<size_t> counts(size_t(nt), 0u);
  size_t total_bins = 0u;
  for (int32_t di : order) {
    const AngeloPbrBrushDab &dab = dabs[di];
    if ((dab.flags & 1u) != 0u && !has_s) {
      continue;
    }
    for (int32_t t = 0; t < nt; ++t) {
      const AngeloPbrStrokeTile &tile = tiles[t];
      if (!is_surface) {
        if (dab.udim != tile.udim) {
          continue;
        }
        const float tx0 = float(tile.tx * ts);
        const float ty0 = float(tile.ty * ts);
        if (dab.hi[0] < tx0 || dab.lo[0] > tx0 + float(ts) || dab.hi[1] < ty0 ||
            dab.lo[1] > ty0 + float(ts))
        {
          continue;
        }
      }
      else {
        if (!overlap_aabb3(dab.lo, dab.hi, tile.aabb_lo, tile.aabb_hi)) {
          continue;
        }
      }
      counts[size_t(t)] += 1u;
      total_bins += 1u;
      if (total_bins > kMaxBinEntries) {
        return -1;
      }
    }
  }

  std::vector<size_t> offsets(size_t(nt + 1), 0u);
  for (int32_t t = 0; t < nt; ++t) {
    offsets[size_t(t + 1)] = offsets[size_t(t)] + counts[size_t(t)];
  }
  std::vector<int32_t> bin_dabs(total_bins, 0);
  std::vector<size_t> cursor = offsets;
  for (int32_t di : order) {
    const AngeloPbrBrushDab &dab = dabs[di];
    if ((dab.flags & 1u) != 0u && !has_s) {
      continue;
    }
    for (int32_t t = 0; t < nt; ++t) {
      const AngeloPbrStrokeTile &tile = tiles[t];
      if (!is_surface) {
        if (dab.udim != tile.udim) {
          continue;
        }
        const float tx0 = float(tile.tx * ts);
        const float ty0 = float(tile.ty * ts);
        if (dab.hi[0] < tx0 || dab.lo[0] > tx0 + float(ts) || dab.hi[1] < ty0 ||
            dab.lo[1] > ty0 + float(ts))
        {
          continue;
        }
      }
      else {
        if (!overlap_aabb3(dab.lo, dab.hi, tile.aabb_lo, tile.aabb_hi)) {
          continue;
        }
      }
      bin_dabs[cursor[size_t(t)]++] = di;
    }
  }

  const float noise_amt = clamp01(desc->noise_amount);
  const float inv_noise_cell = (desc->noise_cell > 1e-4f) ? (1.0f / desc->noise_cell) : 1.0f;
  const uint32_t noise_seed = desc->noise_seed;
  const float cos_min = desc->cos_min;

  angelo_gpu_sim::parallel_for(nt, [&](int32_t t_begin, int32_t t_end) {
   for (int32_t t = t_begin; t < t_end; ++t) {
    out_tile_changed[t] = 0;
    const size_t b0 = offsets[size_t(t)];
    const size_t b1 = offsets[size_t(t + 1)];
    if (b0 >= b1) {
      continue;
    }
    const AngeloPbrStrokeTile &tile = tiles[t];
    float *p_m = tile.planes;
    float *p_c0 = tile.planes + plane_stride * 1u;
    float *p_c1 = tile.planes + plane_stride * 2u;
    float *p_c2 = tile.planes + plane_stride * 3u;
    float *p_q0 = tile.planes + plane_stride * 4u;
    float *p_q1 = tile.planes + plane_stride * 5u;
    float *p_q2 = tile.planes + plane_stride * 6u;
    float *p_op = (op_idx >= 0) ? (tile.planes + plane_stride * size_t(op_idx)) : nullptr;
    float *p_s = (s_idx >= 0) ? (tile.planes + plane_stride * size_t(s_idx)) : nullptr;

    const int32_t gx0 = tile.tx * ts;
    const int32_t gy0 = tile.ty * ts;
    const int32_t w_lim = std::min(ts, res - gx0);
    const int32_t h_lim = std::min(ts, res - gy0);
    if (w_lim <= 0 || h_lim <= 0) {
      continue;
    }

    uint8_t touched = 0;
    for (size_t bi = b0; bi < b1; ++bi) {
      const AngeloPbrBrushDab &dab = dabs[bin_dabs[bi]];
      const AngeloPbrBrushTip &tip = tips[dab.tip];
      const bool is_dual = (dab.flags & 1u) != 0u;

      int32_t x_min = 0, x_max = w_lim, y_min = 0, y_max = h_lim;
      if (!is_surface) {
        x_min = clamp_floor_i32(dab.lo[0] - float(gx0), 0, w_lim);
        x_max = clamp_ceil_i32(dab.hi[0] - float(gx0), 0, w_lim);
        y_min = clamp_floor_i32(dab.lo[1] - float(gy0), 0, h_lim);
        y_max = clamp_ceil_i32(dab.hi[1] - float(gy0), 0, h_lim);
        if (x_min >= x_max || y_min >= y_max) {
          continue;
        }
      }

      const float d_flow = clamp01(dab.flow);
      const float d_op = clamp01(dab.opacity);
      for (int32_t ly = y_min; ly < y_max; ++ly) {
        const size_t row_off = size_t(ly) * size_t(ts);
        const float py_tex = float(gy0 + ly) + 0.5f;
        for (int32_t lx = x_min; lx < x_max; ++lx) {
          const size_t idx = row_off + size_t(lx);
          if (tile.coverage && tile.coverage[idx] == 0) {
            continue;
          }
          float qx = 0.0f, qy = 0.0f;
          if (!is_surface) {
            const float dx = (float(gx0 + lx) + 0.5f) - dab.center[0];
            const float dy = py_tex - dab.center[1];
            qx = dx * dab.inv_u[0] + dy * dab.inv_u[1];
            qy = dx * dab.inv_v[0] + dy * dab.inv_v[1];
          }
          else {
            const float px = tile.position[idx * 3u + 0u];
            const float py = tile.position[idx * 3u + 1u];
            const float pz = tile.position[idx * 3u + 2u];
            if (px < dab.lo[0] || px > dab.hi[0] || py < dab.lo[1] || py > dab.hi[1] ||
                pz < dab.lo[2] || pz > dab.hi[2])
            {
              continue;
            }
            const float nx = float(tile.normal[idx * 3u + 0u]) * (1.0f / 127.0f);
            const float ny = float(tile.normal[idx * 3u + 1u]) * (1.0f / 127.0f);
            const float nz = float(tile.normal[idx * 3u + 2u]) * (1.0f / 127.0f);
            const float ndot = nx * dab.normal[0] + ny * dab.normal[1] + nz * dab.normal[2];
            if (ndot < cos_min) {
              continue;
            }
            const float dx = px - dab.center[0];
            const float dy = py - dab.center[1];
            const float dz = pz - dab.center[2];
            const float depth = dx * dab.normal[0] + dy * dab.normal[1] + dz * dab.normal[2];
            if (std::fabs(depth) * dab.inv_depth > 1.0f) {
              continue;
            }
            qx = dx * dab.inv_u[0] + dy * dab.inv_u[1] + dz * dab.inv_u[2];
            qy = dx * dab.inv_v[0] + dy * dab.inv_v[1] + dz * dab.inv_v[2];
          }

          if (qx < -1.0f || qx > 1.0f || qy < -1.0f || qy > 1.0f) {
            continue;
          }
          float cov = sample_tip_u16(tip, int32_t(dab.mip), qx, qy, dab.hardness);
          if (cov <= 1e-6f) {
            continue;
          }
          if (!is_dual && noise_amt > 0.0f) {
            const uint32_t nx_c = uint32_t(std::max(0.0f, std::floor(float(gx0 + lx) * inv_noise_cell)));
            const uint32_t ny_c = uint32_t(std::max(0.0f, std::floor(float(gy0 + ly) * inv_noise_cell)));
            const float n01 = hash01_u32(nx_c, ny_c, uint32_t(tile.udim), noise_seed);
            cov *= clamp01(1.0f - noise_amt * (1.0f - n01));
          }
          const float a = clamp01(cov * d_flow);
          if (a <= 1e-6f) {
            continue;
          }
          touched = 1;
          if (is_dual) {
            const float s_old = p_s[idx];
            p_s[idx] = clamp01(s_old + a * (1.0f - s_old));
          }
          else {
            const float m_old = p_m[idx];
            const float keep = 1.0f - a;
            p_m[idx] = clamp01(m_old * keep + a);
            if (has_col) {
              p_c0[idx] = p_c0[idx] * keep + dab.color[0] * a;
              p_c1[idx] = p_c1[idx] * keep + dab.color[1] * a;
              p_c2[idx] = p_c2[idx] * keep + dab.color[2] * a;
            }
            if (has_rmh) {
              p_q0[idx] = p_q0[idx] * keep + dab.rmh[0] * a;
              p_q1[idx] = p_q1[idx] * keep + dab.rmh[1] * a;
              p_q2[idx] = p_q2[idx] * keep + dab.rmh[2] * a;
            }
            if (p_op) {
              p_op[idx] = p_op[idx] * keep + d_op * a;
            }
          }
        }
      }
    }
    out_tile_changed[t] = touched;
   }
  }, 1);

  return ANGELO_GPUSIM_BACKEND_CPU;
}

}  // extern "C"
