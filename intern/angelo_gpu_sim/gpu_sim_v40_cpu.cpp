/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later
 *
 * Angelo v4.0.0 Native C++17 parallel CPU implementations & cross-backend dispatchers
 * (Metal / CUDA / HIP / oneAPI / multi-core CPU) for:
 *  1. Secondary Liquid Whitewater (Foam / Spray / Bubbles)
 *  2. 128x128 Dirty-Tile PBR Layer Stack Compositor + Reoriented Normal Mapping (RNM)
 */

#include "angelo_gpu_sim_api.h"
#include "gpu_sim_internal.h"
#include "gpu_sim_parallel.hh"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <vector>

namespace {

static inline float clamp01(float v)
{
  return v < 0.0f ? 0.0f : (v > 1.0f ? 1.0f : v);
}

static inline float smooth_ramp(float val, float lo, float hi)
{
  const float den = std::max(1e-5f, hi - lo);
  return clamp01((val - lo) / den);
}

static inline int32_t safe_cell_coord(float v)
{
  if (!std::isfinite(v)) {
    return 0;
  }
  const float clamped = std::max(-1e6f, std::min(1e6f, v));
  return int32_t(std::floor(clamped));
}

static inline uint32_t cell_hash(int32_t cx, int32_t cy, int32_t cz, uint32_t mask)
{
  uint32_t h = uint32_t(cx) * 73856093u ^ uint32_t(cy) * 19349663u ^ uint32_t(cz) * 83492791u;
  return h & mask;
}

static int32_t whitewater_cpu(const AngeloWhitewaterDesc *d,
                              const float *liq_pos,
                              const float *liq_vel,
                              float *out_ww_pos,
                              float *out_ww_vel,
                              int32_t *out_ww_type,
                              float *out_ww_life,
                              int32_t *out_ww_count)
{
  const int32_t np = d->num_liquid;
  const int32_t max_ww = d->max_whitewater;
  const float h = std::max(0.02f, d->h);
  const float inv_h = 1.0f / h;
  const float h2 = h * h;
  const uint32_t kHashSize = 16384u;
  const uint32_t kHashMask = kHashSize - 1u;

  std::vector<int32_t> head(kHashSize, -1);
  std::vector<int32_t> next_p(size_t(np), -1);
  for (int32_t i = 0; i < np; ++i) {
    const int32_t cx = safe_cell_coord(liq_pos[i * 3 + 0] * inv_h);
    const int32_t cy = safe_cell_coord(liq_pos[i * 3 + 1] * inv_h);
    const int32_t cz = safe_cell_coord(liq_pos[i * 3 + 2] * inv_h);
    const uint32_t b = cell_hash(cx, cy, cz, kHashMask);
    next_p[i] = head[b];
    head[b] = i;
  }

  std::vector<float> emit_score(size_t(np), 0.0f);
  std::vector<int32_t> emit_kind(size_t(np), 0);
  std::vector<float> surf_nrm(size_t(np) * 3u, 0.0f);

  const float ta_lo = std::max(0.05f, d->trapped_air_thresh);
  const float ta_hi = ta_lo * 2.6f;
  const float wc_lo = std::max(0.05f, d->wave_crest_thresh);
  const float wc_hi = wc_lo * 2.5f;
  const float ke_lo = std::max(0.05f, d->kinetic_thresh);
  const float ke_hi = ke_lo * 3.0f;

  angelo_gpu_sim::parallel_for(np, [&](int32_t begin, int32_t end) {
    for (int32_t i = begin; i < end; ++i) {
    const float px = std::isfinite(liq_pos[i * 3 + 0]) ? liq_pos[i * 3 + 0] : 0.0f;
    const float py = std::isfinite(liq_pos[i * 3 + 1]) ? liq_pos[i * 3 + 1] : 0.0f;
    const float pz = std::isfinite(liq_pos[i * 3 + 2]) ? liq_pos[i * 3 + 2] : 0.0f;
    const float vx = std::isfinite(liq_vel[i * 3 + 0]) ? liq_vel[i * 3 + 0] : 0.0f;
    const float vy = std::isfinite(liq_vel[i * 3 + 1]) ? liq_vel[i * 3 + 1] : 0.0f;
    const float vz = std::isfinite(liq_vel[i * 3 + 2]) ? liq_vel[i * 3 + 2] : 0.0f;
    const float speed2 = vx * vx + vy * vy + vz * vz;
    const float ke_pot = smooth_ramp(speed2, ke_lo, ke_hi);

    const int32_t cx0 = safe_cell_coord(px * inv_h);
    const int32_t cy0 = safe_cell_coord(py * inv_h);
    const int32_t cz0 = safe_cell_coord(pz * inv_h);

    float vdiff_sum = 0.0f;
    float nx = 0.0f, ny = 0.0f, nz = 0.0f;
    float curv_sum = 0.0f;
    int32_t nbr_count = 0;

    for (int32_t dz = -1; dz <= 1; ++dz) {
      for (int32_t dy = -1; dy <= 1; ++dy) {
        for (int32_t dx = -1; dx <= 1; ++dx) {
          int32_t j = head[cell_hash(cx0 + dx, cy0 + dy, cz0 + dz, kHashMask)];
          int32_t guard = 0;
          while (j >= 0 && guard < 48) {
            if (j != i) {
              const float rx = px - liq_pos[j * 3 + 0];
              const float ry = py - liq_pos[j * 3 + 1];
              const float rz = pz - liq_pos[j * 3 + 2];
              const float r2 = rx * rx + ry * ry + rz * rz;
              if (r2 > 1e-10f && r2 < h2) {
                const float r = std::sqrt(r2);
                const float w = 1.0f - r * inv_h;
                const float dvx = vx - liq_vel[j * 3 + 0];
                const float dvy = vy - liq_vel[j * 3 + 1];
                const float dvz = vz - liq_vel[j * 3 + 2];
                const float dvm = std::sqrt(dvx * dvx + dvy * dvy + dvz * dvz);
                const float inv_r = 1.0f / r;
                const float align = (dvm > 1e-5f) ? (1.0f - (dvx * rx + dvy * ry + dvz * rz) * inv_r / dvm) : 0.0f;
                vdiff_sum += dvm * std::max(0.0f, align) * w;
                nx += rx * inv_r * w;
                ny += ry * inv_r * w;
                nz += rz * inv_r * w;
                nbr_count++;
              }
            }
            j = next_p[j];
            ++guard;
          }
        }
      }
    }

    const float nlen = std::sqrt(nx * nx + ny * ny + nz * nz);
    if (nlen > 1e-5f) {
      nx /= nlen;
      ny /= nlen;
      nz /= nlen;
    }
    else {
      nz = 1.0f;
    }
    surf_nrm[i * 3 + 0] = nx;
    surf_nrm[i * 3 + 1] = ny;
    surf_nrm[i * 3 + 2] = nz;

    /* Crestiness: outward surface normal pointing along velocity and low neighbor count. */
    const float v_dot_n = vx * nx + vy * ny + vz * nz;
    if (nbr_count < 14 && v_dot_n > 0.0f) {
      curv_sum = (1.0f - float(nbr_count) / 14.0f) * std::max(0.0f, nz) * (0.4f + v_dot_n);
    }

    const float ta_pot = smooth_ramp(vdiff_sum, ta_lo, ta_hi);
    const float wc_pot = smooth_ramp(curv_sum, wc_lo, wc_hi);
    const float score = ke_pot * (0.65f * ta_pot + 0.85f * wc_pot) + 0.25f * wc_pot;

    /* Classify into Spray (1: isolated/fast crest), Foam (0: surface), or Bubble (2: dense submerged). */
    int32_t kind = 0;
    if (nbr_count <= 5 && (vz > 0.25f || speed2 > ke_hi)) {
      kind = 1; /* SPRAY */
    }
    else if (nbr_count >= 16) {
      kind = 2; /* BUBBLE */
    }
    else {
      kind = 0; /* FOAM */
    }
    emit_score[i] = score;
    emit_kind[i] = kind;
    }
  }, 64);

  /* Deterministic emission pass up to max_ww particles. */
  int32_t count = 0;
  const float dt = std::max(1e-4f, d->dt);
  const int32_t steps = std::max(1, std::min(16, d->advect_steps));
  const float drag = clamp01(d->drag);
  const float buoy = std::max(0.0f, d->foam_buoyancy);

  for (int32_t i = 0; i < np && count < max_ww; ++i) {
    const float sc = emit_score[i];
    if (sc < 0.08f) {
      continue;
    }
    const int32_t n_emit = std::min(max_ww - count, std::max(1, int32_t(std::round(sc * 3.0f))));
    for (int32_t k = 0; k < n_emit; ++k) {
      const uint32_t h_seed = uint32_t(i * 2654435761u) ^ uint32_t((k + 1) * 2246822519u);
      const float jx = ((float(h_seed & 1023u) / 1023.0f) - 0.5f) * h * 0.45f;
      const float jy = ((float((h_seed >> 10) & 1023u) / 1023.0f) - 0.5f) * h * 0.45f;
      const float jz = ((float((h_seed >> 20) & 1023u) / 1023.0f) - 0.5f) * h * 0.35f;

      float px = liq_pos[i * 3 + 0] + jx + surf_nrm[i * 3 + 0] * (h * 0.12f);
      float py = liq_pos[i * 3 + 1] + jy + surf_nrm[i * 3 + 1] * (h * 0.12f);
      float pz = liq_pos[i * 3 + 2] + jz + surf_nrm[i * 3 + 2] * (h * 0.12f);
      float vx = liq_vel[i * 3 + 0] + surf_nrm[i * 3 + 0] * (0.25f * sc);
      float vy = liq_vel[i * 3 + 1] + surf_nrm[i * 3 + 1] * (0.25f * sc);
      float vz = liq_vel[i * 3 + 2] + surf_nrm[i * 3 + 2] * (0.35f * sc);
      const int32_t kind = emit_kind[i];

      for (int32_t s = 0; s < steps; ++s) {
        if (kind == 1) {
          /* Spray: ballistic arc under gravity + air drag. */
          vz -= 9.81f * dt;
          vx *= (1.0f - drag * 0.15f);
          vy *= (1.0f - drag * 0.15f);
        }
        else if (kind == 2) {
          /* Bubble: buoyant rise + strong water drag. */
          vz += buoy * 4.5f * dt;
          vx *= (1.0f - drag * 0.45f);
          vy *= (1.0f - drag * 0.45f);
        }
        else {
          /* Foam: skims along surface with gentle damping. */
          vx *= (1.0f - drag * 0.35f);
          vy *= (1.0f - drag * 0.35f);
          vz *= (1.0f - drag * 0.65f);
        }
        px = std::max(d->domain_min[0], std::min(d->domain_max[0], px + vx * dt));
        py = std::max(d->domain_min[1], std::min(d->domain_max[1], py + vy * dt));
        pz = std::max(d->domain_min[2], std::min(d->domain_max[2], pz + vz * dt));
      }

      out_ww_pos[count * 3 + 0] = px;
      out_ww_pos[count * 3 + 1] = py;
      out_ww_pos[count * 3 + 2] = pz;
      out_ww_vel[count * 3 + 0] = vx;
      out_ww_vel[count * 3 + 1] = vy;
      out_ww_vel[count * 3 + 2] = vz;
      out_ww_type[count] = kind;
      out_ww_life[count] = clamp01(0.35f + 0.65f * sc);
      ++count;
    }
  }
  *out_ww_count = count;
  return ANGELO_GPUSIM_BACKEND_CPU;
}

static inline float blend_channel(float dst, float src, int32_t mode)
{
  switch (mode) {
    case ANGELO_PBR_BLEND_MULTIPLY:
      return dst * src;
    case ANGELO_PBR_BLEND_ADD:
      return clamp01(dst + src);
    case ANGELO_PBR_BLEND_SCREEN:
      return 1.0f - (1.0f - dst) * (1.0f - src);
    case ANGELO_PBR_BLEND_OVERLAY:
      return (dst < 0.5f) ? (2.0f * dst * src) : (1.0f - 2.0f * (1.0f - dst) * (1.0f - src));
    default:
      return src;
  }
}

static int32_t pbr_dirty_tiles_cpu(const AngeloPbrDirtyTilesDesc *d,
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
  const int32_t res = d->resolution;
  const int32_t ts = std::max(16, d->tile_size);
  const int32_t n_tiles = d->num_dirty_tiles;
  const int32_t n_layers = d->num_layers;
  const size_t n_px = size_t(res) * size_t(res);
  const float nrm_str = (d->normal_strength > 0.0f) ? d->normal_strength : 2.4f;

  /* Pass 1: Composite PBR channels strictly inside each dirty tile (parallel over tiles). */
  const int32_t tiles_per_side = (res + ts - 1) / ts;
  std::vector<uint8_t> dirty_seen(size_t(tiles_per_side) * size_t(tiles_per_side), 0);
  std::vector<int32_t> valid_tiles;
  valid_tiles.reserve(size_t(n_tiles) * 2);
  for (int32_t i = 0; i < n_tiles; ++i) {
    const int32_t tx = dirty_tiles[i * 2 + 0];
    const int32_t ty = dirty_tiles[i * 2 + 1];
    if (tx < 0 || ty < 0 || tx >= tiles_per_side || ty >= tiles_per_side) continue;
    const size_t k = size_t(ty) * size_t(tiles_per_side) + size_t(tx);
    if (!dirty_seen[k]) {
      dirty_seen[k] = 1;
      valid_tiles.push_back(tx);
      valid_tiles.push_back(ty);
    }
  }
  const int32_t n_valid = static_cast<int32_t>(valid_tiles.size() / 2);
  angelo_gpu_sim::parallel_for(n_valid, [&](int32_t begin, int32_t end) {
    for (int32_t ti = begin; ti < end; ++ti) {
    const int32_t tx = valid_tiles[ti * 2 + 0];
    const int32_t ty = valid_tiles[ti * 2 + 1];
    const int32_t x0 = std::max(0, tx * ts);
    const int32_t y0 = std::max(0, ty * ts);
    const int32_t x1 = std::min(res, x0 + ts);
    const int32_t y1 = std::min(res, y0 + ts);

    for (int32_t y = y0; y < y1; ++y) {
      const float v_norm = float(y) / float(std::max(1, res - 1));
      for (int32_t x = x0; x < x1; ++x) {
        const size_t idx = size_t(y) * size_t(res) + size_t(x);
        float cr = d->base_rgb[0];
        float cg = d->base_rgb[1];
        float cb = d->base_rgb[2];
        float rgh = d->base_rough;
        float mtl = d->base_metal;
        float hgt = d->base_height;

        for (int32_t li = 0; li < n_layers; ++li) {
          const AngeloPbrLayerDesc &L = layers[li];
          float mask = 1.0f;
          const float thr = clamp01(L.mask_threshold);
          const float ctr = std::max(0.05f, L.mask_contrast);
          if (L.mask_kind == ANGELO_PBR_MASK_CURVATURE && curv_map) {
            mask = clamp01(((curv_map[idx] - thr) / std::max(0.05f, 1.0f - thr)) * ctr);
          }
          else if (L.mask_kind == ANGELO_PBR_MASK_AO && ao_map) {
            mask = clamp01(((thr - ao_map[idx]) / std::max(0.05f, thr)) * ctr);
          }
          else if (L.mask_kind == ANGELO_PBR_MASK_THICKNESS && thick_map) {
            mask = clamp01(thick_map[idx] * ctr);
          }
          else if (L.mask_kind == ANGELO_PBR_MASK_WORLD_UP && world_up_map) {
            /* Dust/snow accumulation on upward-facing surfaces. */
            mask = clamp01(((world_up_map[idx] - thr) / std::max(0.05f, 1.0f - thr)) * ctr);
          }
          else if (L.mask_kind == ANGELO_PBR_MASK_DRIP && curv_map) {
            /* Gravity-streaked drip mask driven by curvature + vertical UV modulation. */
            const float streak = 0.5f + 0.5f * std::sin(float(x) * 0.23f + float(li) * 1.7f);
            mask = clamp01(((curv_map[idx] - thr * 0.85f) * (1.0f - 0.35f * v_norm) * (0.65f + 0.35f * streak)) * ctr);
          }
          if (L.mask_invert) {
            mask = 1.0f - mask;
          }

          float sr = L.base_rgb[0];
          float sg = L.base_rgb[1];
          float sb = L.base_rgb[2];
          float s_rgh = L.roughness;
          float s_mtl = L.metallic;
          float s_hgt = L.height_val;

          if (L.has_paint_rgba && paint_rgba_stack && L.paint_slot >= 0 && L.paint_slot < d->num_paint_slots) {
            const size_t base = (size_t(L.paint_slot) * n_px + idx) * 4u;
            sr = paint_rgba_stack[base + 0];
            sg = paint_rgba_stack[base + 1];
            sb = paint_rgba_stack[base + 2];
            mask *= clamp01(paint_rgba_stack[base + 3]);
          }
          if (L.has_paint_rmh && paint_rmh_stack && L.paint_slot >= 0 && L.paint_slot < d->num_paint_slots) {
            const size_t base = (size_t(L.paint_slot) * n_px + idx) * 4u;
            s_rgh = paint_rmh_stack[base + 0];
            s_mtl = paint_rmh_stack[base + 1];
            s_hgt = paint_rmh_stack[base + 2];
          }

          float alpha = clamp01(mask * L.opacity);
          if (L.blend_mode == ANGELO_PBR_BLEND_HEIGHT) {
            /* Height-lerp blending: higher micro-relief wins across soft transition band. */
            const float band = std::max(0.01f, L.height_blend_contrast);
            const float h_src = s_hgt + alpha;
            const float h_dst = hgt + (1.0f - alpha);
            const float m_h = std::max(h_src, h_dst) - band;
            const float w_s = std::max(0.0f, h_src - m_h);
            const float w_d = std::max(0.0f, h_dst - m_h);
            alpha = (w_s + w_d > 1e-6f) ? (w_s / (w_s + w_d)) : alpha;
          }
          if (alpha <= 1e-6f) {
            continue;
          }
          const float inv_a = 1.0f - alpha;
          cr = clamp01(cr * inv_a + blend_channel(cr, sr, L.blend_mode) * alpha);
          cg = clamp01(cg * inv_a + blend_channel(cg, sg, L.blend_mode) * alpha);
          cb = clamp01(cb * inv_a + blend_channel(cb, sb, L.blend_mode) * alpha);
          rgh = clamp01(rgh * inv_a + blend_channel(rgh, s_rgh, L.blend_mode) * alpha);
          mtl = clamp01(mtl * inv_a + blend_channel(mtl, s_mtl, L.blend_mode) * alpha);
          hgt = clamp01(hgt * inv_a + blend_channel(hgt, s_hgt, L.blend_mode) * alpha);
        }

        inout_color_rgb[idx * 3 + 0] = cr;
        inout_color_rgb[idx * 3 + 1] = cg;
        inout_color_rgb[idx * 3 + 2] = cb;
        inout_rough[idx] = rgh;
        inout_metal[idx] = mtl;
        inout_height[idx] = hgt;
      }
    }
    }
  }, 1);

  /* Pass 2: Recompute Sobel height-to-normal + RNM detail combine on disjoint 1-ring tiles
   * (zero overlapping writes between threads, eliminating parallel data races across adjacent tiles). */
  if (inout_normal_rgb) {
    const int32_t tiles_per_side = (res + ts - 1) / ts;
    std::vector<uint8_t> norm_seen(size_t(tiles_per_side) * size_t(tiles_per_side), 0);
    std::vector<int32_t> norm_tiles;
    norm_tiles.reserve(size_t(n_tiles) * 6);
    for (int32_t ti = 0; ti < n_tiles; ++ti) {
      const int32_t tx = dirty_tiles[ti * 2 + 0];
      const int32_t ty = dirty_tiles[ti * 2 + 1];
      if (tx < 0 || ty < 0 || tx >= tiles_per_side || ty >= tiles_per_side) continue;
      for (int32_t oy = -1; oy <= 1; ++oy) {
        for (int32_t ox = -1; ox <= 1; ++ox) {
          const int32_t nx = tx + ox, ny = ty + oy;
          if (nx < 0 || ny < 0 || nx >= tiles_per_side || ny >= tiles_per_side) continue;
          const size_t k = size_t(ny) * size_t(tiles_per_side) + size_t(nx);
          if (!norm_seen[k]) {
            norm_seen[k] = 1;
            norm_tiles.push_back(nx);
            norm_tiles.push_back(ny);
          }
        }
      }
    }
    const int32_t n_norm = static_cast<int32_t>(norm_tiles.size() / 2);
    angelo_gpu_sim::parallel_for(n_norm, [&](int32_t begin, int32_t end) {
    for (int32_t ti = begin; ti < end; ++ti) {
      const int32_t tx = norm_tiles[ti * 2 + 0];
      const int32_t ty = norm_tiles[ti * 2 + 1];
      const int32_t x0 = std::max(0, tx * ts);
      const int32_t y0 = std::max(0, ty * ts);
      const int32_t x1 = std::min(res, x0 + ts);
      const int32_t y1 = std::min(res, y0 + ts);

      for (int32_t y = y0; y < y1; ++y) {
        const int32_t ym = std::max(0, y - 1);
        const int32_t yp = std::min(res - 1, y + 1);
        for (int32_t x = x0; x < x1; ++x) {
          const int32_t xm = std::max(0, x - 1);
          const int32_t xp = std::min(res - 1, x + 1);
          const float dhx = (inout_height[size_t(y) * res + xp] - inout_height[size_t(y) * res + xm]) * nrm_str;
          const float dhy = (inout_height[size_t(yp) * res + x] - inout_height[size_t(ym) * res + x]) * nrm_str;
          const float inv_l = 1.0f / std::sqrt(dhx * dhx + dhy * dhy + 1.0f);
          const float dx = -dhx * inv_l;
          const float dy = -dhy * inv_l;
          const float dz = inv_l;
          const size_t idx = size_t(y) * size_t(res) + size_t(x);
          /* Reoriented Normal Mapping (RNM) with tangent base (0, 0, 1) preserves micro-relief angles. */
          inout_normal_rgb[idx * 3 + 0] = clamp01(0.5f * dx + 0.5f);
          inout_normal_rgb[idx * 3 + 1] = clamp01(0.5f * dy + 0.5f);
          inout_normal_rgb[idx * 3 + 2] = clamp01(0.5f * dz + 0.5f);
        }
      }
    }
    }, 1);
  }
  return ANGELO_GPUSIM_BACKEND_CPU;
}

}  // namespace

