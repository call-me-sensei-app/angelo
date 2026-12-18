/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup pythonintern
 *
 * The grant authority's window-manager door (`bpy_angelo_guard_authority.hh`): the person's input,
 * windows, frames, covers and Blender's own buttons. Split from `bpy_angelo_guard_authority.cc`
 * (500-line rule) in 2.2.0.
 */

#include "BKE_global.hh"
#include "BLI_time.hh"
#include "WM_api.hh"
#include "WM_types.hh"
#include "bpy_angelo_guard_authority.hh"
#include "bpy_angelo_guard_authority_core.hh"
#include "bpy_angelo_guard_authority_py.hh"
#include "bpy_angelo_guard_confine.hh"
#include <Python.h>
#include <algorithm>
#include <cstring>
#include <iterator>
#include <string>
#include <vector>

namespace blender {

using angelo_guard::authority;
using angelo_guard::RegionSpec;
using angelo_guard::Scope;
using angelo_guard::SetResult;
using angelo_guard::Value;

void BPY_angelo_guard_note_input(const void *window,
                                 int x,
                                 int y,
                                 int event_type,
                                 int event_value,
                                 const void *target,
                                 const bool tablet)
{
  if (BPY_angelo_guard_thread_confined()) {
    return; /* Input an agent script's own run feeds in never counts. */
  }
  const uintptr_t key = uintptr_t(window);
  if (event_type == MOUSEMOVE) {
    authority().note_move(key, x, y, uint64_t(uintptr_t(target)), now(), tablet);
  }
  else if (event_type == WINDEACTIVATE) {
    authority().note_deactivate(key, now());
  }
  else if (event_type == LEFTMOUSE && event_value == KM_PRESS) {
    authority().note_press(key, x, y, uint64_t(uintptr_t(target)), now(), tablet);
  }
  else if (event_type == LEFTMOUSE && event_value == KM_RELEASE) {
    authority().note_release(key, now()); /* A drag's hold ends at the next move. */
  }
  else if (ISKEYBOARD(event_type) && event_value == KM_PRESS) {
    authority().note_key(
        key, event_type, now()); /* Tab, or an activation key on a focused control. */
  }
}

void BPY_angelo_guard_tab_dispatch(const void *window, const bool on)
{
  /* Closing always closes (the review of 395860caf94, N1): only opening is refused to an agent's
   * own run, so a span can never outlive the modal call it was opened for. */
  if (on && BPY_angelo_guard_thread_confined()) {
    return; /* Input an agent script's own run feeds in never counts. */
  }
  authority().tab_dispatch(uintptr_t(window), on);
}

void BPY_angelo_guard_note_activate(const void *window)
{
  if (BPY_angelo_guard_thread_confined()) {
    return;
  }
  authority().note_activate(uintptr_t(window), now());
}

void BPY_angelo_guard_agent_ran()
{
  authority().note_agent_run();
}

void BPY_angelo_guard_forget_window(const void *window)
{
  authority().forget_window(uintptr_t(window));
}

void BPY_angelo_guard_note_warp(const void *window, const int x, const int y)
{
  authority().note_warp(uintptr_t(window), x, y, now());
}

bool BPY_angelo_guard_warped_into(
    const void *window, const int x, const int y, const int width, const int height)
{
  return authority().warped_into(uintptr_t(window), x, y, width, height);
}

bool BPY_angelo_guard_moved_here_since(const void *window,
                                       const int x,
                                       const int y,
                                       const double since)
{
  return authority().moved_here_since(uintptr_t(window), x, y, since);
}

double BPY_angelo_guard_arm_seconds()
{
  return angelo_guard::ARM_SECONDS;
}

void BPY_angelo_guard_note_presented(const void *window)
{
  authority().note_presented(uintptr_t(window), now());
}

uint64_t BPY_angelo_guard_drawing_frame(const void *window)
{
  return authority().drawing_frame(uintptr_t(window));
}

uint64_t BPY_angelo_guard_window_epoch(const void *window)
{
  return authority().epoch(uintptr_t(window));
}

void BPY_angelo_guard_set_cover(const void *window,
                                const void *key,
                                const int x,
                                const int y,
                                const int width,
                                const int height)
{
  authority().set_cover(uintptr_t(window), uint64_t(uintptr_t(key)), x, y, width, height, now());
}

void BPY_angelo_guard_clear_cover(const void *window, const void *key)
{
  authority().clear_cover(uintptr_t(window), uint64_t(uintptr_t(key)), now());
}

std::vector<BPY_AngeloUncovered> BPY_angelo_guard_sync_covers(const void *window,
                                                              const void *const *keys,
                                                              const int *rects,
                                                              const bool *restart_only,
                                                              const int count,
                                                              const void *const *visible,
                                                              const int visible_count)
{
  std::vector<angelo_guard::Authority::DrawnCover> drawn;
  drawn.reserve(size_t(std::max(count, 0)));
  for (int i = 0; i < count; i++) {
    const int *rect = rects + 4 * i;
    drawn.push_back(
        {uint64_t(uintptr_t(keys[i])), rect[0], rect[1], rect[2], rect[3], restart_only[i]});
  }
  std::vector<BPY_AngeloUncovered> uncovered;
  std::vector<uint64_t> shown;
  shown.reserve(size_t(std::max(visible_count, 0)));
  for (int i = 0; i < visible_count; i++) {
    shown.push_back(uint64_t(uintptr_t(visible[i])));
  }
  for (const angelo_guard::Authority::Rect &rect :
       authority().sync_covers(uintptr_t(window), drawn, shown, now()))
  {
    uncovered.push_back({reinterpret_cast<const void *>(uintptr_t(rect.key)),
                         {rect.x, rect.y, rect.width, rect.height}});
  }
  return uncovered;
}

double BPY_angelo_guard_window_epoch_changed(const void *window)
{
  return authority().epoch_changed(uintptr_t(window));
}

double BPY_angelo_guard_window_restart_from(const void *window)
{
  return authority().restart_from(uintptr_t(window), now());
}

double BPY_angelo_guard_shown(const void *window, const uint64_t frame, const double drawn)
{
  return authority().shown(uintptr_t(window), frame, drawn);
}

PyObject *BPY_angelo_guard_readout(const void *window)
{
  const angelo_guard::Authority::Readout r = authority().readout(uintptr_t(window));
  if (!r.known) {
    Py_RETURN_NONE;
  }
  return Py_BuildValue("{s:K,s:d,s:K,s:i,s:d,s:d,s:d,s:(ii),s:(ii),s:O,s:O,s:O,s:O,s:d}",
                       "epoch",
                       static_cast<unsigned long long>(r.epoch),
                       "epoch_changed",
                       r.changed,
                       "frame",
                       static_cast<unsigned long long>(r.frame),
                       "presented",
                       r.presented,
                       "last_present",
                       r.last_present,
                       "activated",
                       r.activated,
                       "real_move_at",
                       r.real_move_at,
                       "real_xy",
                       r.real_x,
                       r.real_y,
                       "pointer_xy",
                       r.px,
                       r.py,
                       "active",
                       r.active ? Py_True : Py_False,
                       "returning",
                       r.returning ? Py_True : Py_False,
                       "activation_move",
                       r.activation_move ? Py_True : Py_False,
                       "pointer_known",
                       r.pointer_known ? Py_True : Py_False,
                       "now",
                       now());
}

void BPY_angelo_guard_note_unarmed_button(const void *window,
                                          const char *idname,
                                          const int x,
                                          const int y,
                                          const int width,
                                          const int height)
{
  if (idname == nullptr || BPY_angelo_guard_thread_confined()) {
    return;
  }
  /* An operator's button holds its C idname; the guard asks by the Python one, as for its ticket
   * (`BPY_angelo_guard_note_button`). A property's ("prop.<name>") is already the guard's. */
  char py_idname[OP_MAX_TYPENAME];
  if (strncmp(idname, "prop.", 5) != 0) {
    WM_operator_py_idname(py_idname, idname);
    idname = py_idname;
  }
  authority().note_unarmed_button(uintptr_t(window), idname, x, y, width, height, now());
}

void BPY_angelo_guard_note_button(const char *idname, const bool property, const int event_type)
{
  if (idname == nullptr || event_type != LEFTMOUSE || BPY_angelo_guard_thread_confined()) {
    return;
  }
  if (property) {
    authority().mint(std::string("prop.") + idname, "ui", now());
    return;
  }
  /* A button holds its operator's C idname (ANGELO_OT_trusted_scripts); the guard asks by the
   * Python one (angelo.trusted_scripts), as `is_grant_operator` does. */
  char py_idname[OP_MAX_TYPENAME];
  WM_operator_py_idname(py_idname, idname);
  authority().mint(py_idname, "ui", now());
}

bool BPY_angelo_guard_draw_refuses(const char *idname)
{
  if (idname == nullptr || !BPY_angelo_guard_is_grant_operator(idname)) {
    return false;
  }
  if (BPY_angelo_guard_thread_confined()) {
    return true;
  }
  if (!Py_IsInitialized() || !PyGILState_Check()) {
    return false; /* C's own drawing, with no Python frame: not a script's. */
  }
  return BPY_angelo_guard_confined();
}

bool BPY_angelo_guard_authority_admits(const char *call_id, const uint8_t digest[32])
{
  if (call_id == nullptr || digest == nullptr) {
    return false;
  }
  return authority().admits(call_id, angelo_guard::to_hex(digest));
}

}  // namespace blender
