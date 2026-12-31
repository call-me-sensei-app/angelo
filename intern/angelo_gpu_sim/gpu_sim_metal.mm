/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later */

#ifdef __APPLE__

#import <Foundation/Foundation.h>
#import <Metal/Metal.h>

#include "angelo_gpu_sim_api.h"
#include "gpu_sim_internal.h"
#include "gpu_sim_metal_shaders.h"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <limits>
#include <mutex>
#include <vector>

namespace {

constexpr float kPi = 3.14159265358979323846f;
constexpr uint32_t kHashSize = 16384u;
constexpr uint32_t kMaxBucket = 32u;

struct SmokeParamsHost {
  int32_t n;
  int32_t is_fire;
  float dom;
  float cell;
  float dt;
  float buoyancy;
  float vorticity;
  float fuel_rate;
  float inj;
  float er2;
  float ep0;
  float ep1;
  float ep2;
  float decay;
};

struct LiquidParamsHost {
  int32_t np;
  int32_t num_tris;
  float dt;
  float inv_dt;
  float h;
  float h2;
  float inv_h;
  float mass;
  float rest_density;
  float m_over_rho;
  float poly6_c;
  float spiky_c;
  float v_scale;
  float dmin0, dmin1, dmin2;
  float dmax0, dmax1, dmax2;
};

struct ErosionParamsHost {
  int32_t n;
  float cell_m;
  float inv_cell;
  float dt;
  float pipe_k;
  float rain_rate;
  float evap_mul;
  float talus_dz;
  float cliff_den;
  float ks;
  float kd;
  float kc;
};

struct ProcTexParamsHost {
  int32_t pattern_id;
  int32_t res;
  int32_t voronoi_count;
  float scale;
  float detail;
  float ph1;
  float ph2;
};

struct MetalSimState {
  id<MTLDevice> dev = nil;
  id<MTLCommandQueue> queue = nil;
  id<MTLComputePipelineState> pso_smoke_inject = nil;
  id<MTLComputePipelineState> pso_smoke_curl = nil;
  id<MTLComputePipelineState> pso_smoke_vort = nil;
  id<MTLComputePipelineState> pso_smoke_div = nil;
  id<MTLComputePipelineState> pso_smoke_jacobi = nil;
  id<MTLComputePipelineState> pso_smoke_grad = nil;
  id<MTLComputePipelineState> pso_smoke_advect = nil;

  id<MTLComputePipelineState> pso_pbf_clear = nil;
  id<MTLComputePipelineState> pso_pbf_predict = nil;
  id<MTLComputePipelineState> pso_pbf_lambda = nil;
  id<MTLComputePipelineState> pso_pbf_collide = nil;
  id<MTLComputePipelineState> pso_pbf_vel = nil;
  id<MTLComputePipelineState> pso_pbf_xsph = nil;

  id<MTLComputePipelineState> pso_ero_flux = nil;
  id<MTLComputePipelineState> pso_ero_water = nil;
  id<MTLComputePipelineState> pso_ero_advect = nil;
  id<MTLComputePipelineState> pso_ero_thermal = nil;
  id<MTLComputePipelineState> pso_ero_cliff = nil;

  id<MTLComputePipelineState> pso_ptex_pat = nil;
  id<MTLComputePipelineState> pso_ptex_nrm = nil;

  id<MTLComputePipelineState> pso_mpm_clear = nil;
  id<MTLComputePipelineState> pso_mpm_p2g = nil;
  id<MTLComputePipelineState> pso_mpm_grid = nil;
  id<MTLComputePipelineState> pso_mpm_g2p = nil;
  id<MTLComputePipelineState> pso_xpbd_strand = nil;
  id<MTLComputePipelineState> pso_crowd_rvo = nil;
  id<MTLComputePipelineState> pso_geo_relax = nil;
  id<MTLComputePipelineState> pso_retopo_orient = nil;
  id<MTLComputePipelineState> pso_retopo_pos = nil;
  id<MTLComputePipelineState> pso_uv_scan = nil;
  id<MTLComputePipelineState> pso_proc_dag = nil;
  id<MTLComputePipelineState> pso_whitewater = nil;
  id<MTLComputePipelineState> pso_pbr_tiles = nil;
  id<MTLComputePipelineState> pso_pbr_normals = nil;
  id<MTLComputePipelineState> pso_snow_press = nil;
  id<MTLComputePipelineState> pso_snow_slump = nil;
  id<MTLComputePipelineState> pso_snow_refill = nil;
  bool ready = false;
  std::mutex mtx;

