# SPDX-FileCopyrightText: 2006 Blender Authors
#
# SPDX-License-Identifier: GPL-2.0-or-later

set(INC
  ..
  ../../editors/include
  ../../imbuf/intern/oiio
  ../../makesrna
  ../../modifiers
  ../../../../intern/mantaflow/extern
  ../../../../intern/angelo_lite
  ../../../../extern/json/include
  # RNA_prototypes.hh
  ${CMAKE_BINARY_DIR}/source/blender/makesrna
)

set(INC_SYS
)

set(SRC
  bpy.cc
  bpy_angelo_clipboard.cc
  bpy_angelo_desktop.cc
  bpy_angelo_id_ownership.cc
  bpy_angelo_jobs.cc
  bpy_angelo_jobs_caches.cc
  bpy_angelo_jobs_guard.cc
  bpy_angelo_jobs_work.cc
  bpy_angelo_update_quit.cc
  bpy_angelo_live.cc
  bpy_angelo_draw_scope.cc
  bpy_angelo_live_bounds.cc
  bpy_angelo_live_camera.cc
  bpy_angelo_live_draw.cc
  bpy_angelo_live_hold.cc
  bpy_angelo_live_instances.cc
  bpy_angelo_updates.cc
  bpy_angelo_meshopt.cc
  bpy_angelo_metadata.cc
  bpy_angelo_digest.cc
  bpy_angelo_decal_unfold.cc
  bpy_angelo_driver_scan.cc
  bpy_angelo_fingerprint.cc
  bpy_angelo_gltf.cc
  bpy_angelo_gltf_export.cc
  bpy_angelo_listen.cc
  bpy_angelo_listen_install.cc
  bpy_angelo_guard_authority_core.cc
  bpy_angelo_guard_authority_keys.cc
  bpy_angelo_guard_authority_covers.cc
  bpy_angelo_guard_authority_ledger.cc
  bpy_angelo_guard_authority_pointer.cc
  bpy_angelo_guard_authority_tickets.cc
  bpy_angelo_saved.cc
  bpy_angelo_movie.cc
  bpy_angelo_picture.cc
  bpy_angelo_read.cc
  bpy_angelo_read_geometry_const.cc
  bpy_angelo_read_scalar_const.cc
  bpy_angelo_read_traversal_const.cc
  bpy_angelo_read_words.cc
  bpy_angelo_reduce.cc
  bpy_angelo_reduce_decimate.cc
  bpy_angelo_reduce_geometry.cc
  bpy_angelo_scatter_paint.cc
  bpy_angelo_scatter_paint_cast.cc
  bpy_angelo_uv_inspect.cc
  bpy_angelo_renamed_api.cc
  bpy_angelo_stage.cc
  bpy_angelo_stage_layers.cc
  bpy_angelo_stage_relink.cc
  bpy_angelo_texels.cc
  bpy_angelo_texels_image.cc
  bpy_angelo_texels_read.cc
  bpy_angelo_undo.cc
  bpy_angelo_wake.cc
  bpy_angelo_checkpoint.cc
  bpy_angelo_checkpoint_binding.cc
  bpy_angelo_guard.cc
  bpy_angelo_autorun_trust.cc
  bpy_angelo_guard_authority.cc
  bpy_angelo_guard_authority_ledger_py.cc
  bpy_angelo_guard_authority_surfaces_py.cc
  bpy_angelo_guard_authority_wm.cc
  bpy_angelo_guard_confine.cc
  bpy_angelo_guard_confine_file_gate.cc
  bpy_angelo_guard_confine_module.cc
  bpy_angelo_guard_confine_refusals.cc
  bpy_angelo_guard_file_rollback.cc
  bpy_angelo_guard_rna.cc
  bpy_angelo_guard_strict.cc
  bpy_angelo_guard_confine_attr.cc
  bpy_angelo_guard_confine_automount.cc
  bpy_angelo_guard_confine_automount_system.cc
  bpy_angelo_guard_confine_deferred.cc
  bpy_angelo_guard_confine_environ.cc
  bpy_angelo_guard_confine_changes.cc
  bpy_angelo_guard_confine_chats.cc
  bpy_angelo_guard_confine_chats_code.cc
  bpy_angelo_guard_confine_folder_records.cc
  bpy_angelo_guard_confine_folders.cc
  bpy_angelo_guard_confine_judge.cc
  bpy_angelo_guard_confine_git.cc
  bpy_angelo_guard_confine_git_config.cc
  bpy_angelo_guard_confine_git_index.cc
  bpy_angelo_guard_confine_git_inventory.cc
  bpy_angelo_guard_confine_git_policy.cc
  bpy_angelo_guard_confine_git_watch.cc
  bpy_angelo_guard_confine_command_roots.cc
  bpy_angelo_guard_confine_startup.cc
  bpy_angelo_guard_confine_startup_aliases.cc
  bpy_angelo_guard_confine_startup_boundary.cc
  bpy_angelo_guard_confine_startup_names.cc
  bpy_angelo_guard_confine_startup_runtime.cc
  bpy_angelo_guard_confine_hook.cc
  bpy_angelo_guard_confine_hook_events.cc
  bpy_angelo_guard_confine_hook_files.cc
  bpy_angelo_guard_confine_journal.cc
  bpy_angelo_guard_confine_journal_planted.cc
  bpy_angelo_guard_confine_links.cc
  bpy_angelo_guard_confine_moves.cc
  bpy_angelo_guard_confine_wrap_move.cc
  bpy_angelo_guard_confine_wrap_references.cc
  bpy_angelo_guard_confine_wrap_cycles.cc
  bpy_angelo_guard_confine_tree.cc
  bpy_angelo_guard_confine_leftovers.cc
  bpy_angelo_guard_confine_beside.cc
  bpy_angelo_guard_confine_ops.cc
  bpy_angelo_guard_confine_output.cc
  bpy_angelo_guard_confine_callbacks.cc
  bpy_angelo_guard_confine_carriers.cc
  bpy_angelo_guard_confine_path_info.cc
  bpy_angelo_guard_confine_policy.cc
  bpy_angelo_guard_confine_paths.cc
  bpy_angelo_guard_confine_modules.cc
  bpy_angelo_guard_confine_native_init.cc
  bpy_angelo_guard_confine_origins.cc
  bpy_angelo_guard_confine_steering.cc
  bpy_angelo_guard_confine_reparse.cc
  bpy_angelo_guard_confine_tagged.cc
  bpy_angelo_guard_confine_writer_context.cc
  bpy_angelo_guard_confine_writer_keys.cc
  bpy_angelo_guard_confine_writer_restore.cc
  bpy_angelo_guard_confine_writer_restore.hh
  bpy_angelo_guard_confine_trace_hooks.cc
  bpy_angelo_guard_confine_winpath.cc
  bpy_angelo_guard_confine_writable_access.cc
  bpy_angelo_guard_confine_writable_paths.cc
  bpy_angelo_guard_confine_writable_python.cc
  bpy_angelo_guard_confine_writable_vouches.cc
  bpy_angelo_guard_confine_writers.cc
  bpy_angelo_guard_confine_writer_ops.cc
  bpy_angelo_guard_confine_write_parent.cc
  bpy_angelo_guard_confine_write_api.cc
  bpy_angelo_guard_confine_write_bases.cc
  bpy_angelo_guard_confine_write_policy.cc
  bpy_angelo_guard_confine_write_live.cc
  bpy_angelo_guard_confine_write_roots.cc
  bpy_angelo_guard_confine_ctypes.cc
  bpy_angelo_guard_confine_defs.cc
  bpy_angelo_guard_confine_pointers.cc
  bpy_angelo_guard_confine_render.cc
  bpy_angelo_guard_thread_clock.cc
  bpy_angelo_guard_confine_wrap_address.cc
  bpy_angelo_guard_confine_vouches.cc
  bpy_angelo_guard_confine_logging.cc
  bpy_angelo_guard_confine_owned.cc
  bpy_angelo_guard_confine_opaque.cc
  bpy_angelo_guard_confine_pipeline_install.cc
  bpy_angelo_guard_confine_pipeline_ocio.cc
  bpy_angelo_guard_confine_pipeline_ocio_originals.cc
  bpy_angelo_guard_confine_pipeline_oiio.cc
  bpy_angelo_guard_confine_pipeline_oiio_io.cc
  bpy_angelo_guard_confine_pipeline_sealed.cc
  bpy_angelo_guard_confine_pipeline_slots.cc
  bpy_angelo_guard_confine_pipeline_special.cc
  bpy_angelo_guard_confine_pipeline_table.cc
  bpy_angelo_guard_confine_pipeline_text.cc
  bpy_angelo_guard_confine_pipeline_arguments.cc
  bpy_angelo_guard_confine_pipeline_entries.cc
  bpy_angelo_guard_confine_pipeline_unclassified.cc
  bpy_angelo_guard_confine_process.cc
  bpy_angelo_guard_confine_signals.cc
  bpy_angelo_guard_confine_provenance.cc
  bpy_angelo_guard_confine_record.cc
  bpy_angelo_guard_confine_remote.cc
  bpy_angelo_guard_confine_remote_lookup.cc
  bpy_angelo_guard_confine_region.cc
  bpy_angelo_guard_confine_resume.cc
  bpy_angelo_guard_confine_roots.cc
  bpy_angelo_guard_confine_run.cc
  bpy_angelo_guard_confine_texts.cc
  bpy_angelo_guard_confine_types.cc
  bpy_angelo_guard_confine_wrap.cc
  bpy_angelo_guard_confine_wrap_io.cc
  bpy_angelo_guard_confine_wrap_descriptors.cc
  bpy_angelo_guard_confine_wrap_handles.cc
  bpy_angelo_guard_confine_wrap_lookup.cc
  bpy_angelo_guard_confine_wrap_lookup_entry.cc
  bpy_angelo_guard_confine_wrap_native.cc
  bpy_angelo_guard_confine_wrap_owners.cc
  bpy_angelo_guard_confine_made.cc
  bpy_angelo_guard_confine_wrap_pipeline.cc
  bpy_angelo_guard_confine_work.cc
  bpy_angelo_guard_sha256.cc
  bpy_app.cc
  bpy_app_alembic.cc
  bpy_app_build_options.cc
  bpy_app_ffmpeg.cc
  bpy_app_handlers.cc
  bpy_app_icons.cc
  bpy_app_ocio.cc
  bpy_app_oiio.cc
  bpy_app_opensubdiv.cc
  bpy_app_openvdb.cc
  bpy_app_sdl.cc
  bpy_app_timers.cc
  bpy_app_translations.cc
  bpy_app_usd.cc
  bpy_audaspace.cc
  bpy_capi_utils.cc
  bpy_cli_command.cc
  bpy_driver.cc
  bpy_driver_bytecode.cc
  bpy_geometry_set.cc
  bpy_gizmo_wrap.cc
  bpy_gltf_fast.cc
  bpy_gltf_fast_images.cc
  bpy_inline_shader_nodes.cc
  bpy_interface.cc
  bpy_interface_atexit.cc
  bpy_interface_pycache.cc
  bpy_interface_run.cc
  bpy_intern_string.cc
  bpy_library_load.cc
  bpy_library_write.cc
  bpy_msgbus.cc
  bpy_operator.cc
  bpy_operator_function.cc
  bpy_operator_wrap.cc
  bpy_path.cc
  bpy_props.cc
  bpy_rna.cc
  bpy_rna_anim.cc
  bpy_rna_array.cc
  bpy_rna_callback.cc
  bpy_rna_context.cc
  bpy_rna_data.cc
  bpy_rna_driver.cc
  bpy_rna_gizmo.cc
  bpy_rna_id_collection.cc
  bpy_rna_operator.cc
  bpy_rna_text.cc
  bpy_rna_types_capi.cc
  bpy_rna_ui.cc
  bpy_rna_wm.cc
  bpy_traceback.cc
  bpy_utils_previews.cc
  bpy_utils_units.cc

  bpy.hh
  bpy_angelo_clipboard.hh
  bpy_angelo_desktop.hh
  bpy_angelo_id_ownership.hh
  bpy_angelo_jobs.hh
  bpy_angelo_jobs_caches.hh
  bpy_angelo_jobs_guard.hh
  bpy_angelo_jobs_work.hh
  bpy_angelo_update_quit.hh
  bpy_angelo_live.hh
  bpy_angelo_live_part.hh
  bpy_angelo_updates.hh
  bpy_angelo_meshopt.hh
  bpy_angelo_metadata.hh
  bpy_angelo_digest.hh
  bpy_angelo_decal_unfold.hh
  bpy_angelo_driver_scan.hh
  bpy_angelo_fingerprint.hh
  bpy_angelo_listen.hh
  bpy_angelo_guard_authority_core.hh
  bpy_angelo_guard_authority_types.hh
  bpy_angelo_guard_authority_py.hh
  bpy_angelo_saved.hh
  bpy_angelo_movie.hh
  bpy_angelo_picture.hh
  bpy_angelo_read.hh
  bpy_angelo_read_geometry_const.hh
  bpy_angelo_read_scalar_const.hh
  bpy_angelo_read_traversal_const.hh
  bpy_angelo_read_words.hh
  bpy_angelo_reduce.hh
  bpy_angelo_gltf.hh
  bpy_angelo_reduce_decimate.hh
  bpy_angelo_reduce_geometry.hh
  bpy_angelo_scatter_paint.hh
  bpy_angelo_uv_inspect.hh
  bpy_angelo_renamed_api.hh
  bpy_angelo_renamed_api_table.inc
  bpy_angelo_stage.hh
  bpy_angelo_stage_layers.hh
  bpy_angelo_stage_relink.hh
  bpy_angelo_texels.hh
  bpy_angelo_texels_guard.hh
  bpy_angelo_texels_image.hh
  bpy_angelo_undo.hh
  bpy_angelo_wake.hh
  bpy_angelo_checkpoint.hh
  bpy_angelo_checkpoint_binding.hh
  bpy_angelo_guard.hh
  bpy_angelo_guard_authority.hh
  bpy_angelo_draw_scope.hh
  bpy_angelo_guard_confine.hh
  bpy_angelo_guard_confine_automount.hh
  bpy_angelo_guard_confine_test_names.hh
  bpy_angelo_guard_confine_value_history.hh
  bpy_angelo_guard_confine_changes.hh
  bpy_angelo_guard_confine_intern.hh
  bpy_angelo_guard_confine_wrappers.hh
  bpy_angelo_guard_file_rollback.hh
  bpy_angelo_guard_rna.hh
  bpy_angelo_guard_strict.hh
  bpy_angelo_guard_confine_journal.hh
  bpy_angelo_guard_confine_native_init.hh
  bpy_angelo_guard_confine_links.hh
  bpy_angelo_guard_confine_tree.hh
  bpy_angelo_guard_confine_native.hh
  bpy_angelo_guard_confine_paths.hh
  bpy_angelo_guard_confine_policy.hh
  bpy_angelo_guard_confine_chats_code.hh
  bpy_angelo_guard_confine_pipeline.hh
  bpy_angelo_guard_confine_record.hh
  bpy_angelo_guard_confine_remote.hh
  bpy_angelo_guard_confine_root_keys.hh
  bpy_angelo_guard_confine_git.hh
  bpy_angelo_guard_confine_git_config.hh
  bpy_angelo_guard_confine_git_index.hh
  bpy_angelo_guard_confine_git_policy.hh
  bpy_angelo_guard_confine_git_watch.hh
  bpy_angelo_guard_confine_hook_events.hh
  bpy_angelo_guard_confine_startup.hh
  bpy_angelo_guard_confine_vouches.hh
  bpy_angelo_guard_confine_winpath.hh
  bpy_angelo_guard_confine_writable_intern.hh
  bpy_angelo_guard_confine_writer_ops.hh
  bpy_angelo_guard_confine_write_parent.hh
  bpy_angelo_guard_confine_write_api.hh
  bpy_angelo_guard_confine_write_roots.hh
  bpy_angelo_guard_confine_wrap_io.hh
  bpy_angelo_guard_sha256.hh
  bpy_app.hh
  bpy_app_alembic.hh
  bpy_app_build_options.hh
  bpy_app_ffmpeg.hh
  bpy_app_handlers.hh
  bpy_app_icons.hh
  bpy_app_ocio.hh
  bpy_app_oiio.hh
  bpy_app_opensubdiv.hh
  bpy_app_openvdb.hh
  bpy_app_sdl.hh
  bpy_app_timers.hh
  bpy_app_translations.hh
  bpy_app_usd.hh
  bpy_audaspace.hh
  bpy_capi_utils.hh
  bpy_cli_command.hh
  bpy_driver.hh
  bpy_driver_bytecode.hh
  bpy_geometry_set.hh
  bpy_gizmo_wrap.hh
  bpy_gltf_fast.hh
  bpy_inline_shader_nodes.hh
  bpy_interface_pycache.hh
  bpy_intern_string.hh
  bpy_library.hh
  bpy_msgbus.hh
  bpy_operator.hh
  bpy_operator_function.hh
  bpy_operator_wrap.hh
  bpy_path.hh
  bpy_props.hh
  bpy_rna.hh
  bpy_rna_anim.hh
  bpy_rna_callback.hh
  bpy_rna_context.hh
  bpy_rna_data.hh
  bpy_rna_driver.hh
  bpy_rna_gizmo.hh
  bpy_rna_id_collection.hh
  bpy_rna_operator.hh
  bpy_rna_text.hh
  bpy_rna_types_capi.hh
  bpy_rna_ui.hh
  bpy_rna_wm.hh
  bpy_traceback.hh
  bpy_utils_previews.hh
  bpy_utils_units.hh
  ../BPY_extern.hh
  ../BPY_extern_clog.hh
  ../BPY_extern_python.hh
  ../BPY_extern_run.hh
)

