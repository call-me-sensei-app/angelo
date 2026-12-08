/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * Cross-platform unit tests for Win32 activation inheritance, dual-source E0 aliasing (with
 * Num Lock on and off), exact-over-alias precedence, scanless/scanned reconciliation, and
 * ordinary-input fast paths (`GHOST_Win32KeyState` -> `KeyGestures`).
 */

#include "testing/testing.h"

#include <bitset>
#include <cstdint>

#include "GHOST_Win32KeyState.hh"
#include "WM_angelo_key_gesture.hh"

namespace blender::wm::tests {

namespace {

constexpr unsigned char kVkLButton = 0x01;
constexpr unsigned char kVkSnapshot = 0x2C;
constexpr unsigned char kVkNumpad0 = 0x60;
constexpr unsigned char kVkNumpad1 = 0x61;
constexpr unsigned char kVkNumpad2 = 0x62;
constexpr unsigned char kVkNumpad3 = 0x63;
constexpr unsigned char kVkNumpad4 = 0x64;
constexpr unsigned char kVkNumpad6 = 0x66;
constexpr unsigned char kVkNumpad7 = 0x67;
constexpr unsigned char kVkNumpad8 = 0x68;
constexpr unsigned char kVkNumpad9 = 0x69;
constexpr unsigned char kVkMultiply = 0x6A;
constexpr unsigned char kVkDecimal = 0x6E;
constexpr unsigned char kVkDivide = 0x6F;
constexpr unsigned char kVkMediaPlayPause = 0xB3;
constexpr unsigned char kVkSlash = 0xBF;

struct NavNumpadPair {
  unsigned char nav_vk;
  unsigned char numpad_vk;
  uint16_t scan;
  GHOST_TKey nav_key;
  GHOST_TKey pad_key;
};

constexpr NavNumpadPair kNavNumpadPairs[] = {
    {GHOST_Win32KeyState::kVkHome, kVkNumpad7, 0x47, GHOST_kKeyHome, GHOST_kKeyNumpad7},
    {GHOST_Win32KeyState::kVkUp, kVkNumpad8, 0x48, GHOST_kKeyUpArrow, GHOST_kKeyNumpad8},
    {GHOST_Win32KeyState::kVkPrior, kVkNumpad9, 0x49, GHOST_kKeyUpPage, GHOST_kKeyNumpad9},
    {GHOST_Win32KeyState::kVkLeft, kVkNumpad4, 0x4B, GHOST_kKeyLeftArrow, GHOST_kKeyNumpad4},
    {GHOST_Win32KeyState::kVkRight, kVkNumpad6, 0x4D, GHOST_kKeyRightArrow, GHOST_kKeyNumpad6},
    {GHOST_Win32KeyState::kVkEnd, kVkNumpad1, 0x4F, GHOST_kKeyEnd, GHOST_kKeyNumpad1},
    {GHOST_Win32KeyState::kVkDown, kVkNumpad2, 0x50, GHOST_kKeyDownArrow, GHOST_kKeyNumpad2},
    {GHOST_Win32KeyState::kVkNext, kVkNumpad3, 0x51, GHOST_kKeyDownPage, GHOST_kKeyNumpad3},
    {GHOST_Win32KeyState::kVkInsert, kVkNumpad0, 0x52, GHOST_kKeyInsert, GHOST_kKeyNumpad0},
    {GHOST_Win32KeyState::kVkDelete, kVkDecimal, 0x53, GHOST_kKeyDelete, GHOST_kKeyNumpadPeriod},
};

/* Minimal Win32 US-layout scan table matching `MapVirtualKeyExW(..., MAPVK_VK_TO_VSC_EX, us)`. */
uint32_t us_layout_map_vk(const unsigned char vk)
{
  for (const NavNumpadPair &p : kNavNumpadPairs) {
    if (vk == p.nav_vk) {
      return 0xE000u | p.scan;
    }
    if (vk == p.numpad_vk) {
      return p.scan;
    }
  }
  switch (vk) {
    case GHOST_Win32KeyState::kVkReturn:
      return 0x001Cu;
    case kVkSnapshot:
      return 0xE037u;
    case 'A':
      return 0x001Eu;
    case 'G':
      return 0x0022u;
    case 'Q':
      return 0x0010u;
    case kVkMultiply:
      return 0x0037u;
    case kVkDivide:
      return 0xE035u;
    case GHOST_Win32KeyState::kVkLControl:
      return 0x001Du;
    case GHOST_Win32KeyState::kVkRControl:
      return 0xE01Du;
    case kVkSlash:
      return 0x0035u;
    default:
      return 0u;
  }
}

/* Mirrors `GHOST_SystemWin32::convertKey` for the keys exercised below. */
GHOST_TKey win32_convert_key(const short vk, const short /*scan_code*/, const short extend)
{
  if (vk >= 'A' && vk <= 'Z') {
    return static_cast<GHOST_TKey>(vk - 'A' + GHOST_kKeyA);
  }
  for (const NavNumpadPair &p : kNavNumpadPairs) {
    if (vk == p.nav_vk || vk == p.numpad_vk) {
      return extend ? p.nav_key : p.pad_key;
    }
  }
  switch (vk) {
    case GHOST_Win32KeyState::kVkReturn:
      return extend ? GHOST_kKeyNumpadEnter : GHOST_kKeyEnter;
    case GHOST_Win32KeyState::kVkControl:
      return extend ? GHOST_kKeyRightControl : GHOST_kKeyLeftControl;
    case kVkSnapshot:
      return GHOST_kKeyPrintScreen;
    case kVkMultiply:
      return GHOST_kKeyNumpadAsterisk;
    case kVkDivide:
      return GHOST_kKeyNumpadSlash;
    case kVkSlash:
      return GHOST_kKeySlash;
    case kVkMediaPlayPause:
      return GHOST_kKeyMediaPlay;
    default:
      return GHOST_kKeyUnknown;
  }
}

struct Win32DeliveredEvent {
  uint32_t press_serial = 0;
  unsigned int physical_key = 0;
  bool is_inherited = false;
  bool is_repeat = false;
};

struct Win32Harness {
  GHOST_Win32KeyState win32;
  KeyGestures wm_keys;
  std::bitset<256> async_down;

