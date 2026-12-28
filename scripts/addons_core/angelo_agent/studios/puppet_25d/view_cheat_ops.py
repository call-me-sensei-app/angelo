# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender runtime for full-360° 2D-Look Camera Cheats on real 3D anime heads, tuning, inspect & full cleanup."""

from __future__ import annotations

import json

import numpy as np

from .preview_bake import bake_turn_preview  # noqa: F401
from .rig_helpers import (
    FLATTEN_PROP,
    HEAD_BONE_CANDIDATES,
    PUPPET_LAYER_PROP,
    PUPPET_META_PROP,
    STRENGTH_PROP,
    VIEW_CHEAT_META_PROP,
    create_pose_aware_cam_ref,
    ensure_scene_camera,
    purge_orphan_datablock,
    resolve_puppet_root,
    safe_json_prop,
    wire_puppet_turn_drivers,
)
from .view_cheat_math import (
    VIEW_CHEAT_KEYS,
    blender_simple_driver_exprs,
    compute_3d_view_cheat_deltas,
    detect_head_facial_frame,
)


def _find_head_armature_and_bone(head_obj):
    amod = next((m for m in head_obj.modifiers if m.type == "ARMATURE" and m.object), None)
    arm = amod.object if amod else (head_obj.parent if head_obj.parent and head_obj.parent.type == "ARMATURE" else None)
    if arm is None or arm.type != "ARMATURE":
        return None, ""
    bone = next((b for b in HEAD_BONE_CANDIDATES if b in arm.data.bones), "")
    if not bone:
        bone = next((b.name for b in arm.data.bones if "head" in b.name.lower()), "")
    return arm, bone


def _extract_head_bone_vert_indices(head_obj, head_bone: str) -> list[int] | None:
    """Collect vertex indices weighted to ``head_bone`` for T-pose/A-pose full-body head isolation."""
    if not head_bone or head_obj is None or head_obj.type != "MESH":
        return None
    vg = head_obj.vertex_groups.get(head_bone)
    if vg is None:
        vg = next((g for g in head_obj.vertex_groups if "head" in g.name.lower()), None)
    if vg is None:
        return None
    idx = vg.index
    hits = []
    for v in head_obj.data.vertices:
        for grp in v.groups:
            if grp.group == idx and grp.weight >= 0.25:
                hits.append(v.index)
                break
    return hits if len(hits) >= 16 else None


def _ensure_view_cheat_cam_ref(context, scene, head_obj, camera_obj, frame: dict):
    """Create pose-aware upright ``HeadPivot`` + ``XYZ`` ``CamRef`` for ``head_obj`` (skinned or rigid)."""
    import bpy
    from mathutils import Euler, Vector

    arm, head_bone = _find_head_armature_and_bone(head_obj)
    head_world = head_obj.matrix_world @ Vector(frame["center"])
    prefix = f"{head_obj.name}_Angelo2D"

    if arm is not None and head_bone:
        yaw_w = head_obj.matrix_world.to_euler("XYZ").z
        upright_rot = Euler((0.0, 0.0, yaw_w), "XYZ").to_matrix()
        piv, cam_ref = create_pose_aware_cam_ref(
            context, scene, arm, head_bone, head_world, upright_rot, camera_obj, prefix,
        )
        return piv.name, cam_ref

    ref_name = f"{prefix}_CamRef"
    cam_ref = scene.objects.get(ref_name)
    if cam_ref is not None and cam_ref.parent != head_obj:
        cam_ref = None
    if cam_ref is None:
        cam_ref = bpy.data.objects.new(ref_name, None)
        cam_ref.empty_display_type = "ARROWS"
        cam_ref.empty_display_size = 0.08
        scene.collection.objects.link(cam_ref)
    cam_ref.rotation_mode = "XYZ"
    cam_ref.hide_render = True
    cam_ref.parent = head_obj
    cam_ref.parent_type = "OBJECT"
    cam_ref.matrix_parent_inverse.identity()
    cam_ref.location = tuple(frame["center"])
    cam_ref.rotation_euler = (0.0, 0.0, 0.0)
    for c in list(cam_ref.constraints):
        if c.name.startswith(("Angelo2D_", "Angelo25D_")):
            cam_ref.constraints.remove(c)
    if camera_obj is not None:
        con = cam_ref.constraints.new(type="TRACK_TO")
        con.name = "Angelo2D_TrackCamera"
        con.target = camera_obj
        con.track_axis = "TRACK_NEGATIVE_Y"
        con.up_axis = "UP_Z"
        con.use_target_z = False
    return None, cam_ref


