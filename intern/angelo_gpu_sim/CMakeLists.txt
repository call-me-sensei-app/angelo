# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
#
# SPDX-License-Identifier: GPL-2.0-or-later

set(SRC
  angelo_gpu_sim_api.h
  angelo_apic_fluid_api.h
  angelo_airflow_api.h
  angelo_mars_forge_api.h
  angelo_mars_spatial_api.h
  angelo_jupiter_render_api.h
  angelo_jupiter_geom_api.h
  angelo_weight_inpaint_api.h
  gpu_sim_internal.h
  gpu_sim_apic_fluid_internal.h
  gpu_sim_airflow_internal.h
  gpu_sim_parallel.hh
  gpu_sim_cpu.cpp
  gpu_sim_ext_cpu.cpp
  gpu_sim_v31_cpu.cpp
  gpu_sim_v40_cpu.cpp
  gpu_sim_v41_cpu.cpp
  gpu_sim_apic_fluid.cpp
  gpu_sim_airflow.cpp
  gpu_sim_v40_brush_cpu.cpp
  gpu_sim_v40_brush_resolve_cpu.cpp
  gpu_sim_mars_forge.cpp
  gpu_sim_mars_spatial.cpp
  gpu_sim_jupiter_render.cpp
  gpu_sim_jupiter_geom.cpp
  gpu_sim_weight_inpaint_cpu.cpp
  gpu_sim_plugin_loader.cpp
)

set(_angelo_brush_srcs gpu_sim_v40_brush_cpu.cpp gpu_sim_v40_brush_resolve_cpu.cpp)
if(MSVC)
  if(CMAKE_CXX_COMPILER_ID STREQUAL "Clang")
    set_source_files_properties(${_angelo_brush_srcs} PROPERTIES COMPILE_OPTIONS "/fp:precise;/clang:-ffp-contract=off")
  else()
    set_source_files_properties(${_angelo_brush_srcs} PROPERTIES COMPILE_OPTIONS "/fp:precise")
  endif()
else()
  set_source_files_properties(${_angelo_brush_srcs} PROPERTIES COMPILE_OPTIONS "-ffp-contract=off;-fno-fast-math")
endif()

option(ANGELO_GPU_SIM_ENABLE_CUDA "Build optional CUDA GPU simulation backend when CUDAToolkit is available" OFF)
option(ANGELO_GPU_SIM_ENABLE_HIP "Build optional AMD HIP/ROCm GPU simulation companion plugin when HIP is available" OFF)
option(ANGELO_GPU_SIM_ENABLE_ONEAPI "Build optional Intel oneAPI/SYCL GPU simulation companion plugin when SYCL is available" OFF)

find_package(CUDAToolkit QUIET)

set(_angelo_gpusim_cuda_enabled FALSE)
set(_angelo_gpusim_cuda_obj "")
set(_angelo_gpusim_mars_cuda_obj "")
set(_angelo_gpusim_jupiter_render_cuda_obj "")
set(_angelo_gpusim_jupiter_geom_cuda_obj "")
set(_angelo_gpusim_apic_cuda_obj "")
set(_angelo_gpusim_airflow_cuda_obj "")

if(APPLE)
  list(APPEND SRC
    gpu_sim_metal_shaders.h
    gpu_sim_metal.mm
    gpu_sim_apic_fluid_metal_shaders.h
    gpu_sim_apic_fluid_metal.mm
    gpu_sim_airflow_metal_shaders.h
    gpu_sim_airflow_metal.mm
    gpu_sim_mars_metal_shaders.h
    gpu_sim_mars_metal.mm
    gpu_sim_jupiter_render_metal_shaders.h
    gpu_sim_jupiter_render_metal.mm
    gpu_sim_jupiter_geom_metal_shaders.h
    gpu_sim_jupiter_geom_metal.mm
  )
  set_source_files_properties(
    gpu_sim_metal.mm
    gpu_sim_apic_fluid_metal.mm
    gpu_sim_airflow_metal.mm
    gpu_sim_mars_metal.mm
    gpu_sim_jupiter_render_metal.mm
    gpu_sim_jupiter_geom_metal.mm
    PROPERTIES COMPILE_FLAGS "-fobjc-arc"
  )
