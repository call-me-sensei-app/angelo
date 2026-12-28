/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later
 *
 * Fused Blender-ready native adapter over vendored MIT `extern/treegen`.
 * Performs unused-vertex compaction, +Y->+Z axis swizzle, UV V-flip, linear RGBA color expansion,
 * hierarchical wind weight synthesis, and fast multi-threaded Level-0 PBR finishing in C++23.
 */

#include "angelo_treegen_api.h"

#include <treegen/pbr.h>
#include <treegen/treegen.h>

#include "bands.hpp"
#include "finish.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <cstring>
#include <limits>
#include <memory>
#include <new>
#include <stdexcept>
#include <string>
#include <string_view>
#include <unordered_map>
#include <vector>

namespace {

thread_local std::string g_last_error;

struct OwnedImage {
  uint32_t width = 0;
  uint32_t height = 0;
  std::vector<uint8_t> rgba;

  AngeloTreeImage view() const {
    return {rgba.empty() ? nullptr : rgba.data(), width, height};
  }
};

struct OwnedPart {
  uint32_t is_leaf = 0;
  uint32_t surface = ANGELO_TG_SURFACE_BARK;
  std::vector<float> positions;
  std::vector<float> normals;
  std::vector<float> colors_rgba;
  std::vector<float> uvs;
  std::vector<float> wind_mask;
  std::vector<float> wind_rgba;
  std::vector<uint32_t> indices;
  OwnedImage base_color;
  OwnedImage normal;
  OwnedImage orm;
  OwnedImage scatter;
  float specular = 0.04f;
  float ior = 1.5f;
  float bounds_min[3] = {0.0f, 0.0f, 0.0f};
  float bounds_max[3] = {0.0f, 0.0f, 0.0f};
};

}  // namespace

struct AngeloTreeResult {
  std::vector<OwnedPart> parts;
};

