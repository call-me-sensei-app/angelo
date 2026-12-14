/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup pythonintern
 *
 * This file defines a #PyStructSequence accessed via `bpy.app.handlers`,
 * which exposes various lists that the script author can add callback
 * functions into (called via blenders generic BLI_cb API)
 */

#include "BLI_utildefines.hh"
#include <Python.h>

#include "../generic/python_compat.hh" /* IWYU pragma: keep. */

#include "BKE_callbacks.hh"

#include "RNA_access.hh"

#include "bpy_angelo_fingerprint.hh"
#include "bpy_app_handlers.hh"
#include "bpy_rna.hh"

#include "BPY_extern.hh"
#include "bpy_angelo_guard_confine.hh"

namespace blender {
static uint64_t handler_error_count = 0;

uint64_t BPY_app_handlers_error_count()
{
  return handler_error_count;
}

static bool bpy_app_generic_callback_has_handlers(void *arg);

void bpy_app_generic_callback(Main *main,
                              PointerRNA **pointers,
                              const int pointers_num,
                              void *arg);

static PyTypeObject BlenderAppCbType;

#define FILEPATH_SAVE_ARG \
  "Accepts one argument: " \
  "the file being saved, an empty string for the startup-file."
#define PYDOC_FILEPATH_SAVE_TYPE "\n\n:type: list[Callable[[str], None]]"

#define FILEPATH_LOAD_ARG \
  "Accepts one argument: " \
  "the file being loaded, an empty string for the startup-file."
#define PYDOC_FILEPATH_LOAD_TYPE "\n\n:type: list[Callable[[str], None]]"

#define RENDER_STATS_ARG \
  "Accepts one argument: " \
  "the render progress as a string containing current frame, current sample, render time and " \
  "saving time."
#define PYDOC_RENDER_STATS_TYPE "\n\n:type: list[Callable[[str], None]]"

#define DEPSGRAPH_UPDATE_ARG \
  "Accepts one or two arguments: " \
  "The scene data-block, and optionally the dependency graph being updated"
#define PYDOC_DEPSGRAPH_UPDATE_TYPE \
  "\n\n:type: list[" \
  "Callable[[bpy.types.Scene, bpy.types.Depsgraph], None] | " \
  "Callable[[bpy.types.Scene], None]" \
  "]"

#define RENDER_ARG \
  "Accepts one argument: " \
  "the scene data-block being rendered"
#define PYDOC_RENDER_TYPE "\n\n:type: list[Callable[[bpy.types.Scene], None]]"

#define OBJECT_BAKE_ARG \
  "Accepts one argument: " \
  "the object data-block being baked"
#define PYDOC_OBJECT_BAKE_TYPE "\n\n:type: list[Callable[[bpy.types.Object], None]]"

#define COMPOSITE_ARG \
  "Accepts one argument: " \
  "the scene data-block"
#define PYDOC_COMPOSITE_TYPE "\n\n:type: list[Callable[[bpy.types.Scene], None]]"

#define ANNOTATION_ARG \
  "Accepts two arguments: " \
  "the annotation data-block and dependency graph"
#define PYDOC_ANNOTATION_TYPE \
  "\n\n:type: list[Callable[[bpy.types.GreasePencil, bpy.types.Depsgraph], None]]"

#define BLENDIMPORT_ARG \
  "Accepts one argument: " \
  "a BlendImportContext"
#define PYDOC_BLENDIMPORT_TYPE "\n\n:type: list[Callable[[bpy.types.BlendImportContext], None]]"

#define SCENE_ARG \
  "Accepts one argument: " \
  "the scene data-block"
#define PYDOC_SCENE_TYPE "\n\n:type: list[Callable[[bpy.types.Scene], None]]"
#define PYDOC_HANDLER_TYPE_NONE "\n\n:type: list[Callable[[], None]]"
#define PYDOC_HANDLER_TYPE_BOOL "\n\n:type: list[Callable[[bool], None]]"

/**
 * See `BKE_callbacks.hh` #eCbEvent declaration for the policy on naming.
 */
static PyStructSequence_Field app_cb_info_fields[] = {
    {"frame_change_pre",
     "Called when a frame change is triggered for playback and rendering, "
     "before any data is evaluated for the new frame. "
     "This makes it possible to change data and relations (for example swap an object "
     "to another mesh) for the new frame. Note that this handler is **not** to be used as 'before "
     "the frame changes' event. The dependency graph is not available in this handler, as data "
     "and relations may have been altered and the dependency graph has not yet been updated for "
     "that. " SCENE_ARG PYDOC_SCENE_TYPE},
    {"frame_change_post",
     "Called after frame change for playback and rendering, after the data has been evaluated "
     "for the new frame. " DEPSGRAPH_UPDATE_ARG PYDOC_DEPSGRAPH_UPDATE_TYPE},
    {"render_pre", "on render (before). " RENDER_ARG PYDOC_RENDER_TYPE},
    {"render_post", "on render (after). " RENDER_ARG PYDOC_RENDER_TYPE},
    {"render_write",
     "on writing a render frame (directly after the frame is written). " RENDER_ARG
         PYDOC_RENDER_TYPE},
    {"render_stats", "on printing render statistics. " RENDER_STATS_ARG PYDOC_RENDER_STATS_TYPE},
    {"render_init", "on initialization of a render job. " RENDER_ARG PYDOC_RENDER_TYPE},
    {"render_complete", "on completion of render job. " RENDER_ARG PYDOC_RENDER_TYPE},
    {"render_cancel", "on canceling a render job. " RENDER_ARG PYDOC_RENDER_TYPE},

    {"load_pre",
     "on loading a new blend file (before). " FILEPATH_LOAD_ARG PYDOC_FILEPATH_LOAD_TYPE},
    {"load_post",
     "on loading a new blend file (after). " FILEPATH_LOAD_ARG PYDOC_FILEPATH_LOAD_TYPE},
    {"load_post_fail",
     "on failure to load a new blend file (after). " FILEPATH_LOAD_ARG PYDOC_FILEPATH_LOAD_TYPE},

    {"save_pre", "on saving a blend file (before). " FILEPATH_SAVE_ARG PYDOC_FILEPATH_SAVE_TYPE},
    {"save_post", "on saving a blend file (after). " FILEPATH_SAVE_ARG PYDOC_FILEPATH_SAVE_TYPE},
    {"save_post_fail",
     "on failure to save a blend file (after). " FILEPATH_SAVE_ARG PYDOC_FILEPATH_SAVE_TYPE},

    {"undo_pre", "on loading an undo step (before). " SCENE_ARG PYDOC_SCENE_TYPE},
    {"undo_post", "on loading an undo step (after). " SCENE_ARG PYDOC_SCENE_TYPE},
    {"redo_pre", "on loading a redo step (before). " SCENE_ARG PYDOC_SCENE_TYPE},
    {"redo_post", "on loading a redo step (after). " SCENE_ARG PYDOC_SCENE_TYPE},
    {"depsgraph_update_pre",
     "on depsgraph update (pre). " DEPSGRAPH_UPDATE_ARG PYDOC_DEPSGRAPH_UPDATE_TYPE},
    {"depsgraph_update_post",
     "on depsgraph update (post). " DEPSGRAPH_UPDATE_ARG PYDOC_DEPSGRAPH_UPDATE_TYPE},
    {"version_update", "on ending the versioning code" PYDOC_HANDLER_TYPE_NONE},
    {"load_factory_preferences_post",
     "on loading factory preferences (after)" PYDOC_HANDLER_TYPE_NONE},
    {"load_factory_startup_post", "on loading factory startup (after)" PYDOC_HANDLER_TYPE_NONE},
    {"xr_session_start_pre", "on starting an xr session (before)" PYDOC_HANDLER_TYPE_NONE},
    {"annotation_pre", "on drawing an annotation (before). " ANNOTATION_ARG PYDOC_ANNOTATION_TYPE},
    {"annotation_post", "on drawing an annotation (after). " ANNOTATION_ARG PYDOC_ANNOTATION_TYPE},
    {"object_bake_pre", "before starting a bake job. " OBJECT_BAKE_ARG PYDOC_OBJECT_BAKE_TYPE},
    {"object_bake_complete",
     "on completing a bake job; will be called in the main "
     "thread. " OBJECT_BAKE_ARG PYDOC_OBJECT_BAKE_TYPE},
    {"object_bake_cancel",
     "on canceling a bake job; will be called in the main "
     "thread. " OBJECT_BAKE_ARG PYDOC_OBJECT_BAKE_TYPE},
    {"composite_pre",
     "on a compositing background job (before). " COMPOSITE_ARG PYDOC_COMPOSITE_TYPE},
    {"composite_post",
     "on a compositing background job (after). " COMPOSITE_ARG PYDOC_COMPOSITE_TYPE},
    {"composite_cancel",
     "on a compositing background job (cancel). " COMPOSITE_ARG PYDOC_COMPOSITE_TYPE},
    {"animation_playback_pre",
     "on starting animation playback. " DEPSGRAPH_UPDATE_ARG PYDOC_DEPSGRAPH_UPDATE_TYPE},
    {"animation_playback_post",
     "on ending animation playback. " DEPSGRAPH_UPDATE_ARG PYDOC_DEPSGRAPH_UPDATE_TYPE},
    {"translation_update_post", "on translation settings update" PYDOC_HANDLER_TYPE_NONE},
    /* NOTE(@ideasman42): This avoids bad-level calls into BPY API
     * but should not be considered part of the public Python API.
     * If there is a compelling reason to make these public, the leading `_` can be removed. */
    {"_extension_repos_update_pre", "on changes to extension repos (before)"},
    {"_extension_repos_update_post", "on changes to extension repos (after)"},
    {"_extension_repos_sync", "on creating or synchronizing the active repository"},
    {"_extension_repos_files_clear",
     "remove files from the repository directory (uses as a string argument)"},
    {"blend_import_pre",
     "on linking or appending data (before). " BLENDIMPORT_ARG PYDOC_BLENDIMPORT_TYPE},
    {"blend_import_post",
     "on linking or appending data (after). " BLENDIMPORT_ARG PYDOC_BLENDIMPORT_TYPE},
    {"exit_pre",
     "just before Blender shuts down, while all data is still valid. "
     "Accepts one boolean argument. True indicates either that a user has been using Blender and "
     "exited, or that Blender is exiting in a circumstance that should be treated as if that were "
     "the case. False indicates that Blender is running in background mode, or is exiting due to "
     "failed command line arguments, etc." PYDOC_HANDLER_TYPE_BOOL},

/* sets the permanent tag */
#define APP_CB_OTHER_FIELDS 1
    {"persistent",
     "Function decorator for callback functions not to be removed when loading new files"
     "\n\n:type: type"},

    {nullptr},
};

static PyStructSequence_Desc app_cb_info_desc = {
    /*name*/ "bpy.app.handlers",
    /*doc*/ ".. include:: include__bpy_app_handlers.rst\n",
    /*fields*/ app_cb_info_fields,
    /*n_in_sequence*/ ARRAY_SIZE(app_cb_info_fields) - 1,
};

#if 0
#  if (BKE_CB_EVT_TOT != ARRAY_SIZE(app_cb_info_fields))
#    error "Callbacks are out of sync"
#  endif
#endif

/* -------------------------------------------------------------------- */
/** \name Permanent Tagging Code
 * \{ */

#define PERMINENT_CB_ID "_bpy_persistent"

static PyObject *bpy_app_handlers_persistent_new(PyTypeObject * /*type*/,
                                                 PyObject *args,
                                                 PyObject * /*kwds*/)
{
  PyObject *value;

  if (!PyArg_ParseTuple(args,
                        "O" /* `func` */
                        ":bpy.app.handlers.persistent",
                        &value))
  {
    return nullptr;
  }

  if (PyFunction_Check(value)) {
    PyObject **dict_ptr = _PyObject_GetDictPtr(value);
    if (dict_ptr == nullptr) {
      PyErr_SetString(PyExc_ValueError,
                      "bpy.app.handlers.persistent wasn't able to "
                      "get the dictionary from the function passed");
      return nullptr;
    }

    /* set id */
    if (*dict_ptr == nullptr) {
      *dict_ptr = PyDict_New();
    }

    PyDict_SetItemString(*dict_ptr, PERMINENT_CB_ID, Py_None);

    Py_INCREF(value);
    return value;
  }

  PyErr_SetString(PyExc_ValueError, "bpy.app.handlers.persistent expected a function");
  return nullptr;
}

/** Dummy type because decorators can't be a #PyCFunction. */
static PyTypeObject BPyPersistent_Type = {
#if defined(_MSC_VER)
    /*ob_base*/ PyVarObject_HEAD_INIT(nullptr, 0)
#else
    /*ob_base*/ PyVarObject_HEAD_INIT(&PyType_Type, 0)
#endif
    /*tp_name*/ "persistent",
    /*tp_basicsize*/ 0,
    /*tp_itemsize*/ 0,
    /*tp_dealloc*/ nullptr,
    /*tp_vectorcall_offset*/ 0,
    /*tp_getattr*/ nullptr,
    /*tp_setattr*/ nullptr,
    /*tp_as_async*/ nullptr,
    /*tp_repr*/ nullptr,
    /*tp_as_number*/ nullptr,
    /*tp_as_sequence*/ nullptr,
    /*tp_as_mapping*/ nullptr,
    /*tp_hash*/ nullptr,
    /*tp_call*/ nullptr,
    /*tp_str*/ nullptr,
    /*tp_getattro*/ nullptr,
    /*tp_setattro*/ nullptr,
    /*tp_as_buffer*/ nullptr,
    /*tp_flags*/ Py_TPFLAGS_DEFAULT | Py_TPFLAGS_BASETYPE,
    /*tp_doc*/ nullptr,
    /*tp_traverse*/ nullptr,
    /*tp_clear*/ nullptr,
    /*tp_richcompare*/ nullptr,
    /*tp_weaklistoffset*/ 0,
    /*tp_iter*/ nullptr,
    /*tp_iternext*/ nullptr,
    /*tp_methods*/ nullptr,
    /*tp_members*/ nullptr,
    /*tp_getset*/ nullptr,
    /*tp_base*/ nullptr,
    /*tp_dict*/ nullptr,
    /*tp_descr_get*/ nullptr,
    /*tp_descr_set*/ nullptr,
    /*tp_dictoffset*/ 0,
    /*tp_init*/ nullptr,
    /*tp_alloc*/ nullptr,
    /*tp_new*/ bpy_app_handlers_persistent_new,
    /*tp_free*/ nullptr,
    /*tp_is_gc*/ nullptr,
    /*tp_bases*/ nullptr,
    /*tp_mro*/ nullptr,
    /*tp_cache*/ nullptr,
    /*tp_subclasses*/ nullptr,
    /*tp_weaklist*/ nullptr,
    /*tp_del*/ nullptr,
    /*tp_version_tag*/ 0,
    /*tp_finalize*/ nullptr,
    /*tp_vectorcall*/ nullptr,
};

/** \} */

static PyObject *py_cb_array[BKE_CB_EVT_TOT] = {nullptr};

/* -------------------------------------------------------------------- */
/** \name What Blender Reads of a Handler
 *
 * A confined agent script's handler is held as the confinement's trampoline (doc/angelo/script_confinement.rst):
 * the list keeps the trampoline, so the handler always runs confined, and what Blender reads of the handler (its
 * persistence mark, its argument count) is read from the function the trampoline runs, as stock Blender reads it
 * from the function itself. Reading runs nobody's code.
 * \{ */

/** `item` itself, or the callable it runs when it is a trampoline (borrowed). */
static PyObject *handler_runs(PyObject *item)
{
  PyObject *inner = BPY_angelo_guard_deferred_function(item);
  return inner ? inner : item;
}

/** The function whose persistence mark decides whether `item` survives a file load (borrowed), as stock Blender
 * decides it for what the trampoline runs: that callable, or a bound method's function. */
static PyObject *handler_persistence_function(PyObject *item)
{
  item = handler_runs(item);
  if (PyMethod_Check(item)) {
    if (PyObject *function = PyMethod_GET_FUNCTION(item)) {
      item = function;
    }
  }
  return item;
}

/** Whether `function` carries `bpy.app.handlers.persistent`'s mark. The function's dictionary is walked in its
 * native storage rather than looked up: a lookup compares a colliding key with its own `__eq__`, which would run a
 * confined script's code outside its confinement during a file load (and a dict subclass's overrides are never
 * called either). A string key (a subclass too) counts when its characters are the mark's, compared without calling
 * anything; any other key never counts. */
static bool handler_marked_persistent(PyObject *function)
{
  if (!PyFunction_Check(function)) {
    return false;
  }
  PyObject **dict_ptr = _PyObject_GetDictPtr(function);
  if (dict_ptr == nullptr || *dict_ptr == nullptr || !PyDict_Check(*dict_ptr)) {
    return false;
  }
  PyObject *key;
  Py_ssize_t position = 0;
  while (PyDict_Next(*dict_ptr, &position, &key, nullptr)) {
    if (PyUnicode_Check(key) && PyUnicode_EqualToUTF8(key, PERMINENT_CB_ID)) {
      return true;
    }
  }
  return false;
}

bool BPY_app_handlers_item_persistent(PyObject *item)
{
  return handler_marked_persistent(handler_persistence_function(item));
}

/** \} */

static PyObject *make_app_cb_info()
{
  PyObject *app_cb_info;
  int pos;

  app_cb_info = PyStructSequence_New(&BlenderAppCbType);
  if (app_cb_info == nullptr) {
    return nullptr;
  }

  for (pos = 0; pos < BKE_CB_EVT_TOT; pos++) {
    if (app_cb_info_fields[pos].name == nullptr) {
      Py_FatalError("invalid callback slots 1");
    }
    PyStructSequence_SET_ITEM(app_cb_info, pos, (py_cb_array[pos] = PyList_New(0)));
  }
  if (app_cb_info_fields[pos + APP_CB_OTHER_FIELDS].name != nullptr) {
    Py_FatalError("invalid callback slots 2");
  }

  /* custom function */
  PyStructSequence_SET_ITEM(app_cb_info, pos++, Py_NewRef((PyObject *)&BPyPersistent_Type));

  return app_cb_info;
}

PyObject *BPY_app_handlers_struct()
{
  PyObject *ret;

#if defined(_MSC_VER)
  BPyPersistent_Type.ob_base.ob_base.ob_type = &PyType_Type;
#endif

  if (PyType_Ready(&BPyPersistent_Type) < 0) {
    BLI_assert_msg(0, "error initializing 'bpy.app.handlers.persistent'");
  }

  PyStructSequence_InitType(&BlenderAppCbType, &app_cb_info_desc);

  ret = make_app_cb_info();

  /* prevent user from creating new instances */
  BlenderAppCbType.tp_init = nullptr;
  BlenderAppCbType.tp_new = nullptr;
  /* Without this we can't do `set(sys.modules)` #29635. */
  BlenderAppCbType.tp_hash = reinterpret_cast<hashfunc>(Py_HashPointer);

  /* assign the C callbacks */
  if (ret) {
    static bCallbackFuncStore funcstore_array[BKE_CB_EVT_TOT] = {{nullptr}};
    bCallbackFuncStore *funcstore;
    int pos = 0;

    for (pos = 0; pos < BKE_CB_EVT_TOT; pos++) {
      funcstore = &funcstore_array[pos];
      funcstore->func = bpy_app_generic_callback;
      funcstore->alloc = 0;
      funcstore->checkpoint_python_dispatch = true;
      funcstore->has_handlers = bpy_app_generic_callback_has_handlers;
      funcstore->arg = POINTER_FROM_INT(pos);
      BKE_callback_add(funcstore, eCbEvent(pos));
    }
  }

  return ret;
}

void BPY_app_handlers_reset(const bool do_all)
{
  PyGILState_STATE gilstate = PyGILState_Ensure();
  int pos = 0;

  if (do_all) {
    for (pos = 0; pos < BKE_CB_EVT_TOT; pos++) {
      /* clear list */
      PyList_SetSlice(py_cb_array[pos], 0, PY_SSIZE_T_MAX, nullptr);
    }
  }
  else {
    for (pos = 0; pos < BKE_CB_EVT_TOT; pos++) {
      /* clear only items without PERMINENT_CB_ID */
      PyObject *ls = py_cb_array[pos];
      Py_ssize_t i;

      for (i = PyList_GET_SIZE(ls) - 1; i >= 0; i--) {
        /* The entry stays as it is (a trampoline stays a trampoline); only its mark is read. */
        PyObject *item = PyList_GET_ITEM(ls, i);

        if (handler_marked_persistent(handler_persistence_function(item))) {
          /* keep */
        }
        else {
          /* remove */
          // PySequence_DelItem(ls, i); /* more obvious but slower */
          PyList_SetSlice(ls, i, i + 1, nullptr);
        }
      }
    }
  }

  PyGILState_Release(gilstate);
}

static PyObject *choose_arguments(PyObject *func, PyObject *args_all, PyObject *args_single)
{
  /* A trampoline's function decides, as the function itself would; the call still goes through the trampoline. */
  func = handler_runs(func);
  if (!PyFunction_Check(func)) {
    return args_all;
  }
  PyCodeObject *code = reinterpret_cast<PyCodeObject *>(PyFunction_GetCode(func));
  if (code->co_argcount == 1) {
    return args_single;
  }
  return args_all;
}

static bool bpy_app_generic_callback_has_handlers(void *arg)
{
  if (!Py_IsInitialized() || !PyGILState_Check()) {
    /* Fail closed when this thread does not already hold the Python GIL (e.g., render/compositor
     * worker threads or unlocked C++ callers) so we never read `PyList_GET_SIZE` without the GIL
     * and never block acquiring it on an emptiness probe. */
    return true;
  }
  const int cb_index = POINTER_AS_INT(arg);
  PyObject *cb_list = py_cb_array[cb_index];
  return cb_list != nullptr && PyList_GET_SIZE(cb_list) != 0;
}

/* the actual callback - not necessarily called from py */
void bpy_app_generic_callback(Main *main,
                              PointerRNA **pointers,
                              const int pointers_num,
                              void *arg)
{
  const int cb_index = POINTER_AS_INT(arg);
  PyObject *cb_list = py_cb_array[cb_index];
  /* NOTE: check without the GIL as an early exit since there are usually no handlers,
   * acquiring it every time adds overhead. The size is read again once the GIL is held. */
  if (PyList_GET_SIZE(cb_list) != 0) {
    const PyGILState_STATE gilstate = PyGILState_Ensure();
    const ScopedAngeloProgramReadPause program_reads;

    const int num_arguments = 2;
    PyObject *args_all = PyTuple_New(num_arguments); /* save python creating each call */
    PyObject *args_single = PyTuple_New(1);

    /* setup arguments */
    for (int i = 0; i < pointers_num; ++i) {
      PyTuple_SET_ITEM(
          args_all, i, pyrna_struct_CreatePyObject_with_primitive_support(pointers[i]));
    }
    for (int i = pointers_num; i < num_arguments; ++i) {
      PyTuple_SET_ITEM(args_all, i, Py_NewRef(Py_None));
    }

    if (pointers_num == 0) {
      PyTuple_SET_ITEM(args_single, 0, Py_NewRef(Py_None));
    }
    else {
      PyTuple_SET_ITEM(
          args_single, 0, pyrna_struct_CreatePyObject_with_primitive_support(pointers[0]));
    }

    /* Iterate the list and run the callbacks
     * NOTE: the list size is checked after each call since the scripts may remove themselves. */
    Py_ssize_t cb_list_num = PyList_GET_SIZE(cb_list);
    for (Py_ssize_t pos = 0; pos < cb_list_num; pos++) {
      PyObject *func = PyList_GET_ITEM(cb_list, pos);
      PyObject *args = choose_arguments(func, args_all, args_single);
      PyObject *ret;
      {
        ScopedCheckpointCallback callback(main);
        ret = PyObject_Call(func, args, nullptr);
      }
      if (ret == nullptr) {
        handler_error_count++;
        /* Don't set last system variables because they might cause some
         * dangling pointers to external render engines (when exception
         * happens during rendering) which will break logic of render pipeline
         * which expects to be the only user of render engine when rendering
         * is finished. */

        /* Note the handler called, the exception itself typically has the function name. */
        PySys_WriteStderr(
            "Error in bpy.app.handlers.%s[%d]:\n", app_cb_info_fields[cb_index].name, int(pos));
        PyErr_PrintEx(0);
      }
      else {
        Py_DECREF(ret);
      }

      /* Only support removing itself, anything else is impractical to support.
       * Furthermore it's bad practice and should not be needed.
       *
       * Script authors removing other handlers get undefined behavior (although it won't crash).
       *
       * NOTE: changes that keep the list size aren't detected, so a handler that removes itself
       * and appends a handler skips the next handler, accept this limitation. */
      const Py_ssize_t cb_list_num_next = PyList_GET_SIZE(cb_list);
      if (cb_list_num != cb_list_num_next) [[unlikely]] {
        if (cb_list_num_next + 1 == cb_list_num) {
          /* When a later handler was removed, the handler is still at `pos`. */
          if (!((pos < cb_list_num_next) && (PyList_GET_ITEM(cb_list, pos) == func))) {
            pos--;
          }
        }
        else if (cb_list_num_next < cb_list_num) {
          /* Removed more than one. */
          PySys_WriteStderr(
              "Warning in bpy.app.handlers.%s[%d]:\n"
              "Handlers must only ever remove themselves!\n",
              app_cb_info_fields[cb_index].name,
              int(pos));
        }
        /* Appending is supported. */
        cb_list_num = cb_list_num_next;
      }
    }

    Py_DECREF(args_all);
    Py_DECREF(args_single);

    PyGILState_Release(gilstate);
  }
}

}  // namespace blender