elseif(ANGELO_GPU_SIM_ENABLE_CUDA AND CUDAToolkit_FOUND)
  set(_nvcc_bin "")
  if(DEFINED CUDA_NVCC_EXECUTABLE AND EXISTS "${CUDA_NVCC_EXECUTABLE}")
    set(_nvcc_bin "${CUDA_NVCC_EXECUTABLE}")
  elseif(DEFINED CUDAToolkit_NVCC_EXECUTABLE AND EXISTS "${CUDAToolkit_NVCC_EXECUTABLE}")
    set(_nvcc_bin "${CUDAToolkit_NVCC_EXECUTABLE}")
  endif()
  if(CMAKE_GENERATOR MATCHES "Visual Studio")
    file(GLOB _msvc_cl_list
      "C:/Program Files/Microsoft Visual Studio/2022/*/VC/Tools/MSVC/*/bin/Hostx64/x64/cl.exe"
      "C:/Program Files (x86)/Microsoft Visual Studio/2022/*/VC/Tools/MSVC/*/bin/Hostx64/x64/cl.exe"
    )
    list(SORT _msvc_cl_list ORDER DESCENDING)
    set(_msvc_cl "")
    if(_msvc_cl_list)
      list(GET _msvc_cl_list 0 _msvc_cl)
    endif()
    if(_nvcc_bin AND _msvc_cl)
      set(_angelo_gpusim_cuda_obj "${CMAKE_CURRENT_BINARY_DIR}/gpu_sim_cuda.obj")
      set(_nvcc_host_flags "/MD,/O2,/EHsc")
      foreach(_angelo_pair IN LISTS ANGELO_BUILD_PATH_MAP)
        string(REPLACE "=" ";" _angelo_parts "${_angelo_pair}")
        list(GET _angelo_parts 0 _angelo_from)
        file(TO_NATIVE_PATH "${_angelo_from}" _angelo_native)
        set(_nvcc_host_flags "${_nvcc_host_flags},/d1trimfile:${_angelo_native}")
      endforeach()
      add_custom_command(
        OUTPUT "${_angelo_gpusim_cuda_obj}"
        COMMAND "${_nvcc_bin}"
          -c -O3 -std=c++17
          -DANGELO_GPUSIM_HAS_CUDA=1
          -ccbin "${_msvc_cl}"
          -Xcompiler "${_nvcc_host_flags}"
          -gencode arch=compute_75,code=sm_75
          -gencode arch=compute_80,code=sm_80
          -gencode arch=compute_86,code=sm_86
          -gencode arch=compute_89,code=sm_89
          -gencode arch=compute_90,code=sm_90
          -gencode arch=compute_90,code=compute_90
          -I "${CMAKE_CURRENT_SOURCE_DIR}"
          "${CMAKE_CURRENT_SOURCE_DIR}/gpu_sim_cuda.cu"
          -o "${_angelo_gpusim_cuda_obj}"
        DEPENDS
          "${CMAKE_CURRENT_SOURCE_DIR}/gpu_sim_cuda.cu"
          "${CMAKE_CURRENT_SOURCE_DIR}/gpu_sim_internal.h"
          "${CMAKE_CURRENT_SOURCE_DIR}/angelo_gpu_sim_api.h"
        COMMENT "Compiling CUDA GPU simulation kernels (nvcc)"
        VERBATIM
      )
      # Run nvcc inside a Utility project so VS ClangCL's Directory.Build.targets
      # strips Clang's internal headers (vadefs.h #include_next) from cl.exe's INCLUDE.
      add_custom_target(bf_intern_angelo_gpu_sim_cuda_obj DEPENDS "${_angelo_gpusim_cuda_obj}")
      set(_angelo_gpusim_mars_cuda_obj "${CMAKE_CURRENT_BINARY_DIR}/gpu_sim_mars_cuda.obj")
      add_custom_command(
        OUTPUT "${_angelo_gpusim_mars_cuda_obj}"
        COMMAND "${_nvcc_bin}"
          -c -O3 -std=c++17
          -DANGELO_GPUSIM_HAS_CUDA=1
          -ccbin "${_msvc_cl}"
          -Xcompiler "${_nvcc_host_flags}"
          -gencode arch=compute_75,code=sm_75
          -gencode arch=compute_80,code=sm_80
          -gencode arch=compute_86,code=sm_86
          -gencode arch=compute_89,code=sm_89
          -gencode arch=compute_90,code=sm_90
          -gencode arch=compute_90,code=compute_90
          -I "${CMAKE_CURRENT_SOURCE_DIR}"
          "${CMAKE_CURRENT_SOURCE_DIR}/gpu_sim_mars_cuda.cu"
          -o "${_angelo_gpusim_mars_cuda_obj}"
        DEPENDS
          "${CMAKE_CURRENT_SOURCE_DIR}/gpu_sim_mars_cuda.cu"
          "${CMAKE_CURRENT_SOURCE_DIR}/angelo_mars_forge_api.h"
          "${CMAKE_CURRENT_SOURCE_DIR}/angelo_gpu_sim_api.h"
        COMMENT "Compiling CUDA Mars Forge/SDF/RPN silicon kernels (nvcc)"
        VERBATIM
      )
      add_custom_target(bf_intern_angelo_gpu_sim_mars_cuda_obj DEPENDS "${_angelo_gpusim_mars_cuda_obj}")
      set(_angelo_gpusim_jupiter_render_cuda_obj "${CMAKE_CURRENT_BINARY_DIR}/gpu_sim_jupiter_render_cuda.obj")
      add_custom_command(
        OUTPUT "${_angelo_gpusim_jupiter_render_cuda_obj}"
        COMMAND "${_nvcc_bin}"
          -c -O3 -std=c++17
          -DANGELO_GPUSIM_HAS_CUDA=1
          -ccbin "${_msvc_cl}"
          -Xcompiler "${_nvcc_host_flags}"
          -gencode arch=compute_75,code=sm_75
          -gencode arch=compute_80,code=sm_80
          -gencode arch=compute_86,code=sm_86
          -gencode arch=compute_89,code=sm_89
          -gencode arch=compute_90,code=sm_90
          -gencode arch=compute_90,code=compute_90
          -I "${CMAKE_CURRENT_SOURCE_DIR}"
          "${CMAKE_CURRENT_SOURCE_DIR}/gpu_sim_jupiter_render_cuda.cu"
          -o "${_angelo_gpusim_jupiter_render_cuda_obj}"
        DEPENDS
          "${CMAKE_CURRENT_SOURCE_DIR}/gpu_sim_jupiter_render_cuda.cu"
          "${CMAKE_CURRENT_SOURCE_DIR}/angelo_jupiter_render_api.h"
          "${CMAKE_CURRENT_SOURCE_DIR}/angelo_gpu_sim_api.h"
        COMMENT "Compiling CUDA JUPITER-01..03 Render silicon kernels (nvcc)"
        VERBATIM
      )
      add_custom_target(bf_intern_angelo_gpu_sim_jupiter_render_cuda_obj DEPENDS "${_angelo_gpusim_jupiter_render_cuda_obj}")
      set(_angelo_gpusim_jupiter_geom_cuda_obj "${CMAKE_CURRENT_BINARY_DIR}/gpu_sim_jupiter_geom_cuda.obj")
      add_custom_command(
        OUTPUT "${_angelo_gpusim_jupiter_geom_cuda_obj}"
        COMMAND "${_nvcc_bin}"
          -c -O3 -std=c++17
          -DANGELO_GPUSIM_HAS_CUDA=1
          -ccbin "${_msvc_cl}"
          -Xcompiler "${_nvcc_host_flags}"
          -gencode arch=compute_75,code=sm_75
          -gencode arch=compute_80,code=sm_80
          -gencode arch=compute_86,code=sm_86
          -gencode arch=compute_89,code=sm_89
          -gencode arch=compute_90,code=sm_90
          -gencode arch=compute_90,code=compute_90
          -I "${CMAKE_CURRENT_SOURCE_DIR}"
          "${CMAKE_CURRENT_SOURCE_DIR}/gpu_sim_jupiter_geom_cuda.cu"
          -o "${_angelo_gpusim_jupiter_geom_cuda_obj}"
        DEPENDS
          "${CMAKE_CURRENT_SOURCE_DIR}/gpu_sim_jupiter_geom_cuda.cu"
          "${CMAKE_CURRENT_SOURCE_DIR}/angelo_jupiter_geom_api.h"
          "${CMAKE_CURRENT_SOURCE_DIR}/angelo_gpu_sim_api.h"
        COMMENT "Compiling CUDA JUPITER-04..09 Geom/JIT/XPBD silicon kernels (nvcc)"
        VERBATIM
      )
      add_custom_target(bf_intern_angelo_gpu_sim_jupiter_geom_cuda_obj DEPENDS "${_angelo_gpusim_jupiter_geom_cuda_obj}")
      set(_angelo_gpusim_apic_cuda_obj "${CMAKE_CURRENT_BINARY_DIR}/gpu_sim_apic_fluid_cuda.obj")
      add_custom_command(
        OUTPUT "${_angelo_gpusim_apic_cuda_obj}"
        COMMAND "${_nvcc_bin}"
          -c -O3 -std=c++17
          -DANGELO_GPUSIM_HAS_CUDA=1
          -ccbin "${_msvc_cl}"
          -Xcompiler "${_nvcc_host_flags}"
          -gencode arch=compute_75,code=sm_75
          -gencode arch=compute_80,code=sm_80
          -gencode arch=compute_86,code=sm_86
          -gencode arch=compute_89,code=sm_89
          -gencode arch=compute_90,code=sm_90
          -gencode arch=compute_90,code=compute_90
          -I "${CMAKE_CURRENT_SOURCE_DIR}"
          "${CMAKE_CURRENT_SOURCE_DIR}/gpu_sim_apic_fluid_cuda.cu"
          -o "${_angelo_gpusim_apic_cuda_obj}"
        DEPENDS
          "${CMAKE_CURRENT_SOURCE_DIR}/gpu_sim_apic_fluid_cuda.cu"
          "${CMAKE_CURRENT_SOURCE_DIR}/angelo_apic_fluid_api.h"
          "${CMAKE_CURRENT_SOURCE_DIR}/gpu_sim_apic_fluid_internal.h"
          "${CMAKE_CURRENT_SOURCE_DIR}/angelo_gpu_sim_api.h"
        COMMENT "Compiling CUDA Sparse-Tiled APIC Liquid & BFECC Steam kernels (nvcc)"
        VERBATIM
      )
      add_custom_target(bf_intern_angelo_gpu_sim_apic_cuda_obj DEPENDS "${_angelo_gpusim_apic_cuda_obj}")
      set(_angelo_gpusim_airflow_cuda_obj "${CMAKE_CURRENT_BINARY_DIR}/gpu_sim_airflow_cuda.obj")
      add_custom_command(
        OUTPUT "${_angelo_gpusim_airflow_cuda_obj}"
        COMMAND "${_nvcc_bin}"
          -c -O3 -std=c++17
          -DANGELO_GPUSIM_HAS_CUDA=1
          -ccbin "${_msvc_cl}"
          -Xcompiler "${_nvcc_host_flags}"
          -gencode arch=compute_75,code=sm_75
          -gencode arch=compute_80,code=sm_80
          -gencode arch=compute_86,code=sm_86
          -gencode arch=compute_89,code=sm_89
          -gencode arch=compute_90,code=sm_90
          -gencode arch=compute_90,code=compute_90
          -I "${CMAKE_CURRENT_SOURCE_DIR}"
          "${CMAKE_CURRENT_SOURCE_DIR}/gpu_sim_airflow_cuda.cu"
          -o "${_angelo_gpusim_airflow_cuda_obj}"
        DEPENDS
          "${CMAKE_CURRENT_SOURCE_DIR}/gpu_sim_airflow_cuda.cu"
          "${CMAKE_CURRENT_SOURCE_DIR}/angelo_airflow_api.h"
          "${CMAKE_CURRENT_SOURCE_DIR}/gpu_sim_airflow_internal.h"
          "${CMAKE_CURRENT_SOURCE_DIR}/angelo_gpu_sim_api.h"
        COMMENT "Compiling CUDA Coupled Airflow kernels (nvcc)"
        VERBATIM
      )
      add_custom_target(bf_intern_angelo_gpu_sim_airflow_cuda_obj DEPENDS "${_angelo_gpusim_airflow_cuda_obj}")
      set(_angelo_gpusim_cuda_enabled TRUE)
    endif()
  else()
    if(NOT CMAKE_CUDA_COMPILER AND _nvcc_bin)
      set(CMAKE_CUDA_COMPILER "${_nvcc_bin}" CACHE FILEPATH "" FORCE)
    endif()
    if(NOT CMAKE_CUDA_HOST_COMPILER AND CMAKE_CXX_COMPILER)
      set(CMAKE_CUDA_HOST_COMPILER "${CMAKE_CXX_COMPILER}" CACHE FILEPATH "" FORCE)
    endif()
    if(NOT CMAKE_CUDA_ARCHITECTURES)
      set(CMAKE_CUDA_ARCHITECTURES "75;80;86;89;90" CACHE STRING "" FORCE)
    endif()
    enable_language(CUDA)
    list(APPEND SRC
      gpu_sim_cuda.cu
      gpu_sim_apic_fluid_cuda.cu
      gpu_sim_airflow_cuda.cu
      gpu_sim_mars_cuda.cu
      gpu_sim_jupiter_render_cuda.cu
      gpu_sim_jupiter_geom_cuda.cu
    )
    set(_angelo_gpusim_cuda_enabled TRUE)
  endif()