namespace {

template <typename Fn>
int32_t guard(Fn &&fn) noexcept {
  try {
    fn();
    g_last_error.clear();
    return ANGELO_TG_OK;
  } catch (const std::invalid_argument &err) {
    g_last_error = err.what();
    return ANGELO_TG_ERR_ARG;
  } catch (const std::out_of_range &err) {
    g_last_error = err.what();
    return ANGELO_TG_ERR_NOT_FOUND;
  } catch (const std::bad_alloc &) {
    g_last_error = "Out of memory";
    return ANGELO_TG_ERR_MEMORY;
  } catch (const std::exception &err) {
    g_last_error = err.what();
    return ANGELO_TG_ERR_INTERNAL;
  }
}

AngeloTreeGrowOptions read_options(const AngeloTreeGrowOptions *given) {
  AngeloTreeGrowOptions opt{};
  opt.struct_size = sizeof(AngeloTreeGrowOptions);
  opt.pbr_finish = 1;
  opt.surface_override = ANGELO_TG_SURFACE_AUTO;
  opt.flip_v = 0;  /* Upstream treegen rows are already bottom-up (row 0 = v = 0, OpenGL +Y normals). */
  opt.z_up = 1;
  opt.compact_unused = 1;
  opt.compute_wind = 1;
  opt.delight = 1.0f;
  opt.roughness_scale = 1.0f;
  if (given) {
    if (given->struct_size < sizeof(uint32_t)) {
      throw std::invalid_argument("AngeloTreeGrowOptions.struct_size is invalid");
    }
    std::memcpy(&opt, given, std::min<size_t>(given->struct_size, sizeof(AngeloTreeGrowOptions)));
    opt.struct_size = sizeof(AngeloTreeGrowOptions);
  }
  return opt;
}

/* Fast LUTs for sRGB <-> linear conversions (matches finish.cpp / material.cpp without per-pixel std::pow). */
const std::array<float, 256> &srgb_to_linear_lut() {
  static const std::array<float, 256> lut = [] {
    std::array<float, 256> t{};
    for (int i = 0; i < 256; ++i) {
      const double v = i / 255.0;
      t[size_t(i)] = float(v <= 0.04045 ? v / 12.92 : std::pow((v + 0.055) / 1.055, 2.4));
    }
    return t;
  }();
  return lut;
}

const std::array<uint8_t, 4096> &linear_to_srgb_lut() {
  static const std::array<uint8_t, 4096> lut = [] {
    std::array<uint8_t, 4096> t{};
    for (int i = 0; i < 4096; ++i) {
      const double v = double(i) / 4095.0;
      const double s = v <= 0.0031308 ? v * 12.92 : 1.055 * std::pow(v, 1.0 / 2.4) - 0.055;
      t[size_t(i)] = uint8_t(std::lround(std::clamp(s, 0.0, 1.0) * 255.0));
    }
    return t;
  }();
  return lut;
}

inline uint8_t fast_linear_to_srgb(float v) {
  const auto &lut = linear_to_srgb_lut();
  const int idx = int(std::clamp(v, 0.0f, 1.0f) * 4095.0f + 0.5f);
  return lut[size_t(idx)];
}

inline uint8_t fast_unit_to_byte(float v) {
  return uint8_t(std::clamp(v, 0.0f, 1.0f) * 255.0f + 0.5f);
}

inline float luma_rec709(float r, float g, float b) {
  return 0.2126f * r + 0.7152f * g + 0.0722f * b;
}

struct SurfaceRange {
  float darkest;
  float brightest;
  float smoothest;
  float roughest;
};

SurfaceRange surface_range(uint32_t surface) {
  switch (surface) {
    case ANGELO_TG_SURFACE_LEAF: return {0.02f, 0.25f, 0.28f, 0.80f};
    case ANGELO_TG_SURFACE_STONE: return {0.03f, 0.60f, 0.45f, 0.95f};
    case ANGELO_TG_SURFACE_SOIL: return {0.03f, 0.70f, 0.70f, 1.00f};
    case ANGELO_TG_SURFACE_WATER: return {0.00f, 1.00f, 0.02f, 0.20f};
    default: return {0.03f, 0.50f, 0.60f, 0.98f};
  }
}

float soil_porosity(std::string_view soil) {
  if (soil == "sand") return 0.60f;
  if (soil == "loam") return 0.50f;
  if (soil == "clay") return 0.45f;
  if (soil == "gravel") return 0.30f;
  if (soil == "litter") return 0.55f;
  if (soil == "mud") return 0.15f;
  return 0.45f;
}

uint32_t resolve_surface(uint32_t override_surface, bool is_leaf, std::string_view species_kind) {
  if (override_surface != ANGELO_TG_SURFACE_AUTO && override_surface <= ANGELO_TG_SURFACE_WATER) {
    return override_surface;
  }
  if (is_leaf) return ANGELO_TG_SURFACE_LEAF;
  if (species_kind == "rock") return ANGELO_TG_SURFACE_STONE;
  return ANGELO_TG_SURFACE_BARK;
}

/* Fast Level-0 multi-threaded PBR finisher + vertical V-flip + glTF ORM packing. */
void finish_textures_level0(
    const tg_part &src,
    uint32_t surface,
    const AngeloTreeGrowOptions &opt,
    std::string_view soil_name,
    OwnedPart &dst) {
  const uint32_t w = src.colour.width;
  const uint32_t h = src.colour.height;
  if (w == 0 || h == 0 || !src.colour.texels || !src.normal.texels || !src.orm.texels) {
    return;
  }
  if (src.normal.width != w || src.normal.height != h || src.orm.width != w || src.orm.height != h) {
    throw std::invalid_argument("TreeGen part textures differ in dimensions");
  }

  const size_t total_bytes = size_t(w) * size_t(h) * 4u;
  dst.base_color.width = w;
  dst.base_color.height = h;
  dst.base_color.rgba.resize(total_bytes);
  dst.normal.width = w;
  dst.normal.height = h;
  dst.normal.rgba.resize(total_bytes);
  dst.orm.width = w;
  dst.orm.height = h;
  dst.orm.rgba.resize(total_bytes);

  const bool want_scatter = (opt.pbr_finish != 0) &&
                            (surface == ANGELO_TG_SURFACE_LEAF || surface == ANGELO_TG_SURFACE_SOIL);
  if (want_scatter) {
    dst.scatter.width = w;
    dst.scatter.height = h;
    dst.scatter.rgba.resize(total_bytes);
  }

  dst.specular = (surface == ANGELO_TG_SURFACE_WATER) ? 0.02f : 0.04f;
  dst.ior = (surface == ANGELO_TG_SURFACE_WATER) ? 1.333f : 1.5f;

  if (!opt.pbr_finish) {
    /* Fast raw copy with optional vertical flip (if flipped, negate normal green channel to keep +Y tangent space). */
    const size_t row_bytes = size_t(w) * 4u;
    treegen::inBands(0, int(h), [&](int y0, int y1) {
      for (int y = y0; y < y1; ++y) {
        const size_t src_row = size_t(opt.flip_v ? (int(h) - 1 - y) : y) * row_bytes;
        const size_t dst_row = size_t(y) * row_bytes;
        std::memcpy(dst.base_color.rgba.data() + dst_row, src.colour.texels + src_row, row_bytes);
        std::memcpy(dst.orm.rgba.data() + dst_row, src.orm.texels + src_row, row_bytes);
        if (!opt.flip_v) {
          std::memcpy(dst.normal.rgba.data() + dst_row, src.normal.texels + src_row, row_bytes);
        } else {
          const uint8_t *sn = src.normal.texels + src_row;
          uint8_t *dn = dst.normal.rgba.data() + dst_row;
          for (uint32_t x = 0; x < w; ++x) {
            const size_t o = size_t(x) * 4u;
            dn[o + 0] = sn[o + 0];
            const float ny = -(float(sn[o + 1]) * (1.0f / 127.5f) - 1.0f);
            dn[o + 1] = fast_unit_to_byte(ny * 0.5f + 0.5f);
            dn[o + 2] = sn[o + 2];
            dn[o + 3] = sn[o + 3];
          }
        }
      }
    });
    return;
  }

  const auto &s2l = srgb_to_linear_lut();
  const SurfaceRange range = surface_range(surface);
  const float rough_scale = opt.roughness_scale > 0.0f ? opt.roughness_scale : 1.0f;
  const float delight = opt.delight < 0.0f ? 0.0f : (opt.delight > 0.0f ? std::min(opt.delight, 1.0f) : 1.0f);
  const float porosity = soil_porosity(soil_name);

  /* Pass 1: Parallel reduction for log-occlusion delighting slope + max height (thinness denominator). */
  const int bands = std::clamp(int(h) / 64, 1, treegen::threadsPerPlant());
  struct Stats {
    double sx = 0.0, sy = 0.0, sxx = 0.0, sxy = 0.0, count = 0.0;
    float tallest = 1e-3f;
  };
  std::vector<Stats> partial(static_cast<size_t>(bands));

  auto run_stats = [&](int band) {
    const int y0 = int(int64_t(h) * band / bands);
    const int y1 = int(int64_t(h) * (band + 1) / bands);
    Stats st{};
    for (int y = y0; y < y1; ++y) {
      const size_t row = size_t(y) * size_t(w);
      for (uint32_t x = 0; x < w; ++x) {
        const size_t idx = (row + x) * 4u;
        const uint8_t *pc = src.colour.texels + idx;
        const uint8_t *po = src.orm.texels + idx;
        const float ht = float(po[3]) * (1.0f / 255.0f);
        if (ht > st.tallest) st.tallest = ht;
        if (pc[3] < 128) continue;
        const float lr = s2l[pc[0]];
        const float lg = s2l[pc[1]];
        const float lb = s2l[pc[2]];
        const double lx = std::log(std::max(double(po[0]) * (1.0 / 255.0), 0.05));
        const double ly = std::log(std::max(double(luma_rec709(lr, lg, lb)), 1e-4));
        st.sx += lx;
        st.sy += ly;
        st.sxx += lx * lx;
        st.sxy += lx * ly;
        st.count += 1.0;
      }
    }
    partial[size_t(band)] = st;
  };
  if (bands <= 1) {
    run_stats(0);
  } else {
    treegen::detail::BandPool::instance().run(bands, run_stats);
  }

  Stats tot{};
  for (const auto &st : partial) {
    tot.sx += st.sx;
    tot.sy += st.sy;
    tot.sxx += st.sxx;
    tot.sxy += st.sxy;
    tot.count += st.count;
    if (st.tallest > tot.tallest) tot.tallest = st.tallest;
  }
  const double variance = tot.count > 1.0 ? (tot.sxx / tot.count - (tot.sx / tot.count) * (tot.sx / tot.count)) : 0.0;
  const double follows = variance > 1e-5
                             ? std::clamp((tot.sxy / tot.count - (tot.sx / tot.count) * (tot.sy / tot.count)) / variance,
                                          0.0,
                                          1.0)
                             : 0.0;
  const float shade = float(follows) * delight;
  const float inv_tallest = 1.0f / std::max(tot.tallest, 1e-3f);

  /* Precompute 256-entry occlusion^-shade LUT so Pass 2 does ZERO pow() calls per pixel! */
  std::array<float, 256> inv_occ_pow{};
  for (int i = 0; i < 256; ++i) {
    const float occ = std::max(float(i) * (1.0f / 255.0f), 0.05f);
    inv_occ_pow[size_t(i)] = shade > 0.0f ? std::pow(occ, -shade) : 1.0f;
  }

  /* Pass 2: Fused multi-threaded delight + clamp + normal unitize + glTF ORM + scatter + vertical flip. */
  treegen::inBands(0, int(h), [&](int y0, int y1) {
    for (int dst_y = y0; dst_y < y1; ++dst_y) {
      const int src_y = opt.flip_v ? (int(h) - 1 - dst_y) : dst_y;
      const size_t src_row = size_t(src_y) * size_t(w);
      const size_t dst_row = size_t(dst_y) * size_t(w);
      for (uint32_t x = 0; x < w; ++x) {
        const size_t si = (src_row + x) * 4u;
        const size_t di = (dst_row + x) * 4u;

        const uint8_t *pc = src.colour.texels + si;
        const uint8_t *pn = src.normal.texels + si;
        const uint8_t *po = src.orm.texels + si;

        const float gain = inv_occ_pow[po[0]];
        float cr = s2l[pc[0]] * gain;
        float cg = s2l[pc[1]] * gain;
        float cb = s2l[pc[2]] * gain;
        const float lum = luma_rec709(cr, cg, cb);
        const float target = std::clamp(lum, range.darkest, range.brightest);
        if (lum > 1e-6f) {
          const float scale = target / lum;
          cr = std::min(1.0f, cr * scale);
          cg = std::min(1.0f, cg * scale);
          cb = std::min(1.0f, cb * scale);
        } else {
          cr = cg = cb = range.darkest;
        }

        uint8_t *out_c = dst.base_color.rgba.data() + di;
        out_c[0] = fast_linear_to_srgb(cr);
        out_c[1] = fast_linear_to_srgb(cg);
        out_c[2] = fast_linear_to_srgb(cb);
        out_c[3] = pc[3];

        float nx = float(pn[0]) * (1.0f / 127.5f) - 1.0f;
        float ny = float(pn[1]) * (1.0f / 127.5f) - 1.0f;
        float nz = float(pn[2]) * (1.0f / 127.5f) - 1.0f;
        const float nlen = std::sqrt(nx * nx + ny * ny + nz * nz);
        if (nlen < 1e-4f || nz <= 0.0f) {
          nx = 0.0f;
          ny = 0.0f;
          nz = 1.0f;
        } else {
          const float inv_n = 1.0f / nlen;
          nx *= inv_n;
          ny *= inv_n;
          nz *= inv_n;
        }
        if (opt.flip_v) {
          /* Flipping V reverses the tangent-space bitangent B = dP/dV; negate ny to preserve shading. */
          ny = -ny;
        }
        uint8_t *out_n = dst.normal.rgba.data() + di;
        out_n[0] = fast_unit_to_byte(nx * 0.5f + 0.5f);
        out_n[1] = fast_unit_to_byte(ny * 0.5f + 0.5f);
        out_n[2] = fast_unit_to_byte(nz * 0.5f + 0.5f);
        out_n[3] = 255;

        /* glTF ORM order: R=AO, G=Roughness, B=Metal, A=Height */
        const float rough = std::clamp(float(po[1]) * (1.0f / 255.0f) * rough_scale, range.smoothest, range.roughest);
        uint8_t *out_orm = dst.orm.rgba.data() + di;
        out_orm[0] = po[0];
        out_orm[1] = fast_unit_to_byte(rough);
        out_orm[2] = po[2];
        out_orm[3] = po[3];

        if (want_scatter) {
          uint8_t *out_s = dst.scatter.rgba.data() + di;
          const float h_val = float(po[3]) * (1.0f / 255.0f);
          const float lc = luma_rec709(cr, cg, cb);
          if (surface == ANGELO_TG_SURFACE_LEAF) {
            const float sr = std::clamp((lc + (cr - lc) * 1.4f) * 1.25f, 0.0f, 1.0f);
            const float sg = std::clamp((lc + (cg - lc) * 1.4f) * 1.25f, 0.0f, 1.0f);
            const float sb = std::clamp((lc + (cb - lc) * 1.4f) * 1.25f, 0.0f, 1.0f);
            const float sa = 0.55f * (1.0f - 0.7f * h_val * inv_tallest);
            out_s[0] = fast_linear_to_srgb(sr);
            out_s[1] = fast_linear_to_srgb(sg);
            out_s[2] = fast_linear_to_srgb(sb);
            out_s[3] = fast_unit_to_byte(sa);
          } else {
            const float hold = std::clamp(porosity * (1.25f - 0.5f * h_val), 0.0f, 1.0f);
            const float atten = 1.0f - 0.75f * hold;
            const float sr = std::max(0.0f, (lc + (cr - lc) * 1.2f) * atten);
            const float sg = std::max(0.0f, (lc + (cg - lc) * 1.2f) * atten);
            const float sb = std::max(0.0f, (lc + (cb - lc) * 1.2f) * atten);
            out_s[0] = fast_linear_to_srgb(sr);
            out_s[1] = fast_linear_to_srgb(sg);
            out_s[2] = fast_linear_to_srgb(sb);
            out_s[3] = fast_unit_to_byte(hold);
          }
        }
      }
    }
  });
}

void adapt_mesh_part(
    const tg_part &src,
    const AngeloTreeGrowOptions &opt,
    OwnedPart &dst,
    float overall_z_max,
    float overall_rad_max) {
  const uint32_t raw_v = src.vertex_count;
  const uint32_t raw_i = src.index_count;
  if (raw_v == 0 || raw_i == 0 || !src.positions || !src.indices) {
    return;
  }

  std::vector<uint32_t> old_to_new;
  std::vector<uint32_t> new_to_old;
  uint32_t out_v = raw_v;

  if (opt.compact_unused) {
    old_to_new.assign(raw_v, UINT32_MAX);
    new_to_old.reserve(raw_v);
    dst.indices.resize(raw_i);
    for (uint32_t k = 0; k < raw_i; ++k) {
      const uint32_t oi = src.indices[k];
      if (oi >= raw_v) {
        throw std::invalid_argument("TreeGen index out of range");
      }
      uint32_t ni = old_to_new[oi];
      if (ni == UINT32_MAX) {
        ni = uint32_t(new_to_old.size());
        old_to_new[oi] = ni;
        new_to_old.push_back(oi);
      }
      dst.indices[k] = ni;
    }
    out_v = uint32_t(new_to_old.size());
  } else {
    dst.indices.assign(src.indices, src.indices + raw_i);
  }

  dst.positions.resize(size_t(out_v) * 3u);
  dst.normals.resize(size_t(out_v) * 3u);
  dst.colors_rgba.resize(size_t(out_v) * 4u);
  dst.uvs.resize(size_t(out_v) * 2u);
  if (opt.compute_wind) {
    dst.wind_mask.resize(out_v);
    dst.wind_rgba.resize(size_t(out_v) * 4u);
  }

  float bmin[3] = {
      std::numeric_limits<float>::infinity(),
      std::numeric_limits<float>::infinity(),
      std::numeric_limits<float>::infinity(),
  };
  float bmax[3] = {
      -std::numeric_limits<float>::infinity(),
      -std::numeric_limits<float>::infinity(),
      -std::numeric_limits<float>::infinity(),
  };

  const float inv_h = 1.0f / std::max(overall_z_max, 0.1f);
  const float inv_r = 1.0f / std::max(overall_rad_max, 0.1f);
  const bool leaf = src.is_leaf != 0;

  for (uint32_t nv = 0; nv < out_v; ++nv) {
    const uint32_t ov = opt.compact_unused ? new_to_old[nv] : nv;
    const float *sp = src.positions + size_t(ov) * 3u;
    const float *sn = src.normals ? (src.normals + size_t(ov) * 3u) : nullptr;
    const float *sc = src.colours ? (src.colours + size_t(ov) * 3u) : nullptr;
    const float *su = src.uvs ? (src.uvs + size_t(ov) * 2u) : nullptr;

    float px = sp[0], py = sp[1], pz = sp[2];
    float nx = sn ? sn[0] : 0.0f;
    float ny = sn ? sn[1] : 1.0f;
    float nz = sn ? sn[2] : 0.0f;
    if (opt.z_up) {
      /* Right-handed +Y up -> +Z up: (x, y, z) -> (x, -z, y), det = +1. */
      const float tx = px, ty = -pz, tz = py;
      px = tx;
      py = ty;
      pz = tz;
      const float tnx = nx, tny = -nz, tnz = ny;
      nx = tnx;
      ny = tny;
      nz = tnz;
    }

    dst.positions[size_t(nv) * 3u + 0] = px;
    dst.positions[size_t(nv) * 3u + 1] = py;
    dst.positions[size_t(nv) * 3u + 2] = pz;

    const float nlen = std::sqrt(nx * nx + ny * ny + nz * nz);
    if (nlen > 1e-6f) {
      const float inv_n = 1.0f / nlen;
      nx *= inv_n;
      ny *= inv_n;
      nz *= inv_n;
    } else {
      nx = 0.0f;
      ny = 0.0f;
      nz = 1.0f;
    }
    dst.normals[size_t(nv) * 3u + 0] = nx;
    dst.normals[size_t(nv) * 3u + 1] = ny;
    dst.normals[size_t(nv) * 3u + 2] = nz;

    dst.colors_rgba[size_t(nv) * 4u + 0] = sc ? sc[0] : 1.0f;
    dst.colors_rgba[size_t(nv) * 4u + 1] = sc ? sc[1] : 1.0f;
    dst.colors_rgba[size_t(nv) * 4u + 2] = sc ? sc[2] : 1.0f;
    dst.colors_rgba[size_t(nv) * 4u + 3] = 1.0f;

    const float u = su ? su[0] : 0.0f;
    const float v = su ? su[1] : 0.0f;
    dst.uvs[size_t(nv) * 2u + 0] = u;
    dst.uvs[size_t(nv) * 2u + 1] = opt.flip_v ? (1.0f - v) : v;

    if (px < bmin[0]) bmin[0] = px;
    if (py < bmin[1]) bmin[1] = py;
    if (pz < bmin[2]) bmin[2] = pz;
    if (px > bmax[0]) bmax[0] = px;
    if (py > bmax[1]) bmax[1] = py;
    if (pz > bmax[2]) bmax[2] = pz;

    if (opt.compute_wind) {
      const float h_pos = opt.z_up ? pz : py;
      const float r_xy = opt.z_up ? std::sqrt(px * px + py * py) : std::sqrt(px * px + pz * pz);
      const float z_norm = std::clamp(h_pos * inv_h, 0.0f, 1.0f);
      const float r_norm = std::clamp(r_xy * inv_r, 0.0f, 1.0f);
      const float trunk_w = z_norm * std::sqrt(z_norm);              /* z^1.5 */
      const float branch_w = std::clamp(r_norm * (0.25f + 0.75f * z_norm), 0.0f, 1.0f);
      const float leaf_w = leaf ? std::clamp(0.35f + 0.65f * z_norm, 0.0f, 1.0f) : 0.0f;
      const float phase_raw = std::sin(px * 1.37f + py * 2.11f + pz * 0.73f) * 43758.5453f;
      const float phase = phase_raw - std::floor(phase_raw);
      const float scalar_mask = leaf
                                    ? std::clamp(0.30f + 0.50f * trunk_w + 0.20f * r_norm, 0.0f, 1.0f)
                                    : std::clamp(0.65f * trunk_w + 0.35f * branch_w, 0.0f, 1.0f);
      dst.wind_mask[nv] = scalar_mask;
      dst.wind_rgba[size_t(nv) * 4u + 0] = trunk_w;
      dst.wind_rgba[size_t(nv) * 4u + 1] = branch_w;
      dst.wind_rgba[size_t(nv) * 4u + 2] = leaf_w;
      dst.wind_rgba[size_t(nv) * 4u + 3] = phase;
    }
  }

  for (int axis = 0; axis < 3; ++axis) {
    dst.bounds_min[axis] = std::isfinite(bmin[axis]) ? bmin[axis] : 0.0f;
    dst.bounds_max[axis] = std::isfinite(bmax[axis]) ? bmax[axis] : 0.0f;
  }
}

void measure_plant_extent(const tg_plant *plant, float &out_h, float &out_r) {
  out_h = 0.1f;
  out_r = 0.1f;
  const uint32_t n_parts = tg_plant_part_count(plant);
  for (uint32_t pi = 0; pi < n_parts; ++pi) {
    tg_part pt{};
    pt.size = sizeof(pt);
    if (tg_plant_part(plant, pi, &pt) != TG_OK || !pt.positions) continue;
    for (uint32_t v = 0; v < pt.vertex_count; ++v) {
      const float *p = pt.positions + size_t(v) * 3u;
      /* Upstream treegen coordinates always have +Y as height and (X, Z) as horizontal ground plane. */
      if (p[1] > out_h) out_h = p[1];
      const float r = std::sqrt(p[0] * p[0] + p[2] * p[2]);
      if (r > out_r) out_r = r;
    }
  }
}

AngeloTreeGroundDesc read_ground_desc(const AngeloTreeGroundDesc *desc) {
  if (!desc || desc->struct_size < sizeof(uint32_t)) {
    throw std::invalid_argument("Invalid AngeloTreeGroundDesc");
  }
  AngeloTreeGroundDesc d{};
  std::memcpy(&d, desc, std::min<size_t>(desc->struct_size, sizeof(AngeloTreeGroundDesc)));
  d.struct_size = sizeof(AngeloTreeGroundDesc);
  return d;
}

tg_ground make_tg_ground(const AngeloTreeGroundDesc &d) {
  const char *preset = (d.preset && d.preset[0]) ? d.preset : "meadow";
  tg_ground g{};
  g.size = sizeof(g);
  if (tg_ground_preset(preset, &g) != TG_OK) {
    throw std::out_of_range(tg_last_error());
  }
  if (d.quality <= TG_TURF_FINE) g.quality = d.quality;
  if (d.seed >= 0.0) g.seed = d.seed;
  if (d.metres > 0.0) g.metres = d.metres;
  if (d.density > 0.0) g.density = d.density;
  if (d.height > 0.0) g.height = d.height;
  if (d.width > 0.0) g.width = d.width;
  if (d.bend >= 0.0) g.bend = d.bend;
  if (d.patchiness >= 0.0) g.patchiness = d.patchiness;
  if (d.dryness >= 0.0) g.dryness = d.dryness;
  if (d.variation >= 0.0) g.variation = d.variation;
  if (d.soil && d.soil[0]) {
    const size_t n = std::min<size_t>(std::strlen(d.soil), sizeof(g.soil) - 1);
    std::memcpy(g.soil, d.soil, n);
    g.soil[n] = '\0';
  }
  if (d.green && d.green[0]) {
    const size_t n = std::min<size_t>(std::strlen(d.green), sizeof(g.green) - 1);
    std::memcpy(g.green, d.green, n);
    g.green[n] = '\0';
  }
  if (d.tips && d.tips[0]) {
    const size_t n = std::min<size_t>(std::strlen(d.tips), sizeof(g.tips) - 1);
    std::memcpy(g.tips, d.tips, n);
    g.tips[n] = '\0';
  }
  return g;
}

std::string_view find_species_kind(const char *species) {
  if (!species) return "tree";
  static const std::unordered_map<std::string_view, std::string_view> kind_map = [] {
    std::unordered_map<std::string_view, std::string_view> m;
    const uint32_t n = tg_species_count();
    m.reserve(n);
    for (uint32_t i = 0; i < n; ++i) {
      const char *nm = tg_species_name(i);
      const char *kd = tg_species_kind(i);
      if (nm) m.emplace(nm, kd ? std::string_view(kd) : std::string_view("tree"));
    }
    return m;
  }();
  const auto it = kind_map.find(species);
  return it != kind_map.end() ? it->second : std::string_view("tree");
}

}  // namespace

