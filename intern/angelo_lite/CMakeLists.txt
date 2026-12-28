# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
#
# SPDX-License-Identifier: GPL-2.0-or-later

# Standalone Tier-3 native C++20 glTF/GLB CLI, software renderer, optimizer, and MCP server.
# Links ZERO Blender, Python, OpenGL/Metal/Vulkan, or Qt libraries.

set(ANGELO_LITE_SRC
  angelo_gltf_core.hh
  angelo_lite_cad.hh
  angelo_lite_cad.cc
  angelo_lite_check.hh
  angelo_lite_check.cc
  angelo_lite_decoders.hh
  angelo_lite_decoders.cc
  angelo_lite_image.hh
  angelo_lite_image.cc
  angelo_lite_mcp.hh
  angelo_lite_mcp.cc
  angelo_lite_render.hh
  angelo_lite_render.cc
  angelo_lite_write.hh
  angelo_lite_write.cc
  main.cc
)

add_executable(angelo-lite ${ANGELO_LITE_SRC})

target_compile_features(angelo-lite PRIVATE cxx_std_20)

target_include_directories(angelo-lite PRIVATE
  ${CMAKE_CURRENT_SOURCE_DIR}
  ${CMAKE_SOURCE_DIR}/extern/json/include
)

target_link_libraries(angelo-lite PRIVATE
  bf::dependencies::optional::draco
  bf::dependencies::optional::manifold
  bf::dependencies::optional::meshoptimizer
  bf::dependencies::png
  bf::dependencies::jpeg
  bf::dependencies::optional::webp
  bf::dependencies::zlib
)

if(UNIX AND NOT APPLE)
  find_package(Threads REQUIRED)
  target_link_libraries(angelo-lite PRIVATE Threads::Threads)
endif()

if(APPLE)
  target_link_options(angelo-lite PRIVATE -Wl,-dead_strip)
  set_target_properties(angelo-lite PROPERTIES
    INSTALL_RPATH "@executable_path/../Resources/lib;@executable_path/lib;@executable_path"
    XCODE_ATTRIBUTE_SKIP_INSTALL "YES"
  )
elseif(UNIX)
  target_compile_options(angelo-lite PRIVATE -ffunction-sections -fdata-sections)
  target_link_options(angelo-lite PRIVATE -Wl,--gc-sections)
  set_target_properties(angelo-lite PROPERTIES
    INSTALL_RPATH "$ORIGIN/lib;$ORIGIN/../lib;$ORIGIN"
  )
elseif(WIN32)
  # Embed the application manifest so Windows resolves DLLs in blender.shared/ and
  # blender.crt/ and activates UTF-8 as the process ANSI code page (ACP).
  if(NOT WITH_WINDOWS_EXTERNAL_MANIFEST)
    target_sources(angelo-lite PRIVATE ${CMAKE_BINARY_DIR}/blender.exe.manifest)
  endif()
endif()

# Enable strict optimization on release builds regardless of parent flags.
# Exclude MSVC (including ClangCL/clang-cl, where CMAKE_CXX_COMPILER_ID is "Clang" and MSVC is TRUE).
if(CMAKE_CXX_COMPILER_ID MATCHES "Clang|GNU" AND NOT MSVC)
  target_compile_options(angelo-lite PRIVATE
    $<$<CONFIG:Release>:-O3>
    -Wall -Wextra -Wno-unused-parameter
  )
elseif(MSVC)
  target_compile_options(angelo-lite PRIVATE
    $<$<CONFIG:Release>:/O2>
    /W3
  )
endif()
