# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pose Connector transition fingerprinting, channel ownership, ghost root math & NLA preservation."""

import copy
import json

GAP_CHANNELS_PROP = "angelo_gap_owned_channels"


# -- Gap fingerprinting & stale transition invalidation (pure Python) ----------------------------------------------

def gap_fingerprint(left_item, right_item):
    """Stable endpoint-identity and boundary-frame fingerprint for an inter-item gap."""
    return (
        str(left_item["id"]),
        str(right_item["id"]),
        int(left_item["end"]),
        int(right_item["start"]),
    )


def transition_fingerprint(trans):
    if not isinstance(trans, dict):
        return None
    sfp = trans.get("fingerprint")
    if isinstance(sfp, (list, tuple)) and len(sfp) == 4:
        try:
            return (str(sfp[0]), str(sfp[1]), int(sfp[2]), int(sfp[3]))
        except (TypeError, ValueError):
            return None
    if all(k in trans for k in ("left_id", "right_id", "start_frame", "end_frame")):
        try:
            return (str(trans["left_id"]), str(trans["right_id"]), int(trans["start_frame"]), int(trans["end_frame"]))
        except (TypeError, ValueError):
            return None
    return None


def transition_matches_gap(trans, left_item, right_item):
    """True iff ``trans`` matches ``left_item``/``right_item`` endpoint IDs and ``(left_end, right_start)``."""
    fp = transition_fingerprint(trans)
    return fp is not None and fp == gap_fingerprint(left_item, right_item)


def prune_stale_transitions(items, transitions):
    """Keep only filled transitions whose endpoint IDs and boundary frames still match a current gap."""
    if not isinstance(transitions, dict) or not transitions:
        return {}
    by_fp = {}
    for trans in transitions.values():
        fp = transition_fingerprint(trans)
        if fp is not None:
            by_fp[fp] = copy.deepcopy(trans)
    valid = {}
    for idx in range(len(items) - 1):
        left, right = items[idx], items[idx + 1]
        if int(right["start"]) - int(left["end"]) < 2:
            continue
        fp = gap_fingerprint(left, right)
        matched = by_fp.get(fp)
        if matched is not None:
            matched["gap_index"] = idx
            matched["fingerprint"] = list(fp)
            valid[idx] = matched
    return valid


def delete_timeline_item(items, index, *, transitions=None):
    """Delete timeline item ``index`` and invalidate any adjacent transitions referencing it."""
    ordered = [copy.deepcopy(it) for it in items]
    if not 0 <= int(index) < len(ordered):
        raise ValueError("timeline item index out of range")
    ordered.pop(int(index))
    if transitions is None:
        return ordered
    return ordered, prune_stale_transitions(ordered, transitions)


# -- Ghost pose world transform (prevents 2x root double-offset) ---------------------------------------------------

def _vec3(pt):
    return (float(pt[0]), float(pt[1]), float(pt[2]))


def _matrix_rows(matrix):
    if matrix is None:
        return None
    try:
        rows = [tuple(float(x) for x in row) for row in matrix]
        if len(rows) >= 3 and all(len(r) >= 3 for r in rows[:3]):
            return rows
    except Exception:
        pass
    return None


def _matrix_translation(matrix):
    if matrix is None:
        return (0.0, 0.0, 0.0)
    tr = getattr(matrix, "translation", None)
    if tr is not None:
        try:
            return (float(tr[0]), float(tr[1]), float(tr[2]))
        except Exception:
            pass
    rows = _matrix_rows(matrix)
    if rows is not None and len(rows[0]) >= 4:
        return (rows[0][3], rows[1][3], rows[2][3])
    return (0.0, 0.0, 0.0)


def _transform_linear(point, matrix):
    """Rotate/scale ``point`` by the 3x3 linear part of ``matrix`` WITHOUT adding translation."""
    px, py, pz = _vec3(point)
    if matrix is None:
        return (px, py, pz)
    rows = _matrix_rows(matrix)
    if rows is not None:
        return (
            rows[0][0] * px + rows[0][1] * py + rows[0][2] * pz,
            rows[1][0] * px + rows[1][1] * py + rows[1][2] * pz,
            rows[2][0] * px + rows[2][1] * py + rows[2][2] * pz,
        )
    try:
        to_3x3 = getattr(matrix, "to_3x3", None)
        if callable(to_3x3):
            from mathutils import Vector
            out = to_3x3() @ Vector((px, py, pz))
            return (float(out.x), float(out.y), float(out.z))
    except Exception:
        pass
    return (px, py, pz)


