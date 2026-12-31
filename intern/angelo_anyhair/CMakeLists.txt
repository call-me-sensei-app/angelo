# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
#
# SPDX-License-Identifier: GPL-2.0-or-later

find_package(Threads REQUIRED)

set(SRC
  include/mesh_to_groom_c_api.h
  include/any_hair_cards_c_api.h
  src/spatial_and_manifold.cpp
  src/flow_and_features.cpp
  src/geodesic_and_clumps.cpp
  src/strand_root_fitting.cpp
  src/strand_rooting.cpp
  src/precision_edits.cpp
  src/precision_curve_refiner.cpp
  src/precision_postpass.cpp
  src/macro_guides.cpp
  src/gpu_surface_accel_stub.cpp
  src/card_geometry.cpp
  src/structural_evidence.cpp
  src/card_v2_common.cpp
  src/card_wlr_field.cpp
  src/card_wlr_fit.cpp
  src/card_wlr_bed.cpp
  src/card_ribbon_locks.cpp
  src/card_anime_v2.cpp
  src/card_vroid_v3.cpp
  src/card_realistic_v2.cpp
  src/card_groom_v2.cpp
  src/facial_hair.cpp
  src/c_api.cpp
)

add_library(bf_intern_angelo_anyhair SHARED "${SRC}")
target_compile_features(bf_intern_angelo_anyhair PRIVATE cxx_std_20)
target_include_directories(bf_intern_angelo_anyhair
  PUBLIC
    "${CMAKE_CURRENT_SOURCE_DIR}/include"
  PRIVATE
    "${CMAKE_CURRENT_SOURCE_DIR}/src"
)
target_compile_definitions(bf_intern_angelo_anyhair PRIVATE
  MTG_BUILD_DLL
  MTG_BUILD_CARDS_V2
  MTG_WLR_SEPARATE_TU
)
target_link_libraries(bf_intern_angelo_anyhair PRIVATE Threads::Threads)
set_target_properties(bf_intern_angelo_anyhair PROPERTIES
  CXX_EXTENSIONS OFF
  CXX_SCAN_FOR_MODULES OFF
  CXX_VISIBILITY_PRESET hidden
  VISIBILITY_INLINES_HIDDEN ON
)

if(MSVC)
  target_compile_options(bf_intern_angelo_anyhair PRIVATE /EHsc /utf-8 /permissive- /wd4244 /wd4267 /wd4305 /wd4100 /wd4996)
else()
  target_compile_options(bf_intern_angelo_anyhair PRIVATE -Wno-unused-parameter -Wno-unused-function -Wno-sign-compare)
endif()

if(UNIX AND NOT APPLE)
  target_link_libraries(bf_intern_angelo_anyhair PRIVATE m)
endif()

if(COMMAND blender_source_group)
  blender_source_group(bf_intern_angelo_anyhair "${SRC}")
endif()

# Keep in sync with intern/angelo_treegen/CMakeLists.txt and source/creator/CMakeLists.txt.
if(APPLE)
  set_target_properties(bf_intern_angelo_anyhair PROPERTIES
    XCODE_ATTRIBUTE_SKIP_INSTALL "YES"
    XCODE_ATTRIBUTE_INSTALL_PATH ""
  )
endif()
