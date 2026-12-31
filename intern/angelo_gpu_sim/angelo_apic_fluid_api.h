/* SPDX-FileCopyrightText: 2026 espresso-pour-sim contributors (MIT reference math)
 * SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later
 *
 * Angelo v4.1.0 Cross-Platform Sparse 8x8x8-Tiled APIC Liquid (with Coupled MGPCG Pressure +
 * Free-Surface Capillary Surface Tension + Continuous Pour Inflow + Arbitrary Mesh Colliders +
 * Slabbed Marching Cubes) & BFECC/MacCormack Steam/Smoke GPU/CPU Simulation C API.
 *
 * Runs identically across macOS (Metal/CPU), Windows (CUDA/HIP/CPU), and Linux
 * (CUDA/HIP/CPU) with zero external runtime dependencies.
 */

#pragma once

#include "angelo_gpu_sim_api.h"

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Opaque stateful GPU/CPU simulation handles (keep up to 5M particles resident on device). */
typedef struct AngeloApicSim AngeloApicSim;
typedef struct AngeloSteamSim AngeloSteamSim;

enum AngeloApicEmitterMode {
  ANGELO_APIC_EMITTER_BLOCK = 0,
  ANGELO_APIC_EMITTER_POUR_STREAM = 1,
};

enum AngeloSteamAdvectionMode {
  ANGELO_STEAM_ADVECT_SEMI_LAGRANGIAN = 0,
  ANGELO_STEAM_ADVECT_BFECC = 1,
};

enum AngeloApicErrorCode {
  ANGELO_APIC_OK = 0,
  ANGELO_APIC_ERR_INVALID_ARG = -1,
  ANGELO_APIC_ERR_BUFFER_TOO_SMALL = -2,
  ANGELO_APIC_ERR_TILE_OVERFLOW = -3,
  ANGELO_APIC_ERR_DOMAIN_LIMIT = -4,
  ANGELO_APIC_ERR_BACKEND_UNAVAILABLE = -5,
  ANGELO_APIC_ERR_DEVICE_FAIL = -6,
};

enum AngeloApicPressureSolver {
  ANGELO_APIC_PRESSURE_MGPCG = 0,
  ANGELO_APIC_PRESSURE_PCG_RBGS = 1,
  ANGELO_APIC_PRESSURE_RBGS = 2,
};

/* Truthful per-solver APIC & BFECC Steam capability snapshot. */
typedef struct AngeloApicBackendCaps {
  int32_t has_apic_metal;
  int32_t has_apic_cuda;
  int32_t has_apic_hip;
  int32_t has_apic_oneapi;
  int32_t has_steam_metal;
  int32_t has_steam_cuda;
  int32_t has_steam_hip;
  int32_t has_steam_oneapi;
  int32_t recommended_apic_backend;
  int32_t recommended_steam_backend;
  int32_t max_particles;
  int32_t max_tiles;
  int32_t max_grid_axis;
  int32_t tile_size;
  char device_name[128];
  char apic_pressure_solver[32];
} AngeloApicBackendCaps;

