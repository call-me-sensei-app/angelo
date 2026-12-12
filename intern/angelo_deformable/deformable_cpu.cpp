/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "deformable_internal.h"

#include <algorithm>
#include <atomic>
#include <chrono>
#include <condition_variable>
#include <cstdio>
#include <cstring>
#include <exception>
#include <mutex>
#include <numeric>
#include <thread>
#include <type_traits>
#include <unordered_map>
#include <utility>

#if defined(__APPLE__) && !defined(ANGELO_DEF_NO_APPLE_ACCEL)
#  define ANGELO_DEF_HAS_APPLE 1
#  define ACCELERATE_NEW_LAPACK
#  include <Accelerate/Accelerate.h>
#  include <dispatch/dispatch.h>
#endif

namespace angelo_def {

namespace {

constexpr float kMinLogScale = -20.0f;
constexpr float kInvSqrt2 = 0.7071067811865475244f;

#if !defined(ANGELO_DEF_HAS_APPLE)
class PersistentThreadPool {
 public:
  using Thunk = void (*)(void *, int32_t, int32_t);

  PersistentThreadPool() {
    const int32_t hw = std::max<int32_t>(
        1, std::min<int32_t>(64, static_cast<int32_t>(std::thread::hardware_concurrency())));
    total_threads_ = 1;
    try {
      workers_.reserve(static_cast<size_t>(hw > 1 ? hw - 1 : 0));
      for (int32_t idx = 1; idx < hw; ++idx) {
        workers_.emplace_back([this, idx]() { worker_loop(idx); });
      }
      total_threads_ = hw;
    } catch (...) {
      {
        std::lock_guard<std::mutex> lk(mu_);
        stop_ = true;
      }
      cv_work_.notify_all();
      for (auto &w : workers_) {
        if (w.joinable()) w.join();
      }
      workers_.clear();
      total_threads_ = 1;
    }
  }

  ~PersistentThreadPool() {
    {
      std::lock_guard<std::mutex> lk(mu_);
      stop_ = true;
    }
    cv_work_.notify_all();
    for (auto &w : workers_) {
      if (w.joinable()) w.join();
    }
  }

  PersistentThreadPool(const PersistentThreadPool &) = delete;
  PersistentThreadPool &operator=(const PersistentThreadPool &) = delete;

  template<typename Fn>
  void parallel_for(int32_t count, int32_t min_chunk, Fn &&fn) {
    if (total_threads_ <= 1 || in_worker_) {
      fn(0, count);
      return;
    }
    const int32_t eff_min = std::max<int32_t>(1, min_chunk);
    const int32_t n_threads = std::min<int32_t>(
        total_threads_, (count + eff_min - 1) / eff_min);
    if (n_threads <= 1) {
      fn(0, count);
      return;
    }
    const int32_t chunk = (count + n_threads - 1) / n_threads;
    const int32_t n_active = std::min<int32_t>(n_threads, (count + chunk - 1) / chunk);
    if (n_active <= 1) {
      fn(0, count);
      return;
    }

    std::lock_guard<std::mutex> dispatch_lk(dispatch_mu_);
    using FnType = std::remove_reference_t<Fn>;
    FnType *fn_ptr = &fn;
    {
      std::lock_guard<std::mutex> lk(mu_);
      job_ctx_ = const_cast<void *>(static_cast<const void *>(fn_ptr));
      job_thunk_ = [](void *ctx, int32_t beg, int32_t end) {
        (*static_cast<FnType *>(ctx))(beg, end);
      };
      job_count_ = count;
      job_chunk_ = chunk;
      job_active_ = n_active;
      pending_workers_ = n_active - 1;
      worker_exc_ = nullptr;
      ++job_gen_;
    }
    cv_work_.notify_all();

    std::exception_ptr main_exc = nullptr;
    try {
      fn(0, std::min<int32_t>(count, chunk));
    } catch (...) {
      main_exc = std::current_exception();
    }

    std::exception_ptr exc_to_rethrow = main_exc;
    {
      std::unique_lock<std::mutex> lk(mu_);
      cv_done_.wait(lk, [&]() { return pending_workers_ == 0; });
      if (!exc_to_rethrow && worker_exc_) {
        exc_to_rethrow = worker_exc_;
      }
      job_thunk_ = nullptr;
      job_ctx_ = nullptr;
      job_active_ = 0;
    }
    if (exc_to_rethrow) {
      std::rethrow_exception(exc_to_rethrow);
    }
  }

 private:
  void worker_loop(int32_t worker_idx) {
    in_worker_ = true;
    uint64_t seen_gen = 0;
    for (;;) {
      Thunk thunk = nullptr;
      void *ctx = nullptr;
      int32_t beg = 0;
      int32_t end = 0;
      {
        std::unique_lock<std::mutex> lk(mu_);
        cv_work_.wait(lk, [&]() { return stop_ || job_gen_ != seen_gen; });
        if (stop_) return;
        seen_gen = job_gen_;
        if (worker_idx >= job_active_) {
          continue;
        }
        thunk = job_thunk_;
        ctx = job_ctx_;
        beg = worker_idx * job_chunk_;
        end = std::min<int32_t>(job_count_, beg + job_chunk_);
      }
      std::exception_ptr local_exc = nullptr;
      if (thunk != nullptr && beg < end) {
        try {
          thunk(ctx, beg, end);
        } catch (...) {
          local_exc = std::current_exception();
        }
      }
      {
        std::lock_guard<std::mutex> lk(mu_);
        if (local_exc && !worker_exc_) {
          worker_exc_ = local_exc;
        }
        if (--pending_workers_ == 0) {
          cv_done_.notify_one();
        }
      }
    }
  }

  static thread_local bool in_worker_;
  int32_t total_threads_ = 1;
  std::vector<std::thread> workers_;
  std::mutex dispatch_mu_;
  std::mutex mu_;
  std::condition_variable cv_work_;
  std::condition_variable cv_done_;
  Thunk job_thunk_ = nullptr;
  void *job_ctx_ = nullptr;
  int32_t job_count_ = 0;
  int32_t job_chunk_ = 0;
  int32_t job_active_ = 0;
  int32_t pending_workers_ = 0;
  uint64_t job_gen_ = 0;
  bool stop_ = false;
  std::exception_ptr worker_exc_ = nullptr;
};

thread_local bool PersistentThreadPool::in_worker_ = false;

PersistentThreadPool &shared_thread_pool() {
  static PersistentThreadPool pool;
  return pool;
}
#endif

template<typename Fn>
void parallel_for_chunks(int32_t count, int32_t min_chunk, Fn &&fn) {
  if (count <= 0) return;
  if (count <= min_chunk) {
    fn(0, count);
    return;
  }
#if defined(ANGELO_DEF_HAS_APPLE)
  const int32_t n_chunks = std::min<int32_t>(
      std::max<int32_t>(1, (count + min_chunk - 1) / min_chunk), 64);
  const int32_t chunk = (count + n_chunks - 1) / n_chunks;
  dispatch_apply(static_cast<size_t>(n_chunks),
                 dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0),
                 ^(size_t c) {
                   const int32_t beg = static_cast<int32_t>(c) * chunk;
                   const int32_t end = std::min<int32_t>(count, beg + chunk);
                   if (beg < end) fn(beg, end);
                 });
#else
  shared_thread_pool().parallel_for(count, min_chunk, std::forward<Fn>(fn));
#endif
}

/* C[M, N] = alpha * A[M, K] @ B^T[K, N] + beta * C[M, N], where B is row-major [N, K]. */
void gemm_nt(int32_t M, int32_t N, int32_t K,
             const float *A, const float *B, float *C, float beta) {
#if defined(ANGELO_DEF_HAS_APPLE)
  cblas_sgemm(CblasRowMajor, CblasNoTrans, CblasTrans,
              M, N, K, 1.0f, A, K, B, K, beta, C, N);
#else
  parallel_for_chunks(M, 32, [&](int32_t r0, int32_t r1) {
    for (int32_t i = r0; i < r1; ++i) {
      const float *ai = A + static_cast<size_t>(i) * K;
      float *ci = C + static_cast<size_t>(i) * N;
      for (int32_t j = 0; j < N; ++j) {
        const float *bj = B + static_cast<size_t>(j) * K;
        float acc = 0.0f;
        for (int32_t k = 0; k < K; ++k) acc += ai[k] * bj[k];
        ci[j] = (beta != 0.0f) ? (beta * ci[j] + acc) : acc;
      }
    }
  });
#endif
}

inline Vec3 load_v3(const float *p, int32_t idx) {
  const float *q = p + static_cast<size_t>(idx) * 3;
  return {q[0], q[1], q[2]};
}

inline void store_v3(float *p, int32_t idx, Vec3 v) {
  float *q = p + static_cast<size_t>(idx) * 3;
  q[0] = v.x; q[1] = v.y; q[2] = v.z;
}

inline void add_v3(float *p, int32_t idx, Vec3 v) {
  float *q = p + static_cast<size_t>(idx) * 3;
  q[0] += v.x; q[1] += v.y; q[2] += v.z;
}

inline Vec3 to_yup(Vec3 v) { return {v.x, v.z, -v.y}; }
inline Vec3 from_yup(Vec3 v) { return {v.x, -v.z, v.y}; }

inline float soft_clip(float x) { return 10.0f * std::tanh(x * 0.1f); }
inline float silu_f(float x) {
  float c = std::max(-40.0f, std::min(40.0f, x));
  return x / (1.0f + std::exp(-c));
}
inline float gelu_f(float x) { return 0.5f * x * (1.0f + std::erf(x * kInvSqrt2)); }

/* Closest point + barycentric coordinates on triangle (a, b, c) to point p. */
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

inline float box_dist_sq(const float bmin[3], const float bmax[3], Vec3 p) {
  float dx = std::max(0.0f, std::max(bmin[0] - p.x, p.x - bmax[0]));
  float dy = std::max(0.0f, std::max(bmin[1] - p.y, p.y - bmax[1]));
  float dz = std::max(0.0f, std::max(bmin[2] - p.z, p.z - bmax[2]));
  return dx * dx + dy * dy + dz * dz;
}

int32_t build_bvh_rec(
    std::vector<BvhNode> &nodes, std::vector<int32_t> &order,
    const std::vector<float> &verts, const std::vector<int32_t> &tris,
    int32_t begin, int32_t end) {
  const int32_t node_idx = static_cast<int32_t>(nodes.size());
  nodes.push_back({});
  float bmin[3] = {1e30f, 1e30f, 1e30f};
  float bmax[3] = {-1e30f, -1e30f, -1e30f};
  float cmin[3] = {1e30f, 1e30f, 1e30f};
  float cmax[3] = {-1e30f, -1e30f, -1e30f};

  for (int32_t i = begin; i < end; ++i) {
    const int32_t ti = order[i];
    Vec3 a = load_v3(verts.data(), tris[ti * 3 + 0]);
    Vec3 b = load_v3(verts.data(), tris[ti * 3 + 1]);
    Vec3 c = load_v3(verts.data(), tris[ti * 3 + 2]);
    float tmin[3] = {std::min({a.x, b.x, c.x}), std::min({a.y, b.y, c.y}), std::min({a.z, b.z, c.z})};
    float tmax[3] = {std::max({a.x, b.x, c.x}), std::max({a.y, b.y, c.y}), std::max({a.z, b.z, c.z})};
    float cen[3] = {(a.x + b.x + c.x) / 3.0f, (a.y + b.y + c.y) / 3.0f, (a.z + b.z + c.z) / 3.0f};
    for (int k = 0; k < 3; ++k) {
      bmin[k] = std::min(bmin[k], tmin[k]);
      bmax[k] = std::max(bmax[k], tmax[k]);
      cmin[k] = std::min(cmin[k], cen[k]);
      cmax[k] = std::max(cmax[k], cen[k]);
    }
  }
  for (int k = 0; k < 3; ++k) { nodes[node_idx].bmin[k] = bmin[k]; nodes[node_idx].bmax[k] = bmax[k]; }

  const int32_t count = end - begin;
  if (count <= 4) {
    nodes[node_idx].left = begin;
    nodes[node_idx].right = -count;
    return node_idx;
  }

  int axis = 0;
  float span = cmax[0] - cmin[0];
  if (cmax[1] - cmin[1] > span) { axis = 1; span = cmax[1] - cmin[1]; }
  if (cmax[2] - cmin[2] > span) { axis = 2; }
  const int32_t mid = (begin + end) / 2;
  std::nth_element(order.begin() + begin, order.begin() + mid, order.begin() + end,
                   [&](int32_t t1, int32_t t2) {
                     auto c_axis = [&](int32_t t) {
                       return verts[tris[t * 3 + 0] * 3 + axis] +
                              verts[tris[t * 3 + 1] * 3 + axis] +
                              verts[tris[t * 3 + 2] * 3 + axis];
                     };
                     return c_axis(t1) < c_axis(t2);
                   });
  int32_t lc = build_bvh_rec(nodes, order, verts, tris, begin, mid);
  int32_t rc = build_bvh_rec(nodes, order, verts, tris, mid, end);
  nodes[node_idx].left = lc;
  nodes[node_idx].right = rc;
  return node_idx;
}

void query_body_bvh_cpu(CoreState &st, const float *pos, float max_radius, int32_t substeps) {
  const int32_t nv = st.num_verts;
  st.body_pts.resize(static_cast<size_t>(nv) * 3);
  st.body_nrm.resize(static_cast<size_t>(nv) * 3);
  st.body_disp.resize(static_cast<size_t>(nv) * 3);
  st.body_valid.assign(nv, 0);
  if (st.col_bvh.empty() || st.col_num_tris <= 0) return;

  const float max_r2 = max_radius * max_radius;
  const bool has_prev = (st.col_prev_verts.size() == st.col_verts.size());
  const float inv_sub = 1.0f / static_cast<float>(std::max(1, substeps));

  parallel_for_chunks(nv, 64, [&](int32_t v0, int32_t v1) {
    int32_t stack[64];
    for (int32_t vi = v0; vi < v1; ++vi) {
      Vec3 p = load_v3(pos, vi);
      float best_d2 = max_r2;
      int32_t best_tri = -1;
      Vec3 best_pt = {0, 0, 0};
      float best_bary[3] = {1, 0, 0};

      int32_t sp = 0;
      stack[sp++] = 0;
      while (sp > 0) {
        const BvhNode &nd = st.col_bvh[stack[--sp]];
        if (box_dist_sq(nd.bmin, nd.bmax, p) >= best_d2) continue;
        if (nd.right < 0) {
          const int32_t start = nd.left;
          const int32_t cnt = -nd.right;
          for (int32_t k = 0; k < cnt; ++k) {
            const int32_t ti = st.col_tri_order[start + k];
            Vec3 a = load_v3(st.col_verts.data(), st.col_tris[ti * 3 + 0]);
            Vec3 b = load_v3(st.col_verts.data(), st.col_tris[ti * 3 + 1]);
            Vec3 c = load_v3(st.col_verts.data(), st.col_tris[ti * 3 + 2]);
            float bary[3];
            Vec3 cp = closest_point_tri(a, b, c, p, bary);
            float d2 = len_sq3(p - cp);
            if (d2 < best_d2) {
              best_d2 = d2;
              best_tri = ti;
              best_pt = cp;
              best_bary[0] = bary[0]; best_bary[1] = bary[1]; best_bary[2] = bary[2];
            }
          }
        } else {
          float dl = box_dist_sq(st.col_bvh[nd.left].bmin, st.col_bvh[nd.left].bmax, p);
          float dr = box_dist_sq(st.col_bvh[nd.right].bmin, st.col_bvh[nd.right].bmax, p);
          if (dl < dr) {
            if (dr < best_d2 && sp < 63) stack[sp++] = nd.right;
            if (dl < best_d2 && sp < 63) stack[sp++] = nd.left;
          } else {
            if (dl < best_d2 && sp < 63) stack[sp++] = nd.left;
            if (dr < best_d2 && sp < 63) stack[sp++] = nd.right;
          }
        }
      }
      if (best_tri >= 0) {
        const int32_t i0 = st.col_tris[best_tri * 3 + 0];
        const int32_t i1 = st.col_tris[best_tri * 3 + 1];
        const int32_t i2 = st.col_tris[best_tri * 3 + 2];
        Vec3 a = load_v3(st.col_verts.data(), i0);
        Vec3 b = load_v3(st.col_verts.data(), i1);
        Vec3 c = load_v3(st.col_verts.data(), i2);
        Vec3 fn = cross3(b - a, c - a);
        float fl = len3(fn);
        Vec3 nrm = (fl > 1e-8f) ? (fn * (1.0f / fl)) : make_v3(0, 0, 1);
        Vec3 sep = p - best_pt;
        float sl = len3(sep);
        if (sl > 1e-7f) {
          /* Orient along outward surface normal unless clearly inside; preserve triangle normal for thin shells. */
          if (dot3(sep, nrm) > 0.0f) nrm = sep * (1.0f / sl);
        }
        Vec3 disp = {0, 0, 0};
        if (has_prev) {
          Vec3 pa = load_v3(st.col_prev_verts.data(), i0);
          Vec3 pb = load_v3(st.col_prev_verts.data(), i1);
          Vec3 pc = load_v3(st.col_prev_verts.data(), i2);
          Vec3 prev_pt = pa * best_bary[0] + pb * best_bary[1] + pc * best_bary[2];
          disp = (best_pt - prev_pt) * inv_sub;
        }
        store_v3(st.body_pts.data(), vi, best_pt);
        store_v3(st.body_nrm.data(), vi, nrm);
        store_v3(st.body_disp.data(), vi, disp);
        st.body_valid[vi] = 1;
      }
    }
  });
}

inline uint64_t hash_cell(int32_t x, int32_t y, int32_t z) {
  return (static_cast<uint64_t>(static_cast<uint32_t>(x)) * 73856093ULL) ^
         (static_cast<uint64_t>(static_cast<uint32_t>(y)) * 19349663ULL) ^
         (static_cast<uint64_t>(static_cast<uint32_t>(z)) * 83492791ULL);
}

inline void contact_potential(float dist, float radius, float stiffness, float &load) {
  float pen = std::max(radius - dist, 0.0f);
  load = (pen > 0.0f) ? (stiffness * (pen / std::max(radius, 1e-6f)) * pen) : 0.0f;
}

inline Vec3 friction_grad(Vec3 rel, Vec3 normal, float load, float eps) {
  Vec3 tang = rel - normal * dot3(rel, normal);
  float d = len3(tang);
  if (d <= 1e-10f || load <= 0.0f) return {0, 0, 0};
  float ratio = std::min(d / std::max(eps, 1e-6f), 1.0f);
  float deriv = (d < eps) ? (load * ratio * (2.0f - ratio)) : load;
  Vec3 g = tang * (deriv / d);
  return g - normal * dot3(g, normal);
}

inline float plane_truncation_t(Vec3 pos, Vec3 delta, Vec3 normal, Vec3 plane_pt, float gamma, float eps) {
  float dn = dot3(delta, normal);
  if (dn >= -1e-12f) return 1.0f;
  float gap = dot3(pos - plane_pt, normal);
  if (gap <= eps) return 0.0f;
  float t = gamma * (gap - eps) / (-dn);
  return std::max(0.0f, std::min(1.0f, t));
}

} /* namespace */

