/* SPDX-FileCopyrightText: 2011-2022 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "final_engine.hh"
#include "preview_engine.hh"
#include "viewport_engine.hh"

#include <Python.h>

#include <algorithm>
#include <atomic>
#include <chrono>
#include <memory>
#include <thread>
#include <new>
#include <utility>
#include <vector>
#include <unordered_map>

#include "RE_engine.h"

#include "../generic/py_capi_utils.hh"
#include "bpy_angelo_guard_confine.hh"
#include "bpy_rna.hh"

#include "BKE_context.hh"
#include "BLI_memory_utils.hh"
#include "BLI_utildefines.hh"
#include "GPU_context.hh"
#include "GPU_framebuffer.hh"

#include "RNA_prototypes.hh"

#include "hydra/image.hh"
#include "usd_confined_resolver.hh"

namespace blender {

namespace render::hydra {

template<typename T> T *pyrna_to_pointer(PyObject *pyobject, const StructRNA *rnatype)
{
  const PointerRNA *ptr = pyrna_struct_as_ptr(pyobject, rnatype);
  if (ptr == nullptr) {
    return nullptr;
  }
  if (ptr->data == nullptr) {
    PyErr_Format(PyExc_ValueError, "Missing %.200s RNA data", RNA_struct_identifier(rnatype));
  }
  return static_cast<T *>(ptr->data);
}

/** Hydra reads the scene's assets through USD: refused (Python error set) while a confined script runs and USD's
 * resolver is not the confined one (io/usd/usd_confined_resolver.hh). */
static bool usd_refused()
{
  if (const char *refused = io::usd::confined_resolver_refusal()) {
    PyErr_SetString(PyExc_RuntimeError, refused);
    return true;
  }
  return false;
}

static constexpr char engine_capsule_name[] = "_bpy_hydra.Engine";

/* Engines deleted so far (for the suites: `engines_destroyed`). */
static long engines_destroyed_count = 0;

/* The capsule owns the record. An engine is retired once, whichever comes first: an explicit free, Blender freeing
 * its render engine (`engine_torn_down`, while Blender still owns it), or the capsule going (nobody can use it then).
 * Retired, it admits no new call, and it is deleted once all native calls using it (its construction included) have
 * returned; a teardown waits for them first and deletes it itself, so the render engine (and the thread Blender frees
 * it on, with its GPU context) outlives every use, as in stock Blender. All under the GIL. */
struct EngineHandle {
  Engine *engine = nullptr;
  RenderEngine *bl_engine = nullptr; /* Whose engine it is (`engine_torn_down`); Blender's while not freed. */
  int busy_count = 0;
  bool freed = false;
  bool viewport = false;
  bool synced = false;
  /* A teardown is waiting for the calls in flight: it deletes the engine, and the record when its capsule went. */
  bool teardown_holds = false;
  bool orphaned = false;

  void retire()
  {
    freed = true;
    delete_if_idle();
  }

  void delete_if_idle()
  {
    if (freed && busy_count == 0 && !teardown_holds && engine != nullptr) {
      delete std::exchange(engine, nullptr);
      engines_destroyed_count++;
    }
  }

  void begin_use();
  void end_use();
};

/* The render engines whose Hydra engines this thread is inside a native call for, innermost last (a teardown of one
 * of them on this thread cannot wait for its own call; one of another render engine's can). */
static thread_local std::vector<const RenderEngine *> owners_here;

static bool in_use_here(const RenderEngine *bl_engine)
{
  return std::find(owners_here.begin(), owners_here.end(), bl_engine) != owners_here.end();
}

/* Engines being made now (under the GIL until registered): a teardown that sees none and no records needs no lock. */
static std::atomic<int> engines_being_made{0};

void EngineHandle::begin_use()
{
  ++busy_count;
  owners_here.push_back(bl_engine);
}

void EngineHandle::end_use()
{
  owners_here.pop_back();
  --busy_count;
  delete_if_idle();
}

/* Every engine record whose engine may still live, by its render engine. Under the GIL. */
static std::unordered_multimap<RenderEngine *, EngineHandle *> engines_by_owner;
/* How many records the map holds, readable without the GIL: a teardown of an engine with none takes no lock. */
static std::atomic<size_t> engines_live{0};

static void forget_engine(EngineHandle *handle)
{
  const auto [first, last] = engines_by_owner.equal_range(handle->bl_engine);
  for (auto each = first; each != last; ++each) {
    if (each->second == handle) {
      engines_by_owner.erase(each);
      engines_live = engines_by_owner.size();
      return;
    }
  }
}

