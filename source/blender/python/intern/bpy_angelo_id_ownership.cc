/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup pythonintern
 *
 * The runner's span of new IDs and who made them (BKE_angelo_id_ownership.hh), on the main thread only. The span is
 * owned: `begin` returns its token and `read`/`end` need it, so other code can neither close it nor read it as
 * empty; agent code (a confined thread) reaches none of the three (AUD-PB-01 round 2, S1).
 */

#include <utility>

#include <Python.h>

#include "BLI_threads.hh"

#include "BLI_set.hh"

#include "BKE_angelo_id_ownership.hh"
#include "BKE_global.hh"
#include "BKE_main.hh"

#include "bpy_angelo_guard_confine.hh"
#include "bpy_rna.hh"

#include "bpy_angelo_id_ownership.hh"

/** Main thread and not agent code; else a Python error is set. */
static bool id_ownership_caller_ok(const char *what)
{
  if (!blender::BLI_thread_is_main()) {
    PyErr_Format(PyExc_RuntimeError, "%s must be called on the main thread", what);
    return false;
  }
  if (blender::BPY_angelo_guard_confined()) {
    blender::BPY_angelo_guard_raise("The ownership span is not available to agent scripts", what);
    return false;
  }
  return true;
}

/** The span is owned by the object #BPY_angelo_id_ownership_begin returns: a capsule holding its token, whose
 * destructor closes the span if it is still open, so a span whose owner is lost (an exception before the runner's
 * `try`, a caller that never ends it) cannot hold the document for the rest of the session (r6 S4). */
static const char *const span_capsule_name = "angelo_id_ownership_span";

static void span_capsule_destroy(PyObject *capsule)
{
  uint64_t *held = static_cast<uint64_t *>(PyCapsule_GetPointer(capsule, span_capsule_name));
  if (held == nullptr) {
    PyErr_Clear();
    return;
  }
  if (blender::BLI_thread_is_main()) {
    blender::bke::angelo::id_ownership_end(*held); /* False when already closed: nothing to do. */
  }
  else {
    blender::bke::angelo::id_ownership_abandon(*held); /* The main thread ends it (its span is thread-local). */
  }
  delete held;
}

/** The token argument: the span's capsule, else a Python error is set. */
static bool id_ownership_token(PyObject *arg, uint64_t *r_token)
{
  if (!PyCapsule_IsValid(arg, span_capsule_name)) {
    PyErr_SetString(PyExc_TypeError, "the span's owner (from _angelo_id_ownership_begin) is required");
    return false;
  }
  *r_token = *static_cast<uint64_t *>(PyCapsule_GetPointer(arg, span_capsule_name));
  return true;
}

const char BPY_angelo_id_ownership_begin_doc[] =
    ".. function:: _angelo_id_ownership_begin()\n"
    "\n"
    "   Open the span on the main thread, bound to the current document (``bpy.data``): every ID that gets a session\n"
    "   uid is recorded once, as the span's own or as a callback's, and every ID that leaves the document.\n"
    "   Returns the span's owner (pass it to ``read`` and ``end``; dropping it closes the span), or None when a span\n"
    "   is already open. Refused to agent scripts and off the main thread.\n";
_object *BPY_angelo_id_ownership_begin(_object * /*self*/, _object * /*ignored*/)
{
  if (!id_ownership_caller_ok("_bpy._angelo_id_ownership_begin")) {
    return nullptr;
  }
  using namespace blender; /* G (5.3 namespaces it). */
  /* The owner first, so a span is never opened without one. */
  uint64_t *held = new uint64_t(0);
  PyObject *owner = PyCapsule_New(held, span_capsule_name, span_capsule_destroy);
  if (owner == nullptr) {
    delete held;
    return nullptr;
  }
  *held = bke::angelo::id_ownership_begin(G_MAIN);
  if (*held == 0) {
    Py_DECREF(owner); /* Its destructor ends nothing: token 0 is never a span's. */
    Py_RETURN_NONE;   /* A span is open already. */
  }
  return owner;
}

static void append_or_fail(PyObject *list, PyObject *item, bool &ok)
{
  if (item == nullptr || PyList_Append(list, item) != 0) {
    ok = false;
  }
  Py_XDECREF(item);
}

const char BPY_angelo_id_ownership_read_doc[] =
    ".. function:: _angelo_id_ownership_read(token, probe=None)\n"
    "\n"
    "   ``(made, called_back, freed)``: the IDs in Main now that were made in the span, by its own code (local ones)\n"
    "   and by its callbacks (with any the span's own code made linked or as an override), as ID objects found in\n"
    "   one pass over Main; and the session uids of the IDs that existed before the\n"
    "   span, left the document during it and are not back. None unless the span with ``token`` is open here;\n"
    "   ``RuntimeError`` (``ANGELO_DOCUMENT_REPLACED``) when the document was cleared or replaced since, or\n"
    "   (``ANGELO_JOURNAL_CHANGED``) when an ID left it or was made in it while the wrappers were being made, the\n"
    "   last one included.\n"
    "   ``probe`` (tests only) is called after each wrapper is made, as Python a wrapper runs could be.\n";