void rebuild_edge_dead_mask(CoreState &st) {
  if (st.num_edges <= 0) {
    st.edge_dead.clear();
    return;
  }
  st.edge_dead.assign(static_cast<size_t>(st.num_edges), 0);
  if (st.num_tris <= 0 || st.torn_faces.empty()) return;
  bool any_torn = false;
  for (uint8_t tf : st.torn_faces) {
    if (tf != 0) {
      any_torn = true;
      break;
    }
  }
  if (!any_torn) return;
  auto edge_key = [](int32_t u, int32_t v) -> uint64_t {
    const uint32_t a = static_cast<uint32_t>(std::min(u, v));
    const uint32_t b = static_cast<uint32_t>(std::max(u, v));
    return (static_cast<uint64_t>(a) << 32) | static_cast<uint64_t>(b);
  };
  /* bit 0 = has incident triangle; bit 1 = has at least one untorn incident triangle */
  std::unordered_map<uint64_t, uint8_t> flags;
  flags.reserve(static_cast<size_t>(st.num_edges) * 2);
  for (int32_t ti = 0; ti < st.num_tris; ++ti) {
    const uint8_t bit = st.torn_faces[ti] ? 1u : 3u;
    const int32_t a = st.tris[ti * 3 + 0];
    const int32_t b = st.tris[ti * 3 + 1];
    const int32_t c = st.tris[ti * 3 + 2];
    flags[edge_key(a, b)] |= bit;
    flags[edge_key(b, c)] |= bit;
    flags[edge_key(c, a)] |= bit;
  }
  for (int32_t ei = 0; ei < st.num_edges; ++ei) {
    auto it = flags.find(edge_key(st.edges[ei * 2 + 0], st.edges[ei * 2 + 1]));
    if (it != flags.end() && it->second == 1u) {
      st.edge_dead[ei] = 1;
    }
  }
}

void build_collider_bvh(CoreState &st) {
  st.col_bvh.clear();
  st.col_tri_order.clear();
  if (st.col_num_tris <= 0 || st.col_verts.empty()) return;
  st.col_tri_order.resize(st.col_num_tris);
  std::iota(st.col_tri_order.begin(), st.col_tri_order.end(), 0);
  st.col_bvh.reserve(static_cast<size_t>(st.col_num_tris) * 2);
  build_bvh_rec(st.col_bvh, st.col_tri_order, st.col_verts, st.col_tris, 0, st.col_num_tris);
}