endif()

add_library(bf_intern_angelo_gpu_sim SHARED "${SRC}")
target_compile_features(bf_intern_angelo_gpu_sim PRIVATE cxx_std_17)
target_link_libraries(bf_intern_angelo_gpu_sim PRIVATE bf::dependencies::eigen)
blender_source_group(bf_intern_angelo_gpu_sim "${SRC}")

if(APPLE)
  target_link_libraries(bf_intern_angelo_gpu_sim PRIVATE
    "-framework Metal"
    "-framework Foundation"
  )
  set_target_properties(bf_intern_angelo_gpu_sim PROPERTIES
    XCODE_ATTRIBUTE_SKIP_INSTALL "YES"
    XCODE_ATTRIBUTE_INSTALL_PATH ""
  )
elseif(UNIX)
  target_link_libraries(bf_intern_angelo_gpu_sim PRIVATE pthread m dl)
endif()

if(NOT APPLE AND _angelo_gpusim_cuda_enabled)
  target_compile_definitions(bf_intern_angelo_gpu_sim PRIVATE ANGELO_GPUSIM_HAS_CUDA=1)
  if(_angelo_gpusim_cuda_obj)
    add_dependencies(bf_intern_angelo_gpu_sim bf_intern_angelo_gpu_sim_cuda_obj)
    target_link_libraries(bf_intern_angelo_gpu_sim PRIVATE "${_angelo_gpusim_cuda_obj}")
  endif()
  if(_angelo_gpusim_mars_cuda_obj)
    add_dependencies(bf_intern_angelo_gpu_sim bf_intern_angelo_gpu_sim_mars_cuda_obj)
    target_link_libraries(bf_intern_angelo_gpu_sim PRIVATE "${_angelo_gpusim_mars_cuda_obj}")
  endif()
  if(_angelo_gpusim_jupiter_render_cuda_obj)
    add_dependencies(bf_intern_angelo_gpu_sim bf_intern_angelo_gpu_sim_jupiter_render_cuda_obj)
    target_link_libraries(bf_intern_angelo_gpu_sim PRIVATE "${_angelo_gpusim_jupiter_render_cuda_obj}")
  endif()
  if(_angelo_gpusim_jupiter_geom_cuda_obj)
    add_dependencies(bf_intern_angelo_gpu_sim bf_intern_angelo_gpu_sim_jupiter_geom_cuda_obj)
    target_link_libraries(bf_intern_angelo_gpu_sim PRIVATE "${_angelo_gpusim_jupiter_geom_cuda_obj}")
  endif()
  if(_angelo_gpusim_apic_cuda_obj)
    add_dependencies(bf_intern_angelo_gpu_sim bf_intern_angelo_gpu_sim_apic_cuda_obj)
    target_link_libraries(bf_intern_angelo_gpu_sim PRIVATE "${_angelo_gpusim_apic_cuda_obj}")
  endif()
  if(_angelo_gpusim_airflow_cuda_obj)
    add_dependencies(bf_intern_angelo_gpu_sim bf_intern_angelo_gpu_sim_airflow_cuda_obj)
    target_link_libraries(bf_intern_angelo_gpu_sim PRIVATE "${_angelo_gpusim_airflow_cuda_obj}")
  endif()
  if(NOT _angelo_gpusim_cuda_obj)
    set_target_properties(bf_intern_angelo_gpu_sim PROPERTIES
      CUDA_STANDARD 17
      CUDA_STANDARD_REQUIRED ON
      CUDA_ARCHITECTURES "${CMAKE_CUDA_ARCHITECTURES}"
    )
    if(UNIX)
      foreach(_angelo_pair IN LISTS ANGELO_BUILD_PATH_MAP)
        target_compile_options(bf_intern_angelo_gpu_sim PRIVATE
          $<$<COMPILE_LANGUAGE:CUDA>:-Xcompiler=-ffile-prefix-map=${_angelo_pair}>
        )
      endforeach()
    endif()
  endif()
  find_library(_angelo_gpusim_cudart_static
    NAMES cudart_static
    HINTS
      "${CUDAToolkit_LIBRARY_DIR}"
      "${CUDA_TOOLKIT_ROOT_DIR}/lib/x64"
      "${CUDA_TOOLKIT_ROOT_DIR}/lib64"
      "${CUDA_TOOLKIT_ROOT_DIR}/lib"
  )
  if(_angelo_gpusim_cudart_static)
    target_link_libraries(bf_intern_angelo_gpu_sim PRIVATE "${_angelo_gpusim_cudart_static}")
  elseif(TARGET CUDA::cudart_static)
    target_link_libraries(bf_intern_angelo_gpu_sim PRIVATE CUDA::cudart_static)
  else()
    target_link_libraries(bf_intern_angelo_gpu_sim PRIVATE CUDA::cudart)
  endif()
