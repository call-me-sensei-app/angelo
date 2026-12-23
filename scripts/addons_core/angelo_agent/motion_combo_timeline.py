# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pose Connector clip/pose timeline slots, drag/reorder, NLA sync plans and gap discovery (no Blender dependency)."""

import copy

from .motion_combo_clock import (  # noqa: F401 - re-exported metadata/clock/serialization helpers
    SUPPORT_MODES,
    TRANSITION_MODES,
    deserialize_timeline,
    join_compatible_clips,
    normalize_fps as _normalize_fps,
    normalize_props as _normalize_props,
    normalize_support as _normalize_support,
    poses_close as _poses_close,
    serialize_timeline,
)
from .motion_combo_nla import (  # noqa: F401 - re-exported transition fingerprinting & pruning helpers
    delete_timeline_item,
    gap_fingerprint,
    prune_stale_transitions,
    transition_fingerprint as _transition_fingerprint,
    transition_matches_gap,
)

TIMELINE_PROPERTY = "angelo_motion_combo_timeline"
NLA_TRACK_NAME = "PoseConnectorClips"
EASING = ("FLOW", "EASE", "LINEAR", "STEP")
ITEM_KINDS = ("clip", "pose", "prompt")
LIMIT = 1048574


def _integer(value, low, field):
    if type(value) is not int or not low <= value <= LIMIT:
        raise ValueError("combo.%s must be an integer from %d to %d" % (field, low, LIMIT))
    return value


def _normalize_vec3(value, default=(0.0, 0.0, 0.0)):
    if value is None:
        return tuple(float(v) for v in default)
    if len(value) < 3:
        raise ValueError("expected a 3D vector")
    return (float(value[0]), float(value[1]), float(value[2]))


def _normalize_pose_channels(channels):
    if not channels:
        return {}
    out = {}
    for path, vals in channels.items():
        if isinstance(vals, (list, tuple)):
            out[str(path)] = tuple(None if v is None else float(v) for v in vals)
        elif isinstance(vals, (int, float)):
            out[str(path)] = (float(vals),)
    return out


def _normalize_skeleton(segments):
    if not segments:
        return ()
    return tuple((_normalize_vec3(a), _normalize_vec3(b)) for a, b in segments)


def _normalize_root_samples(samples):
    if not samples:
        return ()
    if isinstance(samples, dict):
        pairs = sorted((int(f), _normalize_vec3(pt)) for f, pt in samples.items())
    else:
        pairs = sorted((int(f), _normalize_vec3(pt)) for f, pt in samples)
    return tuple(pairs)


def _normalize_mapping(value):
    return copy.deepcopy(value) if isinstance(value, dict) else None


