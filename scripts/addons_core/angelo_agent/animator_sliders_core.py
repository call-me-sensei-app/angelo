# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender 5.3 Animation Sliders F-curve engine (snapshot/restore, selection scope, apply).

Pure Python over Blender RNA F-Curves (no ``bpy`` import at load time so host unit tests
can exercise complete metadata rollback, batch selection scoping, curved bake, and stagger
rank progression directly).
"""

import re
from typing import NamedTuple

from . import animator_sliders_math as smath

_BONE_DP_RE = re.compile(r'^pose\.bones\["([^"]+)"\]\.(.*)$')
_KEY_DP_RE = re.compile(r'^key_blocks\["([^"]+)"\]\.value$')

_META_ATTRS = (
    ("type", "key_type"),
    ("easing", "easing"),
    ("back", "back"),
    ("amplitude", "amplitude"),
    ("period", "period"),
    ("select_left_handle", "select_left_handle"),
    ("select_right_handle", "select_right_handle"),
)


class _KeySnap(NamedTuple):
    x: float
    y: float
    hlx: float
    hly: float
    hrx: float
    hry: float
    handle_left_type: str
    handle_right_type: str
    interpolation: str
    key_type: str
    easing: str
    back: float
    amplitude: float
    period: float
    select_control_point: bool
    select_left_handle: bool
    select_right_handle: bool


def _active_slot_fcurves(datablock, layer_name=""):
    """Yield F-Curves strictly for ``datablock``'s active Blender 5.3 Action Layer & Slot."""
    ad = getattr(datablock, "animation_data", None)
    if ad is None or ad.action is None:
        return []
    action = ad.action
    layers = getattr(action, "layers", None)
    if layers is not None and len(layers) > 0:
        target = next((ly for ly in layers if ly.name == layer_name), None) if layer_name else None
        if target is None:
            target = getattr(layers, "active", None) or layers[-1]
        slot = getattr(ad, "action_slot", None)
        slot_handle = getattr(ad, "action_slot_handle", None)
        if slot_handle is None and slot is not None:
            slot_handle = getattr(slot, "handle", None)
        out = []
        for strip in getattr(target, "strips", ()):
            bags = list(getattr(strip, "channelbags", ()))
            if slot is not None or slot_handle is not None:
                bags = [
                    cb for cb in bags
                    if (slot is not None and getattr(cb, "slot", None) == slot)
                    or (slot_handle is not None and getattr(cb, "slot_handle", None) == slot_handle)
                ]
            elif len(bags) > 1:
                # Never guess across multi-slot shared actions when no slot is bound.
                bags = []
            for cb in bags:
                out.extend(list(getattr(cb, "fcurves", ())))
        return out
    return list(action.fcurves) if hasattr(action, "fcurves") else []


def _collect_target_entries(
    scene, target_obj, *, bone_names=None, include_shape_keys=True, layer_name="", only_selected_bones=True,
):
    """Collect ordered ``(rank, entity_key, datablock, fcurve)`` tuples for slider processing."""
    if target_obj is None:
        return []
    entries = []
    if target_obj.type == "ARMATURE":
        want_bones = None
        if bone_names:
            want_bones = [b for b in bone_names if b in target_obj.pose.bones]
        elif only_selected_bones:
            sel = [pb.name for pb in target_obj.pose.bones if getattr(pb, "select", False)]
            if not sel:
                sel = [b.name for b in target_obj.data.bones if getattr(b, "select", False)]
            if sel:
                want_bones = sel
        if want_bones is None:
            want_bones = [b.name for b in target_obj.data.bones]
        parent_map = {b.name: (b.parent.name if b.parent is not None else None) for b in target_obj.data.bones}
        ordered_bones = smath.order_bone_chain_for_stagger(want_bones, parent_map)
        order_idx = {bn: idx for idx, bn in enumerate(ordered_bones)}
        wanted_set = set(ordered_bones)

        for fc in _active_slot_fcurves(target_obj, layer_name=layer_name):
            if fc.mute or fc.lock:
                continue
            m = _BONE_DP_RE.match(fc.data_path or "")
            if m:
                bn = m.group(1)
                if bn in wanted_set:
                    entries.append((order_idx[bn], bn, target_obj, fc))
            elif not bone_names and not only_selected_bones:
                entries.append((len(ordered_bones), target_obj.name, target_obj, fc))
        entries.sort(key=lambda item: (item[0], item[1], item[3].data_path, item[3].array_index))
    else:
        for fc in _active_slot_fcurves(target_obj, layer_name=layer_name):
            if not (fc.mute or fc.lock):
                entries.append((0, target_obj.name, target_obj, fc))

    if include_shape_keys and target_obj.type == "MESH" and getattr(target_obj.data, "shape_keys", None) is not None:
        sk = target_obj.data.shape_keys
        base_rank = max((e[0] for e in entries), default=-1) + 1
        sk_names, sk_fcs = [], []
        for fc in _active_slot_fcurves(sk, layer_name=layer_name):
            if fc.mute or fc.lock:
                continue
            m = _KEY_DP_RE.match(fc.data_path or "")
            kname = m.group(1) if m else fc.data_path
            if kname not in sk_names:
                sk_names.append(kname)
            sk_fcs.append((kname, fc))
        idx_map = {kn: base_rank + i for i, kn in enumerate(sk_names)}
        for kname, fc in sk_fcs:
            entries.append((idx_map[kname], f"shape:{kname}", sk, fc))
    return entries


