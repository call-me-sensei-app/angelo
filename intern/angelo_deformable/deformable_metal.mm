/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later */

#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#import <MetalPerformanceShaders/MetalPerformanceShaders.h>

#include "deformable_internal.h"
#include "deformable_metal_shaders.h"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <mutex>

namespace angelo_def {

struct StepUniformsHost {
  int32_t num_verts, num_tris, num_hinges, num_edges, num_stitches, num_tets;
  int32_t col_num_tris, col_bvh_nodes, n_vt_pairs, n_ee_pairs;
  int32_t init_mode, soft_attach, self_collision, enable_dat, has_floor, joint_body_dat, has_prev_col;

  float sub_dt, inv_dt2, inv_substeps, damp;
  float tri_ke, tri_ka, bend_k, tet_mu, tet_lam, stitch_k, attach_k;
  float gx, gy, gz;
  float wx, wy, wz;
  float body_thickness, body_stiffness, body_friction;
  float self_thickness, self_stiffness, dat_gamma, floor_z, max_log_scale;
};

struct SharedDeviceState {
  id<MTLDevice> device = nil;
  id<MTLCommandQueue> queue = nil;
  id<MTLLibrary> library = nil;
  id<MTLComputePipelineState> p_predict = nil;
  id<MTLComputePipelineState> p_bvh = nil;
  id<MTLComputePipelineState> p_vgrad = nil;
  id<MTLComputePipelineState> p_stretch = nil;
  id<MTLComputePipelineState> p_bend = nil;
  id<MTLComputePipelineState> p_tet = nil;
  id<MTLComputePipelineState> p_stitch = nil;
  id<MTLComputePipelineState> p_self_vt = nil;
  id<MTLComputePipelineState> p_self_ee = nil;
  id<MTLComputePipelineState> p_nn_rms = nil;
  id<MTLComputePipelineState> p_nn_enc0 = nil;
  id<MTLComputePipelineState> p_bias_silu = nil;
  id<MTLComputePipelineState> p_bias_gelu = nil;
  id<MTLComputePipelineState> p_bias_ln96 = nil;
  id<MTLComputePipelineState> p_csr_mean = nil;
  id<MTLComputePipelineState> p_pool_mean = nil;
  id<MTLComputePipelineState> p_scale_apply = nil;
  id<MTLComputePipelineState> p_dir_finish = nil;
  id<MTLComputePipelineState> p_analytical = nil;
  id<MTLComputePipelineState> p_dat_init = nil;
  id<MTLComputePipelineState> p_dat_vt = nil;
  id<MTLComputePipelineState> p_dat_ee = nil;
  id<MTLComputePipelineState> p_dat_apply = nil;
  id<MTLComputePipelineState> p_update_vel = nil;
  id<MTLComputePipelineState> p_ml_zero = nil;
  id<MTLComputePipelineState> p_ml_dist_accum = nil;
  id<MTLComputePipelineState> p_ml_dist_apply = nil;
  bool initialized = false;
  bool ok = false;
};

static std::mutex g_metal_mutex;
static SharedDeviceState g_shared;

static id<MTLComputePipelineState> make_pso(id<MTLDevice> dev, id<MTLLibrary> lib, const char *name) {
  NSString *fn_name = [NSString stringWithUTF8String:name];
  id<MTLFunction> fn = [lib newFunctionWithName:fn_name];
  if (!fn) {
    std::fprintf(stderr, "[angelo_deformable] Metal function missing: %s\n", name);
    return nil;
  }
  NSError *err = nil;
  id<MTLComputePipelineState> pso = [dev newComputePipelineStateWithFunction:fn error:&err];
  if (!pso) {
    std::fprintf(stderr, "[angelo_deformable] Metal PSO error (%s): %s\n",
                 name, err ? err.localizedDescription.UTF8String : "unknown");
  }
  return pso;
}

static bool ensure_shared_device() {
  std::lock_guard<std::mutex> lock(g_metal_mutex);
  if (g_shared.initialized) return g_shared.ok;
  g_shared.initialized = true;
  @autoreleasepool {
    id<MTLDevice> dev = MTLCreateSystemDefaultDevice();
    if (!dev) return false;
    id<MTLCommandQueue> q = [dev newCommandQueue];
    if (!q) return false;

    MTLCompileOptions *opts = [[MTLCompileOptions alloc] init];
    if (@available(macOS 15.0, *)) {
      opts.mathMode = MTLMathModeFast;
    } else {
#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wdeprecated-declarations"
      opts.fastMathEnabled = YES;
#pragma clang diagnostic pop
    }
    NSError *err = nil;
    NSString *src = [NSString stringWithUTF8String:kDeformableMetalSource];
    id<MTLLibrary> lib = [dev newLibraryWithSource:src options:opts error:&err];
    if (!lib) {
      std::fprintf(stderr, "[angelo_deformable] Metal shader compile failed: %s\n",
                   err ? err.localizedDescription.UTF8String : "unknown");
      return false;
    }

    g_shared.device = dev;
    g_shared.queue = q;
    g_shared.library = lib;
    g_shared.p_predict = make_pso(dev, lib, "k_predict_step");
    g_shared.p_bvh = make_pso(dev, lib, "k_body_bvh_query");
    g_shared.p_vgrad = make_pso(dev, lib, "k_vertex_grad_init");
    g_shared.p_stretch = make_pso(dev, lib, "k_cloth_stretch_grad");
    g_shared.p_bend = make_pso(dev, lib, "k_cloth_bend_grad");
    g_shared.p_tet = make_pso(dev, lib, "k_tet_grad");
    g_shared.p_stitch = make_pso(dev, lib, "k_stitch_grad");
    g_shared.p_self_vt = make_pso(dev, lib, "k_self_vt_grad");
    g_shared.p_self_ee = make_pso(dev, lib, "k_self_ee_grad");
    g_shared.p_nn_rms = make_pso(dev, lib, "k_nn_rms_reduce");
    g_shared.p_nn_enc0 = make_pso(dev, lib, "k_nn_features_enc0");
    g_shared.p_bias_silu = make_pso(dev, lib, "k_add_bias_silu");
    g_shared.p_bias_gelu = make_pso(dev, lib, "k_add_bias_gelu");
    g_shared.p_bias_ln96 = make_pso(dev, lib, "k_add_bias_ln96");
    g_shared.p_csr_mean = make_pso(dev, lib, "k_csr_graph_mean");
    g_shared.p_pool_mean = make_pso(dev, lib, "k_pool_mean96");
    g_shared.p_scale_apply = make_pso(dev, lib, "k_scale_head_apply");
    g_shared.p_dir_finish = make_pso(dev, lib, "k_dir_head_finish");
    g_shared.p_analytical = make_pso(dev, lib, "k_analytical_step");
    g_shared.p_dat_init = make_pso(dev, lib, "k_dat_init_body");
    g_shared.p_dat_vt = make_pso(dev, lib, "k_dat_vt_clip");
    g_shared.p_dat_ee = make_pso(dev, lib, "k_dat_ee_clip");
    g_shared.p_dat_apply = make_pso(dev, lib, "k_dat_apply_history");
    g_shared.p_update_vel = make_pso(dev, lib, "k_update_vel");
    g_shared.p_ml_zero = make_pso(dev, lib, "k_ml_zero_accum");
    g_shared.p_ml_dist_accum = make_pso(dev, lib, "k_ml_dist_accum");
    g_shared.p_ml_dist_apply = make_pso(dev, lib, "k_ml_dist_apply");

    g_shared.ok = (g_shared.p_predict && g_shared.p_bvh && g_shared.p_vgrad &&
                   g_shared.p_stretch && g_shared.p_bend && g_shared.p_tet &&
                   g_shared.p_nn_rms && g_shared.p_nn_enc0 && g_shared.p_bias_ln96 &&
                   g_shared.p_csr_mean && g_shared.p_pool_mean && g_shared.p_scale_apply && g_shared.p_dir_finish &&
                   g_shared.p_dat_init && g_shared.p_dat_apply && g_shared.p_update_vel &&
                   g_shared.p_ml_zero && g_shared.p_ml_dist_accum && g_shared.p_ml_dist_apply);
    return g_shared.ok;
  }
}

static id<MTLBuffer> make_buf(id<MTLDevice> dev, const void *data, size_t bytes) {
  if (!dev) return nil;
  size_t alloc_bytes = std::max<size_t>(bytes, 16);
  const NSUInteger max_len = dev.maxBufferLength;
  if (max_len > 0 && alloc_bytes > static_cast<size_t>(max_len)) {
    return nil;
  }
  id<MTLBuffer> b = [dev newBufferWithLength:alloc_bytes options:MTLResourceStorageModeShared];
  if (!b || !b.contents) {
    return nil;
  }
  std::memset(b.contents, 0, alloc_bytes);
  if (data && bytes > 0) {
    std::memcpy(b.contents, data, bytes);
  }
  return b;
}

static inline void dispatch_1d(id<MTLComputeCommandEncoder> enc, id<MTLComputePipelineState> pso, int32_t count) {
  if (count <= 0) return;
  NSUInteger tg = std::min<NSUInteger>(pso.maxTotalThreadsPerThreadgroup, 256);
  [enc setComputePipelineState:pso];
  [enc dispatchThreads:MTLSizeMake(static_cast<NSUInteger>(count), 1, 1)
      threadsPerThreadgroup:MTLSizeMake(std::min<NSUInteger>(tg, static_cast<NSUInteger>(count)), 1, 1)];
}

struct MetalContext {
  int32_t V = 0;
  bool has_weights = false;

