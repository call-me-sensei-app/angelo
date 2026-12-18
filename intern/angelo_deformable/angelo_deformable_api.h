/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#if defined(_WIN32)
#  define ANGELO_DEF_API __declspec(dllexport)
#else
#  define ANGELO_DEF_API __attribute__((visibility("default")))
#endif

enum AngeloDefBackend {
  ANGELO_DEF_BACKEND_AUTO = 0,
  ANGELO_DEF_BACKEND_METAL = 1,
  ANGELO_DEF_BACKEND_ACCELERATE = 2,
  ANGELO_DEF_BACKEND_CPU = 3,
  ANGELO_DEF_BACKEND_CUDA = 4,
};

typedef struct AngeloDefBackendInfo {
  int32_t has_metal;
  int32_t has_accelerate;
  int32_t unified_memory;
  int32_t recommended_backend;
  int32_t cpu_cores;
  int32_t gpu_max_threads_per_group;
  char device_name[128];
  int32_t has_cuda;
} AngeloDefBackendInfo;

typedef struct AngeloDefMeshDesc {
  int32_t num_verts;
  const float *pos;           /* [num_verts * 3] */
  const float *mass;          /* [num_verts] */
  const uint8_t *pinned;      /* [num_verts] (0 or 1) */
  const float *pin_targets;   /* [num_verts * 3] */
  const float *stiff_scale;   /* [num_verts] */
  const float *bend_scale;    /* [num_verts] */

  int32_t num_tris;
  const int32_t *tris;        /* [num_tris * 3] */
  const float *tri_dm_inv;    /* [num_tris * 4] row-major (00, 01, 10, 11) */
  const float *tri_area;      /* [num_tris] */

  int32_t num_hinges;
  const int32_t *hinges;      /* [num_hinges * 4] (x0, x1, x2, x3) */
  const float *hinge_rest;    /* [num_hinges] rest dihedral angle (rad) */
  const float *hinge_weight;  /* [num_hinges] geometric bending weight */

  int32_t num_edges;
  const int32_t *edges;       /* [num_edges * 2] */
  const float *edge_rest_len; /* [num_edges] */

  int32_t num_stitches;
  const int32_t *stitches;    /* [num_stitches * 2] */

  int32_t num_tets;
  const int32_t *tets;        /* [num_tets * 4] */
  const float *tet_dm_inv;    /* [num_tets * 9] row-major 3x3 */
  const float *tet_vol;       /* [num_tets] */

  const int32_t *csr_row_ptr; /* [num_verts + 1] */
  const int32_t *csr_nbrs;    /* [csr_row_ptr[num_verts]] (includes self-loop) */
} AngeloDefMeshDesc;

/* Exact 24-tensor upstream 113,574-parameter LearnedOptimizer weights (width = 96). */
typedef struct AngeloDefWeights {
  int32_t width;              /* Must be 96 */
  const float *enc0_w;        /* [96, 9] */
  const float *enc0_b;        /* [96] */
  const float *enc2_w;        /* [96, 96] */
  const float *enc2_b;        /* [96] */
  const float *norm1_w;       /* [96] */
  const float *norm1_b;       /* [96] */
  const float *proj_w;        /* [96, 96] */
  const float *proj_b;        /* [96] */
  const float *norm2_w;       /* [96] */
  const float *norm2_b;       /* [96] */
  const float *mlp0_w;        /* [384, 96] */
  const float *mlp0_b;        /* [384] */
  const float *mlp2_w;        /* [96, 384] */
  const float *mlp2_b;        /* [96] */
  const float *out_norm_w;    /* [96] */
  const float *out_norm_b;    /* [96] */
  const float *dir0_w;        /* [96, 96] */
  const float *dir0_b;        /* [96] */
  const float *dir2_w;        /* [3, 96] */
  const float *dir2_b;        /* [3] */
  const float *scale0_w;      /* [96, 96] */
  const float *scale0_b;      /* [96] */
  const float *scale2_w;      /* [3, 96] */
  const float *scale2_b;      /* [3] */
} AngeloDefWeights;

