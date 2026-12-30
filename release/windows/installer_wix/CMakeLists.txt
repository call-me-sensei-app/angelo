# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
#
# SPDX-License-Identifier: GPL-2.0-or-later

# Native immediate Windows Installer custom action DLL (`angelo_msi_ca.dll`) embedded in the
# MSI Binary table (`WIX.template.in`). Strips inherited `/MD[d]` flags and sets CMake's
# CMP0091 `MSVC_RUNTIME_LIBRARY` to static CRT (`/MT`) so `msiexec.exe` can load it from
# `%TEMP%` without requiring an installed Visual C++ Redistributable.

foreach(_flag_var
    CMAKE_C_FLAGS CMAKE_CXX_FLAGS
    CMAKE_C_FLAGS_DEBUG CMAKE_C_FLAGS_RELEASE CMAKE_C_FLAGS_MINSIZEREL CMAKE_C_FLAGS_RELWITHDEBINFO
    CMAKE_CXX_FLAGS_DEBUG CMAKE_CXX_FLAGS_RELEASE CMAKE_CXX_FLAGS_MINSIZEREL CMAKE_CXX_FLAGS_RELWITHDEBINFO)
  if(DEFINED ${_flag_var})
    string(REGEX REPLACE "(^| )/MDd?( |$)" "\\1\\2" ${_flag_var} "${${_flag_var}}")
  endif()
endforeach()

add_library(angelo_msi_ca SHARED
  angelo_msi_ca.cc
  angelo_msi_ca.def
)
target_compile_definitions(angelo_msi_ca PRIVATE -D_UNICODE -DUNICODE -DWIN32_LEAN_AND_MEAN -DNOMINMAX)
target_link_libraries(angelo_msi_ca PRIVATE Msi.lib Rstrtmgr.lib)
set_target_properties(angelo_msi_ca PROPERTIES
  MSVC_RUNTIME_LIBRARY "MultiThreaded$<$<CONFIG:Debug>:Debug>"
  VS_GLOBAL_VcpkgEnabled "false"
  RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/release/windows/installer_wix"
  RUNTIME_OUTPUT_DIRECTORY_RELEASE "${CMAKE_BINARY_DIR}/release/windows/installer_wix"
  RUNTIME_OUTPUT_DIRECTORY_RELWITHDEBINFO "${CMAKE_BINARY_DIR}/release/windows/installer_wix"
  RUNTIME_OUTPUT_DIRECTORY_MINSIZEREL "${CMAKE_BINARY_DIR}/release/windows/installer_wix"
  RUNTIME_OUTPUT_DIRECTORY_DEBUG "${CMAKE_BINARY_DIR}/release/windows/installer_wix"
)
