# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later

set(SRC
  angelo_treegen_api.h
  angelo_treegen.cpp
)

add_library(bf_intern_angelo_treegen SHARED "${SRC}")
target_compile_features(bf_intern_angelo_treegen PRIVATE cxx_std_23)
target_compile_definitions(bf_intern_angelo_treegen PRIVATE ANGELO_TREEGEN_BUILD)
set_target_properties(bf_intern_angelo_treegen PROPERTIES
  CXX_EXTENSIONS OFF
  CXX_SCAN_FOR_MODULES OFF
  CXX_VISIBILITY_PRESET hidden
  VISIBILITY_INLINES_HIDDEN ON
)
target_include_directories(bf_intern_angelo_treegen
  PUBLIC
    "${CMAKE_CURRENT_SOURCE_DIR}"
  PRIVATE
    "${CMAKE_CURRENT_SOURCE_DIR}/../../extern/treegen/src"
    "${CMAKE_CURRENT_SOURCE_DIR}/../../extern/treegen/pbr/src"
)
target_link_libraries(bf_intern_angelo_treegen PRIVATE
  bf::extern::treegen_pbr
)
if(MSVC)
  target_compile_options(bf_intern_angelo_treegen PRIVATE /permissive- /utf-8 /fp:precise /W3)
else()
  target_compile_options(bf_intern_angelo_treegen PRIVATE -ffp-contract=off -Wall -Wextra)
endif()
if(UNIX AND NOT APPLE)
  target_link_libraries(bf_intern_angelo_treegen PRIVATE pthread m)
endif()
if(COMMAND blender_source_group)
  blender_source_group(bf_intern_angelo_treegen "${SRC}")
endif()

# Keep in sync with intern/angelo_deformable/CMakeLists.txt and source/creator/CMakeLists.txt.
if(APPLE)
  set_target_properties(bf_intern_angelo_treegen PROPERTIES
    XCODE_ATTRIBUTE_SKIP_INSTALL "YES"
    XCODE_ATTRIBUTE_INSTALL_PATH ""
  )
endif()
