# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Blender dispatch for ``product_viz_ops`` (Packaging Dieline Folding & Exploded Assembly Views)."""

from __future__ import annotations

import json
import time

import numpy as np

from ...v300_path_guard import require_read_path
from .._shared.fcurve_io import remove_fcurve, write_fcurve_samples
from .._shared.image_io import probe_image_header
from .._shared.validation import make_error_receipt, make_measured_receipt, validate_allowed_keys
from .dieline import (
    TEMPLATE_CATALOG,
    build_bottle_lathe_mesh_data,
    build_box_dieline_panels,
    build_pouch_mesh_data,
    compute_crease_fold_angle,
    compute_exploded_offsets,
)
from .spec import PRODUCT_VIZ_SCHEMA

DIELINE_META_PROP = "angelo_packaging_dieline_v1"
EXPLODE_META_PROP = "angelo_explode_orig_delta_v1"
_ALLOWED_PRODUCT_VIZ_KEYS = frozenset(PRODUCT_VIZ_SCHEMA["properties"].keys())


def _validate_artwork_path(p):
    """Pre-validate artwork_path BEFORE creating any scene objects so failures leave zero partial objects."""
    art = p.get("artwork_path")
    if not art:
        return None
    rp = require_read_path(art, forbid_symlinks=True)
    probe_image_header(rp)
    return rp


def _build_packaging_material(mat_name, p, validated_artwork=None):
    import bpy

    mat = bpy.data.materials.new(mat_name)
    if mat.node_tree is None:
        mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf is not None:
        bc = p.get("base_color") or [0.86, 0.78, 0.66]
        bsdf.inputs["Base Color"].default_value = (float(bc[0]), float(bc[1]), float(bc[2]), 1.0)
        bsdf.inputs["Metallic"].default_value = float(p.get("foil_metallic", 0.0))
        bsdf.inputs["Roughness"].default_value = float(p.get("spot_uv_roughness", 0.35))
        if validated_artwork is not None:
            tex = nt.nodes.new("ShaderNodeTexImage")
            tex.image = bpy.data.images.load(str(validated_artwork), check_existing=True)
            nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
    return mat


def _apply_packaging_material(obj, p, validated_artwork=None, *, label_slot_only=False):
    mat = _build_packaging_material(f"{obj.name}_LabelMat" if label_slot_only else f"{obj.name}_PackagingMat", p, validated_artwork)
    if label_slot_only and len(obj.data.materials) >= 2:
        obj.data.materials[1] = mat
    else:
        obj.data.materials.clear()
        obj.data.materials.append(mat)
    return mat


