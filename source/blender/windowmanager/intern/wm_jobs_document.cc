/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup wm
 *
 * Angelo: which window-manager jobs evaluate the document's scenes, or write its data, on their
 * own thread. One `switch` over every #eWM_JobType with no `default`, compiled with the
 * missing-enumerator warning as an error, so a job type Blender adds does not build until someone
 * decides. Read by `_angelo_jobs.running_scene_jobs` (`bpy_angelo_jobs_work.cc`) and by the scene
 * preview's set-up (`render_preview.cc`); `test_native_scene_jobs.py` reads the switch as text.
 */

#include "WM_api.hh"

namespace blender {

/** The last #eWM_JobType: #WM_jobs_document_evaluating_running asks for every value up to it.
 * `test_native_scene_jobs.py` checks it is still the enum's last enumerator. */
constexpr int LAST_JOB_TYPE = WM_JOB_TYPE_SOUND_MIXDOWN;

#if defined(__clang__)
#  pragma clang diagnostic push
#  pragma clang diagnostic error "-Wswitch"
#elif defined(__GNUC__)
#  pragma GCC diagnostic push
#  pragma GCC diagnostic error "-Wswitch"
#elif defined(_MSC_VER)
#  pragma warning(push)
#  pragma warning(default : 4062)
#  pragma warning(error : 4062)
#endif

/**
 * Whether a job of this type evaluates the document's scene on its own thread (a depsgraph of it,
 * its frames), or writes document data the main thread's evaluation reads. An evaluation on the
 * main thread meanwhile would race it, so the parallel sessions' live view waits, a binding does
 * not settle (`scene_jobs.py`, through `_angelo_jobs.running_scene_jobs`), and a scene preview
 * does not evaluate a graph nobody evaluated yet (`render_preview.cc`). A job that only reads
 * original data (a listing, a texture cache, a proxy build), or that evaluated its own copy before
 * its thread started, does not race one. No `default`: a new type is a build error until it is
 * listed; unsure is true.
 */
bool WM_jobs_type_evaluates_document(const eWM_JobType type)
{
  switch (type) {
    case WM_JOB_TYPE_ANY:
      return false; /* A query wildcard, never a job's own type. */

    /* Files, listings and caches of their own, or the document's data read only. */
    case WM_JOB_TYPE_LOAD_PREVIEW:
    case WM_JOB_TYPE_FILESEL_READDIR:
    case WM_JOB_TYPE_ASSET_LIBRARY_LOAD:
    case WM_JOB_TYPE_ASSET_LIBRARY_GLOBAL_LISTING_LOAD:
    case WM_JOB_TYPE_CLIP_BUILD_PROXY:
    case WM_JOB_TYPE_CLIP_PREFETCH:
    case WM_JOB_TYPE_SEQ_BUILD_PROXY:
    case WM_JOB_TYPE_SEQ_BUILD_PREVIEW:
    case WM_JOB_TYPE_SHADER_COMPILATION:
    case WM_JOB_TYPE_STUDIOLIGHT:
    case WM_JOB_TYPE_FSMENU_BOOKMARK_VALIDATE:
    case WM_JOB_TYPE_SEQ_DRAW_THUMBNAIL:
    case WM_JOB_TYPE_SEQ_DRAG_DROP_PREVIEW:
    case WM_JOB_TYPE_GENERATE_TEXTURE_CACHE:
      return false;
    /* Evaluates its own compositor depsgraph in its init callback, on the main thread; its thread
     * composites that evaluated copy (`node_compositor_job.cc`). */
    case WM_JOB_TYPE_COMPOSITE:
      return false;
    /* Remeshes a copy of the mesh made on the main thread before its thread starts; the result is
     * written on the main thread when it ends (`object_retopology.cc`). */
    case WM_JOB_TYPE_RETOPOLOGY:
      return false;

    /* Material and world previews render copies in their own Main, but scene and pose (action)
     * previews draw, and pose ones evaluate, the view layer's own depsgraph on the job's thread
     * (`render_preview.cc`, `scene_preview_render`, `action_preview_render`). */
    case WM_JOB_TYPE_RENDER_PREVIEW:
      return true;
    /* The bake fills the cache the modifier's evaluation reads (`ocean_bake_exec` sets it
     * first). */
    case WM_JOB_TYPE_OBJECT_SIM_OCEAN:
      return true;
    case WM_JOB_TYPE_RENDER:
    case WM_JOB_TYPE_OBJECT_SIM_FLUID:
    case WM_JOB_TYPE_OBJECT_BAKE_TEXTURE:
    case WM_JOB_TYPE_OBJECT_BAKE:
    case WM_JOB_TYPE_POINTCACHE:
    case WM_JOB_TYPE_DPAINT_BAKE:
    case WM_JOB_TYPE_ALEMBIC_EXPORT:
    case WM_JOB_TYPE_USD_EXPORT:
    case WM_JOB_TYPE_LIGHT_BAKE:
    case WM_JOB_TYPE_LINEART:
    case WM_JOB_TYPE_CALCULATE_SIMULATION_NODES:
    case WM_JOB_TYPE_BAKE_GEOMETRY_NODES:
      return true; /* Evaluate the document's scene, often frame by frame. */
    case WM_JOB_TYPE_ALEMBIC_IMPORT:
    case WM_JOB_TYPE_USD_IMPORT:
    case WM_JOB_TYPE_CLIP_TRACK_MARKERS:
    case WM_JOB_TYPE_CLIP_SOLVE_CAMERA:
    case WM_JOB_TYPE_QUADRIFLOW_REMESH:
    case WM_JOB_TYPE_TRACE_IMAGE:
    case WM_JOB_TYPE_UV_PACK:
      return true; /* Write document data (new objects, tracks, meshes, strokes, UVs). */
    case WM_JOB_TYPE_SOUND_MIXDOWN:
      return true; /* Mixes the scene's own audio scene, which its evaluation updates. */
  }
  /* Not an enumerator (no job is created with one): fail closed. */
  return true;
}

#if defined(__clang__)
#  pragma clang diagnostic pop
#elif defined(__GNUC__)
#  pragma GCC diagnostic pop
#elif defined(_MSC_VER)
#  pragma warning(pop)
#endif

bool WM_jobs_document_evaluating_running(const wmWindowManager *wm)
{
  for (int value = WM_JOB_TYPE_ANY + 1; wm != nullptr && value <= LAST_JOB_TYPE; value++) {
    const eWM_JobType type = eWM_JobType(value);
    if (WM_jobs_type_evaluates_document(type) && WM_jobs_has_running(wm, nullptr, type)) {
      return true;
    }
  }
  return false;
}

}  // namespace blender
