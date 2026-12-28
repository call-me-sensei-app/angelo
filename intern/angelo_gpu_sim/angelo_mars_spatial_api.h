/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#ifndef ANGELO_GPUSIM_API
#  if defined(_WIN32)
#    define ANGELO_GPUSIM_API __declspec(dllexport)
#  else
#    define ANGELO_GPUSIM_API __attribute__((visibility("default")))
#  endif
#endif

/* ==================== MARS-04 SILICON-ORACLE: SAH-BVH RAY ORACLE ==================== */

enum AngeloMarsClipMaskBits {
  ANGELO_MARS_CLIP_LEFT = 1 << 0,
  ANGELO_MARS_CLIP_RIGHT = 1 << 1,
  ANGELO_MARS_CLIP_BOTTOM = 1 << 2,
  ANGELO_MARS_CLIP_TOP = 1 << 3,
};

/* Build a cache-aligned 8-bin SAH-BVH (leaf size <= 4 triangles, contiguous edge vectors).
 * tri_obj_ids may be NULL (defaults all triangles to object ID 0).
 * Returns opaque handle > 0 on success, or 0 on invalid input / error. */
ANGELO_GPUSIM_API int64_t angelo_mars_bvh_create(const float *verts_xyz,
                                                 int32_t num_verts,
                                                 const int32_t *tris_ijk,
                                                 int32_t num_tris,
                                                 const int32_t *tri_obj_ids);

/* Destroy a BVH handle created by angelo_mars_bvh_create.
 * Returns 0 on success, -1 if handle was invalid or already destroyed. */
ANGELO_GPUSIM_API int32_t angelo_mars_bvh_destroy(int64_t handle);

/* Parallel multi-ray BVH traversal with slab ray-AABB + Moller-Trumbore intersection.
 * Skips triangles where ignore_obj_id >= 0 && tri_obj_id == ignore_obj_id.
 * t_max may be NULL (defaults to 1e30f per ray). Any output buffer may be NULL.
 * Writes -1.0f / -1 / -1 / (0,0,0) on miss.
 * Returns 0 on success, negative error code on invalid handle/args. */
ANGELO_GPUSIM_API int32_t angelo_mars_bvh_ray_batch(int64_t handle,
                                                    const float *origins_xyz,
                                                    const float *dirs_xyz,
                                                    const float *t_max,
                                                    int32_t num_rays,
                                                    int32_t ignore_obj_id,
                                                    float *out_hit_t,
                                                    int32_t *out_hit_tri,
                                                    int32_t *out_hit_obj,
                                                    float *out_hit_normal_xyz);

/* Primary camera frustum visibility & occlusion audit over a grid_w x grid_h ray fan.
 * Distinguishes unoccluded subject hits vs. rays that would hit subject_obj_id if unoccluded,
 * reporting exact visible_pct in [0, 100], top_occluder_obj (-1 if none), and 4-bit L/R/B/T
 * edge_clipped_mask. Returns 0 on success, negative error code on failure. */
ANGELO_GPUSIM_API int32_t angelo_mars_bvh_camera_audit(int64_t handle,
                                                       const float cam_pos[3],
                                                       const float cam_fwd[3],
                                                       const float cam_right[3],
                                                       const float cam_up[3],
                                                       float tan_half_fov_x,
                                                       float tan_half_fov_y,
                                                       int32_t grid_w,
                                                       int32_t grid_h,
                                                       int32_t subject_obj_id,
                                                       float *out_visible_pct,
                                                       int32_t *out_hit_subject,
                                                       int32_t *out_occluded,
                                                       int32_t *out_top_occluder_obj,
                                                       int32_t *out_edge_clipped_mask);

/* Parallel multi-azimuth camera orbit sweep (16x16 rays per candidate angle) finding
 * the smallest angular deviation from base_azimuth_deg achieving maximum unobstructed visibility.
 * Returns 0 on success, negative error code on failure. */
ANGELO_GPUSIM_API int32_t angelo_mars_bvh_auto_frame_sweep(int64_t handle,
                                                           const float subj_min[3],
                                                           const float subj_max[3],
                                                           float radius,
                                                           float lens_mm,
                                                           float sensor_mm,
                                                           int32_t subject_obj_id,
                                                           int32_t num_azimuths,
                                                           float base_azimuth_deg,
                                                           float base_elevation_deg,
                                                           float *out_best_cam_pos,
                                                           float *out_best_offset_deg,
                                                           float *out_best_vis_pct);

/* ==================== MARS-09 SILVA-GPU: SPACE-COLONIZATION ENGINE ==================== */

/* Deterministic Philox-4x32-10 Runions Space-Colonization with phototropism, repulsive
 * obstacle-AABB avoidance (zero nodes inside obstacles), and Murray's law pipe-model radii
 * (r^2.3 = sum(r_child^2.3)).
 * obstacles_minmax6: [num_obstacles * 6] = (min_x, min_y, min_z, max_x, max_y, max_z), may be NULL.
 * out_node_xyz: [max_nodes * 3], out_parent_idx: [max_nodes], out_node_radius: [max_nodes].
 * Returns 0 on success, negative error code on failure. */
ANGELO_GPUSIM_API int32_t angelo_mars_silva_colonize(const float root_pos[3],
                                                     float target_height,
                                                     float crown_radius,
                                                     const float *obstacles_minmax6,
                                                     int32_t num_obstacles,
                                                     const float sun_dir[3],
                                                     float phototropism,
                                                     uint32_t seed,
                                                     int32_t max_nodes,
                                                     float *out_node_xyz,
                                                     int32_t *out_parent_idx,
                                                     float *out_node_radius,
                                                     int32_t *out_num_nodes);

/* ==================== MARS-14 INVERSE-APVM: RANSAC + PCA PRIMITIVE FITTER ==================== */

enum AngeloMarsPrimType {
  ANGELO_MARS_PRIM_MESH_FALLBACK = 0,
  ANGELO_MARS_PRIM_BOX = 1,
  ANGELO_MARS_PRIM_SPHERE = 2,
  ANGELO_MARS_PRIM_CYLINDER = 3,
  ANGELO_MARS_PRIM_CONE = 4,
  ANGELO_MARS_PRIM_TORUS = 5,
};

typedef struct AngeloMarsPrimFit {
  int32_t prim_type; /* AngeloMarsPrimType: 0=MESH_FALLBACK, 1=BOX, 2=SPHERE, 3=CYLINDER, 4=CONE, 5=TORUS */
  float center[3];
  float dims[3];
  float axis[3];
  float major_r;
  float minor_r;
  float r_bottom;
  float r_top;
  float rms_error;
  float max_error;
  float inlier_ratio;
} AngeloMarsPrimFit;

/* Parallel RANSAC + PCA Jacobi eigen-decomposition geometric primitive classifier & fitter.
 * Evaluates BOX, SPHERE (Kasa + Gauss-Newton), CYLINDER, CONE/frustum, and TORUS, selecting
 * the simplest model with rms_error <= tolerance and inlier_ratio >= 0.85 (else MESH_FALLBACK).
 * Returns 0 on success, negative error code on invalid input. */
ANGELO_GPUSIM_API int32_t angelo_mars_ransac_fit_primitive(const float *verts_xyz,
                                                           int32_t num_verts,
                                                           float tolerance,
                                                           uint32_t seed,
                                                           AngeloMarsPrimFit *out_fit);

#ifdef __cplusplus
}
#endif
