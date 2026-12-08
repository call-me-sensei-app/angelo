/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup pythonintern
 *
 * The authority's pointer: the person's moves, warps and presses
 * (`bpy_angelo_guard_authority_core.hh`). Split from the core (500-line rule) in 2.2.0.
 */

#include <algorithm>
#include <utility>

#include "bpy_angelo_guard_authority_core.hh"

namespace blender::angelo_guard {

void Authority::note_move(
    const WindowKey window_key, const int x, const int y, const uint64_t target, const double now)
{
  std::lock_guard lock(mutex_);
  Window &window = windows_[window_key];
  sync(window, now);
  const uint64_t target_before = window.target;
  window.target =
      target; /* Where Blender routes the pointer now, moved or not (a sidebar opened under it). */
  if (!window.button_down) { /* A drag's hold ends once its button is up, release seen or not. */
    std::erase_if(tickets_, [](const Ticket &ticket) { return ticket.gesture; });
  }
  if (!window.pointer_known || window.activation_move) {
    /* Where it came from is unknown, or the activation's own move to where the pointer is now (it
     * may have moved while the window was in the background): never a move into anything. */
    window.pointer_known = true;
    window.activation_move = false;
    window.px = x;
    window.py = y;
    return;
  }
  if (x == window.px && y == window.py) {
    return; /* A refresh, not a move. */
  }
  if (window.active) {
    window.returning =
        false; /* An event after the activation, before any press: it had no press. */
  }
  window.warped = false; /* The person moved it. */
  window.real_move_at = now;
  window.real_x = x;
  window.real_y = y;
  if (window.warp_live) { /* Where it has been since code put it somewhere (`warped_into`). */
    window.warp_x0 = std::min(window.warp_x0, x);
    window.warp_x1 = std::max(window.warp_x1, x);
    window.warp_y0 = std::min(window.warp_y0, y);
    window.warp_y1 = std::max(window.warp_y1, y);
  }
  for (auto &surface : window.surfaces) {
    /* Blender gives the pointer to another region (a sidebar, header, HUD or asset shelf drawn
     * over the surface's, or a popup), or it is over a popup, menu or tooltip (or another
     * surface's own menu): the pointer is over that, not the consent regions beneath. */
    const bool hidden = !owns(window, surface.first, target) ||
                        (!window.covers.empty() && covered(window, x, y, surface.first));
    /* Where it was: on this surface's region only where Blender gave it this surface's region. */
    const bool was_here = owns(window, surface.first, target_before);
    for (Region &region : surface.second) {
      if (hidden || !inside(region.spec, x, y)) {
        region.warped = false; /* Left it: the person's next move in counts again. */
        if (region.spec.shield) {
          region.entered =
              false; /* Leaving a shielded control drops its aim (2.0.1, review M1). */
        }
        continue;
      }
      if (region.warped) {
        continue;
      }
      const double shown = region_shown(window, region);
      if (now - shown >= ARM_SECONDS) {
        region.moved_in = true; /* A real move inside it once it has been there ARM_SECONDS. */
      }
      /* A move into it from outside aims at it whenever it happens (2.0.1: before, only after the
       * shield, so a person who moved onto Approve at once and then clicked was refused); a
       * shielded control's press still waits for SHIELD_SECONDS from when it was first shown
       * (`note_press`). */
      if (!was_here || !inside(region.spec, window.px, window.py)) {
        region.entered = true;
        region.press_aim = -1.0; /* A move in is the person's aim itself. */
      }
      else if (region.spec.shield && now - shown >= SHIELD_SECONDS) {
        /* A real move inside it once its shield has passed, a hand's jitter included, is the
         * person's aim too (the re-review of acd0d465ee9, SHOULD-3): a click refused there
         * recovers without leaving the control. A pointer that never moved still never aims (S1).
         */
        region.entered = true;
        region.press_aim = -1.0;
      }
    }
  }
  window.px = x;
  window.py = y;
}

void Authority::note_warp(const WindowKey window_key, const int x, const int y, const double now)
{
  std::lock_guard lock(mutex_);
  Window &window = windows_[window_key];
  sync(window, now);
  for (auto &surface : window.surfaces) {
    for (Region &region : surface.second) {
      if (inside(region.spec, x, y)) {
        region.entered = false; /* Only the person's own move in from outside arms it again. */
        region.warped = true;
      }
    }
  }
  window.pointer_known = true;
  window.warped = true;
  window.px = x;
  window.py = y;
  window.warp_live = true;
  window.warp_x0 = window.warp_x1 = x;
  window.warp_y0 = window.warp_y1 = y;
}

bool Authority::moved_here_since(const WindowKey window_key,
                                 const int x,
                                 const int y,
                                 const double since) const
{
  std::lock_guard lock(mutex_);
  const auto found = windows_.find(window_key);
  return found != windows_.end() && found->second.real_x == x && found->second.real_y == y &&
         found->second.real_move_at >= since;
}

bool Authority::warped_into(
    const WindowKey window_key, const int x, const int y, const int width, const int height) const
{
  std::lock_guard lock(mutex_);
  const auto found = windows_.find(window_key);
  if (found == windows_.end() || !found->second.warp_live) {
    return false;
  }
  const Window &window = found->second;
  return window.warp_x0 >= x && window.warp_x1 < x + width && window.warp_y0 >= y &&
         window.warp_y1 < y + height;
}

void Authority::note_release(const WindowKey window_key, const double /*now*/)
{
  std::lock_guard lock(mutex_);
  windows_[window_key].button_down = false;
}

bool Authority::note_press(
    const WindowKey window_key, const int x, const int y, const uint64_t target, const double now)
{
  std::lock_guard lock(mutex_);
  Window &window = windows_[window_key];
  window.pressed = now; /* Where the person pressed: a focus report on that control is theirs. */
  window.button_down = true;
  window.press_x = x;
  window.press_y = y;
  window.press_target = target;
  /* The click that brings the window forward, wherever it lands, never grants; it aims at the
   * control under it, so the person's next press there does once its shield has passed. */
  /* Only the press that arrives with the activation brought the window forward (the re-review of
   * acd0d465ee9, SHOULD-1): after Cmd-Tab, a Dock click or `open -a`, the next press is ordinary.
   */
  const bool activating = window.returning &&
                          (!window.active || now - window.activated <= ACTIVATION_PRESS_SECONDS);
  window.returning = false;
  window.press_activating = activating;
  if (activating) {
    window.epoch++;
    window.changed = now; /* Every epoch change is stamped (the re-review of cf980b8, SHOULD A). */
  }
  sync(window, now);
  Region *hit = nullptr;
  for (auto &surface : window.surfaces) {
    if (!owns(window, surface.first, target)) {
      continue; /* Blender gives the press to another region (a sidebar over it, a popup): never
                   this surface's. */
    }
    if (!window.covers.empty() && covered(window, x, y, surface.first)) {
      continue; /* On a popup, menu or tooltip drawn over it: never this surface's press. */
    }
    for (Region &region : surface.second) {
      if (inside(region.spec, x, y)) {
        if (hit != nullptr) {
          return false; /* Two regions under one press: which one was meant is unknown. */
        }
        hit = &region;
      }
    }
  }
  if (hit == nullptr) {
    return false;
  }
  const double shown = region_shown(window, *hit);
  /* A shielded control (an approval's) grants once it has been shown SHIELD_SECONDS and the person
   * aimed at it: moved into it, or brought the window forward with a press on it (below). Any
   * other needs a real move inside it after ARM_SECONDS, as in 2.0.0. */
  /* That press's aim lets a press grant only SHIELD_SECONDS (the longest double-click) after it: a
   * double-click never grants (the break-it review's M1). */
  const bool armed = hit->spec.shield ?
                         (hit->entered && now - shown >= SHIELD_SECONDS &&
                          (hit->press_aim < 0.0 || now - hit->press_aim >= SHIELD_SECONDS)) :
                         hit->moved_in;
  if (activating || hit->warped || !armed) {
    /* A shielded control's press that did not grant aims at it only when it was the click that
     * brought the window forward: the person's next press there grants. Any other press never
     * aims, so presses alone never grant a control that appeared under a resting pointer (the
     * break-it review of ca6f5ff137d, S1); the person moves onto it. Never a pointer code put
     * there. */
    if (hit->spec.shield && !hit->warped && activating) {
      hit->entered = true;
      hit->press_aim = now;
    }
    if (activating) {
      return false;
    }
    /* Not armed: a pointer code put there, a press too soon after it was shown, or no move onto it
     * since. The guard answers it quietly with a hint on the control (`take_unarmed`). */
    unarmed_ = {window_key,
                hit->spec.x,
                hit->spec.y,
                hit->spec.width,
                hit->spec.height,
                hit->spec.idname,
                hit->spec.digest,
                now};
    return false;
  }
  if (unarmed_.window == window_key) {
    unarmed_ = Unarmed(); /* The person's armed press supersedes their too-quick one. */
  }
  push_ticket({hit->spec.idname, hit->spec.digest, now});
  return true;
}

}  // namespace blender::angelo_guard