void detect_self_collision_pairs(CoreState &st, const float *pos, float radius) {
  st.vt_pairs.clear();
  st.ee_pairs.clear();
  if (st.num_tris <= 0 || st.num_verts <= 0) return;

  std::vector<float> spans;
  spans.reserve(static_cast<size_t>(st.num_tris));
  for (int32_t ti = 0; ti < st.num_tris; ++ti) {
    if (!st.torn_faces.empty() && st.torn_faces[ti]) continue;
    Vec3 a = load_v3(pos, st.tris[ti * 3 + 0]);
    Vec3 b = load_v3(pos, st.tris[ti * 3 + 1]);
    Vec3 c = load_v3(pos, st.tris[ti * 3 + 2]);
    float sx = std::max({a.x, b.x, c.x}) - std::min({a.x, b.x, c.x});
    float sy = std::max({a.y, b.y, c.y}) - std::min({a.y, b.y, c.y});
    float sz = std::max({a.z, b.z, c.z}) - std::min({a.z, b.z, c.z});
    spans.push_back(std::max({sx, sy, sz}));
  }
  float p90_span = 0.0f;
  if (!spans.empty()) {
    const size_t k90 = (spans.size() * 9) / 10;
    std::nth_element(spans.begin(), spans.begin() + k90, spans.end());
    p90_span = spans[k90];
  }
  const float cell = std::max(radius * 2.0f, std::max(0.008f, p90_span * 0.5f));
  const float inv_cell = 1.0f / cell;
  const float r2 = radius * radius;
  const int32_t max_pairs = 65536;
  const int32_t max_axis_span = 15; /* Up to 16 cells per axis for coarse triangles/edges. */

  std::unordered_map<uint64_t, std::vector<int32_t>> tri_grid;
  tri_grid.reserve(static_cast<size_t>(st.num_tris) * 2);
  for (int32_t ti = 0; ti < st.num_tris; ++ti) {
    if (!st.torn_faces.empty() && st.torn_faces[ti]) continue;
    Vec3 a = load_v3(pos, st.tris[ti * 3 + 0]);
    Vec3 b = load_v3(pos, st.tris[ti * 3 + 1]);
    Vec3 c = load_v3(pos, st.tris[ti * 3 + 2]);
    int32_t ix0 = static_cast<int32_t>(std::floor((std::min({a.x, b.x, c.x}) - radius) * inv_cell));
    int32_t iy0 = static_cast<int32_t>(std::floor((std::min({a.y, b.y, c.y}) - radius) * inv_cell));
    int32_t iz0 = static_cast<int32_t>(std::floor((std::min({a.z, b.z, c.z}) - radius) * inv_cell));
    int32_t ix1 = static_cast<int32_t>(std::floor((std::max({a.x, b.x, c.x}) + radius) * inv_cell));
    int32_t iy1 = static_cast<int32_t>(std::floor((std::max({a.y, b.y, c.y}) + radius) * inv_cell));
    int32_t iz1 = static_cast<int32_t>(std::floor((std::max({a.z, b.z, c.z}) + radius) * inv_cell));
    ix1 = std::min(ix1, ix0 + max_axis_span);
    iy1 = std::min(iy1, iy0 + max_axis_span);
    iz1 = std::min(iz1, iz0 + max_axis_span);
    for (int32_t x = ix0; x <= ix1; ++x)
      for (int32_t y = iy0; y <= iy1; ++y)
        for (int32_t z = iz0; z <= iz1; ++z)
          tri_grid[hash_cell(x, y, z)].push_back(ti);
  }

  for (int32_t vi = 0; vi < st.num_verts && static_cast<int32_t>(st.vt_pairs.size() / 2) < max_pairs; ++vi) {
    Vec3 p = load_v3(pos, vi);
    int32_t cx = static_cast<int32_t>(std::floor(p.x * inv_cell));
    int32_t cy = static_cast<int32_t>(std::floor(p.y * inv_cell));
    int32_t cz = static_cast<int32_t>(std::floor(p.z * inv_cell));
    auto it = tri_grid.find(hash_cell(cx, cy, cz));
    if (it == tri_grid.end()) continue;
    int32_t added = 0;
    for (int32_t ti : it->second) {
      int32_t t0 = st.tris[ti * 3 + 0], t1 = st.tris[ti * 3 + 1], t2 = st.tris[ti * 3 + 2];
      if (vi == t0 || vi == t1 || vi == t2) continue;
      Vec3 a = load_v3(pos, t0), b = load_v3(pos, t1), c = load_v3(pos, t2);
      float bary[3];
      Vec3 cp = closest_point_tri(a, b, c, p, bary);
      if (len_sq3(p - cp) < r2) {
        st.vt_pairs.push_back(vi);
        st.vt_pairs.push_back(ti);
        if (++added >= 8) break;
      }
    }
  }

  /* Edge-Edge broadphase: AABB multi-cell hashing so coarse/long crossing edges are never missed. */
  if (st.num_edges > 0) {
    std::unordered_map<uint64_t, std::vector<int32_t>> edge_grid;
    edge_grid.reserve(static_cast<size_t>(st.num_edges) * 2);
    for (int32_t ei = 0; ei < st.num_edges; ++ei) {
      if (!st.edge_dead.empty() && st.edge_dead[ei]) continue;
      Vec3 a = load_v3(pos, st.edges[ei * 2 + 0]);
      Vec3 b = load_v3(pos, st.edges[ei * 2 + 1]);
      int32_t ix0 = static_cast<int32_t>(std::floor((std::min(a.x, b.x) - radius) * inv_cell));
      int32_t iy0 = static_cast<int32_t>(std::floor((std::min(a.y, b.y) - radius) * inv_cell));
      int32_t iz0 = static_cast<int32_t>(std::floor((std::min(a.z, b.z) - radius) * inv_cell));
      int32_t ix1 = std::min(static_cast<int32_t>(std::floor((std::max(a.x, b.x) + radius) * inv_cell)), ix0 + max_axis_span);
      int32_t iy1 = std::min(static_cast<int32_t>(std::floor((std::max(a.y, b.y) + radius) * inv_cell)), iy0 + max_axis_span);
      int32_t iz1 = std::min(static_cast<int32_t>(std::floor((std::max(a.z, b.z) + radius) * inv_cell)), iz0 + max_axis_span);
      for (int32_t x = ix0; x <= ix1; ++x)
        for (int32_t y = iy0; y <= iy1; ++y)
          for (int32_t z = iz0; z <= iz1; ++z)
            edge_grid[hash_cell(x, y, z)].push_back(ei);
    }
    std::vector<int32_t> stamp(static_cast<size_t>(st.num_edges), -1);
    for (int32_t ei = 0; ei < st.num_edges && static_cast<int32_t>(st.ee_pairs.size() / 2) < max_pairs; ++ei) {
      if (!st.edge_dead.empty() && st.edge_dead[ei]) continue;
      int32_t a0 = st.edges[ei * 2 + 0], a1 = st.edges[ei * 2 + 1];
      Vec3 pa = load_v3(pos, a0), pb = load_v3(pos, a1);
      int32_t ix0 = static_cast<int32_t>(std::floor((std::min(pa.x, pb.x) - radius) * inv_cell));
      int32_t iy0 = static_cast<int32_t>(std::floor((std::min(pa.y, pb.y) - radius) * inv_cell));
      int32_t iz0 = static_cast<int32_t>(std::floor((std::min(pa.z, pb.z) - radius) * inv_cell));
      int32_t ix1 = std::min(static_cast<int32_t>(std::floor((std::max(pa.x, pb.x) + radius) * inv_cell)), ix0 + max_axis_span);
      int32_t iy1 = std::min(static_cast<int32_t>(std::floor((std::max(pa.y, pb.y) + radius) * inv_cell)), iy0 + max_axis_span);
      int32_t iz1 = std::min(static_cast<int32_t>(std::floor((std::max(pa.z, pb.z) + radius) * inv_cell)), iz0 + max_axis_span);
      int32_t added = 0;
      for (int32_t x = ix0; x <= ix1 && added < 4; ++x) {
        for (int32_t y = iy0; y <= iy1 && added < 4; ++y) {
          for (int32_t z = iz0; z <= iz1 && added < 4; ++z) {
            auto it = edge_grid.find(hash_cell(x, y, z));
            if (it == edge_grid.end()) continue;
            for (int32_t ej : it->second) {
              if (ej <= ei || stamp[ej] == ei) continue;
              stamp[ej] = ei;
              int32_t b0 = st.edges[ej * 2 + 0], b1 = st.edges[ej * 2 + 1];
              if (a0 == b0 || a0 == b1 || a1 == b0 || a1 == b1) continue;
              Vec3 pc = load_v3(pos, b0), pd = load_v3(pos, b1);
              float s = 0.0f, t = 0.0f;
              closest_edge_edge(pa, pb, pc, pd, s, t);
              Vec3 sep = (pa + (pb - pa) * s) - (pc + (pd - pc) * t);
              if (len_sq3(sep) < r2) {
                st.ee_pairs.push_back(ei);
                st.ee_pairs.push_back(ej);
                if (++added >= 4) break;
              }
            }
          }
        }
      }
    }
  }
}

int32_t cpu_neural_forward_eval(
    CoreState &st, const float *grad_cur, const float *grad_prev, const float *prev_dx,
    const float *log_scale_in, float max_log_scale, int32_t soft_attach,
    float *out_dx, float *out_log_scale) {
  if (!st.weights.valid() || st.num_verts <= 0) return -1;
  const int32_t V = st.num_verts;
  const int32_t W = 96;
  const auto &w = st.weights;

  /* 1. Compute free_rms over free vertices in Y-up coordinates (overflow-safe peak scaling). */
  float peak = 0.0f;
  int32_t free_count = 0;
  for (int32_t i = 0; i < V; ++i) {
    if (!soft_attach && st.pinned[i]) continue;
    ++free_count;
    Vec3 g = to_yup(load_v3(grad_cur, i));
    peak = std::max(peak, std::max({std::fabs(g.x), std::fabs(g.y), std::fabs(g.z)}));
  }
  const float tiny = 1.17549435e-38f;
  double sum_sq = 0.0;
  if (peak > 0.0f && free_count > 0) {
    const float inv_p = 1.0f / peak;
    for (int32_t i = 0; i < V; ++i) {
      if (!soft_attach && st.pinned[i]) continue;
      Vec3 g = to_yup(load_v3(grad_cur, i)) * inv_p;
      sum_sq += static_cast<double>(g.x) * g.x + static_cast<double>(g.y) * g.y + static_cast<double>(g.z) * g.z;
    }
  }
  const float ms = (free_count > 0) ? static_cast<float>(sum_sq / (static_cast<double>(free_count) * 3.0)) : tiny;
  const float rms = std::max(peak * std::sqrt(std::max(ms, tiny)), tiny);
  const float inv_rms = 1.0f / rms;
  const float u_scale[3] = {
      std::max(std::exp(std::max(kMinLogScale, std::min(2.0f, log_scale_in[0]))), tiny),
      std::max(std::exp(std::max(kMinLogScale, std::min(2.0f, log_scale_in[1]))), tiny),
      std::max(std::exp(std::max(kMinLogScale, std::min(2.0f, log_scale_in[2]))), tiny),
  };

  /* 2. Build [V, 9] soft-clipped features. */
  std::vector<float> feats(static_cast<size_t>(V) * 9);
  parallel_for_chunks(V, 128, [&](int32_t a, int32_t b) {
    for (int32_t i = a; i < b; ++i) {
      float *dst = feats.data() + static_cast<size_t>(i) * 9;
      if (!soft_attach && st.pinned[i]) {
        std::memset(dst, 0, sizeof(float) * 9);
      } else {
        Vec3 gc = to_yup(load_v3(grad_cur, i));
        Vec3 gp = to_yup(load_v3(grad_prev, i));
        Vec3 dx = to_yup(load_v3(prev_dx, i));
        dst[0] = soft_clip(gc.x * inv_rms); dst[1] = soft_clip(gc.y * inv_rms); dst[2] = soft_clip(gc.z * inv_rms);
        dst[3] = soft_clip(gp.x * inv_rms); dst[4] = soft_clip(gp.y * inv_rms); dst[5] = soft_clip(gp.z * inv_rms);
        dst[6] = soft_clip(dx.x / u_scale[0]); dst[7] = soft_clip(dx.y / u_scale[1]); dst[8] = soft_clip(dx.z / u_scale[2]);
      }
    }
  });

  std::vector<float> H1(static_cast<size_t>(V) * W);
  std::vector<float> H(static_cast<size_t>(V) * W);
  std::vector<float> N1(static_cast<size_t>(V) * W);
  std::vector<float> M(static_cast<size_t>(V) * W);
  std::vector<float> MLP(static_cast<size_t>(V) * (4 * W));

  auto apply_ln = [&](const float *in, float *out, const float *gamma, const float *beta) {
    parallel_for_chunks(V, 64, [&](int32_t a, int32_t b) {
      for (int32_t i = a; i < b; ++i) {
        const float *x = in + static_cast<size_t>(i) * W;
        float *y = out + static_cast<size_t>(i) * W;
        float mean = 0.0f;
        for (int32_t c = 0; c < W; ++c) mean += x[c];
        mean /= static_cast<float>(W);
        float var = 0.0f;
        for (int32_t c = 0; c < W; ++c) { float d = x[c] - mean; var += d * d; }
        float inv_std = 1.0f / std::sqrt(var / static_cast<float>(W) + 1e-5f);
        for (int32_t c = 0; c < W; ++c) y[c] = (x[c] - mean) * inv_std * gamma[c] + beta[c];
      }
    });
  };

  /* Input encoder: 9 -> 96 -> SiLU -> 96 */
  gemm_nt(V, W, 9, feats.data(), w.enc0_w.data(), H1.data(), 0.0f);
  parallel_for_chunks(V, 64, [&](int32_t a, int32_t b) {
    for (int32_t i = a; i < b; ++i) {
      float *r = H1.data() + static_cast<size_t>(i) * W;
      for (int32_t c = 0; c < W; ++c) r[c] = silu_f(r[c] + w.enc0_b[c]);
    }
  });
  gemm_nt(V, W, W, H1.data(), w.enc2_w.data(), H.data(), 0.0f);
  parallel_for_chunks(V, 64, [&](int32_t a, int32_t b) {
    for (int32_t i = a; i < b; ++i) {
      float *r = H.data() + static_cast<size_t>(i) * W;
      for (int32_t c = 0; c < W; ++c) r[c] += w.enc2_b[c];
    }
  });

  /* MeanGraphBlock: norm1 -> CSR neighbor mean -> projection + residual */
  apply_ln(H.data(), N1.data(), w.norm1_w.data(), w.norm1_b.data());
  parallel_for_chunks(V, 64, [&](int32_t a, int32_t b) {
    for (int32_t i = a; i < b; ++i) {
      float *dst = M.data() + static_cast<size_t>(i) * W;
      std::memset(dst, 0, sizeof(float) * W);
      const int32_t beg = st.csr_row_ptr[i], end = st.csr_row_ptr[i + 1];
      const float inv_deg = 1.0f / static_cast<float>(std::max(1, end - beg));
      for (int32_t e = beg; e < end; ++e) {
        const float *src = N1.data() + static_cast<size_t>(st.csr_nbrs[e]) * W;
        for (int32_t c = 0; c < W; ++c) dst[c] += src[c];
      }
      for (int32_t c = 0; c < W; ++c) dst[c] *= inv_deg;
    }
  });
  gemm_nt(V, W, W, M.data(), w.proj_w.data(), H.data(), 1.0f);
  parallel_for_chunks(V, 64, [&](int32_t a, int32_t b) {
    for (int32_t i = a; i < b; ++i) {
      float *r = H.data() + static_cast<size_t>(i) * W;
      for (int32_t c = 0; c < W; ++c) r[c] += w.proj_b[c];
    }
  });

  /* MLP block: norm2 -> 96 -> 384 -> GELU -> 96 + residual */
  apply_ln(H.data(), N1.data(), w.norm2_w.data(), w.norm2_b.data());
  gemm_nt(V, 4 * W, W, N1.data(), w.mlp0_w.data(), MLP.data(), 0.0f);
  parallel_for_chunks(V, 64, [&](int32_t a, int32_t b) {
    for (int32_t i = a; i < b; ++i) {
      float *r = MLP.data() + static_cast<size_t>(i) * (4 * W);
      for (int32_t c = 0; c < 4 * W; ++c) r[c] = gelu_f(r[c] + w.mlp0_b[c]);
    }
  });
  gemm_nt(V, W, 4 * W, MLP.data(), w.mlp2_w.data(), H.data(), 1.0f);
  parallel_for_chunks(V, 64, [&](int32_t a, int32_t b) {
    for (int32_t i = a; i < b; ++i) {
      float *r = H.data() + static_cast<size_t>(i) * W;
      for (int32_t c = 0; c < W; ++c) r[c] += w.mlp2_b[c];
    }
  });

  /* output_norm -> direction_head + pooled scale_head */
  apply_ln(H.data(), N1.data(), w.out_norm_w.data(), w.out_norm_b.data());

  /* Scale head on global mean pool */
  double pool_d[96] = {};
  for (int32_t i = 0; i < V; ++i) {
    const float *r = N1.data() + static_cast<size_t>(i) * W;
    for (int32_t c = 0; c < W; ++c) pool_d[c] += r[c];
  }
  float pooled[96];
  for (int32_t c = 0; c < W; ++c) pooled[c] = static_cast<float>(pool_d[c] / static_cast<double>(V));
  float sh0[96];
  for (int32_t o = 0; o < W; ++o) {
    float acc = w.scale0_b[o];
    const float *rw = w.scale0_w.data() + static_cast<size_t>(o) * W;
    for (int32_t c = 0; c < W; ++c) acc += pooled[c] * rw[c];
    sh0[o] = silu_f(acc);
  }
  float new_exp[3];
  for (int32_t o = 0; o < 3; ++o) {
    float acc = w.scale2_b[o];
    const float *rw = w.scale2_w.data() + static_cast<size_t>(o) * W;
    for (int32_t c = 0; c < W; ++c) acc += sh0[c] * rw[c];
    float ctrl = 2.0f * std::tanh(acc * 0.5f) - 1.0f;
    float ls = std::max(kMinLogScale, log_scale_in[o] + ctrl);
    if (max_log_scale > -19.0f) ls = std::min(ls, max_log_scale);
    out_log_scale[o] = ls;
    new_exp[o] = std::exp(ls);
  }

  /* Direction head: 96 -> 96 -> SiLU -> 3 -> tanh */
  gemm_nt(V, W, W, N1.data(), w.dir0_w.data(), H1.data(), 0.0f);
  parallel_for_chunks(V, 64, [&](int32_t a, int32_t b) {
    for (int32_t i = a; i < b; ++i) {
      if (!soft_attach && st.pinned[i]) {
        store_v3(out_dx, i, {0, 0, 0});
        continue;
      }
      float *r = H1.data() + static_cast<size_t>(i) * W;
      for (int32_t c = 0; c < W; ++c) r[c] = silu_f(r[c] + w.dir0_b[c]);
      float d3[3];
      for (int32_t o = 0; o < 3; ++o) {
        float acc = w.dir2_b[o];
        const float *rw = w.dir2_w.data() + static_cast<size_t>(o) * W;
        for (int32_t c = 0; c < W; ++c) acc += r[c] * rw[c];
        d3[o] = std::tanh(acc) * new_exp[o];
      }
      store_v3(out_dx, i, from_yup({d3[0], d3[1], d3[2]}));
    }
  });
  return 0;
}

