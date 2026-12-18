# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pose Connector timing, CPU gap transitions and the public frame-based MOTION contract. No Blender dependency."""

import json
import math

from .motion_combo_timeline import (  # noqa: F401 - re-exported timeline/slot/NLA/gap helpers
    EASING,
    ITEM_KINDS,
    LIMIT,
    NLA_TRACK_NAME,
    SUPPORT_MODES,
    TIMELINE_PROPERTY,
    TRANSITION_MODES,
    _integer,
    _item_incoming_pose,
    _item_outgoing_pose,
    _item_root_at,
    _item_root_velocity,
    _normalize_pose_channels,
    _normalize_root_samples,
    _normalize_skeleton,
    _normalize_vec3,
    _shift_item,
    build_nla_sync_plan,
    clip_slot,
    delete_timeline_item,
    deserialize_timeline,
    drag_clip_offset,
    drop_clip_into_timeline,
    find_timeline_gaps,
    gap_fingerprint,
    join_compatible_clips,
    pose_slot,
    prune_stale_transitions,
    reorder_timeline_item,
    serialize_timeline,
    timeline_state,
    transition_matches_gap,
)

PROPERTY = "angelo_motion_combo"
EFFECTS = ("TRAILS", "ECHOES", "ACCENTS", "CAMERA")


def schema():
    pose = {"type": "object", "required": ["frame"], "properties": {
        "frame": {"type": "integer"}, "gap": {"type": "integer"}, "hold": {"type": "integer"},
        "ease": {"type": "string", "enum": list(EASING)}}}
    return {"type": "object", "required": ["poses"], "properties": {
        "poses": {"type": "array", "items": pose}, "start": {"type": "integer"},
        "effects": {"type": "array", "items": {"type": "string", "enum": list(EFFECTS)}}}}


def pose(frame, gap=12, hold=0, ease="FLOW"):
    if ease not in EASING:
        raise ValueError("combo pose ease is one of " + ", ".join(EASING))
    return dict(frame=_integer(frame, -LIMIT, "pose.frame"), gap=_integer(gap, 1, "pose.gap"),
                hold=_integer(hold, 0, "pose.hold"), ease=ease)


def timing(poses, start):
    """Arrival and release for each pose. A gap measures motion from the preceding release to this arrival."""
    frame = start
    for i, entry in enumerate(poses):
        if i:
            frame += entry["gap"]
        end = frame + entry["hold"]
        yield frame, end
        frame = end


def split(poses, start, index, frame):
    """Insert a new pose on the take's time axis. The preceding hold and all other arrivals stay put."""
    if not 0 < index < len(poses):
        raise ValueError("select the destination of a transition")
    times = list(timing(poses, start))
    left, right = times[index - 1][1], times[index][0]
    if not left < frame < right:
        raise ValueError("the new pose must be strictly inside the transition")
    middle = pose(frame, frame - left, ease=poses[index]["ease"])
    return middle, dict(poses[index], gap=right - frame)


def gap_seed_key(first, last):
    """Stored only on the new action, so changing or undoing a take also restores the variation."""
    return "angelo_gap_seed_%d_%d" % (first, last)


def recipe(value):
    if not isinstance(value, dict) or set(value) - {"poses", "start", "effects"}:
        raise ValueError("combo takes poses, start and effects")
    sources = value.get("poses")
    if not isinstance(sources, list) or len(sources) < 2:
        raise ValueError("combo.poses needs at least two source poses from the rig's action")
    poses = []
    for entry in sources:
        if not isinstance(entry, dict) or "frame" not in entry or set(entry) - {"frame", "gap", "hold", "ease"}:
            raise ValueError("each combo pose takes frame and optional gap, hold and ease")
        frame = _integer(entry["frame"], -LIMIT, "pose.frame")
        gap = frame - poses[-1]["frame"] if poses else 0
        poses.append(pose(frame, entry.get("gap", gap if gap > 0 else 12),
                          entry.get("hold", 0), entry.get("ease", "FLOW")))
    start = _integer(value.get("start", poses[0]["frame"]), -LIMIT, "start")
    effects = value.get("effects", [])
    if not isinstance(effects, list) or len(effects) > len(EFFECTS) or any(e not in EFFECTS for e in effects) \
            or len(set(effects)) != len(effects):
        raise ValueError("combo.effects lists each at most once from " + ", ".join(EFFECTS))
    _, last = list(timing(poses, start))[-1]
    if last > LIMIT:
        raise ValueError("the pose sequence goes beyond the end of the timeline")
    return dict(poses=poses, start=start, effects=list(effects))


