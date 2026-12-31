# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
#
# SPDX-License-Identifier: GPL-2.0-or-later

# Open-source slim CPU headless server configuration (`angelo-server-cpu`).
# Target runtime container footprint: ~250-350 MB (stripped GUI, locales, audio,
# Hydra, OSL, and GPU SDKs; retains CPU Cycles, Embree, OIDN, OpenVDB, USD,
# Alembic, FFmpeg, glTF/Draco/Meshopt/KTX, Python/NumPy, and bf_intern_angelo_deformable).
#
# Example usage:
#   cmake -C../source/build_files/cmake/config/angelo_server_cpu.cmake ../source

set(WITH_HEADLESS                  ON  CACHE BOOL "" FORCE)
set(WITH_INSTALL_PORTABLE          ON  CACHE BOOL "" FORCE)
set(WITH_PYTHON_INSTALL            ON  CACHE BOOL "" FORCE)
set(WITH_ASSERT_ABORT              OFF CACHE BOOL "" FORCE)
set(WITH_BUILDINFO                 ON  CACHE BOOL "" FORCE)

# Strip desktop windowing, audio, locales, and interactive UI tooling.
set(WITH_INTERNATIONAL             OFF CACHE BOOL "" FORCE)
set(WITH_AUDASPACE                 OFF CACHE BOOL "" FORCE)
set(WITH_CODEC_SNDFILE             OFF CACHE BOOL "" FORCE)
set(WITH_COREAUDIO                 OFF CACHE BOOL "" FORCE)
set(WITH_JACK                      OFF CACHE BOOL "" FORCE)
set(WITH_OPENAL                    OFF CACHE BOOL "" FORCE)
set(WITH_PULSEAUDIO                OFF CACHE BOOL "" FORCE)
set(WITH_PIPEWIRE                  OFF CACHE BOOL "" FORCE)
set(WITH_SDL_AUDIO                 OFF CACHE BOOL "" FORCE)
set(WITH_WASAPI                    OFF CACHE BOOL "" FORCE)
set(WITH_RUBBERBAND                OFF CACHE BOOL "" FORCE)
set(WITH_BLENDER_THUMBNAILER       OFF CACHE BOOL "" FORCE)
set(WITH_DOC_MANPAGE               OFF CACHE BOOL "" FORCE)
set(WITH_INPUT_IME                 OFF CACHE BOOL "" FORCE)
set(WITH_INPUT_NDOF                OFF CACHE BOOL "" FORCE)
set(WITH_XR_OPENXR                 OFF CACHE BOOL "" FORCE)
set(WITH_GHOST_SDL                 OFF CACHE BOOL "" FORCE)
if(UNIX AND NOT APPLE)
  set(WITH_OPENGL_BACKEND          OFF CACHE BOOL "" FORCE)
  set(WITH_VULKAN_BACKEND          OFF CACHE BOOL "" FORCE)
  set(WITH_GHOST_X11               OFF CACHE BOOL "" FORCE)
  set(WITH_GHOST_WAYLAND           OFF CACHE BOOL "" FORCE)
  set(WITH_GHOST_DBUS              OFF CACHE BOOL "" FORCE)
  set(WITH_GHOST_XDND              OFF CACHE BOOL "" FORCE)
  set(WITH_X11_XINPUT              OFF CACHE BOOL "" FORCE)
endif()

