# SPDX-FileCopyrightText: 2006 Blender Authors
#
# SPDX-License-Identifier: GPL-2.0-or-later

set(INC
  ../blender/compositor
  ../blender/compositor/algorithms
  ../blender/compositor/cached_resources
  ../blender/compositor/derived_resources
  ../blender/compositor/utilities
  ../blender/editors/include
  ../blender/io/usd
  ../blender/makesrna
)

set(LIB
  PRIVATE bf::blenkernel
  PRIVATE bf::blenlib
  PRIVATE bf::bmesh
  bf_compositor
  PRIVATE bf::depsgraph
  PRIVATE bf::dna
  PRIVATE bf::functions
  PRIVATE bf::gpu
  PRIVATE bf::imbuf
  PRIVATE bf::imbuf::movie
  PRIVATE bf::intern::clog
  PRIVATE bf::intern::guardedalloc
  PRIVATE bf::render
  PRIVATE bf::sequencer
  PRIVATE bf::windowmanager
  PRIVATE bf::dependencies::opencolorio
)

if(HAVE_FEENABLEEXCEPT)
  add_definitions(-DHAVE_FEENABLEEXCEPT)
endif()

if(WITH_STRSIZE_DEBUG)
  add_definitions(-DWITH_STRSIZE_DEBUG)
endif()

if(WITH_TBB)
  # Force TBB libraries to be in front of MKL (part of `OpenImageDenoise`), so
  # that it is initialized before MKL and static library initialization order issues are avoided.
  #
  # This isn't fully robust but seems to work.
  list(INSERT LIB 0 ${TBB_LIBRARIES})
  list(INSERT LIB 0 bf_blenkernel)
endif()

if(WIN32)
  list(APPEND INC ../../intern/utfconv)
endif()

if(WITH_LIBMV)
  list(APPEND INC ../../intern/libmv)
  add_definitions(-DWITH_LIBMV)
endif()

if(WITH_CYCLES)
  add_definitions(-DWITH_CYCLES)
  list(APPEND INC ../../intern/cycles/blender)
endif()

if(WITH_OPENGL_BACKEND)
  add_definitions(-DWITH_OPENGL_BACKEND)
endif()

if(WITH_VULKAN_BACKEND)
  add_definitions(-DWITH_VULKAN_BACKEND)
endif()

if(WITH_RENDERDOC)
  add_definitions(-DWITH_RENDERDOC)
endif()

if(WITH_CODEC_FFMPEG)
  add_definitions(-DWITH_FFMPEG)
endif()

if(WITH_TBB OR WITH_TBB_MALLOC_PROXY)
  list(APPEND INC ${TBB_INCLUDE_DIRS})
endif()
if(WITH_TBB)
  if(WIN32)
    # For `pragma` that links `tbbmalloc_proxy.lib`.
    link_directories(${LIBDIR}/tbb/lib)
  endif()
endif()

if(WITH_USD)
  # USD links libMaterialX, when using pre-compiled libraries
  # ensures `usd_ms` can find `MaterialXRender` and friends.
  #
  # NOTE: This is _only_ needed when linking blender before the install target runs.
  # Once MATERIALX libraries have been copied into `TARGETDIR_LIB` then Blender will link.
  # Don't rely on this though as failing on a fresh build is no good and the library
  # files could get outdated too.
  if(DEFINED LIBDIR)
    link_directories(${LIBDIR}/materialx/lib)
  endif()
endif()

if(WITH_PYTHON)
  list(APPEND INC ../blender/python)
  add_definitions(-DWITH_PYTHON)

  if(WITH_PYTHON_SECURITY)
    add_definitions(-DWITH_PYTHON_SECURITY)
  endif()
endif()

if(WITH_HEADLESS)
  add_definitions(-DWITH_HEADLESS)
endif()

if(WITH_SDL)
  add_definitions(-DWITH_SDL)
endif()

if(WITH_INPUT_NDOF)
  add_definitions(-DWITH_INPUT_NDOF)
endif()

if(WITH_BINRELOC)
  list(APPEND INC ${BINRELOC_INCLUDE_DIRS})
  add_definitions(-DWITH_BINRELOC)
endif()

if(WITH_FREESTYLE)
  list(APPEND INC ../blender/freestyle)
  add_definitions(-DWITH_FREESTYLE)
endif()

if(WITH_XR_OPENXR)
  add_definitions(-DWITH_XR_OPENXR)
endif()

if(WITH_GMP)
  list(APPEND INC ${GMP_INCLUDE_DIRS})
  add_definitions(-DWITH_GMP)
endif()

if(WITH_TBB_MALLOC_PROXY)
  add_definitions(-DWITH_TBB_MALLOC)
endif()

# Setup the EXE sources and `buildinfo`.
set(SRC
  creator.cc
  creator_args.cc
  creator_crash_log.cc
  creator_signals.cc

  creator_crash_log.hh
  creator_intern.h
)

if(CMAKE_GENERATOR MATCHES "^Visual Studio.+")
  # This helps visual studio find the debugger visualizers
  list(APPEND SRC ${CMAKE_SOURCE_DIR}/tools/utils_ide/natvis/Blender.natvis)
endif()

# MSVC 2010 gives linking errors with the manifest.
if(WIN32 AND NOT UNIX)
  add_definitions(
    -DBLEN_VER_RC_STR="${ANGELO_APP_VERSION}"
    -DBLEN_VER_RC_1=${ANGELO_APP_VERSION_MAJOR}
    -DBLEN_VER_RC_2=${ANGELO_APP_VERSION_MINOR}
    -DBLEN_VER_RC_3=${ANGELO_APP_VERSION_PATCH}
    -DBLEN_VER_RC_4=0
  )

  list(APPEND SRC
    ${CMAKE_SOURCE_DIR}/release/windows/icons/winblender.rc
  )

  if(NOT WITH_WINDOWS_EXTERNAL_MANIFEST)
    list(APPEND SRC
      ${CMAKE_BINARY_DIR}/blender.exe.manifest
    )
  endif()
endif()

if(WITH_BUILDINFO)
  add_definitions(-DWITH_BUILDINFO)
  # --------------------------------------------------------------------------
  # These defines could all be moved into the header below

  # Write strings into a separate header since we can escape C-strings
  # in a way that's not practical when passing defines.
  set(BUILD_PLATFORM "${CMAKE_SYSTEM_NAME}")
  set(BUILD_TYPE "${CMAKE_BUILD_TYPE}")
  set(BUILD_CFLAGS "${CMAKE_C_FLAGS}")
  set(BUILD_CXXFLAGS "${CMAKE_CXX_FLAGS}")
  set(BUILD_LINKFLAGS "${PLATFORM_LINKFLAGS}")
  set(BUILD_SYSTEM "CMake")

  if(WITH_COMPILER_SHORT_FILE_MACRO)
    # It's not necessary to include path information
    # about the system building Blender in the executable.
    string(REPLACE "${PLATFORM_CFLAGS_FMACRO_PREFIX_MAP}" " " BUILD_CFLAGS "${BUILD_CFLAGS}")
    string(REPLACE "${PLATFORM_CFLAGS_FMACRO_PREFIX_MAP}" " " BUILD_CXXFLAGS "${BUILD_CXXFLAGS}")
  endif()

  # Use `configure_file` instead of definitions since properly
  # escaping the multiple command line arguments which themselves
  # contain strings and spaces becomes overly error-prone & complicated.
  configure_file(
    "${CMAKE_SOURCE_DIR}/build_files/cmake/buildinfo_static.h.in"
    "${CMAKE_CURRENT_BINARY_DIR}/buildinfo_static.h"
    ESCAPE_QUOTES
    @ONLY
  )

  unset(BUILD_PLATFORM)
  unset(BUILD_TYPE)
  unset(BUILD_CFLAGS)
  unset(BUILD_CXXFLAGS)
  unset(BUILD_LINKFLAGS)
  unset(BUILD_SYSTEM)

  # --------------------------------------------------------------------------
  # Write header for values that change each build
  #
  # NOTE: generated file is in build directory `source/creator`
  # except when used as an include path.

  add_definitions(-DWITH_BUILDINFO_HEADER)

  # Include the output directory, where the `buildinfo.h` file is generated.
  include_directories(${CMAKE_CURRENT_BINARY_DIR})


  # XXX: `${buildinfo_h_fake}` is used here,
  # because we rely on that file being detected as missing
  # every build so that the real header `buildinfo.h` is updated.
  #
  # Keep this until we find a better way to resolve!

  set(buildinfo_h_real "${CMAKE_CURRENT_BINARY_DIR}/buildinfo.h")
  set(buildinfo_h_fake "${CMAKE_CURRENT_BINARY_DIR}/buildinfo.h_fake")

  if(EXISTS ${buildinfo_h_fake})
    message(
      FATAL_ERROR
      "File \"${buildinfo_h_fake}\" found, this should never be created, remove!"
    )
  endif()

  # From the CMAKE documentation "If the output of the custom command is not actually created as a
  # file on disk it should be marked with the SYMBOLIC source file property."
  #
  # Not doing this leads to build warnings for the not generated file on
  # MS-Windows when using `msbuild`.
  set_source_files_properties(${buildinfo_h_fake} PROPERTIES SYMBOLIC TRUE)

  # a custom target that is always built
  add_custom_target(
    buildinfo ALL
    DEPENDS ${buildinfo_h_fake}
  )

  # Creates `buildinfo.h` using CMAKE script.
  add_custom_command(
    OUTPUT
      ${buildinfo_h_fake}  # ensure we always run
      ${buildinfo_h_real}
    COMMAND
      ${CMAKE_COMMAND}
      -DSOURCE_DIR=${CMAKE_SOURCE_DIR}
      # Overrides only used when non-empty strings.
      -DBUILD_DATE=${BUILDINFO_OVERRIDE_DATE}
      -DBUILD_TIME=${BUILDINFO_OVERRIDE_TIME}
      -P ${CMAKE_SOURCE_DIR}/build_files/cmake/buildinfo.cmake
  )

  # `buildinfo.h` is a generated file.
  set_source_files_properties(
    ${buildinfo_h_real}
    PROPERTIES GENERATED TRUE
    HEADER_FILE_ONLY TRUE)

  unset(buildinfo_h_real)
  unset(buildinfo_h_fake)

  # Add dependencies below, after adding Blender
  # -------------- done with header values.

  list(APPEND SRC
    buildinfo.c
  )

  # make an object library so can load with it in tests
  add_library(buildinfoobj OBJECT buildinfo.c)
  add_dependencies(buildinfoobj buildinfo)
endif()

add_c_and_cxx_flags_custom_test(blender)

# message(STATUS "Configuring blender")
if(WITH_PYTHON_MODULE)
  add_definitions(-DWITH_PYTHON_MODULE)

  # Creates `./bpy/__init__.so` which can be imported as a Python module.
  #
  # Note that 'SHARED' works on Linux and Windows, but not MACOS which _must_ be 'MODULE'.
  add_library(blender MODULE ${SRC})


  get_property(GENERATOR_IS_MULTI_CONFIG GLOBAL PROPERTY GENERATOR_IS_MULTI_CONFIG)
  if(GENERATOR_IS_MULTI_CONFIG)
    set(BPY_OUTPUT_DIRECTORY ${CMAKE_BINARY_DIR}/bin/$<CONFIG>/bpy)
  else()
    set(BPY_OUTPUT_DIRECTORY ${CMAKE_BINARY_DIR}/bin/bpy)
  endif()

  set_target_properties(
    blender
    PROPERTIES
      PREFIX ""
      OUTPUT_NAME __init__
      LIBRARY_OUTPUT_DIRECTORY ${BPY_OUTPUT_DIRECTORY}
      RUNTIME_OUTPUT_DIRECTORY ${BPY_OUTPUT_DIRECTORY}
  )
  unset(BPY_OUTPUT_DIRECTORY)

  if(APPLE)
    set_target_properties(blender PROPERTIES MACOSX_BUNDLE TRUE)
    if(WITH_BLENDER_THUMBNAILER)
      set_target_properties(blender-thumbnailer PROPERTIES MACOSX_BUNDLE TRUE)
    endif()
  endif()

  if(WIN32)
    # Python modules use this.
    set_target_properties(
      blender
      PROPERTIES
      SUFFIX ".pyd"
    )
  endif()

else()
  add_executable(blender ${EXETYPE} ${SRC})
  if(WITH_CPU_CHECK)
    # blender_cpu_check *NEEDS* to be linked first, there can be no exceptions
    # to this, this is to ensure this will be the first code to run once the
    # blender binary has been loaded by the OS.
    target_link_libraries(blender PRIVATE blender_cpu_check)
  endif()
  if(WIN32)
    add_executable(blender-launcher WIN32
      blender_launcher_win32.c
      ${CMAKE_SOURCE_DIR}/release/windows/icons/winblender.rc
    )
    if(NOT WITH_WINDOWS_EXTERNAL_MANIFEST)
      target_sources(blender-launcher PRIVATE
        ${CMAKE_BINARY_DIR}/blender.exe.manifest
      )
    endif()
    target_compile_definitions(blender-launcher PRIVATE -D_UNICODE -DUNICODE)
    target_link_libraries(blender-launcher Pathcch.lib)
    # File names come from the application identity so Angelo never installs a
    # `blender.exe` / `blender-launcher.exe` that could be mistaken for (or replace) Blender's.
    set_target_properties(blender PROPERTIES OUTPUT_NAME ${ANGELO_WIN_EXE_STEM})
    set_target_properties(blender-launcher PROPERTIES OUTPUT_NAME ${ANGELO_WIN_LAUNCHER_STEM})
    add_subdirectory(${CMAKE_SOURCE_DIR}/release/windows/installer_wix
                     ${CMAKE_BINARY_DIR}/release/windows/installer_wix)
    add_dependencies(blender angelo_msi_ca)
  endif()
endif()

if(WITH_BUILDINFO)
  # Explicitly say that the executable depends on the `buildinfo`.
  add_dependencies(blender buildinfo)
endif()


set(BLENDER_TEXT_FILES
  # Generate this file:
  # `${CMAKE_SOURCE_DIR}/release/text/readme.html`
)

if(WITH_INSTALL_COPYRIGHT)
  # Product, vendor and the Blender attribution come from the application identity.
  configure_file(
    ${CMAKE_SOURCE_DIR}/release/text/copyright.txt
    ${CMAKE_BINARY_DIR}/release/text/copyright.txt
    @ONLY
  )
  # The GPL source offer of this version; scripts/angelo/source_release.py writes the same text for
  # the website (doc/angelo/releasing.rst, "Source code").
  configure_file(
    ${CMAKE_SOURCE_DIR}/release/text/source_offer.txt
    ${CMAKE_BINARY_DIR}/release/text/source_offer.txt
    @ONLY
  )
  list(APPEND BLENDER_TEXT_FILES
    ${CMAKE_BINARY_DIR}/release/text/copyright.txt
    ${CMAKE_BINARY_DIR}/release/text/source_offer.txt
  )
endif()

# -----------------------------------------------------------------------------
# Platform specific target destinations
#
# Setup version directory, libraries, `bpy` & text files.

if(UNIX AND NOT APPLE)
  if(WITH_PYTHON_MODULE)
    if(WITH_INSTALL_PORTABLE)
      set(TARGETDIR_BPY "bpy")
      set(TARGETDIR_VER "bpy/${BLENDER_VERSION}")
      set(TARGETDIR_LIB "bpy/lib")
    else()
      set(TARGETDIR_BPY ${PYTHON_SITE_PACKAGES}/bpy)
      set(TARGETDIR_VER ${PYTHON_SITE_PACKAGES}/bpy/${BLENDER_VERSION})
      set(TARGETDIR_LIB ${PYTHON_SITE_PACKAGES}/bpy/lib)
    endif()
  else()
    if(WITH_INSTALL_PORTABLE)
      set(TARGETDIR_VER "${BLENDER_VERSION}")
      set(TARGETDIR_TEXT ".")
      set(TARGETDIR_LIB "lib")
    else()
      set(TARGETDIR_VER "share/blender/${BLENDER_VERSION}")
      set(TARGETDIR_TEXT "share/doc/blender")
      if(CMAKE_INSTALL_LIBDIR)
        set(TARGETDIR_VER_LIBS "${CMAKE_INSTALL_LIBDIR}/blender/${BLENDER_VERSION}")
      else()
        set(TARGETDIR_VER_LIBS "lib/blender/${BLENDER_VERSION}")
      endif()
    endif()
  endif()
  set(TARGETDIR_SITE_PACKAGES "${TARGETDIR_VER}/python/lib/python${PYTHON_VERSION}/site-packages")
