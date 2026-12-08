/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include <new>

#include "testing/testing.h"

#include "MEM_guardedalloc.h"

#include "BLI_listbase.hh"

#include "BKE_angelo_ui_session_uid.hh"
#include "BKE_gtest_base.hh"
#include "BKE_lib_id.hh"
#include "BKE_screen.hh"

#include "DNA_screen_types.h"

namespace blender::bke::tests {

/* The numbers are assigned on the main thread only (asserted): the thread API knows it once initialized. */
class AngeloUISessionUIDTest : public BlenderGTestBase {};

/* A stand-in with the two fields every window, area and region keeps. */
struct Held {
  uint32_t uid = 0;
  uint32_t owner[2] = {};
  uint32_t read() const
  {
    Held *self = const_cast<Held *>(this);
    return ui_session_uid_ensure(self->uid, self->owner, this);
  }
};

TEST_F(AngeloUISessionUIDTest, never_zero_and_stable_at_one_address)
{
  Held held;
  const uint32_t first = held.read();
  EXPECT_NE(first, 0u);
  EXPECT_EQ(held.read(), first);
  EXPECT_EQ(ui_session_uid_last(), first);
}

TEST_F(AngeloUISessionUIDTest, two_structs_two_numbers)
{
  Held a, b;
  EXPECT_NE(a.read(), b.read());
}

TEST_F(AngeloUISessionUIDTest, a_copy_elsewhere_gets_its_own_number)
{
  Held original;
  const uint32_t number = original.read();
  Held copy = original; /* Carries the number and the original's address. */
  EXPECT_NE(copy.read(), number);
  EXPECT_EQ(original.read(), number);
}

TEST_F(AngeloUISessionUIDTest, a_struct_made_where_a_freed_one_was_gets_a_new_number)
{
  /* The allocator giving a freed struct's memory to the next one, made deterministic. */
  alignas(Held) unsigned char memory[sizeof(Held)];
  Held *first = new (memory) Held();
  const uint32_t number = first->read();
  first->~Held();
  Held *second = new (memory) Held();
  EXPECT_EQ(static_cast<void *>(first), static_cast<void *>(second));
  EXPECT_NE(second->read(), number);
}

TEST_F(AngeloUISessionUIDTest, a_struct_put_back_at_its_own_address_keeps_its_number)
{
  /* Blender saves a struct aside and assigns it back (a temporary copy that was never read). */
  Held held;
  const uint32_t number = held.read();
  const Held saved = held;
  held = Held();
  held = saved;
  EXPECT_EQ(held.read(), number);
}

TEST_F(AngeloUISessionUIDTest, area_duplicate_and_reset)
{
  ScrArea *area = MEM_new<ScrArea>(__func__);
  const uint32_t number = ui_session_uid_ensure(
      area->runtime.session_uid, area->runtime.session_uid_owner, area);
  ScrArea *copy = MEM_dupalloc(area); /* The struct copied byte for byte. */
  EXPECT_NE(ui_session_uid_ensure(copy->runtime.session_uid, copy->runtime.session_uid_owner, copy),
            number);
  EXPECT_EQ(ui_session_uid_ensure(area->runtime.session_uid, area->runtime.session_uid_owner, area),
            number);
  area->runtime = ScrArea_Runtime{}; /* What a file read does. */
  EXPECT_NE(ui_session_uid_ensure(area->runtime.session_uid, area->runtime.session_uid_owner, area),
            number);
  MEM_delete(copy);
  MEM_delete(area);
}

TEST_F(AngeloUISessionUIDTest, region_copy)
{
  ARegion *region = BKE_area_region_new();
  const uint32_t number = ui_session_uid_ensure(
      region->runtime->session_uid, region->runtime->session_uid_owner, region);
  ARegion *copy = BKE_area_region_copy(nullptr, region);
  EXPECT_NE(ui_session_uid_ensure(copy->runtime->session_uid, copy->runtime->session_uid_owner, copy),
            number);
  BKE_area_region_free(nullptr, copy);
  MEM_delete(copy);
  BKE_area_region_free(nullptr, region);
  MEM_delete(region);
}

class AngeloScreenCopyTest : public BlenderGTestBase {};

/* A screen copy (a duplicated workspace, a new window) byte-copies every area: the copies carry no number, so an
 * unread copy can never pass a freed area's number on to an area made later at that area's address. */
TEST_F(AngeloScreenCopyTest, a_copied_screens_areas_carry_no_number)
{
  bScreen *screen = BKE_id_new_nomain<bScreen>("Screen");
  ScrVert *verts[4];
  for (ScrVert *&vert : verts) {
    vert = MEM_new<ScrVert>(__func__);
    BLI_addtail(&screen->vertbase, vert);
  }
  ScrArea *area = MEM_new<ScrArea>(__func__);
  area->v1 = verts[0], area->v2 = verts[1], area->v3 = verts[2], area->v4 = verts[3];
  BLI_addtail(&screen->areabase, area);
  const uint32_t number = ui_session_uid_ensure(
      area->runtime.session_uid, area->runtime.session_uid_owner, area);

  bScreen *copy = id_cast<bScreen *>(BKE_id_copy_ex(nullptr, &screen->id, nullptr, LIB_ID_CREATE_NO_MAIN));
  ScrArea *copied = copy->areabase.first();
  ASSERT_NE(copied, nullptr);
  EXPECT_EQ(copied->runtime.session_uid, 0u);
  EXPECT_EQ(copied->runtime.session_uid_owner[0], 0u);
  EXPECT_EQ(copied->runtime.session_uid_owner[1], 0u);
  EXPECT_NE(ui_session_uid_ensure(copied->runtime.session_uid, copied->runtime.session_uid_owner, copied),
            number);
  EXPECT_EQ(ui_session_uid_ensure(area->runtime.session_uid, area->runtime.session_uid_owner, area), number);
  BKE_id_free(nullptr, copy);
  BKE_id_free(nullptr, screen);
}

}  // namespace blender::bke::tests
