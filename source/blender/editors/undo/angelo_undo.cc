/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup edundo
 *
 * A typed commit changes Main, even when the artist is using Sculpt's incremental Undo.
 * Save that incremental state before the commit. Hide the baseline only when the previous
 * incremental step remains an exact destination; otherwise retain a visible before-edit state.
 * Encoding both snapshots before changing the stack also preserves redo on a refused commit.
 */

#include "MEM_guardedalloc.h"

#include <cstring>
#include <limits>
#include <optional>
#include <string>
#include <utility>

#include "BLI_listbase.hh"
#include "BLI_set.hh"
#include "BLI_string.hh"
#include "BLI_threads.hh"
#include "BLI_vector.hh"

#include "DNA_object_types.h"
#include "DNA_layer_types.h"
#include "DNA_scene_types.h"

#include "BKE_angelo_stage_links.hh"
#include "BKE_angelo_document_replacement.hh"
#include "BKE_blender_undo.hh"
#include "BKE_context.hh"
#include "BKE_global.hh"
#include "BKE_lib_id.hh"
#include "BKE_layer.hh"
#include "BKE_lib_override.hh"
#include "BKE_lib_query.hh"
#include "BKE_main.hh"
#include "BKE_object.hh"
#include "BKE_object_types.hh"
#include "BKE_paint.hh"
#include "BKE_sculpt_undo.hh"
#include "BKE_scene.hh"
#include "BKE_undo_system.hh"

#include "BLO_undofile.hh"
#include "BLO_writefile.hh"

#include "BLT_translation.hh"

#include "../sculpt_paint/mesh/sculpt_main_undo_grids.hh"
#include "../sculpt_paint/mesh/sculpt_main_undo_snapshot_access.hh"
#include "../../windowmanager/intern/wm_checkpoint.hh"

#include "ED_sculpt.hh"
#include "ED_undo.hh"
#include "angelo_asset_noundo_delta.hh"
#include "angelo_undo_memfile_compare.hh"

#include "RNA_access.hh"
#include "WM_api.hh"
#include "WM_types.hh"

#include "undo_intern.hh"
#include "BLI_memory_utils.hh"

namespace blender {

struct AngeloUndoCapture {
  bContext *context = nullptr;
  Main *main = nullptr;
  wmWindowManager *wm = nullptr;
  wmWindow *window = nullptr;
  UndoStack *stack = nullptr;
  UndoStep *active = nullptr;
  MemFileUndoStep *before = nullptr;
  /* The MemFile the Before was encoded against (its chunks shared), or null when independent. */
  MemFileUndoStep *before_reference = nullptr;
  MemFileUndoStep *pending_after = nullptr;
  UndoCaptureScope *guard = nullptr;
  uint scene_uid = 0;
  Set<uint> artist_scene_uids;
  bool operation_active = false;
  bool finished = false;
  bool stock_asset = false;
  bool typed_settings = false;
  bool settings_depth_released = false;
  bool settings_file_saved = false;
  bool one_file = false;
  char asset_label[sizeof(UndoStep::name)] = {};
  const Scene *asset_scene = nullptr;
  const ViewLayer *asset_view_layer = nullptr;
  SessionUID asset_view_layer_lifetime;
  ed::undo::asset::AssetNoUndoDelta *asset_noundo = nullptr;
  bool asset_publication_attempted = false;
  bool asset_history_published = false;
  bool asset_restore_dispatched = false;
  bool asset_undo_depth_released = false;
  AngeloAssetTransactionResult asset_result;
};

/** Restore writer bookkeeping on original and embedded IDs after detached capture. */
class RecalcRestore {
  struct Saved {
    ID *id;
    uint before;
    uint after;
  };
  Vector<Saved> saved_;
  Set<ID *> seen_;

  void remember(ID *id)
  {
    if (id && seen_.add(id)) {
      saved_.append({id, id->recalc_up_to_undo_push, id->recalc_after_undo_push});
    }
  }

