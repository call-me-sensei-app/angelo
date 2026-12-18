# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
#
# SPDX-License-Identifier: GPL-2.0-or-later

set(SRC
  angelo_gpu_sim_api.h
  gpu_sim_cpu.cpp
  gpu_sim_ext_cpu.cpp
)

option(ANGELO_GPU_SIM_ENABLE_CUDA "Build optional CUDA GPU simulation backend when CUDAToolkit is available" OFF)
find_package(CUDAToolkit QUIET)

if(APPLE)
  list(APPEND SRC
    gpu_sim_metal_shaders.h
    gpu_sim_metal.mm
  )
  set_source_files_properties(gpu_sim_metal.mm PROPERTIES
    COMPILE_FLAGS "-fobjc-arc"
  )
elseif(ANGELO_GPU_SIM_ENABLE_CUDA AND CUDAToolkit_FOUND)
  enable_language(CUDA)
  list(APPEND SRC gpu_sim_cuda.cu)
endif()

add_library(bf_intern_angelo_gpu_sim SHARED "${SRC}")
target_compile_features(bf_intern_angelo_gpu_sim PRIVATE cxx_std_17)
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
  target_link_libraries(bf_intern_angelo_gpu_sim PRIVATE pthread m)
endif()

if(NOT APPLE AND ANGELO_GPU_SIM_ENABLE_CUDA AND CUDAToolkit_FOUND)
  target_compile_definitions(bf_intern_angelo_gpu_sim PRIVATE ANGELO_GPUSIM_HAS_CUDA=1)
  if(TARGET CUDA::cudart_static)
    target_link_libraries(bf_intern_angelo_gpu_sim PRIVATE CUDA::cudart_static)
  else()
    target_link_libraries(bf_intern_angelo_gpu_sim PRIVATE CUDA::cudart)
  endif()
endif()
