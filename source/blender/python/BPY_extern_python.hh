/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup python
 *
 * Functionality relating to Python setup & tear down.
 */

#pragma once

/* For 'FILE'. */
#include <cstdio>

namespace blender {

struct bContext;

/* `bpy_interface.cc` */

/** Call #BPY_context_set first. */
/** AllowAddOnServers' native layer: every `listen()` in the process judged (bpy_angelo_listen.hh). From `main` before
 * any library an add-on could bring is loaded; nothing is refused until Python's guard says so. */
void BPY_angelo_listen_install();
/** Close all open `_bpy._angelo_movie` readers before `MOV_exit()` tears down FFmpeg swscale cache. */
void BPY_angelo_movie_close_all();
void BPY_python_start(bContext *C, int argc, const char **argv);
void BPY_python_end(bool do_python_exit);
void BPY_python_reset(bContext *C);
void BPY_python_use_system_env();
void BPY_python_use_user_env();
[[nodiscard]] bool BPY_python_use_system_env_get();
void BPY_python_backtrace(FILE *fp);

/* `bpy_app.cc` */

/** Access `main_args_help_as_string` needed to resolve bad level call. */
extern char *(*BPY_python_app_help_text_fn)(bool all);

}  // namespace blender
