/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later
 *
 * Angelo v4.0.0 Experimental Jupitershot Geometry, Compiler, Physics & Agent Silicon API:
 * - JUPITER-04 NANITE-DAG-CORE: 128-tri meshlet QEM cluster-DAG + crack-free screen-error cut
 * - JUPITER-05 NVRTC-METAL-GEOM-JIT: Live runtime Metal MSL / NVRTC CUDA / fused-SSA SIMD JIT
 * - JUPITER-06 NEURAL-QUAD-RETOPO: 4-RoSy field-aligned all-quad retopology + ABF++ UV unwrap
 * - JUPITER-07 DIFF-XPBD-ENGINEERING: Forward + implicit adjoint differentiable XPBD solver
 * - JUPITER-08 GRAMMAR-LOCKED-RLVR: Microsecond vocabulary bitset logit masking kernel
 * - JUPITER-09 WORLD-MODEL-TO-APVM: Fast 3D spatial point-cloud plane + cluster segmentation
 */

#pragma once

#include "angelo_gpu_sim_api.h"

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* ==================== JUPITER-04: NANITE-DAG-CORE VIRTUALIZED GEOMETRY ==================== */

typedef struct AngeloJupiterNaniteStats {
  int32_t num_levels;
  int32_t num_clusters;
  int32_t num_groups;
  int32_t total_leaf_tris;
  int32_t total_dag_tris;
  float max_error;
} AngeloJupiterNaniteStats;

/* Build a hierarchical Nanite-style cluster DAG (128-tri meshlets, 4-cluster group boundary-locked
 * QEM simplification, strictly monotonic parent/child error bounds).
 * Returns opaque handle > 0 on success, <= 0 on error. */
ANGELO_GPUSIM_API int64_t angelo_jupiter_nanite_build_dag(const float *verts_xyz,
                                                          int32_t num_verts,
                                                          const int32_t *tris_ijk,
                                                          int32_t num_tris,
                                                          int32_t max_cluster_tris,
                                                          AngeloJupiterNaniteStats *out_stats);

ANGELO_GPUSIM_API int32_t angelo_jupiter_nanite_destroy(int64_t handle);

/* Perform frustum + backface-cone + monotonic screen-error DAG cut selection, emitting the
 * crack-free active triangle index buffer for the requested camera & pixel_error_threshold.
 * Returns backend ID used (METAL=1, CUDA=2, CPU=3) or negative on error. */
ANGELO_GPUSIM_API int32_t angelo_jupiter_nanite_select_cut(int64_t handle,
                                                           const float cam_pos[3],
                                                           const float cam_fwd[3],
                                                           const float cam_right[3],
                                                           const float cam_up[3],
                                                           float tan_half_fov_x,
                                                           float tan_half_fov_y,
                                                           int32_t viewport_height,
                                                           float pixel_error_threshold,
                                                           int32_t max_out_verts,
                                                           int32_t max_out_tris,
                                                           float *out_verts_xyz,
                                                           int32_t *out_tris_ijk,
                                                           int32_t *out_num_verts,
                                                           int32_t *out_num_tris,
                                                           int32_t *out_active_clusters,
                                                           int32_t backend);

/* ==================== JUPITER-05: NVRTC-METAL-GEOM-JIT COMPILER ==================== */

/* Fused SSA instruction (3-address register machine, compiles to live Metal MSL, NVRTC PTX,
 * or C++17 fused register SIMD evaluator). Up to 64 virtual registers, <= 256 instructions.
 * Input registers: r0=u, r1=v, r2=x, r3=y, r4=z, r5=idx_norm.
 * Output registers: out_rx, out_ry, out_rz written into out_xyz[i*3 + 0..2]. */
enum AngeloJupiterSsaOp {
  ANGELO_JSSA_CONST = 0,     /* r[dst] = imm */
  ANGELO_JSSA_MOV = 1,       /* r[dst] = r[a] */
  ANGELO_JSSA_ADD = 10,      /* r[dst] = r[a] + r[b] */
  ANGELO_JSSA_SUB = 11,      /* r[dst] = r[a] - r[b] */
  ANGELO_JSSA_MUL = 12,      /* r[dst] = r[a] * r[b] */
  ANGELO_JSSA_DIV = 13,      /* r[dst] = safe_div(r[a], r[b]) */
  ANGELO_JSSA_FMA = 14,      /* r[dst] = r[a] * r[b] + r[c] */
  ANGELO_JSSA_POW = 15,      /* r[dst] = pow(|r[a]|, clamp(r[b])) */
  ANGELO_JSSA_MIN = 16,      /* r[dst] = min(r[a], r[b]) */
  ANGELO_JSSA_MAX = 17,      /* r[dst] = max(r[a], r[b]) */
  ANGELO_JSSA_NEG = 20,      /* r[dst] = -r[a] */
  ANGELO_JSSA_ABS = 21,      /* r[dst] = |r[a]| */
  ANGELO_JSSA_SIN = 22,      /* r[dst] = sin(r[a]) */
  ANGELO_JSSA_COS = 23,      /* r[dst] = cos(r[a]) */
  ANGELO_JSSA_SQRT = 24,     /* r[dst] = sqrt(max(0, r[a])) */
  ANGELO_JSSA_EXP = 25,      /* r[dst] = exp(clamp(r[a], -20, 20)) */
  ANGELO_JSSA_LOG = 26,      /* r[dst] = log(max(1e-6, r[a])) */
  ANGELO_JSSA_FLOOR = 27,    /* r[dst] = floor(r[a]) */
  ANGELO_JSSA_CLAMP01 = 28,  /* r[dst] = clamp(r[a], 0, 1) */
  ANGELO_JSSA_NOISE2D = 30,  /* r[dst] = value_noise2d(r[a], r[b]) */
  ANGELO_JSSA_FBM2D = 31,    /* r[dst] = fbm2d(r[a], r[b]) */
};

