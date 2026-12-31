/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later
 *
 * Clean-room meshlet-knn spatio-temporal broadphase & fixed-width topology filters
 * (MIT-licensed algorithm by LuckyIYI/fast-collision-detection; see THIRD_PARTY_NOTICES.md). */

#pragma once

#include "deformable_internal.h"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <numeric>
#include <unordered_map>
#include <vector>

namespace angelo_def {
namespace meshlet_detail {

inline Vec3 ml_load3(const float *p, int32_t i) {
  const float *q = p + static_cast<size_t>(i) * 3;
  return {q[0], q[1], q[2]};
}

inline uint32_t expand_bits10(uint32_t v) {
  v = (v | (v << 16)) & 0x030000FFu;
  v = (v | (v << 8)) & 0x0300F00Fu;
  v = (v | (v << 4)) & 0x030C30C3u;
  v = (v | (v << 2)) & 0x09249249u;
  return v;
}

inline uint32_t morton3d(float x, float y, float z) {
  uint32_t ix = static_cast<uint32_t>(std::max(0.0f, std::min(1023.0f, x * 1023.0f)));
  uint32_t iy = static_cast<uint32_t>(std::max(0.0f, std::min(1023.0f, y * 1023.0f)));
  uint32_t iz = static_cast<uint32_t>(std::max(0.0f, std::min(1023.0f, z * 1023.0f)));
  return (expand_bits10(ix) << 2) | (expand_bits10(iy) << 1) | expand_bits10(iz);
}

inline Vec3 ml_closest_point_tri(Vec3 a, Vec3 b, Vec3 c, Vec3 p) {
  Vec3 ab = b - a, ac = c - a, bc = c - b;
  float len_ab2 = len_sq3(ab), len_ac2 = len_sq3(ac), len_bc2 = len_sq3(bc);
  float scale2 = std::max({len_ab2, len_ac2, len_bc2});
  if (scale2 <= 1e-24f) return a;
  Vec3 cross_n = cross3(ab, ac);
  if (len_sq3(cross_n) <= 1e-12f * scale2 * scale2) {
    /* Degenerate/collinear triangle: project onto each live segment and pick nearest. */
    auto proj_seg = [&](Vec3 s0, Vec3 s1, float l2) -> Vec3 {
      if (l2 <= 1e-24f) return s0;
      float t = std::max(0.0f, std::min(1.0f, dot3(p - s0, s1 - s0) / l2));
      return s0 + (s1 - s0) * t;
    };
    Vec3 q0 = proj_seg(a, b, len_ab2);
    Vec3 q1 = proj_seg(a, c, len_ac2);
    Vec3 q2 = proj_seg(b, c, len_bc2);
    float d0 = len_sq3(p - q0), d1s = len_sq3(p - q1), d2s = len_sq3(p - q2);
    if (d1s < d0) { q0 = q1; d0 = d1s; }
    if (d2s < d0) { q0 = q2; }
    return q0;
  }
  Vec3 ap = p - a;
  float d1 = dot3(ab, ap), d2 = dot3(ac, ap);
  if (d1 <= 0.0f && d2 <= 0.0f) return a;
  Vec3 bp = p - b;
  float d3 = dot3(ab, bp), d4 = dot3(ac, bp);
  if (d3 >= 0.0f && d4 <= d3) return b;
  float vc = d1 * d4 - d3 * d2;
  if (vc <= 0.0f && d1 >= 0.0f && d3 <= 0.0f) {
    return a + ab * (d1 / std::max(d1 - d3, 1e-30f));
  }
  Vec3 cp = p - c;
  float d5 = dot3(ab, cp), d6 = dot3(ac, cp);
  if (d6 >= 0.0f && d5 <= d6) return c;
  float vb = d5 * d2 - d1 * d6;
  if (vb <= 0.0f && d2 >= 0.0f && d6 <= 0.0f) {
    return a + ac * (d2 / std::max(d2 - d6, 1e-30f));
  }
  float va = d3 * d6 - d5 * d4;
  if (va <= 0.0f && (d4 - d3) >= 0.0f && (d5 - d6) >= 0.0f) {
    float w = (d4 - d3) / std::max((d4 - d3) + (d5 - d6), 1e-30f);
    return b + bc * w;
  }
  float denom = 1.0f / std::max(va + vb + vc, 1e-30f);
  float v = vb * denom, w = vc * denom;
  return a + ab * v + ac * w;
}

inline float ml_closest_ee_dist2(Vec3 p1, Vec3 q1, Vec3 p2, Vec3 q2) {
  Vec3 d1 = q1 - p1, d2 = q2 - p2, r = p1 - p2;
  float a = dot3(d1, d1), e = dot3(d2, d2), f = dot3(d2, r);
  float s = 0.0f, t = 0.0f;
  if (a <= 1e-18f && e <= 1e-18f) {
    return len_sq3(r);
  } else if (a <= 1e-18f) {
    t = std::max(0.0f, std::min(1.0f, f / e));
  } else {
    float c = dot3(d1, r);
    if (e <= 1e-18f) {
      s = std::max(0.0f, std::min(1.0f, -c / a));
    } else {
      float b = dot3(d1, d2);
      float denom = a * e - b * b;
      s = (denom > 1e-7f * a * e) ? std::max(0.0f, std::min(1.0f, (b * f - c * e) / denom)) : 0.0f;
      t = (b * s + f) / e;
      if (t < 0.0f) {
        t = 0.0f;
        s = std::max(0.0f, std::min(1.0f, -c / a));
      } else if (t > 1.0f) {
        t = 1.0f;
        s = std::max(0.0f, std::min(1.0f, (b - c) / a));
      }
    }
  }
  Vec3 cp1 = p1 + d1 * s;
  Vec3 cp2 = p2 + d2 * t;
  return len_sq3(cp1 - cp2);
}

inline bool box_contains_point(const MeshletBox &b, Vec3 p) {
  return p.x >= b.bmin[0] && p.x <= b.bmax[0] &&
         p.y >= b.bmin[1] && p.y <= b.bmax[1] &&
         p.z >= b.bmin[2] && p.z <= b.bmax[2];
}

inline bool box_overlaps_seg(const MeshletBox &b, Vec3 pa, Vec3 pb) {
  float smin_x = std::min(pa.x, pb.x), smax_x = std::max(pa.x, pb.x);
  if (smax_x < b.bmin[0] || smin_x > b.bmax[0]) return false;
  float smin_y = std::min(pa.y, pb.y), smax_y = std::max(pa.y, pb.y);
  if (smax_y < b.bmin[1] || smin_y > b.bmax[1]) return false;
  float smin_z = std::min(pa.z, pb.z), smax_z = std::max(pa.z, pb.z);
  return !(smax_z < b.bmin[2] || smin_z > b.bmax[2]);
}

inline bool is_tri_excluded(const MeshletKnnState &ml, int32_t vi, int32_t ti) {
  int32_t beg = ml.vert_excl_off[vi];
  int32_t end = ml.vert_excl_off[vi + 1];
  for (int32_t k = beg; k < end; ++k) {
    if (ml.vert_excl_tris[k] == ti) return true;
  }
  return false;
}

inline bool is_edge_excluded(const MeshletKnnState &ml, int32_t ei, int32_t ej) {
  int32_t beg = ml.edge_excl_off[ei];
  int32_t end = ml.edge_excl_off[ei + 1];
  for (int32_t k = beg; k < end; ++k) {
    if (ml.edge_excl_edges[k] == ej) return true;
  }
  return false;
}

template<int K>
inline void insert_topk(int32_t idx, float d2, int32_t best_id[K], float best_d2[K]) {
  for (int i = 0; i < K; ++i) {
    if (best_id[i] == idx) {
      if (d2 < best_d2[i]) best_d2[i] = d2;
      return;
    }
  }
  if (d2 > best_d2[K - 1] + 1e-10f) return;
  if (std::abs(d2 - best_d2[K - 1]) <= 1e-10f && (best_id[K - 1] >= 0 && idx >= best_id[K - 1])) return;
  int pos = K - 1;
  while (pos > 0) {
    bool better = (d2 < best_d2[pos - 1] - 1e-10f) ||
                  (std::abs(d2 - best_d2[pos - 1]) <= 1e-10f && (best_id[pos - 1] < 0 || idx < best_id[pos - 1]));
    if (!better) break;
    best_d2[pos] = best_d2[pos - 1];
    best_id[pos] = best_id[pos - 1];
    --pos;
  }
  best_d2[pos] = d2;
  best_id[pos] = idx;
}

} /* namespace meshlet_detail */

inline void build_meshlet_knn_state(CoreState &st) {
  using namespace meshlet_detail;
  auto &ml = st.meshlet;
  const int32_t V = st.num_verts;
  const int32_t F = st.num_tris;
  const int32_t E = st.num_edges;

  ml = MeshletKnnState{};
  if (V <= 0) return;

  /* 1. Vertex fixed-width 1-ring graph (vertGraph8). */
  ml.vert_graph8.assign(static_cast<size_t>(V) * 8, -1);
  if (static_cast<int32_t>(st.csr_row_ptr.size()) == V + 1) {
    for (int32_t v = 0; v < V; ++v) {
      int32_t slot = 0;
      for (int32_t k = st.csr_row_ptr[v]; k < st.csr_row_ptr[v + 1] && slot < 8; ++k) {
        int32_t nb = st.csr_nbrs[k];
        if (nb != v && nb >= 0 && nb < V) {
          ml.vert_graph8[static_cast<size_t>(v) * 8 + slot++] = nb;
        }
      }
    }
  }

  /* 2. Vertex -> incident faces + edge-sharing faceAdj4. */
  std::vector<std::vector<int32_t>> v2f(V);
  if (F > 0 && static_cast<int32_t>(st.tris.size()) >= F * 3) {
    for (int32_t f = 0; f < F; ++f) {
      for (int c = 0; c < 3; ++c) {
        int32_t v = st.tris[static_cast<size_t>(f) * 3 + c];
        if (v >= 0 && v < V) v2f[v].push_back(f);
      }
    }
  }

  ml.face_adj4.assign(static_cast<size_t>(std::max(1, F)) * 4, -1);
  if (F > 0) {
    std::unordered_map<uint64_t, std::vector<int32_t>> edge_tris;
    edge_tris.reserve(static_cast<size_t>(F) * 2);
    for (int32_t f = 0; f < F; ++f) {
      int32_t t[3] = {st.tris[f * 3 + 0], st.tris[f * 3 + 1], st.tris[f * 3 + 2]};
      for (int c = 0; c < 3; ++c) {
        int32_t a = t[c], b = t[(c + 1) % 3];
        if (a > b) std::swap(a, b);
        uint64_t key = (static_cast<uint64_t>(a) << 32) | static_cast<uint32_t>(b);
        edge_tris[key].push_back(f);
      }
    }
    for (int32_t f = 0; f < F; ++f) {
      int32_t slot = 0;
      int32_t t[3] = {st.tris[f * 3 + 0], st.tris[f * 3 + 1], st.tris[f * 3 + 2]};
      for (int c = 0; c < 3 && slot < 4; ++c) {
        int32_t a = t[c], b = t[(c + 1) % 3];
        if (a > b) std::swap(a, b);
        uint64_t key = (static_cast<uint64_t>(a) << 32) | static_cast<uint32_t>(b);
        for (int32_t nf : edge_tris[key]) {
          if (nf != f) {
            bool dup = false;
            for (int32_t q = 0; q < slot; ++q) {
              if (ml.face_adj4[f * 4 + q] == nf) { dup = true; break; }
            }
            if (!dup) {
              ml.face_adj4[f * 4 + slot++] = nf;
              if (slot >= 4) break;
            }
          }
        }
      }
    }
  }

  /* 3. Edge -> incident edges (edgeAdj8). */
  ml.edge_adj8.assign(static_cast<size_t>(std::max(1, E)) * 8, -1);
  if (E > 0 && static_cast<int32_t>(st.edges.size()) >= E * 2) {
    std::vector<std::vector<int32_t>> v2e(V);
    for (int32_t e = 0; e < E; ++e) {
      int32_t a = st.edges[e * 2 + 0], b = st.edges[e * 2 + 1];
      if (a >= 0 && a < V) v2e[a].push_back(e);
      if (b >= 0 && b < V) v2e[b].push_back(e);
    }
    for (int32_t e = 0; e < E; ++e) {
      int32_t a = st.edges[e * 2 + 0], b = st.edges[e * 2 + 1];
      int32_t slot = 0;
      for (int32_t end_v : {a, b}) {
        if (end_v < 0 || end_v >= V) continue;
        for (int32_t ne : v2e[end_v]) {
          if (ne == e) continue;
          bool dup = false;
          for (int32_t q = 0; q < slot; ++q) {
            if (ml.edge_adj8[e * 8 + q] == ne) { dup = true; break; }
          }
          if (!dup) {
            ml.edge_adj8[e * 8 + slot++] = ne;
            if (slot >= 8) break;
          }
        }
        if (slot >= 8) break;
      }
    }
  }

  /* 4. Precompute 1-ring/2-ring rest crease exclusion triangles & edges (resolution-adaptive for 5 mm high-res cloth). */
  float crease_r = 0.011f;
  if (E > 0 && static_cast<int32_t>(st.edge_rest_len.size()) >= E) {
    std::vector<float> lens;
    lens.reserve(E);
    for (int32_t e = 0; e < E; ++e) {
      if (st.edge_rest_len[e] > 1e-6f) lens.push_back(st.edge_rest_len[e]);
    }
    if (!lens.empty()) {
      auto mid = lens.begin() + lens.size() / 2;
      std::nth_element(lens.begin(), mid, lens.end());
      crease_r = std::max(0.0045f, std::min(0.012f, (*mid) * 1.15f));
    }
  }
  const float kCreaseR2 = crease_r * crease_r;
  /* Build symmetric stitch adjacency so closing seams never fight VT/EE self-collision or DAT. */
  std::vector<std::vector<int32_t>> stitch_nbrs(V);
  for (int32_t si = 0; si < st.num_stitches; ++si) {
    if (static_cast<size_t>(si) < st.stitch_scale.size() && st.stitch_scale[si] <= 1e-4f) continue;
    int32_t sa = st.stitches[si * 2 + 0], sb = st.stitches[si * 2 + 1];
    if (sa >= 0 && sa < V && sb >= 0 && sb < V && sa != sb) {
      stitch_nbrs[sa].push_back(sb);
      stitch_nbrs[sb].push_back(sa);
    }
  }
  ml.vert_excl_off.assign(V + 1, 0);
  if (F > 0 && static_cast<int32_t>(st.pos.size()) >= V * 3) {
    std::vector<int32_t> scratch;
    scratch.reserve(48);
    for (int32_t v = 0; v < V; ++v) {
      ml.vert_excl_off[v] = static_cast<int32_t>(ml.vert_excl_tris.size());
      scratch.clear();
      Vec3 pv = ml_load3(st.pos.data(), v);
      for (int32_t s = 0; s < 8; ++s) {
        int32_t nb = ml.vert_graph8[static_cast<size_t>(v) * 8 + s];
        if (nb < 0) break;
        for (int32_t fi : v2f[nb]) {
          int32_t t0 = st.tris[fi * 3 + 0], t1 = st.tris[fi * 3 + 1], t2 = st.tris[fi * 3 + 2];
          if (v == t0 || v == t1 || v == t2) continue;
          Vec3 cp = ml_closest_point_tri(ml_load3(st.pos.data(), t0),
                                         ml_load3(st.pos.data(), t1),
                                         ml_load3(st.pos.data(), t2), pv);
          if (len_sq3(pv - cp) < kCreaseR2) {
            scratch.push_back(fi);
          }
        }
      }
      /* Unconditionally exclude triangles across active stitches (partners start far apart before sewing). */
      if (!stitch_nbrs[v].empty()) {
        for (int32_t sn : stitch_nbrs[v]) {
          for (int32_t fi : v2f[sn]) {
            int32_t t0 = st.tris[fi * 3 + 0], t1 = st.tris[fi * 3 + 1], t2 = st.tris[fi * 3 + 2];
            if (v != t0 && v != t1 && v != t2) scratch.push_back(fi);
          }
        }
        for (int32_t s = 0; s < 8; ++s) {
          int32_t nb = ml.vert_graph8[static_cast<size_t>(v) * 8 + s];
          if (nb < 0) break;
          for (int32_t nb_s : stitch_nbrs[nb]) {
            for (int32_t fi : v2f[nb_s]) {
              int32_t t0 = st.tris[fi * 3 + 0], t1 = st.tris[fi * 3 + 1], t2 = st.tris[fi * 3 + 2];
              if (v != t0 && v != t1 && v != t2) scratch.push_back(fi);
            }
          }
        }
      }
      if (!scratch.empty()) {
        std::sort(scratch.begin(), scratch.end());
        scratch.erase(std::unique(scratch.begin(), scratch.end()), scratch.end());
        ml.vert_excl_tris.insert(ml.vert_excl_tris.end(), scratch.begin(), scratch.end());
      }
    }
    ml.vert_excl_off[V] = static_cast<int32_t>(ml.vert_excl_tris.size());
  }
  ml.edge_excl_off.assign(E + 1, 0);
  if (E > 0 && static_cast<int32_t>(st.pos.size()) >= V * 3 &&
      static_cast<int32_t>(st.csr_row_ptr.size()) == V + 1) {
    const float kEdgeCreaseR2 = kCreaseR2;
    std::vector<int32_t> es;
    es.reserve(32);
    std::vector<std::vector<int32_t>> v2e_full(V);
    for (int32_t e = 0; e < E; ++e) {
      int32_t a = st.edges[e * 2 + 0], b = st.edges[e * 2 + 1];
      if (a >= 0 && a < V) v2e_full[a].push_back(e);
      if (b >= 0 && b < V) v2e_full[b].push_back(e);
    }
    for (int32_t e = 0; e < E; ++e) {
      ml.edge_excl_off[e] = static_cast<int32_t>(ml.edge_excl_edges.size());
      es.clear();
      int32_t a0 = st.edges[e * 2 + 0], a1 = st.edges[e * 2 + 1];
      Vec3 pa = ml_load3(st.pos.data(), a0), pb = ml_load3(st.pos.data(), a1);
      for (int32_t ev0 : {a0, a1}) {
        if (ev0 < 0 || ev0 >= V) continue;
        for (int32_t k = st.csr_row_ptr[ev0]; k < st.csr_row_ptr[ev0 + 1]; ++k) {
          int32_t mid_v = st.csr_nbrs[k];
          if (mid_v < 0 || mid_v >= V) continue;
          for (int32_t ej : v2e_full[mid_v]) {
            if (ej <= e) continue;
            int32_t b0 = st.edges[ej * 2 + 0], b1 = st.edges[ej * 2 + 1];
            if (a0 == b0 || a0 == b1 || a1 == b0 || a1 == b1) continue;
            if (ml_closest_ee_dist2(pa, pb, ml_load3(st.pos.data(), b0), ml_load3(st.pos.data(), b1)) < kEdgeCreaseR2) {
              es.push_back(ej);
            }
          }
        }
        /* Unconditionally exclude edges incident to stitched partner vertices across seams. */
        for (int32_t sn : stitch_nbrs[ev0]) {
          for (int32_t ej : v2e_full[sn]) {
            if (ej <= e) continue;
            int32_t b0 = st.edges[ej * 2 + 0], b1 = st.edges[ej * 2 + 1];
            if (a0 == b0 || a0 == b1 || a1 == b0 || a1 == b1) continue;
            es.push_back(ej);
          }
        }
      }
      if (!es.empty()) {
        std::sort(es.begin(), es.end());
        es.erase(std::unique(es.begin(), es.end()), es.end());
        ml.edge_excl_edges.insert(ml.edge_excl_edges.end(), es.begin(), es.end());
      }
    }
    ml.edge_excl_off[E] = static_cast<int32_t>(ml.edge_excl_edges.size());
  }

  /* 5. Morton Z-curve sort & <=32F / <=32V meshlet packing. */
  Vec3 g_min = ml_load3(st.pos.data(), 0), g_max = g_min;
  for (int32_t v = 1; v < V; ++v) {
    Vec3 p = ml_load3(st.pos.data(), v);
    g_min.x = std::min(g_min.x, p.x); g_min.y = std::min(g_min.y, p.y); g_min.z = std::min(g_min.z, p.z);
    g_max.x = std::max(g_max.x, p.x); g_max.y = std::max(g_max.y, p.y); g_max.z = std::max(g_max.z, p.z);
  }
  Vec3 span{std::max(1e-5f, g_max.x - g_min.x),
            std::max(1e-5f, g_max.y - g_min.y),
            std::max(1e-5f, g_max.z - g_min.z)};

  if (F > 0) {
    std::vector<std::pair<uint32_t, int32_t>> tri_codes(F);
    for (int32_t f = 0; f < F; ++f) {
      Vec3 c = (ml_load3(st.pos.data(), st.tris[f * 3 + 0]) +
                ml_load3(st.pos.data(), st.tris[f * 3 + 1]) +
                ml_load3(st.pos.data(), st.tris[f * 3 + 2])) * (1.0f / 3.0f);
      tri_codes[f] = {morton3d((c.x - g_min.x) / span.x, (c.y - g_min.y) / span.y, (c.z - g_min.z) / span.z), f};
    }
    std::sort(tri_codes.begin(), tri_codes.end(),
              [](const auto &a, const auto &b) { return a.first < b.first; });

    ml.ml_tris.reserve(F);
    int32_t local_verts[32];
    int32_t lv_cnt = 0;
    int32_t cur_off = 0, cur_cnt = 0;
    auto flush_tri_meshlet = [&]() {
      if (cur_cnt <= 0) return;
      ml.ml_tri_off.push_back(cur_off);
      ml.ml_tri_cnt.push_back(cur_cnt);
      cur_off += cur_cnt;
      cur_cnt = 0;
      lv_cnt = 0;
    };
    for (const auto &item : tri_codes) {
      int32_t f = item.second;
      int32_t tv[3] = {st.tris[f * 3 + 0], st.tris[f * 3 + 1], st.tris[f * 3 + 2]};
      int32_t added = 0;
      for (int c = 0; c < 3; ++c) {
        bool seen = false;
        for (int k = 0; k < lv_cnt; ++k) {
          if (local_verts[k] == tv[c]) { seen = true; break; }
        }
        if (!seen) ++added;
      }
      if (cur_cnt >= 32 || (lv_cnt + added) > 32) {
        flush_tri_meshlet();
      }
      for (int c = 0; c < 3; ++c) {
        bool seen = false;
        for (int k = 0; k < lv_cnt; ++k) {
          if (local_verts[k] == tv[c]) { seen = true; break; }
        }
        if (!seen && lv_cnt < 32) local_verts[lv_cnt++] = tv[c];
      }
      ml.ml_tris.push_back(f);
      ++cur_cnt;
    }
    flush_tri_meshlet();
    ml.num_meshlets = static_cast<int32_t>(ml.ml_tri_off.size());
    ml.num_superboxes = (ml.num_meshlets + 31) / 32;
    ml.ml_boxes.resize(ml.num_meshlets);
    ml.sb_boxes.resize(std::max(1, ml.num_superboxes));
  }

  /* 6. Edge meshlets (Morton-sorted <=32 edges/meshlet -> SuperBox32). */
  if (E > 0) {
    std::vector<std::pair<uint32_t, int32_t>> edge_codes(E);
    for (int32_t e = 0; e < E; ++e) {
      Vec3 c = (ml_load3(st.pos.data(), st.edges[e * 2 + 0]) +
                ml_load3(st.pos.data(), st.edges[e * 2 + 1])) * 0.5f;
      edge_codes[e] = {morton3d((c.x - g_min.x) / span.x, (c.y - g_min.y) / span.y, (c.z - g_min.z) / span.z), e};
    }
    std::sort(edge_codes.begin(), edge_codes.end(),
              [](const auto &a, const auto &b) { return a.first < b.first; });
    ml.ml_edges.reserve(E);
    for (int32_t i = 0; i < E; i += 32) {
      int32_t cnt = std::min(32, E - i);
      ml.ml_edge_off.push_back(i);
      ml.ml_edge_cnt.push_back(cnt);
      for (int32_t k = 0; k < cnt; ++k) ml.ml_edges.push_back(edge_codes[i + k].second);
    }
    ml.num_edge_meshlets = static_cast<int32_t>(ml.ml_edge_off.size());
    ml.num_edge_superboxes = (ml.num_edge_meshlets + 31) / 32;
    ml.ml_edge_boxes.resize(ml.num_edge_meshlets);
    ml.sb_edge_boxes.resize(std::max(1, ml.num_edge_superboxes));
  }

  /* 7. Allocate persistent K=4 KNN & CFL state cleanly. */
  ml.vt_knn.assign(static_cast<size_t>(V) * 4, -1);
  ml.ee_knn.assign(static_cast<size_t>(std::max(1, E)) * 4, -1);
  ml.pos_snapshot.assign(st.pos.begin(), st.pos.end());
  ml.cfl_age = 0;
  ml.cfl_dirty = true;
}

template<typename ParallelFor>
inline void cpu_meshlet_detect_pairs(CoreState &st, const float *pos, float radius, ParallelFor &&parallel_for) {
  using namespace meshlet_detail;
  st.vt_pairs.clear();
  st.ee_pairs.clear();
  auto &ml = st.meshlet;
  const int32_t V = st.num_verts;
  const int32_t F = st.num_tris;
  const int32_t E = st.num_edges;
  if (F <= 0 || V <= 0) return;

  const float broad_r = std::max(radius * 1.95f, 0.014f);
  const float broad_r2 = broad_r * broad_r;
  const float r2 = radius * radius;
  const float cfl_thresh = 0.38f * std::max(radius, broad_r - radius);
  const float cfl_thresh2 = cfl_thresh * cfl_thresh;
  const int32_t kMaxVtPairs = std::min(524288, std::max(65536, V * 4));
  const int32_t kMaxEePairs = std::min(524288, std::max(65536, std::max(1, E) * 4));

  bool need_rebuild = ml.cfl_dirty || ml.cfl_age <= 0 || ml.cfl_age >= 6 ||
                      std::fabs(broad_r - ml.last_broad_r) > 1e-6f;
  if (!need_rebuild) {
    float max_d2 = 0.0f;
    for (int32_t v = 0; v < V; ++v) {
      Vec3 d = ml_load3(pos, v) - ml_load3(ml.pos_snapshot.data(), v);
      float d2 = len_sq3(d);
      if (d2 > max_d2) max_d2 = d2;
    }
    if (max_d2 > cfl_thresh2) need_rebuild = true;
  }

  if (need_rebuild) {
    /* Refit padded MeshletBox32 and SuperBox32 hierarchies for faces & edges. */
    const int32_t M = ml.num_meshlets;
    parallel_for(M, 32, [&](int32_t m0, int32_t m1) {
      for (int32_t m = m0; m < m1; ++m) {
        int32_t off = ml.ml_tri_off[m], cnt = ml.ml_tri_cnt[m];
        Vec3 bmin{1e30f, 1e30f, 1e30f}, bmax{-1e30f, -1e30f, -1e30f};
        for (int32_t k = 0; k < cnt; ++k) {
          int32_t f = ml.ml_tris[off + k];
          for (int c = 0; c < 3; ++c) {
            Vec3 p = ml_load3(pos, st.tris[f * 3 + c]);
            bmin.x = std::min(bmin.x, p.x); bmin.y = std::min(bmin.y, p.y); bmin.z = std::min(bmin.z, p.z);
            bmax.x = std::max(bmax.x, p.x); bmax.y = std::max(bmax.y, p.y); bmax.z = std::max(bmax.z, p.z);
          }
        }
        ml.ml_boxes[m] = {{bmin.x - broad_r, bmin.y - broad_r, bmin.z - broad_r}, 0,
                          {bmax.x + broad_r, bmax.y + broad_r, bmax.z + broad_r}, 0};
      }
    });
    for (int32_t sb = 0; sb < ml.num_superboxes; ++sb) {
      int32_t m0 = sb * 32, m1 = std::min(M, m0 + 32);
      Vec3 bmin{1e30f, 1e30f, 1e30f}, bmax{-1e30f, -1e30f, -1e30f};
      for (int32_t m = m0; m < m1; ++m) {
        const auto &b = ml.ml_boxes[m];
        bmin.x = std::min(bmin.x, b.bmin[0]); bmin.y = std::min(bmin.y, b.bmin[1]); bmin.z = std::min(bmin.z, b.bmin[2]);
        bmax.x = std::max(bmax.x, b.bmax[0]); bmax.y = std::max(bmax.y, b.bmax[1]); bmax.z = std::max(bmax.z, b.bmax[2]);
      }
      ml.sb_boxes[sb] = {{bmin.x, bmin.y, bmin.z}, 0, {bmax.x, bmax.y, bmax.z}, 0};
    }

    if (E > 0 && ml.num_edge_meshlets > 0) {
      const int32_t EM = ml.num_edge_meshlets;
      parallel_for(EM, 32, [&](int32_t m0, int32_t m1) {
        for (int32_t m = m0; m < m1; ++m) {
          int32_t off = ml.ml_edge_off[m], cnt = ml.ml_edge_cnt[m];
          Vec3 bmin{1e30f, 1e30f, 1e30f}, bmax{-1e30f, -1e30f, -1e30f};
          for (int32_t k = 0; k < cnt; ++k) {
            int32_t e = ml.ml_edges[off + k];
            for (int c = 0; c < 2; ++c) {
              Vec3 p = ml_load3(pos, st.edges[e * 2 + c]);
              bmin.x = std::min(bmin.x, p.x); bmin.y = std::min(bmin.y, p.y); bmin.z = std::min(bmin.z, p.z);
              bmax.x = std::max(bmax.x, p.x); bmax.y = std::max(bmax.y, p.y); bmax.z = std::max(bmax.z, p.z);
            }
          }
          ml.ml_edge_boxes[m] = {{bmin.x - broad_r, bmin.y - broad_r, bmin.z - broad_r}, 0,
                                 {bmax.x + broad_r, bmax.y + broad_r, bmax.z + broad_r}, 0};
        }
      });
      for (int32_t sb = 0; sb < ml.num_edge_superboxes; ++sb) {
        int32_t m0 = sb * 32, m1 = std::min(EM, m0 + 32);
        Vec3 bmin{1e30f, 1e30f, 1e30f}, bmax{-1e30f, -1e30f, -1e30f};
        for (int32_t m = m0; m < m1; ++m) {
          const auto &b = ml.ml_edge_boxes[m];
          bmin.x = std::min(bmin.x, b.bmin[0]); bmin.y = std::min(bmin.y, b.bmin[1]); bmin.z = std::min(bmin.z, b.bmin[2]);
          bmax.x = std::max(bmax.x, b.bmax[0]); bmax.y = std::max(bmax.y, b.bmax[1]); bmax.z = std::max(bmax.z, b.bmax[2]);
        }
        ml.sb_edge_boxes[sb] = {{bmin.x, bmin.y, bmin.z}, 0, {bmax.x, bmax.y, bmax.z}, 0};
      }
    }

    std::memcpy(ml.pos_snapshot.data(), pos, static_cast<size_t>(V) * 3 * sizeof(float));
    ml.cfl_age = 1;
    ml.last_broad_r = broad_r;
    ml.cfl_dirty = false;
  } else {
    ++ml.cfl_age;
  }

  ml.vt_knn_next.assign(static_cast<size_t>(V) * 4, -1);
  /* Update Vertex-Triangle K=4 KNN (double-buffered: reads vt_knn, writes vt_knn_next). */
  parallel_for(V, 128, [&](int32_t v0, int32_t v1) {
    for (int32_t vi = v0; vi < v1; ++vi) {
      Vec3 pv = ml_load3(pos, vi);
      int32_t best_id[4] = {-1, -1, -1, -1};
      float best_d2[4] = {1e30f, 1e30f, 1e30f, 1e30f};

      auto eval_tri = [&](int32_t fi) {
        if (fi < 0 || fi >= F || st.torn_faces[fi]) return;
        int32_t t0 = st.tris[fi * 3 + 0], t1 = st.tris[fi * 3 + 1], t2 = st.tris[fi * 3 + 2];
        if (vi == t0 || vi == t1 || vi == t2) return;
        if (is_tri_excluded(ml, vi, fi)) return;
        Vec3 cp = ml_closest_point_tri(ml_load3(pos, t0), ml_load3(pos, t1), ml_load3(pos, t2), pv);
        float d2 = len_sq3(pv - cp);
        if (d2 < broad_r2) insert_topk<4>(fi, d2, best_id, best_d2);
      };

      /* Always probe previous K=4 + faceAdj4 + vertGraph8 neighbors' top candidate. */
      for (int s = 0; s < 4; ++s) {
        int32_t prev_f = ml.vt_knn[static_cast<size_t>(vi) * 4 + s];
        if (prev_f >= 0) {
          eval_tri(prev_f);
          for (int a = 0; a < 4; ++a) {
            int32_t nf = ml.face_adj4[prev_f * 4 + a];
            if (nf >= 0) eval_tri(nf);
          }
        }
      }
      for (int s = 0; s < 8; ++s) {
        int32_t nb = ml.vert_graph8[static_cast<size_t>(vi) * 8 + s];
        if (nb < 0) break;
        int32_t nb_f0 = ml.vt_knn[static_cast<size_t>(nb) * 4 + 0];
        if (nb_f0 >= 0) eval_tri(nb_f0);
      }

      if (need_rebuild) {
        const int32_t M = ml.num_meshlets;
        for (int32_t sb = 0; sb < ml.num_superboxes; ++sb) {
          if (!box_contains_point(ml.sb_boxes[sb], pv)) continue;
          int32_t m0 = sb * 32, m1 = std::min(M, m0 + 32);
          for (int32_t m = m0; m < m1; ++m) {
            if (!box_contains_point(ml.ml_boxes[m], pv)) continue;
            int32_t off = ml.ml_tri_off[m], cnt = ml.ml_tri_cnt[m];
            for (int32_t k = 0; k < cnt; ++k) eval_tri(ml.ml_tris[off + k]);
          }
        }
      }

      for (int s = 0; s < 4; ++s) {
        ml.vt_knn_next[static_cast<size_t>(vi) * 4 + s] = best_id[s];
      }
    }
  });
  ml.vt_knn.swap(ml.vt_knn_next);

  /* Gather active VT contact pairs (dist^2 < r2). */
  for (int32_t vi = 0; vi < V && static_cast<int32_t>(st.vt_pairs.size() / 2) < kMaxVtPairs; ++vi) {
    Vec3 pv = ml_load3(pos, vi);
    for (int s = 0; s < 4 && static_cast<int32_t>(st.vt_pairs.size() / 2) < kMaxVtPairs; ++s) {
      int32_t fi = ml.vt_knn[static_cast<size_t>(vi) * 4 + s];
      if (fi < 0) continue;
      Vec3 cp = ml_closest_point_tri(ml_load3(pos, st.tris[fi * 3 + 0]),
                                     ml_load3(pos, st.tris[fi * 3 + 1]),
                                     ml_load3(pos, st.tris[fi * 3 + 2]), pv);
      if (len_sq3(pv - cp) < r2) {
        st.vt_pairs.push_back(vi);
        st.vt_pairs.push_back(fi);
      }
    }
  }

  /* Update Edge-Edge K=4 KNN & gather active EE pairs (double-buffered: reads ee_knn, writes ee_knn_next). */
  if (E > 0 && ml.num_edge_meshlets > 0) {
    ml.ee_knn_next.assign(static_cast<size_t>(E) * 4, -1);
    parallel_for(E, 128, [&](int32_t e0, int32_t e1) {
      for (int32_t ei = e0; ei < e1; ++ei) {
        if (st.edge_dead[ei]) continue;
        int32_t a0 = st.edges[ei * 2 + 0], a1 = st.edges[ei * 2 + 1];
        Vec3 pa = ml_load3(pos, a0), pb = ml_load3(pos, a1);
        int32_t best_id[4] = {-1, -1, -1, -1};
        float best_d2[4] = {1e30f, 1e30f, 1e30f, 1e30f};

        auto eval_edge = [&](int32_t ej) {
          if (ej <= ei || ej >= E || st.edge_dead[ej]) return;
          int32_t b0 = st.edges[ej * 2 + 0], b1 = st.edges[ej * 2 + 1];
          if (a0 == b0 || a0 == b1 || a1 == b0 || a1 == b1) return;
          if (is_edge_excluded(ml, ei, ej)) return;
          float d2 = ml_closest_ee_dist2(pa, pb, ml_load3(pos, b0), ml_load3(pos, b1));
          if (d2 < broad_r2) insert_topk<4>(ej, d2, best_id, best_d2);
        };

        for (int s = 0; s < 4; ++s) {
          int32_t prev_e = ml.ee_knn[static_cast<size_t>(ei) * 4 + s];
          if (prev_e >= 0) {
            eval_edge(prev_e);
            for (int a = 0; a < 8; ++a) {
              int32_t ne = ml.edge_adj8[static_cast<size_t>(prev_e) * 8 + a];
              if (ne >= 0) eval_edge(ne);
            }
          }
        }
        for (int a = 0; a < 8; ++a) {
          int32_t nb_e = ml.edge_adj8[static_cast<size_t>(ei) * 8 + a];
          if (nb_e < 0) break;
          int32_t nb_ej = ml.ee_knn[static_cast<size_t>(nb_e) * 4 + 0];
          if (nb_ej >= 0) eval_edge(nb_ej);
        }

        if (need_rebuild) {
          const int32_t EM = ml.num_edge_meshlets;
          for (int32_t sb = 0; sb < ml.num_edge_superboxes; ++sb) {
            if (!box_overlaps_seg(ml.sb_edge_boxes[sb], pa, pb)) continue;
            int32_t m0 = sb * 32, m1 = std::min(EM, m0 + 32);
            for (int32_t m = m0; m < m1; ++m) {
              if (!box_overlaps_seg(ml.ml_edge_boxes[m], pa, pb)) continue;
              int32_t off = ml.ml_edge_off[m], cnt = ml.ml_edge_cnt[m];
              for (int32_t k = 0; k < cnt; ++k) eval_edge(ml.ml_edges[off + k]);
            }
          }
        }

        for (int s = 0; s < 4; ++s) {
          ml.ee_knn_next[static_cast<size_t>(ei) * 4 + s] = best_id[s];
        }
      }
    });
    ml.ee_knn.swap(ml.ee_knn_next);

    for (int32_t ei = 0; ei < E && static_cast<int32_t>(st.ee_pairs.size() / 2) < kMaxEePairs; ++ei) {
      int32_t a0 = st.edges[ei * 2 + 0], a1 = st.edges[ei * 2 + 1];
      Vec3 pa = ml_load3(pos, a0), pb = ml_load3(pos, a1);
      for (int s = 0; s < 4 && static_cast<int32_t>(st.ee_pairs.size() / 2) < kMaxEePairs; ++s) {
        int32_t ej = ml.ee_knn[static_cast<size_t>(ei) * 4 + s];
        if (ej <= ei) continue;
        Vec3 pc = ml_load3(pos, st.edges[ej * 2 + 0]), pd = ml_load3(pos, st.edges[ej * 2 + 1]);
        if (ml_closest_ee_dist2(pa, pb, pc, pd) < r2) {
          st.ee_pairs.push_back(ei);
          st.ee_pairs.push_back(ej);
        }
      }
    }
  }
}

} /* namespace angelo_def */
