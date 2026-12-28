/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later
 *
 * Angelo v4.0.0 Experimental Jupitershot Geometry, Compiler, Physics & Agent Silicon Engine:
 *  - JUPITER-04 NANITE-DAG-CORE: 128-tri meshlets, boundary-locked QEM Cluster DAG, crack-free cut
 *  - JUPITER-05 NVRTC-METAL-GEOM-JIT: Validated SSA optimizer + live Metal MSL / NVRTC / SIMD JIT
 *  - JUPITER-06 NEURAL-QUAD-RETOPO + ABF++: 4-RoSy field-aligned all-quad retopo + ABF++ UV unwrap
 *  - JUPITER-07 DIFF-XPBD-ENGINEERING: Forward + exact reverse-mode adjoint Differentiable XPBD
 *  - JUPITER-08 GRAMMAR-LOCKED-RLVR: Microsecond uint64 bitmask logit masking kernel
 *  - JUPITER-09 WORLD-MODEL-TO-APVM: Deterministic Philox RANSAC ground plane + 3D spatial DBSCAN
 */

#define ANGELO_JUPITER_GEOM_INTERNAL
#include "angelo_jupiter_geom_api.h"
#include "gpu_sim_parallel.hh"

#include <algorithm>
#include <array>
#include <atomic>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <iomanip>
#include <limits>
#include <locale>
#include <memory>
#include <mutex>
#include <numeric>
#include <queue>
#include <sstream>
#include <string>
#include <unordered_map>
#include <unordered_set>
#include <utility>
#include <vector>

namespace {

static_assert(sizeof(AngeloJupiterSsaInstr) == 24, "AngeloJupiterSsaInstr ABI layout mismatch");

constexpr float kPi = 3.14159265358979323846f;
constexpr double kPiD = 3.14159265358979323846;

/* ==================== COMMON VECTOR & MATH UTILITIES ==================== */

struct Vec3 {
  float x = 0.0f;
  float y = 0.0f;
  float z = 0.0f;
};

struct Vec3d {
  double x = 0.0;
  double y = 0.0;
  double z = 0.0;
};

static inline Vec3 operator+(const Vec3 &a, const Vec3 &b)
{
  return {a.x + b.x, a.y + b.y, a.z + b.z};
}
static inline Vec3 operator-(const Vec3 &a, const Vec3 &b)
{
  return {a.x - b.x, a.y - b.y, a.z - b.z};
}
static inline Vec3 operator*(const Vec3 &a, float s)
{
  return {a.x * s, a.y * s, a.z * s};
}
static inline float dot3(const Vec3 &a, const Vec3 &b)
{
  return a.x * b.x + a.y * b.y + a.z * b.z;
}
static inline Vec3 cross3(const Vec3 &a, const Vec3 &b)
{
  return {a.y * b.z - a.z * b.y, a.z * b.x - a.x * b.z, a.x * b.y - a.y * b.x};
}
static inline float len2_3(const Vec3 &a)
{
  return dot3(a, a);
}
static inline float len3(const Vec3 &a)
{
  return std::sqrt(std::max(0.0f, len2_3(a)));
}
static inline Vec3 normalize3(const Vec3 &a, const Vec3 &fallback = {0.0f, 0.0f, 1.0f})
{
  const float l = len3(a);
  if (l > 1e-12f) {
    return a * (1.0f / l);
  }
  return fallback;
}

static inline Vec3d operator+(const Vec3d &a, const Vec3d &b)
{
  return {a.x + b.x, a.y + b.y, a.z + b.z};
}
static inline Vec3d operator-(const Vec3d &a, const Vec3d &b)
{
  return {a.x - b.x, a.y - b.y, a.z - b.z};
}
static inline Vec3d operator*(const Vec3d &a, double s)
{
  return {a.x * s, a.y * s, a.z * s};
}
static inline double dot3d(const Vec3d &a, const Vec3d &b)
{
  return a.x * b.x + a.y * b.y + a.z * b.z;
}
static inline Vec3d cross3d(const Vec3d &a, const Vec3d &b)
{
  return {a.y * b.z - a.z * b.y, a.z * b.x - a.x * b.z, a.x * b.y - a.y * b.x};
}
static inline double len3d(const Vec3d &a)
{
  return std::sqrt(std::max(0.0, dot3d(a, a)));
}

static inline float clampf(float v, float lo, float hi)
{
  return v < lo ? lo : (v > hi ? hi : v);
}
static inline double clampd(double v, double lo, double hi)
{
  return v < lo ? lo : (v > hi ? hi : v);
}

static inline uint64_t make_edge_key(int32_t a, int32_t b)
{
  const uint32_t lo = uint32_t(std::min(a, b));
  const uint32_t hi = uint32_t(std::max(a, b));
  return (uint64_t(lo) << 32) | uint64_t(hi);
}

static inline uint32_t expand_bits_10(uint32_t v)
{
  v &= 0x3FFu;
  v = (v | (v << 16u)) & 0x030000FFu;
  v = (v | (v << 8u)) & 0x0300F00Fu;
  v = (v | (v << 4u)) & 0x030C30C3u;
  v = (v | (v << 2u)) & 0x09249249u;
  return v;
}

static inline bool checked_mul_size(size_t a, size_t b, size_t &out)
{
  if (a == 0u || b == 0u) {
    out = 0u;
    return true;
  }
  if (a > std::numeric_limits<size_t>::max() / b) {
    return false;
  }
  out = a * b;
  return true;
}

static inline uint32_t morton3d_10(float nx, float ny, float nz)
{
  const float fx = std::isfinite(nx) ? nx : 0.0f;
  const float fy = std::isfinite(ny) ? ny : 0.0f;
  const float fz = std::isfinite(nz) ? nz : 0.0f;
  const uint32_t ix = uint32_t(clampf(fx, 0.0f, 1.0f) * 1023.0f);
  const uint32_t iy = uint32_t(clampf(fy, 0.0f, 1.0f) * 1023.0f);
  const uint32_t iz = uint32_t(clampf(fz, 0.0f, 1.0f) * 1023.0f);
  return (expand_bits_10(ix) << 2u) | (expand_bits_10(iy) << 1u) | expand_bits_10(iz);
}

static inline int32_t popcount64(uint64_t x)
{
#if defined(__GNUC__) || defined(__clang__)
  return __builtin_popcountll(x);
#else
  x = x - ((x >> 1) & 0x5555555555555555ULL);
  x = (x & 0x3333333333333333ULL) + ((x >> 2) & 0x3333333333333333ULL);
  x = (x + (x >> 4)) & 0x0F0F0F0F0F0F0F0FULL;
  return int32_t((x * 0x0101010101010101ULL) >> 56);
#endif
}

/* ==================== SHARED 4x4 SYMMETRIC QEM ENGINE ==================== */

struct SymQuadric4 {
  /* Symmetric 4x4 matrix stored upper-triangular:
   * [ q00 q01 q02 q03 ]
   * [     q11 q12 q13 ]
   * [         q22 q23 ]
   * [             q33 ] */
  double q[10] = {0, 0, 0, 0, 0, 0, 0, 0, 0, 0};

  void add_plane(double a, double b, double c, double d, double weight = 1.0)
  {
    q[0] += weight * a * a;
    q[1] += weight * a * b;
    q[2] += weight * a * c;
    q[3] += weight * a * d;
    q[4] += weight * b * b;
    q[5] += weight * b * c;
    q[6] += weight * b * d;
    q[7] += weight * c * c;
    q[8] += weight * c * d;
    q[9] += weight * d * d;
  }

  void add(const SymQuadric4 &o)
  {
    for (int i = 0; i < 10; ++i) {
      q[i] += o.q[i];
    }
  }

  double evaluate(const Vec3d &p) const
  {
    const double x = p.x, y = p.y, z = p.z;
    const double v = q[0] * x * x + 2.0 * q[1] * x * y + 2.0 * q[2] * x * z + 2.0 * q[3] * x +
                     q[4] * y * y + 2.0 * q[5] * y * z + 2.0 * q[6] * y + q[7] * z * z +
                     2.0 * q[8] * z + q[9];
    return std::max(0.0, v);
  }

