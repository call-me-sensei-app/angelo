# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
#
# SPDX-License-Identifier: GPL-2.0-or-later

set(SRC
  angelo_deformable_api.h
  deformable_internal.h
  deformable_plugin.h
  deformable_meshlet_knn.h
  drape_constraints.h
  deformable_cpu.cpp
  deformable_multilayer.cpp
  deformable_plugin_loader.cpp
)

option(ANGELO_DEFORMABLE_ENABLE_CUDA "Build optional CUDA deformable backend when CUDAToolkit is available" OFF)
option(ANGELO_DEFORMABLE_ENABLE_HIP "Build optional AMD HIP/ROCm deformable companion plugin when HIP is available" OFF)
option(ANGELO_DEFORMABLE_ENABLE_ONEAPI "Build optional Intel oneAPI/SYCL deformable companion plugin when SYCL is available" OFF)

find_package(CUDAToolkit QUIET)

set(_angelo_def_cuda_enabled FALSE)
set(_angelo_def_cuda_obj "")

if(APPLE)
  list(APPEND SRC
    deformable_metal_shaders.h
    deformable_metal.mm
  )
  set_source_files_properties(deformable_metal.mm PROPERTIES
    COMPILE_FLAGS "-fobjc-arc"
  )
elseif(ANGELO_DEFORMABLE_ENABLE_CUDA AND CUDAToolkit_FOUND)
  set(_nvcc_bin "")
  if(DEFINED CUDA_NVCC_EXECUTABLE AND EXISTS "${CUDA_NVCC_EXECUTABLE}")
    set(_nvcc_bin "${CUDA_NVCC_EXECUTABLE}")
  elseif(DEFINED CUDAToolkit_NVCC_EXECUTABLE AND EXISTS "${CUDAToolkit_NVCC_EXECUTABLE}")
    set(_nvcc_bin "${CUDAToolkit_NVCC_EXECUTABLE}")
  endif()
  if(CMAKE_GENERATOR MATCHES "Visual Studio")
    # Visual Studio + ClangCL cannot use CMake's enable_language(CUDA); compile via nvcc + MSVC cl.exe.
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
      set(_angelo_def_cuda_obj "${CMAKE_CURRENT_BINARY_DIR}/deformable_cuda.obj")
      set(_nvcc_host_flags "/MD,/O2,/EHsc")
      foreach(_angelo_pair IN LISTS ANGELO_BUILD_PATH_MAP)
        string(REPLACE "=" ";" _angelo_parts "${_angelo_pair}")
        list(GET _angelo_parts 0 _angelo_from)
        file(TO_NATIVE_PATH "${_angelo_from}" _angelo_native)
        set(_nvcc_host_flags "${_nvcc_host_flags},/d1trimfile:${_angelo_native}")
      endforeach()
      add_custom_command(
        OUTPUT "${_angelo_def_cuda_obj}"
        COMMAND "${_nvcc_bin}"
          -c -O3 -std=c++17
          -DANGELO_DEF_HAS_CUDA=1
          -ccbin "${_msvc_cl}"
          -Xcompiler "${_nvcc_host_flags}"
          -gencode arch=compute_75,code=sm_75
          -gencode arch=compute_80,code=sm_80
          -gencode arch=compute_86,code=sm_86
          -gencode arch=compute_89,code=sm_89
          -gencode arch=compute_90,code=sm_90
          -gencode arch=compute_90,code=compute_90
          -I "${CMAKE_CURRENT_SOURCE_DIR}"
          "${CMAKE_CURRENT_SOURCE_DIR}/deformable_cuda.cu"
          -o "${_angelo_def_cuda_obj}"
        DEPENDS
          "${CMAKE_CURRENT_SOURCE_DIR}/deformable_cuda.cu"
          "${CMAKE_CURRENT_SOURCE_DIR}/deformable_internal.h"
          "${CMAKE_CURRENT_SOURCE_DIR}/angelo_deformable_api.h"
          "${CMAKE_CURRENT_SOURCE_DIR}/deformable_meshlet_knn.h"
        COMMENT "Compiling CUDA deformable kernels (nvcc)"
        VERBATIM
      )
      # Run nvcc inside a Utility project so VS ClangCL's Directory.Build.targets
      # strips Clang's internal headers (vadefs.h #include_next) from cl.exe's INCLUDE.
      add_custom_target(bf_intern_angelo_deformable_cuda_obj DEPENDS "${_angelo_def_cuda_obj}")
      set(_angelo_def_cuda_enabled TRUE)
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
    list(APPEND SRC deformable_cuda.cu)
    set(_angelo_def_cuda_enabled TRUE)
  endif()
endif()

add_library(bf_intern_angelo_deformable SHARED "${SRC}")
target_compile_features(bf_intern_angelo_deformable PRIVATE cxx_std_17)
blender_source_group(bf_intern_angelo_deformable "${SRC}")

if(APPLE)
  target_link_libraries(bf_intern_angelo_deformable PRIVATE
    "-framework Metal"
    "-framework MetalPerformanceShaders"
    "-framework Foundation"
    "-framework Accelerate"
  )
  set_target_properties(bf_intern_angelo_deformable PROPERTIES
    XCODE_ATTRIBUTE_SKIP_INSTALL "YES"
    XCODE_ATTRIBUTE_INSTALL_PATH ""
  )
elseif(UNIX)
  target_link_libraries(bf_intern_angelo_deformable PRIVATE pthread m dl)