static void compute_physics_gradient_cpu(
    CoreState &st, const float *x, const float *x_inert, const float *x_prev_sub,
    const AngeloDefParams &p, float sub_dt) {
  const int32_t V = st.num_verts;
  const float inv_dt2 = 1.0f / std::max(sub_dt * sub_dt, 1e-10f);
  const Vec3 grav = {p.gravity[0], p.gravity[1], p.gravity[2]};
  const Vec3 wind = {p.wind[0], p.wind[1], p.wind[2]};

  /* 1. Per-vertex inertia + gravity + soft attach + body contact + friction. */
  parallel_for_chunks(V, 128, [&](int32_t a, int32_t b) {
    for (int32_t i = a; i < b; ++i) {
      Vec3 xi = load_v3(x, i);
      Vec3 xt = load_v3(x_inert, i);
      float m = st.mass[i];
      Vec3 g = (xi - xt) * (m * inv_dt2) - grav * m;
      float dh = m * inv_dt2;

      if (p.soft_attach && st.pinned[i]) {
        Vec3 pt = load_v3(st.pin_targets.data(), i);
        g = g + (xi - pt) * p.attach_k;
        dh += p.attach_k;
      }
      if (st.body_valid[i]) {
        Vec3 bp = load_v3(st.body_pts.data(), i);
        Vec3 bn = load_v3(st.body_nrm.data(), i);
        float gap = dot3(xi - bp, bn);
        float load = 0.0f;
        contact_potential(gap, p.body_thickness, p.body_stiffness, load);
        if (load > 0.0f) {
          g = g - bn * load;
          dh += p.body_stiffness;
          if (p.body_friction > 0.0f) {
            Vec3 xp = load_v3(x_prev_sub, i);
            Vec3 bd = load_v3(st.body_disp.data(), i);
            g = g + friction_grad((xi - xp) - bd, bn, p.body_friction * load, 1e-3f);
          }
        }
      }
      store_v3(st.grad.data(), i, g);
      st.diag_h[i] = dh;
    }
  });

  /* 2. Volumetric 3D Stable Neo-Hookean tets OR 2D cloth membrane + dihedral hinges + wind. */
  if (st.num_tets > 0) {
    const float mu = p.tet_mu, lam = p.tet_lam;
    const float alpha_nh = 1.0f + mu / std::max(lam, 1e-6f);
    for (int32_t ti = 0; ti < st.num_tets; ++ti) {
      const int32_t i0 = st.tets[ti * 4 + 0], i1 = st.tets[ti * 4 + 1];
      const int32_t i2 = st.tets[ti * 4 + 2], i3 = st.tets[ti * 4 + 3];
      Vec3 p0 = load_v3(x, i0);
      Vec3 ds0 = load_v3(x, i1) - p0, ds1 = load_v3(x, i2) - p0, ds2 = load_v3(x, i3) - p0;
      const float *D = st.tet_dm_inv.data() + static_cast<size_t>(ti) * 9;
      /* F = Ds * Dm_inv, columns f0, f1, f2 */
      Vec3 f0 = ds0 * D[0] + ds1 * D[3] + ds2 * D[6];
      Vec3 f1 = ds0 * D[1] + ds1 * D[4] + ds2 * D[7];
      Vec3 f2 = ds0 * D[2] + ds1 * D[5] + ds2 * D[8];
      Vec3 c0 = cross3(f1, f2), c1 = cross3(f2, f0), c2 = cross3(f0, f1);
      float J = dot3(f0, c0);
      float s = lam * (J - alpha_nh);
      Vec3 P0 = f0 * mu + c0 * s, P1 = f1 * mu + c1 * s, P2 = f2 * mu + c2 * s;
      float vol = st.tet_vol[ti];
      Vec3 g1 = (P0 * D[0] + P1 * D[1] + P2 * D[2]) * vol;
      Vec3 g2 = (P0 * D[3] + P1 * D[4] + P2 * D[5]) * vol;
      Vec3 g3 = (P0 * D[6] + P1 * D[7] + P2 * D[8]) * vol;
      Vec3 g0 = -(g1 + g2 + g3);
      add_v3(st.grad.data(), i0, g0);
      add_v3(st.grad.data(), i1, g1);
      add_v3(st.grad.data(), i2, g2);
      add_v3(st.grad.data(), i3, g3);
      float keff = (mu + lam) * vol / std::max(std::pow(std::max(vol, 1e-9f), 2.0f / 3.0f), 1e-5f);
      st.diag_h[i0] += keff; st.diag_h[i1] += keff; st.diag_h[i2] += keff; st.diag_h[i3] += keff;
    }
  } else {
    const float has_wind = (len_sq3(wind) > 0.0f) ? 1.0f : 0.0f;
    for (int32_t ti = 0; ti < st.num_tris; ++ti) {
      if (!st.torn_faces.empty() && st.torn_faces[ti]) continue;
      const int32_t i0 = st.tris[ti * 3 + 0], i1 = st.tris[ti * 3 + 1], i2 = st.tris[ti * 3 + 2];
      float area = st.tri_area[ti];
      if (area <= 1e-10f) continue;
      const float *dm = st.tri_dm_inv.data() + static_cast<size_t>(ti) * 4;
      Vec3 p0 = load_v3(x, i0), a = load_v3(x, i1) - p0, b = load_v3(x, i2) - p0;
      float s_scale = (st.stiff_scale[i0] + st.stiff_scale[i1] + st.stiff_scale[i2]) / 3.0f;
      float mu = p.tri_ke * s_scale;
      float bulk = (p.tri_ka + p.tri_ke) * s_scale;
      float slope = (bulk * (1e-10f - 1.0f) - mu) / 2e-10f;
      Vec3 f0 = a * dm[0] + b * dm[2];
      Vec3 f1 = a * dm[1] + b * dm[3];
      Vec3 cr = cross3(f0, f1);
      float det = dot3(cr, cr);
      float ratio = std::sqrt(std::max(det, 1e-20f));
      float deriv = (det < 1e-20f) ? slope : ((bulk * (ratio - 1.0f) - mu) / (2.0f * ratio));
      Vec3 P0 = (f0 * mu + cross3(f1, cr) * (2.0f * deriv)) * area;
      Vec3 P1 = (f1 * mu + cross3(cr, f0) * (2.0f * deriv)) * area;
      Vec3 g1 = P0 * dm[0] + P1 * dm[1];
      Vec3 g2 = P0 * dm[2] + P1 * dm[3];
      Vec3 g0 = -(g1 + g2);
      if (has_wind > 0.0f) {
        Vec3 fn = cross3(a, b);
        float fl = len3(fn);
        if (fl > 1e-8f) {
          Vec3 nrm = fn * (1.0f / fl);
          Vec3 fw = nrm * (-(0.5f * fl * dot3(nrm, wind)) / 3.0f);
          g0 = g0 + fw; g1 = g1 + fw; g2 = g2 + fw;
        }
      }
      add_v3(st.grad.data(), i0, g0);
      add_v3(st.grad.data(), i1, g1);
      add_v3(st.grad.data(), i2, g2);
      float kh = (mu + bulk) * area * (dm[0] * dm[0] + dm[1] * dm[1] + dm[2] * dm[2] + dm[3] * dm[3]);
      st.diag_h[i0] += kh; st.diag_h[i1] += kh; st.diag_h[i2] += kh;
    }

    for (int32_t hi = 0; hi < st.num_hinges; ++hi) {
      const float hw = st.hinge_weight[hi];
      if (hw <= 0.0f) continue;
      const int32_t i0 = st.hinges[hi * 4 + 0], i1 = st.hinges[hi * 4 + 1];
      const int32_t i2 = st.hinges[hi * 4 + 2], i3 = st.hinges[hi * 4 + 3];
      Vec3 x0 = load_v3(x, i0), x1 = load_v3(x, i1), x2 = load_v3(x, i2), x3 = load_v3(x, i3);
      Vec3 a = x2 - x0, b = x3 - x0, c = x3 - x1, d = x2 - x1;
      Vec3 f1 = cross3(a, b), f2 = cross3(c, d), e = x3 - x2;
      float al = len3(f1), bl = len3(f2), el = len3(e);
      if (al < 1e-6f || bl < 1e-6f || el < 1e-6f) continue;
      Vec3 n1 = f1 * (1.0f / al), n2 = f2 * (1.0f / bl), tang = e * (1.0f / el);
      Vec3 cr = cross3(n1, n2);
      float cs = dot3(n1, n2), sn = dot3(tang, cr);
      float angle = std::atan2(sn, cs) - st.hinge_rest[hi];
      float b_scale = 0.5f * (st.bend_scale[i2] + st.bend_scale[i3]);
      float wt = p.bend_k * hw * b_scale;
      float sc = wt * angle / std::max(cs * cs + sn * sn, 1e-8f);
      float dc = -sn * sc, ds = cs * sc;
      auto n_deriv = [](Vec3 n, float l, Vec3 g) { return (g - n * dot3(n, g)) * (1.0f / l); };
      Vec3 g1 = n_deriv(n1, al, n2 * dc + cross3(n2, tang) * ds);
      Vec3 g2 = n_deriv(n2, bl, n1 * dc + cross3(tang, n1) * ds);
      Vec3 ge = n_deriv(tang, el, cr * ds);
      Vec3 ga = cross3(b, g1), gb = cross3(g1, a), gc = cross3(d, g2), gd = cross3(g2, c);
      add_v3(st.grad.data(), i0, -(ga + gb));
      add_v3(st.grad.data(), i1, -(gc + gd));
      add_v3(st.grad.data(), i2, ga + gd - ge);
      add_v3(st.grad.data(), i3, gb + gc + ge);
      float kh = wt / std::max(al + bl, 1e-5f);
      st.diag_h[i0] += kh; st.diag_h[i1] += kh; st.diag_h[i2] += kh; st.diag_h[i3] += kh;
    }

    for (int32_t si = 0; si < st.num_stitches; ++si) {
      int32_t a = st.stitches[si * 2 + 0], b = st.stitches[si * 2 + 1];
      Vec3 d = load_v3(x, b) - load_v3(x, a);
      Vec3 gs = d * p.stitch_k;
      add_v3(st.grad.data(), a, -gs);
      add_v3(st.grad.data(), b, gs);
      st.diag_h[a] += p.stitch_k;
      st.diag_h[b] += p.stitch_k;
    }
  }

  /* 3. Self-collision contact penalty gradient (VT + EE). */
  if (p.self_collision && p.self_stiffness > 0.0f) {
    const int32_t n_vt = static_cast<int32_t>(st.vt_pairs.size() / 2);
    for (int32_t pi = 0; pi < n_vt; ++pi) {
      int32_t vi = st.vt_pairs[pi * 2 + 0], ti = st.vt_pairs[pi * 2 + 1];
      int32_t t0 = st.tris[ti * 3 + 0], t1 = st.tris[ti * 3 + 1], t2 = st.tris[ti * 3 + 2];
      Vec3 pv = load_v3(x, vi), a = load_v3(x, t0), b = load_v3(x, t1), c = load_v3(x, t2);
      float bary[3];
      Vec3 cp = closest_point_tri(a, b, c, pv, bary);
      Vec3 sep = pv - cp;
      float dist = len3(sep);
      float load = 0.0f;
      contact_potential(dist, p.self_thickness, p.self_stiffness, load);
      if (load > 0.0f && dist > 1e-8f) {
        Vec3 n = sep * (1.0f / dist);
        Vec3 gn = n * (-load);
        add_v3(st.grad.data(), vi, gn);
        add_v3(st.grad.data(), t0, gn * (-bary[0]));
        add_v3(st.grad.data(), t1, gn * (-bary[1]));
        add_v3(st.grad.data(), t2, gn * (-bary[2]));
        st.diag_h[vi] += p.self_stiffness;
      }
    }
    const int32_t n_ee = static_cast<int32_t>(st.ee_pairs.size() / 2);
    for (int32_t pi = 0; pi < n_ee; ++pi) {
      int32_t ei = st.ee_pairs[pi * 2 + 0], ej = st.ee_pairs[pi * 2 + 1];
      int32_t a0 = st.edges[ei * 2 + 0], a1 = st.edges[ei * 2 + 1];
      int32_t b0 = st.edges[ej * 2 + 0], b1 = st.edges[ej * 2 + 1];
      Vec3 pa = load_v3(x, a0), pb = load_v3(x, a1), pc = load_v3(x, b0), pd = load_v3(x, b1);
      float s = 0.0f, t = 0.0f;
      closest_edge_edge(pa, pb, pc, pd, s, t);
      Vec3 sep = (pa + (pb - pa) * s) - (pc + (pd - pc) * t);
      float dist = len3(sep);
      float load = 0.0f;
      contact_potential(dist, p.self_thickness, p.self_stiffness, load);
      if (load > 0.0f && dist > 1e-8f) {
        Vec3 n = sep * (1.0f / dist);
        Vec3 gn = n * (-load);
        add_v3(st.grad.data(), a0, gn * (1.0f - s));
        add_v3(st.grad.data(), a1, gn * s);
        add_v3(st.grad.data(), b0, gn * (t - 1.0f));
        add_v3(st.grad.data(), b1, gn * (-t));
      }
    }
  }
}