  bool solve_optimal(Vec3d &out_p) const
  {
    const double a00 = q[0], a01 = q[1], a02 = q[2];
    const double a11 = q[4], a12 = q[5], a22 = q[7];
    const double b0 = -q[3], b1 = -q[6], b2 = -q[8];

    const double c00 = a11 * a22 - a12 * a12;
    const double c01 = -(a01 * a22 - a12 * a02);
    const double c02 = a01 * a12 - a11 * a02;
    const double det = a00 * c00 + a01 * c01 + a02 * c02;
    const double trace = std::fabs(a00) + std::fabs(a11) + std::fabs(a22);
    const double scale = std::max(1.0, trace * trace * trace);
    if (std::fabs(det) <= 1e-10 * scale) {
      return false;
    }

    const double c11 = a00 * a22 - a02 * a02;
    const double c12 = -(a00 * a12 - a01 * a02);
    const double c22 = a00 * a11 - a01 * a01;
    const double inv_det = 1.0 / det;
    out_p.x = (c00 * b0 + c01 * b1 + c02 * b2) * inv_det;
    out_p.y = (c01 * b0 + c11 * b1 + c12 * b2) * inv_det;
    out_p.z = (c02 * b0 + c12 * b1 + c22 * b2) * inv_det;
    return std::isfinite(out_p.x) && std::isfinite(out_p.y) && std::isfinite(out_p.z);
  }
};

struct QemSimplifyResult {
  std::vector<int32_t> tris; /* Global vertex indices, 3 per triangle. */
  float max_collapse_error = 0.0f;
};

/* Boundary-locked Garland-Heckbert 4x4 QEM edge-collapse simplifier.
 * - Any vertex in `locked_global` NEVER moves and NO boundary edge between two locked vertices
 *   is ever deleted (100% crack-free across cluster-group borders).
 * - Newly created optimal vertices are appended to `global_verts`. */
static QemSimplifyResult qem_simplify_mesh_locked(std::vector<Vec3> &global_verts,
                                                  const std::vector<int32_t> &in_tris,
                                                  const std::unordered_set<int32_t> &locked_global,
                                                  int32_t target_tris,
                                                  bool preserve_open_boundary)
{
  QemSimplifyResult res;
  const int32_t num_in_tris = int32_t(in_tris.size() / 3);
  if (num_in_tris <= 0) {
    return res;
  }
  if (num_in_tris <= target_tris) {
    res.tris = in_tris;
    return res;
  }

  /* Map referenced global vertices into dense local [0..nv-1] indices. */
  std::unordered_map<int32_t, int32_t> g2l;
  g2l.reserve(size_t(num_in_tris) * 2u);
  std::vector<int32_t> l2g;
  std::vector<Vec3d> lpos;
  std::vector<uint8_t> llocked;

  auto get_local = [&](int32_t gv) -> int32_t {
    auto it = g2l.find(gv);
    if (it != g2l.end()) {
      return it->second;
    }
    const int32_t lv = int32_t(l2g.size());
    g2l.emplace(gv, lv);
    l2g.push_back(gv);
    const Vec3 &p = global_verts[size_t(gv)];
    lpos.push_back({double(p.x), double(p.y), double(p.z)});
    llocked.push_back(locked_global.count(gv) ? 1u : 0u);
    return lv;
  };

  struct LTri {
    int32_t v[3];
    uint8_t alive = 1;
  };
  std::vector<LTri> tris;
  tris.reserve(size_t(num_in_tris));
  for (int32_t t = 0; t < num_in_tris; ++t) {
    const int32_t a = get_local(in_tris[size_t(t) * 3u + 0u]);
    const int32_t b = get_local(in_tris[size_t(t) * 3u + 1u]);
    const int32_t c = get_local(in_tris[size_t(t) * 3u + 2u]);
    if (a != b && b != c && c != a) {
      tris.push_back({{a, b, c}, 1u});
    }
  }
  const int32_t nv = int32_t(l2g.size());
  int32_t active_tris = int32_t(tris.size());
  if (active_tris <= target_tris || nv < 4) {
    res.tris = in_tris;
    return res;
  }

  std::vector<SymQuadric4> vq(static_cast<size_t>(nv));
  std::vector<double> vweight(static_cast<size_t>(nv), 0.0);
  std::vector<std::vector<int32_t>> vtris(static_cast<size_t>(nv));
  std::unordered_map<uint64_t, int32_t> edge_counts;
  edge_counts.reserve(size_t(active_tris) * 3u);

  for (int32_t t = 0; t < int32_t(tris.size()); ++t) {
    const int32_t a = tris[size_t(t)].v[0];
    const int32_t b = tris[size_t(t)].v[1];
    const int32_t c = tris[size_t(t)].v[2];
    vtris[size_t(a)].push_back(t);
    vtris[size_t(b)].push_back(t);
    vtris[size_t(c)].push_back(t);
    edge_counts[make_edge_key(a, b)]++;
    edge_counts[make_edge_key(b, c)]++;
    edge_counts[make_edge_key(c, a)]++;

    const Vec3d &pa = lpos[size_t(a)];
    const Vec3d &pb = lpos[size_t(b)];
    const Vec3d &pc = lpos[size_t(c)];
    const Vec3d n = cross3d(pb - pa, pc - pa);
    const double nl = len3d(n);
    if (nl > 1e-12) {
      const Vec3d un = n * (1.0 / nl);
      const double d = -dot3d(un, pa);
      vq[size_t(a)].add_plane(un.x, un.y, un.z, d, 1.0);
      vq[size_t(b)].add_plane(un.x, un.y, un.z, d, 1.0);
      vq[size_t(c)].add_plane(un.x, un.y, un.z, d, 1.0);
      vweight[size_t(a)] += 1.0;
      vweight[size_t(b)] += 1.0;
      vweight[size_t(c)] += 1.0;
    }
  }

  /* Add perpendicular boundary-preservation planes for open edges. */
  if (preserve_open_boundary) {
    for (int32_t t = 0; t < int32_t(tris.size()); ++t) {
      const int32_t *tv = tris[size_t(t)].v;
      const Vec3d n_raw =
          cross3d(lpos[size_t(tv[1])] - lpos[size_t(tv[0])], lpos[size_t(tv[2])] - lpos[size_t(tv[0])]);
      const double nl = len3d(n_raw);
      if (nl <= 1e-12) {
        continue;
      }
      const Vec3d fn = n_raw * (1.0 / nl);
      for (int k = 0; k < 3; ++k) {
        const int32_t u = tv[k];
        const int32_t v = tv[(k + 1) % 3];
        if (edge_counts[make_edge_key(u, v)] == 1) {
          const Vec3d ed = lpos[size_t(v)] - lpos[size_t(u)];
          const Vec3d bn_raw = cross3d(ed, fn);
          const double bnl = len3d(bn_raw);
          if (bnl > 1e-12) {
            const Vec3d bn = bn_raw * (1.0 / bnl);
            const double bd = -dot3d(bn, lpos[size_t(u)]);
            vq[size_t(u)].add_plane(bn.x, bn.y, bn.z, bd, 10.0);
            vq[size_t(v)].add_plane(bn.x, bn.y, bn.z, bd, 10.0);
            vweight[size_t(u)] += 10.0;
            vweight[size_t(v)] += 10.0;
          }
        }
      }
    }
  }

  std::vector<uint8_t> valive(size_t(nv), 1u);
  std::vector<int32_t> vver(size_t(nv), 0);

  struct EdgeCand {
    double cost;
    int32_t u;
    int32_t v;
    int32_t vu;
    int32_t vv;
    Vec3d opt_pos;
    bool operator>(const EdgeCand &o) const
    {
      return cost > o.cost;
    }
  };

  auto compute_edge = [&](int32_t u, int32_t v, EdgeCand &out_c) -> bool {
    if (u == v || !valive[size_t(u)] || !valive[size_t(v)]) {
      return false;
    }
    if (llocked[size_t(u)] && llocked[size_t(v)]) {
      return false;
    }
    SymQuadric4 Q = vq[size_t(u)];
    Q.add(vq[size_t(v)]);

    Vec3d best_p{};
    double best_cost = std::numeric_limits<double>::max();
    if (llocked[size_t(u)]) {
      best_p = lpos[size_t(u)];
      best_cost = Q.evaluate(best_p);
    }
    else if (llocked[size_t(v)]) {
      best_p = lpos[size_t(v)];
      best_cost = Q.evaluate(best_p);
    }
    else {
      const Vec3d &pu = lpos[size_t(u)];
      const Vec3d &pv = lpos[size_t(v)];
      const Vec3d mid = (pu + pv) * 0.5;
      const double elen = len3d(pu - pv);
      Vec3d p_opt{};
      if (Q.solve_optimal(p_opt) && len3d(p_opt - mid) <= std::max(2.0 * elen, 1e-4)) {
        best_p = p_opt;
        best_cost = Q.evaluate(p_opt);
      }
      const Vec3d cands[3] = {pu, pv, mid};
      for (const Vec3d &cp : cands) {
        const double cc = Q.evaluate(cp);
        if (cc < best_cost) {
          best_cost = cc;
          best_p = cp;
        }
      }
    }
    out_c = {best_cost, u, v, vver[size_t(u)], vver[size_t(v)], best_p};
    return true;
  };

  std::priority_queue<EdgeCand, std::vector<EdgeCand>, std::greater<EdgeCand>> pq;
  for (const auto &kv : edge_counts) {
    const int32_t u = int32_t(kv.first >> 32);
    const int32_t v = int32_t(kv.first & 0xFFFFFFFFULL);
    EdgeCand ec{};
    if (compute_edge(u, v, ec)) {
      pq.push(ec);
    }
  }

  /* Helper buffers for link-condition & fold-over checks. */
  std::vector<int32_t> nb_u;
  std::vector<int32_t> nb_v;
  double max_err = 0.0;

  while (!pq.empty() && active_tris > target_tris) {
    const EdgeCand top = pq.top();
    pq.pop();

    int32_t u = top.u;
    int32_t v = top.v;
    if (!valive[size_t(u)] || !valive[size_t(v)]) {
      continue;
    }
    if (vver[size_t(u)] != top.vu || vver[size_t(v)] != top.vv) {
      continue;
    }
    if (llocked[size_t(u)] && llocked[size_t(v)]) {
      continue;
    }
    /* Ensure if one vertex is locked, `u` is the surviving locked vertex. */
    if (llocked[size_t(v)]) {
      std::swap(u, v);
    }

    /* Gather unique active neighbors of u and v + triangles containing both (u, v). */
    nb_u.clear();
    nb_v.clear();
    int32_t shared_tris = 0;
    bool deletes_locked_border = false;

    for (int32_t t : vtris[size_t(u)]) {
      if (!tris[size_t(t)].alive) {
        continue;
      }
      const int32_t *tv = tris[size_t(t)].v;
      bool has_v = false;
      for (int k = 0; k < 3; ++k) {
        if (tv[k] == v) {
          has_v = true;
        }
        else if (tv[k] != u) {
          nb_u.push_back(tv[k]);
        }
      }
      if (has_v) {
        ++shared_tris;
        for (int k = 0; k < 3; ++k) {
          if (tv[k] != u && tv[k] != v && llocked[size_t(u)] && llocked[size_t(tv[k])]) {
            deletes_locked_border = true;
          }
        }
      }
    }
    if (shared_tris == 0 || deletes_locked_border) {
      continue;
    }

    for (int32_t t : vtris[size_t(v)]) {
      if (!tris[size_t(t)].alive) {
        continue;
      }
      const int32_t *tv = tris[size_t(t)].v;
      for (int k = 0; k < 3; ++k) {
        if (tv[k] != v) {
          nb_v.push_back(tv[k]);
        }
      }
    }
    std::sort(nb_u.begin(), nb_u.end());
    nb_u.erase(std::unique(nb_u.begin(), nb_u.end()), nb_u.end());
    std::sort(nb_v.begin(), nb_v.end());
    nb_v.erase(std::unique(nb_v.begin(), nb_v.end()), nb_v.end());

    /* Manifold link condition: number of common neighbors must equal shared_tris. */
    int32_t common_nb = 0;
    size_t iu = 0, iv = 0;
    while (iu < nb_u.size() && iv < nb_v.size()) {
      if (nb_u[iu] == nb_v[iv]) {
        if (nb_u[iu] != u && nb_u[iu] != v) {
          ++common_nb;
          if (llocked[size_t(u)] && llocked[size_t(nb_u[iu])]) {
            deletes_locked_border = true;
          }
        }
        ++iu;
        ++iv;
      }
      else if (nb_u[iu] < nb_v[iv]) {
        ++iu;
      }
      else {
        ++iv;
      }
    }
    if (deletes_locked_border || common_nb != shared_tris) {
      continue;
    }

    /* Triangle normal flip check for all surviving incident triangles of u and v. */
    const Vec3d new_p = llocked[size_t(u)] ? lpos[size_t(u)] : top.opt_pos;
    bool flips = false;
    auto check_flips = [&](int32_t w) {
      for (int32_t t : vtris[size_t(w)]) {
        if (!tris[size_t(t)].alive) {
          continue;
        }
        const int32_t *tv = tris[size_t(t)].v;
        if ((tv[0] == u || tv[1] == u || tv[2] == u) &&
            (tv[0] == v || tv[1] == v || tv[2] == v))
        {
          continue;
        }
        const Vec3d p0 = lpos[size_t(tv[0])];
        const Vec3d p1 = lpos[size_t(tv[1])];
        const Vec3d p2 = lpos[size_t(tv[2])];
        const Vec3d old_n = cross3d(p1 - p0, p2 - p0);
        const double old_l = len3d(old_n);
        if (old_l <= 1e-12) {
          continue;
        }
        const Vec3d q0 = (tv[0] == u || tv[0] == v) ? new_p : p0;
        const Vec3d q1 = (tv[1] == u || tv[1] == v) ? new_p : p1;
        const Vec3d q2 = (tv[2] == u || tv[2] == v) ? new_p : p2;
        const Vec3d new_n = cross3d(q1 - q0, q2 - q0);
        const double new_l = len3d(new_n);
        if (new_l <= 1e-12 || dot3d(old_n, new_n) <= 0.1 * old_l * new_l) {
          flips = true;
          return;
        }
      }
    };
    check_flips(u);
    if (!flips) {
      check_flips(v);
    }
    if (flips) {
      continue;
    }

    /* Commit collapse: v merges into u! */
    if (!llocked[size_t(u)]) {
      lpos[size_t(u)] = new_p;
      const int32_t new_gid = int32_t(global_verts.size());
      global_verts.push_back({float(new_p.x), float(new_p.y), float(new_p.z)});
      l2g[size_t(u)] = new_gid;
    }
    const double comb_w = std::max(1.0, vweight[size_t(u)] + vweight[size_t(v)]);
    vq[size_t(u)].add(vq[size_t(v)]);
    vweight[size_t(u)] = comb_w;
    valive[size_t(v)] = 0u;
    ++vver[size_t(u)];
    ++vver[size_t(v)];

    for (int32_t t : vtris[size_t(v)]) {
      if (!tris[size_t(t)].alive) {
        continue;
      }
      int32_t *tv = tris[size_t(t)].v;
      for (int k = 0; k < 3; ++k) {
        if (tv[k] == v) {
          tv[k] = u;
        }
      }
      if (tv[0] == tv[1] || tv[1] == tv[2] || tv[2] == tv[0]) {
        tris[size_t(t)].alive = 0u;
        --active_tris;
      }
      else {
        vtris[size_t(u)].push_back(t);
      }
    }
    vtris[size_t(v)].clear();

    /* Remove dead triangle entries from u's list periodically and push updated edges. */
    std::vector<int32_t> unique_nbs;
    auto &ut = vtris[size_t(u)];
    size_t write_i = 0;
    for (size_t i = 0; i < ut.size(); ++i) {
      const int32_t t = ut[i];
      if (!tris[size_t(t)].alive) {
        continue;
      }
      ut[write_i++] = t;
      const int32_t *tv = tris[size_t(t)].v;
      for (int k = 0; k < 3; ++k) {
        if (tv[k] != u && valive[size_t(tv[k])]) {
          unique_nbs.push_back(tv[k]);
        }
      }
    }
    ut.resize(write_i);
    std::sort(unique_nbs.begin(), unique_nbs.end());
    unique_nbs.erase(std::unique(unique_nbs.begin(), unique_nbs.end()), unique_nbs.end());

    for (int32_t nb : unique_nbs) {
      EdgeCand ec{};
      if (compute_edge(u, nb, ec)) {
        pq.push(ec);
      }
    }

    const double err = std::sqrt(std::max(0.0, top.cost) / comb_w);
    if (err > max_err) {
      max_err = err;
    }
  }

  res.tris.reserve(size_t(active_tris) * 3u);
  for (const auto &t : tris) {
    if (!t.alive) {
      continue;
    }
    res.tris.push_back(l2g[size_t(t.v[0])]);
    res.tris.push_back(l2g[size_t(t.v[1])]);
    res.tris.push_back(l2g[size_t(t.v[2])]);
  }
  res.max_collapse_error = float(max_err);
  return res;
}

/* ==================== JUPITER-04: NANITE-DAG-CORE ==================== */

struct NaniteSphere {
  Vec3 c{0.0f, 0.0f, 0.0f};
  float r = 0.0f;
};

static NaniteSphere merge_spheres(const NaniteSphere &a, const NaniteSphere &b)
{
  if (a.r <= 0.0f) {
    return b;
  }
  if (b.r <= 0.0f) {
    return a;
  }
  const Vec3 d = b.c - a.c;
  const float dist = len3(d);
  if (dist + b.r <= a.r) {
    return a;
  }
  if (dist + a.r <= b.r) {
    return b;
  }
  const float new_r = 0.5f * (dist + a.r + b.r);
  const float t = (dist > 1e-12f) ? ((new_r - a.r) / dist) : 0.0f;
  return {a.c + d * t, new_r};
}

static NaniteSphere compute_tri_sphere(const std::vector<Vec3> &verts,
                                       const std::vector<int32_t> &tris)
{
  if (tris.empty()) {
    return {{0.0f, 0.0f, 0.0f}, 0.0f};
  }
  Vec3 bmin{1e30f, 1e30f, 1e30f};
  Vec3 bmax{-1e30f, -1e30f, -1e30f};
  for (int32_t vid : tris) {
    const Vec3 &p = verts[size_t(vid)];
    bmin.x = std::min(bmin.x, p.x);
    bmin.y = std::min(bmin.y, p.y);
    bmin.z = std::min(bmin.z, p.z);
    bmax.x = std::max(bmax.x, p.x);
    bmax.y = std::max(bmax.y, p.y);
    bmax.z = std::max(bmax.z, p.z);
  }
  Vec3 c = (bmin + bmax) * 0.5f;
  float r2 = 0.0f;
  for (int32_t vid : tris) {
    r2 = std::max(r2, len2_3(verts[size_t(vid)] - c));
  }
  float r = std::sqrt(r2);
  /* One Ritter refinement pass for tighter enclosing sphere. */
  for (int32_t vid : tris) {
    const Vec3 d = verts[size_t(vid)] - c;
    const float dl = len3(d);
    if (dl > r && dl > 1e-12f) {
      const float nr = 0.5f * (r + dl);
      c = c + d * ((nr - r) / dl);
      r = nr;
    }
  }
  /* Guarantee strict containment after float rounding. */
  for (int32_t vid : tris) {
    const float dl = len3(verts[size_t(vid)] - c);
    if (dl > r) {
      r = dl;
    }
  }
  return {c, r + 1e-6f};
}

static void compute_normal_cone(const std::vector<Vec3> &verts,
                                const std::vector<int32_t> &tris,
                                Vec3 &out_axis,
                                float &out_sin_cutoff)
{
  const int32_t nt = int32_t(tris.size() / 3);
  if (nt <= 0) {
    out_axis = {0.0f, 0.0f, 1.0f};
    out_sin_cutoff = -1.0f;
    return;
  }
  std::vector<Vec3> fns;
  fns.reserve(size_t(nt));
  Vec3 avg{0.0f, 0.0f, 0.0f};
  for (int32_t t = 0; t < nt; ++t) {
    const Vec3 &a = verts[size_t(tris[size_t(t) * 3u + 0u])];
    const Vec3 &b = verts[size_t(tris[size_t(t) * 3u + 1u])];
    const Vec3 &c = verts[size_t(tris[size_t(t) * 3u + 2u])];
    const Vec3 n = cross3(b - a, c - a);
    const float nl = len3(n);
    if (nl > 1e-12f) {
      const Vec3 un = n * (1.0f / nl);
      fns.push_back(un);
      avg = avg + un;
    }
  }
  const float al = len3(avg);
  if (fns.empty() || al <= 1e-5f) {
    out_axis = {0.0f, 0.0f, 1.0f};
    out_sin_cutoff = -1.0f;
    return;
  }
  out_axis = avg * (1.0f / al);
  float min_dot = 1.0f;
  for (const Vec3 &fn : fns) {
    min_dot = std::min(min_dot, dot3(out_axis, fn));
  }
  if (min_dot <= 0.14f) {
    /* Half-angle >= ~82 deg: never backface-cull conservatively. */
    out_sin_cutoff = -1.0f;
    return;
  }
  const float theta = std::acos(clampf(min_dot, -1.0f, 1.0f));
  out_sin_cutoff = std::sin(theta);
}

/* Partition triangles into spatially coherent meshlets (<= max_cluster_tris) via Morton ordering
 * and METIS-style dual-adjacency greedy BFS region growing. */
static std::vector<std::vector<int32_t>> partition_meshlets(const std::vector<Vec3> &verts,
                                                            const std::vector<int32_t> &tris,
                                                            int32_t max_cluster_tris)
{
  std::vector<std::vector<int32_t>> clusters;
  const int32_t nt = int32_t(tris.size() / 3);
  if (nt <= 0) {
    return clusters;
  }
  if (nt <= max_cluster_tris) {
    clusters.push_back(tris);
    return clusters;
  }

  Vec3 bmin{1e30f, 1e30f, 1e30f};
  Vec3 bmax{-1e30f, -1e30f, -1e30f};
  std::vector<Vec3> centroids(static_cast<size_t>(nt));
  for (int32_t t = 0; t < nt; ++t) {
    const Vec3 &a = verts[size_t(tris[size_t(t) * 3u + 0u])];
    const Vec3 &b = verts[size_t(tris[size_t(t) * 3u + 1u])];
    const Vec3 &c = verts[size_t(tris[size_t(t) * 3u + 2u])];
    const Vec3 mid = (a + b + c) * (1.0f / 3.0f);
    centroids[size_t(t)] = mid;
    bmin.x = std::min(bmin.x, mid.x);
    bmin.y = std::min(bmin.y, mid.y);
    bmin.z = std::min(bmin.z, mid.z);
    bmax.x = std::max(bmax.x, mid.x);
    bmax.y = std::max(bmax.y, mid.y);
    bmax.z = std::max(bmax.z, mid.z);
  }
  const float inv_dx = (bmax.x - bmin.x > 1e-8f) ? (1.0f / (bmax.x - bmin.x)) : 0.0f;
  const float inv_dy = (bmax.y - bmin.y > 1e-8f) ? (1.0f / (bmax.y - bmin.y)) : 0.0f;
  const float inv_dz = (bmax.z - bmin.z > 1e-8f) ? (1.0f / (bmax.z - bmin.z)) : 0.0f;

  std::vector<std::pair<uint32_t, int32_t>> morton_order(static_cast<size_t>(nt));
  for (int32_t t = 0; t < nt; ++t) {
    const Vec3 &m = centroids[size_t(t)];
    const uint32_t code =
        morton3d_10((m.x - bmin.x) * inv_dx, (m.y - bmin.y) * inv_dy, (m.z - bmin.z) * inv_dz);
    morton_order[size_t(t)] = {code, t};
  }
  std::sort(morton_order.begin(), morton_order.end());

  /* Dual adjacency via shared edges. */
  std::unordered_map<uint64_t, std::vector<int32_t>> edge_tris;
  edge_tris.reserve(size_t(nt) * 2u);
  for (int32_t t = 0; t < nt; ++t) {
    const int32_t i = tris[size_t(t) * 3u + 0u];
    const int32_t j = tris[size_t(t) * 3u + 1u];
    const int32_t k = tris[size_t(t) * 3u + 2u];
    edge_tris[make_edge_key(i, j)].push_back(t);
    edge_tris[make_edge_key(j, k)].push_back(t);
    edge_tris[make_edge_key(k, i)].push_back(t);
  }
  std::vector<std::vector<int32_t>> tri_adj(static_cast<size_t>(nt));
  for (const auto &kv : edge_tris) {
    const auto &list = kv.second;
    if (list.size() < 2u || list.size() > 8u) {
      continue;
    }
    for (size_t a = 0; a < list.size(); ++a) {
      for (size_t b = a + 1u; b < list.size(); ++b) {
        tri_adj[size_t(list[a])].push_back(list[b]);
        tri_adj[size_t(list[b])].push_back(list[a]);
      }
    }
  }

  std::vector<uint8_t> used(size_t(nt), 0u);
  std::vector<int32_t> in_frontier(size_t(nt), 0);
  std::vector<int32_t> vert_stamp(verts.size(), 0);
  int32_t cur_stamp = 1;
  std::vector<int32_t> frontier;
  frontier.reserve(256);

  for (const auto &mo : morton_order) {
    const int32_t seed = mo.second;
    if (used[size_t(seed)]) {
      continue;
    }
    ++cur_stamp;
    std::vector<int32_t> ctris;
    ctris.reserve(size_t(max_cluster_tris) * 3u);
    frontier.clear();

    Vec3 csum{0.0f, 0.0f, 0.0f};
    int32_t ccount = 0;

    auto add_tri = [&](int32_t t) {
      used[size_t(t)] = 1u;
      const int32_t v0 = tris[size_t(t) * 3u + 0u];
      const int32_t v1 = tris[size_t(t) * 3u + 1u];
      const int32_t v2 = tris[size_t(t) * 3u + 2u];
      ctris.push_back(v0);
      ctris.push_back(v1);
      ctris.push_back(v2);
      vert_stamp[size_t(v0)] = cur_stamp;
      vert_stamp[size_t(v1)] = cur_stamp;
      vert_stamp[size_t(v2)] = cur_stamp;
      csum = csum + centroids[size_t(t)];
      ++ccount;
      for (int32_t nb : tri_adj[size_t(t)]) {
        if (!used[size_t(nb)] && in_frontier[size_t(nb)] != cur_stamp) {
          in_frontier[size_t(nb)] = cur_stamp;
          frontier.push_back(nb);
        }
      }
    };

    add_tri(seed);
    while (ccount < max_cluster_tris && !frontier.empty()) {
      const Vec3 cc = csum * (1.0f / float(ccount));
      size_t best_fi = 0;
      float best_score = -1e30f;
      for (size_t fi = 0; fi < frontier.size(); ++fi) {
        const int32_t t = frontier[fi];
        if (used[size_t(t)]) {
          continue;
        }
        const int32_t v0 = tris[size_t(t) * 3u + 0u];
        const int32_t v1 = tris[size_t(t) * 3u + 1u];
        const int32_t v2 = tris[size_t(t) * 3u + 2u];
        const int32_t shared_v = (vert_stamp[size_t(v0)] == cur_stamp ? 1 : 0) +
                                 (vert_stamp[size_t(v1)] == cur_stamp ? 1 : 0) +
                                 (vert_stamp[size_t(v2)] == cur_stamp ? 1 : 0);
        const float dist = len3(centroids[size_t(t)] - cc);
        /* Favor boundary-minimizing shared vertices first, then spatial compactness. */
        const float score = float(shared_v) * 4.0f - dist;
        if (score > best_score) {
          best_score = score;
          best_fi = fi;
        }
      }
      const int32_t pick = frontier[best_fi];
      frontier[best_fi] = frontier.back();
      frontier.pop_back();
      if (!used[size_t(pick)]) {
        add_tri(pick);
      }
    }
    clusters.push_back(std::move(ctris));
  }
  return clusters;
}

struct NaniteCluster {
  int32_t id = 0;
  int32_t level = 0;
  bool is_root = true;
  std::vector<int32_t> tris;
  NaniteSphere bounds{};
  NaniteSphere lod_bounds{};
  NaniteSphere parent_lod_bounds{};
  float lod_error = 0.0f;
  float parent_lod_error = std::numeric_limits<float>::infinity();
  Vec3 cone_axis{0.0f, 0.0f, 1.0f};
  float cone_sin_cutoff = -1.0f;
};

struct NaniteDag {
  std::vector<Vec3> verts;
  std::vector<NaniteCluster> clusters;
  AngeloJupiterNaniteStats stats{};
};

struct NaniteRegistry {
  std::mutex mtx;
  int64_t next_handle = 1;
  std::unordered_map<int64_t, std::shared_ptr<NaniteDag>> dags;
};

static NaniteRegistry &nanite_registry()
{
  static NaniteRegistry reg;
  return reg;
}

static inline float nanite_project_error(const NaniteSphere &s,
                                         float error,
                                         const Vec3 &cam_pos,
                                         float proj_scale)
{
  if (error <= 0.0f) {
    return 0.0f;
  }
  if (!std::isfinite(error)) {
    return std::numeric_limits<float>::infinity();
  }
  const float dist = std::max(len3(s.c - cam_pos) - s.r, 1e-4f);
  return (error / dist) * proj_scale;
}

/* ==================== JUPITER-05: NVRTC-METAL-GEOM-JIT ==================== */

static inline float jssa_hash2i(int32_t x, int32_t y)
{
  uint32_t h = uint32_t(x) * 374761393u + uint32_t(y) * 668265263u;
  h = (h ^ (h >> 13u)) * 1274126177u;
  h = h ^ (h >> 16u);
  return float(h & 0x00FFFFFFu) * (1.0f / 16777216.0f);
}

static inline float jssa_noise2d(float x, float y)
{
  if (!std::isfinite(x) || !std::isfinite(y)) {
    return 0.0f;
  }
  x = clampf(x, -1e6f, 1e6f);
  y = clampf(y, -1e6f, 1e6f);
  const float fx_fl = std::floor(x);
  const float fy_fl = std::floor(y);
  const int32_t ix = int32_t(fx_fl);
  const int32_t iy = int32_t(fy_fl);
  const float fx = x - fx_fl;
  const float fy = y - fy_fl;
  const float ux = fx * fx * (3.0f - 2.0f * fx);
  const float uy = fy * fy * (3.0f - 2.0f * fy);
  const float n00 = jssa_hash2i(ix, iy);
  const float n10 = jssa_hash2i(ix + 1, iy);
  const float n01 = jssa_hash2i(ix, iy + 1);
  const float n11 = jssa_hash2i(ix + 1, iy + 1);
  const float nx0 = n00 + ux * (n10 - n00);
  const float nx1 = n01 + ux * (n11 - n01);
  return nx0 + uy * (nx1 - nx0);
}

static inline float jssa_fbm2d(float x, float y)
{
  float sum = 0.0f;
  float amp = 0.5f;
  float freq = 1.0f;
  for (int32_t oct = 0; oct < 4; ++oct) {
    sum += amp * jssa_noise2d(x * freq, y * freq);
    freq *= 2.0f;
    amp *= 0.5f;
  }
  return sum;
}

static inline float jssa_pow(float a, float b)
{
  const float aa = std::fabs(a);
  const float bb = clampf(b, -20.0f, 20.0f);
  if (aa <= 1e-12f) {
    return (bb <= 0.0f) ? 1.0f : 0.0f;
  }
  const float r = std::pow(aa, bb);
  return std::isfinite(r) ? r : 0.0f;
}

static inline float jssa_div(float a, float b)
{
  return (std::fabs(b) > 1e-12f) ? (a / b) : 0.0f;
}

static int32_t jssa_arity(int32_t op)
{
  switch (op) {
    case ANGELO_JSSA_CONST:
      return 0;
    case ANGELO_JSSA_MOV:
    case ANGELO_JSSA_NEG:
    case ANGELO_JSSA_ABS:
    case ANGELO_JSSA_SIN:
    case ANGELO_JSSA_COS:
    case ANGELO_JSSA_SQRT:
    case ANGELO_JSSA_EXP:
    case ANGELO_JSSA_LOG:
    case ANGELO_JSSA_FLOOR:
    case ANGELO_JSSA_CLAMP01:
      return 1;
    case ANGELO_JSSA_ADD:
    case ANGELO_JSSA_SUB:
    case ANGELO_JSSA_MUL:
    case ANGELO_JSSA_DIV:
    case ANGELO_JSSA_POW:
    case ANGELO_JSSA_MIN:
    case ANGELO_JSSA_MAX:
    case ANGELO_JSSA_NOISE2D:
    case ANGELO_JSSA_FBM2D:
      return 2;
    case ANGELO_JSSA_FMA:
      return 3;
    default:
      return -1;
  }
}

static float jssa_eval_op(int32_t op, float a, float b, float c, float imm)
{
  float r = 0.0f;
  switch (op) {
    case ANGELO_JSSA_CONST: r = imm; break;
    case ANGELO_JSSA_MOV: r = a; break;
    case ANGELO_JSSA_ADD: r = a + b; break;
    case ANGELO_JSSA_SUB: r = a - b; break;
    case ANGELO_JSSA_MUL: r = a * b; break;
    case ANGELO_JSSA_DIV: r = jssa_div(a, b); break;
    case ANGELO_JSSA_FMA: r = std::fma(a, b, c); break;
    case ANGELO_JSSA_POW: r = jssa_pow(a, b); break;
    case ANGELO_JSSA_MIN: r = std::min(a, b); break;
    case ANGELO_JSSA_MAX: r = std::max(a, b); break;
    case ANGELO_JSSA_NEG: r = -a; break;
    case ANGELO_JSSA_ABS: r = std::fabs(a); break;
    case ANGELO_JSSA_SIN: r = std::sin(a); break;
    case ANGELO_JSSA_COS: r = std::cos(a); break;
    case ANGELO_JSSA_SQRT: r = std::sqrt(std::max(0.0f, a)); break;
    case ANGELO_JSSA_EXP: r = std::exp(clampf(a, -20.0f, 20.0f)); break;
    case ANGELO_JSSA_LOG: r = std::log(std::max(1e-6f, a)); break;
    case ANGELO_JSSA_FLOOR: r = std::floor(a); break;
    case ANGELO_JSSA_CLAMP01: r = clampf(a, 0.0f, 1.0f); break;
    case ANGELO_JSSA_NOISE2D: r = jssa_noise2d(a, b); break;
    case ANGELO_JSSA_FBM2D: r = jssa_fbm2d(a, b); break;
    default: r = 0.0f; break;
  }
  return std::isfinite(r) ? r : 0.0f;
}

static bool jssa_validate(const AngeloJupiterSsaInstr *instrs,
                          int32_t num_instrs,
                          int32_t out_rx,
                          int32_t out_ry,
                          int32_t out_rz)
{
  if (!instrs || num_instrs < 1 || num_instrs > 256) {
    return false;
  }
  if (out_rx < 0 || out_rx >= 64 || out_ry < 0 || out_ry >= 64 || out_rz < 0 || out_rz >= 64) {
    return false;
  }
  for (int32_t i = 0; i < num_instrs; ++i) {
    const AngeloJupiterSsaInstr &ins = instrs[i];
    const int32_t ar = jssa_arity(ins.op);
    if (ar < 0 || ins.dst < 0 || ins.dst >= 64) {
      return false;
    }
    if (ins.op == ANGELO_JSSA_CONST && !std::isfinite(ins.imm)) {
      return false;
    }
    if (ar >= 1 && (ins.a < 0 || ins.a >= 64)) {
      return false;
    }
    if (ar >= 2 && (ins.b < 0 || ins.b >= 64)) {
      return false;
    }
    if (ar >= 3 && (ins.c < 0 || ins.c >= 64)) {
      return false;
    }
  }
  return true;
}

/* SSA Optimization Pass: Constant Folding + Backward Liveness Dead-Instruction Elimination. */
static std::vector<AngeloJupiterSsaInstr> jssa_optimize(const AngeloJupiterSsaInstr *instrs,
                                                        int32_t num_instrs,
                                                        int32_t out_rx,
                                                        int32_t out_ry,
                                                        int32_t out_rz)
{
  std::vector<AngeloJupiterSsaInstr> folded;
  folded.reserve(size_t(num_instrs));

  bool is_const[64];
  float const_val[64];
  for (int32_t r = 0; r < 64; ++r) {
    is_const[r] = (r >= 6);
    const_val[r] = 0.0f;
  }

  for (int32_t i = 0; i < num_instrs; ++i) {
    AngeloJupiterSsaInstr ins = instrs[i];
    const int32_t ar = jssa_arity(ins.op);
    /* Canonicalize unused operands so neither optimizer nor evaluator ever reads unvalidated regs. */
    if (ar < 1) ins.a = 0;
    if (ar < 2) ins.b = 0;
    if (ar < 3) ins.c = 0;
    if (ins.op != ANGELO_JSSA_CONST) ins.imm = 0.0f;
    if (ins.op == ANGELO_JSSA_CONST) {
      is_const[ins.dst] = true;
      const_val[ins.dst] = ins.imm;
      folded.push_back(ins);
    }
    else if (ar == 1 && is_const[ins.a]) {
      const float v = jssa_eval_op(ins.op, const_val[ins.a], 0.0f, 0.0f, 0.0f);
      AngeloJupiterSsaInstr c{ANGELO_JSSA_CONST, ins.dst, 0, 0, 0, v};
      is_const[ins.dst] = true;
      const_val[ins.dst] = v;
      folded.push_back(c);
    }
    else if (ar == 2 && is_const[ins.a] && is_const[ins.b]) {
      const float v = jssa_eval_op(ins.op, const_val[ins.a], const_val[ins.b], 0.0f, 0.0f);
      AngeloJupiterSsaInstr c{ANGELO_JSSA_CONST, ins.dst, 0, 0, 0, v};
      is_const[ins.dst] = true;
      const_val[ins.dst] = v;
      folded.push_back(c);
    }
    else if (ar == 3 && is_const[ins.a] && is_const[ins.b] && is_const[ins.c]) {
      const float v =
          jssa_eval_op(ins.op, const_val[ins.a], const_val[ins.b], const_val[ins.c], 0.0f);
      AngeloJupiterSsaInstr c{ANGELO_JSSA_CONST, ins.dst, 0, 0, 0, v};
      is_const[ins.dst] = true;
      const_val[ins.dst] = v;
      folded.push_back(c);
    }
    else {
      is_const[ins.dst] = false;
      folded.push_back(ins);
    }
  }

  /* Backward liveness pass to eliminate dead instructions. */
  bool live[64] = {};
  live[out_rx] = true;
  live[out_ry] = true;
  live[out_rz] = true;

  std::vector<uint8_t> keep(folded.size(), 0u);
  for (int32_t i = int32_t(folded.size()) - 1; i >= 0; --i) {
    const AngeloJupiterSsaInstr &ins = folded[size_t(i)];
    if (!live[ins.dst]) {
      continue;
    }
    keep[size_t(i)] = 1u;
    live[ins.dst] = false;
    const int32_t ar = jssa_arity(ins.op);
    if (ar >= 1) {
      live[ins.a] = true;
    }
    if (ar >= 2) {
      live[ins.b] = true;
    }
    if (ar >= 3) {
      live[ins.c] = true;
    }
  }

  std::vector<AngeloJupiterSsaInstr> out;
  out.reserve(folded.size());
  for (size_t i = 0; i < folded.size(); ++i) {
    if (keep[i]) {
      out.push_back(folded[i]);
    }
  }
  return out;
}

static std::string format_float_lit(float v)
{
  std::ostringstream oss;
  oss.imbue(std::locale::classic());
  oss << std::scientific << std::setprecision(9) << double(std::isfinite(v) ? v : 0.0f) << 'f';
  return oss.str();
}

static std::string jssa_emit_gpu_source(const std::vector<AngeloJupiterSsaInstr> &prog,
                                        int32_t out_rx,
                                        int32_t out_ry,
                                        int32_t out_rz,
                                        bool is_metal)
{
  bool used_reg[64] = {};
  for (int32_t r = 0; r < 6; ++r) {
    used_reg[r] = true;
  }
  used_reg[out_rx] = true;
  used_reg[out_ry] = true;
  used_reg[out_rz] = true;
  for (const auto &ins : prog) {
    used_reg[ins.dst] = true;
    const int32_t ar = jssa_arity(ins.op);
    if (ar >= 1) used_reg[ins.a] = true;
    if (ar >= 2) used_reg[ins.b] = true;
    if (ar >= 3) used_reg[ins.c] = true;
  }

  std::string s;
  s.reserve(4096);

  if (is_metal) {
    s += "#include <metal_stdlib>\nusing namespace metal;\n\n";
    s += "struct JupiterJitParams {\n";
    s += "  int count; int nu; int nv; int has_in_xyz;\n";
    s += "  float u0; float du; float v0; float dv;\n";
    s += "};\n\n";
    s += "inline float jssa_hash2i(int x, int y) {\n";
    s += "  uint h = uint(x) * 374761393u + uint(y) * 668265263u;\n";
    s += "  h = (h ^ (h >> 13u)) * 1274126177u;\n";
    s += "  h = h ^ (h >> 16u);\n";
    s += "  return float(h & 0x00FFFFFFu) * (1.0f / 16777216.0f);\n";
    s += "}\n";
    s += "inline float jssa_noise2d(float x, float y) {\n";
    s += "  if (!isfinite(x) || !isfinite(y)) return 0.0f;\n";
    s += "  x = clamp(x, -1e6f, 1e6f); y = clamp(y, -1e6f, 1e6f);\n";
    s += "  float fx_fl = floor(x); float fy_fl = floor(y);\n";
    s += "  int ix = int(fx_fl); int iy = int(fy_fl);\n";
    s += "  float fx = x - fx_fl; float fy = y - fy_fl;\n";
    s += "  float ux = fx * fx * (3.0f - 2.0f * fx);\n";
    s += "  float uy = fy * fy * (3.0f - 2.0f * fy);\n";
    s += "  float n00 = jssa_hash2i(ix, iy); float n10 = jssa_hash2i(ix + 1, iy);\n";
    s += "  float n01 = jssa_hash2i(ix, iy + 1); float n11 = jssa_hash2i(ix + 1, iy + 1);\n";
    s += "  return (n00 + ux * (n10 - n00)) + uy * ((n01 + ux * (n11 - n01)) - (n00 + ux * (n10 - n00)));\n";
    s += "}\n";
    s += "inline float jssa_fbm2d(float x, float y) {\n";
    s += "  float sum = 0.0f; float amp = 0.5f; float freq = 1.0f;\n";
    s += "  for (int oct = 0; oct < 4; ++oct) {\n";
    s += "    sum += amp * jssa_noise2d(x * freq, y * freq);\n";
    s += "    freq *= 2.0f; amp *= 0.5f;\n";
    s += "  }\n  return sum;\n}\n";
    s += "inline float jssa_pow(float a, float b) {\n";
    s += "  float aa = fabs(a); float bb = clamp(b, -20.0f, 20.0f);\n";
    s += "  if (aa <= 1e-12f) return (bb <= 0.0f) ? 1.0f : 0.0f;\n";
    s += "  float r = pow(aa, bb); return isfinite(r) ? r : 0.0f;\n";
    s += "}\n";
    s += "inline float jssa_div(float a, float b) { return (fabs(b) > 1e-12f) ? (a / b) : 0.0f; }\n\n";
    s += "kernel void angelo_jit_kernel(\n";
    s += "    device const float *in_xyz [[buffer(0)]],\n";
    s += "    device float *out_xyz [[buffer(1)]],\n";
    s += "    constant JupiterJitParams &P [[buffer(2)]],\n";
    s += "    uint gid [[thread_position_in_grid]]) {\n";
    s += "  int idx = int(gid);\n";
    s += "  if (idx >= P.count) return;\n";
    s += "  int iu = idx % P.nu; int iv = idx / P.nu;\n";
    s += "  float r0 = P.u0 + float(iu) * P.du;\n";
    s += "  float r1 = P.v0 + float(iv) * P.dv;\n";
    s += "  float r2 = (P.has_in_xyz != 0) ? in_xyz[idx * 3 + 0] : r0;\n";
    s += "  float r3 = (P.has_in_xyz != 0) ? in_xyz[idx * 3 + 1] : r1;\n";
    s += "  float r4 = (P.has_in_xyz != 0) ? in_xyz[idx * 3 + 2] : 0.0f;\n";
    s += "  float r5 = (P.count > 1) ? (float(idx) / float(P.count - 1)) : 0.0f;\n";
  }
  else {
    /* Pure self-contained NVRTC CUDA C++ (zero system #include dependencies). */
    s += "__device__ __forceinline__ float jssa_clamp(float v, float lo, float hi) {\n";
    s += "  return v < lo ? lo : (v > hi ? hi : v);\n}\n";
    s += "__device__ __forceinline__ float jssa_hash2i(int x, int y) {\n";
    s += "  unsigned int h = (unsigned int)x * 374761393u + (unsigned int)y * 668265263u;\n";
    s += "  h = (h ^ (h >> 13u)) * 1274126177u;\n";
    s += "  h = h ^ (h >> 16u);\n";
    s += "  return (float)(h & 0x00FFFFFFu) * (1.0f / 16777216.0f);\n}\n";
    s += "__device__ __forceinline__ float jssa_noise2d(float x, float y) {\n";
    s += "  if (!isfinite(x) || !isfinite(y)) return 0.0f;\n";
    s += "  x = jssa_clamp(x, -1e6f, 1e6f); y = jssa_clamp(y, -1e6f, 1e6f);\n";
    s += "  float fx_fl = floorf(x); float fy_fl = floorf(y);\n";
    s += "  int ix = (int)fx_fl; int iy = (int)fy_fl;\n";
    s += "  float fx = x - fx_fl; float fy = y - fy_fl;\n";
    s += "  float ux = fx * fx * (3.0f - 2.0f * fx);\n";
    s += "  float uy = fy * fy * (3.0f - 2.0f * fy);\n";
    s += "  float n00 = jssa_hash2i(ix, iy); float n10 = jssa_hash2i(ix + 1, iy);\n";
    s += "  float n01 = jssa_hash2i(ix, iy + 1); float n11 = jssa_hash2i(ix + 1, iy + 1);\n";
    s += "  float nx0 = n00 + ux * (n10 - n00); float nx1 = n01 + ux * (n11 - n01);\n";
    s += "  return nx0 + uy * (nx1 - nx0);\n}\n";
    s += "__device__ __forceinline__ float jssa_fbm2d(float x, float y) {\n";
    s += "  float sum = 0.0f; float amp = 0.5f; float freq = 1.0f;\n";
    s += "  for (int oct = 0; oct < 4; ++oct) {\n";
    s += "    sum += amp * jssa_noise2d(x * freq, y * freq);\n";
    s += "    freq *= 2.0f; amp *= 0.5f;\n";
    s += "  }\n  return sum;\n}\n";
    s += "__device__ __forceinline__ float jssa_pow(float a, float b) {\n";
    s += "  float aa = fabsf(a); float bb = jssa_clamp(b, -20.0f, 20.0f);\n";
    s += "  if (aa <= 1e-12f) return (bb <= 0.0f) ? 1.0f : 0.0f;\n";
    s += "  float r = powf(aa, bb); return isfinite(r) ? r : 0.0f;\n}\n";
    s += "__device__ __forceinline__ float jssa_div(float a, float b) {\n";
    s += "  return (fabsf(b) > 1e-12f) ? (a / b) : 0.0f;\n}\n\n";
    s += "extern \"C\" __global__ void angelo_jit_kernel(\n";
    s += "    const float *in_xyz, float *out_xyz, int count, int nu, int nv,\n";
    s += "    int has_in_xyz, float u0, float du, float v0, float dv) {\n";
    s += "  int idx = (int)(blockIdx.x * blockDim.x + threadIdx.x);\n";
    s += "  if (idx >= count) return;\n";
    s += "  (void)nv;\n";
    s += "  int iu = idx % nu; int iv = idx / nu;\n";
    s += "  float r0 = u0 + (float)iu * du;\n";
    s += "  float r1 = v0 + (float)iv * dv;\n";
    s += "  float r2 = (has_in_xyz != 0) ? in_xyz[idx * 3 + 0] : r0;\n";
    s += "  float r3 = (has_in_xyz != 0) ? in_xyz[idx * 3 + 1] : r1;\n";
    s += "  float r4 = (has_in_xyz != 0) ? in_xyz[idx * 3 + 2] : 0.0f;\n";
    s += "  float r5 = (count > 1) ? ((float)idx / (float)(count - 1)) : 0.0f;\n";
  }

  for (int32_t r = 6; r < 64; ++r) {
    if (used_reg[r]) {
      char decl[32];
      std::snprintf(decl, sizeof(decl), "  float r%d = 0.0f;\n", r);
      s += decl;
    }
  }

  auto rn = [](int32_t r) { return "r" + std::to_string(r); };
  for (const auto &ins : prog) {
    const std::string d = rn(ins.dst);
    const std::string a = rn(ins.a);
    const std::string b = rn(ins.b);
    const std::string c = rn(ins.c);
    s += "  " + d + " = ";
    switch (ins.op) {
      case ANGELO_JSSA_CONST: s += format_float_lit(ins.imm); break;
      case ANGELO_JSSA_MOV: s += a; break;
      case ANGELO_JSSA_ADD: s += a + " + " + b; break;
      case ANGELO_JSSA_SUB: s += a + " - " + b; break;
      case ANGELO_JSSA_MUL: s += a + " * " + b; break;
      case ANGELO_JSSA_DIV: s += "jssa_div(" + a + ", " + b + ")"; break;
      case ANGELO_JSSA_FMA:
        s += (is_metal ? "fma(" : "fmaf(") + a + ", " + b + ", " + c + ")";
        break;
      case ANGELO_JSSA_POW: s += "jssa_pow(" + a + ", " + b + ")"; break;
      case ANGELO_JSSA_MIN:
        s += (is_metal ? "min(" : "fminf(") + a + ", " + b + ")";
        break;
      case ANGELO_JSSA_MAX:
        s += (is_metal ? "max(" : "fmaxf(") + a + ", " + b + ")";
        break;
      case ANGELO_JSSA_NEG: s += "-(" + a + ")"; break;
      case ANGELO_JSSA_ABS: s += (is_metal ? "fabs(" : "fabsf(") + a + ")"; break;
      case ANGELO_JSSA_SIN: s += (is_metal ? "sin(" : "sinf(") + a + ")"; break;
      case ANGELO_JSSA_COS: s += (is_metal ? "cos(" : "cosf(") + a + ")"; break;
      case ANGELO_JSSA_SQRT:
        s += (is_metal ? "sqrt(max(0.0f, " : "sqrtf(fmaxf(0.0f, ") + a + "))";
        break;
      case ANGELO_JSSA_EXP:
        s += (is_metal ? "exp(clamp(" : "expf(jssa_clamp(") + a + ", -20.0f, 20.0f))";
        break;
      case ANGELO_JSSA_LOG:
        s += (is_metal ? "log(max(1e-6f, " : "logf(fmaxf(1e-6f, ") + a + "))";
        break;
      case ANGELO_JSSA_FLOOR: s += (is_metal ? "floor(" : "floorf(") + a + ")"; break;
      case ANGELO_JSSA_CLAMP01:
        s += (is_metal ? "clamp(" : "jssa_clamp(") + a + ", 0.0f, 1.0f)";
        break;
      case ANGELO_JSSA_NOISE2D: s += "jssa_noise2d(" + a + ", " + b + ")"; break;
      case ANGELO_JSSA_FBM2D: s += "jssa_fbm2d(" + a + ", " + b + ")"; break;
      default: s += "0.0f"; break;
    }
    s += ";\n";
  }

  s += "  float ox = " + rn(out_rx) + ";\n";
  s += "  float oy = " + rn(out_ry) + ";\n";
  s += "  float oz = " + rn(out_rz) + ";\n";
  s += "  out_xyz[idx * 3 + 0] = isfinite(ox) ? ox : 0.0f;\n";
  s += "  out_xyz[idx * 3 + 1] = isfinite(oy) ? oy : 0.0f;\n";
  s += "  out_xyz[idx * 3 + 2] = isfinite(oz) ? oz : 0.0f;\n";
  s += "}\n";
  return s;
}

struct JitProgramKey {
  int32_t out_rx = 0;
  int32_t out_ry = 0;
  int32_t out_rz = 0;
  int32_t target_backend = ANGELO_GPUSIM_BACKEND_CPU;
  uint64_t hash = 0;
  std::vector<uint32_t> words;

