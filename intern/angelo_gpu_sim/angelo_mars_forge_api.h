/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later
 *
 * Angelo v4.0.0 Native C++17 / Metal / CUDA Mars Forge, Smooth-SDF CSG,
 * Watertight Parallel Marching Cubes, Sandboxed RPN JIT, Watertight Procedural
 * Mesh Kernels, and Cross-Platform Persistent GPU / UMA Zero-Copy Buffer Heap.
 */

#pragma once

#include "angelo_gpu_sim_api.h"

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* ==================== MARS-08: SMOOTH-SDF CSG + MARCHING CUBES ==================== */

enum AngeloMarsSdfOpcode {
  ANGELO_MARS_SDF_SPHERE = 0,           /* p[0]=r; optional p[4..6]=center, p[7]=scale */
  ANGELO_MARS_SDF_BOX = 1,              /* p[0..2]=hx,hy,hz; optional p[4..6]=center, p[7]=scale */
  ANGELO_MARS_SDF_CYL = 2,              /* p[0]=r, p[1]=hh (Z-up) */
  ANGELO_MARS_SDF_TORUS = 3,            /* p[0]=R, p[1]=r (XY plane around Z) */
  ANGELO_MARS_SDF_CONE = 4,             /* p[0]=r_bot, p[1]=r_top, p[2]=h (Z-up) */
  ANGELO_MARS_SDF_CAPSULE = 5,          /* p[0]=r, p[1]=hh (Z-up) */
  ANGELO_MARS_SDF_UNION = 10,           /* min(arg0, arg1) */
  ANGELO_MARS_SDF_DIFF = 11,            /* max(arg0, -arg1) */
  ANGELO_MARS_SDF_INTERSECT = 12,       /* max(arg0, arg1) */
  ANGELO_MARS_SDF_SMOOTH_UNION = 13,    /* smin(arg0, arg1, p[0]=k) */
  ANGELO_MARS_SDF_SMOOTH_DIFF = 14,     /* smax(arg0, -arg1, p[0]=k) */
  ANGELO_MARS_SDF_SMOOTH_INTERSECT = 15,/* smax(arg0, arg1, p[0]=k) */
  ANGELO_MARS_SDF_TRANSLATE = 20,       /* eval arg0 at p - p[0..2] */
  ANGELO_MARS_SDF_SCALE = 21,           /* eval arg0 at p / p[0..2] * min(|s|) */
};

typedef struct AngeloMarsSdfOp {
  int32_t opcode;
  int32_t arg0;
  int32_t arg1;
  float p[8];
} AngeloMarsSdfOp;

/* Evaluate an SDF CSG DAG (1..64 ops, root = ops[num_ops - 1]) over an (nx, ny, nz) grid.
 * Grid layout: out_field[(iz * ny + iy) * nx + ix] at
 *   x = bmin[0] + ix * (bmax[0] - bmin[0]) / max(1, nx - 1), etc.
 * Dispatches to Metal / CUDA when nx*ny*nz >= 16384 (or explicitly requested), else parallel CPU.
 * Returns backend ID used (METAL=1, CUDA=2, CPU=3) or negative on error. */
ANGELO_GPUSIM_API int32_t angelo_mars_sdf_eval_grid(const AngeloMarsSdfOp *ops,
                                                    int32_t num_ops,
                                                    const float bmin[3],
                                                    const float bmax[3],
                                                    int32_t nx,
                                                    int32_t ny,
                                                    int32_t nz,
                                                    float *out_field,
                                                    int32_t backend);

/* Watertight, manifold, outward-CCW parallel Marching Cubes with exact deterministic
 * shared grid-edge vertex deduplication and optional 1-pass bounded gradient-tangent
 * Newton snapping (qef_snap != 0).
 * out_normals may be NULL. Returns 0 on success, negative on error (-1 bad args, -2 overflow). */
ANGELO_GPUSIM_API int32_t angelo_mars_marching_cubes(const float *field,
                                                     const float bmin[3],
                                                     const float bmax[3],
                                                     int32_t nx,
                                                     int32_t ny,
                                                     int32_t nz,
                                                     float iso,
                                                     int32_t qef_snap,
                                                     int32_t max_verts,
                                                     int32_t max_tris,
                                                     float *out_verts,
                                                     int32_t *out_tris,
                                                     float *out_normals,
                                                     int32_t *out_num_verts,
                                                     int32_t *out_num_tris);

/* ==================== MARS-07: SANDBOXED RPN PARAMETRIC JIT ==================== */

