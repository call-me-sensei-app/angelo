/* SPDX-FileCopyrightText: 2007 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup wm
 *
 * Manage initializing resources and correctly shutting down.
 */

#include <atomic>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <mutex>
#include <thread>

#ifdef _WIN32
#  include <io.h>
#else
#  include <unistd.h>
#endif

#include "MEM_guardedalloc.h"

#include "CLG_log.h"

#include "DNA_genfile.h"
#include "DNA_scene_types.h"
#include "DNA_userdef_types.h"
#include "DNA_windowmanager_types.h"

#include "BLI_fileops.hh"
#include "BLI_listbase.hh"
#include "BLI_memory_cache.hh"
#include "BLI_path_utils.hh"
#include "BLI_string.hh"
#include "BLI_task_c.hh"
#include "BLI_threads.hh"
#include "BLI_timer.hh"
#include "BLI_utildefines.hh"

#include "BLT_translation.hh"

#include "BLO_undofile.hh"
#include "BLO_writefile.hh"

#include "BKE_blender.hh"
#include "BKE_blender_project.hh"
#include "BKE_blendfile.hh"
#include "BKE_callbacks.hh"
#include "BKE_context.hh"
#include "BKE_global.hh"
#include "BKE_icons.hh"
#include "BKE_image.hh"
#include "BKE_image_gpu.hh"
#include "BKE_keyconfig.h"
#include "BKE_lib_remap.hh"
#include "BKE_main.hh"
#include "BKE_mball_tessellate.hh"
#include "BKE_preferences.h"
#include "BKE_preview_image.hh"
#include "BKE_recents.hh"
#include "BKE_report.hh"
#include "BKE_scene.hh"
#include "BKE_screen.hh"
#include "BKE_sound.hh"
#include "BKE_vfont.hh"

#include "BKE_addon.h"
#include "BKE_appdir.hh"
#include "BKE_blender_cli_command.hh"
#include "BKE_mask.hh"     /* Free mask clipboard. */
#include "BKE_material.hh" /* #BKE_material_copybuf_clear. */
#include "BKE_studiolight.h"
#include "BKE_subdiv.hh"
#include "BKE_tracking.hh" /* Free tracking clipboard. */

#include "RE_engine.h"
#include "RE_pipeline.h" /* `RE_` free stuff. */

#ifdef WITH_PYTHON
#  include "BPY_extern_python.hh"
#  include "BPY_extern_run.hh"
#  include "intern/bpy_angelo_draw_scope.hh"
#  include "intern/bpy_angelo_guard_confine.hh"
#endif

#include "GHOST_ISystem.hh"

#include "RNA_define.hh"

#include "WM_api.hh"
#include "WM_keymap.hh"
#include "WM_message.hh"
#include "WM_types.hh"

#include "WM_angelo_gpu_startup.hh"
#include "WM_angelo_job_reports.hh"
#include "wm.hh"
#include "wm_cursors.hh"
#include "wm_event_system.hh"
#include "wm_files.hh"
#include "wm_platform_support.hh"
#include "wm_surface.hh"
#include "wm_window.hh"
#include "wm_window_private.hh"

#include "ED_anim_api.hh"
#include "ED_asset.hh"
#include "ED_geometry.hh"
#include "ED_gpencil_legacy.hh"
#include "ED_grease_pencil.hh"
#include "ED_image.hh"
#include "ED_keyframes_edit.hh"
#include "ED_keyframing.hh"
#include "ED_node.hh"
#include "ED_object.hh"
#include "ED_render.hh"
#include "ED_screen.hh"
#include "ED_space_api.hh"
#include "ED_undo.hh"
#include "ED_util.hh"

#include "BLF_api.hh"
#include "BLT_lang.hh"

#include "UI_interface.hh"
#include "UI_resources.hh"
#include "UI_string_search.hh"

#include "GPU_context.hh"
#include "GPU_init_exit.hh"
#include "GPU_shader.hh"

#include "DEG_depsgraph.hh"
#include "DEG_depsgraph_query.hh"

#include "ANIM_keyingsets.hh"

#include "DRW_engine.hh"