def _determine_batch_selection_scope(
    entries, *, frame_start=None, frame_end=None, current_frame=None, use_selected_keys=True,
):
    """Decide keyframe selection scope ONCE across all targeted curves."""
    if frame_start is not None and frame_end is not None:
        return "FRAME_RANGE"
    if use_selected_keys:
        for _rank, _ekey, _db, fc in entries:
            if any(kp.select_control_point for kp in fc.keyframe_points):
                return "SELECTED_KEYS"
    if current_frame is not None:
        cf = float(current_frame)
        for _rank, _ekey, _db, fc in entries:
            if any(abs(float(kp.co.x) - cf) <= 0.5 for kp in fc.keyframe_points):
                return "CURRENT_FRAME"
    return "ALL_KEYS"


def _resolve_selected_key_indices(
    fcurve, frame_start=None, frame_end=None, current_frame=None, use_selected_keys=True, *, scope=None,
):
    """Determine sorted keyframe indices to modify on ``fcurve`` honoring batch ``scope``."""
    kps = list(fcurve.keyframe_points)
    if not kps:
        return []
    if scope is None:
        scope = _determine_batch_selection_scope(
            [(0, "", None, fcurve)],
            frame_start=frame_start, frame_end=frame_end,
            current_frame=current_frame, use_selected_keys=use_selected_keys,
        )
    if scope == "FRAME_RANGE":
        fs, fe = float(min(frame_start, frame_end)), float(max(frame_start, frame_end))
        return [i for i, kp in enumerate(kps) if fs - 1e-4 <= float(kp.co.x) <= fe + 1e-4]
    if scope == "SELECTED_KEYS":
        return [i for i, kp in enumerate(kps) if kp.select_control_point]
    if scope == "CURRENT_FRAME":
        cf = float(current_frame)
        return [i for i, kp in enumerate(kps) if abs(float(kp.co.x) - cf) <= 0.5]
    return list(range(len(kps)))


def _capture_key_snap(kp):
    return _KeySnap(
        float(kp.co.x), float(kp.co.y),
        float(kp.handle_left.x), float(kp.handle_left.y),
        float(kp.handle_right.x), float(kp.handle_right.y),
        str(kp.handle_left_type), str(kp.handle_right_type),
        str(kp.interpolation),
        str(getattr(kp, "type", "KEYFRAME")),
        str(getattr(kp, "easing", "AUTO")),
        float(getattr(kp, "back", 0.0)),
        float(getattr(kp, "amplitude", 0.0)),
        float(getattr(kp, "period", 0.0)),
        bool(kp.select_control_point),
        bool(getattr(kp, "select_left_handle", False)),
        bool(getattr(kp, "select_right_handle", False)),
    )


def _apply_key_snap(kp, ks, *, set_co=True):
    kp.handle_left_type = "FREE"
    kp.handle_right_type = "FREE"
    if set_co:
        kp.co.x, kp.co.y = ks.x, ks.y
    kp.handle_left.x, kp.handle_left.y = ks.hlx, ks.hly
    kp.handle_right.x, kp.handle_right.y = ks.hrx, ks.hry
    kp.handle_left_type = ks.handle_left_type
    kp.handle_right_type = ks.handle_right_type
    kp.interpolation = ks.interpolation
    for rna_attr, snap_attr in _META_ATTRS:
        if hasattr(kp, rna_attr):
            setattr(kp, rna_attr, getattr(ks, snap_attr))
    kp.select_control_point = ks.select_control_point


def _snapshot_fcurves(entries):
    """Capture complete keyframe + handle + RNA metadata state for rollback on modal cancel."""
    return [(fc, [_capture_key_snap(kp) for kp in fc.keyframe_points]) for _r, _e, _db, fc in entries]


