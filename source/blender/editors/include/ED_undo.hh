/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup editors
 */

#pragma once

#include "BLI_sys_types.hh"
#include "BLI_vector.hh"

#include <memory>
#include <optional>

struct CLG_LogRef;
namespace blender {

struct Base;
struct ID;
struct Main;
struct MemFile;
struct PointerRNA;
struct PropertyRNA;
struct Object;
struct Scene;
struct UndoStep;
struct UndoStack;
struct ViewLayer;
struct bContext;
struct wmOperator;
struct wmOperatorType;
struct wmWindowManager;
enum class UndoEncodeHints : int;
struct AngeloUndoCapture;
struct CheckpointCaptureOwner;
class BLOAssetSourcePaths;

/** A main-thread, synchronous native commit scope. Failure leaves the Undo stack untouched. */
AngeloUndoCapture *ED_angelo_undo_begin(bContext *C, const char **r_error, bool synchronize = false);
/** A fresh, detached Object Mode Before for checked settings replay. */
AngeloUndoCapture *ED_angelo_undo_begin_settings(bContext *C, const char **r_error);
/** Restore that Before after staged cleanup. A successful restore preserves the old history. */
bool ED_angelo_undo_restore_settings(bContext *C, AngeloUndoCapture *capture, const char **r_error);
/** Consume a scope; publish the Undo step only when `keep` is true and encoding succeeded. */
bool ED_angelo_undo_finish(bContext *C,
                           AngeloUndoCapture *capture,
                           bool keep,
                           const char **r_error);
/** Publish/finalize but retain protected ownership for the synchronous terminal readback. */
bool ED_angelo_undo_finish_prepare(bContext *C,
                                   AngeloUndoCapture *capture,
                                   bool keep,
                                   bool synchronize,
                                   const char **r_error);
bool ED_angelo_undo_scope_validate(bContext *C, const AngeloUndoCapture *capture,
                                    Main **r_main, UndoStack **r_stack, const char **r_error);
bool ED_angelo_undo_scope_operation_begin(bContext *C, AngeloUndoCapture *capture,
                                           Main **r_main, UndoStack **r_stack, const char **r_error);
void ED_angelo_undo_scope_operation_end(AngeloUndoCapture *capture);
bool ED_angelo_undo_scope_operation_active(const AngeloUndoCapture *capture);
bool ED_angelo_undo_scope_id_is_protected(const AngeloUndoCapture *capture, const ID *id);
/** Free an abandoned scope, including its unpublished snapshot and nested-push guard. */
void ED_angelo_undo_discard(AngeloUndoCapture *capture);
/** Focused stock import transaction; no strict serializer/allocation-graph capability. */
enum class AngeloAssetTransactionState { Active, Committed, Restored, RecoveryRequired, Abandoned };
struct AngeloAssetTransactionResult {
  AngeloAssetTransactionState state = AngeloAssetTransactionState::Active;
  bool publication_known = true;
  bool published = false;
  bool restored = false;
  bool closed = false;
  bool recoverable = false;
  const char *error = nullptr;
};
AngeloUndoCapture *ED_angelo_undo_stock_asset_begin(
    bContext *,
    const std::shared_ptr<const BLOAssetSourcePaths> &source_paths,
    const char **error,
    AngeloUndoCapture **pending_owner = nullptr,
    const char *one_file_operator = nullptr,
    const char *label = nullptr);
#ifdef WITH_GTESTS
enum class OneFileRollbackTestFault { None, BeforeMain, AfterMain, Throw, EditorDelivery };
void ED_angelo_undo_test_fail_next_one_file_after();
void ED_angelo_undo_test_fail_next_one_file_rollback(OneFileRollbackTestFault fault);
unsigned int ED_angelo_undo_test_one_file_rollback_preview_cancellations();
void ED_angelo_undo_test_fail_next_one_file_publication(bool after_publication);
#endif
AngeloAssetTransactionResult ED_angelo_undo_stock_asset_finish(bContext *, AngeloUndoCapture *, bool keep);
AngeloAssetTransactionResult ED_angelo_undo_stock_asset_recover(bContext *, AngeloUndoCapture *);
AngeloAssetTransactionResult ED_angelo_undo_stock_asset_status(const AngeloUndoCapture *);
bool ED_angelo_undo_stock_asset_close(AngeloUndoCapture *&);
struct UndoCaptureScope;
UndoCaptureScope *ED_angelo_undo_one_file_checkpoint_guard(bContext *, AngeloUndoCapture *);

/** The exact loaded baseline makes this final Sculpt decode a no-op, even in another window. */
bool ED_angelo_undo_has_restored_baseline(bContext *C, const UndoStep &sculpt_step);

/** Private cold Restore initial boundary. Requires the exact rebased checkpoint owner and
 * an already-associated WM stack. Captures complete Main + per-owner Sculpt state without
 * flushing geometry or ending protection. No history change on encoding/admission failure. */
bool ED_angelo_undo_checkpoint_initial(bContext *C,
                                      CheckpointCaptureOwner *owner,
                                      const char **r_error);

/* ed_undo.cc */

/**
 * Run from the main event loop, basic checks that undo is left in a correct state.
 */
bool ED_undo_is_state_valid(bContext *C);
void ED_undo_group_begin(bContext *C);
void ED_undo_group_end(bContext *C);
void ED_undo_push(bContext *C, const char *str, UndoEncodeHints hints = UndoEncodeHints(0));
void ED_undo_push_op(bContext *C, wmOperator *op);
void ED_undo_grouped_push(bContext *C,
                          const char *str,
                          UndoEncodeHints hints = UndoEncodeHints(0));
void ED_undo_grouped_push_op(bContext *C, wmOperator *op);
/** Return false if restoration failed; callers must not repeat the operator in that case. */
bool ED_undo_pop_op(bContext *C, wmOperator *op);
void ED_undo_pop(bContext *C);
void ED_undo_redo(bContext *C);
void ED_OT_undo(wmOperatorType *ot);
void ED_OT_undo_push(wmOperatorType *ot);
void ED_OT_redo(wmOperatorType *ot);
void ED_OT_undo_redo(wmOperatorType *ot);
void ED_OT_undo_history(wmOperatorType *ot);

/**
 * UI callbacks should call this rather than calling WM_operator_repeat() themselves.
 *
 * \return true when repeat succeeded.
 */
bool ED_undo_operator_repeat(bContext *C, wmOperator *op);
/**
 * Convenience since UI callbacks use this mostly.
 */
void ED_undo_operator_repeat_cb(bContext *C, void *arg_op, void *arg_unused);
void ED_undo_operator_repeat_cb_evt(bContext *C, void *arg_op, int arg_unused);

/**
 * Name optionally, function used to check for operator redo panel.
 */
bool ED_undo_is_valid(const bContext *C, const char *undoname);
/**
 * Returns true if there are redo steps available.
 */
bool ED_undo_has_redo_step(const bContext *C);

bool ED_undo_is_memfile_compatible(const bContext *C);

/* Unfortunate workaround for limits mixing undo systems. */

/**
 * When a property of an ID changes, return the hints to use for the undo push,
 * or no value when the change shouldn't push an undo step.
 *
 * This is to avoid changes to a property making undo pushes
 * which are ignored by the undo-system.
 * For example, changing a brush property isn't stored by sculpt-mode undo steps.
 * Where the undo system can co-exist with global undo, the change is redirected into a
 * `memfile` step instead of being skipped, see: #UndoEncodeHints::PreMemFileChanges.
 * This workaround is needed until the limitation is removed, see: #61948.
 */
std::optional<UndoEncodeHints> ED_undo_is_legacy_compatible_for_property(bContext *C,
                                                                         ID *id,
                                                                         const PointerRNA &ptr,
                                                                         const PropertyRNA &prop);

/**
 * This function addresses the problem of restoring undo steps when multiple windows are used.
 * Since undo steps don't track the full context that created them it's possible an edit-mode
 * undo step will attempt to restore edit-mode into a different window, scene or view-layer.
 *
 * Values `scene_p` & `view_layer_p` (typically initialized from the context)
 * are updated from the visible windows using `scene_ref` as a reference.
 * If the no window can be found, the values are left as-is.
 *
 * Since users may close windows before undoing, it's expected the window may be unavailable.
 * When this happens the edit-mode objects wont be restored into edit-mode by
 * #ED_undo_object_editmode_restore_helper which is acceptable since objects
 * which aren't visible in any window don't need to enter edit-mode.
 */
void ED_undo_object_editmode_validate_scene_from_windows(wmWindowManager *wm,
                                                         const Scene *scene_ref,
                                                         Scene **scene_p,
                                                         ViewLayer **view_layer_p);

/**
 * Load all our objects from `object_array` into edit-mode, clear everything else.
 */
void ED_undo_object_editmode_restore_helper(Scene *scene,
                                            ViewLayer *view_layer,
                                            Object **object_array,
                                            uint object_array_len,
                                            uint object_array_stride);

Vector<Object *> ED_undo_editmode_objects_from_view_layer(const Main &bmain,
                                                          const Scene *scene,
                                                          ViewLayer *view_layer);
Vector<Base *> ED_undo_editmode_bases_from_view_layer(const Main &bmain,
                                                      const Scene *scene,
                                                      ViewLayer *view_layer);

/**
 * Ideally we won't access the stack directly,
 * this is needed for modes which handle undo themselves (bypassing #ED_undo_push).
 *
 * Using global isn't great, this just avoids doing inline,
 * causing `BKE_global.hh` & `BKE_main.hh` includes.
 */
UndoStack *ED_undo_stack_get();

/* Helpers. */

void ED_undo_object_set_active_or_warn(const Main &bmain,
                                       Scene *scene,
                                       ViewLayer *view_layer,
                                       Object *ob,
                                       const char *info,
                                       CLG_LogRef *log);

/* `undo_system_types.cc` */

void ED_undosys_type_init();
void ED_undosys_type_free();

/* `memfile_undo.cc` */

bool ED_undosys_autosave_compatible(UndoStack *ustack);

/**
 * If the last undo step is a memfile one, find the first #MemFileChunk matching given ID
 * (using its session UUID), and tag it as "changed in the future".
 *
 * Since non-memfile undo-steps cannot automatically set this flag in the previous step as done
 * with memfile ones, this has to be called manually by relevant undo code.
 *
 * \note Only current known case for this is undoing a switch from Object to Sculpt mode (see
 * #82388).
 *
 * \note Calling this ID by ID is not optimal, as it will loop over all #MemFile.chunks until it
 * finds the expected one. If this becomes an issue we'll have to add a mapping from session UUID
 * to first #MemFileChunk in #MemFile itself
 * (currently we only do that in #MemFileWriteData when writing a new step).
 */
void ED_undosys_stack_memfile_id_changed_tag(UndoStack *ustack, ID *id);
/**
 * Get the total memory usage of all undo steps in the current undo stack.
 *
 * This function iterates through all undo steps and calculates their memory consumption.
 * For sculpt undo steps, it uses the specialized sculpt memory calculation function.
 * For other undo step types, it uses the generic `data_size` field.
 *
 * \return Total memory usage in bytes, or 0 if no undo stack is available.
 */
size_t ED_undosys_total_memory_calc(UndoStack *ustack);

}  // namespace blender
