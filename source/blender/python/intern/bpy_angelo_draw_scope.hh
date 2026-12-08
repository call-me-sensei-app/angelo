/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * The background draw scope of the add-on's offscreen pool (view_capture_pool) and its drain at the app's exit.
 *
 * A pooled ``GPUOffScreen`` keeps a ``GPUViewport`` whose framebuffers belong to the draw manager's viewport GPU
 * context. It is drawn and freed only inside a scope that bound that context without waiting or nesting
 * (#WM_angelo_background_draw_context_enter). Python's ``exit_pre`` drain can find the draw lock held by a job that
 * #WM_exit_ex stops only afterwards, so a second drain runs once jobs are stopped, while Blender's data, render
 * engines and draw caches still exist (#BPY_angelo_exit_drain).
 */

struct _object;

namespace blender {

/** Add ``gpu_context``, ``draw_context_enter``, ``draw_context_exit`` and ``set_exit_drain`` to ``module``
 * (``_bpy._angelo_live``). Returns false with a Python error set on failure. */
bool BPY_angelo_draw_scope_add(_object *module);

/** Call, once, the drain ``set_exit_drain`` registered (if any), then drop it. #WM_exit_ex calls it after it stops
 * every job, before it frees Blender's data. Safe when Python is not running. */
void BPY_angelo_exit_drain();

}  // namespace blender
