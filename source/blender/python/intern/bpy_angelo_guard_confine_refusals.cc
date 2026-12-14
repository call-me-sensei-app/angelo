/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file Refusals shown to the script and the person's network-share notices. */

#include <Python.h>

#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <mutex>
#include <string>
#include <vector>

#include "bpy_angelo_guard_confine_intern.hh"
#include "bpy_angelo_guard_confine_paths.hh"
#include "bpy_angelo_guard_confine_write_roots.hh"

namespace blender::angelo_guard {

/** Shares refused to scripts, for the person (the UI asks `network_shares_refused()`; never a script), and a line on
 * the console. Each refusal takes the next serial, repeats included, so a UI that remembers the highest serial it
 * showed tells the person once per refusal; a share is listed once, with its latest serial. Kept to the last 16. */
struct RefusedShare {
  uint64_t serial;
  std::string share;
};
static std::mutex refused_shares_lock;
static std::vector<RefusedShare> refused_shares;
static uint64_t refused_shares_serial = 0;

void person_network_share_refused(const std::string &share)
{
  {
    std::lock_guard guard(refused_shares_lock);
    for (auto known = refused_shares.begin(); known != refused_shares.end(); ++known) {
      if (known->share == share) {
        refused_shares.erase(known); /* Moved to the end with its new serial: the latest last. */
        break;
      }
    }
    refused_shares.push_back({++refused_shares_serial, share});
    if (refused_shares.size() > 16) {
      refused_shares.erase(refused_shares.begin());
    }
  }
  std::fprintf(stderr,
               "Angelo: an agent script was refused the network share %s.\n",
               share.c_str());
}

/** Whether Python code is running on this thread now (a frame on its stack): an open an agent tool, an add-on or any
 * Python asked for, whatever context it passed. The person's own (an event's operator, the file browser, drag and
 * drop, Recent Files, the command line) runs with none. */
bool python_on_stack()
{
  if (!Py_IsInitialized() || !PyGILState_Check()) {
    return false; /* No GIL on this thread: no Python running here (startup's own load runs so). */
  }
  PyThreadState *state = PyThreadState_GetUnchecked();
  PyFrameObject *frame = state ? PyThreadState_GetFrame(state) : nullptr;
  Py_XDECREF(frame);
  return frame != nullptr;
}

PyObject *guard_network_shares_refused(PyObject * /*self*/, PyObject * /*args*/)
{
  if (refuse_if_confined("network_shares_refused")) {
    return nullptr;
  }
  std::lock_guard guard(refused_shares_lock);
  PyObject *list = PyList_New(Py_ssize_t(refused_shares.size()));
  for (size_t i = 0; list != nullptr && i < refused_shares.size(); i++) {
    PyObject *pair = Py_BuildValue("(Ks)", (unsigned long long)refused_shares[i].serial,
                                   refused_shares[i].share.c_str());
    if (pair == nullptr) {
      Py_DECREF(list);
      return nullptr;
    }
    PyList_SET_ITEM(list, Py_ssize_t(i), pair);
  }
  return list;
}

int refuse(const char *reason, const char *what)
{
  /* The share a refused path reaches (re-read MUST-B): told to the PERSON only, never in the text the agent reads,
   * which could otherwise ask the person to connect a share a script chose (head-10/11 re-read SHOULD). */
  const bool network = reason == NETWORK || (reason != nullptr && std::strcmp(reason, NETWORK) == 0);
  const std::string share = network ? network_refusal_share(what) : network_refusal_share(nullptr);
  if (!share.empty()) {
    person_network_share_refused(share); /* The agent reads NETWORK, as for any network refusal. */
  }
  if (network) {
    /* A network refusal names nothing, from every caller: no path, URL, share, host, pipe or entry point, in the
     * message or in `what`, since a script reads both and the agent reads what it reads. The script knows what it
     * asked for; a share goes to the person only, above (doc/angelo/script_confinement.rst, "The network"; the
     * Windows share-notice proof read the share in the agent's text when `what` was echoed). */
    what = nullptr;
  }
  if (reason == OUTSIDE || (reason != nullptr && std::strcmp(reason, OUTSIDE) == 0)) {
    what = nullptr; /* Only the person can read the recorded folder. */
  }
  if (reason == POLICY || (reason != nullptr && std::strcmp(reason, POLICY) == 0)) {
    what = nullptr; /* Never leak a resolved denied host path through a symlink probe. */
  }
  const bool unreadable = judged_unreadable && reason == PRIVATE;
  judged_unreadable = false;
  if (unreadable) {
    /* Not a private folder: a link on the way Angelo can't read, or one whose target it won't follow (a device, a
     * `..` after a name). Refused, failing closed, and said as such (re-read NIT). */
    reason = "An agent script can't use this path: a link on the way leads somewhere Angelo can't tell (a link it can't "
             "read, or a target it won't follow), so it is refused. Use the folder's own path, on a local drive, "
             "instead.";
  }
  if (judged_unrecorded) {
    /* The path rules refused it only because Angelo can't record the change (its record file in the user config
     * folder can't be read or written): fail closed, and say so. */
    judged_unrecorded = false;
    reason = "Angelo can't record what scripts change right now (its record in the user config folder can't be "
             "read or written), so a script can't write files until that is fixed.";
  }
  /* "reason (what)", as the agent reads it, with `reason` and `what` on the exception for Angelo's own code. */
  PyObject *message = (what && what[0]) ? PyUnicode_FromFormat("%s (%s)", reason, what) :
                                          PyUnicode_FromString(reason);
  PyObject *error = message ? PyObject_CallOneArg(script_confined_type, message) : nullptr;
  Py_XDECREF(message);
  if (error == nullptr) {
    return -1; /* Whatever failed is the exception now: the action is refused either way. */
  }
  PyObject *reason_text = PyUnicode_FromString(reason);
  PyObject *what_text = PyUnicode_FromString(what ? what : "");
  if (reason_text && what_text) {
    PyObject_SetAttrString(error, "reason", reason_text);
    PyObject_SetAttrString(error, "what", what_text);
  }
  Py_XDECREF(reason_text);
  Py_XDECREF(what_text);
  PyErr_SetRaisedException(error); /* Steals. */
  return -1;
}

}  // namespace blender::angelo_guard
