/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#if defined(_WIN32)
#  if defined(ANGELO_JOLT_EXPORTS)
#    define ANGELO_JOLT_API __declspec(dllexport)
#  else
#    define ANGELO_JOLT_API __declspec(dllimport)
#  endif
#else
#  define ANGELO_JOLT_API __attribute__((visibility("default")))
#endif

#define ANGELO_JOLT_ABI_VERSION 2

enum AngeloJoltMotionType {
  ANGELO_JOLT_MOTION_STATIC = 0,
  ANGELO_JOLT_MOTION_KINEMATIC = 1,
  ANGELO_JOLT_MOTION_DYNAMIC = 2,
};

enum AngeloJoltShapeType {
  ANGELO_JOLT_SHAPE_BOX = 0,
  ANGELO_JOLT_SHAPE_SPHERE = 1,
  ANGELO_JOLT_SHAPE_CAPSULE = 2,
  ANGELO_JOLT_SHAPE_CYLINDER = 3,
  ANGELO_JOLT_SHAPE_CONE = 4,
  ANGELO_JOLT_SHAPE_CONVEX_HULL = 5,
  ANGELO_JOLT_SHAPE_STATIC_MESH = 6,
  ANGELO_JOLT_SHAPE_COMPOUND = 7,
};

enum AngeloJoltConstraintType {
  ANGELO_JOLT_CON_FIXED = 0,
  ANGELO_JOLT_CON_POINT = 1,
  ANGELO_JOLT_CON_HINGE = 2,
  ANGELO_JOLT_CON_SLIDER = 3,
  ANGELO_JOLT_CON_PISTON = 4,
  ANGELO_JOLT_CON_GENERIC = 5,
  ANGELO_JOLT_CON_GENERIC_SPRING = 6,
  ANGELO_JOLT_CON_MOTOR = 7,
};

/* Allowed DOF bitmask for AngeloJoltBodyDesc::allowed_dofs (0 => All 6 DOFs). */
enum AngeloJoltAllowedDofs {
  ANGELO_JOLT_DOF_ALL = 0x3Fu,
  ANGELO_JOLT_DOF_TX = 1u << 0,
  ANGELO_JOLT_DOF_TY = 1u << 1,
  ANGELO_JOLT_DOF_TZ = 1u << 2,
  ANGELO_JOLT_DOF_RX = 1u << 3,
  ANGELO_JOLT_DOF_RY = 1u << 4,
  ANGELO_JOLT_DOF_RZ = 1u << 5,
};

/* Optional progress/cancel callback: return non-zero to cancel stepping cleanly. */
typedef int32_t (*AngeloJoltProgressFn)(int32_t frame, int32_t total_frames, void *user_data);

typedef struct AngeloJoltBackendInfo {
  int32_t available;
  int32_t abi_version;
  int32_t version_major;
  int32_t version_minor;
  int32_t version_patch;
  int32_t double_precision;
  int32_t deterministic;
  int32_t cpu_threads;
  int32_t max_bodies_supported;
  int32_t world_desc_size;
  int32_t body_desc_size;
  int32_t constraint_desc_size;
  int32_t step_stats_size;
  char config_string[256];
} AngeloJoltBackendInfo;

typedef struct AngeloJoltWorldDesc {
  float gravity[3];
  int32_t max_bodies;
  int32_t max_body_pairs;
  int32_t max_contact_constraints;
  int32_t num_velocity_steps;
  int32_t num_position_steps;
  int32_t num_threads; /* <= 0 means auto */
  int32_t allow_sleeping;
  float baumgarte;
  float speculative_contact_distance;
  float min_velocity_for_restitution;
  float sleep_velocity_threshold; /* <= 0 uses Jolt default */
} AngeloJoltWorldDesc;

