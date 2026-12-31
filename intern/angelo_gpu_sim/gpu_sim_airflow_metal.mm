/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later
 *
 * Apple Metal GPU backend for Angelo v4.1.0 Coupled Airflow Solver.
 * Compiles embedded MSL at runtime with MTLLanguageVersion3_0 and dispatches batched
 * compute command encoders on unified shared memory (zero per-substep CPU stalls).
 */

#ifdef __APPLE__

#import <Foundation/Foundation.h>
#import <Metal/Metal.h>

#include "gpu_sim_airflow_internal.h"
#include "gpu_sim_airflow_metal_shaders.h"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <mutex>

namespace {

struct AirGpuParamsHost {
  int32_t nx, ny, nz;
  int32_t use_bfecc;
  int32_t color;
  int32_t axis;
  float dt;
  float dx;
  float inv_dx;
  float inv_2dx;
  float rho;
  float vorticity;
  float visc_alpha;
  float omega;
  float amb_x, amb_y, amb_z;
  int32_t project_only;
};

struct AirflowMetalPipelines {
  std::mutex mtx;
  bool initialized = false;
  bool ready = false;
  id<MTLDevice> dev = nil;
  id<MTLCommandQueue> queue = nil;
  id<MTLComputePipelineState> pso_rk2 = nil;
  id<MTLComputePipelineState> pso_bwd = nil;
  id<MTLComputePipelineState> pso_bfecc = nil;
  id<MTLComputePipelineState> pso_visc = nil;
  id<MTLComputePipelineState> pso_bnoz = nil;
  id<MTLComputePipelineState> pso_vcurl = nil;
  id<MTLComputePipelineState> pso_vforce = nil;
  id<MTLComputePipelineState> pso_div = nil;
  id<MTLComputePipelineState> pso_rbgs = nil;
  id<MTLComputePipelineState> pso_grad = nil;
};

static AirflowMetalPipelines &get_airflow_metal()
{
  static AirflowMetalPipelines st;
  std::lock_guard<std::mutex> lk(st.mtx);
  if (st.initialized) return st;
  st.initialized = true;
  @autoreleasepool {
    st.dev = MTLCreateSystemDefaultDevice();
    if (!st.dev) return st;
    st.queue = [st.dev newCommandQueue];
    if (!st.queue) return st;
    MTLCompileOptions *opts = [[MTLCompileOptions alloc] init];
    if (@available(macOS 13.0, *)) {
      opts.languageVersion = MTLLanguageVersion3_0;
    }
    NSError *err = nil;
    NSString *src = [NSString stringWithUTF8String:kAngeloAirflowMetalSource];
    id<MTLLibrary> lib = [st.dev newLibraryWithSource:src options:opts error:&err];
    if (!lib) return st;
    auto mk = [&](const char *name) -> id<MTLComputePipelineState> {
      id<MTLFunction> fn = [lib newFunctionWithName:[NSString stringWithUTF8String:name]];
      if (!fn) return nil;
      NSError *perr = nil;
      return [st.dev newComputePipelineStateWithFunction:fn error:&perr];
    };
    st.pso_rk2 = mk("k_air_advect_rk2");
    st.pso_bwd = mk("k_air_advect_bwd");
    st.pso_bfecc = mk("k_air_bfecc_clamp");
    st.pso_visc = mk("k_air_visc_jacobi");
    st.pso_bnoz = mk("k_air_boundary_nozzle");
    st.pso_vcurl = mk("k_air_vort_curl");
    st.pso_vforce = mk("k_air_vort_force");
    st.pso_div = mk("k_air_div");
    st.pso_rbgs = mk("k_air_rbgs");
    st.pso_grad = mk("k_air_grad_sub");
    st.ready = (st.pso_rk2 && st.pso_bwd && st.pso_bfecc && st.pso_visc && st.pso_bnoz &&
                st.pso_vcurl && st.pso_vforce && st.pso_div && st.pso_rbgs && st.pso_grad);
  }
  return st;
}

static id<MTLBuffer> alloc_shared_buf(id<MTLDevice> dev, size_t bytes)
{
  size_t b = std::max<size_t>(bytes, 16);
  id<MTLBuffer> buf = [dev newBufferWithLength:b options:MTLResourceStorageModeShared];
  if (buf) std::memset([buf contents], 0, b);
  return buf;
}

static void dispatch_3d(id<MTLComputeCommandEncoder> enc,
                        id<MTLComputePipelineState> pso,
                        int32_t nx, int32_t ny, int32_t nz)
{
  [enc setComputePipelineState:pso];
  MTLSize tg = MTLSizeMake(8, 4, 4);
  MTLSize grid = MTLSizeMake(size_t(nx), size_t(ny), size_t(nz));
  [enc dispatchThreads:grid threadsPerThreadgroup:tg];
}

struct MetalAirflowContext {
  AngeloAirflowDesc desc{};
  size_t n3 = 0;
  id<MTLBuffer> b_u = nil, b_v = nil, b_w = nil;
  id<MTLBuffer> b_u2 = nil, b_v2 = nil, b_w2 = nil;
  id<MTLBuffer> b_fwd = nil, b_bwd = nil;
  id<MTLBuffer> b_div = nil, b_p = nil;
  id<MTLBuffer> b_wx = nil, b_wy = nil, b_wz = nil, b_omag = nil;
  id<MTLBuffer> b_solid = nil, b_su = nil, b_sv = nil, b_sw = nil;
  id<MTLBuffer> b_fox = nil, b_foy = nil, b_foz = nil;
  id<MTLBuffer> b_fvx = nil, b_fvy = nil, b_fvz = nil;
  id<MTLBuffer> b_nw = nil, b_nu = nil, b_nv = nil, b_nwz = nil;
};

static AngeloAirflowGpuContext *metal_airflow_create(const AngeloAirflowDesc *desc)
{
  AirflowMetalPipelines &st = get_airflow_metal();
  if (!st.ready || !desc) return nullptr;
  @autoreleasepool {
    auto *ctx = new (std::nothrow) MetalAirflowContext();
    if (!ctx) return nullptr;
    ctx->desc = *desc;
    ctx->n3 = size_t(desc->nx) * size_t(desc->ny) * size_t(desc->nz);
    const size_t fb = ctx->n3 * sizeof(float);
    ctx->b_u = alloc_shared_buf(st.dev, fb);
    ctx->b_v = alloc_shared_buf(st.dev, fb);
    ctx->b_w = alloc_shared_buf(st.dev, fb);
    ctx->b_u2 = alloc_shared_buf(st.dev, fb);
    ctx->b_v2 = alloc_shared_buf(st.dev, fb);
    ctx->b_w2 = alloc_shared_buf(st.dev, fb);
    ctx->b_fwd = alloc_shared_buf(st.dev, fb);
    ctx->b_bwd = alloc_shared_buf(st.dev, fb);
    ctx->b_div = alloc_shared_buf(st.dev, fb);
    ctx->b_p = alloc_shared_buf(st.dev, fb);
    ctx->b_wx = alloc_shared_buf(st.dev, fb);
    ctx->b_wy = alloc_shared_buf(st.dev, fb);
    ctx->b_wz = alloc_shared_buf(st.dev, fb);
    ctx->b_omag = alloc_shared_buf(st.dev, fb);
    ctx->b_solid = alloc_shared_buf(st.dev, ctx->n3);
    ctx->b_su = alloc_shared_buf(st.dev, fb);
    ctx->b_sv = alloc_shared_buf(st.dev, fb);
    ctx->b_sw = alloc_shared_buf(st.dev, fb);
    ctx->b_fox = alloc_shared_buf(st.dev, fb);
    ctx->b_foy = alloc_shared_buf(st.dev, fb);
    ctx->b_foz = alloc_shared_buf(st.dev, fb);
    ctx->b_fvx = alloc_shared_buf(st.dev, fb);
    ctx->b_fvy = alloc_shared_buf(st.dev, fb);
    ctx->b_fvz = alloc_shared_buf(st.dev, fb);
    ctx->b_nw = alloc_shared_buf(st.dev, fb);
    ctx->b_nu = alloc_shared_buf(st.dev, fb);
    ctx->b_nv = alloc_shared_buf(st.dev, fb);
    ctx->b_nwz = alloc_shared_buf(st.dev, fb);
    const bool ok = (ctx->b_u && ctx->b_v && ctx->b_w &&
                     ctx->b_u2 && ctx->b_v2 && ctx->b_w2 &&
                     ctx->b_fwd && ctx->b_bwd && ctx->b_div && ctx->b_p &&
                     ctx->b_wx && ctx->b_wy && ctx->b_wz && ctx->b_omag &&
                     ctx->b_solid && ctx->b_su && ctx->b_sv && ctx->b_sw &&
                     ctx->b_fox && ctx->b_foy && ctx->b_foz &&
                     ctx->b_fvx && ctx->b_fvy && ctx->b_fvz &&
                     ctx->b_nw && ctx->b_nu && ctx->b_nv && ctx->b_nwz);
    if (!ok) {
      delete ctx;
      return nullptr;
    }
    return reinterpret_cast<AngeloAirflowGpuContext *>(ctx);
  }
}

static void metal_airflow_destroy(AngeloAirflowGpuContext *gctx)
{
  @autoreleasepool {
    delete reinterpret_cast<MetalAirflowContext *>(gctx);
  }
}

static int32_t metal_airflow_upload_state(AngeloAirflowGpuContext *gctx,
                                          const float *u, const float *v, const float *w,
                                          const float *p, const uint8_t *solid,
                                          const float *su, const float *sv, const float *sw,
                                          const float *fox, const float *foy, const float *foz,
                                          const float *fvx, const float *fvy, const float *fvz,
                                          const float *noz_w, const float *noz_u,
                                          const float *noz_v, const float *noz_wz,
                                          int32_t num_cells)
{
  auto *ctx = reinterpret_cast<MetalAirflowContext *>(gctx);
  if (!ctx || size_t(num_cells) != ctx->n3) return -1;
  const size_t fb = ctx->n3 * sizeof(float);
  std::memcpy([ctx->b_u contents], u, fb);
  std::memcpy([ctx->b_v contents], v, fb);
  std::memcpy([ctx->b_w contents], w, fb);
  std::memcpy([ctx->b_p contents], p, fb);
  std::memcpy([ctx->b_solid contents], solid, ctx->n3);
  std::memcpy([ctx->b_su contents], su, fb);
  std::memcpy([ctx->b_sv contents], sv, fb);
  std::memcpy([ctx->b_sw contents], sw, fb);
  std::memcpy([ctx->b_fox contents], fox, fb);
  std::memcpy([ctx->b_foy contents], foy, fb);
  std::memcpy([ctx->b_foz contents], foz, fb);
  std::memcpy([ctx->b_fvx contents], fvx, fb);
  std::memcpy([ctx->b_fvy contents], fvy, fb);
  std::memcpy([ctx->b_fvz contents], fvz, fb);
  std::memcpy([ctx->b_nw contents], noz_w, fb);
  std::memcpy([ctx->b_nu contents], noz_u, fb);
  std::memcpy([ctx->b_nv contents], noz_v, fb);
  std::memcpy([ctx->b_nwz contents], noz_wz, fb);
  return 0;
}

static int32_t metal_airflow_step_fluid(AngeloAirflowGpuContext *gctx,
                                        const AngeloAirflowGpuStepArgs *args,
                                        float *out_u, float *out_v, float *out_w, float *out_p,
                                        float *out_max_div, float *out_residual)
{
  auto *ctx = reinterpret_cast<MetalAirflowContext *>(gctx);
  AirflowMetalPipelines &st = get_airflow_metal();
  if (!ctx || !st.ready || !args ||
      args->struct_size != uint32_t(sizeof(AngeloAirflowGpuStepArgs)) ||
      !out_u || !out_v || !out_w || !out_p)
  {
    return -10;
  }
  std::lock_guard<std::mutex> lk(st.mtx);
  @autoreleasepool {
    const int32_t nx = ctx->desc.nx, ny = ctx->desc.ny, nz = ctx->desc.nz;
    const float inv_dx = 1.0f / std::max(1e-5f, args->dx);
    AirGpuParamsHost P{};
    P.nx = nx; P.ny = ny; P.nz = nz;
    P.use_bfecc = args->use_bfecc ? 1 : 0;
    P.color = 0;
    P.axis = 0;
    P.dt = args->dt;
    P.dx = args->dx;
    P.inv_dx = inv_dx;
    P.inv_2dx = 0.5f * inv_dx;
    P.rho = std::max(1e-4f, args->rho);
    P.vorticity = args->vorticity;
    P.visc_alpha = std::max(0.0f, args->viscosity) * args->dt * inv_dx * inv_dx;
    P.omega = 1.65f;
    P.amb_x = args->ambient_wind[0];
    P.amb_y = args->ambient_wind[1];
    P.amb_z = args->ambient_wind[2];
    P.project_only = args->project_only ? 1 : 0;

    id<MTLCommandBuffer> cmd = [st.queue commandBuffer];
    id<MTLComputeCommandEncoder> enc = cmd ? [cmd computeCommandEncoder] : nil;
    if (!enc) return -12;

    auto advect_one = [&](id<MTLBuffer> src, id<MTLBuffer> dst, float amb_val, int32_t axis) {
      P.axis = axis;
      [enc setBuffer:src offset:0 atIndex:0];
      [enc setBuffer:ctx->b_u offset:0 atIndex:1];
      [enc setBuffer:ctx->b_v offset:0 atIndex:2];
      [enc setBuffer:ctx->b_w offset:0 atIndex:3];
      [enc setBuffer:ctx->b_solid offset:0 atIndex:4];
      [enc setBuffer:(P.use_bfecc ? ctx->b_fwd : dst) offset:0 atIndex:5];
      [enc setBytes:&P length:sizeof(P) atIndex:6];
      [enc setBytes:&amb_val length:sizeof(amb_val) atIndex:7];
      dispatch_3d(enc, st.pso_rk2, nx, ny, nz);
      if (P.use_bfecc) {
        [enc setBuffer:ctx->b_fwd offset:0 atIndex:0];
        [enc setBuffer:ctx->b_u offset:0 atIndex:1];
        [enc setBuffer:ctx->b_v offset:0 atIndex:2];
        [enc setBuffer:ctx->b_w offset:0 atIndex:3];
        [enc setBuffer:ctx->b_solid offset:0 atIndex:4];
        [enc setBuffer:ctx->b_bwd offset:0 atIndex:5];
        [enc setBytes:&P length:sizeof(P) atIndex:6];
        dispatch_3d(enc, st.pso_bwd, nx, ny, nz);

        [enc setBuffer:src offset:0 atIndex:0];
        [enc setBuffer:ctx->b_fwd offset:0 atIndex:1];
        [enc setBuffer:ctx->b_bwd offset:0 atIndex:2];
        [enc setBuffer:ctx->b_u offset:0 atIndex:3];
        [enc setBuffer:ctx->b_v offset:0 atIndex:4];
        [enc setBuffer:ctx->b_w offset:0 atIndex:5];
        [enc setBuffer:ctx->b_solid offset:0 atIndex:6];
        [enc setBuffer:dst offset:0 atIndex:7];
        [enc setBytes:&P length:sizeof(P) atIndex:8];
        dispatch_3d(enc, st.pso_bfecc, nx, ny, nz);
      }
    };

    auto diffuse_one = [&](__strong id<MTLBuffer> &vel, __strong id<MTLBuffer> &tmp, int32_t axis) {
      P.axis = axis;
      id<MTLBuffer> rhs = vel;
      id<MTLBuffer> cur = vel;
      id<MTLBuffer> dst = tmp;
      for (int it = 0; it < 6; ++it) {
        [enc setBuffer:rhs offset:0 atIndex:0];
        [enc setBuffer:cur offset:0 atIndex:1];
        [enc setBuffer:ctx->b_solid offset:0 atIndex:2];
        [enc setBuffer:dst offset:0 atIndex:3];
        [enc setBytes:&P length:sizeof(P) atIndex:4];
        dispatch_3d(enc, st.pso_visc, nx, ny, nz);
        if (it == 0) {
          cur = dst;
          dst = ctx->b_fwd;
        } else {
          std::swap(cur, dst);
        }
      }
      if (cur != vel) {
        if (cur == tmp) std::swap(vel, tmp);
        else std::swap(vel, ctx->b_fwd);
      }
    };

    const int32_t subs = P.project_only ? 1 : std::max(1, std::min(128, args->substeps));
    const int32_t piters = std::max(8, std::min(120, args->pressure_iters));
    for (int32_t sub = 0; sub < subs; ++sub) {
      if (!P.project_only) {
        advect_one(ctx->b_u, ctx->b_u2, P.amb_x, 0);
        advect_one(ctx->b_v, ctx->b_v2, P.amb_y, 1);
        advect_one(ctx->b_w, ctx->b_w2, P.amb_z, 2);
        std::swap(ctx->b_u, ctx->b_u2);
        std::swap(ctx->b_v, ctx->b_v2);
        std::swap(ctx->b_w, ctx->b_w2);

        if (P.visc_alpha > 1e-8f) {
          diffuse_one(ctx->b_u, ctx->b_u2, 0);
          diffuse_one(ctx->b_v, ctx->b_v2, 1);
          diffuse_one(ctx->b_w, ctx->b_w2, 2);
        }
      }

      [enc setBuffer:ctx->b_u offset:0 atIndex:0];
      [enc setBuffer:ctx->b_v offset:0 atIndex:1];
      [enc setBuffer:ctx->b_w offset:0 atIndex:2];
      [enc setBuffer:ctx->b_solid offset:0 atIndex:3];
      [enc setBuffer:ctx->b_su offset:0 atIndex:4];
      [enc setBuffer:ctx->b_sv offset:0 atIndex:5];
      [enc setBuffer:ctx->b_sw offset:0 atIndex:6];
      [enc setBuffer:ctx->b_fox offset:0 atIndex:7];
      [enc setBuffer:ctx->b_foy offset:0 atIndex:8];
      [enc setBuffer:ctx->b_foz offset:0 atIndex:9];
      [enc setBuffer:ctx->b_fvx offset:0 atIndex:10];
      [enc setBuffer:ctx->b_fvy offset:0 atIndex:11];
      [enc setBuffer:ctx->b_fvz offset:0 atIndex:12];
      [enc setBuffer:ctx->b_nw offset:0 atIndex:13];
      [enc setBuffer:ctx->b_nu offset:0 atIndex:14];
      [enc setBuffer:ctx->b_nv offset:0 atIndex:15];
      [enc setBuffer:ctx->b_nwz offset:0 atIndex:16];
      [enc setBytes:&P length:sizeof(P) atIndex:17];
      dispatch_3d(enc, st.pso_bnoz, nx, ny, nz);

      if (!P.project_only && P.vorticity > 1e-5f) {
        [enc setBuffer:ctx->b_u offset:0 atIndex:0];
        [enc setBuffer:ctx->b_v offset:0 atIndex:1];
        [enc setBuffer:ctx->b_w offset:0 atIndex:2];
        [enc setBuffer:ctx->b_solid offset:0 atIndex:3];
        [enc setBuffer:ctx->b_wx offset:0 atIndex:4];
        [enc setBuffer:ctx->b_wy offset:0 atIndex:5];
        [enc setBuffer:ctx->b_wz offset:0 atIndex:6];
        [enc setBuffer:ctx->b_omag offset:0 atIndex:7];
        [enc setBytes:&P length:sizeof(P) atIndex:8];
        dispatch_3d(enc, st.pso_vcurl, nx, ny, nz);

        [enc setBuffer:ctx->b_u offset:0 atIndex:0];
        [enc setBuffer:ctx->b_v offset:0 atIndex:1];
        [enc setBuffer:ctx->b_w offset:0 atIndex:2];
        [enc setBuffer:ctx->b_solid offset:0 atIndex:3];
        [enc setBuffer:ctx->b_fox offset:0 atIndex:4];
        [enc setBuffer:ctx->b_foy offset:0 atIndex:5];
        [enc setBuffer:ctx->b_foz offset:0 atIndex:6];
        [enc setBuffer:ctx->b_wx offset:0 atIndex:7];
        [enc setBuffer:ctx->b_wy offset:0 atIndex:8];
        [enc setBuffer:ctx->b_wz offset:0 atIndex:9];
        [enc setBuffer:ctx->b_omag offset:0 atIndex:10];
        [enc setBytes:&P length:sizeof(P) atIndex:11];
        dispatch_3d(enc, st.pso_vforce, nx, ny, nz);
      }

      [enc setBuffer:ctx->b_u offset:0 atIndex:0];
      [enc setBuffer:ctx->b_v offset:0 atIndex:1];
      [enc setBuffer:ctx->b_w offset:0 atIndex:2];
      [enc setBuffer:ctx->b_solid offset:0 atIndex:3];
      [enc setBuffer:ctx->b_div offset:0 atIndex:4];
      [enc setBuffer:ctx->b_p offset:0 atIndex:5];
      [enc setBytes:&P length:sizeof(P) atIndex:6];
      dispatch_3d(enc, st.pso_div, nx, ny, nz);

      for (int32_t it = 0; it < piters; ++it) {
        for (int32_t col = 0; col < 2; ++col) {
          P.color = col;
          [enc setBuffer:ctx->b_div offset:0 atIndex:0];
          [enc setBuffer:ctx->b_solid offset:0 atIndex:1];
          [enc setBuffer:ctx->b_fox offset:0 atIndex:2];
          [enc setBuffer:ctx->b_foy offset:0 atIndex:3];
          [enc setBuffer:ctx->b_foz offset:0 atIndex:4];
          [enc setBuffer:ctx->b_p offset:0 atIndex:5];
          [enc setBytes:&P length:sizeof(P) atIndex:6];
          dispatch_3d(enc, st.pso_rbgs, nx, ny, nz);
        }
      }

      [enc setBuffer:ctx->b_u offset:0 atIndex:0];
      [enc setBuffer:ctx->b_v offset:0 atIndex:1];
      [enc setBuffer:ctx->b_w offset:0 atIndex:2];
      [enc setBuffer:ctx->b_p offset:0 atIndex:3];
      [enc setBuffer:ctx->b_solid offset:0 atIndex:4];
      [enc setBuffer:ctx->b_su offset:0 atIndex:5];
      [enc setBuffer:ctx->b_sv offset:0 atIndex:6];
      [enc setBuffer:ctx->b_sw offset:0 atIndex:7];
      [enc setBuffer:ctx->b_fox offset:0 atIndex:8];
      [enc setBuffer:ctx->b_foy offset:0 atIndex:9];
      [enc setBuffer:ctx->b_foz offset:0 atIndex:10];
      [enc setBuffer:ctx->b_fvx offset:0 atIndex:11];
      [enc setBuffer:ctx->b_fvy offset:0 atIndex:12];
      [enc setBuffer:ctx->b_fvz offset:0 atIndex:13];
      [enc setBytes:&P length:sizeof(P) atIndex:14];
      dispatch_3d(enc, st.pso_grad, nx, ny, nz);
    }

    [enc endEncoding];
    [cmd commit];
    [cmd waitUntilCompleted];
    if ([cmd status] != MTLCommandBufferStatusCompleted) return -14;

    const size_t fb = ctx->n3 * sizeof(float);
    const float *pu = reinterpret_cast<const float *>([ctx->b_u contents]);
    const float *pv = reinterpret_cast<const float *>([ctx->b_v contents]);
    const float *pw = reinterpret_cast<const float *>([ctx->b_w contents]);
    const float *pp = reinterpret_cast<const float *>([ctx->b_p contents]);
    const float *pdiv = reinterpret_cast<const float *>([ctx->b_div contents]);
    const uint8_t *psol = reinterpret_cast<const uint8_t *>([ctx->b_solid contents]);
    std::memcpy(out_u, pu, fb);
    std::memcpy(out_v, pv, fb);
    std::memcpy(out_w, pw, fb);
    std::memcpy(out_p, pp, fb);

    const size_t sy = size_t(nx), sz = size_t(nx) * size_t(ny);
    float max_d = 0.0f;
    double rhs2 = 0.0, res2 = 0.0;
    for (int32_t k = 1; k < nz - 1; ++k) {
      for (int32_t j = 1; j < ny - 1; ++j) {
        for (int32_t i = 1; i < nx - 1; ++i) {
          const size_t idx = size_t(k) * sz + size_t(j) * sy + size_t(i);
          if (psol[idx]) continue;
          const float pd = P.inv_dx * ((pu[idx + 1] - pu[idx]) +
                                       (pv[idx + sy] - pv[idx]) +
                                       (pw[idx + sz] - pw[idx]));
          const float ad = std::fabs(pd);
          if (ad > max_d) max_d = ad;
          rhs2 += double(pdiv[idx]) * double(pdiv[idx]);
          res2 += double(pd) * double(pd);
        }
      }
    }
    if (out_max_div) *out_max_div = max_d;
    if (out_residual) {
      *out_residual = (rhs2 > 1e-12) ? float(std::sqrt(res2 / rhs2))
                                     : (max_d > 1e-5f ? float(std::sqrt(res2)) : 0.0f);
    }
    return 0;
  }
}

static const AngeloAirflowBackendVTable kMetalAirflowVTable = {
    ANGELO_AIRFLOW_VTABLE_ABI_VERSION,
    uint32_t(sizeof(AngeloAirflowBackendVTable)),
    ANGELO_GPUSIM_BACKEND_METAL,
    metal_airflow_create,
    metal_airflow_destroy,
    metal_airflow_upload_state,
    metal_airflow_step_fluid,
};

}  // namespace

extern "C" const AngeloAirflowBackendVTable *angelo_gpu_sim_metal_airflow_vtable(void)
{
  return get_airflow_metal().ready ? &kMetalAirflowVTable : nullptr;
}

#endif  /* __APPLE__ */
