/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later
 *
 * Angelo v4.0.0 Experimental Jupitershot Render Silicon API (C++17 / Metal / CUDA):
 * - JUPITER-01 PHOTON-ADJOINT: O(1)-memory path-replay reverse-mode differentiable PBR renderer
 * - JUPITER-02 NEURAL-RADIANCE-CACHE: Online multiresolution hash-grid MLP + ReSTIR resampling
 * - JUPITER-03 GAUSSIAN-HYBRID-PROXY: Relightable 2D/3D surfels, hierarchical LOD, & ray-surfel render
 */

#pragma once

#include "angelo_gpu_sim_api.h"

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* ==================== JUPITER-01: PHOTON-ADJOINT DIFFERENTIABLE PBR ==================== */

/* Scene material/lighting parameter vector (16 floats, flat & differentiable):
 *  [0..2]  albedo RGB           in [0.01, 0.99]
 *  [3]     roughness            in [0.04, 0.99]
 *  [4]     metallic             in [0.00, 1.00]
 *  [5..7]  key_light_dir (xyz)  normalized inside kernel
 *  [8..10] key_light_rgb        non-negative radiance
 *  [11..13] env_rgb             ambient/sky hemisphere radiance
 *  [14]    exposure             scalar multiplier (> 0)
 *  [15]    specular_ior_level   in [0.0, 1.0] (0.5 => F0=0.04)
 */
#define ANGELO_JUPITER_ADJOINT_PARAM_COUNT 16

/* Evaluate forward physically-based Cook-Torrance GGX + Oren-Nayar/Lambertian shading with
 * optional path-replay 1-bounce hemisphere GI + soft ambient-occlusion modulation on a
 * pre-rasterized G-buffer (world pos, world normal, view dir, mask) and compute exact
 * reverse-mode adjoint gradients d(MSE)/d(params[0..15]) in O(1) extra memory.
 *
 * Inputs:
 *   gbuf_pos_xyz  [num_pixels * 3]
 *   gbuf_nrm_xyz  [num_pixels * 3] (unit normals)
 *   gbuf_view_xyz [num_pixels * 3] (unit vector from surface toward camera)
 *   gbuf_mask     [num_pixels]     (0 = background, >0 = active surface)
 *   target_rgb    [num_pixels * 3] (linear RGB reference; may be NULL if only forward render wanted)
 *   params        [16]
 *   spp           >= 1 (1 = analytic direct+env; >1 = deterministic Philox multi-sample path-replay)
 *   seed          PRNG seed for path-replay
 *   backend       0=AUTO, 1=METAL, 2=CUDA, 3=CPU
 * Outputs:
 *   out_rendered_rgb [num_pixels * 3] (may be NULL)
 *   out_loss         scalar mean-squared error over active pixels (may be NULL)
 *   out_grads        [16] exact reverse-mode gradient of loss wrt params (may be NULL)
 * Returns backend ID used (METAL=1, CUDA=2, CPU=3) or negative on error. */
ANGELO_GPUSIM_API int32_t angelo_jupiter_photon_adjoint_eval(const float *gbuf_pos_xyz,
                                                             const float *gbuf_nrm_xyz,
                                                             const float *gbuf_view_xyz,
                                                             const float *gbuf_mask,
                                                             const float *target_rgb,
                                                             int32_t num_pixels,
                                                             const float params[16],
                                                             int32_t spp,
                                                             uint32_t seed,
                                                             float *out_rendered_rgb,
                                                             float *out_loss,
                                                             float out_grads[16],
                                                             int32_t backend);

/* Multi-step native Adam optimization loop (runs directly in C++/GPU avoiding Python round-trips).
 * Updates inout_params[16] in place with box constraints and writes final loss & steps run.
 * Returns backend ID used or negative on error. */
ANGELO_GPUSIM_API int32_t angelo_jupiter_photon_adjoint_optimize(const float *gbuf_pos_xyz,
                                                                 const float *gbuf_nrm_xyz,
                                                                 const float *gbuf_view_xyz,
                                                                 const float *gbuf_mask,
                                                                 const float *target_rgb,
                                                                 int32_t num_pixels,
                                                                 float inout_params[16],
                                                                 const int32_t optimize_mask[16],
                                                                 int32_t steps,
                                                                 float learning_rate,
                                                                 int32_t spp,
                                                                 uint32_t seed,
                                                                 float *out_initial_loss,
                                                                 float *out_final_loss,
                                                                 float *out_rendered_rgb,
                                                                 int32_t backend);

/* ==================== JUPITER-02: NEURAL RADIANCE CACHE + RESTIR ==================== */

/* Create persistent multiresolution hash-grid (L levels, F=2 features/level) + tiny fused MLP
 * (2 hidden layers of hidden_dim in {16, 32}) radiance cache handle.
 * Returns opaque handle > 0 on success, <= 0 on error. */
