/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * Angelo: read-only evaluated region visibility (`ED_region_is_visible`).
 */

#include "testing/testing.h"

#include <memory>
#include <vector>

#include "BLI_listbase.hh"
#include "BLI_rect.hh"

#include "BKE_screen.hh"

#include "DNA_screen_types.h"

#include "ED_screen.hh"
#include "MEM_guardedalloc.h"

#include "screen_intern.hh"

namespace blender::ed::screen::tests {

class AreaAngeloVisibilityTest : public testing::Test {
 protected:
  ScrArea area{};
  std::vector<std::unique_ptr<ARegion>> regions;

  void TearDown() override
  {
    for (std::unique_ptr<ARegion> &region : regions) {
      MEM_delete(region->runtime);
    }
  }

  ARegion *add_region(const eRegion_Type type,
                      const rcti rect,
                      const int alignment,
                      const int flag = 0,
                      const bool visible = true)
  {
    regions.push_back(std::make_unique<ARegion>());
    ARegion *region = regions.back().get();
    region->runtime = MEM_new<bke::ARegionRuntime>(__func__);
    region->regiontype = type;
    region->alignment = eRegion_Alignment(alignment);
    region->flag = eRegion_Flag(flag);
    region->winrct = rect;
    region->winx = BLI_rcti_size_x(&rect) + 1;
    region->winy = BLI_rcti_size_y(&rect) + 1;
    region->runtime->visible = visible ? 1 : 0;
    region->runtime->do_draw = 0;
    BLI_addtail(&area.regionbase, region);
    return region;
  }
};

TEST_F(AreaAngeloVisibilityTest, DependentHeaderHiddenWhenShelfTooSmallDespitePositiveDims)
{
  ARegion *shelf = add_region(
      RGN_TYPE_ASSET_SHELF, {0, 599, 0, 79}, RGN_ALIGN_BOTTOM, 0, true);
  ARegion *header = add_region(RGN_TYPE_ASSET_SHELF_HEADER,
                               {0, 599, 80, 105},
                               RGN_ALIGN_BOTTOM | RGN_ALIGN_HIDE_WITH_PREV,
                               0,
                               true);
  EXPECT_TRUE(ED_region_is_visible(shelf));
  EXPECT_TRUE(ED_region_is_visible(header));

  /* Raising preview_size in a short split view sets RGN_FLAG_TOO_SMALL on the shelf; Blender keeps
   * positive winx/winy on the dependent header while region_evaluate_visibility hides both. */
  shelf->flag |= RGN_FLAG_TOO_SMALL;
  shelf->winx = 1;
  shelf->winy = 1;
  area_region_evaluate_visibility_for_test(shelf);
  area_region_evaluate_visibility_for_test(header);

  EXPECT_GT(header->winx, 1);
  EXPECT_GT(header->winy, 1);
  EXPECT_FALSE(shelf->runtime->visible);
  EXPECT_FALSE(header->runtime->visible);
  EXPECT_FALSE(ED_region_is_visible(shelf));
  EXPECT_FALSE(ED_region_is_visible(header));

  /* Even before region_evaluate_visibility runs, RGN_FLAG_TOO_SMALL immediately hides both. */
  shelf->runtime->visible = 1;
  header->runtime->visible = 1;
  EXPECT_FALSE(ED_region_is_visible(shelf));
  EXPECT_FALSE(ED_region_is_visible(header));
}

TEST_F(AreaAngeloVisibilityTest, CollapsedShelfHidesRowsAndKeepsDependentHeaderVisible)
{
  ARegion *shelf = add_region(RGN_TYPE_ASSET_SHELF,
                              {0, 599, 0, 0},
                              RGN_ALIGN_BOTTOM,
                              RGN_FLAG_HIDDEN | RGN_FLAG_COLLAPSED,
                              false);
  ARegion *header = add_region(RGN_TYPE_ASSET_SHELF_HEADER,
                               {0, 599, 0, 25},
                               RGN_ALIGN_BOTTOM | RGN_ALIGN_HIDE_WITH_PREV,
                               0,
                               true);
  area_region_evaluate_visibility_for_test(shelf);
  area_region_evaluate_visibility_for_test(header);

  EXPECT_FALSE(ED_region_is_visible(shelf));
  EXPECT_TRUE(ED_region_is_visible(header));

  /* If a collapsed shelf also becomes too small, the dependent header hides too. */
  shelf->flag |= RGN_FLAG_TOO_SMALL;
  area_region_evaluate_visibility_for_test(header);
  EXPECT_FALSE(ED_region_is_visible(header));
}

TEST_F(AreaAngeloVisibilityTest, VisibleRowsWithHiddenHeaderAndNullGuards)
{
  EXPECT_FALSE(ED_region_is_visible(nullptr));

  ARegion *shelf = add_region(
      RGN_TYPE_ASSET_SHELF, {0, 599, 0, 79}, RGN_ALIGN_BOTTOM, 0, true);
  ARegion *header = add_region(RGN_TYPE_ASSET_SHELF_HEADER,
                               {0, 599, 80, 105},
                               RGN_ALIGN_BOTTOM | RGN_ALIGN_HIDE_WITH_PREV,
                               RGN_FLAG_HIDDEN,
                               true);
  area_region_evaluate_visibility_for_test(shelf);
  area_region_evaluate_visibility_for_test(header);

  EXPECT_TRUE(ED_region_is_visible(shelf));
  EXPECT_FALSE(ED_region_is_visible(header));

  /* A poll-failed region is never visible even if runtime->visible was stale. */
  shelf->flag |= RGN_FLAG_POLL_FAILED;
  EXPECT_FALSE(ED_region_is_visible(shelf));
}

}  // namespace blender::ed::screen::tests
