# SPDX-FileCopyrightText: 2006 Blender Authors
#
# SPDX-License-Identifier: GPL-2.0-or-later

# Angelo's product version, shown on the splash, in About and in the window title.
add_definitions(${ANGELO_VERSION_DEFINITIONS})

set(INC
  PUBLIC .
  gizmo
  gizmo/intern
  ../compositor
  ../editors/include
  ../editors/interface
  ../gpu
  ../makesrna
  ../../../intern/memutil

  # RNA_prototypes.hh
  ${CMAKE_BINARY_DIR}/source/blender/makesrna
)
set(INC_SYS
)

set(SRC
  intern/wm.cc
  intern/wm_cursors.cc
  intern/wm_angelo_consumed_input.cc
  intern/wm_angelo_consumed_input.hh
  intern/wm_angelo_cover.cc
  intern/wm_angelo_gpu_startup.cc
  intern/wm_angelo_gpu_startup_record.cc
  intern/wm_angelo_gpu_startup_intern.hh
  intern/wm_angelo_input_hold.cc
  intern/wm_angelo_key_gesture.cc
  intern/wm_angelo_pointer_region.cc
  intern/wm_angelo_pointer_region.hh
  intern/wm_angelo_wake.cc
  intern/wm_dragdrop.cc
  intern/wm_draw.cc
  intern/wm_event_query.cc
  intern/wm_event_system.cc
  intern/wm_angelo_file_identity.cc
  intern/wm_files.cc
  intern/wm_checkpoint_install.cc
  intern/wm_checkpoint_resources.cc
  intern/wm_checkpoint_write.cc
  intern/wm_checkpoint.hh
  intern/wm_files_colorspace.cc
  intern/wm_files_link.cc
  intern/wm_gesture.cc
  intern/wm_gesture_ops.cc
  intern/wm_init_exit.cc
  intern/wm_angelo_job_reports.cc
  intern/wm_jobs.cc
  intern/wm_jobs_document.cc  # Angelo
  intern/wm_keymap.cc
  intern/wm_keymap_utils.cc
  intern/wm_menu_type.cc
  intern/wm_operator_props.cc
  intern/wm_operator_type.cc
  intern/wm_operator_utils.cc
  intern/wm_operators.cc
  intern/wm_panel_type.cc
  intern/wm_platform.cc
  intern/wm_platform_support.cc
  intern/wm_playanim.cc
  intern/wm_quit_activities.cc
  intern/wm_splash_screen.cc
  intern/wm_stereo.cc
  intern/wm_subwindow.cc
  intern/wm_surface.cc
  intern/wm_toolsystem.cc
  intern/wm_tooltip.cc
  intern/wm_uilist_type.cc
  intern/wm_utils.cc
  intern/wm_window.cc
  intern/wm_window_ime_draw.cc
  gizmo/intern/wm_gizmo.cc
  gizmo/intern/wm_gizmo_group.cc
  gizmo/intern/wm_gizmo_group_type.cc
  gizmo/intern/wm_gizmo_map.cc
  gizmo/intern/wm_gizmo_target_props.cc
  gizmo/intern/wm_gizmo_type.cc
  message_bus/intern/wm_message_bus.cc
  message_bus/intern/wm_message_bus_remote_io.cc
  message_bus/intern/wm_message_bus_rna.cc
  message_bus/intern/wm_message_bus_static.cc

  WM_angelo_gpu_startup.hh
  WM_angelo_input_hold.hh
  WM_angelo_job_reports.hh
  WM_angelo_key_gesture.hh
  WM_angelo_wake.hh
  WM_api.hh
  WM_keymap.hh
  WM_message.hh
  WM_toolsystem.hh
  WM_types.hh
  wm.hh
  wm_cursors.hh
  wm_draw.hh
  wm_event_system.hh
  wm_event_types.hh
  wm_files.hh
  wm_surface.hh
  wm_window.hh
  intern/wm_platform_support.hh
  intern/wm_window_private.hh
  gizmo/WM_gizmo_api.hh
  gizmo/WM_gizmo_types.hh
  gizmo/wm_gizmo_fn.hh
  gizmo/wm_gizmo_wmapi.hh
  gizmo/intern/wm_gizmo_intern.hh
  message_bus/intern/wm_message_bus_intern.hh
  message_bus/wm_message_bus.hh
)

set(LIB
  PRIVATE bf::asset_system
  PRIVATE bf::blenfont
  PRIVATE bf::blenkernel
  PRIVATE bf::blenlib
  PRIVATE bf::blenloader
  PRIVATE bf::blentranslation
  PRIVATE bf::bmesh
  PRIVATE bf::depsgraph
  PRIVATE bf::dna
  PRIVATE bf::draw
  bf_editor_screen
  bf_editor_undo
  PRIVATE bf::gpu
  PRIVATE bf::imbuf
  PRIVATE bf::imbuf::movie
  PRIVATE bf::intern::clog
  PRIVATE bf::intern::guardedalloc
  PRIVATE bf::intern::profile
  PRIVATE bf::animrig
  PRIVATE bf::nodes
  PRIVATE bf::render
  PRIVATE bf::sequencer
  bf_intern_ghost
  bf_compositor
  PRIVATE bf::dependencies::optional::ffmpeg
  PRIVATE bf::dependencies::optional::audaspace
)

