/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "angelo_gpu_sim_api.h"
#include "gpu_sim_internal.h"
#include "gpu_sim_parallel.hh"

#include <algorithm>
#include <atomic>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <functional>
#include <limits>
#include <queue>
#include <thread>
#include <vector>

#ifdef __APPLE__
extern "C" int32_t angelo_gpu_sim_metal_available(char *name_out, int32_t name_cap, int32_t *max_tpg_out);
#endif
#ifdef ANGELO_GPUSIM_HAS_CUDA
extern "C" int32_t angelo_gpu_sim_cuda_available(char *name_out, int32_t name_cap, int32_t *max_tpg_out);
#endif

namespace {

constexpr float kPi = 3.14159265358979323846f;
constexpr float kInf = 1e20f;

inline float clampf(float v, float lo, float hi)
{
  if (!std::isfinite(v)) {
    return lo;
  }
  return v < lo ? lo : (v > hi ? hi : v);
}

inline float dot3(const float a[3], const float b[3])
{
  return a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
}

inline void cross3(const float a[3], const float b[3], float out[3])
{
  out[0] = a[1] * b[2] - a[2] * b[1];
  out[1] = a[2] * b[0] - a[0] * b[2];
  out[2] = a[0] * b[1] - a[1] * b[0];
}

inline float norm3(const float a[3])
{
  return std::sqrt(a[0] * a[0] + a[1] * a[1] + a[2] * a[2]);
}

inline void normalize3(float a[3])
{
  float l = norm3(a);
  if (l > 1e-8f) {
    a[0] /= l;
    a[1] /= l;
    a[2] /= l;
  }
}

/* ==================== 1. FAST TRIANGLE BVH FOR VOXELIZATION & BARRIER RAYCAST ==================== */

struct TriBox {
  float mn[3];
  float mx[3];
  float ctr[3];
  int32_t tri_idx;
};

struct SimpleBvhNode {
  float mn[3];
  float mx[3];
  int32_t left;   /* < 0 => leaf: start = -(left + 1), count = right */
  int32_t right;
};

struct SimpleTriBvh {
  const float *verts = nullptr;
  const int32_t *tris = nullptr;
  std::vector<int32_t> tri_order;
  std::vector<SimpleBvhNode> nodes;

  void build(const float *v, const int32_t *t, int32_t num_tris)
  {
    verts = v;
    tris = t;
    tri_order.resize(size_t(num_tris));
    std::vector<TriBox> boxes(static_cast<size_t>(num_tris));
    for (int32_t i = 0; i < num_tris; ++i) {
      tri_order[i] = i;
      const int32_t i0 = t[i * 3 + 0], i1 = t[i * 3 + 1], i2 = t[i * 3 + 2];
      const float *p0 = v + i0 * 3, *p1 = v + i1 * 3, *p2 = v + i2 * 3;
      for (int c = 0; c < 3; ++c) {
        boxes[i].mn[c] = std::min({p0[c], p1[c], p2[c]});
        boxes[i].mx[c] = std::max({p0[c], p1[c], p2[c]});
        boxes[i].ctr[c] = (p0[c] + p1[c] + p2[c]) * (1.0f / 3.0f);
      }
      boxes[i].tri_idx = i;
    }
    nodes.clear();
    nodes.reserve(size_t(num_tris) * 2);
    if (num_tris > 0) {
      build_rec(boxes, 0, num_tris);
    }
  }

  int32_t build_rec(std::vector<TriBox> &boxes, int32_t start, int32_t end)
  {
    const int32_t node_idx = int32_t(nodes.size());
    nodes.push_back({});
    float mn[3] = {kInf, kInf, kInf};
    float mx[3] = {-kInf, -kInf, -kInf};
    float cmn[3] = {kInf, kInf, kInf};
    float cmx[3] = {-kInf, -kInf, -kInf};
    for (int32_t i = start; i < end; ++i) {
      const TriBox &b = boxes[tri_order[i]];
      for (int c = 0; c < 3; ++c) {
        mn[c] = std::min(mn[c], b.mn[c]);
        mx[c] = std::max(mx[c], b.mx[c]);
        cmn[c] = std::min(cmn[c], b.ctr[c]);
        cmx[c] = std::max(cmx[c], b.ctr[c]);
      }
    }
    for (int c = 0; c < 3; ++c) {
      nodes[node_idx].mn[c] = mn[c];
      nodes[node_idx].mx[c] = mx[c];
    }
    const int32_t count = end - start;
    if (count <= 8) {
      nodes[node_idx].left = -(start + 1);
      nodes[node_idx].right = count;
      return node_idx;
    }
    int axis = 0;
    float ext0 = cmx[0] - cmn[0], ext1 = cmx[1] - cmn[1], ext2 = cmx[2] - cmn[2];
    if (ext1 > ext0) {
      axis = 1;
      ext0 = ext1;
    }
    if (ext2 > ext0) {
      axis = 2;
      ext0 = ext2;
    }
    if (ext0 < 1e-7f) {
      nodes[node_idx].left = -(start + 1);
      nodes[node_idx].right = count;
      return node_idx;
    }
    const int32_t mid = start + count / 2;
    std::nth_element(tri_order.begin() + start,
                     tri_order.begin() + mid,
                     tri_order.begin() + end,
                     [&](int32_t a, int32_t b) { return boxes[a].ctr[axis] < boxes[b].ctr[axis]; });
    const int32_t l = build_rec(boxes, start, mid);
    const int32_t r = build_rec(boxes, mid, end);
    nodes[node_idx].left = l;
    nodes[node_idx].right = r;
    return node_idx;
  }

  static bool ray_aabb(const float orig[3],
                       const float inv_dir[3],
                       const float mn[3],
                       const float mx[3],
                       float max_t)
  {
    float tmin = 0.0f, tmax = max_t;
    for (int c = 0; c < 3; ++c) {
      float t0 = (mn[c] - orig[c]) * inv_dir[c];
      float t1 = (mx[c] - orig[c]) * inv_dir[c];
      if (t0 > t1) {
        std::swap(t0, t1);
      }
      tmin = std::max(tmin, t0);
      tmax = std::min(tmax, t1);
      if (tmax < tmin) {
        return false;
      }
    }
    return true;
  }