def clip_slot(action_name, start, duration, *, clip_id=None, name=None, ease="FLOW",
              nla_track=NLA_TRACK_NAME, start_pose=None, end_pose=None,
              start_skeleton=None, end_skeleton=None, root_samples=None,
              clip_frames=None, out_velocity=None, in_velocity=None,
              fps=None, source_frame_start=None, source_frame_end=None,
              source_digest=None, support=None, prop_occupancy=None,
              cloth_hair_state=None, face_track=None, transition_mode="AUDITION_CUT"):
    """Validated locked animation clip item placed on the Pose Connector timeline."""
    action_text = str(action_name or "").strip()
    if not action_text:
        raise ValueError("clip.action_name is required")
    if ease not in EASING:
        raise ValueError("clip ease must be one of " + ", ".join(EASING))
    if transition_mode not in TRANSITION_MODES:
        raise ValueError("transition_mode must be one of " + ", ".join(TRANSITION_MODES))
    start_f = _integer(int(start), -LIMIT, "clip.start")
    dur = _integer(int(duration), 1, "clip.duration")
    end_f = start_f + dur - 1
    if end_f > LIMIT:
        raise ValueError("clip goes beyond the end of the timeline")
    norm_fps = _normalize_fps(fps)
    src_start = start_f if source_frame_start is None else _integer(int(source_frame_start), -LIMIT, "clip.source_frame_start")
    src_end = (src_start + dur - 1) if source_frame_end is None else _integer(int(source_frame_end), src_start, "clip.source_frame_end")
    strip_dur = max(0, dur - 1)
    last_time = round(strip_dur / norm_fps, 6) if norm_fps is not None else None
    norm_start_pose = _normalize_pose_channels(start_pose)
    norm_end_pose = _normalize_pose_channels(end_pose) if end_pose is not None else dict(norm_start_pose)
    norm_frames = {}
    if isinstance(clip_frames, dict):
        for f, ch in clip_frames.items():
            norm_frames[int(f)] = _normalize_pose_channels(ch)
    norm_roots = _normalize_root_samples(root_samples)
    if not norm_roots:
        loc0 = norm_start_pose.get("location")
        loc1 = norm_end_pose.get("location")
        if loc0 and None not in loc0[:3]:
            p0 = _normalize_vec3(loc0)
            p1 = _normalize_vec3(loc1) if (loc1 and None not in loc1[:3]) else p0
            norm_roots = ((start_f, p0),) if start_f == end_f else ((start_f, p0), (end_f, p1))
    return {
        "kind": "clip",
        "id": str(clip_id or f"clip:{action_text}:{start_f}"),
        "name": str(name or action_text),
        "action_name": action_text,
        "start": start_f,
        "end": end_f,
        "duration": dur,
        "sample_count": dur,
        "strip_duration": strip_dur,
        "fps": norm_fps,
        "last_frame_time": last_time,
        "source_frame_start": src_start,
        "source_frame_end": src_end,
        "source_digest": None if source_digest is None else str(source_digest),
        "support": _normalize_support(support),
        "prop_occupancy": _normalize_props(prop_occupancy),
        "cloth_hair_state": _normalize_mapping(cloth_hair_state),
        "face_track": _normalize_mapping(face_track),
        "transition_mode": transition_mode,
        "hold": 0,
        "ease": ease,
        "locked": True,
        "nla_track": str(nla_track or NLA_TRACK_NAME),
        "start_pose": norm_start_pose,
        "end_pose": norm_end_pose,
        "start_skeleton": _normalize_skeleton(start_skeleton),
        "end_skeleton": _normalize_skeleton(end_skeleton),
        "root_samples": norm_roots,
        "clip_frames": norm_frames,
        "in_velocity": _normalize_vec3(in_velocity) if in_velocity is not None else None,
        "out_velocity": _normalize_vec3(out_velocity) if out_velocity is not None else None,
    }


def pose_slot(frame, *, hold=0, pose_id=None, name=None, ease="FLOW",
              pose=None, skeleton=None, root=None, fps=None, support=None,
              prop_occupancy=None, cloth_hair_state=None, face_track=None):
    """Validated locked user key pose placed on the Pose Connector timeline."""
    if ease not in EASING:
        raise ValueError("pose ease must be one of " + ", ".join(EASING))
    start_f = _integer(int(frame), -LIMIT, "pose.frame")
    hold_f = _integer(int(hold), 0, "pose.hold")
    end_f = start_f + hold_f
    if end_f > LIMIT:
        raise ValueError("pose goes beyond the end of the timeline")
    norm_fps = _normalize_fps(fps)
    norm_pose = _normalize_pose_channels(pose)
    if root is not None:
        root_pt = _normalize_vec3(root)
    elif "location" in norm_pose and None not in norm_pose["location"][:3]:
        root_pt = _normalize_vec3(norm_pose["location"])
    else:
        root_pt = (0.0, 0.0, 0.0)
    samples = ((start_f, root_pt),) if hold_f == 0 else ((start_f, root_pt), (end_f, root_pt))
    return {
        "kind": "pose",
        "id": str(pose_id or f"pose:{start_f}"),
        "name": str(name or f"Pose F {start_f}"),
        "frame": start_f,
        "start": start_f,
        "end": end_f,
        "duration": hold_f + 1,
        "sample_count": hold_f + 1,
        "strip_duration": hold_f,
        "fps": norm_fps,
        "last_frame_time": round(hold_f / norm_fps, 6) if norm_fps is not None else None,
        "support": _normalize_support(support),
        "prop_occupancy": _normalize_props(prop_occupancy),
        "cloth_hair_state": _normalize_mapping(cloth_hair_state),
        "face_track": _normalize_mapping(face_track),
        "hold": hold_f,
        "ease": ease,
        "locked": True,
        "start_pose": dict(norm_pose),
        "end_pose": dict(norm_pose),
        "pose": dict(norm_pose),
        "start_skeleton": _normalize_skeleton(skeleton),
        "end_skeleton": _normalize_skeleton(skeleton),
        "skeleton": _normalize_skeleton(skeleton),
        "root": root_pt,
        "root_samples": samples,
    }