def _read_rest_verts(head_obj) -> np.ndarray:
    me = head_obj.data
    n_verts = len(me.vertices)
    verts = np.empty(n_verts * 3, dtype=np.float32)
    sk = me.shape_keys
    if sk is not None and sk.reference_key is not None:
        sk.reference_key.data.foreach_get("co", verts)
    else:
        me.vertices.foreach_get("co", verts)
    return verts.reshape((n_verts, 3))


def setup_3d_view_cheat(context, head_obj, params: dict) -> dict:
    """Add 6 camera-angle-driven 2D-look corrective shape keys + C Simple Expression drivers onto a 3D anime head."""
    from mathutils import Vector

    scene = context.scene
    if head_obj is None or head_obj.type != "MESH":
        raise ValueError("SETUP_3D_VIEW_CHEAT requires a MESH target_object")
    if len(head_obj.data.vertices) < 8:
        raise ValueError(f"Mesh '{head_obj.name}' has too few vertices ({len(head_obj.data.vertices)})")

    verts = _read_rest_verts(head_obj)
    landmarks = safe_json_prop(head_obj, "angelo_anime_landmarks")
    _arm, head_bone = _find_head_armature_and_bone(head_obj)
    head_vidx = _extract_head_bone_vert_indices(head_obj, head_bone)
    frame = detect_head_facial_frame(verts, landmarks=landmarks, head_vert_indices=head_vidx)

    style = str(params.get("style") or "ANIME_2D").upper()
    strength = float(np.clip(params["strength"] if params.get("strength") is not None else 1.0, 0.0, 2.0))
    depth_flatten = float(np.clip(params["depth_flatten"] if params.get("depth_flatten") is not None else 0.12, 0.0, 0.6))

    deltas = compute_3d_view_cheat_deltas(verts, frame, style=style, intensity=1.0)
    if head_obj.data.shape_keys is None:
        basis_kb = head_obj.shape_key_add(name="Basis", from_mix=False)
        basis_kb.value = 0.0
    sk = head_obj.data.shape_keys
    head_obj[STRENGTH_PROP] = strength
    head_obj[FLATTEN_PROP] = depth_flatten
    head_obj.update_tag()

    head_world = head_obj.matrix_world @ Vector(frame["center"])
    cam_obj, auto_cam = ensure_scene_camera(
        scene, params.get("camera_object"), head_world, dist=max(0.65, max(frame["radii"]) * 5.0), default_name="Angelo_2DCheatCam",
    )
    warnings = []
    if auto_cam:
        warnings.append(f"No active camera existed; created '{cam_obj.name}' to drive live 2D-Look shape keys.")

    head_piv_name, cam_ref = _ensure_view_cheat_cam_ref(context, scene, head_obj, cam_obj, frame)
    exprs = blender_simple_driver_exprs()

    added_keys = []
    simple_expr_count = 0
    for kname in VIEW_CHEAT_KEYS:
        kb = sk.key_blocks.get(kname)
        if kb is None:
            kb = head_obj.shape_key_add(name=kname, from_mix=False)
            kb.value = 0.0
        kb.slider_min = 0.0
        kb.slider_max = 1.5
        kb.data.foreach_set("co", (verts + deltas[kname]).astype(np.float32).ravel())
        added_keys.append(kname)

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
        v_str.targets[0].id = head_obj
        v_str.targets[0].data_path = f'["{STRENGTH_PROP}"]'
        if kname == "Angelo2D_DepthFlatten":
            v_fl = drv.variables.new()
            v_fl.name = "flatten"
            v_fl.type = "SINGLE_PROP"
            v_fl.targets[0].id_type = "OBJECT"
            v_fl.targets[0].id = head_obj
            v_fl.targets[0].data_path = f'["{FLATTEN_PROP}"]'
        drv.expression = exprs[kname]
        if bool(getattr(drv, "is_simple_expression", False)):
            simple_expr_count += 1

    meta = {
        "schema": "angelo_2d_view_cheat_v1", "target_object": head_obj.name, "style": style,
        "strength": strength, "depth_flatten": depth_flatten, "head_pivot": head_piv_name,
        "cam_ref": cam_ref.name, "camera_object": cam_obj.name if cam_obj else None,
        "shape_keys": added_keys, "head_center": [round(float(x), 4) for x in frame["center"]],
        "head_radii": [round(float(x), 4) for x in frame["radii"]], "frame_source": frame.get("source"),
    }
    head_obj[VIEW_CHEAT_META_PROP] = json.dumps(meta)
    return {
        "target_object": head_obj.name, "style": style, "strength": strength, "depth_flatten": depth_flatten,
        "shape_keys": added_keys, "head_pivot": head_piv_name, "cam_ref": cam_ref.name,
        "camera_object": cam_obj.name if cam_obj else None, "simple_expression_drivers": simple_expr_count,
        "is_full_body_masked": bool(frame["is_full_body"]), "frame_source": frame.get("source"), "warnings": warnings,
    }


