/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup pythonintern
 *
 * Camera Look's file-wide driver scan, natively (`_bpy._angelo_driver_scan`, consumed by
 * `look_scan.py`, which keeps its Python scan as the reference and fallback).
 *
 * `scan()` returns the entries `look_scan._python_scan()` makes, from C++ passes over Main instead
 * of one RNA access per datablock, driver, variable and target from Python (~51 ms -> ~4 ms on
 * a file with 3,000 driven objects and 300 driven material trees, both native passes included):
 * - `("var", target ID or None, path)` for every target of every driver variable;
 * - `("driver", owner ID, "expression\npath\nself")` for every driver, "self" when it reads its
 *   owner through `self` or runs a Python expression (`use_self`, or a scripted driver that is not
 *   a simple expression);
 * - `("path", action, path)` for every F-Curve of every slot of every Action, on every layer's
 *   keyframe strips (each layer animates, the active one included).
 *
 * Drivers are read on every datablock in Main, once each, and on each embedded node tree
 * (materials, worlds, lights, textures, line styles). Everything is copied out of Main before any
 * Python object is made. Main thread only.
 */

#include <Python.h>

#include <memory>
#include <new>
#include <string>

#include "MEM_lifetime.hh"

#include "BLI_listbase.hh"
#include "BLI_map.hh"
#include "BLI_set.hh"
#include "BLI_threads.hh"
#include "BLI_vector.hh"

#include "DNA_anim_types.h"
#include "DNA_ID.h"
#include "DNA_node_types.h"

#include "BKE_anim_data.hh"
#include "BKE_fcurve_driver.h"
#include "BKE_global.hh"
#include "BKE_main.hh"
#include "BKE_node.hh"

#include "ANIM_action.hh"

#include "bpy_angelo_driver_scan.hh"
#include "bpy_rna.hh"

namespace blender {

namespace {

enum class Kind { Var, Driver, Path };

struct Entry {
  Kind kind;
  ID *id;
  std::string text;

  bool operator==(const Entry &other) const
  {
    return kind == other.kind && id == other.id && text == other.text;
  }
};

void scan_drivers(ID &owner, Vector<Entry> &entries)
{
  AnimData *adt = BKE_animdata_from_id(&owner);
  if (adt == nullptr) {
    return;
  }
  for (FCurve &fcu : adt->drivers) {
    ChannelDriver *driver = fcu.driver;
    if (driver == nullptr) {
      continue;
    }
    for (DriverVar &dvar : driver->variables) {
      for (int i = 0; i < dvar.num_targets; i++) {
        const DriverTarget &target = dvar.targets[i];
        entries.append({Kind::Var, target.id, target.rna_path ? target.rna_path : ""});
      }
    }
    const bool python = driver->type == DRIVER_TYPE_PYTHON &&
                        !BKE_driver_has_simple_expression(driver);
    const bool self = (driver->flag & DRIVER_FLAG_USE_SELF) || python;
    std::string text = driver->expression;
    text += "\n";
    text += std::string(fcu.rna_path());
    text += "\n";
    text += self ? "self" : "";
    entries.append({Kind::Driver, &owner, std::move(text)});
  }
}

void scan_main(Main &bmain, Vector<Entry> &entries)
{
  ID *id;
  FOREACH_MAIN_ID_BEGIN (&bmain, id) {
    scan_drivers(*id, entries);
    if (bNodeTree *ntree = bke::node_tree_from_id(id)) {
      scan_drivers(ntree->id, entries);
    }
  }
  FOREACH_MAIN_ID_END;

  for (bAction &dna_action : bmain.actions) {
    animrig::Action &action = dna_action.wrap();
    /* Each strip's channelbags once (one per slot), kept when their slot is one of the Action's:
     * linear in the channelbags however many slots the Action has. */
    Set<animrig::slot_handle_t> handles;
    for (const animrig::Slot *slot : action.slots()) {
      handles.add(slot->handle);
    }
    for (animrig::Layer *layer : action.layers()) {
      for (animrig::Strip *strip : layer->strips()) {
        if (strip->type() != animrig::Strip::Type::Keyframe) {
          continue;
        }
        for (const animrig::Channelbag *bag :
             strip->data<animrig::StripKeyframeData>(action).channelbags())
        {
          if (!handles.contains(bag->slot_handle)) {
            continue;
          }
          for (const FCurve *fcu : bag->fcurves()) {
            entries.append({Kind::Path, &action.id, std::string(fcu->rna_path())});
          }
        }
      }
    }
  }
}

/** The scan's own refusal (`_bpy._angelo_driver_scan.ScanDropped`, a RuntimeError): the file
 * changed while it was read. Callers translate this type only, so an unrelated error (a
 * constructor's own exception, an allocation failure) is never taken for it. */
PyObject *scan_dropped = nullptr;

void set_dropped(const char *message)
{
  PyErr_SetString(scan_dropped ? scan_dropped : PyExc_RuntimeError, message);
}

/**
 * One Python wrapper per distinct ID the entries name. Making a wrapper can run Python (a custom
 * constructor), which could free an ID another entry still names: every ID is watched from before
 * the first wrapper is made, none is wrapped once its watch expired, and if any expired by the
 * end the whole result is dropped (`ScanDropped`, the native refusal translated before the Look
 * body runs).
 */
class Wrappers {
  Map<ID *, int64_t> index_;
  Vector<ID *> ids_;
  std::unique_ptr<mem_lifetime::Watch[]> watches_;
  Vector<PyObject *> objects_;

