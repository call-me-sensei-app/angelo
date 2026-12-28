# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender operators & scene-program kernels for Google GNM v4.0 & CC0 Realistic Human Head Studio."""

import json
import math
from pathlib import Path
import time

import bmesh
import bpy
from mathutils import Matrix, Vector
import numpy as np

from ...action_budget import _update_stage
from ...ui_shell.receipts import make_error_receipt, make_success_receipt
from .materials import (
    PRESET_SKIN_TONES,
    build_unified_gnm_materials,
    ensure_eyeball_complete_material,
    ensure_gums_material,
    ensure_iris_material,
    ensure_sclera_material,
    ensure_skin_material,
    ensure_teeth_material,
    ensure_tongue_material,
    paint_anatomical_skin_tint,
)
from .body_model import (
    build_gnm_body_data,
    resolve_gnm_body_pack_status,
)
from .body_rig import (
    GNM_BODY_META_PROP,
    apply_gnm_body_materials,
    materialize_gnm_body,
    refit_gnm_body_armature,
)
from .model import (
    UDIM_TILES,
    apply_gnm_identity_params,
    build_gnm_head_data,
    clear_gnm_caches,
    compute_openxr68_deltas,
    derive_arkit52_deltas,
    download_gnm_pack,
    merge_gnm_params,
    resolve_gnm_pack_status,
    solve_photo_identity_gauss_newton,
)
from .openxr_bridge import (
    ARKIT_52_EXPRESSIONS,
    OPENXR_68_EXPRESSIONS,
    arkit52_to_openxr68,
    normalize_openxr_name,
    openxr68_to_arkit52,
)

GNM_META_PROP = "angelo_gnm_head_v1"

# Cache of bundled CC0 head_animation_realistic base mesh data (avoid reloading .blend on every slider tweak)
_CC0_HEAD_CACHE = {}
_LOAD_HANDLER_REGISTERED = False


def _ensure_load_pre_cache_clear():
    global _LOAD_HANDLER_REGISTERED
    if _LOAD_HANDLER_REGISTERED:
        return
    handlers = getattr(getattr(bpy, "app", None), "handlers", None)
    load_pre = getattr(handlers, "load_pre", None)
    if load_pre is not None and clear_gnm_caches not in load_pre:
        load_pre.append(clear_gnm_caches)
        _LOAD_HANDLER_REGISTERED = True


def _refuse_if_linked(obj, field: str):
    if obj is None:
        return None
    if getattr(obj, "library", None) is not None or (
        getattr(obj, "data", None) is not None and getattr(obj.data, "library", None) is not None
    ):
        return make_error_receipt(
            "gnm_head_studio", "READ_ONLY",
            f"Object '{obj.name}' is linked from a read-only library and cannot be modified.",
            field=field,
        )
    if getattr(obj, "override_library", None) is not None and not getattr(obj, "is_editable", True):
        return make_error_receipt(
            "gnm_head_studio", "READ_ONLY",
            f"Object '{obj.name}' is a non-editable library override.",
            field=field,
        )
    return None


def _maybe_update_stage(context):
    if hasattr(context, "track_id") or getattr(context, "is_live_card", False):
        _update_stage(context)
    elif hasattr(context, "view_layer") and context.view_layer is not None:
        context.view_layer.update()


def _attach_submesh_parent(ob, center, head_obj, arm_obj=None, bone_name=None):
    """Parent a head submesh directly to its driving armature bone (when rigged) at its exact anatomical position."""
    if arm_obj is not None and bone_name and bone_name in arm_obj.data.bones:
        bone = arm_obj.data.bones[bone_name]
        ob.parent = arm_obj
        ob.parent_type = "BONE"
        ob.parent_bone = bone_name
        # Blender BONE parenting places the child space at the bone's TAIL (matrix_local @ Translation(0, length, 0)).
        bone_tail_mat = bone.matrix_local @ Matrix.Translation((0.0, float(bone.length), 0.0))
        ob.matrix_parent_inverse = (arm_obj.matrix_world @ bone_tail_mat).inverted()
        ob.location = Vector(center)
    else:
        ob.parent = head_obj
        ob.location = Vector(center)


def _resolve_cc0_head_blend_path():
    """Locate Angelo's bundled CC0 Blender Studio ``head_animation_realistic.blend`` cross-platform."""
    from ... import human_base_meshes

    candidates = []
    try:
        folder = bpy.utils.system_resource("SCRIPTS", path=human_base_meshes.RELATIVE)
        if folder:
            candidates.append(Path(folder) / "head_animation_realistic.blend")
    except Exception:
        pass
    candidates.append(human_base_meshes.FOLDER / "head_animation_realistic.blend")
    for p in candidates:
        if p.is_file() and p.stat().st_size > 100_000:
            return p
    return None


def _load_cc0_realistic_head_template():
    """Extract clean metric-space head + sclera + iris meshes from bundled CC0 ``head_animation_realistic.blend``."""
    blend_path = _resolve_cc0_head_blend_path()
    if blend_path is None:
        return None
    key = str(blend_path.resolve())
    if key in _CC0_HEAD_CACHE:
        return _CC0_HEAD_CACHE[key]

    loaded_objs = []
    try:
        with bpy.data.libraries.load(str(blend_path), link=False) as (src, dst):
            dst.objects = [n for n in src.objects if n.startswith("GEO-head_animation_realistic")]
        loaded_objs = [o for o in dst.objects if o is not None]
        if not loaded_objs:
            return None

        # Temporarily link into a scratch collection to evaluate exact parent-chain world matrices
        tmp_col = bpy.data.collections.new("_angelo_gnm_cc0_tmp")
        bpy.context.scene.collection.children.link(tmp_col)
        for o in loaded_objs:
            tmp_col.objects.link(o)
        if hasattr(bpy.context, "view_layer") and bpy.context.view_layer is not None:
            bpy.context.view_layer.update()

        head_src = next((o for o in loaded_objs if o.name.startswith("GEO-head_animation_realistic") and "." not in o.name.split("GEO-head_animation_realistic", 1)[1]), None)
        if head_src is None or head_src.type != "MESH":
            return None

        def _extract_mesh_world(o):
            me = o.data
            mw = np.array(o.matrix_world, dtype=np.float32)
            nv = len(me.vertices)
            co = np.empty((nv, 3), dtype=np.float32)
            me.vertices.foreach_get("co", co.ravel())
            wco = co @ mw[:3, :3].T + mw[:3, 3]
            faces = [tuple(int(vi) for vi in poly.vertices) for poly in me.polygons]
            uv_data = None
            if me.uv_layers:
                uv_lay = me.uv_layers.active or me.uv_layers[0]
                nl = len(me.loops)
                uv_flat = np.empty(nl * 2, dtype=np.float32)
                uv_lay.data.foreach_get("uv", uv_flat)
                uv_data = uv_flat.reshape(nl, 2)
            return wco, faces, uv_data

        h_verts, h_faces, h_loop_uvs = _extract_mesh_world(head_src)
        z_min = float(h_verts[:, 2].min())
        neck_ring = [int(i) for i in np.nonzero(h_verts[:, 2] <= z_min + 0.012)[0]]

        parts = {}
        for suffix in ("sclera.L", "sclera.R", "iris.L", "iris.R"):
            po = next((o for o in loaded_objs if suffix in o.name), None)
            if po is not None and po.type == "MESH":
                pv, pf, puv = _extract_mesh_world(po)
                ctr = (pv.min(axis=0) + pv.max(axis=0)) * 0.5
                parts[suffix] = {"verts_local": pv - ctr[None, :], "center": ctr.astype(np.float32), "faces": pf, "loop_uvs": puv}

        out = {
            "verts": h_verts,
            "faces": h_faces,
            "loop_uvs": h_loop_uvs,
            "neck_ring": neck_ring,
            "parts": parts,
        }
        _CC0_HEAD_CACHE[key] = out
        return out
    except Exception:
        return None
    finally:
        # Cleanly unlink and purge temporary loaded datablocks so the user's scene stays spotless
        tmp_col = bpy.data.collections.get("_angelo_gnm_cc0_tmp")
        if tmp_col is not None:
            try:
                bpy.context.scene.collection.children.unlink(tmp_col)
            except Exception:
                pass
            bpy.data.collections.remove(tmp_col)
        for o in loaded_objs:
            me = o.data if (o and o.type == "MESH") else None
            if o and o.name in bpy.data.objects:
                bpy.data.objects.remove(o, do_unlink=True)
            if me and me.users == 0:
                bpy.data.meshes.remove(me)


def _make_part_from_arrays(scene, name, verts_local, faces, loop_uvs, center, mat, head_obj, arm_obj=None, bone_name=None):
    me = bpy.data.meshes.new(f"{name}_Mesh")
    me.from_pydata(verts_local.tolist(), [], faces)
    me.update()
    if loop_uvs is not None and len(loop_uvs) == len(me.loops):
        uv_layer = me.uv_layers.new(name="UVMap")
        uv_layer.data.foreach_set("uv", loop_uvs.ravel())
    for poly in me.polygons:
        poly.use_smooth = True
    me.materials.append(mat)
    ob = bpy.data.objects.new(name, me)
    scene.collection.objects.link(ob)
    _attach_submesh_parent(ob, center, head_obj, arm_obj=arm_obj, bone_name=bone_name)
    return ob