typedef struct AngeloDefParams {
  float dt;
  int32_t substeps;
  int32_t iterations;
  int32_t init_mode;          /* 0 = INERTIAL, 1 = ADAPTIVE, 2 = GRAVITY */
  int32_t use_neural;         /* 0 = analytical preconditioned, 1 = 113K learned optimizer */
  int32_t soft_attach;        /* 0 = hard pins, 1 = soft spring pins */
  int32_t self_collision;     /* 0/1 */
  int32_t enable_dat;         /* 0/1 */
  int32_t has_floor;          /* 0/1 */
  int32_t joint_body_dat;     /* 0/1 */

  float tri_ke;               /* Membrane shear/stretch stiffness (N/m) */
  float tri_ka;               /* Area preservation stiffness (N/m) */
  float bend_k;               /* Dihedral hinge bending stiffness (N*m) */
  float tet_mu;               /* 3D Lamé mu (Pa) */
  float tet_lam;              /* 3D Lamé lambda (Pa) */
  float stitch_k;             /* Sewing spring stiffness */
  float attach_k;             /* Soft pin stiffness */

  float gravity[3];           /* m/s^2 in Blender Z-up */
  float wind[3];              /* Aerodynamic drag pressure vector */
  float air_damping;          /* Viscous damping rate */

  float body_thickness;       /* Body contact radius (m) */
  float body_stiffness;       /* Body contact penalty stiffness */
  float body_friction;        /* Body Coulomb friction coefficient */
  float self_thickness;       /* Cloth self-contact radius (m) */
  float self_stiffness;       /* Cloth self-contact penalty stiffness */
  float dat_gamma;            /* DAT conservative fraction (default 0.85) */
  float floor_z;              /* Floor height (m) */
  float max_log_scale;        /* Upper clamp on log_scale */

  /* v3.0.0 extensions (zero-initialized defaults preserve legacy behavior). */
  float self_friction;        /* Cloth-to-cloth Coulomb friction coefficient (0.0 = off) */
  float attach_max_force;     /* Per-vertex force cap (N) for soft_attach pins (<= 0 = uncapped) */
  float chebyshev_rho;        /* Chebyshev semi-iterative spectral radius [0..0.94] (0.0 = off) */
  float strain_limit;         /* Optional unilateral tensile stretch cap (> 1.0, e.g. 1.06; <= 0 = off) */
  int32_t enable_crossing_repair; /* 0 = off, 1 = untangle residual non-incident edge-tri crossings */
  int32_t report_crossings;   /* 0 = skip crossing count in step_frame, 1 = report exact crossing_edges */
} AngeloDefParams;

typedef struct AngeloDefStepResult {
  int32_t backend_used;
  float step_ms;
  float physics_ms;
  float nn_ms;
  int32_t dat_truncations;
  int32_t active_vt_pairs;
  int32_t active_ee_pairs;
  float max_stretch;
  float log_scale[3];

  /* v3.0.0 telemetry extensions. */
  float p95_stretch;          /* 95th-percentile edge length / rest length */
  float grab_force_n;         /* Measured pull-back / applied force magnitude on active grab (N) */
  float grab_point[3];        /* Current 3D world position of the active grab handle on cloth */
  int32_t grab_saturated;     /* 1 if active grab reached max_force limit */
  int32_t crossing_edges;     /* Exact non-incident edge-triangle crossing count (or -1 if not computed) */
} AngeloDefStepResult;

typedef struct AngeloDefSession AngeloDefSession;

ANGELO_DEF_API int32_t angelo_def_query_backend(AngeloDefBackendInfo *out_info);

ANGELO_DEF_API AngeloDefSession *angelo_def_create(
    const AngeloDefMeshDesc *mesh,
    const AngeloDefWeights *weights, /* nullable */
    int32_t backend_pref);

