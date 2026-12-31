# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared Blender runtime helpers for 2.5D Layered Puppets & 2D-Look Camera Cheats."""

from __future__ import annotations

import json
import math

PUPPET_META_PROP = "angelo_puppet_25d_v1"
PUPPET_LAYER_PROP = "angelo_puppet_layer_v1"
VIEW_CHEAT_META_PROP = "angelo_2d_view_cheat_v1"
STRENGTH_PROP = "angelo_2d_cheat_strength"
FLATTEN_PROP = "angelo_2d_depth_flatten"
HEAD_BONE_CANDIDATES = (
    "Head", "head", "mixamorig:Head", "J_Bip_C_Head", "DEF-spine.006", "spine.006",
    "Bip01_Head", "head_01", "Head_01", "頭", "頭部",
)


def _update_vl(context):
    import bpy
    vl = getattr(context, "view_layer", None) or getattr(bpy.context, "view_layer", None)
    if vl is not None:
        vl.update()


def safe_json_prop(obj, prop_name: str) -> dict | None:
    raw = obj.get(prop_name) if obj is not None else None
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else None
        except Exception:
            return None
    return None


def resolve_puppet_root(scene, obj):
    """If ``obj`` is a child 2.5D puppet layer card, resolve its parent puppet armature automatically."""
    if obj is None:
        return None
    if PUPPET_META_PROP in obj or VIEW_CHEAT_META_PROP in obj:
        return obj
    if PUPPET_LAYER_PROP in obj and obj.parent is not None and PUPPET_META_PROP in obj.parent:
        return obj.parent
    return obj


def purge_orphan_datablock(collection, block):
    if block is None:
        return
    try:
        if getattr(block, "users", 1) == 0:
            collection.remove(block)
    except Exception:
        pass


def parent_to_bone_preserving_world(context, child_obj, arm_obj, bone_name: str, target_world_mat):
    """Parent ``child_obj`` to ``arm_obj``'s ``bone_name`` with exact ``matrix_parent_inverse`` so world pose is exact."""
    child_obj.parent = arm_obj
    child_obj.parent_type = "BONE"
    child_obj.parent_bone = bone_name
    child_obj.matrix_basis.identity()
    child_obj.matrix_parent_inverse.identity()
    _update_vl(context)
    bone_par_world = child_obj.matrix_world.copy()
    child_obj.matrix_parent_inverse = bone_par_world.inverted() @ target_world_mat
    child_obj.matrix_basis.identity()
    _update_vl(context)


def ensure_scene_camera(
    scene,
    requested_name: str | None,
    target_world,
    dist: float = 2.0,
    default_name: str = "Angelo_PuppetCam",
):
    """Resolve explicit camera (raising if not found) or active scene camera, auto-creating one if scene has none."""
    import bpy
    from mathutils import Vector

    if requested_name:
        cam = scene.objects.get(str(requested_name))
        if cam is None or cam.type != "CAMERA":
            raise ValueError(f"Camera object {requested_name!r} not found in scene")
        return cam, False
    if scene.camera is not None:
        return scene.camera, False
    cam_data = bpy.data.cameras.new(default_name)
    cam = bpy.data.objects.new(default_name, cam_data)
    scene.collection.objects.link(cam)
    tgt = Vector(target_world)
    cam.location = tgt + Vector((0.0, -abs(float(dist)), 0.05))
    cam.rotation_euler = (tgt - cam.location).to_track_quat("-Z", "Y").to_euler()
    scene.camera = cam
    return cam, True