enum AngeloMarsRpnOpcode {
  ANGELO_MARS_RPN_PUSH_IMM = 0,
  ANGELO_MARS_RPN_PUSH_U = 1,
  ANGELO_MARS_RPN_PUSH_V = 2,
  ANGELO_MARS_RPN_PUSH_X = 3,
  ANGELO_MARS_RPN_PUSH_Y = 4,
  ANGELO_MARS_RPN_PUSH_I = 5,
  ANGELO_MARS_RPN_PUSH_J = 6,
  ANGELO_MARS_RPN_ADD = 10,
  ANGELO_MARS_RPN_SUB = 11,
  ANGELO_MARS_RPN_MUL = 12,
  ANGELO_MARS_RPN_DIV = 13,
  ANGELO_MARS_RPN_POW = 14,
  ANGELO_MARS_RPN_MOD = 15,
  ANGELO_MARS_RPN_MIN = 16,
  ANGELO_MARS_RPN_MAX = 17,
  ANGELO_MARS_RPN_NEG = 20,
  ANGELO_MARS_RPN_ABS = 21,
  ANGELO_MARS_RPN_SIN = 22,
  ANGELO_MARS_RPN_COS = 23,
  ANGELO_MARS_RPN_TAN = 24,
  ANGELO_MARS_RPN_SQRT = 25,
  ANGELO_MARS_RPN_EXP = 26,
  ANGELO_MARS_RPN_LOG = 27,
  ANGELO_MARS_RPN_FLOOR = 28,
  ANGELO_MARS_RPN_CLAMP01 = 29,
  ANGELO_MARS_RPN_VALUE_NOISE2D = 30,
  ANGELO_MARS_RPN_FBM2D = 31,
};

typedef struct AngeloMarsRpnInstr {
  int32_t op;
  float imm;
} AngeloMarsRpnInstr;

/* Evaluate sandboxed RPN parametric surface (x, y, z) = (prog_x, prog_y, prog_z)(u, v)
 * on an (nu * nv) grid (up to 4,000,000 vertices; <= 256 instructions per program).
 * If len_x == 0, x = u; if len_y == 0, y = v; if len_z == 0, z = 0.
 * Layout: out_xyz[((iv * nu + iu) * 3) + 0..2].
 * Dispatches to Metal / CUDA when nu*nv >= 8192 (or explicitly requested), else parallel CPU.
 * Returns backend ID used (METAL=1, CUDA=2, CPU=3) or negative on error. */
ANGELO_GPUSIM_API int32_t angelo_mars_rpn_eval_grid(const AngeloMarsRpnInstr *prog_x,
                                                    int32_t len_x,
                                                    const AngeloMarsRpnInstr *prog_y,
                                                    int32_t len_y,
                                                    const AngeloMarsRpnInstr *prog_z,
                                                    int32_t len_z,
                                                    int32_t nu,
                                                    int32_t nv,
                                                    float u0,
                                                    float u1,
                                                    float v0,
                                                    float v1,
                                                    float *out_xyz,
                                                    int32_t backend);

/* ==================== MARS-07: WATERTIGHT PROCEDURAL MESH KERNELS ==================== */

/* Exact involute spur gear (solid when bore_r <= 0, bored genus-1 when bore_r > 0).
 * Guaranteed watertight, manifold, outward CCW winding. Returns 0 on success, negative on error. */
ANGELO_GPUSIM_API int32_t angelo_mars_mesh_gear(int32_t teeth,
                                                float module_m,
                                                float thickness,
                                                float bore_r,
                                                float pressure_deg,
                                                int32_t max_verts,
                                                int32_t max_tris,
                                                float *out_verts,
                                                int32_t *out_tris,
                                                int32_t *out_nv,
                                                int32_t *out_nt);

/* Closed watertight surface of revolution around the Z-axis from profile_rz[n_prof * 2] = (r, z).
 * Collapses r == 0 poles into single vertices, optionally caps open ends (cap_ends != 0),
 * enforces outward CCW winding, and optionally writes per-vertex UVs to out_uvs[nv * 2].
 * Returns 0 on success, negative on error. */
ANGELO_GPUSIM_API int32_t angelo_mars_mesh_lathe(const float *profile_rz,
                                                 int32_t n_prof,
                                                 int32_t segs,
                                                 int32_t cap_ends,
                                                 int32_t max_verts,
                                                 int32_t max_tris,
                                                 float *out_verts,
                                                 int32_t *out_tris,
                                                 float *out_uvs,
                                                 int32_t *out_nv,
                                                 int32_t *out_nt);

/* ==================== MARS-05: CROSS-PLATFORM PERSISTENT GPU / UMA HEAP ==================== */

/* Allocate persistent GPU/UMA buffer (MTLStorageModeShared on macOS Metal,
 * mapped pinned/device buffer on CUDA, 64-byte aligned heap on CPU).
 * Returns opaque handle > 0 on success, <= 0 on error. */
ANGELO_GPUSIM_API int64_t angelo_mars_gpu_heap_alloc(int64_t num_bytes, int32_t backend);

