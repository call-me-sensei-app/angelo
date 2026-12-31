/* SPDX-FileCopyrightText: 2026 espresso-pour-sim contributors (MIT reference math)
 * SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later
 *
 * Apple Silicon / macOS Metal GPU compute backend for Angelo v4.1.0 Sparse 8x8x8-Tiled APIC
 * Liquid (with Coupled MGPCG + Free-Surface Capillary Tension) & BFECC/MacCormack Steam.
 * Uses Apple unified shared memory buffers for zero-copy particle & tile persistence across frames.
 */

#ifdef __APPLE__

#import <Foundation/Foundation.h>
#import <Metal/Metal.h>

#include "angelo_apic_fluid_api.h"
#include "gpu_sim_apic_fluid_internal.h"
#include "gpu_sim_apic_fluid_metal_shaders.h"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <mutex>
#include <vector>

namespace {

constexpr int32_t kTileSide = 8;
constexpr int32_t kTileCells = 512;
constexpr float kPi = 3.14159265358979323846f;

struct ApicGpuParamsHost {
  int32_t nx, ny, nz;
  int32_t bx, by, bz;
  int32_t active_tiles;
  int32_t count;
  int32_t particles_per_cell;
  int32_t has_solid;
  int32_t spout_on;
  int32_t rb_color;
  float dx;
  float inv_dx;
  float dt;
  float dmin_x, dmin_y, dmin_z;
  float dmax_x, dmax_y, dmax_z;
  float gx, gy, gz;
  float rest_density;
  float surface_tension;
  float sigma_coeff;
  float nu;
  float foam_nu;
  float foam_drag_lin;
  float foam_drag_quad;
  float foam_reach;
  float foam_ramp;
  float pool_z;
  float vol_k;
  float inflow_x, inflow_y, inflow_z;
  float inflow_r;
  float inflow_vx, inflow_vy, inflow_vz;
  float pcg_tol;
  float _pad0;
};

struct ApicPcgStateHost {
  float rz;
  float dAp;
  float alpha;
  float beta;
  float r0_inf;
  float r_inf;
  float max_div;
  float max_speed2;
  int32_t converged;
  int32_t iters;
  int32_t total_iters;
  int32_t num_groups;
  uint32_t collider_hits;
  uint32_t _pad[3];
};
static_assert(sizeof(ApicPcgStateHost) == 64, "ApicPcgStateHost must match MSL layout");

struct SteamGpuParamsHost {
  int32_t nx, ny, nz;
  int32_t emitter_kind;
  int32_t stream_active;
  int32_t is_fire;
  int32_t seed;
  int32_t use_bfecc;
  float dx;
  float inv_dx;
  float dt;
  float sim_time;
  float dmin_x, dmin_y, dmin_z;
  float buoyancy;
  float vorticity;
  float curl_strength;
  float fuel_rate;
  float decay_d;
  float decay_t;
  float decay_f;
  float drift_x, drift_y, drift_z;
  float em_x, em_y, em_z;
  float em_r;
  float emit_dens;
  float emit_temp;
  float st_x, st_y;
  float st_r;
  float st_vz;
  float liq_z;
};

struct ApicMetalPipelines {
  id<MTLDevice> dev = nil;
  id<MTLCommandQueue> queue = nil;
  id<MTLComputePipelineState> pso_mark = nil;
  id<MTLComputePipelineState> pso_zero = nil;
  id<MTLComputePipelineState> pso_p2g = nil;
  id<MTLComputePipelineState> pso_norm = nil;
  id<MTLComputePipelineState> pso_visc = nil;
  id<MTLComputePipelineState> pso_extr = nil;
  id<MTLComputePipelineState> pso_solid = nil;
  id<MTLComputePipelineState> pso_blur = nil;
  id<MTLComputePipelineState> pso_curv = nil;
  id<MTLComputePipelineState> pso_ksm = nil;
  id<MTLComputePipelineState> pso_rhs = nil;
  id<MTLComputePipelineState> pso_rbgs = nil;
  id<MTLComputePipelineState> pso_matvec = nil;
  id<MTLComputePipelineState> pso_pcg_init = nil;
  id<MTLComputePipelineState> pso_pcg_init_d = nil;
  id<MTLComputePipelineState> pso_pcg_reduce = nil;
  id<MTLComputePipelineState> pso_pcg_fin_init = nil;
  id<MTLComputePipelineState> pso_pcg_fin_alpha = nil;
  id<MTLComputePipelineState> pso_pcg_update_pr = nil;
  id<MTLComputePipelineState> pso_pcg_fin_beta = nil;
  id<MTLComputePipelineState> pso_pcg_update_d = nil;
  id<MTLComputePipelineState> pso_max_div = nil;
  id<MTLComputePipelineState> pso_fin_max_div = nil;
  id<MTLComputePipelineState> pso_surf_zero = nil;
  id<MTLComputePipelineState> pso_surf_splat = nil;
  id<MTLComputePipelineState> pso_surf_norm = nil;
  id<MTLComputePipelineState> pso_proj = nil;
  id<MTLComputePipelineState> pso_g2p = nil;
  id<MTLComputePipelineState> pso_st_inj = nil;
  id<MTLComputePipelineState> pso_st_curl = nil;
  id<MTLComputePipelineState> pso_st_vort = nil;
  id<MTLComputePipelineState> pso_st_div = nil;
  id<MTLComputePipelineState> pso_st_jac = nil;
  id<MTLComputePipelineState> pso_st_grad = nil;
  id<MTLComputePipelineState> pso_st_vrk2 = nil;
  id<MTLComputePipelineState> pso_st_fwd = nil;
  id<MTLComputePipelineState> pso_st_bwd = nil;
  id<MTLComputePipelineState> pso_st_bfecc = nil;
  bool ready = false;
  std::mutex mtx;
};

static ApicMetalPipelines &get_apic_metal()
{
  static ApicMetalPipelines st;
  static std::once_flag once;
  std::call_once(once, []() {
    @autoreleasepool {
      st.dev = MTLCreateSystemDefaultDevice();
      if (!st.dev) return;
      st.queue = [st.dev newCommandQueue];
      if (!st.queue) return;
      NSError *err = nil;
      NSString *src = [NSString stringWithUTF8String:kAngeloApicFluidMSL];
      id<MTLLibrary> lib = [st.dev newLibraryWithSource:src options:nil error:&err];
      if (!lib) return;
      auto mk = [&](const char *fn) -> id<MTLComputePipelineState> {
        id<MTLFunction> f = [lib newFunctionWithName:[NSString stringWithUTF8String:fn]];
        if (!f) return nil;
        NSError *pe = nil;
        return [st.dev newComputePipelineStateWithFunction:f error:&pe];
      };
      st.pso_mark = mk("k_apic_mark_tiles");
      st.pso_zero = mk("k_apic_zero_tiles");
      st.pso_p2g = mk("k_apic_p2g");
      st.pso_norm = mk("k_apic_norm_forces");
      st.pso_visc = mk("k_apic_viscosity");
      st.pso_extr = mk("k_apic_extrapolate");
      st.pso_solid = mk("k_apic_solid_bc");
      st.pso_blur = mk("k_apic_blur_c1");
      st.pso_curv = mk("k_apic_curvature");
      st.pso_ksm = mk("k_apic_kap_smooth");
      st.pso_rhs = mk("k_apic_build_rhs");
      st.pso_rbgs = mk("k_apic_rbgs");
      st.pso_matvec = mk("k_apic_matvec");
      st.pso_pcg_init = mk("k_apic_pcg_init");
      st.pso_pcg_init_d = mk("k_apic_pcg_init_d");
      st.pso_pcg_reduce = mk("k_apic_pcg_reduce_dot_max");
      st.pso_pcg_fin_init = mk("k_apic_pcg_fin_init");
      st.pso_pcg_fin_alpha = mk("k_apic_pcg_fin_alpha");
      st.pso_pcg_update_pr = mk("k_apic_pcg_update_pr");
      st.pso_pcg_fin_beta = mk("k_apic_pcg_fin_beta");
      st.pso_pcg_update_d = mk("k_apic_pcg_update_d");
      st.pso_max_div = mk("k_apic_max_div");
      st.pso_fin_max_div = mk("k_apic_fin_max_div");
      st.pso_surf_zero = mk("k_apic_surf_zero");
      st.pso_surf_splat = mk("k_apic_surf_splat");
      st.pso_surf_norm = mk("k_apic_surf_norm");
      st.pso_proj = mk("k_apic_project");
      st.pso_g2p = mk("k_apic_g2p_advect");
      st.pso_st_inj = mk("k_steam_inject_forces");
      st.pso_st_curl = mk("k_steam_vort_curl");
      st.pso_st_vort = mk("k_steam_vort_force");
      st.pso_st_div = mk("k_steam_div");
      st.pso_st_jac = mk("k_steam_jacobi");
      st.pso_st_grad = mk("k_steam_grad_sub");
      st.pso_st_vrk2 = mk("k_steam_advect_vel_rk2");
      st.pso_st_fwd = mk("k_steam_advect_fwd");
      st.pso_st_bwd = mk("k_steam_advect_bwd");
      st.pso_st_bfecc = mk("k_steam_bfecc_clamp");
      st.ready = (st.pso_mark && st.pso_zero && st.pso_p2g && st.pso_norm && st.pso_visc &&
                  st.pso_extr && st.pso_solid && st.pso_blur && st.pso_curv && st.pso_ksm &&
                  st.pso_rhs && st.pso_rbgs && st.pso_matvec && st.pso_pcg_init &&
                  st.pso_pcg_init_d && st.pso_pcg_reduce && st.pso_pcg_fin_init &&
                  st.pso_pcg_fin_alpha && st.pso_pcg_update_pr && st.pso_pcg_fin_beta &&
                  st.pso_pcg_update_d && st.pso_max_div && st.pso_fin_max_div &&
                  st.pso_surf_zero && st.pso_surf_splat && st.pso_surf_norm &&
                  st.pso_proj && st.pso_g2p &&
                  st.pso_st_inj && st.pso_st_curl && st.pso_st_vort && st.pso_st_div &&
                  st.pso_st_jac && st.pso_st_grad && st.pso_st_vrk2 && st.pso_st_fwd &&
                  st.pso_st_bwd && st.pso_st_bfecc);
    }
  });
  return st;
}

static inline void dispatch_1d(id<MTLComputeCommandEncoder> enc,
                               id<MTLComputePipelineState> pso,
                               uint32_t count)
{
  if (count == 0u) return;
  [enc setComputePipelineState:pso];
  uint32_t tpg = std::min<uint32_t>(256u, uint32_t(pso.maxTotalThreadsPerThreadgroup));
  [enc dispatchThreads:MTLSizeMake(count, 1u, 1u) threadsPerThreadgroup:MTLSizeMake(tpg, 1u, 1u)];
}

static inline void dispatch_groups_256(id<MTLComputeCommandEncoder> enc,
                                       id<MTLComputePipelineState> pso,
                                       uint32_t num_groups)
{
  if (num_groups == 0u) return;
  [enc setComputePipelineState:pso];
  [enc dispatchThreadgroups:MTLSizeMake(num_groups, 1u, 1u)
      threadsPerThreadgroup:MTLSizeMake(256u, 1u, 1u)];
}

static inline void dispatch_3d(id<MTLComputeCommandEncoder> enc,
                               id<MTLComputePipelineState> pso,
                               int32_t nx, int32_t ny, int32_t nz)
{
  [enc setComputePipelineState:pso];
  [enc dispatchThreads:MTLSizeMake(uint32_t(nx), uint32_t(ny), uint32_t(nz))
      threadsPerThreadgroup:MTLSizeMake(8u, 8u, 4u)];
}

static inline id<MTLBuffer> alloc_shared(id<MTLDevice> dev, size_t bytes)
{
  size_t sz = std::max<size_t>(16u, bytes);
  id<MTLBuffer> b = [dev newBufferWithLength:sz options:MTLResourceStorageModeShared];
  if (b) std::memset([b contents], 0, sz);
  return b;
}

static inline uint32_t hash_u32_m(uint32_t x)
{
  x ^= x >> 16u; x *= 0x7feb352du;
  x ^= x >> 15u; x *= 0x846ca68bu;
  return x ^ (x >> 16u);
}

static inline float hash_f01_m(uint32_t x)
{
  return float(hash_u32_m(x) & 0x00FFFFFFu) / 16777216.0f;
}

struct MetalApicContext {
  AngeloApicFluidDesc desc{};
  int32_t nx = 0, ny = 0, nz = 0;
  int32_t bx = 0, by = 0, bz = 0;
  int32_t max_tiles = 0;
  int32_t active_tiles = 0;
  int32_t last_tiles_required = 0;
  int32_t particle_count = 0;
  int32_t step_counter = 0;
  uint64_t emit_seq = 0;
  double volume_debt = 0.0;
  float pool_z = 0.0f;
  bool pool_valid = false;
  bool has_solid = false;