set(LIB
  PRIVATE bf::asset_system
  PRIVATE bf::geometry
  PRIVATE bf::blenkernel
  PRIVATE bf::blenlib
  PRIVATE bf::blenloader
  PRIVATE bf::blentranslation
  PRIVATE bf::bmesh
  PRIVATE bf::depsgraph
  PRIVATE bf::dna
  PRIVATE bf::extern::xxhash
  bf_editor_animation
  bf_editor_interface
  bf_editor_object
  bf_editor_uvedit
  bf_editor_sculpt_paint  # Angelo: ED_imapaint_dirty_region for _angelo_texels.
  bf_editor_space_api
  bf_editor_space_image  # Angelo: the image Undo tiles for _angelo_texels.
  bf_editor_transform  # Angelo: the snap ray cast for _angelo_scatter_paint.cast.
  bf_editor_util  # Angelo: ED_editors_flush_edits for _angelo_saved.write_only.
  bf_editor_render  # Angelo: ED_preview_document_depsgraph_jobs for _angelo_jobs.document_previews.
  PRIVATE bf::functions
  PRIVATE bf::gpu
  PRIVATE bf::imbuf
  PRIVATE bf::imbuf::movie
  PRIVATE bf::intern::clog
  PRIVATE bf::intern::guardedalloc
  PRIVATE bf::animrig
  bf_python_gpu
  PRIVATE bf::imbuf::opencolorio
  PRIVATE bf::nodes
  PRIVATE bf::render
  PRIVATE bf::sequencer
  PRIVATE bf::windowmanager

  PRIVATE bf::dependencies::optional::python
  PRIVATE bf::dependencies::optional::ffmpeg
  PRIVATE bf::dependencies::optional::sdl
  PRIVATE bf::dependencies::zlib
)

