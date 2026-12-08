/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* Angelo: deterministic native tests for `image_undo.cc` `ptile_is_live` guards:
 * - Same-address `ImBuf*` with advanced `angelo_source_revision` (deterministic address reuse).
 * - Unacquired buffer (`BKE_image_free_buffers`) leaving `angelo_source_revision` unchanged:
 *   cached-only lookup must drop the tile without reloading or regenerating (`has_loaded_ibuf` stays false).
 * - In-bounds shrink (`BKE_image_scale`) on the same `ImBuf*` and `angelo_source_revision`:
 *   dimension check drops the in-bounds tile `(0, 0)` without depending on out-of-bounds assertions.
 * - Positive control: live tile with matching revision, cached `ImBuf*`, and dims encodes a handle. */

#include <atomic>

#include "testing/testing.h"

#include "BKE_angelo_image_source.hh"
#include "BKE_context.hh"
#include "BKE_global.hh"
#include "BKE_gtest_base.hh"
#include "BKE_image.hh"
#include "BKE_lib_id.hh"
#include "BKE_main.hh"
#include "BKE_undo_system.hh"
#include "BKE_wm_runtime.hh"

#include "DNA_image_types.h"
#include "DNA_scene_types.h"
#include "DNA_windowmanager_types.h"

#include "ED_paint.hh"
#include "ED_undo.hh"

#include "IMB_imbuf.hh"
#include "IMB_imbuf_types.hh"
#include "IMB_partial_update.hh"

#include "MEM_guardedalloc.h"

namespace blender::ed::undo::tests {

class ImageUndoLivenessTest : public bke::BlenderGTestBase {
 protected:
  Main *previous_main = nullptr;
  const UndoType *previous_image_type = nullptr;
  UndoType image_type{};
  Main *bmain = nullptr;
  wmWindowManager *wm = nullptr;
  UndoStack *stack = nullptr;
  bContext *context = nullptr;

  void SetUp() override
  {
    bke::BlenderGTestBase::SetUp();
    previous_main = G_MAIN;
    previous_image_type = BKE_UNDOSYS_TYPE_IMAGE;
    ED_image_undosys_type(&image_type);
    BKE_UNDOSYS_TYPE_IMAGE = &image_type;

    bmain = BKE_main_new();
    bmain->is_memfile_undo_written = true;
    wm = BKE_id_new<wmWindowManager>(bmain, "WM");
    wm->runtime = MEM_new<bke::WindowManagerRuntime>(__func__);
    stack = BKE_undosys_stack_create();
    wm->runtime->undo_stack = stack;

    context = CTX_create();
    G.main = bmain;
    CTX_data_main_set(context, bmain);
    CTX_wm_manager_set(context, wm);
  }

  void TearDown() override
  {
    wm->runtime->undo_stack = nullptr;
    BKE_undosys_stack_destroy(stack);
    stack = nullptr;
    CTX_free(context);
    context = nullptr;
    BKE_main_free(bmain);
    bmain = nullptr;
    G.main = previous_main;
    BKE_UNDOSYS_TYPE_IMAGE = previous_image_type;
    bke::BlenderGTestBase::TearDown();
  }

  Image *create_canvas(const char *name, int width = 128, int height = 128)
  {
    const float blue[4] = {0.0f, 0.0f, 1.0f, 1.0f};
    Image *ima = BKE_image_add_generated(
        bmain, width, height, name, 32, false, IMA_GENTYPE_BLANK, blue, false, false, false);
    EXPECT_NE(ima, nullptr);
    ImageUser iuser{};
    BKE_imageuser_default(&iuser);
    ImBuf *ibuf = BKE_image_acquire_ibuf(ima, &iuser, nullptr);
    EXPECT_NE(ibuf, nullptr);
    BKE_image_release_ibuf(ima, ibuf, nullptr);
    return ima;
  }

  UndoStep *begin_and_dirty_tile(Image *ima,
                                 ImageUser &iuser,
                                 ImBuf **r_ibuf = nullptr,
                                 int x_tile = 0,
                                 int y_tile = 0)
  {
    BKE_imageuser_default(&iuser);
    UndoStep *pending = BKE_undosys_step_push_init_with_type(
        stack, context, "Pixel Pencil", BKE_UNDOSYS_TYPE_IMAGE);
    EXPECT_NE(pending, nullptr);
    ImBuf *ibuf = BKE_image_acquire_ibuf(ima, &iuser, nullptr);
    EXPECT_NE(ibuf, nullptr);
    PaintTileMap *tile_map = ED_image_paint_tile_map_get();
    EXPECT_NE(tile_map, nullptr);
    ED_image_paint_tile_push(tile_map, ima, ibuf, &iuser, x_tile, y_tile, nullptr, nullptr);
    uint8_t *pixels = ibuf->byte_data_for_write();
    if (pixels != nullptr && ibuf->x > 2 && ibuf->y > 1) {
      const size_t offset = (size_t(1) * size_t(ibuf->x) + size_t(2)) * 4;
      pixels[offset + 0] = 255;
      pixels[offset + 1] = 0;
      pixels[offset + 2] = 0;
      pixels[offset + 3] = 255;
      IMB_partial_update_mark_full(ibuf);
    }
    BKE_image_release_ibuf(ima, ibuf, nullptr);
    if (r_ibuf != nullptr) {
      *r_ibuf = ibuf;
    }
    return pending;
  }

