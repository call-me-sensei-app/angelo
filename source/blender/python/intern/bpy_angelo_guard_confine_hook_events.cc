/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file Audit-event inventory and event dispatch on a confined thread. */

#include <array>
#include <cctype>
#include <cstddef>
#include <cstring>
#include <string>
#include <string_view>
#include <unordered_map>
#include <vector>

#include "bpy_angelo_guard_confine_hook_events.hh"
#include "bpy_angelo_guard_confine_intern.hh"
#include "bpy_angelo_guard_confine_journal.hh"
#include "bpy_angelo_guard_confine_paths.hh"
#include "bpy_angelo_guard_confine_remote.hh"
#include "bpy_angelo_guard_confine_startup.hh"

namespace blender::angelo_guard {

const std::unordered_map<std::string_view, Event> &events()
{
  static const std::unordered_map<std::string_view, Event> table = {
      {"open", {Kind::File, {{0, 'o', -1}}}},
      {"os.rename", {Kind::File, {{0, 'm', 2}, {1, 'v', 3}}}},
      {"os.remove", {Kind::File, {{0, 'm', 1, WriteIntent::Remove}}}},
      {"os.rmdir", {Kind::File, {{0, 'm', 1, WriteIntent::Remove}}}},
      {"os.mkdir", {Kind::File, {{0, 'm', 2, WriteIntent::Directory}}}},
      {"os.chmod", {Kind::File, {{0, 'm', 2}}}},
      {"os.chown", {Kind::File, {{0, 'm', 3}}}},
      {"os.utime", {Kind::File, {{0, 'm', 3, WriteIntent::UnchangedMode}}}},
      {"os.truncate", {Kind::File, {{0, 'w', -1}}}},
      {"os.chflags", {Kind::File, {{0, 'm', -1, WriteIntent::UnchangedMode}}}},
      {"os.link", {Kind::File, {{0, 's', 2}, {1, 'l', 3}}}},
      {"os.symlink", {Kind::File, {{0, 't', -1}, {1, 'l', 2}}}},
      {"os.listdir", {Kind::File, {{0, 'r', -1}}}},
      {"os.scandir", {Kind::File, {{0, 'r', -1}}}},
      {"os.chdir", {Kind::File, {{0, 'r', -1}}}},
      {"os.fwalk", {Kind::File, {{0, 'r', 4}}}},
      /* Python 3.13's os.walk raises its own event before its first scandir (found by the inventory's probe): the
       * top folder, judged as the listing it is. */
      {"os.walk", {Kind::File, {{0, 'r', -1}}}},
      /* pathlib's own walk and globs raise theirs before their first scandir (the inventory's stdlib events): the
       * folder, judged as the listing it is. */
      {"pathlib.Path.walk", {Kind::File, {{0, 'r', -1}}}},
      {"pathlib.Path.glob", {Kind::File, {{0, 'r', -1}}}},
      {"pathlib.Path.rglob", {Kind::File, {{0, 'r', -1}}}},
      /* Windows: a descriptor's raw handle is its file (judged as the descriptor is). A handle made into a
       * descriptor (msvcrt.open_osfhandle) is judged by its wrapper as every handle is (wrap_io.cc, handle_wraps: one
       * the script made, or a file it may use), never refused whole: multiprocessing's spawn makes its own pipe a
       * descriptor before its start, which is refused as a program (build3, 6c49a17). */
      {"msvcrt.get_osfhandle", {Kind::File, {{0, 'f', -1}}}},
      {"os.lockf", {Kind::File, {{0, 'f', -1}}}}, /* A lock on a descriptor: judged as its file. */
      /* fcntl's descriptor calls (flags, locks, a device's requests): judged as the descriptor's file. */
      {"fcntl.fcntl", {Kind::File, {{0, 'f', -1}}}},
      {"fcntl.ioctl", {Kind::File, {{0, 'f', -1}}}},
      {"fcntl.flock", {Kind::File, {{0, 'f', -1}}}},
      {"fcntl.lockf", {Kind::File, {{0, 'f', -1}}}},
      /* A signal to one of this process's threads (Angelo's own among them). */
      {"signal.pthread_kill", {Kind::ProcessState}},
      {"msvcrt.locking", {Kind::File, {{0, 'f', -1}}}},
      {"os.listxattr", {Kind::File, {{0, 'r', -1}}}},
      {"os.getxattr", {Kind::File, {{0, 'r', -1}}}},
      {"os.setxattr", {Kind::File, {{0, 'm', -1, WriteIntent::UnchangedMode}}}},
      {"os.removexattr", {Kind::File, {{0, 'm', -1}}}},
      /* Changes CPython raises no event for: their wrappers raise these (bpy_angelo_guard_confine_wrap_lookup.cc,
       * `audit_wraps`), with the path and its folder descriptor. A FIFO or device node made is judged as a write,
       * the link walk included; a new root folder for the process is refused. */
      {"angelo.os.mkfifo", {Kind::File, {{0, 'm', 1}}}},
      {"angelo.os.mknod", {Kind::File, {{0, 'm', 1}}}},
      {"angelo.os.chroot", {Kind::ProcessState}},
      {"shutil.copyfile", {Kind::File, {{0, 'r', -1}, {1, 'w', -1, WriteIntent::NonExecutable}}}},
      {"shutil.copymode", {Kind::File, {{0, 'r', -1}, {1, 'm', -1}}}},
      {"shutil.copystat", {Kind::File, {{0, 'r', -1}, {1, 'm', -1}}}},
      {"shutil.copytree", {Kind::File, {{0, 'r', -1}, {1, 'm', -1, WriteIntent::Directory}}}},
      {"shutil.move", {Kind::File, {{0, 'm', -1}, {1, 'v', -1}}}},
      {"shutil.rmtree", {Kind::File, {{0, 'm', 1, WriteIntent::RemoveTree}}}},
      {"shutil.chown", {Kind::File, {{0, 'm', -1}}}},
      {"shutil.make_archive", {Kind::File, {{0, 'w', -1}, {2, 'r', -1}}}},
      {"shutil.unpack_archive", {Kind::File, {{0, 'r', -1}, {1, 'm', -1}}}},
      {"sqlite3.connect", {Kind::File, {{0, 'd', -1}}}},
      {"glob.glob", {Kind::File, {{0, 'g', -1}}}},
      {"glob.glob/2", {Kind::File, {{0, 'g', 3}}}},
      {"tempfile.mkstemp", {Kind::File, {{0, 'w', -1, WriteIntent::NonExecutable}}}},
      {"tempfile.mkdtemp", {Kind::File, {{0, 'm', -1, WriteIntent::Directory}}}},
      {"mmap.__new__", {Kind::File, {{0, 'f', -1}}}},
      {"_winapi.CreateJunction", {Kind::File, {{0, 't', -1}, {1, 'l', -1}}}},
      /* `shutil.copy2` / `copy` / `copytree` on Windows (Python 3.12+) copy through CopyFile2 directly, raising no
       * `shutil.copyfile` event (head-10/11 re-read MUST): judged as that copy is, source read, target written. */
      {"_winapi.CopyFile2", {Kind::File, {{0, 'r', -1}, {1, 'w', -1}}}},
      /* Windows' raw handles (`_winapi.ReadFile` reads one with no descriptor to judge): judged as a write, its
       * strictest use, whatever access it asks for. */
      {"_winapi.CreateFile", {Kind::File, {{0, 'w', -1}}}},
      {"subprocess.Popen", {Kind::Process}},
      {"os.system", {Kind::Process}},
      {"os.exec", {Kind::Process}},
      {"os.spawn", {Kind::Process}},
      {"os.posix_spawn", {Kind::Process}},
      {"os.fork", {Kind::Process}},
      {"os.forkpty", {Kind::Process}},
      {"os.startfile", {Kind::Process}},
      {"os.startfile/2", {Kind::Process}},
      {"_winapi.CreateProcess", {Kind::Process}},
      /* Other processes: a handle to one (to end it or read what it holds), and WMI queries, which read every
       * process's command line (where tokens are passed). */
      {"_winapi.OpenProcess", {Kind::Process}},
      {"_winapi.TerminateProcess", {Kind::Process}},
      {"_wmi.exec_query", {Kind::Process}},
      /* A signal: refused while confined; Angelo's own code reaches only itself and its descendants (_owned.cc). */
      {"os.kill", {Kind::Signal}},
      {"os.killpg", {Kind::Signal}},
      /* A named pipe server other processes connect to. */
      {"_winapi.CreateNamedPipe", {Kind::Network}},
      {"pty.spawn", {Kind::Process}},
      {"webbrowser.open", {Kind::Process}},
      {"os.add_dll_directory", {Kind::Native}},
      {"sys.addaudithook", {Kind::Guard}},
      {"sys.settrace", {Kind::Guard}},
      {"sys.setprofile", {Kind::Guard}},
      {"sys.monitoring.register_callback", {Kind::Guard}},
      {"sys._current_frames", {Kind::Guard}},
      {"gc.get_objects", {Kind::Guard}},
      {"gc.get_referrers", {Kind::Guard}},
      {"gc.get_referents", {Kind::Guard}},
      {"function.__new__", {Kind::Guard}},
      /* Every thread's current exception, with its traceback's frames (as sys._current_frames). */
      {"sys._current_exceptions", {Kind::Guard}},
      {"sqlite3.enable_load_extension", {Kind::Native}},
      {"sqlite3.load_extension", {Kind::Native}},
      {"_thread.start_new_thread", {Kind::Thread}},
      {"_thread.start_joinable_thread", {Kind::Thread}},
      {"import", {Kind::Import}},
      {"object.__setattr__", {Kind::SetAttr}},
      {"object.__delattr__", {Kind::SetAttr}},
      {"urllib.Request", {Kind::Network}},
      /* The Windows registry: its Run keys start programs at login. Reads stay; every change is refused. */
      {"winreg.SetValue", {Kind::Startup}},
      {"winreg.CreateKey", {Kind::Startup}},
      {"winreg.DeleteKey", {Kind::Startup}},
      {"winreg.DeleteValue", {Kind::Startup}},
      {"winreg.LoadKey", {Kind::Startup}},
      {"winreg.SaveKey", {Kind::Startup}},
      {"winreg.ConnectRegistry", {Kind::Network}},
      {"winreg.DisableReflectionKey", {Kind::Startup}}, /* A key's reflection changed for every program. */
      {"winreg.EnableReflectionKey", {Kind::Startup}},
      /* The whole process's limits: they can't be raised back, and every program Angelo starts inherits them
       * (bpy_angelo_guard_confine_process.cc has the rest of the process's state). */
      /* The environment and the working folder: every program Angelo starts and every relative path it opens
       * (refused inside a region too, whatever installed code makes the change). `os.chdir` is judged as a path
       * first. */
      {"os.putenv", {Kind::Environment}},
      {"os.unsetenv", {Kind::Environment}},
      {"resource.setrlimit", {Kind::ProcessState}},
      {"resource.prlimit", {Kind::ProcessState}},
  };
  return table;
}

/** Event families refused whole on a confined thread: the network and foreign code. */
static const std::pair<const char *, Kind> FAMILY_PREFIXES[] = {
    {"socket.", Kind::Network},   {"http.client.", Kind::Network}, {"ftplib.", Kind::Network},
    {"smtplib.", Kind::Network},  {"imaplib.", Kind::Network},     {"poplib.", Kind::Network},
    {"nntplib.", Kind::Network},  {"telnetlib.", Kind::Network},   {"ctypes.", Kind::Native},
    {"_ctypes.", Kind::Native},   {"cffi.", Kind::Native},
};

std::optional<Kind> family(const char *event)
{
  for (const auto &[prefix, kind] : FAMILY_PREFIXES) {
    if (strncmp(event, prefix, strlen(prefix)) == 0) {
      return kind;
    }
  }
  return std::nullopt;
}

/** Whether the Python frame that raised the event runs agent code. */
static bool innermost_is_agent()
{
  PyFrameObject *frame = PyEval_GetFrame(); /* Borrowed. */
  if (frame == nullptr) {
    return false;
  }
  PyCodeObject *code = PyFrame_GetCode(frame);
  const bool agent = agent_code(code);
  Py_DECREF(code);
  return agent;
}

/** Whether `event`'s first character starts any name `events()` holds or any `FAMILY_PREFIXES` entry: built once, from
 * those same lists, so an event it says no to would find nothing in either (the coordinator's (Q): `builtins.id`,
 * thousands a run, no longer hashes its name and walks the prefixes only to return 0). */
bool handled_first_char(const char *event)
{
  static const std::array<bool, 256> handled = [] {
    std::array<bool, 256> first{};
    for (const auto &item : events()) {
      if (!item.first.empty()) {
        first[(unsigned char)item.first[0]] = true;
      }
    }
    for (const auto &item : FAMILY_PREFIXES) {
      first[(unsigned char)item.first[0]] = true;
    }
    return first;
  }();
  return handled[(unsigned char)event[0]];
}

/** An `import` event's module name and file (its first two arguments; the file may be None): empty when not text. */
std::string import_arg(PyObject *args, const Py_ssize_t index)
{
  PyObject *value = args != nullptr && PyTuple_Check(args) && PyTuple_GET_SIZE(args) > index ?
                        PyTuple_GET_ITEM(args, index) :
                        nullptr;
  const char *text = value != nullptr && PyUnicode_Check(value) ? PyUnicode_AsUTF8(value) : nullptr;
  if (text == nullptr) {
    PyErr_Clear();
    return std::string();
  }
  return text;
}

/** Modules that open files (or run code) natively, out of every check: refused on import while confined, by full
 * name, last component or file (`module_is_one_of`: an alias such as `x._dbm` is the same extension). The in-app
 * inventory (test_blender_confinement_native_openers) classifies every bundled extension module against this. */
static bool native_file_module(PyObject *args)
{
  const std::string name = import_arg(args, 0);
  const std::string file = import_arg(args, 1);
  return !name.empty() && module_is_one_of(name, file, extension_origin(file), NATIVE_FILE_MODULES);
}

/** Whether `os.add_dll_directory`'s folder (its first argument, a path) is a trusted one. */
static bool trusted_folder(PyObject *args)
{
  if (PyTuple_GET_SIZE(args) < 1) {
    return false;
  }
  PyObject *path = PyOS_FSPath(PyTuple_GET_ITEM(args, 0));
  if (path == nullptr) {
    PyErr_Clear();
    return false;
  }
  const char *text = PyUnicode_Check(path) ? PyUnicode_AsUTF8(path) : nullptr;
  const bool trusted = text != nullptr && folders().trusted(text);
  if (text == nullptr) {
    PyErr_Clear();
  }
  Py_DECREF(path);
  return trusted;
}

/* Windows' pipe pair a process makes for itself (`multiprocessing.connection.Pipe`, every pool's change notifier),
 * judged by its arguments, whoever calls: `_winapi.CreateNamedPipe` is wrapped (local_pipe_created, in
 * bpy_angelo_guard_confine_wrap_native.cc) and lets through only a fresh, single-instance pipe in this machine's
 * local namespace (`\\.\pipe\`); its name is remembered on this thread, and one `_winapi.CreateFile` of exactly
 * that name (the process connecting to itself) passes; every other pipe, remote (`\\server\pipe\`, `\\?\UNC\`)
 * or created elsewhere, is judged as before: refused. */
static thread_local std::vector<std::string> pipes_to_connect;
static thread_local bool creating_local_pipe = false;

void local_pipe_creating(bool creating)
{
  creating_local_pipe = creating;
}

void local_pipe_created(const std::string &name)
{
  pipes_to_connect.push_back(name);
}

std::string pipe_key(const char *name)
{
  std::string key(name);
  for (char &c : key) {
    c = char(tolower((unsigned char)c));
    if (c == '/') {
      c = '\\';
    }
  }
  return key;
}

static bool local_pipe_event(const char *name, PyObject *args)
{
  if (strcmp(name, "_winapi.CreateNamedPipe") == 0) {
    return creating_local_pipe; /* The wrapper judged its arguments. */
  }
  if (strcmp(name, "_winapi.CreateFile") != 0 || pipes_to_connect.empty() || PyTuple_GET_SIZE(args) < 1) {
    return false;
  }
  PyObject *file = PyTuple_GET_ITEM(args, 0);
  const char *text = PyUnicode_Check(file) ? PyUnicode_AsUTF8(file) : nullptr;
  if (text == nullptr) {
    PyErr_Clear();
    return false;
  }
  const std::string key = pipe_key(text);
  for (auto it = pipes_to_connect.begin(); it != pipes_to_connect.end(); ++it) {
    if (*it == key) {
      pipes_to_connect.erase(it); /* Once: the process connecting to the pipe it just made. */
      return true;
    }
  }
  return false;
}

int judge(const char *name, const Event &event, PyObject *args)
{
  if (local_pipe_event(name, args)) {
    return 0;
  }
  switch (event.kind) {
    case Kind::File:
      return judge_file_event(event, name, args);
    case Kind::Environment:
      /* An installed library setting a variable as it loads is a developer tool's setup (USD's schema generator
       * disables prim definitions process-wide): it is refused too, and says so. */
      return process_change_refused(
          in_installed_import() ?
              "the environment, set by a library as it loads (a developer tool, such as USD's schema generator: run "
              "it outside Angelo)" :
              "the environment (Angelo's, inherited by every program it starts: pass a setting to the code that "
              "needs it instead)",
          true);
    case Kind::Process:
      return refuse(PROGRAMS, name);
    case Kind::Signal:
      return signal_refused(name, args, true);
    case Kind::Native:
      /* A DLL folder an installed package adds as it imports (pxr's `Tf.WindowsImportWrapper` adds the app's own
       * shared library folder): only a trusted folder, which no script can write, so nothing is planted there. */
      if (strcmp(name, "os.add_dll_directory") == 0 && trusted_folder(args)) {
        return 0;
      }
      return refuse(NATIVE, name);
    case Kind::Network:
      return socketpair_event_allowed(name, args) ? 0 : refuse(NETWORK, name);
    case Kind::Guard:
      return refuse(GUARD, name);
    case Kind::Startup:
      return refuse(OS_STARTUP, name); /* The registry's run keys, cmd's AutoRun: what the system runs on its own. */
    case Kind::ProcessState:
      return refuse(PROCESS, name);
    case Kind::Thread: {
      PyObject *function = PyTuple_GET_SIZE(args) > 0 ? PyTuple_GET_ITEM(args, 0) : nullptr;
      /* The wrapped starts (install_wrappers) give a confined thread's function the trampoline: any other start
       * from a confined thread is refused. */
      if (function == nullptr || Py_TYPE(function) != &deferred_type) {
        return refuse(GUARD, name);
      }
      return 0;
    }
    case Kind::Import: {
      if (native_file_module(args)) {
        return refuse(NATIVE, "a module that opens files natively");
      }
      PyObject *file = PyTuple_GET_SIZE(args) > 1 ? PyTuple_GET_ITEM(args, 1) : nullptr;
      if (file == nullptr || !PyUnicode_Check(file)) {
        return 0;
      }
      const char *text = PyUnicode_AsUTF8(file);
      if (text == nullptr) {
        PyErr_Clear();
        return 0;
      }
      if (native_loader_suffix(text) && !folders().trusted(text)) {
        return refuse(NATIVE, text);
      }
      return 0;
    }
    case Kind::SetAttr: {
      PyObject *attribute = PyTuple_GET_SIZE(args) > 1 ? PyTuple_GET_ITEM(args, 1) : nullptr;
      if (attribute == nullptr || !PyUnicode_Check(attribute)) {
        return 0;
      }
      /* A function's code and defaults: the agent may change its own functions' (`namedtuple`'s defaults on the
       * `__new__` it made); an installed function's only installed code may change (`types.coroutine`), never the
       * agent's own frame. Classes are journaled by their setattr (bpy_angelo_guard_confine_types.cc). */
      PyObject *subject = PyTuple_GET_ITEM(args, 0);
      PyObject *value = PyTuple_GET_SIZE(args) > 2 ? PyTuple_GET_ITEM(args, 2) : nullptr;
      if (PyUnicode_CompareWithASCIIString(attribute, "__code__") == 0 && value != nullptr && PyCode_Check(value) &&
          !agent_code((PyCodeObject *)value) && PyFunction_Check(subject) &&
          agent_code((PyCodeObject *)PyFunction_GetCode(subject)))
      {
        return refuse(GUARD, "__code__"); /* The agent's own function made to run installed code: laundering. */
      }
      for (const char *guarded : {"__code__", "__defaults__", "__kwdefaults__", "__globals__", "__closure__"}) {
        if (PyUnicode_CompareWithASCIIString(attribute, guarded) == 0) {
          const bool own = PyFunction_Check(subject) &&
                           agent_code((PyCodeObject *)PyFunction_GetCode(subject));
          return own || !innermost_is_agent() ? 0 : refuse(GUARD, guarded);
        }
      }
      return 0;
    }
  }
  return 0;
}


}  // namespace blender::angelo_guard
