# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Incremental Prompt Timeline slots, content-addressed caching, chaining and reflow (NO_NUMPY_OK).

Extends Pose Connector's ``motion_combo_timeline`` with ``kind="prompt"`` cards so artists and agents can
mix text-to-motion prompt strips, locked clips, and key poses on one timeline — caching unchanged strips,
chaining each strip's start pose from its predecessor, and reflowing durations cleanly.

Pure Python (standard library only); no bpy, no numpy.
"""

import copy
import hashlib
import json
import uuid

from .job_motion_spec import MAX_SECONDS, MAX_SEED, MAX_TEXT, MIN_SECONDS, ROOT_MOTION
from .motion_combo_timeline import (
    EASING, LIMIT, NLA_TRACK_NAME, _integer, _normalize_pose_channels,
    _normalize_root_samples, _shift_item, find_timeline_gaps, prune_stale_transitions,
)

PROMPT_STATUSES = ("PENDING", "RUNNING", "CACHED", "NEEDS_GENERATE", "FAILED", "SKIPPED")
POSE_SOURCES = ("NONE", "AUTO_CHAIN", "CAPTURED")


def _clean_text(text):
    cleaned = " ".join(str(text or "").split())
    if not cleaned or len(cleaned) > MAX_TEXT:
        raise ValueError("prompt text must be 1 to %d characters" % MAX_TEXT)
    return cleaned


def _clean_seconds(seconds):
    if isinstance(seconds, bool) or not isinstance(seconds, (int, float)):
        raise ValueError("prompt seconds must be a number from %g to %g" % (MIN_SECONDS, MAX_SECONDS))
    val = round(float(seconds), 4)
    if not (MIN_SECONDS <= val <= MAX_SECONDS):
        raise ValueError("prompt seconds must be from %g to %g" % (MIN_SECONDS, MAX_SECONDS))
    return val


def _clean_seed(seed):
    if isinstance(seed, bool) or not isinstance(seed, int) or not (0 <= seed <= MAX_SEED):
        raise ValueError("prompt seed must be an integer from 0 to %d" % MAX_SEED)
    return int(seed)


def _clean_fps(fps):
    if isinstance(fps, bool) or not isinstance(fps, (int, float)) or float(fps) <= 0.0:
        raise ValueError("fps must be a positive number")
    return float(fps)


def pose_digest(pose_channels):
    """Deterministic SHA-256 fingerprint of normalized pose channels, or empty string when absent."""
    norm = _normalize_pose_channels(pose_channels)
    if not norm:
        return ""
    canonical = {path: [None if v is None else round(float(v), 5) for v in norm[path]] for path in sorted(norm)}
    raw = json.dumps(canonical, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:24]


def prompt_slot(
    text, seconds, start, *, fps=30.0, seed=0, use_global_seed=True, include_in_generation=True,
    chain_from_previous=True, blend_to_next=True, ease="FLOW", root_motion="KEEP", slot_id=None,
    name=None, nla_track=NLA_TRACK_NAME, start_pose=None, end_pose=None, start_pose_source=None,
    end_pose_source=None, cached_action=None, cached_action_slot=0, cached_key=None,
    source_frame_start=None, source_frame_end=None, status="PENDING", error_note="", root_samples=None,
):
    """Construct a validated ``kind="prompt"`` slot for the Pose Connector timeline."""
    clean_text = _clean_text(text)
    clean_secs = _clean_seconds(seconds)
    clean_fps = _clean_fps(fps)
    clean_seed = _clean_seed(int(seed))
    if ease not in EASING:
        raise ValueError("prompt ease must be one of " + ", ".join(EASING))
    if root_motion not in ROOT_MOTION:
        raise ValueError("root_motion must be one of " + ", ".join(ROOT_MOTION))
    if status not in PROMPT_STATUSES:
        raise ValueError("prompt status must be one of " + ", ".join(PROMPT_STATUSES))

    start_f = _integer(int(start), -LIMIT, "prompt.start")
    dur = max(2, int(round(clean_secs * clean_fps)))
    end_f = start_f + dur - 1
    if end_f > LIMIT:
        raise ValueError("prompt goes beyond the end of the timeline")

    norm_start = _normalize_pose_channels(start_pose)
    norm_end = _normalize_pose_channels(end_pose)
    src_start = start_pose_source or ("CAPTURED" if norm_start else ("AUTO_CHAIN" if chain_from_previous else "NONE"))
    src_end = end_pose_source or ("CAPTURED" if norm_end else "NONE")
    if src_start not in POSE_SOURCES or src_end not in POSE_SOURCES:
        raise ValueError("pose source must be one of " + ", ".join(POSE_SOURCES))

    short_label = clean_text if len(clean_text) <= 34 else (clean_text[:31] + "...")
    sid = str(slot_id or ("prompt:%s" % uuid.uuid4().hex[:10]))
    strip_dur = max(0, dur - 1)
    return {
        "kind": "prompt",
        "id": sid,
        "name": str(name or short_label),
        "text": clean_text,
        "seconds": clean_secs,
        "fps": clean_fps,
        "start": start_f,
        "end": end_f,
        "duration": dur,
        "sample_count": dur,
        "strip_duration": strip_dur,
        "last_frame_time": round(strip_dur / clean_fps, 6),
        "seed": clean_seed,
        "use_global_seed": bool(use_global_seed),
        "include_in_generation": bool(include_in_generation),
        "chain_from_previous": bool(chain_from_previous),
        "blend_to_next": bool(blend_to_next),
        "ease": ease,
        "root_motion": root_motion,
        "hold": 0,
        "locked": False,
        "nla_track": str(nla_track or NLA_TRACK_NAME),
        "start_pose": norm_start,
        "end_pose": norm_end,
        "start_pose_source": src_start,
        "end_pose_source": src_end,
        "start_pose_digest": pose_digest(norm_start),
        "end_pose_digest": pose_digest(norm_end),
        "cached_action": str(cached_action) if cached_action else None,
        "action_name": str(cached_action) if cached_action else None,
        "cached_action_slot": int(cached_action_slot or 0),
        "source_frame_start": int(source_frame_start) if source_frame_start is not None else None,
        "source_frame_end": int(source_frame_end) if source_frame_end is not None else None,
        "cached_key": str(cached_key) if cached_key else None,
        "status": status,
        "error_note": str(error_note or ""),
        "root_samples": _normalize_root_samples(root_samples),
    }


def effective_seed(slot, global_seed=0):
    return int(global_seed) if slot.get("use_global_seed", True) else int(slot.get("seed", 0))


def prompt_cache_key(slot, global_seed=0, prev_end_digest=""):
    """Content-addressed SHA-256 cache key for a prompt strip."""
    start_src = slot.get("start_pose_source", "AUTO_CHAIN")
    if start_src == "CAPTURED":
        in_digest = slot.get("start_pose_digest") or pose_digest(slot.get("start_pose"))
    elif start_src == "AUTO_CHAIN" and slot.get("chain_from_previous", True):
        in_digest = str(prev_end_digest or "")
    else:
        in_digest = ""
    out_digest = (slot.get("end_pose_digest") or pose_digest(slot.get("end_pose"))) if slot.get("end_pose_source") == "CAPTURED" else ""
    payload = {
        "text": slot["text"],
        "seconds": round(float(slot["seconds"]), 4),
        "fps": round(float(slot.get("fps", 30.0)), 4),
        "seed": effective_seed(slot, global_seed),
        "root_motion": slot.get("root_motion", "KEEP"),
        "in_pose": in_digest,
        "out_pose": out_digest,
    }
    return hashlib.sha256(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")).hexdigest()[:32]


def _item_end_digest(item):
    if item.get("end_pose_digest"):
        return str(item["end_pose_digest"])
    end_pose = item.get("end_pose") or item.get("pose") or item.get("start_pose")
    return pose_digest(end_pose)


def plan_incremental_generation(items, *, global_seed=0, existing_actions=None):
    """Classify every prompt strip as ``CACHED``, ``NEEDS_GENERATE``, ``FAILED``, or ``SKIPPED``."""
    ordered = [copy.deepcopy(it) for it in items]
    action_set = set(existing_actions) if existing_actions is not None else None
    to_generate, reused, skipped = [], [], []
    prev_end_digest = ""
    prev_id = None

    for idx, item in enumerate(ordered):
        if item.get("kind") != "prompt":
            prev_end_digest = _item_end_digest(item) or ("item:%s:%d" % (item.get("id", idx), int(item.get("end", 0))))
            prev_id = item.get("id")
            continue

        if not item.get("include_in_generation", True):
            item["status"] = "SKIPPED"
            skipped.append(idx)
            continue

        key = prompt_cache_key(item, global_seed=global_seed, prev_end_digest=prev_end_digest)
        cached_act = item.get("cached_action")
        action_ok = bool(cached_act) and (action_set is None or cached_act in action_set)
        if action_ok and item.get("cached_key") == key:
            item["status"] = "CACHED"
            item["desired_key"] = key
            item["error_note"] = ""
            reused.append({"index": idx, "id": item["id"], "action_name": cached_act, "cache_key": key})
            prev_end_digest = _item_end_digest(item) or ("cached:%s" % key)
        else:
            if item.get("status") not in ("RUNNING", "FAILED"):
                item["status"] = "NEEDS_GENERATE"
            item["desired_key"] = key
            to_generate.append({
                "index": idx,
                "id": item["id"],
                "text": item["text"],
                "seconds": float(item["seconds"]),
                "seed": effective_seed(item, global_seed),
                "root_motion": item.get("root_motion", "KEEP"),
                "cache_key": key,
                "chain_from_id": prev_id if item.get("chain_from_previous", True) and item.get("start_pose_source") == "AUTO_CHAIN" else None,
                "start": int(item["start"]),
                "end": int(item["end"]),
            })
            prev_end_digest = "pending:%s:%s" % (item["id"], key)
        prev_id = item.get("id")

    return {
        "items": ordered,
        "to_generate": to_generate,
        "reused": reused,
        "skipped": skipped,
        "boundary_gaps": find_timeline_gaps(ordered),
    }


def add_prompt_slot(items, text, seconds, *, target_frame=None, fps=30.0, default_gap=0, **kwargs):
    """Append or insert a new prompt strip onto the timeline without overlapping neighbors."""
    existing = sorted((copy.deepcopy(it) for it in items), key=lambda it: (int(it["start"]), int(it["end"])))
    gap = max(0, int(default_gap))
    want_start = ((int(existing[-1]["end"]) + 1 + gap) if existing else 1) if target_frame is None else int(target_frame)
    slot = prompt_slot(text, seconds, want_start, fps=fps, **kwargs)
    insert_at = 0
    while insert_at < len(existing) and int(existing[insert_at]["start"]) <= int(slot["start"]):
        insert_at += 1
    if insert_at > 0:
        min_start = int(existing[insert_at - 1]["end"]) + 1
        if int(slot["start"]) < min_start:
            slot = _shift_item(slot, min_start - int(slot["start"]))
    existing.insert(insert_at, slot)
    for idx in range(insert_at + 1, len(existing)):
        need_start = int(existing[idx - 1]["end"]) + 1
        if int(existing[idx]["start"]) < need_start:
            existing[idx] = _shift_item(existing[idx], need_start - int(existing[idx]["start"]))
    return existing, insert_at


def _reflow_after(ordered, index, old_end):
    delta = int(ordered[index]["end"]) - int(old_end)
    if delta != 0:
        for idx in range(index + 1, len(ordered)):
            ordered[idx] = _shift_item(ordered[idx], delta)
    return ordered


def edit_prompt_slot(
    items, index, *, text=None, seconds=None, fps=None, seed=None, use_global_seed=None,
    include_in_generation=None, chain_from_previous=None, blend_to_next=None, root_motion=None,
    start_pose=None, end_pose=None, clear_start_pose=False, clear_end_pose=False, transitions=None,
):
    """Edit fields of prompt strip ``index`` cleanly (omitted fields stay unchanged) and reflow downstream."""
    ordered = [copy.deepcopy(it) for it in items]
    if not (0 <= int(index) < len(ordered)) or ordered[int(index)].get("kind") != "prompt":
        raise ValueError("index %r is not a prompt timeline item" % (index,))
    idx = int(index)
    cur = ordered[idx]
    old_end = int(cur["end"])
    new_text = _clean_text(text) if text is not None else cur["text"]
    new_secs = _clean_seconds(seconds) if seconds is not None else float(cur["seconds"])
    new_fps = _clean_fps(fps) if fps is not None else float(cur.get("fps", 30.0))
    new_seed = _clean_seed(seed) if seed is not None else int(cur.get("seed", 0))
    new_use_global = bool(use_global_seed) if use_global_seed is not None else bool(cur.get("use_global_seed", True))
    new_include = bool(include_in_generation) if include_in_generation is not None else bool(cur.get("include_in_generation", True))
    new_chain = bool(chain_from_previous) if chain_from_previous is not None else bool(cur.get("chain_from_previous", True))
    new_blend = bool(blend_to_next) if blend_to_next is not None else bool(cur.get("blend_to_next", True))
    new_root = root_motion if root_motion is not None else cur.get("root_motion", "KEEP")

    if clear_start_pose:
        new_sp, sp_src = {}, ("AUTO_CHAIN" if new_chain else "NONE")
    elif start_pose is not None:
        new_sp, sp_src = _normalize_pose_channels(start_pose), "CAPTURED"
    else:
        new_sp, sp_src = cur.get("start_pose"), cur.get("start_pose_source")
        if sp_src != "CAPTURED":
            sp_src = "AUTO_CHAIN" if new_chain else "NONE"
    if clear_end_pose:
        new_ep, ep_src = {}, "NONE"
    elif end_pose is not None:
        new_ep, ep_src = _normalize_pose_channels(end_pose), "CAPTURED"
    else:
        new_ep, ep_src = cur.get("end_pose"), cur.get("end_pose_source")

    mutated = any((
        new_text != cur["text"], abs(new_secs - float(cur["seconds"])) > 1e-4,
        new_seed != int(cur.get("seed", 0)), new_use_global != bool(cur.get("use_global_seed", True)),
        new_chain != bool(cur.get("chain_from_previous", True)), new_root != cur.get("root_motion", "KEEP"),
        clear_start_pose, clear_end_pose, start_pose is not None, end_pose is not None,
    ))
    new_status = "SKIPPED" if not new_include else ("NEEDS_GENERATE" if mutated else cur.get("status", "PENDING"))

    updated = prompt_slot(
        new_text, new_secs, int(cur["start"]), fps=new_fps, seed=new_seed,
        use_global_seed=new_use_global, include_in_generation=new_include,
        chain_from_previous=new_chain, blend_to_next=new_blend,
        ease=cur.get("ease", "FLOW"), root_motion=new_root, slot_id=cur["id"],
        name=cur.get("name") if text is None else None, nla_track=cur.get("nla_track", NLA_TRACK_NAME),
        start_pose=new_sp, end_pose=new_ep, start_pose_source=sp_src, end_pose_source=ep_src,
        cached_action=cur.get("cached_action"), cached_action_slot=cur.get("cached_action_slot", 0),
        cached_key=cur.get("cached_key"),
        source_frame_start=cur.get("source_frame_start"), source_frame_end=cur.get("source_frame_end"),
        status=new_status, error_note="", root_samples=cur.get("root_samples"),
    )
    ordered[idx] = updated
    _reflow_after(ordered, idx, old_end)
    if mutated:
        # Downstream chained prompts become stale when an upstream strip changed.
        for nxt in range(idx + 1, len(ordered)):
            if ordered[nxt].get("kind") == "prompt" and ordered[nxt].get("chain_from_previous", True) and ordered[nxt].get("start_pose_source") != "CAPTURED":
                ordered[nxt]["status"] = "NEEDS_GENERATE"
    return ordered if transitions is None else (ordered, prune_stale_transitions(ordered, transitions))


def resize_prompt_slot(items, index, new_seconds, *, fps=None, transitions=None):
    return edit_prompt_slot(items, index, seconds=new_seconds, fps=fps, transitions=transitions)


def reorder_prompt_slot(items, src_index, dst_index, *, transitions=None):
    """Move item ``src_index`` to ``dst_index`` and reflow contiguous frame ranges cleanly."""
    ordered = [copy.deepcopy(it) for it in items]
    if not (0 <= int(src_index) < len(ordered)) or not (0 <= int(dst_index) < len(ordered)):
        raise ValueError("reorder index out of range")
    if int(src_index) == int(dst_index):
        return ordered if transitions is None else (ordered, prune_stale_transitions(ordered, transitions))
    first_start = int(ordered[0]["start"])
    moved = ordered.pop(int(src_index))
    ordered.insert(int(dst_index), moved)
    cursor = first_start
    for idx, item in enumerate(ordered):
        ordered[idx] = _shift_item(item, cursor - int(item["start"]))
        cursor = int(ordered[idx]["end"]) + 1
        if ordered[idx].get("kind") == "prompt" and ordered[idx].get("chain_from_previous", True):
            ordered[idx]["status"] = "NEEDS_GENERATE"
    return ordered if transitions is None else (ordered, prune_stale_transitions(ordered, transitions))


def mark_prompt_generated(
    items, index, action_name, cache_key=None, *, global_seed=0, start_pose=None, end_pose=None,
    source_frame_start=None, source_frame_end=None, action_slot_handle=0, root_samples=None,
):
    """Record a generated Blender Action, source range, slot handle, and authoritative cache key."""
    ordered = [copy.deepcopy(it) for it in items]
    if not (0 <= int(index) < len(ordered)) or ordered[int(index)].get("kind") != "prompt":
        raise ValueError("index %r is not a prompt timeline item" % (index,))
    idx = int(index)
    slot = ordered[idx]
    slot["cached_action"] = str(action_name)
    slot["action_name"] = str(action_name)
    slot["cached_action_slot"] = int(action_slot_handle or 0)
    if source_frame_start is not None:
        slot["source_frame_start"] = int(source_frame_start)
    elif slot.get("source_frame_start") is None:
        slot["source_frame_start"] = int(slot["start"])
    if source_frame_end is not None:
        slot["source_frame_end"] = int(source_frame_end)
    elif slot.get("source_frame_end") is None:
        slot["source_frame_end"] = int(slot["end"])
    if start_pose is not None:
        norm_s = _normalize_pose_channels(start_pose)
        slot["start_pose"] = norm_s
        slot["start_pose_digest"] = pose_digest(norm_s)
    if end_pose is not None:
        norm_e = _normalize_pose_channels(end_pose)
        slot["end_pose"] = norm_e
        slot["end_pose_digest"] = pose_digest(norm_e)
    if cache_key is None:
        prev_digest = ""
        if idx > 0:
            prev = ordered[idx - 1]
            if prev.get("kind") == "prompt" and prev.get("cached_key"):
                prev_digest = _item_end_digest(prev) or ("cached:%s" % prev["cached_key"])
            else:
                prev_digest = _item_end_digest(prev) or ("item:%s:%d" % (prev.get("id", idx - 1), int(prev.get("end", 0))))
        cache_key = prompt_cache_key(slot, global_seed=global_seed, prev_end_digest=prev_digest)
    slot["cached_key"] = str(cache_key)
    slot["status"] = "CACHED"
    slot["error_note"] = ""
    if root_samples is not None:
        slot["root_samples"] = _normalize_root_samples(root_samples)
    return ordered


def mark_prompt_failed(items, index, reason=""):
    ordered = [copy.deepcopy(it) for it in items]
    if 0 <= int(index) < len(ordered) and ordered[int(index)].get("kind") == "prompt":
        ordered[int(index)]["status"] = "FAILED"
        ordered[int(index)]["error_note"] = str(reason or "")[:160]
    return ordered


def chain_pose_handoff(prev_item, next_prompt):
    """Return outgoing pose channels from ``prev_item`` when ``next_prompt`` chains from it, else None."""
    if not prev_item or not next_prompt or next_prompt.get("kind") != "prompt":
        return None
    if not next_prompt.get("chain_from_previous", True):
        return None
    if next_prompt.get("start_pose_source") == "CAPTURED":
        return None
    pose = prev_item.get("end_pose") or prev_item.get("pose") or prev_item.get("start_pose")
    return _normalize_pose_channels(pose) if pose else None
