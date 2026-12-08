/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup eduv
 *
 * The UV editor overlay's inspection, one per editor (doc/angelo/uv_inspect.rst, "When it is computed"):
 *
 * - Every redraw compares a key: the editor's settings and the faces it shows (UV Sync Selection, and in its
 *   absence the mesh selection updates), and per object the original object, its edit mesh, its UV map and when
 *   its geometry was last evaluated (#ObjectRuntime::last_update_geometry). Panning, zooming and UV selection
 *   evaluate no geometry, so they cost one comparison.
 * - A new key reads the meshes (main thread) and hashes what was read; the same hash (only 3D positions moved,
 *   say) keeps the result. Otherwise the analysis runs on a worker thread while the editor shows the previous
 *   result. A main-thread timer (#BLI_timer_register) watches the worker and, once it is done, publishes the
 *   result and sends the image editors a redraw notifier, so an idle editor shows it too. Drawing that has no next
 *   redraw (`wait`) analyses in place.
 * - A newer key cancels a worker still making an older result; a cancelled result is never shown.
 * - Results belong to the open document (#current_document): an editor kept across a file load drops the previous
 *   document's result and counts, and a worker of that document is never published.
 * - While a transform runs, a layout whose reading took longer than a frame budget is not read again until it
 *   ends, so dragging UVs on a dense mesh never reads the mesh every frame.
 * - Everything here runs on the main thread; the worker touches only its own snapshot.
 */

#include <atomic>
#include <chrono>
#include <string>
#include <thread>

#include "BLI_map.hh"
#include "BLI_threads.hh"
#include "BLI_timer.hh"

#include "DNA_object_types.h"
#include "DNA_scene_types.h"
#include "DNA_space_types.h"

#include "BKE_editmesh.hh"
#include "BKE_global.hh"
#include "BKE_main.hh"
#include "BKE_object.hh"
#include "BKE_object_types.hh"

#include "DEG_depsgraph_query.hh"

#include "WM_api.hh"
#include "WM_types.hh"

#include "ED_uv_inspect.hh"

#include "uvedit_inspect_intern.hh"

namespace blender::ed::uv_inspect {

static uint64_t current_document();

/** Reading a layout costs this much of a frame at most while a transform runs; slower layouts wait for its end. */
static constexpr double READ_BUDGET_WHILE_MOVING_MS = 4.0;
/** How often the wake-up timer looks at a running worker. */
static constexpr double WORKER_POLL_SECONDS = 0.02;

struct ObjectKey {
  const Object *object = nullptr;
  const void *edit_mesh = nullptr;
  std::string uv_map;
  uint64_t last_update_geometry = 0;

  bool operator==(const ObjectKey &other) const = default;
};

struct Key {
  /** The open document (#current_document): a result never outlives a file load. */
  uint64_t document = 0;
  const Depsgraph *depsgraph = nullptr;
  Vector<ObjectKey> objects;
  Settings settings;
  /** Mesh selection updates, when the editor shows selected faces only (no UV Sync Selection). */
  uint64_t select_updates = 0;

  bool operator==(const Key &other) const = default;
};

struct Job {
  Key key;
  uint64_t hash = 0;
  Array<MeshSnapshot> meshes;
  Array<bool> readable;
  double read_ms = 0.0;
  std::unique_ptr<Result> result;
  std::atomic<bool> done = false;
  std::atomic<bool> cancel = false;
};

struct SpaceCache {
  /* The newest finished result and what it was made from. */
  std::unique_ptr<Result> ready;
  Key ready_key;
  uint64_t ready_hash = 0;
  bool has_ready = false;
  /* The key the editor last asked for (its result may be deferred or being made). */
  Key requested_key;

  std::unique_ptr<Job> job;
  std::thread worker;
  double last_read_ms = 0.0;

  ~SpaceCache()
  {
    if (job) {
      job->cancel = true;
    }
    if (worker.joinable()) {
      worker.join();
    }
  }

  /** Publish the worker's result once it is done (joining it here, and only here). */
  bool collect_finished()
  {
    if (!job || !job->done.load(std::memory_order_acquire)) {
      return false;
    }
    if (worker.joinable()) {
      worker.join();
    }
    std::unique_ptr<Job> finished = std::move(job);
    /* A job asked to stop may still have finished: its layout is outdated either way. So is a job of a document
     * that a file load has since replaced. */
    if (finished->result && !finished->result->cancelled && !finished->cancel.load() &&
        finished->key.document == current_document())
    {
      publish(std::move(finished->result), std::move(finished->key), finished->hash, finished->read_ms);
    }
    return true;
  }

  void publish(std::unique_ptr<Result> result, Key key, const uint64_t hash, const double read_ms)
  {
    ready = std::move(result);
    ready->read_ms = read_ms;
    ready_key = std::move(key);
    ready_hash = hash;
    has_ready = true;
  }

  const Result *ready_or_null() const
  {
    return has_ready ? ready.get() : nullptr;
  }
};

/**
 * The document open now: the session UID of its first scene. A file load (or revert) gives every ID a new session
 * UID, never one used before in this session, so an editor kept across the load (Load UI off) can tell its result
 * belongs to the previous document. Main thread.
 */
static uint64_t current_document()
{
  const Main *bmain = G_MAIN;
  const Scene *scene = bmain ? bmain->scenes.first() : nullptr;
  return scene ? uint64_t(scene->id.session_uid) : 0;
}

static Map<const SpaceImage *, std::unique_ptr<SpaceCache>> &caches()
{
  static Map<const SpaceImage *, std::unique_ptr<SpaceCache>> map;
  return map;
}

static uintptr_t timer_id(const SpaceImage &sima)
{
  return reinterpret_cast<uintptr_t>(&sima) + 1;
}

/** Main thread, from the event loop: publish a finished worker's result and redraw the image editors. */
static double worker_poll(uintptr_t /*uuid*/, void *user_data)
{
  const SpaceImage *sima = static_cast<const SpaceImage *>(user_data);
  std::unique_ptr<SpaceCache> *cache = caches().lookup_ptr(sima);
  if (!cache || !*cache || !(*cache)->job) {
    return -1.0;
  }
  if (!(*cache)->collect_finished()) {
    return WORKER_POLL_SECONDS;
  }
  WM_main_add_notifier(NC_SPACE | ND_SPACE_IMAGE, nullptr);
  return -1.0;
}

/** Make sure a running worker is watched. The timer is persistent: a file load that keeps this editor (Load UI
 * off) must not strand its worker without the redraw that shows its result. #free_space removes it. */
static void ensure_poll(const SpaceImage &sima)
{
  if (!BLI_timer_is_registered(timer_id(sima))) {
    BLI_timer_register(timer_id(sima),
                       worker_poll,
                       const_cast<SpaceImage *>(&sima),
                       nullptr,
                       WORKER_POLL_SECONDS,
                       true);
  }
}

static Key make_key(const SpaceImage &sima,
                    const Scene &scene,
                    const Depsgraph &depsgraph,
                    const Span<Object *> objects)
{
  Key key;
  key.document = current_document();
  key.depsgraph = &depsgraph;
  key.settings = settings_from_space(sima, scene);
  if (!key.settings.uv_sync_select) {
    key.select_updates = BKE_mesh_select_update_count();
  }
  for (Object *ob_eval : objects) {
    const Object *ob_orig = DEG_get_original(ob_eval);
    ObjectKey object_key;
    object_key.object = ob_orig;
    object_key.edit_mesh = ob_orig->type == OB_MESH ?
                               static_cast<const void *>(
                                   BKE_editmesh_from_object(const_cast<Object *>(ob_orig))) :
                               nullptr;
    object_key.uv_map = object_uv_map(*ob_orig, key.settings);
    object_key.last_update_geometry = ob_eval->runtime->last_update_geometry;
    key.objects.append(std::move(object_key));
  }
  return key;
}

const Result *for_space(const SpaceImage &sima,
                        const Scene &scene,
                        const Depsgraph &depsgraph,
                        const Span<Object *> objects,
                        const bool wait,
                        bool &r_pending,
                        bool &r_current)
{
  BLI_assert(BLI_thread_is_main());
  std::unique_ptr<SpaceCache> &cache_ptr = caches().lookup_or_add_default(&sima);
  if (!cache_ptr) {
    cache_ptr = std::make_unique<SpaceCache>();
  }
  SpaceCache &cache = *cache_ptr;
  cache.collect_finished();

  Key key = make_key(sima, scene, depsgraph, objects);
  if (cache.has_ready && cache.ready_key.document != key.document) {
    /* The editor outlived a file load: the previous document's result is never shown or counted. */
    cache.ready.reset();
    cache.has_ready = false;
  }
  cache.requested_key = key;
  if (cache.job && wait) {
    /* No next redraw: let the running worker finish here (its result is published if it is not cancelled). */
    if (cache.worker.joinable()) {
      cache.worker.join();
    }
    cache.collect_finished();
  }
  else if (cache.job && !(cache.job->key == key)) {
    /* An older layout's worker: stop it without waiting. The timer drops its result and redraws, and that redraw
     * starts this layout's worker (one worker at a time). */
    cache.job->cancel = true;
  }
  r_pending = cache.job != nullptr;
  if (cache.job) {
    ensure_poll(sima);
  }
  if (cache.has_ready && cache.ready_key == key) {
    r_current = true;
    return cache.ready.get();
  }
  r_current = false;
  /* No edit mesh (Object Mode, an empty file): nothing to read or analyse, so the empty result is made here at once
   * and no earlier layout's result is drawn or counted meanwhile (an older worker was cancelled above). */
  const bool now = wait || objects.is_empty();
  if (cache.job && !now) {
    return cache.ready_or_null(); /* This key's worker is running; the timer redraws when it is done. */
  }
  if (!now && G.moving && cache.last_read_ms > READ_BUDGET_WHILE_MOVING_MS) {
    return cache.ready_or_null();
  }

  /* Read the meshes now: they may change as soon as this redraw ends. */
  auto job = std::make_unique<Job>();
  const auto start = std::chrono::steady_clock::now();
  job->meshes.reinitialize(objects.size());
  job->readable.reinitialize(objects.size());
  for (const int i : objects.index_range()) {
    Object *ob_orig = DEG_get_original(objects[i]);
    job->readable[i] = read_object(*ob_orig, key.settings, job->meshes[i]);
  }
  job->hash = snapshot_hash(job->meshes);
  job->read_ms = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - start)
                     .count();
  cache.last_read_ms = job->read_ms;

  if (cache.has_ready && job->hash == cache.ready_hash && cache.ready_key.settings == key.settings &&
      cache.ready_key.objects.size() == key.objects.size())
  {
    /* Same layout (geometry changed elsewhere): keep the result. */
    cache.ready_key = std::move(key);
    r_current = true;
    return cache.ready.get();
  }

  job->key = std::move(key);
  if (now) {
    std::unique_ptr<Result> result = analyse(job->meshes, job->readable, job->key.settings, true, nullptr);
    cache.publish(std::move(result), std::move(job->key), job->hash, job->read_ms);
    r_current = true;
    r_pending = false;
    return cache.ready.get();
  }

  Job *job_ptr = job.get();
  cache.job = std::move(job);
  cache.worker = std::thread([job_ptr]() {
    job_ptr->result = analyse(
        job_ptr->meshes, job_ptr->readable, job_ptr->key.settings, true, &job_ptr->cancel);
    job_ptr->done.store(true, std::memory_order_release);
  });
  ensure_poll(sima);
  r_pending = true;
  return cache.ready_or_null();
}

const geometry::UVInspectCounts *counts_for_space(const SpaceImage &sima, bool *r_current)
{
  if (r_current) {
    *r_current = false;
  }
  if (!BLI_thread_is_main()) {
    return nullptr;
  }
  const std::unique_ptr<SpaceCache> *cache_ptr = caches().lookup_ptr(&sima);
  if (!cache_ptr || !*cache_ptr || !(*cache_ptr)->has_ready) {
    return nullptr;
  }
  const SpaceCache &cache = **cache_ptr;
  if (cache.ready_key.document != current_document()) {
    return nullptr; /* The previous document's, until this editor draws again. */
  }
  if (r_current) {
    *r_current = cache.ready_key == cache.requested_key;
  }
  return &cache.ready->counts;
}

void free_space(const SpaceImage &sima)
{
  BLI_timer_unregister(timer_id(sima));
  caches().remove(&sima); /* ~SpaceCache cancels and joins its worker. */
}

}  // namespace blender::ed::uv_inspect