  int count_encoded_handles(UndoStep *step)
  {
    int count = 0;
    image_type.step_foreach_ID_ref(
        step,
        [](void *user_data, UndoRefID * /*id_ref*/) {
          (*static_cast<int *>(user_data))++;
        },
        &count);
    return count;
  }
};

TEST_F(ImageUndoLivenessTest, LiveTileEncodesHandle)
{
  Image *ima = create_canvas("LiveCanvas");
  ImageUser iuser{};
  UndoStep *step = begin_and_dirty_tile(ima, iuser);
  ASSERT_TRUE(image_type.step_encode(context, bmain, step));
  EXPECT_EQ(count_encoded_handles(step), 1);
}

TEST_F(ImageUndoLivenessTest, SameAddressRevisionMismatchDropsTile)
{
  Image *ima = create_canvas("AddressReuseCanvas");
  ImageUser iuser{};
  ImBuf *orig_ibuf = nullptr;
  UndoStep *step = begin_and_dirty_tile(ima, iuser, &orig_ibuf);

  /* Keep the exact same ImBuf* cached at the exact same address, dimensions, and byte format,
   * advancing only `angelo_source_revision` to model deterministic allocator address reuse. */
  const uint64_t next_rev = bke::angelo_image_source_revision_fresh();
  ima->runtime->angelo_source_revision.store(next_rev, std::memory_order_relaxed);

  void *lock = nullptr;
  ImBuf *cached = BKE_image_acquire_ibuf_gpu(ima, &iuser, &lock, nullptr, true);
  ASSERT_EQ(cached, orig_ibuf);
  BKE_image_release_ibuf(ima, cached, lock);

  ASSERT_TRUE(image_type.step_encode(context, bmain, step));
  EXPECT_EQ(count_encoded_handles(step), 0);
}

TEST_F(ImageUndoLivenessTest, UnacquiredSameRevisionStaysUnloadedAndDropsTile)
{
  Image *ima = create_canvas("UnacquiredCanvas");
  ImageUser iuser{};
  UndoStep *step = begin_and_dirty_tile(ima, iuser);
  const uint64_t rev_before = ima->runtime->angelo_source_revision.load(std::memory_order_relaxed);

  /* Free the cached buffer without advancing `angelo_source_revision` (like IMA_SIGNAL_FREE). */
  BKE_image_free_buffers(ima);
  ASSERT_EQ(ima->runtime->angelo_source_revision.load(std::memory_order_relaxed), rev_before);
  ASSERT_FALSE(BKE_image_has_loaded_ibuf(ima));

  ASSERT_TRUE(image_type.step_encode(context, bmain, step));
  EXPECT_FALSE(BKE_image_has_loaded_ibuf(ima));
  EXPECT_EQ(count_encoded_handles(step), 0);
}

TEST_F(ImageUndoLivenessTest, InBoundsShrinkSameImBufDropsTile)
{
  Image *ima = create_canvas("InBoundsShrinkCanvas", 128, 128);
  ImageUser iuser{};
  /* Tile (0, 0) stays in-bounds after shrinking 128x128 -> 32x32 on the same ImBuf*. */
  ImBuf *orig_ibuf = nullptr;
  UndoStep *step = begin_and_dirty_tile(ima, iuser, &orig_ibuf, 0, 0);
  const uint64_t rev_before = ima->runtime->angelo_source_revision.load(std::memory_order_relaxed);

  ASSERT_TRUE(BKE_image_scale(ima, 32, 32, &iuser));
  ASSERT_EQ(ima->runtime->angelo_source_revision.load(std::memory_order_relaxed), rev_before);

  void *lock = nullptr;
  ImBuf *cached = BKE_image_acquire_ibuf_gpu(ima, &iuser, &lock, nullptr, true);
  ASSERT_EQ(cached, orig_ibuf);
  ASSERT_EQ(cached->x, 32);
  ASSERT_EQ(cached->y, 32);
  BKE_image_release_ibuf(ima, cached, lock);

  ASSERT_TRUE(image_type.step_encode(context, bmain, step));
  EXPECT_EQ(count_encoded_handles(step), 0);
}

}  // namespace blender::ed::undo::tests