endif()
if(NOT APPLE AND _angelo_def_cuda_enabled)
  target_compile_definitions(bf_intern_angelo_deformable PRIVATE ANGELO_DEF_HAS_CUDA=1)
  if(_angelo_def_cuda_obj)
    add_dependencies(bf_intern_angelo_deformable bf_intern_angelo_deformable_cuda_obj)
    target_link_libraries(bf_intern_angelo_deformable PRIVATE "${_angelo_def_cuda_obj}")
  else()
    set_target_properties(bf_intern_angelo_deformable PROPERTIES CUDA_ARCHITECTURES "75;80;86;89;90")
    if(UNIX)
      foreach(_angelo_pair IN LISTS ANGELO_BUILD_PATH_MAP)
        target_compile_options(bf_intern_angelo_deformable PRIVATE
          $<$<COMPILE_LANGUAGE:CUDA>:-Xcompiler=-ffile-prefix-map=${_angelo_pair}>
        )
      endforeach()
    endif()
  endif()
  find_library(_angelo_def_cudart_static
    NAMES cudart_static
    HINTS
      "${CUDAToolkit_LIBRARY_DIR}"
      "${CUDA_TOOLKIT_ROOT_DIR}/lib/x64"
      "${CUDA_TOOLKIT_ROOT_DIR}/lib64"
      "${CUDA_TOOLKIT_ROOT_DIR}/lib"
  )
  if(_angelo_def_cudart_static)
    target_link_libraries(bf_intern_angelo_deformable PRIVATE "${_angelo_def_cudart_static}")
  elseif(TARGET CUDA::cudart_static)
    target_link_libraries(bf_intern_angelo_deformable PRIVATE CUDA::cudart_static)
  else()
    target_link_libraries(bf_intern_angelo_deformable PRIVATE CUDA::cudart)
  endif()
endif()

set(_angelo_prefix_flags "")
if(ANGELO_MAP_BUILD_PATHS AND ANGELO_BUILD_PATH_MAP)
  foreach(_angelo_pair IN LISTS ANGELO_BUILD_PATH_MAP)
    list(APPEND _angelo_prefix_flags "-ffile-prefix-map=${_angelo_pair}")
  endforeach()
endif()

if(NOT APPLE AND ANGELO_DEFORMABLE_ENABLE_HIP)
  find_package(HIP QUIET)
  if(HIP_FOUND AND HIP_HIPCC_EXECUTABLE)
    set(_hip_out "${CMAKE_CURRENT_BINARY_DIR}/${CMAKE_SHARED_LIBRARY_PREFIX}bf_intern_angelo_deformable_hip${CMAKE_SHARED_LIBRARY_SUFFIX}")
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
        -DANGELO_DEF_HAS_HIP=1
        ${_hip_arch_flags}
        -I "${CMAKE_CURRENT_SOURCE_DIR}"
        "${CMAKE_CURRENT_SOURCE_DIR}/deformable_hip.hip"
        -o "${_hip_out}"
      ${_hip_post_rpath_cmd}
      DEPENDS
        "${CMAKE_CURRENT_SOURCE_DIR}/deformable_hip.hip"
        "${CMAKE_CURRENT_SOURCE_DIR}/angelo_deformable_api.h"
        "${CMAKE_CURRENT_SOURCE_DIR}/deformable_plugin.h"
      COMMENT "Building AMD HIP companion plugin bf_intern_angelo_deformable_hip"
      VERBATIM
    )
    add_custom_target(bf_intern_angelo_deformable_hip ALL DEPENDS "${_hip_out}")
    set_target_properties(bf_intern_angelo_deformable_hip PROPERTIES ANGELO_PLUGIN_OUTPUT "${_hip_out}")
  endif()
endif()

if(NOT APPLE AND ANGELO_DEFORMABLE_ENABLE_ONEAPI)
  find_package(SYCL QUIET)
  if(SYCL_FOUND AND SYCL_COMPILER)
    set(_oa_out "${CMAKE_CURRENT_BINARY_DIR}/${CMAKE_SHARED_LIBRARY_PREFIX}bf_intern_angelo_deformable_oneapi${CMAKE_SHARED_LIBRARY_SUFFIX}")
    set(_oa_plat_flags -fsycl -fsycl-targets=spir64 -shared -O3 -std=c++17)
    if(UNIX)
      list(APPEND _oa_plat_flags -fPIC "-Wl,-rpath,$ORIGIN")
    endif()
    add_custom_command(
      OUTPUT "${_oa_out}"
      COMMAND "${SYCL_COMPILER}"
        ${_oa_plat_flags}
        ${_angelo_prefix_flags}
        -DANGELO_DEF_HAS_ONEAPI=1
        -I "${CMAKE_CURRENT_SOURCE_DIR}"
        "${CMAKE_CURRENT_SOURCE_DIR}/deformable_oneapi.cpp"
        -o "${_oa_out}"
      DEPENDS
        "${CMAKE_CURRENT_SOURCE_DIR}/deformable_oneapi.cpp"
        "${CMAKE_CURRENT_SOURCE_DIR}/angelo_deformable_api.h"
        "${CMAKE_CURRENT_SOURCE_DIR}/deformable_plugin.h"
      COMMENT "Building Intel oneAPI/SYCL companion plugin bf_intern_angelo_deformable_oneapi"
      VERBATIM
    )
    add_custom_target(bf_intern_angelo_deformable_oneapi ALL DEPENDS "${_oa_out}")
    set_target_properties(bf_intern_angelo_deformable_oneapi PROPERTIES ANGELO_PLUGIN_OUTPUT "${_oa_out}")
  endif()
endif()
