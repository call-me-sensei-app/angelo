/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * The confinement's folders, as Angelo registers them (doc/angelo/script_confinement.rst): private, startup,
 * tool-output and trusted folders, the private families and the folders that hold each chat's own folder. Discovery
 * can be replaced, and all these registrations are refused while confined. Also
 * `judge_path`, how a path would be judged for a confined thread.
 */

#include <Python.h>

#include <algorithm>
#include <chrono>
#include <cstddef>
#include <cstring>
#include <initializer_list>
#include <memory>
#include <mutex>
#include <optional>
#include <string>
#include <utility>
#include <vector>

#include "bpy_angelo_guard_authority.hh"
#include "bpy_angelo_guard_confine_automount.hh"
#include "bpy_angelo_guard_confine_git.hh"
#include "bpy_angelo_guard_confine_git_policy.hh"
#include "bpy_angelo_guard_confine_intern.hh"
#include "bpy_angelo_guard_confine_journal.hh"
#include "bpy_angelo_guard_confine_paths.hh"
#include "bpy_angelo_guard_confine_startup.hh"
#include "bpy_angelo_guard_confine_write_roots.hh"
#include "bpy_angelo_guard_sha256.hh"

#ifdef _WIN32
#  include "bpy_angelo_guard_confine_tasks_win.hh"
#endif

namespace blender::angelo_guard {

using Clock = std::chrono::steady_clock;

struct StartupMeasurements {
  size_t task_inputs = 0;
  long long git_ns = 0;
  long long scheduler_ns = 0;
#ifdef _WIN32
  ScheduledTaskScan scheduler{"not_requested"};
#endif
};

template<typename Add> static bool for_each_path(PyObject *items, Add add)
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

bool add_each(PyObject *items, void (*add)(const std::string &))
{
  return for_each_path(items, add);
}

static void hold_loaded_blender_files(StartupRegistration &registration)
{
  if (!registration.has_narrowed_blender_folders()) {
    return;
  }
  Py_ssize_t position = 0;
  PyObject *module;
  while (PyDict_Next(PyImport_GetModuleDict(), &position, nullptr, &module)) {
    if (!PyModule_Check(module)) {
      continue;
    }
    PyObject *dict = PyModule_GetDict(module);
    for (const char *attribute : {"__file__", "__cached__"}) {
      PyObject *value = PyDict_GetItemString(dict, attribute);
      if (value && PyUnicode_Check(value)) {
        if (const char *path = PyUnicode_AsUTF8(value)) {
          registration.hold_loaded_blender_file(path);
        }
        else {
          PyErr_Clear();
        }
      }
    }
  }
}

#ifdef _WIN32
static ScheduledTaskInputs scheduled_task_inputs;

static bool collect_scheduled_task_roots(PyObject *admit,
                                         std::vector<std::string> &roots,
                                         StartupMeasurements &measurements,
                                         const bool reuse_discovery)
{
  if (reuse_discovery) {
    measurements.scheduler.status = "cached";
  }
  else {
    const auto started = Clock::now();
    measurements.scheduler = scheduled_task_programs();
    measurements.scheduler_ns = std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now() - started).count();
    scheduled_task_inputs.update(measurements.scheduler);
  }
  const auto &programs = scheduled_task_inputs.programs();
  if (programs.empty()) {
    return true;
  }
  PyObject *paths = PyTuple_New(Py_ssize_t(programs.size()));
  if (paths == nullptr) {
    return false;
  }
  for (size_t i = 0; i < programs.size(); i++) {
    PyObject *path = PyUnicode_FromWideChar(programs[i].data(), Py_ssize_t(programs[i].size()));
    if (path == nullptr) {
      Py_DECREF(paths);
      return false;
    }
    PyTuple_SET_ITEM(paths, Py_ssize_t(i), path);
  }
  /* Use the login scan's executable, dedicated-folder and sibling admission rules for these paths too. */
  PyObject *admitted = PyObject_CallOneArg(admit, paths);
  Py_DECREF(paths);
  if (admitted == nullptr) {
    return false;
  }
  const bool ok = for_each_path(admitted, [&](const std::string &path) {
    roots.push_back(path);
    measurements.task_inputs++;
  });
  Py_DECREF(admitted);
  return ok;
}
#endif