/** The record is no one's (its capsule went, or it never got one): retired, and deleted unless a teardown waiting on
 * it deletes it when done. */
static void drop_engine(EngineHandle *handle)
{
  handle->retire(); /* No call can be using it: each holds the capsule. */
  forget_engine(handle);
  if (handle->teardown_holds) {
    handle->orphaned = true;
    return;
  }
  delete handle;
}

static void engine_capsule_destroy(PyObject *capsule)
{
  auto *handle = static_cast<EngineHandle *>(PyCapsule_GetPointer(capsule, engine_capsule_name));
  if (handle == nullptr) {
    PyErr_Clear();
    return;
  }
  drop_engine(handle);
}

/** Blender frees `bl_engine` (RE_engine_free, before its Python instance goes): its Hydra engines admit no new call
 * now; the calls in flight on other threads (a construction too) are waited for, the interpreter lock let go
 * meanwhile, then each engine is deleted here, while the render engine is still Blender's. A call on this very thread
 * (it cannot be waited for) leaves the deletion to that call's end, as in stock Blender. */
static void engine_torn_down(RenderEngine *bl_engine)
{
  /* Blender marked the render engine freeing before this (RE_engine_freeing): an engine made from now on is refused,
   * one being made is registered under the GIL before it lets the GIL go, so seeing neither here means none. */
  /* The count of work being made first, the records second: a maker counts itself before it reads the freeing flag
   * and publishes its record before it uncounts itself, so a teardown that reads both as zero in this order has
   * nothing to retire, and a maker that counted itself after this read sees the flag and makes nothing. */
  if ((engines_being_made.load() == 0 && engines_live.load() == 0) || !Py_IsInitialized()) {
    return; /* None to retire, or Python has ended: no engine record is left (each capsule retired its own). */
  }
  const PyGILState_STATE state = PyGILState_Ensure();
  const auto [first, last] = engines_by_owner.equal_range(bl_engine);
  std::vector<EngineHandle *> handles;
  for (auto each = first; each != last; ++each) {
    handles.push_back(each->second);
  }
  engines_by_owner.erase(bl_engine);
  engines_live = engines_by_owner.size();
  for (EngineHandle *handle : handles) {
    handle->freed = true; /* Admission closed. */
    handle->teardown_holds = !in_use_here(bl_engine);
  }
  /* Bounded: code a render's own worker runs (a statistics handler) that frees the engine would otherwise wait for the
   * very render waiting on it. After the bound the teardown goes on as in stock Blender (the call in flight deletes
   * the backend when it returns; script_confinement.rst, "A render engine freed by code its own render runs"). */
  const auto give_up = std::chrono::steady_clock::now() + std::chrono::seconds(5);
  for (EngineHandle *handle : handles) {
    while (handle->teardown_holds && handle->busy_count > 0) {
      if (std::chrono::steady_clock::now() > give_up) {
        handle->teardown_holds = false; /* Deleted by the last call using it, as below for a call on this thread. */
        break;
      }
      Py_BEGIN_ALLOW_THREADS;
      std::this_thread::sleep_for(std::chrono::microseconds(200));
      Py_END_ALLOW_THREADS;
    }
  }
  for (EngineHandle *handle : handles) {
    handle->teardown_holds = false;
    handle->delete_if_idle();
    if (handle->orphaned) {
      delete handle;
    }
  }
  PyGILState_Release(state);
}

static EngineHandle *engine_handle_arg(PyObject *object, RenderEngine **r_bl_engine = nullptr)
{
  auto *handle = static_cast<EngineHandle *>(PyCapsule_GetPointer(object, engine_capsule_name));
  if (handle == nullptr || handle->freed || handle->engine == nullptr) {
    PyErr_Clear();
    PyErr_SetString(PyExc_ValueError, "Not a live Hydra engine");
    return nullptr;
  }
  /* Not freed: its render engine is still Blender's (its teardown retires it first). A confined thread uses only the
   * engine of the render engine Blender dispatched to. */
  if (!BPY_angelo_guard_render_owner_ok(handle->bl_engine)) {
    return nullptr;
  }
  if (r_bl_engine) {
    *r_bl_engine = handle->bl_engine;
  }
  return handle;
}

/** The live engine `object` holds (calls come in Blender's own order; they are not refused for overlapping). */
static EngineHandle *engine_for_use(PyObject *object, RenderEngine **r_bl_engine = nullptr)
{
  return engine_handle_arg(object, r_bl_engine);
}

