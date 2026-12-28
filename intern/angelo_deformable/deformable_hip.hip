/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later
 *
 * AMD HIP / ROCm companion plugin for bf_intern_angelo_deformable.
 * Provides GPU-accelerated coupled multi-layer XPBD projection and device capability probing
 * loaded dynamically at runtime via dlopen/LoadLibrary (zero hard dep on non-AMD systems).
 */

#ifdef ANGELO_DEF_HAS_HIP

#include <hip/hip_runtime.h>

#include "angelo_deformable_api.h"
#include "deformable_plugin.h"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <mutex>
#include <vector>

namespace {

__global__ void hip_ml_distance_jacobi(
    const float *pos, const float *inv_mass, const int32_t *pairs,
    const float *rest_len, const float *alpha, int32_t count,
    float *lam, float *dx_acc, uint32_t *deg_acc, float lo_ratio, float hi_ratio)
{
  int i = blockIdx.x * blockDim.x + threadIdx.x;
  if (i >= count) return;
  int a = pairs[i * 2 + 0], b = pairs[i * 2 + 1];
  float wa = inv_mass[a], wb = inv_mass[b];
  float wsum = wa + wb;
  if (wsum <= 1e-12f) return;
  float dx = pos[b * 3 + 0] - pos[a * 3 + 0];
  float dy = pos[b * 3 + 1] - pos[a * 3 + 1];
  float dz = pos[b * 3 + 2] - pos[a * 3 + 2];
  float len = sqrtf(dx * dx + dy * dy + dz * dz);
  if (len <= 1e-8f) return;
  float r = rest_len[i];
  float target = r;
  if (lo_ratio > 0.0f && hi_ratio > 0.0f && r > 1e-8f) {
    float ratio = len / r;
    if (ratio >= lo_ratio && ratio <= hi_ratio) return;
    target = (ratio < lo_ratio) ? (r * lo_ratio) : (r * hi_ratio);
  }
  float C = len - target;
  float a_i = alpha[i];
  float dlam = -(C + a_i * lam[i]) / (wsum + a_i);
  lam[i] += dlam;
  float s = dlam / len;
  if (wa > 0.0f) {
    atomicAdd(&dx_acc[a * 3 + 0], -wa * s * dx);
    atomicAdd(&dx_acc[a * 3 + 1], -wa * s * dy);
    atomicAdd(&dx_acc[a * 3 + 2], -wa * s * dz);
    atomicAdd(&deg_acc[a], 1u);
  }
  if (wb > 0.0f) {
    atomicAdd(&dx_acc[b * 3 + 0], wb * s * dx);
    atomicAdd(&dx_acc[b * 3 + 1], wb * s * dy);
    atomicAdd(&dx_acc[b * 3 + 2], wb * s * dz);
    atomicAdd(&deg_acc[b], 1u);
  }
}

__global__ void hip_ml_apply_jacobi(float *pos, const float *dx_acc, const uint32_t *deg_acc,
                                    int32_t V, float boost)
{
  int v = blockIdx.x * blockDim.x + threadIdx.x;
  if (v >= V) return;
  uint32_t d = deg_acc[v];
  if (d == 0u) return;
  float sc = boost / float(d);
  pos[v * 3 + 0] += dx_acc[v * 3 + 0] * sc;
  pos[v * 3 + 1] += dx_acc[v * 3 + 1] * sc;
  pos[v * 3 + 2] += dx_acc[v * 3 + 2] * sc;
}

static int32_t hip_query_info(char *device_name, int32_t name_cap, int32_t *max_tpg)
{
  int cnt = 0;
  if (hipGetDeviceCount(&cnt) != hipSuccess || cnt <= 0) return 0;
  hipDeviceProp_t prop{};
  if (hipGetDeviceProperties(&prop, 0) != hipSuccess) return 0;
  if (device_name && name_cap > 0) std::snprintf(device_name, size_t(name_cap), "%.127s (HIP)", prop.name);
  if (max_tpg) *max_tpg = prop.maxThreadsPerBlock;
  return 1;
}

struct HipDefCache {
  std::mutex mtx;
  uint64_t topo_sig = 0;
  int32_t V = 0, ne = 0, nb = 0, ns = 0;
  float *d_pos = nullptr, *d_im = nullptr, *d_dx = nullptr;
  uint32_t *d_deg = nullptr;
  int32_t *d_e = nullptr, *d_b = nullptr, *d_s = nullptr;
  float *d_er = nullptr, *d_ea = nullptr, *d_le = nullptr;
  float *d_br = nullptr, *d_ba = nullptr, *d_lb = nullptr;
  float *d_sr = nullptr, *d_sa = nullptr, *d_ls = nullptr;

