/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later
 *
 * NVIDIA CUDA compute kernels + dynamic runtime NVRTC JIT compiler (zero hard link dependency
 * on libnvrtc or libcuda) for Angelo v4.0.0 Jupitershot Geometry/Physics:
 *  - JUPITER-05: Live runtime CUDA C++ -> PTX JIT via dlopen/LoadLibrary (libnvrtc + libcuda)
 *  - JUPITER-07: Graph-colored race-free forward compliant XPBD CUDA solver
 */

#ifdef ANGELO_GPUSIM_HAS_CUDA

#define ANGELO_JUPITER_GEOM_INTERNAL
#include "angelo_jupiter_geom_api.h"

#if !defined(ANGELO_GPUSIM_HIP_BUILD) && !defined(__HIP_PLATFORM_AMD__)
#  include <cuda_runtime.h>
#endif

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <mutex>
#include <new>
#include <string>
#include <unordered_map>
#include <utility>
#include <vector>

#if defined(_WIN32)
#  ifndef WIN32_LEAN_AND_MEAN
#    define WIN32_LEAN_AND_MEAN
#  endif
#  include <windows.h>
#  define ANGELO_CU_CALL __stdcall
#else
#  include <dlfcn.h>
#  define ANGELO_CU_CALL
#endif

namespace {

/* ==================== DYNAMIC NVRTC + CUDA DRIVER API LOADER ==================== */
/* Opaque ABI-matching declarations avoid build-time dependency on nvrtc.h / cuda.h. */

using NvrtcProgram = struct _angelo_nvrtcProgram *;
using NvrtcResult = int32_t;
using CuResult = int32_t;
using CuContext = void *;
using CuModule = void *;
using CuFunction = void *;
using CuStream = void *;

using FnNvrtcCreateProgram = NvrtcResult (*)(NvrtcProgram *,
                                             const char *,
                                             const char *,
                                             int32_t,
                                             const char *const *,
                                             const char *const *);
using FnNvrtcCompileProgram = NvrtcResult (*)(NvrtcProgram, int32_t, const char *const *);
using FnNvrtcGetPTXSize = NvrtcResult (*)(NvrtcProgram, size_t *);
using FnNvrtcGetPTX = NvrtcResult (*)(NvrtcProgram, char *);
using FnNvrtcDestroyProgram = NvrtcResult (*)(NvrtcProgram *);

using FnCuInit = CuResult(ANGELO_CU_CALL *)(uint32_t);
using FnCuCtxGetCurrent = CuResult(ANGELO_CU_CALL *)(CuContext *);
using FnCuModuleLoadData = CuResult(ANGELO_CU_CALL *)(CuModule *, const void *);
using FnCuModuleGetFunction = CuResult(ANGELO_CU_CALL *)(CuFunction *, CuModule, const char *);
using FnCuModuleUnload = CuResult(ANGELO_CU_CALL *)(CuModule);
using FnCuLaunchKernel = CuResult(ANGELO_CU_CALL *)(CuFunction,
                                                    uint32_t,
                                                    uint32_t,
                                                    uint32_t,
                                                    uint32_t,
                                                    uint32_t,
                                                    uint32_t,
                                                    uint32_t,
                                                    CuStream,
                                                    void **,
                                                    void **);

static void *dyn_open(const char *name)
{
#if defined(_WIN32)
  return static_cast<void *>(LoadLibraryA(name));
#else
  return dlopen(name, RTLD_NOW | RTLD_LOCAL);
#endif
}

static void *dyn_sym(void *lib, const char *sym)
{
  if (!lib) {
    return nullptr;
  }
#if defined(_WIN32)
  return reinterpret_cast<void *>(GetProcAddress(static_cast<HMODULE>(lib), sym));
#else
  return dlsym(lib, sym);
#endif
}

struct NvrtcRuntime {
  void *lib_nvrtc = nullptr;
  void *lib_cuda = nullptr;

