# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Canonical 55-bone T-pose VRM Humanoid starter armature builder (pure-Python spec + Blender creator)."""

from __future__ import annotations

from .vrm_spec import HUMANOID_BONE_NAMES, HUMANOID_PARENT

DEFAULT_HUMANOID_HEIGHT = 1.65


def _build_canonical_joints():
    """Return ordered tuple of ``(vrm1_bone, parent_vrm1_bone, head_xyz, tail_xyz, category)`` in Blender Z-up (-Y forward)."""
    joints = [
        # Torso & head (body)
        ("hips", None, (0.0, 0.0, 0.92), (0.0, 0.0, 1.03), "body"),
        ("spine", "hips", (0.0, 0.0, 1.03), (0.0, 0.0, 1.16), "body"),
        ("chest", "spine", (0.0, 0.0, 1.16), (0.0, 0.0, 1.29), "body"),
        ("upperChest", "chest", (0.0, 0.0, 1.29), (0.0, 0.0, 1.40), "body"),
        ("neck", "upperChest", (0.0, 0.0, 1.40), (0.0, 0.0, 1.48), "body"),
        ("head", "neck", (0.0, 0.0, 1.48), (0.0, 0.0, 1.65), "body"),
        # Face bones
        ("leftEye", "head", (0.031, -0.068, 1.565), (0.031, -0.105, 1.565), "face"),
        ("rightEye", "head", (-0.031, -0.068, 1.565), (-0.031, -0.105, 1.565), "face"),
        ("jaw", "head", (0.0, -0.025, 1.50), (0.0, -0.085, 1.485), "face"),
    ]

    # Arms (strict horizontal T-pose at z=1.36)
    for side, sx in (("left", 1.0), ("right", -1.0)):
        joints.extend([
            (f"{side}Shoulder", "upperChest", (sx * 0.04, 0.0, 1.36), (sx * 0.145, 0.0, 1.36), "body"),
            (f"{side}UpperArm", f"{side}Shoulder", (sx * 0.145, 0.0, 1.36), (sx * 0.415, 0.0, 1.36), "body"),
            (f"{side}LowerArm", f"{side}UpperArm", (sx * 0.415, 0.0, 1.36), (sx * 0.665, 0.0, 1.36), "body"),
            (f"{side}Hand", f"{side}LowerArm", (sx * 0.665, 0.0, 1.36), (sx * 0.755, 0.0, 1.36), "body"),
        ])

    # Legs (standing straight on z=0.0, toes forward along -Y)
    for side, sx in (("left", 1.0), ("right", -1.0)):
        joints.extend([
            (f"{side}UpperLeg", "hips", (sx * 0.09, 0.0, 0.90), (sx * 0.09, 0.0, 0.47), "body"),
            (f"{side}LowerLeg", f"{side}UpperLeg", (sx * 0.09, 0.0, 0.47), (sx * 0.09, 0.0, 0.075), "body"),
            (f"{side}Foot", f"{side}LowerLeg", (sx * 0.09, 0.0, 0.075), (sx * 0.09, -0.115, 0.015), "body"),
            (f"{side}Toes", f"{side}Foot", (sx * 0.09, -0.115, 0.015), (sx * 0.09, -0.190, 0.015), "body"),
        ])

    # Fingers (VRM 1.0: Thumb Metacarpal -> Proximal -> Distal; Index/Middle/Ring/Little Proximal -> Intermediate -> Distal)
    finger_specs = (
        ("Index", -0.028, 0.755, 0.790, 0.816, 0.838),
        ("Middle", -0.008, 0.758, 0.796, 0.824, 0.848),
        ("Ring", 0.012, 0.754, 0.788, 0.814, 0.836),
        ("Little", 0.030, 0.746, 0.774, 0.794, 0.812),
    )
    for side, sx in (("left", 1.0), ("right", -1.0)):
        joints.extend([
            (f"{side}ThumbMetacarpal", f"{side}Hand", (sx * 0.685, -0.020, 1.352), (sx * 0.715, -0.042, 1.348), "finger"),
            (f"{side}ThumbProximal", f"{side}ThumbMetacarpal", (sx * 0.715, -0.042, 1.348), (sx * 0.742, -0.060, 1.345), "finger"),
            (f"{side}ThumbDistal", f"{side}ThumbProximal", (sx * 0.742, -0.060, 1.345), (sx * 0.766, -0.074, 1.343), "finger"),
        ])
        for fname, fy, x0, x1, x2, x3 in finger_specs:
            joints.extend([
                (f"{side}{fname}Proximal", f"{side}Hand", (sx * x0, fy, 1.36), (sx * x1, fy, 1.36), "finger"),
                (f"{side}{fname}Intermediate", f"{side}{fname}Proximal", (sx * x1, fy, 1.36), (sx * x2, fy, 1.36), "finger"),
                (f"{side}{fname}Distal", f"{side}{fname}Intermediate", (sx * x2, fy, 1.36), (sx * x3, fy, 1.36), "finger"),
            ])

    by_name = {j[0]: j for j in joints}
    return tuple(by_name[b] for b in HUMANOID_BONE_NAMES if b in by_name)


