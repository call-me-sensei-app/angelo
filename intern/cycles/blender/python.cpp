/* SPDX-FileCopyrightText: 2011-2022 Blender Foundation
 *
 * SPDX-License-Identifier: Apache-2.0 */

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

#include "blender/CCL_api.h"

#include "blender/device.h"
#include "blender/session.h"
#include "blender/sync.h"
#include "blender/util.h"

#include "session/denoising.h"
#include "session/merge.h"

#include "util/colorspace.h"
#include "util/debug.h"
#include "util/guiding.h"
#include "util/image_maketx.h"
#include "util/image_metadata.h"
#include "util/log.h"
#include "util/openimagedenoise.h"
#include "util/path.h"
#include "util/scoped_defer.h"
#include "util/string.h"
#include "util/task.h"
#include "util/types.h"

#include "GPU_state.hh"

#include "DNA_screen_types.h"

#include "RE_engine.h"
#include "RNA_prototypes.hh"
#include "bpy_angelo_guard_confine.hh"
#include "bpy_rna.hh"

#include "scene/osl.h"

#ifdef WITH_METAL
#  include "device/metal/device.h"
#endif

#ifdef WITH_OPENIMAGEDENOISE
#  include "integrator/denoiser_oidn_gpu.h"
#endif

CCL_NAMESPACE_BEGIN

namespace {

/* Flag describing whether debug flags were synchronized from scene. */
bool debug_flags_set = false;

/** Read RNA data and check its owner when specified. An optional None gives null data. */
template<typename T>
bool rna_arg(PyObject *object,
             const blender::StructRNA *type,
             T **r_data,
             const bool optional = false,
             const blender::ID *owner = nullptr)
{
  *r_data = nullptr;
  if (optional && object == Py_None) {
    return true;
  }
  const blender::PointerRNA *ptr = blender::pyrna_struct_as_ptr(object, type);
  if (ptr == nullptr) {
    return false;
  }
  *r_data = static_cast<T *>(ptr->data);
  if (*r_data == nullptr) {
    PyErr_Format(
        PyExc_TypeError, "Expected a \"bpy.types.%.200s\" with data", blender::RNA_struct_identifier(type));
    return false;
  }
  if (owner && ptr->owner_id != owner) {
    PyErr_Format(PyExc_ValueError,
                 "Expected a \"bpy.types.%.200s\" from the given screen",
                 blender::RNA_struct_identifier(type));
    return false;
  }
  return true;
}

constexpr char session_capsule_name[] = "_cycles.Session";

/* Sessions deleted so far (for the suites: `sessions_destroyed`). */
long sessions_destroyed_count = 0;

/** The capsule owns the record. A session is retired once, whichever comes first: an explicit free, Blender freeing
 * its render engine (`engine_torn_down`, while Blender still owns the engine), or the capsule going (nobody can use
 * it then). Retired, it admits no new call, and it is deleted once all native calls using it have returned; a
 * teardown waits for them first and deletes it itself, so the engine (and the thread Blender frees it on, with its GPU
 * context) outlives every use, as in stock Blender. All under the GIL. */
struct SessionHandle {
  BlenderSession *session = nullptr;
  blender::RenderEngine *engine = nullptr; /* Whose session it is (`engine_torn_down`); Blender's while not freed. */
  int busy_count = 0;
  bool freed = false;
  /* A teardown is waiting for the calls in flight: it deletes the session, and the record when its capsule went. */
  bool teardown_holds = false;
  bool orphaned = false;

  void retire()
  {
    freed = true;
    delete_if_idle();
  }

  void delete_if_idle()
  {
    if (freed && busy_count == 0 && !teardown_holds && session != nullptr) {
      delete std::exchange(session, nullptr);
      sessions_destroyed_count++;
    }
  }