  void release() noexcept
  {
    auto fn = [](auto *&p) { if (p) { hipFree(p); p = nullptr; } };
    fn(d_pos); fn(d_im); fn(d_dx); fn(d_deg);
    fn(d_e); fn(d_b); fn(d_s);
    fn(d_er); fn(d_ea); fn(d_le);
    fn(d_br); fn(d_ba); fn(d_lb);
    fn(d_sr); fn(d_sa); fn(d_ls);
    topo_sig = 0; V = ne = nb = ns = 0;
  }
  ~HipDefCache() { release(); }
};

static HipDefCache &get_hip_cache()
{
  static HipDefCache cache;
  return cache;
}

static uint64_t hip_topo_sig(const AngeloDefMultilayerDesc *d)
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

static int32_t hip_ml_xpbd_solve_v2(const AngeloDefMultilayerDesc *desc, const float *bend_alpha,
                                    float *inout_pos, int32_t iters, float stretch_boost,
                                    float bend_boost, float seam_boost)
{
  if (!desc || !inout_pos || desc->total_verts <= 0) return 0;
  auto &c = get_hip_cache();
  std::lock_guard<std::mutex> lk(c.mtx);
  const int32_t V = desc->total_verts;
  const int32_t ne = desc->total_edges, nb = desc->total_bends, ns = desc->total_seams;
  const uint64_t sig = hip_topo_sig(desc);
  if (c.topo_sig != sig || c.V != V || c.ne != ne || c.nb != nb || c.ns != ns) {
    c.release();
    if (hipMalloc(&c.d_pos, size_t(V) * 3 * sizeof(float)) != hipSuccess ||
        hipMalloc(&c.d_im, size_t(V) * sizeof(float)) != hipSuccess ||
        hipMalloc(&c.d_dx, size_t(V) * 3 * sizeof(float)) != hipSuccess ||
        hipMalloc(&c.d_deg, size_t(V) * sizeof(uint32_t)) != hipSuccess)
    {
      c.release(); return 0;
    }
    if (ne > 0) {
      if (hipMalloc(&c.d_e, size_t(ne) * 2 * sizeof(int32_t)) != hipSuccess ||
          hipMalloc(&c.d_er, size_t(ne) * sizeof(float)) != hipSuccess ||
          hipMalloc(&c.d_ea, size_t(ne) * sizeof(float)) != hipSuccess ||
          hipMalloc(&c.d_le, size_t(ne) * sizeof(float)) != hipSuccess)
      {
        c.release(); return 0;
      }
    }
    if (nb > 0) {
      if (hipMalloc(&c.d_b, size_t(nb) * 2 * sizeof(int32_t)) != hipSuccess ||
          hipMalloc(&c.d_br, size_t(nb) * sizeof(float)) != hipSuccess ||
          hipMalloc(&c.d_ba, size_t(nb) * sizeof(float)) != hipSuccess ||
          hipMalloc(&c.d_lb, size_t(nb) * sizeof(float)) != hipSuccess)
      {
        c.release(); return 0;
      }
    }
    if (ns > 0) {
      if (hipMalloc(&c.d_s, size_t(ns) * 2 * sizeof(int32_t)) != hipSuccess ||
          hipMalloc(&c.d_sr, size_t(ns) * sizeof(float)) != hipSuccess ||
          hipMalloc(&c.d_sa, size_t(ns) * sizeof(float)) != hipSuccess ||
          hipMalloc(&c.d_ls, size_t(ns) * sizeof(float)) != hipSuccess)
      {
        c.release(); return 0;
      }
    }
    c.topo_sig = sig; c.V = V; c.ne = ne; c.nb = nb; c.ns = ns;
  }
  /* Refresh topology and material buffers each solve so updated rest lengths / compliance / inv_mass are never stale. */
  std::vector<float> ba_h(size_t(std::max(1, nb)), 0.0f);
  std::vector<float> sa_h(size_t(std::max(1, ns)), 0.0f);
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
  if (hipMemcpy(c.d_im, desc->inv_mass, size_t(V) * sizeof(float), hipMemcpyHostToDevice) != hipSuccess ||
      (ne > 0 && (hipMemcpy(c.d_e, desc->edges, size_t(ne) * 2 * sizeof(int32_t), hipMemcpyHostToDevice) != hipSuccess ||
                  hipMemcpy(c.d_er, desc->edge_rest_len, size_t(ne) * sizeof(float), hipMemcpyHostToDevice) != hipSuccess ||
                  hipMemcpy(c.d_ea, desc->edge_alpha, size_t(ne) * sizeof(float), hipMemcpyHostToDevice) != hipSuccess)) ||
      (nb > 0 && (hipMemcpy(c.d_b, desc->bends, size_t(nb) * 2 * sizeof(int32_t), hipMemcpyHostToDevice) != hipSuccess ||
                  hipMemcpy(c.d_br, desc->bend_rest_len, size_t(nb) * sizeof(float), hipMemcpyHostToDevice) != hipSuccess ||
                  hipMemcpy(c.d_ba, ba_h.data(), size_t(nb) * sizeof(float), hipMemcpyHostToDevice) != hipSuccess)) ||
      (ns > 0 && (hipMemcpy(c.d_s, desc->seams, size_t(ns) * 2 * sizeof(int32_t), hipMemcpyHostToDevice) != hipSuccess ||
                  hipMemcpy(c.d_sr, desc->seam_rest_len, size_t(ns) * sizeof(float), hipMemcpyHostToDevice) != hipSuccess ||
                  hipMemcpy(c.d_sa, sa_h.data(), size_t(ns) * sizeof(float), hipMemcpyHostToDevice) != hipSuccess)) ||
      hipMemcpy(c.d_pos, inout_pos, size_t(V) * 3 * sizeof(float), hipMemcpyHostToDevice) != hipSuccess)
  {
    return 0;
  }
  if ((ne > 0 && hipMemset(c.d_le, 0, size_t(ne) * sizeof(float)) != hipSuccess) ||
      (nb > 0 && hipMemset(c.d_lb, 0, size_t(nb) * sizeof(float)) != hipSuccess) ||
      (ns > 0 && hipMemset(c.d_ls, 0, size_t(ns) * sizeof(float)) != hipSuccess))
  {
    return 0;
  }

  auto run_pass = [&](int32_t *pairs, float *rest, float *alpha, float *lam, int32_t cnt,
                      float boost, float lo_r, float hi_r) -> bool {
    if (cnt <= 0) return true;
    if (hipMemset(c.d_dx, 0, size_t(V) * 3 * sizeof(float)) != hipSuccess ||
        hipMemset(c.d_deg, 0, size_t(V) * sizeof(uint32_t)) != hipSuccess)
    {
      return false;
    }
    hipLaunchKernelGGL(hip_ml_distance_jacobi, dim3((cnt + 255) / 256), dim3(256), 0, 0,
                       c.d_pos, c.d_im, pairs, rest, alpha, cnt, lam, c.d_dx, c.d_deg, lo_r, hi_r);
    if (hipGetLastError() != hipSuccess) return false;
    hipLaunchKernelGGL(hip_ml_apply_jacobi, dim3((V + 255) / 256), dim3(256), 0, 0,
                       c.d_pos, c.d_dx, c.d_deg, V, boost);
    return hipGetLastError() == hipSuccess;
  };
  for (int32_t it = 0; it < iters; ++it) {
    if (!run_pass(c.d_s, c.d_sr, c.d_sa, c.d_ls, ns, seam_boost, 0.0f, 0.0f) ||
        !run_pass(c.d_e, c.d_er, c.d_ea, c.d_le, ne, stretch_boost, 0.0f, 0.0f) ||
        !run_pass(c.d_b, c.d_br, c.d_ba, c.d_lb, nb, bend_boost, 0.82f, 1.18f))
    {
      return 0;
    }
  }
  bool ok = (hipDeviceSynchronize() == hipSuccess &&
             hipMemcpy(inout_pos, c.d_pos, size_t(V) * 3 * sizeof(float), hipMemcpyDeviceToHost) == hipSuccess);
  return ok ? 1 : 0;
}

static int32_t hip_ml_xpbd_solve(const AngeloDefMultilayerDesc *desc, float *inout_pos,
                                 int32_t iters, float stretch_boost, float bend_boost, float seam_boost)
{
  return hip_ml_xpbd_solve_v2(desc, nullptr, inout_pos, iters, stretch_boost, bend_boost, seam_boost);
}

}  // namespace

extern "C" {

static const AngeloDefGpuVTable kHipDefVTable = {
    hip_query_info,
    nullptr,
    nullptr,
    nullptr,
    hip_ml_xpbd_solve,
};

ANGELO_DEF_API const AngeloDefGpuVTable *angelo_def_hip_get_vtable(void)
{
  return &kHipDefVTable;
}

ANGELO_DEF_API int32_t angelo_def_hip_ml_xpbd_solve_v2_entry(
    const AngeloDefMultilayerDesc *desc,
    const float *bend_alpha,
    float *inout_pos,
    int32_t iters,
    float stretch_boost,
    float bend_boost,
    float seam_boost)
{
  return hip_ml_xpbd_solve_v2(desc, bend_alpha, inout_pos, iters, stretch_boost, bend_boost, seam_boost);
}

}  // extern "C"

#endif  /* ANGELO_DEF_HAS_HIP */