  static bool ray_tri(const float orig[3],
                      const float dir[3],
                      const float p0[3],
                      const float p1[3],
                      const float p2[3],
                      float max_t,
                      float &out_t)
  {
    float e1[3] = {p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]};
    float e2[3] = {p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]};
    float h[3];
    cross3(dir, e2, h);
    float a = dot3(e1, h);
    if (std::fabs(a) < 1e-8f) {
      return false;
    }
    float f = 1.0f / a;
    float s[3] = {orig[0] - p0[0], orig[1] - p0[1], orig[2] - p0[2]};
    float u = f * dot3(s, h);
    if (u < -1e-6f || u > 1.0f + 1e-6f) {
      return false;
    }
    float q[3];
    cross3(s, e1, q);
    float v = f * dot3(dir, q);
    if (v < -1e-6f || u + v > 1.0f + 1e-6f) {
      return false;
    }
    float t = f * dot3(e2, q);
    if (t > 1e-6f && t < max_t) {
      out_t = t;
      return true;
    }
    return false;
  }

  bool any_hit(const float orig[3], const float dir[3], float max_t) const
  {
    if (nodes.empty()) {
      return false;
    }
    float inv_dir[3] = {
        std::fabs(dir[0]) > 1e-12f ? (1.0f / dir[0]) : 1e12f,
        std::fabs(dir[1]) > 1e-12f ? (1.0f / dir[1]) : 1e12f,
        std::fabs(dir[2]) > 1e-12f ? (1.0f / dir[2]) : 1e12f,
    };
    int32_t stack[64];
    int sp = 0;
    stack[sp++] = 0;
    while (sp > 0) {
      const SimpleBvhNode &nd = nodes[stack[--sp]];
      if (!ray_aabb(orig, inv_dir, nd.mn, nd.mx, max_t)) {
        continue;
      }
      if (nd.left < 0) {
        const int32_t start = -(nd.left + 1);
        for (int32_t i = 0; i < nd.right; ++i) {
          const int32_t ti = tri_order[start + i];
          const float *p0 = verts + tris[ti * 3 + 0] * 3;
          const float *p1 = verts + tris[ti * 3 + 1] * 3;
          const float *p2 = verts + tris[ti * 3 + 2] * 3;
          float t_hit = 0.0f;
          if (ray_tri(orig, dir, p0, p1, p2, max_t, t_hit)) {
            return true;
          }
        }
      }
      else if (sp + 2 <= 64) {
        stack[sp++] = nd.left;
        stack[sp++] = nd.right;
      }
    }
    return false;
  }

  void collect_hits(const float orig[3],
                    const float dir[3],
                    float max_t,
                    std::vector<float> &out_t) const
  {
    out_t.clear();
    if (nodes.empty()) {
      return;
    }
    float inv_dir[3] = {
        std::fabs(dir[0]) > 1e-12f ? (1.0f / dir[0]) : 1e12f,
        std::fabs(dir[1]) > 1e-12f ? (1.0f / dir[1]) : 1e12f,
        std::fabs(dir[2]) > 1e-12f ? (1.0f / dir[2]) : 1e12f,
    };
    int32_t stack[64];
    int sp = 0;
    stack[sp++] = 0;
    while (sp > 0) {
      const SimpleBvhNode &nd = nodes[stack[--sp]];
      if (!ray_aabb(orig, inv_dir, nd.mn, nd.mx, max_t)) {
        continue;
      }
      if (nd.left < 0) {
        const int32_t start = -(nd.left + 1);
        for (int32_t i = 0; i < nd.right; ++i) {
          const int32_t ti = tri_order[start + i];
          const float *p0 = verts + tris[ti * 3 + 0] * 3;
          const float *p1 = verts + tris[ti * 3 + 1] * 3;
          const float *p2 = verts + tris[ti * 3 + 2] * 3;
          float t_hit = 0.0f;
          if (ray_tri(orig, dir, p0, p1, p2, max_t, t_hit)) {
            out_t.push_back(t_hit);
          }
        }
      }
      else if (sp + 2 <= 64) {
        stack[sp++] = nd.left;
        stack[sp++] = nd.right;
      }
    }
    std::sort(out_t.begin(), out_t.end());
  }

  int32_t count_ray_hits(const float orig[3], const float dir[3], float max_t) const
  {
    if (nodes.empty()) {
      return 0;
    }
    float inv_dir[3] = {
        std::fabs(dir[0]) > 1e-12f ? (1.0f / dir[0]) : 1e12f,
        std::fabs(dir[1]) > 1e-12f ? (1.0f / dir[1]) : 1e12f,
        std::fabs(dir[2]) > 1e-12f ? (1.0f / dir[2]) : 1e12f,
    };
    int32_t hits = 0;
    int32_t stack[64];
    int sp = 0;
    stack[sp++] = 0;
    while (sp > 0) {
      const SimpleBvhNode &nd = nodes[stack[--sp]];
      if (!ray_aabb(orig, inv_dir, nd.mn, nd.mx, max_t)) {
        continue;
      }
      if (nd.left < 0) {
        const int32_t start = -(nd.left + 1);
        for (int32_t i = 0; i < nd.right; ++i) {
          const int32_t ti = tri_order[start + i];
          const float *p0 = verts + tris[ti * 3 + 0] * 3;
          const float *p1 = verts + tris[ti * 3 + 1] * 3;
          const float *p2 = verts + tris[ti * 3 + 2] * 3;
          float t_hit = 0.0f;
          if (ray_tri(orig, dir, p0, p1, p2, max_t, t_hit)) {
            ++hits;
          }
        }
      }
      else if (sp + 2 <= 64) {
        stack[sp++] = nd.left;
        stack[sp++] = nd.right;
      }
    }
    return hits;
  }

  bool is_inside_3axis(const float p[3], float max_t) const
  {
    /* Slightly jittered orthogonal directions prevent grazing vertex/edge ties. */
    static constexpr float dirs[3][3] = {
        {0.99991f, 0.01123f, 0.00731f},
        {0.00817f, 0.99989f, 0.01241f},
        {0.01037f, 0.00673f, 0.99992f},
    };
    int odd = 0;
    for (int d = 0; d < 3; ++d) {
      if ((count_ray_hits(p, dirs[d], max_t) & 1) != 0) {
        ++odd;
      }
      if (odd >= 2) {
        return true;
      }
      if (d == 1 && odd == 0) {
        return false;
      }
    }
    return odd >= 2;
  }
};

static float point_seg_closest(const float p[3],
                               const float a[3],
                               const float b[3],
                               float out_c[3])
{
  const float ab[3] = {b[0] - a[0], b[1] - a[1], b[2] - a[2]};
  const float len2 = ab[0] * ab[0] + ab[1] * ab[1] + ab[2] * ab[2];
  float t = 0.0f;
  if (len2 > 1e-12f) {
    t = ((p[0] - a[0]) * ab[0] + (p[1] - a[1]) * ab[1] + (p[2] - a[2]) * ab[2]) / len2;
    t = clampf(t, 0.0f, 1.0f);
  }
  out_c[0] = a[0] + ab[0] * t;
  out_c[1] = a[1] + ab[1] * t;
  out_c[2] = a[2] + ab[2] * t;
  const float dx = p[0] - out_c[0], dy = p[1] - out_c[1], dz = p[2] - out_c[2];
  return std::sqrt(dx * dx + dy * dy + dz * dz);
}

/* ==================== 2. RETOPO 4-ROSY & EXTRINSIC POSITION SMOOTHING (CPU) ==================== */

static void project_to_tangent(const float v[3], const float n[3], float out[3])
{
  const float d = dot3(v, n);
  out[0] = v[0] - n[0] * d;
  out[1] = v[1] - n[1] * d;
  out[2] = v[2] - n[2] * d;
}

static void best_4rosy_match(const float ref_v[3],
                             const float n[3],
                             const float cand_v[3],
                             float out[3])
{
  float c0[3];
  project_to_tangent(cand_v, n, c0);
  normalize3(c0);
  float c1[3];
  cross3(n, c0, c1);
  float d0 = dot3(ref_v, c0);
  float d1 = dot3(ref_v, c1);
  if (std::fabs(d0) >= std::fabs(d1)) {
    const float s = (d0 >= 0.0f) ? 1.0f : -1.0f;
    out[0] = c0[0] * s;
    out[1] = c0[1] * s;
    out[2] = c0[2] * s;
  }
  else {
    const float s = (d1 >= 0.0f) ? 1.0f : -1.0f;
    out[0] = c1[0] * s;
    out[1] = c1[1] * s;
    out[2] = c1[2] * s;
  }
}

static int32_t retopo_smooth_cpu(const AngeloRetopoSmoothDesc *d,
                                 const int32_t *csr_row_ptr,
                                 const int32_t *csr_nbrs,
                                 const int32_t *color_offsets,
                                 const int32_t *color_verts,
                                 const float *normals,
                                 const uint8_t *fixed_mask,
                                 float *inout_orient,
                                 float *inout_pos)
{
  const float damp = clampf(d->damping, 0.1f, 1.0f);
  const float scale = std::max(1e-6f, d->scale);
  const float inv_scale = (d->inv_scale > 0.0f) ? d->inv_scale : (1.0f / scale);

  for (int32_t iter = 0; iter < d->iterations; ++iter) {
    for (int32_t c = 0; c < d->num_colors; ++c) {
      const int32_t c0 = color_offsets[c];
      const int32_t c1 = color_offsets[c + 1];
      const int32_t count = c1 - c0;
      if (count <= 0) {
        continue;
      }
      angelo_gpu_sim::parallel_for(count, [&](int32_t start, int32_t end) {
        for (int32_t k = start; k < end; ++k) {
          const int32_t v = color_verts[c0 + k];
          if (v < 0 || v >= d->num_verts) {
            continue;
          }
          if (fixed_mask && fixed_mask[v]) {
            continue;
          }
          const int32_t r0 = csr_row_ptr[v];
          const int32_t r1 = csr_row_ptr[v + 1];
          if (r1 <= r0) {
            continue;
          }
          const float *nv = normals + v * 3;
          if (d->mode == 0) {
            float cur[3] = {inout_orient[v * 3 + 0], inout_orient[v * 3 + 1], inout_orient[v * 3 + 2]};
            float acc[3] = {cur[0] * (1.0f - damp), cur[1] * (1.0f - damp), cur[2] * (1.0f - damp)};
            const float w_n = damp / float(r1 - r0);
            for (int32_t e = r0; e < r1; ++e) {
              const int32_t nb = csr_nbrs[e];
              float m[3];
              best_4rosy_match(cur, nv, inout_orient + nb * 3, m);
              acc[0] += m[0] * w_n;
              acc[1] += m[1] * w_n;
              acc[2] += m[2] * w_n;
            }
            project_to_tangent(acc, nv, acc);
            if (norm3(acc) > 1e-7f) {
              normalize3(acc);
              inout_orient[v * 3 + 0] = acc[0];
              inout_orient[v * 3 + 1] = acc[1];
              inout_orient[v * 3 + 2] = acc[2];
            }
          }
          else {
            const float *ov = inout_orient + v * 3;
            float tv[3];
            cross3(nv, ov, tv);
            const float *pv = inout_pos + v * 3;
            float acc[3] = {0.0f, 0.0f, 0.0f};
            int32_t used = 0;
            for (int32_t e = r0; e < r1; ++e) {
              const int32_t nb = csr_nbrs[e];
              const float *pn = inout_pos + nb * 3;
              const float diff[3] = {pv[0] - pn[0], pv[1] - pn[1], pv[2] - pn[2]};
              const float ku = std::round(dot3(diff, ov) * inv_scale);
              const float kv = std::round(dot3(diff, tv) * inv_scale);
              const float target[3] = {
                  pn[0] + (ku * ov[0] + kv * tv[0]) * scale,
                  pn[1] + (ku * ov[1] + kv * tv[1]) * scale,
                  pn[2] + (ku * ov[2] + kv * tv[2]) * scale,
              };
              acc[0] += target[0];
              acc[1] += target[1];
              acc[2] += target[2];
              ++used;
            }
            if (used > 0) {
              const float inv_u = 1.0f / float(used);
              const float avg[3] = {acc[0] * inv_u, acc[1] * inv_u, acc[2] * inv_u};
              float delta[3] = {(avg[0] - pv[0]) * damp, (avg[1] - pv[1]) * damp, (avg[2] - pv[2]) * damp};
              project_to_tangent(delta, nv, delta);
              inout_pos[v * 3 + 0] = pv[0] + delta[0];
              inout_pos[v * 3 + 1] = pv[1] + delta[1];
              inout_pos[v * 3 + 2] = pv[2] + delta[2];
            }
          }
        }
      }, 128);
    }
  }
  return ANGELO_GPUSIM_BACKEND_CPU;
}

