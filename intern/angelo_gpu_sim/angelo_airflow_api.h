/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later
 *
 * Angelo v4.1.0 Cross-Platform Native Two-Way Coupled Airflow Solver C API.
 *
 * Runs identically across macOS (Apple Metal GPU + multi-threaded C++17 CPU),
 * Windows (NVIDIA CUDA / AMD HIP + CPU), and Linux (NVIDIA CUDA / AMD HIP + CPU)
 * with zero external runtime dependencies or solver daemons.
 *
 * Design highlights:
 *  - Conservative two-way thin-sheet (cloth) and slender-rod (hair) momentum exchange:
 *    semi-implicit tangential drag impulse + sheet-permeability normal pressure jump
 *    (equal-and-opposite reaction onto Eulerian velocity cells and structural vertices).
 *  - Closed-mesh, cone, disk, and slot nozzle emitters with WORLD/LOCAL velocity space,
 *    transform-following rotation, emitter velocity inheritance, and deterministic
 *    multi-nozzle weight normalization.
 *  - Closed-solid interior voxel masking with moving-wall velocity enforcement.
 *  - Atomic trial snapshot/restore so coupled IPC structural retries never leak partial
 *    or non-converged air states.
 *  - Native bidirectional RK2 streamline tracing and collider-sliding tracer advection
 *    for Blender 5.3 Flow View (GUI overlay + headless-verifiable geometry export).
 */

#pragma once

#include "angelo_gpu_sim_api.h"

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define ANGELO_AIRFLOW_ABI_VERSION 1u

typedef struct AngeloAirflowSim AngeloAirflowSim;

enum AngeloAirflowErrorCode {
  ANGELO_AIRFLOW_OK = 0,
  ANGELO_AIRFLOW_ERR_INVALID_ARG = -1,
  ANGELO_AIRFLOW_ERR_BUFFER_TOO_SMALL = -2,
  ANGELO_AIRFLOW_ERR_DOMAIN_LIMIT = -3,
  ANGELO_AIRFLOW_ERR_BACKEND_UNAVAILABLE = -4,
  ANGELO_AIRFLOW_ERR_DEVICE_FAIL = -5,
  ANGELO_AIRFLOW_ERR_NONFINITE = -6,
  ANGELO_AIRFLOW_ERR_NO_SNAPSHOT = -7,
};

enum AngeloAirflowNozzleShape {
  ANGELO_AIRFLOW_NOZZLE_CONE = 0,
  ANGELO_AIRFLOW_NOZZLE_DISK = 1,
  ANGELO_AIRFLOW_NOZZLE_SLOT = 2,
  ANGELO_AIRFLOW_NOZZLE_MESH = 3,
};

enum AngeloAirflowVelocitySpace {
  ANGELO_AIRFLOW_SPACE_WORLD = 0,
  ANGELO_AIRFLOW_SPACE_LOCAL = 1,
};

/* Truthful per-backend airflow capability snapshot. */
typedef struct AngeloAirflowBackendCaps {
  uint32_t struct_size;
  uint32_t abi_version;
  int32_t has_metal;
  int32_t has_cuda;
  int32_t has_hip;
  int32_t has_oneapi;
  int32_t recommended_backend;
  int32_t max_grid_axis;
  int32_t max_total_cells;
  int32_t supports_two_way;
  char device_name[128];
} AngeloAirflowBackendCaps;

/* Creation descriptor for a stateful coupled airflow domain. */
typedef struct AngeloAirflowDesc {
  uint32_t struct_size;
  uint32_t abi_version;
  int32_t nx;                   /* [8, 160] */
  int32_t ny;                   /* [8, 160] */
  int32_t nz;                   /* [8, 160] */
  int32_t substeps;             /* [1, 64] substeps per frame (default 2; CFL auto-raises up to 128) */
  int32_t pressure_iters;       /* [8, 120] RBGS/PCG pressure sweeps per substep (default 32) */
  int32_t use_bfecc;            /* 1 = RK2 + bounded BFECC velocity advection, 0 = RK2 only */
  int32_t two_way;              /* 1 = air pushes cloth/hair AND cloth/hair push air; 0 = one-way */
  int32_t seed;                 /* deterministic RNG/curl seed */
  float dx;                     /* isotropic cell size in metres [0.002, 0.5] */
  float domain_min[3];          /* world-space domain AABB min (m, Blender Z-up) */
  float air_density;            /* kg/m^3 (default 1.225 at 15C sea level) */
  float ambient_wind[3];        /* far-field wind velocity (m/s) */
  float vorticity;              /* Fedkiw vorticity confinement strength [0, 3.0] */
  float viscosity;              /* kinematic air viscosity m^2/s (default 1.5e-5) */
  float cloth_permeability;     /* [0, 1]: 0 = impermeable sheet, 1 = fully porous mesh */
  float cloth_drag_coeff;       /* dimensionless tangential+form drag coeff [0.1, 4.0] (default 1.2) */
  float hair_drag_coeff;        /* dimensionless cylinder drag coeff [0.2, 4.0] (default 1.1) */
  float hair_sheltering;        /* [0, 1] dense-strand aerodynamic sheltering strength (default 0.45) */
  float max_accel_mps2;         /* safety clamp on output structural pull m/s^2 (default 250.0) */
  float cfl_target;             /* CFL stability factor [0.25, 1.5] (default 0.75) */
  int32_t reserved[4];
} AngeloAirflowDesc;