/* Configuration for creating a stateful Sparse 8x8x8-Tiled APIC Liquid simulation. */
typedef struct AngeloApicFluidDesc {
  int32_t max_particles;       /* [64, 5000000] particle buffer capacity */
  int32_t max_tiles;           /* [64, 32768] sparse 8x8x8 tile pool capacity (512 cells/tile) */
  int32_t particles_per_cell;  /* [1, 16] default 8 for smooth thin streams */
  int32_t mgpcg_max_iters;     /* [4, 100] default 32 */
  int32_t emitter_mode;        /* AngeloApicEmitterMode */
  int32_t sort_interval;       /* [0, 64] compact/sort cadence (default 18) */
  int32_t retile_interval;     /* [1, 16] sparse tile map refresh cadence (default 3) */
  int32_t seed;                /* deterministic RNG seed */
  float dx;                    /* grid cell spacing in metres [0.0002, 0.25] */
  float rest_density;          /* kg/m^3 (default 1000.0) */
  float surface_tension;       /* N/m (e.g. 0.046 espresso, 0.072 water, 0.0 off) */
  float kinematic_viscosity;   /* m^2/s (e.g. 6e-6 espresso stream, 1e-6 water) */
  float foam_viscosity;        /* m^2/s viscosity inside resting pool/crema cushion */
  float foam_drag_linear;      /* 1/s linear drag inside pool cushion */
  float foam_drag_quad;        /* 1/m quadratic speed drag inside pool cushion */
  float foam_reach_m;          /* m cushion band height above liquid pool */
  float cfl;                   /* CFL multiplier [0.25, 2.5], default 1.4 */
  float capillary_cfl;         /* capillary wave stability multiplier [0.5, 2.0], default 1.3 */
  float volume_correction;     /* mild divergence density-recovery gain [0.0, 0.2], default 0.03 */
  float mist_cull_thresh;      /* stray isolated-droplet c1 threshold [0.0, 0.25], default 0.05 */
  float domain_min[3];         /* world-space domain AABB min (m, Blender Z-up) */
  float domain_max[3];         /* world-space domain AABB max (m, Blender Z-up) */
  float gravity[3];            /* m/s^2 (default {0, 0, -9.81}) */
  float mgpcg_tol;             /* relative residual tolerance (default 1e-4) */
  int32_t reserved[3];
} AngeloApicFluidDesc;

/* Per-frame parameters for advancing AngeloApicSim by one video frame. */
typedef struct AngeloApicFrameParams {
  float frame_dt;              /* frame duration in seconds (e.g. 1/24 or 1001/30000) */
  float sim_time;              /* simulation time at start of frame (s) */
  int32_t max_substeps;        /* hard safety cap per frame [1, 256] (default 128) */
  int32_t emit_active;         /* 1 to emit from pour spout during this frame, 0 to stop */
  float inflow_pos[3];         /* spout center in world metres */
  float inflow_radius_m;       /* spout circular orifice radius (m) */
  float inflow_vel[3];         /* initial spout velocity (m/s) */
  float flow_rate_m3_s;        /* volumetric flow rate (m^3/s, e.g. 3.2e-6 = 3.2 mL/s) */
  float flutter_amp;           /* natural fractional flow-rate flutter [0.0, 0.35] */
  float wander_amp_m;          /* subtle lateral spout stream wander amplitude (m) */
  float container_accel[3];    /* optional moving-container inertial acceleration (m/s^2) */
  float foam_ramp;             /* [0, 1] ramps in foam/crema pool cushion smoothly */
  int32_t reserved[3];
} AngeloApicFrameParams;

/* Telemetry returned after stepping one frame of AngeloApicSim. */
typedef struct AngeloApicFrameStats {
  int32_t backend_used;        /* AngeloGpuSimBackend actually executed */
  int32_t particle_count;      /* current live particle count */
  int32_t active_tiles;        /* currently allocated 8x8x8 sparse tiles */
  int32_t tiles_required;      /* total sparse tiles required by particles+inflow */
  int32_t substeps_run;        /* adaptive substeps executed during this frame */
  int32_t mgpcg_iters_avg;     /* average pressure solver iterations per substep */
  int32_t grid_dims[3];        /* logical grid dimensions (nx, ny, nz) */
  int32_t pool_valid;          /* 1 when settled pool particles establish pool_level_z */
  int32_t converged;           /* 1 when pressure solver met residual tolerance */
  int32_t collider_hits;       /* particle-solid push-out interactions this frame */
  int32_t pressure_solver;     /* AngeloApicPressureSolver actually executed */
  float pool_level_z;          /* estimated free-surface pool height (m) */
  float max_speed_m_s;         /* peak fluid velocity magnitude (m/s) */
  float max_div;               /* peak post-projection divergence (1/s) */
  float sim_ms;                /* elapsed wall time for this frame (ms) */
} AngeloApicFrameStats;

