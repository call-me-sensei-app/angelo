# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender runtime builder for 3D-native 2.5D Layered Puppets & upright Hybrid 2.5D-Head-on-3D-Body rigs."""

from __future__ import annotations

import json
import math

import numpy as np

from ...v300_path_guard import safe_filename
from .layer_io import (
    _build_layer_material,
    _load_image_rgba_u8,  # noqa: F401
    _make_bpy_image,
    resolve_puppet_layer_stack,
)
from .layers_math import (
    build_curved_card_mesh_data,
    compute_puppet_shape_keys,
)
from .rig_helpers import (
    HEAD_BONE_CANDIDATES,
    PUPPET_LAYER_PROP,
    PUPPET_META_PROP,
    _update_vl,
    create_pose_aware_cam_ref,
    ensure_scene_camera,
    parent_to_bone_preserving_world,
    wire_puppet_turn_drivers,
)


def _create_puppet_armature(context, scene, name: str, head_center: tuple, head_radius: float, height_m: float, eye_centers: dict):
    """Build standard bone hierarchy (Root -> Torso -> Neck -> Head -> EyeGaze_L/R + Spring Hair bones)."""
    import bpy

    arm_data = bpy.data.armatures.new(f"{name}_ArmData")
    arm_obj = bpy.data.objects.new(name, arm_data)
    scene.collection.objects.link(arm_obj)
    arm_obj.show_in_front = True

    hx, hy, hz = head_center
    r = head_radius
    el = eye_centers.get("eye_iris_L") or (hx + 0.25 * r, hy - 0.04, hz + 0.05 * r)
    er = eye_centers.get("eye_iris_R") or (hx - 0.25 * r, hy - 0.04, hz + 0.05 * r)
    bone_defs = [
        ("Root", (0.0, 0.0, 0.0), (0.0, 0.0, max(0.12, height_m * 0.12)), None),
        ("Torso", (0.0, 0.0, height_m * 0.12), (0.0, 0.0, max(height_m * 0.25, hz - r * 1.15)), "Root"),
        ("Neck", (hx, hy, max(0.05, hz - r * 1.15)), (hx, hy, max(0.10, hz - r * 0.72)), "Torso"),
        ("Head", (hx, hy, max(0.10, hz - r * 0.72)), (hx, hy, hz + r * 0.85), "Neck"),
        ("EyeGaze_L", el, (el[0], el[1], el[2] + 0.13 * r), "Head"),
        ("EyeGaze_R", er, (er[0], er[1], er[2] + 0.13 * r), "Head"),
        ("Bangs", (hx, hy - 0.04, hz + 0.52 * r), (hx, hy - 0.04, hz + 0.18 * r), "Head"),
        ("SideHair_L", (hx + 0.52 * r, hy - 0.02, hz + 0.25 * r), (hx + 0.52 * r, hy - 0.02, hz - 0.55 * r), "Head"),
        ("SideHair_R", (hx - 0.52 * r, hy - 0.02, hz + 0.25 * r), (hx - 0.52 * r, hy - 0.02, hz - 0.55 * r), "Head"),
        ("BackHair", (hx, hy + 0.05, hz + 0.35 * r), (hx, hy + 0.05, hz - 0.65 * r), "Head"),
    ]

    view_layer = getattr(context, "view_layer", None) or bpy.context.view_layer
    prev_active = view_layer.objects.active
    if prev_active is not None and getattr(prev_active, "mode", "OBJECT") != "OBJECT":
        try:
            with bpy.context.temp_override(scene=scene, view_layer=view_layer, active_object=prev_active, object=prev_active):
                bpy.ops.object.mode_set(mode="OBJECT")
        except Exception:
            pass
    view_layer.objects.active = arm_obj
    with bpy.context.temp_override(scene=scene, view_layer=view_layer, active_object=arm_obj, object=arm_obj):
        bpy.ops.object.mode_set(mode="EDIT")
        try:
            eb = arm_data.edit_bones
            created = {}
            for bname, hd, tl, par in bone_defs:
                b = eb.new(bname)
                b.head = hd
                b.tail = (hd[0], hd[1], hd[2] + 0.05) if math.dist(hd, tl) < 1e-4 else tl
                b.use_deform = True
                if par and par in created:
                    b.parent = created[par]
                created[bname] = b
        finally:
            bpy.ops.object.mode_set(mode="OBJECT")
    view_layer.objects.active = arm_obj
    return arm_obj


