# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Detail Kit evidence GUI suite's timing of the frame handler (test_blender_detail_evidence_gui.py): the handler
and its held-update retry swapped for timing wrappers, and their summary. Split from the suite for the repo's 500
lines."""

import statistics
import time

import bpy


def timed_handler(state):
    """Swap the frame handler for a timing wrapper (and its held-update retry), recording seconds per call."""
    from angelo_agent import detail_frame, detail_frame_life
    calls = state.setdefault("calls", [])
    original, retry = detail_frame_life.on_update, detail_frame_life._retry_pending

    def on_update(scene, depsgraph):
        start = time.perf_counter()
        try:
            return original(scene, depsgraph)
        finally:
            calls.append(("release" if state.get("released") else "update", time.perf_counter() - start, None, None))

    def retried():
        start, held = time.perf_counter(), len(detail_frame._pending)
        try:
            return retry()
        finally:   # With the held updates it found and those it left: a retry that drained them delivered them.
            calls.append(("release_retry" if state.get("released") else "retry", time.perf_counter() - start, held,
                          len(detail_frame._pending)))

    for handlers in (bpy.app.handlers.depsgraph_update_post, bpy.app.handlers.frame_change_post):
        if original in handlers:
            handlers[handlers.index(original)] = on_update
    detail_frame_life._retry_pending = retried
    return original, retry, on_update


def untimed(saved):
    from angelo_agent import detail_frame, detail_frame_life
    original, retry, wrapper = saved
    for handlers in (bpy.app.handlers.depsgraph_update_post, bpy.app.handlers.frame_change_post):
        if wrapper in handlers:
            handlers[handlers.index(wrapper)] = original
    detail_frame_life._retry_pending = retry


def summary(calls):
    """The drag's updates (the modal held), the updates and held retries from the confirming click on, and the held
    retries before it."""
    updates = [s * 1000 for kind, s, *_ in calls if kind == "update"]
    released = [s * 1000 for kind, s, *_ in calls if kind == "release"]
    retries = [s * 1000 for kind, s, *_ in calls if kind == "retry"]
    released_retries = [s * 1000 for kind, s, *_ in calls if kind == "release_retry"]
    return {"updates": len(updates), "update_ms_median": round(statistics.median(updates), 4) if updates else None,
            "update_ms_max": round(max(updates), 4) if updates else None,
            "update_ms_total": round(sum(updates), 3), "release_updates": len(released),
            "release_ms_total": round(sum(released), 3), "release_retries": len(released_retries),
            "release_retry_ms_total": round(sum(released_retries), 3), "retries": len(retries),
            "retry_ms_total": round(sum(retries), 3),
            "drained_by_a_retry": any(kind in ("retry", "release_retry") and held and not left
                                      for kind, _s, held, left in calls)}
