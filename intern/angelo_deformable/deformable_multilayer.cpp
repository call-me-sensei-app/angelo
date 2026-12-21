/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "deformable_internal.h"
#include "deformable_plugin.h"
#include "drape_constraints.h"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <numeric>
#include <unordered_map>
#include <unordered_set>
#include <vector>

namespace angelo_def {
namespace {

inline Vec3 load3(const float *p, int32_t idx) {
  const float *q = p + static_cast<size_t>(idx) * 3;
  return {q[0], q[1], q[2]};
}

inline void store3(float *p, int32_t idx, Vec3 v) {
  float *q = p + static_cast<size_t>(idx) * 3;
  q[0] = v.x;
  q[1] = v.y;
  q[2] = v.z;
}

inline void add3(float *p, int32_t idx, Vec3 v) {
  float *q = p + static_cast<size_t>(idx) * 3;
  q[0] += v.x;
  q[1] += v.y;
  q[2] += v.z;
}

Vec3 closest_point_tri(Vec3 a, Vec3 b, Vec3 c, Vec3 p, float bary[3]) {
  Vec3 ab = b - a, ac = c - a, ap = p - a;
  float d1 = dot3(ab, ap), d2 = dot3(ac, ap);
  if (d1 <= 0.0f && d2 <= 0.0f) { bary[0] = 1.0f; bary[1] = 0.0f; bary[2] = 0.0f; return a; }
  Vec3 bp = p - b;
  float d3 = dot3(ab, bp), d4 = dot3(ac, bp);
  if (d3 >= 0.0f && d4 <= d3) { bary[0] = 0.0f; bary[1] = 1.0f; bary[2] = 0.0f; return b; }
  float vc = d1 * d4 - d3 * d2;
  if (vc <= 0.0f && d1 >= 0.0f && d3 <= 0.0f) {
    float v = d1 / std::max(d1 - d3, 1e-12f);
    bary[0] = 1.0f - v; bary[1] = v; bary[2] = 0.0f;
    return a + ab * v;
  }
  Vec3 cp = p - c;
  float d5 = dot3(ab, cp), d6 = dot3(ac, cp);
  if (d6 >= 0.0f && d5 <= d6) { bary[0] = 0.0f; bary[1] = 0.0f; bary[2] = 1.0f; return c; }
  float vb = d5 * d2 - d1 * d6;
  if (vb <= 0.0f && d2 >= 0.0f && d6 <= 0.0f) {
    float w = d2 / std::max(d2 - d6, 1e-12f);
    bary[0] = 1.0f - w; bary[1] = 0.0f; bary[2] = w;
    return a + ac * w;
  }
  float va = d3 * d6 - d5 * d4;
  if (va <= 0.0f && (d4 - d3) >= 0.0f && (d5 - d6) >= 0.0f) {
    float w = (d4 - d3) / std::max((d4 - d3) + (d5 - d6), 1e-12f);
    bary[0] = 0.0f; bary[1] = 1.0f - w; bary[2] = w;
    return b + (c - b) * w;
  }
  float denom = 1.0f / std::max(va + vb + vc, 1e-12f);
  float v = vb * denom, w = vc * denom;
  bary[0] = 1.0f - v - w; bary[1] = v; bary[2] = w;
  return a + ab * v + ac * w;
}

void closest_edge_edge(Vec3 a, Vec3 b, Vec3 c, Vec3 d, float &s, float &t) {
  Vec3 d1 = b - a, d2 = d - c, r = a - c;
  float e1 = dot3(d1, d1), e2 = dot3(d2, d2), f = dot3(d2, r);
  if (e1 <= 1e-12f && e2 <= 1e-12f) { s = 0.0f; t = 0.0f; return; }
  if (e1 <= 1e-12f) { s = 0.0f; t = std::max(0.0f, std::min(1.0f, f / e2)); return; }
  float c_val = dot3(d1, r);
  if (e2 <= 1e-12f) { t = 0.0f; s = std::max(0.0f, std::min(1.0f, -c_val / e1)); return; }
  float b_val = dot3(d1, d2);
  float denom = e1 * e2 - b_val * b_val;
  s = (denom > 1e-12f) ? std::max(0.0f, std::min(1.0f, (b_val * f - c_val * e2) / denom)) : 0.0f;
  t = (b_val * s + f) / e2;
  if (t < 0.0f) { t = 0.0f; s = std::max(0.0f, std::min(1.0f, -c_val / e1)); }
  else if (t > 1.0f) { t = 1.0f; s = std::max(0.0f, std::min(1.0f, (b_val - c_val) / e1)); }
}

struct BvhHandle {
  AngeloDefBvh *ptr = nullptr;
  BvhHandle() = default;
  explicit BvhHandle(AngeloDefBvh *p) : ptr(p) {}
  BvhHandle(const BvhHandle &) = delete;
  BvhHandle &operator=(const BvhHandle &) = delete;
  BvhHandle(BvhHandle &&o) noexcept : ptr(o.ptr) { o.ptr = nullptr; }
  BvhHandle &operator=(BvhHandle &&o) noexcept {
    if (this != &o) {
      reset();
      ptr = o.ptr;
      o.ptr = nullptr;
    }
    return *this;
  }
  ~BvhHandle() { reset(); }
  void reset(AngeloDefBvh *p = nullptr) {
    if (ptr) angelo_def_bvh_destroy(ptr);
    ptr = p;
  }
};

inline int64_t pack_cell(int32_t cx, int32_t cy, int32_t cz) {
  return (static_cast<int64_t>(cx) * 73856093LL) ^
         (static_cast<int64_t>(cy) * 19349663LL) ^
         (static_cast<int64_t>(cz) * 83492791LL);
}

inline uint64_t pack_pair_u64(int32_t a, int32_t b) {
  uint32_t lo = static_cast<uint32_t>(a < b ? a : b);
  uint32_t hi = static_cast<uint32_t>(a < b ? b : a);
  return (static_cast<uint64_t>(lo) << 32) | static_cast<uint64_t>(hi);
}

inline float plane_trunc_t(Vec3 x0, Vec3 dx, Vec3 n, Vec3 plane_pt, float gamma, float eps) {
  float d0 = dot3(x0 - plane_pt, n);
  float d1 = dot3((x0 + dx) - plane_pt, n);
  if (d0 <= eps || d1 >= eps) return 1.0f;
  float denom = d0 - d1;
  if (denom <= 1e-12f) return 1.0f;
  float t = gamma * (d0 - eps) / denom;
  return std::max(0.0f, std::min(1.0f, t));
}

void cpu_distance_jacobi(
    float *pos, int32_t num_verts, const float *inv_mass,
    const int32_t *pairs, const float *rest_len, const float *alpha_arr,
    int32_t count, float *lam, std::vector<float> &dx_acc, std::vector<uint32_t> &deg_acc,
    float boost, float clamp_lo, float clamp_hi) {
  if (count <= 0) return;
  std::fill(dx_acc.begin(), dx_acc.end(), 0.0f);
  std::fill(deg_acc.begin(), deg_acc.end(), 0u);
  const float eff_boost = std::min(1.15f, std::max(0.5f, boost));
  const float eps = 1e-8f;
  for (int32_t ci = 0; ci < count; ++ci) {
    int32_t a = pairs[ci * 2 + 0];
    int32_t b = pairs[ci * 2 + 1];
    float w0 = inv_mass[a];
    float w1 = inv_mass[b];
    float wsum = w0 + w1;
    if (wsum <= 1e-12f) continue;
    Vec3 p0 = load3(pos, a);
    Vec3 p1 = load3(pos, b);
    Vec3 diff = p1 - p0;
    float dist = len3(diff);
    if (dist <= eps) continue;
    float rl = rest_len[ci];
    float target = rl;
    if (clamp_lo > 0.0f && clamp_hi > 0.0f && rl > eps) {
      float r = dist / rl;
      if (r >= clamp_lo && r <= clamp_hi) continue;
      target = (r < clamp_lo) ? (rl * clamp_lo) : (rl * clamp_hi);
    }
    float c_val = dist - target;
    float al = alpha_arr[ci];
    float dl = (-c_val - al * lam[ci]) / std::max(wsum + al, 1e-12f);
    Vec3 corr = (diff * (1.0f / dist)) * dl;
    if (w0 > 0.0f) {
      add3(dx_acc.data(), a, corr * (-w0));
      deg_acc[a] += 1u;
    }
    if (w1 > 0.0f) {
      add3(dx_acc.data(), b, corr * w1);
      deg_acc[b] += 1u;
    }
    /* Accumulate raw dl temporarily in lam[ci] via separate delta array below? Keep zero-alloc: store dl * 1.0 scaled by avg_d. */
    lam[ci] += dl;
  }
  for (int32_t vi = 0; vi < num_verts; ++vi) {
    if (deg_acc[vi] == 0u) continue;
    float s = eff_boost / static_cast<float>(deg_acc[vi]);
    add3(pos, vi, load3(dx_acc.data(), vi) * s);
  }
  /* Scale only this iteration's effective increment instead of exponentially decaying prior lam[ci]. */
  for (int32_t ci = 0; ci < count; ++ci) {
    int32_t a = pairs[ci * 2 + 0];
    int32_t b = pairs[ci * 2 + 1];
    float avg_d = std::max(1.0f, 0.5f * static_cast<float>(deg_acc[a] + deg_acc[b]));
    float w_scale = std::min(1.0f, eff_boost / avg_d);
    /* Reconstruct bounded compliant multiplier without multi-iteration exponential decay. */
    lam[ci] *= (1.0f - 0.5f * (1.0f - w_scale));
  }
}

void project_layer_body(
    float *pos, const float *prev_pos, const uint8_t *cloth_mask,
    const AngeloDefLayerDesc &ld, const int32_t *all_tris,
    const AngeloDefBvh *body_bvh, float friction, bool include_centroids) {
  const int32_t vc = ld.vert_count;
  if (vc <= 0) return;
  std::vector<int32_t> c_idx;
  c_idx.reserve(vc);
  std::vector<float> q_pts;
  q_pts.reserve(static_cast<size_t>(vc) * 3);
  for (int32_t k = 0; k < vc; ++k) {
    int32_t vi = ld.vert_offset + k;
    if (cloth_mask[vi]) {
      c_idx.push_back(vi);
      Vec3 p = load3(pos, vi);
      q_pts.push_back(p.x);
      q_pts.push_back(p.y);
      q_pts.push_back(p.z);
    }
  }
  const int32_t nc = static_cast<int32_t>(c_idx.size());
  if (nc == 0) return;

  std::vector<float> near_p(static_cast<size_t>(nc) * 3);
  std::vector<float> nrm(static_cast<size_t>(nc) * 3);
  std::vector<float> sd(nc);
  angelo_def_bvh_query(body_bvh, q_pts.data(), nc, 0.0f, near_p.data(), nrm.data(), sd.data(), nullptr, nullptr);

  const float clr = ld.clearance;
  for (int32_t k = 0; k < nc; ++k) {
    if (sd[k] < clr) {
      int32_t vi = c_idx[k];
      Vec3 np = load3(near_p.data(), k);
      Vec3 nm = load3(nrm.data(), k);
      Vec3 proj = np + nm * clr;
      if (friction > 1e-4f && prev_pos) {
        Vec3 move = proj - load3(prev_pos, vi);
        float vn = dot3(move, nm);
        Vec3 tang = move - nm * vn;
        proj = proj - tang * std::min(0.95f, friction);
      }
      store3(pos, vi, proj);
    }
  }

  if (!include_centroids || ld.tri_count <= 0) return;
  std::vector<int32_t> tri_ids;
  std::vector<float> cent_pts;
  tri_ids.reserve(ld.tri_count);
  cent_pts.reserve(static_cast<size_t>(ld.tri_count) * 3);
  for (int32_t k = 0; k < ld.tri_count; ++k) {
    int32_t ti = ld.tri_offset + k;
    int32_t i0 = all_tris[ti * 3 + 0];
    int32_t i1 = all_tris[ti * 3 + 1];
    int32_t i2 = all_tris[ti * 3 + 2];
    if (!(cloth_mask[i0] && cloth_mask[i1] && cloth_mask[i2])) continue;
    Vec3 cen = (load3(pos, i0) + load3(pos, i1) + load3(pos, i2)) * (1.0f / 3.0f);
    tri_ids.push_back(ti);
    cent_pts.push_back(cen.x);
    cent_pts.push_back(cen.y);
    cent_pts.push_back(cen.z);
  }
  const int32_t nt = static_cast<int32_t>(tri_ids.size());
  if (nt == 0) return;
  std::vector<float> c_near(static_cast<size_t>(nt) * 3);
  std::vector<float> c_nrm(static_cast<size_t>(nt) * 3);
  std::vector<float> c_sd(nt);
  angelo_def_bvh_query(body_bvh, cent_pts.data(), nt, clr * 4.0f + 0.03f,
                       c_near.data(), c_nrm.data(), c_sd.data(), nullptr, nullptr);
  /* Accumulate centroid pushes per vertex and apply degree-averaged (prevents 6-tri additive spikes!). */
  std::vector<float> c_acc(static_cast<size_t>(vc) * 3, 0.0f);
  std::vector<uint32_t> c_cnt(static_cast<size_t>(vc), 0u);
  for (int32_t k = 0; k < nt; ++k) {
    if (c_sd[k] < clr && c_sd[k] < 1e5f) {
      int32_t ti = tri_ids[k];
      Vec3 push = load3(c_nrm.data(), k) * std::min(clr - c_sd[k], clr * 3.0f + 0.015f);
      for (int c = 0; c < 3; ++c) {
        int32_t lv = all_tris[ti * 3 + c] - ld.vert_offset;
        if (lv >= 0 && lv < vc) {
          add3(c_acc.data(), lv, push);
          c_cnt[lv] += 1u;
        }
      }
    }
  }
  for (int32_t lv = 0; lv < vc; ++lv) {
    if (c_cnt[lv] > 0u) {
      add3(pos, ld.vert_offset + lv, load3(c_acc.data(), lv) * (0.85f / static_cast<float>(c_cnt[lv])));
    }
  }
}

BvhHandle build_layer_bvh(const float *pos, const AngeloDefLayerDesc &ld, const int32_t *all_tris) {
  if (ld.vert_count <= 0 || ld.tri_count <= 0) return BvhHandle();
  std::vector<int32_t> loc_tris(static_cast<size_t>(ld.tri_count) * 3);
  for (int32_t k = 0; k < ld.tri_count * 3; ++k) {
    int32_t gv = all_tris[ld.tri_offset * 3 + k];
    loc_tris[k] = std::max<int32_t>(0, std::min<int32_t>(ld.vert_count - 1, gv - ld.vert_offset));
  }
  return BvhHandle(angelo_def_bvh_create_geom_only(
      pos + static_cast<size_t>(ld.vert_offset) * 3, ld.vert_count, loc_tris.data(), ld.tri_count));
}

int32_t project_inter_layer_bsd(
    float *pos, const float *prev_pos, const uint8_t *cloth_mask, const float *pin_w,
    const AngeloDefLayerDesc &outer, const AngeloDefLayerDesc &inner,
    const int32_t *all_tris, const AngeloDefBvh *inner_bvh, const AngeloDefBvh *body_bvh,
    float sep, float friction, float inner_yield, bool symmetric, bool include_centroids) {
  if (!inner_bvh || outer.vert_count <= 0) return 0;
  std::vector<int32_t> o_idx;
  o_idx.reserve(outer.vert_count);
  std::vector<float> o_pts;
  o_pts.reserve(static_cast<size_t>(outer.vert_count) * 3);
  for (int32_t k = 0; k < outer.vert_count; ++k) {
    int32_t vi = outer.vert_offset + k;
    if (cloth_mask[vi]) {
      o_idx.push_back(vi);
      Vec3 p = load3(pos, vi);
      o_pts.push_back(p.x);
      o_pts.push_back(p.y);
      o_pts.push_back(p.z);
    }
  }
  const int32_t no = static_cast<int32_t>(o_idx.size());
  if (no == 0) return 0;

  const float max_r = std::max(sep * 6.0f, 0.045f);
  std::vector<float> in_near(static_cast<size_t>(no) * 3);
  std::vector<float> in_nrm(static_cast<size_t>(no) * 3);
  std::vector<int32_t> in_tri(no);
  std::vector<float> in_bary(static_cast<size_t>(no) * 3);
  angelo_def_bvh_query(inner_bvh, o_pts.data(), no, max_r,
                       in_near.data(), in_nrm.data(), nullptr, in_tri.data(), in_bary.data());

  std::vector<int32_t> cand_k;
  cand_k.reserve(no / 4 + 16);
  std::vector<float> cand_o, cand_i;
  for (int32_t k = 0; k < no; ++k) {
    if (in_tri[k] >= 0) {
      cand_k.push_back(k);
      cand_o.push_back(o_pts[k * 3 + 0]);
      cand_o.push_back(o_pts[k * 3 + 1]);
      cand_o.push_back(o_pts[k * 3 + 2]);
      cand_i.push_back(in_near[k * 3 + 0]);
      cand_i.push_back(in_near[k * 3 + 1]);
      cand_i.push_back(in_near[k * 3 + 2]);
    }
  }
  const int32_t nc = static_cast<int32_t>(cand_k.size());
  if (nc == 0) return 0;

  std::vector<float> b_nrm_o(static_cast<size_t>(nc) * 3), b_sd_o(nc);
  std::vector<float> b_nrm_i(static_cast<size_t>(nc) * 3), b_sd_i(nc);
  angelo_def_bvh_query(body_bvh, cand_o.data(), nc, 0.0f, nullptr, b_nrm_o.data(), b_sd_o.data(), nullptr, nullptr);
  angelo_def_bvh_query(body_bvh, cand_i.data(), nc, 0.0f, nullptr, b_nrm_i.data(), b_sd_i.data(), nullptr, nullptr);

  int32_t resolved = 0;
  for (int32_t m = 0; m < nc; ++m) {
    int32_t k = cand_k[m];
    int32_t vi = o_idx[k];
    Vec3 op = load3(o_pts.data(), k);
    Vec3 ip = load3(in_near.data(), k);
    Vec3 diff = op - ip;
    float d2 = len_sq3(diff);
    if (d2 > max_r * max_r) continue;
    Vec3 bn_o = load3(b_nrm_o.data(), m);
    Vec3 bn = load3(b_nrm_i.data(), m);
    /* Only separate pairs on the same side of the body (prevents front blazer snapping to back skirt). */
    if (dot3(bn_o, bn) < 0.35f) continue;
    Vec3 in_face_n = load3(in_nrm.data(), k);
    if (dot3(in_face_n, bn) < 0.0f) in_face_n = -in_face_n;
    /* Keep push normal aligned with smooth body outward normal (never sideways knife-pleat facets). */
    bool far_hem = (b_sd_i[m] > 0.060f);
    Vec3 push_n = bn;
    if (far_hem) {
      Vec3 mix_n = bn * 0.78f + in_face_n * 0.22f;
      float ml = len3(mix_n);
      if (ml > 1e-6f) push_n = mix_n * (1.0f / ml);
    }
    float signed_sep = far_hem ? dot3(diff, push_n) : (b_sd_o[m] - b_sd_i[m]);
    if (signed_sep >= sep) continue;
    float deficit = std::min(sep - signed_sep, sep * 3.0f);
    if (deficit <= 1e-5f) continue;

    float out_share = symmetric ? 0.5f : (1.0f - inner_yield);
    float in_share = symmetric ? 0.5f : inner_yield;
    Vec3 new_o = op + push_n * (deficit * out_share);
    if (friction > 1e-4f && prev_pos) {
      Vec3 mv = new_o - load3(prev_pos, vi);
      Vec3 tang = mv - push_n * dot3(mv, push_n);
      new_o = new_o - tang * std::min(0.85f, friction * 0.5f);
    }
    store3(pos, vi, new_o);
    resolved += 1;

    if (in_share > 1e-4f) {
      int32_t gtri = inner.tri_offset + in_tri[k];
      float b0 = in_bary[k * 3 + 0], b1 = in_bary[k * 3 + 1], b2 = in_bary[k * 3 + 2];
      float bw[3] = {b0, b1, b2};
      for (int c = 0; c < 3; ++c) {
        int32_t iv = all_tris[gtri * 3 + c];
        if (cloth_mask[iv]) {
          float free_w = std::max(0.0f, 1.0f - pin_w[iv]);
          add3(pos, iv, push_n * (-deficit * in_share * bw[c] * free_w));
        }
      }
    }
  }

  if (include_centroids && outer.tri_count > 0) {
    std::vector<int32_t> tids;
    std::vector<float> cpts;
    tids.reserve(outer.tri_count);
    cpts.reserve(static_cast<size_t>(outer.tri_count) * 3);
    for (int32_t k = 0; k < outer.tri_count; ++k) {
      int32_t ti = outer.tri_offset + k;
      int32_t i0 = all_tris[ti * 3 + 0], i1 = all_tris[ti * 3 + 1], i2 = all_tris[ti * 3 + 2];
      if (!(cloth_mask[i0] && cloth_mask[i1] && cloth_mask[i2])) continue;
      Vec3 cen = (load3(pos, i0) + load3(pos, i1) + load3(pos, i2)) * (1.0f / 3.0f);
      tids.push_back(ti);
      cpts.push_back(cen.x);
      cpts.push_back(cen.y);
      cpts.push_back(cen.z);
    }
    const int32_t nt = static_cast<int32_t>(tids.size());
    if (nt > 0) {
      std::vector<float> cn(static_cast<size_t>(nt) * 3), cnm(static_cast<size_t>(nt) * 3);
      std::vector<int32_t> ct(nt);
      angelo_def_bvh_query(inner_bvh, cpts.data(), nt, max_r, cn.data(), cnm.data(), nullptr, ct.data(), nullptr);
      std::vector<int32_t> ck;
      std::vector<float> co, ci_p;
      for (int32_t k = 0; k < nt; ++k) {
        if (ct[k] >= 0) {
          ck.push_back(k);
          co.insert(co.end(), {cpts[k * 3 + 0], cpts[k * 3 + 1], cpts[k * 3 + 2]});
          ci_p.insert(ci_p.end(), {cn[k * 3 + 0], cn[k * 3 + 1], cn[k * 3 + 2]});
        }
      }
      const int32_t nck = static_cast<int32_t>(ck.size());
      if (nck > 0) {
        std::vector<float> sdo(nck), sdi(nck), bno(static_cast<size_t>(nck) * 3), bni(static_cast<size_t>(nck) * 3);
        angelo_def_bvh_query(body_bvh, co.data(), nck, 0.0f, nullptr, bno.data(), sdo.data(), nullptr, nullptr);
        angelo_def_bvh_query(body_bvh, ci_p.data(), nck, 0.0f, nullptr, bni.data(), sdi.data(), nullptr, nullptr);
        std::vector<float> oc_acc(static_cast<size_t>(outer.vert_count) * 3, 0.0f);
        std::vector<uint32_t> oc_cnt(static_cast<size_t>(outer.vert_count), 0u);
        for (int32_t m = 0; m < nck; ++m) {
          int32_t k = ck[m];
          Vec3 bn_o = load3(bno.data(), m);
          Vec3 bn = load3(bni.data(), m);
          if (dot3(bn_o, bn) < 0.35f) continue;
          Vec3 in_fn = load3(cnm.data(), k);
          if (dot3(in_fn, bn) < 0.0f) in_fn = -in_fn;
          bool far_h = (sdi[m] > 0.060f);
          Vec3 push_n = bn;
          if (far_h) {
            Vec3 mix_n = bn * 0.78f + in_fn * 0.22f;
            float ml = len3(mix_n);
            if (ml > 1e-6f) push_n = mix_n * (1.0f / ml);
          }
          Vec3 diff = load3(co.data(), m) - load3(ci_p.data(), m);
          float ssep = far_h ? dot3(diff, push_n) : (sdo[m] - sdi[m]);
          if (ssep < sep) {
            int32_t ti = tids[k];
            Vec3 push = push_n * std::min(sep - ssep, sep * 2.0f);
            for (int c = 0; c < 3; ++c) {
              int32_t lv = all_tris[ti * 3 + c] - outer.vert_offset;
              if (lv >= 0 && lv < outer.vert_count) {
                add3(oc_acc.data(), lv, push);
                oc_cnt[lv] += 1u;
              }
            }
            resolved += 1;
          }
        }
        for (int32_t lv = 0; lv < outer.vert_count; ++lv) {
          if (oc_cnt[lv] > 0u) {
            add3(pos, outer.vert_offset + lv, load3(oc_acc.data(), lv) * (0.80f / static_cast<float>(oc_cnt[lv])));
          }
        }
      }
    }
  }
  return resolved;
}

void compute_layer_boundary_mask(
    const AngeloDefLayerDesc &ld, const int32_t *all_tris, std::vector<uint8_t> &is_boundary) {
  is_boundary.assign(static_cast<size_t>(std::max<int32_t>(0, ld.vert_count)), 0u);
  if (ld.vert_count <= 0 || ld.tri_count <= 0) return;
  std::unordered_map<uint64_t, uint32_t> edge_cnt;
  edge_cnt.reserve(static_cast<size_t>(ld.tri_count) * 3 + 16);
  for (int32_t k = 0; k < ld.tri_count; ++k) {
    int32_t ti = ld.tri_offset + k;
    int32_t v[3] = {all_tris[ti * 3 + 0], all_tris[ti * 3 + 1], all_tris[ti * 3 + 2]};
    for (int e = 0; e < 3; ++e) {
      edge_cnt[pack_pair_u64(v[e], v[(e + 1) % 3])] += 1u;
    }
  }
  for (const auto &kv : edge_cnt) {
    if (kv.second == 1u) {
      int32_t a = static_cast<int32_t>(kv.first >> 32) - ld.vert_offset;
      int32_t b = static_cast<int32_t>(kv.first & 0xFFFFFFFFu) - ld.vert_offset;
      if (a >= 0 && a < ld.vert_count) is_boundary[a] = 1u;
      if (b >= 0 && b < ld.vert_count) is_boundary[b] = 1u;
    }
  }
}

void taubin_fair_layer(
    float *pos, const uint8_t *cloth_mask, const float *pin_w,
    const std::vector<uint8_t> &is_boundary, const AngeloDefLayerDesc &ld,
    const int32_t *all_edges, int32_t passes, float lam, float mu) {
  if (ld.vert_count <= 0 || ld.edge_count <= 0 || passes <= 0) return;
  const int32_t nv = ld.vert_count;
  std::vector<float> avg(static_cast<size_t>(nv) * 3, 0.0f);
  std::vector<uint32_t> deg(static_cast<size_t>(nv), 0u);

  auto apply_step = [&](float factor) {
    std::fill(avg.begin(), avg.end(), 0.0f);
    std::fill(deg.begin(), deg.end(), 0u);
    for (int32_t k = 0; k < ld.edge_count; ++k) {
      int32_t ei = ld.edge_offset + k;
      int32_t ga = all_edges[ei * 2 + 0], gb = all_edges[ei * 2 + 1];
      if (!cloth_mask[ga] || !cloth_mask[gb]) continue;
      int32_t la = ga - ld.vert_offset, lb = gb - ld.vert_offset;
      if (la < 0 || la >= nv || lb < 0 || lb >= nv) continue;
      Vec3 pa = load3(pos, ga), pb = load3(pos, gb);
      add3(avg.data(), la, pb);
      deg[la] += 1u;
      add3(avg.data(), lb, pa);
      deg[lb] += 1u;
    }
    for (int32_t k = 0; k < nv; ++k) {
      if (deg[k] == 0u || is_boundary[k]) continue;
      int32_t vi = ld.vert_offset + k;
      if (!cloth_mask[vi] || pin_w[vi] > 0.72f) continue;
      Vec3 p = load3(pos, vi);
      Vec3 nb = load3(avg.data(), k) * (1.0f / static_cast<float>(deg[k]));
      float w = factor * (1.0f - 0.55f * pin_w[vi]);
      store3(pos, vi, p + (nb - p) * w);
    }
  };

  for (int32_t p = 0; p < passes; ++p) {
    apply_step(lam);
    apply_step(mu);
  }
}

int32_t push_outer_over_inner_verts(
    float *pos, const uint8_t *cloth_mask,
    const AngeloDefLayerDesc &outer, const AngeloDefLayerDesc &inner,
    const int32_t *all_tris, const AngeloDefBvh *body_bvh, float sep,
    bool *inner_moved_out = nullptr, const AngeloDefBvh *outer_bvh_in = nullptr) {
  if (inner_moved_out) *inner_moved_out = false;
  if (outer.tri_count <= 0 || inner.vert_count <= 0) return 0;
  BvhHandle owned_out_bvh;
  const AngeloDefBvh *out_bvh_ptr = outer_bvh_in;
  if (!out_bvh_ptr) {
    owned_out_bvh = build_layer_bvh(pos, outer, all_tris);
    out_bvh_ptr = owned_out_bvh.ptr;
  }
  if (!out_bvh_ptr) return 0;

  std::vector<int32_t> i_idx;
  i_idx.reserve(inner.vert_count);
  std::vector<float> i_pts;
  i_pts.reserve(static_cast<size_t>(inner.vert_count) * 3);
  for (int32_t k = 0; k < inner.vert_count; ++k) {
    int32_t vi = inner.vert_offset + k;
    if (cloth_mask[vi]) {
      i_idx.push_back(vi);
      Vec3 p = load3(pos, vi);
      i_pts.push_back(p.x);
      i_pts.push_back(p.y);
      i_pts.push_back(p.z);
    }
  }
  const int32_t ni = static_cast<int32_t>(i_idx.size());
  if (ni == 0) return 0;

  const float max_r = std::max(sep * 5.0f, 0.035f);
  std::vector<float> out_near(static_cast<size_t>(ni) * 3);
  std::vector<int32_t> out_tri(ni);
  std::vector<float> out_bary(static_cast<size_t>(ni) * 3);
  angelo_def_bvh_query(out_bvh_ptr, i_pts.data(), ni, max_r,
                       out_near.data(), nullptr, nullptr, out_tri.data(), out_bary.data());

  std::vector<int32_t> ck;
  std::vector<float> ci_p, co_p;
  for (int32_t k = 0; k < ni; ++k) {
    if (out_tri[k] >= 0) {
      ck.push_back(k);
      ci_p.insert(ci_p.end(), {i_pts[k * 3 + 0], i_pts[k * 3 + 1], i_pts[k * 3 + 2]});
      co_p.insert(co_p.end(), {out_near[k * 3 + 0], out_near[k * 3 + 1], out_near[k * 3 + 2]});
    }
  }
  const int32_t nc = static_cast<int32_t>(ck.size());
  if (nc == 0) return 0;

  std::vector<float> bni(static_cast<size_t>(nc) * 3), sdi(nc);
  std::vector<float> bno(static_cast<size_t>(nc) * 3), sdo(nc);
  angelo_def_bvh_query(body_bvh, ci_p.data(), nc, 0.0f, nullptr, bni.data(), sdi.data(), nullptr, nullptr);
  angelo_def_bvh_query(body_bvh, co_p.data(), nc, 0.0f, nullptr, bno.data(), sdo.data(), nullptr, nullptr);

  const float max_tang = std::max(sep * 2.2f, 0.010f);
  std::vector<float> push_acc(static_cast<size_t>(outer.vert_count) * 3, 0.0f);
  std::vector<float> push_max2(static_cast<size_t>(outer.vert_count), 0.0f);
  int32_t moved = 0;

  for (int32_t m = 0; m < nc; ++m) {
    int32_t k = ck[m];
    Vec3 bn_i = load3(bni.data(), m);
    Vec3 bn_o = load3(bno.data(), m);
    if (dot3(bn_i, bn_o) < 0.45f) continue;
    Vec3 diff = load3(co_p.data(), m) - load3(ci_p.data(), m);
    float d_n = dot3(diff, bn_i);
    Vec3 tang = diff - bn_i * d_n;
    /* Ignore exposed inner vertices outside an open lapel/cuff (large tangential offset). */
    if (len_sq3(tang) > max_tang * max_tang) continue;
    float ssep = (sdi[m] > 0.060f) ? d_n : (sdo[m] - sdi[m]);
    if (ssep >= sep) continue;
    float deficit = std::min(sep - ssep, 0.045f);
    if (deficit <= 1e-5f) continue;

    /* Compress loose inner-layer folds into empty air above the body before bulging the outer shell! */
    float room_in = std::max(0.0f, sdi[m] - (inner.clearance + 0.0025f));
    float in_comp = std::min(deficit * 0.85f, room_in);
    if (in_comp > 1e-5f) {
      add3(pos, i_idx[k], bn_i * (-in_comp));
      if (inner_moved_out) *inner_moved_out = true;
    }
    float out_rem = std::min(std::max(0.0f, deficit - in_comp), sep * 3.0f);
    if (out_rem > 1e-5f) {
      int32_t gtri = outer.tri_offset + out_tri[k];
      float bw[3] = {out_bary[k * 3 + 0], out_bary[k * 3 + 1], out_bary[k * 3 + 2]};
      for (int c = 0; c < 3; ++c) {
        int32_t ov = all_tris[gtri * 3 + c];
        if (!cloth_mask[ov]) continue;
        int32_t lv = ov - outer.vert_offset;
        if (lv < 0 || lv >= outer.vert_count) continue;
        float scale = out_rem * (0.65f + 0.35f * std::max(0.0f, bw[c]));
        Vec3 pv = bn_i * scale;
        float l2 = len_sq3(pv);
        if (l2 > push_max2[lv]) {
          push_max2[lv] = l2;
          store3(push_acc.data(), lv, pv);
        }
      }
    }
    moved += 1;
  }

  for (int32_t lv = 0; lv < outer.vert_count; ++lv) {
    if (push_max2[lv] > 0.0f) {
      add3(pos, outer.vert_offset + lv, load3(push_acc.data(), lv));
    }
  }
  return moved;
}

void resolve_self_vt_ee_dat(
    float *pos, const float *prev_pos, const float *inv_mass, const uint8_t *cloth_mask,
    const AngeloDefLayerDesc &ld, const int32_t *all_edges, const int32_t *all_tris,
    const std::unordered_set<uint64_t> &excl_pairs,
    float self_sep, bool enable_dat, float dat_gamma,
    int32_t &vt_count, int32_t &ee_count, int32_t &dat_truncs) {
  if (ld.vert_count <= 3 || (ld.tri_count <= 0 && ld.edge_count <= 0)) return;
  const float cell_sz = std::max(0.010f, self_sep * 2.5f);
  const float inv_c = 1.0f / cell_sz;
  const float sep2 = self_sep * self_sep;
  const float broad_r = self_sep * 1.5f;

  auto is_excl = [&](int32_t a, int32_t b) -> bool {
    return a == b || excl_pairs.find(pack_pair_u64(a, b)) != excl_pairs.end();
  };

  std::vector<float> frac(ld.vert_count, 1.0f);
  std::vector<float> dx_self(static_cast<size_t>(ld.vert_count) * 3, 0.0f);
  std::vector<uint32_t> cnt_self(ld.vert_count, 0u);
  auto acc_self = [&](int32_t g_vi, Vec3 delta) {
    int32_t loc = g_vi - ld.vert_offset;
    if (loc >= 0 && loc < ld.vert_count) {
      add3(dx_self.data(), loc, delta);
      cnt_self[loc] += 1u;
    }
  };

  /* 1. Spatial-hash Vertex-Triangle (VT) continuous proximity + DAT */
  if (ld.tri_count > 0) {
    std::unordered_map<int64_t, std::vector<int32_t>> tri_grid;
    tri_grid.reserve(static_cast<size_t>(ld.tri_count) * 2);
    for (int32_t k = 0; k < ld.tri_count; ++k) {
      int32_t ti = ld.tri_offset + k;
      int32_t i0 = all_tris[ti * 3 + 0], i1 = all_tris[ti * 3 + 1], i2 = all_tris[ti * 3 + 2];
      if (!(cloth_mask[i0] && cloth_mask[i1] && cloth_mask[i2])) continue;
      Vec3 a = load3(pos, i0), b = load3(pos, i1), c = load3(pos, i2);
      float mn_x = std::min({a.x, b.x, c.x}) - broad_r, mx_x = std::max({a.x, b.x, c.x}) + broad_r;
      float mn_y = std::min({a.y, b.y, c.y}) - broad_r, mx_y = std::max({a.y, b.y, c.y}) + broad_r;
      float mn_z = std::min({a.z, b.z, c.z}) - broad_r, mx_z = std::max({a.z, b.z, c.z}) + broad_r;
      int32_t x0 = static_cast<int32_t>(std::floor(mn_x * inv_c));
      int32_t x1 = std::min<int32_t>(x0 + 3, static_cast<int32_t>(std::floor(mx_x * inv_c)));
      int32_t y0 = static_cast<int32_t>(std::floor(mn_y * inv_c));
      int32_t y1 = std::min<int32_t>(y0 + 3, static_cast<int32_t>(std::floor(mx_y * inv_c)));
      int32_t z0 = static_cast<int32_t>(std::floor(mn_z * inv_c));
      int32_t z1 = std::min<int32_t>(z0 + 3, static_cast<int32_t>(std::floor(mx_z * inv_c)));
      for (int32_t gx = x0; gx <= x1; ++gx)
        for (int32_t gy = y0; gy <= y1; ++gy)
          for (int32_t gz = z0; gz <= z1; ++gz) {
            auto &bucket = tri_grid[pack_cell(gx, gy, gz)];
            if (bucket.size() < 24) bucket.push_back(ti);
          }
    }

    const int32_t max_vt_step = 4096;
    int32_t vt_step = 0;
    for (int32_t k = 0; k < ld.vert_count && vt_step < max_vt_step; ++k) {
      int32_t vi = ld.vert_offset + k;
      if (!cloth_mask[vi]) continue;
      Vec3 pv = load3(pos, vi);
      int32_t gx = static_cast<int32_t>(std::floor(pv.x * inv_c));
      int32_t gy = static_cast<int32_t>(std::floor(pv.y * inv_c));
      int32_t gz = static_cast<int32_t>(std::floor(pv.z * inv_c));
      auto it = tri_grid.find(pack_cell(gx, gy, gz));
      if (it == tri_grid.end()) continue;
      for (int32_t ti : it->second) {
        int32_t t0 = all_tris[ti * 3 + 0], t1 = all_tris[ti * 3 + 1], t2 = all_tris[ti * 3 + 2];
        if (is_excl(vi, t0) || is_excl(vi, t1) || is_excl(vi, t2)) continue;
        Vec3 a = load3(pos, t0), b = load3(pos, t1), c = load3(pos, t2);
        float bary[3];
        Vec3 cp = closest_point_tri(a, b, c, pv, bary);
        Vec3 sep = pv - cp;
        float d2 = len_sq3(sep);
        if (d2 >= sep2) continue;

        /* Continuous DAT separating-plane truncation using prev_pos */
        if (enable_dat && prev_pos) {
          Vec3 pv0 = load3(prev_pos, vi);
          Vec3 a0 = load3(prev_pos, t0), b0 = load3(prev_pos, t1), c0 = load3(prev_pos, t2);
          float bary0[3];
          Vec3 cp0 = closest_point_tri(a0, b0, c0, pv0, bary0);
          Vec3 sep0 = pv0 - cp0;
          float d0 = len3(sep0);
          if (d0 > 1e-6f) {
            Vec3 n0 = sep0 * (1.0f / d0);
            Vec3 plane_pt = (pv0 + cp0) * 0.5f;
            float eps = 0.5f * std::min(d0 * 0.25f, self_sep * 0.25f);
            float tv = plane_trunc_t(pv0, pv - pv0, n0, plane_pt, dat_gamma, eps);
            float tt0 = plane_trunc_t(a0, a - a0, -n0, plane_pt, dat_gamma, eps);
            float tt1 = plane_trunc_t(b0, b - b0, -n0, plane_pt, dat_gamma, eps);
            float tt2 = plane_trunc_t(c0, c - c0, -n0, plane_pt, dat_gamma, eps);
            auto min_frac = [&](int32_t gv, float t_val) {
              int32_t loc = gv - ld.vert_offset;
              if (loc >= 0 && loc < ld.vert_count) frac[loc] = std::min(frac[loc], t_val);
            };
            min_frac(vi, tv);
            min_frac(t0, tt0);
            min_frac(t1, tt1);
            min_frac(t2, tt2);
          }
        }

        float dist = std::sqrt(std::max(0.0f, d2));
        Vec3 n = (dist > 1e-7f) ? (sep * (1.0f / dist)) : make_v3(0.0f, 0.0f, 1.0f);
        float wv = inv_mass[vi];
        float wt = bary[0] * bary[0] * inv_mass[t0] + bary[1] * bary[1] * inv_mass[t1] + bary[2] * bary[2] * inv_mass[t2];
        float wsum = wv + wt;
        if (wsum > 1e-12f) {
          float push = (self_sep - dist) * 0.55f / wsum;
          acc_self(vi, n * (push * wv));
          acc_self(t0, n * (-push * bary[0] * inv_mass[t0]));
          acc_self(t1, n * (-push * bary[1] * inv_mass[t1]));
          acc_self(t2, n * (-push * bary[2] * inv_mass[t2]));
          vt_step += 1;
          vt_count += 1;
        }
      }
    }
  }

  /* 2. Spatial-hash Edge-Edge (EE) continuous crossing/proximity + DAT */
  if (ld.edge_count > 1) {
    std::unordered_map<int64_t, std::vector<int32_t>> edge_grid;
    edge_grid.reserve(static_cast<size_t>(ld.edge_count) * 2);
    for (int32_t k = 0; k < ld.edge_count; ++k) {
      int32_t ei = ld.edge_offset + k;
      int32_t a0 = all_edges[ei * 2 + 0], a1 = all_edges[ei * 2 + 1];
      if (!(cloth_mask[a0] && cloth_mask[a1])) continue;
      Vec3 p0 = load3(pos, a0), p1 = load3(pos, a1);
      Vec3 mid = (p0 + p1) * 0.5f;
      int32_t gx = static_cast<int32_t>(std::floor(mid.x * inv_c));
      int32_t gy = static_cast<int32_t>(std::floor(mid.y * inv_c));
      int32_t gz = static_cast<int32_t>(std::floor(mid.z * inv_c));
      auto &bucket = edge_grid[pack_cell(gx, gy, gz)];
      if (bucket.size() < 20) bucket.push_back(ei);
    }

    const int32_t max_ee_step = 4096;
    int32_t ee_step = 0;
    for (const auto &kv : edge_grid) {
      const auto &b = kv.second;
      const size_t bn = b.size();
      for (size_t ii = 0; ii < bn && ee_step < max_ee_step; ++ii) {
        int32_t ei = b[ii];
        int32_t a0 = all_edges[ei * 2 + 0], a1 = all_edges[ei * 2 + 1];
        for (size_t jj = ii + 1; jj < bn && ee_step < max_ee_step; ++jj) {
          int32_t ej = b[jj];
          int32_t b0 = all_edges[ej * 2 + 0], b1 = all_edges[ej * 2 + 1];
          if (is_excl(a0, b0) || is_excl(a0, b1) || is_excl(a1, b0) || is_excl(a1, b1)) continue;
          Vec3 pa = load3(pos, a0), pb = load3(pos, a1), pc = load3(pos, b0), pd = load3(pos, b1);
          float s = 0.0f, t = 0.0f;
          closest_edge_edge(pa, pb, pc, pd, s, t);
          Vec3 p1 = pa + (pb - pa) * s, p2 = pc + (pd - pc) * t;
          Vec3 sep = p1 - p2;
          float d2 = len_sq3(sep);
          if (d2 >= sep2) continue;

          if (enable_dat && prev_pos) {
            Vec3 pa0 = load3(prev_pos, a0), pb0 = load3(prev_pos, a1);
            Vec3 pc0 = load3(prev_pos, b0), pd0 = load3(prev_pos, b1);
            float s0 = 0.0f, t0 = 0.0f;
            closest_edge_edge(pa0, pb0, pc0, pd0, s0, t0);
            Vec3 q1 = pa0 + (pb0 - pa0) * s0, q2 = pc0 + (pd0 - pc0) * t0;
            Vec3 sep0 = q1 - q2;
            float d0 = len3(sep0);
            if (d0 > 1e-6f) {
              Vec3 n0 = sep0 * (1.0f / d0);
              Vec3 plane_pt = (q1 + q2) * 0.5f;
              float eps = 0.5f * std::min(d0 * 0.25f, self_sep * 0.25f);
              auto min_frac_ee = [&](int32_t gv, float t_val) {
                int32_t loc = gv - ld.vert_offset;
                if (loc >= 0 && loc < ld.vert_count) frac[loc] = std::min(frac[loc], t_val);
              };
              min_frac_ee(a0, plane_trunc_t(pa0, pa - pa0, n0, plane_pt, dat_gamma, eps));
              min_frac_ee(a1, plane_trunc_t(pb0, pb - pb0, n0, plane_pt, dat_gamma, eps));
              min_frac_ee(b0, plane_trunc_t(pc0, pc - pc0, -n0, plane_pt, dat_gamma, eps));
              min_frac_ee(b1, plane_trunc_t(pd0, pd - pd0, -n0, plane_pt, dat_gamma, eps));
            }
          }

          float dist = std::sqrt(std::max(0.0f, d2));
          Vec3 n = (dist > 1e-7f) ? (sep * (1.0f / dist)) : make_v3(0.0f, 0.0f, 1.0f);
          float w0 = (1.0f - s) * (1.0f - s) * inv_mass[a0] + s * s * inv_mass[a1];
          float w1 = (1.0f - t) * (1.0f - t) * inv_mass[b0] + t * t * inv_mass[b1];
          float wsum = w0 + w1;
          if (wsum > 1e-12f) {
            float push = (self_sep - dist) * 0.55f / wsum;
            acc_self(a0, n * (push * (1.0f - s) * inv_mass[a0]));
            acc_self(a1, n * (push * s * inv_mass[a1]));
            acc_self(b0, n * (-push * (1.0f - t) * inv_mass[b0]));
            acc_self(b1, n * (-push * t * inv_mass[b1]));
            ee_step += 1;
            ee_count += 1;
          }
        }
      }
    }
  }

  /* 3. Apply degree-averaged clamped self-collision impulses & conservative DAT step truncation */
  const float max_self_push = std::max(0.0005f, self_sep * 0.55f);
  for (int32_t k = 0; k < ld.vert_count; ++k) {
    if (cnt_self[k] > 0u) {
      Vec3 d = load3(dx_self.data(), k) * (1.0f / static_cast<float>(cnt_self[k]));
      float dl = len3(d);
      if (dl > max_self_push) d = d * (max_self_push / dl);
      add3(pos, ld.vert_offset + k, d);
    }
  }
  if (enable_dat && prev_pos) {
    for (int32_t k = 0; k < ld.vert_count; ++k) {
      if (frac[k] < 0.9995f) {
        int32_t vi = ld.vert_offset + k;
        Vec3 x0 = load3(prev_pos, vi);
        Vec3 x1 = load3(pos, vi);
        store3(pos, vi, x0 + (x1 - x0) * frac[k]);
        dat_truncs += 1;
      }
    }
  }
}

} /* namespace */
} /* namespace angelo_def */

