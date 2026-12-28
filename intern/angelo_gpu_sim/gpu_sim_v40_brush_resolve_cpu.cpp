/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later
 *
 * Angelo v4.0.0 Deterministic Parallel CPU Painterly Brush Stroke Resolve Kernel.
 * Dual Brush (6 modes) + Halo-Aware Seam-Free Wet Edges + Premultiplied Opacity + Hash Dither.
 */

#include "angelo_gpu_sim_api.h"
#include "gpu_sim_parallel.hh"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <vector>

namespace {

static inline float clamp01(float v)
{
  return v < 0.0f ? 0.0f : (v > 1.0f ? 1.0f : v);
}

static inline float smoothstep01(float edge0, float edge1, float x)
{
  const float den = edge1 - edge0;
  if (den <= 1e-7f) {
    return x >= edge1 ? 1.0f : 0.0f;
  }
  const float t = clamp01((x - edge0) / den);
  return t * t * (3.0f - 2.0f * t);
}

static inline float hash01_u32(uint32_t x, uint32_t y, uint32_t udim, uint32_t seed)
{
  uint32_t h = x * 374761393u + y * 668265263u + udim * 2147483647u + seed * 1442695041u;
  h = (h ^ (h >> 13u)) * 1274126177u;
  h = h ^ (h >> 16u);
  return float(h & 0x00FFFFFFu) * (1.0f / 16777216.0f);
}

static inline float combine_dual_cov(float p, float s, int32_t mode)
{
  if (s <= 1e-6f || p <= 1e-6f) {
    return 0.0f;
  }
  switch (mode) {
    case ANGELO_PBR_DUAL_MULTIPLY:
      return p * s;
    case ANGELO_PBR_DUAL_DARKEN:
      return p < s ? p : s;
    case ANGELO_PBR_DUAL_OVERLAY: {
      const float ov = (p < 0.5f) ? (2.0f * p * s) : (1.0f - 2.0f * (1.0f - p) * (1.0f - s));
      return clamp01(ov * smoothstep01(0.0f, 0.05f, s));
    }
    case ANGELO_PBR_DUAL_COLOR_BURN:
      return clamp01(1.0f - (1.0f - p) / s);
    case ANGELO_PBR_DUAL_LINEAR_BURN: {
      const float v = p + s - 1.0f;
      return v > 0.0f ? v : 0.0f;
    }
    case ANGELO_PBR_DUAL_HARD_MIX: {
      const float w = 0.03f;
      const float gate = (p < w ? (p / w) : 1.0f) * (s < w ? (s / w) : 1.0f);
      return smoothstep01(-w, w, p + s - 1.0f) * gate;
    }
    default:
      return p * s;
  }
}

static void box_blur_1d_h(const float *src, float *dst, int32_t w, int32_t h, int32_t r)
{
  const float inv = 1.0f / float(2 * r + 1);
  for (int32_t y = 0; y < h; ++y) {
    const float *srow = src + size_t(y) * size_t(w);
    float *drow = dst + size_t(y) * size_t(w);
    float acc = 0.0f;
    for (int32_t k = -r; k <= r; ++k) {
      const int32_t ix = k < 0 ? 0 : (k >= w ? w - 1 : k);
      acc += srow[ix];
    }
    for (int32_t x = 0; x < w; ++x) {
      drow[x] = acc * inv;
      const int32_t add_x = (x + r + 1 < w) ? (x + r + 1) : (w - 1);
      const int32_t rem_x = (x - r >= 0) ? (x - r) : 0;
      acc += srow[add_x] - srow[rem_x];
    }
  }
}

static void box_blur_1d_v(const float *src, float *dst, int32_t w, int32_t h, int32_t r)
{
  const float inv = 1.0f / float(2 * r + 1);
  for (int32_t x = 0; x < w; ++x) {
    float acc = 0.0f;
    for (int32_t k = -r; k <= r; ++k) {
      const int32_t iy = k < 0 ? 0 : (k >= h ? h - 1 : k);
      acc += src[size_t(iy) * size_t(w) + size_t(x)];
    }
    for (int32_t y = 0; y < h; ++y) {
      dst[size_t(y) * size_t(w) + size_t(x)] = acc * inv;
      const int32_t add_y = (y + r + 1 < h) ? (y + r + 1) : (h - 1);
      const int32_t rem_y = (y - r >= 0) ? (y - r) : 0;
      acc += src[size_t(add_y) * size_t(w) + size_t(x)] -
             src[size_t(rem_y) * size_t(w) + size_t(x)];
    }
  }
}

static void gaussian3_box_blur(std::vector<float> &buf,
                               std::vector<float> &tmp,
                               int32_t w,
                               int32_t h,
                               int32_t r)
{
  const int32_t r_pass = std::max(1, r / 3);
  for (int32_t pass = 0; pass < 3; ++pass) {
    box_blur_1d_h(buf.data(), tmp.data(), w, h, r_pass);
    box_blur_1d_v(tmp.data(), buf.data(), w, h, r_pass);
  }
}

static inline float dither_byte_f32(float v, uint32_t gx, uint32_t gy, uint32_t udim, uint32_t seed)
{
  const float c = clamp01(v);
  const float h = hash01_u32(gx, gy, udim, seed);
  const float q = std::floor(c * 255.0f + h);
  return clamp01(q * (1.0f / 255.0f));
}

}  // namespace