/* ==================== 3. BIT-PACKED OCCUPANCY-GRID UV PACKER (CPU) ==================== */

struct IslandBitmask {
  int32_t w = 0;
  int32_t h = 0;
  int32_t words_per_row = 0;
  float min_u = 0.0f;
  float min_v = 0.0f;
  std::vector<uint64_t> bits;
};

static IslandBitmask rasterize_island_bitmask(const float *uv_tris,
                                              int32_t tri_start,
                                              int32_t tri_end,
                                              float angle_rad,
                                              float scale_px,
                                              int32_t margin_px,
                                              int32_t max_dim)
{
  const float ca = std::cos(angle_rad);
  const float sa = std::sin(angle_rad);
  float mnu = kInf, mnv = kInf, mxu = -kInf, mxv = -kInf;
  for (int32_t t = tri_start; t < tri_end; ++t) {
    const float *tp = uv_tris + t * 6;
    for (int k = 0; k < 3; ++k) {
      const float u = tp[k * 2 + 0], v = tp[k * 2 + 1];
      const float ru = u * ca - v * sa;
      const float rv = u * sa + v * ca;
      mnu = std::min(mnu, ru);
      mnv = std::min(mnv, rv);
      mxu = std::max(mxu, ru);
      mxv = std::max(mxv, rv);
    }
  }
  IslandBitmask bm;
  if (tri_end <= tri_start || !std::isfinite(mnu)) {
    bm.w = 1;
    bm.h = 1;
    bm.words_per_row = 1;
    bm.bits.assign(1, 1ULL);
    return bm;
  }
  bm.min_u = mnu;
  bm.min_v = mnv;
  bm.w = std::clamp<int32_t>(int32_t(std::ceil((mxu - mnu) * scale_px)) + margin_px * 2 + 1, 1, max_dim);
  bm.h = std::clamp<int32_t>(int32_t(std::ceil((mxv - mnv) * scale_px)) + margin_px * 2 + 1, 1, max_dim);
  bm.words_per_row = (bm.w + 63) / 64;
  bm.bits.assign(size_t(bm.h) * size_t(bm.words_per_row), 0ULL);

  auto set_bit = [&](int32_t x, int32_t y) {
    if (x >= 0 && x < bm.w && y >= 0 && y < bm.h) {
      bm.bits[size_t(y) * size_t(bm.words_per_row) + size_t(x >> 6)] |= (1ULL << (x & 63));
    }
  };

  for (int32_t t = tri_start; t < tri_end; ++t) {
    const float *tp = uv_tris + t * 6;
    float px[3], py[3];
    for (int k = 0; k < 3; ++k) {
      const float u = tp[k * 2 + 0], v = tp[k * 2 + 1];
      const float ru = u * ca - v * sa;
      const float rv = u * sa + v * ca;
      px[k] = (ru - mnu) * scale_px + float(margin_px);
      py[k] = (rv - mnv) * scale_px + float(margin_px);
    }
    const int32_t x0 = std::max<int32_t>(0, int32_t(std::floor(std::min({px[0], px[1], px[2]}))) - margin_px);
    const int32_t x1 = std::min<int32_t>(bm.w - 1, int32_t(std::ceil(std::max({px[0], px[1], px[2]}))) + margin_px);
    const int32_t y0 = std::max<int32_t>(0, int32_t(std::floor(std::min({py[0], py[1], py[2]}))) - margin_px);
    const int32_t y1 = std::min<int32_t>(bm.h - 1, int32_t(std::ceil(std::max({py[0], py[1], py[2]}))) + margin_px);
    const float area = (px[1] - px[0]) * (py[2] - py[0]) - (py[1] - py[0]) * (px[2] - px[0]);
    const float inv_area = (std::fabs(area) > 1e-6f) ? (1.0f / area) : 0.0f;
    const float pad = float(margin_px) + 0.75f;
    for (int32_t y = y0; y <= y1; ++y) {
      const float cy = float(y) + 0.5f;
      for (int32_t x = x0; x <= x1; ++x) {
        const float cx = float(x) + 0.5f;
        if (inv_area == 0.0f) {
          set_bit(x, y);
          continue;
        }
        const float w0 = ((px[1] - cx) * (py[2] - cy) - (py[1] - cy) * (px[2] - cx)) * inv_area;
        const float w1 = ((px[2] - cx) * (py[0] - cy) - (py[2] - cy) * (px[0] - cx)) * inv_area;
        const float w2 = 1.0f - w0 - w1;
        const float eps = -pad / std::max(1.0f, std::sqrt(std::fabs(area)));
        if (w0 >= eps && w1 >= eps && w2 >= eps) {
          set_bit(x, y);
        }
      }
    }
  }
  return bm;
}

static bool bitmask_collides(const std::vector<uint64_t> &canvas,
                             int32_t canvas_words,
                             const IslandBitmask &bm,
                             int32_t ox,
                             int32_t oy)
{
  const int32_t word_shift = ox >> 6;
  const int32_t bit_shift = ox & 63;
  for (int32_t y = 0; y < bm.h; ++y) {
    const uint64_t *c_row = canvas.data() + size_t(oy + y) * size_t(canvas_words);
    const uint64_t *b_row = bm.bits.data() + size_t(y) * size_t(bm.words_per_row);
    for (int32_t w = 0; w < bm.words_per_row; ++w) {
      const uint64_t m = b_row[w];
      if (!m) {
        continue;
      }
      const int32_t dst_w = word_shift + w;
      if (bit_shift == 0) {
        if ((c_row[dst_w] & m) != 0ULL) {
          return true;
        }
      }
      else {
        if ((c_row[dst_w] & (m << bit_shift)) != 0ULL) {
          return true;
        }
        if (dst_w + 1 < canvas_words && (c_row[dst_w + 1] & (m >> (64 - bit_shift))) != 0ULL) {
          return true;
        }
      }
    }
  }
  return false;
}

static void bitmask_stamp(std::vector<uint64_t> &canvas,
                          int32_t canvas_words,
                          const IslandBitmask &bm,
                          int32_t ox,
                          int32_t oy)
{
  const int32_t word_shift = ox >> 6;
  const int32_t bit_shift = ox & 63;
  for (int32_t y = 0; y < bm.h; ++y) {
    uint64_t *c_row = canvas.data() + size_t(oy + y) * size_t(canvas_words);
    const uint64_t *b_row = bm.bits.data() + size_t(y) * size_t(bm.words_per_row);
    for (int32_t w = 0; w < bm.words_per_row; ++w) {
      const uint64_t m = b_row[w];
      if (!m) {
        continue;
      }
      const int32_t dst_w = word_shift + w;
      if (bit_shift == 0) {
        c_row[dst_w] |= m;
      }
      else {
        c_row[dst_w] |= (m << bit_shift);
        if (dst_w + 1 < canvas_words) {
          c_row[dst_w + 1] |= (m >> (64 - bit_shift));
        }
      }
    }
  }
}