def _shift_item(item, delta):
    """Return a copy of ``item`` shifted by ``delta`` frames (updating root_samples and clip_frames keys)."""
    moved = copy.deepcopy(item)
    if delta == 0:
        return moved
    new_start = _integer(int(moved["start"]) + int(delta), -LIMIT, "start")
    if moved["kind"] in ("clip", "prompt"):
        dur = max(1, int(moved.get("duration", moved["end"] - moved["start"] + 1)))
        new_end = _integer(new_start + dur - 1, -LIMIT, "end")
        moved["start"], moved["end"], moved["duration"] = new_start, new_end, dur
        sample_count = int(moved.get("sample_count", dur))
        if not moved.get("shared_terminal"):
            sample_count = dur
        moved["sample_count"] = sample_count
        moved["strip_duration"] = max(0, sample_count - 1)
        if moved.get("clip_frames"):
            moved["clip_frames"] = {int(f) + int(delta): ch for f, ch in moved["clip_frames"].items()}
    else:
        hold = max(0, int(moved.get("hold", moved["end"] - moved["start"])))
        new_end = _integer(new_start + hold, -LIMIT, "end")
        moved["frame"], moved["start"], moved["end"], moved["hold"] = new_start, new_start, new_end, hold
        moved["sample_count"] = hold + 1
        moved["strip_duration"] = hold
    if moved.get("root_samples"):
        moved["root_samples"] = tuple((int(f) + int(delta), pt) for f, pt in moved["root_samples"])
    return moved


def timeline_state(items=(), transitions=None):
    """Create a normalized timeline container ``{"items": [...], "transitions": {...}}``."""
    ordered = sorted((copy.deepcopy(item) for item in items), key=lambda it: (int(it["start"]), int(it["end"])))
    trans = prune_stale_transitions(ordered, transitions) if isinstance(transitions, dict) else {}
    return {"items": ordered, "transitions": trans}


def drop_clip_into_timeline(items, clip, *, target_frame=None, min_gap=1, default_gap=12):
    """Drop a clip item onto the ordered timeline at ``target_frame`` without overlapping neighbors.

    ``min_gap=0`` permits shared-boundary joins between compatible consecutive clips.
    Returns ``(new_items, inserted_index)`` with all clip durations and user key poses preserved.
    """
    existing = sorted((copy.deepcopy(it) for it in items), key=lambda it: (int(it["start"]), int(it["end"])))
    new_item = copy.deepcopy(clip)
    min_gap = max(0, int(min_gap))
    if target_frame is None:
        if existing:
            want_start = int(existing[-1]["end"]) + max(min_gap, int(default_gap))
        else:
            want_start = int(new_item["start"])
    else:
        want_start = int(target_frame)
    new_item = _shift_item(new_item, want_start - int(new_item["start"]))

    # Find insertion slot by start frame, clamp after predecessor, and push overlapping successors forward.
    insert_at = 0
    while insert_at < len(existing) and int(existing[insert_at]["start"]) <= int(new_item["start"]):
        insert_at += 1
    if insert_at > 0:
        min_start = int(existing[insert_at - 1]["end"]) + min_gap
        if int(new_item["start"]) < min_start:
            new_item = _shift_item(new_item, min_start - int(new_item["start"]))
    existing.insert(insert_at, new_item)
    for idx in range(insert_at + 1, len(existing)):
        need_start = int(existing[idx - 1]["end"]) + min_gap
        if int(existing[idx]["start"]) < need_start:
            existing[idx] = _shift_item(existing[idx], need_start - int(existing[idx]["start"]))
    return existing, insert_at


