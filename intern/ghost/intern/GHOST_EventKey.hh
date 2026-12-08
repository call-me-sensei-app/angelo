/* SPDX-FileCopyrightText: 2001-2002 NaN Holding BV. All rights reserved.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup GHOST
 * Declaration of GHOST_EventKey class.
 */

#pragma once

#include <cstring>

#include "GHOST_Event.hh"

/**
 * Key event.
 */
class GHOST_EventKey : public GHOST_Event {
 public:
  /**
   * Constructor.
   * \param msec: The time this event was generated.
   * \param type: The type of key event.
   * \param key: The key code of the key.
   * \param is_repeat: Enabled for key repeat events (only for press events).
   */
  GHOST_EventKey(
      uint64_t msec, GHOST_TEventType type, GHOST_IWindow *window, GHOST_TKey key, bool is_repeat)
      : GHOST_Event(msec, type, window)
  {
    key_event_data_.key = key;
    key_event_data_.utf8_buf[0] = '\0';
    key_event_data_.is_repeat = is_repeat;
    key_event_data_.from_ndof = false;
    key_event_data_.is_continuation = false;
    key_event_data_.is_inherited = false;
    key_event_data_.is_state_repair = false;
    key_event_data_.physical_key = 0;
    data_ = &key_event_data_;
  }

  /**
   * Constructor.
   * \param msec: The time this event was generated.
   * \param type: The type of key event.
   * \param key: The key code of the key.
   * \param is_repeat: Enabled for key repeat events (only for press events).
   * \param utf8_buf: The text associated with this key event (only for press events).
   */
  GHOST_EventKey(uint64_t msec,
                 GHOST_TEventType type,
                 GHOST_IWindow *window,
                 GHOST_TKey key,
                 bool is_repeat,
                 const char utf8_buf[6])
      : GHOST_Event(msec, type, window)
  {
    key_event_data_.key = key;
    if (utf8_buf) {
      memcpy(key_event_data_.utf8_buf, utf8_buf, sizeof(key_event_data_.utf8_buf));
    }
    else {
      key_event_data_.utf8_buf[0] = '\0';
    }
    key_event_data_.is_repeat = is_repeat;
    key_event_data_.from_ndof = false;
    key_event_data_.is_continuation = false;
    key_event_data_.is_inherited = false;
    key_event_data_.is_state_repair = false;
    key_event_data_.physical_key = 0;
    data_ = &key_event_data_;
  }

  /** The key comes from an NDOF device's button, not the keyboard (#GHOST_TEventKeyData::from_ndof). */
  void setFromNDOF()
  {
    key_event_data_.from_ndof = true;
  }

  /** It continues the previous key event's press (#GHOST_TEventKeyData::is_continuation). */
  void setContinuation()
  {
    key_event_data_.is_continuation = true;
  }

  /** A key down before the keyboard came (#GHOST_TEventKeyData::is_inherited): its press is a repeat
   * too; its release ends a gesture Blender never saw begin. */
  void setInherited()
  {
    key_event_data_.is_inherited = true;
    if (type_ == GHOST_kEventKeyDown) {
      key_event_data_.is_repeat = true;
    }
  }

  /** The platform's number for the physical key (#GHOST_TEventKeyData::physical_key). */
  void setPhysicalKey(const unsigned int code)
  {
    key_event_data_.physical_key = code + 1;
  }

  /** A modifier-state repair, no physical key (#GHOST_TEventKeyData::is_state_repair). */
  void setStateRepair()
  {
    key_event_data_.is_state_repair = true;
  }

 protected:
  /** The key event data. */
  GHOST_TEventKeyData key_event_data_;
};