def _make_uv_sphere(scene, name, center, radius, mat, parent, udim_offset=1.0, arm_obj=None, bone_name=None):
    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=20, v_segments=14, radius=float(radius))
    uv_lay = bm.loops.layers.uv.verify()
    for f in bm.faces:
        for lp in f.loops:
            co = lp.vert.co
            u = 0.5 + math.atan2(co.x, -co.y) / (2.0 * math.pi)
            v = 0.5 + math.asin(max(-1.0, min(1.0, co.z / max(1e-5, float(radius))))) / math.pi
            lp[uv_lay].uv = (udim_offset + u, v)
    me = bpy.data.meshes.new(f"{name}_Mesh")
    bm.to_mesh(me)
    bm.free()
    for poly in me.polygons:
        poly.use_smooth = True
    me.materials.append(mat)
    ob = bpy.data.objects.new(name, me)
    scene.collection.objects.link(ob)
    _attach_submesh_parent(ob, center, parent, arm_obj=arm_obj, bone_name=bone_name)
    return ob


def _make_oral_part(scene, name, center, scale_xyz, mat, parent, udim_offset=2.0, arm_obj=None, bone_name=None):
    bm = bmesh.new()
    bmesh.ops.create_icosphere(bm, subdivisions=2, radius=1.0)
    uv_lay = bm.loops.layers.uv.verify()
    for v in bm.verts:
        v.co.x *= scale_xyz[0]
        v.co.y *= scale_xyz[1]
        v.co.z *= scale_xyz[2]
    for f in bm.faces:
        for lp in f.loops:
            lp[uv_lay].uv = (udim_offset + 0.5, 0.5)
    me = bpy.data.meshes.new(f"{name}_Mesh")
    bm.to_mesh(me)
    bm.free()
    for poly in me.polygons:
        poly.use_smooth = True
    me.materials.append(mat)
    ob = bpy.data.objects.new(name, me)
    scene.collection.objects.link(ob)
    _attach_submesh_parent(ob, center, parent, arm_obj=arm_obj, bone_name=bone_name)
    return ob


def _build_head_armature(
    scene, name, head_obj, *, eye_yaw=0.0, eye_pitch=0.0,
    joint_positions=None, joint_names=None, skinning_weights=None,
    eye_l_pos=(0.032, -0.080, 0.072), eye_r_pos=(-0.032, -0.080, 0.072),
):
    arm_data = bpy.data.armatures.new(f"{name}_RigData")
    arm_obj = bpy.data.objects.new(f"{name}_Rig", arm_data)
    scene.collection.objects.link(arm_obj)

    # Resolve joint locations from Google GNM v4.0 exact template joints when available
    jmap = {}
    if joint_positions is not None and joint_names:
        for jn, jp in zip(joint_names, joint_positions):
            jmap[str(jn).lower()] = tuple(float(c) for c in jp)

    neck_h = jmap.get("neck", (0.0, 0.010, -0.105))
    head_h = jmap.get("head", (0.0, -0.015, -0.025))
    el_h = jmap.get("left_eye", tuple(float(c) for c in eye_l_pos))
    er_h = jmap.get("right_eye", tuple(float(c) for c in eye_r_pos))

    try:
        prev_act = bpy.context.view_layer.objects.active
        bpy.context.view_layer.objects.active = arm_obj
        bpy.ops.object.mode_set(mode="EDIT")
        eb = arm_data.edit_bones
        b_neck = eb.new("Neck")
        b_neck.head = neck_h
        b_neck.tail = head_h
        b_head = eb.new("Head")
        b_head.head = head_h
        b_head.tail = (head_h[0], head_h[1], head_h[2] + 0.13)
        b_head.parent = b_neck
        b_jaw = eb.new("Jaw")
        b_jaw.head = (0.0, head_h[1] - 0.012, head_h[2] + 0.015)
        b_jaw.tail = (0.0, head_h[1] - 0.062, head_h[2] - 0.018)
        b_jaw.parent = b_head
        b_el = eb.new("Eye.L")
        b_el.head = el_h
        b_el.tail = (el_h[0], el_h[1] - 0.010, el_h[2])
        b_el.parent = b_head
        b_er = eb.new("Eye.R")
        b_er.head = er_h
        b_er.tail = (er_h[0], er_h[1] - 0.010, er_h[2])
        b_er.parent = b_head
        b_tg = eb.new("Tongue")
        b_tg.head = (0.0, head_h[1] - 0.035, head_h[2] + 0.010)
        b_tg.tail = (0.0, head_h[1] - 0.062, head_h[2] + 0.010)
        b_tg.parent = b_jaw
        bpy.ops.object.mode_set(mode="OBJECT")
        arm_data.display_type = "STICK"
        bpy.context.view_layer.objects.active = prev_act
        for bname in ("Eye.L", "Eye.R"):
            pb = arm_obj.pose.bones.get(bname)
            if pb is not None:
                pb.rotation_mode = "XYZ"
                pb.rotation_euler = (math.radians(eye_pitch), 0.0, math.radians(eye_yaw))
    except Exception:
        pass

    head_obj.parent = arm_obj
    if head_obj.type == "MESH" and len(head_obj.data.vertices) > 0:
        if skinning_weights is not None and joint_names and skinning_weights.shape[1] == len(head_obj.data.vertices):
            # Use Google GNM v4.0's EXACT per-vertex LBS skinning weights (4 joints: neck, head, left_eye, right_eye)!
            bone_alias = {"neck": "Neck", "head": "Head", "left_eye": "Eye.L", "right_eye": "Eye.R"}
            for ji, jn in enumerate(joint_names):
                bname = bone_alias.get(str(jn).lower(), str(jn))
                vg = head_obj.vertex_groups.get(bname) or head_obj.vertex_groups.new(name=bname)
                w_row = skinning_weights[ji]
                nz = np.nonzero(w_row > 1e-4)[0]
                for vi in nz:
                    vg.add([int(vi)], float(w_row[vi]), "REPLACE")
        else:
            vg_neck = head_obj.vertex_groups.get("Neck") or head_obj.vertex_groups.new(name="Neck")
            vg_head = head_obj.vertex_groups.get("Head") or head_obj.vertex_groups.new(name="Head")
            vg_jaw = head_obj.vertex_groups.get("Jaw") or head_obj.vertex_groups.new(name="Jaw")
            for v in head_obj.data.vertices:
                x, y, z = float(v.co.x), float(v.co.y), float(v.co.z)
                if z < -0.055:
                    w_neck = min(1.0, max(0.0, (-0.055 - z) / 0.06))
                    vg_neck.add([v.index], w_neck, "REPLACE")
                    if w_neck < 1.0:
                        vg_head.add([v.index], 1.0 - w_neck, "REPLACE")
                elif z < 0.005 and y < -0.020 and abs(x) < 0.065:
                    w_jaw = min(1.0, max(0.0, (0.005 - z) / 0.055))
                    vg_jaw.add([v.index], w_jaw, "REPLACE")
                    if w_jaw < 1.0:
                        vg_head.add([v.index], 1.0 - w_jaw, "REPLACE")
                else:
                    vg_head.add([v.index], 1.0, "REPLACE")
        amod = head_obj.modifiers.get("GNM_Armature") or head_obj.modifiers.new("GNM_Armature", "ARMATURE")
        amod.object = arm_obj
    return arm_obj


def _install_shape_keys(head_obj, verts, oxr_deltas, ark_deltas, std):
    """Install Basis + OpenXR 68 / ARKit 52 shape keys initialized cleanly at 0.0 weight."""
    std = str(std or "BOTH").upper()
    head_obj["angelo_gnm_shape_standard"] = std
    head_obj["angelo_gnm_active_standard"] = "ARKIT_52" if std == "ARKIT_52" else "OPENXR_68"
    basis = head_obj.shape_key_add(name="Basis", from_mix=False)
    basis.value = 0.0
    installed_oxr = 0
    installed_ark = 0
    if std in {"OPENXR_68", "BOTH"}:
        for ename in OPENXR_68_EXPRESSIONS:
            sk = head_obj.shape_key_add(name=ename, from_mix=False)
            coords = (verts + oxr_deltas[ename]).astype(np.float32).ravel()
            sk.data.foreach_set("co", coords)
            sk.value = 0.0
            installed_oxr += 1
    if std in {"ARKIT_52", "BOTH"}:
        for aname in ARKIT_52_EXPRESSIONS:
            sk = head_obj.shape_key_add(name=aname, from_mix=False)
            coords = (verts + ark_deltas[aname]).astype(np.float32).ravel()
            sk.data.foreach_set("co", coords)
            sk.value = 0.0
            if std == "BOTH":
                sk.mute = True
            installed_ark += 1
    head_obj.active_shape_key_index = 0
    return installed_oxr, installed_ark