  /* Bounded GPU buffer pool (256 MiB cap) to eliminate per-call alloc/free & page-table churn. */
  struct PoolEntry {
    id<MTLBuffer> buf = nil;
    size_t capacity = 0;
    bool is_private = false;
  };
  std::vector<PoolEntry> pool;
  size_t pool_bytes = 0;
  static constexpr size_t kMaxPoolBytes = 256ULL * 1024ULL * 1024ULL;
};

static id<MTLDevice> probe_metal_device()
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

static MetalSimState &get_state()
{
  static MetalSimState st;
  static std::once_flag once;
  std::call_once(once, []() {
    @autoreleasepool {
      st.dev = probe_metal_device();
      if (!st.dev) {
        return;
      }
      st.queue = [st.dev newCommandQueue];
      if (!st.queue) {
        return;
      }
      NSError *err = nil;
      NSString *src = [NSString stringWithUTF8String:kAngeloGpuSimMSL];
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
      st.pso_smoke_inject = mk("k_smoke_inject_burn");
      st.pso_smoke_curl = mk("k_smoke_vort_curl");
      st.pso_smoke_vort = mk("k_smoke_vort_force");
      st.pso_smoke_div = mk("k_smoke_div");
      st.pso_smoke_jacobi = mk("k_smoke_jacobi");
      st.pso_smoke_grad = mk("k_smoke_grad_sub");
      st.pso_smoke_advect = mk("k_smoke_advect");

      st.pso_pbf_clear = mk("k_pbf_clear_hash");
      st.pso_pbf_predict = mk("k_pbf_predict_hash");
      st.pso_pbf_lambda = mk("k_pbf_density_lambda");
      st.pso_pbf_collide = mk("k_pbf_delta_collide");
      st.pso_pbf_vel = mk("k_pbf_vel_update");
      st.pso_pbf_xsph = mk("k_pbf_xsph");

      st.pso_ero_flux = mk("k_ero_rain_flux");
      st.pso_ero_water = mk("k_ero_water_erode");
      st.pso_ero_advect = mk("k_ero_advect_sed");
      st.pso_ero_thermal = mk("k_ero_thermal_step");
      st.pso_ero_cliff = mk("k_ero_cliff");

      st.pso_ptex_pat = mk("k_proctex_pattern");
      st.pso_ptex_nrm = mk("k_proctex_normal");

      st.pso_mpm_clear = mk("k_mpm_clear_grid");
      st.pso_mpm_p2g = mk("k_mpm_p2g");
      st.pso_mpm_grid = mk("k_mpm_grid_op");
      st.pso_mpm_g2p = mk("k_mpm_g2p");
      st.pso_xpbd_strand = mk("k_xpbd_strand_substep");
      st.pso_crowd_rvo = mk("k_crowd_rvo_step");
      st.pso_geo_relax = mk("k_geodesic_relax");
      st.pso_retopo_orient = mk("k_retopo_smooth_orient");
      st.pso_retopo_pos = mk("k_retopo_smooth_pos");
      st.pso_uv_scan = mk("k_uv_pack_scan");
      st.pso_proc_dag = mk("k_proc_dag_op");
      st.pso_whitewater = mk("k_whitewater_eval");
      st.pso_pbr_tiles = mk("k_pbr_dirty_tiles");
      st.pso_pbr_normals = mk("k_pbr_dirty_normals");
      st.pso_snow_press = mk("k_snow_tracks_press");
      st.pso_snow_slump = mk("k_snow_tracks_slump");
      st.pso_snow_refill = mk("k_snow_tracks_refill");

      st.ready = (st.pso_smoke_inject && st.pso_smoke_curl && st.pso_smoke_vort &&
                  st.pso_smoke_div && st.pso_smoke_jacobi && st.pso_smoke_grad &&
                  st.pso_smoke_advect && st.pso_pbf_clear && st.pso_pbf_predict &&
                  st.pso_pbf_lambda && st.pso_pbf_collide && st.pso_pbf_vel && st.pso_pbf_xsph &&
                  st.pso_ero_flux && st.pso_ero_water && st.pso_ero_advect &&
                  st.pso_ero_thermal && st.pso_ero_cliff && st.pso_ptex_pat && st.pso_ptex_nrm &&
                  st.pso_mpm_clear && st.pso_mpm_p2g && st.pso_mpm_grid && st.pso_mpm_g2p &&
                  st.pso_xpbd_strand && st.pso_crowd_rvo && st.pso_geo_relax &&
                  st.pso_retopo_orient && st.pso_retopo_pos && st.pso_uv_scan && st.pso_proc_dag &&
                  st.pso_whitewater && st.pso_pbr_tiles && st.pso_pbr_normals);
    }
  });
  return st;
}

static size_t align_pool_size(size_t bytes)
{
  size_t sz = std::max<size_t>(bytes, 256);
  size_t p = 256;
  while (p < sz && p < (1ULL << 30)) {
    p <<= 1;
  }
  /* Use exact 4 KB alignment above 4 MiB so large grids don't waste up to 2x VRAM. */
  if (sz > (4ULL * 1024ULL * 1024ULL)) {
    return (sz + 4095ULL) & ~4095ULL;
  }
  return p;
}

static id<MTLBuffer> pool_acquire(MetalSimState &st, size_t bytes, bool is_private)
{
  const size_t req = align_pool_size(bytes);
  while (true) {
    size_t best_idx = SIZE_MAX;
    size_t best_cap = SIZE_MAX;
    for (size_t i = 0; i < st.pool.size(); ++i) {
      const auto &e = st.pool[i];
      if (e.is_private == is_private && e.capacity >= req && e.capacity <= req * 2 && e.capacity < best_cap) {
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
    /* Restore non-volatile state; discard and try next candidate if macOS reclaimed pages. */
    if ([b setPurgeableState:MTLPurgeableStateNonVolatile] != MTLPurgeableStateEmpty) {
      return b;
    }
  }
  MTLResourceOptions opts = is_private ? MTLResourceStorageModePrivate : MTLResourceStorageModeShared;
  return [st.dev newBufferWithLength:req options:opts];
}

static void pool_release(MetalSimState &st, id<MTLBuffer> b, bool is_private)
{
  if (!b) {
    return;
  }
  const size_t cap = size_t([b length]);
  if (cap > MetalSimState::kMaxPoolBytes / 2) {
    return;
  }
  /* Mark idle pooled sim buffer volatile so macOS can reclaim unified memory under pressure. */
  [b setPurgeableState:MTLPurgeableStateVolatile];
  while (!st.pool.empty() && st.pool_bytes + cap > MetalSimState::kMaxPoolBytes) {
    st.pool_bytes -= st.pool.front().capacity;
    st.pool.erase(st.pool.begin());
  }
  st.pool.push_back({b, cap, is_private});
  st.pool_bytes += cap;
}

struct ScopedPoolBuf {
  MetalSimState &st;
  id<MTLBuffer> buf = nil;
  bool is_private = false;

  ScopedPoolBuf(MetalSimState &s, size_t bytes, bool priv = false)
      : st(s), buf(pool_acquire(s, bytes, priv)), is_private(priv) {}
  ~ScopedPoolBuf()
  {
    pool_release(st, buf, is_private);
  }
  ScopedPoolBuf(const ScopedPoolBuf &) = delete;
  ScopedPoolBuf &operator=(const ScopedPoolBuf &) = delete;
  operator id<MTLBuffer>() const { return buf; }
  explicit operator bool() const { return buf != nil; }
};

static id<MTLBuffer> make_zero_buf(id<MTLDevice> dev, size_t bytes)
{
  size_t sz = std::max<size_t>(bytes, 16);
  id<MTLBuffer> b = [dev newBufferWithLength:sz options:MTLResourceStorageModeShared];
  if (b) {
    std::memset([b contents], 0, sz);
  }
  return b;
}

static void blit_zero_bufs(id<MTLCommandBuffer> cmd, std::initializer_list<id<MTLBuffer>> bufs)
{
  id<MTLBlitCommandEncoder> blit = [cmd blitCommandEncoder];
  for (id<MTLBuffer> b : bufs) {
    if (b && [b length] > 0) {
      [blit fillBuffer:b range:NSMakeRange(0, [b length]) value:0];
    }
  }
  [blit endEncoding];
}

static void dispatch_1d(id<MTLComputeCommandEncoder> enc, id<MTLComputePipelineState> pso, uint32_t n)
{
  NSUInteger tg = std::min<NSUInteger>(256, [pso maxTotalThreadsPerThreadgroup]);
  [enc setComputePipelineState:pso];
  [enc dispatchThreads:MTLSizeMake(n, 1, 1) threadsPerThreadgroup:MTLSizeMake(tg, 1, 1)];
}

static void dispatch_2d(id<MTLComputeCommandEncoder> enc, id<MTLComputePipelineState> pso, uint32_t w, uint32_t h)
{
  [enc setComputePipelineState:pso];
  [enc dispatchThreads:MTLSizeMake(w, h, 1) threadsPerThreadgroup:MTLSizeMake(16, 16, 1)];
}

static void dispatch_3d(id<MTLComputeCommandEncoder> enc, id<MTLComputePipelineState> pso, uint32_t n)
{
  [enc setComputePipelineState:pso];
  [enc dispatchThreads:MTLSizeMake(n, n, n) threadsPerThreadgroup:MTLSizeMake(4, 4, 4)];
}

}  // namespace

extern "C" {

int32_t angelo_gpu_sim_metal_available(char *name_out, int32_t name_cap, int32_t *max_tpg_out)
{
  /* Lightweight device probe: avoid synchronously compiling all 31 MSL compute PSOs (300-900 ms
   * hitch) until a simulation solver is actually invoked. */
  id<MTLDevice> dev = probe_metal_device();
  if (!dev) {
    return 0;
  }
  @autoreleasepool {
    if (name_out && name_cap > 0) {
      const char *nm = [[dev name] UTF8String];
      std::snprintf(name_out, size_t(name_cap), "%s", nm ? nm : "Apple Metal");
    }
    if (max_tpg_out) {
      *max_tpg_out = int32_t([dev maxThreadsPerThreadgroup].width);
    }
  }
  return 1;
}

int32_t angelo_gpu_sim_metal_smoke(const AngeloSmokeDesc *d,
                                   float *out_dens,
                                   float *out_temp,
                                   float *out_max_div)
{
  MetalSimState &st = get_state();
  if (!st.ready) {
    return -10;
  }
  std::lock_guard<std::mutex> lk(st.mtx);
  @autoreleasepool {
    const int32_t n = d->grid_res;
    const size_t n3 = size_t(n) * size_t(n) * size_t(n);
    const size_t bytes = n3 * sizeof(float);
    const float cell = d->domain_size_m / float(n);
    const float er = std::max(cell * 1.1f, d->emitter_radius);

    const bool need_vort = (d->vorticity > 1e-4f && n > 2);
    const bool need_fire = (d->is_fire != 0);
    const size_t vort_bytes = need_vort ? bytes : 16;
    const size_t fire_bytes = need_fire ? bytes : 16;

    /* Pooled GPU buffers: Shared only for host readback grids (u,v,w,dens,temp), Private for scratch! */
    ScopedPoolBuf pb_u(st, bytes, false);
    ScopedPoolBuf pb_v(st, bytes, false);
    ScopedPoolBuf pb_w(st, bytes, false);
    ScopedPoolBuf pb_u2(st, bytes, true);
    ScopedPoolBuf pb_v2(st, bytes, true);
    ScopedPoolBuf pb_w2(st, bytes, true);
    ScopedPoolBuf pb_dens(st, bytes, false);
    ScopedPoolBuf pb_temp(st, bytes, false);
    ScopedPoolBuf pb_fuel(st, fire_bytes, true);
    ScopedPoolBuf pb_fuel2(st, fire_bytes, true);
    ScopedPoolBuf pb_tmp(st, bytes, false);
    ScopedPoolBuf pb_div(st, bytes, true);
    ScopedPoolBuf pb_p0(st, bytes, true);
    ScopedPoolBuf pb_p1(st, bytes, true);
    ScopedPoolBuf pb_wx(st, vort_bytes, true);
    ScopedPoolBuf pb_wy(st, vort_bytes, true);
    ScopedPoolBuf pb_wz(st, vort_bytes, true);
    ScopedPoolBuf pb_omag(st, vort_bytes, true);
    if (!pb_u || !pb_v || !pb_w || !pb_u2 || !pb_v2 || !pb_w2 || !pb_dens || !pb_temp ||
        !pb_fuel || !pb_fuel2 || !pb_tmp || !pb_div || !pb_p0 || !pb_p1 || !pb_wx || !pb_wy || !pb_wz || !pb_omag)
    {
      return -11;
    }
    id<MTLBuffer> b_u = pb_u, b_v = pb_v, b_w = pb_w;
    id<MTLBuffer> b_u2 = pb_u2, b_v2 = pb_v2, b_w2 = pb_w2;
    id<MTLBuffer> b_dens = pb_dens, b_temp = pb_temp, b_fuel = pb_fuel, b_fuel2 = pb_fuel2, b_tmp = pb_tmp;
    id<MTLBuffer> b_div = pb_div, b_p0 = pb_p0, b_p1 = pb_p1;
    id<MTLBuffer> b_wx = pb_wx, b_wy = pb_wy, b_wz = pb_wz, b_omag = pb_omag;

    SmokeParamsHost P{};
    P.n = n;
    P.is_fire = d->is_fire;
    P.dom = d->domain_size_m;
    P.cell = cell;
    P.dt = d->dt;
    P.buoyancy = d->buoyancy;
    P.vorticity = d->vorticity;
    P.fuel_rate = d->fuel_rate;
    P.er2 = er * er;
    P.ep0 = d->emitter_pos[0];
    P.ep1 = d->emitter_pos[1];
    P.ep2 = d->emitter_pos[2];

    const float decay_d = std::exp(-0.1f * d->dt);
    const float decay_t = std::exp(-std::max(0.0f, d->cooling_rate) * d->dt);
    const float decay_f = std::exp(-0.15f * d->dt);
    const int32_t it_a = std::max(1, d->jacobi_iters_a);
    const int32_t it_b = std::max(1, d->jacobi_iters_b);

    {
      id<MTLCommandBuffer> init_cmd = [st.queue commandBuffer];
      if (!init_cmd) return -12;
      blit_zero_bufs(init_cmd, {b_u, b_v, b_w, b_u2, b_v2, b_w2, b_dens, b_temp, b_fuel, b_fuel2,
                                b_tmp, b_div, b_p0, b_p1, b_wx, b_wy, b_wz, b_omag});
      [init_cmd commit];
    }

    /* Chunk Metal command buffers every 16 frames to avoid 5s GPU watchdog timeout on large grids. */
    constexpr int32_t kFrameChunk = 16;
    for (int32_t f_base = 0; f_base < d->frames; f_base += kFrameChunk) {
      const int32_t f_end = std::min<int32_t>(d->frames, f_base + kFrameChunk);
      id<MTLCommandBuffer> cmd = [st.queue commandBuffer];
      if (!cmd) return -12;
      id<MTLComputeCommandEncoder> enc = [cmd computeCommandEncoder];
      if (!enc) return -13;

      auto encode_project = [&](int32_t iters) {
        [enc setBuffer:b_u offset:0 atIndex:0];
        [enc setBuffer:b_v offset:0 atIndex:1];
        [enc setBuffer:b_w offset:0 atIndex:2];
        [enc setBuffer:b_div offset:0 atIndex:3];
        [enc setBuffer:b_p0 offset:0 atIndex:4];
        [enc setBytes:&P length:sizeof(P) atIndex:5];
        dispatch_3d(enc, st.pso_smoke_div, uint32_t(n));
        for (int32_t it = 0; it < iters; ++it) {
          [enc setBuffer:b_div offset:0 atIndex:0];
          [enc setBuffer:b_p0 offset:0 atIndex:1];
          [enc setBuffer:b_p1 offset:0 atIndex:2];
          [enc setBytes:&P length:sizeof(P) atIndex:3];
          dispatch_3d(enc, st.pso_smoke_jacobi, uint32_t(n));
          std::swap(b_p0, b_p1);
        }
        [enc setBuffer:b_u offset:0 atIndex:0];
        [enc setBuffer:b_v offset:0 atIndex:1];
        [enc setBuffer:b_w offset:0 atIndex:2];
        [enc setBuffer:b_p0 offset:0 atIndex:3];
        [enc setBytes:&P length:sizeof(P) atIndex:4];
        dispatch_3d(enc, st.pso_smoke_grad, uint32_t(n));
      };

      auto encode_advect = [&](id<MTLBuffer> src, id<MTLBuffer> dst, float decay) {
        P.decay = decay;
        [enc setBuffer:src offset:0 atIndex:0];
        [enc setBuffer:b_u offset:0 atIndex:1];
        [enc setBuffer:b_v offset:0 atIndex:2];
        [enc setBuffer:b_w offset:0 atIndex:3];
        [enc setBuffer:dst offset:0 atIndex:4];
        [enc setBytes:&P length:sizeof(P) atIndex:5];
        dispatch_3d(enc, st.pso_smoke_advect, uint32_t(n));
      };

      for (int32_t f = f_base; f < f_end; ++f) {
        P.inj = (!d->is_fire || f < std::max(4, d->frames / 2)) ? 1.0f : 0.25f;
        [enc setBuffer:b_u offset:0 atIndex:0];
        [enc setBuffer:b_v offset:0 atIndex:1];
        [enc setBuffer:b_w offset:0 atIndex:2];
        [enc setBuffer:b_dens offset:0 atIndex:3];
        [enc setBuffer:b_temp offset:0 atIndex:4];
        [enc setBuffer:b_fuel offset:0 atIndex:5];
        [enc setBytes:&P length:sizeof(P) atIndex:6];
        dispatch_3d(enc, st.pso_smoke_inject, uint32_t(n));

        if (need_vort) {
          [enc setBuffer:b_u offset:0 atIndex:0];
          [enc setBuffer:b_v offset:0 atIndex:1];
          [enc setBuffer:b_w offset:0 atIndex:2];
          [enc setBuffer:b_wx offset:0 atIndex:3];
          [enc setBuffer:b_wy offset:0 atIndex:4];
          [enc setBuffer:b_wz offset:0 atIndex:5];
          [enc setBuffer:b_omag offset:0 atIndex:6];
          [enc setBytes:&P length:sizeof(P) atIndex:7];
          dispatch_3d(enc, st.pso_smoke_curl, uint32_t(n));

          [enc setBuffer:b_u offset:0 atIndex:0];
          [enc setBuffer:b_v offset:0 atIndex:1];
          [enc setBuffer:b_w offset:0 atIndex:2];
          [enc setBuffer:b_wx offset:0 atIndex:3];
          [enc setBuffer:b_wy offset:0 atIndex:4];
          [enc setBuffer:b_wz offset:0 atIndex:5];
          [enc setBuffer:b_omag offset:0 atIndex:6];
          [enc setBytes:&P length:sizeof(P) atIndex:7];
          dispatch_3d(enc, st.pso_smoke_vort, uint32_t(n));
        }

        encode_project(it_a);
        encode_advect(b_u, b_u2, 1.0f);
        encode_advect(b_v, b_v2, 1.0f);
        encode_advect(b_w, b_w2, 1.0f);
        std::swap(b_u, b_u2);
        std::swap(b_v, b_v2);
        std::swap(b_w, b_w2);
        encode_project(it_b);

        encode_advect(b_dens, b_tmp, decay_d);
        std::swap(b_dens, b_tmp);
        encode_advect(b_temp, b_tmp, decay_t);
        std::swap(b_temp, b_tmp);
        if (need_fire) {
          encode_advect(b_fuel, b_fuel2, decay_f);
          std::swap(b_fuel, b_fuel2);
        }
      }
      [enc endEncoding];
      [cmd commit];
      [cmd waitUntilCompleted];
      if ([cmd status] != MTLCommandBufferStatusCompleted) {
        return -14;
      }
    }

    /* If b_u/b_v/b_w swapped onto Private buffers after an odd frame count, blit to Shared readback. */
    id<MTLBuffer> read_u = b_u, read_v = b_v, read_w = b_w;
    if ([b_u storageMode] == MTLStorageModePrivate) {
      id<MTLCommandBuffer> cp = [st.queue commandBuffer];
      id<MTLBlitCommandEncoder> bl = cp ? [cp blitCommandEncoder] : nil;
      if (!bl) return -12;
      [bl copyFromBuffer:b_u sourceOffset:0 toBuffer:b_u2 destinationOffset:0 size:bytes];
      [bl copyFromBuffer:b_v sourceOffset:0 toBuffer:b_v2 destinationOffset:0 size:bytes];
      [bl copyFromBuffer:b_w sourceOffset:0 toBuffer:b_w2 destinationOffset:0 size:bytes];
      [bl endEncoding];
      [cp commit];
      [cp waitUntilCompleted];
      if ([cp status] != MTLCommandBufferStatusCompleted) return -14;
      read_u = b_u2;
      read_v = b_v2;
      read_w = b_w2;
    }

    std::memcpy(out_dens, [b_dens contents], bytes);
    std::memcpy(out_temp, [b_temp contents], bytes);

    if (out_max_div) {
      const float *uu = static_cast<const float *>([read_u contents]);
      const float *vv = static_cast<const float *>([read_v contents]);
      const float *ww = static_cast<const float *>([read_w contents]);
      const float inv_2c = 0.5f / std::max(1e-6f, cell);
      float md = 0.0f;
      for (int32_t z = 1; z < n - 1; ++z) {
        for (int32_t y = 1; y < n - 1; ++y) {
          for (int32_t x = 1; x < n - 1; ++x) {
            const float dv = std::fabs(inv_2c * (
                (uu[(z * n + y) * n + (x + 1)] - uu[(z * n + y) * n + (x - 1)]) +
                (vv[(z * n + (y + 1)) * n + x] - vv[(z * n + (y - 1)) * n + x]) +
                (ww[((z + 1) * n + y) * n + x] - ww[((z - 1) * n + y) * n + x])));
            if (dv > md) {
              md = dv;
            }
          }
        }
      }
      *out_max_div = md;
    }
    return ANGELO_GPUSIM_BACKEND_METAL;
  }
}

int32_t angelo_gpu_sim_metal_liquid(const AngeloLiquidDesc *d,
                                    float *inout_pos,
                                    float *inout_vel,
                                    const float *collider_tris,
                                    int32_t num_collider_tris,
                                    int32_t *out_col_hits)
{
  MetalSimState &st = get_state();
  if (!st.ready) {
    return -10;
  }
  std::lock_guard<std::mutex> lk(st.mtx);
  @autoreleasepool {
    const int32_t np = d->particle_count;
    const size_t pbytes = size_t(np) * 3 * sizeof(float);
    const size_t sbytes = size_t(np) * sizeof(float);
    const size_t tri_bytes = (num_collider_tris > 0 && collider_tris) ? (size_t(num_collider_tris) * 9 * sizeof(float)) : 16;

    id<MTLBuffer> b_pos = [st.dev newBufferWithBytes:inout_pos length:pbytes options:MTLResourceStorageModeShared];
    id<MTLBuffer> b_vel = [st.dev newBufferWithBytes:inout_vel length:pbytes options:MTLResourceStorageModeShared];
    id<MTLBuffer> b_vel2 = make_zero_buf(st.dev, pbytes);
    id<MTLBuffer> b_pred = make_zero_buf(st.dev, pbytes);
    id<MTLBuffer> b_pred2 = make_zero_buf(st.dev, pbytes);
    id<MTLBuffer> b_lam = make_zero_buf(st.dev, sbytes);
    id<MTLBuffer> b_cnt = make_zero_buf(st.dev, kHashSize * sizeof(uint32_t));
    id<MTLBuffer> b_itm = make_zero_buf(st.dev, size_t(kHashSize) * kMaxBucket * sizeof(int32_t));
    id<MTLBuffer> b_hits = make_zero_buf(st.dev, 16);
    id<MTLBuffer> b_tris = (num_collider_tris > 0 && collider_tris) ?
                               [st.dev newBufferWithBytes:collider_tris length:tri_bytes options:MTLResourceStorageModeShared] :
                               make_zero_buf(st.dev, 16);
    if (!b_pos || !b_vel || !b_vel2 || !b_pred || !b_pred2 || !b_lam || !b_cnt || !b_itm || !b_hits || !b_tris) {
      return -11;
    }

    LiquidParamsHost P{};
    P.np = np;
    P.num_tris = (collider_tris && num_collider_tris > 0) ? num_collider_tris : 0;
    P.dt = d->dt;
    P.inv_dt = 1.0f / std::max(1e-6f, d->dt);
    P.h = d->h;
    P.h2 = d->h * d->h;
    P.inv_h = 1.0f / std::max(1e-6f, d->h);
    P.mass = d->mass;
    P.rest_density = d->rest_density;
    P.m_over_rho = d->mass / std::max(1e-4f, d->rest_density);
    P.poly6_c = 315.0f / (64.0f * kPi * std::pow(d->h, 9.0f));
    P.spiky_c = -45.0f / (kPi * std::pow(d->h, 6.0f));
    P.v_scale = (d->viscosity > 1e-5f) ? (std::min(0.5f, d->viscosity * d->dt * 12.0f) * P.m_over_rho) : 0.0f;
    P.dmin0 = d->domain_min[0] + d->margin[0];
    P.dmin1 = d->domain_min[1] + d->margin[1];
    P.dmin2 = d->domain_min[2] + d->margin[2];
    P.dmax0 = d->domain_max[0] - d->margin[0];
    P.dmax1 = d->domain_max[1] - d->margin[1];
    P.dmax2 = d->domain_max[2] - d->margin[2];

    id<MTLCommandBuffer> cmd = [st.queue commandBuffer];
    if (!cmd) {
      return -12;
    }
    id<MTLComputeCommandEncoder> enc = [cmd computeCommandEncoder];
    if (!enc) {
      return -13;
    }

    for (int32_t f = 0; f < d->frames; ++f) {
      for (int32_t s = 0; s < d->substeps; ++s) {
        [enc setBuffer:b_cnt offset:0 atIndex:0];
        dispatch_1d(enc, st.pso_pbf_clear, kHashSize);

        [enc setBuffer:b_pos offset:0 atIndex:0];
        [enc setBuffer:b_vel offset:0 atIndex:1];
        [enc setBuffer:b_pred offset:0 atIndex:2];
        [enc setBuffer:b_cnt offset:0 atIndex:3];
        [enc setBuffer:b_itm offset:0 atIndex:4];
        [enc setBytes:&P length:sizeof(P) atIndex:5];
        dispatch_1d(enc, st.pso_pbf_predict, uint32_t(np));

        for (int32_t it = 0; it < d->pbf_iters; ++it) {
          [enc setBuffer:b_pred offset:0 atIndex:0];
          [enc setBuffer:b_cnt offset:0 atIndex:1];
          [enc setBuffer:b_itm offset:0 atIndex:2];
          [enc setBuffer:b_lam offset:0 atIndex:3];
          [enc setBytes:&P length:sizeof(P) atIndex:4];
          dispatch_1d(enc, st.pso_pbf_lambda, uint32_t(np));

          [enc setBuffer:b_pred offset:0 atIndex:0];
          [enc setBuffer:b_pred2 offset:0 atIndex:1];
          [enc setBuffer:b_lam offset:0 atIndex:2];
          [enc setBuffer:b_cnt offset:0 atIndex:3];
          [enc setBuffer:b_itm offset:0 atIndex:4];
          [enc setBuffer:b_tris offset:0 atIndex:5];
          [enc setBuffer:b_hits offset:0 atIndex:6];
          [enc setBytes:&P length:sizeof(P) atIndex:7];
          dispatch_1d(enc, st.pso_pbf_collide, uint32_t(np));
          std::swap(b_pred, b_pred2);
        }

        [enc setBuffer:b_pos offset:0 atIndex:0];
        [enc setBuffer:b_pred offset:0 atIndex:1];
        [enc setBuffer:b_vel offset:0 atIndex:2];
        [enc setBytes:&P length:sizeof(P) atIndex:3];
        dispatch_1d(enc, st.pso_pbf_vel, uint32_t(np));

        [enc setBuffer:b_pred offset:0 atIndex:0];
        [enc setBuffer:b_vel offset:0 atIndex:1];
        [enc setBuffer:b_vel2 offset:0 atIndex:2];
        [enc setBuffer:b_pos offset:0 atIndex:3];
        [enc setBuffer:b_cnt offset:0 atIndex:4];
        [enc setBuffer:b_itm offset:0 atIndex:5];
        [enc setBytes:&P length:sizeof(P) atIndex:6];
        dispatch_1d(enc, st.pso_pbf_xsph, uint32_t(np));
        std::swap(b_vel, b_vel2);
      }
    }

    [enc endEncoding];
    [cmd commit];
    [cmd waitUntilCompleted];
    if ([cmd status] != MTLCommandBufferStatusCompleted) {
      return -14;
    }
    std::memcpy(inout_pos, [b_pos contents], pbytes);
    std::memcpy(inout_vel, [b_vel contents], pbytes);
    if (out_col_hits) {
      *out_col_hits = int32_t(*static_cast<const uint32_t *>([b_hits contents]));
    }
    return ANGELO_GPUSIM_BACKEND_METAL;
  }
}

int32_t angelo_gpu_sim_metal_erosion(const AngeloErosionDesc *d,
                                     float *inout_h,
                                     float *out_flow,
                                     float *out_cliff,
                                     float *out_sed)
{
  MetalSimState &st = get_state();
  if (!st.ready) {
    return -10;
  }
  std::lock_guard<std::mutex> lk(st.mtx);
  @autoreleasepool {
    const int32_t n = d->grid_res;
    const size_t bytes = size_t(n) * size_t(n) * sizeof(float);
    const float cell_m = std::max(1e-3f, d->cell_m);
    const float talus_rad = d->talus_angle_deg * (kPi / 180.0f);

    id<MTLBuffer> b_h = [st.dev newBufferWithBytes:inout_h length:bytes options:MTLResourceStorageModeShared];
    id<MTLBuffer> b_h2 = make_zero_buf(st.dev, bytes);
    id<MTLBuffer> b_w = make_zero_buf(st.dev, bytes);
    id<MTLBuffer> b_w2 = make_zero_buf(st.dev, bytes);
    id<MTLBuffer> b_sed = make_zero_buf(st.dev, bytes);
    id<MTLBuffer> b_stmp = make_zero_buf(st.dev, bytes);
    id<MTLBuffer> b_fl = make_zero_buf(st.dev, bytes);
    id<MTLBuffer> b_fr = make_zero_buf(st.dev, bytes);
    id<MTLBuffer> b_ft = make_zero_buf(st.dev, bytes);
    id<MTLBuffer> b_fb = make_zero_buf(st.dev, bytes);
    id<MTLBuffer> b_vx = make_zero_buf(st.dev, bytes);
    id<MTLBuffer> b_vy = make_zero_buf(st.dev, bytes);
    id<MTLBuffer> b_facc = make_zero_buf(st.dev, bytes);
    id<MTLBuffer> b_dacc = make_zero_buf(st.dev, bytes);
    id<MTLBuffer> b_cliff = make_zero_buf(st.dev, bytes);
    if (!b_h || !b_h2 || !b_w || !b_w2 || !b_sed || !b_stmp || !b_fl || !b_fr || !b_ft ||
        !b_fb || !b_vx || !b_vy || !b_facc || !b_dacc || !b_cliff)
    {
      return -11;
    }

    ErosionParamsHost P{};
    P.n = n;
    P.cell_m = cell_m;
    P.inv_cell = 1.0f / cell_m;
    P.dt = d->dt;
    P.pipe_k = 9.81f * d->dt / cell_m;
    P.rain_rate = d->rain_rate;
    P.evap_mul = std::max(0.05f, 1.0f - d->evaporation);
    P.talus_dz = std::tan(talus_rad) * cell_m;
    P.cliff_den = std::max(0.2f, std::tan(talus_rad));
    P.ks = d->ks;
    P.kd = d->kd;
    P.kc = d->kc;

    id<MTLCommandBuffer> cmd = [st.queue commandBuffer];
    if (!cmd) {
      return -12;
    }
    id<MTLComputeCommandEncoder> enc = [cmd computeCommandEncoder];
    if (!enc) {
      return -13;
    }

    for (int32_t s = 0; s < d->hydraulic_steps; ++s) {
      [enc setBuffer:b_h offset:0 atIndex:0];
      [enc setBuffer:b_w offset:0 atIndex:1];
      [enc setBuffer:b_fl offset:0 atIndex:2];
      [enc setBuffer:b_fr offset:0 atIndex:3];
      [enc setBuffer:b_ft offset:0 atIndex:4];
      [enc setBuffer:b_fb offset:0 atIndex:5];
      [enc setBytes:&P length:sizeof(P) atIndex:6];
      dispatch_2d(enc, st.pso_ero_flux, uint32_t(n), uint32_t(n));

      [enc setBuffer:b_h offset:0 atIndex:0];
      [enc setBuffer:b_h2 offset:0 atIndex:1];
      [enc setBuffer:b_w offset:0 atIndex:2];
      [enc setBuffer:b_w2 offset:0 atIndex:3];
      [enc setBuffer:b_sed offset:0 atIndex:4];
      [enc setBuffer:b_stmp offset:0 atIndex:5];
      [enc setBuffer:b_fl offset:0 atIndex:6];
      [enc setBuffer:b_fr offset:0 atIndex:7];
      [enc setBuffer:b_ft offset:0 atIndex:8];
      [enc setBuffer:b_fb offset:0 atIndex:9];
      [enc setBuffer:b_vx offset:0 atIndex:10];
      [enc setBuffer:b_vy offset:0 atIndex:11];
      [enc setBuffer:b_facc offset:0 atIndex:12];
      [enc setBuffer:b_dacc offset:0 atIndex:13];
      [enc setBytes:&P length:sizeof(P) atIndex:14];
      dispatch_2d(enc, st.pso_ero_water, uint32_t(n), uint32_t(n));

      [enc setBuffer:b_stmp offset:0 atIndex:0];
      [enc setBuffer:b_vx offset:0 atIndex:1];
      [enc setBuffer:b_vy offset:0 atIndex:2];
      [enc setBuffer:b_sed offset:0 atIndex:3];
      [enc setBytes:&P length:sizeof(P) atIndex:4];
      dispatch_2d(enc, st.pso_ero_advect, uint32_t(n), uint32_t(n));

      std::swap(b_h, b_h2);
      std::swap(b_w, b_w2);
    }

    for (int32_t s = 0; s < d->thermal_steps; ++s) {
      [enc setBuffer:b_h offset:0 atIndex:0];
      [enc setBuffer:b_h2 offset:0 atIndex:1];
      [enc setBytes:&P length:sizeof(P) atIndex:2];
      dispatch_2d(enc, st.pso_ero_thermal, uint32_t(n), uint32_t(n));
      std::swap(b_h, b_h2);
    }

    [enc setBuffer:b_h offset:0 atIndex:0];
    [enc setBuffer:b_cliff offset:0 atIndex:1];
    [enc setBytes:&P length:sizeof(P) atIndex:2];
    dispatch_2d(enc, st.pso_ero_cliff, uint32_t(n), uint32_t(n));

    [enc endEncoding];
    [cmd commit];
    [cmd waitUntilCompleted];
    if ([cmd status] != MTLCommandBufferStatusCompleted) {
      return -14;
    }
    std::memcpy(inout_h, [b_h contents], bytes);
    std::memcpy(out_flow, [b_facc contents], bytes);
    std::memcpy(out_cliff, [b_cliff contents], bytes);
    std::memcpy(out_sed, [b_dacc contents], bytes);
    return ANGELO_GPUSIM_BACKEND_METAL;
  }
}

int32_t angelo_gpu_sim_metal_proctex(const AngeloProcTexDesc *d,
                                     float *out_alb,
                                     float *out_h,
                                     float *out_rgh,
                                     float *out_nrm)
{
  MetalSimState &st = get_state();
  if (!st.ready) {
    return -10;
  }
  std::lock_guard<std::mutex> lk(st.mtx);
  @autoreleasepool {
    const int32_t res = d->resolution;
    const size_t n_px = size_t(res) * size_t(res);
    const size_t b1 = n_px * sizeof(float);
    const size_t b3 = n_px * 3 * sizeof(float);
    const size_t bv = (d->voronoi_pts && d->voronoi_count > 0) ? (size_t(d->voronoi_count) * 2 * sizeof(float)) : 16;

    id<MTLBuffer> b_alb = make_zero_buf(st.dev, b3);
    id<MTLBuffer> b_h = make_zero_buf(st.dev, b1);
    id<MTLBuffer> b_rgh = make_zero_buf(st.dev, b1);
    id<MTLBuffer> b_nrm = make_zero_buf(st.dev, b3);
    id<MTLBuffer> b_vpts = (d->voronoi_pts && d->voronoi_count > 0) ?
                               [st.dev newBufferWithBytes:d->voronoi_pts length:bv options:MTLResourceStorageModeShared] :
                               make_zero_buf(st.dev, 16);
    if (!b_alb || !b_h || !b_rgh || !b_nrm || !b_vpts) {
      return -11;
    }

    ProcTexParamsHost P{};
    P.pattern_id = d->pattern_id;
    P.res = res;
    P.voronoi_count = (d->voronoi_pts && d->voronoi_count > 0) ? d->voronoi_count : 0;
    P.scale = d->scale;
    P.detail = d->detail;
    P.ph1 = float(d->seed) * 0.37f;
    P.ph2 = float(d->seed) * 1.13f;

    id<MTLCommandBuffer> cmd = [st.queue commandBuffer];
    if (!cmd) {
      return -12;
    }
    id<MTLComputeCommandEncoder> enc = [cmd computeCommandEncoder];
    if (!enc) {
      return -13;
    }

    [enc setBuffer:b_alb offset:0 atIndex:0];
    [enc setBuffer:b_h offset:0 atIndex:1];
    [enc setBuffer:b_rgh offset:0 atIndex:2];
    [enc setBuffer:b_vpts offset:0 atIndex:3];
    [enc setBytes:&P length:sizeof(P) atIndex:4];
    dispatch_2d(enc, st.pso_ptex_pat, uint32_t(res), uint32_t(res));

    [enc setBuffer:b_h offset:0 atIndex:0];
    [enc setBuffer:b_nrm offset:0 atIndex:1];
    [enc setBytes:&P length:sizeof(P) atIndex:2];
    dispatch_2d(enc, st.pso_ptex_nrm, uint32_t(res), uint32_t(res));

    [enc endEncoding];
    [cmd commit];
    [cmd waitUntilCompleted];
    if ([cmd status] != MTLCommandBufferStatusCompleted) {
      return -14;
    }
    std::memcpy(out_alb, [b_alb contents], b3);
    std::memcpy(out_h, [b_h contents], b1);
    std::memcpy(out_rgh, [b_rgh contents], b1);
    std::memcpy(out_nrm, [b_nrm contents], b3);
    return ANGELO_GPUSIM_BACKEND_METAL;
  }
}

struct MpmParamsHost {
  int32_t np, n, material_id, pad0;
  float dx, inv_dx, dt, p_vol, p_mass, mu0, lam0, hardening;
  float dp_alpha, yield_stress, bound_fric, domain_size;
  float dmin0, dmin1, dmin2, pad1;
  float g0, g1, g2, pad2;
};

struct XpbdStrandParamsHost {
  int32_t num_strands, pts_per_strand, iters, num_spheres;
  float dt, inv_dt, damp, alpha_s, alpha_b, floor_z;
  float gx, gy, gz, wx, wy, wz;
};

struct CrowdRvoParamsHost {
  int32_t na, no, frame_idx, write_traj;
  float dt, radius, max_speed, neighbor_dist, time_horizon;
};

int32_t angelo_gpu_sim_metal_mpm(const AngeloMpmDesc *d, float *inout_pos, float *inout_vel, float *out_pstrain)
{
  MetalSimState &st = get_state();
  if (!st.ready) return -10;
  std::lock_guard<std::mutex> lk(st.mtx);
  @autoreleasepool {
    const int32_t np = d->particle_count, n = d->grid_res;
    const size_t n3 = size_t(n) * size_t(n) * size_t(n);
    const float dx = d->domain_size_m / float(n);
    const float p_vol = (dx * 0.5f) * (dx * 0.5f) * (dx * 0.5f);
    const float p_rho = (d->material_id == 0) ? 400.0f : (d->material_id == 1) ? 1600.0f :
                        (d->material_id == 2) ? 1450.0f : (d->material_id == 3) ? 1050.0f : 1000.0f;
    const float E0 = std::max(100.0f, d->youngs_modulus);
    const float nu = std::max(0.05f, std::min(0.48f, d->poissons_ratio));
    const float mu0 = E0 / (2.0f * (1.0f + nu));
    const float lam0 = E0 * nu / ((1.0f + nu) * (1.0f - 2.0f * nu));
    const float c_wave = std::sqrt((lam0 + 2.0f * mu0) / p_rho);
    const int32_t cfl_sub = int32_t(std::ceil(d->dt * c_wave / std::max(1e-4f, 0.45f * dx)));
    const int32_t eff_sub = std::min<int32_t>(48, std::max(d->substeps, cfl_sub));
    const float phi = std::max(1.0f, std::min(80.0f, d->friction_angle_deg)) * (kPi / 180.0f);

    MpmParamsHost P{};
    P.np = np; P.n = n; P.material_id = d->material_id;
    P.dx = dx; P.inv_dx = 1.0f / dx; P.dt = d->dt / float(eff_sub);
    P.p_vol = p_vol; P.p_mass = p_vol * p_rho;
    P.mu0 = mu0;
    P.lam0 = lam0;
    P.hardening = d->hardening;
    P.dp_alpha = std::sqrt(2.0f / 3.0f) * (2.0f * std::sin(phi)) / std::max(0.1f, 3.0f - std::sin(phi));
    P.yield_stress = d->yield_stress;
    P.bound_fric = (d->material_id == 3) ? 0.05f : 0.45f;
    P.domain_size = d->domain_size_m;
    P.dmin0 = d->domain_min[0]; P.dmin1 = d->domain_min[1]; P.dmin2 = d->domain_min[2];
    P.g0 = d->gravity[0]; P.g1 = d->gravity[1]; P.g2 = d->gravity[2];

    const size_t bp3 = size_t(np) * 3 * sizeof(float);
    ScopedPoolBuf b_pos(st, bp3, false);
    ScopedPoolBuf b_vel(st, bp3, false);
    ScopedPoolBuf b_F(st, size_t(np) * 9 * sizeof(float), false);
    ScopedPoolBuf b_C(st, size_t(np) * 9 * sizeof(float), true);
    ScopedPoolBuf b_Jp(st, size_t(np) * sizeof(float), false);
    ScopedPoolBuf b_ps(st, size_t(np) * sizeof(float), false);
    ScopedPoolBuf b_gm(st, n3 * sizeof(float), true);
    ScopedPoolBuf b_gv(st, n3 * 3 * sizeof(float), true);
    if (!b_pos || !b_vel || !b_F || !b_C || !b_Jp || !b_ps || !b_gm || !b_gv) return -11;
    std::memcpy([b_pos.buf contents], inout_pos, bp3);
    std::memcpy([b_vel.buf contents], inout_vel, bp3);
    std::memset([b_F.buf contents], 0, size_t(np) * 9 * sizeof(float));
    std::memset([b_ps.buf contents], 0, size_t(np) * sizeof(float));

    float *fp = static_cast<float *>([b_F.buf contents]);
    float *jpp = static_cast<float *>([b_Jp.buf contents]);
    for (int32_t i = 0; i < np; ++i) {
      fp[i * 9 + 0] = fp[i * 9 + 4] = fp[i * 9 + 8] = 1.0f;
      jpp[i] = 1.0f;
    }
    {
      id<MTLCommandBuffer> ic = [st.queue commandBuffer];
      if (!ic) return -12;
      blit_zero_bufs(ic, {b_C.buf, b_gm.buf, b_gv.buf});
      [ic commit];
    }

    const int32_t total = d->frames * eff_sub;
    constexpr int32_t kMpmChunk = 32;
    for (int32_t s_base = 0; s_base < total; s_base += kMpmChunk) {
      const int32_t s_end = std::min<int32_t>(total, s_base + kMpmChunk);
      id<MTLCommandBuffer> cmd = [st.queue commandBuffer];
      id<MTLComputeCommandEncoder> enc = cmd ? [cmd computeCommandEncoder] : nil;
      if (!enc) return -13;
      for (int32_t s = s_base; s < s_end; ++s) {
        [enc setBuffer:b_gm.buf offset:0 atIndex:0];
        [enc setBuffer:b_gv.buf offset:0 atIndex:1];
        [enc setBytes:&P length:sizeof(P) atIndex:2];
        dispatch_1d(enc, st.pso_mpm_clear, uint32_t(n3));

        [enc setBuffer:b_pos.buf offset:0 atIndex:0];
        [enc setBuffer:b_vel.buf offset:0 atIndex:1];
        [enc setBuffer:b_F.buf offset:0 atIndex:2];
        [enc setBuffer:b_C.buf offset:0 atIndex:3];
        [enc setBuffer:b_Jp.buf offset:0 atIndex:4];
        [enc setBuffer:b_ps.buf offset:0 atIndex:5];
        [enc setBuffer:b_gm.buf offset:0 atIndex:6];
        [enc setBuffer:b_gv.buf offset:0 atIndex:7];
        [enc setBytes:&P length:sizeof(P) atIndex:8];
        dispatch_1d(enc, st.pso_mpm_p2g, uint32_t(np));

        [enc setBuffer:b_gm.buf offset:0 atIndex:0];
        [enc setBuffer:b_gv.buf offset:0 atIndex:1];
        [enc setBytes:&P length:sizeof(P) atIndex:2];
        dispatch_3d(enc, st.pso_mpm_grid, uint32_t(n));

        [enc setBuffer:b_pos.buf offset:0 atIndex:0];
        [enc setBuffer:b_vel.buf offset:0 atIndex:1];
        [enc setBuffer:b_C.buf offset:0 atIndex:2];
        [enc setBuffer:b_gv.buf offset:0 atIndex:3];
        [enc setBytes:&P length:sizeof(P) atIndex:4];
        dispatch_1d(enc, st.pso_mpm_g2p, uint32_t(np));
      }
      [enc endEncoding];
      [cmd commit];
      [cmd waitUntilCompleted];
      if ([cmd status] != MTLCommandBufferStatusCompleted) return -14;
    }

    std::memcpy(inout_pos, [b_pos.buf contents], bp3);
    std::memcpy(inout_vel, [b_vel.buf contents], bp3);
    if (out_pstrain) std::memcpy(out_pstrain, [b_ps.buf contents], size_t(np) * sizeof(float));
    return ANGELO_GPUSIM_BACKEND_METAL;
  }
}

int32_t angelo_gpu_sim_metal_xpbd_strands(const AngeloXpbdStrandsDesc *d, float *inout_pos, float *inout_vel,
                                          const float *rest_lens, const float *spheres, int32_t nsph)
{
  if (!d || d->pts_per_strand < 2 || d->pts_per_strand > 4096) return -1;
  MetalSimState &st = get_state();
  if (!st.ready) return -10;
  std::lock_guard<std::mutex> lk(st.mtx);
  @autoreleasepool {
    const size_t bp = size_t(d->num_strands) * size_t(d->pts_per_strand) * 3 * sizeof(float);
    const size_t br = size_t(d->num_strands) * size_t(d->pts_per_strand - 1) * sizeof(float);
    const size_t bsph = (spheres && nsph > 0) ? (size_t(nsph) * 4 * sizeof(float)) : 16;
    ScopedPoolBuf b_pos(st, bp, false);
    ScopedPoolBuf b_vel(st, bp, false);
    ScopedPoolBuf b_rl(st, br, false);
    ScopedPoolBuf b_sph(st, bsph, false);
    ScopedPoolBuf b_prev(st, bp, true);
    if (!b_pos || !b_vel || !b_rl || !b_sph || !b_prev) return -11;
    std::memcpy([b_pos.buf contents], inout_pos, bp);
    std::memcpy([b_vel.buf contents], inout_vel, bp);
    std::memcpy([b_rl.buf contents], rest_lens, br);
    if (spheres && nsph > 0) std::memcpy([b_sph.buf contents], spheres, bsph);
    else std::memset([b_sph.buf contents], 0, 16);

    const float sub_dt = d->dt / float(d->substeps);
    XpbdStrandParamsHost P{};
    P.num_strands = d->num_strands; P.pts_per_strand = d->pts_per_strand;
    P.iters = d->iters; P.num_spheres = (spheres && nsph > 0) ? nsph : 0;
    P.dt = sub_dt; P.inv_dt = 1.0f / std::max(1e-6f, sub_dt);
    P.damp = std::exp(-std::max(0.0f, d->damping) * sub_dt);
    P.alpha_s = d->compliance_stretch / (sub_dt * sub_dt);
    P.alpha_b = d->compliance_bend / (sub_dt * sub_dt);
    P.floor_z = d->floor_z;
    P.gx = d->gravity[0]; P.gy = d->gravity[1]; P.gz = d->gravity[2];
    P.wx = d->wind[0]; P.wy = d->wind[1]; P.wz = d->wind[2];

    const int32_t total = d->frames * d->substeps;
    constexpr int32_t kXpbdChunk = 64;
    for (int32_t s_base = 0; s_base < total; s_base += kXpbdChunk) {
      const int32_t s_end = std::min<int32_t>(total, s_base + kXpbdChunk);
      id<MTLCommandBuffer> cmd = [st.queue commandBuffer];
      id<MTLComputeCommandEncoder> enc = cmd ? [cmd computeCommandEncoder] : nil;
      if (!enc) return -13;
      for (int32_t s = s_base; s < s_end; ++s) {
        [enc setBuffer:b_pos.buf offset:0 atIndex:0];
        [enc setBuffer:b_vel.buf offset:0 atIndex:1];
        [enc setBuffer:b_rl.buf offset:0 atIndex:2];
        [enc setBuffer:b_sph.buf offset:0 atIndex:3];
        [enc setBuffer:b_prev.buf offset:0 atIndex:4];
        [enc setBytes:&P length:sizeof(P) atIndex:5];
        dispatch_1d(enc, st.pso_xpbd_strand, uint32_t(d->num_strands));
      }
      [enc endEncoding];
      [cmd commit];
      [cmd waitUntilCompleted];
      if ([cmd status] != MTLCommandBufferStatusCompleted) return -14;
    }
    std::memcpy(inout_pos, [b_pos.buf contents], bp);
    std::memcpy(inout_vel, [b_vel.buf contents], bp);
    return ANGELO_GPUSIM_BACKEND_METAL;
  }
}

int32_t angelo_gpu_sim_metal_crowd_rvo(const AngeloCrowdRvoDesc *d, float *inout_pos, float *inout_vel,
                                       const float *goals, const float *obs, float *out_traj, int32_t *out_viol)
{
  MetalSimState &st = get_state();
  if (!st.ready) return -10;
  std::lock_guard<std::mutex> lk(st.mtx);
  @autoreleasepool {
    const int32_t na = d->agent_count, no = (obs && d->obstacle_count > 0) ? d->obstacle_count : 0;
    const size_t ba = size_t(na) * 2 * sizeof(float);
    const size_t bo = (no > 0) ? (size_t(no) * 3 * sizeof(float)) : 16;
    const size_t bt = out_traj ? (size_t(d->frames) * size_t(na) * 2 * sizeof(float)) : 16;
    ScopedPoolBuf pb_p0(st, ba, false);
    ScopedPoolBuf pb_v0(st, ba, false);
    ScopedPoolBuf pb_p1(st, ba, false);
    ScopedPoolBuf pb_v1(st, ba, false);
    ScopedPoolBuf pb_g(st, ba, false);
    ScopedPoolBuf pb_o(st, bo, false);
    ScopedPoolBuf pb_tr(st, bt, false);
    ScopedPoolBuf pb_vc(st, sizeof(int32_t), false);
    if (!pb_p0 || !pb_v0 || !pb_p1 || !pb_v1 || !pb_g || !pb_o || !pb_tr || !pb_vc) return -11;
    std::memcpy([pb_p0.buf contents], inout_pos, ba);
    std::memcpy([pb_v0.buf contents], inout_vel, ba);
    std::memcpy([pb_g.buf contents], goals, ba);
    if (no > 0) std::memcpy([pb_o.buf contents], obs, bo);
    else std::memset([pb_o.buf contents], 0, 16);
    *static_cast<int32_t *>([pb_vc.buf contents]) = 0;

    id<MTLBuffer> b_p0 = pb_p0.buf, b_v0 = pb_v0.buf, b_p1 = pb_p1.buf, b_v1 = pb_v1.buf;
    constexpr int32_t kRvoChunk = 64;
    for (int32_t f_base = 0; f_base < d->frames; f_base += kRvoChunk) {
      const int32_t f_end = std::min<int32_t>(d->frames, f_base + kRvoChunk);
      id<MTLCommandBuffer> cmd = [st.queue commandBuffer];
      id<MTLComputeCommandEncoder> enc = cmd ? [cmd computeCommandEncoder] : nil;
      if (!enc) return -13;
      for (int32_t f = f_base; f < f_end; ++f) {
        CrowdRvoParamsHost P{na, no, f, out_traj ? 1 : 0, d->dt, d->radius, d->max_speed, d->neighbor_dist, d->time_horizon};
        [enc setBuffer:b_p0 offset:0 atIndex:0];
        [enc setBuffer:b_v0 offset:0 atIndex:1];
        [enc setBuffer:pb_g.buf offset:0 atIndex:2];
        [enc setBuffer:pb_o.buf offset:0 atIndex:3];
        [enc setBuffer:b_p1 offset:0 atIndex:4];
        [enc setBuffer:b_v1 offset:0 atIndex:5];
        [enc setBuffer:pb_tr.buf offset:0 atIndex:6];
        [enc setBuffer:pb_vc.buf offset:0 atIndex:7];
        [enc setBytes:&P length:sizeof(P) atIndex:8];
        dispatch_1d(enc, st.pso_crowd_rvo, uint32_t(na));
        std::swap(b_p0, b_p1);
        std::swap(b_v0, b_v1);
      }
      [enc endEncoding];
      [cmd commit];
      [cmd waitUntilCompleted];
      if ([cmd status] != MTLCommandBufferStatusCompleted) return -14;
    }
    std::memcpy(inout_pos, [b_p0 contents], ba);
    std::memcpy(inout_vel, [b_v0 contents], ba);
    if (out_traj) std::memcpy(out_traj, [pb_tr.buf contents], bt);
    if (out_viol) *out_viol = *static_cast<const int32_t *>([pb_vc.buf contents]);
    return ANGELO_GPUSIM_BACKEND_METAL;
  }
}

void angelo_gpu_sim_metal_purge_pool(void)
{
  MetalSimState &st = get_state();
  std::lock_guard<std::mutex> lk(st.mtx);
  @autoreleasepool {
    st.pool.clear();
    st.pool_bytes = 0;
  }
}

void angelo_gpu_sim_metal_pool_stats(int64_t *bytes_cached, int32_t *buffers_cached)
{
  MetalSimState &st = get_state();
  std::lock_guard<std::mutex> lk(st.mtx);
  if (bytes_cached) *bytes_cached = int64_t(st.pool_bytes);
  if (buffers_cached) *buffers_cached = int32_t(st.pool.size());
}

int32_t angelo_gpu_sim_metal_geodesic_voxel(const AngeloGeodesicVoxelDesc *d,
                                            const uint8_t *solid_mask,
                                            const int32_t *bone_seed_voxels,
                                            const int32_t *bone_seed_offsets,
                                            const float *vert_pos,
                                            float *out_weights)
{
  MetalSimState &st = get_state();
  if (!st.ready || !st.pso_geo_relax) return -10;
  std::lock_guard<std::mutex> lk(st.mtx);
  @autoreleasepool {
    const int32_t n = d->grid_res, n2 = n * n, n3 = n2 * n;
    const int32_t nb = d->num_bones, nv = d->num_verts, nseeds = d->num_seeds;
    const float inv_vs = 1.0f / std::max(1e-6f, d->voxel_size);
    constexpr float kInf = 1e20f;

    std::vector<int32_t> vert_vox(size_t(nv), 0);
    for (int32_t v = 0; v < nv; ++v) {
      const float vx = vert_pos[v * 3 + 0];
      const float vy = vert_pos[v * 3 + 1];
      const float vz = vert_pos[v * 3 + 2];
      int32_t gx = int32_t(std::clamp((vx - d->domain_min[0]) * inv_vs, 0.0f, float(n - 1)));
      int32_t gy = int32_t(std::clamp((vy - d->domain_min[1]) * inv_vs, 0.0f, float(n - 1)));
      int32_t gz = int32_t(std::clamp((vz - d->domain_min[2]) * inv_vs, 0.0f, float(n - 1)));
      int32_t idx = gz * n2 + gy * n + gx;
      if (!solid_mask[idx]) {
        float best = 1e30f;
        for (int32_t oz = -2; oz <= 2; ++oz) {
          const int32_t nz = gz + oz;
          if (nz < 0 || nz >= n) continue;
          const float dz = (d->domain_min[2] + (float(nz) + 0.5f) * d->voxel_size) - vz;
          for (int32_t oy = -2; oy <= 2; ++oy) {
            const int32_t ny = gy + oy;
            if (ny < 0 || ny >= n) continue;
            const float dy = (d->domain_min[1] + (float(ny) + 0.5f) * d->voxel_size) - vy;
            for (int32_t ox = -2; ox <= 2; ++ox) {
              const int32_t nx = gx + ox;
              if (nx < 0 || nx >= n) continue;
              const int32_t ni = nz * n2 + ny * n + nx;
              if (solid_mask[ni]) {
                const float dx = (d->domain_min[0] + (float(nx) + 0.5f) * d->voxel_size) - vx;
                const float dd = dx * dx + dy * dy + dz * dz;
                if (dd < best) { best = dd; idx = ni; }
              }
            }
          }
        }
      }
      vert_vox[v] = idx;
    }

    ScopedPoolBuf b_solid(st, size_t(n3), false);
    ScopedPoolBuf b_d0(st, size_t(n3) * sizeof(float), false);
    ScopedPoolBuf b_d1(st, size_t(n3) * sizeof(float), false);
    ScopedPoolBuf b_chg(st, sizeof(uint32_t), false);
    if (!b_solid || !b_d0 || !b_d1 || !b_chg) return -11;
    std::memcpy([b_solid.buf contents], solid_mask, size_t(n3));

    struct GeoP { int32_t n; float vs; } P{n, d->voxel_size};
    std::vector<float> raw_w(size_t(nv) * size_t(nb), 0.0f);
    const float pwr = std::clamp(d->falloff, 0.5f, 8.0f);
    const int32_t max_waves = std::min<int32_t>(n * 3, 256);

    for (int32_t b = 0; b < nb; ++b) {
      float *d0_ptr = static_cast<float *>([b_d0.buf contents]);
      std::fill(d0_ptr, d0_ptr + n3, kInf);
      int32_t s0 = std::max(0, std::min(nseeds, bone_seed_offsets[b]));
      int32_t s1 = std::max(s0, std::min(nseeds, bone_seed_offsets[b + 1]));
      for (int32_t s = s0; s < s1; ++s) {
        int32_t vi = bone_seed_voxels[s];
        if (vi >= 0 && vi < n3) d0_ptr[vi] = 0.0f;
      }
      id<MTLBuffer> cur = b_d0.buf, nxt = b_d1.buf;
      /* Run batches of 12 wave relaxations per GPU sync until convergence. */
      for (int32_t w = 0; w < max_waves; w += 12) {
        *static_cast<uint32_t *>([b_chg.buf contents]) = 0u;
        id<MTLCommandBuffer> cmd = [st.queue commandBuffer];
        id<MTLComputeCommandEncoder> enc = cmd ? [cmd computeCommandEncoder] : nil;
        if (!enc) return -13;
        const int32_t iters = std::min<int32_t>(12, max_waves - w);
        for (int32_t k = 0; k < iters; ++k) {
          [enc setBuffer:b_solid.buf offset:0 atIndex:0];
          [enc setBuffer:cur offset:0 atIndex:1];
          [enc setBuffer:nxt offset:0 atIndex:2];
          [enc setBuffer:b_chg.buf offset:0 atIndex:3];
          [enc setBytes:&P length:sizeof(P) atIndex:4];
          dispatch_3d(enc, st.pso_geo_relax, uint32_t(n));
          std::swap(cur, nxt);
        }
        [enc endEncoding];
        [cmd commit];
        [cmd waitUntilCompleted];
        if ([cmd status] != MTLCommandBufferStatusCompleted) return -14;
        if (*static_cast<uint32_t *>([b_chg.buf contents]) == 0u) break;
      }
      const float *dist_res = static_cast<const float *>([cur contents]);
      for (int32_t v = 0; v < nv; ++v) {
        float gd = dist_res[vert_vox[v]];
        raw_w[size_t(v) * size_t(nb) + size_t(b)] =
            (gd < 1e10f) ? (1.0f / std::pow(gd + d->voxel_size * 0.25f, pwr)) : 0.0f;
      }
    }

    bool any_unreached = false;
    for (int32_t v = 0; v < nv && !any_unreached; ++v) {
      float s = 0.0f;
      for (int32_t b = 0; b < nb; ++b) s += raw_w[size_t(v) * size_t(nb) + size_t(b)];
      if (s <= 1e-12f) any_unreached = true;
    }
    if (any_unreached) {
      std::vector<float> bctr(size_t(nb) * 3, 0.0f);
      std::vector<uint8_t> has_seed(size_t(nb), 0);
      for (int32_t b = 0; b < nb; ++b) {
        int32_t s0 = std::max(0, std::min(nseeds, bone_seed_offsets[b]));
        int32_t s1 = std::max(s0, std::min(nseeds, bone_seed_offsets[b + 1]));
        int32_t cnt_s = 0;
        for (int32_t s = s0; s < s1; ++s) {
          int32_t vi = bone_seed_voxels[s];
          if (vi < 0 || vi >= n3) continue;
          int32_t sz = vi / n2, srem = vi - sz * n2, sy = srem / n, sx = srem - sy * n;
          bctr[size_t(b) * 3 + 0] += d->domain_min[0] + (float(sx) + 0.5f) * d->voxel_size;
          bctr[size_t(b) * 3 + 1] += d->domain_min[1] + (float(sy) + 0.5f) * d->voxel_size;
          bctr[size_t(b) * 3 + 2] += d->domain_min[2] + (float(sz) + 0.5f) * d->voxel_size;
          cnt_s++;
        }
        if (cnt_s > 0) {
          has_seed[size_t(b)] = 1;
          bctr[size_t(b) * 3 + 0] /= float(cnt_s);
          bctr[size_t(b) * 3 + 1] /= float(cnt_s);
          bctr[size_t(b) * 3 + 2] /= float(cnt_s);
        }
      }
      for (int32_t v = 0; v < nv; ++v) {
        float s = 0.0f;
        for (int32_t b = 0; b < nb; ++b) s += raw_w[size_t(v) * size_t(nb) + size_t(b)];
        if (s > 1e-12f) continue;
        for (int32_t b = 0; b < nb; ++b) {
          if (!has_seed[size_t(b)]) continue;
          float ex = vert_pos[v * 3 + 0] - bctr[size_t(b) * 3 + 0];
          float ey = vert_pos[v * 3 + 1] - bctr[size_t(b) * 3 + 1];
          float ez = vert_pos[v * 3 + 2] - bctr[size_t(b) * 3 + 2];
          float ed = std::sqrt(ex * ex + ey * ey + ez * ez);
          raw_w[size_t(v) * size_t(nb) + size_t(b)] = 1.0f / std::pow(ed + d->voxel_size * 0.25f, pwr);
        }
      }
    }

    for (int32_t v = 0; v < nv; ++v) {
      float s = 0.0f;
      for (int32_t b = 0; b < nb; ++b) s += raw_w[size_t(v) * size_t(nb) + size_t(b)];
      float inv_s = (s > 1e-12f) ? (1.0f / s) : 0.0f;
      for (int32_t b = 0; b < nb; ++b) {
        out_weights[size_t(v) * size_t(nb) + size_t(b)] = raw_w[size_t(v) * size_t(nb) + size_t(b)] * inv_s;
      }
    }
    return ANGELO_GPUSIM_BACKEND_METAL;
  }
}

int32_t angelo_gpu_sim_metal_retopo_smooth(const AngeloRetopoSmoothDesc *d,
                                           const int32_t *csr_row_ptr,
                                           const int32_t *csr_nbrs,
                                           const int32_t *color_offsets,
                                           const int32_t *color_verts,
                                           const float *normals,
                                           const uint8_t *fixed_mask,
                                           float *inout_orient,
                                           float *inout_pos)
{
  MetalSimState &st = get_state();
  if (!st.ready || !st.pso_retopo_orient || !st.pso_retopo_pos) return -10;
  std::lock_guard<std::mutex> lk(st.mtx);
  @autoreleasepool {
    const int32_t nv = d->num_verts;
    const int32_t ne = csr_row_ptr[nv];
    const int32_t ncv = color_offsets[d->num_colors];
    ScopedPoolBuf b_row(st, size_t(nv + 1) * sizeof(int32_t), false);
    ScopedPoolBuf b_nbr(st, size_t(std::max(1, ne)) * sizeof(int32_t), false);
    ScopedPoolBuf b_cv(st, size_t(std::max(1, ncv)) * sizeof(int32_t), false);
    ScopedPoolBuf b_nrm(st, size_t(nv) * 3 * sizeof(float), false);
    ScopedPoolBuf b_fix(st, size_t(nv), false);
    ScopedPoolBuf b_ori(st, size_t(nv) * 3 * sizeof(float), false);
    ScopedPoolBuf b_pos(st, (d->mode == 1 ? size_t(nv) * 3 * sizeof(float) : 16), false);
    if (!b_row || !b_nbr || !b_cv || !b_nrm || !b_fix || !b_ori || !b_pos) return -11;

    std::memcpy([b_row.buf contents], csr_row_ptr, size_t(nv + 1) * sizeof(int32_t));
    if (ne > 0) std::memcpy([b_nbr.buf contents], csr_nbrs, size_t(ne) * sizeof(int32_t));
    if (ncv > 0) std::memcpy([b_cv.buf contents], color_verts, size_t(ncv) * sizeof(int32_t));
    std::memcpy([b_nrm.buf contents], normals, size_t(nv) * 3 * sizeof(float));
    if (fixed_mask) std::memcpy([b_fix.buf contents], fixed_mask, size_t(nv));
    else std::memset([b_fix.buf contents], 0, size_t(nv));
    std::memcpy([b_ori.buf contents], inout_orient, size_t(nv) * 3 * sizeof(float));
    if (d->mode == 1) std::memcpy([b_pos.buf contents], inout_pos, size_t(nv) * 3 * sizeof(float));

    struct RetopoP { int32_t nv, c0, cnt; float scale, inv_scale, damp; };
    const float sc = std::max(1e-6f, d->scale);
    const float isc = (d->inv_scale > 0.0f) ? d->inv_scale : (1.0f / sc);
    const float damp = std::clamp(d->damping, 0.1f, 1.0f);

    id<MTLCommandBuffer> cmd = [st.queue commandBuffer];
    id<MTLComputeCommandEncoder> enc = cmd ? [cmd computeCommandEncoder] : nil;
    if (!enc) return -13;
    for (int32_t it = 0; it < d->iterations; ++it) {
      for (int32_t c = 0; c < d->num_colors; ++c) {
        const int32_t c0 = color_offsets[c], cnt = color_offsets[c + 1] - c0;
        if (cnt <= 0) continue;
        RetopoP P{nv, c0, cnt, sc, isc, damp};
        [enc setBuffer:b_row.buf offset:0 atIndex:0];
        [enc setBuffer:b_nbr.buf offset:0 atIndex:1];
        [enc setBuffer:b_cv.buf offset:0 atIndex:2];
        [enc setBuffer:b_nrm.buf offset:0 atIndex:3];
        [enc setBuffer:b_fix.buf offset:0 atIndex:4];
        [enc setBuffer:b_ori.buf offset:0 atIndex:5];
        if (d->mode == 0) {
          [enc setBytes:&P length:sizeof(P) atIndex:6];
          dispatch_1d(enc, st.pso_retopo_orient, uint32_t(cnt));
        }
        else {
          [enc setBuffer:b_pos.buf offset:0 atIndex:6];
          [enc setBytes:&P length:sizeof(P) atIndex:7];
          dispatch_1d(enc, st.pso_retopo_pos, uint32_t(cnt));
        }
      }
    }
    [enc endEncoding];
    [cmd commit];
    [cmd waitUntilCompleted];
    if ([cmd status] != MTLCommandBufferStatusCompleted) return -14;

    if (d->mode == 0) std::memcpy(inout_orient, [b_ori.buf contents], size_t(nv) * 3 * sizeof(float));
    else std::memcpy(inout_pos, [b_pos.buf contents], size_t(nv) * 3 * sizeof(float));
    return ANGELO_GPUSIM_BACKEND_METAL;
  }
}

int32_t angelo_gpu_sim_metal_uv_pack(const AngeloUvPackDesc *d,
                                     const float *uv_tris,
                                     const int32_t *island_tri_offsets,
                                     const int32_t *island_order,
                                     float *out_transforms,
                                     float *out_efficiency)
{
  MetalSimState &st = get_state();
  if (!st.ready || !st.pso_uv_scan) return -10;
  std::lock_guard<std::mutex> lk(st.mtx);
  @autoreleasepool {
    const int32_t ni = d->num_islands;
    const int32_t res = std::clamp<int32_t>(d->grid_res, 64, 1024);
    const int32_t rot_steps = d->allow_rotate ? std::clamp<int32_t>(d->rotation_steps, 1, 16) : 1;
    const float margin = std::clamp(d->margin, 0.0f, 0.1f);
    const int32_t margin_px = std::max<int32_t>(0, int32_t(std::ceil(margin * float(res) * 0.5f)));
    const int32_t c_words = (res + 31) / 32;
    const int32_t step = (res >= 256) ? 2 : 1;

    double total_area = 0.0;
    float max_span = 1e-6f;
    std::vector<float> area_v(size_t(ni), 0.0f);
    for (int32_t i = 0; i < ni; ++i) {
      const int32_t t0 = island_tri_offsets[i], t1 = island_tri_offsets[i + 1];
      float mnu = 1e20f, mnv = 1e20f, mxu = -1e20f, mxv = -1e20f;
      double a = 0.0;
      for (int32_t t = t0; t < t1; ++t) {
        const float *tp = uv_tris + t * 6;
        a += 0.5 * std::fabs(double(tp[2] - tp[0]) * double(tp[5] - tp[1]) -
                             double(tp[4] - tp[0]) * double(tp[3] - tp[1]));
        for (int k = 0; k < 3; ++k) {
          mnu = std::min(mnu, tp[k * 2 + 0]); mnv = std::min(mnv, tp[k * 2 + 1]);
          mxu = std::max(mxu, tp[k * 2 + 0]); mxv = std::max(mxv, tp[k * 2 + 1]);
        }
      }
      area_v[i] = float(a);
      total_area += a;
      if (t1 > t0) max_span = std::max(max_span, std::max(mxu - mnu, mxv - mnv));
    }
    const float area_scale = (total_area > 1e-9) ? float(std::sqrt(0.88 / total_area)) : 1.0f;
    const float base_scale = std::min(area_scale, (1.0f - 2.0f * margin) / max_span);

    std::vector<int32_t> order(static_cast<size_t>(ni));
    for (int32_t i = 0; i < ni; ++i) order[i] = island_order ? island_order[i] : i;
    if (!island_order) {
      std::sort(order.begin(), order.end(), [&](int32_t a, int32_t b) { return area_v[a] > area_v[b]; });
    }

    const size_t bm_stride = size_t(res) * size_t(c_words);
    ScopedPoolBuf b_canvas(st, bm_stride * sizeof(uint32_t), false);
    ScopedPoolBuf b_bm(st, size_t(rot_steps) * bm_stride * sizeof(uint32_t), false);
    ScopedPoolBuf b_best(st, size_t(rot_steps) * sizeof(uint32_t), false);
    if (!b_canvas || !b_bm || !b_best) return -11;

    struct UvScanP { int32_t res, cw, bw, bh, bwords, step, mux, muy; };
    struct RotMeta {
      bool valid;
      float ang, mnu, mnv;
      int32_t bw, bh, bwords;
      uint32_t gx, gy;
    };
    float lo = base_scale * 0.15f, hi = base_scale * 1.15f, best_scale = lo;
    bool found_any = false;
    std::vector<float> best_xform(size_t(ni) * 4, 0.0f);
    std::vector<float> trial_xform(size_t(ni) * 4, 0.0f);
    std::vector<RotMeta> rmeta(static_cast<size_t>(rot_steps));

    for (int iter = 0; iter < 6; ++iter) {
      const float mid = (iter == 0) ? base_scale : (0.5f * (lo + hi));
      const float sc_px = mid * float(res);
      uint32_t *canvas = static_cast<uint32_t *>([b_canvas.buf contents]);
      std::memset(canvas, 0, bm_stride * sizeof(uint32_t));
      bool all_fit = true;
      int32_t max_ux = 0, max_uy = 0;

      for (int32_t idx = 0; idx < ni; ++idx) {
        const int32_t isl = order[idx];
        const int32_t t0 = island_tri_offsets[isl], t1 = island_tri_offsets[isl + 1];
        uint32_t *bms_base = static_cast<uint32_t *>([b_bm.buf contents]);
        uint32_t *bests = static_cast<uint32_t *>([b_best.buf contents]);
        int32_t valid_rots = 0;

        for (int32_t r = 0; r < rot_steps; ++r) {
          bests[r] = 0xFFFFFFFFu;
          rmeta[r].valid = false;
          const float ang = float(r) * (2.0f * kPi / float(rot_steps));
          const float ca = std::cos(ang), sa = std::sin(ang);
          float mnu = 1e20f, mnv = 1e20f, mxu = -1e20f, mxv = -1e20f;
          for (int32_t t = t0; t < t1; ++t) {
            const float *tp = uv_tris + t * 6;
            for (int k = 0; k < 3; ++k) {
              float ru = tp[k * 2] * ca - tp[k * 2 + 1] * sa;
              float rv = tp[k * 2] * sa + tp[k * 2 + 1] * ca;
              mnu = std::min(mnu, ru); mnv = std::min(mnv, rv);
              mxu = std::max(mxu, ru); mxv = std::max(mxv, rv);
            }
          }
          int32_t bw = std::clamp<int32_t>(int32_t(std::ceil((mxu - mnu) * sc_px)) + margin_px * 2 + 1, 1, res);
          int32_t bh = std::clamp<int32_t>(int32_t(std::ceil((mxv - mnv) * sc_px)) + margin_px * 2 + 1, 1, res);
          if (bw > res || bh > res) continue;
          int32_t bwords = (bw + 31) / 32;
          uint32_t *bm = bms_base + size_t(r) * bm_stride;
          std::memset(bm, 0, size_t(bh) * size_t(bwords) * sizeof(uint32_t));
          for (int32_t t = t0; t < t1; ++t) {
            const float *tp = uv_tris + t * 6;
            float px[3], py[3];
            for (int k = 0; k < 3; ++k) {
              float ru = tp[k * 2] * ca - tp[k * 2 + 1] * sa;
              float rv = tp[k * 2] * sa + tp[k * 2 + 1] * ca;
              px[k] = (ru - mnu) * sc_px + float(margin_px);
              py[k] = (rv - mnv) * sc_px + float(margin_px);
            }
            int32_t x0 = std::max<int32_t>(0, int32_t(std::floor(std::min({px[0], px[1], px[2]}))) - margin_px);
            int32_t x1 = std::min<int32_t>(bw - 1, int32_t(std::ceil(std::max({px[0], px[1], px[2]}))) + margin_px);
            int32_t y0 = std::max<int32_t>(0, int32_t(std::floor(std::min({py[0], py[1], py[2]}))) - margin_px);
            int32_t y1 = std::min<int32_t>(bh - 1, int32_t(std::ceil(std::max({py[0], py[1], py[2]}))) + margin_px);
            const float area = (px[1] - px[0]) * (py[2] - py[0]) - (py[1] - py[0]) * (px[2] - px[0]);
            const float pad_e = float(margin_px) + 0.75f;
            const float e0l = std::hypot(px[1] - px[0], py[1] - py[0]);
            const float e1l = std::hypot(px[2] - px[1], py[2] - py[1]);
            const float e2l = std::hypot(px[0] - px[2], py[0] - py[2]);
            const float sgn = (area >= 0.0f) ? 1.0f : -1.0f;
            const bool use_tri = (std::fabs(area) > 1e-4f);
            for (int32_t y = y0; y <= y1; ++y) {
              const float fy = float(y) + 0.5f;
              for (int32_t x = x0; x <= x1; ++x) {
                if (use_tri) {
                  const float fx = float(x) + 0.5f;
                  const float c0 = ((px[1] - px[0]) * (fy - py[0]) - (py[1] - py[0]) * (fx - px[0])) * sgn;
                  const float c1 = ((px[2] - px[1]) * (fy - py[1]) - (py[2] - py[1]) * (fx - px[1])) * sgn;
                  const float c2 = ((px[0] - px[2]) * (fy - py[2]) - (py[0] - py[2]) * (fx - px[2])) * sgn;
                  if (c0 < -pad_e * e0l || c1 < -pad_e * e1l || c2 < -pad_e * e2l) continue;
                }
                bm[size_t(y) * size_t(bwords) + size_t(x >> 5)] |= (1u << (x & 31));
              }
            }
          }
          rmeta[r] = {true, ang, mnu, mnv, bw, bh, bwords, uint32_t((res - bw) / step + 1), uint32_t((res - bh) / step + 1)};
          ++valid_rots;
        }
        if (valid_rots == 0) {
          all_fit = false;
          break;
        }
        id<MTLCommandBuffer> cmd = [st.queue commandBuffer];
        id<MTLComputeCommandEncoder> enc = cmd ? [cmd computeCommandEncoder] : nil;
        if (!enc) return -13;
        for (int32_t r = 0; r < rot_steps; ++r) {
          if (!rmeta[r].valid) continue;
          UvScanP P{res, c_words, rmeta[r].bw, rmeta[r].bh, rmeta[r].bwords, step, max_ux, max_uy};
          [enc setBuffer:b_canvas.buf offset:0 atIndex:0];
          [enc setBuffer:b_bm.buf offset:size_t(r) * bm_stride * sizeof(uint32_t) atIndex:1];
          [enc setBuffer:b_best.buf offset:size_t(r) * sizeof(uint32_t) atIndex:2];
          [enc setBytes:&P length:sizeof(P) atIndex:3];
          dispatch_2d(enc, st.pso_uv_scan, rmeta[r].gx, rmeta[r].gy);
        }
        [enc endEncoding];
        [cmd commit];
        [cmd waitUntilCompleted];
        if ([cmd status] != MTLCommandBufferStatusCompleted) return -14;

        uint32_t win_key = 0xFFFFFFFFu;
        int32_t win_r = -1;
        for (int32_t r = 0; r < rot_steps; ++r) {
          if (rmeta[r].valid && bests[r] < win_key) {
            win_key = bests[r];
            win_r = r;
          }
        }
        if (win_key == 0xFFFFFFFFu || win_r < 0) {
          all_fit = false;
          break;
        }
        const RotMeta &wm = rmeta[win_r];
        const uint32_t *win_bits = bms_base + size_t(win_r) * bm_stride;
        const float win_ang = wm.ang, win_mnu = wm.mnu, win_mnv = wm.mnv;
        const int32_t win_bw = wm.bw, win_bh = wm.bh, win_bwords = wm.bwords;
        const int32_t ox = int32_t(win_key & 0x3FFu);
        const int32_t oy = int32_t((win_key >> 10u) & 0x3FFu);
        const int32_t ws = ox >> 5, bs = ox & 31;
        for (int32_t y = 0; y < win_bh; ++y) {
          for (int32_t w = 0; w < win_bwords; ++w) {
            uint32_t m = win_bits[size_t(y) * size_t(win_bwords) + size_t(w)];
            if (!m) continue;
            if (bs == 0) canvas[size_t(oy + y) * size_t(c_words) + size_t(ws + w)] |= m;
            else {
              canvas[size_t(oy + y) * size_t(c_words) + size_t(ws + w)] |= (m << uint32_t(bs));
              if (ws + w + 1 < c_words)
                canvas[size_t(oy + y) * size_t(c_words) + size_t(ws + w + 1)] |= (m >> uint32_t(32 - bs));
            }
          }
        }
        max_ux = std::max(max_ux, ox + win_bw);
        max_uy = std::max(max_uy, oy + win_bh);
        const float inv_res = 1.0f / float(res);
        trial_xform[isl * 4 + 0] = float(ox + margin_px) * inv_res - win_mnu * mid;
        trial_xform[isl * 4 + 1] = float(oy + margin_px) * inv_res - win_mnv * mid;
        trial_xform[isl * 4 + 2] = win_ang;
        trial_xform[isl * 4 + 3] = mid;
      }
      if (all_fit) {
        found_any = true; best_scale = mid; best_xform = trial_xform; lo = mid;
      }
      else {
        hi = mid;
      }
    }
    if (!found_any) return -15;
    std::memcpy(out_transforms, best_xform.data(), size_t(ni) * 4 * sizeof(float));
    if (out_efficiency) *out_efficiency = std::clamp(float(total_area * double(best_scale) * double(best_scale)), 0.0f, 1.0f);
    return ANGELO_GPUSIM_BACKEND_METAL;
  }
}

int32_t angelo_gpu_sim_metal_proc_dag(const AngeloProcDagOpDesc *d,
                                      const float *in_a,
                                      const float *in_b,
                                      float *out_buf)
{
  MetalSimState &st = get_state();
  if (!st.ready || !st.pso_proc_dag) return -10;
  std::lock_guard<std::mutex> lk(st.mtx);
  @autoreleasepool {
    if ((d->op_kind == ANGELO_PROCDAG_WARP || d->op_kind == ANGELO_PROCDAG_SLOPE_BLUR ||
         d->op_kind == ANGELO_PROCDAG_BLEND) &&
        (!in_a || !in_b))
    {
      return -2;
    }
    if ((d->op_kind == ANGELO_PROCDAG_LEVELS || d->op_kind == ANGELO_PROCDAG_HISTOGRAM_SCAN ||
         d->op_kind == ANGELO_PROCDAG_HEIGHT_TO_NORMAL || d->op_kind == ANGELO_PROCDAG_HEIGHT_TO_AO) &&
        !in_a)
    {
      return -2;
    }
    const int32_t res = d->resolution;
    const size_t n2 = size_t(res) * size_t(res);
    const size_t out_bytes = (d->op_kind == ANGELO_PROCDAG_HEIGHT_TO_NORMAL) ? (n2 * 3 * sizeof(float)) : (n2 * sizeof(float));
    ScopedPoolBuf b_a(st, in_a ? n2 * sizeof(float) : 16, false);
    ScopedPoolBuf b_b(st, in_b ? n2 * sizeof(float) : 16, false);
    ScopedPoolBuf b_out(st, out_bytes, false);
    if (!b_a || !b_b || !b_out) return -11;
    if (in_a) std::memcpy([b_a.buf contents], in_a, n2 * sizeof(float));
    else std::memset([b_a.buf contents], 0, 16);
    if (in_b) std::memcpy([b_b.buf contents], in_b, n2 * sizeof(float));
    else std::memset([b_b.buf contents], 0, 16);

    struct ProcDagP {
      int32_t op_kind, res;
      uint32_t seed;
      int32_t octaves, blend_mode;
      uint32_t input_flags;
      float scale, p0, p1, p2, p3, p4;
    } P{d->op_kind, res, uint32_t(d->seed), d->octaves, d->blend_mode,
        (in_a ? 1u : 0u) | (in_b ? 2u : 0u), d->scale,
        d->param0, d->param1, d->param2, d->param3, d->param4};

    id<MTLCommandBuffer> cmd = [st.queue commandBuffer];
    id<MTLComputeCommandEncoder> enc = cmd ? [cmd computeCommandEncoder] : nil;
    if (!enc) return -13;
    [enc setBuffer:b_a.buf offset:0 atIndex:0];
    [enc setBuffer:b_b.buf offset:0 atIndex:1];
    [enc setBuffer:b_out.buf offset:0 atIndex:2];
    [enc setBytes:&P length:sizeof(P) atIndex:3];
    dispatch_2d(enc, st.pso_proc_dag, uint32_t(res), uint32_t(res));
    [enc endEncoding];
    [cmd commit];
    [cmd waitUntilCompleted];
    if ([cmd status] != MTLCommandBufferStatusCompleted) return -14;

    std::memcpy(out_buf, [b_out.buf contents], out_bytes);
    return ANGELO_GPUSIM_BACKEND_METAL;
  }
}

int32_t angelo_gpu_sim_metal_whitewater(const AngeloWhitewaterDesc *d,
                                        const float *liq_pos,
                                        const float *liq_vel,
                                        float *out_ww_pos,
                                        float *out_ww_vel,
                                        int32_t *out_ww_type,
                                        float *out_ww_life,
                                        int32_t *out_ww_count)
{
  MetalSimState &st = get_state();
  if (!st.ready || !st.pso_whitewater) return -10;
  std::lock_guard<std::mutex> lk(st.mtx);
  @autoreleasepool {
    const int32_t np = d->num_liquid;
    const float h = std::max(0.02f, d->h);
    const float inv_h = 1.0f / h;
    std::vector<int32_t> head(kHashSize, -1);
    std::vector<int32_t> next_p(size_t(np), -1);
    auto safe_cell = [](float v, float ih) -> int32_t {
      if (!std::isfinite(v) || !std::isfinite(ih)) return 0;
      float s = v * ih;
      if (!std::isfinite(s)) return 0;
      return static_cast<int32_t>(std::max(-100000.0f, std::min(100000.0f, std::floor(s))));
    };
    for (int32_t i = 0; i < np; ++i) {
      int32_t cx = safe_cell(liq_pos[i * 3 + 0], inv_h);
      int32_t cy = safe_cell(liq_pos[i * 3 + 1], inv_h);
      int32_t cz = safe_cell(liq_pos[i * 3 + 2], inv_h);
      uint32_t b = (uint32_t(cx) * 73856093u ^ uint32_t(cy) * 19349663u ^ uint32_t(cz) * 83492791u) & (kHashSize - 1u);
      next_p[i] = head[b];
      head[b] = i;
    }
    ScopedPoolBuf b_pos(st, size_t(np) * 3 * sizeof(float), false);
    ScopedPoolBuf b_vel(st, size_t(np) * 3 * sizeof(float), false);
    ScopedPoolBuf b_head(st, kHashSize * sizeof(int32_t), false);
    ScopedPoolBuf b_next(st, size_t(np) * sizeof(int32_t), false);
    ScopedPoolBuf b_score(st, size_t(np) * sizeof(float), false);
    ScopedPoolBuf b_kind(st, size_t(np) * sizeof(int32_t), false);
    ScopedPoolBuf b_nrm(st, size_t(np) * 3 * sizeof(float), false);
    if (!b_pos.buf || !b_vel.buf || !b_head.buf || !b_next.buf || !b_score.buf || !b_kind.buf || !b_nrm.buf) {
      return -12;
    }
    std::memcpy([b_pos.buf contents], liq_pos, size_t(np) * 3 * sizeof(float));
    std::memcpy([b_vel.buf contents], liq_vel, size_t(np) * 3 * sizeof(float));
    std::memcpy([b_head.buf contents], head.data(), kHashSize * sizeof(int32_t));
    std::memcpy([b_next.buf contents], next_p.data(), size_t(np) * sizeof(int32_t));

    struct WwP {
      int32_t np;
      float h, inv_h, h2, ta_lo, ta_hi, wc_lo, wc_hi, ke_lo, ke_hi;
    } P{np, h, inv_h, h * h,
        std::max(0.05f, d->trapped_air_thresh), std::max(0.05f, d->trapped_air_thresh) * 2.6f,
        std::max(0.05f, d->wave_crest_thresh), std::max(0.05f, d->wave_crest_thresh) * 2.5f,
        std::max(0.05f, d->kinetic_thresh), std::max(0.05f, d->kinetic_thresh) * 3.0f};

    id<MTLCommandBuffer> cmd = [st.queue commandBuffer];
    id<MTLComputeCommandEncoder> enc = cmd ? [cmd computeCommandEncoder] : nil;
    if (!enc) return -13;
    [enc setBuffer:b_pos.buf offset:0 atIndex:0];
    [enc setBuffer:b_vel.buf offset:0 atIndex:1];
    [enc setBuffer:b_head.buf offset:0 atIndex:2];
    [enc setBuffer:b_next.buf offset:0 atIndex:3];
    [enc setBuffer:b_score.buf offset:0 atIndex:4];
    [enc setBuffer:b_kind.buf offset:0 atIndex:5];
    [enc setBuffer:b_nrm.buf offset:0 atIndex:6];
    [enc setBytes:&P length:sizeof(P) atIndex:7];
    dispatch_1d(enc, st.pso_whitewater, uint32_t(np));
    [enc endEncoding];
    [cmd commit];
    [cmd waitUntilCompleted];
    if ([cmd status] != MTLCommandBufferStatusCompleted) return -14;

    const float *scores = static_cast<const float *>([b_score.buf contents]);
    const int32_t *kinds = static_cast<const int32_t *>([b_kind.buf contents]);
    const float *nrms = static_cast<const float *>([b_nrm.buf contents]);
    int32_t count = 0;
    const int32_t max_ww = d->max_whitewater;
    const float dt = std::max(1e-4f, d->dt);
    const int32_t steps = std::max(1, std::min(16, d->advect_steps));
    const float drag = std::max(0.0f, std::min(1.0f, d->drag));
    const float buoy = std::max(0.0f, d->foam_buoyancy);
    for (int32_t i = 0; i < np && count < max_ww; ++i) {
      float sc = scores[i];
      if (sc < 0.08f) continue;
      int32_t n_emit = std::min(max_ww - count, std::max(1, int32_t(std::round(sc * 3.0f))));
      for (int32_t k = 0; k < n_emit; ++k) {
        uint32_t hs = uint32_t(i * 2654435761u) ^ uint32_t((k + 1) * 2246822519u);
        float px = liq_pos[i * 3 + 0] + ((float(hs & 1023u) / 1023.0f) - 0.5f) * h * 0.45f + nrms[i * 3 + 0] * (h * 0.12f);
        float py = liq_pos[i * 3 + 1] + ((float((hs >> 10) & 1023u) / 1023.0f) - 0.5f) * h * 0.45f + nrms[i * 3 + 1] * (h * 0.12f);
        float pz = liq_pos[i * 3 + 2] + ((float((hs >> 20) & 1023u) / 1023.0f) - 0.5f) * h * 0.35f + nrms[i * 3 + 2] * (h * 0.12f);
        float vx = liq_vel[i * 3 + 0] + nrms[i * 3 + 0] * (0.25f * sc);
        float vy = liq_vel[i * 3 + 1] + nrms[i * 3 + 1] * (0.25f * sc);
        float vz = liq_vel[i * 3 + 2] + nrms[i * 3 + 2] * (0.35f * sc);
        int32_t kind = kinds[i];
        for (int32_t s = 0; s < steps; ++s) {
          if (kind == 1) { vz -= 9.81f * dt; vx *= (1.0f - drag * 0.15f); vy *= (1.0f - drag * 0.15f); }
          else if (kind == 2) { vz += buoy * 4.5f * dt; vx *= (1.0f - drag * 0.45f); vy *= (1.0f - drag * 0.45f); }
          else { vx *= (1.0f - drag * 0.35f); vy *= (1.0f - drag * 0.35f); vz *= (1.0f - drag * 0.65f); }
          px = std::max(d->domain_min[0], std::min(d->domain_max[0], px + vx * dt));
          py = std::max(d->domain_min[1], std::min(d->domain_max[1], py + vy * dt));
          pz = std::max(d->domain_min[2], std::min(d->domain_max[2], pz + vz * dt));
        }
        out_ww_pos[count * 3 + 0] = px; out_ww_pos[count * 3 + 1] = py; out_ww_pos[count * 3 + 2] = pz;
        out_ww_vel[count * 3 + 0] = vx; out_ww_vel[count * 3 + 1] = vy; out_ww_vel[count * 3 + 2] = vz;
        out_ww_type[count] = kind;
        out_ww_life[count] = std::max(0.0f, std::min(1.0f, 0.35f + 0.65f * sc));
        ++count;
      }
    }
    *out_ww_count = count;
    return ANGELO_GPUSIM_BACKEND_METAL;
  }
}

int32_t angelo_gpu_sim_metal_pbr_dirty_tiles(const AngeloPbrDirtyTilesDesc *d,
                                             const int32_t *dirty_tiles,
                                             const AngeloPbrLayerDesc *layers,
                                             const float *curv_map,
                                             const float *ao_map,
                                             const float *thick_map,
                                             const float *world_up_map,
                                             const float *paint_rgba_stack,
                                             const float *paint_rmh_stack,
                                             float *inout_color_rgb,
                                             float *inout_rough,
                                             float *inout_metal,
                                             float *inout_height,
                                             float *inout_normal_rgb)
{
  MetalSimState &st = get_state();
  if (!st.ready || !st.pso_pbr_tiles || !st.pso_pbr_normals) return -10;
  std::lock_guard<std::mutex> lk(st.mtx);
  @autoreleasepool {
    const int32_t res = d->resolution;
    const int32_t ts = std::max(16, d->tile_size);
    const int32_t tiles_per_side = (res + ts - 1) / ts;
    std::vector<uint8_t> dirty_seen(size_t(tiles_per_side) * size_t(tiles_per_side), 0);
    std::vector<uint8_t> norm_seen(size_t(tiles_per_side) * size_t(tiles_per_side), 0);
    std::vector<int32_t> valid_dt, norm_dt;
    valid_dt.reserve(size_t(d->num_dirty_tiles) * 2);
    for (int32_t i = 0; i < d->num_dirty_tiles; ++i) {
      int32_t tx = dirty_tiles[i * 2 + 0], ty = dirty_tiles[i * 2 + 1];
      if (tx < 0 || ty < 0 || tx >= tiles_per_side || ty >= tiles_per_side) continue;
      size_t k = size_t(ty) * size_t(tiles_per_side) + size_t(tx);
      if (!dirty_seen[k]) {
        dirty_seen[k] = 1;
        valid_dt.push_back(tx);
        valid_dt.push_back(ty);
        for (int32_t oy = -1; oy <= 1; ++oy) {
          for (int32_t ox = -1; ox <= 1; ++ox) {
            int32_t nx = tx + ox, ny = ty + oy;
            if (nx < 0 || ny < 0 || nx >= tiles_per_side || ny >= tiles_per_side) continue;
            size_t nk = size_t(ny) * size_t(tiles_per_side) + size_t(nx);
            if (!norm_seen[nk]) {
              norm_seen[nk] = 1;
              norm_dt.push_back(nx);
              norm_dt.push_back(ny);
            }
          }
        }
      }
    }
    const int32_t n_tiles = static_cast<int32_t>(valid_dt.size() / 2);
    const int32_t n_norm_tiles = static_cast<int32_t>(norm_dt.size() / 2);
    if (n_tiles < 1) return ANGELO_GPUSIM_BACKEND_METAL;
    const size_t n_px = size_t(res) * size_t(res);
    const size_t s_bytes = n_px * sizeof(float);
    const size_t rgb_bytes = n_px * 3 * sizeof(float);
    const size_t paint_bytes = (d->num_paint_slots > 0) ? (size_t(d->num_paint_slots) * n_px * 4 * sizeof(float)) : 16;

    ScopedPoolBuf b_dt(st, size_t(n_tiles) * 2 * sizeof(int32_t), false);
    ScopedPoolBuf b_nt(st, (inout_normal_rgb && n_norm_tiles > 0) ? (size_t(n_norm_tiles) * 2 * sizeof(int32_t)) : 16, false);
    ScopedPoolBuf b_lay(st, size_t(d->num_layers) * sizeof(AngeloPbrLayerDesc), false);
    ScopedPoolBuf b_curv(st, curv_map ? s_bytes : 16, false);
    ScopedPoolBuf b_ao(st, ao_map ? s_bytes : 16, false);
    ScopedPoolBuf b_thk(st, thick_map ? s_bytes : 16, false);
    ScopedPoolBuf b_wup(st, world_up_map ? s_bytes : 16, false);
    ScopedPoolBuf b_prgba(st, (paint_rgba_stack && d->num_paint_slots > 0) ? paint_bytes : 16, false);
    ScopedPoolBuf b_prmh(st, (paint_rmh_stack && d->num_paint_slots > 0) ? paint_bytes : 16, false);
    ScopedPoolBuf b_col(st, rgb_bytes, false);
    ScopedPoolBuf b_rgh(st, s_bytes, false);
    ScopedPoolBuf b_mtl(st, s_bytes, false);
    ScopedPoolBuf b_hgt(st, s_bytes, false);
    ScopedPoolBuf b_nrm(st, inout_normal_rgb ? rgb_bytes : 16, false);
    if (!b_dt.buf || !b_nt.buf || !b_lay.buf || !b_curv.buf || !b_ao.buf || !b_thk.buf || !b_wup.buf ||
        !b_prgba.buf || !b_prmh.buf || !b_col.buf || !b_rgh.buf || !b_mtl.buf || !b_hgt.buf || !b_nrm.buf) {
      return -12;
    }
    std::memcpy([b_dt.buf contents], valid_dt.data(), size_t(n_tiles) * 2 * sizeof(int32_t));
    if (inout_normal_rgb && n_norm_tiles > 0) {
      std::memcpy([b_nt.buf contents], norm_dt.data(), size_t(n_norm_tiles) * 2 * sizeof(int32_t));
    }
    std::memcpy([b_lay.buf contents], layers, size_t(d->num_layers) * sizeof(AngeloPbrLayerDesc));
    if (curv_map) std::memcpy([b_curv.buf contents], curv_map, s_bytes);
    if (ao_map) std::memcpy([b_ao.buf contents], ao_map, s_bytes);
    if (thick_map) std::memcpy([b_thk.buf contents], thick_map, s_bytes);
    if (world_up_map) std::memcpy([b_wup.buf contents], world_up_map, s_bytes);
    if (paint_rgba_stack && d->num_paint_slots > 0) std::memcpy([b_prgba.buf contents], paint_rgba_stack, paint_bytes);
    if (paint_rmh_stack && d->num_paint_slots > 0) std::memcpy([b_prmh.buf contents], paint_rmh_stack, paint_bytes);
    std::memcpy([b_col.buf contents], inout_color_rgb, rgb_bytes);
    std::memcpy([b_rgh.buf contents], inout_rough, s_bytes);
    std::memcpy([b_mtl.buf contents], inout_metal, s_bytes);
    std::memcpy([b_hgt.buf contents], inout_height, s_bytes);
    if (inout_normal_rgb) std::memcpy([b_nrm.buf contents], inout_normal_rgb, rgb_bytes);

    struct PbrTP {
      int32_t res, tile_size, num_dirty_tiles, num_layers, num_paint_slots;
      uint32_t map_flags;
      float base_r, base_g, base_b, base_rough, base_metal, base_height, normal_strength;
    } P{res, ts, n_tiles, d->num_layers, d->num_paint_slots,
        (curv_map ? 1u : 0u) | (ao_map ? 2u : 0u) | (thick_map ? 4u : 0u) | (world_up_map ? 8u : 0u) |
        ((paint_rgba_stack && d->num_paint_slots > 0) ? 16u : 0u) |
        ((paint_rmh_stack && d->num_paint_slots > 0) ? 32u : 0u),
        d->base_rgb[0], d->base_rgb[1], d->base_rgb[2],
        d->base_rough, d->base_metal, d->base_height, d->normal_strength};

    id<MTLCommandBuffer> cmd = [st.queue commandBuffer];
    id<MTLComputeCommandEncoder> enc = cmd ? [cmd computeCommandEncoder] : nil;
    if (!enc) return -13;
    [enc setComputePipelineState:st.pso_pbr_tiles];
    [enc setBuffer:b_dt.buf offset:0 atIndex:0];
    [enc setBuffer:b_lay.buf offset:0 atIndex:1];
    [enc setBuffer:b_curv.buf offset:0 atIndex:2];
    [enc setBuffer:b_ao.buf offset:0 atIndex:3];
    [enc setBuffer:b_thk.buf offset:0 atIndex:4];
    [enc setBuffer:b_wup.buf offset:0 atIndex:5];
    [enc setBuffer:b_prgba.buf offset:0 atIndex:6];
    [enc setBuffer:b_prmh.buf offset:0 atIndex:7];
    [enc setBuffer:b_col.buf offset:0 atIndex:8];
    [enc setBuffer:b_rgh.buf offset:0 atIndex:9];
    [enc setBuffer:b_mtl.buf offset:0 atIndex:10];
    [enc setBuffer:b_hgt.buf offset:0 atIndex:11];
    [enc setBytes:&P length:sizeof(P) atIndex:12];
    [enc dispatchThreads:MTLSizeMake(uint32_t(ts), uint32_t(ts), uint32_t(n_tiles))
        threadsPerThreadgroup:MTLSizeMake(16, 16, 1)];
    if (inout_normal_rgb && n_norm_tiles > 0) {
      PbrTP PN = P;
      PN.num_dirty_tiles = n_norm_tiles;
      [enc setComputePipelineState:st.pso_pbr_normals];
      [enc setBuffer:b_nt.buf offset:0 atIndex:0];
      [enc setBuffer:b_hgt.buf offset:0 atIndex:1];
      [enc setBuffer:b_nrm.buf offset:0 atIndex:2];
      [enc setBytes:&PN length:sizeof(PN) atIndex:3];
      [enc dispatchThreads:MTLSizeMake(uint32_t(ts), uint32_t(ts), uint32_t(n_norm_tiles))
          threadsPerThreadgroup:MTLSizeMake(16, 16, 1)];
    }
    [enc endEncoding];
    [cmd commit];
    [cmd waitUntilCompleted];
    if ([cmd status] != MTLCommandBufferStatusCompleted) return -14;

    /* Copy back ONLY validated dirty tile spans and disjoint normal tiles. */
    const float *rc = static_cast<const float *>([b_col.buf contents]);
    const float *rr = static_cast<const float *>([b_rgh.buf contents]);
    const float *rm = static_cast<const float *>([b_mtl.buf contents]);
    const float *rh = static_cast<const float *>([b_hgt.buf contents]);
    const float *rn = inout_normal_rgb ? static_cast<const float *>([b_nrm.buf contents]) : nullptr;
    for (int32_t ti = 0; ti < n_tiles; ++ti) {
      int32_t x0 = std::max(0, valid_dt[ti * 2 + 0] * ts);
      int32_t y0 = std::max(0, valid_dt[ti * 2 + 1] * ts);
      int32_t x1 = std::min(res, x0 + ts);
      int32_t y1 = std::min(res, y0 + ts);
      if (x0 >= x1 || y0 >= y1) continue;
      for (int32_t y = y0; y < y1; ++y) {
        size_t off = size_t(y) * size_t(res) + size_t(x0);
        size_t w = size_t(x1 - x0);
        std::memcpy(inout_color_rgb + off * 3, rc + off * 3, w * 3 * sizeof(float));
        std::memcpy(inout_rough + off, rr + off, w * sizeof(float));
        std::memcpy(inout_metal + off, rm + off, w * sizeof(float));
        std::memcpy(inout_height + off, rh + off, w * sizeof(float));
      }
    }
    if (rn) {
      for (int32_t ti = 0; ti < n_norm_tiles; ++ti) {
        int32_t nx0 = std::max(0, norm_dt[ti * 2 + 0] * ts);
        int32_t ny0 = std::max(0, norm_dt[ti * 2 + 1] * ts);
        int32_t nx1 = std::min(res, nx0 + ts);
        int32_t ny1 = std::min(res, ny0 + ts);
        if (nx0 >= nx1 || ny0 >= ny1) continue;
        for (int32_t y = ny0; y < ny1; ++y) {
          size_t off = size_t(y) * size_t(res) + size_t(nx0);
          std::memcpy(inout_normal_rgb + off * 3, rn + off * 3, size_t(nx1 - nx0) * 3 * sizeof(float));
        }
      }
    }
    return ANGELO_GPUSIM_BACKEND_METAL;
  }
}

int32_t angelo_gpu_sim_metal_snow_tracks(const AngeloSnowTracksDesc *d,
                                         const int32_t *dirty_tiles,
                                         const AngeloSnowStamp *stamps,
                                         const float *base_height,
                                         float *inout_state_rgba)
{
  if (!d || !inout_state_rgba || d->res < 16 || d->res > 4096) return -1;
  auto &st = get_state();
  if (!st.ready || !st.pso_snow_press || !st.pso_snow_slump || !st.pso_snow_refill) return -10;
  std::lock_guard<std::mutex> lk(st.mtx);
  @autoreleasepool {
    const int32_t res = d->res;
    const int32_t ts = std::max(8, std::min(128, d->tile_size > 0 ? d->tile_size : 32));
    const int32_t grid_tiles = (res + ts - 1) / ts;
    std::vector<int32_t> valid_dt;
    if (dirty_tiles && d->num_dirty_tiles > 0) {
      std::vector<uint8_t> seen(size_t(grid_tiles) * size_t(grid_tiles), 0u);
      for (int32_t i = 0; i < d->num_dirty_tiles; ++i) {
        int32_t tx = dirty_tiles[i * 2 + 0], ty = dirty_tiles[i * 2 + 1];
        if (tx < 0 || ty < 0 || tx >= grid_tiles || ty >= grid_tiles) continue;
        size_t k = size_t(ty) * size_t(grid_tiles) + size_t(tx);
        if (!seen[k]) { seen[k] = 1u; valid_dt.push_back(tx); valid_dt.push_back(ty); }
      }
    }
    else {
      for (int32_t ty = 0; ty < grid_tiles; ++ty)
        for (int32_t tx = 0; tx < grid_tiles; ++tx) { valid_dt.push_back(tx); valid_dt.push_back(ty); }
    }
    const int32_t n_tiles = int32_t(valid_dt.size() / 2u);
    if (n_tiles < 1) return ANGELO_GPUSIM_BACKEND_METAL;

    if (d->num_stamps > 256) return -2;
    const int32_t n_stamps = (stamps && d->num_stamps > 0) ? d->num_stamps : 0;
    const int32_t slump_steps = std::max(0, std::min(8, d->slump_steps));
    const float refill = std::max(0.0f, std::min(1.0f, d->refill_amount));
    const size_t n_px = size_t(res) * size_t(res);
    const size_t st_bytes = n_px * 4u * sizeof(float);
    const size_t dt_bytes = size_t(n_tiles) * 2u * sizeof(int32_t);
    const size_t stamp_bytes = std::max<size_t>(sizeof(AngeloSnowStamp), size_t(n_stamps) * sizeof(AngeloSnowStamp));
    const size_t bh_bytes = base_height ? (n_px * sizeof(float)) : 16u;

    ScopedPoolBuf b_dt(st, dt_bytes), b_stamps(st, stamp_bytes), b_base(st, bh_bytes);
    ScopedPoolBuf b_a(st, st_bytes), b_b(st, st_bytes);
    if (!b_dt.buf || !b_stamps.buf || !b_base.buf || !b_a.buf || !b_b.buf) return -12;

    std::memcpy([b_dt.buf contents], valid_dt.data(), dt_bytes);
    if (n_stamps > 0) std::memcpy([b_stamps.buf contents], stamps, size_t(n_stamps) * sizeof(AngeloSnowStamp));
    if (base_height) std::memcpy([b_base.buf contents], base_height, n_px * sizeof(float));
    std::memcpy([b_a.buf contents], inout_state_rgba, st_bytes);
    std::memcpy([b_b.buf contents], inout_state_rgba, st_bytes);

    float wx = d->wind_xy[0], wy = d->wind_xy[1];
    float wl = std::sqrt(wx * wx + wy * wy);
    if (wl < 1e-5f) { wx = 0.93f; wy = 0.37f; wl = 1.0f; }
    struct SnowTP {
      int32_t res, tile_size, num_tiles, num_stamps, has_base;
      float center_x, center_y, area_size, wind_x, wind_y, refill, wetness, repose_scale;
    } P{res, ts, n_tiles, n_stamps, base_height ? 1 : 0,
        d->area_center_xy[0], d->area_center_xy[1], std::max(0.1f, d->area_size_m),
        wx / wl, wy / wl, refill, std::max(0.0f, std::min(1.0f, d->snow_wetness)),
        std::max(0.4f, std::min(2.5f, d->repose_scale > 0.0f ? d->repose_scale : 1.0f))};

    id<MTLCommandBuffer> cmd = [st.queue commandBuffer];
    id<MTLComputeCommandEncoder> enc = cmd ? [cmd computeCommandEncoder] : nil;
    if (!enc) return -13;
    id<MTLBuffer> cur = b_a.buf, nxt = b_b.buf;
    const MTLSize grid = MTLSizeMake(uint32_t(ts), uint32_t(ts), uint32_t(n_tiles));
    const uint32_t max_tg = std::min<uint32_t>(
        256u,
        uint32_t(std::min({[st.pso_snow_press maxTotalThreadsPerThreadgroup],
                           [st.pso_snow_slump maxTotalThreadsPerThreadgroup],
                           [st.pso_snow_refill maxTotalThreadsPerThreadgroup]})));
    uint32_t tg_side = std::min<uint32_t>(16u, uint32_t(ts));
    while (tg_side > 1u && tg_side * tg_side > max_tg) {
      tg_side >>= 1u;
    }
    const MTLSize tpg = MTLSizeMake(tg_side, tg_side, 1u);

    if (n_stamps > 0) {
      [enc setComputePipelineState:st.pso_snow_press];
      [enc setBuffer:b_dt.buf offset:0 atIndex:0];
      [enc setBuffer:b_stamps.buf offset:0 atIndex:1];
      [enc setBuffer:b_base.buf offset:0 atIndex:2];
      [enc setBuffer:cur offset:0 atIndex:3];
      [enc setBytes:&P length:sizeof(P) atIndex:4];
      [enc dispatchThreads:grid threadsPerThreadgroup:tpg];
      if (slump_steps > 0 || refill > 1e-6f) {
        /* Sync untouched halo texels by starting nxt from updated cur only when sparse. */
        [enc endEncoding];
        [cmd commit];
        [cmd waitUntilCompleted];
        if ([cmd status] != MTLCommandBufferStatusCompleted) return -14;
        std::memcpy([nxt contents], [cur contents], st_bytes);
        cmd = [st.queue commandBuffer];
        enc = cmd ? [cmd computeCommandEncoder] : nil;
        if (!enc) return -13;
      }
    }
    for (int32_t s = 0; s < slump_steps; ++s) {
      [enc setComputePipelineState:st.pso_snow_slump];
      [enc setBuffer:b_dt.buf offset:0 atIndex:0];
      [enc setBuffer:b_base.buf offset:0 atIndex:1];
      [enc setBuffer:cur offset:0 atIndex:2];
      [enc setBuffer:nxt offset:0 atIndex:3];
      [enc setBytes:&P length:sizeof(P) atIndex:4];
      [enc dispatchThreads:grid threadsPerThreadgroup:tpg];
      std::swap(cur, nxt);
    }
    if (refill > 1e-6f) {
      [enc setComputePipelineState:st.pso_snow_refill];
      [enc setBuffer:b_dt.buf offset:0 atIndex:0];
      [enc setBuffer:cur offset:0 atIndex:1];
      [enc setBuffer:nxt offset:0 atIndex:2];
      [enc setBytes:&P length:sizeof(P) atIndex:3];
      [enc dispatchThreads:grid threadsPerThreadgroup:tpg];
      std::swap(cur, nxt);
    }
    [enc endEncoding];
    [cmd commit];
    [cmd waitUntilCompleted];
    if ([cmd status] != MTLCommandBufferStatusCompleted) return -14;

    const float *src = static_cast<const float *>([cur contents]);
    for (int32_t ti = 0; ti < n_tiles; ++ti) {
      int32_t x0 = std::max(0, valid_dt[ti * 2 + 0] * ts);
      int32_t y0 = std::max(0, valid_dt[ti * 2 + 1] * ts);
      int32_t x1 = std::min(res, x0 + ts);
      int32_t y1 = std::min(res, y0 + ts);
      for (int32_t y = y0; y < y1; ++y) {
        size_t off = (size_t(y) * size_t(res) + size_t(x0)) * 4u;
        std::memcpy(inout_state_rgba + off, src + off, size_t(x1 - x0) * 4u * sizeof(float));
      }
    }
    return ANGELO_GPUSIM_BACKEND_METAL;
  }
}

}  // extern "C"

#endif  /* __APPLE__ */