def _build_crease_rig_dieline(scene, name, template, inner_mm, board_mm, fold_val, p, validated_artwork=None):
    """Build rigid crease-bone armature + flat dieline mesh (print face -Z, unmirrored UVs) + inward Solidify."""
    import bpy

    panels = build_box_dieline_panels(template, inner_mm, board_mm)
    verts, faces, uvs_per_face, group_verts = [], [], [], {}
    all_x = [c for pn in panels for c in (pn["rect"][0], pn["rect"][2])]
    all_y = [c for pn in panels for c in (pn["rect"][1], pn["rect"][3])]
    min_x, max_x = min(all_x), max(all_x)
    min_y, max_y = min(all_y), max(all_y)
    span_x, span_y = max(1e-5, max_x - min_x), max(1e-5, max_y - min_y)

    for pn in panels:
        x0, y0, x1, y1 = pn["rect"]
        i0 = len(verts)
        verts.extend([[x0, y0, 0.0], [x1, y0, 0.0], [x1, y1, 0.0], [x0, y1, 0.0]])
        # Reverse winding so outward normal points -Z (the exterior print face when walls fold toward +Z!)
        # and Solidify offset=-1.0 grows along +Z (inward into box interior!).
        faces.append((i0, i0 + 3, i0 + 2, i0 + 1))
        # Viewed from exterior -Z (+Y up), left-to-right is +X -> -X, so flip U for unmirrored artwork!
        u_x0 = 1.0 - (x0 - min_x) / span_x
        u_x1 = 1.0 - (x1 - min_x) / span_x
        v_y0 = (y0 - min_y) / span_y
        v_y1 = (y1 - min_y) / span_y
        uvs_per_face.append([(u_x0, v_y0), (u_x0, v_y1), (u_x1, v_y1), (u_x1, v_y0)])
        group_verts[pn["id"]] = [i0, i0 + 1, i0 + 2, i0 + 3]

    me = bpy.data.meshes.new(f"{name}_Mesh")
    me.from_pydata(verts, [], faces)
    me.update()
    uv_lay = me.uv_layers.new(name="DielineUV")
    for fi, poly in enumerate(me.polygons):
        for k, li in enumerate(poly.loop_indices):
            uv_lay.data[li].uv = uvs_per_face[fi][k]

    mesh_obj = bpy.data.objects.new(name, me)
    scene.collection.objects.link(mesh_obj)
    for pid, vids in group_verts.items():
        vg = mesh_obj.vertex_groups.new(name=pid)
        vg.add(vids, 1.0, "REPLACE")

    arm_data = bpy.data.armatures.new(f"{name}_CreaseRig")
    arm_obj = bpy.data.objects.new(f"{name}_CreaseRig", arm_data)
    scene.collection.objects.link(arm_obj)

    # Guard mode switches with try/finally so prior active object, selection & mode are ALWAYS restored!
    vl = bpy.context.view_layer
    prev_act = vl.objects.active
    prev_mode = getattr(prev_act, "mode", "OBJECT") if prev_act is not None else "OBJECT"
    prev_sel = [o for o in vl.objects if o.select_get()]
    try:
        if prev_act is not None and prev_mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        for o in prev_sel:
            o.select_set(False)
        vl.objects.active = arm_obj
        arm_obj.select_set(True)
        bpy.ops.object.mode_set(mode="EDIT")
        ebones = {}
        for pn in panels:
            eb = arm_data.edit_bones.new(pn["id"])
            hx, hy = pn["hinge"]
            eb.head = (hx, hy, 0.0)
            eb.tail = (hx + 0.03, hy, 0.0) if pn["axis"] == "X" else (hx, hy + 0.03, 0.0)
            eb.use_connect = False
            ebones[pn["id"]] = eb
        for pn in panels:
            if pn["parent"] and pn["parent"] in ebones:
                ebones[pn["id"]].parent = ebones[pn["parent"]]
    finally:
        if getattr(arm_obj, "mode", "OBJECT") != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        arm_obj.select_set(False)
        for o in prev_sel:
            if o.name in scene.objects:
                o.select_set(True)
        if prev_act is not None and prev_act.name in scene.objects:
            vl.objects.active = prev_act
            if prev_mode != "OBJECT":
                try:
                    bpy.ops.object.mode_set(mode=prev_mode)
                except RuntimeError:
                    pass

    mesh_obj.parent = arm_obj
    arm_mod = mesh_obj.modifiers.new("Angelo_CreaseArmature", "ARMATURE")
    arm_mod.object = arm_obj
    sol_mod = mesh_obj.modifiers.new("Angelo_BoardThickness", "SOLIDIFY")
    sol_mod.thickness = float(board_mm) * 1e-3
    sol_mod.offset = -1.0  # Face normal is -Z -> offset=-1.0 grows along +Z (inward into box interior!)

    _apply_packaging_material(mesh_obj, p, validated_artwork=validated_artwork)
    meta = {
        "template": template,
        "kind": "RIGID_CREASE_RIG",
        "armature": arm_obj.name,
        "mesh": mesh_obj.name,
        "inner_mm": [float(v) for v in inner_mm],
        "board_mm": float(board_mm),
        "fold": float(fold_val),
        "panels": panels,
    }
    mesh_obj[DIELINE_META_PROP] = json.dumps(meta)
    arm_obj[DIELINE_META_PROP] = json.dumps(meta)

    _set_crease_rig_fold(
        arm_obj, panels, fold_val,
        animate=bool(p.get("animate_fold", False)),
        f0=int(p.get("frame_start", 1)),
        f1=int(p.get("frame_end", 48)),
    )
    return mesh_obj, arm_obj, meta


