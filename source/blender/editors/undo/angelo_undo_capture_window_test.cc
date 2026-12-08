/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* Angelo: every snapshot Angelo's own Undo captures (``capture_memfile`` in angelo_undo.cc: an
 * import's before and after, the stock-asset path's, the program commit's) records the scene of the
 * window it was made in, with a second window holding the OS focus. The window is a required
 * argument of the capture, so no capture site can leave it out (review 9 of 8c77be0322c); this pins
 * that the capture writes it: a real snapshot is captured and the scene its FileGlobal records is
 * read back. A transaction's snapshots (its Before and its published After, the stock-asset path's
 * and the program commit's) take the window the transaction began in from the transaction itself,
 * through one helper (``capture_transaction_memfile``), so no call site picks it (review 10 of
 * 21b0c4ee01b: a stock-asset Before given none recorded the focused window's scene);
 * test_native_angelo_undo_capture_sites.py checks every capture call goes through it. */

#include <memory>
#include <string>
#include <variant>

#include "testing/testing.h"

#include "BKE_context.hh"
#include "BKE_global.hh"
#include "BKE_lib_id.hh"
#include "BKE_object.hh"
#include "BKE_main.hh"
#include "BKE_scene.hh"
#include "BKE_wm_runtime.hh"
#include "BKE_undo_system.hh"
#include "BKE_workspace.hh"

#include "BLI_filereader.hh"
#include "BLI_memory_utils.hh"
#include "BLI_listbase.hh"
#include "BLI_string.hh"

#include "DNA_fileglobal_types.h"
#include "DNA_object_types.h"
#include "DNA_userdef_types.h"
#include "DNA_scene_types.h"
#include "DNA_screen_types.h"
#include "DNA_windowmanager_types.h"
#include "DNA_workspace_types.h"

#include "MEM_guardedalloc.h"

#include "ED_undo.hh"

#include "BLO_asset_source_paths.hh"
#include "BLO_core_bhead.hh"
#include "BLO_core_blend_header.hh"
#include "BLO_undofile.hh"

#include "../../blenloader/tests/blendfile_loading_base_test.h"
#include "../../windowmanager/wm_window.hh"

#include "angelo_undo_test_memfile.hh"
#include "undo_intern.hh"

namespace blender::ed::undo::tests {

/* A non-memfile undo type standing in for Edit Mode's: it references IDs (so the push writes the
 * implicit memfile before it) and asks for a memfile after it, as Edit Mode's encoders do. */
static bool stand_in_encode(bContext * /*C*/, Main * /*bmain*/, UndoStep *us)
{
  us->use_memfile_step = true;
  return true;
}
static void stand_in_decode(
    bContext * /*C*/, Main * /*bmain*/, UndoStep * /*us*/, eUndoStepDir /*dir*/, bool /*is_final*/)
{
}
static void stand_in_free(UndoStep * /*us*/) {}
static void stand_in_foreach_ID_ref(UndoStep * /*us*/,
                                    UndoTypeForEachIDRefFn /*fn*/,
                                    void * /*user_data*/)
{
}
static void stand_in_type(UndoType *ut)
{
  ut->identifier = "ANGELO_TEST_EDIT_STAND_IN";
  ut->step_encode = stand_in_encode;
  ut->step_decode = stand_in_decode;
  ut->step_free = stand_in_free;
  ut->step_foreach_ID_ref = stand_in_foreach_ID_ref;
  ut->flags = 0;
  ut->step_size = sizeof(UndoStep);
}

/* DNA, the ID types and the writer set up as for a file load. */
class AngeloCaptureWindowTest : public BlendfileLoadingBaseTest {
 protected:
  Main *main_ = nullptr;
  Scene *chat_scene_ = nullptr, *other_scene_ = nullptr;
  wmWindow *chat_ = nullptr, *other_ = nullptr;
  wmWindowManager *wm_ = nullptr;

  void SetUp() override
  {
    ED_undosys_type_init();   /* A captured step frees through its type (the memfile one). */
    main_ = BKE_main_new();
    chat_scene_ = BKE_scene_add(main_, "Chat scene");
    other_scene_ = BKE_scene_add(main_, "Other scene");
    WorkSpace *workspace = BKE_workspace_add(main_, "Workspace");
    bScreen *screen = BKE_id_new<bScreen>(main_, "Screen");
    BKE_workspace_layout_add(main_, *workspace, *screen, "Layout");
    wm_ = BKE_id_new<wmWindowManager>(main_, "WM");
    wm_->runtime = MEM_new<bke::WindowManagerRuntime>(__func__);
    chat_ = add_window(wm_, workspace, chat_scene_);
    other_ = add_window(wm_, workspace, other_scene_);
  }

  void TearDown() override
  {
    BKE_main_free(main_);
    ED_undosys_type_free();
    BlendfileLoadingBaseTest::TearDown();
  }

  wmWindow *add_window(wmWindowManager *wm, WorkSpace *workspace, Scene *scene)
  {
    wmWindow *window = wm_window_new(main_, wm, nullptr, false);
    BKE_workspace_active_set(window->workspace_hook, workspace);
    window->scene = scene;
    STRNCPY(window->view_layer_name, static_cast<ViewLayer *>(scene->view_layers.first())->name);
    window->active = 0;
    return window;
  }

  /** The scene Angelo's snapshot capture, made in `window`, records. */
  const Scene *captured_scene(const wmWindow *window)
  {
    const char *error = nullptr;
    MemFileUndoStep *step = test_capture_memfile(main_, window, &error);
    EXPECT_NE(step, nullptr) << (error ? error : "");
    if (step == nullptr) {
      return nullptr;
    }
    const Scene *scene = recorded_scene(*step);
    test_free_capture(step);
    return scene;
  }

  /** The scene a captured snapshot's FileGlobal records. */
  const Scene *recorded_scene(const MemFileUndoStep &step)
  {
    return memfile_recorded_scene(step);
  }
};

TEST_F(AngeloCaptureWindowTest, ASnapshotRecordsTheWindowItIsMadeInNotTheFocusedOne)
{
  other_->active = 1;   /* A second window has the focus; the import runs in the chat's window. */
  EXPECT_EQ(captured_scene(chat_), chat_scene_);
  chat_->active = 1;   /* Both marked (a drop marks its window without clearing the other). */
  EXPECT_EQ(captured_scene(other_), other_scene_);
  EXPECT_EQ(captured_scene(chat_), chat_scene_);
}

TEST_F(AngeloCaptureWindowTest, WithoutAWindowTheFocusedOneIsRecorded)
{
  other_->active = 1;   /* No context window (none in Angelo today): Blender's choice stays. */
  EXPECT_EQ(captured_scene(nullptr), other_scene_);
}

TEST_F(AngeloCaptureWindowTest, ATransactionsBeforeAndAfterRecordTheWindowItBeganIn)
{
  for (const bool both_marked : {false, true}) {
    other_->active = 1;   /* The OS focus is on the second window... */
    chat_->active = both_marked ? 1 : 0;   /* ...alone, or with the import's window marked too. */
    const char *error = nullptr;
    MemFileUndoStep *before = test_capture_transaction_memfile(main_, wm_, chat_, nullptr, &error);
    ASSERT_NE(before, nullptr) << (error ? error : "");
    MemFileUndoStep *after = test_capture_transaction_memfile(main_, wm_, chat_, before, &error);
    ASSERT_NE(after, nullptr) << (error ? error : "");
    EXPECT_EQ(recorded_scene(*before), chat_scene_);
    EXPECT_EQ(recorded_scene(*after), chat_scene_);
    test_free_capture(after);
    test_free_capture(before);
  }
  /* Held out: a transaction begun in the focused window records that one. */
  const char *error = nullptr;
  MemFileUndoStep *step = test_capture_transaction_memfile(main_, wm_, other_, nullptr, &error);
  ASSERT_NE(step, nullptr) << (error ? error : "");
  EXPECT_EQ(recorded_scene(*step), other_scene_);
  test_free_capture(step);
}

TEST_F(AngeloCaptureWindowTest, ATransactionWithoutItsWindowRecordsNoSnapshot)
{
  other_->active = 1;
  const char *error = nullptr;
  /* No window to begin in: refused, never the focused window's scene. */
  EXPECT_EQ(test_capture_transaction_memfile(main_, wm_, nullptr, nullptr, &error), nullptr);
  EXPECT_NE(error, nullptr);
  /* Its window closed before the After: refused too. */
  BLI_remlink(&wm_->windows, chat_);
  error = nullptr;
  EXPECT_EQ(test_capture_transaction_memfile(main_, wm_, chat_, nullptr, &error), nullptr);
  EXPECT_NE(error, nullptr);
  BLI_addtail(&wm_->windows, chat_);   /* Freed with the window manager. */
}

/* Review 11 of 1ca9cd9ff1f: the memfiles a non-memfile push writes before and after its own step (an
 * Edit Mode push) are written with a Main-only context, so only the push's own scope
 * (BKE_undosys_step_push_with_type) gives them the window the push ran in. A real push through the
 * undo system, made in the chat's window while the other has the focus; every memfile it wrote is
 * read back. Without that scope both record the focused window's scene. */
TEST_F(AngeloCaptureWindowTest, ATypedPushsImplicitMemfilesRecordTheWindowItRanIn)
{
  UndoType *type = BKE_undosys_type_append(stand_in_type);
  UndoStack *stack = BKE_undosys_stack_create();
  wm_->runtime->undo_stack = stack;   /* ED_undo_stack_get: G_MAIN's window manager's stack. */
  Main *outer_main = G_MAIN;
  G_MAIN = main_;
  main_->is_memfile_undo_written = false;   /* So the push writes its implicit memfile before. */
  main_->is_memfile_undo_flush_needed = false;
  for (const bool both_marked : {false, true}) {
    other_->active = 1;
    chat_->active = both_marked ? 1 : 0;
    main_->is_memfile_undo_written = false;
    bContext *C = CTX_create();
    CTX_data_main_set(C, main_);
    CTX_wm_manager_set(C, wm_);
    CTX_wm_window_set(C, chat_);
    const eUndoPushReturn pushed = BKE_undosys_step_push_with_type(
        stack, C, "Edit Mode step", UndoEncodeHints::None, type);
    CTX_free(C);
    EXPECT_TRUE(pushed & UNDO_PUSH_RET_SUCCESS);
    int memfiles = 0;
    bool stand_in = false;
    for (UndoStep &step : stack->steps) {
      stand_in |= step.type == type;
      if (step.type == BKE_UNDOSYS_TYPE_MEMFILE) {
        memfiles++;
        EXPECT_EQ(recorded_scene(*reinterpret_cast<MemFileUndoStep *>(&step)), chat_scene_)
            << step.name << (both_marked ? " (both marked)" : "");
      }
    }
    EXPECT_TRUE(stand_in);
    EXPECT_GE(memfiles, 2);   /* The implicit one before and the one after. */
    BKE_undosys_stack_clear(stack);
  }
  G_MAIN = outer_main;
  wm_->runtime->undo_stack = nullptr;
  BKE_undosys_stack_destroy(stack);
}

/* Review 11 of 1ca9cd9ff1f: the real stock-asset transaction, begun and finished in the chat's window
 * while the other window holds the focus (its focus mark and the window manager's active window):
 * the import made in the chat's window is admitted (and one in the focused window is not), the
 * transaction commits, and both snapshots it publishes record the chat's scene. A transaction that
 * took its window from the focus would admit the wrong window and record the other scene. */
TEST_F(AngeloCaptureWindowTest, AStockAssetImportInOneWindowRecordsItWhileAnotherHasTheFocus)
{
  Main *outer_main = G_MAIN;
  const auto outer_uiflag = U.uiflag;
  const auto outer_undosteps = U.undosteps;
  G_MAIN = main_;
  U.uiflag |= USER_GLOBALUNDO;
  U.undosteps = 32;
  UndoStack *stack = BKE_undosys_stack_create();
  wm_->runtime->undo_stack = stack;
  bContext *C = CTX_create();
  BLI_SCOPED_DEFER([&]() {
    CTX_free(C);
    wm_->runtime->undo_stack = nullptr;
    wm_->runtime->winactive = nullptr;
    BKE_undosys_stack_destroy(stack);
    G_MAIN = outer_main;
    U.uiflag = outer_uiflag;
    U.undosteps = outer_undosteps;
  });
  BKE_undosys_stack_init_from_main(stack, main_);
  ASSERT_NE(stack->step_active, nullptr);
  other_->active = 1;
  chat_->active = 0;
  wm_->runtime->winactive = other_;
  CTX_data_main_set(C, main_);
  CTX_wm_manager_set(C, wm_);
  CTX_wm_window_set(C, chat_);

  const char *error = nullptr;
  std::shared_ptr<const BLOAssetSourcePaths> paths = BLO_asset_source_paths_create({}, &error);
  ASSERT_TRUE(paths) << (error ? error : "");
  AngeloUndoCapture *capture = ED_angelo_undo_stock_asset_begin(
      C, paths, &error, nullptr, nullptr, "Import test asset");
  ASSERT_NE(capture, nullptr) << (error ? error : "");
  const int depth = wm_->op_undo_depth + 1;   /* The importer's operator, nested in the transaction. */
  EXPECT_TRUE(BKE_undosys_capture_stock_import_admit(C, wm_, chat_, depth, "WM_OT_append"));
  EXPECT_FALSE(BKE_undosys_capture_stock_import_admit(C, wm_, other_, depth, "WM_OT_append"));
  BKE_object_add_only_object(main_, OB_EMPTY, "Imported");   /* What the import brought in. */
  const AngeloAssetTransactionResult result = ED_angelo_undo_stock_asset_finish(C, capture, true);
  EXPECT_EQ(result.state, AngeloAssetTransactionState::Committed) << (result.error ? result.error : "");
  EXPECT_TRUE(result.published);
  int published = 0;
  for (UndoStep &step : stack->steps) {
    if (step.type == BKE_UNDOSYS_TYPE_MEMFILE &&
        (STREQ(step.name, "Before Asset Import") || STREQ(step.name, "Import test asset")))
    {
      published++;
      EXPECT_EQ(recorded_scene(*reinterpret_cast<MemFileUndoStep *>(&step)), chat_scene_) << step.name;
    }
  }
  EXPECT_EQ(published, 2);   /* Its Before and its After. */
  EXPECT_TRUE(ED_angelo_undo_stock_asset_close(capture));
}

}  // namespace blender::ed::undo::tests
