/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#if defined(_WIN32)
#  define ANGELO_GPUSIM_API __declspec(dllexport)
#else
#  define ANGELO_GPUSIM_API __attribute__((visibility("default")))
#endif

enum AngeloGpuSimBackend {
  ANGELO_GPUSIM_BACKEND_AUTO = 0,
  ANGELO_GPUSIM_BACKEND_METAL = 1,
  ANGELO_GPUSIM_BACKEND_CUDA = 2,
  ANGELO_GPUSIM_BACKEND_CPU = 3,
};

typedef struct AngeloGpuSimBackendInfo {
  int32_t has_metal;
  int32_t has_cuda;
  int32_t recommended_backend;
  int32_t cpu_cores;
  int32_t max_threads_per_group;
  char device_name[128];
} AngeloGpuSimBackendInfo;

typedef struct AngeloSmokeDesc {
  int32_t grid_res;       /* N in [4, 128] */
  int32_t frames;         /* [1, 240] */
  int32_t is_fire;        /* 0 or 1 */
  int32_t jacobi_iters_a; /* pressure projection pre-advect (default 10) */
  int32_t jacobi_iters_b; /* pressure projection post-advect (default 8) */
  float domain_size_m;
  float dt;
  float buoyancy;
  float vorticity;
  float cooling_rate;
  float fuel_rate;
  float emitter_pos[3];
  float emitter_radius;
} AngeloSmokeDesc;

typedef struct AngeloLiquidDesc {
  int32_t particle_count; /* [1, 131072] */
  int32_t frames;         /* [1, 240] */
  int32_t substeps;       /* [1, 16] */
  int32_t pbf_iters;      /* [1, 8] */
  float dt;
  float h;                /* smoothing radius */
  float rest_density;
  float mass;
  float viscosity;
  float domain_min[3];
  float domain_max[3];
  float margin[3];
} AngeloLiquidDesc;

typedef struct AngeloErosionDesc {
  int32_t grid_res;        /* N in [4, 1024] */
  int32_t hydraulic_steps; /* [0, 500] */
  int32_t thermal_steps;   /* [0, 500] */
  float cell_m;
  float dt;
  float rain_rate;
  float evaporation;
  float talus_angle_deg;
  float ks;
  float kd;
  float kc;
} AngeloErosionDesc;

typedef struct AngeloProcTexDesc {
  int32_t pattern_id;  /* 0=BRICK_MORTAR, 1=FABRIC_WEAVE, 2=WOOD_GRAIN, 3=HEX_SCALES, 4=COBBLESTONE, 5=PERLIN_ROCK */
  int32_t resolution;  /* [16, 2048] */
  int32_t seed;
  int32_t voronoi_count;
  float scale;
  float detail;
  const float *voronoi_pts; /* [voronoi_count * 2], optional unless pattern_id == 4 */
} AngeloProcTexDesc;

typedef struct AngeloMpmDesc {
  int32_t particle_count; /* [1, 131072] */
  int32_t grid_res;       /* [8, 96] */
  int32_t frames;         /* [1, 240] */
  int32_t substeps;       /* [1, 32] */
  int32_t material_id;    /* 0=SNOW, 1=WET_SAND, 2=MUD, 3=VISCOUS, 4=ELASTIC */
  float dt;
  float domain_min[3];
  float domain_size_m;
  float youngs_modulus;
  float poissons_ratio;
  float hardening;
  float friction_angle_deg;
  float yield_stress;
  float gravity[3];
} AngeloMpmDesc;

typedef struct AngeloXpbdStrandsDesc {
  int32_t num_strands;
  int32_t pts_per_strand; /* [2, 128] */
  int32_t frames;
  int32_t substeps;
  int32_t iters;
  float dt;
  float compliance_stretch;
  float compliance_bend;
  float damping;
  float gravity[3];
  float wind[3];
  float floor_z;
} AngeloXpbdStrandsDesc;