  FnNvrtcCreateProgram nvrtcCreateProgram = nullptr;
  FnNvrtcCompileProgram nvrtcCompileProgram = nullptr;
  FnNvrtcGetPTXSize nvrtcGetPTXSize = nullptr;
  FnNvrtcGetPTX nvrtcGetPTX = nullptr;
  FnNvrtcDestroyProgram nvrtcDestroyProgram = nullptr;

  FnCuInit cuInit = nullptr;
  FnCuCtxGetCurrent cuCtxGetCurrent = nullptr;
  FnCuModuleLoadData cuModuleLoadData = nullptr;
  FnCuModuleGetFunction cuModuleGetFunction = nullptr;
  FnCuModuleUnload cuModuleUnload = nullptr;
  FnCuLaunchKernel cuLaunchKernel = nullptr;

  bool ready = false;
  int32_t compute_cap = 75;
};

static NvrtcRuntime &get_nvrtc_runtime()
{
  static NvrtcRuntime rt;
  static std::once_flag once;
  std::call_once(once, []() {
    int32_t dev_count = 0;
    if (cudaGetDeviceCount(&dev_count) != cudaSuccess || dev_count <= 0) {
      return;
    }
    cudaDeviceProp prop{};
    if (cudaGetDeviceProperties(&prop, 0) == cudaSuccess) {
      const int32_t cc = prop.major * 10 + prop.minor;
      rt.compute_cap = std::max<int32_t>(75, std::min<int32_t>(90, cc));
    }

#if defined(_WIN32)
    static const char *kNvrtcLibs[] = {
        "nvrtc64_126_0.dll",
        "nvrtc64_125_0.dll",
        "nvrtc64_124_0.dll",
        "nvrtc64_123_0.dll",
        "nvrtc64_122_0.dll",
        "nvrtc64_121_0.dll",
        "nvrtc64_120_0.dll",
        "nvrtc64_130_0.dll",
        "nvrtc64_112_0.dll",
        "nvrtc.dll",
    };
    static const char *kCudaLibs[] = {"nvcuda.dll"};
#else
    static const char *kNvrtcLibs[] = {
        "libnvrtc.so.12",
        "libnvrtc.so.13",
        "libnvrtc.so.11.2",
        "libnvrtc.so",
    };
    static const char *kCudaLibs[] = {"libcuda.so.1", "libcuda.so"};
#endif

    for (const char *name : kNvrtcLibs) {
      rt.lib_nvrtc = dyn_open(name);
      if (rt.lib_nvrtc) {
        break;
      }
    }
    for (const char *name : kCudaLibs) {
      rt.lib_cuda = dyn_open(name);
      if (rt.lib_cuda) {
        break;
      }
    }
    if (!rt.lib_nvrtc || !rt.lib_cuda) {
      return;
    }

    rt.nvrtcCreateProgram =
        reinterpret_cast<FnNvrtcCreateProgram>(dyn_sym(rt.lib_nvrtc, "nvrtcCreateProgram"));
    rt.nvrtcCompileProgram =
        reinterpret_cast<FnNvrtcCompileProgram>(dyn_sym(rt.lib_nvrtc, "nvrtcCompileProgram"));
    rt.nvrtcGetPTXSize =
        reinterpret_cast<FnNvrtcGetPTXSize>(dyn_sym(rt.lib_nvrtc, "nvrtcGetPTXSize"));
    rt.nvrtcGetPTX = reinterpret_cast<FnNvrtcGetPTX>(dyn_sym(rt.lib_nvrtc, "nvrtcGetPTX"));
    rt.nvrtcDestroyProgram =
        reinterpret_cast<FnNvrtcDestroyProgram>(dyn_sym(rt.lib_nvrtc, "nvrtcDestroyProgram"));

    rt.cuInit = reinterpret_cast<FnCuInit>(dyn_sym(rt.lib_cuda, "cuInit"));
    rt.cuCtxGetCurrent =
        reinterpret_cast<FnCuCtxGetCurrent>(dyn_sym(rt.lib_cuda, "cuCtxGetCurrent"));
    rt.cuModuleLoadData =
        reinterpret_cast<FnCuModuleLoadData>(dyn_sym(rt.lib_cuda, "cuModuleLoadData"));
    rt.cuModuleGetFunction =
        reinterpret_cast<FnCuModuleGetFunction>(dyn_sym(rt.lib_cuda, "cuModuleGetFunction"));
    rt.cuModuleUnload =
        reinterpret_cast<FnCuModuleUnload>(dyn_sym(rt.lib_cuda, "cuModuleUnload"));
    rt.cuLaunchKernel =
        reinterpret_cast<FnCuLaunchKernel>(dyn_sym(rt.lib_cuda, "cuLaunchKernel"));

    if (rt.nvrtcCreateProgram && rt.nvrtcCompileProgram && rt.nvrtcGetPTXSize && rt.nvrtcGetPTX &&
        rt.nvrtcDestroyProgram && rt.cuInit && rt.cuCtxGetCurrent && rt.cuModuleLoadData &&
        rt.cuModuleGetFunction && rt.cuModuleUnload && rt.cuLaunchKernel)
    {
      rt.ready = true;
    }
  });
  return rt;
}

struct JupiterCudaJitMod {
  CuModule mod = nullptr;
  CuFunction fn = nullptr;
};

/* ==================== POOLED CUDA ALLOCATOR ==================== */

struct JupiterCudaPool {
  struct Entry {
    void *ptr = nullptr;
    size_t cap = 0;
  };
  struct LeaseInfo {
    int dev = 0;
    size_t cap = 0;
  };
  struct DevPool {
    std::vector<Entry> free_list;
    size_t bytes = 0;
  };
  std::mutex mtx;
  std::unordered_map<int, DevPool> by_dev;
  std::unordered_map<void *, LeaseInfo> leased_caps;
  static constexpr size_t kMaxBytes = 256ULL * 1024ULL * 1024ULL;