ANGELO_GPUSIM_API int64_t angelo_jupiter_nrc_create(const float bmin[3],
                                                    const float bmax[3],
                                                    int32_t num_levels,
                                                    int32_t hashmap_size_log2,
                                                    int32_t hidden_dim,
                                                    uint32_t seed);

ANGELO_GPUSIM_API int32_t angelo_jupiter_nrc_destroy(int64_t handle);
ANGELO_GPUSIM_API int32_t angelo_jupiter_nrc_reset(int64_t handle, uint32_t seed);

/* Online SGD/Adam training step from sparse training rays (pos, dir, normal -> target RGB).
 * Returns backend ID used or negative on error. */
ANGELO_GPUSIM_API int32_t angelo_jupiter_nrc_train_batch(int64_t handle,
                                                         const float *pos_xyz,
                                                         const float *dir_xyz,
                                                         const float *nrm_xyz,
                                                         const float *target_rgb,
                                                         int32_t num_samples,
                                                         float learning_rate,
                                                         float *out_loss,
                                                         int32_t backend);

/* High-throughput batched radiance cache inference (pos, dir, normal -> predicted RGB).
 * Dispatches to Metal / CUDA when num_queries >= 4096 (or explicitly requested), else C++17 parallel.
 * Returns backend ID used or negative on error. */
ANGELO_GPUSIM_API int32_t angelo_jupiter_nrc_query_batch(int64_t handle,
                                                         const float *pos_xyz,
                                                         const float *dir_xyz,
                                                         const float *nrm_xyz,
                                                         int32_t num_queries,
                                                         float *out_rgb,
                                                         int32_t backend);

/* Spatial ReSTIR reservoir resampling pass over a width x height G-buffer + candidate radiance.
 * Reuses neighboring pixel light samples weighted by normal/depth similarity & luminance target PDF.
 * Returns backend ID used or negative on error. */
ANGELO_GPUSIM_API int32_t angelo_jupiter_restir_spatial_reuse(const float *pos_xyz,
                                                              const float *nrm_xyz,
                                                              const float *cand_rgb,
                                                              const float *cand_weight,
                                                              int32_t width,
                                                              int32_t height,
                                                              int32_t radius,
                                                              int32_t num_neighbors,
                                                              uint32_t seed,
                                                              float *out_rgb,
                                                              float *out_weight,
                                                              int32_t backend);

/* ==================== JUPITER-03: GAUSSIAN HYBRID PROXY (RELIGHTABLE SURFELS) ==================== */

/* Relightable 2D/3D Gaussian Surfel (16 floats = 64 bytes, cache-line aligned):
 *   pos[3], normal[3], scale[2], albedo[3], roughness, metallic, opacity, area, pad */
typedef struct AngeloJupiterSurfel {
  float pos[3];
  float normal[3];
  float scale[2];
  float albedo[3];
  float roughness;
  float metallic;
  float opacity;
  float area;
  float pad;
} AngeloJupiterSurfel;

/* Compile triangle mesh into area-proportional oriented relightable 2D/3D Gaussian surfels.
 * Returns number of surfels written (>= 0) or negative on error. */
ANGELO_GPUSIM_API int32_t angelo_jupiter_mesh_to_surfels(const float *verts_xyz,
                                                         int32_t num_verts,
                                                         const int32_t *tris_ijk,
                                                         int32_t num_tris,
                                                         const float albedo[3],
                                                         float roughness,
                                                         float metallic,
                                                         int32_t target_surfels,
                                                         uint32_t seed,
                                                         AngeloJupiterSurfel *out_surfels,
                                                         int32_t max_surfels);

/* Hierarchical spatial LOD cut: merges spatially coherent surfels with similar normals into
 * energy-conserving parent surfels down to target_budget (or screen-space error threshold).
 * Returns output surfel count (>= 0) or negative on error. */
ANGELO_GPUSIM_API int32_t angelo_jupiter_splat_lod_cut(const AngeloJupiterSurfel *in_surfels,
                                                       int32_t num_in,
                                                       const float cam_pos[3],
                                                       float pixel_error_threshold,
                                                       int32_t target_budget,
                                                       AngeloJupiterSurfel *out_surfels,
                                                       int32_t max_out);

/* Render relightable Gaussian surfels under live camera + key light + environment lighting
 * with front-to-back alpha compositing + depth output (Metal / CUDA / C++17 parallel).
 * Returns backend ID used or negative on error. */
