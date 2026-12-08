/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * The authority's keyboard (`bpy_angelo_guard_authority_keys.cc`), with the clock in the test's
 * hands: whose focus a surface reports, and when an activation key mints its ticket. Split from
 * the core's tests (500-line rule) in 2.2.0.
 */

#include "testing/testing.h"

#include <optional>

#include "bpy_angelo_guard_authority_core.hh"

namespace blender::angelo_guard::tests {

static constexpr WindowKey W = 0x1000;

static RegionSpec approve(int x = 100, int y = 100, const char *digest = "d1")
{
  RegionSpec region;
  region.x = x;
  region.y = y;
  region.width = 80;
  region.height = 24;
  region.idname = "angelo.approve";
  region.digest = digest;
  return region;
}

class KeyTest : public testing::Test {
 protected:
  Authority a;
  static constexpr int TAB = 100, RET = 101, SPACE = 102, PADENTER = 103, OTHER_KEY = 104,
                       RIGHT = 105, END = 106;
  void SetUp() override
  {
    KeyTypes types;
    types.tab = TAB;
    types.activate[0] = RET;
    types.activate[1] = SPACE;
    types.activate[2] = PADENTER;
    types.move[0] = RIGHT;
    types.move[1] = END;
    a.set_key_types(types);
  }
  /** The person's Tab, taken by `surface`'s key handler while the window manager dispatches it. */
  void tab(double t, const std::string &surface = "chat")
  {
    a.note_key(W, TAB, t);
    a.tab_dispatch(W, true);
    a.take_tab(W, surface, t);
    a.tab_dispatch(W, false);
  }
  /** `surface` draws one control per (idname, digest) at `t`, one row each. */
  void draw(const std::string &surface,
            std::initializer_list<std::pair<const char *, const char *>> controls,
            double t,
            bool shield = true)
  {
    std::vector<RegionSpec> regions;
    int y = 100;
    for (const auto &[idname, digest] : controls) {
      RegionSpec region = approve(100, y, digest);
      region.idname = idname;
      region.shield = shield;
      regions.push_back(region);
      y += 40;
    }
    a.set_regions(W, surface, regions, t);
  }
};

/* The coordinator's keyboard ruling (2026-11-16): keyboard grants keep what 1.x could do, inside a
 * popover or list the person opened. Its focus is theirs; an arrow or End on it (the effort
 * slider) and Return on its cursor row mint the focus's ticket after the shield. */
TEST_F(KeyTest, AMovementKeyInAPopoverThePersonOpenedMintsItsFocusTicket)
{
  draw("chat:1", {{"canvas.popup_slider", "s"}, {"canvas.popup_select_model", "row2"}}, 0.0);
  a.open_surface(W, "chat:1");
  /* A slider: moving is its action (SHOULD 4 of the review of 9c8b4e57077). */
  EXPECT_TRUE(a.focus(W, "chat:1", "canvas.popup_slider", "s", 1.0, true)) << "the person's focus";
  a.note_key(W, RIGHT, 1.5);
  EXPECT_FALSE(a.take("canvas.popup_slider", "s", 1.5)) << "within the shield since focus arrived";
  a.note_key(W, END, 1.0 + SHIELD_SECONDS + 0.05);
  EXPECT_TRUE(a.take("canvas.popup_slider", "s", 2.1));
  EXPECT_TRUE(a.focus(W, "chat:1", "canvas.popup_select_model", "row2", 3.0)) << "cursor moved";
  a.note_key(W, RET, 3.0 + SHIELD_SECONDS + 0.05);
  EXPECT_TRUE(a.take("canvas.popup_select_model", "row2", 4.1));
}

TEST_F(KeyTest, APopoverThePersonDidNotOpenCountsNothing)
{
  EXPECT_FALSE(a.focus(W, "chat:1", "canvas.popup_slider", "s", 1.0)) << "code opened it";
  a.note_key(W, RIGHT, 3.0);
  EXPECT_FALSE(a.take("canvas.popup_slider", "s", 3.0));
  a.open_surface(W, "chat:2");
  EXPECT_FALSE(a.focus(W, "chat:1", "canvas.popup_slider", "s", 4.0)) << "another popover";
  draw("chat:1", {{"canvas.approve", "d1"}}, 0.0);
  tab(5.0, "chat:1");
  ASSERT_TRUE(a.focus(W, "chat:1", "canvas.approve", "d1", 5.1)) << "Tab-moved focus elsewhere";
  a.note_key(W, RIGHT, 5.1 + SHIELD_SECONDS + 0.05);
  EXPECT_FALSE(a.take("canvas.approve", "d1", 6.2)) << "arrows act only in the opened popover";
}

TEST_F(KeyTest, ClosingThePopoverOrAnAgentRunEndsIt)
{
  draw("chat:1", {{"canvas.popup_slider", "s"}}, 0.0);
  a.open_surface(W, "chat:1");
  ASSERT_TRUE(a.focus(W, "chat:1", "canvas.popup_slider", "s", 1.0, true));
  a.close_surface(W, "chat:2");
  a.note_key(W, RIGHT, 1.0 + SHIELD_SECONDS + 0.05);
  EXPECT_TRUE(a.take("canvas.popup_slider", "s", 2.1)) << "another surface's close: nothing";
  a.close_surface(W, "chat:1");
  a.note_key(W, RIGHT, 3.0);
  EXPECT_FALSE(a.take("canvas.popup_slider", "s", 3.0)) << "closed: its focus went with it";
  EXPECT_FALSE(a.focus(W, "chat:1", "canvas.popup_slider", "s", 4.0));

  a.open_surface(W, "chat:1");
  ASSERT_TRUE(a.focus(W, "chat:1", "canvas.popup_slider", "s", 5.0, true));
  a.note_agent_run();
  a.note_key(W, RIGHT, 5.0 + SHIELD_SECONDS + 0.05);
  EXPECT_FALSE(a.take("canvas.popup_slider", "s", 6.1)) << "opened before the script";
  EXPECT_FALSE(a.focus(W, "chat:1", "canvas.popup_slider", "s", 7.0));
}

/** Each surface reports its own focus as it draws: another surface's redraw with nothing focused
 * leaves the chat's Tab focus the person's (test_blender_connect_hero on Linux: the showcase drawn
 * beside the chat cleared it, and the person's Return was refused). Only the surface that holds
 * the focus clears it. */
TEST_F(KeyTest, AnotherSurfaceDrawnWithNoFocusLeavesTheFocusAlone)
{
  draw("chat:1", {{"canvas.welcome_connect", "c"}}, 0.0);
  tab(1.0, "chat:1");
  ASSERT_TRUE(a.focus(W, "chat:1", "canvas.welcome_connect", "c", 1.1));
  EXPECT_FALSE(a.focus(W, "hero", "", "", 1.5)) << "nothing is focused there";
  EXPECT_TRUE(a.focus(W, "chat:1", "canvas.welcome_connect", "c", 1.6)) << "a redraw: it stands";
  a.note_key(W, RET, 1.1 + SHIELD_SECONDS + 0.05);
  EXPECT_TRUE(a.take("canvas.welcome_connect", "c", 2.2));
  EXPECT_FALSE(a.focus(W, "chat:1", "", "", 3.0)) << "the chat's own report of no focus";
  EXPECT_FALSE(a.focus(W, "chat:1", "canvas.welcome_connect", "c", 3.1))
      << "cleared: code can't bring it back";
}

TEST_F(KeyTest, TabThenReturnAfterTheShieldMintsItsTicket)
{
  draw("chat", {{"canvas.approve", "d1"}}, 1.0);
  tab(1.0);
  EXPECT_TRUE(a.focus(W, "chat", "canvas.approve", "d1", 1.1));
  a.note_key(W, RET, 1.5);
  EXPECT_FALSE(a.take("canvas.approve", "d1", 1.5))
      << "Return before the shield since it was shown";
  a.note_key(W, RET, 1.1 + SHIELD_SECONDS + 0.05);
  EXPECT_TRUE(a.take("canvas.approve", "d1", 2.2));
  for (const int key : {SPACE, PADENTER}) {
    a.note_key(W, key, 3.0);
    EXPECT_TRUE(a.take("canvas.approve", "d1", 3.0)) << key;
  }
  a.note_key(W, OTHER_KEY, 3.1);
  EXPECT_FALSE(a.take("canvas.approve", "d1", 3.1)) << "only an activation key";
}

/* 2.2.0 (defects-210's Tab reach GUI proof): Tab, then Return on a control long on screen landed
 * on nothing, because the shield ran from the Tab; the person pressed again. Like a click after
 * their move onto it, the person's key grants once the control has been on screen for the shield.
 */
TEST_F(KeyTest, TabThenReturnOnAControlLongOnScreenGrantsAtOnce)
{
  RegionSpec go = approve();
  go.idname = "canvas.plan_go";
  a.set_regions(W, "chat", {go}, 0.0);
  tab(5.0);
  ASSERT_TRUE(a.focus(W, "chat", "canvas.plan_go", "d1", 5.05));
  a.note_key(W, RET, 5.2);
  EXPECT_TRUE(a.take("canvas.plan_go", "d1", 5.2))
      << "on screen for five seconds: the first Return";
  EXPECT_FALSE(a.take_unarmed("canvas.plan_go", "d1", 5.2).has_value()) << "nothing to hint";
}

/* A control that just came into view (a card streamed in, a Tab that scrolled it in) still waits
 * the shield, from when it was shown; a key sooner is the person's unarmed press there: a hint. */
TEST_F(KeyTest, ReturnOnAControlJustShownWaitsItsShieldAndLeavesAHint)
{
  RegionSpec go = approve(100, 100, "d2");
  go.idname = "canvas.plan_go";
  tab(5.0);
  a.set_regions(W, "chat", {go}, 5.0);
  ASSERT_TRUE(a.focus(W, "chat", "canvas.plan_go", "d2", 5.05));
  a.note_key(W, RET, 5.3);
  EXPECT_FALSE(a.take("canvas.plan_go", "d2", 5.3)) << "shown 0.3 s ago";
  const std::optional<Authority::Unarmed> hint = a.take_unarmed("canvas.plan_go", "d2", 5.3);
  ASSERT_TRUE(hint.has_value());
  EXPECT_TRUE(hint->key);
  EXPECT_EQ(hint->x, 100);
  EXPECT_EQ(hint->width, 80);
  a.note_key(W, RET, 5.0 + SHIELD_SECONDS + 0.05);
  EXPECT_TRUE(a.take("canvas.plan_go", "d2", 6.1)) << "pressed again once it has been on screen";
}

/* The break-it review of 98423469593 (M1): a control without a shield (a menu's choice, a paid
 * studio Generate, an AI Providers row) waits ARM_SECONDS after it was shown, as a click there
 * needs a move into it that long after; a key sooner is the person's unarmed press there (the
 * hint). */
TEST_F(KeyTest, ReturnOnAControlWithoutAShieldWaitsItsArmDelay)
{
  RegionSpec row = approve(100, 100, "r1");
  row.idname = "canvas.history";
  row.shield = false;
  tab(5.0);
  a.set_regions(W, "chat", {row}, 5.0);
  ASSERT_TRUE(a.focus(W, "chat", "canvas.history", "r1", 5.02));
  a.note_key(W, RET, 5.03);
  EXPECT_FALSE(a.take("canvas.history", "r1", 5.03)) << "30 ms after it was drawn";
  const std::optional<Authority::Unarmed> hint = a.take_unarmed("canvas.history", "r1", 5.03);
  ASSERT_TRUE(hint.has_value());
  EXPECT_TRUE(hint->key);
  a.note_key(W, RET, 5.0 + ARM_SECONDS + 0.05);
  EXPECT_TRUE(a.take("canvas.history", "r1", 5.4));
}

/* A region drawn in a frame not presented yet is not on screen: no key on it passes, shield or
 * not. */
TEST_F(KeyTest, ReturnOnAControlNotYetOnScreenTakesNothing)
{
  a.note_presented(W, 4.9); /* The window shows frames; the next one holds the control. */
  RegionSpec row = approve(100, 100, "r2");
  row.idname = "canvas.history";
  row.shield = false;
  tab(5.0);
  a.set_regions(W, "chat", {row}, 5.0);
  ASSERT_TRUE(a.focus(W, "chat", "canvas.history", "r2", 5.01));
  a.note_key(W, RET, 5.0 + ARM_SECONDS + 0.05);
  EXPECT_FALSE(a.take("canvas.history", "r2", 5.4)) << "drawn, never presented";
}

/* The review's S3: a key reads shown times only after the window's own focus change restarted
 * them. */
TEST_F(KeyTest, AWindowBroughtBackShowsItsControlsAgainBeforeAKey)
{
  RegionSpec go = approve();
  go.idname = "canvas.plan_go";
  a.set_regions(W, "chat", {go}, 0.0);
  tab(5.0);
  ASSERT_TRUE(a.focus(W, "chat", "canvas.plan_go", "d1", 5.05));
  a.note_deactivate(W, 5.1);
  a.note_activate(W, 5.2);
  tab(5.3);
  ASSERT_TRUE(a.focus(W, "chat", "canvas.plan_go", "d1", 5.35));
  a.note_key(W, RET, 5.4);
  EXPECT_FALSE(a.take("canvas.plan_go", "d1", 5.4)) << "shown again from the activation";
}

/* The review's N1: a control under a temporary region (a tooltip, a menu) takes no key, as no
 * press there counts. */
TEST_F(KeyTest, ACoveredControlTakesNoKey)
{
  RegionSpec go = approve();
  go.idname = "canvas.plan_go";
  a.set_regions(W, "chat", {go}, 0.0);
  a.set_cover(W, 1, 120, 95, 60, 40, 4.0);
  tab(5.0);
  ASSERT_TRUE(a.focus(W, "chat", "canvas.plan_go", "d1", 5.05));
  a.note_key(W, RET, 5.2);
  EXPECT_FALSE(a.take("canvas.plan_go", "d1", 5.2));
}

/* Focus code moved there never grants, however long the control has been on screen. */
TEST_F(KeyTest, ALongShownControlCodeFocusedStillTakesNoKey)
{
  RegionSpec go = approve();
  go.idname = "canvas.plan_go";
  a.set_regions(W, "chat", {go}, 0.0);
  EXPECT_FALSE(a.focus(W, "chat", "canvas.plan_go", "d1", 5.0)) << "no Tab, no press";
  a.note_key(W, RET, 5.1);
  EXPECT_FALSE(a.take("canvas.plan_go", "d1", 5.1));
  EXPECT_FALSE(a.take_unarmed("canvas.plan_go", "d1", 5.1).has_value());
}

TEST_F(KeyTest, FocusSetByCodeIsNotThePersonsAndClearsFocus)
{
  EXPECT_FALSE(a.focus(W, "chat", "canvas.approve", "d1", 1.0))
      << "no Tab, no press: code moved it";
  a.note_key(W, RET, 3.0);
  EXPECT_FALSE(a.take("canvas.approve", "d1", 3.0));
  tab(4.0);
  EXPECT_FALSE(a.focus(W, "chat", "canvas.approve", "d1", 4.0 + FOCUS_SECONDS + 0.1))
      << "a report long after the Tab is code's";
}

/* The review's SHOULD (4): an arrow mints only where moving is the action (a slider), never for a
 * list's cursor row (Return acts there). SHOULD (3): focus the person's own key just moved in
 * their popover is theirs at once, so Down, Down, Return within a second grants; focus that
 * arrived any other way waits the shield. NIT: another surface's control of the same digest is a
 * new focus. */
TEST_F(KeyTest, AnArrowMintsOnlyForAMovingControl)
{
  draw("chat:1", {{"canvas.popup_select_model", "row1"}, {"canvas.popup_slider", "s"}}, 0.0);
  a.open_surface(W, "chat:1");
  ASSERT_TRUE(a.focus(W, "chat:1", "canvas.popup_select_model", "row1", 1.0));
  a.note_key(W, RIGHT, 1.0 + SHIELD_SECONDS + 0.05);
  EXPECT_FALSE(a.take("canvas.popup_select_model", "row1", 2.1)) << "a row: Return acts";
  ASSERT_TRUE(a.focus(W, "chat:1", "canvas.popup_slider", "s", 3.0, true));
  a.note_key(W, RIGHT, 3.0 + SHIELD_SECONDS + 0.05);
  EXPECT_TRUE(a.take("canvas.popup_slider", "s", 4.1)) << "a slider: the arrow is the action";
}

TEST_F(KeyTest, FocusThePersonsKeyMovedInTheirPopoverIsTheirsAtOnce)
{
  draw("chat:1",
       {{"canvas.popup_select_model", "row1"},
        {"canvas.popup_select_model", "row2"},
        {"canvas.popup_select_model", "row3"},
        {"canvas.popup_select_model", "row4"}},
       0.0);
  a.open_surface(W, "chat:1");
  ASSERT_TRUE(a.focus(W, "chat:1", "canvas.popup_select_model", "row1", 1.0));
  a.note_key(W, END, 1.1); /* Down… */
  ASSERT_TRUE(a.focus(W, "chat:1", "canvas.popup_select_model", "row2", 1.15));
  a.note_key(W, END, 1.2); /* …Down… */
  ASSERT_TRUE(a.focus(W, "chat:1", "canvas.popup_select_model", "row3", 1.25));
  a.note_key(W, RET, 1.3); /* …Return, well within a second. */
  EXPECT_TRUE(a.take("canvas.popup_select_model", "row3", 1.3));
  ASSERT_TRUE(a.focus(W, "chat:1", "canvas.popup_select_model", "row4", 3.0)) << "moved, no key";
  a.note_key(W, RET, 3.1);
  EXPECT_FALSE(a.take("canvas.popup_select_model", "row4", 3.1)) << "not moved by a key";
}

/* Arrow-key navigation inside an opened popover (+ > This chat) still respects a newly shown
 * shielded control's on-screen delay (Revise plan, Stop planning), and never activates an
 * unpresented frame; once the control has been visible for SHIELD_SECONDS, arrow + Return grants.
 */
TEST_F(KeyTest, ArrowKeyOnNewlyShownShieldedRowWaitsTheShield)
{
  a.open_surface(W, "chat:1");
  draw("chat:1",
       {{"canvas.plan_chip_revise", "call-plan"}, {"canvas.plan_chip_stop", "planning-c1"}},
       5.0,
       true);
  double t = 5.1;
  for (const auto &[idname, digest] :
       std::initializer_list<std::pair<const char *, const char *>>{
           {"canvas.plan_chip_revise", "call-plan"},
           {"canvas.plan_chip_stop", "planning-c1"}})
  {
    a.note_key(W, END, t);
    ASSERT_TRUE(a.focus(W, "chat:1", idname, digest, t + 0.05));
    a.note_key(W, RET, t + 0.2);
    EXPECT_FALSE(a.take(idname, digest, t + 0.2)) << idname << ": shown within SHIELD_SECONDS";
    const std::optional<Authority::Unarmed> hint = a.take_unarmed(idname, digest, t + 0.2);
    ASSERT_TRUE(hint.has_value()) << idname << ": quiet hint recorded for early Return";
    EXPECT_TRUE(hint->key);
    t += 0.3;
  }
  a.note_key(W, RET, 5.0 + SHIELD_SECONDS + 0.05);
  EXPECT_TRUE(a.take("canvas.plan_chip_stop", "planning-c1", 6.1))
      << "Return grants once on screen for SHIELD_SECONDS";
  a.note_key(W, END, 6.2);
  ASSERT_TRUE(a.focus(W, "chat:1", "canvas.plan_chip_revise", "call-plan", 6.25));
  a.note_key(W, RET, 6.3);
  EXPECT_TRUE(a.take("canvas.plan_chip_revise", "call-plan", 6.3))
      << "arrowing onto a row already shown for SHIELD_SECONDS grants at once";
}

/* Arrow-key selection in Select model grants immediately on a newly revealed, presented unshielded
 * row (within ARM_SECONDS of presentation), while still rejecting an unpresented frame and
 * code-moved focus. */
TEST_F(KeyTest, ArrowKeyOnNewlyPresentedUnshieldedModelRowGrantsAtOnceAndRejectsUnpresented)
{
  a.note_presented(W, 4.9);
  a.open_surface(W, "chat:1");
  draw("chat:1",
       {{"canvas.popup_select_model", "row_below"}, {"canvas.popup_select_model", "row_rebuild"}},
       5.0,
       false);
  a.note_key(W, END, 5.05);
  ASSERT_TRUE(a.focus(W, "chat:1", "canvas.popup_select_model", "row_below", 5.08));
  a.note_key(W, RET, 5.12);
  EXPECT_FALSE(a.take("canvas.popup_select_model", "row_below", 5.12))
      << "drawn in an unpresented frame";
  a.note_presented(W, 5.15);
  a.note_key(W, RET, 5.20); /* 50 ms after presentation, well within ARM_SECONDS (300 ms). */
  EXPECT_TRUE(a.take("canvas.popup_select_model", "row_below", 5.20))
      << "arrow-focused unshielded row grants immediately once presented";
  /* A code-moved cursor onto another newly presented unshielded row still waits the shield. */
  ASSERT_TRUE(a.focus(W, "chat:1", "canvas.popup_select_model", "row_rebuild", 5.25));
  a.note_key(W, RET, 5.30);
  EXPECT_FALSE(a.take("canvas.popup_select_model", "row_rebuild", 5.30))
      << "code-moved focus still waits SHIELD_SECONDS";
}

TEST_F(KeyTest, ArrowKeyOnUnpresentedShieldedRowNeverGrants)
{
  a.note_presented(W, 4.9);
  a.open_surface(W, "chat:1");
  draw("chat:1", {{"canvas.plan_chip_revise", "call-unseen"}}, 5.0, true);
  a.note_key(W, END, 5.1);
  ASSERT_TRUE(a.focus(W, "chat:1", "canvas.plan_chip_revise", "call-unseen", 5.15));
  a.note_key(W, RET, 5.0 + SHIELD_SECONDS + 0.5);
  EXPECT_FALSE(a.take("canvas.plan_chip_revise", "call-unseen", 6.5))
      << "drawn in an unpresented frame";
  a.note_presented(W, 6.6);
  a.note_key(W, RET, 6.9);
  EXPECT_FALSE(a.take("canvas.plan_chip_revise", "call-unseen", 6.9))
      << "presented only 0.3 s ago";
  a.note_key(W, RET, 6.6 + SHIELD_SECONDS + 0.05);
  EXPECT_TRUE(a.take("canvas.plan_chip_revise", "call-unseen", 7.7));
}

TEST_F(KeyTest, TheSameDigestOnAnotherSurfaceIsANewFocus)
{
  tab(1.0, "chat:1");
  ASSERT_TRUE(a.focus(W, "chat:1", "canvas.approve", "d1", 1.1));
  EXPECT_FALSE(a.focus(W, "chat:2", "canvas.approve", "d1", 5.0)) << "not the same focus";
}

/* The Fusion break-it review (2026-11-15, N4): an agent script that runs right after the person's
 * Tab or press can change the draw state a surface reports focus from; the next report, inside
 * FOCUS_SECONDS, would be taken as the person's. A script's run voids every Tab, press and focus
 * before it. */
TEST_F(KeyTest, AnAgentRunVoidsTheTabAndPressBeforeIt)
{
  tab(1.0);
  a.note_agent_run();
  EXPECT_FALSE(a.focus(W, "chat", "canvas.approve", "d1", 1.1))
      << "reported after a script, not the person's";
  a.note_key(W, RET, 1.1 + SHIELD_SECONDS + 0.05);
  EXPECT_FALSE(a.take("canvas.approve", "d1", 2.2));

  std::vector<RegionSpec> regions(1);
  regions[0] = {0, 0, 100, 40, "canvas.approve", "d1", false};
  ASSERT_TRUE(a.set_regions(W, "chat", regions, 3.0));
  a.note_move(W, 50, 60, 3.0);
  a.note_move(W, 10, 10, 3.0 + ARM_SECONDS + 0.05); /* The person's hand reaches it. */
  a.note_press(W, 10, 10, 3.4);
  ASSERT_TRUE(a.take("canvas.approve", "d1", 3.4))
      << "the press's own ticket, bound to its control";
  a.note_agent_run();
  EXPECT_FALSE(a.focus(W, "chat", "canvas.approve", "d1", 3.5))
      << "the press came before the script";

  tab(5.0);
  ASSERT_TRUE(a.focus(W, "chat", "canvas.approve", "d1", 5.1));
  a.note_agent_run();
  a.note_key(W, RET, 5.1 + SHIELD_SECONDS + 0.05);
  EXPECT_FALSE(a.take("canvas.approve", "d1", 6.2))
      << "a focus the person had before the script is gone";

  tab(7.0);
  EXPECT_TRUE(a.focus(W, "chat", "canvas.approve", "d1", 7.1))
      << "a Tab after the script is the person's";
}

TEST_F(KeyTest, TheSameFocusReportedAgainStands)
{
  draw("chat", {{"canvas.approve", "d1"}}, 0.0);
  tab(1.0);
  ASSERT_TRUE(a.focus(W, "chat", "canvas.approve", "d1", 1.1));
  EXPECT_TRUE(a.focus(W, "chat", "canvas.approve", "d1", 5.0)) << "a redraw reports it again";
  a.note_key(W, RET, 5.1);
  EXPECT_TRUE(a.take("canvas.approve", "d1", 5.1));
  EXPECT_FALSE(a.focus(W, "chat", "canvas.decline", "d1", 6.0))
      << "moved by code to another control";
}

TEST_F(KeyTest, APressInsideTheControlGivesItFocus)
{
  a.set_regions(W, "chat", {approve()}, 0.0);
  a.note_press(
      W, 140, 110, 0.5); /* Within its shield: mints nothing, but the person pressed there. */
  EXPECT_TRUE(a.focus(W, "chat", "angelo.approve", "d1", 0.6));
  a.note_press(
      W, 10, 10, 2.0); /* Elsewhere: the surface's click ends keyboard focus (canvas_controls). */
  a.focus(W, "chat", "", "", 2.05);
  EXPECT_FALSE(a.focus(W, "chat", "angelo.approve", "d1", 2.1)) << "the press was not on it";
}

/* The break-it review of c846441acc8 (SA): a Tab counts only for the surface whose key handler
 * took it while the window manager dispatched it. The 3D view's Edit Mode Tab is no surface's; a
 * Tab another surface took moves no other surface's focus; nothing can claim a Tab outside one. */
TEST_F(KeyTest, ATabNoSurfaceTookMovesNoFocus)
{
  draw("chat", {{"canvas.approve", "d1"}}, 0.0);
  a.note_key(W, TAB, 5.0); /* The 3D view's key map took it: no surface's handler said so. */
  EXPECT_FALSE(a.focus(W, "chat", "canvas.approve", "d1", 5.1)) << "a redraw right after it";
  a.note_key(W, RET, 5.2);
  EXPECT_FALSE(a.take("canvas.approve", "d1", 5.2));
}

TEST_F(KeyTest, ATabAnotherSurfaceTookCountsOnlyThere)
{
  draw("chat", {{"canvas.approve", "d1"}}, 0.0);
  draw("studio", {{"studio.generate", "g"}}, 0.0, false);
  tab(5.0, "studio");
  EXPECT_FALSE(a.focus(W, "chat", "canvas.approve", "d1", 5.1)) << "Studio's Tab";
  EXPECT_TRUE(a.focus(W, "studio", "studio.generate", "g", 5.15));
  a.note_key(W, RET, 5.2);
  EXPECT_TRUE(a.take("studio.generate", "g", 5.2)) << "its own control, long on screen";
}

TEST_F(KeyTest, NoSurfaceClaimsATabOutsideItsDispatch)
{
  draw("chat", {{"canvas.approve", "d1"}}, 0.0);
  a.note_key(W, TAB, 5.0);
  EXPECT_FALSE(a.take_tab(W, "chat", 5.05)) << "no modal is handling a Tab now";
  EXPECT_FALSE(a.focus(W, "chat", "canvas.approve", "d1", 5.1));
}

/* SA's case 1: a cursor row an opened popover's rebuild moved (models loading) is not the person's
 * hand: it waits the shield from when it arrived, however long the row has been on screen. */
TEST_F(KeyTest, ACursorAnOpenedPopoverMovedWaitsFromWhenItArrived)
{
  draw("chat:1",
       {{"canvas.popup_select_model", "row1"}, {"canvas.popup_select_model", "row2"}},
       0.0);
  a.open_surface(W, "chat:1");
  ASSERT_TRUE(a.focus(W, "chat:1", "canvas.popup_select_model", "row2", 3.0))
      << "moved by a rebuild";
  a.note_key(W, RET, 3.4);
  EXPECT_FALSE(a.take("canvas.popup_select_model", "row2", 3.4)) << "0.4 s after it arrived";
  a.note_key(W, RET, 3.0 + SHIELD_SECONDS + 0.05);
  EXPECT_TRUE(a.take("canvas.popup_select_model", "row2", 4.1));
}

/* N-a: a focus whose control is not drawn now takes no key, whenever it arrived. */
TEST_F(KeyTest, NoTicketForAFocusWhoseControlIsNotDrawn)
{
  tab(1.0);
  ASSERT_TRUE(a.focus(W, "chat", "canvas.approve", "gone", 1.1));
  a.note_key(W, RET, 3.0);
  EXPECT_FALSE(a.take("canvas.approve", "gone", 3.0));
}

/* The review of 395860caf94, S1: a Tab inside a popover the person opened (the + menu's cursor) is
 * the chat's own, so Tab, then Return on a row long on screen grants at once. */
TEST_F(KeyTest, ATabInAnOpenPopoverThenReturnOnALongShownRowGrantsAtOnce)
{
  draw("chat:1", {{"canvas.add_row", "r1"}, {"canvas.add_row", "r2"}}, 0.0);
  a.open_surface(W, "chat:1");
  tab(5.0, "chat:1");
  ASSERT_TRUE(a.focus(W, "chat:1", "canvas.add_row", "r2", 5.05));
  a.note_key(W, RET, 5.15);
  EXPECT_TRUE(a.take("canvas.add_row", "r2", 5.15));
}

/* N2: a Tab explains one focus change; a code move right after it (a list rebuilt under its
 * cursor) is code's, on a surface the person did not open... */
TEST_F(KeyTest, ACodeMoveRightAfterATabIsNotThePersons)
{
  draw("chat", {{"canvas.approve", "d1"}, {"canvas.approve", "d2"}}, 0.0);
  tab(5.0);
  ASSERT_TRUE(a.focus(W, "chat", "canvas.approve", "d1", 5.05)) << "the Tab's own move";
  EXPECT_FALSE(a.focus(W, "chat", "canvas.approve", "d2", 5.2)) << "the next change, 0.2 s later";
  a.note_key(W, RET, 5.3);
  EXPECT_FALSE(a.take("canvas.approve", "d2", 5.3));
}

/* ...and in an opened popover it waits the shield from when it arrived, as any code move there. */
TEST_F(KeyTest, ACodeMoveRightAfterAMoveKeyWaitsTheShield)
{
  draw("chat:1",
       {{"canvas.popup_select_model", "row1"},
        {"canvas.popup_select_model", "row2"},
        {"canvas.popup_select_model", "row3"}},
       0.0);
  a.open_surface(W, "chat:1");
  ASSERT_TRUE(a.focus(W, "chat:1", "canvas.popup_select_model", "row1", 4.0));
  a.note_key(W, END, 5.0);
  ASSERT_TRUE(a.focus(W, "chat:1", "canvas.popup_select_model", "row2", 5.05)) << "the key's move";
  ASSERT_TRUE(a.focus(W, "chat:1", "canvas.popup_select_model", "row3", 5.2)) << "a rebuild's";
  a.note_key(W, RET, 5.3);
  EXPECT_FALSE(a.take("canvas.popup_select_model", "row3", 5.3)) << "0.1 s after it arrived";
  a.note_key(W, RET, 5.2 + SHIELD_SECONDS + 0.05);
  EXPECT_TRUE(a.take("canvas.popup_select_model", "row3", 6.3));
}

TEST_F(KeyTest, LosingFocusOrAnotherReportEndsIt)
{
  tab(1.0);
  ASSERT_TRUE(a.focus(W, "chat", "canvas.approve", "d1", 1.1));
  a.note_deactivate(W, 1.2);
  a.note_key(W, RET, 3.0);
  EXPECT_FALSE(a.take("canvas.approve", "d1", 3.0)) << "the window lost focus";
  tab(4.0);
  ASSERT_TRUE(a.focus(W, "chat", "canvas.approve", "d1", 4.1));
  a.focus(W, "chat", "", "", 4.2); /* Code clears it. */
  a.note_key(W, RET, 6.0);
  EXPECT_FALSE(a.take("canvas.approve", "d1", 6.0));
}

}  // namespace blender::angelo_guard::tests