namespace blender {

CLG_LOGREF_DECLARE_GLOBAL(WM_LOG_OPERATORS, "operator");
CLG_LOGREF_DECLARE_GLOBAL(WM_LOG_EVENTS, "event");
CLG_LOGREF_DECLARE_GLOBAL(WM_LOG_TOOL_GIZMO, "tool.gizmo");
CLG_LOGREF_DECLARE_GLOBAL(WM_LOG_MSGBUS_PUB, "msgbus.pub");
CLG_LOGREF_DECLARE_GLOBAL(WM_LOG_MSGBUS_SUB, "msgbus.sub");

static CLG_LogRef LOG_BLEND = {"blend"};
static CLG_LogRef LOG_GPU_INIT = {"gpu.init"};

static void wm_init_scripts_extensions_once(bContext *C);

static bool wm_start_with_console = false;

void WM_init_state_start_with_console_set(bool value)
{
  wm_start_with_console = value;
}

/**
 * Since we cannot know in advance if we will require the draw manager
 * context when starting blender in background mode (specially true with
 * scripts) we defer the ghost initialization the most as possible
 * so that it does not break anything that can run in headless mode (as in
 * without display server attached).
 */
static std::atomic<bool> gpu_is_init = false;
/** The system refused a GPU context (or the backend is unsupported) once: never retried. */
static std::atomic<bool> gpu_context_unavailable = false;
/** Serializes the on-demand start in background mode (a job thread and the main thread may both
 * ask). */
static std::mutex gpu_init_mutex;
/** QA only, background only: the system's refusal of a context, on any machine, so the refusals
 * of GPU-drawn features are tested on GPU machines too (test_blender_gpu_unavailable). Read once
 * as #WM_init starts, before Python runs: a script cannot set it. */
static bool gpu_refused_for_qa = false;

void WM_init_gpu_backend()
{
  GPU_backend_type_selection_detect();
}

/** Refuse from now on, saying why once. */
static void wm_gpu_refused(const char *why)
{
  gpu_context_unavailable = true;
  CLOG_WARN(&LOG_GPU_INIT, "%s: GPU features (such as the GPU compositor) are unavailable", why);
}

/** \a leave_unbound (Angelo, #WM_angelo_background_draw_context_enter): end the start with nothing bound on this
 * thread, unbound while the start still holds the draw locks, instead of leaving the viewport context bound for a
 * background caller (a renderer that takes the locks next activates that same context: it must not still be current
 * here). */
static bool wm_init_gpu_offscreen_ex(const bool leave_unbound)
{
  /* Runs once: a second caller (another thread that asked meanwhile) finds it done. Returns whether this call
   * initialized the GPU (Angelo: the draw scope's QA contention follows only its own start). */
  std::scoped_lock lock(gpu_init_mutex);
  if (gpu_is_init || gpu_context_unavailable) {
    return false;
  }

  if (G.background) {
    /* Init on demand for background mode, already done for foreground mode. */
    WM_init_gpu_backend();

    /* Ghost is still not initialized elsewhere in background mode. */
    wm_ghost_init_background();
  }

  if (!GPU_backend_supported()) {
    wm_gpu_refused("The GPU backend is not supported");
    return false;
  }

  /* Needs to be first to have an OpenGL context bound. Without a context the GPU module stays
   * uninitialized, so GPU users take their CPU path or report the GPU as unavailable. */
  if (gpu_refused_for_qa || !DRW_gpu_context_create()) {
    wm_gpu_refused("Unable to create a GPU context");
    return false;
  }

  GPU_init();

  if (G.debug & G_DEBUG_GPU_COMPILE_SHADERS) {
    GPU_shader_compile_static();
  }

  /* Some part of the code assumes no context is left bound. */
  if (leave_unbound) {
    DRW_angelo_gpu_context_disable_unbound();
  }
  else {
    DRW_gpu_context_disable_ex(true);
  }

  gpu_is_init = true;
  return true;
}

void WM_init_gpu_offscreen()
{
  wm_init_gpu_offscreen_ex(false);
}

/** Angelo: the binding #WM_angelo_background_draw_context_enter found, restored by its exit; set while entered. */
static GPUContext *angelo_draw_previous = nullptr;
static bool angelo_draw_entered = false;

/** Angelo QA (`ANGELO_QA_CONTEND_DRAW_SCOPE`, background only, read once as #WM_init starts, before Python runs):
 * the first scope that starts the GPU meets a draw lock another thread took right after the start, as a renderer
 * may (test_blender_view_pool_exit, case cold_refused). One-shot. */
static bool angelo_contend_for_qa = false;

/** Try the scope with the draw lock held by another thread for the attempt (#angelo_contend_for_qa). The holder only
 * tries the lock: should a renderer hold it already (one that may be waiting for the GIL this thread holds), the
 * holder reports at once and the attempt meets that renderer's lock instead; either way the scope is refused. */
static bool angelo_try_enter_contended(GPUContext *previous)
{
  std::atomic<bool> tried = false, release = false;
  std::thread holder([&]() {
    const bool took = DRW_angelo_lock_try_start();
    tried = true;
    while (!release.load()) {
      std::this_thread::yield();
    }
    if (took) {
      DRW_lock_end();
    }
  });
  while (!tried.load()) {
    std::this_thread::yield();
  }
  const bool entered = DRW_angelo_gpu_context_try_enter(previous);
  release = true;
  holder.join();
  return entered;
}

bool WM_angelo_background_draw_context_enter(const bool allow_init)
{
  if (!G.background || !BLI_thread_is_main() || angelo_draw_entered) {
    return false;
  }
  /* What the caller had bound, read before a GPU start. */
  GPUContext *previous = GPU_context_active_get();
  /* A GPU start never changes the caller's binding, whether the scope is then entered or refused (a render may
   * take the draw lock right after the start): with nothing bound before it, the start ends unbound, inside its own
   * locks (review r8). `started_here`: this call initialized the GPU (another thread may have won the start). */
  const bool started_here = allow_init && !gpu_is_init.load() && !gpu_context_unavailable &&
                            wm_init_gpu_offscreen_ex(previous == nullptr);
  if (!gpu_is_init.load()) {
    return false; /* A drain never starts the GPU: nothing drew without it. */
  }
  const bool contend = started_here && angelo_contend_for_qa;
  angelo_contend_for_qa = angelo_contend_for_qa && !contend;
  if (!(contend ? angelo_try_enter_contended(previous) : DRW_angelo_gpu_context_try_enter(previous))) {
    return false;
  }
  angelo_draw_previous = previous;
  angelo_draw_entered = true;
  return true;
}

void WM_angelo_background_draw_context_exit()
{
  if (!BLI_thread_is_main() || !angelo_draw_entered) {
    return; /* The scope belongs to the main thread: no other thread ends it or touches its locks. */
  }
  angelo_draw_entered = false;
  DRW_angelo_gpu_context_leave(angelo_draw_previous);
  angelo_draw_previous = nullptr;
}

bool WM_gpu_is_available()
{
  if (gpu_is_init) {
    return true;
  }
  if (gpu_context_unavailable) {
    return false;
  }
  if (!G.background) {
    /* Foreground mode initializes the GPU with its first window. */
    return false;
  }
  /* The on-demand start, from whichever thread asks first: the draw manager's own background
   * start (#DRW_render_context_enable) makes it from a job's thread too, so the answer is always
   * the system's, never a guess. */
  WM_init_gpu_offscreen();
  return gpu_is_init;
}

const char *WM_gpu_unavailable_message()
{
  return N_("This needs a graphics card (GPU), and none is usable on this computer");
}

static void sound_jack_sync_callback(Main *bmain, int mode, double time)
{
  /* Ugly: Blender doesn't like it when the animation is played back during rendering. */
  if (G.is_rendering) {
    return;
  }

  wmWindowManager *wm = bmain->wm.first();

  for (wmWindow &window : wm->windows) {
    Scene *scene = WM_window_get_active_scene(&window);
    if ((scene->audio.flag & AUDIO_SYNC) == 0) {
      continue;
    }
    ViewLayer *view_layer = WM_window_get_active_view_layer(&window);
    Depsgraph *depsgraph = BKE_scene_get_depsgraph(scene, view_layer);
    if (depsgraph == nullptr) {
      continue;
    }
    Scene *scene_eval = DEG_get_evaluated_scene(depsgraph);
    BKE_sound_jack_scene_update(scene_eval, mode, time);
  }
}

void WM_init(bContext *C, int argc, const char **argv)
{
  gpu_refused_for_qa = G.background && BLI_getenv("ANGELO_QA_REFUSE_GPU_CONTEXT") != nullptr;
  angelo_contend_for_qa = G.background && BLI_getenv("ANGELO_QA_CONTEND_DRAW_SCOPE") != nullptr;

  if (!G.background) {
    wm_ghost_init(C); /* NOTE: it assigns C to ghost! */
    wm_init_cursor_data();
    BKE_sound_jack_sync_callback_set(sound_jack_sync_callback);
  }

  BKE_addon_pref_type_init();
  BKE_keyconfig_pref_type_init();

  wm_operatortypes_register();

  WM_paneltype_init(); /* Lookup table only. */
  WM_menutype_init();
  WM_uilisttype_init();
  wm_gizmotype_init();
  wm_gizmogrouptype_init();

  ED_undosys_type_init();

  BKE_library_callback_free_notifier_reference_set(WM_main_remove_notifier_reference);
  BKE_library_callback_free_notifier_references_set(WM_main_remove_notifier_references);
  BKE_region_callback_free_gizmomap_set(wm_gizmomap_remove);
  BKE_region_callback_refresh_tag_gizmomap_set(WM_gizmomap_tag_refresh);
  BKE_library_callback_remap_editor_id_reference_set(WM_main_remap_editor_id_reference);
  BKE_spacedata_callback_id_remap_set(ED_spacedata_id_remap_single);
  DEG_editors_set_update_cb(ED_render_id_flush_update, ED_render_scene_update);

  ED_spacetypes_init();

  ED_node_init_butfuncs();

  BLF_init();

  if (!G.background) {
    recents::init_async();
  }

  BLT_lang_init();
  /* Must call first before doing any `.blend` file reading,
   * since versioning code may create new IDs. See #57066. */
  BLT_lang_set(nullptr);

  /* Init icons & previews before reading .blend files for preview icons, which can
   * get triggered by the depsgraph. This is also done in background mode
   * for scripts that do background processing with preview icons. */
  BKE_icons_init(BIFICONID_LAST_STATIC);
  BKE_preview_images_init();

  WM_msgbus_types_init();

  /* Studio-lights needs to be init before we read the home-file,
   * otherwise the versioning cannot find the default studio-light. */
  BKE_studiolight_init();

  BLI_assert((G.fileflags & G_FILE_NO_UI) == 0);

  /**
   * NOTE(@ideasman42): Startup file and order of initialization.
   *
   * Loading #BLENDER_STARTUP_FILE, #BLENDER_USERPREF_FILE, starting Python and other sub-systems,
   * have inter-dependencies, for example.
   *
   * - Some sub-systems depend on the preferences (initializing icons depend on the theme).
   * - Add-ons depends on the preferences to know what has been enabled.
   * - Add-ons depends on the window-manger to register their key-maps.
   * - Evaluating the startup file depends on Python for animation-drivers (see #89046).
   * - Starting Python depends on the startup file so key-maps can be added in the window-manger.
   *
   * Loading preferences early, then application subsystems and finally the startup data would
   * simplify things if it weren't for key-maps being part of the window-manager
   * which is blend file data.
   * Creating a dummy window-manager early, or moving the key-maps into the preferences
   * would resolve this and may be worth looking into long-term, see: D12184 for details.
   */
  wmFileReadPost_Params *params_file_read_post = nullptr;
  wmHomeFileRead_Params read_homefile_params{};
  read_homefile_params.use_data = true;
  read_homefile_params.use_userdef = true;
  read_homefile_params.use_factory_settings = G.factory_startup;
  read_homefile_params.use_empty_data = false;
  read_homefile_params.filepath_startup_override = nullptr;
  read_homefile_params.app_template_override = WM_init_state_app_template_get();
  read_homefile_params.is_first_time = true;

#ifdef WITH_PYTHON
  /* Angelo: Windows' share connections before any document loads (a startup file's own paths can't add one). */
  BPY_angelo_guard_connections_at_start();
#endif
  wm_homefile_read_ex(C, &read_homefile_params, nullptr, &params_file_read_post);

  /* NOTE: leave `G_MAIN->filepath` set to an empty string since this
   * matches behavior after loading a new file. */
  BLI_assert(G_MAIN->filepath[0] == '\0');

  /* Call again to set from preferences. */
  BLT_lang_set(nullptr);

  /* For file-system. Called here so can include user preference paths if needed. */
  ED_file_init();

  if (!G.background) {
    wmWindowManager *wm = CTX_wm_manager(C);
    if (wm != nullptr) {
      wm_window_ghostwindows_remove_invalid(C, wm);
    }
    if (wm == nullptr || wm->windows.is_empty()) {
      if (params_file_read_post != nullptr) {
        MEM_delete_void(static_cast<void *>(params_file_read_post));
        params_file_read_post = nullptr;
      }
      WM_exit(C, EXIT_FAILURE);
    }

    GPU_render_begin();

#ifdef WITH_INPUT_NDOF
    /* Sets 3D mouse dead-zone. */
    WM_ndof_deadzone_set(U.ndof_deadzone);
#endif
    WM_init_gpu_offscreen();

    if (!gpu_is_init) {
      /* Windows got a context but the draw manager did not: nothing could draw. Blender's own
       * words for an unsupported platform, then exit (the interface would draw without one). */
      char title[256], message[1024];
      SNPRINTF(title,
               "%s - %s",
               ANGELO_PRODUCT_NAME,
               CTX_IFACE_(BLT_I18NCONTEXT_ID_WINDOWMANAGER, "Platform Unsupported"));
      SNPRINTF(message,
               "%s\n \n%s",
               CTX_IFACE_(BLT_I18NCONTEXT_ID_WINDOWMANAGER,
                          "Your graphics card or driver version is not supported."),
               CTX_IFACE_(BLT_I18NCONTEXT_ID_WINDOWMANAGER, "Angelo will now close."));
      WM_ghost_show_message_box(title, message, "", "Exit", "", GHOST_DialogError);
      WM_exit(C, -1);
    }

    if (!WM_platform_support_perform_checks()) {
      WM_exit(C, -1);
    }

    GPU_context_begin_frame(GPU_context_active_get());
    ui::init();
    GPU_context_end_frame(GPU_context_active_get());
    GPU_render_end();
  }

  bke::subdiv::init();

  ED_spacemacros_init();

  /* Angelo: the GPU is initialized; from here to the main loop start-up scripts run, and a
   * death is theirs, not a failed Vulkan start (`wm_angelo_gpu_startup.cc`). */
  WM_angelo_gpu_startup_scripts_begin();

#ifdef WITH_PYTHON
  BPY_python_start(C, argc, argv);
  BPY_python_reset(C);
#else
  UNUSED_VARS(argc, argv);
#endif

  if (!G.background) {
    GHOST_ISystem *ghost_system = GHOST_ISystem::getSystem();
    if (wm_start_with_console) {
      ghost_system->setConsoleWindowState(GHOST_kConsoleWindowStateShow);
    }
    else {
      ghost_system->setConsoleWindowState(GHOST_kConsoleWindowStateHideForNonConsoleLaunch);
    }
  }

  ED_render_clear_mtex_copybuf();

  if (!G.background) {
    wm_history_file_read();
    ui::string_search::read_recent_searches_file();
  }

  STRNCPY(G.filepath_last_library, BKE_main_blendfile_path_from_global());

  CTX_py_init_set(C, true);

  /* Postpone updating the key-configuration until after add-ons have been registered,
   * needed to properly load user-configured add-on key-maps, see: #113603. */
  WM_keyconfig_update_postpone_begin();

  WM_keyconfig_init(C);

  /* Load add-ons after key-maps have been initialized (but before the blend file has been read),
   * important to guarantee default key-maps have been declared & before post-read handlers run. */
  wm_init_scripts_extensions_once(C);

  WM_keyconfig_update_postpone_end();
  WM_keyconfig_update_on_startup(G_MAIN->wm.first());

  wm_homefile_read_post(C, params_file_read_post);
}

static bool wm_init_splash_show_on_startup_check()
{
  if (U.uiflag & USER_SPLASH_DISABLE) {
    return false;
  }

  bool use_splash = false;

  const char *blendfile_path = BKE_main_blendfile_path_from_global();
  if (blendfile_path[0] == '\0') {
    /* Common case, no file is loaded, show the splash. */
    use_splash = true;
  }
  else {
    /* A less common case, if there is no user preferences, show the splash screen
     * so the user has the opportunity to restore settings from a previous version. */
    use_splash = !bke::preferences::exists();
  }

  return use_splash;
}

void WM_init_splash_on_startup(bContext *C)
{
  if (!wm_init_splash_show_on_startup_check()) {
    return;
  }

  WM_init_splash(C);
}

bool wm_init_last_project_on_startup(Main *bmain)
{
  if (G.background || !(U.pref_flag & USER_PREF_FLAG_PROJECT_REMEMBER)) {
    return false;
  }

  const std::string root_path = recents::Section("project").get<std::string>("last");
  if (root_path.empty() || !BLI_is_dir(root_path.c_str())) {
    return false;
  }

  return BKE_blender_project_init_from_root_path(bmain, root_path);
}

void wm_exit_project_data_store(Main *bmain)
{
  BKE_blender_project_config_autosave(bmain);

  const std::string root_path = BKE_blender_project_read_callback(
      bmain, [](const bke::BlenderProject *project) {
        return project ? std::string(project->get_root_path()) : std::string();
      });
  recents::Section("project").set("last", root_path);
}

void WM_init_splash(bContext *C)
{
  wmWindowManager *wm = CTX_wm_manager(C);
  /* NOTE(@ideasman42): this should practically never happen. */
  if (wm->windows.is_empty()) [[unlikely]] {
    return;
  }

  wmWindow *prevwin = CTX_wm_window(C);
  CTX_wm_window_set(C, wm->windows.first());
  WM_operator_name_call(C, "WM_OT_splash", wm::OpCallContext::InvokeDefault, nullptr, nullptr);
  CTX_wm_window_set(C, prevwin);
}

/** Load add-ons & app-templates once on startup. */
static void wm_init_scripts_extensions_once(bContext *C)
{
#ifdef WITH_PYTHON
  const char *imports[] = {"bpy", nullptr};
  BPY_run_string_eval(C, imports, "bpy.utils.load_scripts_extensions()");
#else
  UNUSED_VARS(C);
#endif
}

/* Free strings of open recent files. */
static void free_openrecent()
{
  for (RecentFile &recent : G.recent_files) {
    MEM_delete(recent.filepath);
  }

  BLI_freelistN(&(G.recent_files));
}

static int wm_exit_handler(bContext *C, const wmEvent *event, void *userdata)
{
  WM_exit(C, EXIT_SUCCESS);

  UNUSED_VARS(event, userdata);
  return WM_UI_HANDLER_BREAK;
}

static void wm_exit_schedule_delayed_for_window(const bContext *C, wmWindow &win)
{
  /* Use modal UI handler for now.
   * Could add separate WM handlers or so, but probably not worth it. */
  WM_event_add_ui_handler(
      C, &win.runtime->modalhandlers, wm_exit_handler, nullptr, nullptr, eWM_EventHandlerFlag(0));
  WM_event_add_mousemove(&win); /* Ensure handler actually gets called. */
}

void wm_exit_schedule_delayed(const bContext *C)
{
  /* What we do here is a little bit hacky, but quite simple and doesn't require bigger
   * changes: Add a handler wrapping WM_exit() to cause a delayed call of it. */

  if (wmWindow *win = CTX_wm_window(C)) {
    wm_exit_schedule_delayed_for_window(C, *win);
  }
  else {
    /* Unlikely but possible, in this case just ensure exit runs as it's not interactive. */
    wmWindowManager *wm = G_MAIN->wm.first();
    for (wmWindow &win : wm->windows) {
      wm_exit_schedule_delayed_for_window(C, win);
    }
  }
}

void UV_clipboard_free();

/**
 * Write the session recovery file (#BLENDER_QUIT_FILE, File > Recover > Last Session): what a quit
 * keeps, and what a lost display connection keeps (#wm_ghost_display_lost). Needs no window and no
 * GPU: the edits are flushed into the data, which is written as it is.
 */
bool wm_exit_session_recovery_write(Main *bmain)
{
  char filepath[FILE_MAX];
  const int fileflags = G.fileflags | G_FILE_COMPRESS | G_FILE_RECOVER_WRITE;

  BLI_path_join(filepath, sizeof(filepath), BKE_tempdir_base(), BLENDER_QUIT_FILE);

  ED_editors_flush_edits(bmain);
  ED_image_internal_autosave_flush(bmain);

  BlendFileWriteParams blend_file_write_params{};
  blend_file_write_params.use_durable = true;
  FileIdentity written{};
  bool written_valid = false;
  blend_file_write_params.written = &written;
  blend_file_write_params.written_valid = &written_valid;
  if (!BLO_write_file(bmain, filepath, fileflags, &blend_file_write_params, nullptr)) {
    WM_angelo_quit_written_note(false);
    return false;
  }
  CLOG_INFO_NOCHECK(&LOG_BLEND, "Saved session recovery to \"%s\"", filepath);
  /* Angelo: the session's unconfirmed Save over a restored document is asked again, and the
   * private recovery receipt records the descriptor-backed identity of quit.blend. */
  WM_angelo_recovery_note_write(bmain, filepath, written_valid ? &written : nullptr);
  WM_angelo_quit_written_note(true);
  return true;
}

void WM_exit_ex(bContext *C, const bool do_python_exit, const bool do_user_exit_actions)
{
  wmWindowManager *wm = C ? CTX_wm_manager(C) : nullptr;

  /* Angelo: an exit Blender makes once the GPU is initialized is not a failed GPU start
   * (`wm_angelo_gpu_startup.cc`). */
  WM_angelo_gpu_startup_exit();

  /* While nothing technically prevents saving user data in background mode,
   * don't do this as not typically useful and more likely to cause problems
   * if automated scripts happen to write changes to the preferences for example.
   * Saving #BLENDER_QUIT_FILE is also not likely to be desired either. */
  BLI_assert(G.background ? (do_user_exit_actions == false) : true);

  if (C) {
    /* Run `exit_pre` Python handlers. */
    BKE_callback_exec_boolean(CTX_data_main(C), do_user_exit_actions, BKE_CB_EVT_EXIT_PRE);
  }

  /* First wrap up running stuff, we assume only the active WM is running. */
  /* Modal handlers are on window level freed, others too? */
  /* NOTE: same code copied in `wm_files.cc`. */
  if (C && wm) {
    if (do_user_exit_actions) {
      wm_exit_project_data_store(CTX_data_main(C));

      /* Save quit.blend. */
      wm_exit_session_recovery_write(CTX_data_main(C));
    }

    WM_jobs_kill_all(wm);
    /* Angelo: no ended job's reports outlive the session (#WM_angelo_job_reports.hh). */
    wm::angelo::job_reports_clear();

    for (wmWindow &win : wm->windows) {
      CTX_wm_window_set(C, &win); /* Needed by operator close callbacks. */
      WM_event_remove_handlers(C, &win.runtime->handlers);
      WM_event_remove_handlers(C, &win.runtime->modalhandlers);
      ED_screen_exit(C, &win, WM_window_get_active_screen(&win));
    }

    if (!G.background) {
      ui::string_search::write_recent_searches_file();
    }

    if (do_user_exit_actions) {
      if ((U.pref_flag & USER_PREF_FLAG_SAVE) && ((G.f & G_FLAG_USERPREF_NO_SAVE_ON_EXIT) == 0)) {
        if (U.runtime.is_dirty) {
          BKE_blendfile_userdef_write_all(nullptr);
        }
      }
      /* Free the callback data used on file-open
       * (will be set when a recover operation has run). */
      wm_test_autorun_revert_action_set(nullptr, nullptr);
    }
  }

#ifdef WITH_PYTHON
  /* Angelo: on every exit path (with or without a context; after the jobs stopped above, before Blender's data, render
   * engines and draw caches are freed), GPU objects the add-on still pools are freed: what ``exit_pre`` could not
   * (a job held the draw lock) or never saw (a script cleared it) (bpy_angelo_draw_scope.hh). */
  BPY_angelo_exit_drain();
#endif

#if defined(WITH_PYTHON) && !defined(WITH_PYTHON_MODULE)
  /* Without this, we there isn't a good way to manage false-positive resource leaks
   * where a #PyObject references memory allocated with guarded-alloc, #71362.
   *
   * This allows add-ons to free resources when unregistered (which is good practice anyway).
   *
   * Don't run this code when built as a Python module as this runs when Python is in the
   * process of shutting down, where running a snippet like this will crash, see #82675.
   * Instead use the `atexit` module, installed by #BPY_python_start.
   *
   * Don't run this code when `C` is null because #pyrna_unregister_class
   * passes in `CTX_data_main(C)` to un-registration functions.
   * Further: `addon_utils.disable_all()` may call into functions that expect a valid context,
   * supporting all these code-paths with a null context is quite involved for such a corner-case.
   *
   * Check `CTX_py_init_get(C)` in case this function runs before Python has been initialized.
   * Which can happen when the GPU backend fails to initialize.
   */
  if (C && CTX_py_init_get(C)) {
    /* Calls `addon_utils.disable_all()` as well as unregistering all "startup" modules. */
    const char *imports[] = {"bpy", "bpy.utils", nullptr};
    BPY_run_string_eval(C, imports, "bpy.utils._on_exit()");
  }
#endif

  /* Perform this early in case commands reference other data freed later in this function.
   * This most run:
   * - After add-ons are disabled because they may unregister commands.
   * - Before Python exits so Python objects can be de-referenced.
   * - Before #BKE_blender_atexit runs they free the `argv` on WIN32.
   */
  BKE_blender_cli_command_free_all();

  BLI_timer_free();

  WM_paneltype_clear();

  BKE_addon_pref_type_free();
  BKE_keyconfig_pref_type_free();
  BKE_materials_exit();

  wm_operatortype_free();
  wm_surfaces_free();
  wm_dropbox_free();
  WM_menutype_free();

  /* All non-screen and non-space stuff editors did, like edit-mode. */
  if (C) {
    Main *bmain = CTX_data_main(C);
    ED_editors_exit(bmain, true);
  }

  free_openrecent();

  BKE_mball_cubeTable_free();

  /* Clear the cache which may (indirectly) contain e.g. GPU resources which need to be freed
   * before the GPU backend is destroyed. */
  memory_cache::clear();

  /* Render code might still access databases. */
  RE_FreeAllRender();
  RE_engines_exit();

  ED_preview_free_dbase(); /* Frees a Main dbase, before #BKE_blender_free! */
  ed::object::angelo_bake_inputs_exit();
  ed::asset::list::storage_exit();

  BKE_tracking_clipboard_free();
  BKE_mask_clipboard_free();
  BKE_vfont_clipboard_free();
  ed::greasepencil::clipboard_free();
  ed::greasepencil::keyframe_clipboard_free();
  ed::geometry::node_group_operator_static_eval_log_free();
  UV_clipboard_free();
  wm_clipboard_free();

  bke::subdiv::exit();

#ifdef WITH_PYTHON
  /* Close any `_bpy._angelo_movie` readers before `BKE_blender_free()` -> `MOV_exit()` destroys
   * the FFmpeg swscale cache (Python itself shuts down later via `BPY_python_end()`). */
  BPY_angelo_movie_close_all();
#endif

  /* Frees the entire library (#G_MAIN) and space-types. */
  BKE_blender_free();

  /* Important this runs after #BKE_blender_free because the window manager may be allocated
   * when `C` is null, holding references to undo steps which will fail to free if their types
   * have been freed first. */
  ED_undosys_type_free();

  /* Free the GPU subdivision data after the database to ensure that subdivision structs used by
   * the modifiers were garbage collected. */
  if (gpu_is_init) {
    draw::DRW_cache_free_old_subdiv();
  }

  ANIM_fcurves_copybuf_free();
  ANIM_drivers_copybuf_free();
  ANIM_driver_vars_copybuf_free();
  ANIM_fmodifiers_copybuf_free();
  ED_gpencil_anim_copybuf_free();

  /* Free gizmo-maps after freeing blender,
   * so no deleted data get accessed during cleaning up of areas. */
  wm_gizmomaptypes_free();
  wm_gizmogrouptype_free();
  wm_gizmotype_free();
  /* Same for UI-list types. */
  WM_uilisttype_free();

  BLF_exit();

  if (!G.background && do_user_exit_actions) {
    recents::save();
  }

  BLT_lang_free();

  animrig::keyingset_infos_exit();

  //  free_txt_data();

#ifdef WITH_PYTHON
  /* Option not to exit Python so this function can be called from 'atexit'. */
  if ((C == nullptr) || CTX_py_init_get(C)) {
    /* NOTE: (old note)
     * before BKE_blender_free so Python's garbage-collection happens while library still exists.
     * Needed at least for a rare crash that can happen in python-drivers.
     *
     * Update for Blender 2.5, move after #BKE_blender_free because Blender now holds references
     * to #PyObject's so #Py_DECREF'ing them after Python ends causes bad problems every time
     * the python-driver bug can be fixed if it happens again we can deal with it then. */
    BPY_python_end(do_python_exit);
  }
#else
  (void)do_python_exit;
#endif

  ED_file_exit(); /* For file-selector menu data. */

  /* Delete GPU resources and context. The UI also uses GPU resources and so
   * is also deleted with the context active. */
  if (gpu_is_init) {
    DRW_gpu_context_enable_ex(false);
    ui::exit();
    GPU_shader_cache_dir_clear_old();
    BKE_image_free_gpu_fallback();
    GPU_exit();
    DRW_gpu_context_disable_ex(false);
    DRW_gpu_context_destroy();
  }
  else {
    ui::exit();
  }

  BKE_blender_userdef_data_free(&U, false);

  RNA_exit(); /* Should be after #BPY_python_end so struct python slots are cleared. */

  wm_ghost_exit();

  if (C) {
    CTX_free(C);
  }

  BLI_threadapi_exit();
  BLI_task_scheduler_exit();

  /* No need to call this early, rather do it late so that other
   * pieces of Blender using sound may exit cleanly, see also #50676. */
  BKE_sound_exit_once();

  BKE_appdir_exit();

  BKE_blender_atexit();

  wm_autosave_delete();

  BKE_tempdir_session_purge();

  /* Logging cannot be called after exiting (#CLOG_INFO, #CLOG_WARN etc will crash).
   * So postpone exiting until other sub-systems that may use logging have shut down. */
  CLG_exit();
}

void WM_exit(bContext *C, const int exit_code)
{
  const bool do_user_exit_actions = G.background ? false : (exit_code == EXIT_SUCCESS);
  WM_exit_ex(C, true, do_user_exit_actions);

  if (!CLG_quiet_get()) {
    printf("\nBlender quit\n");
  }

  exit(exit_code);
}

void WM_exit_with_update_grant(bContext *C,
                               const int descriptor,
                               const char *frame,
                               const int size)
{
  BLI_assert(!G.background && descriptor >= 0 && size > 0 && size <= 96);
  /* Commit is now irrevocable. EXIT_PRE, quit-file writes, Python atexit and all
   * other shutdown callbacks finish BEFORE any install authorization escapes.
   * The channel and immutable frame are native-owned, not Python FileIO objects. */
  WM_exit_ex(C, true, true);
  /* A channel that is no longer open delivers nothing: the receiver then authorizes nothing. */
  const bool channel_open = BLI_file_descriptor_is_open(descriptor);
  int sent = 0;
  while (channel_open && sent < size) {
#ifdef _WIN32
    const int count = _write(descriptor, frame + sent, unsigned(size - sent));
#else
    const int count = int(::write(descriptor, frame + sent, size_t(size - sent)));
#endif
    if (count <= 0) {
      break;  /* Nonblocking channel: no unbounded retry. Receiver rejects incomplete frames. */
    }
    sent += count;  /* Every successful iteration consumes bytes: at most 96 iterations. */
  }
  if (channel_open) {
#ifdef _WIN32
    _close(descriptor);
#else
    ::close(descriptor);
#endif
  }
  if (sent != size) {
    fputs("Angelo update: authorization was not delivered; no installation is authorized\n", stderr);
  }
  /* Never return to ordinary UI with a complete or uncertain published frame.
   * Process exit also closes any descriptor whose final close could not complete. */
  exit(EXIT_SUCCESS);
}

void WM_script_tag_reload()
{
  ui::interface_tag_script_reload();

  /* Any operators referenced by gizmos may now be a dangling pointer.
   *
   * While it is possible to inspect the gizmos it's simpler to re-create them,
   * especially for script reloading - where we can accept slower logic
   * for the sake of simplicity, see #126852. */
  WM_gizmoconfig_update_tag_reinit_all();
}

}  // namespace blender