static bool require_viewport_context(bContext *context)
{
  if (context && CTX_wm_view3d(context) && CTX_wm_region_view3d(context) && CTX_data_main(context) &&
      CTX_data_scene(context) && CTX_data_view_layer(context))
  {
    return true;
  }
  PyErr_SetString(PyExc_TypeError, "A Hydra viewport needs the context of a 3D View window region");
  return false;
}

static PyObject *engine_create_func(PyObject * /*self*/, PyObject *args)
{
  if (usd_refused()) {
    return nullptr;
  }
  PyObject *pyengine;
  char *engine_type, *render_delegate_id;
  if (!PyArg_ParseTuple(args,
                        "O" /* `engine` */
                        "s" /* `engine_type` */
                        "s" /* `render_delegate_id` */
                        ":engine_create",
                        &pyengine,
                        &engine_type,
                        &render_delegate_id))
  {
    return nullptr;
  }

  RenderEngine *bl_engine = pyrna_to_pointer<RenderEngine>(pyengine, RNA_RenderEngine);
  if (bl_engine == nullptr) {
    return nullptr;
  }
  if (!BPY_angelo_guard_render_owner_ok(bl_engine)) {
    return nullptr; /* A confined thread makes an engine only for the render engine Blender dispatched to. */
  }
  const bool viewport = STREQ(engine_type, "VIEWPORT");
  if (viewport && GPU_context_active_get() == nullptr) {
    PyErr_SetString(PyExc_RuntimeError, "Creating a Hydra viewport needs an active GPU context");
    return nullptr;
  }
  if (!viewport && bl_engine->re == nullptr) {
    PyErr_SetString(PyExc_ValueError, "A final or preview Hydra engine needs an active render");
    return nullptr;
  }

  engines_being_made++;
  bool made_counted = true;
  BLI_SCOPED_DEFER([&] {
    if (made_counted) {
      engines_being_made--;
    }
  });
  if (RE_engine_freeing(bl_engine)) {
    PyErr_SetString(PyExc_ValueError, "The render engine is being freed: no new Hydra engine");
    return nullptr;
  }
  auto *handle = new (std::nothrow) EngineHandle;
  if (handle == nullptr) {
    return PyErr_NoMemory();
  }
  handle->viewport = viewport;
  handle->bl_engine = bl_engine;
  /* Registered and in use before construction lets the interpreter lock go: a teardown meanwhile waits for it. */
  engines_by_owner.emplace(bl_engine, handle);
  engines_live = engines_by_owner.size();
  engines_being_made--; /* Registered: a teardown finds it now. */
  made_counted = false;
  handle->begin_use();

  CLOG_DEBUG(LOG_HYDRA_RENDER, "Engine %s", engine_type);
  Engine *made = nullptr;
  try {
    if (viewport) {
      made = new ViewportEngine(bl_engine, render_delegate_id);
    }
    else if (STREQ(engine_type, "PREVIEW")) {
      made = new PreviewEngine(bl_engine, render_delegate_id);
    }
    else {
      made = new FinalEngine(bl_engine, render_delegate_id);
    }
  }
  catch (std::runtime_error &e) {
    CLOG_ERROR(LOG_HYDRA_RENDER, "%s", e.what());
  }
  handle->engine = made;
  handle->end_use(); /* Deleted here if torn down meanwhile and no teardown waits for it. */
  if (handle->freed) {
    /* Blender began freeing the render engine while it was made: no engine is handed out for it. */
    drop_engine(handle);
    PyErr_SetString(PyExc_ValueError, "The render engine was freed while its Hydra engine was made");
    return nullptr;
  }
  if (made == nullptr) {
    drop_engine(handle);
    Py_RETURN_NONE;
  }

  CLOG_DEBUG(LOG_HYDRA_RENDER, "Engine %p", handle->engine);
  PyObject *capsule = PyCapsule_New(handle, engine_capsule_name, engine_capsule_destroy);
  if (capsule == nullptr) {
    drop_engine(handle);
    return nullptr;
  }
  return capsule;
}

static PyObject *engine_free_func(PyObject * /*self*/, PyObject *args)
{
  PyObject *pyengine;
  if (!PyArg_ParseTuple(args,
                        "O" /* `engine` */
                        ":engine_free",
                        &pyengine))
  {
    return nullptr;
  }

  /* Releasing needs only the engine object: retired once, whether or not its render engine is still Blender's (one
   * retired already, by that render engine's teardown, releases nothing again). */
  auto *handle = static_cast<EngineHandle *>(PyCapsule_GetPointer(pyengine, engine_capsule_name));
  if (handle == nullptr) {
    return nullptr;
  }
  CLOG_DEBUG(LOG_HYDRA_RENDER, "Engine %p", handle->engine);
  handle->retire();

  Py_RETURN_NONE;
}