def build_puppet_25d_scene(context, params: dict) -> dict:
    """Build a complete 3D-native 2.5D Layered Puppet (Armature, concentric Z-cards, dynamic eye clip, FFD + drivers)."""
    import bmesh
    import bpy
    from mathutils import Matrix

    scene = context.scene
    stack = resolve_puppet_layer_stack(params)
    cw, ch = int(stack["width"]), int(stack["height"])
    layers = stack["layers"]

    req_name = safe_filename(str(params.get("puppet_name") or "Angelo_Puppet25D"))
    height_m = float(params["height_m"]) if params.get("height_m") is not None else 1.6
    z_spacing_m = (float(params["z_spacing_mm"]) if params.get("z_spacing_mm") is not None else 3.5) * 0.001
    grid_subdiv = int(params.get("grid_subdiv", 12))
    base_curve = float(params["curvature"]) if params.get("curvature") is not None else 0.22
    shading_mode = str(params.get("shading_mode") or "CEL_LIT").upper()
    alpha_mode = str(params.get("alpha_mode") or "DITHERED").upper()
    cam_coupling = str(params.get("camera_coupling") or "HEAD_TURN_DRIVER").upper()
    max_turn_deg = float(params["max_turn_deg"]) if params.get("max_turn_deg") is not None else 40.0
    strength = float(params["strength"]) if params.get("strength") is not None else 1.0

    cards = []
    head_center = (0.0, 0.0, height_m * 0.72)
    head_radius = height_m * 0.16
    eye_centers = {}
    sclera_z_by_side = {}
    head_found = False

    for idx, lyr in enumerate(layers):
        z_off = float(lyr.get("z_index", idx)) * z_spacing_m
        curv = base_curve * float(lyr.get("curvature_mult", 1.0))
        geo = build_curved_card_mesh_data(
            lyr["rgba_u8"], cw, ch, height_m=height_m, z_offset_m=z_off, curvature=curv, grid_subdiv=grid_subdiv,
        )
        if geo is None:
            continue
        if lyr["role"] == "head_base" and not head_found:
            head_center = geo["center_world"]
            vs = geo["verts"]
            head_radius = max(0.06, float(0.5 * max(np.ptp(vs[:, 0]), np.ptp(vs[:, 2]))))
            head_found = True
        if lyr["role"] in ("eye_iris_L", "eye_iris_R"):
            eye_centers[lyr["role"]] = geo["center_world"]
        if lyr["role"] == "eye_sclera_L":
            sclera_z_by_side["L"] = geo["center_world"][2]
        elif lyr["role"] == "eye_sclera_R":
            sclera_z_by_side["R"] = geo["center_world"][2]
        cards.append((idx, lyr, geo))

    if not cards:
        raise ValueError("No non-empty transparent layers found to build 2.5D puppet")

    arm_obj = _create_puppet_armature(context, scene, req_name, head_center, head_radius, height_m, eye_centers)
    actual_name = arm_obj.name

    images_by_idx = {}
    for idx, lyr, _geo in cards:
        images_by_idx[idx] = _make_bpy_image(f"{actual_name}_{idx:02d}_{safe_filename(lyr['name'])[:24]}.png", lyr["rgba_u8"])

    created_objs = []
    obj_geo_by_role = {}
    pending_clips = []
    total_shape_keys = 0
    uses_shader_clip = False

    for idx, lyr, geo in cards:
        obj_name = f"{actual_name}_{safe_filename(lyr['name'])[:28]}"
        me = bpy.data.meshes.new(f"{obj_name}_Mesh"[:60])
        me.from_pydata(geo["verts"].tolist(), [], geo["faces"])
        me.update()

        uv_layer = me.uv_layers.new(name="UVMap")
        uvs = geo["uvs"]
        for poly in me.polygons:
            poly.use_smooth = True
            for li in poly.loop_indices:
                vi = me.loops[li].vertex_index
                uv_layer.data[li].uv = (float(uvs[vi, 0]), float(uvs[vi, 1]))

        obj = bpy.data.objects.new(obj_name[:60], me)
        scene.collection.objects.link(obj)
        obj.parent = arm_obj
        if not lyr.get("visible", True):
            obj.hide_viewport = True
            obj.hide_render = True
        if lyr["role"] not in obj_geo_by_role:
            obj_geo_by_role[lyr["role"]] = (obj, geo, images_by_idx[idx])

        bone_name = lyr.get("parent_bone") or "Head"
        if bone_name not in arm_obj.data.bones:
            bone_name = "Head"
        vg = obj.vertex_groups.new(name=bone_name)
        vg.add(list(range(len(me.vertices))), 1.0, "REPLACE")
        amod = obj.modifiers.new(name="Armature", type="ARMATURE")
        amod.object = arm_obj

        eye_cz = sclera_z_by_side.get("L") if lyr["role"].endswith("_L") else sclera_z_by_side.get("R")
        sk_deltas = compute_puppet_shape_keys(
            geo["verts"], lyr["role"], head_center, head_radius,
            parallax=lyr.get("parallax", 0.2), max_turn_deg=max_turn_deg, eye_center_z=eye_cz,
        )
        if sk_deltas:
            basis = obj.shape_key_add(name="Basis", from_mix=False)
            basis.value = 0.0
            base_v = geo["verts"]
            for kname, delta in sk_deltas.items():
                kb = obj.shape_key_add(name=kname, from_mix=False)
                kb.slider_min = 0.0
                kb.slider_max = 1.5
                kb.value = 0.0
                kb.data.foreach_set("co", (base_v + delta).astype(np.float32).ravel())
                total_shape_keys += 1

        pending_clips.append((idx, lyr, obj, me))
        created_objs.append(obj)

    for idx, lyr, obj, me in pending_clips:
        clip_role = lyr.get("clip_to")
        clip_entry = obj_geo_by_role.get(clip_role) if clip_role else None
        clip_obj, clip_geo, clip_img = clip_entry if clip_entry is not None else (None, None, None)
        if clip_img is not None:
            uses_shader_clip = True
        mat = _build_layer_material(
            f"{obj.name}_Mat", images_by_idx[idx],
            shading_mode=shading_mode, alpha_mode=alpha_mode,
            clip_img=clip_img, clip_obj=clip_obj, clip_geo=clip_geo, opacity=lyr.get("opacity", 1.0),
        )
        me.materials.append(mat)
        obj[PUPPET_LAYER_PROP] = json.dumps({
            "name": lyr["name"], "role": lyr["role"], "z_index": int(lyr["z_index"]),
            "parallax": float(lyr["parallax"]), "clip_to": clip_role,
            "opacity": float(lyr.get("opacity", 1.0)), "visible": bool(lyr.get("visible", True)),
            "parent_bone": lyr.get("parent_bone") or "Head", "image": images_by_idx[idx].name,
        })

    shadow_proxy_name = None
    if bool(params.get("shadow_proxy", True)):
        sp_me = bpy.data.meshes.new(f"{actual_name}_ShadowProxy_Mesh"[:60])
        bm = bmesh.new()
        bmesh.ops.create_uvsphere(bm, u_segments=12, v_segments=8, radius=head_radius * 0.72)
        bm.to_mesh(sp_me)
        bm.free()
        sp = bpy.data.objects.new(f"{actual_name}_ShadowProxy"[:60], sp_me)
        scene.collection.objects.link(sp)
        sp.location = (head_center[0], head_center[1] + max(0.08, head_radius * 0.85), head_center[2])
        sp.visible_camera = False
        sp.visible_diffuse = False
        sp.visible_glossy = False
        sp.visible_transmission = False
        if hasattr(sp, "visible_volume_scatter"):
            sp.visible_volume_scatter = False
        sp.visible_shadow = True
        sp.display_type = "WIRE"
        con_sp = sp.constraints.new(type="CHILD_OF")
        con_sp.name = "Angelo25D_FollowHead"
        con_sp.target = arm_obj
        con_sp.subtarget = "Head"
        _update_vl(context)
        pb_h = arm_obj.pose.bones.get("Head")
        if pb_h is not None:
            con_sp.inverse_matrix = (arm_obj.matrix_world @ pb_h.matrix).inverted()
        shadow_proxy_name = sp.name

    warnings = list(stack.get("warnings", ()))
    cam_obj = None
    head_piv_name = None
    cam_ref_name = None
    wired_drivers = 0
    if cam_coupling in ("HEAD_TURN_DRIVER", "YAW_BILLBOARD_FFD"):
        cam_obj, auto_cam = ensure_scene_camera(
            scene, params.get("camera_object"), head_center, dist=max(1.8, height_m * 1.35),
        )
        if auto_cam:
            warnings.append(f"No active camera existed; created '{cam_obj.name}' to drive live 2.5D head-turn drivers.")
        piv, cam_ref = create_pose_aware_cam_ref(
            context, scene, arm_obj, "Head", head_center, Matrix.Identity(3), cam_obj, actual_name,
        )
        head_piv_name, cam_ref_name = piv.name, cam_ref.name
        wired_drivers = wire_puppet_turn_drivers(arm_obj, created_objs, cam_ref, max_turn_deg=max_turn_deg, strength=strength)
        if cam_coupling == "YAW_BILLBOARD_FFD":
            con = arm_obj.constraints.new(type="LOCKED_TRACK")
            con.name = "Angelo25D_YawBillboard"
            con.target = cam_obj
            con.track_axis = "TRACK_NEGATIVE_Y"
            con.lock_axis = "LOCK_Z"
            con.influence = 0.65

    gltf_ready = (not uses_shader_clip) and (alpha_mode != "CUTOUT")
    if uses_shader_clip:
        warnings.append("Dynamic shader-level eye-iris clipping runs natively in Blender EEVEE/Cycles; glTF 2.0 export requires baking or mask geometry for engine iris clipping.")

    meta = {
        "schema": "angelo_puppet_25d_v1", "puppet_name": actual_name, "source": stack.get("source", "PRESET"),
        "canvas": [cw, ch], "height_m": height_m, "z_spacing_mm": round(z_spacing_m * 1000.0, 3),
        "shading_mode": shading_mode, "alpha_mode": alpha_mode, "camera_coupling": cam_coupling,
        "max_turn_deg": max_turn_deg, "head_center": [round(float(x), 4) for x in head_center],
        "head_radius": round(float(head_radius), 4), "layer_objects": [o.name for o in created_objs],
        "shadow_proxy": shadow_proxy_name, "head_pivot": head_piv_name, "cam_ref": cam_ref_name,
        "camera_object": cam_obj.name if cam_obj else None, "attached_body": None, "gltf_ready": gltf_ready,
    }
    arm_obj[PUPPET_META_PROP] = json.dumps(meta)
    return {
        "armature": actual_name, "layer_objects": [o.name for o in created_objs], "layer_count": len(created_objs),
        "shape_keys_added": total_shape_keys, "drivers_wired": wired_drivers, "shadow_proxy": shadow_proxy_name,
        "head_pivot": head_piv_name, "cam_ref": cam_ref_name, "camera_object": cam_obj.name if cam_obj else None,
        "gltf_ready": gltf_ready, "source": meta["source"], "canvas": [cw, ch], "warnings": warnings,
    }