 public:
  explicit RecalcRestore(Main *bmain)
  {
    ID *id;
    FOREACH_MAIN_ID_BEGIN (bmain, id) {
      remember(id);
      BKE_library_foreach_ID_link(
          bmain,
          id,
          [this](LibraryIDLinkCallbackData *data) {
            if (data->cb_flag & IDWALK_CB_EMBEDDED) {
              remember(*data->id_pointer);
            }
            return IDWALK_RET_NOP;
          },
          nullptr,
          IDWALK_READONLY);
    }
    FOREACH_MAIN_ID_END;
  }
  void keep()
  {
    saved_.clear();
  }
  ~RecalcRestore()
  {
    for (const Saved &saved : saved_) {
      saved.id->recalc_up_to_undo_push = saved.before;
      saved.id->recalc_after_undo_push = saved.after;
    }
  }
};

static void detached_free(MemFileUndoStep *step)
{
  if (step) {
    BLI_assert(!step->step.prev && !step->step.next);
    if (step->data) { step->step.type->step_free(&step->step); }
    else {
      ed::sculpt_paint::undo::main_undo_state_free(step->angelo_sculpt_state);
      ed::undo::asset::asset_noundo_delta_free(step->angelo_asset_noundo_delta);
    }
    MEM_delete(step);
  }
}

/** Equality of encoded Main, not of editor runtime or the cost of owning these chunks. */
/* `same_document`: compare what the snapshots hold, apart from when each was written
 * (angelo_undo_memfile_compare.hh); otherwise every byte. */
static bool memfile_contents_equal(const MemFile &a, const MemFile &b, const bool same_document = false)
{
  if (same_document) {
    if (!ed::undo::angelo_compare::same_document_chunks(a, b)) {
      return false;
    }
  }
  else {
    const MemFileChunk *x = static_cast<const MemFileChunk *>(a.chunks.first());
    const MemFileChunk *y = static_cast<const MemFileChunk *>(b.chunks.first());
    while (x && y) {
      if (x->id_session_uid != y->id_session_uid || x->size != y->size ||
          (x->buf != y->buf && x->size != 0 && std::memcmp(x->buf, y->buf, x->size) != 0))
      {
        return false;
      }
      x = static_cast<const MemFileChunk *>(x->next);
      y = static_cast<const MemFileChunk *>(y->next);
    }
    if (x || y) {
      return false;
    }
  }
  const int64_t a_shared = a.shared_storage ? a.shared_storage->sharing_info_by_address_id.size() :
                                              0;
  const int64_t b_shared = b.shared_storage ? b.shared_storage->sharing_info_by_address_id.size() :
                                              0;
  if (a_shared != b_shared) {
    return false;
  }
  if (a_shared) {
    for (const auto &item : a.shared_storage->sharing_info_by_address_id.items()) {
      const ImplicitSharingInfoAndData *other =
          b.shared_storage->sharing_info_by_address_id.lookup_ptr(item.key);
      /* Both MemFiles hold strong references. Matching immutable owners and data addresses
       * therefore proves equality without rereading shared geometry buffers. */
      if (!other || item.value.sharing_info != other->sharing_info ||
          item.value.data != other->data)
      {
        return false;
      }
    }
  }
  return true;
}

static bool captured_states_equal(const MemFileUndoStep &a, const MemFileUndoStep &b)
{
  /* An untagged MemFile has no provenance for live Sculpt geometry. Equal raw Main may hold
   * stale Mesh data while its BMesh has changed; never enrich or replace that old boundary. */
  return a.angelo_sculpt_state && b.angelo_sculpt_state &&
         memfile_contents_equal(a.data->memfile, b.data->memfile) &&
         ed::sculpt_paint::undo::main_undo_state_equals(*a.angelo_sculpt_state,
                                                        *b.angelo_sculpt_state);
}

/* `window`: the window the snapshot is made in, whose scene it records (BLO_writefile.hh,
 * #BLO_UndoWindowScope); required, so no capture can leave it out (review 9 of 8c77be0322c: a
 * stock-asset capture without its scope). A transaction's snapshots come through
 * `capture_transaction_memfile`, which supplies the transaction's own window. */
static MemFileUndoStep *capture_memfile(Main *bmain,
                                        const wmWindow *window,
                                        MemFileUndoStep *previous,
                                        const bool keep_bookkeeping,
                                        const char **r_error,
                                        MemFileUndoStep **r_pending = nullptr,
                                        const bool fail_encode = false)
{
  const BLO_UndoWindowScope own_window(window);
  ed::sculpt_paint::undo::MainUndoState *sculpt_state =
      ed::sculpt_paint::undo::main_undo_state_capture(*bmain, r_error);
  if (*r_error) {
    return nullptr;
  }
  BLI_SCOPED_DEFER([&]() {
    ed::sculpt_paint::undo::main_undo_state_free(sculpt_state);
  });
  /* Artist geometry and pending flush flags remain untouched. Each runtime adjunct owns the
   * state absent from Main; only the serializer's bookkeeping is restored on abandon/failure. */
  RecalcRestore recalc_restore(bmain);
  MemFile *reference = previous ? &previous->data->memfile : nullptr;
  Vector<bool> future;
  if (reference) {
    for (MemFileChunk &chunk : reference->chunks) {
      future.append(chunk.is_identical_future);
    }
  }
  bool encoded = false;
  BLI_SCOPED_DEFER([&]() {
    if (reference && !encoded) {
      int i = 0;
      for (MemFileChunk &chunk : reference->chunks) {
        chunk.is_identical_future = future[i++];
      }
    }
  });
  if (reference) {
    for (MemFileChunk &chunk : reference->chunks) { chunk.is_identical_future = false; }
  }

  MemFileUndoStep *step = MEM_new_zeroed<MemFileUndoStep>(__func__);
  if (r_pending) { *r_pending = step; }
  step->angelo_sculpt_state = sculpt_state;
  sculpt_state = nullptr;
  step->step.type = BKE_UNDOSYS_TYPE_MEMFILE;
  step->step.use_old_bmain_data = !bmain->use_memfile_full_barrier;
  STRNCPY(step->step.name, CTX_N_(BLT_I18NCONTEXT_OPERATOR_DEFAULT, "Apply Checked Program"));
  step->data = MEM_new_zeroed<MemFileUndoData>(__func__);
  const bool ok = BLO_write_file_mem(
      bmain, reference, &step->data->memfile, G.fileflags | G_FILE_RECOVER_WRITE);
  const size_t sculpt_bytes = step->angelo_sculpt_state ? ed::sculpt_paint::undo::main_undo_state_memory_size(
                                                 *step->angelo_sculpt_state) :
                                             0;
  if (!ok || fail_encode || sculpt_bytes == std::numeric_limits<size_t>::max() ||
      sculpt_bytes > std::numeric_limits<size_t>::max() - step->data->memfile.size)
  {
    if (reference) {
      int i = 0;
      for (MemFileChunk &chunk : reference->chunks) {
        chunk.is_identical_future = future[i++];
      }
    }
    if (r_pending) { *r_pending = nullptr; }
    detached_free(step);
    *r_error = "Could not encode the native commit Undo snapshot";
    return nullptr;
  }
  step->data->undo_size = BLO_memfile_undo_size(&step->data->memfile);
  step->step.data_size = step->data->undo_size + sculpt_bytes;
  if (keep_bookkeeping) {
    recalc_restore.keep();
  }
  encoded = true;
  return step;
}

class InitialCheckpointRecalcRestore {
  struct Saved { ID *id; uint before, after; };
  Vector<Saved> saved_;
  size_t charged_ = 0;
  int64_t expected_ = 0;
  bool valid_ = false;
  void remember(ID *id)
  {
    if (id) {
      if (saved_.size() >= expected_) { valid_ = false; return; }
      saved_.append({id, id->recalc_up_to_undo_push, id->recalc_after_undo_push});
    }
  }
  static void foreach_owner(Main &main, FunctionRef<void(ID *)> visit)
  {
    ID *id;
    FOREACH_MAIN_ID_BEGIN (&main, id) {
      visit(id);
      BKE_library_foreach_ID_link(&main, id, [&](LibraryIDLinkCallbackData *data) {
        if (data->cb_flag & IDWALK_CB_EMBEDDED) { visit(*data->id_pointer); }
        return IDWALK_RET_NOP;
      }, nullptr, IDWALK_READONLY);
    }
    FOREACH_MAIN_ID_END;
  }
 public:
  explicit InitialCheckpointRecalcRestore(Main &main, const size_t limit)
  {
    /* Duplicate embedded references need no Set: all values are recorded before the writer
     * changes bookkeeping, so restoring an ID repeatedly restores the same exact values.
     * Count first without growing owned containers; reserve the complete vector before append. */
    bool admitted = true;
    foreach_owner(main, [&](ID *id) {
      if (!id || !admitted) { return; }
      if (expected_ == std::numeric_limits<int64_t>::max() ||
          size_t(expected_) >= limit / sizeof(Saved)) { admitted = false; return; }
      expected_++;
    });
    if (!admitted) { return; }
    if (expected_ > saved_.capacity()) {
      /* BLI Vector reserve grows to max(requested, 2*capacity). Charge the whole fresh buffer,
       * including its overlap with inline storage; allocator overhead has a separate reserve. */
      const int64_t capacity = std::max(expected_, saved_.capacity() * 2);
      if (uint64_t(capacity) > limit / sizeof(Saved)) { return; }
      charged_ = size_t(capacity) * sizeof(Saved);
      saved_.reserve(expected_);
    }
    valid_ = true;
    foreach_owner(main, [&](ID *id) { remember(id); });
    valid_ = valid_ && saved_.size() == expected_;
  }
  bool valid() const { return valid_; }
  size_t charged_bytes() const { return charged_; }
  ~InitialCheckpointRecalcRestore()
  {
    for (const Saved &saved : saved_) {
      saved.id->recalc_up_to_undo_push = saved.before;
      saved.id->recalc_after_undo_push = saved.after;
    }
  }
};

/* Every snapshot of a transaction (its Before and its published After, the stock-asset path's and
 * the program commit's) records the window the transaction began in (`capture.window`, the context
 * window at `undo_begin_impl`), never one a call site picks: review 10 of 21b0c4ee01b found a capture
 * site could pass none and record the OS-focused window's scene. A window closed since refuses the
 * snapshot rather than recording another window's scene; the caller's failure path recovers. */
static MemFileUndoStep *capture_transaction_memfile(const AngeloUndoCapture &capture,
                                                    MemFileUndoStep *previous,
                                                    const bool keep_bookkeeping,
                                                    const char **r_error,
                                                    MemFileUndoStep **r_pending = nullptr,
                                                    const bool fail_encode = false)
{
  bool open = false;
  if (capture.wm && capture.window) {
    for (const wmWindow &window : capture.wm->windows) {
      open |= &window == capture.window;
    }
  }
  if (!open) {
    *r_error = "The window this change began in is no longer open; its Undo step was not recorded";
    return nullptr;
  }
  return capture_memfile(
      capture.main, capture.window, previous, keep_bookkeeping, r_error, r_pending, fail_encode);
}

static MemFileUndoStep *capture_checkpoint_initial(Main &main,
                                                   const wmWindow *window,
                                                   const char **error)
{
  const BLO_UndoWindowScope own_window(window);   /* Its scene: capture_memfile's. */
  ed::sculpt_paint::checkpoint::CodecLimits limits;
  if (!WM_checkpoint_memory_limits(limits, 0, nullptr)) {
    *error = "Insufficient available memory for initial checkpoint Undo"; return nullptr;
  }
  size_t used = sizeof(MemFileUndoStep) + sizeof(MemFileUndoData);
  if (used > limits.max_backing_bytes) {
    *error = "Initial checkpoint Undo control exceeds finite admission"; return nullptr;
  }
  InitialCheckpointRecalcRestore recalc(main, limits.max_backing_bytes - used);
  if (!recalc.valid()) {
    *error = "Initial checkpoint bookkeeping exceeds finite admission"; return nullptr;
  }
  used += recalc.charged_bytes();
  auto *sculpt = ed::sculpt_paint::undo::main_undo_state_capture_initial_checkpoint(
      main, limits.max_backing_bytes, used, error);
  if (*error) { return nullptr; }
  MemFileUndoStep *step = MEM_new_zeroed<MemFileUndoStep>(__func__);
  step->angelo_sculpt_state = sculpt;
  step->step.type = BKE_UNDOSYS_TYPE_MEMFILE;
  step->data = MEM_new_zeroed<MemFileUndoData>(__func__);
  const BlendMemFileWriteResult result = BLO_write_file_mem_bounded(
      &main, &step->data->memfile, G.fileflags | G_FILE_RECOVER_WRITE,
      limits.max_backing_bytes - used);
  const size_t sculpt_bytes = sculpt ? ed::sculpt_paint::undo::main_undo_state_memory_size(*sculpt) : 0;
  if (result != BlendMemFileWriteResult::Success ||
      sculpt_bytes > SIZE_MAX - step->data->memfile.size) {
    detached_free(step);
    *error = "Could not encode initial checkpoint Undo within finite admission"; return nullptr;
  }
  step->data->undo_size = BLO_memfile_undo_size(&step->data->memfile);
  step->step.data_size = sculpt_bytes + step->data->undo_size;
  return step;
}

/* The window a Restore's own snapshot records: the one the Restore was asked in, while it is one of
 * the live window manager's windows (the UI is kept across the read), else the context's. The file
 * read sets the context to the first window before this snapshot (wm_file_read_post), so a Restore
 * asked from a chat docked in a second window would otherwise record the first window's scene, and an
 * Undo back to "Snapshot Restored" after that window closed would switch scenes (review 13 of
 * b0fb973ea98). */
static const wmWindow *restore_window(const wmWindowManager &wm,
                                      const bContext *C,
                                      const CheckpointCaptureOwner *owner)
{
  const void *asked = BKE_undosys_checkpoint_restore_window(owner);
  for (const wmWindow &window : wm.windows) {
    if (&window == asked) {
      return &window;
    }
  }
  return C ? CTX_wm_window(C) : nullptr;
}

bool ED_angelo_undo_checkpoint_initial(bContext *C,
                                      CheckpointCaptureOwner *owner,
                                      const char **r_error)
{
  const char *local_error = nullptr;
  const char **error = r_error ? r_error : &local_error;
  *error = nullptr;
  /* Validate the lifecycle owner before dereferencing cached document/editor owners. */
  if (!C || !BKE_undosys_checkpoint_capture_validate(owner)) {
    *error = "Initial checkpoint Undo requires the live protected Restore owner";
    return false;
  }
  Main *main = CTX_data_main(C);
  if (!main || main != G_MAIN) {
    *error = "Initial checkpoint Undo has no protected live document";
    return false;
  }
  wmWindowManager *wm = CTX_wm_manager(C);
  /* A callback may change context independently of Main's live WM membership. */
  if (!wm || BLI_findindex(&main->wm, wm) < 0 || !wm->runtime || !wm->runtime->undo_stack) {
    *error = "Initial checkpoint Undo has no protected live document stack";
    return false;
  }
  UndoStack *stack = wm->runtime->undo_stack;
  /* The ordinary MemFile encoder flushes pending Sculpt geometry. Reuse the complete
   * Angelo encoder instead: it retains all graph owners, BMLog provenance and flush flags. */
  MemFileUndoStep *initial = capture_checkpoint_initial(*main, restore_window(*wm, C, owner), error);
  if (!initial) { return false; }
  STRNCPY(initial->step.name, CTX_N_(BLT_I18NCONTEXT_OPERATOR_DEFAULT, "Snapshot Restored"));
  initial->step.use_old_bmain_data = false;
  if (!BKE_undosys_checkpoint_capture_validate(owner) ||
      CTX_data_main(C) != main || CTX_wm_manager(C) != wm ||
      !BKE_undosys_checkpoint_restore_publish(owner, stack, &initial->step))
  {
    detached_free(initial);
    *error = "Protected checkpoint initial Undo publication was refused";
    return false;
  }
  /* The stack now owns the complete snapshot. No context Sculpt dummy or callback is
   * needed; future normal sculpt pushes can use this explicit MemFile destination. */
  main->is_memfile_undo_written = true;
  BKE_main_memfile_undo_synced(main);
  main->use_memfile_full_barrier = false;
  return true;
}

static bool capture_jobs_idle(const Main &bmain, const char **r_error)
{
  for (const wmWindowManager &wm : bmain.wm) {
    if (WM_jobs_has_pending_or_running(&wm)) {
      *r_error = "Finish the pending editor work before capturing a native commit";
      return false;
    }
  }
  return true;
}

bool ED_angelo_undo_scope_validate(bContext *C,
                                    const AngeloUndoCapture *capture,
                                    Main **r_main,
                                    UndoStack **r_stack,
                                    const char **r_error)
{
  if (!capture || capture->finished || !BKE_undosys_capture_validate(capture->guard) ||
      BKE_undosys_restore_phase() != UndoRestorePhase::Preparing ||
      CTX_data_main(C) != capture->main || CTX_wm_manager(C) != capture->wm ||
      CTX_wm_window(C) != capture->window || capture->wm->runtime->undo_stack != capture->stack ||
      capture->wm->op_undo_depth != 1)
  {
    *r_error = "The exact native commit scope is no longer available";
    return false;
  }
  if (r_main) {
    *r_main = capture->main;
  }
  if (r_stack) {
    *r_stack = capture->stack;
  }
  return true;
}

bool ED_angelo_undo_scope_operation_begin(bContext *C,
                                           AngeloUndoCapture *capture,
                                           Main **r_main,
                                           UndoStack **r_stack,
                                           const char **r_error)
{
  if (!ED_angelo_undo_scope_validate(C, capture, r_main, r_stack, r_error)) {
    return false;
  }
  if (capture->operation_active) {
    *r_error = "A native commit capability is already being consumed";
    return false;
  }
  capture->operation_active = true;
  return true;
}

void ED_angelo_undo_scope_operation_end(AngeloUndoCapture *capture)
{
  BLI_assert(capture && capture->operation_active);
  capture->operation_active = false;
}

bool ED_angelo_undo_scope_operation_active(const AngeloUndoCapture *capture)
{
  return capture && capture->operation_active;
}

bool ED_angelo_undo_scope_id_is_protected(const AngeloUndoCapture *capture, const ID *id)
{
  /* The capability owner establishes current Main/embedded membership before calling. */
  if (!capture || !id) {
    return true;
  }
  const short type = GS(id->name);
  return ELEM(type, ID_WM, ID_SCR, ID_WS, ID_LI) ||
         (type == ID_SCE && capture->artist_scene_uids.contains(id->session_uid));
}

static bool synchronize_grid_owners(AngeloUndoCapture &capture, const char **r_error)
{
  using namespace ed::sculpt_paint::undo;
  if (!BKE_undosys_capture_validate(capture.guard)) {
    *r_error = "The native capture owner changed before synchronization";
    return false;
  }
  bool has_grids = false;
  for (const Object &object : capture.main->objects) {
    const SculptSession *ss = object.runtime->sculpt_session;
    has_grids |= (object.mode & OB_MODE_SCULPT) && ss && ss->subdiv_ccg;
  }
  if (!has_grids) {
    return true; /* No grid registry/evaluation work for ordinary Object Mode or Dyntopo. */
  }
  if (!capture_jobs_idle(*capture.main, r_error)) {
    return false;
  }
  Vector<MainUndoGridOwnerKey> owners;
  if (!main_undo_grids_collect_owner_keys(*capture.main, owners, r_error)) {
    return false;
  }
  for (const MainUndoGridOwnerKey &key : owners) {
    capture.artist_scene_uids.add(key.scene_uid);
  }
  /* Several Objects may share one canonical graph. Evaluate that graph once, in stable order. */
  Vector<std::pair<uint, std::string>> evaluated;
  for (const MainUndoGridOwnerKey &key : owners) {
    const std::pair<uint, std::string> identity{key.scene_uid, key.view_layer};
    if (evaluated.contains(identity)) {
      continue;
    }
    Scene *scene = nullptr;
    for (Scene &candidate : capture.main->scenes) {
      if (candidate.id.session_uid == key.scene_uid) {
        scene = &candidate;
        break;
      }
    }
    ViewLayer *view_layer = scene ? BKE_view_layer_find(scene, key.view_layer) : nullptr;
    if (!view_layer) {
      *r_error = "A Sculpt owner changed before native synchronization";
      return false;
    }
    Depsgraph *graph = BKE_scene_ensure_depsgraph(capture.main, scene, view_layer);
    BKE_scene_graph_evaluated_ensure(graph, capture.main);
    /* Do not use graph/Scene/ViewLayer pointers again after callback-bearing evaluation. */
    if (!BKE_undosys_capture_validate(capture.guard) ||
        !capture_jobs_idle(*capture.main, r_error))
    {
      if (!*r_error) {
        *r_error = "The native capture owner changed during synchronization";
      }
      return false;
    }
    evaluated.append(identity);
  }
  /* Each graph that ran an Object's Multires modifier rebound its session; restore the authority
   * discovered above, then compare strictly. */
  if (!main_undo_grids_rebind_authorities(*capture.main, owners, r_error)) {
    return false;
  }
  if (!BKE_undosys_capture_validate(capture.guard) || !capture_jobs_idle(*capture.main, r_error)) {
    if (!*r_error) {
      *r_error = "The native capture owner changed during synchronization";
    }
    return false;
  }
  Vector<MainUndoGridOwnerKey> current;
  if (!main_undo_grids_collect_owner_keys(*capture.main, current, r_error)) {
    return false;
  }
  if (current.size() != owners.size()) {
    *r_error = "The Sculpt owner set changed during synchronization";
    return false;
  }
  for (const int i : owners.index_range()) {
    const MainUndoGridOwnerKey &a = owners[i], &b = current[i];
    if (a.object_uid != b.object_uid || a.mesh_uid != b.mesh_uid || a.scene_uid != b.scene_uid ||
        a.authority != b.authority || !STREQ(a.view_layer, b.view_layer))
    {
      *r_error = "The Sculpt owner set changed during synchronization";
      return false;
    }
  }
  /* Pure capture immediately follows and retains its complete freshness/profile checks. */
  return true;
}

/** Whether any sculpted Multires mesh has grids in more than one graph (one Object in several
 * Scenes or view layers, or Objects sharing a mesh). Decoding an ordinary MemFile does not
 * reproduce such grids exactly; unknown counts as shared, keeping the exact boundary visible. */
static bool grids_in_several_graphs(Main &bmain)
{
  Vector<ed::sculpt_paint::undo::MainUndoGridOwnerKey> owners;
  const char *error = nullptr;
  if (!ed::sculpt_paint::undo::main_undo_grids_collect_owner_keys(bmain, owners, &error)) {
    return true;
  }
  Set<uint32_t> meshes;
  for (const ed::sculpt_paint::undo::MainUndoGridOwnerKey &key : owners) {
    if (!meshes.add(key.mesh_uid)) {
      return true;
    }
  }
  return false;
}

static AngeloUndoCapture *undo_begin_impl(bContext *C, const char **r_error,
                                          const bool synchronize, AngeloUndoCapture **r_pending,
                                          const bool typed_settings = false)
{
  if (BKE_undosys_restore_phase() != UndoRestorePhase::Inactive) {
    *r_error = BKE_undosys_restore_refusal_message();
    return nullptr;
  }
  BLI_assert(BLI_thread_is_main());
  Main *bmain = CTX_data_main(C);
  wmWindowManager *wm = CTX_wm_manager(C);
  UndoStack *stack = wm ? wm->runtime->undo_stack : nullptr;
  if (BKE_undosys_recovery_required(stack, bmain)) {
    *r_error = "Undo recovery is required; open a known-valid saved file before applying changes";
    return nullptr;
  }
  if (!bmain || !wm || !stack || !stack->step_active || !(U.uiflag & USER_GLOBALUNDO) ||
      U.undosteps <= 0)
  {
    *r_error = "Enable Global Undo with at least one Undo step before applying a native commit";
    return nullptr;
  }
  for (const wmWindowManager &owner : bmain->wm) {
    if (owner.runtime && owner.runtime->is_interface_locked) {
      *r_error = "Finish the operation locking Blender's interface before applying the staged change";
      return nullptr;
    }
  }
  if (WM_operator_has_modal_undo(*wm)) {
    *r_error = "Finish or cancel the active modal edit before applying the staged change";
    return nullptr;
  }
  if (wm->op_undo_depth != 0 || stack->step_init || stack->group_level != 0 ||
      bmain->no_resync.load() != 0)
  {
    *r_error = "Finish the current stroke or modal edit before applying the staged change";
    return nullptr;
  }
  if (!BKE_sculpt_undo_runtime_preflight(*bmain, r_error)) {
    return nullptr;
  }
  bool has_sculpt_state = false;
  bool has_dyntopo_session = false;
  for (const Object &object : bmain->objects) {
    /* Pose Mode has no Undo type of its own and restores through MemFile Undo. Every other mode
     * keeps its own Undo step or session state, which the Before MemFile cannot restore. */
    if (typed_settings && (object.mode & ~OB_MODE_POSE) != 0) {
      *r_error = "Settings commit Undo requires Object or Pose Mode";
      return nullptr;
    }
    if (object.mode & OB_MODE_EDIT) {
      *r_error = "Finish the Edit Mode interaction before applying the staged change";
      return nullptr;
    }
    const bool sculpting = (object.mode & OB_MODE_SCULPT) && object.runtime->sculpt_session;
    has_sculpt_state |= sculpting;
    has_dyntopo_session |= sculpting && BKE_object_sculpt_use_dyntopo(&object);
  }
  if (typed_settings) {
    for (const Scene &scene : bmain->scenes) {
      if (BKE_angelo_is_stage_scene(scene)) {
        *r_error = "Suspend the private stage before capturing settings commit Undo";
        return nullptr;
      }
    }
  }
  /* The writer does this too. Resolve pending view-layer state before binding the scope. */
  if (!BKE_main_view_layers_synced_ensure(bmain)) {
    *r_error = "Finish the pending view-layer update before applying the staged change";
    return nullptr;
  }
  AngeloUndoCapture *capture = MEM_new<AngeloUndoCapture>(__func__);
  if (r_pending) { *r_pending = capture; }
  capture->context = C;
  capture->typed_settings = typed_settings;
  capture->settings_file_saved = typed_settings && wm->file_saved;
  capture->main = bmain;
  capture->wm = wm;
  capture->window = CTX_wm_window(C);
  capture->stack = stack;
  capture->active = stack->step_active;
  if (Scene *scene = CTX_data_scene(C)) {
    capture->scene_uid = scene->id.session_uid;
    capture->artist_scene_uids.add(capture->scene_uid);
  }
  for (const wmWindowManager &owner : bmain->wm) {
    for (const wmWindow &window : owner.windows) {
      if (window.scene) {
        capture->artist_scene_uids.add(window.scene->id.session_uid);
      }
    }
  }
  capture->guard = BKE_undosys_capture_begin(bmain, stack);
  if (!capture->guard) {
    MEM_delete(capture);
    if (r_pending) { *r_pending = nullptr; }
    *r_error = "Could not protect the native commit owners";
    return nullptr;
  }
  wm->op_undo_depth++;
  if (synchronize && has_sculpt_state && !synchronize_grid_owners(*capture, r_error)) {
    BKE_undosys_capture_finalize(capture->guard, C);
    ED_angelo_undo_discard(capture);
    if (r_pending) { *r_pending = nullptr; }
    return nullptr;
  }

  /* An ordinary Object Mode commit still writes just its usual post snapshot. Any live Sculpt
   * state needs an exact boundary independent of the active history type or pruned strokes. */
  if (has_sculpt_state || typed_settings) {
    /* A settings commit always keeps its Before in history, so encode it against the active
     * MemFile like any Undo push: unchanged IDs share that step's chunks (the writer compares
     * chunk contents). A Sculpt-only boundary may be dropped below, so it stays independent. */
    MemFileUndoStep *reference = typed_settings ? reinterpret_cast<MemFileUndoStep *>(
                                                      BKE_undosys_stack_active_with_type(
                                                          stack, BKE_UNDOSYS_TYPE_MEMFILE)) :
                                                  nullptr;
    capture->before = capture_transaction_memfile(
        *capture, reference, false, r_error, &capture->before);
    capture->before_reference = capture->before ? reference : nullptr;
    if (!capture->before) {
      BKE_undosys_capture_finalize(capture->guard, C);
      ED_angelo_undo_discard(capture);
    if (r_pending) { *r_pending = nullptr; }
      return nullptr;
    }
    if (typed_settings) {
      /* Never use an older Undo step as a substitute for the fresh pre-commit state: a rollback
       * restores this Before, and Undo of the commit returns to it. It is hidden only when the
       * active MemFile step is the newest (no Redo branch) and holds the same document (every
       * byte but each snapshot's own bookkeeping and non-restored screen pointer,
       * angelo_undo_memfile_compare.hh), so landing there is landing on Before and one commit
       * takes one Undo. A change Main took without an Undo push (Save As rebasing relative paths,
       * a new file path) makes them differ: Before then stays visible and Undo stops on it
       * through Blender's normal in-place memfile decode (preserving editor state such as the 3D
       * cursor via blend_read_undo_preserve). */
      const bool hide_before =
          capture->active && capture->active->type == BKE_UNDOSYS_TYPE_MEMFILE &&
          !capture->active->next &&
          memfile_contents_equal(
              reinterpret_cast<MemFileUndoStep *>(capture->active)->data->memfile,
              capture->before->data->memfile,
              true);
      capture->before->step.skip = hide_before;
      STRNCPY(capture->before->step.name,
              hide_before ? capture->active->name :
                            CTX_N_(BLT_I18NCONTEXT_OPERATOR_DEFAULT, "Before Checked Program"));
    }
    else if (capture->active->type == BKE_UNDOSYS_TYPE_MEMFILE &&
        captured_states_equal(*reinterpret_cast<MemFileUndoStep *>(capture->active),
                              *capture->before))
    {
      /* Drop only the new redundant capture. Existing recorded history is never replaced. The
       * post snapshot will reference that still-owned active MemFile, not this detached copy. */
      detached_free(capture->before);
      capture->before = nullptr;
    }
    else {
      /* One visible Undo step per commit. The exact boundary stays in history but is hidden
       * whenever landing on the active step reproduces the state before this commit:
       * - a Sculpt step of any object: its decoder recognizes this adjacent restored baseline
       *   (ED_angelo_undo_has_restored_baseline) and never forces another window's object
       *   into Sculpt mode;
       * - a MemFile step holding an exact Angelo Sculpt snapshot (a restored checkpoint or an
       *   earlier commit): decoding it restores that exact runtime state;
       * - an ordinary MemFile step (a property edit in Sculpt, Dyntopo disable, an Object Mode
       *   operator in another window) that is the latest step, while no Dyntopo session is live
       *   and every sculpted Multires mesh has its grids in one graph: decoding it reproduces
       *   this state.
       * Otherwise an ordinary MemFile keeps the exact boundary as a visible step of its own:
       * one reached by Undo (it has Redo steps) does not decode to the live state Undo left,
       * decoding it leaves a live Dyntopo session (stock behaviour), and grids shown by several
       * graphs come back from their displacement data, not bit for bit. */
      const bool hide_before =
          capture->active->type == BKE_UNDOSYS_TYPE_SCULPT ||
          (capture->active->type == BKE_UNDOSYS_TYPE_MEMFILE &&
           (reinterpret_cast<MemFileUndoStep *>(capture->active)->angelo_sculpt_state ||
            (!capture->active->next && !has_dyntopo_session && !grids_in_several_graphs(*bmain))));
      capture->before->step.skip = hide_before;
      if (hide_before) {
        STRNCPY(capture->before->step.name, capture->active->name);
      }
      else {
        STRNCPY(capture->before->step.name, CTX_N_(BLT_I18NCONTEXT_OPERATOR_DEFAULT, "Before Checked Program"));
      }
    }
  }
  return capture;
}

AngeloUndoCapture *ED_angelo_undo_begin(bContext *C, const char **error, const bool synchronize)
{
  return undo_begin_impl(C, error, synchronize, nullptr);
}

AngeloUndoCapture *ED_angelo_undo_begin_settings(bContext *C, const char **error)
{
  return undo_begin_impl(C, error, false, nullptr, true);
}

bool ED_angelo_undo_restore_settings(bContext *C, AngeloUndoCapture *capture, const char **error)
{
  if (!capture || !capture->typed_settings || !capture->before || capture->operation_active ||
      !BKE_undosys_capture_validate(capture->guard) || CTX_data_main(C) != capture->main ||
      CTX_wm_manager(C) != capture->wm || CTX_wm_window(C) != capture->window)
  {
    *error = "The settings commit Undo restore point is unavailable";
    return false;
  }
  capture->finished = true;
  BLO_memfile_clear_future(&capture->before->data->memfile);
  capture->before->step.use_old_bmain_data = false;
  /* The Undo decoder uses the next step's flag for an Undo. Force Before's bytes even
   * for an implicit setter write Blender did not tag as a changed ID. */
  MemFileUndoStep barrier{};
  barrier.step.type = BKE_UNDOSYS_TYPE_MEMFILE;
  barrier.step.use_old_bmain_data = false;
  bool history_owns_before = false;
  const bool restored = BKE_undosys_capture_restore_before(
      capture->guard, C, &capture->before->step, &barrier.step, &history_owns_before, nullptr);
  if (history_owns_before) {
    capture->before = nullptr;
  }
  wmWindowManager *wm = CTX_wm_manager(C);
  if (wm && wm == capture->wm && wm->op_undo_depth > 0) {
    --wm->op_undo_depth;
    capture->settings_depth_released = true;
  }
  if (!restored) {
    *error = "The settings commit Undo restore did not complete";
    return false;
  }
  /* The detached Before is independent of the old active history. Do not carry
   * IDs across the next history traversal based on relative chunk comparisons. */
  Main *restored_main = CTX_data_main(C);
  ID *id;
  FOREACH_MAIN_ID_BEGIN (restored_main, id) {
    restored_main->angelo_memfile_undo_reread_session_uids.add(id->session_uid);
  }
  FOREACH_MAIN_ID_END;
  restored_main->use_memfile_full_barrier = true;
  if (wm) {
    wm->file_saved = capture->settings_file_saved;
    for (Scene &scene : restored_main->scenes) {
      WM_windows_scene_data_sync(&wm->windows, &scene);
    }
  }
  return true;
}

void ED_angelo_undo_discard(AngeloUndoCapture *capture)
{
  if (!capture) {
    return;
  }
  BLI_assert(!capture->operation_active);
  if (capture->operation_active) {
    return; /* A bridge-held reference keeps the owner alive until its private operation ends. */
  }
  if (capture->before && capture->before_reference) {
    /* The reference's future flags describe this Before, which never reaches history. */
    for (UndoStep &step : capture->stack->steps) {
      if (&step == &capture->before_reference->step) {
        BLO_memfile_clear_future(&capture->before_reference->data->memfile);
        break;
      }
    }
  }
  capture->before_reference = nullptr;
  detached_free(capture->before);
  capture->before = nullptr;
  detached_free(capture->pending_after);
  capture->pending_after = nullptr;
  if (!capture->asset_undo_depth_released && !capture->settings_depth_released &&
      BKE_undosys_restore_protects_main(capture->main) &&
      CTX_data_main(capture->context) == capture->main &&
      CTX_wm_manager(capture->context) == capture->wm)
  {
    BLI_assert(capture->wm->op_undo_depth > 0);
    if (capture->wm->op_undo_depth > 0) {
      capture->wm->op_undo_depth--;
    }
  }
  BKE_undosys_capture_end(capture->guard);
  ed::undo::asset::asset_noundo_delta_free(capture->asset_noundo);
  MEM_delete(capture);
}

static void stock_asset_recovery_required(bContext *C, AngeloUndoCapture &capture, const char *error)
{
  capture.asset_result.state = AngeloAssetTransactionState::RecoveryRequired;
  capture.asset_result.publication_known = capture.asset_history_published || !capture.asset_publication_attempted;
  capture.asset_result.published = capture.asset_history_published;
  capture.asset_result.error = error;
  capture.asset_result.recoverable = !capture.asset_publication_attempted &&
      !capture.asset_restore_dispatched && capture.before && BKE_undosys_capture_validate(capture.guard);
  if (Main *main = C ? CTX_data_main(C) : G_MAIN) {
    main->is_undo_recovery_required = true;
    wmWindowManager *wm = C ? CTX_wm_manager(C) : nullptr;
    if (wm && wm->runtime && wm->runtime->undo_stack == capture.stack) {
      capture.stack->recovery_required = true;
    }
  }
}

AngeloUndoCapture *ED_angelo_undo_stock_asset_begin(
    bContext *C,
    const std::shared_ptr<const BLOAssetSourcePaths> &source_paths,
    const char **error,
    AngeloUndoCapture **pending_owner,
    const char *one_file_operator,
    const char *label)
{
  if (!C || CTX_data_mode_enum(C) != CTX_MODE_OBJECT) {
    *error = "Leave editing or sculpt mode before importing an asset"; return nullptr;
  }
  /* Angelo: an import that may have to roll back (a Main replacement) is admitted by the document
   * gate before it changes anything, not refused at its rollback (BKE_angelo_document_replacement.hh). */
  if (const char *refusal = bke::document_replacement_refusal()) {
    *error = refusal; return nullptr;
  }
  AngeloUndoCapture *local = nullptr;
  AngeloUndoCapture **slot = pending_owner ? pending_owner : &local;
  *slot = nullptr;
  AngeloUndoCapture *capture = nullptr;
  try {
    if (!undo_begin_impl(C, error, false, slot)) { return nullptr; }
    capture = *slot;
    capture->stock_asset = true;
    capture->one_file = one_file_operator != nullptr;
    if (label) {
      STRNCPY(capture->asset_label, label);
    }
    capture->asset_scene = CTX_data_scene(C);
    capture->asset_view_layer = CTX_data_view_layer(C);
    if (capture->asset_view_layer) {
      capture->asset_view_layer_lifetime = capture->asset_view_layer->runtime->lifetime;
    }
    capture->asset_noundo = ed::undo::asset::asset_noundo_delta_prepare(*capture->main, error);
    if (!capture->asset_noundo) { ED_angelo_undo_discard(capture); *slot = nullptr; return nullptr; }
    if (!capture->before) {
      capture_transaction_memfile(*capture, nullptr, false, error, &capture->before);
    }
    if (!capture->before) { ED_angelo_undo_discard(capture); *slot = nullptr; return nullptr; }
    capture->before->step.skip = false;
    capture->before->angelo_asset_noundo_delta =
        ed::undo::asset::asset_noundo_delta_retain(capture->asset_noundo);
    capture->before->angelo_asset_noundo_side = ed::undo::asset::AssetNoUndoSide::Before;
    capture->before->step.use_old_bmain_data = false;
    STRNCPY(capture->before->step.name,
            CTX_N_(BLT_I18NCONTEXT_OPERATOR_DEFAULT, "Before Asset Import"));
    BKE_undosys_capture_stock_import_enable(
        capture->guard, C, capture->wm, capture->window, capture->wm->op_undo_depth, source_paths,
        one_file_operator);
    capture->asset_result.recoverable = true;
    return capture;
  }
  catch (...) {
    /* Before the importer, every completed native allocation is still privately owned here. */
    if (*slot) {
      try { ED_angelo_undo_discard(*slot); *slot = nullptr; }
      catch (...) {
        *error = "Native asset preparation cleanup is uncertain; its owner remains retained";
        return nullptr;
      }
    }
    *error = "Could not prepare the fresh native asset Undo boundary";
    return nullptr;
  }
}

AngeloAssetTransactionResult ED_angelo_undo_stock_asset_status(const AngeloUndoCapture *capture)
{
  if (!capture || !capture->stock_asset) {
    AngeloAssetTransactionResult result;
    result.state = AngeloAssetTransactionState::RecoveryRequired;
    result.publication_known = false; result.error = "Unknown native asset scope";
    return result;
  }
  return capture->asset_result;
}

#ifdef WITH_GTESTS
static OneFileRollbackTestFault next_one_file_rollback_fault = OneFileRollbackTestFault::None;

void ED_angelo_undo_test_fail_next_one_file_rollback(const OneFileRollbackTestFault fault)
{
  next_one_file_rollback_fault = fault;
}
#endif

AngeloAssetTransactionResult ED_angelo_undo_stock_asset_recover(bContext *C, AngeloUndoCapture *capture)
{
  if (!capture || !capture->stock_asset) { return ED_angelo_undo_stock_asset_status(capture); }
  if (ELEM(capture->asset_result.state, AngeloAssetTransactionState::Restored,
           AngeloAssetTransactionState::Committed)) { return capture->asset_result; }
  /* Angelo: the rollback replaces Main. Refused by the document gate (code that resumes in the
   * document runs), nothing is touched and the transaction stays pending, so the rollback can be
   * settled once that code returns (the import was admitted at its start). */
  if (const char *refusal = bke::document_replacement_refusal()) {
    AngeloAssetTransactionResult pending = capture->asset_result;
    pending.state = AngeloAssetTransactionState::Active;
    pending.recoverable = true;
    pending.error = refusal;
    return pending;
  }
  BKE_undosys_capture_stock_import_disable(capture->guard);
  if (!C || CTX_data_main(C) != capture->main || CTX_wm_manager(C) != capture->wm ||
      capture->asset_publication_attempted || capture->asset_restore_dispatched ||
      !capture->before || !BKE_undosys_capture_validate(capture->guard)) {
    stock_asset_recovery_required(C, *capture, "Native restore is unavailable in this context");
    return capture->asset_result;
  }
  /* No failed-import comparator exists: force Before's encoded IDs, retaining stock image-cache carry. */
  BLO_memfile_clear_future(&capture->before->data->memfile);
  capture->before->step.use_old_bmain_data = false;
  bool history_owns_before = false;
  /* A read barrier, not an encoded failed After. The stock UNDO decoder reads its *next*
   * step's reuse flag; setting Before's flag alone would not force its recorded bytes. */
  MemFileUndoStep read_barrier{};
  read_barrier.step.type = BKE_UNDOSYS_TYPE_MEMFILE;
  read_barrier.step.use_old_bmain_data = false;
  bool restored = false;
  void (*test_fail_after_editor_delivery)(bContext *) = nullptr;
#ifdef WITH_GTESTS
  const auto fault = capture->one_file ?
                         std::exchange(next_one_file_rollback_fault, OneFileRollbackTestFault::None) :
                         OneFileRollbackTestFault::None;
  if (fault != OneFileRollbackTestFault::None) {
    test_set_one_file_rollback_decode(&capture->before->step, fault);
  }
  BLI_SCOPED_DEFER([fault]() {
    if (fault != OneFileRollbackTestFault::None) {
      test_set_one_file_rollback_decode(nullptr, OneFileRollbackTestFault::None);
    }
  });
  if (fault == OneFileRollbackTestFault::EditorDelivery) {
    test_fail_after_editor_delivery = test_queue_one_file_rollback_preview;
  }
#endif
  try {
    restored = BKE_undosys_capture_restore_before(capture->guard,
                                                  C,
                                                  &capture->before->step,
                                                  &read_barrier.step,
                                                  &history_owns_before,
                                                  test_fail_after_editor_delivery);
  }
  catch (...) {
    if (history_owns_before) { capture->before = nullptr; }
    capture->asset_restore_dispatched = true;
    stock_asset_recovery_required(C, *capture, "Native asset restore threw; recovery is required");
    return capture->asset_result;
  }
  capture->asset_restore_dispatched = history_owns_before || restored;
  if (history_owns_before) { capture->before = nullptr; }
  wmWindowManager *wm = CTX_wm_manager(C);
  if (wm && wm == capture->wm && wm->op_undo_depth > 0) {
    --wm->op_undo_depth; capture->asset_undo_depth_released = true;
  }
  capture->finished = true;
  if (!restored) {
    stock_asset_recovery_required(C, *capture, "Native asset restore did not complete; recovery is required");
    return capture->asset_result;
  }
  capture->asset_result = {};
  capture->asset_result.state = AngeloAssetTransactionState::Restored;
  capture->asset_result.restored = true;
  return capture->asset_result;
}

AngeloAssetTransactionResult ED_angelo_undo_stock_asset_finish(bContext *C, AngeloUndoCapture *capture,
                                                              const bool keep)
{
  if (!capture || !capture->stock_asset) { return ED_angelo_undo_stock_asset_status(capture); }
  if (capture->asset_result.state != AngeloAssetTransactionState::Active) { return capture->asset_result; }
  if (!keep) { return ED_angelo_undo_stock_asset_recover(C, capture); }
  BKE_undosys_capture_stock_import_disable(capture->guard);
  const char *error = nullptr;
  try {
    bool context_matches = false;
    if (C && CTX_data_main(C) == capture->main && CTX_data_scene(C) == capture->asset_scene &&
        CTX_data_view_layer(C) == capture->asset_view_layer) {
      for (const Scene &scene : capture->main->scenes) {
        if (&scene != capture->asset_scene || scene.id.session_uid != capture->scene_uid) { continue; }
        for (const ViewLayer &layer : scene.view_layers) {
          if (&layer == capture->asset_view_layer &&
              (!capture->one_file || layer.runtime->lifetime == capture->asset_view_layer_lifetime))
          {
            context_matches = true;
            break;
          }
        }
        break;
      }
    }
    if (!context_matches) { return ED_angelo_undo_stock_asset_recover(C, capture); }
    if (!ed::undo::asset::asset_noundo_delta_capture_after(
            *capture->asset_noundo, *capture->main, &error)) {
      return ED_angelo_undo_stock_asset_recover(C, capture);
    }
    const bool published = ED_angelo_undo_finish_prepare(C, capture, true, false, &error);
    if (!published) {
      if (!capture->asset_publication_attempted) {
        return ED_angelo_undo_stock_asset_recover(C, capture);
      }
      stock_asset_recovery_required(C, *capture, error ? error : "Native asset publication failed");
      return capture->asset_result;
    }
    if (error) {
      stock_asset_recovery_required(C, *capture, error);
      return capture->asset_result;
    }
    capture->asset_result = {};
    capture->asset_result.state = AngeloAssetTransactionState::Committed;
    capture->asset_result.published = true; capture->asset_result.error = error;
    return capture->asset_result;
  }
  catch (...) {
    stock_asset_recovery_required(C, *capture, "Native publication is uncertain; recovery is required");
    return capture->asset_result;
  }
}

bool ED_angelo_undo_stock_asset_close(AngeloUndoCapture *&capture)
{
  if (!capture || !capture->stock_asset ||
      !ELEM(capture->asset_result.state, AngeloAssetTransactionState::Committed,
            AngeloAssetTransactionState::Restored) || capture->operation_active) { return false; }
  ED_angelo_undo_discard(capture); capture = nullptr; return true;
}

UndoCaptureScope *ED_angelo_undo_one_file_checkpoint_guard(bContext *C, AngeloUndoCapture *capture)
{
  if (!capture || !capture->one_file || capture->operation_active ||
      capture->asset_result.state != AngeloAssetTransactionState::RecoveryRequired ||
      capture->asset_result.recoverable || !C || CTX_wm_manager(C) != capture->wm ||
      !BKE_undosys_capture_one_file_checkpoint_matches(capture->guard, CTX_data_main(C))) {
    return nullptr;
  }
  return capture->guard;
}

#ifdef WITH_GTESTS
static bool fail_next_one_file_after = false;
static std::optional<bool> fail_next_one_file_publication;

void ED_angelo_undo_test_fail_next_one_file_after()
{
  fail_next_one_file_after = true;
}

void ED_angelo_undo_test_fail_next_one_file_publication(const bool after_publication)
{
  fail_next_one_file_publication = after_publication;
}
#endif

bool ED_angelo_undo_finish_prepare(bContext *C,
                                   AngeloUndoCapture *capture,
                                   const bool keep,
                                   const bool synchronize,
                                   const char **r_error)
{
  if (!ED_angelo_undo_scope_validate(C, capture, nullptr, nullptr, r_error) ||
      capture->operation_active)
  {
    if (!*r_error) {
      *r_error = "A native commit capability is still active";
    }
    return false;
  }
  capture->finished = true; /* No further data capabilities after the finish boundary. */
  if (!keep) {
    if (!BKE_undosys_capture_finalize(capture->guard, C)) {
      *r_error = "Native commit cleanup could not deliver final editor updates";
    }
    return false;
  }
  if (synchronize && !synchronize_grid_owners(*capture, r_error)) {
    if (!capture->stock_asset && !capture->typed_settings) { BKE_undosys_capture_finalize(capture->guard, C); }
    return false;
  }
  Main *bmain = capture->main;
  eRNAOverrideMatchResult override_flags = RNA_OVERRIDE_MATCH_RESULT_INIT;
  BKE_lib_override_library_main_operations_create(
      bmain, false, reinterpret_cast<int *>(&override_flags));
  auto *previous = reinterpret_cast<MemFileUndoStep *>(
      BKE_undosys_stack_active_with_type(capture->stack, BKE_UNDOSYS_TYPE_MEMFILE));
  bool fail_encode = false;
#ifdef WITH_GTESTS
  if (capture->one_file && fail_next_one_file_after) {
    fail_encode = true;
    fail_next_one_file_after = false;
  }
#endif
  MemFileUndoStep *after = capture_transaction_memfile(
      *capture,
      capture->before ? capture->before : previous,
      true,
      r_error,
      capture->stock_asset ? &capture->pending_after : nullptr, fail_encode);
  if (!after) {
    if (!capture->stock_asset && !capture->typed_settings) { BKE_undosys_capture_finalize(capture->guard, C); }
    return false;
  }
  if (capture->before && previous && capture->before_reference != previous) {
    /* An independent baseline shares no serialized chunks with the older memfile. A Before
     * encoded against `previous` set its future flags, which still describe that Before. */
    BLO_memfile_clear_future(&previous->data->memfile);
  }
  if (capture->stock_asset) {
    after->angelo_asset_noundo_delta =
        ed::undo::asset::asset_noundo_delta_retain(capture->asset_noundo);
    after->angelo_asset_noundo_side = ed::undo::asset::AssetNoUndoSide::After;
    after->step.use_old_bmain_data = false;
    STRNCPY(after->step.name, CTX_N_(BLT_I18NCONTEXT_OPERATOR_DEFAULT, "Import Asset"));
    if (capture->asset_label[0]) {
      STRNCPY(after->step.name, capture->asset_label);
    }
  }
  if (capture->stock_asset) { capture->asset_publication_attempted = true; }
  UndoStep *const imported_from = capture->one_file ? &capture->before->step : nullptr;
  bool refuse_publication = false, refuse_delivery = false;
#ifdef WITH_GTESTS
  if (capture->one_file && fail_next_one_file_publication) {
    refuse_publication = !*fail_next_one_file_publication;
    refuse_delivery = *fail_next_one_file_publication;
    fail_next_one_file_publication.reset();
  }
#endif
  if (refuse_publication || !BKE_undosys_capture_publish(
          capture->guard, capture->before ? &capture->before->step : nullptr, &after->step))
  {
    if (capture->stock_asset) { capture->pending_after = nullptr; }
    detached_free(after);
    *r_error = "The protected native Undo publication was refused";
    if (!capture->stock_asset && !capture->typed_settings) { BKE_undosys_capture_finalize(capture->guard, C); }
    return false;
  }
  if (capture->stock_asset) { capture->asset_history_published = true; }
  capture->before = nullptr; /* Stack owns both snapshots now. */
  capture->pending_after = nullptr;
  bmain->is_memfile_undo_written = true;
  BKE_main_memfile_undo_synced(bmain);
  bmain->use_memfile_full_barrier = false;
  WM_file_tag_modified();
  if (override_flags & RNA_OVERRIDE_MATCH_RESULT_CREATED) {
    WM_main_add_notifier(NC_WM | ND_LIB_OVERRIDE_CHANGED, nullptr);
  }
  if (!BKE_undosys_capture_finalize(capture->guard, C, refuse_delivery)) {
    *r_error = "Native Undo was published, but final editor delivery could not be completed";
  }
  else if (imported_from &&
           (capture->stack->step_active != &after->step ||
            capture->stack->step_active_memfile != &after->step ||
            after->step.prev != imported_from || imported_from->skip))
  {
    *r_error = "Native Undo could not confirm the import and its live predecessor";
  }
  return true;
}

bool ED_angelo_undo_finish(bContext *C,
                           AngeloUndoCapture *capture,
                           const bool keep,
                           const char **r_error)
{
  if (capture && capture->operation_active) {
    *r_error = "A native commit capability is still active";
    return false;
  }
  const bool published = ED_angelo_undo_finish_prepare(C, capture, keep, false, r_error);
  ED_angelo_undo_discard(capture);
  return published;
}

bool ED_angelo_undo_has_restored_baseline(bContext *C, const UndoStep &sculpt_step)
{
  wmWindowManager *wm = CTX_wm_manager(C);
  UndoStack *stack = wm ? wm->runtime->undo_stack : nullptr;
  const UndoStep *baseline = sculpt_step.next;
  if (!stack || BKE_undosys_recovery_required(stack, CTX_data_main(C)) ||
      sculpt_step.type != BKE_UNDOSYS_TYPE_SCULPT || !sculpt_step.is_applied || !baseline ||
      !baseline->skip || baseline->type != BKE_UNDOSYS_TYPE_MEMFILE ||
      stack->step_active != baseline || stack->step_active_memfile != baseline)
  {
    return false;
  }
  return reinterpret_cast<const MemFileUndoStep *>(baseline)->angelo_sculpt_state != nullptr;
}

#ifdef WITH_GTESTS
MemFileUndoStep *test_capture_memfile(Main *bmain, const wmWindow *window, const char **r_error)
{
  return capture_memfile(bmain, window, nullptr, false, r_error);
}

MemFileUndoStep *test_capture_transaction_memfile(Main *bmain,
                                                 wmWindowManager *wm,
                                                 wmWindow *began_in,
                                                 MemFileUndoStep *previous,
                                                 const char **r_error)
{
  AngeloUndoCapture capture;
  capture.main = bmain;
  capture.wm = wm;
  capture.window = began_in;
  return capture_transaction_memfile(capture, previous, previous != nullptr, r_error);
}

void test_free_capture(MemFileUndoStep *step)
{
  detached_free(step);
}

namespace ed::sculpt_paint::undo {
std::shared_ptr<MainUndoTestFault> main_undo_test_fault_arm_index(bContext *C,
                                                                  const int step_index,
                                                                  const unsigned int object_index,
                                                                  const char **r_error,
                                                                  const int grid_owner_index)
{
  UndoStack *stack = ED_undo_stack_get();
  UndoStep *step = stack ? static_cast<UndoStep *>(BLI_findlink(&stack->steps, step_index)) :
                           nullptr;
  if (!step || step->type != BKE_UNDOSYS_TYPE_MEMFILE) {
    *r_error = "The fixture target is not a live MemFile boundary";
    return {};
  }
  MainUndoState *state = reinterpret_cast<MemFileUndoStep *>(step)->angelo_sculpt_state;
  if (!state) {
    *r_error = "The fixture target has no Sculpt runtime snapshot";
    return {};
  }
  return main_undo_state_test_fault_arm(
      *state, CTX_data_main(C), stack, object_index, r_error, grid_owner_index);
}
}  // namespace ed::sculpt_paint::undo
#endif

}  // namespace blender