elseif(WIN32)
  if(WITH_PYTHON_MODULE)
    set(TARGETDIR_BPY ${CMAKE_INSTALL_PREFIX_WITH_CONFIG}/bpy)
    set(TARGETDIR_VER ${CMAKE_INSTALL_PREFIX_WITH_CONFIG}/bpy/${BLENDER_VERSION})
    # Important the DLL's are next to `__init__.pyd` otherwise it won't load.
    set(TARGETDIR_LIB ${CMAKE_INSTALL_PREFIX_WITH_CONFIG}/bpy)
    set(TARGETDIR_EXE ${CMAKE_INSTALL_PREFIX_WITH_CONFIG}/bpy)
  else()
    set(TARGETDIR_VER "${BLENDER_VERSION}")
    set(TARGETDIR_TEXT ".")
    set(TARGETDIR_LIB "blender.shared")
    set(TARGETDIR_EXE ".")
  endif()
  set(TARGETDIR_SITE_PACKAGES "${TARGETDIR_VER}/python/lib/site-packages")
elseif(APPLE)
  if(WITH_PYTHON_MODULE)
    if(WITH_INSTALL_PORTABLE)
      set(TARGETDIR_BPY "bpy")
      set(TARGETDIR_VER "bpy/${BLENDER_VERSION}")
      set(TARGETDIR_LIB "bpy/lib")
    else()
      # Paths defined in terms of `site-packages` since the `site-packages`
      # directory can be a symbolic-link (brew for example).
      set(TARGETDIR_BPY ${PYTHON_SITE_PACKAGES}/bpy)
      set(TARGETDIR_VER ${PYTHON_SITE_PACKAGES}/bpy/${BLENDER_VERSION})
      set(TARGETDIR_LIB ${PYTHON_SITE_PACKAGES}/bpy/lib)
    endif()
  else()
    set(TARGETDIR_VER "${ANGELO_MACOS_EXECUTABLE}.app/Contents/Resources/${BLENDER_VERSION}")
    set(TARGETDIR_LIB "${ANGELO_MACOS_EXECUTABLE}.app/Contents/Resources/lib")
    set(TARGETDIR_TEXT "${ANGELO_MACOS_EXECUTABLE}.app/Contents/Resources/text")
  endif()
  set(TARGETDIR_SITE_PACKAGES "${TARGETDIR_VER}/python/lib/python${PYTHON_VERSION}/site-packages")
  # Skip re-linking on CPACK / install.
  set_target_properties(blender PROPERTIES BUILD_WITH_INSTALL_RPATH true)
  if(WITH_BLENDER_THUMBNAILER)
    set_target_properties(blender-thumbnailer PROPERTIES BUILD_WITH_INSTALL_RPATH true)
  endif()
endif()

# In most cases this matches `TARGETDIR_VER`, set here unless explicitly defined.
if(NOT DEFINED TARGETDIR_VER_LIBS)
  set(TARGETDIR_VER_LIBS "${TARGETDIR_VER}")
endif()

# -----------------------------------------------------------------------------
# Install Targets (Generic, All Platforms)

if(WITH_PYTHON)
  # install(CODE "message(\"copying blender scripts...\")")

  # do not install freestyle dir if disabled
  if(NOT WITH_FREESTYLE)
    set(FREESTYLE_EXCLUDE_CONDITIONAL "freestyle/*")
  else()
    set(FREESTYLE_EXCLUDE_CONDITIONAL "_freestyle/*")  # Dummy, won't do anything.
  endif()

  install(
    DIRECTORY ${CMAKE_SOURCE_DIR}/scripts
    DESTINATION ${TARGETDIR_VER}
    PATTERN ".git" EXCLUDE
    PATTERN ".gitignore" EXCLUDE
    PATTERN ".gitea" EXCLUDE
    PATTERN ".github" EXCLUDE
    PATTERN ".arcconfig" EXCLUDE
    PATTERN "__pycache__" EXCLUDE
    PATTERN "site" EXCLUDE
    PATTERN "${FREESTYLE_EXCLUDE_CONDITIONAL}" EXCLUDE

    # Exclude extensions development files.
    PATTERN "addons_core/bl_pkg/Makefile" EXCLUDE
    PATTERN "addons_core/bl_pkg/tests" EXCLUDE
    PATTERN "addons_core/bl_pkg/example_extension" EXCLUDE

    # Angelo's build, release, signing and validation tools stay in the source tree; only the
    # commands in ANGELO_RUNTIME_SCRIPTS (below) ship.
    REGEX "/scripts/angelo$" EXCLUDE
  )

  # The commands a person runs with Angelo's bundled Python: the external CLI launcher
  # (doc/angelo/external_cli.rst), the MCP server external AI apps start (external_mcp.rst),
  # the user-folder migration (app_identity.rst) and the connection recovery (ai_providers.rst).
  # Anything else in scripts/angelo is development tooling. test_native_bundle_contents.py pins
  # this list and checks it by installing.
  set(ANGELO_RUNTIME_SCRIPTS
    angelo_cli.py
    angelo_convert.py
    angelo_headless.py
    angelo_headless_app.py
    angelo_mcp.py
    migrate_user_folder.py
    recover_connections.py
  )
  list(TRANSFORM ANGELO_RUNTIME_SCRIPTS PREPEND "${CMAKE_SOURCE_DIR}/scripts/angelo/")
  install(
    FILES ${ANGELO_RUNTIME_SCRIPTS}
    DESTINATION ${TARGETDIR_VER}/scripts/angelo
  )
  unset(ANGELO_RUNTIME_SCRIPTS)

  if(WITH_PYTHON_MODULE)
    install(
      FILES ${CMAKE_SOURCE_DIR}/scripts/site/sitecustomize.py
      DESTINATION ${TARGETDIR_VER}/scripts/startup
      # Rename to avoid conflict with system `sitecustomize.py`.
      RENAME bpy_site_customize.py
    )
  elseif(WITH_PYTHON_INSTALL)
    install(
      FILES ${CMAKE_SOURCE_DIR}/scripts/site/sitecustomize.py
      DESTINATION ${TARGETDIR_SITE_PACKAGES}
    )
  endif()
  unset(FREESTYLE_EXCLUDE_CONDITIONAL)

  # The glTF add-on's draco & meshopt bridge libraries, loaded at run-time by `io_scene_gltf2`.
  # Install beside their bundled dependencies, found via each target's RPATH (UNIX)
  # or the `blender.shared` side-by-side assembly (WIN32).
  # Non-portable installs (UNIX system installs) place them beside the add-on.
  # A Python module has no system libraries path, so it bundles them like a portable install,
  # matching the lookup in the add-on's `library.py`.
  if(WITH_INSTALL_PORTABLE OR WITH_PYTHON_MODULE)
    set(GLTF_BRIDGE_INSTALL_DIR "${TARGETDIR_LIB}")
  else()
    set(GLTF_BRIDGE_INSTALL_DIR "${TARGETDIR_VER_LIBS}/scripts/addons_core/io_scene_gltf2")
  endif()

  # Unlike `install(TARGETS)`, `install(PROGRAMS)` copies the file without rewriting its RPATH,
  # so these must be linked with the install RPATH, see `BUILD_WITH_INSTALL_RPATH` below.
  if(PLATFORM_BUNDLED_LIBRARIES)
    if(APPLE)
      set(GLTF_BRIDGE_RPATH "@loader_path")
    elseif(UNIX)
      set(GLTF_BRIDGE_RPATH "$ORIGIN")
    endif()
  endif()

  if(WITH_DRACO)
    if(GLTF_BRIDGE_RPATH)
      set_target_properties(bf_intern_draco_bridge PROPERTIES
        BUILD_WITH_INSTALL_RPATH TRUE
        INSTALL_RPATH "${GLTF_BRIDGE_RPATH}"
      )
    endif()
    install(
      PROGRAMS $<TARGET_FILE:bf_intern_draco_bridge>
      DESTINATION ${GLTF_BRIDGE_INSTALL_DIR}
    )
  endif()

  if(WITH_MESHOPTIMIZER)
    if(GLTF_BRIDGE_RPATH)
      set_target_properties(bf_intern_meshopt_bridge PROPERTIES
        BUILD_WITH_INSTALL_RPATH TRUE
        INSTALL_RPATH "${GLTF_BRIDGE_RPATH}"
      )
    endif()
    install(
      PROGRAMS $<TARGET_FILE:bf_intern_meshopt_bridge>
      DESTINATION ${GLTF_BRIDGE_INSTALL_DIR}
    )
  endif()

  if(WITH_KTX)
    if(GLTF_BRIDGE_RPATH)
      set_target_properties(bf_intern_ktx_bridge PROPERTIES
        BUILD_WITH_INSTALL_RPATH TRUE
        INSTALL_RPATH "${GLTF_BRIDGE_RPATH}"
      )
    endif()
    install(
      PROGRAMS $<TARGET_FILE:bf_intern_ktx_bridge>
      DESTINATION ${GLTF_BRIDGE_INSTALL_DIR}
    )
  endif()

  # Angelo's native Metal GPU / Apple Accelerate / C++17 deformable physics bridge library.
  if(TARGET bf_intern_angelo_deformable)
    if(WITH_INSTALL_PORTABLE OR WITH_PYTHON_MODULE)
      set(ANGELO_DEF_INSTALL_DIR "${TARGETDIR_LIB}")
    else()
      set(ANGELO_DEF_INSTALL_DIR "${TARGETDIR_VER_LIBS}/scripts/addons_core/angelo_agent")
    endif()
    if(GLTF_BRIDGE_RPATH)
      set_target_properties(bf_intern_angelo_deformable PROPERTIES
        BUILD_WITH_INSTALL_RPATH TRUE
        INSTALL_RPATH "${GLTF_BRIDGE_RPATH}"
      )
    endif()
    install(
      PROGRAMS $<TARGET_FILE:bf_intern_angelo_deformable>
      DESTINATION ${ANGELO_DEF_INSTALL_DIR}
    )
    if(TARGET bf_intern_angelo_deformable_hip)
      get_target_property(_def_hip_file bf_intern_angelo_deformable_hip ANGELO_PLUGIN_OUTPUT)
      if(_def_hip_file)
        install(PROGRAMS "${_def_hip_file}" DESTINATION ${ANGELO_DEF_INSTALL_DIR} OPTIONAL)
      endif()
      unset(_def_hip_file)
    endif()
    if(TARGET bf_intern_angelo_deformable_oneapi)
      get_target_property(_def_oa_file bf_intern_angelo_deformable_oneapi ANGELO_PLUGIN_OUTPUT)
      if(_def_oa_file)
        install(PROGRAMS "${_def_oa_file}" DESTINATION ${ANGELO_DEF_INSTALL_DIR} OPTIONAL)
      endif()
      unset(_def_oa_file)
    endif()
    unset(ANGELO_DEF_INSTALL_DIR)
  endif()

  # Angelo's native Metal / CUDA / C++17 GPU simulation library (smoke/fire, PBF liquid, erosion, textures).
  if(TARGET bf_intern_angelo_gpu_sim)
    if(WITH_INSTALL_PORTABLE OR WITH_PYTHON_MODULE)
      set(ANGELO_GPUSIM_INSTALL_DIR "${TARGETDIR_LIB}")
    else()
      set(ANGELO_GPUSIM_INSTALL_DIR "${TARGETDIR_VER_LIBS}/scripts/addons_core/angelo_agent")
    endif()
    if(GLTF_BRIDGE_RPATH)
      set_target_properties(bf_intern_angelo_gpu_sim PROPERTIES
        BUILD_WITH_INSTALL_RPATH TRUE
        INSTALL_RPATH "${GLTF_BRIDGE_RPATH}"
      )
    endif()
    install(
      PROGRAMS $<TARGET_FILE:bf_intern_angelo_gpu_sim>
      DESTINATION ${ANGELO_GPUSIM_INSTALL_DIR}
    )
    if(TARGET bf_intern_angelo_gpu_sim_hip)
      get_target_property(_gpusim_hip_file bf_intern_angelo_gpu_sim_hip ANGELO_PLUGIN_OUTPUT)
      if(_gpusim_hip_file)
        install(PROGRAMS "${_gpusim_hip_file}" DESTINATION ${ANGELO_GPUSIM_INSTALL_DIR} OPTIONAL)
      endif()
      unset(_gpusim_hip_file)
    endif()
    if(TARGET bf_intern_angelo_gpu_sim_oneapi)
      get_target_property(_gpusim_oa_file bf_intern_angelo_gpu_sim_oneapi ANGELO_PLUGIN_OUTPUT)
      if(_gpusim_oa_file)
        install(PROGRAMS "${_gpusim_oa_file}" DESTINATION ${ANGELO_GPUSIM_INSTALL_DIR} OPTIONAL)
      endif()
      unset(_gpusim_oa_file)
    endif()
    unset(ANGELO_GPUSIM_INSTALL_DIR)
  endif()

  # Angelo's native cross-platform Jolt 5.6.0 multi-threaded rigid-body & bonded-destruction library.
  if(TARGET bf_intern_angelo_jolt)
    if(WITH_INSTALL_PORTABLE OR WITH_PYTHON_MODULE)
      set(ANGELO_JOLT_INSTALL_DIR "${TARGETDIR_LIB}")
      set(ANGELO_JOLT_RPATH "${GLTF_BRIDGE_RPATH}")
    else()
      set(ANGELO_JOLT_INSTALL_DIR "${TARGETDIR_VER_LIBS}/scripts/addons_core/angelo_agent")
      if(APPLE)
        set(ANGELO_JOLT_RPATH "@loader_path;@loader_path/../../../../lib")
      elseif(UNIX)
        set(ANGELO_JOLT_RPATH "$ORIGIN:$ORIGIN/../../../../lib")
      else()
        set(ANGELO_JOLT_RPATH "")
      endif()
    endif()
    if(ANGELO_JOLT_RPATH)
      set_target_properties(bf_intern_angelo_jolt PROPERTIES
        BUILD_WITH_INSTALL_RPATH TRUE
        INSTALL_RPATH "${ANGELO_JOLT_RPATH}"
      )
    endif()
    install(
      PROGRAMS $<TARGET_FILE:bf_intern_angelo_jolt>
      DESTINATION ${ANGELO_JOLT_INSTALL_DIR}
    )
    unset(ANGELO_JOLT_INSTALL_DIR)
    unset(ANGELO_JOLT_RPATH)
  endif()

  # Angelo's native cross-platform TreeGen procedural botany, rock, turf, soil & water PBR bridge library.
  if(TARGET bf_intern_angelo_treegen)
    if(WITH_INSTALL_PORTABLE OR WITH_PYTHON_MODULE)
      set(ANGELO_TG_INSTALL_DIR "${TARGETDIR_LIB}")
    else()
      set(ANGELO_TG_INSTALL_DIR "${TARGETDIR_VER_LIBS}/scripts/addons_core/angelo_agent")
    endif()
    if(GLTF_BRIDGE_RPATH)
      set_target_properties(bf_intern_angelo_treegen PROPERTIES
        BUILD_WITH_INSTALL_RPATH TRUE
        INSTALL_RPATH "${GLTF_BRIDGE_RPATH}"
      )
    endif()
    install(
      PROGRAMS $<TARGET_FILE:bf_intern_angelo_treegen>
      DESTINATION ${ANGELO_TG_INSTALL_DIR}
    )
    unset(ANGELO_TG_INSTALL_DIR)
  endif()

  # Angelo's native cross-platform C++20 volumetric Mesh-to-Hair, Facial Hair & Hair Cards v2 library (Apache-2.0).
  if(TARGET bf_intern_angelo_anyhair)
    if(WITH_INSTALL_PORTABLE OR WITH_PYTHON_MODULE)
      set(ANGELO_AH_INSTALL_DIR "${TARGETDIR_LIB}")
      set(ANGELO_AH_RPATH "${GLTF_BRIDGE_RPATH}")
    else()
      set(ANGELO_AH_INSTALL_DIR "${TARGETDIR_VER_LIBS}/scripts/addons_core/angelo_agent")
      if(APPLE)
        set(ANGELO_AH_RPATH "@loader_path;@loader_path/../../../../lib")
      elseif(UNIX)
        set(ANGELO_AH_RPATH "$ORIGIN:$ORIGIN/../../../../lib")
      else()
        set(ANGELO_AH_RPATH "")
      endif()
    endif()
    if(ANGELO_AH_RPATH)
      set_target_properties(bf_intern_angelo_anyhair PROPERTIES
        BUILD_WITH_INSTALL_RPATH TRUE
        INSTALL_RPATH "${ANGELO_AH_RPATH}"
      )
    endif()
    install(
      PROGRAMS $<TARGET_FILE:bf_intern_angelo_anyhair>
      DESTINATION ${ANGELO_AH_INSTALL_DIR}
    )
    unset(ANGELO_AH_INSTALL_DIR)
    unset(ANGELO_AH_RPATH)
  endif()

  unset(GLTF_BRIDGE_INSTALL_DIR)
  unset(GLTF_BRIDGE_RPATH)

endif()

