/* SPDX-FileCopyrightText: 2001-2002 NaN Holding BV. All rights reserved.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup wm
 *
 * User level access for blend file read/write, file-history and user-preferences
 * (including relevant operators).
 */

/* Placed up here because of crappy WINSOCK stuff. */
#include <algorithm>
#include <cerrno>
#include <cstddef>
#include <cstring>
#include <limits>
#include <memory>
#include <optional>
#include <string_view>
#include <utility>
#include <vector>
#include <climits>
#ifndef WIN32
#  include <sys/stat.h>
#  include <unistd.h>
#else
#  include <io.h>
#endif
#include <fcntl.h> /* For open flags (#O_BINARY, #O_RDONLY). */

#ifdef WIN32
/* Need to include windows.h so _WIN32_IE is defined. */
#  include <windows.h>
#  ifndef _WIN32_IE
/* Minimal requirements for SHGetSpecialFolderPath on MINGW MSVC has this defined already. */
#    define _WIN32_IE 0x0400
#  endif
/* For #SHGetSpecialFolderPath, has to be done before `BLI_winstuff.hh`
 * because 'near' is disabled through `BLI_windstuff.h`. */
#  include "BLI_winstuff.hh"
#  include "utfconv.hh"
#  include <shlobj.h>
#endif

#ifdef __APPLE__
#  include <malloc/malloc.h>
#endif
#include <fmt/format.h>

#include "MEM_CacheLimiterC-Api.h"
#include "MEM_guardedalloc.h"

#include "BLI_fileops.hh"
#include "BLI_fileops_types.hh"
#include "BLI_filereader.hh"
#include "BLI_hash_xxh3.hh"
#include "BLI_linklist.hh"
#include "BLI_listbase.hh"
#include "BLI_math_base_c.hh"
#include "BLI_math_time.hh"
#include "BLI_memory_cache.hh"
#include "BLI_map.hh"
#include "BLI_path_utils.hh"
#include "BLI_set.hh"
#include "BLI_string.hh"
#include "BLI_string_utf8.hh"
#include "BLI_system.hh"
#include "BLI_threads.hh"
#include "BLI_time.hh"
#include "BLI_timer.hh"
#include "BLI_utildefines.hh"
#include BLI_SYSTEM_PID_H

#include "BLO_core_blend_header.hh"
#include "BLO_core_file_reader.hh"
#include "BLO_readfile.hh"

#include "BLT_date_string.hh"
#include "BLT_lang.hh"
#include "BLT_translation.hh"

#include "BLF_api.hh"

#include "DNA_scene_types.h"
#include "DNA_screen_types.h"
#include "DNA_sequence_types.h"
#include "DNA_space_types.h"
#include "DNA_userdef_types.h"
#include "DNA_windowmanager_types.h"
#include "DNA_workspace_types.h"

#include "AS_asset_library.hh"

#ifndef WITH_CYCLES
#  include "BKE_addon.h"
#endif
#include "BKE_angelo_document_replacement.hh"
#include "BKE_angelo_document_resume.hh"
#include "BKE_appdir.hh"
#include "BKE_bpath.hh"
#include "BKE_customdata.hh"
#include "BKE_mesh.hh"
#include "BKE_mesh_runtime.hh"
#include "BKE_object.hh"
#include "BKE_modifier.hh"
#include "BKE_paint_bvh.hh"
#include "BKE_sculpt_undo.hh"
#include "BKE_subdiv_ccg.hh"
#include "BKE_object_types.hh"
#include "BKE_paint.hh"
#include "BKE_autoexec.hh"
#include "BKE_blender.hh"
#include "BKE_blender_project.hh"
#include "BKE_blender_version.h"
#include "BKE_blendfile.hh"
#include "BKE_callbacks.hh"
#include "BKE_context.hh"
#include "BKE_global.hh"
#include "BKE_headless_guard.hh"
#include "BKE_idprop.hh"
#include "BKE_layer.hh"
#include "BKE_lib_id.hh"
#include "BKE_lib_override.hh"
#include "BKE_lib_remap.hh"
#include "BKE_library.hh"
#include "BKE_main.hh"
#include "BKE_main_namemap.hh"
#include "BKE_node.hh"
#include "BKE_node_legacy_types.hh"
#include "BKE_node_tree_update.hh"
#include "BKE_packedFile.hh"
#include "BKE_report.hh"
#include "BKE_scene.hh"
#include "BKE_screen.hh"
#include "BKE_sound.hh"
#include "BKE_undo_system.hh"
#include "BKE_workspace.hh"

#include "BLO_writefile.hh"
#include "../../blenloader/intern/checkpoint_write_context.hh"
#include "../../editors/sculpt_paint/mesh/sculpt_main_undo_snapshot_access.hh"
#include "ED_sculpt.hh"
#include "DNA_camera_types.h"
#include "DNA_key_types.h"
#include "DNA_layer_types.h"
#include "DNA_light_types.h"
#include "DNA_linestyle_types.h"
#include "DNA_material_types.h"
#include "DNA_mesh_types.h"
#include "DNA_meshdata_types.h"
#include "DNA_modifier_types.h"
#include "DNA_node_types.h"
#include "DNA_object_types.h"
#include "DNA_texture_types.h"
#include "DNA_world_types.h"
#include "DEG_depsgraph.hh"
#include "DEG_depsgraph_query.hh"
#include "bmesh.hh"
#include "intern/bmesh_log.hh"
#include "BLI_checkpoint_budget.hh"
#include "wm_checkpoint.hh"

#include "RNA_access.hh"
#include "RNA_define.hh"

#include "IMB_colormanagement.hh"
#include "IMB_imbuf.hh"
#include "IMB_imbuf_types.hh"
#include "IMB_metadata.hh"
#include "IMB_thumbs.hh"

#include "ED_asset.hh"
#include "ED_datafiles.h"
#include "ED_fileselect.hh"
#include "ED_image.hh"
#include "ED_outliner.hh"
#include "ED_render.hh"
#include "ED_screen.hh"
#include "ED_undo.hh"
#include "ED_util.hh"
#include "ED_view3d.hh"
#include "ED_view3d_offscreen.hh"

#include "NOD_composite.hh"

#include "GHOST_ISystemPaths.hh"
#include "GHOST_IWindow.hh"

#include "GPU_context.hh"

#include "SEQ_iterator.hh"
#include "SEQ_sequencer.hh"

#include "UI_interface.hh"
#include "UI_interface_layout.hh"
#include "UI_resources.hh"
#include "UI_view2d.hh"

/* Only to report a missing engine. */
#include "RE_engine.h"

#ifdef WITH_PYTHON
#  include "BPY_extern.hh"
#  include "BPY_extern_python.hh"
#  include "BPY_extern_run.hh"
#  include "intern/bpy_angelo_guard_confine.hh"
#endif

#include "DEG_depsgraph.hh"

#include "WM_angelo_gpu_startup.hh"
#include "WM_api.hh"
#include "WM_keymap.hh"
#include "WM_message.hh"
#include "WM_toolsystem.hh"
#include "WM_types.hh"

#include "wm.hh"
#include "wm_angelo_file_identity.hh"
#include "wm_event_system.hh"
#include "wm_files.hh"
#include "wm_window.hh"

#include "CLG_log.h"

namespace blender {

static RecentFile *wm_file_history_find(const char *filepath);
static void wm_history_file_free(RecentFile *recent);
static void wm_history_files_free();
static void wm_history_file_update();
static void wm_history_file_write();

static void wm_test_autorun_revert_action_exec(bContext *C);

static CLG_LogRef LOG = {"blend"};

/**
 * Fast-path for down-scaling byte buffers.
 *
 * NOTE(@ideasman42) Support alternate logic for scaling byte buffers for
 * thumbnails which doesn't use the higher quality box-filtered floating point math.
 * This may be removed if similar performance can be achieved from other scale methods,
 * especially in debug mode - which could cause file saving to be unreasonably slow
 * (taking seconds just down-scaling the thumbnail).
 */
#define USE_THUMBNAIL_FAST_DOWNSCALE

/* -------------------------------------------------------------------- */
/** \name Misc Utility Functions
 * \{ */

void WM_file_tag_modified()
{
  wmWindowManager *wm = G_MAIN->wm.first();
  if (wm->file_saved) {
    wm->file_saved = 0;
    /* Notifier that data changed, for save-over warning or header. */
    WM_main_add_notifier(NC_WM | ND_DATACHANGED, nullptr);
  }
}

bool wm_file_or_session_data_has_unsaved_changes(const Main *bmain, const wmWindowManager *wm)
{
  return !wm->file_saved || ED_image_should_save_modified(bmain) ||
         AS_asset_library_has_any_unsaved_catalogs();
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Window Matching for File Reading
 * \{ */

/**
 * To be able to read files without windows closing, opening, moving
 * we try to prepare for worst case:
 * - active window gets active screen from file
 * - restoring the screens from non-active windows
 * Best case is all screens match, in that case they get assigned to proper window.
 */

/**
 * Clear several WM/UI runtime data that would make later complex WM handling impossible.
 *
 * Return data should be cleared by #wm_file_read_setup_wm_finalize.
 */
static BlendFileReadWMSetupData *wm_file_read_setup_wm_init(bContext *C,
                                                            Main *bmain,
                                                            const bool is_read_homefile,
                                                            FunctionRef<bool()> *checkpoint_live = nullptr,
                                                            FunctionRef<bool()> *checkpoint_source = nullptr)
{
  BLI_assert(BLI_listbase_count_at_most(&bmain->wm, 2) <= 1);
  wmWindowManager *wm = bmain->wm.first();
  BlendFileReadWMSetupData *wm_setup_data = MEM_new_zeroed<BlendFileReadWMSetupData>(__func__);
  wm_setup_data->is_read_homefile = is_read_homefile;
  /* This info is not always known yet when this function is called. */
  wm_setup_data->is_factory_startup = false;

  if (wm == nullptr) {
    return wm_setup_data;
  }

  /* First wrap up running stuff.
   *
   * Code copied from `wm_init_exit.cc`. */
  WM_jobs_kill_all(wm);

  wmWindow *active_win = CTX_wm_window(C);
  auto close_window = [&](wmWindow &win) {
    CTX_wm_window_set(C, &win);
    WM_event_remove_handlers(C, &win.runtime->handlers);
    if (checkpoint_live && (!(*checkpoint_live)() || BLI_findindex(&wm->windows, &win) < 0)) { return false; }
    WM_event_remove_handlers(C, &win.runtime->modalhandlers);
    if (checkpoint_live && (!(*checkpoint_live)() || BLI_findindex(&wm->windows, &win) < 0)) { return false; }
    ED_screen_exit(C, &win, WM_window_get_active_screen(&win));
    return !checkpoint_live || (*checkpoint_live)();
  };
  if (checkpoint_live) {
    Vector<wmWindow *> windows;
    for (wmWindow &win : wm->windows) { windows.append(&win); }
    for (wmWindow *win : windows) {
      if (!(*checkpoint_live)() || BLI_findindex(&wm->windows, win) < 0 || !close_window(*win)) {
        MEM_delete(wm_setup_data);
        return nullptr;
      }
    }
  }
  else {
    for (wmWindow &win : wm->windows) { close_window(win); }
  }
  /* Reset active window. */
  CTX_wm_window_set(C, checkpoint_live && BLI_findindex(&wm->windows, active_win) < 0 ?
                         wm->windows.first() : active_win);

  /* Modal removal may have freed this popup. Clear it before validation or screen repair can
   * call ordinary UI code, just as on the successful file-read path. */
  CTX_wm_region_popup_set(C, nullptr);

  /* A protected refusal keeps this Main. Its screens were exited above, so make their runtime
   * usable again without restoring stale source data over actual cancellation callback edits.
   * Keep the existing message bus alive throughout validation and this repair. */
  if (checkpoint_source && !(*checkpoint_source)()) {
    if ((*checkpoint_live)()) {
      Vector<wmWindow *> windows;
      for (wmWindow &win : wm->windows) { windows.append(&win); }
      for (wmWindow *win : windows) {
        if (!(*checkpoint_live)() || BLI_findindex(&wm->windows, win) < 0) { break; }
        CTX_wm_window_set(C, win);
        ED_screen_refresh(C, wm, win);
      }
      if ((*checkpoint_live)()) {
        CTX_wm_window_set(C, BLI_findindex(&wm->windows, active_win) >= 0 ? active_win :
                              wm->windows.first());
      }
    }
    MEM_delete(wm_setup_data);
    return nullptr;
  }

  /* NOTE(@ideasman42): Clear the message bus so it's always cleared on file load.
   * Otherwise it's cleared when "Load UI" is set (see #USER_FILENOUI and #wm_close_and_free).
   * However it's _not_ cleared when the UI is kept. This complicates use from add-ons
   * which can re-register subscribers on file-load. To support this use case,
   * it's best to have predictable behavior - always clear. */
  if (wm->runtime->message_bus != nullptr) {
    WM_msgbus_destroy(wm->runtime->message_bus);
    wm->runtime->message_bus = nullptr;
  }

  /* Ordinary exit unconditionally nulls the stack even if guarded destruction was refused.
   * Keep the exact stack association for the private protected initial-Undo publisher. */
  ED_editors_exit(bmain, checkpoint_live == nullptr);

  /* Asset loading is done by the UI/editors and they keep pointers into it. So make sure to clear
   * it after UI/editors. */
  ed::asset::list::storage_exit();
  AS_asset_libraries_exit();

  /* NOTE: `wm_setup_data->old_wm` cannot be set here, as this pointer may be swapped with the
   * newly read one in `setup_app_data` process (See #swap_wm_data_for_blendfile). */

  return wm_setup_data;
}

static void wm_file_read_setup_wm_substitute_old_window(wmWindowManager *oldwm,
                                                        wmWindowManager *wm,
                                                        wmWindow *oldwin,
                                                        wmWindow *win)
{
  win->runtime->ghostwin = oldwin->runtime->ghostwin;
  win->runtime->gpuctx = oldwin->runtime->gpuctx;
  win->active = oldwin->active;
  if (win->active) {
    wm->runtime->winactive = win;
  }
  if (oldwm->runtime->windrawable == oldwin) {
    oldwm->runtime->windrawable = nullptr;
    wm->runtime->windrawable = win;
  }

  /* File loading in background mode still calls this. */
  if (!G.background) {
    /* Pointer back. */
    GHOST_IWindow *ghost_window = static_cast<GHOST_IWindow *>(win->runtime->ghostwin);
    ghost_window->setUserData(win);
  }

  oldwin->runtime->ghostwin = nullptr;
  oldwin->runtime->gpuctx = nullptr;

  win->runtime->eventstate = oldwin->runtime->eventstate;
  win->runtime->event_last_handled = oldwin->runtime->event_last_handled;
  oldwin->runtime->eventstate = nullptr;
  oldwin->runtime->event_last_handled = nullptr;

  /* Ensure proper screen re-scaling. */
  win->sizex = oldwin->sizex;
  win->sizey = oldwin->sizey;
  win->posx = oldwin->posx;
  win->posy = oldwin->posy;
}

/**
 * Support loading older files without multiple windows (pre 2.5),
 * in this case the #bScreen from the users file should be used but the current
 * windows (from `current_wm_list` are kept).
 *
 * As the original file did not have multiple windows, duplicate the layout into each window.
 * An alternative solution could also be to close all windows except the first however this is
 * enough of a corner case that it's the current behavior is acceptable.
 */
static void wm_file_read_setup_wm_keep_old(const bContext *C,
                                           Main *bmain,
                                           BlendFileReadWMSetupData *wm_setup_data,
                                           wmWindowManager *wm,
                                           const bool load_ui)
{
  /* This data is not needed here, besides detecting that old WM has been kept (in caller code).
   * Since `old_wm` is kept, do not free it, just clear the pointer as clean-up. */
  wm_setup_data->old_wm = nullptr;

  if (!load_ui) {
    /* When loading without UI (i.e. keeping existing UI), no matching needed.
     *
     * The other UI data (workspaces, layouts, screens) has also been re-used from old Main, and
     * newly read one from file has already been discarded in #setup_app_data. */
    return;
  }

  /* Old WM is being reused, but other UI data (workspaces, layouts, screens) comes from the new
   * file, so the WM needs to be updated to use these. */
  bScreen *screen = CTX_wm_screen(C);
  if (screen != nullptr) {
    for (wmWindow &win : wm->windows) {
      WorkSpace *workspace;

      WorkSpaceLayout *layout_ref = BKE_workspace_layout_find_global(bmain, screen, &workspace);
      BKE_workspace_active_set(win.workspace_hook, workspace);
      win.scene = CTX_data_scene(C);

      /* All windows get active screen from file. */
      if (screen->winid == 0) {
        WM_window_set_active_screen(&win, workspace, screen);
      }
      else {
#if 0
        /* NOTE(@ideasman42): The screen referenced from the window has been freed,
         * see: #107525. */
        WorkSpaceLayout *layout_ref = WM_window_get_active_layout(win);
#endif
        WorkSpaceLayout *layout_new = ED_workspace_layout_duplicate(
            bmain, workspace, layout_ref, &win);

        WM_window_set_active_layout(&win, workspace, layout_new);
      }

      bScreen *win_screen = WM_window_get_active_screen(&win);
      win_screen->winid = win.winid;
    }
  }
}

static void wm_file_read_setup_wm_use_new(bContext *C,
                                          Main * /*bmain*/,
                                          BlendFileReadWMSetupData *wm_setup_data,
                                          wmWindowManager *wm)
{
  wmWindowManager *old_wm = wm_setup_data->old_wm;

  wm->op_undo_depth = old_wm->op_undo_depth;

  /* Move existing key configurations into the new WM. */
  wm->runtime->keyconfigs = old_wm->runtime->keyconfigs;
  wm->runtime->addonconf = old_wm->runtime->addonconf;
  wm->runtime->defaultconf = old_wm->runtime->defaultconf;
  wm->runtime->userconf = old_wm->runtime->userconf;

  old_wm->runtime->keyconfigs.clear_no_delete();
  old_wm->runtime->addonconf = nullptr;
  old_wm->runtime->defaultconf = nullptr;
  old_wm->runtime->userconf = nullptr;

  /* Ensure new keymaps are made, and space types are set. */
  wm->init_flag = eWM_InitFlag{};
  wm->runtime->winactive = nullptr;

  /* Clearing drawable of old WM before deleting any context to avoid clearing the wrong wm. */
  wm_window_clear_drawable(old_wm);

  bool has_match = false;
  for (wmWindow &win : wm->windows) {
    for (wmWindow &old_win : old_wm->windows) {
      if (old_win.winid == win.winid) {
        has_match = true;

        wm_file_read_setup_wm_substitute_old_window(old_wm, wm, &old_win, &win);
      }
    }
  }
  /* Ensure that at least one window is kept open so we don't lose the context, see #42303. */
  if (!has_match) {
    wm_file_read_setup_wm_substitute_old_window(
        old_wm, wm, old_wm->windows.first(), wm->windows.first());
  }

  wm_setup_data->old_wm = nullptr;
  wm_close_and_free(C, old_wm);
  /* Don't handle user counts as this is only ever called once #G_MAIN has already been freed via
   * #BKE_main_free so any access to ID's referenced by the window-manager (from ID properties)
   * will crash. See: #100703. */
  BKE_libblock_free_data(&old_wm->id, false);
  BKE_libblock_free_data_py(&old_wm->id);
  MEM_delete(old_wm);

  wmWindow *win = wm->runtime->winactive ? wm->runtime->winactive : wm->windows.first();
  wm_window_make_drawable(wm, win);
}

/**
 * Finalize setting up the WM for the newly read file, transferring GHOST windows from the old WM
 * if needed, updating other UI data, etc. And free the old WM if any.
 *
 * Counterpart of #wm_file_read_setup_wm_init.
 */
static void wm_file_read_setup_wm_finalize(bContext *C,
                                           Main *bmain,
                                           BlendFileReadWMSetupData *wm_setup_data)
{
  /* Jobs were drained before installing this Main. Retire old watches even if a Python
   * cleanup could not reach its native teardown. A failed read keeps its original Main. */
  bke::id::bake_after_main_replacement(*bmain);
  BLI_assert(BLI_listbase_count_at_most(&bmain->wm, 2) <= 1);
  BLI_assert(wm_setup_data != nullptr);
  wmWindowManager *wm = bmain->wm.first();

  /* If reading factory startup file, and there was no previous WM, clear the size of the windows
   * in newly read WM so that they get resized to occupy the whole available space on current
   * monitor.
   */
  if (wm_setup_data->is_read_homefile && wm_setup_data->is_factory_startup &&
      wm_setup_data->old_wm == nullptr)
  {
    wm_clear_default_size(C);
  }

  if (wm == nullptr) {
    /* Add a default WM in case none exists in newly read main (should only happen when opening
     * an old pre-2.5 .blend file at startup). */
    wm_add_default(bmain, C);
  }
  else if (wm_setup_data->old_wm != nullptr) {
    if (wm_setup_data->old_wm == wm) {
      /* Old WM was kept, update it with new workspaces/layouts/screens read from file.
       *
       * Happens when not loading UI, or when the newly read file has no WM (pre-2.5 files). */
      wm_file_read_setup_wm_keep_old(
          C, bmain, wm_setup_data, wm, (G.fileflags & G_FILE_NO_UI) == 0);
    }
    else {
      /* Using new WM from read file, try to keep current GHOST windows, transfer keymaps, etc.,
       * from old WM.
       *
       * Also takes care of clearing old WM data (temporarily stored in `wm_setup_data->old_wm`).
       */
      wm_file_read_setup_wm_use_new(C, bmain, wm_setup_data, wm);
    }
  }
  /* Else just using the new WM read from file, nothing to do. */
  BLI_assert(wm_setup_data->old_wm == nullptr);
  MEM_delete(wm_setup_data);

  /* UI Updates. */
  /* Flag local View3D's to check and exit if they are empty. */
  for (bScreen &screen : bmain->screens) {
    for (ScrArea &area : screen.areabase) {
      for (SpaceLink &sl : area.spacedata) {
        if (sl.spacetype == SPACE_VIEW3D) {
          View3D *v3d = reinterpret_cast<View3D *>(&sl);
          if (v3d->localvd) {
            v3d->localvd->runtime.flag |= V3D_RUNTIME_LOCAL_MAYBE_EMPTY;
          }
        }
      }
    }
  }
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Preferences Initialization & Versioning
 * \{ */

static void wm_gpu_backend_override_from_userdef()
{
  /* Angelo: a Vulkan start that died before its first frame is not tried again; this may set
   * the preference to OpenGL (`wm_angelo_gpu_startup.cc`). */
  WM_angelo_gpu_startup_preferences_read(GPU_backend_type_selection_is_overridden());

  /* Check if GPU backend is already set from the command line arguments. The command line
   * arguments have higher priority than user preferences. */
  if (GPU_backend_type_selection_is_overridden()) {
    return;
  }

  GPU_backend_type_selection_set_override(GPUBackendType(U.gpu_backend));
}

/**
 * In case #UserDef was read, re-initialize values that depend on it.
 */
static void wm_init_userdef(Main *bmain)
{
  /* Not versioning, just avoid errors. */
#ifndef WITH_CYCLES
  BKE_addon_remove_safe(&U.addons, "cycles");
#endif

  ui::init_userdef();

  /* Needed so loading a file from the command line respects user-pref #26156. */
  SET_FLAG_FROM_TEST(G.fileflags, U.flag & USER_FILENOUI, G_FILE_NO_UI);

  SET_FLAG_FROM_TEST(G.f,
                     G.autoexec_override.value_or((U.flag & USER_SCRIPT_AUTOEXEC_DISABLE) == 0),
                     G_FLAG_SCRIPT_AUTOEXEC);

  /* Only reset "offline mode" if they weren't passes via command line arguments. */
  if ((G.f & G_FLAG_INTERNET_OVERRIDE_PREF_ANY) == 0) {
    SET_FLAG_FROM_TEST(G.f, U.flag & USER_INTERNET_ALLOW, G_FLAG_INTERNET_ALLOW);
  }

  if (G.background) {
    bke::headless_guard_apply_preferences();
  }
  const int64_t cache_limit = int64_t(U.memcachelimit) * 1024 * 1024;
  MEM_CacheLimiter_set_maximum(cache_limit);
  memory_cache::set_approximate_size_limit(cache_limit);

  BKE_sound_init(bmain);

  /* Update the temporary directory from the preferences or fall back to the system default. */
  BKE_tempdir_init(U.tempdir);

  /* Update input device preference. */
  WM_init_input_devices();

#ifdef WITH_GHOST_CSD
  WM_window_csd_params_update();
#endif

  BLO_sanitize_experimental_features_userpref_blend(&U);

  wm_gpu_backend_override_from_userdef();
}

/* Return codes. */
#define BKE_READ_EXOTIC_FAIL_PATH -3   /* File format is not supported. */
#define BKE_READ_EXOTIC_FAIL_FORMAT -2 /* File format is not supported. */
#define BKE_READ_EXOTIC_FAIL_OPEN -1   /* Can't open the file. */
/* Angelo: not the file the load must read (#WM_file_read's `angelo_expected`). */
#define WM_READ_EXOTIC_NOT_CHECKED -100
#define BKE_READ_EXOTIC_OK_BLEND 0     /* `.blend` file. */
#if 0
#  define BKE_READ_EXOTIC_OK_OTHER 1 /* Other supported formats. */
#endif

/** \} */

/* -------------------------------------------------------------------- */
/** \name Read Exotic File Formats
 *
 * Currently only supports `.blend` files,
 * we could support registering other file formats and their loaders.
 * \{ */

/** Angelo: one decimal field of at most 64 bits (digits only, no sign or space), or nothing. */
static std::optional<uint64_t> wm_angelo_parse_u64(std::string_view text)
{
  if (text.empty() || text.size() > 20) {
    return std::nullopt;
  }
  uint64_t value = 0;
  for (const char c : text) {
    if (c < '0' || c > '9') {
      return std::nullopt;
    }
    const uint64_t digit = uint64_t(c - '0');
    if (value > (UINT64_MAX - digit) / 10) {
      return std::nullopt;
    }
    value = value * 10 + digit;
  }
  return value;
}

/** Angelo: "device:low:high" (#FileIdentity's device and file ID, decimal), as the engine link writes it for
 * the open operator's `angelo_expect_identity`; nothing when malformed in any way. */
static std::optional<FileIdentity> wm_angelo_parse_identity(std::string_view text)
{
  const size_t first = text.find(':');
  const size_t second = first == std::string_view::npos ? first : text.find(':', first + 1);
  if (second == std::string_view::npos || text.find(':', second + 1) != std::string_view::npos) {
    return std::nullopt;
  }
  const std::optional<uint64_t> device = wm_angelo_parse_u64(text.substr(0, first));
  const std::optional<uint64_t> low = wm_angelo_parse_u64(text.substr(first + 1, second - first - 1));
  const std::optional<uint64_t> high = wm_angelo_parse_u64(text.substr(second + 1));
  if (!device || !low || !high) {
    return std::nullopt;
  }
  FileIdentity identity;
  identity.device = *device;
  identity.index_low = *low;
  identity.index_high = *high;
  return identity;
}

/** Angelo: `file` is the one `expected` names (a zero file ID is none: Windows' "unknown"). */
static bool wm_angelo_is_expected(const int file, const FileIdentity &expected)
{
  FileIdentity opened;
  return (expected.index_low != 0 || expected.index_high != 0) &&
         BLI_file_identity_descriptor(file, &opened) &&
         (opened.index_low != 0 || opened.index_high != 0) &&
         BLI_file_identity_same_file(opened, expected);
}

/* Intended to check for non-blender formats but for now it only reads blends. */
static int wm_read_exotic(const char *filepath, const FileIdentity *expected = nullptr)
{
  /* Make sure we're not trying to read a directory. */

  int filepath_len = strlen(filepath);
  if (filepath_len > 0 && ELEM(filepath[filepath_len - 1], '/', '\\')) {
    return BKE_READ_EXOTIC_FAIL_PATH;
  }

  /* Open the file. */
  const int filedes = BLI_open(filepath, O_BINARY | O_RDONLY, 0);
  if (filedes == -1) {
    return BKE_READ_EXOTIC_FAIL_OPEN;
  }
  if (expected != nullptr && !wm_angelo_is_expected(filedes, *expected)) {
    close(filedes); /* Before any byte of another file is read. */
    return WM_READ_EXOTIC_NOT_CHECKED;
  }
  FileReader *file = BLO_file_reader_uncompressed_from_descriptor(filedes);
  if (!file) {
    return BKE_READ_EXOTIC_FAIL_FORMAT;
  }
  BLI_SCOPED_DEFER([&]() { file->close(file); });
  const BlenderHeaderVariant header_variant = BLO_readfile_blender_header_decode(file);
  if (std::holds_alternative<BlenderHeader>(header_variant)) {
    return BKE_READ_EXOTIC_OK_BLEND;
  }
  return BKE_READ_EXOTIC_FAIL_FORMAT;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Read Blend-File Shared Utilities
 * \{ */

void WM_file_autoexec_init(const char *filepath)
{
  if (G.autoexec_override.has_value()) {
    return;
  }
  if (G.f & G_FLAG_SCRIPT_AUTOEXEC) {
    /* Recovering a session that was never saved has no path to check. */
    if ((filepath[0] != '\0') && BKE_autoexec_match(filepath, false, true)) {
      G.f &= ~G_FLAG_SCRIPT_AUTOEXEC;
    }
  }
}

void wm_file_read_report(Main *bmain, wmWindow *win)
{
  wmWindowManager *wm = bmain->wm.first();
  ReportList *reports = &wm->runtime->reports;
  bool found = false;
  for (Scene &scene : bmain->scenes) {
    if (scene.r.engine[0] &&
        BLI_findstring(&R_engines, scene.r.engine, offsetof(RenderEngineType, idname)) == nullptr)
    {
      BKE_reportf(reports,
                  RPT_ERROR,
                  "Engine '%s' not available for scene '%s' (an add-on may need to be installed "
                  "or enabled)",
                  scene.r.engine,
                  scene.id.name + 2);
      found = true;
    }
  }

  if (found) {
    if (!G.background) {
      WM_report_banner_show(wm, win);
    }
  }
}

/**
 * Logic shared between #WM_file_read & #wm_homefile_read,
 * call before loading a file.
 * \note In the case of #WM_file_read the file may fail to load.
 * Change here shouldn't cause user-visible changes in that case.
 */
/** Angelo: the path of a restored document whose first save over it is not yet confirmed (empty:
 * none; #WM_angelo_adopt_restored_document). Cleared only by a successful read that replaces the
 * document's data (#wm_file_read_post) and by a save that makes a file the document. */
static std::string wm_angelo_restored_unconfirmed;

static void wm_file_read_pre(bool use_data, bool /*use_userdef*/)
{
  if (use_data) {
    BLI_timer_on_file_load();
  }

  /* Always do this as both startup and preferences may have loaded in many font's
   * at a different zoom level to the file being loaded. */
  ui::view2d_zoom_cache_reset();
}

/**
 * Parameters for #wm_file_read_post, also used for deferred initialization.
 */
struct wmFileReadPost_Params {
  uint use_data : 1;
  uint use_userdef : 1;

  uint is_startup_file : 1;
  uint is_factory_startup : 1;
  uint reset_app_template : 1;

  /* Used by #wm_homefile_read_post. */
  uint success : 1;
  uint is_alloc : 1;
  uint is_first_time : 1;
  FunctionRef<bool(Main &, CheckpointCaptureOwner *)> *checkpoint_install = nullptr;
  FunctionRef<bool(Main &)> *checkpoint_validate = nullptr;
  bool *checkpoint_installed = nullptr;
  CheckpointCaptureOwner *checkpoint_owner = nullptr;
  Main *checkpoint_main = nullptr;
  wmWindowManager *checkpoint_wm = nullptr;
};

/**
 * Angelo: a background process that applies native commits (the headless MCP child, parallel-agent
 * workers) keeps its document as a window does. Otherwise background Blender skips a window's
 * bookkeeping: each load frees the Undo stack (#ED_editors_exit) and #wm_file_read_post builds one
 * only for a window, so every native commit there refused (#ED_angelo_undo_begin needs an active
 * step); and the saved state is reset only by the ND_FILEREAD/ND_FILESAVE notifiers, which only a
 * window's event loop handles, so once modified a document read as unsaved after every later save
 * and load.
 */
static bool wm_angelo_background_document = false;

/**
 * What handling ND_FILEREAD/ND_FILESAVE sets in a window (#wm_event_do_notifiers). Set at once
 * here, where a window sets it on its next event loop: an edit made between a load and that loop
 * reads as unsaved here, where a window would wipe it.
 */
static void wm_angelo_background_saved_state(wmWindowManager *wm, const bool saved)
{
  if (G.background && wm_angelo_background_document && wm != nullptr) {
    wm->file_saved = saved;
  }
}

bool WM_angelo_background_document_saved(bContext *C)
{
  wmWindowManager *wm = CTX_wm_manager(C);
  if (!G.background || !wm_angelo_background_document || wm == nullptr) {
    return false;
  }
  wm_angelo_background_saved_state(wm, true);
  return true;
}

/** The loaded document's own history, its first step "Original", as a window's load starts it. */
static void wm_file_undo_stack_start(bContext *C, wmWindowManager *wm, Main *bmain)
{
  if (wm->runtime->undo_stack == nullptr) {
    wm->runtime->undo_stack = BKE_undosys_stack_create();
  }
  else {
    BKE_undosys_stack_clear(wm->runtime->undo_stack);
  }
  BKE_undosys_stack_init_from_main(wm->runtime->undo_stack, bmain);
  BKE_undosys_stack_init_from_context(wm->runtime->undo_stack, C);
}

bool WM_angelo_background_document_keep(bContext *C)
{
  wm_angelo_background_document = true;
  wmWindowManager *wm = CTX_wm_manager(C);
  Main *bmain = CTX_data_main(C);
  if (wm == nullptr || bmain == nullptr) {
    return false;
  }
  if (wm->runtime->undo_stack == nullptr) {
    /* The document open now (before its first load, the startup file) has no history yet. A
     * window's document always has one, so this never replaces a window's history. */
    wm_file_undo_stack_start(C, wm, bmain);
  }
  return wm->runtime->undo_stack != nullptr && wm->runtime->undo_stack->step_active != nullptr;
}

/* -------------------------------------------------------------------- */
/** \name Angelo: the document after a Restore
 *
 * A Restore opens a private working copy of a snapshot
 * (`<state>/checkpoints/<session>/recoveries/recovered-<id>.blend`), never the person's file, so
 * nothing overwrites that file until they save. The working copy is never the document a person
 * sees or saves: #WM_angelo_adopt_restored_document gives the restored document the path of the
 * document open at the Restore, and until the person confirms a Save over that file, nothing
 * writes it (doc/angelo/checkpoint_policy.rst, "The document after a Restore").
 * \{ */

/** Angelo's state folder, set by the add-on (#WM_angelo_state_root_set). Empty: no working copy. */
static std::string wm_angelo_state_root;
/** Set only while the Save of a dialog that names the file runs (the close-file dialog, the
 * forward-compatibility overwrite dialog): choosing Save there is the person's decision. */
static bool wm_angelo_dialog_save = false;
/** `op->customdata` of a Save the person confirmed in the question's popup; a script's operator
 * never carries it. */
static char wm_angelo_confirmed_save;
/** Angelo: Save's questions (the overwrite popup, the restored scene's confirmation) numbered as
 * they are asked, each bound to its own popup or operator, and the number an approved Save answers
 * while its own successful working write notifies handlers (0 otherwise). Save Version finishes
 * from the exact saved state before `save_post` runs, never after another window's or a nested
 * save (`helpers_save_continue.py`). */
struct AngeloRestoredQuestion {
  int question = 0;
  uint64_t document_gen = 0;
  std::string filepath;
};
static uint64_t wm_angelo_document_gen = 1;
static int wm_angelo_save_question = 0;
static int wm_angelo_dialog_answer = 0;
static int wm_angelo_save_answer = 0;
static Map<const wmOperator *, AngeloRestoredQuestion> wm_angelo_restored_questions;
static Set<int> wm_angelo_open_questions;
static Vector<int> wm_angelo_in_flight_answers;
static int wm_angelo_write_depth = 0;
static WMAngeloPostWriteFn wm_angelo_post_write = nullptr;
struct AngeloActiveWrite {
  int fileflags = 0;
  BlendThumbnail *thumb = nullptr;
};
static const AngeloActiveWrite *wm_angelo_active_write = nullptr;

static std::string wm_angelo_canonical_path(const char *filepath)
{
  if (filepath == nullptr || filepath[0] == '\0') {
    return "";
  }
  char canonical[FILE_MAX];
  STRNCPY(canonical, filepath);
  BLI_path_canonicalize_native(canonical, sizeof(canonical));
  return std::string(canonical);
}

static bool wm_angelo_same_path(const std::string &first, const std::string &second)
{
  return !first.empty() && !second.empty() &&
         BLI_path_cmp_normalized(first.c_str(), second.c_str()) == 0;
}

static bool wm_angelo_question_matches_document(const Main *bmain,
                                                const uint64_t document_gen,
                                                const std::string &filepath)
{
  if (bmain == nullptr || document_gen != wm_angelo_document_gen) {
    return false;
  }
  return wm_angelo_same_path(wm_angelo_canonical_path(BKE_main_blendfile_path(bmain)), filepath);
}

static void wm_angelo_invalidate_save_popups(bContext *C);

int WM_angelo_save_question()
{
  return wm_angelo_save_question;
}

int WM_angelo_save_answer()
{
  return wm_angelo_save_answer;
}

bool WM_angelo_save_answer_in_flight(const int question)
{
  return question > 0 && wm_angelo_in_flight_answers.contains(question);
}

bool WM_angelo_save_question_open(const int question)
{
  return BLI_thread_is_main() && question > 0 && wm_angelo_open_questions.contains(question);
}

int WM_angelo_write_depth()
{
  return BLI_thread_is_main() ? wm_angelo_write_depth : 0;
}

void WM_angelo_post_write_set(WMAngeloPostWriteFn fn)
{
  wm_angelo_post_write = fn;
}

static bool wm_save_restore_admit(ReportList *reports);

bool WM_angelo_write_version_copy(const char *filepath, ReportList *reports)
{
  if (!BLI_thread_is_main() || filepath == nullptr || filepath[0] == '\0' ||
      !wm_save_restore_admit(reports))
  {
    return false;
  }
  Main *bmain = G_MAIN;
  if (bmain == nullptr) {
    return false;
  }
  const int fileflags = wm_angelo_active_write ? wm_angelo_active_write->fileflags : G.fileflags;
  BlendFileWriteParams params{};
  params.remap_mode = BLO_WRITE_PATH_REMAP_RELATIVE;
  params.use_save_versions = false;
  params.use_save_as_copy = true;
  params.use_durable = true;
  params.thumb = wm_angelo_active_write ? wm_angelo_active_write->thumb : bmain->blen_thumb;
  return BLO_write_file(bmain, filepath, fileflags, &params, reports);
}

void WM_angelo_state_root_set(const char *root)
{
  char normalized[FILE_MAX] = "";
  if (root && root[0] && strlen(root) < FILE_MAX) {
    STRNCPY(normalized, root);
    BLI_path_normalize(normalized);
    BLI_path_slash_rstrip(normalized);
  }
  wm_angelo_state_root = normalized;
}

bool WM_angelo_recovery_copy(const char *filepath)
{
  if (wm_angelo_state_root.empty() || filepath == nullptr || filepath[0] == '\0' ||
      strlen(filepath) >= FILE_MAX)
  {
    return false;
  }
  char path[FILE_MAX], checkpoints[FILE_MAX], directory[FILE_MAX];
  STRNCPY(path, filepath);
  BLI_path_normalize(path);
  BLI_path_join(checkpoints, sizeof(checkpoints), wm_angelo_state_root.c_str(), "checkpoints");
  BLI_path_split_dir_part(path, directory, sizeof(directory));
  BLI_path_slash_rstrip(directory);
  return BLI_path_contains(checkpoints, path) && STREQ(BLI_path_basename(directory), "recoveries") &&
         STRPREFIX(BLI_path_basename(path), "recovered-") &&
         BLI_path_extension_check(path, ".blend");
}

bool WM_angelo_restored_save_pending(const Main *bmain)
{
  return bmain != nullptr && !wm_angelo_restored_unconfirmed.empty() &&
         BLI_path_cmp(BKE_main_blendfile_path(bmain), wm_angelo_restored_unconfirmed.c_str()) == 0;
}

/** Whether `target` (absolute) is the restored document's file while its question is open, as the
 * file system decides (wm_angelo_file_identity.hh). Two existing files by identity: a symlinked
 * folder, a hard link, another case or Unicode form on a case- or normalization-insensitive volume,
 * `/tmp` and `/private/tmp`, a Windows short name or a mapped drive and its UNC path are the same
 * file. When either identity is unknown (a server reporting none), or the file does not exist yet,
 * by its folder's identity and a file-system name comparison; by the whole path's when the folder
 * is gone or unknown too. */
static bool wm_angelo_question_file(const char *target)
{
  const std::string &original = wm_angelo_restored_unconfirmed;
  if (original.empty() || target == nullptr || target[0] == '\0' || strlen(target) >= FILE_MAX) {
    return false;
  }
  const bool target_exists = BLI_exists(target) != 0;
  const bool original_exists = BLI_exists(original.c_str()) != 0;
  if (target_exists != original_exists) {
    return false; /* One exists and the other does not: two different files. */
  }
  if (target_exists) {
    const std::optional<WMAngeloFileIdentity> target_id = WM_angelo_file_identity(target);
    const std::optional<WMAngeloFileIdentity> original_id = WM_angelo_file_identity(original.c_str());
    if (target_id && original_id && target_id->kind == original_id->kind) {
      return *target_id == *original_id;
    }
  }
  char target_dir[FILE_MAX], original_dir[FILE_MAX];
  BLI_path_split_dir_part(target, target_dir, sizeof(target_dir));
  BLI_path_split_dir_part(original.c_str(), original_dir, sizeof(original_dir));
  const std::optional<WMAngeloFileIdentity> target_dir_id = WM_angelo_file_identity(target_dir);
  const std::optional<WMAngeloFileIdentity> original_dir_id = WM_angelo_file_identity(original_dir);
  if (target_dir_id && original_dir_id && target_dir_id->kind == original_dir_id->kind) {
    return *target_dir_id == *original_dir_id &&
           WM_angelo_same_file_name(BLI_path_basename(target), BLI_path_basename(original.c_str()));
  }
  char normalized_target[FILE_MAX], normalized_original[FILE_MAX];
  STRNCPY(normalized_target, target);
  STRNCPY(normalized_original, original.c_str());
  BLI_path_normalize(normalized_target);
  BLI_path_normalize(normalized_original);
  return WM_angelo_same_file_name(normalized_target, normalized_original);
}

/** Whether saving to `target` (absolute, or relative to the document) would write the restored
 * document's file before the person confirmed it. */
static bool wm_angelo_restored_save_unconfirmed(const Main *bmain, const char *target)
{
  if (!WM_angelo_restored_save_pending(bmain) || target == nullptr || target[0] == '\0' ||
      strlen(target) >= FILE_MAX)
  {
    return false;
  }
  char absolute[FILE_MAX];
  STRNCPY(absolute, target);
  BLI_path_abs(absolute, BKE_main_blendfile_path(bmain));
  BLI_path_normalize(absolute);
  return wm_angelo_question_file(absolute);
}

/** The one write a save admitted after its question was answered (#wm_angelo_save_admit). */
static std::string wm_angelo_admitted_write;

/** #BLOWriteAdmitFn: every path-based .blend write passes here (saves, auto-save, `quit.blend`,
 * `bpy.data.libraries.write`). Nothing writes into a Restore's working copy, and nothing writes the
 * restored document's file before the person confirmed it. */
static bool wm_angelo_write_admit(const char *filepath, ReportList *reports)
{
  if (WM_angelo_recovery_copy(filepath)) {
    BKE_report(reports,
               RPT_ERROR,
               RPT_("This scene is a recovery copy, not your file: save it with File > Save As"));
    return false;
  }
  if (!wm_angelo_admitted_write.empty() && STREQ(filepath, wm_angelo_admitted_write.c_str())) {
    return true;
  }
  if (WM_angelo_restored_save_pending(G_MAIN) && wm_angelo_question_file(filepath)) {
    BKE_report(reports, RPT_ERROR, RPT_("Save the restored scene from File > Save first"));
    return false;
  }
  return true;
}

/** Open the question for `filepath` (empty: none), and the write admission that keeps it. */
static void wm_angelo_question_open(const char *filepath)
{
  wm_angelo_restored_unconfirmed = filepath;
  BLO_write_admit_set(wm_angelo_write_admit);
}

/** A path the question names unambiguously: whole, or its folder and name when it is long. */
static std::string wm_angelo_display_path(const char *filepath)
{
  constexpr size_t limit = 64;
  if (strlen(filepath) <= limit) {
    return filepath;
  }
  char directory[FILE_MAX];
  BLI_path_split_dir_part(filepath, directory, sizeof(directory));
  BLI_path_slash_rstrip(directory);
  return std::string("\xe2\x80\xa6") + SEP_STR + BLI_path_basename(directory) + SEP_STR +
         BLI_path_basename(filepath);
}

/** Whether a save to `filepath` may run: never into a working copy, never over the restored
 * document's file before the person confirmed it (the question's popup or a dialog naming the
 * file). The write itself passes #wm_angelo_write_admit too. */
static bool wm_angelo_save_admit(const Main *bmain, wmOperator *op, const char *filepath)
{
  const bool confirmed = op->customdata == &wm_angelo_confirmed_save || wm_angelo_dialog_save;
  if (op->customdata == &wm_angelo_confirmed_save) {
    op->customdata = nullptr;
  }
  if (WM_angelo_recovery_copy(filepath)) {
    BKE_report(op->reports,
               RPT_ERROR,
               RPT_("This scene is a recovery copy, not your file: save it with File > Save As"));
    return false;
  }
  if (!confirmed && wm_angelo_restored_save_unconfirmed(bmain, filepath)) {
    BKE_report(op->reports, RPT_ERROR, RPT_("Save the restored scene from File > Save first"));
    return false;
  }
  return true;
}

/** Each path the document held relative before Restore, by the file it resolves to. */
struct AngeloRelativeRestore {
  /** Normalized absolute path -> the relative spelling the document used before Restore. */
  Map<std::string, std::string> relative;
};

static bool wm_angelo_relative_restore_cb(BPathForeachPathData *bpath_data,
                                          char *path_dst,
                                          size_t path_dst_maxncpy,
                                          const char *path_src)
{
  auto &data = *static_cast<AngeloRelativeRestore *>(bpath_data->user_data);
  if (BLI_path_is_rel(path_src) || strlen(path_src) >= FILE_MAX) {
    return false;
  }
  char normalized[FILE_MAX];
  STRNCPY(normalized, path_src);
  BLI_path_normalize(normalized);
  const std::string *relative = data.relative.lookup_ptr(normalized);
  if (relative == nullptr) {
    return false;
  }
  BLI_strncpy(path_dst, relative->c_str(), path_dst_maxncpy);
  return true;
}

static bool wm_angelo_collect_relative_cb(BPathForeachPathData *bpath_data,
                                          char * /*path_dst*/,
                                          size_t /*path_dst_maxncpy*/,
                                          const char *path_src)
{
  if (BLI_path_is_rel(path_src)) {
    static_cast<std::vector<std::string> *>(bpath_data->user_data)->push_back(path_src);
  }
  return false;
}

/** What the document open at a Restore was, read natively just before the Restore replaces it
 * (#WM_angelo_restore_begin). Nothing a snapshot recorded reaches it. */
static struct {
  bool ready = false;
  std::string document;
  /** Its relative paths, packed files included: their path is the document's own. A standard
   * allocator: this lives until static destruction, after the guarded allocator's leak check. */
  std::vector<std::string> relative;
  bool compress = false;
} wm_angelo_restore_from;

void WM_angelo_restore_begin(Main *bmain)
{
  wm_angelo_restore_from.ready = true;
  wm_angelo_restore_from.document = BKE_main_blendfile_path(bmain);
  wm_angelo_restore_from.relative.clear();
  wm_angelo_restore_from.compress = (G.fileflags & G_FILE_COMPRESS) != 0;
  BPathForeachPathData path_data{};
  path_data.bmain = bmain;
  path_data.callback_function = wm_angelo_collect_relative_cb;
  path_data.flag = BKE_BPATH_FOREACH_PATH_SKIP_LINKED;
  path_data.user_data = &wm_angelo_restore_from.relative;
  BKE_bpath_foreach_path_main(&path_data);
}

bool WM_angelo_adopt_restored_document(bContext *C, ReportList *reports)
{
  Main *bmain = CTX_data_main(C);
  wmWindowManager *wm = CTX_wm_manager(C);
  if (bmain == nullptr || wm == nullptr || !WM_angelo_recovery_copy(bmain->filepath)) {
    BKE_report(reports, RPT_ERROR, "The open document is not a Restore's working copy");
    return false;
  }
  if (!wm_angelo_restore_from.ready) {
    BKE_report(reports, RPT_ERROR, "No Restore began from an open document");
    return false;
  }
  const char *document = wm_angelo_restore_from.document.c_str();
  /* The path a Blender document had: absolute, any name (`stool.blend1`, no extension), never a
   * working copy, and a regular file unless it was removed while open (Save then recreates it). */
  BLI_stat_t info;
  if (strlen(document) >= sizeof(bmain->filepath) || WM_angelo_recovery_copy(document) ||
      (document[0] != '\0' &&
       (BLI_path_is_rel(document) || !BLI_path_is_abs_from_cwd(document) ||
        (BLI_stat(document, &info) == 0 && !S_ISREG(info.st_mode)))))
  {
    BKE_report(reports, RPT_ERROR, "The document open at the Restore is not a project file");
    return false;
  }
  /* The document's own path first: relative paths, and library paths with them, resolve
   * against it from here on. */
  BKE_main_blendfile_path_set(bmain, document);
  wm_angelo_document_gen++;
  wm_angelo_invalidate_save_popups(C);
  /* A snapshot holds every external path absolute (#WM_checkpoint_capture_write). Give back the
   * relative spelling each path had in the document before Restore, packed files included, so
   * saving over the file keeps its path style. A path the document did not hold stays absolute. */
  if (document[0] != '\0' && !wm_angelo_restore_from.relative.empty()) {
    AngeloRelativeRestore data;
    for (const std::string &relative : wm_angelo_restore_from.relative) {
      if (!BLI_path_is_rel(relative.c_str()) || relative.size() >= FILE_MAX) {
        continue;
      }
      char absolute[FILE_MAX];
      STRNCPY(absolute, relative.c_str());
      BLI_path_abs(absolute, document);
      BLI_path_normalize(absolute);
      data.relative.add(absolute, relative);
    }
    BPathForeachPathData path_data{};
    path_data.bmain = bmain;
    path_data.callback_function = wm_angelo_relative_restore_cb;
    path_data.flag = BKE_BPATH_FOREACH_PATH_SKIP_LINKED;
    path_data.user_data = &data;
    BKE_bpath_foreach_path_main(&path_data);
  }
  /* The working copy was read uncompressed; Save keeps the document's own compression. */
  SET_FLAG_FROM_TEST(G.fileflags, wm_angelo_restore_from.compress, G_FILE_COMPRESS);
  if (document[0] != '\0') {
    STRNCPY(G.filepath_last_blend, document);
  }
  /* An untitled document stays untitled: Save asks for a path, as for any new file. */
  wm_angelo_question_open(document);
  /* The restored scene is not the content of the file at that path. The read's own file-read
   * notifier marks the document saved when the event loop handles it; this later one wins. */
  wm->file_saved = 0;
  WM_event_add_notifier(C, NC_WM | ND_FILEREAD, &wm_checkpoint_read_unsaved);
  for (wmWindow &win : wm->windows) {
    WM_window_title_refresh(wm, &win);
  }
  if (!G.background) {
    wm_history_file_update();
  }
  return true;
}

/** The open question of the session a recovery file (auto-save, `quit.blend`) holds, beside it:
 * written with the file, read when that same file is recovered. The note names the file it belongs
 * to by identity, size and modification time, so a note left beside a later file is ignored. */
static std::string wm_angelo_recovery_note_path(const char *recovery_filepath)
{
  return std::string(recovery_filepath) + ".angelo-restored";
}

static std::string wm_angelo_recovery_note_stamp(const char *recovery_filepath)
{
  const std::optional<WMAngeloFileIdentity> identity = WM_angelo_file_identity(recovery_filepath);
  BLI_stat_t info;
  if (!identity || BLI_stat(recovery_filepath, &info) != 0) {
    return "";
  }
  return fmt::format("angelo-restored 1 {} {} {} {} {} {}",
                     identity->kind,
                     identity->volume,
                     identity->file_low,
                     identity->file_high,
                     int64_t(info.st_size),
                     int64_t(info.st_mtime));
}

static bool wm_angelo_valid_document_id(const char *id)
{
  if (id == nullptr) {
    return false;
  }
  size_t length = 0;
  for (; id[length] != '\0'; length++) {
    const char ch = id[length];
    const bool hex = (ch >= '0' && ch <= '9') || (ch >= 'a' && ch <= 'f');
    if (!hex || length >= 32) {
      return false;
    }
  }
  return length == 32;
}

static std::string wm_angelo_hex_encode(const std::string &raw)
{
  static const char digits[] = "0123456789abcdef";
  std::string out;
  out.reserve(raw.size() * 2);
  for (const unsigned char ch : raw) {
    out.push_back(digits[(ch >> 4) & 0x0f]);
    out.push_back(digits[ch & 0x0f]);
  }
  return out;
}

static bool wm_angelo_hex_decode(const std::string_view hex, std::string *r_out)
{
  if ((hex.size() & 1U) != 0) {
    return false;
  }
  std::string out;
  out.reserve(hex.size() / 2);
  auto nibble = [](const char ch) -> int {
    if (ch >= '0' && ch <= '9') {
      return ch - '0';
    }
    if (ch >= 'a' && ch <= 'f') {
      return 10 + (ch - 'a');
    }
    return -1;
  };
  for (size_t i = 0; i < hex.size(); i += 2) {
    const int hi = nibble(hex[i]);
    const int lo = nibble(hex[i + 1]);
    if (hi < 0 || lo < 0) {
      return false;
    }
    const char ch = static_cast<char>((hi << 4) | lo);
    if (ch == '\0') {
      return false; /* Reject embedded NUL bytes in decoded paths. */
    }
    out.push_back(ch);
  }
  *r_out = std::move(out);
  return true;
}

static bool wm_angelo_file_identity_equal(const FileIdentity &a, const FileIdentity &b);

static bool wm_angelo_same_file_node(const FileIdentity &a, const FileIdentity &b)
{
  return a.device == b.device && a.device_signed == b.device_signed &&
         a.index_low == b.index_low && a.index_high == b.index_high &&
         (a.index_low != 0 || a.index_high != 0);
}

static bool wm_angelo_same_directory(const char *dir_a, const char *dir_b)
{
  if (dir_a == nullptr || dir_b == nullptr || dir_a[0] == '\0' || dir_b[0] == '\0') {
    return false;
  }
  if (wm_angelo_same_path(wm_angelo_canonical_path(dir_a), wm_angelo_canonical_path(dir_b))) {
    return true;
  }
#ifdef WIN32
  FileIdentity id_a{}, id_b{};
  if (BLI_file_identity(dir_a, &id_a) && BLI_file_identity(dir_b, &id_b)) {
    return wm_angelo_same_file_node(id_a, id_b);
  }
#else
  /* Follow directory symlinks (e.g., macOS /tmp -> /private/tmp, /var -> /private/var) and
   * compare device/inode only so tempdir mtime updates never cause false negatives. */
  struct stat st_a{}, st_b{};
  if (stat(dir_a, &st_a) == 0 && stat(dir_b, &st_b) == 0 && S_ISDIR(st_a.st_mode) &&
      S_ISDIR(st_b.st_mode))
  {
    return st_a.st_dev == st_b.st_dev && st_a.st_ino == st_b.st_ino;
  }
#endif
  return false;
}

static bool wm_angelo_same_dir_or_file(const char *path_a, const char *path_b)
{
  if (path_a == nullptr || path_b == nullptr || path_a[0] == '\0' || path_b[0] == '\0') {
    return false;
  }
  if (wm_angelo_same_path(wm_angelo_canonical_path(path_a), wm_angelo_canonical_path(path_b))) {
    return true;
  }
  FileIdentity id_a{}, id_b{};
  if (BLI_file_identity(path_a, &id_a) && BLI_file_identity(path_b, &id_b)) {
    return wm_angelo_same_file_node(id_a, id_b);
  }
  return wm_angelo_same_directory(path_a, path_b);
}

bool WM_angelo_is_temp_recovery_file(const char *filepath)
{
  if (filepath == nullptr || filepath[0] == '\0' || strlen(filepath) >= FILE_MAX) {
    return false;
  }
  const char *tempdir_base = BKE_tempdir_base();
  if (tempdir_base == nullptr || tempdir_base[0] == '\0') {
    return false;
  }
  char tempdir[FILE_MAX], path[FILE_MAX], parent_dir[FILE_MAX];
  STRNCPY(tempdir, tempdir_base);
  BLI_path_canonicalize_native(tempdir, sizeof(tempdir));
  BLI_path_slash_rstrip(tempdir);
  STRNCPY(path, filepath);
  BLI_path_canonicalize_native(path, sizeof(path));
  /* Require the file to be a DIRECT child of BKE_tempdir_base() (never nested temp subdirs),
   * comparing parent directories by resolved OS identity so macOS /tmp <-> /private/tmp,
   * /var <-> /private/var, and Windows 8.3 short %TEMP% paths match reliably. */
  BLI_path_split_dir_part(path, parent_dir, sizeof(parent_dir));
  BLI_path_slash_rstrip(parent_dir);
  if (parent_dir[0] == '\0' || !wm_angelo_same_directory(parent_dir, tempdir)) {
    return false;
  }
  const char *base = BLI_path_basename(path);
  if (base == nullptr || base[0] == '\0') {
    return false;
  }
  if (WM_angelo_same_file_name(base, BLENDER_QUIT_FILE)) {
    return true;
  }
  static constexpr std::string_view autosave_suffix = "_autosave.blend";
  const size_t base_len = strlen(base);
  if (base_len <= autosave_suffix.size()) {
    return false;
  }
  return BLI_strcasecmp(base + (base_len - autosave_suffix.size()), autosave_suffix.data()) == 0;
}

static std::string wm_angelo_recovery_receipt_dir(const bool create)
{
  std::string root = wm_angelo_state_root;
  if (root.empty()) {
    const std::optional<std::string> fallback =
        create ? BKE_appdir_folder_id_create(BLENDER_USER_CONFIG, "angelo-agent") :
                 BKE_appdir_folder_id(BLENDER_USER_CONFIG, "angelo-agent");
    if (!fallback || fallback->empty()) {
      return "";
    }
    root = *fallback;
  }
  char root_norm[FILE_MAX], dir[FILE_MAX];
  if (root.size() >= sizeof(root_norm)) {
    return "";
  }
  STRNCPY(root_norm, root.c_str());
  BLI_path_normalize(root_norm);
  BLI_path_slash_rstrip(root_norm);
  BLI_path_join(dir, sizeof(dir), root_norm, "recovery-docs");
#ifdef WIN32
  DWORD root_attrs = INVALID_FILE_ATTRIBUTES;
  {
    UTF16_ENCODE(root_norm);
    root_attrs = GetFileAttributesW(root_norm_16);
    if (root_attrs == INVALID_FILE_ATTRIBUTES && create) {
      BLI_dir_create_recursive(root_norm);
      root_attrs = GetFileAttributesW(root_norm_16);
    }
    UTF16_UN_ENCODE(root_norm);
  }
  if (root_attrs == INVALID_FILE_ATTRIBUTES || (root_attrs & FILE_ATTRIBUTE_DIRECTORY) == 0 ||
      (root_attrs & FILE_ATTRIBUTE_REPARSE_POINT) != 0)
  {
    if (create) {
      CLOG_WARN(&LOG, "Angelo: recovery receipt root \"%s\" is unavailable or unsafe", root_norm);
    }
    return "";
  }
  DWORD dir_attrs = INVALID_FILE_ATTRIBUTES;
  bool dir_ok = true;
  {
    UTF16_ENCODE(dir);
    dir_attrs = GetFileAttributesW(dir_16);
    if (dir_attrs == INVALID_FILE_ATTRIBUTES) {
      if (!create || (!CreateDirectoryW(dir_16, nullptr) && GetLastError() != ERROR_ALREADY_EXISTS)) {
        dir_ok = false;
      }
      else {
        dir_attrs = GetFileAttributesW(dir_16);
      }
    }
    UTF16_UN_ENCODE(dir);
  }
  if (!dir_ok || dir_attrs == INVALID_FILE_ATTRIBUTES ||
      (dir_attrs & FILE_ATTRIBUTE_DIRECTORY) == 0 ||
      (dir_attrs & FILE_ATTRIBUTE_REPARSE_POINT) != 0)
  {
    if (create) {
      CLOG_WARN(&LOG, "Angelo: recovery receipt directory \"%s\" is unavailable or unsafe", dir);
    }
    return "";
  }
#else
  struct stat root_st;
  if (lstat(root_norm, &root_st) != 0) {
    if (!create || errno != ENOENT || !BLI_dir_create_recursive(root_norm)) {
      if (create) {
        CLOG_WARN(&LOG, "Angelo: recovery receipt root \"%s\" could not be created", root_norm);
      }
      return "";
    }
    chmod(root_norm, 0700);
    if (lstat(root_norm, &root_st) != 0) {
      return "";
    }
  }
  /* Reject world-writable roots, and reject group-writable roots unless owned by the user's own
   * primary group (Ubuntu/Debian/Fedora default user-private umask 0002 creates 0775 dirs). */
  if (!S_ISDIR(root_st.st_mode) || root_st.st_uid != getuid() ||
      (root_st.st_mode & S_IWOTH) != 0 ||
      ((root_st.st_mode & S_IWGRP) != 0 && root_st.st_gid != getgid()))
  {
    if (create) {
      CLOG_WARN(&LOG, "Angelo: recovery receipt root \"%s\" has unsafe permissions", root_norm);
    }
    return "";
  }
  struct stat dir_st;
  if (lstat(dir, &dir_st) != 0) {
    if (!create || (mkdir(dir, 0700) != 0 && errno != EEXIST) || lstat(dir, &dir_st) != 0) {
      if (create) {
        CLOG_WARN(&LOG, "Angelo: could not create recovery receipt dir \"%s\"", dir);
      }
      return "";
    }
  }
  if (!S_ISDIR(dir_st.st_mode) || dir_st.st_uid != getuid() ||
      (dir_st.st_mode & (S_IWGRP | S_IWOTH)) != 0)
  {
    if (create) {
      CLOG_WARN(&LOG, "Angelo: recovery receipt dir \"%s\" has unsafe permissions", dir);
    }
    return "";
  }
#endif
  return std::string(dir);
}

static std::string wm_angelo_recovery_receipt_path(const char *recovery_filepath,
                                                   const bool create_dir)
{
  const std::string dir = wm_angelo_recovery_receipt_dir(create_dir);
  if (dir.empty() || !WM_angelo_is_temp_recovery_file(recovery_filepath)) {
    return "";
  }
  /* All valid temp recovery files live directly in BKE_tempdir_base(), so keying by normalized
   * basename avoids macOS /var <-> /private/var and Windows 8.3 short-path hash mismatches. */
  const char *base = BLI_path_basename(recovery_filepath);
  if (base == nullptr || base[0] == '\0') {
    return "";
  }
  std::string key(base);
#if defined(WIN32) || defined(__APPLE__)
  for (char &ch : key) {
    if (ch >= 'A' && ch <= 'Z') {
      ch = char(ch - 'A' + 'a');
    }
  }
#endif
  const std::array<uint8_t, 16> digest = BLI_hash_xxh3_128(
      Span<std::byte>(reinterpret_cast<const std::byte *>(key.data()), key.size()));
  const std::string hex = wm_angelo_hex_encode(
      std::string(reinterpret_cast<const char *>(digest.data()), digest.size()));
  const std::string filename = "rec-" + hex + ".doc";
  char full[FILE_MAX];
  BLI_path_join(full, sizeof(full), dir.c_str(), filename.c_str());
  return std::string(full);
}

static bool wm_angelo_remove_private_receipt(const std::string &path)
{
  if (path.empty()) {
    return false;
  }
#ifdef WIN32
  bool removed = false;
  const char *cpath = path.c_str();
  {
    UTF16_ENCODE(cpath);
    const DWORD attrs = GetFileAttributesW(cpath_16);
    if (attrs != INVALID_FILE_ATTRIBUTES && (attrs & FILE_ATTRIBUTE_DIRECTORY) == 0 &&
        (attrs & FILE_ATTRIBUTE_REPARSE_POINT) == 0)
    {
      removed = DeleteFileW(cpath_16) != 0;
    }
    UTF16_UN_ENCODE(cpath);
  }
  return removed;
#else
  struct stat st;
  if (lstat(path.c_str(), &st) != 0 || !S_ISREG(st.st_mode) || st.st_uid != getuid()) {
    return false;
  }
  return unlink(path.c_str()) == 0;
#endif
}

static bool wm_angelo_write_private_receipt(const std::string &dest, const std::string &content)
{
  static uint64_t tmp_seq = 0;
  if (dest.empty()) {
    return false;
  }
  const std::string tmp = fmt::format(
      "{}.{}.{}.tmp", dest, static_cast<long long>(abs(getpid())), ++tmp_seq);
#ifdef WIN32
  bool ok = false;
  const char *ctmp = tmp.c_str();
  const char *cdest = dest.c_str();
  {
    UTF16_ENCODE(ctmp);
    UTF16_ENCODE(cdest);
    HANDLE handle = CreateFileW(ctmp_16,
                                GENERIC_WRITE,
                                0,
                                nullptr,
                                CREATE_NEW,
                                FILE_ATTRIBUTE_NORMAL | FILE_FLAG_OPEN_REPARSE_POINT,
                                nullptr);
    if (handle != INVALID_HANDLE_VALUE) {
      ok = true;
      size_t written_total = 0;
      while (written_total < content.size()) {
        DWORD chunk = 0;
        const DWORD want = static_cast<DWORD>(
            std::min<size_t>(content.size() - written_total, 65536));
        if (!WriteFile(handle, content.data() + written_total, want, &chunk, nullptr) ||
            chunk == 0)
        {
          ok = false;
          break;
        }
        written_total += chunk;
      }
      if (ok && !FlushFileBuffers(handle)) {
        ok = false;
      }
      if (!CloseHandle(handle)) {
        ok = false;
      }
      if (ok) {
        const DWORD dest_attrs = GetFileAttributesW(cdest_16);
        if (dest_attrs != INVALID_FILE_ATTRIBUTES &&
            ((dest_attrs & FILE_ATTRIBUTE_DIRECTORY) != 0 ||
             (dest_attrs & FILE_ATTRIBUTE_REPARSE_POINT) != 0))
        {
          ok = false;
        }
      }
      if (ok &&
          !MoveFileExW(ctmp_16, cdest_16, MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH))
      {
        ok = false;
      }
      if (!ok) {
        DeleteFileW(ctmp_16);
      }
    }
    UTF16_UN_ENCODE(cdest);
    UTF16_UN_ENCODE(ctmp);
  }
  return ok;
#else
  int open_flags = O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW;
#  ifdef O_CLOEXEC
  open_flags |= O_CLOEXEC;
#  endif
  const int fd = open(tmp.c_str(), open_flags, 0600);
  if (fd < 0) {
    return false;
  }
  bool ok = true;
  size_t written_total = 0;
  while (written_total < content.size()) {
    const ssize_t n = write(fd, content.data() + written_total, content.size() - written_total);
    if (n < 0) {
      if (errno == EINTR) {
        continue;
      }
      ok = false;
      break;
    }
    if (n == 0) {
      ok = false;
      break;
    }
    written_total += size_t(n);
  }
  if (ok && fsync(fd) != 0) {
    ok = false;
  }
  if (close(fd) != 0) {
    ok = false;
  }
  if (ok) {
    struct stat dest_st;
    if (lstat(dest.c_str(), &dest_st) == 0) {
      if (!S_ISREG(dest_st.st_mode) || dest_st.st_uid != getuid()) {
        ok = false;
      }
    }
    else if (errno != ENOENT) {
      ok = false;
    }
  }
  if (ok && rename(tmp.c_str(), dest.c_str()) != 0) {
    ok = false;
  }
  if (!ok) {
    unlink(tmp.c_str());
  }
  return ok;
#endif
}

static bool wm_angelo_read_private_receipt(const std::string &path, std::string *r_content)
{
  static constexpr size_t MAX_RECEIPT_BYTES = 16384;
  if (path.empty()) {
    return false;
  }
#ifdef WIN32
  HANDLE handle = INVALID_HANDLE_VALUE;
  const char *cpath = path.c_str();
  {
    UTF16_ENCODE(cpath);
    handle = CreateFileW(cpath_16,
                         GENERIC_READ,
                         FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                         nullptr,
                         OPEN_EXISTING,
                         FILE_FLAG_OPEN_REPARSE_POINT,
                         nullptr);
    UTF16_UN_ENCODE(cpath);
  }
  if (handle == INVALID_HANDLE_VALUE) {
    return false;
  }
  BY_HANDLE_FILE_INFORMATION info{};
  if (!GetFileInformationByHandle(handle, &info) ||
      (info.dwFileAttributes & (FILE_ATTRIBUTE_DIRECTORY | FILE_ATTRIBUTE_REPARSE_POINT)) != 0)
  {
    CloseHandle(handle);
    return false;
  }
  const uint64_t size = (uint64_t(info.nFileSizeHigh) << 32) | info.nFileSizeLow;
  if (size == 0 || size > MAX_RECEIPT_BYTES) {
    CloseHandle(handle);
    return false;
  }
  std::string buf(size_t(size), '\0');
  size_t total = 0;
  bool ok = true;
  while (total < buf.size()) {
    DWORD got = 0;
    if (!ReadFile(handle, buf.data() + total, DWORD(buf.size() - total), &got, nullptr)) {
      ok = false;
      break;
    }
    if (got == 0) {
      break;
    }
    total += got;
  }
  char extra = 0;
  DWORD extra_got = 0;
  if (ok && ReadFile(handle, &extra, 1, &extra_got, nullptr) && extra_got != 0) {
    ok = false;
  }
  CloseHandle(handle);
  if (!ok || total != buf.size() || memchr(buf.data(), '\0', buf.size()) != nullptr) {
    return false;
  }
  *r_content = std::move(buf);
  return true;
#else
  int open_flags = O_RDONLY | O_NOFOLLOW;
#  ifdef O_CLOEXEC
  open_flags |= O_CLOEXEC;
#  endif
  const int fd = open(path.c_str(), open_flags);
  if (fd < 0) {
    return false;
  }
  struct stat st;
  if (fstat(fd, &st) != 0 || !S_ISREG(st.st_mode) || st.st_uid != getuid() || st.st_size <= 0 ||
      uint64_t(st.st_size) > MAX_RECEIPT_BYTES)
  {
    close(fd);
    return false;
  }
  std::string buf(size_t(st.st_size), '\0');
  size_t total = 0;
  bool ok = true;
  while (total < buf.size()) {
    const ssize_t n = read(fd, buf.data() + total, buf.size() - total);
    if (n < 0) {
      if (errno == EINTR) {
        continue;
      }
      ok = false;
      break;
    }
    if (n == 0) {
      break;
    }
    total += size_t(n);
  }
  char extra = 0;
  if (ok && read(fd, &extra, 1) != 0) {
    ok = false;
  }
  close(fd);
  if (!ok || total != buf.size() || memchr(buf.data(), '\0', buf.size()) != nullptr) {
    return false;
  }
  *r_content = std::move(buf);
  return true;
#endif
}

static bool wm_angelo_file_identity_equal(const FileIdentity &a, const FileIdentity &b)
{
  if (a.device != b.device || a.device_signed != b.device_signed || a.index_low != b.index_low ||
      a.index_high != b.index_high || a.size != b.size || a.modified_ns != b.modified_ns)
  {
    return false;
  }
  if (a.created_ns > 0 && b.created_ns > 0 && a.created_ns != b.created_ns) {
    return false;
  }
  return true;
}

static std::string wm_angelo_format_identity(const FileIdentity &id)
{
  return fmt::format("{} {} {} {} {} {} {}",
                     id.device,
                     id.device_signed ? 1 : 0,
                     id.index_low,
                     id.index_high,
                     id.size,
                     id.modified_ns,
                     id.created_ns);
}

static bool wm_angelo_parse_identity(const std::string &line, FileIdentity *r_id)
{
  unsigned long long dev = 0, low = 0, high = 0;
  long long size = 0, mtime = 0, ctime = 0;
  int dev_signed = 0;
  char trailing = '\0';
  if (sscanf(line.c_str(),
             "%llu %d %llu %llu %lld %lld %lld%c",
             &dev,
             &dev_signed,
             &low,
             &high,
             &size,
             &mtime,
             &ctime,
             &trailing) != 7)
  {
    return false;
  }
  if (dev_signed != 0 && dev_signed != 1) {
    return false;
  }
  FileIdentity id{};
  id.device = uint64_t(dev);
  id.device_signed = (dev_signed == 1);
  id.index_low = uint64_t(low);
  id.index_high = uint64_t(high);
  id.size = int64_t(size);
  id.modified_ns = int64_t(mtime);
  id.created_ns = int64_t(ctime);
  *r_id = id;
  return true;
}

static std::string wm_angelo_document_id;
static bool wm_angelo_document_stamped = false;
static FileIdentity wm_angelo_document_orig_identity{};
static bool wm_angelo_document_orig_identity_valid = false;

static bool wm_angelo_recovered_doc_active = false;
static std::string wm_angelo_recovered_doc_id;
static std::string wm_angelo_recovered_doc_path;
static bool wm_angelo_recovered_doc_stamped = false;
static FileIdentity wm_angelo_recovered_doc_orig_identity{};
static bool wm_angelo_recovered_doc_orig_identity_valid = false;

struct AngeloScopedRecoveredDoc {
  bool prev_active;
  std::string prev_id;
  std::string prev_path;
  bool prev_stamped;
  FileIdentity prev_orig_identity;
  bool prev_orig_identity_valid;

  AngeloScopedRecoveredDoc()
      : prev_active(wm_angelo_recovered_doc_active),
        prev_id(wm_angelo_recovered_doc_id),
        prev_path(wm_angelo_recovered_doc_path),
        prev_stamped(wm_angelo_recovered_doc_stamped),
        prev_orig_identity(wm_angelo_recovered_doc_orig_identity),
        prev_orig_identity_valid(wm_angelo_recovered_doc_orig_identity_valid)
  {
    wm_angelo_recovered_doc_active = false;
    wm_angelo_recovered_doc_id.clear();
    wm_angelo_recovered_doc_path.clear();
    wm_angelo_recovered_doc_stamped = false;
    wm_angelo_recovered_doc_orig_identity = FileIdentity{};
    wm_angelo_recovered_doc_orig_identity_valid = false;
  }

  ~AngeloScopedRecoveredDoc()
  {
    wm_angelo_recovered_doc_active = prev_active;
    wm_angelo_recovered_doc_id = std::move(prev_id);
    wm_angelo_recovered_doc_path = std::move(prev_path);
    wm_angelo_recovered_doc_stamped = prev_stamped;
    wm_angelo_recovered_doc_orig_identity = prev_orig_identity;
    wm_angelo_recovered_doc_orig_identity_valid = prev_orig_identity_valid;
  }
};

struct AngeloOwnedAutosave {
  std::string filepath;
  std::string doc_id;
  std::string receipt_path;
  std::string quit_receipt_path;
  FileIdentity written_identity{};
  bool written_valid = false;
};
static std::vector<AngeloOwnedAutosave> wm_angelo_owned_autosaves;
static bool wm_angelo_quit_written = false;

static bool wm_angelo_parse_receipt(const std::string &content,
                                    FileIdentity *r_expected_identity,
                                    std::string *r_doc_id,
                                    bool *r_doc_stamped,
                                    bool *r_orig_valid,
                                    FileIdentity *r_orig_identity,
                                    std::string *r_original)
{
  std::vector<std::string> lines;
  size_t pos = 0;
  while (pos <= content.size()) {
    const size_t nl = content.find('\n', pos);
    if (nl == std::string::npos) {
      if (pos < content.size()) {
        lines.emplace_back(content.substr(pos));
      }
      break;
    }
    lines.emplace_back(content.substr(pos, nl - pos));
    pos = nl + 1;
    if (lines.size() > 8) {
      return false;
    }
  }
  if (lines.size() != 7 || lines[0] != "angelo-recovery-doc 2") {
    return false;
  }
  FileIdentity expected_identity{};
  if (!wm_angelo_parse_identity(lines[1], &expected_identity)) {
    return false;
  }
  if (!wm_angelo_valid_document_id(lines[2].c_str())) {
    return false;
  }
  if ((lines[3] != "0" && lines[3] != "1") || (lines[4] != "0" && lines[4] != "1")) {
    return false;
  }
  const bool doc_stamped = (lines[3] == "1");
  const bool orig_valid = (lines[4] == "1");
  FileIdentity orig_identity{};
  if (orig_valid && !wm_angelo_parse_identity(lines[5], &orig_identity)) {
    return false;
  }
  std::string original;
  if (!wm_angelo_hex_decode(lines[6], &original)) {
    return false;
  }
  if (r_expected_identity != nullptr) {
    *r_expected_identity = expected_identity;
  }
  if (r_doc_id != nullptr) {
    *r_doc_id = lines[2];
  }
  if (r_doc_stamped != nullptr) {
    *r_doc_stamped = doc_stamped;
  }
  if (r_orig_valid != nullptr) {
    *r_orig_valid = orig_valid;
  }
  if (r_orig_identity != nullptr) {
    *r_orig_identity = orig_identity;
  }
  if (r_original != nullptr) {
    *r_original = std::move(original);
  }
  return true;
}

bool WM_angelo_has_recovery_receipt(const char *filepath)
{
  if (!WM_angelo_is_temp_recovery_file(filepath)) {
    return false;
  }
  FileIdentity actual_identity{};
  if (!BLI_file_identity(filepath, &actual_identity)) {
    return false;
  }
  const std::string receipt = wm_angelo_recovery_receipt_path(filepath, false);
  std::string content;
  if (!wm_angelo_read_private_receipt(receipt, &content)) {
    return false;
  }
  FileIdentity expected_identity{};
  if (!wm_angelo_parse_receipt(
          content, &expected_identity, nullptr, nullptr, nullptr, nullptr, nullptr))
  {
    return false;
  }
  return wm_angelo_file_identity_equal(expected_identity, actual_identity);
}

void WM_angelo_quit_written_note(const bool written)
{
  if (!BLI_thread_is_main()) {
    return;
  }
  wm_angelo_quit_written = written;
}

void WM_angelo_document_id_set(const char *id,
                               const bool stamped,
                               const FileIdentity *original_identity)
{
  if (!BLI_thread_is_main()) {
    return;
  }
  if (wm_angelo_valid_document_id(id)) {
    wm_angelo_document_id = id;
    wm_angelo_document_stamped = stamped;
    if (original_identity != nullptr) {
      wm_angelo_document_orig_identity = *original_identity;
      wm_angelo_document_orig_identity_valid = true;
    }
    else {
      wm_angelo_document_orig_identity = FileIdentity{};
      wm_angelo_document_orig_identity_valid = false;
    }
  }
  else {
    wm_angelo_document_id.clear();
    wm_angelo_document_stamped = false;
    wm_angelo_document_orig_identity = FileIdentity{};
    wm_angelo_document_orig_identity_valid = false;
  }
}

bool WM_angelo_recovered_document(std::string *r_id,
                                  std::string *r_original_path,
                                  bool *r_stamped,
                                  FileIdentity *r_original_identity,
                                  bool *r_original_identity_valid)
{
  if (!BLI_thread_is_main() || !wm_angelo_recovered_doc_active ||
      wm_angelo_recovered_doc_id.empty())
  {
    return false;
  }
  if (r_id != nullptr) {
    *r_id = wm_angelo_recovered_doc_id;
  }
  if (r_original_path != nullptr) {
    *r_original_path = wm_angelo_recovered_doc_path;
  }
  if (r_stamped != nullptr) {
    *r_stamped = wm_angelo_recovered_doc_stamped;
  }
  if (r_original_identity != nullptr && wm_angelo_recovered_doc_orig_identity_valid) {
    *r_original_identity = wm_angelo_recovered_doc_orig_identity;
  }
  if (r_original_identity_valid != nullptr) {
    *r_original_identity_valid = wm_angelo_recovered_doc_orig_identity_valid;
  }
  return true;
}

static void wm_angelo_prune_stale_receipts(const std::string &dir)
{
  static bool pruned = false;
  if (pruned || dir.empty()) {
    return;
  }
  pruned = true;
  struct direntry *filelist = nullptr;
  const unsigned int count = BLI_filelist_dir_contents(dir.c_str(), &filelist);
  if (filelist == nullptr) {
    return;
  }
  const time_t now = time(nullptr);
  constexpr time_t kMaxReceiptAgeSec = 30 * 24 * 3600;
  for (unsigned int i = 0; i < count; i++) {
    const char *name = filelist[i].relname;
    if (name == nullptr || !STRPREFIX(name, "rec-")) {
      continue;
    }
    const time_t mtime = static_cast<time_t>(filelist[i].s.st_mtime);
    if (mtime > 0 && now > mtime && (now - mtime) > kMaxReceiptAgeSec && filelist[i].path != nullptr)
    {
      wm_angelo_remove_private_receipt(filelist[i].path);
    }
  }
  BLI_filelist_free(filelist, count);
}

static void wm_angelo_recovery_doc_write(const Main *bmain,
                                         const char *recovery_filepath,
                                         const FileIdentity *written_identity)
{
  if (!WM_angelo_is_temp_recovery_file(recovery_filepath)) {
    return;
  }
  const std::string receipt = wm_angelo_recovery_receipt_path(recovery_filepath, true);
  if (receipt.empty()) {
    return;
  }
  wm_angelo_prune_stale_receipts(wm_angelo_recovery_receipt_dir(false));
  if (wm_angelo_document_id.empty() || written_identity == nullptr) {
    wm_angelo_remove_private_receipt(receipt);
    return;
  }
  const char *original = bmain ? BKE_main_blendfile_path(bmain) : "";
  const std::string orig_str(original ? original : "");
  const std::string content = fmt::format(
      "angelo-recovery-doc 2\n"
      "{}\n"
      "{}\n"
      "{}\n"
      "{}\n"
      "{}\n"
      "{}\n",
      wm_angelo_format_identity(*written_identity),
      wm_angelo_document_id,
      wm_angelo_document_stamped ? 1 : 0,
      wm_angelo_document_orig_identity_valid ? 1 : 0,
      wm_angelo_document_orig_identity_valid ?
          wm_angelo_format_identity(wm_angelo_document_orig_identity) :
          std::string("0 0 0 0 0 0 0"),
      wm_angelo_hex_encode(orig_str));
  if (!wm_angelo_write_private_receipt(receipt, content)) {
    CLOG_WARN(&LOG, "Angelo: could not write recovery document receipt for \"%s\"", recovery_filepath);
  }
}

static void wm_angelo_recovery_doc_read(Main *bmain, const char *recovery_filepath)
{
  wm_angelo_recovered_doc_active = false;
  wm_angelo_recovered_doc_id.clear();
  wm_angelo_recovered_doc_path.clear();
  wm_angelo_recovered_doc_stamped = false;
  wm_angelo_recovered_doc_orig_identity = FileIdentity{};
  wm_angelo_recovered_doc_orig_identity_valid = false;
  if (!WM_angelo_is_temp_recovery_file(recovery_filepath)) {
    return;
  }
  std::string read_path;
  FileIdentity read_identity{};
  if (!BLO_angelo_last_read(&read_path, &read_identity) ||
      !wm_angelo_same_dir_or_file(read_path.c_str(), recovery_filepath))
  {
    return;
  }
  const std::string receipt = wm_angelo_recovery_receipt_path(recovery_filepath, false);
  std::string content;
  if (!wm_angelo_read_private_receipt(receipt, &content)) {
    return;
  }
  FileIdentity expected_identity{};
  std::string doc_id;
  bool doc_stamped = false;
  bool orig_id_valid = false;
  FileIdentity orig_identity{};
  std::string original;
  if (!wm_angelo_parse_receipt(content,
                               &expected_identity,
                               &doc_id,
                               &doc_stamped,
                               &orig_id_valid,
                               &orig_identity,
                               &original) ||
      !wm_angelo_file_identity_equal(expected_identity, read_identity))
  {
    return;
  }
  const char *main_path = bmain ? BKE_main_blendfile_path(bmain) : "";
  const std::string main_canon = wm_angelo_canonical_path(main_path);
  if (!original.empty()) {
    if (main_canon.empty() || !wm_angelo_same_dir_or_file(original.c_str(), main_path)) {
      return;
    }
  }
  else {
    if (!main_canon.empty() && !wm_angelo_same_dir_or_file(recovery_filepath, main_path)) {
      return;
    }
    /* Clear bmain->filepath so an untitled recovery does not masquerade as a temp autosave file
     * for subsequent Ctrl+S saves or a second crash's Auto Save / quit.blend. */
    if (bmain != nullptr && !main_canon.empty()) {
      BKE_main_blendfile_path_set(bmain, nullptr);
      G.filepath_last_blend[0] = '\0';
    }
  }
  wm_angelo_recovered_doc_id = doc_id;
  wm_angelo_recovered_doc_path = original;
  wm_angelo_recovered_doc_stamped = doc_stamped;
  wm_angelo_recovered_doc_orig_identity = orig_identity;
  wm_angelo_recovered_doc_orig_identity_valid = orig_id_valid;
  wm_angelo_recovered_doc_active = true;
}

void WM_angelo_recovery_note_write(const Main *bmain,
                                   const char *recovery_filepath,
                                   const FileIdentity *written_identity)
{
  const std::string note = wm_angelo_recovery_note_path(recovery_filepath);
  const std::string stamp = wm_angelo_recovery_note_stamp(recovery_filepath);
  /* Always update the private descriptor-backed recovery receipt in Angelo's state folder. */
  wm_angelo_recovery_doc_write(bmain, recovery_filepath, written_identity);
  if (!WM_angelo_restored_save_pending(bmain) || stamp.empty()) {
    if (BLI_exists(note.c_str())) {
      BLI_delete(note.c_str(), false, false);
    }
    return;
  }
  FILE *file = BLI_fopen(note.c_str(), "wb");
  if (file) {
    const std::string content = stamp + "\n" + wm_angelo_restored_unconfirmed;
    fwrite(content.data(), 1, content.size(), file);
    fclose(file);
  }
}

static void wm_angelo_recovery_note_read(Main *bmain, const char *recovery_filepath)
{
  const std::string note = wm_angelo_recovery_note_path(recovery_filepath);
  FILE *file = BLI_fopen(note.c_str(), "rb");
  if (file == nullptr) {
    return;
  }
  char content[FILE_MAX + 256] = "";
  const size_t length = fread(content, 1, sizeof(content) - 1, file);
  fclose(file);
  content[length] = '\0';
  const char *newline = strchr(content, '\n');
  const std::string stamp = wm_angelo_recovery_note_stamp(recovery_filepath);
  /* Not this file's note (left by another session, or the file was replaced since): ignore it. */
  if (newline == nullptr || stamp.empty() || std::string(content, size_t(newline - content)) != stamp) {
    BLI_delete(note.c_str(), false, false);
    return;
  }
  const char *original = newline + 1;
  /* A recovered document carries its original path (#G_FILE_RECOVER_READ): the same file. */
  if (original[0] && BLI_path_cmp(original, BKE_main_blendfile_path(bmain)) == 0) {
    wm_angelo_question_open(original);
  }
}

/** \} */

static bool wm_checkpoint_read_post_live(bContext *C, const wmFileReadPost_Params &params)
{
  if (!params.checkpoint_owner) { return true; }
  if (!BKE_checkpoint_callback_observation_valid(params.checkpoint_main)) { return false; }
  /* Compare live global/context identities before traversing Main or dereferencing cached WM.
   * BKE validation resolves current WM membership first; callbacks cannot recycle old owners. */
  Main *main = CTX_data_main(C);
  if (!main || main != G_MAIN || main != params.checkpoint_main ||
      CTX_wm_manager(C) != params.checkpoint_wm ||
      !BKE_undosys_checkpoint_capture_validate(params.checkpoint_owner)) { return false; }
  for (const wmWindowManager &wm : main->wm) {
    if (&wm == params.checkpoint_wm) { return true; }
  }
  return false;
}

/**
 * Logic shared between #WM_file_read & #wm_homefile_read,
 * updates to make after reading a file.
 */
static void wm_file_read_post(bContext *C,
                              const char *filepath,
                              const wmFileReadPost_Params *params)
{
  if (params->use_data) {
    /* The document was replaced: the running work its owners registered for the quit and close-file
     * confirmation ended with it. Cleared first, so a step below that stops early (a checkpoint
     * install failing late) never leaves the old document's entries, and before the load-post
     * handlers, where an owner may register again. A read that replaced nothing never gets here. */
    WM_quit_activities_clear();
    if (!params->is_first_time) {
      /* Reclaim previous document's BLI memory caches, idle GPU pools (all contexts), and free heap pages. */
      memory_cache::clear();
      if (!G.background) {
        GPU_memory_pressure_reclaim(true);
      }
#ifdef __APPLE__
      malloc_zone_pressure_relief(nullptr, 0);
#endif
    }
  }
  if (!wm_checkpoint_read_post_live(C, *params)) { return; }
  wmWindowManager *wm = CTX_wm_manager(C);
  if (params->use_data && params->success) {
    /* Angelo: a read that replaced the document ends its question (a preferences read never does). */
    wm_angelo_document_gen++;
    wm_angelo_invalidate_save_popups(C);
    wm_angelo_restored_unconfirmed.clear();
    wm_angelo_restored_questions.clear();
    wm_angelo_open_questions.clear();
  }

  const bool use_data = params->use_data;
  const bool use_userdef = params->use_userdef;
  const bool is_startup_file = params->is_startup_file;
  const bool is_factory_startup = params->is_factory_startup;
  const bool reset_app_template = params->reset_app_template;

  bool addons_loaded = false;

  if (use_data) {
    if (!G.background) {
      /* Remove windows which failed to be added via #WM_check. */
      wm_window_ghostwindows_remove_invalid(C, wm);
      if (!wm_checkpoint_read_post_live(C, *params)) { return; }
    }
    CTX_wm_window_set(C, wm->windows.first());
  }

#ifdef WITH_PYTHON
  if (is_startup_file) {
    /* The following block handles data & preferences being reloaded
     * which requires resetting some internal variables. */
    if (!params->is_first_time) {
      BLI_assert(CTX_py_init_get(C));
      bool reset_all = use_userdef;
      if (use_userdef || reset_app_template) {
        /* Only run when we have a template path found. */
        if (BKE_appdir_app_template_any()) {
          const char *imports[] = {"bl_app_template_utils", nullptr};
          BPY_run_string_eval(C, imports, "bl_app_template_utils.reset()");
          reset_all = true;
        }
      }
      if (reset_all) {
        const char *imports[] = {"bpy", "addon_utils", nullptr};
        /* Angelo: a preference read may turn Strict script protection off (its sync, from reset_all). */
        if (use_userdef) {
          BPY_angelo_guard_preferences_read(true);
        }
        BPY_run_string_exec(
            C,
            imports,
            /* Refresh scripts as the preferences may have changed the user-scripts path.
             *
             * This is needed when loading settings from the previous version,
             * otherwise the script path stored in the preferences would be ignored. */
            "bpy.utils.refresh_script_paths()\n"
            /* Sync add-ons, these may have changed from the defaults. */
            "addon_utils.reset_all()");
        if (use_userdef) {
          BPY_angelo_guard_preferences_read(false);
        }
      }
      if (use_data) {
        BPY_python_reset(C);
      }
      addons_loaded = true;
    }
  }
  else {
    /* Run any texts that were loaded in and flagged as modules. */
    if (use_data) {
      BPY_python_reset(C);
    }
    addons_loaded = true;
  }
#else
  UNUSED_VARS(is_startup_file, reset_app_template);
#endif /* WITH_PYTHON */

  if (!wm_checkpoint_read_post_live(C, *params)) { return; }
  Main *bmain = CTX_data_main(C);

  if (use_userdef) {
    if (is_factory_startup) {
      BKE_callback_exec_null(bmain, BKE_CB_EVT_LOAD_FACTORY_USERDEF_POST);
    }
  }

  if (is_factory_startup && BLT_translate_new_dataname()) {
    /* Translate workspace names. */
    for (WorkSpace &workspace : bmain->workspaces.items_mutable()) {
      BKE_libblock_rename(
          *bmain, workspace.id, CTX_DATA_(BLT_I18NCONTEXT_ID_WORKSPACE, workspace.id.name + 2));
    }
  }

  if (use_data) {
    /* Important to do before nulling the context. */
    BKE_callback_exec_null(bmain, BKE_CB_EVT_VERSION_UPDATE);
    if (!wm_checkpoint_read_post_live(C, *params)) { return; }

    /* Load-post must run before evaluating drivers & depsgraph, see: #109720.
     * On failure, the caller handles #BKE_CB_EVT_LOAD_POST_FAIL. */
    if (params->success) {
      /* OP1-29: Prune strip provenance records from closed documents on non-undo file loads. */
      {
        std::vector<uint64_t> live_strip_uids;
        for (const Scene &scene : bmain->scenes) {
          if (scene.ed != nullptr) {
            seq::foreach_strip(
                &scene.ed->seqbase,
                [](Strip *strip, void *user_data) -> bool {
                  if (strip->runtime != nullptr && strip->runtime->session_uid.is_generated()) {
                    static_cast<std::vector<uint64_t> *>(user_data)->push_back(
                        strip->runtime->session_uid.hash());
                  }
                  return true;
                },
                &live_strip_uids);
          }
        }
        BLI_angelo_strip_provenance_prune(live_strip_uids.data(), live_strip_uids.size());
      }
      /* Angelo: clear any previous document's id before load_post installs the new one, and if
       * this load recovered an autosave or quit.blend, expose its verified private receipt
       * identity strictly for the duration of load_post (RAII-scoped across nested loads). */
      wm_angelo_document_id.clear();
      wm_angelo_document_stamped = false;
      wm_angelo_document_orig_identity = FileIdentity{};
      wm_angelo_document_orig_identity_valid = false;
      {
        AngeloScopedRecoveredDoc recovered_scope;
        if ((G.fileflags & G_FILE_RECOVER_READ) != 0 && filepath != nullptr && filepath[0] != '\0')
        {
          wm_angelo_recovery_doc_read(bmain, filepath);
          /* Even without a receipt, an untitled temp recovery file leaves bmain->filepath at the
           * temp file itself because fg->filepath was empty; clear it so Ctrl+S opens Save As and
           * subsequent auto-saves stay untitled. */
          if (WM_angelo_is_temp_recovery_file(filepath) &&
              wm_angelo_same_dir_or_file(BKE_main_blendfile_path(bmain), filepath))
          {
            BKE_main_blendfile_path_set(bmain, nullptr);
            G.filepath_last_blend[0] = '\0';
          }
        }
        BKE_callback_exec_string(bmain, filepath, BKE_CB_EVT_LOAD_POST);
      }
      if (!wm_checkpoint_read_post_live(C, *params)) { return; }
#ifdef WITH_PYTHON
      /* Angelo: whose document this is decides whether its folder takes new files a script named
       * (doc/angelo/script_confinement.rst, "Output paths in data"). */
      BPY_angelo_guard_document_settled();
#endif
    }
    if (params->checkpoint_validate && !(*params->checkpoint_validate)(*bmain)) {
      return; /* Replacement happened, but selected LOAD_POST conflicts must not be overwritten. */
    }

    if (is_factory_startup) {
      BKE_callback_exec_null(bmain, BKE_CB_EVT_LOAD_FACTORY_STARTUP_POST);
    }
  }

  if (use_data) {
    WM_operatortype_last_properties_clear_all();

    /* After load post, so for example the driver namespace can be filled
     * before evaluating the depsgraph. */
    if (!G.background || (G.fileflags & G_BACKGROUND_NO_DEPSGRAPH) == 0) {
      wm_event_do_depsgraph(C, true);
      if (!wm_checkpoint_read_post_live(C, *params)) { return; }
    }

    ED_editors_init(C);
    if (!wm_checkpoint_read_post_live(C, *params)) { return; }

    if (params->checkpoint_install) {
      *params->checkpoint_installed = (*params->checkpoint_install)(*bmain, params->checkpoint_owner);
      if (!*params->checkpoint_installed) {
        /* The new Main is already installed. Do not initialize Undo from partial runtime. */
        return;
      }
      if (!wm_checkpoint_read_post_live(C, *params)) {
        *params->checkpoint_installed = false;
        return;
      }
    }

    /* Add-ons are disabled when loading the startup file, so the Render Layer node in compositor
     * node trees might be wrong due to missing render engines that are available as add-ons, like
     * Cycles. So we need to update compositor node trees after reading the file when add-ons are
     * now loaded. */
    if (is_startup_file) {
      for (Scene &scene : bmain->scenes) {
        BKE_ntree_update_tag_id_changed(bmain, &scene.id);
      }
      BKE_ntree_update(*bmain);
    }

#if 1
    /* Angelo: a Restore's working copy or recovered Auto Save / Last Session temp file is never
     * a saved document (#WM_angelo_recovery_copy), so quit prompts to save and Auto Save keeps
     * running on recovered scenes. */
    const bool recovered_temp = ((G.fileflags & G_FILE_RECOVER_READ) != 0 &&
                                 WM_angelo_is_temp_recovery_file(filepath));
    const bool unsaved = params->checkpoint_install || WM_angelo_recovery_copy(filepath) ||
                         recovered_temp;
    WM_event_add_notifier(C, NC_WM | ND_FILEREAD, unsaved ? &wm_checkpoint_read_unsaved : nullptr);
    wm_angelo_background_saved_state(wm, !unsaved);
    /* Clear static filtered asset tree caches. */
    WM_event_add_notifier(C, NC_ASSET | ND_ASSET_LIST_READING, nullptr);
#else
    WM_msg_publish_static(CTX_wm_message_bus(C), WM_MSG_STATICTYPE_FILE_READ);
#endif
  }

  /* Report any errors.
   * Currently disabled if add-ons aren't yet loaded. */
  if (addons_loaded) {
    wm_file_read_report(bmain, wm->windows.first());
  }

  if (use_data && !params->checkpoint_install) {
    if (!G.background || wm_angelo_background_document) {
      wm_file_undo_stack_start(C, wm, bmain);
    }
  }

  if (use_data) {
    if (!G.background) {
      /* In background mode this makes it hard to load
       * a blend file and do anything since the screen
       * won't be set to a valid value again. */
      CTX_wm_window_set(C, nullptr); /* Exits queues. */

      /* Ensure auto-run action is not used from a previous blend file load. */
      wm_test_autorun_revert_action_set(nullptr, nullptr);

      if (params->checkpoint_install && (G.fileflags & G_FILE_NO_UI)) {
        /* Private Restore retains these actual WorkSpaces and tool references. Their runtime
         * contains values/strings, not pointers into the replaced Main. Keep it usable for
         * an immediate brush stroke; clearing it here would require a later redraw to rebuild
         * it. Rebind areas to the restored modes without invoking tool activation callbacks. */
        WM_toolsystem_refresh_screen_all(bmain);
      }
      else {
        /* Ordinary file loads initialize tool runtimes through screen initialization. */
        WM_toolsystem_init(C);
      }
      if (!wm_checkpoint_read_post_live(C, *params) && params->checkpoint_installed) {
        *params->checkpoint_installed = false;
        return;
      }
    }
  }
}

static void file_read_reports_finalize(BlendFileReadReport *bf_reports);

char wm_checkpoint_read_unsaved = 0;

bool WM_checkpoint_restore(bContext *C,
                           BlendFileData *prepared_base,
                           const char *logical_path,
                           FunctionRef<bool(Main &, WMCheckpointContentScope)> validate_source,
                           FunctionRef<bool(Main &)> validate_after_load_post,
                           FunctionRef<bool(Main &, CheckpointCaptureOwner *)> initialize_runtime,
                           FunctionRef<bool(Main &, CheckpointCaptureOwner *)> install,
                           FunctionRef<bool(Main &, CheckpointCaptureOwner *)> preserve_callback_edits,
                           FunctionRef<void()> end_runtime,
                           ReportList *reports,
                           bool *r_replaced,
                           const UndoCaptureScope *one_file_guard,
                           FunctionRef<void()> *one_file_replacing)
{
  if (r_replaced) { *r_replaced = false; }
  /* Angelo: the one gate before the document is replaced (BKE_angelo_document_replacement.hh). */
  if (!blender::bke::document_replacement_admit(reports)) {
    if (prepared_base) {
      BLO_blendfiledata_free(prepared_base);
    }
    return false;
  }
  const blender::bke::ScopedDocumentReplacement replacing; /* No holder starts holding while it runs. */
  if (!BLI_thread_is_main() || !prepared_base || !prepared_base->main ||
      prepared_base->main->is_read_invalid || bool(one_file_guard) != bool(one_file_replacing) ||
      (!one_file_guard && BKE_undosys_restore_protects_main()))
  {
    BKE_report(reports, RPT_ERROR, "Restore was refused before replacement: no valid prepared BASE or Undo is busy");
    BLO_blendfiledata_free(prepared_base);
    return false;
  }
  Main *old_main = CTX_data_main(C);
  Main *target_main = prepared_base->main;
  CheckpointCaptureOwner *owner = BKE_undosys_checkpoint_restore_begin(
      old_main, target_main, one_file_guard);
  if (!owner) {
    BKE_report(reports, RPT_ERROR, "Restore was refused before replacement: its native owner could not begin");
    BLO_blendfiledata_free(prepared_base);
    return false;
  }
  /* The window the Restore was asked in: its initial snapshot records that window's scene, though
   * the file read sets the context to the first window before publishing it (angelo_undo.cc). */
  BKE_undosys_checkpoint_restore_window_set(owner, CTX_wm_window(C));
  struct OwnerEnd {
    bContext *context;
    Main *target;
    CheckpointCaptureOwner *&owner;
    FunctionRef<bool(Main &, CheckpointCaptureOwner *)> preserve;
    FunctionRef<void()> end_runtime;
    ReportList *reports;
    bool finished = false;
    bool preserved = true;
    bool finish()
    {
      if (finished) { return preserved; }
      finished = true;
      /* A driver/native operation can write after its callback returns. Preserve only once
       * that entire phase has unwound, while the target lease and cold witnesses still live.
       * Identity/owner validation precedes any cached Main dereference, even on failure. */
      if (CTX_data_main(context) == target && G_MAIN == target &&
          BKE_undosys_checkpoint_capture_validate(owner) && !preserve(*target, owner)) {
        preserved = false;
        BKE_report(reports, RPT_ERROR, "Callback-edited Sculpt state could not be preserved after Restore refusal");
      }
      return preserved;
    }
    ~OwnerEnd()
    {
      finish();
      /* Also retire after an identity refusal that bypassed preservation. The capsule may
       * outlive this call, but its evaluation hook must not retain this owner or reports. */
      end_runtime();
      BKE_undosys_checkpoint_capture_end(owner);
    }
  } owner_end{C, target_main, owner, preserve_callback_edits, end_runtime, reports};
  BKE_callback_exec_string(old_main, logical_path, BKE_CB_EVT_LOAD_PRE);
  if (CTX_data_main(C) != old_main || !BKE_undosys_checkpoint_capture_validate(owner)) {
    BKE_report(reports, RPT_ERROR, "Restore was refused before replacement: a load handler changed the document");
    BLO_blendfiledata_free(prepared_base);
    return false;
  }
  if (!validate_source(*old_main, WMCheckpointContentScope::Full) ||
      !BKE_undosys_checkpoint_capture_validate(owner)) {
    BKE_report(reports, RPT_ERROR, "Restore was refused before replacement: the document no longer matches its safety capture");
    BLO_blendfiledata_free(prepared_base);
    return false;
  }
  BlendFileReadParams params{};
  params.skip_flags = BLO_READ_SKIP_USERDEF;
  BlendFileReadReport read_report{};
  read_report.reports = reports;
  read_report.duration.whole = BLI_time_now_seconds();
  /* The post-teardown check can accept changes only to exact UI owners that the immediately
   * following no-UI read retains. Restore the mode bit on pre-replacement refusal. */
  const bool had_no_ui = (G.fileflags & G_FILE_NO_UI) != 0;
  G.fileflags |= G_FILE_NO_UI;
  wm_file_read_pre(true, false);
  BLF_reset_fonts();
  auto live_source_fn = [&]() {
    return CTX_data_main(C) == old_main && G_MAIN == old_main &&
           BKE_undosys_checkpoint_capture_validate(owner);
  };
  auto content_source_fn = [&]() {
    return live_source_fn() && validate_source(*old_main, WMCheckpointContentScope::RetainedUI) && live_source_fn() &&
           BKE_undosys_checkpoint_restore_retire_history(owner);
  };
  FunctionRef<bool()> live_source = live_source_fn, content_source = content_source_fn;
  BlendFileReadWMSetupData *setup = wm_file_read_setup_wm_init(C, old_main, false, &live_source, &content_source);
  if (!setup) {
    BKE_report(reports, RPT_ERROR, "Restore was refused before replacement: the window teardown check failed");
    if (!had_no_ui) { G.fileflags &= ~G_FILE_NO_UI; }
    BLO_blendfiledata_free(prepared_base);
    file_read_reports_finalize(&read_report);
    return false;
  }
  /* Private recovery never loads UI or runs embedded scripts. Existing LOAD_POST still runs
   * before drivers, as the ordinary reader contract requires. */
  G.fileflags = (G.fileflags | G_FILE_NO_UI) & ~G_FILE_RECOVER_READ;
  G.f &= ~G_FLAG_SCRIPT_AUTOEXEC;
  /* From here the previous document is freed: any later failure is a partial Restore. */
  if (one_file_replacing) { (*one_file_replacing)(); }
  if (r_replaced) { *r_replaced = true; }
  BKE_blendfile_read_setup_readfile(C, prepared_base, &params, setup, &read_report, false, nullptr);
  Main *main = CTX_data_main(C);
  if (!main || main != G_MAIN || main != target_main) {
    file_read_reports_finalize(&read_report);
    return false;
  }
  /* Stack association is prepared only in our installed live Main before taking the new
   * immutable WM observation. No callback runs between this controlled setup and rebase. */
  for (wmWindowManager &wm : main->wm) {
    if (!wm.runtime) { file_read_reports_finalize(&read_report); return false; }
    if (!wm.runtime->undo_stack) { wm.runtime->undo_stack = BKE_undosys_stack_create(); }
  }
  if (!BKE_undosys_checkpoint_restore_rebase(owner, main)) {
    file_read_reports_finalize(&read_report);
    return false;
  }
  wm_file_read_setup_wm_finalize(C, main, setup);
  if (CTX_data_main(C) != target_main || G_MAIN != target_main ||
      !BKE_undosys_checkpoint_capture_validate(owner)) {
    file_read_reports_finalize(&read_report);
    return false;
  }
  G.f &= ~G_FLAG_SCRIPT_AUTOEXEC;
  WM_check(C);
  if (CTX_data_main(C) != target_main || !BKE_undosys_checkpoint_capture_validate(owner)) {
    file_read_reports_finalize(&read_report);
    return false;
  }
  if (!initialize_runtime(*main, owner) || !BKE_undosys_checkpoint_capture_validate(owner)) {
    file_read_reports_finalize(&read_report);
    return false;
  }
  bool installed = false;
  wmFileReadPost_Params post{};
  post.use_data = true;
  post.success = true;
  post.checkpoint_install = &install;
  post.checkpoint_validate = &validate_after_load_post;
  post.checkpoint_installed = &installed;
  post.checkpoint_owner = owner;
  post.checkpoint_main = target_main;
  post.checkpoint_wm = CTX_wm_manager(C);
  wm_file_read_post(C, logical_path, &post);
  read_report.duration.whole = BLI_time_now_seconds() - read_report.duration.whole;
  file_read_reports_finalize(&read_report);
  if (!installed) {
    BKE_report(reports, RPT_ERROR, "The checkpoint BASE was installed but Sculpt runtime restoration failed");
  }
  const bool preserved = owner_end.finish();
  const bool complete = installed && preserved && BKE_undosys_checkpoint_restore_complete(owner);
  /* The document holds Sculpt state that its private BASE file does not (the installed
   * companion, or a partial install). Mark it modified now; its ND_FILEREAD notifier keeps it so
   * (wm_checkpoint_read_unsaved). Quit then prompts and auto-save writes it, since
   * wm_autosave_write_try skips a saved document. */
  WM_file_tag_modified();
  return complete;
}

static void wm_read_callback_pre_wrapper(bContext *C, const char *filepath)
{
  Main *bmain = CTX_data_main(C);
  /* NOTE: either #BKE_CB_EVT_LOAD_POST or #BKE_CB_EVT_LOAD_POST_FAIL must run.
   * Runs at the end of this function, don't return beforehand. */
  {
    /* Angelo: a load_pre handler never replaces the document this read is about to replace. */
    const bke::angelo::DocumentResumeScope resume_scope;
    BKE_callback_exec_string(bmain, filepath, BKE_CB_EVT_LOAD_PRE);
  }

  /* Auto save (if enabled) the project config and then see if we should load in a
   * new project if the project root path has changed.
   */
  BKE_blender_project_config_autosave(bmain);
  BKE_blender_project_refresh(bmain, filepath);

  /* The function above switch to the project of the new file, immediately update
   * color management to match as blend file read needs the project config. */
  IMB_colormanagement_project_read_post(bmain);
}

static void wm_read_callback_post_wrapper(bContext *C, const char *filepath, const bool success)
{
  Main *bmain = CTX_data_main(C);
  /* Temporarily set the window context as this was once supported, see: #107759.
   * If the window is already set, don't change it. */
  bool has_window = CTX_wm_window(C) != nullptr;
  if (!has_window) {
    wmWindowManager *wm = bmain->wm.first();
    wmWindow *win = wm->windows.first();
    CTX_wm_window_set(C, win);
  }

  /* On success: #BKE_CB_EVT_LOAD_POST runs from #wm_file_read_post. */
  if (success == false) {
    BKE_callback_exec_string(bmain, filepath, BKE_CB_EVT_LOAD_POST_FAIL);
  }

  /* This function should leave the window null when the function entered. */
  if (!has_window) {
    CTX_wm_window_set(C, nullptr);
  }
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Read Main Blend-File API
 * \{ */

static void file_read_reports_finalize(BlendFileReadReport *bf_reports)
{
  double duration_whole_minutes, duration_whole_seconds;
  double duration_libraries_minutes, duration_libraries_seconds;
  double duration_lib_override_minutes, duration_lib_override_seconds;
  double duration_lib_override_resync_minutes, duration_lib_override_resync_seconds;
  double duration_lib_override_recursive_resync_minutes,
      duration_lib_override_recursive_resync_seconds;

  BLI_math_time_seconds_decompose(bf_reports->duration.whole,
                                  nullptr,
                                  nullptr,
                                  &duration_whole_minutes,
                                  &duration_whole_seconds,
                                  nullptr);
  BLI_math_time_seconds_decompose(bf_reports->duration.libraries,
                                  nullptr,
                                  nullptr,
                                  &duration_libraries_minutes,
                                  &duration_libraries_seconds,
                                  nullptr);
  BLI_math_time_seconds_decompose(bf_reports->duration.lib_overrides,
                                  nullptr,
                                  nullptr,
                                  &duration_lib_override_minutes,
                                  &duration_lib_override_seconds,
                                  nullptr);
  BLI_math_time_seconds_decompose(bf_reports->duration.lib_overrides_resync,
                                  nullptr,
                                  nullptr,
                                  &duration_lib_override_resync_minutes,
                                  &duration_lib_override_resync_seconds,
                                  nullptr);
  BLI_math_time_seconds_decompose(bf_reports->duration.lib_overrides_recursive_resync,
                                  nullptr,
                                  nullptr,
                                  &duration_lib_override_recursive_resync_minutes,
                                  &duration_lib_override_recursive_resync_seconds,
                                  nullptr);

  CLOG_INFO(
      &LOG, "Blender file read in %.0fm%.2fs", duration_whole_minutes, duration_whole_seconds);
  CLOG_INFO(&LOG,
            " * Loading libraries: %.0fm%.2fs",
            duration_libraries_minutes,
            duration_libraries_seconds);
  CLOG_INFO(&LOG,
            " * Applying overrides: %.0fm%.2fs",
            duration_lib_override_minutes,
            duration_lib_override_seconds);
  CLOG_INFO(&LOG,
            " * Resyncing overrides: %.0fm%.2fs (%d root overrides), including recursive "
            "resyncs: %.0fm%.2fs)",
            duration_lib_override_resync_minutes,
            duration_lib_override_resync_seconds,
            bf_reports->count.resynced_lib_overrides,
            duration_lib_override_recursive_resync_minutes,
            duration_lib_override_recursive_resync_seconds);

  if (bf_reports->resynced_lib_overrides_libraries_count != 0) {
    for (LinkNode *node_lib = bf_reports->resynced_lib_overrides_libraries; node_lib != nullptr;
         node_lib = node_lib->next)
    {
      Library *library = static_cast<Library *>(node_lib->link);
      BKE_reportf(bf_reports->reports,
                  RPT_INFO,
                  "Library \"%s\" needs overrides resync",
                  library->filepath);
    }
  }

  if (bf_reports->count.missing_libraries != 0 || bf_reports->count.missing_linked_id != 0) {
    BKE_reportf(bf_reports->reports,
                RPT_WARNING,
                "%d libraries and %d linked data-blocks are missing (including %d ObjectData), "
                "please check the Info and Outliner editors for details",
                bf_reports->count.missing_libraries,
                bf_reports->count.missing_linked_id,
                bf_reports->count.missing_obdata);
  }
  else {
    if (bf_reports->count.missing_obdata != 0) {
      CLOG_WARN(&LOG,
                "%d local ObjectData are reported to be missing, this should never happen",
                bf_reports->count.missing_obdata);
    }
  }

  if (bf_reports->resynced_lib_overrides_libraries_count != 0) {
    BKE_reportf(bf_reports->reports,
                RPT_WARNING,
                "%d libraries have overrides needing resync (auto resynced in %.0fm%.2fs), "
                "please check the Info editor for details",
                bf_reports->resynced_lib_overrides_libraries_count,
                duration_lib_override_recursive_resync_minutes,
                duration_lib_override_recursive_resync_seconds);
  }

  if (bf_reports->count.proxies_to_lib_overrides_success != 0 ||
      bf_reports->count.proxies_to_lib_overrides_failures != 0)
  {
    BKE_reportf(bf_reports->reports,
                RPT_WARNING,
                // app-name: history of Blender's file format: proxies were removed in a Blender release
                "Proxies have been removed from Blender (%d proxies were automatically converted "
                "to library overrides, %d proxies could not be converted and were cleared). "
                "Consider re-saving any library .blend file with the newest Blender version",
                bf_reports->count.proxies_to_lib_overrides_success,
                bf_reports->count.proxies_to_lib_overrides_failures);
  }

  if (bf_reports->count.sequence_strips_skipped != 0) {
    BKE_reportf(bf_reports->reports,
                RPT_ERROR,
                "%d sequence strips were not read because they were in a channel larger than %d",
                bf_reports->count.sequence_strips_skipped,
                seq::MAX_CHANNELS);
  }

  BLI_linklist_free(bf_reports->resynced_lib_overrides_libraries, nullptr);
  bf_reports->resynced_lib_overrides_libraries = nullptr;

  if (bf_reports->pre_animato_file_loaded) {
    BKE_report(
        bf_reports->reports,
        RPT_WARNING,
        "Loaded a pre-2.50 blend file, animation data has not been loaded. Open & save the file "
        "with Blender v4.5 to convert animation data.");
  }
}

/* Saving while Preparing would serialize an unfinished Undo. A nested Save during checkpoint
 * preparation would reenter its image/PRE preparation before the capture is complete. */
static bool wm_save_restore_admit(ReportList *reports)
{
  const UndoRestorePhase phase = BKE_undosys_restore_phase();
  if (phase == UndoRestorePhase::Preparing) {
    BKE_report(reports, RPT_ERROR, BKE_undosys_restore_refusal_message());
    return false;
  }
  if (phase == UndoRestorePhase::Checkpoint) {
    BKE_report(
        reports, RPT_ERROR, "Finish the current checkpoint preparation before saving again");
    return false;
  }
  return true;
}

/** An undo restore protects Main (an operation that only reads or writes settings). */
static bool wm_file_undo_restore_admit(ReportList *reports)
{
  /* Angelo: the one gate before the document is replaced (BKE_angelo_document_replacement.hh). */
  if (!blender::bke::document_replacement_admit(reports)) {
    return false;
  }
  if (BKE_undosys_restore_protects_main()) {
    BKE_report(reports, RPT_ERROR, BKE_undosys_restore_refusal_message());
    return false;
  }
  return true;
}

static bool wm_file_restore_admit(ReportList *reports)
{
  return wm_file_undo_restore_admit(reports);
}

bool WM_file_read(bContext *C,
                  const char *filepath,
                  const bool use_scripts_autoexec_check,
                  ReportList *reports,
                  const FileIdentity *angelo_expected)
{
  if (!wm_file_restore_admit(reports)) {
    return false;
  }
  /* Angelo: no holder starts holding while this read runs (its load_pre handlers included). */
  const blender::bke::ScopedDocumentReplacement replacing;
#ifdef WITH_PYTHON
  BPY_angelo_guard_connections_ready(); /* The start snapshot first: the document's paths may connect shares. */
#endif
  /* Assume automated tasks with background, don't write recent file list. */
  const bool do_history_file_update = (G.background == false) &&
                                      (CTX_wm_manager(C)->op_undo_depth == 0);
  bool success = false;

  const bool use_data = true;
  const bool use_userdef = false;

  /* NOTE: a matching #wm_read_callback_post_wrapper must be called. */
  wm_read_callback_pre_wrapper(C, filepath);

  Main *bmain = CTX_data_main(C);

  /* So we can get the error message. */
  errno = 0;

  WM_cursor_wait(true);

  /* First try to append data from exotic file formats. */
  /* It throws error box when file doesn't exist and returns -1. */
  /* NOTE(ton): it should set some error message somewhere. */
  const int retval = wm_read_exotic(filepath, angelo_expected);

  /* We didn't succeed, now try to read Blender file. */
  if (retval == BKE_READ_EXOTIC_OK_BLEND) {
    BlendFileReadParams params{};
    params.angelo_expected = angelo_expected;
    params.is_startup = false;
    /* Loading preferences when the user intended to load a regular file is a security
     * risk, because the excluded path list is also loaded. Further it's just confusing
     * if a user loads a file and various preferences change. */
    params.skip_flags = BLO_READ_SKIP_USERDEF;

    BlendFileReadReport bf_reports{};
    bf_reports.reports = reports;
    bf_reports.duration.whole = BLI_time_now_seconds();
    BlendFileData *bfd = BKE_blendfile_read(filepath, &params, &bf_reports);
    if (bfd != nullptr) {
      wm_file_read_pre(use_data, use_userdef);

      /* Close any user-loaded fonts. */
      BLF_reset_fonts();

      /* Put WM into a stable state for post-readfile processes (kill jobs, removes event handlers,
       * message bus, and so on). */
      BlendFileReadWMSetupData *wm_setup_data = wm_file_read_setup_wm_init(C, bmain, false);

      /* This flag is initialized by the operator but overwritten on read.
       * need to re-enable it here else drivers and registered scripts won't work. */
      const int G_f_orig = G.f;

      /* Frees the current main and replaces it with the new one read from file. */
      BKE_blendfile_read_setup_readfile(
          C, bfd, &params, wm_setup_data, &bf_reports, false, nullptr);
      bmain = CTX_data_main(C);

      /* Finalize handling of WM, using the read WM and/or the current WM depending on things like
       * whether the UI is loaded from the .blend file or not, etc. */
      wm_file_read_setup_wm_finalize(C, bmain, wm_setup_data);

      if (G.f != G_f_orig) {
        const int flags_keep = G_FLAG_ALL_RUNTIME;
        G.f &= G_FLAG_ALL_READFILE;
        G.f = (G.f & ~flags_keep) | (G_f_orig & flags_keep);
      }

      /* Set by the `use_scripts` property on file load.
       * If this was not set, then it should be calculated based on the file-path.
       * Note that this uses `bmain->filepath` and not `filepath`, necessary when
       * recovering the last session, where the file-path can be #BLENDER_QUIT_FILE. */
      if (use_scripts_autoexec_check) {
        WM_file_autoexec_init(bmain->filepath);
      }

      WM_check(C); /* Opens window(s), checks keymaps. */

      if (do_history_file_update) {
        wm_history_file_update();
        BKE_blender_project_recent_update(CTX_data_main(C));
      }

      wmFileReadPost_Params read_file_post_params{};
      read_file_post_params.use_data = use_data;
      read_file_post_params.use_userdef = use_userdef;
      read_file_post_params.is_startup_file = false;
      read_file_post_params.is_factory_startup = false;
      read_file_post_params.reset_app_template = false;
      read_file_post_params.success = true;
      read_file_post_params.is_alloc = false;
      wm_file_read_post(C, filepath, &read_file_post_params);

      bf_reports.duration.whole = BLI_time_now_seconds() - bf_reports.duration.whole;
      file_read_reports_finalize(&bf_reports);

      success = true;
    }
  }
#if 0
  else if (retval == BKE_READ_EXOTIC_OK_OTHER) {
    BKE_undo_write(C, "Import file");
  }
#endif
  else if (retval == BKE_READ_EXOTIC_FAIL_OPEN) {
    BKE_reportf(reports,
                RPT_ERROR,
                "Cannot read file \"%s\": %s",
                filepath,
                errno ? strerror(errno) : RPT_("unable to open the file"));
  }
  else if (retval == WM_READ_EXOTIC_NOT_CHECKED) {
    BKE_reportf(reports,
                RPT_ERROR,
                "Cannot read file \"%s\": it is not the file that was checked",
                filepath);
  }
  else if (retval == BKE_READ_EXOTIC_FAIL_FORMAT) {
    BKE_reportf(reports, RPT_ERROR, "File format is not supported in file \"%s\"", filepath);
  }
  else if (retval == BKE_READ_EXOTIC_FAIL_PATH) {
    BKE_reportf(reports, RPT_ERROR, "File path \"%s\" invalid", filepath);
  }
  else {
    BKE_reportf(reports, RPT_ERROR, "Unknown error loading \"%s\"", filepath);
    BLI_assert_msg(0, "invalid 'retval'");
  }

  /* NOTE: even if the file fails to load, keep the file in the "Recent Files" list.
   * This is done because failure to load could be caused by the file-system being
   * temporarily offline, see: #127825. */

  WM_cursor_wait(false);

  wm_read_callback_post_wrapper(C, filepath, success);

  BLI_assert(BKE_main_namemap_validate(*CTX_data_main(C)));

  return success;
}

bool WM_file_read_project(bContext *C, const char *filepath, ReportList *reports)
{
  const std::string project_root_path = BKE_is_path_inside_blender_project(filepath);

  if (project_root_path.empty()) {
    BKE_reportf(
        reports, RPT_ERROR, "Could not find a project within the specified path: %s", filepath);
    return false;
  }

  /* Initialize project before blend file, so it is taken into account. */
  if (!BKE_blender_project_init_from_root_path(CTX_data_main(C), project_root_path)) {
    BKE_reportf(
        reports, RPT_ERROR, "Failed to load project from path: %s", project_root_path.c_str());
    return false;
  }

  /* Read the startup file again with project configuration applied. */
  wmHomeFileRead_Params read_homefile_params{};
  read_homefile_params.use_data = true;
  read_homefile_params.use_userdef = false;
  read_homefile_params.use_factory_settings = G.factory_startup;
  read_homefile_params.app_template_override = WM_init_state_app_template_get();
  wm_homefile_read(C, &read_homefile_params, reports);

  if (!G.background) {
    BKE_blender_project_recent_update(CTX_data_main(C));
  }

  return true;
}

static struct {
  char app_template[64];
  bool override;
} wm_init_state_app_template = {{0}};

void WM_init_state_app_template_set(const char *app_template)
{
  if (app_template) {
    STRNCPY(wm_init_state_app_template.app_template, app_template);
    wm_init_state_app_template.override = true;
  }
  else {
    wm_init_state_app_template.app_template[0] = '\0';
    wm_init_state_app_template.override = false;
  }
}

const char *WM_init_state_app_template_get()
{
  return wm_init_state_app_template.override ? wm_init_state_app_template.app_template : nullptr;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Read Startup & Preferences Blend-File API
 * \{ */

bool wm_homefile_read_ex(bContext *C,
                         const wmHomeFileRead_Params *params_homefile,
                         ReportList *reports,
                         wmFileReadPost_Params **r_params_file_read_post)
{
  if (!wm_file_restore_admit(reports)) {
    return false;
  }
  const blender::bke::ScopedDocumentReplacement replacing; /* Angelo: no holder starts holding while it runs. */
  /* NOTE: unlike #WM_file_read, don't set the wait cursor when reading the home-file.
   * While technically both are reading a file and could use the wait cursor,
   * avoid doing so for the following reasons.
   *
   * - When loading blend with a file (command line or external file browser)
   *   the home-file is read before the file being loaded.
   *   Toggling the wait cursor twice causes the cursor to flicker which looks like a glitch.
   * - In practice it's not that useful as users tend not to set scenes with slow loading times
   *   as their startup.
   */

/* UNUSED, keep as this may be needed later & the comment below isn't self evident. */
#if 0
  /* Context does not always have valid main pointer here. */
  Main *bmain = G_MAIN;
#endif
  bool success = false;

  /* May be enabled, when the user configuration doesn't exist. */
  const bool use_data = params_homefile->use_data;
  const bool use_userdef = params_homefile->use_userdef;
  bool use_factory_settings = params_homefile->use_factory_settings;
  /* Currently this only impacts preferences as it doesn't make much sense to keep the default
   * startup open in the case the app-template doesn't happen to define its own startup.
   * Unlike preferences where we might want to only reset the app-template part of the preferences
   * so as not to reset the preferences for all other Blender instances, see: #96427. */
  const bool use_factory_settings_app_template_only =
      params_homefile->use_factory_settings_app_template_only;
  const bool use_empty_data = params_homefile->use_empty_data;
  const char *filepath_startup_override = params_homefile->filepath_startup_override;
  const char *app_template_override = params_homefile->app_template_override;

  bool filepath_startup_is_factory = true;
  char filepath_startup[FILE_MAX];
  char filepath_userdef[FILE_MAX];

  /* When 'app_template' is set:
   * `{BLENDER_USER_CONFIG}/{app_template}`. */
  char app_template_system[FILE_MAX];
  /* When 'app_template' is set:
   * `{BLENDER_SYSTEM_SCRIPTS}/startup/bl_app_templates_system/{app_template}`. */
  char app_template_config[FILE_MAX];

  eBLOReadSkip skip_flags = eBLOReadSkip(0);

  if (use_data == false) {
    skip_flags |= BLO_READ_SKIP_DATA;
  }
  if (use_userdef == false) {
    skip_flags |= BLO_READ_SKIP_USERDEF;
  }

  /* True if we load startup.blend from memory
   * or use app-template startup.blend which the user hasn't saved. */
  bool is_factory_startup = true;

  const char *app_template = nullptr;
  bool update_defaults = false;

  /* Current Main is not always available in context here. */
  Main *bmain = G_MAIN;

  if (filepath_startup_override != nullptr) {
    /* Pass. */
  }
  else if (app_template_override) {
    /* This may be clearing the current template by setting to an empty string. */
    app_template = app_template_override;
  }
  else if (!use_factory_settings && U.app_template[0]) {
    app_template = U.app_template;
  }

  const bool reset_app_template = ((!app_template && U.app_template[0]) ||
                                   (app_template && !STREQ(app_template, U.app_template)));

  /* Options exclude each other. */
  BLI_assert((use_factory_settings && filepath_startup_override) == 0);

  SET_FLAG_FROM_TEST(G.f,
                     G.autoexec_override.value_or((U.flag & USER_SCRIPT_AUTOEXEC_DISABLE) == 0),
                     G_FLAG_SCRIPT_AUTOEXEC);

  if (use_data) {
    if (reset_app_template) {
      /* Always load UI when switching to another template. */
      G.fileflags &= ~G_FILE_NO_UI;
    }
  }

  if (use_userdef || reset_app_template) {
#ifdef WITH_PYTHON
    /* This only runs once Blender has already started. */
    if (!params_homefile->is_first_time) {
      BLI_assert(CTX_py_init_get(C));
      /* This is restored by 'wm_file_read_post', disable before loading any preferences
       * so an add-on can read their own preferences when un-registering,
       * and use new preferences if/when re-registering, see #67577.
       *
       * Note that this fits into 'wm_file_read_pre' function but gets messy
       * since we need to know if 'reset_app_template' is true. */
      const char *imports[] = {"addon_utils", nullptr};
      BPY_run_string_eval(C, imports, "addon_utils.disable_all()");
    }
#endif /* WITH_PYTHON */
  }

  if (use_data) {
    /* NOTE: a matching #wm_read_callback_post_wrapper must be called.
     * This runs from #wm_homefile_read_post. */
    wm_read_callback_pre_wrapper(C, "");
  }

  /* For regular file loading this only runs after the file is successfully read.
   * In the case of the startup file, the in-memory startup file is used as a fallback
   * so we know this will work if all else fails. */
  wm_file_read_pre(use_data, use_userdef);

  BlendFileReadWMSetupData *wm_setup_data = nullptr;
  if (use_data) {
    /* Put WM into a stable state for post-readfile processes (kill jobs, removes event handlers,
     * message bus, and so on). */
    wm_setup_data = wm_file_read_setup_wm_init(C, bmain, true);
  }

  filepath_startup[0] = '\0';
  filepath_userdef[0] = '\0';
  app_template_system[0] = '\0';
  app_template_config[0] = '\0';

  const std::optional<std::string> cfgdir = BKE_appdir_folder_id(BLENDER_USER_CONFIG, nullptr);
  if (!use_factory_settings) {
    if (cfgdir.has_value()) {
      BLI_path_join(
          filepath_startup, sizeof(filepath_startup), cfgdir->c_str(), BLENDER_STARTUP_FILE);
      filepath_startup_is_factory = false;
      if (use_userdef) {
        BLI_path_join(
            filepath_userdef, sizeof(filepath_startup), cfgdir->c_str(), BLENDER_USERPREF_FILE);
      }
    }
    else {
      use_factory_settings = true;
    }

    if (filepath_startup_override) {
      STRNCPY(filepath_startup, filepath_startup_override);
      filepath_startup_is_factory = false;
    }
  }

  /* Load preferences before `startup.blend`. */
  if (use_userdef) {
    if (use_factory_settings_app_template_only) {
      /* Use the current preferences as-is (only load in the app_template preferences). */
      skip_flags |= BLO_READ_SKIP_USERDEF;
    }
    else if (!use_factory_settings && BLI_exists(filepath_userdef)) {
      UserDef *userdef = BKE_blendfile_userdef_read(filepath_userdef, nullptr);
      if (userdef != nullptr) {
        CLOG_INFO(&LOG, "Read prefs: \"%s\"", filepath_userdef);

        BKE_blender_userdef_data_set_and_free(userdef);
        userdef = nullptr;

        skip_flags |= BLO_READ_SKIP_USERDEF;
      }
    }
  }

  /* Open last project on startup. */
  if (params_homefile->is_first_time && use_data && wm_init_last_project_on_startup(bmain)) {
    IMB_colormanagement_project_read_post(bmain);
  }

  if ((app_template != nullptr) && (app_template[0] != '\0')) {
    if (!BKE_appdir_app_template_id_search(
            app_template, app_template_system, sizeof(app_template_system)))
    {
      /* Can safely continue with code below, just warn it's not found. */
      BKE_reportf(reports, RPT_WARNING, "Application Template \"%s\" not found", app_template);
    }

    /* Insert template name into startup file. */

    /* Note that the path is being set even when `use_factory_settings == true`
     * this is done so we can load a templates factory-settings. */
    if (!use_factory_settings && cfgdir.has_value()) {
      BLI_path_join(
          app_template_config, sizeof(app_template_config), cfgdir->c_str(), app_template);
      BLI_path_join(
          filepath_startup, sizeof(filepath_startup), app_template_config, BLENDER_STARTUP_FILE);
      filepath_startup_is_factory = false;
      if (BLI_access(filepath_startup, R_OK) != 0) {
        filepath_startup[0] = '\0';
      }
    }
    else {
      filepath_startup[0] = '\0';
    }

    if (filepath_startup[0] == '\0') {
      BLI_path_join(
          filepath_startup, sizeof(filepath_startup), app_template_system, BLENDER_STARTUP_FILE);
      filepath_startup_is_factory = true;

      /* Update defaults only for system templates. */
      update_defaults = true;
    }
  }

  if (!use_factory_settings || (filepath_startup[0] != '\0')) {
    if (BLI_access(filepath_startup, R_OK) == 0) {
#ifdef WITH_PYTHON
      BPY_angelo_guard_connections_ready(); /* The start snapshot first: the file's paths may connect shares. */
#endif
      BlendFileReadParams params{};
      params.is_startup = true;
      params.is_factory_settings = use_factory_settings;
      params.skip_flags = skip_flags | BLO_READ_SKIP_USERDEF;
      BlendFileReadReport bf_reports{};
      bf_reports.reports = reports;
      BlendFileData *bfd = BKE_blendfile_read(filepath_startup, &params, &bf_reports);

      if (bfd != nullptr) {
        CLOG_INFO(&LOG, "Read startup: \"%s\"", filepath_startup);

        /* Frees the current main and replaces it with the new one read from file. */
        BKE_blendfile_read_setup_readfile(C,
                                          bfd,
                                          &params,
                                          wm_setup_data,
                                          &bf_reports,
                                          update_defaults && use_data,
                                          app_template);
        success = true;
        bmain = CTX_data_main(C);
      }
    }
    if (success) {
      is_factory_startup = filepath_startup_is_factory;
    }
  }

  if (use_userdef) {
    if ((skip_flags & BLO_READ_SKIP_USERDEF) == 0) {
      UserDef *userdef_default = BKE_blendfile_userdef_from_defaults();
      BKE_blender_userdef_data_set_and_free(userdef_default);
      skip_flags |= BLO_READ_SKIP_USERDEF;
    }
  }

  if (success == false && filepath_startup_override && reports) {
    /* We can not return from here because wm is already reset. */
    BKE_reportf(reports, RPT_ERROR, "Could not read \"%s\"", filepath_startup_override);
  }

  bool loaded_factory_settings = false;
  if (success == false) {
    BlendFileReadParams read_file_params{};
    read_file_params.is_startup = true;
    read_file_params.is_factory_settings = use_factory_settings;
    read_file_params.skip_flags = skip_flags;
    BlendFileData *bfd = BKE_blendfile_read_from_memory(
        datatoc_startup_blend, datatoc_startup_blend_size, &read_file_params, nullptr);
    if (bfd != nullptr) {
      BlendFileReadReport read_report{};
      /* Frees the current main and replaces it with the new one read from file. */
      BKE_blendfile_read_setup_readfile(
          C, bfd, &read_file_params, wm_setup_data, &read_report, true, nullptr);
      success = true;
      loaded_factory_settings = true;
      bmain = CTX_data_main(C);
    }
  }

  if (use_empty_data) {
    BKE_blendfile_read_make_empty(C);
  }

  /* Load template preferences,
   * unlike regular preferences we only use some of the settings,
   * see: #BKE_blender_userdef_set_app_template. */
  if (app_template_system[0] != '\0') {
    char temp_path[FILE_MAX];
    temp_path[0] = '\0';
    if (!use_factory_settings) {
      BLI_path_join(temp_path, sizeof(temp_path), app_template_config, BLENDER_USERPREF_FILE);
      if (BLI_access(temp_path, R_OK) != 0) {
        temp_path[0] = '\0';
      }
    }

    if (temp_path[0] == '\0') {
      BLI_path_join(temp_path, sizeof(temp_path), app_template_system, BLENDER_USERPREF_FILE);
    }

    if (use_userdef) {
      UserDef *userdef_template = nullptr;
      /* Just avoids missing file warning. */
      if (BLI_exists(temp_path)) {
        userdef_template = BKE_blendfile_userdef_read(temp_path, nullptr);
        if (userdef_template) {
          CLOG_INFO(&LOG, "Read prefs from app-template: \"%s\"", temp_path);
        }
      }
      if (userdef_template == nullptr) {
        /* We need to have preferences load to overwrite preferences from previous template. */
        userdef_template = BKE_blendfile_userdef_from_defaults();
      }
      if (userdef_template) {
        BKE_blender_userdef_app_template_data_set_and_free(userdef_template);
        userdef_template = nullptr;
      }
    }
  }

  if (app_template_override) {
    STRNCPY(U.app_template, app_template_override);
  }

  if (use_userdef) {
    /* Check userdef before open window, keymaps etc. */
    wm_init_userdef(bmain);
  }

  if (use_data) {
    /* Finalize handling of WM, using the read WM and/or the current WM depending on things like
     * whether the UI is loaded from the .blend file or not, etc. */
    wm_setup_data->is_factory_startup = loaded_factory_settings;
    wm_file_read_setup_wm_finalize(C, bmain, wm_setup_data);
  }

  if (use_userdef) {
    /* Clear keymaps because the current default keymap may have been initialized
     * from user preferences, which have been reset. */
    for (wmWindowManager &wm : bmain->wm) {
      if (wm.runtime->defaultconf) {
        wm.runtime->defaultconf->flag &= ~KEYCONF_INIT_DEFAULT;
      }
    }
  }

  if (use_data) {
    WM_check(C); /* Opens window(s), checks keymaps. */

    BKE_main_blendfile_path_set(bmain, nullptr);
  }

  {
    wmFileReadPost_Params params_file_read_post{};
    params_file_read_post.use_data = use_data;
    params_file_read_post.use_userdef = use_userdef;
    params_file_read_post.is_startup_file = true;
    params_file_read_post.is_factory_startup = is_factory_startup;
    params_file_read_post.is_first_time = params_homefile->is_first_time;

    params_file_read_post.reset_app_template = reset_app_template;

    params_file_read_post.success = success;
    params_file_read_post.is_alloc = false;

    if (r_params_file_read_post == nullptr) {
      wm_homefile_read_post(C, &params_file_read_post);
    }
    else {
      params_file_read_post.is_alloc = true;
      *r_params_file_read_post = MEM_new<wmFileReadPost_Params>(__func__, params_file_read_post);

      /* Match #wm_file_read_post which leaves the window cleared too. */
      CTX_wm_window_set(C, nullptr);
    }
  }
  return true;
}

bool wm_homefile_read(bContext *C,
                      const wmHomeFileRead_Params *params_homefile,
                      ReportList *reports)
{
  return wm_homefile_read_ex(C, params_homefile, reports, nullptr);
}

void wm_homefile_read_post(bContext *C, const wmFileReadPost_Params *params_file_read_post)
{
  const char *filepath = "";
  wm_file_read_post(C, filepath, params_file_read_post);

  if (params_file_read_post->use_data) {
    wm_read_callback_post_wrapper(C, filepath, params_file_read_post->success);
  }

  if (params_file_read_post->is_alloc) {
    MEM_delete(params_file_read_post);
  }
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Blend-File History API
 * \{ */

static bool wm_history_loaded = false;

void wm_history_file_read()
{
  wm_history_loaded = true;
  const std::optional<std::string> cfgdir = BKE_appdir_folder_id(BLENDER_USER_CONFIG, nullptr);
  if (!cfgdir.has_value()) {
    return;
  }

  char filepath[FILE_MAX];
  LinkNode *l;
  int num;

  BLI_path_join(filepath, sizeof(filepath), cfgdir->c_str(), BLENDER_HISTORY_FILE);

  LinkNode *lines = BLI_file_read_as_lines(filepath);

  wm_history_files_free();

  /* Read list of recent opened files from #BLENDER_HISTORY_FILE to memory. */
  for (l = lines, num = 0; l && (num < U.recent_files); l = l->next) {
    const char *line = static_cast<const char *>(l->link);
    /* Don't check if files exist, causes slow startup for remote/external drives. */
    if (line[0]) {
      RecentFile *recent = MEM_new_uninitialized<RecentFile>("RecentFile");
      BLI_addtail(&(G.recent_files), recent);
      recent->filepath = BLI_strdup(line);
      num++;
    }
  }

  BLI_file_free_lines(lines);
}

static void wm_history_file_ensure_loaded()
{
  if (G.background && !wm_history_loaded) {
    wm_history_file_read();
  }
}

static RecentFile *wm_history_file_new(const char *filepath)
{
  RecentFile *recent = MEM_new_uninitialized<RecentFile>("RecentFile");
  recent->filepath = BLI_strdup(filepath);
  return recent;
}

static void wm_history_file_free(RecentFile *recent)
{
  BLI_assert(BLI_findindex(&G.recent_files, recent) != -1);
  MEM_delete(recent->filepath);
  BLI_freelinkN(&G.recent_files, recent);
}

static void wm_history_files_free()
{
  for (RecentFile &recent : G.recent_files.items_mutable()) {
    wm_history_file_free(&recent);
  }
}

static RecentFile *wm_file_history_find(const char *filepath)
{
  return static_cast<RecentFile *>(
      BLI_findstring_ptr(&G.recent_files, filepath, offsetof(RecentFile, filepath)));
}

/**
 * Write #BLENDER_HISTORY_FILE as-is, without checking the environment
 * (that's handled by #wm_history_file_update).
 */
static void wm_history_file_write()
{
  char filepath[FILE_MAX];
  FILE *fp;

  /* Will be nullptr in background mode. */
  const std::optional<std::string> user_config_dir = BKE_appdir_folder_id_create(
      BLENDER_USER_CONFIG, nullptr);
  if (!user_config_dir.has_value()) {
    return;
  }

  BLI_path_join(filepath, sizeof(filepath), user_config_dir->c_str(), BLENDER_HISTORY_FILE);

  fp = BLI_fopen(filepath, "w");
  if (fp) {
    for (RecentFile &recent : G.recent_files) {
      fprintf(fp, "%s\n", recent.filepath);
    }
    fclose(fp);
  }
}

/**
 * Run after saving a file to refresh the #BLENDER_HISTORY_FILE list.
 */
static void wm_history_file_update()
{
  RecentFile *recent;
  const char *blendfile_path = BKE_main_blendfile_path_from_global();

  /* No write history for recovered startup files, nor for a Restore's private working copy. */
  if (blendfile_path[0] == '\0' || WM_angelo_recovery_copy(blendfile_path)) {
    return;
  }

  recent = G.recent_files.first();
  /* Refresh #BLENDER_HISTORY_FILE of recent opened files, when current file was changed. */
  if (!(recent) || (BLI_path_cmp(recent->filepath, blendfile_path) != 0)) {

    recent = wm_file_history_find(blendfile_path);
    if (recent) {
      BLI_remlink(&G.recent_files, recent);
    }
    else {
      RecentFile *recent_next;
      for (recent = static_cast<RecentFile *>(BLI_findlink(&G.recent_files, U.recent_files - 1));
           recent;
           recent = recent_next)
      {
        recent_next = recent->next;
        wm_history_file_free(recent);
      }
      recent = wm_history_file_new(blendfile_path);
    }

    /* Add current file to the beginning of list. */
    BLI_addhead(&(G.recent_files), recent);

    /* Write current file to #BLENDER_HISTORY_FILE. */
    wm_history_file_write();

    /* Also update most recent files on system. */
    const GHOST_ISystemPaths *ghost_system_paths = GHOST_ISystemPaths::get();
    ghost_system_paths->addToSystemRecentFiles(blendfile_path);
  }
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Recent Project Files
 * \{ */

static std::optional<std::string> wm_project_root_path_get(const Main *bmain)
{
  return BKE_blender_project_read_callback(
      bmain, [](const bke::BlenderProject *project) -> std::optional<std::string> {
        if (project == nullptr) {
          return std::nullopt;
        }
        return project->get_root_path();
      });
}

/** Most recently used blend file, to initialize file browsers. */
static std::string wm_recent_filepath_get(const Main *bmain)
{
  wm_history_file_ensure_loaded();
  const std::optional<std::string> root_path = wm_project_root_path_get(bmain);
  if (!root_path) {
    const RecentFile *recent = G.recent_files.first();
    return recent ? recent->filepath : "";
  }

  /* In a project, use a file from the project, or the project directory. */
  for (const RecentFile &recent : G.recent_files) {
    if (BLI_path_contains(root_path->c_str(), recent.filepath)) {
      return recent.filepath;
    }
  }

  char dirpath[FILE_MAX];
  STRNCPY(dirpath, root_path->c_str());
  BLI_path_slash_ensure(dirpath, sizeof(dirpath));
  return dirpath;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Thumbnail Generation: Screen-Shot / Camera View
 *
 * Thumbnail Sizes
 * ===============
 *
 * - `PREVIEW_RENDER_LARGE_HEIGHT * 2` is used to render a large thumbnail,
 *   giving some over-sampling when scaled down:
 *
 * - There are two outputs for this thumbnail:
 *
 *   - An image is saved to the thumbnail cache, sized at #PREVIEW_RENDER_LARGE_HEIGHT.
 *
 *   - A smaller thumbnail is stored in the `.blend` file itself, sized at #BLEN_THUMB_SIZE.
 *     The size is kept small to prevent thumbnails bloating the size of `.blend` files.
 *
 *     The thumbnail will be extracted if the file is shared or the local thumbnail cache
 *     is cleared. see: `blendthumb_extract.cc` for logic that extracts the thumbnail.
 *
 * \{ */

#ifdef USE_THUMBNAIL_FAST_DOWNSCALE
static uint8_t *blend_file_thumb_fast_downscale(const uint8_t *src_rect,
                                                const int src_size[2],
                                                const int dst_size[2])
{
  /* NOTE: this is a faster alternative to #IMBScaleFilter::Box which is
   * especially slow in debug builds, normally debug performance isn't a
   * consideration however it's slow enough to get in the way of development.
   * In release builds this gives ~1.4x speedup. */

  /* Scaling using a box-filter where each box uses an integer-rounded region.
   * Accept a slightly lower quality scale as this is only for thumbnails.
   * In practice the result is visually indistinguishable.
   *
   * Technically the color accumulation *could* overflow (creating some invalid pixels),
   * however this would require the source image to be larger than
   * 65,535 pixels squared (when scaling down to 256x256).
   * As the source input is a screenshot or a small camera render created for the thumbnail,
   * this isn't a concern. */

  BLI_assert(dst_size[0] <= src_size[0] && dst_size[1] <= src_size[1]);
  uint8_t *dst_rect = MEM_new_array_uninitialized<uint8_t>(size_t(4) * dst_size[0] * dst_size[1],
                                                           __func__);

  /* A row, the width of the destination to accumulate pixel values into
   * before writing into the image. */
  uint32_t *accum_row = MEM_new_array_zeroed<uint32_t>(size_t(dst_size[0]) * 4, __func__);

#  ifndef NDEBUG
  /* Assert that samples are calculated correctly. */
  uint64_t sample_count_all = 0;
#  endif

  const uint32_t src_size_x = src_size[0];
  const uint32_t src_size_y = src_size[1];

  const uint32_t dst_size_x = dst_size[0];
  const uint32_t dst_size_y = dst_size[1];
  const uint8_t *src_px = src_rect;

  uint32_t src_y = 0;
  for (uint32_t dst_y = 0; dst_y < dst_size_y; dst_y++) {
    const uint32_t src_y_beg = src_y;
    const uint32_t src_y_end = ((dst_y + 1) * src_size_y) / dst_size_y;
    for (; src_y < src_y_end; src_y++) {
      uint32_t *accum = accum_row;
      uint32_t src_x = 0;
      for (uint32_t dst_x = 0; dst_x < dst_size_x; dst_x++, accum += 4) {
        const uint32_t src_x_end = ((dst_x + 1) * src_size_x) / dst_size_x;
        for (; src_x < src_x_end; src_x++) {
          accum[0] += uint32_t(src_px[0]);
          accum[1] += uint32_t(src_px[1]);
          accum[2] += uint32_t(src_px[2]);
          accum[3] += uint32_t(src_px[3]);
          src_px += 4;
        }
        BLI_assert(src_x == src_x_end);
      }
      BLI_assert(accum == accum_row + (4 * dst_size[0]));
    }

    uint32_t *accum = accum_row;
    uint8_t *dst_px = dst_rect + ((dst_y * dst_size_x) * 4);
    uint32_t src_x_beg = 0;
    const uint32_t span_y = src_y_end - src_y_beg;
    for (uint32_t dst_x = 0; dst_x < dst_size_x; dst_x++) {
      const uint32_t src_x_end = ((dst_x + 1) * src_size_x) / dst_size_x;
      const uint32_t span_x = src_x_end - src_x_beg;

      const uint32_t sample_count = span_x * span_y;
      dst_px[0] = uint8_t(accum[0] / sample_count);
      dst_px[1] = uint8_t(accum[1] / sample_count);
      dst_px[2] = uint8_t(accum[2] / sample_count);
      dst_px[3] = uint8_t(accum[3] / sample_count);
      accum[0] = accum[1] = accum[2] = accum[3] = 0;
      accum += 4;
      dst_px += 4;

      src_x_beg = src_x_end;
#  ifndef NDEBUG
      sample_count_all += sample_count;
#  endif
    }
  }
  BLI_assert(src_px == src_rect + (sizeof(uint8_t[4]) * src_size[0] * src_size[1]));
  BLI_assert(sample_count_all == size_t(src_size[0]) * size_t(src_size[1]));

  MEM_delete(accum_row);
  return dst_rect;
}
#endif /* USE_THUMBNAIL_FAST_DOWNSCALE */

static int2 blend_file_thumb_clamp_size(const int size[2], const int limit)
{
  int2 result;
  if (size[0] > size[1]) {
    result.x = limit;
    result.y = max_ii(1, int((float(size[1]) / float(size[0])) * limit));
  }
  else {
    result.x = max_ii(1, int((float(size[0]) / float(size[1])) * limit));
    result.y = limit;
  }
  return result;
}

/**
 * Screen-shot the active window.
 */
static ImBuf *blend_file_thumb_from_screenshot(bContext *C, BlendThumbnail **r_thumb)
{
  *r_thumb = nullptr;

  wmWindow *win = CTX_wm_window(C);
  if (G.background || (win == nullptr)) {
    return nullptr;
  }

  /* The window to capture should be a main window (without parent). */
  while (win->parent) {
    win = win->parent;
  }

  wmWindowManager *wm = CTX_wm_manager(C);
  int win_size[2];
  /* NOTE: always read from front-buffer as drawing a window can cause problems while saving,
   * even if this means the thumbnail from the screen-shot fails to be created, see: #98462. */
  ImBuf *ibuf = nullptr;

  if (uint8_t *buffer = WM_window_pixels_read_from_frontbuffer(wm, win, win_size)) {
    const int2 thumb_size_2x = blend_file_thumb_clamp_size(win_size, BLEN_THUMB_SIZE * 2);
    const int2 thumb_size = blend_file_thumb_clamp_size(win_size, BLEN_THUMB_SIZE);

#ifdef USE_THUMBNAIL_FAST_DOWNSCALE
    if ((thumb_size_2x[0] <= win_size[0]) && (thumb_size_2x[1] <= win_size[1])) {
      uint8_t *rect_2x = blend_file_thumb_fast_downscale(buffer, win_size, thumb_size_2x);
      uint8_t *rect = blend_file_thumb_fast_downscale(rect_2x, thumb_size_2x, thumb_size);

      MEM_delete(buffer);
      ibuf = IMB_allocFromBufferOwn(rect_2x, nullptr, thumb_size_2x.x, thumb_size_2x.y, 24);

      BlendThumbnail *thumb = BKE_main_thumbnail_from_buffer(nullptr, rect, thumb_size);
      MEM_delete(rect);
      *r_thumb = thumb;
    }
    else
#endif /* USE_THUMBNAIL_FAST_DOWNSCALE */
    {
      ibuf = IMB_allocFromBufferOwn(buffer, nullptr, win_size[0], win_size[1], 24);
      BLI_assert(ibuf != nullptr); /* Never expected to fail. */

      /* File-system thumbnail image can be 256x256. */
      IMB_scale(ibuf, thumb_size_2x.x, thumb_size_2x.y, IMBScaleFilter::Box, false);

      /* Thumbnail inside blend should be 128x128. */
      ImBuf *thumb_ibuf = IMB_scale_into_new(
          ibuf, thumb_size.x, thumb_size.y, IMBScaleFilter::Box, false);

      BlendThumbnail *thumb = BKE_main_thumbnail_from_imbuf(nullptr, thumb_ibuf);
      IMB_freeImBuf(thumb_ibuf);
      *r_thumb = thumb;
    }
  }

  if (ibuf) {
    /* Save metadata for quick access. */
    char version_str[10];
    SNPRINTF(version_str, "%d.%01d", BLENDER_VERSION / 100, BLENDER_VERSION % 100);
    IMB_metadata_set_field(ibuf->metadata_for_write(), "Thumb::Blender::Version", version_str);
  }

  /* Must be freed by caller. */
  return ibuf;
}

/**
 * Render the current scene with the active camera.
 *
 * \param screen: can be nullptr.
 */
static ImBuf *blend_file_thumb_from_camera(const bContext *C,
                                           Scene *scene,
                                           bScreen *screen,
                                           BlendThumbnail **r_thumb)
{
  *r_thumb = nullptr;

  /* Scene can be nullptr if running a script at startup and calling the save operator. */
  if (G.background || scene == nullptr) {
    return nullptr;
  }

  /* Will be scaled down, but gives some nice oversampling. */
  ImBuf *ibuf;
  BlendThumbnail *thumb;
  wmWindowManager *wm = CTX_wm_manager(C);
  const float pixelsize_old = U.pixelsize;
  wmWindow *windrawable_old = wm->runtime->windrawable;
  char err_out[256] = "unknown";

  /* Screen if no camera found. */
  ScrArea *area = nullptr;
  ARegion *region = nullptr;
  View3D *v3d = nullptr;

  if (screen != nullptr) {
    area = BKE_screen_find_big_area(screen, SPACE_VIEW3D, 0);
    if (area) {
      v3d = area->spacedata.first_as<View3D>();
      region = BKE_area_find_region_type(area, RGN_TYPE_WINDOW);
    }
  }

  if (scene->camera == nullptr && v3d == nullptr) {
    return nullptr;
  }

  Depsgraph *depsgraph = CTX_data_ensure_evaluated_depsgraph(C);

  /* Note that with scaling, this ends up being 0.5,
   * as it's a thumbnail, we don't need object centers and friends to be 1:1 size. */
  U.pixelsize = 1.0f;

  if (scene->camera) {
    ibuf = ED_view3d_draw_offscreen_imbuf_simple(depsgraph,
                                                 scene,
                                                 (v3d) ? &v3d->shading : nullptr,
                                                 (v3d) ? eDrawType(v3d->shading.type) : OB_SOLID,
                                                 scene->camera,
                                                 PREVIEW_RENDER_LARGE_HEIGHT * 2,
                                                 PREVIEW_RENDER_LARGE_HEIGHT * 2,
                                                 ImBufFlags::ByteData,
                                                 (v3d) ? V3D_OFSDRAW_OVERRIDE_SCENE_SETTINGS :
                                                         V3D_OFSDRAW_NONE,
                                                 R_ALPHAPREMUL,
                                                 nullptr,
                                                 nullptr,
                                                 nullptr,
                                                 err_out);
  }
  else {
    ibuf = ED_view3d_draw_offscreen_imbuf(depsgraph,
                                          scene,
                                          OB_SOLID,
                                          v3d,
                                          region,
                                          PREVIEW_RENDER_LARGE_HEIGHT * 2,
                                          PREVIEW_RENDER_LARGE_HEIGHT * 2,
                                          ImBufFlags::ByteData,
                                          R_ALPHAPREMUL,
                                          nullptr,
                                          true,
                                          nullptr,
                                          nullptr,
                                          true,
                                          err_out);
  }

  U.pixelsize = pixelsize_old;

  /* Reset to old drawable. */
  if (windrawable_old) {
    wm_window_make_drawable(wm, windrawable_old);
  }
  else {
    wm_window_clear_drawable(wm);
  }

  if (ibuf) {
    /* Dirty oversampling. */

    /* Save metadata for quick access. */
    char version_str[10];
    SNPRINTF(version_str, "%d.%01d", BLENDER_VERSION / 100, BLENDER_VERSION % 100);
    IMB_metadata_set_field(ibuf->metadata_for_write(), "Thumb::Blender::Version", version_str);

    /* BLEN_THUMB_SIZE is size of thumbnail inside blend file: 128x128. */
    ImBuf *thumb_ibuf = IMB_scale_into_new(
        ibuf, BLEN_THUMB_SIZE, BLEN_THUMB_SIZE, IMBScaleFilter::Box, false);
    thumb = BKE_main_thumbnail_from_imbuf(nullptr, thumb_ibuf);
    IMB_freeImBuf(thumb_ibuf);
    /* Thumbnail saved to file-system should be 256x256. */
    IMB_scale(ibuf,
              PREVIEW_RENDER_LARGE_HEIGHT,
              PREVIEW_RENDER_LARGE_HEIGHT,
              IMBScaleFilter::Box,
              false);
  }
  else {
    /* '*r_thumb' needs to stay nullptr to prevent a bad thumbnail from being handled. */
    CLOG_WARN(&LOG, "failed to create thumbnail: %s", err_out);
    thumb = nullptr;
  }

  /* Must be freed by caller. */
  *r_thumb = thumb;

  return ibuf;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Write Main Blend-File (internal)
 * \{ */

bool write_crash_blend()
{
  char filepath[FILE_MAX];

  STRNCPY(filepath, BKE_main_blendfile_path_from_global());
  BLI_path_extension_replace(filepath, sizeof(filepath), "_crash.blend");
  BlendFileWriteParams params{};
  const bool success = BLO_write_file(G_MAIN, filepath, G.fileflags, &params, nullptr);
  printf("%s: \"%s\"\n", success ? "written" : "failed", filepath);
  return success;
}

/**
 * Helper to check if file `filepath` can be written.
 * \return true if it can, otherwise report an error and return false.
 */
static bool wm_file_write_check_with_report_on_failure(Main *bmain,
                                                       const char *filepath,
                                                       ReportList *reports)
{
  const int filepath_len = strlen(filepath);
  if (filepath_len == 0) {
    BKE_report(reports, RPT_ERROR, "Path is empty, cannot save");
    return false;
  }

  if (filepath_len >= FILE_MAX) {
    BKE_report(reports, RPT_ERROR, "Path too long, cannot save");
    return false;
  }

  if (bmain->is_asset_edit_file && StringRef(filepath).endswith(BLENDER_ASSET_FILE_SUFFIX)) {
    BKE_report(reports, RPT_ERROR, "Cannot overwrite files that are managed by the asset system");
    return false;
  }

  for (Library &li : bmain->libraries) {
    if (BLI_path_cmp(li.runtime->filepath_abs, filepath) == 0) {
      BKE_reportf(reports, RPT_ERROR, "Cannot overwrite used library '%.240s'", filepath);
      return false;
    }
  }

  return true;
}

/* Private checkpoint Save route. Main is protected before images/PRE and until terminal
 * observation; normal artist Save continues using wm_file_write below. */
struct WMCheckpointCapture {
  bContext *context = nullptr;
  Main *main = nullptr;
  CheckpointCaptureOwner *owner = nullptr;
  ed::sculpt_paint::checkpoint::CaptureID capture_id;
  ed::sculpt_paint::undo::MainUndoState *snapshot = nullptr;
  Vector<ed::sculpt_paint::checkpoint::ObjectBinding> objects;
  Vector<ed::sculpt_paint::checkpoint::GridBinding> grids;
  Vector<bool> grid_authorities;
  std::string logical_path;
  bool pre_called = false, post_called = false, base_complete = false, runtime_complete = false;
  /** Decided before the BASE writer runs (WM_checkpoint_capture_write). */
  bool bind_base = false;
  WMCheckpointContentBinding base_binding, runtime_binding;
  ~WMCheckpointCapture()
  {
    ed::sculpt_paint::undo::main_undo_state_free(snapshot);
    BKE_undosys_checkpoint_capture_end(owner);
  }
};

WMCheckpointCapture *WM_checkpoint_capture_begin(
    bContext *C, const ed::sculpt_paint::checkpoint::CaptureID &capture_id)
{
  if (!BLI_thread_is_main() || !C) {
    return nullptr;
  }
  Main *main = CTX_data_main(C);
  CheckpointCaptureOwner *owner = BKE_undosys_checkpoint_capture_begin(main);
  if (!owner) {
    return nullptr;
  }
  auto capture = std::make_unique<WMCheckpointCapture>();
  capture->context = C;
  capture->main = main;
  capture->owner = owner;
  capture->capture_id = capture_id;
  return capture.release();
}

bool WM_checkpoint_capture_validate(const WMCheckpointCapture &capture)
{
  return BLI_thread_is_main() && capture.owner &&
         BKE_undosys_checkpoint_capture_validate(capture.owner) &&
         CTX_data_main(capture.context) == capture.main;
}

static Object *checkpoint_object(Main &main, const uint32_t uid)
{
  for (Object &object : main.objects) {
    if (object.id.session_uid == uid) {
      return &object;
    }
  }
  return nullptr;
}

/** Whether a capture of ``main`` now can select Sculpt owners: an Object in Sculpt mode with a
 * Sculpt session. The BASE content-binding gate and the owner snapshot below use this one
 * predicate, so every capture that selects owners was decided bound before its writer ran. */
static bool checkpoint_has_sculpt_runtime(const Main &main)
{
  for (const Object &object : main.objects) {
    if ((object.mode & OB_MODE_SCULPT) && object.runtime->sculpt_session) {
      return true;
    }
  }
  return false;
}

#ifdef WITH_GTESTS
static bool checkpoint_test_skip_sculpt_gate = false;
void WM_checkpoint_test_skip_next_sculpt_gate()
{
  checkpoint_test_skip_sculpt_gate = true;
}
#endif

static bool checkpoint_before_ids(Main &main,
                                  Span<ID *> /*included*/,
                                  const CheckpointWriteTokenLookup &tokens,
                                  ReportList *reports,
                                  void *user_data)
{
  auto &capture = *static_cast<WMCheckpointCapture *>(user_data);
  if (!WM_checkpoint_capture_validate(capture) || &main != capture.main) {
    return false;
  }
  if (!checkpoint_has_sculpt_runtime(main)) { return true; }
  if (!capture.bind_base) {
    /* A Sculpt session appeared after the gate was decided: its pair could not be compared. */
    BKE_report(reports, RPT_ERROR, "A Sculpt checkpoint owner has no BASE content binding");
    return false;
  }
  const char *error = nullptr;
  ed::sculpt_paint::checkpoint::CodecLimits limits{};
  if (!WM_checkpoint_memory_limits(limits, 0, reports)) { return false; }
  capture.snapshot = ed::sculpt_paint::undo::main_undo_state_capture_checkpoint(
      main, limits.max_backing_bytes, &error);
  if (error || !WM_checkpoint_capture_validate(capture)) {
    BKE_report(reports, RPT_ERROR, error ? error : "Checkpoint owner changed during snapshot");
    return false;   /* A budget refusal was counted by the snapshot's own charge. */
  }
  if (!capture.snapshot) {
    return true; /* Final prepared writer state has no Sculpt companion. */
  }
  if (ed::sculpt_paint::undo::main_undo_state_memory_size(*capture.snapshot) > limits.max_backing_bytes) {
    BKE_report(reports, RPT_ERROR, "Selected Sculpt snapshot exceeds the admitted checkpoint RAM budget");
    WM_checkpoint_budget_refused();
    return false;
  }
  const bool bound = ed::sculpt_paint::undo::main_undo_snapshot_objects(
      *capture.snapshot, [&](const ed::sculpt_paint::undo::SnapshotObjectView &saved) {
        Object *object = checkpoint_object(main, saved.object_uid);
        if (!object || !object->data || object->data->session_uid != saved.mesh_uid ||
            object->type != OB_MESH || !(object->mode & OB_MODE_SCULPT))
        {
          return false;
        }
        const Mesh &mesh = *id_cast<Mesh *>(object->data);
        const auto object_token = tokens.id_token(object->id);
        const auto mesh_token = tokens.id_token(mesh.id);
        const auto key_token = mesh.key ? tokens.id_token(mesh.key->id) : std::optional<uint64_t>(0);
        if (!object_token || !mesh_token || !key_token) {
          return false;
        }
        ed::sculpt_paint::checkpoint::ObjectBinding binding;
        binding.object_uid = saved.object_uid;
        binding.mesh_uid = saved.mesh_uid;
        binding.key_uid = mesh.key ? mesh.key->id.session_uid : 0;
        binding.object_token = *object_token;
        binding.mesh_token = *mesh_token;
        binding.key_token = *key_token;
        binding.mode = object->mode;
        binding.shape_key_index = object->shapenr;
        binding.shape_key_flags = object->shapeflag;
        capture.objects.append(binding);
        return true;
      });
  if (!bound) {
    BKE_report(reports, RPT_ERROR, "A selected Sculpt Object, Mesh or Key is absent from BASE");
  }
  return bound && WM_checkpoint_capture_validate(capture);
}

static bool checkpoint_include_id(Main &main, const ID &id, void *user_data)
{
  const auto &capture = *static_cast<const WMCheckpointCapture *>(user_data);
  if (&main != capture.main || !WM_checkpoint_capture_validate(capture)) { return false; }
  auto selected = [](const Object &object) {
    return (object.mode & OB_MODE_SCULPT) && object.runtime->sculpt_session &&
           object.type == OB_MESH && object.data;
  };
  if (GS(id.name) == ID_OB) { return selected(*id_cast<const Object *>(&id)); }
  if (GS(id.name) != ID_ME && GS(id.name) != ID_KE) { return false; }
  /* B queries only omitted eligible IDs after override preparation. Re-read current selected
   * relations there: a pre-writer pointer set would silently miss a replaced Mesh/Key. */
  for (const Object &object : main.objects) {
    if (!selected(object)) { continue; }
    const Mesh &mesh = *id_cast<const Mesh *>(object.data);
    if (&mesh.id == &id || (mesh.key && &mesh.key->id == &id)) { return true; }
  }
  return false;
}

static bool checkpoint_after_ids(Main &main,
                                 Span<ID *> /*included*/,
                                 const CheckpointWriteTokenLookup &tokens,
                                 ReportList *reports,
                                 void *user_data)
{
  auto &capture = *static_cast<WMCheckpointCapture *>(user_data);
  if (!WM_checkpoint_capture_validate(capture) || &main != capture.main) {
    return false;
  }
  for (const auto &binding : capture.objects) {
    const Object *object = checkpoint_object(main, binding.object_uid);
    if (!object || !object->data || object->data->session_uid != binding.mesh_uid ||
        uint32_t(object->mode) != binding.mode || object->shapenr != binding.shape_key_index ||
        uint32_t(object->shapeflag) != binding.shape_key_flags)
    {
      return false;
    }
    const Mesh &mesh = *id_cast<Mesh *>(object->data);
    if ((mesh.key ? mesh.key->id.session_uid : 0) != binding.key_uid ||
        tokens.id_token(object->id) != binding.object_token ||
        tokens.id_token(mesh.id) != binding.mesh_token ||
        (mesh.key && tokens.id_token(mesh.key->id) != binding.key_token))
    {
      return false;
    }
  }
  if (!capture.snapshot) {
    return true;
  }
  const bool bound = ed::sculpt_paint::undo::main_undo_snapshot_grids(
      *capture.snapshot, [&](const ed::sculpt_paint::undo::SnapshotGridView &saved) {
        Scene *scene = nullptr;
        for (Scene &candidate : main.scenes) {
          if (candidate.id.session_uid == saved.scene_uid) {
            scene = &candidate;
            break;
          }
        }
        ViewLayer *layer = scene ? BKE_view_layer_find(scene, saved.view_layer) : nullptr;
        const auto scene_token = scene ? tokens.id_token(scene->id) : std::nullopt;
        const auto layer_token = layer ? tokens.view_layer_token(*scene, *layer) : std::nullopt;
        if (!scene_token || !layer_token) {
          return false;
        }
        ed::sculpt_paint::checkpoint::GridBinding binding;
        binding.object_uid = saved.object_uid;
        binding.mesh_uid = saved.mesh_uid;
        binding.scene_uid = saved.scene_uid;
        STRNCPY(binding.view_layer, saved.view_layer);
        binding.scene_token = *scene_token;
        binding.view_layer_token = *layer_token;
        capture.grids.append(binding);
        capture.grid_authorities.append(saved.authority);
        return true;
      });
  if (!bound) {
    BKE_report(reports, RPT_ERROR, "A selected Sculpt graph has no serialized Scene/ViewLayer token");
  }
  return bound && WM_checkpoint_capture_validate(capture);
}

/* Inline external MDisps only in the private checkpoint. Never write the artist's external
 * file. Materialize before serialization, and restore its flags/path ownership on every exit. */
class CheckpointExternalData {
  struct Entry {
    CustomData *data;
    CustomDataExternal *external;
    Vector<eCustomDataLayer_Flag> flags;
  };
  Vector<Entry> entries_;
 public:
  bool prepare(Main &main, ReportList *reports)
  {
    for (Mesh &mesh : main.meshes) {
      CustomData &data = mesh.corner_data;
      if (!data.external || ID_IS_LINKED(&mesh.id)) {
        continue;
      }
      CustomData_external_read(&data, main.filepath, &mesh.id, CD_MASK_MDISPS, mesh.corners_num);
      for (const CustomDataLayer &layer : Span(data.layers, data.totlayer)) {
        if ((layer.flag & CD_FLAG_EXTERNAL) && !(layer.flag & CD_FLAG_IN_MEMORY)) {
          BKE_report(reports, RPT_ERROR, "External Multires data could not be read for checkpoint");
          return false;
        }
      }
      Entry entry{&data, data.external, {}};
      for (CustomDataLayer &layer : MutableSpan(data.layers, data.totlayer)) {
        entry.flags.append(layer.flag);
        layer.flag &= ~CD_FLAG_EXTERNAL;
      }
      data.external = nullptr;
      entries_.append(std::move(entry));
    }
    return true;
  }
  ~CheckpointExternalData()
  {
    for (Entry &entry : entries_) {
      entry.data->external = entry.external;
      for (const int64_t i : entry.flags.index_range()) {
        entry.data->layers[i].flag = entry.flags[i];
      }
    }
  }
};

static bool checkpoint_shader_ntree_has_bpaths(const bNodeTree *ntree)
{
  if (ntree == nullptr) {
    return false;
  }
  if (ntree->id.library_weak_reference != nullptr || ntree->type != NTREE_SHADER) {
    return true;
  }
  for (const bNode &node : ntree->nodes) {
    if (ELEM(node.type_legacy, SH_NODE_SCRIPT, SH_NODE_TEX_IES)) {
      return true;
    }
  }
  return false;
}

/**
 * Conservative fast-check for whether #BKE_bpath_foreach_path_main with
 * #BKE_BPATH_FOREACH_PATH_SKIP_LINKED can visit any external file path in \a main.
 * Mirrors every local #IDTypeInfo::foreach_path, embedded #bNodeTree, and
 * #ID::library_weak_reference checked by #BKE_bpath_foreach_path_id.
 */
static bool checkpoint_main_has_bpaths(Main &main)
{
  if (!BLI_listbase_is_empty(&main.images) || !BLI_listbase_is_empty(&main.libraries) ||
      !BLI_listbase_is_empty(&main.sounds) || !BLI_listbase_is_empty(&main.fonts) ||
      !BLI_listbase_is_empty(&main.movieclips) || !BLI_listbase_is_empty(&main.cachefiles) ||
      !BLI_listbase_is_empty(&main.texts) || !BLI_listbase_is_empty(&main.volumes) ||
      !BLI_listbase_is_empty(&main.nodetrees))
  {
    return true;
  }
  for (Scene &scene : main.scenes) {
    if (!ID_IS_LINKED(&scene.id) &&
        (scene.ed != nullptr || bke::node_tree_from_id(&scene.id) != nullptr))
    {
      return true;
    }
  }
  for (const Camera &camera : main.cameras) {
    if (!ID_IS_LINKED(&camera.id) && camera.custom_filepath[0] != '\0') {
      return true;
    }
  }
  for (const Mesh &mesh : main.meshes) {
    if (!ID_IS_LINKED(&mesh.id) && mesh.corner_data.external != nullptr) {
      return true;
    }
  }
  for (const Object &object : main.objects) {
    if (ID_IS_LINKED(&object.id)) {
      continue;
    }
    if (object.soft != nullptr || !BLI_listbase_is_empty(&object.particlesystem)) {
      return true;
    }
    for (const ModifierData &md : object.modifiers) {
      if (ELEM(md.type,
               eModifierType_Fluidsim,
               eModifierType_Fluid,
               eModifierType_Cloth,
               eModifierType_Ocean,
               eModifierType_MeshCache,
               eModifierType_Nodes))
      {
        return true;
      }
    }
  }
  for (const Material &material : main.materials) {
    if (!ID_IS_LINKED(&material.id) && checkpoint_shader_ntree_has_bpaths(material.nodetree)) {
      return true;
    }
  }
  for (const Light &light : main.lights) {
    if (!ID_IS_LINKED(&light.id) && checkpoint_shader_ntree_has_bpaths(light.nodetree)) {
      return true;
    }
  }
  for (const World &world : main.worlds) {
    if (!ID_IS_LINKED(&world.id) && checkpoint_shader_ntree_has_bpaths(world.nodetree)) {
      return true;
    }
  }
  for (const Tex &tex : main.textures) {
    if (!ID_IS_LINKED(&tex.id) && tex.nodetree != nullptr) {
      return true;
    }
  }
  for (const FreestyleLineStyle &linestyle : main.linestyles) {
    if (!ID_IS_LINKED(&linestyle.id) && linestyle.nodetree != nullptr) {
      return true;
    }
  }
  for (const ID &id : MainAllIDsIterator(main)) {
    if (!ID_IS_LINKED(&id) && id.library_weak_reference != nullptr) {
      return true;
    }
  }
  return false;
}

bool WM_checkpoint_capture_write(WMCheckpointCapture &capture,
                                 const char *logical_path,
                                 const int descriptor,
                                 const bool bind_content,
                                 ReportList *reports)
{
  if (!WM_checkpoint_capture_validate(capture) || capture.pre_called ||
      !wm_file_write_check_with_report_on_failure(capture.main, logical_path, reports))
  {
    return false;
  }
  capture.logical_path = logical_path;
  Main &main = *capture.main;
  /* Unlike a normal Save, a private checkpoint never writes the artist's image files, whatever
   * the Save Modified Images preference: that would overwrite an original with unsaved pixels
   * the artist never chose to keep. Unsaved pixels are simply not in the checkpoint
   * (checkpoint_images.py says so on Restore). */
  if (!WM_checkpoint_capture_validate(capture)) {
    return false;
  }
  capture.pre_called = true;
  {
    /* Add-on handlers are not this capture's work: a budget refusal of theirs (another checkpoint)
     * never makes this capture's failure a memory refusal (BLI_checkpoint_budget.hh). */
    CheckpointBudgetCountPaused paused;
    BKE_callback_exec_string(&main, logical_path, BKE_CB_EVT_SAVE_PRE);
  }
  if (!WM_checkpoint_capture_validate(capture)) {
    return false;
  }
  {
    /* Override diffing compares RNA, which can run add-on property getters: not this capture's work
     * (BLI_checkpoint_budget.hh), like the handlers around it. */
    CheckpointBudgetCountPaused paused;
    ed::asset::pre_save_assets(&main);
    if (!BLI_listbase_is_empty(&main.libraries) || !BLI_listbase_is_empty(&main.armatures)) {
      BKE_lib_override_library_main_operations_create(&main, true, nullptr);
    }
  }
  /* Nor does it pack external files, whatever Automatically Pack Resources says: packing would
   * change the artist's live document. The snapshot references those files by the absolute
   * paths serialized below, as the live document references them, and its file flags keep the
   * artist's setting, so the restored document packs on the artist's next Save as before.
   * Python skips its own guard for this (_angelo_checkpoint.capture_never_packs). */
  /* Sculpt data is complete in the immutable per-owner companion. A normal Sculpt flush
   * reshapes shared Mesh MDisps and clears dirty flags, destroying distinct owner surfaces.
   * BASE deliberately keeps the source ID storage, exactly as native Sculpt Undo capture. */
  for (Object &object : main.objects) {
    if (object.mode != OB_MODE_OBJECT && !(object.mode & OB_MODE_SCULPT)) {
      ED_editors_flush_edits_for_object(&main, &object);
    }
  }
  /* Keep inlined external Mesh metadata detached across both path traversals so that backup
   * and restoration visit exactly the same paths. Restore that metadata only after this pair. */
  CheckpointExternalData external;
  if (!external.prepare(main, reports) || !WM_checkpoint_capture_validate(capture)) {
    return false;
  }
  const eBPathForeachFlag path_flags = BKE_BPATH_FOREACH_PATH_SKIP_LINKED |
                                        BKE_BPATH_FOREACH_PATH_SKIP_MULTIFILE;
  void *path_backup = nullptr;
  BPathSummary path_summary{};
  if (checkpoint_main_has_bpaths(main)) {
    path_backup = BKE_bpath_list_backup(&main, path_flags);
    char source_directory[FILE_MAX];
    if (main.filepath[0]) {
      BLI_path_split_dir_part(main.filepath, source_directory, sizeof(source_directory));
    }
    else if (!BLI_current_working_dir(source_directory, sizeof(source_directory))) {
      BKE_bpath_list_free(path_backup);
      return false;
    }
    BLI_path_slash_ensure(source_directory, sizeof(source_directory));
    /* Serialize absolute paths, then restore their original values without generating evaluation
     * tags for these temporary edits. Genuine preexisting/callback updates still face the unchanged
     * snapshot admission below. */
    BKE_bpath_absolute_convert_for_checkpoint(&main, source_directory, reports, &path_summary);
  }
  bool success;
  {
    BlendFileWriteParams params{};
    params.remap_mode = BLO_WRITE_PATH_REMAP_NONE;
    params.use_save_as_copy = true;
    const bool has_sculpt_runtime = checkpoint_has_sculpt_runtime(main);
    CheckpointWriteContext hooks;
    hooks.user_data = &capture;
    hooks.before_local_ids = checkpoint_before_ids;
    hooks.after_local_ids = checkpoint_after_ids;
    hooks.include_id = has_sculpt_runtime ? checkpoint_include_id : nullptr;
    /* The gate, decided once before the writer (after SAVE_PRE and the edit flush above): bind
     * when the caller will compare BASE, and whenever this capture can select Sculpt owners.
     * An ordinary request on a fine-clock volume binds nothing and pays nothing. */
    capture.bind_base = bind_content || has_sculpt_runtime;
#ifdef WITH_GTESTS
    if (std::exchange(checkpoint_test_skip_sculpt_gate, false)) {
      capture.bind_base = bind_content;
    }
#endif
    std::optional<XXH3_128Stream> base_content;
    if (capture.bind_base) {
      base_content.emplace();
      hooks.content = &*base_content;
    }
    success = path_summary.count_failed == 0 && WM_checkpoint_capture_validate(capture) &&
              BLO_write_checkpoint_to_descriptor(&main, logical_path, descriptor,
                                                 G.fileflags & ~G_FILE_COMPRESS,
                                                 &params, reports, hooks);
    if (success && base_content) {
      capture.base_binding = {base_content->finalize(), base_content->bytes(), true};
    }
  }
  if (path_backup != nullptr) {
    BKE_bpath_list_restore_for_checkpoint(&main, path_flags, path_backup);
    BKE_bpath_list_free(path_backup);
  }
  capture.base_complete = success && WM_checkpoint_capture_validate(capture);
  return capture.base_complete;
}

uint64_t WM_checkpoint_capture_owner_count(const WMCheckpointCapture &capture)
{
  return uint64_t(capture.objects.size());
}

const WMCheckpointContentBinding &WM_checkpoint_capture_binding(const WMCheckpointCapture &capture,
                                                                const WMCheckpointRole role)
{
  return role == WMCheckpointRole::Base ? capture.base_binding : capture.runtime_binding;
}

WMCheckpointContent *WM_checkpoint_capture_content(WMCheckpointCapture &capture, ReportList *reports)
{
  if (!WM_checkpoint_capture_validate(capture) || !capture.base_complete ||
      (!capture.objects.is_empty() && !capture.runtime_complete)) { return nullptr; }
  /* Pair and pre-POST witness retain one immutable Sculpt snapshot, not another full surface. */
  return WM_checkpoint_content_capture(*capture.main, capture.snapshot, reports);
}

bool WM_checkpoint_capture_runtime_write(WMCheckpointCapture &capture,
                                         const int descriptor,
                                         ReportList *reports,
                                         FunctionRef<bool()> seal_encoded)
{
  using namespace ed::sculpt_paint::checkpoint;
  if (!WM_checkpoint_capture_validate(capture) || !capture.base_complete ||
      capture.runtime_complete || !capture.snapshot || capture.objects.is_empty() ||
      !BLI_file_descriptor_is_open(descriptor))
  {
    return false;
  }
  CodecLimits limits{};
  if (!WM_checkpoint_memory_limits(limits, 0, reports)) { return false; }
  CodecLimits encode_limits = limits;
  const size_t existing = ed::sculpt_paint::undo::main_undo_state_memory_size(*capture.snapshot);
  if (existing > SIZE_MAX - limits.max_backing_bytes ||
      uint64_t(existing) > UINT64_MAX - limits.max_file_bytes) { return false; }
  /* Encode borrows an already retained source snapshot; only its new backing/scratch is an
   * incremental RAM request. Verification below uses the separate fresh decode limits. */
  encode_limits.max_backing_bytes += existing;
  encode_limits.max_file_bytes += uint64_t(existing);
  const char *error = nullptr;
  EncodeInfo encoded_info;
  /* RUNTIME is bound whenever it is written: every pair is compared before it is published. */
  XXH3_128Stream runtime_content;
  const bool encoded = companion_encode(capture.snapshot, capture.capture_id,
                                        capture.objects, capture.grids, encode_limits,
      [&](Span<std::byte> bytes) {
        return WM_checkpoint_write_all(descriptor, bytes, &runtime_content, WM_checkpoint_descriptor_write);
      }, &error, &encoded_info);
  BLI_stat_t info;
  if (!encoded || !encoded_info.complete || encoded_info.capture_id != capture.capture_id ||
      runtime_content.bytes() != encoded_info.file_bytes ||
      encoded_info.objects_num != capture.objects.size() || encoded_info.grids_num != capture.grids.size() ||
      BLI_fstat(descriptor, &info) != 0 || info.st_size <= 0 ||
      encoded_info.file_bytes != uint64_t(info.st_size) || !seal_encoded()) {
    BKE_report(reports, RPT_ERROR, error ? error : "Checkpoint companion output failed");
    return false;   /* A budget refusal was counted by the encoder's own charge. */
  }
  auto decoded = companion_decode_prepare(uint64_t(info.st_size), capture.capture_id, limits,
      [&](const uint64_t offset, MutableSpan<std::byte> bytes) {
        if (offset > uint64_t(INT64_MAX) || BLI_lseek(descriptor, int64_t(offset), SEEK_SET) < 0) {
          return false;
        }
        while (!bytes.is_empty()) {
          const int64_t count = BLI_read(descriptor, bytes.data(), size_t(bytes.size()));
          if (count <= 0) {
            return false;
          }
          bytes = bytes.drop_front(count);
        }
        return true;
      }, &error);
  if (!decoded || decoded->objects.size() != capture.objects.size() ||
      decoded->grids.size() != capture.grids.size())
  {
    BKE_report(reports, RPT_ERROR, error ? error : "Checkpoint companion verification failed");
    return false;   /* A budget refusal was counted by the decoder's own charge. */
  }
  for (const int64_t i : capture.objects.index_range()) {
    const auto &actual = decoded->objects[i].binding;
    const auto &expected = capture.objects[i];
    if (actual.object_token != expected.object_token || actual.mesh_token != expected.mesh_token ||
        actual.key_token != expected.key_token || actual.mode != expected.mode ||
        actual.shape_key_index != expected.shape_key_index ||
        actual.shape_key_flags != expected.shape_key_flags)
    {
      BKE_report(reports, RPT_ERROR, "Checkpoint companion contains different selected BASE owners");
      return false;
    }
  }
  for (const int64_t i : capture.grids.index_range()) {
    const auto &actual = decoded->grids[i];
    const auto &expected = capture.grids[i];
    int expected_object = -1;
    for (const int64_t j : capture.objects.index_range()) {
      if (capture.objects[j].object_uid == expected.object_uid &&
          capture.objects[j].mesh_uid == expected.mesh_uid) { expected_object = int(j); break; }
    }
    if (expected_object < 0 || actual.object_index != uint32_t(expected_object) ||
        actual.scene_token != expected.scene_token || actual.view_layer_token != expected.view_layer_token ||
        actual.authority != capture.grid_authorities[i])
    {
      BKE_report(reports, RPT_ERROR, "Checkpoint companion contains different selected graph owners");
      return false;
    }
  }
  capture.runtime_complete = WM_checkpoint_capture_validate(capture);
  if (capture.runtime_complete) {
    capture.runtime_binding = {runtime_content.finalize(), runtime_content.bytes(), true};
  }
  return capture.runtime_complete;
}

bool WM_checkpoint_capture_post(WMCheckpointCapture &capture, const bool success)
{
  if (!WM_checkpoint_capture_validate(capture) || capture.post_called) {
    return false;
  }
  capture.post_called = true;
  if (capture.pre_called) {
    /* Add-on handlers (a failed capture's SAVE_POST_FAIL runs inside its counted scope): never this
     * capture's budget refusals (BLI_checkpoint_budget.hh). */
    CheckpointBudgetCountPaused paused;
    BKE_callback_exec_string(capture.main, capture.logical_path.c_str(),
                            success ? BKE_CB_EVT_SAVE_POST : BKE_CB_EVT_SAVE_POST_FAIL);
  }
  return WM_checkpoint_capture_validate(capture);
}

void WM_checkpoint_capture_close(WMCheckpointCapture *capture)
{
  delete capture;
}

/**
 * Angelo: the document file a save wrote, as the save itself identified it (#BLO_write_file's
 * `written`), while its `save_post` handlers run (#WM_angelo_saved_file); empty otherwise.
 */
static std::string wm_angelo_saved_path;
static FileIdentity wm_angelo_saved_identity;

bool WM_angelo_saved_file(std::string *r_path, FileIdentity *r_identity)
{
  if (!BLI_thread_is_main() || wm_angelo_saved_path.empty()) {
    return false;
  }
  *r_path = wm_angelo_saved_path;
  *r_identity = wm_angelo_saved_identity;
  return true;
}

/**
 * \see #wm_homefile_write_exec wraps #BLO_write_file in a similar way.
 */
static bool wm_file_write(bContext *C,
                          const char *filepath,
                          int fileflags,
                          eBLO_WritePathRemap remap_mode,
                          bool use_save_as_copy,
                          ReportList *reports,
                          const int save_answer = 0)
{
  if (!wm_save_restore_admit(reports)) {
    return false;
  }
  /* Angelo: a save_pre or save_post handler never replaces the document this save writes and
   * resumes in (BKE_angelo_document_resume.hh). */
  const bke::angelo::DocumentResumeScope resume_scope;

  Main *bmain = CTX_data_main(C);
  BlendThumbnail *thumb = nullptr, *main_thumb = nullptr;
  ImBuf *ibuf_thumb = nullptr;

  /* NOTE: used to replace the file extension (to ensure `.blend`),
   * no need to now because the operator ensures,
   * its handy for scripts to save to a predefined name without blender editing it. */

  if (!wm_file_write_check_with_report_on_failure(bmain, filepath, reports)) {
    return false;
  }

  wm_angelo_write_depth++;
  BLI_SCOPED_DEFER([&]() { wm_angelo_write_depth--; });

  bool track_answer = save_answer > 0 && !use_save_as_copy;
  if (track_answer) {
    wm_angelo_in_flight_answers.append(save_answer);
  }
  auto untrack_answer = [&]() {
    if (track_answer) {
      wm_angelo_in_flight_answers.pop_last();
      track_answer = false;
    }
  };
  BLI_SCOPED_DEFER([&]() { untrack_answer(); });

  /* Call pre-save callbacks before writing preview,
   * that way you can generate custom file thumbnail. */

  /* NOTE: either #BKE_CB_EVT_SAVE_POST or #BKE_CB_EVT_SAVE_POST_FAIL must run.
   * Runs at the end of this function, don't return beforehand. */
  BKE_callback_exec_string(bmain, filepath, BKE_CB_EVT_SAVE_PRE);

  /* Check if file write permission is OK. */
  if (const int st_mode = BLI_file_stat_mode(filepath)) {
    bool ok = true;

    if (!BLI_file_is_writable(filepath)) {
      BKE_reportf(
          reports, RPT_ERROR, "Cannot save blend file, path \"%s\" is not writable", filepath);
      ok = false;
    }
    else if (S_ISDIR(st_mode)) {
      /* While the UI mostly prevents this, it's possible to save to an existing
       * directory from Python because the path is used unmodified.
       * Besides it being unlikely the user wants to replace a directory,
       * the file versioning logic (to create `*.blend1` files)
       * would rename the directory with a `1` suffix, see #134101. */
      BKE_reportf(
          reports, RPT_ERROR, "Cannot save blend file, path \"%s\" is a directory", filepath);
      ok = false;
    }

    if (!ok) {
      untrack_answer();
      const int outer_answer = wm_angelo_save_answer;
      wm_angelo_save_answer = 0;
      BKE_callback_exec_string(bmain, filepath, BKE_CB_EVT_SAVE_POST_FAIL);
      wm_angelo_save_answer = outer_answer;
      return false;
    }
  }

  ed::asset::pre_save_assets(bmain);

  /* Enforce full override check/generation on file save. */
  BKE_lib_override_library_main_operations_create(bmain, true, nullptr);

  /* NOTE: Ideally we would call `WM_redraw_windows` here to remove any open menus.
   * But we can crash if saving from a script, see #92704 & #97627.
   * Just checking `!G.background && BLI_thread_is_main()` is not sufficient to fix this.
   * Additionally some EGL configurations don't support reading the front-buffer
   * immediately after drawing, see: #98462. In that case off-screen drawing is necessary. */

  /* Don't forget not to return without! */
  WM_cursor_wait(true);

  if (U.file_preview_type != USER_FILE_PREVIEW_NONE) {
    /* Blend file thumbnail.
     *
     * - Save before exiting edit-mode, otherwise evaluated-mesh for shared data gets corrupted.
     *   See #27765.
     * - Main can store a `.blend` thumbnail,
     *   useful for background-mode or thumbnail customization.
     */
    main_thumb = thumb = bmain->blen_thumb;
    if (thumb != nullptr) {
      /* In case we are given a valid thumbnail data, just generate image from it. */
      ibuf_thumb = BKE_main_thumbnail_to_imbuf(nullptr, thumb);
    }
    else if (BLI_thread_is_main()) {
      int file_preview_type = U.file_preview_type;

      if (file_preview_type == USER_FILE_PREVIEW_AUTO) {
        Scene *scene = CTX_data_scene(C);
        bScreen *screen = CTX_wm_screen(C);
        bool do_render = (scene != nullptr && scene->camera != nullptr && screen != nullptr &&
                          (BKE_screen_find_big_area(screen, SPACE_VIEW3D, 0) != nullptr));
        file_preview_type = do_render ? USER_FILE_PREVIEW_CAMERA : USER_FILE_PREVIEW_SCREENSHOT;
      }

      switch (file_preview_type) {
        case USER_FILE_PREVIEW_SCREENSHOT: {
          ibuf_thumb = blend_file_thumb_from_screenshot(C, &thumb);
          break;
        }
        case USER_FILE_PREVIEW_CAMERA: {
          ibuf_thumb = blend_file_thumb_from_camera(
              C, CTX_data_scene(C), CTX_wm_screen(C), &thumb);
          break;
        }
        default:
          BLI_assert_unreachable();
      }
    }
  }

  /* Operator now handles overwrite checks. */

  if (G.fileflags & G_FILE_AUTOPACK) {
    BKE_packedfile_pack_all(bmain, reports, false);
  }

  ED_editors_flush_edits(bmain);

  /* XXX(ton): temp solution to solve bug, real fix coming. */
  bmain->recovered = false;

  BlendFileWriteParams blend_write_params{};
  blend_write_params.remap_mode = remap_mode;
  blend_write_params.use_save_versions = true;
  blend_write_params.use_save_as_copy = use_save_as_copy;
  /* Interactive saves sync the temporary file and folder to storage (Blender #146697) so a power
   * loss cannot leave a truncated file. Background/headless saves (--background) keep atomic
   * temp-file write + error-checked write/close + atomic rename without per-save hardware cache
   * flushes across macOS, Windows, and Linux; set ANGELO_DURABLE_BACKGROUND_SAVE=1 to opt in. */
  static const bool durable_bg = []() {
    const char *env = BLI_getenv("ANGELO_DURABLE_BACKGROUND_SAVE");
    return env != nullptr && STREQ(env, "1");
  }();
  blend_write_params.use_durable = !G.background || durable_bg;
  blend_write_params.thumb = thumb;
  FileIdentity written{};
  bool written_valid = false;
  blend_write_params.written = &written;
  blend_write_params.written_valid = &written_valid;

  const bool success = BLO_write_file(bmain, filepath, fileflags, &blend_write_params, reports);

  if (success) {
    if (use_save_as_copy == false) {
      const std::string prev_filepath = wm_angelo_canonical_path(bmain->filepath);
      BKE_main_blendfile_path_set(bmain, filepath); /* Is guaranteed current file. */
      const std::string next_filepath = wm_angelo_canonical_path(bmain->filepath);
      if (!wm_angelo_same_path(prev_filepath, next_filepath)) {
        /* Angelo: Save As (or incremental Save) changed the working file's destination; invalidate
         * open overwrite/restored popups bound to the old path before post-write hooks run. */
        wm_angelo_invalidate_save_popups(C);
      }
    }

    SET_FLAG_FROM_TEST(G.fileflags, fileflags & G_FILE_COMPRESS, G_FILE_COMPRESS);

    /* Run this function after because the file can't be written before the blend is. */
    if (ibuf_thumb) {
      IMB_thumb_delete(filepath, THB_FAIL); /* Without this a failed thumb overrides. */
      /* `IMB_thumb_create()` may return nullptr, `ibuf_thumb` may then leak that buffers' memory.
       */
      ImBuf *saved_ibuf_thumb = IMB_thumb_create(
          filepath, THB_LARGE, THB_SOURCE_BLEND, ibuf_thumb);
      if (saved_ibuf_thumb) {
        ibuf_thumb = saved_ibuf_thumb;
      }
    }
  }

  untrack_answer();
  if (success && wm_angelo_post_write != nullptr) {
    /* Angelo: run before `save_post` handlers so Save Version writes its numbered copy from the
     * exact saved state before any handler edits the scene (review r9 MUST 4). */
    const AngeloActiveWrite active{fileflags, thumb};
    const AngeloActiveWrite *outer_active = wm_angelo_active_write;
    wm_angelo_active_write = &active;
    const int outer_answer = wm_angelo_save_answer;
    wm_angelo_save_answer = use_save_as_copy ? 0 : save_answer;
    wm_angelo_post_write(filepath, wm_angelo_save_answer, use_save_as_copy);
    wm_angelo_save_answer = outer_answer;
    wm_angelo_active_write = outer_active;
  }

  /* Its handlers name the file this save wrote by the identity the save took of it, never by a
   * stat of `filepath` now, which could be a file another program put there since. A save inside
   * a `save_post` handler (a backup add-on's copy) gives the handlers after it the outer save's
   * again, unless it replaced the outer save's file: then the file at that path is this one's,
   * known by this save's identity (or by none). */
  const std::string outer_path = wm_angelo_saved_path;
  const FileIdentity outer_identity = wm_angelo_saved_identity;
  const int outer_answer = wm_angelo_save_answer;
  wm_angelo_saved_path = (success && written_valid) ? filepath : "";
  wm_angelo_saved_identity = written;
  wm_angelo_save_answer = (success && !use_save_as_copy) ? save_answer : 0;
  BKE_callback_exec_string(
      bmain, filepath, success ? BKE_CB_EVT_SAVE_POST : BKE_CB_EVT_SAVE_POST_FAIL);
  wm_angelo_save_answer = outer_answer;
  const bool replaced_outer = success && !outer_path.empty() &&
                              BLI_path_cmp_normalized(outer_path.c_str(), filepath) == 0;
  if (!replaced_outer) {
    wm_angelo_saved_path = outer_path;
    wm_angelo_saved_identity = outer_identity;
  }

  /* Auto save (if enabled) the project config and then see if we should load in a
   * new project if the project root path has changed.
   */
  BKE_blender_project_config_autosave(bmain);
  BKE_blender_project_refresh(bmain, bmain->filepath);

  /* Prevent background mode scripts from clobbering history.
   * After BKE_blender_project_refresh which activates the project. */
  const bool do_history_file_update = (G.background == false) &&
                                      (CTX_wm_manager(C)->op_undo_depth == 0);
  if (success && do_history_file_update) {
    wm_history_file_update();
    BKE_blender_project_recent_update(bmain);
  }

  if (ibuf_thumb) {
    IMB_freeImBuf(ibuf_thumb);
  }
  if (thumb && thumb != main_thumb) {
    MEM_delete(thumb);
  }

  WM_cursor_wait(false);

#ifdef WITH_PYTHON
  if (success) {
    BPY_angelo_guard_document_settled(); /* Angelo: see wm_file_read_post. */
  }
#endif
  return success;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Auto-Save API
 * \{ */

static void wm_autosave_location(char filepath[FILE_MAX])
{
  const int pid = abs(getpid());
  char filename[FILE_MAX];

  /* Normally there is no need to check for this to be nullptr,
   * however this runs on exit when it may be cleared. */
  Main *bmain = G_MAIN;
  const char *blendfile_path = bmain ? BKE_main_blendfile_path(bmain) : nullptr;

  if (blendfile_path && (blendfile_path[0] != '\0')) {
    const char *basename = BLI_path_basename(blendfile_path);
    int len = strlen(basename) - 6;
    SNPRINTF(filename, "%.*s_%d_autosave.blend", len, basename, pid);
  }
  else {
    SNPRINTF(filename, "%d_autosave.blend", pid);
  }

  const char *tempdir_base = BKE_tempdir_base();
  BLI_path_join(filepath, FILE_MAX, tempdir_base, filename);
}

static bool wm_autosave_write_try(Main *bmain, wmWindowManager *wm)
{
  if (wm->file_saved) {
    /* When file is already saved, skip creating an auto-save file, see: #146003 */
    return true;
  }

  char filepath[FILE_MAX];
  wm_autosave_location(filepath);

  /* Technically, we could always just save here, but that would cause performance regressions
   * compared to when the #MemFile undo step was used for saving undo-steps. So for now just skip
   * auto-save when we are in a mode where auto-save wouldn't have worked previously anyway. This
   * check can be removed once the performance regressions have been solved. */
  if (ED_undosys_autosave_compatible(wm->runtime->undo_stack)) {
    const bool success = WM_autosave_write(wm, bmain, &wm->runtime->reports);
    if (!success) {
      WM_report_banner_show(wm, nullptr);
    }
    return success;
  }
  if ((U.uiflag & USER_GLOBALUNDO) == 0) {
    const bool success = WM_autosave_write(wm, bmain, &wm->runtime->reports);
    if (!success) {
      WM_report_banner_show(wm, nullptr);
    }
    return success;
  }
  /* Can't auto-save with MemFile right now, try again later. */
  return false;
}

bool WM_autosave_is_scheduled(wmWindowManager *wm)
{
  return wm->autosave_scheduled;
}

bool WM_autosave_write(wmWindowManager *wm, Main *bmain, ReportList *reports)
{
  if (!wm_save_restore_admit(reports)) {
    return false;
  }
  ED_editors_flush_edits(bmain);
  ED_image_internal_autosave_flush(bmain);

  char filepath[FILE_MAX];
  wm_autosave_location(filepath);
  /* Save as regular blend file with recovery information and always compress them, see: !132685.
   */
  const int fileflags = G.fileflags | G_FILE_RECOVER_WRITE | G_FILE_COMPRESS;

  /* Error reporting into console. */
  BlendFileWriteParams params{};
  params.use_durable = true;
  FileIdentity written{};
  bool written_valid = false;
  params.written = &written;
  params.written_valid = &written_valid;
  const bool success = BLO_write_file(bmain, filepath, fileflags, &params, reports);
  if (success) {
    WM_angelo_recovery_note_write(bmain, filepath, written_valid ? &written : nullptr);
    const std::string written_path(filepath);
    const std::string canon_written = wm_angelo_canonical_path(filepath);
    const std::string receipt_path = wm_angelo_recovery_receipt_path(filepath, false);
    char filepath_quit[FILE_MAX];
    BLI_path_join(filepath_quit, sizeof(filepath_quit), BKE_tempdir_base(), BLENDER_QUIT_FILE);
    const std::string quit_receipt_path = wm_angelo_recovery_receipt_path(filepath_quit, false);
    wm_angelo_owned_autosaves.erase(
        std::remove_if(wm_angelo_owned_autosaves.begin(),
                       wm_angelo_owned_autosaves.end(),
                       [&](const AngeloOwnedAutosave &entry) {
                         return wm_angelo_same_path(
                             wm_angelo_canonical_path(entry.filepath.c_str()), canon_written);
                       }),
        wm_angelo_owned_autosaves.end());
    wm_angelo_owned_autosaves.push_back(
        {written_path, wm_angelo_document_id, receipt_path, quit_receipt_path, written, written_valid});
    wm_angelo_quit_written = false;
  }

  /* Restart auto-save timer. */
  wm_autosave_timer_end(wm);
  wm_autosave_timer_begin(wm);

  wm->autosave_scheduled = !success;
  return success;
}

static void wm_autosave_timer_begin_ex(wmWindowManager *wm, double timestep)
{
  wm_autosave_timer_end(wm);

  if (U.flag & USER_AUTOSAVE) {
    wm->autosavetimer = WM_event_timer_add(wm, nullptr, TIMERAUTOSAVE, timestep);
  }
}

void wm_autosave_timer_begin(wmWindowManager *wm)
{
  wm_autosave_timer_begin_ex(wm, U.savetime * 60.0);
}

void wm_autosave_timer_end(wmWindowManager *wm)
{
  if (wm->autosavetimer) {
    WM_event_timer_remove(wm, nullptr, wm->autosavetimer);
    wm->autosavetimer = nullptr;
  }
}

void WM_file_autosave_init(wmWindowManager *wm)
{
  wm_autosave_timer_begin(wm);
}

void wm_autosave_timer(Main *bmain, wmWindowManager *wm, wmTimer * /*wt*/)
{
  wm_autosave_timer_end(wm);

  /* If a modal operator is running, don't autosave because we might not be in
   * a valid state to save. But try again in 10ms.
   * Angelo: a passive modal (#OPTYPE_MODAL_PASSIVE) is no operation in progress. The chat's input
   * handler runs in every window that shows the chat, so counting it meant no auto-save at all. */
  for (wmWindow &win : wm->windows) {
    for (wmEventHandler &handler_base : win.runtime->modalhandlers) {
      if (handler_base.type == WM_HANDLER_TYPE_OP) {
        wmEventHandler_Op *handler = reinterpret_cast<wmEventHandler_Op *>(&handler_base);
        if (handler->op && !(handler->op->type->flag & OPTYPE_MODAL_PASSIVE)) {
          wm_autosave_timer_begin_ex(wm, 0.01);
          return;
        }
      }
    }
  }

  wm->autosave_scheduled = false;
  if (!wm_autosave_write_try(bmain, wm)) {
    wm->autosave_scheduled = true;
  }
  /* Restart the timer after file write, just in case file write takes a long time. */
  wm_autosave_timer_begin(wm);
}

void wm_autosave_delete()
{
  char fallback_path[FILE_MAX];
  wm_autosave_location(fallback_path);

  char filepath_quit[FILE_MAX];
  BLI_path_join(filepath_quit, sizeof(filepath_quit), BKE_tempdir_base(), BLENDER_QUIT_FILE);

  /* Promote the newest owned autosave to quit.blend only when Global Undo is disabled, no fresh
   * quit.blend was written at exit, and the autosave belongs to the current document. Never call
   * BKE_appdir_folder_id() here because wm_autosave_delete() runs after BKE_appdir_exit(). */
  std::string promoted;
  if ((U.uiflag & USER_GLOBALUNDO) == 0 && !wm_angelo_quit_written &&
      !wm_angelo_owned_autosaves.empty())
  {
    const AngeloOwnedAutosave &latest = wm_angelo_owned_autosaves.back();
    if (latest.doc_id == wm_angelo_document_id && BLI_exists(latest.filepath.c_str())) {
      std::string receipt_body;
      const bool had_receipt = !latest.receipt_path.empty() &&
                               wm_angelo_read_private_receipt(latest.receipt_path, &receipt_body);
      if (BLI_rename_overwrite(latest.filepath.c_str(), filepath_quit) == 0) {
        promoted = wm_angelo_canonical_path(latest.filepath.c_str());
        const std::string note = wm_angelo_recovery_note_path(latest.filepath.c_str());
        const std::string quit_note = wm_angelo_recovery_note_path(filepath_quit);
        if (BLI_exists(note.c_str())) {
          BLI_rename_overwrite(note.c_str(), quit_note.c_str());
        }
        else if (BLI_exists(quit_note.c_str())) {
          BLI_delete(quit_note.c_str(), false, false);
        }
        wm_angelo_remove_private_receipt(latest.receipt_path);
        if (had_receipt && !latest.quit_receipt_path.empty() && latest.written_valid) {
          /* Atomic rename inside tempdir preserves the descriptor-verified identity; never
           * re-stat /tmp/quit.blend by path. */
          wm_angelo_write_private_receipt(latest.quit_receipt_path, receipt_body);
        }
        else if (!latest.quit_receipt_path.empty()) {
          wm_angelo_remove_private_receipt(latest.quit_receipt_path);
        }
      }
    }
  }

  auto cleanup_one = [&](const char *path, const std::string &receipt_path) {
    if (path == nullptr || path[0] == '\0') {
      return;
    }
    const std::string canon = wm_angelo_canonical_path(path);
    if (!promoted.empty() && wm_angelo_same_path(canon, promoted)) {
      return;
    }
    if (BLI_exists(path)) {
      BLI_delete(path, false, false);
    }
    const std::string note = wm_angelo_recovery_note_path(path);
    if (BLI_exists(note.c_str())) {
      BLI_delete(note.c_str(), false, false);
    }
    if (!receipt_path.empty()) {
      wm_angelo_remove_private_receipt(receipt_path);
    }
  };

  for (const AngeloOwnedAutosave &entry : wm_angelo_owned_autosaves) {
    cleanup_one(entry.filepath.c_str(), entry.receipt_path);
  }
  wm_angelo_owned_autosaves.clear();
  if (BLI_exists(fallback_path)) {
    cleanup_one(fallback_path, "");
  }
}

static wmOperatorStatus wm_save_auto_save_exec(bContext *C, wmOperator *op)
{
  const bool success = WM_autosave_write(CTX_wm_manager(C), CTX_data_main(C), op->reports);
  return success ? OPERATOR_FINISHED : OPERATOR_CANCELLED;
}

void WM_OT_save_auto_save(wmOperatorType *ot)
{
  ot->name = "Save Autosave";
  ot->idname = "WM_OT_save_auto_save";
  ot->description = "Create an autosave in the temp directory for the current file";

  ot->exec = wm_save_auto_save_exec;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Shared Operator Properties
 * \{ */

/** Use for loading factory startup & preferences. */
static void read_factory_reset_props(wmOperatorType *ot)
{
  PropertyRNA *prop;

  /* So it's possible to reset app-template settings without resetting other defaults. */
  prop = RNA_def_boolean(ot->srna,
                         "use_factory_startup_app_template_only",
                         false,
                         "Factory Startup App-Template Only",
                         "");
  RNA_def_property_flag(prop, PROP_HIDDEN | PROP_SKIP_SAVE);
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Initialize `WM_OT_open_*` Properties
 *
 * Check if load_ui was set by the caller.
 * Fall back to user preference when file flags not specified.
 *
 * \{ */

void wm_open_init_load_ui(wmOperator *op, bool use_prefs)
{
  PropertyRNA *prop = RNA_struct_find_property(op->ptr, "load_ui");
  if (!RNA_property_is_set(op->ptr, prop)) {
    bool value = use_prefs ? ((U.flag & USER_FILENOUI) == 0) : ((G.fileflags & G_FILE_NO_UI) == 0);

    RNA_property_boolean_set(op->ptr, prop, value);
  }
}

/** How #wm_open_init_use_scripts resolves the default for "use_scripts". */
enum class OpenTrust {
  /** The default trust for the operator's "filepath" property. */
  FilePath,
  /** Keep the trust of the current session. */
  CurrentSession,
  /** The path this operator holds isn't the path the recovered file will have. */
  Recover,
};

/**
 * Return true if the script auto-execution should be cleared based on #WM_file_autoexec_init.
 */
[[nodiscard]] static bool wm_open_init_use_scripts(wmOperator *op, const OpenTrust source_of_trust)
{
  PropertyRNA *prop = RNA_struct_find_property(op->ptr, "use_scripts");
  if (RNA_property_is_set(op->ptr, prop)) {
    return false;
  }

  bool value = false;
  switch (source_of_trust) {
    case OpenTrust::FilePath: {
      char filepath[FILE_MAX] = "";
      if (PropertyRNA *prop_filepath = RNA_struct_find_property(op->ptr, "filepath")) {
        RNA_property_string_get(op->ptr, prop_filepath, filepath);
      }

      if (filepath[0] == '\0') {
        /* The file selector before a file is chosen, excluded paths are checked once it's set. */
        value = G.autoexec_override.value_or((U.flag & USER_SCRIPT_AUTOEXEC_DISABLE) == 0);
      }
      else {
        value = BKE_autoexec_default_trust_source(filepath,
                                                  {
                                                      .skip_overrides = false,
                                                      .canonicalize = true,
                                                      .strip_filename = true,
                                                  });
      }
      break;
    }
    case OpenTrust::CurrentSession: {
      /* Keep the trust of the current session rather than the preference. */
      value = (G.f & G_FLAG_SCRIPT_AUTOEXEC) != 0;
      break;
    }
    case OpenTrust::Recover: {
      /* It may be in an excluded path so disable auto-execution,
       * the user may still opt-in. */
      value = G.autoexec_override.value_or(false);
      break;
    }
  }

  RNA_property_boolean_set(op->ptr, prop, value);
  return true;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Startup File Save Operator
 * \{ */

/**
 * \see #wm_file_write wraps #BLO_write_file in a similar way.
 * \return success.
 */
static wmOperatorStatus wm_homefile_write_exec(bContext *C, wmOperator *op)
{
  if (!wm_file_undo_restore_admit(op->reports)) {
    return OPERATOR_CANCELLED;
  }
  /* Angelo: as for a save (#wm_file_write). */
  const bke::angelo::DocumentResumeScope resume_scope;
  Main *bmain = CTX_data_main(C);
  wmWindowManager *wm = CTX_wm_manager(C);
  wmWindow *win = CTX_wm_window(C);
  char filepath[FILE_MAX];
  int fileflags;

  const char *app_template = U.app_template[0] ? U.app_template : nullptr;
  const std::optional<std::string> cfgdir = BKE_appdir_folder_id_create(BLENDER_USER_CONFIG,
                                                                        app_template);
  if (!cfgdir.has_value()) {
    BKE_report(op->reports, RPT_ERROR, "Unable to create user config path");
    return OPERATOR_CANCELLED;
  }

  /* NOTE: either #BKE_CB_EVT_SAVE_POST or #BKE_CB_EVT_SAVE_POST_FAIL must run.
   * Runs at the end of this function, don't return beforehand. */
  BKE_callback_exec_string(bmain, "", BKE_CB_EVT_SAVE_PRE);
  ed::asset::pre_save_assets(bmain);

  /* Check current window and close it if temp. */
  if (win && WM_window_is_temp_screen(win)) {
    if (!wm_window_close_request(C, wm, win)) {
      BKE_callback_exec_string(bmain, "", BKE_CB_EVT_SAVE_POST_FAIL);
      return OPERATOR_CANCELLED;
    }
  }

  /* Update keymaps in user preferences. */
  WM_keyconfig_update(wm);

  BLI_path_join(filepath, sizeof(filepath), cfgdir->c_str(), BLENDER_STARTUP_FILE);

  CLOG_INFO_NOCHECK(&LOG, "Writing startup file: \"%s\" ", filepath);

  ED_editors_flush_edits(bmain);

  /* Force save as regular blend file. */
  fileflags = G.fileflags & ~G_FILE_COMPRESS;

  BlendFileWriteParams blend_write_params{};
  blend_write_params.use_durable = true;
  /* Make all paths absolute when saving the startup file.
   * On load the `G.main->filepath` will be empty so the paths
   * won't have a base for resolving the relative paths. */
  blend_write_params.remap_mode = BLO_WRITE_PATH_REMAP_ABSOLUTE;
  /* Don't apply any path changes to the current blend file. */
  blend_write_params.use_save_as_copy = true;

  const bool success = BLO_write_file(
      bmain, filepath, fileflags, &blend_write_params, op->reports);

  BKE_callback_exec_string(bmain, "", success ? BKE_CB_EVT_SAVE_POST : BKE_CB_EVT_SAVE_POST_FAIL);

  if (success) {
    BKE_report(op->reports, RPT_INFO, "Startup file saved");
    return OPERATOR_FINISHED;
  }
  CLOG_WARN(&LOG, "Failed to write startup file");
  return OPERATOR_CANCELLED;
}

static wmOperatorStatus wm_homefile_write_invoke(bContext *C,
                                                 wmOperator *op,
                                                 const wmEvent * /*event*/)
{
  if (!U.app_template[0]) {
    return WM_operator_confirm_ex(C,
                                  op,
                                  IFACE_("Overwrite Startup File"),
                                  IFACE_("Angelo will start next time as it is now."),
                                  IFACE_("Overwrite"),
                                  ui::AlertIcon::Question,
                                  false);
  }

  /* A different message if this is overriding a specific template startup file. */
  char display_name[FILE_MAX];
  BLI_path_to_display_name(display_name, sizeof(display_name), IFACE_(U.app_template));
  std::string message = fmt::format(
      fmt::runtime(IFACE_("Template \"{}\" will start next time as it is now.")),
      IFACE_(display_name));
  return WM_operator_confirm_ex(C,
                                op,
                                IFACE_("Overwrite Template Startup File"),
                                message.c_str(),
                                IFACE_("Overwrite"),
                                ui::AlertIcon::Question,
                                false);
}

void WM_OT_save_homefile(wmOperatorType *ot)
{
  ot->name = "Save Startup File";
  ot->idname = "WM_OT_save_homefile";
  ot->description = "Make the current file the default startup file";

  ot->invoke = wm_homefile_write_invoke;
  ot->exec = wm_homefile_write_exec;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Write Preferences Operator
 * \{ */

/* Only save the prefs block. operator entry. */
static wmOperatorStatus wm_userpref_write_exec(bContext *C, wmOperator *op)
{
  wmWindowManager *wm = CTX_wm_manager(C);

  /* Update keymaps in user preferences. */
  WM_keyconfig_update(wm);

  const bool success = BKE_blendfile_userdef_write_all(op->reports);

  return success ? OPERATOR_FINISHED : OPERATOR_CANCELLED;
}

void WM_OT_save_userpref(wmOperatorType *ot)
{
  ot->name = "Save Preferences";
  ot->idname = "WM_OT_save_userpref";
  ot->description = "Make the current preferences default";

  ot->invoke = WM_operator_confirm;
  ot->exec = wm_userpref_write_exec;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Read Preferences Operator
 * \{ */

/**
 * When reading preferences, there are some exceptions for values which are reset.
 */
static void wm_userpref_read_exceptions(UserDef *userdef_curr, const UserDef *userdef_prev)
{
#define USERDEF_RESTORE(member) \
  { \
    userdef_curr->member = userdef_prev->member; \
  } \
  ((void)0)

  /* Current visible preferences category. */
  USERDEF_RESTORE(space_data.section_active);

#undef USERDEF_RESTORE
}

static void rna_struct_update_when_changed(bContext *C,
                                           Main *bmain,
                                           PointerRNA *ptr_a,
                                           PointerRNA *ptr_b)
{
  CollectionPropertyIterator iter;
  PropertyRNA *iterprop = RNA_struct_iterator_property(ptr_a->type);
  BLI_assert(ptr_a->type == ptr_b->type);
  RNA_property_collection_begin(ptr_a, iterprop, &iter);
  for (; iter.valid; RNA_property_collection_next(&iter)) {
    PropertyRNA *prop = static_cast<PropertyRNA *>(iter.ptr.data);
    if (STREQ(RNA_property_identifier(prop), "rna_type")) {
      continue;
    }
    switch (RNA_property_type(prop)) {
      case PROP_POINTER: {
        PointerRNA ptr_sub_a = RNA_property_pointer_get(ptr_a, prop);
        PointerRNA ptr_sub_b = RNA_property_pointer_get(ptr_b, prop);
        rna_struct_update_when_changed(C, bmain, &ptr_sub_a, &ptr_sub_b);
        break;
      }
      case PROP_COLLECTION:
        /* Don't handle collections. */
        break;
      default: {
        if (!RNA_property_equals(bmain, ptr_a, ptr_b, prop, RNA_EQ_STRICT)) {
          RNA_property_update(C, ptr_b, prop);
        }
      }
    }
  }
  RNA_property_collection_end(&iter);
}

static void wm_userpref_update_when_changed(bContext *C,
                                            Main *bmain,
                                            UserDef *userdef_prev,
                                            UserDef *userdef_curr)
{
  PointerRNA ptr_a = RNA_pointer_create_discrete(nullptr, RNA_Preferences, userdef_prev);
  PointerRNA ptr_b = RNA_pointer_create_discrete(nullptr, RNA_Preferences, userdef_curr);
  const bool is_dirty = userdef_curr->runtime.is_dirty;

  rna_struct_update_when_changed(C, bmain, &ptr_a, &ptr_b);

  WM_reinit_gizmomap_all(bmain);
  WM_keyconfig_reload(C);

  userdef_curr->runtime.is_dirty = is_dirty;
}

static wmOperatorStatus wm_userpref_read_exec(bContext *C, wmOperator *op)
{
  if (!wm_file_undo_restore_admit(op->reports)) {
    return OPERATOR_CANCELLED;
  }
  Main *bmain = CTX_data_main(C);
  const bool use_data = false;
  const bool use_userdef = true;
  const bool use_factory_settings = STREQ(op->type->idname, "WM_OT_read_factory_userpref");
  const bool use_factory_settings_app_template_only =
      (use_factory_settings && RNA_boolean_get(op->ptr, "use_factory_startup_app_template_only"));

  BKE_callback_exec_null(bmain, BKE_CB_EVT_EXTENSION_REPOS_UPDATE_PRE);

  UserDef U_backup = dna::shallow_copy(U);

  wmHomeFileRead_Params read_homefile_params{};
  read_homefile_params.use_data = use_data;
  read_homefile_params.use_userdef = use_userdef;
  read_homefile_params.use_factory_settings = use_factory_settings;
  read_homefile_params.use_factory_settings_app_template_only =
      use_factory_settings_app_template_only;
  read_homefile_params.use_empty_data = false;
  read_homefile_params.filepath_startup_override = nullptr;
  read_homefile_params.app_template_override = WM_init_state_app_template_get();
  if (!wm_homefile_read(C, &read_homefile_params, op->reports)) {
    /* Angelo: every repos-update PRE has its POST, also when the read was refused. */
    BKE_callback_exec_null(CTX_data_main(C), BKE_CB_EVT_EXTENSION_REPOS_UPDATE_POST);
    return OPERATOR_CANCELLED;
  }

  wm_userpref_read_exceptions(&U, &U_backup);
  SET_FLAG_FROM_TEST(G.f, use_factory_settings, G_FLAG_USERPREF_NO_SAVE_ON_EXIT);

  wm_userpref_update_when_changed(C, bmain, &U_backup, &U);

  if (use_factory_settings) {
    U.runtime.is_dirty = true;

    /* Default to Interface if Developer Tools section is active before Load Factory Preferences.
     */
    if (U.space_data.section_active == USER_SECTION_DEVELOPER_TOOLS &&
        !(U.flag & USER_DEVELOPER_UI))
    {
      U.space_data.section_active = USER_SECTION_INTERFACE;
    }
  }

  BKE_callback_exec_null(bmain, BKE_CB_EVT_EXTENSION_REPOS_UPDATE_POST);

  /* Needed to recalculate UI scaling values (eg, #UserDef.inv_scale_factor). */
  wm_window_clear_drawable(bmain->wm.first());

  WM_event_add_notifier(C, NC_WINDOW, nullptr);
  WM_event_add_notifier(C, NC_UI | ND_UI_FONT, nullptr);

  return OPERATOR_FINISHED;
}

static wmOperatorStatus wm_userpref_revert_invoke(bContext *C,
                                                  wmOperator *op,
                                                  const wmEvent * /*event*/)
{
  return WM_operator_confirm_ex(C,
                                op,
                                IFACE_("Revert to Saved Preferences"),
                                IFACE_("Reload preferences from the last saved state"),
                                IFACE_("Revert"),
                                blender::ui::AlertIcon::Warning,
                                false);
}

void WM_OT_read_userpref(wmOperatorType *ot)
{
  ot->name = "Load Preferences";
  ot->idname = "WM_OT_read_userpref";
  ot->description = "Load last saved preferences";

  ot->invoke = wm_userpref_revert_invoke;
  ot->exec = wm_userpref_read_exec;
}

static wmOperatorStatus wm_userpref_read_invoke(bContext *C,
                                                wmOperator *op,
                                                const wmEvent * /*event*/)
{
  std::string title;

  const bool template_only = U.app_template[0] &&
                             RNA_boolean_get(op->ptr, "use_factory_startup_app_template_only");

  if (template_only) {
    char display_name[FILE_MAX];
    BLI_path_to_display_name(display_name, sizeof(display_name), IFACE_(U.app_template));
    title = fmt::format(fmt::runtime(IFACE_("Load Factory \"{}\" Preferences.")),
                        IFACE_(display_name));
  }
  else {
    title = IFACE_("Load Factory Preferences");
  }

  return WM_operator_confirm_ex(
      C,
      op,
      title.c_str(),
      IFACE_("To make changes to Preferences permanent, use \"Save Preferences\""),
      IFACE_("Load"),
      ui::AlertIcon::Warning,
      false);
}

void WM_OT_read_factory_userpref(wmOperatorType *ot)
{
  ot->name = "Load Factory Preferences";
  ot->idname = "WM_OT_read_factory_userpref";
  ot->description =
      "Load factory default preferences. "
      "To make changes to preferences permanent, use \"Save Preferences\"";

  ot->invoke = wm_userpref_read_invoke;
  ot->exec = wm_userpref_read_exec;

  read_factory_reset_props(ot);
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Read File History Operator
 * \{ */

static wmOperatorStatus wm_history_file_read_exec(bContext * /*C*/, wmOperator * /*op*/)
{
  ED_file_read_bookmarks();
  wm_history_file_read();
  return OPERATOR_FINISHED;
}

void WM_OT_read_history(wmOperatorType *ot)
{
  ot->name = "Reload History File";
  ot->idname = "WM_OT_read_history";
  ot->description = "Reloads history and bookmarks";

  ot->invoke = WM_operator_confirm;
  ot->exec = wm_history_file_read_exec;

  /* This operator is only used for loading settings from a previous blender install. */
  ot->flag = OPTYPE_INTERNAL;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Read Startup & Preferences Operator
 *
 * Both #WM_OT_read_homefile & #WM_OT_read_factory_settings.
 * \{ */

static wmOperatorStatus wm_homefile_read_exec(bContext *C, wmOperator *op)
{
  if (!wm_file_restore_admit(op->reports)) {
    return OPERATOR_CANCELLED;
  }
  const bool use_factory_startup_and_userdef = STREQ(op->type->idname,
                                                     "WM_OT_read_factory_settings");
  const bool use_factory_settings = use_factory_startup_and_userdef ||
                                    RNA_boolean_get(op->ptr, "use_factory_startup");
  const bool use_factory_settings_app_template_only =
      (use_factory_startup_and_userdef &&
       RNA_boolean_get(op->ptr, "use_factory_startup_app_template_only"));

  bool use_userdef = false;
  char filepath_buf[FILE_MAX];
  const char *filepath = nullptr;
  UserDef U_backup = dna::shallow_copy(U);

  if (!use_factory_settings) {
    PropertyRNA *prop = RNA_struct_find_property(op->ptr, "filepath");

    /* This can be used when loading of a start-up file should only change
     * the scene content but keep the blender UI as it is. */
    wm_open_init_load_ui(op, true);
    SET_FLAG_FROM_TEST(G.fileflags, !RNA_boolean_get(op->ptr, "load_ui"), G_FILE_NO_UI);

    if (RNA_property_is_set(op->ptr, prop)) {
      RNA_property_string_get(op->ptr, prop, filepath_buf);
      filepath = filepath_buf;
      if (BLI_access(filepath, R_OK)) {
        BKE_reportf(
            op->reports, RPT_ERROR, "Cannot read alternative start-up file: \"%s\"", filepath);
        return OPERATOR_CANCELLED;
      }
    }
  }
  else {
    if (use_factory_startup_and_userdef) {
      /* Always load UI for factory settings (prefs will re-init). */
      G.fileflags &= ~G_FILE_NO_UI;
      /* Always load preferences with factory settings. */
      use_userdef = true;
    }
  }

  /* Close any user-loaded fonts. */
  BLF_reset_fonts();

  char app_template_buf[sizeof(U.app_template)];
  const char *app_template;
  PropertyRNA *prop_app_template = RNA_struct_find_property(op->ptr, "app_template");
  const bool use_splash = !use_factory_settings && RNA_boolean_get(op->ptr, "use_splash");
  const bool use_empty_data = RNA_boolean_get(op->ptr, "use_empty");

  if (prop_app_template && RNA_property_is_set(op->ptr, prop_app_template)) {
    RNA_property_string_get(op->ptr, prop_app_template, app_template_buf);
    app_template = app_template_buf;

    if (!use_factory_settings) {
      /* Always load preferences when switching templates with own preferences. */
      use_userdef = BKE_appdir_app_template_has_userpref(app_template) ||
                    BKE_appdir_app_template_has_userpref(U.app_template);
    }

    /* Turn override off, since we're explicitly loading a different app-template. */
    WM_init_state_app_template_set(nullptr);
  }
  else {
    /* Normally nullptr, only set when overriding from the command-line. */
    app_template = WM_init_state_app_template_get();
  }

  if (use_userdef) {
    BKE_callback_exec_null(CTX_data_main(C), BKE_CB_EVT_EXTENSION_REPOS_UPDATE_PRE);
  }

  wmHomeFileRead_Params read_homefile_params{};
  read_homefile_params.use_data = true;
  read_homefile_params.use_userdef = use_userdef;
  read_homefile_params.use_factory_settings = use_factory_settings;
  read_homefile_params.use_factory_settings_app_template_only =
      use_factory_settings_app_template_only;
  read_homefile_params.use_empty_data = use_empty_data;
  read_homefile_params.filepath_startup_override = filepath;
  read_homefile_params.app_template_override = app_template;
  if (!wm_homefile_read(C, &read_homefile_params, op->reports)) {
    return OPERATOR_CANCELLED;
  }

  if (use_splash) {
    WM_init_splash(C);
  }

  if (use_userdef) {
    wm_userpref_read_exceptions(&U, &U_backup);
    SET_FLAG_FROM_TEST(G.f, use_factory_settings, G_FLAG_USERPREF_NO_SAVE_ON_EXIT);

    if (use_factory_settings) {
      U.runtime.is_dirty = true;

      /* Default to Interface if Developer Tools section is active before Load Factory Settings. */
      if (U.space_data.section_active == USER_SECTION_DEVELOPER_TOOLS &&
          !(U.flag & USER_DEVELOPER_UI))
      {
        U.space_data.section_active = USER_SECTION_INTERFACE;
      }
    }
  }

  if (use_userdef) {
    BLT_lang_set(nullptr);
    BKE_callback_exec_null(CTX_data_main(C), BKE_CB_EVT_EXTENSION_REPOS_UPDATE_POST);
  }

  if (G.fileflags & G_FILE_NO_UI) {
    ED_outliner_select_sync_from_all_tag(C);
  }

  return OPERATOR_FINISHED;
}

static void wm_homefile_read_after_dialog_callback(bContext *C, void *user_data)
{
  WM_operator_name_call_with_properties(C,
                                        "WM_OT_read_homefile",
                                        wm::OpCallContext::ExecDefault,
                                        static_cast<IDProperty *>(user_data),
                                        nullptr);
}

static wmOperatorStatus wm_homefile_read_invoke(bContext *C,
                                                wmOperator *op,
                                                const wmEvent * /*event*/)
{
  if (wm_operator_close_file_dialog_if_needed(C, op, wm_homefile_read_after_dialog_callback)) {
    return OPERATOR_INTERFACE;
  }
  return wm_homefile_read_exec(C, op);
}

static void read_homefile_props(wmOperatorType *ot)
{
  PropertyRNA *prop;

  prop = RNA_def_string(ot->srna, "app_template", "Template", sizeof(U.app_template), "", "");
  RNA_def_property_flag(prop, PROP_HIDDEN | PROP_SKIP_SAVE);

  prop = RNA_def_boolean(
      ot->srna,
      "use_empty",
      false,
      "Empty",
      "After loading, remove everything except scenes, windows, and workspaces. This makes it "
      "possible to load the startup file with its scene configuration and window layout intact, "
      "but no objects, materials, animations, ...");
  RNA_def_property_flag(prop, PROP_HIDDEN | PROP_SKIP_SAVE);
}

void WM_OT_read_homefile(wmOperatorType *ot)
{
  PropertyRNA *prop;
  ot->name = "Reload Start-Up File";
  ot->idname = "WM_OT_read_homefile";
  ot->description = "Open the default file";

  ot->invoke = wm_homefile_read_invoke;
  ot->exec = wm_homefile_read_exec;

  prop = RNA_def_string_file_path(ot->srna,
                                  "filepath",
                                  nullptr,
                                  FILE_MAX,
                                  "File Path",
                                  "Path to an alternative start-up file");
  RNA_def_property_flag(prop, PROP_HIDDEN);

  /* So scripts can use an alternative start-up file without the UI. */
  prop = RNA_def_boolean(
      ot->srna, "load_ui", true, "Load UI", "Load user interface setup from the .blend file");
  RNA_def_property_flag(prop, PROP_HIDDEN | PROP_SKIP_SAVE);

  /* So the splash can be kept open after loading a file (for templates). */
  prop = RNA_def_boolean(ot->srna, "use_splash", false, "Splash", "");
  RNA_def_property_flag(prop, PROP_HIDDEN | PROP_SKIP_SAVE);

  /* So scripts can load factory-startup without resetting preferences
   * (which has other implications such as reloading all add-ons).
   * Match naming for `--factory-startup` command line argument. */
  prop = RNA_def_boolean(ot->srna,
                         "use_factory_startup",
                         false,
                         "Factory Startup",
                         "Load the default ('factory startup') blend file. "
                         "This is independent of the normal start-up file that the user can save");
  RNA_def_property_flag(prop, PROP_HIDDEN | PROP_SKIP_SAVE);
  read_factory_reset_props(ot);

  read_homefile_props(ot);

  /* Omit poll to run in background mode. */
}

static std::string wm_close_file_activities_text();
static void wm_generic_callback_free_user_data_idproperties(void *user_data);

static wmOperatorStatus wm_read_factory_settings_invoke(bContext *C,
                                                        wmOperator *op,
                                                        const wmEvent * /*event*/)
{
  const bool unsaved = wm_file_or_session_data_has_unsaved_changes(CTX_data_main(C),
                                                                   CTX_wm_manager(C));
  std::string title;
  const bool template_only = U.app_template[0] &&
                             RNA_boolean_get(op->ptr, "use_factory_startup_app_template_only");

  if (template_only) {
    char display_name[FILE_MAX];
    BLI_path_to_display_name(display_name, sizeof(display_name), IFACE_(U.app_template));
    title = fmt::format(fmt::runtime(IFACE_("Load Factory \"{}\" Startup File and Preferences")),
                        IFACE_(display_name));
  }
  else {
    title = IFACE_("Load Factory Default Startup File and Preferences");
  }

  const std::string message =
      std::string(unsaved ?
                      IFACE_("To make changes to Preferences permanent, use \"Save Preferences\".\n"
                             "Warning: Your file is unsaved! Proceeding will abandon your changes.") :
                      IFACE_("To make changes to Preferences permanent, use \"Save Preferences\".")) +
      wm_close_file_activities_text();
  return WM_operator_confirm_ex(
      C, op, title.c_str(), message.c_str(), IFACE_("Load"), ui::AlertIcon::Warning, false);
}

void WM_OT_read_factory_settings(wmOperatorType *ot)
{
  ot->name = "Load Factory Settings";
  ot->idname = "WM_OT_read_factory_settings";
  ot->description =
      "Load factory default startup file and preferences. "
      "To make changes permanent, use \"Save Startup File\" and \"Save Preferences\"";

  ot->invoke = wm_read_factory_settings_invoke;
  ot->exec = wm_homefile_read_exec;
  /* Omit poll to run in background mode. */

  read_factory_reset_props(ot);

  read_homefile_props(ot);
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Open Main .blend File Utilities
 * \{ */

/**
 * Wrap #WM_file_read, shared by file reading operators.
 */
static bool wm_file_read_opwrap(bContext *C,
                                const char *filepath,
                                const bool use_scripts_autoexec_check,
                                ReportList *reports,
                                const FileIdentity *angelo_expected = nullptr)
{
  if (!wm_file_restore_admit(reports)) {
    return false;
  }
  /* XXX: wm in context is not set correctly after #WM_file_read -> crash. */
  /* Do it before for now, but is this correct with multiple windows? */
  WM_event_add_notifier(C, NC_WINDOW, nullptr);

  const bool success = WM_file_read(
      C, filepath, use_scripts_autoexec_check, reports, angelo_expected);

  return success;
}

/* Generic operator state utilities. */

static void create_operator_state(wmOperatorType *ot, int first_state)
{
  PropertyRNA *prop = RNA_def_int(
      ot->srna, "state", first_state, INT32_MIN, INT32_MAX, "State", "", INT32_MIN, INT32_MAX);
  RNA_def_property_flag(prop, PROP_SKIP_SAVE);
  RNA_def_property_flag(prop, PROP_HIDDEN);
}

static int get_operator_state(wmOperator *op)
{
  return RNA_int_get(op->ptr, "state");
}

static void set_next_operator_state(wmOperator *op, int state)
{
  RNA_int_set(op->ptr, "state", state);
}

struct OperatorDispatchTarget {
  int state;
  wmOperatorStatus (*run)(bContext *C, wmOperator *op);
};

static wmOperatorStatus operator_state_dispatch(bContext *C,
                                                wmOperator *op,
                                                OperatorDispatchTarget *targets)
{
  int state = get_operator_state(op);
  for (int i = 0; targets[i].run; i++) {
    OperatorDispatchTarget target = targets[i];
    if (target.state == state) {
      return target.run(C, op);
    }
  }
  BLI_assert_unreachable();
  return OPERATOR_CANCELLED;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Open Main .blend File Operator
 * \{ */

enum {
  OPEN_MAINFILE_STATE_DISCARD_CHANGES,
  OPEN_MAINFILE_STATE_SELECT_FILE_PATH,
  OPEN_MAINFILE_STATE_OPEN,
};

static wmOperatorStatus wm_open_mainfile_dispatch(bContext *C, wmOperator *op);

static void wm_open_mainfile_after_dialog_callback(bContext *C, void *user_data)
{
  WM_operator_name_call_with_properties(C,
                                        "WM_OT_open_mainfile",
                                        wm::OpCallContext::InvokeDefault,
                                        static_cast<IDProperty *>(user_data),
                                        nullptr);
}

static wmOperatorStatus wm_open_mainfile__discard_changes_exec(bContext *C, wmOperator *op)
{
  if (RNA_boolean_get(op->ptr, "display_file_selector")) {
    set_next_operator_state(op, OPEN_MAINFILE_STATE_SELECT_FILE_PATH);
  }
  else {
    set_next_operator_state(op, OPEN_MAINFILE_STATE_OPEN);
  }

  if (wm_operator_close_file_dialog_if_needed(C, op, wm_open_mainfile_after_dialog_callback)) {
    return OPERATOR_INTERFACE;
  }
  return wm_open_mainfile_dispatch(C, op);
}

static wmOperatorStatus wm_open_mainfile__select_file_path_exec(bContext *C, wmOperator *op)
{
  set_next_operator_state(op, OPEN_MAINFILE_STATE_OPEN);

  Main *bmain = CTX_data_main(C);
  const char *blendfile_path = BKE_main_blendfile_path(bmain);

  if (CTX_wm_window(C) == nullptr) {
    /* In rare cases this could happen, when trying to invoke in background
     * mode on load for example. Don't use poll for this because exec()
     * can still run without a window. */
    BKE_report(op->reports, RPT_ERROR, "Context window not set");
    return OPERATOR_CANCELLED;
  }

  /* If possible, get the name of the most recently used `.blend` file. */
  const std::string recent_filepath = wm_recent_filepath_get(bmain);
  if (!recent_filepath.empty()) {
    blendfile_path = recent_filepath.c_str();
  }

  RNA_string_set(op->ptr, "filepath", blendfile_path);
  wm_open_init_load_ui(op, true);
  const bool use_scripts_autoexec_check = wm_open_init_use_scripts(op, OpenTrust::FilePath);
  UNUSED_VARS(use_scripts_autoexec_check); /* The user can set this in the UI. */
  op->customdata = nullptr;

  WM_event_add_fileselect(C, op);

  return OPERATOR_RUNNING_MODAL;
}

static wmOperatorStatus wm_open_mainfile__open(bContext *C, wmOperator *op)
{
  if (!wm_file_restore_admit(op->reports)) {
    return OPERATOR_CANCELLED;
  }
  char filepath[FILE_MAX];
  bool success;

  RNA_string_get(op->ptr, "filepath", filepath);
  BLI_path_canonicalize_native(filepath, sizeof(filepath));

  /* For file opening, also print in console for warnings, not only errors. */
  BKE_report_print_level_set(op->reports, RPT_WARNING);

  /* Re-use last loaded setting so we can reload a file without changing. */
  wm_open_init_load_ui(op, false);
  const bool use_scripts_autoexec_check = wm_open_init_use_scripts(op, OpenTrust::CurrentSession);

  /* Angelo: the file this very open must read (the engine link's checked asset), carried on the call so no other
   * load (one a handler starts while the operator is dispatched) can take it. Malformed: refused, closed. */
  std::optional<FileIdentity> angelo_expected;
  const std::string expect_text = RNA_string_get(op->ptr, "angelo_expect_identity");
  if (!expect_text.empty()) {
    angelo_expected = wm_angelo_parse_identity(expect_text);
    if (!angelo_expected) {
      BKE_reportf(op->reports,
                  RPT_ERROR,
                  "Cannot read file \"%s\": it is not the file that was checked",
                  filepath);
      return OPERATOR_CANCELLED;
    }
  }

  SET_FLAG_FROM_TEST(G.fileflags, !RNA_boolean_get(op->ptr, "load_ui"), G_FILE_NO_UI);
  SET_FLAG_FROM_TEST(G.f, RNA_boolean_get(op->ptr, "use_scripts"), G_FLAG_SCRIPT_AUTOEXEC);
  success = wm_file_read_opwrap(C,
                                filepath,
                                use_scripts_autoexec_check,
                                op->reports,
                                angelo_expected ? &*angelo_expected : nullptr);

  if (success) {
    if (G.fileflags & G_FILE_NO_UI) {
      ED_outliner_select_sync_from_all_tag(C);
    }
    ED_view3d_local_collections_reset(C, (G.fileflags & G_FILE_NO_UI) != 0);

    ED_file_read_bookmarks();

    return OPERATOR_FINISHED;
  }
  return OPERATOR_CANCELLED;
}

static OperatorDispatchTarget wm_open_mainfile_dispatch_targets[] = {
    {OPEN_MAINFILE_STATE_DISCARD_CHANGES, wm_open_mainfile__discard_changes_exec},
    {OPEN_MAINFILE_STATE_SELECT_FILE_PATH, wm_open_mainfile__select_file_path_exec},
    {OPEN_MAINFILE_STATE_OPEN, wm_open_mainfile__open},
    {0, nullptr},
};

static wmOperatorStatus wm_open_mainfile_dispatch(bContext *C, wmOperator *op)
{
  return operator_state_dispatch(C, op, wm_open_mainfile_dispatch_targets);
}

static wmOperatorStatus wm_open_mainfile_invoke(bContext *C,
                                                wmOperator *op,
                                                const wmEvent * /*event*/)
{
  return wm_open_mainfile_dispatch(C, op);
}

static wmOperatorStatus wm_open_mainfile_exec(bContext *C, wmOperator *op)
{
  return wm_open_mainfile__open(C, op);
}

static std::string wm_open_mainfile_get_description(bContext * /*C*/,
                                                    wmOperatorType * /*ot*/,
                                                    PointerRNA *ptr)
{
  if (!RNA_struct_property_is_set(ptr, "filepath")) {
    return "";
  }

  char filepath[FILE_MAX];
  RNA_string_get(ptr, "filepath", filepath);

  BLI_stat_t stats;
  if (BLI_stat(filepath, &stats) == -1) {
    return fmt::format("{}\n\n{}", filepath, TIP_("File Not Found"));
  }

  /* Date. */
  const tm mod_time = date_string::localtime_safe(stats.st_mtime);
  const time_t ts_now = time(nullptr);
  const tm now_tm = date_string::localtime_safe(ts_now);
  const char *lang = BLT_lang_get();
  std::string modified_s = blender::date_string::datetime(mod_time,
                                                          lang,
                                                          date_string::DateFormat(U.date_format),
                                                          date_string::TimeFormat(U.time_format),
                                                          &now_tm,
                                                          TIP_("Today"),
                                                          TIP_("Yesterday"));

  /* Size. */
  char size_str[FILELIST_DIRENTRY_SIZE_LEN];
  BLI_filelist_entry_size_to_string(nullptr, uint64_t(stats.st_size), false, size_str);

  return fmt::format(
      "{}\n\n{}: {}\n{}: {}", filepath, TIP_("Modified"), modified_s, TIP_("Size"), size_str);
}

/* Currently fits in a pointer. */
struct FileRuntime {
  bool is_untrusted;
};
BLI_STATIC_ASSERT(sizeof(FileRuntime) <= sizeof(void *), "Struct must not exceed pointer size");

static bool wm_open_mainfile_check(bContext * /*C*/, wmOperator *op)
{
  FileRuntime *file_info = reinterpret_cast<FileRuntime *>(&op->customdata);
  PropertyRNA *prop = RNA_struct_find_property(op->ptr, "use_scripts");
  bool is_untrusted = false;
  char filepath[FILE_MAX];

  RNA_string_get(op->ptr, "filepath", filepath);

  /* Excluded paths can't be trusted, unless the command line overrides the preference. */
  if (((U.flag & USER_SCRIPT_AUTOEXEC_DISABLE) == 0) && !G.autoexec_override.has_value()) {
    /* The file selector may start without a path, e.g. an unsaved session. */
    if ((filepath[0] != '\0') && BKE_autoexec_match(filepath, true, true)) {
      RNA_property_boolean_set(op->ptr, prop, false);
      is_untrusted = true;
    }
  }

  if (file_info) {
    file_info->is_untrusted = is_untrusted;
  }

  return is_untrusted;
}

static void wm_open_mainfile_ui(bContext * /*C*/, wmOperator *op)
{
  FileRuntime *file_info = reinterpret_cast<FileRuntime *>(&op->customdata);
  ui::Layout &layout = *op->layout;
  const char *autoexec_text;

  layout.prop(op->ptr, "load_ui", UI_ITEM_NONE, std::nullopt, ICON_NONE);

  ui::Layout &col = layout.column(false);
  if (file_info->is_untrusted) {
    autoexec_text = IFACE_("Trusted Source [Untrusted Path]");
    col.active_set(false);
    col.enabled_set(false);
  }
  else {
    autoexec_text = IFACE_("Trusted Source");
  }

  col.prop(op->ptr, "use_scripts", UI_ITEM_NONE, autoexec_text, ICON_NONE);
}

static void wm_open_mainfile_def_property_use_scripts(wmOperatorType *ot)
{
  RNA_def_boolean(ot->srna,
                  "use_scripts",
                  false,
                  "Trusted Source",
                  "Allow .blend file to execute scripts automatically, default available from "
                  "system preferences");
}

void WM_OT_open_mainfile(wmOperatorType *ot)
{
  ot->name = "Open";
  ot->idname = "WM_OT_open_mainfile";
  ot->description = "Open a Blender file";
  ot->get_description = wm_open_mainfile_get_description;

  ot->invoke = wm_open_mainfile_invoke;
  ot->exec = wm_open_mainfile_exec;
  ot->check = wm_open_mainfile_check;
  ot->ui = wm_open_mainfile_ui;
  /* Omit window poll so this can work in background mode. */

  WM_operator_properties_filesel(ot,
                                 FILE_TYPE_FOLDER | FILE_TYPE_BLENDER,
                                 FILE_BLENDER,
                                 FILE_OPENFILE,
                                 WM_FILESEL_FILEPATH,
                                 FILE_DEFAULTDISPLAY,
                                 FILE_SORT_DEFAULT);

  RNA_def_boolean(
      ot->srna, "load_ui", true, "Load UI", "Load user interface setup in the .blend file");

  wm_open_mainfile_def_property_use_scripts(ot);

  PropertyRNA *prop = RNA_def_boolean(
      ot->srna, "display_file_selector", true, "Display File Selector", "");
  RNA_def_property_flag(prop, PROP_SKIP_SAVE);
  /* Angelo: "device:low:high", the file this open must read (#WM_file_read's `angelo_expected`). */
  prop = RNA_def_string(ot->srna,
                        "angelo_expect_identity",
                        nullptr,
                        0, /* Any length: read whole, parsed strictly (never into a fixed buffer). */
                        "Expected File",
                        "The identity of the file this open must read; empty: any");
  RNA_def_property_flag(prop, PropertyFlag(PROP_HIDDEN | PROP_SKIP_SAVE));

  create_operator_state(ot, OPEN_MAINFILE_STATE_DISCARD_CHANGES);
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Reload (revert) Main .blend File Operator
 * \{ */

static wmOperatorStatus wm_revert_mainfile_invoke(bContext *C,
                                                  wmOperator *op,
                                                  const wmEvent * /*event*/)
{
  std::string message = IFACE_("Any unsaved changes will be lost.");
  if (ED_image_should_save_modified(CTX_data_main(C))) {
    message += "\n";
    message += IFACE_("Warning: There are unsaved external image(s).");
  }
  message += wm_close_file_activities_text();

  return WM_operator_confirm_ex(C,
                                op,
                                IFACE_("Revert to the Saved File"),
                                message.c_str(),
                                IFACE_("Revert"),
                                ui::AlertIcon::Warning,
                                false);
}

static wmOperatorStatus wm_revert_mainfile_exec(bContext *C, wmOperator *op)
{
  if (!wm_file_restore_admit(op->reports)) {
    return OPERATOR_CANCELLED;
  }
  Main *bmain = CTX_data_main(C);
  bool success;
  char filepath[FILE_MAX];

  const bool use_scripts_autoexec_check = wm_open_init_use_scripts(op, OpenTrust::CurrentSession);

  SET_FLAG_FROM_TEST(G.f, RNA_boolean_get(op->ptr, "use_scripts"), G_FLAG_SCRIPT_AUTOEXEC);

  STRNCPY(filepath, BKE_main_blendfile_path(bmain));
  success = wm_file_read_opwrap(C, filepath, use_scripts_autoexec_check, op->reports);

  if (success) {
    return OPERATOR_FINISHED;
  }
  return OPERATOR_CANCELLED;
}

static bool wm_revert_mainfile_poll(bContext * /*C*/)
{
  const char *blendfile_path = BKE_main_blendfile_path_from_global();
  return (blendfile_path[0] != '\0');
}

void WM_OT_revert_mainfile(wmOperatorType *ot)
{
  ot->name = "Revert";
  ot->idname = "WM_OT_revert_mainfile";
  ot->description = "Reload the saved file";

  ot->invoke = wm_revert_mainfile_invoke;
  ot->exec = wm_revert_mainfile_exec;
  ot->poll = wm_revert_mainfile_poll;

  wm_open_mainfile_def_property_use_scripts(ot);
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Recover Last Session Operator
 * \{ */

bool WM_file_recover_last_session(bContext *C,
                                  const bool use_scripts_autoexec_check,
                                  ReportList *reports)
{
  if (!wm_file_restore_admit(reports)) {
    return false;
  }
  char filepath[FILE_MAX];
  BLI_path_join(filepath, sizeof(filepath), BKE_tempdir_base(), BLENDER_QUIT_FILE);
  G.fileflags |= G_FILE_RECOVER_READ;
  const bool success = wm_file_read_opwrap(C, filepath, use_scripts_autoexec_check, reports);
  G.fileflags &= ~G_FILE_RECOVER_READ;
  if (success) {
    wm_angelo_recovery_note_read(CTX_data_main(C), filepath);
  }
  return success;
}

static wmOperatorStatus wm_recover_last_session_impl(bContext *C,
                                                     wmOperator *op,
                                                     const bool use_scripts_autoexec_check)
{
  if (!wm_file_restore_admit(op->reports)) {
    return OPERATOR_CANCELLED;
  }
  SET_FLAG_FROM_TEST(G.f, RNA_boolean_get(op->ptr, "use_scripts"), G_FLAG_SCRIPT_AUTOEXEC);
  if (WM_file_recover_last_session(C, use_scripts_autoexec_check, op->reports)) {
    if (!G.background) {
      wmOperatorType *ot = op->type;
      PointerRNA *props_ptr = MEM_new<PointerRNA>(__func__, WM_operator_properties_create_ptr(ot));
      RNA_boolean_set(props_ptr, "use_scripts", true);
      wm_test_autorun_revert_action_set(ot, props_ptr);
    }
    return OPERATOR_FINISHED;
  }
  return OPERATOR_CANCELLED;
}

static wmOperatorStatus wm_recover_last_session_exec(bContext *C, wmOperator *op)
{
  const bool use_scripts_autoexec_check = wm_open_init_use_scripts(op, OpenTrust::Recover);
  return wm_recover_last_session_impl(C, op, use_scripts_autoexec_check);
}

static void wm_recover_last_session_after_dialog_callback(bContext *C, void *user_data)
{
  WM_operator_name_call_with_properties(C,
                                        "WM_OT_recover_last_session",
                                        wm::OpCallContext::ExecDefault,
                                        static_cast<IDProperty *>(user_data),
                                        nullptr);
}

static wmOperatorStatus wm_recover_last_session_invoke(bContext *C,
                                                       wmOperator *op,
                                                       const wmEvent * /*event*/)
{
  const bool use_scripts_autoexec_check = wm_open_init_use_scripts(op, OpenTrust::Recover);

  if (wm_operator_close_file_dialog_if_needed(
          C, op, wm_recover_last_session_after_dialog_callback))
  {
    return OPERATOR_INTERFACE;
  }
  return wm_recover_last_session_impl(C, op, use_scripts_autoexec_check);
}

void WM_OT_recover_last_session(wmOperatorType *ot)
{
  ot->name = "Recover Last Session";
  ot->idname = "WM_OT_recover_last_session";
  ot->description = "Open the last closed file (\"" BLENDER_QUIT_FILE "\")";

  ot->invoke = wm_recover_last_session_invoke;
  ot->exec = wm_recover_last_session_exec;

  wm_open_mainfile_def_property_use_scripts(ot);
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Auto-Save Main .blend File Operator
 * \{ */

static wmOperatorStatus wm_recover_auto_save_exec(bContext *C, wmOperator *op)
{
  if (!wm_file_restore_admit(op->reports)) {
    return OPERATOR_CANCELLED;
  }
  char filepath[FILE_MAX];
  bool success;

  RNA_string_get(op->ptr, "filepath", filepath);
  BLI_path_canonicalize_native(filepath, sizeof(filepath));

  const bool use_scripts_autoexec_check = wm_open_init_use_scripts(op, OpenTrust::Recover);
  SET_FLAG_FROM_TEST(G.f, RNA_boolean_get(op->ptr, "use_scripts"), G_FLAG_SCRIPT_AUTOEXEC);

  G.fileflags |= G_FILE_RECOVER_READ;

  success = wm_file_read_opwrap(C, filepath, use_scripts_autoexec_check, op->reports);

  G.fileflags &= ~G_FILE_RECOVER_READ;
  if (success) {
    wm_angelo_recovery_note_read(CTX_data_main(C), filepath);
  }

  if (success) {
    if (!G.background) {
      wmOperatorType *ot = op->type;
      PointerRNA *props_ptr = MEM_new<PointerRNA>(__func__, WM_operator_properties_create_ptr(ot));
      RNA_boolean_set(props_ptr, "use_scripts", true);
      wm_test_autorun_revert_action_set(ot, props_ptr);
    }
    return OPERATOR_FINISHED;
  }
  return OPERATOR_CANCELLED;
}

static void wm_recover_auto_save_after_dialog_callback(bContext *C, void *user_data)
{
  IDProperty *properties = static_cast<IDProperty *>(user_data);
  wmOperatorType *ot = WM_operatortype_find("WM_OT_recover_auto_save", false);
  PointerRNA props = RNA_pointer_create_discrete(nullptr, ot->srna, properties);
  RNA_boolean_set(&props, "activities_confirmed", true);
  WM_operator_name_call_with_properties(
      C, "WM_OT_recover_auto_save", wm::OpCallContext::InvokeDefault, properties, nullptr);
}

static wmOperatorStatus wm_recover_auto_save_invoke(bContext *C,
                                                    wmOperator *op,
                                                    const wmEvent * /*event*/)
{
  /* Recovering replaces the document, so running work it would end is named first, before the
   * file browser (#WM_quit_activity_set); the confirmation's Continue opens the browser. */
  if (!G.background && WM_quit_activities_any() &&
      !RNA_boolean_get(op->ptr, "activities_confirmed"))
  {
    const bool offer_save = (U.uiflag & USER_SAVE_PROMPT) &&
                            wm_file_or_session_data_has_unsaved_changes(CTX_data_main(C),
                                                                        CTX_wm_manager(C));
    wmGenericCallback *callback = MEM_new<wmGenericCallback>(__func__);
    callback->exec = wm_recover_auto_save_after_dialog_callback;
    callback->user_data = IDP_CopyProperty(op->properties);
    callback->free_user_data = wm_generic_callback_free_user_data_idproperties;
    wm_close_file_dialog(C, callback, offer_save, false);
    return OPERATOR_INTERFACE;
  }
  char filepath[FILE_MAX];

  wm_autosave_location(filepath);
  RNA_string_set(op->ptr, "filepath", filepath);
  const bool use_scripts_autoexec_check = wm_open_init_use_scripts(op, OpenTrust::Recover);
  UNUSED_VARS(use_scripts_autoexec_check); /* The user can set this in the UI. */
  WM_event_add_fileselect(C, op);

  return OPERATOR_RUNNING_MODAL;
}

void WM_OT_recover_auto_save(wmOperatorType *ot)
{
  ot->name = "Recover Auto Save";
  ot->idname = "WM_OT_recover_auto_save";
  ot->description = "Open an automatically saved file to recover it";

  ot->invoke = wm_recover_auto_save_invoke;
  ot->exec = wm_recover_auto_save_exec;

  WM_operator_properties_filesel(ot,
                                 FILE_TYPE_BLENDER,
                                 FILE_BLENDER,
                                 FILE_OPENFILE,
                                 WM_FILESEL_FILEPATH,
                                 FILE_VERTICALDISPLAY,
                                 FILE_SORT_TIME);

  wm_open_mainfile_def_property_use_scripts(ot);

  /* Set by the close-file confirmation's Continue, so the browser then opens without asking again. */
  PropertyRNA *prop = RNA_def_boolean(
      ot->srna, "activities_confirmed", false, "Activities Confirmed", "");
  RNA_def_property_flag(prop, PROP_HIDDEN | PROP_SKIP_SAVE);
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Popup Shared Utilities
 * \{ */

static void popup_block_wm_generic_callback_free(void *arg)
{
  wmGenericCallback *action = static_cast<wmGenericCallback *>(arg);
  WM_generic_callback_free(action);
}

static void wm_generic_callback_free_user_data_idproperties(void *user_data)
{
  IDProperty *properties = static_cast<IDProperty *>(user_data);
  IDP_FreeProperty(properties);
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Save Modified Images Dialog
 * \{ */

static bool wm_show_save_modified_images_dialog(const Main *bmain, wmOperator *op)
{
  PropertyRNA *prop = RNA_struct_find_property(op->ptr, "show_save_modified_images_dialog");
  const bool show_save_image_dialog = prop ? RNA_property_boolean_get(op->ptr, prop) : false;

  /* Toggle RNA property "show_save_modified_images_dialog" to false to prevent opening the popup
   * dialog in an infinite loop. */
  if (show_save_image_dialog) {
    RNA_property_boolean_set(op->ptr, prop, false);
  }

  return !G.background && U.save_modified_images == USER_SAVE_MODIFIED_IMAGES_ASK &&
         show_save_image_dialog && ED_image_save_all_modified_info(bmain, nullptr) > 0;
}

static void wm_block_save_modified_images_cancel(bContext *C, void *arg_block, void * /*arg_data*/)
{
  wmWindow *win = CTX_wm_window(C);
  popup_block_close(C, win, static_cast<ui::Block *>(arg_block));
}

static void wm_block_save_modified_images_save(bContext *C, void *arg_block, void *arg_data)
{
  if (!wm_save_restore_admit(CTX_wm_reports(C))) {
    return;
  }

  const Main *bmain = CTX_data_main(C);
  wmWindowManager *wm = bmain->wm.first();
  wmGenericCallback *callback = WM_generic_callback_steal(
      static_cast<wmGenericCallback *>(arg_data));

  wmWindow *win = CTX_wm_window(C);
  popup_block_close(C, win, static_cast<ui::Block *>(arg_block));

  if (wm->runtime->save_modified_images_when_file_is_saved && ED_image_should_save_modified(bmain))
  {
    ReportList *reports = CTX_wm_reports(C);
    bool is_successful = ED_image_save_all_modified(C, reports);
    if (!is_successful) {
      WM_report_banner_show(wm, win);
    }
  }

  callback->exec(C, callback->user_data);
  WM_generic_callback_free(callback);
}

static void wm_block_save_modified_images_cancel_button(ui::Block *block,
                                                        wmGenericCallback *post_action)
{
  ui::Button *but = uiDefIconTextBut(
      block, ui::ButtonType::But, ICON_NONE, IFACE_("Cancel"), 0, 0, 0, UI_UNIT_Y, nullptr, "");
  button_func_set(but, wm_block_save_modified_images_cancel, block, post_action);
  button_drawflag_disable(but, ui::BUT_TEXT_LEFT);
}

static void wm_block_save_modified_images_save_button(ui::Block *block,
                                                      wmGenericCallback *post_action)
{
  ui::Button *but = uiDefIconTextBut(
      block, ui::ButtonType::But, ICON_NONE, IFACE_("Save"), 0, 0, 0, UI_UNIT_Y, nullptr, "");
  button_func_set(but, wm_block_save_modified_images_save, block, post_action);
  button_drawflag_disable(but, ui::BUT_TEXT_LEFT);
  button_flag_enable(but, ui::BUT_ACTIVE_DEFAULT);
}

static void wm_block_image_save_errors(ui::Layout &layout, ReportList &reports)
{
  for (Report &report : reports.list) {
    ui::Layout &row = layout.column(false);
    row.scale_y_set(0.6f);
    row.separator();

    /* Error messages created in ED_image_save_all_modified_info() can be long,
     * but are made to separate into two parts at first colon between text and paths.
     */
    char *message = BLI_strdupn(report.message, report.len);
    char *path_info = strstr(message, ": ");
    if (path_info) {
      /* Terminate message string at colon. */
      path_info[1] = '\0';
      /* Skip over the ": ". */
      path_info += 2;
    }
    uiItemL_ex(&row, message, ICON_NONE, false, true);
    if (path_info) {
      uiItemL_ex(&row, path_info, ICON_NONE, false, true);
    }
    MEM_delete(message);
  }
}

static const char *save_modified_images_dialog_name = "save_modified_images_popup";

static ui::Block *block_create_save_modified_images_dialog(bContext *C, ARegion *region, void *arg)
{
  wmGenericCallback *post_action = static_cast<wmGenericCallback *>(arg);
  Main *bmain = CTX_data_main(C);
  wmWindowManager *wm = bmain->wm.first();

  ui::Block *block = block_begin(
      C, region, save_modified_images_dialog_name, ui::EmbossType::Emboss);
  block_flag_enable(
      block, ui::BLOCK_KEEP_OPEN | ui::BLOCK_LOOP | ui::BLOCK_NO_WIN_CLIP | ui::BLOCK_NUMSELECT);
  block_theme_style_set(block, ui::BLOCK_THEME_STYLE_POPUP);

  ui::Layout &layout = *uiItemsAlertBox(
      block, (bmain->colorspace.is_missing_opencolorio_config) ? 44 : 34, ui::AlertIcon::Info);

  /* Title. */
  uiItemL_ex(
      &layout, RPT_("Images are not automatically saved with the file"), ICON_NONE, true, false);

  /* Image Saving Warnings. */
  ReportList reports;
  BKE_reports_init(&reports, RPT_STORE);
  uint modified_images_count = ED_image_save_all_modified_info(bmain, &reports);
  wm_block_image_save_errors(layout, reports);

  /* Modified Images Checkbox. */
  std::string message = fmt::format(fmt::runtime(RPT_("Save {} modified image(s)")),
                                    modified_images_count);
  layout.separator();
  uiDefButV(block,
            ui::ButtonType::Checkbox,
            message,
            0,
            0,
            0,
            UI_UNIT_Y,
            &wm->runtime->save_modified_images_when_file_is_saved,
            0,
            0,
            "");

  BKE_reports_free(&reports);

  layout.separator(2.0f);

  /* Buttons. */
#ifdef _WIN32
  const bool windows_layout = true;
#else
  const bool windows_layout = false;
#endif

  if (windows_layout) {
    /* Windows standard layout. */

    ui::Layout &split = layout.split(0.0f, true);
    split.scale_y_set(1.2f);

    split.column(false);
    wm_block_save_modified_images_save_button(block, post_action);

    split.column(false);
    /* Empty space. */

    split.column(false);
    wm_block_save_modified_images_cancel_button(block, post_action);
  }
  else {
    /* Non-Windows layout (macOS and Linux). */

    ui::Layout &split = layout.split(0.3f, true);
    split.scale_y_set(1.2f);

    split.column(false);
    /* Empty space. */

    ui::Layout &split_right = split.split(0.1f, true);

    split_right.column(false);
    /* Empty space. */

    split_right.column(false);
    wm_block_save_modified_images_cancel_button(block, post_action);

    split_right.column(false);
    wm_block_save_modified_images_save_button(block, post_action);
  }

  block_bounds_set_centered(block, 14 * UI_SCALE_FAC);
  return block;
}

static void wm_save_modified_images_dialog(bContext *C, wmGenericCallback *post_action)
{
  if (!ui::popup_block_name_exists(CTX_wm_screen(C), save_modified_images_dialog_name)) {
    ui::popup_block_invoke(C,
                           block_create_save_modified_images_dialog,
                           post_action,
                           popup_block_wm_generic_callback_free);
  }
  else {
    WM_generic_callback_free(post_action);
  }
}

static void wm_operator_save_modified_images_dialog(bContext *C,
                                                    wmOperator *op,
                                                    wmGenericCallbackFn post_action_fn)
{
  wmGenericCallback *callback = MEM_new<wmGenericCallback>(__func__);
  callback->exec = post_action_fn;
  callback->user_data = IDP_CopyProperty(op->properties);
  callback->free_user_data = wm_generic_callback_free_user_data_idproperties;
  wm_save_modified_images_dialog(C, callback);
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Save Main .blend File Operator
 *
 * Both #WM_OT_save_as_mainfile & #WM_OT_save_mainfile.
 * \{ */

static void wm_filepath_default(const Main *bmain, char *filepath)
{
  if (bmain->filepath[0] == '\0') {
    char filename_untitled[FILE_MAXFILE];
    /* While a filename need not be UTF8, at this point the constructed name should be UTF8. */
    SNPRINTF_UTF8(filename_untitled, "%s.blend", DATA_("Untitled"));
    BLI_path_filename_ensure(filepath, FILE_MAX, filename_untitled);
  }
}

static void save_set_compress(wmOperator *op)
{
  PropertyRNA *prop;

  prop = RNA_struct_find_property(op->ptr, "compress");
  if (!RNA_property_is_set(op->ptr, prop)) {
    const char *blendfile_path = BKE_main_blendfile_path_from_global();
    if (blendfile_path[0] != '\0') { /* Keep flag for existing file. */
      RNA_property_boolean_set(op->ptr, prop, (G.fileflags & G_FILE_COMPRESS) != 0);
    }
    else { /* Use userdef for new file. */
      RNA_property_boolean_set(op->ptr, prop, (U.flag & USER_FILECOMPRESS) != 0);
    }
  }
}

static void save_set_filepath(bContext *C, wmOperator *op)
{
  Main *bmain = CTX_data_main(C);
  PropertyRNA *prop;
  char filepath[FILE_MAX];

  prop = RNA_struct_find_property(op->ptr, "filepath");
  if (!RNA_property_is_set(op->ptr, prop)) {
    const char *blendfile_path = BKE_main_blendfile_path(bmain);
    /* If not saved before, get the name of the most recently used `.blend` file. */
    if (blendfile_path[0] == '\0') {
      STRNCPY(filepath, wm_recent_filepath_get(bmain).c_str());
    }
    else {
      STRNCPY(filepath, blendfile_path);
    }

    /* For convenience when using "Save As" on asset system files:
     * Replace `.asset.blend` extension with just `.blend`.
     * Asset system files must not be overridden (except by the asset system),
     * there are further checks to prevent this entirely. */
    if (bmain->is_asset_edit_file && StringRef(filepath).endswith(BLENDER_ASSET_FILE_SUFFIX)) {
      filepath[strlen(filepath) - strlen(BLENDER_ASSET_FILE_SUFFIX)] = '\0';
      BLI_path_extension_ensure(filepath, FILE_MAX, ".blend");
    }

    wm_filepath_default(bmain, filepath);
    RNA_property_string_set(op->ptr, prop, filepath);
  }
}

static wmOperatorStatus wm_save_as_mainfile_invoke(bContext *C,
                                                   wmOperator *op,
                                                   const wmEvent * /*event*/)
{
  if (!wm_save_restore_admit(op->reports)) {
    return OPERATOR_CANCELLED;
  }

  if (wm_show_save_modified_images_dialog(CTX_data_main(C), op)) {
    wm_operator_save_modified_images_dialog(C, op, [](bContext *C, void *user_data) {
      WM_operator_name_call_with_properties(C,
                                            "WM_OT_save_as_mainfile",
                                            wm::OpCallContext::InvokeDefault,
                                            static_cast<IDProperty *>(user_data),
                                            nullptr);
    });
    return OPERATOR_INTERFACE;
  }

  save_set_compress(op);
  save_set_filepath(C, op);

  PropertyRNA *prop = RNA_struct_find_property(op->ptr, "relative_remap");
  if (!RNA_property_is_set(op->ptr, prop)) {
    RNA_property_boolean_set(op->ptr, prop, (U.flag & USER_RELPATHS));
  }

  WM_event_add_fileselect(C, op);

  return OPERATOR_RUNNING_MODAL;
}

/* Function used for #WM_OT_save_mainfile too. */
static wmOperatorStatus wm_save_as_mainfile_exec(bContext *C, wmOperator *op)
{
  const bool is_save_as = (op->type->invoke == wm_save_as_mainfile_invoke);

  /* Angelo: consume this save's own question number before any early return (including save
   * admission refusal, review r10 SHOULD) so operator map entries never leak and nested saves
   * inside callbacks never inherit the answer (review r9 MUST 2, MUST 3). */
  const int dialog_answer = !is_save_as ? wm_angelo_dialog_answer : 0;
  if (!is_save_as) {
    wm_angelo_dialog_answer = 0;
  }
  const bool answers_restored_question = !is_save_as &&
                                         op->customdata == &wm_angelo_confirmed_save;
  const AngeloRestoredQuestion restored_entry = wm_angelo_restored_questions.pop_default(
      op, AngeloRestoredQuestion{});
  if (restored_entry.question > 0) {
    wm_angelo_open_questions.remove(restored_entry.question);
  }
  const int restored_answer = answers_restored_question ? restored_entry.question : 0;
  const int save_answer = answers_restored_question ? restored_answer : dialog_answer;

  if (answers_restored_question &&
      (restored_entry.question <= 0 ||
       !wm_angelo_question_matches_document(
           CTX_data_main(C), restored_entry.document_gen, restored_entry.filepath)))
  {
    return OPERATOR_CANCELLED;
  }

  if (!wm_save_restore_admit(op->reports)) {
    return OPERATOR_CANCELLED;
  }

  Main *bmain = CTX_data_main(C);
  char filepath[FILE_MAX];
  const bool use_save_as_copy = is_save_as && RNA_boolean_get(op->ptr, "copy");

  PropertyRNA *prop = RNA_struct_find_property(op->ptr, "incremental");
  const bool is_incremental = prop ? RNA_property_boolean_get(op->ptr, prop) : false;

  if (U.save_modified_images == USER_SAVE_MODIFIED_IMAGES_ALWAYS &&
      ED_image_save_all_modified_info(bmain, nullptr) > 0)
  {
    ReportList *reports = CTX_wm_reports(C);
    const bool is_successful = ED_image_save_all_modified(C, reports);
    if (!is_successful) {
      WM_report_banner_show(bmain->wm.first(), CTX_wm_window(C));
    }
  }
  else if (wm_show_save_modified_images_dialog(bmain, op)) {
    wm_operator_save_modified_images_dialog(C, op, [](bContext *C, void *user_data) {
      WM_operator_name_call_with_properties(C,
                                            "WM_OT_save_mainfile",
                                            wm::OpCallContext::ExecDefault,
                                            static_cast<IDProperty *>(user_data),
                                            nullptr);
    });
    return OPERATOR_INTERFACE;
  }

  /* We could expose all options to the users however in most cases remapping
   * existing relative paths is a good default.
   * Users can manually make their paths relative & absolute if they wish. */
  const eBLO_WritePathRemap remap_mode = RNA_boolean_get(op->ptr, "relative_remap") ?
                                             BLO_WRITE_PATH_REMAP_RELATIVE :
                                             BLO_WRITE_PATH_REMAP_NONE;
  save_set_compress(op);

  const bool is_filepath_set = RNA_struct_property_is_set(op->ptr, "filepath");
  if (is_filepath_set) {
    RNA_string_get(op->ptr, "filepath", filepath);
    BLI_path_canonicalize_native(filepath, sizeof(filepath));
  }
  else {
    STRNCPY(filepath, BKE_main_blendfile_path(bmain));
  }

  if (filepath[0] == '\0') {
    BKE_report(op->reports,
               RPT_ERROR,
               "Unable to save an unsaved file with an empty or unset \"filepath\" property");
    return OPERATOR_CANCELLED;
  }

  if ((is_save_as == false) && is_incremental) {
    char head[FILE_MAXFILE], tail[FILE_MAXFILE];
    ushort digits;
    int num = BLI_path_sequence_decode(filepath, head, sizeof(head), tail, sizeof(tail), &digits);
    /* Numbers greater than INT_MAX return 0, resulting in always appending "1" to the name. */
    if (num == 0 && digits == 0) {
      /* This does nothing if there are no numbers at the end of the head. */
      BLI_str_rstrip_digits(head);
    }

    const int tries_limit = 1000;
    int tries = 0;
    bool in_use = true;
    do {
      num++;
      tries++;
      BLI_path_sequence_encode(filepath, sizeof(filepath), head, tail, digits, num);
      in_use = BLI_exists(filepath);
    } while (in_use && tries < tries_limit && num < INT_MAX);
    if (in_use) {
      BKE_report(op->reports, RPT_ERROR, "Unable to find an available incremented file name");
      return OPERATOR_CANCELLED;
    }
  }

  if (!wm_angelo_save_admit(bmain, op, filepath)) {
    return OPERATOR_CANCELLED;
  }

  const int fileflags_orig = G.fileflags;
  int fileflags = G.fileflags;

  /* Set compression flag. */
  SET_FLAG_FROM_TEST(fileflags, RNA_boolean_get(op->ptr, "compress"), G_FILE_COMPRESS);

  /* Angelo: this save passed #wm_angelo_save_admit, so its own write passes the write admission.
   * Save and restore outer state so nested saves in callbacks never clobber or inherit it. */
  const std::string outer_admitted_write = wm_angelo_admitted_write;
  const bool outer_dialog_save = wm_angelo_dialog_save;
  wm_angelo_dialog_save = false;
  wm_angelo_admitted_write = filepath;
  const bool success = wm_file_write(
      C, filepath, fileflags, remap_mode, use_save_as_copy, op->reports, save_answer);
  wm_angelo_admitted_write = outer_admitted_write;
  wm_angelo_dialog_save = outer_dialog_save;

  if ((op->flag & OP_IS_INVOKE) == 0) {
    /* OP_IS_INVOKE is set when the operator is called from the GUI.
     * If it is not set, the operator is called from a script and
     * shouldn't influence G.fileflags. */
    G.fileflags = fileflags_orig;
  }

  if (success == false) {
    return OPERATOR_CANCELLED;
  }
#ifdef WITH_PYTHON
  /* The person's own save trusts their registered texts (never a confined thread's; Angelo). */
  BPY_angelo_autorun_trust_saved(bmain);
#endif

  const char *filename = BLI_path_basename(filepath);

  if (is_incremental) {
    BKE_reportf(op->reports, RPT_INFO, "Saved incremental as \"%s\"", filename);
  }
  else if (is_save_as) {
    /* use_save_as_copy depends upon is_save_as. */
    if (use_save_as_copy) {
      BKE_reportf(op->reports, RPT_INFO, "Saved copy as \"%s\"", filename);
    }
    else {
      BKE_reportf(op->reports, RPT_INFO, "Saved as \"%s\"", filename);
    }
  }
  else {
    BKE_reportf(op->reports, RPT_INFO, "Saved \"%s\"", filename);
  }

  if (!use_save_as_copy) {
    /* If saved file is the active one, there are technically no more compatibility issues, the
     * file on disk now matches the currently opened data version-wise. */
    bmain->has_forward_compatibility_issues = false;
    IMB_colormanagement_file_save_post(bmain);

    /* If saved file is the active one, notify WM so that saved status and window title can be
     * updated. */
    WM_event_add_notifier(C, NC_WM | ND_FILESAVE, nullptr);
    wm_angelo_background_saved_state(CTX_wm_manager(C), true);
    /* Angelo: the person chose where this document lives now (confirmed, Save As, incremental). */
    wm_angelo_restored_unconfirmed.clear();
    if (wmWindowManager *wm = CTX_wm_manager(C)) {
      /* Restart auto-save timer to avoid unnecessary unexpected freezing (because of auto-save)
       * when often saving manually. */
      wm_autosave_timer_end(wm);
      wm_autosave_timer_begin(wm);
      wm->autosave_scheduled = false;
    }
  }

  ED_file_read_bookmarks();

  if (!is_save_as && RNA_boolean_get(op->ptr, "exit")) {
    wm_exit_schedule_delayed(C);
  }

  return OPERATOR_FINISHED;
}

static bool wm_save_mainfile_check(bContext * /*C*/, wmOperator *op)
{
  char filepath[FILE_MAX];
  RNA_string_get(op->ptr, "filepath", filepath);
  if (!BKE_blendfile_extension_check(filepath)) {
    /* NOTE(@ideasman42): some users would prefer #BLI_path_extension_replace(),
     * we have had some nitpicking bug reports about this.
     * Always adding the extension as users may use '.' as part of the file-name. */
    BLI_path_extension_ensure(filepath, FILE_MAX, ".blend");
    RNA_string_set(op->ptr, "filepath", filepath);
    return true;
  }
  return false;
}

static std::string wm_save_as_mainfile_get_name(wmOperatorType *ot, PointerRNA *ptr)
{
  if (RNA_boolean_get(ptr, "copy")) {
    return CTX_IFACE_(ot->translation_context, "Save Copy");
  }
  return "";
}

static std::string wm_save_as_mainfile_get_description(bContext * /*C*/,
                                                       wmOperatorType * /*ot*/,
                                                       PointerRNA *ptr)
{
  if (RNA_boolean_get(ptr, "copy")) {
    return BLI_strdup(TIP_(
        "Save the current file in the desired location but do not make the saved file active"));
  }
  return "";
}

void WM_OT_save_as_mainfile(wmOperatorType *ot)
{
  PropertyRNA *prop;

  ot->name = "Save As";
  ot->idname = "WM_OT_save_as_mainfile";
  ot->description = "Save the current file in the desired location";

  ot->invoke = wm_save_as_mainfile_invoke;
  ot->exec = wm_save_as_mainfile_exec;
  ot->get_name = wm_save_as_mainfile_get_name;
  ot->get_description = wm_save_as_mainfile_get_description;
  ot->check = wm_save_mainfile_check;
  /* Omit window poll so this can work in background mode. */

  WM_operator_properties_filesel(ot,
                                 FILE_TYPE_FOLDER | FILE_TYPE_BLENDER,
                                 FILE_BLENDER,
                                 FILE_SAVE,
                                 WM_FILESEL_FILEPATH,
                                 FILE_DEFAULTDISPLAY,
                                 FILE_SORT_DEFAULT);
  RNA_def_boolean(ot->srna, "compress", false, "Compress", "Write compressed .blend file");
  RNA_def_boolean(ot->srna,
                  "relative_remap",
                  true,
                  "Remap Relative",
                  "Remap relative paths when saving to a different directory");
  prop = RNA_def_boolean(
      ot->srna,
      "copy",
      false,
      "Save Copy",
      "Save a copy of the actual working state but does not make saved file active");
  RNA_def_property_flag(prop, PROP_SKIP_SAVE);

  prop = RNA_def_boolean(
      ot->srna,
      "show_save_modified_images_dialog",
      false,
      "Show Save Modified Images Dialog",
      "Show a popup dialog to save modified images before saving the blend file");
  RNA_def_property_flag(prop, PROP_HIDDEN | PROP_SKIP_SAVE);
}

static wmOperatorStatus wm_save_mainfile_invoke(bContext *C,
                                                wmOperator *op,
                                                const wmEvent * /*event*/)
{
  if (!wm_save_restore_admit(op->reports)) {
    return OPERATOR_CANCELLED;
  }

  const Main *bmain = CTX_data_main(C);
  wmOperatorStatus ret;

  /* Cancel if no active window. */
  if (CTX_wm_window(C) == nullptr) {
    return OPERATOR_CANCELLED;
  }

  if (wm_show_save_modified_images_dialog(bmain, op)) {
    wm_operator_save_modified_images_dialog(C, op, [](bContext *C, void *user_data) {
      WM_operator_name_call_with_properties(C,
                                            "WM_OT_save_mainfile",
                                            wm::OpCallContext::InvokeDefault,
                                            static_cast<IDProperty *>(user_data),
                                            nullptr);
    });
    return OPERATOR_INTERFACE;
  }

  save_set_compress(op);
  save_set_filepath(C, op);

  /* If we're saving for the first time and prefer relative paths -
   * any existing paths will be absolute,
   * enable the option to remap paths to avoid confusion, see: #37240. */
  const char *blendfile_path = BKE_main_blendfile_path_from_global();
  if ((blendfile_path[0] == '\0') && (U.flag & USER_RELPATHS)) {
    PropertyRNA *prop = RNA_struct_find_property(op->ptr, "relative_remap");
    if (!RNA_property_is_set(op->ptr, prop)) {
      RNA_property_boolean_set(op->ptr, prop, true);
    }
  }

  char target[FILE_MAX];
  RNA_string_get(op->ptr, "filepath", target);
  if (WM_angelo_recovery_copy(blendfile_path)) {
    /* Angelo: a Restore's working copy is never saved over: Save asks where, as Save As does. */
    const RecentFile *recent = G.recent_files.first();
    char filepath[FILE_MAX] = "";
    if (recent && !WM_angelo_recovery_copy(recent->filepath)) {
      BLI_path_split_dir_part(recent->filepath, filepath, sizeof(filepath));
    }
    BLI_path_append(filepath, sizeof(filepath), IFACE_("Recovered scene.blend"));
    RNA_string_set(op->ptr, "filepath", filepath);
    WM_event_add_fileselect(C, op);
    ret = OPERATOR_RUNNING_MODAL;
  }
  else if (blendfile_path[0] != '\0') {
    if (BKE_main_needs_overwrite_confirm(bmain)) {
      wm_save_file_overwrite_dialog(C, op);
      ret = OPERATOR_INTERFACE;
    }
    else if (!RNA_boolean_get(op->ptr, "incremental") &&
             wm_angelo_restored_save_unconfirmed(bmain, target))
    {
      /* Angelo: the first Save over the restored document's file asks once. The snapshot from
       * before the Restore stays in the chat whatever the answer. Only the popup's Save carries
       * the confirmation (#wm_angelo_save_admit). */
      const std::string title = fmt::format(
          fmt::runtime(IFACE_("Save the restored scene over \"{}\"?")),
          wm_angelo_display_path(blendfile_path));
      op->customdata = &wm_angelo_confirmed_save;
      const int question = ++wm_angelo_save_question;
      wm_angelo_restored_questions.add_overwrite(
          op,
          AngeloRestoredQuestion{
              question, wm_angelo_document_gen, wm_angelo_canonical_path(target)});
      wm_angelo_open_questions.add(question);
      ret = WM_operator_confirm_ex(C,
                                   op,
                                   title.c_str(),
                                   IFACE_("The snapshot from before the restore stays available."),
                                   IFACE_("Save"),
                                   ui::AlertIcon::Question,
                                   false);
    }
    else {
      ret = wm_save_as_mainfile_exec(C, op);
    }
  }
  else {
    WM_event_add_fileselect(C, op);
    ret = OPERATOR_RUNNING_MODAL;
  }

  return ret;
}

static std::string wm_save_mainfile_get_description(bContext * /*C*/,
                                                    wmOperatorType * /*ot*/,
                                                    PointerRNA *ptr)
{
  if (RNA_boolean_get(ptr, "incremental")) {
    return TIP_(
        "Save the current Blender file with a numerically incremented name that does not "
        "overwrite any existing files");
  }
  return "";
}

static void wm_save_mainfile_cancel(bContext * /*C*/, wmOperator *op)
{
  const AngeloRestoredQuestion entry = wm_angelo_restored_questions.pop_default(
      op, AngeloRestoredQuestion{});
  if (entry.question > 0) {
    wm_angelo_open_questions.remove(entry.question);
  }
}

void WM_OT_save_mainfile(wmOperatorType *ot)
{
  ot->name = "Save Blender File";
  ot->idname = "WM_OT_save_mainfile";
  ot->description = "Save the current Blender file";

  ot->invoke = wm_save_mainfile_invoke;
  ot->exec = wm_save_as_mainfile_exec;
  ot->cancel = wm_save_mainfile_cancel;
  ot->check = wm_save_mainfile_check;
  ot->get_description = wm_save_mainfile_get_description;
  /* Omit window poll so this can work in background mode. */

  PropertyRNA *prop;
  WM_operator_properties_filesel(ot,
                                 FILE_TYPE_FOLDER | FILE_TYPE_BLENDER,
                                 FILE_BLENDER,
                                 FILE_SAVE,
                                 WM_FILESEL_FILEPATH,
                                 FILE_DEFAULTDISPLAY,
                                 FILE_SORT_DEFAULT);
  RNA_def_boolean(ot->srna, "compress", false, "Compress", "Write compressed .blend file");
  RNA_def_boolean(ot->srna,
                  "relative_remap",
                  false,
                  "Remap Relative",
                  "Remap relative paths when saving to a different directory");

  prop = RNA_def_boolean(ot->srna, "exit", false, "Exit", "Exit Angelo after saving");
  RNA_def_property_flag(prop, PROP_HIDDEN | PROP_SKIP_SAVE);

  prop = RNA_def_boolean(ot->srna,
                         "incremental",
                         false,
                         "Incremental",
                         "Save the current Blender file with a numerically incremented name that "
                         "does not overwrite any existing files");
  RNA_def_property_flag(prop, PROP_HIDDEN | PROP_SKIP_SAVE);

  prop = RNA_def_boolean(
      ot->srna,
      "show_save_modified_images_dialog",
      false,
      "Show Save Modified Images Dialog",
      "Show a popup dialog to save modified images before saving the blend file");
  RNA_def_property_flag(prop, PROP_HIDDEN | PROP_SKIP_SAVE);
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Clear Recent Files/Projects List Operators
 * \{ */

enum ClearRecentInclude { CLEAR_RECENT_ALL, CLEAR_RECENT_MISSING };

static const EnumPropertyItem prop_clear_recent_types[] = {
    {CLEAR_RECENT_ALL, "ALL", 0, "All Items", ""},
    {CLEAR_RECENT_MISSING, "MISSING", 0, "Items Not Found", ""},
    {0, nullptr, 0, nullptr, nullptr},
};

static wmOperatorStatus wm_clear_recent_files_invoke(bContext *C,
                                                     wmOperator *op,
                                                     const wmEvent *event)
{
  return WM_operator_props_popup_confirm_ex(
      C, op, event, IFACE_("Clear Recent Files List"), IFACE_("Remove"));
}

static wmOperatorStatus wm_clear_recent_files_exec(bContext * /*C*/, wmOperator *op)
{
  ClearRecentInclude include = static_cast<ClearRecentInclude>(RNA_enum_get(op->ptr, "remove"));

  if (include == CLEAR_RECENT_ALL) {
    wm_history_loaded = true;
    wm_history_files_free();
  }
  else if (include == CLEAR_RECENT_MISSING) {
    wm_history_file_ensure_loaded();
    for (RecentFile &recent : G.recent_files.items_mutable()) {
      if (!BLI_exists(recent.filepath)) {
        wm_history_file_free(&recent);
      }
    }
  }

  wm_history_file_write();

  return OPERATOR_FINISHED;
}

static void wm_clear_recent_files_ui(bContext * /*C*/, wmOperator *op)
{
  ui::Layout &layout = *op->layout;
  layout.use_property_split_set(true);
  layout.use_property_decorate_set(false);

  layout.separator();
  layout.prop(op->ptr, "remove", ui::ITEM_R_TOGGLE, std::nullopt, ICON_NONE);
  layout.separator();
}

void WM_OT_clear_recent_files(wmOperatorType *ot)
{
  ot->name = "Clear Recent Files List";
  ot->idname = "WM_OT_clear_recent_files";
  ot->description = "Clear the recent files list";

  ot->invoke = wm_clear_recent_files_invoke;
  ot->exec = wm_clear_recent_files_exec;
  ot->ui = wm_clear_recent_files_ui;

  /* flags */
  ot->flag = OPTYPE_REGISTER;

  /* props */
  ot->prop = RNA_def_enum(
      ot->srna, "remove", prop_clear_recent_types, CLEAR_RECENT_ALL, "Remove", "");
}

static wmOperatorStatus wm_clear_recent_projects_invoke(bContext *C,
                                                        wmOperator *op,
                                                        const wmEvent *event)
{
  return WM_operator_props_popup_confirm_ex(
      C, op, event, IFACE_("Clear Recent Projects List"), IFACE_("Remove"));
}

static wmOperatorStatus wm_clear_recent_projects_exec(bContext * /*C*/, wmOperator *op)
{
  const ClearRecentInclude include = ClearRecentInclude(RNA_enum_get(op->ptr, "remove"));
  BKE_blender_project_recent_clear(include == CLEAR_RECENT_MISSING);
  return OPERATOR_FINISHED;
}

void WM_OT_clear_recent_projects(wmOperatorType *ot)
{
  ot->name = "Clear Recent Projects List";
  ot->idname = "WM_OT_clear_recent_projects";
  ot->description = "Clear the recent projects list";

  ot->invoke = wm_clear_recent_projects_invoke;
  ot->exec = wm_clear_recent_projects_exec;
  ot->ui = wm_clear_recent_files_ui;

  /* flags */
  ot->flag = OPTYPE_REGISTER;

  /* props */
  ot->prop = RNA_def_enum(
      ot->srna, "remove", prop_clear_recent_types, CLEAR_RECENT_ALL, "Remove", "");
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Auto Script Execution Warning Dialog
 * \{ */

static void wm_block_autorun_warning_ignore(bContext *C, ui::Block *block)
{
  wmWindow *win = CTX_wm_window(C);
  popup_block_close(C, win, block);

  /* Free the data as it's no longer needed. */
  wm_test_autorun_revert_action_set(nullptr, nullptr);
}

static void wm_block_autorun_warning_reload_with_scripts(bContext *C, ui::Block *block)
{
  wmWindow *win = CTX_wm_window(C);
#ifdef WITH_PYTHON
  BPY_angelo_autorun_consent(); /* The person trusts what the warning held back (Angelo). */
#endif

  popup_block_close(C, win, block);

  /* Load file again with scripts enabled.
   * The reload is necessary to allow scripts to run when the files loads. */
  wm_test_autorun_revert_action_exec(C);
}

static void wm_block_autorun_warning_enable_scripts(bContext *C, ui::Block *block)
{
  wmWindow *win = CTX_wm_window(C);
  Main *bmain = CTX_data_main(C);
#ifdef WITH_PYTHON
  BPY_angelo_autorun_consent(); /* The person trusts what the warning held back (Angelo). */
#endif

  popup_block_close(C, win, block);

  /* Force a full refresh, but without reloading the file. */
  for (Scene &scene : bmain->scenes) {
    BKE_scene_free_depsgraph_hash(&scene);
  }
}

/* Build the auto-run warning dialog UI. */
static ui::Block *block_create_autorun_warning(bContext *C, ARegion *region, void * /*arg1*/)
{
  const char *blendfile_path = BKE_main_blendfile_path_from_global();
  wmWindowManager *wm = CTX_wm_manager(C);

  ui::Block *block = block_begin(C, region, "autorun_warning_popup", ui::EmbossType::Emboss);
  block_flag_enable(
      block, ui::BLOCK_KEEP_OPEN | ui::BLOCK_LOOP | ui::BLOCK_NO_WIN_CLIP | ui::BLOCK_NUMSELECT);
  block_theme_style_set(block, ui::BLOCK_THEME_STYLE_POPUP);
  block_emboss_set(block, ui::EmbossType::Emboss);

  const char *title = RPT_(
      "For security reasons, automatic execution of Python scripts "
      "in this file was disabled:");
  const char *message = RPT_("This may lead to unexpected behavior. Allow at your own risk.");

  /* Measure strings to find the longest. */
  const uiStyle *style = ui::style_get_dpi();
  ui::fontstyle_set(&style->widget);
  int text_width = int(BLF_width(style->widget.uifont_id, title, BLF_DRAW_STR_DUMMY_MAX));
  text_width = std::max(text_width,
                        int(BLF_width(style->widget.uifont_id, message, BLF_DRAW_STR_DUMMY_MAX)));

  const int dialog_width = std::max(int(500.0f * UI_SCALE_FAC),
                                    text_width + int(style->columnspace * 2.5));
  const short icon_size = 40 * UI_SCALE_FAC;
  ui::Layout &layout = *uiItemsAlertBox(
      block, style, dialog_width + icon_size, ui::AlertIcon::Error, icon_size);

  /* Title and explanation text. */
  ui::Layout &col = layout.column(true);
  uiItemL_ex(&col, title, ICON_NONE, true, false);
  uiItemL_ex(&col, G.autoexec_fail, ICON_NONE, false, true);
  col.label(message, ICON_NONE);

  layout.separator(2.0f);

  /* Buttons. */
  ui::Button *but;
  ui::Layout &split = layout.split(0.0f, true);
  split.scale_y_set(1.2f);

  /* Empty space. */
  split.column(false).separator();

  split.column(false);

  /* Allow reload if we have a saved file.
   * Otherwise just enable scripts and reset the depsgraphs. */
  if ((blendfile_path[0] != '\0') && wm->file_saved) {
    but = uiDefIconTextBut(block,
                           ui::ButtonType::But,
                           ICON_NONE,
                           IFACE_("Allow Execution"),
                           0,
                           0,
                           50,
                           UI_UNIT_Y,
                           nullptr,
                           TIP_("Reload file with execution of Python scripts enabled"));
    button_func_set(
        but, [block](bContext &C) { wm_block_autorun_warning_reload_with_scripts(&C, block); });
  }
  else {
    but = uiDefIconTextBut(block,
                           ui::ButtonType::But,
                           ICON_NONE,
                           IFACE_("Allow Execution"),
                           0,
                           0,
                           50,
                           UI_UNIT_Y,
                           nullptr,
                           TIP_("Run potentially unsafe scripts in this blend file"));
    button_func_set(but,
                    [block](bContext &C) { wm_block_autorun_warning_enable_scripts(&C, block); });
  }
  button_drawflag_disable(but, ui::BUT_TEXT_LEFT);

  split.column(false);
  but = uiDefIconTextBut(block,
                         ui::ButtonType::But,
                         ICON_NONE,
                         IFACE_("Continue Safely"),
                         0,
                         0,
                         50,
                         UI_UNIT_Y,
                         nullptr,
                         TIP_("Continue using file without Python scripts"));
  button_func_set(but, [block](bContext &C) { wm_block_autorun_warning_ignore(&C, block); });
  button_drawflag_disable(but, ui::BUT_TEXT_LEFT);
  button_flag_enable(but, ui::BUT_ACTIVE_DEFAULT);

  block_bounds_set_centered(block, 14 * UI_SCALE_FAC);

  return block;
}

/**
 * Store the action needed if the user needs to reload the file with Python scripts enabled.
 *
 * When left to nullptr, this is simply revert.
 * When loading files through the recover auto-save or session,
 * we need to revert using other operators.
 */
static struct {
  wmOperatorType *ot;
  PointerRNA *ptr;
} wm_test_autorun_revert_action_data = {nullptr, nullptr};

void wm_test_autorun_revert_action_set(wmOperatorType *ot, PointerRNA *ptr)
{
  BLI_assert(!G.background);
  wm_test_autorun_revert_action_data.ot = nullptr;
  if (wm_test_autorun_revert_action_data.ptr != nullptr) {
    WM_operator_properties_free(wm_test_autorun_revert_action_data.ptr);
    MEM_delete(wm_test_autorun_revert_action_data.ptr);
    wm_test_autorun_revert_action_data.ptr = nullptr;
  }
  wm_test_autorun_revert_action_data.ot = ot;
  wm_test_autorun_revert_action_data.ptr = ptr;
}

void wm_test_autorun_revert_action_exec(bContext *C)
{
  wmOperatorType *ot = wm_test_autorun_revert_action_data.ot;
  PointerRNA *ptr = wm_test_autorun_revert_action_data.ptr;

  /* Use regular revert. */
  if (ot == nullptr) {
    ot = WM_operatortype_find("WM_OT_revert_mainfile", false);
    ptr = MEM_new<PointerRNA>(__func__, WM_operator_properties_create_ptr(ot));
    RNA_boolean_set(ptr, "use_scripts", true);

    /* Set state, so it's freed correctly. */
    wm_test_autorun_revert_action_set(ot, ptr);
  }

  WM_operator_name_call_ptr(C, ot, wm::OpCallContext::ExecDefault, ptr, nullptr);
  wm_test_autorun_revert_action_set(nullptr, nullptr);
}

void wm_test_autorun_warning(bContext *C)
{
  /* Test if any auto-execution of scripts failed. */
  if ((G.f & G_FLAG_SCRIPT_AUTOEXEC_FAIL) == 0) {
    return;
  }

  /* Only show the warning once. */
  if (G.f & G_FLAG_SCRIPT_AUTOEXEC_FAIL_QUIET) {
    return;
  }

  G.f |= G_FLAG_SCRIPT_AUTOEXEC_FAIL_QUIET;

  wmWindowManager *wm = CTX_wm_manager(C);
  wmWindow *win = (wm->runtime->winactive) ? wm->runtime->winactive : wm->windows.first();

  if (win) {
    /* We want this warning on the Main window, not a child window even if active. See #118765. */
    if (win->parent) {
      win = win->parent;
    }

    wmWindow *prevwin = CTX_wm_window(C);
    CTX_wm_window_set(C, win);
#ifdef WITH_PYTHON
    BPY_angelo_autorun_warning_shown(); /* What its "Allow Execution" trusts (Angelo). */
#endif
    ui::popup_block_invoke(C, block_create_autorun_warning, nullptr, nullptr);
    CTX_wm_window_set(C, prevwin);
  }
}

void wm_test_foreign_file_warning(bContext *C)
{
  if (!G_MAIN->is_read_invalid) {
    return;
  }

  G_MAIN->is_read_invalid = false;

  wmWindowManager *wm = CTX_wm_manager(C);
  wmWindow *win = (wm->runtime->winactive) ? wm->runtime->winactive : wm->windows.first();

  if (win) {
    /* We want this warning on the Main window, not a child window even if active. See #118765. */
    if (win->parent) {
      win = win->parent;
    }

    wmWindow *prevwin = CTX_wm_window(C);
    CTX_wm_window_set(C, win);
    alert(C,
          RPT_("Unable to Load File"),
          RPT_("The file is not a valid Blender file."),
          ui::AlertIcon::Error,
          false);

    CTX_wm_window_set(C, prevwin);
  }
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Save File Forward Compatibility Dialog
 * \{ */

static const char *save_file_overwrite_dialog_name = "save_file_overwrite_popup";

static void wm_angelo_invalidate_save_popups(bContext *C)
{
  wmWindowManager *wm = C ? CTX_wm_manager(C) : nullptr;
  Vector<const wmOperator *> restored_ops;
  for (const wmOperator *op : wm_angelo_restored_questions.keys()) {
    restored_ops.append(op);
  }
  if (wm != nullptr) {
    for (wmWindow &win : wm->windows) {
      ui::popup_block_name_close(C, &win, save_file_overwrite_dialog_name);
    }
    for (const wmOperator *op : restored_ops) {
      for (wmWindow &win : wm->windows) {
        if (ui::popup_block_operator_close(C, &win, op)) {
          break;
        }
      }
    }
  }
  for (const AngeloRestoredQuestion &entry : wm_angelo_restored_questions.values()) {
    if (entry.question > 0) {
      wm_angelo_open_questions.remove(entry.question);
    }
  }
  wm_angelo_restored_questions.clear();
}

struct SaveFileOverwriteInfo {
  bool has_forward_compatibility_issues = false;
  bool is_asset_edit_file = false;
  bool is_missing_opencolorio_config = false;
  bool is_failed_opencolorio_config = false;
  int versionfile = 0;
  int subversionfile = 0;
};

static SaveFileOverwriteInfo save_file_overwrite_info_from_main(const Main *bmain)
{
  SaveFileOverwriteInfo info;
  info.has_forward_compatibility_issues = bmain->has_forward_compatibility_issues;
  info.is_asset_edit_file = bmain->is_asset_edit_file;
  info.is_missing_opencolorio_config = bmain->colorspace.is_missing_opencolorio_config;
  info.is_failed_opencolorio_config = bmain->colorspace.is_failed_opencolorio_config;
  info.versionfile = bmain->versionfile;
  info.subversionfile = bmain->subversionfile;
  return info;
}

static void file_overwrite_detailed_info_show_ex(ui::Layout &parent_layout,
                                                 const SaveFileOverwriteInfo &info)
{
  ui::Layout &layout = parent_layout.column(true);
  /* Trick to make both lines of text below close enough to look like they are part of a same
   * block. */
  layout.scale_y_set(0.70f);

  if (info.has_forward_compatibility_issues) {
    char writer_ver_str[16];
    char current_ver_str[16];
    if (info.versionfile == BLENDER_VERSION) {
      BKE_blender_version_blendfile_string_from_values(
          writer_ver_str, sizeof(writer_ver_str), info.versionfile, info.subversionfile);
      BKE_blender_version_blendfile_string_from_values(
          current_ver_str, sizeof(current_ver_str), BLENDER_FILE_VERSION, BLENDER_FILE_SUBVERSION);
    }
    else {
      BKE_blender_version_blendfile_string_from_values(
          writer_ver_str, sizeof(writer_ver_str), info.versionfile, -1);
      BKE_blender_version_blendfile_string_from_values(
          current_ver_str, sizeof(current_ver_str), BLENDER_VERSION, -1);
    }

    char message_line1[256];
    char message_line2[256];
    SNPRINTF(message_line1,
             RPT_("This file was saved by a newer version of Blender (%s)."),
             writer_ver_str);
    SNPRINTF(message_line2,
             RPT_("Saving it with this version of Angelo (Blender %s) may cause loss of data."),
             current_ver_str);
    layout.label(message_line1, ICON_NONE);
    layout.label(message_line2, ICON_NONE);
  }

  if (info.is_asset_edit_file) {
    if (info.has_forward_compatibility_issues) {
      layout.separator(1.4f);
    }

    /* One sentence for translators (never two halves), wrapped to the narrowest dialog that shows it
     * (34 units, #block_create__close_file_dialog), so a longer translation is never clipped. The
     * text column of #uiItemsAlertBox is the units' width less the column space and its icon padding
     * (`5 * UI_SCALE_FAC`), and an icon-less left-aligned label insets its text by `U.pixelsize`
     * (#widget_draw_text_icon); labels clip to exactly that width. */
    const uiStyle *style = ui::style_get_dpi();
    ui::fontstyle_set(&style->widget);
    const int wrap_width = int(style->widget.points * 34 * UI_SCALE_FAC) - style->columnspace -
                           int(5.0f * UI_SCALE_FAC) - int(U.pixelsize);
    for (const StringRef line :
         BLF_string_wrap(style->widget.uifont_id,
                         RPT_("This file is managed by the Angelo asset system. It can only be saved "
                              "as a new, regular file."),
                         wrap_width,
                         BLFWrapMode::Typographical | BLFWrapMode::HardLimit))
    {
      layout.label(line, ICON_NONE);
    }
  }

  if (info.is_missing_opencolorio_config) {
    if (info.is_asset_edit_file || info.has_forward_compatibility_issues) {
      layout.separator(1.4f);
    }
    layout.label(info.is_failed_opencolorio_config ?
                     RPT_("OpenColorIO configuration failed to load.") :
                     RPT_("Displays, views or color spaces in this file were missing and have "
                          "been changed."),
                 ICON_NONE);
    layout.label(RPT_("Saving it with this OpenColorIO configuration may cause loss of data."),
                 ICON_NONE);
  }
}

static void file_overwrite_detailed_info_show(ui::Layout &parent_layout, Main *bmain)
{
  file_overwrite_detailed_info_show_ex(parent_layout, save_file_overwrite_info_from_main(bmain));
}

static void save_file_overwrite_cancel(bContext *C, void *arg_block, void * /*arg_data*/)
{
  wmWindow *win = CTX_wm_window(C);
  popup_block_close(C, win, static_cast<ui::Block *>(arg_block));
}

static void save_file_overwrite_cancel_button(ui::Block *block, wmGenericCallback *post_action)
{
  ui::Button *but = uiDefIconTextBut(
      block, ui::ButtonType::But, ICON_NONE, IFACE_("Cancel"), 0, 0, 0, UI_UNIT_Y, nullptr, "");
  button_func_set(but, save_file_overwrite_cancel, block, post_action);
  button_drawflag_disable(but, ui::BUT_TEXT_LEFT);
}

struct SaveFileOverwriteData {
  IDProperty *operator_idproperties;
  int question;
  uint64_t document_gen;
  std::string filepath;
  SaveFileOverwriteInfo info;
};

static void save_file_overwrite_data_free(void *user_data)
{
  SaveFileOverwriteData *data = static_cast<SaveFileOverwriteData *>(user_data);
  if (data->question > 0) {
    wm_angelo_open_questions.remove(data->question);
  }
  if (data->operator_idproperties != nullptr) {
    IDP_FreeProperty(data->operator_idproperties);
  }
  MEM_delete(data);
}

static void save_file_overwrite_confirm(bContext *C, void *arg_block, void *arg_data)
{
  wmWindow *win = CTX_wm_window(C);

  /* Re-use operator properties as defined for the initial "Save" operator,
   * which triggered this "Forward Compatibility" popup. */
  wmGenericCallback *callback = WM_generic_callback_steal(
      static_cast<wmGenericCallback *>(arg_data));

  /* Needs to be done after stealing the callback data above, otherwise it would cause a
   * use-after-free. */
  popup_block_close(C, win, static_cast<ui::Block *>(arg_block));

  SaveFileOverwriteData *data = static_cast<SaveFileOverwriteData *>(callback->user_data);
  const int question = data->question;
  if (question > 0) {
    wm_angelo_open_questions.remove(question);
  }
  if (!wm_angelo_question_matches_document(CTX_data_main(C), data->document_gen, data->filepath)) {
    WM_generic_callback_free(callback);
    return;
  }
  PointerRNA operator_propptr = WM_operator_properties_create("WM_OT_save_mainfile");
  PointerRNA *operator_propptr_p = &operator_propptr;
  WM_operator_properties_alloc(
      &operator_propptr_p, &data->operator_idproperties, "WM_OT_save_mainfile");
  RNA_string_set(operator_propptr_p, "filepath", data->filepath.c_str());

  /* Angelo: the person chose to overwrite in a dialog naming the file (#wm_angelo_save_admit).
   * Bind the answer to this popup's own question number, never a shared global latest number
   * (review r9 MUST 2). Consumed on entry by #wm_save_as_mainfile_exec. */
  wm_angelo_dialog_save = true;
  wm_angelo_dialog_answer = question;
  WM_operator_name_call(
      C, "WM_OT_save_mainfile", wm::OpCallContext::ExecDefault, operator_propptr_p, nullptr);
  wm_angelo_dialog_answer = 0;
  wm_angelo_dialog_save = false;

  WM_generic_callback_free(callback);
}

static void save_file_overwrite_confirm_button(ui::Block *block, wmGenericCallback *post_action)
{
  ui::Button *but = uiDefIconTextBut(
      block, ui::ButtonType::But, ICON_NONE, IFACE_("Overwrite"), 0, 0, 0, UI_UNIT_Y, nullptr, "");
  button_func_set(but, save_file_overwrite_confirm, block, post_action);
  button_drawflag_disable(but, ui::BUT_TEXT_LEFT);
  button_flag_enable(but, ui::BUT_REDALERT);
}

static void save_file_overwrite_saveas(bContext *C, void *arg_block, void * /*arg_data*/)
{
  wmWindow *win = CTX_wm_window(C);
  popup_block_close(C, win, static_cast<ui::Block *>(arg_block));

  WM_operator_name_call(
      C, "WM_OT_save_as_mainfile", wm::OpCallContext::InvokeDefault, nullptr, nullptr);
}

static void save_file_overwrite_saveas_button(ui::Block *block, wmGenericCallback *post_action)
{
  ui::Button *but = uiDefIconTextBut(block,
                                     ui::ButtonType::But,
                                     ICON_NONE,
                                     IFACE_("Save As..."),
                                     0,
                                     0,
                                     0,
                                     UI_UNIT_Y,
                                     nullptr,
                                     "");
  button_func_set(but, save_file_overwrite_saveas, block, post_action);
  button_drawflag_disable(but, ui::BUT_TEXT_LEFT);
  button_flag_enable(but, ui::BUT_ACTIVE_DEFAULT);
}

static ui::Block *block_create_save_file_overwrite_dialog(bContext *C, ARegion *region, void *arg1)
{
  wmGenericCallback *post_action = static_cast<wmGenericCallback *>(arg1);
  const SaveFileOverwriteData *data = static_cast<const SaveFileOverwriteData *>(
      post_action->user_data);
  /* Use the warning state captured when this popup opened so redrawing window B after window A
   * already saved and cleared `bmain`'s flags never hits an unreachable assert (review r10 MUST 1). */
  const SaveFileOverwriteInfo &info = data->info;

  ui::Block *block = block_begin(
      C, region, save_file_overwrite_dialog_name, ui::EmbossType::Emboss);
  block_flag_enable(
      block, ui::BLOCK_KEEP_OPEN | ui::BLOCK_LOOP | ui::BLOCK_NO_WIN_CLIP | ui::BLOCK_NUMSELECT);
  block_theme_style_set(block, ui::BLOCK_THEME_STYLE_POPUP);

  ui::Layout &layout = *uiItemsAlertBox(block, 44, ui::AlertIcon::Warning);

  /* Title. */
  if (info.has_forward_compatibility_issues) {
    if (info.is_asset_edit_file) {
      uiItemL_ex(&layout,
                 RPT_("Cannot overwrite asset system files. Save as new file"),
                 ICON_NONE,
                 true,
                 false);
      uiItemL_ex(&layout, RPT_("with an older Blender version?"), ICON_NONE, true, false);
    }
    else {
      uiItemL_ex(
          &layout, RPT_("Overwrite file with an older Blender version?"), ICON_NONE, true, false);
    }
  }
  else if (info.is_asset_edit_file) {
    uiItemL_ex(&layout,
               RPT_("Cannot overwrite asset system files. Save as new file?"),
               ICON_NONE,
               true,
               false);
  }
  else if (!info.is_missing_opencolorio_config) {
    BLI_assert_unreachable();
  }

  if (info.is_missing_opencolorio_config) {
    uiItemL_ex(&layout,
               RPT_("Overwrite file with current OpenColorIO configuration?"),
               ICON_NONE,
               true,
               false);
  }

  /* Filename: bound to this popup's captured destination, never live `bmain->filepath`, so a
   * layout rebuild can never display a different file than Overwrite would save. */
  const char *blendfile_path = data->filepath.c_str();
  char filename[FILE_MAX];
  if (blendfile_path[0] != '\0') {
    BLI_path_split_file_part(blendfile_path, filename, sizeof(filename));
  }
  else {
    /* While a filename need not be UTF8, at this point the constructed name should be UTF8. */
    SNPRINTF_UTF8(filename, "%s.blend", DATA_("Untitled"));
    /* Since this dialog should only be shown when re-saving an existing file, current filepath
     * should never be empty. */
    BLI_assert_unreachable();
  }
  layout.label(filename, ICON_NONE);

  /* Detailed message info. */
  file_overwrite_detailed_info_show_ex(layout, info);

  layout.separator(4.0f);

  /* Buttons. */

  ui::Layout &split = layout.split(0.3f, true);
  split.scale_y_set(1.2f);

  split.column(false);
  /* Asset files don't actually allow overriding; stale popups never allow overwriting. */
  const bool allow_overwrite = !info.is_asset_edit_file &&
                               wm_angelo_question_matches_document(
                                   CTX_data_main(C), data->document_gen, data->filepath);
  if (allow_overwrite) {
    save_file_overwrite_confirm_button(block, post_action);
  }

  ui::Layout &split_right = split.split(0.1f, true);

  split_right.column(false);
  /* Empty space. */

  split_right.column(false);
  save_file_overwrite_cancel_button(block, post_action);

  split_right.column(false);
  save_file_overwrite_saveas_button(block, post_action);

  block_bounds_set_centered(block, 14 * UI_SCALE_FAC);
  return block;
}

void wm_save_file_overwrite_dialog(bContext *C, wmOperator *op)
{
  if (!ui::popup_block_name_exists(CTX_wm_screen(C), save_file_overwrite_dialog_name)) {
    const Main *bmain = CTX_data_main(C);
    char target[FILE_MAX] = "";
    if (RNA_struct_property_is_set(op->ptr, "filepath")) {
      RNA_string_get(op->ptr, "filepath", target);
    }
    else {
      STRNCPY(target, BKE_main_blendfile_path(bmain));
    }
    wmGenericCallback *callback = MEM_new<wmGenericCallback>(__func__);
    callback->exec = nullptr;
    SaveFileOverwriteData *data = MEM_new<SaveFileOverwriteData>(__func__);
    data->operator_idproperties = IDP_CopyProperty(op->properties);
    data->question = ++wm_angelo_save_question;
    data->document_gen = wm_angelo_document_gen;
    data->filepath = wm_angelo_canonical_path(target);
    data->info = save_file_overwrite_info_from_main(bmain);
    wm_angelo_open_questions.add(data->question);
    callback->user_data = data;
    callback->free_user_data = save_file_overwrite_data_free;

    ui::popup_block_invoke(C,
                           block_create_save_file_overwrite_dialog,
                           callback,
                           popup_block_wm_generic_callback_free);
  }
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Close File Dialog
 * \{ */

static char save_images_when_file_is_closed = true;

static void wm_block_file_close_cancel(bContext *C, void *arg_block, void * /*arg_data*/)
{
  wmWindow *win = CTX_wm_window(C);
  popup_block_close(C, win, static_cast<ui::Block *>(arg_block));
}

static void wm_block_file_close_discard(bContext *C, void *arg_block, void *arg_data)
{
  wmGenericCallback *callback = WM_generic_callback_steal(
      static_cast<wmGenericCallback *>(arg_data));

  /* Close the popup before executing the callback. Otherwise
   * the popup might be closed by the callback, which will lead
   * to a crash. */
  wmWindow *win = CTX_wm_window(C);
  popup_block_close(C, win, static_cast<ui::Block *>(arg_block));

  callback->exec(C, callback->user_data);
  WM_generic_callback_free(callback);
}

static void wm_block_file_close_save(bContext *C, void *arg_block, void *arg_data)
{
  const Main *bmain = CTX_data_main(C);
  wmWindowManager *wm = bmain->wm.first();
  wmGenericCallback *callback = WM_generic_callback_steal(
      static_cast<wmGenericCallback *>(arg_data));
  bool execute_callback = true;

  wmWindow *win = CTX_wm_window(C);
  popup_block_close(C, win, static_cast<ui::Block *>(arg_block));

  int modified_images_count = ED_image_save_all_modified_info(CTX_data_main(C), nullptr);
  if (modified_images_count > 0 && save_images_when_file_is_closed) {
    if (ED_image_should_save_modified(bmain)) {
      ReportList *reports = CTX_wm_reports(C);
      ED_image_save_all_modified(C, reports);
      WM_report_banner_show(wm, win);
    }
    else {
      execute_callback = false;
    }
  }

  /* Angelo: a Restore's working copy is saved where the person picks, as a new file. */
  bool file_has_been_saved_before = BKE_main_blendfile_path(bmain)[0] != '\0' &&
                                    !WM_angelo_recovery_copy(BKE_main_blendfile_path(bmain));

  if (file_has_been_saved_before) {
    if (bmain->has_forward_compatibility_issues || bmain->colorspace.is_missing_opencolorio_config)
    {
      /* Need to invoke to get the file-browser and choose where to save the new file.
       * This also makes it impossible to keep on going with current operation, which is why
       * callback cannot be executed anymore.
       *
       * This is the same situation as what happens when the file has never been saved before
       * (outer `else` statement, below). */
      WM_operator_name_call(
          C, "WM_OT_save_as_mainfile", wm::OpCallContext::InvokeDefault, nullptr, nullptr);
      execute_callback = false;
    }
    else {
      /* Angelo: choosing Save in a dialog naming the file is the decision to save over it. */
      wm_angelo_dialog_save = true;
      const wmOperatorStatus status = WM_operator_name_call(
          C, "WM_OT_save_mainfile", wm::OpCallContext::ExecDefault, nullptr, nullptr);
      wm_angelo_dialog_save = false;
      if (status & OPERATOR_CANCELLED) {
        execute_callback = false;
      }
    }
  }
  else {
    WM_operator_name_call(
        C, "WM_OT_save_mainfile", wm::OpCallContext::InvokeDefault, nullptr, nullptr);
    execute_callback = false;
  }

  if (execute_callback) {
    callback->exec(C, callback->user_data);
  }
  WM_generic_callback_free(callback);
}

static void wm_block_file_close_cancel_button(ui::Block *block, wmGenericCallback *post_action)
{
  ui::Button *but = uiDefIconTextBut(
      block, ui::ButtonType::But, ICON_NONE, IFACE_("Cancel"), 0, 0, 0, UI_UNIT_Y, nullptr, "");
  button_func_set(but, wm_block_file_close_cancel, block, post_action);
  button_drawflag_disable(but, ui::BUT_TEXT_LEFT);
}

static void wm_block_file_close_discard_button(ui::Block *block, wmGenericCallback *post_action)
{
  ui::Button *but = uiDefIconTextBut(block,
                                     ui::ButtonType::But,
                                     ICON_NONE,
                                     IFACE_("Don't Save"),
                                     0,
                                     0,
                                     0,
                                     UI_UNIT_Y,
                                     nullptr,
                                     "");
  button_func_set(but, wm_block_file_close_discard, block, post_action);
  button_drawflag_disable(but, ui::BUT_TEXT_LEFT);
}

static void wm_block_file_close_save_button(ui::Block *block,
                                            wmGenericCallback *post_action,
                                            const bool needs_overwrite_confirm)
{
  ui::Button *but = uiDefIconTextBut(
      block,
      ui::ButtonType::But,
      ICON_NONE,
      /* Forward compatibility issues force using 'save as' operator instead of 'save' one. */
      needs_overwrite_confirm ? IFACE_("Save As...") : IFACE_("Save"),
      0,
      0,
      0,
      UI_UNIT_Y,
      nullptr,
      "");
  button_func_set(but, wm_block_file_close_save, block, post_action);
  button_drawflag_disable(but, ui::BUT_TEXT_LEFT);
  button_flag_enable(but, ui::BUT_ACTIVE_DEFAULT);
}

static const char *close_file_dialog_name = "file_close_popup";

static void save_catalogs_when_file_is_closed_set_fn(bContext * /*C*/, void *arg1, void * /*arg2*/)
{
  char *save_catalogs_when_file_is_closed = static_cast<char *>(arg1);
  ed::asset::catalogs_set_save_catalogs_when_file_is_saved(*save_catalogs_when_file_is_closed !=
                                                           0);
}

/** What the close confirmation is for, decided by its caller (#wm_close_file_dialog). */
struct CloseFileDialog {
  wmGenericCallback *post_action;
  /** The Save Prompt preference is on and something is unsaved: offer Save / Don't Save. */
  bool offer_save;
  /** Quitting (else reading another file): what the activities' heading and the go-ahead say. */
  bool quitting;
};

static void close_file_dialog_free(void *arg)
{
  CloseFileDialog *dialog = static_cast<CloseFileDialog *>(arg);
  WM_generic_callback_free(dialog->post_action);
  MEM_delete(dialog);
}

/** The running activities that going ahead would end (#WM_quit_activities_foreach), if any, each
 * translated and wrapped to the dialog's width (a long one never clips). */
static void close_file_dialog_activities(ui::Layout &layout, const bool quitting)
{
  if (!WM_quit_activities_any()) {
    return; /* They may have ended while the dialog was open: no empty heading. */
  }
  layout.separator();
  layout.label(quitting ? RPT_("Quitting ends:") : RPT_("Closing this file ends:"), ICON_ERROR);
  const uiStyle *style = ui::style_get_dpi();
  /* Match the narrowest alert box's text column, as for the managed-file notice above.
   * Icon-less activity labels need only their pixel inset; the heading carries the warning icon. */
  const int width = int(style->widget.points * 34 * UI_SCALE_FAC) - style->columnspace -
                    int(5.0f * UI_SCALE_FAC) - int(U.pixelsize);
  WM_quit_activities_foreach([&](const StringRef /*key*/, const StringRef message) {
    const std::string text(message);
    const char *translated = IFACE_(text.c_str());
    ui::fontstyle_set(&style->widget);
    const Vector<StringRef> lines = BLF_string_wrap(
        style->widget.uifont_id,
        translated,
        width,
        BLFWrapMode::Typographical | BLFWrapMode::HardLimit);
    for (const int64_t i : lines.index_range()) {
      layout.label(std::string(lines[i]), ICON_NONE);
    }
  });
}

/** The activities that replacing the document ends, for a confirmation of its own (Revert, Load
 * Factory Settings): an empty string when none runs, else a blank line, the heading and one
 * translated line per activity. */
static std::string wm_close_file_activities_text()
{
  if (G.background || !WM_quit_activities_any()) {
    return "";
  }
  std::string text = std::string("\n\n") + RPT_("Closing this file ends:");
  WM_quit_activities_foreach([&](const StringRef /*key*/, const StringRef message) {
    const std::string line(message);
    text += "\n";
    text += IFACE_(line.c_str());
  });
  return text;
}

static void wm_block_file_close_go_ahead_button(ui::Block *block,
                                                wmGenericCallback *post_action,
                                                const bool quitting)
{
  /* "Quit" is the Operator context's message in Blender's catalogues. */
  ui::Button *but = uiDefIconTextBut(block,
                                     ui::ButtonType::But,
                                     ICON_NONE,
                                     quitting ? CTX_IFACE_(BLT_I18NCONTEXT_OPERATOR_DEFAULT, "Quit") :
                                                IFACE_("Continue"),
                                     0,
                                     0,
                                     0,
                                     UI_UNIT_Y,
                                     nullptr,
                                     "");
  /* The discard path closes the popup before running the action, as a quit requires. */
  button_func_set(but, wm_block_file_close_discard, block, post_action);
  button_drawflag_disable(but, ui::BUT_TEXT_LEFT);
}

/** With nothing unsaved to offer: the activities that going ahead ends, and go ahead or Cancel. */
static ui::Block *block_create__close_file_dialog_activities(bContext *C,
                                                             ARegion *region,
                                                             CloseFileDialog *dialog)
{
  ui::Block *block = block_begin(C, region, close_file_dialog_name, ui::EmbossType::Emboss);
  block_flag_enable(
      block, ui::BLOCK_KEEP_OPEN | ui::BLOCK_LOOP | ui::BLOCK_NO_WIN_CLIP | ui::BLOCK_NUMSELECT);
  block_theme_style_set(block, ui::BLOCK_THEME_STYLE_POPUP);

  ui::Layout &layout = *uiItemsAlertBox(block, 34, ui::AlertIcon::Warning);
  uiItemL_ex(&layout,
             dialog->quitting ? RPT_("Quit Angelo?") : RPT_("Close this file?"),
             ICON_NONE,
             true,
             false);
  close_file_dialog_activities(layout, dialog->quitting);
  layout.separator(2.0f);

#ifdef _WIN32
  const bool windows_layout = true;
#else
  const bool windows_layout = false;
#endif
  ui::Layout &split = layout.split(0.5f, true);
  split.scale_y_set(1.2f);
  if (windows_layout) {
    split.column(false);
    wm_block_file_close_go_ahead_button(block, dialog->post_action, dialog->quitting);
    split.column(false);
    wm_block_file_close_cancel_button(block, dialog->post_action);
  }
  else {
    split.column(false);
    wm_block_file_close_cancel_button(block, dialog->post_action);
    split.column(false);
    wm_block_file_close_go_ahead_button(block, dialog->post_action, dialog->quitting);
  }

  block_bounds_set_centered(block, 14 * UI_SCALE_FAC);
  return block;
}

static ui::Block *block_create__close_file_dialog(bContext *C, ARegion *region, void *arg1)
{
  CloseFileDialog *dialog = static_cast<CloseFileDialog *>(arg1);
  if (!dialog->offer_save) {
    return block_create__close_file_dialog_activities(C, region, dialog);
  }
  wmGenericCallback *post_action = dialog->post_action;
  Main *bmain = CTX_data_main(C);

  ui::Block *block = block_begin(C, region, close_file_dialog_name, ui::EmbossType::Emboss);
  block_flag_enable(
      block, ui::BLOCK_KEEP_OPEN | ui::BLOCK_LOOP | ui::BLOCK_NO_WIN_CLIP | ui::BLOCK_NUMSELECT);
  block_theme_style_set(block, ui::BLOCK_THEME_STYLE_POPUP);

  ui::Layout &layout = *uiItemsAlertBox(
      block, (bmain->colorspace.is_missing_opencolorio_config) ? 44 : 34, ui::AlertIcon::Question);

  const bool needs_overwrite_confirm = BKE_main_needs_overwrite_confirm(bmain);

  /* Title. */
  uiItemL_ex(&layout, RPT_("Save changes before closing?"), ICON_NONE, true, false);

  /* Filename. */
  const char *blendfile_path = BKE_main_blendfile_path(CTX_data_main(C));
  char filename[FILE_MAX];
  if (blendfile_path[0] != '\0') {
    BLI_path_split_file_part(blendfile_path, filename, sizeof(filename));
  }
  else {
    /* While a filename need not be UTF8, at this point the constructed name should be UTF8. */
    SNPRINTF_UTF8(filename, "%s.blend", DATA_("Untitled"));
  }
  layout.label(filename, ICON_NONE);

  /* Potential forward compatibility issues message. */
  if (needs_overwrite_confirm) {
    file_overwrite_detailed_info_show(layout, bmain);
  }

  /* Image Saving Warnings. */
  ReportList reports;
  BKE_reports_init(&reports, RPT_STORE);
  uint modified_images_count = ED_image_save_all_modified_info(bmain, &reports);
  wm_block_image_save_errors(layout, reports);

  /* Used to determine if extra separators are needed. */
  bool has_extra_checkboxes = false;

  /* Modified Images Checkbox. */
  if (modified_images_count > 0) {
    std::string message = fmt::format(fmt::runtime(RPT_("Save {} modified image(s)")),
                                      modified_images_count);
    /* Only the first checkbox should get extra separation. */
    if (!has_extra_checkboxes) {
      layout.separator();
    }
    uiDefButV(block,
              ui::ButtonType::Checkbox,
              message,
              0,
              0,
              0,
              UI_UNIT_Y,
              &save_images_when_file_is_closed,
              0,
              0,
              "");
    has_extra_checkboxes = true;
  }

  if (AS_asset_library_has_any_unsaved_catalogs()) {
    static char save_catalogs_when_file_is_closed;

    save_catalogs_when_file_is_closed = ed::asset::catalogs_get_save_catalogs_when_file_is_saved();

    /* Only the first checkbox should get extra separation. */
    if (!has_extra_checkboxes) {
      layout.separator();
    }
    ui::Button *but = uiDefButBit(block,
                                  ui::ButtonType::Checkbox,
                                  1,
                                  "Save modified asset catalogs",
                                  0,
                                  0,
                                  0,
                                  UI_UNIT_Y,
                                  &save_catalogs_when_file_is_closed,
                                  0,
                                  0,
                                  "");
    button_func_set(but,
                    save_catalogs_when_file_is_closed_set_fn,
                    &save_catalogs_when_file_is_closed,
                    nullptr);
    has_extra_checkboxes = true;
  }

  BKE_reports_free(&reports);

  /* What any button but Cancel ends besides the unsaved changes. */
  close_file_dialog_activities(layout, dialog->quitting);

  layout.separator(2.0f);

  /* Buttons. */
#ifdef _WIN32
  const bool windows_layout = true;
#else
  const bool windows_layout = false;
#endif

  if (windows_layout) {
    /* Windows standard layout. */

    ui::Layout &split = layout.split(0.0f, true);
    split.scale_y_set(1.2f);

    split.column(false);
    wm_block_file_close_save_button(block, post_action, needs_overwrite_confirm);

    split.column(false);
    wm_block_file_close_discard_button(block, post_action);

    split.column(false);
    wm_block_file_close_cancel_button(block, post_action);
  }
  else {
    /* Non-Windows layout (macOS and Linux). */

    ui::Layout &split = layout.split(0.3f, true);
    split.scale_y_set(1.2f);

    split.column(false);
    wm_block_file_close_discard_button(block, post_action);

    ui::Layout &split_right = split.split(0.1f, true);

    split_right.column(false);
    /* Empty space. */

    split_right.column(false);
    wm_block_file_close_cancel_button(block, post_action);

    split_right.column(false);
    wm_block_file_close_save_button(block, post_action, needs_overwrite_confirm);
  }

  block_bounds_set_centered(block, 14 * UI_SCALE_FAC);
  return block;
}

wmWindow *wm_close_file_dialog_window(wmWindowManager *wm)
{
  for (wmWindow &win : wm->windows) {
    const bScreen *screen = WM_window_get_active_screen(&win);
    if (screen && ui::popup_block_name_exists(screen, close_file_dialog_name)) {
      return &win;
    }
  }
  return nullptr;
}

void wm_close_file_dialog(bContext *C,
                          wmGenericCallback *post_action,
                          const bool offer_save,
                          const bool quitting)
{
  /* Shown once at a time across every window: a quit key in one window and the system's quit
   * request with another in context must not open a second confirmation. */
  if (wm_close_file_dialog_window(CTX_wm_manager(C)) == nullptr) {
    save_images_when_file_is_closed = true;

    CloseFileDialog *dialog = MEM_new<CloseFileDialog>(__func__);
    dialog->post_action = post_action;
    dialog->offer_save = offer_save;
    dialog->quitting = quitting;
    ui::popup_block_invoke(C, block_create__close_file_dialog, dialog, close_file_dialog_free);
  }
  else {
    WM_generic_callback_free(post_action);
  }
}

bool wm_operator_close_file_dialog_if_needed(bContext *C,
                                             wmOperator *op,
                                             wmGenericCallbackFn post_action_fn)
{
  const bool offer_save = (U.uiflag & USER_SAVE_PROMPT) &&
                          wm_file_or_session_data_has_unsaved_changes(CTX_data_main(C),
                                                                      CTX_wm_manager(C));
  /* New, Open, Revert and Recover end running work too (#WM_quit_activity_set): asked whatever
   * the Save Prompt preference says, never in the background. */
  if (offer_save || (!G.background && WM_quit_activities_any())) {
    wmGenericCallback *callback = MEM_new<wmGenericCallback>(__func__);
    callback->exec = post_action_fn;
    callback->user_data = IDP_CopyProperty(op->properties);
    callback->free_user_data = wm_generic_callback_free_user_data_idproperties;
    wm_close_file_dialog(C, callback, offer_save, false);
    return true;
  }

  return false;
}

/** \} */

}  // namespace blender