ANGELO_DEF_API void angelo_def_destroy(AngeloDefSession *sess);

ANGELO_DEF_API int32_t angelo_def_set_colliders(
    AngeloDefSession *sess,
    const float *verts,
    int32_t num_verts,
    const int32_t *tris,
    int32_t num_tris);

ANGELO_DEF_API int32_t angelo_def_set_pins(
    AngeloDefSession *sess,
    const uint8_t *pinned,
    const float *pin_targets);

ANGELO_DEF_API int32_t angelo_def_set_positions(
    AngeloDefSession *sess,
    const float *pos,
    const float *vel /* nullable */);

ANGELO_DEF_API int32_t angelo_def_get_velocities(
    AngeloDefSession *sess,
    float *out_vel /* [num_verts * 3] */);

ANGELO_DEF_API int32_t angelo_def_update_rest_state(
    AngeloDefSession *sess,
    const float *tri_dm_inv,    /* nullable: [num_tris * 4] */
    const float *tri_area,      /* nullable: [num_tris] */
    const float *hinge_rest,    /* nullable: [num_hinges] */
    const float *hinge_weight,  /* nullable: [num_hinges] */
    const float *edge_rest_len, /* nullable: [num_edges] */
    const uint8_t *torn_faces   /* nullable: [num_tris] */);

/* Optional per-triangle orthotropic + Kawabata-inspired non-linear cloth stiffness & per-stitch controls.
 * tri_ortho:     nullable [num_tris * 4] = (k_weft_u, k_warp_v, k_shear, nonlinear_beta)
 *                Passing NULL while updating stitch_rest/stitch_scale preserves existing orthotropy;
 *                pass NULL for all three pointers with bend_nonlinear <= 0 to revert to isotropic.
 * stitch_rest:   nullable [num_stitches] = target rest distance in meters (0.0 = welded seam)
 * stitch_scale:  nullable [num_stitches] = per-stitch stiffness scale (0.0 = open zipper, 1.0 = active)
 * bend_nonlinear: non-linear bending stiffness gain (>= 0; 0.0 = linear dihedral hinge) */
ANGELO_DEF_API int32_t angelo_def_set_cloth_aniso(
    AngeloDefSession *sess,
    const float *tri_ortho,
    const float *stitch_rest,
    const float *stitch_scale,
    float bend_nonlinear);

/* Update per-vertex physical mass in kg (must be finite and > 0) for live GSM fabric changes. */
ANGELO_DEF_API int32_t angelo_def_set_vertex_mass(
    AngeloDefSession *sess,
    const float *mass /* [num_verts] */);

/* Configure an active force-limited interactive grab handle (count <= 0 clears grab).
 * vert_ids:  [count] vertex indices in [0, num_verts) (clamped to max 256)
 * weights:   nullable [count] positive vertex weights (normalized internally to sum == 1.0)
 * offsets:   nullable [count * 3] local world offsets from cursor target (NULL => 0 pinch)
 * target:    [3] cursor target position in Blender Z-up meters
 * stiffness: pull spring stiffness in N/m (e.g. 1200.0)
 * max_force: hard total grab force limit in Newtons (e.g. 2.0 N; <= 0 disables force cap) */
ANGELO_DEF_API int32_t angelo_def_set_grab(
    AngeloDefSession *sess,
    int32_t count,
    const int32_t *vert_ids,
    const float *weights,
    const float *offsets,
    const float *target,
    float stiffness,
    float max_force);

/* Exact meshlet-accelerated count of live cloth edges intersecting non-incident live triangles.
 * Optionally writes up to max_pairs (edge_idx, tri_idx) crossing pairs into out_pairs. */
ANGELO_DEF_API int32_t angelo_def_count_crossings(
    AngeloDefSession *sess,
    int32_t *out_crossing_edges,
    int32_t *out_pairs,
    int32_t max_pairs);

