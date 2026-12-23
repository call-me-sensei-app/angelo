/* SPDX-FileCopyrightText: 2004 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup edobj
 */

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cmath>
#include <condition_variable>
#include <cstdlib>
#include <memory>
#include <mutex>
#include <optional>
#include <sstream>
#include <sys/stat.h>

#include "MEM_guardedalloc.h"

#include "DNA_material_types.h"
#include "DNA_mesh_types.h"
#include "DNA_meshdata_types.h"
#include "DNA_modifier_types.h"
#include "DNA_object_types.h"
#include "DNA_windowmanager_types.h"

#include "RNA_access.hh"
#include "RNA_define.hh"
#include "RNA_enum_types.hh"

#include "BLI_angelo_writers.hh"
#include "BLI_listbase.hh"
#include "BLI_map.hh"
#include "BLI_math_geom_c.hh"
#include "BLI_math_matrix_c.hh"
#include "BLI_math_vector_c.hh"
#include "BLI_path_utils.hh"
#include "BLI_array.hh"
#include "BLI_math_vector_types.hh"
#include "BLI_set.hh"
#include "BLI_string.hh"
#include "BLI_string_ref.hh"
#include "BLI_string_utf8.hh"
#include "BLI_task.hh"
#include "BLI_threads.hh"
#include "BLI_time.hh"

#include "CLG_log.h"

#include "BLT_translation.hh"

#include "BKE_attribute.h"
#include "BKE_angelo_free_watch.hh"
#include "BKE_attribute.hh"
#include "BKE_angelo_job_deadline.hh"
#include "BKE_callbacks.hh"
#include "BKE_context.hh"
#include "BKE_editmesh.hh"
#include "BKE_global.hh"
#include "BKE_idprop.hh"
#include "BKE_image.hh"
#include "BKE_image_format.hh"
#include "BKE_image_gpu.hh"
#include "BKE_layer.hh"
#include "BKE_lib_id.hh"
#include "BKE_lib_query.hh"
#include "BKE_main.hh"
#include "BKE_material.hh"
#include "BKE_mesh.hh"
#include "BKE_modifier.hh"
#include "BKE_node.hh"
#include "BKE_node_runtime.hh"
#include "BKE_object.hh"
#include "BKE_angelo_writer_inputs.hh"
#include "BKE_report.hh"
#include "BKE_scene.hh"
#include "BKE_screen.hh"

#include "DEG_depsgraph.hh"
#include "DEG_depsgraph_build.hh"
#include "DEG_depsgraph_query.hh"

#include "RE_engine.h"
#include "RE_texture_margin.h"
#include "RE_pipeline.h"

#include "IMB_colormanagement.hh"
#include "IMB_imbuf.hh"
#include "IMB_imbuf_types.hh"
#include "IMB_partial_update.hh"

#include "WM_api.hh"
#include "WM_types.hh"

#include "ED_mesh.hh"
#include "ED_object.hh"
#include "ED_render.hh"
#include "ED_screen.hh"
#include "ED_uvedit.hh"

#include "object_intern.hh"

#ifdef WITH_PYTHON
#  include "BPY_extern.hh"
#endif

namespace blender::ed::object {

/* prototypes */
static void bake_set_props(wmOperator *op, Scene *scene);

/** Angelo: one pass of a multi-pass bake (`angelo_passes`): its type, its filter and the image it is baked into. A
 * coverage pass (`COVERAGE`) is baked by no engine: its image gets 1 at every texel the bake's own passes take a
 * result for (the target's texels, or those whose rays hit a source when baking from them) and 0 elsewhere, written
 * as the passes are, margin included: the texels these passes cover, whatever their alpha holds. */
enum class AngeloPassKind { Standard, Aov, LowPosition, LowNormal };

struct AngeloBakePass {
  eScenePassType pass_type;
  int pass_filter;
  Image *image;
  uint32_t image_uid;
  bool coverage = false;
  /* A coverage pass written without the margin (`COVERAGE<tab>HITS<tab>image`): the texels whose result the bake
   * took, the margin never extending them (in high to low a texel whose rays missed is outside the writer's mask,
   * so the margin fills it from its hit neighbours). */
  bool hits = false;
  /* Angelo: single-session multi-AOV passes (AOV) and direct C++ low-poly geometry passes (LOW_POSITION, LOW_NORMAL). */
  AngeloPassKind kind = AngeloPassKind::Standard;
  std::string aov_name;
};

struct AngeloImageBaseline {
  uint32_t uid;
  std::pair<uint64_t, uint64_t> revisions;
  bool destination = false;
  bool written = false;
  bool refused = false;
};

struct AngeloPendingTile {
  BakeImage destination;
  std::unique_ptr<ImBuf, decltype(&IMB_freeImBuf)> pixels{nullptr, IMB_freeImBuf};
  bool clear = false;
};
using AngeloPendingTiles = Map<std::pair<uint32_t, int>, AngeloPendingTile>;

enum class BakeInputState { Current, Changed, Interrupted };

static constexpr const char *BAKE_INPUTS_CHANGED =
    "The bake's inputs changed while it was running. Start the bake again.";
static constexpr const char *BAKE_INPUTS_INTERRUPTED =
    "Angelo stopped the bake before an input was removed, remapped or copied.";

struct BakeSceneSettings {
  const Scene *scene;
  int frame;
  float subframe;
  std::string engine;
  std::unique_ptr<IDProperty, void (*)(IDProperty *)> properties;
};

struct BakeInputWatch {
  Main *main;
  Scene *scene;
  uint32_t scene_uid;
  /* Native jobs may be queued. A texture set owns a watch even between native jobs. */
  wmWindowManager *wm = nullptr;
  const void *native_run = nullptr;
  uint32_t modal_id = 0;
  std::string job;
  std::shared_ptr<BakeInputWatch> texture_set;
  std::atomic<BakeInputState> state{BakeInputState::Current};
  /* Only the main thread records the reason delivered to the owning Python job. */
  BakeInputState refusal = BakeInputState::Current;
  std::atomic<bool> cancelled{false};
  bool single_bake = false;
  std::atomic<bool> committed{false};
  /* Test seam (--enable-event-simulate): pause a committed single-image worker after publishing
   * and releasing the main-thread lock, before bake_startjob returns and marks the wmJob ready. */
  std::atomic<bool> hold_after_commit{false};
  bool staging = false;
  bool restored_for_copy = false;
  bool building_graph = false;
  /* Runs that stage changes on their inputs or belong to a texture set. Only these refuse to publish
   * after an input changed and restore or drain before a copy. A plain bake (the stock Bake button)
   * keeps Blender's behaviour: after its graph is built, edits cannot change its result and copies
   * only read originals, so only frees and remaps of held data drain it. */
  bool guards_inputs = false;
  Map<const ID *, uint32_t> ids;
  Map<const ViewLayer *, SessionUID> layers;

  /* Image painting and some Cycles properties have no immediate depsgraph tag. Only the set's
   * original inputs are snapshotted here. Its own scratch images have the destination checks. */
  Map<Image *, std::pair<uint64_t, uint64_t>> images;
  Vector<AngeloImageBaseline> destinations;
  /* Material UID and node identifier for the live subdata this job staged. */
  Set<std::pair<uint32_t, int>> staged_nodes;
  Vector<BakeSceneSettings> settings;
};

static CLG_LogRef LOG_BAKE_INPUTS = {"angelo.bake.inputs"};
static std::mutex bake_inputs_mutex;
static std::condition_variable bake_inputs_cv;
static Vector<std::shared_ptr<BakeInputWatch>, 4> bake_inputs;
static uint32_t bake_modal_id = 0;
static std::atomic<AngeloBakeCopyRestoreFn> bake_copy_restorer{nullptr};
/* A refresh is a depsgraph tag for an already verified write. Other jobs still see it. */
static thread_local const BakeInputWatch *bake_refreshing_watch = nullptr;
static thread_local const ID *bake_refreshing_image = nullptr;

void angelo_bake_inputs_set_copy_restorer(AngeloBakeCopyRestoreFn fn)
{
  bake_copy_restorer.store(fn, std::memory_order_release);
}

void angelo_bake_inputs_exit()
{
  std::scoped_lock lock(bake_inputs_mutex);
  bake_inputs.clear();
}

static bool bake_owns_worker(const BakeInputWatch &watch)
{
  return watch.wm &&
         WM_jobs_customdata_from_type(watch.wm, watch.scene, WM_JOB_TYPE_OBJECT_BAKE) ==
             watch.native_run;
}

static void bake_hold_links(BakeInputWatch &watch, ID *root)
{
  Vector<ID *, 32> pending{root};
  while (!pending.is_empty()) {
    ID *id = pending.pop_last();
    if (!id || !watch.ids.add(id, id->session_uid)) {
      continue;
    }
    if (id->id_type() == ID_SCE) {
      const Scene *scene = id_cast<Scene *>(id);
      for (const ViewLayer &layer : scene->view_layers) {
        watch.layers.add_overwrite(&layer, layer.runtime->lifetime);
      }
    }
    if (id->lib) {
      pending.append(&id->lib->id);
    }
    BKE_library_foreach_ID_link(
        watch.main,
        id,
        [](LibraryIDLinkCallbackData *data) -> int {
          if (!(data->cb_flag & IDWALK_CB_LOOPBACK)) {
            static_cast<Vector<ID *, 32> *>(data->user_data)->append(*data->id_pointer);
          }
          return IDWALK_RET_NOP;
        },
        &pending,
        IDWALK_READONLY);
  }
}

static bool bake_holds_id(const BakeInputWatch &watch, const Main *bmain, const ID &id)
{
  if (bmain && watch.main != bmain) {
    return false;
  }
  const uint32_t *uid = watch.ids.lookup_ptr(&id);
  return uid && *uid == id.session_uid;
}

static bool bake_may_read_id(const BakeInputWatch &watch, const Main *bmain, const ID &id)
{
  /* Evaluation also syncs Main's view layers and can rebuild relations. Until that finishes it
   * can visit originals beyond the initial graph. A changed input may also have installed a new
   * dependency during Cycles' sync. Drain before removing any candidate while either is true. */
  const bool graph_may_change = watch.wm &&
                                (watch.building_graph || watch.state == BakeInputState::Changed ||
                                 (watch.texture_set &&
                                  watch.texture_set->state == BakeInputState::Changed));
  return bake_holds_id(watch, bmain, id) ||
         (graph_may_change && watch.main == bmain &&
          (id.tag & (ID_TAG_NO_MAIN | ID_TAG_COPIED_ON_EVAL)) == 0);
}

static void bake_inputs_tag(Main *bmain, const ID &id)
{
  /* Evaluators tag data too, including the bake's own image refresh. Artist edits and RNA
   * setters run on the main thread. */
  if (!BLI_thread_is_main()) {
    return;
  }
  std::scoped_lock lock(bake_inputs_mutex);
  for (const auto &watch : bake_inputs) {
    if (!watch->staging && watch->state == BakeInputState::Current &&
        watch->guards_inputs && !watch->committed.load(std::memory_order_acquire) &&
        bake_holds_id(*watch, bmain, id) &&
        !(&id == bake_refreshing_image &&
          (watch.get() == bake_refreshing_watch ||
           (bake_refreshing_watch && watch == bake_refreshing_watch->texture_set))))
    {
      CLOG_INFO(&LOG_BAKE_INPUTS, "Bake inputs changed: update tag on %s", id.name);
      watch->state = BakeInputState::Changed;
    }
  }
}

static void bake_inputs_tag_rename(Main *bmain, const ID &id)
{
  /* Object and collection names can influence evaluation (Cycles Object Info Random, metaballs,
   * dupli seeds, Geometry Nodes Collection Info / Collection Children name ordering, procedural
   * layer names). Other datablock renames are cosmetic and preserve held bake inputs. */
  if (!ELEM(id.id_type(), ID_OB, ID_GR) || !BLI_thread_is_main()) {
    return;
  }
  std::scoped_lock lock(bake_inputs_mutex);
  for (const auto &watch : bake_inputs) {
    if (!watch->staging && watch->state == BakeInputState::Current &&
        watch->guards_inputs && !watch->committed.load(std::memory_order_acquire) &&
        bake_holds_id(*watch, bmain, id) &&
        !(&id == bake_refreshing_image &&
          (watch.get() == bake_refreshing_watch ||
           (bake_refreshing_watch && watch == bake_refreshing_watch->texture_set))))
    {
      CLOG_INFO(&LOG_BAKE_INPUTS, "Bake inputs changed: rename of %s", id.name);
      watch->state = BakeInputState::Changed;
    }
  }
}

static bool bake_inputs_hold_id(Main *bmain, const ID &id)
{
  std::scoped_lock lock(bake_inputs_mutex);
  for (const auto &watch : bake_inputs) {
    if (!watch->staging && watch->state != BakeInputState::Interrupted &&
        bake_may_read_id(*watch, bmain, id))
    {
      return true;
    }
  }
  return false;
}

#ifdef WITH_PYTHON
static Scene *bake_watch_live_scene(const BakeInputWatch &watch)
{
  if (watch.main == nullptr) {
    return nullptr;
  }
  for (Scene &scene : watch.main->scenes) {
    if (&scene == watch.scene && scene.id.session_uid == watch.scene_uid) {
      return &scene;
    }
  }
  return watch.main->scenes.first();
}
#endif

static bool bake_restore_for_copy(const BakeInputWatch &watch)
{
#ifdef WITH_PYTHON
  const AngeloBakeCopyRestoreFn restorer = bake_copy_restorer.load(std::memory_order_acquire);
  if (restorer == nullptr || watch.job.empty()) {
    return false;
  }
  /* Run only the set's restorer directly without operator dispatch or view-layer evaluation.
   * Populate a temporary context with Main, WM and a live Scene so RNA property updates
   * during restoration never read a null or dangling context, and restore the caller's
   * global Python context under the GIL. */
  bContext *C = CTX_create();
  CTX_data_main_set(C, watch.main);
  if (watch.main != nullptr) {
    wmWindowManager *wm = watch.main->wm.first();
    CTX_wm_manager_set(C, wm);
    Scene *scene = bake_watch_live_scene(watch);
    if (wm != nullptr && scene != nullptr) {
      for (wmWindow &win : wm->windows) {
        if (WM_window_get_active_scene(&win) == scene) {
          CTX_wm_window_set(C, &win);
          break;
        }
      }
    }
    if (scene != nullptr) {
      CTX_data_scene_set(C, scene);
    }
  }
  bool restored = false;
  BPY_run_with_temporary_context(C, [&]() { restored = restorer(watch.job.c_str()); });
  CTX_free(C);
  return restored;
#else
  UNUSED_VARS(watch);
  return false;
#endif
}

enum class BakeCopyResult { Ready, Retry, Refused };

template<typename Matches>
static BakeCopyResult bake_interrupt_inputs(const Matches &matches,
                                            const bool copying = false,
                                            ReportList *reports = nullptr)
{
  Vector<std::shared_ptr<BakeInputWatch>, 4> drain, restore;
  bool restored = true;
  {
    std::scoped_lock lock(bake_inputs_mutex);
    for (const auto &watch : bake_inputs) {
      if (watch->staging || !matches(*watch)) {
        continue;
      }
      if (copying && watch->native_run && !watch->wm) {
        /* An exec bake can be reentered by an evaluation callback on this thread. */
        restored = false;
        continue;
      }
      const bool interrupted = watch->state == BakeInputState::Interrupted;
      const bool committed = watch->committed.load(std::memory_order_acquire);
      const bool owner_committed = watch->texture_set &&
                                   watch->texture_set->committed.load(std::memory_order_acquire);
      if (!committed) {
        watch->state = BakeInputState::Interrupted;
        if (!watch->wm && !watch->cancelled) {
          watch->refusal = BakeInputState::Interrupted;
        }
      }
      if (watch->wm && !interrupted) {
        drain.append(watch);
        if (watch->texture_set && !owner_committed) {
          watch->texture_set->state = BakeInputState::Interrupted;
          if (!watch->texture_set->cancelled) {
            watch->texture_set->refusal = BakeInputState::Interrupted;
          }
        }
      }
      if (copying) {
        const auto &owner = watch->wm ? watch->texture_set : watch;
        if (owner && !owner->staging && !owner->restored_for_copy) {
          restore.append_non_duplicates(owner);
        }
      }
    }
    /* Copying a set input between steps or restoring a committed single-image job may still
     * have a worker exiting. Join it before copy recovery inspects worker state or destinations. */
    for (const auto &watch : bake_inputs) {
      if (watch->wm && watch->state != BakeInputState::Interrupted && watch->texture_set &&
          (watch->texture_set->state == BakeInputState::Interrupted ||
           restore.contains(watch->texture_set)))
      {
        watch->state = BakeInputState::Interrupted;
        drain.append(watch);
      }
    }
    for (const auto &watch : drain) {
      watch->hold_after_commit.store(false, std::memory_order_release);
      if (watch->texture_set) {
        watch->texture_set->hold_after_commit.store(false, std::memory_order_release);
      }
    }
    if (!drain.is_empty()) {
      bake_inputs_cv.notify_all();
    }
  }
  for (const auto &watch : drain) {
    if (bake_owns_worker(*watch)) {
      WM_jobs_kill_type(watch->wm, watch->scene, WM_JOB_TYPE_OBJECT_BAKE);
    }
  }
  for (const auto &watch : restore) {
    watch->staging = true;
    watch->restored_for_copy = bake_restore_for_copy(*watch);
    watch->staging = false;
    restored &= watch->restored_for_copy;
  }
  if (!restored) {
    if (reports) {
      BKE_report(reports, RPT_ERROR, "Job recovery is incomplete");
    }
    else {
      WM_global_report(RPT_ERROR, "Job recovery is incomplete");
    }
    return BakeCopyResult::Refused;
  }
  return drain.is_empty() && restore.is_empty() ? BakeCopyResult::Ready : BakeCopyResult::Retry;
}

static bool bake_has_guarding_watch()
{
  std::scoped_lock lock(bake_inputs_mutex);
  for (const auto &watch : bake_inputs) {
    if (watch->guards_inputs && !watch->staging) {
      return true;
    }
  }
  return false;
}

static bool bake_inputs_before_export(bke::id::BakeExportIDs visit_ids,
                                      const Main *bmain,
                                      ReportList *reports)
{
  while (bake_has_guarding_watch()) {
    Vector<const ID *> ids;
    Vector<std::pair<uint32_t, int>> nodes;
    const auto visit_id = [&](const ID &id) { ids.append(&id); };
    const auto visit_node = [&](const ID &owner, int identifier) {
      nodes.append({owner.session_uid, identifier});
    };
    visit_ids({visit_id, visit_node});
    bool temporary_tree = false;
    {
      std::scoped_lock lock(bake_inputs_mutex);
      for (const auto &watch : bake_inputs) {
        if (watch->restored_for_copy && std::any_of(nodes.begin(), nodes.end(), [&](const auto &node) {
              return watch->staged_nodes.contains({node.first, 0});
            }))
        {
          temporary_tree = true;
          break;
        }
      }
    }
    if (temporary_tree) {
      /* The selected group itself was temporary, even if the editor still has it pinned. */
      WM_global_report(RPT_ERROR, "No valid selected data-blocks to copy");
      return false;
    }
    const BakeCopyResult result = bake_interrupt_inputs(
        [&](const BakeInputWatch &watch) {
          return watch.guards_inputs &&
                 (std::any_of(ids.begin(), ids.end(), [&](const ID *id) {
                    return bmain ? bake_may_read_id(watch, bmain, *id) :
                                   bake_holds_id(watch, nullptr, *id);
                  }) ||
                  std::any_of(nodes.begin(), nodes.end(), [&](const auto &node) {
                    return watch.staged_nodes.contains(node) ||
                           watch.staged_nodes.contains({node.first, 0});
                  }));
        },
        true,
        reports);
    if (result != BakeCopyResult::Retry) {
      return result == BakeCopyResult::Ready;
    }
    /* Restoration can expose dependencies that the staged data did not have. */
  }
  return true;
}

static bool bake_inputs_before_id_edit(Main *bmain, const ID &id, const bke::id::BakeInputEdit edit)
{
  const bool copy = edit == bke::id::BakeInputEdit::Copy;
  return bake_interrupt_inputs(
             [&](const BakeInputWatch &watch) {
               return (!copy || watch.guards_inputs) && bake_may_read_id(watch, bmain, id);
             },
             copy) != BakeCopyResult::Refused;
}

static void bake_inputs_before_layer_edit(const ViewLayer &layer, const bke::id::BakeInputEdit edit)
{
  const bool copy = edit == bke::id::BakeInputEdit::Copy;
  bake_interrupt_inputs([&](const BakeInputWatch &watch) {
    const SessionUID *lifetime = watch.layers.lookup_ptr(&layer);
    return (!copy || watch.guards_inputs) && lifetime && *lifetime == layer.runtime->lifetime;
  });
}

static void bake_inputs_after_main_replacement(const Main &bmain)
{
  std::scoped_lock lock(bake_inputs_mutex);
  bool woke = false;
  for (const auto &watch : bake_inputs) {
    if (watch->main != &bmain && watch->hold_after_commit.exchange(false, std::memory_order_acq_rel))
    {
      woke = true;
    }
  }
  bake_inputs.remove_if([&](const auto &watch) { return watch->main != &bmain; });
  if (woke) {
    bake_inputs_cv.notify_all();
  }
  if (bake_inputs.is_empty()) {
    bke::id::bake_input_hooks.store(nullptr, std::memory_order_release);
  }
}

static const bke::id::BakeInputHooks bake_hooks{
    bake_inputs_tag,
    bake_inputs_tag_rename,
    bake_inputs_hold_id,
    bake_inputs_before_id_edit,
    bake_inputs_before_export,
    bake_inputs_before_layer_edit,
    bake_inputs_after_main_replacement};

static void bake_inputs_register(const std::shared_ptr<BakeInputWatch> &watch)
{
  std::scoped_lock lock(bake_inputs_mutex);
  bake_inputs.append(watch);
  bke::id::bake_input_hooks.store(&bake_hooks, std::memory_order_release);
}

static void bake_inputs_unregister(const std::shared_ptr<BakeInputWatch> &watch)
{
  if (!watch) {
    return;
  }
  std::scoped_lock lock(bake_inputs_mutex);
  const bool woke = watch->hold_after_commit.exchange(false, std::memory_order_acq_rel);
  const int64_t index = bake_inputs.first_index_of_try(watch);
  if (index != -1) {
    bake_inputs.remove_and_reorder(index);
  }
  if (woke) {
    bake_inputs_cv.notify_all();
  }
  if (bake_inputs.is_empty()) {
    bke::id::bake_input_hooks.store(nullptr, std::memory_order_release);
  }
}

static std::shared_ptr<BakeInputWatch> bake_find_set(Main *bmain, const std::string &job)
{
  std::scoped_lock lock(bake_inputs_mutex);
  for (const auto &watch : bake_inputs) {
    if (!job.empty() && (!bmain || watch->main == bmain) && watch->job == job) {
      return watch;
    }
  }
  return nullptr;
}

struct BakeAPIRender {
  /* Data to work on. */
  Main *main;
  Scene *scene;
  /** Angelo: #scene's session UID, for the job's free after handlers that may remove the scene. */
  uint32_t angelo_scene_uid = 0;
  ViewLayer *view_layer;
  Object *ob;
  Vector<PointerRNA> selected_objects;

  /* Baking settings. */
  eBakeTarget target;

  eScenePassType pass_type;
  int pass_filter;
  int margin;
  eBakeMarginType margin_type;

  bool is_clear;
  /* Angelo: an Angelo job's bake: its card shows the progress and the outcome (#WM_JOB_QUIET). */
  bool is_quiet;
  /* Angelo: every pass of a multi-pass bake (`angelo_passes`), the first being `pass_type`/`pass_filter`: the texels
   * are found once and every pass bakes in one engine session (#angelo_bake_passes). Empty: one pass, as Blender. */
  Vector<AngeloBakePass> angelo_passes;
  /* A malformed `angelo_passes`: 1 a malformed line, 2 an unknown filter (#angelo_passes_check reports it). */
  int angelo_passes_error;
  /* Each image's margin, found once for every pass of a multi-pass bake (#angelo_bake_passes); null otherwise. */
  Array<TextureMarginReplay> *angelo_margins;
  /* A multi-pass bake's progress: each engine bake's [0, 1] mapped into its slot of the whole batch (one per pass and
   * source, then the writing), so the progress never restarts and a pass's start is a known value. */
  float angelo_progress_base = 0.0f;
  float angelo_progress_span = 1.0f;
  /* Whether every pass of a multi-pass bake baked and was written (#angelo_bake_passes): the outcome its caller
   * reads from the first pass image (#angelo_mark_complete), as an invoked bake's job cannot return one. */
  bool angelo_ok = false;
  /* The inputs were current when the batch was published (under the main-thread lock). Later edits
   * cannot change what was baked, so the end of the job reads this verdict instead of checking again. */
  bool angelo_inputs_committed = false;
  /* Angelo: "Clear Image" already emptied the destinations (a refusal after it says so). */
  bool angelo_cleared = false;
  /* The image named by `angelo_passes`' first line, found even when that line or a later one is refused, so a
   * refused run clears an earlier run's outcome on it (#angelo_mark). */
  Image *angelo_first_image = nullptr;
  /* Its session UID: the outcome mark finds it by UID, never by an address another image may reuse. */
  uint32_t angelo_first_image_uid = 0;
  std::string angelo_passes_error_detail;
  /* Angelo: session UIDs this bake staged and the subset it must shade. Unset leaves shading to Blender;
   * an explicitly empty staged set refuses. */
  bool angelo_materials_given = false;
  Set<uint32_t> angelo_materials;
  Set<uint32_t> angelo_required_materials;
  std::string angelo_input_job;
  std::shared_ptr<BakeInputWatch> inputs;
  Set<uint32_t> angelo_destination_uids;
  /* The caller's own destination, independent of staging. By session UID so a callback can rename it safely.
   * 0 means no destination was specified. */
  uint32_t angelo_image = 0;
  /* Angelo v3.1.0: optional UDIM tile subset filter for incremental dirty-tile baking. */
  Set<int> angelo_tiles;
  bool is_selected_to_active;
  bool is_cage;

  float cage_extrusion;
  float max_ray_distance;
  int normal_space;
  eBakeNormalSwizzle normal_swizzle[3];

  std::string uv_layer;
  char custom_cage[MAX_NAME];
  Object *custom_cage_object = nullptr;

  /* Settings for external image saving. */
  eBakeSaveMode save_mode;
  char filepath[FILE_MAX];
  bool is_automatic_name;
  bool is_split_materials;
  int width;
  int height;
  const char *identifier;

  /* Baking render session. */
  Render *render;

  /* Progress Callbacks. */
  float *progress;
  bool *do_update;

  /* To check for job cancellation. */
  bool *stop;

