/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later
 *
 * Apple Silicon Metal compute runners for Angelo v4.0.0 Jupitershot Geometry/Physics:
 *  - JUPITER-05: Live runtime Metal Shading Language (MSL) JIT compiler & executor
 *  - JUPITER-07: Graph-colored race-free forward compliant XPBD GPU solver
 */

#ifdef __APPLE__

#import <Foundation/Foundation.h>
#import <Metal/Metal.h>

#define ANGELO_JUPITER_GEOM_INTERNAL
#include "angelo_jupiter_geom_api.h"
#include "gpu_sim_jupiter_geom_metal_shaders.h"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <mutex>
#include <vector>

namespace {

struct JupiterJitParamsHost {
  int32_t count;
  int32_t nu;
  int32_t nv;
  int32_t has_in_xyz;
  float u0;
  float du;
  float v0;
  float dv;
};

struct JupiterXpbdParamsHost {
  int32_t num_verts;
  int32_t num_edges;
  int32_t color_offset;
  int32_t color_count;
  float h;
  float inv_h;
  float alpha_tilde;
  float gravity_z;
  float floor_z;
  float damp_fac;
};

struct JupiterMetalState {
  id<MTLDevice> dev = nil;
  id<MTLCommandQueue> queue = nil;
  id<MTLComputePipelineState> pso_xpbd_predict = nil;
  id<MTLComputePipelineState> pso_xpbd_zero_lambda = nil;
  id<MTLComputePipelineState> pso_xpbd_solve_color = nil;
  id<MTLComputePipelineState> pso_xpbd_floor_vel = nil;
  bool jit_ready = false;
  bool xpbd_ready = false;
  std::mutex mtx;

