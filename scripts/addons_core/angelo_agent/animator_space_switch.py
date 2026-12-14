# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Zero-pop Space Switcher and Action Layer per-bone/collection masking for Blender 5.3."""

import math
import re

try:
    import bpy
    from mathutils import Matrix
except ImportError:
    bpy = None
    Matrix = None

from .action_object import _fcurves
from .animator_pack_spec import SPACE_CONSTRAINT_TITLE, filter_bones_by_mask

_BONE_PATH_RE = re.compile(r'^pose\.bones\["([^"]+)"\]')


def _check_not_linked_armature(armature):
    for blk in (armature, getattr(armature, "data", None)):
        if blk is not None and (blk.library is not None or getattr(blk, "override_library", None) is not None):
            raise ValueError(f"Armature {armature.name!r} comes from a linked or overridden library")


def _armature_slot_channelbags(armature):
    """Yield ONLY channelbags belonging to ``armature``'s assigned Action slot (never sibling rigs)."""
    ad = armature.animation_data
    if ad is None or ad.action is None:
        return
    action = ad.action
    layers = getattr(action, "layers", None)
    if not layers:
        return
    slot = getattr(ad, "action_slot", None)
    slot_handle = getattr(ad, "action_slot_handle", None)
    if slot_handle is None and slot is not None:
        slot_handle = getattr(slot, "handle", None)
    for ly in layers:
        for st in getattr(ly, "strips", ()):
            bags = list(getattr(st, "channelbags", ()))
            if slot is None and slot_handle is None:
                # Action has no slot bound on this armature: only touch a single unshared bag if unique.
                if len(bags) == 1:
                    yield bags[0]
                continue
            for cb in bags:
                cb_slot = getattr(cb, "slot", None)
                cb_handle = getattr(cb, "slot_handle", None)
                if cb_handle is None and cb_slot is not None:
                    cb_handle = getattr(cb_slot, "handle", None)
                if (slot is not None and cb_slot == slot) or (
                    slot_handle is not None and cb_handle == slot_handle
                ):
                    yield cb


def _armature_slot_fcurves(armature):
    """Yield F-Curves belonging strictly to ``armature``'s own Action slot."""
    ad = armature.animation_data
    if ad is None or ad.action is None:
        return
    if getattr(ad.action, "layers", None):
        for cb in _armature_slot_channelbags(armature):
            yield from cb.fcurves
    elif hasattr(ad.action, "fcurves"):
        yield from ad.action.fcurves


def _keyframe_space_influence(armature, pbone, con, frame_start, frame_end):
    """Keyframe CHILD_OF influence to 1.0 across [frame_start, frame_end] and 0.0 outside."""
    fs, fe = int(frame_start), int(frame_end)
    for f, val in ((fs - 1, 0.0), (fs, 1.0), (fe, 1.0), (fe + 1, 0.0)):
        con.influence = val
        con.keyframe_insert(data_path="influence", frame=f)
    con.influence = 1.0
    ad = armature.animation_data
    if ad is not None and ad.action is not None:
        esc_b = pbone.name.replace('"', '\\"')
        esc_c = con.name.replace('"', '\\"')
        target_dp = f'pose.bones["{esc_b}"].constraints["{esc_c}"].influence'
        for fc in _armature_slot_fcurves(armature):
            if fc.data_path == target_dp:
                for kp in fc.keyframe_points:
                    if int(round(kp.co.x)) in (fs - 1, fs, fe, fe + 1):
                        kp.interpolation = "CONSTANT"


def _clear_space_influence_fcurves(armature, pbone):
    ad = armature.animation_data
    if ad is None or ad.action is None:
        return
    esc_b = pbone.name.replace('"', '\\"')
    esc_c = SPACE_CONSTRAINT_TITLE.replace('"', '\\"')
    target_dp = f'pose.bones["{esc_b}"].constraints["{esc_c}"].influence'
    if getattr(ad.action, "layers", None):
        for cb in _armature_slot_channelbags(armature):
            for fc in list(cb.fcurves):
                if fc.data_path == target_dp:
                    cb.fcurves.remove(fc)
    elif hasattr(ad.action, "fcurves"):
        for fc in list(ad.action.fcurves):
            if fc.data_path == target_dp:
                ad.action.fcurves.remove(fc)


