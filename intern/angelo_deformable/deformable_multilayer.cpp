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

/* Scale-relative closest point + barycentric coordinates on triangle (a, b, c) to point p. */
Vec3 closest_point_tri(Vec3 a, Vec3 b, Vec3 c, Vec3 p, float bary[3]) {
  Vec3 ab = b - a, ac = c - a, bc = c - b;
  float l_ab = dot3(ab, ab), l_ac = dot3(ac, ac), l_bc = dot3(bc, bc);
  float max_e2 = std::max(l_ab, std::max(l_ac, l_bc));
  if (max_e2 <= 1e-24f) {
    bary[0] = 1.0f; bary[1] = 0.0f; bary[2] = 0.0f;
    return a;
  }
  Vec3 cr = cross3(ab, ac);
  if (dot3(cr, cr) <= 1e-12f * max_e2 * max_e2) {
    if (l_ab >= l_ac && l_ab >= l_bc) {
      float t = std::max(0.0f, std::min(1.0f, dot3(p - a, ab) / l_ab));
      bary[0] = 1.0f - t; bary[1] = t; bary[2] = 0.0f;
      return a + ab * t;
    }
    if (l_ac >= l_bc) {
      float t = std::max(0.0f, std::min(1.0f, dot3(p - a, ac) / l_ac));
      bary[0] = 1.0f - t; bary[1] = 0.0f; bary[2] = t;
      return a + ac * t;
    }
    float t = std::max(0.0f, std::min(1.0f, dot3(p - b, bc) / l_bc));
    bary[0] = 0.0f; bary[1] = 1.0f - t; bary[2] = t;
    return b + bc * t;
  }
  Vec3 ap = p - a;
  float d1 = dot3(ab, ap), d2 = dot3(ac, ap);
  if (d1 <= 0.0f && d2 <= 0.0f) { bary[0] = 1.0f; bary[1] = 0.0f; bary[2] = 0.0f; return a; }
  Vec3 bp = p - b;
  float d3 = dot3(ab, bp), d4 = dot3(ac, bp);
  if (d3 >= 0.0f && d4 <= d3) { bary[0] = 0.0f; bary[1] = 1.0f; bary[2] = 0.0f; return b; }
  float vc = d1 * d4 - d3 * d2;
  if (vc <= 0.0f && d1 >= 0.0f && d3 <= 0.0f) {
    float v = d1 / std::max(d1 - d3, 1e-30f);
    bary[0] = 1.0f - v; bary[1] = v; bary[2] = 0.0f;
    return a + ab * v;
  }
  Vec3 cp = p - c;
  float d5 = dot3(ab, cp), d6 = dot3(ac, cp);
  if (d6 >= 0.0f && d5 <= d6) { bary[0] = 0.0f; bary[1] = 0.0f; bary[2] = 1.0f; return c; }
  float vb = d5 * d2 - d1 * d6;
  if (vb <= 0.0f && d2 >= 0.0f && d6 <= 0.0f) {
    float w = d2 / std::max(d2 - d6, 1e-30f);
    bary[0] = 1.0f - w; bary[1] = 0.0f; bary[2] = w;
    return a + ac * w;
  }
  float va = d3 * d6 - d5 * d4;
  if (va <= 0.0f && (d4 - d3) >= 0.0f && (d5 - d6) >= 0.0f) {
    float w = (d4 - d3) / std::max((d4 - d3) + (d5 - d6), 1e-30f);
    bary[0] = 0.0f; bary[1] = 1.0f - w; bary[2] = w;
    return b + bc * w;
  }
  float denom = 1.0f / std::max(va + vb + vc, 1e-30f);
  float v = vb * denom, w = vc * denom;
  bary[0] = 1.0f - v - w; bary[1] = v; bary[2] = w;
  return a + ab * v + ac * w;
}

void closest_edge_edge(Vec3 a, Vec3 b, Vec3 c, Vec3 d, float &s, float &t) {
  Vec3 d1 = b - a, d2 = d - c, r = a - c;
  float e1 = dot3(d1, d1), e2 = dot3(d2, d2), f = dot3(d2, r);
  if (e1 <= 1e-18f && e2 <= 1e-18f) { s = 0.0f; t = 0.0f; return; }
  if (e1 <= 1e-18f) { s = 0.0f; t = std::max(0.0f, std::min(1.0f, f / e2)); return; }
  float c_val = dot3(d1, r);
  if (e2 <= 1e-18f) { t = 0.0f; s = std::max(0.0f, std::min(1.0f, -c_val / e1)); return; }
  float b_val = dot3(d1, d2);
  float denom = e1 * e2 - b_val * b_val;
  s = (denom > 1e-7f * e1 * e2) ? std::max(0.0f, std::min(1.0f, (b_val * f - c_val * e2) / denom)) : 0.0f;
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
    /* Match GPU k_ml_dist_accum raw XPBD multiplier accumulation without decay. */
    lam[ci] += dl;
  }
  for (int32_t vi = 0; vi < num_verts; ++vi) {
    if (deg_acc[vi] == 0u) continue;
    float s = eff_boost / static_cast<float>(deg_acc[vi]);
    add3(pos, vi, load3(dx_acc.data(), vi) * s);
  }
}

int32_t project_layer_body(
    float *pos, const float *prev_pos, const uint8_t *cloth_mask,
    const AngeloDefLayerDesc &ld, const int32_t *all_tris,
    const AngeloDefBvh *body_bvh, float friction, bool include_centroids,
    bool *out_ok = nullptr) {
  if (out_ok) *out_ok = true;
  const int32_t vc = ld.vert_count;
  if (vc <= 0) return 0;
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
  if (nc == 0) return 0;

  std::vector<float> near_p(static_cast<size_t>(nc) * 3);
  std::vector<float> nrm(static_cast<size_t>(nc) * 3);
  std::vector<float> sd(nc);
  if (angelo_def_bvh_query(body_bvh, q_pts.data(), nc, 0.0f, near_p.data(), nrm.data(), sd.data(), nullptr, nullptr) != 0) {
    if (out_ok) *out_ok = false;
    return 0;
  }

  int32_t moved = 0;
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
      moved += 1;
    }
  }

  if (!include_centroids || ld.tri_count <= 0) return moved;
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
  if (nt == 0) return moved;
  std::vector<float> c_near(static_cast<size_t>(nt) * 3);
  std::vector<float> c_nrm(static_cast<size_t>(nt) * 3);
  std::vector<float> c_sd(nt);
  if (angelo_def_bvh_query(body_bvh, cent_pts.data(), nt, clr * 4.0f + 0.03f,
                           c_near.data(), c_nrm.data(), c_sd.data(), nullptr, nullptr) != 0)
  {
    if (out_ok) *out_ok = false;
    return moved;
  }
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
      moved += 1;
    }
  }
  return moved;
}

BvhHandle build_layer_bvh(const float *pos, const AngeloDefLayerDesc &ld, const int32_t *all_tris) {
  if (ld.vert_count <= 0 || ld.tri_count <= 0) return BvhHandle();
  std::vector<int32_t> loc_tris(static_cast<size_t>(ld.tri_count) * 3);
  for (size_t k = 0; k < static_cast<size_t>(ld.tri_count) * 3; ++k) {
    const int32_t lv = all_tris[static_cast<size_t>(ld.tri_offset) * 3 + k] - ld.vert_offset;
    if (lv < 0 || lv >= ld.vert_count) return BvhHandle();
    loc_tris[k] = lv;
  }
  return BvhHandle(angelo_def_bvh_create_geom_only(
      pos + static_cast<size_t>(ld.vert_offset) * 3, ld.vert_count, loc_tris.data(), ld.tri_count));
}

/* Reuse persistent layer BVH across substeps and polish sweeps via O(N) bottom-up refit,
 * rebuilding automatically when normalized internal surface-area quality degrades. */
const AngeloDefBvh *ensure_layer_bvh(
    BvhHandle &handle, uint8_t &dirty, const float *pos,
    const AngeloDefLayerDesc &ld, const int32_t *all_tris) {
  if (ld.vert_count <= 0 || ld.tri_count <= 0) return nullptr;
  if (!handle.ptr) {
    handle = build_layer_bvh(pos, ld, all_tris);
    dirty = 0;
    return handle.ptr;
  }
  if (dirty) {
    if (angelo_def_bvh_refit(
            handle.ptr, pos + static_cast<size_t>(ld.vert_offset) * 3, ld.vert_count) != 0 ||
        bvh_needs_rebuild(handle.ptr))
    {
      handle = build_layer_bvh(pos, ld, all_tris);
    }
    dirty = 0;
  }
  return handle.ptr;
}

/* ============================================================================
 * Exact Directional Tri-vs-Tri Prism Witness + Monotone Lipschitz Slope Limiter
 * (Clean-room adaptation of ThreadFit Surfaces; MIT — see THIRD_PARTY_NOTICES.md)
 * ============================================================================ */
static inline Vec3 unit3_safe(Vec3 v) {
  float l = len3(v);
  return (l > 1e-12f) ? (v * (1.0f / l)) : make_v3(0.0f, 0.0f, 0.0f);
}

struct PrismBox {
  Vec3 lo = {1e30f, 1e30f, 1e30f};
  Vec3 hi = {-1e30f, -1e30f, -1e30f};
  void add(Vec3 p) {
    lo.x = std::min(lo.x, p.x); lo.y = std::min(lo.y, p.y); lo.z = std::min(lo.z, p.z);
    hi.x = std::max(hi.x, p.x); hi.y = std::max(hi.y, p.y); hi.z = std::max(hi.z, p.z);
  }
  void expand(float m) {
    lo.x -= m; lo.y -= m; lo.z -= m;
    hi.x += m; hi.y += m; hi.z += m;
  }
  bool overlaps(const float bmin[3], const float bmax[3]) const {
    return lo.x <= bmax[0] && lo.y <= bmax[1] && lo.z <= bmax[2] &&
           hi.x >= bmin[0] && hi.y >= bmin[1] && hi.z >= bmin[2];
  }
};

struct PrismFace {
  Vec3 p[3];
  Vec3 e[3];
  Vec3 n;
  bool valid = false;
  void set(const float *verts, int32_t i0, int32_t i1, int32_t i2) {
    p[0] = load3(verts, i0);
    p[1] = load3(verts, i1);
    p[2] = load3(verts, i2);
    e[0] = p[1] - p[0];
    e[1] = p[2] - p[1];
    e[2] = p[0] - p[2];
    n = cross3(e[0], e[1]);
    const float max_e2 = std::max({len_sq3(e[0]), len_sq3(e[1]), len_sq3(e[2])});
    valid = (max_e2 > 1e-24f) && (len_sq3(n) > 1e-12f * max_e2 * max_e2);
  }
  bool ok() const { return valid; }
};

static bool seg_tri_hit(Vec3 p0, Vec3 p1, const PrismFace &t) {
  const Vec3 dir = p1 - p0;
  const Vec3 e1 = t.e[0];
  const Vec3 e2 = t.p[2] - t.p[0];
  const Vec3 pvec = cross3(dir, e2);
  const float det = dot3(e1, pvec);
  if (std::fabs(det) <= 1e-18f) return false;
  const float inv_det = 1.0f / det;
  const Vec3 tvec = p0 - t.p[0];
  const float u = dot3(tvec, pvec) * inv_det;
  if (u < -1e-5f || u > 1.00001f) return false;
  const Vec3 qvec = cross3(tvec, e1);
  const float v = dot3(dir, qvec) * inv_det;
  if (v < -1e-5f || (u + v) > 1.00001f) return false;
  const float th = dot3(e2, qvec) * inv_det;
  return th >= -1e-5f && th <= 1.00001f;
}

static float tri_tri_min_dist_sq(const PrismFace &a, const PrismFace &b) {
  for (int i = 0; i < 3; ++i) {
    if (seg_tri_hit(a.p[i], a.p[(i + 1) % 3], b)) return 0.0f;
    if (seg_tri_hit(b.p[i], b.p[(i + 1) % 3], a)) return 0.0f;
  }
  float best = 1e30f;
  float bary[3];
  for (int i = 0; i < 3; ++i) {
    Vec3 cp = closest_point_tri(b.p[0], b.p[1], b.p[2], a.p[i], bary);
    best = std::min(best, len_sq3(a.p[i] - cp));
    cp = closest_point_tri(a.p[0], a.p[1], a.p[2], b.p[i], bary);
    best = std::min(best, len_sq3(b.p[i] - cp));
  }
  for (int i = 0; i < 3; ++i) {
    Vec3 a0 = a.p[i], a1 = a.p[(i + 1) % 3];
    for (int j = 0; j < 3; ++j) {
      Vec3 b0 = b.p[j], b1 = b.p[(j + 1) % 3];
      float s = 0.0f, t = 0.0f;
      closest_edge_edge(a0, a1, b0, b1, s, t);
      Vec3 pa = a0 + (a1 - a0) * s;
      Vec3 pb = b0 + (b1 - b0) * t;
      best = std::min(best, len_sq3(pa - pb));
    }
  }
  return best;
}

struct PrismWitness {
  /* Signed height difference h(q) = t_inner(q) - t_outer(q) along escape dir d is affine over
   * the convex projected overlap polygon proj_d(outer) cap proj_d(inner), so storing all
   * <= 15 corner & edge-edge witness points with exact outer barycentrics enables exact
   * slab clipping to h <= search_m and barycentric bounded clearance across every vertex. */
  struct Pt {
    float h;
    float lam[3];
    bool is_edge;
  };
  Pt pts[15];
  int32_t count = 0;

  void offer(float h_val, float l0, float l1, float l2, bool is_edge) {
    if (!std::isfinite(h_val) || count >= 15) return;
    float c0 = std::max(0.0f, l0);
    float c1 = std::max(0.0f, l1);
    float c2 = std::max(0.0f, l2);
    const float s = c0 + c1 + c2;
    if (s > 1e-12f) {
      const float inv = 1.0f / s;
      c0 *= inv; c1 *= inv; c2 *= inv;
    } else {
      c0 = c1 = c2 = 1.0f / 3.0f;
    }
    pts[count++] = {h_val, {c0, c1, c2}, is_edge};
  }

  void test_outer_corners(const PrismFace &outer_f, const PrismFace &inner_g, Vec3 d) {
    const float denom = dot3(d, inner_g.n);
    if (denom * denom < 1e-12f * len_sq3(inner_g.n)) return;
    const float inv_d = 1.0f / denom;
    const Vec3 u_vec = cross3(d, inner_g.e[2]) * inv_d;
    const Vec3 v_vec = cross3(d, inner_g.e[0]) * inv_d;
    for (int c = 0; c < 3; ++c) {
      const Vec3 r = outer_f.p[c] - inner_g.p[0];
      const float u = dot3(r, u_vec);
      const float v = dot3(r, v_vec);
      if (u >= -1e-5f && v >= -1e-5f && (u + v) <= 1.00001f) {
        offer(-dot3(r, inner_g.n) * inv_d,
              c == 0 ? 1.0f : 0.0f,
              c == 1 ? 1.0f : 0.0f,
              c == 2 ? 1.0f : 0.0f,
              false);
      }
    }
  }