CANONICAL_HUMANOID_JOINTS = _build_canonical_joints()


def plan_vrm_humanoid_bones(*, height=DEFAULT_HUMANOID_HEIGHT, include_fingers=True, include_face_bones=True):
    """Return scaled list of bone plan dicts ``{name, parent, head, tail, category}`` (no Blender required)."""
    h = max(0.2, min(5.0, float(height)))
    scale = h / DEFAULT_HUMANOID_HEIGHT
    out = []
    included = set()
    for name, parent, head, tail, cat in CANONICAL_HUMANOID_JOINTS:
        if cat == "finger" and not include_fingers:
            continue
        if cat == "face" and not include_face_bones:
            continue
        eff_parent = parent
        while eff_parent is not None and eff_parent not in included:
            eff_parent = HUMANOID_PARENT.get(eff_parent)
        out.append({
            "name": name,
            "parent": eff_parent,
            "head": (head[0] * scale, head[1] * scale, head[2] * scale),
            "tail": (tail[0] * scale, tail[1] * scale, tail[2] * scale),
            "category": cat,
        })
        included.add(name)
    return out


def default_starter_colliders(*, height=DEFAULT_HUMANOID_HEIGHT):
    """Return canonical body sphere/capsule SpringBone collider definitions scaled to ``height``."""
    s = max(0.2, min(5.0, float(height))) / DEFAULT_HUMANOID_HEIGHT
    return [
        {"group": "Head", "bone": "head", "shape": "sphere", "offset": (0.0, 0.08 * s, 0.0), "tail": (0.0, 0.0, 0.0), "radius": 0.10 * s},
        {"group": "Body", "bone": "chest", "shape": "sphere", "offset": (0.0, 0.06 * s, 0.0), "tail": (0.0, 0.0, 0.0), "radius": 0.13 * s},
        {"group": "Body", "bone": "hips", "shape": "sphere", "offset": (0.0, 0.0, 0.0), "tail": (0.0, 0.0, 0.0), "radius": 0.13 * s},
        {"group": "Arms", "bone": "leftUpperArm", "shape": "capsule", "offset": (0.0, 0.0, 0.0), "tail": (0.26 * s, 0.0, 0.0), "radius": 0.045 * s},
        {"group": "Arms", "bone": "rightUpperArm", "shape": "capsule", "offset": (0.0, 0.0, 0.0), "tail": (-0.26 * s, 0.0, 0.0), "radius": 0.045 * s},
    ]


def _resolve_writable_collection(context):
    """Return an active non-excluded scene collection suitable for linking a newly created armature."""
    scene = context.scene
    layer = context.view_layer
    coll = getattr(context, "collection", None)
    if coll is not None and coll is not scene.collection:
        # Walk layer_collection tree to verify coll is not excluded in this ViewLayer.
        def _find_lc(lc, target):
            if lc.collection == target:
                return lc
            for ch in lc.children:
                found = _find_lc(ch, target)
                if found is not None:
                    return found
            return None

        lc = _find_lc(layer.layer_collection, coll)
        if lc is not None and not getattr(lc, "exclude", False) and not getattr(lc, "hide_viewport", False):
            return coll
    return scene.collection