# The game-ready check's simplifier (`bpy_angelo_meshopt.hh`): meshoptimizer's header only. The bundled
# shared library is opened on first use, never linked, so a missing library refuses the call instead of
# stopping the application from starting.
if(WITH_MESHOPTIMIZER AND TARGET meshoptimizer::meshoptimizer)
  get_target_property(_meshopt_include meshoptimizer::meshoptimizer INTERFACE_INCLUDE_DIRECTORIES)
  list(APPEND INC_SYS ${_meshopt_include})
  unset(_meshopt_include)
  add_definitions(-DWITH_MESHOPTIMIZER)
  if(UNIX AND NOT APPLE)
    list(APPEND LIB ${CMAKE_DL_LIBS})
  endif()
endif()

if(WIN32)
  # NetUseEnum: the shares Windows has connected now (bpy_angelo_guard_confine_remote.cc).
  list(APPEND SRC
    bpy_angelo_guard_confine_tasks_win.cc
    bpy_angelo_guard_confine_tasks_win.hh
  )
  # Task Scheduler's read-only COM client for per-user startup targets.
  list(APPEND LIB netapi32 taskschd)
endif()

# Desktop notifications for background jobs (`bpy_angelo_desktop.hh`); a stub elsewhere.
if(APPLE)
  list(APPEND SRC
    bpy_angelo_desktop_apple.mm
  )