static int32_t uv_pack_cpu(const AngeloUvPackDesc *d,
                           const float *uv_tris,
                           const int32_t *island_tri_offsets,
                           const int32_t *island_order,
                           float *out_transforms,
                           float *out_efficiency)
{
  const int32_t ni = d->num_islands;
  const int32_t res = std::clamp<int32_t>(d->grid_res, 64, 1024);
  const int32_t rot_steps = d->allow_rotate ? std::clamp<int32_t>(d->rotation_steps, 1, 16) : 1;
  const float margin = clampf(d->margin, 0.0f, 0.1f);
  const int32_t margin_px = std::max<int32_t>(0, int32_t(std::ceil(margin * float(res) * 0.5f)));

  /* Compute total island UV area & max dimension to estimate initial packing scale. */
  double total_area = 0.0;
  float max_span = 1e-6f;
  std::vector<float> island_area(size_t(ni), 0.0f);
  for (int32_t i = 0; i < ni; ++i) {
    const int32_t t0 = island_tri_offsets[i], t1 = island_tri_offsets[i + 1];
    float mnu = kInf, mnv = kInf, mxu = -kInf, mxv = -kInf;
    double area = 0.0;
    for (int32_t t = t0; t < t1; ++t) {
      const float *tp = uv_tris + t * 6;
      const double a = 0.5 * std::fabs(double(tp[2] - tp[0]) * double(tp[5] - tp[1]) -
                                       double(tp[4] - tp[0]) * double(tp[3] - tp[1]));
      area += a;
      for (int k = 0; k < 3; ++k) {
        mnu = std::min(mnu, tp[k * 2 + 0]);
        mnv = std::min(mnv, tp[k * 2 + 1]);
        mxu = std::max(mxu, tp[k * 2 + 0]);
        mxv = std::max(mxv, tp[k * 2 + 1]);
      }
    }
    island_area[i] = float(area);
    total_area += area;
    if (t1 > t0) {
      max_span = std::max(max_span, std::max(mxu - mnu, mxv - mnv));
    }
  }
  const float area_scale = (total_area > 1e-9) ? float(std::sqrt(0.88 / total_area)) : 1.0f;
  const float base_scale = std::min(area_scale, (1.0f - 2.0f * margin) / max_span);

  /* Sort largest-first unless explicit island_order supplied. */
  std::vector<int32_t> order(static_cast<size_t>(ni));
  for (int32_t i = 0; i < ni; ++i) {
    order[i] = island_order ? island_order[i] : i;
  }
  if (!island_order) {
    std::sort(order.begin(), order.end(), [&](int32_t a, int32_t b) {
      return island_area[a] > island_area[b];
    });
  }

  /* Binary search for maximum scale that packs all islands into [0, 1]^2 cleanly. */
  float lo = base_scale * 0.15f;
  float hi = base_scale * 1.15f;
  std::vector<float> best_xform(size_t(ni) * 4, 0.0f);
  float best_scale = lo;
  bool found_any = false;

  const int32_t canvas_words = (res + 63) / 64;
  std::vector<uint64_t> canvas(size_t(res) * size_t(canvas_words), 0ULL);
  std::vector<float> trial_xform(size_t(ni) * 4, 0.0f);

  for (int iter = 0; iter < 8; ++iter) {
    const float mid = (iter == 0) ? base_scale : (0.5f * (lo + hi));
    const float scale_px = mid * float(res);
    std::fill(canvas.begin(), canvas.end(), 0ULL);
    bool all_fit = true;
    int32_t max_used_x = 0, max_used_y = 0;

    for (int32_t idx = 0; idx < ni; ++idx) {
      const int32_t isl = order[idx];
      const int32_t t0 = island_tri_offsets[isl], t1 = island_tri_offsets[isl + 1];

      /* Evaluate rotations in parallel across worker threads. */
      struct Candidate {
        bool valid = false;
        int32_t ox = 0;
        int32_t oy = 0;
        int32_t score = std::numeric_limits<int32_t>::max();
        float angle = 0.0f;
        IslandBitmask bm;
      };
      std::vector<Candidate> cands(static_cast<size_t>(rot_steps));
      angelo_gpu_sim::parallel_for(rot_steps, [&](int32_t rs, int32_t re) {
        for (int32_t r = rs; r < re; ++r) {
          const float ang = float(r) * (2.0f * kPi / float(rot_steps));
          IslandBitmask bm = rasterize_island_bitmask(
              uv_tris, t0, t1, ang, scale_px, margin_px, res);
          cands[r].angle = ang;
          if (bm.w > res || bm.h > res) {
            continue;
          }
          const int32_t max_y = res - bm.h;
          const int32_t max_x = res - bm.w;
          const int32_t step = (res >= 256) ? 2 : 1;
          for (int32_t oy = 0; oy <= max_y; oy += step) {
            for (int32_t ox = 0; ox <= max_x; ox += step) {
              const int32_t cur_score = std::max(max_used_y, oy + bm.h) * 4096 +
                                        std::max(max_used_x, ox + bm.w) * 16 + oy + ox;
              if (cur_score >= cands[r].score) {
                continue;
              }
              if (!bitmask_collides(canvas, canvas_words, bm, ox, oy)) {
                cands[r].valid = true;
                cands[r].ox = ox;
                cands[r].oy = oy;
                cands[r].score = cur_score;
                break;
              }
            }
          }
          if (cands[r].valid) {
            cands[r].bm = std::move(bm);
          }
        }
      }, 1);

      int32_t best_r = -1;
      int32_t best_score = std::numeric_limits<int32_t>::max();
      for (int32_t r = 0; r < rot_steps; ++r) {
        if (cands[r].valid && cands[r].score < best_score) {
          best_score = cands[r].score;
          best_r = r;
        }
      }
      if (best_r < 0) {
        all_fit = false;
        break;
      }
      const Candidate &win = cands[best_r];
      bitmask_stamp(canvas, canvas_words, win.bm, win.ox, win.oy);
      max_used_x = std::max(max_used_x, win.ox + win.bm.w);
      max_used_y = std::max(max_used_y, win.oy + win.bm.h);
      const float inv_res = 1.0f / float(res);
      const float tx = float(win.ox + margin_px) * inv_res - win.bm.min_u * mid;
      const float ty = float(win.oy + margin_px) * inv_res - win.bm.min_v * mid;
      trial_xform[isl * 4 + 0] = tx;
      trial_xform[isl * 4 + 1] = ty;
      trial_xform[isl * 4 + 2] = win.angle;
      trial_xform[isl * 4 + 3] = mid;
    }

    if (all_fit) {
      found_any = true;
      best_scale = mid;
      best_xform = trial_xform;
      lo = mid;
    }
    else {
      hi = mid;
    }
  }

  if (!found_any) {
    /* Deterministic grid fallback so output transforms are always finite & non-overlapping. */
    const int32_t cols = std::max<int32_t>(1, int32_t(std::ceil(std::sqrt(double(ni)))));
    const float cell = 1.0f / float(cols);
    for (int32_t i = 0; i < ni; ++i) {
      const int32_t isl = order[i];
      const int32_t gx = i % cols, gy = i / cols;
      best_xform[isl * 4 + 0] = float(gx) * cell + margin * 0.5f;
      best_xform[isl * 4 + 1] = float(gy) * cell + margin * 0.5f;
      best_xform[isl * 4 + 2] = 0.0f;
      best_xform[isl * 4 + 3] = std::min(lo, (cell - margin) / max_span);
    }
    best_scale = lo;
  }

  std::memcpy(out_transforms, best_xform.data(), size_t(ni) * 4 * sizeof(float));
  if (out_efficiency) {
    *out_efficiency = clampf(float(total_area * double(best_scale) * double(best_scale)), 0.0f, 1.0f);
  }
  return ANGELO_GPUSIM_BACKEND_CPU;
}

/* ==================== 4. COMPOSABLE PROCEDURAL TEXTURE DAG KERNELS (CPU) ==================== */

inline uint32_t pcg_hash(uint32_t x)
{
  uint32_t state = x * 747796405u + 2891336453u;
  uint32_t word = ((state >> ((state >> 28u) + 4u)) ^ state) * 277803737u;
  return (word >> 22u) ^ word;
}

inline float hash2f(int32_t ix, int32_t iy, uint32_t seed)
{
  uint32_t h = pcg_hash(uint32_t(ix) * 374761393u + uint32_t(iy) * 668265263u + seed * 1442695041u);
  return float(h & 0x00FFFFFFu) * (1.0f / 16777216.0f);
}

static float tileable_value_noise(float u, float v, int32_t period, uint32_t seed)
{
  const float x = u * float(period);
  const float y = v * float(period);
  int32_t x0 = int32_t(std::floor(x));
  int32_t y0 = int32_t(std::floor(y));
  const float fx = x - float(x0);
  const float fy = y - float(y0);
  const float sx = fx * fx * (3.0f - 2.0f * fx);
  const float sy = fy * fy * (3.0f - 2.0f * fy);
  auto wrap = [&](int32_t a) {
    int32_t r = a % period;
    return r < 0 ? r + period : r;
  };
  const int32_t wx0 = wrap(x0), wx1 = wrap(x0 + 1);
  const int32_t wy0 = wrap(y0), wy1 = wrap(y0 + 1);
  const float n00 = hash2f(wx0, wy0, seed);
  const float n10 = hash2f(wx1, wy0, seed);
  const float n01 = hash2f(wx0, wy1, seed);
  const float n11 = hash2f(wx1, wy1, seed);
  const float nx0 = n00 + (n10 - n00) * sx;
  const float nx1 = n01 + (n11 - n01) * sx;
  return nx0 + (nx1 - nx0) * sy;
}

static float sample_wrap(const float *img, int32_t res, float u, float v)
{
  float x = (u - std::floor(u)) * float(res);
  float y = (v - std::floor(v)) * float(res);
  int32_t x0 = int32_t(std::floor(x)) % res;
  int32_t y0 = int32_t(std::floor(y)) % res;
  if (x0 < 0) x0 += res;
  if (y0 < 0) y0 += res;
  int32_t x1 = (x0 + 1) % res;
  int32_t y1 = (y0 + 1) % res;
  float tx = x - std::floor(x);
  float ty = y - std::floor(y);
  float c00 = img[y0 * res + x0], c10 = img[y0 * res + x1];
  float c01 = img[y1 * res + x0], c11 = img[y1 * res + x1];
  return (c00 * (1.0f - tx) + c10 * tx) * (1.0f - ty) + (c01 * (1.0f - tx) + c11 * tx) * ty;
}

