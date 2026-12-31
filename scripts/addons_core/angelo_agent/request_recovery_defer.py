# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Deferred read-credit, target inspection and JSON value helpers for ``request_recovery``."""

import copy
import json
import math
from itertools import islice
from types import MappingProxyType

from .refusal_codes import refusal_code, refusal_details

READ_TOOLS = ("angelo_scene_object", "angelo_scene_settings")


def _bindings(arguments):
    found = {row["handle"]: row["revision"] for key in ("read_set", "write_set")
             for row in arguments.get(key, ()) if isinstance(row, dict) and "handle" in row and "revision" in row}
    if isinstance(arguments.get("target"), str) and isinstance(arguments.get("revision"), str):
        found[arguments["target"]] = arguments["revision"]
    return found


def _writes(arguments):
    rows = [row["handle"] for row in arguments.get("write_set", ()) if isinstance(row, dict) and "handle" in row]
    return rows + ([arguments["target"]] if isinstance(arguments.get("target"), str) else [])


def shown_targets(tool, result):
    """The targets a read showed the model, and the ones it found deleted or expired.

    Only what the result itself lists counts: a detail's object, a search's rows, the settings' scene, a turn
    observation's object rows and scene entry. Captures the host took while reading (a search scans every
    object) supply before/after values, never the fact that the model saw a target.
    """
    shown, gone = set(), set()
    if not isinstance(result, dict):
        return shown, gone
    if result.get("error"):
        # A read of a deleted or expired handle (scene_queries.resolve_object) is that target's current state.
        if tool in READ_TOOLS and refusal_code(result) == "STALE_REVISION":
            gone.update(handle for handle in refusal_details(result).get("handles") or () if isinstance(handle, str))
        return shown, gone
    if tool == "angelo_scene_object":
        shown.add(result.get("object"))
    elif tool == "angelo_scene_settings":
        shown.add(result.get("handle"))
    elif tool in ("angelo_scene_search", None):  # None: a turn observation (turn_context).
        key = "object" if tool else "handle"
        shown.update(row.get(key) for row in result.get("objects") or () if isinstance(row, dict))
        if tool is None and isinstance(result.get("scene_settings"), dict):
            shown.add(result["scene_settings"].get("handle"))
    return {handle for handle in shown if isinstance(handle, str)}, gone


