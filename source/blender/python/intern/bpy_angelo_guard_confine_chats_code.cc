/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * Which chat each agent code object belongs to, and whether every agent frame on this thread's stack is one chat's
 * (`frames_belong`): a chat's own folder opens only to its own chat's code (doc/angelo/script_confinement.rst, "Each
 * chat's own folder"). Held with the GIL. Moved out of bpy_angelo_guard_confine.cc (the review of 84b94a1a65c,
 * NIT-1).
 */

#include <Python.h>

#include <new>
#include <unordered_map>
#include <vector>

#include "bpy_angelo_guard_confine_chats_code.hh"
#include "bpy_angelo_guard_confine_intern.hh"
#include "bpy_angelo_guard_confine_paths.hh"

namespace blender::angelo_guard {

/* The chat whose code made each agent code object (a handle), held beside the counted set (`code_count`) and
 * dropped with it: a script's tree gets its region's chat (`code_chats_record`), code agent code makes later gets the
 * chat of the code making it (`code_run_chat` at the code watcher's CREATE). A chat's folder opens only while every
 * agent frame on the stack is that chat's (`frames_belong`), so a class method, finalizer, generator or callable of one
 * chat that runs inside another chat's region, or work put into another chat's live thread, never opens that chat's
 * folder (the break-it of 20b6e6f205f, MUST-1). Code with no record is no chat's: it opens none. GIL. */
static std::unordered_map<const PyCodeObject *, int> *code_chats = nullptr;

void code_chat_set(const PyCodeObject *code, const int chat)
{
  try {
    if (chat == 0) {
      if (code_chats != nullptr) {
        code_chats->erase(code);
      }
      return;
    }
    if (code_chats == nullptr) {
      code_chats = new std::unordered_map<const PyCodeObject *, int>();
    }
    (*code_chats)[code] = chat;
  }
  catch (const std::bad_alloc &) {
    /* No record: the code is no chat's, so it opens no chat's folder (fail closed). */
  }
}

int code_chat_of(const PyCodeObject *code)
{
  if (code_chats == nullptr) {
    return 0;
  }
  const auto found = code_chats->find(code);
  return found == code_chats->end() ? 0 : found->second;
}

void code_chat_forget(const PyCodeObject *code)
{
  if (code_chats != nullptr) {
    code_chats->erase(code);
  }
}

/* A confined call this thread made that runs without the GIL (an operator: `BPY_angelo_guard_hold`), and whether
 * another chat's agent code (or code of none) was on the stack when it began: no frame can be read there. */
static thread_local std::vector<bool> holds_foreign;

void chat_holds_push(const bool foreign)
{
  holds_foreign.push_back(foreign);
}

void chat_holds_pop()
{
  if (!holds_foreign.empty()) {
    holds_foreign.pop_back();
  }
}

static bool python_stack_readable()
{
  return Py_IsInitialized() && !Py_IsFinalizing() && PyThreadState_GetUnchecked() != nullptr && PyGILState_Check();
}

bool frames_belong(const int chat)
{
  for (const bool foreign : holds_foreign) {
    if (foreign) {
      return false;
    }
  }
  if (chat == 0 || !python_stack_readable()) {
    /* A thread with no Python (a job's): its depth carries the chat its starter's code ran for. A Python thread that
     * released the GIL inside a region reaches no judgement that asks here except through `BPY_angelo_guard_hold`
     * (an operator), which read the stack above before it let go; the audit hook always holds the GIL. A new C call
     * that releases the GIL and is judged by code (`by_code`) must take a hold first, or this opens the folder
     * (the review of 84b94a1a65c, NIT-3). */
    return true;
  }
  PyFrameObject *frame = PyThreadState_GetFrame(PyThreadState_Get()); /* New reference, or null. */
  while (frame != nullptr) {
    PyCodeObject *code = PyFrame_GetCode(frame);
    const bool other = agent_code(code) && code_chat_of(code) != chat;
    Py_DECREF(code);
    if (other) {
      Py_DECREF(frame);
      return false;
    }
    PyFrameObject *back = PyFrame_GetBack(frame);
    Py_DECREF(frame);
    frame = back;
  }
  return true;
}

int code_run_chat()
{
  const int chat = run_chat();
  return chat != 0 && frames_belong(chat) ? chat : 0;
}

}  // namespace blender::angelo_guard