endif()

# Diagnostics only (a guard cost bisect): builds the agent-script confinement without installing it, and every
# agent script is refused (bpy_angelo_guard_confine_run.cc). Never in a release or shipped configuration:
# test_native_guard_diag_define fails if any configuration sets it, a release configure refuses it here (checked at
# every configure: a shared build folder may keep it cached), and the packaging steps refuse a binary carrying its
# marker (builder_paths.py).
if(ANGELO_GUARD_DIAG_NO_INSTALL)
  if(ANGELO_RELEASE_CONFIGURATION OR ANGELO_REQUIRE_AGENT_RUNTIME)
    message(FATAL_ERROR
      "ANGELO_GUARD_DIAG_NO_INSTALL builds Angelo without the agent-script confinement; a release configuration "
      "(blender_release.cmake, ANGELO_REQUIRE_AGENT_RUNTIME=ON) never takes it. It may be cached in this build "
      "folder: configure with -DANGELO_GUARD_DIAG_NO_INSTALL=OFF, or use a separate folder for diagnostic builds.")
  endif()
  add_definitions(-DANGELO_GUARD_DIAG_NO_INSTALL)
endif()

# Only to check if `buildinfo` is available.
if(WITH_BUILDINFO)
  add_definitions(-DBUILD_DATE)