def _set_crease_rig_fold(arm_obj, panels, fold_val, *, animate=False, f0=1, f1=48):
    """Apply (or keyframe-animate via ChannelBag) rigid crease bone rotations; static fold removes prior fold F-Curves."""
    for pn in panels:
        pb = arm_obj.pose.bones.get(pn["id"])
        if pb is None:
            continue
        pb.rotation_mode = "XYZ"
        dp = f'pose.bones["{pn["id"]}"].rotation_euler'
        ang = compute_crease_fold_angle(fold_val, pn["t0"], pn["t1"], pn["deg"])
        pb.rotation_euler = (0.0, ang, 0.0)
        if animate and abs(float(pn["deg"])) > 1e-3:
            steps = 12
            target_u = max(0.0, min(1.0, float(fold_val))) if float(fold_val) > 1e-4 else 1.0
            pts = []
            for k in range(steps + 1):
                u = (float(k) / float(steps)) * target_u
                fr = float(f0) + (float(k) / float(steps)) * float(max(1, f1 - f0))
                pts.append((fr, compute_crease_fold_angle(u, pn["t0"], pn["t1"], pn["deg"])))
            write_fcurve_samples(
                arm_obj, dp, 1, pts,
                interpolation="BEZIER", action_name=f"{arm_obj.name}_Fold",
            )
        else:
            remove_fcurve(arm_obj, dp, 1)


def _world_bbox_center(obj):
    from mathutils import Vector

    if getattr(obj, "bound_box", None) and obj.type in {"MESH", "CURVE", "SURFACE", "FONT"}:
        bb = [obj.matrix_world @ Vector(c) for c in obj.bound_box]
        return sum(bb, Vector((0.0, 0.0, 0.0))) / float(len(bb))
    return obj.matrix_world.translation.copy()


def _world_delta_to_parent_local(obj, world_delta_vec):
    if obj.parent is None:
        return world_delta_vec.copy()
    inv3 = obj.parent.matrix_world.to_3x3().inverted_safe()
    return inv3 @ world_delta_vec