  /* Dynamic vertex state buffers (MTLResourceStorageModeShared -> zero copy on Apple Silicon) */
  id<MTLBuffer> b_pos = nil, b_prev_sub = nil, b_inert = nil, b_cand = nil;
  id<MTLBuffer> b_vel = nil, b_prev_vel = nil;
  id<MTLBuffer> b_mass = nil, b_pinned = nil, b_pin_targets = nil;
  id<MTLBuffer> b_stiff_sc = nil, b_bend_sc = nil;
  id<MTLBuffer> b_grad = nil, b_diag_h = nil;
  id<MTLBuffer> b_hist_grad = nil, b_hist_dx = nil, b_dx_tmp = nil;
  id<MTLBuffer> b_frac = nil, b_trunc_cnt = nil;
  id<MTLBuffer> b_rms = nil, b_log_scale = nil, b_exp_scale = nil, b_pooled = nil;

  /* Static mesh topology */
  id<MTLBuffer> b_tris = nil, b_tri_dm = nil, b_tri_area = nil, b_torn_faces = nil;
  id<MTLBuffer> b_hinges = nil, b_hinge_rest = nil, b_hinge_wt = nil;
  id<MTLBuffer> b_edges = nil, b_stitches = nil;
  id<MTLBuffer> b_tets = nil, b_tet_dm = nil, b_tet_vol = nil;
  id<MTLBuffer> b_csr_row = nil, b_csr_nbr = nil;

  /* Collider BVH & body contact buffers */
  id<MTLBuffer> b_col_nodes = nil, b_col_order = nil, b_col_tris = nil;
  id<MTLBuffer> b_col_verts = nil, b_col_prev_verts = nil;
  id<MTLBuffer> b_body_pts = nil, b_body_nrm = nil, b_body_disp = nil, b_body_valid = nil;
  int32_t col_bvh_nodes = 0, col_num_tris = 0;
  bool has_prev_col = false;

  /* Dynamic self-collision pair buffers */
  id<MTLBuffer> b_vt_pairs = nil, b_ee_pairs = nil;
  size_t vt_cap = 0, ee_cap = 0;

  /* Neural weights & activation buffers */
  id<MTLBuffer> w_enc0_w = nil, w_enc0_b = nil, w_enc2_w = nil, w_enc2_b = nil;
  id<MTLBuffer> w_norm1_w = nil, w_norm1_b = nil, w_proj_w = nil, w_proj_b = nil;
  id<MTLBuffer> w_norm2_w = nil, w_norm2_b = nil, w_mlp0_w = nil, w_mlp0_b = nil;
  id<MTLBuffer> w_mlp2_w = nil, w_mlp2_b = nil, w_out_w = nil, w_out_b = nil;
  id<MTLBuffer> w_dir0_w = nil, w_dir0_b = nil, w_dir2_w = nil, w_dir2_b = nil;
  id<MTLBuffer> w_scale0_w = nil, w_scale0_b = nil, w_scale2_w = nil, w_scale2_b = nil;

  id<MTLBuffer> a_h1 = nil, a_h = nil, a_n1 = nil, a_m = nil, a_mlp = nil;