/* Per-frame nozzle emitter specification (static or animated transform). */
typedef struct AngeloAirflowNozzle {
  int32_t shape;                /* AngeloAirflowNozzleShape */
  int32_t mesh_slot;            /* registered mesh nozzle index when shape==MESH, else -1 */
  int32_t velocity_space;       /* AngeloAirflowVelocitySpace */
  int32_t active;               /* 1 = active this frame, 0 = gated off */
  float xform_row_major[12];    /* object->world 3x4 row-major matrix */
  float linear_vel_mps[3];      /* emitter world velocity when inherit_motion==1 */
  float velocity_mps[3];        /* jet velocity vector in WORLD or LOCAL axes */
  float radius_m;               /* aperture radius (CONE/DISK) or half-width (SLOT) */
  float length_m;               /* nozzle throw/throat length (CONE/SLOT) */
  float slot_height_m;          /* slot half-height (SLOT only) */
  float spread_rad;             /* cone half-angle in radians (CONE only) */
  float strength;               /* coupling relaxation gain [0.0, 1.0] (0.0 disables emission) */
  float falloff;                /* radial edge softness [0.0, 1.0] (default 0.25) */
  int32_t inherit_motion;       /* 1 = add linear_vel_mps to jet velocity */
  float swirl_rad_s;            /* optional tangential swirl rate rad/s around local +Z (CONE/DISK) */
  int32_t reserved;             /* ABI padding (preserves 124-byte AngeloAirflowNozzle size) */
} AngeloAirflowNozzle;

/* Per-frame stepping & structural coupling parameters. */
typedef struct AngeloAirflowStepParams {
  uint32_t struct_size;
  float frame_dt;               /* duration of step in seconds (e.g. 1/24) */
  float sim_time;               /* simulation clock at start of step (s) */
  float ambient_wind[3];        /* optional per-frame wind override (m/s) */
  int32_t use_wind_override;    /* 1 = use params->ambient_wind, 0 = desc->ambient_wind */
  float air_density_override;   /* > 0 overrides desc->air_density for recipe modulation */
  float vorticity_override;     /* >= 0 overrides desc->vorticity for recipe modulation */
  int32_t two_way_override;     /* -1 = desc default, 0 = off, 1 = on */
  int32_t reserved[4];
} AngeloAirflowStepParams;

/* Telemetry returned after each coupled airflow step. */
typedef struct AngeloAirflowStats {
  uint32_t struct_size;
  int32_t backend_used;         /* ANGELO_GPUSIM_BACKEND_* actually executed */
  int32_t active_cells;         /* non-solid fluid cells */
  int32_t solid_cells;          /* solid collider masked cells */
  int32_t nozzle_cells;         /* cells energized by active nozzles */
  int32_t coupled_cloth_cells;  /* cells interacting with cloth triangles */
  int32_t coupled_strand_cells; /* cells interacting with hair segments */
  int32_t substeps_run;         /* substeps executed */
  int32_t converged;            /* 1 if pressure residual <= tol and all values finite */
  float max_speed_mps;          /* peak air speed across fluid cells (m/s) */
  float mean_speed_mps;         /* mean air speed across active fluid cells (m/s) */
  float max_div;                /* peak post-projection divergence (1/s) */
  float pressure_residual;      /* normalized L2/Linf pressure solve residual */
  float impulse_balance_rel;    /* |J_fluid + J_free + J_pin| / max(|J_total|, |J_fluid|, 1e-12) */
  float momentum_fluid_delta[3];  /* net momentum impulse delivered to open air cells (N*s) */
  float momentum_struct_delta[3]; /* net momentum impulse delivered to free cloth+hair vertices (N*s) */
  float sim_ms;                 /* wall-clock elapsed time (ms) */
} AngeloAirflowStats;

/* ==================== AIRFLOW C API ==================== */

ANGELO_GPUSIM_API int32_t angelo_airflow_backend_caps(AngeloAirflowBackendCaps *out);

ANGELO_GPUSIM_API AngeloAirflowSim *angelo_airflow_create(const AngeloAirflowDesc *desc,
                                                          int32_t backend);

ANGELO_GPUSIM_API void angelo_airflow_destroy(AngeloAirflowSim *sim);

/* Voxelize arbitrary static/animated collider triangles (num_tris * 9 floats: v0,v1,v2)
 * with optional per-triangle linear velocity (num_tris * 3 floats, or NULL for static). */