ANGELO_GPUSIM_API int32_t angelo_jupiter_splat_render(const AngeloJupiterSurfel *surfels,
                                                      int32_t num_surfels,
                                                      const float cam_pos[3],
                                                      const float cam_fwd[3],
                                                      const float cam_right[3],
                                                      const float cam_up[3],
                                                      float tan_half_fov_x,
                                                      float tan_half_fov_y,
                                                      const float light_dir[3],
                                                      const float light_rgb[3],
                                                      const float env_rgb[3],
                                                      int32_t width,
                                                      int32_t height,
                                                      float *out_rgb,
                                                      float *out_depth,
                                                      int32_t backend);

/* Bidirectional bridge: splat oriented surfels into a smooth signed-distance field (TSDF)
 * ready for watertight Marching Cubes reconstruction via angelo_mars_marching_cubes.
 * Returns backend ID used or negative on error. */
ANGELO_GPUSIM_API int32_t angelo_jupiter_surfels_to_sdf(const AngeloJupiterSurfel *surfels,
                                                        int32_t num_surfels,
                                                        const float bmin[3],
                                                        const float bmax[3],
                                                        int32_t nx,
                                                        int32_t ny,
                                                        int32_t nz,
                                                        float *out_field,
                                                        int32_t backend);

/* ==================== INTERNAL CROSS-TU BACKEND HOOKS ==================== */
#ifdef ANGELO_JUPITER_RENDER_INTERNAL

#  ifdef __APPLE__
int32_t angelo_jupiter_metal_render_available(void);
int32_t angelo_jupiter_metal_photon_adjoint_eval(const float *gbuf_pos_xyz,
                                                 const float *gbuf_nrm_xyz,
                                                 const float *gbuf_view_xyz,
                                                 const float *gbuf_mask,
                                                 const float *target_rgb,
                                                 int32_t num_pixels,
                                                 const float params[16],
                                                 float *out_rendered_rgb,
                                                 float *out_loss,
                                                 float out_grads[16]);
int32_t angelo_jupiter_metal_nrc_query(const float *hash_table,
                                       int32_t num_levels,
                                       int32_t hashmap_size,
                                       const float bmin[3],
                                       const float inv_extent[3],
                                       const float *w0,
                                       const float *b0,
                                       const float *w1,
                                       const float *b1,
                                       const float *w2,
                                       const float *b2,
                                       int32_t hidden_dim,
                                       const float *pos_xyz,
                                       const float *dir_xyz,
                                       const float *nrm_xyz,
                                       int32_t num_queries,
                                       float *out_rgb);
int32_t angelo_jupiter_metal_splat_render(const AngeloJupiterSurfel *surfels,
                                          int32_t num_surfels,
                                          const float cam_pos[3],
                                          const float cam_fwd[3],
                                          const float cam_right[3],
                                          const float cam_up[3],
                                          float tan_half_fov_x,
                                          float tan_half_fov_y,
                                          const float light_dir[3],
                                          const float light_rgb[3],
                                          const float env_rgb[3],
                                          int32_t width,
                                          int32_t height,
                                          float *out_rgb,
                                          float *out_depth);
#  endif

#  ifdef ANGELO_GPUSIM_HAS_CUDA
int32_t angelo_jupiter_cuda_render_available(void);
int32_t angelo_jupiter_cuda_photon_adjoint_eval(const float *gbuf_pos_xyz,
                                                const float *gbuf_nrm_xyz,
                                                const float *gbuf_view_xyz,
                                                const float *gbuf_mask,
                                                const float *target_rgb,
                                                int32_t num_pixels,
                                                const float params[16],
                                                float *out_rendered_rgb,
                                                float *out_loss,
                                                float out_grads[16]);
int32_t angelo_jupiter_cuda_nrc_query(const float *hash_table,
                                      int32_t num_levels,
                                      int32_t hashmap_size,
                                      const float bmin[3],
                                      const float inv_extent[3],
                                      const float *w0,
                                      const float *b0,
                                      const float *w1,
                                      const float *b1,
                                      const float *w2,
                                      const float *b2,
                                      int32_t hidden_dim,
                                      const float *pos_xyz,
                                      const float *dir_xyz,
                                      const float *nrm_xyz,
                                      int32_t num_queries,
                                      float *out_rgb);
int32_t angelo_jupiter_cuda_splat_render(const AngeloJupiterSurfel *surfels,
                                         int32_t num_surfels,
                                         const float cam_pos[3],
                                         const float cam_fwd[3],
                                         const float cam_right[3],
                                         const float cam_up[3],
                                         float tan_half_fov_x,
                                         float tan_half_fov_y,
                                         const float light_dir[3],
                                         const float light_rgb[3],
                                         const float env_rgb[3],
                                         int32_t width,
                                         int32_t height,
                                         float *out_rgb,
                                         float *out_depth);
#  endif

#endif /* ANGELO_JUPITER_RENDER_INTERNAL */

#ifdef __cplusplus
}
#endif