static int32_t proc_dag_cpu(const AngeloProcDagOpDesc *d,
                            const float *in_a,
                            const float *in_b,
                            float *out_buf)
{
  const int32_t res = d->resolution;
  const float inv_res = 1.0f / float(res);
  const uint32_t seed = uint32_t(d->seed);

  angelo_gpu_sim::parallel_for(res, [&](int32_t ys, int32_t ye) {
    for (int32_t y = ys; y < ye; ++y) {
      const float v = float(y) * inv_res;
      for (int32_t x = 0; x < res; ++x) {
        const float u = float(x) * inv_res;
        const int32_t idx = y * res + x;
        switch (d->op_kind) {
          case ANGELO_PROCDAG_NOISE: {
            const int32_t oct = std::clamp<int32_t>(d->octaves, 1, 8);
            const float pers = clampf(d->param0 > 0.0f ? d->param0 : 0.5f, 0.1f, 0.95f);
            const float lac = clampf(d->param1 > 0.0f ? d->param1 : 2.0f, 1.2f, 4.0f);
            int32_t period = std::max<int32_t>(2, int32_t(std::round(std::max(1.0f, d->scale))));
            float amp = 1.0f, norm = 0.0f, acc = 0.0f;
            for (int32_t o = 0; o < oct; ++o) {
              acc += amp * tileable_value_noise(u, v, period, seed + uint32_t(o) * 97u);
              norm += amp;
              amp *= pers;
              period = std::max<int32_t>(period + 1, int32_t(std::round(float(period) * lac)));
            }
            out_buf[idx] = clampf(acc / std::max(1e-6f, norm), 0.0f, 1.0f);
            break;
          }
          case ANGELO_PROCDAG_VORONOI: {
            /* Fast O(1) 3x3 cell-neighborhood tileable Voronoi (eliminates O(N^2) brute force). */
            const int32_t cells = std::max<int32_t>(2, int32_t(std::round(std::max(1.0f, d->scale))));
            const float jitter = clampf(d->param3 > 0.0f ? d->param3 : 0.85f, 0.0f, 1.0f);
            const float gx = u * float(cells);
            const float gy = v * float(cells);
            const int32_t cx = int32_t(std::floor(gx));
            const int32_t cy = int32_t(std::floor(gy));
            float d1 = 1e9f, d2 = 1e9f;
            for (int32_t oy = -1; oy <= 1; ++oy) {
              for (int32_t ox = -1; ox <= 1; ++ox) {
                int32_t nx = (cx + ox) % cells;
                int32_t ny = (cy + oy) % cells;
                if (nx < 0) nx += cells;
                if (ny < 0) ny += cells;
                const float px = float(cx + ox) + 0.5f + (hash2f(nx, ny, seed) - 0.5f) * jitter;
                const float py = float(cy + oy) + 0.5f + (hash2f(nx, ny, seed + 19937u) - 0.5f) * jitter;
                const float dx = gx - px, dy = gy - py;
                const float dist = std::sqrt(dx * dx + dy * dy);
                if (dist < d1) {
                  d2 = d1;
                  d1 = dist;
                }
                else if (dist < d2) {
                  d2 = dist;
                }
              }
            }
            /* param0 >= 0.5 outputs F2-F1 edge distance; else F1 cell distance */
            out_buf[idx] = clampf((d->param0 >= 0.5f) ? (d2 - d1) : d1, 0.0f, 1.0f);
            break;
          }
          case ANGELO_PROCDAG_WARP: {
            const float intensity = d->param0 * inv_res * float(res) * 0.1f;
            const int32_t xp = (x + 1) % res, xm = (x + res - 1) % res;
            const int32_t yp = (y + 1) % res, ym = (y + res - 1) % res;
            const float gx = (in_b[y * res + xp] - in_b[y * res + xm]) * 0.5f;
            const float gy = (in_b[yp * res + x] - in_b[ym * res + x]) * 0.5f;
            out_buf[idx] = clampf(sample_wrap(in_a, res, u + gx * intensity, v + gy * intensity), 0.0f, 1.0f);
            break;
          }
          case ANGELO_PROCDAG_SLOPE_BLUR: {
            const float intensity = d->param0 * 0.02f;
            const int32_t samples = std::clamp<int32_t>(int32_t(std::round(d->param2)), 2, 16);
            float cu = u, cv = v, acc = in_a[idx];
            for (int32_t s = 1; s < samples; ++s) {
              const int32_t ix = int32_t(std::floor((cu - std::floor(cu)) * float(res))) % res;
              const int32_t iy = int32_t(std::floor((cv - std::floor(cv)) * float(res))) % res;
              const float gx = (in_b[iy * res + ((ix + 1) % res)] - in_b[iy * res + ((ix + res - 1) % res)]) * 0.5f;
              const float gy = (in_b[((iy + 1) % res) * res + ix] - in_b[((iy + res - 1) % res) * res + ix]) * 0.5f;
              cu += gx * intensity;
              cv += gy * intensity;
              acc += sample_wrap(in_a, res, cu, cv);
            }
            out_buf[idx] = clampf(acc / float(samples), 0.0f, 1.0f);
            break;
          }
          case ANGELO_PROCDAG_LEVELS: {
            const float in_lo = d->param0;
            const float in_hi = std::max(in_lo + 1e-5f, d->param1);
            const float gamma = clampf(d->param2 > 0.0f ? d->param2 : 1.0f, 0.05f, 10.0f);
            const float out_lo = d->param3;
            const float out_hi = d->param4;
            float t = clampf((in_a[idx] - in_lo) / (in_hi - in_lo), 0.0f, 1.0f);
            t = std::pow(t, 1.0f / gamma);
            out_buf[idx] = clampf(out_lo + t * (out_hi - out_lo), 0.0f, 1.0f);
            break;
          }
          case ANGELO_PROCDAG_HISTOGRAM_SCAN: {
            const float pos = clampf(d->param0, 0.0f, 1.0f);
            const float contrast = clampf(d->param1, 0.0f, 0.999f);
            const float half_w = std::max(1e-4f, (1.0f - contrast) * 0.5f);
            const float lo = pos - half_w;
            const float hi = pos + half_w;
            out_buf[idx] = clampf((in_a[idx] - lo) / std::max(1e-5f, hi - lo), 0.0f, 1.0f);
            break;
          }
          case ANGELO_PROCDAG_BLEND: {
            const float a = in_a[idx];
            const float b = in_b ? in_b[idx] : 0.0f;
            const float f = clampf(d->param2, 0.0f, 1.0f);
            float res_v = b;
            switch (d->blend_mode) {
              case 1: res_v = a + b; break;
              case 2: res_v = a * b; break;
              case 3: res_v = 1.0f - (1.0f - a) * (1.0f - b); break;
              case 4: res_v = std::max(a, b); break;
              case 5: res_v = std::min(a, b); break;
              case 6: res_v = (a < 0.5f) ? (2.0f * a * b) : (1.0f - 2.0f * (1.0f - a) * (1.0f - b)); break;
              default: res_v = b; break;
            }
            out_buf[idx] = clampf(a * (1.0f - f) + res_v * f, 0.0f, 1.0f);
            break;
          }
          case ANGELO_PROCDAG_HEIGHT_TO_NORMAL: {
            const float strength = (d->param0 > 0.0f) ? d->param0 : 2.4f;
            const int32_t xp = (x + 1) % res, xm = (x + res - 1) % res;
            const int32_t yp = (y + 1) % res, ym = (y + res - 1) % res;
            const float dhx = (in_a[y * res + xp] - in_a[y * res + xm]) * strength;
            const float dhy = (in_a[yp * res + x] - in_a[ym * res + x]) * strength;
            const float inv_l = 1.0f / std::sqrt(dhx * dhx + dhy * dhy + 1.0f);
            out_buf[idx * 3 + 0] = 0.5f * (-dhx * inv_l) + 0.5f;
            out_buf[idx * 3 + 1] = 0.5f * (-dhy * inv_l) + 0.5f;
            out_buf[idx * 3 + 2] = 0.5f * inv_l + 0.5f;
            break;
          }
          case ANGELO_PROCDAG_HEIGHT_TO_AO: {
            const float strength = (d->param0 > 0.0f) ? d->param0 : 1.0f;
            const int32_t radius = std::clamp<int32_t>(int32_t(std::round(d->param1 > 0.0f ? d->param1 : 8.0f)), 1, 32);
            const float h0 = in_a[idx];
            float occ = 0.0f;
            constexpr int32_t kDirs = 8;
            for (int32_t dir = 0; dir < kDirs; ++dir) {
              const float ang = float(dir) * (2.0f * kPi / float(kDirs));
              const float dx = std::cos(ang), dy = std::sin(ang);
              float max_slope = 0.0f;
              for (int32_t step = 1; step <= radius; ++step) {
                int32_t sx = (x + int32_t(std::round(dx * float(step)))) % res;
                int32_t sy = (y + int32_t(std::round(dy * float(step)))) % res;
                if (sx < 0) sx += res;
                if (sy < 0) sy += res;
                const float dh = in_a[sy * res + sx] - h0;
                const float slope = dh / (float(step) * inv_res * 8.0f + 1e-4f);
                if (slope > max_slope) {
                  max_slope = slope;
                }
              }
              occ += max_slope / std::sqrt(1.0f + max_slope * max_slope);
            }
            out_buf[idx] = clampf(1.0f - (occ / float(kDirs)) * strength, 0.0f, 1.0f);
            break;
          }
          default:
            out_buf[idx] = in_a ? in_a[idx] : 0.0f;
            break;
        }
      }
    }
  }, 8);
  return ANGELO_GPUSIM_BACKEND_CPU;
}

}  // namespace

