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
struct CudaContext;

struct MeshletBox {
  float bmin[3];
  int32_t pad0;
  float bmax[3];
  int32_t pad1;
};

struct MeshletKnnState {
  int32_t num_meshlets = 0;
  int32_t num_superboxes = 0;
  int32_t num_edge_meshlets = 0;
  int32_t num_edge_superboxes = 0;

  /* Spatial Morton-sorted meshlets: <=32 tris, <=32 unique verts each. */
  std::vector<int32_t> ml_tri_off;      /* [num_meshlets] */
  std::vector<int32_t> ml_tri_cnt;      /* [num_meshlets] */
  std::vector<int32_t> ml_tris;         /* [num_tris] global tri indices */

  std::vector<int32_t> ml_edge_off;     /* [num_edge_meshlets] */
  std::vector<int32_t> ml_edge_cnt;     /* [num_edge_meshlets] */
  std::vector<int32_t> ml_edges;        /* [num_edges] global edge indices */

  /* Fixed-width topological filters & JFA adjacency graphs. */
  std::vector<int32_t> vert_graph8;     /* [num_verts * 8] (-1 padded) */
  std::vector<int32_t> face_adj4;       /* [num_tris * 4] (-1 padded) */
  std::vector<int32_t> edge_adj8;       /* [num_edges * 8] (-1 padded) */
  std::vector<int32_t> vert_excl_off;   /* [num_verts + 1] 1-ring/2-ring rest guard */
  std::vector<int32_t> vert_excl_tris;  /* sorted global tri IDs excluded for vertex v */
  std::vector<int32_t> edge_excl_off;   /* [num_edges + 1] 1-ring/2-ring edge rest guard */
  std::vector<int32_t> edge_excl_edges; /* sorted global edge IDs excluded for edge e */

  /* Allocation-free CPU broadphase & temporal K=4 KNN buffers. */
  std::vector<MeshletBox> ml_boxes;
  std::vector<MeshletBox> sb_boxes;
  std::vector<MeshletBox> ml_edge_boxes;
  std::vector<MeshletBox> sb_edge_boxes;
  std::vector<int32_t> vt_knn;          /* [num_verts * 4] */
  std::vector<int32_t> vt_knn_next;     /* [num_verts * 4] double-buffer */
  std::vector<int32_t> ee_knn;          /* [num_edges * 4] */
  std::vector<int32_t> ee_knn_next;     /* [num_edges * 4] double-buffer */
  std::vector<float> pos_snapshot;      /* [num_verts * 3] */
  int32_t cfl_age = 0;
  float last_broad_r = -1.0f;
  bool cfl_dirty = true;
};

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
  std::vector<float> anchor_weights;
  std::vector<float> anchor_targets;
  int32_t has_anchor_weights = 0;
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
  std::vector<float> tri_ortho;    /* [num_tris * 4]: (k_weft_u, k_warp_v, k_shear, nl_beta) */
  std::vector<float> stitch_rest;  /* [num_stitches] */
  std::vector<float> stitch_scale; /* [num_stitches] */
  int32_t use_tri_ortho = 0;
  float bend_nonlinear = 0.0f;

  /* Active force-limited interactive grab state (up to kMaxGrabVerts vertices). */
  inline static constexpr int32_t kMaxGrabVerts = 256;
  int32_t grab_count = 0;
  std::vector<int32_t> grab_verts;   /* [kMaxGrabVerts] */
  std::vector<float> grab_weights;   /* [kMaxGrabVerts], normalized sum = 1 */
  std::vector<float> grab_offsets;   /* [kMaxGrabVerts * 3] */
  float grab_target[3] = {0.0f, 0.0f, 0.0f};
  float grab_stiffness = 1200.0f;
  float grab_max_force = 2.0f;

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

  /* Persistent CPU strain-limit scratch, projection flags & ping-pong active-set wake masks. */
  std::vector<float> pre_proj;
  std::vector<uint8_t> proj_flag;
  std::vector<float> sl_dx;
  std::vector<uint32_t> sl_deg;
  std::vector<uint8_t> sl_wake_a;
  std::vector<uint8_t> sl_wake_b;

  /* Opt-in byte-exact deterministic local sleep certificate. */
  struct LocalSleepState {
    int32_t delay = 0;
    int32_t quiet = 0;
    int32_t guard = 0;
    bool sleeping = false;
    bool has_key = false;
    uint32_t params_key[40] = {};
    std::vector<float> snap_pos;
    std::vector<float> snap_vel;
    std::vector<float> snap_prev_vel;
    float snap_log_scale[3] = {};
    AngeloDefStepResult cached_stats = {};

    void wake() {
      quiet = 0;
      guard = 3;
      sleeping = false;
    }
    void configure(int32_t quiet_steps) {
      delay = quiet_steps;
      wake();
      has_key = false;
      if (delay <= 0) {
        snap_pos.clear();
        snap_pos.shrink_to_fit();
        snap_vel.clear();
        snap_vel.shrink_to_fit();
        snap_prev_vel.clear();
        snap_prev_vel.shrink_to_fit();
      }
    }
  } sleep;

  /* Detected cloth self-collision candidate pairs for current substep. */
  std::vector<int32_t> vt_pairs; /* [count * 2]: (v, tri_idx) */
  std::vector<int32_t> ee_pairs; /* [count * 2]: (edge_a, edge_b) */
  MeshletKnnState meshlet;

  PackedWeights weights;
  MetalContext *metal = nullptr;
  CudaContext *cuda = nullptr;
};