def _transform_affine(point, matrix):
    lx, ly, lz = _transform_linear(point, matrix)
    tx, ty, tz = _matrix_translation(matrix)
    return (lx + tx, ly + ty, lz + tz)


def rig_parent_matrix(rig):
    """Return ``rig.parent.matrix_world @ rig.matrix_parent_inverse`` if parented, else ``None``."""
    parent = getattr(rig, "parent", None) if rig is not None else None
    if parent is None:
        return None
    try:
        return parent.matrix_world @ rig.matrix_parent_inverse
    except Exception:
        return None


def pose_world_root_and_lines(snap, rig_matrix=None, parent_matrix=None):
    """Compute 1x world root and world ghost bone segments from a captured ``Snapshot`` (zero double-offset)."""
    raw_loc = snap.channels.get("location", ("", (0.0, 0.0, 0.0), False))[1]
    if parent_matrix is not None:
        local_root = tuple(0.0 if c is None else float(c) for c in raw_loc[:3])
        world_root = _transform_affine(local_root, parent_matrix)
    else:
        rig_t = _matrix_translation(rig_matrix)
        world_root = tuple(rig_t[i] if raw_loc[i] is None else float(raw_loc[i]) for i in range(3))
    wx, wy, wz = world_root
    world_lines = []
    for a, b in (snap.lines or ()):
        la = _transform_linear(a, rig_matrix)
        lb = _transform_linear(b, rig_matrix)
        world_lines.append(((la[0] + wx, la[1] + wy, la[2] + wz), (lb[0] + wx, lb[1] + wy, lb[2] + wz)))
    return world_root, tuple(world_lines)


# -- Generated-channel ownership tracking on actions ---------------------------------------------------------------

def load_gap_owned_channels(action):
    """Read persisted per-gap owned ``(data_path, array_index)`` channel metadata from ``action``."""
    if action is None:
        return {}
    raw = action.get(GAP_CHANNELS_PROP) if hasattr(action, "get") else None
    if not isinstance(raw, str) or not raw:
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except (ValueError, TypeError):
        return {}


def _channels_to_set(raw_channels):
    out = set()
    for item in raw_channels or ():
        if isinstance(item, (list, tuple)) and len(item) == 2:
            try:
                out.add((str(item[0]), int(item[1])))
            except (TypeError, ValueError):
                continue
    return out


def _channels_from_frames(frames):
    out = set()
    if not isinstance(frames, dict):
        return out
    for ch_map in frames.values():
        if not isinstance(ch_map, dict):
            continue
        for path, vals in ch_map.items():
            if isinstance(vals, (list, tuple)):
                for axis, val in enumerate(vals):
                    if val is not None:
                        out.add((str(path), int(axis)))
    return out


def _gap_store_key(trans, first, last):
    lid = str((trans or {}).get("left_id") or "")
    rid = str((trans or {}).get("right_id") or "")
    return f"{lid}->{rid}:{int(first)}:{int(last)}" if (lid or rid) else f"{int(first)}:{int(last)}"


def record_gap_owned_channels(action, trans, channels, *, remove_window=None):
    """Record the exact generated ``(data_path, array_index)`` channels owned by ``trans`` on ``action``."""
    sorted_ch = sorted({(str(p), int(a)) for p, a in channels})
    ch_list = [[p, a] for p, a in sorted_ch]
    if isinstance(trans, dict):
        trans["owned_channels"] = ch_list
    if action is None:
        return sorted_ch
    store = load_gap_owned_channels(action)
    if remove_window is not None:
        r_lo, r_hi = int(remove_window[0]), int(remove_window[1])
        for k in [k for k, v in store.items()
                  if isinstance(v, dict) and int(v.get("start_frame", -1)) == r_lo and int(v.get("end_frame", -1)) == r_hi]:
            store.pop(k, None)
    first, last = int(trans["start_frame"]), int(trans["end_frame"])
    store[_gap_store_key(trans, first, last)] = {
        "start_frame": first,
        "end_frame": last,
        "left_id": str(trans.get("left_id", "")),
        "right_id": str(trans.get("right_id", "")),
        "channels": ch_list,
    }
    action[GAP_CHANNELS_PROP] = json.dumps(store, separators=(",", ":"))
    return sorted_ch


