/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file Confinement state and agent code identity. */

#include <Python.h>

#include <new>
#include <string>
#include <unordered_map>
#include <unordered_set>
#include <vector>

#include "bpy_angelo_guard_confine.hh"
#include "bpy_angelo_guard_confine_chats_code.hh"
#include "bpy_angelo_guard_confine_intern.hh"
#include "bpy_angelo_guard_confine_journal.hh"
#include "bpy_angelo_guard_confine_paths.hh"

namespace blender::angelo_guard {

const char *const PRIVATE =
    "An agent script can't open Angelo's private settings, keys, approvals or connection records.";
const char *const PROGRAMS =
    "An agent script can't start other programs. Ask the person to run it, or to approve it as its own step "
    "outside the script.";
const char *const NATIVE = "An agent script can't load native code.";
const char *const GUARD = "An agent script can't change how Angelo checks scripts.";
const char *const STARTUP = "An agent script can't change what Angelo loads at startup.";
const char *const OS_STARTUP =
    "An agent script can't change files your system, your shells or other programs run on their own.";
const char *const AUTORUN = "An agent script can't make code run when a file opens.";
const char *const TOOL_OUTPUT =
    "An agent script can't change files Angelo's tools saved for it to read. Write a copy somewhere else.";
/* Angelo's own code (not a script) asked a Blender writer to write where C says it may not (writable.cc). The words
 * of owned_paths.require_writable's refusal, which the interface translates. */
const char *const WRITE = "Angelo writes only where it made something, where you chose, or in its own folders";
const char *const WRITE_STEERED =
    "Angelo writes only where it made something, where you chose, or in its own folders. An agent chose this "
    "output path: to write here yourself, choose the output path again";
const char *const OPERATOR =
    "An agent script can't run this operator: it opens another program, installs code or saves preferences.";
const char *const GRANT = "Not while an agent script is running: only your own click in Angelo can do this.";
const char POINTER[] =
    "An agent script can't move the pointer, send input or open a menu under it: only your own click in Angelo "
    "can do this.";
const char *const NETWORK =
    "An agent script can't use the network. Downloads go through Angelo's download tool.";
const char *const PROCESS =
    "An agent script can't change how Angelo's process runs: its limits, priority, identity or what runs at fork.";
const char *const PREFERENCES = "An agent script can't change Preferences. Ask the person to change them.";
const char *const DRIVER_CODE =
    "An agent script can't write a driver expression that runs Python. A simple expression (math on the driver's "
    "variables) works.";
const char *const STYLE_MODULE = "An agent script can't set a style module: its Python runs when the scene renders.";
const char *const POLICY =
    "An agent script can't open this file or folder: a deny-read rule (yours or your organization's) covers it.";
const char *const MARK = "<angelo-reviewed-script>";
const char *const DRIVER = "<bpy driver>";

constinit thread_local ConfineState<int> depth;
constinit thread_local ConfineState<bool> pending;
thread_local bool busy = false;
thread_local bool quiet = false;
std::atomic<bool> armed{false};
PyObject *script_confined_type = nullptr;

/* Agent code other than by name, held only here (GIL): file names compiled while confined, and code objects run
 * while confined (exec of a string, a file the script wrote and imported). */
static PyObject *tainted_names = nullptr; /* set of str */

/* Agent code that outlived its region (a script's function held where the region's end can't replace it, a
 * generator) runs at depth zero, where only the stack test confines it; and it can be on a stack only while it
 * exists. Agent code by identity lives in one set, `counted_codes`, and each member holds
 * `BLI_fileops_confine_codes` while it is in the set: a code object is added once, when it becomes agent code, and
 * leaves only when the code watcher sees it freed (DESTROY), so a weak reference cleared before a finalizer
 * resurrects the code can't drop it (BREAKIT break-it-confine-count-14a2d702b19 SHOULD-2). Its name is never read a
 * second time to decide (`_imp._fix_co_filename` renames live code):
 * - named as agent code (MARK, DRIVER): the watcher adds each one made under those names, however it is made
 *   (compiling, unmarshalling, `code.replace`, the constants of any of them), and the rename wrapper adds each one
 *   renamed to them (`count_agent_code_tree`);
 * - tainted (`taint`: code a confined thread compiled or ran under a name of no file, `<string>`): the whole tree of
 *   nested code constants, however deep (MUST-1 of the same review: a walk that stopped at depth 64 let deeper code
 *   through as installed code);
 * - a tainted name: `BLI_fileops_confine_always`, since code made under it earlier is agent code too. Only a script
 *   compiling under a file name of its own (rare) taints a name.
 * `agent_code` reads the names, then the set. Held with the GIL. Assumes no other code watcher resurrects a code
 * object after ours saw it freed (only C can register one; `_testcapi` is not bundled). */
static std::unordered_set<const PyCodeObject *> *counted_codes = nullptr;

/** For good: the counting can't be exact, so every hot path asks (2.0.0's cost, never an unconfined set). */
void confine_ask_always()
{
  BLI_fileops_confine_always.store(true, std::memory_order_relaxed);
}

static void codes_add()
{
  BLI_fileops_confine_codes.fetch_add(1, std::memory_order_relaxed);
}

/** Never below zero: a give-back with nothing to give back is an accounting error, so every path asks for good. */
static void codes_give_back()
{
  if (BLI_fileops_confine_codes.fetch_sub(1, std::memory_order_relaxed) <= 0) {
    BLI_fileops_confine_codes.fetch_add(1, std::memory_order_relaxed);
    confine_ask_always();
  }
}

/** Set for good when a code object that is agent code could not be added to `counted_codes` (an allocation
 * failure): from then on `agent_code` takes every code object not from a trusted file for agent code, so what was
 * missed is still confined (BREAKIT break-it-confine-depth-5dc512c07e1 SHOULD-1). */
static std::atomic<bool> identity_incomplete{false};

std::atomic<int> hook_event_work{0};
constinit thread_local CountedFlag installed_bytes_verified;

CountedFlag &CountedFlag::operator=(const bool value)
{
  if (value != value_) {
    value_ = value;
    hook_event_work.fetch_add(value ? 1 : -1, std::memory_order_relaxed);
  }
  return *this;
}

/** Count `code` once, by identity (GIL). False only when it could not be added (then every path asks, and identity
 * is incomplete for good). */
static bool code_count(const PyCodeObject *code)
{
  try {
    if (counted_codes == nullptr) {
      counted_codes = new std::unordered_set<const PyCodeObject *>();
    }
    if (counted_codes->insert(code).second) {
      codes_add();
    }
    return true;
  }
  catch (const std::bad_alloc &) {
    identity_incomplete.store(true);
    confine_ask_always();
    return false;
  }
}

/** Give back `code`'s count if it was counted (GIL). */
static void code_uncount(const PyCodeObject *code)
{
  if (counted_codes != nullptr && counted_codes->erase(code) != 0) {
    codes_give_back();
  }
}

static bool named_agent(const PyCodeObject *code)
{
  return name_is(code->co_filename, MARK) || name_is(code->co_filename, DRIVER);
}

/** Visit `code` and every code object nested in its constants, however deep (a finite, acyclic graph), each once:
 * constants that are code, and code inside tuple and frozenset constants (marshal can put it there; BREAKIT
 * break-it-confine-depth-5dc512c07e1 MUST-A (b)). False when the walk could not finish (identity incomplete). */
template<typename Fn> static bool walk_code_tree(PyObject *code, const Fn &visit)
{
  if (code == nullptr || !PyCode_Check(code)) {
    return true;
  }
  try {
    std::vector<PyObject *> stack{code};
    std::unordered_set<const PyObject *> seen;
    while (!stack.empty()) {
      PyObject *item = stack.back();
      stack.pop_back();
      if (!seen.insert(item).second) {
        continue;
      }
      if (PyCode_Check(item)) {
        if (!visit((PyCodeObject *)item)) {
          return false;
        }
        item = ((PyCodeObject *)item)->co_consts;
      }
      if (item != nullptr && PyTuple_Check(item)) {
        for (Py_ssize_t i = 0; i < PyTuple_GET_SIZE(item); i++) {
          PyObject *constant = PyTuple_GET_ITEM(item, i);
          if (PyCode_Check(constant) || PyTuple_Check(constant) || PyFrozenSet_Check(constant)) {
            stack.push_back(constant);
          }
        }
      }
      else if (item != nullptr && PyFrozenSet_Check(item)) {
        /* Iterating a frozenset runs no Python code. Its members stay alive while the constant does, which the
         * code object being walked holds. */
        PyObject *iterator = PyObject_GetIter(item);
        if (iterator == nullptr) {
          PyErr_Clear();
          identity_incomplete.store(true);
          confine_ask_always();
          return false;
        }
        while (PyObject *member = PyIter_Next(iterator)) {
          if (PyCode_Check(member) || PyTuple_Check(member) || PyFrozenSet_Check(member)) {
            stack.push_back(member);
          }
          Py_DECREF(member);
        }
        Py_DECREF(iterator);
        PyErr_Clear();
      }
    }
    return true;
  }
  catch (const std::bad_alloc &) {
    identity_incomplete.store(true);
    confine_ask_always(); /* Not walked to the end: every path asks, and the caller refuses. */
    return false;
  }
}

bool count_agent_code_tree(PyObject *code)
{
  if (code != nullptr && PyCode_Check(code) && named_agent((PyCodeObject *)code)) {
    /* Agent code by name: its whole tree is agent code, whatever names its constants carry (MUST-A). */
    return walk_code_tree(code, [](PyCodeObject *item) { return code_count(item); });
  }
  return walk_code_tree(code, [](PyCodeObject *item) { return !named_agent(item) || code_count(item); });
}

bool name_is(PyObject *name, const char *text)
{
  return name != nullptr && PyUnicode_Check(name) && PyUnicode_CompareWithASCIIString(name, text) == 0;
}

bool agent_code(PyCodeObject *code)
{
  PyObject *name = code->co_filename;
  if (name_is(name, MARK) || name_is(name, DRIVER)) {
    return true;
  }
  if (tainted_names != nullptr && name != nullptr && PySet_Contains(tainted_names, name) == 1) {
    return true;
  }
  /* No lookup here can fail or set an exception: this runs inside the hook and from C callers that may hold one. */
  if (counted_codes != nullptr && counted_codes->count(code) != 0) {
    return true;
  }
  return identity_incomplete.load(std::memory_order_relaxed) && !trusted_name(name);
}

bool taint(PyObject *code)
{
  const int chat = code_run_chat();
  const bool whole = walk_code_tree(code, [chat](PyCodeObject *item) {
    if (code_chat_of(item) == 0) {
      code_chat_set(item, chat); /* Code a chat's code compiled or ran is that chat's. */
    }
    return code_count(item);
  });
  verdicts_forget();
  return whole;
}

void code_chats_record(PyObject *code, const int chat)
{
  walk_code_tree(code, [chat](PyCodeObject *item) {
    code_chat_set(item, chat);
    return true;
  });
}

bool agent_name(PyObject *name)
{
  return name != nullptr && PyUnicode_Check(name) &&
         (name_is(name, MARK) || name_is(name, DRIVER) ||
          (tainted_names != nullptr && PySet_Contains(tainted_names, name) == 1));
}

void taint_name(PyObject *name)
{
  if (tainted_names != nullptr && name != nullptr && PyUnicode_Check(name)) {
    /* Before the name is agent code: code made under it earlier can't be counted, so every path asks for good. */
    confine_ask_always();
    PySet_Add(tainted_names, name);
    PyErr_Clear();
    verdicts_forget();
  }
}

bool frames_confined()
{
  PyThreadState *state = PyThreadState_Get();
  PyFrameObject *frame = PyThreadState_GetFrame(state); /* New reference, or null. */
  while (frame != nullptr) {
    PyCodeObject *code = PyFrame_GetCode(frame);
    const bool hit = agent_code(code);
    Py_DECREF(code);
    if (hit) {
      Py_DECREF(frame);
      return true;
    }
    PyFrameObject *back = PyFrame_GetBack(frame);
    Py_DECREF(frame);
    frame = back;
  }
  return false;
}

/** The one test of "a script is running here" every gate uses (doc/angelo/script_confinement.rst, "Regions"): this
 * thread is in a region (or ran a script outside one), or, with the GIL, agent code is on its stack (a generator or
 * callback the script left, resumed later). Safe without the GIL (a job's thread, a C caller): then only the depth
 * answers. The region's own machinery (the journal, the allocation record) keeps to regions, where it can be undone. */
/** A confined thread inside a call it made that runs without the GIL (an operator): still confined there. */
static constinit thread_local ConfineState<int> held;

bool confined_now()
{
  if (!BLI_fileops_confine_possible()) {
    return false; /* No thread holds a state below, no agent code exists for the stack test, nothing asks always. */
  }
  if (depth > 0 || pending || held > 0) {
    return true;
  }
  if (!armed.load(std::memory_order_relaxed)) {
    return false;
  }
  /* (`PyGILState_Check` says yes during finalization whatever the thread holds: check the thread's state.) */
  const bool python_here = Py_IsInitialized() && !Py_IsFinalizing() && PyThreadState_GetUnchecked() != nullptr &&
                           PyGILState_Check();
  return python_here && frames_confined();
}

/* -------------------------------------------------------------------- */
/** \name Module methods
 * \{ */

bool refuse_if_confined(const char *what)
{
  if (confined_now()) {
    refuse(GUARD, what);
    return true;
  }
  return false;
}

}  // namespace blender::angelo_guard

