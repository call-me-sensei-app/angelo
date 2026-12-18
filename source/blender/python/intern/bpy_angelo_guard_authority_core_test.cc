/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * The authority's tickets and ledger (`bpy_angelo_guard_authority_core.hh`), with the clock in the
 * test's hands. The window manager's calls (`note_*`) and the Python module are covered by the
 * background and GUI suites (`test_blender_guard_authority*`); here is everything they rely on.
 */

#include "testing/testing.h"

#include <limits>
#include <thread>

#include "bpy_angelo_guard_authority_core.hh"
#include "bpy_angelo_guard_authority_test_fixture.hh"

namespace blender::angelo_guard::tests {

/* The fixture (W, OTHER, approve, AuthorityTest): bpy_angelo_guard_authority_test_fixture.hh. */

TEST_F(AuthorityTest, AnAimedPressMintsOneTicketForItsOwnIdnameAndDigest)
{
  arm();
  EXPECT_TRUE(a.note_press(W, 140, 110, 1.2));
  EXPECT_FALSE(a.take("angelo.approve", "other", 1.3));
  EXPECT_FALSE(a.take("angelo.external_app_connect", "d1", 1.3));
  EXPECT_TRUE(a.take("angelo.approve", "d1", 1.3));
  EXPECT_FALSE(a.take("angelo.approve", "d1", 1.3)) << "single use";
}

/* The 2.0.0 break-it review's MUST: a pointer code put on a control (Window.cursor_warp, any warp)
 * never aims the person's next click there, shielded or not, until it moves out and back in. */
TEST_F(AuthorityTest, APointerCodePutOnAControlClicksNothingUntilItLeaves)
{
  RegionSpec plain = approve(300, 300, "d2");
  plain.idname = "studio.generate"; /* Unshielded: a plain press would mint. */
  a.set_regions(W, "chat", {approve()}, 0.0);
  a.set_regions(W, "studio", {plain}, 0.0);
  a.note_move(W, 10, 10, 0.5);
  a.note_warp(W, 140, 110, SHIELD_SECONDS + 0.5);
  a.note_move(W, 141, 111, SHIELD_SECONDS + 0.6); /* The person's nudge, still inside. */
  EXPECT_FALSE(a.note_press(W, 141, 111, SHIELD_SECONDS + 0.7)) << "shielded: warped into";
  a.note_warp(W, 340, 310, SHIELD_SECONDS + 0.8);
  EXPECT_FALSE(a.note_press(W, 340, 310, SHIELD_SECONDS + 0.9)) << "unshielded: warped into";
  a.note_move(W, 341, 311, SHIELD_SECONDS + 1.0);
  EXPECT_FALSE(a.note_press(W, 341, 311, SHIELD_SECONDS + 1.1)) << "a nudge inside is no way in";
  EXPECT_FALSE(a.take("studio.generate", "d2", SHIELD_SECONDS + 1.2));
  a.note_move(W, 500, 500, SHIELD_SECONDS + 1.3); /* Out, then in by the person's own move. */
  a.note_move(W, 340, 310, SHIELD_SECONDS + 1.4);
  EXPECT_TRUE(a.note_press(W, 340, 310, SHIELD_SECONDS + 1.5));
  a.note_move(W, 140, 90, SHIELD_SECONDS + 1.6);
  a.note_move(W, 140, 110, SHIELD_SECONDS + 1.7);
  EXPECT_TRUE(a.note_press(W, 140, 110, SHIELD_SECONDS + 1.8));
}

TEST_F(AuthorityTest, AControlDrawnUnderAPointerCodePutThereIsWarpedInto)
{
  a.note_move(W, 10, 10, 0.1);
  a.note_warp(W, 340, 310, 0.2);
  RegionSpec plain = approve(300, 300, "d2");
  plain.idname = "studio.generate";
  a.set_regions(W, "studio", {plain}, 0.3); /* Opened under it after the warp. */
  EXPECT_FALSE(a.note_press(W, 340, 310, SHIELD_SECONDS + 0.5));
  a.note_move(W, 341, 310, SHIELD_SECONDS + 0.6); /* A twitch inside it. */
  plain.digest = "d3";
  a.set_regions(W, "studio", {plain}, SHIELD_SECONDS + 0.7); /* Redrawn there with new values. */
  EXPECT_FALSE(a.note_press(W, 341, 310, 2 * SHIELD_SECONDS + 1.0)) << "the same trap, redrawn";
  a.note_move(W, 10, 10, 2 * SHIELD_SECONDS + 1.1);
  a.note_move(W, 341, 310, 2 * SHIELD_SECONDS + 1.2); /* Out and back in by the person. */
  EXPECT_TRUE(a.note_press(W, 341, 310, 2 * SHIELD_SECONDS + 1.3));
}

TEST_F(AuthorityTest, AGestureHoldLastsSecondsAndGoesOnFocusLossOrAnAgentRun)
{
  a.hold_gesture("canvas.popup_slider", "k1", 1.0);
  EXPECT_FALSE(a.peek("canvas.popup_slider", "k1", 1.0 + TICKET_SECONDS + 0.1)) << "seconds";
  a.hold_gesture("canvas.popup_slider", "k2", 2.0);
  a.note_deactivate(OTHER, 2.1);
  EXPECT_FALSE(a.peek("canvas.popup_slider", "k2", 2.2)) << "any window losing focus ends it";
  a.hold_gesture("canvas.popup_slider", "k3", 3.0);
  a.note_agent_run();
  EXPECT_FALSE(a.peek("canvas.popup_slider", "k3", 3.1)) << "an agent run ends it";
  a.mint("angelo.trusted_scripts", "dialog", 4.0, DIALOG_SECONDS);
  a.note_deactivate(W, 4.1);
  EXPECT_TRUE(a.peek("angelo.trusted_scripts", "dialog", 4.2)) << "a dialog's is no gesture's";
}

/** SHOULD 3 of the review of d3024be: a drag's hold lasts while the person's button is down. The
 * release's own step still takes it (C notes the release before the canvas handles it), and any
 * pointer move after with no button down ends it, so moves after a release the canvas missed grant
 * nothing. */
TEST_F(AuthorityTest, AGestureHoldEndsWithThePersonsButton)
{
  a.note_press(W, 10, 10, 1.0); /* The person's press (on a slider): the button is down. */
  a.hold_gesture("canvas.popup_slider", "k1", 1.0);
  a.note_move(W, 20, 10, 1.1);
  EXPECT_TRUE(a.peek("canvas.popup_slider", "k1", 1.1)) << "dragging: it stands";
  a.note_release(W, 1.2);
  EXPECT_TRUE(a.peek("canvas.popup_slider", "k1", 1.2)) << "the release's own step";
  a.note_move(W, 30, 10, 1.3);
  EXPECT_FALSE(a.peek("canvas.popup_slider", "k1", 1.3)) << "a move with no button down";
  a.hold_gesture("canvas.popup_slider", "k2", 2.0); /* Held with no button down at all. */
  a.note_move(W, 40, 10, 2.1);
  EXPECT_FALSE(a.peek("canvas.popup_slider", "k2", 2.1));
  a.mint("angelo.trusted_scripts", "dialog", 3.0, DIALOG_SECONDS);
  a.note_move(W, 50, 10, 3.1);
  EXPECT_TRUE(a.peek("angelo.trusted_scripts", "dialog", 3.2)) << "only a gesture's ends";
}

/** The reviewer's read of f5604750e18, (e): a dialog's held consent is the person's press for that
 * dialog, not for whatever an agent turn makes of it: any agent run ends it (a dialog left open
 * across a turn needs a fresh press), and it lasts what a confirm needs, a slow reader's too (the
 * read of 927cd1a81a4: agent changes end it, so the time only bounds an idle dialog), a file
 * browser's pick a few minutes. */
TEST_F(AuthorityTest, ADialogsHeldConsentEndsWithAnAgentRunAndLastsWhatAConfirmNeeds)
{
  EXPECT_GE(DIALOG_SECONDS, 120.0) << "a slow reader still confirms";
  EXPECT_LE(DIALOG_SECONDS, 180.0);
  EXPECT_LE(BROWSE_SECONDS, 300.0);
  a.mint("angelo.trusted_scripts", "ui", 0.0);
  ASSERT_TRUE(a.carry("angelo.trusted_scripts", "ui", "dialog:1", 0.1, false));
  a.note_agent_run();
  EXPECT_FALSE(a.peek("angelo.trusted_scripts", "dialog:1", 0.2)) << "an agent turn ended it";

  a.mint("angelo.trusted_scripts", "ui", 1.0);
  ASSERT_TRUE(a.carry("angelo.trusted_scripts", "ui", "dialog:2", 1.0, false));
  EXPECT_TRUE(a.peek("angelo.trusted_scripts", "dialog:2", 1.0 + DIALOG_SECONDS - 1.0));
  EXPECT_FALSE(a.peek("angelo.trusted_scripts", "dialog:2", 1.0 + DIALOG_SECONDS + 0.1));

  a.mint("angelo.godot_link_install", "ui", 2.0);
  ASSERT_TRUE(a.carry("angelo.godot_link_install", "ui", "dialog:3", 2.0, true)); /* A browser. */
  EXPECT_TRUE(a.peek("angelo.godot_link_install", "dialog:3", 2.0 + DIALOG_SECONDS + 1.0));
  EXPECT_FALSE(a.peek("angelo.godot_link_install", "dialog:3", 2.0 + BROWSE_SECONDS + 0.1));

  a.hold_dialog("angelo.flow_run", "dialog:4", 3.0, false); /* Held in the person's scope. */
  EXPECT_TRUE(a.peek("angelo.flow_run", "dialog:4", 3.1));
  a.note_agent_run();
  EXPECT_FALSE(a.peek("angelo.flow_run", "dialog:4", 3.2));
}

TEST_F(AuthorityTest, PropertyAndDeferredTicketsNeverGrantPersonScope)
{
  a.mint("prop.allow_local_cli", "ui", 1.0);
  a.hold_dialog("prop.allow_local_cli", "p1", 1.0, false);
  a.hold_dialog("deferred.external_addon", "d1", 1.0, false);
  EXPECT_FALSE(a.take_grant("prop.allow_local_cli", "ui", 1.1));
  EXPECT_FALSE(a.take_grant("prop.allow_local_cli", "p1", 1.1));
  EXPECT_FALSE(a.take_grant("deferred.external_addon", "d1", 1.1));
  EXPECT_TRUE(a.take("prop.allow_local_cli", "ui", 1.2)) << "refused take_grant leaves ticket";
  EXPECT_TRUE(a.take("prop.allow_local_cli", "p1", 1.2));
  EXPECT_TRUE(a.take("deferred.external_addon", "d1", 1.2));
  a.hold_dialog("prop.allow_local_cli", "p2", 2.0, false);
  a.hold_dialog("deferred.external_addon", "d2", 2.0, false);
  a.note_outside_work();
  EXPECT_FALSE(a.take("prop.allow_local_cli", "p2", 2.1));
  EXPECT_FALSE(a.take("deferred.external_addon", "d2", 2.1));
}

/** The review of a6edbf3, MUST: outside work landing (a generation's result, a job's end) ends a
 * dialog's held consent and a gesture's hold, and nothing else. The person's own move into a
 * control, and a press ticket they already minted, stay theirs: outside work synthesizes no input,
 * so a generation's results never keep the person from granting while it runs. */
TEST_F(AuthorityTest, OutsideWorkEndsHeldConsentButLeavesThePersonsInput)
{
  RegionSpec plain = approve(300, 300, "d2");
  plain.idname = "studio.generate";
  a.set_regions(W, "studio", {plain}, 0.0);
  a.note_move(W, 10, 10, 0.5);
  a.note_move(W, 340, 310, SHIELD_SECONDS + 1.0); /* The person's own move in. */
  a.hold_gesture("canvas.popup_slider", "k1", SHIELD_SECONDS + 1.0);
  a.mint("angelo.trusted_scripts", "ui", SHIELD_SECONDS + 1.0);
  ASSERT_TRUE(a.carry("angelo.trusted_scripts", "ui", "dialog:1", SHIELD_SECONDS + 1.0, false));
  a.mint("angelo.custom_model", "ui", SHIELD_SECONDS + 1.0);
  a.note_outside_work();
  EXPECT_FALSE(a.peek("canvas.popup_slider", "k1", SHIELD_SECONDS + 1.1)) << "a gesture's hold ends";
  EXPECT_FALSE(a.peek("angelo.trusted_scripts", "dialog:1", SHIELD_SECONDS + 1.1)) << "a dialog's";
  EXPECT_TRUE(a.peek("angelo.custom_model", "ui", SHIELD_SECONDS + 1.1)) << "a press stays theirs";
  EXPECT_TRUE(a.note_press(W, 340, 310, SHIELD_SECONDS + 1.2)) << "their move still counts";
  a.open_surface(W, "chat:1");
  a.note_outside_work();
  EXPECT_TRUE(a.focus(W, "chat:1", "angelo.pick", "x1", SHIELD_SECONDS + 1.3))
      << "a popover the person opened stays theirs";
  a.note_agent_run(); /* Agent code may have synthesized input: its run resets the person's state. */
  EXPECT_FALSE(a.focus(W, "chat:1", "angelo.pick", "x2", SHIELD_SECONDS + 1.4))
      << "after an agent run, it is no longer theirs";
}

TEST_F(AuthorityTest, NoTicketWithoutARegionAngeloDrew)
{
  /* A keymap item or a button a script drew: no region, so no press there mints anything. */
  a.note_move(W, 10, 10, 5.0);
  a.note_move(W, 20, 20, 5.1);
  EXPECT_FALSE(a.note_press(W, 20, 20, 5.2));
  EXPECT_FALSE(a.take("angelo.approve", "d1", 5.3));
}

TEST_F(AuthorityTest, APressWithinTheShieldMintsNothing)
{
  a.set_regions(W, "chat", {approve()}, 0.0);
  a.note_move(W, 140, 90, 0.2);
  a.note_move(W, 140, 110, 0.3); /* Into it during its shield: it aims, the press still waits. */
  EXPECT_FALSE(a.note_press(W, 140, 110, 0.8));
  EXPECT_FALSE(a.take("angelo.approve", "d1", 0.8));
}

/* 2.0.1 (the maintainer had to click Approve 2, then 5, then 6-8 times while an app drove the chat):
 * a person who moves onto Approve as soon as it shows and clicks once after its shield approves. */
TEST_F(AuthorityTest, AMoveOntoItDuringItsShieldThenOnePressAfterItMints)
{
  a.set_regions(W, "chat", {approve()}, 0.0);
  a.note_move(W, 140, 90, 0.2);
  a.note_move(W, 140, 110, 0.3);
  EXPECT_TRUE(a.note_press(W, 140, 110, 1.5));
  EXPECT_TRUE(a.take("angelo.approve", "d1", 1.5));
}

/* The card re-laid out on every streamed row, under the pointer that aimed at it: one press mints. */
TEST_F(AuthorityTest, AShieldedControlReLaidOutUnderItsAimedPointerKeepsItsShieldAndAim)
{
  arm();
  for (int step = 1; step <= 20; step++) { /* A row streams in every 50 ms; the card shifts 2 px. */
    const double at = 1.1 + 0.05 * step;
    a.set_regions(W, "chat", {approve(100, 100 + (step % 2) * 2)}, at);
  }
  EXPECT_TRUE(a.note_press(W, 140, 110, 2.2));
  EXPECT_TRUE(a.take("angelo.approve", "d1", 2.2));
}

TEST_F(AuthorityTest, AShieldedControlReLaidOutAwayFromThePointerNeedsAnAimAgain)
{
  arm();
  a.set_regions(W, "chat", {approve(100, 300)}, 1.15); /* Moved away: the pointer is not on it. */
  a.note_move(W, 140, 290, 1.2);
  a.note_move(W, 140, 310, 1.25); /* Into it: its shield stood all along, so this press mints. */
  EXPECT_TRUE(a.note_press(W, 140, 310, 1.3));
}

/* Two regions of one control (duplicates): the one drawn where it was keeps its shield and aim. */
TEST_F(AuthorityTest, DuplicateRegionsPreferTheOneDrawnWhereItWas)
{
  arm();
  a.set_regions(W, "chat", {approve(100, 300), approve()}, 1.15); /* A second copy elsewhere, listed first. */
  EXPECT_TRUE(a.note_press(W, 140, 110, 1.2)) << "the one where it was keeps its aim";
}

/* SHOULD-3: a hand's jitter inside a shielded control, once its shield has passed, aims at it; a
 * pointer that never moved still never does (S1), and jitter during the shield does not. */
TEST_F(AuthorityTest, AMoveInsideAShieldedControlAfterItsShieldAimsAtIt)
{
  a.note_move(W, 140, 110, 0.0);
  a.set_regions(W, "chat", {approve()}, 0.0); /* Appears under the resting pointer. */
  a.note_move(W, 141, 110, 0.5);              /* Jitter within its shield. */
  EXPECT_FALSE(a.note_press(W, 141, 110, 1.5)) << "jitter during the shield does not aim";
  a.note_release(W, 1.55);
  EXPECT_FALSE(a.note_press(W, 141, 110, 2.6)) << "and a resting pointer still never grants";
  a.note_release(W, 2.65);
  a.note_move(W, 142, 111, 2.7); /* A real move inside it, after the shield. */
  EXPECT_TRUE(a.note_press(W, 142, 111, 2.8));
}

TEST_F(AuthorityTest, PressesFromAPointerRestingWhereTheRegionAppearedNeverMintUntilAMoveIntoIt)
{
  a.note_move(W, 140, 110, 0.0);
  a.set_regions(W, "chat", {approve()}, 0.0);
  a.note_move(W, 140, 110, 2.0); /* A refresh at the same place is no move. */
  EXPECT_FALSE(a.note_press(W, 140, 110, 2.3)) << "no press from a pointer resting where it appeared";
  EXPECT_FALSE(a.note_press(W, 140, 110, 2.4)) << "a double-click's second press never grants";
  /* A press never aims (the break-it review of ca6f5ff137d, S1): presses a second or more apart never mint. */
  EXPECT_FALSE(a.note_press(W, 140, 110, 3.4));
  EXPECT_FALSE(a.note_press(W, 140, 110, 4.6));
  a.note_move(W, 140, 160, 4.8); /* The person moves off it and back onto it. */
  a.note_move(W, 140, 110, 4.9);
  EXPECT_TRUE(a.note_press(W, 140, 110, 5.0)) << "one press after the move into it";
}

/* The review's S1: the person approves card A; card B appears in the same place under the resting pointer; two
 * presses a second or more apart, no move, never grant B. */
TEST_F(AuthorityTest, ASecondCardInTheFirstOnesPlaceTakesNoPressesWithoutAMove)
{
  arm();
  EXPECT_TRUE(a.note_press(W, 140, 110, 1.2)) << "card A";
  a.note_release(W, 1.25);
  const RegionSpec b = approve(100, 100, "card-b");
  a.set_regions(W, "chat", {b}, 1.3); /* Card B, same place: a new control under the resting pointer. */
  EXPECT_FALSE(a.note_press(W, 140, 110, 2.5));
  a.note_release(W, 2.55);
  EXPECT_FALSE(a.note_press(W, 140, 110, 3.7));
  a.note_release(W, 3.75);
  EXPECT_FALSE(a.take("angelo.approve", "card-b", 3.8));
  a.note_move(W, 140, 160, 3.9);
  a.note_move(W, 140, 110, 4.0);
  EXPECT_TRUE(a.note_press(W, 140, 110, 4.1)) << "card B after the person's move onto it";
}

/* The break-it review's M1, scenario 1: the person's pointer crossed Approve once and rests elsewhere;
 * streamed rows shift Approve under it. That is a control arriving under the pointer: no press grants. */
TEST_F(AuthorityTest, AnAimedControlShiftedUnderAPointerThatLeftItGrantsNothing)
{
  arm();                                      /* Aimed at 1.1. */
  a.note_move(W, 140, 160, 1.3);              /* The pointer leaves it and rests below. */
  a.set_regions(W, "chat", {approve(100, 150)}, 1.5); /* Rows push the card under the pointer. */
  EXPECT_FALSE(a.note_press(W, 140, 160, 1.6)) << "arrived under the pointer: a new control";
  EXPECT_FALSE(a.note_press(W, 140, 160, 1.69)) << "nor a double-click";
  EXPECT_FALSE(a.take("angelo.approve", "d1", 1.7));
}

/* Scenario 2: a never-aimed control jumps under the resting pointer; a double-click never grants. */
TEST_F(AuthorityTest, ANeverAimedControlJumpingUnderThePointerTakesNoPressUntilAMoveIntoIt)
{
  a.set_regions(W, "chat", {approve(100, 300)}, 0.0);
  a.note_move(W, 10, 10, 0.1);
  a.note_move(W, 140, 110, 0.2);              /* Rests here; the control is elsewhere. */
  a.set_regions(W, "chat", {approve(100, 100)}, 2.0); /* Jumps under it. */
  EXPECT_FALSE(a.note_press(W, 140, 110, 2.1)) << "within its new shield";
  EXPECT_FALSE(a.note_press(W, 140, 110, 3.2)) << "after its shield, no move into it";
  EXPECT_FALSE(a.note_press(W, 140, 110, 3.29)) << "a double-click's second press";
  EXPECT_FALSE(a.note_press(W, 140, 110, 4.3)) << "a press never aims (review S1)";
  a.note_move(W, 140, 160, 4.4);
  a.note_move(W, 140, 110, 4.5);
  EXPECT_TRUE(a.note_press(W, 140, 110, 4.6)) << "one press after the move into it";
}

TEST_F(AuthorityTest, TheFirstMoveAWindowReportsIsNeverAMoveIntoARegion)
{
  a.set_regions(W, "chat", {approve()}, 0.0);
  a.note_move(W, 140, 110, 2.0);
  EXPECT_FALSE(a.note_press(W, 140, 110, 2.1));
}

TEST_F(AuthorityTest, ARegionDrawnElsewhereKeepsItsShieldButNotItsAim)
{
  arm();
  a.set_regions(W, "chat", {approve(300, 300)}, 1.15);
  EXPECT_FALSE(a.note_press(W, 340, 310, 1.2));
  a.set_regions(W, "chat", {approve(300, 300)}, 1.3); /* Unchanged: keeps its shield's start. */
  a.note_move(W, 340, 290, 2.2);
  a.note_move(W, 340, 310, 2.25);
  EXPECT_TRUE(a.note_press(W, 340, 310, 2.3));
}

TEST_F(AuthorityTest, ARegionNoLongerDrawnMintsNothing)
{
  arm();
  a.set_regions(W, "chat", {}, 1.15);
  EXPECT_FALSE(a.note_press(W, 140, 110, 1.2));
}

TEST_F(AuthorityTest, LosingFocusDisarmsAndTheReturningPressMintsNothing)
{
  arm();
  a.note_deactivate(W, 1.15);
  a.note_activate(W, 1.19);
  a.note_move(W, 140, 110, 1.19);
  EXPECT_FALSE(a.note_press(W, 140, 110, 1.2)) << "the click that brings the window forward";
  a.note_move(W, 140, 90, 2.5);
  a.note_move(W, 140, 110, 2.6);
  EXPECT_TRUE(a.note_press(W, 140, 110, 2.7)) << "aimed again after its shield";
}

static RegionSpec choice(const char *digest = "d1")
{
  RegionSpec region = approve(100, 100, digest);
  region.idname = "canvas.select_model";
  region.shield = false;
  return region;
}

TEST_F(AuthorityTest, AnUnshieldedRegionTakesAPressAfterAMoveButNeverTheReturningOne)
{
  a.note_move(W, 10, 10, 0.0);
  a.set_regions(W, "chat", {choice()}, 0.0);
  a.note_move(W, 140, 110, ARM_SECONDS + 0.05); /* Onto it once it has been there ARM_SECONDS. */
  EXPECT_TRUE(a.note_press(W, 140, 110, 0.5)) << "a menu's choice needs no 1 s shield";
  EXPECT_TRUE(a.take("canvas.select_model", "d1", 0.6));
  a.note_deactivate(W, 0.7);
  a.note_activate(W, 0.79);
  a.note_move(W, 140, 110, 0.79);
  EXPECT_FALSE(a.note_press(W, 140, 110, 0.8)) << "the click that brings the window forward";
  EXPECT_FALSE(a.note_press(W, 140, 110, 0.9)) << "back in focus, it starts again";
  a.note_move(W, 141, 110, 0.8 + ARM_SECONDS + 0.05);
  EXPECT_TRUE(a.note_press(W, 141, 110, 1.2));
}

/** SHOULD 2 of the reviewer's read of d3024be (the coordinator's ruling: ARM_SECONDS, approvals
 * keep the 1 s shield): any grant control mints only for a press after a real move inside it at
 * least ARM_SECONDS after it was drawn there, so content that re-lays a control under a resting
 * pointer, or under a moving one, grants nothing on the person's next click. */
TEST_F(AuthorityTest, ARestingPointerUnderASwappedInControlNeverMints)
{
  a.note_move(W, 10, 10, 0.0);
  a.note_move(W, 140, 110, 0.1); /* The pointer rests here; nothing is drawn under it yet. */
  a.set_regions(W, "studio", {choice()}, 1.0); /* Streamed content puts a control under it. */
  EXPECT_FALSE(a.note_press(W, 140, 110, 3.0)) << "no move since it was drawn";
}

TEST_F(AuthorityTest, AMoveWithinArmOfTheSwapMintsNothing)
{
  a.note_move(W, 10, 10, 0.0);
  a.set_regions(W, "studio", {choice()}, 1.0);
  a.note_move(W, 140, 110, 1.0 + ARM_SECONDS - 0.1); /* Onto it before it had been there ARM. */
  EXPECT_FALSE(a.note_press(W, 140, 110, 1.0 + ARM_SECONDS + 0.5)) << "a move too soon";
  a.note_move(W, 141, 110, 1.0 + ARM_SECONDS + 0.6); /* The person's next move, inside it. */
  EXPECT_TRUE(a.note_press(W, 141, 110, 1.0 + ARM_SECONDS + 0.7));
  a.set_regions(W, "studio", {choice("d2")}, 3.0); /* Another under the moving pointer. */
  a.note_move(W, 142, 110, 3.1);
  EXPECT_FALSE(a.note_press(W, 142, 110, 3.2)) << "the new one needs its own ARM";
}

/** Blender's own buttons have no region here: they ask, as they arm, whether the pointer is in
 * them only because code put it there (the warp, and every position since, inside them). */
TEST_F(AuthorityTest, WarpedIntoFollowsThePointersPathSinceTheWarp)
{
  a.note_move(W, 10, 10, 0.0);
  EXPECT_FALSE(a.warped_into(W, 100, 100, 80, 24)) << "no warp";
  a.note_warp(W, 140, 110, 1.0);
  EXPECT_TRUE(a.warped_into(W, 100, 100, 80, 24));
  a.note_move(W, 141, 111, 1.1); /* A twitch inside it. */
  EXPECT_TRUE(a.warped_into(W, 100, 100, 80, 24)) << "it never left";
  EXPECT_FALSE(a.warped_into(W, 300, 300, 80, 24)) << "another button";
  a.note_move(W, 60, 110, 1.2); /* Out of it, */
  a.note_move(W, 140, 110, 1.3); /* and back in by the person. */
  EXPECT_FALSE(a.warped_into(W, 100, 100, 80, 24));
  EXPECT_TRUE(a.moved_here_since(W, 140, 110, 1.3)) << "the person's move ended here";
  EXPECT_FALSE(a.moved_here_since(W, 140, 110, 1.4)) << "not since then";
  EXPECT_FALSE(a.moved_here_since(W, 141, 111, 1.0)) << "it ended elsewhere";
  a.note_move(W, 140, 110, 1.5); /* A refresh: no move. */
  EXPECT_FALSE(a.moved_here_since(W, 140, 110, 1.4));
  a.note_warp(W, 200, 200, 1.6);
  EXPECT_FALSE(a.moved_here_since(W, 200, 200, 1.0)) << "a warp is not the person's move";
}

TEST_F(AuthorityTest, TheOrdinaryOpenMoveClickFlowMints)
{
  a.note_move(W, 10, 10, 0.0);
  a.set_regions(W, "chat", {choice()}, 1.0); /* The person opened the picker. */
  a.note_move(W, 60, 90, 1.15);
  a.note_move(W, 140, 110, 1.0 + ARM_SECONDS + 0.05); /* Their hand reaches the row. */
  EXPECT_TRUE(a.note_press(W, 140, 110, 1.0 + ARM_SECONDS + 0.2));
}

TEST_F(AuthorityTest, WindowsAreIndependent)
{
  arm(W);
  a.set_regions(OTHER, "chat", {approve()}, 0.0);
  a.note_deactivate(OTHER, 1.0);
  EXPECT_FALSE(a.note_press(OTHER, 140, 110, 1.2));
  EXPECT_TRUE(a.note_press(W, 140, 110, 1.2));
}

TEST_F(AuthorityTest, ABlenderButtonsTicketIsItsOperatorsAndSingleUse)
{
  a.mint("angelo.set_approval", "ui", 1.0);
  EXPECT_FALSE(a.take("angelo.trusted_scripts", "ui", 1.1));
  EXPECT_TRUE(a.take("angelo.set_approval", "ui", 1.1));
  EXPECT_FALSE(a.take("angelo.set_approval", "ui", 1.1));
}

TEST_F(AuthorityTest, ATicketExpires)
{
  arm();
  ASSERT_TRUE(a.note_press(W, 140, 110, 1.2));
  EXPECT_FALSE(a.take("angelo.approve", "d1", 1.2 + TICKET_SECONDS + 0.01));
}

TEST_F(AuthorityTest, TicketsAreBoundedOldestFirst)
{
  arm();
  for (int i = 0; i < MAX_TICKETS + 1; i++) {
    a.note_move(W, 140, 90, 1.2 + i * 0.01);
    a.note_move(W, 140, 110, 1.2 + i * 0.01 + 0.001);
    ASSERT_TRUE(a.note_press(W, 140, 110, 1.2 + i * 0.01 + 0.002));
  }
  int taken = 0;
  while (a.take("angelo.approve", "d1", 1.5)) {
    taken++;
  }
  EXPECT_EQ(taken, MAX_TICKETS);
}

TEST_F(AuthorityTest, RegistrationIsBounded)
{
  std::vector<RegionSpec> many(MAX_REGIONS_PER_SURFACE + 1, approve());
  EXPECT_FALSE(a.set_regions(W, "chat", many, 0.0));
  RegionSpec long_name = approve();
  long_name.idname = std::string(MAX_TEXT + 1, 'x');
  EXPECT_FALSE(a.set_regions(W, "chat", {long_name}, 0.0));
  for (int i = 0; i < MAX_SURFACES; i++) {
    EXPECT_TRUE(a.set_regions(W, "s" + std::to_string(i), {approve()}, 0.0));
  }
  EXPECT_FALSE(a.set_regions(W, "one too many", {approve()}, 0.0));
  EXPECT_TRUE(a.set_regions(W, "s0", {}, 0.0)) << "a surface already there may always update";
}

TEST_F(AuthorityTest, AForgottenWindowKeepsNothing)
{
  arm();
  a.forget_window(W);
  EXPECT_FALSE(a.note_press(W, 140, 110, 1.2));
}

}  // namespace blender::angelo_guard::tests