  void *acquire(size_t req)
  {
    int dev = 0;
    if (cudaGetDevice(&dev) != cudaSuccess) {
      return nullptr;
    }
    const size_t sz = std::max<size_t>(req, 256u);
    std::lock_guard<std::mutex> lk(mtx);
    DevPool &dp = by_dev[dev];
    size_t best_i = SIZE_MAX;
    size_t best_c = SIZE_MAX;
    for (size_t i = 0; i < dp.free_list.size(); ++i) {
      if (dp.free_list[i].cap >= sz && dp.free_list[i].cap <= sz * 2 && dp.free_list[i].cap < best_c) {
        best_c = dp.free_list[i].cap;
        best_i = i;
      }
    }
    if (best_i != SIZE_MAX) {
      void *p = dp.free_list[best_i].ptr;
      const size_t actual_cap = dp.free_list[best_i].cap;
      dp.bytes -= actual_cap;
      dp.free_list[best_i] = dp.free_list.back();
      dp.free_list.pop_back();
      leased_caps[p] = {dev, actual_cap};
      return p;
    }
    void *p = nullptr;
    if (cudaMalloc(&p, sz) != cudaSuccess) {
      return nullptr;
    }
    try {
      leased_caps[p] = {dev, sz};
    }
    catch (...) {
      cudaFree(p);
      return nullptr;
    }
    return p;
  }

  void release(void *p, size_t req) noexcept
  {
    if (!p) {
      return;
    }
    try {
      std::lock_guard<std::mutex> lk(mtx);
      int dev = 0;
      size_t sz = std::max<size_t>(req, 256u);
      auto it = leased_caps.find(p);
      if (it != leased_caps.end()) {
        dev = it->second.dev;
        sz = it->second.cap;
        leased_caps.erase(it);
      }
      else if (cudaGetDevice(&dev) != cudaSuccess) {
        cudaFree(p);
        return;
      }
      if (sz > kMaxBytes / 2) {
        cudaFree(p);
        return;
      }
      DevPool &dp = by_dev[dev];
      while (!dp.free_list.empty() && dp.bytes + sz > kMaxBytes) {
        cudaFree(dp.free_list.front().ptr);
        dp.bytes -= dp.free_list.front().cap;
        dp.free_list.erase(dp.free_list.begin());
      }
      dp.free_list.push_back({p, sz});
      dp.bytes += sz;
    }
    catch (...) {
      cudaFree(p);
    }
  }

