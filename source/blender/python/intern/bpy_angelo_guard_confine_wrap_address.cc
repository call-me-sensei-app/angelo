/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * Windows' address and wait arguments (doc/angelo/script_confinement.rst, "Native code"): `_winapi.UnmapViewOfFile`
 * and `VirtualQuerySize` take a mapped view's address, `_overlapped.UnregisterWait` and `UnregisterWaitEx` a thread
 * pool wait. A confined thread passes only one a maker handed to confined code (`MapViewOfFile`,
 * `RegisterWaitWithQueue`) and not ended since (unmapped, unregistered); any other is refused. Python's own
 * `multiprocessing.shared_memory` maps, measures and unmaps its own views this way and keeps working. Outside a script
 * nothing changes, except that a view or wait handed to confined code is not used while a confined call uses it:
 * a confined call uses a number alone, calls outside scripts may overlap one another. A thread's ownership ends with
 * its outermost region, at once; reservations of calls still in flight last until they return. Elsewhere these modules don't exist and nothing is installed.
 */

#include <Python.h>

#include <cstdint>
#include <cstring>
#include <atomic>
#include <iterator>
#include <map>
#include <mutex>
#include <utility>
#include <string>

#include "bpy_angelo_guard_confine_defs.hh"
#include "bpy_angelo_guard_confine_intern.hh"
#include "bpy_angelo_guard_confine_pipeline.hh"