def drag_clip_offset(items, index, delta_frames, *, min_gap=1, push_following=True):
    """Drag timeline item ``index`` by ``delta_frames`` while keeping frames non-overlapping.

    ``min_gap=0`` permits shared-boundary placement. Returns ``(updated_items, applied_delta)``.
    """
    ordered = [copy.deepcopy(it) for it in items]
    if not 0 <= index < len(ordered):
        raise ValueError("timeline item index out of range")
    min_gap = max(0, int(min_gap))
    item = ordered[index]
    orig_start = int(item["start"])
    desired_start = orig_start + int(delta_frames)
    if index > 0:
        floor_start = int(ordered[index - 1]["end"]) + min_gap
        desired_start = max(desired_start, floor_start)
    span = int(item["end"]) - orig_start
    if not push_following and index + 1 < len(ordered):
        ceil_start = int(ordered[index + 1]["start"]) - min_gap - span
        desired_start = min(desired_start, max(orig_start, ceil_start) if desired_start >= orig_start else ceil_start)
        if index > 0:
            desired_start = max(desired_start, int(ordered[index - 1]["end"]) + min_gap)
    applied = desired_start - orig_start
    ordered[index] = _shift_item(item, applied)
    if push_following:
        for idx in range(index + 1, len(ordered)):
            need_start = int(ordered[idx - 1]["end"]) + min_gap
            if int(ordered[idx]["start"]) < need_start:
                ordered[idx] = _shift_item(ordered[idx], need_start - int(ordered[idx]["start"]))
    return ordered, applied


def reorder_timeline_item(items, src_index, dst_index, *, default_gap=12, share_boundary=False):
    """Move item from ``src_index`` to ``dst_index`` and reflow frame ranges preserving durations, holds and gaps.

    When ``share_boundary=True`` (or the original sequence uses zero-gap shared boundaries), only the final clip
    retains its terminal sample so the total sample count remains invariant across reorders.
    """
    ordered = [copy.deepcopy(it) for it in items]
    if not (0 <= src_index < len(ordered) and 0 <= dst_index < len(ordered)):
        raise ValueError("timeline reorder index out of range")
    if src_index == dst_index:
        return ordered
    anchor_start = int(ordered[0]["start"])
    had_shared = any(
        bool(ordered[i - 1].get("shared_terminal")) or int(ordered[i]["start"]) == int(ordered[i - 1]["end"])
        for i in range(1, len(ordered))
    )
    if share_boundary or had_shared:
        moved = ordered.pop(src_index)
        ordered.insert(dst_index, moved)
        return join_compatible_clips(ordered, start_frame=anchor_start, check_endpoints=False)["items"]
    gaps = [
        max(0, int(ordered[i]["start"]) - int(ordered[i - 1]["end"]))
        for i in range(1, len(ordered))
    ]
    moved = ordered.pop(src_index)
    ordered.insert(dst_index, moved)
    cursor = anchor_start
    reflowed = []
    for idx, item in enumerate(ordered):
        if idx > 0:
            gap = gaps[idx - 1] if idx - 1 < len(gaps) else max(1, int(default_gap))
            cursor = int(reflowed[-1]["end"]) + max(0, gap)
        reflowed.append(_shift_item(item, cursor - int(item["start"])))
    return reflowed


