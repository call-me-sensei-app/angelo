/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup pythonintern
 *
 * Cross-platform GIL-free movie frame decoder (`_bpy._angelo_movie`) wrapping Blender's bundled
 * `MOV_open_file` / `MOV_decode_frame` / `MOV_close` for Angelo's Motion Video Reference Deck.
 * Runs identically on macOS, Windows, and Linux without creating `bpy.data.images` datablocks.
 */

#pragma once

struct _object;

namespace blender {

/** `_bpy._angelo_movie`: `open(path)`, `decode(handle, frame, max_w, max_h)`, `close(handle)`, `close_all()`. */
_object *BPY_angelo_movie_module();
/** Drain in-flight decodes and close all open movie readers before `MOV_exit()` runs at shutdown. */
void BPY_angelo_movie_close_all();

}  // namespace blender