  void test_inner_corners(const PrismFace &outer_f, const PrismFace &inner_g, Vec3 d) {
    const float denom = dot3(d, outer_f.n);
    if (denom * denom < 1e-12f * len_sq3(outer_f.n)) return;
    const float inv_d = 1.0f / denom;
    const Vec3 u_vec = cross3(d, outer_f.e[2]) * inv_d;
    const Vec3 v_vec = cross3(d, outer_f.e[0]) * inv_d;
    for (int c = 0; c < 3; ++c) {
      const Vec3 r = inner_g.p[c] - outer_f.p[0];
      const float u = dot3(r, u_vec);
      const float v = dot3(r, v_vec);
      if (u >= -1e-5f && v >= -1e-5f && (u + v) <= 1.00001f) {
        offer(dot3(r, outer_f.n) * inv_d, 1.0f - u - v, u, v, false);
      }
    }
  }

  void test(const PrismFace &outer_f, const PrismFace &inner_g, Vec3 d) {
    test_outer_corners(outer_f, inner_g, d);
    test_inner_corners(outer_f, inner_g, d);
    for (int i = 0; i < 3; ++i) {
      const int ni = (i + 1) % 3;
      for (int j = 0; j < 3; ++j) {
        const Vec3 e = outer_f.e[i];
        const Vec3 f = inner_g.e[j];
        const Vec3 n = cross3(e, f);
        const float denom = dot3(n, d);
        if (denom * denom <= 1e-12f * len_sq3(e) * len_sq3(f)) continue;
        const float inv_d = 1.0f / denom;
        const Vec3 r = inner_g.p[j] - outer_f.p[i];
        const float u = dot3(d, cross3(r, f)) * inv_d;
        if (u < -1e-5f || u > 1.00001f) continue;
        const float v = dot3(d, cross3(r, e)) * inv_d;
        if (v < -1e-5f || v > 1.00001f) continue;
        float lam[3] = {0.0f, 0.0f, 0.0f};
        const float uc = std::max(0.0f, std::min(1.0f, u));
        lam[i] = 1.0f - uc;
        lam[ni] = uc;
        offer(dot3(r, n) * inv_d, lam[0], lam[1], lam[2], true);
      }
    }
  }

  /* Collects the active vertices of the convex overlap polygon clipped to (-gap_m, search_m]
   * via cyclic barycentric ordering + Sutherland-Hodgman half-space clipping (emitting all
   * boundary crossings when the overlap straddles h = search_m). */
  int32_t collect_clipped(
      float gap_m, float search_m, float eps,
      Pt out_pts[16], float &out_max_h, bool &out_max_is_edge) const {
    if (count == 0) return 0;
    int32_t lo_i = 0, hi_i = 0;
    for (int32_t k = 1; k < count; ++k) {
      if (pts[k].h < pts[lo_i].h) lo_i = k;
      if (pts[k].h > pts[hi_i].h) hi_i = k;
    }
    if (pts[hi_i].h <= -gap_m + eps || pts[lo_i].h > search_m) return 0;

    int32_t n_out = 0;
    out_max_h = -1e10f;
    out_max_is_edge = false;
    auto push_pt = [&](const Pt &pt) {
      if (pt.h <= -gap_m + eps || n_out >= 16) return;
      for (int32_t j = 0; j < n_out; ++j) {
        if (std::fabs(out_pts[j].lam[0] - pt.lam[0]) < 1e-5f &&
            std::fabs(out_pts[j].lam[1] - pt.lam[1]) < 1e-5f &&
            std::fabs(out_pts[j].h - pt.h) < 1e-6f)
        {
          return;
        }
      }
      out_pts[n_out++] = pt;
      if (pt.h > out_max_h) {
        out_max_h = pt.h;
        out_max_is_edge = pt.is_edge;
      }
    };

    if (pts[hi_i].h <= search_m) {
      for (int32_t k = 0; k < count; ++k) push_pt(pts[k]);
      return n_out;
    }

    /* Order overlap polygon vertices cyclically in 2D barycentric coordinates (lam[1], lam[2]). */
    int32_t ord[15];
    float ang[15];
    float cu = 0.0f, cv = 0.0f;
    for (int32_t k = 0; k < count; ++k) {
      ord[k] = k;
      cu += pts[k].lam[1];
      cv += pts[k].lam[2];
    }
    const float inv_n = 1.0f / static_cast<float>(count);
    cu *= inv_n;
    cv *= inv_n;
    for (int32_t k = 0; k < count; ++k) {
      ang[k] = std::atan2(pts[k].lam[2] - cv, pts[k].lam[1] - cu);
    }
    for (int32_t i = 1; i < count; ++i) {
      int32_t key = ord[i];
      float ka = ang[key];
      int32_t j = i - 1;
      while (j >= 0 && ang[ord[j]] > ka) {
        ord[j + 1] = ord[j];
        --j;
      }
      ord[j + 1] = key;
    }

    /* Sutherland-Hodgman clip of the cyclic polygon against half-space h <= search_m. */
    for (int32_t i = 0; i < count; ++i) {
      const Pt &a = pts[ord[i]];
      const Pt &b = pts[ord[(i + 1) % count]];
      const bool a_in = (a.h <= search_m);
      const bool b_in = (b.h <= search_m);
      if (a_in) push_pt(a);
      if (a_in != b_in) {
        const float dh = b.h - a.h;
        const float alpha = (std::fabs(dh) > 1e-12f)
            ? std::max(0.0f, std::min(1.0f, (search_m - a.h) / dh))
            : 0.0f;
        Pt cp{};
        cp.h = search_m;
        for (int c = 0; c < 3; ++c) {
          cp.lam[c] = (1.0f - alpha) * a.lam[c] + alpha * b.lam[c];
        }
        cp.is_edge = true;
        push_pt(cp);
      }
    }
    return n_out;
  }
};

struct PreparedPrismParent {
  BvhRawView inner{};
  std::vector<PrismFace> faces;
  std::vector<float> bmin;      /* [num_tris * 3] */
  std::vector<float> bmax;      /* [num_tris * 3] */
  std::vector<Vec3> face_dirs;  /* optional [num_tris] unit outward dirs */
  std::vector<uint8_t> face_dir_valid;
  bool has_face_dirs = false;
  bool unsigned_sibling = false;
  float min_dir_dot = 0.35f;
  float gap_m = 0.0f;
  float search_m = 0.0f;
  float root_span = 0.0f;
};

static bool prepare_prism_parent(
    const AngeloDefBvh *inner_bvh,
    const float *inner_vert_dirs,
    bool use_bvh_face_nrm,
    float min_dir_dot,
    float gap_m,
    float search_m,
    PreparedPrismParent &out) {
  if (!bvh_get_raw_view(inner_bvh, out.inner)) return false;
  const int32_t nt = out.inner.num_tris;
  const int32_t nv = out.inner.num_verts;
  out.gap_m = gap_m;
  out.search_m = search_m;
  out.min_dir_dot = min_dir_dot;
  const BvhNode &rn = out.inner.nodes[0];
  out.root_span = (rn.bmax[0] - rn.bmin[0]) + (rn.bmax[1] - rn.bmin[1]) + (rn.bmax[2] - rn.bmin[2]);
  out.faces.resize(static_cast<size_t>(nt));
  out.bmin.resize(static_cast<size_t>(nt) * 3);
  out.bmax.resize(static_cast<size_t>(nt) * 3);

  std::vector<Vec3> vdirs;
  if (inner_vert_dirs) {
    vdirs.resize(static_cast<size_t>(nv));
    for (int32_t i = 0; i < nv; ++i) {
      Vec3 vd = load3(inner_vert_dirs, i);
      if (!std::isfinite(vd.x) || !std::isfinite(vd.y) || !std::isfinite(vd.z) ||
          len_sq3(vd) <= 1e-12f)
      {
        return false;
      }
      vdirs[i] = unit3_safe(vd);
    }
    out.face_dirs.resize(static_cast<size_t>(nt));
    out.face_dir_valid.assign(static_cast<size_t>(nt), 0u);
    out.has_face_dirs = true;
  } else if (use_bvh_face_nrm && out.inner.face_nrm) {
    out.face_dirs.resize(static_cast<size_t>(nt));
    out.face_dir_valid.assign(static_cast<size_t>(nt), 0u);
    out.has_face_dirs = true;
  }

  for (int32_t ti = 0; ti < nt; ++ti) {
    const int32_t g0 = out.inner.tris[static_cast<size_t>(ti) * 3 + 0];
    const int32_t g1 = out.inner.tris[static_cast<size_t>(ti) * 3 + 1];
    const int32_t g2 = out.inner.tris[static_cast<size_t>(ti) * 3 + 2];
    PrismFace &g = out.faces[ti];
    g.set(out.inner.verts, g0, g1, g2);
    out.bmin[static_cast<size_t>(ti) * 3 + 0] = std::min({g.p[0].x, g.p[1].x, g.p[2].x});
    out.bmin[static_cast<size_t>(ti) * 3 + 1] = std::min({g.p[0].y, g.p[1].y, g.p[2].y});
    out.bmin[static_cast<size_t>(ti) * 3 + 2] = std::min({g.p[0].z, g.p[1].z, g.p[2].z});
    out.bmax[static_cast<size_t>(ti) * 3 + 0] = std::max({g.p[0].x, g.p[1].x, g.p[2].x});
    out.bmax[static_cast<size_t>(ti) * 3 + 1] = std::max({g.p[0].y, g.p[1].y, g.p[2].y});
    out.bmax[static_cast<size_t>(ti) * 3 + 2] = std::max({g.p[0].z, g.p[1].z, g.p[2].z});
    if (inner_vert_dirs) {
      const Vec3 sum = vdirs[g0] + vdirs[g1] + vdirs[g2];
      const Vec3 fd = unit3_safe(sum);
      out.face_dirs[ti] = fd;
      out.face_dir_valid[ti] = (len_sq3(sum) >= 0.25f && len_sq3(fd) >= 0.25f) ? 1u : 0u;
    } else if (out.has_face_dirs) {
      const Vec3 fd = unit3_safe(load3(out.inner.face_nrm, ti));
      out.face_dirs[ti] = fd;
      out.face_dir_valid[ti] = (len_sq3(fd) >= 0.25f) ? 1u : 0u;
    }
  }
  return true;
}

/* Solve bounded barycentric clearance sum_c lam_c * (dirs[c] . d) * delta_c >= need
 * with 0 <= delta_c <= budget[r_c] - depth[r_c] via uniform baseline + water-filling redistribution. */
static void solve_barycentric_clearance(
    const int32_t tv[3],
    const int32_t rv[3],
    const Vec3 *dirs,
    Vec3 d,
    const float *depth,
    const float *budget,
    float need,
    const float lam[3],
    float tri_want[3],
    uint8_t tri_blocked[3],
    uint8_t tri_limited[3]) {
  int32_t ur[3];
  int32_t c_to_u[3];
  float A[3] = {0.0f, 0.0f, 0.0f};
  float w_sum[3] = {0.0f, 0.0f, 0.0f};
  int32_t w_cnt[3] = {0, 0, 0};
  float cap[3] = {0.0f, 0.0f, 0.0f};
  int32_t n_u = 0;

  for (int c = 0; c < 3; ++c) {
    int32_t k = -1;
    for (int j = 0; j < n_u; ++j) {
      if (ur[j] == rv[c]) { k = j; break; }
    }
    if (k < 0) {
      k = n_u++;
      ur[k] = rv[c];
      cap[k] = std::max(0.0f, budget[rv[c]] - depth[rv[c]]);
    }
    c_to_u[c] = k;
    const float align = std::max(1e-4f, dot3(dirs[tv[c]], d));
    A[k] += lam[c] * align;
    w_sum[k] += align;
    w_cnt[k] += 1;
  }

  float delta[3] = {0.0f, 0.0f, 0.0f};
  float got = 0.0f;
  for (int k = 0; k < n_u; ++k) {
    const float avg_align = w_sum[k] / static_cast<float>(std::max(1, w_cnt[k]));
    delta[k] = std::min(cap[k], need / avg_align);
    got += A[k] * delta[k];
  }
  float rem = need - got;
  for (int iter = 0; iter < 3 && rem > 1e-6f; ++iter) {
    float active_A = 0.0f;
    for (int k = 0; k < n_u; ++k) {
      if (A[k] > 1e-6f && (cap[k] - delta[k]) > 1e-7f) {
        active_A += A[k];
      }
    }
    if (active_A <= 1e-8f) break;
    const float extra = rem / active_A;
    float added_h = 0.0f;
    for (int k = 0; k < n_u; ++k) {
      if (A[k] > 1e-6f && (cap[k] - delta[k]) > 1e-7f) {
        const float add_d = std::min(cap[k] - delta[k], extra);
        delta[k] += add_d;
        added_h += A[k] * add_d;
      }
    }
    if (added_h <= 1e-8f) break;
    rem -= added_h;
  }

  for (int c = 0; c < 3; ++c) {
    const int k = c_to_u[c];
    const float want = std::min(budget[rv[c]], depth[rv[c]] + delta[k]);
    if (want > tri_want[c]) tri_want[c] = want;
    if (rem > 1e-5f && A[k] > 1e-6f && (cap[k] - delta[k]) <= 1e-6f) {
      if (budget[rv[c]] <= 1e-7f) tri_blocked[c] = 1;
      else tri_limited[c] = 1;
    }
  }
}

