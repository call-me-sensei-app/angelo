# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
#
# SPDX-License-Identifier: GPL-2.0-or-later

if(NOT WITH_JOLT OR NOT TARGET Jolt::Jolt)
  return()
endif()

set(SRC
  angelo_jolt_api.h
  angelo_jolt.cpp
)

add_library(bf_intern_angelo_jolt SHARED "${SRC}")
target_compile_features(bf_intern_angelo_jolt PRIVATE cxx_std_20)
set_target_properties(bf_intern_angelo_jolt PROPERTIES
  CXX_EXTENSIONS OFF
  CXX_VISIBILITY_PRESET hidden
  VISIBILITY_INLINES_HIDDEN ON
)
target_compile_definitions(bf_intern_angelo_jolt PRIVATE ANGELO_JOLT_EXPORTS)
target_link_libraries(bf_intern_angelo_jolt PRIVATE Jolt::Jolt)
blender_source_group(bf_intern_angelo_jolt "${SRC}")

if(APPLE)
  set_target_properties(bf_intern_angelo_jolt PROPERTIES
    XCODE_ATTRIBUTE_SKIP_INSTALL "YES"
    XCODE_ATTRIBUTE_INSTALL_PATH ""
  )
elseif(UNIX)
  target_link_libraries(bf_intern_angelo_jolt PRIVATE pthread m)
endif()

if(MSVC)
  target_compile_options(bf_intern_angelo_jolt PRIVATE /permissive- /utf-8 /fp:precise /wd4244 /wd4267 /wd4305 /wd4100)
else()
  target_compile_options(bf_intern_angelo_jolt PRIVATE -ffp-contract=off -Wno-unused-parameter)
endif()
