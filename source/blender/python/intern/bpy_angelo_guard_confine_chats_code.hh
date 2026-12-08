/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * Agent code objects' chats (bpy_angelo_guard_confine_chats_code.cc). `frames_belong` and `code_run_chat` are
 * declared with the chat scopes (bpy_angelo_guard_confine_paths.hh).
 */

#pragma once

#include <Python.h>

namespace blender::angelo_guard {

/** Record `code`'s chat (a handle; 0: no chat's, the record dropped). GIL. */
void code_chat_set(const PyCodeObject *code, int chat);
/** `code`'s chat, 0 for none. GIL. */
int code_chat_of(const PyCodeObject *code);
/** Drop `code`'s chat (it is freed). GIL. */
void code_chat_forget(const PyCodeObject *code);
/** `code`'s whole tree is `chat`'s (a script's region). GIL. */
void code_chats_record(PyObject *code, int chat);
/** A confined call that runs without the GIL begins (`foreign`: another chat's code, or none, is on the stack) / ends. */
void chat_holds_push(bool foreign);
void chat_holds_pop();

}  // namespace blender::angelo_guard