def _restore_fcurves(snapshots):
    """Restore exact keyframe & metadata state captured by ``_snapshot_fcurves``.

    Mutates ``keyframe_points`` in place when the key count is unchanged so live modal
    scrubbing stays fast and lossless; deletes & rebuilds only when a structural mode
    like ``SIMPLIFY_BAKE`` changed the key count.
    """
    for fc, pts in snapshots:
        kps = fc.keyframe_points
        if len(kps) == len(pts):
            for kp, ks in zip(kps, pts):
                _apply_key_snap(kp, ks, set_co=True)
        else:
            while len(kps) > 0:
                kps.remove(kps[-1], fast=True)
            for ks in pts:
                kp = kps.insert(ks.x, ks.y, options={"FAST"})
                _apply_key_snap(kp, ks, set_co=False)
        fc.update()


def _apply_tangent_ease(fcurve, sel_indices, factor):
    """Adjust Bezier handle horizontal tension/flatness for selected keys without altering key values."""
    kps = list(fcurve.keyframe_points)
    n = len(kps)
    if n < 2:
        return 0
    changed = 0
    for i in sel_indices:
        kp = kps[i]
        fx, fy = float(kp.co.x), float(kp.co.y)
        kp.handle_left_type = "FREE"
        kp.handle_right_type = "FREE"
        for sign, nb_i, h_attr in ((-1.0, i - 1, "handle_left"), (1.0, i + 1, "handle_right")):
            if not (0 <= nb_i < n):
                continue
            nb = kps[nb_i]
            dx = max(1e-4, sign * (float(nb.co.x) - fx))
            h = getattr(kp, h_attr)
            cur_x, cur_y = float(h.x), float(h.y)
            if factor >= 0.0:
                t = min(1.0, factor)
                target_x = fx + sign * dx * min(0.65, 0.33 + 0.30 * factor)
                target_y = fy
            else:
                t = min(1.0, abs(factor))
                target_x = fx + sign * dx * 0.2
                target_y = fy + (float(nb.co.y) - fy) * 0.25
            h.x = cur_x + (target_x - cur_x) * t
            h.y = cur_y + (target_y - cur_y) * t
            changed += 1
    fcurve.update()
    return changed


def _apply_simplify_bake_to_fcurve(fc, orig_snaps, res):
    """Apply decimation or dense bake without clobbering surviving keys' interpolation or metadata."""
    kps = fc.keyframe_points
    if "kept_indices" in res:
        kept_set = set(res["kept_indices"])
        for idx in range(len(orig_snaps) - 1, -1, -1):
            if idx not in kept_set:
                kps.remove(kps[idx], fast=True)
        fc.update()
        return
    for fx, fy in res.get("added_frames") or ():
        prev_ks = orig_snaps[0]
        for ks in orig_snaps:
            if ks.x <= fx + 1e-4:
                prev_ks = ks
            else:
                break
        kp = kps.insert(fx, fy, options={"FAST"})
        kp.interpolation = prev_ks.interpolation
        if prev_ks.interpolation == "BEZIER":
            kp.handle_left_type = "AUTO_CLAMPED"
            kp.handle_right_type = "AUTO_CLAMPED"
        for rna_attr in ("easing", "back", "amplitude", "period"):
            if hasattr(kp, rna_attr):
                setattr(kp, rna_attr, getattr(prev_ks, rna_attr))
        kp.select_control_point = True
    fc.update()


def _post_normalize_quaternions(entries):
    """Ensure every modified 4-channel quaternion group remains unit-length and sign-continuous."""
    groups = {}
    for _rank, _ekey, db, fc in entries:
        dp = fc.data_path or ""
        if dp.endswith("rotation_quaternion") and 0 <= int(fc.array_index) <= 3:
            groups.setdefault((id(db), dp), {})[int(fc.array_index)] = fc
    for ch_map in groups.values():
        if len(ch_map) != 4:
            continue
        fcs = [ch_map[i] for i in range(4)]
        counts = {len(fc.keyframe_points) for fc in fcs}
        if len(counts) != 1 or next(iter(counts)) == 0:
            continue
        n = len(fcs[0].keyframe_points)
        quats = []
        same_frames = True
        for k in range(n):
            f0 = float(fcs[0].keyframe_points[k].co.x)
            if any(abs(float(fcs[c].keyframe_points[k].co.x) - f0) > 1e-3 for c in range(1, 4)):
                same_frames = False
                break
            quats.append(tuple(float(fcs[c].keyframe_points[k].co.y) for c in range(4)))
        if not same_frames:
            continue
        fixed = smath.normalize_quaternion_sequence(quats)
        for k in range(n):
            for c in range(4):
                kp = fcs[c].keyframe_points[k]
                dy = fixed[k][c] - float(kp.co.y)
                if abs(dy) > 1e-9:
                    kp.co.y = fixed[k][c]
                    kp.handle_left.y += dy
                    kp.handle_right.y += dy
        for fc in fcs:
            fc.update()


