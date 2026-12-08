/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include <cstdlib>
#include <thread>
#include <vector>

#include "testing/testing.h"

#include "MEM_guardedalloc.h"

#include "BLI_listbase.hh"

#include "BKE_angelo_struct_lifetime.hh"
#include "BKE_gtest_base.hh"
#include "BKE_modifier.hh"
#include "BKE_screen.hh"

#include "DNA_modifier_types.h"
#include "DNA_screen_types.h"
#include "DNA_space_types.h"

namespace blender::bke::tests {

class AngeloStructLifetimeTest : public BlenderGTestBase {};

TEST_F(AngeloStructLifetimeTest, never_zero_stable_and_distinct)
{
  int a = 0, b = 0;
  const uint32_t first = struct_lifetime_number(&a);
  EXPECT_NE(first, 0u);
  EXPECT_EQ(struct_lifetime_number(&a), first) << "the same struct keeps its number";
  EXPECT_NE(struct_lifetime_number(&b), first) << "another struct has another";
  EXPECT_EQ(struct_lifetime_number(nullptr), 0u);
  struct_lifetime_forget(&a);
  struct_lifetime_forget(&b);
}

TEST_F(AngeloStructLifetimeTest, a_struct_made_at_a_freed_ones_address_takes_a_new_number)
{
  int place = 0;
  const uint32_t before = struct_lifetime_number(&place);
  struct_lifetime_forget(&place); /* Freed; the next struct here is another one. */
  const uint32_t after = struct_lifetime_number(&place);
  EXPECT_NE(before, after);
  EXPECT_GT(after, before) << "never given twice";
  struct_lifetime_forget(&place);
}

TEST_F(AngeloStructLifetimeTest, a_freed_space_list_forgets_its_spaces)
{
  ListBaseT<SpaceLink> spaces = {nullptr, nullptr};
  SpaceLink *space = MEM_new<SpaceLink>(__func__); /* As editors make spaces; the list free releases it. */
  BLI_addtail(&spaces, space);
  const int64_t before = struct_lifetime_count();
  EXPECT_NE(struct_lifetime_number(space), 0u);
  EXPECT_EQ(struct_lifetime_count(), before + 1);
  BKE_spacedata_freelist(&spaces);
  EXPECT_EQ(struct_lifetime_count(), before) << "BKE_spacedata_freelist drops the number with the space";
}

TEST_F(AngeloStructLifetimeTest, a_freed_modifier_forgets_its_number)
{
  BKE_modifier_init();
  ModifierData *modifier = BKE_modifier_new(eModifierType_Subsurf);
  const int64_t before = struct_lifetime_count();
  const uint32_t number = struct_lifetime_number(modifier);
  EXPECT_NE(number, 0u);
  BKE_modifier_free(modifier);
  EXPECT_EQ(struct_lifetime_count(), before);
  ModifierData *next = BKE_modifier_new(eModifierType_Subsurf); /* Often at the freed one's address. */
  EXPECT_NE(struct_lifetime_number(next), number);
  BKE_modifier_free(next);
  EXPECT_EQ(struct_lifetime_count(), before);
}

TEST_F(AngeloStructLifetimeTest, frees_on_other_threads_while_numbers_are_read)
{
  /* Evaluated objects' modifiers are freed on depsgraph threads: the table stays consistent. */
  std::vector<int> places(256);
  for (int &place : places) {
    struct_lifetime_number(&place);
  }
  const int64_t before = struct_lifetime_count();
  std::vector<std::thread> threads;
  for (int t = 0; t < 4; t++) {
    threads.emplace_back([&, t]() {
      for (int i = t; i < int(places.size()); i += 4) {
        struct_lifetime_forget(&places[i]);
      }
    });
  }
  int other = 0;
  for (int i = 0; i < 1000; i++) {
    struct_lifetime_number(&other);
  }
  for (std::thread &thread : threads) {
    thread.join();
  }
  struct_lifetime_forget(&other);
  EXPECT_EQ(struct_lifetime_count(), before - int64_t(places.size()));
}

}  // namespace blender::bke::tests
