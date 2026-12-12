# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
#
# SPDX-License-Identifier: GPL-2.0-or-later

set(SRC
  angelo_deformable_api.h
  deformable_internal.h
  drape_constraints.h
  deformable_cpu.cpp
  deformable_multilayer.cpp
)

if(APPLE)
  list(APPEND SRC
    deformable_metal_shaders.h
    deformable_metal.mm
  )
  set_source_files_properties(deformable_metal.mm PROPERTIES
    COMPILE_FLAGS "-fobjc-arc"
  )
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
