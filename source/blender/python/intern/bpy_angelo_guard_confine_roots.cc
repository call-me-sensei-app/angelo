/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * The confinement's folders, as Angelo registers them (doc/angelo/script_confinement.rst): private, startup,
 * tool-output and trusted folders, the private families and the folders that hold each chat's own folder, each
 * add-only and refused while confined; and
 * `judge_path`, how a path would be judged for a confined thread.
 */

#include <Python.h>

#include <algorithm>
#include <cstring>
#include <mutex>
#include <string>
#include <utility>
#include <vector>

#include "bpy_angelo_guard_authority.hh"
#include "bpy_angelo_guard_confine_automount.hh"
#include "bpy_angelo_guard_confine_intern.hh"
#include "bpy_angelo_guard_confine_journal.hh"
#include "bpy_angelo_guard_confine_paths.hh"
#include "bpy_angelo_guard_sha256.hh"

namespace blender::angelo_guard {

bool add_each(PyObject *items, void (*add)(const std::string &))
{
  PyObject *iterator = PyObject_GetIter(items);
  if (iterator == nullptr) {
    return false;
  }
  while (PyObject *item = PyIter_Next(iterator)) {
    PyObject *text = PyOS_FSPath(item);
    if (text != nullptr && PyUnicode_Check(text)) {
      if (const char *utf8 = PyUnicode_AsUTF8(text)) {
        add(utf8);
      }
    }
    PyErr_Clear();
    Py_XDECREF(text);
    Py_DECREF(item);
  }
  Py_DECREF(iterator);
  return !PyErr_Occurred();
}

PyObject *guard_add_roots(PyObject * /*self*/, PyObject *args)
{
  PyObject *private_folders, *startup_folders, *families, *trusted, *tool_folders = nullptr;
  if (!PyArg_ParseTuple(
          args, "OOOO|O:add_roots", &private_folders, &startup_folders, &families, &trusted, &tool_folders))
  {
    return nullptr;
  }
  if (refuse_if_confined("add_roots")) {
    return nullptr;
  }
  /* Private, startup and tool-output roots refuse what they hold: one on a share nobody connected is held by its
   * text (`Roots::add`). Trusted roots admit, so such a root is dropped. */
  add_each(private_folders, [](const std::string &path) { folders().private_roots.add(path, true); });
  add_each(startup_folders, [](const std::string &path) { folders().startup_roots.add(path, true); });
  add_each(trusted, [](const std::string &path) { folders().trusted_roots.add(path); });
  if (tool_folders != nullptr) {
    add_each(tool_folders, [](const std::string &path) { folders().tool_roots.add(path, true); });
  }
  PyObject *iterator = PyObject_GetIter(families);
  if (iterator == nullptr) {
    return nullptr;
  }
  while (PyObject *pair = PyIter_Next(iterator)) {
    const char *parent = nullptr, *prefix = nullptr;
    PyObject *parent_path = nullptr;
    if (PyTuple_Check(pair) && PyTuple_GET_SIZE(pair) == 2) {
      parent_path = PyOS_FSPath(PyTuple_GET_ITEM(pair, 0));
      if (parent_path != nullptr && PyUnicode_Check(parent_path) && PyUnicode_Check(PyTuple_GET_ITEM(pair, 1))) {
        parent = PyUnicode_AsUTF8(parent_path);
        prefix = PyUnicode_AsUTF8(PyTuple_GET_ITEM(pair, 1));
      }
    }
    if (parent != nullptr && prefix != nullptr) {
      folders().families.add(parent, prefix);
    }
    PyErr_Clear();
    Py_XDECREF(parent_path);
    Py_DECREF(pair);
  }
  Py_DECREF(iterator);
  Py_RETURN_NONE;
}

/* The folders `add_chat_workspaces` registered, as spelled then (`chat_workspace` answers with them). */
static std::mutex &chat_parents_lock()
{
  static std::mutex mutex;
  return mutex;
}

struct ChatParent {
  std::string path;
  std::string resolved;
};

static std::vector<ChatParent> &chat_parent_paths()
{
  static std::vector<ChatParent> paths;
  return paths;
}

/** `add_chat_workspaces(parents, private_names)`: folders inside a private one that hold one folder per chat
 * (`<parent>/<chat id>`): a confined region that runs for a chat (`run_confined`'s `<chat id>/<call id>`) uses its own
 * chat's folder freely, as an open folder; every other chat's stays private. Below it, a folder with one of
 * `private_names` stays private. Add-only; refused while confined. */
PyObject *guard_add_chat_workspaces(PyObject * /*self*/, PyObject *args)
{
  PyObject *parents, *private_names;
  if (!PyArg_ParseTuple(args, "OO:add_chat_workspaces", &parents, &private_names)) {
    return nullptr;
  }
  if (refuse_if_confined("add_chat_workspaces")) {
    return nullptr;
  }
  if (!add_each(private_names, [](const std::string &name) { folders().open_private_names.add(name); }) ||
      !add_each(parents, [](const std::string &path) {
        const auto resolved = folders().chat_parents.add(path);
        std::lock_guard guard(chat_parents_lock());
        auto &known = chat_parent_paths();
        const auto found = std::find_if(known.begin(), known.end(), [&](const ChatParent &parent) {
          return parent.path == path;
        });
        if (found == known.end()) {
          known.push_back({path, resolved.value_or(path)});
        }
        else if (resolved) {
          found->resolved = *resolved;
        }
      }))
  {
    return nullptr;
  }
  Py_RETURN_NONE;
}

/** `chat_workspace(chat_id) -> str or None`: the folder a region running for `chat_id` uses as its own (the first
 * registered parent's), or None when `chat_id` is no chat id or no parent is registered. Read-only: the one answer
 * for every consumer (the file tools' FileWorkspace, a future helper process's roots). */
PyObject *guard_chat_workspace(PyObject * /*self*/, PyObject *arg)
{
  if (refuse_if_confined("chat_workspace")) {
    return nullptr; /* Never agent code's: it names another chat's folder for any id (the break-it of 20b6e6f205f). */
  }
  const char *text = PyUnicode_Check(arg) ? PyUnicode_AsUTF8(arg) : nullptr;
  if (text == nullptr) {
    PyErr_Clear();
    Py_RETURN_NONE;
  }
  const std::string chat = text;
  if (chat_handle(chat) == 0) {
    Py_RETURN_NONE;
  }
  std::lock_guard guard(chat_parents_lock());
  if (chat_parent_paths().empty()) {
    Py_RETURN_NONE;
  }
  std::string folder = chat_parent_paths().front().path;
#ifdef _WIN32
  const char sep = '\\';
#else
  const char sep = '/';
#endif
  if (folder.empty() || (folder.back() != '/' && folder.back() != sep)) {
    folder += sep;
  }
  return PyUnicode_DecodeFSDefault((folder + chat).c_str());
}

/** The alias the guard already resolved at workspace registration, without looking the path up again. */
PyObject *guard_workspace_keep_alias(PyObject * /*self*/, PyObject *arg)
{
  if (refuse_if_confined("workspace_keep_alias")) {
    return nullptr;
  }
  const char *text = PyUnicode_AsUTF8(arg);
  if (!text) {
    return nullptr;
  }
  const std::string plain = trimmed_key(text);
  std::string alias = text;
  {
    std::lock_guard guard(chat_parents_lock());
    for (const ChatParent &parent : chat_parent_paths()) {
      if (trimmed_key(parent.path) == plain) {
        alias = parent.resolved;
        break;
      }
    }
  }
  return PyUnicode_DecodeFSDefault(alias.c_str());
}

/** Retention may match a remote spelling as text, but must not resolve it. */
PyObject *guard_workspace_dependency_is_remote(PyObject * /*self*/, PyObject *arg)
{
  if (refuse_if_confined("workspace_dependency_is_remote")) {
    return nullptr;
  }
  const char *text = PyUnicode_AsUTF8(arg);
  if (!text) {
    return nullptr;
  }
  if (names_a_remote_file(text)) {
    Py_RETURN_TRUE;
  }
#ifndef _WIN32
  /* Retention does not need even the automounter keys that a person's scripts may use. */
  const auto table = automount::current_table();
#  ifdef __APPLE__
  constexpr bool fold = true;
#  else
  constexpr bool fold = false;
#  endif
  return PyBool_FromLong(automount::inside_any(text, table->points, fold));
#else
  Py_RETURN_FALSE;
#endif
}

/** `retire_chat(chat_id)`: the chat was deleted; what it left behind runs for no chat from now on (refused while
 * confined; `chat_retire`). */
PyObject *guard_retire_chat(PyObject * /*self*/, PyObject *arg)
{
  if (refuse_if_confined("retire_chat")) {
    return nullptr;
  }
  const char *text = PyUnicode_Check(arg) ? PyUnicode_AsUTF8(arg) : nullptr;
  if (text == nullptr) {
    PyErr_Clear();
    Py_RETURN_FALSE;
  }
  if (chat_handle(text) == 0) {
    Py_RETURN_FALSE; /* No chat id. */
  }
  chat_retire(text);
  Py_RETURN_TRUE;
}

/** `run_chat() -> str`: the chat this thread's confined region runs for ("" for none). Read-only, for Angelo's own
 * code and the suites; refused to agent code, which would learn the id of the chat whose region it runs in (the
 * break-it of 20b6e6f205f, SHOULD-5: chat folders can't be listed, so the id is the key to one). */
PyObject *guard_run_chat(PyObject * /*self*/, PyObject * /*args*/)
{
  if (refuse_if_confined("run_chat")) {
    return nullptr;
  }
  return PyUnicode_FromString(chat_id_of(run_chat()).c_str());
}

PyObject *guard_judge_path(PyObject * /*self*/, PyObject *args)
{
  /* For tests and the Python fallback's parity: how a path would be judged for a confined thread. */
  PyObject *path;
  int write = 0;
  if (!PyArg_ParseTuple(args, "O&|p:judge_path", PyUnicode_FSDecoder, &path, &write)) {
    return nullptr;
  }
  const char *text = PyUnicode_AsUTF8(path);
  const Refusal refusal = text ? folders().judge(text, write) : Refusal::Private;
  Py_DECREF(path);
  return PyUnicode_FromString(refusal == Refusal::Private ? "private" :
                              refusal == Refusal::Startup    ? "startup" :
                              refusal == Refusal::ToolOutput ? "tool_output" :
                              refusal == Refusal::Network    ? "network" :
                                                               "");
}

}  // namespace blender::angelo_guard