def create_vrm_humanoid_armature(
    context,
    *,
    name="VRM_Humanoid",
    height=DEFAULT_HUMANOID_HEIGHT,
    include_fingers=True,
    include_face_bones=True,
    spec_version="1.0",
    add_default_colliders=True,
):
    """Transactionally create a canonical T-pose VRM humanoid armature pre-mapped to ``Armature.angelo_vrm``."""
    import bpy
    from mathutils import Vector

    plan = plan_vrm_humanoid_bones(
        height=height, include_fingers=include_fingers, include_face_bones=include_face_bones,
    )
    scene = context.scene
    layer = context.view_layer
    prev_active = getattr(layer.objects, "active", None)
    prev_mode = getattr(prev_active, "mode", "OBJECT") if prev_active is not None else "OBJECT"
    prev_selected = [o for o in layer.objects if o.select_get(view_layer=layer)]

    if prev_active is not None and prev_mode != "OBJECT":
        res_mode = bpy.ops.object.mode_set(mode="OBJECT")
        if "FINISHED" not in res_mode:
            raise RuntimeError(f"Could not switch active object '{prev_active.name}' from {prev_mode} to OBJECT mode.")

    arm_name = str(name or "VRM_Humanoid").strip() or "VRM_Humanoid"
    arm_data = bpy.data.armatures.new(arm_name)
    arm_data.display_type = "OCTAHEDRAL"
    arm_obj = bpy.data.objects.new(arm_name, arm_data)
    arm_obj.show_in_front = True

    target_coll = _resolve_writable_collection(context)
    target_coll.objects.link(arm_obj)

    try:
        for obj in layer.objects:
            obj.select_set(obj == arm_obj)
        layer.objects.active = arm_obj
        layer.update()

        res_edit = bpy.ops.object.mode_set(mode="EDIT")
        if "FINISHED" not in res_edit:
            raise RuntimeError(f"Could not enter Edit Mode on '{arm_obj.name}'.")
        try:
            eb = arm_data.edit_bones
            created_eb = {}
            for item in plan:
                b = eb.new(item["name"])
                b.head = Vector(item["head"])
                b.tail = Vector(item["tail"])
                b.roll = 0.0
                b.use_deform = True
                if item["parent"] and item["parent"] in created_eb:
                    b.parent = created_eb[item["parent"]]
                    b.use_connect = (b.head - b.parent.tail).length < 1e-4
                created_eb[item["name"]] = b
        finally:
            if getattr(arm_obj, "mode", "OBJECT") != "OBJECT":
                bpy.ops.object.mode_set(mode="OBJECT")
    except Exception:
        # Full transactional rollback: clean up newly created datablocks and restore previous selection/mode.
        try:
            if getattr(arm_obj, "mode", "OBJECT") != "OBJECT":
                bpy.ops.object.mode_set(mode="OBJECT")
        except Exception:
            pass
        try:
            bpy.data.objects.remove(arm_obj, do_unlink=True)
        except Exception:
            pass
        try:
            bpy.data.armatures.remove(arm_data, do_unlink=True)
        except Exception:
            pass
        try:
            for obj in layer.objects:
                obj.select_set(obj in prev_selected)
            layer.objects.active = prev_active
            if prev_active is not None and prev_mode != "OBJECT":
                bpy.ops.object.mode_set(mode=prev_mode)
        except Exception:
            pass
        raise

    mapped = {}
    if hasattr(arm_data, "angelo_vrm"):
        cfg = arm_data.angelo_vrm
        cfg.spec_version = "0.0" if str(spec_version) == "0.0" else "1.0"
        cfg.model_name = arm_name
        cfg.version = "1.0"
        scale = max(0.2, min(5.0, float(height))) / DEFAULT_HUMANOID_HEIGHT
        cfg.first_person_offset = (0.0, 0.06 * scale, 0.0)
        cfg.look_at_type = "bone" if include_face_bones else "expression"
        for slot in HUMANOID_BONE_NAMES:
            setattr(cfg.humanoid, slot, "")
        for item in plan:
            bname = item["name"]
            if hasattr(cfg.humanoid, bname):
                setattr(cfg.humanoid, bname, bname)
                mapped[bname] = bname
        if add_default_colliders:
            cfg.colliders.clear()
            for col in default_starter_colliders(height=height):
                if col["bone"] in arm_data.bones:
                    c_item = cfg.colliders.add()
                    c_item.group = col["group"]
                    c_item.bone = col["bone"]
                    c_item.shape = col["shape"]
                    c_item.offset = col["offset"]
                    c_item.tail = col["tail"]
                    c_item.radius = col["radius"]
        arm_data["angelo_vrm_configured"] = True

    layer.update()
    return {
        "ok": True,
        "armature": arm_obj,
        "armature_name": arm_obj.name,
        "bone_count": len(plan),
        "mapped_humanoid": len(mapped),
        "height": max(0.2, min(5.0, float(height))),
        "spec_version": "0.0" if str(spec_version) == "0.0" else "1.0",
    }
