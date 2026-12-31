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
  ANGELO_GPUSIM_BACKEND_HIP = 4,
  ANGELO_GPUSIM_BACKEND_ONEAPI = 5,
};

typedef struct AngeloGpuSimBackendInfo {
  int32_t has_metal;
  int32_t has_cuda;
  int32_t recommended_backend;
  int32_t cpu_cores;
  int32_t max_threads_per_group;
  char device_name[128];
} AngeloGpuSimBackendInfo;

/* Extended v3.1.0 capability & memory-pool telemetry (strictly additive to BackendInfo). */
typedef struct AngeloGpuSimBackendInfoV2 {
  int32_t has_metal;
  int32_t has_cuda;
  int32_t has_hip;
  int32_t has_oneapi;
  int32_t recommended_backend;
  int32_t cpu_cores;
  int32_t max_threads_per_group;
  int64_t pool_bytes_cached;
  int32_t pool_buffers_cached;
  char device_name[128];
} AngeloGpuSimBackendInfoV2;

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

/* Native C++17 / GPU 26-connected multi-source Geodesic Voxel skin binder. */
ANGELO_GPUSIM_API int32_t angelo_gpu_sim_geodesic_voxel_run(const AngeloGeodesicVoxelDesc *desc,
                                                            const uint8_t *solid_mask,
                                                            const int32_t *bone_seed_voxels,
                                                            const int32_t *bone_seed_offsets,
                                                            const float *vert_pos,
                                                            float *out_weights,
                                                            int32_t backend);

/* ==================== v3.1.0 NATIVE C++ / GPU EXTENSIONS ==================== */

typedef struct AngeloVoxelizeGeodesicDesc {
  int32_t grid_res;        /* [8, 128] */
  int32_t num_mesh_verts;
  int32_t num_mesh_tris;
  int32_t num_bones;       /* [1, 256] */
  int32_t num_eval_verts;  /* [1, 2000000] */
  int32_t bind_mode;       /* 0 = GEODESIC_VOXEL, 1 = HYBRID_HEAT */
  float falloff;           /* [0.5, 8.0] */
  float heat_blend;        /* [0.0, 1.0] used when bind_mode == 1 */
  float domain_min[3];
  float voxel_size;
} AngeloVoxelizeGeodesicDesc;

typedef struct AngeloRetopoSmoothDesc {
  int32_t num_verts;
  int32_t num_colors;
  int32_t iterations;
  int32_t mode;            /* 0 = ORIENTATION_4ROSY, 1 = POSITION_EXTRINSIC */
  float scale;             /* target quad edge length (used in mode == 1) */
  float inv_scale;
  float damping;           /* [0.1, 1.0] */
} AngeloRetopoSmoothDesc;

typedef struct AngeloUvPackDesc {
  int32_t num_islands;
  int32_t total_tris;
  int32_t grid_res;        /* occupancy bitmap resolution [64, 1024] */
  int32_t rotation_steps;  /* e.g. 1, 2, 4, 8, 16 */
  float margin;            /* normalized [0, 0.1] */
  int32_t allow_rotate;    /* 0 or 1 */
} AngeloUvPackDesc;

enum AngeloProcDagOpKind {
  ANGELO_PROCDAG_NOISE = 0,
  ANGELO_PROCDAG_VORONOI = 1,
  ANGELO_PROCDAG_WARP = 2,
  ANGELO_PROCDAG_SLOPE_BLUR = 3,
  ANGELO_PROCDAG_LEVELS = 4,
  ANGELO_PROCDAG_HISTOGRAM_SCAN = 5,
  ANGELO_PROCDAG_BLEND = 6,
  ANGELO_PROCDAG_HEIGHT_TO_NORMAL = 7,
  ANGELO_PROCDAG_HEIGHT_TO_AO = 8,
};