def resolve_gap_owned_channels(action, old_trans=None, window=None):
    """Resolve the exact owned ``(data_path, array_index)`` channel set for a gap revision/clear."""
    owned = set()
    if isinstance(old_trans, dict):
        owned.update(_channels_to_set(old_trans.get("owned_channels")))
        if not owned:
            owned.update(_channels_from_frames(old_trans.get("frames")))
    if window is None and isinstance(old_trans, dict) and "start_frame" in old_trans and "end_frame" in old_trans:
        window = (int(old_trans["start_frame"]), int(old_trans["end_frame"]))
    if window is not None and action is not None:
        w_lo, w_hi = int(window[0]), int(window[1])
        store = load_gap_owned_channels(action)
        for rec in store.values():
            if not isinstance(rec, dict):
                continue
            if int(rec.get("start_frame", -9999999)) == w_lo and int(rec.get("end_frame", -9999999)) == w_hi:
                owned.update(_channels_to_set(rec.get("channels")))
    return owned


def normalize_clear_windows(action, clear_windows):
    """Normalize clear window specs to ``(win_lo, win_hi, owned_channels_set)`` (never clears unrelated curves)."""
    out = []
    for entry in clear_windows or ():
        if not isinstance(entry, (list, tuple)) or len(entry) < 2:
            continue
        w_lo, w_hi = int(entry[0]), int(entry[1])
        if len(entry) >= 3 and entry[2] is not None:
            owned = _channels_to_set(entry[2])
        else:
            owned = resolve_gap_owned_channels(action, window=(w_lo, w_hi))
        if owned:
            out.append((w_lo, w_hi, owned))
    return out


# -- Cardless NLA strip preservation -------------------------------------------------------------------------------

def items_from_rig_nla(rig, existing_items=(), *, track_name=None):
    """Merge existing NLA strips on ``rig`` into timeline items so cardless drops never wipe existing strips."""
    from .motion_combo_timeline import NLA_TRACK_NAME, clip_slot
    t_target = str(track_name or NLA_TRACK_NAME)
    items = list(existing_items or ())
    ad = getattr(rig, "animation_data", None) if rig is not None else None
    tracks = getattr(ad, "nla_tracks", None) if ad is not None else None
    if not tracks:
        return items
    known = {
        (str(it.get("nla_track") or t_target), str(it.get("cached_action") or it.get("action_name") or ""),
         int(it["start"]), int(it["end"]))
        for it in items if it.get("kind") in ("clip", "prompt")
    }
    known_starts = {(k[0], k[1], k[2]) for k in known if k[1]}
    known_track_starts = {(str(it.get("nla_track") or t_target), int(it["start"])) for it in items if it.get("kind") in ("clip", "prompt")}
    owned_prompt_acts = {
        (str(it.get("nla_track") or t_target), str(it.get("cached_action") or it.get("action_name") or ""))
        for it in items if it.get("kind") == "prompt" and (it.get("cached_action") or it.get("action_name"))
    }
    for trk in tracks:
        tname = str(getattr(trk, "name", "") or "")
        if tname != t_target:
            continue
        for s_idx, strip in enumerate(getattr(trk, "strips", ())):
            act = getattr(strip, "action", None)
            if act is None or not getattr(act, "name", ""):
                continue
            aname = str(act.name)
            if aname.startswith("__angelo_"):
                continue
            f_start = int(round(float(getattr(strip, "frame_start", 1))))
            f_end = int(round(float(getattr(strip, "frame_end", f_start + 1))))
            dur = max(1, f_end - f_start + 1)
            key = (tname, aname, f_start, f_start + dur - 1)
            if (key in known or (tname, aname, f_start) in known_starts
                    or (tname, aname) in owned_prompt_acts or (tname, f_start) in known_track_starts):
                continue
            known.add(key)
            known_starts.add((tname, aname, f_start))
            known_track_starts.add((tname, f_start))
            src_s = getattr(strip, "action_frame_start", None)
            src_e = getattr(strip, "action_frame_end", None)
            items.append(clip_slot(
                str(act.name),
                f_start,
                dur,
                clip_id=f"nla:{tname}:{getattr(strip, 'name', s_idx)}:{f_start}",
                name=str(getattr(strip, "name", act.name) or act.name),
                nla_track=tname,
                source_frame_start=int(round(float(src_s))) if src_s is not None else None,
                source_frame_end=int(round(float(src_e))) if src_e is not None else None,
            ))
    items.sort(key=lambda it: (int(it["start"]), int(it["end"])))
    return items