static PyObject *startup_walk_receipt(const StartupRegistration &registration, const StartupMeasurements &costs)
{
  const auto &walks = registration.walk_stats();
  PyObject *rows = PyList_New(Py_ssize_t(walks.size()));
  if (rows == nullptr) {
    return nullptr;
  }
  for (size_t i = 0; i < walks.size(); i++) {
    const auto &walk = walks[i];
    PyObject *path = PyUnicode_DecodeFSDefaultAndSize(walk.root.data(), Py_ssize_t(walk.root.size()));
#ifdef _WIN32
    const size_t windows_probes = walk.file_probes;
#else
    const size_t windows_probes = 0;
#endif
    PyObject *row = path ? Py_BuildValue("{s:N,s:n,s:O,s:n,s:n,s:s}",
                                        "root",
                                        path,
                                        "entries_processed",
                                        Py_ssize_t(walk.entries),
                                        "cap_hit",
                                        walk.cap_hit ? Py_True : Py_False,
                                        "file_probes",
                                        Py_ssize_t(walk.file_probes),
                                        "windows_file_identity_probes",
                                        Py_ssize_t(windows_probes),
                                        "mode",
                                        walk.direct_commands ? "direct" : "recursive") :
                           nullptr;
    if (row == nullptr) {
      Py_DECREF(rows);
      return nullptr;
    }
    PyList_SET_ITEM(rows, Py_ssize_t(i), row);
  }
  PyObject *scheduler = nullptr;
#ifdef _WIN32
  const auto &tasks = costs.scheduler;
  scheduler = Py_BuildValue("{s:s,s:n,s:n,s:n,s:n,s:O}",
                             "status", tasks.status,
                             "folders", Py_ssize_t(tasks.folders),
                             "tasks", Py_ssize_t(tasks.tasks),
                             "actions", Py_ssize_t(tasks.actions),
                             "errors", Py_ssize_t(tasks.errors),
                             "cap_hit", tasks.cap_hit ? Py_True : Py_False);
#else
  scheduler = Py_BuildValue("{s:s}", "status", "not_applicable");
#endif
  if (scheduler == nullptr) {
    Py_DECREF(rows);
    return nullptr;
  }
  return Py_BuildValue("{s:N,s:n,s:n,s:n,s:L,s:L,s:N}",
                       "alias_walks", rows,
                       "scheduled_task_root_inputs", Py_ssize_t(costs.task_inputs),
                       "derived_root_inputs", Py_ssize_t(registration.derived_roots()),
                       "deduplicated_alias_walks", Py_ssize_t(registration.walk_requests() - walks.size()),
                       "git_ns", costs.git_ns,
                       "scheduler_ns", costs.scheduler_ns,
                       "scheduler", scheduler);
}

