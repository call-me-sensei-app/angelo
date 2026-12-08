/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup wm
 *
 * Manages a per-window tool-tip.
 */

#include "MEM_guardedalloc.h"

#include <algorithm>
#include <array>
#include <cstdint>
#include <string>

#include "BLI_listbase.hh"
#include "BLI_math_vector_c.hh"
#include "BLI_math_vector_types.hh"
#include "BLI_rect.hh"
#include "BLI_string_ref.hh"
#include "BLI_time.hh"

#include "DNA_screen_types.h"
#include "DNA_userdef_types.h"
#include "DNA_windowmanager_types.h"

#include "BKE_context.hh"
#include "BKE_global.hh"
#include "BKE_screen.hh"
#include "BKE_wm_runtime.hh"

#include "ED_screen.hh"

#include "UI_interface.hh"

#include "WM_api.hh"
#include "WM_types.hh"
#include "wm_event_types.hh"

namespace blender {

static double g_tooltip_time_closed;
double WM_tooltip_time_closed()
{
  return g_tooltip_time_closed;
}

static std::uint64_t g_tooltip_font_revision;

void WM_tooltip_font_reloaded()
{
  g_tooltip_font_revision++;
}

std::uint64_t WM_tooltip_font_revision()
{
  return g_tooltip_font_revision;
}

static ARegion *script_tip_init(bContext *C, ARegion *, int *, double *, bool *r_exit_on_event);

static bool script_tip_owns(const bScreen *screen)
{
  return screen != nullptr && screen->tool_tip != nullptr && screen->tool_tip->init == script_tip_init;
}

static void script_tip_cancel_transfer(wmWindowManager *wm, wmWindow *win)
{
  wmTimer *&timer = win->runtime->script_tip_transfer;
  if (timer != nullptr) {
    WM_event_timer_remove(wm, win, timer);
    timer = nullptr;
  }
}

static void script_tip_reset(wmWindowManager *wm, wmWindow *win)
{
  script_tip_cancel_transfer(wm, win);
  bke::WindowRuntime &runtime = *win->runtime;
  runtime.script_tip_text.clear();
  runtime.script_tip_area = nullptr;
  runtime.script_tip_region = nullptr;
  runtime.script_tip_renewed = false;
  runtime.script_tip_suppressed = false;
}

static void tooltip_timer_remove(wmWindowManager *wm, wmWindow *win, bScreen *screen)
{
  if (screen != nullptr && screen->tool_tip != nullptr && screen->tool_tip->timer != nullptr) {
    WM_event_timer_remove(wm, win, screen->tool_tip->timer);
    screen->tool_tip->timer = nullptr;
  }
}

static void tooltip_clear(bContext *C, wmWindow *win, bScreen *screen)
{
  tooltip_timer_remove(CTX_wm_manager(C), win, screen);
  if (screen != nullptr && screen->tool_tip != nullptr) {
    if (screen->tool_tip->region != nullptr) {
      ui::tooltip_free(C, screen, screen->tool_tip->region);
      g_tooltip_time_closed = BLI_time_now_seconds();
    }
    MEM_delete(screen->tool_tip);
    screen->tool_tip = nullptr;
  }
}

void WM_tooltip_immediate_init(
    bContext *C, wmWindow *win, ScrArea *area, ARegion *region, wmTooltipInitFn init)
{
  bScreen *screen = WM_window_get_active_screen(win);
  if (script_tip_owns(screen)) {
    WM_tooltip_clear(C, win);
  }
  tooltip_timer_remove(CTX_wm_manager(C), win, screen);
  if (screen->tool_tip == nullptr) {
    screen->tool_tip = MEM_new_zeroed<wmTooltipState>(__func__);
  }
  screen->tool_tip->area_from = area;
  screen->tool_tip->region_from = region;
  screen->tool_tip->init = init;
  WM_tooltip_init(C, win);
}

static void tooltip_timer_start(wmWindowManager *wm,
                                wmWindow *win,
                                bScreen *screen,
                                ScrArea *area,
                                ARegion *region,
                                wmTooltipInitFn init,
                                const double delay)
{
  tooltip_timer_remove(wm, win, screen);
  if (screen->tool_tip == nullptr) {
    screen->tool_tip = MEM_new_zeroed<wmTooltipState>(__func__);
  }
  screen->tool_tip->area_from = area;
  screen->tool_tip->region_from = region;
  screen->tool_tip->timer = WM_event_timer_add(wm, win, TIMER, delay);
  screen->tool_tip->init = init;

  /* Mouse position will be updated when the tooltip is shown, but save now
   * because we cancel the showing if there is movement before timer expiry. */
  copy_v2_v2_int(screen->tool_tip->event_xy, win->runtime->eventstate->xy);
}

void WM_tooltip_timer_init_ex(
    bContext *C, wmWindow *win, ScrArea *area, ARegion *region, wmTooltipInitFn init, double delay)
{
  bScreen *screen = WM_window_get_active_screen(win);
  if (init != script_tip_init && script_tip_owns(screen)) {
    WM_tooltip_clear(C, win);
  }
  tooltip_timer_start(CTX_wm_manager(C), win, screen, area, region, init, delay);
}

void WM_tooltip_timer_init(
    bContext *C, wmWindow *win, ScrArea *area, ARegion *region, wmTooltipInitFn init)
{
  WM_tooltip_timer_init_ex(C, win, area, region, init, UI_TOOLTIP_DELAY);
}

void WM_tooltip_timer_clear(bContext *C, wmWindow *win)
{
  wmWindowManager *wm = CTX_wm_manager(C);
  bScreen *screen = WM_window_get_active_screen(win);
  if (script_tip_owns(screen)) {
    /* Free the canvas tooltip immediately in the event loop: a deferred withdrawal leaves
     * screen->tool_tip->region alive so interface_handlers treats an incoming stock button's
     * tooltip as already showing and never clears block->tooltipdisabled. */
    WM_tooltip_clear(C, win);
    return;
  }
  tooltip_timer_remove(wm, win, screen);
}

void WM_tooltip_clear(bContext *C, wmWindow *win)
{
  bScreen *screen = WM_window_get_active_screen(win);
  if (win->runtime != nullptr &&
      (script_tip_owns(screen) || win->runtime->script_tip_transfer != nullptr))
  {
    script_tip_reset(CTX_wm_manager(C), win);
  }
  tooltip_clear(C, win, screen);
}

void WM_tooltip_clear_on_motion(bContext *C, wmWindow *win)
{
  bScreen *screen = WM_window_get_active_screen(win);
  if (script_tip_owns(screen)) {
    script_tip_reset(CTX_wm_manager(C), win);
  }
  tooltip_clear(C, win, screen);
}

void WM_tooltip_init(bContext *C, wmWindow *win)
{
  bScreen *screen = WM_window_get_active_screen(win);
  tooltip_timer_remove(CTX_wm_manager(C), win, screen);
  if (screen->tool_tip->region) {
    ui::tooltip_free(C, screen, screen->tool_tip->region);
    screen->tool_tip->region = nullptr;
  }
  const int pass_prev = screen->tool_tip->pass;
  double pass_delay = 0.0;

  {
    ScrArea *area_prev = CTX_wm_area(C);
    ARegion *region_prev = CTX_wm_region(C);
    CTX_wm_area_set(C, screen->tool_tip->area_from);
    CTX_wm_region_set(C, screen->tool_tip->region_from);
    screen->tool_tip->region = screen->tool_tip->init(C,
                                                      screen->tool_tip->region_from,
                                                      &screen->tool_tip->pass,
                                                      &pass_delay,
                                                      &screen->tool_tip->exit_on_event);
    CTX_wm_area_set(C, area_prev);
    CTX_wm_region_set(C, region_prev);
  }

  copy_v2_v2_int(screen->tool_tip->event_xy, win->runtime->eventstate->xy);
  if (pass_prev != screen->tool_tip->pass) {
    /* The pass changed, add timer for next pass. */
    wmWindowManager *wm = CTX_wm_manager(C);
    screen->tool_tip->timer = WM_event_timer_add(wm, win, TIMER, pass_delay);
  }
  if (screen->tool_tip->region == nullptr) {
    if (script_tip_owns(screen)) {
      script_tip_reset(CTX_wm_manager(C), win);
    }
    tooltip_clear(C, win, screen);
  }
}

void WM_tooltip_refresh(bContext *C, wmWindow *win)
{
  bScreen *screen = WM_window_get_active_screen(win);
  if (script_tip_owns(screen)) {
    WM_tooltip_clear(C, win);
    return;
  }
  tooltip_timer_remove(CTX_wm_manager(C), win, screen);
  if (screen->tool_tip != nullptr) {
    if (screen->tool_tip->region) {
      ui::tooltip_free(C, screen, screen->tool_tip->region);
      screen->tool_tip->region = nullptr;
    }
    WM_tooltip_init(C, win);
  }
}

/* -------------------------------------------------------------------- */
/** \name Angelo: canvas tooltip requests, renewal and lifetime
 * \{ */

static bool script_tip_has(const std::array<int, 4> &rect, const int xy[2])
{
  /* 64-bit: a rect at the ends of the int range never overflows (it is clamped to the window as well). */
  return int64_t(xy[0]) >= rect[0] && int64_t(xy[0]) < int64_t(rect[0]) + rect[2] &&
         int64_t(xy[1]) >= rect[1] && int64_t(xy[1]) < int64_t(rect[1]) + rect[3];
}

static bool script_tip_possible(const wmWindow *win)
{
  return !G.background && win != nullptr && win->runtime->ghostwin != nullptr &&
         win->runtime->eventstate != nullptr;
}

static bool script_tip_requester_visible(const wmWindow &win, const bScreen &screen)
{
  const ScrArea *area = win.runtime->script_tip_area;
  const ARegion *region = win.runtime->script_tip_region;
  if (area == nullptr || region == nullptr ||
      (BLI_findindex(&screen.areabase, area) == -1 &&
       BLI_findindex(&win.global_areas.areabase, area) == -1))
  {
    return false;
  }
  return !(area->global && (area->global->flag & GLOBAL_AREA_IS_HIDDEN)) &&
         BLI_findindex(&area->regionbase, region) != -1 && region->runtime->visible &&
         !(region->flag & (RGN_FLAG_HIDDEN | RGN_FLAG_TOO_SMALL | RGN_FLAG_POLL_FAILED));
}

static bool script_tip_can_open(const wmWindow &win, const bScreen *screen)
{
  const bke::WindowRuntime &runtime = *win.runtime;
  return win.active && !runtime.script_tip_needs_hover && screen != nullptr &&
         script_tip_requester_visible(win, *screen) &&
         script_tip_has(runtime.script_tip_rect, runtime.eventstate->xy);
}

static ARegion *script_tip_init(
    bContext *C, ARegion * /*region*/, int * /*r_pass*/, double * /*pass_delay*/, bool *r_exit_on_event)
{
  /* Closed by #WM_tooltip_script_event, as a 2D gizmo's by its highlight: not by every small move. */
  *r_exit_on_event = false;
  wmWindow *win = CTX_wm_window(C);
  if (!script_tip_possible(win) || !script_tip_can_open(*win, WM_window_get_active_screen(win))) {
    return nullptr;
  }
  const std::array<int, 4> &r = win->runtime->script_tip_rect;
  rcti rect;
  BLI_rcti_init(&rect, r[0], r[0] + r[2], r[1], r[1] + r[3]);
  return ui::tooltip_create_from_text(C, win->runtime->script_tip_text, rect);
}

/** Withdraw during drawing or layout. Free the region in the event loop. */
static void script_tip_withdraw(wmWindowManager *wm, wmWindow *win)
{
  script_tip_reset(wm, win);
  bScreen *screen = WM_window_get_active_screen(win);
  if (script_tip_owns(screen)) {
    tooltip_timer_start(wm, win, screen, nullptr, nullptr, script_tip_init, 0.0);
  }
}

/** The request's rect, clamped to the window (a script may pass any int; the review of 6254b053a1c, NIT-1). */
static std::array<int, 4> script_tip_clamped(const int2 size, const int rect[4])
{
  const int64_t x0 = std::clamp<int64_t>(rect[0], 0, size[0]);
  const int64_t y0 = std::clamp<int64_t>(rect[1], 0, size[1]);
  const int64_t x1 = std::clamp<int64_t>(int64_t(rect[0]) + std::max(rect[2], 0), 0, size[0]);
  const int64_t y1 = std::clamp<int64_t>(int64_t(rect[1]) + std::max(rect[3], 0), 0, size[1]);
  return {int(x0), int(y0), int(x1 - x0), int(y1 - y0)};
}

bool WM_tooltip_script_request(
    bContext *C, wmWindow *win, const StringRef text, const int rect[4], const bool immediate)
{
  if (!script_tip_possible(win) || CTX_wm_window(C) != win) {
    return false;
  }
  bke::WindowRuntime &runtime = *win->runtime;
  bScreen *screen = WM_window_get_active_screen(win);
  ScrArea *area = CTX_wm_area(C);
  ARegion *region = CTX_wm_region(C);
  if (screen == nullptr || area == nullptr || region == nullptr || !region->runtime->visible) {
    return false;
  }
  const int2 size = WM_window_native_pixel_size(win);
  const std::array<int, 4> wanted = script_tip_clamped(size, rect);
  const bool same_control = runtime.script_tip_area == area && runtime.script_tip_region == region &&
                            runtime.script_tip_rect == wanted;
  /* Region creation and deletion belong to the event loop. */
  if (text.is_empty()) {
    /* Only the control that asked closes it: another control's tooltip opened since stays. */
    if (same_control) {
      script_tip_withdraw(CTX_wm_manager(C), win);
    }
    return same_control;
  }
  if (!script_tip_has(wanted, runtime.eventstate->xy)) {
    return false;
  }
  if (!win->active || runtime.script_tip_needs_hover) {
    return true; /* Suppress the hover here, including its canvas fallback. */
  }
  const std::array<int, 4> geometry = {size.x, size.y, U.dpi, int(U.pixelsize)};
  const bool replacing = script_tip_owns(screen);
  const bool same_geometry = runtime.script_tip_geometry == geometry &&
                             runtime.script_tip_font_revision == g_tooltip_font_revision;
  /* The region drawing now asked: renewed for this draw (`WM_tooltip_script_region_drawn`). */
  runtime.script_tip_renewed = true;
  if (same_control && StringRef(runtime.script_tip_text) == text &&
      (runtime.script_tip_suppressed ||
       (same_geometry && (runtime.script_tip_transfer != nullptr || replacing))))
  {
    return true; /* Open, opening, or deliberately suppressed by a press. */
  }
  runtime.script_tip_text = std::string(text);
  runtime.script_tip_rect = wanted;
  runtime.script_tip_geometry = geometry;
  runtime.script_tip_font_revision = g_tooltip_font_revision;
  runtime.script_tip_area = area;
  runtime.script_tip_region = region;
  runtime.script_tip_suppressed = false;
  /* Replace a live hover promptly, as when moving along a row of stock buttons. */
  const bool now = immediate || same_control || (replacing && !same_geometry) ||
                   (BLI_time_now_seconds() - WM_tooltip_time_closed()) < 0.1;
  wmWindowManager *wm = CTX_wm_manager(C);
  const double delay = now ? 0.0 : UI_TOOLTIP_DELAY;
  if (screen->tool_tip != nullptr && !replacing) {
    /* Leave the stock region, timer and motion rule intact until we can free them in the event loop. */
    runtime.script_tip_delay = delay;
    if (runtime.script_tip_transfer == nullptr) {
      runtime.script_tip_transfer = WM_event_timer_add(wm, win, TIMER, 0.0);
    }
  }
  else {
    script_tip_cancel_transfer(wm, win);
    tooltip_timer_start(wm, win, screen, nullptr, nullptr, script_tip_init, delay);
  }
  return true;
}

void WM_tooltip_script_timer(bContext *C, wmWindow *win, const wmEvent *event)
{
  const bke::WindowRuntime &runtime = *win->runtime;
  if (runtime.script_tip_transfer == nullptr || event->customdata != runtime.script_tip_transfer) {
    return;
  }
  wmWindowManager *wm = CTX_wm_manager(C);
  script_tip_cancel_transfer(wm, win);
  bScreen *screen = WM_window_get_active_screen(win);
  if (!script_tip_can_open(*win, screen)) {
    script_tip_reset(wm, win);
    return;
  }
  tooltip_clear(C, win, screen);
  if (runtime.script_tip_delay == 0.0) {
    WM_tooltip_immediate_init(C, win, nullptr, nullptr, script_tip_init);
  }
  else {
    tooltip_timer_start(wm, win, screen, nullptr, nullptr, script_tip_init, runtime.script_tip_delay);
  }
}

/** Redraw what lies under the pointer, so a canvas whose hover target did not change asks for its tip again. */
static void script_tip_redraw_under(const wmWindow *win, bScreen *screen, const int xy[2])
{
  if (screen == nullptr) {
    return;
  }
  for (ARegion &region : screen->regionbase) {
    if (BLI_rcti_isect_pt_v(&region.winrct, xy)) {
      ED_region_tag_redraw_no_rebuild(&region);
    }
  }
  /* The window's global areas (Top Bar, Status Bar) too: a request from their regions is accepted (review r4). */
  ED_screen_areas_iter (win, screen, area) {
    if (!BLI_rcti_isect_pt_v(&area->totrct, xy)) {
      continue;
    }
    for (ARegion &region : area->regionbase) {
      if (region.runtime->visible && BLI_rcti_isect_pt_v(&region.winrct, xy)) {
        ED_region_tag_redraw_no_rebuild(&region);
      }
    }
  }
}

void WM_tooltip_script_event(bContext *C, wmWindow *win, const wmEvent *event)
{
  if (!script_tip_possible(win)) {
    return;
  }
  bke::WindowRuntime &runtime = *win->runtime;
  const bool moved = ISMOUSE_MOTION(event->type);
  const bool deactivated = event->type == WINDEACTIVATE;
  if (deactivated) {
    runtime.script_tip_needs_hover = true;
  }
  if (runtime.script_tip_needs_hover && (deactivated || moved)) {
    const std::array<int, 2> xy = {event->xy[0], event->xy[1]};
    if (deactivated || (event->flag & (WM_EVENT_CURSOR_REFRESH | WM_EVENT_CURSOR_INACTIVE))) {
      runtime.script_tip_inactive_xy = xy;
    }
    else if (win->active && runtime.script_tip_inactive_xy != xy) {
      runtime.script_tip_needs_hover = false;
      /* Canvases ask on their draw; one whose hovered control did not change would not draw again. */
      script_tip_redraw_under(win, WM_window_get_active_screen(win), event->xy);
    }
  }
  bScreen *screen = WM_window_get_active_screen(win);
  const bool owned = script_tip_owns(screen);
  /* A pending close still owns the slot. */
  if (runtime.script_tip_text.empty() && !owned) {
    return;
  }
  const bool left = moved && !script_tip_has(runtime.script_tip_rect, event->xy);
  const bool pressed = event->val == KM_PRESS &&
                       (ISKEYBOARD(event->type) || ISMOUSE_BUTTON(event->type) ||
                        ISMOUSE_WHEEL(event->type));
  const bool gesture = ISMOUSE_GESTURE(event->type) || ISNDOF(event->type);
  if (!left && !pressed && !gesture && !deactivated) {
    return;
  }
  wmWindowManager *wm = CTX_wm_manager(C);
  if (pressed && !runtime.script_tip_text.empty()) {
    script_tip_cancel_transfer(wm, win);
    runtime.script_tip_suppressed = true;
  }
  else {
    script_tip_reset(wm, win);
  }
  if (owned) {
    tooltip_clear(C, win, screen);
  }
}

void WM_tooltip_script_region_draw_begin(wmWindow *win, const ARegion *region)
{
  if (win != nullptr) {
    win->runtime->script_tip_draw_region = region;
    if (win->runtime->script_tip_region == region) {
      win->runtime->script_tip_renewed = false;
    }
  }
}

void WM_tooltip_script_region_drawn(bContext *C, wmWindow *win, const ARegion *region)
{
  if (win != nullptr) {
    win->runtime->script_tip_draw_region = nullptr;
    if (win->runtime->script_tip_region == region && !win->runtime->script_tip_renewed &&
        !win->runtime->script_tip_text.empty())
    {
      script_tip_withdraw(CTX_wm_manager(C), win);
    }
  }
}

void WM_tooltip_script_region_exit(bContext *C, wmWindow *win, const ARegion *region)
{
  WM_tooltip_script_region_hidden(CTX_wm_manager(C), win, region);
}

void WM_tooltip_script_region_hidden(wmWindowManager *wm, wmWindow *win, const ARegion *region)
{
  if (win != nullptr && win->runtime->script_tip_region == region) {
    script_tip_withdraw(wm, win);
  }
}

void WM_tooltip_screen_exit(bContext *C, wmWindow *win, bScreen *screen)
{
  /* Remove the old screen's timer before its window can switch to another screen. */
  if (win != nullptr) {
    script_tip_reset(CTX_wm_manager(C), win);
  }
  tooltip_clear(C, win, screen);
}

bool WM_tooltip_rect(const wmWindow *win, int r_rect[4])
{
  const bScreen *screen = WM_window_get_active_screen(win);
  const ARegion *region = (screen != nullptr && screen->tool_tip != nullptr) ?
                              screen->tool_tip->region :
                              nullptr;
  rcti bubble;
  if (region == nullptr || !ui::tooltip_bounds(region, &bubble)) {
    return false;
  }
  r_rect[0] = bubble.xmin;
  r_rect[1] = bubble.ymin;
  r_rect[2] = BLI_rcti_size_x(&bubble);
  r_rect[3] = BLI_rcti_size_y(&bubble);
  return true;
}

/** \} */

}  // namespace blender
