/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later
 *
 * Apple Silicon Metal compute runners + MTLStorageModeShared UMA zero-copy GPU heap
 * for Angelo v4.0.0 Mars Forge (MARS-05, MARS-07, MARS-08).
 */

#ifdef __APPLE__

#import <Foundation/Foundation.h>
#import <Metal/Metal.h>

#define ANGELO_MARS_FORGE_INTERNAL
#include "angelo_mars_forge_api.h"
#include "gpu_sim_mars_metal_shaders.h"

#include <algorithm>
#include <cstdint>
#include <cstring>
#include <mutex>
#include <vector>

namespace {

struct MarsSdfParamsHost {
  int32_t num_ops;
  int32_t has_xform;
  int32_t nx;
  int32_t ny;
  int32_t nz;
  float bx0, by0, bz0;
  float dx, dy, dz;
};

struct MarsRpnParamsHost {
  int32_t len_x;
  int32_t len_y;
  int32_t len_z;
  int32_t nu;
  int32_t nv;
  float u0, du;
  float v0, dv;
};

struct MarsMetalState {
  id<MTLDevice> dev = nil;
  id<MTLCommandQueue> queue = nil;
  id<MTLComputePipelineState> pso_sdf = nil;
  id<MTLComputePipelineState> pso_rpn = nil;
  bool ready = false;
  std::mutex mtx;

  struct PoolEntry {
    id<MTLBuffer> buf = nil;
    size_t capacity = 0;
  };
  std::vector<PoolEntry> pool;
  size_t pool_bytes = 0;
  static constexpr size_t kMaxPoolBytes = 256ULL * 1024ULL * 1024ULL;
};

static id<MTLDevice> mars_probe_device()
{
  static id<MTLDevice> dev = nil;
  static std::once_flag once;
  std::call_once(once, []() {
    @autoreleasepool {
      dev = MTLCreateSystemDefaultDevice();
    }
  });
  return dev;
}

static MarsMetalState &mars_get_state()
{
  static MarsMetalState st;
  static std::once_flag once;
  std::call_once(once, []() {
    @autoreleasepool {
      st.dev = mars_probe_device();
      if (!st.dev) {
        return;
      }
      st.queue = [st.dev newCommandQueue];
      if (!st.queue) {
        return;
      }
      NSError *err = nil;
      NSString *src = [NSString stringWithUTF8String:kAngeloMarsForgeMSL];
      id<MTLLibrary> lib = [st.dev newLibraryWithSource:src options:nil error:&err];
      if (!lib) {
        return;
      }
      auto mk = [&](const char *fn) -> id<MTLComputePipelineState> {
        id<MTLFunction> f = [lib newFunctionWithName:[NSString stringWithUTF8String:fn]];
        if (!f) {
          return nil;
        }
        NSError *pe = nil;
        return [st.dev newComputePipelineStateWithFunction:f error:&pe];
      };
      st.pso_sdf = mk("k_mars_sdf_eval_grid");
      st.pso_rpn = mk("k_mars_rpn_eval_grid");
      st.ready = (st.pso_sdf != nil && st.pso_rpn != nil);
    }
  });
  return st;
}

static size_t mars_align_pool_size(size_t bytes)
{
  const size_t sz = std::max<size_t>(bytes, 256);
  if (sz > (4ULL * 1024ULL * 1024ULL)) {
    return (sz + 4095ULL) & ~4095ULL;
  }
  size_t p = 256;
  while (p < sz && p < (1ULL << 30)) {
    p <<= 1;
  }
  return p;
}

static id<MTLBuffer> mars_pool_acquire(MarsMetalState &st, size_t bytes)
{
  const size_t req = mars_align_pool_size(bytes);
  while (true) {
    size_t best_idx = SIZE_MAX;
    size_t best_cap = SIZE_MAX;
    for (size_t i = 0; i < st.pool.size(); ++i) {
      const auto &e = st.pool[i];
      if (e.capacity >= req && e.capacity <= req * 2 && e.capacity < best_cap) {
        best_cap = e.capacity;
        best_idx = i;
      }
    }
    if (best_idx == SIZE_MAX) {
      break;
    }
    id<MTLBuffer> b = st.pool[best_idx].buf;
    st.pool_bytes -= st.pool[best_idx].capacity;
    st.pool[best_idx] = st.pool.back();
    st.pool.pop_back();
    if ([b setPurgeableState:MTLPurgeableStateNonVolatile] != MTLPurgeableStateEmpty) {
      return b;
    }
  }
  return [st.dev newBufferWithLength:req options:MTLResourceStorageModeShared];
}

static void mars_pool_release(MarsMetalState &st, id<MTLBuffer> b)
{
  if (!b) {
    return;
  }
  const size_t cap = size_t([b length]);
  if (cap > MarsMetalState::kMaxPoolBytes / 2) {
    return;
  }
  [b setPurgeableState:MTLPurgeableStateVolatile];
  while (!st.pool.empty() && st.pool_bytes + cap > MarsMetalState::kMaxPoolBytes) {
    st.pool_bytes -= st.pool.front().capacity;
    st.pool.erase(st.pool.begin());
  }
  st.pool.push_back({b, cap});
  st.pool_bytes += cap;
}

struct MarsScopedBuf {
  MarsMetalState &st;
  id<MTLBuffer> buf = nil;