def _ensure_action_and_slot(armature):
    if armature.animation_data is None:
        armature.animation_data_create()
    ad = armature.animation_data
    created = None
    if ad.action is None:
        created = bpy.data.actions.new(f"{armature.name}_Action")
        ad.action = created
    if hasattr(ad, "action_slot") and ad.action is not None and ad.action_slot is None:
        slots = getattr(ad.action, "slots", None)
        if slots is not None:
            for sl in slots:
                if getattr(sl, "target_id_type", "OBJECT") == "OBJECT":
                    ad.action_slot = sl
                    break
            if ad.action_slot is None:
                ad.action_slot = slots.new(id_type="OBJECT", name=armature.name)
    return ad.action, created


def _find_root_bone_name(armature):
    for bone in armature.data.bones:
        if bone.parent is None:
            return bone.name
    return armature.data.bones[0].name if armature.data.bones else ""


def list_action_layers(armature):
    """Return tuple of layer names on ``armature``'s active Blender 5.3 layered Action."""
    ad = getattr(armature, "animation_data", None) if armature is not None else None
    action = getattr(ad, "action", None) if ad is not None else None
    layers = getattr(action, "layers", None) if action is not None else None
    if not layers:
        return ()
    return tuple(ly.name for ly in layers)


def list_bone_collections(armature):
    """Return tuple of Blender 5.3 ``BoneCollection`` names on ``armature.data``."""
    data = getattr(armature, "data", None) if armature is not None else None
    bcols = getattr(data, "collections", None) if data is not None else None
    if not bcols:
        return ()
    return tuple(col.name for col in bcols)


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
    admitted = set(filter_bones_by_mask(
        all_bones, preset=preset,
        explicit_bones=list(explicit_bones) if explicit_bones else None,
        collection_bones=col_bones,
    ))
    ad = armature.animation_data
    if ad is None or ad.action is None:
        return {
            "preset": preset,
            "target_layer": layer_name or "",
            "collection_name": collection_name or "",
            "admitted_bones": sorted(admitted),
            "unmuted_fcurves": 0,
            "muted_fcurves": 0,
        }

    resolved_layer, fcs = _target_layer_fcurves(
        ad.action, layer_name=layer_name or "", slot=getattr(ad, "action_slot", None),
    )
    unmuted = 0
    muted = 0
    for fc in fcs:
        m = _BONE_PATH_RE.match(fc.data_path or "")
        if not m:
            continue
        bname = m.group(1)
        if bname in admitted:
            fc.mute = False
            unmuted += 1
        else:
            fc.mute = True
            muted += 1
    return {
        "preset": preset,
        "target_layer": resolved_layer,
        "collection_name": collection_name or "",
        "admitted_bones": sorted(admitted),
        "unmuted_fcurves": unmuted,
        "muted_fcurves": muted,
    }


def _configure_space_constraint(armature, pbone, space_type, parent_bone=None, target_obj=None):
    con = pbone.constraints.get(SPACE_CONSTRAINT_TITLE)
    if space_type == "WORLD":
        if con is not None:
            pbone.constraints.remove(con)
        return None

    if con is None:
        con = pbone.constraints.new("CHILD_OF")
        con.name = SPACE_CONSTRAINT_TITLE
    con.influence = 1.0
    if space_type == "ROOT":
        root_name = parent_bone or _find_root_bone_name(armature)
        if root_name == pbone.name:
            raise ValueError("Cannot space-switch a bone to itself")
        con.target = armature
        con.subtarget = root_name
    elif space_type == "BONE":
        if not parent_bone or parent_bone not in armature.pose.bones:
            raise ValueError(f"Unknown parent bone for space switch: {parent_bone!r}")
        if parent_bone == pbone.name:
            raise ValueError("Cannot space-switch a bone to itself")
        con.target = armature
        con.subtarget = parent_bone
    elif space_type == "OBJECT":
        if target_obj is None:
            raise ValueError("OBJECT space switch requires a target object")
        con.target = target_obj
        con.subtarget = ""
    else:
        raise ValueError(f"Unsupported space_type: {space_type!r}")
    con.inverse_matrix = Matrix.Identity(4)
    return con