static int32_t apply_dat_cpu(CoreState &st, const float *x_cur, float *x_cand, const AngeloDefParams &p) {
  const int32_t V = st.num_verts;
  std::vector<float> frac(V, 1.0f);
  int32_t n_trunc = 0;
  const float gamma = p.dat_gamma;

  /* 1. Body separating-plane DAT truncation (incorporating moving-collider Joint DAT when enabled). */
  for (int32_t i = 0; i < V; ++i) {
    if (!st.body_valid[i] || (!p.soft_attach && st.pinned[i])) continue;
    Vec3 xi = load_v3(x_cur, i);
    Vec3 xc = load_v3(x_cand, i);
    Vec3 bp = load_v3(st.body_pts.data(), i);
    Vec3 bn = load_v3(st.body_nrm.data(), i);
    Vec3 bd = (p.joint_body_dat != 0) ? load_v3(st.body_disp.data(), i) : make_v3(0, 0, 0);
    Vec3 plane_pt = bp + bn * p.body_thickness;
    float gap_cur = dot3(xi - plane_pt, bn);
    float gap_cand = dot3(xc - plane_pt, bn);
    if (gap_cand < 0.0f) {
      if (gap_cur > 1e-7f) {
        float t = plane_truncation_t(xi, (xc - xi) - bd, bn, plane_pt, gamma, 1e-6f);
        Vec3 xt = xi + (xc - xi) * t;
        float gap_t = dot3(xt - plane_pt, bn);
        if (gap_t < 0.0f) {
          store_v3(x_cand, i, xt + bn * (-gap_t));
          ++n_trunc;
        } else if (t < frac[i]) {
          frac[i] = t;
        }
      } else {
        /* Already inside margin: push out gently along surface normal. */
        store_v3(x_cand, i, xc + bn * (-gap_cand));
        ++n_trunc;
      }
    }
  }

  /* 2. Cloth VT separating-plane DAT truncation. */
  const int32_t n_vt = static_cast<int32_t>(st.vt_pairs.size() / 2);
  for (int32_t pi = 0; pi < n_vt; ++pi) {
    int32_t vi = st.vt_pairs[pi * 2 + 0], ti = st.vt_pairs[pi * 2 + 1];
    int32_t t0 = st.tris[ti * 3 + 0], t1 = st.tris[ti * 3 + 1], t2 = st.tris[ti * 3 + 2];
    Vec3 pv = load_v3(x_cur, vi), a = load_v3(x_cur, t0), b = load_v3(x_cur, t1), c = load_v3(x_cur, t2);
    float bary[3];
    Vec3 cp = closest_point_tri(a, b, c, pv, bary);
    Vec3 sep = pv - cp;
    float dist = len3(sep);
    if (dist <= 1e-7f) continue;
    Vec3 n = sep * (1.0f / dist);
    Vec3 plane_pt = (pv + cp) * 0.5f;
    float eps = 0.5f * std::min(dist * 0.25f, p.self_thickness * 0.25f);
    frac[vi] = std::min(frac[vi], plane_truncation_t(pv, load_v3(x_cand, vi) - pv, n, plane_pt, gamma, eps));
    frac[t0] = std::min(frac[t0], plane_truncation_t(a, load_v3(x_cand, t0) - a, -n, plane_pt, gamma, eps));
    frac[t1] = std::min(frac[t1], plane_truncation_t(b, load_v3(x_cand, t1) - b, -n, plane_pt, gamma, eps));
    frac[t2] = std::min(frac[t2], plane_truncation_t(c, load_v3(x_cand, t2) - c, -n, plane_pt, gamma, eps));
  }

  /* 3. Cloth EE separating-plane DAT truncation. */
  const int32_t n_ee = static_cast<int32_t>(st.ee_pairs.size() / 2);
  for (int32_t pi = 0; pi < n_ee; ++pi) {
    int32_t ei = st.ee_pairs[pi * 2 + 0], ej = st.ee_pairs[pi * 2 + 1];
    int32_t a0 = st.edges[ei * 2 + 0], a1 = st.edges[ei * 2 + 1];
    int32_t b0 = st.edges[ej * 2 + 0], b1 = st.edges[ej * 2 + 1];
    Vec3 pa = load_v3(x_cur, a0), pb = load_v3(x_cur, a1), pc = load_v3(x_cur, b0), pd = load_v3(x_cur, b1);
    float s = 0.0f, t = 0.0f;
    closest_edge_edge(pa, pb, pc, pd, s, t);
    Vec3 p1 = pa + (pb - pa) * s, p2 = pc + (pd - pc) * t;
    Vec3 sep = p1 - p2;
    float dist = len3(sep);
    if (dist <= 1e-7f) continue;
    Vec3 n = sep * (1.0f / dist);
    Vec3 plane_pt = (p1 + p2) * 0.5f;
    float eps = 0.5f * std::min(dist * 0.25f, p.self_thickness * 0.25f);
    frac[a0] = std::min(frac[a0], plane_truncation_t(pa, load_v3(x_cand, a0) - pa, n, plane_pt, gamma, eps));
    frac[a1] = std::min(frac[a1], plane_truncation_t(pb, load_v3(x_cand, a1) - pb, n, plane_pt, gamma, eps));
    frac[b0] = std::min(frac[b0], plane_truncation_t(pc, load_v3(x_cand, b0) - pc, -n, plane_pt, gamma, eps));
    frac[b1] = std::min(frac[b1], plane_truncation_t(pd, load_v3(x_cand, b1) - pd, -n, plane_pt, gamma, eps));
  }

  for (int32_t i = 0; i < V; ++i) {
    if (frac[i] < 0.9999f) {
      Vec3 xi = load_v3(x_cur, i);
      Vec3 xc = load_v3(x_cand, i);
      store_v3(x_cand, i, xi + (xc - xi) * frac[i]);
      ++n_trunc;
    }
  }
  return n_trunc;
}

