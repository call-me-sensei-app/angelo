# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Blender / Angelo build integration for vendored MIT `treegen-native` (2,137 botanical & nature species + PBR).

set(_tg_src_dir "${CMAKE_CURRENT_SOURCE_DIR}/src")
file(GLOB_RECURSE _tg_sources CONFIGURE_DEPENDS "${_tg_src_dir}/*.cpp" "${_tg_src_dir}/*.hpp")

add_library(extern_treegen STATIC ${_tg_sources} include/treegen/treegen.h)
target_include_directories(extern_treegen
  PUBLIC
    "${CMAKE_CURRENT_SOURCE_DIR}/include"
  PRIVATE
    "${CMAKE_CURRENT_SOURCE_DIR}/src"
)
target_compile_features(extern_treegen PUBLIC cxx_std_23)
set_target_properties(extern_treegen PROPERTIES
  POSITION_INDEPENDENT_CODE ON
  CXX_EXTENSIONS OFF
  CXX_SCAN_FOR_MODULES OFF
  CXX_VISIBILITY_PRESET hidden
  VISIBILITY_INLINES_HIDDEN ON
)
target_compile_definitions(extern_treegen PUBLIC TG_BUILD)
if(MSVC)
  target_compile_options(extern_treegen PRIVATE /permissive- /utf-8 /fp:precise /bigobj /w)
else()
  target_compile_options(extern_treegen PRIVATE -ffp-contract=off -w)
endif()
if(UNIX AND NOT APPLE)
  target_link_libraries(extern_treegen PUBLIC pthread)
endif()
add_library(bf::extern::treegen ALIAS extern_treegen)

# Upstream PBR wave/material internals (used directly by intern/angelo_treegen for fast level-0 water & soil PBR).
add_library(extern_treegen_pbr STATIC
  pbr/src/blocks.cpp
  pbr/src/blocks.hpp
  pbr/src/finish.cpp
  pbr/src/finish.hpp
  pbr/src/material.cpp
  pbr/src/material.hpp
  pbr/src/water.cpp
  pbr/src/api.cpp
  pbr/include/treegen/pbr.h
)
target_include_directories(extern_treegen_pbr
  PUBLIC
    "${CMAKE_CURRENT_SOURCE_DIR}/pbr/include"
    "${CMAKE_CURRENT_SOURCE_DIR}/pbr/src"
)
target_compile_features(extern_treegen_pbr PUBLIC cxx_std_23)
set_target_properties(extern_treegen_pbr PROPERTIES
  POSITION_INDEPENDENT_CODE ON
  CXX_EXTENSIONS OFF
  CXX_SCAN_FOR_MODULES OFF
  CXX_VISIBILITY_PRESET hidden
  VISIBILITY_INLINES_HIDDEN ON
)
target_compile_definitions(extern_treegen_pbr PUBLIC TG_PBR_BUILD)
target_link_libraries(extern_treegen_pbr PUBLIC extern_treegen)
if(MSVC)
  target_compile_options(extern_treegen_pbr PRIVATE /permissive- /utf-8 /fp:precise /w)
else()
  target_compile_options(extern_treegen_pbr PRIVATE -ffp-contract=off -w)
endif()
add_library(bf::extern::treegen_pbr ALIAS extern_treegen_pbr)