def materialize_gnm_head(scene, p):
    """Create a realistic human head using Google GNM v4.0 (17.8K scan) or bundled CC0 Realistic Head."""
    head_name = str(p.get("head_name") or "Angelo_GNM_Head")
    std = str(p.get("shape_standard") or "BOTH").upper()
    data = build_gnm_head_data(p, pack_path=p.get("pack_path"))

    # --- TIER 1: Official Google GNM v4.0 Apache-2.0 Pack (17,821 verts, 17,662 quads, real 68 OpenXR scans) ---
    if data.get("schema") == "GOOGLE_GNM_V4":
        verts = data["verts"]
        faces = data["faces"]
        me = bpy.data.meshes.new(f"{head_name}_Mesh")
        me.from_pydata(verts.tolist(), [], faces)
        me.update()

        # Preserve Google GNM's exact native outward winding (never invert inner nostrils/mouth/eyelids!)
        for poly in me.polygons:
            poly.use_smooth = True

        # Assign exact per-quad UDIM 1001-1007 UVs from Google's quad_uvs + UDIM tile map
        quad_uvs_udim = data.get("quad_uvs_udim")
        uv_layer = me.uv_layers.new(name="UVMap")
        if quad_uvs_udim is not None and len(quad_uvs_udim) == len(me.polygons):
            uv_layer.data.foreach_set("uv", quad_uvs_udim.reshape(-1, 2).ravel())
        else:
            uvs = data["uvs"]
            for poly in me.polygons:
                for li in poly.loop_indices:
                    vi = me.loops[li].vertex_index
                    uv_layer.data[li].uv = (float(uvs[vi, 0]), float(uvs[vi, 1]))

        # Assign all 8 photorealistic materials (Skin, Sclera, Iris, Pupil, Cornea, Teeth, Gums, Tongue)
        mats = build_unified_gnm_materials(preset=data["preset"])
        for m in mats:
            me.materials.append(m)
        quad_mat_ids = data.get("quad_mat_ids")
        if quad_mat_ids is not None and len(quad_mat_ids) == len(me.polygons):
            me.polygons.foreach_set("material_index", quad_mat_ids.astype(np.int32))

        # Paint lifelike anatomical complexion (warm skin, rosy lips, cheek warmth, natural brows, eye depth)
        paint_anatomical_skin_tint(me, verts, preset=data["preset"], vgroups=data.get("vgroups"))

        head_obj = bpy.data.objects.new(head_name, me)
        scene.collection.objects.link(head_obj)
        head_obj[GNM_META_PROP] = json.dumps({
            "tier": "EXTERNAL_NPZ_PACK",
            "schema": "GOOGLE_GNM_V4",
            "preset": data["preset"],
            "params": data["params"],
            "neck_ring": data["neck_ring"],
            "udim_tiles": data["udim_tiles"],
        })

        installed_oxr, installed_ark = _install_shape_keys(
            head_obj, verts, data["openxr68_deltas"], data["arkit52_deltas"], std,
        )

        arm_obj = None
        arm_name = None
        if bool(p.get("include_armature", True)):
            arm_obj = _build_head_armature(
                scene, head_name, head_obj,
                eye_yaw=float(p.get("eye_yaw_deg", 0.0)),
                eye_pitch=float(p.get("eye_pitch_deg", 0.0)),
                joint_positions=data.get("joint_positions"),
                joint_names=data.get("joint_names"),
                skinning_weights=data.get("skinning_weights"),
            )
            arm_name = arm_obj.name

        return {
            "head_name": head_obj.name,
            "tier": "EXTERNAL_NPZ_PACK",
            "schema": "GOOGLE_GNM_V4",
            "preset": data["preset"],
            "vertex_count": len(verts),
            "quad_count": len(faces),
            "openxr68_keys": installed_oxr,
            "arkit52_keys": installed_ark,
            "submeshes": ["Skin_UDIM1001", "Eyes_Sclera_Iris_Pupil_Cornea", "Teeth_Upper_Lower", "Gums_OralCavity", "Tongue"],
            "armature": arm_name,
            "udim_tiles": list(data["udim_tiles"].keys()),
        }

    # --- TIER 2: Built-in Bundled CC0 Realistic Human Head (offline zero-download default!) ---
    cc0 = _load_cc0_realistic_head_template() if data.get("tier") != "EXTERNAL_NPZ_PACK" else None
    if cc0 is not None:
        preset, merged = merge_gnm_params(p)
        verts = apply_gnm_identity_params(cc0["verts"], merged)
        oxr_deltas = compute_openxr68_deltas(verts, eye_z=0.072, mouth_z=-0.007, brow_z=0.096)
        ark_deltas = derive_arkit52_deltas(oxr_deltas, verts)

        me = bpy.data.meshes.new(f"{head_name}_Mesh")
        me.from_pydata(verts.tolist(), [], cc0["faces"])
        me.update()
        if cc0["loop_uvs"] is not None and len(cc0["loop_uvs"]) == len(me.loops):
            uv_layer = me.uv_layers.new(name="UVMap")
            uv_layer.data.foreach_set("uv", cc0["loop_uvs"].ravel())
        for poly in me.polygons:
            poly.use_smooth = True

        base_rgb = PRESET_SKIN_TONES.get(preset, PRESET_SKIN_TONES["NEUTRAL_ADULT"])
        mat_skin = ensure_skin_material(base_color=base_rgb)
        me.materials.append(mat_skin)
        paint_anatomical_skin_tint(me, verts, preset=preset, vgroups=None)

        head_obj = bpy.data.objects.new(head_name, me)
        scene.collection.objects.link(head_obj)
        head_obj[GNM_META_PROP] = json.dumps({
            "tier": "BUILTIN_CC0_REALISTIC_HEAD",
            "schema": "CC0_HEAD_ANIMATION_REALISTIC",
            "preset": preset,
            "params": merged,
            "neck_ring": cc0["neck_ring"],
            "udim_tiles": dict(UDIM_TILES),
        })

        # Smooth Subdivision Surface (level 1 -> ~12,936 quads) for crisp silhouette & photoreal shading
        sub = head_obj.modifiers.new("Subsurf", "SUBSURF")
        sub.levels = 1
        sub.render_levels = 2

        installed_oxr, installed_ark = _install_shape_keys(head_obj, verts, oxr_deltas, ark_deltas, std)

        parts = cc0.get("parts") or {}
        el_ctr = parts["sclera.L"]["center"] if "sclera.L" in parts else np.array([0.0322, -0.0800, 0.0722], dtype=np.float32)
        er_ctr = parts["sclera.R"]["center"] if "sclera.R" in parts else np.array([-0.0324, -0.0800, 0.0722], dtype=np.float32)

        arm_obj = None
        arm_name = None
        if bool(p.get("include_armature", True)):
            arm_obj = _build_head_armature(
                scene, head_name, head_obj,
                eye_yaw=float(p.get("eye_yaw_deg", 0.0)),
                eye_pitch=float(p.get("eye_pitch_deg", 0.0)),
                eye_l_pos=el_ctr,
                eye_r_pos=er_ctr,
            )
            arm_name = arm_obj.name

        submeshes = []
        if bool(p.get("include_submeshes", True)):
            hw_s = 1.0 + 0.10 * float(merged.get("head_width", 0.0)) + 0.035 * float(merged.get("gender_spectrum", 0.0))
            iris_hue = "BLUE" if preset == "YOUNG_FEMININE" else ("BROWN" if preset == "MATURE_MASCULINE" else "HAZEL")
            mat_eyeball = ensure_eyeball_complete_material(iris_hue=iris_hue)
            for key, nm, bone in (
                ("sclera.L", f"{head_name}_Eye_L", "Eye.L"),
                ("sclera.R", f"{head_name}_Eye_R", "Eye.R"),
            ):
                if key in parts:
                    pd = parts[key]
                    c = pd["center"].copy()
                    c[0] *= hw_s
                    ob = _make_part_from_arrays(
                        scene, nm, pd["verts_local"], pd["faces"], pd["loop_uvs"], c, mat_eyeball, head_obj,
                        arm_obj=arm_obj, bone_name=bone,
                    )
                    submeshes.append(ob.name)

        return {
            "head_name": head_obj.name,
            "tier": "BUILTIN_CC0_REALISTIC_HEAD",
            "schema": "CC0_HEAD_ANIMATION_REALISTIC",
            "preset": preset,
            "vertex_count": len(verts),
            "quad_count": len(cc0["faces"]),
            "openxr68_keys": installed_oxr,
            "arkit52_keys": installed_ark,
            "submeshes": submeshes,
            "armature": arm_name,
            "udim_tiles": list(UDIM_TILES.keys()),
        }

    # --- TIER 3: Legacy / custom .npz or pure-NumPy fallback ---
    verts = data["verts"]
    faces = data["faces"]
    uvs = data["uvs"]

    me = bpy.data.meshes.new(f"{head_name}_Mesh")
    me.from_pydata(verts.tolist(), [], faces)
    bm_fix = bmesh.new()
    bm_fix.from_mesh(me)
    bmesh.ops.recalc_face_normals(bm_fix, faces=bm_fix.faces)
    bm_fix.to_mesh(me)
    bm_fix.free()
    me.update()
    uv_layer = me.uv_layers.new(name="UVMap")
    for poly in me.polygons:
        for li in poly.loop_indices:
            vi = me.loops[li].vertex_index
            uv_layer.data[li].uv = (float(uvs[vi, 0]), float(uvs[vi, 1]))
    for poly in me.polygons:
        poly.use_smooth = True

    mat_skin = ensure_skin_material()
    me.materials.append(mat_skin)
    paint_anatomical_skin_tint(me, verts, preset=data["preset"], vgroups=None)

    head_obj = bpy.data.objects.new(head_name, me)
    scene.collection.objects.link(head_obj)
    head_obj[GNM_META_PROP] = json.dumps({
        "tier": data["tier"],
        "schema": data.get("schema", "NUMPY_FALLBACK"),
        "preset": data["preset"],
        "params": data["params"],
        "neck_ring": data["neck_ring"],
        "udim_tiles": data["udim_tiles"],
    })

    installed_oxr, installed_ark = _install_shape_keys(
        head_obj, verts, data["openxr68_deltas"], data["arkit52_deltas"], std,
    )

    arm_obj = None
    arm_name = None
    if bool(p.get("include_armature", True)):
        arm_obj = _build_head_armature(
            scene, head_name, head_obj,
            eye_yaw=float(p.get("eye_yaw_deg", 0.0)),
            eye_pitch=float(p.get("eye_pitch_deg", 0.0)),
            eye_l_pos=(0.032, -0.072, 0.052),
            eye_r_pos=(-0.032, -0.072, 0.052),
        )
        arm_name = arm_obj.name

    submeshes = []
    if bool(p.get("include_submeshes", True)):
        hw_s = 1.0 + 0.08 * float(data["params"].get("head_width", 0.0))
        mat_eye = ensure_iris_material()
        mat_teeth = ensure_teeth_material()
        mat_gums = ensure_gums_material()
        mat_tongue = ensure_tongue_material()
        submeshes.extend([
            _make_uv_sphere(scene, f"{head_name}_Eye_L", (0.032 * hw_s, -0.072, 0.052), 0.012, mat_eye, head_obj, udim_offset=1.0, arm_obj=arm_obj, bone_name="Eye.L").name,
            _make_uv_sphere(scene, f"{head_name}_Eye_R", (-0.032 * hw_s, -0.072, 0.052), 0.012, mat_eye, head_obj, udim_offset=1.0, arm_obj=arm_obj, bone_name="Eye.R").name,
            _make_oral_part(scene, f"{head_name}_Teeth_Upper", (0.0, -0.058, 0.002), (0.025, 0.018, 0.007), mat_teeth, head_obj, udim_offset=2.0, arm_obj=arm_obj, bone_name="Head").name,
            _make_oral_part(scene, f"{head_name}_Teeth_Lower", (0.0, -0.056, -0.010), (0.023, 0.016, 0.006), mat_teeth, head_obj, udim_offset=2.0, arm_obj=arm_obj, bone_name="Jaw").name,
            _make_oral_part(scene, f"{head_name}_Gums", (0.0, -0.052, -0.004), (0.027, 0.020, 0.013), mat_gums, head_obj, udim_offset=3.0, arm_obj=arm_obj, bone_name="Jaw").name,
            _make_oral_part(scene, f"{head_name}_Tongue", (0.0, -0.048, -0.008), (0.018, 0.024, 0.006), mat_tongue, head_obj, udim_offset=4.0, arm_obj=arm_obj, bone_name="Tongue").name,
        ])

    return {
        "head_name": head_obj.name,
        "tier": data["tier"],
        "schema": data.get("schema", "NUMPY_FALLBACK"),
        "preset": data["preset"],
        "vertex_count": len(verts),
        "quad_count": len(faces),
        "openxr68_keys": installed_oxr,
        "arkit52_keys": installed_ark,
        "submeshes": submeshes,
        "armature": arm_name,
        "udim_tiles": list(data["udim_tiles"].keys()),
    }


