/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include "angelo_deformable_api.h"

#ifdef __cplusplus
extern "C" {
#endif

typedef int32_t (*AngeloDefMlXpbdSolveV2Fn)(
    const AngeloDefMultilayerDesc *desc,
    const float *bend_alpha,
    float *inout_pos,
    int32_t iters,
    float stretch_boost,
    float bend_boost,
    float seam_boost);

typedef struct AngeloDefGpuVTable {
  int32_t (*query_info)(char *device_name, int32_t name_cap, int32_t *max_tpg);
  void *(*create)(const AngeloDefMeshDesc *mesh, const AngeloDefWeights *weights);
  void (*destroy)(void *ctx);
  int32_t (*step_frame)(void *ctx, const AngeloDefParams *params, float *out_pos,
                        AngeloDefStepResult *out_stats);
  int32_t (*ml_xpbd_solve)(const AngeloDefMultilayerDesc *desc, float *inout_pos,
                           int32_t iters, float stretch_boost, float bend_boost, float seam_boost);
} AngeloDefGpuVTable;

const AngeloDefGpuVTable *angelo_def_hip_vtable(void);
const AngeloDefGpuVTable *angelo_def_oneapi_vtable(void);
AngeloDefMlXpbdSolveV2Fn angelo_def_hip_ml_xpbd_solve_v2(void);
AngeloDefMlXpbdSolveV2Fn angelo_def_oneapi_ml_xpbd_solve_v2(void);

#ifdef __cplusplus
}
#endif
