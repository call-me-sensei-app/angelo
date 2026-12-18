# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
#
# SPDX-License-Identifier: GPL-2.0-or-later

set(SRC
  angelo_deformable_api.h
  deformable_internal.h
  deformable_meshlet_knn.h
  drape_constraints.h
  deformable_cpu.cpp
  deformable_multilayer.cpp
)

option(ANGELO_DEFORMABLE_ENABLE_CUDA "Build optional CUDA deformable backend when CUDAToolkit is available" OFF)
find_package(CUDAToolkit QUIET)

if(APPLE)
  list(APPEND SRC
    deformable_metal_shaders.h
    deformable_metal.mm
  )
  set_source_files_properties(deformable_metal.mm PROPERTIES
    COMPILE_FLAGS "-fobjc-arc"
  )
elseif(ANGELO_DEFORMABLE_ENABLE_CUDA AND CUDAToolkit_FOUND)
  enable_language(CUDA)
  list(APPEND SRC deformable_cuda.cu)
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
  target_link_libraries(bf_intern_angelo_deformable PRIVATE pthread m)
endif()
if(NOT APPLE AND ANGELO_DEFORMABLE_ENABLE_CUDA AND CUDAToolkit_FOUND)
  target_compile_definitions(bf_intern_angelo_deformable PRIVATE ANGELO_DEF_HAS_CUDA=1)
  set_target_properties(bf_intern_angelo_deformable PROPERTIES CUDA_ARCHITECTURES "75;80;86;89;90")
  if(TARGET CUDA::cudart_static)
    target_link_libraries(bf_intern_angelo_deformable PRIVATE CUDA::cudart_static)
  else()
    target_link_libraries(bf_intern_angelo_deformable PRIVATE CUDA::cudart)
  endif()
endif()
