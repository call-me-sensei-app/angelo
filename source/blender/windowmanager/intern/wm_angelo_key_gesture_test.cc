/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "testing/testing.h"

#include <chrono>
#include <cstdio>

#include "WM_angelo_key_gesture.hh"

namespace blender::wm::tests {

/* GHOST keys stand in by small numbers: what matters is that distinct GHOST keys are distinct. (The
 * window manager itself maps left and right Super to one event type, and gives main and keypad
 * Enter distinct types: the tracker keys on GHOST's key either way.) */
static constexpr int RET = 1, TOP_ONE = 2, PAD_ONE = 3, TAB = 4, SPACE = 5, SUPER_L = 6, SUPER_R = 7,
                     PAD_ENTER = 8;
static const uint32_t KEY_RET = KeyGestures::key_of_ghost(RET, false);
static const uint32_t KEY_SPACE = KeyGestures::key_of_ghost(SPACE, false);
static constexpr bool NEW = false, REPEAT = true;

TEST(wm_angelo_key_gesture, press_repeats_and_key_up_share_one_serial)
{
  KeyGestures keys;
  const KeyGesture press = keys.press(KEY_RET, NEW);
  EXPECT_FALSE(press.held);
  EXPECT_NE(press.serial, 0u);
  const KeyGesture repeat = keys.press(KEY_RET, REPEAT);
  EXPECT_TRUE(repeat.held) << "a flagged press of a held key continues its gesture";
  EXPECT_EQ(repeat.serial, press.serial);
  EXPECT_EQ(keys.release(KEY_RET), press.serial);
  const KeyGesture again = keys.press(KEY_RET, NEW);
  EXPECT_FALSE(again.held);
  EXPECT_NE(again.serial, press.serial) << "a new press is a new gesture";
}

TEST(wm_angelo_key_gesture, a_hold_lasts_as_long_as_the_key_is_down_however_slow_its_repeats)
{
  /* No timer decides a key went up (Wayland's repeat delay may exceed a second). */
  KeyGestures keys;
  const KeyGesture press = keys.press(KEY_RET, NEW);
  EXPECT_EQ(keys.press(KEY_RET, REPEAT).serial, press.serial);
  EXPECT_EQ(keys.release(KEY_RET), press.serial);
}

TEST(wm_angelo_key_gesture, an_unflagged_press_is_new_though_a_hold_was_remembered)
{
  /* The key-up went to another application (the keyboard left Blender): the next press the
   * platform does not flag is the key's own, never a continuation of the forgotten hold (X11
   * reconciles its repeat flag at the focus boundary, so a press after it is unflagged). */
  KeyGestures keys;
  const KeyGesture stale = keys.press(KEY_RET, NEW);
  const KeyGesture fresh = keys.press(KEY_RET, NEW);
  EXPECT_FALSE(fresh.held);
  EXPECT_NE(fresh.serial, stale.serial);
  EXPECT_EQ(keys.release(KEY_RET), fresh.serial) << "its key-up ends the fresh gesture";
}

TEST(wm_angelo_key_gesture, a_flagged_press_never_seen_held_is_an_inherited_hold)
{
  /* A key held when a window gains the keyboard comes back as the platform's flagged repeats:
   * a serial of its own, marked held, never a fresh press. */
  KeyGestures keys;
  const KeyGesture inherited = keys.press(KEY_RET, REPEAT);
  EXPECT_TRUE(inherited.held);
  EXPECT_NE(inherited.serial, 0u);
  EXPECT_EQ(keys.press(KEY_RET, REPEAT).serial, inherited.serial);
  EXPECT_EQ(keys.release(KEY_RET), inherited.serial);
}

TEST(wm_angelo_key_gesture, an_inherited_press_is_a_new_held_gesture_never_the_old_hold)
{
  /* Return held in A when the keyboard went to another application; there it may have gone up and
   * down again. Back in Blender it is still down: the backend marks its next press inherited. A
   * control A's press armed must not act on this key-up, and the press is no fresh one. */
  KeyGestures keys;
  const KeyGesture before = keys.press(KEY_RET, NEW);
  const KeyGesture inherited = keys.inherit(KEY_RET);
  EXPECT_TRUE(inherited.held) << "never a fresh press";
  EXPECT_NE(inherited.serial, before.serial) << "never the hold from before the boundary";
  EXPECT_EQ(keys.press(KEY_RET, REPEAT).serial, inherited.serial) << "its repeats continue it";
  EXPECT_EQ(keys.release(KEY_RET), inherited.serial);
  const KeyGesture unseen = keys.inherit(KEY_SPACE); /* Pressed in another application. */
  EXPECT_TRUE(unseen.held);
  EXPECT_NE(unseen.serial, 0u);
  EXPECT_EQ(keys.release(KEY_SPACE), unseen.serial);
}

TEST(wm_angelo_key_gesture, a_focus_change_never_erases_another_windows_hold)
{
  /* Wayland: keyboard leave A, enter B, a fresh Space press in B, A's delayed deactivation, Space
   * up in B. Nothing a deactivation does reaches the tracker: B's key-up ends B's gesture. */
  KeyGestures keys;
  keys.press(KEY_RET, NEW);                          /* Held in A when the keyboard left. */
  const KeyGesture space = keys.press(KEY_SPACE, NEW); /* B's fresh press. */
  EXPECT_FALSE(space.held);
  EXPECT_EQ(keys.release(KEY_SPACE), space.serial) << "A's deactivation erased nothing of B's";
}

TEST(wm_angelo_key_gesture, an_input_method_commit_is_one_gesture)
{
  /* X11 sends one key event per character of an input-method commit; the later packets are the
   * same press (GHOST_TEventKeyData::is_continuation), so none is a new press of the key. */
  KeyGestures keys;
  const KeyGesture first = keys.press(KEY_RET, NEW);
  const KeyGesture second = keys.press(KEY_RET, true);
  const KeyGesture third = keys.press(KEY_RET, true);
  EXPECT_EQ(second.serial, first.serial);
  EXPECT_EQ(third.serial, first.serial);
  EXPECT_TRUE(second.held && third.held);
}

TEST(wm_angelo_key_gesture, physical_sources_are_separate_gestures)
{
  /* GHOST's own keys (left and right Super, which the window manager maps to one type; main and
   * keypad Enter, distinct in both), the keyboard's Return and an NDOF device's Enter, the top-row 1
   * and keypad 1 (numpad emulation maps one onto the other), and a simulated event's type: each its
   * own gesture. */
  KeyGestures keys;
  const KeyGesture board = keys.press(KEY_RET, NEW);
  const KeyGesture ndof = keys.press(KeyGestures::key_of_ghost(RET, true), NEW);
  EXPECT_FALSE(ndof.held);
  EXPECT_NE(ndof.serial, board.serial);
  EXPECT_EQ(keys.release(KeyGestures::key_of_ghost(RET, true)), ndof.serial);
  EXPECT_EQ(keys.press(KEY_RET, REPEAT).serial, board.serial) << "the keyboard's hold is untouched";
  EXPECT_NE(keys.press(KeyGestures::key_of_ghost(TOP_ONE, false), NEW).serial,
            keys.press(KeyGestures::key_of_ghost(PAD_ONE, false), NEW).serial);
  const KeyGesture left = keys.press(KeyGestures::key_of_ghost(SUPER_L, false), NEW);
  const KeyGesture right = keys.press(KeyGestures::key_of_ghost(SUPER_R, false), NEW);
  EXPECT_NE(left.serial, right.serial);
  EXPECT_EQ(keys.release(KeyGestures::key_of_ghost(SUPER_R, false)), right.serial);
  EXPECT_EQ(keys.release(KeyGestures::key_of_ghost(SUPER_L, false)), left.serial)
      << "releasing one Super key leaves the other's hold";
  EXPECT_NE(keys.press(KeyGestures::key_of_ghost(PAD_ENTER, false), NEW).serial, board.serial);
  EXPECT_NE(KeyGestures::key_of_simulated(RET), KEY_RET);
  EXPECT_EQ(keys.release(KeyGestures::key_of_ghost(TAB, false)), 0u) << "a key-up never pressed";
}

TEST(wm_angelo_key_gesture, a_physical_key_is_one_gesture_whatever_the_layout_names_it)
{
  /* Wayland: Q held while the layout switches to one that names that key A. The platform's number
   * for the physical key (GHOST_TEventKeyData::physical_key) is the gesture's source, never the
   * layout's name, and it is a space of its own beside GHOST's keys. */
  KeyGestures keys;
  const uint32_t physical = KeyGestures::key_of_physical(24 + 1);
  const KeyGesture press = keys.press(physical, NEW);   /* Named Q. */
  EXPECT_EQ(keys.press(physical, REPEAT).serial, press.serial);   /* Named A after the switch. */
  EXPECT_EQ(keys.release(physical), press.serial);
  EXPECT_NE(KeyGestures::key_of_physical(RET), KEY_RET);
  EXPECT_NE(KeyGestures::key_of_physical(RET), KeyGestures::key_of_ghost(RET, true));
}

TEST(wm_angelo_key_gesture, serials_stay_in_rna_range_and_never_reach_zero)
{
  KeyGestures keys;
  keys.set_next_serial(0x7fffffffu);
  EXPECT_EQ(keys.press(KEY_RET, NEW).serial, 0x7fffffffu);
  const KeyGesture wrapped = keys.press(KeyGestures::key_of_ghost(TAB, false), NEW);
  EXPECT_EQ(wrapped.serial, 1u) << "past the RNA range it starts again at 1, never 0";
}

TEST(wm_angelo_key_gesture, a_wrap_never_reuses_a_live_serial)
{
  KeyGestures keys;
  const KeyGesture first = keys.press(KEY_RET, NEW); /* Serial 1, still held. */
  ASSERT_EQ(first.serial, 1u);
  keys.set_next_serial(0x7fffffffu);
  const KeyGesture last = keys.press(KeyGestures::key_of_ghost(TAB, false), NEW);
  const KeyGesture after = keys.press(KEY_SPACE, NEW);
  EXPECT_EQ(last.serial, 0x7fffffffu);
  EXPECT_NE(after.serial, first.serial) << "the wrap skips serial 1 while Return holds it";
  EXPECT_NE(after.serial, 0u);
}

TEST(wm_angelo_key_gesture, cost_per_keyboard_event)
{
  /* A measurement, not a timing gate: one hash-map lookup (and an insertion or a removal) per
   * keyboard event; a new serial scans the held keys only after the serials wrapped. Measured with
   * eight keys held at once, both before and after a wrap. The bound only catches a pathological
   * regression. */
  KeyGestures keys;
  for (int k = 0; k < 8; k++) {
    keys.press(KeyGestures::key_of_ghost(100 + k, false), NEW); /* Eight other keys held. */
  }
  constexpr int pairs = 200000;
  uint64_t sink = 0;
  const auto start = std::chrono::steady_clock::now();
  for (int i = 0; i < pairs; i++) {
    if (i == pairs / 2) {
      keys.set_next_serial(0x7fffff00u); /* The second half runs past a wrap. */
    }
    const uint32_t key = KeyGestures::key_of_ghost(RET + (i & 7), false);
    sink += keys.press(key, NEW).serial;
    sink += keys.press(key, REPEAT).serial;
    sink += keys.release(key);
  }
  const double ns = std::chrono::duration<double, std::nano>(std::chrono::steady_clock::now() -
                                                             start)
                        .count() /
                    (3.0 * pairs);
  std::printf("wm_angelo_key_gesture: %.1f ns per keyboard event (sink %llu)\n",
              ns,
              (unsigned long long)sink);
  EXPECT_LT(ns, 50000.0);
}

}  // namespace blender::wm::tests