  struct PoolEntry {
    id<MTLBuffer> buf = nil;
    size_t capacity = 0;
  };
  std::vector<PoolEntry> pool;
  size_t pool_bytes = 0;
  static constexpr size_t kMaxPoolBytes = 256ULL * 1024ULL * 1024ULL;
};

static id<MTLDevice> jupiter_probe_device()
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

static JupiterMetalState &jupiter_get_state()
{
  static JupiterMetalState st;
  static std::once_flag once;
  std::call_once(once, []() {
    @autoreleasepool {
      st.dev = jupiter_probe_device();
      if (!st.dev) {
        return;
      }
      st.queue = [st.dev newCommandQueue];
      if (!st.queue) {
        return;
      }
      st.jit_ready = true;

      NSError *err = nil;
      NSString *src = [NSString stringWithUTF8String:kAngeloJupiterGeomMSL];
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
      st.pso_xpbd_predict = mk("k_jupiter_xpbd_predict");
      st.pso_xpbd_zero_lambda = mk("k_jupiter_xpbd_zero_lambda");
      st.pso_xpbd_solve_color = mk("k_jupiter_xpbd_solve_color");
      st.pso_xpbd_floor_vel = mk("k_jupiter_xpbd_floor_vel");
      st.xpbd_ready = (st.pso_xpbd_predict != nil && st.pso_xpbd_zero_lambda != nil &&
                       st.pso_xpbd_solve_color != nil && st.pso_xpbd_floor_vel != nil);
    }
  });
  return st;
}

static size_t jupiter_align_pool_size(size_t bytes)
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

static id<MTLBuffer> jupiter_pool_acquire(JupiterMetalState &st, size_t bytes)
{
  const size_t req = jupiter_align_pool_size(bytes);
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

static void jupiter_pool_release(JupiterMetalState &st, id<MTLBuffer> b)
{
  if (!b) {
    return;
  }
  const size_t cap = size_t([b length]);
  if (cap > JupiterMetalState::kMaxPoolBytes / 2) {
    return;
  }
  [b setPurgeableState:MTLPurgeableStateVolatile];
  while (!st.pool.empty() && st.pool_bytes + cap > JupiterMetalState::kMaxPoolBytes) {
    st.pool_bytes -= st.pool.front().capacity;
    st.pool.erase(st.pool.begin());
  }
  st.pool.push_back({b, cap});
  st.pool_bytes += cap;
}

struct JupiterScopedBuf {
  JupiterMetalState &st;
  id<MTLBuffer> buf = nil;

  JupiterScopedBuf(JupiterMetalState &s, size_t bytes) : st(s), buf(jupiter_pool_acquire(s, bytes)) {}
  ~JupiterScopedBuf()
  {
    jupiter_pool_release(st, buf);
  }
  JupiterScopedBuf(const JupiterScopedBuf &) = delete;
  JupiterScopedBuf &operator=(const JupiterScopedBuf &) = delete;
};

static void jupiter_dispatch_1d(id<MTLComputeCommandEncoder> enc,
                                id<MTLComputePipelineState> pso,
                                int32_t count)
{
  if (count <= 0) {
    return;
  }
  const NSUInteger max_tg = std::min<NSUInteger>(256u, [pso maxTotalThreadsPerThreadgroup]);
  const NSUInteger tg = std::max<NSUInteger>(1u, std::min<NSUInteger>(max_tg, NSUInteger(count)));
  [enc setComputePipelineState:pso];
  [enc dispatchThreads:MTLSizeMake(NSUInteger(count), 1, 1)
      threadsPerThreadgroup:MTLSizeMake(tg, 1, 1)];
}

}  // namespace

extern "C" {

int32_t angelo_jupiter_metal_geom_available(void)
{
  JupiterMetalState &st = jupiter_get_state();
  return st.jit_ready ? 1 : 0;
}

int32_t angelo_jupiter_metal_jit_compile_msl(const char *msl_source,
                                             const char *kernel_name,
                                             void **out_pso_opaque)
{
  if (!msl_source || !kernel_name || !out_pso_opaque) {
    return -1;
  }
  *out_pso_opaque = nullptr;
  JupiterMetalState &st = jupiter_get_state();
  if (!st.jit_ready || !st.dev) {
    return -20;
  }

  @autoreleasepool {
    NSError *err = nil;
    NSString *src = [NSString stringWithUTF8String:msl_source];
    if (!src) {
      return -21;
    }
    id<MTLLibrary> lib = [st.dev newLibraryWithSource:src options:nil error:&err];
    if (!lib) {
      return -22;
    }
    NSString *fn_name = [NSString stringWithUTF8String:kernel_name];
    id<MTLFunction> fn = fn_name ? [lib newFunctionWithName:fn_name] : nil;
    if (!fn) {
      return -23;
    }
    NSError *pe = nil;
    id<MTLComputePipelineState> pso = [st.dev newComputePipelineStateWithFunction:fn error:&pe];
    if (!pso) {
      return -24;
    }
    *out_pso_opaque = (__bridge_retained void *)pso;
    return ANGELO_GPUSIM_BACKEND_METAL;
  }
}

int32_t angelo_jupiter_metal_jit_eval(void *pso_opaque,
                                      const float *in_xyz,
                                      int32_t nu,
                                      int32_t nv,
                                      float u0,
                                      float u1,
                                      float v0,
                                      float v1,
                                      float *out_xyz)
{
  if (!pso_opaque || !out_xyz || nu <= 0 || nv <= 0) {
    return -1;
  }
  JupiterMetalState &st = jupiter_get_state();
  if (!st.jit_ready || !st.queue) {
    return -20;
  }
  const int64_t count64 = int64_t(nu) * int64_t(nv);
  if (count64 <= 0 || count64 > 64000000LL) {
    return -2;
  }
  const int32_t count = int32_t(count64);
  const size_t xyz_bytes = size_t(count) * 3u * sizeof(float);

  std::lock_guard<std::mutex> lk(st.mtx);
  @autoreleasepool {
    id<MTLComputePipelineState> pso = (__bridge id<MTLComputePipelineState>)pso_opaque;

    JupiterScopedBuf out_buf(st, xyz_bytes);
    if (!out_buf.buf) {
      return -21;
    }
    const size_t in_bytes = in_xyz ? xyz_bytes : 16u;
    JupiterScopedBuf in_buf(st, in_bytes);
    if (!in_buf.buf) {
      return -21;
    }
    if (in_xyz) {
      std::memcpy([in_buf.buf contents], in_xyz, xyz_bytes);
    }

    JupiterJitParamsHost P{};
    P.count = count;
    P.nu = nu;
    P.nv = nv;
    P.has_in_xyz = in_xyz ? 1 : 0;
    P.u0 = u0;
    P.du = (nu > 1) ? ((u1 - u0) / float(nu - 1)) : 0.0f;
    P.v0 = v0;
    P.dv = (nv > 1) ? ((v1 - v0) / float(nv - 1)) : 0.0f;

    id<MTLCommandBuffer> cmd = [st.queue commandBuffer];
    id<MTLComputeCommandEncoder> enc = [cmd computeCommandEncoder];
    if (!cmd || !enc) {
      return -22;
    }

    [enc setBuffer:in_buf.buf offset:0 atIndex:0];
    [enc setBuffer:out_buf.buf offset:0 atIndex:1];
    [enc setBytes:&P length:sizeof(P) atIndex:2];
    jupiter_dispatch_1d(enc, pso, count);
    [enc endEncoding];
    [cmd commit];
    [cmd waitUntilCompleted];

    if ([cmd status] != MTLCommandBufferStatusCompleted) {
      return -23;
    }
    std::memcpy(out_xyz, [out_buf.buf contents], xyz_bytes);
    return ANGELO_GPUSIM_BACKEND_METAL;
  }
}

void angelo_jupiter_metal_jit_release(void *pso_opaque)
{
  if (!pso_opaque) {
    return;
  }
  @autoreleasepool {
    id<MTLComputePipelineState> pso = (__bridge_transfer id<MTLComputePipelineState>)pso_opaque;
    (void)pso;
  }
}

int32_t angelo_jupiter_metal_xpbd_forward(const float *init_pos_xyz,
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

  JupiterMetalState &st = jupiter_get_state();
  if (!st.xpbd_ready || !st.queue) {
    return -20;
  }

  /* Greedy race-free edge coloring so each color group updates disjoint vertex sets. */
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
        const uint64_t avail = ~used;
        color = int32_t(__builtin_ctzll(avail));
        vmask[size_t(i)] |= (1ULL << color);
        vmask[size_t(j)] |= (1ULL << color);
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

  std::lock_guard<std::mutex> lk(st.mtx);
  @autoreleasepool {
    JupiterScopedBuf b_pos(st, pos_bytes);
    JupiterScopedBuf b_prev(st, pos_bytes);
    JupiterScopedBuf b_vel(st, pos_bytes);
    JupiterScopedBuf b_mass(st, mass_bytes);
    JupiterScopedBuf b_eij(st, e_ij_bytes);
    JupiterScopedBuf b_erest(st, e_f_bytes);
    JupiterScopedBuf b_lam(st, e_f_bytes);
    if (!b_pos.buf || !b_prev.buf || !b_vel.buf || !b_mass.buf || !b_eij.buf || !b_erest.buf ||
        !b_lam.buf)
    {
      return -21;
    }

    std::memcpy([b_pos.buf contents], init_pos_xyz, pos_bytes);
    std::memcpy([b_prev.buf contents], init_pos_xyz, pos_bytes);
    std::memset([b_vel.buf contents], 0, pos_bytes);
    std::memcpy([b_mass.buf contents], inv_mass, mass_bytes);
    if (valid_edges > 0) {
      std::memcpy([b_eij.buf contents], sorted_edges.data(), size_t(valid_edges) * 2u * sizeof(int32_t));
      std::memcpy([b_erest.buf contents], sorted_rest.data(), size_t(valid_edges) * sizeof(float));
    }

    JupiterXpbdParamsHost P{};
    P.num_verts = num_verts;
    P.num_edges = valid_edges;
    P.color_offset = 0;
    P.color_count = 0;
    P.h = h;
    P.inv_h = inv_h;
    P.alpha_tilde = alpha_tilde;
    P.gravity_z = gravity_z;
    P.floor_z = floor_z;
    P.damp_fac = damp_fac;

    id<MTLCommandBuffer> cmd = [st.queue commandBuffer];
    id<MTLComputeCommandEncoder> enc = [cmd computeCommandEncoder];
    if (!cmd || !enc) {
      return -22;
    }

    for (int32_t sub = 0; sub < num_substeps; ++sub) {
      [enc setBuffer:b_pos.buf offset:0 atIndex:0];
      [enc setBuffer:b_prev.buf offset:0 atIndex:1];
      [enc setBuffer:b_vel.buf offset:0 atIndex:2];
      [enc setBuffer:b_mass.buf offset:0 atIndex:3];
      [enc setBytes:&P length:sizeof(P) atIndex:4];
      jupiter_dispatch_1d(enc, st.pso_xpbd_predict, num_verts);

      if (valid_edges > 0 && solver_iters > 0) {
        [enc setBuffer:b_lam.buf offset:0 atIndex:0];
        [enc setBytes:&P length:sizeof(P) atIndex:1];
        jupiter_dispatch_1d(enc, st.pso_xpbd_zero_lambda, valid_edges);

        for (int32_t it = 0; it < solver_iters; ++it) {
          for (const auto &cr : color_ranges) {
            P.color_offset = cr.first;
            P.color_count = cr.second;
            [enc setBuffer:b_pos.buf offset:0 atIndex:0];
            [enc setBuffer:b_mass.buf offset:0 atIndex:1];
            [enc setBuffer:b_eij.buf offset:0 atIndex:2];
            [enc setBuffer:b_erest.buf offset:0 atIndex:3];
            [enc setBuffer:b_lam.buf offset:0 atIndex:4];
            [enc setBytes:&P length:sizeof(P) atIndex:5];
            jupiter_dispatch_1d(enc, st.pso_xpbd_solve_color, cr.second);
          }
        }
      }

      [enc setBuffer:b_pos.buf offset:0 atIndex:0];
      [enc setBuffer:b_prev.buf offset:0 atIndex:1];
      [enc setBuffer:b_vel.buf offset:0 atIndex:2];
      [enc setBuffer:b_mass.buf offset:0 atIndex:3];
      [enc setBytes:&P length:sizeof(P) atIndex:4];
      jupiter_dispatch_1d(enc, st.pso_xpbd_floor_vel, num_verts);
    }

    [enc endEncoding];
    [cmd commit];
    [cmd waitUntilCompleted];

    if ([cmd status] != MTLCommandBufferStatusCompleted) {
      return -23;
    }
    std::memcpy(out_final_pos_xyz, [b_pos.buf contents], pos_bytes);
    return ANGELO_GPUSIM_BACKEND_METAL;
  }
}

}  // extern "C"

#endif /* __APPLE__ */