/* Optional revolved/lathe container profile ring (inner radius, outer radius, height Z in m). */
typedef struct AngeloApicLatheRing {
  float r_inner_m;
  float r_outer_m;
  float z_m;
  float _pad;
} AngeloApicLatheRing;

/* Surface mesh extraction options (sparse-tile slabbed Marching Cubes + attribute sampling). */
typedef struct AngeloApicMeshParams {
  float iso_level;             /* Marching Cubes isovalue on smoothed indicator c1 (default 0.5) */
  float pool_level_z;          /* pool surface Z for computing pool/pour vertex weights */
  float stream_slim_radius_m;  /* >0 applies gentle radial clamping on falling stream only */
  float stream_axis_xy[2];     /* XY axis of falling stream for stream_slim_radius_m */
  int32_t smooth_pool_iters;   /* [0, 4] tangential Laplacian smoothing iterations on pool verts */
  int32_t max_verts;           /* caller output buffer capacity (vertices) */
  int32_t max_tris;            /* caller output buffer capacity (triangles) */
} AngeloApicMeshParams;

/* Configuration for stateful BFECC/MacCormack Steam & Smoke GPU/CPU simulation. */
typedef struct AngeloSteamSimDesc {
  int32_t nx;                  /* [8, 192] */
  int32_t ny;                  /* [8, 192] */
  int32_t nz;                  /* [8, 224] */
  int32_t substeps;            /* [1, 12] substeps per frame (default 3) */
  int32_t pressure_iters;      /* [4, 60] Jacobi/RBGS iterations per substep (default 20) */
  int32_t advection_mode;      /* AngeloSteamAdvectionMode (default BFECC=1) */
  int32_t is_fire;             /* 1 for combustion fire/explosion, 0 for steam/smoke */
  int32_t seed;                /* deterministic noise seed */
  float dx;                    /* isotropic voxel size in metres */
  float domain_min[3];         /* world-space domain origin (m) */
  float buoyancy;              /* thermal buoyancy acceleration factor */
  float vorticity;             /* Fedkiw vorticity confinement strength */
  float curl_strength;         /* 2-octave curl-noise turbulence strength */
  float cooling_rate;          /* temperature decay rate (1/s) */
  float density_decay;         /* density dissipation rate (1/s) */
  float fuel_rate;             /* combustion fuel injection rate (when is_fire=1) */
  float ambient_drift[3];      /* subtle room air drift velocity (m/s) */
  int32_t reserved[3];
} AngeloSteamSimDesc;

/* Per-frame injection & liquid-coupling parameters for AngeloSteamSim. */
typedef struct AngeloSteamFrameParams {
  float frame_dt;              /* frame duration (s) */
  float sim_time;              /* current simulation time (s) */
  int32_t emitter_kind;        /* 0=SPHERE, 1=LIQUID_SURFACE_DISK */
  int32_t stream_active;       /* 1 if falling liquid stream entrains downward airflow */
  float emitter_pos[3];        /* sphere center or disk center XY + liquid_level_z */
  float emitter_radius_m;      /* emitter sphere or liquid pool radius (m) */
  float emit_density;          /* injected density strength */
  float emit_temp;             /* injected temperature strength */
  float stream_axis_xy[2];     /* falling liquid stream XY axis (m) */
  float stream_radius_m;       /* entrainment radius around falling stream (m) */
  float stream_drag_vel_z;     /* downward liquid velocity for entrainment (m/s, negative) */
  float liquid_level_z;        /* solid floor height for rising liquid pool (m) */
  int32_t reserved[3];
} AngeloSteamFrameParams;

/* ==================== SPARSE-TILED APIC LIQUID C API ==================== */

ANGELO_GPUSIM_API int32_t angelo_apic_backend_info(AngeloGpuSimBackendInfoV2 *out);

