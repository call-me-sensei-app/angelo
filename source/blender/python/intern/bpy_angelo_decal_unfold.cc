/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup pythonintern
 *
 * `_bpy._angelo_decal_unfold.unfold(...)`: cross-platform (macOS, Windows, Linux) C++20
 * Dijkstra isometric surface unfolder for Conform decals. Matches `decal_unfold._unfold_python`
 * algorithmically with deterministic `(dist, tri_idx)` tie-breaking, branch-coherent
 * double-curvature averaging, and cut-locus sheet separation for 180-360 degree wraps.
 */

#include <Python.h>

#include <algorithm>
#include <array>
#include <bit>
#include <climits>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <limits>
#include <queue>
#include <unordered_map>
#include <vector>

#include "bpy_angelo_decal_unfold.hh"

namespace blender {

namespace {

constexpr double kBranchCoherence = 0.35;
constexpr double kMaxStretch = 2.0;

struct Vec2 {
  double x = 0.0;
  double y = 0.0;
};

struct Vec3 {
  double x = 0.0;
  double y = 0.0;
  double z = 0.0;
};

inline Vec3 v3_sub(const Vec3 &a, const Vec3 &b)
{
  return {a.x - b.x, a.y - b.y, a.z - b.z};
}

inline double v3_dot(const Vec3 &a, const Vec3 &b)
{
  return a.x * b.x + a.y * b.y + a.z * b.z;
}

inline double v3_norm(const Vec3 &a)
{
  return std::sqrt(a.x * a.x + a.y * a.y + a.z * a.z);
}

inline double seg_origin_dist(const Vec2 &a, const Vec2 &b)
{
  const double dx = b.x - a.x;
  const double dy = b.y - a.y;
  const double l2 = dx * dx + dy * dy;
  if (l2 < 1e-24) {
    return std::hypot(a.x, a.y);
  }
  const double t = std::clamp(-(a.x * dx + a.y * dy) / l2, 0.0, 1.0);
  return std::hypot(a.x + t * dx, a.y + t * dy);
}

inline double tri_origin_dist(const std::array<Vec2, 3> &uv)
{
  const Vec2 &a = uv[0];
  const Vec2 &b = uv[1];
  const Vec2 &c = uv[2];
  const double c0 = (b.x - a.x) * (-a.y) - (b.y - a.y) * (-a.x);
  const double c1 = (c.x - b.x) * (-b.y) - (c.y - b.y) * (-b.x);
  const double c2 = (a.x - c.x) * (-c.y) - (a.y - c.y) * (-c.x);
  if ((c0 >= 0.0 && c1 >= 0.0 && c2 >= 0.0) || (c0 <= 0.0 && c1 <= 0.0 && c2 <= 0.0)) {
    return 0.0;
  }
  return std::min({seg_origin_dist(a, b), seg_origin_dist(b, c), seg_origin_dist(c, a)});
}

inline void triangle_stretch(const Vec3 &p0,
                             const Vec3 &p1,
                             const Vec3 &p2,
                             const Vec2 &q0,
                             const Vec2 &q1,
                             const Vec2 &q2,
                             double &out_area2,
                             double &out_smax,
                             double &out_smin)
{
  const Vec3 e1 = v3_sub(p1, p0);
  const Vec3 e2 = v3_sub(p2, p0);
  const double l1 = v3_norm(e1);
  if (l1 < 1e-18) {
    out_area2 = 0.0;
    out_smax = 1e9;
    out_smin = 0.0;
    return;
  }
  const Vec3 u1 = {e1.x / l1, e1.y / l1, e1.z / l1};
  const double x2 = v3_dot(e2, u1);
  const Vec3 perp = {e2.x - x2 * u1.x, e2.y - x2 * u1.y, e2.z - x2 * u1.z};
  const double y2 = v3_norm(perp);
  if (y2 < 1e-18) {
    out_area2 = 0.0;
    out_smax = 1e9;
    out_smin = 0.0;
    return;
  }
  const double du1x = q1.x - q0.x;
  const double du1y = q1.y - q0.y;
  const double du2x = q2.x - q0.x;
  const double du2y = q2.y - q0.y;
  out_area2 = 0.5 * (du1x * du2y - du1y * du2x);

  const double j00 = du1x / l1;
  const double j10 = du1y / l1;
  const double j01 = (du2x - j00 * x2) / y2;
  const double j11 = (du2y - j10 * x2) / y2;
  const double frob = j00 * j00 + j01 * j01 + j10 * j10 + j11 * j11;
  const double det = std::abs(j00 * j11 - j01 * j10);
  const double disc = std::sqrt(std::max(frob * frob - 4.0 * det * det, 0.0));
  out_smax = std::sqrt(std::max(0.5 * (frob + disc), 0.0));
  out_smin = std::sqrt(std::max(0.5 * (frob - disc), 0.0));
}

struct HeapItem {
  double dist;
  int64_t tri;
  int64_t parent_tri;
  int parent_edge;
  bool operator>(const HeapItem &o) const
  {
    if (dist != o.dist) {
      return dist > o.dist;
    }
    if (tri != o.tri) {
      return tri > o.tri;
    }
    if (parent_tri != o.parent_tri) {
      return parent_tri > o.parent_tri;
    }
    return parent_edge > o.parent_edge;
  }
};

struct BranchAccum {
  double sum_wu = 0.0;
  double sum_wv = 0.0;
  double sum_w = 0.0;
  double min_d = 0.0;
};

struct ScopedBuffer {
  Py_buffer view{};
  bool acquired = false;
  ~ScopedBuffer()
  {
    if (acquired) {
      PyBuffer_Release(&view);
    }
  }
  bool acquire(PyObject *obj, int flags)
  {
    if (PyObject_GetBuffer(obj, &view, flags) != 0) {
      return false;
    }
    acquired = true;
    return true;
  }
};

static bool dict_set_steal(PyObject *dict, const char *key, PyObject *val)
{
  if (val == nullptr) {
    return false;
  }
  const int rc = PyDict_SetItemString(dict, key, val);
  Py_DECREF(val);
  return rc == 0;
}

static PyObject *unfold_fn(PyObject * /*self*/, PyObject *args)
{
  PyObject *tris_obj = nullptr;
  PyObject *nbr_obj = nullptr;
  PyObject *nrm_obj = nullptr;
  PyObject *weld_obj = nullptr;
  long long seed_tri_ll = 0;
  double sp_x = 0.0, sp_y = 0.0, sp_z = 0.0;
  double fu_x = 0.0, fu_y = 0.0, fu_z = 0.0;
  double fw_x = 0.0, fw_y = 0.0, fw_z = 0.0;
  int expected_sign = 1;
  double radius = 0.0;
  double max_angle_cos = -2.0;
  double crease_cos = 0.0;
  long long max_region_tris_ll = 65536;

  if (!PyArg_ParseTuple(args,
                        "OOOOL(ddd)(ddd)(ddd)idddL",
                        &tris_obj,
                        &nbr_obj,
                        &nrm_obj,
                        &weld_obj,
                        &seed_tri_ll,
                        &sp_x,
                        &sp_y,
                        &sp_z,
                        &fu_x,
                        &fu_y,
                        &fu_z,
                        &fw_x,
                        &fw_y,
                        &fw_z,
                        &expected_sign,
                        &radius,
                        &max_angle_cos,
                        &crease_cos,
                        &max_region_tris_ll))
  {
    return nullptr;
  }

  ScopedBuffer tris_buf, nbr_buf, nrm_buf, weld_buf;
  if (!tris_buf.acquire(tris_obj, PyBUF_C_CONTIGUOUS | PyBUF_FORMAT) ||
      !nbr_buf.acquire(nbr_obj, PyBUF_C_CONTIGUOUS | PyBUF_FORMAT) ||
      !nrm_buf.acquire(nrm_obj, PyBUF_C_CONTIGUOUS | PyBUF_FORMAT) ||
      !weld_buf.acquire(weld_obj, PyBUF_C_CONTIGUOUS | PyBUF_FORMAT))
  {
    return nullptr;
  }

  auto is_native_endian_prefix = [](char c) -> bool {
    if (c == '@' || c == '=') {
      return true;
    }
    if constexpr (std::endian::native == std::endian::little) {
      return c == '<';
    }
    else {
      return c == '>' || c == '!';
    }
  };
  auto is_float64_fmt = [&is_native_endian_prefix](const Py_buffer &v) -> bool {
    if (v.itemsize != sizeof(double) || v.format == nullptr) {
      return false;
    }
    const char *f = v.format;
    if (*f == '@' || *f == '=' || *f == '<' || *f == '>' || *f == '!') {
      if (!is_native_endian_prefix(*f)) {
        return false;
      }
      ++f;
    }
    return f[0] == 'd' && f[1] == '\0';
  };
  auto is_int64_fmt = [&is_native_endian_prefix](const Py_buffer &v) -> bool {
    if (v.itemsize != sizeof(int64_t) || v.format == nullptr) {
      return false;
    }
    const char *f = v.format;
    if (*f == '@' || *f == '=' || *f == '<' || *f == '>' || *f == '!') {
      if (!is_native_endian_prefix(*f)) {
        return false;
      }
      ++f;
    }
    if (f[1] != '\0') {
      return false;
    }
    if (f[0] == 'q') {
      return true;
    }
    if constexpr (sizeof(long) == sizeof(int64_t)) {
      return f[0] == 'l';
    }
    return false;
  };

  if (!is_float64_fmt(tris_buf.view) || !is_float64_fmt(nrm_buf.view) ||
      !is_int64_fmt(nbr_buf.view) || !is_int64_fmt(weld_buf.view))
  {
    PyErr_SetString(PyExc_TypeError, "Expected float64 triangles/normals and int64 neighbor/welded buffers");
    return nullptr;
  }

  if (!std::isfinite(sp_x) || !std::isfinite(sp_y) || !std::isfinite(sp_z) ||
      !std::isfinite(fu_x) || !std::isfinite(fu_y) || !std::isfinite(fu_z) ||
      !std::isfinite(fw_x) || !std::isfinite(fw_y) || !std::isfinite(fw_z) ||
      !std::isfinite(radius) || !(radius > 0.0) ||
      !std::isfinite(max_angle_cos) || !std::isfinite(crease_cos))
  {
    PyErr_SetString(PyExc_ValueError, "Non-finite scalar parameter or non-positive radius");
    return nullptr;
  }

  constexpr Py_ssize_t kTriBytes = static_cast<Py_ssize_t>(9 * sizeof(double));
  if (tris_buf.view.len <= 0 || (tris_buf.view.len % kTriBytes) != 0) {
    PyErr_SetString(PyExc_ValueError, "triangles buffer length must be a positive multiple of 9*sizeof(double)");
    return nullptr;
  }
  const int64_t tri_count = static_cast<int64_t>(tris_buf.view.len / kTriBytes);
  if (tri_count <= 0 || tri_count > static_cast<int64_t>(INT32_MAX) ||
      seed_tri_ll < 0 || seed_tri_ll >= tri_count ||
      nbr_buf.view.len != tri_count * 3 * static_cast<Py_ssize_t>(sizeof(int64_t)) ||
      nrm_buf.view.len != tri_count * 3 * static_cast<Py_ssize_t>(sizeof(double)) ||
      weld_buf.view.len != tri_count * 3 * static_cast<Py_ssize_t>(sizeof(int64_t)))
  {
    PyErr_SetString(PyExc_ValueError, "Mismatched buffer lengths or invalid seed_tri");
    return nullptr;
  }

  const double *tris_ptr = static_cast<const double *>(tris_buf.view.buf);
  const int64_t *nbr_ptr = static_cast<const int64_t *>(nbr_buf.view.buf);
  const double *nrm_ptr = static_cast<const double *>(nrm_buf.view.buf);
  const int64_t *weld_ptr = static_cast<const int64_t *>(weld_buf.view.buf);
  const int64_t seed_tri = static_cast<int64_t>(seed_tri_ll);
  const size_t max_region = static_cast<size_t>(std::max<long long>(1, max_region_tris_ll));
  const Vec3 seed_point{sp_x, sp_y, sp_z};
  const Vec3 frame_u{fu_x, fu_y, fu_z};
  const Vec3 frame_w{fw_x, fw_y, fw_z};

  auto get_tri_pt = [tris_ptr](int64_t t, int k) -> Vec3 {
    const double *p = tris_ptr + (t * 9 + k * 3);
    return {p[0], p[1], p[2]};
  };
  auto get_nrm = [nrm_ptr](int64_t t) -> Vec3 {
    const double *p = nrm_ptr + (t * 3);
    return {p[0], p[1], p[2]};
  };

  std::vector<int64_t> out_indices;
  std::vector<double> out_uv;
  double max_stretch = 1.0;
  double mean_stretch = 1.0;
  double stop_dist = radius * 1.05;
  int64_t flipped_dropped = 0;
  int64_t seam_dropped = 0;
  bool foldover = false;
  bool region_capped = false;
  bool oom = false;

  Py_BEGIN_ALLOW_THREADS;
  try {

  const Vec3 seed_nrm = get_nrm(seed_tri);
  std::array<Vec2, 3> t0_uv;
  for (int k = 0; k < 3; ++k) {
    const Vec3 rel = v3_sub(get_tri_pt(seed_tri, k), seed_point);
    t0_uv[k] = {v3_dot(rel, frame_u), v3_dot(rel, frame_w)};
  }

  const double area0 = 0.5 * ((t0_uv[1].x - t0_uv[0].x) * (t0_uv[2].y - t0_uv[0].y) -
                              (t0_uv[1].y - t0_uv[0].y) * (t0_uv[2].x - t0_uv[0].x));
  if (std::isfinite(area0) && (area0 * static_cast<double>(expected_sign) > 1e-20)) {
    // Flat O(1) lookup table instead of hash map: ~10x faster Dijkstra on 50k-100k tri hosts!
    std::vector<int32_t> placed_slot(static_cast<size_t>(tri_count), -1);
    std::vector<int64_t> placed_tris;
    std::vector<std::array<Vec2, 3>> placed_uvs;
    placed_tris.reserve(std::min<size_t>(max_region, 4096));
    placed_uvs.reserve(std::min<size_t>(max_region, 4096));
    placed_slot[static_cast<size_t>(seed_tri)] = 0;
    placed_tris.push_back(seed_tri);
    placed_uvs.push_back(t0_uv);

    std::unordered_map<int64_t, std::vector<BranchAccum>> vertex_branches;
    vertex_branches.reserve(std::min<size_t>(max_region, 4096));
    for (int k = 0; k < 3; ++k) {
      const int64_t vid = weld_ptr[seed_tri * 3 + k];
      const double d = std::hypot(t0_uv[k].x, t0_uv[k].y);
      const double w = 1.0 / ((d + 1e-6) * (d + 1e-6));
      vertex_branches[vid].push_back({t0_uv[k].x * w, t0_uv[k].y * w, w, d});
    }

    std::priority_queue<HeapItem, std::vector<HeapItem>, std::greater<HeapItem>> heap;
    for (int e = 0; e < 3; ++e) {
      const int64_t nt = nbr_ptr[seed_tri * 3 + e];
      if (nt >= 0 && nt < tri_count) {
        const double sd = seg_origin_dist(t0_uv[e], t0_uv[(e + 1) % 3]);
        if (std::isfinite(sd)) {
          heap.push({sd, nt, seed_tri, e});
        }
      }
    }

    const double radius_limit = radius * 1.05;
    const double enqueue_limit = radius * 1.15;

    while (!heap.empty()) {
      const HeapItem cur = heap.top();
      heap.pop();
      const int64_t tri = cur.tri;
      if (placed_slot[static_cast<size_t>(tri)] >= 0) {
        continue;
      }
      if (placed_tris.size() >= max_region) {
        region_capped = true;
        stop_dist = std::min(stop_dist, cur.dist);
        break;
      }

      const Vec3 n_parent = get_nrm(cur.parent_tri);
      const Vec3 n_cur = get_nrm(tri);
      const double n_cur_len2 = v3_dot(n_cur, n_cur);
      if (!(n_cur_len2 >= 0.25)) {
        continue;
      }
      if (!(v3_dot(n_parent, n_cur) >= crease_cos)) {
        stop_dist = std::min(stop_dist, cur.dist);
        continue;
      }
      if (!(v3_dot(seed_nrm, n_cur) >= max_angle_cos)) {
        stop_dist = std::min(stop_dist, cur.dist);
        continue;
      }

      const int pi_idx = cur.parent_edge;
      const int pj_idx = (cur.parent_edge + 1) % 3;
      const int po_idx = (cur.parent_edge + 2) % 3;
      const Vec3 pi_3d = get_tri_pt(cur.parent_tri, pi_idx);
      const Vec3 pj_3d = get_tri_pt(cur.parent_tri, pj_idx);
      const auto &p_uv = placed_uvs[static_cast<size_t>(placed_slot[static_cast<size_t>(cur.parent_tri)])];
      const Vec2 qa = p_uv[pi_idx];
      const Vec2 qb = p_uv[pj_idx];
      const Vec2 qo = p_uv[po_idx];

      const Vec3 tri_pts[3] = {get_tri_pt(tri, 0), get_tri_pt(tri, 1), get_tri_pt(tri, 2)};
      int ci = 0;
      int cj = 0;
      double best_da = std::numeric_limits<double>::infinity();
      double best_db = std::numeric_limits<double>::infinity();
      for (int k = 0; k < 3; ++k) {
        const double da = v3_norm(v3_sub(tri_pts[k], pi_3d));
        const double db = v3_norm(v3_sub(tri_pts[k], pj_3d));
        if (da < best_da) {
          best_da = da;
          ci = k;
        }
        if (db < best_db) {
          best_db = db;
          cj = k;
        }
      }
      if (ci == cj) {
        continue;
      }
      const int cc = 3 - ci - cj;
      const Vec3 &pc_3d = tri_pts[cc];

      const double e2dx = qb.x - qa.x;
      const double e2dy = qb.y - qa.y;
      const double l_2d = std::hypot(e2dx, e2dy);
      const double l_3d = v3_norm(v3_sub(pj_3d, pi_3d));
      if (!(l_2d >= 1e-15 && l_3d >= 1e-15)) {
        continue;
      }
      const double ehx = e2dx / l_2d;
      const double ehy = e2dy / l_2d;
      const double epx = -ehy;
      const double epy = ehx;

      const double l_ac = v3_norm(v3_sub(pc_3d, pi_3d));
      const double l_bc = v3_norm(v3_sub(pc_3d, pj_3d));
      const double x = (l_3d * l_3d + l_ac * l_ac - l_bc * l_bc) / (2.0 * l_3d);
      const double h = std::sqrt(std::max(l_ac * l_ac - x * x, 0.0));
      const double scale_e = l_2d / l_3d;
      const double cross_p = e2dx * (qo.y - qa.y) - e2dy * (qo.x - qa.x);
      const double side_p = cross_p >= 0.0 ? 1.0 : -1.0;
      Vec2 qc = {qa.x + (x * scale_e) * ehx - (side_p * h * scale_e) * epx,
                 qa.y + (x * scale_e) * ehy - (side_p * h * scale_e) * epy};
      if (!std::isfinite(qc.x) || !std::isfinite(qc.y)) {
        continue;
      }

      const int64_t vid_c = weld_ptr[tri * 3 + cc];
      const double dc = std::hypot(qc.x, qc.y);
      const double edge_ref = std::max({l_3d, l_ac, l_bc, 1e-6});
      const double tol = std::max(kBranchCoherence * std::max(dc, edge_ref), 1e-4);

      auto bit = vertex_branches.find(vid_c);
      BranchAccum *matched = nullptr;
      bool pending_foldover = false;
      bool skip_new_branch = false;
      if (bit != vertex_branches.end()) {
        double best_bd = std::numeric_limits<double>::infinity();
        for (auto &br : bit->second) {
          const double bu = br.sum_wu / br.sum_w;
          const double bv = br.sum_wv / br.sum_w;
          const double bd = std::hypot(qc.x - bu, qc.y - bv);
          if (bd < best_bd) {
            best_bd = bd;
            matched = &br;
          }
        }
        if (best_bd <= tol && matched != nullptr) {
          const double w_new = 1.0 / ((dc + 1e-6) * (dc + 1e-6));
          const Vec2 qc_blend = {(matched->sum_wu + qc.x * w_new) / (matched->sum_w + w_new),
                                 (matched->sum_wv + qc.y * w_new) / (matched->sum_w + w_new)};
          std::array<Vec2, 3> cand_uv;
          cand_uv[ci] = qa;
          cand_uv[cj] = qb;
          cand_uv[cc] = qc_blend;
          double area_b = 0.0, smax_b = 0.0, smin_b = 0.0;
          triangle_stretch(tri_pts[0], tri_pts[1], tri_pts[2], cand_uv[0], cand_uv[1], cand_uv[2], area_b, smax_b, smin_b);
          if (std::isfinite(area_b) && (area_b * static_cast<double>(expected_sign) > 1e-20) &&
              std::isfinite(smax_b) && std::isfinite(smin_b) &&
              smax_b <= kMaxStretch && smin_b >= 1.0 / kMaxStretch)
          {
            qc = qc_blend;
          }
          else {
            // Same branch failed stretch check: keep raw isometric qc without duplicating the branch!
            matched = nullptr;
            skip_new_branch = true;
          }
        }
        else {
          pending_foldover = true;
          matched = nullptr;
        }
      }

      std::array<Vec2, 3> cur_uv;
      cur_uv[ci] = qa;
      cur_uv[cj] = qb;
      cur_uv[cc] = qc;

      double area2 = 0.0, s_max = 0.0, s_min = 0.0;
      triangle_stretch(tri_pts[0], tri_pts[1], tri_pts[2], cur_uv[0], cur_uv[1], cur_uv[2], area2, s_max, s_min);
      if (!(area2 * static_cast<double>(expected_sign) > 1e-20)) {
        flipped_dropped++;
        stop_dist = std::min(stop_dist, cur.dist);
        continue;
      }
      if (!(s_max <= kMaxStretch && s_min >= 1.0 / kMaxStretch)) {
        seam_dropped++;
        stop_dist = std::min(stop_dist, cur.dist);
        continue;
      }
      const double td = tri_origin_dist(cur_uv);
      if (!(td <= radius_limit)) {
        continue;
      }

      // Commit branch accumulator & foldover ONLY after the triangle is accepted.
      const double w_new = 1.0 / ((dc + 1e-6) * (dc + 1e-6));
      if (matched != nullptr) {
        matched->sum_wu += qc.x * w_new;
        matched->sum_wv += qc.y * w_new;
        matched->sum_w += w_new;
        matched->min_d = std::min(matched->min_d, dc);
      }
      else if (!skip_new_branch) {
        if (pending_foldover) {
          foldover = true;
        }
        vertex_branches[vid_c].push_back({qc.x * w_new, qc.y * w_new, w_new, dc});
      }

      placed_slot[static_cast<size_t>(tri)] = static_cast<int32_t>(placed_tris.size());
      placed_tris.push_back(tri);
      placed_uvs.push_back(cur_uv);
      for (int ne = 0; ne < 3; ++ne) {
        const int64_t nt = nbr_ptr[tri * 3 + ne];
        if (nt >= 0 && nt < tri_count && placed_slot[static_cast<size_t>(nt)] < 0) {
          const double sd = seg_origin_dist(cur_uv[ne], cur_uv[(ne + 1) % 3]);
          if (std::isfinite(sd) && sd <= enqueue_limit) {
            heap.push({sd, nt, tri, ne});
          }
        }
      }
    }

    out_indices = std::move(placed_tris);
    std::sort(out_indices.begin(), out_indices.end());

    out_uv.resize(out_indices.size() * 6);
    double sum_stretch = 0.0;
    max_stretch = 1.0;
    for (size_t i = 0; i < out_indices.size(); ++i) {
      const int64_t t = out_indices[i];
      const auto &uv_t = placed_uvs[static_cast<size_t>(placed_slot[static_cast<size_t>(t)])];
      for (int k = 0; k < 3; ++k) {
        out_uv[i * 6 + k * 2 + 0] = uv_t[k].x;
        out_uv[i * 6 + k * 2 + 1] = uv_t[k].y;
      }
      double a2 = 0.0, smax = 1.0, smin = 1.0;
      triangle_stretch(get_tri_pt(t, 0), get_tri_pt(t, 1), get_tri_pt(t, 2), uv_t[0], uv_t[1], uv_t[2], a2, smax, smin);
      const double ratio = smax / std::max(smin, 1e-9);
      max_stretch = std::max(max_stretch, ratio);
      sum_stretch += ratio;
    }
    if (!out_indices.empty()) {
      mean_stretch = sum_stretch / static_cast<double>(out_indices.size());
    }
  }

  }
  catch (const std::bad_alloc &) {
    oom = true;
  }
  Py_END_ALLOW_THREADS;

  if (oom) {
    return PyErr_NoMemory();
  }

  PyObject *idx_bytes = PyBytes_FromStringAndSize(
      out_indices.empty() ? "" : reinterpret_cast<const char *>(out_indices.data()),
      static_cast<Py_ssize_t>(out_indices.size() * sizeof(int64_t)));
  if (idx_bytes == nullptr) {
    return nullptr;
  }
  PyObject *uv_bytes = PyBytes_FromStringAndSize(
      out_uv.empty() ? "" : reinterpret_cast<const char *>(out_uv.data()),
      static_cast<Py_ssize_t>(out_uv.size() * sizeof(double)));
  if (uv_bytes == nullptr) {
    Py_DECREF(idx_bytes);
    return nullptr;
  }
  PyObject *report = PyDict_New();
  if (report == nullptr) {
    Py_DECREF(idx_bytes);
    Py_DECREF(uv_bytes);
    return nullptr;
  }
  auto round4 = [](double v) { return std::round(v * 10000.0) / 10000.0; };
  if (!dict_set_steal(report, "max_stretch", PyFloat_FromDouble(round4(max_stretch))) ||
      !dict_set_steal(report, "mean_stretch", PyFloat_FromDouble(round4(mean_stretch))) ||
      !dict_set_steal(report, "stop_dist", PyFloat_FromDouble(stop_dist)) ||
      !dict_set_steal(report, "flipped_dropped", PyLong_FromLongLong(flipped_dropped)) ||
      !dict_set_steal(report, "seam_dropped", PyLong_FromLongLong(seam_dropped)) ||
      !dict_set_steal(report, "foldover", PyBool_FromLong(foldover ? 1 : 0)) ||
      !dict_set_steal(report, "chart_triangles", PyLong_FromSize_t(out_indices.size())) ||
      !dict_set_steal(report, "region_capped", PyBool_FromLong(region_capped ? 1 : 0)))
  {
    Py_DECREF(idx_bytes);
    Py_DECREF(uv_bytes);
    Py_DECREF(report);
    return nullptr;
  }

  PyObject *ret = PyTuple_New(3);
  if (ret == nullptr) {
    Py_DECREF(idx_bytes);
    Py_DECREF(uv_bytes);
    Py_DECREF(report);
    return nullptr;
  }
  PyTuple_SET_ITEM(ret, 0, idx_bytes);
  PyTuple_SET_ITEM(ret, 1, uv_bytes);
  PyTuple_SET_ITEM(ret, 2, report);
  return ret;
}

static PyMethodDef methods[] = {
    {"unfold",
     reinterpret_cast<PyCFunction>(unfold_fn),
     METH_VARARGS,
     "unfold(triangles, neighbor_tri, tri_normals, welded_vertices, seed_tri, seed_point, "
     "frame_u, frame_w, expected_sign, radius, max_angle_cos, crease_cos, max_region_tris) -> "
     "(int64_bytes, float64_uv_bytes, report_dict)"},
    {nullptr, nullptr, 0, nullptr},
};

static PyModuleDef module_def = {
    PyModuleDef_HEAD_INIT,
    "_bpy._angelo_decal_unfold",
    nullptr,
    0,
    methods,
    nullptr,
    nullptr,
    nullptr,
    nullptr,
};

}  // namespace

PyObject *BPY_angelo_decal_unfold_module()
{
  return PyModule_Create(&module_def);
}

}  // namespace blender
