/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * Angelo (2.3.0, bake follow-ups review r39 MUST 2): code that runs handlers and resumes in a
 * scene, its depsgraph or an ID stops when a handler freed them (BKE_angelo_free_watch.hh):
 * - a watch sees its own pointers freed and nothing else, nested watches included, and every
 *   free out of a Main moves that Main's angelo_id_free_generation, and nothing else does;
 * - a scene update whose depsgraph_update_pre or depsgraph_update_post handler frees the scene
 *   (and with it its depsgraph) returns without touching either, as does a frame update whose
 *   frame_change_pre handler does; the other scene is untouched.
 */

#include "testing/testing.h"

#include "BKE_angelo_free_watch.hh"
#include "BKE_callbacks.hh"
#include "BKE_gtest_base.hh"
#include "BKE_lib_id.hh"
#include "BKE_main.hh"
#include "BKE_scene.hh"
#include "BKE_wm_runtime.hh"

#include "BLI_listbase.hh"

#include "DNA_collection_types.h"
#include "DNA_scene_types.h"
#include "DNA_windowmanager_types.h"

#include "MEM_guardedalloc.h"

#include "DEG_depsgraph.hh"

namespace blender::bke::angelo::tests {

class AngeloFreeWatchTest : public BlenderGTestBase {
 protected:
  Main *bmain = nullptr;
  void SetUp() override
  {
    bmain = BKE_main_new();
  }
  void TearDown() override
  {
    BKE_main_free(bmain);
  }
};

TEST_F(AngeloFreeWatchTest, a_watch_sees_its_own_pointers_freed_and_nothing_else)
{
  ID *a = static_cast<ID *>(BKE_id_new(bmain, ID_GR, "A"));
  ID *b = static_cast<ID *>(BKE_id_new(bmain, ID_GR, "B"));
  ID *c = static_cast<ID *>(BKE_id_new(bmain, ID_GR, "C"));
  const uint64_t before = bmain->angelo_id_free_generation.load();
  {
    const FreeWatch outer(a, nullptr, c);
    {
      const FreeWatch inner(b);
      BKE_id_free(bmain, b);
      EXPECT_TRUE(inner.freed());
      EXPECT_FALSE(outer.freed()) << "another watch's pointer";
    }
    EXPECT_FALSE(outer.freed());
    BKE_id_free(bmain, c);
    EXPECT_TRUE(outer.freed()) << "any of its pointers";
  }
  EXPECT_EQ(bmain->angelo_id_free_generation.load(), before + 2);
  /* With no watch active, a free still counts and marks nothing. */
  BKE_id_free(bmain, a);
  EXPECT_EQ(bmain->angelo_id_free_generation.load(), before + 3);
  EXPECT_EQ(free_watch_innermost, nullptr);
  /* An ID outside any Main (a preview's scratch copy) and another Main's IDs never move it. */
  ID *loose = static_cast<ID *>(BKE_id_new_nomain(ID_GR, "Loose"));
  BKE_id_free(nullptr, loose);
  Main *other = BKE_main_new();
  BKE_id_free(other, BKE_id_new(other, ID_GR, "Other"));
  BKE_main_free(other);
  EXPECT_EQ(bmain->angelo_id_free_generation.load(), before + 3);
}

/* A handler that frees the scene it is handed, once, from the event it was added for. */
struct FreeingHandler {
  bCallbackFuncStore store = {};
  Scene *scene = nullptr;
  int calls = 0;
};
static void free_the_scene(Main *bmain, PointerRNA ** /*pointers*/, int /*num*/, void *arg)
{
  FreeingHandler *handler = static_cast<FreeingHandler *>(arg);
  handler->calls++;
  if (handler->scene != nullptr) {
    BKE_id_free(bmain, handler->scene);
    handler->scene = nullptr;
  }
}

static void update_with_a_freeing_handler(Main *bmain, const eCbEvent event, const bool frame)
{
  if (frame && bmain->wm.is_empty()) {
    /* A frame update walks the window manager's image users (#BKE_image_editors_update_frame). */
    wmWindowManager *wm = static_cast<wmWindowManager *>(BKE_id_new(bmain, ID_WM, "WinMan"));
    wm->runtime = MEM_new<WindowManagerRuntime>(__func__);
  }
  Scene *keep = BKE_id_new<Scene>(bmain, "Keep");
  Scene *scene = BKE_id_new<Scene>(bmain, "Gone");
  ViewLayer *view_layer = scene->view_layers.first();
  Depsgraph *depsgraph = BKE_scene_ensure_depsgraph(bmain, scene, view_layer);
  BKE_scene_graph_evaluated_ensure(depsgraph, bmain);
  const int scenes_before = BLI_listbase_count(&bmain->scenes);

  FreeingHandler handler;
  handler.store.func = free_the_scene;
  handler.store.arg = &handler;
  handler.scene = scene;
  BKE_callback_add(&handler.store, event);
  /* Something to update, so the update runs its handlers. */
  DEG_id_tag_update_ex(bmain, &scene->id, ID_RECALC_PARAMETERS);
  if (frame) {
    BKE_scene_graph_update_for_newframe(depsgraph);
  }
  else {
    BKE_scene_graph_update_tagged(depsgraph, bmain);
  }
  BKE_callback_remove(&handler.store, event);

  EXPECT_EQ(handler.calls, 1);
  EXPECT_EQ(handler.scene, nullptr) << "the handler freed the scene and its depsgraph";
  EXPECT_NE(BLI_findindex(&bmain->scenes, keep), -1) << "the other scene is untouched";
  EXPECT_EQ(BLI_listbase_count(&bmain->scenes), scenes_before - 1);
}

TEST_F(AngeloFreeWatchTest, a_scene_update_stops_when_its_post_handler_frees_the_scene)
{
  update_with_a_freeing_handler(bmain, BKE_CB_EVT_DEPSGRAPH_UPDATE_POST, false);
}

TEST_F(AngeloFreeWatchTest, a_scene_update_stops_when_its_pre_handler_frees_the_scene)
{
  update_with_a_freeing_handler(bmain, BKE_CB_EVT_DEPSGRAPH_UPDATE_PRE, false);
}

TEST_F(AngeloFreeWatchTest, a_frame_update_stops_when_its_pre_handler_frees_the_scene)
{
  update_with_a_freeing_handler(bmain, BKE_CB_EVT_FRAME_CHANGE_PRE, true);
}

TEST_F(AngeloFreeWatchTest, a_frame_update_stops_when_its_post_handler_frees_the_scene)
{
  update_with_a_freeing_handler(bmain, BKE_CB_EVT_FRAME_CHANGE_POST, true);
}

}  // namespace blender::bke::angelo::tests
