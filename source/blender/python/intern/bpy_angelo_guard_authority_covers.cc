/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup pythonintern
 *
 * The authority's covers: temporary regions drawn over others
 * (`bpy_angelo_guard_authority_core.hh`). Split from the core (500-line rule) in 2.2.0.
 */

#include <algorithm>
#include <utility>

#include "bpy_angelo_guard_authority_core.hh"

namespace blender::angelo_guard {

bool Authority::covered(const Window &window, const int x, const int y, const std::string &surface)
{
  for (const auto &entry : window.covers) {
    const Cover &cover = entry.second;
    if (cover.restart_only) {
      continue; /* An overlapping region: Blender's routing decides where its input goes (`owns`).
                 */
    }
    if (cover.surface == surface && !surface.empty()) {
      continue; /* A surface's own menu is drawn over its own controls by that surface itself. */
    }
    if (x >= cover.x && x < cover.x + cover.width && y >= cover.y && y < cover.y + cover.height) {
      return true;
    }
  }
  return false;
}

void Authority::drop_tickets(const RegionSpec &region)
{
  std::erase_if(tickets_, [&](const Ticket &ticket) {
    return !ticket.dialog && ticket.idname == region.idname && ticket.digest == region.digest;
  });
}

void Authority::restart_covered(Window &window, const Cover &cover, const double now)
{
  for (auto &surface : window.surfaces) {
    if (!cover.surface.empty() && surface.first == cover.surface) {
      continue; /* Its own surface's regions were never covered by it. */
    }
    for (Region &region : surface.second) {
      const RegionSpec &spec = region.spec;
      if (spec.x < cover.x + cover.width && cover.x < spec.x + spec.width &&
          spec.y < cover.y + cover.height && cover.y < spec.y + spec.height)
      {
        /* On screen again from now and the window's next frame, which its close draws: not aimed
         * at, not moved into, shielded again (as `sync` restarts a region, and the button fix
         * counts). */
        region.since = std::max(region.since, now);
        region.frame = window.frame;
        region.entered = false;
        region.moved_in = false;
        region.press_aim = -1.0;
        drop_tickets(spec); /* A press Blender gave a modal handler (a menu's outside click) minted
                               for nothing seen. */
      }
    }
  }
}

void Authority::set_cover(const WindowKey window_key,
                          const uint64_t key,
                          const int x,
                          const int y,
                          const int width,
                          const int height,
                          const double now,
                          const bool restart_only)
{
  std::lock_guard lock(mutex_);
  Window &window = windows_[window_key];
  const Cover cover{x, y, width, height, {}, restart_only};
  const auto found = window.covers.find(key);
  if (found != window.covers.end()) {
    const Cover &old = found->second;
    if (old.x == x && old.y == y && old.width == width && old.height == height &&
        old.restart_only == restart_only)
    {
      return; /* Drawn where it was (every redraw). */
    }
    restart_covered(window, old, now); /* Moved or resized: what it covered there is seen again. */
  }
  window.covers[key] = cover;
}

std::vector<Authority::Rect> Authority::sync_covers(const WindowKey window_key,
                                                    const std::vector<DrawnCover> &drawn,
                                                    const double now)
{
  return sync_covers(window_key, drawn, nullptr, now);
}

std::vector<Authority::Rect> Authority::sync_covers(const WindowKey window_key,
                                                    const std::vector<DrawnCover> &drawn,
                                                    const std::vector<uint64_t> &visible,
                                                    const double now)
{
  return sync_covers(window_key, drawn, &visible, now);
}

std::vector<Authority::Rect> Authority::sync_covers(const WindowKey window_key,
                                                    const std::vector<DrawnCover> &drawn,
                                                    const std::vector<uint64_t> *visible,
                                                    const double now)
{
  std::vector<uint64_t> gone;
  std::vector<Rect> uncovered; /* Where a restart-only cover was, gone or moved. */
  const auto shown = [&](const uint64_t region) {
    return visible == nullptr ||
           std::find(visible->begin(), visible->end(), region) != visible->end();
  };
  {
    std::lock_guard lock(mutex_);
    const auto window = windows_.find(window_key);
    if (window != windows_.end()) {
      Window &w = window->second;
      /* Consent regions of a surface whose region is gone: forgotten (its pointer may be reused).
       */
      for (auto surface = w.surfaces.begin(); surface != w.surfaces.end();) {
        const auto owner = w.owners.find(surface->first);
        if (owner != w.owners.end() && owner->second != 0 && !shown(owner->second)) {
          w.owners.erase(owner);
          surface = w.surfaces.erase(surface);
        }
        else {
          ++surface;
        }
      }
      for (const auto &entry : w.covers) {
        if (!entry.second.surface.empty()) {
          /* A canvas surface's own menu: its surface sets and clears it (`surface_cover`), unless
           * its region is gone and no close was reported. */
          if (!shown(entry.second.owner)) {
            gone.push_back(entry.first);
          }
          continue;
        }
        const Cover &old = entry.second;
        const auto now_drawn = std::find_if(
            drawn.begin(), drawn.end(), [&](const DrawnCover &cover) {
              return cover.key == entry.first;
            });
        if (now_drawn == drawn.end()) {
          gone.push_back(entry.first);
        }
        if (old.restart_only &&
            (now_drawn == drawn.end() || now_drawn->x != old.x || now_drawn->y != old.y ||
             now_drawn->width != old.width || now_drawn->height != old.height))
        {
          uncovered.push_back({entry.first, old.x, old.y, old.width, old.height});
        }
      }
    }
  }
  for (const uint64_t key : gone) {
    clear_cover(window_key, key, now);
  }
  for (const DrawnCover &cover : drawn) {
    set_cover(window_key,
              cover.key,
              cover.x,
              cover.y,
              cover.width,
              cover.height,
              now,
              cover.restart_only);
  }
  return uncovered;
}

void Authority::surface_cover(const WindowKey window_key,
                              const std::string &surface,
                              const int x,
                              const int y,
                              const int width,
                              const int height,
                              const double now,
                              const uint64_t owner)
{
  /* Keyed apart from any region pointer (the top bit), one per surface. */
  const uint64_t key = uint64_t(std::hash<std::string>{}(surface)) | (uint64_t(1) << 63);
  if (width <= 0 || height <= 0) {
    clear_cover(window_key, key, now);
    return;
  }
  std::lock_guard lock(mutex_);
  Window &window = windows_[window_key];
  const auto found = window.covers.find(key);
  if (found != window.covers.end()) {
    const Cover &old = found->second;
    if (old.x == x && old.y == y && old.width == width && old.height == height &&
        old.owner == owner)
    {
      return;
    }
    restart_covered(window, old, now);
  }
  window.covers[key] = Cover{x, y, width, height, surface, false, owner};
}

void Authority::clear_cover(const WindowKey window_key, const uint64_t key, const double now)
{
  std::lock_guard lock(mutex_);
  const auto window = windows_.find(window_key);
  if (window == windows_.end()) {
    return;
  }
  const auto found = window->second.covers.find(key);
  if (found == window->second.covers.end()) {
    return;
  }
  const Cover cover = found->second;
  window->second.covers.erase(found);
  restart_covered(window->second, cover, now);
}

}  // namespace blender::angelo_guard