def set_puppet_or_cheat_params(context, target_obj, params: dict) -> dict:
    """Update ONLY explicitly provided tuning properties in place (never clobbering omitted fields)."""
    scene = context.scene
    target_obj = resolve_puppet_root(scene, target_obj)
    updated = {}
    cam_obj = None
    if params.get("camera_object"):
        cam_obj, _ = ensure_scene_camera(scene, params["camera_object"], (0.0, 0.0, 0.0))

    meta_vc = safe_json_prop(target_obj, VIEW_CHEAT_META_PROP)
    if meta_vc is not None:
        if params.get("strength") is not None:
            val = float(np.clip(params["strength"], 0.0, 2.0))
            target_obj[STRENGTH_PROP] = val
            meta_vc["strength"] = val
            updated["strength"] = val
        if params.get("depth_flatten") is not None:
            val = float(np.clip(params["depth_flatten"], 0.0, 0.6))
            target_obj[FLATTEN_PROP] = val
            meta_vc["depth_flatten"] = val
            updated["depth_flatten"] = val
        if params.get("style") is not None:
            new_style = str(params["style"]).upper()
            verts = _read_rest_verts(target_obj)
            _a, hb = _find_head_armature_and_bone(target_obj)
            frame = detect_head_facial_frame(
                verts,
                landmarks=safe_json_prop(target_obj, "angelo_anime_landmarks"),
                head_vert_indices=_extract_head_bone_vert_indices(target_obj, hb),
            )
            deltas = compute_3d_view_cheat_deltas(verts, frame, style=new_style, intensity=1.0)
            sk = target_obj.data.shape_keys
            if sk is not None:
                for kname, delta in deltas.items():
                    kb = sk.key_blocks.get(kname)
                    if kb is not None:
                        kb.data.foreach_set("co", (verts + delta).astype(np.float32).ravel())
            meta_vc["style"] = new_style
            updated["style"] = new_style
        if cam_obj is not None:
            cam_ref = scene.objects.get(str(meta_vc.get("cam_ref") or ""))
            if cam_ref is not None:
                track = next((c for c in cam_ref.constraints if c.type == "TRACK_TO"), None)
                if track is None:
                    track = cam_ref.constraints.new(type="TRACK_TO")
                    track.name = "Angelo2D_TrackCamera"
                    track.track_axis = "TRACK_NEGATIVE_Y"
                    track.up_axis = "UP_Z"
                    track.use_target_z = False
                track.target = cam_obj
                meta_vc["camera_object"] = cam_obj.name
                updated["camera_object"] = cam_obj.name
        target_obj[VIEW_CHEAT_META_PROP] = json.dumps(meta_vc)
        target_obj.update_tag()
        return {"mode": "VIEW_CHEAT_3D", "target": target_obj.name, "updated": updated}

    meta_p = safe_json_prop(target_obj, PUPPET_META_PROP)
    if meta_p is not None:
        if params.get("strength") is not None:
            val = float(np.clip(params["strength"], 0.0, 2.0))
            target_obj["angelo_puppet_strength"] = val
            updated["strength"] = val
        if params.get("max_turn_deg") is not None:
            val = float(np.clip(params["max_turn_deg"], 10.0, 65.0))
            meta_p["max_turn_deg"] = val
            cam_ref = scene.objects.get(str(meta_p.get("cam_ref") or ""))
            layer_objs = [scene.objects[n] for n in meta_p.get("layer_objects", []) if n in scene.objects]
            if cam_ref is not None and layer_objs:
                wire_puppet_turn_drivers(
                    target_obj, layer_objs, cam_ref,
                    max_turn_deg=val, strength=float(target_obj.get("angelo_puppet_strength", 1.0)),
                )
            updated["max_turn_deg"] = val
        if cam_obj is not None:
            cam_ref = scene.objects.get(str(meta_p.get("cam_ref") or ""))
            if cam_ref is not None:
                track = next((c for c in cam_ref.constraints if c.type == "TRACK_TO"), None)
                if track is None:
                    track = cam_ref.constraints.new(type="TRACK_TO")
                    track.name = "Angelo25D_TrackCamera"
                    track.track_axis = "TRACK_NEGATIVE_Y"
                    track.up_axis = "UP_Z"
                    track.use_target_z = False
                track.target = cam_obj
            for c in target_obj.constraints:
                if c.name == "Angelo25D_YawBillboard":
                    c.target = cam_obj
            meta_p["camera_object"] = cam_obj.name
            updated["camera_object"] = cam_obj.name
        target_obj[PUPPET_META_PROP] = json.dumps(meta_p)
        target_obj.update_tag()
        return {"mode": "PUPPET_25D", "target": target_obj.name, "updated": updated}

    raise ValueError("SET_PARAMS target_object is neither a 2.5D Puppet armature nor a 2D-Look 3D head mesh")