endif()

if(WITH_INSTALL_PORTABLE)
  add_definitions(-DWITH_INSTALL_PORTABLE)
endif()

if(WITH_PYTHON_MODULE)
  add_definitions(-DWITH_PYTHON_MODULE)
endif()


# Find the SSL certificate for the portable Blender installation.
# Without this, the absolute path on the builder is used, causing HTTPS access to fail.
# For example `urllib.request.urlopen("https://projects.blender.org")` fails
# (or any other HTTPS site). see: #102300 for details.
if(WITH_PYTHON AND WITH_PYTHON_INSTALL AND WITH_INSTALL_PORTABLE)
  # - `PYTHON_SSL_CERT_FILE` absolute path to the PEM file.
  find_python_module_file("certifi/cacert.pem" PYTHON_SSL_CERT_FILE _python_ssl_cert_file_relative)
  if(NOT PYTHON_SSL_CERT_FILE AND APPLE AND DEFINED LIBDIR)
    set(_libdir_cert "${LIBDIR}/python/lib/python${PYTHON_VERSION}/site-packages/certifi/cacert.pem")
    if(EXISTS "${_libdir_cert}")
      set(PYTHON_SSL_CERT_FILE "${_libdir_cert}" CACHE FILEPATH "" FORCE)
      set(_python_ssl_cert_file_relative "lib/python${PYTHON_VERSION}/site-packages/certifi/cacert.pem")
    endif()
    unset(_libdir_cert)
  endif()
  mark_as_advanced(PYTHON_SSL_CERT_FILE)
  if(PYTHON_SSL_CERT_FILE)
    add_definitions(-DPYTHON_SSL_CERT_FILE="${_python_ssl_cert_file_relative}")
  else()
    message(WARNING
      "Unable to find \"certifi/cacert.pem\" within \"${PYTHON_LIBPATH}\", "
      "this build will not be able to use bundled certificates with the \"ssl\" module!"
    )
  endif()
  unset(_python_ssl_cert_file_relative)