namespace blender {

using namespace angelo_guard;

/** Whether `code`, being made now, is the agent's by birth: a confined thread made it (compiling, unmarshalling,
 * `code.replace`, each nested constant as it is made), whatever its name (BREAKIT break-it-confine-depth-5dc512c07e1
 * MUST-A: marshal can give a nested constant any name, a tuple can hide it from a walk, and code can be made from
 * bytes under `<string>`). The exceptions are decided by the bytes, never by the importing objects (a script can
 * build a loader, a spec and the frames around them; BREAKIT break-it-confine-fixes-b31e34840ca MUST-1): code
 * unmarshalled or compiled from an installed file's own content, as provenance just proved
 * (`installed_bytes_verified`), and code a fresh installed module's body generates as it loads. So the standard
 * library's own code stays its own. Saves and restores any exception the caller holds; never re-entered. */
static bool born_confined(PyCodeObject * /*code*/)
{
  static thread_local bool judging = false;
  if (judging || !armed.load(std::memory_order_relaxed) || !BLI_fileops_confine_possible()) {
    return false;
  }
  judging = true;
  PyObject *held = PyErr_GetRaisedException();
  bool born = confined_now();
  /* An installed file's own bytes, proved by provenance for this one call; a frozen module's bytes, compiled into the
   * binary, while Angelo's frozen-loader wrapper runs (`loading_frozen`); or code a fresh installed module's own body
   * generates as it loads (`namedtuple`'s and `@dataclass`'s methods: installed_import_globals, journal.cc). */
  if (born && (installed_bytes_verified || loading_frozen > 0 || installed_import_globals() != nullptr)) {
    born = false;
  }
  PyErr_Clear();
  PyErr_SetRaisedException(held);
  judging = false;
  return born;
}

/** Counts agent code as it is made, by name or by birth, and gives back each counted one as it is freed (above
 * `counted_codes`): the name is read only on CREATE; DESTROY asks the set. Called with the GIL. Never raises. */
static int agent_code_watch(PyCodeEvent event, PyCodeObject *code)
{
  if (event == PY_CODE_EVENT_CREATE) {
    if (named_agent(code) || born_confined(code)) {
      code_count(code);
      code_chat_set(code, code_run_chat()); /* Made by a chat's own code: that chat's; else no chat's. */
    }
  }
  else {
    /* Every freed code drops its chat, counted or not: a stale record must never pass to a new code object at the
     * same address (the review of 84b94a1a65c, NIT-2). */
    code_chat_forget(code);
    if (counted_codes != nullptr && !counted_codes->empty()) {
      code_uncount(code);
    }
  }
  return 0;
}

/** Watch code objects from before any agent code can exist (this runs as `_bpy` is made, before any add-on), once
 * per interpreter: the interpreter's own dict carries the mark, so a runtime started again (whose ids start again)
 * gets its watcher too. Code counted under an earlier interpreter is given back. Without a watcher every path asks
 * for good, as in 2.0.0. */
static bool agent_code_watch_install()
{
  PyObject *state = PyInterpreterState_GetDict(PyInterpreterState_Get()); /* Borrowed. */
  if (state != nullptr && PyDict_GetItemString(state, "_angelo_code_watch") != nullptr) {
    return false;
  }
  if (counted_codes != nullptr) {
    for (size_t i = counted_codes->size(); i > 0; i--) {
      codes_give_back();
    }
    counted_codes->clear();
  }
  if (state == nullptr || PyCode_AddWatcher(agent_code_watch) < 0 ||
      PyDict_SetItemString(state, "_angelo_code_watch", Py_True) != 0)
  {
    PyErr_Clear();
    confine_ask_always();
  }
  return true;
}

void initialize_agent_code_tracking()
{
  /* A restarted interpreter gets its own tainted-name set. The earlier set belongs to the
   * interpreter that owned it and is never freed from the new one. */
  if (agent_code_watch_install() || tainted_names == nullptr) {
    tainted_names = PySet_New(nullptr);
  }
}

bool BPY_angelo_guard_confined()
{
  return confined_now();
}

bool BPY_angelo_guard_hold()
{
  if (!confined_now()) {
    return false;
  }
  const int chat = run_chat();
  chat_holds_push(chat != 0 && !frames_belong(chat)); /* Read now, with the GIL: not inside the call. */
  held++;
  return true;
}

void BPY_angelo_guard_release()
{
  held--;
  chat_holds_pop();
}

void BPY_angelo_guard_arm()
{
  /* Code that runs from file data (a driver's Python) is the confinement's from its first run: a file opened before
   * any script ran is covered too. The driver's code is `<bpy driver>` (DRIVER), so the watcher counts it while it
   * exists; arming adds nothing to the count. */
  armed.store(true);
}

bool BPY_angelo_guard_thread_confined()
{
  return confined_now();
}

/* What a confined thread hands a job's thread (`WM_jobs_start`): 0 when not confined, else 1 + 2 x the chat its
 * region runs for (`run_chat`), so the job's writes reach that chat's own folder and no other. */
int BPY_angelo_guard_thread_depth()
{
  return confined_now() ? 1 + 2 * code_run_chat() : 0;
}

void BPY_angelo_guard_thread_enter(int added)
{
  if (added > 0) {
    depth += 1;
    run_chat_enter(added >> 1);
  }
}

void BPY_angelo_guard_thread_leave(int added)
{
  if (added > 0) {
    run_chat_leave();
    depth -= 1;
  }
}

PyObject *BPY_angelo_guard_defer_if_confined(PyObject *function)
{
  if (confined_now()) {
    return defer(function);
  }
  Py_INCREF(function);
  return function;
}

PyObject *BPY_angelo_guard_deferred_function(PyObject *value)
{
  return value != nullptr ? deferred_function(value) : nullptr;
}


}  // namespace blender