def zero_pop_space_switch(
    scene,
    armature,
    bone_name,
    space_type="WORLD",
    parent_bone=None,
    target_obj=None,
    frame_start=1,
    frame_end=24,
    frame_step=1,
    key_location=True,
    key_rotation=True,
    mask_preset="ALL",
    view_layer=None,
):
    """Switch a pose bone's parent/constraint space across frames with < 0.1 mm world-space pop."""
    if armature is None or armature.type != "ARMATURE":
        raise ValueError("Zero-pop space switch requires an ARMATURE object")
    _check_not_linked_armature(armature)
    pbone = armature.pose.bones.get(bone_name)
    if pbone is None:
        raise ValueError(f"Bone {bone_name!r} not found on armature {armature.name!r}")

    vl = view_layer or scene.view_layers[0]
    orig_frame = int(scene.frame_current)
    frames = list(range(int(frame_start), int(frame_end) + 1, max(1, int(frame_step))))
    if int(frame_end) not in frames:
        frames.append(int(frame_end))

    # 1. Sample exact pre-switch world-space pose matrices across all frames
    saved_world = {}
    try:
        for f in frames:
            scene.frame_set(f)
            vl.update()
            saved_world[f] = (armature.matrix_world @ pbone.matrix).copy()

        # 2. Ensure Action/slot, switch constraint space, and keyframe influence bounds so outside frames stay untouched
        _action, created_action = _ensure_action_and_slot(armature)
        con = _configure_space_constraint(armature, pbone, space_type, parent_bone=parent_bone, target_obj=target_obj)
        if con is not None:
            _keyframe_space_influence(armature, pbone, con, frame_start, frame_end)
        else:
            _clear_space_influence_fcurves(armature, pbone)
        vl.update()

        rot_path = "rotation_quaternion" if pbone.rotation_mode == "QUATERNION" else (
            "rotation_axis_angle" if pbone.rotation_mode == "AXIS_ANGLE" else "rotation_euler"
        )

        # 3. Write compensated local pose transforms & insert keyframes on every sampled frame.
        # Because M_world(B) = A @ B (where A captures armature, parent bones, rest matrix, and CHILD_OF),
        # solving A = M_now_world @ M_basis.inverted() gives exact B_new = M_basis @ M_now_world.inverted() @ M_want.
        for f in frames:
            scene.frame_set(f)
            vl.update()
            m_now_world = (armature.matrix_world @ pbone.matrix).copy()
            m_basis_now = pbone.matrix_basis.copy()
            pbone.matrix_basis = m_basis_now @ m_now_world.inverted() @ saved_world[f]
            vl.update()
            if key_location:
                pbone.keyframe_insert(data_path="location", frame=f)
            if key_rotation:
                pbone.keyframe_insert(data_path=rot_path, frame=f)

        # 4. Measure true post-switch world-space trajectory pop empirically
        max_pop_m = 0.0
        max_rot_deg = 0.0
        for f in frames:
            scene.frame_set(f)
            vl.update()
            now_world = armature.matrix_world @ pbone.matrix
            pos_err = (now_world.translation - saved_world[f].translation).length
            q_now = now_world.to_quaternion().normalized()
            q_ref = saved_world[f].to_quaternion().normalized()
            dot = max(-1.0, min(1.0, abs(q_now.dot(q_ref))))
            rot_err = math.degrees(2.0 * math.acos(dot))
            if pos_err > max_pop_m:
                max_pop_m = pos_err
            if rot_err > max_rot_deg:
                max_rot_deg = rot_err

        mask_summary = None
        if mask_preset and mask_preset != "ALL":
            mask_summary = apply_layer_bone_mask(armature, preset=mask_preset)
    finally:
        scene.frame_set(orig_frame)
        vl.update()

    return {
        "armature": armature.name,
        "bone_name": bone_name,
        "space_type": space_type,
        "parent_bone": parent_bone,
        "frames_keyed": len(frames),
        "max_pop_mm": round(max_pop_m * 1000.0, 4),
        "max_rot_err_deg": round(max_rot_deg, 4),
        "created_action": created_action,
        "mask": mask_summary,
    }
