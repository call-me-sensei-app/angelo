# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-stdlib Pose Connector slot metadata normalizers, shared-boundary clip joining, and JSON persistence."""

import json
import math

SUPPORT_MODES = ("standing_planted", "seated", "airborne", "custom")
TRANSITION_MODES = ("AUDITION_CUT", "CONTINUOUS_PERFORMANCE")


def normalize_fps(fps):
    if fps is None:
        return None
    if isinstance(fps, bool):
        raise ValueError("fps must be a positive finite number")
    val = float(fps)
    if not math.isfinite(val) or val <= 0.0:
        raise ValueError("fps must be a positive finite number")
    return val


def normalize_support(support):
    if support is None:
        return None
    if isinstance(support, str):
        mode = support.strip()
        if mode not in SUPPORT_MODES:
            raise ValueError("support mode must be one of " + ", ".join(SUPPORT_MODES))
        return {"mode": mode, "stance": mode, "plane_z": None, "anchors": ()}
    if not isinstance(support, dict):
        raise ValueError("support must be a string or mapping")
    mode = str(support.get("mode") or support.get("stance") or "standing_planted").strip()
    if mode not in SUPPORT_MODES:
        raise ValueError("support mode must be one of " + ", ".join(SUPPORT_MODES))
    plane_z = support.get("plane_z")
    anchors = tuple(str(a) for a in (support.get("anchors") or ()))
    return {
        "mode": mode,
        "stance": str(support.get("stance") or mode),
        "plane_z": None if plane_z is None else float(plane_z),
        "anchors": anchors,
    }


def normalize_props(prop_occupancy):
    if not prop_occupancy:
        return {}
    if not isinstance(prop_occupancy, dict):
        raise ValueError("prop_occupancy must be a mapping")
    out = {}
    for socket, info in prop_occupancy.items():
        if isinstance(info, str):
            out[str(socket)] = {"prop_id": info, "occupied": True, "required": True}
        elif isinstance(info, dict):
            prop_id = info.get("prop_id")
            out[str(socket)] = {
                "prop_id": None if prop_id is None else str(prop_id),
                "occupied": bool(info.get("occupied", prop_id is not None)),
                "required": bool(info.get("required", False)),
            }
        elif info is None:
            out[str(socket)] = {"prop_id": None, "occupied": False, "required": False}
    return out


def poses_close(a, b, tol=1e-4):
    if not a and not b:
        return True
    if set(a) != set(b):
        return False
    for path in a:
        va, vb = a[path], b[path]
        if len(va) != len(vb):
            return False
        for x, y in zip(va, vb):
            if (x is None) != (y is None):
                return False
            if x is not None and abs(float(x) - float(y)) > tol:
                return False
    return True