def saved(action):
    """Only frame references and timing come from the file. Read transforms from the current action itself."""
    raw = action.get(PROPERTY) if action is not None else None
    if not isinstance(raw, str) or len(raw) > 8 * 1024 * 1024:
        return None
    try:
        data = json.loads(raw)
        if type(data["version"]) is int and data["version"] == 2:
            return recipe(data["combo"])
    except (KeyError, ValueError, TypeError, RecursionError):
        pass
    return None


def stored(combo):
    """On reopen each source is now a key in the action just created, including reordered and duplicate poses."""
    poses = [dict(entry, frame=a) for entry, (a, _) in zip(combo["poses"], timing(combo["poses"], combo["start"]))]
    return json.dumps(dict(version=2, combo=dict(combo, poses=poses)), separators=(",", ":"))


def keys(poses, start):
    """(frame, pose index, outgoing interpolation). Holds need only one extra key, regardless of duration."""
    for i, (a, b) in enumerate(timing(poses, start)):
        outgoing = poses[i + 1]["ease"] if i + 1 < len(poses) else "FLOW"
        if b > a:
            yield a, i, "STEP"
        yield b, i, outgoing


def continuous(values):
    """Equivalent quaternion signs follow a common hemisphere between each pair, including across 180 degrees."""
    result = []
    for q in values:
        if result and sum(x * y for x, y in zip(result[-1], q)) < 0:
            q = tuple(-x for x in q)
        result.append(q)
    return result


def _shape_time(u, style, timing_bias=0.0):
    u = max(0.0, min(1.0, float(u)))
    if timing_bias:
        gamma = math.exp(-max(-0.85, min(0.85, float(timing_bias))))
        u = u ** gamma
    if style == "LINEAR":
        return u
    if style == "STEP":
        return 0.0 if u < 1.0 else 1.0
    if style == "EASE":
        return 0.5 - 0.5 * math.cos(math.pi * u)
    # FLOW: quintic C2 smoothstep for zero acceleration jump at clip/pose boundaries.
    return u * u * u * (u * (6.0 * u - 15.0) + 10.0)


def _slerp_quat(q0, q1, t):
    n0 = math.sqrt(sum(c * c for c in q0)) or 1.0
    n1 = math.sqrt(sum(c * c for c in q1)) or 1.0
    a = tuple(c / n0 for c in q0)
    b = tuple(c / n1 for c in q1)
    dot = sum(x * y for x, y in zip(a, b))
    if dot < 0.0:
        b = tuple(-x for x in b)
        dot = -dot
    if dot > 0.9995:
        out = tuple(a[i] + t * (b[i] - a[i]) for i in range(4))
        norm = math.sqrt(sum(c * c for c in out)) or 1.0
        return tuple(c / norm for c in out)
    theta = math.acos(max(-1.0, min(1.0, dot)))
    sin_t = math.sin(theta)
    w0 = math.sin((1.0 - t) * theta) / sin_t
    w1 = math.sin(t * theta) / sin_t
    return tuple(w0 * a[i] + w1 * b[i] for i in range(4))


def _seed_unit(seed, channel_hash=0):
    """Deterministic pseudo-random scalar in [-1.0, 1.0] for reproducible CPU gap variations."""
    if int(seed) == 0:
        return 0.0
    x = ((int(seed) * 1103515245 + int(channel_hash) * 12345 + 1013904223) & 0x7FFFFFFF)
    return (x / float(0x3FFFFFFF)) - 1.0


