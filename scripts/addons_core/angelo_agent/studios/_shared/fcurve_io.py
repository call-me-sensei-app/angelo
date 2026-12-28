# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unified Blender 5.3 layered Action / ChannelBag F-Curve helpers (never touches removed Action.fcurves)."""

from __future__ import annotations


def ensure_channelbag(owner, *, action_name=None):
    """Return ``(action, slot, channelbag)`` for ``owner``, creating Action/layer/strip/slot as needed."""
    import bpy

    ad = owner.animation_data or owner.animation_data_create()
    action = ad.action
    if action is None:
        action = bpy.data.actions.new(name=action_name or f"{owner.name}_Action")
        ad.action = action
    if getattr(action, "library", None) is not None:
        raise ValueError(f"Action '{action.name}' is linked from a read-only library")
    slot = getattr(ad, "action_slot", None)
    if slot is None:
        id_type = getattr(owner, "id_type", "OBJECT")
        slot = action.slots.new(id_type=id_type, name=owner.name)
        ad.action_slot = slot
    layers = action.layers
    layer = getattr(layers, "active", None) or (layers[0] if len(layers) else layers.new("Layer"))
    strip = layer.strips[0] if len(layer.strips) else layer.strips.new(type="KEYFRAME")
    bag = strip.channelbag(slot, ensure=True)
    return action, slot, bag


def get_channelbag(owner):
    """Read-only lookup of ``(action, slot, channelbag)`` on ``owner`` across all layers without mutating scene data."""
    ad = getattr(owner, "animation_data", None)
    action = getattr(ad, "action", None) if ad is not None else None
    slot = getattr(ad, "action_slot", None) if ad is not None else None
    if action is None or slot is None:
        return None, None, None
    layers = getattr(action, "layers", None)
    if not layers:
        return action, slot, None
    ordered = []
    active = getattr(layers, "active", None)
    if active is not None:
        ordered.append(active)
    for lyr in layers:
        if lyr is not active:
            ordered.append(lyr)
    for layer in ordered:
        for strip in getattr(layer, "strips", ()):
            bag = strip.channelbag(slot)
            if bag is not None:
                return action, slot, bag
    return action, slot, None


def iter_fcurves(owner):
    """Yield every F-Curve bound to ``owner``'s active Action slot across all layers (empty if none)."""
    ad = getattr(owner, "animation_data", None)
    action = getattr(ad, "action", None) if ad is not None else None
    slot = getattr(ad, "action_slot", None) if ad is not None else None
    if action is None or slot is None:
        return ()
    out = []
    seen = set()
    for layer in getattr(action, "layers", ()):
        for strip in getattr(layer, "strips", ()):
            bag = strip.channelbag(slot)
            if bag is not None:
                for fc in bag.fcurves:
                    key = (fc.data_path, int(fc.array_index))
                    if key not in seen:
                        seen.add(key)
                        out.append(fc)
    return tuple(out)


def find_fcurve(owner, data_path, index=0):
    """Find an existing F-Curve on ``owner`` by ``(data_path, index)`` across all layers without mutating."""
    for fc in iter_fcurves(owner):
        if fc.data_path == data_path and int(fc.array_index) == int(index):
            return fc
    return None


def ensure_fcurve(owner, data_path, index=0, *, action_name=None):
    """Find or create an F-Curve for ``(data_path, index)`` in ``owner``'s Blender 5.3 channelbag."""
    _act, _slot, bag = ensure_channelbag(owner, action_name=action_name)
    fc = bag.fcurves.find(data_path, index=int(index)) if hasattr(bag.fcurves, "find") else None
    if fc is None:
        for cand in bag.fcurves:
            if cand.data_path == data_path and int(cand.array_index) == int(index):
                fc = cand
                break
    if fc is None:
        fc = bag.fcurves.new(data_path=data_path, index=int(index))
    return fc


def write_fcurve_samples(
    owner,
    data_path,
    index,
    frame_values,
    *,
    interpolation="LINEAR",
    clear_existing=True,
    preserve_outside_range=False,
    action_name=None,
):
    """Write ``[(frame, value), ...]`` into ``owner``'s Blender 5.3 channelbag F-Curve cleanly.

    When ``clear_existing=False``, existing keyframes are preserved (matching frames are replaced in-place,
    new frames are appended safely, and keyframes are kept strictly sorted by frame).
    When ``preserve_outside_range=True``, only existing keyframes inside ``[min_frame, max_frame]`` are replaced.
    """
    fc = ensure_fcurve(owner, data_path, index=index, action_name=action_name)
    pts = [(float(fr), float(val)) for fr, val in frame_values]
    if not pts:
        if clear_existing and len(fc.keyframe_points):
            fc.keyframe_points.clear()
            fc.update()
        return fc
    pts.sort(key=lambda item: item[0])

    if clear_existing and not preserve_outside_range:
        if len(fc.keyframe_points):
            fc.keyframe_points.clear()
        fc.keyframe_points.add(len(pts))
        for kp, (fr, val) in zip(fc.keyframe_points, pts):
            kp.co = (fr, val)
            kp.interpolation = interpolation
        fc.update()
        return fc

    # Preserve existing keys (either all keys outside [f_lo, f_hi], or all non-colliding keys)
    f_lo, f_hi = pts[0][0], pts[-1][0]
    new_frames = {round(fr, 4) for fr, _ in pts}
    kept = []
    for kp in fc.keyframe_points:
        kf = float(kp.co[0])
        if preserve_outside_range and (f_lo - 1e-4 <= kf <= f_hi + 1e-4):
            continue
        if not preserve_outside_range and round(kf, 4) in new_frames:
            continue
        kept.append((kf, float(kp.co[1]), str(getattr(kp, "interpolation", interpolation))))
    merged = [(kf, kv, ki) for kf, kv, ki in kept] + [(fr, val, interpolation) for fr, val in pts]
    merged.sort(key=lambda item: item[0])
    if len(fc.keyframe_points):
        fc.keyframe_points.clear()
    fc.keyframe_points.add(len(merged))
    for kp, (fr, val, interp) in zip(fc.keyframe_points, merged):
        kp.co = (fr, val)
        kp.interpolation = interp
    fc.update()
    return fc


def remove_fcurve(owner, data_path, index=None):
    """Remove matching F-Curve(s) from ``owner`` across all Action layers; returns removed count."""
    ad = getattr(owner, "animation_data", None)
    action = getattr(ad, "action", None) if ad is not None else None
    slot = getattr(ad, "action_slot", None) if ad is not None else None
    if action is None or slot is None:
        return 0
    removed = 0
    for layer in getattr(action, "layers", ()):
        for strip in getattr(layer, "strips", ()):
            bag = strip.channelbag(slot)
            if bag is None:
                continue
            for fc in list(bag.fcurves):
                if fc.data_path == data_path and (index is None or int(fc.array_index) == int(index)):
                    bag.fcurves.remove(fc)
                    removed += 1
    return removed


def has_drivers_on_path(owner, data_path):
    """Return True if ``owner`` has any driver targeting ``data_path``."""
    ad = getattr(owner, "animation_data", None)
    if ad is None:
        return False
    for drv in getattr(ad, "drivers", ()):
        if getattr(drv, "data_path", "") == data_path:
            return True
    return False
