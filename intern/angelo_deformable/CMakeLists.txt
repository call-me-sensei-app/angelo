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

# ==================== v4.1.0 EXACT IPC CLOTH, VOLUMETRIC SOFT-BODY & COSSERAT HAIR ====================
# MIT / Apache-2.0 Physika cloth/soft-body/hair solver compiled directly into bf_intern_angelo_deformable
# with Apple Metal (macOS arm64), dynamic NVIDIA CUDA (Windows/Linux when CUDAToolkit + NVRTC available),
# and full deterministic multi-threaded C++20 CPU fallback across macOS, Windows, and Linux.
set(_ipc_root "${CMAKE_CURRENT_SOURCE_DIR}/ipc_cloth")
set(_ipc_src
  "${_ipc_root}/src/solver.cpp"
  "${_ipc_root}/src/api.cpp"
  "${_ipc_root}/src/hair/hair.cpp"
)
set(_ipc_has_card FALSE)
set(_ipc_card_deps "")

if(APPLE)
  set(_ipc_metal_cpp "${CMAKE_CURRENT_BINARY_DIR}/ipc_cloth_metal_src.cpp")
  add_custom_command(
    OUTPUT "${_ipc_metal_cpp}"
    COMMAND "${CMAKE_COMMAND}" "-DCARD_DIR=${_ipc_root}/src/card" "-DOUT=${_ipc_metal_cpp}"
      -P "${_ipc_root}/tools/embed_metal_src.cmake"
    DEPENDS
      "${_ipc_root}/src/card/kernels.metal"
      "${_ipc_root}/src/card/metal.h"
      "${_ipc_root}/src/card/kernels.cu"
      "${_ipc_root}/src/card/layout.h"
      "${_ipc_root}/tools/embed_metal_src.cmake"
    COMMENT "Bundling Exact IPC Metal cloth & soft-body shaders"
    VERBATIM
  )
  list(APPEND _ipc_src "${_ipc_metal_cpp}" "${_ipc_root}/src/card/apple.mm")
  set_source_files_properties("${_ipc_root}/src/card/apple.mm" PROPERTIES
    COMPILE_FLAGS "-fobjc-arc"
  )
  set(_ipc_has_card TRUE)
elseif(ANGELO_DEFORMABLE_ENABLE_CUDA AND CUDAToolkit_FOUND)
  unset(_ipc_nvrtc)
  unset(_ipc_nvrtc CACHE)
  if(WIN32)
    file(GLOB _ipc_nvrtc_hits
      "${CUDAToolkit_BIN_DIR}/nvrtc64_*.dll"
      "${CUDA_TOOLKIT_ROOT_DIR}/bin/nvrtc64_*.dll"
      "${CUDAToolkit_LIBRARY_DIR}/../bin/nvrtc64_*.dll"
    )
    if(_ipc_nvrtc_hits)
      list(SORT _ipc_nvrtc_hits ORDER DESCENDING)
      list(GET _ipc_nvrtc_hits 0 _ipc_nvrtc)
    endif()
  else()
    find_library(_ipc_nvrtc
      NAMES libnvrtc.so.12 libnvrtc.so.11.2 libnvrtc.so nvrtc
      HINTS
        "${CUDAToolkit_LIBRARY_DIR}"
        "${CUDA_TOOLKIT_ROOT_DIR}/lib64"
        "${CUDA_TOOLKIT_ROOT_DIR}/lib"
    )
  endif()
  if(_ipc_nvrtc AND EXISTS "${_ipc_nvrtc}")
    add_executable(angelo_ipc_ptx "${_ipc_root}/src/card/ptx.cpp")
    target_compile_features(angelo_ipc_ptx PRIVATE cxx_std_17)
    if(UNIX)
      target_link_libraries(angelo_ipc_ptx PRIVATE "${CMAKE_DL_LIBS}")
    endif()
    set(_ipc_cuda_dir "${CMAKE_CURRENT_BINARY_DIR}/ipc_cuda")
    file(MAKE_DIRECTORY "${_ipc_cuda_dir}")
    set(_ipc_cuda_kinds 75 80 86 89 90)
    set(_ipc_cloth_from
      "${_ipc_root}/src/card/kernels.cu"
      "${_ipc_root}/src/card/layout.h"
      "${_ipc_root}/src/card/step.inc"
    )
    set(_ipc_hair_from
      "${_ipc_root}/src/hair/hair.cu"
      "${_ipc_root}/src/hair/strand.h"
      "${_ipc_root}/src/hair/stages.h"
    )
    set(_ipc_cloth_in "${_ipc_root}/src/card")
    set(_ipc_hair_in "${_ipc_root}/src/hair")
    foreach(_ipc_what cloth hair)
      set(_ipc_k_out "${_ipc_cuda_dir}/${_ipc_what}_kernels.cpp")
      add_custom_command(
        OUTPUT "${_ipc_k_out}"
        COMMAND angelo_ipc_ptx "${_ipc_nvrtc}" "${_ipc_${_ipc_what}_in}" "${_ipc_k_out}" "${_ipc_what}" ${_ipc_cuda_kinds}
        DEPENDS angelo_ipc_ptx ${_ipc_${_ipc_what}_from}
        COMMENT "Generating Exact IPC CUDA PTX for ${_ipc_what}"
        VERBATIM
      )
      list(APPEND _ipc_src "${_ipc_k_out}")
      foreach(_ipc_kind ${_ipc_cuda_kinds})
        set(_ipc_sm_out "${_ipc_cuda_dir}/${_ipc_what}_${_ipc_kind}.cpp")
        add_custom_command(
          OUTPUT "${_ipc_sm_out}"
          COMMAND angelo_ipc_ptx "${_ipc_nvrtc}" "${_ipc_${_ipc_what}_in}" "${_ipc_sm_out}" "${_ipc_what}" "sm_${_ipc_kind}"
          DEPENDS angelo_ipc_ptx ${_ipc_${_ipc_what}_from}
          COMMENT "Generating Exact IPC CUDA sm_${_ipc_kind} CUBIN for ${_ipc_what}"
          VERBATIM
        )
        list(APPEND _ipc_src "${_ipc_sm_out}")
      endforeach()
    endforeach()
    set(_ipc_has_card TRUE)
  endif()