PyObject *guard_add_roots(PyObject * /*self*/, PyObject *args)
{
  PyObject *private_folders, *startup_folders, *families, *trusted;
  PyObject *tool_folders = nullptr, *os_folders = nullptr, *work_folders = nullptr, *options = nullptr;
  if (!PyArg_ParseTuple(args,
                        "OOOO|OOOO!:add_roots",
                        &private_folders,
                        &startup_folders,
                        &families,
                        &trusted,
                        &tool_folders,
                        &os_folders,
                        &work_folders,
                        &PyDict_Type,
                        &options))
  {
    return nullptr;
  }
  if (refuse_if_confined("add_roots")) {
    return nullptr;
  }
  PyObject *home_path = options != nullptr ? PyDict_GetItemString(options, "home") : nullptr;
  const char *home = home_path != nullptr ? PyUnicode_AsUTF8(home_path) : nullptr;
  if (home_path != nullptr && home == nullptr) {
    return nullptr;
  }
  /* Private, startup and tool-output roots refuse what they hold: one on a share nobody connected is held by its
   * text (`Roots::add`). Trusted roots admit, so such a root is dropped. */
  const bool replace_discovery = options != nullptr && PyDict_GetItemString(options, "replace_discovery") == Py_True;
  static std::shared_ptr<StartupRegistration::Discovery> startup_discovery;
  const bool reuse_discovery = replace_discovery && startup_discovery &&
                               PyDict_GetItemString(options, "reuse_discovery") == Py_True;
  auto observed = reuse_discovery    ? startup_discovery :
                  replace_discovery ? std::make_shared<StartupRegistration::Discovery>() :
                                      nullptr;
  StartupRegistration registration(home, observed.get());
  Roots discovered(Roots::Startup::System);
  StartupMeasurements measurements;
  const bool measure = options != nullptr && PyDict_GetItemString(options, "walk_stats") == Py_True;
  std::vector<std::string> work, git_configs, git_roots, active_roots;
  std::optional<std::string> git_home;
  if (work_folders != nullptr && !for_each_path(work_folders, [&](const std::string &path) {
        registration.add_work_folder(path);
        work.push_back(path);
      }))
  {
    return nullptr;
  }
  if (options != nullptr) {
    const auto add_option_paths = [&](const char *name, auto add) {
      PyObject *paths = Py_XNewRef(PyDict_GetItemString(options, name));
      const bool ok = paths == nullptr || for_each_path(paths, add);
      Py_XDECREF(paths);
      return ok;
    };
    if (!add_option_paths("declared_commands", [&](const std::string &path) {
           registration.add_declared_command(path);
         }) ||
        !add_option_paths("program_bases", [&](const std::string &path) {
           registration.add_program_base(path);
         }) ||
        !add_option_paths("package_bases", [&](const std::string &path) {
           registration.add_package_base(path);
         }) ||
        !add_option_paths("conda_prefixes", [&](const std::string &path) { registration.add_conda_prefix(path); }) ||
        !add_option_paths("conventional_paths", [&](const std::string &path) {
           registration.add_conventional_path(path);
         }) ||
        !add_option_paths("loader_entries", [&](const std::string &path) { registration.add_loader_entry(path); }) ||
        !add_option_paths("loader_namespaces", [&](const std::string &path) {
           registration.add_loader_namespace(path);
         }) ||
        !add_option_paths("namespace_paths", [&](const std::string &path) {
           registration.add_namespace_path(path);
         }) ||
        !add_option_paths("command_extensions", [&](const std::string &extension) {
           registration.add_command_extension(extension);
         }) ||
        !add_option_paths("blender_script_roots", [&](const std::string &path) {
           registration.add_blender_script_root(path);
         }) ||
        !add_option_paths("git_configs", [&](const std::string &path) { git_configs.push_back(path); }) ||
        !add_option_paths("git_roots", [&](const std::string &path) { git_roots.push_back(path); }) ||
        !add_option_paths("active_roots", [&](const std::string &path) { active_roots.push_back(path); }))
    {
      return nullptr;
    }
    if (PyObject *value = PyDict_GetItemString(options, "git_home")) {
      const char *text = PyUnicode_AsUTF8(value);
      if (text == nullptr) {
        return nullptr;
      }
      git_home = text;
      for (const auto &path : active_roots) {
        if (std::find(git_roots.begin(), git_roots.end(), path) == git_roots.end()) {
          git_roots.push_back(path);
        }
      }
    }
  }
  std::vector<std::string> blender_roots, system_roots;
  if (!add_each(private_folders, [](const std::string &path) { folders().private_roots.add(path, true); }) ||
      !for_each_path(startup_folders, [&](const std::string &path) { blender_roots.push_back(path); }) ||
      (os_folders != nullptr &&
       !for_each_path(os_folders, [&](const std::string &path) { system_roots.push_back(path); })) ||
      !for_each_path(trusted, [&](const std::string &path) { registration.add_trusted(folders().trusted_roots, path); }) ||
      (tool_folders != nullptr &&
       !add_each(tool_folders, [](const std::string &path) { folders().tool_roots.add(path, true); })))
  {
    return nullptr;
  }
#ifdef _WIN32
  PyObject *task_places = options != nullptr ? Py_XNewRef(PyDict_GetItemString(options, "task_places")) : nullptr;
  if (task_places != nullptr) {
    const bool ok = collect_scheduled_task_roots(task_places, system_roots, measurements, reuse_discovery);
    Py_DECREF(task_places);
    if (!ok) {
      return nullptr;
    }
  }
#endif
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
  if (PyErr_Occurred()) {
    return nullptr;
  }
  int retain = 0;
  if (os_folders != nullptr && options != nullptr) {
    if (PyObject *check = Py_XNewRef(PyDict_GetItemString(options, "retain_startup"))) {
      /* The scheduled-task admission above can discover an incomplete scan too. */
      if (PyCallable_Check(check)) {
        PyObject *result = PyObject_CallNoArgs(check);
        Py_DECREF(check);
        if (result == nullptr) {
          return nullptr;
        }
        retain = PyObject_IsTrue(result);
        Py_DECREF(result);
        if (retain < 0) {
          return nullptr;
        }
      }
      else {
        retain = check == Py_True;
        Py_DECREF(check);
      }
    }
  }
  {
    /* The Python inputs have been consumed. A confined writer sees one side of this boundary. */
    const auto publication = folders().lock_startup_publication();
    const auto git_started = measure ? Clock::now() : Clock::time_point{};
    if (git_home) {
      folders().configure_git_startup(git_configs, *git_home, work, active_roots, replace_discovery);
    }
    else if (!active_roots.empty()) {
      folders().refresh_active_roots(active_roots);
    }
    if (replace_discovery || !git_roots.empty()) {
      folders().register_git_roots(git_roots, replace_discovery);
    }
    if (measure) {
      measurements.git_ns = std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now() - git_started).count();
    }
    /* App-owned write-only roots are independent of the discovery boundary. */
    for (const auto &path : blender_roots) {
      registration.add(folders().startup_roots, path, true);
    }
    for (const auto &folder : folders().active_root_keys()) {
      registration.add_active_project_key(folder);
    }
    for (const auto &path : system_roots) {
      registration.add(discovered, path, true);
    }
    hold_loaded_blender_files(registration);
    if (os_folders != nullptr) {
      folders().publish_os_startup(discovered, replace_discovery, retain != 0 || registration.keep_previous());
      if (replace_discovery && !reuse_discovery) {
        startup_discovery = std::move(observed);
      }
    }
  }
  if (measure) {
    return startup_walk_receipt(registration, measurements);
  }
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