 public:
  explicit Wrappers(const Span<Entry> entries)
  {
    for (const Entry &entry : entries) {
      if (entry.id != nullptr && index_.add(entry.id, ids_.size())) {
        ids_.append(entry.id);
      }
    }
    /* Every allocation first, then the watches (nothing can throw once they are armed). */
    objects_.resize(ids_.size(), nullptr);
    watches_ = std::make_unique<mem_lifetime::Watch[]>(ids_.size());
    for (const int64_t i : ids_.index_range()) {
      mem_lifetime::set(watches_[i], ids_[i]);
    }
  }

  ~Wrappers()
  {
    for (const int64_t i : ids_.index_range()) {
      mem_lifetime::clear(watches_[i]);
      Py_XDECREF(objects_[i]);
    }
  }

  bool any_expired() const
  {
    for (const int64_t i : ids_.index_range()) {
      if (mem_lifetime::expired(watches_[i])) {
        return true;
      }
    }
    return false;
  }

  /** Make every wrapper; false with a Python error set when that fails or an ID was freed. */
  bool make()
  {
    for (const int64_t i : ids_.index_range()) {
      if (mem_lifetime::expired(watches_[i])) {
        break;
      }
      objects_[i] = pyrna_id_CreatePyObject(ids_[i]);
      if (objects_[i] == nullptr) {
        return false;
      }
    }
    if (this->any_expired()) {
      set_dropped("The driver scan was dropped: a datablock was freed while it was read");
      return false;
    }
    return true;
  }

