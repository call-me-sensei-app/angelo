/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later
 *
 * Internal cross-backend vtable for Angelo v4.1.0 Native Coupled Airflow Solver.
 * Completely additive companion vtable (preserves AngeloGpuSimBackendVTable v3 and
 * AngeloApicBackendVTable v1 ABI unchanged).
 */

#pragma once

#include "angelo_airflow_api.h"

#ifdef __cplusplus
extern "C" {
#endif

#define ANGELO_AIRFLOW_VTABLE_ABI_VERSION 3u

typedef struct AngeloAirflowGpuContext AngeloAirflowGpuContext;

/* Per-substep Eulerian fluid pass executed on GPU (Metal / CUDA / HIP / oneAPI).
 * Host uploads per-frame solid mask, directional thin-sheet face openness/velocities,
 * and per-substep nozzle forcing; GPU executes MAC-staggered RK2/BFECC advection,
 * per-substep nozzle forcing, implicit Jacobi viscous diffusion, Fedkiw vorticity
 * confinement, physical-Pa RBGS/SOR pressure projection with zero-leak directional
 * sheet blocking, and pressure-gradient subtraction. */
typedef struct AngeloAirflowGpuStepArgs {
  uint32_t struct_size;
  int32_t substeps;
  int32_t pressure_iters;
  int32_t use_bfecc;
  float dt;
  float dx;
  float rho;
  float vorticity;
  float viscosity;
  float ambient_wind[3];
  int32_t project_only;
} AngeloAirflowGpuStepArgs;

typedef struct AngeloAirflowBackendVTable {
  uint32_t abi_version;
  uint32_t struct_size;
  int32_t backend_id;
  AngeloAirflowGpuContext *(*airflow_create)(const AngeloAirflowDesc *desc);
  void (*airflow_destroy)(AngeloAirflowGpuContext *ctx);
  int32_t (*airflow_upload_state)(AngeloAirflowGpuContext *ctx,
                                  const float *u,
                                  const float *v,
                                  const float *w,
                                  const float *p,
                                  const uint8_t *solid,
                                  const float *solid_u,
                                  const float *solid_v,
                                  const float *solid_w,
                                  const float *face_open_x,
                                  const float *face_open_y,
                                  const float *face_open_z,
                                  const float *face_vel_x,
                                  const float *face_vel_y,
                                  const float *face_vel_z,
                                  const float *noz_w,
                                  const float *noz_u,
                                  const float *noz_v,
                                  const float *noz_wz,
                                  int32_t num_cells);
  int32_t (*airflow_step_fluid)(AngeloAirflowGpuContext *ctx,
                                const AngeloAirflowGpuStepArgs *args,
                                float *out_u,
                                float *out_v,
                                float *out_w,
                                float *out_p,
                                float *out_max_div,
                                float *out_residual);
} AngeloAirflowBackendVTable;

/* Dynamic plugin accessors for optional HIP & oneAPI companion DSOs. */
const AngeloAirflowBackendVTable *angelo_gpu_sim_hip_airflow_vtable(void);
const AngeloAirflowBackendVTable *angelo_gpu_sim_oneapi_airflow_vtable(void);

#ifdef __APPLE__
const AngeloAirflowBackendVTable *angelo_gpu_sim_metal_airflow_vtable(void);
#endif

#ifdef ANGELO_GPUSIM_HAS_CUDA
const AngeloAirflowBackendVTable *angelo_gpu_sim_cuda_airflow_vtable(void);
#endif

#ifdef __cplusplus
}
#endif
