/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later */

#ifdef __APPLE__

#import <Foundation/Foundation.h>
#import <Metal/Metal.h>

#include "angelo_gpu_sim_api.h"
#include "gpu_sim_metal_shaders.h"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <mutex>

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
  bool ready = false;
  std::mutex mtx;
};

static MetalSimState &get_state()
{
  static MetalSimState st;
  static std::once_flag once;
  std::call_once(once, []() {
    @autoreleasepool {
      st.dev = MTLCreateSystemDefaultDevice();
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

      st.ready = (st.pso_smoke_inject && st.pso_smoke_curl && st.pso_smoke_vort &&
                  st.pso_smoke_div && st.pso_smoke_jacobi && st.pso_smoke_grad &&
                  st.pso_smoke_advect && st.pso_pbf_clear && st.pso_pbf_predict &&
                  st.pso_pbf_lambda && st.pso_pbf_collide && st.pso_pbf_vel && st.pso_pbf_xsph &&
                  st.pso_ero_flux && st.pso_ero_water && st.pso_ero_advect &&
                  st.pso_ero_thermal && st.pso_ero_cliff && st.pso_ptex_pat && st.pso_ptex_nrm &&
                  st.pso_mpm_clear && st.pso_mpm_p2g && st.pso_mpm_grid && st.pso_mpm_g2p &&
                  st.pso_xpbd_strand && st.pso_crowd_rvo);
    }
  });
  return st;
}