extern "C" {

ANGELO_GPUSIM_API int32_t angelo_gpu_sim_pbr_stroke_resolve(
    const AngeloPbrStrokeResolveDesc *desc,
    const AngeloPbrStrokeTile *tiles,
    const int32_t *neighbors,
    const float *const *layer_rgba_in,
    const float *const *layer_rmh_in,
    float *const *layer_rgba_out,
    float *const *layer_rmh_out,
    int32_t backend)
{
  if (!desc || !tiles || !layer_rgba_in || !layer_rgba_out) {
    return -1;
  }
  if (desc->struct_size < sizeof(AngeloPbrStrokeResolveDesc) ||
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
  if (ts < 32 || ts > 256 || res < 64 || res > 8192 || nt < 1 || nt > 4096) {
    return -1;
  }
  for (int32_t t = 0; t < nt; ++t) {
    const AngeloPbrStrokeTile &tl = tiles[t];
    if (tl.struct_size != 0u && tl.struct_size < sizeof(AngeloPbrStrokeTile)) {
      return -1;
    }
    if (!tl.planes || !layer_rgba_in[t] || !layer_rgba_out[t] || tl.tx < 0 || tl.ty < 0 ||
        tl.tx * ts >= res || tl.ty * ts >= res)
    {
      return -1;
    }
  }

  const bool has_op = (desc->plane_flags & 1) != 0;
  const bool has_s = (desc->plane_flags & 2) != 0;
  const int32_t op_idx = has_op ? 7 : -1;
  const int32_t s_idx = has_s ? (has_op ? 8 : 7) : -1;
  const size_t plane_stride = size_t(ts) * size_t(ts);
  const bool use_dual = (desc->dual_enabled != 0) && has_s;
  const int32_t target = desc->target;
  /* Wet Edges never applies to ERASE (avoids hollow un-erased centers). */
  const bool use_wet = (desc->wet_enabled != 0) && (desc->wet_strength > 1e-6f) &&
                       (target != ANGELO_PBR_TARGET_ERASE);
  const int32_t halo = std::max(3, std::min(std::min(32, ts), desc->wet_radius));
  const float ws = clamp01(desc->wet_strength);
  const float wd = clamp01(desc->wet_darken);
  const float wr = clamp01(desc->wet_ridge);
  const float const_op = clamp01(desc->constant_opacity);
  const float mask_val = clamp01(desc->mask_value);
  const bool do_dither = (desc->dither_8bit != 0);
  const uint32_t dseed = desc->dither_seed;
  const int32_t ch_mask = (desc->channels == 0) ? 3 : desc->channels;
  const bool write_col = (ch_mask & 1) != 0;
  const bool write_rmh = (ch_mask & 2) != 0;

  auto tile_M = [&](int32_t ti, int32_t lx, int32_t ly) -> float {
    if (ti < 0 || ti >= nt) {
      return 0.0f;
    }
    const AngeloPbrStrokeTile &tl = tiles[ti];
    if (tl.tx * ts + lx >= res || tl.ty * ts + ly >= res) {
      return 0.0f;
    }
    const size_t idx = size_t(ly) * size_t(ts) + size_t(lx);
    const float m = clamp01(tl.planes[idx]);
    if (!use_dual) {
      return m;
    }
    const float s = clamp01(tl.planes[plane_stride * size_t(s_idx) + idx]);
    return combine_dual_cov(m, s, desc->dual_mode);
  };

  auto tile_K = [&](int32_t ti, int32_t lx, int32_t ly) -> float {
    /* Absent neighbor or out-of-canvas texel is uncovered (K=0) so Wet Edges never builds false rims. */
    if (ti < 0 || ti >= nt) {
      return 0.0f;
    }
    const AngeloPbrStrokeTile &tl = tiles[ti];
    if (tl.tx * ts + lx >= res || tl.ty * ts + ly >= res) {
      return 0.0f;
    }
    if (!tl.coverage) {
      return 1.0f;
    }
    return tl.coverage[size_t(ly) * size_t(ts) + size_t(lx)] != 0 ? 1.0f : 0.0f;
  };

  angelo_gpu_sim::parallel_for(nt, [&](int32_t t_begin, int32_t t_end) {
   for (int32_t t = t_begin; t < t_end; ++t) {
    const AngeloPbrStrokeTile &tile = tiles[t];
    const float *p_m = tile.planes;
    const float *p_c0 = tile.planes + plane_stride * 1u;
    const float *p_c1 = tile.planes + plane_stride * 2u;
    const float *p_c2 = tile.planes + plane_stride * 3u;
    const float *p_q0 = tile.planes + plane_stride * 4u;
    const float *p_q1 = tile.planes + plane_stride * 5u;
    const float *p_q2 = tile.planes + plane_stride * 6u;
    const float *p_op = (op_idx >= 0) ? (tile.planes + plane_stride * size_t(op_idx)) : nullptr;

    const float *in_c = layer_rgba_in[t];
    float *out_c = layer_rgba_out[t];
    const float *in_r = (layer_rmh_in && layer_rmh_in[t]) ? layer_rmh_in[t] : nullptr;
    float *out_r = (layer_rmh_out && layer_rmh_out[t]) ? layer_rmh_out[t] : nullptr;

    /* Initialize output tiles from input tiles so untouched channels/texels never leak garbage. */
    if (out_c != in_c) {
      std::memcpy(out_c, in_c, plane_stride * 4u * sizeof(float));
    }
    if (in_r && out_r && out_r != in_r) {
      std::memcpy(out_r, in_r, plane_stride * 4u * sizeof(float));
    }

    std::vector<float> mk_pad;
    std::vector<float> k_pad;
    int32_t pw = 0;
    if (use_wet) {
      pw = ts + 2 * halo;
      mk_pad.assign(size_t(pw) * size_t(pw), 0.0f);
      k_pad.assign(size_t(pw) * size_t(pw), 0.0f);
      int32_t nb[8] = {-1, -1, -1, -1, -1, -1, -1, -1};
      if (neighbors) {
        for (int32_t i = 0; i < 8; ++i) {
          nb[i] = neighbors[t * 8 + i];
        }
      }
      for (int32_t py = 0; py < pw; ++py) {
        int32_t gy_rel = py - halo;
        int32_t sy = (gy_rel < 0) ? -1 : (gy_rel >= ts ? 1 : 0);
        int32_t ly = gy_rel - sy * ts;
        for (int32_t px = 0; px < pw; ++px) {
          int32_t gx_rel = px - halo;
          int32_t sx = (gx_rel < 0) ? -1 : (gx_rel >= ts ? 1 : 0);
          int32_t lx = gx_rel - sx * ts;
          int32_t src_t = t;
          if (sx != 0 || sy != 0) {
            int32_t ni = -1;
            if (sy == -1 && sx == -1) ni = 0;
            else if (sy == -1 && sx == 0) ni = 1;
            else if (sy == -1 && sx == 1) ni = 2;
            else if (sy == 0 && sx == -1) ni = 3;
            else if (sy == 0 && sx == 1) ni = 4;
            else if (sy == 1 && sx == -1) ni = 5;
            else if (sy == 1 && sx == 0) ni = 6;
            else if (sy == 1 && sx == 1) ni = 7;
            src_t = (ni >= 0) ? nb[ni] : -1;
          }
          const float k = tile_K(src_t, lx, ly);
          const float m = (k > 0.0f) ? tile_M(src_t, lx, ly) : 0.0f;
          mk_pad[size_t(py) * size_t(pw) + size_t(px)] = m * k;
          k_pad[size_t(py) * size_t(pw) + size_t(px)] = k;
        }
      }
      std::vector<float> tmp(size_t(pw) * size_t(pw), 0.0f);
      gaussian3_box_blur(mk_pad, tmp, pw, pw, halo);
      gaussian3_box_blur(k_pad, tmp, pw, pw, halo);
    }

    const int32_t gx0 = tile.tx * ts;
    const int32_t gy0 = tile.ty * ts;
    const int32_t w_lim = std::min(ts, res - gx0);
    const int32_t h_lim = std::min(ts, res - gy0);
    const float eps = 1e-6f;

    for (int32_t ly = 0; ly < h_lim; ++ly) {
      const size_t row = size_t(ly) * size_t(ts);
      for (int32_t lx = 0; lx < w_lim; ++lx) {
        const size_t idx = row + size_t(lx);
        const size_t c4 = idx * 4u;
        const float m_raw = p_m[idx];
        if (m_raw <= eps) {
          continue;
        }
        const float M = tile_M(t, lx, ly);
        if (M <= eps) {
          continue;
        }
        const float op_s = p_op ? clamp01(p_op[idx] / m_raw) : const_op;
        float M_wet = M;
        float E = 0.0f;
        if (use_wet) {
          const size_t pi = size_t(ly + halo) * size_t(pw) + size_t(lx + halo);
          const float m_blur = (k_pad[pi] > eps) ? (mk_pad[pi] / k_pad[pi]) : M;
          const float interior = clamp01(m_blur);
          E = clamp01(M - interior) * 2.0f;
          E = clamp01(E);
          M_wet = clamp01(M * (1.0f - ws * interior * 0.72f) + ws * E * 0.45f);
        }
        const float a_s = clamp01(M_wet * op_s);
        const uint32_t gx = uint32_t(gx0 + lx);
        const uint32_t gy = uint32_t(gy0 + ly);

        if (target == ANGELO_PBR_TARGET_MASK) {
          const float mv = clamp01(in_c[c4 + 0u] * (1.0f - a_s) + mask_val * a_s);
          float o0 = mv, o1 = mv, o2 = mv;
          if (do_dither) {
            o0 = dither_byte_f32(o0, gx, gy, uint32_t(tile.udim), dseed + 1u);
            o1 = dither_byte_f32(o1, gx, gy, uint32_t(tile.udim), dseed + 2u);
            o2 = dither_byte_f32(o2, gx, gy, uint32_t(tile.udim), dseed + 3u);
          }
          out_c[c4 + 0u] = o0;
          out_c[c4 + 1u] = o1;
          out_c[c4 + 2u] = o2;
          out_c[c4 + 3u] = 1.0f;
        }
        else if (target == ANGELO_PBR_TARGET_ERASE) {
          float o3 = clamp01(in_c[c4 + 3u] * (1.0f - a_s));
          if (do_dither) {
            o3 = dither_byte_f32(o3, gx, gy, uint32_t(tile.udim), dseed + 4u);
          }
          out_c[c4 + 3u] = o3;
        }
        else {
          if (write_col) {
            const float dark = use_wet ? (1.0f - wd * E * M) : 1.0f;
            const float c0 = clamp01((p_c0[idx] / m_raw) * dark);
            const float c1 = clamp01((p_c1[idx] / m_raw) * dark);
            const float c2 = clamp01((p_c2[idx] / m_raw) * dark);
            const float a_l = clamp01(in_c[c4 + 3u]);
            const float a_out = clamp01(a_s + a_l * (1.0f - a_s));
            float o0 = in_c[c4 + 0u], o1 = in_c[c4 + 1u], o2 = in_c[c4 + 2u], o3 = a_out;
            if (a_out > eps) {
              const float w_l = a_l * (1.0f - a_s);
              const float inv_ao = 1.0f / a_out;
              o0 = clamp01((c0 * a_s + in_c[c4 + 0u] * w_l) * inv_ao);
              o1 = clamp01((c1 * a_s + in_c[c4 + 1u] * w_l) * inv_ao);
              o2 = clamp01((c2 * a_s + in_c[c4 + 2u] * w_l) * inv_ao);
            }
            if (do_dither) {
              o0 = dither_byte_f32(o0, gx, gy, uint32_t(tile.udim), dseed + 1u);
              o1 = dither_byte_f32(o1, gx, gy, uint32_t(tile.udim), dseed + 2u);
              o2 = dither_byte_f32(o2, gx, gy, uint32_t(tile.udim), dseed + 3u);
              o3 = dither_byte_f32(o3, gx, gy, uint32_t(tile.udim), dseed + 4u);
            }
            out_c[c4 + 0u] = o0;
            out_c[c4 + 1u] = o1;
            out_c[c4 + 2u] = o2;
            out_c[c4 + 3u] = o3;
          }
          if (write_rmh && in_r && out_r) {
            float q0 = clamp01(p_q0[idx] / m_raw);
            float q1 = clamp01(p_q1[idx] / m_raw);
            float q2 = clamp01(p_q2[idx] / m_raw);
            if (use_wet) {
              q0 = clamp01(q0 * (1.0f - 0.5f * wd * E));
              q2 = clamp01(q2 + wr * E);
            }
            float r0 = clamp01(in_r[c4 + 0u] * (1.0f - a_s) + q0 * a_s);
            float r1 = clamp01(in_r[c4 + 1u] * (1.0f - a_s) + q1 * a_s);
            float r2 = clamp01(in_r[c4 + 2u] * (1.0f - a_s) + q2 * a_s);
            if (do_dither) {
              r0 = dither_byte_f32(r0, gx, gy, uint32_t(tile.udim), dseed + 101u);
              r1 = dither_byte_f32(r1, gx, gy, uint32_t(tile.udim), dseed + 102u);
              r2 = dither_byte_f32(r2, gx, gy, uint32_t(tile.udim), dseed + 103u);
            }
            out_r[c4 + 0u] = r0;
            out_r[c4 + 1u] = r1;
            out_r[c4 + 2u] = r2;
            out_r[c4 + 3u] = 1.0f;
          }
        }
      }
    }
   }
  }, 1);

  return ANGELO_GPUSIM_BACKEND_CPU;
}

}  // extern "C"