typedef struct AngeloProcDagOpDesc {
  int32_t op_kind;         /* AngeloProcDagOpKind */
  int32_t resolution;      /* [16, 4096] */
  int32_t seed;
  int32_t octaves;
  int32_t blend_mode;      /* 0=MIX, 1=ADD, 2=MULTIPLY, 3=SCREEN, 4=MAX, 5=MIN, 6=OVERLAY */
  float scale;
  float param0;            /* intensity / persistence / in_low / position / strength */
  float param1;            /* lacunarity / in_high / contrast / radius */
  float param2;            /* gamma / factor / samples */
  float param3;            /* out_low / jitter */
  float param4;            /* out_high */
} AngeloProcDagOpDesc;

/* Query extended v3.1.0 hardware backend capabilities (including HIP, oneAPI & pool bytes). */
ANGELO_GPUSIM_API void angelo_gpu_sim_backend_info_v2(AngeloGpuSimBackendInfoV2 *out);

/* Immediately free idle pooled GPU scratch buffers across active backends. */
ANGELO_GPUSIM_API void angelo_gpu_sim_purge_pool(void);

/* End-to-end native interior voxelization + barrier-checked bone seeding + GPU/CPU geodesic binding. */
ANGELO_GPUSIM_API int32_t angelo_gpu_sim_voxelize_and_geodesic_run(
    const AngeloVoxelizeGeodesicDesc *desc,
    const float *mesh_verts,
    const int32_t *mesh_tris,
    const float *bone_heads,
    const float *bone_tails,
    const float *eval_verts,
    float *out_weights,
    int32_t *out_solid_count,
    int32_t backend);

/* Multi-source weighted surface mesh Dijkstra / Voronoi labeling (cloth geodesic weights). */
ANGELO_GPUSIM_API int32_t angelo_gpu_sim_mesh_geodesic_voronoi(
    int32_t num_verts,
    const int32_t *csr_row_ptr,
    const int32_t *csr_nbrs,
    const float *csr_weights,
    int32_t num_seeds,
    const int32_t *seed_verts,
    const int32_t *seed_labels,
    int32_t *out_labels,
    float *out_dists,
    int32_t backend);

/* Graph-colored 4-RoSy orientation & extrinsic position smoothing for quad retopology. */
ANGELO_GPUSIM_API int32_t angelo_gpu_sim_retopo_smooth_run(
    const AngeloRetopoSmoothDesc *desc,
    const int32_t *csr_row_ptr,
    const int32_t *csr_nbrs,
    const int32_t *color_offsets,
    const int32_t *color_verts,
    const float *normals,
    const uint8_t *fixed_mask,
    float *inout_orient,
    float *inout_pos,
    int32_t backend);

/* Bit-packed occupancy-grid multi-angle UV island packer.
 * out_transforms: [num_islands * 4] = (tx, ty, angle_rad, scale) per island. */
ANGELO_GPUSIM_API int32_t angelo_gpu_sim_uv_pack_run(
    const AngeloUvPackDesc *desc,
    const float *uv_tris,
    const int32_t *island_tri_offsets,
    const int32_t *island_order,
    float *out_transforms,
    float *out_efficiency,
    int32_t backend);

/* Native GPU / multi-core CPU procedural texture composable DAG node evaluator.
 * out_buf: [res*res] scalar for most ops, [res*res*3] for HEIGHT_TO_NORMAL. */
ANGELO_GPUSIM_API int32_t angelo_gpu_sim_proc_dag_op(
    const AngeloProcDagOpDesc *desc,
    const float *in_a,
    const float *in_b,
    float *out_buf,
    int32_t backend);

/* ==================== v4.0.0 NATIVE C++ / GPU EXTENSIONS ==================== */

typedef struct AngeloWhitewaterDesc {
  int32_t num_liquid;          /* [1, 131072] */
  int32_t max_whitewater;      /* [16, 131072] */
  int32_t advect_steps;        /* [1, 16] */
  float h;                     /* smoothing radius */
  float dt;                    /* step duration (s) */
  float trapped_air_thresh;    /* relative velocity diff threshold */
  float wave_crest_thresh;     /* upward crest curvature threshold */
  float kinetic_thresh;        /* speed^2 kinetic threshold */
  float foam_buoyancy;         /* bubble rise / foam lift */
  float drag;                  /* spray/foam drag */
  float domain_min[3];
  float domain_max[3];
} AngeloWhitewaterDesc;