def synthesize_cpu_gap_transition(left_item, right_item, *, gap_index=0, style="FLOW",
                                  seed=0, timing_bias=0.0, arc_lift=None, revision=1):
    """Generate a smooth C1-continuous CPU transition across the gap between ``left_item`` and ``right_item``.

    Strictly writes interior frames ``(start_frame < f < end_frame)`` so adjacent clips and user key poses stay locked.
    """
    if style not in EASING:
        raise ValueError("transition style must be one of " + ", ".join(EASING))
    start_f = int(left_item["end"])
    end_f = int(right_item["start"])
    span = end_f - start_f
    if span <= 0:
        raise ValueError("no gap between items")
    left_pose = _item_outgoing_pose(left_item)
    right_pose = _item_incoming_pose(right_item)
    p0 = _item_root_at(left_item, "end")
    p1 = _item_root_at(right_item, "start")
    v0 = _item_root_velocity(left_item, "end")
    v1 = _item_root_velocity(right_item, "start")
    horiz = math.hypot(p1[0] - p0[0], p1[1] - p0[1])
    seed_val = int(seed)
    lateral_seed = _seed_unit(seed_val, gap_index + 17)
    lift = float(arc_lift) if arc_lift is not None else min(0.18, 0.04 * horiz + 0.03 * abs(lateral_seed))
    # Tangents scaled to gap span; clamped so short gaps never overshoot wildly.
    t_scale = float(span) * (0.45 if style == "FLOW" else 0.25 if style == "EASE" else 0.0)
    m0 = tuple(v0[k] * t_scale for k in range(3))
    m1 = tuple(v1[k] * t_scale for k in range(3))
    # Perpendicular horizontal offset driven by seed (zero when seed == 0 or linear/step).
    if horiz > 1e-6 and style in ("FLOW", "EASE"):
        perp = (-(p1[1] - p0[1]) / horiz, (p1[0] - p0[0]) / horiz, 0.0)
        sway = lateral_seed * min(0.25, 0.14 * horiz)
    else:
        perp, sway = (0.0, 0.0, 0.0), 0.0

    def _eval_root(u):
        s = _shape_time(u, style, timing_bias)
        if style in ("LINEAR", "STEP"):
            return tuple(p0[k] + s * (p1[k] - p0[k]) for k in range(3))
        h00 = 2.0 * s**3 - 3.0 * s**2 + 1.0
        h10 = s**3 - 2.0 * s**2 + s
        h01 = -2.0 * s**3 + 3.0 * s**2
        h11 = s**3 - s**2
        env = math.sin(math.pi * s) ** 2
        x = h00 * p0[0] + h10 * m0[0] + h01 * p1[0] + h11 * m1[0] + perp[0] * sway * env
        y = h00 * p0[1] + h10 * m0[1] + h01 * p1[1] + h11 * m1[1] + perp[1] * sway * env
        z = h00 * p0[2] + h10 * m0[2] + h01 * p1[2] + h11 * m1[2] + lift * env
        z = max(z, min(p0[2], p1[2]))
        return (round(x, 6), round(y, 6), round(z, 6))

    all_paths = sorted(set(left_pose) | set(right_pose))
    frames = {}
    root_points = [(start_f, tuple(round(c, 6) for c in p0))]
    for f in range(start_f + 1, end_f):
        u = (f - start_f) / float(span)
        s = _shape_time(u, style, timing_bias)
        root_pt = _eval_root(u)
        root_points.append((f, root_pt))
        frame_channels = {}
        for c_idx, path in enumerate(all_paths):
            v_left = left_pose.get(path)
            v_right = right_pose.get(path)
            if v_left is None:
                v_left = v_right
            if v_right is None:
                v_right = v_left
            if path == "location" and len(v_left) >= 3 and None not in v_left[:3] and None not in v_right[:3]:
                frame_channels[path] = root_pt
            elif path.endswith(".rotation_quaternion") and len(v_left) == 4 and len(v_right) == 4 and None not in v_left and None not in v_right:
                frame_channels[path] = tuple(round(c, 6) for c in _slerp_quat(v_left, v_right, s))
            else:
                env = math.sin(math.pi * s) ** 2 if style in ("FLOW", "EASE") else 0.0
                bump = 0.03 * _seed_unit(seed_val, gap_index * 31 + c_idx) * env
                vals = []
                for a, b in zip(v_left, v_right):
                    if a is None or b is None:
                        vals.append(None)
                    else:
                        vals.append(round(a + s * (b - a) + bump * (abs(b - a) + 0.1), 6))
                frame_channels[path] = tuple(vals)
        if "location" not in frame_channels:
            frame_channels["location"] = root_pt
        frames[f] = frame_channels
    root_points.append((end_f, tuple(round(c, 6) for c in p1)))
    return {
        "gap_index": int(gap_index),
        "start_frame": start_f,
        "end_frame": end_f,
        "left_id": str(left_item["id"]),
        "right_id": str(right_item["id"]),
        "fingerprint": list(gap_fingerprint(left_item, right_item)),
        "style": style,
        "seed": seed_val,
        "timing_bias": float(timing_bias),
        "engine": "cpu_hermite",
        "frames": frames,
        "root_points": tuple(root_points),
        "revision": int(revision),
    }