def create_pose_aware_cam_ref(context, scene, parent_arm, head_bone: str, head_world_pos, upright_rot, camera_obj, prefix: str):
    """Create upright bone-tracked ``HeadPivot`` + ``OBJECT``-parented ``XYZ`` ``CamRef``.

    Because Blender's ``CONSTRAINT_SPACE_LOCAL`` subtracts parent object world matrix (and NOT ``ob_parbone``),
    parenting ``CamRef`` as ``OBJECT`` under a bone-parented upright ``HeadPivot`` makes ``CamRef`` track BOTH
    camera orbit AND live posed ``Head`` bone rotations with exact ``XYZ`` ``rot_z == yaw, rot_x == -pitch``!
    """
    import bpy
    from mathutils import Matrix, Vector

    piv_name = f"{prefix}_HeadPivot"
    piv = scene.objects.get(piv_name)
    if piv is not None and piv.parent != parent_arm:
        piv = None
    if piv is None:
        piv = bpy.data.objects.new(piv_name, None)
        piv.empty_display_type = "PLAIN_AXES"
        piv.empty_display_size = 0.05
        scene.collection.objects.link(piv)
    piv.rotation_mode = "XYZ"
    piv.hide_render = True
    target_mat = Matrix.Translation(Vector(head_world_pos)) @ upright_rot.to_4x4()
    if parent_arm is not None and head_bone and head_bone in parent_arm.data.bones:
        parent_to_bone_preserving_world(context, piv, parent_arm, head_bone, target_mat)
    else:
        piv.parent = parent_arm
        piv.parent_type = "OBJECT"
        piv.matrix_parent_inverse.identity()
        piv.matrix_world = target_mat
        _update_vl(context)

    ref_name = f"{prefix}_CamRef"
    cam_ref = scene.objects.get(ref_name)
    if cam_ref is not None and cam_ref.parent != piv:
        cam_ref = None
    if cam_ref is None:
        cam_ref = bpy.data.objects.new(ref_name, None)
        cam_ref.empty_display_type = "ARROWS"
        cam_ref.empty_display_size = 0.08
        scene.collection.objects.link(cam_ref)
    cam_ref.rotation_mode = "XYZ"
    cam_ref.parent = piv
    cam_ref.parent_type = "OBJECT"
    cam_ref.matrix_parent_inverse.identity()
    cam_ref.location = (0.0, 0.0, 0.0)
    cam_ref.rotation_euler = (0.0, 0.0, 0.0)
    cam_ref.hide_render = True

    for c in list(cam_ref.constraints):
        if c.name.startswith(("Angelo25D_", "Angelo2D_")):
            cam_ref.constraints.remove(c)
    if camera_obj is not None:
        con = cam_ref.constraints.new(type="TRACK_TO")
        con.name = "Angelo25D_TrackCamera"
        con.target = camera_obj
        con.track_axis = "TRACK_NEGATIVE_Y"
        con.up_axis = "UP_Z"
        con.use_target_z = False
    return piv, cam_ref


def wire_puppet_turn_drivers(arm_obj, layer_objs: list, cam_ref, *, max_turn_deg: float = 40.0, strength: float = 1.0):
    """Wire Python-free C Simple Expression drivers onto every card's HeadTurn/HeadPitch shape keys."""
    arm_obj["angelo_puppet_strength"] = float(strength)
    arm_obj["angelo_puppet_max_turn_deg"] = float(max_turn_deg)
    arm_obj.update_tag()
    sin_y = max(0.15, math.sin(math.radians(float(max_turn_deg))))
    sin_p = max(0.12, math.sin(math.radians(float(max_turn_deg) * 0.72)))

    exprs = {
        "HeadTurn_L": f"min(1.0, max(0.0, sin(yaw) / {sin_y:.5f}) * max(0.0, cos(yaw * 0.5)) * max(0.0, strength))",
        "HeadTurn_R": f"min(1.0, max(0.0, sin(-yaw) / {sin_y:.5f}) * max(0.0, cos(yaw * 0.5)) * max(0.0, strength))",
        "HeadPitch_Up": f"min(1.0, max(0.0, sin(-pitch) / {sin_p:.5f}) * max(0.0, cos(yaw)) * max(0.0, strength))",
        "HeadPitch_Down": f"min(1.0, max(0.0, sin(pitch) / {sin_p:.5f}) * max(0.0, cos(yaw)) * max(0.0, strength))",
    }

    wired = 0
    for obj in layer_objs:
        sk = getattr(obj.data, "shape_keys", None)
        if sk is None:
            continue
        for kname, expr in exprs.items():
            kb = sk.key_blocks.get(kname)
            if kb is None:
                continue
            sk.driver_remove(f'key_blocks["{kname}"].value')
            fcu = kb.driver_add("value")
            drv = fcu.driver
            drv.type = "SCRIPTED"
            drv.use_self = False
            for var_name, t_type in (("yaw", "ROT_Z"), ("pitch", "ROT_X")):
                v = drv.variables.new()
                v.name = var_name
                v.type = "TRANSFORMS"
                v.targets[0].id = cam_ref
                v.targets[0].transform_type = t_type
                v.targets[0].transform_space = "LOCAL_SPACE"
            v_str = drv.variables.new()
            v_str.name = "strength"
            v_str.type = "SINGLE_PROP"
            v_str.targets[0].id_type = "OBJECT"
            v_str.targets[0].id = arm_obj
            v_str.targets[0].data_path = '["angelo_puppet_strength"]'
            drv.expression = expr
            wired += 1
    return wired