endif()

set(_angelo_prefix_flags "")
if(ANGELO_MAP_BUILD_PATHS AND ANGELO_BUILD_PATH_MAP)
  foreach(_angelo_pair IN LISTS ANGELO_BUILD_PATH_MAP)
    list(APPEND _angelo_prefix_flags "-ffile-prefix-map=${_angelo_pair}")
  endforeach()
endif()

# Optional AMD HIP/ROCm companion DSO (dynamically loaded at runtime; zero hard dep on non-AMD systems).
if(NOT APPLE AND ANGELO_GPU_SIM_ENABLE_HIP)
  find_package(HIP QUIET)
  if(HIP_FOUND AND HIP_HIPCC_EXECUTABLE)
    set(_hip_out "${CMAKE_CURRENT_BINARY_DIR}/${CMAKE_SHARED_LIBRARY_PREFIX}bf_intern_angelo_gpu_sim_hip${CMAKE_SHARED_LIBRARY_SUFFIX}")
    set(_hip_arch_flags "")
    if(DEFINED CYCLES_HIP_BINARIES_ARCH)
      foreach(_arch ${CYCLES_HIP_BINARIES_ARCH})
        list(APPEND _hip_arch_flags "--offload-arch=${_arch}")
      endforeach()
    endif()
    set(_hip_plat_flags -shared -O3 -std=c++17)
    set(_hip_post_rpath_cmd "")
    if(UNIX)
      list(APPEND _hip_plat_flags -fPIC "-Wl,-rpath,$ORIGIN")
      find_program(_angelo_patchelf patchelf)
      if(_angelo_patchelf)
        set(_hip_post_rpath_cmd COMMAND "${_angelo_patchelf}" --set-rpath "$ORIGIN" "${_hip_out}")
      endif()
    endif()
    add_custom_command(
      OUTPUT "${_hip_out}"
      COMMAND "${HIP_HIPCC_EXECUTABLE}"
        ${_hip_plat_flags}
        ${_angelo_prefix_flags}
        -DANGELO_GPUSIM_HAS_HIP=1
        ${_hip_arch_flags}
        -I "${CMAKE_CURRENT_SOURCE_DIR}"
        "${CMAKE_CURRENT_SOURCE_DIR}/gpu_sim_hip.hip"
        -o "${_hip_out}"
      ${_hip_post_rpath_cmd}
      DEPENDS
        "${CMAKE_CURRENT_SOURCE_DIR}/gpu_sim_hip.hip"
        "${CMAKE_CURRENT_SOURCE_DIR}/gpu_sim_cuda.cu"
        "${CMAKE_CURRENT_SOURCE_DIR}/gpu_sim_apic_fluid_cuda.cu"
        "${CMAKE_CURRENT_SOURCE_DIR}/gpu_sim_airflow_cuda.cu"
        "${CMAKE_CURRENT_SOURCE_DIR}/angelo_gpu_sim_api.h"
        "${CMAKE_CURRENT_SOURCE_DIR}/angelo_apic_fluid_api.h"
        "${CMAKE_CURRENT_SOURCE_DIR}/angelo_airflow_api.h"
        "${CMAKE_CURRENT_SOURCE_DIR}/gpu_sim_internal.h"
        "${CMAKE_CURRENT_SOURCE_DIR}/gpu_sim_apic_fluid_internal.h"
        "${CMAKE_CURRENT_SOURCE_DIR}/gpu_sim_airflow_internal.h"
      COMMENT "Building AMD HIP companion plugin bf_intern_angelo_gpu_sim_hip"
      VERBATIM
    )
    add_custom_target(bf_intern_angelo_gpu_sim_hip ALL DEPENDS "${_hip_out}")
    set_target_properties(bf_intern_angelo_gpu_sim_hip PROPERTIES ANGELO_PLUGIN_OUTPUT "${_hip_out}")
  endif()