# Angelo Tier-3 standalone native C++20 glTF/GLB CLI & MCP binary (`angelo-lite`).
# Links zero Python libraries; installed via install(TARGETS) so CMake rewrites build-tree
# RPATHs to INSTALL_RPATH on macOS/Linux and uses ANGELO_WIN_INSTALL_COMPONENT on Windows.
if(TARGET angelo-lite AND NOT WITH_PYTHON_MODULE)
  if(APPLE)
    install(
      TARGETS angelo-lite
      RUNTIME DESTINATION "${ANGELO_MACOS_EXECUTABLE}.app/Contents/MacOS"
    )
  elseif(WIN32)
    install(
      TARGETS angelo-lite
      COMPONENT ${ANGELO_WIN_INSTALL_COMPONENT}
      RUNTIME DESTINATION "."
    )
  elseif(WITH_INSTALL_PORTABLE)
    install(
      TARGETS angelo-lite
      RUNTIME DESTINATION "."
    )
  else()
    install(
      TARGETS angelo-lite
      RUNTIME DESTINATION "bin"
    )
  endif()
endif()

# Angelo on-device offline voice dictation helper (`Helpers/angelo_dictate[.exe]`) for Windows & Linux.
if(TARGET angelo_dictate AND NOT WITH_PYTHON_MODULE)
  if(WIN32)
    install(
      TARGETS angelo_dictate
      COMPONENT ${ANGELO_WIN_INSTALL_COMPONENT}
      RUNTIME DESTINATION "Helpers"
    )
  elseif(WITH_INSTALL_PORTABLE)
    install(
      TARGETS angelo_dictate
      RUNTIME DESTINATION "Helpers"
    )
  else()
    install(
      TARGETS angelo_dictate
      RUNTIME DESTINATION "bin"
    )
  endif()
endif()

# fonts
install(
  DIRECTORY ${CMAKE_SOURCE_DIR}/release/datafiles/fonts
  DESTINATION ${TARGETDIR_VER}/datafiles
)

# localization
if(WITH_INTERNATIONAL)
  set(_locale_dir "${CMAKE_SOURCE_DIR}/locale")
  set(_locale_target_dir ${TARGETDIR_VER}/datafiles/locale)

  file(GLOB _po_files "${_locale_dir}/po/*.po")
  foreach(_po_file ${_po_files})
    msgfmt_simple(${_po_file} _all_mo_files)
  endforeach()

  # Angelo's own interface text: a second text domain, `angelo.mo`, installed beside
  # `blender.mo` and consulted after it (`BLT_pgettext`), so Blender's catalogs stay untouched.
  # The compiled files go to their own folder because `msgfmt_simple` names its output after
  # the .po file, and both domains use the same names (`ja.po`, `zh_HANS.po`, ...).
  set(_angelo_locale_dir "${_locale_dir}/angelo")
  file(GLOB _angelo_po_files CONFIGURE_DEPENDS "${_angelo_locale_dir}/po/*.po")
  set(_angelo_mo_files)
  foreach(_po_file ${_angelo_po_files})
    get_filename_component(_po_name ${_po_file} NAME_WE)
    set(_mo_file "${CMAKE_CURRENT_BINARY_DIR}/angelo_locale/${_po_name}.mo")
    add_custom_command(
      OUTPUT  ${_mo_file}
      COMMAND ${CMAKE_COMMAND} -E make_directory "${CMAKE_CURRENT_BINARY_DIR}/angelo_locale"
      COMMAND ${CMAKE_COMMAND} -E env ${PLATFORM_ENV_BUILD} "$<TARGET_FILE:msgfmt>" ${_po_file} ${_mo_file}
      DEPENDS msgfmt ${_po_file}
    )
    list(APPEND _angelo_mo_files ${_mo_file})
    set_source_files_properties(${_mo_file} PROPERTIES GENERATED TRUE)
  endforeach()

  # Create a custom target which will compile all `*.po` to `*.mo`.
  add_custom_target(
    locales
    DEPENDS ${_all_mo_files} ${_angelo_mo_files}
  )
  add_dependencies(blender locales)

  # Generate INSTALL rules.
  install(
    FILES ${_locale_dir}/languages
    DESTINATION ${_locale_target_dir}
  )

  foreach(_mo_file ${_all_mo_files})
    cmake_path(GET _mo_file STEM _locale_name)
    install(
      FILES ${_mo_file}
      DESTINATION ${_locale_target_dir}/${_locale_name}/LC_MESSAGES
      RENAME blender.mo
    )
    unset(_locale_name)
  endforeach()

  foreach(_mo_file ${_angelo_mo_files})
    get_filename_component(_locale_name ${_mo_file} NAME_WE)
    install(
      FILES ${_mo_file}
      DESTINATION ${_locale_target_dir}/${_locale_name}/LC_MESSAGES
      RENAME angelo.mo
    )
    unset(_locale_name)
  endforeach()

  unset(_angelo_mo_files)
  unset(_angelo_po_files)
  unset(_angelo_locale_dir)
  unset(_po_name)
  unset(_all_mo_files)
  unset(_po_files)
  unset(_po_file)
  unset(_mo_file)
  unset(_locale_target_dir)

  unset(_locale_dir)
endif()

# Color management.
install(
  DIRECTORY ${CMAKE_SOURCE_DIR}/release/datafiles/colormanagement
  DESTINATION ${TARGETDIR_VER}/datafiles
)
if(WIN32)
  if(EXISTS ${LIBDIR}/osl/lib/python${PYTHON_VERSION}/site-packages/oslquery) # 4.4+
    install(
      DIRECTORY ${LIBDIR}/osl/lib/python${PYTHON_VERSION}/site-packages/oslquery
      DESTINATION ${TARGETDIR_SITE_PACKAGES}
      CONFIGURATIONS Release;RelWithDebInfo;MinSizeRel
    )
    install(
      DIRECTORY ${LIBDIR}/osl/lib/python${PYTHON_VERSION}_debug/site-packages/oslquery
      DESTINATION ${TARGETDIR_SITE_PACKAGES}
      CONFIGURATIONS Debug
    )
  endif()
  if(EXISTS ${LIBDIR}/jolt/bin/jolt.dll) # 5.3+
    windows_install_shared_manifest(
      FILES
        ${LIBDIR}/jolt/bin/jolt.dll
      RELEASE
    )
    windows_install_shared_manifest(
      FILES
        ${LIBDIR}/jolt/bin/jolt_d.dll
      DEBUG
    )
  endif()
  if(EXISTS ${LIBDIR}/opentimelineio/lib/opentime.dll) # 5.3+
    windows_install_shared_manifest(
      FILES
        ${LIBDIR}/opentimelineio/lib/opentime.dll
        ${LIBDIR}/opentimelineio/lib/opentimelineio.dll
      RELEASE
    )
  endif()
  if(EXISTS ${LIBDIR}/opentimelineio/lib/opentime_d.dll) # 5.3+
    windows_install_shared_manifest(
      FILES
        ${LIBDIR}/opentimelineio/lib/opentime_d.dll
        ${LIBDIR}/opentimelineio/lib/opentimelineio_d.dll
      DEBUG
    )
  endif()
  if(EXISTS ${LIBDIR}/ceres/bin/ceres.dll) # 5.1+
    windows_install_shared_manifest(
      FILES
        ${LIBDIR}/ceres/bin/ceres.dll
      RELEASE
    )
    windows_install_shared_manifest(
      FILES
        ${LIBDIR}/ceres/bin/ceres-debug.dll
      DEBUG
    )
  endif()
  if(EXISTS ${LIBDIR}/osl/bin/oslquery.dll) # 4.1+
    windows_install_shared_manifest(
      FILES
        ${LIBDIR}/osl/bin/oslquery.dll
        ${LIBDIR}/osl/bin/oslcomp.dll
        ${LIBDIR}/osl/bin/oslexec.dll
        ${LIBDIR}/osl/bin/oslnoise.dll
      RELEASE
    )
    windows_install_shared_manifest(
      FILES
        ${LIBDIR}/osl/bin/oslquery_d.dll
        ${LIBDIR}/osl/bin/oslcomp_d.dll
        ${LIBDIR}/osl/bin/oslexec_d.dll
        ${LIBDIR}/osl/bin/oslnoise_d.dll
      DEBUG
    )
  endif()
  if(EXISTS ${LIBDIR}/opencolorio/bin/opencolorio_2_4.dll) # 4.4
    windows_install_shared_manifest(
      FILES ${LIBDIR}/opencolorio/bin/opencolorio_2_4.dll
      RELEASE
    )
    windows_install_shared_manifest(
      FILES ${LIBDIR}/opencolorio/bin/opencolorio_d_2_4.dll
      DEBUG
    )
  endif()
  if(EXISTS ${LIBDIR}/opencolorio/bin/opencolorio_2_5.dll) # 5.1
    windows_install_shared_manifest(
      FILES ${LIBDIR}/opencolorio/bin/opencolorio_2_5.dll
      RELEASE
    )
    windows_install_shared_manifest(
      FILES ${LIBDIR}/opencolorio/bin/opencolorio_d_2_5.dll
      DEBUG
    )
  endif()
  if(EXISTS ${LIBDIR}/openjph/bin/openjph.0.25.dll) # 5.1
    windows_install_shared_manifest(
      FILES ${LIBDIR}/openjph/bin/openjph.0.25.dll
      RELEASE
    )
    windows_install_shared_manifest(
      FILES ${LIBDIR}/openjph/bin/openjph.0.25d.dll
      DEBUG
    )
  endif()
  if(EXISTS "${LIBDIR}/aom/bin/aom.dll") # 5.1
    windows_install_shared_manifest(
      FILES
        ${LIBDIR}/aom/bin/aom.dll
      ALL
    )
  endif()
  install(
    DIRECTORY ${LIBDIR}/opencolorio/lib/site-packages-debug/PyOpenColorIO
    DESTINATION ${TARGETDIR_SITE_PACKAGES}
    CONFIGURATIONS Debug
  )
  install(
    DIRECTORY ${LIBDIR}/opencolorio/lib/site-packages/PyOpenColorIO
    DESTINATION ${TARGETDIR_SITE_PACKAGES}
    CONFIGURATIONS Release;RelWithDebInfo;MinSizeRel
  )
  if(EXISTS ${LIBDIR}/OpenImageDenoise/bin/openimagedenoise.dll) # 4.0
    windows_install_shared_manifest(
      FILES
        ${LIBDIR}/OpenImageDenoise/bin/OpenImageDenoise.dll
        ${LIBDIR}/OpenImageDenoise/bin/OpenImageDenoise_core.dll
        ${LIBDIR}/OpenImageDenoise/bin/OpenImageDenoise_device_cpu.dll
    )
  endif()
  # Platforms that have SyCL support.
  if(EXISTS ${LIBDIR}/OpenImageDenoise/bin/OpenImageDenoise_device_sycl.dll)
    windows_install_shared_manifest(
      FILES
        ${LIBDIR}/OpenImageDenoise/bin/OpenImageDenoise_device_sycl.dll
    )
  endif()
  if(EXISTS ${LIBDIR}/OpenImageDenoise/bin/OpenImageDenoise_device_hip.dll) # 4.1
    windows_install_shared_manifest(
      FILES
        ${LIBDIR}/OpenImageDenoise/bin/OpenImageDenoise_device_hip.dll
    )
  endif()
  if(EXISTS ${LIBDIR}/OpenImageDenoise/bin/OpenImageDenoise_device_cuda.dll) # 4.1
    windows_install_shared_manifest(
      FILES
        ${LIBDIR}/OpenImageDenoise/bin/OpenImageDenoise_device_cuda.dll
    )
  endif()
endif()

# Show helpful tip.
set(_install_cmd "")
if("${CMAKE_GENERATOR}" MATCHES ".*Makefiles.*")
  set(_install_cmd "make install")
elseif("${CMAKE_GENERATOR}" MATCHES "Ninja")
  set(_install_cmd "ninja install")
endif()
if(NOT ("${_install_cmd}" STREQUAL ""))
  # Message to display after building.
  cmake_path(ABSOLUTE_PATH TARGETDIR_VER BASE_DIRECTORY ${CMAKE_INSTALL_PREFIX} NORMALIZE OUTPUT_VARIABLE _install_dst)
  add_custom_command(
    TARGET blender POST_BUILD
    COMMAND
      ${CMAKE_COMMAND} -E echo
      "Run: \\\"${_install_cmd}\\\" to copy runtime files and scripts to: ${_install_dst}"
  )
  unset(_install_dst)
endif()
unset(_install_cmd)

# macro to help install files without dragging in unnecessary data.
# Install a directory, excluding common junk files.
function(install_dir from to)
  install(
    DIRECTORY ${from}
    DESTINATION ${to}
    # Irrelevant files and caches.
    PATTERN ".git" EXCLUDE
    PATTERN ".gitignore" EXCLUDE
    PATTERN ".gitea" EXCLUDE
    PATTERN ".github" EXCLUDE
    PATTERN "*.pyc" EXCLUDE
    PATTERN "*.pyo" EXCLUDE
    PATTERN "*.orig" EXCLUDE
    PATTERN "*.rej" EXCLUDE
    PATTERN "__pycache__" EXCLUDE
    PATTERN "__MACOSX" EXCLUDE
    PATTERN ".DS_Store" EXCLUDE
    # Unneeded Python files.
    PATTERN "libpython${PYTHON_VERSION}*.a" EXCLUDE  # top-level static lib (Linux ~84 MB)
    PATTERN "config-${PYTHON_VERSION}/*.a" EXCLUDE  # static lib
    # The macOS and Linux folders are `config-<version>-darwin` and `config-<version>-x86_64-linux-gnu`,
    # which the line above misses. Their static library and `python.o` (an object file, which cannot be
    # code-signed) only build a new interpreter; nothing at run time reads them (doc/angelo/releasing.rst).
    PATTERN "config-${PYTHON_VERSION}-*/*.a" EXCLUDE
    PATTERN "config-${PYTHON_VERSION}-*/python.o" EXCLUDE
    PATTERN "lib2to3" EXCLUDE                   # ./lib2to3
    PATTERN "tkinter" EXCLUDE                   # ./tkinter
    PATTERN "lib-dynload/_tkinter.*" EXCLUDE    # ./lib-dynload/_tkinter.co
    PATTERN "idlelib" EXCLUDE                   # ./idlelib
    PATTERN "test" EXCLUDE                      # ./test
    PATTERN "turtledemo" EXCLUDE                # ./turtledemo
    PATTERN "turtle.py" EXCLUDE                 # ./turtle.py
    PATTERN "wininst*.exe" EXCLUDE              # from distutils, avoid malware false positive
  )
endfunction()

# -----------------------------------------------------------------------------
# Install Targets (Platform Specific)