def join_compatible_clips(items, *, start_frame=None, check_endpoints=True, pose_tol=1e-4):
    """Pack compatible consecutive clips on an elapsed-interval clock where only the final clip owns its terminal frame.

    Example: clips with 221, 181, and 234 samples starting at frame 0 pack into frames 0..633 (634 samples, 633
    elapsed intervals), sharing the identical boundary sample instead of duplicating it to 636.
    """
    from .motion_combo_timeline import (
        _item_incoming_pose,
        _item_outgoing_pose,
        _shift_item,
        build_nla_sync_plan,
    )
    seq = [dict(it) for it in items]
    if not seq:
        raise ValueError("Cannot join an empty clip sequence")
    cursor = int(seq[0]["start"]) if start_frame is None else int(start_frame)
    first_start = cursor
    ref_fps = next((it.get("fps") for it in seq if it.get("fps") is not None), None)
    ref_support = next((it.get("support") for it in seq if it.get("support")), None)
    packed = []
    for idx, item in enumerate(seq):
        if item.get("fps") is not None:
            if ref_fps is not None and abs(float(item["fps"]) - float(ref_fps)) > 1e-6:
                raise ValueError(f"Incompatible clip sample rate at slot {idx}: {item['fps']} vs {ref_fps}")
        if item.get("support"):
            if ref_support and (item["support"].get("mode"), item["support"].get("plane_z")) != (
                    ref_support.get("mode"), ref_support.get("plane_z")):
                raise ValueError(
                    f"Incompatible support transition at slot {idx}: "
                    f"{ref_support.get('mode')} -> {item['support'].get('mode')} requires an explicit transition"
                )
        if idx > 0:
            prev = seq[idx - 1]
            if check_endpoints and not poses_close(_item_outgoing_pose(prev), _item_incoming_pose(item), tol=pose_tol):
                raise ValueError(f"Boundary pose mismatch between slot {idx - 1} and slot {idx}")
        for sock, pinfo in (item.get("prop_occupancy") or {}).items():
            if pinfo.get("required") and (not pinfo.get("occupied") or not pinfo.get("prop_id")):
                raise ValueError(f"Missing required prop on socket {sock!r} at slot {idx}")
        raw_samples = int(item.get("sample_count", item.get("duration", int(item["end"]) - int(item["start"]) + 1)))
        if raw_samples < 1:
            raise ValueError(f"Slot {idx} must contain at least 1 sample")
        if item.get("kind") == "clip" and len(seq) > 1 and raw_samples < 2:
            raise ValueError(f"Clip slot {idx} needs at least 2 samples to share a boundary")
        owned = raw_samples - (1 if idx + 1 < len(seq) else 0)
        moved = _shift_item(item, cursor - int(item["start"]))
        moved["start"] = cursor
        moved["end"] = cursor + owned - 1
        moved["duration"] = owned
        moved["sample_count"] = raw_samples
        moved["owned_samples"] = owned
        moved["strip_duration"] = max(0, raw_samples - 1)
        moved["shared_terminal"] = idx + 1 < len(seq)
        if moved.get("fps"):
            moved["last_frame_time"] = round(moved["strip_duration"] / float(moved["fps"]), 6)
        packed.append(moved)
        cursor += owned
    total_samples = cursor - first_start
    total_intervals = max(0, total_samples - 1)
    return {
        "items": packed,
        "start_frame": first_start,
        "end_frame": first_start + total_intervals,
        "sample_count": total_samples,
        "strip_duration": total_intervals,
        "fps": ref_fps,
        "last_frame_time": round(total_intervals / float(ref_fps), 6) if ref_fps else None,
        "nla_plan": build_nla_sync_plan(packed),
    }


def serialize_timeline(timeline):
    """Encode ``timeline`` into a compact JSON string suitable for ``TIMELINE_PROPERTY`` persistence."""
    from .motion_combo_timeline import timeline_state
    state = timeline_state(timeline.get("items", ()), timeline.get("transitions", {}))
    if "global_seed" in timeline and timeline["global_seed"] is not None:
        state["global_seed"] = max(0, int(timeline["global_seed"]))
    return json.dumps({"version": 1, "timeline": state}, separators=(",", ":"), allow_nan=False)


def deserialize_timeline(raw):
    """Decode ``TIMELINE_PROPERTY`` JSON back into a normalized timeline container, or ``None`` if invalid."""
    from .motion_combo_timeline import timeline_state
    if not isinstance(raw, str) or not raw or len(raw) > 16 * 1024 * 1024:
        return None
    try:
        payload = json.loads(raw)
        if not isinstance(payload, dict) or payload.get("version") != 1:
            return None
        tl = payload.get("timeline")
        if not isinstance(tl, dict):
            return None
        state = timeline_state(tl.get("items", ()), tl.get("transitions", {}))
        if isinstance(tl.get("global_seed"), int) and tl["global_seed"] >= 0:
            state["global_seed"] = int(tl["global_seed"])
        return state
    except (ValueError, TypeError, KeyError, RecursionError):
        return None
