# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared transactional OFFSET Action Layer writer for Multi-Pivot and Soft Leg Anti-Pop.

Writes full-strength deltas into an owned top-most Blender 5.3 ``OFFSET`` Action Layer without
hiting ``anim_layers.write_keys``'s 8,000-key interactive cap, while obeying every native
anchoring rule (``action_layers.cc:891``), ownership tracking, active-layer restoration, and
rollback safety.
"""

import json
import math

from . import anim_channels, anim_layer_rules, anim_layers, anim_offset_math as om
from .refusal_codes import RefusalError


def read_owned_layers(action):
    """Return dict ``{layer_name: owner_tag}`` recorded on ``action``."""
    if action is None or om.OWNER_PROP not in action:
        return {}
    try:
        raw = json.loads(str(action[om.OWNER_PROP]))
        if isinstance(raw, dict):
            return {str(k): str(v) for k, v in raw.items()}
    except Exception:
        pass
    return {}


def write_owned_layers(action, mapping):
    if action is None:
        return
    clean = {str(k): str(v) for k, v in (mapping or {}).items() if k and v}
    if clean:
        action[om.OWNER_PROP] = json.dumps(clean, separators=(",", ":"))
    elif om.OWNER_PROP in action:
        del action[om.OWNER_PROP]


def find_layer_by_name(action, layer_name):
    if action is None or not layer_name:
        return None
    for layer in action.layers:
        if layer.name == layer_name:
            return layer
    return None


def is_owned_layer(action, layer_name, owner_tag):
    return read_owned_layers(action).get(str(layer_name)) == str(owner_tag)


def action_bounds_excluding_layers(obj, exclude_names=()):
    """Compute ``(first_frame, last_frame)`` across all playing Action layers excluding ``exclude_names``."""
    anim = getattr(obj, "animation_data", None)
    action = getattr(anim, "action", None) if anim is not None else None
    slot = getattr(anim, "action_slot", None) if anim is not None else None
    if action is None or slot is None:
        return None, None
    excluded = {str(n) for n in (exclude_names or ()) if n}
    soloed = anim_channels.solo_set(action.layers)
    lo = hi = None
    for layer in action.layers:
        if layer.name in excluded:
            continue
        if not anim_channels.layer_plays(layer, soloed):
            continue
        bag = anim_channels.layer_bag(layer, slot)
        if bag is None:
            continue
        for curve in bag.fcurves:
            if not len(curve.keyframe_points):
                continue
            x0 = float(curve.keyframe_points[0].co.x)
            x1 = float(curve.keyframe_points[-1].co.x)
            lo = x0 if lo is None else min(lo, x0)
            hi = x1 if hi is None else max(hi, x1)
    return lo, hi


def _snapshot_curve(curve):
    saved = [
        (
            float(kp.co.x), float(kp.co.y),
            (float(kp.handle_left.x), float(kp.handle_left.y)),
            (float(kp.handle_right.x), float(kp.handle_right.y)),
            kp.handle_left_type, kp.handle_right_type, kp.interpolation,
            kp.type, kp.easing, float(kp.back), float(kp.amplitude), float(kp.period),
        )
        for kp in curve.keyframe_points
    ]
    return {"extrapolation": curve.extrapolation, "keys": saved}


def _restore_curve(curve, snap):
    pts = curve.keyframe_points
    pts.clear()
    curve.extrapolation = snap["extrapolation"]
    for fx, fy, hl, hr, hlt, hrt, interp, ktype, easing, back, amp, per in snap["keys"]:
        kp = pts.insert(fx, fy, options={"FAST"})
        kp.interpolation = interp
        kp.type = ktype
        kp.easing = easing
        kp.back = back
        kp.amplitude = amp
        kp.period = per
        kp.handle_left_type = hlt
        kp.handle_right_type = hrt
        kp.handle_left = hl
        kp.handle_right = hr
    curve.update()


def preflight_offset_layer(action, slot, target_obj, layer_name, owner_tag, wanted_paths):
    """Validate an Action before writing an owned top-most ``OFFSET`` layer; return list of warnings."""
    warnings = []
    if not str(layer_name or "").strip():
        raise RefusalError("layer_name is required for OFFSET_LAYER output", code="VALIDATION")
    if action is None:
        return warnings

    layers = list(action.layers)
    if anim_channels.solo_set(layers):
        raise RefusalError(
            "An Animation Layer is soloed on this Action; un-solo layers before writing an Offset Action Layer",
            code="VALIDATION",
        )

    existing = find_layer_by_name(action, layer_name)
    owned_map = read_owned_layers(action)
    if existing is not None:
        if owned_map.get(layer_name) != owner_tag:
            raise RefusalError(
                f"LAYER_OWNED_BY_OTHER: Action layer {layer_name!r} already exists and is not owned by {owner_tag!r}; "
                "pick a new layer_name or rename the existing layer",
                code="VALIDATION",
            )
        if existing.mix_mode != "OFFSET":
            raise RefusalError(
                f"Action layer {layer_name!r} has mix_mode={existing.mix_mode!r}; expected 'OFFSET'",
                code="VALIDATION",
            )
        target_idx = layers.index(existing)
    else:
        if len(layers) >= om.MAX_ACTION_LAYERS:
            raise RefusalError(
                f"TOO_MANY_LAYERS: Action already has {len(layers)} layers (limit {om.MAX_ACTION_LAYERS})",
                code="LIMIT_EXCEEDED",
            )
        target_idx = len(layers)

    wanted = set(wanted_paths or ())
    soloed = False
    for idx, lyr in enumerate(layers):
        if slot is None:
            continue
        bag = anim_channels.layer_bag(lyr, slot)
        if bag is None:
            continue
        if idx > target_idx and anim_channels.layer_plays(lyr, soloed):
            for curve in bag.fcurves:
                if curve.data_path in wanted and anim_channels.curve_plays(curve, target_obj):
                    raise RefusalError(
                        f"LAYER_NOT_TOP: Playing layer {lyr.name!r} above {layer_name!r} animates {curve.data_path!r}; "
                        "move the offset layer to the top or merge upper layers first",
                        code="VALIDATION",
                    )
        for curve in bag.fcurves:
            if curve.data_path not in wanted:
                continue
            if lyr is existing and curve.lock:
                raise RefusalError(
                    f"F-Curve {curve.data_path[:80]}[{curve.array_index}] on layer {layer_name!r} is locked",
                    code="VALIDATION",
                )
            if curve.mute and lyr is not existing and anim_channels.layer_plays(lyr, soloed):
                raise RefusalError(
                    f"F-Curve {curve.data_path[:80]}[{curve.array_index}] on layer {lyr.name!r} is muted; unmute it first",
                    code="VALIDATION",
                )
            if len(curve.sampled_points):
                raise RefusalError(
                    f"F-Curve {curve.data_path[:80]}[{curve.array_index}] on layer {lyr.name!r} is baked to samples; "
                    "convert Samples to Keys first",
                    code="UNSUPPORTED",
                )
            if idx < target_idx and any(not m.mute and m.type == "CYCLES" for m in curve.modifiers):
                if "BASE_CYCLES_MODIFIER" not in warnings:
                    warnings.append("BASE_CYCLES_MODIFIER")

    return warnings


def mute_owned_layer_for_sampling(action, layer_name, owner_tag):
    """Temporarily mute an existing owned layer during base sampling; returns restore token."""
    if action is None:
        return None
    lyr = find_layer_by_name(action, layer_name)
    if lyr is None or not is_owned_layer(action, layer_name, owner_tag):
        return None
    prev_active = action.layers.active
    token = (lyr.name, bool(lyr.mute), float(lyr.influence), prev_active.name if prev_active is not None else "")
    lyr.mute = True
    return token


def restore_layer_state(action, token):
    if action is None or token is None:
        return
    lyr_ref, was_mute, prev_infl, prev_active_ref = token
    lyr = find_layer_by_name(action, lyr_ref) if isinstance(lyr_ref, str) else lyr_ref
    if lyr is not None:
        try:
            lyr.mute = was_mute
            lyr.influence = prev_infl
        except Exception:
            pass
    prev_active = find_layer_by_name(action, prev_active_ref) if isinstance(prev_active_ref, str) else prev_active_ref
    if prev_active is not None and prev_active in list(action.layers):
        try:
            action.layers.active = prev_active
        except Exception:
            pass


def existing_layer_island_bounds(action, slot, layer_name, wanted_paths, f0, f1):
    """Expand ``[f0, f1]`` to include any existing non-identity island on ``layer_name`` overlapping ``[f0, f1]``."""
    lyr = find_layer_by_name(action, layer_name)
    if lyr is None or slot is None:
        return f0, f1
    bag = anim_channels.layer_bag(lyr, slot)
    if bag is None:
        return f0, f1
    wanted = set(wanted_paths or ())
    lo, hi = float(f0), float(f1)
    for curve in bag.fcurves:
        if curve.data_path not in wanted or not len(curve.keyframe_points):
            continue
        ident = om.offset_identity_for_path(curve.data_path, curve.array_index)
        pts = [(float(kp.co.x), float(kp.co.y)) for kp in curve.keyframe_points]
        # Partition into contiguous non-identity islands (active non-zero bounds only; do not expand onto outer zero guards).
        islands = []
        cur_start = None
        cur_end = None
        for fx, fy in pts:
            is_nz = abs(fy - ident) > 1e-6
            if is_nz:
                if cur_start is None:
                    cur_start = fx
                cur_end = fx
            elif cur_start is not None:
                islands.append((cur_start, cur_end))
                cur_start = None
                cur_end = None
        if cur_start is not None:
            islands.append((cur_start, cur_end))
        for i0, i1 in islands:
            if i1 >= lo - 1e-4 and i0 <= hi + 1e-4:
                lo = min(lo, i0)
                hi = max(hi, i1)
    return int(math.floor(lo)), int(math.ceil(hi))


def plan_and_write_anchors(obj, action, slot, layer, sites, anchor_frame, *, journal=None):
    """Plan and insert base-layer anchors matching ``anim_layers.write_keys`` (layer MUST be playing at infl=1)."""
    expanded_sites = anim_layers._anchor_sites(obj, list(dict.fromkeys(sites)))
    found = {site: layer.keying_anchor(slot=slot, data_path=site[0], index=site[1]) for site in expanded_sites}

    # Check partial quaternion animation below (same rule as anim_layers.write_keys:191-212).
    for path in {p for p, _i in expanded_sites}:
        prop, size = anim_layer_rules.property_of(obj, path)
        if size == 4 and getattr(prop, "subtype", "") == "QUATERNION":
            below = [i for i in range(4) if (path, i) in found and found[(path, i)] is None]
            anchored = [found[(path, i)] for i in range(4) if (path, i) in found]
            if below and any(a is not None for a in anchored):
                lname = next(a.name for a in anchored if a is not None)
                raise RefusalError(
                    f"ANCHOR_UNREACHABLE: {path} is animated in part below {layer.name}; "
                    f"key all 4 quaternion components on {lname} first",
                    code="VALIDATION",
                )

    planned = []
    for path, index in expanded_sites:
        anchor_layer = found[(path, index)]
        if anchor_layer is None:
            continue
        base_bag = anim_layers.channelbag(action, anchor_layer, slot, ensure=False)
        if base_bag is not None:
            existing_c = base_bag.fcurves.find(path, index=index)
            if existing_c is not None and existing_c.lock:
                raise RefusalError(
                    f"Base F-Curve {path[:80]}[{index}] is locked and requires an anchor key",
                    code="VALIDATION",
                )
        try:
            val = anchor_layer.anchor_value(id=obj, slot=slot, data_path=path, index=index, frame=float(anchor_frame))
        except RuntimeError:
            raise RefusalError(
                f"ANCHOR_UNREACHABLE: {path}[{index}] cannot be anchored on {anchor_layer.name}",
                code="VALIDATION",
            ) from None
        planned.append((anchor_layer, path, index, float(val)))

    added = 0
    for anchor_layer, path, index, val in planned:
        base_bag = anim_layers.channelbag(action, anchor_layer, slot, ensure=True)
        curve = base_bag.fcurves.find(path, index=index)
        if curve is None:
            curve = base_bag.fcurves.new(path, index=index, group_name=anim_layers._group_for(path))
            if journal is not None:
                journal.append(("remove_curve", base_bag, curve))
        elif journal is not None:
            af = float(anchor_frame)
            had_at_af = any(abs(float(kp.co.x) - af) <= 1e-4 for kp in curve.keyframe_points)
            if had_at_af:
                journal.append(("restore_curve", curve, _snapshot_curve(curve)))
            else:
                def _rm_anchor(c=curve, x=af):
                    kps_r = c.keyframe_points
                    for i in range(len(kps_r) - 1, -1, -1):
                        if abs(float(kps_r[i].co.x) - x) <= 1e-4:
                            kps_r.remove(kps_r[i], fast=True)
                    c.update()
                journal.append(("callable", _rm_anchor))
        curve.keyframe_points.insert(float(anchor_frame), val, options={"FAST"})
        curve.update()
        added += 1
    return added


def _clear_window_indices(pts, c0, c1, ident):
    """Compute indices to clear in ``[c0, c1]`` without stripping guards needed by exterior islands."""
    xs = [float(kp.co.x) for kp in pts]
    ys = [float(kp.co.y) for kp in pts]
    has_ext_before = any(x < c0 - 1.0 - 1e-4 for x in xs)
    has_ext_after = any(x > c1 + 1.0 + 1e-4 for x in xs)
    rm = []
    for i, (fx, fy) in enumerate(zip(xs, ys)):
        if c0 - 1e-4 <= fx <= c1 + 1e-4:
            rm.append(i)
        elif abs(fy - ident) <= 1e-6:
            if not has_ext_before and abs(fx - (c0 - 1.0)) <= 1e-4:
                rm.append(i)
            elif not has_ext_after and abs(fx - (c1 + 1.0)) <= 1e-4:
                rm.append(i)
    return rm, has_ext_before, has_ext_after


def _clear_curve_window_safe(bag, curve, c0, c1, ident, journal):
    """Clear ``[c0, c1]`` on ``curve``; preserve zero boundary keys if exterior keys exist, else delete empty curve."""
    pts = curve.keyframe_points
    rm, has_ext_before, has_ext_after = _clear_window_indices(pts, c0, c1, ident)
    if not rm:
        return False
    will_empty = (len(rm) >= len(pts)) and not has_ext_before and not has_ext_after
    if journal is not None:
        snap = _snapshot_curve(curve)
        if will_empty:
            grp_nm = curve.group.name if curve.group is not None else ""
            journal.append(("recreate_curve", bag, curve.data_path, int(curve.array_index), grp_nm, snap))
        else:
            journal.append(("restore_curve", curve, snap))
    for idx in reversed(rm):
        pts.remove(pts[idx], fast=True)
    if will_empty or not len(curve.keyframe_points):
        bag.fcurves.remove(curve)
    else:
        # Keep/insert identity pins at cleared window edges so exterior islands don't bleed across [c0, c1].
        if has_ext_before:
            kp = pts.insert(c0, ident, options={"FAST"})
            kp.interpolation = "BEZIER"
            kp.handle_left_type = kp.handle_right_type = "AUTO_CLAMPED"
        if has_ext_after:
            kp = pts.insert(c1, ident, options={"FAST"})
            kp.interpolation = "BEZIER"
            kp.handle_left_type = kp.handle_right_type = "AUTO_CLAMPED"
        curve.update()
    return True


def clear_layer_window(action, slot, layer_name, owner_tag, wanted_paths, f0, f1, *, journal=None):
    """Remove keys within ``[f0, f1]`` (and unshared adjacent identity guards) on an owned offset layer."""
    lyr = find_layer_by_name(action, layer_name)
    if lyr is None or not is_owned_layer(action, layer_name, owner_tag) or slot is None:
        return False
    bag = anim_channels.layer_bag(lyr, slot)
    if bag is None:
        return False
    wanted = set(wanted_paths or ())
    c0, c1 = float(f0), float(f1)
    changed = False
    for curve in list(bag.fcurves):
        if curve.data_path not in wanted:
            continue
        ident = om.offset_identity_for_path(curve.data_path, curve.array_index)
        if _clear_curve_window_safe(bag, curve, c0, c1, ident, journal):
            changed = True
    return changed


def remove_owned_layer_if_empty(action, slot, layer_name, owner_tag, *, journal=None):
    """Delete owned offset layer when it holds zero keyframes across all channels."""
    lyr = find_layer_by_name(action, layer_name)
    if lyr is None or not is_owned_layer(action, layer_name, owner_tag):
        return False
    bag = anim_channels.layer_bag(lyr, slot) if slot is not None else None
    has_keys = bool(bag is not None and any(len(c.keyframe_points) for c in bag.fcurves))
    if has_keys or len(action.layers) <= 1:
        return False
    prev_active = action.layers.active
    prev_active_name = prev_active.name if prev_active is not None else ""
    prev_owned = read_owned_layers(action)
    old_mute, old_infl = bool(lyr.mute), float(lyr.influence)
    if journal is not None:
        def _rb_del(act=action, nm=layer_name, om_map=dict(prev_owned), m=old_mute, infl=old_infl, pa_nm=prev_active_name):
            if find_layer_by_name(act, nm) is None:
                nl = act.layers.new(nm)
                nl.mix_mode = "OFFSET"
                nl.mute = m
                nl.influence = infl
            write_owned_layers(act, om_map)
            pa = find_layer_by_name(act, pa_nm) if pa_nm else None
            if pa is not None:
                act.layers.active = pa
        journal.append(("callable", _rb_del))
    action.layers.remove(lyr)
    owned = read_owned_layers(action)
    owned.pop(layer_name, None)
    write_owned_layers(action, owned)
    pa = find_layer_by_name(action, prev_active_name) if prev_active_name else None
    if pa is not None:
        action.layers.active = pa
    return True


def write_offset_layer_channels(
    obj,
    action,
    slot,
    layer_name,
    owner_tag,
    channel_entries,
    *,
    anchor_frame,
    clear_range=None,
    clear_paths=None,
    guard_frames=None,
    interpolation="BEZIER",
    journal=None,
):
    """Create/update owned top-most ``OFFSET`` Action Layer with full-strength delta channels.

    ``channel_entries`` is a list of ``(group_name, data_path, axis, [(frame, value), ...])``.
    Returns ``{"layer_name": str, "created_layer": bool, "base_anchors_added": int, "keys_written": int,
    "prev_state": (layer, was_mute, prev_infl, prev_active)}``.
    """
    prev_active = action.layers.active if len(action.layers) else None
    anim_layers.ensure_base(action)
    if prev_active is None and len(action.layers):
        prev_active = action.layers[0]
    prev_active_name = prev_active.name if prev_active is not None else ""

    existing = find_layer_by_name(action, layer_name)
    created_layer = False
    if existing is None:
        layer = action.layers.new(layer_name)
        layer.mix_mode = "OFFSET"
        layer.influence = 1.0
        layer.mute = False
        created_layer = True
        was_mute, prev_infl = False, 1.0
        owned = read_owned_layers(action)
        prev_owned = dict(owned)
        owned[layer.name] = owner_tag
        write_owned_layers(action, owned)
        if journal is not None:
            def _rb_layer(act=action, lyr_nm=layer.name, old_owned=prev_owned, pa_nm=prev_active_name):
                found_l = find_layer_by_name(act, lyr_nm)
                if found_l is not None:
                    act.layers.remove(found_l)
                write_owned_layers(act, old_owned)
                pa = find_layer_by_name(act, pa_nm) if pa_nm else None
                if pa is not None:
                    act.layers.active = pa
            journal.append(("callable", _rb_layer))
    else:
        layer = existing
        was_mute, prev_infl = bool(layer.mute), float(layer.influence)
        if journal is not None:
            def _rb_existing(act=action, lyr_nm=layer.name, m=was_mute, infl=prev_infl, pa_nm=prev_active_name):
                fl = find_layer_by_name(act, lyr_nm)
                if fl is not None:
                    fl.mute = m
                    fl.influence = infl
                pa = find_layer_by_name(act, pa_nm) if pa_nm else None
                if pa is not None:
                    act.layers.active = pa
            journal.append(("callable", _rb_existing))

    # Layer MUST be unmuted at influence 1.0 before keying_anchor (action_layers.cc:891).
    layer.mute = False
    layer.influence = 1.0

    sites = [(dp, ax) for _grp, dp, ax, _pts in channel_entries]
    base_anchors_added = plan_and_write_anchors(
        obj, action, slot, layer, sites, anchor_frame, journal=journal,
    )

    bag = anim_layers.channelbag(action, layer, slot, ensure=True)
    written_axes = {(dp, int(ax)) for _grp, dp, ax, pairs in channel_entries if pairs}
    if clear_range is not None and clear_paths:
        c0, c1 = float(clear_range[0]), float(clear_range[1])
        clr_set = set(clear_paths)
        for curve in list(bag.fcurves):
            if curve.data_path not in clr_set or (curve.data_path, int(curve.array_index)) in written_axes:
                continue
            ident_c = om.offset_identity_for_path(curve.data_path, curve.array_index)
            _clear_curve_window_safe(bag, curve, c0, c1, ident_c, journal)

    keys_written = 0
    for grp, dp, ax, pairs in channel_entries:
        if not pairs:
            continue
        ident = om.offset_identity_for_path(dp, ax)
        curve = bag.fcurves.find(dp, index=ax)
        # Sample guard_frames BEFORE clear_range removes interior keys.
        pre_guard_vals = {}
        pre_existing_xs = []
        if curve is not None:
            pre_existing_xs = [float(kp.co.x) for kp in curve.keyframe_points]
            if guard_frames:
                has_pre = bool(pre_existing_xs)
                for gf in guard_frames:
                    gf_f = float(gf)
                    pre_guard_vals[round(gf_f, 4)] = float(curve.evaluate(gf_f)) if has_pre else ident
        if curve is None:
            curve = bag.fcurves.new(dp, index=ax, group_name=grp or anim_layers._group_for(dp))
            curve.extrapolation = "CONSTANT"
            if journal is not None:
                journal.append(("remove_curve", bag, curve))
        else:
            if journal is not None:
                journal.append(("restore_curve", curve, _snapshot_curve(curve)))
            if clear_range is not None:
                c0, c1 = float(clear_range[0]), float(clear_range[1])
                pts = curve.keyframe_points
                rm, _eb, _ea = _clear_window_indices(pts, c0, c1, ident)
                for idx in reversed(rm):
                    pts.remove(pts[idx], fast=True)
                curve.update()

        existing_xs = [float(kp.co.x) for kp in curve.keyframe_points]
        merged = {}
        if guard_frames:
            for gf in guard_frames:
                gf_f = float(gf)
                if any(abs(ex - gf_f) <= 1e-4 for ex in existing_xs):
                    continue
                if clear_range is not None and float(clear_range[0]) - 1e-4 <= gf_f <= float(clear_range[1]) + 1e-4:
                    g_val = ident
                else:
                    g_val = pre_guard_vals.get(round(gf_f, 4), ident)
                merged[round(gf_f, 4)] = (gf_f, g_val)
        for fr, val in pairs:
            merged[round(float(fr), 4)] = (float(fr), float(val))
        ordered = [merged[k] for k in sorted(merged.keys())]

        # Insert outer identity guard keys per side if no keys exist outside and endpoint is non-identity.
        if ordered:
            pts_k = curve.keyframe_points
            has_before = any(float(kp.co.x) < ordered[0][0] - 1e-4 for kp in pts_k)
            has_after = any(float(kp.co.x) > ordered[-1][0] + 1e-4 for kp in pts_k)
            if not has_before and abs(ordered[0][1] - ident) > 1e-6:
                ordered.insert(0, (ordered[0][0] - 1.0, ident))
            if not has_after and abs(ordered[-1][1] - ident) > 1e-6:
                ordered.append((ordered[-1][0] + 1.0, ident))

        kps = curve.keyframe_points
        use_linear = str(interpolation or "BEZIER").upper() == "LINEAR"
        for fr, val in ordered:
            kp = kps.insert(fr, val, options={"FAST"})
            if use_linear:
                kp.interpolation = "LINEAR"
            else:
                kp.interpolation = "BEZIER"
                kp.handle_left_type = kp.handle_right_type = "AUTO_CLAMPED"
            keys_written += 1
        curve.update()

    # Restore previously active layer so future artist keys don't accidentally land in this offset layer.
    pa = find_layer_by_name(action, prev_active_name) if prev_active_name else None
    if pa is not None:
        action.layers.active = pa

    return {
        "layer": layer,
        "layer_name": layer.name,
        "created_layer": created_layer,
        "base_anchors_added": int(base_anchors_added),
        "keys_written": int(keys_written),
        "prev_state": (layer.name, was_mute, prev_infl, prev_active_name),
    }


def restore_after_verify(action, write_res, saved_mute_token=None):
    """Restore previous active layer after verification while keeping the written offset layer playing at 1.0."""
    if action is None:
        return
    prev_active_ref = None
    if saved_mute_token is not None:
        prev_active_ref = saved_mute_token[3]
    elif write_res is not None:
        prev_active_ref = write_res["prev_state"][3]
    pa = find_layer_by_name(action, prev_active_ref) if isinstance(prev_active_ref, str) else prev_active_ref
    if pa is not None and pa in list(action.layers):
        try:
            action.layers.active = pa
        except Exception:
            pass


def replay_journal(journal):
    """Replay mixed ``(remove_curve | restore_curve | recreate_curve | callable)`` rollback entries in reverse order."""
    for entry in reversed(journal or ()):
        try:
            kind = entry[0]
            if kind == "remove_curve":
                entry[1].fcurves.remove(entry[2])
            elif kind == "restore_curve":
                _restore_curve(entry[1], entry[2])
            elif kind == "recreate_curve":
                bag_r, dp_r, ax_r, grp_r, snap_r = entry[1], entry[2], entry[3], entry[4], entry[5]
                c_r = bag_r.fcurves.find(dp_r, index=ax_r) or bag_r.fcurves.new(dp_r, index=ax_r, group_name=grp_r or "")
                _restore_curve(c_r, snap_r)
            elif kind == "callable":
                entry[1]()
        except Exception:
            pass
