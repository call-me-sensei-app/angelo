# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Cross-platform CMake build for Angelo's minimal native OpenCASCADE C ABI shared library
# (libangelo_occt.dylib on macOS, angelo_occt.dll on Windows, libangelo_occt.so on Linux).

cmake_minimum_required(VERSION 3.18)
project(angelo_occt LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_VISIBILITY_PRESET hidden)

find_package(OpenCASCADE REQUIRED)

add_library(angelo_occt SHARED angelo_occt.cpp)
target_include_directories(angelo_occt PRIVATE ${OpenCASCADE_INCLUDE_DIR})

set(ANGELO_OCCT_LIBS
  TKernel TKMath TKG2d TKG3d TKGeomBase TKBRep TKGeomAlgo TKTopAlgo
  TKPrim TKBO TKBool TKFillet TKOffset TKShHealing TKMesh
  TKXSBase TKDE TKDESTEP TKDEIGES TKSTEP TKSTEPAttr TKSTEPBase TKSTEP209 TKIGES
)
# Support both OCCT 7.8+ (TKDESTEP/TKDEIGES) and OCCT 7.6-7.7 (TKSTEP/TKIGES)
set(_resolved_occt_libs "")
foreach(_lib ${ANGELO_OCCT_LIBS})
  if(TARGET ${_lib})
    list(APPEND _resolved_occt_libs ${_lib})
  endif()
endforeach()
if(NOT _resolved_occt_libs)
  set(_resolved_occt_libs ${OpenCASCADE_LIBRARIES})
endif()

target_link_libraries(angelo_occt PRIVATE ${_resolved_occt_libs})

if(WIN32)
  set_target_properties(angelo_occt PROPERTIES PREFIX "" OUTPUT_NAME "angelo_occt")
else()
  set_target_properties(angelo_occt PROPERTIES PREFIX "lib" OUTPUT_NAME "angelo_occt")
endif()
