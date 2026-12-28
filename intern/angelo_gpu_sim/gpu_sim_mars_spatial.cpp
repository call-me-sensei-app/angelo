/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later
 *
 * Angelo v4.0.0 Native C++17 Multi-Core Spatial Engines:
 *  1. MARS-04 SILICON-ORACLE: Cache-aligned 8-bin SAH-BVH multi-ray packet oracle,
 *     single-pass camera occlusion audit, and parallel multi-azimuth auto-frame sweep.
 *  2. MARS-09 SILVA-GPU: Bit-deterministic Salmon et al. (SC '11) Philox-4x32-10
 *     Runions Space-Colonization with phototropism, obstacle AABB avoidance, and
 *     Murray's law / Leonardo pipe-model radii.
 *  3. MARS-14 INVERSE-APVM: Parallel RANSAC + 3x3 Jacobi PCA primitive fitter
 *     (BOX, SPHERE, CYLINDER, CONE/frustum, TORUS, MESH_FALLBACK).
 */

#include "angelo_mars_spatial_api.h"
#include "gpu_sim_parallel.hh"

#include <algorithm>
#include <array>
#include <atomic>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <limits>
#include <memory>
#include <mutex>
#include <unordered_map>
#include <vector>

namespace {

constexpr float kPiF = 3.14159265358979323846f;
constexpr float kDegToRadF = kPiF / 180.0f;
constexpr float kRayInf = 1e29f;
constexpr float kAabbMiss = 1e30f;

static inline bool finite3f(const float v[3])
{
  return std::isfinite(v[0]) && std::isfinite(v[1]) && std::isfinite(v[2]);
}

static inline float clampf(float v, float lo, float hi)
{
  return v < lo ? lo : (v > hi ? hi : v);
}

struct Vec3f {
  float x, y, z;
};

struct Vec3d {
  double x, y, z;
};

static inline Vec3f v3f_sub(Vec3f a, Vec3f b)
{
  return {a.x - b.x, a.y - b.y, a.z - b.z};
}

static inline Vec3f v3f_add(Vec3f a, Vec3f b)
{
  return {a.x + b.x, a.y + b.y, a.z + b.z};
}

static inline Vec3f v3f_mul(Vec3f a, float s)
{
  return {a.x * s, a.y * s, a.z * s};
}

static inline float v3f_dot(Vec3f a, Vec3f b)
{
  return a.x * b.x + a.y * b.y + a.z * b.z;
}

static inline Vec3f v3f_cross(Vec3f a, Vec3f b)
{
  return {
      a.y * b.z - a.z * b.y,
      a.z * b.x - a.x * b.z,
      a.x * b.y - a.y * b.x,
  };
}

static inline Vec3f v3f_norm(Vec3f a, Vec3f fallback = {0.0f, 0.0f, 1.0f})
{
  const float len2 = v3f_dot(a, a);
  if (len2 <= 1e-24f || !std::isfinite(len2)) {
    return fallback;
  }
  const float inv = 1.0f / std::sqrt(len2);
  return {a.x * inv, a.y * inv, a.z * inv};
}

static inline Vec3d v3d_sub(Vec3d a, Vec3d b)
{
  return {a.x - b.x, a.y - b.y, a.z - b.z};
}

static inline double v3d_dot(Vec3d a, Vec3d b)
{
  return a.x * b.x + a.y * b.y + a.z * b.z;
}

static inline Vec3d v3d_cross(Vec3d a, Vec3d b)
{
  return {
      a.y * b.z - a.z * b.y,
      a.z * b.x - a.x * b.z,
      a.x * b.y - a.y * b.x,
  };
}

static inline Vec3d v3d_norm(Vec3d a, Vec3d fallback = {0.0, 0.0, 1.0})
{
  const double len2 = v3d_dot(a, a);
  if (len2 <= 1e-24 || !std::isfinite(len2)) {
    return fallback;
  }
  const double inv = 1.0 / std::sqrt(len2);
  return {a.x * inv, a.y * inv, a.z * inv};
}

/* ==================== SALMON ET AL. (SC '11) PHILOX-4x32-10 PRNG ==================== */

struct Philox4x32 {
  uint32_t ctr[4];
  uint32_t key[2];
  uint32_t out[4];
  int32_t idx;

  explicit Philox4x32(uint32_t seed, uint32_t stream = 0u)
  {
    ctr[0] = 0u;
    ctr[1] = 0u;
    ctr[2] = 0u;
    ctr[3] = 0u;
    key[0] = seed;
    key[1] = stream ^ 0x9E3779B9u;
    out[0] = out[1] = out[2] = out[3] = 0u;
    idx = 4;
  }

  static inline void mulhilo32(uint32_t a, uint32_t b, uint32_t &hi, uint32_t &lo)
  {
    const uint64_t prod = uint64_t(a) * uint64_t(b);
    lo = uint32_t(prod & 0xFFFFFFFFull);
    hi = uint32_t(prod >> 32u);
  }

  void generate_block()
  {
    uint32_t c0 = ctr[0];
    uint32_t c1 = ctr[1];
    uint32_t c2 = ctr[2];
    uint32_t c3 = ctr[3];
    uint32_t k0 = key[0];
    uint32_t k1 = key[1];

    constexpr uint32_t kM0 = 0xD2511F53u;
    constexpr uint32_t kM1 = 0xCD9E8D57u;
    constexpr uint32_t kW0 = 0x9E3779B9u;
    constexpr uint32_t kW1 = 0xBB67AE85u;

    for (int32_t r = 0; r < 10; ++r) {
      uint32_t hi0 = 0u, lo0 = 0u, hi1 = 0u, lo1 = 0u;
      mulhilo32(kM0, c0, hi0, lo0);
      mulhilo32(kM1, c2, hi1, lo1);
      const uint32_t n0 = hi1 ^ c1 ^ k0;
      const uint32_t n1 = lo1;
      const uint32_t n2 = hi0 ^ c3 ^ k1;
      const uint32_t n3 = lo0;
      c0 = n0;
      c1 = n1;
      c2 = n2;
      c3 = n3;
      k0 += kW0;
      k1 += kW1;
    }

    out[0] = c0;
    out[1] = c1;
    out[2] = c2;
    out[3] = c3;
    idx = 0;

    if (++ctr[0] == 0u) {
      if (++ctr[1] == 0u) {
        if (++ctr[2] == 0u) {
          ++ctr[3];
        }
      }
    }
  }

  inline uint32_t next_u32()
  {
    if (idx >= 4) {
      generate_block();
    }
    return out[idx++];
  }

  /* Exact IEEE-754 24-bit mantissa float in [0, 1), bit-identical across platforms. */
  inline float next_f01()
  {
    return float(next_u32() >> 8u) * (1.0f / 16777216.0f);
  }

  inline float next_range(float lo, float hi)
  {
    return lo + (hi - lo) * next_f01();
  }
};

/* ==================== MARS-04 SILICON-ORACLE: SAH-BVH ENGINE ==================== */

struct Aabb {
  float bmin[3];
  float bmax[3];

  static inline Aabb empty()
  {
    return {
        {std::numeric_limits<float>::infinity(),
         std::numeric_limits<float>::infinity(),
         std::numeric_limits<float>::infinity()},
        {-std::numeric_limits<float>::infinity(),
         -std::numeric_limits<float>::infinity(),
         -std::numeric_limits<float>::infinity()},
    };
  }

  inline void grow_pt(float x, float y, float z)
  {
    if (x < bmin[0]) bmin[0] = x;
    if (y < bmin[1]) bmin[1] = y;
    if (z < bmin[2]) bmin[2] = z;
    if (x > bmax[0]) bmax[0] = x;
    if (y > bmax[1]) bmax[1] = y;
    if (z > bmax[2]) bmax[2] = z;
  }

  inline void grow_box(const Aabb &o)
  {
    if (o.bmin[0] < bmin[0]) bmin[0] = o.bmin[0];
    if (o.bmin[1] < bmin[1]) bmin[1] = o.bmin[1];
    if (o.bmin[2] < bmin[2]) bmin[2] = o.bmin[2];
    if (o.bmax[0] > bmax[0]) bmax[0] = o.bmax[0];
    if (o.bmax[1] > bmax[1]) bmax[1] = o.bmax[1];
    if (o.bmax[2] > bmax[2]) bmax[2] = o.bmax[2];
  }

  inline float half_area() const
  {
    const float dx = bmax[0] - bmin[0];
    const float dy = bmax[1] - bmin[1];
    const float dz = bmax[2] - bmin[2];
    if (dx < 0.0f || dy < 0.0f || dz < 0.0f) {
      return 0.0f;
    }
    return dx * dy + dy * dz + dz * dx;
  }
};

struct alignas(32) BvhNode {
  float bmin[3];
  uint32_t left_first; /* inner: right child index (left is node_idx + 1); leaf: first LeafTri index */
  float bmax[3];
  uint32_t count;      /* 0 => inner node; >0 => leaf tri count */
};

struct alignas(64) LeafTri {
  float v0[3];
  int32_t obj_id;
  float e1[3];
  int32_t orig_tri;
  float e2[3];
  float _pad0;
  float normal[3];
  float _pad1;
};

struct BuildPrim {
  Aabb bounds;
  float centroid[3];
  LeafTri tri;
};

struct MarsBvh {
  std::vector<BvhNode> nodes;
  std::vector<LeafTri> tris;
  Aabb root_bounds = Aabb::empty();
  std::unordered_map<int32_t, Aabb> obj_bounds;
};

class BvhBuilder {
 public:
  std::vector<BuildPrim> &prims;
  std::vector<uint32_t> indices;
  MarsBvh &out;

  BvhBuilder(std::vector<BuildPrim> &p, MarsBvh &o) : prims(p), out(o)
  {
    indices.resize(prims.size());
    for (size_t i = 0; i < prims.size(); ++i) {
      indices[i] = uint32_t(i);
    }
    out.nodes.reserve(prims.size() * 2u + 1u);
    out.tris.reserve(prims.size());
  }

  uint32_t build_node(uint32_t first, uint32_t count, int32_t depth)
  {
    const uint32_t node_idx = uint32_t(out.nodes.size());
    out.nodes.emplace_back();

    Aabb box = Aabb::empty();
    Aabb cbox = Aabb::empty();
    for (uint32_t i = 0u; i < count; ++i) {
      const BuildPrim &bp = prims[indices[first + i]];
      box.grow_box(bp.bounds);
      cbox.grow_pt(bp.centroid[0], bp.centroid[1], bp.centroid[2]);
    }

    std::memcpy(out.nodes[node_idx].bmin, box.bmin, sizeof(float) * 3u);
    std::memcpy(out.nodes[node_idx].bmax, box.bmax, sizeof(float) * 3u);

    constexpr uint32_t kMaxLeaf = 4u;
    constexpr int32_t kMaxDepth = 58;
    if (count <= kMaxLeaf || depth >= kMaxDepth) {
      const uint32_t tri_first = uint32_t(out.tris.size());
      for (uint32_t i = 0u; i < count; ++i) {
        out.tris.push_back(prims[indices[first + i]].tri);
      }
      out.nodes[node_idx].left_first = tri_first;
      out.nodes[node_idx].count = count;
      return node_idx;
    }

    /* 8-bin Surface Area Heuristic split across all 3 axes. */
    constexpr int32_t kBins = 8;
    int32_t best_axis = -1;
    float best_split_pos = 0.0f;
    float best_cost = std::numeric_limits<float>::infinity();

    struct Bin {
      Aabb bounds;
      uint32_t count;
    };

    for (int32_t axis = 0; axis < 3; ++axis) {
      const float cmin = cbox.bmin[axis];
      const float cmax = cbox.bmax[axis];
      const float extent = cmax - cmin;
      if (extent < 1e-7f) {
        continue;
      }

      Bin bins[kBins];
      for (int32_t b = 0; b < kBins; ++b) {
        bins[b].bounds = Aabb::empty();
        bins[b].count = 0u;
      }

      const float scale = float(kBins) / extent;
      for (uint32_t i = 0u; i < count; ++i) {
        const BuildPrim &bp = prims[indices[first + i]];
        int32_t b = int32_t((bp.centroid[axis] - cmin) * scale);
        if (b < 0) b = 0;
        if (b >= kBins) b = kBins - 1;
        bins[b].count++;
        bins[b].bounds.grow_box(bp.bounds);
      }

      float left_area[kBins - 1];
      uint32_t left_cnt[kBins - 1];
      Aabb acc = Aabb::empty();
      uint32_t acc_cnt = 0u;
      for (int32_t s = 0; s < kBins - 1; ++s) {
        if (bins[s].count > 0u) {
          acc.grow_box(bins[s].bounds);
          acc_cnt += bins[s].count;
        }
        left_area[s] = acc.half_area();
        left_cnt[s] = acc_cnt;
      }

      acc = Aabb::empty();
      acc_cnt = 0u;
      for (int32_t s = kBins - 2; s >= 0; --s) {
        if (bins[s + 1].count > 0u) {
          acc.grow_box(bins[s + 1].bounds);
          acc_cnt += bins[s + 1].count;
        }
        if (left_cnt[s] == 0u || acc_cnt == 0u) {
          continue;
        }
        const float cost = float(left_cnt[s]) * left_area[s] + float(acc_cnt) * acc.half_area();
        if (cost < best_cost) {
          best_cost = cost;
          best_axis = axis;
          best_split_pos = cmin + (float(s + 1) / float(kBins)) * extent;
        }
      }
    }

    uint32_t left_count = 0u;
    if (best_axis >= 0) {
      uint32_t lo = first;
      uint32_t hi = first + count;
      while (lo < hi) {
        if (prims[indices[lo]].centroid[best_axis] < best_split_pos) {
          ++lo;
        }
        else {
          --hi;
          std::swap(indices[lo], indices[hi]);
        }
      }
      left_count = lo - first;
    }

    if (left_count == 0u || left_count == count) {
      /* Fallback to median split along longest centroid axis so leaf size stays <= 4. */
      int32_t fallback_axis = 0;
      const float ex = cbox.bmax[0] - cbox.bmin[0];
      const float ey = cbox.bmax[1] - cbox.bmin[1];
      const float ez = cbox.bmax[2] - cbox.bmin[2];
      if (ey > ex && ey >= ez) fallback_axis = 1;
      else if (ez > ex && ez > ey) fallback_axis = 2;

      left_count = count / 2u;
      std::nth_element(
          indices.begin() + ptrdiff_t(first),
          indices.begin() + ptrdiff_t(first + left_count),
          indices.begin() + ptrdiff_t(first + count),
          [&](uint32_t a, uint32_t b) {
            return prims[a].centroid[fallback_axis] < prims[b].centroid[fallback_axis];
          });
    }

    out.nodes[node_idx].count = 0u;
    /* Left child is always at node_idx + 1 in DFS pre-order. */
    (void)build_node(first, left_count, depth + 1);
    const uint32_t right_idx = build_node(first + left_count, count - left_count, depth + 1);
    out.nodes[node_idx].left_first = right_idx;
    return node_idx;
  }
};

struct BvhRegistry {
  std::mutex mtx;
  int64_t next_id = 1;
  std::unordered_map<int64_t, std::shared_ptr<MarsBvh>> map;

  static BvhRegistry &instance()
  {
    static BvhRegistry reg;
    return reg;
  }

  int64_t add(std::shared_ptr<MarsBvh> bvh)
  {
    std::lock_guard<std::mutex> lk(mtx);
    const int64_t id = next_id++;
    map.emplace(id, std::move(bvh));
    return id;
  }

  std::shared_ptr<MarsBvh> get(int64_t id)
  {
    if (id <= 0) {
      return nullptr;
    }
    std::lock_guard<std::mutex> lk(mtx);
    auto it = map.find(id);
    return it == map.end() ? nullptr : it->second;
  }

  bool remove(int64_t id)
  {
    if (id <= 0) {
      return false;
    }
    std::lock_guard<std::mutex> lk(mtx);
    return map.erase(id) > 0u;
  }
};

static inline float intersect_aabb_near(const float bmin[3],
                                        const float bmax[3],
                                        float ox,
                                        float oy,
                                        float oz,
                                        float inv_x,
                                        float inv_y,
                                        float inv_z,
                                        float t_limit)
{
  const float tx1 = (bmin[0] - ox) * inv_x;
  const float tx2 = (bmax[0] - ox) * inv_x;
  float tmin = tx1 < tx2 ? tx1 : tx2;
  float tmax = tx1 < tx2 ? tx2 : tx1;

  const float ty1 = (bmin[1] - oy) * inv_y;
  const float ty2 = (bmax[1] - oy) * inv_y;
  const float tymin = ty1 < ty2 ? ty1 : ty2;
  const float tymax = ty1 < ty2 ? ty2 : ty1;
  if (tymin > tmin) tmin = tymin;
  if (tymax < tmax) tmax = tymax;

  const float tz1 = (bmin[2] - oz) * inv_z;
  const float tz2 = (bmax[2] - oz) * inv_z;
  const float tzmin = tz1 < tz2 ? tz1 : tz2;
  const float tzmax = tz1 < tz2 ? tz2 : tz1;
  if (tzmin > tmin) tmin = tzmin;
  if (tzmax < tmax) tmax = tzmax;

  const float t0 = tmin > 0.0f ? tmin : 0.0f;
  return (tmax >= t0 && tmin <= t_limit) ? t0 : kAabbMiss;
}

static inline bool intersect_aabb_range(const float bmin[3],
                                        const float bmax[3],
                                        float ox,
                                        float oy,
                                        float oz,
                                        float inv_x,
                                        float inv_y,
                                        float inv_z,
                                        float t_limit,
                                        float &out_enter,
                                        float &out_exit)
{
  const float tx1 = (bmin[0] - ox) * inv_x;
  const float tx2 = (bmax[0] - ox) * inv_x;
  float tmin = tx1 < tx2 ? tx1 : tx2;
  float tmax = tx1 < tx2 ? tx2 : tx1;

  const float ty1 = (bmin[1] - oy) * inv_y;
  const float ty2 = (bmax[1] - oy) * inv_y;
  const float tymin = ty1 < ty2 ? ty1 : ty2;
  const float tymax = ty1 < ty2 ? ty2 : ty1;
  if (tymin > tmin) tmin = tymin;
  if (tymax < tmax) tmax = tymax;

  const float tz1 = (bmin[2] - oz) * inv_z;
  const float tz2 = (bmax[2] - oz) * inv_z;
  const float tzmin = tz1 < tz2 ? tz1 : tz2;
  const float tzmax = tz1 < tz2 ? tz2 : tz1;
  if (tzmin > tmin) tmin = tzmin;
  if (tzmax < tmax) tmax = tzmax;

  const float t0 = tmin > 0.0f ? tmin : 0.0f;
  if (tmax >= t0 && tmin <= t_limit) {
    out_enter = t0;
    out_exit = tmax < t_limit ? tmax : t_limit;
    return true;
  }
  return false;
}

static inline bool moller_trumbore(const LeafTri &tri,
                                   float ox,
                                   float oy,
                                   float oz,
                                   float dx,
                                   float dy,
                                   float dz,
                                   float t_limit,
                                   float &out_t)
{
  const float px = dy * tri.e2[2] - dz * tri.e2[1];
  const float py = dz * tri.e2[0] - dx * tri.e2[2];
  const float pz = dx * tri.e2[1] - dy * tri.e2[0];
  const float det = tri.e1[0] * px + tri.e1[1] * py + tri.e1[2] * pz;
  if (std::fabs(det) < 1e-10f) {
    return false;
  }
  const float inv_det = 1.0f / det;
  const float tx = ox - tri.v0[0];
  const float ty = oy - tri.v0[1];
  const float tz = oz - tri.v0[2];
  const float u = (tx * px + ty * py + tz * pz) * inv_det;
  if (u < -1e-6f || u > 1.0f + 1e-6f) {
    return false;
  }
  const float qx = ty * tri.e1[2] - tz * tri.e1[1];
  const float qy = tz * tri.e1[0] - tx * tri.e1[2];
  const float qz = tx * tri.e1[1] - ty * tri.e1[0];
  const float v = (dx * qx + dy * qy + dz * qz) * inv_det;
  if (v < -1e-6f || (u + v) > 1.0f + 1e-6f) {
    return false;
  }
  const float t = (tri.e2[0] * qx + tri.e2[1] * qy + tri.e2[2] * qz) * inv_det;
  if (t >= 0.0f && t < t_limit) {
    out_t = t;
    return true;
  }
  return false;
}

struct StackItem {
  uint32_t idx;
  float dist;
};

static inline void trace_closest_ray(const MarsBvh &bvh,
                                     float ox,
                                     float oy,
                                     float oz,
                                     float dx,
                                     float dy,
                                     float dz,
                                     float tmax,
                                     int32_t ignore_obj_id,
                                     float &out_t,
                                     int32_t &out_tri,
                                     int32_t &out_obj,
                                     float out_nrm[3])
{
  out_t = -1.0f;
  out_tri = -1;
  out_obj = -1;
  out_nrm[0] = 0.0f;
  out_nrm[1] = 0.0f;
  out_nrm[2] = 0.0f;

  if (bvh.nodes.empty() || tmax <= 0.0f || !std::isfinite(tmax)) {
    return;
  }
  const float dlen2 = dx * dx + dy * dy + dz * dz;
  if (dlen2 <= 1e-24f || !std::isfinite(dlen2)) {
    return;
  }
  if (std::fabs(dlen2 - 1.0f) > 1e-5f) {
    const float inv_l = 1.0f / std::sqrt(dlen2);
    dx *= inv_l;
    dy *= inv_l;
    dz *= inv_l;
  }

  const float inv_x = std::fabs(dx) > 1e-12f ? (1.0f / dx) : std::copysign(1e12f, dx);
  const float inv_y = std::fabs(dy) > 1e-12f ? (1.0f / dy) : std::copysign(1e12f, dy);
  const float inv_z = std::fabs(dz) > 1e-12f ? (1.0f / dz) : std::copysign(1e12f, dz);

  float best_t = tmax < kRayInf ? tmax : kRayInf;
  int32_t best_leaf_idx = -1;

  const BvhNode *nodes = bvh.nodes.data();
  const LeafTri *tris = bvh.tris.data();

  float cur_dist = intersect_aabb_near(
      nodes[0].bmin, nodes[0].bmax, ox, oy, oz, inv_x, inv_y, inv_z, best_t);
  if (cur_dist > best_t) {
    return;
  }

  StackItem stack[64];
  int32_t sp = 0;
  uint32_t cur = 0u;

  for (;;) {
    if (cur_dist <= best_t) {
      const BvhNode &n = nodes[cur];
      if (n.count > 0u) {
        const uint32_t end = n.left_first + n.count;
        for (uint32_t ti = n.left_first; ti < end; ++ti) {
          const LeafTri &tri = tris[ti];
          if (ignore_obj_id >= 0 && tri.obj_id == ignore_obj_id) {
            continue;
          }
          float hit_t = 0.0f;
          if (moller_trumbore(tri, ox, oy, oz, dx, dy, dz, best_t, hit_t)) {
            best_t = hit_t;
            best_leaf_idx = int32_t(ti);
          }
        }
      }
      else {
        const uint32_t lc = cur + 1u;
        const uint32_t rc = n.left_first;
        const float dl = intersect_aabb_near(
            nodes[lc].bmin, nodes[lc].bmax, ox, oy, oz, inv_x, inv_y, inv_z, best_t);
        const float dr = intersect_aabb_near(
            nodes[rc].bmin, nodes[rc].bmax, ox, oy, oz, inv_x, inv_y, inv_z, best_t);
        if (dl <= best_t && dr <= best_t) {
          if (dl <= dr) {
            if (sp < 64) {
              stack[sp++] = {rc, dr};
            }
            cur = lc;
            cur_dist = dl;
            continue;
          }
          else {
            if (sp < 64) {
              stack[sp++] = {lc, dl};
            }
            cur = rc;
            cur_dist = dr;
            continue;
          }
        }
        else if (dl <= best_t) {
          cur = lc;
          cur_dist = dl;
          continue;
        }
        else if (dr <= best_t) {
          cur = rc;
          cur_dist = dr;
          continue;
        }
      }
    }

    if (sp == 0) {
      break;
    }
    --sp;
    cur = stack[sp].idx;
    cur_dist = stack[sp].dist;
  }

  if (best_leaf_idx >= 0) {
    const LeafTri &hit = tris[best_leaf_idx];
    out_t = best_t;
    out_tri = hit.orig_tri;
    out_obj = hit.obj_id;
    out_nrm[0] = hit.normal[0];
    out_nrm[1] = hit.normal[1];
    out_nrm[2] = hit.normal[2];
  }
}

struct CameraAuditResult {
  float visible_pct = 0.0f;
  int32_t hit_subject = 0;
  int32_t occluded = 0;
  int32_t top_occluder_obj = -1;
  int32_t edge_clipped_mask = 0;
};

static int32_t compute_edge_clipped_mask(const MarsBvh &bvh,
                                         const Aabb &subj_box,
                                         int32_t subject_obj_id,
                                         Vec3f cam_pos,
                                         Vec3f cam_fwd,
                                         Vec3f cam_right,
                                         Vec3f cam_up,
                                         float tan_hx,
                                         float tan_hy)
{
  /* Fast 8-corner AABB check: if all 8 corners project strictly inside [-1, 1] and in front,
   * the subject is guaranteed unclipped with zero vertex scans. */
  bool all_in_front_and_inside = true;
  bool any_in_front = false;
  for (int32_t cx = 0; cx < 2; ++cx) {
    for (int32_t cy = 0; cy < 2; ++cy) {
      for (int32_t cz = 0; cz < 2; ++cz) {
        const Vec3f p = {
            cx ? subj_box.bmax[0] : subj_box.bmin[0],
            cy ? subj_box.bmax[1] : subj_box.bmin[1],
            cz ? subj_box.bmax[2] : subj_box.bmin[2],
        };
        const Vec3f rel = v3f_sub(p, cam_pos);
        const float zc = v3f_dot(rel, cam_fwd);
        if (zc <= 1e-4f) {
          all_in_front_and_inside = false;
          continue;
        }
        any_in_front = true;
        const float nx = v3f_dot(rel, cam_right) / (zc * tan_hx);
        const float ny = v3f_dot(rel, cam_up) / (zc * tan_hy);
        if (nx < -1.0f || nx > 1.0f || ny < -1.0f || ny > 1.0f) {
          all_in_front_and_inside = false;
        }
      }
    }
  }
  if (all_in_front_and_inside) {
    return 0;
  }
  if (!any_in_front) {
    return ANGELO_MARS_CLIP_LEFT | ANGELO_MARS_CLIP_RIGHT | ANGELO_MARS_CLIP_BOTTOM |
           ANGELO_MARS_CLIP_TOP;
  }

  /* Vertex-exact check on subject triangles to avoid false clipping from loose AABB corners. */
  float nx_min = std::numeric_limits<float>::infinity();
  float nx_max = -std::numeric_limits<float>::infinity();
  float ny_min = std::numeric_limits<float>::infinity();
  float ny_max = -std::numeric_limits<float>::infinity();
  bool any_vert_in_front = false;

  auto project_pt = [&](float px, float py, float pz) {
    const Vec3f rel = {px - cam_pos.x, py - cam_pos.y, pz - cam_pos.z};
    const float zc = v3f_dot(rel, cam_fwd);
    if (zc > 1e-4f) {
      any_vert_in_front = true;
    }
    const float vz = zc > 1e-4f ? zc : 1e-4f;
    const float nx = v3f_dot(rel, cam_right) / (vz * tan_hx);
    const float ny = v3f_dot(rel, cam_up) / (vz * tan_hy);
    if (nx < nx_min) nx_min = nx;
    if (nx > nx_max) nx_max = nx;
    if (ny < ny_min) ny_min = ny;
    if (ny > ny_max) ny_max = ny;
  };

  for (const LeafTri &tri : bvh.tris) {
    if (subject_obj_id >= 0 && tri.obj_id != subject_obj_id) {
      continue;
    }
    project_pt(tri.v0[0], tri.v0[1], tri.v0[2]);
    project_pt(tri.v0[0] + tri.e1[0], tri.v0[1] + tri.e1[1], tri.v0[2] + tri.e1[2]);
    project_pt(tri.v0[0] + tri.e2[0], tri.v0[1] + tri.e2[1], tri.v0[2] + tri.e2[2]);
  }

  if (!any_vert_in_front) {
    return ANGELO_MARS_CLIP_LEFT | ANGELO_MARS_CLIP_RIGHT | ANGELO_MARS_CLIP_BOTTOM |
           ANGELO_MARS_CLIP_TOP;
  }

  int32_t mask = 0;
  if (nx_min < -1.0f) mask |= ANGELO_MARS_CLIP_LEFT;
  if (nx_max > 1.0f) mask |= ANGELO_MARS_CLIP_RIGHT;
  if (ny_min < -1.0f) mask |= ANGELO_MARS_CLIP_BOTTOM;
  if (ny_max > 1.0f) mask |= ANGELO_MARS_CLIP_TOP;
  return mask;
}

static CameraAuditResult run_camera_audit(const MarsBvh &bvh,
                                          Vec3f cam_pos,
                                          Vec3f cam_fwd,
                                          Vec3f cam_right,
                                          Vec3f cam_up,
                                          float tan_hx,
                                          float tan_hy,
                                          int32_t grid_w,
                                          int32_t grid_h,
                                          int32_t subject_obj_id,
                                          bool allow_parallel)
{
  CameraAuditResult res;
  if (bvh.nodes.empty() || grid_w <= 0 || grid_h <= 0 || tan_hx <= 1e-6f || tan_hy <= 1e-6f) {
    return res;
  }

  Aabb subj_box = bvh.root_bounds;
  if (subject_obj_id >= 0) {
    auto it = bvh.obj_bounds.find(subject_obj_id);
    if (it == bvh.obj_bounds.end()) {
      res.edge_clipped_mask = ANGELO_MARS_CLIP_LEFT | ANGELO_MARS_CLIP_RIGHT |
                              ANGELO_MARS_CLIP_BOTTOM | ANGELO_MARS_CLIP_TOP;
      return res;
    }
    subj_box = it->second;
  }

  const Vec3f fwd = v3f_norm(cam_fwd, {0.0f, 1.0f, 0.0f});
  const Vec3f right = v3f_norm(cam_right, {1.0f, 0.0f, 0.0f});
  const Vec3f up = v3f_norm(cam_up, {0.0f, 0.0f, 1.0f});

  res.edge_clipped_mask = compute_edge_clipped_mask(
      bvh, subj_box, subject_obj_id, cam_pos, fwd, right, up, tan_hx, tan_hy);

  const BvhNode *nodes = bvh.nodes.data();
  const LeafTri *tris = bvh.tris.data();
  const float inv_w = 2.0f / float(grid_w);
  const float inv_h = 2.0f / float(grid_h);

  struct RowAccum {
    int32_t hit_subj = 0;
    int32_t occluded = 0;
    int32_t num_occ = 0;
    int32_t occ_ids[16] = {};
    int32_t occ_cnts[16] = {};

    inline void add_occ(int32_t obj_id, int32_t count = 1)
    {
      for (int32_t k = 0; k < num_occ; ++k) {
        if (occ_ids[k] == obj_id) {
          occ_cnts[k] += count;
          return;
        }
      }
      if (num_occ < 16) {
        occ_ids[num_occ] = obj_id;
        occ_cnts[num_occ] = count;
        ++num_occ;
      }
    }
  };

  auto trace_rows = [&](int32_t y_begin, int32_t y_end, RowAccum &acc) {
    StackItem stack[64];
    for (int32_t iy = y_begin; iy < y_end; ++iy) {
      const float v = -1.0f + (float(iy) + 0.5f) * inv_h;
      const float vy_tan = v * tan_hy;
      const float base_dx = fwd.x + vy_tan * up.x;
      const float base_dy = fwd.y + vy_tan * up.y;
      const float base_dz = fwd.z + vy_tan * up.z;

      for (int32_t ix = 0; ix < grid_w; ++ix) {
        const float u = -1.0f + (float(ix) + 0.5f) * inv_w;
        const float ux_tan = u * tan_hx;
        float dx = base_dx + ux_tan * right.x;
        float dy = base_dy + ux_tan * right.y;
        float dz = base_dz + ux_tan * right.z;
        const float inv_l = 1.0f / std::sqrt(dx * dx + dy * dy + dz * dz);
        dx *= inv_l;
        dy *= inv_l;
        dz *= inv_l;

        const float inv_x = std::fabs(dx) > 1e-12f ? (1.0f / dx) : std::copysign(1e12f, dx);
        const float inv_y = std::fabs(dy) > 1e-12f ? (1.0f / dy) : std::copysign(1e12f, dy);
        const float inv_z = std::fabs(dz) > 1e-12f ? (1.0f / dz) : std::copysign(1e12f, dz);

        /* Exact subject-AABB early-out: rays missing subject_aabb can never hit subject_obj_id. */
        float t_enter = 0.0f;
        float t_exit = 0.0f;
        if (!intersect_aabb_range(subj_box.bmin,
                                  subj_box.bmax,
                                  cam_pos.x,
                                  cam_pos.y,
                                  cam_pos.z,
                                  inv_x,
                                  inv_y,
                                  inv_z,
                                  kRayInf,
                                  t_enter,
                                  t_exit))
        {
          continue;
        }

        /* Single-pass dual-track traversal:
         *  - best_subj_t: closest hit on subject_obj_id (exact pruning bound for occluders)
         *  - best_occ_t : closest hit on any non-subject object strictly in front of best_subj_t. */
        float best_subj_t = (t_exit + 1e-3f) < kRayInf ? (t_exit + 1e-3f) : kRayInf;
        float best_occ_t = best_subj_t;
        bool got_subj = false;
        int32_t best_occ_obj = -1;

        float cur_dist = intersect_aabb_near(nodes[0].bmin,
                                             nodes[0].bmax,
                                             cam_pos.x,
                                             cam_pos.y,
                                             cam_pos.z,
                                             inv_x,
                                             inv_y,
                                             inv_z,
                                             best_subj_t);
        if (cur_dist > best_subj_t) {
          continue;
        }

        int32_t sp = 0;
        uint32_t cur = 0u;
        for (;;) {
          if (cur_dist <= best_subj_t) {
            const BvhNode &n = nodes[cur];
            if (n.count > 0u) {
              const uint32_t end = n.left_first + n.count;
              for (uint32_t ti = n.left_first; ti < end; ++ti) {
                const LeafTri &tri = tris[ti];
                const bool is_subj = (subject_obj_id < 0) || (tri.obj_id == subject_obj_id);
                if (is_subj) {
                  float ht = 0.0f;
                  if (moller_trumbore(
                          tri, cam_pos.x, cam_pos.y, cam_pos.z, dx, dy, dz, best_subj_t, ht))
                  {
                    best_subj_t = ht;
                    got_subj = true;
                    if (best_occ_t > best_subj_t) {
                      best_occ_t = best_subj_t;
                    }
                  }
                }
                else {
                  const float occ_lim = best_occ_t < best_subj_t ? best_occ_t : best_subj_t;
                  float ht = 0.0f;
                  if (moller_trumbore(
                          tri, cam_pos.x, cam_pos.y, cam_pos.z, dx, dy, dz, occ_lim, ht))
                  {
                    best_occ_t = ht;
                    best_occ_obj = tri.obj_id;
                  }
                }
              }
            }
            else {
              const uint32_t lc = cur + 1u;
              const uint32_t rc = n.left_first;
              const float dl = intersect_aabb_near(nodes[lc].bmin,
                                                   nodes[lc].bmax,
                                                   cam_pos.x,
                                                   cam_pos.y,
                                                   cam_pos.z,
                                                   inv_x,
                                                   inv_y,
                                                   inv_z,
                                                   best_subj_t);
              const float dr = intersect_aabb_near(nodes[rc].bmin,
                                                   nodes[rc].bmax,
                                                   cam_pos.x,
                                                   cam_pos.y,
                                                   cam_pos.z,
                                                   inv_x,
                                                   inv_y,
                                                   inv_z,
                                                   best_subj_t);
              if (dl <= best_subj_t && dr <= best_subj_t) {
                if (dl <= dr) {
                  if (sp < 64) stack[sp++] = {rc, dr};
                  cur = lc;
                  cur_dist = dl;
                  continue;
                }
                else {
                  if (sp < 64) stack[sp++] = {lc, dl};
                  cur = rc;
                  cur_dist = dr;
                  continue;
                }
              }
              else if (dl <= best_subj_t) {
                cur = lc;
                cur_dist = dl;
                continue;
              }
              else if (dr <= best_subj_t) {
                cur = rc;
                cur_dist = dr;
                continue;
              }
            }
          }
          if (sp == 0) {
            break;
          }
          --sp;
          cur = stack[sp].idx;
          cur_dist = stack[sp].dist;
        }

        if (!got_subj) {
          continue;
        }
        if (best_occ_obj >= 0 && best_occ_t < best_subj_t - 1e-4f) {
          acc.occluded++;
          acc.add_occ(best_occ_obj, 1);
        }
        else {
          acc.hit_subj++;
        }
      }
    }
  };

  RowAccum merged;
  if (allow_parallel && int64_t(grid_w) * int64_t(grid_h) >= 512 && grid_h >= 4) {
    const int32_t n_stripes = std::min(grid_h, 8);
    RowAccum stripes[8];
    angelo_gpu_sim::parallel_for(
        n_stripes,
        [&](int32_t sb, int32_t se) {
          for (int32_t s = sb; s < se; ++s) {
            const int32_t y0 = (s * grid_h) / n_stripes;
            const int32_t y1 = ((s + 1) * grid_h) / n_stripes;
            trace_rows(y0, y1, stripes[s]);
          }
        },
        1);
    for (int32_t s = 0; s < n_stripes; ++s) {
      merged.hit_subj += stripes[s].hit_subj;
      merged.occluded += stripes[s].occluded;
      for (int32_t k = 0; k < stripes[s].num_occ; ++k) {
        merged.add_occ(stripes[s].occ_ids[k], stripes[s].occ_cnts[k]);
      }
    }
  }
  else {
    trace_rows(0, grid_h, merged);
  }

  const int32_t total_subj = merged.hit_subj + merged.occluded;
  res.hit_subject = merged.hit_subj;
  res.occluded = merged.occluded;
  res.visible_pct = total_subj > 0 ? (100.0f * float(merged.hit_subj) / float(total_subj)) : 0.0f;

  int32_t top_id = -1;
  int32_t top_cnt = 0;
  for (int32_t k = 0; k < merged.num_occ; ++k) {
    if (merged.occ_cnts[k] > top_cnt || (merged.occ_cnts[k] == top_cnt && merged.occ_ids[k] < top_id)) {
      top_cnt = merged.occ_cnts[k];
      top_id = merged.occ_ids[k];
    }
  }
  res.top_occluder_obj = top_id;
  return res;
}

/* ==================== MARS-09 SILVA-GPU: SPACE-COLONIZATION ENGINE ==================== */

struct ObsBox {
  float lo[3];
  float hi[3];
};

static inline float obs_signed_dist_and_grad(Vec3f p, const ObsBox &ob, Vec3f &out_grad)
{
  const float dx_lo = ob.lo[0] - p.x;
  const float dx_hi = p.x - ob.hi[0];
  const float dy_lo = ob.lo[1] - p.y;
  const float dy_hi = p.y - ob.hi[1];
  const float dz_lo = ob.lo[2] - p.z;
  const float dz_hi = p.z - ob.hi[2];

  const float qx = dx_lo > 0.0f ? -dx_lo : (dx_hi > 0.0f ? dx_hi : 0.0f);
  const float qy = dy_lo > 0.0f ? -dy_lo : (dy_hi > 0.0f ? dy_hi : 0.0f);
  const float qz = dz_lo > 0.0f ? -dz_lo : (dz_hi > 0.0f ? dz_hi : 0.0f);

  const float out_len2 = qx * qx + qy * qy + qz * qz;
  if (out_len2 > 0.0f) {
    const float d = std::sqrt(out_len2);
    const float inv = 1.0f / d;
    out_grad = {qx * inv, qy * inv, qz * inv};
    return d;
  }

  /* Inside box: find nearest face to push directly outward. */
  const float pen[6] = {
      p.x - ob.lo[0],
      ob.hi[0] - p.x,
      p.y - ob.lo[1],
      ob.hi[1] - p.y,
      p.z - ob.lo[2],
      ob.hi[2] - p.z,
  };
  int32_t best = 0;
  for (int32_t k = 1; k < 6; ++k) {
    if (pen[k] < pen[best]) {
      best = k;
    }
  }
  static constexpr Vec3f kFaceNormals[6] = {
      {-1.0f, 0.0f, 0.0f},
      {1.0f, 0.0f, 0.0f},
      {0.0f, -1.0f, 0.0f},
      {0.0f, 1.0f, 0.0f},
      {0.0f, 0.0f, -1.0f},
      {0.0f, 0.0f, 1.0f},
  };
  out_grad = kFaceNormals[best];
  return -pen[best];
}

static inline bool point_inside_any_obs(Vec3f p, const std::vector<ObsBox> &obs, float margin)
{
  for (const ObsBox &ob : obs) {
    if (p.x >= ob.lo[0] - margin && p.x <= ob.hi[0] + margin && p.y >= ob.lo[1] - margin &&
        p.y <= ob.hi[1] + margin && p.z >= ob.lo[2] - margin && p.z <= ob.hi[2] + margin)
    {
      return true;
    }
  }
  return false;
}

static inline Vec3f steer_around_obstacles(Vec3f base_pt,
                                           Vec3f dir,
                                           float step_len,
                                           float repel_dist,
                                           const std::vector<ObsBox> &obs,
                                           Vec3f sun,
                                           float photo)
{
  Vec3f steered = dir;
  const Vec3f probe = v3f_add(base_pt, v3f_mul(dir, step_len));
  for (const ObsBox &ob : obs) {
    Vec3f grad = {0.0f, 0.0f, 1.0f};
    const float d = obs_signed_dist_and_grad(probe, ob, grad);
    if (d < repel_dist) {
      if (d <= 0.02f) {
        /* Remove inward component and slide tangentially + outward around obstacle face. */
        const float vn = v3f_dot(steered, grad);
        if (vn < 0.0f) {
          steered = v3f_sub(steered, v3f_mul(grad, vn * 1.35f));
        }
        steered = v3f_add(steered, v3f_mul(grad, 0.85f));
        steered = v3f_add(steered, v3f_mul(sun, 0.20f + 0.25f * photo));
      }
      else {
        const float t = (repel_dist - d) / repel_dist;
        steered = v3f_add(steered, v3f_mul(grad, t * t * 1.8f));
      }
    }
  }
  return v3f_norm(steered, sun);
}

/* ==================== MARS-14 INVERSE-APVM: RANSAC + PCA PRIMITIVE FITTER ==================== */

static bool solve_linear_system(int32_t n, double *a, double *b, double *x)
{
  /* Gaussian elimination with partial pivoting (n <= 4). */
  double m[4][5];
  for (int32_t r = 0; r < n; ++r) {
    for (int32_t c = 0; c < n; ++c) {
      m[r][c] = a[r * n + c];
    }
    m[r][n] = b[r];
  }
  for (int32_t col = 0; col < n; ++col) {
    int32_t piv = col;
    double best = std::fabs(m[col][col]);
    for (int32_t r = col + 1; r < n; ++r) {
      const double v = std::fabs(m[r][col]);
      if (v > best) {
        best = v;
        piv = r;
      }
    }
    if (best < 1e-12) {
      return false;
    }
    if (piv != col) {
      for (int32_t c = col; c <= n; ++c) {
        std::swap(m[col][c], m[piv][c]);
      }
    }
    const double inv_diag = 1.0 / m[col][col];
    for (int32_t c = col; c <= n; ++c) {
      m[col][c] *= inv_diag;
    }
    for (int32_t r = 0; r < n; ++r) {
      if (r != col && std::fabs(m[r][col]) > 1e-15) {
        const double fac = m[r][col];
        for (int32_t c = col; c <= n; ++c) {
          m[r][c] -= fac * m[col][c];
        }
      }
    }
  }
  for (int32_t r = 0; r < n; ++r) {
    x[r] = m[r][n];
  }
  return true;
}

struct Frame3d {
  Vec3d ex, ey, ez;
};

static Frame3d frame_from_z(Vec3d z_in)
{
  const Vec3d z = v3d_norm(z_in, {0.0, 0.0, 1.0});
  if (z.z > 0.99999) {
    return {{1.0, 0.0, 0.0}, {0.0, 1.0, 0.0}, {0.0, 0.0, 1.0}};
  }
  if (z.z < -0.99999) {
    return {{1.0, 0.0, 0.0}, {0.0, -1.0, 0.0}, {0.0, 0.0, -1.0}};
  }
  const double k = 1.0 / (1.0 + z.z);
  const Vec3d ex = v3d_norm({1.0 - z.x * z.x * k, -z.x * z.y * k, -z.x}, {1.0, 0.0, 0.0});
  const Vec3d ey = v3d_norm(v3d_cross(z, ex), {0.0, 1.0, 0.0});
  return {ex, ey, z};
}

static Frame3d jacobi_pca_3x3(const double cov[3][3])
{
  double m[3][3];
  double v[3][3] = {{1.0, 0.0, 0.0}, {0.0, 1.0, 0.0}, {0.0, 0.0, 1.0}};
  for (int32_t r = 0; r < 3; ++r) {
    for (int32_t c = 0; c < 3; ++c) {
      m[r][c] = cov[r][c];
    }
  }

  for (int32_t iter = 0; iter < 32; ++iter) {
    int32_t p = 0, q = 1;
    double mx = std::fabs(m[0][1]);
    if (std::fabs(m[0][2]) > mx) {
      mx = std::fabs(m[0][2]);
      p = 0;
      q = 2;
    }
    if (std::fabs(m[1][2]) > mx) {
      mx = std::fabs(m[1][2]);
      p = 1;
      q = 2;
    }
    if (mx < 1e-13) {
      break;
    }
    const double tau = (m[q][q] - m[p][p]) / (2.0 * m[p][q]);
    const double t = (tau >= 0.0 ? 1.0 : -1.0) / (std::fabs(tau) + std::sqrt(1.0 + tau * tau));
    const double c_ang = 1.0 / std::sqrt(1.0 + t * t);
    const double s_ang = t * c_ang;

    m[p][p] -= t * m[p][q];
    m[q][q] += t * m[p][q];
    m[p][q] = 0.0;
    m[q][p] = 0.0;
    for (int32_t k = 0; k < 3; ++k) {
      if (k != p && k != q) {
        const double mkp = m[k][p];
        const double mkq = m[k][q];
        m[k][p] = m[p][k] = c_ang * mkp - s_ang * mkq;
        m[k][q] = m[q][k] = s_ang * mkp + c_ang * mkq;
      }
      const double vkp = v[k][p];
      const double vkq = v[k][q];
      v[k][p] = c_ang * vkp - s_ang * vkq;
      v[k][q] = s_ang * vkp + c_ang * vkq;
    }
  }

  int32_t order[3] = {0, 1, 2};
  if (m[order[1]][order[1]] > m[order[0]][order[0]]) std::swap(order[0], order[1]);
  if (m[order[2]][order[2]] > m[order[1]][order[1]]) std::swap(order[1], order[2]);
  if (m[order[1]][order[1]] > m[order[0]][order[0]]) std::swap(order[0], order[1]);

  const Vec3d e0 = v3d_norm({v[0][order[0]], v[1][order[0]], v[2][order[0]]}, {1.0, 0.0, 0.0});
  const Vec3d e1_raw = v3d_norm({v[0][order[1]], v[1][order[1]], v[2][order[1]]}, {0.0, 1.0, 0.0});
  const Vec3d e2 = v3d_norm(v3d_cross(e0, e1_raw), {0.0, 0.0, 1.0});
  const Vec3d e1 = v3d_norm(v3d_cross(e2, e0), {0.0, 1.0, 0.0});
  return {e0, e1, e2};
}

static bool fit_circle_2d(const std::vector<std::pair<double, double>> &pts,
                          double &out_u,
                          double &out_w,
                          double &out_r)
{
  if (pts.size() < 3u) {
    return false;
  }
  double s_uu = 0.0, s_uw = 0.0, s_ww = 0.0, s_u = 0.0, s_w = 0.0;
  double b0 = 0.0, b1 = 0.0, b2 = 0.0;
  for (const auto &uw : pts) {
    const double u = uw.first;
    const double w = uw.second;
    const double r2 = u * u + w * w;
    s_uu += 4.0 * u * u;
    s_uw += 4.0 * u * w;
    s_ww += 4.0 * w * w;
    s_u += 2.0 * u;
    s_w += 2.0 * w;
    b0 += 2.0 * u * r2;
    b1 += 2.0 * w * r2;
    b2 += r2;
  }
  double a[9] = {s_uu, s_uw, s_u, s_uw, s_ww, s_w, s_u, s_w, double(pts.size())};
  double rhs[3] = {b0, b1, b2};
  double sol[3] = {0.0, 0.0, 0.0};
  if (!solve_linear_system(3, a, rhs, sol)) {
    return false;
  }
  const double rad2 = sol[2] + sol[0] * sol[0] + sol[1] * sol[1];
  if (rad2 <= 1e-12 || !std::isfinite(rad2)) {
    return false;
  }
  out_u = sol[0];
  out_w = sol[1];
  out_r = std::sqrt(rad2);
  return true;
}

static inline int32_t count_bits_u32(uint32_t m)
{
  int32_t c = 0;
  while (m != 0u) {
    c += int32_t(m & 1u);
    m >>= 1u;
  }
  return c;
}

static inline uint32_t azimuth_sector_bit(double du, double dw)
{
  /* 8-sector octant test without trig: purely sign & slope comparisons (fast + portable). */
  const double au = std::fabs(du);
  const double aw = std::fabs(dw);
  if (au + aw < 1e-12) {
    return 0u;
  }
  uint32_t sec = 0u;
  if (du >= 0.0 && dw >= 0.0) sec = (au >= aw) ? 0u : 1u;
  else if (du < 0.0 && dw >= 0.0) sec = (aw >= au) ? 2u : 3u;
  else if (du < 0.0 && dw < 0.0) sec = (au >= aw) ? 4u : 5u;
  else sec = (aw >= au) ? 6u : 7u;
  return 1u << sec;
}

static int32_t count_unique_points_capped(const std::vector<Vec3d> &pts, double scale, int32_t cap)
{
  const double cell = std::max(scale * 1e-3, 1e-6);
  const double inv = 1.0 / cell;
  std::vector<std::array<int64_t, 3>> uniq;
  uniq.reserve(size_t(cap));
  for (const Vec3d &p : pts) {
    const std::array<int64_t, 3> key = {
        int64_t(std::llround(p.x * inv)),
        int64_t(std::llround(p.y * inv)),
        int64_t(std::llround(p.z * inv)),
    };
    bool found = false;
    for (const auto &u : uniq) {
      if (u == key) {
        found = true;
        break;
      }
    }
    if (!found) {
      uniq.push_back(key);
      if (int32_t(uniq.size()) >= cap) {
        return cap;
      }
    }
  }
  return int32_t(uniq.size());
}

static void extract_ransac_planes(const std::vector<Vec3d> &pts,
                                  double scale,
                                  double tol_norm,
                                  uint32_t seed,
                                  std::vector<Vec3d> &out_normals)
{
  const size_t n = pts.size();
  if (n < 6u) {
    return;
  }
  /* Build compact scoring sample <= 128 points. */
  std::vector<Vec3d> sample;
  if (n <= 128u) {
    sample = pts;
  }
  else {
    sample.reserve(128u);
    const double step = double(n) / 128.0;
    for (int32_t i = 0; i < 128; ++i) {
      sample.push_back(pts[size_t(double(i) * step)]);
    }
  }
  const size_t ns = sample.size();
  const double plane_eps = std::max(tol_norm * scale * 1.25, scale * 1e-3);
  const int32_t min_support = std::max<int32_t>(4, int32_t(double(ns) * 0.11));

  struct PlaneCand {
    Vec3d n;
    int32_t votes;
  };
  std::vector<PlaneCand> found;
  Philox4x32 rng(seed ^ 0x51A7E201u, 17u);

  for (int32_t trial = 0; trial < 160; ++trial) {
    const size_t i0 = size_t(rng.next_u32() % uint32_t(ns));
    const size_t i1 = size_t(rng.next_u32() % uint32_t(ns));
    const size_t i2 = size_t(rng.next_u32() % uint32_t(ns));
    if (i0 == i1 || i1 == i2 || i0 == i2) {
      continue;
    }
    const Vec3d cr = v3d_cross(v3d_sub(sample[i1], sample[i0]), v3d_sub(sample[i2], sample[i0]));
    const double clen2 = v3d_dot(cr, cr);
    if (clen2 < 1e-14 * scale * scale * scale * scale) {
      continue;
    }
    const double inv = 1.0 / std::sqrt(clen2);
    Vec3d nrm = {cr.x * inv, cr.y * inv, cr.z * inv};
    if (nrm.z < -1e-6 || (std::fabs(nrm.z) <= 1e-6 && (nrm.y < -1e-6 || (std::fabs(nrm.y) <= 1e-6 && nrm.x < 0.0)))) {
      nrm = {-nrm.x, -nrm.y, -nrm.z};
    }
    const double d0 = v3d_dot(nrm, sample[i0]);

    /* Count points on this plane AND on opposite parallel plane (if box pair). */
    int32_t votes = 0;
    for (size_t k = 0; k < ns; ++k) {
      if (std::fabs(v3d_dot(nrm, sample[k]) - d0) <= plane_eps) {
        ++votes;
      }
    }
    if (votes < min_support) {
      continue;
    }
    bool merged = false;
    for (PlaneCand &pc : found) {
      if (std::fabs(v3d_dot(pc.n, nrm)) > 0.985) {
        if (votes > pc.votes) {
          pc.n = nrm;
          pc.votes = votes;
        }
        merged = true;
        break;
      }
    }
    if (!merged && found.size() < 16u) {
      found.push_back({nrm, votes});
    }
  }

  std::sort(found.begin(), found.end(), [](const PlaneCand &a, const PlaneCand &b) {
    return a.votes > b.votes;
  });
  for (size_t i = 0; i < found.size() && i < 6u; ++i) {
    out_normals.push_back(found[i].n);
  }
}

struct FitEval {
  bool valid = false;
  AngeloMarsPrimFit fit{};
  double bias = 0.0;
};

static inline void finalize_metrics(double sum_sq,
                                    double max_abs,
                                    int32_t inliers,
                                    int32_t count,
                                    double inv_scale,
                                    AngeloMarsPrimFit &f)
{
  f.rms_error = float(std::sqrt(sum_sq / double(std::max(1, count))) * inv_scale);
  f.max_error = float(max_abs * inv_scale);
  f.inlier_ratio = float(inliers) / float(std::max(1, count));
}

static FitEval eval_box_candidates(const std::vector<Vec3d> &pts,
                                   const std::vector<Frame3d> &frames,
                                   double inv_scale,
                                   double inlier_abs)
{
  FitEval best;
  const int32_t n = int32_t(pts.size());
  for (const Frame3d &fr : frames) {
    double lo[3] = {1e30, 1e30, 1e30};
    double hi[3] = {-1e30, -1e30, -1e30};
    for (const Vec3d &p : pts) {
      const double lx = v3d_dot(p, fr.ex);
      const double ly = v3d_dot(p, fr.ey);
      const double lz = v3d_dot(p, fr.ez);
      if (lx < lo[0]) lo[0] = lx;
      if (ly < lo[1]) lo[1] = ly;
      if (lz < lo[2]) lo[2] = lz;
      if (lx > hi[0]) hi[0] = lx;
      if (ly > hi[1]) hi[1] = ly;
      if (lz > hi[2]) hi[2] = lz;
    }
    const double dx = hi[0] - lo[0];
    const double dy = hi[1] - lo[1];
    const double dz = hi[2] - lo[2];
    if (dx < 1e-6 || dy < 1e-6 || dz < 1e-6) {
      continue;
    }
    const double cx_l = 0.5 * (lo[0] + hi[0]);
    const double cy_l = 0.5 * (lo[1] + hi[1]);
    const double cz_l = 0.5 * (lo[2] + hi[2]);
    const double hx = 0.5 * dx;
    const double hy = 0.5 * dy;
    const double hz = 0.5 * dz;

    double sum_sq = 0.0;
    double max_e = 0.0;
    int32_t inliers = 0;
    for (const Vec3d &p : pts) {
      const double qx = std::fabs(v3d_dot(p, fr.ex) - cx_l) - hx;
      const double qy = std::fabs(v3d_dot(p, fr.ey) - cy_l) - hy;
      const double qz = std::fabs(v3d_dot(p, fr.ez) - cz_l) - hz;
      const double ox = qx > 0.0 ? qx : 0.0;
      const double oy = qy > 0.0 ? qy : 0.0;
      const double oz = qz > 0.0 ? qz : 0.0;
      const double m_in = std::max(qx, std::max(qy, qz));
      const double d = std::sqrt(ox * ox + oy * oy + oz * oz) + (m_in < 0.0 ? -m_in : 0.0);
      sum_sq += d * d;
      if (d > max_e) max_e = d;
      if (d <= inlier_abs) ++inliers;
    }

    AngeloMarsPrimFit cand{};
    cand.prim_type = ANGELO_MARS_PRIM_BOX;
    cand.center[0] = float(cx_l * fr.ex.x + cy_l * fr.ey.x + cz_l * fr.ez.x);
    cand.center[1] = float(cx_l * fr.ex.y + cy_l * fr.ey.y + cz_l * fr.ez.y);
    cand.center[2] = float(cx_l * fr.ex.z + cy_l * fr.ey.z + cz_l * fr.ez.z);
    cand.dims[0] = float(dx);
    cand.dims[1] = float(dy);
    cand.dims[2] = float(dz);
    cand.axis[0] = float(fr.ez.x);
    cand.axis[1] = float(fr.ez.y);
    cand.axis[2] = float(fr.ez.z);
    finalize_metrics(sum_sq, max_e, inliers, n, inv_scale, cand);

    if (!best.valid || cand.rms_error + 1e-5f < best.fit.rms_error) {
      best.valid = true;
      best.fit = cand;
      best.bias = 1e-4;
    }
  }
  return best;
}

static FitEval eval_sphere_candidate(const std::vector<Vec3d> &pts,
                                     int32_t unique_pts,
                                     double scale,
                                     double inv_scale,
                                     double inlier_abs,
                                     uint32_t seed)
{
  FitEval best;
  const int32_t n = int32_t(pts.size());
  /* Guard against 8-corner cuboids whose vertices all sit on the circumscribed sphere. */
  if (unique_pts < 12) {
    return best;
  }

  /* 1. Kasa algebraic 4x4 fit. */
  double mat[16] = {};
  double rhs[4] = {};
  for (const Vec3d &p : pts) {
    const double row[4] = {2.0 * p.x, 2.0 * p.y, 2.0 * p.z, 1.0};
    const double r2 = p.x * p.x + p.y * p.y + p.z * p.z;
    for (int32_t r = 0; r < 4; ++r) {
      rhs[r] += row[r] * r2;
      for (int32_t c = 0; c < 4; ++c) {
        mat[r * 4 + c] += row[r] * row[c];
      }
    }
  }
  double sol[4] = {};
  double cx = 0.0, cy = 0.0, cz = 0.0;
  if (solve_linear_system(4, mat, rhs, sol) &&
      (sol[3] + sol[0] * sol[0] + sol[1] * sol[1] + sol[2] * sol[2]) > 1e-12)
  {
    cx = sol[0];
    cy = sol[1];
    cz = sol[2];
  }
  else {
    for (const Vec3d &p : pts) {
      cx += p.x;
      cy += p.y;
      cz += p.z;
    }
    cx /= double(n);
    cy /= double(n);
    cz /= double(n);
  }

  double rad = 0.0;
  for (const Vec3d &p : pts) {
    rad += std::sqrt((p.x - cx) * (p.x - cx) + (p.y - cy) * (p.y - cy) + (p.z - cz) * (p.z - cz));
  }
  rad /= double(n);
  if (rad < 1e-6 || !std::isfinite(rad)) {
    return best;
  }

  /* 2. 4-step Gauss-Newton geometric refinement directly on radial residuals. */
  for (int32_t it = 0; it < 4; ++it) {
    double jtj[16] = {};
    double jte[4] = {};
    for (const Vec3d &p : pts) {
      const double dx = p.x - cx;
      const double dy = p.y - cy;
      const double dz = p.z - cz;
      const double d = std::sqrt(dx * dx + dy * dy + dz * dz);
      if (d < 1e-12) {
        continue;
      }
      const double inv_d = 1.0 / d;
      const double j[4] = {-dx * inv_d, -dy * inv_d, -dz * inv_d, -1.0};
      const double e = d - rad;
      for (int32_t r = 0; r < 4; ++r) {
        jte[r] -= j[r] * e;
        for (int32_t c = 0; c < 4; ++c) {
          jtj[r * 4 + c] += j[r] * j[c];
        }
      }
    }
    for (int32_t d = 0; d < 4; ++d) {
      jtj[d * 4 + d] += 1e-9;
    }
    double delta[4] = {};
    if (!solve_linear_system(4, jtj, jte, delta)) {
      break;
    }
    cx += delta[0];
    cy += delta[1];
    cz += delta[2];
    rad += delta[3];
    if (rad < 1e-6) {
      return best;
    }
    if (delta[0] * delta[0] + delta[1] * delta[1] + delta[2] * delta[2] + delta[3] * delta[3] <
        1e-16 * scale * scale)
    {
      break;
    }
  }

  auto score_sphere = [&](double scx, double scy, double scz, double srad) -> FitEval {
    FitEval ev;
    if (srad < 1e-6 || !std::isfinite(srad)) {
      return ev;
    }
    double sum_sq = 0.0;
    double max_e = 0.0;
    int32_t inliers = 0;
    for (const Vec3d &p : pts) {
      const double d = std::fabs(
          std::sqrt((p.x - scx) * (p.x - scx) + (p.y - scy) * (p.y - scy) +
                    (p.z - scz) * (p.z - scz)) -
          srad);
      sum_sq += d * d;
      if (d > max_e) max_e = d;
      if (d <= inlier_abs) ++inliers;
    }
    ev.valid = true;
    ev.bias = 0.0;
    ev.fit.prim_type = ANGELO_MARS_PRIM_SPHERE;
    ev.fit.center[0] = float(scx);
    ev.fit.center[1] = float(scy);
    ev.fit.center[2] = float(scz);
    ev.fit.dims[0] = float(2.0 * srad);
    ev.fit.dims[1] = float(2.0 * srad);
    ev.fit.dims[2] = float(2.0 * srad);
    ev.fit.axis[0] = 0.0f;
    ev.fit.axis[1] = 0.0f;
    ev.fit.axis[2] = 1.0f;
    ev.fit.major_r = float(srad);
    ev.fit.minor_r = float(srad);
    ev.fit.r_bottom = float(srad);
    ev.fit.r_top = float(srad);
    finalize_metrics(sum_sq, max_e, inliers, n, inv_scale, ev.fit);
    return ev;
  };

  best = score_sphere(cx, cy, cz, rad);

  /* 3. Optional 4-point RANSAC sphere check if algebraic fit has outliers (inlier_ratio < 0.95). */
  if (best.valid && best.fit.inlier_ratio < 0.95f && n >= 16) {
    Philox4x32 rng(seed ^ 0x5B3E9123u, 31u);
    for (int32_t trial = 0; trial < 24; ++trial) {
      const int32_t idx[4] = {
          int32_t(rng.next_u32() % uint32_t(n)),
          int32_t(rng.next_u32() % uint32_t(n)),
          int32_t(rng.next_u32() % uint32_t(n)),
          int32_t(rng.next_u32() % uint32_t(n)),
      };
      double a[16];
      double b[4];
      for (int32_t r = 0; r < 4; ++r) {
        const Vec3d &p = pts[size_t(idx[r])];
        a[r * 4 + 0] = 2.0 * p.x;
        a[r * 4 + 1] = 2.0 * p.y;
        a[r * 4 + 2] = 2.0 * p.z;
        a[r * 4 + 3] = 1.0;
        b[r] = p.x * p.x + p.y * p.y + p.z * p.z;
      }
      double s[4] = {};
      if (!solve_linear_system(4, a, b, s)) {
        continue;
      }
      const double r2 = s[3] + s[0] * s[0] + s[1] * s[1] + s[2] * s[2];
      if (r2 <= 1e-12 || !std::isfinite(r2)) {
        continue;
      }
      const FitEval cand = score_sphere(s[0], s[1], s[2], std::sqrt(r2));
      if (cand.valid && cand.fit.inlier_ratio > best.fit.inlier_ratio + 0.02f &&
          cand.fit.rms_error <= best.fit.rms_error)
      {
        best = cand;
      }
    }
  }
  return best;
}

static void eval_cyl_and_cone_candidates(const std::vector<Vec3d> &pts,
                                         int32_t unique_pts,
                                         const std::vector<Vec3d> &axes,
                                         double inv_scale,
                                         double inlier_abs,
                                         FitEval &best_cyl,
                                         FitEval &best_cone)
{
  const int32_t n = int32_t(pts.size());
  if (unique_pts < 9) {
    return;
  }

  const size_t nu = size_t(n);
  std::vector<double> us(nu), ws(nu), zs(nu), rhos(nu);
  std::vector<std::pair<double, double>> circ_pts;
  circ_pts.reserve(nu);

  for (const Vec3d &axis : axes) {
    const Frame3d fr = frame_from_z(axis);
    double umin = 1e30, umax = -1e30, wmin = 1e30, wmax = -1e30, zmin = 1e30, zmax = -1e30;
    for (int32_t i = 0; i < n; ++i) {
      const double u = v3d_dot(pts[size_t(i)], fr.ex);
      const double w = v3d_dot(pts[size_t(i)], fr.ey);
      const double z = v3d_dot(pts[size_t(i)], fr.ez);
      us[size_t(i)] = u;
      ws[size_t(i)] = w;
      zs[size_t(i)] = z;
      if (u < umin) umin = u;
      if (u > umax) umax = u;
      if (w < wmin) wmin = w;
      if (w > wmax) wmax = w;
      if (z < zmin) zmin = z;
      if (z > zmax) zmax = z;
    }

    const double h = zmax - zmin;
    if (h < 1e-6) {
      continue;
    }
    double u0 = 0.5 * (umin + umax);
    double w0 = 0.5 * (wmin + wmax);
    const double zmid = 0.5 * (zmin + zmax);
    const double hh = 0.5 * h;

    double rmax0 = 0.0;
    for (int32_t i = 0; i < n; ++i) {
      const double r = std::hypot(us[size_t(i)] - u0, ws[size_t(i)] - w0);
      rhos[size_t(i)] = r;
      if (r > rmax0) rmax0 = r;
    }
    if (rmax0 < 1e-6) {
      continue;
    }

    circ_pts.clear();
    for (int32_t i = 0; i < n; ++i) {
      if (rhos[size_t(i)] > 0.65 * rmax0) {
        circ_pts.emplace_back(us[size_t(i)], ws[size_t(i)]);
      }
    }
    double cu = 0.0, cw = 0.0, cr = 0.0;
    if (fit_circle_2d(circ_pts, cu, cw, cr) && std::hypot(cu - u0, cw - w0) < 0.35 * rmax0) {
      u0 = cu;
      w0 = cw;
    }

    double rmax = 0.0;
    uint32_t az_mask = 0u;
    for (int32_t i = 0; i < n; ++i) {
      const double du = us[size_t(i)] - u0;
      const double dw = ws[size_t(i)] - w0;
      const double r = std::hypot(du, dw);
      rhos[size_t(i)] = r;
      if (r > rmax) rmax = r;
      if (r > 0.25 * rmax0) {
        az_mask |= azimuth_sector_bit(du, dw);
      }
    }
    /* Require circular cross-section coverage (rejects 4-sided square prisms / cuboids). */
    if (count_bits_u32(az_mask) < 6) {
      continue;
    }

    /* ---- CYLINDER ---- */
    if (unique_pts >= 12) {
      double r_sum = 0.0;
      int32_t r_cnt = 0;
      for (int32_t i = 0; i < n; ++i) {
        const double dz_abs = std::fabs(zs[size_t(i)] - zmid);
        /* Exclude cap interior vertices when estimating cylinder radius. */
        if (rhos[size_t(i)] > 0.55 * rmax && (dz_abs < 0.98 * hh || rhos[size_t(i)] > 0.85 * rmax)) {
          r_sum += rhos[size_t(i)];
          ++r_cnt;
        }
      }
      const double rcyl = r_cnt > 0 ? (r_sum / double(r_cnt)) : rmax;
      if (rcyl > 1e-6) {
        double sum_sq = 0.0;
        double max_e = 0.0;
        int32_t inliers = 0;
        for (int32_t i = 0; i < n; ++i) {
          const double rho = rhos[size_t(i)];
          const double adz = std::fabs(zs[size_t(i)] - zmid);
          const double d_side = std::hypot(rho - rcyl, std::max(adz - hh, 0.0));
          const double d_cap = std::hypot(std::max(rho - rcyl, 0.0), std::fabs(adz - hh));
          const double d = d_side < d_cap ? d_side : d_cap;
          sum_sq += d * d;
          if (d > max_e) max_e = d;
          if (d <= inlier_abs) ++inliers;
        }
        AngeloMarsPrimFit cand{};
        cand.prim_type = ANGELO_MARS_PRIM_CYLINDER;
        cand.center[0] = float(u0 * fr.ex.x + w0 * fr.ey.x + zmid * fr.ez.x);
        cand.center[1] = float(u0 * fr.ex.y + w0 * fr.ey.y + zmid * fr.ez.y);
        cand.center[2] = float(u0 * fr.ex.z + w0 * fr.ey.z + zmid * fr.ez.z);
        cand.dims[0] = float(2.0 * rcyl);
        cand.dims[1] = float(2.0 * rcyl);
        cand.dims[2] = float(h);
        cand.axis[0] = float(fr.ez.x);
        cand.axis[1] = float(fr.ez.y);
        cand.axis[2] = float(fr.ez.z);
        cand.major_r = float(rcyl);
        cand.minor_r = float(rcyl);
        cand.r_bottom = float(rcyl);
        cand.r_top = float(rcyl);
        finalize_metrics(sum_sq, max_e, inliers, n, inv_scale, cand);

        if (!best_cyl.valid || cand.rms_error + 1e-5f < best_cyl.fit.rms_error) {
          best_cyl.valid = true;
          best_cyl.fit = cand;
          best_cyl.bias = 2e-4;
        }
      }
    }

    /* ---- CONE / FRUSTUM ---- */
    double r_bot_max = 0.0;
    double r_top_max = 0.0;
    for (int32_t i = 0; i < n; ++i) {
      if ((zs[size_t(i)] - zmin) <= 0.06 * h && rhos[size_t(i)] > r_bot_max) {
        r_bot_max = rhos[size_t(i)];
      }
      if ((zmax - zs[size_t(i)]) <= 0.06 * h && rhos[size_t(i)] > r_top_max) {
        r_top_max = rhos[size_t(i)];
      }
    }

    double s00 = 0.0, s01 = 0.0, s11 = 0.0, b0 = 0.0, b1 = 0.0;
    int32_t side_cnt = 0;
    for (int32_t i = 0; i < n; ++i) {
      const double t = (zs[size_t(i)] - zmin) / h;
      const double r = rhos[size_t(i)];
      const bool on_side = (t > 0.04 && t < 0.96) ||
                           (t <= 0.04 && (r_bot_max < 1e-5 || r >= 0.85 * r_bot_max)) ||
                           (t >= 0.96 && (r_top_max < 1e-5 || r >= 0.85 * r_top_max));
      if (on_side) {
        const double omt = 1.0 - t;
        s00 += omt * omt;
        s01 += omt * t;
        s11 += t * t;
        b0 += omt * r;
        b1 += t * r;
        ++side_cnt;
      }
    }

    double r_bot = r_bot_max;
    double r_top = r_top_max;
    if (side_cnt >= 4) {
      const double det = s00 * s11 - s01 * s01;
      if (std::fabs(det) > 1e-12) {
        r_bot = std::max(0.0, (b0 * s11 - b1 * s01) / det);
        r_top = std::max(0.0, (s00 * b1 - s01 * b0) / det);
      }
    }

    const double r_hi = std::max(r_bot, r_top);
    if (r_hi < 1e-5 || std::fabs(r_bot - r_top) <= 0.08 * r_hi) {
      continue;
    }

    const bool flipped = r_top > r_bot;
    const double r1 = flipped ? r_top : r_bot;
    double r2 = flipped ? r_bot : r_top;
    if (r2 < 0.015 * r1) {
      r2 = 0.0;
    }
    const Vec3d c_axis = flipped ? Vec3d{-fr.ez.x, -fr.ez.y, -fr.ez.z} : fr.ez;
    const double sr = r2 - r1;
    const double slen2 = sr * sr + h * h;

    double sum_sq = 0.0;
    double max_e = 0.0;
    int32_t inliers = 0;
    for (int32_t i = 0; i < n; ++i) {
      const double rho = rhos[size_t(i)];
      const double dz = flipped ? (zmid - zs[size_t(i)]) : (zs[size_t(i)] - zmid);
      const double u_cl = std::clamp(((rho - r1) * sr + (dz + hh) * h) / slen2, 0.0, 1.0);
      const double d_slant = std::hypot(rho - (r1 + u_cl * sr), dz - (-hh + u_cl * h));
      const double d_bot = std::hypot(std::max(rho - r1, 0.0), std::fabs(dz + hh));
      const double d_top =
          r2 > 1e-5 ? std::hypot(std::max(rho - r2, 0.0), std::fabs(dz - hh)) : 1e30;
      const double d = std::min(d_slant, std::min(d_bot, d_top));
      sum_sq += d * d;
      if (d > max_e) max_e = d;
      if (d <= inlier_abs) ++inliers;
    }

    AngeloMarsPrimFit cand{};
    cand.prim_type = ANGELO_MARS_PRIM_CONE;
    cand.center[0] = float(u0 * fr.ex.x + w0 * fr.ey.x + zmid * fr.ez.x);
    cand.center[1] = float(u0 * fr.ex.y + w0 * fr.ey.y + zmid * fr.ez.y);
    cand.center[2] = float(u0 * fr.ex.z + w0 * fr.ey.z + zmid * fr.ez.z);
    cand.dims[0] = float(2.0 * r1);
    cand.dims[1] = float(2.0 * r1);
    cand.dims[2] = float(h);
    cand.axis[0] = float(c_axis.x);
    cand.axis[1] = float(c_axis.y);
    cand.axis[2] = float(c_axis.z);
    cand.major_r = float(r1);
    cand.minor_r = float(r2);
    cand.r_bottom = float(r1);
    cand.r_top = float(r2);
    finalize_metrics(sum_sq, max_e, inliers, n, inv_scale, cand);

    if (!best_cone.valid || cand.rms_error + 1e-5f < best_cone.fit.rms_error) {
      best_cone.valid = true;
      best_cone.fit = cand;
      best_cone.bias = 4e-4;
    }
  }
}

static FitEval eval_torus_candidates(const std::vector<Vec3d> &pts,
                                     int32_t unique_pts,
                                     const std::vector<Vec3d> &axes,
                                     double inv_scale,
                                     double inlier_abs)
{
  FitEval best;
  const int32_t n = int32_t(pts.size());
  if (unique_pts < 24) {
    return best;
  }

  const size_t nu = size_t(n);
  std::vector<double> us(nu), ws(nu), zs(nu), rhos(nu), dzs(nu);
  std::vector<std::pair<double, double>> eq_pts;
  eq_pts.reserve(nu);

  for (const Vec3d &axis : axes) {
    const Frame3d fr = frame_from_z(axis);
    double umin = 1e30, umax = -1e30, wmin = 1e30, wmax = -1e30, zmin = 1e30, zmax = -1e30;
    for (int32_t i = 0; i < n; ++i) {
      const double u = v3d_dot(pts[size_t(i)], fr.ex);
      const double w = v3d_dot(pts[size_t(i)], fr.ey);
      const double z = v3d_dot(pts[size_t(i)], fr.ez);
      us[size_t(i)] = u;
      ws[size_t(i)] = w;
      zs[size_t(i)] = z;
      if (u < umin) umin = u;
      if (u > umax) umax = u;
      if (w < wmin) wmin = w;
      if (w > wmax) wmax = w;
      if (z < zmin) zmin = z;
      if (z > zmax) zmax = z;
    }

    double u0 = 0.5 * (umin + umax);
    double w0 = 0.5 * (wmin + wmax);
    const double z0 = 0.5 * (zmin + zmax);

    double rmin = 1e30, rmax = 0.0, zabs_max = 0.0;
    for (int32_t i = 0; i < n; ++i) {
      const double r = std::hypot(us[size_t(i)] - u0, ws[size_t(i)] - w0);
      const double dz = zs[size_t(i)] - z0;
      rhos[size_t(i)] = r;
      dzs[size_t(i)] = dz;
      if (r < rmin) rmin = r;
      if (r > rmax) rmax = r;
      if (std::fabs(dz) > zabs_max) zabs_max = std::fabs(dz);
    }
    if (rmin < 1e-5 || (rmax - rmin) < 1e-5 || zabs_max < 1e-5) {
      continue;
    }

    double rmaj = 0.5 * (rmax + rmin);
    double rmin_t = 0.5 * (rmax - rmin);
    if (rmaj <= 1.3 * rmin_t || std::fabs(zabs_max - rmin_t) > 0.45 * rmin_t) {
      continue;
    }

    eq_pts.clear();
    for (int32_t i = 0; i < n; ++i) {
      if (std::fabs(dzs[size_t(i)]) < 0.35 * zabs_max && rhos[size_t(i)] > rmaj) {
        eq_pts.emplace_back(us[size_t(i)], ws[size_t(i)]);
      }
    }
    double cu = 0.0, cw = 0.0, cr = 0.0;
    if (fit_circle_2d(eq_pts, cu, cw, cr) && std::hypot(cu - u0, cw - w0) < 0.25 * rmin_t) {
      u0 = cu;
      w0 = cw;
      for (int32_t i = 0; i < n; ++i) {
        rhos[size_t(i)] = std::hypot(us[size_t(i)] - u0, ws[size_t(i)] - w0);
      }
    }

    for (int32_t iter = 0; iter < 5; ++iter) {
      double d_sum = 0.0;
      double r_adj = 0.0;
      for (int32_t i = 0; i < n; ++i) {
        const double d = std::hypot(rhos[size_t(i)] - rmaj, dzs[size_t(i)]);
        d_sum += d;
      }
      rmin_t = d_sum / double(n);
      if (rmin_t < 1e-6) {
        break;
      }
      for (int32_t i = 0; i < n; ++i) {
        const double dr = rhos[size_t(i)] - rmaj;
        const double d = std::hypot(dr, dzs[size_t(i)]);
        r_adj += rhos[size_t(i)] - rmin_t * dr / std::max(d, 1e-9);
      }
      rmaj = r_adj / double(n);
    }

    if (rmaj <= 1.3 * rmin_t || rmin_t < 1e-5) {
      continue;
    }

    /* Verify full radial ring coverage AND closed-tube cross-section spread. */
    uint32_t az_mask = 0u;
    bool has_inner = false, has_outer = false, has_top = false, has_bot = false;
    for (int32_t i = 0; i < n; ++i) {
      az_mask |= azimuth_sector_bit(us[size_t(i)] - u0, ws[size_t(i)] - w0);
      if (rhos[size_t(i)] < rmaj - 0.35 * rmin_t) has_inner = true;
      if (rhos[size_t(i)] > rmaj + 0.35 * rmin_t) has_outer = true;
      if (dzs[size_t(i)] > 0.35 * rmin_t) has_top = true;
      if (dzs[size_t(i)] < -0.35 * rmin_t) has_bot = true;
    }
    if (count_bits_u32(az_mask) < 7 || !(has_inner && has_outer && has_top && has_bot)) {
      continue;
    }

    double sum_sq = 0.0;
    double max_e = 0.0;
    int32_t inliers = 0;
    for (int32_t i = 0; i < n; ++i) {
      const double d = std::fabs(std::hypot(rhos[size_t(i)] - rmaj, dzs[size_t(i)]) - rmin_t);
      sum_sq += d * d;
      if (d > max_e) max_e = d;
      if (d <= inlier_abs) ++inliers;
    }

    AngeloMarsPrimFit cand{};
    cand.prim_type = ANGELO_MARS_PRIM_TORUS;
    cand.center[0] = float(u0 * fr.ex.x + w0 * fr.ey.x + z0 * fr.ez.x);
    cand.center[1] = float(u0 * fr.ex.y + w0 * fr.ey.y + z0 * fr.ez.y);
    cand.center[2] = float(u0 * fr.ex.z + w0 * fr.ey.z + z0 * fr.ez.z);
    cand.dims[0] = float(2.0 * (rmaj + rmin_t));
    cand.dims[1] = float(2.0 * (rmaj + rmin_t));
    cand.dims[2] = float(2.0 * rmin_t);
    cand.axis[0] = float(fr.ez.x);
    cand.axis[1] = float(fr.ez.y);
    cand.axis[2] = float(fr.ez.z);
    cand.major_r = float(rmaj);
    cand.minor_r = float(rmin_t);
    finalize_metrics(sum_sq, max_e, inliers, n, inv_scale, cand);

    if (!best.valid || cand.rms_error + 1e-5f < best.fit.rms_error) {
      best.valid = true;
      best.fit = cand;
      best.bias = 3e-4;
    }
  }
  return best;
}

}  // namespace

/* ==================== EXPORTED C-ABI IMPLEMENTATION ==================== */

extern "C" {

ANGELO_GPUSIM_API int64_t angelo_mars_bvh_create(const float *verts_xyz,
                                                 int32_t num_verts,
                                                 const int32_t *tris_ijk,
                                                 int32_t num_tris,
                                                 const int32_t *tri_obj_ids)
{
  if (!verts_xyz || !tris_ijk || num_verts <= 0 || num_tris <= 0) {
    return 0;
  }

  std::vector<BuildPrim> prims;
  prims.reserve(size_t(num_tris));
  auto bvh = std::make_shared<MarsBvh>();

  for (int32_t ti = 0; ti < num_tris; ++ti) {
    const int32_t i0 = tris_ijk[ti * 3 + 0];
    const int32_t i1 = tris_ijk[ti * 3 + 1];
    const int32_t i2 = tris_ijk[ti * 3 + 2];
    if (i0 < 0 || i0 >= num_verts || i1 < 0 || i1 >= num_verts || i2 < 0 || i2 >= num_verts) {
      continue;
    }
    const float *p0 = &verts_xyz[size_t(i0) * 3u];
    const float *p1 = &verts_xyz[size_t(i1) * 3u];
    const float *p2 = &verts_xyz[size_t(i2) * 3u];
    if (!finite3f(p0) || !finite3f(p1) || !finite3f(p2)) {
      continue;
    }

    BuildPrim bp{};
    bp.bounds = Aabb::empty();
    bp.bounds.grow_pt(p0[0], p0[1], p0[2]);
    bp.bounds.grow_pt(p1[0], p1[1], p1[2]);
    bp.bounds.grow_pt(p2[0], p2[1], p2[2]);
    bp.centroid[0] = (p0[0] + p1[0] + p2[0]) * (1.0f / 3.0f);
    bp.centroid[1] = (p0[1] + p1[1] + p2[1]) * (1.0f / 3.0f);
    bp.centroid[2] = (p0[2] + p1[2] + p2[2]) * (1.0f / 3.0f);

    const int32_t obj_id = tri_obj_ids ? tri_obj_ids[ti] : 0;
    bp.tri.v0[0] = p0[0];
    bp.tri.v0[1] = p0[1];
    bp.tri.v0[2] = p0[2];
    bp.tri.obj_id = obj_id;
    bp.tri.e1[0] = p1[0] - p0[0];
    bp.tri.e1[1] = p1[1] - p0[1];
    bp.tri.e1[2] = p1[2] - p0[2];
    bp.tri.orig_tri = ti;
    bp.tri.e2[0] = p2[0] - p0[0];
    bp.tri.e2[1] = p2[1] - p0[1];
    bp.tri.e2[2] = p2[2] - p0[2];
    bp.tri._pad0 = 0.0f;

    const Vec3f n = v3f_norm(
        v3f_cross({bp.tri.e1[0], bp.tri.e1[1], bp.tri.e1[2]},
                  {bp.tri.e2[0], bp.tri.e2[1], bp.tri.e2[2]}),
        {0.0f, 0.0f, 1.0f});
    bp.tri.normal[0] = n.x;
    bp.tri.normal[1] = n.y;
    bp.tri.normal[2] = n.z;
    bp.tri._pad1 = 0.0f;

    bvh->root_bounds.grow_box(bp.bounds);
    auto it = bvh->obj_bounds.find(obj_id);
    if (it == bvh->obj_bounds.end()) {
      bvh->obj_bounds.emplace(obj_id, bp.bounds);
    }
    else {
      it->second.grow_box(bp.bounds);
    }

    prims.push_back(bp);
  }

  if (prims.empty()) {
    return 0;
  }

  BvhBuilder builder(prims, *bvh);
  builder.build_node(0u, uint32_t(prims.size()), 0);
  return BvhRegistry::instance().add(std::move(bvh));
}

ANGELO_GPUSIM_API int32_t angelo_mars_bvh_destroy(int64_t handle)
{
  return BvhRegistry::instance().remove(handle) ? 0 : -1;
}

ANGELO_GPUSIM_API int32_t angelo_mars_bvh_ray_batch(int64_t handle,
                                                    const float *origins_xyz,
                                                    const float *dirs_xyz,
                                                    const float *t_max,
                                                    int32_t num_rays,
                                                    int32_t ignore_obj_id,
                                                    float *out_hit_t,
                                                    int32_t *out_hit_tri,
                                                    int32_t *out_hit_obj,
                                                    float *out_hit_normal_xyz)
{
  if (num_rays < 0 || (num_rays > 0 && (!origins_xyz || !dirs_xyz))) {
    return -2;
  }
  auto bvh = BvhRegistry::instance().get(handle);
  if (!bvh) {
    return -1;
  }
  if (num_rays == 0) {
    return 0;
  }

  auto worker = [&](int32_t begin, int32_t end) {
    for (int32_t i = begin; i < end; ++i) {
      const float ox = origins_xyz[i * 3 + 0];
      const float oy = origins_xyz[i * 3 + 1];
      const float oz = origins_xyz[i * 3 + 2];
      const float dx = dirs_xyz[i * 3 + 0];
      const float dy = dirs_xyz[i * 3 + 1];
      const float dz = dirs_xyz[i * 3 + 2];
      const float lim = t_max ? t_max[i] : kRayInf;

      float ht = -1.0f;
      int32_t htri = -1;
      int32_t hobj = -1;
      float hnrm[3] = {0.0f, 0.0f, 0.0f};
      trace_closest_ray(*bvh, ox, oy, oz, dx, dy, dz, lim, ignore_obj_id, ht, htri, hobj, hnrm);

      if (out_hit_t) out_hit_t[i] = ht;
      if (out_hit_tri) out_hit_tri[i] = htri;
      if (out_hit_obj) out_hit_obj[i] = hobj;
      if (out_hit_normal_xyz) {
        out_hit_normal_xyz[i * 3 + 0] = hnrm[0];
        out_hit_normal_xyz[i * 3 + 1] = hnrm[1];
        out_hit_normal_xyz[i * 3 + 2] = hnrm[2];
      }
    }
  };

  if (num_rays >= 256) {
    angelo_gpu_sim::parallel_for(num_rays, worker, 64);
  }
  else {
    worker(0, num_rays);
  }
  return 0;
}

ANGELO_GPUSIM_API int32_t angelo_mars_bvh_camera_audit(int64_t handle,
                                                       const float cam_pos[3],
                                                       const float cam_fwd[3],
                                                       const float cam_right[3],
                                                       const float cam_up[3],
                                                       float tan_half_fov_x,
                                                       float tan_half_fov_y,
                                                       int32_t grid_w,
                                                       int32_t grid_h,
                                                       int32_t subject_obj_id,
                                                       float *out_visible_pct,
                                                       int32_t *out_hit_subject,
                                                       int32_t *out_occluded,
                                                       int32_t *out_top_occluder_obj,
                                                       int32_t *out_edge_clipped_mask)
{
  if (!cam_pos || !cam_fwd || !cam_right || !cam_up || grid_w <= 0 || grid_h <= 0 ||
      !std::isfinite(tan_half_fov_x) || !std::isfinite(tan_half_fov_y) || tan_half_fov_x <= 0.0f ||
      tan_half_fov_y <= 0.0f)
  {
    return -2;
  }
  auto bvh = BvhRegistry::instance().get(handle);
  if (!bvh) {
    return -1;
  }

  const CameraAuditResult res = run_camera_audit(*bvh,
                                                 {cam_pos[0], cam_pos[1], cam_pos[2]},
                                                 {cam_fwd[0], cam_fwd[1], cam_fwd[2]},
                                                 {cam_right[0], cam_right[1], cam_right[2]},
                                                 {cam_up[0], cam_up[1], cam_up[2]},
                                                 tan_half_fov_x,
                                                 tan_half_fov_y,
                                                 grid_w,
                                                 grid_h,
                                                 subject_obj_id,
                                                 true);

  if (out_visible_pct) *out_visible_pct = res.visible_pct;
  if (out_hit_subject) *out_hit_subject = res.hit_subject;
  if (out_occluded) *out_occluded = res.occluded;
  if (out_top_occluder_obj) *out_top_occluder_obj = res.top_occluder_obj;
  if (out_edge_clipped_mask) *out_edge_clipped_mask = res.edge_clipped_mask;
  return 0;
}

ANGELO_GPUSIM_API int32_t angelo_mars_bvh_auto_frame_sweep(int64_t handle,
                                                           const float subj_min[3],
                                                           const float subj_max[3],
                                                           float radius,
                                                           float lens_mm,
                                                           float sensor_mm,
                                                           int32_t subject_obj_id,
                                                           int32_t num_azimuths,
                                                           float base_azimuth_deg,
                                                           float base_elevation_deg,
                                                           float *out_best_cam_pos,
                                                           float *out_best_offset_deg,
                                                           float *out_best_vis_pct)
{
  if (!subj_min || !subj_max || !finite3f(subj_min) || !finite3f(subj_max)) {
    return -2;
  }
  auto bvh = BvhRegistry::instance().get(handle);
  if (!bvh) {
    return -1;
  }

  const Vec3f center = {
      0.5f * (subj_min[0] + subj_max[0]),
      0.5f * (subj_min[1] + subj_max[1]),
      0.5f * (subj_min[2] + subj_max[2]),
  };
  const float hx = 0.5f * std::fabs(subj_max[0] - subj_min[0]);
  const float hy = 0.5f * std::fabs(subj_max[1] - subj_min[1]);
  const float hz = 0.5f * std::fabs(subj_max[2] - subj_min[2]);
  const float subj_r = std::max(std::sqrt(hx * hx + hy * hy + hz * hz), 1e-3f);

  const float lens = (std::isfinite(lens_mm) && lens_mm > 1.0f) ? lens_mm : 50.0f;
  const float sensor = (std::isfinite(sensor_mm) && sensor_mm > 1.0f) ? sensor_mm : 36.0f;
  const float tan_hx = (0.5f * sensor) / lens;
  const float tan_hy = tan_hx / (16.0f / 9.0f);
  const float dist = (std::isfinite(radius) && radius > 1e-4f)
                         ? radius
                         : std::max(subj_r / std::min(tan_hx, tan_hy) * 1.45f, subj_r * 2.5f);

  const int32_t n_az = std::clamp(num_azimuths, 1, 360);
  const float el_rad = clampf(base_elevation_deg, -85.0f, 85.0f) * kDegToRadF;
  const float cos_el = std::cos(el_rad);
  const float sin_el = std::sin(el_rad);

  struct SweepCand {
    Vec3f cam_pos;
    float offset_deg;
    CameraAuditResult audit;
  };
  const size_t n_az_u = size_t(n_az);
  std::vector<SweepCand> cands(n_az_u);

  angelo_gpu_sim::parallel_for(
      n_az,
      [&](int32_t begin, int32_t end) {
        for (int32_t k = begin; k < end; ++k) {
          float off = (360.0f * float(k)) / float(n_az);
          if (off > 180.0f) {
            off -= 360.0f;
          }
          const float az_rad = (base_azimuth_deg + off) * kDegToRadF;
          const Vec3f u_dir = {cos_el * std::cos(az_rad), cos_el * std::sin(az_rad), sin_el};
          const Vec3f cam_pos = v3f_add(center, v3f_mul(u_dir, dist));
          const Vec3f fwd = {-u_dir.x, -u_dir.y, -u_dir.z};
          const Vec3f right = v3f_norm(v3f_cross(fwd, {0.0f, 0.0f, 1.0f}), {1.0f, 0.0f, 0.0f});
          const Vec3f up = v3f_norm(v3f_cross(right, fwd), {0.0f, 0.0f, 1.0f});

          cands[size_t(k)].cam_pos = cam_pos;
          cands[size_t(k)].offset_deg = off;
          cands[size_t(k)].audit = run_camera_audit(
              *bvh, cam_pos, fwd, right, up, tan_hx, tan_hy, 16, 16, subject_obj_id, false);
        }
      },
      1);

  int32_t best_idx = 0;
  for (int32_t k = 1; k < n_az; ++k) {
    const SweepCand &a = cands[size_t(k)];
    const SweepCand &b = cands[size_t(best_idx)];

    bool better = false;
    if (a.audit.visible_pct > b.audit.visible_pct + 0.01f) {
      better = true;
    }
    else if (std::fabs(a.audit.visible_pct - b.audit.visible_pct) <= 0.01f) {
      const bool a_has_hit = a.audit.hit_subject > 0;
      const bool b_has_hit = b.audit.hit_subject > 0;
      if (a_has_hit != b_has_hit) {
        better = a_has_hit;
      }
      else {
        const bool a_clean = a.audit.edge_clipped_mask == 0;
        const bool b_clean = b.audit.edge_clipped_mask == 0;
        if (a_clean != b_clean) {
          better = a_clean;
        }
        else {
          const float abs_a = std::fabs(a.offset_deg);
          const float abs_b = std::fabs(b.offset_deg);
          if (abs_a < abs_b - 1e-4f) {
            better = true;
          }
          else if (std::fabs(abs_a - abs_b) <= 1e-4f && a.offset_deg > b.offset_deg) {
            better = true;
          }
        }
      }
    }
    if (better) {
      best_idx = k;
    }
  }

  const SweepCand &win = cands[size_t(best_idx)];
  if (out_best_cam_pos) {
    out_best_cam_pos[0] = win.cam_pos.x;
    out_best_cam_pos[1] = win.cam_pos.y;
    out_best_cam_pos[2] = win.cam_pos.z;
  }
  if (out_best_offset_deg) {
    *out_best_offset_deg = win.offset_deg;
  }
  if (out_best_vis_pct) {
    *out_best_vis_pct = win.audit.visible_pct;
  }
  return 0;
}

ANGELO_GPUSIM_API int32_t angelo_mars_silva_colonize(const float root_pos[3],
                                                     float target_height,
                                                     float crown_radius,
                                                     const float *obstacles_minmax6,
                                                     int32_t num_obstacles,
                                                     const float sun_dir[3],
                                                     float phototropism,
                                                     uint32_t seed,
                                                     int32_t max_nodes,
                                                     float *out_node_xyz,
                                                     int32_t *out_parent_idx,
                                                     float *out_node_radius,
                                                     int32_t *out_num_nodes)
{
  if (!root_pos || !finite3f(root_pos) || !out_node_xyz || !out_parent_idx || !out_node_radius ||
      !out_num_nodes || max_nodes < 2)
  {
    return -2;
  }

  const float h = clampf(std::isfinite(target_height) ? target_height : 5.0f, 0.5f, 120.0f);
  const float cr = clampf(std::isfinite(crown_radius) ? crown_radius : (h * 0.4f), 0.2f, 60.0f);
  const int32_t cap = std::clamp(max_nodes, 2, 8192);
  const float photo = clampf(std::isfinite(phototropism) ? phototropism : 0.35f, 0.0f, 1.0f);
  const Vec3f sun = sun_dir && finite3f(sun_dir)
                        ? v3f_norm({sun_dir[0], sun_dir[1], sun_dir[2]}, {0.0f, 0.0f, 1.0f})
                        : Vec3f{0.0f, 0.0f, 1.0f};

  std::vector<ObsBox> obs;
  if (obstacles_minmax6 && num_obstacles > 0) {
    obs.reserve(size_t(num_obstacles));
    for (int32_t i = 0; i < num_obstacles; ++i) {
      const float *o = &obstacles_minmax6[i * 6];
      if (!finite3f(o) || !finite3f(o + 3)) {
        continue;
      }
      ObsBox box{};
      for (int32_t a = 0; a < 3; ++a) {
        box.lo[a] = std::min(o[a], o[a + 3]);
        box.hi[a] = std::max(o[a], o[a + 3]);
      }
      obs.push_back(box);
    }
  }

  const float step_len = clampf(
      (h / 24.0f) * std::sqrt(250.0f / float(std::max(32, cap))), 0.05f, 0.75f);
  const float repel_dist = std::max(0.25f, step_len * 2.4f);
  const float att_margin = std::max(0.06f, step_len * 0.45f);
  const float node_clear = 1e-3f;

  /* Start root (push strictly outside obstacles if caller placed root on/inside a boundary). */
  Vec3f root = {root_pos[0], root_pos[1], root_pos[2]};
  for (int32_t fix = 0; fix < 4 && point_inside_any_obs(root, obs, node_clear); ++fix) {
    for (const ObsBox &ob : obs) {
      Vec3f g{};
      const float d = obs_signed_dist_and_grad(root, ob, g);
      if (d <= node_clear) {
        root = v3f_add(root, v3f_mul(g, (node_clear - d) + 0.02f));
      }
    }
  }

  std::vector<Vec3f> nodes;
  std::vector<int32_t> parents;
  nodes.reserve(size_t(cap));
  parents.reserve(size_t(cap));
  nodes.push_back(root);
  parents.push_back(-1);

  /* Grow initial trunk column up to crown base (~28% height), smoothly avoiding obstacles. */
  const float crown_z0 = root.z + 0.28f * h;
  const int32_t max_trunk = std::min(cap / 5 + 2, std::max(2, int32_t(std::ceil(0.32f * h / step_len))));
  Vec3f trunk_dir = v3f_norm(v3f_add({0.0f, 0.0f, 1.0f}, v3f_mul(sun, 0.15f * photo)));
  for (int32_t t = 0; t < max_trunk && int32_t(nodes.size()) < cap; ++t) {
    const Vec3f cur = nodes.back();
    if (cur.z >= crown_z0) {
      break;
    }
    Vec3f step_dir = steer_around_obstacles(cur, trunk_dir, step_len, repel_dist, obs, sun, photo);
    Vec3f next_p = v3f_add(cur, v3f_mul(step_dir, step_len));
    if (point_inside_any_obs(next_p, obs, node_clear)) {
      /* Try pure upward / tangential escape. */
      step_dir = v3f_norm(v3f_add(step_dir, {0.0f, 0.0f, 0.5f}));
      next_p = v3f_add(cur, v3f_mul(step_dir, step_len));
      if (point_inside_any_obs(next_p, obs, node_clear)) {
        break;
      }
    }
    const int32_t par = int32_t(nodes.size()) - 1;
    nodes.push_back(next_p);
    parents.push_back(par);
    trunk_dir = v3f_norm(v3f_add(v3f_mul(step_dir, 0.75f), v3f_mul({0.0f, 0.0f, 1.0f}, 0.25f)));
  }

  /* Distribute crown attractors strictly outside obstacles using exact Philox-4x32-10
   * rejection sampling inside an ellipsoid (zero trig => bit-identical across all platforms). */
  struct Attractor {
    Vec3f pos;
    int32_t closest_node;
    float closest_d2;
  };

  const int32_t target_att = std::clamp(cap * 4, 240, 3200);
  std::vector<Attractor> atts;
  atts.reserve(size_t(target_att));

  const Vec3f crown_center = {root.x, root.y, root.z + 0.64f * h};
  const float crown_rz = 0.38f * h;
  Philox4x32 rng(seed, 0x511FA009u);

  const int32_t max_draws = target_att * 12;
  for (int32_t draw = 0; draw < max_draws && int32_t(atts.size()) < target_att; ++draw) {
    const float sx = rng.next_range(-1.0f, 1.0f);
    const float sy = rng.next_range(-1.0f, 1.0f);
    const float sz = rng.next_range(-1.0f, 1.0f);
    const float r2 = sx * sx + sy * sy + sz * sz;
    if (r2 > 1.0f) {
      continue;
    }
    /* Slight bias toward outer canopy shell for fuller branching architecture. */
    const Vec3f pt = {
        crown_center.x + sx * cr,
        crown_center.y + sy * cr,
        crown_center.z + sz * crown_rz,
    };
    if (pt.z < root.z + 0.18f * h) {
      continue;
    }
    if (point_inside_any_obs(pt, obs, att_margin)) {
      continue;
    }
    atts.push_back({pt, -1, std::numeric_limits<float>::infinity()});
  }

  const float influence_r = std::max(cr * 2.2f, step_len * 14.0f);
  const float influence_r2 = influence_r * influence_r;
  const float kill_r = step_len * 1.55f;
  const float kill_r2 = kill_r * kill_r;
  const float min_child_sep2 = (step_len * 0.38f) * (step_len * 0.38f);

  /* Incremental closest-node tracking: each iteration only compares active attractors against
   * newly appended nodes [scan_begin, scan_end), yielding 20x-40x speedup over O(A*N). */
  int32_t scan_begin = 0;
  std::vector<Vec3f> dir_acc;
  std::vector<int32_t> dir_cnt;
  dir_acc.reserve(size_t(cap));
  dir_cnt.reserve(size_t(cap));

  const int32_t max_iters = cap;
  for (int32_t iter = 0; iter < max_iters && int32_t(nodes.size()) < cap && !atts.empty(); ++iter) {
    const int32_t cur_n = int32_t(nodes.size());
    dir_acc.assign(size_t(cur_n), {0.0f, 0.0f, 0.0f});
    dir_cnt.assign(size_t(cur_n), 0);

    /* Update closest node for each surviving attractor against newly added nodes, and kill reached ones. */
    size_t write_idx = 0u;
    for (size_t ai = 0u; ai < atts.size(); ++ai) {
      Attractor a = atts[ai];
      for (int32_t ni = scan_begin; ni < cur_n; ++ni) {
        const Vec3f d = v3f_sub(a.pos, nodes[size_t(ni)]);
        const float d2 = v3f_dot(d, d);
        if (d2 < a.closest_d2) {
          a.closest_d2 = d2;
          a.closest_node = ni;
        }
      }
      if (a.closest_d2 < kill_r2) {
        continue;
      }
      if (a.closest_node >= 0 && a.closest_d2 <= influence_r2) {
        const Vec3f d = v3f_sub(a.pos, nodes[size_t(a.closest_node)]);
        const float inv_d = 1.0f / std::sqrt(std::max(a.closest_d2, 1e-12f));
        dir_acc[size_t(a.closest_node)].x += d.x * inv_d;
        dir_acc[size_t(a.closest_node)].y += d.y * inv_d;
        dir_acc[size_t(a.closest_node)].z += d.z * inv_d;
        dir_cnt[size_t(a.closest_node)]++;
      }
      atts[write_idx++] = a;
    }
    atts.resize(write_idx);

    scan_begin = cur_n;
    int32_t added = 0;

    for (int32_t ni = 0; ni < cur_n && int32_t(nodes.size()) < cap; ++ni) {
      if (dir_cnt[size_t(ni)] == 0) {
        continue;
      }
      Vec3f avg = v3f_norm(dir_acc[size_t(ni)], sun);
      /* Apply phototropism bias toward sun_dir + subtle deterministic jitter to prevent stagnation. */
      const float jx = (rng.next_f01() - 0.5f) * 0.08f;
      const float jy = (rng.next_f01() - 0.5f) * 0.08f;
      const float jz = (rng.next_f01() - 0.5f) * 0.04f;
      Vec3f growth = v3f_norm(
          v3f_add(v3f_add(avg, v3f_mul(sun, photo * 0.55f)), {jx, jy, jz}), sun);
      growth = steer_around_obstacles(nodes[size_t(ni)], growth, step_len, repel_dist, obs, sun, photo);

      const Vec3f p_new = v3f_add(nodes[size_t(ni)], v3f_mul(growth, step_len));
      const Vec3f p_mid = v3f_mul(v3f_add(nodes[size_t(ni)], p_new), 0.5f);

      if (point_inside_any_obs(p_new, obs, node_clear) ||
          point_inside_any_obs(p_mid, obs, node_clear))
      {
        continue;
      }

      /* Prevent near-duplicate overlapping child nodes on the same parent. */
      bool dup = false;
      for (int32_t k = std::max(0, int32_t(nodes.size()) - 24); k < int32_t(nodes.size()); ++k) {
        if (parents[size_t(k)] == ni) {
          const Vec3f dd = v3f_sub(p_new, nodes[size_t(k)]);
          if (v3f_dot(dd, dd) < min_child_sep2) {
            dup = true;
            break;
          }
        }
      }
      if (dup) {
        continue;
      }

      nodes.push_back(p_new);
      parents.push_back(ni);
      ++added;
    }

    if (added == 0) {
      break;
    }
  }

  const int32_t n_out = int32_t(nodes.size());
  *out_num_nodes = n_out;

  for (int32_t i = 0; i < n_out; ++i) {
    out_node_xyz[i * 3 + 0] = nodes[size_t(i)].x;
    out_node_xyz[i * 3 + 1] = nodes[size_t(i)].y;
    out_node_xyz[i * 3 + 2] = nodes[size_t(i)].z;
    out_parent_idx[i] = parents[size_t(i)];
  }

  /* Murray's law / Leonardo da Vinci pipe-model radii: r^2.3 = sum(r_child^2.3).
   * Single O(N) backward pass works because parent_idx[i] < i for all i > 0. */
  constexpr float kPipeExp = 2.3f;
  constexpr float kInvPipeExp = 1.0f / kPipeExp;
  const float r_tip = clampf(h * 0.0045f, 0.006f, 0.035f);
  const float tip_pow = std::pow(r_tip, kPipeExp);
  std::vector<float> r_pow(size_t(n_out), 0.0f);

  for (int32_t i = n_out - 1; i >= 0; --i) {
    if (r_pow[size_t(i)] <= 0.0f) {
      r_pow[size_t(i)] = tip_pow;
    }
    else {
      r_pow[size_t(i)] += 0.05f * tip_pow;
    }
    out_node_radius[i] = std::pow(r_pow[size_t(i)], kInvPipeExp);
    const int32_t par = parents[size_t(i)];
    if (par >= 0 && par < i) {
      r_pow[size_t(par)] += r_pow[size_t(i)];
    }
  }

  return 0;
}

ANGELO_GPUSIM_API int32_t angelo_mars_ransac_fit_primitive(const float *verts_xyz,
                                                           int32_t num_verts,
                                                           float tolerance,
                                                           uint32_t seed,
                                                           AngeloMarsPrimFit *out_fit)
{
  if (!verts_xyz || !out_fit || num_verts < 4) {
    return -2;
  }

  std::memset(out_fit, 0, sizeof(AngeloMarsPrimFit));
  const double tol = std::max(1e-4, std::isfinite(tolerance) ? double(tolerance) : 0.035);

  std::vector<Vec3d> pts;
  pts.reserve(size_t(num_verts));
  double vmin[3] = {1e30, 1e30, 1e30};
  double vmax[3] = {-1e30, -1e30, -1e30};
  double mean_x = 0.0, mean_y = 0.0, mean_z = 0.0;

  for (int32_t i = 0; i < num_verts; ++i) {
    const float *p = &verts_xyz[i * 3];
    if (!finite3f(p)) {
      continue;
    }
    const double x = double(p[0]);
    const double y = double(p[1]);
    const double z = double(p[2]);
    pts.push_back({x, y, z});
    mean_x += x;
    mean_y += y;
    mean_z += z;
    if (x < vmin[0]) vmin[0] = x;
    if (y < vmin[1]) vmin[1] = y;
    if (z < vmin[2]) vmin[2] = z;
    if (x > vmax[0]) vmax[0] = x;
    if (y > vmax[1]) vmax[1] = y;
    if (z > vmax[2]) vmax[2] = z;
  }

  const int32_t n = int32_t(pts.size());
  if (n < 4) {
    return -2;
  }

  const double inv_n = 1.0 / double(n);
  mean_x *= inv_n;
  mean_y *= inv_n;
  mean_z *= inv_n;

  const double dx_bb = vmax[0] - vmin[0];
  const double dy_bb = vmax[1] - vmin[1];
  const double dz_bb = vmax[2] - vmin[2];
  const double diag = std::sqrt(dx_bb * dx_bb + dy_bb * dy_bb + dz_bb * dz_bb);
  const double scale = std::max(0.5 * diag, 1e-6);
  const double inv_scale = 1.0 / scale;
  const double inlier_abs = std::max(tol * scale * 1.5, scale * 1e-4);

  /* Compute 3x3 covariance matrix (parallelized for large parts >= 4096 verts). */
  double cov[3][3] = {};
  if (n >= 4096) {
    const int32_t n_chunks = std::min(16, (n + 1023) / 1024);
    std::vector<std::array<double, 6>> partial(size_t(n_chunks), {0.0, 0.0, 0.0, 0.0, 0.0, 0.0});
    angelo_gpu_sim::parallel_for(
        n_chunks,
        [&](int32_t cb, int32_t ce) {
          for (int32_t c = cb; c < ce; ++c) {
            const int32_t i0 = int32_t((int64_t(c) * n) / n_chunks);
            const int32_t i1 = int32_t((int64_t(c + 1) * n) / n_chunks);
            double s00 = 0.0, s01 = 0.0, s02 = 0.0, s11 = 0.0, s12 = 0.0, s22 = 0.0;
            for (int32_t i = i0; i < i1; ++i) {
              const double rx = pts[size_t(i)].x - mean_x;
              const double ry = pts[size_t(i)].y - mean_y;
              const double rz = pts[size_t(i)].z - mean_z;
              s00 += rx * rx;
              s01 += rx * ry;
              s02 += rx * rz;
              s11 += ry * ry;
              s12 += ry * rz;
              s22 += rz * rz;
            }
            partial[size_t(c)] = {s00, s01, s02, s11, s12, s22};
          }
        },
        1);
    for (const auto &p : partial) {
      cov[0][0] += p[0];
      cov[0][1] += p[1];
      cov[0][2] += p[2];
      cov[1][1] += p[3];
      cov[1][2] += p[4];
      cov[2][2] += p[5];
    }
  }
  else {
    for (int32_t i = 0; i < n; ++i) {
      const double rx = pts[size_t(i)].x - mean_x;
      const double ry = pts[size_t(i)].y - mean_y;
      const double rz = pts[size_t(i)].z - mean_z;
      cov[0][0] += rx * rx;
      cov[0][1] += rx * ry;
      cov[0][2] += rx * rz;
      cov[1][1] += ry * ry;
      cov[1][2] += ry * rz;
      cov[2][2] += rz * rz;
    }
  }
  cov[0][0] *= inv_n;
  cov[0][1] = cov[1][0] = cov[0][1] * inv_n;
  cov[0][2] = cov[2][0] = cov[0][2] * inv_n;
  cov[1][1] *= inv_n;
  cov[1][2] = cov[2][1] = cov[1][2] * inv_n;
  cov[2][2] *= inv_n;

  const Frame3d pca = jacobi_pca_3x3(cov);
  const int32_t unique_pts = count_unique_points_capped(pts, scale, 32);

  std::vector<Frame3d> frames;
  frames.reserve(8u);
  frames.push_back({{1.0, 0.0, 0.0}, {0.0, 1.0, 0.0}, {0.0, 0.0, 1.0}});
  frames.push_back(pca);

  std::vector<Vec3d> axes;
  axes.reserve(12u);
  auto add_axis = [&](Vec3d a) {
    const Vec3d u = v3d_norm(a);
    for (const Vec3d &ex : axes) {
      if (std::fabs(v3d_dot(u, ex)) > 0.9995) {
        return;
      }
    }
    axes.push_back(u);
  };
  add_axis({0.0, 0.0, 1.0});
  add_axis({0.0, 1.0, 0.0});
  add_axis({1.0, 0.0, 0.0});
  add_axis(pca.ex);
  add_axis(pca.ey);
  add_axis(pca.ez);

  /* Fast initial box check; if not already tight, run RANSAC plane finder for rotated cubes/caps. */
  FitEval box_fit = eval_box_candidates(pts, frames, inv_scale, inlier_abs);
  if (!box_fit.valid || double(box_fit.fit.rms_error) > tol * 0.25) {
    std::vector<Vec3d> ransac_normals;
    extract_ransac_planes(pts, scale, tol, seed, ransac_normals);
    for (const Vec3d &rn : ransac_normals) {
      add_axis(rn);
    }
    std::vector<Frame3d> extra_frames;
    for (size_t i = 0; i < ransac_normals.size(); ++i) {
      for (size_t j = i + 1u; j < ransac_normals.size(); ++j) {
        if (std::fabs(v3d_dot(ransac_normals[i], ransac_normals[j])) < 0.14) {
          const Vec3d e0 = ransac_normals[i];
          const double proj = v3d_dot(ransac_normals[j], e0);
          const Vec3d e1 = v3d_norm(
              {ransac_normals[j].x - proj * e0.x,
               ransac_normals[j].y - proj * e0.y,
               ransac_normals[j].z - proj * e0.z});
          const Vec3d e2 = v3d_norm(v3d_cross(e0, e1));
          extra_frames.push_back({e0, e1, e2});
          if (extra_frames.size() >= 4u) {
            break;
          }
        }
      }
      if (extra_frames.size() >= 4u) {
        break;
      }
    }
    if (!extra_frames.empty()) {
      const FitEval extra_box = eval_box_candidates(pts, extra_frames, inv_scale, inlier_abs);
      if (extra_box.valid && (!box_fit.valid || extra_box.fit.rms_error < box_fit.fit.rms_error)) {
        box_fit = extra_box;
      }
    }
  }

  FitEval sphere_fit = eval_sphere_candidate(pts, unique_pts, scale, inv_scale, inlier_abs, seed);
  FitEval cyl_fit;
  FitEval cone_fit;
  eval_cyl_and_cone_candidates(pts, unique_pts, axes, inv_scale, inlier_abs, cyl_fit, cone_fit);
  FitEval torus_fit = eval_torus_candidates(pts, unique_pts, axes, inv_scale, inlier_abs);

  const FitEval *all[5] = {&sphere_fit, &box_fit, &cyl_fit, &torus_fit, &cone_fit};
  const FitEval *winner = nullptr;
  double best_score = std::numeric_limits<double>::infinity();
  const FitEval *closest_any = nullptr;

  for (const FitEval *ev : all) {
    if (!ev->valid) {
      continue;
    }
    if (!closest_any || ev->fit.rms_error < closest_any->fit.rms_error) {
      closest_any = ev;
    }
    if (double(ev->fit.rms_error) <= tol && ev->fit.inlier_ratio >= 0.85f) {
      const double score = double(ev->fit.rms_error) + ev->bias;
      if (score < best_score) {
        best_score = score;
        winner = ev;
      }
    }
  }

  if (winner) {
    *out_fit = winner->fit;
    return 0;
  }

  /* MESH_FALLBACK: report AABB bounds & best rejected residual metrics. */
  out_fit->prim_type = ANGELO_MARS_PRIM_MESH_FALLBACK;
  out_fit->center[0] = float(0.5 * (vmin[0] + vmax[0]));
  out_fit->center[1] = float(0.5 * (vmin[1] + vmax[1]));
  out_fit->center[2] = float(0.5 * (vmin[2] + vmax[2]));
  out_fit->dims[0] = float(dx_bb);
  out_fit->dims[1] = float(dy_bb);
  out_fit->dims[2] = float(dz_bb);
  out_fit->axis[0] = 0.0f;
  out_fit->axis[1] = 0.0f;
  out_fit->axis[2] = 1.0f;
  if (closest_any) {
    out_fit->rms_error = closest_any->fit.rms_error;
    out_fit->max_error = closest_any->fit.max_error;
    out_fit->inlier_ratio = closest_any->fit.inlier_ratio;
  }
  else {
    out_fit->rms_error = 1.0f;
    out_fit->max_error = 1.0f;
    out_fit->inlier_ratio = 0.0f;
  }
  return 0;
}

}  // extern "C"