static id<MTLBuffer> make_zero_buf(id<MTLDevice> dev, size_t bytes)
{
  size_t sz = std::max<size_t>(bytes, 16);
  id<MTLBuffer> b = [dev newBufferWithLength:sz options:MTLResourceStorageModeShared];
  if (b) {
    std::memset([b contents], 0, sz);
  }
  return b;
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
  MetalSimState &st = get_state();
  if (!st.ready) {
    return 0;
  }
  @autoreleasepool {
    if (name_out && name_cap > 0) {
      const char *nm = [[st.dev name] UTF8String];
      std::snprintf(name_out, size_t(name_cap), "%s", nm ? nm : "Apple Metal");
    }
    if (max_tpg_out) {
      *max_tpg_out = int32_t([st.pso_smoke_advect maxTotalThreadsPerThreadgroup]);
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

    id<MTLBuffer> b_u = make_zero_buf(st.dev, bytes);
    id<MTLBuffer> b_v = make_zero_buf(st.dev, bytes);
    id<MTLBuffer> b_w = make_zero_buf(st.dev, bytes);
    id<MTLBuffer> b_u2 = make_zero_buf(st.dev, bytes);
    id<MTLBuffer> b_v2 = make_zero_buf(st.dev, bytes);
    id<MTLBuffer> b_w2 = make_zero_buf(st.dev, bytes);
    id<MTLBuffer> b_dens = make_zero_buf(st.dev, bytes);
    id<MTLBuffer> b_temp = make_zero_buf(st.dev, bytes);
    id<MTLBuffer> b_fuel = make_zero_buf(st.dev, bytes);
    id<MTLBuffer> b_tmp = make_zero_buf(st.dev, bytes);
    id<MTLBuffer> b_div = make_zero_buf(st.dev, bytes);
    id<MTLBuffer> b_p0 = make_zero_buf(st.dev, bytes);
    id<MTLBuffer> b_p1 = make_zero_buf(st.dev, bytes);
    id<MTLBuffer> b_wx = make_zero_buf(st.dev, bytes);
    id<MTLBuffer> b_wy = make_zero_buf(st.dev, bytes);
    id<MTLBuffer> b_wz = make_zero_buf(st.dev, bytes);
    id<MTLBuffer> b_omag = make_zero_buf(st.dev, bytes);
    if (!b_u || !b_v || !b_w || !b_u2 || !b_v2 || !b_w2 || !b_dens || !b_temp || !b_fuel ||
        !b_tmp || !b_div || !b_p0 || !b_p1 || !b_wx || !b_wy || !b_wz || !b_omag)
    {
      return -11;
    }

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

    id<MTLCommandBuffer> cmd = [st.queue commandBuffer];
    if (!cmd) {
      return -12;
    }
    id<MTLComputeCommandEncoder> enc = [cmd computeCommandEncoder];
    if (!enc) {
      return -13;
    }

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

    for (int32_t f = 0; f < d->frames; ++f) {
      P.inj = (!d->is_fire || f < std::max(4, d->frames / 2)) ? 1.0f : 0.25f;
      [enc setBuffer:b_u offset:0 atIndex:0];
      [enc setBuffer:b_v offset:0 atIndex:1];
      [enc setBuffer:b_w offset:0 atIndex:2];
      [enc setBuffer:b_dens offset:0 atIndex:3];
      [enc setBuffer:b_temp offset:0 atIndex:4];
      [enc setBuffer:b_fuel offset:0 atIndex:5];
      [enc setBytes:&P length:sizeof(P) atIndex:6];
      dispatch_3d(enc, st.pso_smoke_inject, uint32_t(n));

      if (d->vorticity > 1e-4f && n > 2) {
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
      if (d->is_fire) {
        encode_advect(b_fuel, b_tmp, decay_f);
        std::swap(b_fuel, b_tmp);
      }
    }

    [enc endEncoding];
    [cmd commit];
    [cmd waitUntilCompleted];
    if ([cmd status] != MTLCommandBufferStatusCompleted) {
      return -14;
    }

    std::memcpy(out_dens, [b_dens contents], bytes);
    std::memcpy(out_temp, [b_temp contents], bytes);

    if (out_max_div) {
      const float *uu = static_cast<const float *>([b_u contents]);
      const float *vv = static_cast<const float *>([b_v contents]);
      const float *ww = static_cast<const float *>([b_w contents]);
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
    id<MTLBuffer> b_pos = [st.dev newBufferWithBytes:inout_pos length:bp3 options:MTLResourceStorageModeShared];
    id<MTLBuffer> b_vel = [st.dev newBufferWithBytes:inout_vel length:bp3 options:MTLResourceStorageModeShared];
    id<MTLBuffer> b_F = make_zero_buf(st.dev, size_t(np) * 9 * sizeof(float));
    id<MTLBuffer> b_C = make_zero_buf(st.dev, size_t(np) * 9 * sizeof(float));
    id<MTLBuffer> b_Jp = make_zero_buf(st.dev, size_t(np) * sizeof(float));
    id<MTLBuffer> b_ps = make_zero_buf(st.dev, size_t(np) * sizeof(float));
    id<MTLBuffer> b_gm = make_zero_buf(st.dev, n3 * sizeof(float));
    id<MTLBuffer> b_gv = make_zero_buf(st.dev, n3 * 3 * sizeof(float));
    if (!b_pos || !b_vel || !b_F || !b_C || !b_Jp || !b_ps || !b_gm || !b_gv) return -11;

    float *fp = static_cast<float *>([b_F contents]);
    float *jpp = static_cast<float *>([b_Jp contents]);
    for (int32_t i = 0; i < np; ++i) {
      fp[i * 9 + 0] = fp[i * 9 + 4] = fp[i * 9 + 8] = 1.0f;
      jpp[i] = 1.0f;
    }

    id<MTLCommandBuffer> cmd = [st.queue commandBuffer];
    id<MTLComputeCommandEncoder> enc = cmd ? [cmd computeCommandEncoder] : nil;
    if (!enc) return -13;

    const int32_t total = d->frames * eff_sub;
    for (int32_t s = 0; s < total; ++s) {
      [enc setBuffer:b_gm offset:0 atIndex:0];
      [enc setBuffer:b_gv offset:0 atIndex:1];
      [enc setBytes:&P length:sizeof(P) atIndex:2];
      dispatch_1d(enc, st.pso_mpm_clear, uint32_t(n3));

      [enc setBuffer:b_pos offset:0 atIndex:0];
      [enc setBuffer:b_vel offset:0 atIndex:1];
      [enc setBuffer:b_F offset:0 atIndex:2];
      [enc setBuffer:b_C offset:0 atIndex:3];
      [enc setBuffer:b_Jp offset:0 atIndex:4];
      [enc setBuffer:b_ps offset:0 atIndex:5];
      [enc setBuffer:b_gm offset:0 atIndex:6];
      [enc setBuffer:b_gv offset:0 atIndex:7];
      [enc setBytes:&P length:sizeof(P) atIndex:8];
      dispatch_1d(enc, st.pso_mpm_p2g, uint32_t(np));

      [enc setBuffer:b_gm offset:0 atIndex:0];
      [enc setBuffer:b_gv offset:0 atIndex:1];
      [enc setBytes:&P length:sizeof(P) atIndex:2];
      dispatch_3d(enc, st.pso_mpm_grid, uint32_t(n));

      [enc setBuffer:b_pos offset:0 atIndex:0];
      [enc setBuffer:b_vel offset:0 atIndex:1];
      [enc setBuffer:b_C offset:0 atIndex:2];
      [enc setBuffer:b_gv offset:0 atIndex:3];
      [enc setBytes:&P length:sizeof(P) atIndex:4];
      dispatch_1d(enc, st.pso_mpm_g2p, uint32_t(np));
    }
    [enc endEncoding];
    [cmd commit];
    [cmd waitUntilCompleted];
    if ([cmd status] != MTLCommandBufferStatusCompleted) return -14;

    std::memcpy(inout_pos, [b_pos contents], bp3);
    std::memcpy(inout_vel, [b_vel contents], bp3);
    if (out_pstrain) std::memcpy(out_pstrain, [b_ps contents], size_t(np) * sizeof(float));
    return ANGELO_GPUSIM_BACKEND_METAL;
  }
}

int32_t angelo_gpu_sim_metal_xpbd_strands(const AngeloXpbdStrandsDesc *d, float *inout_pos, float *inout_vel,
                                          const float *rest_lens, const float *spheres, int32_t nsph)
{
  if (!d || d->pts_per_strand < 2 || d->pts_per_strand > 128) return -1;
  MetalSimState &st = get_state();
  if (!st.ready) return -10;
  std::lock_guard<std::mutex> lk(st.mtx);
  @autoreleasepool {
    const size_t bp = size_t(d->num_strands) * size_t(d->pts_per_strand) * 3 * sizeof(float);
    const size_t br = size_t(d->num_strands) * size_t(d->pts_per_strand - 1) * sizeof(float);
    id<MTLBuffer> b_pos = [st.dev newBufferWithBytes:inout_pos length:bp options:MTLResourceStorageModeShared];
    id<MTLBuffer> b_vel = [st.dev newBufferWithBytes:inout_vel length:bp options:MTLResourceStorageModeShared];
    id<MTLBuffer> b_rl = [st.dev newBufferWithBytes:rest_lens length:br options:MTLResourceStorageModeShared];
    id<MTLBuffer> b_sph = (spheres && nsph > 0) ?
        [st.dev newBufferWithBytes:spheres length:size_t(nsph) * 4 * sizeof(float) options:MTLResourceStorageModeShared] :
        make_zero_buf(st.dev, 16);
    if (!b_pos || !b_vel || !b_rl || !b_sph) return -11;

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

    id<MTLCommandBuffer> cmd = [st.queue commandBuffer];
    id<MTLComputeCommandEncoder> enc = cmd ? [cmd computeCommandEncoder] : nil;
    if (!enc) return -13;
    for (int32_t s = 0; s < d->frames * d->substeps; ++s) {
      [enc setBuffer:b_pos offset:0 atIndex:0];
      [enc setBuffer:b_vel offset:0 atIndex:1];
      [enc setBuffer:b_rl offset:0 atIndex:2];
      [enc setBuffer:b_sph offset:0 atIndex:3];
      [enc setBytes:&P length:sizeof(P) atIndex:4];
      dispatch_1d(enc, st.pso_xpbd_strand, uint32_t(d->num_strands));
    }
    [enc endEncoding];
    [cmd commit];
    [cmd waitUntilCompleted];
    if ([cmd status] != MTLCommandBufferStatusCompleted) return -14;
    std::memcpy(inout_pos, [b_pos contents], bp);
    std::memcpy(inout_vel, [b_vel contents], bp);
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
    id<MTLBuffer> b_p0 = [st.dev newBufferWithBytes:inout_pos length:ba options:MTLResourceStorageModeShared];
    id<MTLBuffer> b_v0 = [st.dev newBufferWithBytes:inout_vel length:ba options:MTLResourceStorageModeShared];
    id<MTLBuffer> b_p1 = make_zero_buf(st.dev, ba);
    id<MTLBuffer> b_v1 = make_zero_buf(st.dev, ba);
    id<MTLBuffer> b_g = [st.dev newBufferWithBytes:goals length:ba options:MTLResourceStorageModeShared];
    id<MTLBuffer> b_o = (no > 0) ?
        [st.dev newBufferWithBytes:obs length:size_t(no) * 3 * sizeof(float) options:MTLResourceStorageModeShared] :
        make_zero_buf(st.dev, 16);
    const size_t bt = out_traj ? (size_t(d->frames) * size_t(na) * 2 * sizeof(float)) : 16;
    id<MTLBuffer> b_tr = make_zero_buf(st.dev, bt);
    id<MTLBuffer> b_vc = make_zero_buf(st.dev, sizeof(int32_t));
    if (!b_p0 || !b_v0 || !b_p1 || !b_v1 || !b_g || !b_o || !b_tr || !b_vc) return -11;

    id<MTLCommandBuffer> cmd = [st.queue commandBuffer];
    id<MTLComputeCommandEncoder> enc = cmd ? [cmd computeCommandEncoder] : nil;
    if (!enc) return -13;
    for (int32_t f = 0; f < d->frames; ++f) {
      CrowdRvoParamsHost P{na, no, f, out_traj ? 1 : 0, d->dt, d->radius, d->max_speed, d->neighbor_dist, d->time_horizon};
      [enc setBuffer:b_p0 offset:0 atIndex:0];
      [enc setBuffer:b_v0 offset:0 atIndex:1];
      [enc setBuffer:b_g offset:0 atIndex:2];
      [enc setBuffer:b_o offset:0 atIndex:3];
      [enc setBuffer:b_p1 offset:0 atIndex:4];
      [enc setBuffer:b_v1 offset:0 atIndex:5];
      [enc setBuffer:b_tr offset:0 atIndex:6];
      [enc setBuffer:b_vc offset:0 atIndex:7];
      [enc setBytes:&P length:sizeof(P) atIndex:8];
      dispatch_1d(enc, st.pso_crowd_rvo, uint32_t(na));
      std::swap(b_p0, b_p1);
      std::swap(b_v0, b_v1);
    }
    [enc endEncoding];
    [cmd commit];
    [cmd waitUntilCompleted];
    if ([cmd status] != MTLCommandBufferStatusCompleted) return -14;
    std::memcpy(inout_pos, [b_p0 contents], ba);
    std::memcpy(inout_vel, [b_v0 contents], ba);
    if (out_traj) std::memcpy(out_traj, [b_tr contents], bt);
    if (out_viol) *out_viol = *static_cast<const int32_t *>([b_vc contents]);
    return ANGELO_GPUSIM_BACKEND_METAL;
  }
}

}  // extern "C"

#endif  /* __APPLE__ */
