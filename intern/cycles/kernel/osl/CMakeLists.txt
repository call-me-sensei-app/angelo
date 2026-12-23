# SPDX-FileCopyrightText: 2011-2022 Blender Foundation
#
# SPDX-License-Identifier: Apache-2.0

set(INC
  ../..
)

set(INC_SYS

)

set(SRC
  closures.cpp
  globals.cpp
  services.cpp
)

set(HEADER_SRC
  closures_setup.h
  closures_template.h
  compat.h
  globals.h
  osl.h
  services.h
  services_shared.h
  types.h
)

set(LIB
  PUBLIC cycles_scene

  PUBLIC bf::dependencies::optional::osl
  PRIVATE bf::dependencies::openimageio
  PRIVATE bf::dependencies::optional::pugixml
)

include_directories(${INC})
include_directories(SYSTEM ${INC_SYS})

if(WITH_OSL_LAZY_DLOPEN)
  # Tiny static stub linked into Angelo (no OSL dylib link dependencies).
  set(STUB_SRC
    ../../scene/osl_lazy_stub.cc
    ../../scene/osl_lazy_bridge_api.hh
  )
  set(STUB_LIB
    PUBLIC cycles_scene
    PUBLIC bf::dependencies::optional::osl
    PRIVATE bf::dependencies::openimageio
  )
  cycles_add_library(cycles_kernel_osl "${STUB_LIB}" ${STUB_SRC} ${HEADER_SRC})

  # Real Cycles OSL implementation built into a lazy-loaded bridge dylib.
  set(BRIDGE_SRC
    ${SRC}
    ../../scene/osl.cpp
    ../../scene/osl_lazy_bridge_export.cc
  )
  add_library(angelo_osl_bridge_objs OBJECT ${BRIDGE_SRC})
  target_include_directories(angelo_osl_bridge_objs PRIVATE
    ../..
    ../../../../intern/sky/include
    ../../../../intern/mikktspace
  )
  target_link_libraries(angelo_osl_bridge_objs
    PRIVATE cycles_scene
    PRIVATE bf::dependencies::optional::osl_runtime
    PRIVATE bf::dependencies::openimageio
    PRIVATE bf::dependencies::optional::pugixml
  )
  target_compile_options(angelo_osl_bridge_objs PRIVATE -fPIC)
  set_target_properties(angelo_osl_bridge_objs PROPERTIES POSITION_INDEPENDENT_CODE ON)

  add_library(angelo_osl_bridge SHARED $<TARGET_OBJECTS:angelo_osl_bridge_objs>)
  target_link_libraries(angelo_osl_bridge
    PRIVATE bf::dependencies::optional::osl_runtime
    PRIVATE bf::dependencies::openimageio
    PRIVATE bf::dependencies::optional::pugixml
  )
  if(APPLE)
    set_target_properties(angelo_osl_bridge PROPERTIES
      OUTPUT_NAME "angelo_osl_bridge"
      INSTALL_NAME_DIR "@rpath"
      BUILD_WITH_INSTALL_RPATH ON
      INSTALL_RPATH "@loader_path"
    )
    target_link_options(angelo_osl_bridge PRIVATE
      -Wl,-undefined,dynamic_lookup
      -Wl,-dead_strip
      -Wl,-exported_symbol,_angelo_osl_bridge_get_api
    )
  else()
    set_target_properties(angelo_osl_bridge PROPERTIES
      OUTPUT_NAME "angelo_osl_bridge"
      INSTALL_RPATH "$ORIGIN"
    )
    target_link_options(angelo_osl_bridge PRIVATE
      -Wl,--allow-shlib-undefined
    )
  endif()
else()
  cycles_add_library(cycles_kernel_osl "${LIB}" ${SRC} ${HEADER_SRC})
endif()