endif()

if(WITH_PYTHON_SAFETY)
  add_definitions(-DWITH_PYTHON_SAFETY)
endif()

if(WITH_AUDASPACE)
  # It's possible to build with AUDASPACE (for file IO) but without the `aud` Python API,
  # when building without NUMPY so define both `WITH_AUDASPACE` & `DWITH_AUDASPACE_PY`.
  add_definitions(-DWITH_AUDASPACE)
  if(WITH_PYTHON_NUMPY)
    add_definitions(-DWITH_AUDASPACE_PY)
    list(APPEND LIB bf::dependencies::optional::audaspace)
  endif()
endif()

if(WITH_BULLET)
  add_definitions(-DWITH_BULLET)
endif()

if(WITH_CODEC_SNDFILE)
  add_definitions(-DWITH_SNDFILE)
endif()

if(WITH_CYCLES)
  list(APPEND INC
    ../../../../intern/cycles/blender
  )
  list(APPEND LIB
    bf_intern_cycles
  )
  add_definitions(-DWITH_CYCLES)
endif()

if(WITH_CYCLES_OSL)
  add_definitions(-DWITH_CYCLES_OSL)
endif()

if(WITH_EMBREE)
  add_definitions(-DWITH_EMBREE)
endif()

if(WITH_FREESTYLE)
  list(APPEND INC
    ../../freestyle/intern/python
  )
  add_definitions(-DWITH_FREESTYLE)