typedef struct AngeloJupiterSsaInstr {
  int32_t op;
  int32_t dst;
  int32_t a;
  int32_t b;
  int32_t c;
  float imm;
} AngeloJupiterSsaInstr;

/* Compile fused SSA IR into a cached native kernel handle:
 * - macOS: emits sandboxed Metal Shading Language (MSL) and compiles live via MTLDevice newLibraryWithSource!
 * - Windows/Linux CUDA: emits sandboxed CUDA C++ and compiles live via dynamic libnvrtc (or falls back to C++17 SIMD).
 * - CPU: builds cache-resident optimized fused SSA schedule.
 * Returns handle > 0 on success, <= 0 on validation/compile error.
 * out_backend_used receives actual compiled target (METAL=1, CUDA=2, CPU=3). */
ANGELO_GPUSIM_API int64_t angelo_jupiter_jit_compile(const AngeloJupiterSsaInstr *instrs,
                                                     int32_t num_instrs,
                                                     int32_t out_rx,
                                                     int32_t out_ry,
                                                     int32_t out_rz,
                                                     int32_t preferred_backend,
                                                     int32_t *out_backend_used,
                                                     int32_t *out_cache_hit);

/* Execute compiled kernel over an (nu x nv) parametric grid or explicit in_xyz[count*3] buffer.
 * When in_xyz == NULL, evaluates (u, v) on [u0, u1] x [v0, v1] with count = nu * nv.
 * Returns backend ID used or negative on error. */
ANGELO_GPUSIM_API int32_t angelo_jupiter_jit_eval(int64_t handle,
                                                  const float *in_xyz,
                                                  int32_t nu,
                                                  int32_t nv,
                                                  float u0,
                                                  float u1,
                                                  float v0,
                                                  float v1,
                                                  float *out_xyz);

ANGELO_GPUSIM_API int32_t angelo_jupiter_jit_release(int64_t handle);

/* Query live JIT compiler telemetry (compiled kernels, cache hits, live Metal/NVRTC availability). */
ANGELO_GPUSIM_API void angelo_jupiter_jit_stats(int32_t *out_cached_kernels,
                                                int32_t *out_cache_hits,
                                                int32_t *out_metal_jit_ready,
                                                int32_t *out_nvrtc_jit_ready);

/* ==================== JUPITER-06: NEURAL-QUAD-RETOPO + ABF++ UV ==================== */

/* Instant Field-Aligned 4-RoSy orientation + position field smoothing & all-quad extraction.
 * guarantees 100% valid quad faces (out_quads[out_num_quads * 4]) with outward winding.
 * Returns backend ID used or negative on error. */
ANGELO_GPUSIM_API int32_t angelo_jupiter_retopo_field_quad(const float *verts_xyz,
                                                           int32_t num_verts,
                                                           const int32_t *tris_ijk,
                                                           int32_t num_tris,
                                                           float target_edge_len,
                                                           float crease_angle_deg,
                                                           int32_t smooth_iters,
                                                           int32_t max_out_verts,
                                                           int32_t max_out_quads,
                                                           float *out_verts_xyz,
                                                           int32_t *out_quads_ijkl,
                                                           int32_t *out_num_verts,
                                                           int32_t *out_num_quads,
                                                           float *out_mean_quad_quality,
                                                           int32_t backend);

/* ABF++ (Angle-Based Flattening++) UV parameterization for a triangle mesh chart.
 * Minimizes angular distortion via projected angle-space optimization + sparse conformal solve.
 * Returns 0 on success or negative on error. */
ANGELO_GPUSIM_API int32_t angelo_jupiter_uv_abfpp(const float *verts_xyz,
                                                  int32_t num_verts,
                                                  const int32_t *tris_ijk,
                                                  int32_t num_tris,
                                                  int32_t max_iters,
                                                  float *out_uvs,
                                                  float *out_mean_angle_err_deg,
                                                  float *out_area_distortion);

