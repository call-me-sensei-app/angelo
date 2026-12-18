/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * The authority's window activation and frames, with the clock in the test's hands. Split from the
 * core's tests (500-line rule) in 2.2.0.
 */

#include "testing/testing.h"

#include <limits>
#include <thread>

#include "bpy_angelo_guard_authority_core.hh"
#include "bpy_angelo_guard_authority_test_fixture.hh"

namespace blender::angelo_guard::tests {

TEST_F(AuthorityTest, TheClickThatBringsTheWindowForwardAimsSoTheNextPressMints)
{
  arm();
  a.note_deactivate(W, 1.15);
  a.note_activate(W, 2.99); /* The window manager's activation, then its synthetic move. */
  a.note_move(W, 140, 110, 2.99);
  EXPECT_FALSE(a.note_press(W, 140, 110, 3.0)) << "the click that brings the window forward";
  EXPECT_TRUE(a.press_activating(W));
  EXPECT_FALSE(a.note_press(W, 140, 110, 3.5)) << "its shield starts again at that click";
  EXPECT_FALSE(a.press_activating(W));
  EXPECT_TRUE(a.note_press(W, 140, 110, 4.1)) << "the next deliberate press, without a move";
}

/* The re-review of acd0d465ee9, SHOULD-1: Cmd-Tab, a Dock click or `open -a` brings the window
 * forward with no press. The person's first press later is an ordinary press: a resting pointer
 * never aims with it, however many presses follow (S1). */
TEST_F(AuthorityTest, AnActivationWithoutAPressLeavesNoWindowForwardClick)
{
  arm();
  a.note_deactivate(W, 1.15);
  a.note_activate(W, 5.0);
  a.note_move(W, 140, 110, 5.0); /* Its synthetic move. */
  EXPECT_FALSE(a.note_press(W, 140, 110, 7.0)) << "a press long after the activation";
  EXPECT_FALSE(a.press_activating(W));
  EXPECT_FALSE(a.note_press(W, 140, 110, 8.5)) << "never aimed by that press";
  a.note_move(W, 140, 90, 8.6);
  a.note_move(W, 140, 110, 8.7);
  EXPECT_TRUE(a.note_press(W, 140, 110, 8.8)) << "the person's move onto it, then a press";
}

TEST_F(AuthorityTest, AnyEventBeforeThePressMeansTheActivationHadNoPress)
{
  arm();
  a.note_deactivate(W, 1.15);
  a.note_activate(W, 5.0);
  a.note_move(W, 140, 110, 5.0);
  a.note_key(W, 65, 5.01); /* A key the person typed before clicking. */
  EXPECT_FALSE(a.note_press(W, 140, 110, 5.02));
  EXPECT_FALSE(a.press_activating(W)) << "a key came between: not the window-forward click";
  a.note_deactivate(W, 6.0);
  a.note_activate(W, 9.0);
  a.note_move(W, 140, 110, 9.0);
  a.note_move(W, 141, 110, 9.01); /* A real move came between. */
  a.note_press(W, 141, 110, 9.02);
  EXPECT_FALSE(a.press_activating(W)) << "a move came between";
}

/* Windows delivers pointer moves to a background window: they never take the window-forward click
 * away, so the click that brings it forward still never grants, aimed or not. */
TEST_F(AuthorityTest, MovesOverTheBackgroundWindowKeepTheWindowForwardClick)
{
  arm();
  a.note_deactivate(W, 1.15);
  a.note_move(W, 140, 90, 5.0); /* Over the background window, then onto the button. */
  a.note_move(W, 140, 110, 5.1);
  a.note_activate(W, 9.0);
  a.note_move(W, 140, 110, 9.0);
  EXPECT_FALSE(a.note_press(W, 140, 110, 9.01)) << "the click that brings it forward never grants";
  EXPECT_TRUE(a.press_activating(W));
}

TEST_F(AuthorityTest, ALatePressIsNotTheWindowForwardClick)
{
  arm();
  a.note_deactivate(W, 1.15);
  a.note_activate(W, 5.0);
  a.note_move(W, 140, 110, 5.0);
  a.note_press(W, 140, 110, 5.0 + ACTIVATION_PRESS_SECONDS + 0.1);
  EXPECT_FALSE(a.press_activating(W));
}

/* The activation's synthetic move lands where the pointer is now; if it moved while the window was
 * in the background, that is never the person's move into a control here. */
TEST_F(AuthorityTest, TheActivationsOwnMoveNeverAims)
{
  a.note_move(W, 10, 10, 0.0);
  a.set_regions(W, "chat", {approve()}, 0.0);
  a.note_deactivate(W, 0.5);
  a.note_activate(W, 3.0);
  a.note_move(W, 140, 110, 3.0); /* Onto the button, by the activation, not the person. */
  EXPECT_FALSE(a.note_press(W, 140, 110, 5.0));
  EXPECT_FALSE(a.note_press(W, 140, 110, 6.5));
}

/** The coordinator's ruling on the 0.3 s arm, (b): a control's ARM_SECONDS count from the first
 * frame that showed it, not from when it was made, so a slow first draw takes none of the
 * person's time; and (a): a move inside it once that time has passed arms it, a hand's jitter
 * included, with no need to leave and come back. */
TEST_F(AuthorityTest, AControlArmsArmSecondsAfterTheFrameThatFirstShowedIt)
{
  RegionSpec plain = approve(300, 300, "d2");
  plain.idname = "studio.generate";
  plain.shield = false;
  a.note_presented(W, 0.5); /* The window shows frames. */
  a.note_move(W, 10, 10, 0.6);
  a.set_regions(W, "studio", {plain}, 1.0); /* Drawn in the frame on screen at 1.5. */
  a.note_presented(W, 1.5);
  a.note_move(W, 340, 310, 1.6);
  EXPECT_FALSE(a.note_press(W, 340, 310, 1.65)) << "on screen 0.15 s: not yet";
  a.note_move(W, 341, 310, 1.5 + ARM_SECONDS + 0.05); /* The hand's jitter, still inside. */
  EXPECT_TRUE(a.note_press(W, 341, 310, 1.5 + ARM_SECONDS + 0.1));
}

TEST_F(AuthorityTest, AControlDrawnInAFrameNotYetShownArmsNothing)
{
  RegionSpec plain = approve(300, 300, "d2");
  plain.idname = "studio.generate";
  plain.shield = false;
  a.note_presented(W, 0.5);
  a.note_move(W, 10, 10, 0.6);
  a.set_regions(W, "studio", {plain}, 1.0);
  a.note_move(W, 340, 310, 3.0); /* Seconds later, the frame still not presented. */
  EXPECT_FALSE(a.note_press(W, 340, 310, 3.1));
  EXPECT_EQ(a.shown(W, a.drawing_frame(W), 1.0), std::numeric_limits<double>::infinity());
  a.note_presented(W, 3.2);
  EXPECT_DOUBLE_EQ(a.shown(W, 1, 1.0), 3.2) << "frame 1 is the one presented at 3.2";
}

TEST_F(AuthorityTest, AFrameLongShownCountsAsShownLongAgoAndAWindowWithoutFramesUsesTheDrawTime)
{
  const uint64_t first = a.drawing_frame(W);
  for (int i = 0; i < 100; i++) {
    a.note_presented(W, 1.0 + i * 0.01);
  }
  EXPECT_LE(a.shown(W, first, 1.0), 1.0) << "older than the frames kept: shown long ago";
  EXPECT_DOUBLE_EQ(a.shown(OTHER, a.drawing_frame(OTHER), 2.0), 2.0) << "no frame presented yet";
}

/** (a): the person's press on a control not yet armed is recorded with the control, once, so the
 * guard refuses quietly and hints on the control instead of reporting an error. */
TEST_F(AuthorityTest, APressOnAControlNotYetArmedIsRecordedOnceWithTheControl)
{
  RegionSpec plain = approve(300, 300, "d2");
  plain.idname = "studio.generate";
  plain.shield = false;
  a.set_regions(W, "studio", {plain}, 0.0);
  a.note_move(W, 10, 10, 0.1);
  a.note_move(W, 340, 310, 0.15); /* Too soon after it was drawn. */
  EXPECT_FALSE(a.note_press(W, 340, 310, 0.2));
  EXPECT_FALSE(a.take_unarmed("studio.other", "d2", 0.3).has_value());
  EXPECT_FALSE(a.take_unarmed("studio.generate", "d3", 0.3).has_value());
  const std::optional<Authority::Unarmed> press = a.take_unarmed("studio.generate", "d2", 0.3);
  ASSERT_TRUE(press.has_value());
  EXPECT_EQ(press->window, W);
  EXPECT_EQ(press->x, 300);
  EXPECT_EQ(press->width, 80);
  EXPECT_FALSE(a.take_unarmed("studio.generate", "d2", 0.3).has_value()) << "once";
  EXPECT_FALSE(a.note_press(W, 340, 310, 0.35)); /* Still no move onto it since it armed. */
  EXPECT_FALSE(a.take_unarmed("studio.generate", "d2", 0.35 + UNARMED_SECONDS + 0.1).has_value())
      << "stale";
  EXPECT_FALSE(a.note_press(W, 340, 310, 1.6));
  a.note_move(W, 341, 310, 1.7); /* The jitter inside it arms it. */
  EXPECT_TRUE(a.note_press(W, 341, 310, 1.8));
  EXPECT_FALSE(a.take_unarmed("studio.generate", "d2", 1.9).has_value())
      << "an armed press supersedes the one before it";
}

TEST_F(AuthorityTest, ABlenderButtonsPressNotYetArmedIsRecordedForItsOperator)
{
  a.note_unarmed_button(W, "angelo.trusted_scripts", 10, 20, 200, 22, 5.0);
  EXPECT_FALSE(a.take_unarmed("angelo.approve", "", 5.1).has_value());
  const std::optional<Authority::Unarmed> press = a.take_unarmed(
      "angelo.trusted_scripts", "", 5.1);
  ASSERT_TRUE(press.has_value());
  EXPECT_EQ(press->y, 20);
  EXPECT_EQ(press->height, 22);
  EXPECT_FALSE(a.take_unarmed("angelo.trusted_scripts", "", 5.1).has_value());
}

TEST_F(AuthorityTest, PenDisplayDirectTapMintsAfterArmSecondsWithoutPriorHover)
{
  RegionSpec button = approve(300, 300, "d_gemini");
  button.idname = "page.quick_connect";
  button.shield = false;
  a.set_regions(W, "providers", {button}, 0.0);
  /* First contact in this window: pen touches directly onto the unshielded button (no hover). */
  a.note_move(W, 340, 310, 0.0 + ARM_SECONDS + 0.1, true);
  EXPECT_TRUE(a.note_press(W, 340, 310, 0.0 + ARM_SECONDS + 0.1, true));
  EXPECT_TRUE(a.take("page.quick_connect", "d_gemini", 0.0 + ARM_SECONDS + 0.15));
  a.note_release(W, 0.0 + ARM_SECONDS + 0.2);

  /* Tapping directly from another part of the screen (no intermediate hover) also mints. */
  a.note_move(W, 10, 10, 0.8, true);
  a.note_move(W, 340, 310, 1.0, true);
  EXPECT_TRUE(a.note_press(W, 340, 310, 1.0, true));
  EXPECT_TRUE(a.take("page.quick_connect", "d_gemini", 1.05));
}

TEST_F(AuthorityTest, PenDisplayStillRespectsArmShieldWarpRestingS1AndWindowActivation)
{
  RegionSpec button = approve(300, 300, "d_gemini");
  button.idname = "page.quick_connect";
  button.shield = false;
  a.set_regions(W, "providers", {button}, 1.0);
  /* Too soon after the control was drawn: pen tap is refused. */
  a.note_move(W, 340, 310, 1.0 + ARM_SECONDS - 0.1, true);
  EXPECT_FALSE(a.note_press(W, 340, 310, 1.0 + ARM_SECONDS - 0.1, true));

  /* Stationary pen under a newly swapped unshielded control never mints without real movement. */
  RegionSpec swapped = approve(300, 300, "d_other");
  swapped.idname = "page.quick_connect";
  swapped.shield = false;
  a.set_regions(W, "providers", {swapped}, 1.5);
  a.note_move(W, 340, 310, 1.5 + ARM_SECONDS + 0.5, true); /* Same-pixel hover/contact packet. */
  EXPECT_FALSE(a.note_press(W, 340, 310, 1.5 + ARM_SECONDS + 0.5, true)) << "resting pen S1";

  /* Warped pointer before a control appears: same-pixel pen packets never clear warp protection. */
  a.note_warp(W, 500, 500, 2.5);
  a.note_move(W, 500, 500, 2.6, true);
  RegionSpec under_warp = approve(460, 490, "d_warp");
  under_warp.idname = "page.quick_connect";
  under_warp.shield = false;
  a.set_regions(W, "providers", {under_warp}, 2.7);
  a.note_move(W, 500, 500, 2.7 + ARM_SECONDS + 0.2, true);
  EXPECT_FALSE(a.note_press(W, 500, 500, 2.7 + ARM_SECONDS + 0.2, true)) << "warp preserved";

  /* Shielded approvals: stationary same-pixel pen hover/contact packets NEVER aim after shield. */
  a.note_move(W, 140, 110, 4.9, true);
  a.set_regions(W, "chat", {approve(100, 100, "d_approve")}, 5.0);
  a.note_move(W, 140, 110, 5.5, true);
  a.note_move(W, 140, 110, 5.0 + SHIELD_SECONDS + 0.5, true);
  EXPECT_FALSE(a.note_press(W, 140, 110, 5.0 + SHIELD_SECONDS + 0.5, true))
      << "stationary pen never aims a shielded approval (S1)";
  /* Moving onto it from outside and pressing after shield still mints. */
  a.note_move(W, 10, 10, 7.0, true);
  a.note_move(W, 140, 110, 7.1, true);
  EXPECT_TRUE(a.note_press(W, 140, 110, 7.2, true));
}

TEST_F(AuthorityTest, ActivationSyntheticMoveLeavesNextPenTapArmedAndKeepsWindowForwardTapBlocked)
{
  RegionSpec button = approve(300, 300, "d_gemini");
  button.idname = "page.quick_connect";
  button.shield = false;
  a.set_regions(W, "providers", {button}, 0.0);

  /* Window comes forward with the cursor over the button (WM_ACTIVATE + synthetic move), followed
   * by a paired tablet cursor move with 2px pen-landing wobble + press. */
  a.note_deactivate(W, 1.0);
  a.note_activate(W, 2.0);
  a.note_move(W, 340, 310, 2.0, false);  /* Activation's own synthetic move. */
  a.note_move(W, 342, 311, 2.01, true);  /* Paired move with small landing/DPI wobble. */
  EXPECT_FALSE(a.note_press(W, 342, 311, 2.01, true)) << "window-activating pen tap never grants";
  EXPECT_TRUE(a.press_activating(W));
  /* Unshielded activating press records unarmed so surfaces answer quietly instead of NOT_YOURS. */
  const std::optional<Authority::Unarmed> hint = a.take_unarmed(
      "page.quick_connect", "d_gemini", 2.05);
  ASSERT_TRUE(hint.has_value());
  EXPECT_EQ(hint->window, W);

  /* Window activated via Alt-Tab (cursor elsewhere): synthetic move consumes activation_move so a
   * later direct move (mouse or pen) onto the button after ARM_SECONDS arms on the first move. */
  a.note_deactivate(W, 3.0);
  a.note_activate(W, 4.0);
  a.note_move(W, 10, 10, 4.0, false); /* Activation's own synthetic move. */
  a.note_move(W, 340, 310, 4.0 + ARM_SECONDS + 0.1, false);
  EXPECT_TRUE(a.note_press(W, 340, 310, 4.0 + ARM_SECONDS + 0.15, false));
  EXPECT_TRUE(a.take("page.quick_connect", "d_gemini", 4.0 + ARM_SECONDS + 0.2));
}

TEST_F(AuthorityTest, ActivatingPressOnShieldedControlStillAimsWithoutRecordingUnarmed)
{
  arm();
  a.note_deactivate(W, 1.15);
  a.note_activate(W, 2.99);
  a.note_move(W, 140, 110, 2.99, false);
  EXPECT_FALSE(a.note_press(W, 140, 110, 3.0, false));
  EXPECT_TRUE(a.press_activating(W));
  EXPECT_FALSE(a.take_unarmed("angelo.approve", "d1", 3.05).has_value());
  EXPECT_TRUE(a.note_press(W, 140, 110, 4.1, false));
}

TEST_F(AuthorityTest, PressOnlyStylusAndStationarySecondTapAfterActivationMintSafely)
{
  RegionSpec button = approve(300, 300, "d_gemini");
  button.idname = "page.quick_connect";
  button.shield = false;
  a.set_regions(W, "providers", {button}, 0.0);

  /* Press-only stylus driver (no prior MOUSEMOVE at all): mints once ARM_SECONDS passed. */
  EXPECT_FALSE(a.note_press(W, 340, 310, ARM_SECONDS - 0.05, true)) << "ARM_SECONDS enforced";
  /* Note: the first press recorded pointer position; test fresh window for clean first press. */
  a.set_regions(OTHER, "providers", {button}, 0.0);
  EXPECT_TRUE(a.note_press(OTHER, 340, 310, ARM_SECONDS + 0.1, true))
      << "press-only first stylus tap on unshielded control mints after ARM_SECONDS";
  EXPECT_TRUE(a.take("page.quick_connect", "d_gemini", ARM_SECONDS + 0.15));

  /* A swapped control appearing later at the same pixel stays blocked (S1 resting pointer). */
  RegionSpec swapped = approve(300, 300, "d_swapped");
  swapped.idname = "page.quick_connect";
  swapped.shield = false;
  a.set_regions(OTHER, "providers", {swapped}, 1.0);
  EXPECT_FALSE(a.note_press(OTHER, 340, 310, 1.0 + ARM_SECONDS + 0.5, true))
      << "swapped control under stationary pen never mints";

  /* Stationary second pen tap on the same unshielded control after a window-activating tap. */
  a.note_deactivate(W, 2.0);
  a.note_activate(W, 3.0);
  a.note_move(W, 340, 310, 3.0, false); /* Activation synthetic move. */
  EXPECT_FALSE(a.note_press(W, 340, 310, 3.01, true)) << "activating tap never grants";
  EXPECT_FALSE(a.note_press(W, 340, 310, 3.01 + ARM_SECONDS - 0.05, true)) << "waits ARM_SECONDS";
  EXPECT_TRUE(a.note_press(W, 340, 310, 3.01 + ARM_SECONDS + 0.05, true))
      << "second stationary pen tap on same control after activation mints";
  EXPECT_TRUE(a.take("page.quick_connect", "d_gemini", 3.01 + ARM_SECONDS + 0.1));

  /* Wayland activation without synthetic move: delayed stylus arrival after arm & activation window. */
  const double wayland_t = 6.0 + std::max(ACTIVATION_PRESS_SECONDS, ARM_SECONDS) + 0.1;
  a.note_deactivate(W, 5.0);
  a.note_activate(W, 6.0);
  a.note_move(W, 340, 310, wayland_t, true);
  EXPECT_TRUE(a.note_press(W, 340, 310, wayland_t + 0.05, true))
      << "Wayland stylus move after activation window is not swallowed";

  /* Shielded approvals NEVER mint from a press-only first stylus tap without real aim. */
  a.set_regions(OTHER, "chat", {approve(100, 100, "d_shield")}, 10.0);
  EXPECT_FALSE(a.note_press(OTHER, 140, 110, 10.0 + SHIELD_SECONDS + 0.5, true))
      << "shielded approval still requires real movement aim";
}

}  // namespace blender::angelo_guard::tests