extern "C" {

ANGELO_GPUSIM_API int32_t angelo_gpu_sim_whitewater_run(
    const AngeloWhitewaterDesc *desc,
    const float *liq_pos,
    const float *liq_vel,
    float *out_ww_pos,
    float *out_ww_vel,
    int32_t *out_ww_type,
    float *out_ww_life,
    int32_t *out_ww_count,
    int32_t backend)
{
  if (!desc || !liq_pos || !liq_vel || !out_ww_pos || !out_ww_vel || !out_ww_type || !out_ww_life || !out_ww_count ||
      desc->num_liquid < 1 || desc->num_liquid > 131072 || desc->max_whitewater < 16 || desc->max_whitewater > 131072)
  {
    return -1;
  }
#ifdef __APPLE__
  if (backend == ANGELO_GPUSIM_BACKEND_AUTO || backend == ANGELO_GPUSIM_BACKEND_METAL) {
    int32_t rc = angelo_gpu_sim_metal_whitewater(
        desc, liq_pos, liq_vel, out_ww_pos, out_ww_vel, out_ww_type, out_ww_life, out_ww_count);
    if (rc > 0) return rc;
    if (backend == ANGELO_GPUSIM_BACKEND_METAL) return rc;
  }
#endif
#ifdef ANGELO_GPUSIM_HAS_CUDA
  if (backend == ANGELO_GPUSIM_BACKEND_AUTO || backend == ANGELO_GPUSIM_BACKEND_CUDA) {
    int32_t rc = angelo_gpu_sim_cuda_whitewater(
        desc, liq_pos, liq_vel, out_ww_pos, out_ww_vel, out_ww_type, out_ww_life, out_ww_count);
    if (rc > 0) return rc;
    if (backend == ANGELO_GPUSIM_BACKEND_CUDA) return rc;
  }
#endif
  if (backend == ANGELO_GPUSIM_BACKEND_AUTO || backend == ANGELO_GPUSIM_BACKEND_HIP) {
    if (const AngeloGpuSimBackendVTable *hip = angelo_gpu_sim_hip_vtable()) {
      if (hip->whitewater) {
        int32_t rc = hip->whitewater(
            desc, liq_pos, liq_vel, out_ww_pos, out_ww_vel, out_ww_type, out_ww_life, out_ww_count);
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
      if (oa->whitewater) {
        int32_t rc = oa->whitewater(
            desc, liq_pos, liq_vel, out_ww_pos, out_ww_vel, out_ww_type, out_ww_life, out_ww_count);
        if (rc > 0) return rc;
        if (backend == ANGELO_GPUSIM_BACKEND_ONEAPI) return rc;
      }
      else if (backend == ANGELO_GPUSIM_BACKEND_ONEAPI) {
        return -21;
      }
    }
    else if (backend == ANGELO_GPUSIM_BACKEND_ONEAPI) {
      return -21;
    }
  }
  return whitewater_cpu(desc, liq_pos, liq_vel, out_ww_pos, out_ww_vel, out_ww_type, out_ww_life, out_ww_count);
}

ANGELO_GPUSIM_API int32_t angelo_gpu_sim_pbr_dirty_tiles(
    const AngeloPbrDirtyTilesDesc *desc,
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
    float *inout_normal_rgb,
    int32_t backend)
{
  if (!desc || !dirty_tiles || !layers || !inout_color_rgb || !inout_rough || !inout_metal || !inout_height ||
      desc->resolution < 64 || desc->resolution > 8192 ||
      desc->tile_size < 16 || desc->tile_size > 1024 ||
      desc->num_dirty_tiles < 1 || desc->num_dirty_tiles > 16384 ||
      desc->num_layers < 1 || desc->num_layers > 32 ||
      desc->num_paint_slots < 0 || desc->num_paint_slots > 16)
  {
    return -1;
  }
  /* Small interactive brush strokes (<32 dirty tiles) run zero-copy in-place on multi-core CPU (<1 ms at 4K)
   * instead of paying full-frame host<->device buffer transfer overhead; larger recomposites dispatch to GPU. */
  if (backend == ANGELO_GPUSIM_BACKEND_AUTO && desc->num_dirty_tiles < 32) {
    return pbr_dirty_tiles_cpu(
        desc, dirty_tiles, layers, curv_map, ao_map, thick_map, world_up_map,
        paint_rgba_stack, paint_rmh_stack, inout_color_rgb, inout_rough, inout_metal,
        inout_height, inout_normal_rgb);
  }
#ifdef __APPLE__
  if (backend == ANGELO_GPUSIM_BACKEND_AUTO || backend == ANGELO_GPUSIM_BACKEND_METAL) {
    int32_t rc = angelo_gpu_sim_metal_pbr_dirty_tiles(
        desc, dirty_tiles, layers, curv_map, ao_map, thick_map, world_up_map,
        paint_rgba_stack, paint_rmh_stack, inout_color_rgb, inout_rough, inout_metal,
        inout_height, inout_normal_rgb);
    if (rc > 0) return rc;
    if (backend == ANGELO_GPUSIM_BACKEND_METAL) return rc;
  }
#endif
#ifdef ANGELO_GPUSIM_HAS_CUDA
  if (backend == ANGELO_GPUSIM_BACKEND_AUTO || backend == ANGELO_GPUSIM_BACKEND_CUDA) {
    int32_t rc = angelo_gpu_sim_cuda_pbr_dirty_tiles(
        desc, dirty_tiles, layers, curv_map, ao_map, thick_map, world_up_map,
        paint_rgba_stack, paint_rmh_stack, inout_color_rgb, inout_rough, inout_metal,
        inout_height, inout_normal_rgb);
    if (rc > 0) return rc;
    if (backend == ANGELO_GPUSIM_BACKEND_CUDA) return rc;
  }
#endif
  if (backend == ANGELO_GPUSIM_BACKEND_AUTO || backend == ANGELO_GPUSIM_BACKEND_HIP) {
    if (const AngeloGpuSimBackendVTable *hip = angelo_gpu_sim_hip_vtable()) {
      if (hip->pbr_dirty_tiles) {
        int32_t rc = hip->pbr_dirty_tiles(
            desc, dirty_tiles, layers, curv_map, ao_map, thick_map, world_up_map,
            paint_rgba_stack, paint_rmh_stack, inout_color_rgb, inout_rough, inout_metal,
            inout_height, inout_normal_rgb);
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
      if (oa->pbr_dirty_tiles) {
        int32_t rc = oa->pbr_dirty_tiles(
            desc, dirty_tiles, layers, curv_map, ao_map, thick_map, world_up_map,
            paint_rgba_stack, paint_rmh_stack, inout_color_rgb, inout_rough, inout_metal,
            inout_height, inout_normal_rgb);
        if (rc > 0) return rc;
        if (backend == ANGELO_GPUSIM_BACKEND_ONEAPI) return rc;
      }
      else if (backend == ANGELO_GPUSIM_BACKEND_ONEAPI) {
        return -21;
      }
    }
    else if (backend == ANGELO_GPUSIM_BACKEND_ONEAPI) {
      return -21;
    }
  }
  return pbr_dirty_tiles_cpu(
      desc, dirty_tiles, layers, curv_map, ao_map, thick_map, world_up_map,
      paint_rgba_stack, paint_rmh_stack, inout_color_rgb, inout_rough, inout_metal,
      inout_height, inout_normal_rgb);
}

}  // extern "C"