def defer_read(barrier, tool, records, result, *, require_complete_report=True):
    """Compute a read's recovery annotation without mutating barrier state until delivery.

    Returns ``(annotated_result, commit_fn)`` where:
    * ``commit_fn()`` credits the read (and advances the step) at most once, ONLY if the
      barrier's ``(_reset_epoch, generation)`` still matches capture time (so a stale
      pre-refusal read polled after a newer refusal or reset credits nothing), and immediately
      releases its retained evidence snapshot.
    * When ``require_complete_report=True`` (the default), if applying this read would complete
      a holding recovery whose delivered reply did NOT carry the completing ``changes`` report,
      ``commit_fn()`` refuses to close that final target so edits stay blocked until a completing
      report is actually sent.
    * ``commit_fn.annotate(base_result, table=None)`` rebuilds the ``recovery`` annotation
      against the LIVE barrier state right before delivery (and records ``annotate.last_complete``
      so delivery knows whether the reply carried the completing report).
    * ``commit_fn.retained_bytes`` reports the undelivered evidence size for cache budgeting
      (reset to 0 when ``commit_fn()`` or ``commit_fn.release()`` runs).
    """
    if not isinstance(result, dict):
        return result, None
    shown, _gone = shown_targets(tool, result)
    # Retain evidence for targets shown directly OR returned in batched angelo_scene_object rows,
    # while pruning unshown whole-scene search captures.
    keep_handles = set(shown)
    if tool == "angelo_scene_object" and isinstance(result.get("objects"), list):
        for row in result["objects"]:
            if isinstance(row, dict) and not row.get("error"):
                handle = row.get("object") or row.get("handle")
                if isinstance(handle, str):
                    keep_handles.add(handle)
    if isinstance(records, dict) and keep_handles:
        kept_records = {handle: copy.deepcopy(records[handle]) for handle in keep_handles if handle in records}
    else:
        kept_records = {}
    # Keep only the minimal fields needed by shown_targets()/read()/refused() (never full 128 KB payloads).
    result_snapshot = {}
    if result.get("error"):
        result_snapshot["error"] = str(result.get("error"))[:512]
        code = refusal_code(result)
        if code:
            result_snapshot["error_code"] = code
        details = refusal_details(result)
        if details.get("handles"):
            result_snapshot["refusal_details"] = {"handles": [h for h in details["handles"] if isinstance(h, str)][:64]}
    elif tool == "angelo_scene_object":
        if isinstance(result.get("object"), str):
            result_snapshot["object"] = result["object"]
    elif tool == "angelo_scene_settings":
        if isinstance(result.get("handle"), str):
            result_snapshot["handle"] = result["handle"]
    elif tool == "angelo_scene_search":
        rows = [{"object": row["object"]} for row in (result.get("objects") or ())
                if isinstance(row, dict) and isinstance(row.get("object"), str)]
        result_snapshot["objects"] = rows
    with barrier._lock:
        captured_token = (getattr(barrier, "_reset_epoch", 0), barrier.generation)
        if barrier.pending is None:
            annotated = result
            initial_complete = True
        else:
            saved_pending = copy.deepcopy(barrier.pending)
            saved_records = copy.deepcopy(barrier.records)
            try:
                if result_snapshot.get("error"):
                    annotated = barrier.refused(tool, {}, result, credit=True)
                else:
                    annotated = barrier.read(tool, kept_records, result, credit=True, speculative=True)
                initial_complete = barrier._complete() or barrier.pending is None
            finally:
                barrier.pending = saved_pending
                barrier.records = saved_records
    try:
        retained = len(json.dumps({"r": kept_records, "s": result_snapshot},
                                  ensure_ascii=False, separators=(",", ":"), default=str).encode("utf-8"))
    except (TypeError, ValueError):
        retained = 512
    box = [kept_records, result_snapshot]
    committed = [False]
    delivered_complete = [bool(initial_complete)]

    def annotate_with_status(base_result, *, table=None):
        if not isinstance(base_result, dict) or not box:
            return base_result, False
        rec_snap, res_snap = box[0], box[1]
        with barrier._lock:
            if (getattr(barrier, "_reset_epoch", 0), barrier.generation) != captured_token or barrier.pending is None:
                return base_result, (barrier.pending is None)
            saved_pending = copy.deepcopy(barrier.pending)
            saved_records = copy.deepcopy(barrier.records)
            try:
                if res_snap.get("error"):
                    fresh = barrier.refused(tool, {}, res_snap, credit=True)
                else:
                    fresh = barrier.read(tool, rec_snap, res_snap, credit=True, speculative=True)
                now_complete = barrier._complete() or barrier.pending is None
            finally:
                barrier.pending = saved_pending
                barrier.records = saved_records
        if not isinstance(fresh, dict):
            return base_result, bool(now_complete)
        field = "recovery_requirements" if "recovery_requirements" in fresh else (
            "recovery" if "recovery" in fresh else None
        )
        if field is None:
            return base_result, bool(now_complete)
        updated = dict(base_result)
        rec_val = fresh[field]
        if table is not None and hasattr(table, "compact"):
            rec_val = table.compact(rec_val)
        updated[field] = rec_val
        return updated, bool(now_complete)

    def annotate(base_result, *, table=None):
        updated, now_complete = annotate_with_status(base_result, table=table)
        annotate.last_complete = now_complete
        if now_complete:
            delivered_complete[0] = True
        return updated

    def release():
        box.clear()
        commit.retained_bytes = 0

    def commit(was_complete=None):
        if committed[0]:
            return
        if not box:
            committed[0] = True
            commit.retained_bytes = 0
            return
        rec_snap, res_snap = box[0], box[1]
        sent_complete = delivered_complete[0] if was_complete is None else bool(was_complete)
        deferred_callbacks = []
        with barrier._lock:
            if (getattr(barrier, "_reset_epoch", 0), barrier.generation) != captured_token:
                committed[0] = True
                box.clear()
                commit.retained_bytes = 0
                return
            if require_complete_report and not sent_complete and barrier.pending is not None and barrier.pending["holding"]:
                # Check whether crediting this read would complete the hold WITHOUT having delivered
                # recovery.changes in the reply; if so, keep the final target unread so a fresh read
                # (or a later completing waiter on the same read) delivers the completing report first.
                saved_pending = copy.deepcopy(barrier.pending)
                saved_records = copy.deepcopy(barrier.records)
                if res_snap.get("error"):
                    barrier.refused(tool, {}, res_snap, credit=True)
                else:
                    barrier.read(tool, rec_snap, res_snap, credit=True, speculative=True)
                if barrier._complete():
                    barrier.pending = saved_pending
                    barrier.records = saved_records
                    return
                barrier.step()
                committed[0] = True
                box.clear()
                commit.retained_bytes = 0
                return
            if res_snap.get("error"):
                barrier.refused(tool, {}, res_snap, credit=True)
            else:
                barrier.read(tool, rec_snap, res_snap, credit=True, callbacks=deferred_callbacks)
            barrier.step()
        committed[0] = True
        box.clear()
        commit.retained_bytes = 0
        for callback in deferred_callbacks:
            callback()

    annotate.last_complete = bool(initial_complete)
    commit.annotate = annotate
    commit.annotate_with_status = annotate_with_status
    commit.release = release
    commit.retained_bytes = retained
    commit.captured_token = captured_token
    return annotated, commit


def recovery_value(value, depth=0, remaining=None):
    """Keep useful JSON recovery metadata without invoking arbitrary reprs."""
    if remaining is None:
        remaining = [2048]
    if depth > 8 or remaining[0] <= 0:
        return None
    remaining[0] -= 1
    if value is None or type(value) in (str, bool):
        return value
    if type(value) is int:
        return value if value.bit_length() <= 4096 else None
    if type(value) is float:
        return value if math.isfinite(value) else None
    if isinstance(value, (dict, MappingProxyType)):
        return {key: recovery_value(item, depth + 1, remaining)
                for key, item in islice(value.items(), 256) if isinstance(key, str)}
    if isinstance(value, (tuple, list)):
        return [recovery_value(item, depth + 1, remaining) for item in value[:256]]
    return None