def attach_puppet_head_to_body(context, params: dict) -> dict:
    """Mount a 2.5D head rig cleanly UPRIGHT onto any 3D character body/armature with a 3D neck collar bridge."""
    import bmesh
    import bpy
    from mathutils import Euler, Matrix, Vector

    scene = context.scene
    req_tgt = str(params.get("target_object") or "").strip()
    puppet_arm = scene.objects.get(req_tgt) if req_tgt else None
    if req_tgt and (puppet_arm is None or PUPPET_META_PROP not in puppet_arm):
        raise ValueError(f"2.5D Puppet target_object {req_tgt!r} not found")
    if puppet_arm is None and params.get("puppet_name"):
        cand = scene.objects.get(str(params["puppet_name"]))
        if cand is not None and PUPPET_META_PROP in cand:
            puppet_arm = cand
    if puppet_arm is None:
        h_val = params["height_m"] if params.get("height_m") is not None else 0.34
        build_p = {**params, "preset": "HYBRID_HEAD_ONLY", "height_m": float(h_val)}
        built = build_puppet_25d_scene(context, build_p)
        puppet_arm = scene.objects[built["armature"]]

    body_obj = scene.objects.get(str(params["body_object"])) if params.get("body_object") else None
    if params.get("body_object") and body_obj is None:
        raise ValueError(f"body_object {params['body_object']!r} not found in scene")
    body_arm = scene.objects.get(str(params["body_armature"])) if params.get("body_armature") else None
    if params.get("body_armature") and (body_arm is None or body_arm.type != "ARMATURE"):
        raise ValueError(f"body_armature {params['body_armature']!r} not found in scene")
    if body_arm is None and body_obj is not None:
        amod = next((m for m in body_obj.modifiers if m.type == "ARMATURE" and m.object), None)
        body_arm = amod.object if amod else (body_obj.parent if body_obj.parent and body_obj.parent.type == "ARMATURE" else None)
    if body_obj is None and body_arm is None:
        raise ValueError("ATTACH_TO_BODY requires body_object and/or body_armature")

    head_bone = str(params.get("head_bone") or "").strip()
    if body_arm is not None and body_arm.type == "ARMATURE":
        if head_bone:
            if head_bone not in body_arm.data.bones:
                raise ValueError(f"head_bone {head_bone!r} not found in armature {body_arm.name!r}")
        else:
            head_bone = next((b for b in HEAD_BONE_CANDIDATES if b in body_arm.data.bones), "")
            if not head_bone:
                head_bone = next((b.name for b in body_arm.data.bones if "head" in b.name.lower()), "")
            if not head_bone:
                raise ValueError(f"No Head bone found in armature {body_arm.name!r}; specify head_bone explicitly")

    meta = json.loads(puppet_arm[PUPPET_META_PROP])
    cur_h = max(0.12, float(meta.get("head_radius", 0.16)) * 2.2)
    hc = Vector(meta.get("head_center", [0.0, 0.0, 0.2]))

    if body_arm is not None and head_bone in body_arm.data.bones:
        b = body_arm.data.bones[head_bone]
        head_w = body_arm.matrix_world @ b.head_local
        tail_w = body_arm.matrix_world @ b.tail_local
        bone_len = max(0.10, float((tail_w - head_w).length))
        anchor_world = head_w.lerp(tail_w, 0.48)
        target_head_h = bone_len * 1.40
        yaw_body = body_arm.matrix_world.to_euler("XYZ").z
        upright_rot = Euler((0.0, 0.0, yaw_body), "XYZ").to_matrix()
        scale_f = float(np.clip(target_head_h / cur_h, 0.25, 4.0))
        origin_w = anchor_world - upright_rot @ (hc * scale_f)
        target_mat = Matrix.Translation(origin_w) @ upright_rot.to_4x4() @ Matrix.Diagonal((scale_f, scale_f, scale_f, 1.0))
        parent_to_bone_preserving_world(context, puppet_arm, body_arm, head_bone, target_mat)
    else:
        bb = [body_obj.matrix_world @ Vector(c) for c in body_obj.bound_box]
        zs, xs, ys = [p.z for p in bb], [p.x for p in bb], [p.y for p in bb]
        span_z = max(0.3, max(zs) - min(zs))
        anchor_world = Vector((sum(xs) / 8.0, sum(ys) / 8.0, max(zs) - 0.12 * span_z))
        target_head_h = max(0.18, span_z * 0.16)
        yaw_body = body_obj.matrix_world.to_euler("XYZ").z
        upright_rot = Euler((0.0, 0.0, yaw_body), "XYZ").to_matrix()
        scale_f = float(np.clip(target_head_h / cur_h, 0.25, 4.0))
        origin_w = anchor_world - upright_rot @ (hc * scale_f)
        target_mat = Matrix.Translation(origin_w) @ upright_rot.to_4x4() @ Matrix.Diagonal((scale_f, scale_f, scale_f, 1.0))
        puppet_arm.parent = body_obj
        puppet_arm.parent_type = "OBJECT"
        puppet_arm.matrix_parent_inverse = body_obj.matrix_world.inverted() @ target_mat
        puppet_arm.matrix_basis.identity()
        _update_vl(context)

    for nm in meta.get("layer_objects", []):
        lo = scene.objects.get(nm)
        if lo is not None and PUPPET_LAYER_PROP in lo:
            if json.loads(lo[PUPPET_LAYER_PROP]).get("role") == "body":
                lo.hide_viewport = True
                lo.hide_render = True

    old_col = scene.objects.get(str(meta.get("neck_collar") or ""))
    if old_col is not None:
        old_me = old_col.data
        bpy.data.objects.remove(old_col, do_unlink=True)
        if old_me is not None and old_me.users == 0:
            bpy.data.meshes.remove(old_me)

    collar_name = None
    if bool(params.get("neck_collar", True)):
        c_me = bpy.data.meshes.new(f"{puppet_arm.name}_NeckCollar_Mesh"[:60])
        bm = bmesh.new()
        r_col = max(0.025, float(meta.get("head_radius", 0.14)) * 0.34)
        bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=16, radius1=r_col * 0.95, radius2=r_col * 0.80, depth=r_col * 1.65)
        bm.to_mesh(c_me)
        bm.free()
        c_me.shade_smooth()
        c_mat = bpy.data.materials.new(f"{puppet_arm.name}_NeckCollar_Mat"[:60])
        bsdf = c_mat.node_tree.nodes.get("Principled BSDF") if c_mat.node_tree else None
        if bsdf is not None:
            bsdf.inputs["Base Color"].default_value = (0.98, 0.86, 0.80, 1.0)
            bsdf.inputs["Roughness"].default_value = 0.82
        c_me.materials.append(c_mat)
        collar = bpy.data.objects.new(f"{puppet_arm.name}_NeckCollar"[:60], c_me)
        scene.collection.objects.link(collar)
        collar.location = (float(hc.x), float(hc.y) + r_col * 1.35, float(hc.z) - float(meta.get("head_radius", 0.14)) * 1.08)
        collar.parent = puppet_arm
        vg_c = collar.vertex_groups.new(name="Neck")
        vg_c.add(list(range(len(c_me.vertices))), 1.0, "REPLACE")
        cmod = collar.modifiers.new(name="Armature", type="ARMATURE")
        cmod.object = puppet_arm
        collar_name = collar.name

    meta["attached_body"] = body_obj.name if body_obj else None
    meta["attached_armature"] = body_arm.name if body_arm else None
    meta["attached_head_bone"] = head_bone or None
    meta["neck_collar"] = collar_name
    puppet_arm[PUPPET_META_PROP] = json.dumps(meta)

    return {
        "puppet_armature": puppet_arm.name,
        "body_object": body_obj.name if body_obj else None,
        "body_armature": body_arm.name if body_arm else None,
        "head_bone": head_bone or None,
        "scale_applied": round(scale_f, 4),
        "neck_collar": collar_name,
    }
