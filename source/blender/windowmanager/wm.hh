/* SPDX-FileCopyrightText: 2007 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup wm
 */

#pragma once

#include <optional>

#include "BLI_compiler_attrs.hh"

#include "BLI_math_vector_types.hh"

#include "DNA_windowmanager_enums.h"

#include "gizmo/wm_gizmo_wmapi.hh"

namespace blender {

struct Report;
struct ReportList;
struct wmDrag;
struct wmJob;
struct wmOperator;
struct wmTimer;
struct wmWindow;
struct wmWindowManager;
struct Main;

/**
 * Cause a delayed #WM_exit()
 * call to avoid leaking memory when trying to exit from within operators.
 */
void wm_exit_schedule_delayed(const bContext *C);

/**
 * Write the session recovery file (File > Recover > Last Session), as a quit does.
 * \return true when written.
 */
bool wm_exit_session_recovery_write(Main *bmain);
/** The project's settings and the last project, as a quit keeps them (no GPU needed). */
void wm_exit_project_data_store(Main *bmain);

/**
 * Reference of the #ND_FILEREAD notifier a checkpoint Restore sends: its document holds Sculpt
 * state that its private BASE file does not, so the read leaves the document modified instead
 * of saved (quit prompts, auto-save writes it). Compared by address only.
 */
extern char wm_checkpoint_read_unsaved;

/**
 * Context is allowed to be NULL, do not free wm itself `lib_id.cc`.
 */
extern void wm_close_and_free(bContext *C, wmWindowManager *);

/**
 * On startup, it adds all data, for matching.
 */
extern void wm_add_default(Main *bmain, bContext *C);
extern void wm_clear_default_size(bContext *C);

/**
 * On startup, open the last project, before reading the startup file.
 * \return true if a project was opened.
 */
bool wm_init_last_project_on_startup(Main *bmain);

/* Register to window-manager for redo or macro. */

/**
 * Called on event handling by `event_system.c`.
 *
 * All operations get registered in the window-manager here.
 */
void wm_operator_register(bContext *C, wmOperator *op);

/* `wm_operator.cc`, for init/exit. */

void wm_operatortype_free();
/**
 * Default key-map for windows and screens, only call once per WM.
 */
void wm_window_keymap(wmKeyConfig *keyconf);
void wm_operatortypes_register();

/**
 * Check if any of the dragged assets points to an existing file on disk.
 *
 * Checks the file system, so don't call too often.
 */
std::optional<bool> wm_drag_asset_path_exists(const wmDrag *drag);

/* `wm_gesture.cc` */

/* Called in `wm_draw.cc`. */

void wm_gesture_draw(wmWindow *win);
/**
 * Use for line gesture.
 */
void wm_gesture_tag_redraw(wmWindow *win);

/* `wm_jobs.cc` */

/**
 * Hard-coded to event #TIMERJOBS.
 */
void wm_jobs_timer(wmWindowManager *wm, wmTimer *wt);
/**
 * Handle jobs that are ready and finished.
 */
void wm_jobs_handle_finished(const bContext *C);
/**
 * Kill job entirely, also removes timer itself.
 */
void wm_jobs_timer_end(wmWindowManager *wm, wmTimer *wt);
/**
 * Angelo: the job (of a type that keeps its reports, #WM_angelo_job_reports.hh) whose own reports
 * `reports` are: its worker list, the operator list it writes (#WM_jobs_reports_attach), or any
 * list moved while its end callbacks run. Null otherwise, and off the main thread.
 */
wmJob *wm_jobs_angelo_reports_owner(const wmWindowManager *wm, const ReportList *reports);
/** Angelo: copy `report` into that job's run (an ERROR or WARNING only); `wm_job` is a #wmJob. */
void wm_jobs_angelo_report_moved(const Report &report, void *wm_job);
/** Angelo: forget `reports` as any job's attached list (its operator is being freed). */
void wm_jobs_angelo_reports_detach(const ReportList *reports);
/**
 * The worker report list of the job whose `startjob` runs on the calling thread, or null (the
 * main thread, another thread, or a task the job handed to a pool).
 */
ReportList *wm_jobs_thread_reports();

/* `wm_files.cc`. */

/**
 * Run the auto-save timer action.
 */
void wm_autosave_timer(Main *bmain, wmWindowManager *wm, wmTimer *wt);
void wm_autosave_timer_begin(wmWindowManager *wm);
void wm_autosave_timer_end(wmWindowManager *wm);
void wm_autosave_delete();

/* `wm_splash_screen.cc` */

void WM_OT_splash(wmOperatorType *ot);
void WM_OT_splash_about(wmOperatorType *ot);

/* `wm_stereo.cc` */

void wm_stereo3d_draw_sidebyside(wmWindow *win, int view);
void wm_stereo3d_draw_topbottom(wmWindow *win, int view);

/**
 * If needed, adjust \a r_mouse_xy
 * so that drawn cursor and handled mouse position are matching visually.
 */
void wm_stereo3d_mouse_offset_apply(wmWindow *win, int r_mouse_xy[2]);
wmOperatorStatus wm_stereo3d_set_exec(bContext *C, wmOperator *op);
wmOperatorStatus wm_stereo3d_set_invoke(bContext *C, wmOperator *op, const wmEvent *event);
void wm_stereo3d_set_draw(bContext *C, wmOperator *op);
bool wm_stereo3d_set_check(bContext *C, wmOperator *op);
void wm_stereo3d_set_cancel(bContext *C, wmOperator *op);

/**
 * Initialize operator properties.
 */
void wm_open_init_load_ui(wmOperator *op, bool use_prefs);

}  // namespace blender