/* Copy host memory into GPU/UMA heap buffer at byte offset. Returns 0 on success, negative on error. */
ANGELO_GPUSIM_API int32_t angelo_mars_gpu_heap_upload(int64_t handle,
                                                      const void *src,
                                                      int64_t num_bytes,
                                                      int64_t offset);

/* Copy GPU/UMA heap buffer at byte offset into host memory. Returns 0 on success, negative on error. */
ANGELO_GPUSIM_API int32_t angelo_mars_gpu_heap_download(int64_t handle,
                                                        void *dst,
                                                        int64_t num_bytes,
                                                        int64_t offset);

/* Return direct zero-copy host pointer on UMA (Apple Silicon MTLStorageModeShared,
 * CUDA mapped pinned, or CPU aligned heap), or NULL if device-only / invalid handle. */
ANGELO_GPUSIM_API void *angelo_mars_gpu_heap_host_ptr(int64_t handle);

/* Release a GPU/UMA heap buffer handle. Returns 0 on success, negative if invalid. */
ANGELO_GPUSIM_API int32_t angelo_mars_gpu_heap_release(int64_t handle);

/* Query live allocation telemetry and active hardware GPU heap backend / UMA capability. */
ANGELO_GPUSIM_API void angelo_mars_gpu_heap_stats(int64_t *out_live_bytes,
                                                  int32_t *out_live_buffers,
                                                  int32_t *out_backend,
                                                  int32_t *out_unified_memory);

/* ==================== INTERNAL CROSS-TU BACKEND HOOKS ==================== */
#ifdef ANGELO_MARS_FORGE_INTERNAL

#  ifdef __APPLE__
int32_t angelo_mars_metal_available(int32_t *out_unified_memory);
int32_t angelo_mars_metal_sdf_eval_grid(const AngeloMarsSdfOp *ops,
                                        int32_t num_ops,
                                        const float bmin[3],
                                        const float bmax[3],
                                        int32_t nx,
                                        int32_t ny,
                                        int32_t nz,
                                        float *out_field,
                                        void *out_mtl_opaque,
                                        int64_t out_mtl_offset);
int32_t angelo_mars_metal_rpn_eval_grid(const AngeloMarsRpnInstr *prog_x,
                                        int32_t len_x,
                                        const AngeloMarsRpnInstr *prog_y,
                                        int32_t len_y,
                                        const AngeloMarsRpnInstr *prog_z,
                                        int32_t len_z,
                                        int32_t nu,
                                        int32_t nv,
                                        float u0,
                                        float u1,
                                        float v0,
                                        float v1,
                                        float *out_xyz,
                                        void *out_mtl_opaque,
                                        int64_t out_mtl_offset);
int32_t angelo_mars_metal_heap_alloc(int64_t num_bytes,
                                     void **out_mtl_opaque,
                                     void **out_host_ptr,
                                     int32_t *out_unified_memory);
void *angelo_mars_metal_heap_retain(void *mtl_opaque);
void angelo_mars_metal_heap_free(void *mtl_opaque);
#  endif

#  ifdef ANGELO_GPUSIM_HAS_CUDA
int32_t angelo_mars_cuda_available(int32_t *out_unified_memory);
int32_t angelo_mars_cuda_sdf_eval_grid(const AngeloMarsSdfOp *ops,
                                       int32_t num_ops,
                                       const float bmin[3],
                                       const float bmax[3],
                                       int32_t nx,
                                       int32_t ny,
                                       int32_t nz,
                                       float *out_field);
int32_t angelo_mars_cuda_rpn_eval_grid(const AngeloMarsRpnInstr *prog_x,
                                       int32_t len_x,
                                       const AngeloMarsRpnInstr *prog_y,
                                       int32_t len_y,
                                       const AngeloMarsRpnInstr *prog_z,
                                       int32_t len_z,
                                       int32_t nu,
                                       int32_t nv,
                                       float u0,
                                       float u1,
                                       float v0,
                                       float v1,
                                       float *out_xyz);
int32_t angelo_mars_cuda_heap_alloc(int64_t num_bytes,
                                    void **out_handle_obj,
                                    void **out_host_ptr,
                                    int32_t *out_unified_memory);
int32_t angelo_mars_cuda_heap_upload(void *handle_obj,
                                     const void *src,
                                     int64_t num_bytes,
                                     int64_t offset);
int32_t angelo_mars_cuda_heap_download(void *handle_obj,
                                       void *dst,
                                       int64_t num_bytes,
                                       int64_t offset);
void angelo_mars_cuda_heap_free(void *handle_obj);
#  endif

#endif /* ANGELO_MARS_FORGE_INTERNAL */

#ifdef __cplusplus
}
#endif