  /* Pre-built MPSMatrix views & MPSMatrixMultiplication kernels (zero runtime alloc!) */
  MPSMatrix *m_h1 = nil, *m_h = nil, *m_n1 = nil, *m_m = nil, *m_mlp = nil;
  MPSMatrix *m_w_enc2 = nil, *m_w_proj = nil, *m_w_mlp0 = nil, *m_w_mlp2 = nil, *m_w_dir0 = nil;
  MPSMatrixMultiplication *mm_96_96_set = nil;
  MPSMatrixMultiplication *mm_96_96_acc = nil;
  MPSMatrixMultiplication *mm_96_384_set = nil;
  MPSMatrixMultiplication *mm_384_96_acc = nil;
};

static MPSMatrix *wrap_matrix(id<MTLBuffer> buf, NSUInteger rows, NSUInteger cols) {
  if (!buf || rows == 0 || cols == 0) return nil;
  MPSMatrixDescriptor *desc = [MPSMatrixDescriptor
      matrixDescriptorWithRows:rows
                       columns:cols
                      rowBytes:cols * sizeof(float)
                      dataType:MPSDataTypeFloat32];
  if (!desc) return nil;
  return [[MPSMatrix alloc] initWithBuffer:buf descriptor:desc];
}

static void encode_neural_pass(
    id<MTLCommandBuffer> cb,
    MetalContext *ctx,
    const StepUniformsHost &u,
    id<MTLBuffer> grad_cur_buf,
    id<MTLBuffer> grad_prev_buf,
    id<MTLBuffer> prev_dx_buf,
    int32_t write_cand) {
  const int32_t V = ctx->V;
  const int32_t dims_96[2] = {V, 96};
  const int32_t dims_384[2] = {V, 384};

  /* 1. Compute free_rms + fused feature build & enc0 (9->96 + SiLU) */
  {
    const int32_t nn_params[2] = {V, u.soft_attach};
    id<MTLComputeCommandEncoder> enc = [cb computeCommandEncoder];
    [enc setComputePipelineState:g_shared.p_nn_rms];
    [enc setBytes:nn_params length:sizeof(nn_params) atIndex:0];
    [enc setBuffer:grad_cur_buf offset:0 atIndex:1];
    [enc setBuffer:ctx->b_pinned offset:0 atIndex:2];
    [enc setBuffer:ctx->b_rms offset:0 atIndex:3];
    [enc dispatchThreadgroups:MTLSizeMake(1, 1, 1) threadsPerThreadgroup:MTLSizeMake(256, 1, 1)];

    [enc setBytes:nn_params length:sizeof(nn_params) atIndex:0];
    [enc setBuffer:grad_cur_buf offset:0 atIndex:1];
    [enc setBuffer:grad_prev_buf offset:0 atIndex:2];
    [enc setBuffer:prev_dx_buf offset:0 atIndex:3];
    [enc setBuffer:ctx->b_pinned offset:0 atIndex:4];
    [enc setBuffer:ctx->b_rms offset:0 atIndex:5];
    [enc setBuffer:ctx->b_log_scale offset:0 atIndex:6];
    [enc setBuffer:ctx->w_enc0_w offset:0 atIndex:7];
    [enc setBuffer:ctx->w_enc0_b offset:0 atIndex:8];
    [enc setBuffer:ctx->a_h1 offset:0 atIndex:9];
    dispatch_1d(enc, g_shared.p_nn_enc0, V);
    [enc endEncoding];
  }

  /* 2. enc2: H[V, 96] = H1 @ enc2_w^T */
  [ctx->mm_96_96_set encodeToCommandBuffer:cb leftMatrix:ctx->m_h1 rightMatrix:ctx->m_w_enc2 resultMatrix:ctx->m_h];

  /* 3. Fused H += enc2_b; N1 = LN(H, norm1); M = CSR_mean(N1) */
  {
    id<MTLComputeCommandEncoder> enc = [cb computeCommandEncoder];
    [enc setBytes:&V length:sizeof(V) atIndex:0];
    [enc setBuffer:ctx->a_h offset:0 atIndex:1];
    [enc setBuffer:ctx->w_enc2_b offset:0 atIndex:2];
    [enc setBuffer:ctx->w_norm1_w offset:0 atIndex:3];
    [enc setBuffer:ctx->w_norm1_b offset:0 atIndex:4];
    [enc setBuffer:ctx->a_n1 offset:0 atIndex:5];
    dispatch_1d(enc, g_shared.p_bias_ln96, V);

    [enc setBytes:&V length:sizeof(V) atIndex:0];
    [enc setBuffer:ctx->a_n1 offset:0 atIndex:1];
    [enc setBuffer:ctx->b_csr_row offset:0 atIndex:2];
    [enc setBuffer:ctx->b_csr_nbr offset:0 atIndex:3];
    [enc setBuffer:ctx->a_m offset:0 atIndex:4];
    dispatch_1d(enc, g_shared.p_csr_mean, V * 96);
    [enc endEncoding];
  }

  /* 4. proj residual: H += M @ proj_w^T */
  [ctx->mm_96_96_acc encodeToCommandBuffer:cb leftMatrix:ctx->m_m rightMatrix:ctx->m_w_proj resultMatrix:ctx->m_h];

  /* 5. Fused H += proj_b; N1 = LN(H, norm2) */
  {
    id<MTLComputeCommandEncoder> enc = [cb computeCommandEncoder];
    [enc setBytes:&V length:sizeof(V) atIndex:0];
    [enc setBuffer:ctx->a_h offset:0 atIndex:1];
    [enc setBuffer:ctx->w_proj_b offset:0 atIndex:2];
    [enc setBuffer:ctx->w_norm2_w offset:0 atIndex:3];
    [enc setBuffer:ctx->w_norm2_b offset:0 atIndex:4];
    [enc setBuffer:ctx->a_n1 offset:0 atIndex:5];
    dispatch_1d(enc, g_shared.p_bias_ln96, V);
    [enc endEncoding];
  }

  /* 6. MLP0: MLP[V, 384] = N1 @ mlp0_w^T -> + mlp0_b + GELU -> H += MLP @ mlp2_w^T */
  [ctx->mm_96_384_set encodeToCommandBuffer:cb leftMatrix:ctx->m_n1 rightMatrix:ctx->m_w_mlp0 resultMatrix:ctx->m_mlp];
  {
    id<MTLComputeCommandEncoder> enc = [cb computeCommandEncoder];
    [enc setBytes:dims_384 length:sizeof(dims_384) atIndex:0];
    [enc setBuffer:ctx->a_mlp offset:0 atIndex:1];
    [enc setBuffer:ctx->w_mlp0_b offset:0 atIndex:2];
    dispatch_1d(enc, g_shared.p_bias_gelu, V * 384);
    [enc endEncoding];
  }
  [ctx->mm_384_96_acc encodeToCommandBuffer:cb leftMatrix:ctx->m_mlp rightMatrix:ctx->m_w_mlp2 resultMatrix:ctx->m_h];

  /* 7. Fused H += mlp2_b; N1 = LN(H, output_norm) + pool & scale_head update */
  {
    id<MTLComputeCommandEncoder> enc = [cb computeCommandEncoder];
    [enc setBytes:&V length:sizeof(V) atIndex:0];
    [enc setBuffer:ctx->a_h offset:0 atIndex:1];
    [enc setBuffer:ctx->w_mlp2_b offset:0 atIndex:2];
    [enc setBuffer:ctx->w_out_w offset:0 atIndex:3];
    [enc setBuffer:ctx->w_out_b offset:0 atIndex:4];
    [enc setBuffer:ctx->a_n1 offset:0 atIndex:5];
    dispatch_1d(enc, g_shared.p_bias_ln96, V);

    float max_ls = u.max_log_scale;
    [enc setComputePipelineState:g_shared.p_pool_mean];
    [enc setBytes:&V length:sizeof(V) atIndex:0];
    [enc setBuffer:ctx->a_n1 offset:0 atIndex:1];
    [enc setBuffer:ctx->b_pooled offset:0 atIndex:2];
    [enc dispatchThreadgroups:MTLSizeMake(96, 1, 1) threadsPerThreadgroup:MTLSizeMake(256, 1, 1)];

    [enc setComputePipelineState:g_shared.p_scale_apply];
    [enc setBytes:&max_ls length:sizeof(max_ls) atIndex:0];
    [enc setBuffer:ctx->b_pooled offset:0 atIndex:1];
    [enc setBuffer:ctx->w_scale0_w offset:0 atIndex:2];
    [enc setBuffer:ctx->w_scale0_b offset:0 atIndex:3];
    [enc setBuffer:ctx->w_scale2_w offset:0 atIndex:4];
    [enc setBuffer:ctx->w_scale2_b offset:0 atIndex:5];
    [enc setBuffer:ctx->b_log_scale offset:0 atIndex:6];
    [enc setBuffer:ctx->b_exp_scale offset:0 atIndex:7];
    [enc dispatchThreadgroups:MTLSizeMake(1, 1, 1) threadsPerThreadgroup:MTLSizeMake(96, 1, 1)];
    [enc endEncoding];
  }

  /* 8. dir0: H1[V, 96] = N1 @ dir0_w^T -> + dir0_b + SiLU -> dir2 + Z-up + x_cand */
  [ctx->mm_96_96_set encodeToCommandBuffer:cb leftMatrix:ctx->m_n1 rightMatrix:ctx->m_w_dir0 resultMatrix:ctx->m_h1];
  {
    id<MTLComputeCommandEncoder> enc = [cb computeCommandEncoder];
    [enc setBytes:dims_96 length:sizeof(dims_96) atIndex:0];
    [enc setBuffer:ctx->a_h1 offset:0 atIndex:1];
    [enc setBuffer:ctx->w_dir0_b offset:0 atIndex:2];
    dispatch_1d(enc, g_shared.p_bias_silu, V * 96);

    [enc setBytes:&u length:sizeof(u) atIndex:0];
    [enc setBytes:&write_cand length:sizeof(write_cand) atIndex:1];
    [enc setBuffer:ctx->a_h1 offset:0 atIndex:2];
    [enc setBuffer:ctx->w_dir2_w offset:0 atIndex:3];
    [enc setBuffer:ctx->w_dir2_b offset:0 atIndex:4];
    [enc setBuffer:ctx->b_exp_scale offset:0 atIndex:5];
    [enc setBuffer:ctx->b_pinned offset:0 atIndex:6];
    [enc setBuffer:ctx->b_pos offset:0 atIndex:7];
    [enc setBuffer:ctx->b_dx_tmp offset:0 atIndex:8];
    [enc setBuffer:ctx->b_cand offset:0 atIndex:9];
    [enc setBuffer:ctx->b_grad offset:0 atIndex:10];
    [enc setBuffer:ctx->b_diag_h offset:0 atIndex:11];
    dispatch_1d(enc, g_shared.p_dir_finish, V);
    [enc endEncoding];
  }
}

bool metal_query_info(AngeloDefBackendInfo *info) {
  if (!ensure_shared_device()) return false;
  @autoreleasepool {
    info->has_metal = 1;
    info->unified_memory = g_shared.device.hasUnifiedMemory ? 1 : 0;
    info->gpu_max_threads_per_group = static_cast<int32_t>(g_shared.device.maxThreadsPerThreadgroup.width);
    std::snprintf(info->device_name, sizeof(info->device_name), "%s",
                  g_shared.device.name.UTF8String);
    return true;
  }
}

MetalContext *metal_create(CoreState &st) {
  if (!ensure_shared_device()) return nullptr;
  @autoreleasepool {
    id<MTLDevice> dev = g_shared.device;
    auto *ctx = new (std::nothrow) MetalContext();
    if (!ctx) return nullptr;
    const int32_t V = st.num_verts;
    ctx->V = V;

    bool alloc_ok = true;
    auto req_buf = [&](const void *data, size_t bytes) -> id<MTLBuffer> {
      id<MTLBuffer> b = make_buf(dev, data, bytes);
      if (!b) alloc_ok = false;
      return b;
    };
    auto req_mat = [&](id<MTLBuffer> buf, NSUInteger rows, NSUInteger cols) -> MPSMatrix * {
      MPSMatrix *m = wrap_matrix(buf, rows, cols);
      if (!m) alloc_ok = false;
      return m;
    };

    ctx->b_pos = req_buf(st.pos.data(), st.pos.size() * sizeof(float));
    ctx->b_prev_sub = req_buf(st.pos.data(), st.pos.size() * sizeof(float));
    ctx->b_inert = req_buf(nullptr, static_cast<size_t>(V) * 3 * sizeof(float));
    ctx->b_cand = req_buf(nullptr, static_cast<size_t>(V) * 3 * sizeof(float));
    ctx->b_vel = req_buf(st.vel.data(), st.vel.size() * sizeof(float));
    ctx->b_prev_vel = req_buf(st.prev_vel.data(), st.prev_vel.size() * sizeof(float));
    ctx->b_mass = req_buf(st.mass.data(), st.mass.size() * sizeof(float));
    ctx->b_pinned = req_buf(st.pinned.data(), st.pinned.size());
    ctx->b_pin_targets = req_buf(st.pin_targets.data(), st.pin_targets.size() * sizeof(float));
    ctx->b_stiff_sc = req_buf(st.stiff_scale.data(), st.stiff_scale.size() * sizeof(float));
    ctx->b_bend_sc = req_buf(st.bend_scale.data(), st.bend_scale.size() * sizeof(float));
    ctx->b_grad = req_buf(nullptr, static_cast<size_t>(V) * 3 * sizeof(float));
    ctx->b_diag_h = req_buf(nullptr, static_cast<size_t>(V) * sizeof(float));
    ctx->b_hist_grad = req_buf(st.hist_grad.data(), st.hist_grad.size() * sizeof(float));
    ctx->b_hist_dx = req_buf(st.hist_dx.data(), st.hist_dx.size() * sizeof(float));
    ctx->b_dx_tmp = req_buf(nullptr, static_cast<size_t>(V) * 3 * sizeof(float));
    ctx->b_frac = req_buf(nullptr, static_cast<size_t>(V) * sizeof(uint32_t));
    ctx->b_trunc_cnt = req_buf(nullptr, sizeof(uint32_t));
    ctx->b_rms = req_buf(nullptr, sizeof(float));
    ctx->b_log_scale = req_buf(st.log_scale, 3 * sizeof(float));
    ctx->b_exp_scale = req_buf(nullptr, 3 * sizeof(float));
    ctx->b_pooled = req_buf(nullptr, 96 * sizeof(float));

    ctx->b_tris = req_buf(st.tris.data(), st.tris.size() * sizeof(int32_t));
    ctx->b_tri_dm = req_buf(st.tri_dm_inv.data(), st.tri_dm_inv.size() * sizeof(float));
    ctx->b_tri_area = req_buf(st.tri_area.data(), st.tri_area.size() * sizeof(float));
    ctx->b_torn_faces = req_buf(st.torn_faces.data(), st.torn_faces.size());
    ctx->b_hinges = req_buf(st.hinges.data(), st.hinges.size() * sizeof(int32_t));
    ctx->b_hinge_rest = req_buf(st.hinge_rest.data(), st.hinge_rest.size() * sizeof(float));
    ctx->b_hinge_wt = req_buf(st.hinge_weight.data(), st.hinge_weight.size() * sizeof(float));
    ctx->b_edges = req_buf(st.edges.data(), st.edges.size() * sizeof(int32_t));
    ctx->b_stitches = req_buf(st.stitches.data(), st.stitches.size() * sizeof(int32_t));
    ctx->b_tets = req_buf(st.tets.data(), st.tets.size() * sizeof(int32_t));
    ctx->b_tet_dm = req_buf(st.tet_dm_inv.data(), st.tet_dm_inv.size() * sizeof(float));
    ctx->b_tet_vol = req_buf(st.tet_vol.data(), st.tet_vol.size() * sizeof(float));
    ctx->b_csr_row = req_buf(st.csr_row_ptr.data(), st.csr_row_ptr.size() * sizeof(int32_t));
    ctx->b_csr_nbr = req_buf(st.csr_nbrs.data(), st.csr_nbrs.size() * sizeof(int32_t));

    ctx->b_body_pts = req_buf(nullptr, static_cast<size_t>(V) * 3 * sizeof(float));
    ctx->b_body_nrm = req_buf(nullptr, static_cast<size_t>(V) * 3 * sizeof(float));
    ctx->b_body_disp = req_buf(nullptr, static_cast<size_t>(V) * 3 * sizeof(float));
    ctx->b_body_valid = req_buf(nullptr, static_cast<size_t>(V));
    ctx->b_col_nodes = req_buf(nullptr, 32);
    ctx->b_col_order = req_buf(nullptr, 16);
    ctx->b_col_tris = req_buf(nullptr, 16);
    ctx->b_col_verts = req_buf(nullptr, 16);
    ctx->b_col_prev_verts = req_buf(nullptr, 16);

    ctx->b_vt_pairs = req_buf(nullptr, 256 * 2 * sizeof(int32_t));
    ctx->vt_cap = 256;
    ctx->b_ee_pairs = req_buf(nullptr, 256 * 2 * sizeof(int32_t));
    ctx->ee_cap = 256;

    if (!alloc_ok) {
      delete ctx;
      return nullptr;
    }

    if (st.weights.valid()) {
      ctx->has_weights = true;
      const auto &w = st.weights;
      ctx->w_enc0_w = req_buf(w.enc0_w.data(), w.enc0_w.size() * sizeof(float));
      ctx->w_enc0_b = req_buf(w.enc0_b.data(), w.enc0_b.size() * sizeof(float));
      ctx->w_enc2_w = req_buf(w.enc2_w.data(), w.enc2_w.size() * sizeof(float));
      ctx->w_enc2_b = req_buf(w.enc2_b.data(), w.enc2_b.size() * sizeof(float));
      ctx->w_norm1_w = req_buf(w.norm1_w.data(), w.norm1_w.size() * sizeof(float));
      ctx->w_norm1_b = req_buf(w.norm1_b.data(), w.norm1_b.size() * sizeof(float));
      ctx->w_proj_w = req_buf(w.proj_w.data(), w.proj_w.size() * sizeof(float));
      ctx->w_proj_b = req_buf(w.proj_b.data(), w.proj_b.size() * sizeof(float));
      ctx->w_norm2_w = req_buf(w.norm2_w.data(), w.norm2_w.size() * sizeof(float));
      ctx->w_norm2_b = req_buf(w.norm2_b.data(), w.norm2_b.size() * sizeof(float));
      ctx->w_mlp0_w = req_buf(w.mlp0_w.data(), w.mlp0_w.size() * sizeof(float));
      ctx->w_mlp0_b = req_buf(w.mlp0_b.data(), w.mlp0_b.size() * sizeof(float));
      ctx->w_mlp2_w = req_buf(w.mlp2_w.data(), w.mlp2_w.size() * sizeof(float));
      ctx->w_mlp2_b = req_buf(w.mlp2_b.data(), w.mlp2_b.size() * sizeof(float));
      ctx->w_out_w = req_buf(w.out_norm_w.data(), w.out_norm_w.size() * sizeof(float));
      ctx->w_out_b = req_buf(w.out_norm_b.data(), w.out_norm_b.size() * sizeof(float));
      ctx->w_dir0_w = req_buf(w.dir0_w.data(), w.dir0_w.size() * sizeof(float));
      ctx->w_dir0_b = req_buf(w.dir0_b.data(), w.dir0_b.size() * sizeof(float));
      ctx->w_dir2_w = req_buf(w.dir2_w.data(), w.dir2_w.size() * sizeof(float));
      ctx->w_dir2_b = req_buf(w.dir2_b.data(), w.dir2_b.size() * sizeof(float));
      ctx->w_scale0_w = req_buf(w.scale0_w.data(), w.scale0_w.size() * sizeof(float));
      ctx->w_scale0_b = req_buf(w.scale0_b.data(), w.scale0_b.size() * sizeof(float));
      ctx->w_scale2_w = req_buf(w.scale2_w.data(), w.scale2_w.size() * sizeof(float));
      ctx->w_scale2_b = req_buf(w.scale2_b.data(), w.scale2_b.size() * sizeof(float));

      ctx->a_h1 = req_buf(nullptr, static_cast<size_t>(V) * 96 * sizeof(float));
      ctx->a_h = req_buf(nullptr, static_cast<size_t>(V) * 96 * sizeof(float));
      ctx->a_n1 = req_buf(nullptr, static_cast<size_t>(V) * 96 * sizeof(float));
      ctx->a_m = req_buf(nullptr, static_cast<size_t>(V) * 96 * sizeof(float));
      ctx->a_mlp = req_buf(nullptr, static_cast<size_t>(V) * 384 * sizeof(float));

      const NSUInteger uV = static_cast<NSUInteger>(V);
      ctx->m_h1 = req_mat(ctx->a_h1, uV, 96);
      ctx->m_h = req_mat(ctx->a_h, uV, 96);
      ctx->m_n1 = req_mat(ctx->a_n1, uV, 96);
      ctx->m_m = req_mat(ctx->a_m, uV, 96);
      ctx->m_mlp = req_mat(ctx->a_mlp, uV, 384);

      ctx->m_w_enc2 = req_mat(ctx->w_enc2_w, 96, 96);
      ctx->m_w_proj = req_mat(ctx->w_proj_w, 96, 96);
      ctx->m_w_mlp0 = req_mat(ctx->w_mlp0_w, 384, 96);
      ctx->m_w_mlp2 = req_mat(ctx->w_mlp2_w, 96, 384);
      ctx->m_w_dir0 = req_mat(ctx->w_dir0_w, 96, 96);

      ctx->mm_96_96_set = [[MPSMatrixMultiplication alloc]
          initWithDevice:dev transposeLeft:NO transposeRight:YES
          resultRows:uV resultColumns:96 interiorColumns:96 alpha:1.0 beta:0.0];
      ctx->mm_96_96_acc = [[MPSMatrixMultiplication alloc]
          initWithDevice:dev transposeLeft:NO transposeRight:YES
          resultRows:uV resultColumns:96 interiorColumns:96 alpha:1.0 beta:1.0];
      ctx->mm_96_384_set = [[MPSMatrixMultiplication alloc]
          initWithDevice:dev transposeLeft:NO transposeRight:YES
          resultRows:uV resultColumns:384 interiorColumns:96 alpha:1.0 beta:0.0];
      ctx->mm_384_96_acc = [[MPSMatrixMultiplication alloc]
          initWithDevice:dev transposeLeft:NO transposeRight:YES
          resultRows:uV resultColumns:96 interiorColumns:384 alpha:1.0 beta:1.0];
      if (!alloc_ok || !ctx->mm_96_96_set || !ctx->mm_96_96_acc ||
          !ctx->mm_96_384_set || !ctx->mm_384_96_acc) {
        delete ctx;
        return nullptr;
      }
    }
    return ctx;
  }
}

void metal_destroy(MetalContext *ctx) {
  @autoreleasepool {
    delete ctx;
  }
}

bool metal_sync_colliders(MetalContext *ctx, const CoreState &st) {
  if (!ctx) return false;
  @autoreleasepool {
    id<MTLDevice> dev = g_shared.device;
    const int32_t new_nodes = static_cast<int32_t>(st.col_bvh.size());
    const int32_t new_tris = st.col_num_tris;
    const bool new_prev = (st.col_prev_verts.size() == st.col_verts.size() && !st.col_verts.empty());
    if (new_nodes > 0) {
      id<MTLBuffer> b_nodes = make_buf(dev, st.col_bvh.data(), st.col_bvh.size() * sizeof(BvhNode));
      id<MTLBuffer> b_order = make_buf(dev, st.col_tri_order.data(), st.col_tri_order.size() * sizeof(int32_t));
      id<MTLBuffer> b_tris = make_buf(dev, st.col_tris.data(), st.col_tris.size() * sizeof(int32_t));
      id<MTLBuffer> b_verts = make_buf(dev, st.col_verts.data(), st.col_verts.size() * sizeof(float));
      id<MTLBuffer> b_prev = make_buf(dev, st.col_prev_verts.data(), st.col_prev_verts.size() * sizeof(float));
      if (!b_nodes || !b_order || !b_tris || !b_verts || !b_prev) {
        return false;
      }
      ctx->b_col_nodes = b_nodes;
      ctx->b_col_order = b_order;
      ctx->b_col_tris = b_tris;
      ctx->b_col_verts = b_verts;
      ctx->b_col_prev_verts = b_prev;
    }
    ctx->col_bvh_nodes = new_nodes;
    ctx->col_num_tris = new_tris;
    ctx->has_prev_col = new_prev;
    return true;
  }
}

void metal_sync_pins(MetalContext *ctx, const CoreState &st) {
  if (!ctx) return;
  std::memcpy(ctx->b_pinned.contents, st.pinned.data(), st.pinned.size());
  std::memcpy(ctx->b_pin_targets.contents, st.pin_targets.data(), st.pin_targets.size() * sizeof(float));
}

void metal_sync_positions(MetalContext *ctx, const CoreState &st) {
  if (!ctx) return;
  std::memcpy(ctx->b_pos.contents, st.pos.data(), st.pos.size() * sizeof(float));
  std::memcpy(ctx->b_vel.contents, st.vel.data(), st.vel.size() * sizeof(float));
}

void metal_sync_rest_state(MetalContext *ctx, const CoreState &st) {
  if (!ctx) return;
  if (!st.tri_dm_inv.empty()) {
    std::memcpy(ctx->b_tri_dm.contents, st.tri_dm_inv.data(), st.tri_dm_inv.size() * sizeof(float));
  }
  if (!st.tri_area.empty()) {
    std::memcpy(ctx->b_tri_area.contents, st.tri_area.data(), st.tri_area.size() * sizeof(float));
  }
  if (!st.hinge_rest.empty()) {
    std::memcpy(ctx->b_hinge_rest.contents, st.hinge_rest.data(), st.hinge_rest.size() * sizeof(float));
  }
  if (!st.hinge_weight.empty()) {
    std::memcpy(ctx->b_hinge_wt.contents, st.hinge_weight.data(), st.hinge_weight.size() * sizeof(float));
  }
  if (!st.torn_faces.empty()) {
    std::memcpy(ctx->b_torn_faces.contents, st.torn_faces.data(), st.torn_faces.size());
  }
}

int32_t metal_neural_forward_eval(
    MetalContext *ctx, CoreState &st,
    const float *grad_cur, const float *grad_prev, const float *prev_dx,
    const float *log_scale_in, float max_log_scale,
    float *out_dx, float *out_log_scale) {
  (void)st;
  if (!ctx || !ctx->has_weights) return -1;
  @autoreleasepool {
    const size_t v3_bytes = static_cast<size_t>(ctx->V) * 3 * sizeof(float);
    std::memcpy(ctx->b_grad.contents, grad_cur, v3_bytes);
    std::memcpy(ctx->b_hist_grad.contents, grad_prev, v3_bytes);
    std::memcpy(ctx->b_hist_dx.contents, prev_dx, v3_bytes);
    std::memcpy(ctx->b_log_scale.contents, log_scale_in, 3 * sizeof(float));

    StepUniformsHost u{};
    u.num_verts = ctx->V;
    u.soft_attach = 0;
    u.max_log_scale = max_log_scale;

    id<MTLCommandBuffer> cb = [g_shared.queue commandBuffer];
    if (!cb) return -1;
    encode_neural_pass(cb, ctx, u, ctx->b_grad, ctx->b_hist_grad, ctx->b_hist_dx, 0);
    [cb commit];
    [cb waitUntilCompleted];
    if (cb.status != MTLCommandBufferStatusCompleted) {
      return -1;
    }

    std::memcpy(out_dx, ctx->b_dx_tmp.contents, v3_bytes);
    std::memcpy(out_log_scale, ctx->b_log_scale.contents, 3 * sizeof(float));
    return 0;
  }
}

int32_t metal_step_frame(
    MetalContext *ctx, CoreState &st, const AngeloDefParams &p,
    float *out_pos, AngeloDefStepResult *stats) {
  if (!ctx) return -1;
  auto t_start = std::chrono::steady_clock::now();
  @autoreleasepool {
    id<MTLDevice> dev = g_shared.device;
    const int32_t V = ctx->V;
    const int32_t substeps = std::max(1, p.substeps);
    const int32_t iters = std::max(1, p.iterations);
    const float sub_dt = p.dt / static_cast<float>(substeps);
    const bool use_nn = (p.use_neural != 0) && ctx->has_weights;

    *static_cast<uint32_t *>(ctx->b_trunc_cnt.contents) = 0u;
    std::memcpy(ctx->b_log_scale.contents, st.log_scale, 3 * sizeof(float));

    int32_t last_vt = 0, last_ee = 0;
    for (int32_t sub = 0; sub < substeps; ++sub) {
      /* Broadphase self-collision detection on unified memory (zero copy). */
      int32_t n_vt = 0, n_ee = 0;
      if (p.self_collision) {
        detect_self_collision_pairs(st, static_cast<const float *>(ctx->b_pos.contents),
                                    std::max(p.self_thickness * 2.5f, 0.007f));
        n_vt = static_cast<int32_t>(st.vt_pairs.size() / 2);
        n_ee = static_cast<int32_t>(st.ee_pairs.size() / 2);
        if (static_cast<size_t>(n_vt) > ctx->vt_cap) {
          const size_t new_cap = static_cast<size_t>(n_vt) * 2;
          id<MTLBuffer> grown = make_buf(dev, nullptr, new_cap * 2 * sizeof(int32_t));
          if (!grown) return -1;
          ctx->b_vt_pairs = grown;
          ctx->vt_cap = new_cap;
        }
        if (n_vt > 0) std::memcpy(ctx->b_vt_pairs.contents, st.vt_pairs.data(), st.vt_pairs.size() * sizeof(int32_t));
        if (static_cast<size_t>(n_ee) > ctx->ee_cap) {
          const size_t new_cap = static_cast<size_t>(n_ee) * 2;
          id<MTLBuffer> grown = make_buf(dev, nullptr, new_cap * 2 * sizeof(int32_t));
          if (!grown) return -1;
          ctx->b_ee_pairs = grown;
          ctx->ee_cap = new_cap;
        }
        if (n_ee > 0) std::memcpy(ctx->b_ee_pairs.contents, st.ee_pairs.data(), st.ee_pairs.size() * sizeof(int32_t));
      }
      last_vt = n_vt;
      last_ee = n_ee;

      StepUniformsHost u{};
      u.num_verts = V;
      u.num_tris = st.num_tris;
      u.num_hinges = st.num_hinges;
      u.num_edges = st.num_edges;
      u.num_stitches = st.num_stitches;
      u.num_tets = st.num_tets;
      u.col_num_tris = ctx->col_num_tris;
      u.col_bvh_nodes = ctx->col_bvh_nodes;
      u.n_vt_pairs = n_vt;
      u.n_ee_pairs = n_ee;
      /* Internal adaptive variant for learned cloth, matching the CPU predictor. */
      u.init_mode = (use_nn && st.num_tets == 0 && p.init_mode == 1) ? 3 : p.init_mode;
      u.soft_attach = p.soft_attach;
      u.self_collision = p.self_collision;
      u.enable_dat = p.enable_dat;
      u.has_floor = p.has_floor;
      u.joint_body_dat = p.joint_body_dat;
      u.has_prev_col = ctx->has_prev_col ? 1 : 0;

      u.sub_dt = sub_dt;
      u.inv_dt2 = 1.0f / std::max(sub_dt * sub_dt, 1e-10f);
      u.inv_substeps = 1.0f / static_cast<float>(substeps);
      u.damp = std::exp(-p.air_damping * sub_dt * 8.0f);
      u.tri_ke = p.tri_ke; u.tri_ka = p.tri_ka; u.bend_k = p.bend_k;
      u.tet_mu = p.tet_mu; u.tet_lam = p.tet_lam;
      u.stitch_k = p.stitch_k; u.attach_k = p.attach_k;
      u.gx = p.gravity[0]; u.gy = p.gravity[1]; u.gz = p.gravity[2];
      u.wx = p.wind[0]; u.wy = p.wind[1]; u.wz = p.wind[2];
      u.body_thickness = p.body_thickness; u.body_stiffness = p.body_stiffness;
      u.body_friction = p.body_friction; u.self_thickness = p.self_thickness;
      u.self_stiffness = p.self_stiffness; u.dat_gamma = p.dat_gamma;
      u.floor_z = p.floor_z; u.max_log_scale = p.max_log_scale;

      /* ENTIRE SUBSTEP (predict + GPU BVH query + K iterations of elasticity + 113K MPS NN + DAT + vel)
       * executes inside ONE SINGLE MTLCommandBuffer with ZERO CPU synchronization! */
      id<MTLCommandBuffer> cb = [g_shared.queue commandBuffer];
      if (!cb) return -1;
      {
        id<MTLComputeCommandEncoder> enc = [cb computeCommandEncoder];
        [enc setBytes:&u length:sizeof(u) atIndex:0];
        [enc setBuffer:ctx->b_pos offset:0 atIndex:1];
        [enc setBuffer:ctx->b_prev_sub offset:0 atIndex:2];
        [enc setBuffer:ctx->b_inert offset:0 atIndex:3];
        [enc setBuffer:ctx->b_vel offset:0 atIndex:4];
        [enc setBuffer:ctx->b_prev_vel offset:0 atIndex:5];
        [enc setBuffer:ctx->b_pinned offset:0 atIndex:6];
        [enc setBuffer:ctx->b_pin_targets offset:0 atIndex:7];
        dispatch_1d(enc, g_shared.p_predict, V);

        [enc setBytes:&u length:sizeof(u) atIndex:0];
        [enc setBuffer:ctx->b_prev_sub offset:0 atIndex:1];
        [enc setBuffer:ctx->b_col_nodes offset:0 atIndex:2];
        [enc setBuffer:ctx->b_col_order offset:0 atIndex:3];
        [enc setBuffer:ctx->b_col_tris offset:0 atIndex:4];
        [enc setBuffer:ctx->b_col_verts offset:0 atIndex:5];
        [enc setBuffer:ctx->b_col_prev_verts offset:0 atIndex:6];
        [enc setBuffer:ctx->b_body_pts offset:0 atIndex:7];
        [enc setBuffer:ctx->b_body_nrm offset:0 atIndex:8];
        [enc setBuffer:ctx->b_body_disp offset:0 atIndex:9];
        [enc setBuffer:ctx->b_body_valid offset:0 atIndex:10];
        dispatch_1d(enc, g_shared.p_bvh, V);
        [enc endEncoding];
      }

      for (int32_t it = 0; it < iters; ++it) {
        /* A. Compute physics gradients on GPU */
        {
          id<MTLComputeCommandEncoder> enc = [cb computeCommandEncoder];
          [enc setBytes:&u length:sizeof(u) atIndex:0];
          [enc setBuffer:ctx->b_pos offset:0 atIndex:1];
          [enc setBuffer:ctx->b_inert offset:0 atIndex:2];
          [enc setBuffer:ctx->b_prev_sub offset:0 atIndex:3];
          [enc setBuffer:ctx->b_mass offset:0 atIndex:4];
          [enc setBuffer:ctx->b_pinned offset:0 atIndex:5];
          [enc setBuffer:ctx->b_pin_targets offset:0 atIndex:6];
          [enc setBuffer:ctx->b_body_pts offset:0 atIndex:7];
          [enc setBuffer:ctx->b_body_nrm offset:0 atIndex:8];
          [enc setBuffer:ctx->b_body_disp offset:0 atIndex:9];
          [enc setBuffer:ctx->b_body_valid offset:0 atIndex:10];
          [enc setBuffer:ctx->b_grad offset:0 atIndex:11];
          [enc setBuffer:ctx->b_diag_h offset:0 atIndex:12];
          dispatch_1d(enc, g_shared.p_vgrad, V);

          if (st.num_tets > 0) {
            [enc setBytes:&u length:sizeof(u) atIndex:0];
            [enc setBuffer:ctx->b_pos offset:0 atIndex:1];
            [enc setBuffer:ctx->b_tets offset:0 atIndex:2];
            [enc setBuffer:ctx->b_tet_dm offset:0 atIndex:3];
            [enc setBuffer:ctx->b_tet_vol offset:0 atIndex:4];
            [enc setBuffer:ctx->b_grad offset:0 atIndex:5];
            [enc setBuffer:ctx->b_diag_h offset:0 atIndex:6];
            dispatch_1d(enc, g_shared.p_tet, st.num_tets);
          } else {
            if (st.num_tris > 0) {
              [enc setBytes:&u length:sizeof(u) atIndex:0];
              [enc setBuffer:ctx->b_pos offset:0 atIndex:1];
              [enc setBuffer:ctx->b_tris offset:0 atIndex:2];
              [enc setBuffer:ctx->b_tri_dm offset:0 atIndex:3];
              [enc setBuffer:ctx->b_tri_area offset:0 atIndex:4];
              [enc setBuffer:ctx->b_stiff_sc offset:0 atIndex:5];
              [enc setBuffer:ctx->b_grad offset:0 atIndex:6];
              [enc setBuffer:ctx->b_diag_h offset:0 atIndex:7];
              [enc setBuffer:ctx->b_torn_faces offset:0 atIndex:8];
              dispatch_1d(enc, g_shared.p_stretch, st.num_tris);
            }
            if (st.num_hinges > 0) {
              [enc setBytes:&u length:sizeof(u) atIndex:0];
              [enc setBuffer:ctx->b_pos offset:0 atIndex:1];
              [enc setBuffer:ctx->b_hinges offset:0 atIndex:2];
              [enc setBuffer:ctx->b_hinge_rest offset:0 atIndex:3];
              [enc setBuffer:ctx->b_hinge_wt offset:0 atIndex:4];
              [enc setBuffer:ctx->b_bend_sc offset:0 atIndex:5];
              [enc setBuffer:ctx->b_grad offset:0 atIndex:6];
              [enc setBuffer:ctx->b_diag_h offset:0 atIndex:7];
              dispatch_1d(enc, g_shared.p_bend, st.num_hinges);
            }
            if (st.num_stitches > 0) {
              [enc setBytes:&u length:sizeof(u) atIndex:0];
              [enc setBuffer:ctx->b_pos offset:0 atIndex:1];
              [enc setBuffer:ctx->b_stitches offset:0 atIndex:2];
              [enc setBuffer:ctx->b_grad offset:0 atIndex:3];
              [enc setBuffer:ctx->b_diag_h offset:0 atIndex:4];
              dispatch_1d(enc, g_shared.p_stitch, st.num_stitches);
            }
          }
          if (p.self_collision && p.self_stiffness > 0.0f) {
            if (n_vt > 0) {
              [enc setBytes:&u length:sizeof(u) atIndex:0];
              [enc setBuffer:ctx->b_pos offset:0 atIndex:1];
              [enc setBuffer:ctx->b_tris offset:0 atIndex:2];
              [enc setBuffer:ctx->b_vt_pairs offset:0 atIndex:3];
              [enc setBuffer:ctx->b_grad offset:0 atIndex:4];
              [enc setBuffer:ctx->b_diag_h offset:0 atIndex:5];
              dispatch_1d(enc, g_shared.p_self_vt, n_vt);
            }
            if (n_ee > 0) {
              [enc setBytes:&u length:sizeof(u) atIndex:0];
              [enc setBuffer:ctx->b_pos offset:0 atIndex:1];
              [enc setBuffer:ctx->b_edges offset:0 atIndex:2];
              [enc setBuffer:ctx->b_ee_pairs offset:0 atIndex:3];
              [enc setBuffer:ctx->b_grad offset:0 atIndex:4];
              dispatch_1d(enc, g_shared.p_self_ee, n_ee);
            }
          }
          [enc endEncoding];
        }

        /* B. Optimizer step: 113K Learned Optimizer (MPS + MSL) OR analytical preconditioned step */
        if (use_nn) {
          encode_neural_pass(cb, ctx, u, ctx->b_grad, ctx->b_hist_grad, ctx->b_hist_dx, 1);
        } else {
          id<MTLComputeCommandEncoder> enc = [cb computeCommandEncoder];
          [enc setBytes:&u length:sizeof(u) atIndex:0];
          [enc setBuffer:ctx->b_pos offset:0 atIndex:1];
          [enc setBuffer:ctx->b_grad offset:0 atIndex:2];
          [enc setBuffer:ctx->b_diag_h offset:0 atIndex:3];
          [enc setBuffer:ctx->b_pinned offset:0 atIndex:4];
          [enc setBuffer:ctx->b_cand offset:0 atIndex:5];
          dispatch_1d(enc, g_shared.p_analytical, V);
          [enc endEncoding];
        }

        /* C. GPU Divide-and-Truncate (DAT) separating-plane projection + history update */
        {
          id<MTLComputeCommandEncoder> enc = [cb computeCommandEncoder];
          [enc setBytes:&u length:sizeof(u) atIndex:0];
          [enc setBuffer:ctx->b_pos offset:0 atIndex:1];
          [enc setBuffer:ctx->b_cand offset:0 atIndex:2];
          [enc setBuffer:ctx->b_pinned offset:0 atIndex:3];
          [enc setBuffer:ctx->b_body_pts offset:0 atIndex:4];
          [enc setBuffer:ctx->b_body_nrm offset:0 atIndex:5];
          [enc setBuffer:ctx->b_body_valid offset:0 atIndex:6];
          [enc setBuffer:ctx->b_frac offset:0 atIndex:7];
          [enc setBuffer:ctx->b_trunc_cnt offset:0 atIndex:8];
          [enc setBuffer:ctx->b_body_disp offset:0 atIndex:9];
          dispatch_1d(enc, g_shared.p_dat_init, V);

          if (p.enable_dat && n_vt > 0) {
            [enc setBytes:&u length:sizeof(u) atIndex:0];
            [enc setBuffer:ctx->b_pos offset:0 atIndex:1];
            [enc setBuffer:ctx->b_cand offset:0 atIndex:2];
            [enc setBuffer:ctx->b_tris offset:0 atIndex:3];
            [enc setBuffer:ctx->b_vt_pairs offset:0 atIndex:4];
            [enc setBuffer:ctx->b_frac offset:0 atIndex:5];
            dispatch_1d(enc, g_shared.p_dat_vt, n_vt);
          }
          if (p.enable_dat && n_ee > 0) {
            [enc setBytes:&u length:sizeof(u) atIndex:0];
            [enc setBuffer:ctx->b_pos offset:0 atIndex:1];
            [enc setBuffer:ctx->b_cand offset:0 atIndex:2];
            [enc setBuffer:ctx->b_edges offset:0 atIndex:3];
            [enc setBuffer:ctx->b_ee_pairs offset:0 atIndex:4];
            [enc setBuffer:ctx->b_frac offset:0 atIndex:5];
            dispatch_1d(enc, g_shared.p_dat_ee, n_ee);
          }

          [enc setBytes:&u length:sizeof(u) atIndex:0];
          [enc setBuffer:ctx->b_pos offset:0 atIndex:1];
          [enc setBuffer:ctx->b_cand offset:0 atIndex:2];
          [enc setBuffer:ctx->b_grad offset:0 atIndex:3];
          [enc setBuffer:ctx->b_frac offset:0 atIndex:4];
          [enc setBuffer:ctx->b_hist_grad offset:0 atIndex:5];
          [enc setBuffer:ctx->b_hist_dx offset:0 atIndex:6];
          [enc setBuffer:ctx->b_trunc_cnt offset:0 atIndex:7];
          dispatch_1d(enc, g_shared.p_dat_apply, V);
          [enc endEncoding];
        }
      }

      /* D. Post-substep velocity update */
      {
        id<MTLComputeCommandEncoder> enc = [cb computeCommandEncoder];
        [enc setBytes:&u length:sizeof(u) atIndex:0];
        [enc setBuffer:ctx->b_pos offset:0 atIndex:1];
        [enc setBuffer:ctx->b_prev_sub offset:0 atIndex:2];
        [enc setBuffer:ctx->b_pinned offset:0 atIndex:3];
        [enc setBuffer:ctx->b_vel offset:0 atIndex:4];
        [enc setBuffer:ctx->b_prev_vel offset:0 atIndex:5];
        dispatch_1d(enc, g_shared.p_update_vel, V);
        [enc endEncoding];
      }

      [cb commit];
      [cb waitUntilCompleted];
      if (cb.status != MTLCommandBufferStatusCompleted) {
        return -1;
      }
    }

    const float *gpu_pos = static_cast<const float *>(ctx->b_pos.contents);
    std::memcpy(st.pos.data(), gpu_pos, static_cast<size_t>(V) * 3 * sizeof(float));
    std::memcpy(st.vel.data(), ctx->b_vel.contents, static_cast<size_t>(V) * 3 * sizeof(float));
    std::memcpy(st.log_scale, ctx->b_log_scale.contents, 3 * sizeof(float));
    if (!st.col_verts.empty()) {
      st.col_prev_verts = st.col_verts;
      const size_t col_bytes = st.col_verts.size() * sizeof(float);
      if (ctx->b_col_prev_verts && ctx->b_col_prev_verts.length >= col_bytes) {
        std::memcpy(ctx->b_col_prev_verts.contents, st.col_verts.data(), col_bytes);
      }
    }
    if (out_pos) std::memcpy(out_pos, gpu_pos, static_cast<size_t>(V) * 3 * sizeof(float));

    float max_stretch = 1.0f;
    for (int32_t ei = 0; ei < st.num_edges; ++ei) {
      if (!st.edge_dead.empty() && st.edge_dead[ei]) continue;
      int32_t a = st.edges[ei * 2 + 0], b = st.edges[ei * 2 + 1];
      float dx = gpu_pos[b * 3 + 0] - gpu_pos[a * 3 + 0];
      float dy = gpu_pos[b * 3 + 1] - gpu_pos[a * 3 + 1];
      float dz = gpu_pos[b * 3 + 2] - gpu_pos[a * 3 + 2];
      float r = std::sqrt(dx * dx + dy * dy + dz * dz) / std::max(st.edge_rest_len[ei], 1e-6f);
      if (r > max_stretch) max_stretch = r;
    }

    if (stats) {
      stats->backend_used = ANGELO_DEF_BACKEND_METAL;
      stats->step_ms = static_cast<float>(
          std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - t_start).count());
      stats->physics_ms = stats->step_ms;
      stats->nn_ms = 0.0f;
      stats->dat_truncations = static_cast<int32_t>(*static_cast<uint32_t *>(ctx->b_trunc_cnt.contents));
      stats->active_vt_pairs = last_vt;
      stats->active_ee_pairs = last_ee;
      stats->max_stretch = max_stretch;
      stats->log_scale[0] = st.log_scale[0];
      stats->log_scale[1] = st.log_scale[1];
      stats->log_scale[2] = st.log_scale[2];
    }
    return 0;
  }
}