uint32_t angelo_tg_abi_version(void) { return ANGELO_TREEGEN_ABI_VERSION; }
uint32_t angelo_tg_upstream_version(void) { return tg_version(); }
const char *angelo_tg_last_error(void) { return g_last_error.c_str(); }
void angelo_tg_set_threads(uint32_t count) {
  tg_set_threads_per_plant(count);
  tg_pbr_set_threads_per_material(count);
}

uint32_t angelo_tg_species_count(void) { return tg_species_count(); }
const char *angelo_tg_species_name(uint32_t index) { return tg_species_name(index); }
const char *angelo_tg_species_kind(uint32_t index) { return tg_species_kind(index); }

int32_t angelo_tg_grow_plant(
    const char *species,
    const AngeloTreeNumSetting *num_settings,
    uint32_t num_count,
    const AngeloTreeTextSetting *text_settings,
    uint32_t text_count,
    const AngeloTreeGrowOptions *options,
    AngeloTreeResult **out_result) {
  return guard([&] {
    if (!species || !species[0] || !out_result) {
      throw std::invalid_argument("species and out_result are required");
    }
    *out_result = nullptr;
    const AngeloTreeGrowOptions opt = read_options(options);

    tg_recipe *recipe = nullptr;
    const tg_result rc = tg_recipe_create(species, &recipe);
    if (rc != TG_OK) {
      if (rc == TG_ERROR_NOT_FOUND) throw std::out_of_range(tg_last_error());
      throw std::invalid_argument(tg_last_error());
    }
    const std::unique_ptr<tg_recipe, decltype(&tg_recipe_destroy)> keep_recipe(recipe, tg_recipe_destroy);

    for (uint32_t i = 0; i < num_count; ++i) {
      if (!num_settings || !num_settings[i].name) continue;
      if (tg_recipe_set_number(recipe, num_settings[i].name, num_settings[i].value) != TG_OK) {
        throw std::invalid_argument(tg_last_error());
      }
    }
    for (uint32_t i = 0; i < text_count; ++i) {
      if (!text_settings || !text_settings[i].name || !text_settings[i].value) continue;
      if (tg_recipe_set_text(recipe, text_settings[i].name, text_settings[i].value) != TG_OK) {
        throw std::invalid_argument(tg_last_error());
      }
    }

    tg_plant *plant = nullptr;
    if (tg_grow(recipe, &plant) != TG_OK) {
      throw std::runtime_error(tg_last_error());
    }
    const std::unique_ptr<tg_plant, decltype(&tg_plant_destroy)> keep_plant(plant, tg_plant_destroy);

    const std::string_view sp_kind = find_species_kind(species);
    float overall_h = 0.1f, overall_r = 0.1f;
    measure_plant_extent(plant, overall_h, overall_r);

    auto res = std::make_unique<AngeloTreeResult>();
    const uint32_t n_parts = tg_plant_part_count(plant);
    res->parts.reserve(n_parts);
    for (uint32_t pi = 0; pi < n_parts; ++pi) {
      tg_part pt{};
    pt.size = sizeof(pt);
      if (tg_plant_part(plant, pi, &pt) != TG_OK) {
        throw std::runtime_error(tg_last_error());
      }
      OwnedPart out_p{};
      out_p.is_leaf = pt.is_leaf;
      out_p.surface = resolve_surface(opt.surface_override, pt.is_leaf != 0, sp_kind);
      adapt_mesh_part(pt, opt, out_p, overall_h, overall_r);
      finish_textures_level0(pt, out_p.surface, opt, {}, out_p);
      res->parts.push_back(std::move(out_p));
    }
    *out_result = res.release();
  });
}