def apply_anim_slider(
    scene, target_obj, mode="TWEEN", factor=0.0, *,
    bone_names=None, frame_start=None, frame_end=None, include_shape_keys=True,
    layer_name="", overshoot=True, only_selected_bones=True, use_selected_keys=True,
    frequency=0.25, amplitude=None, seed=0, max_time_shift=12.0, step_frames=1, view_layer=None,
):
    """Apply an Animbot/Animo-grade keyframe slider to ``target_obj`` (Armature, Object, or Mesh Shape Keys)."""
    if target_obj is None:
        raise ValueError("Animation slider requires a target object")
    if target_obj.library is not None or getattr(target_obj, "override_library", None) is not None:
        raise ValueError(f"Object {target_obj.name!r} comes from a linked or overridden library")
    mode_u = str(mode or "TWEEN").upper()
    if mode_u not in smath.SLIDER_MODES:
        raise ValueError(f"Unsupported slider mode: {mode!r}")

    entries = _collect_target_entries(
        scene, target_obj, bone_names=bone_names, include_shape_keys=include_shape_keys,
        layer_name=layer_name, only_selected_bones=only_selected_bones,
    )
    if not entries:
        return {"target": target_obj.name, "mode": mode_u, "factor": float(factor), "curves_modified": 0, "keys_modified": 0, "entities": []}

    unique_entities = []
    for _rank, ekey, _db, _fc in entries:
        if ekey not in unique_entities:
            unique_entities.append(ekey)
    entity_rank = {ek: idx for idx, ek in enumerate(unique_entities)}

    cur_f = float(scene.frame_current) if scene is not None else None
    batch_scope = _determine_batch_selection_scope(
        entries, frame_start=frame_start, frame_end=frame_end, current_frame=cur_f, use_selected_keys=use_selected_keys,
    )
    lim = 2.0 if overshoot else 1.0
    clamped_fac = max(-lim, min(lim, float(factor)))

    curves_mod = 0
    keys_mod = 0
    touched_entities = []

    for _rank, ekey, _db, fc in entries:
        kps = list(fc.keyframe_points)
        if not kps:
            continue
        sel = _resolve_selected_key_indices(
            fc, frame_start=frame_start, frame_end=frame_end,
            current_frame=cur_f, use_selected_keys=use_selected_keys, scope=batch_scope,
        )
        if not sel:
            continue

        if mode_u == "EASE_TANGENTS":
            ch = _apply_tangent_ease(fc, sel, clamped_fac)
            if ch > 0:
                curves_mod += 1
                keys_mod += len(sel)
                if ekey not in touched_entities:
                    touched_entities.append(ekey)
            continue

        pts = [(float(kp.co.x), float(kp.co.y)) for kp in kps]
        dval = smath.default_channel_value(fc.data_path, fc.array_index)
        stagger_shift = float(entity_rank[ekey]) * clamped_fac * float(max_time_shift) if mode_u == "TIME_OFFSET_STAGGER" else None
        eval_fn = getattr(fc, "evaluate", None) if mode_u == "SIMPLIFY_BAKE" else None
        res = smath.apply_slider_to_keyframes(
            pts, sel, mode_u, float(factor),
            default_value=dval, overshoot=overshoot, frequency=frequency, amplitude=amplitude,
            seed=int(seed) + entity_rank[ekey] * 17 + int(fc.array_index),
            max_time_shift=max_time_shift, step_frames=step_frames,
            stagger_shift=stagger_shift, eval_fn=eval_fn,
        )
        new_pts = res["keyframes"]
        if res["changed"] <= 0 and len(new_pts) == len(pts):
            continue

        if mode_u == "SIMPLIFY_BAKE" and len(new_pts) != len(pts):
            _apply_simplify_bake_to_fcurve(fc, [_capture_key_snap(kp) for kp in kps], res)
        else:
            for idx in sel:
                kp = fc.keyframe_points[idx]
                dy = float(new_pts[idx][1]) - float(kp.co.y)
                if abs(dy) > 1e-9:
                    kp.co.y = float(new_pts[idx][1])
                    kp.handle_left.y += dy
                    kp.handle_right.y += dy
            fc.update()

        curves_mod += 1
        keys_mod += int(res["changed"])
        if ekey not in touched_entities:
            touched_entities.append(ekey)

    _post_normalize_quaternions(entries)
    if view_layer is not None:
        view_layer.update()
    elif scene is not None and getattr(scene, "view_layers", None):
        scene.view_layers[0].update()

    return {
        "target": target_obj.name, "mode": mode_u, "factor": float(factor),
        "curves_modified": curves_mod, "keys_modified": keys_mod, "entities": touched_entities,
    }