# Retain CPU Cycles + core geometry, I/O, physics, and blockout video encoding.
set(WITH_CYCLES                    ON  CACHE BOOL "" FORCE)
set(WITH_EMBREE                    ON  CACHE BOOL "" FORCE)
set(WITH_OPENIMAGEDENOISE          ON  CACHE BOOL "" FORCE)
set(WITH_CYCLES_OSL                OFF CACHE BOOL "" FORCE)
set(WITH_CYCLES_PATH_GUIDING       OFF CACHE BOOL "" FORCE)
set(WITH_CYCLES_DEVICE_CUDA        OFF CACHE BOOL "" FORCE)
set(WITH_CYCLES_CUDA_BINARIES      OFF CACHE BOOL "" FORCE)
set(WITH_CYCLES_DEVICE_OPTIX       OFF CACHE BOOL "" FORCE)
set(WITH_CYCLES_DEVICE_METAL       OFF CACHE BOOL "" FORCE)
set(WITH_CYCLES_DEVICE_HIP         OFF CACHE BOOL "" FORCE)
set(WITH_CYCLES_DEVICE_HIPRT       OFF CACHE BOOL "" FORCE)
set(WITH_CYCLES_HIP_BINARIES       OFF CACHE BOOL "" FORCE)
set(WITH_CYCLES_DEVICE_ONEAPI      OFF CACHE BOOL "" FORCE)
set(WITH_CYCLES_ONEAPI_BINARIES    OFF CACHE BOOL "" FORCE)
set(WITH_DLSS                      OFF CACHE BOOL "" FORCE)

set(WITH_ALEMBIC                   ON  CACHE BOOL "" FORCE)
set(WITH_USD                       ON  CACHE BOOL "" FORCE)
set(WITH_HYDRA                     OFF CACHE BOOL "" FORCE)
# Keep MaterialX ON because precompiled libusd_ms.so enables usdMtlx and expects materialx/libraries.
set(WITH_MATERIALX                 ON  CACHE BOOL "" FORCE)
set(WITH_BULLET                    ON  CACHE BOOL "" FORCE)
set(WITH_JOLT                      ON  CACHE BOOL "" FORCE)
set(WITH_CODEC_FFMPEG              ON  CACHE BOOL "" FORCE)
set(WITH_DRACO                     ON  CACHE BOOL "" FORCE)
set(WITH_MESHOPTIMIZER             ON  CACHE BOOL "" FORCE)
set(WITH_KTX                       ON  CACHE BOOL "" FORCE)
set(WITH_FREESTYLE                 OFF CACHE BOOL "" FORCE)
set(WITH_GMP                       ON  CACHE BOOL "" FORCE)
set(WITH_IK_ITASC                  ON  CACHE BOOL "" FORCE)
set(WITH_IK_SOLVER                 ON  CACHE BOOL "" FORCE)
# Keep OpenJPEG ON because precompiled Linux static libavcodec.a is built with --enable-libopenjpeg.
set(WITH_IMAGE_OPENJPEG            ON  CACHE BOOL "" FORCE)
set(WITH_IMAGE_CINEON              OFF CACHE BOOL "" FORCE)
set(WITH_IMAGE_WEBP                ON  CACHE BOOL "" FORCE)
set(WITH_HARU                      OFF CACHE BOOL "" FORCE)
set(WITH_POTRACE                   OFF CACHE BOOL "" FORCE)
set(WITH_MANIFOLD                  ON  CACHE BOOL "" FORCE)
set(WITH_MOD_REMESH                ON  CACHE BOOL "" FORCE)
set(WITH_OPENSUBDIV                ON  CACHE BOOL "" FORCE)
set(WITH_OPENVDB                   ON  CACHE BOOL "" FORCE)
set(WITH_OPENVDB_BLOSC             ON  CACHE BOOL "" FORCE)
set(WITH_NANOVDB                   ON  CACHE BOOL "" FORCE)
set(WITH_PUGIXML                   ON  CACHE BOOL "" FORCE)
set(WITH_QUADRIFLOW                ON  CACHE BOOL "" FORCE)
set(WITH_TBB                       ON  CACHE BOOL "" FORCE)
set(WITH_UV_SLIM                   ON  CACHE BOOL "" FORCE)
set(WITH_MOD_FLUID                 OFF CACHE BOOL "" FORCE)
set(WITH_MOD_OCEANSIM              OFF CACHE BOOL "" FORCE)
set(WITH_LIBMV                     OFF CACHE BOOL "" FORCE)
set(WITH_OPENTIMELINEIO            OFF CACHE BOOL "" FORCE)