int32_t angelo_tg_grow_turf(
    const AngeloTreeGroundDesc *desc,
    const AngeloTreeGrowOptions *options,
    AngeloTreeResult **out_result) {
  return guard([&] {
    if (!desc || !out_result) throw std::invalid_argument("desc and out_result are required");
    *out_result = nullptr;
    const AngeloTreeGrowOptions opt = read_options(options);
    const AngeloTreeGroundDesc d = read_ground_desc(desc);
    const tg_ground g = make_tg_ground(d);

    tg_plant *plant = nullptr;
    if (tg_grow_turf(&g, d.is_round ? 1u : 0u, &plant) != TG_OK) {
      throw std::runtime_error(tg_last_error());
    }
    const std::unique_ptr<tg_plant, decltype(&tg_plant_destroy)> keep_plant(plant, tg_plant_destroy);

    float overall_h = 0.1f, overall_r = 0.1f;
    measure_plant_extent(plant, overall_h, overall_r);

    auto res = std::make_unique<AngeloTreeResult>();
    const uint32_t n_parts = tg_plant_part_count(plant);
    res->parts.reserve(n_parts);
    for (uint32_t pi = 0; pi < n_parts; ++pi) {
      tg_part pt{};
    pt.size = sizeof(pt);
      if (tg_plant_part(plant, pi, &pt) != TG_OK) throw std::runtime_error(tg_last_error());
      OwnedPart out_p{};
      out_p.is_leaf = 1;
      out_p.surface = ANGELO_TG_SURFACE_LEAF;
      adapt_mesh_part(pt, opt, out_p, overall_h, overall_r);
      res->parts.push_back(std::move(out_p));
    }
    *out_result = res.release();
  });
}