  bool operator==(const JitProgramKey &o) const
  {
    return hash == o.hash && out_rx == o.out_rx && out_ry == o.out_ry && out_rz == o.out_rz &&
           target_backend == o.target_backend && words == o.words;
  }
};

struct JitProgramKeyHash {
  size_t operator()(const JitProgramKey &k) const noexcept
  {
    return size_t(k.hash);
  }
};

static JitProgramKey make_jit_key(const AngeloJupiterSsaInstr *instrs,
                                  int32_t num_instrs,
                                  int32_t out_rx,
                                  int32_t out_ry,
                                  int32_t out_rz,
                                  int32_t target_backend)
{
  JitProgramKey k;
  k.out_rx = out_rx;
  k.out_ry = out_ry;
  k.out_rz = out_rz;
  k.target_backend = target_backend;
  k.words.reserve(size_t(num_instrs) * 6u);

  uint64_t h = 14695981039346656037ULL;
  auto mix32 = [&](uint32_t w) {
    for (int b = 0; b < 4; ++b) {
      h ^= uint64_t((w >> (b * 8)) & 0xFFu);
      h *= 1099511628211ULL;
    }
  };
  mix32(uint32_t(out_rx));
  mix32(uint32_t(out_ry));
  mix32(uint32_t(out_rz));
  mix32(uint32_t(target_backend));
  mix32(uint32_t(num_instrs));

  for (int32_t i = 0; i < num_instrs; ++i) {
    const int32_t ar = jssa_arity(instrs[i].op);
    const int32_t ca = (ar >= 1) ? instrs[i].a : 0;
    const int32_t cb = (ar >= 2) ? instrs[i].b : 0;
    const int32_t cc = (ar >= 3) ? instrs[i].c : 0;
    const float cimm = (instrs[i].op == ANGELO_JSSA_CONST) ? instrs[i].imm : 0.0f;
    uint32_t imm_bits = 0;
    std::memcpy(&imm_bits, &cimm, sizeof(uint32_t));
    const uint32_t w[6] = {
        uint32_t(instrs[i].op),
        uint32_t(instrs[i].dst),
        uint32_t(ca),
        uint32_t(cb),
        uint32_t(cc),
        imm_bits,
    };
    for (uint32_t v : w) {
      k.words.push_back(v);
      mix32(v);
    }
  }
  k.hash = h;
  return k;
}

struct JitKernelEntry {
  int32_t backend = ANGELO_GPUSIM_BACKEND_CPU;
  int32_t out_rx = 0;
  int32_t out_ry = 1;
  int32_t out_rz = 2;
  std::vector<AngeloJupiterSsaInstr> opt_prog;
  void *gpu_opaque = nullptr;
  uint64_t last_use_seq = 0;

  ~JitKernelEntry()
  {
    if (!gpu_opaque) {
      return;
    }
#ifdef __APPLE__
    if (backend == ANGELO_GPUSIM_BACKEND_METAL) {
      angelo_jupiter_metal_jit_release(gpu_opaque);
      gpu_opaque = nullptr;
    }
#endif
#ifdef ANGELO_GPUSIM_HAS_CUDA
    if (backend == ANGELO_GPUSIM_BACKEND_CUDA) {
      angelo_jupiter_cuda_jit_release(gpu_opaque);
      gpu_opaque = nullptr;
    }
#endif
  }
};

struct JitHandleRecord {
  std::shared_ptr<JitKernelEntry> kernel;
  bool explicit_gpu = false;
};

struct JitRegistry {
  std::mutex mtx;
  int64_t next_handle = 1;
  uint64_t lru_seq = 1;
  uint64_t cache_hits = 0;
  static constexpr size_t kMaxCacheEntries = 256u;
  std::unordered_map<JitProgramKey, std::shared_ptr<JitKernelEntry>, JitProgramKeyHash> cache;
  std::unordered_map<int64_t, JitHandleRecord> handles;
};

static JitRegistry &jit_registry()
{
  static JitRegistry reg;
  return reg;
}

static void jit_eval_cpu(const JitKernelEntry &k,
                         const float *in_xyz,
                         int32_t nu,
                         int32_t nv,
                         float u0,
                         float u1,
                         float v0,
                         float v1,
                         float *out_xyz)
{
  const int32_t count = nu * nv;
  const float du = (nu > 1) ? ((u1 - u0) / float(nu - 1)) : 0.0f;
  const float dv = (nv > 1) ? ((v1 - v0) / float(nv - 1)) : 0.0f;
  const float inv_cm1 = (count > 1) ? (1.0f / float(count - 1)) : 0.0f;
  const AngeloJupiterSsaInstr *prog = k.opt_prog.data();
  const int32_t nprog = int32_t(k.opt_prog.size());
  const int32_t rx = k.out_rx;
  const int32_t ry = k.out_ry;
  const int32_t rz = k.out_rz;

  angelo_gpu_sim::parallel_for(
      count,
      [&](int32_t beg, int32_t end) {
        float regs[64];
        for (int32_t idx = beg; idx < end; ++idx) {
          const int32_t iu = idx % nu;
          const int32_t iv = idx / nu;
          const float u = u0 + float(iu) * du;
          const float v = v0 + float(iv) * dv;
          std::memset(regs + 6, 0, sizeof(float) * 58u);
          regs[0] = u;
          regs[1] = v;
          if (in_xyz) {
            regs[2] = in_xyz[size_t(idx) * 3u + 0u];
            regs[3] = in_xyz[size_t(idx) * 3u + 1u];
            regs[4] = in_xyz[size_t(idx) * 3u + 2u];
          }
          else {
            regs[2] = u;
            regs[3] = v;
            regs[4] = 0.0f;
          }
          regs[5] = float(idx) * inv_cm1;

          for (int32_t p = 0; p < nprog; ++p) {
            const AngeloJupiterSsaInstr &ins = prog[p];
            const int32_t ar = jssa_arity(ins.op);
            const float va = (ar >= 1) ? regs[ins.a] : 0.0f;
            const float vb = (ar >= 2) ? regs[ins.b] : 0.0f;
            const float vc = (ar >= 3) ? regs[ins.c] : 0.0f;
            regs[ins.dst] = jssa_eval_op(ins.op, va, vb, vc, ins.imm);
          }

          out_xyz[size_t(idx) * 3u + 0u] = std::isfinite(regs[rx]) ? regs[rx] : 0.0f;
          out_xyz[size_t(idx) * 3u + 1u] = std::isfinite(regs[ry]) ? regs[ry] : 0.0f;
          out_xyz[size_t(idx) * 3u + 2u] = std::isfinite(regs[rz]) ? regs[rz] : 0.0f;
        }
      },
      256);
}

/* ==================== JUPITER-06: TRIANGLE BVH + QUAD RETOPO + ABF++ ==================== */

struct Aabb {
  Vec3 mn{1e30f, 1e30f, 1e30f};
  Vec3 mx{-1e30f, -1e30f, -1e30f};

  void expand(const Vec3 &p)
  {
    mn.x = std::min(mn.x, p.x);
    mn.y = std::min(mn.y, p.y);
    mn.z = std::min(mn.z, p.z);
    mx.x = std::max(mx.x, p.x);
    mx.y = std::max(mx.y, p.y);
    mx.z = std::max(mx.z, p.z);
  }

  void expand(const Aabb &b)
  {
    expand(b.mn);
    expand(b.mx);
  }

  float dist2_point(const Vec3 &p) const
  {
    const float dx = (p.x < mn.x) ? (mn.x - p.x) : ((p.x > mx.x) ? (p.x - mx.x) : 0.0f);
    const float dy = (p.y < mn.y) ? (mn.y - p.y) : ((p.y > mx.y) ? (p.y - mx.y) : 0.0f);
    const float dz = (p.z < mn.z) ? (mn.z - p.z) : ((p.z > mx.z) ? (p.z - mx.z) : 0.0f);
    return dx * dx + dy * dy + dz * dz;
  }
};

/* Exact closest point on triangle (Ericson, Real-Time Collision Detection). */
static Vec3 closest_point_on_triangle(const Vec3 &p, const Vec3 &a, const Vec3 &b, const Vec3 &c)
{
  const Vec3 ab = b - a;
  const Vec3 ac = c - a;
  const Vec3 ap = p - a;
  const float d1 = dot3(ab, ap);
  const float d2 = dot3(ac, ap);
  if (d1 <= 0.0f && d2 <= 0.0f) {
    return a;
  }

  const Vec3 bp = p - b;
  const float d3 = dot3(ab, bp);
  const float d4 = dot3(ac, bp);
  if (d3 >= 0.0f && d4 <= d3) {
    return b;
  }

  const float vc = d1 * d4 - d3 * d2;
  if (vc <= 0.0f && d1 >= 0.0f && d3 <= 0.0f) {
    const float v = d1 / std::max(d1 - d3, 1e-12f);
    return a + ab * v;
  }

  const Vec3 cp = p - c;
  const float d5 = dot3(ab, cp);
  const float d6 = dot3(ac, cp);
  if (d6 >= 0.0f && d5 <= d6) {
    return c;
  }

  const float vb = d5 * d2 - d1 * d6;
  if (vb <= 0.0f && d2 >= 0.0f && d6 <= 0.0f) {
    const float w = d2 / std::max(d2 - d6, 1e-12f);
    return a + ac * w;
  }

  const float va = d3 * d6 - d5 * d4;
  if (va <= 0.0f && (d4 - d3) >= 0.0f && (d5 - d6) >= 0.0f) {
    const float w = (d4 - d3) / std::max((d4 - d3) + (d5 - d6), 1e-12f);
    return b + (c - b) * w;
  }

  const float denom = 1.0f / std::max(va + vb + vc, 1e-12f);
  const float v = vb * denom;
  const float w = vc * denom;
  return a + ab * v + ac * w;
}

struct TriBvh {
  struct Node {
    Aabb box;
    int32_t left = -1;
    int32_t right = -1;
    int32_t start = 0;
    int32_t count = 0;
  };

  std::vector<Vec3> verts;
  std::vector<int32_t> tris;
  std::vector<Vec3> tri_normals;
  std::vector<int32_t> order;
  std::vector<Node> nodes;

  void build(const std::vector<Vec3> &in_verts, const std::vector<int32_t> &in_tris)
  {
    verts = in_verts;
    tris = in_tris;
    const int32_t nt = int32_t(tris.size() / 3);
    tri_normals.resize(size_t(nt));
    order.resize(size_t(nt));
    std::vector<Aabb> tboxes(static_cast<size_t>(nt));
    std::vector<Vec3> tcent(static_cast<size_t>(nt));

    for (int32_t t = 0; t < nt; ++t) {
      order[size_t(t)] = t;
      const Vec3 &a = verts[size_t(tris[size_t(t) * 3u + 0u])];
      const Vec3 &b = verts[size_t(tris[size_t(t) * 3u + 1u])];
      const Vec3 &c = verts[size_t(tris[size_t(t) * 3u + 2u])];
      tri_normals[size_t(t)] = normalize3(cross3(b - a, c - a));
      tboxes[size_t(t)].expand(a);
      tboxes[size_t(t)].expand(b);
      tboxes[size_t(t)].expand(c);
      tcent[size_t(t)] = (a + b + c) * (1.0f / 3.0f);
    }

    nodes.clear();
    nodes.reserve(size_t(nt) * 2u);
    if (nt > 0) {
      build_rec(0, nt, tboxes, tcent);
    }
  }

  int32_t build_rec(int32_t beg,
                    int32_t end,
                    const std::vector<Aabb> &tboxes,
                    const std::vector<Vec3> &tcent)
  {
    const int32_t id = int32_t(nodes.size());
    nodes.push_back(Node{});
    Aabb box;
    Aabb cbox;
    for (int32_t i = beg; i < end; ++i) {
      const int32_t t = order[size_t(i)];
      box.expand(tboxes[size_t(t)]);
      cbox.expand(tcent[size_t(t)]);
    }
    nodes[size_t(id)].box = box;
    const int32_t cnt = end - beg;
    if (cnt <= 4) {
      nodes[size_t(id)].start = beg;
      nodes[size_t(id)].count = cnt;
      return id;
    }

    const Vec3 ext = cbox.mx - cbox.mn;
    int32_t axis = 0;
    if (ext.y > ext.x && ext.y >= ext.z) axis = 1;
    else if (ext.z > ext.x && ext.z > ext.y) axis = 2;

    const int32_t mid = beg + cnt / 2;
    std::nth_element(
        order.begin() + beg, order.begin() + mid, order.begin() + end, [&](int32_t a, int32_t b) {
          const Vec3 &ca = tcent[size_t(a)];
          const Vec3 &cb = tcent[size_t(b)];
          if (axis == 0) return ca.x < cb.x;
          if (axis == 1) return ca.y < cb.y;
          return ca.z < cb.z;
        });

    const int32_t l = build_rec(beg, mid, tboxes, tcent);
    const int32_t r = build_rec(mid, end, tboxes, tcent);
    nodes[size_t(id)].left = l;
    nodes[size_t(id)].right = r;
    return id;
  }

  void closest(const Vec3 &p, Vec3 &out_pt, Vec3 &out_n) const
  {
    if (nodes.empty()) {
      out_pt = p;
      out_n = {0.0f, 0.0f, 1.0f};
      return;
    }
    float best_d2 = 1e30f;
    out_pt = p;
    out_n = {0.0f, 0.0f, 1.0f};

    int32_t stack[64];
    int32_t sp = 0;
    stack[sp++] = 0;

    while (sp > 0) {
      const Node &nd = nodes[size_t(stack[--sp])];
      if (nd.box.dist2_point(p) >= best_d2) {
        continue;
      }
      if (nd.count > 0) {
        for (int32_t i = 0; i < nd.count; ++i) {
          const int32_t t = order[size_t(nd.start + i)];
          const Vec3 &a = verts[size_t(tris[size_t(t) * 3u + 0u])];
          const Vec3 &b = verts[size_t(tris[size_t(t) * 3u + 1u])];
          const Vec3 &c = verts[size_t(tris[size_t(t) * 3u + 2u])];
          const Vec3 cp = closest_point_on_triangle(p, a, b, c);
          const float d2 = len2_3(cp - p);
          if (d2 < best_d2) {
            best_d2 = d2;
            out_pt = cp;
            out_n = tri_normals[size_t(t)];
          }
        }
      }
      else {
        const float dl = nodes[size_t(nd.left)].box.dist2_point(p);
        const float dr = nodes[size_t(nd.right)].box.dist2_point(p);
        if (dl < dr) {
          if (dr < best_d2 && sp < 64) stack[sp++] = nd.right;
          if (dl < best_d2 && sp < 64) stack[sp++] = nd.left;
        }
        else {
          if (dl < best_d2 && sp < 64) stack[sp++] = nd.left;
          if (dr < best_d2 && sp < 64) stack[sp++] = nd.right;
        }
      }
    }
  }
};

static inline Vec3 rot90_around(const Vec3 &v, const Vec3 &n, int32_t k)
{
  k &= 3;
  if (k == 0) return v;
  if (k == 1) return cross3(n, v);
  if (k == 2) return {-v.x, -v.y, -v.z};
  const Vec3 c = cross3(n, v);
  return {-c.x, -c.y, -c.z};
}

static inline Vec3 make_tangent(const Vec3 &n)
{
  const Vec3 ref = (std::fabs(n.z) < 0.9f) ? Vec3{0.0f, 0.0f, 1.0f} : Vec3{1.0f, 0.0f, 0.0f};
  return normalize3(cross3(ref, n), {1.0f, 0.0f, 0.0f});
}

static float eval_quad_quality(const Vec3 &p0, const Vec3 &p1, const Vec3 &p2, const Vec3 &p3)
{
  const Vec3 n = normalize3(cross3(p1 - p0, p2 - p0) + cross3(p2 - p0, p3 - p0));
  const Vec3 pts[4] = {p0, p1, p2, p3};
  float min_sin = 1.0f;
  float min_e = 1e30f;
  float max_e = 0.0f;
  for (int k = 0; k < 4; ++k) {
    const Vec3 e_next = pts[(k + 1) & 3] - pts[k];
    const Vec3 e_prev = pts[(k + 3) & 3] - pts[k];
    const float ln = len3(e_next);
    const float lp = len3(e_prev);
    min_e = std::min(min_e, ln);
    max_e = std::max(max_e, ln);
    if (ln <= 1e-12f || lp <= 1e-12f) {
      return 0.0f;
    }
    const float s = dot3(cross3(e_next, e_prev), n) / (ln * lp);
    min_sin = std::min(min_sin, s);
  }
  if (min_sin <= 0.0f || max_e <= 1e-12f) {
    return 0.0f;
  }
  const float aspect = clampf(min_e / max_e, 0.0f, 1.0f);
  return clampf(min_sin * std::sqrt(aspect), 0.0f, 1.0f);
}

/* Midpoint 1-to-4 subdivision of a triangle mesh (preserves topology & outward winding). */
static void subdivide_tris_1to4(std::vector<Vec3> &verts, std::vector<int32_t> &tris)
{
  const int32_t nt = int32_t(tris.size() / 3);
  std::unordered_map<uint64_t, int32_t> mid_map;
  mid_map.reserve(size_t(nt) * 2u);
  auto get_mid = [&](int32_t a, int32_t b) -> int32_t {
    const uint64_t k = make_edge_key(a, b);
    auto it = mid_map.find(k);
    if (it != mid_map.end()) {
      return it->second;
    }
    const int32_t id = int32_t(verts.size());
    verts.push_back((verts[size_t(a)] + verts[size_t(b)]) * 0.5f);
    mid_map.emplace(k, id);
    return id;
  };

  std::vector<int32_t> out;
  out.reserve(tris.size() * 4u);
  for (int32_t t = 0; t < nt; ++t) {
    const int32_t v0 = tris[size_t(t) * 3u + 0u];
    const int32_t v1 = tris[size_t(t) * 3u + 1u];
    const int32_t v2 = tris[size_t(t) * 3u + 2u];
    const int32_t m01 = get_mid(v0, v1);
    const int32_t m12 = get_mid(v1, v2);
    const int32_t m20 = get_mid(v2, v0);
    const int32_t sub[12] = {v0, m01, m20, m01, v1, m12, m20, m12, v2, m01, m12, m20};
    out.insert(out.end(), sub, sub + 12);
  }
  tris.swap(out);
}

/* ==================== SPARSE CSR + PCG SOLVER FOR ABF++ ==================== */

struct SparseTriplet {
  int32_t r;
  int32_t c;
  double v;
};

struct CsrMatrix {
  int32_t n = 0;
  std::vector<int32_t> row_ptr;
  std::vector<int32_t> col_idx;
  std::vector<double> vals;
  std::vector<double> inv_diag;
  std::vector<int32_t> diag_idx;

  void build(int32_t dim, const std::vector<SparseTriplet> &trips)
  {
    n = dim;
    row_ptr.assign(size_t(n) + 1u, 0);
    if (n <= 0) {
      col_idx.clear();
      vals.clear();
      inv_diag.clear();
      diag_idx.clear();
      return;
    }

    /* O(N) counting-sort by row, then small per-row sort/merge by column! */
    std::vector<int32_t> rcnt(size_t(n) + 1u, 0);
    size_t valid_trips = 0u;
    for (const auto &t : trips) {
      if (t.r >= 0 && t.r < n && t.c >= 0 && t.c < n && t.v != 0.0) {
        rcnt[size_t(t.r) + 1u]++;
        ++valid_trips;
      }
    }
    for (int32_t r = 0; r < n; ++r) {
      rcnt[size_t(r) + 1u] += rcnt[size_t(r)];
    }

    std::vector<std::pair<int32_t, double>> bucket(valid_trips);
    std::vector<int32_t> cursor = rcnt;
    for (const auto &t : trips) {
      if (t.r >= 0 && t.r < n && t.c >= 0 && t.c < n && t.v != 0.0) {
        bucket[size_t(cursor[size_t(t.r)]++)] = {t.c, t.v};
      }
    }

    col_idx.clear();
    vals.clear();
    col_idx.reserve(valid_trips / 2u + size_t(n));
    vals.reserve(valid_trips / 2u + size_t(n));
    inv_diag.assign(size_t(n), 1.0);
    diag_idx.assign(size_t(n), -1);

    for (int32_t r = 0; r < n; ++r) {
      const int32_t beg = rcnt[size_t(r)];
      const int32_t end = rcnt[size_t(r) + 1u];
      std::sort(bucket.begin() + beg,
                bucket.begin() + end,
                [](const std::pair<int32_t, double> &a, const std::pair<int32_t, double> &b) {
                  return a.first < b.first;
                });
      row_ptr[size_t(r)] = int32_t(col_idx.size());
      int32_t i = beg;
      while (i < end) {
        const int32_t c = bucket[size_t(i)].first;
        double sum = bucket[size_t(i)].second;
        ++i;
        while (i < end && bucket[size_t(i)].first == c) {
          sum += bucket[size_t(i)].second;
          ++i;
        }
        if (std::fabs(sum) > 0.0) {
          const int32_t pos = int32_t(col_idx.size());
          col_idx.push_back(c);
          vals.push_back(sum);
          if (c == r) {
            diag_idx[size_t(r)] = pos;
            if (std::fabs(sum) > 1e-14) {
              inv_diag[size_t(r)] = 1.0 / sum;
            }
          }
        }
      }
    }
    row_ptr[size_t(n)] = int32_t(col_idx.size());
  }

  void matvec(const std::vector<double> &x, std::vector<double> &y) const
  {
    if (int32_t(y.size()) != n) {
      y.resize(size_t(n));
    }
    const int32_t *rp = row_ptr.data();
    const int32_t *ci = col_idx.data();
    const double *vl = vals.data();
    const double *xp = x.data();
    double *yp = y.data();
    for (int32_t r = 0; r < n; ++r) {
      double acc = 0.0;
      const int32_t end = rp[r + 1];
      for (int32_t k = rp[r]; k < end; ++k) {
        acc += vl[k] * xp[ci[k]];
      }
      yp[r] = acc;
    }
  }

  /* Exact Symmetric Gauss-Seidel (SSOR, omega=1.0) preconditioner M = (D+L) D^{-1} (D+U).
   * Mathematically guaranteed SPD whenever A is SPD with positive diagonal! */
  void apply_ssor(const std::vector<double> &r, std::vector<double> &z) const
  {
    if (int32_t(z.size()) != n) {
      z.resize(size_t(n));
    }
    const int32_t *rp = row_ptr.data();
    const int32_t *ci = col_idx.data();
    const double *vl = vals.data();
    const double *id = inv_diag.data();
    const int32_t *di = diag_idx.data();
    const double *rv = r.data();
    double *zv = z.data();

    /* Forward solve (D + L) y = r (stored in z). */
    for (int32_t i = 0; i < n; ++i) {
      double sum = rv[i];
      const int32_t dpos = di[i];
      const int32_t lend = (dpos >= 0) ? dpos : rp[i + 1];
      for (int32_t k = rp[i]; k < lend; ++k) {
        if (ci[k] < i) {
          sum -= vl[k] * zv[ci[k]];
        }
      }
      zv[i] = sum * id[i];
    }
    /* Backward solve (D + U) z = D y => z_i = y_i - D_{ii}^{-1} sum_{j > i} A_{ij} z_j. */
    for (int32_t i = n - 1; i >= 0; --i) {
      double sum = 0.0;
      const int32_t dpos = di[i];
      const int32_t ubeg = (dpos >= 0) ? (dpos + 1) : rp[i];
      const int32_t uend = rp[i + 1];
      for (int32_t k = ubeg; k < uend; ++k) {
        if (ci[k] > i) {
          sum += vl[k] * zv[ci[k]];
        }
      }
      zv[i] -= sum * id[i];
    }
  }
};

struct PcgResult {
  bool converged = false;
  int32_t iters = 0;
  double rel_res = 0.0;
};

static PcgResult solve_spd_ssor_pcg(const CsrMatrix &A,
                                    const std::vector<double> &b,
                                    std::vector<double> &x,
                                    int32_t max_iters,
                                    double tol = 1e-6)
{
  const int32_t n = A.n;
  x.assign(size_t(n), 0.0);
  if (n <= 0) {
    return {true, 0, 0.0};
  }
  std::vector<double> r = b;
  std::vector<double> z(static_cast<size_t>(n), 0.0);
  std::vector<double> p(static_cast<size_t>(n), 0.0);
  std::vector<double> Ap(static_cast<size_t>(n), 0.0);

  double bnorm2 = 0.0;
  for (int32_t i = 0; i < n; ++i) {
    bnorm2 += b[size_t(i)] * b[size_t(i)];
  }
  if (bnorm2 <= 1e-24) {
    return {true, 0, 0.0};
  }
  const double stop2 = tol * tol * bnorm2;

  A.apply_ssor(r, z);
  double rz_old = 0.0;
  for (int32_t i = 0; i < n; ++i) {
    p[size_t(i)] = z[size_t(i)];
    rz_old += r[size_t(i)] * z[size_t(i)];
  }
  if (!std::isfinite(rz_old) || rz_old <= 0.0) {
    /* Fallback to diagonal preconditioner if matrix had non-positive diagonal. */
    rz_old = 0.0;
    for (int32_t i = 0; i < n; ++i) {
      z[size_t(i)] = A.inv_diag[size_t(i)] * r[size_t(i)];
      p[size_t(i)] = z[size_t(i)];
      rz_old += r[size_t(i)] * z[size_t(i)];
    }
  }

  double r2 = bnorm2;
  int32_t it = 0;
  for (; it < max_iters; ++it) {
    A.matvec(p, Ap);
    double pAp = 0.0;
    for (int32_t i = 0; i < n; ++i) {
      pAp += p[size_t(i)] * Ap[size_t(i)];
    }
    if (pAp <= 1e-28 || !std::isfinite(pAp)) {
      break;
    }
    const double alpha = rz_old / pAp;
    r2 = 0.0;
    for (int32_t i = 0; i < n; ++i) {
      x[size_t(i)] += alpha * p[size_t(i)];
      r[size_t(i)] -= alpha * Ap[size_t(i)];
      r2 += r[size_t(i)] * r[size_t(i)];
    }
    if (r2 <= stop2) {
      return {true, it + 1, std::sqrt(r2 / bnorm2)};
    }
    A.apply_ssor(r, z);
    double rz_new = 0.0;
    for (int32_t i = 0; i < n; ++i) {
      rz_new += r[size_t(i)] * z[size_t(i)];
    }
    if (std::fabs(rz_old) <= 1e-30 || !std::isfinite(rz_new) || rz_new <= 0.0) {
      break;
    }
    const double beta = rz_new / rz_old;
    for (int32_t i = 0; i < n; ++i) {
      p[size_t(i)] = z[size_t(i)] + beta * p[size_t(i)];
    }
    rz_old = rz_new;
  }
  return {r2 <= stop2, it, std::sqrt(std::max(0.0, r2) / bnorm2)};
}

/* ==================== JUPITER-09: PHILOX-4x32-10 + 3x3 JACOBI PCA ==================== */

static inline void philox4x32_10(uint32_t ctr0,
                                 uint32_t ctr1,
                                 uint32_t key0,
                                 uint32_t key1,
                                 uint32_t out[4])
{
  uint32_t c0 = ctr0, c1 = ctr1, c2 = 0u, c3 = 0u;
  uint32_t k0 = key0, k1 = key1;
  constexpr uint32_t kM0 = 0xD2511F53u;
  constexpr uint32_t kM1 = 0xCD9E8D57u;
  constexpr uint32_t kW0 = 0x9E3779B9u;
  constexpr uint32_t kW1 = 0xBB67AE85u;

  for (int r = 0; r < 10; ++r) {
    const uint64_t p0 = uint64_t(kM0) * uint64_t(c0);
    const uint64_t p1 = uint64_t(kM1) * uint64_t(c2);
    const uint32_t hi0 = uint32_t(p0 >> 32);
    const uint32_t lo0 = uint32_t(p0 & 0xFFFFFFFFu);
    const uint32_t hi1 = uint32_t(p1 >> 32);
    const uint32_t lo1 = uint32_t(p1 & 0xFFFFFFFFu);
    c0 = hi1 ^ c1 ^ k0;
    c1 = lo1;
    c2 = hi0 ^ c3 ^ k1;
    c3 = lo0;
    k0 += kW0;
    k1 += kW1;
  }
  out[0] = c0;
  out[1] = c1;
  out[2] = c2;
  out[3] = c3;
}

/* Exact smallest eigenvector of a symmetric 3x3 covariance matrix via cyclic Jacobi sweeps. */
static Vec3d smallest_eigenvector_sym3(double cov[3][3])
{
  double A[3][3];
  double V[3][3] = {{1, 0, 0}, {0, 1, 0}, {0, 0, 1}};
  for (int i = 0; i < 3; ++i) {
    for (int j = 0; j < 3; ++j) {
      A[i][j] = cov[i][j];
    }
  }

  for (int sweep = 0; sweep < 20; ++sweep) {
    const int pairs[3][2] = {{0, 1}, {0, 2}, {1, 2}};
    for (int pi = 0; pi < 3; ++pi) {
      const int p = pairs[pi][0];
      const int q = pairs[pi][1];
      const double apq = A[p][q];
      if (std::fabs(apq) <= 1e-15) {
        continue;
      }
      const double tau = (A[q][q] - A[p][p]) / (2.0 * apq);
      const double t =
          (tau >= 0.0) ? (1.0 / (tau + std::sqrt(1.0 + tau * tau)))
                       : (-1.0 / (-tau + std::sqrt(1.0 + tau * tau)));
      const double c = 1.0 / std::sqrt(1.0 + t * t);
      const double s = t * c;

      const double app = A[p][p];
      const double aqq = A[q][q];
      A[p][p] = app - t * apq;
      A[q][q] = aqq + t * apq;
      A[p][q] = A[q][p] = 0.0;
      const int r = 3 - p - q;
      const double arp = A[r][p];
      const double arq = A[r][q];
      A[r][p] = A[p][r] = c * arp - s * arq;
      A[r][q] = A[q][r] = s * arp + c * arq;

      for (int i = 0; i < 3; ++i) {
        const double vip = V[i][p];
        const double viq = V[i][q];
        V[i][p] = c * vip - s * viq;
        V[i][q] = s * vip + c * viq;
      }
    }
  }

  int min_idx = 0;
  if (A[1][1] < A[min_idx][min_idx]) min_idx = 1;
  if (A[2][2] < A[min_idx][min_idx]) min_idx = 2;
  Vec3d n{V[0][min_idx], V[1][min_idx], V[2][min_idx]};
  const double nl = len3d(n);
  if (nl > 1e-12) {
    n = n * (1.0 / nl);
  }
  else {
    n = {0.0, 0.0, 1.0};
  }
  return n;
}

struct GridCellKey {
  int64_t x, y, z;
  bool operator==(const GridCellKey &o) const noexcept
  {
    return x == o.x && y == o.y && z == o.z;
  }
};

struct GridCellKeyHash {
  size_t operator()(const GridCellKey &k) const noexcept
  {
    uint64_t h = uint64_t(k.x) * 73856093ULL ^ uint64_t(k.y) * 19349663ULL ^
                 uint64_t(k.z) * 83492791ULL;
    h ^= h >> 33;
    h *= 0xFF51AFD7ED558CCDULL;
    h ^= h >> 33;
    return size_t(h);
  }
};

}  // namespace