/* Independent read-only final residual scan (including grazing/unsupported closest-feature fallback). */
static void scan_prism_residuals(
    const std::vector<PreparedPrismParent> &parents,
    const float *cur_verts,
    const int32_t *outer_tris,
    int32_t num_outer_tris,
    const Vec3 *dirs,
    int32_t &out_remaining,
    float &out_max_residual) {
  out_remaining = 0;
  out_max_residual = 0.0f;
  if (parents.empty() || num_outer_tris <= 0) return;

  const int32_t n_chunks = (num_outer_tris <= 128) ? 1 : std::min<int32_t>(16, (num_outer_tris + 127) / 128);
  const int32_t chunk_sz = (num_outer_tris + n_chunks - 1) / n_chunks;
  std::vector<int32_t> chunk_rem(static_cast<size_t>(n_chunks), 0);
  std::vector<float> chunk_max(static_cast<size_t>(n_chunks), 0.0f);

  auto run_chunk = [&](int32_t c_idx) {
    const int32_t beg = c_idx * chunk_sz;
    const int32_t end = std::min<int32_t>(num_outer_tris, beg + chunk_sz);
    int32_t local_rem = 0;
    float local_max = 0.0f;
    int32_t stack[128];

    for (int32_t ti = beg; ti < end; ++ti) {
      const int32_t i0 = outer_tris[static_cast<size_t>(ti) * 3 + 0];
      const int32_t i1 = outer_tris[static_cast<size_t>(ti) * 3 + 1];
      const int32_t i2 = outer_tris[static_cast<size_t>(ti) * 3 + 2];
      PrismFace f;
      f.set(cur_verts, i0, i1, i2);
      if (!f.ok()) continue;

      const Vec3 d = unit3_safe(dirs[i0] + dirs[i1] + dirs[i2]);
      const bool dir_coh = (len_sq3(d) >= 0.25f &&
                            dot3(dirs[i0], d) >= 0.45f &&
                            dot3(dirs[i1], d) >= 0.45f &&
                            dot3(dirs[i2], d) >= 0.45f);
      const bool supported = dir_coh && (std::fabs(dot3(d, unit3_safe(f.n))) >= 0.05f);

      for (const PreparedPrismParent &P : parents) {
        PrismBox fbox;
        for (int c = 0; c < 3; ++c) fbox.add(f.p[c]);
        fbox.expand(1e-5f);
        const bool use_dir = supported && !P.unsigned_sibling;
        PrismBox qbox;
        if (use_dir) {
          for (int c = 0; c < 3; ++c) {
            qbox.add(f.p[c] - d * P.gap_m);
            qbox.add(f.p[c] + d * P.search_m);
          }
          qbox.expand(1e-5f);
        } else {
          for (int c = 0; c < 3; ++c) qbox.add(f.p[c]);
          qbox.expand(std::max(P.gap_m, 1e-5f));
        }

        const Vec3 sn = use_dir ? ((dot3(f.n, d) >= 0.0f) ? f.n : -f.n) : make_v3(0.0f, 0.0f, 0.0f);
        const float dn = use_dir ? dot3(sn, d) : 0.0f;
        const float norm1 = use_dir ? (std::fabs(sn.x) + std::fabs(sn.y) + std::fabs(sn.z)) : 0.0f;
        const float guard =
            (0.00025f + 0.00015f * std::max(0.0f, P.root_span) +
             0.00001f * (std::fabs(f.p[0].x) + std::fabs(f.p[0].y) + std::fabs(f.p[0].z))) *
            norm1;
        const bool use_prism_cull = use_dir && (dn > 0.04f * norm1);
        const float back_lim = -P.gap_m * dn - guard;
        const float front_lim = P.search_m * dn + guard;

        int32_t sp = 0;
        stack[sp++] = 0;
        while (sp > 0) {
          const BvhNode &nd = P.inner.nodes[stack[--sp]];
          if (!qbox.overlaps(nd.bmin, nd.bmax)) continue;
          if (nd.right < 0) {
            const int32_t start = nd.left;
            const int32_t cnt = -nd.right;
            for (int32_t k = 0; k < cnt; ++k) {
              const int32_t gti = P.inner.tri_order[start + k];
              const PrismFace &g = P.faces[gti];
              if (!g.ok()) continue;
              const float *gmin = &P.bmin[static_cast<size_t>(gti) * 3];
              const float *gmax = &P.bmax[static_cast<size_t>(gti) * 3];
              if (!qbox.overlaps(gmin, gmax)) continue;

              /* Equal-order siblings have no ordered "above" side: verify strictly symmetric
               * unsigned geometric clearance dist(f, g) >= gap_m (and zero physical crossing). */
              if (P.unsigned_sibling) {
                const float d2 = tri_tri_min_dist_sq(f, g);
                if (d2 <= 1e-12f) {
                  local_rem += 1;
                  local_max = std::max(local_max, P.gap_m);
                } else {
                  const float deficit = P.gap_m - std::sqrt(std::max(0.0f, d2));
                  if (deficit > 1e-5f) {
                    local_rem += 1;
                    local_max = std::max(local_max, deficit);
                  }
                }
                continue;
              }

              /* Unconditional geometric triangle-triangle crossing check: true physical
               * intersections are NEVER masked by direction filters, grazing angles, or gap_m==0.
               * Still fall through to measure directional deficit without double-counting local_rem. */
              bool counted = false;
              if (fbox.overlaps(gmin, gmax) && tri_tri_min_dist_sq(f, g) <= 1e-12f) {
                local_rem += 1;
                local_max = std::max(local_max, P.gap_m);
                counted = true;
              }

              if (P.has_face_dirs && len_sq3(d) >= 0.25f) {
                if (!P.face_dir_valid[gti]) continue;
                if (dot3(d, P.face_dirs[gti]) < P.min_dir_dot) continue;
              }
              if (use_dir) {
                if (use_prism_cull) {
                  const float x = dot3(g.p[0] - f.p[0], sn);
                  const float y = dot3(g.p[1] - f.p[0], sn);
                  const float z = dot3(g.p[2] - f.p[0], sn);
                  if (std::max({x, y, z}) < back_lim || std::min({x, y, z}) > front_lim) continue;
                }
                PrismWitness w;
                w.test(f, g, d);
                PrismWitness::Pt active[16];
                float max_h = 0.0f;
                bool max_edge = false;
                if (w.collect_clipped(P.gap_m, P.search_m, 1e-5f, active, max_h, max_edge) > 0) {
                  const float need = max_h + P.gap_m;
                  if (need > 1e-5f) {
                    if (!counted) local_rem += 1;
                    local_max = std::max(local_max, need);
                  }
                }
              } else if (!counted) {
                const float d2 = tri_tri_min_dist_sq(f, g);
                const float dist = std::sqrt(std::max(0.0f, d2));
                const float deficit = P.gap_m - dist;
                if (deficit > 1e-5f) {
                  local_rem += 1;
                  local_max = std::max(local_max, deficit);
                }
              }
            }
          } else {
            if (sp + 2 <= 128) {
              stack[sp++] = nd.right;
              stack[sp++] = nd.left;
            }
          }
        }
      }
    }
    chunk_rem[c_idx] = local_rem;
    chunk_max[c_idx] = local_max;
  };

  if (n_chunks == 1) {
    run_chunk(0);
  } else {
    parallel_for_range(n_chunks, 1, [&](int32_t c0, int32_t c1) {
      for (int32_t c = c0; c < c1; ++c) run_chunk(c);
    });
  }
  for (int32_t c = 0; c < n_chunks; ++c) {
    out_remaining += chunk_rem[c];
    out_max_residual = std::max(out_max_residual, chunk_max[c]);
  }
}

static int32_t run_prism_project_multi(
    const std::vector<PreparedPrismParent> &parents,
    const float *outer_verts,
    int32_t num_outer_verts,
    const int32_t *outer_tris,
    int32_t num_outer_tris,
    const float *escape_dirs,
    const float *movable_weights,
    const int32_t *weld_rep,
    float slope,
    int32_t max_passes,
    int32_t smooth_iters,
    float *out_verts,
    AngeloDefPrismStats *out_stats) {
  if (parents.empty() || !outer_verts || !outer_tris || !escape_dirs || !out_verts ||
      num_outer_verts <= 0 || num_outer_tris <= 0)
  {
    return -1;
  }
  if (!std::isfinite(slope) || slope < 0.0f || slope > 10.0f ||
      max_passes < 1 || max_passes > 16 || smooth_iters < 0 || smooth_iters > 32)
  {
    return -2;
  }
  float max_step = 0.0f;
  for (const PreparedPrismParent &P : parents) {
    if (!std::isfinite(P.gap_m) || !std::isfinite(P.search_m) ||
        P.gap_m < 0.0f || P.gap_m > 0.25f || P.search_m <= 0.0f || P.search_m > 1.0f)
    {
      return -2;
    }
    max_step = std::max(max_step, P.gap_m + P.search_m);
  }
  for (size_t k = 0; k < static_cast<size_t>(num_outer_tris) * 3; ++k) {
    if (outer_tris[k] < 0 || outer_tris[k] >= num_outer_verts) return -3;
  }

  std::vector<float> base(static_cast<size_t>(num_outer_verts) * 3);
  std::vector<float> cur(static_cast<size_t>(num_outer_verts) * 3);
  std::vector<Vec3> dirs(static_cast<size_t>(num_outer_verts));
  std::vector<float> depth(static_cast<size_t>(num_outer_verts), 0.0f);
  std::vector<float> next_depth(static_cast<size_t>(num_outer_verts), 0.0f);
  std::vector<float> budget(static_cast<size_t>(num_outer_verts), max_step);
  std::vector<int32_t> rep(static_cast<size_t>(num_outer_verts));
  std::vector<uint8_t> vert_blocked(static_cast<size_t>(num_outer_verts), 0u);
  std::vector<uint8_t> vert_limited(static_cast<size_t>(num_outer_verts), 0u);

  for (int32_t i = 0; i < num_outer_verts; ++i) {
    Vec3 p = load3(outer_verts, i);
    Vec3 d = load3(escape_dirs, i);
    float w = movable_weights ? movable_weights[i] : 1.0f;
    if (!std::isfinite(p.x) || !std::isfinite(p.y) || !std::isfinite(p.z) ||
        !std::isfinite(d.x) || !std::isfinite(d.y) || !std::isfinite(d.z) ||
        !std::isfinite(w) || w < 0.0f || w > 1.0f || len_sq3(d) <= 1e-12f)
    {
      return -3;
    }
    store3(base.data(), i, p);
    store3(cur.data(), i, p);
    dirs[i] = unit3_safe(d);
    budget[i] = (w <= 0.0f) ? 0.0f : (w * max_step);
    int32_t r = weld_rep ? weld_rep[i] : i;
    if (r < 0 || r >= num_outer_verts || (weld_rep && weld_rep[r] != r)) return -3;
    rep[i] = r;
  }
  if (weld_rep) {
    /* Enforce absolute group-minimum budget & lock across every weld representative. */
    for (int32_t i = 0; i < num_outer_verts; ++i) {
      const int32_t r = rep[i];
      if (i != r) {
        if (dot3(dirs[i], dirs[r]) < 0.999f) return -3;
        budget[r] = std::min(budget[r], budget[i]);
      }
    }
    for (int32_t i = 0; i < num_outer_verts; ++i) {
      const int32_t r = rep[i];
      dirs[i] = dirs[r];
      budget[i] = budget[r];
    }
  }

  AngeloDefPrismStats st{};
  st.ran = 1;
  std::vector<uint8_t> rep_changed(static_cast<size_t>(num_outer_verts), 1u);

  struct DemandRec {
    int32_t rep_idx;
    float want;
    uint8_t blocked;
    uint8_t limited;
  };
  struct ChunkAcc {
    std::vector<DemandRec> recs;
    int32_t point_w = 0;
    int32_t edge_w = 0;
    int32_t deg_f = 0;
    int32_t unsup_f = 0;
    float max_dem = 0.0f;
  };

  const int32_t n_chunks = (num_outer_tris <= 128) ? 1 : std::min<int32_t>(16, (num_outer_tris + 127) / 128);
  const int32_t chunk_sz = (num_outer_tris + n_chunks - 1) / n_chunks;
  std::vector<ChunkAcc> chunks(static_cast<size_t>(n_chunks));

  for (int32_t pass = 0; pass < max_passes; ++pass) {
    st.passes_run = pass + 1;
    next_depth = depth;
    for (auto &ch : chunks) {
      ch.recs.clear();
      ch.point_w = 0;
      ch.edge_w = 0;
      ch.deg_f = 0;
      ch.unsup_f = 0;
      ch.max_dem = 0.0f;
    }

    auto scan_chunk = [&](int32_t c_idx) {
      ChunkAcc &acc = chunks[c_idx];
      const int32_t beg = c_idx * chunk_sz;
      const int32_t end = std::min<int32_t>(num_outer_tris, beg + chunk_sz);
      int32_t stack[128];

      for (int32_t ti = beg; ti < end; ++ti) {
        const int32_t i0 = outer_tris[static_cast<size_t>(ti) * 3 + 0];
        const int32_t i1 = outer_tris[static_cast<size_t>(ti) * 3 + 1];
        const int32_t i2 = outer_tris[static_cast<size_t>(ti) * 3 + 2];
        const int32_t tv[3] = {i0, i1, i2};
        const int32_t rv[3] = {rep[i0], rep[i1], rep[i2]};

        if (pass > 0 && !rep_changed[rv[0]] && !rep_changed[rv[1]] && !rep_changed[rv[2]]) {
          continue;
        }
        if (pass > 0 && budget[rv[0]] <= 1e-7f && budget[rv[1]] <= 1e-7f && budget[rv[2]] <= 1e-7f) {
          continue;
        }

        PrismFace f;
        f.set(cur.data(), i0, i1, i2);
        if (!f.ok()) {
          if (pass == 0) acc.deg_f += 1;
          continue;
        }

        const Vec3 d = unit3_safe(dirs[i0] + dirs[i1] + dirs[i2]);
        if (len_sq3(d) < 0.25f ||
            dot3(dirs[i0], d) < 0.45f || dot3(dirs[i1], d) < 0.45f || dot3(dirs[i2], d) < 0.45f ||
            std::fabs(dot3(d, unit3_safe(f.n))) < 0.05f)
        {
          if (pass == 0) acc.unsup_f += 1;
          continue;
        }

        const Vec3 sn = (dot3(f.n, d) >= 0.0f) ? f.n : -f.n;
        const float dn = dot3(sn, d);
        const float norm1 = std::fabs(sn.x) + std::fabs(sn.y) + std::fabs(sn.z);
        const bool use_prism_cull = (dn > 0.04f * norm1);

        float tri_want[3] = {depth[rv[0]], depth[rv[1]], depth[rv[2]]};
        uint8_t tri_blk[3] = {0u, 0u, 0u};
        uint8_t tri_lim[3] = {0u, 0u, 0u};
        bool tri_hit = false;

        for (const PreparedPrismParent &P : parents) {
          PrismBox qbox;
          for (int c = 0; c < 3; ++c) {
            qbox.add(f.p[c] - d * P.gap_m);
            qbox.add(f.p[c] + d * P.search_m);
          }
          const float guard =
              (0.00025f + 0.00015f * std::max(0.0f, P.root_span) +
               0.00001f * (std::fabs(f.p[0].x) + std::fabs(f.p[0].y) + std::fabs(f.p[0].z))) *
              norm1;
          const float back_lim = -P.gap_m * dn - guard;
          const float front_lim = P.search_m * dn + guard;

          int32_t sp = 0;
          stack[sp++] = 0;
          while (sp > 0) {
            const BvhNode &nd = P.inner.nodes[stack[--sp]];
            if (!qbox.overlaps(nd.bmin, nd.bmax)) continue;
            if (nd.right < 0) {
              const int32_t start = nd.left;
              const int32_t cnt = -nd.right;
              for (int32_t k = 0; k < cnt; ++k) {
                const int32_t gti = P.inner.tri_order[start + k];
                const PrismFace &g = P.faces[gti];
                if (!g.ok()) continue;
                if (!qbox.overlaps(&P.bmin[static_cast<size_t>(gti) * 3],
                                   &P.bmax[static_cast<size_t>(gti) * 3]))
                {
                  continue;
                }
                if (P.has_face_dirs) {
                  if (!P.face_dir_valid[gti]) {
                    if (pass == 0) acc.unsup_f += 1;
                    continue;
                  }
                  if (dot3(d, P.face_dirs[gti]) < P.min_dir_dot) continue;
                }
                if (use_prism_cull) {
                  const float x = dot3(g.p[0] - f.p[0], sn);
                  const float y = dot3(g.p[1] - f.p[0], sn);
                  const float z = dot3(g.p[2] - f.p[0], sn);
                  if (std::max({x, y, z}) < back_lim || std::min({x, y, z}) > front_lim) continue;
                }
                PrismWitness w;
                w.test(f, g, d);
                PrismWitness::Pt active[16];
                float max_h = 0.0f;
                bool max_edge = false;
                const int32_t n_act = w.collect_clipped(P.gap_m, P.search_m, 1e-6f, active, max_h, max_edge);
                if (n_act <= 0) continue;

                tri_hit = true;
                if (max_edge) acc.edge_w += 1;
                else acc.point_w += 1;
                acc.max_dem = std::max(acc.max_dem, max_h + P.gap_m);

                for (int32_t a = 0; a < n_act; ++a) {
                  const float need = active[a].h + P.gap_m;
                  if (need <= 1e-6f) continue;
                  solve_barycentric_clearance(
                      tv, rv, dirs.data(), d, depth.data(), budget.data(),
                      need, active[a].lam, tri_want, tri_blk, tri_lim);
                }
              }
            } else {
              if (sp + 2 <= 128) {
                stack[sp++] = nd.right;
                stack[sp++] = nd.left;
              }
            }
          }
        }

        if (tri_hit) {
          for (int c = 0; c < 3; ++c) {
            if (tri_want[c] > depth[rv[c]] + 1e-7f || tri_blk[c] || tri_lim[c]) {
              acc.recs.push_back({rv[c], tri_want[c], tri_blk[c], tri_lim[c]});
            }
          }
        }
      }
    };

    if (n_chunks == 1) {
      scan_chunk(0);
    } else {
      parallel_for_range(n_chunks, 1, [&](int32_t c0, int32_t c1) {
        for (int32_t c = c0; c < c1; ++c) scan_chunk(c);
      });
    }

    bool changed = false;
    for (int32_t c = 0; c < n_chunks; ++c) {
      const ChunkAcc &acc = chunks[c];
      st.point_witnesses += acc.point_w;
      st.edge_witnesses += acc.edge_w;
      st.degenerate_faces += acc.deg_f;
      st.unsupported_faces += acc.unsup_f;
      st.max_demand_m = std::max(st.max_demand_m, acc.max_dem);
      for (const DemandRec &rec : acc.recs) {
        if (rec.blocked) vert_blocked[rec.rep_idx] = 1u;
        if (rec.limited) vert_limited[rec.rep_idx] = 1u;
        const float clamped = std::min(budget[rec.rep_idx], rec.want);
        if (clamped > next_depth[rec.rep_idx] + 1e-7f) {
          next_depth[rec.rep_idx] = clamped;
          changed = true;
        }
      }
    }

    if (!changed) break;

    /* Monotone Lipschitz slope-limited feathering along outer mesh edges:
     * tapers lifted zones smoothly without ever reducing resolved clearance or moving pins. */
    for (int32_t it = 0; it < smooth_iters; ++it) {
      bool did = false;
      for (int32_t q = 0; q < num_outer_tris; ++q) {
        const int32_t ti = (it & 1) ? (num_outer_tris - 1 - q) : q;
        const int32_t tv[3] = {
            outer_tris[static_cast<size_t>(ti) * 3 + 0],
            outer_tris[static_cast<size_t>(ti) * 3 + 1],
            outer_tris[static_cast<size_t>(ti) * 3 + 2],
        };
        int32_t a = tv[2];
        for (int c = 0; c < 3; ++c) {
          int32_t b = tv[c];
          int32_t u = rep[a], v = rep[b];
          if (next_depth[u] < next_depth[v]) std::swap(u, v);
          const float delta = next_depth[u] - next_depth[v];
          if (delta > 1e-6f && next_depth[v] < budget[v]) {
            const Vec3 eb = load3(base.data(), a) - load3(base.data(), b);
            const float l2 = len_sq3(eb) * slope * slope;
            if (delta * delta > l2) {
              const float lifted = std::min(budget[v], next_depth[u] - std::sqrt(l2));
              if (lifted > next_depth[v] + 1e-6f) {
                next_depth[v] = lifted;
                did = true;
              }
            }
          }
          a = b;
        }
      }
      if (!did) break;
    }

    std::fill(rep_changed.begin(), rep_changed.end(), 0u);
    for (int32_t i = 0; i < num_outer_verts; ++i) {
      if (std::fabs(next_depth[i] - depth[i]) > 1e-7f) rep_changed[i] = 1u;
    }
    depth.swap(next_depth);
    for (int32_t i = 0; i < num_outer_verts; ++i) {
      const float d_val = depth[rep[i]];
      store3(cur.data(), i, load3(base.data(), i) + dirs[i] * d_val);
    }
  }

  for (int32_t i = 0; i < num_outer_verts; ++i) {
    const int32_t r = rep[i];
    const float d_val = depth[r];
    if (d_val > 0.0f) {
      st.moved_verts += 1;
      st.max_push_m = std::max(st.max_push_m, d_val);
    }
    if (vert_blocked[r]) st.blocked_verts += 1;
    else if (vert_limited[r]) st.limited_verts += 1;
  }

  scan_prism_residuals(
      parents, cur.data(), outer_tris, num_outer_tris, dirs.data(),
      st.remaining_intersections, st.max_residual_m);

  std::memcpy(out_verts, cur.data(), static_cast<size_t>(num_outer_verts) * 3 * sizeof(float));
  if (out_stats) *out_stats = st;
  return 0;
}