/** `add_chat_workspaces(parents, private_names, git_roots=(), active_roots=(), inventory=False)`: folders inside a
 * private one that hold one folder per chat (`<parent>/<chat id>`): a confined region that runs for a chat
 * (`run_confined`'s `<chat id>/<call id>`) uses its own chat's folder freely; every other chat's stays private.
 * Below it, a folder with one of `private_names` stays private. Extra Git and active roots supply startup policy
 * only. Add-only; refused while confined. */
PyObject *guard_add_chat_workspaces(PyObject * /*self*/, PyObject *args)
{
  PyObject *parents, *private_names, *git_roots = nullptr, *active_roots = nullptr;
  int inventory = 0;
  if (!PyArg_ParseTuple(
          args, "OO|OOp:add_chat_workspaces", &parents, &private_names, &git_roots, &active_roots, &inventory))
  {
    return nullptr;
  }
  if (refuse_if_confined("add_chat_workspaces")) {
    return nullptr;
  }
  std::vector<std::string> roots, active;
  if (!add_each(private_names, [](const std::string &name) { folders().open_private_names.add(name); }) ||
      !for_each_path(parents, [&](const std::string &path) {
        const auto resolved = folders().chat_parents.add(path);
        roots.push_back(path);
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
      }) ||
      (git_roots != nullptr && !for_each_path(git_roots, [&](const std::string &path) { roots.push_back(path); })) ||
      (active_roots != nullptr && !for_each_path(active_roots, [&](const std::string &path) { active.push_back(path); })))
  {
    return nullptr;
  }
  if (!active.empty()) {
    folders().refresh_active_roots(active);
  }
  if (!roots.empty()) {
    folders().register_git_roots(roots, inventory != 0);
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

/** `add_policy(paths, patterns)`: deny-read rules (policy_deny_read.py `enforced`): resolved folders and files, and
 * folded glob patterns. Add-only; refused while confined. A path on a share nobody connected is held by its text
 * (`Roots::add`, refusing), never dropped. */
PyObject *guard_add_policy(PyObject * /*self*/, PyObject *args)
{
  PyObject *paths, *patterns;
  if (!PyArg_ParseTuple(args, "OO:add_policy", &paths, &patterns)) {
    return nullptr;
  }
  if (refuse_if_confined("add_policy")) {
    return nullptr;
  }
  if (!add_each(paths, [](const std::string &path) { folders().policy_roots.add(path, true); }) ||
      !add_each(patterns, [](const std::string &pattern) { folders().policy_globs.add(pattern); }))
  {
    return nullptr;
  }
  Py_RETURN_NONE;
}

PyObject *guard_judge_path(PyObject * /*self*/, PyObject *args)
{
  /* For tests and the Python fallback's parity: how a path would be judged for a confined thread. */
  PyObject *path;
  int write = 0;
  if (!PyArg_ParseTuple(args, "O&|p:judge_path", PyUnicode_FSDecoder, &path, &write)) {
    return nullptr;
  }
  if (write && !confined_now()) {
    refresh_live_write_roots();
  }
  const char *text = PyUnicode_AsUTF8(path);
  const Refusal refusal = text ? folders().judge(text, write, -1, false, Change::Content, PathUse::Preview) :
                                 Refusal::Private;
  Py_DECREF(path);
  return PyUnicode_FromString(refusal == Refusal::Private ? "private" :
                              refusal == Refusal::Startup    ? "startup" :
                              refusal == Refusal::OsStartup  ? "os_startup" :
                              refusal == Refusal::ToolOutput ? "tool_output" :
                              refusal == Refusal::Network    ? "network" :
                              refusal == Refusal::Outside    ? "outside" :
                              refusal == Refusal::Policy     ? "policy" :
                                                               "");
}

}  // namespace blender::angelo_guard
