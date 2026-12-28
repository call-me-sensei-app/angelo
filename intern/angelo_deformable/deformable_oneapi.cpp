/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later
 *
 * Intel oneAPI / SYCL 2020 companion plugin for bf_intern_angelo_deformable.
 * Loaded dynamically via dlopen/LoadLibrary so non-Intel systems carry zero libsycl dependency.
 */

#ifdef ANGELO_DEF_HAS_ONEAPI

#include <sycl/sycl.hpp>

#include "angelo_deformable_api.h"
#include "deformable_plugin.h"

#include <algorithm>
#include <atomic>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <memory>
#include <mutex>
#include <vector>

namespace {

struct DefOneApiCache {
  uint64_t topo_sig = 0;
  int32_t V = 0, ne = 0, nb = 0, ns = 0;
  float *d_pos = nullptr, *d_im = nullptr, *d_dx = nullptr;
  uint32_t *d_deg = nullptr;
  int32_t *d_e = nullptr, *d_b = nullptr, *d_s = nullptr;
  float *d_er = nullptr, *d_ea = nullptr, *d_le = nullptr;
  float *d_br = nullptr, *d_ba = nullptr, *d_lb = nullptr;
  float *d_sr = nullptr, *d_sa = nullptr, *d_ls = nullptr;

  void release(sycl::queue &q) noexcept
  {
    try { q.wait(); } catch (...) {}
    auto fn = [&](auto *&p) { if (p) { try { sycl::free(p, q); } catch (...) {} p = nullptr; } };
    fn(d_pos); fn(d_im); fn(d_dx); fn(d_deg);
    fn(d_e); fn(d_b); fn(d_s);
    fn(d_er); fn(d_ea); fn(d_le);
    fn(d_br); fn(d_ba); fn(d_lb);
    fn(d_sr); fn(d_sa); fn(d_ls);
    topo_sig = 0; V = ne = nb = ns = 0;
  }
};

struct DefOneApiState {
  /* Constructed lazily inside try/catch in get_state(): a value-member sycl::queue
   * default-constructs with sycl::default_selector_v and throws uncaught sycl::exception
   * (0xe06d7363 on Windows) on machines without any SYCL/OpenCL/Level-Zero device. */
  std::unique_ptr<sycl::queue> q;
  std::shared_ptr<std::atomic<bool>> async_err;
  bool ready = false;
  int32_t max_wg = 256;
  char name[128] = {0};
  std::mutex mtx;
  DefOneApiCache cache;