endif()

# Optional Intel oneAPI/SYCL companion DSO (dynamically loaded at runtime; zero hard dep on non-Intel systems).
if(NOT APPLE AND ANGELO_GPU_SIM_ENABLE_ONEAPI)
  find_package(SYCL QUIET)
  if(SYCL_FOUND AND SYCL_COMPILER)
    set(_oa_out "${CMAKE_CURRENT_BINARY_DIR}/${CMAKE_SHARED_LIBRARY_PREFIX}bf_intern_angelo_gpu_sim_oneapi${CMAKE_SHARED_LIBRARY_SUFFIX}")
    set(_oa_plat_flags -fsycl -fsycl-targets=spir64 -shared -O3 -std=c++17)
    if(UNIX)
      list(APPEND _oa_plat_flags -fPIC "-Wl,-rpath,$ORIGIN")
    endif()
    add_custom_command(
      OUTPUT "${_oa_out}"
      COMMAND "${SYCL_COMPILER}"
        ${_oa_plat_flags}
        ${_angelo_prefix_flags}
        -DANGELO_GPUSIM_HAS_ONEAPI=1
        -I "${CMAKE_CURRENT_SOURCE_DIR}"
        "${CMAKE_CURRENT_SOURCE_DIR}/gpu_sim_oneapi.cpp"
        -o "${_oa_out}"
      DEPENDS
        "${CMAKE_CURRENT_SOURCE_DIR}/gpu_sim_oneapi.cpp"
        "${CMAKE_CURRENT_SOURCE_DIR}/angelo_gpu_sim_api.h"
        "${CMAKE_CURRENT_SOURCE_DIR}/angelo_apic_fluid_api.h"
        "${CMAKE_CURRENT_SOURCE_DIR}/angelo_airflow_api.h"
        "${CMAKE_CURRENT_SOURCE_DIR}/gpu_sim_internal.h"
        "${CMAKE_CURRENT_SOURCE_DIR}/gpu_sim_apic_fluid_internal.h"
        "${CMAKE_CURRENT_SOURCE_DIR}/gpu_sim_airflow_internal.h"
      COMMENT "Building Intel oneAPI/SYCL companion plugin bf_intern_angelo_gpu_sim_oneapi"
      VERBATIM
    )
    add_custom_target(bf_intern_angelo_gpu_sim_oneapi ALL DEPENDS "${_oa_out}")
    set_target_properties(bf_intern_angelo_gpu_sim_oneapi PROPERTIES ANGELO_PLUGIN_OUTPUT "${_oa_out}")
  endif()
endif()
