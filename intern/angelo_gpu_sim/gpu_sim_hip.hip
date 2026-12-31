/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later
 *
 * AMD HIP / ROCm GPU backend for bf_intern_angelo_gpu_sim (compiled into companion
 * plugin library bf_intern_angelo_gpu_sim_hip.{so,dll} loaded dynamically at runtime
 * so non-AMD systems have zero link dependency on amdhip64).
 */

#ifdef ANGELO_GPUSIM_HAS_HIP

#include <hip/hip_runtime.h>

/* Thin CUDA->HIP portability shims allowing zero-drift kernel parity with gpu_sim_cuda.cu. */
#define ANGELO_GPUSIM_HAS_CUDA 1
#define cudaSuccess hipSuccess
#define cudaError_t hipError_t
#define cudaDeviceProp hipDeviceProp_t
#define cudaGetDeviceCount hipGetDeviceCount
#define cudaGetDeviceProperties hipGetDeviceProperties
#define cudaMalloc hipMalloc
#define cudaFree hipFree
#define cudaMemset hipMemset
#define cudaMemcpy hipMemcpy
#define cudaMemcpyHostToDevice hipMemcpyHostToDevice
#define cudaMemcpyDeviceToHost hipMemcpyDeviceToHost
#define cudaDeviceSynchronize hipDeviceSynchronize
#define cudaGetLastError hipGetLastError
#define cudaFuncAttributes hipFuncAttributes
#define cudaFuncGetAttributes hipFuncGetAttributes

/* Redirect exported backend ID and internal function symbols for the HIP translation unit. */
#include "angelo_gpu_sim_api.h"
#include "gpu_sim_internal.h"

#define ANGELO_GPUSIM_BACKEND_CUDA ANGELO_GPUSIM_BACKEND_HIP
#define angelo_gpu_sim_cuda_available angelo_gpu_sim_hip_available_impl
#define angelo_gpu_sim_cuda_purge_pool angelo_gpu_sim_hip_purge_pool_impl
#define angelo_gpu_sim_cuda_pool_stats angelo_gpu_sim_hip_pool_stats_impl
#define angelo_gpu_sim_cuda_smoke angelo_gpu_sim_hip_smoke_impl
#define angelo_gpu_sim_cuda_liquid angelo_gpu_sim_hip_liquid_impl
#define angelo_gpu_sim_cuda_erosion angelo_gpu_sim_hip_erosion_impl
#define angelo_gpu_sim_cuda_proctex angelo_gpu_sim_hip_proctex_impl
#define angelo_gpu_sim_cuda_mpm angelo_gpu_sim_hip_mpm_impl
#define angelo_gpu_sim_cuda_xpbd_strands angelo_gpu_sim_hip_xpbd_strands_impl
#define angelo_gpu_sim_cuda_crowd_rvo angelo_gpu_sim_hip_crowd_rvo_impl
#define angelo_gpu_sim_cuda_geodesic_voxel angelo_gpu_sim_hip_geodesic_voxel_impl
#define angelo_gpu_sim_cuda_retopo_smooth angelo_gpu_sim_hip_retopo_smooth_impl
#define angelo_gpu_sim_cuda_uv_pack angelo_gpu_sim_hip_uv_pack_impl
#define angelo_gpu_sim_cuda_proc_dag angelo_gpu_sim_hip_proc_dag_impl
#define angelo_gpu_sim_cuda_whitewater angelo_gpu_sim_hip_whitewater_impl
#define angelo_gpu_sim_cuda_pbr_dirty_tiles angelo_gpu_sim_hip_pbr_dirty_tiles_impl
#define angelo_gpu_sim_cuda_snow_tracks angelo_gpu_sim_hip_snow_tracks_impl
#define angelo_gpu_sim_cuda_apic_vtable angelo_gpu_sim_hip_apic_vtable_impl
#define angelo_gpu_sim_cuda_airflow_vtable angelo_gpu_sim_hip_airflow_vtable_impl
#define cudaMemcpyDeviceToDevice hipMemcpyDeviceToDevice

/* Guard out <cuda_runtime.h> inclusion inside gpu_sim_cuda.cu when building under HIP. */
#define ANGELO_GPUSIM_HIP_BUILD 1
#include "gpu_sim_cuda.cu"
#include "gpu_sim_apic_fluid_cuda.cu"
#include "gpu_sim_airflow_cuda.cu"

extern "C" {

static const AngeloGpuSimBackendVTable kHipVTable = {
    ANGELO_GPUSIM_VTABLE_ABI_VERSION,
    static_cast<uint32_t>(sizeof(AngeloGpuSimBackendVTable)),
    angelo_gpu_sim_hip_available_impl,
    angelo_gpu_sim_hip_purge_pool_impl,
    angelo_gpu_sim_hip_pool_stats_impl,
    angelo_gpu_sim_hip_smoke_impl,
    angelo_gpu_sim_hip_liquid_impl,
    angelo_gpu_sim_hip_erosion_impl,
    angelo_gpu_sim_hip_proctex_impl,
    angelo_gpu_sim_hip_mpm_impl,
    angelo_gpu_sim_hip_xpbd_strands_impl,
    angelo_gpu_sim_hip_crowd_rvo_impl,
    angelo_gpu_sim_hip_geodesic_voxel_impl,
    angelo_gpu_sim_hip_retopo_smooth_impl,
    angelo_gpu_sim_hip_uv_pack_impl,
    angelo_gpu_sim_hip_proc_dag_impl,
    angelo_gpu_sim_hip_whitewater_impl,
    angelo_gpu_sim_hip_pbr_dirty_tiles_impl,
    angelo_gpu_sim_hip_snow_tracks_impl,
};

ANGELO_GPUSIM_API const AngeloGpuSimBackendVTable *angelo_gpu_sim_hip_get_vtable_v3(void)
{
  return &kHipVTable;
}

ANGELO_GPUSIM_API const AngeloApicBackendVTable *angelo_gpu_sim_hip_get_apic_vtable_v1(void)
{
  return angelo_gpu_sim_hip_apic_vtable_impl();
}

ANGELO_GPUSIM_API const AngeloAirflowBackendVTable *angelo_gpu_sim_hip_get_airflow_vtable_v3(void)
{
  return angelo_gpu_sim_hip_airflow_vtable_impl();
}

#ifdef ANGELO_GPUSIM_HAS_HIP_STATIC
const AngeloGpuSimBackendVTable *angelo_gpu_sim_hip_get_vtable_static(void)
{
  return &kHipVTable;
}
const AngeloApicBackendVTable *angelo_gpu_sim_hip_get_apic_vtable_static(void)
{
  return angelo_gpu_sim_hip_apic_vtable_impl();
}
const AngeloAirflowBackendVTable *angelo_gpu_sim_hip_get_airflow_vtable_static(void)
{
  return angelo_gpu_sim_hip_airflow_vtable_impl();
}
#endif

}  // extern "C"

#endif  /* ANGELO_GPUSIM_HAS_HIP */