  /** A new reference to the wrapper of `id` (None for null). */
  PyObject *get(ID *id) const
  {
    if (id == nullptr) {
      Py_RETURN_NONE;
    }
    PyObject *object = objects_[index_.lookup(id)];
    Py_INCREF(object);
    return object;
  }
};

/** Owns a new reference until released (a C++ exception or an early return drops it). */
struct OwnedRef {
  PyObject *object = nullptr;
  ~OwnedRef()
  {
    Py_XDECREF(object);
  }
  PyObject *release()
  {
    PyObject *released = object;
    object = nullptr;
    return released;
  }
};

/** Watches one allocation for as long as it lives (cleared on every exit). */
struct ScopedWatch {
  mem_lifetime::Watch watch{};
  explicit ScopedWatch(const void *address)
  {
    mem_lifetime::set(watch, address);
  }
  ~ScopedWatch()
  {
    mem_lifetime::clear(watch);
  }
  ScopedWatch(const ScopedWatch &) = delete;
  ScopedWatch &operator=(const ScopedWatch &) = delete;
  bool expired() const
  {
    return mem_lifetime::expired(watch);
  }
};

/** The `(kind, block, text)` tuple of `entry`, or null with a Python error set. */
PyObject *entry_tuple(const Entry &entry, const Wrappers &wrappers)
{
  const char *kind_name = entry.kind == Kind::Var    ? "var" :
                          entry.kind == Kind::Driver ? "driver" :
                                                       "path";
  /* Strict UTF-8, as RNA reads these strings: stored bytes that are not UTF-8 raise here as they
   * do in the Python scan. */
  PyObject *kind = PyUnicode_FromString(kind_name);
  if (kind == nullptr) {
    return nullptr;
  }
  PyObject *text = PyUnicode_DecodeUTF8(entry.text.data(), entry.text.size(), "strict");
  PyObject *item = text ? PyTuple_New(3) : nullptr;
  if (item == nullptr) {
    Py_DECREF(kind);
    Py_XDECREF(text);
    return nullptr;
  }
  PyTuple_SET_ITEM(item, 0, kind);
  PyTuple_SET_ITEM(item, 1, wrappers.get(entry.id));
  PyTuple_SET_ITEM(item, 2, text);
  return item;
}

/**
 * The scan proper. Making wrappers and Python objects can run Python (a custom constructor, a
 * finalizer the garbage collector calls), which could free an ID (the watches) or change a driver,
 * a target or a channel in place: once the list is built the file is snapshot again (natively, no
 * Python runs) and the result is dropped unless that snapshot is the same. `callback` (tests only)
 * is called after the wrappers are made, as such Python would run.
 */
PyObject *driver_scan_impl(PyObject *callback)
{
  if (!BLI_thread_is_main()) {
    PyErr_SetString(PyExc_RuntimeError, "The driver scan runs on Blender's main thread only");
    return nullptr;
  }
  Main *bmain = G_MAIN;
  if (bmain == nullptr) {
    return PyList_New(0);
  }
  if (bmain->is_being_freed) {
    set_dropped("The driver scan cannot read a file being freed");
    return nullptr;
  }
  Vector<Entry> entries;
  scan_main(*bmain, entries);

  /* Python run below could also replace the file (freeing this Main): it is watched too, and
   * read again only while it is live and still the file's. */
  ScopedWatch main_watch(bmain);
  Wrappers wrappers(entries);
  if (!wrappers.make()) {
    /* A constructor that retired the ID it was wrapping or replaced the file (RNA's
     * ReferenceError, with a watch expired or another Main) is the file changing while it was
     * read: the same refusal as below. Any other error (an allocation, a constructor's own
     * exception, even one raised after it removed some other datablock) is kept as it is. */
    if (PyErr_ExceptionMatches(PyExc_ReferenceError) &&
        (wrappers.any_expired() || main_watch.expired() || G_MAIN != bmain))
    {
      PyErr_Clear();
      set_dropped("The driver scan was dropped: the file changed while it was read");
    }
    return nullptr;
  }
  if (callback != nullptr && callback != Py_None) {
    PyObject *called = PyObject_CallNoArgs(callback);
    if (called == nullptr) {
      return nullptr;
    }
    Py_DECREF(called);
  }
  OwnedRef result{PyList_New(entries.size())};
  if (result.object == nullptr) {
    return nullptr;
  }
  for (const int64_t i : entries.index_range()) {
    PyObject *item = entry_tuple(entries[i], wrappers);
    if (item == nullptr) {
      return nullptr;
    }
    PyList_SET_ITEM(result.object, i, item);
  }
  const bool same_main = !main_watch.expired() && G_MAIN == bmain && !bmain->is_being_freed;
  Vector<Entry> again;
  if (same_main) {
    scan_main(*bmain, again);
  }
  if (!same_main || wrappers.any_expired() || again != entries) {
    set_dropped("The driver scan was dropped: the file changed while it was read");
    return nullptr;
  }
  return result.release();
}

PyObject *driver_scan(PyObject * /*self*/, PyObject *args, PyObject *kwargs)
{
  static const char *keywords[] = {"_test_after_wrapping", nullptr};
  PyObject *callback = nullptr;
  if (!PyArg_ParseTupleAndKeywords(
          args, kwargs, "|$O:scan", const_cast<char **>(keywords), &callback))
  {
    return nullptr;
  }
  try {
    return driver_scan_impl(callback);
  }
  catch (const std::bad_alloc &) {
    return PyErr_NoMemory();
  }
}

PyMethodDef methods[] = {
    {"scan",
     reinterpret_cast<PyCFunction>(driver_scan),
     METH_VARARGS | METH_KEYWORDS,
     "scan(): [(kind, block, text)] of the file, as look_scan._python_scan() makes them: "
     "(\"var\", target or None, path) for every driver variable target, "
     "(\"driver\", owner, \"expression\\npath\\nself\") for every driver, and "
     "(\"path\", action, path) for every F-Curve of every Action slot on every layer. "
     "ScanDropped (a RuntimeError) when the file changed while it was read (the result is "
     "dropped) or while the file is freed; RuntimeError off the main thread. "
     "_test_after_wrapping (tests only) is called once the wrappers are made."},
    {nullptr, nullptr, 0, nullptr},
};

PyModuleDef module = {
    PyModuleDef_HEAD_INIT,
    "_bpy._angelo_driver_scan",
    nullptr,
    0,
    methods,
    nullptr,
    nullptr,
    nullptr,
    nullptr,
};

}  // namespace

PyObject *BPY_angelo_driver_scan_module()
{
  PyObject *mod = PyModule_Create(&module);
  if (mod == nullptr) {
    return nullptr;
  }
  if (scan_dropped == nullptr) {   /* Kept for the life of the interpreter, as the module is. */
    scan_dropped = PyErr_NewExceptionWithDoc("_bpy._angelo_driver_scan.ScanDropped",
                                             "The driver scan was dropped: the file changed "
                                             "while it was read.",
                                             PyExc_RuntimeError,
                                             nullptr);
  }
  if (scan_dropped == nullptr || PyModule_AddObjectRef(mod, "ScanDropped", scan_dropped) < 0) {
    Py_DECREF(mod);
    return nullptr;
  }
  return mod;
}

}  // namespace blender