  void activate(const bool active)
  {
    win32.keyboard_activated(
        active,
        [&](const unsigned char vk) { return async_down.test(vk); },
        us_layout_map_vk,
        win32_convert_key);
  }

  void reactivate()
  {
    activate(false);
    activate(true);
  }

  Win32DeliveredEvent deliver(const unsigned char raw_vk,
                              const uint16_t make_code,
                              const bool is_e0,
                              const bool key_down,
                              const bool raw_waiting = false)
  {
    const GHOST_TKey key = win32_convert_key(short(raw_vk), short(make_code), is_e0 ? 1 : 0);
    const GHOST_Win32KeyState::EventDecision d = win32.process_key(
        raw_vk, make_code, is_e0, false, key, key_down);
    auto is_down = [&](const unsigned char vk) { return async_down.test(vk); };
    auto is_waiting = [&]() { return raw_waiting; };
    if (!key_down) {
      if (d.reconcile_vk != 0) {
        win32.forget_inherited_up(d.reconcile_vk, is_down, is_waiting);
      }
      if (d.reconcile_unmapped_vk != 0) {
        win32.forget_inherited_up(d.reconcile_unmapped_vk, is_down, is_waiting);
      }
    }
    win32.mark_delivered(d.source);

    const unsigned int ghost_physical = (d.physical_key != 0) ? (d.physical_key + 1u) : 0u;
    const bool ghost_repeat = d.is_repeat || (key_down && d.is_inherited);
    const uint32_t gesture_key = ghost_physical ?
                                     KeyGestures::key_of_physical(ghost_physical) :
                                     KeyGestures::key_of_ghost(int(key), false);

    Win32DeliveredEvent out;
    out.physical_key = d.physical_key;
    out.is_inherited = d.is_inherited;
    out.is_repeat = ghost_repeat;
    if (!key_down) {
      const uint32_t released = wm_keys.release(gesture_key);
      out.press_serial = d.is_inherited ? 0u : released;
    }
    else {
      out.press_serial = d.is_inherited ? wm_keys.inherit(gesture_key).serial :
                                          wm_keys.press(gesture_key, ghost_repeat).serial;
    }
    return out;
  }
};

}  // namespace

TEST(wm_angelo_key_gesture, win32_scanless_activation_matches_mapped_vks_and_side_modifiers)
{
  /* A MakeCode == 0 packet for a VK with a layout scan ('A', VK_RETURN, VK_LCONTROL) must match
   * the activation snapshot so WM never returns the pre-activation press serial. */
  Win32Harness h;
  h.async_down.set('A');
  h.async_down.set(GHOST_Win32KeyState::kVkReturn);
  h.async_down.set(GHOST_Win32KeyState::kVkLControl);
  const auto pre_a = h.deliver('A', 0, false, true);
  const auto pre_ret = h.deliver(GHOST_Win32KeyState::kVkReturn, 0, false, true);
  const auto pre_lctrl = h.deliver(GHOST_Win32KeyState::kVkControl, 0, false, true);
  ASSERT_NE(pre_a.press_serial, 0u);
  ASSERT_NE(pre_ret.press_serial, 0u);
  ASSERT_NE(pre_lctrl.press_serial, 0u);

  h.reactivate();

  h.async_down.reset('A');
  const auto up_a = h.deliver('A', 0, false, false);
  EXPECT_TRUE(up_a.is_inherited);
  EXPECT_EQ(up_a.physical_key, 0u);
  EXPECT_EQ(up_a.press_serial, 0u);

  h.async_down.set('A');
  const auto fresh_a = h.deliver('A', 0, false, true);
  EXPECT_FALSE(fresh_a.is_inherited);
  EXPECT_FALSE(fresh_a.is_repeat);
  EXPECT_NE(fresh_a.press_serial, pre_a.press_serial);

  const auto inh_ret = h.deliver(GHOST_Win32KeyState::kVkReturn, 0, false, true);
  EXPECT_TRUE(inh_ret.is_inherited);
  EXPECT_TRUE(inh_ret.is_repeat);
  EXPECT_NE(inh_ret.press_serial, pre_ret.press_serial);
  h.async_down.reset(GHOST_Win32KeyState::kVkReturn);
  const auto up_ret = h.deliver(GHOST_Win32KeyState::kVkReturn, 0, false, false);
  EXPECT_FALSE(up_ret.is_inherited);
  EXPECT_EQ(up_ret.press_serial, inh_ret.press_serial);

  h.async_down.set(GHOST_Win32KeyState::kVkRControl);
  const auto fresh_rctrl = h.deliver(GHOST_Win32KeyState::kVkControl, 0, true, true);
  EXPECT_FALSE(fresh_rctrl.is_inherited);
  EXPECT_FALSE(fresh_rctrl.is_repeat);
  h.async_down.reset(GHOST_Win32KeyState::kVkLControl);
  const auto up_lctrl = h.deliver(GHOST_Win32KeyState::kVkControl, 0, false, false);
  EXPECT_TRUE(up_lctrl.is_inherited);
  EXPECT_EQ(up_lctrl.press_serial, 0u);
}

TEST(wm_angelo_key_gesture, win32_unmapped_vk_matches_scanned_and_scanless_and_skips_mouse)
{
  Win32Harness h;
  h.async_down.set(kVkMediaPlayPause);
  ASSERT_NE(h.deliver(kVkMediaPlayPause, 0x22, true, true).press_serial, 0u);

  h.async_down.set(kVkLButton);
  h.reactivate();
  EXPECT_FALSE(h.win32.inherited_vks().test(kVkLButton));
  EXPECT_TRUE(h.win32.inherited_vks().test(kVkMediaPlayPause));
  EXPECT_TRUE(h.win32.unmapped_inherited_vks().test(kVkMediaPlayPause));

  h.async_down.reset(kVkMediaPlayPause);
  const auto up_scanned = h.deliver(kVkMediaPlayPause, 0x22, true, false);
  EXPECT_TRUE(up_scanned.is_inherited);
  EXPECT_EQ(up_scanned.press_serial, 0u);
  EXPECT_FALSE(h.win32.inherited_vks().test(kVkMediaPlayPause));

  h.async_down.set(kVkMediaPlayPause);
  ASSERT_NE(h.deliver(kVkMediaPlayPause, 0, false, true).press_serial, 0u);
  h.reactivate();
  h.async_down.reset(kVkMediaPlayPause);
  const auto up_scanless = h.deliver(kVkMediaPlayPause, 0, false, false);
  EXPECT_TRUE(up_scanless.is_inherited);
  EXPECT_EQ(up_scanless.press_serial, 0u);
}

TEST(wm_angelo_key_gesture, win32_distinct_vks_never_alias_main_slash_and_keypad_divide)
{
  Win32Harness h;
  h.async_down.set(kVkSlash);
  h.activate(true);
  h.async_down.set(kVkDivide);
  const auto fresh_divide = h.deliver(kVkDivide, 0x35, true, true);
  EXPECT_FALSE(fresh_divide.is_inherited);
  EXPECT_FALSE(fresh_divide.is_repeat);
  EXPECT_NE(fresh_divide.press_serial, 0u);

  /* Distinct E0-adjacent pairs (Numpad '*' vs PrintScreen, 'G' vs Media Play) stay separate. */
  h.async_down.reset();
  h.async_down.set(kVkMultiply);
  h.async_down.set('G');
  h.activate(true);
  h.async_down.set(kVkSnapshot);
  EXPECT_FALSE(h.deliver(kVkSnapshot, 0x37, true, true).is_inherited);
  h.async_down.set(kVkMediaPlayPause);
  EXPECT_FALSE(h.deliver(kVkMediaPlayPause, 0x22, true, true).is_inherited);

  /* Both '/' and Divide held: releasing Divide must not clear main '/' marker. */
  h.wm_keys.clear();
  h.async_down.reset();
  h.async_down.set(kVkSlash);
  h.async_down.set(kVkDivide);
  ASSERT_NE(h.deliver(kVkSlash, 0x35, false, true).press_serial, 0u);
  ASSERT_NE(h.deliver(kVkDivide, 0x35, true, true).press_serial, 0u);
  h.reactivate();

  h.async_down.reset(kVkDivide);
  const auto up_divide = h.deliver(kVkDivide, 0x35, true, false);
  EXPECT_TRUE(up_divide.is_inherited);
  EXPECT_EQ(up_divide.press_serial, 0u);

  h.async_down.reset(kVkSlash);
  const auto up_slash = h.deliver(kVkSlash, 0x35, false, false);
  EXPECT_TRUE(up_slash.is_inherited);
  EXPECT_EQ(up_slash.press_serial, 0u);
}

TEST(wm_angelo_key_gesture, win32_dedicated_nav_held_respects_numlock_across_all_keypad_pairs)
{
  /* Activate with ONLY the dedicated nav/editing key held (e.g. Home at E0 47):
   * - Num Lock ON: keypad 7 sends VK_NUMPAD7 at 0x47 (distinct VK) -> fresh press, break closes
   *   its own gesture without reconciling VK_HOME, dedicated Home break stays inherited (0).
   * - Num Lock OFF: keypad 7 sends VK_HOME at 0x47 (same VK) -> matches approximate alias on both
   *   scan code and normalized VK, and break reconciles VK_HOME. */
  for (const NavNumpadPair &pair : kNavNumpadPairs) {
    /* Num Lock ON: only dedicated nav key held at activation, tap keypad digit. */
    {
      Win32Harness h;
      h.async_down.set(pair.nav_vk);
      ASSERT_NE(h.deliver(pair.nav_vk, pair.scan, true, true).press_serial, 0u);
      h.reactivate();

      h.async_down.set(pair.numpad_vk);
      const auto pad_down = h.deliver(pair.numpad_vk, pair.scan, false, true);
      EXPECT_FALSE(pad_down.is_inherited) << "scan 0x" << std::hex << pair.scan;
      EXPECT_FALSE(pad_down.is_repeat) << "scan 0x" << std::hex << pair.scan;
      EXPECT_NE(pad_down.press_serial, 0u);

      h.async_down.reset(pair.numpad_vk);
      const auto pad_up = h.deliver(pair.numpad_vk, pair.scan, false, false);
      EXPECT_FALSE(pad_up.is_inherited);
      EXPECT_EQ(pad_up.press_serial, pad_down.press_serial);
      EXPECT_TRUE(h.win32.inherited_vks().test(pair.nav_vk));

      h.async_down.reset(pair.nav_vk);
      const auto nav_up = h.deliver(pair.nav_vk, pair.scan, true, false);
      EXPECT_TRUE(nav_up.is_inherited);
      EXPECT_EQ(nav_up.press_serial, 0u);
      EXPECT_FALSE(h.win32.inherited_vks().test(pair.nav_vk));
    }

    /* Num Lock OFF: dedicated nav key held -> keypad tap sends nav_vk and matches alias. */
    {
      Win32Harness h;
      h.async_down.set(pair.nav_vk);
      h.activate(true);
      const auto pad_nav_down = h.deliver(pair.nav_vk, pair.scan, false, true);
      EXPECT_TRUE(pad_nav_down.is_inherited);
      EXPECT_TRUE(pad_nav_down.is_repeat);
    }

    /* Num Lock OFF: keypad held at activation (nav_vk at non-E0 scan) -> release inherits &
     * reconciles nav_vk cleanly. */
    {
      Win32Harness h;
      h.async_down.set(pair.nav_vk);
      ASSERT_NE(h.deliver(pair.nav_vk, pair.scan, false, true).press_serial, 0u);
      h.reactivate();

      h.async_down.reset(pair.nav_vk);
      const auto pad_up = h.deliver(pair.nav_vk, pair.scan, false, false);
      EXPECT_TRUE(pad_up.is_inherited);
      EXPECT_EQ(pad_up.press_serial, 0u);
      EXPECT_FALSE(h.win32.inherited_vks().test(pair.nav_vk));
    }
  }
}

TEST(wm_angelo_key_gesture, win32_dual_source_vk_aliases_e0_twin_and_exact_takes_precedence)
{
  Win32Harness h;
  h.async_down.set(GHOST_Win32KeyState::kVkReturn);
  h.activate(true);
  const auto kp_enter = h.deliver(GHOST_Win32KeyState::kVkReturn, 0x1C, true, true);
  EXPECT_TRUE(kp_enter.is_inherited);
  EXPECT_TRUE(kp_enter.is_repeat);

  /* Both VK_LEFT (0x25, visited first) and VK_NUMPAD4 (0x64) held: exact VK_NUMPAD4 owns 0x4B. */
  h.wm_keys.clear();
  h.async_down.reset();
  h.async_down.set(GHOST_Win32KeyState::kVkLeft);
  h.async_down.set(kVkNumpad4);
  ASSERT_NE(h.deliver(kVkNumpad4, 0x4B, false, true).press_serial, 0u);
  h.reactivate();

  const auto it_num4 = h.win32.inherited_sources().find(0x4Bu);
  ASSERT_NE(it_num4, h.win32.inherited_sources().end());
  EXPECT_EQ(it_num4->second.vk, kVkNumpad4);
  EXPECT_TRUE(it_num4->second.is_exact);

  h.async_down.reset(GHOST_Win32KeyState::kVkLeft);
  EXPECT_EQ(h.deliver(GHOST_Win32KeyState::kVkLeft, 0x4B, true, false).press_serial, 0u);
  h.async_down.reset(kVkNumpad4);
  const auto up_num4 = h.deliver(kVkNumpad4, 0x4B, false, false);
  EXPECT_TRUE(up_num4.is_inherited);
  EXPECT_EQ(up_num4.press_serial, 0u);
}

TEST(wm_angelo_key_gesture, win32_layout_switch_mixed_break_and_ordinary_input_fast_path)
{
  Win32Harness h;

  /* Ordinary input with empty activation snapshot never populates `keys_delivered_`. */
  h.activate(true);
  const auto ord_down = h.deliver('A', 0x1E, false, true);
  const auto ord_up = h.deliver('A', 0x1E, false, false);
  EXPECT_EQ(ord_up.press_serial, ord_down.press_serial);
  EXPECT_TRUE(h.win32.keys_delivered().empty());

  /* Layout switch during hold: US 'Q' (0x10) held -> AZERTY 'Q' (0x1E) is fresh, while releasing
   * physical scan 0x10 (now VK 'A') still matches exact entry 0x10. */
  h.async_down.set('Q');
  ASSERT_NE(h.deliver('Q', 0x10, false, true).press_serial, 0u);
  h.reactivate();

  const auto azerty_q = h.deliver('Q', 0x1E, false, true);
  EXPECT_FALSE(azerty_q.is_inherited);
  EXPECT_FALSE(azerty_q.is_repeat);

  h.async_down.reset('Q');
  const auto up_scan10 = h.deliver('A', 0x10, false, false);
  EXPECT_TRUE(up_scan10.is_inherited);
  EXPECT_EQ(up_scan10.press_serial, 0u);
  EXPECT_TRUE(h.win32.inherited_vks().none());
  EXPECT_TRUE(h.win32.keys_delivered().empty());

  /* Mixed make/break after activation: scanned make (0x1E) -> scanless break (0) recovers 0x1E. */
  const auto scanless_up_q = h.deliver('Q', 0, false, false);
  EXPECT_EQ(scanless_up_q.physical_key, 0x1Eu);
  EXPECT_EQ(scanless_up_q.press_serial, azerty_q.press_serial);
  EXPECT_TRUE(h.win32.keys_down().empty());

  /* Queue-drain reconciliation (-1) scans only active inherited VKs and clears delivered set. */
  h.async_down.reset();
  h.async_down.set('A');
  h.async_down.set('G');
  h.activate(true);
  int queried = 0;
  h.async_down.reset('A');
  h.win32.forget_inherited_up(
      -1,
      [&](const unsigned char vk) {
        queried++;
        return h.async_down.test(vk);
      },
      []() { return false; });
  EXPECT_EQ(queried, 2);
  EXPECT_FALSE(h.win32.inherited_vks().test('A'));
  EXPECT_TRUE(h.win32.inherited_vks().test('G'));
  h.async_down.reset('G');
  queried = 0;
  h.win32.forget_inherited_up(
      -1,
      [&](const unsigned char vk) {
        queried++;
        return h.async_down.test(vk);
      },
      []() { return false; });
  EXPECT_EQ(queried, 1);
  EXPECT_TRUE(h.win32.inherited_vks().none());
  EXPECT_TRUE(h.win32.keys_delivered().empty());
}

}  // namespace blender::wm::tests