  MarsScopedBuf(MarsMetalState &s, size_t bytes) : st(s), buf(mars_pool_acquire(s, bytes)) {}
  ~MarsScopedBuf()
  {
    mars_pool_release(st, buf);
  }
  MarsScopedBuf(const MarsScopedBuf &) = delete;
  MarsScopedBuf &operator=(const MarsScopedBuf &) = delete;
};

}  // namespace

extern "C" {

int32_t angelo_mars_metal_available(int32_t *out_unified_memory)
{
  @autoreleasepool {
    id<MTLDevice> dev = mars_probe_device();
    if (!dev) {
      if (out_unified_memory) {
        *out_unified_memory = 0;
      }
      return 0;
    }
    if (out_unified_memory) {
      *out_unified_memory = [dev hasUnifiedMemory] ? 1 : 0;
    }
    return 1;
  }
}

int32_t angelo_mars_metal_sdf_eval_grid(const AngeloMarsSdfOp *ops,
                                        int32_t num_ops,
                                        const float bmin[3],
                                        const float bmax[3],
                                        int32_t nx,
                                        int32_t ny,
                                        int32_t nz,
                                        float *out_field,
                                        void *out_mtl_opaque,
                                        int64_t out_mtl_offset)
{
  MarsMetalState &st = mars_get_state();
  if (!st.ready) {
    return -20;
  }

  std::lock_guard<std::mutex> lk(st.mtx);
  @autoreleasepool {
    int32_t has_xform = 0;
    for (int32_t i = 0; i < num_ops; ++i) {
      if (ops[i].opcode == ANGELO_MARS_SDF_TRANSLATE || ops[i].opcode == ANGELO_MARS_SDF_SCALE) {
        has_xform = 1;
        break;
      }
    }

    MarsSdfParamsHost P{};
    P.num_ops = num_ops;
    P.has_xform = has_xform;
    P.nx = nx;
    P.ny = ny;
    P.nz = nz;
    P.bx0 = bmin[0];
    P.by0 = bmin[1];
    P.bz0 = bmin[2];
    P.dx = (nx > 1) ? ((bmax[0] - bmin[0]) / float(nx - 1)) : 0.0f;
    P.dy = (ny > 1) ? ((bmax[1] - bmin[1]) / float(ny - 1)) : 0.0f;
    P.dz = (nz > 1) ? ((bmax[2] - bmin[2]) / float(nz - 1)) : 0.0f;

    const size_t total_vox = size_t(nx) * size_t(ny) * size_t(nz);
    const size_t out_bytes = total_vox * sizeof(float);
    const size_t ops_bytes = size_t(num_ops) * sizeof(AngeloMarsSdfOp);

    /* Zero-copy path when out_field lives inside an angelo_mars_gpu_heap MTLStorageModeShared buffer! */
    id<MTLBuffer> direct_out = out_mtl_opaque ? (__bridge id<MTLBuffer>)out_mtl_opaque : nil;
    id<MTLBuffer> pooled_out = nil;
    NSUInteger out_off = 0;
    if (direct_out != nil && out_mtl_offset >= 0 &&
        size_t(out_mtl_offset) + out_bytes <= size_t([direct_out length]))
    {
      out_off = NSUInteger(out_mtl_offset);
    }
    else {
      direct_out = nil;
      pooled_out = mars_pool_acquire(st, out_bytes);
      if (!pooled_out) {
        return -21;
      }
    }

    id<MTLBuffer> out_buf = direct_out ? direct_out : pooled_out;
    id<MTLCommandBuffer> cmd = [st.queue commandBuffer];
    id<MTLComputeCommandEncoder> enc = [cmd computeCommandEncoder];
    if (!cmd || !enc) {
      if (pooled_out) {
        mars_pool_release(st, pooled_out);
      }
      return -22;
    }

    [enc setComputePipelineState:st.pso_sdf];
    [enc setBytes:ops length:ops_bytes atIndex:0];
    [enc setBuffer:out_buf offset:out_off atIndex:1];
    [enc setBytes:&P length:sizeof(P) atIndex:2];
    [enc dispatchThreads:MTLSizeMake(NSUInteger(nx), NSUInteger(ny), NSUInteger(nz))
        threadsPerThreadgroup:MTLSizeMake(4, 4, 4)];
    [enc endEncoding];
    [cmd commit];
    [cmd waitUntilCompleted];

    const bool ok = ([cmd status] == MTLCommandBufferStatusCompleted);
    if (ok && pooled_out) {
      std::memcpy(out_field, [pooled_out contents], out_bytes);
    }
    if (pooled_out) {
      mars_pool_release(st, pooled_out);
    }
    return ok ? ANGELO_GPUSIM_BACKEND_METAL : -23;
  }
}

int32_t angelo_mars_metal_rpn_eval_grid(const AngeloMarsRpnInstr *prog_x,
                                        int32_t len_x,
                                        const AngeloMarsRpnInstr *prog_y,
                                        int32_t len_y,
                                        const AngeloMarsRpnInstr *prog_z,
                                        int32_t len_z,
                                        int32_t nu,
                                        int32_t nv,
                                        float u0,
                                        float u1,
                                        float v0,
                                        float v1,
                                        float *out_xyz,
                                        void *out_mtl_opaque,
                                        int64_t out_mtl_offset)
{
  MarsMetalState &st = mars_get_state();
  if (!st.ready) {
    return -20;
  }

  std::lock_guard<std::mutex> lk(st.mtx);
  @autoreleasepool {
    MarsRpnParamsHost P{};
    P.len_x = len_x;
    P.len_y = len_y;
    P.len_z = len_z;
    P.nu = nu;
    P.nv = nv;
    P.u0 = u0;
    P.du = (nu > 1) ? ((u1 - u0) / float(nu - 1)) : 0.0f;
    P.v0 = v0;
    P.dv = (nv > 1) ? ((v1 - v0) / float(nv - 1)) : 0.0f;

    const size_t total_pts = size_t(nu) * size_t(nv);
    const size_t out_bytes = total_pts * 3u * sizeof(float);

    AngeloMarsRpnInstr dummy_ins{0, 0.0f};
    const void *px_ptr = (len_x > 0 && prog_x) ? static_cast<const void *>(prog_x) : &dummy_ins;
    const void *py_ptr = (len_y > 0 && prog_y) ? static_cast<const void *>(prog_y) : &dummy_ins;
    const void *pz_ptr = (len_z > 0 && prog_z) ? static_cast<const void *>(prog_z) : &dummy_ins;
    const size_t px_len = size_t(std::max<int32_t>(1, len_x)) * sizeof(AngeloMarsRpnInstr);
    const size_t py_len = size_t(std::max<int32_t>(1, len_y)) * sizeof(AngeloMarsRpnInstr);
    const size_t pz_len = size_t(std::max<int32_t>(1, len_z)) * sizeof(AngeloMarsRpnInstr);

    id<MTLBuffer> direct_out = out_mtl_opaque ? (__bridge id<MTLBuffer>)out_mtl_opaque : nil;
    id<MTLBuffer> pooled_out = nil;
    NSUInteger out_off = 0;
    if (direct_out != nil && out_mtl_offset >= 0 &&
        size_t(out_mtl_offset) + out_bytes <= size_t([direct_out length]))
    {
      out_off = NSUInteger(out_mtl_offset);
    }
    else {
      direct_out = nil;
      pooled_out = mars_pool_acquire(st, out_bytes);
      if (!pooled_out) {
        return -21;
      }
    }

    id<MTLBuffer> out_buf = direct_out ? direct_out : pooled_out;
    id<MTLCommandBuffer> cmd = [st.queue commandBuffer];
    id<MTLComputeCommandEncoder> enc = [cmd computeCommandEncoder];
    if (!cmd || !enc) {
      if (pooled_out) {
        mars_pool_release(st, pooled_out);
      }
      return -22;
    }

    [enc setComputePipelineState:st.pso_rpn];
    [enc setBytes:px_ptr length:px_len atIndex:0];
    [enc setBytes:py_ptr length:py_len atIndex:1];
    [enc setBytes:pz_ptr length:pz_len atIndex:2];
    [enc setBuffer:out_buf offset:out_off atIndex:3];
    [enc setBytes:&P length:sizeof(P) atIndex:4];
    [enc dispatchThreads:MTLSizeMake(NSUInteger(nu), NSUInteger(nv), 1)
        threadsPerThreadgroup:MTLSizeMake(16, 16, 1)];
    [enc endEncoding];
    [cmd commit];
    [cmd waitUntilCompleted];

    const bool ok = ([cmd status] == MTLCommandBufferStatusCompleted);
    if (ok && pooled_out) {
      std::memcpy(out_xyz, [pooled_out contents], out_bytes);
    }
    if (pooled_out) {
      mars_pool_release(st, pooled_out);
    }
    return ok ? ANGELO_GPUSIM_BACKEND_METAL : -23;
  }
}

int32_t angelo_mars_metal_heap_alloc(int64_t num_bytes,
                                     void **out_mtl_opaque,
                                     void **out_host_ptr,
                                     int32_t *out_unified_memory)
{
  if (num_bytes <= 0 || !out_mtl_opaque || !out_host_ptr) {
    return -1;
  }
  @autoreleasepool {
    id<MTLDevice> dev = mars_probe_device();
    if (!dev) {
      return -20;
    }
    const size_t alloc_len = (size_t(num_bytes) + 63ULL) & ~63ULL;
    id<MTLBuffer> buf = [dev newBufferWithLength:std::max<size_t>(alloc_len, 64u)
                                         options:MTLResourceStorageModeShared];
    if (!buf) {
      return -21;
    }
    void *hptr = [buf contents];
    if (!hptr) {
      return -21;
    }
    std::memset(hptr, 0, size_t(num_bytes));
    *out_host_ptr = hptr;
    *out_mtl_opaque = (__bridge_retained void *)buf;
    if (out_unified_memory) {
      *out_unified_memory = [dev hasUnifiedMemory] ? 1 : 0;
    }
    return ANGELO_GPUSIM_BACKEND_METAL;
  }
}

void *angelo_mars_metal_heap_retain(void *mtl_opaque)
{
  if (!mtl_opaque) {
    return nullptr;
  }
  id<MTLBuffer> buf = (__bridge id<MTLBuffer>)mtl_opaque;
  return (__bridge_retained void *)buf;
}

void angelo_mars_metal_heap_free(void *mtl_opaque)
{
  if (!mtl_opaque) {
    return;
  }
  @autoreleasepool {
    id<MTLBuffer> buf = (__bridge_transfer id<MTLBuffer>)mtl_opaque;
    (void)buf;
  }
}

}  // extern "C"

#endif /* __APPLE__ */