def generate_all_missing_gaps(timeline, *, default_style="FLOW", seed=0, overwrite_existing=False, solver=None):
    """Scan the ordered timeline of clips & key poses and fill every missing gap on CPU in one pass.

    Guarantees zero mutation to any clip item, user key pose, or existing filled gap (unless ``overwrite_existing``).
    """
    state = timeline_state(timeline.get("items", ()), timeline.get("transitions", {}))
    items = state["items"]
    transitions = state["transitions"]
    gaps = find_timeline_gaps(items, existing_transitions=transitions)
    generated, skipped = [], []
    synth = solver if callable(solver) else synthesize_cpu_gap_transition
    for gap in gaps:
        idx = gap["index"]
        if gap["filled"] and not overwrite_existing:
            skipped.append(idx)
            continue
        left_item, right_item = items[gap["left_index"]], items[gap["right_index"]]
        style = right_item.get("ease") or default_style
        gap_seed = int(seed) + idx if int(seed) else 0
        prev_rev = int(transitions[idx].get("revision", 0)) if idx in transitions else 0
        transitions[idx] = synth(
            left_item, right_item, gap_index=idx, style=style, seed=gap_seed, revision=prev_rev + 1,
        )
        generated.append(idx)
    return {
        "timeline": {"items": items, "transitions": transitions},
        "generated_gaps": generated,
        "skipped_gaps": skipped,
        "total_gaps": len(gaps),
        "engine": "custom_cpu" if callable(solver) else "cpu_hermite",
    }


def revise_single_gap(timeline, gap_index, *, style=None, seed=None, timing_bias=None,
                      delta_frames=None, solver=None):
    """Regenerate ONLY ``gap_index`` with revised style/timing/seed while keeping clips, poses and other gaps intact."""
    state = timeline_state(timeline.get("items", ()), timeline.get("transitions", {}))
    items = state["items"]
    transitions = state["transitions"]
    gaps = find_timeline_gaps(items, existing_transitions=transitions)
    target = next((g for g in gaps if g["index"] == int(gap_index)), None)
    if target is None:
        raise ValueError("gap index not found on timeline: %r" % (gap_index,))
    idx = target["index"]
    if delta_frames is not None and int(delta_frames) != 0:
        # Optional timing adjustment shifts only items strictly after the gap, keeping clip durations and poses intact.
        old_ranges = [(int(it["start"]), int(it["end"])) for it in items]
        items, _applied = drag_clip_offset(items, target["right_index"], int(delta_frames), min_gap=1, push_following=True)
        # Update each downstream transition by the actual shift of its bracketing items (handles non-uniform slack).
        for other_idx, trans in list(transitions.items()):
            if other_idx <= idx or other_idx + 1 >= len(items):
                continue
            d_left = int(items[other_idx]["end"]) - old_ranges[other_idx][1]
            d_right = int(items[other_idx + 1]["start"]) - old_ranges[other_idx + 1][0]
            if d_left == d_right and d_left != 0:
                trans["start_frame"] += d_left
                trans["end_frame"] += d_left
                trans["fingerprint"] = list(gap_fingerprint(items[other_idx], items[other_idx + 1]))
                trans["frames"] = {int(f) + d_left: ch for f, ch in trans["frames"].items()}
                trans["root_points"] = tuple((int(f) + d_left, pt) for f, pt in trans["root_points"])
            elif d_left != d_right:
                # Gap width changed because downstream slack absorbed part of the push; re-synthesize that gap cleanly.
                span_new = int(items[other_idx + 1]["start"]) - int(items[other_idx]["end"])
                if span_new <= 1:
                    transitions.pop(other_idx, None)
                else:
                    s_fn = solver if callable(solver) else synthesize_cpu_gap_transition
                    transitions[other_idx] = s_fn(
                        items[other_idx], items[other_idx + 1], gap_index=other_idx,
                        style=trans.get("style", "FLOW"), seed=int(trans.get("seed", 0)),
                        timing_bias=float(trans.get("timing_bias", 0.0)), revision=int(trans.get("revision", 0)) + 1,
                    )
    prev = transitions.get(idx)
    prev_rev = int(prev.get("revision", 0)) if isinstance(prev, dict) else 0
    prev_seed = int(prev.get("seed", 0)) if isinstance(prev, dict) else 0
    used_seed = (prev_seed + 1) if seed is None else int(seed)
    used_style = style or (prev.get("style") if isinstance(prev, dict) else None) or items[target["right_index"]].get("ease", "FLOW")
    used_bias = float(timing_bias) if timing_bias is not None else float(prev.get("timing_bias", 0.0) if isinstance(prev, dict) else 0.0)
    synth = solver if callable(solver) else synthesize_cpu_gap_transition
    transitions[idx] = synth(
        items[target["left_index"]], items[target["right_index"]],
        gap_index=idx, style=used_style, seed=used_seed, timing_bias=used_bias, revision=prev_rev + 1,
    )
    return {
        "timeline": {"items": items, "transitions": transitions},
        "gap_index": idx,
        "previous_revision": prev_rev,
        "revision": prev_rev + 1,
        "seed": used_seed,
        "style": used_style,
        "timing_bias": used_bias,
        "preserved_items": len(items),
        "preserved_other_gaps": len([k for k in transitions if k != idx]),
    }
