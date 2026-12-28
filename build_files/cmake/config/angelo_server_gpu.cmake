# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
#
# SPDX-License-Identifier: GPL-2.0-or-later

# Open-source GPU headless server configuration (`angelo-server-gpu`).
# Target runtime container footprint: ~450-600 MB (headless offscreen EGL for
# fast 24 fps Workbench/EEVEE blockout video rendering + CUDA Cycles + CUDA/Metal
# meshlet-knn cloth/soft-body solver; strips desktop GUI, audio, and locales).
#
# Example usage:
#   cmake -C../source/build_files/cmake/config/angelo_server_gpu.cmake ../source

include("${CMAKE_CURRENT_LIST_DIR}/angelo_server_cpu.cmake")

# Enable offscreen OpenGL/EGL rendering in GHOST_SystemHeadless for Workbench/EEVEE.
set(WITH_OPENGL_BACKEND            ON  CACHE BOOL "" FORCE)
if(APPLE)
  set(WITH_CYCLES_DEVICE_METAL     ON  CACHE BOOL "" FORCE)
  set(WITH_CYCLES_DEVICE_CUDA      OFF CACHE BOOL "" FORCE)
  set(WITH_METAL_BACKEND           ON  CACHE BOOL "" FORCE)
elseif(WIN32)
  set(WITH_CYCLES_DEVICE_CUDA      ON  CACHE BOOL "" FORCE)
  set(WITH_CYCLES_CUDA_BINARIES    ON  CACHE BOOL "" FORCE)
  set(WITH_CUDA_DYNLOAD            ON  CACHE BOOL "" FORCE)
  set(WITH_CYCLES_DEVICE_OPTIX     ON  CACHE BOOL "" FORCE)
  set(WITH_CYCLES_PATH_GUIDING     ON  CACHE BOOL "" FORCE)
  set(ANGELO_DEFORMABLE_ENABLE_CUDA ON CACHE BOOL "" FORCE)
  set(ANGELO_GPU_SIM_ENABLE_CUDA    ON CACHE BOOL "" FORCE)
elseif(UNIX)
  set(WITH_CYCLES_DEVICE_CUDA      ON  CACHE BOOL "" FORCE)
  set(WITH_CYCLES_CUDA_BINARIES    ON  CACHE BOOL "" FORCE)
  set(WITH_CUDA_DYNLOAD            ON  CACHE BOOL "" FORCE)
  set(WITH_CYCLES_DEVICE_OPTIX     OFF CACHE BOOL "" FORCE)
  set(WITH_CYCLES_PATH_GUIDING     ON  CACHE BOOL "" FORCE)
  set(ANGELO_DEFORMABLE_ENABLE_CUDA ON CACHE BOOL "" FORCE)
  set(ANGELO_GPU_SIM_ENABLE_CUDA    ON CACHE BOOL "" FORCE)
endif()