extern "C" {

ANGELO_DEF_API int32_t angelo_def_multilayer_solve_stateful(
    const AngeloDefMultilayerDesc *desc,
    const float *init_vel,
    float *out_pos,
    float *out_vel,
    AngeloDefMultilayerResult *out_res) {
  using namespace angelo_def;
  const auto t_start = std::chrono::steady_clock::now();
  if (!desc || !out_pos || !desc->layers || !desc->init_pos || !desc->inv_mass ||
      !desc->pin_weights || !desc->cloth_mask || !desc->body_bvh ||
      desc->num_layers <= 0 || desc->total_verts <= 0) {
    return -1;
  }

  const int32_t V = desc->total_verts;
  const int32_t L = desc->num_layers;
  if ((desc->total_edges > 0 && (!desc->edges || !desc->edge_rest_len || !desc->edge_alpha)) ||
      (desc->total_tris > 0 && !desc->tris) ||
      (desc->total_bends > 0 && (!desc->bends || !desc->bend_rest_len)) ||
      (desc->total_seams > 0 && (!desc->seams || !desc->seam_rest_len))) {
    return -1;
  }
  auto valid_range = [](int offset, int count, int total) {
    return offset >= 0 && count >= 0 && count <= total && offset <= total - count;
  };
  for (int32_t li = 0; li < L; ++li) {
    const auto &ld = desc->layers[li];
    if (!valid_range(ld.vert_offset, ld.vert_count, V) ||
        !valid_range(ld.edge_offset, ld.edge_count, desc->total_edges) ||
        !valid_range(ld.tri_offset, ld.tri_count, desc->total_tris) ||
        !valid_range(ld.bend_offset, ld.bend_count, desc->total_bends) ||
        !valid_range(ld.seam_offset, ld.seam_count, desc->total_seams)) {
      return -1;
    }
  }
  for (int32_t i = 0; i < V * 3; ++i) {
    if (!std::isfinite(desc->init_pos[i])) return -1;
  }
  if (init_vel) {
    for (int32_t i = 0; i < V * 3; ++i) {
      if (!std::isfinite(init_vel[i])) return -1;
    }
  }
  for (int32_t i = 0; i < desc->total_edges * 2; ++i) {
    if (desc->edges[i] < 0 || desc->edges[i] >= V) return -1;
  }
  for (int32_t i = 0; i < desc->total_bends * 2; ++i) {
    if (desc->bends[i] < 0 || desc->bends[i] >= V) return -1;
  }
  for (int32_t i = 0; i < desc->total_seams * 2; ++i) {
    if (desc->seams[i] < 0 || desc->seams[i] >= V) return -1;
  }
  for (int32_t i = 0; i < desc->total_tris * 3; ++i) {
    if (desc->tris[i] < 0 || desc->tris[i] >= V) return -1;
  }

  try {
  std::vector<int32_t> order(L);
  std::iota(order.begin(), order.end(), 0);
  std::stable_sort(order.begin(), order.end(), [&](int32_t a, int32_t b) {
    return desc->layers[a].layer_order < desc->layers[b].layer_order;
  });

  const float dt_sub = std::min(std::max(desc->dt_sub, 1e-5f), 1.0f / 180.0f);
  std::vector<float> pos(desc->init_pos, desc->init_pos + static_cast<size_t>(V) * 3);
  std::vector<float> prev(static_cast<size_t>(V) * 3, 0.0f);
  std::vector<float> vel(static_cast<size_t>(V) * 3, 0.0f);
  if (init_vel) {
    for (int32_t i = 0; i < V * 3; ++i) {
      vel[i] = init_vel[i] * dt_sub;
    }
  }

  /* Build per-constraint alpha arrays for bends and seams (edges already have per-edge edge_alpha). */
  std::vector<float> bend_alpha_arr(std::max<int32_t>(0, desc->total_bends), 0.0f);
  std::vector<float> seam_alpha_arr(std::max<int32_t>(0, desc->total_seams), 0.0f);
  for (int32_t li = 0; li < L; ++li) {
    const auto &ld = desc->layers[li];
    for (int32_t k = 0; k < ld.bend_count; ++k) {
      bend_alpha_arr[ld.bend_offset + k] = ld.bend_alpha;
    }
    for (int32_t k = 0; k < ld.seam_count; ++k) {
      seam_alpha_arr[ld.seam_offset + k] = ld.seam_alpha;
    }
  }

  /* 2-ring + seam exclusion set for self-collision (prevents 2-ring rolled hems/cuffs from self-exploding). */
  std::unordered_set<uint64_t> excl_pairs;
  if (desc->enable_self_vt_ee) {
    std::vector<std::vector<int32_t>> adj1(V);
    for (int32_t ei = 0; ei < desc->total_edges; ++ei) {
      int32_t a = desc->edges[ei * 2 + 0], b = desc->edges[ei * 2 + 1];
      adj1[a].push_back(b);
      adj1[b].push_back(a);
    }
    for (int32_t si = 0; si < desc->total_seams; ++si) {
      int32_t a = desc->seams[si * 2 + 0], b = desc->seams[si * 2 + 1];
      adj1[a].push_back(b);
      adj1[b].push_back(a);
    }
    excl_pairs.reserve(static_cast<size_t>(desc->total_edges + desc->total_seams + desc->total_bends) * 6 + 16);
    for (int32_t vi = 0; vi < V; ++vi) {
      for (int32_t nb : adj1[vi]) {
        excl_pairs.insert(pack_pair_u64(vi, nb));
        for (int32_t nb2 : adj1[nb]) {
          if (nb2 != vi) excl_pairs.insert(pack_pair_u64(vi, nb2));
        }
      }
    }
    for (int32_t bi = 0; bi < desc->total_bends; ++bi) {
      excl_pairs.insert(pack_pair_u64(desc->bends[bi * 2 + 0], desc->bends[bi * 2 + 1]));
    }
  }

  const bool is_stateful = (init_vel != nullptr) || (out_vel != nullptr);
  /* Initial body + inter-layer projection BEFORE capturing pin targets (skipped on stateful continuation). */
  if (init_vel == nullptr) {
    std::vector<BvhHandle> init_bvhs(L);
    for (int32_t s = 0; s < L; ++s) {
      const auto &ld = desc->layers[order[s]];
      project_layer_body(pos.data(), nullptr, desc->cloth_mask, ld, desc->tris, desc->body_bvh, 0.0f, true);
      for (int32_t p = 0; p < s; ++p) {
        const auto &in_ld = desc->layers[order[p]];
        if (in_ld.tri_count <= 0) continue;
        if (!init_bvhs[p].ptr) init_bvhs[p] = build_layer_bvh(pos.data(), in_ld, desc->tris);
        float sep = 0.5f * (in_ld.thickness + ld.thickness) + desc->layer_gap;
        bool sym = (in_ld.layer_order == ld.layer_order);
        project_inter_layer_bsd(pos.data(), nullptr, desc->cloth_mask, desc->pin_weights,
                                ld, in_ld, desc->tris, init_bvhs[p].ptr, desc->body_bvh,
                                sep, 0.0f, 0.0f, sym, true);
      }
    }
  }

  std::vector<float> pin_targets = desc->pin_targets
      ? std::vector<float>(desc->pin_targets, desc->pin_targets + static_cast<size_t>(V) * 3)
      : pos;

  /* Optional Apple Silicon Metal GPU context for coupled XPBD iterations. */
  int32_t backend_used = ANGELO_DEF_BACKEND_CPU;
#if defined(__APPLE__)
  struct MetalMlGuard {
    MetalMlContext *ptr = nullptr;
    ~MetalMlGuard() {
      if (ptr) metal_ml_destroy(ptr);
    }
  } ml_gpu_guard;
  MetalMlContext *&ml_gpu = ml_gpu_guard.ptr;
  const bool want_metal = (desc->backend_pref == ANGELO_DEF_BACKEND_METAL) ||
                          (desc->backend_pref == ANGELO_DEF_BACKEND_AUTO && V >= 1024);
  if (want_metal) {
    ml_gpu = metal_ml_create(
        V, desc->inv_mass,
        desc->total_edges, desc->edges, desc->edge_rest_len, desc->edge_alpha,
        desc->total_bends, desc->bends, desc->bend_rest_len, bend_alpha_arr.data(),
        desc->total_seams, desc->seams, desc->seam_rest_len, seam_alpha_arr.data());
    if (ml_gpu) backend_used = ANGELO_DEF_BACKEND_METAL;
  }
#endif

  std::vector<float> dx_acc(static_cast<size_t>(V) * 3, 0.0f);
  std::vector<uint32_t> deg_acc(V, 0u);
  std::vector<float> lam_e(std::max<int32_t>(1, desc->total_edges), 0.0f);
  std::vector<float> lam_b(std::max<int32_t>(1, desc->total_bends), 0.0f);
  std::vector<float> lam_s(std::max<int32_t>(1, desc->total_seams), 0.0f);

  const int32_t steps = std::max<int32_t>(0, desc->substeps);
  const int32_t iters = std::max<int32_t>(1, desc->xpbd_iters);
  const float dt2 = dt_sub * dt_sub;
  DrapeConstraints drape(*desc, dt2);
  const float dat_gamma = std::max(0.5f, std::min(0.95f, desc->dat_gamma > 0.0f ? desc->dat_gamma : 0.85f));
  const int32_t min_settle = std::min<int32_t>(8, steps);

  float avg_s_boost = 1.0f, avg_b_boost = 1.0f;
  for (int32_t li = 0; li < L; ++li) {
    avg_s_boost = std::max(avg_s_boost, desc->layers[li].stretch_boost);
    avg_b_boost = std::max(avg_b_boost, desc->layers[li].bend_boost);
  }
  avg_s_boost = std::min(1.15f, avg_s_boost);
  avg_b_boost = std::min(1.15f, avg_b_boost);

  int32_t substeps_run = 0;
  int32_t converged = 0;
  int32_t vt_total = 0, ee_total = 0, dat_total = 0;

  for (int32_t step = 0; step < steps; ++step) {
    substeps_run = step + 1;
    std::memcpy(prev.data(), pos.data(), static_cast<size_t>(V) * 3 * sizeof(float));

    /* A. Gravity + damping + continuous fractional pin tether */
    for (int32_t s = 0; s < L; ++s) {
      const auto &ld = desc->layers[order[s]];
      const float damp = std::max(0.30f, 1.0f - ld.damping);
      for (int32_t k = 0; k < ld.vert_count; ++k) {
        int32_t vi = ld.vert_offset + k;
        if (!desc->cloth_mask[vi]) continue;
        Vec3 v = load3(vel.data(), vi) * damp;
        float pw = std::max(0.0f, std::min(1.0f, desc->pin_weights[vi]));
        v.z -= desc->gravity_z * dt2 * (1.0f - pw);
        store3(vel.data(), vi, v);
        Vec3 x = load3(pos.data(), vi) + v;
        if (pw > 1e-4f) {
          float tw = 0.45f * pw;
          Vec3 pt = load3(pin_targets.data(), vi);
          x = x * (1.0f - tw) + pt * tw;
        }
        store3(pos.data(), vi, x);
      }
    }

    /* B. Coupled XPBD projection (Metal / HIP / oneAPI GPU or multi-layer CPU) */
    bool gpu_ran = false;
#if defined(__APPLE__)
    if (ml_gpu) {
      gpu_ran = metal_ml_xpbd_project(ml_gpu, pos.data(), iters, avg_s_boost, avg_b_boost, 1.15f);
    }
#endif
    if (!gpu_ran && (desc->backend_pref == ANGELO_DEF_BACKEND_HIP ||
                     (desc->backend_pref == ANGELO_DEF_BACKEND_AUTO && V >= 1024)))
    {
      if (const AngeloDefGpuVTable *hip = angelo_def_hip_vtable()) {
        if (hip->ml_xpbd_solve &&
            hip->ml_xpbd_solve(desc, pos.data(), iters, avg_s_boost, avg_b_boost, 1.15f))
        {
          gpu_ran = true;
          backend_used = ANGELO_DEF_BACKEND_HIP;
        }
      }
    }
    if (!gpu_ran && (desc->backend_pref == ANGELO_DEF_BACKEND_ONEAPI ||
                     (desc->backend_pref == ANGELO_DEF_BACKEND_AUTO && V >= 1024)))
    {
      if (const AngeloDefGpuVTable *oa = angelo_def_oneapi_vtable()) {
        if (oa->ml_xpbd_solve &&
            oa->ml_xpbd_solve(desc, pos.data(), iters, avg_s_boost, avg_b_boost, 1.15f))
        {
          gpu_ran = true;
          backend_used = ANGELO_DEF_BACKEND_ONEAPI;
        }
      }
    }
    if (!gpu_ran) {
      std::fill(lam_e.begin(), lam_e.end(), 0.0f);
      std::fill(lam_b.begin(), lam_b.end(), 0.0f);
      std::fill(lam_s.begin(), lam_s.end(), 0.0f);
      for (int32_t it = 0; it < iters; ++it) {
        cpu_distance_jacobi(pos.data(), V, desc->inv_mass, desc->seams, desc->seam_rest_len,
                            seam_alpha_arr.data(), desc->total_seams, lam_s.data(), dx_acc, deg_acc,
                            1.15f, 0.0f, 1.02f);
        cpu_distance_jacobi(pos.data(), V, desc->inv_mass, desc->edges, desc->edge_rest_len,
                            desc->edge_alpha, desc->total_edges, lam_e.data(), dx_acc, deg_acc,
                            avg_s_boost, 0.0f, 0.0f);
        cpu_distance_jacobi(pos.data(), V, desc->inv_mass, desc->bends, desc->bend_rest_len,
                            bend_alpha_arr.data(), desc->total_bends, lam_b.data(), dx_acc, deg_acc,
                            avg_b_boost, 0.82f, 1.18f);
      }
    }

    /* Resolve full anchors, curvature and long-range tension before contact.
     * Contact has final priority even if an authored pin becomes obstructed. */
    drape.project(pos.data(), pin_targets.data());

    /* C. Continuous VT + EE self-collision with conservative DAT truncation */
    if (desc->enable_self_vt_ee && (step % 2 == 0)) {
      for (int32_t s = 0; s < L; ++s) {
        const auto &ld = desc->layers[order[s]];
        float self_sep = std::max(0.0012f, ld.thickness * 1.45f);
        resolve_self_vt_ee_dat(
            pos.data(), prev.data(), desc->inv_mass, desc->cloth_mask, ld,
            desc->edges, desc->tris, excl_pairs, self_sep,
            desc->enable_dat != 0, dat_gamma, vt_total, ee_total, dat_total);
      }
    }

    /* D. Hard body contact + priority BSD inter-layer separation */
    {
      std::vector<BvhHandle> step_bvhs(L);
      for (int32_t s = 0; s < L; ++s) {
        const auto &ld = desc->layers[order[s]];
        project_layer_body(pos.data(), prev.data(), desc->cloth_mask, ld, desc->tris,
                           desc->body_bvh, ld.friction_skin, true);
        for (int32_t p = 0; p < s; ++p) {
          const auto &in_ld = desc->layers[order[p]];
          if (in_ld.tri_count <= 0) continue;
          if (!step_bvhs[p].ptr) step_bvhs[p] = build_layer_bvh(pos.data(), in_ld, desc->tris);
          float sep = 0.5f * (in_ld.thickness + ld.thickness) + desc->layer_gap;
          float mu_c = 0.5f * (in_ld.friction_cloth + ld.friction_cloth);
          float m_ratio = ld.area_density / std::max(in_ld.area_density + ld.area_density, 1e-6f);
          bool sym = (in_ld.layer_order == ld.layer_order);
          int32_t cl = project_inter_layer_bsd(
              pos.data(), prev.data(), desc->cloth_mask, desc->pin_weights,
              ld, in_ld, desc->tris, step_bvhs[p].ptr, desc->body_bvh,
              sep, mu_c, 0.12f * m_ratio, sym, true);
          if (cl > 0) {
            project_layer_body(pos.data(), nullptr, desc->cloth_mask, in_ld, desc->tris,
                               desc->body_bvh, 0.0f, true);
            step_bvhs[p].reset();
          }
        }
      }
    }

    /* E. Velocity update & convergence test */
    float max_disp2 = 0.0f;
    for (int32_t vi = 0; vi < V; ++vi) {
      Vec3 d = load3(pos.data(), vi) - load3(prev.data(), vi);
      store3(vel.data(), vi, d);
      if (desc->cloth_mask[vi]) max_disp2 = std::max(max_disp2, len_sq3(d));
    }
    if (!is_stateful && step + 1 >= min_settle && max_disp2 < desc->convergence_eps * desc->convergence_eps) {
      converged = 1;
      break;
    }
  }

  /* Final volume-preserving Taubin fairing + reciprocal hard-clearance polish across layers.
   * Skipped during stateful frame-by-frame continuation (out_vel != nullptr) so presentation fairing
   * never desynchronizes returned positions and velocities across handoffs. */
  if (out_vel == nullptr && steps > 0) {
    std::vector<std::vector<uint8_t>> bnd_masks(L);
    for (int32_t s = 0; s < L; ++s) {
      compute_layer_boundary_mask(desc->layers[order[s]], desc->tris, bnd_masks[s]);
    }
    std::vector<BvhHandle> fin_bvhs(L);
    for (int32_t s = 0; s < L; ++s) {
      const auto &ld = desc->layers[order[s]];
      /* Pre-fair removes solver micro-facets while keeping hems, collars, cuffs & pleats intact. */
      taubin_fair_layer(pos.data(), desc->cloth_mask, desc->pin_weights, bnd_masks[s], ld, desc->edges, 4, 0.30f, -0.29f);
      for (int32_t pass_i = 0; pass_i < 4; ++pass_i) {
        project_layer_body(pos.data(), nullptr, desc->cloth_mask, ld, desc->tris,
                           desc->body_bvh, 0.0f, pass_i < 2);
        if (pass_i == 1) {
          taubin_fair_layer(pos.data(), desc->cloth_mask, desc->pin_weights, bnd_masks[s], ld, desc->edges, 2, 0.22f, -0.21f);
        }
      }
      if (s > 0) {
        for (int32_t sw = 0; sw < 14; ++sw) {
          bool use_cent = (sw < 6);
          int32_t moved = 0;
          BvhHandle outer_bvh_sw;
          for (int32_t p = 0; p < s; ++p) {
            const auto &in_ld = desc->layers[order[p]];
            if (in_ld.tri_count <= 0) continue;
            if (!fin_bvhs[p].ptr) fin_bvhs[p] = build_layer_bvh(pos.data(), in_ld, desc->tris);
            float sep = 0.5f * (in_ld.thickness + ld.thickness) + desc->layer_gap;
            bool sym = (in_ld.layer_order == ld.layer_order);
            int32_t bsd_moved = project_inter_layer_bsd(
                pos.data(), nullptr, desc->cloth_mask, desc->pin_weights,
                ld, in_ld, desc->tris, fin_bvhs[p].ptr, desc->body_bvh,
                sep, 0.0f, 0.0f, sym, use_cent);
            moved += bsd_moved;
            if (bsd_moved > 0) outer_bvh_sw.reset();
            if (!outer_bvh_sw.ptr) outer_bvh_sw = build_layer_bvh(pos.data(), ld, desc->tris);
            /* Reciprocal inner-vertex compression + gentle outer lift catches shoulder poke-throughs smoothly. */
            bool in_moved = false;
            int32_t rec_moved = push_outer_over_inner_verts(
                pos.data(), desc->cloth_mask, ld, in_ld, desc->tris, desc->body_bvh, sep, &in_moved, outer_bvh_sw.ptr);
            moved += rec_moved;
            if (rec_moved > 0) outer_bvh_sw.reset();
            if (in_moved) {
              project_layer_body(pos.data(), nullptr, desc->cloth_mask, in_ld, desc->tris,
                                 desc->body_bvh, 0.0f, false);
              fin_bvhs[p].reset();
            }
          }
          if (sw == 2 || sw == 5) {
            taubin_fair_layer(pos.data(), desc->cloth_mask, desc->pin_weights, bnd_masks[s], ld, desc->edges, 2, 0.24f, -0.23f);
          }
          project_layer_body(pos.data(), nullptr, desc->cloth_mask, ld, desc->tris,
                             desc->body_bvh, 0.0f, false);
          if (!use_cent && moved == 0) break;
        }
      }
    }
  }

#if defined(__APPLE__)
  if (ml_gpu) {
    metal_ml_destroy(ml_gpu);
    ml_gpu = nullptr;
  }
#endif

  for (int32_t i = 0; i < V * 3; ++i) {
    if (!std::isfinite(pos[i])) return -2;
  }
  std::memcpy(out_pos, pos.data(), static_cast<size_t>(V) * 3 * sizeof(float));
  if (out_vel) {
    const float inv_dt = 1.0f / dt_sub;
    for (int32_t i = 0; i < V * 3; ++i) {
      if (!std::isfinite(vel[i])) return -2;
      out_vel[i] = vel[i] * inv_dt;
    }
  }

  if (out_res) {
    out_res->backend_used = backend_used;
    out_res->substeps_run = substeps_run;
    out_res->converged = converged;
    out_res->vt_pairs_resolved = vt_total;
    out_res->ee_pairs_resolved = ee_total;
    out_res->dat_truncations = dat_total;
    out_res->solve_ms = static_cast<float>(
        std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - t_start).count());
  }
  return 0;
  } catch (...) {
    return -1;
  }
}

ANGELO_DEF_API int32_t angelo_def_multilayer_solve(
    const AngeloDefMultilayerDesc *desc,
    float *out_pos,
    AngeloDefMultilayerResult *out_res) {
  return angelo_def_multilayer_solve_stateful(desc, nullptr, out_pos, nullptr, out_res);
}

} /* extern "C" */