endif()

if(WITH_IMAGE_CINEON)
  add_definitions(-DWITH_IMAGE_CINEON)
endif()

if(WITH_IMAGE_OPENJPEG)
  add_definitions(-DWITH_IMAGE_OPENJPEG)
endif()

if(WITH_IMAGE_WEBP)
  add_definitions(-DWITH_IMAGE_WEBP)
endif()

if(WITH_INPUT_NDOF)
  add_definitions(-DWITH_INPUT_NDOF)
endif()

if(WITH_INTERNATIONAL)
  add_definitions(-DWITH_INTERNATIONAL)
endif()

if(WITH_OPENAL)
  add_definitions(-DWITH_OPENAL)
endif()

if(WITH_OPENSUBDIV)
  add_definitions(-DWITH_OPENSUBDIV)
  list(APPEND INC
    ../../../../intern/opensubdiv
  )
endif()

if(WITH_JACK)
  add_definitions(-DWITH_JACK)
endif()

if(WITH_COREAUDIO)
  add_definitions(-DWITH_COREAUDIO)
endif()

if(WITH_LIBMV)
  add_definitions(-DWITH_LIBMV)
endif()

if(WITH_PULSEAUDIO)
  add_definitions(-DWITH_PULSEAUDIO)
endif()

if(WITH_WASAPI)
  add_definitions(-DWITH_WASAPI)
endif()

if(WITH_MOD_OCEANSIM)
  add_definitions(-DWITH_OCEANSIM)
endif()

if(WITH_MOD_REMESH)
  add_definitions(-DWITH_MOD_REMESH)
endif()

if(WITH_MOD_FLUID)
  add_definitions(-DWITH_FLUID)
endif()

if(WITH_IO_WAVEFRONT_OBJ)
  add_definitions(-DWITH_IO_WAVEFRONT_OBJ)
endif()

if(WITH_IO_PLY)
  add_definitions(-DWITH_IO_PLY)
endif()

if(WITH_IO_SPZ)
  add_definitions(-DWITH_IO_SPZ)
endif()

if(WITH_IO_STL)
  add_definitions(-DWITH_IO_STL)
endif()

if(WITH_IO_FBX)
  add_definitions(-DWITH_IO_FBX)
endif()

if(WITH_IO_GREASE_PENCIL)
  add_definitions(-DWITH_IO_GREASE_PENCIL)
endif()

if(WITH_ALEMBIC)
  add_definitions(-DWITH_ALEMBIC)
  list(APPEND INC
    ../../io/alembic
  )
endif()

if(WITH_USD)
  add_definitions(-DWITH_USD)
  if(WITH_USD_LAZY_DLOPEN)
    add_definitions(-DWITH_USD_LAZY_DLOPEN)
  endif()
  list(APPEND INC
    ../../io/usd
  )
endif()

if(WITH_XR_OPENXR)
  add_definitions(-DWITH_XR_OPENXR)
endif()

if(WITH_POTRACE)
  add_definitions(-DWITH_POTRACE)
endif()

if(WITH_PUGIXML)
  add_definitions(-DWITH_PUGIXML)
endif()

if(WITH_HARU)
  add_definitions(-DWITH_HARU)
endif()

if(WITH_SDL)
  add_definitions(-DWITH_SDL)
endif()

if(WITH_HYDRA)
  list(APPEND LIB
    bf_render_hydra
  )
  add_definitions(-DWITH_HYDRA)
endif()

if(WITH_OPENTIMELINEIO)
  add_definitions(-DWITH_OPENTIMELINEIO)
endif()