if(WIN32)
  # Angelo: a file's identity and name equality on Windows (intern/wm_angelo_file_identity.cc).
  list(APPEND LIB
    PRIVATE bf::intern::utfconv
  )
endif()

if(WITH_HEADLESS)
  add_definitions(-DWITH_HEADLESS)
else()
  # SVG cursors.
  list(APPEND LIB
    PRIVATE bf::extern::nanosvg
    PRIVATE bf::editor::datafiles
  )
endif()

if(WITH_GHOST_WAYLAND)
  list(APPEND SRC
    intern/wm_window_icon.cc
    intern/wm_window_icon.hh
  )
  # Full-color application icon for the Wayland window icon.
  data_to_c(
    "${CMAKE_SOURCE_DIR}/release/branding/angelo/angelo-mark-color.svg"
    "${CMAKE_CURRENT_BINARY_DIR}/blender_app_icon.svg.c"
    SRC
    # Name override to avoid conflicting with the UI icon `datatoc_blender_svg`.
    "blender_app_icon_svg"
  )
  add_definitions(-DWITH_GHOST_WAYLAND)
endif()

if(WITH_GHOST_CSD)
  list(APPEND SRC
    intern/wm_window_csd_draw.cc
    intern/wm_window_csd_layout.cc
  )
  add_definitions(-DWITH_GHOST_CSD)
endif()

if(WITH_CYCLES)
  add_definitions(-DWITH_CYCLES)
endif()

if(WITH_OPENGL_BACKEND)
  add_definitions(-DWITH_OPENGL_BACKEND)
endif()

if(WITH_VULKAN_BACKEND)
  add_definitions(-DWITH_VULKAN_BACKEND)
endif()

if(WITH_PYTHON)
  list(APPEND INC
    ../python
  )
  add_definitions(-DWITH_PYTHON)
  if(WITH_PYTHON_MODULE)
    add_definitions(-DWITH_PYTHON_MODULE)
  endif()
endif()

if(WITH_BUILDINFO)
  add_definitions(-DWITH_BUILDINFO)
endif()

if(WITH_INPUT_NDOF)
  add_definitions(-DWITH_INPUT_NDOF)
endif()

if(WITH_INPUT_IME)
  add_definitions(-DWITH_INPUT_IME)
endif()

if(WITH_XR_OPENXR)
  add_definitions(-DWITH_XR_OPENXR)

  list(APPEND INC
    xr
  )

  list(APPEND SRC
    xr/intern/wm_xr.cc
    xr/intern/wm_xr_action.cc
    xr/intern/wm_xr_actionmap.cc
    xr/intern/wm_xr_draw.cc
    xr/intern/wm_xr_location_scouting.cc
    xr/intern/wm_xr_operators.cc
    xr/intern/wm_xr_session.cc

    xr/wm_xr.hh
    xr/intern/wm_xr_intern.hh
  )
endif()

blender_add_lib_nolist(bf_windowmanager "${SRC}" "${INC}" "${INC_SYS}" "${LIB}")
add_library(bf::windowmanager ALIAS bf_windowmanager)

# RNA_prototypes.hh
add_dependencies(bf_windowmanager bf_rna)

if(WITH_GTESTS)
  # APPEND: never replace a definition these files carry for another reason (blenloader does the same).
  set_property(SOURCE intern/wm_angelo_wake.cc intern/wm_checkpoint_install.cc intern/wm_checkpoint_resources.cc
    intern/wm_files.cc
    APPEND PROPERTY COMPILE_DEFINITIONS WITH_GTESTS
  )
  set(TEST_INC
    # `GHOST_ClipboardImage.hh` and `GHOST_Win32KeyState.hh`, for WM tests.
    ../../../intern/ghost/intern
  )
  set(TEST_SRC
    intern/wm_angelo_consumed_input_test.cc
    intern/wm_angelo_document_gate_test.cc
    intern/wm_angelo_document_replacement_test.cc
    intern/wm_angelo_gpu_startup_test.cc
    intern/wm_angelo_job_reports_test.cc
    intern/wm_angelo_key_gesture_test.cc
    intern/wm_angelo_key_gesture_win32_test.cc
    intern/wm_angelo_wake_test.cc
    intern/wm_angelo_window_raise_test.cc
    intern/wm_checkpoint_resources_test.cc
    intern/wm_checkpoint_write_test.cc
    intern/wm_clipboard_image_test.cc
    intern/wm_dragdrop_test.cc
  )
  blender_add_test_suite_lib(windowmanager "${TEST_SRC}" "${INC};${TEST_INC}" "${INC_SYS}" "${LIB}")
endif()