/* ============================================================================
 * Multi-Layer Coupled XPBD Metal GPU Context (anisotropic per-edge alpha)
 * ============================================================================ */
struct MlUniformsHost {
  int32_t num_verts;
  int32_t num_constraints;
  float boost;
  float clamp_lo;
  float clamp_hi;
  float len_eps;
};

struct MetalMlContext {
  int32_t V = 0;
  int32_t E = 0, B = 0, S = 0;
  id<MTLBuffer> b_pos = nil, b_inv_mass = nil, b_dx_acc = nil, b_deg_acc = nil;
  id<MTLBuffer> b_edges = nil, b_edge_rest = nil, b_edge_alpha = nil, b_edge_lam = nil;
  id<MTLBuffer> b_bends = nil, b_bend_rest = nil, b_bend_alpha = nil, b_bend_lam = nil;
  id<MTLBuffer> b_seams = nil, b_seam_rest = nil, b_seam_alpha = nil, b_seam_lam = nil;
};

MetalMlContext *metal_ml_create(
    int32_t num_verts, const float *inv_mass,
    int32_t num_edges, const int32_t *edges, const float *edge_rest, const float *edge_alpha,
    int32_t num_bends, const int32_t *bends, const float *bend_rest, const float *bend_alpha,
    int32_t num_seams, const int32_t *seams, const float *seam_rest, const float *seam_alpha) {
  if (num_verts <= 0 || !inv_mass || !ensure_shared_device()) return nullptr;
  @autoreleasepool {
    id<MTLDevice> dev = g_shared.device;
    auto *ctx = new (std::nothrow) MetalMlContext();
    if (!ctx) return nullptr;
    ctx->V = num_verts;
    ctx->E = std::max<int32_t>(0, num_edges);
    ctx->B = std::max<int32_t>(0, num_bends);
    ctx->S = std::max<int32_t>(0, num_seams);
    bool alloc_ok = true;
    auto req_buf = [&](const void *data, size_t bytes) -> id<MTLBuffer> {
      id<MTLBuffer> b = make_buf(dev, data, bytes);
      if (!b) alloc_ok = false;
      return b;
    };
    ctx->b_pos = req_buf(nullptr, static_cast<size_t>(num_verts) * 3 * sizeof(float));
    ctx->b_inv_mass = req_buf(inv_mass, static_cast<size_t>(num_verts) * sizeof(float));
    ctx->b_dx_acc = req_buf(nullptr, static_cast<size_t>(num_verts) * 3 * sizeof(uint32_t));
    ctx->b_deg_acc = req_buf(nullptr, static_cast<size_t>(num_verts) * sizeof(uint32_t));
    if (ctx->E > 0 && edges && edge_rest && edge_alpha) {
      ctx->b_edges = req_buf(edges, static_cast<size_t>(ctx->E) * 2 * sizeof(int32_t));
      ctx->b_edge_rest = req_buf(edge_rest, static_cast<size_t>(ctx->E) * sizeof(float));
      ctx->b_edge_alpha = req_buf(edge_alpha, static_cast<size_t>(ctx->E) * sizeof(float));
      ctx->b_edge_lam = req_buf(nullptr, static_cast<size_t>(ctx->E) * sizeof(float));
    }
    if (ctx->B > 0 && bends && bend_rest && bend_alpha) {
      ctx->b_bends = req_buf(bends, static_cast<size_t>(ctx->B) * 2 * sizeof(int32_t));
      ctx->b_bend_rest = req_buf(bend_rest, static_cast<size_t>(ctx->B) * sizeof(float));
      ctx->b_bend_alpha = req_buf(bend_alpha, static_cast<size_t>(ctx->B) * sizeof(float));
      ctx->b_bend_lam = req_buf(nullptr, static_cast<size_t>(ctx->B) * sizeof(float));
    }
    if (ctx->S > 0 && seams && seam_rest && seam_alpha) {
      ctx->b_seams = req_buf(seams, static_cast<size_t>(ctx->S) * 2 * sizeof(int32_t));
      ctx->b_seam_rest = req_buf(seam_rest, static_cast<size_t>(ctx->S) * sizeof(float));
      ctx->b_seam_alpha = req_buf(seam_alpha, static_cast<size_t>(ctx->S) * sizeof(float));
      ctx->b_seam_lam = req_buf(nullptr, static_cast<size_t>(ctx->S) * sizeof(float));
    }
    if (!alloc_ok) {
      delete ctx;
      return nullptr;
    }
    return ctx;
  }
}

