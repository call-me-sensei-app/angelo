/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup pythonintern
 *
 * The authority's keyboard (`bpy_angelo_guard_authority_core.hh`, "the keyboard"): which keys a
 * window took, which control has focus and whether it is the person's, and when an activation key
 * mints its focus's ticket. Split from the core (500-line rule) in 2.2.0.
 */

#include <algorithm>

#include "bpy_angelo_guard_authority_core.hh"

namespace blender::angelo_guard {

void Authority::set_key_types(const KeyTypes &types)
{
  std::lock_guard lock(mutex_);
  keys_ = types;
}

void Authority::note_key(const WindowKey window_key, const int event_type, const double now)
{
  std::lock_guard lock(mutex_);
  Window &window = windows_[window_key];
  if (window.active) {
    window.returning = false; /* A key after the activation, before any press: it had no press. */
  }
  if (event_type == keys_.tab && keys_.tab != 0) {
    window.tabbed = now;
    window.tab_surface.clear(); /* Until a surface's handler takes it (`take_tab`). */
    return;
  }
  bool activates = false, moves = false;
  for (const int key : keys_.activate) {
    activates = activates || (key != 0 && key == event_type);
  }
  for (const int key : keys_.move) {
    moves = moves || (key != 0 && key == event_type);
  }
  if (moves) {
    window.moved = now; /* The person's own key moves the focus in their popover (`focus`). */
  }
  /* A movement key acts only on a moving control (a slider) of a popover the person opened. */
  activates = activates || (moves && window.focus_moves && !window.opened.empty() &&
                            window.focus_surface == window.opened);
  /* Losing window focus already cleared it; the person Tabs back to the control. */
  if (!activates || window.focus_idname.empty()) {
    return;
  }
  sync(window, now); /* An epoch change since the last draw restarts every shown time first. */
  /* The focused control as drawn now: the latest shown of its regions (a scroll that brought it
   * into view, a cover's close, a window focus change all show it again). */
  const Region *focused = nullptr;
  double shown_at = 0.0;
  const auto surface = window.surfaces.find(window.focus_surface);
  if (surface != window.surfaces.end()) {
    for (const Region &region : surface->second) {
      if (region.spec.idname == window.focus_idname && region.spec.digest == window.focus_digest &&
          (focused == nullptr || region_shown(window, region) > shown_at))
      {
        focused = &region;
        shown_at = region_shown(window, region);
      }
    }
  }
  /* A ticket only for a control drawn now (the review of c846441acc8, N-a): a focus whose control
   * went away or is not presented yet takes no key. */
  if (focused == nullptr) {
    return;
  }
  /* Covered by a temporary region (a tooltip, a menu), it takes no key, as no press there counts.
   */
  if (!window.covers.empty()) {
    const RegionSpec &spec = focused->spec;
    if (covered(window, spec.x + spec.width / 2, spec.y + spec.height / 2, window.focus_surface)) {
      return;
    }
  }
  /* Focus the person's own Tab, key or press moved there is like a click after their move onto
   * it: it grants once the control has been on screen for the shield (`ARM_SECONDS` without one),
   * and an arrow-focused unshielded row inside their opened popover grants immediately once its
   * frame has been presented (Select model: Down + Return without waiting 300 ms); a frame not on
   * screen yet never passes in either case. Focus admitted any other way (a cursor row an opened
   * popover's rebuild moved) waits the shield from when it arrived or was shown, whichever is
   * later, as before. */
  const double wait = focused->spec.shield ? SHIELD_SECONDS : ARM_SECONDS;
  const bool presented = shown_at <= now;
  const bool ready = now - std::max(window.focus_since, shown_at) >= SHIELD_SECONDS ||
                     (window.focus_by_hand && now - shown_at >= wait) ||
                     (window.focus_keyed && !focused->spec.shield && presented);
  if (!ready) {
    const RegionSpec &spec =
        focused->spec; /* Answered quietly with a hint, as a click too soon. */
    unarmed_ = {
        window_key, spec.x, spec.y, spec.width, spec.height, spec.idname, spec.digest, now, true};
    return;
  }
  push_ticket({window.focus_idname, window.focus_digest, now});
}

bool Authority::focus(const WindowKey window_key,
                      const std::string &surface,
                      const std::string &idname,
                      const std::string &digest,
                      const double now,
                      const bool moves)
{
  std::lock_guard lock(mutex_);
  Window &window = windows_[window_key];
  if (!idname.empty() && idname == window.focus_idname && digest == window.focus_digest &&
      surface == window.focus_surface)
  {
    window.focus_moves = moves;
    return true; /* The same focus reported again (a redraw): it stands, its shield as it was. */
  }
  if (idname.empty() && surface != window.focus_surface) {
    return false; /* Nothing focused on another surface: the focus held elsewhere stands. */
  }
  window.focus_idname.clear();
  window.focus_digest.clear();
  window.focus_surface.clear();
  window.focus_moves = false;
  window.focus_by_hand = false;
  window.focus_keyed = false;
  if (idname.empty() || idname.size() > MAX_TEXT || digest.size() > MAX_TEXT) {
    return false;
  }
  /* In a popover or list the person opened, its focus moves only by their keys or pointer. */
  const bool tabbed = now - window.tabbed <= FOCUS_SECONDS && now >= window.tabbed &&
                      !window.tab_surface.empty() && window.tab_surface == surface;
  bool persons = (!window.opened.empty() && surface == window.opened) || tabbed;
  bool pressed_in = false;
  if (!tabbed && now - window.pressed <= FOCUS_SECONDS && now >= window.pressed) {
    const auto found = window.surfaces.find(surface);
    if (found != window.surfaces.end()) {
      const bool here = owns(window, surface, window.press_target);
      for (const Region &region : found->second) {
        pressed_in = pressed_in ||
                     (here && region.spec.idname == idname && region.spec.digest == digest &&
                      inside(region.spec, window.press_x, window.press_y));
      }
    }
  }
  persons = persons || pressed_in;
  if (!persons) {
    return false; /* Code moved it: no key on it grants. */
  }
  window.focus_idname = idname;
  window.focus_digest = digest;
  window.focus_surface = surface;
  window.focus_moves = moves;
  /* Focus the person's own key just moved inside their popover is theirs at once on a presented
   * unshielded row (Down, Down, Return in Select model) and still waits SHIELD_SECONDS on a
   * shielded row (Revise plan, Stop planning); focus that arrived any other way waits the shield
   * from when it arrived or was shown, whichever is later. */
  const bool keyed = !window.opened.empty() && surface == window.opened &&
                     now - window.moved <= FOCUS_SECONDS && now >= window.moved;
  window.focus_since = now;
  window.focus_by_hand = tabbed || pressed_in || keyed;
  window.focus_keyed = keyed;
  /* A Tab or movement key explains one focus change: once it has, the next change is code's (a
   * list rebuilt under its index-kept cursor), however soon (the review of 395860caf94, N2). Down,
   * Down, Return still works: each Down is a key of its own. */
  if (tabbed) {
    window.tab_surface.clear();
  }
  if (keyed) {
    window.moved = -1.0e9;
  }
  return true;
}

void Authority::tab_dispatch(const WindowKey window_key, const bool on)
{
  std::lock_guard lock(mutex_);
  windows_[window_key].tab_dispatching = on;
}

bool Authority::take_tab(const WindowKey window_key, const std::string &surface, const double now)
{
  if (surface.empty() || surface.size() > MAX_TEXT) {
    return false;
  }
  std::lock_guard lock(mutex_);
  Window &window = windows_[window_key];
  if (!window.tab_dispatching || now - window.tabbed > FOCUS_SECONDS || now < window.tabbed) {
    return false; /* No real Tab is being handled: code cannot claim one. */
  }
  window.tab_surface = surface;
  return true;
}

}  // namespace blender::angelo_guard