def _sync_standard_mute_state(obj, active_standard):
    """Ensure only one shape-key standard evaluates on the mesh at a time (prevents 200% double displacement)."""
    sk = getattr(obj.data, "shape_keys", None)
    if sk is None or not sk.key_blocks:
        return
    kb = sk.key_blocks
    has_oxr = any(k in kb for k in OPENXR_68_EXPRESSIONS)
    has_ark = any(k in kb for k in ARKIT_52_EXPRESSIONS)
    if not (has_oxr and has_ark):
        return
    act = str(active_standard or "OPENXR_68").upper()
    for k in OPENXR_68_EXPRESSIONS:
        if k in kb:
            kb[k].mute = (act == "ARKIT_52")
    for k in ARKIT_52_EXPRESSIONS:
        if k in kb:
            kb[k].mute = (act != "ARKIT_52")
    obj["angelo_gnm_active_standard"] = act


def _bridge_object_shape_keys(obj, direction="OPENXR_TO_ARKIT"):
    """Synchronize live Shape Key values between OpenXR 68 and ARKit 52 on ``obj`` without double displacement."""
    sk = getattr(obj.data, "shape_keys", None)
    if sk is None or not sk.key_blocks:
        return {"updated": 0, "direction": direction}
    kb = sk.key_blocks
    updated = 0
    if direction == "OPENXR_TO_ARKIT":
        src = {k: float(kb[k].value) for k in OPENXR_68_EXPRESSIONS if k in kb}
        dst = openxr68_to_arkit52(src)
        for k, val in dst.items():
            if k in kb:
                kb[k].value = val
                updated += 1
        _sync_standard_mute_state(obj, "OPENXR_68")
    else:
        src = {k: float(kb[k].value) for k in ARKIT_52_EXPRESSIONS if k in kb}
        dst = arkit52_to_openxr68(src)
        for k, val in dst.items():
            if k in kb:
                kb[k].value = val
                updated += 1
        _sync_standard_mute_state(obj, "OPENXR_68")
    return {"updated": updated, "direction": direction}


def stitch_head_to_body_neck(head_obj, body_obj):
    """Align & smoothly blend the GNM head's open neck ring to ``body_obj``'s top neck ring."""
    raw = head_obj.get(GNM_META_PROP)
    meta = json.loads(raw) if isinstance(raw, str) and raw.startswith("{") else {}
    neck_ring = meta.get("neck_ring") or []
    nv_h = len(head_obj.data.vertices)
    nv_b = len(body_obj.data.vertices)
    if nv_h == 0 or nv_b == 0:
        return {"stitched_verts": 0, "max_gap_mm": 0.0}

    h_co = np.empty((nv_h, 3), dtype=np.float32)
    head_obj.data.vertices.foreach_get("co", h_co.ravel())
    if not neck_ring:
        z_min = float(h_co[:, 2].min())
        neck_ring = [int(i) for i in np.nonzero(h_co[:, 2] <= z_min + 0.015)[0]]

    b_co = np.empty((nv_b, 3), dtype=np.float32)
    body_obj.data.vertices.foreach_get("co", b_co.ravel())
    mw_b = np.array(body_obj.matrix_world, dtype=np.float32)
    b_world = b_co @ mw_b[:3, :3].T + mw_b[:3, 3]
    z_top = float(b_world[:, 2].max())
    body_neck_pts = b_world[b_world[:, 2] >= z_top - 0.06]
    if len(body_neck_pts) == 0:
        body_neck_pts = b_world

    b_ctr = body_neck_pts.mean(axis=0)
    ring_idx = np.array(neck_ring, dtype=np.int32)
    h_ring_ctr = h_co[ring_idx].mean(axis=0)
    target_loc = Vector((float(b_ctr[0] - h_ring_ctr[0]), float(b_ctr[1] - h_ring_ctr[1]), float(b_ctr[2] - h_ring_ctr[2])))
    if head_obj.parent is not None and head_obj.parent.type == "ARMATURE":
        head_obj.parent.location = target_loc
        head_obj.location = Vector((0.0, 0.0, 0.0))
    else:
        head_obj.location = target_loc
    if hasattr(bpy.context, "view_layer") and bpy.context.view_layer is not None:
        bpy.context.view_layer.update()

    mw_h = np.array(head_obj.matrix_world, dtype=np.float32)
    inv_h = np.linalg.inv(mw_h)
    old_h_co = h_co.copy()
    max_gap = 0.0
    ring_deltas = np.zeros((len(ring_idx), 3), dtype=np.float32)
    ring_xy = h_co[ring_idx, :2]
    for ri, vi in enumerate(ring_idx):
        pw = h_co[vi] @ mw_h[:3, :3].T + mw_h[:3, 3]
        d2 = np.sum((body_neck_pts - pw[None, :]) ** 2, axis=1)
        nearest = body_neck_pts[int(np.argmin(d2))]
        gap = float(np.sqrt(float(d2.min())))
        max_gap = max(max_gap, gap)
        blended_w = pw * 0.15 + nearest * 0.85
        new_local = blended_w @ inv_h[:3, :3].T + inv_h[:3, 3]
        ring_deltas[ri] = new_local - h_co[vi]
        h_co[vi] = new_local

    z_seam = float(old_h_co[ring_idx, 2].mean())
    falloff_h = 0.065
    ring_set = set(int(i) for i in ring_idx)
    blended_above = 0
    for vi in range(nv_h):
        if vi in ring_set:
            continue
        dz = float(old_h_co[vi, 2]) - z_seam
        if 0.0 < dz < falloff_h:
            w_cos = 0.5 * (1.0 + math.cos(math.pi * dz / falloff_h))
            d_xy = np.sum((ring_xy - old_h_co[vi, :2][None, :]) ** 2, axis=1)
            nearest_ri = int(np.argmin(d_xy))
            h_co[vi] = old_h_co[vi] + ring_deltas[nearest_ri] * float(w_cos)
            blended_above += 1

    delta = h_co - old_h_co
    head_obj.data.vertices.foreach_set("co", h_co.ravel())
    if head_obj.data.shape_keys and head_obj.data.shape_keys.key_blocks:
        buf = np.empty((nv_h, 3), dtype=np.float32)
        for kb in head_obj.data.shape_keys.key_blocks:
            kb.data.foreach_get("co", buf.ravel())
            buf += delta
            kb.data.foreach_set("co", buf.ravel())
    head_obj.data.update()
    return {
        "stitched_verts": int(len(ring_idx)),
        "falloff_blended_verts": int(blended_above),
        "max_gap_mm": round(max_gap * 1000.0, 2),
        "body_object": body_obj.name,
    }