int32_t cpu_step_frame(CoreState &st, const AngeloDefParams &p, float *out_pos, AngeloDefStepResult *stats) {
  auto t_start = std::chrono::steady_clock::now();
  const int32_t V = st.num_verts;
  const int32_t substeps = std::max(1, p.substeps);
  const int32_t iters = std::max(1, p.iterations);
  const float sub_dt = p.dt / static_cast<float>(substeps);
  const float damp = std::exp(-p.air_damping * sub_dt * 8.0f);
  const bool use_nn = (p.use_neural != 0) && st.weights.valid();

  std::vector<float> x(st.pos);
  std::vector<float> x_prev_sub(V * 3);
  std::vector<float> dx_buf(V * 3);
  int32_t total_dat = 0;
  double nn_ms_acc = 0.0, phys_ms_acc = 0.0;

  for (int32_t sub = 0; sub < substeps; ++sub) {
    x_prev_sub = x;
    /* Predict inertial & warm-start target */
    for (int32_t i = 0; i < V; ++i) {
      Vec3 xi = load_v3(x.data(), i);
      Vec3 vi = load_v3(st.vel.data(), i) * damp;
      Vec3 pv = load_v3(st.prev_vel.data(), i);
      Vec3 inert = xi + vi * sub_dt;
      Vec3 target = inert;
      if (p.init_mode == 2) {
        target = inert + make_v3(p.gravity[0], p.gravity[1], p.gravity[2]) * (sub_dt * sub_dt);
      } else if (p.init_mode == 1) {
        float gstep = std::fabs(p.gravity[2]) * sub_dt * sub_dt;
        float dz = std::max(0.0f, std::min(gstep, (pv.z - vi.z) * sub_dt));
        /* A stationary free sheet has no prior acceleration. Seed the learned solver
         * with a half gravity step instead of asking local stretch solves to start it. */
        target.z = use_nn && st.num_tets == 0 ?
                       inert.z + 0.5f * (p.gravity[2] * sub_dt * sub_dt - dz) : inert.z - dz;
      }
      if (!p.soft_attach && st.pinned[i]) {
        Vec3 pt = load_v3(st.pin_targets.data(), i);
        inert = pt;
        target = pt;
      }
      store_v3(st.x_inert.data(), i, inert);
      store_v3(x.data(), i, target);
    }

    auto tp0 = std::chrono::steady_clock::now();
    query_body_bvh_cpu(st, x_prev_sub.data(), std::max(p.body_thickness * 3.0f, 0.02f), substeps);
    if (p.self_collision) {
      detect_self_collision_pairs(st, x.data(), std::max(p.self_thickness * 2.5f, 0.007f));
    } else {
      st.vt_pairs.clear();
      st.ee_pairs.clear();
    }
    phys_ms_acc += std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - tp0).count();

    for (int32_t it = 0; it < iters; ++it) {
      auto t_ph = std::chrono::steady_clock::now();
      compute_physics_gradient_cpu(st, x.data(), st.x_inert.data(), x_prev_sub.data(), p, sub_dt);
      phys_ms_acc += std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - t_ph).count();

      if (use_nn) {
        auto t_nn = std::chrono::steady_clock::now();
        float next_ls[3];
        cpu_neural_forward_eval(st, st.grad.data(), st.hist_grad.data(), st.hist_dx.data(),
                                st.log_scale, p.max_log_scale, p.soft_attach, dx_buf.data(), next_ls);
        st.log_scale[0] = next_ls[0]; st.log_scale[1] = next_ls[1]; st.log_scale[2] = next_ls[2];
        nn_ms_acc += std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - t_nn).count();
      } else {
        for (int32_t i = 0; i < V; ++i) {
          if (!p.soft_attach && st.pinned[i]) { store_v3(dx_buf.data(), i, {0, 0, 0}); continue; }
          Vec3 g = load_v3(st.grad.data(), i);
          float inv_h = -0.65f / std::max(st.diag_h[i], 1e-4f);
          Vec3 d = g * inv_h;
          d.x = std::max(-0.04f, std::min(0.04f, d.x));
          d.y = std::max(-0.04f, std::min(0.04f, d.y));
          d.z = std::max(-0.04f, std::min(0.04f, d.z));
          store_v3(dx_buf.data(), i, d);
        }
      }

      for (int32_t i = 0; i < V; ++i) {
        Vec3 xi = load_v3(x.data(), i);
        Vec3 di = (!p.soft_attach && st.pinned[i]) ? make_v3(0, 0, 0) : load_v3(dx_buf.data(), i);
        /* Keep learned cloth steps in a descent region around the local spring solve.
         * The network can change direction and speed, but cannot drive a settled
         * vertex uphill or overpower the attachment spring on a light panel. */
        if (use_nn && st.num_tets == 0 && (p.soft_attach || !st.pinned[i])) {
          Vec3 base = load_v3(st.grad.data(), i) * (-0.65f / std::max(st.diag_h[i], 1e-4f));
          base = base * std::min(1.0f, 0.04f / std::max(len3(base), 1e-12f));
          const Vec3 error = di - base;
          di = base + error * std::min(1.0f, 0.5f * len3(base) / std::max(len3(error), 1e-12f));
        }
        Vec3 xc = xi + di;
        if (p.has_floor && xc.z < p.floor_z && (p.soft_attach || !st.pinned[i])) xc.z = p.floor_z;
        store_v3(st.x_cand.data(), i, xc);
      }

      if (p.enable_dat) {
        total_dat += apply_dat_cpu(st, x.data(), st.x_cand.data(), p);
      }

      for (int32_t i = 0; i < V; ++i) {
        Vec3 xn = load_v3(st.x_cand.data(), i);
        Vec3 xo = load_v3(x.data(), i);
        store_v3(st.hist_dx.data(), i, xn - xo);
        store_v3(st.hist_grad.data(), i, load_v3(st.grad.data(), i));
      }
      x.swap(st.x_cand);
    }

    st.prev_vel = st.vel;
    const float inv_dt = 1.0f / std::max(sub_dt, 1e-6f);
    for (int32_t i = 0; i < V; ++i) {
      if (!p.soft_attach && st.pinned[i]) {
        store_v3(st.vel.data(), i, {0, 0, 0});
      } else {
        Vec3 v = (load_v3(x.data(), i) - load_v3(x_prev_sub.data(), i)) * inv_dt;
        float spd = len3(v);
        if (spd > 6.0f) v = v * (6.0f / spd);
        store_v3(st.vel.data(), i, v);
      }
    }
  }

  st.pos = x;
  if (!st.col_verts.empty()) {
    st.col_prev_verts = st.col_verts;
  }
  if (out_pos) std::memcpy(out_pos, st.pos.data(), sizeof(float) * static_cast<size_t>(V) * 3);

  float max_stretch = 1.0f;
  for (int32_t ei = 0; ei < st.num_edges; ++ei) {
    if (!st.edge_dead.empty() && st.edge_dead[ei]) continue;
    float cur = len3(load_v3(st.pos.data(), st.edges[ei * 2 + 1]) - load_v3(st.pos.data(), st.edges[ei * 2 + 0]));
    float r = cur / std::max(st.edge_rest_len[ei], 1e-6f);
    if (r > max_stretch) max_stretch = r;
  }

  if (stats) {
#if defined(ANGELO_DEF_HAS_APPLE)
    stats->backend_used = ANGELO_DEF_BACKEND_ACCELERATE;
#else
    stats->backend_used = ANGELO_DEF_BACKEND_CPU;
#endif
    stats->step_ms = static_cast<float>(
        std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - t_start).count());
    stats->physics_ms = static_cast<float>(phys_ms_acc);
    stats->nn_ms = static_cast<float>(nn_ms_acc);
    stats->dat_truncations = total_dat;
    stats->active_vt_pairs = static_cast<int32_t>(st.vt_pairs.size() / 2);
    stats->active_ee_pairs = static_cast<int32_t>(st.ee_pairs.size() / 2);
    stats->max_stretch = max_stretch;
    stats->log_scale[0] = st.log_scale[0];
    stats->log_scale[1] = st.log_scale[1];
    stats->log_scale[2] = st.log_scale[2];
  }
  return 0;
}

} /* namespace angelo_def */

struct AngeloDefSession {
  angelo_def::CoreState st;
};