  ~DefOneApiState()
  {
    if (ready && q) cache.release(*q);
  }
};

static uint64_t def_topo_signature(const AngeloDefMultilayerDesc *d)
{
  uint64_t h = 14695981039346656037ull;
  auto mix = [&](uint64_t v) { h ^= v; h *= 1099511628211ull; };
  mix(uint64_t(d->total_verts)); mix(uint64_t(d->total_edges));
  mix(uint64_t(d->total_bends)); mix(uint64_t(d->total_seams));
  mix(uint64_t(d->num_layers));
  mix(reinterpret_cast<uintptr_t>(d->edges));
  mix(reinterpret_cast<uintptr_t>(d->bends));
  mix(reinterpret_cast<uintptr_t>(d->seams));
  if (d->total_edges > 0 && d->edges) {
    mix(uint64_t(d->edges[0])); mix(uint64_t(d->edges[d->total_edges * 2 - 1]));
  }
  return h;
}

static DefOneApiState &get_state()
{
  static DefOneApiState st;
  static std::once_flag once;
  std::call_once(once, []() {
    try {
      sycl::device dev(sycl::gpu_selector_v);
      st.async_err = std::make_shared<std::atomic<bool>>(false);
      auto async_err_ref = st.async_err;
      auto async_handler = [async_err_ref](sycl::exception_list el) {
        if (async_err_ref) async_err_ref->store(true, std::memory_order_relaxed);
        for (const auto &e : el) {
          try { std::rethrow_exception(e); } catch (...) {}
        }
      };
      st.q = std::make_unique<sycl::queue>(dev, async_handler, sycl::property::queue::in_order{});
      std::string nm = dev.get_info<sycl::info::device::name>();
      std::snprintf(st.name, sizeof(st.name), "%.116s (oneAPI)", nm.c_str());
      st.max_wg = int32_t(std::min<size_t>(1024, dev.get_info<sycl::info::device::max_work_group_size>()));
      st.ready = true;
    }
    catch (...) {
      st.q.reset();
      st.ready = false;
    }
  });
  return st;
}

static int32_t oneapi_query_info(char *device_name, int32_t name_cap, int32_t *max_tpg)
{
  try {
    DefOneApiState &st = get_state();
    if (!st.ready || !st.q) return 0;
    if (device_name && name_cap > 0) std::snprintf(device_name, size_t(name_cap), "%s", st.name);
    if (max_tpg) *max_tpg = st.max_wg;
    return 1;
  }
  catch (...) {
    return 0;
  }
}

static int32_t oneapi_ml_xpbd_solve_v2(const AngeloDefMultilayerDesc *desc, const float *bend_alpha,
                                       float *inout_pos, int32_t iters, float stretch_boost,
                                       float bend_boost, float seam_boost)
{
  DefOneApiState &st = get_state();
  if (!st.ready || !st.q || !desc || !inout_pos || desc->total_verts <= 0) return 0;
  std::lock_guard<std::mutex> lk(st.mtx);
  auto &c = st.cache;
  sycl::queue &q = *st.q;
  if (st.async_err) st.async_err->store(false, std::memory_order_relaxed);
  /* Host staging vectors live outside try/catch so even on synchronous queue submission throw,
   * catch(...) drains q via c.release(q) before ba_h / sa_h / pos_out_h are destroyed. */
  std::vector<float> ba_h;
  std::vector<float> sa_h;
  std::vector<float> pos_out_h;
  try {
    const int32_t V = desc->total_verts;
    const int32_t ne = desc->total_edges, nb = desc->total_bends, ns = desc->total_seams;
    const uint64_t sig = def_topo_signature(desc);
    const bool reallocated = (c.topo_sig != sig || c.V != V || c.ne != ne || c.nb != nb || c.ns != ns);
    if (reallocated) {
      c.release(q);
      c.d_pos = sycl::malloc_device<float>(size_t(V) * 3, q);
      c.d_im = sycl::malloc_device<float>(size_t(V), q);
      c.d_dx = sycl::malloc_device<float>(size_t(V) * 3, q);
      c.d_deg = sycl::malloc_device<uint32_t>(size_t(V), q);
      if (!c.d_pos || !c.d_im || !c.d_dx || !c.d_deg) { c.release(q); return 0; }
      if (ne > 0) {
        c.d_e = sycl::malloc_device<int32_t>(size_t(ne) * 2, q);
        c.d_er = sycl::malloc_device<float>(size_t(ne), q);
        c.d_ea = sycl::malloc_device<float>(size_t(ne), q);
        c.d_le = sycl::malloc_device<float>(size_t(ne), q);
        if (!c.d_e || !c.d_er || !c.d_ea || !c.d_le) { c.release(q); return 0; }
      }
      if (nb > 0) {
        c.d_b = sycl::malloc_device<int32_t>(size_t(nb) * 2, q);
        c.d_br = sycl::malloc_device<float>(size_t(nb), q);
        c.d_ba = sycl::malloc_device<float>(size_t(nb), q);
        c.d_lb = sycl::malloc_device<float>(size_t(nb), q);
        if (!c.d_b || !c.d_br || !c.d_ba || !c.d_lb) { c.release(q); return 0; }
      }
      if (ns > 0) {
        c.d_s = sycl::malloc_device<int32_t>(size_t(ns) * 2, q);
        c.d_sr = sycl::malloc_device<float>(size_t(ns), q);
        c.d_sa = sycl::malloc_device<float>(size_t(ns), q);
        c.d_ls = sycl::malloc_device<float>(size_t(ns), q);
        if (!c.d_s || !c.d_sr || !c.d_sa || !c.d_ls) { c.release(q); return 0; }
      }
      c.topo_sig = sig; c.V = V; c.ne = ne; c.nb = nb; c.ns = ns;
    }

    /* Always refresh topology & material buffers (inv_mass, rest lengths, compliance) and keep
     * host staging vectors alive through wait_and_throw() and exception unwinding. */
    ba_h.assign(static_cast<size_t>(std::max(1, nb)), 0.0f);
    sa_h.assign(static_cast<size_t>(std::max(1, ns)), 0.0f);
    if (bend_alpha && nb > 0) {
      for (int32_t k = 0; k < nb; ++k) ba_h[size_t(k)] = bend_alpha[k];
    } else {
      for (int32_t li = 0; li < desc->num_layers; ++li) {
        const auto &ld = desc->layers[li];
        for (int32_t k = 0; k < ld.bend_count; ++k) ba_h[size_t(ld.bend_offset + k)] = ld.bend_alpha;
      }
    }
    for (int32_t li = 0; li < desc->num_layers; ++li) {
      const auto &ld = desc->layers[li];
      for (int32_t k = 0; k < ld.seam_count; ++k) sa_h[size_t(ld.seam_offset + k)] = ld.seam_alpha;
    }
    q.memcpy(c.d_im, desc->inv_mass, size_t(V) * sizeof(float));
    if (ne > 0) {
      q.memcpy(c.d_e, desc->edges, size_t(ne) * 2 * sizeof(int32_t));
      q.memcpy(c.d_er, desc->edge_rest_len, size_t(ne) * sizeof(float));
      q.memcpy(c.d_ea, desc->edge_alpha, size_t(ne) * sizeof(float));
    }
    if (nb > 0) {
      q.memcpy(c.d_b, desc->bends, size_t(nb) * 2 * sizeof(int32_t));
      q.memcpy(c.d_br, desc->bend_rest_len, size_t(nb) * sizeof(float));
      q.memcpy(c.d_ba, ba_h.data(), size_t(nb) * sizeof(float));
    }
    if (ns > 0) {
      q.memcpy(c.d_s, desc->seams, size_t(ns) * 2 * sizeof(int32_t));
      q.memcpy(c.d_sr, desc->seam_rest_len, size_t(ns) * sizeof(float));
      q.memcpy(c.d_sa, sa_h.data(), size_t(ns) * sizeof(float));
    }
    q.memcpy(c.d_pos, inout_pos, size_t(V) * 3 * sizeof(float));
    if (ne > 0) q.memset(c.d_le, 0, size_t(ne) * sizeof(float));
    if (nb > 0) q.memset(c.d_lb, 0, size_t(nb) * sizeof(float));
    if (ns > 0) q.memset(c.d_ls, 0, size_t(ns) * sizeof(float));
    q.wait_and_throw();
    if (st.async_err && st.async_err->load(std::memory_order_relaxed)) {
      c.release(q);
      return 0;
    }

    float *d_pos = c.d_pos, *d_im = c.d_im, *d_dx = c.d_dx;
    uint32_t *d_deg = c.d_deg;

    auto run_pass = [&](int32_t *dp, float *dr, float *da, float *dl, int32_t cnt,
                        float boost, float lo_r, float hi_r) {
      if (cnt <= 0) return;
      q.memset(d_dx, 0, size_t(V) * 3 * sizeof(float));
      q.memset(d_deg, 0, size_t(V) * sizeof(uint32_t));
      q.parallel_for(sycl::range<1>(size_t(cnt)), [=](sycl::id<1> id) {
        int i = int(id[0]);
        int a = dp[i * 2], b = dp[i * 2 + 1];
        float wa = d_im[a], wb = d_im[b], wsum = wa + wb;
        if (wsum <= 1e-12f) return;
        float dx = d_pos[b * 3] - d_pos[a * 3];
        float dy = d_pos[b * 3 + 1] - d_pos[a * 3 + 1];
        float dz = d_pos[b * 3 + 2] - d_pos[a * 3 + 2];
        float len = sycl::sqrt(dx * dx + dy * dy + dz * dz);
        if (len <= 1e-8f) return;
        float r = dr[i];
        float target = r;
        if (lo_r > 0.0f && hi_r > 0.0f && r > 1e-8f) {
          float ratio = len / r;
          if (ratio >= lo_r && ratio <= hi_r) return;
          target = (ratio < lo_r) ? (r * lo_r) : (r * hi_r);
        }
        float dlam = -((len - target) + da[i] * dl[i]) / (wsum + da[i]);
        dl[i] += dlam;
        float s = dlam / len;
        if (wa > 0.0f) {
          sycl::atomic_ref<float, sycl::memory_order::relaxed, sycl::memory_scope::device>(d_dx[a * 3]).fetch_add(-wa * s * dx);
          sycl::atomic_ref<float, sycl::memory_order::relaxed, sycl::memory_scope::device>(d_dx[a * 3 + 1]).fetch_add(-wa * s * dy);
          sycl::atomic_ref<float, sycl::memory_order::relaxed, sycl::memory_scope::device>(d_dx[a * 3 + 2]).fetch_add(-wa * s * dz);
          sycl::atomic_ref<uint32_t, sycl::memory_order::relaxed, sycl::memory_scope::device>(d_deg[a]).fetch_add(1u);
        }
        if (wb > 0.0f) {
          sycl::atomic_ref<float, sycl::memory_order::relaxed, sycl::memory_scope::device>(d_dx[b * 3]).fetch_add(wb * s * dx);
          sycl::atomic_ref<float, sycl::memory_order::relaxed, sycl::memory_scope::device>(d_dx[b * 3 + 1]).fetch_add(wb * s * dy);
          sycl::atomic_ref<float, sycl::memory_order::relaxed, sycl::memory_scope::device>(d_dx[b * 3 + 2]).fetch_add(wb * s * dz);
          sycl::atomic_ref<uint32_t, sycl::memory_order::relaxed, sycl::memory_scope::device>(d_deg[b]).fetch_add(1u);
        }
      });
      q.parallel_for(sycl::range<1>(size_t(V)), [=](sycl::id<1> id) {
        int v = int(id[0]);
        uint32_t d = d_deg[v];
        if (!d) return;
        float sc = boost / float(d);
        d_pos[v * 3 + 0] += d_dx[v * 3 + 0] * sc;
        d_pos[v * 3 + 1] += d_dx[v * 3 + 1] * sc;
        d_pos[v * 3 + 2] += d_dx[v * 3 + 2] * sc;
      });
    };

    /* Interleave seams, stretch edges, and bends inside each iteration (parity with Metal/HIP/CPU). */
    for (int32_t it = 0; it < iters; ++it) {
      run_pass(c.d_s, c.d_sr, c.d_sa, c.d_ls, ns, seam_boost, 0.0f, 0.0f);
      run_pass(c.d_e, c.d_er, c.d_ea, c.d_le, ne, stretch_boost, 0.0f, 0.0f);
      run_pass(c.d_b, c.d_br, c.d_ba, c.d_lb, nb, bend_boost, 0.82f, 1.18f);
    }
    pos_out_h.resize(size_t(V) * 3);
    q.memcpy(pos_out_h.data(), c.d_pos, size_t(V) * 3 * sizeof(float));
    q.wait_and_throw();
    if (st.async_err && st.async_err->load(std::memory_order_relaxed)) {
      c.release(q);
      return 0;
    }
    std::memcpy(inout_pos, pos_out_h.data(), size_t(V) * 3 * sizeof(float));
    return 1;
  }
  catch (...) {
    c.release(q);
    return 0;
  }
}

static int32_t oneapi_ml_xpbd_solve(const AngeloDefMultilayerDesc *desc, float *inout_pos,
                                    int32_t iters, float stretch_boost, float bend_boost, float seam_boost)
{
  return oneapi_ml_xpbd_solve_v2(desc, nullptr, inout_pos, iters, stretch_boost, bend_boost, seam_boost);
}

}  // namespace

extern "C" {

static const AngeloDefGpuVTable kOneApiDefVTable = {
    oneapi_query_info,
    nullptr,
    nullptr,
    nullptr,
    oneapi_ml_xpbd_solve,
};

ANGELO_DEF_API const AngeloDefGpuVTable *angelo_def_oneapi_get_vtable(void)
{
  return &kOneApiDefVTable;
}

ANGELO_DEF_API int32_t angelo_def_oneapi_ml_xpbd_solve_v2_entry(
    const AngeloDefMultilayerDesc *desc,
    const float *bend_alpha,
    float *inout_pos,
    int32_t iters,
    float stretch_boost,
    float bend_boost,
    float seam_boost)
{
  return oneapi_ml_xpbd_solve_v2(desc, bend_alpha, inout_pos, iters, stretch_boost, bend_boost, seam_boost);
}

}  // extern "C"

#endif  /* ANGELO_DEF_HAS_ONEAPI */