typedef struct AngeloCrowdRvoDesc {
  int32_t agent_count;    /* [1, 65536] */
  int32_t obstacle_count; /* [0, 4096] */
  int32_t frames;         /* [1, 600] */
  float dt;
  float radius;
  float max_speed;
  float neighbor_dist;
  float time_horizon;
} AngeloCrowdRvoDesc;

typedef struct AngeloGeodesicVoxelDesc {
  int32_t grid_res;   /* [4, 128] */
  int32_t num_bones;  /* [1, 256] */
  int32_t num_verts;  /* [1, 1000000] */
  int32_t num_seeds;  /* length of bone_seed_voxels */
  float falloff;
  float domain_min[3];
  float voxel_size;
} AngeloGeodesicVoxelDesc;

/* Query hardware backend capabilities. */
ANGELO_GPUSIM_API void angelo_gpu_sim_backend_info(AngeloGpuSimBackendInfo *out);

/* Returns actual backend used (>0) on success, or negative error code on failure. */
ANGELO_GPUSIM_API int32_t angelo_gpu_sim_smoke_run(const AngeloSmokeDesc *desc,
                                                   float *out_dens,
                                                   float *out_temp,
                                                   float *out_max_div,
                                                   int32_t backend);

ANGELO_GPUSIM_API int32_t angelo_gpu_sim_liquid_run(const AngeloLiquidDesc *desc,
                                                    float *inout_pos,
                                                    float *inout_vel,
                                                    const float *collider_tris,
                                                    int32_t num_collider_tris,
                                                    int32_t *out_col_hits,
                                                    int32_t backend);

ANGELO_GPUSIM_API int32_t angelo_gpu_sim_erosion_run(const AngeloErosionDesc *desc,
                                                     float *inout_h,
                                                     float *out_flow,
                                                     float *out_cliff,
                                                     float *out_sed,
                                                     int32_t backend);

ANGELO_GPUSIM_API int32_t angelo_gpu_sim_proc_texture(const AngeloProcTexDesc *desc,
                                                      float *out_alb,
                                                      float *out_h,
                                                      float *out_rgh,
                                                      float *out_nrm,
                                                      int32_t backend);

/* MLS-MPM continuum solver (Snow, Wet Sand, Mud, Viscous, Elastic-Plastic). */
ANGELO_GPUSIM_API int32_t angelo_gpu_sim_mpm_run(const AngeloMpmDesc *desc,
                                                 float *inout_pos,
                                                 float *inout_vel,
                                                 float *out_plastic_strain,
                                                 int32_t backend);

/* Parallel XPBD hair/cable/cloth strand stepper with root pinning & floor/sphere collision. */
ANGELO_GPUSIM_API int32_t angelo_gpu_sim_xpbd_strands_run(const AngeloXpbdStrandsDesc *desc,
                                                          float *inout_pos,
                                                          float *inout_vel,
                                                          const float *rest_lens,
                                                          const float *spheres_xyzd,
                                                          int32_t num_spheres,
                                                          int32_t backend);

/* Reciprocal Velocity Obstacle (RVO2) crowd trajectory simulator.
 * out_traj (optional): [frames * agent_count * 2] XY positions per frame. */
ANGELO_GPUSIM_API int32_t angelo_gpu_sim_crowd_rvo_run(const AngeloCrowdRvoDesc *desc,
                                                       float *inout_pos_xy,
                                                       float *inout_vel_xy,
                                                       const float *goals_xy,
                                                       const float *obstacles_xyr,
                                                       float *out_traj_xy,
                                                       int32_t *out_min_sep_viol,
                                                       int32_t backend);

/* Native C++17 26-connected multi-source Geodesic Voxel Dijkstra skin binder. */
ANGELO_GPUSIM_API int32_t angelo_gpu_sim_geodesic_voxel_run(const AngeloGeodesicVoxelDesc *desc,
                                                            const uint8_t *solid_mask,
                                                            const int32_t *bone_seed_voxels,
                                                            const int32_t *bone_seed_offsets,
                                                            const float *vert_pos,
                                                            float *out_weights,
                                                            int32_t backend);

#ifdef __cplusplus
}
#endif