def build_nla_sync_plan(items, *, track_name=NLA_TRACK_NAME):
    """Build deterministic NLA strip definitions with separated sample_count, strip_duration and last_frame_time."""
    plan = []
    for idx, item in enumerate(items):
        kind = item.get("kind")
        if kind == "prompt":
            if item.get("status") not in ("CACHED", None):
                continue
            action_name = item.get("cached_action") or item.get("action_name")
            if not action_name:
                continue
        elif kind == "clip":
            action_name = item["action_name"]
        else:
            continue
        start_f = int(item["start"])
        end_f = int(item["end"])
        owned = max(1, end_f - start_f + 1)
        sample_count = int(item.get("sample_count", owned))
        strip_dur = int(item.get("strip_duration", max(0, sample_count - 1)))
        fps = item.get("fps")
        plan.append({
            "index": idx,
            "slot_id": str(item["id"]),
            "action_name": str(action_name),
            "strip_name": str(item.get("name") or action_name),
            "track_name": str(item.get("nla_track") or track_name),
            "frame_start": start_f,
            "frame_end": end_f,
            "nla_frame_end": max(start_f + 1, end_f),
            "duration": owned,
            "sample_count": sample_count,
            "strip_duration": strip_dur,
            "fps": fps,
            "last_frame_time": round(strip_dur / float(fps), 6) if fps else None,
            "source_frame_start": item.get("source_frame_start", start_f),
            "source_frame_end": item.get("source_frame_end", end_f),
            "action_slot_handle": int(item.get("cached_action_slot") or 0),
            "source_digest": item.get("source_digest"),
            "support": item.get("support"),
            "prop_occupancy": item.get("prop_occupancy") or {},
            "face_track": item.get("face_track"),
            "transition_mode": item.get("transition_mode", "AUDITION_CUT"),
            "scale": 1.0,
        })
    return plan


def find_timeline_gaps(items, *, existing_transitions=None, include_adjacent=False):
    """Scan ordered clips & key poses and return metadata for every inter-item transition gap.

    Adjacent items with zero interior frames (``end_f - start_f <= 1``) do not emit phantom empty gaps
    unless ``include_adjacent=True`` is explicitly requested.
    """
    transitions = existing_transitions if isinstance(existing_transitions, dict) else {}
    by_fp = {}
    for tr in transitions.values():
        fp = _transition_fingerprint(tr)
        if fp is not None:
            by_fp[fp] = tr
    gaps = []
    min_span = 1 if include_adjacent else 2
    for idx in range(len(items) - 1):
        left, right = items[idx], items[idx + 1]
        start_f, end_f = int(left["end"]), int(right["start"])
        span = end_f - start_f
        if span < min_span:
            continue
        fp = gap_fingerprint(left, right)
        cand = transitions.get(idx) if idx in transitions else transitions.get(str(idx))
        existing = cand if transition_matches_gap(cand, left, right) else by_fp.get(fp)
        gaps.append({
            "index": idx,
            "left_index": idx,
            "right_index": idx + 1,
            "left_id": str(left["id"]),
            "right_id": str(right["id"]),
            "left_kind": str(left["kind"]),
            "right_kind": str(right["kind"]),
            "start_frame": start_f,
            "end_frame": end_f,
            "fingerprint": list(fp),
            "span": span,
            "interior_frames": max(0, span - 1),
            "filled": existing is not None,
            "seed": int(existing.get("seed", 0)) if isinstance(existing, dict) else 0,
            "style": str(existing.get("style", right.get("ease", "FLOW"))) if isinstance(existing, dict) else str(right.get("ease", "FLOW")),
            "revision": int(existing.get("revision", 0)) if isinstance(existing, dict) else 0,
        })
    return gaps


def _item_outgoing_pose(item):
    return item.get("end_pose") or item.get("pose") or item.get("start_pose") or {}


def _item_incoming_pose(item):
    return item.get("start_pose") or item.get("pose") or item.get("end_pose") or {}


def _item_root_at(item, which):
    samples = item.get("root_samples") or ()
    if samples:
        return tuple(float(c) for c in (samples[0][1] if which == "start" else samples[-1][1]))
    pose = _item_incoming_pose(item) if which == "start" else _item_outgoing_pose(item)
    loc = pose.get("location")
    if loc and len(loc) >= 3 and None not in loc[:3]:
        return (float(loc[0]), float(loc[1]), float(loc[2]))
    if item.get("root") is not None:
        return _normalize_vec3(item["root"])
    return (0.0, 0.0, 0.0)


def _item_root_velocity(item, which):
    explicit = item.get("in_velocity" if which == "start" else "out_velocity")
    if explicit is not None:
        return _normalize_vec3(explicit)
    samples = item.get("root_samples") or ()
    if len(samples) >= 2:
        (f0, p0), (f1, p1) = (samples[0], samples[1]) if which == "start" else (samples[-2], samples[-1])
        dt = max(1.0, float(f1 - f0))
        return tuple((p1[k] - p0[k]) / dt for k in range(3))
    return (0.0, 0.0, 0.0)
