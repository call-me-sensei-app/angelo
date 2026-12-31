/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include "angelo_gpu_sim_api.h"

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define ANGELO_WEIGHT_INPAINT_ABI_V1 1u

enum AngeloWeightInpaintStatus {
  ANGELO_WEIGHT_INPAINT_OK = 0,
  ANGELO_WEIGHT_INPAINT_INVALID_ARGUMENT = 1,
  ANGELO_WEIGHT_INPAINT_INVALID_GRAPH = 2,
  ANGELO_WEIGHT_INPAINT_UNANCHORED_COMPONENT = 3,
  ANGELO_WEIGHT_INPAINT_FACTORIZATION_FAILED = 4,
  ANGELO_WEIGHT_INPAINT_SOLVE_FAILED = 5,
  ANGELO_WEIGHT_INPAINT_NONFINITE_RESULT = 6,
  ANGELO_WEIGHT_INPAINT_NUMERICAL_VALIDATION_FAILED = 7,
  ANGELO_WEIGHT_INPAINT_MEMORY_BUDGET_EXCEEDED = 8,
};

enum AngeloWeightInpaintFlags {
  ANGELO_WEIGHT_INPAINT_FLAG_NONE = 0u,
  ANGELO_WEIGHT_INPAINT_FLAG_ALLOW_PCG_FALLBACK = 1u << 0u,
  ANGELO_WEIGHT_INPAINT_FLAG_FORCE_PCG = 1u << 1u,
};

enum AngeloWeightConstraintKind {
  ANGELO_WEIGHT_UNKNOWN = 0u,
  ANGELO_WEIGHT_HARD_ANCHOR = 1u,
  ANGELO_WEIGHT_SOFT_ANCHOR = 2u,
};

/* Canonical positive-conductance harmonic weight inpainting input (ABI v1).
 * All pointers are caller-owned, C-contiguous, and read-only except output_weights. */
typedef struct AngeloWeightInpaintInputV1 {
  uint32_t struct_bytes;
  uint32_t abi_version;

  int32_t vertex_count;
  int32_t edge_count;
  int32_t bone_count;
  int32_t sample_nnz;

  uint32_t rhs_block_columns;
  uint32_t flags;

  /* [edge_count * 2] unique undirected vertex pairs (u, v). */
  const int32_t *edge_vertices;
  /* [edge_count] finite nonnegative conductances. */
  const double *edge_weights;

  /* [vertex_count] values from AngeloWeightConstraintKind (0=unknown, 1=hard, 2=soft). */
  const uint8_t *constraint_kind;
  /* [vertex_count] nonnegative diagonal soft-anchor stiffness (used when kind == 2). */
  const double *constraint_strength;

  /* CSR representation of normalized sample weights (required for hard & soft anchors). */
  const int32_t *sample_offsets; /* [vertex_count + 1] */
  const int32_t *sample_bones;   /* [sample_nnz] in [0, bone_count) */
  const double *sample_weights;  /* [sample_nnz] >= 0 */

  /* Caller-owned row-major [vertex_count * bone_count] float64 output matrix. */
  double *output_weights;
} AngeloWeightInpaintInputV1;

typedef struct AngeloWeightInpaintStatsV1 {
  uint32_t struct_bytes;
  uint32_t abi_version;

  int32_t unknown_count;
  int32_t soft_anchor_count;
  int32_t component_count;
  int32_t unanchored_component_count;

  uint64_t matrix_nnz;
  uint64_t factor_nnz;

  double maximum_residual;
  double minimum_weight;
  double maximum_partition_error;
  double factor_ms;
  double solve_ms;
  int32_t used_pcg;
  int32_t reserved;
} AngeloWeightInpaintStatsV1;

/* Solve positive-conductance harmonic weight inpainting via single-factorization
 * Eigen SimplicialLDLT (AMD ordering + symmetric diagonal equilibration + parallel
 * multi-column block solves across active bones). */
ANGELO_GPUSIM_API int32_t angelo_weight_inpaint_v1(
    const AngeloWeightInpaintInputV1 *input,
    AngeloWeightInpaintStatsV1 *stats,
    char *error_buffer,
    uint32_t error_buffer_bytes);

/* Build positive clamped cotangent Laplacian edges + lumped barycentric vertex areas
 * from triangles (clamping AFTER summing all incident triangles per undirected edge).
 * Pass out_edge_vertices == NULL to query the required unique edge count in *out_edge_count. */
ANGELO_GPUSIM_API int32_t angelo_weight_cotangent_graph_v1(
    int32_t vertex_count,
    const double *vertices_xyz,
    int32_t tri_count,
    const int32_t *tris_ijk,
    int32_t edge_capacity,
    int32_t *out_edge_count,
    int32_t *out_edge_vertices,
    double *out_edge_weights,
    double *out_vertex_mass);

#ifdef __cplusplus
}
#endif
