/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * \ingroup wm
 *
 * One physical key gesture per press: the window manager gives every keyboard #wmEvent a press
 * serial (#wmEvent::press_serial), shared by the press, its auto-repeats and its key-up. It is
 * metadata only: the event's own repeat flag, keymaps, queue coalescing and click/drag detection are
 * exactly as before.
 *
 * The window manager sees every keyboard event GHOST delivers to any of its windows before any
 * handler can consume it, so the serial survives what a Python surface cannot see (a modal that
 * takes a key-up, a key held over another editor). A surface that arms a control on a press acts only
 * on a key-up carrying the same serial, and takes a press as the key's own (not a repeat) when its
 * serial is new and the platform does not flag it.
 *
 * A gesture is identified by its physical source before any logical mapping: the platform's number for
 * the physical key where GHOST has it (#GHOST_TEventKeyData::physical_key: a layout change during a
 * hold names the same gesture), else GHOST's own key (left
 * and right Super are distinct there though the window manager maps them to one event type; main
 * and keypad Enter are distinct in both) and whether an NDOF device's button sent it, so the
 * keyboard's Return and an NDOF Enter, or the top-row 1 and keypad 1 (numpad emulation maps one onto
 * the other), are separate gestures.
 *
 * What starts a gesture is the platform's own word, in event order: a press the platform does not
 * flag as a repeat (nor as the continuation of one press, #GHOST_TEventKeyData::is_continuation:
 * an input method's later characters) is a new physical press, with a new serial, even while a hold
 * of that key is remembered (its key-up went to another application). A flagged press continues the
 * held gesture; one with no remembered hold (a key held when a window gained the keyboard) starts a
 * new serial marked held, never a fresh press. A key the platform reports already down when the
 * application gained the keyboard (#GHOST_TEventKeyData::is_inherited) starts a new held serial
 * too, replacing any hold remembered from before: the key may have gone up and down elsewhere; an
 * inherited key's release with no press since has serial 0. So no window's focus change has to clear anything (another window's hold, begun after the change, is
 * never erased), and no timer decides that a key went up. An event that only repairs a window's
 * modifier state (#GHOST_TEventKeyData::is_state_repair) touches no gesture and has serial 0.
 *
 * A gesture never spans a keyboard focus change: the backends mark a key already down when the
 * keyboard comes as inherited at its first event since (X11: the KeymapNotify after every FocusIn;
 * Wayland: every keyboard enter; Win32 and Cocoa: application activation, by source), and fold an
 * X11 core auto-repeat's KeyRelease/KeyPress pair into one repeat. An NDOF key's release goes to the
 * window that got its press unless the keyboard moved since or the window closed. Cost: a hash-map
 * lookup and an insertion or removal per
 * event; a new serial scans the few held keys only after the serials wrapped.
 */

#include <cstdint>

#include "BLI_map.hh"

namespace blender::wm {

struct KeyGesture {
  /** Shared by a press, its repeats and its key-up: 1..0x7fffffff; 0 for a key-up whose press was
   * never seen (it matches no armed press). */
  uint32_t serial = 0;
  /** This press continues a held gesture (its serial was seen before). */
  bool held = false;
};

class KeyGestures {
 public:
  /** A key press of ``key`` (a physical source: #KeyGestures::key_of). ``continues``: the platform
   * flagged it a repeat, or the continuation of one press. */
  KeyGesture press(uint32_t key, bool continues);
  /** The press of a key already down when the application gained the keyboard
   * (#GHOST_TEventKeyData::is_inherited): a new serial marked held, replacing any hold remembered
   * from before (its key-up may have gone elsewhere and the key been pressed again). */
  KeyGesture inherit(uint32_t key);
  /** A key-up: the serial of the press it ends (0 when that press was never seen). */
  uint32_t release(uint32_t key);
  /** Every held key is let go (tests). */
  void clear();
  int held_count() const
  {
    return int(held_.size());
  }
  /** Tests: the next serial handed out (to check the wrap). */
  void set_next_serial(const uint32_t serial)
  {
    next_ = serial;
    wrapped_ = true; /* As after a wrap: the live-serial check applies. */
  }
  /** The source of a key event that carries the platform's physical key number
   * (#GHOST_TEventKeyData::physical_key, non-zero): independent of layout and modifiers, so a layout
   * change during a hold names the same gesture. Its own space beside GHOST's keys. */
  static uint32_t key_of_physical(unsigned int physical_key)
  {
    return (uint32_t(physical_key) & 0xffffu) | 0x40000u;
  }
  /** The physical source of a GHOST key event: GHOST's own key (before the window manager's
   * mapping and numpad emulation) and whether NDOF sent it. */
  static uint32_t key_of_ghost(int ghost_key, bool from_ndof)
  {
    return (uint32_t(ghost_key) & 0xffffu) | (from_ndof ? 0x10000u : 0u);
  }
  /** The source of a simulated event, which has only the window manager's type: its own space. */
  static uint32_t key_of_simulated(int event_type)
  {
    return (uint32_t(event_type) & 0xffffu) | 0x20000u;
  }

 private:
  uint32_t new_serial();

  Map<uint32_t, uint32_t> held_;
  uint32_t next_ = 1;
  /** Serials have wrapped past SERIAL_MAX: a new one may meet a live one (only then scanned). */
  bool wrapped_ = false;
};

/** The process's tracker: one window manager, every window. Main thread only. */
KeyGestures &key_gestures();

}  // namespace blender::wm
