/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* Angelo: an Undo memfile records the scene of the window its step was made in (#BLO_UndoWindowScope),
 * not of the window with the OS focus. Undo or Redo that finds the recorded scene shown in no window
 * brings it into the current one (#43424), so recording the focused window's scene for work done in
 * another window's context switched that window's scene once the focused one closed (b6edc4dae33 Mac
 * rechecks, the attachment suite: chat bound to scene 36, shown 156). Each case writes a real Undo
 * memfile of a Main with two windows on two scenes, its focus marks set explicitly, and reads the
 * scene its FileGlobal records. */

#include <memory>
#include <string>
#include <variant>

/* First: glog (in the testing header) does not compile once `windows.h` has defined `ERROR`. */
#include "testing/testing.h"

#include "BKE_lib_id.hh"
#include "BKE_main.hh"
#include "BKE_scene.hh"
#include "BKE_wm_runtime.hh"
#include "BKE_workspace.hh"

#include "DNA_fileglobal_types.h"
#include "DNA_scene_types.h"
#include "DNA_screen_types.h"
#include "DNA_windowmanager_types.h"
#include "DNA_workspace_types.h"

#include "BLI_filereader.hh"
#include "BLI_string.hh"

#include "MEM_guardedalloc.h"

#include "wm_window.hh"

#include "BLO_core_bhead.hh"
#include "BLO_core_blend_header.hh"
#include "BLO_undofile.hh"
#include "BLO_writefile.hh"

#include "blendfile_loading_base_test.h"

namespace blender {
namespace {

class WritefileUndoWindowTest : public BlendfileLoadingBaseTest {
 protected:
  Main *main_ = nullptr;
  Scene *chat_scene_ = nullptr, *other_scene_ = nullptr;
  wmWindowManager *wm_ = nullptr;
  wmWindow *chat_ = nullptr, *other_ = nullptr;

  void SetUp() override
  {
    main_ = BKE_main_new();
    chat_scene_ = BKE_scene_add(main_, "Chat scene");
    other_scene_ = BKE_scene_add(main_, "Other scene");
    WorkSpace *workspace = BKE_workspace_add(main_, "Workspace");
    bScreen *screen = BKE_id_new<bScreen>(main_, "Screen");
    BKE_workspace_layout_add(main_, *workspace, *screen, "Layout");
    wm_ = BKE_id_new<wmWindowManager>(main_, "WM");
    wm_->runtime = MEM_new<bke::WindowManagerRuntime>(__func__);
    chat_ = add_window(workspace, chat_scene_);
    other_ = add_window(workspace, other_scene_);
  }

  void TearDown() override
  {
    BKE_main_free(main_);
    BlendfileLoadingBaseTest::TearDown();
  }

  wmWindow *add_window(WorkSpace *workspace, Scene *scene)
  {
    wmWindow *window = wm_window_new(main_, wm_, nullptr, false);
    BKE_workspace_active_set(window->workspace_hook, workspace);
    window->scene = scene;
    STRNCPY(window->view_layer_name, static_cast<ViewLayer *>(scene->view_layers.first())->name);
    window->active = 0;
    return window;
  }

  /** The scene a real Undo memfile of `main_` records (its FileGlobal's `curscene`). */
  const Scene *recorded_scene()
  {
    MemFile file{};
    EXPECT_TRUE(BLO_write_file_mem(main_, nullptr, &file, 0));
    std::string bytes;
    for (const MemFileChunk *chunk = static_cast<const MemFileChunk *>(file.chunks.first()); chunk;
         chunk = static_cast<const MemFileChunk *>(chunk->next))
    {
      bytes.append(chunk->buf, size_t(chunk->size));
    }
    BLO_memfile_free(&file);
    auto close = [](FileReader *reader) { reader->close(reader); };
    std::unique_ptr<FileReader, decltype(close)> reader(
        BLI_filereader_new_memory(bytes.data(), bytes.size()), close);
    const auto decoded = BLO_readfile_blender_header_decode(reader.get());
    EXPECT_TRUE(std::holds_alternative<BlenderHeader>(decoded));
    if (!std::holds_alternative<BlenderHeader>(decoded)) {
      return nullptr;
    }
    const BlenderHeader header = std::get<BlenderHeader>(decoded);
    while (size_t(reader->offset) < bytes.size()) {
      const auto block = BLO_readfile_read_bhead(reader.get(), header.bhead_type());
      if (!block.has_value() || block->code == BLO_CODE_ENDB) {
        break;
      }
      if (block->code == BLO_CODE_GLOB && block->len == sizeof(FileGlobal)) {
        FileGlobal global;
        if (reader->read(reader.get(), &global, sizeof(global)) != int64_t(sizeof(global))) {
          ADD_FAILURE() << "Short FileGlobal in the Undo memfile";
          return nullptr;
        }
        return global.curscene;
      }
      reader->seek(reader.get(), block->len, SEEK_CUR);
    }
    ADD_FAILURE() << "No FileGlobal in the Undo memfile";
    return nullptr;
  }
};

TEST_F(WritefileUndoWindowTest, WithoutAScopeTheFocusedWindowsSceneIsRecorded)
{
  other_->active = 1;
  EXPECT_EQ(recorded_scene(), other_scene_);
  EXPECT_EQ(BLO_undo_write_window(wm_), other_);
}

TEST_F(WritefileUndoWindowTest, TheWindowTheStepWasMadeInWinsOverTheFocus)
{
  other_->active = 1;   /* A second window has the focus; the work runs in the chat's window. */
  const BLO_UndoWindowScope scope(chat_);
  EXPECT_EQ(recorded_scene(), chat_scene_);
  EXPECT_EQ(other_->active, 1);   /* No focus mark is touched. */
}

TEST_F(WritefileUndoWindowTest, TheScopeWinsOverTwoFocusMarks)
{
  /* A drop marks its window active without clearing the earlier mark: the first marked window is
   * not necessarily the one the step was made in. */
  chat_->active = other_->active = 1;
  {
    const BLO_UndoWindowScope scope(other_);
    EXPECT_EQ(recorded_scene(), other_scene_);
  }
  EXPECT_EQ(recorded_scene(), chat_scene_);
}

TEST_F(WritefileUndoWindowTest, ANullOrForeignWindowKeepsTheFocusAndScopesNest)
{
  other_->active = 1;
  wmWindow foreign = {};
  {
    const BLO_UndoWindowScope scope(&foreign);   /* Not one of the written manager's windows. */
    EXPECT_EQ(recorded_scene(), other_scene_);
  }
  const BLO_UndoWindowScope outer(chat_);
  {
    const BLO_UndoWindowScope none(nullptr);   /* A Main-only context inside: the outer stays. */
    EXPECT_EQ(recorded_scene(), chat_scene_);
    {
      const BLO_UndoWindowScope inner(other_);
      EXPECT_EQ(recorded_scene(), other_scene_);
    }
    EXPECT_EQ(recorded_scene(), chat_scene_);
  }
}

}  // namespace
}  // namespace blender
