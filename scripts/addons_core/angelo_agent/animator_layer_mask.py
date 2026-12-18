# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Action Layer per-bone and BoneCollection masking helpers for Blender 5.3 armatures."""

import re

try:
    from .action_object import _fcurves
except ImportError:
    def _fcurves(action):
        return list(getattr(action, "fcurves", ())) if action is not None else []

from .animator_pack_spec import filter_bones_by_mask

_BONE_PATH_RE = re.compile(r'^pose\.bones\["([^"]+)"\]')


def _check_not_linked_armature(armature):
    for blk in (armature, getattr(armature, "data", None)):
        if blk is not None and (blk.library is not None or getattr(blk, "override_library", None) is not None):
            raise ValueError(f"Armature {armature.name!r} comes from a linked or overridden library")


def list_action_layers(armature):
    """Return tuple of layer names on ``armature``'s active Blender 5.3 layered Action."""
    ad = getattr(armature, "animation_data", None) if armature is not None else None
    action = getattr(ad, "action", None) if ad is not None else None
    layers = getattr(action, "layers", None) if action is not None else None
    return tuple(ly.name for ly in layers) if layers else ()


def list_bone_collections(armature):
    """Return tuple of Blender 5.3 ``BoneCollection`` names on ``armature.data``."""
    data = getattr(armature, "data", None) if armature is not None else None
    bcols = getattr(data, "collections", None) if data is not None else None
    return tuple(col.name for col in bcols) if bcols else ()


def _resolve_collection_bones(armature, collection_name):
    if not collection_name:
        return None
    bcols = getattr(armature.data, "collections", None)
    if bcols is None:
        raise ValueError(f"Armature {armature.name!r} has no bone collections")
    col = bcols.get(collection_name)
    if col is None:
        raise ValueError(f"Bone collection {collection_name!r} not found on armature {armature.name!r}")
    bones = getattr(col, "bones_recursive", None)
    return [b.name for b in (bones if bones is not None else col.bones)]


def _target_layer_fcurves(action, layer_name="", slot=None):
    """Select F-Curves from ONLY the requested layer (and active slot when present) of a Blender 5.3 Action."""
    layers = getattr(action, "layers", None)
    if layers is not None and len(layers) > 0:
        if layer_name:
            target = next((ly for ly in layers if ly.name == layer_name), None)
            if target is None:
                raise ValueError(f"Action layer {layer_name!r} not found on Action {action.name!r}")
        elif len(layers) > 1:
            active = getattr(layers, "active", None)
            target = active if (active is not None and active != layers[0]) else layers[-1]
        else:
            target = layers[0]
        slot_handle = getattr(slot, "handle", None) if slot is not None else None
        fcs = []
        for strip in target.strips:
            cbs = list(getattr(strip, "channelbags", ()))
            if slot_handle is not None and any(getattr(cb, "slot_handle", None) is not None for cb in cbs):
                cbs = [cb for cb in cbs if getattr(cb, "slot_handle", None) == slot_handle]
            for cb in cbs:
                fcs.extend(cb.fcurves)
        return target.name, fcs
    return "", list(_fcurves(action))


def apply_layer_bone_mask(armature, preset="UPPER_BODY", *, layer_name="", collection_name="", explicit_bones=()):
    """Non-destructively mask a single Blender 5.3 Action Layer's F-Curves by preset, collection, or explicit bones.

    When multiple Action layers exist and ``layer_name`` is omitted, targets the active or top non-base
    override layer so the Base Layer (``layers[0]``) is never silently muted.
    """
    if armature is None or armature.type != "ARMATURE":
        raise ValueError("Action Layer bone mask requires an ARMATURE object")
    _check_not_linked_armature(armature)
    all_bones = [b.name for b in armature.data.bones]
    col_bones = _resolve_collection_bones(armature, collection_name)
    from . import animator_trails_ghost as _tg
    bone_roles = _tg._picker_bone_roles(armature)
    admitted = set(filter_bones_by_mask(
        all_bones, preset=preset,
        explicit_bones=list(explicit_bones) if explicit_bones else None,
        collection_bones=col_bones,
        bone_roles=bone_roles,
    ))
    ad = armature.animation_data
    if ad is None or ad.action is None:
        return {
            "preset": preset, "target_layer": layer_name or "", "collection_name": collection_name or "",
            "admitted_bones": sorted(admitted), "unmuted_fcurves": 0, "muted_fcurves": 0,
        }

    resolved_layer, fcs = _target_layer_fcurves(
        ad.action, layer_name=layer_name or "", slot=getattr(ad, "action_slot", None),
    )
    unmuted = muted = 0
    for fc in fcs:
        m = _BONE_PATH_RE.match(fc.data_path or "")
        if not m:
            continue
        if m.group(1) in admitted:
            fc.mute = False
            unmuted += 1
        else:
            fc.mute = True
            muted += 1
    return {
        "preset": preset, "target_layer": resolved_layer, "collection_name": collection_name or "",
        "admitted_bones": sorted(admitted), "unmuted_fcurves": unmuted, "muted_fcurves": muted,
    }