typedef struct AngeloJoltBodyDesc {
  int32_t shape_id;
  int32_t motion_type; /* AngeloJoltMotionType */
  int32_t use_ccd;     /* 0 = Discrete, 1 = LinearCast */
  int32_t start_asleep;
  int32_t allow_sleeping;
  uint32_t collision_mask; /* 20-bit Blender rigidbody collision mask (0 = collides with nothing) */
  uint32_t allowed_dofs;   /* 0 => all 6 DOFs; else AngeloJoltAllowedDofs bitmask */
  double pos[3];           /* World position (Blender object origin) */
  float rot_wxyz[4];       /* World quaternion in Blender (W, X, Y, Z) order */
  float lin_vel[3];
  float ang_vel[3];
  float mass;              /* kg; ignored for static/kinematic */
  float friction;
  float restitution;
  float linear_damping;
  float angular_damping;
  float gravity_factor;
} AngeloJoltBodyDesc;

typedef struct AngeloJoltConstraintDesc {
  int32_t type; /* AngeloJoltConstraintType */
  int32_t body1_idx;
  int32_t body2_idx;
  int32_t disable_collisions;
  int32_t is_bond; /* 1 for bonded fracture glue constraint */
  int32_t auto_detect_point;
  double pivot[3];  /* World-space constraint pivot */
  float axis_x[3];  /* World-space constraint local X axis */
  float axis_y[3];  /* World-space constraint local Y axis */
  float axis_z[3];  /* World-space constraint local Z axis */
  /* Per-axis limits: [TX, TY, TZ, RX, RY, RZ].
   * mode: 0 = FREE, 1 = LOCKED, 2 = LIMITED. */
  int32_t limit_mode[6];
  float limit_min[6];
  float limit_max[6];
  /* Spring settings for GENERIC_SPRING (stiffness N/m or Nm/rad, damping coeff). */
  int32_t spring_enabled[6];
  float spring_stiffness[6];
  float spring_damping[6];
  /* Motor settings for MOTOR/HINGE/SLIDER/PISTON (max_impulse in N*s / N*m*s per substep; 0 = 0 force). */
  int32_t motor_lin_enabled;
  int32_t motor_ang_enabled;
  float motor_lin_target_vel;
  float motor_ang_target_vel;
  float motor_lin_max_impulse;
  float motor_ang_max_impulse;
  /* Breaking thresholds (<= 0 disables that criterion). */
  float breaking_impulse_ns;
  float breaking_force_n;
  float breaking_torque_nm;
} AngeloJoltConstraintDesc;

typedef struct AngeloJoltStepStats {
  int32_t frames_completed;
  int32_t total_substeps;
  int32_t active_bodies_final;
  int32_t sleeping_bodies_final;
  int32_t broken_constraints_total;
  int32_t broken_bonds_total;
  int32_t intact_bonds_final;
  int32_t first_break_frame;
  int32_t last_break_frame;
  int32_t settled_frame;
  int32_t contact_events_total;
  float max_linear_speed;
  float max_contact_impulse;
  float solve_ms;
  int32_t error_code;
  int32_t failed_frame;
  int32_t failed_substep;
  int32_t max_body_pairs;
  int32_t max_contact_constraints;
  int32_t cancelled;
} AngeloJoltStepStats;

/* AngeloJoltWorld* is internally multi-threaded during angelo_jolt_step_frames and serialized by
 * an internal mutex across API calls, but callers should retain single-owner lifetime semantics. */
typedef struct AngeloJoltWorld AngeloJoltWorld;

ANGELO_JOLT_API int32_t angelo_jolt_query_backend(AngeloJoltBackendInfo *out_info);

ANGELO_JOLT_API AngeloJoltWorld *angelo_jolt_world_create(const AngeloJoltWorldDesc *desc);
ANGELO_JOLT_API void angelo_jolt_world_destroy(AngeloJoltWorld *world);

/* Shape builders return handle >= 0 on success, < 0 on error. */
ANGELO_JOLT_API int32_t angelo_jolt_shape_create_box(
    AngeloJoltWorld *world, float hx, float hy, float hz, float convex_radius);
ANGELO_JOLT_API int32_t angelo_jolt_shape_create_sphere(AngeloJoltWorld *world, float radius);
ANGELO_JOLT_API int32_t angelo_jolt_shape_create_capsule(
    AngeloJoltWorld *world, float radius, float half_cylinder_height);