/* Read-only zero-copy view of an AngeloDefBvh for internal spatial traversal (prism witness). */
struct BvhRawView {
  const float *verts = nullptr;
  const int32_t *tris = nullptr;
  const int32_t *tri_order = nullptr;
  const BvhNode *nodes = nullptr;
  const float *face_nrm = nullptr;
  int32_t num_verts = 0;
  int32_t num_tris = 0;
  int32_t num_nodes = 0;
};

bool bvh_get_raw_view(const AngeloDefBvh *bvh, BvhRawView &out);
bool bvh_needs_rebuild(const AngeloDefBvh *bvh);
void parallel_for_dispatch(
    int32_t count, int32_t min_chunk, void (*fn)(void *, int32_t, int32_t), void *ctx);

template<typename Fn>
inline void parallel_for_range(int32_t count, int32_t min_chunk, Fn &&fn) {
  auto *p = &fn;
  parallel_for_dispatch(
      count,
      min_chunk,
      [](void *ctx, int32_t beg, int32_t end) { (*static_cast<decltype(p)>(ctx))(beg, end); },
      const_cast<void *>(static_cast<const void *>(p)));
}

/* Meshlet-kNN & BVH broadphase helpers. */
void build_collider_bvh(CoreState &st);
void detect_self_collision_pairs(CoreState &st, const float *pos, float radius);
int32_t count_cloth_crossings_cpu(CoreState &st, const float *pos, int32_t *out_pairs, int32_t max_pairs);
int32_t repair_cloth_crossings_cpu(CoreState &st, int32_t max_passes, float body_thickness);
void finalize_step_telemetry(CoreState &st, const AngeloDefParams &p, AngeloDefStepResult *stats);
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
void metal_sync_anchors(MetalContext *ctx, const CoreState &st);
void metal_sync_positions(MetalContext *ctx, const CoreState &st);
int32_t metal_detect_pairs_debug(
    MetalContext *ctx, const CoreState &st, float radius,
    int32_t *out_vt, int32_t max_vt, int32_t *out_ee, int32_t max_ee, int32_t *out_counts);
void metal_sync_rest_state(MetalContext *ctx, const CoreState &st);
void metal_sync_cloth_aniso(MetalContext *ctx, const CoreState &st);
void metal_sync_mass(MetalContext *ctx, const CoreState &st);
void metal_sync_grab(MetalContext *ctx, const CoreState &st);
void metal_advance_sleep_cfl_age(MetalContext *ctx, int32_t substeps);
int32_t metal_step_frame(
    MetalContext *ctx, CoreState &st, const AngeloDefParams &p,
    float *out_pos, AngeloDefStepResult *stats);
int32_t metal_neural_forward_eval(
    MetalContext *ctx, CoreState &st,
    const float *grad_cur, const float *grad_prev, const float *prev_dx,
    const float *log_scale_in, float max_log_scale,
    float *out_dx, float *out_log_scale);
#endif

#if defined(ANGELO_DEF_HAS_CUDA)
struct CudaMlContext;
bool cuda_query_info(AngeloDefBackendInfo *info);
CudaMlContext *cuda_ml_create(
    int32_t num_verts, const float *inv_mass,
    int32_t num_edges, const int32_t *edges, const float *edge_rest, const float *edge_alpha,
    int32_t num_bends, const int32_t *bends, const float *bend_rest, const float *bend_alpha,
    int32_t num_seams, const int32_t *seams, const float *seam_rest, const float *seam_alpha);
void cuda_ml_destroy(CudaMlContext *ctx);
bool cuda_ml_xpbd_project(
    CudaMlContext *ctx, float *pos,
    int32_t iters, float stretch_boost, float bend_boost, float seam_boost);
CudaContext *cuda_create(CoreState &st);
void cuda_destroy(CudaContext *ctx);
bool cuda_sync_colliders(CudaContext *ctx, const CoreState &st);
void cuda_sync_pins(CudaContext *ctx, const CoreState &st);
void cuda_sync_anchors(CudaContext *ctx, const CoreState &st);
void cuda_sync_positions(CudaContext *ctx, const CoreState &st);
void cuda_sync_rest_state(CudaContext *ctx, const CoreState &st);
void cuda_sync_cloth_aniso(CudaContext *ctx, const CoreState &st);
void cuda_sync_mass(CudaContext *ctx, const CoreState &st);
void cuda_sync_grab(CudaContext *ctx, const CoreState &st);
void cuda_advance_sleep_cfl_age(CudaContext *ctx, int32_t substeps);
int32_t cuda_detect_pairs_debug(
    CudaContext *ctx, const CoreState &st, float radius,
    int32_t *out_vt, int32_t max_vt, int32_t *out_ee, int32_t max_ee, int32_t *out_counts);
int32_t cuda_step_frame(
    CudaContext *ctx, CoreState &st, const AngeloDefParams &p,
    float *out_pos, AngeloDefStepResult *stats);
int32_t cuda_neural_forward_eval(
    CudaContext *ctx, CoreState &st,
    const float *grad_cur, const float *grad_prev, const float *prev_dx,
    const float *log_scale_in, float max_log_scale,
    float *out_dx, float *out_log_scale);
#endif

} /* namespace angelo_def */