def inspect_puppet_or_cheat(context, target_obj) -> dict:
    """Read-only inspection of 2.5D Puppets and 2D-Look 3D View Cheat rigs in the scene."""
    scene = context.scene
    target_obj = resolve_puppet_root(scene, target_obj)
    puppets, view_cheats = [], []
    candidates = [target_obj] if target_obj is not None else list(scene.objects)
    for obj in candidates:
        if obj is None:
            continue
        meta_p = safe_json_prop(obj, PUPPET_META_PROP)
        if meta_p is not None:
            layer_objs = [n for n in meta_p.get("layer_objects", []) if n in scene.objects]
            sk_names = set()
            for n in layer_objs:
                sk = getattr(scene.objects[n].data, "shape_keys", None)
                if sk is not None:
                    sk_names.update(kb.name for kb in sk.key_blocks if kb.name != "Basis")
            puppets.append({
                "armature": obj.name, "layer_count": len(layer_objs), "layers": layer_objs,
                "shape_keys": sorted(sk_names), "shading_mode": meta_p.get("shading_mode"),
                "alpha_mode": meta_p.get("alpha_mode"), "camera_coupling": meta_p.get("camera_coupling"),
                "max_turn_deg": meta_p.get("max_turn_deg"),
                "strength": float(obj.get("angelo_puppet_strength", 1.0)),
                "attached_body": meta_p.get("attached_body"), "shadow_proxy": meta_p.get("shadow_proxy"),
                "head_pivot": meta_p.get("head_pivot"), "cam_ref": meta_p.get("cam_ref"),
                "camera_object": meta_p.get("camera_object"), "gltf_ready": bool(meta_p.get("gltf_ready", False)),
            })
        meta_vc = safe_json_prop(obj, VIEW_CHEAT_META_PROP)
        if meta_vc is not None:
            sk = getattr(obj.data, "shape_keys", None)
            live_weights = {}
            if sk is not None:
                for k in VIEW_CHEAT_KEYS:
                    kb = sk.key_blocks.get(k)
                    if kb is not None:
                        live_weights[k] = round(float(kb.value), 4)
            view_cheats.append({
                "target_object": obj.name, "style": meta_vc.get("style"),
                "strength": float(obj.get(STRENGTH_PROP, meta_vc.get("strength", 1.0))),
                "depth_flatten": float(obj.get(FLATTEN_PROP, meta_vc.get("depth_flatten", 0.12))),
                "head_pivot": meta_vc.get("head_pivot"), "cam_ref": meta_vc.get("cam_ref"),
                "camera_object": meta_vc.get("camera_object"), "live_weights": live_weights,
            })
    return {
        "puppet_count": len(puppets), "view_cheat_count": len(view_cheats),
        "puppets": puppets, "view_cheats": view_cheats,
    }