/* Standalone meshlet-accelerated self-crossing edge counter for arbitrary meshes.
 * Writes up to max_pairs (edge_idx, tri_idx) pairs into out_pairs if non-NULL.
 * Returns number of crossing edges, or -1 on invalid arguments. */
ANGELO_DEF_API int32_t angelo_def_count_mesh_crossings(
    const float *verts,
    int32_t num_verts,
    const int32_t *tris,
    int32_t num_tris,
    int32_t *out_pairs,
    int32_t max_pairs);

/* Local untangling repair pass resolving non-incident cloth edge-triangle crossings while
 * respecting hard pins and body collider clearance. */
ANGELO_DEF_API int32_t angelo_def_repair_crossings(
    AngeloDefSession *sess,
    int32_t max_passes,
    float body_thickness,
    float *out_pos,
    int32_t *out_remaining);

ANGELO_DEF_API int32_t angelo_def_step_frame(
    AngeloDefSession *sess,
    const AngeloDefParams *params,
    float *out_pos, /* [num_verts * 3] */
    AngeloDefStepResult *out_stats);

/* Direct single-step neural forward parity test (Metal GPU vs Accelerate/CPU vs NumPy). */
ANGELO_DEF_API int32_t angelo_def_neural_forward_eval(
    AngeloDefSession *sess,
    const float *grad_cur,
    const float *grad_prev,
    const float *prev_dx,
    const float *log_scale_in,
    float max_log_scale,
    int32_t force_backend,
    float *out_dx,
    float *out_log_scale);

/* Broadphase self-collision pair inspection for GPU/CPU recall verification against oracle. */
ANGELO_DEF_API int32_t angelo_def_detect_pairs_debug(
    AngeloDefSession *sess,
    float query_radius,
    int32_t force_backend,
    int32_t *out_vt_pairs,
    int32_t max_vt_pairs,
    int32_t *out_ee_pairs,
    int32_t max_ee_pairs,
    int32_t *out_counts /* [2]: {vt_count, ee_count} */);

/* Standalone multi-threaded BVH closest-point + angle-weighted pseudo-normal query handle. */
typedef struct AngeloDefBvh AngeloDefBvh;

ANGELO_DEF_API AngeloDefBvh *angelo_def_bvh_create(
    const float *verts,
    int32_t num_verts,
    const int32_t *tris,
    int32_t num_tris);

/* Lightweight BVH without Baerentzen-Aanaes angle-weighted pseudo-normals.
 * Ideal for per-substep layer BVHs where only unsigned closest-point/face-normal is needed. */
ANGELO_DEF_API AngeloDefBvh *angelo_def_bvh_create_geom_only(
    const float *verts,
    int32_t num_verts,
    const int32_t *tris,
    int32_t num_tris);

ANGELO_DEF_API void angelo_def_bvh_destroy(AngeloDefBvh *bvh);

/* Query closest triangle & exact Baerentzen-Aanaes pseudo-normal signed distance for num_points.
 * max_radius <= 0.0f performs an unbounded global query; > 0.0f limits search to max_radius.
 * Any of out_nearest/out_normals/out_signed/out_tri_idx/out_bary may be NULL.
 * Returns 0 on success, -1 on invalid arguments. */
ANGELO_DEF_API int32_t angelo_def_bvh_query(
    const AngeloDefBvh *bvh,
    const float *points,
    int32_t num_points,
    float max_radius,
    float *out_nearest,  /* [num_points * 3] */
    float *out_normals,  /* [num_points * 3] */
    float *out_signed,   /* [num_points] */
    int32_t *out_tri_idx,/* [num_points] (-1 if no hit within max_radius) */
    float *out_bary);    /* [num_points * 3] */