enum AngeloPbrMaskKind {
  ANGELO_PBR_MASK_NONE = 0,
  ANGELO_PBR_MASK_CURVATURE = 1,
  ANGELO_PBR_MASK_AO = 2,
  ANGELO_PBR_MASK_THICKNESS = 3,
  ANGELO_PBR_MASK_WORLD_UP = 4,
  ANGELO_PBR_MASK_DRIP = 5,
};

enum AngeloPbrBlendMode {
  ANGELO_PBR_BLEND_MIX = 0,
  ANGELO_PBR_BLEND_MULTIPLY = 1,
  ANGELO_PBR_BLEND_ADD = 2,
  ANGELO_PBR_BLEND_SCREEN = 3,
  ANGELO_PBR_BLEND_OVERLAY = 4,
  ANGELO_PBR_BLEND_HEIGHT = 5,
};

typedef struct AngeloPbrLayerDesc {
  int32_t blend_mode;          /* AngeloPbrBlendMode */
  int32_t mask_kind;           /* AngeloPbrMaskKind */
  int32_t mask_invert;         /* 0 or 1 */
  int32_t has_paint_rgba;      /* 0 or 1 */
  int32_t has_paint_rmh;       /* 0 or 1 */
  int32_t paint_slot;          /* index into paint_rgba_stack / paint_rmh_stack */
  float opacity;               /* [0, 1] */
  float mask_threshold;        /* [0, 1] */
  float mask_contrast;         /* [0.05, 8.0] */
  float base_rgb[3];
  float roughness;
  float metallic;
  float height_val;            /* [0, 1] */
  float height_blend_contrast; /* [0.01, 1.0] */
} AngeloPbrLayerDesc;

typedef struct AngeloPbrDirtyTilesDesc {
  int32_t resolution;          /* [64, 4096] */
  int32_t tile_size;           /* typically 128 */
  int32_t num_dirty_tiles;     /* [1, 1024] */
  int32_t num_layers;          /* [1, 32] */
  int32_t num_paint_slots;     /* [0, 16] */
  float base_rgb[3];
  float base_rough;
  float base_metal;
  float base_height;
  float normal_strength;       /* height-to-normal Sobel scale */
} AngeloPbrDirtyTilesDesc;

/* Secondary liquid whitewater solver (Foam=0, Spray=1, Bubbles=2) from PBF liquid particles.
 * out_ww_pos: [max_whitewater * 3], out_ww_vel: [max_whitewater * 3],
 * out_ww_type: [max_whitewater] (0=FOAM, 1=SPRAY, 2=BUBBLE), out_ww_life: [max_whitewater]. */
ANGELO_GPUSIM_API int32_t angelo_gpu_sim_whitewater_run(
    const AngeloWhitewaterDesc *desc,
    const float *liq_pos,
    const float *liq_vel,
    float *out_ww_pos,
    float *out_ww_vel,
    int32_t *out_ww_type,
    float *out_ww_life,
    int32_t *out_ww_count,
    int32_t backend);

/* 128x128 dirty-tile PBR layer stack compositor + Reoriented Normal Mapping (RNM).
 * Only recomposites pixels inside dirty_tiles[num_dirty_tiles * 2] = (tile_x, tile_y).
 * Output buffers are full-frame [res*res*3] RGB/Normal and [res*res] R/M/H updated in-place. */
ANGELO_GPUSIM_API int32_t angelo_gpu_sim_pbr_dirty_tiles(
    const AngeloPbrDirtyTilesDesc *desc,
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
    float *inout_normal_rgb,
    int32_t backend);

/* ==================== v4.0.0 PAINTERLY BRUSH ENGINE ABI ==================== */

#define ANGELO_PBR_BRUSH_ABI_VERSION 2

enum AngeloPbrDualMode {
  ANGELO_PBR_DUAL_MULTIPLY = 0,
  ANGELO_PBR_DUAL_DARKEN = 1,
  ANGELO_PBR_DUAL_OVERLAY = 2,
  ANGELO_PBR_DUAL_COLOR_BURN = 3,
  ANGELO_PBR_DUAL_LINEAR_BURN = 4,
  ANGELO_PBR_DUAL_HARD_MIX = 5,
};