static inline Vec3 bvh_tri_normal(const BvhRawView &sv, int32_t ti) {
  const int32_t i0 = sv.tris[static_cast<size_t>(ti) * 3 + 0];
  const int32_t i1 = sv.tris[static_cast<size_t>(ti) * 3 + 1];
  const int32_t i2 = sv.tris[static_cast<size_t>(ti) * 3 + 2];
  return unit3_safe(cross3(load3(sv.verts, i1) - load3(sv.verts, i0),
                           load3(sv.verts, i2) - load3(sv.verts, i0)));
}

/* Determine one consistent mesh-wide outward winding sign (+1 or -1) for a cloth shell
 * relative to the body surface (matching cloth_fit_metrics._inner_outward_sign), so far-from-body
 * flared hems and loose sleeves never flip triangle normals across torso/arm medial axes. */
static float compute_bvh_outward_sign(
    const AngeloDefBvh *shell_bvh, const AngeloDefBvh *body_bvh, bool *out_ok = nullptr) {
  if (out_ok) *out_ok = true;
  BvhRawView sv;
  if (!bvh_get_raw_view(shell_bvh, sv) || sv.num_tris <= 0 || !sv.verts || !sv.tris || !body_bvh) {
    if (out_ok) *out_ok = false;
    return 1.0f;
  }
  const int32_t step = std::max<int32_t>(1, sv.num_tris / 256);
  std::vector<float> cpts;
  std::vector<Vec3> fnrms;
  cpts.reserve(static_cast<size_t>(std::min<int32_t>(256, sv.num_tris) + 1) * 3);
  fnrms.reserve(static_cast<size_t>(std::min<int32_t>(256, sv.num_tris) + 1));
  for (int32_t ti = 0; ti < sv.num_tris; ti += step) {
    const int32_t i0 = sv.tris[static_cast<size_t>(ti) * 3 + 0];
    const int32_t i1 = sv.tris[static_cast<size_t>(ti) * 3 + 1];
    const int32_t i2 = sv.tris[static_cast<size_t>(ti) * 3 + 2];
    Vec3 fn = bvh_tri_normal(sv, ti);
    if (len_sq3(fn) < 0.25f) continue;
    Vec3 cen = (load3(sv.verts, i0) + load3(sv.verts, i1) + load3(sv.verts, i2)) * (1.0f / 3.0f);
    cpts.push_back(cen.x);
    cpts.push_back(cen.y);
    cpts.push_back(cen.z);
    fnrms.push_back(fn);
  }
  const int32_t ns = static_cast<int32_t>(fnrms.size());
  if (ns <= 0) return 1.0f;
  std::vector<float> bnrm(static_cast<size_t>(ns) * 3, 0.0f);
  std::vector<float> bsd(static_cast<size_t>(ns), 0.0f);
  if (angelo_def_bvh_query(body_bvh, cpts.data(), ns, 0.0f, nullptr, bnrm.data(), bsd.data(), nullptr, nullptr) != 0) {
    if (out_ok) *out_ok = false;
    return 1.0f;
  }
  std::vector<float> near_dots, all_dots;
  near_dots.reserve(static_cast<size_t>(ns));
  all_dots.reserve(static_cast<size_t>(ns));
  for (int32_t i = 0; i < ns; ++i) {
    float d = dot3(fnrms[i], load3(bnrm.data(), i));
    all_dots.push_back(d);
    if (bsd[i] <= 0.12f) near_dots.push_back(d);
  }
  std::vector<float> &use = near_dots.empty() ? all_dots : near_dots;
  if (use.empty()) return 1.0f;
  const size_t mid = use.size() / 2;
  std::nth_element(use.begin(), use.begin() + mid, use.end());
  float med = use[mid];
  if ((use.size() % 2) == 0 && mid > 0) {
    float left_max = *std::max_element(use.begin(), use.begin() + mid);
    med = 0.5f * (med + left_max);
  }
  return (med >= 0.0f) ? 1.0f : -1.0f;
}

static void compute_layer_escape_dirs(
    const float *pos,
    const AngeloDefLayerDesc &ld,
    const int32_t *all_tris,
    const AngeloDefBvh *body_bvh,
    std::vector<float> &out_dirs,
    bool *out_ok = nullptr) {
  if (out_ok) *out_ok = true;
  const int32_t nv = ld.vert_count;
  out_dirs.assign(static_cast<size_t>(nv) * 3, 0.0f);
  if (nv <= 0) return;
  const float *lp = pos + static_cast<size_t>(ld.vert_offset) * 3;
  std::vector<float> body_nrm(static_cast<size_t>(nv) * 3, 0.0f);
  std::vector<float> body_sd(static_cast<size_t>(nv), 0.0f);
  if (angelo_def_bvh_query(body_bvh, lp, nv, 0.0f, nullptr, body_nrm.data(), body_sd.data(), nullptr, nullptr) != 0) {
    if (out_ok) *out_ok = false;
  }

  /* Compute one consistent outward winding sign from near-body triangles so undersides of loose
   * sleeves and wide flared hems keep true outward mesh normals without medial-axis flips. */
  std::vector<float> near_dots, all_dots;
  if (ld.tri_count > 0) {
    const int32_t step = std::max<int32_t>(1, ld.tri_count / 256);
    for (int32_t k = 0; k < ld.tri_count; k += step) {
      const int32_t ti = ld.tri_offset + k;
      const int32_t i0 = all_tris[static_cast<size_t>(ti) * 3 + 0] - ld.vert_offset;
      const int32_t i1 = all_tris[static_cast<size_t>(ti) * 3 + 1] - ld.vert_offset;
      const int32_t i2 = all_tris[static_cast<size_t>(ti) * 3 + 2] - ld.vert_offset;
      if (i0 < 0 || i0 >= nv || i1 < 0 || i1 >= nv || i2 < 0 || i2 >= nv) continue;
      Vec3 fn = unit3_safe(cross3(load3(lp, i1) - load3(lp, i0), load3(lp, i2) - load3(lp, i0)));
      if (len_sq3(fn) < 0.25f) continue;
      Vec3 bn = unit3_safe(load3(body_nrm.data(), i0) + load3(body_nrm.data(), i1) + load3(body_nrm.data(), i2));
      float d = dot3(fn, bn);
      all_dots.push_back(d);
      if ((body_sd[i0] + body_sd[i1] + body_sd[i2]) * (1.0f / 3.0f) <= 0.12f) near_dots.push_back(d);
    }
  }
  float layer_sign = 1.0f;
  {
    std::vector<float> &use = near_dots.empty() ? all_dots : near_dots;
    if (!use.empty()) {
      const size_t mid = use.size() / 2;
      std::nth_element(use.begin(), use.begin() + mid, use.end());
      float med = use[mid];
      if ((use.size() % 2) == 0 && mid > 0) {
        float left_max = *std::max_element(use.begin(), use.begin() + mid);
        med = 0.5f * (med + left_max);
      }
      layer_sign = (med >= 0.0f) ? 1.0f : -1.0f;
    }
  }

  /* Smooth area-weighted outward mesh vertex normals for far hems/sleeves (> 60 mm from body). */
  std::vector<Vec3> mesh_nrm(static_cast<size_t>(nv), make_v3(0.0f, 0.0f, 0.0f));
  for (int32_t k = 0; k < ld.tri_count; ++k) {
    const int32_t ti = ld.tri_offset + k;
    const int32_t i0 = all_tris[static_cast<size_t>(ti) * 3 + 0] - ld.vert_offset;
    const int32_t i1 = all_tris[static_cast<size_t>(ti) * 3 + 1] - ld.vert_offset;
    const int32_t i2 = all_tris[static_cast<size_t>(ti) * 3 + 2] - ld.vert_offset;
    if (i0 < 0 || i0 >= nv || i1 < 0 || i1 >= nv || i2 < 0 || i2 >= nv) continue;
    Vec3 fn = cross3(load3(lp, i1) - load3(lp, i0), load3(lp, i2) - load3(lp, i0)) * layer_sign;
    mesh_nrm[i0] = mesh_nrm[i0] + fn;
    mesh_nrm[i1] = mesh_nrm[i1] + fn;
    mesh_nrm[i2] = mesh_nrm[i2] + fn;
  }

  for (int32_t lv = 0; lv < nv; ++lv) {
    Vec3 bn = unit3_safe(load3(body_nrm.data(), lv));
    if (len_sq3(bn) < 0.25f) bn = make_v3(0.0f, 0.0f, 1.0f);
    Vec3 mn = unit3_safe(mesh_nrm[lv]);
    if (len_sq3(mn) < 0.25f) mn = bn;
    /* Near the body (<= 60 mm), follow bn strictly so prism lifts monotonically increase body SD.
     * Beyond 90 mm (flared hems / loose sleeves), follow true outward mesh normal mn cleanly. */
    const float t = std::max(0.0f, std::min(1.0f, (body_sd[lv] - 0.060f) / 0.030f));
    Vec3 d = (t <= 0.0f) ? bn : ((t >= 1.0f) ? mn : unit3_safe(bn * (1.0f - t) + mn * t));
    if (len_sq3(d) < 0.25f) d = (body_sd[lv] > 0.090f) ? mn : bn;
    store3(out_dirs.data(), lv, d);
  }
}

static void build_layer_weld_rep(
    const float *pos,
    const AngeloDefLayerDesc &ld,
    const int32_t *all_seams,
    const float *seam_rest_len,
    const float *esc_dirs,
    std::vector<int32_t> &out_rep) {
  const int32_t nv = ld.vert_count;
  out_rep.resize(static_cast<size_t>(nv));
  std::iota(out_rep.begin(), out_rep.end(), 0);
  if (ld.seam_count <= 0 || !all_seams || !seam_rest_len) return;

  auto find_root = [&](int32_t x) {
    while (out_rep[x] != x) {
      out_rep[x] = out_rep[out_rep[x]];
      x = out_rep[x];
    }
    return x;
  };
  for (int32_t k = 0; k < ld.seam_count; ++k) {
    const int32_t si = ld.seam_offset + k;
    if (seam_rest_len[si] > 1e-5f) continue; /* Never weld intentionally spaced stitches. */
    const int32_t la = all_seams[static_cast<size_t>(si) * 2 + 0] - ld.vert_offset;
    const int32_t lb = all_seams[static_cast<size_t>(si) * 2 + 1] - ld.vert_offset;
    if (la < 0 || la >= nv || lb < 0 || lb >= nv || la == lb) continue;
    const Vec3 pa = load3(pos, ld.vert_offset + la);
    const Vec3 pb = load3(pos, ld.vert_offset + lb);
    if (len_sq3(pa - pb) > 1e-8f) continue; /* Coincident closed seam vertices only (<= 0.1 mm). */
    const int32_t ra = find_root(la);
    const int32_t rb = find_root(lb);
    if (ra == rb) continue;
    if (dot3(load3(esc_dirs, ra), load3(esc_dirs, rb)) < 0.9995f) continue;
    if (ra < rb) out_rep[rb] = ra;
    else out_rep[ra] = rb;
  }
  std::vector<int32_t> roots(static_cast<size_t>(nv));
  for (int32_t i = 0; i < nv; ++i) {
    roots[i] = find_root(i);
  }
  for (int32_t i = 0; i < nv; ++i) {
    const int32_t r = roots[i];
    /* Prevent transitive union-find chaining from ever exceeding run_prism_project_multi's 0.999 dot bound. */
    out_rep[i] = (i == r || dot3(load3(esc_dirs, i), load3(esc_dirs, r)) >= 0.9992f) ? r : i;
  }
}