namespace blender::angelo_guard {

namespace {

enum Role { MAKES_ADDRESS, TAKES_ADDRESS, ENDS_ADDRESS, MAKES_WAIT, ENDS_WAIT };

struct AddressEntry {
  const char *module;
  const char *name;
  Role role;
  const PyMethodDef *def; /* Set when gated. */
};

AddressEntry address_entries[] = {
    {"_winapi", "MapViewOfFile", MAKES_ADDRESS, nullptr},
    {"_winapi", "VirtualQuerySize", TAKES_ADDRESS, nullptr},
    {"_winapi", "UnmapViewOfFile", ENDS_ADDRESS, nullptr},
    {"_overlapped", "RegisterWaitWithQueue", MAKES_WAIT, nullptr},
    {"_overlapped", "UnregisterWait", ENDS_WAIT, nullptr},
    {"_overlapped", "UnregisterWaitEx", ENDS_WAIT, nullptr},
};

/** A view or wait handed to confined code: the outermost region on the thread that was handed it (a later region,
 * another thread's, or a step left for later is not its owner) and its generation (a number reused after it ended is
 * a new one). Ownership ends at once when it is ended or its region ends. */
struct Owner {
  uint64_t region;
  uint64_t generation;
};

/** The calls using a number now, kept by number until they return, across ownership and regions: a confined call
 * uses a number alone (no other call, confined or not, is in flight on it); calls outside scripts may overlap one
 * another, never a confined one. */
struct InFlight {
  bool confined = false;
  int unconfined = 0;
};

struct Numbers {
  std::map<uintptr_t, Owner> owners;
  std::map<uintptr_t, InFlight> in_flight;
};

std::mutex numbers_lock;
Numbers views; /* Addresses `MapViewOfFile` returned to confined code, still mapped. */
Numbers waits; /* Waits `RegisterWaitWithQueue` returned to confined code, still registered. */
uint64_t generations = 0; /* Under `numbers_lock`. */
std::atomic<uint64_t> regions_seen{0};
thread_local uint64_t this_region = 0; /* The outermost region running on this thread, or 0 (`address_region_*`). */

constexpr long ERROR_IO_PENDING_CODE = 997;

const AddressEntry *entry_of(const PyMethodDef *def)
{
  for (const AddressEntry &entry : address_entries) {
    if (entry.def == def) {
      return &entry;
    }
  }
  return nullptr;
}

Numbers &numbers_for(const AddressEntry &entry)
{
  return (entry.role == MAKES_WAIT || entry.role == ENDS_WAIT) ? waits : views;
}

bool number_of(PyObject *value, uintptr_t *r_number)
{
  if (value == nullptr || !PyLong_Check(value)) {
    return false;
  }
  *r_number = uintptr_t(PyLong_AsVoidPtr(value));
  if (PyErr_Occurred()) {
    PyErr_Clear();
    return false;
  }
  return true;
}

/** Whether the exception being raised is the thread pool's "teardown accepted, finishing later" (`ERROR_IO_PENDING`,
 * as Python's own asyncio reads `UnregisterWait`): the wait is ending, no one's to use again. Leaves it raised. */
bool teardown_pending_raised()
{
  if (PyErr_Occurred() == nullptr || !PyErr_ExceptionMatches(PyExc_OSError)) {
    return false;
  }
  PyObject *raised = PyErr_GetRaisedException();
  PyObject *code = PyObject_GetAttrString(raised, "winerror");
  const long value = (code != nullptr && PyLong_Check(code)) ? PyLong_AsLong(code) : 0;
  Py_XDECREF(code);
  PyErr_Clear();
  PyErr_SetRaisedException(raised);
  return value == ERROR_IO_PENDING_CODE;
}

/** A call that takes a view or a wait. Confined: only one handed to this region, with no call in flight on it.
 * Unconfined: any, but not while a confined call uses it. Every number a call is let through with is reserved in
 * that call's own token until it returns (one handed to confined code later finds it in flight). Python errors are
 * made after the lock is let go. */
int address_before(const PyMethodDef *def, PyObject *first, DefToken *token)
{
  const AddressEntry *entry = entry_of(def);
  if (entry == nullptr || entry->role == MAKES_ADDRESS || entry->role == MAKES_WAIT) {
    return 0;
  }
  const bool confined = confined_now();
  const std::string what = std::string(entry->module) + "." + entry->name;
  Numbers &numbers = numbers_for(*entry);
  uintptr_t given = 0;
  if (!number_of(first, &given)) {
    if (!confined) {
      return 0; /* Not a number: the function's own error. */
    }
    return refuse(NATIVE, (what + ": an address this script was not given").c_str());
  }
  enum { LET_THROUGH, NOT_GIVEN, IN_USE } verdict = LET_THROUGH;
  {
    std::lock_guard<std::mutex> hold(numbers_lock);
    const auto owner = numbers.owners.find(given);
    const auto flight = numbers.in_flight.find(given);
    const bool busy = flight != numbers.in_flight.end() &&
                      (flight->second.confined || flight->second.unconfined > 0);
    if (confined) {
      const bool own = owner != numbers.owners.end() && owner->second.region == this_region && this_region != 0;
      verdict = (!own || busy) ? NOT_GIVEN : LET_THROUGH;
    }
    else if (flight != numbers.in_flight.end() && flight->second.confined) {
      verdict = IN_USE;
    }
    if (verdict == LET_THROUGH) {
      InFlight &mine = numbers.in_flight[given];
      if (confined) {
        mine.confined = true;
      }
      else {
        mine.unconfined++;
      }
      *token = DefToken{true,
                        given,
                        owner != numbers.owners.end() ? owner->second.generation : uint64_t(0),
                        confined};
    }
  }
  if (verdict == NOT_GIVEN) {
    return refuse(NATIVE, (what + ": an address this script was not given").c_str());
  }
  if (verdict == IN_USE) {
    PyErr_SetString(PyExc_RuntimeError, (what + ": in use by a running agent script").c_str());
    return -1;
  }
  return 0;
}

/** After the call: a view or wait made for confined code is its region's; one ended (or whose teardown the thread
 * pool accepted to finish later) is no one's, whoever ended it, if it is still the one the call began with. The
 * call's own reservation is released whatever happened. */
void address_after(const PyMethodDef *def, PyObject * /*first*/, PyObject *result, const DefToken *token)
{
  const AddressEntry *entry = entry_of(def);
  if (entry == nullptr) {
    return;
  }
  Numbers &numbers = numbers_for(*entry);
  if (entry->role == MAKES_ADDRESS || entry->role == MAKES_WAIT) {
    uintptr_t made = 0;
    if (result != nullptr && confined_now() && this_region != 0 && number_of(result, &made) && made != 0) {
      std::lock_guard<std::mutex> hold(numbers_lock);
      numbers.owners[made] = Owner{this_region, ++generations};
    }
    return;
  }
  if (token == nullptr || !token->held) {
    return;
  }
  const bool ended = entry->role != TAKES_ADDRESS &&
                     (result != nullptr || (entry->role == ENDS_WAIT && teardown_pending_raised()));
  std::lock_guard<std::mutex> hold(numbers_lock);
  const auto flight = numbers.in_flight.find(token->number);
  if (flight != numbers.in_flight.end()) {
    if (token->confined) {
      flight->second.confined = false;
    }
    else {
      flight->second.unconfined--;
    }
    if (!flight->second.confined && flight->second.unconfined <= 0) {
      numbers.in_flight.erase(flight);
    }
  }
  const auto owner = numbers.owners.find(token->number);
  if (ended && owner != numbers.owners.end() && owner->second.generation == token->generation) {
    numbers.owners.erase(owner);
  }
}

const DefPolicy ADDRESS_POLICY = {address_before, address_after};

/** The module's own definition of `name` (from its module definition, whatever wrapper now stands in its namespace),
 * or null. */
PyMethodDef *own_definition(PyObject *module, const char *name)
{
  PyModuleDef *definition = PyModule_GetDef(module);
  for (PyMethodDef *each = definition ? definition->m_methods : nullptr; each && each->ml_name; each++) {
    if (strcmp(each->ml_name, name) == 0) {
      return each;
    }
  }
  PyErr_Clear();
  return nullptr;
}

}  // namespace

void address_numbers_forget()
{
  /* Ownership only: calls still in flight keep their reservations until they return. */
  std::lock_guard<std::mutex> hold(numbers_lock);
  views.owners.clear();
  waits.owners.clear();
}

void address_region_began()
{
  this_region = ++regions_seen;
}

void address_region_ended()
{
  const uint64_t ending = std::exchange(this_region, uint64_t(0));
  if (ending == 0) {
    return;
  }
  /* What it was handed is no one's now, at once: no later region, on this thread or another, takes it (a call still
   * in flight on it keeps its reservation until it returns). */
  std::lock_guard<std::mutex> hold(numbers_lock);
  for (Numbers *numbers : {&views, &waits}) {
    for (auto each = numbers->owners.begin(); each != numbers->owners.end();) {
      each = each->second.region == ending ? numbers->owners.erase(each) : std::next(each);
    }
  }
}

void install_address_wrappers()
{
  for (AddressEntry &entry : address_entries) {
    if (entry.def != nullptr) {
      continue;
    }
    PyObject *module = PyImport_ImportModule(entry.module);
    if (module == nullptr) {
      PyErr_Clear();
#ifdef _WIN32
      pipeline_install_failed(entry.module, "", entry.name); /* Windows has both: one missing fails closed. */
#endif
      continue; /* Elsewhere neither exists. */
    }
    /* Gated where CPython defines it, in place: every function object made from it (the module's, a wrapper's
     * original, any copy) goes through the gate, whatever was installed in the namespace before. */
    PyMethodDef *definition = own_definition(module, entry.name);
    Py_DECREF(module);
    if (definition == nullptr || !gate_method_def(definition, &ADDRESS_POLICY)) {
      pipeline_install_failed(entry.module, "", entry.name); /* No confined run starts (fail closed). */
      continue;
    }
    entry.def = definition;
  }
  PyErr_Clear();
}

}  // namespace blender::angelo_guard
