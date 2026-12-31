/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later
 *
 * Internal cross-backend hooks for Angelo v4.1.0 Sparse-Tiled APIC Liquid & BFECC Steam.
 * Additive companion vtable (does NOT alter AngeloGpuSimBackendVTable v3 ABI).
 */

#pragma once

#include "angelo_apic_fluid_api.h"

#ifdef __cplusplus
extern "C" {
#endif

#define ANGELO_APIC_VTABLE_ABI_VERSION 1u

/* GPU acceleration hooks implemented by Metal, CUDA, HIP, and oneAPI backends.
 * Each backend may accelerate sparse APIC substep kernels (P2G, grid ops, MGPCG, G2P)
 * and dense BFECC/MacCormack steam stepping directly on device memory. */
typedef struct AngeloApicGpuContext AngeloApicGpuContext;
typedef struct AngeloSteamGpuContext AngeloSteamGpuContext;

typedef struct AngeloApicBackendVTable {
  uint32_t abi_version;
  uint32_t struct_size;
  int32_t backend_id;
  AngeloApicGpuContext *(*apic_create)(const AngeloApicFluidDesc *desc,
                                       int32_t nx, int32_t ny, int32_t nz);
  void (*apic_destroy)(AngeloApicGpuContext *ctx);
  int32_t (*apic_upload_solid)(AngeloApicGpuContext *ctx,
                               const float *solid_phi,
                               const float *solid_open,
                               int32_t num_cells);
  int32_t (*apic_upload_particles)(AngeloApicGpuContext *ctx,
                                   const float *pos,
                                   const float *vel,
                                   const float *C,
                                   const float *age,
                                   int32_t count);
  int32_t (*apic_step_substeps)(AngeloApicGpuContext *ctx,
                                const AngeloApicFrameParams *params,
                                int32_t num_substeps,
                                float sub_dt,
                                int32_t *inout_count,
                                int32_t *out_active_tiles,
                                int32_t *out_tiles_required,
                                int32_t *out_mgpcg_iters,
                                int32_t *out_pool_valid,
                                int32_t *out_collider_hits,
                                int32_t *out_pressure_solver,
                                float *out_pool_z,
                                float *out_max_speed,
                                float *out_max_div);
  int32_t (*apic_read_particles)(AngeloApicGpuContext *ctx,
                                 int32_t count,
                                 float *out_pos,
                                 float *out_vel,
                                 float *out_C,
                                 float *out_age);
  int32_t (*apic_read_surface_grid)(AngeloApicGpuContext *ctx,
                                    float *out_c1,
                                    float *out_u,
                                    float *out_v,
                                    float *out_w,
                                    float *out_age,
                                    int32_t *out_active_tiles,
                                    int32_t *out_tile_coords,
                                    int32_t *out_tile_map);

  AngeloSteamGpuContext *(*steam_create)(const AngeloSteamSimDesc *desc);
  void (*steam_destroy)(AngeloSteamGpuContext *ctx);
  int32_t (*steam_upload_solid)(AngeloSteamGpuContext *ctx,
                                const uint8_t *solid_mask,
                                int32_t num_cells);
  int32_t (*steam_step_frame)(AngeloSteamGpuContext *ctx,
                              const AngeloSteamFrameParams *params,
                              float *out_density,
                              float *out_temperature,
                              float *out_max_div);
} AngeloApicBackendVTable;

/* Dynamic plugin accessors for optional HIP & oneAPI companion DSOs. */
const AngeloApicBackendVTable *angelo_gpu_sim_hip_apic_vtable(void);
const AngeloApicBackendVTable *angelo_gpu_sim_oneapi_apic_vtable(void);

#ifdef __APPLE__
const AngeloApicBackendVTable *angelo_gpu_sim_metal_apic_vtable(void);
#endif

#ifdef ANGELO_GPUSIM_HAS_CUDA
const AngeloApicBackendVTable *angelo_gpu_sim_cuda_apic_vtable(void);
#endif

#ifdef __cplusplus
}
#endif