enum AngeloPbrResolveTarget {
  ANGELO_PBR_TARGET_CHANNELS = 0,
  ANGELO_PBR_TARGET_MASK = 1,
  ANGELO_PBR_TARGET_ERASE = 2,
};

typedef struct AngeloPbrBrushTip {
  uint32_t struct_size;        /* sizeof(AngeloPbrBrushTip) */
  int32_t analytic;            /* 1 = round tip from dab.hardness; texels unused */
  int32_t num_mips;            /* [1, 12] */
  int32_t _pad;
  int32_t mip_w[12];
  int32_t mip_h[12];
  int64_t mip_offset[12];      /* element offsets into texels */
  int64_t texels_count;        /* total uint16 elements in texels */
  const uint16_t *texels;      /* unorm16 coverage, row 0 = top, all mips */
} AngeloPbrBrushTip;

typedef struct AngeloPbrBrushDab {
  float center[3];             /* SURFACE: object space. TEXEL: (x, y, 0), texel centres at i + 0.5 */
  float inv_u[3];              /* q.x = dot(p - center, inv_u) */
  float inv_v[3];              /* q.y = dot(p - center, inv_v) */
  float normal[3];             /* SURFACE: unit normal of splat plane */
  float inv_depth;             /* SURFACE: 1 / half-thickness */
  float flow;
  float opacity;
  float hardness;
  float color[3];              /* display-encoded RGB after colour dynamics */
  float rmh[3];                /* roughness, metallic, height */
  float lo[3];                 /* TEXEL: texel box; SURFACE: object-space AABB min */
  float hi[3];                 /* TEXEL: texel box; SURFACE: object-space AABB max */
  int16_t tip;
  int16_t mip;
  int32_t udim;
  uint32_t seq;                /* global dab order */
  uint32_t flags;              /* bit0 = dual-brush dab (writes S only) */
  uint32_t struct_size;        /* sizeof(AngeloPbrBrushDab) */
} AngeloPbrBrushDab;

typedef struct AngeloPbrStrokeTile {
  int32_t udim;
  int32_t tx;
  int32_t ty;
  uint32_t struct_size;        /* sizeof(AngeloPbrStrokeTile) */
  float *planes;               /* packed [m, Cp(3), Qp(3), (Op), (S)] each ts*ts */
  const float *position;       /* SURFACE: [ts*ts*3] object space */
  const int8_t *normal;        /* SURFACE: [ts*ts*3] snorm8 */
  const uint8_t *coverage;     /* [ts*ts] 0/255; NULL = all covered */
  float aabb_lo[3];
  float aabb_hi[3];
} AngeloPbrStrokeTile;

typedef struct AngeloPbrBrushBatchDesc {
  uint32_t struct_size;
  uint32_t abi_version;
  int32_t footprint;           /* 0 = TEXEL, 1 = SURFACE */
  int32_t resolution;          /* [64, 8192] */
  int32_t tile_size;           /* 128 */
  int32_t num_tiles;           /* [1, 4096] */
  int32_t num_dabs;            /* [1, 65536] */
  int32_t num_tips;            /* [1, 8] */
  int32_t plane_flags;         /* bit0 = Op plane, bit1 = S plane */
  int32_t channels;            /* bit0 = colour, bit1 = RMH */
  float noise_amount;
  float noise_cell;
  uint32_t noise_seed;
  float cos_min;
  int32_t reserved[6];
} AngeloPbrBrushBatchDesc;

typedef struct AngeloPbrStrokeResolveDesc {
  uint32_t struct_size;
  uint32_t abi_version;
  int32_t resolution;
  int32_t tile_size;
  int32_t num_tiles;
  int32_t plane_flags;         /* bit0 = Op plane, bit1 = S plane */
  int32_t target;              /* AngeloPbrResolveTarget */
  int32_t dual_enabled;
  int32_t dual_mode;           /* AngeloPbrDualMode */
  int32_t wet_enabled;
  int32_t wet_radius;          /* [1, 32] */
  float wet_strength;          /* [0, 1] */
  float wet_darken;            /* [0, 1] */
  float wet_ridge;             /* [0, 1] */
  float constant_opacity;      /* used when Op plane is absent */
  float mask_value;            /* target mask value when target == MASK */
  int32_t dither_8bit;         /* 1 = deterministic hash dither on commit */
  uint32_t dither_seed;
  int32_t channels;            /* bit0 = colour, bit1 = RMH (0 treated as 3) */
  int32_t reserved[3];
} AngeloPbrStrokeResolveDesc;