int32_t angelo_tg_paint_soil(
    const AngeloTreeGroundDesc *desc,
    const AngeloTreeGrowOptions *options,
    AngeloTreeResult **out_result) {
  return guard([&] {
    if (!desc || !out_result) throw std::invalid_argument("desc and out_result are required");
    *out_result = nullptr;
    const AngeloTreeGrowOptions opt = read_options(options);
    const AngeloTreeGroundDesc d = read_ground_desc(desc);
    const tg_ground g = make_tg_ground(d);
    const uint32_t texels = d.texels ? d.texels : 512u;

    tg_plant *soil = nullptr;
    if (tg_paint_soil(&g, texels, &soil) != TG_OK) {
      throw std::invalid_argument(tg_last_error());
    }
    const std::unique_ptr<tg_plant, decltype(&tg_plant_destroy)> keep_soil(soil, tg_plant_destroy);

    tg_part pt{};
    pt.size = sizeof(pt);
    if (tg_plant_part(soil, 0, &pt) != TG_OK) throw std::runtime_error(tg_last_error());

    auto res = std::make_unique<AngeloTreeResult>();
    OwnedPart out_p{};
    out_p.is_leaf = 0;
    out_p.surface = ANGELO_TG_SURFACE_SOIL;
    finish_textures_level0(pt, ANGELO_TG_SURFACE_SOIL, opt, g.soil, out_p);
    res->parts.push_back(std::move(out_p));
    *out_result = res.release();
  });
}