  ~JupiterCudaPool() = default;
};

static JupiterCudaPool &jupiter_cuda_pool()
{
  static JupiterCudaPool pool;
  return pool;
}

/* ==================== JUPITER-07: FORWARD XPBD CUDA KERNELS ==================== */

__global__ void cu_jupiter_xpbd_predict(float *pos,
                                        float *prev_pos,
                                        float *vel,
                                        const float *inv_mass,
                                        int32_t num_verts,
                                        float h,
                                        float gravity_z,
                                        float damp_fac)
{
  const int32_t v = int32_t(blockIdx.x * blockDim.x + threadIdx.x);
  if (v >= num_verts) {
    return;
  }
  const int32_t b = v * 3;
  const float px = pos[b + 0];
  const float py = pos[b + 1];
  const float pz = pos[b + 2];
  prev_pos[b + 0] = px;
  prev_pos[b + 1] = py;
  prev_pos[b + 2] = pz;

  if (inv_mass[v] > 0.0f) {
    const float vx = vel[b + 0] * damp_fac;
    const float vy = vel[b + 1] * damp_fac;
    const float vz = vel[b + 2] * damp_fac + gravity_z * h;
    vel[b + 0] = vx;
    vel[b + 1] = vy;
    vel[b + 2] = vz;
    pos[b + 0] = px + h * vx;
    pos[b + 1] = py + h * vy;
    pos[b + 2] = pz + h * vz;
  }
  else {
    vel[b + 0] = 0.0f;
    vel[b + 1] = 0.0f;
    vel[b + 2] = 0.0f;
  }
}

__global__ void cu_jupiter_xpbd_zero_lambda(float *lambdas, int32_t num_edges)
{
  const int32_t e = int32_t(blockIdx.x * blockDim.x + threadIdx.x);
  if (e < num_edges) {
    lambdas[e] = 0.0f;
  }
}

__global__ void cu_jupiter_xpbd_solve_color(float *pos,
                                            const float *inv_mass,
                                            const int32_t *edge_ij,
                                            const float *edge_rest,
                                            float *lambdas,
                                            int32_t num_verts,
                                            int32_t color_offset,
                                            int32_t color_count,
                                            float alpha_tilde)
{
  const int32_t local_e = int32_t(blockIdx.x * blockDim.x + threadIdx.x);
  if (local_e >= color_count) {
    return;
  }
  const int32_t e = color_offset + local_e;
  const int32_t i = edge_ij[e * 2 + 0];
  const int32_t j = edge_ij[e * 2 + 1];
  if (i < 0 || j < 0 || i >= num_verts || j >= num_verts || i == j) {
    return;
  }
  const float wi = fmaxf(inv_mass[i], 0.0f);
  const float wj = fmaxf(inv_mass[j], 0.0f);
  const float wsum = wi + wj;
  if (wsum <= 0.0f) {
    return;
  }

  const int32_t bi = i * 3;
  const int32_t bj = j * 3;
  const float dx = pos[bi + 0] - pos[bj + 0];
  const float dy = pos[bi + 1] - pos[bj + 1];
  const float dz = pos[bi + 2] - pos[bj + 2];
  const float dist = sqrtf(dx * dx + dy * dy + dz * dz + 1e-16f);
  const float inv_d = 1.0f / dist;
  const float nx = dx * inv_d;
  const float ny = dy * inv_d;
  const float nz = dz * inv_d;

  const float C = dist - edge_rest[e];
  const float denom = wsum + alpha_tilde;
  const float lam = lambdas[e];
  const float dlam = (-C - alpha_tilde * lam) / denom;
  lambdas[e] = lam + dlam;

  if (wi > 0.0f) {
    const float s = wi * dlam;
    pos[bi + 0] += s * nx;
    pos[bi + 1] += s * ny;
    pos[bi + 2] += s * nz;
  }
  if (wj > 0.0f) {
    const float s = wj * dlam;
    pos[bj + 0] -= s * nx;
    pos[bj + 1] -= s * ny;
    pos[bj + 2] -= s * nz;
  }
}

__global__ void cu_jupiter_xpbd_floor_vel(float *pos,
                                          const float *prev_pos,
                                          float *vel,
                                          const float *inv_mass,
                                          int32_t num_verts,
                                          float floor_z,
                                          float inv_h)
{
  const int32_t v = int32_t(blockIdx.x * blockDim.x + threadIdx.x);
  if (v >= num_verts) {
    return;
  }
  const int32_t b = v * 3;
  if (inv_mass[v] > 0.0f) {
    float pz = pos[b + 2];
    if (pz < floor_z) {
      pz = floor_z;
      pos[b + 2] = pz;
    }
    vel[b + 0] = (pos[b + 0] - prev_pos[b + 0]) * inv_h;
    vel[b + 1] = (pos[b + 1] - prev_pos[b + 1]) * inv_h;
    vel[b + 2] = (pz - prev_pos[b + 2]) * inv_h;
  }
  else {
    vel[b + 0] = 0.0f;
    vel[b + 1] = 0.0f;
    vel[b + 2] = 0.0f;
  }
}

}  // namespace