ANGELO_JOLT_API int32_t angelo_jolt_shape_create_cylinder(
    AngeloJoltWorld *world, float radius, float half_height, float convex_radius);
ANGELO_JOLT_API int32_t angelo_jolt_shape_create_cone(
    AngeloJoltWorld *world, float radius, float height, float convex_radius);
ANGELO_JOLT_API int32_t angelo_jolt_shape_create_convex_hull(
    AngeloJoltWorld *world, const float *verts_xyz, int32_t num_verts, float convex_radius);
ANGELO_JOLT_API int32_t angelo_jolt_shape_create_static_mesh(
    AngeloJoltWorld *world,
    const float *verts_xyz,
    int32_t num_verts,
    const int32_t *tris_idx,
    int32_t num_tris);
ANGELO_JOLT_API int32_t angelo_jolt_shape_create_compound(
    AngeloJoltWorld *world,
    const int32_t *sub_shape_ids,
    const float *sub_pos_xyz,
    const float *sub_rot_wxyz,
    int32_t num_subs);
/* Returns 1 if shape_id fell back to a conservative AABB/cylinder substitute, 0 otherwise, < 0 on error. */
ANGELO_JOLT_API int32_t angelo_jolt_shape_was_fallback(AngeloJoltWorld *world, int32_t shape_id);

/* Body & constraint builders return dense 0-based index >= 0 on success, < 0 on error. */
ANGELO_JOLT_API int32_t angelo_jolt_add_body(
    AngeloJoltWorld *world, const AngeloJoltBodyDesc *desc);
ANGELO_JOLT_API int32_t angelo_jolt_add_constraint(
    AngeloJoltWorld *world, const AngeloJoltConstraintDesc *desc);
ANGELO_JOLT_API int32_t angelo_jolt_optimize_broadphase(AngeloJoltWorld *world);

/* Impulses & velocities. */
ANGELO_JOLT_API int32_t angelo_jolt_apply_body_impulse(
    AngeloJoltWorld *world,
    int32_t body_idx,
    const float impulse_xyz[3],
    const double *world_point_xyz_or_null);
ANGELO_JOLT_API int32_t angelo_jolt_apply_radial_impulse(
    AngeloJoltWorld *world,
    const double center_xyz[3],
    float radius,
    float total_impulse_ns,
    float upward_lift);

/* Batch multi-frame simulation:
 * - expected_num_bodies / expected_num_constraints: buffer capacity guard (must match world counts when >= 0).
 * - kin_indices / kin_pos_xyz / kin_rot_wxyz: optional [frames * num_kin * ...] kinematic targets.
 * - kin_active_flags: optional [frames * num_kin] int8 (1=kinematic, 0=release to dynamic preserving velocity).
 * - out_pos_xyz: [frames * num_bodies * 3] double (Blender object origin world position).
 * - out_rot_wxyz: [frames * num_bodies * 4] float (Blender WXYZ quaternion order).
 * - out_con_break_frame: optional [num_constraints] int32 (-1 if intact, else 0-based frame index).
 * - progress_cb / progress_user_data: optional progress & cancellation callback.
 * Returns 0 on clean completion, -10 on Jolt capacity error (contacts dropped), -11 on non-finite pose,
 * -20 on cancellation, or < 0 on invalid arguments/capacity mismatch.
 */
ANGELO_JOLT_API int32_t angelo_jolt_step_frames(
    AngeloJoltWorld *world,
    int32_t frames,
    float frame_dt,
    int32_t substeps_per_frame,
    int32_t expected_num_bodies,
    int32_t expected_num_constraints,
    const int32_t *kin_indices,
    int32_t num_kin,
    const double *kin_pos_xyz,
    const float *kin_rot_wxyz,
    const int8_t *kin_active_flags,
    double *out_pos_xyz,
    float *out_rot_wxyz,
    int32_t *out_con_break_frame,
    AngeloJoltProgressFn progress_cb,
    void *progress_user_data,
    AngeloJoltStepStats *out_stats);

#ifdef __cplusplus
}
#endif