endif()

add_library(bf_intern_angelo_ipc_cloth_obj OBJECT "${_ipc_src}")
set_target_properties(bf_intern_angelo_ipc_cloth_obj PROPERTIES POSITION_INDEPENDENT_CODE ON)
target_compile_features(bf_intern_angelo_ipc_cloth_obj PRIVATE cxx_std_20)
target_include_directories(bf_intern_angelo_ipc_cloth_obj
  PUBLIC "${_ipc_root}/include"
  PRIVATE "${_ipc_root}/src" "${_ipc_root}/src/card"
)
if(_ipc_has_card)
  target_compile_definitions(bf_intern_angelo_ipc_cloth_obj PRIVATE CARD=1)
endif()
if(WIN32)
  target_compile_definitions(bf_intern_angelo_ipc_cloth_obj PRIVATE _USE_MATH_DEFINES)
endif()
if(MSVC)
  target_compile_options(bf_intern_angelo_ipc_cloth_obj PRIVATE /wd4244 /wd4267 /wd4305 /wd4996 /wd4100 /wd4458)
  if(CMAKE_CXX_COMPILER_ID MATCHES "Clang")
    target_compile_options(bf_intern_angelo_ipc_cloth_obj PRIVATE
      /clang:-fno-math-errno
      -Wno-sign-compare
      -Wno-missing-field-initializers
      -Wno-unused-parameter
      -Wno-unused-variable
      -Wno-unused-but-set-variable
      -Wno-unused-function
      -Wno-shadow
      -Wno-parentheses
      -Wno-reorder
      -Wno-narrowing
      -Wno-switch
    )
  endif()
else()
  target_compile_options(bf_intern_angelo_ipc_cloth_obj PRIVATE
    -fopenmp-simd
    -fno-math-errno
    -Wno-sign-compare
    -Wno-missing-field-initializers
    -Wno-unused-parameter
    -Wno-unused-variable
    -Wno-unused-but-set-variable
    -Wno-unused-function
    -Wno-shadow
    -Wno-parentheses
    -Wno-reorder
    -Wno-narrowing
    -Wno-switch
  )
endif()
target_sources(bf_intern_angelo_deformable PRIVATE $<TARGET_OBJECTS:bf_intern_angelo_ipc_cloth_obj>)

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