def remove_puppet_or_cheat(context, target_obj) -> dict:
    """Cleanly remove 2D-Look cheat keys/drivers/helpers OR a 2.5D puppet assembly + all orphan datablocks."""
    import bpy

    scene = context.scene
    target_obj = resolve_puppet_root(scene, target_obj)
    if target_obj is None:
        raise ValueError("REMOVE target_object not found")

    removed_keys, removed_objects = [], []
    meta_vc = safe_json_prop(target_obj, VIEW_CHEAT_META_PROP)
    if meta_vc is not None:
        sk = getattr(target_obj.data, "shape_keys", None)
        if sk is not None:
            for kname in VIEW_CHEAT_KEYS:
                kb = sk.key_blocks.get(kname)
                if kb is not None:
                    sk.driver_remove(f'key_blocks["{kname}"].value')
                    target_obj.shape_key_remove(kb)
                    removed_keys.append(kname)
            if target_obj.data.shape_keys is not None and len(target_obj.data.shape_keys.key_blocks) == 1:
                if target_obj.data.shape_keys.key_blocks[0].name == "Basis":
                    target_obj.shape_key_clear()
        for helper_k in ("cam_ref", "head_pivot", "preview_camera"):
            ho = scene.objects.get(str(meta_vc.get(helper_k) or ""))
            if ho is not None:
                hdata = ho.data
                removed_objects.append(ho.name)
                bpy.data.objects.remove(ho, do_unlink=True)
                if hdata is not None and isinstance(hdata, bpy.types.Camera):
                    purge_orphan_datablock(bpy.data.cameras, hdata)
        act = bpy.data.actions.get(str(meta_vc.get("preview_action") or ""))
        if act is not None:
            bpy.data.actions.remove(act, do_unlink=True)
        for prop in (VIEW_CHEAT_META_PROP, STRENGTH_PROP, FLATTEN_PROP):
            if prop in target_obj:
                del target_obj[prop]
        return {"mode": "VIEW_CHEAT_3D", "target": target_obj.name, "removed_keys": removed_keys, "removed_objects": removed_objects}

    meta_p = safe_json_prop(target_obj, PUPPET_META_PROP)
    if meta_p is not None:
        tname = target_obj.name
        kill_objs = set()
        for nm in meta_p.get("layer_objects", []):
            if nm in scene.objects:
                kill_objs.add(scene.objects[nm])
        for o in list(scene.objects):
            if o.parent == target_obj and (PUPPET_LAYER_PROP in o or o.name.endswith("_NeckCollar")):
                kill_objs.add(o)
        for extra_k in ("shadow_proxy", "cam_ref", "head_pivot", "neck_collar"):
            o = scene.objects.get(str(meta_p.get(extra_k) or ""))
            if o is not None:
                kill_objs.add(o)

        mesh_names, mat_names, img_names = set(), set(), set()
        for o in kill_objs:
            if o.type == "MESH" and o.data is not None:
                mesh_names.add(o.data.name)
                for m in o.data.materials:
                    if m is not None:
                        mat_names.add(m.name)
                        if m.node_tree:
                            for nd in m.node_tree.nodes:
                                if nd.type == "TEX_IMAGE" and nd.image is not None:
                                    img_names.add(nd.image.name)
            removed_objects.append(o.name)
            bpy.data.objects.remove(o, do_unlink=True)

        arm_name = target_obj.data.name if target_obj.data is not None else ""
        removed_objects.append(tname)
        bpy.data.objects.remove(target_obj, do_unlink=True)
        if arm_name:
            purge_orphan_datablock(bpy.data.armatures, bpy.data.armatures.get(arm_name))
        for nm in mesh_names:
            purge_orphan_datablock(bpy.data.meshes, bpy.data.meshes.get(nm))
        for nm in mat_names:
            purge_orphan_datablock(bpy.data.materials, bpy.data.materials.get(nm))
        for nm in img_names:
            purge_orphan_datablock(bpy.data.images, bpy.data.images.get(nm))
        act = bpy.data.actions.get(str(meta_p.get("preview_action") or ""))
        if act is not None:
            bpy.data.actions.remove(act, do_unlink=True)
        return {"mode": "PUPPET_25D", "target": tname, "removed_objects": removed_objects}

    raise ValueError(f"Object '{target_obj.name}' has no 2.5D Puppet or 2D-Look View Cheat metadata to remove")