  /* Under the interpreter lock, before the lock is released for native work and after it is taken back. */
  void begin_use();
  void end_use();
};

/* The render engines whose sessions this thread is inside a native call for, innermost last (a teardown of one of
 * them on this thread cannot wait for its own call; one of another engine's can). */
thread_local std::vector<const blender::RenderEngine *> engines_here;

bool in_use_here(const blender::RenderEngine *engine)
{
  return std::find(engines_here.begin(), engines_here.end(), engine) != engines_here.end();
}

/* Sessions being made now (under the GIL): a teardown that sees none and no records needs no lock. */
std::atomic<int> sessions_being_made{0};

void SessionHandle::begin_use()
{
  ++busy_count;
  engines_here.push_back(engine);
}

void SessionHandle::end_use()
{
  engines_here.pop_back();
  --busy_count;
  delete_if_idle();
}

/* Every session record whose session may still live, by its render engine. Under the GIL. */
std::unordered_multimap<blender::RenderEngine *, SessionHandle *> sessions_by_engine;
/* How many records the map holds, readable without the GIL: a teardown of an engine with none takes no lock. */
std::atomic<size_t> sessions_live{0};

void forget_session(SessionHandle *handle)
{
  const auto [first, last] = sessions_by_engine.equal_range(handle->engine);
  for (auto each = first; each != last; ++each) {
    if (each->second == handle) {
      sessions_by_engine.erase(each);
      sessions_live = sessions_by_engine.size();
      return;
    }
  }
}

/** The record is no one's (its capsule went, or it never got one): retired, and deleted unless a teardown waiting on
 * it deletes it when done. */
void drop_session(SessionHandle *handle)
{
  handle->retire(); /* No call can be using it: each holds the capsule. */
  forget_session(handle);
  if (handle->teardown_holds) {
    handle->orphaned = true;
    return;
  }
  delete handle;
}

void session_capsule_destroy(PyObject *capsule)
{
  auto *handle = static_cast<SessionHandle *>(PyCapsule_GetPointer(capsule, session_capsule_name));
  if (handle == nullptr) {
    PyErr_Clear();
    return;
  }
  drop_session(handle);
}

/** Blender frees `engine` (RE_engine_free, before its Python instance goes): its sessions admit no new call now; the
 * calls in flight on other threads are waited for (the interpreter lock let go meanwhile), then each session is
 * deleted here, while the engine they point at is still Blender's, whoever still holds their Python objects. Blender
 * frees an engine only once its render is over, so a wait is the exception; a call on this very thread (it cannot
 * be waited for) leaves the deletion to that call's end, as in stock Blender. */
void engine_torn_down(blender::RenderEngine *engine)
{
  /* Blender marked the engine freeing before this (RE_engine_freeing): a session made from now on is refused, one
   * being made is waited for under the GIL, so seeing neither here means there is none. */
  /* The count of work being made first, the records second: a maker counts itself before it reads the freeing flag
   * and publishes its record before it uncounts itself, so a teardown that reads both as zero in this order has
   * nothing to retire, and a maker that counted itself after this read sees the flag and makes nothing. */
  if ((sessions_being_made.load() == 0 && sessions_live.load() == 0) || !Py_IsInitialized()) {
    return; /* None to retire, or Python has ended: no session record is left (each capsule retired its own). */
  }
  const PyGILState_STATE state = PyGILState_Ensure();
  const auto [first, last] = sessions_by_engine.equal_range(engine);
  std::vector<SessionHandle *> handles;
  for (auto each = first; each != last; ++each) {
    handles.push_back(each->second);
  }
  sessions_by_engine.erase(engine);
  sessions_live = sessions_by_engine.size();
  for (SessionHandle *handle : handles) {
    handle->freed = true; /* Admission closed. */
    handle->teardown_holds = !in_use_here(engine);
  }
  /* Bounded: code a render's own worker runs (a statistics handler) that frees the engine would otherwise wait for the
   * very render waiting on it. After the bound the teardown goes on as in stock Blender (the call in flight deletes
   * the backend when it returns; script_confinement.rst, "A render engine freed by code its own render runs"). */
  const auto give_up = std::chrono::steady_clock::now() + std::chrono::seconds(5);
  for (SessionHandle *handle : handles) {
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
  for (SessionHandle *handle : handles) {
    handle->teardown_holds = false;
    handle->delete_if_idle();
    if (handle->orphaned) {
      delete handle;
    }
  }
  PyGILState_Release(state);
}

SessionHandle *session_handle_arg(PyObject *object)
{
  auto *handle = static_cast<SessionHandle *>(PyCapsule_GetPointer(object, session_capsule_name));
  if (handle == nullptr || handle->freed) {
    PyErr_Clear();
    PyErr_SetString(PyExc_ValueError, "Not a live Cycles session");
    return nullptr;
  }
  /* Not freed: its render engine is still Blender's (its teardown retires it first). A confined thread uses only the
   * session of the engine Blender dispatched to. */
  if (!blender::BPY_angelo_guard_render_owner_ok(handle->engine)) {
    return nullptr;
  }
  return handle;
}

/** The live session `object` holds (calls may overlap as Blender makes them: a render and its image editor draw). */
SessionHandle *session_for_use(PyObject *object)
{
  return session_handle_arg(object);
}

/** Whether the session has what `what` reads (Blender's own order makes it: `reset` first); a Python error if not. */
bool session_ready(const BlenderSession &session, const bool needs_scene, const char *what)
{
  if (session.session && (!needs_scene || (session.scene && session.b_scene))) {
    return true;
  }
  PyErr_Format(PyExc_ValueError, "%s needs a Cycles session that has been reset first", what);
  return false;
}

PyObject *pyunicode_from_string(const char *str)
{
  /* Ignore errors if device API returns invalid UTF8 strings. */
  return PyUnicode_DecodeUTF8(str, strlen(str), "ignore");
}

/* Synchronize debug flags from a given Blender scene.
 * Return truth when device list needs invalidation.
 */
void debug_flags_sync_from_scene(blender::Scene &b_scene)
{
  DebugFlagsRef flags = DebugFlags();
  blender::PointerRNA scene_rna_ptr = RNA_id_pointer_create(&b_scene.id);
  blender::PointerRNA cscene = RNA_pointer_get(&scene_rna_ptr, "cycles");
  /* Synchronize CPU flags. */
  flags.cpu.avx2 = get_boolean(cscene, "debug_use_cpu_avx2");
  flags.cpu.sse42 = get_boolean(cscene, "debug_use_cpu_sse42");
  flags.cpu.bvh_layout = (BVHLayout)get_enum(cscene, "debug_bvh_layout");
  /* Synchronize CUDA flags. */
  flags.cuda.adaptive_compile = get_boolean(cscene, "debug_use_cuda_adaptive_compile");
  flags.hip.adaptive_compile = get_boolean(cscene, "debug_use_hip_adaptive_compile");
  flags.metal.adaptive_compile = get_boolean(cscene, "debug_use_metal_adaptive_compile");
  /* Synchronize OptiX flags. */
  flags.optix.use_debug = get_boolean(cscene, "debug_use_optix_debug");
  /* Synchronize Texture Cache flags. */
  flags.texture_cache.use_eviction = get_boolean(cscene, "debug_use_texture_cache_eviction");
  flags.texture_cache.preserve_unused = get_int(cscene, "debug_texture_cache_preserve_unused");
}

/* Reset debug flags to default values.
 * Return truth when device list needs invalidation.
 */
void debug_flags_reset()
{
  DebugFlagsRef flags = DebugFlags();
  flags.reset();
}

} /* namespace */

static const char *PyC_UnicodeAsBytes(PyObject *py_str, PyObject **coerce)
{
  const char *result = PyUnicode_AsUTF8(py_str);
  if (result) {
    /* 99% of the time this is enough but we better support non unicode
     * chars since blender doesn't limit this.
     */
    return result;
  }
  PyErr_Clear();
  if (PyBytes_Check(py_str)) {
    return PyBytes_AS_STRING(py_str);
  }

  *coerce = PyUnicode_EncodeFSDefault(py_str);
  if (*coerce) {
    return PyBytes_AS_STRING(*coerce);
  }
  /* Clear the error, so Cycles can be at least used without
   * GPU and OSL support,
   */
  PyErr_Clear();
  return "";
}

static PyObject *init_func(PyObject * /*self*/, PyObject *args)
{
  PyObject *path;
  PyObject *user_path;
  int headless;

  if (!PyArg_ParseTuple(args,
                        "O" /* `path` */
                        "O" /* `user_path` */
                        "i" /* `headless` */,
                        &path,
                        &user_path,
                        &headless))
  {
    return nullptr;
  }

  PyObject *path_coerce = nullptr;
  PyObject *user_path_coerce = nullptr;
  path_init(PyC_UnicodeAsBytes(path, &path_coerce),
            PyC_UnicodeAsBytes(user_path, &user_path_coerce));
  Py_XDECREF(path_coerce);
  Py_XDECREF(user_path_coerce);

  BlenderSession::headless = headless;

  Py_RETURN_NONE;
}

static PyObject *exit_func(PyObject * /*self*/, PyObject * /*args*/)
{
#ifdef WITH_OPENIMAGEDENOISE
  OIDNDenoiserGPU::clear_cache();
#endif

#ifdef WITH_METAL
  device_metal_exit();
#endif

  ColorSpaceManager::free_memory();
  OSLManager::free_memory();
  TaskScheduler::free_memory();
  Device::free_memory();
  Py_RETURN_NONE;
}

static PyObject *create_func(PyObject * /*self*/, PyObject *args)
{
  PyObject *pyengine;
  PyObject *pypreferences;
  PyObject *pydata;
  PyObject *pyscreen;
  PyObject *pyregion;
  PyObject *pyv3d;
  PyObject *pyrv3d;
  int preview_osl;

  if (!PyArg_ParseTuple(args,
                        "O" /* `engine` */
                        "O" /* `preferences` */
                        "O" /* `data` */
                        "O" /* `screen` */
                        "O" /* `region` */
                        "O" /* `v3d` */
                        "O" /* `rv3d` */
                        "i" /* `preview_osl` */,
                        &pyengine,
                        &pypreferences,
                        &pydata,
                        &pyscreen,
                        &pyregion,
                        &pyv3d,
                        &pyrv3d,
                        &preview_osl))
  {
    return nullptr;
  }

  /* RNA */
  blender::ID *screen;
  blender::RenderEngine *engine;
  blender::UserDef *preferences;
  blender::Main *data;
  blender::View3D *v3d;
  blender::ARegion *region;
  blender::RegionView3D *rv3d;
  if (!rna_arg(pyscreen, blender::RNA_Screen, &screen, true) ||
      !rna_arg(pyengine, blender::RNA_RenderEngine, &engine) ||
      !rna_arg(pypreferences, blender::RNA_Preferences, &preferences) ||
      !rna_arg(pydata, blender::RNA_BlendData, &data) ||
      !rna_arg(pyv3d, blender::RNA_SpaceView3D, &v3d, true, screen) ||
      !rna_arg(pyregion, blender::RNA_Region, &region, true, screen) ||
      !rna_arg(pyrv3d, blender::RNA_RegionView3D, &rv3d, true, screen))
  {
    return nullptr;
  }
  if (!blender::BPY_angelo_guard_render_owner_ok(engine)) {
    return nullptr; /* A confined thread makes a session only for the engine Blender dispatched to. */
  }
  sessions_being_made++;
  SCOPED_DEFER(sessions_being_made--);
  if (blender::RE_engine_freeing(engine)) {
    PyErr_SetString(PyExc_ValueError, "The render engine is being freed: no new Cycles session");
    return nullptr;
  }
  const bool viewport = screen || region || v3d || rv3d;
  if (viewport && !(screen && region && v3d && rv3d)) {
    PyErr_SetString(PyExc_TypeError,
                    "A Cycles viewport session needs a screen, region, view and region data");
    return nullptr;
  }
  if (viewport && (region->regiontype != blender::RGN_TYPE_WINDOW || region->regiondata != rv3d)) {
    PyErr_SetString(PyExc_ValueError, "The Cycles viewport region must own the given region data");
    return nullptr;
  }
  if (!viewport && engine->re == nullptr) {
    PyErr_SetString(PyExc_ValueError, "An offline Cycles session needs an active render engine");
    return nullptr;
  }

  std::unique_ptr<SessionHandle> handle(new (std::nothrow) SessionHandle);
  if (!handle) {
    return PyErr_NoMemory();
  }
  handle->engine = engine;

  /* create session */
  if (viewport) {
    handle->session = new BlenderSession(*engine,
                                         *preferences,
                                         *data,
                                         blender::id_cast<blender::bScreen *>(screen),
                                         v3d,
                                         rv3d,
                                         region->winx,
                                         region->winy);
  }
  else {
    /* offline session or preview render */
    handle->session = new BlenderSession(*engine, *preferences, *data, preview_osl);
  }

  PyObject *capsule = PyCapsule_New(handle.get(), session_capsule_name, session_capsule_destroy);
  if (capsule == nullptr) {
    handle->retire();
    return nullptr;
  }
  sessions_by_engine.emplace(engine, handle.release());
  sessions_live = sessions_by_engine.size();
  return capsule;
}

/** Releasing needs only the session object: retired once, whether or not its engine is still Blender's (a session
 * retired already, by its engine's teardown, releases nothing again). */
static PyObject *free_func(PyObject * /*self*/, PyObject *value)
{
  auto *handle = static_cast<SessionHandle *>(PyCapsule_GetPointer(value, session_capsule_name));
  if (handle == nullptr) {
    return nullptr;
  }
  handle->retire();

  Py_RETURN_NONE;
}

static PyObject *sessions_destroyed_func(PyObject * /*self*/, PyObject * /*args*/)
{
  return PyLong_FromLong(sessions_destroyed_count);
}

static PyObject *render_func(PyObject * /*self*/, PyObject *args)
{
  PyObject *pysession;
  PyObject *pydepsgraph;

  if (!PyArg_ParseTuple(args,
                        "O" /* `session` */
                        "O" /* `depsgraph` */,
                        &pysession,
                        &pydepsgraph))
  {
    return nullptr;
  }

  SessionHandle *handle = session_for_use(pysession);
  blender::Depsgraph *b_depsgraph;
  if (handle == nullptr || !rna_arg(pydepsgraph, blender::RNA_Depsgraph, &b_depsgraph) ||
      !session_ready(*handle->session, false, "Rendering"))
  {
    return nullptr;
  }

  handle->begin_use();
  SCOPED_DEFER(handle->end_use());

  /* Allow Blender to execute other Python scripts. */
  Py_BEGIN_ALLOW_THREADS;
  handle->session->render(*b_depsgraph);
  Py_END_ALLOW_THREADS;

  Py_RETURN_NONE;
}

static PyObject *render_frame_finish_func(PyObject * /*self*/, PyObject *args)
{
  PyObject *pysession;

  if (!PyArg_ParseTuple(args, "O" /* `session` */, &pysession)) {
    return nullptr;
  }

  SessionHandle *handle = session_for_use(pysession);
  if (handle == nullptr) {
    return nullptr;
  }
  BlenderSession *session = handle->session;
  if (!session_ready(*session, false, "Finishing a frame") || !session->b_render) {
    if (!PyErr_Occurred()) {
      PyErr_SetString(PyExc_ValueError, "Finishing a frame needs an offline Cycles session");
    }
    return nullptr;
  }

  handle->begin_use();
  SCOPED_DEFER(handle->end_use());

  /* Allow Blender to execute other Python scripts. */
  Py_BEGIN_ALLOW_THREADS;
  session->render_frame_finish();
  Py_END_ALLOW_THREADS;

  Py_RETURN_NONE;
}

static PyObject *draw_func(PyObject * /*self*/, PyObject *args)
{
  PyObject *py_session;
  PyObject *py_graph;
  PyObject *py_screen;
  PyObject *py_space_image;

  if (!PyArg_ParseTuple(args,
                        "O" /* `session` */
                        "O" /* `graph` */
                        "O" /* `screen` */
                        "O" /* `space_image` */,
                        &py_session,
                        &py_graph,
                        &py_screen,
                        &py_space_image))
  {
    return nullptr;
  }

  SessionHandle *handle = session_for_use(py_session);
  blender::ID *b_screen;
  blender::SpaceImage *b_space_image;
  blender::Depsgraph *b_graph_unused;
  if (handle == nullptr || !rna_arg(py_graph, blender::RNA_Depsgraph, &b_graph_unused) ||
      !rna_arg(py_screen, blender::RNA_Screen, &b_screen) ||
      !rna_arg(py_space_image, blender::RNA_SpaceImageEditor, &b_space_image))
  {
    return nullptr;
  }
  BlenderSession *session = handle->session; /* Its draw returns at once while it has no scene yet. */

  handle->begin_use();
  SCOPED_DEFER(handle->end_use());

  /* Release GIL, this is required because draw() can indirectly cause
   * a Python render_stats handler to be run, which can deadlock otherwise. */
  Py_BEGIN_ALLOW_THREADS;
  session->draw(blender::id_cast<blender::bScreen &>(*b_screen), *b_space_image);
  Py_END_ALLOW_THREADS;

  Py_RETURN_NONE;
}

static PyObject *bake_func(PyObject * /*self*/, PyObject *args)
{
  PyObject *pysession;
  PyObject *pydepsgraph;
  PyObject *pyobject;
  const char *pass_type;
  int pass_filter;
  int width;
  int height;

  if (!PyArg_ParseTuple(args,
                        "O" /* `session` */
                        "O" /* `depsgraph` */
                        "O" /* `object` */
                        "s" /* `pass_type` */
                        "i" /* `pass_filter` */
                        "i" /* `width` */
                        "i" /* `height` */,
                        &pysession,
                        &pydepsgraph,
                        &pyobject,
                        &pass_type,
                        &pass_filter,
                        &width,
                        &height))
  {
    return nullptr;
  }

  SessionHandle *handle = session_for_use(pysession);
  blender::Depsgraph *b_depsgraph;
  blender::Object *b_object;
  if (handle == nullptr || !rna_arg(pydepsgraph, blender::RNA_Depsgraph, &b_depsgraph) ||
      !rna_arg(pyobject, blender::RNA_Object, &b_object) ||
      !session_ready(*handle->session, true, "Baking"))
  {
    return nullptr;
  }
  const auto &bake = handle->session->b_engine.bake;
  if (!bake.targets || !bake.pixels || !bake.result) {
    PyErr_SetString(PyExc_ValueError, "Baking with Cycles needs initialized Blender bake targets");
    return nullptr;
  }

  handle->begin_use();
  SCOPED_DEFER(handle->end_use());

  Py_BEGIN_ALLOW_THREADS;
  handle->session->bake(*b_depsgraph, *b_object, pass_type, pass_filter, width, height);
  Py_END_ALLOW_THREADS;

  Py_RETURN_NONE;
}

static PyObject *view_draw_func(PyObject * /*self*/, PyObject *args)
{
  PyObject *pysession;
  PyObject *pygraph;
  PyObject *pyv3d;
  PyObject *pyrv3d;

  if (!PyArg_ParseTuple(args,
                        "O" /* `session` */
                        "O" /* `graph` */
                        "O" /* `v3d` */
                        "O" /* `rv3d` */,
                        &pysession,
                        &pygraph,
                        &pyv3d,
                        &pyrv3d))
  {
    return nullptr;
  }

  SessionHandle *handle = session_for_use(pysession);
  blender::Depsgraph *b_graph_unused;
  blender::View3D *b_v3d;
  blender::RegionView3D *b_rv3d;
  if (handle == nullptr || !rna_arg(pygraph, blender::RNA_Depsgraph, &b_graph_unused) ||
      !rna_arg(pyv3d, blender::RNA_SpaceView3D, &b_v3d) ||
      !rna_arg(pyrv3d, blender::RNA_RegionView3D, &b_rv3d))
  {
    return nullptr;
  }
  BlenderSession *session = handle->session;
  if (!session_ready(*session, false, "Drawing a viewport") || !session->b_rv3d) {
    if (!PyErr_Occurred()) {
      PyErr_SetString(PyExc_ValueError, "Drawing a viewport needs a Cycles viewport session");
    }
    return nullptr;
  }

  int viewport[4];
  blender::GPU_viewport_size_get_i(viewport);

  handle->begin_use();
  SCOPED_DEFER(handle->end_use());

  Py_BEGIN_ALLOW_THREADS;
  session->view_draw(viewport[2], viewport[3]);
  Py_END_ALLOW_THREADS;

  Py_RETURN_NONE;
}

static PyObject *view_pause_func(PyObject * /*self*/, PyObject *args)
{
  PyObject *pysession;
  int pause;

  if (!PyArg_ParseTuple(args, "Op", &pysession, &pause)) {
    return nullptr;
  }

  SessionHandle *handle = session_for_use(pysession);
  if (handle == nullptr) {
    return nullptr;
  }
  BlenderSession *session = handle->session;
  if (!session_ready(*session, false, "Pausing a viewport")) {
    return nullptr;
  }

  handle->begin_use();
  SCOPED_DEFER(handle->end_use());

  Py_BEGIN_ALLOW_THREADS;
  session->view_pause(pause);
  Py_END_ALLOW_THREADS;

  Py_RETURN_NONE;
}

static PyObject *reset_func(PyObject * /*self*/, PyObject *args)
{
  PyObject *pysession;
  PyObject *pydata;
  PyObject *pydepsgraph;

  if (!PyArg_ParseTuple(args,
                        "O" /* `session` */
                        "O" /* `data` */
                        "O" /* `depsgraph` */,
                        &pysession,
                        &pydata,
                        &pydepsgraph))
  {
    return nullptr;
  }

  SessionHandle *handle = session_for_use(pysession);
  blender::Main *b_data;
  blender::Depsgraph *b_depsgraph;
  if (handle == nullptr || !rna_arg(pydata, blender::RNA_BlendData, &b_data) ||
      !rna_arg(pydepsgraph, blender::RNA_Depsgraph, &b_depsgraph))
  {
    return nullptr;
  }
  BlenderSession *session = handle->session;
  if (session->background && session->b_engine.re == nullptr) {
    PyErr_SetString(PyExc_ValueError, "Resetting an offline Cycles session needs an active render engine");
    return nullptr;
  }

  handle->begin_use();
  SCOPED_DEFER(handle->end_use());

  Py_BEGIN_ALLOW_THREADS;
  session->reset_session(*b_data, *b_depsgraph);
  Py_END_ALLOW_THREADS;

  Py_RETURN_NONE;
}

static PyObject *sync_func(PyObject * /*self*/, PyObject *args)
{
  PyObject *pysession;
  PyObject *pydepsgraph;

  if (!PyArg_ParseTuple(args,
                        "O" /* `session` */
                        "O" /* `depsgraph` */,
                        &pysession,
                        &pydepsgraph))
  {
    return nullptr;
  }

  SessionHandle *handle = session_for_use(pysession);
  blender::Depsgraph *b_depsgraph;
  if (handle == nullptr || !rna_arg(pydepsgraph, blender::RNA_Depsgraph, &b_depsgraph)) {
    return nullptr;
  }
  BlenderSession *session = handle->session;
  if (session->b_v3d && !session_ready(*session, true, "Synchronizing a viewport")) {
    return nullptr; /* Offline, it does nothing. */
  }

  handle->begin_use();
  SCOPED_DEFER(handle->end_use());

  Py_BEGIN_ALLOW_THREADS;
  session->synchronize(*b_depsgraph);
  Py_END_ALLOW_THREADS;

  Py_RETURN_NONE;
}

static PyObject *available_devices_func(PyObject * /*self*/, PyObject *args)
{
  const char *type_name;
  if (!PyArg_ParseTuple(args, "s" /* `type_name` */, &type_name)) {
    return nullptr;
  }

  const DeviceType type = Device::type_from_string(type_name);
  /* "NONE" is defined by the add-on, see: `CyclesPreferences.get_device_types`. */
  if ((type == DEVICE_NONE) && (strcmp(type_name, "NONE") != 0)) {
    PyErr_Format(PyExc_ValueError, "Device \"%s\" not known.", type_name);
    return nullptr;
  }

  uint mask = (type == DEVICE_NONE) ? DEVICE_MASK_ALL : DEVICE_MASK(type);
  mask |= DEVICE_MASK_CPU;

  vector<DeviceInfo> devices = Device::available_devices(mask);
  PyObject *ret = PyTuple_New(devices.size());

  for (size_t i = 0; i < devices.size(); i++) {
    const DeviceInfo &device = devices[i];
    const string type_name = Device::string_from_type(device.type);
    PyObject *device_tuple = PyTuple_New(10);
    PyTuple_SET_ITEM(device_tuple, 0, pyunicode_from_string(device.description.c_str()));
    PyTuple_SET_ITEM(device_tuple, 1, pyunicode_from_string(type_name.c_str()));
    PyTuple_SET_ITEM(device_tuple, 2, pyunicode_from_string(device.id.c_str()));
    PyTuple_SET_ITEM(device_tuple, 3, PyBool_FromLong(device.has_peer_memory));
    PyTuple_SET_ITEM(device_tuple, 4, PyBool_FromLong(device.use_hardware_raytracing));
    PyTuple_SET_ITEM(
        device_tuple, 5, PyBool_FromLong(device.denoisers & DENOISER_OPENIMAGEDENOISE));
    PyTuple_SET_ITEM(device_tuple, 6, PyBool_FromLong(device.denoisers & DENOISER_OPTIX));
    PyTuple_SET_ITEM(device_tuple, 7, PyBool_FromLong(device.has_execution_optimization));
    PyTuple_SET_ITEM(device_tuple, 8, PyBool_FromLong(device.meets_driver_requirement));
    PyTuple_SET_ITEM(device_tuple, 9, PyBool_FromLong(device.denoisers & DENOISER_DLSS));
    PyTuple_SET_ITEM(ret, i, device_tuple);
  }

  return ret;
}

#ifdef WITH_OSL

static PyObject *osl_compile_func(PyObject * /*self*/, PyObject *args)
{
  const char *inputfile = nullptr;
  const char *outputfile = nullptr;

  if (!PyArg_ParseTuple(args,
                        "s" /* `inputfile` */
                        "s" /* `outputfile` */,
                        &inputfile,
                        &outputfile))
  {
    return nullptr;
  }

  /* return */
  if (!OSLManager::osl_compile(inputfile, outputfile)) {
    Py_RETURN_FALSE;
  }

  Py_RETURN_TRUE;
}
#endif

static PyObject *system_info_func(PyObject * /*self*/, PyObject * /*value*/)
{
  const string system_info = Device::device_capabilities();
  return pyunicode_from_string(system_info.c_str());
}

static bool image_parse_filepaths(PyObject *pyfilepaths, vector<string> &filepaths)
{
  if (PyUnicode_Check(pyfilepaths)) {
    const char *filepath = PyUnicode_AsUTF8(pyfilepaths);
    filepaths.push_back(filepath);
    return true;
  }

  PyObject *sequence = PySequence_Fast(pyfilepaths,
                                       "File paths must be a string or sequence of strings");
  if (sequence == nullptr) {
    return false;
  }

  for (Py_ssize_t i = 0; i < PySequence_Fast_GET_SIZE(sequence); i++) {
    PyObject *item = PySequence_Fast_GET_ITEM(sequence, i);
    const char *filepath = PyUnicode_AsUTF8(item);
    if (filepath == nullptr) {
      PyErr_SetString(PyExc_ValueError, "File paths must be a string or sequence of strings.");
      Py_DECREF(sequence);
      return false;
    }
    filepaths.push_back(filepath);
  }
  Py_DECREF(sequence);

  return true;
}

static PyObject *denoise_func(PyObject * /*self*/, PyObject *args, PyObject *keywords)
{
  static const char *keyword_list[] = {
      "preferences", "scene", "view_layer", "input", "output", nullptr};
  PyObject *pypreferences;
  PyObject *pyscene;
  PyObject *pyviewlayer;
  PyObject *pyinput;
  PyObject *pyoutput = nullptr;

  if (!PyArg_ParseTupleAndKeywords(args,
                                   keywords,
                                   "O" /* `preferences` */
                                   "O" /* `scene` */
                                   "O" /* `view_layer` */
                                   "O" /* `input` */
                                   "|" /* Optional arguments. */
                                   "O" /* `output` */,
                                   (char **)keyword_list,
                                   &pypreferences,
                                   &pyscene,
                                   &pyviewlayer,
                                   &pyinput,
                                   &pyoutput))
  {
    return nullptr;
  }

  /* Get device specification from preferences and scene. */
  blender::UserDef *b_preferences;
  blender::Scene *b_scene;
  blender::ViewLayer *b_view_layer;
  if (!rna_arg(pypreferences, blender::RNA_Preferences, &b_preferences) ||
      !rna_arg(pyscene, blender::RNA_Scene, &b_scene) ||
      !rna_arg(pyviewlayer, blender::RNA_ViewLayer, &b_view_layer))
  {
    return nullptr;
  }

  DeviceInfo preferences_device;
  const DeviceInfo pathtrace_device = blender_device_info(
      *b_preferences, *b_scene, true, true, preferences_device);

  /* Get denoising parameters from view layer (`b_view_layer`, above). */

  DenoiseParams params = BlenderSync::get_denoise_params(
      *b_scene, b_view_layer, true, preferences_device);
  params.use = true;

  /* Parse file paths list. */
  vector<string> input;
  vector<string> output;

  if (!image_parse_filepaths(pyinput, input)) {
    return nullptr;
  }

  if (pyoutput) {
    if (!image_parse_filepaths(pyoutput, output)) {
      return nullptr;
    }
  }
  else {
    output = input;
  }

  if (input.empty()) {
    PyErr_SetString(PyExc_ValueError, "No input file paths specified.");
    return nullptr;
  }
  if (input.size() != output.size()) {
    PyErr_SetString(PyExc_ValueError, "Number of input and output file paths does not match.");
    return nullptr;
  }

  /* Create denoiser. */
  /* We are using preference device here, because path trace device will be identical to it unless
   * scene is setting CPU render or command line override render device. But both of this options
   * are for render, not for denoising. */
  DenoiserPipeline denoiser(preferences_device, params);
  denoiser.input = input;
  denoiser.output = output;

  /* Run denoiser. */
  if (!denoiser.run()) {
    PyErr_SetString(PyExc_ValueError, denoiser.error.c_str());
    return nullptr;
  }

  Py_RETURN_NONE;
}

static PyObject *merge_func(PyObject * /*self*/, PyObject *args, PyObject *keywords)
{
  static const char *keyword_list[] = {"input", "output", nullptr};
  PyObject *pyinput;
  PyObject *pyoutput = nullptr;

  if (!PyArg_ParseTupleAndKeywords(args,
                                   keywords,
                                   "O" /* `input` */
                                   "O" /* `output` */,
                                   (char **)keyword_list,
                                   &pyinput,
                                   &pyoutput))
  {
    return nullptr;
  }

  /* Parse input list. */
  vector<string> input;
  if (!image_parse_filepaths(pyinput, input)) {
    return nullptr;
  }

  /* Parse output string. */
  if (!PyUnicode_Check(pyoutput)) {
    PyErr_SetString(PyExc_ValueError, "Output must be a string.");
    return nullptr;
  }
  const string output = PyUnicode_AsUTF8(pyoutput);

  /* Merge. */
  ImageMerger merger;
  merger.input = input;
  merger.output = output;

  if (!merger.run()) {
    PyErr_SetString(PyExc_ValueError, merger.error.c_str());
    return nullptr;
  }

  Py_RETURN_NONE;
}

static PyObject *debug_flags_update_func(PyObject * /*self*/, PyObject *args)
{
  PyObject *pyscene;
  if (!PyArg_ParseTuple(args, "O" /* `scene` */, &pyscene)) {
    return nullptr;
  }

  blender::Scene *b_scene;
  if (!rna_arg(pyscene, blender::RNA_Scene, &b_scene)) {
    return nullptr;
  }

  debug_flags_sync_from_scene(*b_scene);

  debug_flags_set = true;

  Py_RETURN_NONE;
}

static PyObject *debug_flags_reset_func(PyObject * /*self*/, PyObject * /*args*/)
{
  debug_flags_reset();
  if (debug_flags_set) {
    debug_flags_set = false;
  }
  Py_RETURN_NONE;
}

static PyObject *enable_print_stats_func(PyObject * /*self*/, PyObject * /*args*/)
{
  BlenderSession::print_render_stats = true;
  Py_RETURN_NONE;
}

static PyObject *reset_devices_func(PyObject * /*self*/, PyObject * /*args*/)
{
  /* Clear cached device discovery lists so newly installed GPU kernel packs activate live. */
  Device::tag_update();
  Py_RETURN_NONE;
}

static PyObject *get_device_types_func(PyObject * /*self*/, PyObject * /*args*/)
{
  const vector<DeviceType> device_types = Device::available_types();
  bool has_cuda = false;
  bool has_optix = false;
  bool has_hip = false;
  bool has_metal = false;
  bool has_oneapi = false;
  bool has_hiprt = false;
  for (const DeviceType device_type : device_types) {
    has_cuda |= (device_type == DEVICE_CUDA);
    has_optix |= (device_type == DEVICE_OPTIX);
    has_hip |= (device_type == DEVICE_HIP);
    has_metal |= (device_type == DEVICE_METAL);
    has_oneapi |= (device_type == DEVICE_ONEAPI);
    has_hiprt |= (device_type == DEVICE_HIPRT);
  }
  PyObject *list = PyTuple_New(6);
  PyTuple_SET_ITEM(list, 0, PyBool_FromLong(has_cuda));
  PyTuple_SET_ITEM(list, 1, PyBool_FromLong(has_optix));
  PyTuple_SET_ITEM(list, 2, PyBool_FromLong(has_hip));
  PyTuple_SET_ITEM(list, 3, PyBool_FromLong(has_metal));
  PyTuple_SET_ITEM(list, 4, PyBool_FromLong(has_oneapi));
  PyTuple_SET_ITEM(list, 5, PyBool_FromLong(has_hiprt));
  return list;
}

static PyObject *set_device_override_func(PyObject * /*self*/, PyObject *arg)
{
  PyObject *override_string = PyObject_Str(arg);
  string override = PyUnicode_AsUTF8(override_string);
  Py_DECREF(override_string);

  bool include_cpu = false;
  const string cpu_suffix = "+CPU";
  if (string_endswith(override, cpu_suffix)) {
    include_cpu = true;
    override = override.substr(0, override.length() - cpu_suffix.length());
  }

  if (override == "CPU") {
    BlenderSession::device_override = DEVICE_MASK_CPU;
  }
  else if (override == "CUDA") {
    BlenderSession::device_override = DEVICE_MASK_CUDA;
  }
  else if (override == "OPTIX") {
    BlenderSession::device_override = DEVICE_MASK_OPTIX;
  }
  else if (override == "HIP") {
    BlenderSession::device_override = DEVICE_MASK_HIP;
  }
  else if (override == "METAL") {
    BlenderSession::device_override = DEVICE_MASK_METAL;
  }
  else if (override == "ONEAPI") {
    BlenderSession::device_override = DEVICE_MASK_ONEAPI;
  }
  else {
    LOG_ERROR << override << " is not a valid Cycles device.";
    Py_RETURN_FALSE;
  }

  if (include_cpu) {
    BlenderSession::device_override = (DeviceTypeMask)(BlenderSession::device_override |
                                                       DEVICE_MASK_CPU);
  }

  Py_RETURN_TRUE;
}

static PyObject *maketx_func(PyObject * /*self*/, PyObject *args, PyObject *keywords)
{
  static const char *keyword_list[] = {
      "filepath", "colorspace", "alpha_type", "cache_dir", nullptr};

  const char *filepath = nullptr;
  const char *colorspace = "auto";
  const char *alpha_type_str = "auto";
  const char *cache_dir = "";

  if (!PyArg_ParseTupleAndKeywords(args,
                                   keywords,
                                   "s" /* `filepath` */
                                   "|" /* Optional arguments. */
                                   "s" /* `colorspace` */
                                   "s" /* `alpha_type` */
                                   "s" /* `cache_dir` */,
                                   (char **)keyword_list,
                                   &filepath,
                                   &colorspace,
                                   &alpha_type_str,
                                   &cache_dir))
  {
    return nullptr;
  }

  /* Alpha type. */
  ImageAlphaType alpha_type;
  if (strcmp(alpha_type_str, "straight") == 0) {
    alpha_type = IMAGE_ALPHA_UNASSOCIATED;
  }
  else if (strcmp(alpha_type_str, "premultiplied") == 0) {
    alpha_type = IMAGE_ALPHA_ASSOCIATED;
  }
  else if (strcmp(alpha_type_str, "channel_packed") == 0) {
    alpha_type = IMAGE_ALPHA_CHANNEL_PACKED;
  }
  else if (strcmp(alpha_type_str, "none") == 0) {
    alpha_type = IMAGE_ALPHA_IGNORE;
  }
  else if (strcmp(alpha_type_str, "auto") == 0) {
    alpha_type = IMAGE_ALPHA_AUTO;
  }
  else {
    PyErr_Format(PyExc_ValueError, "Unknown alpha type: %s", alpha_type_str);
    return nullptr;
  }

  /* Colorspace. */
  const ustring colorspace_ustring = (strcmp(colorspace, "auto") == 0) ? u_colorspace_auto :
                                                                         ustring(colorspace);

  /* Resolve output path, and check if tx file is already up to date. */
  string out_filepath;
  ccl::ImageMetaData out_metadata;
  const bool up_to_date = resolve_tx(filepath,
                                     cache_dir,
                                     colorspace_ustring,
                                     alpha_type,
                                     IMAGE_FORMAT_PLAIN,
                                     out_filepath,
                                     out_metadata);

  if (out_filepath.empty()) {
    LOG_ERROR << "Source image not found: " << filepath;
    PyErr_Format(PyExc_RuntimeError, "Source image not found");
    return nullptr;
  }

  /* Generate tx file if needed. */
  if (!up_to_date) {
    bool ok;
    Py_BEGIN_ALLOW_THREADS;
    ok = make_tx(filepath, out_filepath, colorspace_ustring, alpha_type, IMAGE_FORMAT_PLAIN);
    Py_END_ALLOW_THREADS;

    if (!ok) {
      LOG_ERROR << "Failed to generate tx file";
      PyErr_Format(PyExc_RuntimeError, "Failed to generate tx file");
      return nullptr;
    }
  }

  return pyunicode_from_string(out_filepath.c_str());
}

#ifdef __GNUC__
#  ifdef __clang__
#    pragma clang diagnostic push
#    pragma clang diagnostic ignored "-Wcast-function-type"
#  else
#    pragma GCC diagnostic push
#    pragma GCC diagnostic ignored "-Wcast-function-type"
#  endif
#endif

static PyMethodDef methods[] = {
    {"init", init_func, METH_VARARGS, ""},
    {"exit", exit_func, METH_VARARGS, ""},
    {"create", create_func, METH_VARARGS, ""},
    {"free", free_func, METH_O, ""},
    {"sessions_destroyed", sessions_destroyed_func, METH_NOARGS, ""},
    {"render", render_func, METH_VARARGS, ""},
    {"render_frame_finish", render_frame_finish_func, METH_VARARGS, ""},
    {"draw", draw_func, METH_VARARGS, ""},
    {"bake", bake_func, METH_VARARGS, ""},
    {"view_draw", view_draw_func, METH_VARARGS, ""},
    {"view_pause", view_pause_func, METH_VARARGS, ""},
    {"sync", sync_func, METH_VARARGS, ""},
    {"reset", reset_func, METH_VARARGS, ""},
#ifdef WITH_OSL
    {"osl_compile", osl_compile_func, METH_VARARGS, ""},
#endif
    {"available_devices", available_devices_func, METH_VARARGS, ""},
    {"system_info", system_info_func, METH_NOARGS, ""},

    /* Standalone denoising */
    {"denoise", (PyCFunction)denoise_func, METH_VARARGS | METH_KEYWORDS, ""},
    {"merge", (PyCFunction)merge_func, METH_VARARGS | METH_KEYWORDS, ""},

    /* Debugging routines */
    {"debug_flags_update", debug_flags_update_func, METH_VARARGS, ""},
    {"debug_flags_reset", debug_flags_reset_func, METH_NOARGS, ""},

    /* Statistics. */
    {"enable_print_stats", enable_print_stats_func, METH_NOARGS, ""},

    /* Compute Device selection */
    {"get_device_types", get_device_types_func, METH_VARARGS, ""},
    {"reset_devices", reset_devices_func, METH_NOARGS, ""},
    {"set_device_override", set_device_override_func, METH_O, ""},

    /* Texture cache */
    {"maketx", (PyCFunction)maketx_func, METH_VARARGS | METH_KEYWORDS, ""},

    {nullptr, nullptr, 0, nullptr},
};

#ifdef __GNUC__
#  ifdef __clang__
#    pragma clang diagnostic pop
#  else
#    pragma GCC diagnostic pop
#  endif
#endif

static struct PyModuleDef module = {
    /*m_base*/ PyModuleDef_HEAD_INIT,
    /*m_name*/ "_cycles",
    /*m_doc*/ "Blender cycles render integration",
    /*m_size*/ -1,
    /*m_methods*/ methods,
    /*m_slots*/ nullptr,
    /*m_traverse*/ nullptr,
    /*m_clear*/ nullptr,
    /*m_free*/ nullptr,
};

CCL_NAMESPACE_END

void *blender::CCL_python_module_def()
{
  return &ccl::module;
}

void *blender::CCL_python_module_init()
{
  blender::RE_engine_teardown_register(ccl::engine_torn_down);
  PyObject *mod = PyModule_Create(&ccl::module);

#ifdef WITH_OSL
  /* TODO(sergey): This gives us library we've been linking against.
   *               In theory with dynamic OSL library it might not be
   *               accurate, but there's nothing in OSL API which we
   *               might use to get version in runtime.
   */
  const int curversion = OSL_LIBRARY_VERSION_CODE;
  PyModule_AddObjectRef(mod, "with_osl", Py_True);
  PyModule_AddObject(
      mod,
      "osl_version",
      Py_BuildValue("(iii)", curversion / 10000, (curversion / 100) % 100, curversion % 100));
  PyModule_AddObject(
      mod,
      "osl_version_string",
      PyUnicode_FromFormat(
          "%2d, %2d, %2d", curversion / 10000, (curversion / 100) % 100, curversion % 100));
#else
  PyModule_AddObjectRef(mod, "with_osl", Py_False);
  PyModule_AddStringConstant(mod, "osl_version", "unknown");
  PyModule_AddStringConstant(mod, "osl_version_string", "unknown");
#endif

  if (ccl::guiding_supported()) {
    PyModule_AddObjectRef(mod, "with_path_guiding", Py_True);
  }
  else {
    PyModule_AddObjectRef(mod, "with_path_guiding", Py_False);
  }

#ifdef WITH_EMBREE
  PyModule_AddObjectRef(mod, "with_embree", Py_True);
#else  /* WITH_EMBREE */
  PyModule_AddObjectRef(mod, "with_embree", Py_False);
#endif /* WITH_EMBREE */

#ifdef WITH_EMBREE_GPU
  PyModule_AddObjectRef(mod, "with_embree_gpu", Py_True);
#else  /* WITH_EMBREE_GPU */
  PyModule_AddObjectRef(mod, "with_embree_gpu", Py_False);
#endif /* WITH_EMBREE_GPU */

  if (ccl::openimagedenoise_supported()) {
    PyModule_AddObjectRef(mod, "with_openimagedenoise", Py_True);
  }
  else {
    PyModule_AddObjectRef(mod, "with_openimagedenoise", Py_False);
  }

#ifdef WITH_DLSS
  PyModule_AddObjectRef(mod, "with_dlss", Py_True);
#else
  PyModule_AddObjectRef(mod, "with_dlss", Py_False);
#endif

#ifdef WITH_CYCLES_DEBUG
  PyModule_AddObjectRef(mod, "with_debug", Py_True);
#else  /* WITH_CYCLES_DEBUG */
  PyModule_AddObjectRef(mod, "with_debug", Py_False);
#endif /* WITH_CYCLES_DEBUG */

  return (void *)mod;
}
