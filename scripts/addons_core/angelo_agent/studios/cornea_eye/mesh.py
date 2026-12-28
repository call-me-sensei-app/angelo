# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Parametric anatomical eyeball pair generator & non-destructive rest-pose UV/gaze baker."""

from __future__ import annotations

import json
import math

from .._shared.fingerprint import sanitize_identifier, stable_input_hash, stamp_angelo_gen_tag
from .node_groups import UV_MAP_EYE, UV_MAP_GAZE
from .optics import (
    cornea_profile_point_and_normal,
    encode_gaze_uv,
    encode_uv_planar_polar,
    eye_anatomy_meters,
)
from .spec import resolve_eye_params

CORNEA_META_PROP = "angelo_cornea_eye_v1"


def _polar_ring_angles(anat: dict, n_rings: int) -> list[float]:
    """Build polar angles ``theta`` in ``(0, pi)`` concentrated smoothly around the cornea & limbus."""
    theta_l = math.atan2(anat["r_l"], max(anat["a_l"], 1e-6))
    n_cornea = max(6, n_rings // 2)
    n_sclera = max(6, n_rings - n_cornea)
    angles = [0.025]
    for i in range(1, n_cornea + 1):
        t = i / n_cornea
        angles.append(0.025 + (theta_l - 0.025) * (t ** 0.85))
    for j in range(1, n_sclera):
        t = j / n_sclera
        angles.append(theta_l + (math.pi - 0.035 - theta_l) * (t ** 1.35))
    angles.append(math.pi - 0.035)
    return angles


def _create_single_eyeball_mesh(name: str, anat: dict, segments: int, *, mirror_x: bool = False):
    """Build quad-dominant anatomical eyeball mesh with exact analytic custom split normals & UV0/UV1."""
    import bmesh
    import bpy
    from mathutils import Vector

    seg = max(16, min(96, int(segments)))
    n_rings = max(12, seg // 2)
    thetas = _polar_ring_angles(anat, n_rings)

    bm = bmesh.new()
    uv_eye_lay = bm.loops.layers.uv.new(UV_MAP_EYE)
    uv_gaze_lay = bm.loops.layers.uv.new(UV_MAP_GAZE)

    vert_norms = {}
    p_front, n_front = cornea_profile_point_and_normal(0.0, 0.0, anat, mirror_x=mirror_x)
    p_back, n_back = cornea_profile_point_and_normal(math.pi, 0.0, anat, mirror_x=mirror_x)
    v_front = bm.verts.new(Vector(p_front))
    v_back = bm.verts.new(Vector(p_back))
    vert_norms[v_front] = Vector(n_front).normalized()
    vert_norms[v_back] = Vector(n_back).normalized()

    rings = []
    for theta in thetas:
        ring = []
        for s_idx in range(seg):
            phi = (2.0 * math.pi * s_idx) / seg
            pos, nrm = cornea_profile_point_and_normal(theta, phi, anat, mirror_x=mirror_x)
            v = bm.verts.new(Vector(pos))
            vert_norms[v] = Vector(nrm).normalized()
            ring.append(v)
        rings.append(ring)

    first_ring = rings[0]
    for s_idx in range(seg):
        v1 = first_ring[s_idx]
        v2 = first_ring[(s_idx + 1) % seg]
        bm.faces.new((v_front, v2, v1) if mirror_x else (v_front, v1, v2))

    for r_idx in range(len(rings) - 1):
        r0, r1 = rings[r_idx], rings[r_idx + 1]
        for s_idx in range(seg):
            sn = (s_idx + 1) % seg
            bm.faces.new((r0[s_idx], r0[sn], r1[sn], r1[s_idx]) if mirror_x else (r0[s_idx], r1[s_idx], r1[sn], r0[sn]))

    last_ring = rings[-1]
    for s_idx in range(seg):
        v1 = last_ring[s_idx]
        v2 = last_ring[(s_idx + 1) % seg]
        bm.faces.new((v_back, v1, v2) if mirror_x else (v_back, v2, v1))

    bm.normal_update()
    for f in bm.faces:
        f.smooth = True
        fc_x = sum(v.co.x for v in f.verts)
        fc_z = sum(v.co.z for v in f.verts)
        for lp in f.loops:
            co = lp.vert.co
            lp[uv_eye_lay].uv = encode_uv_planar_polar(co.x, co.z, -co.y, anat, fallback_dir=(fc_x, fc_z))
            lp[uv_gaze_lay].uv = (0.5, 0.5)

    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    loop_normals = [tuple(vert_norms[lp.vert]) for f in bm.faces for lp in f.loops]
    bm.free()

    me.normals_split_custom_set(loop_normals)
    me.uv_layers[UV_MAP_EYE].active = True
    me.uv_layers[UV_MAP_EYE].active_render = True

    bake_gaze_uv_from_tangents(me, gaze_local=(0.0, -1.0, 0.0))
    return me


def check_mesh_has_ngons(me) -> tuple[bool, int]:
    """Return ``(has_ngons, max_verts)`` without mutating the mesh."""
    max_v = 0
    for poly in me.polygons:
        nv = len(poly.vertices)
        if nv > max_v:
            max_v = nv
    return (max_v > 4), max_v


def bake_gaze_uv_from_tangents(me, *, gaze_local=(0.0, -1.0, 0.0), loop_indices=None) -> dict:
    """Compute MikkTSpace tangents on ``AngeloEye`` and pack ``gaze_local`` into ``[0, 1]`` ``AngeloEyeGaze``."""
    from mathutils import Vector

    has_ngon, max_v = check_mesh_has_ngons(me)
    if has_ngon:
        raise ValueError(
            f"Mesh '{me.name}' contains an n-gon ({max_v} verts); "
            "MikkTSpace calc_tangents requires triangles or quads."
        )
    if UV_MAP_EYE not in me.uv_layers:
        raise ValueError(f"Mesh '{me.name}' is missing required UV map '{UV_MAP_EYE}'")
    gaze_uv = me.uv_layers.get(UV_MAP_GAZE) or me.uv_layers.new(name=UV_MAP_GAZE)
    me.calc_tangents(uvmap=UV_MAP_EYE)
    try:
        f_vec = Vector(gaze_local).normalized()
        target_set = set(loop_indices) if loop_indices is not None else None
        baked = 0
        for idx, lp in enumerate(me.loops):
            if target_set is not None and idx not in target_set:
                continue
            t_vec = lp.tangent
            b_vec = lp.bitangent
            if t_vec.length_squared < 1e-10 or b_vec.length_squared < 1e-10:
                gaze_uv.data[idx].uv = (0.5, 0.5)
            else:
                gx = float(f_vec.dot(t_vec.normalized()))
                gy = float(f_vec.dot(b_vec.normalized()))
                gaze_uv.data[idx].uv = encode_gaze_uv(gx, gy)
            baked += 1
    finally:
        me.free_tangents()
    return {"baked_loops": baked}


def bake_eye_uvs_on_existing_mesh(me, eye_regions: list[dict], dims_mm: dict) -> dict:
    """Non-destructively add ``AngeloEye`` & ``AngeloEyeGaze`` UV maps without reordering or replacing user UV0."""
    from mathutils import Vector

    has_ngon, max_v = check_mesh_has_ngons(me)
    if has_ngon:
        raise ValueError(
            f"Mesh '{me.name}' contains an n-gon ({max_v} verts); "
            "triangulate eye regions before UPGRADE so MikkTSpace tangents can be computed."
        )

    prev_active = me.uv_layers.active.name if me.uv_layers.active else None
    prev_render = next((u.name for u in me.uv_layers if u.active_render), None)

    uv_eye = me.uv_layers.get(UV_MAP_EYE) or me.uv_layers.new(name=UV_MAP_EYE)
    uv_gaze = me.uv_layers.get(UV_MAP_GAZE) or me.uv_layers.new(name=UV_MAP_GAZE)

    # Non-eye loops sit at outer sentinel (0.98, 0.5) (> 1.16 * r_L -> Front Mask = 0) & neutral packed gaze (0.5, 0.5)
    for idx in range(len(me.loops)):
        uv_eye.data[idx].uv = (0.98, 0.5)
        uv_gaze.data[idx].uv = (0.5, 0.5)

    total_eye_loops = 0
    for reg in eye_regions:
        center = Vector(reg["center"])
        f_vec = Vector(reg["gaze"]).normalized()
        up_hint = Vector((0.0, 0.0, 1.0))
        if abs(f_vec.dot(up_hint)) > 0.98:
            up_hint = Vector((0.0, 1.0, 0.0))
        e_u = up_hint.cross(f_vec).normalized()
        if e_u.x < 0.0:
            e_u = -e_u
        e_v = f_vec.cross(e_u).normalized()
        if e_v.z < 0.0:
            e_v = -e_v

        r_e = max(0.004, float(reg.get("radius", dims_mm.get("eyeball_radius_mm", 12.0) * 1e-3)))
        scale_r = r_e / 0.012
        anat = eye_anatomy_meters({
            "eyeball_radius_mm": r_e * 1000.0,
            "cornea_radius_mm": float(dims_mm.get("cornea_radius_mm", 7.8)) * scale_r,
            "limbus_radius_mm": float(dims_mm.get("limbus_radius_mm", 5.85)) * scale_r,
            "chamber_depth_mm": float(dims_mm.get("chamber_depth_mm", 3.2)) * scale_r,
        })

        poly_set = set(reg["poly_indices"])
        loop_indices = []
        for pi in poly_set:
            poly = me.polygons[pi]
            fc = poly.center - center
            fc_dir = (float(fc.dot(e_u)), float(fc.dot(e_v)))
            for li in poly.loop_indices:
                v_co = me.vertices[me.loops[li].vertex_index].co - center
                a_p = float(v_co.dot(f_vec))
                s_u = float(v_co.dot(e_u))
                s_v = float(v_co.dot(e_v))
                uv_eye.data[li].uv = encode_uv_planar_polar(s_u, s_v, a_p, anat, fallback_dir=fc_dir)
                loop_indices.append(li)
        total_eye_loops += len(loop_indices)
        if loop_indices:
            bake_gaze_uv_from_tangents(me, gaze_local=tuple(f_vec), loop_indices=loop_indices)

    if prev_active and prev_active in me.uv_layers:
        me.uv_layers.active = me.uv_layers[prev_active]
    if prev_render and prev_render in me.uv_layers:
        me.uv_layers[prev_render].active_render = True
    return {
        "uv_eye": UV_MAP_EYE,
        "uv_gaze": UV_MAP_GAZE,
        "preserved_active_uv": prev_active,
        "preserved_render_uv": prev_render,
        "eye_loops": total_eye_loops,
    }


def _find_eye_bone(armature, side: str):
    """Match common left/right eye bone names (Eye.L, eye_L, LeftEye, J_Adj_L_FaceEye, etc.)."""
    if armature is None or armature.type != "ARMATURE":
        return None
    s_u = side.upper()
    candidates = (
        ("Eye.L", "eye.L", "Eye_L", "eye_L", "left_eye", "LeftEye", "DEF-eye.L")
        if s_u == "L"
        else ("Eye.R", "eye.R", "Eye_R", "eye_R", "right_eye", "RightEye", "DEF-eye.R")
    )
    for cname in candidates:
        if cname in armature.data.bones:
            return armature.data.bones[cname]
    return None


def build_eyeball_pair(scene, params: dict, *, mat=None, armature=None, frame_mode: str = "OBJECT", context=None) -> dict:
    """Create anatomical eyeball pair with positive scale, analytic normals & exact bone-head parenting."""
    import bpy
    from mathutils import Matrix, Vector

    p = resolve_eye_params(params)
    anat = eye_anatomy_meters(p)
    ipd_m = max(0.02, float(p["ipd_mm"]) * 1e-3)
    half_ipd = 0.5 * ipd_m
    seg = int(params.get("segments", 48))
    prefix_raw = params.get("name_prefix")
    prefix = sanitize_identifier(str(prefix_raw), prefix="Eye_") if prefix_raw else "Angelo_Eye"

    created = []
    parented_bones = []
    for side, x_pos, mirror_x in (("L", half_ipd, False), ("R", -half_ipd, True)):
        obj_name = f"{prefix}_{side}"
        me = _create_single_eyeball_mesh(f"{obj_name}_Mesh", anat, seg, mirror_x=mirror_x)
        if context is not None and hasattr(context, "track_id"):
            context.track_id(me)
        if mat is not None:
            me.materials.append(mat)
        ob = bpy.data.objects.new(obj_name, me)
        ob.location = Vector((x_pos, 0.0, 0.0))
        ob.scale = Vector((1.0, 1.0, 1.0))
        scene.collection.objects.link(ob)
        if context is not None and hasattr(context, "track_id"):
            context.track_id(ob)

        if bool(params.get("parent_bones", False)) and armature is not None and armature.type == "ARMATURE":
            bone = _find_eye_bone(armature, side)
            if bone is not None:
                # Blender BONE parenting anchors child space at bone TAIL; compensate with matrix_parent_inverse
                # so the eyeball stays world-aligned (-Y gaze) centered exactly at the bone HEAD!
                ob.parent = armature
                ob.parent_type = "BONE"
                ob.parent_bone = bone.name
                bone_tail_mat = bone.matrix_local @ Matrix.Translation((0.0, float(bone.length), 0.0))
                ob.matrix_parent_inverse = (armature.matrix_world @ bone_tail_mat).inverted()
                ob.location = armature.matrix_world @ bone.head_local
                parented_bones.append(bone.name)

        meta = {
            "schema": "angelo_cornea_eye_v1",
            "side": side,
            "frame": frame_mode,
            "preset": p["preset"],
            "dims_mm": {
                "eyeball_radius_mm": p["eyeball_radius_mm"],
                "cornea_radius_mm": p["cornea_radius_mm"],
                "limbus_radius_mm": p["limbus_radius_mm"],
                "chamber_depth_mm": p["chamber_depth_mm"],
            },
            "restore_slots_recorded": False,
            "orig_slot_count": 0,
            "restore_slots": [],
            "added_uvs": [],
        }
        ob[CORNEA_META_PROP] = json.dumps(meta, sort_keys=True)
        stamp_angelo_gen_tag(ob, studio="cornea_eye", gen_id=f"cornea_eye_{side}", input_hash=stable_input_hash(meta))
        created.append(ob)

    return {
        "eye_objects": [o.name for o in created],
        "objects": created,
        "parented_bones": parented_bones,
        "verts_per_eye": len(created[0].data.vertices) if created else 0,
        "polys_per_eye": len(created[0].data.polygons) if created else 0,
        "ipd_mm": round(ipd_m * 1000.0, 2),
    }


__all__ = (
    "CORNEA_META_PROP",
    "bake_eye_uvs_on_existing_mesh",
    "bake_gaze_uv_from_tangents",
    "build_eyeball_pair",
    "check_mesh_has_ngons",
)