if(WITH_EXPERIMENTAL_FEATURES)
  add_definitions(-DWITH_EXPERIMENTAL_FEATURES)
endif()

# Keep fixture hooks in native test builds.
if(WITH_GTESTS)
  set_source_files_properties(bpy_angelo_undo.cc bpy_angelo_checkpoint.cc
                              PROPERTIES COMPILE_DEFINITIONS WITH_GTESTS)
  if(APPLE)
    set_source_files_properties(bpy_angelo_guard_confine_owned.cc
                                PROPERTIES COMPILE_DEFINITIONS WITH_GTESTS)
  endif()
endif()

blender_add_lib(bf_python "${SRC}" "${INC}" "${INC_SYS}" "${LIB}")

# RNA_prototypes.hh
add_dependencies(bf_python bf_rna)

if(WITH_GTESTS)
  set(TEST_SRC
    bpy_angelo_checkpoint_binding_test.cc
    bpy_angelo_clipboard_test.cc
    bpy_angelo_guard_authority_core_test.cc
    bpy_angelo_guard_authority_keys_test.cc
    bpy_angelo_guard_authority_ledger_test.cc
    bpy_angelo_guard_authority_frames_test.cc
    bpy_angelo_guard_authority_covers_test.cc
    bpy_angelo_guard_authority_routing_test.cc
    bpy_angelo_guard_confine_automount_test.cc
    bpy_angelo_guard_confine_changes_test.cc
    bpy_angelo_guard_confine_chats_test.cc
    bpy_angelo_guard_confine_links_test.cc
    bpy_angelo_guard_confine_moves_test.cc
    bpy_angelo_guard_confine_owned_test.cc
    bpy_angelo_guard_confine_tree_test.cc
    bpy_angelo_guard_confine_paths_test.cc
    bpy_angelo_guard_confine_policy_test.cc
    tests/bpy_angelo_guard_confine_tasks_win_test.cc
    tests/bpy_angelo_guard_confine_write_roots_test.cc
    bpy_angelo_guard_confine_startup_boundary_test.cc
    bpy_angelo_guard_confine_startup_cost_test.cc
    bpy_angelo_guard_confine_startup_test.cc
    bpy_angelo_guard_confine_remote_test.cc
    bpy_angelo_guard_confine_reparse_win_test.cc
    bpy_angelo_guard_confine_vouches_test.cc
    bpy_angelo_guard_confine_winpath_test.cc
    bpy_angelo_guard_confine_writer_registry_test.cc
    bpy_angelo_guard_confine_writer_restore_context_test.cc
    bpy_angelo_guard_confine_writer_restore_test.cc
    bpy_angelo_guard_confine_writers_test.cc
    bpy_angelo_guard_sha256_test.cc
    bpy_angelo_jobs_caches_test.cc
    bpy_angelo_listen_test.cc
    bpy_angelo_read_scalar_const_test.cc
  )
  set_source_files_properties(bpy_angelo_guard_confine_writer_registry_test.cc PROPERTIES
    COMPILE_DEFINITIONS "ANGELO_RNA_GENERATED_DIR=\"${CMAKE_BINARY_DIR}/source/blender/makesrna/intern\"")
  if(WITH_CODEC_FFMPEG)
    # RNA defines FFmpegSettings.format only with FFmpeg (makesrna's WITH_FFMPEG).
    set_property(SOURCE bpy_angelo_guard_confine_writer_registry_test.cc APPEND PROPERTY COMPILE_DEFINITIONS WITH_FFMPEG)
  endif()
  set(TEST_INC
    ${INC}
    ${CMAKE_CURRENT_SOURCE_DIR}
  )
  set(TEST_LIB
    ${LIB}
    bf_python
    bf_rna
  )
  blender_add_test_suite_lib(python_intern "${TEST_SRC}" "${TEST_INC}" "${INC_SYS}" "${TEST_LIB}")
  # The tests include the generated RNA_prototypes.hh.
  if(WITH_TESTS_SINGLE_BINARY)
    add_dependencies(python_intern_tests bf_rna)
  else()
    foreach(_test_source IN LISTS TEST_SRC)
      get_filename_component(_test_name "${_test_source}" NAME_WE)
      add_dependencies(python_intern_${_test_name} bf_rna)
    endforeach()
  endif()
endif()
