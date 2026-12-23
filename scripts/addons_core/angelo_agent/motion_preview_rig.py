# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Zero-rig SOMA Preview Mannequin for rapid prompt auditioning and transactional transfer to character rigs.

Allows artists and agents to audition prompts and seeds immediately (even without a rig selected),
then transfer the winning take safely onto any local humanoid rig (FK, Angelo IK, or Rigify control rigs)
via ``motion_plant.retarget_planted`` with isolated workspace planting and rollback safety.

Tracks IDs strictly by ``session_uid``.
"""

import math
from mathutils import Vector

import bpy

from .motion_worker.kimodo_ggml_math import SOMA30_JOINTS, SOMA30_PARENTS, SOMA30_REST

PREVIEW_TAG = "angelo_motion_preview_mannequin"
DEFAULT_NAME = "Angelo SOMA Preview"

# Explicit anatomical tail vectors for bones whose first child is not along the limb axis.
_EXPLICIT_TAIL_DELTA = {
    "Hips": (0.0, 0.0, 0.10),
    "Chest": (0.0, 0.0, 0.20),
    "Head": (0.0, 0.0, 0.16),
    "LeftHand": (0.14, 0.0, 0.0),
    "RightHand": (-0.14, 0.0, 0.0),
    "LeftToeBase": (0.0, -0.07, 0.0),
    "RightToeBase": (0.0, -0.07, 0.0),
}
_DETAIL_BONES = frozenset({
    "Jaw", "LeftEye", "RightEye",
    "LeftHandThumbEnd", "LeftHandMiddleEnd",
    "RightHandThumbEnd", "RightHandMiddleEnd",
})
_BBONE_WIDTH = {
    "Hips": 0.11, "Spine1": 0.10, "Spine2": 0.10, "Chest": 0.12, "Head": 0.085,
    "Neck1": 0.045, "Neck2": 0.045,
    "LeftArm": 0.042, "RightArm": 0.042, "LeftForeArm": 0.036, "RightForeArm": 0.036,
    "LeftLeg": 0.055, "RightLeg": 0.055, "LeftShin": 0.044, "RightShin": 0.044,
    "LeftFoot": 0.045, "RightFoot": 0.045, "LeftHand": 0.038, "RightHand": 0.038,
}


def is_preview_mannequin(obj):
    """True when ``obj`` is an armature tagged as an Angelo SOMA Preview Mannequin."""
    return obj is not None and getattr(obj, "type", "") == "ARMATURE" and bool(obj.get(PREVIEW_TAG))


def _model_to_blender(pt):
    """Convert Kimodo Y-up / +Z-forward coordinates to Blender Z-up / -Y-forward."""
    return Vector((float(pt[0]), -float(pt[2]), float(pt[1])))


def find_preview_mannequin(scene, *, candidates=None):
    """Return an existing SOMA Preview Mannequin in ``candidates`` or ``scene``, or None."""
    pool = candidates if candidates is not None else (scene.objects if scene is not None else ())
    for obj in pool:
        if is_preview_mannequin(obj):
            return obj
    return None


def local_humanoid_rigs(scene, *, exclude_preview=True):
    """List local, non-overridden humanoid armature objects in ``scene`` suitable for Apply to Character."""
    if scene is None:
        return []
    from .motion_target import _humanoid
    rigs = []
    for obj in scene.objects:
        if obj.type != "ARMATURE":
            continue
        if obj.library is not None or obj.override_library is not None:
            continue
        if obj.data is None or obj.data.library is not None or obj.data.override_library is not None:
            continue
        if exclude_preview and is_preview_mannequin(obj):
            continue
        if _humanoid(obj):
            rigs.append(obj)
    return rigs


def _populate_soma_bones(arm_obj, arm_data, *, stage_context=None):
    """Build canonical SOMA30 bones via ``action_edit_context._edit_override`` (staged) or ``rig_edit.edit_bones`` (live)."""
    from . import action_edit_context, rig_edit
    min_z = min(_model_to_blender(p).z for p in SOMA30_REST)
    heads = [_model_to_blender(p) - Vector((0.0, 0.0, min_z)) for p in SOMA30_REST]
    children = {i: [] for i in range(len(SOMA30_JOINTS))}
    for j, p in enumerate(SOMA30_PARENTS):
        if p >= 0:
            children[p].append(j)

    ctx = action_edit_context._edit_override(stage_context, arm_obj) if stage_context is not None else rig_edit.edit_bones(arm_obj)
    with ctx:
        ebones = arm_data.edit_bones
        created = []
        for idx, bname in enumerate(SOMA30_JOINTS):
            eb = ebones.new(bname)
            eb.head = heads[idx]
            if bname in _EXPLICIT_TAIL_DELTA:
                tail = eb.head + Vector(_EXPLICIT_TAIL_DELTA[bname])
            elif children[idx]:
                tail = heads[children[idx][0]]
                if (tail - eb.head).length < 1e-4:
                    tail = eb.head + Vector((0.0, 0.0, 0.07))
            else:
                p_idx = SOMA30_PARENTS[idx]
                direction = (heads[idx] - heads[p_idx]) if p_idx >= 0 else Vector((0.0, 0.0, 1.0))
                direction = direction.normalized() * 0.04 if direction.length >= 1e-4 else Vector((0.0, 0.0, 0.04))
                tail = eb.head + direction
            eb.tail = tail
            w = _BBONE_WIDTH.get(bname, 0.018 if bname in _DETAIL_BONES else 0.032)
            eb.bbone_x = w
            eb.bbone_z = w
            created.append(eb)
        for idx, p_idx in enumerate(SOMA30_PARENTS):
            if p_idx >= 0:
                created[idx].parent = created[p_idx]
    for bname in _DETAIL_BONES:
        bone = arm_data.bones.get(bname)
        if bone is not None:
            try:
                bone.hide = True
            except (AttributeError, RuntimeError):
                pass


def build_mannequin_in_collection(collection, *, name=DEFAULT_NAME, stage_context=None, alias=None):
    """Create a canonical 30-bone SOMA Preview Mannequin in a live collection or ``StagedActionContext``."""
    arm_data = bpy.data.armatures.new(name)
    arm_data.display_type = "BBONE"
    arm_obj = bpy.data.objects.new(name, arm_data)
    arm_obj[PREVIEW_TAG] = True
    arm_obj.show_in_front = True
    if stage_context is not None:
        from .program_names import name_created
        stage_context.track_id(arm_data)
        stage_context.track_id(arm_obj)
        alias_raw = alias.lstrip("$") if isinstance(alias, str) and alias else None
        stage_context.add_object(arm_obj, alias_raw)
        name_created(stage_context, arm_obj, name, ("$" + alias_raw) if alias_raw else None, bpy.data.objects.get)
    else:
        collection.objects.link(arm_obj)
    _populate_soma_bones(arm_obj, arm_data, stage_context=stage_context)
    return arm_obj


def find_or_create_mannequin(scene, *, name=DEFAULT_NAME, reuse=True, select=True):
    """Find or create a lightweight canonical SOMA preview armature standing on Z=0."""
    if scene is None:
        scene = bpy.context.scene
    if reuse:
        existing = find_preview_mannequin(scene)
        if existing is not None:
            if select:
                _select_only(scene, existing)
            return existing, False
    arm_obj = build_mannequin_in_collection(scene.collection, name=name)
    if select:
        _select_only(scene, arm_obj)
    return arm_obj, True


def _select_only(scene, target):
    vl = getattr(bpy.context, "view_layer", None)
    if vl is None:
        return
    scene_uids = {int(o.session_uid) for o in scene.objects}
    for obj in vl.objects:
        if int(obj.session_uid) in scene_uids:
            obj.select_set(int(obj.session_uid) == int(target.session_uid))
    if int(target.session_uid) in scene_uids:
        vl.objects.active = target


def _snapshot_anim(target):
    ad = target.animation_data
    return {
        "had": ad is not None,
        "action": ad.action if ad is not None else None,
        "slot": ad.action_slot if ad is not None else None,
        "prev_fake": bool(ad.action.use_fake_user) if ad is not None and ad.action is not None else False,
    }


def _restore_anim(target, snap, created_action=None):
    from .motion_job_safety import set_fake
    if not snap["had"]:
        try:
            target.animation_data_clear()
        except (ReferenceError, RuntimeError):
            pass
    else:
        ad = target.animation_data_create()
        ad.action = snap["action"]
        if snap["slot"] is not None and ad.action is not None:
            try:
                ad.action_slot = snap["slot"]
            except (AttributeError, RuntimeError, TypeError):
                pass
    if snap["action"] is not None:
        set_fake(snap["action"], snap["prev_fake"])
    if created_action is not None and created_action != snap["action"]:
        try:
            if created_action.users == 0:
                bpy.data.actions.remove(created_action)
        except ReferenceError:
            pass


def apply_preview_action_to_rig(preview_rig, target_rig, scene=None, *, root_motion="KEEP", plant_feet=True):
    """Transfer an auditioned action from ``preview_rig`` onto ``target_rig`` safely with rollback and zero IK leaks."""
    from . import motion_job_safety, motion_plant, motion_workspace, rig_edit
    from .game_rig import role_map
    if preview_rig is None or getattr(preview_rig, "type", "") != "ARMATURE":
        raise ValueError("preview_rig must be an armature")
    if target_rig is None or getattr(target_rig, "type", "") != "ARMATURE":
        raise ValueError("target_rig must be an armature")
    if (target_rig.library is not None or target_rig.override_library is not None
            or target_rig.data is None or target_rig.data.library is not None
            or target_rig.data.override_library is not None):
        raise ValueError("cannot apply motion onto a linked or library-overridden rig")
    if getattr(target_rig.data, "pose_position", "POSE") == "REST":
        raise ValueError("character rig is in Rest Position; switch to Pose Position first")
    src_ad = preview_rig.animation_data
    src_action = src_ad.action if src_ad is not None else None
    if src_action is None:
        raise ValueError("preview mannequin has no active action to transfer")
    if scene is None:
        scene = bpy.context.scene
    if root_motion not in ("KEEP", "IN_PLACE", "ROOT"):
        raise ValueError("root_motion must be KEEP, IN_PLACE, or ROOT")

    try:
        roles = role_map(target_rig)[0]
    except rig_edit.RigError as err:
        raise ValueError(rig_edit.explain(err)) from err

    snap = _snapshot_anim(target_rig)
    frame_range = src_action.frame_range
    start_f = int(math.floor(frame_range[0]))
    end_f = max(start_f + 1, int(math.ceil(frame_range[1])))
    new_action = None
    work = motion_workspace.Workspace(scene)
    try:
        with work.override():
            src_copy = work.copy_reader_rig(preview_rig)
            dst_copy = work.copy_rig(target_rig)
            result = motion_plant.retarget_planted(src_copy, dst_copy, root_motion, bool(plant_feet))
            new_action = result.get("action") or (dst_copy.animation_data.action if dst_copy.animation_data else None)
            new_slot = dst_copy.animation_data.action_slot if dst_copy.animation_data else None
            if new_action is None:
                raise RuntimeError("retarget produced no action")
            work.release(new_action)
        ad = target_rig.animation_data_create()
        if snap["action"] is not None:
            motion_job_safety.set_fake(snap["action"], True)
        ad.action = new_action
        if new_slot is not None:
            try:
                ad.action_slot = new_slot
                new_slot.name_display = target_rig.name
            except (AttributeError, RuntimeError, TypeError):
                pass
    except Exception as err:
        _restore_anim(target_rig, snap, created_action=new_action)
        if isinstance(err, rig_edit.RigError):
            raise ValueError(rig_edit.explain(err)) from err
        raise
    finally:
        work.close()

    bound_slot = target_rig.animation_data.action_slot if target_rig.animation_data else None
    prev_action = snap["action"]
    return {
        "ok": True,
        "source": preview_rig.name,
        "target": target_rig.name,
        "action": new_action.name,
        "action_uid": int(new_action.session_uid),
        "action_slot_handle": int(getattr(bound_slot, "handle", 0)) if bound_slot is not None else 0,
        "previous_action": prev_action.name if prev_action is not None else "",
        "previous_action_uid": int(prev_action.session_uid) if prev_action is not None else 0,
        "previous_action_slot_handle": int(getattr(snap["slot"], "handle", 0)) if snap["slot"] is not None else 0,
        "frame_start": start_f,
        "frame_end": end_f,
        "root_motion": root_motion,
        "plant_feet": bool(plant_feet),
        "roles_mapped": len(roles),
        "notes": list(result.get("notes") or ()) if isinstance(result, dict) else [],
    }