extern "C" {

ANGELO_GPUSIM_API void angelo_gpu_sim_backend_info_v2(AngeloGpuSimBackendInfoV2 *out)
{
  if (!out) {
    return;
  }
  std::memset(out, 0, sizeof(*out));
  out->cpu_cores = int32_t(std::max(1u, std::thread::hardware_concurrency()));
  out->recommended_backend = ANGELO_GPUSIM_BACKEND_CPU;
  std::snprintf(out->device_name, sizeof(out->device_name), "CPU C++17 (%d threads)", out->cpu_cores);

  int64_t pool_bytes = 0;
  int32_t pool_bufs = 0;

#ifdef __APPLE__
  {
    int32_t tpg = 0;
    char name[128] = {0};
    if (angelo_gpu_sim_metal_available(name, sizeof(name), &tpg)) {
      out->has_metal = 1;
      out->max_threads_per_group = tpg;
      out->recommended_backend = ANGELO_GPUSIM_BACKEND_METAL;
      std::snprintf(out->device_name, sizeof(out->device_name), "%.127s", name);
      int64_t b = 0;
      int32_t c = 0;
      angelo_gpu_sim_metal_pool_stats(&b, &c);
      pool_bytes += b;
      pool_bufs += c;
    }
  }
#endif
#ifdef ANGELO_GPUSIM_HAS_CUDA
  {
    int32_t tpg = 0;
    char name[128] = {0};
    if (angelo_gpu_sim_cuda_available(name, sizeof(name), &tpg)) {
      out->has_cuda = 1;
      if (out->recommended_backend == ANGELO_GPUSIM_BACKEND_CPU) {
        out->max_threads_per_group = tpg;
        out->recommended_backend = ANGELO_GPUSIM_BACKEND_CUDA;
        std::snprintf(out->device_name, sizeof(out->device_name), "%.127s", name);
      }
      int64_t b = 0;
      int32_t c = 0;
      angelo_gpu_sim_cuda_pool_stats(&b, &c);
      pool_bytes += b;
      pool_bufs += c;
    }
  }
#endif
  try {
    if (const AngeloGpuSimBackendVTable *hip = angelo_gpu_sim_hip_vtable()) {
      int32_t tpg = 0;
      char name[128] = {0};
      if (hip->available && hip->available(name, sizeof(name), &tpg)) {
        out->has_hip = 1;
        if (out->recommended_backend == ANGELO_GPUSIM_BACKEND_CPU) {
          out->max_threads_per_group = tpg;
          out->recommended_backend = ANGELO_GPUSIM_BACKEND_HIP;
          std::snprintf(out->device_name, sizeof(out->device_name), "%.127s", name);
        }
        if (hip->pool_stats) {
          int64_t b = 0;
          int32_t c = 0;
          hip->pool_stats(&b, &c);
          pool_bytes += b;
          pool_bufs += c;
        }
      }
    }
  }
  catch (...) {
  }
  try {
    if (const AngeloGpuSimBackendVTable *oa = angelo_gpu_sim_oneapi_vtable()) {
      int32_t tpg = 0;
      char name[128] = {0};
      if (oa->available && oa->available(name, sizeof(name), &tpg)) {
        out->has_oneapi = 1;
        if (out->recommended_backend == ANGELO_GPUSIM_BACKEND_CPU) {
          out->max_threads_per_group = tpg;
          out->recommended_backend = ANGELO_GPUSIM_BACKEND_ONEAPI;
          std::snprintf(out->device_name, sizeof(out->device_name), "%.127s", name);
        }
        if (oa->pool_stats) {
          int64_t b = 0;
          int32_t c = 0;
          oa->pool_stats(&b, &c);
          pool_bytes += b;
          pool_bufs += c;
        }
      }
    }
  }
  catch (...) {
  }
  out->pool_bytes_cached = pool_bytes;
  out->pool_buffers_cached = pool_bufs;
}

ANGELO_GPUSIM_API void angelo_gpu_sim_purge_pool(void)
{
#ifdef __APPLE__
  angelo_gpu_sim_metal_purge_pool();
#endif
#ifdef ANGELO_GPUSIM_HAS_CUDA
  angelo_gpu_sim_cuda_purge_pool();
#endif
  if (const AngeloGpuSimBackendVTable *hip = angelo_gpu_sim_hip_vtable()) {
    if (hip->purge_pool) {
      hip->purge_pool();
    }
  }
  if (const AngeloGpuSimBackendVTable *oa = angelo_gpu_sim_oneapi_vtable()) {
    if (oa->purge_pool) {
      oa->purge_pool();
    }
  }
}

ANGELO_GPUSIM_API int32_t angelo_gpu_sim_voxelize_and_geodesic_run(
    const AngeloVoxelizeGeodesicDesc *desc,
    const float *mesh_verts,
    const int32_t *mesh_tris,
    const float *bone_heads,
    const float *bone_tails,
    const float *eval_verts,
    float *out_weights,
    int32_t *out_solid_count,
    int32_t backend)
{
  if (!desc || !mesh_verts || !mesh_tris || !bone_heads || !bone_tails || !eval_verts ||
      !out_weights || desc->grid_res < 8 || desc->grid_res > 128 || desc->num_mesh_verts < 3 ||
      desc->num_mesh_tris < 1 || desc->num_bones < 1 || desc->num_bones > 256 ||
      desc->num_eval_verts < 1 || desc->num_eval_verts > 2000000 ||
      !std::isfinite(desc->voxel_size) || desc->voxel_size <= 1e-6f ||
      !std::isfinite(desc->domain_min[0]) || !std::isfinite(desc->domain_min[1]) ||
      !std::isfinite(desc->domain_min[2]))
  {
    return -1;
  }
  for (int32_t v = 0; v < desc->num_mesh_verts * 3; ++v) {
    if (!std::isfinite(mesh_verts[v])) {
      return -2;
    }
  }
  for (int32_t t = 0; t < desc->num_mesh_tris * 3; ++t) {
    if (mesh_tris[t] < 0 || mesh_tris[t] >= desc->num_mesh_verts) {
      return -2;
    }
  }

  const int32_t n = desc->grid_res;
  const int32_t n2 = n * n;
  const int32_t n3 = n2 * n;
  const float vs = desc->voxel_size;
  const float inv_vs = 1.0f / vs;
  const float span = vs * float(n);
  const float max_ray = span * 2.0f + vs;

  SimpleTriBvh bvh;
  bvh.build(mesh_verts, mesh_tris, desc->num_mesh_tris);

  /* 1. Fast 3-axis scanline interior voxelization (3*n^2 rays instead of 3*n^3 -> ~100x faster). */
  std::vector<uint8_t> votes(size_t(n3), 0);
  auto cast_scanlines = [&](int axis) {
    float dir[3] = {0.0f, 0.0f, 0.0f};
    dir[axis] = 1.0f;
    const int a1 = (axis + 1) % 3;
    const int a2 = (axis + 2) % 3;
    angelo_gpu_sim::parallel_for(n, [&](int32_t i1s, int32_t i1e) {
      std::vector<float> hits;
      hits.reserve(16);
      for (int32_t i1 = i1s; i1 < i1e; ++i1) {
        for (int32_t i2 = 0; i2 < n; ++i2) {
          float orig[3];
          orig[axis] = desc->domain_min[axis] - vs;
          orig[a1] = desc->domain_min[a1] + (float(i1) + 0.5f) * vs;
          orig[a2] = desc->domain_min[a2] + (float(i2) + 0.5f) * vs;
          bvh.collect_hits(orig, dir, max_ray, hits);
          if (hits.empty()) {
            continue;
          }
          const size_t nh = hits.size();
          size_t hi = 0;
          for (int32_t i0 = 0; i0 < n; ++i0) {
            const float t_vox = (float(i0) + 1.5f) * vs;
            while (hi < nh && hits[hi] <= t_vox) {
              ++hi;
            }
            if (((nh - hi) & 1u) != 0u) {
              int32_t c[3];
              c[axis] = i0;
              c[a1] = i1;
              c[a2] = i2;
              votes[size_t(c[2] * n2 + c[1] * n + c[0])] += 1;
            }
          }
        }
      }
    }, 2);
  };
  cast_scanlines(0);
  cast_scanlines(1);
  cast_scanlines(2);

  std::vector<uint8_t> solid(size_t(n3), 0);
  int32_t interior_count = 0;
  for (int32_t i = 0; i < n3; ++i) {
    if (votes[size_t(i)] >= 2) {
      solid[size_t(i)] = 1;
      ++interior_count;
    }
  }

  /* Fall back to surface-vertex shell marking only for non-watertight / zero-volume thin meshes;
   * marking exterior surface voxels solid on closed meshes bridges tight air gaps (e.g. fingers). */
  if (interior_count == 0) {
    for (int32_t v = 0; v < desc->num_mesh_verts; ++v) {
      const int32_t gx = int32_t(clampf((mesh_verts[v * 3 + 0] - desc->domain_min[0]) * inv_vs, 0.0f, float(n - 1)));
      const int32_t gy = int32_t(clampf((mesh_verts[v * 3 + 1] - desc->domain_min[1]) * inv_vs, 0.0f, float(n - 1)));
      const int32_t gz = int32_t(clampf((mesh_verts[v * 3 + 2] - desc->domain_min[2]) * inv_vs, 0.0f, float(n - 1)));
      solid[size_t(gz * n2 + gy * n + gx)] = 1;
    }
  }

  std::vector<int32_t> solid_indices;
  solid_indices.reserve(size_t(n3) / 4);
  for (int32_t i = 0; i < n3; ++i) {
    if (solid[i]) {
      solid_indices.push_back(i);
    }
  }
  if (out_solid_count) {
    *out_solid_count = int32_t(solid_indices.size());
  }
  if (solid_indices.empty()) {
    std::memset(out_weights, 0, size_t(desc->num_eval_verts) * size_t(desc->num_bones) * sizeof(float));
    return ANGELO_GPUSIM_BACKEND_CPU;
  }

  /* 2. Parallel AABB-culled barrier-checked bone voxel seeding (~500x fewer checks). */
  const int32_t nb = desc->num_bones;
  const float seed_rad = vs * 2.25f;
  std::vector<std::vector<int32_t>> per_bone_seeds(static_cast<size_t>(nb));
  angelo_gpu_sim::parallel_for(nb, [&](int32_t bs, int32_t be) {
    for (int32_t b = bs; b < be; ++b) {
      const float *bh = bone_heads + b * 3;
      const float *bt = bone_tails + b * 3;
      std::vector<int32_t> &seeds = per_bone_seeds[b];
      const int32_t x0 = int32_t(clampf((std::min(bh[0], bt[0]) - seed_rad - desc->domain_min[0]) * inv_vs, 0.0f, float(n - 1)));
      const int32_t x1 = int32_t(clampf((std::max(bh[0], bt[0]) + seed_rad - desc->domain_min[0]) * inv_vs, 0.0f, float(n - 1)));
      const int32_t y0 = int32_t(clampf((std::min(bh[1], bt[1]) - seed_rad - desc->domain_min[1]) * inv_vs, 0.0f, float(n - 1)));
      const int32_t y1 = int32_t(clampf((std::max(bh[1], bt[1]) + seed_rad - desc->domain_min[1]) * inv_vs, 0.0f, float(n - 1)));
      const int32_t z0 = int32_t(clampf((std::min(bh[2], bt[2]) - seed_rad - desc->domain_min[2]) * inv_vs, 0.0f, float(n - 1)));
      const int32_t z1 = int32_t(clampf((std::max(bh[2], bt[2]) + seed_rad - desc->domain_min[2]) * inv_vs, 0.0f, float(n - 1)));
      for (int32_t vz = z0; vz <= z1; ++vz) {
        const float pz = desc->domain_min[2] + (float(vz) + 0.5f) * vs;
        for (int32_t vy = y0; vy <= y1; ++vy) {
          const float py = desc->domain_min[1] + (float(vy) + 0.5f) * vs;
          for (int32_t vx = x0; vx <= x1; ++vx) {
            const int32_t vi = vz * n2 + vy * n + vx;
            if (!solid[size_t(vi)]) continue;
            const float vp[3] = {desc->domain_min[0] + (float(vx) + 0.5f) * vs, py, pz};
            float closest[3];
            const float dist = point_seg_closest(vp, bh, bt, closest);
            if (dist <= seed_rad) {
              float dir[3] = {vp[0] - closest[0], vp[1] - closest[1], vp[2] - closest[2]};
              const float dl = norm3(dir);
              bool blocked = false;
              if (dl > vs * 0.25f) {
                dir[0] /= dl;
                dir[1] /= dl;
                dir[2] /= dl;
                blocked = bvh.any_hit(closest, dir, dl * 0.95f);
              }
              if (!blocked) {
                seeds.push_back(vi);
              }
            }
          }
        }
      }
      if (seeds.empty()) {
        float best_d = kInf;
        int32_t best_vi = solid_indices[0];
        for (int32_t vi : solid_indices) {
          const int32_t vz = vi / n2, rem = vi - vz * n2, vy = rem / n, vx = rem - vy * n;
          const float vp[3] = {
              desc->domain_min[0] + (float(vx) + 0.5f) * vs,
              desc->domain_min[1] + (float(vy) + 0.5f) * vs,
              desc->domain_min[2] + (float(vz) + 0.5f) * vs,
          };
          float closest[3];
          const float dist = point_seg_closest(vp, bh, bt, closest);
          if (dist < best_d) {
            best_d = dist;
            best_vi = vi;
          }
        }
        seeds.push_back(best_vi);
      }
    }
  }, 1);

  std::vector<int32_t> seed_offsets(size_t(nb + 1), 0);
  std::vector<int32_t> flat_seeds;
  for (int32_t b = 0; b < nb; ++b) {
    seed_offsets[b] = int32_t(flat_seeds.size());
    flat_seeds.insert(flat_seeds.end(), per_bone_seeds[b].begin(), per_bone_seeds[b].end());
  }
  seed_offsets[nb] = int32_t(flat_seeds.size());

  /* 3. Run GPU / parallel-CPU geodesic voxel diffusion. */
  AngeloGeodesicVoxelDesc gdesc{};
  gdesc.grid_res = n;
  gdesc.num_bones = nb;
  gdesc.num_verts = desc->num_eval_verts;
  gdesc.num_seeds = int32_t(flat_seeds.size());
  gdesc.falloff = desc->falloff;
  gdesc.domain_min[0] = desc->domain_min[0];
  gdesc.domain_min[1] = desc->domain_min[1];
  gdesc.domain_min[2] = desc->domain_min[2];
  gdesc.voxel_size = vs;

  int32_t used = angelo_gpu_sim_geodesic_voxel_run(
      &gdesc, solid.data(), flat_seeds.data(), seed_offsets.data(), eval_verts, out_weights, backend);
  if (used <= 0) {
    return used;
  }

  /* 4. Optional HYBRID_HEAT smooth Euclidean-visibility blend (bind_mode == 1). */
  if (desc->bind_mode == 1) {
    const float alpha = clampf(desc->heat_blend > 0.0f ? desc->heat_blend : 0.35f, 0.0f, 1.0f);
    const float pwr = clampf(desc->falloff, 0.5f, 8.0f);
    angelo_gpu_sim::parallel_for(desc->num_eval_verts, [&](int32_t vs_i, int32_t ve_i) {
      std::vector<float> heat(size_t(nb), 0.0f);
      for (int32_t v = vs_i; v < ve_i; ++v) {
        const float *vp = eval_verts + v * 3;
        float hsum = 0.0f;
        for (int32_t b = 0; b < nb; ++b) {
          float closest[3];
          const float d = point_seg_closest(vp, bone_heads + b * 3, bone_tails + b * 3, closest);
          const float w = 1.0f / std::pow(d + vs * 0.5f, pwr);
          heat[b] = w;
          hsum += w;
        }
        const float inv_h = (hsum > 1e-12f) ? (1.0f / hsum) : 0.0f;
        float *row = out_weights + size_t(v) * size_t(nb);
        float tot = 0.0f;
        for (int32_t b = 0; b < nb; ++b) {
          row[b] = row[b] * (1.0f - alpha) + (heat[b] * inv_h) * alpha;
          tot += row[b];
        }
        if (tot > 1e-12f) {
          const float inv_t = 1.0f / tot;
          for (int32_t b = 0; b < nb; ++b) {
            row[b] *= inv_t;
          }
        }
      }
    }, 256);
  }
  return used;
}

ANGELO_GPUSIM_API int32_t angelo_gpu_sim_mesh_geodesic_voronoi(
    int32_t num_verts,
    const int32_t *csr_row_ptr,
    const int32_t *csr_nbrs,
    const float *csr_weights,
    int32_t num_seeds,
    const int32_t *seed_verts,
    const int32_t *seed_labels,
    int32_t *out_labels,
    float *out_dists,
    int32_t /*backend*/)
{
  if (num_verts < 1 || !csr_row_ptr || !csr_nbrs || !csr_weights || num_seeds < 1 ||
      !seed_verts || !out_labels || !out_dists)
  {
    return -1;
  }
  for (int32_t i = 0; i < num_verts; ++i) {
    out_dists[i] = kInf;
    out_labels[i] = -1;
  }
  using Node = std::pair<float, int32_t>;
  std::priority_queue<Node, std::vector<Node>, std::greater<Node>> pq;
  for (int32_t s = 0; s < num_seeds; ++s) {
    const int32_t sv = seed_verts[s];
    if (sv >= 0 && sv < num_verts) {
      out_dists[sv] = 0.0f;
      out_labels[sv] = seed_labels ? seed_labels[s] : s;
      pq.emplace(0.0f, sv);
    }
  }
  while (!pq.empty()) {
    const auto [cd, u] = pq.top();
    pq.pop();
    if (cd > out_dists[u]) {
      continue;
    }
    const int32_t lbl = out_labels[u];
    const int32_t r0 = csr_row_ptr[u];
    const int32_t r1 = csr_row_ptr[u + 1];
    for (int32_t e = r0; e < r1; ++e) {
      const int32_t nb = csr_nbrs[e];
      if (nb < 0 || nb >= num_verts) {
        continue;
      }
      const float nd = cd + std::max(1e-7f, csr_weights[e]);
      if (nd < out_dists[nb]) {
        out_dists[nb] = nd;
        out_labels[nb] = lbl;
        pq.emplace(nd, nb);
      }
    }
  }
  return ANGELO_GPUSIM_BACKEND_CPU;
}

ANGELO_GPUSIM_API int32_t angelo_gpu_sim_retopo_smooth_run(
    const AngeloRetopoSmoothDesc *desc,
    const int32_t *csr_row_ptr,
    const int32_t *csr_nbrs,
    const int32_t *color_offsets,
    const int32_t *color_verts,
    const float *normals,
    const uint8_t *fixed_mask,
    float *inout_orient,
    float *inout_pos,
    int32_t backend)
{
  if (!desc || !csr_row_ptr || !csr_nbrs || !color_offsets || !color_verts || !normals ||
      !inout_orient || (desc->mode == 1 && !inout_pos) || desc->num_verts < 1 ||
      desc->num_colors < 1 || desc->iterations < 1)
  {
    return -1;
  }
#ifdef __APPLE__
  if (backend == ANGELO_GPUSIM_BACKEND_AUTO || backend == ANGELO_GPUSIM_BACKEND_METAL) {
    if (backend == ANGELO_GPUSIM_BACKEND_METAL || desc->num_verts >= 1024) {
      int32_t rc = angelo_gpu_sim_metal_retopo_smooth(
          desc, csr_row_ptr, csr_nbrs, color_offsets, color_verts, normals, fixed_mask, inout_orient, inout_pos);
      if (rc > 0) return rc;
      if (backend == ANGELO_GPUSIM_BACKEND_METAL) return rc;
    }
  }
#endif
#ifdef ANGELO_GPUSIM_HAS_CUDA
  if (backend == ANGELO_GPUSIM_BACKEND_AUTO || backend == ANGELO_GPUSIM_BACKEND_CUDA) {
    if (backend == ANGELO_GPUSIM_BACKEND_CUDA || desc->num_verts >= 1024) {
      int32_t rc = angelo_gpu_sim_cuda_retopo_smooth(
          desc, csr_row_ptr, csr_nbrs, color_offsets, color_verts, normals, fixed_mask, inout_orient, inout_pos);
      if (rc > 0) return rc;
      if (backend == ANGELO_GPUSIM_BACKEND_CUDA) return rc;
    }
  }
#endif
  if (backend == ANGELO_GPUSIM_BACKEND_AUTO || backend == ANGELO_GPUSIM_BACKEND_HIP) {
    if (const AngeloGpuSimBackendVTable *hip = angelo_gpu_sim_hip_vtable()) {
      if (hip->retopo_smooth) {
        int32_t rc = hip->retopo_smooth(
            desc, csr_row_ptr, csr_nbrs, color_offsets, color_verts, normals, fixed_mask, inout_orient, inout_pos);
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
      if (oa->retopo_smooth) {
        int32_t rc = oa->retopo_smooth(
            desc, csr_row_ptr, csr_nbrs, color_offsets, color_verts, normals, fixed_mask, inout_orient, inout_pos);
        if (rc > 0) return rc;
        if (backend == ANGELO_GPUSIM_BACKEND_ONEAPI) return rc;
      }
    }
    else if (backend == ANGELO_GPUSIM_BACKEND_ONEAPI) {
      return -21;
    }
  }
  return retopo_smooth_cpu(
      desc, csr_row_ptr, csr_nbrs, color_offsets, color_verts, normals, fixed_mask, inout_orient, inout_pos);
}

ANGELO_GPUSIM_API int32_t angelo_gpu_sim_uv_pack_run(
    const AngeloUvPackDesc *desc,
    const float *uv_tris,
    const int32_t *island_tri_offsets,
    const int32_t *island_order,
    float *out_transforms,
    float *out_efficiency,
    int32_t backend)
{
  if (!desc || !uv_tris || !island_tri_offsets || !out_transforms || desc->num_islands < 1 ||
      desc->total_tris < 1)
  {
    return -1;
  }
#ifdef __APPLE__
  if (backend == ANGELO_GPUSIM_BACKEND_METAL) {
    int32_t rc = angelo_gpu_sim_metal_uv_pack(
        desc, uv_tris, island_tri_offsets, island_order, out_transforms, out_efficiency);
    if (rc > 0) return rc;
    return rc;
  }
  if (backend == ANGELO_GPUSIM_BACKEND_AUTO && desc->num_islands >= 16) {
    int32_t rc = angelo_gpu_sim_metal_uv_pack(
        desc, uv_tris, island_tri_offsets, island_order, out_transforms, out_efficiency);
    if (rc > 0) return rc;
  }
#endif
#ifdef ANGELO_GPUSIM_HAS_CUDA
  if (backend == ANGELO_GPUSIM_BACKEND_AUTO || backend == ANGELO_GPUSIM_BACKEND_CUDA) {
    int32_t rc = angelo_gpu_sim_cuda_uv_pack(
        desc, uv_tris, island_tri_offsets, island_order, out_transforms, out_efficiency);
    if (rc > 0) return rc;
    if (backend == ANGELO_GPUSIM_BACKEND_CUDA) return rc;
  }
#endif
  if (backend == ANGELO_GPUSIM_BACKEND_AUTO || backend == ANGELO_GPUSIM_BACKEND_HIP) {
    if (const AngeloGpuSimBackendVTable *hip = angelo_gpu_sim_hip_vtable()) {
      if (hip->uv_pack) {
        int32_t rc = hip->uv_pack(desc, uv_tris, island_tri_offsets, island_order, out_transforms, out_efficiency);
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
      if (oa->uv_pack) {
        int32_t rc = oa->uv_pack(desc, uv_tris, island_tri_offsets, island_order, out_transforms, out_efficiency);
        if (rc > 0) return rc;
        if (backend == ANGELO_GPUSIM_BACKEND_ONEAPI) return rc;
      }
    }
    else if (backend == ANGELO_GPUSIM_BACKEND_ONEAPI) {
      return -21;
    }
  }
  return uv_pack_cpu(desc, uv_tris, island_tri_offsets, island_order, out_transforms, out_efficiency);
}

ANGELO_GPUSIM_API int32_t angelo_gpu_sim_proc_dag_op(
    const AngeloProcDagOpDesc *desc,
    const float *in_a,
    const float *in_b,
    float *out_buf,
    int32_t backend)
{
  if (!desc || !out_buf || desc->resolution < 16 || desc->resolution > 4096 ||
      desc->op_kind < ANGELO_PROCDAG_NOISE || desc->op_kind > ANGELO_PROCDAG_HEIGHT_TO_AO)
  {
    return -1;
  }
  if (desc->op_kind >= ANGELO_PROCDAG_WARP && !in_a) {
    return -2;
  }
  if ((desc->op_kind == ANGELO_PROCDAG_WARP || desc->op_kind == ANGELO_PROCDAG_SLOPE_BLUR) && !in_b) {
    return -3;
  }
#ifdef __APPLE__
  if (backend == ANGELO_GPUSIM_BACKEND_AUTO || backend == ANGELO_GPUSIM_BACKEND_METAL) {
    int32_t rc = angelo_gpu_sim_metal_proc_dag(desc, in_a, in_b, out_buf);
    if (rc > 0) return rc;
    if (backend == ANGELO_GPUSIM_BACKEND_METAL) return rc;
  }
#endif
#ifdef ANGELO_GPUSIM_HAS_CUDA
  if (backend == ANGELO_GPUSIM_BACKEND_AUTO || backend == ANGELO_GPUSIM_BACKEND_CUDA) {
    int32_t rc = angelo_gpu_sim_cuda_proc_dag(desc, in_a, in_b, out_buf);
    if (rc > 0) return rc;
    if (backend == ANGELO_GPUSIM_BACKEND_CUDA) return rc;
  }
#endif
  if (backend == ANGELO_GPUSIM_BACKEND_AUTO || backend == ANGELO_GPUSIM_BACKEND_HIP) {
    if (const AngeloGpuSimBackendVTable *hip = angelo_gpu_sim_hip_vtable()) {
      if (hip->proc_dag) {
        int32_t rc = hip->proc_dag(desc, in_a, in_b, out_buf);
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
      if (oa->proc_dag) {
        int32_t rc = oa->proc_dag(desc, in_a, in_b, out_buf);
        if (rc > 0) return rc;
        if (backend == ANGELO_GPUSIM_BACKEND_ONEAPI) return rc;
      }
    }
    else if (backend == ANGELO_GPUSIM_BACKEND_ONEAPI) {
      return -21;
    }
  }
  return proc_dag_cpu(desc, in_a, in_b, out_buf);
}

}  // extern "C"
