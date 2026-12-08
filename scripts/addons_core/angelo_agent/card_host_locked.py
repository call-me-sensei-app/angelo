# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A card's input while a job locks the interface (``WindowManager.is_interface_locked``: a render with Lock
Interface, a bake check's picture, a pack).

The card host's operator is ``LOCK_BYPASS`` so that a card's own Stop reaches it then: the bake check renders its
pictures with Lock Interface (``bake_check_host``), and without the bypass Blender skipped the card's handler until the
picture ended, so the Bake Maps card's Stop did nothing mid-picture (the review of aa21d6542bd). While the interface is
locked every event passes through untouched (nothing is drawn, hovered, scrolled, typed or read from the scene here),
except a left press and its release on the Stop of a card whose own job runs (``stops_while_locked``: the job
manager's running job, not yet stopping). That Stop only asks the job to end (``job_manager.cancel``: Blender's job
stop, as Esc on a render), which is safe under the lock."""

from . import canvas_rtl, card_kit as kit, live_windows, view_overlap

PASS = {'PASS_THROUGH'}


def modal(state, context, event, act):
    """The card host's modal while the interface is locked: ``act(action, value, state)`` for a Stop clicked on its
    card (press and release on it, for the same running job), ``{'RUNNING_MODAL'}`` for those two events, else
    ``PASS``. Every left press or release ends the gesture before it (``state.locked_stop``): a press released
    elsewhere, or a press elsewhere released over Stop, stops nothing, and a job that ended or changed in between
    is not stopped (the review of 3ebfb6d2fba). The card's own ``ui.pressed`` is never set here, so the release
    handler outside the lock never sees a press it did not take; a release here ends a press begun before the lock and
    its drag, so the card never follows a pointer whose button is up (the review of a428a4e5999)."""
    if event.type != 'LEFTMOUSE' or event.value not in {'PRESS', 'RELEASE'}:
        return PASS
    pressed, state.locked_stop = state.locked_stop, None
    if event.value == 'RELEASE':   # The button is up: a press begun before the lock (its title bar's drag) ends too.
        state.ui.pressed, state.drag = None, None
    card, plan = state.card, state.plan
    stops = getattr(card, "stops_while_locked", None)
    job = stops() if stops is not None else None   # The running job's identity, or None (ended, stopping, none).
    if plan is None or not job or context.window is None or context.window.session_uid != state.window:
        return PASS
    area = next((a for a in live_windows.areas(context.window) if a.session_uid == state.area), None)
    region = next((r for r in area.regions if r.type == 'WINDOW'), None) if area else None
    if region is None or not view_overlap.owns(area, region, event.mouse_x, event.mouse_y):
        return PASS
    x, y = canvas_rtl.layout_x(event.mouse_x - region.x, state.axis), event.mouse_y - region.y
    target = kit.hit_test(plan, x, y)
    if target is None or target[0] != "stop":
        return PASS
    if event.value == 'PRESS':
        state.locked_stop = job
        return {'RUNNING_MODAL'}
    if pressed != job:
        return PASS
    act(target[0], target[1], state)
    return {'RUNNING_MODAL'}