ANGELO_GPUSIM_API int32_t angelo_airflow_set_solid_mesh(AngeloAirflowSim *sim,
                                                        const float *collider_tris_xyz,
                                                        const float *collider_vel_xyz,
                                                        int32_t num_tris,
                                                        float wall_thickness_m);

/* Register/update a closed positive-volume mesh nozzle geometry in slot [0, 15] (local space). */
ANGELO_GPUSIM_API int32_t angelo_airflow_set_nozzle_mesh(AngeloAirflowSim *sim,
                                                         int32_t slot,
                                                         const float *tris_xyz,
                                                         int32_t num_tris);

/* Atomic trial checkpointing for coupled structural solver retries. */
ANGELO_GPUSIM_API int32_t angelo_airflow_snapshot(AngeloAirflowSim *sim);
ANGELO_GPUSIM_API int32_t angelo_airflow_restore(AngeloAirflowSim *sim);

/* Advance airflow by one coupled step and compute conservative aerodynamic coupling outputs:
 *  - cloth_pos_xyz, cloth_vel_xyz: [num_cloth_verts * 3] (world m, m/s)
 *  - cloth_tris: [num_cloth_tris * 3] int32 vertex indices
 *  - cloth_vert_mass: [num_cloth_verts] lumped vertex mass (kg); <=0 treated as kinematic/pinned
 *  - strand_pos_xyz, strand_vel_xyz: [num_strand_pts * 3] (world m, m/s)
 *  - strand_segs: [num_strand_segs * 2] int32 point index pairs
 *  - strand_diam_m: [num_strand_pts] fibre diameter (m), or NULL -> 74e-6 m
 *  - strand_vert_mass: [num_strand_pts] lumped node mass (kg); <=0 treated as pinned
 *  - out_cloth_pull_mps2: [num_cloth_verts * 3] output acceleration for cloth_motion.pull (m/s^2)
 *  - out_strand_pull_mps2: [num_strand_pts * 3] conservative acceleration for hair_motion.pull (m/s^2)
 *  - out_strand_breeze_mps: [num_strand_pts * 3] sampled local air velocity for hair_motion.breeze (m/s)
 */
ANGELO_GPUSIM_API int32_t angelo_airflow_step_coupled(
    AngeloAirflowSim *sim,
    const AngeloAirflowStepParams *params,
    const AngeloAirflowNozzle *nozzles,
    int32_t num_nozzles,
    const float *cloth_pos_xyz,
    const float *cloth_vel_xyz,
    const int32_t *cloth_tris,
    const float *cloth_vert_mass,
    int32_t num_cloth_verts,
    int32_t num_cloth_tris,
    const float *strand_pos_xyz,
    const float *strand_vel_xyz,
    const int32_t *strand_segs,
    const float *strand_diam_m,
    const float *strand_vert_mass,
    int32_t num_strand_pts,
    int32_t num_strand_segs,
    float *out_cloth_pull_mps2,
    float *out_strand_pull_mps2,
    float *out_strand_breeze_mps,
    AngeloAirflowStats *out_stats);

/* Read back full grid velocity [nx*ny*nz*3], pressure [nx*ny*nz], and solid mask [nx*ny*nz]
 * (any pointer may be NULL if not needed). */
ANGELO_GPUSIM_API int32_t angelo_airflow_read_field(AngeloAirflowSim *sim,
                                                    float *out_vel_xyz,
                                                    float *out_pressure,
                                                    uint8_t *out_solid_mask);

/* Trilinearly sample velocity [count*3] and pressure [count] at arbitrary world points. */
ANGELO_GPUSIM_API int32_t angelo_airflow_sample_points(AngeloAirflowSim *sim,
                                                       const float *pts_xyz,
                                                       int32_t count,
                                                       float *out_vel_xyz,
                                                       float *out_pressure);

/* Integrate bidirectional RK2 streamlines from seed points through the current field.
 * Outputs packed points [num_seeds * max_steps * 3], speeds [num_seeds * max_steps],
 * and per-seed valid point counts [num_seeds]. */
ANGELO_GPUSIM_API int32_t angelo_airflow_trace_streamlines(AngeloAirflowSim *sim,
                                                           const float *seeds_xyz,
                                                           int32_t num_seeds,
                                                           int32_t max_steps,
                                                           float step_m,
                                                           float *out_pts_xyz,
                                                           float *out_speeds_mps,
                                                           int32_t *out_counts);

/* Advect passive Flow View tracers by dt using RK2 with solid-cell push-out (no penetration). */
ANGELO_GPUSIM_API int32_t angelo_airflow_advect_tracers(AngeloAirflowSim *sim,
                                                        float *inout_pts_xyz,
                                                        float *out_speeds_mps,
                                                        int32_t num_tracers,
                                                        float dt);

#ifdef __cplusplus
}
#endif