if(UNIX AND NOT APPLE)

  if(PLATFORM_BUNDLED_LIBRARIES AND TARGETDIR_LIB)
    install(
      FILES ${PLATFORM_BUNDLED_LIBRARIES}
      DESTINATION ${TARGETDIR_LIB}
    )
  endif()

  # There are a few differences between portable and system install.
  if(WITH_PYTHON_MODULE)
    if(WITH_INSTALL_PORTABLE)
      install(
        TARGETS blender
        DESTINATION ${TARGETDIR_BPY}
      )
    else()
      install(
        TARGETS blender
        LIBRARY DESTINATION ${TARGETDIR_BPY}
      )
    endif()

    # none of the other files are needed currently
  elseif(WITH_INSTALL_PORTABLE)
    set(BLENDER_BIN "blender")
    install(
      TARGETS blender
      DESTINATION "."
    )

    if(WITH_CPU_CHECK)
      install(
        TARGETS blender_cpu_check
        DESTINATION "./lib"
      )
    endif()

    install(
      FILES ${CMAKE_SOURCE_DIR}/release/freedesktop/blender.desktop
      DESTINATION "."
      RENAME angelo.desktop
    )
    install(
      FILES
        ${CMAKE_SOURCE_DIR}/release/freedesktop/icons/scalable/apps/angelo.svg
        ${CMAKE_SOURCE_DIR}/release/freedesktop/icons/symbolic/apps/angelo-symbolic.svg
      DESTINATION "."
    )

    if(WITH_BLENDER_THUMBNAILER)
      install(
        TARGETS blender-thumbnailer
        DESTINATION "."
      )
    endif()

    # NOTE: there is a bug in CMake 3.25.1 where `LIBDIR` is reported as undefined.
    if(NOT DEFINED LIBDIR)
      # Pass.
    elseif(EXISTS ${LIBDIR})
      install(
        PROGRAMS
        ${CMAKE_SOURCE_DIR}/release/bin/blender-launcher
        DESTINATION "."
      )
    endif()
    # What people run: `angelo` resolves its own folder and starts the app through blender-launcher
    # (doc/angelo/releasing.rst, "Linux package").
    install(
      PROGRAMS ${CMAKE_SOURCE_DIR}/release/bin/angelo
      DESTINATION "."
    )
    # The bundled agent runtime (agent_runtime.json, platform `linux`), beside the executable as on Windows.
    # Development and CI builds name no runtime folder and bundle none.
    if(ANGELO_AGENT_RUNTIME_DIR OR ANGELO_REQUIRE_AGENT_RUNTIME)
      angelo_install_agent_runtime(linux ".")
    endif()
  else()
    # main blender binary
    set(BLENDER_BIN "bin/blender")
    install(
      TARGETS blender
      DESTINATION "./bin"
    )
    # Misc files.
    install(
      FILES ${CMAKE_SOURCE_DIR}/release/freedesktop/blender.desktop
      DESTINATION "./share/applications"
      RENAME angelo.desktop
    )
    configure_file(
      ${CMAKE_SOURCE_DIR}/release/freedesktop/angelo.metainfo.xml.in
      ${CMAKE_BINARY_DIR}/release/freedesktop/${ANGELO_LINUX_DESKTOP_ID}.metainfo.xml
      @ONLY
    )
    install(
      FILES ${CMAKE_BINARY_DIR}/release/freedesktop/${ANGELO_LINUX_DESKTOP_ID}.metainfo.xml
      DESTINATION "./share/metainfo"
    )
    install(
      FILES ${CMAKE_SOURCE_DIR}/release/freedesktop/icons/scalable/apps/angelo.svg
      DESTINATION "./share/icons/hicolor/scalable/apps"
    )
    install(
      FILES ${CMAKE_SOURCE_DIR}/release/freedesktop/icons/symbolic/apps/angelo-symbolic.svg
      DESTINATION "./share/icons/hicolor/symbolic/apps"
    )
    if(WITH_BLENDER_THUMBNAILER)
      install(
        TARGETS blender-thumbnailer
        DESTINATION "./bin"
      )
    endif()
  endif()

  if(WITH_PYTHON AND WITH_PYTHON_INSTALL)
    # Install executable
    install(
      PROGRAMS ${PYTHON_EXECUTABLE}
      DESTINATION ${TARGETDIR_VER}/python/bin
    )

    if(DEFINED LIBDIR)
      # Pre-compiled libraries, copy over complete lib directory.
      install_dir(
        ${PYTHON_LIBPATH}
        ${TARGETDIR_VER}/python
      )
      # When linking an external ABI-compatible cp313 runtime (e.g. ~/.compiler-toolchain/cpython),
      # preserve Blender's precompiled LIBDIR site-packages and any required stdlib lib-dynload
      # extensions (e.g. _lzma, _bz2, _sqlite3, _ssl) omitted from the external runtime.
      if(NOT "${PYTHON_LIBPATH}" STREQUAL "${LIBDIR}/python/lib" AND
         EXISTS "${LIBDIR}/python/lib/python${PYTHON_VERSION}/site-packages")
        install_dir(
          ${LIBDIR}/python/lib/python${PYTHON_VERSION}/site-packages
          ${TARGETDIR_VER}/python/lib/python${PYTHON_VERSION}
        )
      endif()
      if(NOT "${PYTHON_LIBPATH}" STREQUAL "${LIBDIR}/python/lib" AND
         EXISTS "${LIBDIR}/python/lib/python${PYTHON_VERSION}/lib-dynload")
        foreach(_py_req_mod _lzma _bz2 _sqlite3 _ssl _hashlib _ctypes zlib)
          file(GLOB _ext_mod_found "${PYTHON_LIBPATH}/python${PYTHON_VERSION}/lib-dynload/${_py_req_mod}.cpython-*.so")
          if(NOT _ext_mod_found)
            file(GLOB _libdir_mod_found "${LIBDIR}/python/lib/python${PYTHON_VERSION}/lib-dynload/${_py_req_mod}.cpython-*.so")
            if(_libdir_mod_found)
              message(STATUS "Angelo Python: preserving ${_py_req_mod} from LIBDIR (missing in external PYTHON_LIBPATH)")
              install(
                FILES ${_libdir_mod_found}
                DESTINATION ${TARGETDIR_VER}/python/lib/python${PYTHON_VERSION}/lib-dynload
              )
            endif()
          endif()
        endforeach()
        unset(_py_req_mod)
        unset(_ext_mod_found)
        unset(_libdir_mod_found)
      endif()
    else()
      # System libraries.
      install(
        PROGRAMS ${PYTHON_EXECUTABLE}
        DESTINATION ${TARGETDIR_VER}/python/bin
      )

      # On some platforms (like openSUSE) Python is linked to be used from `lib64` directory.
      # determine this from Python's libraries path.
      # Ugh, its possible `lib64` is just a symbolic-link to `lib`
      # which causes incorrect use of `lib64`.
      file(REAL_PATH ${PYTHON_LIBPATH} _pypath_real)
      if(${_pypath_real} MATCHES "lib64$")
        set(_target_LIB "lib64")
      else()
        set(_target_LIB "lib")
      endif()
      unset(_pypath_real)

      # Copy the systems python into the install directory:
      # install(CODE "message(\"copying a subset of the systems python...\")")
      install(
        DIRECTORY ${PYTHON_LIBPATH}/python${PYTHON_VERSION}
        DESTINATION ${TARGETDIR_VER}/python/${_target_LIB}
        PATTERN "__pycache__" EXCLUDE               # * any cache *
        PATTERN "config-${PYTHON_VERSION}/*.a" EXCLUDE  # static lib
        PATTERN "lib2to3" EXCLUDE                   # ./lib2to3
        PATTERN "site-packages/*" EXCLUDE           # ./site-packages/*
        PATTERN "tkinter" EXCLUDE                   # ./tkinter
        PATTERN "lib-dynload/_tkinter.*" EXCLUDE    # ./lib-dynload/_tkinter.co
        PATTERN "idlelib" EXCLUDE                   # ./idlelib
        PATTERN "test" EXCLUDE                      # ./test
        PATTERN "turtledemo" EXCLUDE                # ./turtledemo
        PATTERN "turtle.py" EXCLUDE                 # ./turtle.py
        PATTERN "wininst*.exe" EXCLUDE              # from distutils, avoid malware false positive
      )

      # Needed for `distutils/pip`.
      # Get the last part of the include dir, will be `python{version}{abiflag}`.
      cmake_path(GET PYTHON_INCLUDE_DIR FILENAME _py_inc_suffix)
      install(
        FILES ${PYTHON_INCLUDE_DIR}/pyconfig.h
        DESTINATION ${TARGETDIR_VER}/python/include/${_py_inc_suffix}
      )
      unset(_py_inc_suffix)

      if(WITH_PYTHON_INSTALL_NUMPY)
        # Install to the same directory as the source, so debian-like
        # distributions are happy with their policy.
        set(_suffix "site-packages")
        if(${PYTHON_NUMPY_PATH} MATCHES "dist-packages")
          set(_suffix "dist-packages")
        endif()
        install(
          DIRECTORY ${PYTHON_NUMPY_PATH}/numpy
          DESTINATION ${TARGETDIR_VER}/python/${_target_LIB}/python${PYTHON_VERSION}/${_suffix}
          PATTERN "__pycache__" EXCLUDE   # * any cache *
          PATTERN "*.pyc" EXCLUDE         # * any cache *
          PATTERN "*.pyo" EXCLUDE         # * any cache *
          PATTERN "oldnumeric" EXCLUDE    # ./oldnumeric
          PATTERN "doc" EXCLUDE           # ./doc
          PATTERN "tests" EXCLUDE         # ./tests
          PATTERN "f2py" EXCLUDE          # ./f2py - fortran/python interface code, not for blender.
          PATTERN "include" EXCLUDE       # include dirs all over, we won't use NumPy/CAPI
          PATTERN "*.h" EXCLUDE           # some includes are not in include dirs
          PATTERN "*.a" EXCLUDE           # ./core/lib/libnpymath.a - for linking, we don't need.
        )
        install(
          DIRECTORY ${PYTHON_NUMPY_PATH}/Cython
          DESTINATION ${TARGETDIR_VER}/python/${_target_LIB}/python${PYTHON_VERSION}/${_suffix}
          PATTERN "__pycache__" EXCLUDE           # * any cache *
          PATTERN "*.pyc" EXCLUDE                 # * any cache *
          PATTERN "*.pyo" EXCLUDE                 # * any cache *
        )
        install(
          FILES ${PYTHON_NUMPY_PATH}/cython.py
          DESTINATION ${TARGETDIR_VER}/python/${_target_LIB}/python${PYTHON_VERSION}/${_suffix}
        )
        unset(_suffix)
      endif()

      if(WITH_USD)
        # Install to the same directory as the source, so debian-like
        # distributions are happy with their policy.
        set(_suffix "site-packages")
        if(0) # TODO: `PYTHON_USD_PATH` isn't defined anywhere.
          if(${PYTHON_USD_PATH} MATCHES "dist-packages")
            set(_suffix "dist-packages")
          endif()
        endif()
        install(
          DIRECTORY ${USD_LIBRARY_DIR}/python/
          DESTINATION ${TARGETDIR_VER}/python/${_target_LIB}/python${PYTHON_VERSION}/${_suffix}
          PATTERN "__pycache__" EXCLUDE           # * any cache *
          PATTERN "*.pyc" EXCLUDE                 # * any cache *
          PATTERN "*.pyo" EXCLUDE                 # * any cache *
        )
        unset(_suffix)
      endif()

      if(WITH_PYTHON_INSTALL_ZSTANDARD)
        # Install to the same directory as the source, so debian-like
        # distributions are happy with their policy.
        set(_suffix "site-packages")
        if(${PYTHON_ZSTANDARD_PATH} MATCHES "dist-packages")
          set(_suffix "dist-packages")
        endif()
        install(
          DIRECTORY ${PYTHON_ZSTANDARD_PATH}/zstandard
          DESTINATION ${TARGETDIR_VER}/python/${_target_LIB}/python${PYTHON_VERSION}/${_suffix}
          PATTERN "__pycache__" EXCLUDE           # * any cache *
          PATTERN "*.pyc" EXCLUDE                 # * any cache *
          PATTERN "*.pyo" EXCLUDE                 # * any cache *
        )
        unset(_suffix)
      endif()

      # Copy requests, we need to generalize site-packages.
      if(WITH_PYTHON_INSTALL_REQUESTS)
        set(_suffix "site-packages")
        if(${PYTHON_REQUESTS_PATH} MATCHES "dist-packages")
          set(_suffix "dist-packages")
        endif()
        install(
          DIRECTORY ${PYTHON_REQUESTS_PATH}/requests
          DESTINATION ${TARGETDIR_VER}/python/${_target_LIB}/python${PYTHON_VERSION}/${_suffix}
          PATTERN "__pycache__" EXCLUDE           # * any cache *
          PATTERN "*.pyc" EXCLUDE                 # * any cache *
          PATTERN "*.pyo" EXCLUDE                 # * any cache *
        )
        # On some platforms requests does have extra dependencies.
        #
        # Either `chardet` or `charset_normalizer` is used, depending on the version of Python.
        # The code below silently skips the one that's not available, so we can list both here.
        set(_requests_deps "certifi" "chardet" "charset_normalizer" "idna" "urllib3")
        foreach(_requests_dep ${_requests_deps})
          if(EXISTS ${PYTHON_REQUESTS_PATH}/${_requests_dep})
            install(
              DIRECTORY ${PYTHON_REQUESTS_PATH}/${_requests_dep}
              DESTINATION ${TARGETDIR_VER}/python/${_target_LIB}/python${PYTHON_VERSION}/${_suffix}
              PATTERN "__pycache__" EXCLUDE           # * any cache *
              PATTERN "*.pyc" EXCLUDE                 # * any cache *
              PATTERN "*.pyo" EXCLUDE                 # * any cache *
            )
          endif()
        endforeach()
        if(EXISTS ${PYTHON_REQUESTS_PATH}/six.py)
          install(
            FILES ${PYTHON_REQUESTS_PATH}/six.py
            DESTINATION ${TARGETDIR_VER}/python/${_target_LIB}/python${PYTHON_VERSION}/${_suffix}
          )
        endif()
        unset(_requests_dep)
        unset(_requests_deps)
        unset(_suffix)
      endif()
      unset(_target_LIB)
    endif()

    if(WITH_INSTALL_PORTABLE)
      # The script uses the version of Python installed with Blender,
      # so it must only be inside installed if `WITH_PYTHON AND WITH_PYTHON_INSTALL`
      # are active.
      cmake_path(GET PYTHON_EXECUTABLE FILENAME PYTHON_EXECUTABLE_NAME_ONLY)
      configure_file(
        ${CMAKE_SOURCE_DIR}/release/freedesktop/scripts/blender-system-info.sh.in
        ${CMAKE_BINARY_DIR}/release/freedesktop/scripts/blender-system-info.sh
        @ONLY
      )
      unset(PYTHON_EXECUTABLE_NAME_ONLY)
      install(
        PROGRAMS ${CMAKE_BINARY_DIR}/release/freedesktop/scripts/blender-system-info.sh
        DESTINATION "."
      )
    endif()
  endif()