  /* Operator state. */
  ReportList *reports;
  ScrArea *area;

  /* Angelo: the bake's job (an invoked bake), whose main-thread lock every image write holds
   * (#bake_targets_output_internal); null when the bake runs on the main thread (exec) or in a background Blender. */
  wmJob *angelo_wm_job = nullptr;
  /* Angelo: session UIDs of the images a write refused because they changed or were removed while the bake sampled;
   * the run's scene is marked `angelo_bake_stale` on the main thread once the bake ended (#angelo_mark_stale). */
  Vector<uint32_t> angelo_stale;
  /* Angelo: image identities and revisions at the start of the run, under the same lock as the clear.
   * An evaluated node can retain an image address across deletion. Match its live UID before reading
   * tiles, and advance revisions only for this run's own writes. */
  std::shared_ptr<Map<const ID *, AngeloImageBaseline>> angelo_baseline;
  AngeloPendingTiles *angelo_pending_tiles = nullptr;
  bool angelo_clear_pending = false;
  /* Angelo: original margin_type before tangent-space NORMAL forces R_BAKE_EXTEND, so non-normal AOV/geometry
   * companion passes in a multi-pass bake keep the caller's margin type and replay TextureMarginReplay. */
  eBakeMarginType angelo_pass_margin_type = R_BAKE_EXTEND;
};

/* callbacks */

static void bake_progress_update(void *bjv, float progress)
{
  BakeAPIRender *bj = static_cast<BakeAPIRender *>(bjv);
  progress = bj->angelo_progress_base + bj->angelo_progress_span * progress; /* Angelo: 0 and 1 for one pass. */

  if (bj->progress && *bj->progress != progress) {
    *bj->progress = progress;

    /* make jobs timer to send notifier */
    *(bj->do_update) = true;
  }
}

/** Catch escape key to cancel. */
static wmOperatorStatus bake_modal(bContext * /*C*/, wmOperator *op, const wmEvent *event)
{
  std::scoped_lock lock(bake_inputs_mutex);
  const auto found = std::find_if(bake_inputs.begin(), bake_inputs.end(), [&](const auto &watch) {
    return watch->modal_id == POINTER_AS_UINT(op->customdata) && bake_owns_worker(*watch);
  });
  if (found == bake_inputs.end()) {
    return OPERATOR_FINISHED | OPERATOR_PASS_THROUGH;
  }
  if (event->type == EVT_ESCKEY) {
    BakeInputWatch &watch = **found;
    watch.cancelled = true;
    watch.hold_after_commit.store(false, std::memory_order_release);
    if (watch.texture_set) {
      watch.texture_set->cancelled = true;
      watch.texture_set->hold_after_commit.store(false, std::memory_order_release);
    }
    bake_inputs_cv.notify_all();
    WM_jobs_stop_type(watch.wm, watch.scene, WM_JOB_TYPE_OBJECT_BAKE);
    return OPERATOR_RUNNING_MODAL;
  }
  return OPERATOR_PASS_THROUGH;
}

/* This could be bake_break but we would be required to use const_cast. */
static bool bake_has_been_canceled(const BakeAPIRender *bkr)
{
  /* bkr can be null when called via bake_exec. */
  if (G.is_break || (bkr && ((bkr->stop && *bkr->stop) ||
                           (bkr->inputs && (bkr->inputs->cancelled ||
                                            bkr->inputs->state != BakeInputState::Current)))))
  {
    return true;
  }
  /* Angelo: the job's time budget, checked on the job's own thread (BKE_angelo_job_deadline.hh).
   * A passed deadline stops the bake like a cancel: the render breaks, nothing is saved and no
   * further object is baked. Only a bake job (#bake_startjob sets `stop`) owns a deadline; the
   * exec bake owns none. */
  return bkr != nullptr && bkr->stop != nullptr && bkr->scene != nullptr &&
         blender::bke::angelo::job_deadline_passed(WM_JOB_TYPE_OBJECT_BAKE,
                                                   bkr->scene->id.session_uid);
}

/**
 * Angelo: the running bake job's stop flag and scene, for #bake_break. The scene's Render keeps its
 * break handle after the job's data is freed (and a render waiting on the bake shares it, so it is
 * never reset), so the handle is the scene's `session_uid` as a value and the flag is reached here:
 * set when the job starts, cleared by its free, before the flag's owner goes.
 * #WM_JOB_EXCL_RENDER runs one bake at a time.
 */
static std::atomic<const bool *> bake_job_stop{nullptr};
static std::atomic<uint32_t> bake_job_scene{0};

/**
 * for exec() when there is no render job
 * NOTE: this won't check for the escape key being pressed, but doing so isn't thread-safe.
 *
 * Angelo: `scene_uid` is 0 for that exec bake, which has neither a job's stop flag nor a deadline.
 */
static bool bake_break(void *scene_uid)
{
  if (G.is_break) {
    return true;
  }
  const uint32_t uid = POINTER_AS_UINT(scene_uid);
  if (uid == 0) {
    return false;
  }
  const bool *stop = bake_job_stop.load(std::memory_order_acquire);
  if (stop != nullptr && bake_job_scene.load(std::memory_order_relaxed) == uid && *stop) {
    return true;
  }
  /* The job's time budget, checked on this thread (BKE_angelo_job_deadline.hh). */
  return blender::bke::angelo::job_deadline_passed(WM_JOB_TYPE_OBJECT_BAKE, uid);
}

static void bake_update_image(ScrArea *area, Image *image)
{
  if (area && area->spacetype == SPACE_IMAGE) { /* in case the user changed while baking */
    SpaceImage *sima = area->spacedata.first_as<SpaceImage>();
    if (sima) {
      sima->image = image;
    }
  }
}

/* Bias almost-flat normals in tangent space to be flat to avoid artifacts in byte textures.
 * For some types of normal baking, especially bevels, you can end up with a small amount
 * of noise in the result. Since the border between pixel value 127 and 128 is exactly 0.5,
 * the tiniest amount of deviation will flip between those two, and increasing samples won't
 * help - you always end up with visible "dents" in the resulting normal map.
 * Therefore, this function snaps values that are less than half a quantization level away
 * from 0.5 to 0.5, so that they consistently become pixel value 128.
 * This only makes sense for byte textures of course, and is not used when baking to float
 * textures (which includes 16-bit formats). Also, it's only applied to the first two channels,
 * since on flat surfaces the Z channel will be close enough to 1.0 to reliably end up on 255.
 */
static void bias_tangent_normal_pixels(
    float *rect, int channels, int width, int height, int stride)
{
  BLI_assert(channels >= 3);

  for (int y = 0; y < height; y++) {
    float *pixels = rect + size_t(stride) * y * channels;
    for (int x = 0; x < width; x++, pixels += channels) {
      if (fabsf(pixels[0] - 0.5f) < 1.0f / 255.0f) {
        pixels[0] = 0.5f + 1e-5f;
      }
      if (fabsf(pixels[1] - 0.5f) < 1.0f / 255.0f) {
        pixels[1] = 0.5f + 1e-5f;
      }
    }
  }
}

/** Angelo: an image's (pixel revision, source revision). Never a Viewer's or Render Result's (see below). */
static std::pair<uint64_t, uint64_t> angelo_revisions(Image *image)
{
  return {BKE_image_angelo_pixel_revision(image),
          image->runtime->angelo_source_revision.load(std::memory_order_relaxed)};
}

static bool angelo_tracks_revisions(const Image &image)
{
  return !ELEM(image.type, IMA_TYPE_R_RESULT, IMA_TYPE_COMPOSITE);
}

static bool angelo_guarded_bake(const BakeAPIRender &bkr)
{
  return !bkr.angelo_input_job.empty() || !bkr.angelo_passes.is_empty() || bkr.angelo_image != 0 ||
         bkr.angelo_materials_given;
}

/** Angelo: the run's baseline (#BakeAPIRender::angelo_baseline), taken where it starts: in an invoked bake's job
 * under its main-thread lock, before its destinations are checked and cleared; in an exec bake on the main thread. */
static void angelo_baseline_take(BakeAPIRender *bkr)
{
  if (bkr->angelo_baseline) {
    return;
  }
  bkr->angelo_baseline = std::make_shared<Map<const ID *, AngeloImageBaseline>>();
  Set<uint32_t> requested = bkr->angelo_destination_uids;
  if (bkr->angelo_image) {
    requested.add(bkr->angelo_image);
  }
  for (const AngeloBakePass &pass : bkr->angelo_passes) {
    if (pass.image_uid) {
      requested.add(pass.image_uid);
    }
  }
  for (Image &image : bkr->main->images) {
    AngeloImageBaseline entry{image.id.session_uid, {}};
    entry.destination = requested.remove(entry.uid);
    if (angelo_tracks_revisions(image)) {
      entry.revisions = angelo_revisions(&image);
    }
    bkr->angelo_baseline->add(&image.id, entry);
  }
  for (uint32_t uid : requested) {
    bkr->angelo_stale.append_non_duplicates(uid);
  }
}

static void bake_record_input_images(
    BakeInputWatch &watch, const Map<const ID *, AngeloImageBaseline> *baseline = nullptr)
{
  for (const ID *id : watch.ids.keys()) {
    if (id->id_type() == ID_IM) {
      Image *image = const_cast<Image *>(id_cast<const Image *>(id));
      if (angelo_tracks_revisions(*image) && !watch.images.contains(image)) {
        const AngeloImageBaseline *entry = baseline ? baseline->lookup_ptr(id) : nullptr;
        watch.images.add(image,
                         entry && entry->uid == id->session_uid ? entry->revisions :
                                                                 angelo_revisions(image));
      }
    }
  }
}

static void bake_record_settings(BakeInputWatch &watch)
{
  watch.settings.clear();
  for (const ID *id : watch.ids.keys()) {
    if (id->id_type() != ID_SCE) {
      continue;
    }
    const Scene &scene = *id_cast<const Scene *>(id);
    /* RNA-defined engine settings are system properties, separate from the recovery ledger. */
    const IDProperty *properties = scene.id.system_properties;
    watch.settings.append({&scene,
                           scene.r.cfra,
                           scene.r.subframe,
                           scene.r.engine,
                           {properties ?
                                IDP_CopyProperty_ex(properties, LIB_ID_CREATE_NO_USER_REFCOUNT) :
                                nullptr,
                            [](IDProperty *prop) { IDP_FreeProperty_ex(prop, false); }}});
  }
}

/** Called on the main thread or under the job's main-thread lock, with no held image buffer. */
static bool bake_verify_images(BakeInputWatch &watch)
{
  if (watch.state != BakeInputState::Current) {
    return false;
  }
  for (const auto item : watch.images.items()) {
    if (angelo_revisions(item.key) != item.value) {
      CLOG_INFO(&LOG_BAKE_INPUTS, "Bake inputs changed: image revision of %s", item.key->id.name);
      watch.state = BakeInputState::Changed;
      return false;
    }
  }
  return true;
}

static bool bake_verify_set(BakeInputWatch &watch)
{
  if (watch.committed.load(std::memory_order_acquire)) {
    return true;
  }
  if (!bake_verify_images(watch)) {
    return false;
  }
  for (const BakeSceneSettings &settings : watch.settings) {
    const Scene &scene = *settings.scene;
    if (scene.r.cfra != settings.frame || scene.r.subframe != settings.subframe ||
        settings.engine != scene.r.engine ||
        !IDP_EqualsProperties(scene.id.system_properties, settings.properties.get()))
    {
      if (scene.id.system_properties && settings.properties) {
        for (const IDProperty &now : scene.id.system_properties->data.group) {
          const IDProperty *then = IDP_GetPropertyFromGroup(settings.properties.get(), now.name);
          if (!then || !IDP_EqualsProperties(&now, then)) {
            CLOG_INFO(&LOG_BAKE_INPUTS, "Bake inputs changed: system property %s", now.name);
          }
        }
      }
      CLOG_INFO(&LOG_BAKE_INPUTS,
                "Bake inputs changed: settings of %s (frame %d/%d, engine %s/%s, system properties %s)",
                scene.id.name,
                settings.frame,
                scene.r.cfra,
                settings.engine.c_str(),
                scene.r.engine,
                IDP_EqualsProperties(scene.id.system_properties, settings.properties.get()) ? "same" :
                                                                                            "differ");
      watch.state = BakeInputState::Changed;
      return false;
    }
  }
  return true;
}

static bool bake_inputs_current(const BakeAPIRender &bkr)
{
  return !bkr.inputs || (bake_verify_images(*bkr.inputs) &&
                         (!bkr.inputs->texture_set || bake_verify_set(*bkr.inputs->texture_set)));
}

/** Angelo: record `bk_image`'s destination for its write (see #BakeImage): at the run's baseline, so an edit made
 * since the run started is a change; at its revisions now for an image the baseline does not know. Called with no
 * image buffer held: a compositor Viewer's acquire holds its lock, and the revision takes the image's cache mutex. */
static void angelo_destination_record(BakeImage *bk_image, const BakeAPIRender *bkr)
{
  /* A Viewer or Render Result is written as before 2.2.0, unchecked: its acquire holds a lock the revision's cache
   * mutex must never nest in, and its pixels are the compositor's or the renderer's, not the person's edits. */
  if (!angelo_tracks_revisions(*bk_image->image)) {
    bk_image->angelo_recorded = false;
    return;
  }
  AngeloImageBaseline *baseline = bkr->angelo_baseline->lookup_ptr(&bk_image->image->id);
  if (baseline && baseline->uid == bk_image->angelo_image_uid) {
    baseline->destination = true;
  }
  const auto revisions = baseline && baseline->uid == bk_image->angelo_image_uid ?
                             baseline->revisions :
                             angelo_revisions(bk_image->image);
  bk_image->angelo_revision = revisions.first;
  bk_image->angelo_source_revision = revisions.second;
  bk_image->angelo_recorded = true;
}

/** The previous revisions were checked with the main thread held. Advance only this write's
 * destination and any independent input snapshots that already tracked that image. */
static void angelo_note_bake_write(const BakeAPIRender &bkr, Image &image)
{
  if (!angelo_tracks_revisions(image)) {
    return;
  }
  const auto revisions = angelo_revisions(&image);
  bkr.angelo_baseline->add_overwrite(&image.id, {image.id.session_uid, revisions, true, true});
  if (bkr.inputs) {
    for (BakeInputWatch *watch : {bkr.inputs.get(), bkr.inputs->texture_set.get()}) {
      if (watch) {
        if (auto *expected = watch->images.lookup_ptr(&image)) {
          *expected = revisions;
        }
      }
    }
  }
}

/** Angelo: whether `image`, last known by `uid`, is still that image of `bmain` (by session UID, so a replacement
 * at a reused address is never taken for it; a removed one is never read). */
static bool angelo_image_alive(const Main *bmain, const Image *image, const uint32_t uid)
{
  for (const Image &each : bmain->images) {
    if (each.id.session_uid == uid) {
      return &each == image;
    }
  }
  return false;
}

/** A held original cannot be removed or swapped beneath a running worker. */
static bool bake_holds_image(const BakeAPIRender &bkr, const void *image, const uint32_t uid)
{
  return bkr.inputs && bkr.inputs->state != BakeInputState::Interrupted && uid != 0 &&
         bkr.inputs->ids.lookup_default(static_cast<const ID *>(image), 0) == uid;
}

static bool angelo_image_alive(const BakeAPIRender &bkr, const Image *image, const uint32_t uid)
{
  return bake_holds_image(bkr, image, uid) || angelo_image_alive(bkr.main, image, uid);
}

/** Angelo: the main-thread lock of an invoked bake's job, held for one image write (and the bake's initial clear):
 * the main thread waits at its job yield (#wm_jobs_handle_finished, every event loop) while it is held, so no edit,
 * script or operator of the main thread changes or removes the image between the write's checks and its last pixel.
 * No lock for an exec bake, which runs on the main thread, nor in a background Blender (no event loop yields it). */
struct AngeloMainThreadLock {
  wmJob *wm_job;
  explicit AngeloMainThreadLock(wmJob *job) : wm_job(job)
  {
    if (wm_job) {
      WM_job_main_thread_lock_acquire(wm_job);
    }
  }
  ~AngeloMainThreadLock()
  {
    if (wm_job) {
      WM_job_main_thread_lock_release(wm_job);
    }
  }
};

enum class AngeloDestination { Current, Changed, Removed };

/** Angelo: neither revision of the recorded image moved (see #BakeImage). Checked before the buffer is acquired and
 * again under the lock that hands its pixels over (#bake_targets_output_internal), after its buffer was acquired
 * for the private copy: acquiring may read a changed file for the first time. */
static bool angelo_destination_unchanged(const BakeImage &bk_image)
{
  return BKE_image_angelo_pixel_revision(bk_image.image) == bk_image.angelo_revision &&
         bk_image.image->runtime->angelo_source_revision.load(std::memory_order_relaxed) ==
             bk_image.angelo_source_revision;
}

/** Angelo, under the write's lock: the recorded destination (#angelo_destination_record) as it is now. Removed: its
 * session UID no longer names that image; Changed: a marked pixel write (painting, a script's pixels, a resize, a
 * reload's new pixels) since it was recorded, or an earlier write of this bake refused it (a shared destination of
 * several objects keeps that refusal). */
static AngeloDestination angelo_destination_state(const BakeAPIRender *bkr, const BakeImage &bk_image)
{
  if (!angelo_image_alive(*bkr, bk_image.image, bk_image.angelo_image_uid)) {
    return AngeloDestination::Removed;
  }
  if (bk_image.angelo_recorded &&
      (bkr->angelo_stale.contains(bk_image.angelo_image_uid) || !angelo_destination_unchanged(bk_image)))
  {
    return AngeloDestination::Changed;
  }
  return AngeloDestination::Current;
}

static void angelo_refuse_destination(const BakeAPIRender *bkr,
                                      ReportList *reports,
                                      const uint32_t uid,
                                      const char *name)
{
  BKE_reportf(reports,
              RPT_ERROR,
              RPT_("The image \"%s\" changed while it was baked; its result was not written, bake again"),
              name);
  if (uid != 0) {
    const_cast<BakeAPIRender *>(bkr)->angelo_stale.append_non_duplicates(uid);
  }
}

/** Reconcile even a run that was stopped before it reached its writer. Never dereference an
 * address from the baseline: a callback can have removed that image on the main thread. */
static void angelo_reconcile_destinations(BakeAPIRender &bkr, const bool keep_evidence)
{
  if (!bkr.angelo_baseline) {
    return;
  }
  if (bkr.inputs && bkr.inputs->texture_set && keep_evidence) {
    bkr.inputs->texture_set->destinations.clear();
  }
  Set<uint32_t> live;
  for (Image &image : bkr.main->images) {
    AngeloImageBaseline *entry = bkr.angelo_baseline->lookup_ptr(&image.id);
    if (!entry || !entry->destination || entry->uid != image.id.session_uid) {
      continue;
    }
    live.add(entry->uid);
    if (angelo_tracks_revisions(image) && entry->revisions != angelo_revisions(&image)) {
      entry->refused = true;
      bkr.angelo_stale.append_non_duplicates(entry->uid);
    }
  }
  for (const auto item : bkr.angelo_baseline->items()) {
    AngeloImageBaseline &entry = item.value;
    if (!entry.destination) {
      continue;
    }
    if (!live.contains(entry.uid)) {
      bkr.angelo_stale.append_non_duplicates(entry.uid);
    }
    entry.refused |= bkr.angelo_stale.contains(entry.uid);
    if (keep_evidence && bkr.inputs && bkr.inputs->texture_set) {
      bkr.inputs->texture_set->destinations.append(entry);
    }
  }
  if (keep_evidence && bkr.inputs && bkr.inputs->texture_set) {
    auto &destinations = bkr.inputs->texture_set->destinations;
    for (uint32_t uid : bkr.angelo_stale) {
      if (std::none_of(destinations.begin(), destinations.end(), [&](const auto &entry) {
            return entry.uid == uid;
          }))
      {
        destinations.append({uid, {}, true, false, true});
      }
    }
  }
}

/**
 * Angelo: compose one tile's result into `ibuf`, the write's private buffer (#angelo_private_tile), as Blender writes
 * it into the image: colour managed, copied (masked when the bake keeps what lies outside its texels) and its margin
 * filled. Runs without the job's main-thread lock: nothing here is the image's own (orchestrator's review of
 * c79fdd488f0: held across this, the lock parked the main thread 0.6 s per 4K image, 2.5 s per 8K).
 */
static void angelo_compose_tile(ImBuf *ibuf,
                                BakePixel pixel_array[],
                                float *buffer,
                                const int width,
                                const int height,
                                const int margin,
                                const char margin_type,
                                const bool is_clear,
                                const bool is_noncolor,
                                const bool is_tangent_normal,
                                Mesh const *mesh_eval,
                                const StringRef uv_layer,
                                const float uv_offset[2],
                                TextureMarginReplay *margin_replay)
{
  bool is_float;
  char *mask_buffer = nullptr;
  const size_t pixels_num = size_t(width) * size_t(height);

  if (margin > 0 || !is_clear) {
    mask_buffer = MEM_new_array_zeroed<char>(pixels_num, "Bake Mask");
    RE_bake_mask_fill(pixel_array, pixels_num, mask_buffer);
  }

  is_float = (ibuf->float_data() != nullptr);

  /* colormanagement conversions */
  if (!is_noncolor) {
    const char *from_colorspace;
    const char *to_colorspace;

    from_colorspace = IMB_colormanagement_role_colorspace_name_get(COLOR_ROLE_SCENE_LINEAR);

    if (is_float) {
      to_colorspace = IMB_colormanagement_get_float_colorspace(ibuf);
    }
    else {
      to_colorspace = IMB_colormanagement_get_byte_colorspace(ibuf);
    }

    if (from_colorspace != to_colorspace) {
      IMB_colormanagement_transform_float(
          buffer, ibuf->x, ibuf->y, ibuf->channels, from_colorspace, to_colorspace, false);
    }
  }
  else if (!is_float && is_tangent_normal) {
    /* bias neutral values when converting tangent-space normal maps to byte textures */
    bias_tangent_normal_pixels(buffer, ibuf->channels, ibuf->x, ibuf->y, ibuf->x);
  }

  /* populates the ImBuf */
  if (is_clear) {
    if (is_float) {
      IMB_buffer_float_rgba_from_float(
          ibuf->float_data_for_write(), buffer, ibuf->channels, ibuf->x, ibuf->y);
    }
    else {
      IMB_buffer_byte_from_float(ibuf->byte_data_for_write(),
                                 buffer,
                                 ibuf->channels,
                                 ibuf->dither,
                                 false,
                                 ibuf->x,
                                 ibuf->y,
                                 ibuf->x);
    }
  }
  else {
    if (is_float) {
      IMB_buffer_float_rgba_from_float_mask(
          ibuf->float_data_for_write(), buffer, ibuf->channels, ibuf->x, ibuf->y, mask_buffer);
    }
    else {
      IMB_buffer_byte_from_float_mask(ibuf->byte_data_for_write(),
                                      buffer,
                                      ibuf->channels,
                                      ibuf->dither,
                                      ibuf->x,
                                      ibuf->y,
                                      mask_buffer);
    }
  }

  /* margins */
  if (margin > 0) {
    RE_bake_margin(
        ibuf, mask_buffer, margin, margin_type, mesh_eval, uv_layer, uv_offset, margin_replay);
  }

  if (mask_buffer) {
    MEM_delete(mask_buffer);
  }
}

/** Angelo, under the write's lock: a private buffer for one tile of `image`, shaped as the tile's buffer is (size,
 * float or byte, channels, colour spaces, dither): fresh when the result replaces the whole tile (`is_clear`), else a
 * copy of its pixels (the bake keeps what lies outside its texels). Null when the tile can't be read. */
static ImBuf *angelo_private_tile(Image *image, const int tile_number, const bool is_clear)
{
  ImageUser iuser;
  BKE_imageuser_default(&iuser);
  iuser.tile = tile_number;
  void *lock;
  ImBuf *ibuf = BKE_image_acquire_ibuf(image, &iuser, &lock);
  ImBuf *work = nullptr;
  if (ibuf && !is_clear) {
    work = IMB_dupImBuf(ibuf);
  }
  else if (ibuf) {
    work = IMB_allocImBuf(ibuf->x, ibuf->y, ImBufFlags::Zero);
    const bool allocated = ibuf->float_data() ?
                               IMB_alloc_float_pixels(work, ibuf->channels, false) :
                               IMB_alloc_byte_pixels(work, false);
    if (!allocated) {
      IMB_freeImBuf(work);
      work = nullptr;
    }
    else {
      work->channels = ibuf->channels;
      work->color_mode = ibuf->color_mode;
      work->dither = ibuf->dither;
      work->float_buffer.colorspace = ibuf->float_buffer.colorspace;
      work->byte_buffer.colorspace = ibuf->byte_buffer.colorspace;
    }
  }
  BKE_image_release_ibuf(image, ibuf, lock);
  return work;
}

/** Angelo, under the write's lock: whether `work` can be handed to the tile's buffer: same size, and the same kind
 * (float with the same channels, or byte) as when it was made. */
static bool angelo_tile_matches(Image *image, const int tile_number, const ImBuf *work)
{
  ImageUser iuser;
  BKE_imageuser_default(&iuser);
  iuser.tile = tile_number;
  void *lock;
  ImBuf *ibuf = BKE_image_acquire_ibuf(image, &iuser, &lock);
  const bool matches = ibuf && ibuf->x == work->x && ibuf->y == work->y &&
                       (work->float_data() ? ibuf->float_data() && ibuf->channels == work->channels :
                                             ibuf->byte_data() != nullptr);
  BKE_image_release_ibuf(image, ibuf, lock);
  return matches;
}

/** Angelo, under the write's lock, once every tile of the image matches (#angelo_tile_matches): the tile's buffer
 * takes `work`'s pixels, shared in constant time (the image is never left half written while the lock is held), and
 * is marked written as Blender's own write marks it. Returns the replaced pixels' share, for the caller to let go of
 * once the lock is released: freeing an 8K float buffer took 105 ms, which the main thread would wait for. */
static ImplicitSharingPtr<> angelo_publish_tile(Image *image, const int tile_number, ImBuf *work)
{
  ImageUser iuser;
  BKE_imageuser_default(&iuser);
  iuser.tile = tile_number;
  void *lock;
  ImBuf *ibuf = BKE_image_acquire_ibuf(image, &iuser, &lock);
  ImplicitSharingPtr<> replaced;
  if (work->float_data()) {
    replaced = ibuf->float_buffer.sharing_info;
    ibuf->assign_float_data(work->float_buffer.data, work->float_buffer.sharing_info);
  }
  else {
    replaced = ibuf->byte_buffer.sharing_info;
    ibuf->assign_byte_data(work->byte_buffer.data, work->byte_buffer.sharing_info);
  }
  IMB_partial_update_mark_full(ibuf);
  IMB_mark_dirty(ibuf);
  BKE_image_release_ibuf(image, ibuf, lock);
  return replaced;
}

static void bake_refresh_image(const BakeAPIRender &bkr, Image &image)
{
  const BakeInputWatch *previous_watch = bake_refreshing_watch;
  const ID *previous_image = bake_refreshing_image;
  bake_refreshing_watch = bkr.inputs.get();
  bake_refreshing_image = &image.id;
  DEG_id_tag_update(&image.id, 0);
  bake_refreshing_image = previous_image;
  bake_refreshing_watch = previous_watch;
}

/* force OpenGL reload */
static void bake_targets_refresh(const BakeAPIRender *bkr, BakeTargets *targets)
{
  if (bkr->angelo_pending_tiles) {
    return; /* A guarded bake refreshes its images only after it commits every tile. */
  }
  /* Angelo: under the job's main-thread lock, and only images the person did not remove meanwhile. */
  const AngeloMainThreadLock main_thread(bkr->angelo_wm_job);
  for (int i = 0; i < targets->images_num; i++) {
    Image *ima = targets->images[i].image;

    if (ima && (i == 0 || targets->images[i - 1].image != ima) &&
        angelo_image_alive(*bkr, ima, targets->images[i].angelo_image_uid))
    {
      bake_refresh_image(*bkr, *ima);
    }
  }
}

static bool write_external_bake_pixels(const char *filepath,
                                       BakePixel pixel_array[],
                                       float *buffer,
                                       const int width,
                                       const int height,
                                       const int margin,
                                       const int margin_type,
                                       ImageFormatData const *im_format,
                                       const bool is_noncolor,
                                       const bool is_tangent_normal,
                                       Mesh const *mesh_eval,
                                       const StringRef uv_layer,
                                       const float uv_offset[2],
                                       ReportList *reports)
{
  ImBuf *ibuf = nullptr;
  bool ok = false;
  bool is_float = im_format->depth > 8;

  /* create a new ImBuf */
  ibuf = IMB_allocImBuf(width, height, is_float ? ImBufFlags::FloatData : ImBufFlags::ByteData);
  if (!ibuf) {
    return false;
  }
  ibuf->color_mode = im_format->color_mode;

  /* populates the ImBuf */
  if (is_float) {
    IMB_buffer_float_rgba_from_float(
        ibuf->float_data_for_write(), buffer, ibuf->channels, ibuf->x, ibuf->y);
  }
  else {
    if (!is_noncolor) {
      const char *from_colorspace = IMB_colormanagement_role_colorspace_name_get(
          COLOR_ROLE_SCENE_LINEAR);
      const char *to_colorspace = IMB_colormanagement_get_byte_colorspace(ibuf);
      IMB_colormanagement_transform_float(
          buffer, ibuf->x, ibuf->y, ibuf->channels, from_colorspace, to_colorspace, false);
    }
    else if (is_tangent_normal) {
      /* bias neutral values when converting tangent-space normal maps to byte textures */
      bias_tangent_normal_pixels(buffer, ibuf->channels, ibuf->x, ibuf->y, ibuf->x);
    }

    IMB_buffer_byte_from_float(ibuf->byte_data_for_write(),
                               buffer,
                               ibuf->channels,
                               ibuf->dither,
                               false,
                               ibuf->x,
                               ibuf->y,
                               ibuf->x);
  }

  /* margins */
  if (margin > 0) {
    char *mask_buffer = nullptr;
    const size_t pixels_num = size_t(width) * size_t(height);

    mask_buffer = MEM_new_array_zeroed<char>(pixels_num, "Bake Mask");
    RE_bake_mask_fill(pixel_array, pixels_num, mask_buffer);
    RE_bake_margin(ibuf, mask_buffer, margin, margin_type, mesh_eval, uv_layer, uv_offset);

    if (mask_buffer) {
      MEM_delete(mask_buffer);
    }
  }

  /* Angelo: the file as named now (a split bake appends material names: BLI_angelo_writers.hh). */
  if (const char *refusal = angelo_writers::refusal(filepath)) {
    BKE_angelo_report_write_error(reports, refusal, filepath);
    ok = false;
  }
  else if ((ok = BKE_imbuf_write(ibuf, filepath, im_format))) {
#ifndef WIN32
    chmod(filepath, S_IRUSR | S_IWUSR);
#endif
    // printf("%s saving bake map: '%s'\n", __func__, filepath);
  }

  /* garbage collection */
  IMB_freeImBuf(ibuf);

  return ok;
}

static bool is_noncolor_pass(eScenePassType pass_type)
{
  return ELEM(pass_type,
              SCE_PASS_DEPTH,
              SCE_PASS_POSITION,
              SCE_PASS_NORMAL,
              SCE_PASS_VECTOR,
              SCE_PASS_INDEXOB,
              SCE_PASS_UV,
              SCE_PASS_INDEXMA);
}

/* Angelo: an object whose world matrix the bake can't use
 * (#BKE_object_angelo_bake_matrix_usable). */
static void angelo_bake_report_transform(ReportList *reports,
                                         const Object *ob,
                                         const bool cleared = false)
{
  if (cleared) {
    /* Only a transform that changes as the render evaluates it (a render-only driver) passes the
     * check before the clear and fails here. The bake pushes no undo step, so Undo can't bring the
     * image back. */
    BKE_reportf(reports,
                RPT_ERROR,
                "\"%s\" has a zero or invalid scale on some axis as the render evaluates it, "
                "so the bake can't use its transform. The bake's images were already cleared and "
                "Undo doesn't restore them: reload them from their files, or correct the scale "
                "and bake again",
                ob->id.name + 2);
    return;
  }
  BKE_reportf(reports,
              RPT_ERROR,
              "\"%s\" has a zero or invalid scale on some axis, so the bake can't use its "
              "transform; correct its scale and bake again",
              ob->id.name + 2);
}

/* Angelo: the bake's transforms, checked before any image is cleared or a job starts: the
 * target's inverse when it is projected onto by extrusion (no custom cage) or its normals go to
 * object space, each source's inverse, and a custom cage's forward matrix. The same rule as
 * #Object.angelo_bake_transform_usable, which a bake's admission applies first. */
static bool angelo_bake_transforms_check(const BakeAPIRender *bkr,
                                         Object *ob_low,
                                         Span<PointerRNA> selected_objects,
                                         ReportList *reports)
{
  const bool object_normals = bkr->pass_type == SCE_PASS_NORMAL &&
                              bkr->normal_space == R_BAKE_SPACE_OBJECT;
  if (!bkr->is_selected_to_active) {
    for (const PointerRNA &ptr : selected_objects) {
      const Object *ob = static_cast<const Object *>(ptr.data);
      /* Every bake moves its object forward; object-space normals also invert it. */
      if (!BKE_object_angelo_bake_matrix_usable(ob->object_to_world().ptr(), object_normals)) {
        angelo_bake_report_transform(reports, ob);
        return false;
      }
    }
    return true;
  }
  /* Use the custom cage reference captured at invoke/exec init, never a post-invoke name lookup. */
  const Object *ob_cage = (bkr->is_cage && bkr->custom_cage[0] != '\0') ? bkr->custom_cage_object :
                                                                          nullptr;
  if (!BKE_object_angelo_bake_matrix_usable(ob_low->object_to_world().ptr(),
                                            ob_cage == nullptr || object_normals))
  {
    angelo_bake_report_transform(reports, ob_low);
    return false;
  }
  if (ob_cage != nullptr &&
      !BKE_object_angelo_bake_matrix_usable(ob_cage->object_to_world().ptr(), false))
  {
    angelo_bake_report_transform(reports, ob_cage);
    return false;
  }
  for (const PointerRNA &ptr : selected_objects) {
    const Object *ob = static_cast<const Object *>(ptr.data);
    if (ob != ob_low && !BKE_object_angelo_bake_matrix_usable(ob->object_to_world().ptr(), true)) {
      angelo_bake_report_transform(reports, ob);
      return false;
    }
  }
  return true;
}

/* if all is good tag image and return true */
static bool bake_object_check(const Main &bmain,
                              const Scene *scene,
                              ViewLayer *view_layer,
                              Object *ob,
                              const eBakeTarget target,
                              ReportList *reports)
{
  BKE_view_layer_synced_ensure(bmain, scene, view_layer);
  Base *base = BKE_view_layer_base_find(view_layer, ob);

  if (base == nullptr) {
    BKE_reportf(reports, RPT_ERROR, "Object \"%s\" is not in view layer", ob->id.name + 2);
    return false;
  }

  if (!(base->flag & BASE_ENABLED_RENDER)) {
    BKE_reportf(reports, RPT_ERROR, "Object \"%s\" is not enabled for rendering", ob->id.name + 2);
    return false;
  }

  if (ob->type != OB_MESH) {
    BKE_reportf(reports, RPT_ERROR, "Object \"%s\" is not a mesh", ob->id.name + 2);
    return false;
  }

  Mesh *mesh = id_cast<Mesh *>(ob->data);

  if (mesh->faces_num == 0) {
    BKE_reportf(reports, RPT_ERROR, "No faces found in the object \"%s\"", ob->id.name + 2);
    return false;
  }

  if (target == R_BAKE_TARGET_VERTEX_COLORS) {
    if (!BKE_id_attributes_color_find(&mesh->id, mesh->active_color_attribute)) {
      BKE_reportf(reports,
                  RPT_ERROR,
                  "Mesh does not have an active color attribute \"%s\"",
                  mesh->id.name + 2);
      return false;
    }
  }
  else if (target == R_BAKE_TARGET_IMAGE_TEXTURES) {
    if (!mesh->uv_map_names().contains(mesh->active_uv_map_name())) {
      BKE_reportf(
          reports, RPT_ERROR, "No active UV layer found in the object \"%s\"", ob->id.name + 2);
      return false;
    }

    for (int i = 0; i < ob->totcol; i++) {
      const bNodeTree *ntree = nullptr;
      const bNode *node = nullptr;
      const int mat_nr = i + 1;
      Image *image;
      ED_object_get_active_image(ob, mat_nr, &image, nullptr, &node, &ntree);

      /* Don't bake to unselected images. */
      if (node && !node->is_selected()) {
        image = nullptr;
      }

      if (image) {

        if (node) {
          if (bke::node_is_connected_to_output(*ntree, *node)) {
            /* we don't return false since this may be a false positive
             * this can't be RPT_ERROR though, otherwise it prevents
             * multiple highpoly objects to be baked at once */
            BKE_reportf(reports,
                        RPT_INFO,
                        "Circular dependency for image \"%s\" from object \"%s\"",
                        image->id.name + 2,
                        ob->id.name + 2);
          }
        }

        for (ImageTile &tile : image->tiles) {
          ImageUser iuser;
          BKE_imageuser_default(&iuser);
          iuser.tile = tile.tile_number;

          void *lock;
          ImBuf *ibuf = BKE_image_acquire_ibuf(image, &iuser, &lock);

          if (ibuf) {
            BKE_image_release_ibuf(image, ibuf, lock);
          }
          else {
            BKE_reportf(reports,
                        RPT_ERROR,
                        "Uninitialized image \"%s\" from object \"%s\"",
                        image->id.name + 2,
                        ob->id.name + 2);

            BKE_image_release_ibuf(image, ibuf, lock);
            return false;
          }
        }
      }
      else {
        Material *mat = BKE_object_material_get(ob, mat_nr);
        if (mat != nullptr) {
          BKE_reportf(reports,
                      RPT_INFO,
                      "No active and selected image texture node found in material \"%s\" (%d) "
                      "for object \"%s\"",
                      mat->id.name + 2,
                      i,
                      ob->id.name + 2);
        }
        else {
          BKE_reportf(reports,
                      RPT_INFO,
                      "No active image found in material slot (%d) for object \"%s\"",
                      i,
                      ob->id.name + 2);
        }
        continue;
      }

      image->id.tag |= ID_TAG_DOIT;
    }
  }

  return true;
}

static bool bake_pass_filter_check(eScenePassType pass_type,
                                   const int pass_filter,
                                   ReportList *reports)
{
  switch (pass_type) {
    case SCE_PASS_COMBINED:
      if ((pass_filter & R_BAKE_PASS_FILTER_EMIT) != 0) {
        return true;
      }

      if (((pass_filter & R_BAKE_PASS_FILTER_DIRECT) != 0) ||
          ((pass_filter & R_BAKE_PASS_FILTER_INDIRECT) != 0))
      {
        if (((pass_filter & R_BAKE_PASS_FILTER_DIFFUSE) != 0) ||
            ((pass_filter & R_BAKE_PASS_FILTER_GLOSSY) != 0) ||
            ((pass_filter & R_BAKE_PASS_FILTER_TRANSM) != 0) ||
            ((pass_filter & R_BAKE_PASS_FILTER_SUBSURFACE) != 0))
        {
          return true;
        }

        BKE_report(reports,
                   RPT_ERROR,
                   "Combined bake pass requires Emission, or a light pass with "
                   "Direct or Indirect contributions enabled");

        return false;
      }
      BKE_report(reports,
                 RPT_ERROR,
                 "Combined bake pass requires Emission, or a light pass with "
                 "Direct or Indirect contributions enabled");
      return false;
    case SCE_PASS_DIFFUSE_COLOR:
    case SCE_PASS_GLOSSY_COLOR:
    case SCE_PASS_TRANSM_COLOR:
    case SCE_PASS_SUBSURFACE_COLOR:
      if (((pass_filter & R_BAKE_PASS_FILTER_COLOR) != 0) ||
          ((pass_filter & R_BAKE_PASS_FILTER_DIRECT) != 0) ||
          ((pass_filter & R_BAKE_PASS_FILTER_INDIRECT) != 0))
      {
        return true;
      }
      else {
        BKE_report(reports,
                   RPT_ERROR,
                   "Bake pass requires Direct, Indirect, or Color contributions to be enabled");
        return false;
      }
      break;
    default:
      return true;
      break;
  }
}

/* before even getting in the bake function we check for some basic errors */
static bool bake_objects_check(Main *bmain,
                               const Scene *scene,
                               ViewLayer *view_layer,
                               Object *ob,
                               Span<PointerRNA> selected_objects,
                               ReportList *reports,
                               const bool is_selected_to_active,
                               const eBakeTarget target)
{
  /* error handling and tag (in case multiple materials share the same image) */
  BKE_main_id_tag_idcode(bmain, ID_IM, ID_TAG_DOIT, false);

  if (is_selected_to_active) {
    int tot_objects = 0;

    if (!bake_object_check(*bmain, scene, view_layer, ob, target, reports)) {
      return false;
    }

    for (const PointerRNA &ptr : selected_objects) {
      Object *ob_iter = static_cast<Object *>(ptr.data);
      if (ob_iter == ob) {
        continue;
      }

      if (ELEM(ob_iter->type, OB_MESH, OB_FONT, OB_CURVES_LEGACY, OB_SURF, OB_MBALL) == false) {
        BKE_reportf(reports,
                    RPT_ERROR,
                    "Object \"%s\" is not a mesh or cannot be converted to a mesh (Curve, Text, "
                    "Surface or Metaball)",
                    ob_iter->id.name + 2);
        return false;
      }
      tot_objects += 1;
    }

    if (tot_objects == 0) {
      BKE_report(reports, RPT_ERROR, "No valid selected objects");
      return false;
    }
  }
  else {
    if (selected_objects.is_empty()) {
      BKE_report(reports, RPT_ERROR, "No valid selected objects");
      return false;
    }

    for (const PointerRNA &ptr : selected_objects) {
      if (!bake_object_check(
              *bmain, scene, view_layer, static_cast<Object *>(ptr.data), target, reports))
      {
        return false;
      }
    }
  }
  return true;
}

/* it needs to be called after bake_objects_check since the image tagging happens there */
/* Angelo: returns whether any image was cleared (a refusal after it says so). */
static bool bake_targets_clear(const BakeAPIRender &bkr, const bool is_tangent)
{
  bool cleared = false;
  for (Image &image : bkr.main->images) {
    if ((image.id.tag & ID_TAG_DOIT) != 0) {
      RE_bake_ibuf_clear(&image, is_tangent);
      void *lock;
      ImBuf *buffer = BKE_image_acquire_ibuf(&image, nullptr, &lock);
      if (buffer) {
        IMB_partial_update_mark_full(buffer);
      }
      BKE_image_release_ibuf(&image, buffer, lock);
      angelo_note_bake_write(bkr, image);
      cleared = true;
    }
  }
  return cleared;
}

/* create new mesh with edit mode changes and modifiers applied */
static Mesh *bake_mesh_new_from_object(Depsgraph *depsgraph,
                                       Object *object,
                                       const bool preserve_origindex)
{
  Mesh *mesh = BKE_mesh_new_from_object(depsgraph, object, false, preserve_origindex, true);

  if (mesh->normals_domain() == bke::MeshNormalDomain::Corner) {
    ED_mesh_split_faces(mesh);
  }

  return mesh;
}

/* Image Bake Targets */

/** Capture the evaluated slots and their live image identities before reading any image. Call
 * under the job's main-thread lock. Outside it the renderer uses the pointers as lookup keys. */
static bool bake_targets_init_image_textures(const BakeAPIRender *bkr,
                                             BakeTargets *targets,
                                             Object *ob,
                                             Array<uint32_t> &slot_image_uids,
                                             ReportList *reports)
{
  int materials_num = ob->totcol;

  if (materials_num == 0) {
    if (bkr->save_mode == R_BAKE_SAVE_INTERNAL) {
      BKE_report(
          reports, RPT_ERROR, "No active image found, add a material or bake to an external file");
      return false;
    }
    if (bkr->is_split_materials) {
      BKE_report(
          reports,
          RPT_ERROR,
          "No active image found, add a material or bake without the Split Materials option");
      return false;
    }
  }

  Array<const ID *> slot_ids(materials_num, nullptr);
  Map<const ID *, Image *> live_images;
  for (int i = 0; i < materials_num; i++) {
    const bNode *node = nullptr;
    /* Ask for the node, so even an ID cast in the image accessor cannot read a stale pointer. */
    if (ED_object_get_active_image(ob, i + 1, nullptr, nullptr, &node, nullptr) &&
        node->is_selected() && node->id)
    {
      slot_ids[i] = node->id;
      live_images.add_overwrite(node->id, nullptr);
    }
  }

  bool expected_alive = bkr->angelo_image == 0;
  bool need_lookup = false;
  for (const auto item : live_images.items()) {
    const AngeloImageBaseline *baseline = bkr->angelo_baseline->lookup_ptr(item.key);
    if (baseline && bake_holds_image(*bkr, item.key, baseline->uid)) {
      item.value = id_cast<Image *>(const_cast<ID *>(item.key));
      expected_alive |= baseline->uid == bkr->angelo_image;
    }
    else {
      need_lookup = true;
    }
  }
  if (need_lookup || !expected_alive) {
    for (Image &image : bkr->main->images) {
      expected_alive |= image.id.session_uid == bkr->angelo_image;
      if (Image **found = live_images.lookup_ptr(&image.id)) {
        const AngeloImageBaseline *baseline = bkr->angelo_baseline->lookup_ptr(&image.id);
        if (baseline && baseline->uid == image.id.session_uid) {
          *found = &image;
        }
      }
    }
  }
  if (!expected_alive) {
    angelo_refuse_destination(bkr, reports, bkr->angelo_image, "?");
    return false;
  }
  for (const auto item : live_images.items()) {
    if (item.value == nullptr) {
      const AngeloImageBaseline *baseline = bkr->angelo_baseline->lookup_ptr(item.key);
      angelo_refuse_destination(bkr, reports, baseline ? baseline->uid : 0, "?");
      return false;
    }
  }

  targets->materials_num = materials_num;
  targets->material_to_image = MEM_new_array_zeroed<Image *>(materials_num, __func__);
  slot_image_uids = Array<uint32_t>(materials_num, 0);
  Set<const Image *> seen;
  Vector<BakeImage> images;
  for (const int i : slot_ids.index_range()) {
    if (slot_ids[i] == nullptr) {
      continue;
    }
    Image *image = live_images.lookup(slot_ids[i]);
    if (!bkr->angelo_destination_uids.is_empty() &&
        !bkr->angelo_destination_uids.contains(image->id.session_uid))
    {
      angelo_refuse_destination(bkr, reports, image->id.session_uid, image->id.name + 2);
      return false;
    }
    targets->material_to_image[i] = image;
    slot_image_uids[i] = image->id.session_uid;
    if (seen.add(image)) {
      for (const ImageTile &tile : image->tiles) {
        if (!bkr->angelo_tiles.is_empty() && !bkr->angelo_tiles.contains(tile.tile_number)) {
          continue;
        }
        BakeImage entry{};
        entry.image = image;
        entry.angelo_image_uid = slot_image_uids[i];
        entry.tile_number = tile.tile_number;
        images.append(entry);
      }
    }
  }
  targets->images_num = int(images.size());
  if (!images.is_empty()) {
    targets->images = MEM_new_array_uninitialized<BakeImage>(images.size(), __func__);
    std::copy(images.begin(), images.end(), targets->images);
  }

  return true;
}

static bool bake_targets_init_internal(const BakeAPIRender *bkr,
                                       BakeTargets *targets,
                                       Object *ob,
                                       Array<uint32_t> &slot_image_uids,
                                       ReportList *reports)
{
  /* Saving to image datablocks. Angelo: the sizes, the texel count the bake's arrays are made for and the record
   * the write checks come from one snapshot, taken while the main thread is held (an image resized meanwhile could
   * otherwise give the rasterizer one size and its arrays another). */
  const AngeloMainThreadLock main_thread(bkr->angelo_wm_job);
  if (!bake_targets_init_image_textures(bkr, targets, ob, slot_image_uids, reports)) {
    return false;
  }
  for (int i = 0; i < targets->images_num; i++) {
    angelo_destination_record(&targets->images[i], bkr);
  }
  for (int i = 0; i < targets->images_num; i++) {
    BakeImage *bk_image = &targets->images[i];

    ImageUser iuser;
    BKE_imageuser_default(&iuser);
    iuser.tile = bk_image->tile_number;

    void *lock;
    ImBuf *ibuf = BKE_image_acquire_ibuf(bk_image->image, &iuser, &lock);

    if (ibuf) {
      bk_image->width = ibuf->x;
      bk_image->height = ibuf->y;
      bk_image->offset = targets->pixels_num;
      BKE_image_get_tile_uv(bk_image->image, bk_image->tile_number, bk_image->uv_offset);

      targets->pixels_num += size_t(bk_image->width) * size_t(bk_image->height);
    }
    else {
      BKE_image_release_ibuf(bk_image->image, ibuf, lock);
      BKE_reportf(reports, RPT_ERROR, "Uninitialized image %s", bk_image->image->id.name + 2);
      return false;
    }
    BKE_image_release_ibuf(bk_image->image, ibuf, lock);
  }

  return true;
}

/** Angelo: what #angelo_tiles_ready answers for a tile whose image changed under the run (its write refused as stale);
 * any other non-null answer is a tile that could not be read (a load problem). */
static const char *const ANGELO_TILE_CHANGED = "changed";

/** Angelo, under the write's lock: whether every tile `[first, end)` of one image can take its result now, so the
 * image is written whole or not at all. Null when all can; #ANGELO_TILE_CHANGED when one's tile number, size or (for a
 * multi-pass bake) float RGBA layout is no longer the one the result was made for; else a load problem. */
static const char *angelo_tiles_ready(const BakeTargets &targets, const int first, const int end, const bool multipass)
{
  for (int k = first; k < end; k++) {
    const BakeImage &bk_image = targets.images[k];
    bool found = false;
    for (const ImageTile &tile : bk_image.image->tiles) {
      found = found || tile.tile_number == bk_image.tile_number;
    }
    if (!found) {
      return ANGELO_TILE_CHANGED;
    }
    ImageUser iuser;
    BKE_imageuser_default(&iuser);
    iuser.tile = bk_image.tile_number;
    void *lock;
    ImBuf *ibuf = BKE_image_acquire_ibuf(bk_image.image, &iuser, &lock);
    const char *answer = nullptr;
    if (ibuf == nullptr) {
      answer = "unreadable";
    }
    else if (ibuf->x != bk_image.width || ibuf->y != bk_image.height ||
             (multipass && (!ibuf->float_data() || ibuf->channels != 4)))
    {
      answer = ANGELO_TILE_CHANGED;
    }
    BKE_image_release_ibuf(bk_image.image, ibuf, lock);
    if (answer) {
      return answer;
    }
  }
  return nullptr;
}

static bool bake_targets_output_internal(const BakeAPIRender *bkr,
                                         BakeTargets *targets,
                                         Object *ob,
                                         BakePixel *pixel_array,
                                         ReportList *reports,
                                         Mesh *mesh_eval)
{
  bool all_ok = true;
  const bool is_tangent_normal = (bkr->pass_type == SCE_PASS_NORMAL) &&
                                 (bkr->normal_space == R_BAKE_SPACE_TANGENT);

  /* Angelo: each image is published against image edits (maintainer's audit of F5final16, the #303 race; before
   * 2.2.0 the size was checked and the pixels written later with no lock, so a tile resized, reloaded, painted or
   * removed meanwhile could take stale pixels or have a freed buffer written). The tiles of one image (consecutive in
   * the table) are published together, whole or not at all, in three steps:
   *  - holding the job's main-thread lock (#AngeloMainThreadLock): every tile checked against the run's baseline
   *    (#angelo_destination_state, #angelo_tiles_ready) and given a private buffer (#angelo_private_tile);
   *  - without it: each result composed into its private buffer (#angelo_compose_tile: colour, copy, margins);
   *  - holding it again: every tile checked again and its buffer handed over in constant time (#angelo_publish_tile).
   * So the main thread is never held while pixels are computed (orchestrator's review of c79fdd488f0). An image that
   * changed or was removed since the run's baseline is refused whole. Guarded bakes keep the
   * composed tiles private until every object and every pass is ready to commit. */
  wmJob *wm_job = bkr->angelo_wm_job;
  int i = 0;
  while (i < targets->images_num) {
    Image *image = targets->images[i].image;
    int end = i + 1;
    while (end < targets->images_num && targets->images[end].image == image) {
      end++;
    }
    const int first = i;
    i = end;

    /* Holding the lock: is it still the image the run started with, and can every tile take its result? */
    auto check = [&]() -> AngeloDestination {
      AngeloDestination state = angelo_destination_state(bkr, targets->images[first]);
      if (state == AngeloDestination::Current &&
          angelo_tiles_ready(*targets, first, end, bkr->angelo_margins != nullptr) == ANGELO_TILE_CHANGED)
      {
        state = AngeloDestination::Changed;
      }
      return state;
    };
    auto refuse = [&](const AngeloDestination state) {
      /* Angelo: an image the person (or a script) changed or removed while it baked: none of its tiles is written; a
       * removed image is never read again (its name stays unsaid). */
      angelo_refuse_destination(bkr,
                               reports,
                               targets->images[first].angelo_image_uid,
                               state == AngeloDestination::Removed ? "?" : image->id.name + 2);
      all_ok = false;
    };
    auto saving_failed = [&]() {
      BKE_reportf(reports,
                  RPT_ERROR,
                  "Problem saving the bake map internally for object \"%s\"",
                  ob->id.name + 2);
      all_ok = false;
    };

    Vector<AngeloPendingTile> works;
    Vector<ImplicitSharingPtr<>> replaced; /* Let go of after the lock: see #angelo_publish_tile. */
    {
      const AngeloMainThreadLock main_thread(wm_job);
      /* A bake stopped while its images are written writes no further image (checked under the lock: a Stop that
       * came while it waited for it). */
      if (bake_has_been_canceled(bkr)) {
        all_ok = false;
        break;
      }
      const AngeloDestination state = check();
      if (state != AngeloDestination::Current) {
        refuse(state);
        continue;
      }
      if (angelo_tiles_ready(*targets, first, end, bkr->angelo_margins != nullptr)) {
        saving_failed(); /* It could not be read to write into: Blender's own saving problem, never "bake again". */
        continue;
      }
      for (int k = first; k < end; k++) {
        const BakeImage &destination = targets->images[k];
        AngeloPendingTile *previous = bkr->angelo_pending_tiles ?
                                          bkr->angelo_pending_tiles->lookup_ptr(
                                              {destination.angelo_image_uid, destination.tile_number}) :
                                          nullptr;
        AngeloPendingTile tile;
        tile.destination = destination;
        tile.clear = bkr->is_clear || (bkr->angelo_clear_pending && !previous);
        if (previous && !tile.clear) {
          tile.pixels = std::move(previous->pixels);
        }
        else {
          tile.pixels.reset(angelo_private_tile(image, destination.tile_number, tile.clear));
        }
        if (!tile.pixels) {
          break;
        }
        works.append(std::move(tile));
      }
    }
    if (works.size() != int64_t(end - first)) {
      saving_failed();
      continue;
    }

    for (int k = first; k < end; k++) {
      const BakeImage &bk_image = targets->images[k];
      const AngeloPendingTile &tile = works[k - first];
      angelo_compose_tile(tile.pixels.get(),
                          pixel_array + bk_image.offset,
                          targets->result + bk_image.offset * targets->channels_num,
                          bk_image.width,
                          bk_image.height,
                          bkr->margin,
                          bkr->margin_type,
                          tile.clear,
                          targets->is_noncolor,
                          is_tangent_normal,
                          mesh_eval,
                          bkr->uv_layer,
                          bk_image.uv_offset,
                          bkr->angelo_margins ? &(*bkr->angelo_margins)[k] : nullptr);
    }

    if (bkr->angelo_pending_tiles) {
      for (AngeloPendingTile &tile : works) {
        const BakeImage &destination = tile.destination;
        const std::pair key{destination.angelo_image_uid, destination.tile_number};
        bkr->angelo_pending_tiles->add_overwrite(key, std::move(tile));
      }
      continue;
    }
    {
      const AngeloMainThreadLock main_thread(wm_job);
      if (bake_has_been_canceled(bkr)) {
        all_ok = false;
        break;
      }
      if (!bake_inputs_current(*bkr)) {
        return false;
      }
      AngeloDestination state = check();
      for (int k = first; k < end && state == AngeloDestination::Current; k++) {
        if (!angelo_tile_matches(image, targets->images[k].tile_number, works[k - first].pixels.get())) {
          state = AngeloDestination::Changed;
        }
      }
      if (state != AngeloDestination::Current) {
        refuse(state);
        continue;
      }
      for (int k = first; k < end; k++) {
        replaced.append(angelo_publish_tile(
            image, targets->images[k].tile_number, works[k - first].pixels.get()));
      }
      if (targets->images[first].angelo_recorded) {
        /* These writes are the run's own: its record and its baseline move past them (read while the lock still
         * holds, so no edit is folded in), and a later object or pass of the run writes into the image it wrote. */
        angelo_note_bake_write(*bkr, *image);
        const auto revisions = bkr->angelo_baseline->lookup(&image->id).revisions;
        for (int j = 0; j < targets->images_num; j++) {
          if (targets->images[j].image == image) {
            targets->images[j].angelo_revision = revisions.first;
            targets->images[j].angelo_source_revision = revisions.second;
          }
        }
      }
      /* might be read by UI to set active image for display */
      bake_update_image(bkr->area, image);
    }
    if (!bkr->is_quiet) {
      /* Angelo: only a texture set's scratch image bakes quietly (`bake_maps_steps.quiet`). */
      BKE_report(
          reports, RPT_INFO, "Baking map saved to internal image, save it externally or pack it");
    }
  }

  return all_ok;
}

/** Publish one guarded job's whole batch. The locked section checks the live buffers and
 * revisions, then swaps pixel shares. Colour conversion, margins and freeing buffers are outside it. */
static bool angelo_commit_tiles(BakeAPIRender &bkr)
{
  Set<Image *> written;
  Vector<ImplicitSharingPtr<>> replaced;
  {
    const AngeloMainThreadLock main_thread(bkr.angelo_wm_job);
    if (bake_has_been_canceled(&bkr) || bkr.angelo_pending_tiles->is_empty()) {
      return false;
    }
    Set<uint32_t> prepared;
    for (const AngeloPendingTile &tile : bkr.angelo_pending_tiles->values()) {
      const BakeImage &destination = tile.destination;
      Image *image = destination.image;
      const bool alive = angelo_image_alive(bkr, image, destination.angelo_image_uid);
      if (!alive || !angelo_tile_matches(image, destination.tile_number, tile.pixels.get())) {
        angelo_refuse_destination(&bkr, bkr.reports, destination.angelo_image_uid, alive ? image->id.name + 2 : "?");
      }
      else {
        written.add(image);
        prepared.add(destination.angelo_image_uid);
      }
    }
    for (uint32_t uid : bkr.angelo_destination_uids) {
      if (!prepared.contains(uid)) {
        angelo_refuse_destination(&bkr, bkr.reports, uid, "?");
      }
    }
    angelo_reconcile_destinations(bkr, false);
    if (!bake_inputs_current(bkr) || !bkr.angelo_stale.is_empty() || bake_has_been_canceled(&bkr)) {
      return false;
    }
    bkr.angelo_inputs_committed = true;
    for (const AngeloPendingTile &tile : bkr.angelo_pending_tiles->values()) {
      replaced.append(
          angelo_publish_tile(tile.destination.image, tile.destination.tile_number, tile.pixels.get()));
    }
    for (Image *image : written) {
      angelo_note_bake_write(bkr, *image);
      bake_update_image(bkr.area, image);
      bake_refresh_image(bkr, *image);
    }
    if (bkr.inputs && bkr.inputs->texture_set && bkr.inputs->texture_set->single_bake) {
      std::scoped_lock lock(bake_inputs_mutex);
      bkr.inputs->texture_set->committed.store(true, std::memory_order_release);
      bkr.inputs->texture_set->images.clear();
      bkr.inputs->texture_set->settings.clear();
    }
  }
  if (!bkr.is_quiet) {
    BKE_report(bkr.reports, RPT_INFO, "Baking map saved to internal image, save it externally or pack it");
  }
  /* Test-only commit-to-teardown boundary (--enable-event-simulate): pause after releasing the
   * main-thread lock and latching committed, before bake_startjob returns and marks wmJob ready. */
  if (bkr.inputs && bkr.inputs->texture_set && bkr.inputs->texture_set->single_bake &&
      bkr.inputs->texture_set->hold_after_commit.load(std::memory_order_acquire))
  {
    std::unique_lock lock(bake_inputs_mutex);
    const auto &owner = bkr.inputs->texture_set;
    bake_inputs_cv.wait_for(lock, std::chrono::seconds(10), [&]() {
      return !owner->hold_after_commit.load(std::memory_order_acquire) ||
             owner->cancelled.load() || bkr.inputs->cancelled.load() ||
             bkr.inputs->state == BakeInputState::Interrupted;
    });
  }
  return true;
}

static bool bake_targets_init_external(const BakeAPIRender *bkr,
                                       BakeTargets *targets,
                                       Object *ob,
                                       Array<uint32_t> &slot_image_uids,
                                       ReportList *reports)
{
  const AngeloMainThreadLock main_thread(bkr->angelo_wm_job);
  if (!bake_targets_init_image_textures(bkr, targets, ob, slot_image_uids, reports) ||
      targets->images_num == 0)
  {
    return false;
  }

  /* Saving to disk. */
  for (int i = 0; i < targets->images_num; i++) {
    BakeImage *bk_image = &targets->images[i];

    bk_image->width = bkr->width;
    bk_image->height = bkr->height;
    bk_image->offset = targets->pixels_num;

    targets->pixels_num += size_t(bkr->width) * size_t(bkr->height);

    if (!bkr->is_split_materials) {
      break;
    }
  }

  if (!bkr->is_split_materials) {
    /* saving a single image */
    for (int i = 0; i < targets->materials_num; i++) {
      targets->material_to_image[i] = targets->images[0].image;
      slot_image_uids[i] = targets->images[0].angelo_image_uid;
    }
  }

  return true;
}

static bool bake_targets_output_external(const BakeAPIRender *bkr,
                                         BakeTargets *targets,
                                         Object *ob,
                                         Object *ob_eval,
                                         Mesh *mesh_eval,
                                         BakePixel *pixel_array,
                                         ReportList *reports)
{
  bool all_ok = true;
  const bool is_tangent_normal = (bkr->pass_type == SCE_PASS_NORMAL) &&
                                 (bkr->normal_space == R_BAKE_SPACE_TANGENT);
  BakeData *bake = &bkr->scene->r.bake;
  char basis[FILE_MAX];
  const Vector<bke::path_templates::Error> errors = BKE_image_path_from_imtype(
      basis,
      bkr->filepath,
      BKE_main_blendfile_path(bkr->main),
      nullptr,
      0,
      bake->im_format.imtype,
      true,
      false,
      nullptr);
  BLI_assert_msg(errors.is_empty(),
                 "Path parsing errors should only occur when a variable map is provided.");
  UNUSED_VARS_NDEBUG(errors);
  const angelo_writers::DerivedPath output{bkr->filepath, basis, false};

  for (int i = 0; i < targets->images_num; i++) {
    BakeImage *bk_image = &targets->images[i];

    char filepath[FILE_MAX];
    STRNCPY(filepath, basis);

    if (bkr->is_automatic_name) {
      BLI_path_suffix(filepath, FILE_MAX, ob->id.name + 2, "_");
      BLI_path_suffix(filepath, FILE_MAX, bkr->identifier, "_");
    }

    if (bkr->is_split_materials) {
      if (ob_eval->mat[i]) {
        BLI_path_suffix(filepath, FILE_MAX, ob_eval->mat[i]->id.name + 2, "_");
      }
      else if (mesh_eval->mat[i]) {
        BLI_path_suffix(filepath, FILE_MAX, mesh_eval->mat[i]->id.name + 2, "_");
      }
      else {
        /* if everything else fails, use the material index */
        char tmp[5];
        SNPRINTF_UTF8(tmp, "%d", i % 1000);
        BLI_path_suffix(filepath, FILE_MAX, tmp, "_");
      }
    }

    if (bk_image->tile_number) {
      char tmp[12];
      SNPRINTF_UTF8(tmp, "%d", bk_image->tile_number);
      BLI_path_suffix(filepath, FILE_MAX, tmp, "_");
    }

    /* Angelo: what this file's path is built from (BLI_angelo_writers.hh): the bake's file (the tag), its naming
     * options, and the names of the object and material it is named after. */
    const ID *material = nullptr;
    if (bkr->is_split_materials) {
      if (i < ob_eval->totcol && ob_eval->mat && ob_eval->mat[i]) {
        material = &ob_eval->mat[i]->id;
      }
      else if (i < mesh_eval->totcol && mesh_eval->mat && mesh_eval->mat[i]) {
        material = &mesh_eval->mat[i]->id;
      }
    }
    /* The object's name only with automatic naming, the material's only with split materials (the re-read of cf5befe2877, M6: a name is an input only where the path uses it). */
    using angelo_writers::InputKind;
    using angelo_writers::Property;
    const ID *owner = &bkr->scene->id;
    const BakeData *bake_settings = &bkr->scene->r.bake;
    Vector<angelo_writers::Input, 5> inputs = {
        {InputKind::Location, owner, bake_settings, Property::BakeSettings_filepath},
        {InputKind::Refinement, owner, bake_settings, Property::BakeSettings_use_split_materials},
        {InputKind::Refinement, owner, bake_settings, Property::BakeSettings_use_automatic_name}};
    if (bkr->is_automatic_name) {
      inputs.append({InputKind::NamePart, &ob->id, &ob->id, Property::ID_name});
    }
    if (material != nullptr) {
      inputs.append({InputKind::NamePart, material, material, Property::ID_name});
    }
    const angelo_writers::InputScope scope(inputs, false, &output);
    /* save it externally */
    const bool ok = write_external_bake_pixels(filepath,
                                               pixel_array + bk_image->offset,
                                               targets->result +
                                                   bk_image->offset * targets->channels_num,
                                               bk_image->width,
                                               bk_image->height,
                                               bkr->margin,
                                               bkr->margin_type,
                                               &bake->im_format,
                                               targets->is_noncolor,
                                               is_tangent_normal,
                                               mesh_eval,
                                               bkr->uv_layer,
                                               bk_image->uv_offset,
                                               reports);

    if (!ok) {
      BKE_reportf(reports, RPT_ERROR, "Problem saving baked map in \"%s\"", filepath);
      all_ok = false;
    }
    else if (!bkr->is_quiet) {
      BKE_reportf(reports, RPT_INFO, "Baking map written to \"%s\"", filepath);
    }

    if (!bkr->is_split_materials) {
      break;
    }
  }

  return all_ok;
}

/* Vertex Color Bake Targets */

static bool bake_targets_init_vertex_colors(Main *bmain,
                                            BakeTargets *targets,
                                            Object *ob,
                                            ReportList *reports)
{
  if (ob->type != OB_MESH) {
    BKE_report(reports, RPT_ERROR, "Color attribute baking is only supported for mesh objects");
    return false;
  }

  Mesh *mesh = id_cast<Mesh *>(ob->data);
  if (!BKE_id_attributes_color_find(&mesh->id, mesh->active_color_attribute)) {
    BKE_report(reports, RPT_ERROR, "No active color attribute to bake to");
    return false;
  }

  /* Ensure mesh and editmesh topology are in sync. */
  editmode_load(bmain, ob);

  targets->images = MEM_new_zeroed<BakeImage>(__func__);
  targets->images_num = 1;

  targets->material_to_image = MEM_new_array_zeroed<Image *>(ob->totcol, __func__);
  targets->materials_num = ob->totcol;

  BakeImage *bk_image = &targets->images[0];
  bk_image->width = std::ceil(std::sqrt(mesh->corners_num));
  bk_image->height = bk_image->width;
  bk_image->offset = 0;
  bk_image->image = nullptr;

  targets->pixels_num = bk_image->width * bk_image->height;

  return true;
}

static int find_original_loop(const OffsetIndices<int> orig_faces,
                              const Span<int> orig_corner_verts,
                              const int *vert_origindex,
                              const int *poly_origindex,
                              const int poly_eval,
                              const int vert_eval)
{
  /* Get original vertex and face index. There is currently no loop mapping
   * in modifier stack evaluation. */
  const int vert_orig = vert_origindex[vert_eval];
  const int poly_orig_index = poly_origindex[poly_eval];

  if (vert_orig == ORIGINDEX_NONE || poly_orig_index == ORIGINDEX_NONE) {
    return ORIGINDEX_NONE;
  }

  /* Find matching loop with original vertex in original face. */
  const IndexRange orig_face = orig_faces[poly_orig_index];
  const int *poly_verts_orig = &orig_corner_verts[orig_face.start()];
  for (int j = 0; j < orig_face.size(); ++j) {
    if (poly_verts_orig[j] == vert_orig) {
      return orig_face.start() + j;
    }
  }

  return ORIGINDEX_NONE;
}

static void bake_targets_populate_pixels_color_attributes(BakeTargets *targets,
                                                          Object *ob,
                                                          Mesh *mesh_eval,
                                                          BakePixel *pixel_array)
{
  Mesh *mesh = id_cast<Mesh *>(ob->data);
  const int pixels_num = targets->pixels_num;

  /* Initialize blank pixels. */
  for (int i = 0; i < pixels_num; i++) {
    BakePixel *pixel = &pixel_array[i];

    pixel->primitive_id = -1;
    pixel->object_id = 0;
    pixel->seed = 0;
    pixel->du_dx = 0.0f;
    pixel->du_dy = 0.0f;
    pixel->dv_dx = 0.0f;
    pixel->dv_dy = 0.0f;
    pixel->uv[0] = 0.0f;
    pixel->uv[1] = 0.0f;
    pixel->is_margin = false;
  }

  /* Populate through adjacent triangles, first triangle wins. */
  const int corner_tris_num = poly_to_tri_count(mesh_eval->faces_num, mesh_eval->corners_num);
  int3 *corner_tris = MEM_new_array_uninitialized<int3>(corner_tris_num, __func__);

  const Span<int> corner_verts = mesh_eval->corner_verts();
  bke::mesh::corner_tris_calc(mesh_eval->vert_positions(),
                              mesh_eval->faces(),
                              corner_verts,
                              {corner_tris, corner_tris_num});
  const Span<int> tri_faces = mesh_eval->corner_tri_faces();

  /* For mapping back to original mesh in case there are modifiers. */
  const int *vert_origindex = static_cast<const int *>(
      CustomData_get_layer(&mesh_eval->vert_data, CD_ORIGINDEX));
  const int *poly_origindex = static_cast<const int *>(
      CustomData_get_layer(&mesh_eval->face_data, CD_ORIGINDEX));
  const OffsetIndices orig_faces = mesh->faces();
  const Span<int> orig_corner_verts = mesh->corner_verts();

  for (int i = 0; i < corner_tris_num; i++) {
    const int3 &tri = corner_tris[i];
    const int face_i = tri_faces[i];

    for (int j = 0; j < 3; j++) {
      uint l = tri[j];
      const int v = corner_verts[l];

      /* Map back to original loop if there are modifiers. */
      if (vert_origindex != nullptr && poly_origindex != nullptr) {
        l = find_original_loop(
            orig_faces, orig_corner_verts, vert_origindex, poly_origindex, face_i, v);
        if (l == ORIGINDEX_NONE || l >= mesh->corners_num) {
          continue;
        }
      }

      BakePixel *pixel = &pixel_array[l];

      if (pixel->primitive_id != -1) {
        continue;
      }

      pixel->primitive_id = i;

      /* Seed is the vertex, so that sampling noise is coherent for the same
       * vertex, but different corners can still have different normals,
       * materials and UVs. */
      pixel->seed = v;

      /* Barycentric coordinates. */
      if (j == 0) {
        pixel->uv[0] = 1.0f;
        pixel->uv[1] = 0.0f;
      }
      else if (j == 1) {
        pixel->uv[0] = 0.0f;
        pixel->uv[1] = 1.0f;
      }
      else if (j == 2) {
        pixel->uv[0] = 0.0f;
        pixel->uv[1] = 0.0f;
      }
    }
  }

  MEM_delete(corner_tris);
}

static void bake_result_add_to_rgba(float rgba[4], const float *result, const int channels_num)
{
  if (channels_num == 4) {
    add_v4_v4(rgba, result);
  }
  else if (channels_num == 3) {
    add_v3_v3(rgba, result);
    rgba[3] += 1.0f;
  }
  else {
    rgba[0] += result[0];
    rgba[1] += result[0];
    rgba[2] += result[0];
    rgba[3] += 1.0f;
  }
}

static void convert_float_color_to_byte_color(const ColorGeometry4f *float_colors,
                                              const int num,
                                              const bool is_noncolor,
                                              ColorGeometry4b *byte_colors)
{
  if (is_noncolor) {
    for (int i = 0; i < num; i++) {
      unit_float_to_uchar_clamp_v4(&byte_colors->r, float_colors[i]);
    }
  }
  else {
    for (int i = 0; i < num; i++) {
      linearrgb_to_srgb_uchar4(&byte_colors[i].r, float_colors[i]);
    }
  }
}

static bool bake_targets_output_vertex_colors(BakeTargets *targets, Object *ob)
{
  Mesh *mesh = id_cast<Mesh *>(ob->data);
  const StringRef attr_name = mesh->active_color_attribute;
  const bke::AttrDomain domain = [&]() {
    if (BMesh *bm = BKE_editmesh_bmesh_get_for_write(mesh)) {
      return BM_data_layer_lookup(*bm, attr_name).domain;
    }
    bke::AttributeAccessor attributes = mesh->attributes();
    return attributes.lookup_meta_data(attr_name)->domain;
  }();

  const int channels_num = targets->channels_num;
  const bool is_noncolor = targets->is_noncolor;
  const float *result = targets->result;

  if (domain == bke::AttrDomain::Point) {
    const int totvert = mesh->verts_num;
    const int totloop = mesh->corners_num;

    ColorGeometry4f *mcol = MEM_new_array_zeroed<ColorGeometry4f>(totvert, __func__);

    /* Accumulate float vertex colors in scene linear color space. */
    int *num_loops_for_vertex = MEM_new_array_zeroed<int>(mesh->verts_num, "num_loops_for_vertex");

    const Span<int> corner_verts = mesh->corner_verts();
    for (int i = 0; i < totloop; i++) {
      const int v = corner_verts[i];
      bake_result_add_to_rgba(mcol[v], &result[i * channels_num], channels_num);
      num_loops_for_vertex[v]++;
    }

    /* Normalize for number of loops. */
    for (int i = 0; i < totvert; i++) {
      if (num_loops_for_vertex[i] > 0) {
        mul_v4_fl(mcol[i], 1.0f / num_loops_for_vertex[i]);
      }
    }

    if (BMesh *bm = BKE_editmesh_bmesh_get_for_write(mesh)) {
      const BMDataLayerLookup attr = BM_data_layer_lookup(*bm, attr_name);
      BMVert *v;
      BMIter viter;
      int i = 0;
      BM_ITER_MESH (v, &viter, bm, BM_VERTS_OF_MESH) {
        void *data = BM_ELEM_CD_GET_VOID_P(v, attr.offset);
        if (attr.type == bke::AttrType::ColorFloat) {
          memcpy(data, &mcol[i], sizeof(MPropCol));
        }
        else if (attr.type == bke::AttrType::ColorByte) {
          convert_float_color_to_byte_color(
              &mcol[i], 1, is_noncolor, static_cast<ColorGeometry4b *>(data));
        }
        i++;
      }
    }
    else {
      bke::MutableAttributeAccessor attributes = mesh->attributes_for_write();
      bke::GSpanAttributeWriter attr = attributes.lookup_for_write_span(attr_name);
      if (attr.span.type().is<ColorGeometry4f>()) {
        memcpy(attr.span.data(), mcol, sizeof(ColorGeometry4f) * mesh->verts_num);
      }
      else if (attr.span.type().is<ColorGeometry4b>()) {
        convert_float_color_to_byte_color(
            mcol, totvert, is_noncolor, static_cast<ColorGeometry4b *>(attr.span.data()));
      }
      attr.finish();
    }

    MEM_delete(mcol);

    MEM_SAFE_DELETE(num_loops_for_vertex);
  }
  else if (domain == bke::AttrDomain::Corner) {
    if (BMesh *bm = BKE_editmesh_bmesh_get_for_write(mesh)) {
      const BMDataLayerLookup attr = BM_data_layer_lookup(*bm, attr_name);
      BMFace *f;
      BMIter fiter;
      int i = 0;
      BM_ITER_MESH (f, &fiter, bm, BM_FACES_OF_MESH) {
        BMLoop *l;
        BMIter liter;
        BM_ITER_ELEM (l, &liter, f, BM_LOOPS_OF_FACE) {
          ColorGeometry4f color;
          zero_v4(color);
          bake_result_add_to_rgba(color, &result[i * channels_num], channels_num);
          i++;

          void *data = BM_ELEM_CD_GET_VOID_P(l, attr.offset);
          if (attr.type == bke::AttrType::ColorFloat) {
            memcpy(data, &color, sizeof(MPropCol));
          }
          else if (attr.type == bke::AttrType::ColorByte) {
            convert_float_color_to_byte_color(
                &color, 1, is_noncolor, static_cast<ColorGeometry4b *>(data));
          }
        }
      }
    }
    else {
      bke::MutableAttributeAccessor attributes = mesh->attributes_for_write();
      bke::GSpanAttributeWriter attr = attributes.lookup_for_write_span(attr_name);
      if (attr.span.type().is<ColorGeometry4f>()) {
        MutableSpan colors = attr.span.typed<ColorGeometry4f>();
        for (int i = 0; i < mesh->corners_num; i++) {
          zero_v4(colors[i]);
          bake_result_add_to_rgba(colors[i], &result[i * channels_num], channels_num);
        }
      }
      else if (attr.span.type().is<ColorGeometry4b>()) {
        MutableSpan colors = attr.span.typed<ColorGeometry4b>();
        for (int i = 0; i < mesh->corners_num; i++) {
          ColorGeometry4f color;
          zero_v4(color);
          bake_result_add_to_rgba(color, &result[i * channels_num], channels_num);
          convert_float_color_to_byte_color(&color, 1, is_noncolor, &colors[i]);
        }
      }
      attr.finish();
    }
  }

  DEG_id_tag_update(&mesh->id, ID_RECALC_GEOMETRY);

  return true;
}

/* Bake Targets */

static bool bake_targets_init(const BakeAPIRender *bkr,
                              BakeTargets *targets,
                              Object *ob,
                              Object *ob_eval,
                              Array<uint32_t> &slot_image_uids,
                              ReportList *reports)
{
  if (bkr->target == R_BAKE_TARGET_IMAGE_TEXTURES) {
    if (bkr->save_mode == R_BAKE_SAVE_INTERNAL) {
      if (!bake_targets_init_internal(bkr, targets, ob_eval, slot_image_uids, reports)) {
        return false;
      }
    }
    else if (bkr->save_mode == R_BAKE_SAVE_EXTERNAL) {
      if (!bake_targets_init_external(bkr, targets, ob_eval, slot_image_uids, reports)) {
        return false;
      }
    }
  }
  else if (bkr->target == R_BAKE_TARGET_VERTEX_COLORS) {
    const AngeloMainThreadLock main_thread(bkr->angelo_wm_job);
    if (bake_has_been_canceled(bkr) || !bake_inputs_current(*bkr)) {
      return false;
    }
    if (!bake_targets_init_vertex_colors(bkr->main, targets, ob, reports)) {
      return false;
    }
  }

  if (targets->pixels_num == 0) {
    return false;
  }

  targets->is_noncolor = is_noncolor_pass(bkr->pass_type);
  targets->channels_num = RE_pass_depth(bkr->pass_type);
  targets->result = MEM_new_array_zeroed<float>(targets->channels_num * targets->pixels_num,
                                                "bake return pixels");

  return true;
}

static void bake_targets_populate_pixels(const BakeAPIRender *bkr,
                                         BakeTargets *targets,
                                         Object *ob,
                                         Mesh *mesh_eval,
                                         BakePixel *pixel_array)
{
  if (bkr->target == R_BAKE_TARGET_VERTEX_COLORS) {
    bake_targets_populate_pixels_color_attributes(targets, ob, mesh_eval, pixel_array);
  }
  else {
    RE_bake_pixels_populate(
        mesh_eval, pixel_array, targets->pixels_num, targets, bkr->uv_layer, bkr->margin);
  }
}

static bool bake_targets_output(const BakeAPIRender *bkr,
                                BakeTargets *targets,
                                Object *ob,
                                Object *ob_eval,
                                Mesh *mesh_eval,
                                BakePixel *pixel_array,
                                ReportList *reports)
{
  if (bkr->target == R_BAKE_TARGET_IMAGE_TEXTURES) {
    if (bkr->save_mode == R_BAKE_SAVE_INTERNAL) {
      return bake_targets_output_internal(bkr, targets, ob, pixel_array, reports, mesh_eval);
    }
    if (bkr->save_mode == R_BAKE_SAVE_EXTERNAL) {
      return bake_targets_output_external(
          bkr, targets, ob, ob_eval, mesh_eval, pixel_array, reports);
    }
  }
  else if (bkr->target == R_BAKE_TARGET_VERTEX_COLORS) {
    const AngeloMainThreadLock main_thread(bkr->angelo_wm_job);
    if (bake_has_been_canceled(bkr) || !bake_inputs_current(*bkr)) {
      return false;
    }
    return bake_targets_output_vertex_colors(targets, ob);
  }

  return false;
}

static void bake_targets_free(BakeTargets *targets)
{
  MEM_SAFE_DELETE(targets->images);
  MEM_SAFE_DELETE(targets->material_to_image);
  MEM_SAFE_DELETE(targets->result);
}

/* Angelo: multi-pass bakes (`angelo_passes`). */

static Vector<std::string> angelo_split(const std::string &text, const char separator)
{
  Vector<std::string> parts;
  size_t start = 0;
  while (true) {
    const size_t end = text.find(separator, start);
    parts.append(text.substr(start, end == std::string::npos ? std::string::npos : end - start));
    if (end == std::string::npos) {
      return parts;
    }
    start = end + 1;
  }
}

/** Read `angelo_passes`: one pass a line, "TYPE<tab>FILTER+FILTER<tab>IMAGE" (an empty filter: none). The first pass
 * becomes the bake's `pass_type`/`pass_filter`, which Blender's own checks read. A malformed line is kept as the
 * error #angelo_passes_check reports. */
static void angelo_passes_parse(BakeAPIRender *bkr, const std::string &text)
{
  bkr->angelo_passes.clear();
  bkr->angelo_passes_error = 0;
  bkr->angelo_passes_error_detail.clear();
  bkr->angelo_first_image = nullptr;
  if (text.empty()) {
    return;
  }
  for (const std::string &line : angelo_split(text, '\n')) {
    if (line.empty()) {
      continue; /* The first line the passes read: blank lines are skipped there too. */
    }
    const Vector<std::string> first = angelo_split(line, '\t');
    if (first.size() == 3) {
      bkr->angelo_first_image = static_cast<Image *>(
          BLI_findstring(&bkr->main->images, first[2].c_str(), offsetof(ID, name) + 2));
      bkr->angelo_first_image_uid = bkr->angelo_first_image ? bkr->angelo_first_image->id.session_uid : 0;
    }
    break;
  }
  for (const std::string &line : angelo_split(text, '\n')) {
    if (line.empty()) {
      continue;
    }
    const Vector<std::string> fields = angelo_split(line, '\t');
    if (fields.size() == 3 && fields[0] == "COVERAGE" && (fields[1].empty() || fields[1] == "HITS")) {
      Image *image = static_cast<Image *>(
          BLI_findstring(&bkr->main->images, fields[2].c_str(), offsetof(ID, name) + 2));
      bkr->angelo_passes.append(
          {SCE_PASS_EMIT, 0, image, image ? image->id.session_uid : 0, true, fields[1] == "HITS"});
      continue;
    }
    if (fields.size() == 3 && fields[0] == "AOV" && !fields[1].empty()) {
      Image *image = static_cast<Image *>(
          BLI_findstring(&bkr->main->images, fields[2].c_str(), offsetof(ID, name) + 2));
      bkr->angelo_passes.append({SCE_PASS_EMIT,
                                 0,
                                 image,
                                 image ? image->id.session_uid : 0,
                                 false,
                                 false,
                                 AngeloPassKind::Aov,
                                 fields[1]});
      continue;
    }
    if (fields.size() == 3 && (fields[0] == "LOW_POSITION" || fields[0] == "LOW_NORMAL") &&
        fields[1].empty())
    {
      Image *image = static_cast<Image *>(
          BLI_findstring(&bkr->main->images, fields[2].c_str(), offsetof(ID, name) + 2));
      bkr->angelo_passes.append({SCE_PASS_EMIT,
                                 0,
                                 image,
                                 image ? image->id.session_uid : 0,
                                 false,
                                 false,
                                 fields[0] == "LOW_NORMAL" ? AngeloPassKind::LowNormal :
                                                             AngeloPassKind::LowPosition,
                                 ""});
      continue;
    }
    int type = 0;
    if (fields.size() != 3 ||
        !RNA_enum_value_from_identifier(rna_enum_bake_pass_type_items, fields[0].c_str(), &type))
    {
      bkr->angelo_passes_error = 1;
      bkr->angelo_passes_error_detail = line;
      return;
    }
    int filter = 0;
    for (const std::string &part : angelo_split(fields[1], '+')) {
      int value = 0;
      if (part.empty()) {
        continue;
      }
      if (!RNA_enum_value_from_identifier(rna_enum_bake_pass_filter_type_items, part.c_str(), &value)) {
        bkr->angelo_passes_error = 2;
        bkr->angelo_passes_error_detail = part;
        return;
      }
      filter |= value;
    }
    Image *image = static_cast<Image *>(
        BLI_findstring(&bkr->main->images, fields[2].c_str(), offsetof(ID, name) + 2));
    bkr->angelo_passes.append({eScenePassType(type), filter, image, image ? image->id.session_uid : 0});
  }
  if (!bkr->angelo_passes.is_empty()) {
    bkr->pass_type = bkr->angelo_passes[0].pass_type;
    bkr->pass_filter = bkr->angelo_passes[0].pass_filter;
  }
}

/** The images of a float pass's buffer, tile by tile: (tile number, width, height); empty when one has no float buffer. */
static Vector<int3> angelo_float_tiles(Image *image)
{
  Vector<int3> tiles;
  for (ImageTile &tile : image->tiles) {
    ImageUser iuser;
    BKE_imageuser_default(&iuser);
    iuser.tile = tile.tile_number;
    void *lock;
    ImBuf *ibuf = BKE_image_acquire_ibuf(image, &iuser, &lock);
    /* A float RGBA buffer: a pass's writer stores four floats a texel (a file's scalar pass would be overrun). */
    const bool usable = ibuf && ibuf->float_data() && ibuf->channels == 4;
    const int3 found(tile.tile_number, ibuf ? ibuf->x : 0, ibuf ? ibuf->y : 0);
    BKE_image_release_ibuf(image, ibuf, lock);
    if (!usable) {
      return {};
    }
    tiles.append(found);
  }
  return tiles;
}

/** Check the recorded identities before reading any pass image, while the main thread is held. */
static bool angelo_pass_images_alive(const BakeAPIRender *bkr, ReportList *reports)
{
  Map<uint32_t, const Image *> pending;
  for (const AngeloBakePass &pass : bkr->angelo_passes) {
    pending.add_overwrite(pass.image_uid, pass.image);
  }
  for (const Image &image : bkr->main->images) {
    if (pending.lookup_default(image.id.session_uid, nullptr) == &image && !ID_IS_LINKED(&image.id)) {
      pending.remove(image.id.session_uid);
      if (pending.is_empty()) {
        return true;
      }
    }
  }
  BKE_report(reports, RPT_ERROR, "A pass's image of the multi-pass bake is missing or linked");
  return false;
}

/** Every destination checked before anything is cleared or baked: distinct float images of this file with exactly
 * the first one's tiles and sizes. For a guarded bake, the evaluated image table is checked in #angelo_target_check.
 * Other callers must also point every original material slot at the first pass's image. */
static bool angelo_passes_destinations_check(const BakeAPIRender *bkr, ReportList *reports)
{
  Image *first = bkr->angelo_passes[0].image;
  const Vector<int3> tiles = angelo_float_tiles(first);
  Set<const Image *> seen;
  for (const AngeloBakePass &pass : bkr->angelo_passes) {
    if (!seen.add(pass.image)) {
      BKE_report(reports, RPT_ERROR, "Each pass of a multi-pass bake has an image of its own");
      return false;
    }
    /* Only an image's own pixels: a Viewer or Render Result buffer is the compositor's or the render's, released
     * under locks a bake's writer never takes. */
    if (ELEM(pass.image->type, IMA_TYPE_R_RESULT, IMA_TYPE_COMPOSITE) ||
        !ELEM(pass.image->source, IMA_SRC_GENERATED, IMA_SRC_FILE, IMA_SRC_TILED))
    {
      BKE_reportf(reports,
                  RPT_ERROR,
                  "The pass image \"%s\" is not an image of its own pixels",
                  pass.image->id.name + 2);
      return false;
    }
    if (tiles.is_empty() || (pass.image != first && angelo_float_tiles(pass.image) != tiles)) {
      BKE_reportf(reports,
                  RPT_ERROR,
                  "The pass image \"%s\" is not a float image with the first pass image's tiles and sizes",
                  pass.image->id.name + 2);
      return false;
    }
  }
  if (bkr->angelo_image != 0) {
    return true;
  }
  Vector<Object *> objects;
  if (bkr->is_selected_to_active) {
    objects.append(bkr->ob);
  }
  else {
    for (const PointerRNA &ptr : bkr->selected_objects) {
      objects.append(static_cast<Object *>(ptr.data));
    }
  }
  for (Object *ob : objects) {
    for (int i = 0; i < ob->totcol; i++) {
      Image *image = nullptr;
      const bNode *node = nullptr;
      ED_object_get_active_image(ob, i + 1, &image, nullptr, &node, nullptr);
      if (node && !node->is_selected()) {
        image = nullptr;
      }
      if (image != first) {
        BKE_reportf(reports,
                    RPT_ERROR,
                    "The first pass image \"%s\" is not the active image of every material of \"%s\"",
                    first->id.name + 2,
                    ob->id.name + 2);
        return false;
      }
    }
  }
  return true;
}

/** Whether a multi-pass bake can run: every pass a type that needs no conversion after the bake (no normal or UV
 * pass), a filter Blender accepts, into a float image of this file baked internally into image textures. */
static bool angelo_passes_check(const BakeAPIRender *bkr, ReportList *reports)
{
  if (bkr->angelo_passes_error == 1) {
    BKE_reportf(reports,
                RPT_ERROR,
                "A pass of the bake is not a type, its filters and an image: %s",
                bkr->angelo_passes_error_detail.c_str());
    return false;
  }
  if (bkr->angelo_passes_error == 2) {
    BKE_reportf(
        reports, RPT_ERROR, "Unknown bake pass filter: %s", bkr->angelo_passes_error_detail.c_str());
    return false;
  }
  if (bkr->angelo_passes.is_empty()) {
    return true;
  }
  if (bkr->target != R_BAKE_TARGET_IMAGE_TEXTURES || bkr->save_mode != R_BAKE_SAVE_INTERNAL) {
    BKE_report(reports, RPT_ERROR, "A multi-pass bake bakes into images inside the file");
    return false;
  }
  /* One object baked onto: its images are replaced whole by each pass's write, so nothing is cleared before every
   * destination of the evaluated object has been checked (#angelo_pass_targets). */
  if (!bkr->is_selected_to_active && bkr->selected_objects.size() != 1) {
    BKE_report(reports, RPT_ERROR, "A multi-pass bake bakes onto one object");
    return false;
  }
  if (bkr->angelo_passes[0].coverage || bkr->angelo_passes[0].kind != AngeloPassKind::Standard) {
    BKE_report(reports, RPT_ERROR, "A multi-pass bake's first pass is a bake pass");
    return false;
  }
  const bool normal_primary = (bkr->angelo_passes[0].pass_type == SCE_PASS_NORMAL);
  for (int idx = 0; idx < bkr->angelo_passes.size(); idx++) {
    const AngeloBakePass &pass = bkr->angelo_passes[idx];
    if (pass.pass_type == SCE_PASS_UV) {
      BKE_report(reports, RPT_ERROR, "A multi-pass bake takes no normal or UV pass");
      return false;
    }
    if (pass.pass_type == SCE_PASS_NORMAL && idx > 0) {
      BKE_report(reports, RPT_ERROR, "A multi-pass bake takes no normal or UV pass");
      return false;
    }
    if (normal_primary && idx > 0 && !pass.coverage && pass.kind == AngeloPassKind::Standard) {
      BKE_report(reports, RPT_ERROR, "A multi-pass bake takes no normal or UV pass");
      return false;
    }
    if (pass.coverage || pass.kind != AngeloPassKind::Standard) {
      continue;
    }
    if (!bake_pass_filter_check(pass.pass_type, pass.pass_filter, reports)) {
      return false;
    }
  }
  return angelo_pass_images_alive(bkr, reports) && angelo_passes_destinations_check(bkr, reports);
}

/** The targets of one pass: the bake's own (found from the materials' active image nodes, which must all be one
 * image) with that image replaced by the pass's, whose tiles and sizes must match it, and the pass's own channels
 * and result buffer. Returns false (reported) when the pass's image does not match. */
static bool angelo_pass_targets(const BakeAPIRender *bkr,
                                const BakeTargets &base,
                                const AngeloBakePass &pass,
                                const Image *first,
                                BakeTargets *targets,
                                ReportList *reports)
{
  *targets = base;
  targets->images = MEM_new_array_zeroed<BakeImage>(base.images_num, __func__);
  targets->material_to_image = MEM_new_array_zeroed<Image *>(base.materials_num, __func__);
  targets->result = nullptr;
  Image *shared = base.images_num ? base.images[0].image : nullptr;
  for (int i = 0; i < base.materials_num; i++) {
    Image *image = base.material_to_image[i];
    /* The evaluated guard has already proved that no face reaches an empty slot. Keep those slots empty. */
    if (image != shared && !(bkr->angelo_image != 0 && image == nullptr)) {
      BKE_report(reports, RPT_ERROR, "A multi-pass bake bakes every material into one image");
      return false;
    }
    targets->material_to_image[i] = image ? pass.image : nullptr;
  }
  /* The evaluated table must bake into the first pass's image. */
  if (shared != first) {
    BKE_reportf(reports,
                RPT_ERROR,
                "The evaluated materials do not bake into the first pass image \"%s\"",
                first->id.name + 2);
    return false;
  }
  for (int i = 0; i < base.images_num; i++) {
    targets->images[i] = base.images[i];
    targets->images[i].image = pass.image;
    targets->images[i].angelo_image_uid = pass.image_uid;
    if (BKE_image_get_tile(pass.image, base.images[i].tile_number) == nullptr) {
      BKE_reportf(reports,
                  RPT_ERROR,
                  "The pass image \"%s\" has no tile %d of the bake's size",
                  pass.image->id.name + 2,
                  base.images[i].tile_number);
      return false;
    }
    ImageUser iuser;
    BKE_imageuser_default(&iuser);
    iuser.tile = base.images[i].tile_number;
    void *lock;
    ImBuf *ibuf = BKE_image_acquire_ibuf(pass.image, &iuser, &lock);
    const bool same = ibuf && ibuf->x == base.images[i].width && ibuf->y == base.images[i].height;
    BKE_image_release_ibuf(pass.image, ibuf, lock);
    if (same) {
      angelo_destination_record(&targets->images[i], bkr); /* This pass's own image; no buffer held. */
    }
    if (!same) {
      BKE_reportf(reports,
                  RPT_ERROR,
                  "The pass image \"%s\" has no tile %d of the bake's size",
                  pass.image->id.name + 2,
                  base.images[i].tile_number);
      return false;
    }
  }
  /* A coverage, AOV or low-poly geometry pass: linear float data, never colour managed. */
  targets->is_noncolor = pass.coverage || pass.kind != AngeloPassKind::Standard ||
                         is_noncolor_pass(pass.pass_type);
  targets->channels_num = pass.coverage ? 4 : RE_pass_depth(pass.pass_type);
  targets->result = MEM_new_array_zeroed<float>(size_t(targets->channels_num) * targets->pixels_num,
                                                "bake pass pixels");
  return true;
}

/** A coverage pass's result: 1 in every component at each texel whose result a bake pass takes (#RE_bake_engine
 * copies a pass's result where its pixel has a primitive: the target's own, or the hit source's when baking from
 * sources), 0 elsewhere. Written as the passes are (their mask, their margin), it is where they wrote. */
static void angelo_coverage_fill(const BakeTargets &targets, const BakePixel *pixels)
{
  for (size_t i = 0; i < size_t(targets.pixels_num); i++) {
    const float value = (pixels[i].primitive_id != -1 && !pixels[i].is_margin) ? 1.0f : 0.0f;
    float *texel = targets.result + i * 4;
    texel[0] = texel[1] = texel[2] = texel[3] = value;
  }
}

/** Angelo: evaluate low-poly world position or world normal directly from the populated low-poly
 * bake pixels and evaluated mesh in C++, avoiding two full Cycles bake sessions for high-to-low height. */
static void angelo_low_geometry_fill(const BakeTargets &targets,
                                     const BakePixel *pixels,
                                     Mesh *mesh_eval,
                                     const float mat_low[4][4],
                                     const bool is_normal)
{
  const int tottri = poly_to_tri_count(mesh_eval->faces_num, mesh_eval->corners_num);
  Array<int3> corner_tris(tottri);
  const Span<float3> positions = mesh_eval->vert_positions();
  const Span<int> corner_verts = mesh_eval->corner_verts();
  bke::mesh::corner_tris_calc(positions, mesh_eval->faces(), corner_verts, corner_tris);
  const Span<float3> corner_normals = is_normal ? mesh_eval->corner_normals() : Span<float3>{};
  float imat_low[4][4];
  if (is_normal) {
    invert_m4_m4(imat_low, mat_low);
  }
  threading::parallel_for(IndexRange(targets.pixels_num), 4096, [&](const IndexRange range) {
    for (const int64_t i : range) {
      float *texel = targets.result + i * 4;
      const BakePixel &px = pixels[i];
      if (px.primitive_id < 0 || px.primitive_id >= tottri || px.is_margin) {
        texel[0] = texel[1] = texel[2] = texel[3] = 0.0f;
        continue;
      }
      const int3 &tri = corner_tris[px.primitive_id];
      const float u = px.uv[0];
      const float v = px.uv[1];
      const float w = 1.0f - u - v;
      if (is_normal) {
        float n[3];
        const float3 &n0 = corner_normals[tri[0]];
        const float3 &n1 = corner_normals[tri[1]];
        const float3 &n2 = corner_normals[tri[2]];
        n[0] = u * n0[0] + v * n1[0] + w * n2[0];
        n[1] = u * n0[1] + v * n1[1] + w * n2[1];
        n[2] = u * n0[2] + v * n1[2] + w * n2[2];
        mul_transposed_mat3_m4_v3(imat_low, n);
        normalize_v3(n);
        texel[0] = n[0];
        texel[1] = n[1];
        texel[2] = n[2];
        texel[3] = 1.0f;
      }
      else {
        float p[3];
        const float3 &p0 = positions[corner_verts[tri[0]]];
        const float3 &p1 = positions[corner_verts[tri[1]]];
        const float3 &p2 = positions[corner_verts[tri[2]]];
        p[0] = u * p0[0] + v * p1[0] + w * p2[0];
        p[1] = u * p0[1] + v * p1[1] + w * p2[1];
        p[2] = u * p0[2] + v * p1[2] + w * p2[2];
        mul_m4_v3(mat_low, p);
        texel[0] = p[0];
        texel[1] = p[1];
        texel[2] = p[2];
        texel[3] = 1.0f;
      }
    }
  });
}

/** A multi-pass bake's outcome on its first pass image, on the main thread once it ended: `angelo_bake_complete`
 * 1 when every pass baked and was written, 0 otherwise (a Stop, a deadline, an error). Its caller (Angelo's
 * texture-set steps) reads it rather than the images' changed state, which a partial write also sets. */
static void angelo_mark(const BakeAPIRender *bkr, const bool complete)
{
  Image *image = bkr->angelo_first_image;
  /* Never on an image the bake would never write: a linked one, a Viewer or Render Result; nor one removed while it
   * baked (compared by address, never read). */
  if (image == nullptr || !angelo_image_alive(bkr->main, image, bkr->angelo_first_image_uid) || ID_IS_LINKED(&image->id) || ID_IS_OVERRIDE_LIBRARY(&image->id) ||
      ELEM(image->type, IMA_TYPE_R_RESULT, IMA_TYPE_COMPOSITE) ||
      !ELEM(image->source, IMA_SRC_GENERATED, IMA_SRC_FILE, IMA_SRC_TILED))
  {
    return;
  }
  IDProperty *group = IDP_EnsureProperties(&image->id);
  IDP_ReplaceInGroup(group, bke::idprop::create("angelo_bake_complete", complete ? 1 : 0).release());
}

/** Angelo, on the main thread: this run's refusals (#bake_targets_output_internal), carried on the bake's scene as
 * `angelo_bake_stale`: the session UIDs of the images whose write was refused because they changed or were removed
 * while it baked (none of their tiles written), so its caller (Angelo's texture-set steps and bake jobs) can put the
 * other images back, say which, and offer the bake again, also when the image is gone.
 * `starting`: removed at the start of each run, so no earlier run's refusal stands for this one. */
static void angelo_mark_stale(BakeAPIRender *bkr, const bool starting = false)
{
  if (!starting && bkr->inputs && bkr->inputs->texture_set) {
    return; /* The owning watch carries the result independently of the scene's next bake. */
  }
  Scene *scene = bkr->scene;
  if (scene == nullptr || ID_IS_LINKED(&scene->id)) {
    return;
  }
  if (starting || bkr->angelo_stale.is_empty()) {
    if (IDProperty *group = IDP_GetProperties(&scene->id)) {
      if (IDProperty *mark = IDP_GetPropertyFromGroup(group, "angelo_bake_stale")) {
        IDP_FreeFromGroup(group, mark);
      }
    }
  }
  else {
    IDProperty *group = IDP_EnsureProperties(&scene->id);
    Vector<int32_t> uids;
    for (const uint32_t uid : bkr->angelo_stale) {
      uids.append(int32_t(uid));
    }
    IDP_ReplaceInGroup(group, bke::idprop::create("angelo_bake_stale", uids.as_span()).release());
  }
  bkr->angelo_stale.clear();
}

/** Its outcome once this run ended (main thread): 1 only when this run baked and wrote every pass. Each run first
 * clears it (#angelo_mark at its start), so an earlier run's 1 never stands for a later refused or failed one. */
static void angelo_mark_complete(const BakeAPIRender *bkr)
{
  angelo_mark(bkr, bkr->angelo_ok);
}

static void angelo_pass_targets_free(BakeTargets *targets)
{
  MEM_SAFE_DELETE(targets->images);
  MEM_SAFE_DELETE(targets->material_to_image);
  MEM_SAFE_DELETE(targets->result);
}

/**
 * Bake every pass of `angelo_passes` with the texels already found (`pixel_array`, and the high-poly objects'
 * when baking from them), each into its own image, in ONE engine session: #RE_bake_engine keeps the engine between
 * passes, so the renderer syncs the scene and loads its kernels once; each pass samples as a bake of its own would
 * (the renderer restores its per-pass settings after each), and what a pass changes (a Shadow pass's shadow catcher,
 * another source) is synced again, which can rebuild the BVH. The results are written as
 * Blender writes one pass's. Returns whether every pass baked and was written.
 */
static bool angelo_bake_passes(const BakeAPIRender *bkr,
                               Depsgraph *depsgraph,
                               Object *ob_low,
                               Object *ob_low_eval,
                               Mesh *me_low_eval,
                               Mesh *me_low_geom,
                               const BakeHighPolyData *highpoly,
                               const int highpoly_num,
                               const BakePixel *pixel_array_low,
                               const BakePixel *pixel_array_high,
                               const BakeTargets &base,
                               ReportList *reports)
{
  Render *re = bkr->render;
  const int passes_num = int(bkr->angelo_passes.size());
  Array<BakeTargets> targets(passes_num);
  for (BakeTargets &each : targets) {
    each = BakeTargets{};
  }
  bool ok = true;
  /* Every material the evaluated object renders with is in the bake's table: a modifier may give it materials the
   * object's slots do not have (Geometry Nodes' Set Material), whose faces Blender would bake through the last
   * slot's image. A face index past every material is clamped to the last one by Blender's renderer too, as for
   * any bake. */
  if (bkr->angelo_image == 0 && BKE_object_material_count_eval(ob_low_eval) > base.materials_num) {
    BKE_reportf(reports,
                RPT_ERROR,
                "\"%s\" has faces of a material slot the bake has no image for",
                ob_low->id.name + 2);
    ok = false;
  }
  {
    /* Angelo: each pass image's size and record from one snapshot, while the main thread is held. */
    const AngeloMainThreadLock main_thread(bkr->angelo_wm_job);
    ok = ok && angelo_pass_images_alive(bkr, reports);
    for (int p = 0; p < passes_num && ok; p++) {
      ok = angelo_pass_targets(
          bkr, base, bkr->angelo_passes[p], bkr->angelo_passes[0].image, &targets[p], reports);
    }
  }
  /* Every (object, pass) in one session; a further object changes the bake target, which the renderer syncs. The
   * engine is the bake's own between passes (`kept`), never the scene's; an engine without that contract bakes each
   * pass afresh. */
  RenderEngine *kept = nullptr;
  RenderEngine **keep = RE_bake_engine_keeps_session(re) ? &kept : nullptr;
  const int objects_num = bkr->is_selected_to_active ? highpoly_num : 1;
  /* Progress slots: one per (source, baked pass), then one for writing every pass. A pass k of n starts at k/(n+1). */
  BakeAPIRender *progress = const_cast<BakeAPIRender *>(bkr);
  Vector<const char *> aov_names;
  Vector<float *> aov_results;
  int baked_num = 0;
  for (int p = 0; p < passes_num; p++) {
    const AngeloBakePass &pass = bkr->angelo_passes[p];
    if (pass.kind == AngeloPassKind::Aov && ok) {
      aov_names.append(pass.aov_name.c_str());
      aov_results.append(targets[p].result);
    }
    baked_num += (pass.coverage || pass.kind != AngeloPassKind::Standard) ? 0 : 1;
  }
  const float slots = float(objects_num * baked_num + 1);
  int slot = 0;
  for (int i = 0; i < objects_num && ok; i++) {
    for (int p = 0; p < passes_num && ok; p++) {
      if (bake_has_been_canceled(bkr)) {
        ok = false;
        break;
      }
      const AngeloBakePass &pass = bkr->angelo_passes[p];
      if (pass.coverage) {
        continue; /* No engine bakes it: #angelo_coverage_fill. */
      }
      if (pass.kind != AngeloPassKind::Standard) {
        continue; /* AOV passes ride on pass 0; low-poly geometry is evaluated directly in C++. */
      }
      Object *object = bkr->is_selected_to_active ? highpoly[i].ob_eval : ob_low_eval;
      progress->angelo_progress_base = float(slot++) / slots;
      progress->angelo_progress_span = 1.0f / slots;
      bake_progress_update(progress, 0.0f);
      /* Each engine bake names its images' render layers afresh (engine.cc render_result_from_bake keeps the first
       * name, and matches the result to the image by it). A session kept across passes names every bake's layer
       * anew, so a name left from the previous source would drop this source's result. */
      for (int k = 0; k < targets[p].images_num; k++) {
        targets[p].images[k].render_layer_name[0] = '\0';
      }
      if (p == 0 && !aov_names.is_empty()) {
        ok = RE_bake_engine(re,
                            depsgraph,
                            object,
                            bkr->is_selected_to_active ? i : 0,
                            bkr->is_selected_to_active ? pixel_array_high : pixel_array_low,
                            &targets[p],
                            pass.pass_type,
                            pass.pass_filter,
                            targets[p].result,
                            keep,
                            aov_names.data(),
                            aov_results.data(),
                            int(aov_names.size()));
      }
      else {
        ok = RE_bake_engine(re,
                            depsgraph,
                            object,
                            bkr->is_selected_to_active ? i : 0,
                            bkr->is_selected_to_active ? pixel_array_high : pixel_array_low,
                            &targets[p],
                            pass.pass_type,
                            pass.pass_filter,
                            targets[p].result,
                            keep);
      }
      if (!ok) {
        BKE_reportf(reports,
                    RPT_ERROR,
                    "Error baking from object \"%s\"",
                    (bkr->is_selected_to_active ? highpoly[i].ob : ob_low)->id.name + 2);
      }
    }
  }
  RE_bake_engine_release(&kept);
  if (ok && bake_has_been_canceled(bkr)) {
    ok = false;
  }
  /* Angelo: when pass 0 is NORMAL (multi-AOV PBR bake), convert its world-space normals to the
   * requested space before writing. */
  if (ok && bkr->angelo_passes[0].pass_type == SCE_PASS_NORMAL) {
    switch (bkr->normal_space) {
      case R_BAKE_SPACE_WORLD: {
        if (!((bkr->normal_swizzle[0] == R_BAKE_POSX) && (bkr->normal_swizzle[1] == R_BAKE_POSY) &&
              (bkr->normal_swizzle[2] == R_BAKE_POSZ)))
        {
          RE_bake_normal_world_to_world(pixel_array_low,
                                        targets[0].pixels_num,
                                        targets[0].channels_num,
                                        targets[0].result,
                                        bkr->normal_swizzle);
        }
        break;
      }
      case R_BAKE_SPACE_OBJECT: {
        RE_bake_normal_world_to_object(pixel_array_low,
                                       targets[0].pixels_num,
                                       targets[0].channels_num,
                                       targets[0].result,
                                       ob_low_eval,
                                       bkr->normal_swizzle);
        break;
      }
      case R_BAKE_SPACE_TANGENT: {
        if (bkr->is_selected_to_active) {
          RE_bake_normal_world_to_tangent(pixel_array_low,
                                          targets[0].pixels_num,
                                          targets[0].channels_num,
                                          targets[0].result,
                                          me_low_eval,
                                          bkr->normal_swizzle,
                                          ob_low_eval->object_to_world().ptr());
        }
        else {
          Mesh *me_nores = nullptr;
          ModifierData *md = nullptr;
          ModifierMode mode = ModifierMode(0);
          Array<BakePixel> nores_pixels;
          const BakePixel *tangent_pixels = pixel_array_low;

          BKE_object_eval_reset(ob_low_eval);
          md = BKE_modifiers_findby_type(ob_low_eval, eModifierType_Multires);
          if (md) {
            mode = md->mode;
            md->mode &= ~eModifierMode_Render;
            me_nores = BKE_mesh_new_from_object(nullptr, ob_low_eval, false, false, true);
            if (me_nores->uv_map_names().is_empty()) {
              BKE_reportf(reports,
                          RPT_ERROR,
                          "No UV map found in the evaluated object \"%s\"",
                          ob_low->id.name + 2);
              BKE_id_free(nullptr, &me_nores->id);
              md->mode = mode;
              ok = false;
              break;
            }
            nores_pixels.reinitialize(targets[0].pixels_num);
            bake_targets_populate_pixels(bkr, &targets[0], ob_low, me_nores, nores_pixels.data());
            tangent_pixels = nores_pixels.data();
          }
          RE_bake_normal_world_to_tangent(tangent_pixels,
                                          targets[0].pixels_num,
                                          targets[0].channels_num,
                                          targets[0].result,
                                          me_nores ? me_nores : me_low_eval,
                                          bkr->normal_swizzle,
                                          ob_low_eval->object_to_world().ptr());
          if (md) {
            BKE_id_free(nullptr, &me_nores->id);
            md->mode = mode;
          }
        }
        break;
      }
      default:
        break;
    }
  }
  for (int p = 0; p < passes_num && ok; p++) {
    if (bkr->angelo_passes[p].coverage) {
      angelo_coverage_fill(targets[p], bkr->is_selected_to_active ? pixel_array_high : pixel_array_low);
    }
    else if (bkr->angelo_passes[p].kind == AngeloPassKind::LowPosition ||
             bkr->angelo_passes[p].kind == AngeloPassKind::LowNormal)
    {
      angelo_low_geometry_fill(targets[p],
                               pixel_array_low,
                               me_low_geom,
                               ob_low_eval->object_to_world().ptr(),
                               bkr->angelo_passes[p].kind == AngeloPassKind::LowNormal);
    }
  }
  /* Every pass writes into images of the same tiles, sizes and texels: the margin around the faces is found for the
   * first and replayed for the others (RE_texture_margin.h), as finding it again would give. */
  Array<TextureMarginReplay> margins(base.images_num);
  progress->angelo_progress_base = float(slots - 1.0f) / slots;
  progress->angelo_progress_span = 1.0f / slots;
  for (int p = 0; p < passes_num && ok; p++) {
    bake_progress_update(progress, float(p) / float(passes_num));
    if (bake_has_been_canceled(bkr)) { /* Stopped while the passes were written: the rest are not. */
      ok = false;
      break;
    }
    BakeAPIRender pass_bkr = *bkr;
    pass_bkr.angelo_margins = &margins;
    pass_bkr.pass_type = bkr->angelo_passes[p].pass_type;
    pass_bkr.pass_filter = bkr->angelo_passes[p].pass_filter;
    pass_bkr.margin_type = (pass_bkr.pass_type == SCE_PASS_NORMAL &&
                            bkr->normal_space == R_BAKE_SPACE_TANGENT) ?
                               R_BAKE_EXTEND :
                               bkr->angelo_pass_margin_type;
    if (bkr->angelo_passes[p].hits) {
      pass_bkr.margin = 0; /* The hits as the bake found them, before any margin. */
    }
    if (bkr->angelo_passes[p].coverage) {
      pass_bkr.is_clear = true; /* A mask replaces its whole buffer: no earlier value stays at a texel it skips. */
    }
    ok = bake_targets_output(
        &pass_bkr, &targets[p], ob_low, ob_low_eval, me_low_eval, const_cast<BakePixel *>(pixel_array_low), reports);
    for (const uint32_t uid : pass_bkr.angelo_stale) { /* The pass's copy collected them: the bake's own. */
      progress->angelo_stale.append_non_duplicates(uid);
    }
    bake_targets_refresh(bkr, &targets[p]);
  }
  progress->angelo_progress_base = 0.0f;
  progress->angelo_progress_span = 1.0f;
  /* A Stop that came while the last pass was written: the bake ends cancelled, as one stopped earlier. */
  if (ok && bake_has_been_canceled(bkr)) {
    ok = false;
  }
  /* The outcome, for #angelo_mark_complete: a partial write (a Stop or deadline while writing) is never complete,
   * and the images keep their changed state (Save All Modified still sees what was written; review r4 S1). */
  progress->angelo_ok = ok;
  for (BakeTargets &each : targets) {
    angelo_pass_targets_free(&each);
  }
  return ok;
}

/* Main Bake Logic */

static CLG_LogRef LOG_BAKE_GUARD = {"angelo.bake.guard"};

static double angelo_guard_start()
{
  return CLOG_CHECK(&LOG_BAKE_GUARD, CLG_LEVEL_INFO) ? BLI_time_now_seconds() : 0.0;
}

static void angelo_guard_time(const double start,
                              const char *role,
                              const Object &object,
                              const Mesh &mesh)
{
  if (start != 0.0) {
    CLOG_INFO(&LOG_BAKE_GUARD,
              "Bake guard %s '%s': %d faces, %.3f ms",
              role,
              object.id.name + 2,
              mesh.faces_num,
              1000.0 * (BLI_time_now_seconds() - start));
  }
}

static bool angelo_unstaged_material(const Object &object, ReportList *reports)
{
  BKE_reportf(reports,
              RPT_ERROR,
              "\"%s\" renders with a material the bake did not prepare; bake it again",
              object.id.name + 2);
  return false;
}

static bool angelo_shading_check(const BakeAPIRender &bkr,
                                 Object &object_eval,
                                 const Mesh &mesh,
                                 const Span<bool> used,
                                 Set<uint32_t> &missing,
                                 ReportList *reports)
{
  if (mesh.faces_num > 0 && used.is_empty()) {
    return angelo_unstaged_material(object_eval, reports); /* Cycles' default surface. */
  }
  for (const int slot : used.index_range()) {
    if (!used[slot]) {
      continue;
    }
    const Material *material = BKE_angelo_object_material_shaded(&object_eval, slot);
    const uint32_t uid = material != nullptr ? DEG_get_original(material)->id.session_uid : 0;
    if (!bkr.angelo_materials.contains(uid)) {
      return angelo_unstaged_material(object_eval, reports);
    }
    missing.remove(uid);
  }
  return true;
}

/** Check the target's image table independently of which shaders the step bakes. */
static bool angelo_target_check(const BakeAPIRender &bkr,
                                Depsgraph *depsgraph,
                                Object &object_eval,
                                const Mesh &mesh,
                                const Span<uint32_t> slot_image_uids,
                                Set<uint32_t> &missing,
                                ReportList *reports)
{
  const bool check_image = bkr.angelo_image != 0 && bkr.target == R_BAKE_TARGET_IMAGE_TEXTURES;
  if (!bkr.angelo_materials_given && !check_image) {
    return true;
  }
  if (bkr.angelo_materials_given) {
    if (bkr.angelo_materials.is_empty()) {
      return angelo_unstaged_material(object_eval, reports);
    }
    const ViewLayer *view_layer_eval = DEG_get_evaluated_view_layer(depsgraph);
    if ((view_layer_eval ? view_layer_eval : bkr.view_layer)->mat_override != nullptr) {
      BKE_reportf(reports,
                  RPT_ERROR,
                  "The view layer's Material Override renders in place of every material, so \"%s\" can't be baked "
                  "there",
                  object_eval.id.name + 2);
      return false;
    }
  }

  const bool check_shading = bkr.angelo_materials_given && !bkr.is_selected_to_active;
  Array<bool> used(check_shading ? BKE_object_material_count_eval(&object_eval) : 0, false);
  Array<bool> reached(check_image ? slot_image_uids.size() : 0, false);
  BKE_angelo_bake_mesh_used_material_slots(&mesh, used, reached);
  if (check_image) {
    /* The writer touches every registered image. An unused slot may have no image. */
    bool valid = true, has_expected_image = false;
    for (const int slot : reached.index_range()) {
      const uint32_t uid = slot_image_uids[slot];
      const bool expected = uid == bkr.angelo_image;
      has_expected_image |= expected;
      valid &= expected || (uid == 0 && !reached[slot]);
    }
    if (!valid || !has_expected_image) {
      BKE_reportf(reports,
                  RPT_ERROR,
                  "A material of \"%s\" as it renders does not bake into the bake's image",
                  object_eval.id.name + 2);
      return false;
    }
  }
  return !check_shading || angelo_shading_check(bkr, object_eval, mesh, used, missing, reports);
}

static bool angelo_required_materials_check(const Set<uint32_t> &missing, ReportList *reports)
{
  if (missing.is_empty()) {
    return true;
  }
  BKE_report(reports,
             RPT_ERROR,
             "A material required by the bake no longer shades any faces. "
             "Check the material assignments and try again.");
  return false;
}

static bool bake(const BakeAPIRender *bkr,
                 Object *ob_low,
                 const Span<PointerRNA> selected_objects,
                 ReportList *reports)
{
  /* Angelo: a bake run synchronously is its own writer job (begun inside a script region when a script ran it); a
   * job's thread has the job's (BLI_angelo_writers.hh). */
  const angelo_writers::OwnJob angelo_writer;
  Render *re = bkr->render;
  Main *bmain = bkr->main;
  Scene *scene = bkr->scene;
  ViewLayer *view_layer = bkr->view_layer;

  /* We build a depsgraph for the baking,
   * so we don't need to change the original data to adjust visibility and modifiers. */
  Depsgraph *depsgraph;
  std::optional<AngeloMainThreadLock> evaluation_lock(std::in_place, bkr->angelo_wm_job);
  const double evaluation_start = angelo_guard_start();
  /* Declared before the first `goto cleanup`: see the evaluation below. */
  bool guarded_evaluation = false;
  double locked_seconds = 0.0;
  double relock_start = 0.0;
  {
    if (bake_has_been_canceled(bkr)) {
      return false;
    }
    if (bkr->inputs) {
      std::scoped_lock lock(bake_inputs_mutex);
      bkr->inputs->building_graph = true;
      for (const Scene &input_scene : bmain->scenes) {
        for (const ViewLayer &layer : input_scene.view_layers) {
          bkr->inputs->layers.add_overwrite(&layer, layer.runtime->lifetime);
        }
      }
    }
    depsgraph = DEG_graph_new(bmain, scene, view_layer, DAG_EVAL_RENDER);
    /* Ensure meshes are generated even for objects with animated visibility, see: #107426. */
    DEG_disable_visibility_optimization(depsgraph);
    DEG_graph_build_from_view_layer(depsgraph);
  }

  bool ok = false;

  Object *ob_cage = nullptr;
  Object *ob_cage_eval = nullptr;
  Object *ob_low_eval = nullptr;

  BakeHighPolyData *highpoly = nullptr;
  int highpoly_num = 0;

  Mesh *me_low_eval = nullptr;
  Mesh *me_cage_eval = nullptr;

  int multires_uid = 0;
  short mmd_uv_smooth_low = 0;

  BakePixel *pixel_array_low = nullptr;
  BakePixel *pixel_array_high = nullptr;

  BakeTargets targets = {nullptr};
  Array<uint32_t> slot_image_uids;
  /* Standalone callers can still declare required materials. A watched texture set checks
   * revisions across all steps, including edits that keep the same materials on some faces. */
  Set<uint32_t> missing_materials = bkr->inputs && bkr->inputs->texture_set ?
                                        Set<uint32_t>() :
                                        bkr->angelo_required_materials;

  const bool preserve_origindex = (bkr->target == R_BAKE_TARGET_VERTEX_COLORS);
  const bool check_valid_uv_map = (bkr->target == R_BAKE_TARGET_IMAGE_TEXTURES);

  RE_bake_engine_set_engine_parameters(re, bmain, scene);

  if (!RE_bake_has_engine(re)) {
    BKE_report(reports, RPT_ERROR, "Current render engine does not support baking");
    goto cleanup;
  }

  if (!bkr->uv_layer.empty()) {
    Mesh *mesh = id_cast<Mesh *>(ob_low->data);
    const bke::AttributeAccessor attributes = mesh->attributes();
    if (!bke::mesh::is_uv_map(attributes.lookup_meta_data(bkr->uv_layer))) {
      BKE_reportf(reports,
                  RPT_ERROR,
                  "No UV layer named \"%s\" found in the object \"%s\"",
                  bkr->uv_layer.c_str(),
                  ob_low->id.name + 2);
      goto cleanup;
    }
  }

  if (bkr->is_selected_to_active) {
    highpoly_num = 0;

    for (const PointerRNA &ptr : selected_objects) {
      Object *ob_iter = static_cast<Object *>(ptr.data);

      if (ob_iter == ob_low) {
        continue;
      }

      highpoly_num++;
    }

    if (bkr->is_cage && bkr->custom_cage[0] != '\0') {
      ob_cage = bkr->custom_cage_object;

      if (ob_cage == nullptr || ob_cage->type != OB_MESH) {
        BKE_report(reports, RPT_ERROR, "No valid cage object");
        goto cleanup;
      }
      else {
        ob_cage_eval = DEG_get_evaluated(depsgraph, ob_cage);
        if (ob_cage_eval) {
          ob_cage_eval->visibility_flag |= OB_HIDE_RENDER;
          ob_cage_eval->base_flag &= ~(BASE_ENABLED_AND_MAYBE_VISIBLE_IN_VIEWPORT |
                                       BASE_ENABLED_RENDER);
        }
      }
    }
  }

  /* for multires bake, use linear UV subdivision to match low res UVs */
  if (bkr->pass_type == SCE_PASS_NORMAL && bkr->normal_space == R_BAKE_SPACE_TANGENT &&
      !bkr->is_selected_to_active)
  {
    if (bake_has_been_canceled(bkr)) {
      goto cleanup;
    }
    auto *multires = reinterpret_cast<MultiresModifierData *>(
        BKE_modifiers_findby_type(ob_low, eModifierType_Multires));
    if (multires) {
      multires_uid = multires->modifier.persistent_uid;
      mmd_uv_smooth_low = multires->uv_smooth;
      multires->uv_smooth = SUBSURF_UV_SMOOTH_NONE;
    }
  }

  /* Copy-on-eval reads original modifiers, material slots, edit meshes and node data. These
   * can be destroyed without freeing an ID. A guarded bake (one that stages its inputs or belongs
   * to a texture set) keeps the job's lock through those reads. A plain bake (the stock Bake
   * button) evaluates without it, exactly as Blender does, so the interface stays responsive. */
  guarded_evaluation = bkr->inputs && bkr->inputs->guards_inputs;
  if (!guarded_evaluation) {
    locked_seconds = evaluation_start != 0.0 ? BLI_time_now_seconds() - evaluation_start : 0.0;
    evaluation_lock.reset();
  }
  BKE_scene_graph_update_tagged(depsgraph, bmain);
  if (!evaluation_lock && bkr->inputs) {
    evaluation_lock.emplace(bkr->angelo_wm_job);
    relock_start = evaluation_start != 0.0 ? BLI_time_now_seconds() : 0.0;
  }
  if (bkr->inputs) {
    std::scoped_lock lock(bake_inputs_mutex);
    if (bkr->inputs->state != BakeInputState::Interrupted) {
      DEG_foreach_ID(depsgraph, [&](ID *id) { bake_hold_links(*bkr->inputs, id); });
      if (bkr->inputs->guards_inputs) {
        bake_record_input_images(*bkr->inputs, bkr->angelo_baseline.get());
      }
    }
    bkr->inputs->building_graph = false;
  }
  if (evaluation_lock && evaluation_start != 0.0) {
    const double now = BLI_time_now_seconds();
    locked_seconds += guarded_evaluation ? (now - evaluation_start) :
                                           (relock_start != 0.0 ? now - relock_start : 0.0);
  }
  evaluation_lock.reset();
  if (evaluation_start != 0.0 && bkr->angelo_wm_job) {
    CLOG_INFO(&LOG_BAKE_GUARD,
              "Bake evaluation main-thread lock (%s): %.3f ms",
              guarded_evaluation ? "graph build and evaluation" : "graph build only",
              1000.0 * locked_seconds);
  }
  if (bake_has_been_canceled(bkr)) {
    goto cleanup;
  }
  ob_low_eval = DEG_get_evaluated(depsgraph, ob_low);

  /* get the mesh as it arrives in the renderer */
  me_low_eval = bake_mesh_new_from_object(depsgraph, ob_low_eval, preserve_origindex);

  /* Ensure cage object was evaluated by the depsgraph. */
  if (ob_cage && (ob_cage_eval == nullptr || (ob_cage_eval->id.orig_id != &ob_cage->id))) {
    BKE_reportf(reports,
                RPT_ERROR,
                "Cage object \"%s\" not found in evaluated scene, it may be hidden",
                ob_cage->id.name + 2);
    goto cleanup;
  }

  /* Angelo: as #angelo_bake_transforms_check, again on the evaluated matrices the bake reads (a
   * backstop: the check before the clear already refused these). */
  if (!BKE_object_angelo_bake_matrix_usable(
          ob_low_eval->object_to_world().ptr(),
          (bkr->is_selected_to_active && ob_cage == nullptr) ||
              (bkr->pass_type == SCE_PASS_NORMAL && bkr->normal_space == R_BAKE_SPACE_OBJECT)))
  {
    angelo_bake_report_transform(reports, ob_low, bkr->angelo_cleared);
    goto cleanup;
  }
  if (ob_cage != nullptr &&
      !BKE_object_angelo_bake_matrix_usable(ob_cage->object_to_world().ptr(), false))
  {
    angelo_bake_report_transform(reports, ob_cage, bkr->angelo_cleared);
    goto cleanup;
  }

  /* Initialize bake targets. */
  if (!bake_targets_init(bkr, &targets, ob_low, ob_low_eval, slot_image_uids, reports)) {
    goto cleanup;
  }
  if (bkr->angelo_image != 0 || bkr->angelo_materials_given) {
    const double start = angelo_guard_start();
    const bool valid = angelo_target_check(
        *bkr, depsgraph, *ob_low_eval, *me_low_eval, slot_image_uids, missing_materials, reports);
    angelo_guard_time(start, "target", *ob_low_eval, *me_low_eval);
    if (!valid ||
        (!bkr->is_selected_to_active && !angelo_required_materials_check(missing_materials, reports)))
    {
      goto cleanup;
    }
  }

  /* Populate the pixel array with the face data. Except if we use a cage, then
   * it is populated later with the cage mesh (smoothed version of the mesh). */
  pixel_array_low = MEM_new_array_uninitialized<BakePixel>(targets.pixels_num,
                                                           "bake pixels low poly");
  if ((bkr->is_selected_to_active && (ob_cage == nullptr) && bkr->is_cage) == false) {
    if (check_valid_uv_map && me_low_eval->uv_map_names().is_empty()) {
      BKE_reportf(reports,
                  RPT_ERROR,
                  "No UV map found in the evaluated object \"%s\"",
                  ob_low->id.name + 2);
      goto cleanup;
    }
    bake_targets_populate_pixels(bkr, &targets, ob_low, me_low_eval, pixel_array_low);
  }

  if (bkr->is_selected_to_active) {
    int i = 0;

    /* prepare cage mesh */
    if (ob_cage) {
      me_cage_eval = bake_mesh_new_from_object(depsgraph, ob_cage_eval, preserve_origindex);
      if ((me_low_eval->faces_num != me_cage_eval->faces_num) ||
          (me_low_eval->corners_num != me_cage_eval->corners_num))
      {
        BKE_report(reports,
                   RPT_ERROR,
                   "Invalid cage object, the cage mesh must have the same number "
                   "of faces as the active object");
        goto cleanup;
      }
    }
    else if (bkr->is_cage) {
      bool is_changed = false;

      ModifierData *md = ob_low_eval->modifiers.first();
      while (md) {
        ModifierData *md_next = md->next;

        /* Edge Split cannot be applied in the cage,
         * the cage is supposed to have interpolated normals
         * between the faces unless the geometry is physically
         * split. So we create a copy of the low poly mesh without
         * the eventual edge split. */

        if (md->type == eModifierType_EdgeSplit) {
          BLI_remlink(&ob_low_eval->modifiers, md);
          BKE_modifier_free(md);
          is_changed = true;
        }
        md = md_next;
      }

      if (is_changed) {
        /* Make sure object is evaluated with the new modifier settings.
         *
         * NOTE: Since the dependency graph was fully evaluated prior to bake, and we only made
         * single modification to this object all the possible dependencies for evaluation are
         * already up to date. This means we can do a cheap single object update
         * (as an opposite of full depsgraph update). */
        BKE_object_eval_reset(ob_low_eval);
        BKE_object_handle_data_update(depsgraph, scene, ob_low_eval);
      }

      me_cage_eval = BKE_mesh_new_from_object(
          nullptr, ob_low_eval, false, preserve_origindex, true);
      if (check_valid_uv_map && me_cage_eval->uv_map_names().is_empty()) {
        BKE_reportf(reports,
                    RPT_ERROR,
                    "No UV map found in the evaluated object \"%s\"",
                    ob_low->id.name + 2);
        goto cleanup;
      }
      bake_targets_populate_pixels(bkr, &targets, ob_low, me_cage_eval, pixel_array_low);
    }

    highpoly = MEM_new_array_zeroed<BakeHighPolyData>(highpoly_num, "bake high poly objects");

    /* populate highpoly array */
    for (const PointerRNA &ptr : selected_objects) {
      Object *ob_iter = static_cast<Object *>(ptr.data);

      if (ob_iter == ob_low) {
        continue;
      }

      Object *ob_eval = DEG_get_evaluated(depsgraph, ob_iter);
      if (ob_eval == nullptr || ob_eval->id.orig_id != &ob_iter->id) {
        BKE_reportf(reports,
                    RPT_ERROR,
                    "Object \"%s\" not found in evaluated scene, it may be hidden",
                    ob_iter->id.name + 2);
        goto cleanup;
      }

      ob_eval->visibility_flag &= ~OB_HIDE_RENDER;
      ob_eval->base_flag |= (BASE_ENABLED_AND_MAYBE_VISIBLE_IN_VIEWPORT | BASE_ENABLED_RENDER);

      Mesh *mesh_eval = BKE_mesh_new_from_object(nullptr, ob_eval, false, false, true);

      /* Initialize `highpoly` data. */
      highpoly[i].ob = ob_iter;
      highpoly[i].ob_eval = ob_eval;
      highpoly[i].mesh = mesh_eval;

      /* Low-poly to high-poly transformation matrix. */
      copy_m4_m4(highpoly[i].obmat, highpoly[i].ob->object_to_world().ptr());
      invert_m4_m4(highpoly[i].imat, highpoly[i].obmat);
      /* Angelo: a source whose inverse is unusable turns every ray into it into a zero vector. */
      const bool invertible = BKE_object_angelo_bake_matrix_usable(highpoly[i].obmat, true);

      highpoly[i].is_flip_object = is_negative_m4(highpoly[i].ob->object_to_world().ptr());
      i++;

      /* NOTE(@ideasman42): While ideally this should never happen,
       * it's possible the `visibility_flag` assignment in this function
       * is overridden by animated visibility, see: #107426.
       *
       * There is also the potential that scripts called from depsgraph callbacks
       * change this value too, so we can't guarantee the mesh will be available.
       * Use an error here instead of a warning so users don't accidentally perform
       * a bake which seems to succeed with invalid results.
       * If visibility could be forced/overridden - it would help avoid the problem. */
      if (mesh_eval == nullptr) [[unlikely]] {
        BKE_reportf(
            reports,
            RPT_ERROR,
            "Failed to access mesh from object \"%s\", ensure it's visible while rendering",
            ob_iter->id.name + 2);
        goto cleanup;
      }
      /* After the mesh is recorded, so cleanup frees it. */
      if (!invertible) {
        angelo_bake_report_transform(reports, ob_iter, bkr->angelo_cleared);
        goto cleanup;
      }
      if (bkr->angelo_materials_given && mesh_eval->faces_num > 0) {
        const double start = angelo_guard_start();
        Array<bool> used(BKE_object_material_count_eval(ob_eval), false);
        BKE_angelo_bake_mesh_used_material_slots(mesh_eval, used);
        const bool valid = angelo_shading_check(
            *bkr, *ob_eval, *mesh_eval, used, missing_materials, reports);
        angelo_guard_time(start, "source", *ob_eval, *mesh_eval);
        if (!valid) {
          goto cleanup;
        }
      }
    }

    BLI_assert(i == highpoly_num);
    if (!angelo_required_materials_check(missing_materials, reports)) {
      goto cleanup;
    }

    if (ob_cage != nullptr) {
      ob_cage_eval->visibility_flag |= OB_HIDE_RENDER;
      ob_cage_eval->base_flag &= ~(BASE_ENABLED_AND_MAYBE_VISIBLE_IN_VIEWPORT |
                                   BASE_ENABLED_RENDER);
    }
    ob_low_eval->visibility_flag |= OB_HIDE_RENDER;
    ob_low_eval->base_flag &= ~(BASE_ENABLED_AND_MAYBE_VISIBLE_IN_VIEWPORT | BASE_ENABLED_RENDER);

    /* populate the pixel arrays with the corresponding face data for each high poly object */
    pixel_array_high = MEM_new_array_uninitialized<BakePixel>(targets.pixels_num,
                                                              "bake pixels high poly");

    if (!RE_bake_pixels_populate_from_objects(
            me_low_eval,
            pixel_array_low,
            pixel_array_high,
            highpoly,
            highpoly_num,
            targets.pixels_num,
            ob_cage != nullptr,
            bkr->cage_extrusion,
            bkr->max_ray_distance,
            ob_low_eval->object_to_world().ptr(),
            (ob_cage ? ob_cage->object_to_world().ptr() : ob_low_eval->object_to_world().ptr()),
            me_cage_eval))
    {
      BKE_report(reports, RPT_ERROR, "Error handling selected objects");
      goto cleanup;
    }

    if (!bkr->angelo_passes.is_empty()) {   /* Angelo: every pass in one session. */
      ok = angelo_bake_passes(bkr,
                              depsgraph,
                              ob_low,
                              ob_low_eval,
                              me_low_eval,
                              (ob_cage == nullptr && me_cage_eval != nullptr) ? me_cage_eval :
                                                                                me_low_eval,
                              highpoly,
                              highpoly_num,
                              pixel_array_low,
                              pixel_array_high,
                              targets,
                              reports);
      goto cleanup;
    }

    /* the baking itself */
    for (i = 0; i < highpoly_num; i++) {
      ok = RE_bake_engine(re,
                          depsgraph,
                          highpoly[i].ob_eval,
                          i,
                          pixel_array_high,
                          &targets,
                          bkr->pass_type,
                          bkr->pass_filter,
                          targets.result);
      if (!ok) {
        BKE_reportf(
            reports, RPT_ERROR, "Error baking from object \"%s\"", highpoly[i].ob->id.name + 2);
        goto cleanup;
      }
    }
  }
  else {
    /* If low poly is not renderable it should have failed long ago. */
    BLI_assert((ob_low_eval->visibility_flag & OB_HIDE_RENDER) == 0);

    if (!bkr->angelo_passes.is_empty()) {   /* Angelo: every pass in one session. */
      ok = angelo_bake_passes(bkr,
                              depsgraph,
                              ob_low,
                              ob_low_eval,
                              me_low_eval,
                              me_low_eval,
                              nullptr,
                              0,
                              pixel_array_low,
                              nullptr,
                              targets,
                              reports);
      goto cleanup;
    }
    if (RE_bake_has_engine(re)) {
      ok = RE_bake_engine(re,
                          depsgraph,
                          ob_low_eval,
                          0,
                          pixel_array_low,
                          &targets,
                          bkr->pass_type,
                          bkr->pass_filter,
                          targets.result);
    }
    else {
      BKE_report(reports, RPT_ERROR, "Current render engine does not support baking");
      goto cleanup;
    }
  }

  /* normal space conversion
   * the normals are expected to be in world space, +X +Y +Z */
  if (ok && bkr->pass_type == SCE_PASS_NORMAL) {
    switch (bkr->normal_space) {
      case R_BAKE_SPACE_WORLD: {
        /* Cycles internal format */
        if ((bkr->normal_swizzle[0] == R_BAKE_POSX) && (bkr->normal_swizzle[1] == R_BAKE_POSY) &&
            (bkr->normal_swizzle[2] == R_BAKE_POSZ))
        {
          break;
        }
        RE_bake_normal_world_to_world(pixel_array_low,
                                      targets.pixels_num,
                                      targets.channels_num,
                                      targets.result,
                                      bkr->normal_swizzle);
        break;
      }
      case R_BAKE_SPACE_OBJECT: {
        RE_bake_normal_world_to_object(pixel_array_low,
                                       targets.pixels_num,
                                       targets.channels_num,
                                       targets.result,
                                       ob_low_eval,
                                       bkr->normal_swizzle);
        break;
      }
      case R_BAKE_SPACE_TANGENT: {
        if (bkr->is_selected_to_active) {
          RE_bake_normal_world_to_tangent(pixel_array_low,
                                          targets.pixels_num,
                                          targets.channels_num,
                                          targets.result,
                                          me_low_eval,
                                          bkr->normal_swizzle,
                                          ob_low_eval->object_to_world().ptr());
        }
        else {
          /* From multi-resolution. */
          Mesh *me_nores = nullptr;
          ModifierData *md = nullptr;
          ModifierMode mode;

          BKE_object_eval_reset(ob_low_eval);
          md = BKE_modifiers_findby_type(ob_low_eval, eModifierType_Multires);

          if (md) {
            mode = md->mode;
            md->mode &= ~eModifierMode_Render;

            /* Evaluate modifiers again. */
            me_nores = BKE_mesh_new_from_object(nullptr, ob_low_eval, false, false, true);
            if (check_valid_uv_map && me_nores->uv_map_names().is_empty()) {
              BKE_reportf(reports,
                          RPT_ERROR,
                          "No UV map found in the evaluated object \"%s\"",
                          ob_low->id.name + 2);
              BKE_id_free(nullptr, &me_nores->id);
              ok = false;
              goto cleanup;
            }
            bake_targets_populate_pixels(bkr, &targets, ob_low, me_nores, pixel_array_low);
          }

          RE_bake_normal_world_to_tangent(pixel_array_low,
                                          targets.pixels_num,
                                          targets.channels_num,
                                          targets.result,
                                          (me_nores) ? me_nores : me_low_eval,
                                          bkr->normal_swizzle,
                                          ob_low_eval->object_to_world().ptr());

          if (md) {
            BKE_id_free(nullptr, &me_nores->id);
            md->mode = mode;
          }
        }
        break;
      }
      default:
        break;
    }
  }

  if (!ok) {
    BKE_reportf(reports, RPT_ERROR, "Problem baking object \"%s\"", ob_low->id.name + 2);
  }
  else if (bake_has_been_canceled(bkr)) {
    ok = false;
  }
  else {
    /* save the results */
    ok = bake_targets_output(
        bkr, &targets, ob_low, ob_low_eval, me_low_eval, pixel_array_low, reports);
  }

  bake_targets_refresh(bkr, &targets);

cleanup:
  evaluation_lock.reset();

  if (bkr->inputs) {
    std::scoped_lock lock(bake_inputs_mutex);
    bkr->inputs->building_graph = false;
  }
  if (highpoly) {
    for (int i = 0; i < highpoly_num; i++) {
      if (highpoly[i].mesh != nullptr) {
        BKE_id_free(nullptr, &highpoly[i].mesh->id);
      }
    }
    MEM_delete(highpoly);
  }

  if (multires_uid != 0) {
    /* The artist may remove or change a modifier without freeing the object ID. Look up the
     * recorded modifier again under the main-thread lock before touching its data. */
    const AngeloMainThreadLock main_thread(bkr->angelo_wm_job);
    ModifierData *modifier = BKE_modifiers_findby_persistent_uid(ob_low, multires_uid);
    if (modifier && modifier->type == eModifierType_Multires) {
      auto *multires = reinterpret_cast<MultiresModifierData *>(modifier);
      if (multires->uv_smooth == SUBSURF_UV_SMOOTH_NONE) {
        multires->uv_smooth = mmd_uv_smooth_low;
      }
    }
  }

  if (pixel_array_low) {
    MEM_delete(pixel_array_low);
  }

  if (pixel_array_high) {
    MEM_delete(pixel_array_high);
  }

  bake_targets_free(&targets);

  if (me_low_eval != nullptr) {
    BKE_id_free(nullptr, &me_low_eval->id);
  }

  if (me_cage_eval != nullptr) {
    BKE_id_free(nullptr, &me_cage_eval->id);
  }

  DEG_graph_free(depsgraph);

  return ok;
}

/* Bake Operator */

static Set<uint32_t> angelo_id_uids(const std::string &text)
{
  Set<uint32_t> uids;
  const char *at = text.c_str();
  while (*at != '\0') {
    char *end = nullptr;
    const unsigned long uid = std::strtoul(at, &end, 10);
    if (end == at) {
      break;
    }
    if (uid > 0 && uid <= UINT32_MAX) {
      uids.add(uint32_t(uid));
    }
    at = end;
  }
  return uids;
}

static void bake_init_api_data(wmOperator *op, bContext *C, BakeAPIRender *bkr)
{
  bScreen *screen = CTX_wm_screen(C);

  bkr->ob = context_active_object(C);
  bkr->main = CTX_data_main(C);
  bkr->view_layer = CTX_data_view_layer(C);
  bkr->scene = CTX_data_scene(C);
  bkr->angelo_scene_uid = bkr->scene->id.session_uid;
  bkr->area = screen ? BKE_screen_find_big_area(screen, SPACE_IMAGE, 10) : nullptr;
  bkr->stop = nullptr;

  bkr->pass_type = eScenePassType(RNA_enum_get(op->ptr, "type"));
  bkr->pass_filter = RNA_enum_get(op->ptr, "pass_filter");
  bkr->margin = RNA_int_get(op->ptr, "margin");
  bkr->margin_type = eBakeMarginType(RNA_enum_get(op->ptr, "margin_type"));

  bkr->save_mode = eBakeSaveMode(RNA_enum_get(op->ptr, "save_mode"));
  bkr->target = eBakeTarget(RNA_enum_get(op->ptr, "target"));

  bkr->is_clear = RNA_boolean_get(op->ptr, "use_clear");
  bkr->is_quiet = RNA_boolean_get(op->ptr, "angelo_quiet");
  angelo_passes_parse(bkr, RNA_string_get(op->ptr, "angelo_passes"));
  bkr->angelo_image = uint32_t(std::strtoul(RNA_string_get(op->ptr, "angelo_image").c_str(), nullptr, 10));
  bkr->angelo_materials_given = RNA_struct_property_is_set(op->ptr, "angelo_materials");
  if (bkr->angelo_materials_given) {
    bkr->angelo_materials = angelo_id_uids(RNA_string_get(op->ptr, "angelo_materials"));
    bkr->angelo_required_materials = RNA_struct_property_is_set(op->ptr, "angelo_required_materials") ?
                                         angelo_id_uids(RNA_string_get(op->ptr, "angelo_required_materials")) :
                                         bkr->angelo_materials;
  }
  bkr->angelo_input_job = RNA_string_get(op->ptr, "angelo_input_job");
  bkr->angelo_destination_uids = angelo_id_uids(RNA_string_get(op->ptr, "angelo_destinations"));
  bkr->angelo_tiles.clear();
  if (RNA_struct_property_is_set(op->ptr, "angelo_tiles")) {
    const std::string tile_str = RNA_string_get(op->ptr, "angelo_tiles");
    const char *p = tile_str.c_str();
    while (*p != '\0') {
      while (*p == ' ' || *p == ',' || *p == '\t' || *p == '\n') {
        ++p;
      }
      if (*p == '\0') {
        break;
      }
      char *end = nullptr;
      const long val = std::strtol(p, &end, 10);
      if (end == p) {
        break;
      }
      if (val >= 1001 && val <= 9999) {
        bkr->angelo_tiles.add(int(val));
      }
      p = end;
    }
  }
  bkr->is_split_materials = (bkr->target == R_BAKE_TARGET_IMAGE_TEXTURES &&
                             bkr->save_mode == R_BAKE_SAVE_EXTERNAL) &&
                            RNA_boolean_get(op->ptr, "use_split_materials");
  bkr->is_automatic_name = RNA_boolean_get(op->ptr, "use_automatic_name");
  bkr->is_selected_to_active = RNA_boolean_get(op->ptr, "use_selected_to_active");
  bkr->is_cage = RNA_boolean_get(op->ptr, "use_cage");
  bkr->cage_extrusion = RNA_float_get(op->ptr, "cage_extrusion");
  bkr->max_ray_distance = RNA_float_get(op->ptr, "max_ray_distance");

  bkr->normal_space = RNA_enum_get(op->ptr, "normal_space");
  bkr->normal_swizzle[0] = eBakeNormalSwizzle(RNA_enum_get(op->ptr, "normal_r"));
  bkr->normal_swizzle[1] = eBakeNormalSwizzle(RNA_enum_get(op->ptr, "normal_g"));
  bkr->normal_swizzle[2] = eBakeNormalSwizzle(RNA_enum_get(op->ptr, "normal_b"));

  bkr->width = RNA_int_get(op->ptr, "width");
  bkr->height = RNA_int_get(op->ptr, "height");
  bkr->identifier = "";

  bkr->uv_layer = RNA_string_get(op->ptr, "uv_layer");

  RNA_string_get(op->ptr, "cage_object", bkr->custom_cage);
  if (bkr->is_cage && bkr->custom_cage[0]) {
    bkr->custom_cage_object = static_cast<Object *>(
        BLI_findstring(&bkr->main->objects, bkr->custom_cage, offsetof(ID, name) + 2));
  }

  if (bkr->save_mode == R_BAKE_SAVE_EXTERNAL && bkr->is_automatic_name) {
    PropertyRNA *prop = RNA_struct_find_property(op->ptr, "type");
    RNA_property_enum_identifier(C, op->ptr, prop, bkr->pass_type, &bkr->identifier);
  }

  CTX_data_selected_objects(C, &bkr->selected_objects);

  bkr->reports = op->reports;

  /* XXX hack to force saving to always be internal. Whether (and how) to support
   * external saving will be addressed later */
  if (bkr->save_mode == R_BAKE_SAVE_EXTERNAL) {
    bkr->save_mode = R_BAKE_SAVE_INTERNAL;
  }

  bkr->angelo_pass_margin_type = bkr->margin_type;
  if (((bkr->pass_type == SCE_PASS_NORMAL) && (bkr->normal_space == R_BAKE_SPACE_TANGENT)) ||
      bkr->pass_type == SCE_PASS_UV)
  {
    bkr->margin_type = R_BAKE_EXTEND;
  }
}

static void bake_hold_native_inputs(BakeAPIRender &bkr, wmWindowManager *wm);

static bool bake_objects(BakeAPIRender &bkr)
{
  AngeloPendingTiles pending;
  const bool atomic = angelo_guarded_bake(bkr) && bkr.target == R_BAKE_TARGET_IMAGE_TEXTURES &&
                      bkr.save_mode == R_BAKE_SAVE_INTERNAL;
  if (atomic) {
    bkr.angelo_pending_tiles = &pending;
    bkr.angelo_clear_pending = bkr.is_clear && bkr.angelo_passes.is_empty();
  }
  bool any_baked = false, all_baked = true;
  if (bkr.is_selected_to_active) {
    any_baked = all_baked = bake(&bkr, bkr.ob, bkr.selected_objects, bkr.reports);
  }
  else {
    bkr.is_clear &= bkr.selected_objects.size() == 1;
    for (const PointerRNA &ptr : bkr.selected_objects) {
      const bool baked = bake(&bkr, static_cast<Object *>(ptr.data), {}, bkr.reports);
      any_baked |= baked;
      all_baked &= baked;
      if (bake_has_been_canceled(&bkr) || (atomic && !baked)) {
        break;
      }
    }
  }
  if (atomic) {
    bkr.angelo_ok = any_baked && all_baked && angelo_commit_tiles(bkr);
    bkr.angelo_pending_tiles = nullptr;
    return bkr.angelo_ok;
  }
  return any_baked;
}

static wmOperatorStatus bake_exec(bContext *C, wmOperator *op)
{
  Render *re;
  wmOperatorStatus result = OPERATOR_CANCELLED;
  BakeAPIRender bkr = {nullptr};
  Scene *scene = CTX_data_scene(C);

  G.is_break = false;
  G.is_rendering = true;

  bake_set_props(op, scene);

  bake_init_api_data(op, C, &bkr);
  angelo_mark(&bkr, false); /* Angelo: this run's outcome is not known yet (#angelo_mark_complete). */
  angelo_mark_stale(&bkr, true);
  angelo_baseline_take(&bkr); /* Angelo: on the main thread, before its destinations are checked and cleared. */
  RE_angelo_look_persistent_release(nullptr);
  re = bkr.render = RE_NewSceneRender(bkr.scene);

  /* setup new render */
  RE_test_break_cb(re, nullptr, bake_break);

  if (!bake_pass_filter_check(bkr.pass_type, bkr.pass_filter, bkr.reports) ||
      !angelo_passes_check(&bkr, bkr.reports))
  {
    angelo_reconcile_destinations(bkr, true);
    angelo_mark_stale(&bkr);
    G.is_rendering = false;
    return result;
  }

  if (!bake_objects_check(bkr.main,
                          bkr.scene,
                          bkr.view_layer,
                          bkr.ob,
                          bkr.selected_objects,
                          bkr.reports,
                          bkr.is_selected_to_active,
                          bkr.target) ||
      !angelo_bake_transforms_check(&bkr, bkr.ob, bkr.selected_objects, bkr.reports))
  {
    angelo_reconcile_destinations(bkr, true);
    angelo_mark_stale(&bkr);
    G.is_rendering = false;
    return result;
  }

  ED_render_view3d_auto_pause(CTX_data_main(C), true);

  /* Angelo: a multi-pass bake clears nothing before its evaluated destinations are checked; each pass's write
   * replaces its images whole (one object baked onto, #angelo_passes_check). */
  if (bkr.is_clear && !angelo_guarded_bake(bkr)) {
    const bool is_tangent = ((bkr.pass_type == SCE_PASS_NORMAL) &&
                             (bkr.normal_space == R_BAKE_SPACE_TANGENT));
    bkr.angelo_cleared = bake_targets_clear(bkr, is_tangent);
  }

  RE_SetReports(re, bkr.reports);

  if (angelo_guarded_bake(bkr)) {
    bake_hold_native_inputs(bkr, nullptr);
  }
  if (bake_objects(bkr)) {
    result = OPERATOR_FINISHED;
  }
  bake_inputs_unregister(bkr.inputs);

  RE_SetReports(re, nullptr);
  angelo_reconcile_destinations(bkr, true);
  angelo_mark_complete(&bkr); /* Angelo: a multi-pass bake's outcome (#angelo_mark_complete). */
  angelo_mark_stale(&bkr);

  G.is_rendering = false;
  ED_render_view3d_auto_pause(CTX_data_main(C), false);
  return result;
}

static void bake_startjob(void *bkv, wmJobWorkerStatus *worker_status)
{
  BakeAPIRender *bkr = static_cast<BakeAPIRender *>(bkv);

  /* setup new render */
  bkr->do_update = &worker_status->do_update;
  bkr->progress = &worker_status->progress;
  bkr->stop = &worker_status->stop;
  bake_job_scene.store(bkr->scene->id.session_uid, std::memory_order_relaxed);
  bake_job_stop.store(bkr->stop, std::memory_order_release);

  /* Angelo: the destinations are checked and cleared while the main thread is held (an image resized or removed
   * between the check and the clear would be cleared through a stale buffer). */
  std::optional<AngeloMainThreadLock> main_thread(std::in_place, bkr->angelo_wm_job);
  angelo_baseline_take(bkr);
  if (bake_has_been_canceled(bkr) ||
      !bake_pass_filter_check(bkr->pass_type, bkr->pass_filter, bkr->reports) ||
      !angelo_passes_check(bkr, bkr->reports))
  {
    return;
  }

  if (!bake_objects_check(bkr->main,
                          bkr->scene,
                          bkr->view_layer,
                          bkr->ob,
                          bkr->selected_objects,
                          bkr->reports,
                          bkr->is_selected_to_active,
                          bkr->target) ||
      !angelo_bake_transforms_check(bkr, bkr->ob, bkr->selected_objects, bkr->reports))
  {
    return;
  }

  /* Angelo: as in #bake_exec, a multi-pass bake clears nothing before its destinations are checked. */
  if (bkr->is_clear && !angelo_guarded_bake(*bkr)) {
    const bool is_tangent = ((bkr->pass_type == SCE_PASS_NORMAL) &&
                             (bkr->normal_space == R_BAKE_SPACE_TANGENT));
    if (bake_has_been_canceled(bkr)) { /* Angelo: a Stop that came while it waited for the lock. */
      return;
    }
    bkr->angelo_cleared = bake_targets_clear(*bkr, is_tangent);
  }
  main_thread.reset();
  RE_SetReports(bkr->render, bkr->reports);

  bake_objects(*bkr);

  RE_SetReports(bkr->render, nullptr);
}

static void bake_job_end(BakeAPIRender &bkr, bool completed)
{
  const bool drained = bkr.inputs->state == BakeInputState::Interrupted;
  const bool committed = bkr.angelo_inputs_committed;
  const bool interrupted = drained && !committed;
  const bool inputs_changed = !interrupted && !committed && !bake_inputs_current(bkr);
  const bool cancelled = bkr.inputs->cancelled || (!completed && !drained && !inputs_changed);
  if (committed && drained && !cancelled) {
    completed = true;
  }
  if (cancelled && bkr.inputs->texture_set) {
    bkr.inputs->texture_set->cancelled = true;
  }
  if (interrupted && !cancelled) {
    BKE_report(bkr.reports, RPT_ERROR, BAKE_INPUTS_INTERRUPTED);
  }
  else if (inputs_changed) {
    if (bkr.inputs->texture_set) {
      bkr.inputs->texture_set->state = BakeInputState::Changed;
      if (!cancelled) {
        bkr.inputs->texture_set->refusal = BakeInputState::Changed;
      }
    }
    if (!cancelled) {
      BKE_report(bkr.reports, RPT_ERROR, BAKE_INPUTS_CHANGED);
    }
    completed = false;
  }
  angelo_reconcile_destinations(bkr, true);
  bkr.angelo_ok &= completed && !interrupted && !cancelled && bkr.angelo_stale.is_empty();
  angelo_mark_complete(&bkr); /* Before callbacks that read the result. */
  angelo_mark_stale(&bkr);
  RE_progress_cb(bkr.render, nullptr, nullptr);
  bake_inputs_unregister(bkr.inputs);

  /* A drain from BKE can be inside an ID mutation. Dispatching third-party Python here can
   * recursively delete the same ID or start a new worker while the caller is still editing. */
  if (!drained) {
    BKE_callback_exec_id(bkr.main,
                         &bkr.ob->id,
                         completed && !cancelled ? BKE_CB_EVT_OBJECT_BAKE_COMPLETE :
                                                   BKE_CB_EVT_OBJECT_BAKE_CANCEL);
  }
}

static void bake_job_complete(void *bkv)
{
  bake_job_end(*static_cast<BakeAPIRender *>(bkv), true);
}

static void bake_job_canceled(void *bkv)
{
  bake_job_end(*static_cast<BakeAPIRender *>(bkv), false);
}

static void bake_freejob(void *bkv)
{
  BakeAPIRender *bkr = static_cast<BakeAPIRender *>(bkv);
  if (!bkr->stop) {
    angelo_reconcile_destinations(*bkr, true);
    angelo_mark_stale(bkr);
  }
  bake_inputs_unregister(bkr->inputs);
  if (!bkr->stop && bkr->inputs->state == BakeInputState::Interrupted && !bkr->inputs->cancelled) {
    /* A queued job did not get a WM cancellation callback. */
    BKE_report(bkr->reports, RPT_ERROR, BAKE_INPUTS_INTERRUPTED);
  }

  /* Angelo: a job's time budget never outlives the job (BKE_angelo_job_deadline.hh). */
  /* The UID read at the start: a bake_complete or bake_cancel handler may have removed the scene. */
  if (bkr->angelo_scene_uid != 0) {
    blender::bke::angelo::job_deadline_job_ended(WM_JOB_TYPE_OBJECT_BAKE, bkr->angelo_scene_uid);
  }
  /* A job stopped before it started set no flag; its free must not clear a running bake's. */
  if (bkr->stop != nullptr) {
    bake_job_stop.store(nullptr, std::memory_order_release);
  }
  if (!bkr->stop) {
    RE_progress_cb(bkr->render, nullptr, nullptr);
  }
  MEM_delete(bkr);

  G.is_rendering = false;

  ED_render_view3d_auto_pause(G_MAIN, false);
}

static void bake_set_props(wmOperator *op, Scene *scene)
{
  PropertyRNA *prop;
  BakeData *bake = &scene->r.bake;

  prop = RNA_struct_find_property(op->ptr, "filepath");
  if (!RNA_property_is_set(op->ptr, prop)) {
    RNA_property_string_set(op->ptr, prop, bake->filepath);
  }

  prop = RNA_struct_find_property(op->ptr, "width");
  if (!RNA_property_is_set(op->ptr, prop)) {
    RNA_property_int_set(op->ptr, prop, bake->width);
  }

  prop = RNA_struct_find_property(op->ptr, "height");
  if (!RNA_property_is_set(op->ptr, prop)) {
    RNA_property_int_set(op->ptr, prop, bake->width);
  }

  prop = RNA_struct_find_property(op->ptr, "margin");
  if (!RNA_property_is_set(op->ptr, prop)) {
    RNA_property_int_set(op->ptr, prop, bake->margin);
  }

  prop = RNA_struct_find_property(op->ptr, "margin_type");
  if (!RNA_property_is_set(op->ptr, prop)) {
    RNA_property_enum_set(op->ptr, prop, bake->margin_type);
  }

  prop = RNA_struct_find_property(op->ptr, "use_selected_to_active");
  if (!RNA_property_is_set(op->ptr, prop)) {
    RNA_property_boolean_set(op->ptr, prop, (bake->flag & R_BAKE_TO_ACTIVE) != 0);
  }

  prop = RNA_struct_find_property(op->ptr, "max_ray_distance");
  if (!RNA_property_is_set(op->ptr, prop)) {
    RNA_property_float_set(op->ptr, prop, bake->max_ray_distance);
  }

  prop = RNA_struct_find_property(op->ptr, "cage_extrusion");
  if (!RNA_property_is_set(op->ptr, prop)) {
    RNA_property_float_set(op->ptr, prop, bake->cage_extrusion);
  }

  prop = RNA_struct_find_property(op->ptr, "cage_object");
  if (!RNA_property_is_set(op->ptr, prop)) {
    RNA_property_string_set(
        op->ptr, prop, (bake->cage_object) ? bake->cage_object->id.name + 2 : "");
  }

  prop = RNA_struct_find_property(op->ptr, "normal_space");
  if (!RNA_property_is_set(op->ptr, prop)) {
    RNA_property_enum_set(op->ptr, prop, bake->normal_space);
  }

  prop = RNA_struct_find_property(op->ptr, "normal_r");
  if (!RNA_property_is_set(op->ptr, prop)) {
    RNA_property_enum_set(op->ptr, prop, bake->normal_swizzle[0]);
  }

  prop = RNA_struct_find_property(op->ptr, "normal_g");
  if (!RNA_property_is_set(op->ptr, prop)) {
    RNA_property_enum_set(op->ptr, prop, bake->normal_swizzle[1]);
  }

  prop = RNA_struct_find_property(op->ptr, "normal_b");
  if (!RNA_property_is_set(op->ptr, prop)) {
    RNA_property_enum_set(op->ptr, prop, bake->normal_swizzle[2]);
  }

  prop = RNA_struct_find_property(op->ptr, "target");
  if (!RNA_property_is_set(op->ptr, prop)) {
    RNA_property_enum_set(op->ptr, prop, bake->target);
  }

  prop = RNA_struct_find_property(op->ptr, "save_mode");
  if (!RNA_property_is_set(op->ptr, prop)) {
    RNA_property_enum_set(op->ptr, prop, bake->save_mode);
  }

  prop = RNA_struct_find_property(op->ptr, "use_clear");
  if (!RNA_property_is_set(op->ptr, prop)) {
    RNA_property_boolean_set(op->ptr, prop, (bake->flag & R_BAKE_CLEAR) != 0);
  }

  prop = RNA_struct_find_property(op->ptr, "use_cage");
  if (!RNA_property_is_set(op->ptr, prop)) {
    RNA_property_boolean_set(op->ptr, prop, (bake->flag & R_BAKE_CAGE) != 0);
  }

  prop = RNA_struct_find_property(op->ptr, "use_split_materials");
  if (!RNA_property_is_set(op->ptr, prop)) {
    RNA_property_boolean_set(op->ptr, prop, (bake->flag & R_BAKE_SPLIT_MAT) != 0);
  }

  prop = RNA_struct_find_property(op->ptr, "use_automatic_name");
  if (!RNA_property_is_set(op->ptr, prop)) {
    RNA_property_boolean_set(op->ptr, prop, (bake->flag & R_BAKE_AUTO_NAME) != 0);
  }

  prop = RNA_struct_find_property(op->ptr, "pass_filter");
  if (!RNA_property_is_set(op->ptr, prop)) {
    RNA_property_enum_set(op->ptr, prop, bake->pass_filter);
  }
}

/** A bake-start handler can delete an ID or a view layer. Only inspect pointers found in the live Main. */
static bool angelo_bake_context_alive(const BakeAPIRender &bkr,
                                     const uint32_t scene_uid,
                                     const SessionUID layer_lifetime,
                                     const Map<uint32_t, const Object *> &objects)
{
  if (id_cast<Scene *>(BKE_libblock_find_session_uid(bkr.main, ID_SCE, scene_uid)) != bkr.scene) {
    return false;
  }
  bool layer_alive = false;
  for (const ViewLayer &layer : bkr.scene->view_layers) {
    if (&layer == bkr.view_layer && layer.runtime->lifetime == layer_lifetime) {
      layer_alive = true;
      break;
    }
  }
  if (!layer_alive) {
    return false;
  }
  int64_t remaining = objects.size();
  for (const Object &object : bkr.main->objects) {
    if (objects.lookup_default(object.id.session_uid, nullptr) == &object && --remaining == 0) {
      return true;
    }
  }
  return false;
}

static void bake_hold_native_inputs(BakeAPIRender &bkr, wmWindowManager *wm)
{
  auto watch = std::make_shared<BakeInputWatch>();
  watch->main = bkr.main;
  watch->scene = bkr.scene;
  watch->scene_uid = bkr.scene->id.session_uid;
  watch->wm = wm;
  watch->native_run = &bkr;
  if (wm) {
    watch->modal_id = ++bake_modal_id;
  }
  watch->texture_set = bake_find_set(bkr.main, bkr.angelo_input_job);
  if (watch->texture_set) {
    watch->texture_set->destinations.clear();
  }
  watch->guards_inputs = angelo_guarded_bake(bkr);
  bake_hold_links(*watch, &bkr.scene->id);
  bake_hold_links(*watch, &bkr.ob->id);
  for (const PointerRNA &ptr : bkr.selected_objects) {
    bake_hold_links(*watch, &static_cast<Object *>(ptr.data)->id);
  }
  if (bkr.custom_cage_object) {
    bake_hold_links(*watch, &bkr.custom_cage_object->id);
  }
  if (watch->guards_inputs) {
    Set<uint32_t> images = bkr.angelo_destination_uids;
    images.add(bkr.angelo_image);
    for (const AngeloBakePass &pass : bkr.angelo_passes) {
      images.add(pass.image_uid);
    }
    for (Image &image : bkr.main->images) {
      if (images.contains(image.id.session_uid)) {
        bake_hold_links(*watch, &image.id);
      }
    }
    bake_record_input_images(*watch, bkr.angelo_baseline.get());
  }
  bkr.inputs = watch;
  bake_inputs_register(watch);
}

static wmOperatorStatus bake_invoke(bContext *C, wmOperator *op, const wmEvent * /*event*/)
{
  wmJob *wm_job;
  Render *re;
  Scene *scene = CTX_data_scene(C);

  bake_set_props(op, scene);

  /* only one render job at a time */
  if (WM_jobs_customdata_from_type(CTX_wm_manager(C), scene, WM_JOB_TYPE_OBJECT_BAKE)) {
    return OPERATOR_CANCELLED;
  }

  BakeAPIRender *bkr = MEM_new<BakeAPIRender>(__func__);

  /* init bake render */
  bake_init_api_data(op, C, bkr);
  const auto owner = bake_find_set(bkr->main, bkr->angelo_input_job);
  if (!bkr->angelo_destination_uids.is_empty()) {
    /* The runner backed up those images before dispatching any bake-start callbacks. */
    angelo_baseline_take(bkr);
  }
  const uint32_t scene_uid = bkr->angelo_scene_uid;
  const SessionUID layer_lifetime = bkr->view_layer->runtime->lifetime;
  Map<uint32_t, const Object *> objects;
  objects.add(bkr->ob->id.session_uid, bkr->ob);
  for (const PointerRNA &ptr : bkr->selected_objects) {
    const Object *object = static_cast<const Object *>(ptr.data);
    objects.add_overwrite(object->id.session_uid, object);
  }
  if (bkr->custom_cage_object) {
    objects.add_overwrite(bkr->custom_cage_object->id.session_uid, bkr->custom_cage_object);
  }
  {
    /* Angelo: a bake_pre handler can remove the object or the scene the bake then reads: it is
     * cancelled instead (BKE_angelo_free_watch.hh). */
    const blender::bke::angelo::FreeWatch watch(bkr->ob, bkr->scene);
    BKE_callback_exec_id(bkr->main, &bkr->ob->id, BKE_CB_EVT_OBJECT_BAKE_PRE);
    if (watch.freed()) {
      /* Nothing of the job started yet (no deadline, no G.is_rendering, no auto-pause): only the
       * data goes, never another render's state (#bake_freejob ends those). */
      MEM_delete(bkr);
      BKE_report(op->reports, RPT_ERROR, "The bake was cancelled: a handler removed its object or scene");
      return OPERATOR_CANCELLED;
    }
  }
  const double guard_start = angelo_guard_start();
  const bool context_alive = CTX_data_main(C) == bkr->main &&
                             angelo_bake_context_alive(*bkr, scene_uid, layer_lifetime, objects);
  if (guard_start != 0.0) {
    CLOG_INFO(&LOG_BAKE_GUARD,
              "Bake guard start context: %d objects, %.3f ms",
              int(objects.size()),
              1000.0 * (BLI_time_now_seconds() - guard_start));
  }
  if (!context_alive) {
    BKE_report(op->reports,
               RPT_ERROR,
               "The bake's scene, view layer or objects changed before it started. Start the bake again.");
    MEM_delete(bkr);
    return OPERATOR_CANCELLED;
  }
  if ((owner && owner != bake_find_set(bkr->main, bkr->angelo_input_job)) ||
      WM_jobs_customdata_from_type(CTX_wm_manager(C), scene, WM_JOB_TYPE_OBJECT_BAKE))
  {
    MEM_delete(bkr);
    return OPERATOR_CANCELLED;
  }
  /* The callback may have changed the editor that displays the bake. Find it on the current screen. */
  bScreen *screen = CTX_wm_screen(C);
  bkr->area = screen ? BKE_screen_find_big_area(screen, SPACE_IMAGE, 10) : nullptr;
  RE_angelo_look_persistent_release(nullptr);
  re = bkr->render = RE_NewSceneRender(scene);

  /* setup new render */
  RE_test_break_cb(re, POINTER_FROM_UINT(bkr->scene->id.session_uid), bake_break);
  RE_progress_cb(re, bkr, bake_progress_update);

  /* setup job */
  wm_job = WM_jobs_get(CTX_wm_manager(C),
                       CTX_wm_window(C),
                       scene,
                       "Baking texture...",
                       WM_JOB_EXCL_RENDER | WM_JOB_PRIORITY | WM_JOB_PROGRESS |
                           (bkr->is_quiet ? WM_JOB_QUIET : eWM_JobFlag(0)),
                       WM_JOB_TYPE_OBJECT_BAKE);
  WM_jobs_customdata_set(wm_job, bkr, bake_freejob);
  /* Angelo: its image writes hold this job's main-thread lock, which the main thread yields from its event loop.
   * A background Blender runs no event loop to yield it, so there the writes take no lock (as before 2.2.0). */
  bkr->angelo_wm_job = G.background ? nullptr : wm_job;
  /* Angelo: the job writes the operator's reports; they are its own (#WM_jobs_reports_attach). */
  WM_jobs_reports_attach(wm_job, bkr->reports);
  /* TODO: only draw bake image, can we enforce this. */
  WM_jobs_timer(
      wm_job, 0.5, (bkr->target == R_BAKE_TARGET_VERTEX_COLORS) ? NC_GEOM | ND_DATA : NC_IMAGE, 0);
  WM_jobs_callbacks_ex(
      wm_job, bake_startjob, nullptr, nullptr, nullptr, bake_job_complete, bake_job_canceled);

  G.is_break = false;
  G.is_rendering = true;

  ED_render_view3d_auto_pause(CTX_data_main(C), true);

  angelo_mark(bkr, false); /* Angelo: this run's outcome is not known yet (#angelo_mark_complete). */
  angelo_mark_stale(bkr, true);
  bake_hold_native_inputs(*bkr, CTX_wm_manager(C));
  op->customdata = POINTER_FROM_UINT(bkr->inputs->modal_id);
  WM_jobs_start(CTX_wm_manager(C), wm_job);

  WM_cursor_wait(false);

  /* add modal handler for ESC */
  WM_event_add_modal_handler(C, op);

  WM_event_add_notifier(C, NC_SCENE | ND_RENDER_RESULT, scene);
  return OPERATOR_RUNNING_MODAL;
}

static std::shared_ptr<BakeInputWatch> bake_find_worker(const BakeInputWatch &owner)
{
  std::scoped_lock lock(bake_inputs_mutex);
  for (const auto &watch : bake_inputs) {
    if (watch->texture_set.get() == &owner && bake_owns_worker(*watch)) {
      return watch;
    }
  }
  return nullptr;
}

static bool bake_destination_evidence(BakeInputWatch &watch)
{
  const auto scene = std::find_if(watch.main->scenes.begin(), watch.main->scenes.end(),
                                  [&](const Scene &scene) {
                                    return &scene == watch.scene && scene.id.session_uid == watch.scene_uid;
                                  });
  if (scene == watch.main->scenes.end()) {
    return false;
  }
  Map<uint32_t, Image *> live;
  for (Image &image : watch.main->images) {
    live.add(image.id.session_uid, &image);
  }
  Vector<int> evidence;
  for (const AngeloImageBaseline &entry : watch.destinations) {
    Image *image = live.lookup_default(entry.uid, nullptr);
    const bool refused = entry.refused || !image || !angelo_tracks_revisions(*image) ||
                         angelo_revisions(image) != entry.revisions;
    /* Match the revision values exposed by Image RNA. The comparison above uses all bits. */
    evidence.extend({int(entry.uid),
                     int(entry.revisions.first & 0x7fffffff),
                     int(entry.revisions.second & 0x7fffffff),
                     int(entry.written) | (int(refused) << 1)});
  }
  IDP_ReplaceInGroup(IDP_EnsureProperties(&watch.scene->id),
                     bke::idprop::create("_angelo_bake_destinations", evidence.as_span()).release());
  return true;
}

bool angelo_bake_inputs_control(Main *bmain,
                                Scene *scene,
                                const StringRef job_ref,
                                const StringRef action,
                                const StringRef nodes_ref)
{
  if (!BLI_thread_is_main()) {
    return false;
  }
  const std::string job(job_ref);
  auto watch = bake_find_set(action == "CLOSE" ? nullptr : bmain, job);
  if (action == "OPEN" || action == "OPEN_SINGLE") {
    if (watch || job.empty() || bmain == nullptr || scene == nullptr ||
        BLI_findindex(&bmain->scenes, scene) == -1)
    {
      return false;
    }
    watch = std::make_shared<BakeInputWatch>();
    watch->main = bmain;
    watch->scene = scene;
    watch->scene_uid = scene->id.session_uid;
    watch->job = job;
    watch->guards_inputs = true;
    watch->single_bake = (action == "OPEN_SINGLE");
    bake_hold_links(*watch, &scene->id);
    bake_record_input_images(*watch);
    bake_record_settings(*watch);
    bake_inputs_register(watch);
    return true;
  }
  if (!watch) {
    return false;
  }
  if (action == "CLOSE") {
    bake_inputs_unregister(watch);
    return true;
  }
  if (action == "RUNNING") {
    return bake_find_worker(*watch) != nullptr;
  }
  if (action == "CANCELLED") {
    return watch->cancelled.load();
  }
  if (action == "COMMITTED") {
    return watch->committed.load(std::memory_order_acquire);
  }
  if (action == "HOLD_AFTER_COMMIT") {
    if ((G.f & G_FLAG_EVENT_SIMULATE) == 0 || !watch->single_bake ||
        watch->committed.load(std::memory_order_acquire))
    {
      return false;
    }
    std::scoped_lock lock(bake_inputs_mutex);
    watch->hold_after_commit.store(true, std::memory_order_release);
    return true;
  }
  if (action == "RELEASE_AFTER_COMMIT") {
    std::scoped_lock lock(bake_inputs_mutex);
    watch->hold_after_commit.store(false, std::memory_order_release);
    bake_inputs_cv.notify_all();
    return true;
  }
  if (action == "STOP") {
    const auto worker = bake_find_worker(*watch);
    {
      std::scoped_lock lock(bake_inputs_mutex);
      watch->cancelled = true;
      watch->hold_after_commit.store(false, std::memory_order_release);
      if (worker) {
        worker->cancelled = true;
        worker->hold_after_commit.store(false, std::memory_order_release);
      }
      bake_inputs_cv.notify_all();
    }
    if (worker) {
      WM_jobs_stop_type(worker->wm, worker->scene, WM_JOB_TYPE_OBJECT_BAKE);
    }
    return true;
  }
  if (action == "DRAIN") {
    bake_interrupt_inputs([&](const BakeInputWatch &candidate) {
      return &candidate == watch.get() || candidate.texture_set == watch;
    });
    return true;
  }
  if (action == "DESTINATIONS") {
    return !bake_find_worker(*watch) && bake_destination_evidence(*watch);
  }
  if (action == "INTERRUPTED") {
    return watch->state == BakeInputState::Interrupted;
  }
  if (action == "REFUSED_CHANGED" || action == "REFUSED_INTERRUPTED") {
    const BakeInputState reason = action == "REFUSED_CHANGED" ? BakeInputState::Changed :
                                                               BakeInputState::Interrupted;
    return watch->refusal == reason;
  }
  if (action == "VERIFY") {
    return bake_verify_set(*watch);
  }
  if (action == "STAGE") {
    watch->staging = true;
    return true;
  }
  if (action == "RESUME") {
    if (watch->state == BakeInputState::Current && !watch->committed.load(std::memory_order_acquire)) {
      bake_record_settings(*watch);
    }
    watch->staged_nodes.clear();
    std::istringstream nodes{std::string(nodes_ref)};
    uint32_t owner;
    int identifier;
    while (nodes >> owner >> identifier) {
      watch->staged_nodes.add({owner, identifier});
    }
    watch->staging = false;
    return true;
  }
  return false;
}

void OBJECT_OT_bake(wmOperatorType *ot)
{
  PropertyRNA *prop;

  /* identifiers */
  ot->name = "Bake";
  ot->description = "Bake image textures of selected objects";
  ot->idname = "OBJECT_OT_bake";

  /* API callbacks. */
  ot->exec = bake_exec;
  ot->modal = bake_modal;
  ot->invoke = bake_invoke;
  ot->poll = ED_operator_object_active_editable_mesh;

  RNA_def_enum(
      ot->srna,
      "type",
      rna_enum_bake_pass_type_items,
      SCE_PASS_COMBINED,
      "Type",
      "Type of pass to bake, some of them may not be supported by the current render engine");
  RNA_def_enum_flag(ot->srna,
                    "pass_filter",
                    rna_enum_bake_pass_filter_type_items,
                    R_BAKE_PASS_FILTER_NONE,
                    "Pass Filter",
                    "Filter to combined, diffuse, glossy, transmission and subsurface passes");
  RNA_def_string_file_path(ot->srna,
                           "filepath",
                           nullptr,
                           FILE_MAX,
                           "File Path",
                           "Image filepath to use when saving externally");
  RNA_def_int(ot->srna,
              "width",
              512,
              1,
              INT_MAX,
              "Width",
              "Horizontal dimension of the baking map (external only)",
              64,
              4096);
  RNA_def_int(ot->srna,
              "height",
              512,
              1,
              INT_MAX,
              "Height",
              "Vertical dimension of the baking map (external only)",
              64,
              4096);
  RNA_def_int(ot->srna,
              "margin",
              16,
              0,
              INT_MAX,
              "Margin",
              "Extends the baked result as a post process filter",
              0,
              64);
  RNA_def_enum(ot->srna,
               "margin_type",
               rna_enum_bake_margin_type_items,
               R_BAKE_EXTEND,
               "Margin Type",
               "Which algorithm to use to generate the margin");
  RNA_def_boolean(ot->srna,
                  "use_selected_to_active",
                  false,
                  "Selected to Active",
                  "Bake shading on the surface of selected objects to the active object");
  RNA_def_float(ot->srna,
                "max_ray_distance",
                0.0f,
                0.0f,
                FLT_MAX,
                "Max Ray Distance",
                "The maximum ray distance for matching points between the active and selected "
                "objects. If zero, there is no limit",
                0.0f,
                1.0f);
  RNA_def_float(ot->srna,
                "cage_extrusion",
                0.0f,
                0.0f,
                FLT_MAX,
                "Cage Extrusion",
                "Inflate the active object by the specified distance for baking. This helps "
                "matching to points nearer to the outside of the selected object meshes",
                0.0f,
                1.0f);
  RNA_def_string(ot->srna,
                 "cage_object",
                 nullptr,
                 MAX_NAME,
                 "Cage Object",
                 "Object to use as cage, instead of calculating the cage from the active object "
                 "with cage extrusion");
  RNA_def_enum(ot->srna,
               "normal_space",
               rna_enum_normal_space_items,
               R_BAKE_SPACE_TANGENT,
               "Normal Space",
               "Choose normal space for baking");
  prop = RNA_def_enum(ot->srna,
                      "normal_r",
                      rna_enum_normal_swizzle_items,
                      R_BAKE_POSX,
                      "R",
                      "Axis to bake in red channel");
  RNA_def_property_translation_context(prop, BLT_I18NCONTEXT_COLOR);
  prop = RNA_def_enum(ot->srna,
                      "normal_g",
                      rna_enum_normal_swizzle_items,
                      R_BAKE_POSY,
                      "G",
                      "Axis to bake in green channel");
  RNA_def_property_translation_context(prop, BLT_I18NCONTEXT_COLOR);
  prop = RNA_def_enum(ot->srna,
                      "normal_b",
                      rna_enum_normal_swizzle_items,
                      R_BAKE_POSZ,
                      "B",
                      "Axis to bake in blue channel");
  RNA_def_property_translation_context(prop, BLT_I18NCONTEXT_COLOR);
  RNA_def_enum(ot->srna,
               "target",
               rna_enum_bake_target_items,
               R_BAKE_TARGET_IMAGE_TEXTURES,
               "Target",
               "Where to output the baked map");
  RNA_def_enum(ot->srna,
               "save_mode",
               rna_enum_bake_save_mode_items,
               R_BAKE_SAVE_INTERNAL,
               "Save Mode",
               "Where to save baked image textures");
  RNA_def_boolean(ot->srna,
                  "use_clear",
                  false,
                  "Clear",
                  "Clear images before baking (only for internal saving)");
  RNA_def_boolean(ot->srna, "use_cage", false, "Cage", "Cast rays to active object from a cage");
  RNA_def_boolean(
      ot->srna,
      "use_split_materials",
      false,
      "Split Materials",
      "Split baked maps per material, using material name in output file (external only)");
  RNA_def_boolean(ot->srna,
                  "use_automatic_name",
                  false,
                  "Automatic Name",
                  "Automatically name the output file with the pass type");
  RNA_def_string(ot->srna,
                 "uv_layer",
                 nullptr,
                 MAX_CUSTOMDATA_LAYER_NAME_NO_PREFIX,
                 "UV Layer",
                 "UV layer to override active");
  /* Angelo: set by Angelo's bake jobs, whose card shows the progress and the outcome. */
  PropertyRNA *quiet = RNA_def_boolean(
      ot->srna,
      "angelo_quiet",
      false,
      "Quiet",
      "The caller shows the progress and the outcome: no status bar progress, no info report");
  RNA_def_property_flag(quiet, PropertyFlag(PROP_HIDDEN | PROP_SKIP_SAVE));
  /* Angelo: a texture set's lighting maps, each into its own image, baked in one engine session. */
  PropertyRNA *passes = RNA_def_string(
      ot->srna,
      "angelo_passes",
      nullptr,
      0,
      "Passes",
      "Every pass to bake, one a line: type, filters joined by +, and the image it is baked into, separated by tabs");
  RNA_def_property_flag(passes, PropertyFlag(PROP_HIDDEN | PROP_SKIP_SAVE));
  /* Angelo: the face materials a staged bake can shade. */
  PropertyRNA *staged = RNA_def_string(
      ot->srna,
      "angelo_materials",
      nullptr,
      0,
      "Staged Materials",
      "Session UIDs of the materials the caller prepared, separated by spaces");
  RNA_def_property_flag(staged, PropertyFlag(PROP_HIDDEN | PROP_SKIP_SAVE));
  PropertyRNA *required = RNA_def_string(ot->srna,
                                        "angelo_required_materials",
                                        nullptr,
                                        0,
                                        "Required Materials",
                                        "Which staged material UIDs must shade faces; unset requires all staged materials");
  RNA_def_property_flag(required, PropertyFlag(PROP_HIDDEN | PROP_SKIP_SAVE));
  PropertyRNA *job = RNA_def_string(ot->srna, "angelo_input_job", nullptr, 64, "", "");
  RNA_def_property_flag(job, PropertyFlag(PROP_HIDDEN | PROP_SKIP_SAVE));
  PropertyRNA *destinations = RNA_def_string(ot->srna, "angelo_destinations", nullptr, 0, "", "");
  RNA_def_property_flag(destinations, PropertyFlag(PROP_HIDDEN | PROP_SKIP_SAVE));
  PropertyRNA *own_image = RNA_def_string(ot->srna,
                                          "angelo_image",
                                          nullptr,
                                          MAX_ID_NAME - 2,
                                          "Bake Image",
                                          "The session UID (as ID.session_uid) of the caller's own image, "
                                          "the only image every slot of the target's image "
                                          "table may register (its faces' slots must; an unused slot may "
                                          "register none)");
  RNA_def_property_flag(own_image, PropertyFlag(PROP_HIDDEN | PROP_SKIP_SAVE));
  PropertyRNA *tiles_prop = RNA_def_string(
      ot->srna,
      "angelo_tiles",
      nullptr,
      0,
      "Dirty UDIM Tiles",
      "Space-separated UDIM tile numbers (e.g. '1001 1004') for incremental dirty-tile baking");
  RNA_def_property_flag(tiles_prop, PropertyFlag(PROP_HIDDEN | PROP_SKIP_SAVE));
}

}  // namespace blender::ed::object