_object *BPY_angelo_id_ownership_read(_object * /*self*/, _object *args)
{
  using namespace blender; /* Main, ID, G and the Main iteration macros (5.3 namespaces them). */
  using bke::angelo::IDOwnership;
  PyObject *arg = nullptr, *probe = Py_None;
  if (!PyArg_ParseTuple(args, "O|O:_angelo_id_ownership_read", &arg, &probe)) {
    return nullptr;
  }
  uint64_t token;
  if (!id_ownership_caller_ok("_bpy._angelo_id_ownership_read") || !id_ownership_token(arg, &token)) {
    return nullptr;
  }
  Vector<uint32_t> departed;
  if (!bke::angelo::id_ownership_read_departed(token, departed)) {
    Py_RETURN_NONE;
  }
  if (!bke::angelo::id_ownership_document_ok(token, G_MAIN)) {
    PyErr_SetString(PyExc_RuntimeError,
                    "ANGELO_DOCUMENT_REPLACED: the document the span was opened on was cleared or replaced");
    return nullptr;
  }
  /* First a native-only pass over Main (no Python can run while the list is walked), then the wrappers, each made
   * only while the document and the journal are as the pass saw them: making a wrapper can run Python. */
  Set<uint32_t> gone(departed.as_span()); /* Departed and not back in Main (removed as found below). */
  Vector<std::pair<ID *, bool>> found;    /* (ID, made by the span's own code) */
  if (bke::angelo::id_ownership_main_touched(token)) {
    Main *bmain = G_MAIN;
    ID *id;
    FOREACH_MAIN_ID_BEGIN (bmain, id) {
      gone.remove(id->session_uid);
      const IDOwnership owner = bke::angelo::id_ownership_lookup(token, id->session_uid);
      if (owner == IDOwnership::Own || owner == IDOwnership::Callback) {
        /* One the run made that is linked or an override is the document's like a callback's (never the stage's). */
        const bool local = !ID_IS_LINKED(id) && !ID_IS_OVERRIDE_LIBRARY(id);
        found.append({id, owner == IDOwnership::Own && local});
      }
    }
    FOREACH_MAIN_ID_END;
  }
  /* Every departure (the same ID leaving twice included, never a set's size) and every ID made in the document. */
  uint64_t events = 0;
  bke::angelo::id_ownership_journal_events(token, events);
  PyObject *made_ids = PyList_New(0);
  PyObject *called_ids = PyList_New(0);
  PyObject *freed_uids = PyList_New(0);
  bool ok = made_ids != nullptr && called_ids != nullptr && freed_uids != nullptr;
  /* Unchanged since the walk: the same document, no ID left or made since (every event counted). */
  auto unchanged = [&]() {
    uint64_t events_now = 0;
    bke::angelo::id_ownership_journal_events(token, events_now);
    return bke::angelo::id_ownership_document_ok(token, G_MAIN) && events_now == events;
  };
  bool changed = false;
  for (const std::pair<ID *, bool> &item : found) {
    if (!unchanged()) {
      changed = true; /* An ID left the document (maybe this one, its pointer gone) or one was made: stale. */
      break;
    }
    if (ok) {
      append_or_fail(item.second ? made_ids : called_ids, pyrna_id_CreatePyObject(item.first), ok);
    }
    if (ok && probe != Py_None) { /* Tests only: Python run between wrappers, as a wrapper's own Python could. */
      PyObject *result = PyObject_CallNoArgs(probe);
      ok = result != nullptr;
      Py_XDECREF(result);
    }
  }
  if (ok && !changed && !unchanged()) {
    changed = true; /* The last wrapper's Python changed the document: what was read is stale. */
  }
  for (const uint32_t uid : gone) {
    const IDOwnership owner = bke::angelo::id_ownership_lookup(token, uid);
    /* Made and freed inside the span is no pre-existing ID's loss. */
    if (ok && owner != IDOwnership::Own && owner != IDOwnership::Callback) {
      append_or_fail(freed_uids, PyLong_FromUnsignedLong(uid), ok);
    }
  }
  if (!ok || changed) {
    Py_XDECREF(made_ids);
    Py_XDECREF(called_ids);
    Py_XDECREF(freed_uids);
    if (changed && !PyErr_Occurred()) {
      PyErr_SetString(PyExc_RuntimeError,
                      "ANGELO_JOURNAL_CHANGED: the document's data-blocks changed while the span was being read");
    }
    else if (!PyErr_Occurred()) {
      PyErr_NoMemory();
    }
    return nullptr;
  }
  return Py_BuildValue("(NNN)", made_ids, called_ids, freed_uids);
}

const char BPY_angelo_id_ownership_end_doc[] =
    ".. function:: _angelo_id_ownership_end(token)\n"
    "\n"
    "   Close the span with ``token`` on the main thread. False unless that span was open.\n";
_object *BPY_angelo_id_ownership_end(_object * /*self*/, _object *arg)
{
  uint64_t token;
  if (!id_ownership_caller_ok("_bpy._angelo_id_ownership_end") || !id_ownership_token(arg, &token)) {
    return nullptr;
  }
  return PyBool_FromLong(blender::bke::angelo::id_ownership_end(token));
}

const char BPY_angelo_id_ownership_sizes_doc[] =
    ".. function:: _angelo_id_ownership_sizes(token)\n"
    "\n"
    "   ``(recorded, departed)``: how many uids the open span recorded and how many departures, for measurement.\n"
    "   None unless the span with ``token`` is open here.\n";
_object *BPY_angelo_id_ownership_sizes(_object * /*self*/, _object *arg)
{
  uint64_t token;
  if (!id_ownership_caller_ok("_bpy._angelo_id_ownership_sizes") || !id_ownership_token(arg, &token)) {
    return nullptr;
  }
  int64_t recorded = 0, departed = 0;
  if (!blender::bke::angelo::id_ownership_sizes(token, recorded, departed)) {
    Py_RETURN_NONE;
  }
  return Py_BuildValue("(LL)", static_cast<long long>(recorded), static_cast<long long>(departed));
}