elseif(WIN32)
  if(WITH_WINDOWS_EXTERNAL_MANIFEST)
    install(
      FILES ${CMAKE_BINARY_DIR}/blender.exe.manifest
      DESTINATION "."
      RENAME ${ANGELO_WIN_EXE_NAME}.manifest
    )
    install(
      FILES ${CMAKE_BINARY_DIR}/blender.exe.manifest
      DESTINATION "."
      RENAME ${ANGELO_WIN_LAUNCHER_NAME}.manifest
    )
    if(TARGET angelo-lite AND NOT WITH_PYTHON_MODULE)
      install(
        FILES ${CMAKE_BINARY_DIR}/blender.exe.manifest
        COMPONENT ${ANGELO_WIN_INSTALL_COMPONENT}
        DESTINATION "."
        RENAME angelo-lite.exe.manifest
      )
    endif()
  endif()
  windows_install_shared_manifest(
    FILES ${LIBDIR}/epoxy/bin/epoxy-0.dll
    ALL
  )

  if(WITH_VULKAN_BACKEND)
    windows_install_shared_manifest(
      FILES ${LIBDIR}/vulkan/bin/vulkan-1.dll
      ALL
    )
  endif()

  # 4.1 FFTW libs need to be installed, in 4.2 FFTW got turned into a static lib
  # and the files below no longer exist.
  if(EXISTS ${LIBDIR}/fftw3/lib/fftw3.dll)
    windows_install_shared_manifest(
      FILES
        ${LIBDIR}/fftw3/lib/fftw3.dll
        ${LIBDIR}/fftw3/lib/fftw3f.dll
      ALL
    )
  endif()
  if(MSVC_ASAN)
    # The ASAN DLL's can be found in the same directory as the compiler,
    # this is the easiest way to find these.
    string(
      REPLACE "cl.exe" "clang_rt.asan_dynamic-x86_64.dll"
      ASAN_DLL ${CMAKE_C_COMPILER})
    string(
      REPLACE "cl.exe" "clang_rt.asan_dbg_dynamic-x86_64.dll"
      ASAN_DEBUG_DLL ${CMAKE_C_COMPILER}
    )
    if(NOT EXISTS "${ASAN_DLL}")
      message(
        FATAL_ERROR
        "ASAN is enabled, but the ASAN runtime is not detected, "
        "this is an optional component during the MSVC install, please install it"
      )
    endif()
    windows_install_shared_manifest(
      FILES ${ASAN_DLL}
      RELEASE
    )
    windows_install_shared_manifest(
      FILES ${ASAN_DEBUG_DLL}
      DEBUG
    )
    unset(ASAN_DLL)
    unset(ASAN_DEBUG_DLL)
  endif()
  if(EXISTS ${LIBDIR}/openexr/bin/Iex.dll)
    windows_install_shared_manifest(
      FILES
        ${LIBDIR}/openexr/bin/Iex.dll
        ${LIBDIR}/openexr/bin/IlmThread.dll
        ${LIBDIR}/openexr/bin/OpenEXRCore.dll
        ${LIBDIR}/openexr/bin/OpenEXRUtil.dll
        ${LIBDIR}/openexr/bin/OpenEXR.dll
        ${LIBDIR}/imath/bin/imath.dll
      RELEASE
    )
    windows_install_shared_manifest(
      FILES
        ${LIBDIR}/openexr/bin/Iex_d.dll
        ${LIBDIR}/openexr/bin/IlmThread_d.dll
        ${LIBDIR}/openexr/bin/OpenEXRCore_d.dll
        ${LIBDIR}/openexr/bin/OpenEXRUtil_d.dll
        ${LIBDIR}/openexr/bin/OpenEXR_d.dll
        ${LIBDIR}/imath/bin/imath_d.dll
      DEBUG
    )
  endif()
  if(EXISTS ${LIBDIR}/openimageio/bin/openimageio.dll)
    windows_install_shared_manifest(
      FILES
        ${LIBDIR}/openimageio/bin/openimageio.dll
        ${LIBDIR}/openimageio/bin/openimageio_util.dll
      RELEASE
    )
    windows_install_shared_manifest(
      FILES
        ${LIBDIR}/openimageio/bin/openimageio_d.dll
        ${LIBDIR}/openimageio/bin/openimageio_util_d.dll
      DEBUG
    )
  endif()

  if(EXISTS ${LIBDIR}/gmp/lib/gmp-10.dll)
    set(GMP_DLL ${LIBDIR}/gmp/lib/gmp-10.dll)
  else()
    set(GMP_DLL ${LIBDIR}/gmp/lib/libgmp-10.dll)
  endif()

  windows_install_shared_manifest(
    FILES ${GMP_DLL}
    ALL
  )
  unset(GMP_DLL)

  windows_install_shared_manifest(
    FILES ${LIBDIR}/gmp/lib/libgmpxx.dll
    RELEASE
  )
  windows_install_shared_manifest(
    FILES ${LIBDIR}/gmp/lib/libgmpxx_d.dll
    DEBUG
  )

  if(WITH_WINDOWS_RELEASE_PDB)
    if(MSVC_CLANG AND WITH_WINDOWS_RELEASE_STRIPPED_PDB)
      # clang-cl doesn't support stripped pdbs yet, it takes the /PDBSTRIPPED argument
      # without errors, but will just proceed to not do anything with it. So for now
      # just call pdbcopy manually to create the stripped pdb.
      if(CMAKE_SYSTEM_PROCESSOR STREQUAL "ARM64")
        set(SDK_SEARCH_DIR $ENV{WindowsSdkDir}/Debuggers/arm64)
      else()
        set(SDK_SEARCH_DIR $ENV{WindowsSdkDir}/Debuggers/x64)
      endif()
      find_program(PDBCOPY_EXECUTABLE
        NAMES
          pdbcopy
        HINTS
          ${SDK_SEARCH_DIR}
      )
      if(PDBCOPY_EXECUTABLE)
        add_custom_command(
          TARGET blender POST_BUILD
          COMMAND
            ${CMAKE_COMMAND} -E
            rm -f ${CMAKE_CURRENT_BINARY_DIR}/${CMAKE_BUILD_TYPE}/blender_public.pdb
          COMMAND
            ${PDBCOPY_EXECUTABLE} $<TARGET_PDB_FILE:blender>
            ${CMAKE_CURRENT_BINARY_DIR}/${CMAKE_BUILD_TYPE}/blender_public.pdb -p
          COMMENT "Stripping PDB file..."
        )
      else()
        message(WARNING "pdbcopy not found in ${SDK_SEARCH_DIR}. PDB stripping will be skipped.")
        set(WITH_WINDOWS_RELEASE_STRIPPED_PDB off)
      endif()
    endif()

    # Angelo: the PDB, even stripped, records every source path of the build machine, so the installer does not
    # carry it (doc/angelo/releasing.rst, "No builder paths"); the release keeps blender_public.pdb and
    # blender_private.pdb from the build folder to symbolicate crash reports.
    option(ANGELO_SHIP_WINDOWS_PDB "Install blender.pdb with the app (it records the build machine's source paths)" OFF)
    mark_as_advanced(ANGELO_SHIP_WINDOWS_PDB)
    if(NOT ANGELO_SHIP_WINDOWS_PDB)
      # Not installed.
    elseif(WITH_WINDOWS_RELEASE_STRIPPED_PDB)
      # Icky hack for older CMAKE from https://stackoverflow.com/a/21198501
      # `$<CONFIG>` will work in newer CMAKE but the version currently (3.12)
      # on the build-bot does not support this endeavor.
      install(
        FILES ${CMAKE_CURRENT_BINARY_DIR}/\${CMAKE_INSTALL_CONFIG_NAME}/blender_public.pdb
        DESTINATION "."
        RENAME blender.pdb
        CONFIGURATIONS Release
      )
    else()
      install(
        FILES $<TARGET_PDB_FILE:blender>
        DESTINATION "."
        RENAME blender.pdb
        CONFIGURATIONS Release
      )
    endif()
  endif()

  windows_install_shared_manifest(
    FILES ${LIBDIR}/openvdb/bin/openvdb.dll
    RELEASE
  )
  windows_install_shared_manifest(
    FILES ${LIBDIR}/openvdb/bin/openvdb_d.dll
    DEBUG
  )

  windows_install_shared_manifest(
    FILES
      ${LIBDIR}/materialx/bin/MaterialXCore.dll
      ${LIBDIR}/materialx/bin/MaterialXFormat.dll
      ${LIBDIR}/materialx/bin/MaterialXGenGlsl.dll
      ${LIBDIR}/materialx/bin/MaterialXGenMdl.dll
      ${LIBDIR}/materialx/bin/MaterialXGenOsl.dll
      ${LIBDIR}/materialx/bin/MaterialXGenShader.dll
    RELEASE
  )
  if(EXISTS ${LIBDIR}/materialx/bin/MaterialXRender.dll) # 3.6+
    windows_install_shared_manifest(
      FILES
        ${LIBDIR}/materialx/bin/MaterialXRender.dll
        ${LIBDIR}/materialx/bin/MaterialXRenderGlsl.dll
        ${LIBDIR}/materialx/bin/MaterialXRenderHw.dll
        ${LIBDIR}/materialx/bin/MaterialXRenderOsl.dll
      RELEASE
    )
    windows_install_shared_manifest(
      FILES
        ${LIBDIR}/materialx/bin/MaterialXRender_d.dll
        ${LIBDIR}/materialx/bin/MaterialXRenderGlsl_d.dll
        ${LIBDIR}/materialx/bin/MaterialXRenderHw_d.dll
        ${LIBDIR}/materialx/bin/MaterialXRenderOsl_d.dll
      DEBUG
    )
  endif()
  if(EXISTS ${LIBDIR}/materialx/bin/MaterialXGenMsl.dll) # 4.1+
    windows_install_shared_manifest(
      FILES
        ${LIBDIR}/materialx/bin/MaterialXGenMsl.dll
      RELEASE
    )
    windows_install_shared_manifest(
      FILES
        ${LIBDIR}/materialx/bin/MaterialXGenMsl_d.dll
      DEBUG
    )
  endif()
  windows_install_shared_manifest(
    FILES
      ${LIBDIR}/materialx/bin/MaterialXCore_d.dll
      ${LIBDIR}/materialx/bin/MaterialXFormat_d.dll
      ${LIBDIR}/materialx/bin/MaterialXGenGlsl_d.dll
      ${LIBDIR}/materialx/bin/MaterialXGenMdl_d.dll
      ${LIBDIR}/materialx/bin/MaterialXGenOsl_d.dll
      ${LIBDIR}/materialx/bin/MaterialXGenShader_d.dll
    DEBUG
  )

  if(WITH_PYTHON)
    string(REPLACE "." "" _PYTHON_VERSION_NO_DOTS ${PYTHON_VERSION})

    if(NOT WITH_PYTHON_MODULE)
      if(NOT CMAKE_C_COMPILER_ID STREQUAL "GNU")
        install(
          FILES
            ${LIBDIR}/python/${_PYTHON_VERSION_NO_DOTS}/bin/python${_PYTHON_VERSION_NO_DOTS}.dll
            ${LIBDIR}/python/${_PYTHON_VERSION_NO_DOTS}/bin/python3.dll
          DESTINATION ${TARGETDIR_EXE}
          CONFIGURATIONS Release;RelWithDebInfo;MinSizeRel
        )

        install(
          FILES
            ${LIBDIR}/python/${_PYTHON_VERSION_NO_DOTS}/bin/python${_PYTHON_VERSION_NO_DOTS}_d.dll
            ${LIBDIR}/python/${_PYTHON_VERSION_NO_DOTS}/bin/python3_d.dll
          DESTINATION ${TARGETDIR_EXE}
          CONFIGURATIONS Debug
        )
      endif()
    endif()

    # VFX libs are bundled with both Blender executable and Python module.
    if(WITH_PYTHON_INSTALL OR WITH_PYTHON_MODULE)
      # NOTE: as far as python is concerned `RelWithDebInfo`
      # is not debug since its without debug flags.

      install(DIRECTORY DESTINATION ${TARGETDIR_VER}/python)
      install(DIRECTORY DESTINATION ${TARGETDIR_VER}/python/lib)

      install(
        DIRECTORY ${LIBDIR}/python/${_PYTHON_VERSION_NO_DOTS}/lib
        DESTINATION ${BLENDER_VERSION}/python/
        CONFIGURATIONS Release;RelWithDebInfo;MinSizeRel
        PATTERN "*_d.*" EXCLUDE                 # * debug libraries *
        PATTERN "__pycache__" EXCLUDE           # * any cache *
        PATTERN "*.pyc" EXCLUDE                 # * any cache *
        PATTERN "*.pyo" EXCLUDE                 # * any cache *
        # Angelo: build artifacts never ship (they record the machine that built them; releasing.rst,
        # "No builder paths"): CPython's venv launcher symbols, numpy's static libraries.
        PATTERN "*.pdb" EXCLUDE
        PATTERN "*.exp" EXCLUDE
        PATTERN "*.ilk" EXCLUDE
        PATTERN "*.lib" EXCLUDE
        # Parity with Unix Python install exclusions (unused GUI/demo stdlib modules).
        PATTERN "lib2to3" EXCLUDE
        PATTERN "tkinter" EXCLUDE
        PATTERN "idlelib" EXCLUDE
        PATTERN "turtledemo" EXCLUDE
        PATTERN "turtle.py" EXCLUDE
        PATTERN "wininst*.exe" EXCLUDE
      )

      install(
        DIRECTORY ${LIBDIR}/python/${_PYTHON_VERSION_NO_DOTS}/lib
        DESTINATION ${BLENDER_VERSION}/python/
        CONFIGURATIONS Debug
        PATTERN "__pycache__" EXCLUDE           # * any cache *
        PATTERN "*.pyc" EXCLUDE                 # * any cache *
        PATTERN "*.pyo" EXCLUDE                 # * any cache *
      )

      install(
        DIRECTORY ${LIBDIR}/python/${_PYTHON_VERSION_NO_DOTS}/DLLs
        DESTINATION ${BLENDER_VERSION}/python
        CONFIGURATIONS Release;RelWithDebInfo;MinSizeRel
        PATTERN "*.pdb" EXCLUDE
        PATTERN "*_d.*" EXCLUDE
        PATTERN "_tkinter*" EXCLUDE
        PATTERN "tcl*.dll" EXCLUDE
        PATTERN "tk*.dll" EXCLUDE
      )

      install(
        DIRECTORY ${LIBDIR}/python/${_PYTHON_VERSION_NO_DOTS}/DLLs
        DESTINATION ${BLENDER_VERSION}/python
        CONFIGURATIONS Debug
      )

      install(
        FILES
          ${LIBDIR}/python/${_PYTHON_VERSION_NO_DOTS}/bin/python${_PYTHON_VERSION_NO_DOTS}.dll
          ${LIBDIR}/python/${_PYTHON_VERSION_NO_DOTS}/bin/python3.dll
          ${LIBDIR}/python/${_PYTHON_VERSION_NO_DOTS}/bin/python.exe
        DESTINATION ${BLENDER_VERSION}/python/bin
        CONFIGURATIONS Release;RelWithDebInfo;MinSizeRel
      )
      install(
        FILES
          ${LIBDIR}/python/${_PYTHON_VERSION_NO_DOTS}/bin/python${_PYTHON_VERSION_NO_DOTS}_d.dll
          ${LIBDIR}/python/${_PYTHON_VERSION_NO_DOTS}/bin/python3_d.dll
          ${LIBDIR}/python/${_PYTHON_VERSION_NO_DOTS}/bin/python_d.exe
        DESTINATION ${BLENDER_VERSION}/python/bin
        CONFIGURATIONS Debug
      )

      # This will only exist for 3.5+.
      if(EXISTS ${LIBDIR}/openimageio/lib/python${PYTHON_VERSION}/site-packages)
        install(
          DIRECTORY ${LIBDIR}/openimageio/lib/python${PYTHON_VERSION}/site-packages/
          DESTINATION ${TARGETDIR_SITE_PACKAGES}/
          CONFIGURATIONS Release;RelWithDebInfo;MinSizeRel
          PATTERN "__pycache__" EXCLUDE           # * any cache *
          PATTERN "*.pyc" EXCLUDE                 # * any cache *
          PATTERN "*.pyo" EXCLUDE                 # * any cache *
        )
      endif()
      if(EXISTS ${LIBDIR}/openimageio/lib/python${PYTHON_VERSION}_debug/site-packages)
        install(
          DIRECTORY ${LIBDIR}/openimageio/lib/python${PYTHON_VERSION}_debug/site-packages/
          DESTINATION ${TARGETDIR_SITE_PACKAGES}/
          CONFIGURATIONS Debug
          PATTERN "__pycache__" EXCLUDE           # * any cache *
          PATTERN "*.pyc" EXCLUDE                 # * any cache *
          PATTERN "*.pyo" EXCLUDE                 # * any cache *
        )
      endif()
      if(CMAKE_SYSTEM_PROCESSOR STREQUAL "ARM64")
        set(_openexr_arch arm64)
      else()
        set(_openexr_arch amd64)
      endif()
      install(
        FILES
          ${LIBDIR}/openexr/python/openEXR/OpenEXR.cp${_PYTHON_VERSION_NO_DOTS}-win_${_openexr_arch}.pyd
          ${LIBDIR}/openexr/python/openEXR/Imath.py
        DESTINATION ${TARGETDIR_SITE_PACKAGES}
        CONFIGURATIONS Release;RelWithDebInfo;MinSizeRel
      )
      install(
        FILES
          ${LIBDIR}/openexr/python/openEXR/OpenEXR_d.cp${_PYTHON_VERSION_NO_DOTS}-win_${_openexr_arch}.pyd
          ${LIBDIR}/openexr/python/openEXR/Imath.py
        DESTINATION ${TARGETDIR_SITE_PACKAGES}
        CONFIGURATIONS Debug
      )
      install(
        DIRECTORY ${LIBDIR}/opentimelineio/python/opentimelineio/
        DESTINATION ${TARGETDIR_SITE_PACKAGES}/opentimelineio/
        CONFIGURATIONS Release;RelWithDebInfo;MinSizeRel
        PATTERN "__pycache__" EXCLUDE           # * any cache *
        PATTERN "*.pyc" EXCLUDE                 # * any cache *
        PATTERN "*.pyo" EXCLUDE                 # * any cache *
        PATTERN "*_d.cp*" EXCLUDE                # * do not install debug libs *
      )
      install(
        DIRECTORY ${LIBDIR}/opentimelineio/python/opentimelineio/
        DESTINATION ${TARGETDIR_SITE_PACKAGES}/opentimelineio/
        CONFIGURATIONS Debug
        PATTERN "__pycache__" EXCLUDE           # * any cache *
        PATTERN "*.pyc" EXCLUDE                 # * any cache *
        PATTERN "*.pyo" EXCLUDE                 # * any cache *
      )
      install(
        DIRECTORY ${LIBDIR}/usd/lib/site-packages/
        DESTINATION ${TARGETDIR_SITE_PACKAGES}/
        CONFIGURATIONS Release;RelWithDebInfo;MinSizeRel
        PATTERN "__pycache__" EXCLUDE           # * any cache *
        PATTERN "*.pyc" EXCLUDE                 # * any cache *
        PATTERN "*.pyo" EXCLUDE                 # * any cache *
      )

      install(
        DIRECTORY ${LIBDIR}/usd/lib/debug/site-packages/
        DESTINATION ${TARGETDIR_SITE_PACKAGES}/
        CONFIGURATIONS Debug
        PATTERN "__pycache__" EXCLUDE           # * any cache *
        PATTERN "*.pyc" EXCLUDE                 # * any cache *
        PATTERN "*.pyo" EXCLUDE                 # * any cache *
      )

      # This will not exist for 3.4 and earlier `./lib` directories
      # to ease the transition, support both 3.4 and 3.5 `./lib` directories.
      if(EXISTS ${LIBDIR}/openvdb/python/pyopenvdb_d.pyd)
        install(
          FILES ${LIBDIR}/openvdb/python/pyopenvdb_d.pyd
          DESTINATION ${TARGETDIR_SITE_PACKAGES}
          CONFIGURATIONS Debug
        )
        install(
          FILES ${LIBDIR}/openvdb/python/pyopenvdb.pyd
          DESTINATION ${TARGETDIR_SITE_PACKAGES}
          CONFIGURATIONS Release;RelWithDebInfo;MinSizeRel
        )
      endif()

      # This will exist for 4.1 `./lib` directories.
      if(CMAKE_SYSTEM_PROCESSOR STREQUAL "ARM64")
        set(_openvdb_arch arm64)
      else()
        set(_openvdb_arch amd64)
      endif()

      # 4.3
      if(EXISTS ${LIBDIR}/openvdb/python/pyopenvdb_d.cp${_PYTHON_VERSION_NO_DOTS}-win_${_openvdb_arch}.pyd)
        install(
          FILES ${LIBDIR}/openvdb/python/pyopenvdb_d.cp${_PYTHON_VERSION_NO_DOTS}-win_${_openvdb_arch}.pyd
          DESTINATION ${TARGETDIR_SITE_PACKAGES}
          CONFIGURATIONS Debug
        )
        install(
          FILES ${LIBDIR}/openvdb/python/pyopenvdb.cp${_PYTHON_VERSION_NO_DOTS}-win_${_openvdb_arch}.pyd
          DESTINATION ${TARGETDIR_SITE_PACKAGES}
          CONFIGURATIONS Release;RelWithDebInfo;MinSizeRel
        )
      endif()
      # 4.4
      if(EXISTS ${LIBDIR}/openvdb/python/openvdb_d.cp${_PYTHON_VERSION_NO_DOTS}-win_${_openvdb_arch}.pyd)
        install(
          FILES ${LIBDIR}/openvdb/python/openvdb_d.cp${_PYTHON_VERSION_NO_DOTS}-win_${_openvdb_arch}.pyd
          DESTINATION ${TARGETDIR_SITE_PACKAGES}
          CONFIGURATIONS Debug
        )
        install(
          FILES ${LIBDIR}/openvdb/python/openvdb.cp${_PYTHON_VERSION_NO_DOTS}-win_${_openvdb_arch}.pyd
          DESTINATION ${TARGETDIR_SITE_PACKAGES}
          CONFIGURATIONS Release;RelWithDebInfo;MinSizeRel
        )
      endif()
      # MaterialX python bindings.
      # Check they exist so building against non `LIBDIR` Python works as expected.
      if(EXISTS ${LIBDIR}/materialx/python/Release/MaterialX)
        install(
          DIRECTORY ${LIBDIR}/materialx/python/Release/MaterialX
          DESTINATION ${TARGETDIR_SITE_PACKAGES}/
          CONFIGURATIONS Release;RelWithDebInfo;MinSizeRel
          PATTERN "__pycache__" EXCLUDE           # * any cache *
          PATTERN "*.pyc" EXCLUDE                 # * any cache *
          PATTERN "*.pyo" EXCLUDE                 # * any cache *
        )
      endif()
      if(EXISTS ${LIBDIR}/materialx/python/Debug/MaterialX)
        install(
          DIRECTORY ${LIBDIR}/materialx/python/Debug/MaterialX
          DESTINATION ${TARGETDIR_SITE_PACKAGES}/
          CONFIGURATIONS Debug
          PATTERN "__pycache__" EXCLUDE           # * any cache *
          PATTERN "*.pyc" EXCLUDE                 # * any cache *
          PATTERN "*.pyo" EXCLUDE                 # * any cache *
        )
      endif()
      # OpenEXR python bindings.
      # Check they exist so building against non `LIBDIR` Python works as expected.
      if(EXISTS ${LIBDIR}/openexr/python/Release/OpenEXR)
        install(
          DIRECTORY ${LIBDIR}/openexr/python/Release/OpenEXR
          DESTINATION ${TARGETDIR_SITE_PACKAGES}/
          CONFIGURATIONS Release;RelWithDebInfo;MinSizeRel
          PATTERN "__pycache__" EXCLUDE           # * any cache *
          PATTERN "*.pyc" EXCLUDE                 # * any cache *
          PATTERN "*.pyo" EXCLUDE                 # * any cache *
        )
      endif()
      if(EXISTS ${LIBDIR}/openexr/python/Debug/OpenEXR)
        install(
          DIRECTORY ${LIBDIR}/openexr/python/Debug/OpenEXR
          DESTINATION ${TARGETDIR_SITE_PACKAGES}/
          CONFIGURATIONS Debug
          PATTERN "__pycache__" EXCLUDE           # * any cache *
          PATTERN "*.pyc" EXCLUDE                 # * any cache *
          PATTERN "*.pyo" EXCLUDE                 # * any cache *
        )
      endif()
    endif()

    if(WITH_PYTHON_INSTALL)
      if(WINDOWS_PYTHON_DEBUG)
        install(
          FILES
            ${LIBDIR}/python/${_PYTHON_VERSION_NO_DOTS}/libs/python${_PYTHON_VERSION_NO_DOTS}.pdb
          DESTINATION "."
          CONFIGURATIONS Release;RelWithDebInfo;MinSizeRel
        )

        install(
          FILES
            ${LIBDIR}/python/${_PYTHON_VERSION_NO_DOTS}/libs/python${_PYTHON_VERSION_NO_DOTS}_d.pdb
          DESTINATION "."
          CONFIGURATIONS Debug
        )
      endif()
    endif()

  endif()

  # Filenames change slightly between FFMPEG versions check both 6.0 and fallback to 5.0
  # to ease the transition between versions.
  if(EXISTS "${LIBDIR}/ffmpeg/lib/avfilter-10.dll")
    windows_install_shared_manifest(
      FILES
        ${LIBDIR}/ffmpeg/lib/avfilter-10.dll
      ALL
    )
  endif()
  if(EXISTS "${LIBDIR}/ffmpeg/lib/avcodec-62.dll")
    windows_install_shared_manifest(
      FILES
        ${LIBDIR}/ffmpeg/lib/avcodec-62.dll
        ${LIBDIR}/ffmpeg/lib/avformat-62.dll
        ${LIBDIR}/ffmpeg/lib/avdevice-62.dll
        ${LIBDIR}/ffmpeg/lib/avutil-60.dll
        ${LIBDIR}/ffmpeg/lib/swscale-9.dll
        ${LIBDIR}/ffmpeg/lib/swresample-6.dll
        ${LIBDIR}/ffmpeg/lib/avfilter-11.dll
      ALL
    )
  elseif(EXISTS "${LIBDIR}/ffmpeg/lib/avcodec-61.dll")
    windows_install_shared_manifest(
      FILES
        ${LIBDIR}/ffmpeg/lib/avcodec-61.dll
        ${LIBDIR}/ffmpeg/lib/avformat-61.dll
        ${LIBDIR}/ffmpeg/lib/avdevice-61.dll
        ${LIBDIR}/ffmpeg/lib/avutil-59.dll
        ${LIBDIR}/ffmpeg/lib/swscale-8.dll
        ${LIBDIR}/ffmpeg/lib/swresample-5.dll
      ALL
    )
  elseif(EXISTS "${LIBDIR}/ffmpeg/lib/avcodec-60.dll")
    windows_install_shared_manifest(
      FILES
        ${LIBDIR}/ffmpeg/lib/avcodec-60.dll
        ${LIBDIR}/ffmpeg/lib/avformat-60.dll
        ${LIBDIR}/ffmpeg/lib/avdevice-60.dll
        ${LIBDIR}/ffmpeg/lib/avutil-58.dll
        ${LIBDIR}/ffmpeg/lib/swscale-7.dll
        ${LIBDIR}/ffmpeg/lib/swresample-4.dll
      ALL
    )
  else()
    windows_install_shared_manifest(
      FILES
        ${LIBDIR}/ffmpeg/lib/avcodec-59.dll
        ${LIBDIR}/ffmpeg/lib/avformat-59.dll
        ${LIBDIR}/ffmpeg/lib/avdevice-59.dll
        ${LIBDIR}/ffmpeg/lib/avutil-57.dll
        ${LIBDIR}/ffmpeg/lib/swscale-6.dll
        ${LIBDIR}/ffmpeg/lib/swresample-4.dll
      ALL
    )
  endif()
  if(EXISTS ${LIBDIR}/tbb/bin/tbb12.dll) # 4.4
    windows_install_shared_manifest(
      FILES
        ${LIBDIR}/tbb/bin/tbb12.dll
      RELEASE
    )
    windows_install_shared_manifest(
      FILES
        ${LIBDIR}/tbb/bin/tbb12_debug.dll
      DEBUG
    )
  else()
    windows_install_shared_manifest(
      FILES
        ${LIBDIR}/tbb/bin/tbb.dll
      RELEASE
    )
    windows_install_shared_manifest(
      FILES
        ${LIBDIR}/tbb/bin/tbb_debug.dll
      DEBUG
    )
  endif()
  if(WITH_TBB_MALLOC_PROXY)
    windows_install_shared_manifest(
      FILES
        ${LIBDIR}/tbb/bin/tbbmalloc.dll
        ${LIBDIR}/tbb/bin/tbbmalloc_proxy.dll
      RELEASE
    )
    windows_install_shared_manifest(
      FILES
        ${LIBDIR}/tbb/bin/tbbmalloc_debug.dll
        ${LIBDIR}/tbb/bin/tbbmalloc_proxy_debug.dll
      DEBUG
    )
    list(APPEND LIB ${TBB_MALLOC_LIBRARIES})
  endif()

  if(EXISTS ${LIBDIR}/sndfile/lib/sndfile.dll)
    set(SNDFILE_DLL ${LIBDIR}/sndfile/lib/sndfile.dll)
  else()
    set(SNDFILE_DLL ${LIBDIR}/sndfile/lib/libsndfile-1.dll)
  endif()

  windows_install_shared_manifest(
    FILES ${SNDFILE_DLL}
    ALL
  )
  unset(SNDFILE_DLL)

  windows_install_shared_manifest(
    FILES ${LIBDIR}/shaderc/bin/shaderc_shared.dll
    ALL
  )

  windows_install_shared_manifest(
    FILES ${LIBDIR}/meshoptimizer/bin/meshoptimizer.dll
    RELEASE
  )
  windows_install_shared_manifest(
    FILES ${LIBDIR}/meshoptimizer/bin/meshoptimizer_d.dll
    DEBUG
  )

  windows_install_shared_manifest(
    FILES ${LIBDIR}/draco/bin/draco.dll
    RELEASE
  )
  windows_install_shared_manifest(
    FILES ${LIBDIR}/draco/bin/draco_d.dll
    DEBUG
  )

  windows_install_shared_manifest(
    FILES ${LIBDIR}/ktx/bin/ktx.dll
    ALL
  )

  windows_install_shared_manifest(
    FILES
      ${LIBDIR}/openal/lib/OpenAL32.dll
    ALL
  )

  windows_install_shared_manifest(
    FILES ${LIBDIR}/sdl/bin/SDL3.dll
    ALL
  )

  if(WITH_SYSTEM_AUDASPACE)
    install(
      FILES
        ${LIBDIR}/audaspace/lib/audaspace.dll
        ${LIBDIR}/audaspace/lib/audaspace-c.dll
        ${LIBDIR}/audaspace/lib/audaspace-py.dll
      DESTINATION "."
    )
  endif()


  if(NOT WITH_PYTHON_MODULE)
    cmake_path(GET PYTHON_EXECUTABLE FILENAME PYTHON_EXECUTABLE_NAME_ONLY)
    # Configure then generate file. Note that this copies the literal generator
    # for the Python executable name. So the file needs to be generated afterwards
    # to get the correct name.
    configure_file(
      ${CMAKE_SOURCE_DIR}/release/windows/batch/blender_system_info.cmd.in
      ${CMAKE_BINARY_DIR}/release/windows/batch/blender_system_info.with_vars.cmd.in
      @ONLY
    )
    unset(PYTHON_EXECUTABLE_NAME_ONLY)
    # Replace Python executable generator with actual executable name.
    file(GENERATE
      OUTPUT ${CMAKE_BINARY_DIR}/release/windows/batch/blender_system_info_$<CONFIG>.cmd
      INPUT ${CMAKE_BINARY_DIR}/release/windows/batch/blender_system_info.with_vars.cmd.in
    )
    install(
      FILES
      ${CMAKE_BINARY_DIR}/release/windows/batch/blender_system_info_$<CONFIG>.cmd
      DESTINATION ${TARGETDIR_EXE}
      RENAME blender_system_info.cmd
    )
    if(WITH_CYCLES)
      install(
        FILES
          ${CMAKE_SOURCE_DIR}/release/windows/batch/blender_debug_cycles.cmd
        DESTINATION ${TARGETDIR_EXE}
      )
    endif()
    install(
      FILES
        ${CMAKE_SOURCE_DIR}/release/windows/batch/blender_debug_gpu.cmd
        ${CMAKE_SOURCE_DIR}/release/windows/batch/blender_debug_gpu_glitchworkaround.cmd
        ${CMAKE_SOURCE_DIR}/release/windows/batch/blender_debug_log.cmd
        ${CMAKE_SOURCE_DIR}/release/windows/batch/blender_factory_startup.cmd
        ${CMAKE_SOURCE_DIR}/release/windows/batch/blender_factory_startup_opengl.cmd
        ${CMAKE_SOURCE_DIR}/release/windows/batch/blender_factory_startup_vulkan.cmd
        ${CMAKE_SOURCE_DIR}/release/windows/batch/blender_startup_opengl.cmd
        ${CMAKE_SOURCE_DIR}/release/windows/batch/blender_startup_vulkan.cmd
        ${CMAKE_SOURCE_DIR}/release/windows/batch/blender_oculus.cmd
        ${CMAKE_SOURCE_DIR}/release/windows/batch/oculus.json
      DESTINATION ${TARGETDIR_EXE}
    )
  endif()

  if(WITH_BLENDER_THUMBNAILER)
    # Angelo: the DLL alone; `install(TARGETS)` would also install its import library (BlendThumb.lib), a build
    # artifact no installer carries (doc/angelo/releasing.rst, "No builder paths").
    install(
      FILES $<TARGET_FILE:BlendThumb>
      DESTINATION "."
    )
  endif()

  if(WITH_PYTHON_MODULE AND TARGETDIR_BPY)
    install(
      TARGETS blender
      LIBRARY DESTINATION ${TARGETDIR_BPY}
    )
  endif()

  if(PLATFORM_BUNDLED_LIBRARIES)
    windows_process_platform_bundled_libraries("${PLATFORM_BUNDLED_LIBRARIES}")
  endif()