int32_t angelo_tg_make_water(
    const AngeloTreeWaterDesc *desc,
    AngeloTreeResult **out_result) {
  return guard([&] {
    if (!desc || !out_result) throw std::invalid_argument("desc and out_result are required");
    if (desc->struct_size < sizeof(uint32_t)) throw std::invalid_argument("Invalid AngeloTreeWaterDesc");
    *out_result = nullptr;

    AngeloTreeWaterDesc d{};
    std::memcpy(&d, desc, std::min<size_t>(desc->struct_size, sizeof(AngeloTreeWaterDesc)));

    tg_pbr_water_desc wdesc{};
    wdesc.size = sizeof(wdesc);
    tg_pbr_water_preset(&wdesc);
    if (d.texels) wdesc.texels = d.texels;
    if (d.metres > 0.0) wdesc.metres = d.metres;
    if (d.wind > 0.0) wdesc.wind = d.wind;
    wdesc.direction = d.direction;
    if (d.choppiness >= 0.0) wdesc.choppiness = d.choppiness;
    wdesc.seed = d.seed;
    wdesc.encoding = TG_PBR_RGBA8;

    /* Call upstream makeWater directly and encode ONLY Level-0 vertically flipped (skips 11 mip passes!). */
    const treegen::pbr::Material mat = treegen::pbr::makeWater(wdesc);
    const int n = mat.colour.size;
    if (n <= 0) throw std::runtime_error("makeWater produced empty material");

    auto res = std::make_unique<AngeloTreeResult>();
    OwnedPart out_p{};
    out_p.is_leaf = 0;
    out_p.surface = ANGELO_TG_SURFACE_WATER;
    out_p.specular = mat.specular;
    out_p.ior = mat.ior;
    const size_t total = size_t(n) * size_t(n) * 4u;
    out_p.base_color.width = out_p.base_color.height = uint32_t(n);
    out_p.base_color.rgba.resize(total);
    out_p.normal.width = out_p.normal.height = uint32_t(n);
    out_p.normal.rgba.resize(total);
    out_p.orm.width = out_p.orm.height = uint32_t(n);
    out_p.orm.rgba.resize(total);
    out_p.scatter.width = out_p.scatter.height = uint32_t(n);
    out_p.scatter.rgba.resize(total);

    const bool flip = d.flip_v != 0;
    treegen::inBands(0, n, [&](int y0, int y1) {
      for (int dst_y = y0; dst_y < y1; ++dst_y) {
        const int src_y = flip ? (n - 1 - dst_y) : dst_y;
        const size_t srow = size_t(src_y) * size_t(n);
        const size_t drow = size_t(dst_y) * size_t(n);
        for (int x = 0; x < n; ++x) {
          const size_t si = (srow + size_t(x)) * 4u;
          const size_t di = (drow + size_t(x)) * 4u;

          const float *cv = mat.colour.values.data() + si;
          uint8_t *oc = out_p.base_color.rgba.data() + di;
          oc[0] = fast_linear_to_srgb(cv[0]);
          oc[1] = fast_linear_to_srgb(cv[1]);
          oc[2] = fast_linear_to_srgb(cv[2]);
          oc[3] = fast_unit_to_byte(cv[3]);

          const float *nv = mat.normal.values.data() + si;
          const float nlen = std::sqrt(nv[0] * nv[0] + nv[1] * nv[1] + nv[2] * nv[2]);
          const float inv_n = nlen > 1e-6f ? 1.0f / nlen : 0.0f;
          const float nz = nlen > 1e-6f ? nv[2] * inv_n : 1.0f;
          const float ny_out = flip ? (-nv[1] * inv_n) : (nv[1] * inv_n);
          uint8_t *on = out_p.normal.rgba.data() + di;
          on[0] = fast_unit_to_byte(nv[0] * inv_n * 0.5f + 0.5f);
          on[1] = fast_unit_to_byte(ny_out * 0.5f + 0.5f);
          on[2] = fast_unit_to_byte(nz * 0.5f + 0.5f);
          on[3] = 255;

          /* mat.mask stores [rough^4, AO, metal, height]; convert to glTF ORM [AO, rough, metal, height]. */
          const float *mv = mat.mask.values.data() + si;
          const float rough = std::sqrt(std::sqrt(std::clamp(mv[0], 0.0f, 1.0f)));
          uint8_t *oo = out_p.orm.rgba.data() + di;
          oo[0] = fast_unit_to_byte(mv[1]);
          oo[1] = fast_unit_to_byte(rough);
          oo[2] = fast_unit_to_byte(mv[2]);
          oo[3] = fast_unit_to_byte(mv[3]);

          const float *sv = mat.scatter.values.data() + si;
          uint8_t *os = out_p.scatter.rgba.data() + di;
          os[0] = fast_linear_to_srgb(sv[0]);
          os[1] = fast_linear_to_srgb(sv[1]);
          os[2] = fast_linear_to_srgb(sv[2]);
          os[3] = fast_unit_to_byte(sv[3]);
        }
      }
    });

    res->parts.push_back(std::move(out_p));
    *out_result = res.release();
  });
}

