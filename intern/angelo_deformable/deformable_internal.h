/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include "angelo_deformable_api.h"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <vector>

namespace angelo_def {

struct Vec3 {
  float x, y, z;
};

inline Vec3 make_v3(float x, float y, float z) { return {x, y, z}; }
inline Vec3 operator+(Vec3 a, Vec3 b) { return {a.x + b.x, a.y + b.y, a.z + b.z}; }
inline Vec3 operator-(Vec3 a, Vec3 b) { return {a.x - b.x, a.y - b.y, a.z - b.z}; }
inline Vec3 operator-(Vec3 a) { return {-a.x, -a.y, -a.z}; }
inline Vec3 operator*(Vec3 a, float s) { return {a.x * s, a.y * s, a.z * s}; }
inline Vec3 operator*(float s, Vec3 a) { return {a.x * s, a.y * s, a.z * s}; }
inline float dot3(Vec3 a, Vec3 b) { return a.x * b.x + a.y * b.y + a.z * b.z; }
inline Vec3 cross3(Vec3 a, Vec3 b) {
  return {a.y * b.z - a.z * b.y, a.z * b.x - a.x * b.z, a.x * b.y - a.y * b.x};
}
inline float len_sq3(Vec3 a) { return dot3(a, a); }
inline float len3(Vec3 a) { return std::sqrt(len_sq3(a)); }

struct BvhNode {
  float bmin[3];
  int32_t left;   /* child index if count == 0, else first tri index */
  float bmax[3];
  int32_t right;  /* child index if count == 0, else negative tri count (-count) */
};

struct PackedWeights {
  int32_t width = 0;
  std::vector<float> enc0_w, enc0_b, enc2_w, enc2_b;
  std::vector<float> norm1_w, norm1_b, proj_w, proj_b;
  std::vector<float> norm2_w, norm2_b, mlp0_w, mlp0_b, mlp2_w, mlp2_b;
  std::vector<float> out_norm_w, out_norm_b;
  std::vector<float> dir0_w, dir0_b, dir2_w, dir2_b;
  std::vector<float> scale0_w, scale0_b, scale2_w, scale2_b;
  bool valid() const { return width == 96 && enc0_w.size() == 96 * 9; }
};

struct MetalContext;

struct CoreState {
  int32_t num_verts = 0;
  int32_t num_tris = 0;
  int32_t num_hinges = 0;
  int32_t num_edges = 0;
  int32_t num_stitches = 0;
  int32_t num_tets = 0;
  int32_t backend_pref = ANGELO_DEF_BACKEND_AUTO;

  /* Dynamic per-vertex state (Blender Z-up). */
  std::vector<float> pos;
  std::vector<float> vel;
  std::vector<float> prev_vel;
  std::vector<float> mass;
  std::vector<uint8_t> pinned;
  std::vector<float> pin_targets;
  std::vector<float> stiff_scale;
  std::vector<float> bend_scale;

  /* Persistent learned-optimizer history across substeps/frames (Blender Z-up). */
  std::vector<float> hist_grad;
  std::vector<float> hist_dx;
  float log_scale[3] = {-9.21034037f, -9.21034037f, -9.21034037f}; /* ln(1e-4) */

  /* Static mesh topology & rest data. */
  std::vector<int32_t> tris;
  std::vector<float> tri_dm_inv;
  std::vector<float> tri_area;
  std::vector<uint8_t> torn_faces;

  std::vector<int32_t> hinges;
  std::vector<float> hinge_rest;
  std::vector<float> hinge_weight;

  std::vector<int32_t> edges;
  std::vector<float> edge_rest_len;
  std::vector<uint8_t> edge_dead;

  std::vector<int32_t> stitches;

  std::vector<int32_t> tets;
  std::vector<float> tet_dm_inv;
  std::vector<float> tet_vol;

  std::vector<int32_t> csr_row_ptr;
  std::vector<int32_t> csr_nbrs;

  /* Collider mesh + flattened BVH + previous frame vertices for moving Joint DAT. */
  int32_t col_num_verts = 0;
  int32_t col_num_tris = 0;
  std::vector<float> col_verts;
  std::vector<float> col_prev_verts;
  std::vector<int32_t> col_tris;
  std::vector<int32_t> col_tri_order;
  std::vector<BvhNode> col_bvh;

  /* Scratch arrays for CPU / broadphase. */
  std::vector<float> grad;
  std::vector<float> diag_h;
  std::vector<float> x_inert;
  std::vector<float> x_cand;
  std::vector<float> body_pts;
  std::vector<float> body_nrm;
  std::vector<float> body_disp;
  std::vector<uint8_t> body_valid;

  /* Detected cloth self-collision candidate pairs for current substep. */
  std::vector<int32_t> vt_pairs; /* [count * 2]: (v, tri_idx) */
  std::vector<int32_t> ee_pairs; /* [count * 2]: (edge_a, edge_b) */

  PackedWeights weights;
  MetalContext *metal = nullptr;
};

/* Spatial hash broadphase & BVH helpers implemented in deformable_cpu.cpp. */
void build_collider_bvh(CoreState &st);
void detect_self_collision_pairs(CoreState &st, const float *pos, float radius);
int32_t cpu_step_frame(CoreState &st, const AngeloDefParams &p, float *out_pos, AngeloDefStepResult *stats);
int32_t cpu_neural_forward_eval(
    CoreState &st, const float *grad_cur, const float *grad_prev, const float *prev_dx,
    const float *log_scale_in, float max_log_scale, int32_t soft_attach,
    float *out_dx, float *out_log_scale);

#if defined(__APPLE__)
struct MetalMlContext;
bool metal_query_info(AngeloDefBackendInfo *info);
MetalMlContext *metal_ml_create(
    int32_t num_verts, const float *inv_mass,
    int32_t num_edges, const int32_t *edges, const float *edge_rest, const float *edge_alpha,
    int32_t num_bends, const int32_t *bends, const float *bend_rest, const float *bend_alpha,
    int32_t num_seams, const int32_t *seams, const float *seam_rest, const float *seam_alpha);
void metal_ml_destroy(MetalMlContext *ctx);
bool metal_ml_xpbd_project(
    MetalMlContext *ctx, float *pos,
    int32_t iters, float stretch_boost, float bend_boost, float seam_boost);
MetalContext *metal_create(CoreState &st);
void metal_destroy(MetalContext *ctx);
bool metal_sync_colliders(MetalContext *ctx, const CoreState &st);
void metal_sync_pins(MetalContext *ctx, const CoreState &st);
void metal_sync_positions(MetalContext *ctx, const CoreState &st);
void metal_sync_rest_state(MetalContext *ctx, const CoreState &st);
int32_t metal_step_frame(
    MetalContext *ctx, CoreState &st, const AngeloDefParams &p,
    float *out_pos, AngeloDefStepResult *stats);
int32_t metal_neural_forward_eval(
    MetalContext *ctx, CoreState &st,
    const float *grad_cur, const float *grad_prev, const float *prev_dx,
    const float *log_scale_in, float max_log_scale,
    float *out_dx, float *out_log_scale);
#endif

} /* namespace angelo_def */