elseif(APPLE)
  if(NOT WITH_PYTHON_MODULE)
    # Angelo bundle and executable identity, including the macOS app switcher.
    set_target_properties(blender PROPERTIES OUTPUT_NAME ${ANGELO_MACOS_EXECUTABLE})
  endif()

  set(OSX_APP_SOURCEDIR ${CMAKE_SOURCE_DIR}/release/darwin/Blender.app)

  # Setup `Info.plist`.
  execute_process(
    COMMAND date "+%Y-%m-%d"
    OUTPUT_VARIABLE BLENDER_DATE
    OUTPUT_STRIP_TRAILING_WHITESPACE
  )

  set_target_properties(blender PROPERTIES
    MACOSX_BUNDLE_INFO_PLIST ${OSX_APP_SOURCEDIR}/Contents/Info.plist
    MACOSX_BUNDLE_SHORT_VERSION_STRING "${ANGELO_APP_VERSION}"
    MACOSX_BUNDLE_LONG_VERSION_STRING "${ANGELO_APP_VERSION} (based on ${ANGELO_BASED_ON_NAME} ${ANGELO_BLENDER_BASE_VERSION}) ${BLENDER_DATE}"
    # Standard bundle properties the plist refers to (CMake passes only these through; the plist
    # reads the vendor and the imported document type straight from the identity variables).
    MACOSX_BUNDLE_GUI_IDENTIFIER "${ANGELO_MACOS_BUNDLE_ID}"
    MACOSX_BUNDLE_BUNDLE_NAME "${ANGELO_PRODUCT_NAME}"
    MACOSX_BUNDLE_COPYRIGHT "${ANGELO_COPYRIGHT}"
  )

  # Xcode Archiving support for distributing the application (Testflight, App Store Connect, etc...)
  set_target_properties(blender PROPERTIES
    XCODE_ATTRIBUTE_SKIP_INSTALL "NO"
    XCODE_ATTRIBUTE_INSTALL_PATH "$(LOCAL_APPS_DIR)"
  )

  if(WITH_BLENDER_THUMBNAILER)
    set(OSX_THUMBNAILER_SOURCEDIR ${OSX_APP_SOURCEDIR}/Contents/PlugIns/blender-thumbnailer.appex)
    set_target_properties(blender-thumbnailer PROPERTIES
      BUNDLE_EXTENSION appex
      MACOSX_BUNDLE_INFO_PLIST ${OSX_THUMBNAILER_SOURCEDIR}/Contents/Info.plist
      MACOSX_BUNDLE_SHORT_VERSION_STRING "${ANGELO_APP_VERSION}"
      MACOSX_BUNDLE_LONG_VERSION_STRING "${ANGELO_APP_VERSION} (based on ${ANGELO_BASED_ON_NAME} ${ANGELO_BLENDER_BASE_VERSION}) ${BLENDER_DATE}"
      MACOSX_BUNDLE_GUI_IDENTIFIER "${ANGELO_MACOS_THUMBNAILER_ID}"
      MACOSX_BUNDLE_BUNDLE_NAME "${ANGELO_PRODUCT_NAME} Thumbnailer"
    )
  endif()

  # Gather the date in finder-style.
  execute_process(
    COMMAND date "+%m/%d/%Y/%H:%M"
    OUTPUT_VARIABLE SETFILE_DATE
    OUTPUT_STRIP_TRAILING_WHITESPACE
  )

  # Give the bundle actual creation/modification date.
  #
  # Note that the directory might not yet exist, which happens when CMAKE is first run.
  if(NOT EXISTS ${EXECUTABLE_OUTPUT_PATH}/${ANGELO_MACOS_EXECUTABLE}.app)
    file(MAKE_DIRECTORY ${EXECUTABLE_OUTPUT_PATH}/${ANGELO_MACOS_EXECUTABLE}.app)
  endif()
  execute_process(
    COMMAND SetFile -d ${SETFILE_DATE} -m ${SETFILE_DATE} ${EXECUTABLE_OUTPUT_PATH}/${ANGELO_MACOS_EXECUTABLE}.app
  )

  set(BLENDER_BIN "bin/blender")
  install(
    TARGETS blender
    DESTINATION "."
  )

  install(
    FILES ${OSX_APP_SOURCEDIR}/Contents/PkgInfo
    DESTINATION "${ANGELO_MACOS_EXECUTABLE}.app/Contents"
  )

  # Only active Angelo resources: don't ship the obsolete Blender icon catalog.
  install(
    FILES
      ${CMAKE_SOURCE_DIR}/release/branding/angelo/exports/Angelo.icns
      ${CMAKE_SOURCE_DIR}/release/branding/angelo/exports/AngeloDocument.icns
    DESTINATION "${ANGELO_MACOS_EXECUTABLE}.app/Contents/Resources"
  )

  if(WITH_BLENDER_THUMBNAILER)
    install(
      TARGETS blender-thumbnailer
      DESTINATION "./${ANGELO_MACOS_EXECUTABLE}.app/Contents/PlugIns"
    )
  endif()

  # The agent runtime (patched Codex) in Contents/Helpers, Apple's place for helper tools
  # (build_files/cmake/angelo_agent_runtime.cmake).
  if(NOT WITH_PYTHON_MODULE)
    angelo_install_agent_runtime(macos "${ANGELO_MACOS_EXECUTABLE}.app")
  endif()

  if(PLATFORM_BUNDLED_LIBRARIES AND TARGETDIR_LIB)
    install(
      FILES ${PLATFORM_BUNDLED_LIBRARIES}
      DESTINATION ${TARGETDIR_LIB}
    )
  endif()

  if(WITH_VULKAN_BACKEND)
    install(
      FILES ${VULKAN_LIBRARY}
      DESTINATION ${TARGETDIR_LIB}
    )
  endif()

  # Python.
  if(WITH_PYTHON AND NOT WITH_PYTHON_MODULE AND NOT WITH_PYTHON_FRAMEWORK)
    # Copy the python libraries into the install directory.
    install_dir(
      ${PYTHON_LIBPATH}/python${PYTHON_VERSION}
      ${TARGETDIR_VER}/python/lib
    )
    # When linking an external ABI-compatible cp313 runtime (e.g. ~/.compiler-toolchain/cpython),
    # preserve Blender's precompiled LIBDIR site-packages (numpy, OIIO, OCIO, USD, OpenVDB, etc.)
    # and any required stdlib lib-dynload extensions (e.g. _lzma) omitted from the external runtime.
    if(DEFINED LIBDIR AND
       NOT "${PYTHON_LIBPATH}" STREQUAL "${LIBDIR}/python/lib" AND
       EXISTS "${LIBDIR}/python/lib/python${PYTHON_VERSION}/site-packages")
      install_dir(
        ${LIBDIR}/python/lib/python${PYTHON_VERSION}/site-packages
        ${TARGETDIR_VER}/python/lib/python${PYTHON_VERSION}
      )
    endif()
    if(DEFINED LIBDIR AND
       NOT "${PYTHON_LIBPATH}" STREQUAL "${LIBDIR}/python/lib" AND
       EXISTS "${LIBDIR}/python/lib/python${PYTHON_VERSION}/lib-dynload")
      foreach(_py_req_mod _lzma _bz2 _sqlite3 _ssl _hashlib _ctypes zlib)
        file(GLOB _ext_mod_found "${PYTHON_LIBPATH}/python${PYTHON_VERSION}/lib-dynload/${_py_req_mod}.cpython-*.so")
        if(NOT _ext_mod_found)
          file(GLOB _libdir_mod_found "${LIBDIR}/python/lib/python${PYTHON_VERSION}/lib-dynload/${_py_req_mod}.cpython-*.so")
          if(_libdir_mod_found)
            message(STATUS "Angelo Python: preserving ${_py_req_mod} from LIBDIR (missing in external PYTHON_LIBPATH)")
            install(
              FILES ${_libdir_mod_found}
              DESTINATION ${TARGETDIR_VER}/python/lib/python${PYTHON_VERSION}/lib-dynload
            )
          endif()
        endif()
      endforeach()
      unset(_py_req_mod)
      unset(_ext_mod_found)
      unset(_libdir_mod_found)
    endif()

    # Install Python executable.
    install(
      PROGRAMS ${PYTHON_EXECUTABLE}
      DESTINATION ${TARGETDIR_VER}/python/bin
    )

    # Needed for `distutils/pip`.
    # Get the last part of the include dir, will be `python{version}{abiflag}`.
    cmake_path(GET PYTHON_INCLUDE_DIR FILENAME _py_inc_suffix)
    install(
      FILES ${PYTHON_INCLUDE_DIR}/pyconfig.h
      DESTINATION ${TARGETDIR_VER}/python/include/${_py_inc_suffix}
    )
    unset(_py_inc_suffix)
  endif()

  if(WITH_PYTHON_MODULE AND TARGETDIR_BPY)
    install(
      TARGETS blender
      LIBRARY DESTINATION ${TARGETDIR_BPY}
    )
  endif()

  if(NOT WITH_PYTHON_MODULE AND WITH_PYTHON AND WITH_PYTHON_INSTALL)
    cmake_path(GET PYTHON_EXECUTABLE FILENAME PYTHON_EXECUTABLE_NAME_ONLY)
    configure_file(
      ${CMAKE_SOURCE_DIR}/release/darwin/scripts/blender-system-info.sh.in
      ${CMAKE_BINARY_DIR}/release/darwin/scripts/blender-system-info.sh
      @ONLY
    )
    unset(PYTHON_EXECUTABLE_NAME_ONLY)
    install(
      PROGRAMS ${CMAKE_BINARY_DIR}/release/darwin/scripts/blender-system-info.sh
      DESTINATION "${ANGELO_MACOS_EXECUTABLE}.app/Contents/Resources"
    )
  endif()