def apply_gnm_head_studio(context, operation, *, gate=None):
    """Execute ``gnm_head_studio`` native action (head/body generate & update, OpenXR/ARKit bridge, neck stitch, packs, photo/video)."""
    _ensure_load_pre_cache_clear()
    t0 = time.perf_counter()
    p = operation["parameters"]
    op = str(p.get("operation") or "GENERATE_HEAD").upper()
    pack_sel = str(p.get("pack") or "HEAD").upper()
    scene = context.scene

    if op == "PACK_STATUS":
        if pack_sel == "BODY":
            st = resolve_gnm_body_pack_status(p.get("pack_path"))
        elif pack_sel == "BOTH":
            st = {
                "pack": "BOTH",
                "head": resolve_gnm_pack_status(p.get("pack_path")),
                "body": resolve_gnm_body_pack_status(p.get("pack_path")),
            }
        elif pack_sel == "CAPTURE":
            from ..mocap_studio.capture.worker.video_worker import probe_video_backends
            st = {
                "pack": "CAPTURE",
                "head": resolve_gnm_pack_status(p.get("pack_path")),
                "body": resolve_gnm_body_pack_status(),
                "capture": probe_video_backends(),
            }
        else:
            st = resolve_gnm_pack_status(p.get("pack_path"))
            st["body_pack"] = resolve_gnm_body_pack_status()
        return make_success_receipt(
            "gnm_head_studio", scene_changed=False, undo_steps=0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0, details=st,
        )

    if op == "DOWNLOAD_PACK":
        from ... import component_packs_spec
        from ..mocap_studio.capture.gate import GrantDeniedError, default_gate

        if component_packs_spec.offline_mode():
            return make_error_receipt(
                "gnm_head_studio", "OFFLINE",
                f"Offline mode is active; cannot download GNM {pack_sel} pack.",
                field="pack",
            )
        active_gate = default_gate() if gate is None else gate
        try:
            active_gate.require("model_download")
        except GrantDeniedError as exc:
            req = active_gate.request_from_agent(
                "model_download",
                reason=f"Download Apache-2.0 Google GNM {pack_sel} model pack.",
            )
            return make_error_receipt(
                "gnm_head_studio", "GRANT_REQUIRED",
                f"User consent click in Character Studio or MoCap Studio is required before downloading GNM {pack_sel} ({exc}).",
                field="pack", retryable=False,
                details={"grant_request": req, "pack": pack_sel},
            )
        from ... import motion_install, motion_runtime, motion_setup
        base = motion_install.root()
        if pack_sel == "CAPTURE":
            if base is None:
                return make_error_receipt(
                    "gnm_head_studio", "DOWNLOAD_FAILED",
                    "Motion folder is unavailable; configure Angelo data folder before installing Video Capture.",
                    field="pack",
                )
            if motion_install.installed(base, "video_capture") and motion_runtime.installed(base, "video_capture"):
                from ..mocap_studio.capture.worker.video_worker import probe_video_backends
                st = {"pack": "CAPTURE", "installed": True, "capture": probe_video_backends()}
            else:
                try:
                    setup = motion_setup.begin(base, "video_capture", "video_capture", {"apache-2.0": True})
                except Exception as exc:
                    return make_error_receipt("gnm_head_studio", "DOWNLOAD_FAILED", str(exc), field="pack")
                st = {"pack": "CAPTURE", "status": "INSTALLING", "phase": setup.state.get("phase", "downloading")}
            return make_success_receipt(
                "gnm_head_studio", scene_changed=False, undo_steps=0,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0, details=st,
            )
        # Non-blocking background setup via motion_setup when motion folder is available (never freezes UI thread)
        if base is not None:
            mpack = "gnm_body" if pack_sel in ("BODY", "BOTH") else "gnm_head"
            already = (
                resolve_gnm_body_pack_status().get("installed") and resolve_gnm_body_pack_status().get("ready_for_openxr")
                if mpack == "gnm_body"
                else resolve_gnm_pack_status().get("installed")
            )
            if already:
                st = resolve_gnm_body_pack_status() if mpack == "gnm_body" else resolve_gnm_pack_status()
                return make_success_receipt(
                    "gnm_head_studio", scene_changed=False, undo_steps=0,
                    elapsed_ms=(time.perf_counter() - t0) * 1000.0, details=st,
                )
            try:
                setup = motion_setup.begin(base, mpack, None, {"apache-2.0": True})
            except Exception as exc:
                return make_error_receipt("gnm_head_studio", "DOWNLOAD_FAILED", str(exc), field="pack")
            st = {"pack": pack_sel, "motion_pack": mpack, "status": "INSTALLING", "phase": setup.state.get("phase", "downloading")}
            return make_success_receipt(
                "gnm_head_studio", scene_changed=False, undo_steps=0,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0, details=st,
            )
        try:
            st = download_gnm_pack(pack=pack_sel)
        except PermissionError as exc:
            return make_error_receipt("gnm_head_studio", "OFFLINE", str(exc), field="pack")
        except Exception as exc:
            return make_error_receipt("gnm_head_studio", "DOWNLOAD_FAILED", str(exc), field="pack")
        return make_success_receipt(
            "gnm_head_studio", scene_changed=False, undo_steps=0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0, details=st,
        )

    if op == "GENERATE_HEAD":
        info = materialize_gnm_head(scene, p)
        _maybe_update_stage(context)
        rec = make_success_receipt(
            "gnm_head_studio",
            changed=[{"name": info["head_name"], "type": "OBJECT"}],
            checks=[
                {"name": "openxr68_keys", "actual": info["openxr68_keys"], "passed": info["openxr68_keys"] in (0, 68)},
                {"name": "arkit52_keys", "actual": info["arkit52_keys"], "passed": info["arkit52_keys"] in (0, 52)},
            ],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            details=info,
        )
        rec["next"] = [{"kind": "cornea_eye_ops", "parameters": {"operation": "UPGRADE", "head_object": info["head_name"]}}]
        return rec

    if op == "GENERATE_BODY":
        bst = resolve_gnm_body_pack_status(p.get("pack_path"))
        if not bst.get("installed"):
            return make_error_receipt(
                "gnm_head_studio", "PACK_REQUIRED",
                "GNM Body v4.0 pack (gnm_body.npz + gnm_openxr_head.npz, 112.3 MB, Apache-2.0) is not installed. "
                "Call DOWNLOAD_PACK(pack='BODY') to request user approval, or download it in Character Studio -> Head & Body.",
                field="pack", retryable=True,
                suggested_call={"kind": "gnm_head_studio", "parameters": {"operation": "DOWNLOAD_PACK", "pack": "BODY"}},
            )
        try:
            body_data = build_gnm_body_data(p, body_pack_path=p.get("pack_path"))
        except ValueError as exc:
            code = "PACK_TOPOLOGY_MISMATCH" if "PACK_TOPOLOGY_MISMATCH" in str(exc) else "VALIDATION"
            return make_error_receipt("gnm_head_studio", code, str(exc), field="pack_path")
        if body_data is None:
            return make_error_receipt(
                "gnm_head_studio", "PACK_REQUIRED",
                "GNM Body v4.0 pack could not be loaded. Call DOWNLOAD_PACK(pack='BODY') to request user approval.",
                field="pack", retryable=True,
                suggested_call={"kind": "gnm_head_studio", "parameters": {"operation": "DOWNLOAD_PACK", "pack": "BODY"}},
            )
        if body_data.get("openxr68_count", 0) < 68 and str(p.get("shape_standard") or "OPENXR_68").upper() in {"OPENXR_68", "ARKIT_52", "BOTH"}:
            return make_error_receipt(
                "gnm_head_studio", "PACK_REQUIRED",
                "gnm_openxr_head.npz (33.6 MB, Apache-2.0, 68 OpenXR expressions) is required alongside gnm_body.npz for exact facial shape keys.",
                field="pack", retryable=True,
                suggested_call={"kind": "gnm_head_studio", "parameters": {"operation": "DOWNLOAD_PACK", "pack": "BODY"}},
            )
        body_p = dict(p)
        if body_p.get("shape_standard") is None:
            body_p["shape_standard"] = "OPENXR_68"
        info = materialize_gnm_body(scene, body_p, body_data)
        _maybe_update_stage(context)
        changed = [{"name": info["body_name"], "type": "OBJECT"}]
        if info.get("armature"):
            changed.append({"name": info["armature"], "type": "OBJECT"})
        return make_success_receipt(
            "gnm_head_studio",
            changed=changed,
            checks=[
                {"name": "openxr68_keys", "actual": info["openxr68_keys"], "passed": info["openxr68_keys"] in (0, 68)},
                {"name": "control_bones", "actual": info["control_bones"], "passed": info["control_bones"] == 64},
            ],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            details=info,
        )

    if op == "UPDATE_BODY":
        bname = str(p.get("body_object") or p.get("head_name") or "Angelo_GNM_Body")
        body_obj = getattr(context, "objects", {}).get(bname) or scene.objects.get(bname)
        if body_obj is None or body_obj.type != "MESH":
            return make_error_receipt(
                "gnm_head_studio", "MISSING_BODY",
                f"GNM Body object '{bname}' not found; run GENERATE_BODY first.",
                field="body_object", retryable=True,
                suggested_call={"kind": "gnm_head_studio", "parameters": {"operation": "GENERATE_BODY", "body_object": bname}},
            )
        linked_err = _refuse_if_linked(body_obj, "body_object")
        if linked_err is not None:
            return linked_err
        raw_meta = body_obj.get(GNM_BODY_META_PROP) or body_obj.get(GNM_META_PROP)
        prev_meta = json.loads(raw_meta) if isinstance(raw_meta, str) and raw_meta.startswith("{") else {}
        arm_obj = body_obj.parent if (body_obj.parent is not None and body_obj.parent.type == "ARMATURE") else None
        if arm_obj is None and prev_meta.get("armature"):
            arm_obj = scene.objects.get(str(prev_meta["armature"]))
        if arm_obj is not None and arm_obj.type == "ARMATURE":
            # Fail closed BEFORE mutating mesh if linked armature cannot be refit
            linked_arm = _refuse_if_linked(arm_obj, "body_object")
            if linked_arm is not None:
                return linked_arm
        bst = resolve_gnm_body_pack_status(p.get("pack_path"))
        if not bst.get("installed"):
            return make_error_receipt(
                "gnm_head_studio", "PACK_REQUIRED",
                "GNM Body v4.0 pack is not installed. Call DOWNLOAD_PACK(pack='BODY') to request user approval.",
                field="pack", retryable=True,
                suggested_call={"kind": "gnm_head_studio", "parameters": {"operation": "DOWNLOAD_PACK", "pack": "BODY"}},
            )
        prev_body_p = dict(prev_meta.get("body_params") or {})
        incoming_body = {k: v for k, v in (p.get("body") or {}).items() if v is not None}
        merged_body_p = {**prev_body_p, **incoming_body}
        try:
            body_data = build_gnm_body_data({**p, "body": merged_body_p}, body_pack_path=p.get("pack_path"))
        except ValueError as exc:
            code = "PACK_TOPOLOGY_MISMATCH" if "PACK_TOPOLOGY_MISMATCH" in str(exc) else "VALIDATION"
            return make_error_receipt("gnm_head_studio", code, str(exc), field="pack_path")
        nv = len(body_obj.data.vertices)
        if body_data is None or nv != len(body_data["verts"]):
            return make_error_receipt(
                "gnm_head_studio", "VERTEX_COUNT_MISMATCH",
                f"Cannot update GNM Body on '{body_obj.name}': vertex count {nv} does not match GNM Body topology ({len(body_data['verts']) if body_data else 0}).",
                field="body_object",
            )
        new_verts = body_data["verts"]
        old_co = np.empty((nv, 3), dtype=np.float32)
        if body_obj.data.shape_keys and "Basis" in body_obj.data.shape_keys.key_blocks:
            body_obj.data.shape_keys.key_blocks["Basis"].data.foreach_get("co", old_co.ravel())
        else:
            body_obj.data.vertices.foreach_get("co", old_co.ravel())
        delta = new_verts.astype(np.float32) - old_co
        body_obj.data.vertices.foreach_set("co", new_verts.ravel())
        if body_obj.data.shape_keys and body_obj.data.shape_keys.key_blocks:
            buf = np.empty((nv, 3), dtype=np.float32)
            for kb in body_obj.data.shape_keys.key_blocks:
                kb.data.foreach_get("co", buf.ravel())
                buf += delta
                kb.data.foreach_set("co", buf.ravel())

        prev_green = bool(prev_meta.get("preview_green", prev_body_p.get("preview_green", False)))
        new_green = bool((body_data.get("body_params") or {}).get("preview_green", prev_green))
        if new_green != prev_green:
            apply_gnm_body_materials(body_obj.data, body_data, preview_green=new_green)
        elif not new_green:
            paint_anatomical_skin_tint(body_obj.data, new_verts, preset=body_data["preset"], vgroups=body_data.get("vgroups"))
        body_obj.data.update()

        bones_refit = 0
        if arm_obj is not None and arm_obj.type == "ARMATURE":
            bones_refit = refit_gnm_body_armature(arm_obj, body_data)

        new_meta = {
            **prev_meta,
            "tier": body_data["tier"],
            "schema": "GOOGLE_GNM_BODY_V4",
            "preset": body_data["preset"],
            "body_params": body_data["body_params"],
            "armature": arm_obj.name if arm_obj is not None else prev_meta.get("armature"),
            "preview_green": new_green,
        }
        body_obj[GNM_BODY_META_PROP] = json.dumps(new_meta)
        body_obj[GNM_META_PROP] = json.dumps(new_meta)
        _maybe_update_stage(context)
        changed = [{"name": body_obj.name, "type": "OBJECT"}]
        if arm_obj is not None and bones_refit > 0:
            changed.append({"name": arm_obj.name, "type": "OBJECT"})
        return make_success_receipt(
            "gnm_head_studio",
            changed=changed,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            details={
                "body_name": body_obj.name,
                "armature": arm_obj.name if arm_obj is not None else None,
                "body_params": body_data["body_params"],
                "preview_green": new_green,
                "actual_height_m": round(float(new_verts[:, 2].max() - new_verts[:, 2].min()), 4),
                "bones_refit": bones_refit,
            },
        )

    raw_hname = p.get("head_name")
    raw_bname = p.get("body_object")
    if raw_bname and (not raw_hname or str(raw_hname) == "Angelo_GNM_Head"):
        head_name = str(raw_bname)
    else:
        head_name = str(raw_hname or raw_bname or "Angelo_GNM_Head")
    head_obj = getattr(context, "objects", {}).get(head_name) or scene.objects.get(head_name)
    if head_obj is None and raw_bname and str(raw_bname) != head_name:
        head_obj = getattr(context, "objects", {}).get(str(raw_bname)) or scene.objects.get(str(raw_bname))
    if head_obj is None and raw_hname and str(raw_hname) != head_name:
        head_obj = getattr(context, "objects", {}).get(str(raw_hname)) or scene.objects.get(str(raw_hname))

    if op == "PHOTO_TO_HEAD":
        lms = p.get("landmarks_2d")
        if p.get("photo_path") and not lms:
            from ... import motion_engine, motion_install, motion_runtime
            from ...v300_path_guard import require_read_path
            base = motion_install.root()
            if base is not None and motion_install.installed(base, "video_capture") and motion_runtime.installed(base, "video_capture"):
                from ...refusal_codes import RefusalError
                try:
                    photo_checked = str(require_read_path(p["photo_path"], forbid_symlinks=True))
                except RefusalError as exc:
                    return make_error_receipt("gnm_head_studio", exc.code or "READ_ONLY", str(exc), field="photo_path")
                try:
                    worker = motion_runtime.engine(base, "video_capture")
                    ans = worker.wait(worker.request("photo_face", filepath=photo_checked), timeout=120.0)
                except (motion_engine.EngineError, RuntimeError, OSError) as exc:
                    return make_error_receipt(
                        "gnm_head_studio", "PHOTO_SOLVE_FAILED",
                        f"GLR-Small photo worker failed: {exc}",
                        field="photo_path",
                    )
                if not ans.get("ok"):
                    return make_error_receipt("gnm_head_studio", str(ans.get("error") or "PHOTO_SOLVE_FAILED"), str(ans.get("detail") or "GLR-Small photo fit failed"), field="photo_path")
                gen_p = {**p, "preset": "NEUTRAL_ADULT"}
                if isinstance(ans.get("beta"), list) and ans["beta"]:
                    gen_p["identity_beta"] = ans["beta"]
                info = materialize_gnm_head(scene, gen_p)
                new_head = scene.objects.get(info["head_name"])
                if new_head is not None and ans.get("oxr68"):
                    sk = getattr(new_head.data, "shape_keys", None)
                    if sk is not None:
                        for idx_e, val_e in enumerate(ans["oxr68"][:68]):
                            kn = OPENXR_68_EXPRESSIONS[idx_e]
                            if kn in sk.key_blocks:
                                fv = float(val_e)
                                sk.key_blocks[kn].value = float(np.clip(fv, 0.0, 1.0)) if math.isfinite(fv) else 0.0
                        _bridge_object_shape_keys(new_head, direction="OPENXR_TO_ARKIT")
                # Apply solved 2D gaze (yaw_l, pitch_l, yaw_r, pitch_r) onto eye bones if head rig exists
                gaze_raw = ans.get("gaze")
                arm_parent = new_head.parent if (new_head is not None and new_head.parent is not None and new_head.parent.type == "ARMATURE") else None
                eye_arm_changed = False
                if arm_parent is not None and isinstance(gaze_raw, list) and len(gaze_raw) >= 4:
                    from mathutils import Matrix
                    for (eb_cands, y_rad, p_rad) in (
                        (("eye.L", "Eye.L", "LeftEye"), float(gaze_raw[0]), float(gaze_raw[1])),
                        (("eye.R", "Eye.R", "RightEye"), float(gaze_raw[2]), float(gaze_raw[3])),
                    ):
                        ebn = next((c for c in eb_cands if c in arm_parent.pose.bones), None)
                        if ebn is not None:
                            pb = arm_parent.pose.bones[ebn]
                            pb.rotation_mode = "QUATERNION"
                            m_rest = arm_parent.data.bones[ebn].matrix_local.to_3x3().normalized()
                            r_g = Matrix.Rotation(float(np.clip(y_rad, -0.65, 0.65)), 3, "Z") @ Matrix.Rotation(-float(np.clip(p_rad, -0.55, 0.55)), 3, "X")
                            pb.rotation_quaternion = (m_rest.transposed() @ r_g @ m_rest).to_quaternion().normalized()
                            eye_arm_changed = True
                info["solver"] = "glr_small"
                info["beta_applied"] = bool(gen_p.get("identity_beta"))
                info["reproj_px"] = ans.get("reproj_px")
                info["tongue_accepted"] = ans.get("tongue_accepted")
                info["photo_path"] = photo_checked
                _maybe_update_stage(context)
                changed = [{"name": info["head_name"], "type": "OBJECT"}]
                if eye_arm_changed and arm_parent is not None:
                    changed.append({"name": arm_parent.name, "type": "OBJECT"})
                return make_success_receipt(
                    "gnm_head_studio",
                    changed=changed,
                    elapsed_ms=(time.perf_counter() - t0) * 1000.0,
                    details=info,
                )
            return make_error_receipt(
                "gnm_head_studio",
                "LANDMARKS_REQUIRED",
                "PHOTO_TO_HEAD from raw photos requires the Apache-2.0 Video Capture pack (GLR-Small) or explicit landmarks_2d. "
                "Call DOWNLOAD_PACK(pack='CAPTURE') to request user approval.",
                field="landmarks_2d",
                retryable=True,
                suggested_call={"kind": "gnm_head_studio", "parameters": {"operation": "DOWNLOAD_PACK", "pack": "CAPTURE"}},
            )
        if not lms or len(lms) < 6:
            return make_error_receipt(
                "gnm_head_studio",
                "LANDMARKS_REQUIRED",
                "PHOTO_TO_HEAD requires at least 6 normalized 2D facial landmarks in landmarks_2d.",
                field="landmarks_2d",
            )
        solved, residual = solve_photo_identity_gauss_newton(lms)
        gen_p = {**p, **solved, "preset": "NEUTRAL_ADULT"}
        info = materialize_gnm_head(scene, gen_p)
        info["solved_identity"] = solved
        info["fit_residual"] = residual
        info["photo_path"] = p.get("photo_path") or ""
        _maybe_update_stage(context)
        return make_success_receipt(
            "gnm_head_studio",
            changed=[{"name": info["head_name"], "type": "OBJECT"}],
            checks=[{"name": "gauss_newton_converged", "actual": residual, "passed": residual < 1.0}],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            details=info,
        )

    if head_obj is None or head_obj.type != "MESH":
        return make_error_receipt(
            "gnm_head_studio", "MISSING_HEAD",
            f"GNM Head object '{head_name}' not found; run GENERATE_HEAD first.",
            field="head_name", retryable=True,
            suggested_call={"kind": "gnm_head_studio", "parameters": {"operation": "GENERATE_HEAD", "head_name": head_name}},
        )
    linked_err = _refuse_if_linked(head_obj, "head_name")
    if linked_err is not None:
        return linked_err

    if op == "UPDATE_IDENTITY":
        raw_meta = head_obj.get(GNM_META_PROP)
        meta = json.loads(raw_meta) if isinstance(raw_meta, str) and raw_meta.startswith("{") else {}
        nv = len(head_obj.data.vertices)
        preset, merged = merge_gnm_params(p, explicit_zero=True)
        new_verts = None
        new_tier = meta.get("tier", "BUILTIN_CC0_REALISTIC_HEAD")
        new_schema = meta.get("schema", "")
        vgroups_for_tint = None
        neck_ring = meta.get("neck_ring") or []

        if new_schema == "CC0_HEAD_ANIMATION_REALISTIC":
            cc0 = _load_cc0_realistic_head_template()
            if cc0 is not None and len(cc0["verts"]) == nv:
                new_verts = apply_gnm_identity_params(cc0["verts"], merged)
                neck_ring = cc0["neck_ring"]
                # Refit CC0 eye submeshes to new head_width + gender scale
                hw_s = 1.0 + 0.10 * float(merged.get("head_width", 0.0)) + 0.035 * float(merged.get("gender_spectrum", 0.0))
                parts = cc0.get("parts") or {}
                for key, sfx in (("sclera.L", "_Eye_L"), ("sclera.R", "_Eye_R"), ("iris.L", "_Iris_L"), ("iris.R", "_Iris_R")):
                    eo = scene.objects.get(f"{head_obj.name}{sfx}")
                    if eo is not None and key in parts:
                        c = parts[key]["center"].copy()
                        c[0] *= hw_s
                        eo.location = Vector(c.tolist())
        if new_verts is None:
            data = build_gnm_head_data(p, pack_path=p.get("pack_path"), explicit_zero=True)
            if nv != len(data["verts"]):
                return make_error_receipt(
                    "gnm_head_studio",
                    "VERTEX_COUNT_MISMATCH",
                    f"Cannot update identity on '{head_obj.name}': vertex count {nv} does not match GNM topology ({len(data['verts'])}).",
                    field="head_name",
                )
            new_verts = data["verts"]
            new_tier = data["tier"]
            new_schema = data.get("schema", "")
            vgroups_for_tint = data.get("vgroups")
            neck_ring = data["neck_ring"]
            preset = data["preset"]
            merged = data["params"]

        old_co = np.empty((nv, 3), dtype=np.float32)
        if head_obj.data.shape_keys and "Basis" in head_obj.data.shape_keys.key_blocks:
            head_obj.data.shape_keys.key_blocks["Basis"].data.foreach_get("co", old_co.ravel())
        else:
            head_obj.data.vertices.foreach_get("co", old_co.ravel())
        delta = new_verts.astype(np.float32) - old_co
        head_obj.data.vertices.foreach_set("co", new_verts.ravel())
        if head_obj.data.shape_keys and head_obj.data.shape_keys.key_blocks:
            buf = np.empty((nv, 3), dtype=np.float32)
            for kb in head_obj.data.shape_keys.key_blocks:
                kb.data.foreach_get("co", buf.ravel())
                buf += delta
                kb.data.foreach_set("co", buf.ravel())
        paint_anatomical_skin_tint(head_obj.data, new_verts, preset=preset, vgroups=vgroups_for_tint)
        head_obj.data.update()

        head_obj[GNM_META_PROP] = json.dumps({
            "tier": new_tier,
            "schema": new_schema,
            "preset": preset,
            "params": merged,
            "neck_ring": neck_ring,
            "udim_tiles": dict(UDIM_TILES),
        })
        _maybe_update_stage(context)
        return make_success_receipt(
            "gnm_head_studio", changed=[{"name": head_obj.name, "type": "OBJECT"}],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            details={"head_name": head_obj.name, "preset": preset, "params": merged},
        )

    if op == "SET_EXPRESSION":
        raw_ename = str(p.get("expression_name") or "LipCornerPullerL")
        w = max(0.0, min(1.0, float(p.get("expression_weight", 0.8))))
        sk = getattr(head_obj.data, "shape_keys", None)
        ename = raw_ename
        if sk is not None and ename not in sk.key_blocks:
            norm = normalize_openxr_name(raw_ename)
            if norm and norm in sk.key_blocks:
                ename = norm
        if sk is None or ename not in sk.key_blocks:
            return make_error_receipt("gnm_head_studio", "MISSING_SHAPE_KEY", f"Shape key '{raw_ename}' not found on {head_obj.name}.", field="expression_name")
        sk.key_blocks[ename].value = w
        direction = "OPENXR_TO_ARKIT" if ename in OPENXR_68_EXPRESSIONS else "ARKIT_TO_OPENXR"
        sync = _bridge_object_shape_keys(head_obj, direction=direction)
        _maybe_update_stage(context)
        return make_success_receipt(
            "gnm_head_studio", changed=[{"name": head_obj.name, "type": "OBJECT"}],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            details={"head_name": head_obj.name, "expression": ename, "weight": w, "bridge": sync},
        )

    if op == "BRIDGE_OPENXR_ARKIT":
        std = str(p.get("shape_standard") or "ARKIT_52").upper()
        direction = "OPENXR_TO_ARKIT" if std == "ARKIT_52" else "ARKIT_TO_OPENXR"
        sync = _bridge_object_shape_keys(head_obj, direction=direction)
        _maybe_update_stage(context)
        return make_success_receipt(
            "gnm_head_studio", changed=[{"name": head_obj.name, "type": "OBJECT"}],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            details={"head_name": head_obj.name, **sync},
        )

    if op == "STITCH_NECK_SEAM":
        bname = str(p.get("body_object") or "")
        body_obj = getattr(context, "objects", {}).get(bname) or scene.objects.get(bname)
        if body_obj is None or body_obj.type != "MESH":
            return make_error_receipt("gnm_head_studio", "MISSING_BODY", f"Body mesh '{bname}' not found.", field="body_object")
        res = stitch_head_to_body_neck(head_obj, body_obj)
        _maybe_update_stage(context)
        return make_success_receipt(
            "gnm_head_studio", changed=[{"name": head_obj.name, "type": "OBJECT"}],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0, details=res,
        )

    if op == "VIDEO_FACE_CAPTURE":
        sk = getattr(head_obj.data, "shape_keys", None)
        if sk is None or not sk.key_blocks:
            return make_error_receipt("gnm_head_studio", "NO_SHAPE_KEYS", f"Head '{head_obj.name}' has no shape keys.", field="head_name")
        frames_weights = p.get("frames_weights")
        if p.get("video_path") and not frames_weights:
            from ... import motion_engine, motion_install, motion_runtime
            from ...v300_path_guard import require_read_path
            from ..mocap_studio.blender.face_router import apply_face_clip_routed
            base = motion_install.root()
            if base is not None and motion_install.installed(base, "video_capture") and motion_runtime.installed(base, "video_capture"):
                from ...refusal_codes import RefusalError
                try:
                    vid_checked = str(require_read_path(p["video_path"], forbid_symlinks=True))
                except RefusalError as exc:
                    return make_error_receipt("gnm_head_studio", exc.code or "READ_ONLY", str(exc), field="video_path")
                try:
                    worker = motion_runtime.engine(base, "video_capture")
                    ans = worker.wait(
                        worker.request("video_face", filepath=vid_checked, max_frames=int(p.get("frame_count") or 1800)),
                        timeout=300.0,
                    )
                except (motion_engine.EngineError, RuntimeError, OSError) as exc:
                    return make_error_receipt(
                        "gnm_head_studio", "VIDEO_FACE_FAILED",
                        f"GLR-Small video face worker failed: {exc}",
                        field="video_path",
                    )
                if not ans.get("ok"):
                    return make_error_receipt("gnm_head_studio", str(ans.get("error") or "VIDEO_FACE_FAILED"), str(ans.get("detail") or "GLR-Small video face capture failed"), field="video_path")
                raw_oxr = ans.get("oxr68")
                if not raw_oxr:
                    return make_error_receipt("gnm_head_studio", "VIDEO_FACE_FAILED", "GLR-Small returned no facial frames.", field="video_path")
                f_start = int(p.get("frame_start", 1))
                oxr_arr = np.asarray(raw_oxr, dtype=np.float32)
                if oxr_arr.ndim != 2 or oxr_arr.shape[0] == 0:
                    return make_error_receipt("gnm_head_studio", "VIDEO_FACE_FAILED", "GLR-Small returned malformed facial frames.", field="video_path")
                gaze_arr = np.asarray(ans["gaze"], dtype=np.float32) if ans.get("gaze") else None
                scene_fps = float(scene.render.fps) / max(1e-6, float(scene.render.fps_base))
                src_fps = float(ans.get("fps") or 30.0)
                frames = float(f_start) + np.arange(len(oxr_arr), dtype=np.float64) * (scene_fps / max(1.0, src_fps))
                arm_parent = head_obj.parent if (head_obj.parent is not None and head_obj.parent.type == "ARMATURE") else None
                f_res = apply_face_clip_routed(
                    scene, head_obj, arm_parent, frames, oxr_arr,
                    gaze_yaw_pitch=gaze_arr, action_name=f"{head_obj.name}_GLR_Face",
                )
                _maybe_update_stage(context)
                changed = [{"name": head_obj.name, "type": "OBJECT"}]
                if arm_parent is not None and int(f_res.get("eye_bones_written") or 0) > 0:
                    changed.append({"name": arm_parent.name, "type": "OBJECT"})
                return make_success_receipt(
                    "gnm_head_studio",
                    changed=changed,
                    elapsed_ms=(time.perf_counter() - t0) * 1000.0,
                    details={
                        "head_name": head_obj.name,
                        "frame_start": f_start,
                        "frame_count": len(oxr_arr),
                        "solver": "glr_small",
                        "tongue_status": ans.get("tongue_status"),
                        "tongue_observed_pct": ans.get("tongue_observed_pct"),
                        **f_res,
                    },
                )
            return make_error_receipt(
                "gnm_head_studio",
                "CAPTURE_FRAMES_REQUIRED",
                "Offline video-to-blendshape capture requires the Apache-2.0 Video Capture pack (GLR-Small), explicit frames_weights, or demo_preview=True. "
                "Call DOWNLOAD_PACK(pack='CAPTURE') to request user approval.",
                field="frames_weights",
                retryable=True,
                suggested_call={"kind": "gnm_head_studio", "parameters": {"operation": "DOWNLOAD_PACK", "pack": "CAPTURE"}},
            )
        f_start = int(p.get("frame_start", 1))
        keyed = 0
        synthetic = False
        if isinstance(frames_weights, list) and frames_weights:
            f_cnt = min(2400, len(frames_weights))
            for fi in range(f_cnt):
                fr = f_start + fi
                raw_w = frames_weights[fi] if isinstance(frames_weights[fi], dict) else {}
                oxr_w = {k: float(v) for k, v in raw_w.items() if k in OPENXR_68_EXPRESSIONS}
                ark_in = {k: float(v) for k, v in raw_w.items() if k in ARKIT_52_EXPRESSIONS}
                if oxr_w and not ark_in:
                    ark_w = openxr68_to_arkit52(oxr_w)
                elif ark_in and not oxr_w:
                    oxr_w = arkit52_to_openxr68(ark_in)
                    ark_w = ark_in
                else:
                    ark_w = ark_in
                for k, val in {**oxr_w, **ark_w}.items():
                    if k in sk.key_blocks:
                        fv = float(val)
                        sk.key_blocks[k].value = max(0.0, min(1.0, fv)) if math.isfinite(fv) else 0.0
                        sk.key_blocks[k].keyframe_insert(data_path="value", frame=fr)
                        keyed += 1
        elif p.get("demo_preview"):
            synthetic = True
            f_cnt = max(2, min(2400, int(p.get("frame_count") or 24)))
            for fi in range(f_cnt):
                fr = f_start + fi
                phase = 2.0 * math.pi * fi / max(1.0, float(f_cnt))
                oxr_w = {
                    "JawDrop": 0.25 + 0.25 * max(0.0, math.sin(phase * 2.0)),
                    "LipCornerPullerL": 0.35 * (0.5 + 0.5 * math.sin(phase)),
                    "LipCornerPullerR": 0.35 * (0.5 + 0.5 * math.sin(phase)),
                    "EyesClosedL": 1.0 if (fi % 18 == 9) else 0.0,
                    "EyesClosedR": 1.0 if (fi % 18 == 9) else 0.0,
                    "InnerBrowRaiserL": 0.20 * max(0.0, math.cos(phase)),
                    "InnerBrowRaiserR": 0.20 * max(0.0, math.cos(phase)),
                }
                ark_w = openxr68_to_arkit52(oxr_w)
                for k, val in {**oxr_w, **ark_w}.items():
                    if k in sk.key_blocks:
                        sk.key_blocks[k].value = val
                        sk.key_blocks[k].keyframe_insert(data_path="value", frame=fr)
                        keyed += 1
            _sync_standard_mute_state(head_obj, "OPENXR_68")
        else:
            return make_error_receipt(
                "gnm_head_studio",
                "CAPTURE_FRAMES_REQUIRED",
                "Provide frames_weights (per-frame OpenXR 68 / ARKit 52 weights) or set demo_preview=True for a synthetic rig animation test.",
                field="frames_weights",
            )
        _maybe_update_stage(context)
        return make_success_receipt(
            "gnm_head_studio", changed=[{"name": head_obj.name, "type": "OBJECT"}],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            details={
                "head_name": head_obj.name, "frame_start": f_start, "frame_count": f_cnt,
                "keyframes_written": keyed, "synthetic_preview": synthetic,
                "mode": "LOCAL",
            },
        )

    return make_error_receipt("gnm_head_studio", "UNSUPPORTED_OP", f"Unknown GNM operation: {op}", field="operation")