static PyObject *engines_destroyed_func(PyObject * /*self*/, PyObject * /*args*/)
{
  return PyLong_FromLong(engines_destroyed_count);
}

static PyObject *engine_update_func(PyObject * /*self*/, PyObject *args)
{
  PyObject *pyengine, *pydepsgraph, *pycontext;
  if (!PyArg_ParseTuple(args,
                        "O" /* `engine` */
                        "O" /* `depsgraph` */
                        "O" /* `context` */
                        ":engine_update",
                        &pyengine,
                        &pydepsgraph,
                        &pycontext))
  {
    return nullptr;
  }

  EngineHandle *handle = engine_for_use(pyengine);
  if (handle == nullptr || usd_refused()) {
    return nullptr;
  }
  Depsgraph *depsgraph = pyrna_to_pointer<Depsgraph>(pydepsgraph, RNA_Depsgraph);
  if (depsgraph == nullptr) {
    return nullptr;
  }
  bContext *context = nullptr;
  if (pycontext != Py_None) {
    context = pyrna_to_pointer<bContext>(pycontext, RNA_Context);
    if (context == nullptr) {
      return nullptr;
    }
  }

  handle->begin_use();
  BLI_SCOPED_DEFER([&] { handle->end_use(); });
  if (handle->viewport && !require_viewport_context(context)) {
    return nullptr;
  }

  CLOG_DEBUG(LOG_HYDRA_RENDER, "Engine %p", handle->engine);
  handle->engine->sync(depsgraph, context);
  handle->synced = true;

  Py_RETURN_NONE;
}

static PyObject *engine_render_func(PyObject * /*self*/, PyObject *args)
{
  PyObject *pyengine;
  if (!PyArg_ParseTuple(args,
                        "O" /* `engine` */
                        ":engine_render",
                        &pyengine))
  {
    return nullptr;
  }

  RenderEngine *bl_engine;
  EngineHandle *handle = engine_for_use(pyengine, &bl_engine);
  if (handle == nullptr || usd_refused()) {
    return nullptr;
  }
  if (handle->viewport || !handle->synced) {
    PyErr_SetString(PyExc_ValueError,
                    "Rendering needs a synchronized final or preview Hydra engine");
    return nullptr;
  }
  if (!bl_engine || !bl_engine->re) {
    PyErr_SetString(PyExc_ValueError, "Rendering with Hydra needs an active render");
    return nullptr;
  }

  handle->begin_use();
  BLI_SCOPED_DEFER([&] { handle->end_use(); });
  CLOG_DEBUG(LOG_HYDRA_RENDER, "Engine %p", handle->engine);

  /* Allow Blender to execute other Python scripts. */
  Py_BEGIN_ALLOW_THREADS;
  handle->engine->render();
  Py_END_ALLOW_THREADS;

  Py_RETURN_NONE;
}

static PyObject *engine_view_draw_func(PyObject * /*self*/, PyObject *args)
{
  PyObject *pyengine, *pycontext;
  if (!PyArg_ParseTuple(args,
                        "O" /* `engine` */
                        "O" /* `context` */
                        ":engine_view_draw",
                        &pyengine,
                        &pycontext))
  {
    return nullptr;
  }

  EngineHandle *handle = engine_for_use(pyengine);
  if (handle == nullptr || usd_refused()) {
    return nullptr;
  }
  if (!handle->viewport || !handle->synced) {
    PyErr_SetString(PyExc_ValueError, "Drawing needs a synchronized Hydra viewport engine");
    return nullptr;
  }
  bContext *context = pyrna_to_pointer<bContext>(pycontext, RNA_Context);
  if (context == nullptr) {
    return nullptr;
  }
  if (!GPU_context_active_get() || !GPU_framebuffer_active_get()) {
    PyErr_SetString(PyExc_RuntimeError, "Drawing a Hydra viewport needs an active GPU framebuffer");
    return nullptr;
  }

  handle->begin_use();
  BLI_SCOPED_DEFER([&] { handle->end_use(); });
  if (!require_viewport_context(context)) {
    return nullptr;
  }

  ViewportEngine *engine = static_cast<ViewportEngine *>(handle->engine);
  CLOG_DEBUG(LOG_HYDRA_RENDER, "Engine %p", engine);

  /* Allow Blender to execute other Python scripts. */
  Py_BEGIN_ALLOW_THREADS;
  engine->render(context);
  Py_END_ALLOW_THREADS;

  Py_RETURN_NONE;
}