uint32_t angelo_tg_result_part_count(const AngeloTreeResult *result) {
  return result ? uint32_t(result->parts.size()) : 0u;
}

int32_t angelo_tg_result_part(
    const AngeloTreeResult *result,
    uint32_t index,
    AngeloTreePart *out_part) {
  return guard([&] {
    if (!result || !out_part || out_part->struct_size < sizeof(uint32_t)) {
      throw std::invalid_argument("Invalid result or out_part");
    }
    if (index >= result->parts.size()) {
      throw std::out_of_range("Part index out of range");
    }
    const OwnedPart &p = result->parts[index];
    AngeloTreePart tmp{};
    tmp.struct_size = sizeof(AngeloTreePart);
    tmp.is_leaf = p.is_leaf;
    tmp.surface = p.surface;
    tmp.vertex_count = uint32_t(p.positions.size() / 3u);
    tmp.index_count = uint32_t(p.indices.size());
    tmp.positions = p.positions.empty() ? nullptr : p.positions.data();
    tmp.normals = p.normals.empty() ? nullptr : p.normals.data();
    tmp.colors_rgba = p.colors_rgba.empty() ? nullptr : p.colors_rgba.data();
    tmp.uvs = p.uvs.empty() ? nullptr : p.uvs.data();
    tmp.wind_mask = p.wind_mask.empty() ? nullptr : p.wind_mask.data();
    tmp.wind_rgba = p.wind_rgba.empty() ? nullptr : p.wind_rgba.data();
    tmp.indices = p.indices.empty() ? nullptr : p.indices.data();
    tmp.base_color = p.base_color.view();
    tmp.normal = p.normal.view();
    tmp.orm = p.orm.view();
    tmp.scatter = p.scatter.view();
    tmp.specular = p.specular;
    tmp.ior = p.ior;
    for (int k = 0; k < 3; ++k) {
      tmp.bounds_min[k] = p.bounds_min[k];
      tmp.bounds_max[k] = p.bounds_max[k];
    }
    const uint32_t sz = out_part->struct_size;
    std::memcpy(out_part, &tmp, std::min<size_t>(sz, sizeof(AngeloTreePart)));
    out_part->struct_size = sz;
  });
}

void angelo_tg_result_destroy(AngeloTreeResult *result) {
  delete result;
}