endif()

# Windows already installs these, for Unix we need to pick just the VFX libs from
# the site-packages directory.
if(WITH_PYTHON_MODULE AND LIBDIR AND NOT WIN32)
  # It's possible for a build using LIBDIR to reference a non-standard Python installation.
  cmake_path(IS_PREFIX LIBDIR "${PYTHON_INCLUDE_DIR}" NORMALIZE _is_python_in_libdir)
  if(_is_python_in_libdir)
    install(
      DIRECTORY ${LIBDIR}/python/lib/python${PYTHON_VERSION}/site-packages/MaterialX
      DESTINATION ${TARGETDIR_SITE_PACKAGES}
    )
    install(
      DIRECTORY ${LIBDIR}/python/lib/python${PYTHON_VERSION}/site-packages/OpenImageIO
      DESTINATION ${TARGETDIR_SITE_PACKAGES}
    )
    install(
      DIRECTORY ${LIBDIR}/python/lib/python${PYTHON_VERSION}/site-packages/PyOpenColorIO
      DESTINATION ${TARGETDIR_SITE_PACKAGES}
    )
    install(
      DIRECTORY ${LIBDIR}/python/lib/python${PYTHON_VERSION}/site-packages/oslquery
      DESTINATION ${TARGETDIR_SITE_PACKAGES} OPTIONAL
    )
    install(
      DIRECTORY ${LIBDIR}/python/lib/python${PYTHON_VERSION}/site-packages/pxr
      DESTINATION ${TARGETDIR_SITE_PACKAGES}
    )
    if(APPLE)
      set(_openvdb_filename
        openvdb.cpython-${PYTHON_VERSION_NO_DOTS}-darwin.so
      )
    else()
      set(_openvdb_filename
        openvdb.cpython-${PYTHON_VERSION_NO_DOTS}-${CMAKE_SYSTEM_PROCESSOR}-linux-gnu.so
      )
    endif()
    install(
      FILES ${LIBDIR}/python/lib/python${PYTHON_VERSION}/site-packages/${_openvdb_filename}
      DESTINATION ${TARGETDIR_SITE_PACKAGES}
    )
  endif()
  unset(_is_python_in_libdir)
endif()

# -----------------------------------------------------------------------------
# Generic Install, for all targets

if(DEFINED TARGETDIR_TEXT)

  configure_file(
    ${CMAKE_SOURCE_DIR}/release/text/readme.html
    ${CMAKE_BINARY_DIR}/release/text/readme.html
    @ONLY
  )
  list(APPEND BLENDER_TEXT_FILES
    ${CMAKE_BINARY_DIR}/release/text/readme.html
  )

  install(
    FILES ${BLENDER_TEXT_FILES}
    DESTINATION "${TARGETDIR_TEXT}"
  )

  install(
    DIRECTORY ${CMAKE_SOURCE_DIR}/release/license
    DESTINATION "${TARGETDIR_TEXT}"
  )
endif()

# Create a system extensions directory (users or administrators may populate this).
# This only contains a `readme.txt` explaining it's purpose.
install(
  DIRECTORY ${CMAKE_SOURCE_DIR}/release/extensions
  DESTINATION ${TARGETDIR_VER}
)

# Install more files specified elsewhere.
delayed_do_install(${TARGETDIR_VER})

unset(BLENDER_TEXT_FILES)
unset(TARGETDIR_TEXT)


# -----------------------------------------------------------------------------
# Geometry Icons

# Geometry icons.
get_property(_icon_names GLOBAL PROPERTY ICON_GEOM_NAMES)
set(_icon_files ${_icon_names})
list(TRANSFORM _icon_files PREPEND "${CMAKE_SOURCE_DIR}/release/datafiles/icons/")
list(TRANSFORM _icon_files APPEND ".dat")
install(
  FILES ${_icon_files}
  DESTINATION ${TARGETDIR_VER}/datafiles/icons
)

unset(_icon_names)
unset(_icon_files)


# -----------------------------------------------------------------------------
# Studio Lights

install(
  DIRECTORY ${CMAKE_SOURCE_DIR}/release/datafiles/studiolights
  DESTINATION ${TARGETDIR_VER}/datafiles
)


# -----------------------------------------------------------------------------
# Bundle assets

set(ASSET_BUNDLE_DIR ${CMAKE_SOURCE_DIR}/assets/)

if(EXISTS "${ASSET_BUNDLE_DIR}")
  install(
    DIRECTORY ${ASSET_BUNDLE_DIR}
    DESTINATION ${TARGETDIR_VER}/datafiles/assets
  )
endif()


# -----------------------------------------------------------------------------
# Setup link libraries

target_link_libraries(blender PRIVATE ${LIB})
unset(LIB)

setup_platform_linker_flags(blender)
setup_platform_linker_libs(blender)
setup_platform_linker_symbol_hiding(blender)

blender_target_include_dirs(blender ${INC})

# -----------------------------------------------------------------------------
# Unix (macOS/Linux) lazy dlopen bridges for USD/Hydra and Cycles OSL.

if(UNIX AND NOT WITH_PYTHON_MODULE AND (WITH_USD_LAZY_DLOPEN OR WITH_OSL_LAZY_DLOPEN))
  set(_angelo_bridge_targets)
  set(_angelo_bridge_args)

  if(WITH_USD_LAZY_DLOPEN)
    set(_usd_bridge_objs $<TARGET_OBJECTS:bf_io_usd_impl>)
    if(WITH_HYDRA)
      list(APPEND _usd_bridge_objs $<TARGET_OBJECTS:bf_render_hydra_impl>)
    endif()
    add_library(angelo_usd_bridge SHARED
      ${CMAKE_SOURCE_DIR}/source/blender/io/usd/intern/usd_lazy_bridge_export.cc
      ${_usd_bridge_objs}
    )
    target_include_directories(angelo_usd_bridge PRIVATE
      ${CMAKE_SOURCE_DIR}/source/blender/io/usd
      ${CMAKE_SOURCE_DIR}/source/blender/io/usd/intern
      ${CMAKE_SOURCE_DIR}/source/blender/io/common
      ${CMAKE_SOURCE_DIR}/source/blender/blenlib
      ${CMAKE_SOURCE_DIR}/source/blender/depsgraph
      ${CMAKE_SOURCE_DIR}/source/blender/makesdna
      ${CMAKE_SOURCE_DIR}/source/blender/makesrna
      ${CMAKE_BINARY_DIR}/source/blender/makesrna
      ${CMAKE_SOURCE_DIR}/intern/guardedalloc
    )
    target_include_directories(angelo_usd_bridge SYSTEM PRIVATE
      ${PYTHON_INCLUDE_DIRS}
    )
    target_link_libraries(angelo_usd_bridge
      PRIVATE bf::dependencies::optional::usd_runtime
      PRIVATE bf::dependencies::optional::tbb
      PRIVATE bf::dependencies::fmt
    )
    if(WITH_MATERIALX)
      target_link_libraries(angelo_usd_bridge PRIVATE MaterialXCore)
    endif()
    if(WITH_HYDRA)
      target_compile_definitions(angelo_usd_bridge PRIVATE WITH_HYDRA)
    endif()
    target_compile_options(angelo_usd_bridge PRIVATE -fPIC)
    if(APPLE)
      set_target_properties(angelo_usd_bridge PROPERTIES
        OUTPUT_NAME "angelo_usd_bridge"
        INSTALL_NAME_DIR "@rpath"
        BUILD_WITH_INSTALL_RPATH ON
        INSTALL_RPATH "@loader_path"
      )
      target_link_options(angelo_usd_bridge PRIVATE
        -Wl,-undefined,dynamic_lookup
        -Wl,-dead_strip
      )
    else()
      set_target_properties(angelo_usd_bridge PROPERTIES
        OUTPUT_NAME "angelo_usd_bridge"
        INSTALL_RPATH "$ORIGIN"
      )
      target_link_options(angelo_usd_bridge PRIVATE
        -Wl,--allow-shlib-undefined
      )
    endif()
    if(TARGETDIR_LIB)
      install(TARGETS angelo_usd_bridge LIBRARY DESTINATION ${TARGETDIR_LIB})
    endif()
    list(APPEND _angelo_bridge_targets angelo_usd_bridge)
    list(APPEND _angelo_bridge_args --bridge $<TARGET_FILE:angelo_usd_bridge>)
  endif()

  if(WITH_OSL_LAZY_DLOPEN)
    if(TARGETDIR_LIB)
      install(TARGETS angelo_osl_bridge LIBRARY DESTINATION ${TARGETDIR_LIB})
    endif()
    list(APPEND _angelo_bridge_targets angelo_osl_bridge)
    list(APPEND _angelo_bridge_args --bridge $<TARGET_FILE:angelo_osl_bridge>)
  endif()

  add_dependencies(blender ${_angelo_bridge_targets})

  if(APPLE)
    set(_angelo_bridge_base_map "${CMAKE_SOURCE_DIR}/source/creator/symbols_apple_exported.map")
    set(_angelo_bridge_format "darwin")
  else()
    set(_angelo_bridge_base_map "${CMAKE_SOURCE_DIR}/source/creator/symbols_unix.map")
    set(_angelo_bridge_format "elf")
  endif()

  add_custom_command(
    TARGET blender PRE_LINK
    COMMAND ${PYTHON_EXECUTABLE}
      "${CMAKE_SOURCE_DIR}/scripts/angelo/macos/gen_bridge_exports.py"
      --format "${_angelo_bridge_format}"
      --base-map "${_angelo_bridge_base_map}"
      --lib-dir "${CMAKE_BINARY_DIR}/lib"
      --extra-obj-dir "${CMAKE_CURRENT_BINARY_DIR}/CMakeFiles/blender.dir"
      ${_angelo_bridge_args}
      --out-map "${ANGELO_GENERATED_SYMBOLS_MAP}"
      --out-rsp "${ANGELO_GENERATED_BRIDGE_RSP}"
    COMMENT "Generating exported symbol list for lazy USD/OSL bridges"
    VERBATIM
  )
endif()

# -----------------------------------------------------------------------------
# USD registry.

# USD requires a set of JSON files that define the standard schemas.
# These files are required at runtime.
if(WITH_USD)
  add_definitions(-DWITH_USD)
  absolute_include_dirs(../blender/io/usd)
endif()