static void accumulate_prism_stats(AngeloDefPrismStats &dst, const AngeloDefPrismStats &src) {
  dst.passes_run += src.passes_run;
  dst.point_witnesses += src.point_witnesses;
  dst.edge_witnesses += src.edge_witnesses;
  dst.moved_verts += src.moved_verts;
  dst.blocked_verts += src.blocked_verts;
  dst.limited_verts += src.limited_verts;
  dst.degenerate_faces += src.degenerate_faces;
  dst.unsupported_faces += src.unsupported_faces;
  dst.remaining_intersections += src.remaining_intersections;
  dst.failed_layers += src.failed_layers;
  dst.ran = (dst.ran || src.ran) ? 1 : 0;
  dst.max_push_m = std::max(dst.max_push_m, src.max_push_m);
  dst.max_demand_m = std::max(dst.max_demand_m, src.max_demand_m);
  dst.max_residual_m = std::max(dst.max_residual_m, src.max_residual_m);
}

static bool segment_crosses_body(const AngeloDefBvh *body_bvh, Vec3 p0, Vec3 p1) {
  if (!body_bvh) return false;
  Vec3 d = p1 - p0;
  float dist = len3(d);
  if (dist <= 1e-5f) return false;
  Vec3 dir = d * (1.0f / dist);
  float orig[3] = {p0.x, p0.y, p0.z};
  float rdir[3] = {dir.x, dir.y, dir.z};
  float hdist = -1.0f;
  int32_t htri = -1;
  if (angelo_def_bvh_raycast_batch(body_bvh, orig, rdir, 1, dist, nullptr, nullptr, &hdist, &htri) != 0) {
    /* Fail closed: never allow a far-hem jump across an unverified body raycast. */
    return true;
  }
  return (htri >= 0 && hdist > 1e-5f && hdist < dist - 1e-5f);
}