void metal_ml_destroy(MetalMlContext *ctx) {
  @autoreleasepool {
    delete ctx;
  }
}

bool metal_ml_xpbd_project(
    MetalMlContext *ctx, float *pos,
    int32_t iters, float stretch_boost, float bend_boost, float seam_boost) {
  if (!ctx || !pos || ctx->V <= 0 || iters <= 0) return false;
  @autoreleasepool {
    const size_t p_bytes = static_cast<size_t>(ctx->V) * 3 * sizeof(float);
    std::memcpy(ctx->b_pos.contents, pos, p_bytes);
    if (ctx->b_edge_lam) std::memset(ctx->b_edge_lam.contents, 0, static_cast<size_t>(ctx->E) * sizeof(float));
    if (ctx->b_bend_lam) std::memset(ctx->b_bend_lam.contents, 0, static_cast<size_t>(ctx->B) * sizeof(float));
    if (ctx->b_seam_lam) std::memset(ctx->b_seam_lam.contents, 0, static_cast<size_t>(ctx->S) * sizeof(float));

    id<MTLCommandBuffer> cb = [g_shared.queue commandBuffer];
    if (!cb) return false;
    auto encode_group = [&](id<MTLBuffer> b_pairs, id<MTLBuffer> b_rest, id<MTLBuffer> b_alpha,
                            id<MTLBuffer> b_lam, int32_t cnt, float boost, float c_lo, float c_hi) {
      if (cnt <= 0 || !b_pairs) return;
      MlUniformsHost u{ctx->V, cnt, std::min(1.15f, std::max(0.5f, boost)), c_lo, c_hi, 1e-8f};
      id<MTLComputeCommandEncoder> enc = [cb computeCommandEncoder];
      [enc setBytes:&u length:sizeof(u) atIndex:0];
      [enc setBuffer:ctx->b_dx_acc offset:0 atIndex:1];
      [enc setBuffer:ctx->b_deg_acc offset:0 atIndex:2];
      dispatch_1d(enc, g_shared.p_ml_zero, ctx->V);
      [enc memoryBarrierWithScope:MTLBarrierScopeBuffers];

      [enc setBytes:&u length:sizeof(u) atIndex:0];
      [enc setBuffer:ctx->b_pos offset:0 atIndex:1];
      [enc setBuffer:ctx->b_inv_mass offset:0 atIndex:2];
      [enc setBuffer:b_pairs offset:0 atIndex:3];
      [enc setBuffer:b_rest offset:0 atIndex:4];
      [enc setBuffer:b_alpha offset:0 atIndex:5];
      [enc setBuffer:b_lam offset:0 atIndex:6];
      [enc setBuffer:ctx->b_dx_acc offset:0 atIndex:7];
      [enc setBuffer:ctx->b_deg_acc offset:0 atIndex:8];
      dispatch_1d(enc, g_shared.p_ml_dist_accum, cnt);
      [enc memoryBarrierWithScope:MTLBarrierScopeBuffers];

      [enc setBytes:&u length:sizeof(u) atIndex:0];
      [enc setBuffer:ctx->b_pos offset:0 atIndex:1];
      [enc setBuffer:ctx->b_dx_acc offset:0 atIndex:2];
      [enc setBuffer:ctx->b_deg_acc offset:0 atIndex:3];
      dispatch_1d(enc, g_shared.p_ml_dist_apply, ctx->V);
      [enc endEncoding];
    };

    for (int32_t it = 0; it < iters; ++it) {
      encode_group(ctx->b_seams, ctx->b_seam_rest, ctx->b_seam_alpha, ctx->b_seam_lam, ctx->S, seam_boost, 0.0f, 1.02f);
      encode_group(ctx->b_edges, ctx->b_edge_rest, ctx->b_edge_alpha, ctx->b_edge_lam, ctx->E, stretch_boost, 0.0f, 0.0f);
      encode_group(ctx->b_bends, ctx->b_bend_rest, ctx->b_bend_alpha, ctx->b_bend_lam, ctx->B, bend_boost, 0.82f, 1.18f);
    }
    [cb commit];
    [cb waitUntilCompleted];
    if (cb.status != MTLCommandBufferStatusCompleted) return false;
    std::memcpy(pos, ctx->b_pos.contents, p_bytes);
    return true;
  }
}

} /* namespace angelo_def */
