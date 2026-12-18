/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup pythonintern
 *
 * The authority's tickets and ledger (`bpy_angelo_guard_authority_core.hh`).
 */

#include <utility>
#include <algorithm>
#include <functional>
#include <limits>

#include "bpy_angelo_guard_authority_core.hh"

namespace blender::angelo_guard {


static thread_local int scope_depth[3] = {0, 0, 0}; /* PERSON, AUTOMATIC, HARNESS. */

bool Authority::inside(const RegionSpec &region, const int x, const int y)
{
  return region.width > 0 && region.height > 0 && region.x <= x && x < region.x + region.width &&
         region.y <= y && y < region.y + region.height;
}

bool Authority::owns(const Window &window, const std::string &surface, const uint64_t target)
{
  const auto found = window.owners.find(surface);
  return (found == window.owners.end() ? 0 : found->second) == target;
}

bool Authority::pointer_on(const Window &window, const std::string &surface, const RegionSpec &spec)
{
  return window.pointer_known && inside(spec, window.px, window.py) && owns(window, surface, window.target);
}

/** When frame `frame` of `window` reached the screen (`Authority::shown`), under the lock. */
static double frame_shown(const int presented,
                          const uint64_t drawing,
                          const double *presents,
                          const uint64_t frame,
                          const double drawn)
{
  if (presented == 0) {
    return drawn; /* A window that never swapped (no screen): the time it was drawn. */
  }
  if (frame >= drawing) {
    return std::numeric_limits<double>::infinity(); /* Not on screen yet. */
  }
  if (drawing - frame > uint64_t(presented)) {
    return -1.0e9; /* Older than the frames kept: on screen longer than any arm waits. */
  }
  return presents[frame % PRESENTS_KEPT];
}

double Authority::region_shown(const Window &window, const Region &region)
{
  /* Its first frame on screen, or later when the window's history started again (`sync`). */
  return std::max(region.since,
                  frame_shown(window.presented, window.frame, window.presents, region.frame,
                              region.since));
}

void Authority::note_presented(const WindowKey window_key, const double now)
{
  std::lock_guard lock(mutex_);
  Window &window = windows_[window_key];
  window.presents[window.frame % PRESENTS_KEPT] = now;
  window.frame++;
  window.presented = std::min(window.presented + 1, PRESENTS_KEPT);
}

uint64_t Authority::drawing_frame(const WindowKey window_key) const
{
  std::lock_guard lock(mutex_);
  const auto found = windows_.find(window_key);
  return found == windows_.end() ? 0 : found->second.frame;
}

uint64_t Authority::epoch(const WindowKey window_key) const
{
  std::lock_guard lock(mutex_);
  const auto found = windows_.find(window_key);
  return found == windows_.end() ? 0 : found->second.epoch;
}

double Authority::shown(const WindowKey window_key, const uint64_t frame, const double drawn) const
{
  std::lock_guard lock(mutex_);
  const auto found = windows_.find(window_key);
  if (found == windows_.end()) {
    return drawn;
  }
  const Window &window = found->second;
  return frame_shown(window.presented, window.frame, window.presents, frame, drawn);
}

void Authority::note_unarmed_button(const WindowKey window_key,
                                    const std::string &idname,
                                    const int x,
                                    const int y,
                                    const int width,
                                    const int height,
                                    const double now)
{
  if (idname.size() > MAX_TEXT) {
    return;
  }
  std::lock_guard lock(mutex_);
  unarmed_ = {window_key, x, y, width, height, idname, std::string(), now};
}

std::optional<Authority::Unarmed> Authority::take_unarmed(const std::string &idname,
                                                          const std::string &digest,
                                                          const double now)
{
  std::lock_guard lock(mutex_);
  if (unarmed_.idname.empty() || unarmed_.idname != idname ||
      now - unarmed_.at > UNARMED_SECONDS || now < unarmed_.at ||
      (!unarmed_.digest.empty() && unarmed_.digest != digest))
  {
    return std::nullopt;
  }
  Unarmed press = unarmed_;
  unarmed_ = Unarmed();
  return press;
}

void Authority::sync(Window &window, const double now)
{
  for (auto &surface : window.surfaces) {
    for (Region &region : surface.second) {
      if (region.epoch != window.epoch) {
        /* Its shield starts again; a shielded control's aim holds while the pointer is still on it
         * (2.0.1). Any other needs its move again, as in 2.0.0. */
        const bool on_it = pointer_on(window, surface.first, region.spec);
        region.epoch = window.epoch;
        region.since = now;
        region.entered = region.entered && on_it && region.spec.shield;
        region.moved_in = false;
        region.press_aim = -1.0;
        drop_tickets(region.spec);
      }
    }
  }
}

bool Authority::set_regions(const WindowKey window_key,
                            const std::string &surface,
                            const std::vector<RegionSpec> &regions,
                            const double now,
                            const uint64_t owner)
{
  if (surface.size() > MAX_TEXT || regions.size() > size_t(MAX_REGIONS_PER_SURFACE)) {
    return false;
  }
  for (const RegionSpec &spec : regions) {
    if (spec.idname.size() > MAX_TEXT || spec.digest.size() > MAX_TEXT) {
      return false;
    }
  }
  std::lock_guard lock(mutex_);
  Window &window = windows_[window_key];
  auto existing = window.surfaces.find(surface);
  if (existing == window.surfaces.end() && window.surfaces.size() >= size_t(MAX_SURFACES)) {
    return false;
  }
  sync(window, now);
  /* The pointer rests where code put it: the person hasn't moved since, or hasn't left the
   * control it landed in (redrawn there with new values, it is the same trap). */
  bool warped_here = window.warped;
  for (const auto &drawn : window.surfaces) {
    for (const Region &before : drawn.second) {
      warped_here = warped_here || (before.warped && inside(before.spec, window.px, window.py));
    }
  }
  warped_here = warped_here && window.pointer_known;
  /* Where it drew them before: a surface drawn in another region now is laid out anew (below). */
  const bool owner_kept = owns(window, surface, owner);
  window.owners[surface] = owner;
  std::vector<Region> next;
  next.reserve(regions.size());
  for (const RegionSpec &spec : regions) {
    Region region{spec, now, window.frame, window.epoch, false};
    /* Drawn under that pointer: as warped into. */
    region.warped = warped_here && inside(spec, window.px, window.py);
    if (existing != window.surfaces.end() && owner_kept) {
      /* The same control drawn where it was, when one is: duplicates of a control prefer it. */
      const Region *same = nullptr;
      for (const Region &before : existing->second) {
        const RegionSpec &old = before.spec;
        if (old.idname == spec.idname && old.digest == spec.digest && old.shield == spec.shield &&
            old.x == spec.x && old.y == spec.y && old.width == spec.width && old.height == spec.height)
        {
          same = &before;
          break;
        }
      }
      if (same != nullptr) {
        region = *same; /* Drawn where it was: its shield and its aim stand. */
        region.spec = spec;
        next.push_back(std::move(region));
        continue;
      }
      for (const Region &before : existing->second) {
        const RegionSpec &old = before.spec;
        if (old.idname != spec.idname || old.digest != spec.digest || old.shield != spec.shield) {
          continue;
        }
        if (!spec.shield) {
          continue; /* Any other control re-laid out starts again, as in 2.0.0 (its ARM). */
        }
        /* Laid out again elsewhere (rows streaming in around its card, a scroll that keeps it in
         * view): it keeps its shield, and its aim only while the pointer was on it before and is on it
         * now (2.0.1: a card that moved on every streamed row dropped every aim). One that arrives
         * under a pointer that was not on it is a new control (the break-it review's M1). */
        const bool before_on = pointer_on(window, surface, old);
        const bool after_on = pointer_on(window, surface, spec);
        if (after_on && !before_on) {
          break; /* `region` as made above: shown now, unaimed. */
        }
        region = before;
        region.spec = spec;
        region.entered = before.entered && before_on && after_on;
        region.moved_in = before.moved_in && before_on && after_on;
        region.warped = (before.warped || warped_here) && after_on;
        break;
      }
    }
    next.push_back(std::move(region));
  }
  window.surfaces[surface] = std::move(next);
  return true;
}

void Authority::note_activate(const WindowKey window_key, const double now)
{
  std::lock_guard lock(mutex_);
  Window &window = windows_[window_key];
  window.epoch++; /* Its controls start their shield again from when the person sees them. */
  window.changed = now;
  window.activated = now;
  window.activation_move = true;
  window.active = true;
  sync(window, now);
}

double Authority::epoch_changed(const WindowKey window_key) const
{
  std::lock_guard lock(mutex_);
  const auto found = windows_.find(window_key);
  return found == windows_.end() ? -1.0e9 : found->second.changed;
}

double Authority::restart_from(const WindowKey window_key, const double now) const
{
  std::lock_guard lock(mutex_);
  const auto found = windows_.find(window_key);
  if (found == windows_.end() || !found->second.active) {
    return now; /* No record, or in the back: nothing in it was seen since any change. */
  }
  return std::min(found->second.changed, now);
}

bool Authority::press_activating(const WindowKey window_key) const
{
  std::lock_guard lock(mutex_);
  const auto found = windows_.find(window_key);
  return found != windows_.end() && found->second.press_activating;
}

bool Authority::returning(const WindowKey window_key) const
{
  std::lock_guard lock(mutex_);
  const auto found = windows_.find(window_key);
  return found != windows_.end() && found->second.returning;
}

void Authority::note_deactivate(const WindowKey window_key, const double now)
{
  std::lock_guard lock(mutex_);
  Window &window = windows_[window_key];
  window.epoch++;
  window.changed = now;
  window.returning = true;
  window.active = false; /* Moves and keys in the background (Windows delivers moves) keep `returning`. */
  for (auto &surface : window.surfaces) { /* The person left: every aim goes (2.0.0's rule). */
    for (Region &region : surface.second) {
      region.entered = false;
      region.moved_in = false;
      region.press_aim = -1.0;
    }
  }
  window.button_down = false;
  window.focus_idname.clear(); /* Focus comes back only by the person's hand. */
  window.focus_digest.clear();
  window.focus_surface.clear();
  window.focus_by_hand = false;
  window.focus_keyed = false;
  window.opened.clear(); /* A popover the person opened closes with focus. */
  std::erase_if(tickets_, [](const Ticket &ticket) { return ticket.gesture; });
}

void Authority::open_surface(const WindowKey window_key, const std::string &surface)
{
  if (surface.empty() || surface.size() > MAX_TEXT) {
    return;
  }
  std::lock_guard lock(mutex_);
  windows_[window_key].opened = surface;
}

void Authority::close_surface(const WindowKey window_key, const std::string &surface)
{
  std::lock_guard lock(mutex_);
  const auto found = windows_.find(window_key);
  if (found == windows_.end() || found->second.opened != surface) {
    return;
  }
  found->second.opened.clear();
  if (found->second.focus_surface == surface) { /* Its focus goes with it. */
    found->second.focus_idname.clear();
    found->second.focus_digest.clear();
    found->second.focus_surface.clear();
    found->second.focus_by_hand = false;
    found->second.focus_keyed = false;
  }
}

void Authority::note_agent_run()
{
  std::lock_guard lock(mutex_);
  for (auto &[key, window] : windows_) {
    window.tabbed = window.pressed = -1.0e9;
    window.focus_idname.clear();
    window.focus_digest.clear();
    window.focus_surface.clear();
    window.focus_by_hand = false;
    window.focus_keyed = false;
    window.opened.clear(); /* A popover open before the script is no longer the person's. */
    window.moved = -1.0e9;
  }
  /* A gesture's next step, and a dialog's confirm, were the person's for what they saw: after an
   * agent turn they need a fresh press (the reviewer's read of f5604750e18). */
  std::erase_if(tickets_, [](const Ticket &ticket) { return ticket.gesture || ticket.dialog; });
}

void Authority::note_outside_work()
{
  std::lock_guard lock(mutex_);
  /* Work from outside the person's input landed (a generation's result, a job's end, an import): a
   * dialog's confirm and a gesture's next step were for what the person saw before it. Their own
   * presses, moves and focus stay theirs: outside work synthesizes no input (the review of a6edbf3). */
  std::erase_if(tickets_, [](const Ticket &ticket) { return ticket.gesture || ticket.dialog; });
}

void Authority::allow_automatic(const std::string &idname)
{
  std::lock_guard lock(mutex_);
  if (idname.size() <= MAX_TEXT &&
      std::find(automatic_.begin(), automatic_.end(), idname) == automatic_.end())
  {
    automatic_.push_back(idname);
  }
}

bool Authority::automatic_allows(const std::string &idname) const
{
  std::lock_guard lock(mutex_);
  return std::find(automatic_.begin(), automatic_.end(), idname) != automatic_.end();
}

void Authority::forget_window(const WindowKey window_key)
{
  std::lock_guard lock(mutex_);
  windows_.erase(window_key);
  if (unarmed_.window == window_key) {
    unarmed_ = Unarmed();
  }
}

Authority::Readout Authority::readout(const WindowKey window_key) const
{
  std::lock_guard lock(mutex_);
  Readout readout;
  const auto found = windows_.find(window_key);
  if (found == windows_.end()) {
    return readout;
  }
  const Window &window = found->second;
  readout.known = true;
  readout.epoch = window.epoch;
  readout.frame = window.frame;
  readout.presented = window.presented;
  if (window.presented > 0 && window.frame > 0) {
    readout.last_present = window.presents[(window.frame - 1) % PRESENTS_KEPT];
  }
  readout.activated = window.activated;
  readout.changed = window.changed;
  readout.real_move_at = window.real_move_at;
  readout.real_x = window.real_x;
  readout.real_y = window.real_y;
  readout.px = window.px;
  readout.py = window.py;
  readout.active = window.active;
  readout.returning = window.returning;
  readout.activation_move = window.activation_move;
  readout.pointer_known = window.pointer_known;
  return readout;
}

void Authority::reset()
{
  std::lock_guard lock(mutex_);
  automatic_.clear();
  windows_.clear();
  tickets_.clear();
  ledger_.clear();
  ledger_keys_ = 0;
  unarmed_ = Unarmed();
}

std::string to_hex(const uint8_t digest[32])
{
  static constexpr char digits[] = "0123456789abcdef";
  std::string hex(64, '0');
  for (int i = 0; i < 32; i++) {
    hex[2 * i] = digits[digest[i] >> 4];
    hex[2 * i + 1] = digits[digest[i] & 0xf];
  }
  return hex;
}

Authority &authority()
{
  static Authority one;
  return one;
}

Scope::Scope(const Kind kind) : kind_(kind)
{
  scope_depth[kind_]++;
}

Scope::~Scope()
{
  scope_depth[kind_]--;
}

bool Scope::active()
{
  return scope_depth[PERSON] > 0 || scope_depth[AUTOMATIC] > 0 || scope_depth[HARNESS] > 0;
}

bool Scope::person()
{
  return scope_depth[PERSON] > 0 || scope_depth[HARNESS] > 0;
}

bool Scope::harness()
{
  return scope_depth[HARNESS] > 0;
}

static thread_local std::string scope_control; /* Scope::control(): the innermost person grant's control. */

const std::string &Scope::control()
{
  return scope_control;
}

Scope::Control::Control(std::string value) : previous_(std::move(scope_control))
{
  scope_control = std::move(value);
}

Scope::Control::~Control()
{
  scope_control = std::move(previous_);
}

bool Scope::admits_operator(const Authority &authority, const std::string &idname)
{
  if (scope_depth[PERSON] > 0 || scope_depth[HARNESS] > 0) {
    return true;
  }
  return scope_depth[AUTOMATIC] > 0 && authority.automatic_allows(idname);
}

}  // namespace blender::angelo_guard