ANGELO_GPUSIM_API int32_t angelo_apic_backend_caps(AngeloApicBackendCaps *out);

ANGELO_GPUSIM_API AngeloApicSim *angelo_apic_create(const AngeloApicFluidDesc *desc,
                                                    int32_t backend);

ANGELO_GPUSIM_API void angelo_apic_destroy(AngeloApicSim *sim);

/* Voxelize arbitrary triangle meshes (num_tris * 9 floats: v0,v1,v2) into the solid SDF field. */
ANGELO_GPUSIM_API int32_t angelo_apic_voxelize_colliders(AngeloApicSim *sim,
                                                         const float *collider_tris,
                                                         int32_t num_collider_tris,
                                                         float wall_thickness_m);

/* Set an analytic revolved container profile (centered at center_xy, floor at rings[0].z_m). */
ANGELO_GPUSIM_API int32_t angelo_apic_set_lathe_container(AngeloApicSim *sim,
                                                          const float center_xy[2],
                                                          const AngeloApicLatheRing *rings,
                                                          int32_t num_rings,
                                                          float floor_z_m);

/* Seed initial particle positions/velocities (e.g. BLOCK drop or checkpoint resume). */
ANGELO_GPUSIM_API int32_t angelo_apic_seed_particles(AngeloApicSim *sim,
                                                     const float *pos_xyz,
                                                     const float *vel_xyz,
                                                     const float *birth_time,
                                                     int32_t count);

/* Advance simulation by one video frame (adaptive substepping + MGPCG + capillary tension). */
ANGELO_GPUSIM_API int32_t angelo_apic_step_frame(AngeloApicSim *sim,
                                                 const AngeloApicFrameParams *params,
                                                 AngeloApicFrameStats *out_stats);

/* Extract watertight surface triangle mesh + vertex attributes (vel, age, pool, pour) from active tiles. */
ANGELO_GPUSIM_API int32_t angelo_apic_extract_surface_mesh(AngeloApicSim *sim,
                                                           const AngeloApicMeshParams *params,
                                                           float *out_verts_xyz,
                                                           int32_t *out_tris_i32,
                                                           float *out_vel_xyz,
                                                           float *out_age,
                                                           float *out_pool,
                                                           float *out_pour,
                                                           int32_t *out_num_verts,
                                                           int32_t *out_num_tris);

/* Read current live particle positions, velocities, and birth times (for point cloud/whitewater/checkpoint). */
ANGELO_GPUSIM_API int32_t angelo_apic_read_particles(AngeloApicSim *sim,
                                                     int32_t max_out,
                                                     float *out_pos_xyz,
                                                     float *out_vel_xyz,
                                                     float *out_age,
                                                     int32_t *out_count);

/* ==================== BFECC / MACCORMACK STEAM & SMOKE C API ==================== */

ANGELO_GPUSIM_API AngeloSteamSim *angelo_steam_create(const AngeloSteamSimDesc *desc,
                                                      int32_t backend);

ANGELO_GPUSIM_API void angelo_steam_destroy(AngeloSteamSim *sim);

/* Upload uint8 solid occupancy mask [nz * ny * nx] (1 = solid wall, 0 = air) from scene colliders. */
ANGELO_GPUSIM_API int32_t angelo_steam_set_solid_mask(AngeloSteamSim *sim,
                                                      const uint8_t *solid_mask,
                                                      int32_t num_cells);

/* Advance one frame on Metal/CUDA/HIP/oneAPI/CPU and copy out [nz * ny * nx] density & temperature. */
ANGELO_GPUSIM_API int32_t angelo_steam_step_frame(AngeloSteamSim *sim,
                                                  const AngeloSteamFrameParams *params,
                                                  float *out_density,
                                                  float *out_temperature,
                                                  float *out_max_div,
                                                  int32_t *out_backend_used);

#ifdef __cplusplus
}
#endif