# Always install USD shared library and `datafiles` regardless if Blender
# itself uses them, the bundled Python module still needs it.
if((DEFINED LIBDIR) AND TARGETDIR_LIB)
  # On windows the USD library sits in `./blender.shared` copy the files
  # relative to the location of the USD DLL, if the DLL does not exist
  # assume we are linking against the static 3.5 lib.
  if(WITH_USD)
    if(WIN32 AND
        (
          EXISTS ${LIBDIR}/usd/lib/usd_usd_ms.dll OR  # USD 22.03
          EXISTS ${LIBDIR}/usd/lib/usd_ms.dll         # USD 22.11
        )
      )
      install(DIRECTORY
        ${USD_LIBRARY_DIR}/usd
        DESTINATION ${TARGETDIR_LIB}
      )
      install(DIRECTORY ${LIBDIR}/usd/plugin/usd/ DESTINATION "blender.shared/usd")
      # Angelo's confined asset resolver (io/usd/usd_confined_resolver.hh), beside USD's own plugins.
      install(DIRECTORY ${CMAKE_SOURCE_DIR}/source/blender/io/usd/plugin/ DESTINATION "blender.shared/usd")
    elseif(USD_PYTHON_SUPPORT)
      install(DIRECTORY
        ${USD_LIBRARY_DIR}/usd
        DESTINATION ${TARGETDIR_LIB}
      )
      install(DIRECTORY ${LIBDIR}/usd/plugin/usd/ DESTINATION ${TARGETDIR_LIB}/usd)
      # Angelo's confined asset resolver (io/usd/usd_confined_resolver.hh), beside USD's own plugins.
      # Always install as a resource plugin (Type: resource); in WITH_USD_LAZY_DLOPEN builds,
      # libangelo_usd_bridge.dylib is loaded on first `pxr` import via the confinement audit/import
      # hooks (outside ArGetResolver's __cxa_guard, avoiding a GIL <-> __cxa_guard AB-BA deadlock).
      install(DIRECTORY ${CMAKE_SOURCE_DIR}/source/blender/io/usd/plugin/ DESTINATION ${TARGETDIR_LIB}/usd)
    else()
      install(DIRECTORY
        ${USD_LIBRARY_DIR}/usd
        DESTINATION "${TARGETDIR_VER}/datafiles"
      )
      install(DIRECTORY ${LIBDIR}/usd/plugin/usd/ DESTINATION "${TARGETDIR_VER}/datafiles/usd")
      # Angelo's confined asset resolver (io/usd/usd_confined_resolver.hh), beside USD's own plugins.
      install(DIRECTORY ${CMAKE_SOURCE_DIR}/source/blender/io/usd/plugin/ DESTINATION "${TARGETDIR_VER}/datafiles/usd")
    endif()
  endif()
  if(WIN32)
    # If this file exists we are building against a 3.5 22.03 library directory
    # that needs these DLL's installed.
    if(EXISTS ${LIBDIR}/usd/lib/usd_usd_ms.dll)
      windows_install_shared_manifest(FILES
        ${LIBDIR}/usd/lib/usd_usd_ms.dll
        RELEASE
      )
      windows_install_shared_manifest(FILES
        ${LIBDIR}/usd/lib/usd_usd_ms_d.dll
        DEBUG
      )
    endif()
    # If this file exists we are building against a 3.5 22.11 library directory
    # that needs these DLL's installed.
    if(EXISTS ${LIBDIR}/usd/lib/usd_ms.dll)
      windows_install_shared_manifest(FILES
        ${LIBDIR}/usd/lib/usd_ms.dll
        RELEASE
      )
      windows_install_shared_manifest(FILES
        ${LIBDIR}/usd/lib/usd_ms_d.dll
        DEBUG
      )
    endif()
    # Stage optional native OpenCASCADE helper DLLs (built by build_occt_helper_windows.ps1) into
    # CPack/WiX staging so windows_sign_staging.cmake signs them and the shipped .msi includes lib/occt.
    install(DIRECTORY "${CMAKE_BINARY_DIR}/bin/$<CONFIG>/lib/occt"
      DESTINATION "lib"
      OPTIONAL
    )
  endif()
endif()

# Always install MaterialX files regardless if Blender itself uses them, the
# bundled Python module still needs it.
if((DEFINED LIBDIR) AND TARGETDIR_LIB AND WITH_MATERIALX)
  install(
    DIRECTORY ${LIBDIR}/materialx/libraries
    DESTINATION "${TARGETDIR_LIB}/materialx"
  )
endif()

if(WIN32)
  if(WITH_CYCLES_DEVICE_HIPRT)
    # Cycles does `find_package(HIPRT)` for its compilation purposes, and the variables defined by
    # the FindHIPRT.cmake are only available in Cycles. In order to access HIPRT_VERSION need to
    # find the package from here as well.
    # For the strict compilation rely on Cycles to take care of set_and_warn_library_found().
    find_package(HIPRT)
    windows_install_shared_manifest(
      FILES ${LIBDIR}/hiprt/bin/hiprt${HIPRT_VERSION}64.dll
      ALL
    )
  endif()
endif()

# `vcpkg` substitutes our libraries with theirs, which will cause issues when you run
# these builds on other systems due to missing DLL's. So we opt out the use of `vcpkg`.
if(WIN32)
  set_target_properties(blender PROPERTIES VS_GLOBAL_VcpkgEnabled "false")
  set_target_properties(blender PROPERTIES
    PDB_NAME "blender_private"
    PDB_OUTPUT_DIRECTORY "${CMAKE_CURRENT_BINARY_DIR}/$<CONFIG>"
  )
  # If compiling with clang-cl we skip PDBSTRIPPED.
  # There's doesn't seem to be a switch for it currently
  if(WITH_WINDOWS_RELEASE_PDB AND WITH_WINDOWS_RELEASE_STRIPPED_PDB)
    # This is slightly messy, but single target generators like ninja will not have the
    # `CMAKE_CFG_INTDIR` variable and multi-target generators like `msbuild` will not have
    # `CMAKE_BUILD_TYPE`. This can be simplified by `target_link_options` and the `$<CONFIG>`
    # generator expression in newer CMAKE (2.13+) but until that time this fill have suffice.
    if(CMAKE_BUILD_TYPE)
      set_property(
        TARGET blender APPEND_STRING PROPERTY LINK_FLAGS_RELEASE
        " /PDBSTRIPPED:${CMAKE_CURRENT_BINARY_DIR}/${CMAKE_BUILD_TYPE}/blender_public.pdb"
      )
    else()
      set_property(
        TARGET blender APPEND_STRING PROPERTY LINK_FLAGS_RELEASE
        " /PDBSTRIPPED:${CMAKE_CURRENT_BINARY_DIR}/${CMAKE_CFG_INTDIR}/blender_public.pdb"
      )
    endif()
  endif()
  if(NOT WITH_PYTHON_MODULE)
    # Cross-platform startup parity with macOS/Linux lazy bridges: delay-load verified
    # pure-function (zero data-import) heavy subsystem DLLs so startup does not map
    # >150 MiB of FFmpeg/Embree/OSL/oneAPI/OpenVDB/OIDN/OpenAL/HIP-RT/Ceres/Shaderc DLLs
    # until first use. /IGNORE:4199 silences warnings for DLLs absent in lite builds.
    set(_delayload_dlls
      cycles_kernel_oneapi_aot.dll
      avcodec-62.dll
      avformat-62.dll
      avdevice-62.dll
      avfilter-11.dll
      swresample-6.dll
      swscale-9.dll
      oslcomp.dll
      oslquery.dll
      OpenImageDenoise.dll
      sycl9.dll
      hiprt0200564.dll
      sndfile.dll
      shaderc_shared.dll
      ceres.dll
    )
    # DLLs with an imported function that takes a `float` or `double` as its first or second
    # argument, such as `openvdb::math::Transform::createLinearTransform(double)`.
    #
    # Before LLVM 21, the delay-load thunk of `lld-link` saves XMM0 and XMM1 in the shadow space
    # of `__delayLoadHelper2`, which may overwrite them. The first call of such a function can then
    # get a wrong number. With a wrong voxel size, Cycles aborts on heterogeneous volumes and the
    # first voxel remesh is wrong. Fixed by https://github.com/llvm/llvm-project/pull/149521.
    #
    # So these are delay-loaded only when the linker is known to be safe, and are ordinary imports
    # otherwise. Add a DLL here, not above, when it has such a function.
    set(_delayload_float_arg_dlls
      avutil-60.dll
      embree4.dll
      openvdb.dll
      OpenAL32.dll
    )
    set(_delayload_keeps_float_args ON)
    if(CMAKE_LINKER MATCHES "lld-link")
      execute_process(
        COMMAND ${CMAKE_LINKER} --version
        OUTPUT_VARIABLE _linker_version
        ERROR_QUIET
      )
      if(NOT (_linker_version MATCHES "LLD ([0-9]+)" AND CMAKE_MATCH_1 GREATER_EQUAL 21))
        set(_delayload_keeps_float_args OFF)
      endif()
      unset(_linker_version)
    endif()
    if(_delayload_keeps_float_args)
      list(APPEND _delayload_dlls ${_delayload_float_arg_dlls})
    else()
      message(STATUS "lld-link older than LLVM 21: not delay-loading ${_delayload_float_arg_dlls}")
    endif()

    target_link_libraries(blender PRIVATE delayimp.lib)
    target_link_options(blender PRIVATE /IGNORE:4199)
    foreach(_dll ${_delayload_dlls})
      target_link_options(blender PRIVATE /DELAYLOAD:${_dll})
    endforeach()
    unset(_dll)
    unset(_delayload_dlls)
    unset(_delayload_float_arg_dlls)
    unset(_delayload_keeps_float_args)
  endif()
endif()

# -----------------------------------------------------------------------------
# Setup launcher

if(WIN32 AND NOT WITH_PYTHON_MODULE)
  set(BLENDER_BIN "${ANGELO_WIN_EXE_NAME}")
  install(
    TARGETS blender blender-launcher
    COMPONENT ${ANGELO_WIN_INSTALL_COMPONENT}
    DESTINATION "."
  )
  # The agent runtime (patched Codex) in <install>\agent-runtime
  # (build_files/cmake/angelo_agent_runtime.cmake).
  angelo_install_agent_runtime(windows "." COMPONENT ${ANGELO_WIN_INSTALL_COMPONENT})
  if(WITH_CPU_CHECK)
    # The DLL alone, not its import library blender_cpu_check.lib (see BlendThumb above).
    install(
      FILES $<TARGET_FILE:blender_cpu_check>
      COMPONENT ${ANGELO_WIN_INSTALL_COMPONENT}
      DESTINATION "."
    )
  endif()
  set_target_properties(
    blender
    PROPERTIES
      VS_USER_PROPS "blender.Cpp.user.props"
  )
endif()

# -----------------------------------------------------------------------------
# Windows shared library manifest
if(WIN32)
  windows_generate_shared_manifest()
endif()

# -----------------------------------------------------------------------------
# Steps that Run Blender
#
# As executing Blender is needed - it's important this operation runs after the shared
# libraries have been installed to their destination.

if(UNIX AND NOT APPLE)
  if(NOT WITH_PYTHON_MODULE)
    if(WITH_DOC_MANPAGE)
      # Only run the command to generate the man-page when it may be outdated.
      # The `IS_NEWER_THAN` checks always run when files are missing.

      # NOTE: While `${EXECUTABLE_OUTPUT_PATH}/blender` may work in some cases
      # Blender's requirement of libraries mean the installation path must be used.
      install(
        CODE "\
set(BLENDER_BIN \"${CMAKE_INSTALL_PREFIX}/${BLENDER_BIN}\")\n\
if(DEFINED ENV\{DESTDIR\})\n\
  set(BLENDER_BIN \"$ENV\{DESTDIR\}/$\{BLENDER_BIN\}\")\n\
endif()\n\
set(PYTHON_EXECUTABLE \"${PYTHON_EXECUTABLE}\")\n\
set(MANPAGE_GEN \"${CMAKE_SOURCE_DIR}/doc/manpage/blender.1.py\")\n\
set(MANPAGE_OUT \"${CMAKE_CURRENT_BINARY_DIR}/blender.1\")\n\
if(\n\
  ($\{BLENDER_BIN\} IS_NEWER_THAN $\{MANPAGE_OUT\}) OR\n\
  ($\{MANPAGE_GEN\} IS_NEWER_THAN $\{MANPAGE_OUT\})\n\
)\n\
  set(ENV{ASAN_OPTIONS} \"$ENV{ASAN_OPTIONS}:\
exitcode=0:\
check_initialization_order=0:\
strict_init_order=0:\
detect_leaks=0\"\n\
  )\n\
  execute_process(\n\
    COMMAND\n\
    $\{PYTHON_EXECUTABLE\} $\{MANPAGE_GEN\}\n\
    --blender $\{BLENDER_BIN\}\n\
    --output $\{MANPAGE_OUT\}\n\
  )\n\
endif()\n\
"
        DEPENDS blender
      )

      if(WITH_INSTALL_PORTABLE)
        install(
          FILES ${CMAKE_CURRENT_BINARY_DIR}/blender.1
          DESTINATION "."
        )
      else()
        # Manual page (only with `blender` binary).
        install(
          FILES ${CMAKE_CURRENT_BINARY_DIR}/blender.1
          DESTINATION "./share/man/man1"
        )
      endif()
    endif()
  endif()
endif()

# -----------------------------------------------------------------------------
# Angelo: the pinned Python packages (certifi, pip) replace the precompiled libraries' copies
# (build_files/cmake/angelo_python_packages.cmake), before the bytecode step compiles them.

if(WITH_PYTHON AND WITH_PYTHON_INSTALL AND NOT WITH_PYTHON_MODULE AND NOT WITH_PYTHON_FRAMEWORK)
  if(WIN32)
    angelo_install_python_packages("${BLENDER_VERSION}/python/bin/python$<$<CONFIG:Debug>:_d>.exe")
  else()
    get_filename_component(_angelo_python_name ${PYTHON_EXECUTABLE} NAME)
    angelo_install_python_packages("${TARGETDIR_VER}/python/bin/${_angelo_python_name}")
    unset(_angelo_python_name)
  endif()
endif()

# -----------------------------------------------------------------------------
# Angelo: precompile the whole bundled Python library and the scripts, so no child Python ever
# writes bytecode inside the installation (build_files/cmake/angelo_python_bytecode.cmake). After the
# bundled Python, its packages, `sitecustomize.py`, the scripts and the shared libraries are installed.

if(WITH_PYTHON AND WITH_PYTHON_INSTALL AND NOT WITH_PYTHON_MODULE AND NOT WITH_PYTHON_FRAMEWORK)
  if(WIN32)
    angelo_install_python_bytecode("${BLENDER_VERSION}/python/bin/python$<$<CONFIG:Debug>:_d>.exe")
  else()
    get_filename_component(_angelo_python_name ${PYTHON_EXECUTABLE} NAME)
    angelo_install_python_bytecode("${TARGETDIR_VER}/python/bin/${_angelo_python_name}")
    unset(_angelo_python_name)
  endif()
endif()

option(ANGELO_PRUNE_INSTALL_BUNDLE
       "Prune unused Python build packages and pack shipped bytecode into .angelo_bytecode.pak on install"
       OFF)
mark_as_advanced(ANGELO_PRUNE_INSTALL_BUNDLE)
if(ANGELO_PRUNE_INSTALL_BUNDLE AND WITH_PYTHON AND WITH_PYTHON_INSTALL AND NOT WITH_PYTHON_MODULE AND NOT WITH_PYTHON_FRAMEWORK)
  if(WIN32)
    angelo_prune_installed_bundle("${BLENDER_VERSION}/python/bin/python$<$<CONFIG:Debug>:_d>.exe")
  elseif(NOT APPLE)
    get_filename_component(_angelo_python_name ${PYTHON_EXECUTABLE} NAME)
    angelo_prune_installed_bundle("${TARGETDIR_VER}/python/bin/${_angelo_python_name}")
    unset(_angelo_python_name)
  endif()
endif()

option(ANGELO_SLIM_OPTIONAL_PACKS
       "Split non-English locales and Windows/Linux Cycles CUDA/HIP kernel blobs into on-demand component packs on install"
       OFF)
mark_as_advanced(ANGELO_SLIM_OPTIONAL_PACKS)
if(ANGELO_SLIM_OPTIONAL_PACKS AND WITH_PYTHON AND WITH_PYTHON_INSTALL AND NOT WITH_PYTHON_MODULE AND NOT WITH_PYTHON_FRAMEWORK)
  if(WIN32)
    angelo_pack_optional_components("${BLENDER_VERSION}/python/bin/python$<$<CONFIG:Debug>:_d>.exe"
                                    "windows-x64"
                                    "${CMAKE_BINARY_DIR}/optional-components"
                                    TRUE)
  elseif(NOT APPLE)
    get_filename_component(_angelo_python_name ${PYTHON_EXECUTABLE} NAME)
    angelo_pack_optional_components("${TARGETDIR_VER}/python/bin/${_angelo_python_name}"
                                    "linux-x64"
                                    "${CMAKE_BINARY_DIR}/optional-components"
                                    TRUE)
    unset(_angelo_python_name)
  endif()
endif()

# -----------------------------------------------------------------------------
# Post-install script

if(POSTINSTALL_SCRIPT)
  install(SCRIPT ${POSTINSTALL_SCRIPT})
endif()
