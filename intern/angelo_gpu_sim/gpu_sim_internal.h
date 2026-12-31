/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include "angelo_gpu_sim_api.h"

#ifdef __cplusplus
extern "C" {
#endif

/* Versioned ABI header for dynamically loaded HIP/oneAPI companion plugins. */
#define ANGELO_GPUSIM_VTABLE_ABI_VERSION 3u

/* Internal cross-backend vtable implemented by Metal, CUDA, HIP, and dynamically loaded oneAPI DSOs. */
typedef struct AngeloGpuSimBackendVTable {
  uint32_t abi_version;
  uint32_t struct_size;
  int32_t (*available)(char *name_out, int32_t name_cap, int32_t *max_tpg_out);
  void (*purge_pool)(void);
  void (*pool_stats)(int64_t *bytes_cached, int32_t *buffers_cached);
  int32_t (*smoke)(const AngeloSmokeDesc *desc, float *out_dens, float *out_temp, float *out_max_div);
  int32_t (*liquid)(const AngeloLiquidDesc *desc, float *inout_pos, float *inout_vel,
                    const float *collider_tris, int32_t num_collider_tris, int32_t *out_col_hits);
  int32_t (*erosion)(const AngeloErosionDesc *desc, float *inout_h, float *out_flow,
                     float *out_cliff, float *out_sed);
  int32_t (*proctex)(const AngeloProcTexDesc *desc, float *out_alb, float *out_h,
                     float *out_rgh, float *out_nrm);
  int32_t (*mpm)(const AngeloMpmDesc *desc, float *inout_pos, float *inout_vel,
                 float *out_plastic_strain);
  int32_t (*xpbd_strands)(const AngeloXpbdStrandsDesc *desc, float *inout_pos, float *inout_vel,
                          const float *rest_lens, const float *spheres_xyzd, int32_t num_spheres);
  int32_t (*crowd_rvo)(const AngeloCrowdRvoDesc *desc, float *inout_pos_xy, float *inout_vel_xy,
                       const float *goals_xy, const float *obstacles_xyr, float *out_traj_xy,
                       int32_t *out_min_sep_viol);
  int32_t (*geodesic_voxel)(const AngeloGeodesicVoxelDesc *desc, const uint8_t *solid_mask,
                            const int32_t *bone_seed_voxels, const int32_t *bone_seed_offsets,
                            const float *vert_pos, float *out_weights);
  int32_t (*retopo_smooth)(const AngeloRetopoSmoothDesc *desc, const int32_t *csr_row_ptr,
                           const int32_t *csr_nbrs, const int32_t *color_offsets,
                           const int32_t *color_verts, const float *normals,
                           const uint8_t *fixed_mask, float *inout_orient, float *inout_pos);
  int32_t (*uv_pack)(const AngeloUvPackDesc *desc, const float *uv_tris,
                     const int32_t *island_tri_offsets, const int32_t *island_order,
                     float *out_transforms, float *out_efficiency);
  int32_t (*proc_dag)(const AngeloProcDagOpDesc *desc, const float *in_a, const float *in_b,
                      float *out_buf);
  int32_t (*whitewater)(const AngeloWhitewaterDesc *desc, const float *liq_pos, const float *liq_vel,
                        float *out_ww_pos, float *out_ww_vel, int32_t *out_ww_type,
                        float *out_ww_life, int32_t *out_ww_count);
  int32_t (*pbr_dirty_tiles)(const AngeloPbrDirtyTilesDesc *desc, const int32_t *dirty_tiles,
                             const AngeloPbrLayerDesc *layers, const float *curv_map,
                             const float *ao_map, const float *thick_map,
                             const float *world_up_map, const float *paint_rgba_stack,
                             const float *paint_rmh_stack, float *inout_color_rgb,
                             float *inout_rough, float *inout_metal, float *inout_height,
                             float *inout_normal_rgb);
  int32_t (*snow_tracks)(const AngeloSnowTracksDesc *desc, const int32_t *dirty_tiles,
                         const AngeloSnowStamp *stamps, const float *base_height,
                         float *inout_state_rgba);
} AngeloGpuSimBackendVTable;

/* Runtime dynamic plugin accessors (return NULL if backend not built or driver absent). */
const AngeloGpuSimBackendVTable *angelo_gpu_sim_hip_vtable(void);
const AngeloGpuSimBackendVTable *angelo_gpu_sim_oneapi_vtable(void);

#ifdef __APPLE__
void angelo_gpu_sim_metal_purge_pool(void);
void angelo_gpu_sim_metal_pool_stats(int64_t *bytes_cached, int32_t *buffers_cached);
int32_t angelo_gpu_sim_metal_geodesic_voxel(const AngeloGeodesicVoxelDesc *desc,
                                            const uint8_t *solid_mask,
                                            const int32_t *bone_seed_voxels,
                                            const int32_t *bone_seed_offsets,
                                            const float *vert_pos,
                                            float *out_weights);
int32_t angelo_gpu_sim_metal_retopo_smooth(const AngeloRetopoSmoothDesc *desc,
                                           const int32_t *csr_row_ptr,
                                           const int32_t *csr_nbrs,
                                           const int32_t *color_offsets,
                                           const int32_t *color_verts,
                                           const float *normals,
                                           const uint8_t *fixed_mask,
                                           float *inout_orient,
                                           float *inout_pos);
int32_t angelo_gpu_sim_metal_uv_pack(const AngeloUvPackDesc *desc,
                                     const float *uv_tris,
                                     const int32_t *island_tri_offsets,
                                     const int32_t *island_order,
                                     float *out_transforms,
                                     float *out_efficiency);
int32_t angelo_gpu_sim_metal_proc_dag(const AngeloProcDagOpDesc *desc,
                                      const float *in_a,
                                      const float *in_b,
                                      float *out_buf);
int32_t angelo_gpu_sim_metal_whitewater(const AngeloWhitewaterDesc *desc,
                                        const float *liq_pos,
                                        const float *liq_vel,
                                        float *out_ww_pos,
                                        float *out_ww_vel,
                                        int32_t *out_ww_type,
                                        float *out_ww_life,
                                        int32_t *out_ww_count);
int32_t angelo_gpu_sim_metal_pbr_dirty_tiles(const AngeloPbrDirtyTilesDesc *desc,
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
                                             float *inout_normal_rgb);
int32_t angelo_gpu_sim_metal_snow_tracks(const AngeloSnowTracksDesc *desc,
                                         const int32_t *dirty_tiles,
                                         const AngeloSnowStamp *stamps,
                                         const float *base_height,
                                         float *inout_state_rgba);
#endif

#ifdef ANGELO_GPUSIM_HAS_CUDA
void angelo_gpu_sim_cuda_purge_pool(void);
void angelo_gpu_sim_cuda_pool_stats(int64_t *bytes_cached, int32_t *buffers_cached);
int32_t angelo_gpu_sim_cuda_geodesic_voxel(const AngeloGeodesicVoxelDesc *desc,
                                           const uint8_t *solid_mask,
                                           const int32_t *bone_seed_voxels,
                                           const int32_t *bone_seed_offsets,
                                           const float *vert_pos,
                                           float *out_weights);
int32_t angelo_gpu_sim_cuda_retopo_smooth(const AngeloRetopoSmoothDesc *desc,
                                          const int32_t *csr_row_ptr,
                                          const int32_t *csr_nbrs,
                                          const int32_t *color_offsets,
                                          const int32_t *color_verts,
                                          const float *normals,
                                          const uint8_t *fixed_mask,
                                          float *inout_orient,
                                          float *inout_pos);
int32_t angelo_gpu_sim_cuda_uv_pack(const AngeloUvPackDesc *desc,
                                    const float *uv_tris,
                                    const int32_t *island_tri_offsets,
                                    const int32_t *island_order,
                                    float *out_transforms,
                                    float *out_efficiency);
int32_t angelo_gpu_sim_cuda_proc_dag(const AngeloProcDagOpDesc *desc,
                                     const float *in_a,
                                     const float *in_b,
                                     float *out_buf);
int32_t angelo_gpu_sim_cuda_whitewater(const AngeloWhitewaterDesc *desc,
                                       const float *liq_pos,
                                       const float *liq_vel,
                                       float *out_ww_pos,
                                       float *out_ww_vel,
                                       int32_t *out_ww_type,
                                       float *out_ww_life,
                                       int32_t *out_ww_count);
int32_t angelo_gpu_sim_cuda_pbr_dirty_tiles(const AngeloPbrDirtyTilesDesc *desc,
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
                                            float *inout_normal_rgb);
int32_t angelo_gpu_sim_cuda_snow_tracks(const AngeloSnowTracksDesc *desc,
                                        const int32_t *dirty_tiles,
                                        const AngeloSnowStamp *stamps,
                                        const float *base_height,
                                        float *inout_state_rgba);
#endif

#ifdef __cplusplus
}
#endif