/* ==================== JUPITER-07: DIFF-XPBD-ENGINEERING ==================== */

/* Forward + implicit reverse-mode adjoint Differentiable XPBD simulation for spring/cloth/truss
 * networks with floor/plane collision and per-vertex inverse mass (0 = pinned).
 *
 * Computes final positions out_pos_xyz, scalar L2 loss against target_pos_xyz (masked by
 * target_mask), and EXACT reverse-mode gradients:
 *   out_grad_compliance      dL / d(edge_compliance)
 *   out_grad_init_pos_xyz    [num_verts * 3] dL / d(init_pos_xyz) (may be NULL)
 *   out_grad_rest_lengths    [num_edges]     dL / d(edge_rest_len) (may be NULL)
 * Returns backend ID used (METAL=1, CUDA=2, CPU=3) or negative on error. */
ANGELO_GPUSIM_API int32_t angelo_jupiter_diff_xpbd_step_adjoint(const float *init_pos_xyz,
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
                                                                const float *target_pos_xyz,
                                                                const float *target_mask,
                                                                float *out_final_pos_xyz,
                                                                float *out_loss,
                                                                float *out_grad_compliance,
                                                                float *out_grad_init_pos_xyz,
                                                                float *out_grad_rest_lengths,
                                                                int32_t backend);

/* ==================== JUPITER-08: GRAMMAR-LOCKED BITSET LOGIT MASK ==================== */

/* Apply XGrammar-style uint64 packed bitmask directly onto FP32 vocabulary logits in-place
 * (setting disallowed tokens to -1e30f). Runs in microseconds via SIMD / parallel threads.
 * Returns number of allowed tokens (>= 0) or negative on error. */
ANGELO_GPUSIM_API int32_t angelo_jupiter_grammar_apply_bitmask(float *inout_logits,
                                                               int32_t vocab_size,
                                                               const uint64_t *allowed_bitset,
                                                               int32_t bitset_words);

/* ==================== JUPITER-09: WORLD-MODEL POINTCLOUD SEGMENTATION ==================== */

/* Fast RANSAC ground-plane removal + 3D spatial hash-grid connected-component (DBSCAN-style)
 * clustering for reverse-compiling VGGT / DUSt3R / Genie / LiDAR point clouds into distinct
 * parametric APVM-Lite objects.
 * Writes per-point cluster label (-2 = ground plane, -1 = noise, 0..K-1 = object cluster)
 * and ground plane equation (a, b, c, d) with a*x + b*y + c*z + d = 0.
 * Returns number of object clusters K (>= 0) or negative on error. */
ANGELO_GPUSIM_API int32_t angelo_jupiter_pointcloud_segment(const float *points_xyz,
                                                            int32_t num_points,
                                                            float plane_dist_tol,
                                                            float cluster_eps,
                                                            int32_t min_cluster_pts,
                                                            uint32_t seed,
                                                            int32_t *out_labels,
                                                            float out_ground_plane[4]);

/* ==================== INTERNAL CROSS-TU BACKEND HOOKS ==================== */
#ifdef ANGELO_JUPITER_GEOM_INTERNAL

#  ifdef __APPLE__
int32_t angelo_jupiter_metal_geom_available(void);
int32_t angelo_jupiter_metal_jit_compile_msl(const char *msl_source,
                                             const char *kernel_name,
                                             void **out_pso_opaque);
int32_t angelo_jupiter_metal_jit_eval(void *pso_opaque,
                                      const float *in_xyz,
                                      int32_t nu,
                                      int32_t nv,
                                      float u0,
                                      float u1,
                                      float v0,
                                      float v1,
                                      float *out_xyz);
void angelo_jupiter_metal_jit_release(void *pso_opaque);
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
                                          float *out_final_pos_xyz);
#  endif

#  ifdef ANGELO_GPUSIM_HAS_CUDA
int32_t angelo_jupiter_cuda_geom_available(void);
int32_t angelo_jupiter_cuda_nvrtc_available(void);
int32_t angelo_jupiter_cuda_jit_compile_src(const char *cuda_source,
                                            const char *kernel_name,
                                            void **out_mod_opaque);
int32_t angelo_jupiter_cuda_jit_eval(void *mod_opaque,
                                     const float *in_xyz,
                                     int32_t nu,
                                     int32_t nv,
                                     float u0,
                                     float u1,
                                     float v0,
                                     float v1,
                                     float *out_xyz);
void angelo_jupiter_cuda_jit_release(void *mod_opaque);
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
                                         float *out_final_pos_xyz);
#  endif

#endif /* ANGELO_JUPITER_GEOM_INTERNAL */

#ifdef __cplusplus
}
#endif