extern "C" {

int32_t angelo_jupiter_cuda_geom_available(void)
{
  int32_t count = 0;
  return (cudaGetDeviceCount(&count) == cudaSuccess && count > 0) ? 1 : 0;
}

int32_t angelo_jupiter_cuda_nvrtc_available(void)
{
  return get_nvrtc_runtime().ready ? 1 : 0;
}

int32_t angelo_jupiter_cuda_jit_compile_src(const char *cuda_source,
                                            const char *kernel_name,
                                            void **out_mod_opaque)
{
  if (!cuda_source || !kernel_name || !out_mod_opaque) {
    return -1;
  }
  *out_mod_opaque = nullptr;
  NvrtcRuntime &rt = get_nvrtc_runtime();
  if (!rt.ready) {
    return -20;
  }

  /* Ensure CUDA runtime has initialized the primary context on device 0. */
  if (cudaFree(nullptr) != cudaSuccess) {
    return -20;
  }
  CuContext ctx = nullptr;
  if (rt.cuCtxGetCurrent(&ctx) != 0 || !ctx) {
    return -21;
  }

  NvrtcProgram prog = nullptr;
  if (rt.nvrtcCreateProgram(&prog, cuda_source, "angelo_jit.cu", 0, nullptr, nullptr) != 0 ||
      !prog)
  {
    return -22;
  }

  char arch_opt[48];
  std::snprintf(arch_opt, sizeof(arch_opt), "--gpu-architecture=compute_%d", rt.compute_cap);
  const char *opts[] = {arch_opt};
  const NvrtcResult cres = rt.nvrtcCompileProgram(prog, 1, opts);
  if (cres != 0) {
    rt.nvrtcDestroyProgram(&prog);
    return -23;
  }

  size_t ptx_size = 0;
  if (rt.nvrtcGetPTXSize(prog, &ptx_size) != 0 || ptx_size == 0) {
    rt.nvrtcDestroyProgram(&prog);
    return -24;
  }
  std::vector<char> ptx(ptx_size, '\0');
  if (rt.nvrtcGetPTX(prog, ptx.data()) != 0) {
    rt.nvrtcDestroyProgram(&prog);
    return -25;
  }
  rt.nvrtcDestroyProgram(&prog);

  CuModule mod = nullptr;
  CuFunction fn = nullptr;
  if (rt.cuModuleLoadData(&mod, ptx.data()) != 0 || !mod) {
    return -26;
  }
  if (rt.cuModuleGetFunction(&fn, mod, kernel_name) != 0 || !fn) {
    rt.cuModuleUnload(mod);
    return -27;
  }

  auto *obj = new (std::nothrow) JupiterCudaJitMod();
  if (!obj) {
    rt.cuModuleUnload(mod);
    return -28;
  }
  obj->mod = mod;
  obj->fn = fn;
  *out_mod_opaque = obj;
  return ANGELO_GPUSIM_BACKEND_CUDA;
}

int32_t angelo_jupiter_cuda_jit_eval(void *mod_opaque,
                                     const float *in_xyz,
                                     int32_t nu,
                                     int32_t nv,
                                     float u0,
                                     float u1,
                                     float v0,
                                     float v1,
                                     float *out_xyz)
{
  auto *obj = static_cast<JupiterCudaJitMod *>(mod_opaque);
  if (!obj || !obj->fn || !out_xyz || nu <= 0 || nv <= 0) {
    return -1;
  }
  NvrtcRuntime &rt = get_nvrtc_runtime();
  if (!rt.ready) {
    return -20;
  }
  const int64_t count64 = int64_t(nu) * int64_t(nv);
  if (count64 <= 0 || count64 > 64000000LL) {
    return -2;
  }
  int32_t count = int32_t(count64);
  int32_t has_in = in_xyz ? 1 : 0;
  float du = (nu > 1) ? ((u1 - u0) / float(nu - 1)) : 0.0f;
  float dv = (nv > 1) ? ((v1 - v0) / float(nv - 1)) : 0.0f;

  const size_t xyz_bytes = size_t(count) * 3u * sizeof(float);
  const size_t in_bytes = in_xyz ? xyz_bytes : 16u;

  auto *d_in = static_cast<float *>(jupiter_cuda_pool().acquire(in_bytes));
  auto *d_out = static_cast<float *>(jupiter_cuda_pool().acquire(xyz_bytes));
  if (!d_in || !d_out) {
    jupiter_cuda_pool().release(d_in, in_bytes);
    jupiter_cuda_pool().release(d_out, xyz_bytes);
    return -21;
  }

  bool ok = true;
  if (in_xyz) {
    ok = (cudaMemcpy(d_in, in_xyz, xyz_bytes, cudaMemcpyHostToDevice) == cudaSuccess);
  }
  if (ok) {
    void *params[10] = {&d_in, &d_out, &count, &nu, &nv, &has_in, &u0, &du, &v0, &dv};
    const uint32_t block_x = 256u;
    const uint32_t grid_x = uint32_t((count + int32_t(block_x) - 1) / int32_t(block_x));
    const CuResult lres =
        rt.cuLaunchKernel(obj->fn, grid_x, 1u, 1u, block_x, 1u, 1u, 0u, nullptr, params, nullptr);
    ok = (lres == 0 && cudaDeviceSynchronize() == cudaSuccess &&
          cudaMemcpy(out_xyz, d_out, xyz_bytes, cudaMemcpyDeviceToHost) == cudaSuccess);
  }

  jupiter_cuda_pool().release(d_in, in_bytes);
  jupiter_cuda_pool().release(d_out, xyz_bytes);
  return ok ? ANGELO_GPUSIM_BACKEND_CUDA : -23;
}

void angelo_jupiter_cuda_jit_release(void *mod_opaque)
{
  auto *obj = static_cast<JupiterCudaJitMod *>(mod_opaque);
  if (!obj) {
    return;
  }
  NvrtcRuntime &rt = get_nvrtc_runtime();
  if (rt.ready && obj->mod) {
    rt.cuModuleUnload(obj->mod);
  }
  delete obj;
}

int32_t angelo_jupiter_cuda_xpbd_forward(const float *init_pos_xyz,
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
                                         float *out_final_pos_xyz)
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
  if (!angelo_jupiter_cuda_geom_available()) {
    return -20;
  }

  /* Greedy race-free edge coloring on host. */
  std::vector<int32_t> sorted_edges;
  std::vector<float> sorted_rest;
  std::vector<std::pair<int32_t, int32_t>> color_ranges;
  if (num_edges > 0) {
    std::vector<uint64_t> vmask(size_t(num_verts), 0ULL);
    std::vector<std::vector<int32_t>> vextra(static_cast<size_t>(num_verts));
    std::vector<std::vector<int32_t>> buckets;
    buckets.reserve(16);

    for (int32_t e = 0; e < num_edges; ++e) {
      const int32_t i = edge_ij[e * 2 + 0];
      const int32_t j = edge_ij[e * 2 + 1];
      if (i < 0 || j < 0 || i >= num_verts || j >= num_verts || i == j) {
        continue;
      }
      const uint64_t used = vmask[size_t(i)] | vmask[size_t(j)];
      int32_t color = -1;
      if (used != ~0ULL) {
        for (int32_t c = 0; c < 64; ++c) {
          if ((used & (1ULL << c)) == 0ULL) {
            color = c;
            vmask[size_t(i)] |= (1ULL << c);
            vmask[size_t(j)] |= (1ULL << c);
            break;
          }
        }
      }
      else {
        for (int32_t c = 64;; ++c) {
          const auto &ei = vextra[size_t(i)];
          const auto &ej = vextra[size_t(j)];
          if (std::find(ei.begin(), ei.end(), c) == ei.end() &&
              std::find(ej.begin(), ej.end(), c) == ej.end())
          {
            color = c;
            vextra[size_t(i)].push_back(c);
            vextra[size_t(j)].push_back(c);
            break;
          }
        }
      }
      if (size_t(color) >= buckets.size()) {
        buckets.resize(size_t(color) + 1u);
      }
      buckets[size_t(color)].push_back(e);
    }

    sorted_edges.reserve(size_t(num_edges) * 2u);
    sorted_rest.reserve(size_t(num_edges));
    for (const auto &b : buckets) {
      if (b.empty()) {
        continue;
      }
      const int32_t off = int32_t(sorted_rest.size());
      for (int32_t e : b) {
        sorted_edges.push_back(edge_ij[e * 2 + 0]);
        sorted_edges.push_back(edge_ij[e * 2 + 1]);
        sorted_rest.push_back(edge_rest_len[e]);
      }
      color_ranges.emplace_back(off, int32_t(b.size()));
    }
  }
  const int32_t valid_edges = int32_t(sorted_rest.size());

  const float h = dt / float(num_substeps);
  const float inv_h = 1.0f / std::max(h, 1e-8f);
  const float alpha_tilde = std::max(0.0f, compliance) / std::max(h * h, 1e-16f);
  const float damp_fac = std::max(0.0f, std::min(1.0f, 1.0f - damping * h));

  const size_t pos_bytes = size_t(num_verts) * 3u * sizeof(float);
  const size_t mass_bytes = size_t(num_verts) * sizeof(float);
  const size_t e_ij_bytes = std::max<size_t>(size_t(valid_edges) * 2u * sizeof(int32_t), 16u);
  const size_t e_f_bytes = std::max<size_t>(size_t(valid_edges) * sizeof(float), 16u);

  auto *d_pos = static_cast<float *>(jupiter_cuda_pool().acquire(pos_bytes));
  auto *d_prev = static_cast<float *>(jupiter_cuda_pool().acquire(pos_bytes));
  auto *d_vel = static_cast<float *>(jupiter_cuda_pool().acquire(pos_bytes));
  auto *d_mass = static_cast<float *>(jupiter_cuda_pool().acquire(mass_bytes));
  auto *d_eij = static_cast<int32_t *>(jupiter_cuda_pool().acquire(e_ij_bytes));
  auto *d_erest = static_cast<float *>(jupiter_cuda_pool().acquire(e_f_bytes));
  auto *d_lam = static_cast<float *>(jupiter_cuda_pool().acquire(e_f_bytes));

  if (!d_pos || !d_prev || !d_vel || !d_mass || !d_eij || !d_erest || !d_lam) {
    jupiter_cuda_pool().release(d_pos, pos_bytes);
    jupiter_cuda_pool().release(d_prev, pos_bytes);
    jupiter_cuda_pool().release(d_vel, pos_bytes);
    jupiter_cuda_pool().release(d_mass, mass_bytes);
    jupiter_cuda_pool().release(d_eij, e_ij_bytes);
    jupiter_cuda_pool().release(d_erest, e_f_bytes);
    jupiter_cuda_pool().release(d_lam, e_f_bytes);
    return -21;
  }

  bool ok = (cudaMemcpy(d_pos, init_pos_xyz, pos_bytes, cudaMemcpyHostToDevice) == cudaSuccess &&
             cudaMemcpy(d_prev, init_pos_xyz, pos_bytes, cudaMemcpyHostToDevice) == cudaSuccess &&
             cudaMemset(d_vel, 0, pos_bytes) == cudaSuccess &&
             cudaMemcpy(d_mass, inv_mass, mass_bytes, cudaMemcpyHostToDevice) == cudaSuccess);
  if (ok && valid_edges > 0) {
    ok = (cudaMemcpy(d_eij,
                     sorted_edges.data(),
                     size_t(valid_edges) * 2u * sizeof(int32_t),
                     cudaMemcpyHostToDevice) == cudaSuccess &&
          cudaMemcpy(d_erest,
                     sorted_rest.data(),
                     size_t(valid_edges) * sizeof(float),
                     cudaMemcpyHostToDevice) == cudaSuccess);
  }

  if (ok) {
    const uint32_t blk = 256u;
    const uint32_t grd_v = uint32_t((num_verts + 255) / 256);
    const uint32_t grd_e = uint32_t((std::max<int32_t>(1, valid_edges) + 255) / 256);
    for (int32_t sub = 0; sub < num_substeps; ++sub) {
      cu_jupiter_xpbd_predict<<<grd_v, blk>>>(
          d_pos, d_prev, d_vel, d_mass, num_verts, h, gravity_z, damp_fac);
      if (valid_edges > 0 && solver_iters > 0) {
        cu_jupiter_xpbd_zero_lambda<<<grd_e, blk>>>(d_lam, valid_edges);
        for (int32_t it = 0; it < solver_iters; ++it) {
          for (const auto &cr : color_ranges) {
            const uint32_t grd_c = uint32_t((cr.second + 255) / 256);
            cu_jupiter_xpbd_solve_color<<<grd_c, blk>>>(
                d_pos, d_mass, d_eij, d_erest, d_lam, num_verts, cr.first, cr.second, alpha_tilde);
          }
        }
      }
      cu_jupiter_xpbd_floor_vel<<<grd_v, blk>>>(
          d_pos, d_prev, d_vel, d_mass, num_verts, floor_z, inv_h);
    }
    ok = (cudaGetLastError() == cudaSuccess && cudaDeviceSynchronize() == cudaSuccess &&
          cudaMemcpy(out_final_pos_xyz, d_pos, pos_bytes, cudaMemcpyDeviceToHost) == cudaSuccess);
  }

  jupiter_cuda_pool().release(d_pos, pos_bytes);
  jupiter_cuda_pool().release(d_prev, pos_bytes);
  jupiter_cuda_pool().release(d_vel, pos_bytes);
  jupiter_cuda_pool().release(d_mass, mass_bytes);
  jupiter_cuda_pool().release(d_eij, e_ij_bytes);
  jupiter_cuda_pool().release(d_erest, e_f_bytes);
  jupiter_cuda_pool().release(d_lam, e_f_bytes);
  return ok ? ANGELO_GPUSIM_BACKEND_CUDA : -23;
}

}  // extern "C"

#endif /* ANGELO_GPUSIM_HAS_CUDA */