  id<MTLBuffer> b_pos = nil, b_vel = nil, b_C = nil, b_age = nil;
  id<MTLBuffer> b_tile_map = nil, b_tile_coords = nil, b_mark = nil;
  id<MTLBuffer> b_u = nil, b_v = nil, b_w = nil;
  id<MTLBuffer> b_u2 = nil, b_v2 = nil, b_w2 = nil;
  id<MTLBuffer> b_uw = nil, b_vw = nil, b_ww = nil;
  id<MTLBuffer> b_rho = nil, b_c1 = nil, b_c2 = nil, b_kap = nil, b_kap2 = nil;
  id<MTLBuffer> b_p = nil, b_rhs = nil, b_r = nil, b_z = nil, b_d = nil, b_Ap = nil;
  id<MTLBuffer> b_pcg_state = nil, b_part_dot = nil, b_part_max = nil, b_collider_hits = nil;
  id<MTLBuffer> b_age_g = nil;
  id<MTLBuffer> b_fmask = nil;
  id<MTLBuffer> b_vu = nil, b_vv = nil, b_vw_f = nil;
  id<MTLBuffer> b_vu2 = nil, b_vv2 = nil, b_vw2 = nil;
  id<MTLBuffer> b_solid_phi = nil, b_solid_open = nil;
};

struct MetalSteamContext {
  AngeloSteamSimDesc desc{};
  id<MTLBuffer> b_u = nil, b_v = nil, b_w = nil;
  id<MTLBuffer> b_u2 = nil, b_v2 = nil, b_w2 = nil;
  id<MTLBuffer> b_dens = nil, b_temp = nil, b_fuel = nil;
  id<MTLBuffer> b_fwd = nil, b_bwd = nil, b_tmp = nil;
  id<MTLBuffer> b_div = nil, b_p0 = nil, b_p1 = nil;
  id<MTLBuffer> b_wx = nil, b_wy = nil, b_wz = nil, b_omag = nil;
  id<MTLBuffer> b_solid = nil;
};

static AngeloApicGpuContext *metal_apic_create(const AngeloApicFluidDesc *desc,
                                               int32_t nx, int32_t ny, int32_t nz)
{
  ApicMetalPipelines &st = get_apic_metal();
  if (!st.ready) return nullptr;
  @autoreleasepool {
    auto *ctx = new (std::nothrow) MetalApicContext();
    if (!ctx) return nullptr;
    ctx->desc = *desc;
    ctx->nx = nx; ctx->ny = ny; ctx->nz = nz;
    ctx->bx = nx / kTileSide; ctx->by = ny / kTileSide; ctx->bz = nz / kTileSide;
    ctx->max_tiles = std::min(desc->max_tiles, ctx->bx * ctx->by * ctx->bz);
    ctx->pool_z = desc->domain_min[2];

    const size_t cap = size_t(desc->max_particles);
    const size_t pool_cells = size_t(ctx->max_tiles) * size_t(kTileCells);
    const size_t n_blocks = size_t(ctx->bx) * size_t(ctx->by) * size_t(ctx->bz);
    const size_t max_groups = std::max<size_t>(1u, (pool_cells + 255u) / 256u);

    ctx->b_pos = alloc_shared(st.dev, cap * 3u * sizeof(float));
    ctx->b_vel = alloc_shared(st.dev, cap * 3u * sizeof(float));
    ctx->b_C = alloc_shared(st.dev, cap * 9u * sizeof(float));
    ctx->b_age = alloc_shared(st.dev, cap * sizeof(float));
    ctx->b_tile_map = alloc_shared(st.dev, n_blocks * sizeof(int32_t));
    ctx->b_tile_coords = alloc_shared(st.dev, size_t(ctx->max_tiles) * 3u * sizeof(int32_t));
    ctx->b_mark = alloc_shared(st.dev, n_blocks * sizeof(uint32_t));
    ctx->b_u = alloc_shared(st.dev, pool_cells * sizeof(float));
    ctx->b_v = alloc_shared(st.dev, pool_cells * sizeof(float));
    ctx->b_w = alloc_shared(st.dev, pool_cells * sizeof(float));
    ctx->b_u2 = alloc_shared(st.dev, pool_cells * sizeof(float));
    ctx->b_v2 = alloc_shared(st.dev, pool_cells * sizeof(float));
    ctx->b_w2 = alloc_shared(st.dev, pool_cells * sizeof(float));
    ctx->b_uw = alloc_shared(st.dev, pool_cells * sizeof(float));
    ctx->b_vw = alloc_shared(st.dev, pool_cells * sizeof(float));
    ctx->b_ww = alloc_shared(st.dev, pool_cells * sizeof(float));
    ctx->b_rho = alloc_shared(st.dev, pool_cells * sizeof(float));
    ctx->b_c1 = alloc_shared(st.dev, pool_cells * sizeof(float));
    ctx->b_c2 = alloc_shared(st.dev, pool_cells * sizeof(float));
    ctx->b_kap = alloc_shared(st.dev, pool_cells * sizeof(float));
    ctx->b_kap2 = alloc_shared(st.dev, pool_cells * sizeof(float));
    ctx->b_p = alloc_shared(st.dev, pool_cells * sizeof(float));
    ctx->b_rhs = alloc_shared(st.dev, pool_cells * sizeof(float));
    ctx->b_r = alloc_shared(st.dev, pool_cells * sizeof(float));
    ctx->b_z = alloc_shared(st.dev, pool_cells * sizeof(float));
    ctx->b_d = alloc_shared(st.dev, pool_cells * sizeof(float));
    ctx->b_Ap = alloc_shared(st.dev, pool_cells * sizeof(float));
    ctx->b_pcg_state = alloc_shared(st.dev, sizeof(ApicPcgStateHost));
    ctx->b_part_dot = alloc_shared(st.dev, max_groups * sizeof(float));
    ctx->b_part_max = alloc_shared(st.dev, max_groups * sizeof(float));
    ctx->b_collider_hits = alloc_shared(st.dev, 16u);
    ctx->b_age_g = alloc_shared(st.dev, pool_cells * sizeof(float));
    ctx->b_fmask = alloc_shared(st.dev, pool_cells);
    ctx->b_vu = alloc_shared(st.dev, pool_cells);
    ctx->b_vv = alloc_shared(st.dev, pool_cells);
    ctx->b_vw_f = alloc_shared(st.dev, pool_cells);
    ctx->b_vu2 = alloc_shared(st.dev, pool_cells);
    ctx->b_vv2 = alloc_shared(st.dev, pool_cells);
    ctx->b_vw2 = alloc_shared(st.dev, pool_cells);
    ctx->b_solid_phi = alloc_shared(st.dev, 16u);
    ctx->b_solid_open = alloc_shared(st.dev, 16u);

    const bool ok = (ctx->b_pos && ctx->b_vel && ctx->b_C && ctx->b_age &&
                     ctx->b_tile_map && ctx->b_tile_coords && ctx->b_mark &&
                     ctx->b_u && ctx->b_v && ctx->b_w &&
                     ctx->b_u2 && ctx->b_v2 && ctx->b_w2 &&
                     ctx->b_uw && ctx->b_vw && ctx->b_ww &&
                     ctx->b_rho && ctx->b_c1 && ctx->b_c2 && ctx->b_kap && ctx->b_kap2 &&
                     ctx->b_p && ctx->b_rhs && ctx->b_r && ctx->b_z && ctx->b_d && ctx->b_Ap &&
                     ctx->b_pcg_state && ctx->b_part_dot && ctx->b_part_max && ctx->b_collider_hits &&
                     ctx->b_age_g && ctx->b_fmask &&
                     ctx->b_vu && ctx->b_vv && ctx->b_vw_f &&
                     ctx->b_vu2 && ctx->b_vv2 && ctx->b_vw2 &&
                     ctx->b_solid_phi && ctx->b_solid_open);
    if (!ok) {
      delete ctx;
      return nullptr;
    }
    return reinterpret_cast<AngeloApicGpuContext *>(ctx);
  }
}

static void metal_apic_destroy(AngeloApicGpuContext *gctx)
{
  @autoreleasepool {
    delete reinterpret_cast<MetalApicContext *>(gctx);
  }
}

static int32_t metal_apic_upload_solid(AngeloApicGpuContext *gctx,
                                       const float *solid_phi,
                                       const float *solid_open,
                                       int32_t num_cells)
{
  auto *ctx = reinterpret_cast<MetalApicContext *>(gctx);
  ApicMetalPipelines &st = get_apic_metal();
  if (!ctx || !st.ready || num_cells <= 0) return -1;
  @autoreleasepool {
    const size_t bytes = size_t(num_cells) * sizeof(float);
    ctx->b_solid_phi = alloc_shared(st.dev, bytes);
    ctx->b_solid_open = alloc_shared(st.dev, bytes);
    if (!ctx->b_solid_phi || !ctx->b_solid_open) return -2;
    std::memcpy([ctx->b_solid_phi contents], solid_phi, bytes);
    std::memcpy([ctx->b_solid_open contents], solid_open, bytes);
    ctx->has_solid = true;
    return 0;
  }
}

static int32_t metal_apic_upload_particles(AngeloApicGpuContext *gctx,
                                           const float *pos,
                                           const float *vel,
                                           const float *C,
                                           const float *age,
                                           int32_t count)
{
  auto *ctx = reinterpret_cast<MetalApicContext *>(gctx);
  if (!ctx || count < 0 || count > ctx->desc.max_particles) return -1;
  ctx->particle_count = count;
  if (count > 0) {
    std::memcpy([ctx->b_pos contents], pos, size_t(count) * 3u * sizeof(float));
    std::memcpy([ctx->b_vel contents], vel, size_t(count) * 3u * sizeof(float));
    std::memcpy([ctx->b_C contents], C, size_t(count) * 9u * sizeof(float));
    std::memcpy([ctx->b_age contents], age, size_t(count) * sizeof(float));
  }
  return 0;
}

static int32_t metal_apic_retile(MetalApicContext *ctx,
                                 ApicMetalPipelines &st,
                                 int32_t count,
                                 const AngeloApicFrameParams *fp,
                                 int32_t *out_required)
{
  const size_t n_blocks = size_t(ctx->bx) * size_t(ctx->by) * size_t(ctx->bz);
  uint32_t *mark_h = static_cast<uint32_t *>([ctx->b_mark contents]);
  std::memset(mark_h, 0, n_blocks * sizeof(uint32_t));

  if (count > 0) {
    ApicGpuParamsHost Pm{};
    Pm.nx = ctx->nx; Pm.ny = ctx->ny; Pm.nz = ctx->nz;
    Pm.bx = ctx->bx; Pm.by = ctx->by; Pm.bz = ctx->bz;
    Pm.count = count;
    Pm.dx = ctx->desc.dx; Pm.inv_dx = 1.0f / ctx->desc.dx;
    Pm.dmin_x = ctx->desc.domain_min[0];
    Pm.dmin_y = ctx->desc.domain_min[1];
    Pm.dmin_z = ctx->desc.domain_min[2];
    id<MTLCommandBuffer> cmd = [st.queue commandBuffer];
    id<MTLComputeCommandEncoder> enc = cmd ? [cmd computeCommandEncoder] : nil;
    if (!enc) return ANGELO_APIC_ERR_DEVICE_FAIL;
    [enc setBuffer:ctx->b_pos offset:0 atIndex:0];
    [enc setBuffer:ctx->b_mark offset:0 atIndex:1];
    [enc setBytes:&Pm length:sizeof(Pm) atIndex:2];
    dispatch_1d(enc, st.pso_mark, uint32_t(count));
    [enc endEncoding];
    [cmd commit];
    [cmd waitUntilCompleted];
    if ([cmd status] != MTLCommandBufferStatusCompleted) return ANGELO_APIC_ERR_DEVICE_FAIL;
  }

  if (fp && ctx->desc.emitter_mode == ANGELO_APIC_EMITTER_POUR_STREAM && fp->emit_active) {
    const float inv_tile = 1.0f / (ctx->desc.dx * float(kTileSide));
    int32_t tx = std::max(0, std::min(ctx->bx - 1, int32_t(std::floor((fp->inflow_pos[0] - ctx->desc.domain_min[0]) * inv_tile))));
    int32_t ty = std::max(0, std::min(ctx->by - 1, int32_t(std::floor((fp->inflow_pos[1] - ctx->desc.domain_min[1]) * inv_tile))));
    int32_t tz = std::max(0, std::min(ctx->bz - 1, int32_t(std::floor((fp->inflow_pos[2] - ctx->desc.domain_min[2]) * inv_tile))));
    for (int32_t dz = -1; dz <= 1; ++dz) {
      int32_t nz_ = tz + dz;
      if (nz_ < 0 || nz_ >= ctx->bz) continue;
      for (int32_t dy = -1; dy <= 1; ++dy) {
        int32_t ny_ = ty + dy;
        if (ny_ < 0 || ny_ >= ctx->by) continue;
        for (int32_t dx_ = -1; dx_ <= 1; ++dx_) {
          int32_t nx_ = tx + dx_;
          if (nx_ < 0 || nx_ >= ctx->bx) continue;
          mark_h[(size_t(nz_) * size_t(ctx->by) + size_t(ny_)) * size_t(ctx->bx) + size_t(nx_)] = 1u;
        }
      }
    }
  }

  int32_t *tmap_h = static_cast<int32_t *>([ctx->b_tile_map contents]);
  int32_t *tcrd_h = static_cast<int32_t *>([ctx->b_tile_coords contents]);
  std::fill(tmap_h, tmap_h + n_blocks, -1);
  int32_t required = 0;
  int32_t act = 0;
  for (int32_t tz = 0; tz < ctx->bz; ++tz) {
    for (int32_t ty = 0; ty < ctx->by; ++ty) {
      for (int32_t tx = 0; tx < ctx->bx; ++tx) {
        size_t idx = (size_t(tz) * size_t(ctx->by) + size_t(ty)) * size_t(ctx->bx) + size_t(tx);
        if (mark_h[idx] != 0u) {
          ++required;
          if (act < ctx->max_tiles) {
            tmap_h[idx] = act;
            tcrd_h[size_t(act) * 3 + 0] = tx;
            tcrd_h[size_t(act) * 3 + 1] = ty;
            tcrd_h[size_t(act) * 3 + 2] = tz;
            ++act;
          }
        }
      }
    }
  }
  ctx->active_tiles = act;
  ctx->last_tiles_required = required;
  if (out_required) *out_required = required;
  if (required > ctx->max_tiles) {
    return ANGELO_APIC_ERR_TILE_OVERFLOW;
  }
  return 0;
}

static int32_t metal_apic_step_substeps(AngeloApicGpuContext *gctx,
                                        const AngeloApicFrameParams *fp,
                                        int32_t num_substeps,
                                        float sub_dt,
                                        int32_t *inout_count,
                                        int32_t *out_active_tiles,
                                        int32_t *out_tiles_required,
                                        int32_t *out_mgpcg_iters,
                                        int32_t *out_pool_valid,
                                        int32_t *out_collider_hits,
                                        int32_t *out_pressure_solver,
                                        float *out_pool_z,
                                        float *out_max_speed,
                                        float *out_max_div)
{
  auto *ctx = reinterpret_cast<MetalApicContext *>(gctx);
  ApicMetalPipelines &st = get_apic_metal();
  if (!ctx || !st.ready || !fp || !inout_count) return ANGELO_APIC_ERR_INVALID_ARG;
  std::lock_guard<std::mutex> lk(st.mtx);
  @autoreleasepool {
    int32_t count = *inout_count;
    const float dx = ctx->desc.dx;
    const float inv_dx = 1.0f / dx;
    float t_now = fp->sim_time;

    float *pos_h = static_cast<float *>([ctx->b_pos contents]);
    float *vel_h = static_cast<float *>([ctx->b_vel contents]);
    float *C_h = static_cast<float *>([ctx->b_C contents]);
    float *age_h = static_cast<float *>([ctx->b_age contents]);
    auto *pcg_h = static_cast<ApicPcgStateHost *>([ctx->b_pcg_state contents]);
    uint32_t *hits_h = static_cast<uint32_t *>([ctx->b_collider_hits contents]);
    std::memset(pcg_h, 0, sizeof(*pcg_h));
    *hits_h = 0u;

    for (int32_t sub = 0; sub < num_substeps; ++sub) {
      /* 1. Continuous spout inflow directly into shared unified-memory buffers (zero copy). */
      if (ctx->desc.emitter_mode == ANGELO_APIC_EMITTER_POUR_STREAM && fp->emit_active &&
          fp->flow_rate_m3_s > 0.0f && fp->inflow_radius_m > 0.0f && count < ctx->desc.max_particles)
      {
        float flutter = 1.0f;
        if (fp->flutter_amp > 1e-5f) {
          float s = 0.0f;
          for (int32_t m = 1; m <= 6; ++m) {
            float freq = 1.7f * float(m) * float(m) * 0.55f + 0.9f * float(m);
            float ph = float(hash_u32_m(uint32_t(ctx->desc.seed + m * 97))) * (2.0f * kPi / 4294967296.0f);
            s += std::sin(2.0f * kPi * freq * t_now + ph) / float(m);
          }
          flutter = std::max(0.6f, std::min(1.4f, 1.0f + fp->flutter_amp * 0.45f * s));
        }
        float wx_o = (fp->wander_amp_m > 1e-7f) ? (fp->wander_amp_m * std::sin(2.0f * kPi * 1.15f * t_now + 0.4f)) : 0.0f;
        float wy_o = (fp->wander_amp_m > 1e-7f) ? (fp->wander_amp_m * std::cos(2.0f * kPi * 0.87f * t_now + 1.7f)) : 0.0f;
        const double vp = (double(dx) * double(dx) * double(dx)) / double(std::max(1, ctx->desc.particles_per_cell));
        const double target_vol = double(fp->flow_rate_m3_s) * double(flutter) * double(sub_dt) + ctx->volume_debt;
        int32_t n_emit = int32_t(std::floor(target_vol / std::max(1e-18, vp)));
        if (n_emit > 0) {
          n_emit = std::min(n_emit, ctx->desc.max_particles - count);
          ctx->volume_debt = std::max(0.0, target_vol - double(n_emit) * vp);
          const float dz_slab = std::max(dx * 0.5f, std::fabs(fp->inflow_vel[2]) * sub_dt);
          constexpr float kGA = 2.39996322972865332f;
          for (int32_t k = 0; k < n_emit; ++k) {
            const uint64_t seq = ctx->emit_seq++;
            const float rad = fp->inflow_radius_m * std::sqrt(std::min(0.995f, hash_f01_m(uint32_t(seq * 3u + 1u))));
            const float ang = float(seq) * kGA + hash_f01_m(uint32_t(seq * 3u + 2u)) * 0.35f;
            const int32_t id = count++;
            pos_h[size_t(id) * 3 + 0] = fp->inflow_pos[0] + wx_o + rad * std::cos(ang);
            pos_h[size_t(id) * 3 + 1] = fp->inflow_pos[1] + wy_o + rad * std::sin(ang);
            pos_h[size_t(id) * 3 + 2] = fp->inflow_pos[2] - ((float(k) + 0.5f) / float(n_emit)) * dz_slab;
            const float rr = rad / std::max(1e-6f, fp->inflow_radius_m);
            const float par = 1.0f + 0.15f * (1.0f - rr * rr);
            vel_h[size_t(id) * 3 + 0] = fp->inflow_vel[0];
            vel_h[size_t(id) * 3 + 1] = fp->inflow_vel[1];
            vel_h[size_t(id) * 3 + 2] = fp->inflow_vel[2] * par;
            std::memset(&C_h[size_t(id) * 9], 0, 9u * sizeof(float));
            age_h[size_t(id)] = t_now;
          }
        }
        else {
          ctx->volume_debt = target_vol;
        }
      }

      ctx->particle_count = count;
      if (count == 0) {
        t_now += sub_dt;
        continue;
      }

      /* 2. GPU-accelerated sparse 8x8x8 tile activation with explicit overflow detection. */
      const int32_t rint = std::max(1, ctx->desc.retile_interval);
      if (ctx->active_tiles == 0 || (ctx->step_counter % rint) == 0) {
        int32_t req = 0;
        int32_t rrc = metal_apic_retile(ctx, st, count, fp, &req);
        if (rrc < 0) {
          *inout_count = count;
          if (out_active_tiles) *out_active_tiles = ctx->active_tiles;
          if (out_tiles_required) *out_tiles_required = req;
          return rrc;
        }
      }
      if (ctx->active_tiles <= 0) {
        t_now += sub_dt;
        continue;
      }

      const uint32_t n_cells = uint32_t(ctx->active_tiles) * uint32_t(kTileCells);
      const uint32_t n_groups = (n_cells + 255u) / 256u;
      ApicGpuParamsHost P{};
      P.nx = ctx->nx; P.ny = ctx->ny; P.nz = ctx->nz;
      P.bx = ctx->bx; P.by = ctx->by; P.bz = ctx->bz;
      P.active_tiles = ctx->active_tiles;
      P.count = count;
      P.particles_per_cell = ctx->desc.particles_per_cell;
      P.has_solid = ctx->has_solid ? 1 : 0;
      P.spout_on = (ctx->desc.emitter_mode == ANGELO_APIC_EMITTER_POUR_STREAM && fp->emit_active) ? 1 : 0;
      P.dx = dx; P.inv_dx = inv_dx; P.dt = sub_dt;
      P.dmin_x = ctx->desc.domain_min[0]; P.dmin_y = ctx->desc.domain_min[1]; P.dmin_z = ctx->desc.domain_min[2];
      P.dmax_x = ctx->desc.domain_max[0]; P.dmax_y = ctx->desc.domain_max[1]; P.dmax_z = ctx->desc.domain_max[2];
      P.gx = ctx->desc.gravity[0] - fp->container_accel[0];
      P.gy = ctx->desc.gravity[1] - fp->container_accel[1];
      P.gz = ctx->desc.gravity[2] - fp->container_accel[2];
      P.rest_density = ctx->desc.rest_density;
      P.surface_tension = ctx->desc.surface_tension;
      P.sigma_coeff = (ctx->desc.surface_tension > 1e-7f)
                          ? (ctx->desc.surface_tension / std::max(1.0f, ctx->desc.rest_density)) *
                                (sub_dt * inv_dx * inv_dx)
                          : 0.0f;
      P.nu = ctx->desc.kinematic_viscosity;
      P.foam_nu = ctx->desc.foam_viscosity;
      P.foam_drag_lin = ctx->desc.foam_drag_linear;
      P.foam_drag_quad = ctx->desc.foam_drag_quad;
      P.foam_reach = ctx->desc.foam_reach_m;
      P.foam_ramp = std::max(0.0f, std::min(1.0f, fp->foam_ramp));
      P.pool_z = ctx->pool_z;
      P.vol_k = std::max(0.0f, std::min(0.25f, ctx->desc.volume_correction));
      P.inflow_x = fp->inflow_pos[0]; P.inflow_y = fp->inflow_pos[1]; P.inflow_z = fp->inflow_pos[2];
      P.inflow_r = fp->inflow_radius_m;
      P.inflow_vx = fp->inflow_vel[0]; P.inflow_vy = fp->inflow_vel[1]; P.inflow_vz = fp->inflow_vel[2];
      P.pcg_tol = (ctx->desc.mgpcg_tol > 0.0f) ? ctx->desc.mgpcg_tol : 1e-4f;

      /* Encode P2G -> Forces -> Viscosity -> Extrapolate -> SolidBC -> Blur/Curv -> RHS -> GPU SSOR-PCG -> Project -> G2P. */
      id<MTLCommandBuffer> cmd = [st.queue commandBuffer];
      id<MTLComputeCommandEncoder> enc = cmd ? [cmd computeCommandEncoder] : nil;
      if (!enc) return ANGELO_APIC_ERR_DEVICE_FAIL;

      [enc setBuffer:ctx->b_u offset:0 atIndex:0];
      [enc setBuffer:ctx->b_v offset:0 atIndex:1];
      [enc setBuffer:ctx->b_w offset:0 atIndex:2];
      [enc setBuffer:ctx->b_uw offset:0 atIndex:3];
      [enc setBuffer:ctx->b_vw offset:0 atIndex:4];
      [enc setBuffer:ctx->b_ww offset:0 atIndex:5];
      [enc setBuffer:ctx->b_rho offset:0 atIndex:6];
      [enc setBuffer:ctx->b_age_g offset:0 atIndex:7];
      [enc setBytes:&P length:sizeof(P) atIndex:8];
      dispatch_1d(enc, st.pso_zero, n_cells);

      [enc setBuffer:ctx->b_pos offset:0 atIndex:0];
      [enc setBuffer:ctx->b_vel offset:0 atIndex:1];
      [enc setBuffer:ctx->b_C offset:0 atIndex:2];
      [enc setBuffer:ctx->b_age offset:0 atIndex:3];
      [enc setBuffer:ctx->b_tile_map offset:0 atIndex:4];
      [enc setBuffer:ctx->b_u offset:0 atIndex:5];
      [enc setBuffer:ctx->b_v offset:0 atIndex:6];
      [enc setBuffer:ctx->b_w offset:0 atIndex:7];
      [enc setBuffer:ctx->b_uw offset:0 atIndex:8];
      [enc setBuffer:ctx->b_vw offset:0 atIndex:9];
      [enc setBuffer:ctx->b_ww offset:0 atIndex:10];
      [enc setBuffer:ctx->b_rho offset:0 atIndex:11];
      [enc setBuffer:ctx->b_age_g offset:0 atIndex:12];
      [enc setBytes:&P length:sizeof(P) atIndex:13];
      dispatch_1d(enc, st.pso_p2g, uint32_t(count));

      [enc setBuffer:ctx->b_tile_coords offset:0 atIndex:0];
      [enc setBuffer:ctx->b_u offset:0 atIndex:1];
      [enc setBuffer:ctx->b_v offset:0 atIndex:2];
      [enc setBuffer:ctx->b_w offset:0 atIndex:3];
      [enc setBuffer:ctx->b_uw offset:0 atIndex:4];
      [enc setBuffer:ctx->b_vw offset:0 atIndex:5];
      [enc setBuffer:ctx->b_ww offset:0 atIndex:6];
      [enc setBuffer:ctx->b_rho offset:0 atIndex:7];
      [enc setBuffer:ctx->b_age_g offset:0 atIndex:8];
      [enc setBuffer:ctx->b_vu offset:0 atIndex:9];
      [enc setBuffer:ctx->b_vv offset:0 atIndex:10];
      [enc setBuffer:ctx->b_vw_f offset:0 atIndex:11];
      [enc setBuffer:ctx->b_c2 offset:0 atIndex:12];
      [enc setBuffer:ctx->b_solid_open offset:0 atIndex:13];
      [enc setBytes:&P length:sizeof(P) atIndex:14];
      dispatch_1d(enc, st.pso_norm, n_cells);

      if (std::max(P.nu, P.foam_nu) > 1e-8f) {
        [enc setBuffer:ctx->b_tile_coords offset:0 atIndex:0];
        [enc setBuffer:ctx->b_tile_map offset:0 atIndex:1];
        [enc setBuffer:ctx->b_u offset:0 atIndex:2];
        [enc setBuffer:ctx->b_v offset:0 atIndex:3];
        [enc setBuffer:ctx->b_w offset:0 atIndex:4];
        [enc setBuffer:ctx->b_vu offset:0 atIndex:5];
        [enc setBuffer:ctx->b_vv offset:0 atIndex:6];
        [enc setBuffer:ctx->b_vw_f offset:0 atIndex:7];
        [enc setBuffer:ctx->b_u2 offset:0 atIndex:8];
        [enc setBuffer:ctx->b_v2 offset:0 atIndex:9];
        [enc setBuffer:ctx->b_w2 offset:0 atIndex:10];
        [enc setBytes:&P length:sizeof(P) atIndex:11];
        dispatch_1d(enc, st.pso_visc, n_cells);
        std::swap(ctx->b_u, ctx->b_u2);
        std::swap(ctx->b_v, ctx->b_v2);
        std::swap(ctx->b_w, ctx->b_w2);
      }

      for (int32_t ex = 0; ex < 2; ++ex) {
        [enc setBuffer:ctx->b_tile_coords offset:0 atIndex:0];
        [enc setBuffer:ctx->b_tile_map offset:0 atIndex:1];
        [enc setBuffer:ctx->b_u offset:0 atIndex:2];
        [enc setBuffer:ctx->b_v offset:0 atIndex:3];
        [enc setBuffer:ctx->b_w offset:0 atIndex:4];
        [enc setBuffer:ctx->b_vu offset:0 atIndex:5];
        [enc setBuffer:ctx->b_vv offset:0 atIndex:6];
        [enc setBuffer:ctx->b_vw_f offset:0 atIndex:7];
        [enc setBuffer:ctx->b_u2 offset:0 atIndex:8];
        [enc setBuffer:ctx->b_v2 offset:0 atIndex:9];
        [enc setBuffer:ctx->b_w2 offset:0 atIndex:10];
        [enc setBuffer:ctx->b_vu2 offset:0 atIndex:11];
        [enc setBuffer:ctx->b_vv2 offset:0 atIndex:12];
        [enc setBuffer:ctx->b_vw2 offset:0 atIndex:13];
        [enc setBytes:&P length:sizeof(P) atIndex:14];
        dispatch_1d(enc, st.pso_extr, n_cells);
        std::swap(ctx->b_u, ctx->b_u2); std::swap(ctx->b_v, ctx->b_v2); std::swap(ctx->b_w, ctx->b_w2);
        std::swap(ctx->b_vu, ctx->b_vu2); std::swap(ctx->b_vv, ctx->b_vv2); std::swap(ctx->b_vw_f, ctx->b_vw2);
      }

      [enc setBuffer:ctx->b_tile_coords offset:0 atIndex:0];
      [enc setBuffer:ctx->b_solid_open offset:0 atIndex:1];
      [enc setBuffer:ctx->b_u offset:0 atIndex:2];
      [enc setBuffer:ctx->b_v offset:0 atIndex:3];
      [enc setBuffer:ctx->b_w offset:0 atIndex:4];
      [enc setBytes:&P length:sizeof(P) atIndex:5];
      dispatch_1d(enc, st.pso_solid, n_cells);

      /* Blur c2 -> c1 (sets fluid_mask), then c1 -> c2 + curvature + kap smooth. */
      P.rb_color = 0;
      [enc setBuffer:ctx->b_tile_coords offset:0 atIndex:0];
      [enc setBuffer:ctx->b_tile_map offset:0 atIndex:1];
      [enc setBuffer:ctx->b_solid_open offset:0 atIndex:2];
      [enc setBuffer:ctx->b_c2 offset:0 atIndex:3];
      [enc setBuffer:ctx->b_c1 offset:0 atIndex:4];
      [enc setBuffer:ctx->b_fmask offset:0 atIndex:5];
      [enc setBytes:&P length:sizeof(P) atIndex:6];
      dispatch_1d(enc, st.pso_blur, n_cells);

      if (P.surface_tension > 1e-7f) {
        P.rb_color = 1;
        [enc setBuffer:ctx->b_tile_coords offset:0 atIndex:0];
        [enc setBuffer:ctx->b_tile_map offset:0 atIndex:1];
        [enc setBuffer:ctx->b_solid_open offset:0 atIndex:2];
        [enc setBuffer:ctx->b_c1 offset:0 atIndex:3];
        [enc setBuffer:ctx->b_c2 offset:0 atIndex:4];
        [enc setBuffer:ctx->b_fmask offset:0 atIndex:5];
        [enc setBytes:&P length:sizeof(P) atIndex:6];
        dispatch_1d(enc, st.pso_blur, n_cells);

        [enc setBuffer:ctx->b_tile_coords offset:0 atIndex:0];
        [enc setBuffer:ctx->b_tile_map offset:0 atIndex:1];
        [enc setBuffer:ctx->b_c1 offset:0 atIndex:2];
        [enc setBuffer:ctx->b_c2 offset:0 atIndex:3];
        [enc setBuffer:ctx->b_kap offset:0 atIndex:4];
        [enc setBytes:&P length:sizeof(P) atIndex:5];
        dispatch_1d(enc, st.pso_curv, n_cells);

        [enc setBuffer:ctx->b_tile_coords offset:0 atIndex:0];
        [enc setBuffer:ctx->b_tile_map offset:0 atIndex:1];
        [enc setBuffer:ctx->b_c1 offset:0 atIndex:2];
        [enc setBuffer:ctx->b_kap offset:0 atIndex:3];
        [enc setBuffer:ctx->b_kap2 offset:0 atIndex:4];
        [enc setBytes:&P length:sizeof(P) atIndex:5];
        dispatch_1d(enc, st.pso_ksm, n_cells);
      }

      /* Build coupled pressure + capillary RHS. */
      [enc setBuffer:ctx->b_tile_coords offset:0 atIndex:0];
      [enc setBuffer:ctx->b_tile_map offset:0 atIndex:1];
      [enc setBuffer:ctx->b_solid_open offset:0 atIndex:2];
      [enc setBuffer:ctx->b_fmask offset:0 atIndex:3];
      [enc setBuffer:ctx->b_u offset:0 atIndex:4];
      [enc setBuffer:ctx->b_v offset:0 atIndex:5];
      [enc setBuffer:ctx->b_w offset:0 atIndex:6];
      [enc setBuffer:ctx->b_rho offset:0 atIndex:7];
      [enc setBuffer:ctx->b_c1 offset:0 atIndex:8];
      [enc setBuffer:ctx->b_kap2 offset:0 atIndex:9];
      [enc setBuffer:ctx->b_rhs offset:0 atIndex:10];
      [enc setBuffer:ctx->b_p offset:0 atIndex:11];
      [enc setBytes:&P length:sizeof(P) atIndex:12];
      dispatch_1d(enc, st.pso_rhs, n_cells);

      /* Zero-sync GPU Symmetric-RBGS Preconditioned Conjugate Gradient (PCG_RBGS). */
      auto encode_sym_rbgs = [&](id<MTLBuffer> rhs_buf, id<MTLBuffer> x_buf) {
        const int32_t seq[3] = {0, 1, 0};
        for (int32_t c_idx = 0; c_idx < 3; ++c_idx) {
          P.rb_color = seq[c_idx];
          [enc setBuffer:ctx->b_tile_coords offset:0 atIndex:0];
          [enc setBuffer:ctx->b_tile_map offset:0 atIndex:1];
          [enc setBuffer:ctx->b_solid_open offset:0 atIndex:2];
          [enc setBuffer:ctx->b_fmask offset:0 atIndex:3];
          [enc setBuffer:ctx->b_c1 offset:0 atIndex:4];
          [enc setBuffer:rhs_buf offset:0 atIndex:5];
          [enc setBuffer:x_buf offset:0 atIndex:6];
          [enc setBuffer:ctx->b_pcg_state offset:0 atIndex:7];
          [enc setBytes:&P length:sizeof(P) atIndex:8];
          dispatch_1d(enc, st.pso_rbgs, n_cells);
        }
      };

      [enc setBuffer:ctx->b_fmask offset:0 atIndex:0];
      [enc setBuffer:ctx->b_rhs offset:0 atIndex:1];
      [enc setBuffer:ctx->b_p offset:0 atIndex:2];
      [enc setBuffer:ctx->b_r offset:0 atIndex:3];
      [enc setBuffer:ctx->b_z offset:0 atIndex:4];
      [enc setBuffer:ctx->b_d offset:0 atIndex:5];
      [enc setBuffer:ctx->b_Ap offset:0 atIndex:6];
      [enc setBuffer:ctx->b_pcg_state offset:0 atIndex:7];
      [enc setBytes:&P length:sizeof(P) atIndex:8];
      dispatch_1d(enc, st.pso_pcg_init, n_cells);

      encode_sym_rbgs(ctx->b_r, ctx->b_z);

      [enc setBuffer:ctx->b_fmask offset:0 atIndex:0];
      [enc setBuffer:ctx->b_z offset:0 atIndex:1];
      [enc setBuffer:ctx->b_d offset:0 atIndex:2];
      [enc setBytes:&P length:sizeof(P) atIndex:3];
      dispatch_1d(enc, st.pso_pcg_init_d, n_cells);

      [enc setBuffer:ctx->b_r offset:0 atIndex:0];
      [enc setBuffer:ctx->b_z offset:0 atIndex:1];
      [enc setBuffer:ctx->b_fmask offset:0 atIndex:2];
      [enc setBuffer:ctx->b_part_dot offset:0 atIndex:3];
      [enc setBuffer:ctx->b_part_max offset:0 atIndex:4];
      [enc setBuffer:ctx->b_pcg_state offset:0 atIndex:5];
      [enc setBytes:&P length:sizeof(P) atIndex:6];
      dispatch_groups_256(enc, st.pso_pcg_reduce, n_groups);

      [enc setBuffer:ctx->b_part_dot offset:0 atIndex:0];
      [enc setBuffer:ctx->b_part_max offset:0 atIndex:1];
      [enc setBuffer:ctx->b_pcg_state offset:0 atIndex:2];
      [enc setBytes:&P length:sizeof(P) atIndex:3];
      dispatch_groups_256(enc, st.pso_pcg_fin_init, 1u);

      const int32_t max_pcg_it = std::max(4, std::min(64, ctx->desc.mgpcg_max_iters));
      for (int32_t it = 0; it < max_pcg_it; ++it) {
        [enc setBuffer:ctx->b_tile_coords offset:0 atIndex:0];
        [enc setBuffer:ctx->b_tile_map offset:0 atIndex:1];
        [enc setBuffer:ctx->b_solid_open offset:0 atIndex:2];
        [enc setBuffer:ctx->b_fmask offset:0 atIndex:3];
        [enc setBuffer:ctx->b_c1 offset:0 atIndex:4];
        [enc setBuffer:ctx->b_d offset:0 atIndex:5];
        [enc setBuffer:ctx->b_Ap offset:0 atIndex:6];
        [enc setBuffer:ctx->b_pcg_state offset:0 atIndex:7];
        [enc setBytes:&P length:sizeof(P) atIndex:8];
        dispatch_1d(enc, st.pso_matvec, n_cells);

        [enc setBuffer:ctx->b_d offset:0 atIndex:0];
        [enc setBuffer:ctx->b_Ap offset:0 atIndex:1];
        [enc setBuffer:ctx->b_fmask offset:0 atIndex:2];
        [enc setBuffer:ctx->b_part_dot offset:0 atIndex:3];
        [enc setBuffer:ctx->b_part_max offset:0 atIndex:4];
        [enc setBuffer:ctx->b_pcg_state offset:0 atIndex:5];
        [enc setBytes:&P length:sizeof(P) atIndex:6];
        dispatch_groups_256(enc, st.pso_pcg_reduce, n_groups);

        [enc setBuffer:ctx->b_part_dot offset:0 atIndex:0];
        [enc setBuffer:ctx->b_pcg_state offset:0 atIndex:1];
        dispatch_groups_256(enc, st.pso_pcg_fin_alpha, 1u);

        [enc setBuffer:ctx->b_fmask offset:0 atIndex:0];
        [enc setBuffer:ctx->b_d offset:0 atIndex:1];
        [enc setBuffer:ctx->b_Ap offset:0 atIndex:2];
        [enc setBuffer:ctx->b_p offset:0 atIndex:3];
        [enc setBuffer:ctx->b_r offset:0 atIndex:4];
        [enc setBuffer:ctx->b_z offset:0 atIndex:5];
        [enc setBuffer:ctx->b_pcg_state offset:0 atIndex:6];
        [enc setBytes:&P length:sizeof(P) atIndex:7];
        dispatch_1d(enc, st.pso_pcg_update_pr, n_cells);

        encode_sym_rbgs(ctx->b_r, ctx->b_z);

        [enc setBuffer:ctx->b_r offset:0 atIndex:0];
        [enc setBuffer:ctx->b_z offset:0 atIndex:1];
        [enc setBuffer:ctx->b_fmask offset:0 atIndex:2];
        [enc setBuffer:ctx->b_part_dot offset:0 atIndex:3];
        [enc setBuffer:ctx->b_part_max offset:0 atIndex:4];
        [enc setBuffer:ctx->b_pcg_state offset:0 atIndex:5];
        [enc setBytes:&P length:sizeof(P) atIndex:6];
        dispatch_groups_256(enc, st.pso_pcg_reduce, n_groups);

        [enc setBuffer:ctx->b_part_dot offset:0 atIndex:0];
        [enc setBuffer:ctx->b_part_max offset:0 atIndex:1];
        [enc setBuffer:ctx->b_pcg_state offset:0 atIndex:2];
        [enc setBytes:&P length:sizeof(P) atIndex:3];
        dispatch_groups_256(enc, st.pso_pcg_fin_beta, 1u);

        [enc setBuffer:ctx->b_fmask offset:0 atIndex:0];
        [enc setBuffer:ctx->b_z offset:0 atIndex:1];
        [enc setBuffer:ctx->b_d offset:0 atIndex:2];
        [enc setBuffer:ctx->b_pcg_state offset:0 atIndex:3];
        [enc setBytes:&P length:sizeof(P) atIndex:4];
        dispatch_1d(enc, st.pso_pcg_update_d, n_cells);
      }

      /* Project velocities with ghost-fluid capillary jump. */
      [enc setBuffer:ctx->b_tile_coords offset:0 atIndex:0];
      [enc setBuffer:ctx->b_tile_map offset:0 atIndex:1];
      [enc setBuffer:ctx->b_solid_open offset:0 atIndex:2];
      [enc setBuffer:ctx->b_fmask offset:0 atIndex:3];
      [enc setBuffer:ctx->b_c1 offset:0 atIndex:4];
      [enc setBuffer:ctx->b_kap2 offset:0 atIndex:5];
      [enc setBuffer:ctx->b_p offset:0 atIndex:6];
      [enc setBuffer:ctx->b_u offset:0 atIndex:7];
      [enc setBuffer:ctx->b_v offset:0 atIndex:8];
      [enc setBuffer:ctx->b_w offset:0 atIndex:9];
      [enc setBuffer:ctx->b_vu offset:0 atIndex:10];
      [enc setBuffer:ctx->b_vv offset:0 atIndex:11];
      [enc setBuffer:ctx->b_vw_f offset:0 atIndex:12];
      [enc setBuffer:ctx->b_uw offset:0 atIndex:13];
      [enc setBuffer:ctx->b_vw offset:0 atIndex:14];
      [enc setBuffer:ctx->b_ww offset:0 atIndex:15];
      [enc setBytes:&P length:sizeof(P) atIndex:16];
      dispatch_1d(enc, st.pso_proj, n_cells);

      /* Measure real post-projection divergence on the final substep. */
      if (sub == num_substeps - 1) {
        [enc setBuffer:ctx->b_tile_coords offset:0 atIndex:0];
        [enc setBuffer:ctx->b_tile_map offset:0 atIndex:1];
        [enc setBuffer:ctx->b_fmask offset:0 atIndex:2];
        [enc setBuffer:ctx->b_u offset:0 atIndex:3];
        [enc setBuffer:ctx->b_v offset:0 atIndex:4];
        [enc setBuffer:ctx->b_w offset:0 atIndex:5];
        [enc setBuffer:ctx->b_part_max offset:0 atIndex:6];
        [enc setBytes:&P length:sizeof(P) atIndex:7];
        dispatch_groups_256(enc, st.pso_max_div, n_groups);

        [enc setBuffer:ctx->b_part_max offset:0 atIndex:0];
        [enc setBuffer:ctx->b_pcg_state offset:0 atIndex:1];
        dispatch_groups_256(enc, st.pso_fin_max_div, 1u);
      }

      for (int32_t ex = 0; ex < 3; ++ex) {
        [enc setBuffer:ctx->b_tile_coords offset:0 atIndex:0];
        [enc setBuffer:ctx->b_tile_map offset:0 atIndex:1];
        [enc setBuffer:ctx->b_u offset:0 atIndex:2];
        [enc setBuffer:ctx->b_v offset:0 atIndex:3];
        [enc setBuffer:ctx->b_w offset:0 atIndex:4];
        [enc setBuffer:ctx->b_vu offset:0 atIndex:5];
        [enc setBuffer:ctx->b_vv offset:0 atIndex:6];
        [enc setBuffer:ctx->b_vw_f offset:0 atIndex:7];
        [enc setBuffer:ctx->b_u2 offset:0 atIndex:8];
        [enc setBuffer:ctx->b_v2 offset:0 atIndex:9];
        [enc setBuffer:ctx->b_w2 offset:0 atIndex:10];
        [enc setBuffer:ctx->b_vu2 offset:0 atIndex:11];
        [enc setBuffer:ctx->b_vv2 offset:0 atIndex:12];
        [enc setBuffer:ctx->b_vw2 offset:0 atIndex:13];
        [enc setBytes:&P length:sizeof(P) atIndex:14];
        dispatch_1d(enc, st.pso_extr, n_cells);
        std::swap(ctx->b_u, ctx->b_u2); std::swap(ctx->b_v, ctx->b_v2); std::swap(ctx->b_w, ctx->b_w2);
        std::swap(ctx->b_vu, ctx->b_vu2); std::swap(ctx->b_vv, ctx->b_vv2); std::swap(ctx->b_vw_f, ctx->b_vw2);
      }

      [enc setBuffer:ctx->b_tile_coords offset:0 atIndex:0];
      [enc setBuffer:ctx->b_solid_open offset:0 atIndex:1];
      [enc setBuffer:ctx->b_u offset:0 atIndex:2];
      [enc setBuffer:ctx->b_v offset:0 atIndex:3];
      [enc setBuffer:ctx->b_w offset:0 atIndex:4];
      [enc setBytes:&P length:sizeof(P) atIndex:5];
      dispatch_1d(enc, st.pso_solid, n_cells);

      /* RK2 Midpoint G2P + Affine C + Solid SDF Push-Out on Metal GPU. */
      [enc setBuffer:ctx->b_pos offset:0 atIndex:0];
      [enc setBuffer:ctx->b_vel offset:0 atIndex:1];
      [enc setBuffer:ctx->b_C offset:0 atIndex:2];
      [enc setBuffer:ctx->b_tile_map offset:0 atIndex:3];
      [enc setBuffer:ctx->b_u offset:0 atIndex:4];
      [enc setBuffer:ctx->b_v offset:0 atIndex:5];
      [enc setBuffer:ctx->b_w offset:0 atIndex:6];
      [enc setBuffer:ctx->b_solid_phi offset:0 atIndex:7];
      [enc setBuffer:ctx->b_collider_hits offset:0 atIndex:8];
      [enc setBytes:&P length:sizeof(P) atIndex:9];
      dispatch_1d(enc, st.pso_g2p, uint32_t(count));

      [enc endEncoding];
      [cmd commit];
      [cmd waitUntilCompleted];
      if ([cmd status] != MTLCommandBufferStatusCompleted) return ANGELO_APIC_ERR_DEVICE_FAIL;

      t_now += sub_dt;
      ++ctx->step_counter;
    }

    /* Sample peak velocity & resting pool height from zero-copy unified memory. */
    float max_s2 = 0.0f;
    std::vector<float> slow_z;
    slow_z.reserve(size_t(std::min(count, 4096)));
    const int32_t stride = std::max(1, count / 4096);
    const float nozzle_cap = fp->emit_active ? (fp->inflow_pos[2] - ctx->desc.dx * 4.0f) : (ctx->desc.domain_max[2] + 1.0f);
    for (int32_t p = 0; p < count; p += stride) {
      float vx = vel_h[size_t(p) * 3 + 0], vy = vel_h[size_t(p) * 3 + 1], vz = vel_h[size_t(p) * 3 + 2];
      float pz = pos_h[size_t(p) * 3 + 2];
      float s2 = vx * vx + vy * vy + vz * vz;
      if (std::isfinite(s2) && s2 > max_s2) max_s2 = s2;
      if (std::isfinite(pz) && std::fabs(vz) < 0.30f && pz <= nozzle_cap) slow_z.push_back(pz);
    }
    if (slow_z.size() >= 8u) {
      size_t k90 = (slow_z.size() * 90u) / 100u;
      std::nth_element(slow_z.begin(), slow_z.begin() + ptrdiff_t(k90), slow_z.end());
      ctx->pool_z = slow_z[k90];
      ctx->pool_valid = true;
    }

    *inout_count = count;
    ctx->particle_count = count;
    if (out_active_tiles) *out_active_tiles = ctx->active_tiles;
    if (out_tiles_required) *out_tiles_required = ctx->last_tiles_required;
    if (out_mgpcg_iters) *out_mgpcg_iters = num_substeps > 0 ? (pcg_h->total_iters / num_substeps) : 0;
    if (out_pool_valid) *out_pool_valid = ctx->pool_valid ? 1 : 0;
    if (out_collider_hits) *out_collider_hits = int32_t(*hits_h);
    if (out_pressure_solver) *out_pressure_solver = ANGELO_APIC_PRESSURE_PCG_RBGS;
    if (out_pool_z) *out_pool_z = ctx->pool_z;
    if (out_max_speed) *out_max_speed = std::sqrt(max_s2);
    if (out_max_div) *out_max_div = std::isfinite(pcg_h->max_div) ? pcg_h->max_div : 0.0f;
    return ANGELO_GPUSIM_BACKEND_METAL;
  }
}

static int32_t metal_apic_read_particles(AngeloApicGpuContext *gctx,
                                         int32_t count,
                                         float *out_pos,
                                         float *out_vel,
                                         float *out_C,
                                         float *out_age)
{
  auto *ctx = reinterpret_cast<MetalApicContext *>(gctx);
  if (!ctx || count <= 0) return 0;
  if (out_pos) std::memcpy(out_pos, [ctx->b_pos contents], size_t(count) * 3u * sizeof(float));
  if (out_vel) std::memcpy(out_vel, [ctx->b_vel contents], size_t(count) * 3u * sizeof(float));
  if (out_C) std::memcpy(out_C, [ctx->b_C contents], size_t(count) * 9u * sizeof(float));
  if (out_age) std::memcpy(out_age, [ctx->b_age contents], size_t(count) * sizeof(float));
  return 0;
}

static int32_t metal_apic_read_surface_grid(AngeloApicGpuContext *gctx,
                                            float *out_c1,
                                            float *out_u,
                                            float *out_v,
                                            float *out_w,
                                            float *out_age,
                                            int32_t *out_active_tiles,
                                            int32_t *out_tile_coords,
                                            int32_t *out_tile_map)
{
  auto *ctx = reinterpret_cast<MetalApicContext *>(gctx);
  ApicMetalPipelines &st = get_apic_metal();
  if (!ctx || !st.ready) return ANGELO_APIC_ERR_INVALID_ARG;
  std::lock_guard<std::mutex> lk(st.mtx);
  @autoreleasepool {
    /* Zero-lag post-advection surface reconstruction from FINAL particle positions! */
    if (ctx->particle_count > 0) {
      if (ctx->active_tiles <= 0) {
        int32_t req = 0;
        int32_t rrc = metal_apic_retile(ctx, st, ctx->particle_count, nullptr, &req);
        if (rrc < 0) return rrc;
      }
      if (ctx->active_tiles > 0) {
        const uint32_t n_cells = uint32_t(ctx->active_tiles) * uint32_t(kTileCells);
        ApicGpuParamsHost P{};
        P.nx = ctx->nx; P.ny = ctx->ny; P.nz = ctx->nz;
        P.bx = ctx->bx; P.by = ctx->by; P.bz = ctx->bz;
        P.active_tiles = ctx->active_tiles;
        P.count = ctx->particle_count;
        P.particles_per_cell = ctx->desc.particles_per_cell;
        P.has_solid = ctx->has_solid ? 1 : 0;
        P.rb_color = 2;
        P.dx = ctx->desc.dx; P.inv_dx = 1.0f / ctx->desc.dx;
        P.dmin_x = ctx->desc.domain_min[0]; P.dmin_y = ctx->desc.domain_min[1]; P.dmin_z = ctx->desc.domain_min[2];
        P.dmax_x = ctx->desc.domain_max[0]; P.dmax_y = ctx->desc.domain_max[1]; P.dmax_z = ctx->desc.domain_max[2];

        id<MTLCommandBuffer> cmd = [st.queue commandBuffer];
        id<MTLComputeCommandEncoder> enc = cmd ? [cmd computeCommandEncoder] : nil;
        if (!enc) return ANGELO_APIC_ERR_DEVICE_FAIL;

        [enc setBuffer:ctx->b_rho offset:0 atIndex:0];
        [enc setBuffer:ctx->b_age_g offset:0 atIndex:1];
        [enc setBytes:&P length:sizeof(P) atIndex:2];
        dispatch_1d(enc, st.pso_surf_zero, n_cells);

        [enc setBuffer:ctx->b_pos offset:0 atIndex:0];
        [enc setBuffer:ctx->b_age offset:0 atIndex:1];
        [enc setBuffer:ctx->b_tile_map offset:0 atIndex:2];
        [enc setBuffer:ctx->b_rho offset:0 atIndex:3];
        [enc setBuffer:ctx->b_age_g offset:0 atIndex:4];
        [enc setBytes:&P length:sizeof(P) atIndex:5];
        dispatch_1d(enc, st.pso_surf_splat, uint32_t(ctx->particle_count));

        [enc setBuffer:ctx->b_tile_coords offset:0 atIndex:0];
        [enc setBuffer:ctx->b_solid_open offset:0 atIndex:1];
        [enc setBuffer:ctx->b_rho offset:0 atIndex:2];
        [enc setBuffer:ctx->b_age_g offset:0 atIndex:3];
        [enc setBuffer:ctx->b_c2 offset:0 atIndex:4];
        [enc setBytes:&P length:sizeof(P) atIndex:5];
        dispatch_1d(enc, st.pso_surf_norm, n_cells);

        [enc setBuffer:ctx->b_tile_coords offset:0 atIndex:0];
        [enc setBuffer:ctx->b_tile_map offset:0 atIndex:1];
        [enc setBuffer:ctx->b_solid_open offset:0 atIndex:2];
        [enc setBuffer:ctx->b_c2 offset:0 atIndex:3];
        [enc setBuffer:ctx->b_c1 offset:0 atIndex:4];
        [enc setBuffer:ctx->b_fmask offset:0 atIndex:5];
        [enc setBytes:&P length:sizeof(P) atIndex:6];
        dispatch_1d(enc, st.pso_blur, n_cells);

        [enc endEncoding];
        [cmd commit];
        [cmd waitUntilCompleted];
        if ([cmd status] != MTLCommandBufferStatusCompleted) return ANGELO_APIC_ERR_DEVICE_FAIL;
      }
    }
    const int32_t act = ctx->active_tiles;
    if (out_active_tiles) *out_active_tiles = act;
    const size_t n_blocks = size_t(ctx->bx) * size_t(ctx->by) * size_t(ctx->bz);
    if (out_tile_map) std::memcpy(out_tile_map, [ctx->b_tile_map contents], n_blocks * sizeof(int32_t));
    if (act <= 0) return 0;
    const size_t n_cells = size_t(act) * size_t(kTileCells);
    if (out_tile_coords) std::memcpy(out_tile_coords, [ctx->b_tile_coords contents], size_t(act) * 3u * sizeof(int32_t));
    if (out_c1) std::memcpy(out_c1, [ctx->b_c1 contents], n_cells * sizeof(float));
    if (out_u) std::memcpy(out_u, [ctx->b_u contents], n_cells * sizeof(float));
    if (out_v) std::memcpy(out_v, [ctx->b_v contents], n_cells * sizeof(float));
    if (out_w) std::memcpy(out_w, [ctx->b_w contents], n_cells * sizeof(float));
    if (out_age) std::memcpy(out_age, [ctx->b_age_g contents], n_cells * sizeof(float));
    return 0;
  }
}

/* ==================== METAL BFECC STEAM RUNNER ==================== */

static AngeloSteamGpuContext *metal_steam_create(const AngeloSteamSimDesc *desc)
{
  ApicMetalPipelines &st = get_apic_metal();
  if (!st.ready || !desc) return nullptr;
  @autoreleasepool {
    auto *ctx = new (std::nothrow) MetalSteamContext();
    if (!ctx) return nullptr;
    ctx->desc = *desc;
    const size_t n3 = size_t(desc->nx) * size_t(desc->ny) * size_t(desc->nz);
    const size_t fb = n3 * sizeof(float);
    ctx->b_u = alloc_shared(st.dev, fb); ctx->b_v = alloc_shared(st.dev, fb); ctx->b_w = alloc_shared(st.dev, fb);
    ctx->b_u2 = alloc_shared(st.dev, fb); ctx->b_v2 = alloc_shared(st.dev, fb); ctx->b_w2 = alloc_shared(st.dev, fb);
    ctx->b_dens = alloc_shared(st.dev, fb); ctx->b_temp = alloc_shared(st.dev, fb); ctx->b_fuel = alloc_shared(st.dev, fb);
    ctx->b_fwd = alloc_shared(st.dev, fb); ctx->b_bwd = alloc_shared(st.dev, fb); ctx->b_tmp = alloc_shared(st.dev, fb);
    ctx->b_div = alloc_shared(st.dev, fb); ctx->b_p0 = alloc_shared(st.dev, fb); ctx->b_p1 = alloc_shared(st.dev, fb);
    ctx->b_wx = alloc_shared(st.dev, fb); ctx->b_wy = alloc_shared(st.dev, fb); ctx->b_wz = alloc_shared(st.dev, fb);
    ctx->b_omag = alloc_shared(st.dev, fb);
    ctx->b_solid = alloc_shared(st.dev, n3);
    const bool ok = (ctx->b_u && ctx->b_v && ctx->b_w &&
                     ctx->b_u2 && ctx->b_v2 && ctx->b_w2 &&
                     ctx->b_dens && ctx->b_temp && ctx->b_fuel &&
                     ctx->b_fwd && ctx->b_bwd && ctx->b_tmp &&
                     ctx->b_div && ctx->b_p0 && ctx->b_p1 &&
                     ctx->b_wx && ctx->b_wy && ctx->b_wz && ctx->b_omag &&
                     ctx->b_solid);
    if (!ok) {
      delete ctx;
      return nullptr;
    }
    return reinterpret_cast<AngeloSteamGpuContext *>(ctx);
  }
}

static void metal_steam_destroy(AngeloSteamGpuContext *gctx)
{
  @autoreleasepool {
    delete reinterpret_cast<MetalSteamContext *>(gctx);
  }
}

static int32_t metal_steam_upload_solid(AngeloSteamGpuContext *gctx, const uint8_t *solid_mask, int32_t num_cells)
{
  auto *ctx = reinterpret_cast<MetalSteamContext *>(gctx);
  if (!ctx || !solid_mask || num_cells <= 0) return -1;
  std::memcpy([ctx->b_solid contents], solid_mask, size_t(num_cells));
  return 0;
}

static int32_t metal_steam_step_frame(AngeloSteamGpuContext *gctx,
                                      const AngeloSteamFrameParams *fp,
                                      float *out_density,
                                      float *out_temperature,
                                      float *out_max_div)
{
  auto *ctx = reinterpret_cast<MetalSteamContext *>(gctx);
  ApicMetalPipelines &st = get_apic_metal();
  if (!ctx || !st.ready || !fp) return -10;
  std::lock_guard<std::mutex> lk(st.mtx);
  @autoreleasepool {
    const int32_t nx = ctx->desc.nx, ny = ctx->desc.ny, nz = ctx->desc.nz;
    const size_t n3 = size_t(nx) * size_t(ny) * size_t(nz);
    const int32_t subs = std::max(1, std::min(12, ctx->desc.substeps > 0 ? ctx->desc.substeps : 3));
    const int32_t piters = std::max(4, std::min(60, ctx->desc.pressure_iters > 0 ? ctx->desc.pressure_iters : 20));
    const float dt = std::max(1e-5f, fp->frame_dt) / float(subs);

    SteamGpuParamsHost P{};
    P.nx = nx; P.ny = ny; P.nz = nz;
    P.emitter_kind = fp->emitter_kind;
    P.stream_active = fp->stream_active;
    P.is_fire = ctx->desc.is_fire;
    P.seed = ctx->desc.seed;
    P.use_bfecc = (ctx->desc.advection_mode == ANGELO_STEAM_ADVECT_BFECC) ? 1 : 0;
    P.dx = ctx->desc.dx; P.inv_dx = 1.0f / std::max(1e-6f, ctx->desc.dx); P.dt = dt;
    P.dmin_x = ctx->desc.domain_min[0]; P.dmin_y = ctx->desc.domain_min[1]; P.dmin_z = ctx->desc.domain_min[2];
    P.buoyancy = ctx->desc.buoyancy; P.vorticity = ctx->desc.vorticity;
    P.curl_strength = ctx->desc.curl_strength; P.fuel_rate = ctx->desc.fuel_rate;
    P.decay_d = std::exp(-std::max(0.0f, ctx->desc.density_decay) * dt);
    P.decay_t = std::exp(-std::max(0.0f, ctx->desc.cooling_rate) * dt);
    P.decay_f = std::exp(-0.15f * dt);
    P.drift_x = ctx->desc.ambient_drift[0]; P.drift_y = ctx->desc.ambient_drift[1]; P.drift_z = ctx->desc.ambient_drift[2];
    P.em_x = fp->emitter_pos[0]; P.em_y = fp->emitter_pos[1]; P.em_z = fp->emitter_pos[2];
    P.em_r = fp->emitter_radius_m; P.emit_dens = fp->emit_density; P.emit_temp = fp->emit_temp;
    P.st_x = fp->stream_axis_xy[0]; P.st_y = fp->stream_axis_xy[1];
    P.st_r = fp->stream_radius_m; P.st_vz = fp->stream_drag_vel_z; P.liq_z = fp->liquid_level_z;

    id<MTLCommandBuffer> cmd = [st.queue commandBuffer];
    id<MTLComputeCommandEncoder> enc = cmd ? [cmd computeCommandEncoder] : nil;
    if (!enc) return -12;

    auto advect_scalar = [&](__strong id<MTLBuffer> &field, float dec) {
      SteamGpuParamsHost Q = P;
      Q.decay_d = dec;
      [enc setBuffer:field offset:0 atIndex:0];
      [enc setBuffer:ctx->b_u offset:0 atIndex:1];
      [enc setBuffer:ctx->b_v offset:0 atIndex:2];
      [enc setBuffer:ctx->b_w offset:0 atIndex:3];
      [enc setBuffer:ctx->b_solid offset:0 atIndex:4];
      [enc setBuffer:ctx->b_fwd offset:0 atIndex:5];
      [enc setBytes:&Q length:sizeof(Q) atIndex:6];
      dispatch_3d(enc, st.pso_st_fwd, nx, ny, nz);
      if (Q.use_bfecc) {
        [enc setBuffer:ctx->b_fwd offset:0 atIndex:0];
        [enc setBuffer:ctx->b_u offset:0 atIndex:1];
        [enc setBuffer:ctx->b_v offset:0 atIndex:2];
        [enc setBuffer:ctx->b_w offset:0 atIndex:3];
        [enc setBuffer:ctx->b_bwd offset:0 atIndex:4];
        [enc setBytes:&Q length:sizeof(Q) atIndex:5];
        dispatch_3d(enc, st.pso_st_bwd, nx, ny, nz);

        [enc setBuffer:field offset:0 atIndex:0];
        [enc setBuffer:ctx->b_fwd offset:0 atIndex:1];
        [enc setBuffer:ctx->b_bwd offset:0 atIndex:2];
        [enc setBuffer:ctx->b_u offset:0 atIndex:3];
        [enc setBuffer:ctx->b_v offset:0 atIndex:4];
        [enc setBuffer:ctx->b_w offset:0 atIndex:5];
        [enc setBuffer:ctx->b_solid offset:0 atIndex:6];
        [enc setBuffer:ctx->b_tmp offset:0 atIndex:7];
        [enc setBytes:&Q length:sizeof(Q) atIndex:8];
        dispatch_3d(enc, st.pso_st_bfecc, nx, ny, nz);
        std::swap(field, ctx->b_tmp);
      }
      else {
        std::swap(field, ctx->b_fwd);
      }
    };

    for (int32_t s = 0; s < subs; ++s) {
      P.sim_time = fp->sim_time + float(s) * dt;
      [enc setBuffer:ctx->b_u offset:0 atIndex:0];
      [enc setBuffer:ctx->b_v offset:0 atIndex:1];
      [enc setBuffer:ctx->b_w offset:0 atIndex:2];
      [enc setBuffer:ctx->b_dens offset:0 atIndex:3];
      [enc setBuffer:ctx->b_temp offset:0 atIndex:4];
      [enc setBuffer:ctx->b_fuel offset:0 atIndex:5];
      [enc setBuffer:ctx->b_solid offset:0 atIndex:6];
      [enc setBytes:&P length:sizeof(P) atIndex:7];
      dispatch_3d(enc, st.pso_st_inj, nx, ny, nz);

      if (P.vorticity > 1e-4f) {
        [enc setBuffer:ctx->b_u offset:0 atIndex:0];
        [enc setBuffer:ctx->b_v offset:0 atIndex:1];
        [enc setBuffer:ctx->b_w offset:0 atIndex:2];
        [enc setBuffer:ctx->b_wx offset:0 atIndex:3];
        [enc setBuffer:ctx->b_wy offset:0 atIndex:4];
        [enc setBuffer:ctx->b_wz offset:0 atIndex:5];
        [enc setBuffer:ctx->b_omag offset:0 atIndex:6];
        [enc setBytes:&P length:sizeof(P) atIndex:7];
        dispatch_3d(enc, st.pso_st_curl, nx, ny, nz);

        [enc setBuffer:ctx->b_u offset:0 atIndex:0];
        [enc setBuffer:ctx->b_v offset:0 atIndex:1];
        [enc setBuffer:ctx->b_w offset:0 atIndex:2];
        [enc setBuffer:ctx->b_wx offset:0 atIndex:3];
        [enc setBuffer:ctx->b_wy offset:0 atIndex:4];
        [enc setBuffer:ctx->b_wz offset:0 atIndex:5];
        [enc setBuffer:ctx->b_omag offset:0 atIndex:6];
        [enc setBuffer:ctx->b_solid offset:0 atIndex:7];
        [enc setBytes:&P length:sizeof(P) atIndex:8];
        dispatch_3d(enc, st.pso_st_vort, nx, ny, nz);
      }

      /* Velocity self-advection BEFORE pressure projection so scalars advect on div-free u! */
      [enc setBuffer:ctx->b_u offset:0 atIndex:0];
      [enc setBuffer:ctx->b_v offset:0 atIndex:1];
      [enc setBuffer:ctx->b_w offset:0 atIndex:2];
      [enc setBuffer:ctx->b_u2 offset:0 atIndex:3];
      [enc setBuffer:ctx->b_v2 offset:0 atIndex:4];
      [enc setBuffer:ctx->b_w2 offset:0 atIndex:5];
      [enc setBuffer:ctx->b_solid offset:0 atIndex:6];
      [enc setBytes:&P length:sizeof(P) atIndex:7];
      dispatch_3d(enc, st.pso_st_vrk2, nx, ny, nz);
      std::swap(ctx->b_u, ctx->b_u2); std::swap(ctx->b_v, ctx->b_v2); std::swap(ctx->b_w, ctx->b_w2);

      [enc setBuffer:ctx->b_u offset:0 atIndex:0];
      [enc setBuffer:ctx->b_v offset:0 atIndex:1];
      [enc setBuffer:ctx->b_w offset:0 atIndex:2];
      [enc setBuffer:ctx->b_solid offset:0 atIndex:3];
      [enc setBuffer:ctx->b_div offset:0 atIndex:4];
      [enc setBuffer:ctx->b_p0 offset:0 atIndex:5];
      [enc setBytes:&P length:sizeof(P) atIndex:6];
      dispatch_3d(enc, st.pso_st_div, nx, ny, nz);

      for (int32_t it = 0; it < piters; ++it) {
        [enc setBuffer:ctx->b_div offset:0 atIndex:0];
        [enc setBuffer:ctx->b_p0 offset:0 atIndex:1];
        [enc setBuffer:ctx->b_p1 offset:0 atIndex:2];
        [enc setBuffer:ctx->b_solid offset:0 atIndex:3];
        [enc setBytes:&P length:sizeof(P) atIndex:4];
        dispatch_3d(enc, st.pso_st_jac, nx, ny, nz);
        std::swap(ctx->b_p0, ctx->b_p1);
      }

      [enc setBuffer:ctx->b_u offset:0 atIndex:0];
      [enc setBuffer:ctx->b_v offset:0 atIndex:1];
      [enc setBuffer:ctx->b_w offset:0 atIndex:2];
      [enc setBuffer:ctx->b_p0 offset:0 atIndex:3];
      [enc setBuffer:ctx->b_solid offset:0 atIndex:4];
      [enc setBytes:&P length:sizeof(P) atIndex:5];
      dispatch_3d(enc, st.pso_st_grad, nx, ny, nz);

      advect_scalar(ctx->b_dens, P.decay_d);
      advect_scalar(ctx->b_temp, P.decay_t);
      if (P.is_fire) advect_scalar(ctx->b_fuel, P.decay_f);
    }

    [enc endEncoding];
    [cmd commit];
    [cmd waitUntilCompleted];
    if ([cmd status] != MTLCommandBufferStatusCompleted) return ANGELO_APIC_ERR_DEVICE_FAIL;

    if (out_density) std::memcpy(out_density, [ctx->b_dens contents], n3 * sizeof(float));
    if (out_temperature) std::memcpy(out_temperature, [ctx->b_temp contents], n3 * sizeof(float));
    if (out_max_div) {
      const float *u_h = static_cast<const float *>([ctx->b_u contents]);
      const float *v_h = static_cast<const float *>([ctx->b_v contents]);
      const float *w_h = static_cast<const float *>([ctx->b_w contents]);
      const uint8_t *sol_h = static_cast<const uint8_t *>([ctx->b_solid contents]);
      const size_t sy = size_t(nx), sz = size_t(nx) * size_t(ny);
      const float inv2 = 0.5f * P.inv_dx;
      float md = 0.0f;
      for (int32_t k = 1; k < nz - 1; ++k) {
        const float pz = ctx->desc.domain_min[2] + (float(k) + 0.5f) * ctx->desc.dx;
        for (int32_t j = 1; j < ny - 1; ++j) {
          const float py = ctx->desc.domain_min[1] + (float(j) + 0.5f) * ctx->desc.dx - fp->emitter_pos[1];
          for (int32_t i = 1; i < nx - 1; ++i) {
            size_t idx = size_t(k) * sz + size_t(j) * sy + size_t(i);
            if (sol_h[idx] != 0u) continue;
            if (fp->emitter_kind == 1 && pz < fp->liquid_level_z) {
              float px = ctx->desc.domain_min[0] + (float(i) + 0.5f) * ctx->desc.dx - fp->emitter_pos[0];
              if (px * px + py * py <= fp->emitter_radius_m * fp->emitter_radius_m) continue;
            }
            float d = std::fabs(inv2 * ((u_h[idx + 1] - u_h[idx - 1]) +
                                        (v_h[idx + sy] - v_h[idx - sy]) +
                                        (w_h[idx + sz] - w_h[idx - sz])));
            if (std::isfinite(d) && d > md) md = d;
          }
        }
      }
      *out_max_div = md;
    }
    return ANGELO_GPUSIM_BACKEND_METAL;
  }
}

static const AngeloApicBackendVTable kMetalApicVTable = {
    ANGELO_APIC_VTABLE_ABI_VERSION,
    static_cast<uint32_t>(sizeof(AngeloApicBackendVTable)),
    ANGELO_GPUSIM_BACKEND_METAL,
    metal_apic_create,
    metal_apic_destroy,
    metal_apic_upload_solid,
    metal_apic_upload_particles,
    metal_apic_step_substeps,
    metal_apic_read_particles,
    metal_apic_read_surface_grid,
    metal_steam_create,
    metal_steam_destroy,
    metal_steam_upload_solid,
    metal_steam_step_frame,
};

}  // namespace

extern "C" {

const AngeloApicBackendVTable *angelo_gpu_sim_metal_apic_vtable(void)
{
  return get_apic_metal().ready ? &kMetalApicVTable : nullptr;
}

}  // extern "C"

#endif /* __APPLE__ */