/* Deterministic tile-binned parallel CPU dab rasterizer into sparse 128x128 stroke tiles. */
ANGELO_GPUSIM_API int32_t angelo_gpu_sim_pbr_brush_dabs(
    const AngeloPbrBrushBatchDesc *desc,
    const AngeloPbrBrushTip *tips,
    const AngeloPbrBrushDab *dabs,
    AngeloPbrStrokeTile *tiles,
    uint8_t *out_tile_changed,
    int32_t backend);

/* Resolve stroke tiles (Dual Brush + halo-aware Wet Edges + premultiplied Opacity -> layer tiles).
 * neighbors: [num_tiles * 8] indices (-1 if absent) in order: NW, N, NE, W, E, SW, S, SE.
 * layer_rgba_in/out, layer_rmh_in/out: per-tile pointers to [ts*ts*4] float32 buffers. */
ANGELO_GPUSIM_API int32_t angelo_gpu_sim_pbr_stroke_resolve(
    const AngeloPbrStrokeResolveDesc *desc,
    const AngeloPbrStrokeTile *tiles,
    const int32_t *neighbors,
    const float *const *layer_rgba_in,
    const float *const *layer_rmh_in,
    float *const *layer_rgba_out,
    float *const *layer_rmh_out,
    int32_t backend);

/* ==================== v4.1.0 SNOW TRACKS HEIGHTFIELD ABI ==================== */

typedef struct AngeloSnowStamp {
  float start_xyz[3];   /* Blender Z-up world start position (m) */
  float radius;         /* >0 sphere/wheel radius (m), -1 right boot, -2 left boot */
  float end_xyz[3];     /* Blender Z-up world end position (m) */
  float yaw_rad;        /* Boot yaw heading (rad) or wheel steering angle */
  float pressure;       /* Bekker pressure-sinkage multiplier (default 1.0) */
  float _pad[3];
} AngeloSnowStamp;

typedef struct AngeloSnowTracksDesc {
  int32_t res;              /* Square heightfield resolution (64..2048) */
  int32_t tile_size;        /* Dirty-region tile size (default 32) */
  int32_t num_dirty_tiles;  /* 0 = full grid; >0 = sparse tile_xy pairs */
  int32_t num_stamps;       /* 0..64 stamps to press this step */
  int32_t slump_steps;      /* 0..8 angle-of-repose slumping iterations */
  float area_center_xy[2];  /* World XY center of snow field (m) */
  float area_size_m;        /* World XY span of snow field (m) */
  float wind_xy[2];         /* Normalized wind direction XY */
  float refill_amount;      /* 0..1 snowfall / wind-sheltered refill step */
  float snow_wetness;       /* 0..1 ambient snow wetness */
  float repose_scale;       /* 0.5..2.0 angle-of-repose scale (default 1.0) */
  int32_t reserved[3];
} AngeloSnowTracksDesc;

/* Cross-platform dirty-tile snow heightfield deformation, angle-of-repose slumping & refill.
 * inout_state_rgba: [res * res * 4] float32 (heightDelta, compaction, loose, wetness).
 * base_height: optional [res * res] float32 untouched snow surface height (NULL = 0.0).
 * dirty_tiles: optional [num_dirty_tiles * 2] int32 (tx, ty) tile coordinates. */
ANGELO_GPUSIM_API int32_t angelo_gpu_sim_snow_tracks_run(
    const AngeloSnowTracksDesc *desc,
    const int32_t *dirty_tiles,
    const AngeloSnowStamp *stamps,
    const float *base_height,
    float *inout_state_rgba,
    int32_t backend);

#ifdef __cplusplus
}
#endif
