/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup wm
 */

#include "WM_angelo_key_gesture.hh"

namespace blender::wm {

/* Serials stay within RNA's non-negative int range and skip 0 ("never seen"). */
static constexpr uint32_t SERIAL_MAX = 0x7fffffffu;

KeyGesture KeyGestures::press(const uint32_t key, const bool continues)
{
  if (continues) {
    if (const uint32_t *serial = held_.lookup_ptr(key)) {
      return {*serial, true};
    }
  }
  /* A new physical press, or a flagged one whose hold this process never saw (inherited: held). */
  const uint32_t serial = new_serial();
  held_.add_overwrite(key, serial);
  return {serial, continues};
}

KeyGesture KeyGestures::inherit(const uint32_t key)
{
  const uint32_t serial = new_serial();
  held_.add_overwrite(key, serial);
  return {serial, true};
}

uint32_t KeyGestures::new_serial()
{
  uint32_t serial = next_;
  /* Before a wrap serials only grow: none is live. Past one, never a live serial. */
  for (int64_t tries = 0; wrapped_ && tries <= held_.size(); tries++) {
    bool live = false;
    for (const uint32_t held : held_.values()) {
      live = live || (held == serial);
    }
    if (!live) {
      break;
    }
    serial = (serial >= SERIAL_MAX) ? 1 : serial + 1;
  }
  if (serial >= SERIAL_MAX) {
    wrapped_ = true;
  }
  next_ = (serial >= SERIAL_MAX) ? 1 : serial + 1;
  return serial;
}

uint32_t KeyGestures::release(const uint32_t key)
{
  return held_.pop_default(key, 0);
}

void KeyGestures::clear()
{
  held_.clear();
}

KeyGestures &key_gestures()
{
  static KeyGestures gestures;
  return gestures;
}

}  // namespace blender::wm