static pxr::VtValue get_setting_val(PyObject *pyval)
{
  pxr::VtValue val;
  if (PyBool_Check(pyval)) {
    val = Py_IsTrue(pyval);
  }
  else if (PyLong_Check(pyval)) {
    val = PyLong_AsLong(pyval);
  }
  else if (PyFloat_Check(pyval)) {
    val = PyFloat_AsDouble(pyval);
  }
  else if (PyUnicode_Check(pyval)) {
    if (const char *text = PyUnicode_AsUTF8(pyval)) {
      val = std::string(text);
    }
  }
  return val;
}

static PyObject *engine_set_render_setting_func(PyObject * /*self*/, PyObject *args)
{
  PyObject *pyengine, *pyval;
  char *key;
  if (!PyArg_ParseTuple(args,
                        "O" /* `engine` */
                        "s" /* `key` */
                        "O" /* `value` */
                        ":engine_set_render_setting",
                        &pyengine,
                        &key,
                        &pyval))
  {
    return nullptr;
  }

  EngineHandle *handle = engine_for_use(pyengine);
  if (handle == nullptr) {
    return nullptr;
  }
  const pxr::VtValue value = get_setting_val(pyval);
  if (PyErr_Occurred()) {
    return nullptr;
  }
  if (!handle->viewport && STRPREFIX(key, "aovToken:") && !value.IsHolding<std::string>()) {
    PyErr_SetString(PyExc_TypeError, "A Hydra AOV token must be a string");
    return nullptr;
  }

  handle->begin_use();
  BLI_SCOPED_DEFER([&] { handle->end_use(); });
  CLOG_DEBUG(LOG_HYDRA_RENDER, "Engine %p: %s", handle->engine, key);
  handle->engine->set_render_setting(key, value);

  Py_RETURN_NONE;
}

static PyObject *cache_or_get_image_file_func(PyObject * /*self*/, PyObject *args)
{
  PyObject *pycontext, *pyimage;
  if (!PyArg_ParseTuple(args,
                        "O" /* `context` */
                        "O" /* `image` */
                        ":cache_or_get_image_file",
                        &pycontext,
                        &pyimage))
  {
    return nullptr;
  }

  bContext *context = static_cast<bContext *>(
      BPY_angelo_guard_data_arg(pycontext, RNA_Context, "_bpy_hydra.cache_or_get_image_file"));
  Image *image = context ? static_cast<Image *>(BPY_angelo_guard_data_arg(
                               pyimage, RNA_Image, "_bpy_hydra.cache_or_get_image_file")) :
                           nullptr;
  if (context == nullptr || image == nullptr) {
    return nullptr;
  }

  std::string image_path = io::hydra::cache_or_get_image_file(
      CTX_data_main(context), CTX_data_scene(context), image, nullptr);
  return PyC_UnicodeFromStdStr(image_path);
}

static PyMethodDef methods[] = {
    {"engine_create", engine_create_func, METH_VARARGS, ""},
    {"engine_free", engine_free_func, METH_VARARGS, ""},
    {"engines_destroyed", engines_destroyed_func, METH_NOARGS, ""},
    {"engine_update", engine_update_func, METH_VARARGS, ""},
    {"engine_render", engine_render_func, METH_VARARGS, ""},
    {"engine_view_draw", engine_view_draw_func, METH_VARARGS, ""},
    {"engine_set_render_setting", engine_set_render_setting_func, METH_VARARGS, ""},

    {"cache_or_get_image_file", cache_or_get_image_file_func, METH_VARARGS, ""},

    {nullptr, nullptr, 0, nullptr},
};

static PyModuleDef module = {
    PyModuleDef_HEAD_INIT,
    "_bpy_hydra",
    "Hydra render API",
    -1,
    methods,
    nullptr,
    nullptr,
    nullptr,
    nullptr,
};

}  // namespace render::hydra

PyObject *BPyInit_hydra();
void *BPyHydra_module_def();

/* Angelo: the `PyModuleDef` that `_bpy_hydra` is made from (its method table is gated in place by the script
 * confinement, whatever module object is made from it). */
void *BPyHydra_module_def()
{
  return &render::hydra::module;
}

PyObject *BPyInit_hydra()
{
  RE_engine_teardown_register(render::hydra::engine_torn_down);
  PyObject *mod = PyModule_Create(&render::hydra::module);
  return mod;
}

}  // namespace blender