/* Multi-layer coupled XPBD + continuous VT/EE self-collision + DAT solver descriptor. */
typedef struct AngeloDefLayerDesc {
  int32_t layer_order;      /* Lower order = closer to body (higher contact priority) */
  int32_t vert_offset;      /* Offset into concatenated vertex buffer */
  int32_t vert_count;
  int32_t edge_offset;      /* Offset into concatenated stretch edge buffer */
  int32_t edge_count;
  int32_t bend_offset;      /* Offset into concatenated bend pair buffer */
  int32_t bend_count;
  int32_t seam_offset;      /* Offset into concatenated seam pair buffer */
  int32_t seam_count;
  int32_t tri_offset;       /* Offset into concatenated triangle buffer */
  int32_t tri_count;
  float thickness;          /* Fabric thickness (m) */
  float clearance;          /* Hard body clearance (m) */
  float damping;            /* Velocity damping [0..1] */
  float friction_skin;      /* Body contact friction */
  float friction_cloth;     /* Inter-layer friction */
  float area_density;       /* kg/m^2 (mass-weighted inner_yield priority) */
  float stretch_boost;      /* Degree-averaged Jacobi relaxation <= 1.15 */
  float bend_boost;         /* Bend Jacobi relaxation <= 1.15 */
  float seam_alpha;         /* Seam XPBD compliance / dt^2 */
  float bend_alpha;         /* Bend XPBD compliance / dt^2 */
} AngeloDefLayerDesc;

typedef struct AngeloDefMultilayerDesc {
  int32_t num_layers;
  const AngeloDefLayerDesc *layers;

  int32_t total_verts;
  const float *init_pos;        /* [total_verts * 3] */
  const float *inv_mass;        /* [total_verts] */
  const float *pin_weights;     /* [total_verts] fractional pins in [0, 1] */
  const float *pin_targets;     /* [total_verts * 3] (nullable: captured after initial projection) */
  const uint8_t *cloth_mask;    /* [total_verts] (1 = cloth, 0 = rigid island) */

  int32_t total_edges;
  const int32_t *edges;         /* [total_edges * 2] global vertex indices */
  const float *edge_rest_len;   /* [total_edges] */
  const float *edge_alpha;      /* [total_edges] per-edge XPBD alpha/dt^2 (supports anisotropic warp/weft) */

  int32_t total_bends;
  const int32_t *bends;         /* [total_bends * 2] */
  const float *bend_rest_len;   /* [total_bends] */

  int32_t total_seams;
  const int32_t *seams;         /* [total_seams * 2] */
  const float *seam_rest_len;   /* [total_seams] */

  int32_t total_tris;
  const int32_t *tris;          /* [total_tris * 3] global vertex indices */

  const AngeloDefBvh *body_bvh; /* Prebuilt C++ BVH for target body */

  int32_t substeps;
  int32_t xpbd_iters;
  float dt_sub;
  float gravity_z;
  float layer_gap;
  float convergence_eps;
  int32_t enable_self_vt_ee;    /* 1 = continuous VT + EE self-collision */
  int32_t enable_dat;           /* 1 = conservative DAT separating-plane truncation */
  float dat_gamma;              /* default 0.85 */
  int32_t backend_pref;         /* AUTO / METAL / CPU */
} AngeloDefMultilayerDesc;

typedef struct AngeloDefMultilayerResult {
  int32_t backend_used;
  int32_t substeps_run;
  int32_t converged;
  int32_t vt_pairs_resolved;
  int32_t ee_pairs_resolved;
  int32_t dat_truncations;
  float solve_ms;
} AngeloDefMultilayerResult;

ANGELO_DEF_API int32_t angelo_def_multilayer_solve(
    const AngeloDefMultilayerDesc *desc,
    float *out_pos,
    AngeloDefMultilayerResult *out_res);

ANGELO_DEF_API int32_t angelo_def_multilayer_solve_stateful(
    const AngeloDefMultilayerDesc *desc,
    const float *init_vel, /* [total_verts * 3] nullable: initial velocity (m/s) */
    float *out_pos,
    float *out_vel,        /* [total_verts * 3] nullable: final velocity (m/s) */
    AngeloDefMultilayerResult *out_res);

#ifdef __cplusplus
}
#endif