def apply_product_viz_ops(context, operation):
    """Execute ``product_viz_ops`` live."""
    import bpy
    from mathutils import Vector

    t0 = time.perf_counter()
    p = operation.get("parameters") or {}
    key_err = validate_allowed_keys(p, _ALLOWED_PRODUCT_VIZ_KEYS, "product_viz_ops")
    if key_err is not None:
        return key_err
    op = str(p.get("operation") or "LIST_TEMPLATES").upper()
    scene = context.scene

    if op == "LIST_TEMPLATES":
        return make_measured_receipt(
            "product_viz_ops", op,
            measured={"templates": TEMPLATE_CATALOG},
            scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "INSPECT":
        tname = p.get("target_object")
        obj = scene.objects.get(tname) if tname else getattr(context, "active_object", None)
        if obj is None:
            return make_measured_receipt(
                "product_viz_ops", op, measured={"configured": False},
                scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )
        raw = obj.get(DIELINE_META_PROP)
        meta = json.loads(raw) if isinstance(raw, str) and raw.startswith("{") else None
        return make_measured_receipt(
            "product_viz_ops", op,
            measured={"object": obj.name, "configured": meta is not None, "dieline": meta},
            scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "CREATE_DIELINE":
        tpl = str(p.get("template") or "FEFCO_0201_RSC").upper()
        info = TEMPLATE_CATALOG.get(tpl)
        if info is None:
            return make_error_receipt("product_viz_ops", "VALIDATION", f"Unknown packaging template: {tpl}", field="template")
        try:
            validated_artwork = _validate_artwork_path(p)
        except Exception as err:
            return make_error_receipt("product_viz_ops", "VALIDATION", str(err), field="artwork_path")

        name = str(p.get("name") or f"Angelo_{tpl}")
        inner_mm = p.get("inner_mm") or info["default_inner_mm"]
        board_mm = float(p.get("board_mm", info["default_board_mm"]))
        fold_val = max(0.0, min(1.0, float(p.get("fold", 0.0))))

        if info["kind"] == "RIGID_CREASE_RIG":
            mesh_obj, arm_obj, meta = _build_crease_rig_dieline(
                scene, name, tpl, inner_mm, board_mm, fold_val, p, validated_artwork=validated_artwork,
            )
            return make_measured_receipt(
                "product_viz_ops", op,
                measured={
                    "template": tpl, "object": mesh_obj.name, "armature": arm_obj.name,
                    "panel_count": len(meta["panels"]), "fold": fold_val, "board_mm": board_mm,
                },
                changed=[{"name": mesh_obj.name, "type": "MESH"}, {"name": arm_obj.name, "type": "ARMATURE"}],
                next_ops=[{"kind": "product_viz_ops", "operation": "SET_FOLD"}],
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        if info["kind"] == "PARAMETRIC_INFLATE":
            v0, f0_list, uvs = build_pouch_mesh_data(inner_mm, fold_inflate=0.0)
            v1, _, _ = build_pouch_mesh_data(inner_mm, fold_inflate=1.0)
            me = bpy.data.meshes.new(f"{name}_Mesh")
            me.from_pydata(v0, [], f0_list)
            me.update()
            uv_lay = me.uv_layers.new(name="DielineUV")
            for poly in me.polygons:
                for li in poly.loop_indices:
                    uv_lay.data[li].uv = uvs[me.loops[li].vertex_index]
            obj = bpy.data.objects.new(name, me)
            scene.collection.objects.link(obj)
            sk_b = obj.shape_key_add(name="Basis", from_mix=False)
            sk_b.value = 0.0
            sk_i = obj.shape_key_add(name="Inflate", from_mix=False)
            for idx, co in enumerate(v1):
                sk_i.data[idx].co = co
            sk_i.value = fold_val
            _apply_packaging_material(obj, p, validated_artwork=validated_artwork)
            meta = {"template": tpl, "kind": "PARAMETRIC_INFLATE", "mesh": obj.name, "inner_mm": [float(v) for v in inner_mm], "fold": fold_val}
            obj[DIELINE_META_PROP] = json.dumps(meta)
            return make_measured_receipt(
                "product_viz_ops", op,
                measured={"template": tpl, "object": obj.name, "fold": fold_val, "verts": len(me.vertices)},
                changed=[{"name": obj.name, "type": "MESH"}],
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        # BOTTLE_LATHE: seam-free per-loop UVs + dedicated Glass (slot 0) & Label (slot 1) materials!
        verts, faces, binfo = build_bottle_lathe_mesh_data(inner_mm)
        me = bpy.data.meshes.new(f"{name}_Mesh")
        me.from_pydata(verts, [], faces)
        me.update()
        uv_lay = me.uv_layers.new(name="LabelWrapUV")
        face_uvs = binfo.pop("face_uvs")
        label_faces = set(binfo.pop("label_face_indices"))
        for fi, poly in enumerate(me.polygons):
            fuv = face_uvs[fi]
            for k, li in enumerate(poly.loop_indices):
                uv_lay.data[li].uv = fuv[k]
            poly.material_index = 1 if fi in label_faces else 0

        obj = bpy.data.objects.new(name, me)
        scene.collection.objects.link(obj)
        glass_mat = bpy.data.materials.new(f"{name}_BottleGlass")
        if glass_mat.node_tree is None:
            glass_mat.use_nodes = True
        g_bsdf = next((n for n in glass_mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if g_bsdf is not None:
            g_bsdf.inputs["Base Color"].default_value = (0.94, 0.96, 0.98, 1.0)
            g_bsdf.inputs["Roughness"].default_value = 0.08
            if "Transmission Weight" in g_bsdf.inputs:
                g_bsdf.inputs["Transmission Weight"].default_value = 0.85
        label_mat = _build_packaging_material(f"{name}_LabelMat", p, validated_artwork=validated_artwork)
        obj.data.materials.append(glass_mat)
        obj.data.materials.append(label_mat)
        meta = {
            "template": tpl, "kind": "LATHE_LABEL", "mesh": obj.name,
            "inner_mm": [float(v) for v in inner_mm], **binfo,
        }
        obj[DIELINE_META_PROP] = json.dumps(meta)
        return make_measured_receipt(
            "product_viz_ops", op,
            measured={"template": tpl, "object": obj.name, **binfo},
            changed=[{"name": obj.name, "type": "MESH"}],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "SET_FOLD":
        tname = p.get("target_object")
        obj = scene.objects.get(tname) if tname else getattr(context, "active_object", None)
        if obj is None or DIELINE_META_PROP not in obj:
            return make_error_receipt("product_viz_ops", "NOT_FOUND", "Target packaging dieline object not found", field="target_object")
        meta = json.loads(obj[DIELINE_META_PROP])
        fold_val = max(0.0, min(1.0, float(p.get("fold", 1.0))))
        animate = bool(p.get("animate_fold", False))
        f0 = int(p.get("frame_start", 1))
        f1 = int(p.get("frame_end", 48))
        if meta.get("kind") == "RIGID_CREASE_RIG":
            arm_obj = scene.objects.get(meta["armature"])
            if arm_obj is None:
                return make_error_receipt("product_viz_ops", "NOT_FOUND", f"Crease rig '{meta['armature']}' not found")
            _set_crease_rig_fold(arm_obj, meta["panels"], fold_val, animate=animate, f0=f0, f1=f1)
            meta["fold"] = fold_val
            arm_obj[DIELINE_META_PROP] = json.dumps(meta)
            obj[DIELINE_META_PROP] = json.dumps(meta)
            return make_measured_receipt(
                "product_viz_ops", op,
                measured={"object": obj.name, "armature": arm_obj.name, "fold": fold_val, "animated": animate},
                changed=[{"name": arm_obj.name, "type": "ARMATURE"}],
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )
        if meta.get("kind") == "PARAMETRIC_INFLATE" and obj.data.shape_keys and "Inflate" in obj.data.shape_keys.key_blocks:
            sk_id = obj.data.shape_keys
            sk_id.key_blocks["Inflate"].value = fold_val
            dp = 'key_blocks["Inflate"].value'
            if animate:
                write_fcurve_samples(sk_id, dp, 0, [(float(f0), 0.0), (float(max(f0 + 1, f1)), fold_val)],
                                     interpolation="BEZIER", action_name=f"{obj.name}_Inflate")
            else:
                remove_fcurve(sk_id, dp, 0)
            meta["fold"] = fold_val
            obj[DIELINE_META_PROP] = json.dumps(meta)
            return make_measured_receipt(
                "product_viz_ops", op,
                measured={"object": obj.name, "fold": fold_val, "animated": animate},
                changed=[{"name": obj.name, "type": "MESH"}],
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )
        return make_error_receipt("product_viz_ops", "VALIDATION", f"Template kind {meta.get('kind')!r} does not support folding")

    if op == "APPLY_ARTWORK":
        tname = p.get("target_object")
        obj = scene.objects.get(tname) if tname else getattr(context, "active_object", None)
        if obj is None or obj.type != "MESH":
            return make_error_receipt("product_viz_ops", "MISSING_MESH", "Target packaging mesh not found", field="target_object")
        try:
            validated_artwork = _validate_artwork_path(p)
        except Exception as err:
            return make_error_receipt("product_viz_ops", "VALIDATION", str(err), field="artwork_path")
        raw = obj.get(DIELINE_META_PROP)
        meta = json.loads(raw) if isinstance(raw, str) and raw.startswith("{") else {}
        label_only = (meta.get("kind") == "LATHE_LABEL")
        mat = _apply_packaging_material(obj, p, validated_artwork=validated_artwork, label_slot_only=label_only)
        return make_measured_receipt(
            "product_viz_ops", op,
            measured={
                "object": obj.name, "material": mat.name, "label_slot_only": label_only,
                "foil_metallic": float(p.get("foil_metallic", 0.0)),
                "spot_uv_roughness": float(p.get("spot_uv_roughness", 0.12)),
            },
            changed=[{"name": obj.name, "type": "MESH"}],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op in {"EXPLODE", "RESET"}:
        names = list(p.get("target_objects") or [])
        if not names and p.get("target_object"):
            names = [p["target_object"]]
        if names:
            objs = [scene.objects[n] for n in names if n in scene.objects]
        elif op == "RESET":
            # Only touch objects that were actually exploded!
            objs = [o for o in scene.objects if EXPLODE_META_PROP in o]
        else:
            objs = [o for o in scene.objects if o.type == "MESH"]

        if op == "RESET":
            restored = []
            for o in objs:
                if EXPLODE_META_PROP not in o:
                    continue
                orig = json.loads(o[EXPLODE_META_PROP])
                o.delta_location = tuple(float(v) for v in orig)
                for ax in range(3):
                    remove_fcurve(o, "delta_location", ax)
                del o[EXPLODE_META_PROP]
                restored.append(o.name)
            return make_measured_receipt(
                "product_viz_ops", op,
                measured={"restored_objects": restored, "restored_count": len(restored)},
                scene_changed=bool(restored), undo_steps=1 if restored else 0,
                changed=[{"name": n, "type": "OBJECT"} for n in restored],
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        if not objs:
            return make_error_receipt("product_viz_ops", "MISSING_MESH", "No objects found for exploded assembly view")

        mode = str(p.get("explode_mode") or "RADIAL").upper()
        obj_set = set(objs)

        # Prevent double-moving children in non-hierarchical modes; compute tree depth in HIERARCHICAL mode!
        if mode != "HIERARCHICAL":
            filtered = []
            for o in objs:
                anc = o.parent
                has_anc_in_set = False
                while anc is not None:
                    if anc in obj_set:
                        has_anc_in_set = True
                        break
                    anc = anc.parent
                if not has_anc_in_set:
                    filtered.append(o)
            objs = filtered or objs
            depths = [0] * len(objs)
        else:
            depths = []
            for o in objs:
                d = 0
                anc = o.parent
                while anc is not None:
                    if anc in obj_set:
                        d += 1
                    anc = anc.parent
                depths.append(d)

        centers = np.array([tuple(_world_bbox_center(o)) for o in objs], dtype=np.float64)
        world_offsets = compute_exploded_offsets(
            centers,
            mode=mode,
            distance_m=float(p.get("explode_distance_m", 0.35)),
            factor=float(p.get("explode", 1.0)),
            depths=depths,
        )
        world_map = {objs[i]: Vector(tuple(world_offsets[i])) for i in range(len(objs))}

        f0 = int(p.get("frame_start", 1))
        f1 = max(f0 + 1, int(p.get("frame_end", 48)))
        anim = bool(p.get("animate_explode", True))
        moved = []
        for idx, o in enumerate(objs):
            if EXPLODE_META_PROP not in o:
                o[EXPLODE_META_PROP] = json.dumps([float(v) for v in o.delta_location])
            orig_d = json.loads(o[EXPLODE_META_PROP])
            # For HIERARCHICAL children whose parent is also moving, apply only incremental world offset relative to parent
            net_world = world_map[o].copy()
            anc = o.parent
            while anc is not None:
                if anc in world_map:
                    net_world -= world_map[anc]
                    break
                anc = anc.parent
            local_off = _world_delta_to_parent_local(o, net_world)
            tgt_d = [orig_d[ax] + float(local_off[ax]) for ax in range(3)]
            o.delta_location = tuple(tgt_d)
            if anim:
                for ax in range(3):
                    write_fcurve_samples(
                        o, "delta_location", ax,
                        [(f0, orig_d[ax]), (f1, tgt_d[ax])],
                        interpolation="BEZIER", action_name=f"{o.name}_Explode",
                    )
            else:
                for ax in range(3):
                    remove_fcurve(o, "delta_location", ax)
            moved.append({"object": o.name, "depth": depths[idx], "delta_location": [round(v, 5) for v in tgt_d]})

        return make_measured_receipt(
            "product_viz_ops", op,
            measured={"mode": mode, "animated": anim, "parts": moved, "part_count": len(moved)},
            changed=[{"name": o.name, "type": o.type} for o in objs],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    return make_error_receipt("product_viz_ops", "UNSUPPORTED_OP", f"Unknown product_viz_ops op: {op}", field="operation")