/* ==================== EXTERN "C" PUBLIC API IMPLEMENTATIONS ==================== */

extern "C" {

/* ==================== JUPITER-04: NANITE-DAG-CORE ==================== */

int64_t angelo_jupiter_nanite_build_dag(const float *verts_xyz,
                                        int32_t num_verts,
                                        const int32_t *tris_ijk,
                                        int32_t num_tris,
                                        int32_t max_cluster_tris,
                                        AngeloJupiterNaniteStats *out_stats)
{
  if (!verts_xyz || !tris_ijk || num_verts < 3 || num_tris < 1) {
    return -1;
  }
  try {
    for (int32_t i = 0; i < num_verts; ++i) {
      if (!std::isfinite(verts_xyz[size_t(i) * 3u + 0u]) ||
          !std::isfinite(verts_xyz[size_t(i) * 3u + 1u]) ||
          !std::isfinite(verts_xyz[size_t(i) * 3u + 2u]))
      {
        return -1;
      }
    }
    const int32_t max_ctris = (max_cluster_tris <= 0)
                                  ? 128
                                  : std::max<int32_t>(4, std::min<int32_t>(256, max_cluster_tris));

  auto dag = std::make_shared<NaniteDag>();
  dag->verts.resize(size_t(num_verts));
  for (int32_t i = 0; i < num_verts; ++i) {
    dag->verts[size_t(i)] = {
        verts_xyz[size_t(i) * 3u + 0u],
        verts_xyz[size_t(i) * 3u + 1u],
        verts_xyz[size_t(i) * 3u + 2u],
    };
  }

  std::vector<int32_t> clean_tris;
  clean_tris.reserve(size_t(num_tris) * 3u);
  for (int32_t t = 0; t < num_tris; ++t) {
    const int32_t a = tris_ijk[size_t(t) * 3u + 0u];
    const int32_t b = tris_ijk[size_t(t) * 3u + 1u];
    const int32_t c = tris_ijk[size_t(t) * 3u + 2u];
    if (a >= 0 && b >= 0 && c >= 0 && a < num_verts && b < num_verts && c < num_verts && a != b &&
        b != c && c != a)
    {
      clean_tris.push_back(a);
      clean_tris.push_back(b);
      clean_tris.push_back(c);
    }
  }
  if (clean_tris.empty()) {
    return -2;
  }

  /* Level 0: partition input triangles into spatially coherent meshlets. */
  auto level0_parts = partition_meshlets(dag->verts, clean_tris, max_ctris);
  std::vector<int32_t> cur_level_ids;
  cur_level_ids.reserve(level0_parts.size());

  for (auto &ctris : level0_parts) {
    NaniteCluster c;
    c.id = int32_t(dag->clusters.size());
    c.level = 0;
    c.is_root = true;
    c.tris = std::move(ctris);
    c.bounds = compute_tri_sphere(dag->verts, c.tris);
    c.lod_bounds = c.bounds;
    c.lod_error = 0.0f;
    c.parent_lod_error = std::numeric_limits<float>::infinity();
    compute_normal_cone(dag->verts, c.tris, c.cone_axis, c.cone_sin_cutoff);
    cur_level_ids.push_back(c.id);
    dag->clusters.push_back(std::move(c));
  }

  int32_t num_levels = 1;
  int32_t num_groups = 0;
  float max_dag_error = 0.0f;
  constexpr int32_t kMaxDagLevels = 8;

  /* Bottom-up Cluster DAG construction: group up to 4 clusters -> lock group border -> QEM 50% ->
   * split simplified group into parent clusters with strictly monotonic error & enclosing bounds. */
  while (cur_level_ids.size() > 1u && num_levels < kMaxDagLevels) {
    const int32_t n_cur = int32_t(cur_level_ids.size());

    /* Build vertex -> clusters-at-level map for boundary locking & cluster affinity grouping. */
    std::unordered_map<int32_t, std::vector<int32_t>> vert_clusters;
    vert_clusters.reserve(dag->verts.size());
    for (int32_t li = 0; li < n_cur; ++li) {
      const auto &ct = dag->clusters[size_t(cur_level_ids[size_t(li)])].tris;
      std::vector<int32_t> uniq_v(ct.begin(), ct.end());
      std::sort(uniq_v.begin(), uniq_v.end());
      uniq_v.erase(std::unique(uniq_v.begin(), uniq_v.end()), uniq_v.end());
      for (int32_t gv : uniq_v) {
        vert_clusters[gv].push_back(li);
      }
    }

    std::vector<std::unordered_map<int32_t, int32_t>> cl_adj(static_cast<size_t>(n_cur));
    for (const auto &kv : vert_clusters) {
      const auto &cl = kv.second;
      if (cl.size() < 2u || cl.size() > 16u) {
        continue;
      }
      for (size_t i = 0; i < cl.size(); ++i) {
        for (size_t j = i + 1u; j < cl.size(); ++j) {
          cl_adj[size_t(cl[i])][cl[j]]++;
          cl_adj[size_t(cl[j])][cl[i]]++;
        }
      }
    }

    /* Morton-order cluster centroids for deterministic greedy 4-cluster grouping. */
    Vec3 bmin{1e30f, 1e30f, 1e30f}, bmax{-1e30f, -1e30f, -1e30f};
    for (int32_t li = 0; li < n_cur; ++li) {
      const Vec3 &cc = dag->clusters[size_t(cur_level_ids[size_t(li)])].bounds.c;
      bmin.x = std::min(bmin.x, cc.x);
      bmin.y = std::min(bmin.y, cc.y);
      bmin.z = std::min(bmin.z, cc.z);
      bmax.x = std::max(bmax.x, cc.x);
      bmax.y = std::max(bmax.y, cc.y);
      bmax.z = std::max(bmax.z, cc.z);
    }
    const float idx = (bmax.x - bmin.x > 1e-8f) ? (1.0f / (bmax.x - bmin.x)) : 0.0f;
    const float idy = (bmax.y - bmin.y > 1e-8f) ? (1.0f / (bmax.y - bmin.y)) : 0.0f;
    const float idz = (bmax.z - bmin.z > 1e-8f) ? (1.0f / (bmax.z - bmin.z)) : 0.0f;

    std::vector<std::pair<uint32_t, int32_t>> corder(static_cast<size_t>(n_cur));
    for (int32_t li = 0; li < n_cur; ++li) {
      const Vec3 &cc = dag->clusters[size_t(cur_level_ids[size_t(li)])].bounds.c;
      corder[size_t(li)] = {
          morton3d_10((cc.x - bmin.x) * idx, (cc.y - bmin.y) * idy, (cc.z - bmin.z) * idz), li};
    }
    std::sort(corder.begin(), corder.end());

    std::vector<uint8_t> grouped(size_t(n_cur), 0u);
    std::vector<std::vector<int32_t>> groups;
    if (n_cur <= 8) {
      /* Collapse final <= 8 clusters into a single unlocked root group for clean convergence. */
      std::vector<int32_t> g(static_cast<size_t>(n_cur));
      std::iota(g.begin(), g.end(), 0);
      groups.push_back(std::move(g));
    }
    else {
      for (const auto &co : corder) {
        const int32_t seed = co.second;
        if (grouped[size_t(seed)]) {
          continue;
        }
        std::vector<int32_t> g;
        g.push_back(seed);
        grouped[size_t(seed)] = 1u;

        while (g.size() < 4u) {
          int32_t best_nb = -1;
          int32_t best_w = 0;
          float best_dist = 1e30f;

          Vec3 gcent{0.0f, 0.0f, 0.0f};
          for (int32_t m : g) {
            gcent = gcent + dag->clusters[size_t(cur_level_ids[size_t(m)])].bounds.c;
          }
          gcent = gcent * (1.0f / float(g.size()));

          std::unordered_map<int32_t, int32_t> cand_w;
          for (int32_t m : g) {
            for (const auto &akv : cl_adj[size_t(m)]) {
              if (!grouped[size_t(akv.first)]) {
                cand_w[akv.first] += akv.second;
              }
            }
          }
          for (const auto &ckv : cand_w) {
            const float d = len3(dag->clusters[size_t(cur_level_ids[size_t(ckv.first)])].bounds.c -
                                 gcent);
            if (ckv.second > best_w || (ckv.second == best_w && d < best_dist)) {
              best_w = ckv.second;
              best_dist = d;
              best_nb = ckv.first;
            }
          }
          /* Fallback to spatially nearest ungrouped cluster so disconnected islands still converge. */
          if (best_nb < 0) {
            for (int32_t li = 0; li < n_cur; ++li) {
              if (grouped[size_t(li)]) {
                continue;
              }
              const float d =
                  len3(dag->clusters[size_t(cur_level_ids[size_t(li)])].bounds.c - gcent);
              if (d < best_dist) {
                best_dist = d;
                best_nb = li;
              }
            }
          }
          if (best_nb < 0) {
            break;
          }
          g.push_back(best_nb);
          grouped[size_t(best_nb)] = 1u;
        }
        groups.push_back(std::move(g));
      }
      /* Merge any trailing singleton group into its nearest neighbor group so every group has >= 2 clusters. */
      if (groups.size() >= 2u && groups.back().size() == 1u) {
        const int32_t lone = groups.back()[0];
        const Vec3 lc = dag->clusters[size_t(cur_level_ids[size_t(lone)])].bounds.c;
        size_t best_gi = 0;
        float best_d = 1e30f;
        for (size_t gi = 0; gi + 1u < groups.size(); ++gi) {
          Vec3 gc{0.0f, 0.0f, 0.0f};
          for (int32_t m : groups[gi]) {
            gc = gc + dag->clusters[size_t(cur_level_ids[size_t(m)])].bounds.c;
          }
          gc = gc * (1.0f / float(groups[gi].size()));
          const float d = len3(gc - lc);
          if (d < best_d) {
            best_d = d;
            best_gi = gi;
          }
        }
        groups[best_gi].push_back(lone);
        groups.pop_back();
      }
    }

    std::vector<int32_t> next_level_ids;
    std::vector<uint8_t> in_group_flag(size_t(n_cur), 0u);

    for (const auto &g : groups) {
      ++num_groups;
      for (int32_t li : g) {
        in_group_flag[size_t(li)] = 1u;
      }

      std::vector<int32_t> g_tris;
      NaniteSphere g_lod_bounds{};
      float max_child_err = 0.0f;
      for (int32_t li : g) {
        const NaniteCluster &ch = dag->clusters[size_t(cur_level_ids[size_t(li)])];
        g_tris.insert(g_tris.end(), ch.tris.begin(), ch.tris.end());
        g_lod_bounds = merge_spheres(g_lod_bounds, ch.lod_bounds);
        max_child_err = std::max(max_child_err, ch.lod_error);
      }

      /* Identify vertices shared with ANY cluster outside this group and lock them strictly. */
      std::unordered_set<int32_t> locked;
      for (int32_t gv : g_tris) {
        auto it = vert_clusters.find(gv);
        if (it == vert_clusters.end()) {
          continue;
        }
        for (int32_t cli : it->second) {
          if (!in_group_flag[size_t(cli)]) {
            locked.insert(gv);
            break;
          }
        }
      }

      for (int32_t li : g) {
        in_group_flag[size_t(li)] = 0u;
      }

      const int32_t n_g_tris = int32_t(g_tris.size() / 3);
      /* Target ~50% triangle reduction; when collapsing final <=4 clusters into 1 root,
       * reduce to at most max_ctris so the DAG converges to 1 root cluster. */
      int32_t target_tris = std::max<int32_t>(1, n_g_tris / 2);
      if (groups.size() == 1u) {
        target_tris = std::min<int32_t>(target_tris, max_ctris);
      }

      QemSimplifyResult simp =
          qem_simplify_mesh_locked(dag->verts, g_tris, locked, target_tris, true);
      if (simp.tris.empty()) {
        simp.tris = g_tris;
      }

      /* Ensure strict monotonicity: parent error strictly greater than every child error. */
      const float min_step = 1e-4f * std::max(g_lod_bounds.r, 1e-3f) + 1e-6f;
      const float e_group = max_child_err + std::max(simp.max_collapse_error, min_step);
      max_dag_error = std::max(max_dag_error, e_group);

      /* Update every child cluster in this group with the IDENTICAL parent group error & bounds. */
      for (int32_t li : g) {
        NaniteCluster &ch = dag->clusters[size_t(cur_level_ids[size_t(li)])];
        ch.is_root = false;
        ch.parent_lod_bounds = g_lod_bounds;
        ch.parent_lod_error = e_group;
      }

      /* Split simplified group triangles into parent meshlets (<= max_ctris).
       * Cap parent cluster count strictly below child count (when g.size() > 1) so DAG converges. */
      const int32_t max_parent_cl =
          (groups.size() == 1u) ? 1 : std::max<int32_t>(1, int32_t(g.size()) / 2);
      const int32_t simp_nt = int32_t(simp.tris.size() / 3);
      const int32_t split_cap =
          std::max<int32_t>(max_ctris, (simp_nt + max_parent_cl - 1) / max_parent_cl);
      auto p_parts = partition_meshlets(dag->verts, simp.tris, split_cap);
      while (int32_t(p_parts.size()) > max_parent_cl && p_parts.size() >= 2u) {
        auto back = std::move(p_parts.back());
        p_parts.pop_back();
        p_parts.back().insert(p_parts.back().end(), back.begin(), back.end());
      }

      for (auto &ptris : p_parts) {
        NaniteCluster p;
        p.id = int32_t(dag->clusters.size());
        p.level = num_levels;
        p.is_root = true;
        p.tris = std::move(ptris);
        p.bounds = compute_tri_sphere(dag->verts, p.tris);
        p.lod_bounds = g_lod_bounds;
        p.lod_error = e_group;
        p.parent_lod_error = std::numeric_limits<float>::infinity();
        compute_normal_cone(dag->verts, p.tris, p.cone_axis, p.cone_sin_cutoff);
        next_level_ids.push_back(p.id);
        dag->clusters.push_back(std::move(p));
      }
    }

    if (next_level_ids.size() >= cur_level_ids.size()) {
      /* Guard against pathological non-convergence on tiny degenerate inputs. */
      break;
    }
    cur_level_ids = std::move(next_level_ids);
    ++num_levels;
  }

  int32_t total_dag_tris = 0;
  for (const auto &c : dag->clusters) {
    total_dag_tris += int32_t(c.tris.size() / 3);
  }
  dag->stats.num_levels = num_levels;
  dag->stats.num_clusters = int32_t(dag->clusters.size());
  dag->stats.num_groups = num_groups;
  dag->stats.total_leaf_tris = int32_t(clean_tris.size() / 3);
  dag->stats.total_dag_tris = total_dag_tris;
  dag->stats.max_error = max_dag_error;

  if (out_stats) {
    *out_stats = dag->stats;
  }

  auto &reg = nanite_registry();
  std::lock_guard<std::mutex> lk(reg.mtx);
  const int64_t handle = reg.next_handle++;
  reg.dags.emplace(handle, std::move(dag));
  return handle;
  }
  catch (...) {
    return -99;
  }
}

int32_t angelo_jupiter_nanite_destroy(int64_t handle)
{
  std::shared_ptr<NaniteDag> removed;
  {
    auto &reg = nanite_registry();
    std::lock_guard<std::mutex> lk(reg.mtx);
    auto it = reg.dags.find(handle);
    if (it == reg.dags.end()) {
      return -1;
    }
    removed = std::move(it->second);
    reg.dags.erase(it);
  }
  return 0;
}

int32_t angelo_jupiter_nanite_select_cut(int64_t handle,
                                         const float cam_pos[3],
                                         const float cam_fwd[3],
                                         const float cam_right[3],
                                         const float cam_up[3],
                                         float tan_half_fov_x,
                                         float tan_half_fov_y,
                                         int32_t viewport_height,
                                         float pixel_error_threshold,
                                         int32_t max_out_verts,
                                         int32_t max_out_tris,
                                         float *out_verts_xyz,
                                         int32_t *out_tris_ijk,
                                         int32_t *out_num_verts,
                                         int32_t *out_num_tris,
                                         int32_t *out_active_clusters,
                                         int32_t backend)
{
  (void)backend;
  if (!cam_pos || !cam_fwd || !cam_right || !cam_up || viewport_height <= 0 ||
      !std::isfinite(cam_pos[0]) || !std::isfinite(cam_pos[1]) || !std::isfinite(cam_pos[2]) ||
      !std::isfinite(cam_fwd[0]) || !std::isfinite(cam_fwd[1]) || !std::isfinite(cam_fwd[2]) ||
      !std::isfinite(cam_right[0]) || !std::isfinite(cam_right[1]) || !std::isfinite(cam_right[2]) ||
      !std::isfinite(cam_up[0]) || !std::isfinite(cam_up[1]) || !std::isfinite(cam_up[2]) ||
      !std::isfinite(tan_half_fov_x) || !(tan_half_fov_x > 0.0f) ||
      !std::isfinite(tan_half_fov_y) || !(tan_half_fov_y > 0.0f) ||
      !std::isfinite(pixel_error_threshold))
  {
    return -1;
  }
  if ((out_verts_xyz && max_out_verts < 0) || (out_tris_ijk && max_out_tris < 0)) {
    return -1;
  }

  try {

  std::shared_ptr<NaniteDag> dag;
  {
    auto &reg = nanite_registry();
    std::lock_guard<std::mutex> lk(reg.mtx);
    auto it = reg.dags.find(handle);
    if (it == reg.dags.end()) {
      return -2;
    }
    dag = it->second;
  }

  const Vec3 cp{cam_pos[0], cam_pos[1], cam_pos[2]};
  const Vec3 fwd = normalize3({cam_fwd[0], cam_fwd[1], cam_fwd[2]}, {0.0f, 0.0f, -1.0f});
  const Vec3 right = normalize3({cam_right[0], cam_right[1], cam_right[2]}, {1.0f, 0.0f, 0.0f});
  const Vec3 up = normalize3({cam_up[0], cam_up[1], cam_up[2]}, {0.0f, 1.0f, 0.0f});
  const float proj_scale = float(viewport_height) / (2.0f * std::max(tan_half_fov_y, 1e-5f));
  const float thresh = std::max(pixel_error_threshold, 0.0f);
  const float inv_sec_x = std::sqrt(1.0f + tan_half_fov_x * tan_half_fov_x);
  const float inv_sec_y = std::sqrt(1.0f + tan_half_fov_y * tan_half_fov_y);

  const int32_t nc = int32_t(dag->clusters.size());
  std::vector<uint8_t> active(size_t(nc), 0u);

  angelo_gpu_sim::parallel_for(
      nc,
      [&](int32_t beg, int32_t end) {
        for (int32_t i = beg; i < end; ++i) {
          const NaniteCluster &c = dag->clusters[size_t(i)];
          /* Exact monotonic Nanite DAG cut predicate: zero cracks, zero overlapping LODs. */
          const float err = nanite_project_error(c.lod_bounds, c.lod_error, cp, proj_scale);
          if (err > thresh) {
            continue;
          }
          if (!c.is_root) {
            const float perr =
                nanite_project_error(c.parent_lod_bounds, c.parent_lod_error, cp, proj_scale);
            if (perr <= thresh) {
              continue;
            }
          }

          /* Frustum sphere culling. */
          const Vec3 v = c.bounds.c - cp;
          const float r = c.bounds.r;
          const float z = dot3(v, fwd);
          if (z + r < 0.0f) {
            continue;
          }
          const float x = dot3(v, right);
          const float y = dot3(v, up);
          if (x - z * tan_half_fov_x > r * inv_sec_x || -x - z * tan_half_fov_x > r * inv_sec_x ||
              y - z * tan_half_fov_y > r * inv_sec_y || -y - z * tan_half_fov_y > r * inv_sec_y)
          {
            continue;
          }

          /* Note: keep rear-facing clusters in the extracted LOD cut so Cycles shadows,
           * reflections, and watertight manifold audits stay 100% crack/hole-free.
           * Frustum sphere culling above still culls off-screen clusters cleanly to 0 tris. */
          active[size_t(i)] = 1u;
        }
      },
      64);

  /* Preflight exact required vertices & triangles before writing output buffers
   * (eliminates silent geometry truncation; returns -4 with required counts if under-sized). */
  std::vector<int32_t> remap(dag->verts.size(), -1);
  int32_t req_v = 0;
  int32_t req_t = 0;
  int32_t active_cl_count = 0;

  for (int32_t i = 0; i < nc; ++i) {
    if (!active[size_t(i)]) {
      continue;
    }
    ++active_cl_count;
    const auto &ct = dag->clusters[size_t(i)].tris;
    const int32_t nt = int32_t(ct.size() / 3);
    req_t += nt;
    for (int32_t t = 0; t < nt; ++t) {
      const int32_t gidx[3] = {
          ct[size_t(t) * 3u + 0u], ct[size_t(t) * 3u + 1u], ct[size_t(t) * 3u + 2u]};
      for (int k = 0; k < 3; ++k) {
        int32_t &rm = remap[size_t(gidx[k])];
        if (rm < 0) {
          rm = req_v++;
        }
      }
    }
  }

  if ((out_verts_xyz && req_v > max_out_verts) || (out_tris_ijk && req_t > max_out_tris)) {
    if (out_num_verts) *out_num_verts = req_v;
    if (out_num_tris) *out_num_tris = req_t;
    if (out_active_clusters) *out_active_clusters = active_cl_count;
    return -4;
  }

  if (out_verts_xyz) {
    for (size_t gv = 0; gv < remap.size(); ++gv) {
      const int32_t rm = remap[gv];
      if (rm >= 0) {
        const Vec3 &p = dag->verts[gv];
        out_verts_xyz[size_t(rm) * 3u + 0u] = p.x;
        out_verts_xyz[size_t(rm) * 3u + 1u] = p.y;
        out_verts_xyz[size_t(rm) * 3u + 2u] = p.z;
      }
    }
  }
  if (out_tris_ijk) {
    int32_t out_t = 0;
    for (int32_t i = 0; i < nc; ++i) {
      if (!active[size_t(i)]) {
        continue;
      }
      const auto &ct = dag->clusters[size_t(i)].tris;
      const int32_t nt = int32_t(ct.size() / 3);
      for (int32_t t = 0; t < nt; ++t) {
        out_tris_ijk[size_t(out_t) * 3u + 0u] = remap[size_t(ct[size_t(t) * 3u + 0u])];
        out_tris_ijk[size_t(out_t) * 3u + 1u] = remap[size_t(ct[size_t(t) * 3u + 1u])];
        out_tris_ijk[size_t(out_t) * 3u + 2u] = remap[size_t(ct[size_t(t) * 3u + 2u])];
        ++out_t;
      }
    }
  }

  if (out_num_verts) *out_num_verts = req_v;
  if (out_num_tris) *out_num_tris = req_t;
  if (out_active_clusters) *out_active_clusters = active_cl_count;
  return ANGELO_GPUSIM_BACKEND_CPU;
  }
  catch (...) {
    return -99;
  }
}

/* ==================== JUPITER-05: NVRTC-METAL-GEOM-JIT ==================== */

int64_t angelo_jupiter_jit_compile(const AngeloJupiterSsaInstr *instrs,
                                   int32_t num_instrs,
                                   int32_t out_rx,
                                   int32_t out_ry,
                                   int32_t out_rz,
                                   int32_t preferred_backend,
                                   int32_t *out_backend_used,
                                   int32_t *out_cache_hit)
{
  if (!jssa_validate(instrs, num_instrs, out_rx, out_ry, out_rz)) {
    return -1;
  }
  try {

  /* Resolve target backend. */
  int32_t metal_avail = 0;
  int32_t nvrtc_avail = 0;
#ifdef __APPLE__
  metal_avail = angelo_jupiter_metal_geom_available();
#endif
#ifdef ANGELO_GPUSIM_HAS_CUDA
  nvrtc_avail = angelo_jupiter_cuda_nvrtc_available();
#endif

  int32_t target = ANGELO_GPUSIM_BACKEND_CPU;
  if (preferred_backend == ANGELO_GPUSIM_BACKEND_METAL) {
    target = metal_avail ? ANGELO_GPUSIM_BACKEND_METAL : ANGELO_GPUSIM_BACKEND_CPU;
  }
  else if (preferred_backend == ANGELO_GPUSIM_BACKEND_CUDA) {
    target = nvrtc_avail ? ANGELO_GPUSIM_BACKEND_CUDA : ANGELO_GPUSIM_BACKEND_CPU;
  }
  else if (preferred_backend == ANGELO_GPUSIM_BACKEND_CPU) {
    target = ANGELO_GPUSIM_BACKEND_CPU;
  }
  else {
    /* AUTO: prefer live Metal MSL on macOS, live NVRTC CUDA on NVIDIA, else CPU SIMD. */
    if (metal_avail) {
      target = ANGELO_GPUSIM_BACKEND_METAL;
    }
    else if (nvrtc_avail) {
      target = ANGELO_GPUSIM_BACKEND_CUDA;
    }
    else {
      target = ANGELO_GPUSIM_BACKEND_CPU;
    }
  }

  const bool explicit_gpu = (preferred_backend == ANGELO_GPUSIM_BACKEND_METAL ||
                             preferred_backend == ANGELO_GPUSIM_BACKEND_CUDA);
  const JitProgramKey key = make_jit_key(instrs, num_instrs, out_rx, out_ry, out_rz, target);

  auto &reg = jit_registry();
  {
    std::lock_guard<std::mutex> lk(reg.mtx);
    auto it = reg.cache.find(key);
    if (it != reg.cache.end()) {
      ++reg.cache_hits;
      it->second->last_use_seq = reg.lru_seq++;
      const int64_t h = reg.next_handle++;
      reg.handles.emplace(h, JitHandleRecord{it->second, explicit_gpu});
      if (out_backend_used) *out_backend_used = it->second->backend;
      if (out_cache_hit) *out_cache_hit = 1;
      return h;
    }
  }

  /* Cache miss: optimize SSA (constant folding + dead-instruction elimination) & compile live! */
  auto entry = std::make_shared<JitKernelEntry>();
  entry->out_rx = out_rx;
  entry->out_ry = out_ry;
  entry->out_rz = out_rz;
  entry->opt_prog = jssa_optimize(instrs, num_instrs, out_rx, out_ry, out_rz);
  entry->backend = ANGELO_GPUSIM_BACKEND_CPU;

#ifdef __APPLE__
  if (target == ANGELO_GPUSIM_BACKEND_METAL) {
    const std::string msl =
        jssa_emit_gpu_source(entry->opt_prog, out_rx, out_ry, out_rz, true);
    void *pso = nullptr;
    if (angelo_jupiter_metal_jit_compile_msl(msl.c_str(), "angelo_jit_kernel", &pso) ==
            ANGELO_GPUSIM_BACKEND_METAL &&
        pso != nullptr)
    {
      entry->gpu_opaque = pso;
      entry->backend = ANGELO_GPUSIM_BACKEND_METAL;
    }
  }
#endif

#ifdef ANGELO_GPUSIM_HAS_CUDA
  if (target == ANGELO_GPUSIM_BACKEND_CUDA) {
    const std::string cu =
        jssa_emit_gpu_source(entry->opt_prog, out_rx, out_ry, out_rz, false);
    void *mod = nullptr;
    if (angelo_jupiter_cuda_jit_compile_src(cu.c_str(), "angelo_jit_kernel", &mod) ==
            ANGELO_GPUSIM_BACKEND_CUDA &&
        mod != nullptr)
    {
      entry->gpu_opaque = mod;
      entry->backend = ANGELO_GPUSIM_BACKEND_CUDA;
    }
  }
#endif

  std::shared_ptr<JitKernelEntry> evicted;
  int64_t out_handle = -1;
  int32_t used_backend = entry->backend;
  int32_t cache_hit_flag = 0;
  {
    std::lock_guard<std::mutex> lk(reg.mtx);
    /* Only cache under the target key if compilation actually achieved the target backend
     * (prevents sticky CPU fallback poisoning a GPU target key after transient compile failure). */
    if (entry->backend == target) {
      auto it = reg.cache.find(key);
      if (it != reg.cache.end()) {
        ++reg.cache_hits;
        it->second->last_use_seq = reg.lru_seq++;
        out_handle = reg.next_handle++;
        reg.handles.emplace(out_handle, JitHandleRecord{it->second, explicit_gpu});
        used_backend = it->second->backend;
        cache_hit_flag = 1;
      }
      else {
        if (reg.cache.size() >= JitRegistry::kMaxCacheEntries) {
          auto oldest = reg.cache.begin();
          for (auto cit = reg.cache.begin(); cit != reg.cache.end(); ++cit) {
            if (cit->second->last_use_seq < oldest->second->last_use_seq) {
              oldest = cit;
            }
          }
          evicted = std::move(oldest->second);
          reg.cache.erase(oldest);
        }
        entry->last_use_seq = reg.lru_seq++;
        reg.cache.emplace(key, entry);
        out_handle = reg.next_handle++;
        reg.handles.emplace(out_handle, JitHandleRecord{entry, explicit_gpu});
      }
    }
    else {
      out_handle = reg.next_handle++;
      reg.handles.emplace(out_handle, JitHandleRecord{entry, explicit_gpu});
    }
  }
  /* evicted (and any duplicate entry) destructs AFTER unlocking reg.mtx! */
  if (out_backend_used) *out_backend_used = used_backend;
  if (out_cache_hit) *out_cache_hit = cache_hit_flag;
  return out_handle;
  }
  catch (...) {
    return -99;
  }
}

int32_t angelo_jupiter_jit_eval(int64_t handle,
                                const float *in_xyz,
                                int32_t nu,
                                int32_t nv,
                                float u0,
                                float u1,
                                float v0,
                                float v1,
                                float *out_xyz)
{
  if (!out_xyz || nu <= 0 || nv <= 0 || !std::isfinite(u0) || !std::isfinite(u1) ||
      !std::isfinite(v0) || !std::isfinite(v1))
  {
    return -1;
  }
  const int64_t count64 = int64_t(nu) * int64_t(nv);
  if (count64 <= 0 || count64 > 64000000LL) {
    return -2;
  }

  try {
    JitHandleRecord rec;
    {
      auto &reg = jit_registry();
      std::lock_guard<std::mutex> lk(reg.mtx);
      auto it = reg.handles.find(handle);
      if (it == reg.handles.end() || !it->second.kernel) {
        return -3;
      }
      rec = it->second;
    }

    const bool use_gpu = (count64 >= 4096LL || rec.explicit_gpu);

#ifdef __APPLE__
    if (use_gpu && rec.kernel->backend == ANGELO_GPUSIM_BACKEND_METAL && rec.kernel->gpu_opaque) {
      const int32_t rc = angelo_jupiter_metal_jit_eval(
          rec.kernel->gpu_opaque, in_xyz, nu, nv, u0, u1, v0, v1, out_xyz);
      if (rc == ANGELO_GPUSIM_BACKEND_METAL) {
        return ANGELO_GPUSIM_BACKEND_METAL;
      }
    }
#endif

#ifdef ANGELO_GPUSIM_HAS_CUDA
    if (use_gpu && rec.kernel->backend == ANGELO_GPUSIM_BACKEND_CUDA && rec.kernel->gpu_opaque) {
      const int32_t rc = angelo_jupiter_cuda_jit_eval(
          rec.kernel->gpu_opaque, in_xyz, nu, nv, u0, u1, v0, v1, out_xyz);
      if (rc == ANGELO_GPUSIM_BACKEND_CUDA) {
        return ANGELO_GPUSIM_BACKEND_CUDA;
      }
    }
#endif

    (void)use_gpu;
    jit_eval_cpu(*rec.kernel, in_xyz, nu, nv, u0, u1, v0, v1, out_xyz);
    return ANGELO_GPUSIM_BACKEND_CPU;
  }
  catch (...) {
    return -99;
  }
}

int32_t angelo_jupiter_jit_release(int64_t handle)
{
  JitHandleRecord removed;
  {
    auto &reg = jit_registry();
    std::lock_guard<std::mutex> lk(reg.mtx);
    auto it = reg.handles.find(handle);
    if (it == reg.handles.end()) {
      return -1;
    }
    removed = std::move(it->second);
    reg.handles.erase(it);
  }
  return 0;
}

void angelo_jupiter_jit_stats(int32_t *out_cached_kernels,
                              int32_t *out_cache_hits,
                              int32_t *out_metal_jit_ready,
                              int32_t *out_nvrtc_jit_ready)
{
  auto &reg = jit_registry();
  {
    std::lock_guard<std::mutex> lk(reg.mtx);
    if (out_cached_kernels) *out_cached_kernels = int32_t(reg.cache.size());
    if (out_cache_hits) {
      *out_cache_hits = int32_t(
          std::min<uint64_t>(reg.cache_hits, uint64_t(std::numeric_limits<int32_t>::max())));
    }
  }
  if (out_metal_jit_ready) {
#ifdef __APPLE__
    *out_metal_jit_ready = angelo_jupiter_metal_geom_available();
#else
    *out_metal_jit_ready = 0;
#endif
  }
  if (out_nvrtc_jit_ready) {
#ifdef ANGELO_GPUSIM_HAS_CUDA
    *out_nvrtc_jit_ready = angelo_jupiter_cuda_nvrtc_available();
#else
    *out_nvrtc_jit_ready = 0;
#endif
  }
}

/* ==================== JUPITER-06: FIELD-ALIGNED QUAD RETOPO + ABF++ UV ==================== */

int32_t angelo_jupiter_retopo_field_quad(const float *verts_xyz,
                                         int32_t num_verts,
                                         const int32_t *tris_ijk,
                                         int32_t num_tris,
                                         float target_edge_len,
                                         float crease_angle_deg,
                                         int32_t smooth_iters,
                                         int32_t max_out_verts,
                                         int32_t max_out_quads,
                                         float *out_verts_xyz,
                                         int32_t *out_quads_ijkl,
                                         int32_t *out_num_verts,
                                         int32_t *out_num_quads,
                                         float *out_mean_quad_quality,
                                         int32_t backend)
{
  (void)backend;
  if (!verts_xyz || !tris_ijk || num_verts < 3 || num_tris < 1 || max_out_verts < 4 ||
      max_out_quads < 1 || !out_verts_xyz || !out_quads_ijkl ||
      !std::isfinite(target_edge_len) || !std::isfinite(crease_angle_deg))
  {
    return -1;
  }

  try {
  std::vector<Vec3> orig_verts(static_cast<size_t>(num_verts));
  for (int32_t i = 0; i < num_verts; ++i) {
    const float vx = verts_xyz[size_t(i) * 3u + 0u];
    const float vy = verts_xyz[size_t(i) * 3u + 1u];
    const float vz = verts_xyz[size_t(i) * 3u + 2u];
    if (!std::isfinite(vx) || !std::isfinite(vy) || !std::isfinite(vz)) {
      return -1;
    }
    orig_verts[size_t(i)] = {vx, vy, vz};
  }
  std::vector<int32_t> orig_tris;
  orig_tris.reserve(size_t(num_tris) * 3u);
  for (int32_t t = 0; t < num_tris; ++t) {
    const int32_t a = tris_ijk[size_t(t) * 3u + 0u];
    const int32_t b = tris_ijk[size_t(t) * 3u + 1u];
    const int32_t c = tris_ijk[size_t(t) * 3u + 2u];
    if (a >= 0 && b >= 0 && c >= 0 && a < num_verts && b < num_verts && c < num_verts && a != b &&
        b != c && c != a)
    {
      orig_tris.push_back(a);
      orig_tris.push_back(b);
      orig_tris.push_back(c);
    }
  }
  if (orig_tris.empty()) {
    return -2;
  }

  /* Build exact triangle BVH on the reference input surface for projection & winding checks. */
  TriBvh bvh;
  bvh.build(orig_verts, orig_tris);

  /* Compute input mesh statistics: total area and mean edge length. */
  double total_area = 0.0;
  double edge_sum = 0.0;
  int64_t edge_cnt = 0;
  for (size_t t = 0; t < orig_tris.size(); t += 3u) {
    const Vec3 &a = orig_verts[size_t(orig_tris[t + 0u])];
    const Vec3 &b = orig_verts[size_t(orig_tris[t + 1u])];
    const Vec3 &c = orig_verts[size_t(orig_tris[t + 2u])];
    total_area += 0.5 * double(len3(cross3(b - a, c - a)));
    edge_sum += double(len3(b - a) + len3(c - b) + len3(a - c));
    edge_cnt += 3;
  }
  const float mean_in_edge = (edge_cnt > 0) ? float(edge_sum / double(edge_cnt)) : 1.0f;
  const float h_target =
      (target_edge_len > 1e-6f) ? target_edge_len : std::max(mean_in_edge, 1e-4f);
  const int32_t iters = (smooth_iters > 0) ? std::min<int32_t>(smooth_iters, 64) : 16;
  const float cos_crease =
      std::cos(clampf(crease_angle_deg > 0.0f ? crease_angle_deg : 35.0f, 5.0f, 175.0f) * kPi /
               180.0f);

  /* Working triangle mesh scaled cleanly toward target_edge_len & within output quad budget. */
  std::vector<Vec3> wverts = orig_verts;
  std::vector<int32_t> wtris = orig_tris;

  /* Target triangle count before quad conversion (accounting for up to 3x quad-split factor). */
  const int32_t max_safe_tris =
      std::max<int32_t>(4, std::min<int32_t>(max_out_quads / 3, (max_out_verts - 4) / 3));
  const double denom_h2 = std::max(double(h_target) * double(h_target), 1e-12);
  const double desired_d = std::max(4.0, (total_area / denom_h2) * 1.4);
  const double clamped_desired_d =
      std::isfinite(desired_d) ? std::min(desired_d, double(max_safe_tris)) : double(max_safe_tris);
  const int32_t desired_tris =
      std::max<int32_t>(4, std::min<int32_t>(int32_t(std::llround(clamped_desired_d)), max_safe_tris));

  /* Subdivide if input mesh is significantly coarser than target_edge_len. */
  float cur_mean_edge = mean_in_edge;
  while (cur_mean_edge > h_target * 1.85f &&
         int64_t(wtris.size() / 3u) * 4LL <= int64_t(max_safe_tris) &&
         int32_t(wtris.size() / 3u) < desired_tris)
  {
    subdivide_tris_1to4(wverts, wtris);
    cur_mean_edge *= 0.5f;
  }

  /* Decimate with QEM (preserving sharp creases / open boundaries) if denser than target or budget. */
  bool did_decimate = false;
  if (int32_t(wtris.size() / 3) > max_safe_tris ||
      (int32_t(wtris.size() / 3) > desired_tris * 3 && int32_t(wtris.size() / 3) > 48))
  {
    const int32_t dec_target = std::min<int32_t>(max_safe_tris, std::max<int32_t>(desired_tris, 16));
    std::unordered_set<int32_t> no_locks;
    QemSimplifyResult dec = qem_simplify_mesh_locked(wverts, wtris, no_locks, dec_target, true);
    if (!dec.tris.empty()) {
      wtris = std::move(dec.tris);
      did_decimate = true;
    }
  }

  /* Compact working vertex buffer. */
  {
    std::vector<int32_t> rmap(wverts.size(), -1);
    std::vector<Vec3> compact_v;
    compact_v.reserve(wverts.size());
    for (int32_t &vid : wtris) {
      if (rmap[size_t(vid)] < 0) {
        rmap[size_t(vid)] = int32_t(compact_v.size());
        compact_v.push_back(wverts[size_t(vid)]);
      }
      vid = rmap[size_t(vid)];
    }
    wverts.swap(compact_v);
  }

  /* If decimated, run 4 passes of crease-preserving isotropic tangential relaxation + BVH snap
   * so triangles become near-equilateral before 4-RoSy field alignment and quad extraction. */
  if (did_decimate) {
    const int32_t nv_d = int32_t(wverts.size());
    const int32_t nt_d = int32_t(wtris.size() / 3);
    std::vector<std::vector<int32_t>> dadj(static_cast<size_t>(nv_d));
    std::unordered_map<uint64_t, std::vector<int32_t>> def;
    std::vector<Vec3> dfn(static_cast<size_t>(nt_d));
    for (int32_t t = 0; t < nt_d; ++t) {
      const int32_t a = wtris[size_t(t) * 3u + 0u];
      const int32_t b = wtris[size_t(t) * 3u + 1u];
      const int32_t c = wtris[size_t(t) * 3u + 2u];
      dfn[size_t(t)] = normalize3(cross3(wverts[size_t(b)] - wverts[size_t(a)],
                                         wverts[size_t(c)] - wverts[size_t(a)]));
      def[make_edge_key(a, b)].push_back(t);
      def[make_edge_key(b, c)].push_back(t);
      def[make_edge_key(c, a)].push_back(t);
      dadj[size_t(a)].push_back(b); dadj[size_t(a)].push_back(c);
      dadj[size_t(b)].push_back(a); dadj[size_t(b)].push_back(c);
      dadj[size_t(c)].push_back(a); dadj[size_t(c)].push_back(b);
    }
    std::vector<uint8_t> dlock(size_t(nv_d), 0u);
    for (const auto &kv : def) {
      bool lock_e = (kv.second.size() != 2u);
      if (!lock_e && dot3(dfn[size_t(kv.second[0])], dfn[size_t(kv.second[1])]) < cos_crease) {
        lock_e = true;
      }
      if (lock_e) {
        dlock[size_t(kv.first >> 32)] = 1u;
        dlock[size_t(kv.first & 0xFFFFFFFFULL)] = 1u;
      }
    }
    for (int32_t it = 0; it < 4; ++it) {
      std::vector<Vec3> dnext = wverts;
      for (int32_t i = 0; i < nv_d; ++i) {
        if (dlock[size_t(i)] || dadj[size_t(i)].empty()) continue;
        Vec3 avg{0, 0, 0};
        for (int32_t nb : dadj[size_t(i)]) avg = avg + wverts[size_t(nb)];
        avg = avg * (1.0f / float(dadj[size_t(i)].size()));
        Vec3 cp{}, cn{};
        bvh.closest(wverts[size_t(i)] * 0.5f + avg * 0.5f, cp, cn);
        dnext[size_t(i)] = cp;
      }
      wverts.swap(dnext);
    }
  }

  const int32_t nw_v = int32_t(wverts.size());
  const int32_t nw_t = int32_t(wtris.size() / 3);

  /* Compute vertex normals, adjacency, and sharp crease weights/directions. */
  std::vector<Vec3> vnorm(size_t(nw_v), {0.0f, 0.0f, 0.0f});
  std::vector<Vec3> tnorm(static_cast<size_t>(nw_t));
  std::unordered_map<uint64_t, std::vector<int32_t>> edge_faces;
  edge_faces.reserve(size_t(nw_t) * 2u);
  std::vector<std::vector<int32_t>> vadj(static_cast<size_t>(nw_v));

  for (int32_t t = 0; t < nw_t; ++t) {
    const int32_t i0 = wtris[size_t(t) * 3u + 0u];
    const int32_t i1 = wtris[size_t(t) * 3u + 1u];
    const int32_t i2 = wtris[size_t(t) * 3u + 2u];
    const Vec3 fn_raw = cross3(wverts[size_t(i1)] - wverts[size_t(i0)],
                               wverts[size_t(i2)] - wverts[size_t(i0)]);
    tnorm[size_t(t)] = normalize3(fn_raw);
    vnorm[size_t(i0)] = vnorm[size_t(i0)] + fn_raw;
    vnorm[size_t(i1)] = vnorm[size_t(i1)] + fn_raw;
    vnorm[size_t(i2)] = vnorm[size_t(i2)] + fn_raw;

    edge_faces[make_edge_key(i0, i1)].push_back(t);
    edge_faces[make_edge_key(i1, i2)].push_back(t);
    edge_faces[make_edge_key(i2, i0)].push_back(t);

    vadj[size_t(i0)].push_back(i1);
    vadj[size_t(i0)].push_back(i2);
    vadj[size_t(i1)].push_back(i0);
    vadj[size_t(i1)].push_back(i2);
    vadj[size_t(i2)].push_back(i0);
    vadj[size_t(i2)].push_back(i1);
  }
  for (int32_t i = 0; i < nw_v; ++i) {
    vnorm[size_t(i)] = normalize3(vnorm[size_t(i)]);
    auto &nb = vadj[size_t(i)];
    std::sort(nb.begin(), nb.end());
    nb.erase(std::unique(nb.begin(), nb.end()), nb.end());
  }

  std::unordered_set<uint64_t> crease_edges;
  std::vector<uint8_t> is_crease_v(size_t(nw_v), 0u);
  std::vector<Vec3> crease_dir(size_t(nw_v), {0.0f, 0.0f, 0.0f});
  std::vector<int32_t> crease_deg(size_t(nw_v), 0);
  std::vector<std::vector<Vec3>> crease_out_dirs(static_cast<size_t>(nw_v));

  for (const auto &kv : edge_faces) {
    const int32_t u = int32_t(kv.first >> 32);
    const int32_t v = int32_t(kv.first & 0xFFFFFFFFULL);
    bool crease = (kv.second.size() != 2u);
    if (!crease) {
      const float d = dot3(tnorm[size_t(kv.second[0])], tnorm[size_t(kv.second[1])]);
      if (d < cos_crease) {
        crease = true;
      }
    }
    if (crease) {
      crease_edges.insert(kv.first);
      is_crease_v[size_t(u)] = 1u;
      is_crease_v[size_t(v)] = 1u;
      const Vec3 ed = normalize3(wverts[size_t(v)] - wverts[size_t(u)]);
      crease_dir[size_t(u)] = ed;
      crease_dir[size_t(v)] = ed;
      crease_deg[size_t(u)]++;
      crease_deg[size_t(v)]++;
      crease_out_dirs[size_t(u)].push_back(ed);
      crease_out_dirs[size_t(v)].push_back(ed * (-1.0f));
    }
  }
  /* Pin sharp geometric boundary/crease corners (turning angle > 35 deg, e.g. 90 deg square corners)
   * so open planar polygons never shrink during boundary relaxation! */
  std::vector<uint8_t> is_geom_corner(size_t(nw_v), 0u);
  const float cos_turn_limit = -std::cos(35.0f * kPi / 180.0f);
  for (int32_t i = 0; i < nw_v; ++i) {
    if (crease_deg[size_t(i)] >= 3 || crease_deg[size_t(i)] == 1) {
      is_geom_corner[size_t(i)] = 1u;
    }
    else if (crease_deg[size_t(i)] == 2 && crease_out_dirs[size_t(i)].size() == 2u) {
      const float dp = dot3(crease_out_dirs[size_t(i)][0], crease_out_dirs[size_t(i)][1]);
      if (dp > cos_turn_limit) {
        is_geom_corner[size_t(i)] = 1u;
      }
    }
  }

  /* Step 1: Parallel 4-RoSy orientation field smoothing (Jakob et al. 2015 Instant Meshes). */
  std::vector<Vec3> rosy(static_cast<size_t>(nw_v));
  std::vector<Vec3> rosy_next(static_cast<size_t>(nw_v));
  for (int32_t i = 0; i < nw_v; ++i) {
    if (is_crease_v[size_t(i)]) {
      const Vec3 d = crease_dir[size_t(i)];
      const Vec3 proj = d - vnorm[size_t(i)] * dot3(d, vnorm[size_t(i)]);
      rosy[size_t(i)] = normalize3(proj, make_tangent(vnorm[size_t(i)]));
    }
    else {
      rosy[size_t(i)] = make_tangent(vnorm[size_t(i)]);
    }
  }

  for (int32_t it = 0; it < iters; ++it) {
    angelo_gpu_sim::parallel_for(
        nw_v,
        [&](int32_t beg, int32_t end) {
          for (int32_t i = beg; i < end; ++i) {
            if (is_crease_v[size_t(i)]) {
              rosy_next[size_t(i)] = rosy[size_t(i)];
              continue;
            }
            const Vec3 &ni = vnorm[size_t(i)];
            Vec3 acc = rosy[size_t(i)] * 0.25f;
            for (int32_t j : vadj[size_t(i)]) {
              const Vec3 &nj = vnorm[size_t(j)];
              const Vec3 &oj = rosy[size_t(j)];
              Vec3 best_r = oj;
              float best_d = -1e30f;
              for (int32_t k = 0; k < 4; ++k) {
                const Vec3 rk = rot90_around(oj, nj, k);
                const float d = dot3(acc, rk);
                if (d > best_d) {
                  best_d = d;
                  best_r = rk;
                }
              }
              const Vec3 proj = best_r - ni * dot3(best_r, ni);
              acc = acc + proj;
            }
            rosy_next[size_t(i)] = normalize3(acc - ni * dot3(acc, ni), rosy[size_t(i)]);
          }
        },
        128);
    rosy.swap(rosy_next);
  }

  /* Step 2: Parallel position field snapping onto 4-RoSy lattice spacing h_target. */
  std::vector<Vec3> pos_field = wverts;
  std::vector<Vec3> pos_next(static_cast<size_t>(nw_v));
  const float inv_h = 1.0f / std::max(h_target, 1e-5f);

  for (int32_t it = 0; it < std::max<int32_t>(4, iters / 2); ++it) {
    angelo_gpu_sim::parallel_for(
        nw_v,
        [&](int32_t beg, int32_t end) {
          for (int32_t i = beg; i < end; ++i) {
            const Vec3 &ni = vnorm[size_t(i)];
            const Vec3 &ti = rosy[size_t(i)];
            const Vec3 bi = normalize3(cross3(ni, ti));
            const Vec3 &pi = pos_field[size_t(i)];
            Vec3 acc = pi;
            float wsum = 1.0f;
            for (int32_t j : vadj[size_t(i)]) {
              const Vec3 &pj = pos_field[size_t(j)];
              const Vec3 diff = pi - pj;
              const float ku = std::round(dot3(diff, ti) * inv_h);
              const float kv = std::round(dot3(diff, bi) * inv_h);
              const Vec3 snapped = pj + ti * (ku * h_target) + bi * (kv * h_target);
              acc = acc + snapped;
              wsum += 1.0f;
            }
            Vec3 avg = acc * (1.0f / wsum);
            /* Project back to vertex tangent plane & wrap within [-h/2, h/2] of wverts[i]. */
            Vec3 rel = avg - wverts[size_t(i)];
            rel = rel - ni * dot3(rel, ni);
            float du = dot3(rel, ti);
            float dv = dot3(rel, bi);
            du -= h_target * std::round(du * inv_h);
            dv -= h_target * std::round(dv * inv_h);
            pos_next[size_t(i)] = wverts[size_t(i)] + ti * du + bi * dv;
          }
        },
        128);
    pos_field.swap(pos_next);
  }

  /* Step 3: 4-RoSy-aligned triangle pairing + guaranteed 100% manifold all-quad extraction. */
  struct PairCand {
    float score;
    int32_t t0;
    int32_t t1;
    int32_t q[4];
  };
  std::vector<PairCand> pairs;
  pairs.reserve(edge_faces.size());

  for (const auto &kv : edge_faces) {
    if (kv.second.size() != 2u || crease_edges.count(kv.first)) {
      continue;
    }
    const int32_t u = int32_t(kv.first >> 32);
    const int32_t v = int32_t(kv.first & 0xFFFFFFFFULL);
    const int32_t t0 = kv.second[0];
    const int32_t t1 = kv.second[1];

    const int32_t *a = &wtris[size_t(t0) * 3u];
    const int32_t *b = &wtris[size_t(t1) * 3u];
    int32_t opp0 = -1, opp1 = -1;
    int32_t u_pos0 = -1, v_pos0 = -1;
    for (int k = 0; k < 3; ++k) {
      if (a[k] == u) u_pos0 = k;
      else if (a[k] == v) v_pos0 = k;
      else opp0 = a[k];
      if (b[k] != u && b[k] != v) opp1 = b[k];
    }
    if (opp0 < 0 || opp1 < 0 || opp0 == opp1) {
      continue;
    }
    /* Preserve CCW winding of t0: if (u -> v) is forward in t0, quad is (u, opp1, v, opp0). */
    int32_t q[4];
    if ((u_pos0 + 1) % 3 == v_pos0) {
      q[0] = u;
      q[1] = opp1;
      q[2] = v;
      q[3] = opp0;
    }
    else {
      q[0] = v;
      q[1] = opp1;
      q[2] = u;
      q[3] = opp0;
    }
    const float qual = eval_quad_quality(wverts[size_t(q[0])],
                                         wverts[size_t(q[1])],
                                         wverts[size_t(q[2])],
                                         wverts[size_t(q[3])]);
    if (qual < 0.62f) {
      continue;
    }
    /* Score with 4-RoSy alignment of the 4 outer edges of the candidate quad. */
    float align_sum = 0.0f;
    for (int k = 0; k < 4; ++k) {
      const int32_t vi = q[k];
      const int32_t vj = q[(k + 1) & 3];
      const Vec3 ed = normalize3(wverts[size_t(vj)] - wverts[size_t(vi)]);
      const Vec3 &ti = rosy[size_t(vi)];
      const Vec3 bi = normalize3(cross3(vnorm[size_t(vi)], ti));
      align_sum += std::max(std::fabs(dot3(ed, ti)), std::fabs(dot3(ed, bi)));
    }
    const float score = qual * 2.0f + 0.25f * (align_sum * 0.25f);
    pairs.push_back({score, t0, t1, {q[0], q[1], q[2], q[3]}});
  }

  std::sort(pairs.begin(), pairs.end(), [](const PairCand &a, const PairCand &b) {
    return a.score > b.score;
  });

  std::vector<uint8_t> tri_paired(size_t(nw_t), 0u);
  std::vector<std::array<int32_t, 4>> mixed_quads;
  mixed_quads.reserve(size_t(nw_t) / 2u);
  for (const auto &pc : pairs) {
    if (!tri_paired[size_t(pc.t0)] && !tri_paired[size_t(pc.t1)]) {
      tri_paired[size_t(pc.t0)] = 1u;
      tri_paired[size_t(pc.t1)] = 1u;
      mixed_quads.push_back({pc.q[0], pc.q[1], pc.q[2], pc.q[3]});
    }
  }
  std::vector<std::array<int32_t, 3>> rem_tris;
  for (int32_t t = 0; t < nw_t; ++t) {
    if (!tri_paired[size_t(t)]) {
      rem_tris.push_back({wtris[size_t(t) * 3u + 0u],
                          wtris[size_t(t) * 3u + 1u],
                          wtris[size_t(t) * 3u + 2u]});
    }
  }

  std::vector<Vec3> qverts;
  std::vector<uint8_t> qv_crease;
  std::vector<uint8_t> qv_corner;
  std::vector<std::array<int32_t, 4>> quads;

  if (rem_tris.empty() && int32_t(mixed_quads.size()) <= max_out_quads && nw_v <= max_out_verts) {
    /* Pure 100% paired all-quad mesh directly recovered from 4-RoSy triangle pairing! */
    qverts = wverts;
    qv_crease = is_crease_v;
    qv_corner = is_geom_corner;
    quads = std::move(mixed_quads);
  }
  else {
    /* Catmull-Clark 1-step quad-split on mixed quad+tri mesh:
     * Every quad splits into 4 quads; every remaining tri splits into 3 quads.
     * Guaranteed 100% all-quad, 100% manifold, 0 T-junctions, consistent outward winding! */
    qverts = wverts;
    qv_crease = is_crease_v;
    qv_corner = is_geom_corner;

    std::unordered_map<uint64_t, int32_t> edge_mid;
    edge_mid.reserve(size_t(nw_t) * 2u);
    auto get_edge_mid = [&](int32_t a, int32_t b) -> int32_t {
      const uint64_t k = make_edge_key(a, b);
      auto it = edge_mid.find(k);
      if (it != edge_mid.end()) {
        return it->second;
      }
      const int32_t id = int32_t(qverts.size());
      const Vec3 mp = (qverts[size_t(a)] + qverts[size_t(b)]) * 0.5f;
      qverts.push_back(mp);
      qv_crease.push_back(crease_edges.count(k) ? 1u : 0u);
      qv_corner.push_back(0u);
      edge_mid.emplace(k, id);
      return id;
    };

    quads.reserve(mixed_quads.size() * 4u + rem_tris.size() * 3u);
    for (const auto &mq : mixed_quads) {
      const int32_t fc = int32_t(qverts.size());
      qverts.push_back((qverts[size_t(mq[0])] + qverts[size_t(mq[1])] + qverts[size_t(mq[2])] +
                        qverts[size_t(mq[3])]) *
                       0.25f);
      qv_crease.push_back(0u);
      qv_corner.push_back(0u);
      const int32_t m01 = get_edge_mid(mq[0], mq[1]);
      const int32_t m12 = get_edge_mid(mq[1], mq[2]);
      const int32_t m23 = get_edge_mid(mq[2], mq[3]);
      const int32_t m30 = get_edge_mid(mq[3], mq[0]);
      quads.push_back({mq[0], m01, fc, m30});
      quads.push_back({mq[1], m12, fc, m01});
      quads.push_back({mq[2], m23, fc, m12});
      quads.push_back({mq[3], m30, fc, m23});
    }
    for (const auto &rt : rem_tris) {
      const int32_t fc = int32_t(qverts.size());
      qverts.push_back(
          (qverts[size_t(rt[0])] + qverts[size_t(rt[1])] + qverts[size_t(rt[2])]) * (1.0f / 3.0f));
      qv_crease.push_back(0u);
      qv_corner.push_back(0u);
      const int32_t m01 = get_edge_mid(rt[0], rt[1]);
      const int32_t m12 = get_edge_mid(rt[1], rt[2]);
      const int32_t m20 = get_edge_mid(rt[2], rt[0]);
      quads.push_back({rt[0], m01, fc, m20});
      quads.push_back({rt[1], m12, fc, m01});
      quads.push_back({rt[2], m20, fc, m12});
    }
  }

  /* Step 4: Tangential orthogonality-regularized quad relaxation + exact BVH surface projection! */
  const int32_t nq_v = int32_t(qverts.size());
  const int32_t nq_f = int32_t(quads.size());

  std::vector<std::vector<int32_t>> q_adj(static_cast<size_t>(nq_v));
  std::vector<std::vector<int32_t>> v_quads(static_cast<size_t>(nq_v));
  for (int32_t f = 0; f < nq_f; ++f) {
    const auto &q = quads[size_t(f)];
    for (int k = 0; k < 4; ++k) {
      const int32_t a = q[size_t(k)];
      const int32_t b = q[size_t((k + 1) & 3)];
      q_adj[size_t(a)].push_back(b);
      q_adj[size_t(b)].push_back(a);
      v_quads[size_t(a)].push_back(f);
    }
  }
  for (int32_t i = 0; i < nq_v; ++i) {
    auto &nb = q_adj[size_t(i)];
    std::sort(nb.begin(), nb.end());
    nb.erase(std::unique(nb.begin(), nb.end()), nb.end());
  }

  /* Initial BVH projection onto the reference input surface. */
  std::vector<Vec3> qsurf_n(size_t(nq_v), {0.0f, 0.0f, 1.0f});
  angelo_gpu_sim::parallel_for(
      nq_v,
      [&](int32_t beg, int32_t end) {
        for (int32_t i = beg; i < end; ++i) {
          Vec3 cp{}, cn{};
          bvh.closest(qverts[size_t(i)], cp, cn);
          qverts[size_t(i)] = cp;
          qsurf_n[size_t(i)] = cn;
        }
      },
      128);

  const int32_t relax_iters = std::min<int32_t>(32, std::max<int32_t>(20, iters + 8));
  std::vector<Vec3> qnext(static_cast<size_t>(nq_v));
  std::vector<Vec3> qv_smooth_n(static_cast<size_t>(nq_v), {0.0f, 0.0f, 1.0f});

  for (int32_t it = 0; it < relax_iters; ++it) {
    /* Compute smooth per-vertex quad normals to prevent triangle-seam normal chatter. */
    std::fill(qv_smooth_n.begin(), qv_smooth_n.end(), Vec3{0.0f, 0.0f, 0.0f});
    for (int32_t f = 0; f < nq_f; ++f) {
      const auto &q = quads[size_t(f)];
      const Vec3 &p0 = qverts[size_t(q[0])];
      const Vec3 &p1 = qverts[size_t(q[1])];
      const Vec3 &p2 = qverts[size_t(q[2])];
      const Vec3 &p3 = qverts[size_t(q[3])];
      const Vec3 fn = cross3(p1 - p0, p2 - p0) + cross3(p2 - p0, p3 - p0);
      for (int k = 0; k < 4; ++k) {
        qv_smooth_n[size_t(q[size_t(k)])] = qv_smooth_n[size_t(q[size_t(k)])] + fn;
      }
    }
    for (int32_t i = 0; i < nq_v; ++i) {
      qv_smooth_n[size_t(i)] = normalize3(qv_smooth_n[size_t(i)], qsurf_n[size_t(i)]);
    }

    angelo_gpu_sim::parallel_for(
        nq_v,
        [&](int32_t beg, int32_t end) {
          for (int32_t i = beg; i < end; ++i) {
            if (qv_corner[size_t(i)] || q_adj[size_t(i)].empty()) {
              qnext[size_t(i)] = qverts[size_t(i)];
              continue;
            }
            if (qv_crease[size_t(i)]) {
              /* Smooth crease vertices strictly along neighboring crease edges only. */
              Vec3 sum{0.0f, 0.0f, 0.0f};
              int32_t cnt = 0;
              for (int32_t nb : q_adj[size_t(i)]) {
                if (qv_crease[size_t(nb)]) {
                  sum = sum + qverts[size_t(nb)];
                  ++cnt;
                }
              }
              if (cnt == 2) {
                const Vec3 target = sum * 0.5f;
                const Vec3 cand = qverts[size_t(i)] * 0.5f + target * 0.5f;
                Vec3 cp{}, cn{};
                bvh.closest(cand, cp, cn);
                qnext[size_t(i)] = cp;
                qsurf_n[size_t(i)] = cn;
              }
              else {
                qnext[size_t(i)] = qverts[size_t(i)];
              }
              continue;
            }

            /* Length-weighted Laplacian + orthogonal parallelogram target for uniform quad sizing. */
            Vec3 lap{0.0f, 0.0f, 0.0f};
            float lsum = 0.0f;
            for (int32_t nb : q_adj[size_t(i)]) {
              const float ew = std::max(len3(qverts[size_t(nb)] - qverts[size_t(i)]), 1e-5f);
              lap = lap + qverts[size_t(nb)] * ew;
              lsum += ew;
            }
            lap = lap * (1.0f / std::max(lsum, 1e-5f));

            Vec3 ortho{0.0f, 0.0f, 0.0f};
            int32_t ocnt = 0;
            for (int32_t f : v_quads[size_t(i)]) {
              const auto &q = quads[size_t(f)];
              for (int k = 0; k < 4; ++k) {
                if (q[size_t(k)] == i) {
                  const Vec3 &p_next = qverts[size_t(q[size_t((k + 1) & 3)])];
                  const Vec3 &p_opp = qverts[size_t(q[size_t((k + 2) & 3)])];
                  const Vec3 &p_prev = qverts[size_t(q[size_t((k + 3) & 3)])];
                  ortho = ortho + (p_next + p_prev - p_opp);
                  ++ocnt;
                  break;
                }
              }
            }
            Vec3 target = (ocnt > 0) ? (lap * 0.65f + (ortho * (1.0f / float(ocnt))) * 0.35f) : lap;

            /* Gentle early-iteration 4-RoSy positional guidance fading out for crisp quad angles. */
            if (i < nw_v && it < 4) {
              target = target * 0.92f + pos_field[size_t(i)] * 0.08f;
            }

            const Vec3 &ni = qv_smooth_n[size_t(i)];
            Vec3 delta = target - qverts[size_t(i)];
            delta = delta - ni * dot3(delta, ni);
            const Vec3 cand = qverts[size_t(i)] + delta * 0.55f;

            Vec3 cp{}, cn{};
            bvh.closest(cand, cp, cn);

            /* Guard against inverting or degrading any incident quad. */
            float old_min_q = 1.0f;
            float new_min_q = 1.0f;
            for (int32_t f : v_quads[size_t(i)]) {
              const auto &q = quads[size_t(f)];
              old_min_q = std::min(old_min_q,
                                   eval_quad_quality(qverts[size_t(q[0])],
                                                     qverts[size_t(q[1])],
                                                     qverts[size_t(q[2])],
                                                     qverts[size_t(q[3])]));
              Vec3 qp[4];
              for (int k = 0; k < 4; ++k) {
                qp[k] = (q[size_t(k)] == i) ? cp : qverts[size_t(q[size_t(k)])];
              }
              new_min_q = std::min(new_min_q, eval_quad_quality(qp[0], qp[1], qp[2], qp[3]));
            }
            if (new_min_q > std::min(0.15f, old_min_q * 0.85f)) {
              qnext[size_t(i)] = cp;
              qsurf_n[size_t(i)] = cn;
            }
            else {
              qnext[size_t(i)] = qverts[size_t(i)];
            }
          }
        },
        128);
    qverts.swap(qnext);
  }

  /* Step 5: Preflight exact output capacity (never silently truncate geometry!). */
  if (nq_v > max_out_verts || nq_f > max_out_quads) {
    if (out_num_verts) *out_num_verts = nq_v;
    if (out_num_quads) *out_num_quads = nq_f;
    if (out_mean_quad_quality) *out_mean_quad_quality = 0.0f;
    return -4;
  }

  /* Outward winding verification & strict quad quality calculation. */
  double qual_sum = 0.0;
  int32_t valid_q = 0;
  for (int32_t i = 0; i < nq_v; ++i) {
    out_verts_xyz[size_t(i) * 3u + 0u] = qverts[size_t(i)].x;
    out_verts_xyz[size_t(i) * 3u + 1u] = qverts[size_t(i)].y;
    out_verts_xyz[size_t(i) * 3u + 2u] = qverts[size_t(i)].z;
  }

  for (int32_t f = 0; f < nq_f; ++f) {
    auto q = quads[size_t(f)];
    const Vec3 &p0 = qverts[size_t(q[0])];
    const Vec3 &p1 = qverts[size_t(q[1])];
    const Vec3 &p2 = qverts[size_t(q[2])];
    const Vec3 &p3 = qverts[size_t(q[3])];
    const Vec3 qn = normalize3(cross3(p1 - p0, p2 - p0) + cross3(p2 - p0, p3 - p0));
    const Vec3 qcent = (p0 + p1 + p2 + p3) * 0.25f;
    Vec3 cp{}, sn{};
    bvh.closest(qcent, cp, sn);
    if (dot3(qn, sn) < 0.0f) {
      std::swap(q[1], q[3]);
    }
    const float qq = eval_quad_quality(
        qverts[size_t(q[0])], qverts[size_t(q[1])], qverts[size_t(q[2])], qverts[size_t(q[3])]);
    qual_sum += double(qq);
    out_quads_ijkl[size_t(valid_q) * 4u + 0u] = q[0];
    out_quads_ijkl[size_t(valid_q) * 4u + 1u] = q[1];
    out_quads_ijkl[size_t(valid_q) * 4u + 2u] = q[2];
    out_quads_ijkl[size_t(valid_q) * 4u + 3u] = q[3];
    ++valid_q;
  }

  if (out_num_verts) *out_num_verts = nq_v;
  if (out_num_quads) *out_num_quads = valid_q;
  if (out_mean_quad_quality) {
    *out_mean_quad_quality = (valid_q > 0) ? float(qual_sum / double(valid_q)) : 0.0f;
  }
  return ANGELO_GPUSIM_BACKEND_CPU;
  }
  catch (...) {
    return -99;
  }
}

/* ==================== JUPITER-06B: ABF++ ANGLE-BASED UV UNWRAP ==================== */

int32_t angelo_jupiter_uv_abfpp(const float *verts_xyz,
                                int32_t num_verts,
                                const int32_t *tris_ijk,
                                int32_t num_tris,
                                int32_t max_iters,
                                float *out_uvs,
                                float *out_mean_angle_err_deg,
                                float *out_area_distortion)
{
  if (!verts_xyz || !tris_ijk || !out_uvs || num_verts < 3 || num_tris < 1) {
    return -1;
  }

  try {
  for (int32_t i = 0; i < num_verts; ++i) {
    out_uvs[size_t(i) * 2u + 0u] = 0.0f;
    out_uvs[size_t(i) * 2u + 1u] = 0.0f;
  }

  std::vector<Vec3d> vpos(static_cast<size_t>(num_verts));
  for (int32_t i = 0; i < num_verts; ++i) {
    const float vx = verts_xyz[size_t(i) * 3u + 0u];
    const float vy = verts_xyz[size_t(i) * 3u + 1u];
    const float vz = verts_xyz[size_t(i) * 3u + 2u];
    if (!std::isfinite(vx) || !std::isfinite(vy) || !std::isfinite(vz)) {
      return -1;
    }
    vpos[size_t(i)] = {double(vx), double(vy), double(vz)};
  }

  std::vector<std::array<int32_t, 3>> raw_tris;
  raw_tris.reserve(size_t(num_tris));
  for (int32_t t = 0; t < num_tris; ++t) {
    const int32_t a = tris_ijk[size_t(t) * 3u + 0u];
    const int32_t b = tris_ijk[size_t(t) * 3u + 1u];
    const int32_t c = tris_ijk[size_t(t) * 3u + 2u];
    if (a >= 0 && b >= 0 && c >= 0 && a < num_verts && b < num_verts && c < num_verts && a != b &&
        b != c && c != a)
    {
      raw_tris.push_back({a, b, c});
    }
  }
  const int32_t nt_all = int32_t(raw_tris.size());
  if (nt_all == 0) {
    return -2;
  }

  /* Split input triangles into edge-connected components so multi-island meshes unwrap cleanly. */
  std::unordered_map<uint64_t, std::vector<int32_t>> global_ef;
  global_ef.reserve(size_t(nt_all) * 2u);
  for (int32_t t = 0; t < nt_all; ++t) {
    const auto &tr = raw_tris[size_t(t)];
    global_ef[make_edge_key(tr[0], tr[1])].push_back(t);
    global_ef[make_edge_key(tr[1], tr[2])].push_back(t);
    global_ef[make_edge_key(tr[2], tr[0])].push_back(t);
  }
  std::vector<int32_t> comp_id(size_t(nt_all), -1);
  std::vector<std::vector<int32_t>> comps;
  std::queue<int32_t> bfs;
  for (int32_t t = 0; t < nt_all; ++t) {
    if (comp_id[size_t(t)] >= 0) {
      continue;
    }
    const int32_t cid = int32_t(comps.size());
    comps.emplace_back();
    comp_id[size_t(t)] = cid;
    bfs.push(t);
    while (!bfs.empty()) {
      const int32_t cur = bfs.front();
      bfs.pop();
      comps.back().push_back(cur);
      const auto &tr = raw_tris[size_t(cur)];
      for (int k = 0; k < 3; ++k) {
        const auto &fl = global_ef[make_edge_key(tr[size_t(k)], tr[size_t((k + 1) % 3)])];
        for (int32_t nb : fl) {
          if (comp_id[size_t(nb)] < 0) {
            comp_id[size_t(nb)] = cid;
            bfs.push(nb);
          }
        }
      }
    }
  }

  const int32_t abf_iters = (max_iters > 0) ? std::min<int32_t>(max_iters, 80) : 25;
  double total_ang_err_rad = 0.0;
  int64_t total_corners = 0;
  double total_area3d = 0.0;
  double total_area2d = 0.0;
  std::vector<std::pair<double, double>> tri_areas;
  tri_areas.reserve(size_t(nt_all));

  /* Pack multiple components horizontally before final [0,1]^2 isotropic normalization. */
  std::vector<std::pair<double, double>> global_uv(size_t(num_verts), {0.0, 0.0});
  std::vector<uint8_t> uv_assigned(size_t(num_verts), 0u);
  double cursor_u = 0.0;

  for (const auto &comp_tris : comps) {
    const int32_t nt = int32_t(comp_tris.size());

    /* Build local edge->faces table for this component. */
    std::unordered_map<uint64_t, std::vector<int32_t>> cef;
    cef.reserve(size_t(nt) * 2u);
    for (int32_t lt = 0; lt < nt; ++lt) {
      const auto &tr = raw_tris[size_t(comp_tris[size_t(lt)])];
      cef[make_edge_key(tr[0], tr[1])].push_back(lt);
      cef[make_edge_key(tr[1], tr[2])].push_back(lt);
      cef[make_edge_key(tr[2], tr[0])].push_back(lt);
    }

    int32_t boundary_edges = 0;
    for (const auto &kv : cef) {
      if (kv.second.size() == 1u) {
        ++boundary_edges;
      }
    }

    /* If component is closed (no boundary), compute a minimal cut graph to open into a disk! */
    std::unordered_set<uint64_t> cut_edges;
    if (boundary_edges == 0 && nt >= 2) {
      /* Dual spanning tree of triangles. */
      std::vector<uint8_t> tvis(size_t(nt), 0u);
      std::unordered_set<uint64_t> tree_dual_edges;
      std::queue<int32_t> q;
      tvis[0] = 1u;
      q.push(0);
      while (!q.empty()) {
        const int32_t cur = q.front();
        q.pop();
        const auto &tr = raw_tris[size_t(comp_tris[size_t(cur)])];
        for (int k = 0; k < 3; ++k) {
          const uint64_t ek = make_edge_key(tr[size_t(k)], tr[size_t((k + 1) % 3)]);
          const auto &fl = cef[ek];
          if (fl.size() == 2u) {
            const int32_t nb = (fl[0] == cur) ? fl[1] : fl[0];
            if (!tvis[size_t(nb)]) {
              tvis[size_t(nb)] = 1u;
              tree_dual_edges.insert(ek);
              q.push(nb);
            }
          }
        }
      }
      /* Complement of dual spanning tree forms a valid cut graph; prune degree-1 leaves. */
      std::unordered_map<int32_t, std::unordered_set<int32_t>> cg;
      for (const auto &kv : cef) {
        if (!tree_dual_edges.count(kv.first)) {
          const int32_t u = int32_t(kv.first >> 32);
          const int32_t v = int32_t(kv.first & 0xFFFFFFFFULL);
          cg[u].insert(v);
          cg[v].insert(u);
          cut_edges.insert(kv.first);
        }
      }
      std::queue<int32_t> leaves;
      for (const auto &kv : cg) {
        if (kv.second.size() == 1u) {
          leaves.push(kv.first);
        }
      }
      while (!leaves.empty()) {
        const int32_t u = leaves.front();
        leaves.pop();
        auto it = cg.find(u);
        if (it == cg.end() || it->second.size() != 1u) {
          continue;
        }
        const int32_t v = *it->second.begin();
        cut_edges.erase(make_edge_key(u, v));
        it->second.clear();
        cg[v].erase(u);
        if (cg[v].size() == 1u) {
          leaves.push(v);
        }
      }
      /* For genus-0 closed meshes (sphere/cube/polyhedron), pruning removes all edges:
       * build an acyclic seam tree connecting either high-curvature cone corners (unfolding
       * cubes/polyhedra nearly isometrically!) or the geodesic meridian between antipodal poles! */
      if (cut_edges.empty()) {
        /* Build undirected vertex adjacency + per-vertex angle sum on this component. */
        std::unordered_map<int32_t, std::vector<int32_t>> vadj_c;
        std::unordered_map<int32_t, double> v_ang;
        for (int32_t lt = 0; lt < nt; ++lt) {
          const auto &tr = raw_tris[size_t(comp_tris[size_t(lt)])];
          const Vec3d ps[3] = {vpos[size_t(tr[0])], vpos[size_t(tr[1])], vpos[size_t(tr[2])]};
          for (int k = 0; k < 3; ++k) {
            const Vec3d e1 = ps[(k + 1) % 3] - ps[k];
            const Vec3d e2 = ps[(k + 2) % 3] - ps[k];
            const double l1 = len3d(e1), l2 = len3d(e2);
            double ang = kPiD / 3.0;
            if (l1 > 1e-12 && l2 > 1e-12) {
              ang = std::acos(clampd(dot3d(e1, e2) / (l1 * l2), -1.0, 1.0));
            }
            v_ang[tr[size_t(k)]] += ang;
          }
        }
        for (const auto &kv : cef) {
          const int32_t u = int32_t(kv.first >> 32);
          const int32_t v = int32_t(kv.first & 0xFFFFFFFFULL);
          vadj_c[u].push_back(v);
          vadj_c[v].push_back(u);
        }

        /* Collect cone/corner vertices with sharp Gaussian curvature (|2pi - sum_ang| > 0.35). */
        std::vector<int32_t> seam_targets;
        for (const auto &kv : v_ang) {
          if (std::fabs(2.0 * kPiD - kv.second) > 0.35) {
            seam_targets.push_back(kv.first);
          }
        }
        std::sort(seam_targets.begin(), seam_targets.end());

        /* If not a clean polyhedron (too few or too many sharp cones), use antipodal diameter pair. */
        if (seam_targets.size() < 2u || seam_targets.size() > 24u) {
          seam_targets.clear();
          int32_t v0 = raw_tris[size_t(comp_tris[0])][0];
          int32_t va = v0, vb = v0;
          double best_d = -1.0;
          for (const auto &kv : v_ang) {
            const double d = len3d(vpos[size_t(kv.first)] - vpos[size_t(v0)]);
            if (d > best_d) {
              best_d = d;
              va = kv.first;
            }
          }
          best_d = -1.0;
          for (const auto &kv : v_ang) {
            const double d = len3d(vpos[size_t(kv.first)] - vpos[size_t(va)]);
            if (d > best_d) {
              best_d = d;
              vb = kv.first;
            }
          }
          seam_targets.push_back(va);
          if (vb != va) {
            seam_targets.push_back(vb);
          }
        }

        /* Connect all seam_targets into an acyclic seam tree via incremental multi-source Dijkstra! */
        std::unordered_set<int32_t> tree_verts;
        tree_verts.insert(seam_targets[0]);
        std::unordered_set<int32_t> remaining(seam_targets.begin() + 1, seam_targets.end());

        while (!remaining.empty()) {
          using PNode = std::pair<double, int32_t>;
          std::priority_queue<PNode, std::vector<PNode>, std::greater<PNode>> pq;
          std::unordered_map<int32_t, double> dist_m;
          std::unordered_map<int32_t, int32_t> parent_m;
          for (int32_t tv : tree_verts) {
            dist_m[tv] = 0.0;
            parent_m[tv] = -1;
            pq.push({0.0, tv});
          }
          int32_t reached = -1;
          while (!pq.empty()) {
            const auto top = pq.top();
            pq.pop();
            const int32_t u = top.second;
            if (top.first > dist_m[u] + 1e-12) continue;
            if (remaining.count(u)) {
              reached = u;
              break;
            }
            for (int32_t nb : vadj_c[u]) {
              const double nd = top.first + len3d(vpos[size_t(nb)] - vpos[size_t(u)]);
              auto dit = dist_m.find(nb);
              if (dit == dist_m.end() || nd < dit->second) {
                dist_m[nb] = nd;
                parent_m[nb] = u;
                pq.push({nd, nb});
              }
            }
          }
          if (reached < 0) {
            break;
          }
          remaining.erase(reached);
          int32_t cur = reached;
          while (cur >= 0) {
            tree_verts.insert(cur);
            const int32_t p = parent_m[cur];
            if (p >= 0) {
              cut_edges.insert(make_edge_key(cur, p));
            }
            cur = p;
          }
        }
      }
    }

    /* Duplicate vertices along cut edges into a disk-topology working chart (cverts, ctris). */
    std::unordered_map<int32_t, std::vector<int32_t>> v_inc_tris;
    for (int32_t lt = 0; lt < nt; ++lt) {
      const auto &tr = raw_tris[size_t(comp_tris[size_t(lt)])];
      for (int k = 0; k < 3; ++k) {
        v_inc_tris[tr[size_t(k)]].push_back(lt);
      }
    }

    std::vector<int32_t> chart_to_orig;
    std::vector<std::array<int32_t, 3>> ctris(size_t(nt), {-1, -1, -1});

    for (const auto &kv : v_inc_tris) {
      const int32_t orig_v = kv.first;
      const auto &inc = kv.second;
      std::unordered_set<int32_t> inc_set(inc.begin(), inc.end());
      std::unordered_set<int32_t> visited;

      for (int32_t seed_t : inc) {
        if (visited.count(seed_t)) {
          continue;
        }
        const int32_t new_cv = int32_t(chart_to_orig.size());
        chart_to_orig.push_back(orig_v);
        std::queue<int32_t> q;
        visited.insert(seed_t);
        q.push(seed_t);
        while (!q.empty()) {
          const int32_t ct = q.front();
          q.pop();
          const auto &tr = raw_tris[size_t(comp_tris[size_t(ct)])];
          for (int k = 0; k < 3; ++k) {
            if (tr[size_t(k)] == orig_v) {
              ctris[size_t(ct)][size_t(k)] = new_cv;
            }
          }
          /* Walk across non-cut incident edges sharing orig_v. */
          for (int k = 0; k < 3; ++k) {
            const int32_t a = tr[size_t(k)];
            const int32_t b = tr[size_t((k + 1) % 3)];
            if (a != orig_v && b != orig_v) {
              continue;
            }
            const uint64_t ek = make_edge_key(a, b);
            if (cut_edges.count(ek)) {
              continue;
            }
            for (int32_t nb : cef[ek]) {
              if (inc_set.count(nb) && !visited.count(nb)) {
                visited.insert(nb);
                q.push(nb);
              }
            }
          }
        }
      }
    }

    const int32_t ncv = int32_t(chart_to_orig.size());
    std::vector<Vec3d> cpos(static_cast<size_t>(ncv));
    for (int32_t i = 0; i < ncv; ++i) {
      cpos[size_t(i)] = vpos[size_t(chart_to_orig[size_t(i)])];
    }

    /* Identify interior vs boundary vertices on the opened chart. */
    std::unordered_map<uint64_t, int32_t> chart_ecnt;
    chart_ecnt.reserve(size_t(nt) * 2u);
    for (int32_t t = 0; t < nt; ++t) {
      const auto &tr = ctris[size_t(t)];
      chart_ecnt[make_edge_key(tr[0], tr[1])]++;
      chart_ecnt[make_edge_key(tr[1], tr[2])]++;
      chart_ecnt[make_edge_key(tr[2], tr[0])]++;
    }
    std::vector<uint8_t> is_bndry(size_t(ncv), 0u);
    for (const auto &kv : chart_ecnt) {
      if (kv.second == 1) {
        is_bndry[size_t(kv.first >> 32)] = 1u;
        is_bndry[size_t(kv.first & 0xFFFFFFFFULL)] = 1u;
      }
    }

    /* Map interior vertices to dense indices [0..n_int-1] & record incident corners. */
    std::vector<int32_t> v_to_int(size_t(ncv), -1);
    int32_t n_int = 0;
    for (int32_t v = 0; v < ncv; ++v) {
      if (!is_bndry[size_t(v)]) {
        v_to_int[size_t(v)] = n_int++;
      }
    }

    /* Step A: Compute 3D triangle interior angles beta[3*t + c] and optimal target angles beta*. */
    constexpr double kMinAng = 1e-3;
    constexpr double kMaxAng = kPiD - 2e-3;
    std::vector<double> beta3d(size_t(nt) * 3u, kPiD / 3.0);
    std::vector<double> v_ang_sum(size_t(ncv), 0.0);
    std::vector<double> tri_area3d(size_t(nt), 0.0);

    for (int32_t t = 0; t < nt; ++t) {
      const Vec3d &p0 = cpos[size_t(ctris[size_t(t)][0])];
      const Vec3d &p1 = cpos[size_t(ctris[size_t(t)][1])];
      const Vec3d &p2 = cpos[size_t(ctris[size_t(t)][2])];
      tri_area3d[size_t(t)] = 0.5 * len3d(cross3d(p1 - p0, p2 - p0));
      const Vec3d ps[3] = {p0, p1, p2};
      for (int c = 0; c < 3; ++c) {
        const Vec3d e1 = ps[(c + 1) % 3] - ps[c];
        const Vec3d e2 = ps[(c + 2) % 3] - ps[c];
        const double l1 = len3d(e1);
        const double l2 = len3d(e2);
        double ang = kPiD / 3.0;
        if (l1 > 1e-12 && l2 > 1e-12) {
          ang = std::acos(clampd(dot3d(e1, e2) / (l1 * l2), -1.0, 1.0));
        }
        ang = clampd(ang, kMinAng, kMaxAng);
        beta3d[size_t(t) * 3u + size_t(c)] = ang;
        v_ang_sum[size_t(ctris[size_t(t)][size_t(c)])] += ang;
      }
    }

    std::vector<double> beta_star(size_t(nt) * 3u);
    std::vector<double> inv_w(size_t(nt) * 3u);
    std::vector<double> alpha(size_t(nt) * 3u);
    for (int32_t t = 0; t < nt; ++t) {
      for (int c = 0; c < 3; ++c) {
        const int32_t v = ctris[size_t(t)][size_t(c)];
        double bs = beta3d[size_t(t) * 3u + size_t(c)];
        if (!is_bndry[size_t(v)] && v_ang_sum[size_t(v)] > 1e-6) {
          bs *= (2.0 * kPiD / v_ang_sum[size_t(v)]);
        }
        bs = clampd(bs, kMinAng, kMaxAng);
        beta_star[size_t(t) * 3u + size_t(c)] = bs;
        /* Sheffer ABF++ weights w_i = 1 / beta_star^2 => W^{-1} = beta_star^2. */
        inv_w[size_t(t) * 3u + size_t(c)] = bs * bs;
        alpha[size_t(t) * 3u + size_t(c)] = bs;
      }
    }

    /* Step B: ABF++ Projected Gauss-Newton KKT Solver in Angle Space.
     * Constraints:
     *   [0 .. nt-1]:             C_tri(t)  = a_{t,0} + a_{t,1} + a_{t,2} - pi = 0
     *   [nt .. nt+n_int-1]:      C_plan(v) = sum_{corner@v} a - 2*pi = 0
     *   [nt+n_int .. nt+2*n_int-1]: C_len(v) = sum_{corner@v} (ln sin(a_left) - ln sin(a_right)) = 0
     * Eliminating diagonal W gives SPD normal equations (J W^{-1} J^T) dlam = C - J W^{-1} g. */
    const int32_t n_con = nt + 2 * n_int;
    std::vector<double> lam(size_t(n_con), 0.0);
    std::vector<std::vector<std::pair<int32_t, int32_t>>> int_corners(static_cast<size_t>(n_int));
    for (int32_t t = 0; t < nt; ++t) {
      for (int c = 0; c < 3; ++c) {
        const int32_t iv = v_to_int[size_t(ctris[size_t(t)][size_t(c)])];
        if (iv >= 0) {
          int_corners[size_t(iv)].emplace_back(t, c);
        }
      }
    }

    auto compute_constraints = [&](const std::vector<double> &a, std::vector<double> &C) -> double {
      C.assign(size_t(n_con), 0.0);
      double norm2 = 0.0;
      for (int32_t t = 0; t < nt; ++t) {
        const double ct = a[size_t(t) * 3u + 0u] + a[size_t(t) * 3u + 1u] + a[size_t(t) * 3u + 2u] -
                          kPiD;
        C[size_t(t)] = ct;
        norm2 += ct * ct;
      }
      for (int32_t iv = 0; iv < n_int; ++iv) {
        double s_plan = -2.0 * kPiD;
        double s_len = 0.0;
        for (const auto &tc : int_corners[size_t(iv)]) {
          const int32_t t = tc.first;
          const int32_t c = tc.second;
          s_plan += a[size_t(t) * 3u + size_t(c)];
          const double al = a[size_t(t) * 3u + size_t((c + 1) % 3)];
          const double ar = a[size_t(t) * 3u + size_t((c + 2) % 3)];
          s_len += std::log(std::max(std::sin(al), 1e-6)) - std::log(std::max(std::sin(ar), 1e-6));
        }
        C[size_t(nt + iv)] = s_plan;
        C[size_t(nt + n_int + iv)] = s_len;
        norm2 += s_plan * s_plan + s_len * s_len;
      }
      return std::sqrt(norm2);
    };

    std::vector<double> C_vec;
    std::vector<double> g_vec(size_t(nt) * 3u);
    std::vector<double> rhs(static_cast<size_t>(n_con));
    std::vector<double> dlam(static_cast<size_t>(n_con));
    std::vector<double> dalpha(size_t(nt) * 3u);
    std::vector<double> diag_M(static_cast<size_t>(n_con));
    std::vector<double> pcg_r(static_cast<size_t>(n_con));
    std::vector<double> pcg_z(static_cast<size_t>(n_con));
    std::vector<double> pcg_p(static_cast<size_t>(n_con));
    std::vector<double> pcg_Ap(static_cast<size_t>(n_con));

    struct JCol {
      int32_t idx[5];
      double val[5];
      int32_t n = 0;
    };
    std::vector<JCol> jcols(size_t(nt) * 3u);

    const int32_t eff_abf_iters = (nt > 1000) ? std::min<int32_t>(abf_iters, 6) : abf_iters;
    for (int32_t iter = 0; iter < eff_abf_iters; ++iter) {
      const double cnorm = compute_constraints(alpha, C_vec);
      if (cnorm < 1e-6 && iter == 0) {
        /* Already feasible & stationary at alpha = beta_star (e.g., planar mesh): zero wasted solve! */
        break;
      }
      if (cnorm < 1e-4 && iter > 0) {
        break;
      }

      /* Build per-angle Jacobian columns (at most 4 nonzeros per angle variable) — ZERO triplet sort! */
      for (int32_t t = 0; t < nt; ++t) {
        for (int c = 0; c < 3; ++c) {
          const int32_t aid = t * 3 + c;
          JCol &col = jcols[size_t(aid)];
          col.n = 0;
          col.idx[col.n] = t;
          col.val[col.n] = 1.0;
          ++col.n;
          const int32_t iv = v_to_int[size_t(ctris[size_t(t)][size_t(c)])];
          if (iv >= 0) {
            col.idx[col.n] = nt + iv;
            col.val[col.n] = 1.0;
            ++col.n;
          }
          const double cot_a =
              clampd(std::cos(alpha[size_t(aid)]) / std::max(std::sin(alpha[size_t(aid)]), 1e-4),
                     -50.0,
                     50.0);
          const int32_t iv_prev = v_to_int[size_t(ctris[size_t(t)][size_t((c + 2) % 3)])];
          if (iv_prev >= 0) {
            col.idx[col.n] = nt + n_int + iv_prev;
            col.val[col.n] = cot_a;
            ++col.n;
          }
          const int32_t iv_next = v_to_int[size_t(ctris[size_t(t)][size_t((c + 1) % 3)])];
          if (iv_next >= 0) {
            col.idx[col.n] = nt + n_int + iv_next;
            col.val[col.n] = -cot_a;
            ++col.n;
          }
        }
      }

      /* Matrix-free M = J W^{-1} J^T + 1e-8 I: assemble diagonal & RHS in O(N) with zero sorting! */
      rhs = C_vec;
      std::fill(diag_M.begin(), diag_M.end(), 1e-8);
      for (int32_t aid = 0; aid < nt * 3; ++aid) {
        const double iw = inv_w[size_t(aid)];
        const double w = 1.0 / std::max(iw, 1e-12);
        const JCol &col = jcols[size_t(aid)];
        double jtl = 0.0;
        for (int32_t k = 0; k < col.n; ++k) {
          jtl += col.val[k] * lam[size_t(col.idx[k])];
        }
        const double g = w * (alpha[size_t(aid)] - beta_star[size_t(aid)]) + jtl;
        g_vec[size_t(aid)] = g;
        const double iwg = iw * g;
        for (int32_t a = 0; a < col.n; ++a) {
          const int32_t row = col.idx[a];
          rhs[size_t(row)] -= col.val[a] * iwg;
          diag_M[size_t(row)] += iw * col.val[a] * col.val[a];
        }
      }

      /* Matrix-free Jacobi-preconditioned PCG directly on (J W^{-1} J^T + 1e-8 I) dlam = rhs. */
      std::fill(dlam.begin(), dlam.end(), 0.0);
      double bnorm2 = 0.0;
      double rz_old = 0.0;
      for (int32_t r = 0; r < n_con; ++r) {
        const double inv_d = 1.0 / std::max(diag_M[size_t(r)], 1e-14);
        diag_M[size_t(r)] = inv_d;
        const double rv = rhs[size_t(r)];
        pcg_r[size_t(r)] = rv;
        bnorm2 += rv * rv;
        const double zv = inv_d * rv;
        pcg_z[size_t(r)] = zv;
        pcg_p[size_t(r)] = zv;
        rz_old += rv * zv;
      }
      const double pcg_tol = std::max(1e-5, std::min(1e-2, cnorm * 0.05));
      const int32_t pcg_cap = (n_con > 2000) ? 48 : 120;
      const double stop2 = pcg_tol * pcg_tol * std::max(bnorm2, 1e-12);
      if (bnorm2 > 1e-24) {
        const int32_t n_angles = nt * 3;
        for (int32_t pit = 0; pit < pcg_cap; ++pit) {
          for (int32_t r = 0; r < n_con; ++r) {
            pcg_Ap[size_t(r)] = 1e-8 * pcg_p[size_t(r)];
          }
          for (int32_t aid = 0; aid < n_angles; ++aid) {
            const JCol &col = jcols[size_t(aid)];
            double jtp = 0.0;
            for (int32_t k = 0; k < col.n; ++k) {
              jtp += col.val[k] * pcg_p[size_t(col.idx[k])];
            }
            const double s = inv_w[size_t(aid)] * jtp;
            for (int32_t k = 0; k < col.n; ++k) {
              pcg_Ap[size_t(col.idx[k])] += col.val[k] * s;
            }
          }
          double pAp = 0.0;
          for (int32_t r = 0; r < n_con; ++r) {
            pAp += pcg_p[size_t(r)] * pcg_Ap[size_t(r)];
          }
          if (pAp <= 1e-24 || !std::isfinite(pAp)) {
            break;
          }
          const double a_step = rz_old / pAp;
          double r2 = 0.0;
          for (int32_t r = 0; r < n_con; ++r) {
            dlam[size_t(r)] += a_step * pcg_p[size_t(r)];
            pcg_r[size_t(r)] -= a_step * pcg_Ap[size_t(r)];
            r2 += pcg_r[size_t(r)] * pcg_r[size_t(r)];
          }
          if (r2 <= stop2) {
            break;
          }
          double rz_new = 0.0;
          for (int32_t r = 0; r < n_con; ++r) {
            pcg_z[size_t(r)] = diag_M[size_t(r)] * pcg_r[size_t(r)];
            rz_new += pcg_r[size_t(r)] * pcg_z[size_t(r)];
          }
          if (std::fabs(rz_old) <= 1e-30) {
            break;
          }
          const double b_step = rz_new / rz_old;
          for (int32_t r = 0; r < n_con; ++r) {
            pcg_p[size_t(r)] = pcg_z[size_t(r)] + b_step * pcg_p[size_t(r)];
          }
          rz_old = rz_new;
        }
      }

      /* Recover dalpha = -W^{-1} (g + J^T dlam) with feasibility-preserving step bound. */
      double max_step = 1.0;
      for (int32_t aid = 0; aid < nt * 3; ++aid) {
        const JCol &col = jcols[size_t(aid)];
        double jtdl = 0.0;
        for (int32_t k = 0; k < col.n; ++k) {
          jtdl += col.val[k] * dlam[size_t(col.idx[k])];
        }
        const double da = -inv_w[size_t(aid)] * (g_vec[size_t(aid)] + jtdl);
        dalpha[size_t(aid)] = da;
        if (alpha[size_t(aid)] + max_step * da < kMinAng) {
          max_step =
              std::min(max_step, 0.9 * std::max(0.0, alpha[size_t(aid)] - kMinAng) / (-da + 1e-12));
        }
        if (alpha[size_t(aid)] + max_step * da > kMaxAng) {
          max_step =
              std::min(max_step, 0.9 * std::max(0.0, kMaxAng - alpha[size_t(aid)]) / (da + 1e-12));
        }
      }
      const double step = clampd(max_step, 0.0, 1.0);
      if (step <= 1e-9) {
        break;
      }
      for (int32_t aid = 0; aid < nt * 3; ++aid) {
        alpha[size_t(aid)] = clampd(alpha[size_t(aid)] + step * dalpha[size_t(aid)], kMinAng, kMaxAng);
      }
      for (int32_t r = 0; r < n_con; ++r) {
        lam[size_t(r)] += step * dlam[size_t(r)];
      }
    }

    /* Step C: Angle-to-UV Conformal Linear Least-Squares Reconstruction.
     * Pick 2 farthest boundary vertices as fixed pins: p0 -> (0,0), p1 -> (1,0). */
    std::vector<int32_t> bverts;
    for (int32_t v = 0; v < ncv; ++v) {
      if (is_bndry[size_t(v)]) {
        bverts.push_back(v);
      }
    }
    if (bverts.size() < 2u) {
      bverts.clear();
      for (int32_t v = 0; v < ncv; ++v) {
        bverts.push_back(v);
      }
    }
    int32_t pin0 = bverts[0];
    int32_t pin1 = bverts[1];
    {
      double best_d = -1.0;
      for (int32_t v : bverts) {
        const double d = len3d(cpos[size_t(v)] - cpos[size_t(pin0)]);
        if (d > best_d) {
          best_d = d;
          pin1 = v;
        }
      }
      best_d = -1.0;
      for (int32_t v : bverts) {
        const double d = len3d(cpos[size_t(v)] - cpos[size_t(pin1)]);
        if (d > best_d) {
          best_d = d;
          pin0 = v;
        }
      }
    }

    /* Assemble normal equations A^T A x = A^T b over 2*ncv UV variables (pinning pin0, pin1). */
    std::vector<int32_t> free_id(size_t(ncv), -1);
    int32_t n_free = 0;
    for (int32_t v = 0; v < ncv; ++v) {
      if (v != pin0 && v != pin1) {
        free_id[size_t(v)] = n_free++;
      }
    }

    std::vector<double> cu(size_t(ncv), 0.0);
    std::vector<double> cv(size_t(ncv), 0.0);
    cu[size_t(pin0)] = 0.0;
    cv[size_t(pin0)] = 0.0;
    cu[size_t(pin1)] = 1.0;
    cv[size_t(pin1)] = 0.0;

    if (n_free > 0) {
      const int32_t ndof = 2 * n_free;
      std::vector<SparseTriplet> at_trips;
      at_trips.reserve(size_t(nt) * 72u);
      std::vector<double> at_rhs(size_t(ndof), 0.0);

      for (int32_t t = 0; t < nt; ++t) {
        const int32_t i0 = ctris[size_t(t)][0];
        const int32_t i1 = ctris[size_t(t)][1];
        const int32_t i2 = ctris[size_t(t)][2];
        const double a0 = alpha[size_t(t) * 3u + 0u];
        const double a1 = alpha[size_t(t) * 3u + 1u];
        const double a2 = alpha[size_t(t) * 3u + 2u];

        /* Similarity: (z2 - z0) = s * e^{i a0} * (z1 - z0), s = sin(a1) / sin(a2).
         * Complex residual: (s e^{i a0} - 1) z0 - (s e^{i a0}) z1 + 1 * z2 = 0. */
        const double s = std::sin(a1) / std::max(std::sin(a2), 1e-4);
        const double cr = s * std::cos(a0);
        const double ci = s * std::sin(a0);
        const double wt = std::sqrt(std::max(tri_area3d[size_t(t)], 1e-8));

        /* Real part row: (cr-1)u0 - ci*v0 - cr*u1 + ci*v1 + u2 = 0
         * Imag part row: ci*u0 + (cr-1)v0 - ci*u1 - cr*v1 + v2 = 0 */
        const int32_t verts3[3] = {i0, i1, i2};
        const double re_u[3] = {(cr - 1.0) * wt, -cr * wt, 1.0 * wt};
        const double re_v[3] = {-ci * wt, ci * wt, 0.0};
        const double im_u[3] = {ci * wt, -ci * wt, 0.0};
        const double im_v[3] = {(cr - 1.0) * wt, -cr * wt, 1.0 * wt};

        auto add_eq = [&](const double coeff_u[3], const double coeff_v[3]) {
          int32_t cols[6];
          double vals[6];
          int32_t nc_e = 0;
          double fixed_rhs = 0.0;
          for (int k = 0; k < 3; ++k) {
            const int32_t v = verts3[k];
            const int32_t fi = free_id[size_t(v)];
            if (fi >= 0) {
              if (std::fabs(coeff_u[k]) > 0.0) {
                cols[nc_e] = 2 * fi + 0;
                vals[nc_e] = coeff_u[k];
                ++nc_e;
              }
              if (std::fabs(coeff_v[k]) > 0.0) {
                cols[nc_e] = 2 * fi + 1;
                vals[nc_e] = coeff_v[k];
                ++nc_e;
              }
            }
            else {
              fixed_rhs -= coeff_u[k] * cu[size_t(v)] + coeff_v[k] * cv[size_t(v)];
            }
          }
          for (int a = 0; a < nc_e; ++a) {
            at_rhs[size_t(cols[a])] += vals[a] * fixed_rhs;
            for (int b = 0; b < nc_e; ++b) {
              at_trips.push_back({cols[a], cols[b], vals[a] * vals[b]});
            }
          }
        };
        add_eq(re_u, re_v);
        add_eq(im_u, im_v);
      }

      for (int32_t d = 0; d < ndof; ++d) {
        at_trips.push_back({d, d, 1e-10});
      }
      CsrMatrix ATA;
      ATA.build(ndof, at_trips);
      std::vector<double> sol;
      const int32_t uv_pcg_cap = std::min<int32_t>(400, std::max<int32_t>(120, ndof));
      const PcgResult pcg_res = solve_spd_ssor_pcg(ATA, at_rhs, sol, uv_pcg_cap, 1e-6);
      (void)pcg_res;

      for (int32_t v = 0; v < ncv; ++v) {
        const int32_t fi = free_id[size_t(v)];
        if (fi >= 0) {
          cu[size_t(v)] = sol[size_t(2 * fi + 0)];
          cv[size_t(v)] = sol[size_t(2 * fi + 1)];
        }
      }
    }

    /* Evaluate angular error & area distortion on the unwrapped chart. */
    double umin = 1e30, umax = -1e30, vmin = 1e30, vmax = -1e30;
    for (int32_t v = 0; v < ncv; ++v) {
      umin = std::min(umin, cu[size_t(v)]);
      umax = std::max(umax, cu[size_t(v)]);
      vmin = std::min(vmin, cv[size_t(v)]);
      vmax = std::max(vmax, cv[size_t(v)]);
    }
    const double span = std::max(std::max(umax - umin, vmax - vmin), 1e-8);
    const double inv_span = 1.0 / span;

    for (int32_t t = 0; t < nt; ++t) {
      const int32_t i0 = ctris[size_t(t)][0];
      const int32_t i1 = ctris[size_t(t)][1];
      const int32_t i2 = ctris[size_t(t)][2];
      const double u2d[3] = {cu[size_t(i0)], cu[size_t(i1)], cu[size_t(i2)]};
      const double v2d[3] = {cv[size_t(i0)], cv[size_t(i1)], cv[size_t(i2)]};
      const double area2 =
          0.5 * std::fabs((u2d[1] - u2d[0]) * (v2d[2] - v2d[0]) -
                          (u2d[2] - u2d[0]) * (v2d[1] - v2d[0]));
      total_area3d += tri_area3d[size_t(t)];
      total_area2d += area2;
      tri_areas.emplace_back(tri_area3d[size_t(t)], area2);

      for (int c = 0; c < 3; ++c) {
        const int c1 = (c + 1) % 3;
        const int c2 = (c + 2) % 3;
        const double e1x = u2d[c1] - u2d[c], e1y = v2d[c1] - v2d[c];
        const double e2x = u2d[c2] - u2d[c], e2y = v2d[c2] - v2d[c];
        const double l1 = std::hypot(e1x, e1y);
        const double l2 = std::hypot(e2x, e2y);
        double ang2d = kPiD / 3.0;
        if (l1 > 1e-12 && l2 > 1e-12) {
          ang2d = std::acos(clampd((e1x * e2x + e1y * e2y) / (l1 * l2), -1.0, 1.0));
        }
        total_ang_err_rad += std::fabs(ang2d - beta3d[size_t(t) * 3u + size_t(c)]);
        ++total_corners;
      }
    }

    /* Map primary chart vertices into global UV array (offsetting separate islands cleanly). */
    for (int32_t v = 0; v < ncv; ++v) {
      const int32_t ov = chart_to_orig[size_t(v)];
      if (!uv_assigned[size_t(ov)]) {
        uv_assigned[size_t(ov)] = 1u;
        global_uv[size_t(ov)] = {
            cursor_u + (cu[size_t(v)] - umin) * inv_span,
            (cv[size_t(v)] - vmin) * inv_span,
        };
      }
    }
    cursor_u += (umax - umin) * inv_span + 0.04;
  }

  /* Final isotropic uniform normalization into [0, 1]^2 preserving exact angles! */
  double g_umin = 1e30, g_umax = -1e30, g_vmin = 1e30, g_vmax = -1e30;
  for (int32_t v = 0; v < num_verts; ++v) {
    if (uv_assigned[size_t(v)]) {
      g_umin = std::min(g_umin, global_uv[size_t(v)].first);
      g_umax = std::max(g_umax, global_uv[size_t(v)].first);
      g_vmin = std::min(g_vmin, global_uv[size_t(v)].second);
      g_vmax = std::max(g_vmax, global_uv[size_t(v)].second);
    }
  }
  const double g_span = std::max(std::max(g_umax - g_umin, g_vmax - g_vmin), 1e-8);
  for (int32_t v = 0; v < num_verts; ++v) {
    if (uv_assigned[size_t(v)]) {
      const double nu = clampd((global_uv[size_t(v)].first - g_umin) / g_span, 0.0, 1.0);
      const double nv = clampd((global_uv[size_t(v)].second - g_vmin) / g_span, 0.0, 1.0);
      out_uvs[size_t(v) * 2u + 0u] = float(nu);
      out_uvs[size_t(v) * 2u + 1u] = float(nv);
    }
  }

  if (out_mean_angle_err_deg) {
    *out_mean_angle_err_deg =
        (total_corners > 0) ? float((total_ang_err_rad / double(total_corners)) * (180.0 / kPiD))
                            : 0.0f;
  }
  if (out_area_distortion) {
    double dist_sum = 0.0;
    const double inv_a3 = (total_area3d > 1e-12) ? (1.0 / total_area3d) : 0.0;
    const double inv_a2 = (total_area2d > 1e-12) ? (1.0 / total_area2d) : 0.0;
    for (const auto &ap : tri_areas) {
      const double na3 = ap.first * inv_a3;
      const double na2 = ap.second * inv_a2;
      if (na3 > 1e-12) {
        dist_sum += std::fabs(na2 / na3 - 1.0) * na3;
      }
    }
    *out_area_distortion = float(std::isfinite(dist_sum) ? dist_sum : 0.0);
  }
  return 0;
  }
  catch (...) {
    return -99;
  }
}

/* ==================== JUPITER-07: DIFFERENTIABLE XPBD + EXACT ADJOINT ==================== */

int32_t angelo_jupiter_diff_xpbd_step_adjoint(const float *init_pos_xyz,
                                              const float *inv_mass,
                                              int32_t num_verts,
                                              const int32_t *edge_ij,
                                              const float *edge_rest_len,
                                              int32_t num_edges,
                                              float compliance,
                                              float gravity_z,
                                              float floor_z,
                                              float damping,
                                              float dt,
                                              int32_t num_substeps,
                                              int32_t solver_iters,
                                              const float *target_pos_xyz,
                                              const float *target_mask,
                                              float *out_final_pos_xyz,
                                              float *out_loss,
                                              float *out_grad_compliance,
                                              float *out_grad_init_pos_xyz,
                                              float *out_grad_rest_lengths,
                                              int32_t backend)
{
  if (!init_pos_xyz || !inv_mass || !out_final_pos_xyz || num_verts <= 0 || num_edges < 0 ||
      num_substeps <= 0 || solver_iters < 0 || !std::isfinite(dt) || !(dt > 0.0f) ||
      !std::isfinite(compliance) || !std::isfinite(gravity_z) || !std::isfinite(floor_z) ||
      !std::isfinite(damping))
  {
    return -1;
  }
  if (num_edges > 0 && (!edge_ij || !edge_rest_len)) {
    return -1;
  }

  try {
  for (int32_t i = 0; i < num_verts; ++i) {
    if (!std::isfinite(init_pos_xyz[size_t(i) * 3u + 0u]) ||
        !std::isfinite(init_pos_xyz[size_t(i) * 3u + 1u]) ||
        !std::isfinite(init_pos_xyz[size_t(i) * 3u + 2u]) || !std::isfinite(inv_mass[i]))
    {
      return -1;
    }
    if (target_pos_xyz && (!std::isfinite(target_pos_xyz[size_t(i) * 3u + 0u]) ||
                           !std::isfinite(target_pos_xyz[size_t(i) * 3u + 1u]) ||
                           !std::isfinite(target_pos_xyz[size_t(i) * 3u + 2u])))
    {
      return -1;
    }
    if (target_mask && !std::isfinite(target_mask[i])) {
      return -1;
    }
  }
  for (int32_t e = 0; e < num_edges; ++e) {
    if (!std::isfinite(edge_rest_len[e])) {
      return -1;
    }
  }

  /* Forward-only GPU fast path when no loss/adjoint target is requested. */
  if (!target_pos_xyz) {
    if (out_loss) *out_loss = 0.0f;
    if (out_grad_compliance) *out_grad_compliance = 0.0f;
    if (out_grad_init_pos_xyz) {
      std::memset(out_grad_init_pos_xyz, 0, size_t(num_verts) * 3u * sizeof(float));
    }
    if (out_grad_rest_lengths && num_edges > 0) {
      std::memset(out_grad_rest_lengths, 0, size_t(num_edges) * sizeof(float));
    }

#ifdef __APPLE__
    if (backend == ANGELO_GPUSIM_BACKEND_METAL ||
        (backend == ANGELO_GPUSIM_BACKEND_AUTO && num_verts >= 512 &&
         angelo_jupiter_metal_geom_available()))
    {
      const int32_t rc = angelo_jupiter_metal_xpbd_forward(init_pos_xyz,
                                                           inv_mass,
                                                           num_verts,
                                                           edge_ij,
                                                           edge_rest_len,
                                                           num_edges,
                                                           compliance,
                                                           gravity_z,
                                                           floor_z,
                                                           damping,
                                                           dt,
                                                           num_substeps,
                                                           solver_iters,
                                                           out_final_pos_xyz);
      if (rc == ANGELO_GPUSIM_BACKEND_METAL) {
        return ANGELO_GPUSIM_BACKEND_METAL;
      }
    }
#endif

#ifdef ANGELO_GPUSIM_HAS_CUDA
    if (backend == ANGELO_GPUSIM_BACKEND_CUDA ||
        (backend == ANGELO_GPUSIM_BACKEND_AUTO && num_verts >= 512 &&
         angelo_jupiter_cuda_geom_available()))
    {
      const int32_t rc = angelo_jupiter_cuda_xpbd_forward(init_pos_xyz,
                                                          inv_mass,
                                                          num_verts,
                                                          edge_ij,
                                                          edge_rest_len,
                                                          num_edges,
                                                          compliance,
                                                          gravity_z,
                                                          floor_z,
                                                          damping,
                                                          dt,
                                                          num_substeps,
                                                          solver_iters,
                                                          out_final_pos_xyz);
      if (rc == ANGELO_GPUSIM_BACKEND_CUDA) {
        return ANGELO_GPUSIM_BACKEND_CUDA;
      }
    }
#endif
    (void)backend;
  }

  /* Double-precision forward XPBD + exact reverse-mode adjoint tape (Stuyck & Chen DiffXPBD).
   * Unified substep floor (h_eff = max(h, 1e-8)) matches Metal & CUDA forward parity. */
  const double h_raw = double(dt) / double(num_substeps);
  const double h = std::max(h_raw, 1e-8);
  const double inv_h = 1.0 / h;
  const double eff_comp = std::max(0.0, double(compliance));
  const double comp_deriv_active = (compliance >= 0.0f) ? 1.0 : 0.0;
  const double alpha_tilde = eff_comp / (h * h);
  const double damp_fac = clampd(1.0 - double(damping) * h, 0.0, 1.0);
  const double gz = double(gravity_z);
  const double fz = double(floor_z);
  constexpr double kEpsLen2 = 1e-16;

  std::vector<Vec3d> x(static_cast<size_t>(num_verts));
  std::vector<Vec3d> x_prev(static_cast<size_t>(num_verts));
  std::vector<Vec3d> v(size_t(num_verts), {0.0, 0.0, 0.0});
  std::vector<double> w(static_cast<size_t>(num_verts));
  for (int32_t i = 0; i < num_verts; ++i) {
    x[size_t(i)] = {
        double(init_pos_xyz[size_t(i) * 3u + 0u]),
        double(init_pos_xyz[size_t(i) * 3u + 1u]),
        double(init_pos_xyz[size_t(i) * 3u + 2u]),
    };
    w[size_t(i)] = std::max(0.0, double(inv_mass[i]));
  }

  const bool need_grad =
      (target_pos_xyz != nullptr) &&
      (out_grad_compliance != nullptr || out_grad_init_pos_xyz != nullptr ||
       out_grad_rest_lengths != nullptr);

  struct EdgeSolveRec {
    double dx, dy, dz;
    double dist;
    double lam_new;
    double dlam;
  };

  /* Overflow-checked tape sizing with hard 256 MB safety cap (P0-02). */
  constexpr size_t kMaxTapeBytes = 256ULL * 1024ULL * 1024ULL;
  size_t solves_per_sub = 0u;
  size_t tape_elems = 0u;
  size_t tape_bytes = 0u;
  size_t floor_elems = 0u;
  size_t floor_bytes = 0u;
  if (need_grad) {
    if (!checked_mul_size(size_t(num_edges), size_t(solver_iters), solves_per_sub) ||
        !checked_mul_size(size_t(num_substeps), solves_per_sub, tape_elems) ||
        !checked_mul_size(tape_elems, sizeof(EdgeSolveRec), tape_bytes) ||
        !checked_mul_size(size_t(num_substeps), size_t(num_verts), floor_elems) ||
        !checked_mul_size(floor_elems, sizeof(double), floor_bytes) ||
        tape_bytes > kMaxTapeBytes || floor_bytes > kMaxTapeBytes ||
        tape_bytes + floor_bytes > kMaxTapeBytes)
    {
      return -5;
    }
  }
  std::vector<EdgeSolveRec> tape;
  std::vector<double> floor_deriv_tape;
  if (need_grad) {
    tape.resize(tape_elems);
    floor_deriv_tape.resize(floor_elems, 1.0);
  }

  std::vector<double> lambdas(size_t(num_edges), 0.0);

  /* ==================== FORWARD PASS ==================== */
  for (int32_t sub = 0; sub < num_substeps; ++sub) {
    /* Step A: Symplectic Euler prediction. */
    for (int32_t i = 0; i < num_verts; ++i) {
      x_prev[size_t(i)] = x[size_t(i)];
      if (w[size_t(i)] > 0.0) {
        v[size_t(i)].x = v[size_t(i)].x * damp_fac;
        v[size_t(i)].y = v[size_t(i)].y * damp_fac;
        v[size_t(i)].z = v[size_t(i)].z * damp_fac + gz * h;
        x[size_t(i)] = x_prev[size_t(i)] + v[size_t(i)] * h;
      }
      else {
        v[size_t(i)] = {0.0, 0.0, 0.0};
      }
    }

    /* Step B & C: Gauss-Seidel compliant XPBD distance constraint projections. */
    std::fill(lambdas.begin(), lambdas.end(), 0.0);
    for (int32_t it = 0; it < solver_iters; ++it) {
      const size_t rec_base =
          (size_t(sub) * size_t(solver_iters) + size_t(it)) * size_t(num_edges);
      for (int32_t e = 0; e < num_edges; ++e) {
        const int32_t i = edge_ij[size_t(e) * 2u + 0u];
        const int32_t j = edge_ij[size_t(e) * 2u + 1u];
        if (i < 0 || j < 0 || i >= num_verts || j >= num_verts || i == j) {
          continue;
        }
        const double wi = w[size_t(i)];
        const double wj = w[size_t(j)];
        const double wsum = wi + wj;
        if (wsum <= 0.0) {
          continue;
        }

        const Vec3d d = x[size_t(i)] - x[size_t(j)];
        const double dist = std::sqrt(d.x * d.x + d.y * d.y + d.z * d.z + kEpsLen2);
        const double inv_dist = 1.0 / dist;
        const Vec3d n = d * inv_dist;
        const double C = dist - double(edge_rest_len[e]);
        const double denom = wsum + alpha_tilde;
        const double dlam = (-C - alpha_tilde * lambdas[size_t(e)]) / denom;
        lambdas[size_t(e)] += dlam;

        if (need_grad) {
          tape[rec_base + size_t(e)] = {d.x, d.y, d.z, dist, lambdas[size_t(e)], dlam};
        }

        if (wi > 0.0) {
          x[size_t(i)] = x[size_t(i)] + n * (wi * dlam);
        }
        if (wj > 0.0) {
          x[size_t(j)] = x[size_t(j)] - n * (wj * dlam);
        }
      }
    }

    /* Step D: Exact piecewise-differentiable ReLU floor contact projection (z >= floor_z;
     * exact contact z == floor_z with zero bias and exact adjoint dz_out/dz_in in {0, 1}). */
    const size_t fbase = size_t(sub) * size_t(num_verts);
    for (int32_t i = 0; i < num_verts; ++i) {
      if (w[size_t(i)] > 0.0) {
        double f_deriv = 1.0;
        if (x[size_t(i)].z < fz) {
          x[size_t(i)].z = fz;
          f_deriv = 0.0;
        }
        if (need_grad) {
          floor_deriv_tape[fbase + size_t(i)] = f_deriv;
        }
      }
    }

    /* Step E: Implicit velocity update from projected positions. */
    for (int32_t i = 0; i < num_verts; ++i) {
      if (w[size_t(i)] > 0.0) {
        v[size_t(i)] = (x[size_t(i)] - x_prev[size_t(i)]) * inv_h;
      }
      else {
        v[size_t(i)] = {0.0, 0.0, 0.0};
      }
    }
  }

  /* Write final positions. */
  for (int32_t i = 0; i < num_verts; ++i) {
    out_final_pos_xyz[size_t(i) * 3u + 0u] = float(x[size_t(i)].x);
    out_final_pos_xyz[size_t(i) * 3u + 1u] = float(x[size_t(i)].y);
    out_final_pos_xyz[size_t(i) * 3u + 2u] = float(x[size_t(i)].z);
  }

  if (!target_pos_xyz) {
    return ANGELO_GPUSIM_BACKEND_CPU;
  }

  /* Compute masked L2 loss & terminal position cotangents. */
  double sum_mask = 0.0;
  for (int32_t i = 0; i < num_verts; ++i) {
    sum_mask += target_mask ? std::max(0.0, double(target_mask[i])) : 1.0;
  }
  const double inv_mask_sum = (sum_mask > 1e-12) ? (1.0 / sum_mask) : 1.0;

  double loss = 0.0;
  std::vector<Vec3d> bar_x(size_t(num_verts), {0.0, 0.0, 0.0});
  for (int32_t i = 0; i < num_verts; ++i) {
    const double m = target_mask ? std::max(0.0, double(target_mask[i])) : 1.0;
    const Vec3d diff{
        x[size_t(i)].x - double(target_pos_xyz[size_t(i) * 3u + 0u]),
        x[size_t(i)].y - double(target_pos_xyz[size_t(i) * 3u + 1u]),
        x[size_t(i)].z - double(target_pos_xyz[size_t(i) * 3u + 2u]),
    };
    const double coeff = m * inv_mask_sum;
    loss += 0.5 * coeff * dot3d(diff, diff);
    bar_x[size_t(i)] = diff * coeff;
  }
  if (out_loss) {
    *out_loss = float(loss);
  }

  if (!need_grad) {
    return ANGELO_GPUSIM_BACKEND_CPU;
  }

  /* ==================== REVERSE-MODE ADJOINT PASS ==================== */
  std::vector<Vec3d> bar_v(size_t(num_verts), {0.0, 0.0, 0.0});
  std::vector<Vec3d> bar_x_prev_direct(size_t(num_verts), {0.0, 0.0, 0.0});
  std::vector<double> bar_lam(size_t(num_edges), 0.0);
  std::vector<double> bar_rest(size_t(num_edges), 0.0);
  double bar_alpha_tilde = 0.0;

  for (int32_t sub = num_substeps - 1; sub >= 0; --sub) {
    /* Reverse Step E: v_out = (x_end - x_prev) * inv_h. */
    for (int32_t i = 0; i < num_verts; ++i) {
      if (w[size_t(i)] > 0.0) {
        const Vec3d bv_h = bar_v[size_t(i)] * inv_h;
        bar_x[size_t(i)] = bar_x[size_t(i)] + bv_h;
        bar_x_prev_direct[size_t(i)] = bv_h * (-1.0);
      }
      else {
        bar_x_prev_direct[size_t(i)] = {0.0, 0.0, 0.0};
      }
    }

    /* Reverse Step D: exact piecewise-differentiable ReLU floor contact adjoint. */
    const size_t fbase = size_t(sub) * size_t(num_verts);
    for (int32_t i = 0; i < num_verts; ++i) {
      if (w[size_t(i)] > 0.0) {
        bar_x[size_t(i)].z *= floor_deriv_tape[fbase + size_t(i)];
      }
    }

    /* Reverse Step C: exact adjoint through every Gauss-Seidel XPBD distance projection! */
    std::fill(bar_lam.begin(), bar_lam.end(), 0.0);
    for (int32_t it = solver_iters - 1; it >= 0; --it) {
      const size_t rec_base =
          (size_t(sub) * size_t(solver_iters) + size_t(it)) * size_t(num_edges);
      for (int32_t e = num_edges - 1; e >= 0; --e) {
        const int32_t i = edge_ij[size_t(e) * 2u + 0u];
        const int32_t j = edge_ij[size_t(e) * 2u + 1u];
        if (i < 0 || j < 0 || i >= num_verts || j >= num_verts || i == j) {
          continue;
        }
        const double wi = w[size_t(i)];
        const double wj = w[size_t(j)];
        const double wsum = wi + wj;
        if (wsum <= 0.0) {
          continue;
        }

        const EdgeSolveRec &rec = tape[rec_base + size_t(e)];
        const double inv_dist = 1.0 / rec.dist;
        const Vec3d n{rec.dx * inv_dist, rec.dy * inv_dist, rec.dz * inv_dist};
        const double denom = wsum + alpha_tilde;
        const double inv_denom = 1.0 / denom;

        /* u = w_i * bar_x_i - w_j * bar_x_j */
        const Vec3d u = bar_x[size_t(i)] * wi - bar_x[size_t(j)] * wj;
        const double u_dot_n = dot3d(u, n);
        const double bar_dlam = bar_lam[size_t(e)] + u_dot_n;

        /* Accumulate exact gradients w.r.t. rest length and scaled compliance alpha_tilde. */
        bar_rest[size_t(e)] += bar_dlam * inv_denom;
        bar_alpha_tilde += (-rec.lam_new * inv_denom) * bar_dlam;

        /* Propagate adjoint to lambda_old. */
        bar_lam[size_t(e)] = bar_lam[size_t(e)] - (alpha_tilde * inv_denom) * bar_dlam;

        /* Propagate adjoint through dist = sqrt(||d||^2 + eps^2) and n = d / dist to d = x_i - x_j. */
        const Vec3d u_perp = u - n * u_dot_n;
        const Vec3d bar_d = n * (-bar_dlam * inv_denom) + u_perp * (rec.dlam * inv_dist);
        bar_x[size_t(i)] = bar_x[size_t(i)] + bar_d;
        bar_x[size_t(j)] = bar_x[size_t(j)] - bar_d;
      }
    }

    /* Reverse Step A: x^{(0)} = x_prev + h * (v_in * damp_fac + g * h). */
    for (int32_t i = 0; i < num_verts; ++i) {
      if (w[size_t(i)] > 0.0) {
        bar_v[size_t(i)] = bar_x[size_t(i)] * (h * damp_fac);
        bar_x[size_t(i)] = bar_x[size_t(i)] + bar_x_prev_direct[size_t(i)];
      }
      else {
        bar_v[size_t(i)] = {0.0, 0.0, 0.0};
      }
    }
  }

  if (out_grad_compliance) {
    *out_grad_compliance = float((bar_alpha_tilde / (h * h)) * comp_deriv_active);
  }
  if (out_grad_init_pos_xyz) {
    for (int32_t i = 0; i < num_verts; ++i) {
      out_grad_init_pos_xyz[size_t(i) * 3u + 0u] = float(bar_x[size_t(i)].x);
      out_grad_init_pos_xyz[size_t(i) * 3u + 1u] = float(bar_x[size_t(i)].y);
      out_grad_init_pos_xyz[size_t(i) * 3u + 2u] = float(bar_x[size_t(i)].z);
    }
  }
  if (out_grad_rest_lengths) {
    for (int32_t e = 0; e < num_edges; ++e) {
      out_grad_rest_lengths[e] = float(bar_rest[size_t(e)]);
    }
  }

  return ANGELO_GPUSIM_BACKEND_CPU;
  }
  catch (...) {
    return -99;
  }
}

/* ==================== JUPITER-08: GRAMMAR-LOCKED BITSET LOGIT MASK ==================== */

int32_t angelo_jupiter_grammar_apply_bitmask(float *inout_logits,
                                             int32_t vocab_size,
                                             const uint64_t *allowed_bitset,
                                             int32_t bitset_words)
{
  if (vocab_size < 0 || bitset_words < 0) {
    return -1;
  }
  if (vocab_size == 0) {
    return 0;
  }
  if (!inout_logits || (bitset_words > 0 && !allowed_bitset)) {
    return -1;
  }

  constexpr float kNegInfLogit = -1e30f;
  const int32_t total_words = (vocab_size / 64) + ((vocab_size % 64) != 0 ? 1 : 0);

  auto process_range = [&](int32_t w_beg, int32_t w_end) -> int32_t {
    int32_t local_allowed = 0;
    for (int32_t w = w_beg; w < w_end; ++w) {
      const int32_t base = w * 64;
      const int32_t rem = std::min<int32_t>(64, vocab_size - base);
      const uint64_t raw_mask = (w < bitset_words) ? allowed_bitset[w] : 0ULL;
      const uint64_t valid_mask =
          (rem == 64) ? raw_mask : (raw_mask & ((1ULL << rem) - 1ULL));

      if (valid_mask == 0ULL) {
        for (int32_t b = 0; b < rem; ++b) {
          inout_logits[base + b] = kNegInfLogit;
        }
      }
      else if (rem == 64 && valid_mask == ~0ULL) {
        local_allowed += 64;
      }
      else {
        local_allowed += popcount64(valid_mask);
        for (int32_t b = 0; b < rem; ++b) {
          if (((valid_mask >> b) & 1ULL) == 0ULL) {
            inout_logits[base + b] = kNegInfLogit;
          }
        }
      }
    }
    return local_allowed;
  };

  if (vocab_size < 65536) {
    return process_range(0, total_words);
  }

  std::atomic<int32_t> total_allowed{0};
  angelo_gpu_sim::parallel_for(
      total_words,
      [&](int32_t beg, int32_t end) {
        const int32_t cnt = process_range(beg, end);
        total_allowed.fetch_add(cnt, std::memory_order_relaxed);
      },
      256);
  return total_allowed.load(std::memory_order_relaxed);
}

/* ==================== JUPITER-09: POINTCLOUD RANSAC + 3D SPATIAL DBSCAN ==================== */

int32_t angelo_jupiter_pointcloud_segment(const float *points_xyz,
                                          int32_t num_points,
                                          float plane_dist_tol,
                                          float cluster_eps,
                                          int32_t min_cluster_pts,
                                          uint32_t seed,
                                          int32_t *out_labels,
                                          float out_ground_plane[4])
{
  if (!points_xyz || !out_labels || num_points < 0) {
    return -1;
  }
  if (out_ground_plane) {
    out_ground_plane[0] = 0.0f;
    out_ground_plane[1] = 0.0f;
    out_ground_plane[2] = 1.0f;
    out_ground_plane[3] = 0.0f;
  }
  if (num_points == 0) {
    return 0;
  }

  try {
  const float tol = (plane_dist_tol > 0.0f) ? plane_dist_tol : 0.05f;
  const float eps = (cluster_eps > 0.0f) ? cluster_eps : 0.15f;
  const int32_t min_pts = std::max<int32_t>(1, min_cluster_pts);

  for (int32_t i = 0; i < num_points; ++i) {
    out_labels[i] = -1;
  }

  /* Step 1: Deterministic Philox-4x32-10 RANSAC dominant plane fit. */
  bool has_plane = false;
  Vec3d best_n{0.0, 0.0, 1.0};
  double best_d = 0.0;
  int32_t best_inliers = 0;

  if (num_points >= 3) {
    const int32_t ransac_iters = (num_points < 64) ? 64 : 180;
    const int32_t eval_stride = std::max<int32_t>(1, num_points / 2048);

    struct PlaneCand {
      Vec3d n;
      double d;
      int32_t approx_inliers;
    };
    std::vector<PlaneCand> top_cands;
    top_cands.reserve(8);

    for (int32_t it = 0; it < ransac_iters; ++it) {
      uint32_t rnd[4];
      philox4x32_10(uint32_t(it), 0x517CC1B7u, seed, seed ^ 0xA5A55A5Au, rnd);
      const int32_t i0 = int32_t(rnd[0] % uint32_t(num_points));
      const int32_t i1 = int32_t(rnd[1] % uint32_t(num_points));
      const int32_t i2 = int32_t(rnd[2] % uint32_t(num_points));
      if (i0 == i1 || i1 == i2 || i2 == i0) {
        continue;
      }

      const Vec3d p0{double(points_xyz[size_t(i0) * 3u + 0u]),
                     double(points_xyz[size_t(i0) * 3u + 1u]),
                     double(points_xyz[size_t(i0) * 3u + 2u])};
      const Vec3d p1{double(points_xyz[size_t(i1) * 3u + 0u]),
                     double(points_xyz[size_t(i1) * 3u + 1u]),
                     double(points_xyz[size_t(i1) * 3u + 2u])};
      const Vec3d p2{double(points_xyz[size_t(i2) * 3u + 0u]),
                     double(points_xyz[size_t(i2) * 3u + 1u]),
                     double(points_xyz[size_t(i2) * 3u + 2u])};
      const Vec3d n_raw = cross3d(p1 - p0, p2 - p0);
      const double nl = len3d(n_raw);
      if (nl < 1e-7) {
        continue;
      }
      Vec3d n = n_raw * (1.0 / nl);
      if (n.z < -1e-6 || (std::fabs(n.z) <= 1e-6 && (n.y < -1e-6 || (std::fabs(n.y) <= 1e-6 && n.x < 0.0)))) {
        n = n * (-1.0);
      }
      const double d = -dot3d(n, p0);

      int32_t cnt = 0;
      for (int32_t k = 0; k < num_points; k += eval_stride) {
        const double dist = std::fabs(n.x * double(points_xyz[size_t(k) * 3u + 0u]) +
                                      n.y * double(points_xyz[size_t(k) * 3u + 1u]) +
                                      n.z * double(points_xyz[size_t(k) * 3u + 2u]) + d);
        if (dist <= double(tol)) {
          ++cnt;
        }
      }

      if (top_cands.size() < 6u) {
        top_cands.push_back({n, d, cnt});
      }
      else {
        size_t min_idx = 0;
        for (size_t c = 1u; c < top_cands.size(); ++c) {
          if (top_cands[c].approx_inliers < top_cands[min_idx].approx_inliers) {
            min_idx = c;
          }
        }
        if (cnt > top_cands[min_idx].approx_inliers) {
          top_cands[min_idx] = {n, d, cnt};
        }
      }
    }

    /* Exact full-cloud verification of top RANSAC plane candidates.
     * Prefer gravity-aligned horizontal ground planes (|n.z| >= 0.75) over vertical walls
     * whenever any horizontal candidate satisfies the minimum inlier threshold (P1-23). */
    const int32_t min_plane_inliers =
        std::max<int32_t>(3, std::min<int32_t>(min_pts, std::max<int32_t>(3, num_points / 10)));
    bool has_horiz_plane = false;
    Vec3d best_horiz_n{0.0, 0.0, 1.0};
    double best_horiz_d = 0.0;
    int32_t best_horiz_inliers = 0;
    double best_horiz_score = -1.0;

    double best_score = -1.0;
    for (const auto &cand : top_cands) {
      int32_t exact_cnt = 0;
      for (int32_t k = 0; k < num_points; ++k) {
        const double dist = std::fabs(cand.n.x * double(points_xyz[size_t(k) * 3u + 0u]) +
                                      cand.n.y * double(points_xyz[size_t(k) * 3u + 1u]) +
                                      cand.n.z * double(points_xyz[size_t(k) * 3u + 2u]) + cand.d);
        if (dist <= double(tol)) {
          ++exact_cnt;
        }
      }
      const double score = double(exact_cnt) * (1.0 + 0.03 * std::fabs(cand.n.z));
      if (std::fabs(cand.n.z) >= 0.75 && exact_cnt >= min_plane_inliers && score > best_horiz_score) {
        best_horiz_score = score;
        best_horiz_inliers = exact_cnt;
        best_horiz_n = cand.n;
        best_horiz_d = cand.d;
        has_horiz_plane = true;
      }
      if (score > best_score) {
        best_score = score;
        best_inliers = exact_cnt;
        best_n = cand.n;
        best_d = cand.d;
        has_plane = true;
      }
    }

    if (has_horiz_plane) {
      best_n = best_horiz_n;
      best_d = best_horiz_d;
      best_inliers = best_horiz_inliers;
      has_plane = true;
    }
    if (!has_plane || best_inliers < min_plane_inliers) {
      has_plane = false;
    }
  }

  /* Step 2: Least-squares PCA eigenvector refinement of the winning ground plane. */
  if (has_plane) {
    Vec3d mean{0.0, 0.0, 0.0};
    int32_t cnt = 0;
    for (int32_t k = 0; k < num_points; ++k) {
      const Vec3d p{double(points_xyz[size_t(k) * 3u + 0u]),
                    double(points_xyz[size_t(k) * 3u + 1u]),
                    double(points_xyz[size_t(k) * 3u + 2u])};
      if (std::fabs(dot3d(best_n, p) + best_d) <= double(tol)) {
        mean = mean + p;
        ++cnt;
      }
    }
    if (cnt >= 3) {
      mean = mean * (1.0 / double(cnt));
      double cov[3][3] = {{0, 0, 0}, {0, 0, 0}, {0, 0, 0}};
      for (int32_t k = 0; k < num_points; ++k) {
        const Vec3d p{double(points_xyz[size_t(k) * 3u + 0u]),
                      double(points_xyz[size_t(k) * 3u + 1u]),
                      double(points_xyz[size_t(k) * 3u + 2u])};
        if (std::fabs(dot3d(best_n, p) + best_d) <= double(tol)) {
          const Vec3d r = p - mean;
          cov[0][0] += r.x * r.x;
          cov[0][1] += r.x * r.y;
          cov[0][2] += r.x * r.z;
          cov[1][1] += r.y * r.y;
          cov[1][2] += r.y * r.z;
          cov[2][2] += r.z * r.z;
        }
      }
      cov[1][0] = cov[0][1];
      cov[2][0] = cov[0][2];
      cov[2][1] = cov[1][2];

      Vec3d ref_n = smallest_eigenvector_sym3(cov);
      if (ref_n.z < -1e-6 ||
          (std::fabs(ref_n.z) <= 1e-6 &&
           (ref_n.y < -1e-6 || (std::fabs(ref_n.y) <= 1e-6 && ref_n.x < 0.0))))
      {
        ref_n = ref_n * (-1.0);
      }
      const double ref_d = -dot3d(ref_n, mean);
      int32_t ref_cnt = 0;
      for (int32_t k = 0; k < num_points; ++k) {
        const double dist = std::fabs(ref_n.x * double(points_xyz[size_t(k) * 3u + 0u]) +
                                      ref_n.y * double(points_xyz[size_t(k) * 3u + 1u]) +
                                      ref_n.z * double(points_xyz[size_t(k) * 3u + 2u]) + ref_d);
        if (dist <= double(tol)) {
          ++ref_cnt;
        }
      }
      if (ref_cnt >= best_inliers) {
        best_n = ref_n;
        best_d = ref_d;
      }
    }

    if (out_ground_plane) {
      out_ground_plane[0] = float(best_n.x);
      out_ground_plane[1] = float(best_n.y);
      out_ground_plane[2] = float(best_n.z);
      out_ground_plane[3] = float(best_d);
    }

    for (int32_t k = 0; k < num_points; ++k) {
      const double dist = std::fabs(best_n.x * double(points_xyz[size_t(k) * 3u + 0u]) +
                                    best_n.y * double(points_xyz[size_t(k) * 3u + 1u]) +
                                    best_n.z * double(points_xyz[size_t(k) * 3u + 2u]) + best_d);
      if (dist <= double(tol)) {
        out_labels[k] = -2;
      }
    }
  }

  /* Step 3: 3D spatial hash-grid (cell = cluster_eps) connected-component clustering.
   * Quantize relative to a local origin in FP64 with range checks into 64-bit GridCellKey (P0-04)
   * and swap-pop visited bucket entries so dense cells remain strictly O(N) amortized (P1-24). */
  const double inv_eps_d = 1.0 / std::max(double(eps), 1e-6);
  const double eps2_d = double(eps) * double(eps);
  std::unordered_map<GridCellKey, std::vector<int32_t>, GridCellKeyHash> grid;
  std::vector<int32_t> non_ground;
  non_ground.reserve(size_t(num_points));

  bool has_origin = false;
  double ox = 0.0, oy = 0.0, oz = 0.0;
  auto to_grid_key = [&](double px, double py, double pz, GridCellKey &out_k) -> bool {
    const double qx = std::floor((px - ox) * inv_eps_d);
    const double qy = std::floor((py - oy) * inv_eps_d);
    const double qz = std::floor((pz - oz) * inv_eps_d);
    constexpr double kMaxCoord = 1e15;
    if (!std::isfinite(qx) || !std::isfinite(qy) || !std::isfinite(qz) ||
        std::fabs(qx) > kMaxCoord || std::fabs(qy) > kMaxCoord || std::fabs(qz) > kMaxCoord)
    {
      return false;
    }
    out_k = {int64_t(qx), int64_t(qy), int64_t(qz)};
    return true;
  };

  for (int32_t i = 0; i < num_points; ++i) {
    if (out_labels[i] == -2) {
      continue;
    }
    const float px = points_xyz[size_t(i) * 3u + 0u];
    const float py = points_xyz[size_t(i) * 3u + 1u];
    const float pz = points_xyz[size_t(i) * 3u + 2u];
    if (!std::isfinite(px) || !std::isfinite(py) || !std::isfinite(pz)) {
      continue;
    }
    if (!has_origin) {
      ox = double(px);
      oy = double(py);
      oz = double(pz);
      has_origin = true;
    }
    GridCellKey key{};
    if (!to_grid_key(double(px), double(py), double(pz), key)) {
      continue;
    }
    grid[key].push_back(i);
    non_ground.push_back(i);
  }

  std::vector<uint8_t> visited(size_t(num_points), 0u);
  std::vector<std::pair<int32_t, std::vector<int32_t>>> clusters;
  std::vector<int32_t> bfs_q;
  bfs_q.reserve(256);

  for (int32_t seed_pt : non_ground) {
    if (visited[size_t(seed_pt)]) {
      continue;
    }
    visited[size_t(seed_pt)] = 1u;
    bfs_q.clear();
    bfs_q.push_back(seed_pt);
    int32_t min_pt_idx = seed_pt;

    size_t head = 0;
    while (head < bfs_q.size()) {
      const int32_t cur = bfs_q[head++];
      const double cx = double(points_xyz[size_t(cur) * 3u + 0u]);
      const double cy = double(points_xyz[size_t(cur) * 3u + 1u]);
      const double cz = double(points_xyz[size_t(cur) * 3u + 2u]);
      GridCellKey gkey{};
      if (!to_grid_key(cx, cy, cz, gkey)) {
        continue;
      }

      for (int64_t dx = -1; dx <= 1; ++dx) {
        for (int64_t dy = -1; dy <= 1; ++dy) {
          for (int64_t dz = -1; dz <= 1; ++dz) {
            auto it = grid.find(GridCellKey{gkey.x + dx, gkey.y + dy, gkey.z + dz});
            if (it == grid.end()) {
              continue;
            }
            auto &bucket = it->second;
            size_t bi = 0;
            while (bi < bucket.size()) {
              const int32_t nb = bucket[bi];
              if (visited[size_t(nb)]) {
                bucket[bi] = bucket.back();
                bucket.pop_back();
                continue;
              }
              const double rx = double(points_xyz[size_t(nb) * 3u + 0u]) - cx;
              const double ry = double(points_xyz[size_t(nb) * 3u + 1u]) - cy;
              const double rz = double(points_xyz[size_t(nb) * 3u + 2u]) - cz;
              if (rx * rx + ry * ry + rz * rz <= eps2_d) {
                visited[size_t(nb)] = 1u;
                bfs_q.push_back(nb);
                if (nb < min_pt_idx) {
                  min_pt_idx = nb;
                }
                bucket[bi] = bucket.back();
                bucket.pop_back();
                continue;
              }
              ++bi;
            }
          }
        }
      }
    }

    if (int32_t(bfs_q.size()) >= min_pts) {
      clusters.emplace_back(min_pt_idx, bfs_q);
    }
  }

  /* Deterministic cluster ordering: size descending, tie-breaking by minimum point index ascending. */
  std::sort(clusters.begin(),
            clusters.end(),
            [](const std::pair<int32_t, std::vector<int32_t>> &a,
               const std::pair<int32_t, std::vector<int32_t>> &b) {
              if (a.second.size() != b.second.size()) {
                return a.second.size() > b.second.size();
              }
              return a.first < b.first;
            });

  for (int32_t cid = 0; cid < int32_t(clusters.size()); ++cid) {
    for (int32_t idx : clusters[size_t(cid)].second) {
      out_labels[idx] = cid;
    }
  }
  return int32_t(clusters.size());
  }
  catch (...) {
    return -99;
  }
}

}  // extern "C"