int32_t project_inter_layer_bsd(
    float *pos, const float *prev_pos, const uint8_t *cloth_mask, const float *pin_w,
    const AngeloDefLayerDesc &outer, const AngeloDefLayerDesc &inner,
    const int32_t *all_tris, const AngeloDefBvh *inner_bvh, const AngeloDefBvh *body_bvh,
    float sep, float friction, float inner_yield, bool symmetric, bool include_centroids,
    bool *out_inner_moved = nullptr, bool polish_mode = false, bool *out_ok = nullptr) {
  if (out_inner_moved) *out_inner_moved = false;
  if (out_ok) *out_ok = true;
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

  const float max_r = polish_mode ? 0.14f : std::max(sep * 6.0f, 0.045f);
  const float min_ndot = polish_mode ? 0.25f : 0.35f;
  const float far_body_m = polish_mode ? 0.090f : 0.060f;
  const float max_def = polish_mode ? 0.14f : (sep * 3.0f);
  std::vector<float> in_near(static_cast<size_t>(no) * 3);
  std::vector<float> in_nrm(static_cast<size_t>(no) * 3);
  std::vector<int32_t> in_tri(no);
  std::vector<float> in_bary(static_cast<size_t>(no) * 3);
  if (angelo_def_bvh_query(inner_bvh, o_pts.data(), no, max_r,
                           in_near.data(), in_nrm.data(), nullptr, in_tri.data(), in_bary.data()) != 0)
  {
    if (out_ok) *out_ok = false;
    return 0;
  }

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
  if (angelo_def_bvh_query(body_bvh, cand_o.data(), nc, 0.0f, nullptr, b_nrm_o.data(), b_sd_o.data(), nullptr, nullptr) != 0 ||
      angelo_def_bvh_query(body_bvh, cand_i.data(), nc, 0.0f, nullptr, b_nrm_i.data(), b_sd_i.data(), nullptr, nullptr) != 0)
  {
    if (out_ok) *out_ok = false;
    return 0;
  }

  BvhRawView in_sv{};
  const bool has_in_sv = bvh_get_raw_view(inner_bvh, in_sv) && in_sv.verts && in_sv.tris && in_sv.num_tris > 0;
  bool sign_ok = true;
  const float in_outward_sign = polish_mode ? compute_bvh_outward_sign(inner_bvh, body_bvh, &sign_ok) : 1.0f;
  if (!sign_ok && out_ok) *out_ok = false;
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
    bool far_hem = (b_sd_i[m] > far_body_m);
    Vec3 geom_fn = (has_in_sv && in_tri[k] >= 0 && in_tri[k] < in_sv.num_tris)
                       ? bvh_tri_normal(in_sv, in_tri[k])
                       : load3(in_nrm.data(), k);
    Vec3 push_n = bn;
    float signed_sep = 0.0f;
    if (polish_mode) {
      /* Near-body uses monotonic BSD with same-side guard and blended body normals;
       * far flared hems/sleeves (> 90 mm) use the inner shell's globally-oriented outward triangle
       * normal while strictly preserving body-side compatibility and forbidding through-body jumps. */
      if (!far_hem) {
        if (dot3(bn_o, bn) < min_ndot) continue;
        push_n = unit3_safe(bn_o + bn);
        if (len_sq3(push_n) < 0.25f) push_n = bn;
        signed_sep = b_sd_o[m] - b_sd_i[m];
      } else {
        const float side_min = (b_sd_o[m] <= far_body_m) ? min_ndot : 0.0f;
        if (dot3(bn_o, bn) < side_min) continue;
        if (segment_crosses_body(body_bvh, op, ip)) continue;
        push_n = unit3_safe(geom_fn * in_outward_sign);
        if (len_sq3(push_n) < 0.25f) push_n = bn;
        signed_sep = dot3(diff, push_n);
      }
    } else {
      /* During dynamics substeps, keep conservative same-side body-aligned separation. */
      if (dot3(bn_o, bn) < min_ndot) continue;
      Vec3 in_face_n = geom_fn;
      if (dot3(in_face_n, bn) < 0.0f) in_face_n = -in_face_n;
      if (far_hem) {
        Vec3 mix_n = bn * 0.78f + in_face_n * 0.22f;
        float ml = len3(mix_n);
        if (ml > 1e-6f) push_n = mix_n * (1.0f / ml);
      }
      signed_sep = far_hem ? dot3(diff, push_n) : (b_sd_o[m] - b_sd_i[m]);
    }
    if (signed_sep >= sep) continue;
    float deficit = std::min(sep - signed_sep, max_def);
    if (deficit <= 1e-5f) continue;

    float out_share = symmetric ? 0.5f : (1.0f - inner_yield);
    float in_share = symmetric ? 0.5f : inner_yield;
    Vec3 new_o = op + push_n * (deficit * out_share);
    if (polish_mode && far_hem && segment_crosses_body(body_bvh, op, new_o)) continue;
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
          if (free_w > 1e-6f && bw[c] > 1e-6f) {
            Vec3 iv_cur = load3(pos, iv);
            Vec3 iv_del = push_n * (-deficit * in_share * bw[c] * free_w);
            if (!(polish_mode && far_hem && segment_crosses_body(body_bvh, iv_cur, iv_cur + iv_del))) {
              add3(pos, iv, iv_del);
              if (out_inner_moved) *out_inner_moved = true;
            }
          }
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
      std::vector<float> cbary(static_cast<size_t>(nt) * 3);
      if (angelo_def_bvh_query(inner_bvh, cpts.data(), nt, max_r, cn.data(), cnm.data(), nullptr, ct.data(), cbary.data()) != 0) {
        if (out_ok) *out_ok = false;
        return resolved;
      }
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
        if (angelo_def_bvh_query(body_bvh, co.data(), nck, 0.0f, nullptr, bno.data(), sdo.data(), nullptr, nullptr) != 0 ||
            angelo_def_bvh_query(body_bvh, ci_p.data(), nck, 0.0f, nullptr, bni.data(), sdi.data(), nullptr, nullptr) != 0)
        {
          if (out_ok) *out_ok = false;
          return resolved;
        }
        std::vector<float> oc_acc(static_cast<size_t>(outer.vert_count) * 3, 0.0f);
        std::vector<uint32_t> oc_cnt(static_cast<size_t>(outer.vert_count), 0u);
        std::vector<float> ic_acc(symmetric ? static_cast<size_t>(inner.vert_count) * 3 : 0u, 0.0f);
        std::vector<uint32_t> ic_cnt(symmetric ? static_cast<size_t>(inner.vert_count) : 0u, 0u);
        for (int32_t m = 0; m < nck; ++m) {
          int32_t k = ck[m];
          Vec3 bn_o = load3(bno.data(), m);
          Vec3 bn = load3(bni.data(), m);
          bool far_h = (sdi[m] > far_body_m);
          Vec3 geom_fn = (has_in_sv && ct[k] >= 0 && ct[k] < in_sv.num_tris)
                             ? bvh_tri_normal(in_sv, ct[k])
                             : load3(cnm.data(), k);
          Vec3 push_n = bn;
          float ssep = 0.0f;
          if (polish_mode) {
            if (!far_h) {
              if (dot3(bn_o, bn) < min_ndot) continue;
              push_n = unit3_safe(bn_o + bn);
              if (len_sq3(push_n) < 0.25f) push_n = bn;
              ssep = sdo[m] - sdi[m];
            } else {
              const float side_min = (sdo[m] <= far_body_m) ? min_ndot : 0.0f;
              if (dot3(bn_o, bn) < side_min) continue;
              const Vec3 co_pt = load3(co.data(), m);
              const Vec3 ci_pt = load3(ci_p.data(), m);
              if (segment_crosses_body(body_bvh, co_pt, ci_pt)) continue;
              push_n = unit3_safe(geom_fn * in_outward_sign);
              if (len_sq3(push_n) < 0.25f) push_n = bn;
              ssep = dot3(co_pt - ci_pt, push_n);
            }
          } else {
            if (dot3(bn_o, bn) < min_ndot) continue;
            Vec3 in_fn = geom_fn;
            if (dot3(in_fn, bn) < 0.0f) in_fn = -in_fn;
            if (far_h) {
              Vec3 mix_n = bn * 0.78f + in_fn * 0.22f;
              float ml = len3(mix_n);
              if (ml > 1e-6f) push_n = mix_n * (1.0f / ml);
            }
            ssep = far_h ? dot3(load3(co.data(), m) - load3(ci_p.data(), m), push_n) : (sdo[m] - sdi[m]);
          }
          if (ssep < sep) {
            int32_t ti = tids[k];
            const float out_frac = symmetric ? 0.5f : 1.0f;
            Vec3 full_push = push_n * std::min(sep - ssep, sep * 2.0f);
            Vec3 push = full_push * out_frac;
            if (polish_mode && far_h && segment_crosses_body(body_bvh, load3(co.data(), m), load3(co.data(), m) + push)) {
              continue;
            }
            for (int c = 0; c < 3; ++c) {
              int32_t lv = all_tris[ti * 3 + c] - outer.vert_offset;
              if (lv >= 0 && lv < outer.vert_count) {
                add3(oc_acc.data(), lv, push);
                oc_cnt[lv] += 1u;
              }
            }
            if (symmetric && ct[k] >= 0 && ct[k] < inner.tri_count) {
              int32_t gtri = inner.tri_offset + ct[k];
              Vec3 in_push = full_push * -0.5f;
              if (!(polish_mode && far_h && segment_crosses_body(body_bvh, load3(ci_p.data(), m), load3(ci_p.data(), m) + in_push))) {
                for (int c = 0; c < 3; ++c) {
                  int32_t iv = all_tris[gtri * 3 + c];
                  int32_t ilv = iv - inner.vert_offset;
                  float bw = cbary[k * 3 + c];
                  float free_w = std::max(0.0f, 1.0f - pin_w[iv]);
                  if (ilv >= 0 && ilv < inner.vert_count && cloth_mask[iv] && free_w > 1e-6f && bw > 1e-6f) {
                    add3(ic_acc.data(), ilv, in_push * (bw * free_w));
                    ic_cnt[ilv] += 1u;
                  }
                }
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
        if (symmetric) {
          for (int32_t lv = 0; lv < inner.vert_count; ++lv) {
            if (ic_cnt[lv] > 0u) {
              add3(pos, inner.vert_offset + lv, load3(ic_acc.data(), lv) * (0.80f / static_cast<float>(ic_cnt[lv])));
              if (out_inner_moved) *out_inner_moved = true;
            }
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
    bool *inner_moved_out = nullptr, const AngeloDefBvh *outer_bvh_in = nullptr,
    bool symmetric = false, bool *out_ok = nullptr) {
  if (inner_moved_out) *inner_moved_out = false;
  if (out_ok) *out_ok = true;
  if (outer.tri_count <= 0 || inner.vert_count <= 0) return 0;
  BvhHandle owned_out_bvh;
  const AngeloDefBvh *out_bvh_ptr = outer_bvh_in;
  if (!out_bvh_ptr) {
    owned_out_bvh = build_layer_bvh(pos, outer, all_tris);
    out_bvh_ptr = owned_out_bvh.ptr;
  }
  if (!out_bvh_ptr) {
    if (out_ok) *out_ok = false;
    return 0;
  }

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
  std::vector<float> out_near(static_cast<size_t>(ni) * 3, 0.0f);
  std::vector<int32_t> out_tri(ni, -1);
  std::vector<float> out_bary(static_cast<size_t>(ni) * 3, 0.0f);
  if (angelo_def_bvh_query(out_bvh_ptr, i_pts.data(), ni, max_r,
                           out_near.data(), nullptr, nullptr, out_tri.data(), out_bary.data()) != 0)
  {
    if (out_ok) *out_ok = false;
    return 0;
  }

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

  std::vector<float> bni(static_cast<size_t>(nc) * 3, 0.0f), sdi(nc, 0.0f);
  std::vector<float> bno(static_cast<size_t>(nc) * 3, 0.0f), sdo(nc, 0.0f);
  if (angelo_def_bvh_query(body_bvh, ci_p.data(), nc, 0.0f, nullptr, bni.data(), sdi.data(), nullptr, nullptr) != 0 ||
      angelo_def_bvh_query(body_bvh, co_p.data(), nc, 0.0f, nullptr, bno.data(), sdo.data(), nullptr, nullptr) != 0)
  {
    if (out_ok) *out_ok = false;
    return 0;
  }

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

    /* Compress loose inner-layer folds into empty air above the body (50/50 for equal-order siblings). */
    float room_in = std::max(0.0f, sdi[m] - (inner.clearance + 0.0025f));
    float in_comp = std::min(deficit * (symmetric ? 0.50f : 0.85f), room_in);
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

ANGELO_DEF_API int32_t angelo_def_multilayer_solve_stateful_v3(
    const AngeloDefMultilayerDesc *desc,
    const float *init_vel,
    const float *bend_alpha,
    float *out_pos,
    float *out_vel,
    AngeloDefMultilayerResult *out_res,
    AngeloDefPrismStats *out_prism_stats) {
  using namespace angelo_def;
  const auto t_start = std::chrono::steady_clock::now();
  if (out_prism_stats) *out_prism_stats = {};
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
    const int32_t vlo = ld.vert_offset;
    const int32_t vhi = ld.vert_offset + ld.vert_count;
    for (int32_t k = 0; k < ld.tri_count; ++k) {
      const size_t base_t = static_cast<size_t>(ld.tri_offset + k) * 3;
      for (int c = 0; c < 3; ++c) {
        if (desc->tris[base_t + c] < vlo || desc->tris[base_t + c] >= vhi) return -1;
      }
    }
    for (int32_t k = 0; k < ld.edge_count; ++k) {
      const size_t base_e = static_cast<size_t>(ld.edge_offset + k) * 2;
      if (desc->edges[base_e + 0] < vlo || desc->edges[base_e + 0] >= vhi ||
          desc->edges[base_e + 1] < vlo || desc->edges[base_e + 1] >= vhi)
      {
        return -1;
      }
    }
    for (int32_t k = 0; k < ld.bend_count; ++k) {
      const size_t base_b = static_cast<size_t>(ld.bend_offset + k) * 2;
      if (desc->bends[base_b + 0] < vlo || desc->bends[base_b + 0] >= vhi ||
          desc->bends[base_b + 1] < vlo || desc->bends[base_b + 1] >= vhi)
      {
        return -1;
      }
    }
  }
  const size_t v3 = static_cast<size_t>(V) * 3;
  for (size_t i = 0; i < v3; ++i) {
    if (!std::isfinite(desc->init_pos[i])) return -1;
  }
  if (desc->pin_targets) {
    for (size_t i = 0; i < v3; ++i) {
      if (!std::isfinite(desc->pin_targets[i])) return -1;
    }
  }
  for (int32_t i = 0; i < V; ++i) {
    if (!std::isfinite(desc->inv_mass[i]) || desc->inv_mass[i] < 0.0f ||
        !std::isfinite(desc->pin_weights[i]))
    {
      return -1;
    }
  }
  if (init_vel) {
    for (size_t i = 0; i < v3; ++i) {
      if (!std::isfinite(init_vel[i])) return -1;
    }
  }
  for (size_t i = 0; i < static_cast<size_t>(desc->total_edges) * 2; ++i) {
    if (desc->edges[i] < 0 || desc->edges[i] >= V) return -1;
  }
  for (int32_t i = 0; i < desc->total_edges; ++i) {
    if (!std::isfinite(desc->edge_rest_len[i]) || !std::isfinite(desc->edge_alpha[i])) return -1;
  }
  for (size_t i = 0; i < static_cast<size_t>(desc->total_bends) * 2; ++i) {
    if (desc->bends[i] < 0 || desc->bends[i] >= V) return -1;
  }
  for (int32_t i = 0; i < desc->total_bends; ++i) {
    if (!std::isfinite(desc->bend_rest_len[i])) return -1;
  }
  for (size_t i = 0; i < static_cast<size_t>(desc->total_seams) * 2; ++i) {
    if (desc->seams[i] < 0 || desc->seams[i] >= V) return -1;
  }
  for (int32_t i = 0; i < desc->total_seams; ++i) {
    if (!std::isfinite(desc->seam_rest_len[i])) return -1;
  }
  for (size_t i = 0; i < static_cast<size_t>(desc->total_tris) * 3; ++i) {
    if (desc->tris[i] < 0 || desc->tris[i] >= V) return -1;
  }

  try {
  std::vector<int32_t> order(L);
  std::iota(order.begin(), order.end(), 0);
  std::stable_sort(order.begin(), order.end(), [&](int32_t a, int32_t b) {
    return desc->layers[a].layer_order < desc->layers[b].layer_order;
  });

  const float dt_sub = std::min(std::max(desc->dt_sub, 1e-5f), 1.0f / 180.0f);
  std::vector<float> pos(desc->init_pos, desc->init_pos + v3);
  std::vector<float> prev(v3, 0.0f);
  std::vector<float> vel(v3, 0.0f);
  if (init_vel) {
    for (size_t i = 0; i < v3; ++i) {
      vel[i] = init_vel[i] * dt_sub;
    }
  }

  /* Build per-constraint alpha arrays for bends and seams (edges already have per-edge edge_alpha). */
  std::vector<float> bend_alpha_arr(std::max<int32_t>(0, desc->total_bends), 0.0f);
  std::vector<float> seam_alpha_arr(std::max<int32_t>(0, desc->total_seams), 0.0f);
  if (bend_alpha && desc->total_bends > 0) {
    for (int32_t i = 0; i < desc->total_bends; ++i) {
      if (!std::isfinite(bend_alpha[i]) || bend_alpha[i] < 0.0f) return -1;
      bend_alpha_arr[i] = bend_alpha[i];
    }
  } else {
    for (int32_t li = 0; li < L; ++li) {
      const auto &ld = desc->layers[li];
      for (int32_t k = 0; k < ld.bend_count; ++k) {
        bend_alpha_arr[ld.bend_offset + k] = ld.bend_alpha;
      }
    }
  }
  for (int32_t li = 0; li < L; ++li) {
    const auto &ld = desc->layers[li];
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

  /* Persistent per-layer BVHs built once and refitted in-place in O(N) across substeps & polish. */
  std::vector<BvhHandle> layer_bvhs(L);
  std::vector<uint8_t> layer_bvh_dirty(L, 1);
  std::vector<uint8_t> layer_query_failed(L, 0u);

  const bool is_stateful = (init_vel != nullptr) || (out_vel != nullptr);
  /* Initial body + inter-layer projection BEFORE capturing pin targets (skipped on stateful continuation). */
  if (init_vel == nullptr) {
    for (int32_t s = 0; s < L; ++s) {
      const auto &ld = desc->layers[order[s]];
      bool b_ok = true;
      if (project_layer_body(pos.data(), nullptr, desc->cloth_mask, ld, desc->tris, desc->body_bvh, 0.0f, true, &b_ok) > 0) {
        layer_bvh_dirty[s] = 1;
      }
      if (!b_ok) layer_query_failed[s] = 1u;
      for (int32_t p = 0; p < s; ++p) {
        const auto &in_ld = desc->layers[order[p]];
        if (in_ld.tri_count <= 0) continue;
        const AngeloDefBvh *in_bvh = ensure_layer_bvh(
            layer_bvhs[p], layer_bvh_dirty[p], pos.data(), in_ld, desc->tris);
        if (!in_bvh) {
          layer_query_failed[s] = 1u;
          continue;
        }
        float sep = 0.5f * (in_ld.thickness + ld.thickness) + desc->layer_gap;
        bool sym = (in_ld.layer_order == ld.layer_order);
        bool in_moved = false;
        bool il_ok = true;
        int32_t bsd_cl = project_inter_layer_bsd(
            pos.data(), nullptr, desc->cloth_mask, desc->pin_weights,
            ld, in_ld, desc->tris, in_bvh, desc->body_bvh,
            sep, 0.0f, 0.0f, sym, true, &in_moved, false, &il_ok);
        if (!il_ok) layer_query_failed[s] = 1u;
        if (bsd_cl > 0) layer_bvh_dirty[s] = 1;
        if (in_moved) {
          bool in_ok = true;
          project_layer_body(pos.data(), nullptr, desc->cloth_mask, in_ld, desc->tris,
                             desc->body_bvh, 0.0f, false, &in_ok);
          if (!in_ok) layer_query_failed[p] = 1u;
          layer_bvh_dirty[p] = 1;
        }
      }
    }
  }

  std::vector<float> pin_targets = desc->pin_targets
      ? std::vector<float>(desc->pin_targets, desc->pin_targets + v3)
      : pos;

  /* Optional GPU context for coupled XPBD iterations (Metal on macOS, CUDA on NVIDIA, HIP/oneAPI via plugin).
   * backend_used is set ONLY after a GPU projection pass actually succeeds. */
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
  }
#elif defined(ANGELO_DEF_HAS_CUDA)
  struct CudaMlGuard {
    CudaMlContext *ptr = nullptr;
    ~CudaMlGuard() {
      if (ptr) cuda_ml_destroy(ptr);
    }
  } ml_cuda_guard;
  CudaMlContext *&ml_cuda = ml_cuda_guard.ptr;
  const bool want_cuda = (desc->backend_pref == ANGELO_DEF_BACKEND_CUDA) ||
                         (desc->backend_pref == ANGELO_DEF_BACKEND_AUTO && V >= 1024);
  if (want_cuda) {
    ml_cuda = cuda_ml_create(
        V, desc->inv_mass,
        desc->total_edges, desc->edges, desc->edge_rest_len, desc->edge_alpha,
        desc->total_bends, desc->bends, desc->bend_rest_len, bend_alpha_arr.data(),
        desc->total_seams, desc->seams, desc->seam_rest_len, seam_alpha_arr.data());
  }
#endif

  std::vector<float> dx_acc(v3, 0.0f);
  std::vector<uint32_t> deg_acc(V, 0u);
  std::vector<float> lam_e(std::max<int32_t>(1, desc->total_edges), 0.0f);
  std::vector<float> lam_b(std::max<int32_t>(1, desc->total_bends), 0.0f);
  std::vector<float> lam_s(std::max<int32_t>(1, desc->total_seams), 0.0f);

  const int32_t steps = std::max<int32_t>(0, desc->substeps);
  const int32_t iters = std::max<int32_t>(1, desc->xpbd_iters);
  const float dt2 = dt_sub * dt_sub;
  DrapeConstraints drape(*desc, dt2, bend_alpha);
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
  bool any_cpu_substep = false;
  int32_t gpu_backend_seen = ANGELO_DEF_BACKEND_CPU;
  std::vector<float> prev2(v3, 0.0f);
  const int32_t settle_start = (2 * steps) / 3;
  const float settle_span = static_cast<float>(std::max<int32_t>(1, steps - settle_start));

  for (int32_t step = 0; step < steps; ++step) {
    substeps_run = step + 1;
    if (step >= 1) {
      std::memcpy(prev2.data(), prev.data(), v3 * sizeof(float));
    }
    std::memcpy(prev.data(), pos.data(), v3 * sizeof(float));

    /* A. Gravity + damping (gentle settling ramp over last 1/3 of non-stateful drapes) + fractional pin tether */
    const float settle_t = (!is_stateful && steps >= 18 && step >= settle_start)
        ? std::min(1.0f, static_cast<float>(step - settle_start) / settle_span)
        : 0.0f;
    for (int32_t s = 0; s < L; ++s) {
      const auto &ld = desc->layers[order[s]];
      const float base_damp = std::max(0.30f, 1.0f - ld.damping);
      const float damp = std::max(0.12f, base_damp * (1.0f - 0.55f * settle_t));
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

    /* B. Coupled XPBD projection (Metal / CUDA / HIP / oneAPI GPU or multi-layer CPU) */
    bool gpu_ran = false;
#if defined(__APPLE__)
    if (ml_gpu) {
      if (metal_ml_xpbd_project(ml_gpu, pos.data(), iters, avg_s_boost, avg_b_boost, 1.15f)) {
        gpu_ran = true;
        backend_used = ANGELO_DEF_BACKEND_METAL;
      } else {
        metal_ml_destroy(ml_gpu);
        ml_gpu = nullptr;
        backend_used = ANGELO_DEF_BACKEND_CPU;
      }
    }
#elif defined(ANGELO_DEF_HAS_CUDA)
    if (ml_cuda) {
      if (cuda_ml_xpbd_project(ml_cuda, pos.data(), iters, avg_s_boost, avg_b_boost, 1.15f)) {
        gpu_ran = true;
        backend_used = ANGELO_DEF_BACKEND_CUDA;
      } else {
        cuda_ml_destroy(ml_cuda);
        ml_cuda = nullptr;
        backend_used = ANGELO_DEF_BACKEND_CPU;
      }
    }
#endif
    if (!gpu_ran && (desc->backend_pref == ANGELO_DEF_BACKEND_HIP ||
                     (desc->backend_pref == ANGELO_DEF_BACKEND_AUTO && V >= 1024)))
    {
      if (const AngeloDefGpuVTable *hip = angelo_def_hip_vtable()) {
        AngeloDefMlXpbdSolveV2Fn hip_v2 = angelo_def_hip_ml_xpbd_solve_v2();
        if (hip_v2) {
          if (hip_v2(desc, bend_alpha, pos.data(), iters, avg_s_boost, avg_b_boost, 1.15f)) {
            gpu_ran = true;
            backend_used = ANGELO_DEF_BACKEND_HIP;
          }
        } else if (!bend_alpha && hip->ml_xpbd_solve &&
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
        AngeloDefMlXpbdSolveV2Fn oa_v2 = angelo_def_oneapi_ml_xpbd_solve_v2();
        if (oa_v2) {
          if (oa_v2(desc, bend_alpha, pos.data(), iters, avg_s_boost, avg_b_boost, 1.15f)) {
            gpu_ran = true;
            backend_used = ANGELO_DEF_BACKEND_ONEAPI;
          }
        } else if (!bend_alpha && oa->ml_xpbd_solve &&
                   oa->ml_xpbd_solve(desc, pos.data(), iters, avg_s_boost, avg_b_boost, 1.15f))
        {
          gpu_ran = true;
          backend_used = ANGELO_DEF_BACKEND_ONEAPI;
        }
      }
    }
    if (!gpu_ran) {
      any_cpu_substep = true;
      backend_used = ANGELO_DEF_BACKEND_CPU;
      std::fill(lam_e.begin(), lam_e.end(), 0.0f);
      std::fill(lam_b.begin(), lam_b.end(), 0.0f);
      std::fill(lam_s.begin(), lam_s.end(), 0.0f);
      for (int32_t it = 0; it < iters; ++it) {
        cpu_distance_jacobi(pos.data(), V, desc->inv_mass, desc->seams, desc->seam_rest_len,
                            seam_alpha_arr.data(), desc->total_seams, lam_s.data(), dx_acc, deg_acc,
                            1.15f, 0.0f, 0.0f);
        cpu_distance_jacobi(pos.data(), V, desc->inv_mass, desc->edges, desc->edge_rest_len,
                            desc->edge_alpha, desc->total_edges, lam_e.data(), dx_acc, deg_acc,
                            avg_s_boost, 0.0f, 0.0f);
        cpu_distance_jacobi(pos.data(), V, desc->inv_mass, desc->bends, desc->bend_rest_len,
                            bend_alpha_arr.data(), desc->total_bends, lam_b.data(), dx_acc, deg_acc,
                            avg_b_boost, 0.82f, 1.18f);
      }
    } else {
      gpu_backend_seen = backend_used;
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

    /* D. Hard body contact + priority BSD inter-layer separation (in-place BVH refit) */
    {
      std::fill(layer_bvh_dirty.begin(), layer_bvh_dirty.end(), 1u);
      for (int32_t s = 0; s < L; ++s) {
        const auto &ld = desc->layers[order[s]];
        bool q_ok = true;
        if (project_layer_body(pos.data(), prev.data(), desc->cloth_mask, ld, desc->tris,
                               desc->body_bvh, ld.friction_skin, true, &q_ok) > 0)
        {
          layer_bvh_dirty[s] = 1;
        }
        if (!q_ok) layer_query_failed[s] = 1u;
        for (int32_t p = 0; p < s; ++p) {
          const auto &in_ld = desc->layers[order[p]];
          if (in_ld.tri_count <= 0) continue;
          const AngeloDefBvh *in_bvh = ensure_layer_bvh(
              layer_bvhs[p], layer_bvh_dirty[p], pos.data(), in_ld, desc->tris);
          if (!in_bvh) {
            layer_query_failed[s] = 1u;
            continue;
          }
          float sep = 0.5f * (in_ld.thickness + ld.thickness) + desc->layer_gap;
          float mu_c = 0.5f * (in_ld.friction_cloth + ld.friction_cloth);
          float m_ratio = ld.area_density / std::max(in_ld.area_density + ld.area_density, 1e-6f);
          bool sym = (in_ld.layer_order == ld.layer_order);
          bool in_moved = false;
          bool il_ok = true;
          int32_t cl = project_inter_layer_bsd(
              pos.data(), prev.data(), desc->cloth_mask, desc->pin_weights,
              ld, in_ld, desc->tris, in_bvh, desc->body_bvh,
              sep, mu_c, 0.12f * m_ratio, sym, true, &in_moved, false, &il_ok);
          if (!il_ok) layer_query_failed[s] = 1u;
          if (cl > 0) layer_bvh_dirty[s] = 1;
          if (in_moved) {
            bool in_ok = true;
            project_layer_body(pos.data(), nullptr, desc->cloth_mask, in_ld, desc->tris,
                               desc->body_bvh, 0.0f, true, &in_ok);
            if (!in_ok) layer_query_failed[p] = 1u;
            layer_bvh_dirty[p] = 1;
          }
        }
      }
    }

    /* E. Velocity update & convergence test (checks 2-substep parity drift when self-collision runs on even steps) */
    float max_disp2 = 0.0f;
    float max_disp2_2step = 0.0f;
    const bool check_2step = (desc->enable_self_vt_ee != 0) && (step >= 2) && ((step % 2) == 0);
    for (int32_t vi = 0; vi < V; ++vi) {
      Vec3 cur_p = load3(pos.data(), vi);
      Vec3 d = cur_p - load3(prev.data(), vi);
      store3(vel.data(), vi, d);
      if (desc->cloth_mask[vi]) {
        max_disp2 = std::max(max_disp2, len_sq3(d));
        if (check_2step) {
          max_disp2_2step = std::max(max_disp2_2step, len_sq3(cur_p - load3(prev2.data(), vi)));
        }
      }
    }
    const float eps2 = desc->convergence_eps * desc->convergence_eps;
    /* Cap 1-step amplitude at 4*eps so large collision-rebound limit cycles never false-converge. */
    const bool step_conv = (max_disp2 < eps2) ||
                           (check_2step && (max_disp2_2step < eps2) && (max_disp2 < 16.0f * eps2));
    if (!is_stateful && step + 1 >= min_settle && step_conv) {
      converged = 1;
      break;
    }
  }

  if (substeps_run > 0) {
    /* Report GPU only if every substep ran on GPU without mid-solve CPU fallback. */
    backend_used = any_cpu_substep ? ANGELO_DEF_BACKEND_CPU : gpu_backend_seen;
  }

  /* Final presentation polish (skipped on stateful frame-by-frame continuation when out_vel != nullptr
   * so returned positions and velocities stay strictly coherent across handoffs):
   * Phase 1: Taubin fairing + body projection + BSD + reciprocal inner compression across all layers.
   * Phase 2: Complete ordered-layer joint directional tri-vs-tri prism witness sweep (inner-to-outer)
   *          accumulating ALL inner parents simultaneously against one shared displacement budget,
   *          with coincident seam welding, hybrid body/mesh outward directions, same-side guards,
   *          one BVH refit per layer, and an independent final frozen-geometry residual scan. */
  AngeloDefPrismStats total_prism{};
  if (out_vel == nullptr && steps > 0) {
    std::vector<uint8_t> layer_failed(L, 0u);
    for (int32_t s = 0; s < L; ++s) {
      if (layer_query_failed[s]) layer_failed[s] = 1u;
    }
    std::vector<std::vector<uint8_t>> bnd_masks(L);
    for (int32_t s = 0; s < L; ++s) {
      compute_layer_boundary_mask(desc->layers[order[s]], desc->tris, bnd_masks[s]);
    }
    std::fill(layer_bvh_dirty.begin(), layer_bvh_dirty.end(), 1u);

    /* Phase 1: BSD + Taubin + reciprocal polish per layer. */
    for (int32_t s = 0; s < L; ++s) {
      const auto &ld = desc->layers[order[s]];
      taubin_fair_layer(pos.data(), desc->cloth_mask, desc->pin_weights, bnd_masks[s], ld, desc->edges, 4, 0.30f, -0.29f);
      if (ld.seam_count > 0 && desc->seams && desc->seam_rest_len) {
        std::fill(lam_s.begin() + ld.seam_offset, lam_s.begin() + ld.seam_offset + ld.seam_count, 0.0f);
        for (int32_t sp = 0; sp < 3; ++sp) {
          cpu_distance_jacobi(
              pos.data(), V, desc->inv_mass,
              desc->seams + static_cast<size_t>(ld.seam_offset) * 2,
              desc->seam_rest_len + ld.seam_offset,
              seam_alpha_arr.data() + ld.seam_offset,
              ld.seam_count, lam_s.data() + ld.seam_offset, dx_acc, deg_acc,
              1.0f, 0.0f, 0.0f);
        }
      }
      for (int32_t pass_i = 0; pass_i < 4; ++pass_i) {
        bool q_ok = true;
        project_layer_body(pos.data(), nullptr, desc->cloth_mask, ld, desc->tris,
                           desc->body_bvh, 0.0f, pass_i < 2, &q_ok);
        if (!q_ok) layer_failed[s] = 1u;
        if (pass_i == 1) {
          taubin_fair_layer(pos.data(), desc->cloth_mask, desc->pin_weights, bnd_masks[s], ld, desc->edges, 2, 0.22f, -0.21f);
          if (ld.seam_count > 0 && desc->seams && desc->seam_rest_len) {
            std::fill(lam_s.begin() + ld.seam_offset, lam_s.begin() + ld.seam_offset + ld.seam_count, 0.0f);
            cpu_distance_jacobi(
                pos.data(), V, desc->inv_mass,
                desc->seams + static_cast<size_t>(ld.seam_offset) * 2,
                desc->seam_rest_len + ld.seam_offset,
                seam_alpha_arr.data() + ld.seam_offset,
                ld.seam_count, lam_s.data() + ld.seam_offset, dx_acc, deg_acc,
                1.0f, 0.0f, 0.0f);
          }
        }
      }
      layer_bvh_dirty[s] = 1;
      if (s > 0) {
        for (int32_t sw = 0; sw < 14; ++sw) {
          bool use_cent = (sw < 6);
          int32_t moved = 0;
          for (int32_t p = 0; p < s; ++p) {
            const auto &in_ld = desc->layers[order[p]];
            if (in_ld.tri_count <= 0) continue;
            const AngeloDefBvh *in_bvh = ensure_layer_bvh(
                layer_bvhs[p], layer_bvh_dirty[p], pos.data(), in_ld, desc->tris);
            if (!in_bvh) {
              layer_failed[s] = 1u;
              continue;
            }
            float sep = 0.5f * (in_ld.thickness + ld.thickness) + desc->layer_gap;
            bool sym = (in_ld.layer_order == ld.layer_order);
            bool bsd_in_moved = false;
            bool il_ok = true;
            int32_t bsd_moved = project_inter_layer_bsd(
                pos.data(), nullptr, desc->cloth_mask, desc->pin_weights,
                ld, in_ld, desc->tris, in_bvh, desc->body_bvh,
                sep, 0.0f, 0.0f, sym, use_cent, &bsd_in_moved, true, &il_ok);
            if (!il_ok) layer_failed[s] = 1u;
            moved += bsd_moved;
            if (bsd_moved > 0) layer_bvh_dirty[s] = 1;
            if (bsd_in_moved) {
              bool in_ok = true;
              project_layer_body(pos.data(), nullptr, desc->cloth_mask, in_ld, desc->tris,
                                 desc->body_bvh, 0.0f, false, &in_ok);
              if (!in_ok) layer_failed[p] = 1u;
              layer_bvh_dirty[p] = 1;
            }
            const AngeloDefBvh *out_bvh = ensure_layer_bvh(
                layer_bvhs[s], layer_bvh_dirty[s], pos.data(), ld, desc->tris);
            bool rec_in_moved = false;
            bool rec_ok = true;
            int32_t rec_moved = push_outer_over_inner_verts(
                pos.data(), desc->cloth_mask, ld, in_ld, desc->tris, desc->body_bvh, sep, &rec_in_moved, out_bvh, sym, &rec_ok);
            if (!rec_ok) layer_failed[s] = 1u;
            moved += rec_moved;
            if (rec_moved > 0) layer_bvh_dirty[s] = 1;
            if (rec_in_moved) {
              bool in_ok = true;
              project_layer_body(pos.data(), nullptr, desc->cloth_mask, in_ld, desc->tris,
                                 desc->body_bvh, 0.0f, false, &in_ok);
              if (!in_ok) layer_failed[p] = 1u;
              layer_bvh_dirty[p] = 1;
            }
          }
          if (sw == 2 || sw == 5) {
            taubin_fair_layer(pos.data(), desc->cloth_mask, desc->pin_weights, bnd_masks[s], ld, desc->edges, 2, 0.24f, -0.23f);
            layer_bvh_dirty[s] = 1;
          }
          bool b_ok = true;
          if (project_layer_body(pos.data(), nullptr, desc->cloth_mask, ld, desc->tris,
                                 desc->body_bvh, 0.0f, false, &b_ok) > 0)
          {
            layer_bvh_dirty[s] = 1;
          }
          if (!b_ok) layer_failed[s] = 1u;
          if (!use_cent && moved == 0) break;
        }
        if (ld.seam_count > 0 && desc->seams && desc->seam_rest_len) {
          std::fill(lam_s.begin() + ld.seam_offset, lam_s.begin() + ld.seam_offset + ld.seam_count, 0.0f);
          for (int32_t sp = 0; sp < 3; ++sp) {
            cpu_distance_jacobi(
                pos.data(), V, desc->inv_mass,
                desc->seams + static_cast<size_t>(ld.seam_offset) * 2,
                desc->seam_rest_len + ld.seam_offset,
                seam_alpha_arr.data() + ld.seam_offset,
                ld.seam_count, lam_s.data() + ld.seam_offset, dx_acc, deg_acc,
                1.0f, 0.0f, 0.0f);
          }
          bool q_ok = true;
          project_layer_body(pos.data(), nullptr, desc->cloth_mask, ld, desc->tris,
                             desc->body_bvh, 0.0f, false, &q_ok);
          if (!q_ok) layer_failed[s] = 1u;
          layer_bvh_dirty[s] = 1;
        }
      }
    }

    /* Phase 2: Ordered inner-to-outer joint directional tri-vs-tri prism polish.
     * Runs after ALL layers finish Phase 1 so no later layer's BSD/reciprocal step can
     * shift an inner parent underneath an already-polished outer shell. */
    std::vector<std::vector<float>> layer_dirs(L);
    std::vector<uint8_t> phase2_moved(L, 0u);
    for (int32_t s = 0; s < L; ++s) {
      const auto &ld = desc->layers[order[s]];
      if (ld.vert_count <= 0 || ld.tri_count <= 0) {
        if (ld.vert_count > 0) layer_failed[s] = 1u;
        continue;
      }

      /* If any strictly inner layer shifted in Phase 2, sync BSD ordering first (covers
       * grazing/unsupported faces) before applying final monotone prism witness clearance. */
      bool any_parent_moved = false;
      for (int32_t p = 0; p < s; ++p) {
        if (phase2_moved[p]) { any_parent_moved = true; break; }
      }
      if (any_parent_moved) {
        for (int32_t sw = 0; sw < 6; ++sw) {
          int32_t sync_moved = 0;
          for (int32_t p = 0; p < s; ++p) {
            const auto &in_ld = desc->layers[order[p]];
            if (in_ld.tri_count <= 0 || in_ld.layer_order >= ld.layer_order) continue;
            const AngeloDefBvh *in_bvh = ensure_layer_bvh(
                layer_bvhs[p], layer_bvh_dirty[p], pos.data(), in_ld, desc->tris);
            if (!in_bvh) {
              layer_failed[s] = 1u;
              continue;
            }
            const float sep = 0.5f * (in_ld.thickness + ld.thickness) + desc->layer_gap;
            bool il_ok = true;
            sync_moved += project_inter_layer_bsd(
                pos.data(), nullptr, desc->cloth_mask, desc->pin_weights,
                ld, in_ld, desc->tris, in_bvh, desc->body_bvh,
                sep, 0.0f, 0.0f, false, false, nullptr, true, &il_ok);
            if (!il_ok) layer_failed[s] = 1u;
          }
          if (sync_moved > 0) {
            bool b_ok = true;
            project_layer_body(pos.data(), nullptr, desc->cloth_mask, ld, desc->tris,
                               desc->body_bvh, 0.0f, false, &b_ok);
            if (!b_ok) layer_failed[s] = 1u;
            layer_bvh_dirty[s] = 1;
            phase2_moved[s] = 1;
          } else {
            break;
          }
        }
      }

      bool ed_ok = true;
      compute_layer_escape_dirs(pos.data(), ld, desc->tris, desc->body_bvh, layer_dirs[s], &ed_ok);
      if (!ed_ok) layer_failed[s] = 1u;

      std::vector<PreparedPrismParent> parents;
      /* Conservative same-side body-vs-garment prism catches mid-edge ridge slices without crossing armpit creases. */
      if (desc->body_bvh) {
        PreparedPrismParent body_p;
        const float b_search = std::max(ld.clearance * 2.5f, 0.010f);
        if (prepare_prism_parent(desc->body_bvh, nullptr, true, 0.65f, ld.clearance, b_search, body_p)) {
          parents.push_back(std::move(body_p));
        } else {
          layer_failed[s] = 1u;
        }
      }
      /* Jointly include ALL strictly inner garment parents against one shared displacement budget.
       * Phase 1 BSD already cleared deep inversions; limit search_m so prism never leaps across armpit gaps. */
      for (int32_t p = 0; p < s; ++p) {
        const auto &in_ld = desc->layers[order[p]];
        if (in_ld.tri_count <= 0 || in_ld.layer_order >= ld.layer_order) continue;
        const AngeloDefBvh *in_bvh = ensure_layer_bvh(
            layer_bvhs[p], layer_bvh_dirty[p], pos.data(), in_ld, desc->tris);
        if (!in_bvh) {
          layer_failed[s] = 1u;
          continue;
        }
        if (layer_dirs[p].empty()) {
          bool pd_ok = true;
          compute_layer_escape_dirs(pos.data(), in_ld, desc->tris, desc->body_bvh, layer_dirs[p], &pd_ok);
          if (!pd_ok) layer_failed[p] = 1u;
        }
        const float sep = 0.5f * (in_ld.thickness + ld.thickness) + desc->layer_gap;
        const float search_m = std::max(sep * 3.0f, 0.015f);
        PreparedPrismParent gp;
        if (prepare_prism_parent(in_bvh, layer_dirs[p].data(), false, 0.55f, sep, search_m, gp)) {
          parents.push_back(std::move(gp));
        } else {
          layer_failed[s] = 1u;
        }
      }
      if (parents.empty()) {
        if (layer_failed[s]) total_prism.ran = 1;
        continue;
      }

      const int32_t nv = ld.vert_count;
      const int32_t nt = ld.tri_count;
      /* Contact has final priority over soft inferred pins; keep rigid islands (cloth_mask==0) locked. */
      std::vector<float> mob(static_cast<size_t>(nv), 0.0f);
      for (int32_t lv = 0; lv < nv; ++lv) {
        const int32_t gv = ld.vert_offset + lv;
        if (desc->cloth_mask[gv]) {
          mob[lv] = 1.0f;
        }
      }
      std::vector<int32_t> loc_tris(static_cast<size_t>(nt) * 3);
      for (size_t k = 0; k < static_cast<size_t>(nt) * 3; ++k) {
        loc_tris[k] = desc->tris[static_cast<size_t>(ld.tri_offset) * 3 + k] - ld.vert_offset;
      }
      std::vector<int32_t> weld_rep;
      build_layer_weld_rep(pos.data(), ld, desc->seams, desc->seam_rest_len, layer_dirs[s].data(), weld_rep);

      AngeloDefPrismStats pst{};
      float *layer_pos = pos.data() + static_cast<size_t>(ld.vert_offset) * 3;
      const int32_t prism_rc = run_prism_project_multi(
          parents, layer_pos, nv, loc_tris.data(), nt,
          layer_dirs[s].data(), mob.data(), weld_rep.data(),
          0.16f, 3, 6, layer_pos, &pst);
      if (prism_rc == 0) {
        if (pst.moved_verts > 0) {
          phase2_moved[s] = 1;
          bool b_ok = true;
          project_layer_body(
              pos.data(), nullptr, desc->cloth_mask, ld, desc->tris, desc->body_bvh, 0.0f, false, &b_ok);
          if (!b_ok) layer_failed[s] = 1u;
          layer_bvh_dirty[s] = 1;
        }
      } else {
        pst.ran = 1;
        layer_failed[s] = 1u;
      }
      /* Final BSD inter-layer invariant guard (always runs even if prism rejected a layer;
       * equal-order siblings use symmetric vertex + centroid separation). */
      if (s > 0) {
        for (int32_t sw = 0; sw < 14; ++sw) {
          int32_t fix_m = 0;
          for (int32_t p = 0; p < s; ++p) {
            const auto &in_ld = desc->layers[order[p]];
            if (in_ld.tri_count <= 0 || in_ld.layer_order > ld.layer_order) continue;
            const AngeloDefBvh *in_bvh = ensure_layer_bvh(
                layer_bvhs[p], layer_bvh_dirty[p], pos.data(), in_ld, desc->tris);
            if (!in_bvh) {
              layer_failed[s] = 1u;
              continue;
            }
            const float sep = 0.5f * (in_ld.thickness + ld.thickness) + desc->layer_gap;
            const bool sym = (in_ld.layer_order == ld.layer_order);
            bool in_moved = false;
            bool il_ok = true;
            fix_m += project_inter_layer_bsd(
                pos.data(), nullptr, desc->cloth_mask, desc->pin_weights,
                ld, in_ld, desc->tris, in_bvh, desc->body_bvh,
                sep, 0.0f, 0.0f, sym, sw < 3, &in_moved, true, &il_ok);
            if (!il_ok) layer_failed[s] = 1u;
            if (in_moved) {
              bool in_ok = true;
              project_layer_body(pos.data(), nullptr, desc->cloth_mask, in_ld, desc->tris,
                                 desc->body_bvh, 0.0f, false, &in_ok);
              if (!in_ok) layer_failed[p] = 1u;
              layer_bvh_dirty[p] = 1;
              phase2_moved[p] = 1;
            }
          }
          if (fix_m == 0) break;
          phase2_moved[s] = 1;
          bool b_ok = true;
          project_layer_body(pos.data(), nullptr, desc->cloth_mask, ld, desc->tris,
                             desc->body_bvh, 0.0f, false, &b_ok);
          if (!b_ok) layer_failed[s] = 1u;
          layer_bvh_dirty[s] = 1;
        }
      }
      /* Zero intermediate residual fields; final frozen-geometry pass below measures authoritative residuals. */
      pst.remaining_intersections = 0;
      pst.max_residual_m = 0.0f;
      pst.failed_layers = 0;
      accumulate_prism_stats(total_prism, pst);
    }

    /* Phase 3: Independent read-only residual verification on the final frozen geometry across ALL
     * layers (strictly-inner parents use directional+geometric verification; equal-order siblings
     * use strictly symmetric order-independent unsigned minimum clearance + crossing checks). */
    for (int32_t s = 0; s < L; ++s) {
      const auto &ld = desc->layers[order[s]];
      if (ld.vert_count <= 0 || ld.tri_count <= 0) continue;
      if (layer_bvh_dirty[s] || layer_dirs[s].empty()) {
        bool ed_ok = true;
        compute_layer_escape_dirs(pos.data(), ld, desc->tris, desc->body_bvh, layer_dirs[s], &ed_ok);
        if (!ed_ok) layer_failed[s] = 1u;
        if (!ensure_layer_bvh(layer_bvhs[s], layer_bvh_dirty[s], pos.data(), ld, desc->tris)) {
          layer_failed[s] = 1u;
        }
      }
    }
    for (int32_t s = 0; s < L; ++s) {
      const auto &ld = desc->layers[order[s]];
      if (ld.vert_count <= 0) continue;
      if (ld.tri_count <= 0) {
        layer_failed[s] = 1u;
        total_prism.ran = 1;
        total_prism.failed_layers += 1;
        continue;
      }
      std::vector<PreparedPrismParent> verify_parents;
      if (desc->body_bvh) {
        PreparedPrismParent bp;
        const float b_search = std::max(ld.clearance * 2.5f, 0.010f);
        if (prepare_prism_parent(desc->body_bvh, nullptr, true, 0.65f, ld.clearance, b_search, bp)) {
          verify_parents.push_back(std::move(bp));
        } else {
          layer_failed[s] = 1u;
        }
      }
      for (int32_t p = 0; p < L; ++p) {
        if (p == s) continue;
        const auto &in_ld = desc->layers[order[p]];
        if (in_ld.tri_count <= 0 || in_ld.layer_order > ld.layer_order) continue;
        const bool is_sibling = (in_ld.layer_order == ld.layer_order);
        if (is_sibling && p > s) continue; /* Check each unordered sibling pair once symmetrically. */
        const AngeloDefBvh *in_bvh = ensure_layer_bvh(
            layer_bvhs[p], layer_bvh_dirty[p], pos.data(), in_ld, desc->tris);
        if (!in_bvh) {
          layer_failed[s] = 1u;
          continue;
        }
        const float sep = 0.5f * (in_ld.thickness + ld.thickness) + desc->layer_gap;
        const float search_m = std::max(sep * 3.0f, 0.015f);
        PreparedPrismParent gp;
        if (prepare_prism_parent(in_bvh, is_sibling ? nullptr : layer_dirs[p].data(), false, 0.55f, sep, search_m, gp)) {
          gp.unsigned_sibling = is_sibling;
          verify_parents.push_back(std::move(gp));
        } else {
          layer_failed[s] = 1u;
        }
      }
      if (!verify_parents.empty()) {
        total_prism.ran = 1;
        const int32_t nv = ld.vert_count;
        const int32_t nt = ld.tri_count;
        std::vector<int32_t> loc_tris(static_cast<size_t>(nt) * 3);
        for (size_t k = 0; k < static_cast<size_t>(nt) * 3; ++k) {
          loc_tris[k] = desc->tris[static_cast<size_t>(ld.tri_offset) * 3 + k] - ld.vert_offset;
        }
        std::vector<Vec3> d_unit(static_cast<size_t>(nv));
        for (int32_t lv = 0; lv < nv; ++lv) d_unit[lv] = unit3_safe(load3(layer_dirs[s].data(), lv));
        int32_t rem_s = 0;
        float max_r_s = 0.0f;
        scan_prism_residuals(
            verify_parents, pos.data() + static_cast<size_t>(ld.vert_offset) * 3,
            loc_tris.data(), nt, d_unit.data(), rem_s, max_r_s);
        total_prism.remaining_intersections += rem_s;
        total_prism.max_residual_m = std::max(total_prism.max_residual_m, max_r_s);
      }
      if (layer_failed[s]) {
        total_prism.ran = 1;
        total_prism.failed_layers += 1;
      }
    }
  } else {
    for (int32_t s = 0; s < L; ++s) {
      if (layer_query_failed[s]) total_prism.failed_layers += 1;
    }
  }

#if defined(__APPLE__)
  if (ml_gpu) {
    metal_ml_destroy(ml_gpu);
    ml_gpu = nullptr;
  }
#elif defined(ANGELO_DEF_HAS_CUDA)
  if (ml_cuda) {
    cuda_ml_destroy(ml_cuda);
    ml_cuda = nullptr;
  }
#endif

  for (size_t i = 0; i < v3; ++i) {
    if (!std::isfinite(pos[i])) return -2;
  }
  std::memcpy(out_pos, pos.data(), v3 * sizeof(float));
  if (out_vel) {
    const float inv_dt = 1.0f / dt_sub;
    for (size_t i = 0; i < v3; ++i) {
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
  if (out_prism_stats) *out_prism_stats = total_prism;
  return 0;
  } catch (...) {
    return -1;
  }
}

ANGELO_DEF_API int32_t angelo_def_multilayer_solve_stateful_v2(
    const AngeloDefMultilayerDesc *desc,
    const float *init_vel,
    float *out_pos,
    float *out_vel,
    AngeloDefMultilayerResult *out_res,
    AngeloDefPrismStats *out_prism_stats) {
  return angelo_def_multilayer_solve_stateful_v3(
      desc, init_vel, nullptr, out_pos, out_vel, out_res, out_prism_stats);
}

ANGELO_DEF_API int32_t angelo_def_multilayer_solve_stateful(
    const AngeloDefMultilayerDesc *desc,
    const float *init_vel,
    float *out_pos,
    float *out_vel,
    AngeloDefMultilayerResult *out_res) {
  return angelo_def_multilayer_solve_stateful_v3(
      desc, init_vel, nullptr, out_pos, out_vel, out_res, nullptr);
}

ANGELO_DEF_API int32_t angelo_def_multilayer_solve(
    const AngeloDefMultilayerDesc *desc,
    float *out_pos,
    AngeloDefMultilayerResult *out_res) {
  return angelo_def_multilayer_solve_stateful_v3(
      desc, nullptr, nullptr, out_pos, nullptr, out_res, nullptr);
}

ANGELO_DEF_API int32_t angelo_def_layer_prism_project_v2(
    const AngeloDefBvh *inner_bvh,
    const float *inner_dirs,
    const float *outer_verts,
    int32_t num_outer_verts,
    const int32_t *outer_tris,
    int32_t num_outer_tris,
    const float *escape_dirs,
    const float *movable_weights,
    const int32_t *weld_rep,
    float gap_m,
    float search_m,
    float slope,
    int32_t max_passes,
    int32_t smooth_iters,
    float *out_verts,
    AngeloDefPrismStats *out_stats) {
  try {
    if (!std::isfinite(gap_m) || !std::isfinite(search_m) ||
        gap_m < 0.0f || gap_m > 0.25f || search_m <= 0.0f || search_m > 1.0f)
    {
      return -2;
    }
    angelo_def::PreparedPrismParent parent;
    if (!angelo_def::prepare_prism_parent(inner_bvh, inner_dirs, false, 0.35f, gap_m, search_m, parent)) {
      return inner_dirs ? -3 : -1;
    }
    std::vector<angelo_def::PreparedPrismParent> parents;
    parents.push_back(std::move(parent));
    return angelo_def::run_prism_project_multi(
        parents, outer_verts, num_outer_verts, outer_tris, num_outer_tris,
        escape_dirs, movable_weights, weld_rep, slope,
        max_passes, smooth_iters, out_verts, out_stats);
  } catch (...) {
    return -4;
  }
}

ANGELO_DEF_API int32_t angelo_def_layer_prism_project(
    const AngeloDefBvh *inner_bvh,
    const float *outer_verts,
    int32_t num_outer_verts,
    const int32_t *outer_tris,
    int32_t num_outer_tris,
    const float *escape_dirs,
    const float *movable_weights,
    const int32_t *weld_rep,
    float gap_m,
    float search_m,
    float slope,
    int32_t max_passes,
    int32_t smooth_iters,
    float *out_verts,
    AngeloDefPrismStats *out_stats) {
  return angelo_def_layer_prism_project_v2(
      inner_bvh, nullptr, outer_verts, num_outer_verts, outer_tris, num_outer_tris,
      escape_dirs, movable_weights, weld_rep, gap_m, search_m, slope,
      max_passes, smooth_iters, out_verts, out_stats);
}

ANGELO_DEF_API int32_t angelo_def_layer_unsigned_clearance_scan(
    const AngeloDefBvh *inner_bvh,
    const float *outer_verts,
    int32_t num_outer_verts,
    const int32_t *outer_tris,
    int32_t num_outer_tris,
    float gap_m,
    AngeloDefPrismStats *out_stats) {
  try {
    if (!inner_bvh || !outer_verts || !outer_tris || !out_stats ||
        num_outer_verts <= 0 || num_outer_tris <= 0)
    {
      return -1;
    }
    if (!std::isfinite(gap_m) || gap_m < 0.0f || gap_m > 0.25f) return -2;
    for (size_t k = 0; k < static_cast<size_t>(num_outer_verts) * 3; ++k) {
      if (!std::isfinite(outer_verts[k])) return -3;
    }
    for (size_t k = 0; k < static_cast<size_t>(num_outer_tris) * 3; ++k) {
      if (outer_tris[k] < 0 || outer_tris[k] >= num_outer_verts) return -3;
    }
    angelo_def::PreparedPrismParent parent;
    if (!angelo_def::prepare_prism_parent(
            inner_bvh, nullptr, false, 0.0f, gap_m, std::max(gap_m, 1e-4f), parent))
    {
      return -1;
    }
    parent.unsigned_sibling = true;
    std::vector<angelo_def::PreparedPrismParent> parents;
    parents.push_back(std::move(parent));
    std::vector<angelo_def::Vec3> dummy_dirs(
        static_cast<size_t>(num_outer_verts), angelo_def::make_v3(0.0f, 0.0f, 1.0f));
    AngeloDefPrismStats st{};
    st.ran = 1;
    angelo_def::scan_prism_residuals(
        parents, outer_verts, outer_tris, num_outer_tris, dummy_dirs.data(),
        st.remaining_intersections, st.max_residual_m);
    *out_stats = st;
    return 0;
  } catch (...) {
    return -4;
  }
}

} /* extern "C" */