def load_or_init_timeline_from_rig(rig, *, track_name=None):
    """Load saved Pose Connector timeline from ``rig`` and merge any existing NLA strips on ``track_name``."""
    from .motion_combo_timeline import NLA_TRACK_NAME, TIMELINE_PROPERTY, deserialize_timeline
    t_target = str(track_name or NLA_TRACK_NAME)
    saved = deserialize_timeline(rig.get(TIMELINE_PROPERTY)) if (rig is not None and hasattr(rig, "get")) else None
    base_items = list(saved["items"]) if isinstance(saved, dict) else []
    base_trans = dict(saved["transitions"]) if isinstance(saved, dict) else {}
    merged_items = items_from_rig_nla(rig, base_items, track_name=t_target)
    out = {
        "items": merged_items,
        "transitions": prune_stale_transitions(merged_items, base_trans),
    }
    if isinstance(saved, dict) and isinstance(saved.get("global_seed"), int):
        out["global_seed"] = int(saved["global_seed"])
    return out


def sync_nla_clips_on_rig(rig, items, *, track_name=None):
    """Synchronize ``rig``'s Pose Connector NLA track strips with ``items`` frame ranges."""
    import bpy
    from .motion_combo_timeline import NLA_TRACK_NAME, build_nla_sync_plan
    t_default = str(track_name or NLA_TRACK_NAME)
    plan = build_nla_sync_plan(items, track_name=t_default)
    ad = rig.animation_data_create()
    tracks = ad.nla_tracks
    by_track = {}
    for entry in plan:
        by_track.setdefault(entry["track_name"], []).append(entry)
    target_names = set(by_track) | {t_default}
    synced = []
    for tname in sorted(target_names):
        track = tracks.get(tname) if hasattr(tracks, "get") else next((t for t in tracks if t.name == tname), None)
        entries = by_track.get(tname, [])
        if not entries:
            if track is not None:
                for strip in list(track.strips):
                    if getattr(strip, "action", None) is not None:
                        track.strips.remove(strip)
            continue
        if track is None:
            track = tracks.new()
            track.name = tname
        # Rebuild managed action strips in sorted frame order so non-overlapping ranges never collide.
        for strip in list(track.strips):
            if getattr(strip, "action", None) is not None:
                track.strips.remove(strip)
        for entry in sorted(entries, key=lambda e: int(e["frame_start"])):
            action = bpy.data.actions.get(entry["action_name"])
            if action is None:
                continue
            strip = track.strips.new(entry["strip_name"], int(entry["frame_start"]), action)
            slot_h = int(entry.get("action_slot_handle") or 0)
            if slot_h and hasattr(strip, "action_slot_handle"):
                try:
                    strip.action_slot_handle = slot_h
                except (AttributeError, RuntimeError, TypeError, ValueError):
                    pass
            src_s, src_e = entry.get("source_frame_start"), entry.get("source_frame_end")
            if src_s is not None and src_e is not None and float(src_e) > float(src_s):
                strip.action_frame_start = float(src_s)
                strip.action_frame_end = float(src_e)
            strip.scale = float(entry.get("scale", 1.0))
            strip.frame_start = float(entry["frame_start"])
            # Set frame_end AFTER scale so scale=1.0 never re-expands trimmed shared-boundary strips.
            strip.frame_end = float(entry.get("nla_frame_end", max(int(entry["frame_start"]) + 1, int(entry["frame_end"]))))
            synced.append({
                "track": track.name,
                "strip": strip.name,
                "action": action.name,
                "frame_start": int(entry["frame_start"]),
                "frame_end": int(entry["frame_end"]),
                "sample_count": int(entry["sample_count"]),
                "strip_duration": int(entry["strip_duration"]),
            })
    rig.update_tag(refresh={'OBJECT'})
    return synced


def build_effective_timeline_items(card):
    """Build ordered clip & key-pose items for ``card`` with 1x world roots and skeletons."""
    from .motion_combo_timeline import pose_slot
    if card.timeline_items:
        return list(card.timeline_items)
    times = card._timing()
    items = []
    rig = card.rig_object()
    mw = getattr(rig, "matrix_world", None) if rig is not None else None
    pmw = rig_parent_matrix(rig)
    for idx, ((meta, snap, _thumb), (arrival, release)) in enumerate(zip(card.entries, times)):
        world_root, world_lines = pose_world_root_and_lines(snap, rig_matrix=mw, parent_matrix=pmw)
        items.append(pose_slot(
            arrival, hold=max(0, release - arrival), pose_id=f"pose:{idx}:{arrival}",
            ease=meta.get("ease", "FLOW"), pose={k: v[1] for k, v in snap.channels.items()},
            skeleton=world_lines, root=world_root,
        ))
    return items