extern "C" {

ANGELO_DEF_API int32_t angelo_def_query_backend(AngeloDefBackendInfo *out_info) {
  if (!out_info) return -1;
  std::memset(out_info, 0, sizeof(*out_info));
  out_info->cpu_cores = std::max<int32_t>(1, static_cast<int32_t>(std::thread::hardware_concurrency()));
#if defined(ANGELO_DEF_HAS_APPLE)
  out_info->has_accelerate = 1;
  if (angelo_def::metal_query_info(out_info)) {
    out_info->recommended_backend = ANGELO_DEF_BACKEND_METAL;
  } else {
    out_info->recommended_backend = ANGELO_DEF_BACKEND_ACCELERATE;
    std::snprintf(out_info->device_name, sizeof(out_info->device_name), "Apple Accelerate CPU");
  }
#else
  out_info->recommended_backend = ANGELO_DEF_BACKEND_CPU;
  std::snprintf(out_info->device_name, sizeof(out_info->device_name), "Native C++17 SIMD CPU");
#endif
  return 0;
}

ANGELO_DEF_API AngeloDefSession *angelo_def_create(
    const AngeloDefMeshDesc *mesh,
    const AngeloDefWeights *weights,
    int32_t backend_pref) {
  if (!mesh || mesh->num_verts <= 0 || !mesh->pos || !mesh->mass || !mesh->csr_row_ptr || !mesh->csr_nbrs) {
    return nullptr;
  }
  const int32_t V = mesh->num_verts;
  if (mesh->num_tris < 0 || mesh->num_hinges < 0 || mesh->num_edges < 0 ||
      mesh->num_stitches < 0 || mesh->num_tets < 0) {
    return nullptr;
  }
  auto check_idx = [](const int32_t *arr, size_t n, int32_t max_v) {
    for (size_t i = 0; i < n; ++i) {
      if (arr[i] < 0 || arr[i] >= max_v) return false;
    }
    return true;
  };
  /* Validate CSR row pointers & neighbor indices before copying. */
  if (mesh->csr_row_ptr[0] != 0) return nullptr;
  for (int32_t i = 0; i < V; ++i) {
    if (mesh->csr_row_ptr[i + 1] < mesh->csr_row_ptr[i]) return nullptr;
  }
  const int32_t nnz = mesh->csr_row_ptr[V];
  if (nnz < 0 || !check_idx(mesh->csr_nbrs, static_cast<size_t>(nnz), V)) return nullptr;

  /* Validate topology arrays & vertex index bounds. */
  if (mesh->num_tris > 0) {
    if (!mesh->tris || !mesh->tri_dm_inv || !mesh->tri_area ||
        !check_idx(mesh->tris, static_cast<size_t>(mesh->num_tris) * 3, V)) return nullptr;
  }
  if (mesh->num_hinges > 0) {
    if (!mesh->hinges || !mesh->hinge_rest || !mesh->hinge_weight ||
        !check_idx(mesh->hinges, static_cast<size_t>(mesh->num_hinges) * 4, V)) return nullptr;
  }
  if (mesh->num_edges > 0) {
    if (!mesh->edges || !mesh->edge_rest_len ||
        !check_idx(mesh->edges, static_cast<size_t>(mesh->num_edges) * 2, V)) return nullptr;
  }
  if (mesh->num_stitches > 0) {
    if (!mesh->stitches || !check_idx(mesh->stitches, static_cast<size_t>(mesh->num_stitches) * 2, V)) return nullptr;
  }
  if (mesh->num_tets > 0) {
    if (!mesh->tets || !mesh->tet_dm_inv || !mesh->tet_vol ||
        !check_idx(mesh->tets, static_cast<size_t>(mesh->num_tets) * 4, V)) return nullptr;
  }
  /* Validate all 24 weight pointers when learned optimizer weights are supplied. */
  if (weights != nullptr) {
    if (weights->width != 96) return nullptr;
    const float *ptrs[24] = {
        weights->enc0_w, weights->enc0_b, weights->enc2_w, weights->enc2_b,
        weights->norm1_w, weights->norm1_b, weights->proj_w, weights->proj_b,
        weights->norm2_w, weights->norm2_b, weights->mlp0_w, weights->mlp0_b,
        weights->mlp2_w, weights->mlp2_b, weights->out_norm_w, weights->out_norm_b,
        weights->dir0_w, weights->dir0_b, weights->dir2_w, weights->dir2_b,
        weights->scale0_w, weights->scale0_b, weights->scale2_w, weights->scale2_b,
    };
    for (int k = 0; k < 24; ++k) {
      if (!ptrs[k]) return nullptr;
    }
  }

  auto *sess = new (std::nothrow) AngeloDefSession();
  if (!sess) return nullptr;
  try {
    auto &st = sess->st;
    st.num_verts = V;
    st.num_tris = mesh->num_tris;
    st.num_hinges = mesh->num_hinges;
    st.num_edges = mesh->num_edges;
    st.num_stitches = mesh->num_stitches;
    st.num_tets = mesh->num_tets;
    st.backend_pref = backend_pref;

    st.pos.assign(mesh->pos, mesh->pos + static_cast<size_t>(V) * 3);
    st.vel.assign(static_cast<size_t>(V) * 3, 0.0f);
    st.prev_vel.assign(static_cast<size_t>(V) * 3, 0.0f);
    st.mass.assign(mesh->mass, mesh->mass + V);
    if (mesh->pinned) st.pinned.assign(mesh->pinned, mesh->pinned + V);
    else st.pinned.assign(V, 0);
    if (mesh->pin_targets) st.pin_targets.assign(mesh->pin_targets, mesh->pin_targets + static_cast<size_t>(V) * 3);
    else st.pin_targets = st.pos;
    if (mesh->stiff_scale) st.stiff_scale.assign(mesh->stiff_scale, mesh->stiff_scale + V);
    else st.stiff_scale.assign(V, 1.0f);
    if (mesh->bend_scale) st.bend_scale.assign(mesh->bend_scale, mesh->bend_scale + V);
    else st.bend_scale.assign(V, 1.0f);

    st.hist_grad.assign(static_cast<size_t>(V) * 3, 0.0f);
    st.hist_dx.assign(static_cast<size_t>(V) * 3, 0.0f);
    st.grad.assign(static_cast<size_t>(V) * 3, 0.0f);
    st.diag_h.assign(V, 1.0f);
    st.x_inert.assign(static_cast<size_t>(V) * 3, 0.0f);
    st.x_cand.assign(static_cast<size_t>(V) * 3, 0.0f);
    st.body_valid.assign(V, 0);

    if (st.num_tris > 0) {
      st.tris.assign(mesh->tris, mesh->tris + static_cast<size_t>(st.num_tris) * 3);
      st.tri_dm_inv.assign(mesh->tri_dm_inv, mesh->tri_dm_inv + static_cast<size_t>(st.num_tris) * 4);
      st.tri_area.assign(mesh->tri_area, mesh->tri_area + st.num_tris);
      st.torn_faces.assign(static_cast<size_t>(st.num_tris), 0);
    }
    if (st.num_hinges > 0) {
      st.hinges.assign(mesh->hinges, mesh->hinges + static_cast<size_t>(st.num_hinges) * 4);
      st.hinge_rest.assign(mesh->hinge_rest, mesh->hinge_rest + st.num_hinges);
      st.hinge_weight.assign(mesh->hinge_weight, mesh->hinge_weight + st.num_hinges);
    }
    if (st.num_edges > 0) {
      st.edges.assign(mesh->edges, mesh->edges + static_cast<size_t>(st.num_edges) * 2);
      st.edge_rest_len.assign(mesh->edge_rest_len, mesh->edge_rest_len + st.num_edges);
      st.edge_dead.assign(static_cast<size_t>(st.num_edges), 0);
    }
    if (st.num_stitches > 0) {
      st.stitches.assign(mesh->stitches, mesh->stitches + static_cast<size_t>(st.num_stitches) * 2);
    }
    if (st.num_tets > 0) {
      st.tets.assign(mesh->tets, mesh->tets + static_cast<size_t>(st.num_tets) * 4);
      st.tet_dm_inv.assign(mesh->tet_dm_inv, mesh->tet_dm_inv + static_cast<size_t>(st.num_tets) * 9);
      st.tet_vol.assign(mesh->tet_vol, mesh->tet_vol + st.num_tets);
    }

    st.csr_row_ptr.assign(mesh->csr_row_ptr, mesh->csr_row_ptr + V + 1);
    st.csr_nbrs.assign(mesh->csr_nbrs, mesh->csr_nbrs + nnz);

    if (weights != nullptr) {
      auto &w = st.weights;
      w.width = 96;
      auto cp = [](std::vector<float> &dst, const float *src, size_t n) { dst.assign(src, src + n); };
      cp(w.enc0_w, weights->enc0_w, 96 * 9); cp(w.enc0_b, weights->enc0_b, 96);
      cp(w.enc2_w, weights->enc2_w, 96 * 96); cp(w.enc2_b, weights->enc2_b, 96);
      cp(w.norm1_w, weights->norm1_w, 96); cp(w.norm1_b, weights->norm1_b, 96);
      cp(w.proj_w, weights->proj_w, 96 * 96); cp(w.proj_b, weights->proj_b, 96);
      cp(w.norm2_w, weights->norm2_w, 96); cp(w.norm2_b, weights->norm2_b, 96);
      cp(w.mlp0_w, weights->mlp0_w, 384 * 96); cp(w.mlp0_b, weights->mlp0_b, 384);
      cp(w.mlp2_w, weights->mlp2_w, 96 * 384); cp(w.mlp2_b, weights->mlp2_b, 96);
      cp(w.out_norm_w, weights->out_norm_w, 96); cp(w.out_norm_b, weights->out_norm_b, 96);
      cp(w.dir0_w, weights->dir0_w, 96 * 96); cp(w.dir0_b, weights->dir0_b, 96);
      cp(w.dir2_w, weights->dir2_w, 3 * 96); cp(w.dir2_b, weights->dir2_b, 3);
      cp(w.scale0_w, weights->scale0_w, 96 * 96); cp(w.scale0_b, weights->scale0_b, 96);
      cp(w.scale2_w, weights->scale2_w, 3 * 96); cp(w.scale2_b, weights->scale2_b, 3);
    }

#if defined(ANGELO_DEF_HAS_APPLE)
    if (backend_pref == ANGELO_DEF_BACKEND_AUTO || backend_pref == ANGELO_DEF_BACKEND_METAL) {
      st.metal = angelo_def::metal_create(st);
    }
#endif
  } catch (...) {
#if defined(ANGELO_DEF_HAS_APPLE)
    if (sess->st.metal) angelo_def::metal_destroy(sess->st.metal);
#endif
    delete sess;
    return nullptr;
  }
  return sess;
}

ANGELO_DEF_API void angelo_def_destroy(AngeloDefSession *sess) {
  if (!sess) return;
#if defined(ANGELO_DEF_HAS_APPLE)
  if (sess->st.metal) angelo_def::metal_destroy(sess->st.metal);
#endif
  delete sess;
}

ANGELO_DEF_API int32_t angelo_def_set_colliders(
    AngeloDefSession *sess,
    const float *verts, int32_t num_verts,
    const int32_t *tris, int32_t num_tris) {
  if (!sess) return -1;
  try {
    auto &st = sess->st;
    if (num_verts <= 0 || num_tris <= 0 || !verts || !tris) {
      st.col_num_verts = 0; st.col_num_tris = 0;
      st.col_verts.clear(); st.col_prev_verts.clear(); st.col_tris.clear(); st.col_bvh.clear();
    } else {
      const size_t n_idx = static_cast<size_t>(num_tris) * 3;
      for (size_t k = 0; k < n_idx; ++k) {
        if (tris[k] < 0 || tris[k] >= num_verts) return -1;
      }
      if (st.col_num_verts == num_verts && st.col_verts.size() == static_cast<size_t>(num_verts) * 3) {
        st.col_prev_verts = st.col_verts;
      } else {
        st.col_prev_verts.assign(verts, verts + static_cast<size_t>(num_verts) * 3);
      }
      st.col_num_verts = num_verts;
      st.col_num_tris = num_tris;
      st.col_verts.assign(verts, verts + static_cast<size_t>(num_verts) * 3);
      st.col_tris.assign(tris, tris + static_cast<size_t>(num_tris) * 3);
      angelo_def::build_collider_bvh(st);
    }
#if defined(ANGELO_DEF_HAS_APPLE)
    if (st.metal && !angelo_def::metal_sync_colliders(st.metal, st)) {
      angelo_def::metal_destroy(st.metal);
      st.metal = nullptr;
    }
#endif
    return 0;
  } catch (...) {
    return -1;
  }
}

ANGELO_DEF_API int32_t angelo_def_set_pins(
    AngeloDefSession *sess, const uint8_t *pinned, const float *pin_targets) {
  if (!sess || !pinned || !pin_targets) return -1;
  try {
    auto &st = sess->st;
    st.pinned.assign(pinned, pinned + st.num_verts);
    st.pin_targets.assign(pin_targets, pin_targets + static_cast<size_t>(st.num_verts) * 3);
#if defined(ANGELO_DEF_HAS_APPLE)
    if (st.metal) angelo_def::metal_sync_pins(st.metal, st);
#endif
    return 0;
  } catch (...) {
    return -1;
  }
}

ANGELO_DEF_API int32_t angelo_def_set_positions(
    AngeloDefSession *sess, const float *pos, const float *vel) {
  if (!sess || !pos) return -1;
  try {
    auto &st = sess->st;
    st.pos.assign(pos, pos + static_cast<size_t>(st.num_verts) * 3);
    if (vel) st.vel.assign(vel, vel + static_cast<size_t>(st.num_verts) * 3);
    else std::fill(st.vel.begin(), st.vel.end(), 0.0f);
#if defined(ANGELO_DEF_HAS_APPLE)
    if (st.metal) angelo_def::metal_sync_positions(st.metal, st);
#endif
    return 0;
  } catch (...) {
    return -1;
  }
}

ANGELO_DEF_API int32_t angelo_def_get_velocities(
    AngeloDefSession *sess, float *out_vel) {
  if (!sess || !out_vel) return -1;
  const auto &st = sess->st;
  std::memcpy(out_vel, st.vel.data(), sizeof(float) * static_cast<size_t>(st.num_verts) * 3);
  return 0;
}

ANGELO_DEF_API int32_t angelo_def_update_rest_state(
    AngeloDefSession *sess,
    const float *tri_dm_inv,
    const float *tri_area,
    const float *hinge_rest,
    const float *hinge_weight,
    const float *edge_rest_len,
    const uint8_t *torn_faces) {
  if (!sess) return -1;
  try {
    auto &st = sess->st;
    if (tri_dm_inv && st.num_tris > 0) {
      st.tri_dm_inv.assign(tri_dm_inv, tri_dm_inv + static_cast<size_t>(st.num_tris) * 4);
    }
    if (tri_area && st.num_tris > 0) {
      st.tri_area.assign(tri_area, tri_area + st.num_tris);
    }
    if (hinge_rest && st.num_hinges > 0) {
      st.hinge_rest.assign(hinge_rest, hinge_rest + st.num_hinges);
    }
    if (hinge_weight && st.num_hinges > 0) {
      st.hinge_weight.assign(hinge_weight, hinge_weight + st.num_hinges);
    }
    if (edge_rest_len && st.num_edges > 0) {
      st.edge_rest_len.assign(edge_rest_len, edge_rest_len + st.num_edges);
    }
    if (torn_faces && st.num_tris > 0) {
      st.torn_faces.assign(torn_faces, torn_faces + st.num_tris);
      angelo_def::rebuild_edge_dead_mask(st);
    }
#if defined(ANGELO_DEF_HAS_APPLE)
    if (st.metal) angelo_def::metal_sync_rest_state(st.metal, st);
#endif
    return 0;
  } catch (...) {
    return -1;
  }
}

ANGELO_DEF_API int32_t angelo_def_step_frame(
    AngeloDefSession *sess, const AngeloDefParams *params,
    float *out_pos, AngeloDefStepResult *out_stats) {
  if (!sess || !params) return -1;
  try {
    auto &st = sess->st;
#if defined(ANGELO_DEF_HAS_APPLE)
    const bool want_metal =
        (st.backend_pref == ANGELO_DEF_BACKEND_METAL) ||
        (st.backend_pref == ANGELO_DEF_BACKEND_AUTO && st.num_verts >= 128);
    if (want_metal && st.metal) {
      const int32_t rc = angelo_def::metal_step_frame(st.metal, st, *params, out_pos, out_stats);
      if (rc == 0) return 0;
      /* GPU command buffer failed or dynamic buffer growth failed: discard GPU context and
       * cleanly retry from the untouched last-valid CPU state. */
      angelo_def::metal_destroy(st.metal);
      st.metal = nullptr;
    }
#endif
    return angelo_def::cpu_step_frame(st, *params, out_pos, out_stats);
  } catch (...) {
    return -1;
  }
}

ANGELO_DEF_API int32_t angelo_def_neural_forward_eval(
    AngeloDefSession *sess,
    const float *grad_cur, const float *grad_prev, const float *prev_dx,
    const float *log_scale_in, float max_log_scale,
    int32_t force_backend, float *out_dx, float *out_log_scale) {
  if (!sess || !grad_cur || !grad_prev || !prev_dx || !log_scale_in || !out_dx || !out_log_scale) {
    return -1;
  }
  try {
#if defined(ANGELO_DEF_HAS_APPLE)
    if (force_backend == ANGELO_DEF_BACKEND_METAL && sess->st.metal) {
      const int32_t rc = angelo_def::metal_neural_forward_eval(
          sess->st.metal, sess->st, grad_cur, grad_prev, prev_dx,
          log_scale_in, max_log_scale, out_dx, out_log_scale);
      if (rc == 0) return 0;
      angelo_def::metal_destroy(sess->st.metal);
      sess->st.metal = nullptr;
      return -1;
    }
#else
    (void)force_backend;
#endif
    return angelo_def::cpu_neural_forward_eval(
        sess->st, grad_cur, grad_prev, prev_dx, log_scale_in, max_log_scale, 0, out_dx, out_log_scale);
  } catch (...) {
    return -1;
  }
}

struct AngeloDefBvh {
  int32_t num_verts = 0;
  int32_t num_tris = 0;
  std::vector<float> verts;
  std::vector<int32_t> tris;
  std::vector<int32_t> tri_order;
  std::vector<angelo_def::BvhNode> nodes;
  std::vector<float> face_nrm;      /* [num_tris * 3] */
  std::vector<float> vert_nrm;      /* [num_verts * 3] angle-weighted vertex pseudo-normals */
  std::vector<float> tri_edge_nrm;  /* [num_tris * 9] edge pseudo-normals: (v0,v1), (v1,v2), (v2,v0) */
};

ANGELO_DEF_API AngeloDefBvh *angelo_def_bvh_create(
    const float *verts, int32_t num_verts,
    const int32_t *tris, int32_t num_tris) {
  if (!verts || !tris || num_verts <= 0 || num_tris <= 0) {
    return nullptr;
  }
  const size_t nv3 = static_cast<size_t>(num_verts) * 3;
  const size_t nt3 = static_cast<size_t>(num_tris) * 3;
  for (size_t k = 0; k < nv3; ++k) {
    if (!std::isfinite(verts[k])) return nullptr;
  }
  for (size_t k = 0; k < nt3; ++k) {
    if (tris[k] < 0 || tris[k] >= num_verts) return nullptr;
  }

  auto *bvh = new (std::nothrow) AngeloDefBvh();
  if (!bvh) return nullptr;
  try {
    bvh->num_verts = num_verts;
    bvh->num_tris = num_tris;
    bvh->verts.assign(verts, verts + nv3);
    bvh->tris.assign(tris, tris + nt3);
    bvh->tri_order.resize(num_tris);
    std::iota(bvh->tri_order.begin(), bvh->tri_order.end(), 0);
    bvh->nodes.reserve(static_cast<size_t>(num_tris) * 2);
    angelo_def::build_bvh_rec(bvh->nodes, bvh->tri_order, bvh->verts, bvh->tris, 0, num_tris);

    bvh->face_nrm.assign(nt3, 0.0f);
    bvh->vert_nrm.assign(nv3, 0.0f);
    bvh->tri_edge_nrm.assign(static_cast<size_t>(num_tris) * 9, 0.0f);

    std::unordered_map<uint64_t, angelo_def::Vec3> edge_sum;
    edge_sum.reserve(static_cast<size_t>(num_tris) * 2);
    auto edge_key = [](int32_t a, int32_t b) -> uint64_t {
      uint32_t lo = static_cast<uint32_t>(a < b ? a : b);
      uint32_t hi = static_cast<uint32_t>(a < b ? b : a);
      return (static_cast<uint64_t>(lo) << 32) | static_cast<uint64_t>(hi);
    };

    for (int32_t ti = 0; ti < num_tris; ++ti) {
      const int32_t i0 = tris[ti * 3 + 0];
      const int32_t i1 = tris[ti * 3 + 1];
      const int32_t i2 = tris[ti * 3 + 2];
      angelo_def::Vec3 p0 = angelo_def::load_v3(bvh->verts.data(), i0);
      angelo_def::Vec3 p1 = angelo_def::load_v3(bvh->verts.data(), i1);
      angelo_def::Vec3 p2 = angelo_def::load_v3(bvh->verts.data(), i2);
      angelo_def::Vec3 fn_raw = angelo_def::cross3(p1 - p0, p2 - p0);
      float fl = angelo_def::len3(fn_raw);
      if (fl <= 1e-10f) continue;
      angelo_def::Vec3 fn = fn_raw * (1.0f / fl);
      angelo_def::store_v3(bvh->face_nrm.data(), ti, fn);

      auto corner_angle = [](angelo_def::Vec3 u, angelo_def::Vec3 v) -> float {
        float lu = angelo_def::len3(u), lv = angelo_def::len3(v);
        if (lu <= 1e-10f || lv <= 1e-10f) return 0.0f;
        float c = std::max(-1.0f, std::min(1.0f, angelo_def::dot3(u, v) / (lu * lv)));
        return std::acos(c);
      };
      float a0 = corner_angle(p1 - p0, p2 - p0);
      float a1 = corner_angle(p2 - p1, p0 - p1);
      float a2 = corner_angle(p0 - p2, p1 - p2);
      angelo_def::add_v3(bvh->vert_nrm.data(), i0, fn * a0);
      angelo_def::add_v3(bvh->vert_nrm.data(), i1, fn * a1);
      angelo_def::add_v3(bvh->vert_nrm.data(), i2, fn * a2);

      const int32_t ev[3][2] = {{i0, i1}, {i1, i2}, {i2, i0}};
      for (int e = 0; e < 3; ++e) {
        auto &acc = edge_sum[edge_key(ev[e][0], ev[e][1])];
        acc = acc + fn;
      }
    }

    for (int32_t vi = 0; vi < num_verts; ++vi) {
      angelo_def::Vec3 vn = angelo_def::load_v3(bvh->vert_nrm.data(), vi);
      float vl = angelo_def::len3(vn);
      if (vl > 1e-8f) angelo_def::store_v3(bvh->vert_nrm.data(), vi, vn * (1.0f / vl));
    }
    for (int32_t ti = 0; ti < num_tris; ++ti) {
      const int32_t i0 = tris[ti * 3 + 0];
      const int32_t i1 = tris[ti * 3 + 1];
      const int32_t i2 = tris[ti * 3 + 2];
      angelo_def::Vec3 fn = angelo_def::load_v3(bvh->face_nrm.data(), ti);
      const int32_t ev[3][2] = {{i0, i1}, {i1, i2}, {i2, i0}};
      for (int e = 0; e < 3; ++e) {
        auto it = edge_sum.find(edge_key(ev[e][0], ev[e][1]));
        angelo_def::Vec3 en = (it != edge_sum.end()) ? it->second : fn;
        float el = angelo_def::len3(en);
        angelo_def::Vec3 out_en = (el > 1e-8f) ? (en * (1.0f / el)) : fn;
        angelo_def::store_v3(bvh->tri_edge_nrm.data(), ti * 3 + e, out_en);
      }
    }
  } catch (...) {
    delete bvh;
    return nullptr;
  }
  return bvh;
}

ANGELO_DEF_API void angelo_def_bvh_destroy(AngeloDefBvh *bvh) {
  delete bvh;
}

ANGELO_DEF_API int32_t angelo_def_bvh_query(
    const AngeloDefBvh *bvh,
    const float *points, int32_t num_points, float max_radius,
    float *out_nearest, float *out_normals, float *out_signed,
    int32_t *out_tri_idx, float *out_bary) {
  if (!bvh || num_points < 0 || (num_points > 0 && !points)) return -1;
  if (num_points == 0) return 0;
  if (bvh->nodes.empty() || bvh->num_tris <= 0) return -1;

  const bool bounded = (max_radius > 0.0f && std::isfinite(max_radius));
  const float init_d2 = bounded ? (max_radius * max_radius) : 1e30f;

  try {
    angelo_def::parallel_for_chunks(num_points, 64, [&](int32_t p0, int32_t p1) {
    int32_t stack[64];
    for (int32_t pi = p0; pi < p1; ++pi) {
      angelo_def::Vec3 p = angelo_def::load_v3(points, pi);
      if (!std::isfinite(p.x) || !std::isfinite(p.y) || !std::isfinite(p.z)) {
        if (out_nearest) angelo_def::store_v3(out_nearest, pi, {0, 0, 0});
        if (out_normals) angelo_def::store_v3(out_normals, pi, {0, -1, 0});
        if (out_signed) out_signed[pi] = 0.0f;
        if (out_tri_idx) out_tri_idx[pi] = -1;
        if (out_bary) angelo_def::store_v3(out_bary, pi, {1, 0, 0});
        continue;
      }

      float best_d2 = init_d2;
      int32_t best_tri = -1;
      angelo_def::Vec3 best_pt = {0, 0, 0};
      float best_bary[3] = {1.0f, 0.0f, 0.0f};

      int32_t sp = 0;
      stack[sp++] = 0;
      while (sp > 0) {
        const angelo_def::BvhNode &nd = bvh->nodes[stack[--sp]];
        if (angelo_def::box_dist_sq(nd.bmin, nd.bmax, p) > best_d2) continue;
        if (nd.right < 0) {
          const int32_t start = nd.left;
          const int32_t cnt = -nd.right;
          for (int32_t k = 0; k < cnt; ++k) {
            const int32_t ti = bvh->tri_order[start + k];
            angelo_def::Vec3 a = angelo_def::load_v3(bvh->verts.data(), bvh->tris[ti * 3 + 0]);
            angelo_def::Vec3 b = angelo_def::load_v3(bvh->verts.data(), bvh->tris[ti * 3 + 1]);
            angelo_def::Vec3 c = angelo_def::load_v3(bvh->verts.data(), bvh->tris[ti * 3 + 2]);
            float bary[3];
            angelo_def::Vec3 cp = angelo_def::closest_point_tri(a, b, c, p, bary);
            float d2 = angelo_def::len_sq3(p - cp);
            if (d2 < best_d2 || (best_tri < 0 && !bounded && d2 <= best_d2)) {
              best_d2 = d2;
              best_tri = ti;
              best_pt = cp;
              best_bary[0] = bary[0]; best_bary[1] = bary[1]; best_bary[2] = bary[2];
            }
          }
        } else {
          float dl = angelo_def::box_dist_sq(bvh->nodes[nd.left].bmin, bvh->nodes[nd.left].bmax, p);
          float dr = angelo_def::box_dist_sq(bvh->nodes[nd.right].bmin, bvh->nodes[nd.right].bmax, p);
          if (dl < dr) {
            if (dr <= best_d2 && sp < 63) stack[sp++] = nd.right;
            if (dl <= best_d2 && sp < 63) stack[sp++] = nd.left;
          } else {
            if (dl <= best_d2 && sp < 63) stack[sp++] = nd.left;
            if (dr <= best_d2 && sp < 63) stack[sp++] = nd.right;
          }
        }
      }

      if (best_tri < 0) {
        if (out_nearest) angelo_def::store_v3(out_nearest, pi, p);
        if (out_normals) angelo_def::store_v3(out_normals, pi, {0, -1, 0});
        if (out_signed) out_signed[pi] = 1e6f;
        if (out_tri_idx) out_tri_idx[pi] = -1;
        if (out_bary) angelo_def::store_v3(out_bary, pi, {1, 0, 0});
        continue;
      }

      const int32_t i0 = bvh->tris[best_tri * 3 + 0];
      const int32_t i1 = bvh->tris[best_tri * 3 + 1];
      const int32_t i2 = bvh->tris[best_tri * 3 + 2];
      const float eps = 1e-4f;
      const bool z0 = best_bary[0] < eps;
      const bool z1 = best_bary[1] < eps;
      const bool z2 = best_bary[2] < eps;
      angelo_def::Vec3 pn = angelo_def::load_v3(bvh->face_nrm.data(), best_tri);
      if (z1 && z2) {
        pn = angelo_def::load_v3(bvh->vert_nrm.data(), i0);
      } else if (z0 && z2) {
        pn = angelo_def::load_v3(bvh->vert_nrm.data(), i1);
      } else if (z0 && z1) {
        pn = angelo_def::load_v3(bvh->vert_nrm.data(), i2);
      } else if (z2) {
        pn = angelo_def::load_v3(bvh->tri_edge_nrm.data(), best_tri * 3 + 0);
      } else if (z0) {
        pn = angelo_def::load_v3(bvh->tri_edge_nrm.data(), best_tri * 3 + 1);
      } else if (z1) {
        pn = angelo_def::load_v3(bvh->tri_edge_nrm.data(), best_tri * 3 + 2);
      }
      float pnl = angelo_def::len3(pn);
      if (pnl <= 1e-8f) {
        pn = angelo_def::load_v3(bvh->face_nrm.data(), best_tri);
        pnl = angelo_def::len3(pn);
      }
      angelo_def::Vec3 diff = p - best_pt;
      float dist = std::sqrt(std::max(0.0f, best_d2));
      if (pnl <= 1e-8f) {
        pn = (dist > 1e-8f) ? (diff * (1.0f / dist)) : angelo_def::make_v3(0.0f, -1.0f, 0.0f);
      } else {
        pn = pn * (1.0f / pnl);
      }
      float dproj = angelo_def::dot3(diff, pn);
      float sd = (dist > 1e-8f) ? ((dproj >= 0.0f ? 1.0f : -1.0f) * dist) : 0.0f;

      if (out_nearest) angelo_def::store_v3(out_nearest, pi, best_pt);
      if (out_normals) angelo_def::store_v3(out_normals, pi, pn);
      if (out_signed) out_signed[pi] = sd;
      if (out_tri_idx) out_tri_idx[pi] = best_tri;
      if (out_bary) angelo_def::store_v3(out_bary, pi, {best_bary[0], best_bary[1], best_bary[2]});
    }
  });
  } catch (...) {
    return -1;
  }
  return 0;
}

} /* extern "C" */
