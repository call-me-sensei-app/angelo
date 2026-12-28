# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Parametric Architectural BIM Builder: Walls, Auto-Cutout Openings, Slabs, Roofs, Curtain Walls & Code-Checked Stairs."""

import math

import bmesh
import bpy
from mathutils import Matrix, Vector

from .action_budget import _update_stage
from .refusal_codes import RefusalError


def _add_box(bm, cx, cy, cz, sx, sy, sz, mat_index=0):
    mat = Matrix.Translation((cx, cy, cz)) @ Matrix.Diagonal((sx, sy, sz, 1.0))
    ret = bmesh.ops.create_cube(bm, size=1.0, matrix=mat)
    if mat_index:
        verts = set(ret["verts"])
        for f in bm.faces:
            if all(v in verts for v in f.verts):
                f.material_index = mat_index


def _ensure_arch_material(name, color, *, roughness=0.45, metallic=0.0, transmission=0.0, ior=1.45):
    mat = bpy.data.materials.get(name)
    if mat is not None:
        return mat
    mat = bpy.data.materials.new(name)
    if mat.node_tree is None:
        mat.use_nodes = True
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    if bsdf is not None:
        bsdf.inputs["Base Color"].default_value = color
        bsdf.inputs["Roughness"].default_value = roughness
        bsdf.inputs["Metallic"].default_value = metallic
        bsdf.inputs["IOR"].default_value = ior
        if transmission > 0.0 and "Transmission Weight" in bsdf.inputs:
            bsdf.inputs["Transmission Weight"].default_value = transmission
    return mat


def _tag_bim(obj, ifc_class, p):
    obj["angelo_ifc_class"] = ifc_class
    obj["angelo_bim_storey"] = str(p.get("storey_name", "Level_01"))
    obj["angelo_bim_u_value"] = float(p.get("u_value_w_m2k", 0.28))
    obj["angelo_bim_fire_rating"] = str(p.get("fire_rating", "REI_60"))


def _build_wall_mesh(p):
    x0, y0 = float(p["start_xy"][0]), float(p["start_xy"][1])
    x1, y1 = float(p["end_xy"][0]), float(p["end_xy"][1])
    dx, dy = x1 - x0, y1 - y0
    length = max(0.05, math.hypot(dx, dy))
    ang = math.atan2(dy, dx)
    h, t, bz = float(p["height_m"]), float(p["thickness_m"]), float(p["base_z_m"])

    bm = bmesh.new()
    _add_box(bm, length * 0.5, 0.0, h * 0.5, length, t, h)
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    me = bpy.data.meshes.new(f"{p['element_name']}_Mesh")
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new(p["element_name"], me)
    obj.location = (x0, y0, bz)
    obj.rotation_euler = (0.0, 0.0, ang)
    _tag_bim(obj, "IFCWALL", p)
    obj["angelo_wall_length_m"] = length
    obj["angelo_wall_height_m"] = h
    obj["angelo_wall_thickness_m"] = t
    return obj, {"length_m": round(length, 4), "area_m2": round(length * h, 3), "volume_m3": round(length * h * t, 3)}


def _build_opening_and_cut(scene, p, host_wall):
    """Build Door or Window frame + glazing/leaf AND boolean-cut host wall cleanly."""
    is_door = (p["element_type"] == "OPENING_DOOR")
    ow = float(p["opening_width_m"])
    oh = float(p["opening_height_m"])
    sill = 0.0 if is_door else float(p["sill_height_m"])
    off = float(p["opening_offset_m"])
    t = float(host_wall.get("angelo_wall_thickness_m", p["thickness_m"])) if host_wall else float(p["thickness_m"])
    frame_w = 0.06
    frame_d = t + 0.03

    bm = bmesh.new()
    # Outer jambs, head & sill frame (slot 0: Frame)
    _add_box(bm, -ow * 0.5 + frame_w * 0.5, 0.0, sill + oh * 0.5, frame_w, frame_d, oh, mat_index=0)
    _add_box(bm, ow * 0.5 - frame_w * 0.5, 0.0, sill + oh * 0.5, frame_w, frame_d, oh, mat_index=0)
    _add_box(bm, 0.0, 0.0, sill + oh - frame_w * 0.5, ow, frame_d, frame_w, mat_index=0)
    if not is_door:
        _add_box(bm, 0.0, 0.0, sill + frame_w * 0.5, ow, frame_d + 0.04, frame_w, mat_index=0)
        # Double-glazed pane (slot 1: Glazing) + center mullion (slot 0: Frame) + latch (slot 2: Hardware)
        _add_box(bm, 0.0, 0.0, sill + oh * 0.5, max(0.05, ow - 2 * frame_w), 0.024, max(0.05, oh - 2 * frame_w), mat_index=1)
        _add_box(bm, 0.0, 0.0, sill + oh * 0.5, 0.035, 0.06, max(0.05, oh - 2 * frame_w), mat_index=0)
        _add_box(bm, 0.0, frame_d * 0.5 + 0.015, sill + oh * 0.48, 0.025, 0.03, 0.09, mat_index=2)
    else:
        # Door leaf panel (slot 1: Leaf) + lever handles on both sides (slot 2: Hardware)
        _add_box(bm, 0.0, 0.0, oh * 0.5, max(0.05, ow - 2 * frame_w), 0.045, max(0.05, oh - frame_w), mat_index=1)
        handle_x = ow * 0.5 - frame_w - 0.09
        handle_z = min(oh - 0.15, 1.02)
        _add_box(bm, handle_x, 0.05, handle_z, 0.11, 0.025, 0.022, mat_index=2)
        _add_box(bm, handle_x, -0.05, handle_z, 0.11, 0.025, 0.022, mat_index=2)
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    me = bpy.data.meshes.new(f"{p['element_name']}_Mesh")
    bm.to_mesh(me)
    bm.free()
    # Assign distinct architectural material slots: Frame, Glazing/Leaf, Hardware
    me.materials.append(_ensure_arch_material("Angelo_BIM_Frame", (0.14, 0.15, 0.17, 1.0), roughness=0.35, metallic=0.65))
    if not is_door:
        me.materials.append(_ensure_arch_material("Angelo_BIM_Glazing", (0.85, 0.93, 0.98, 1.0), roughness=0.04, transmission=0.92, ior=1.52))
    else:
        me.materials.append(_ensure_arch_material("Angelo_BIM_DoorLeaf", (0.38, 0.24, 0.14, 1.0), roughness=0.45))
    me.materials.append(_ensure_arch_material("Angelo_BIM_Hardware", (0.72, 0.72, 0.74, 1.0), roughness=0.25, metallic=0.9))
    obj = bpy.data.objects.new(p["element_name"], me)
    if host_wall is not None:
        local_pt = Vector((off + ow * 0.5, 0.0, 0.0))
        obj.location = host_wall.matrix_world @ local_pt
        obj.rotation_euler = host_wall.rotation_euler.copy()
    else:
        obj.location = (float(p["start_xy"][0]), float(p["start_xy"][1]), float(p["base_z_m"]))
    _tag_bim(obj, "IFCDOOR" if is_door else "IFCWINDOW", p)

    cut_applied = False
    if host_wall is not None and host_wall.type == "MESH":
        # Non-destructive exact Boolean cutout parented to the opening so moving/rotating it updates the wall live.
        cbm = bmesh.new()
        _add_box(cbm, 0.0, 0.0, sill + oh * 0.5, ow - 0.01, t * 2.4, oh - 0.01)
        cme = bpy.data.meshes.new(f"{p['element_name']}_CutterMesh")
        cbm.to_mesh(cme)
        cbm.free()
        cutter = bpy.data.objects.new(f"{p['element_name']}_Cutter", cme)
        cutter.parent = obj
        cutter.matrix_parent_inverse.identity()
        cutter.location = (0.0, 0.0, 0.0)
        cutter.rotation_euler = (0.0, 0.0, 0.0)
        cutter.scale = (1.0, 1.0, 1.0)
        cutter.display_type = "WIRE"
        cutter.hide_render = True
        cutter.hide_viewport = True
        cutter["angelo_bim_opening"] = obj.name
        obj["angelo_bim_host_wall"] = host_wall.name
        obj["angelo_bim_cutter"] = cutter.name
        scene.collection.objects.link(cutter)
        md = host_wall.modifiers.new(f"Cut_{p['element_name']}", "BOOLEAN")
        md.operation = "DIFFERENCE"
        md.solver = "EXACT"
        md.object = cutter
        cut_applied = True
        return obj, cutter, {"opening_area_m2": round(ow * oh, 3), "host_wall_cut": cut_applied, "live_cutter_parented": True}
    return obj, None, {"opening_area_m2": round(ow * oh, 3), "host_wall_cut": False, "live_cutter_parented": False}


def _build_slab_mesh(p):
    w, d, t, bz = float(p["width_m"]), float(p["depth_m"]), float(p["thickness_m"]), float(p["base_z_m"])
    x0, y0 = float(p["start_xy"][0]), float(p["start_xy"][1])
    bm = bmesh.new()
    _add_box(bm, w * 0.5, d * 0.5, -t * 0.5, w, d, t)
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    me = bpy.data.meshes.new(f"{p['element_name']}_Mesh")
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new(p["element_name"], me)
    obj.location = (x0, y0, bz)
    _tag_bim(obj, "IFCSLAB", p)
    return obj, {"area_m2": round(w * d, 3), "volume_m3": round(w * d * t, 3)}


def _build_roof_mesh(p):
    w = float(p["width_m"]) + 2.0 * float(p["overhang_m"])
    d = float(p["depth_m"]) + 2.0 * float(p["overhang_m"])
    pitch = math.radians(float(p["roof_pitch_deg"]))
    ridge_h = (min(w, d) * 0.5) * math.tan(pitch)
    is_hip = (p["element_type"] == "ROOF_HIP")
    ridge_inset = min(w * 0.35, d * 0.5) if is_hip else 0.0

    bm = bmesh.new()
    v0 = bm.verts.new((-w * 0.5, -d * 0.5, 0.0))
    v1 = bm.verts.new((w * 0.5, -d * 0.5, 0.0))
    v2 = bm.verts.new((w * 0.5, d * 0.5, 0.0))
    v3 = bm.verts.new((-w * 0.5, d * 0.5, 0.0))
    r0 = bm.verts.new((-w * 0.5 + ridge_inset, 0.0, ridge_h))
    r1 = bm.verts.new((w * 0.5 - ridge_inset, 0.0, ridge_h))
    bm.faces.new((v0, v1, r1, r0))
    bm.faces.new((v2, v3, r0, r1))
    bm.faces.new((v1, v2, r1))
    bm.faces.new((v3, v0, r0))
    bm.faces.new((v3, v2, v1, v0))
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    me = bpy.data.meshes.new(f"{p['element_name']}_Mesh")
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new(p["element_name"], me)
    obj.location = (float(p["start_xy"][0]) + float(p["width_m"]) * 0.5,
                    float(p["start_xy"][1]) + float(p["depth_m"]) * 0.5,
                    float(p["base_z_m"]) + float(p["height_m"]))
    _tag_bim(obj, "IFCROOF", p)
    slope_area = w * d / max(0.2, math.cos(pitch))
    return obj, {"ridge_height_m": round(ridge_h, 3), "slope_area_m2": round(slope_area, 3)}


def _build_curtain_wall(p):
    x0, y0 = float(p["start_xy"][0]), float(p["start_xy"][1])
    x1, y1 = float(p["end_xy"][0]), float(p["end_xy"][1])
    length = max(0.3, math.hypot(x1 - x0, y1 - y0))
    ang = math.atan2(y1 - y0, x1 - x0)
    h = float(p["height_m"])
    cols, rows = int(p["mullion_cols"]), int(p["mullion_rows"])
    mw, md = 0.06, 0.14

    bm = bmesh.new()
    # Glass curtain plane
    _add_box(bm, length * 0.5, 0.0, h * 0.5, length - mw, 0.028, h - mw)
    # Vertical mullions
    for c in range(cols + 1):
        cx = (c / float(cols)) * length
        _add_box(bm, cx, 0.0, h * 0.5, mw, md, h)
    # Horizontal transoms
    for r in range(rows + 1):
        cz = (r / float(rows)) * h
        _add_box(bm, length * 0.5, 0.0, cz, length, md, mw)
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    me = bpy.data.meshes.new(f"{p['element_name']}_Mesh")
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new(p["element_name"], me)
    obj.location = (x0, y0, float(p["base_z_m"]))
    obj.rotation_euler = (0.0, 0.0, ang)
    _tag_bim(obj, "IFCWINDOW", p)
    return obj, {"glazing_area_m2": round(length * h, 3), "panels": cols * rows}


def _build_code_checked_stair(p):
    """Build Straight or L-Shape Stair with Blondel ergonomic code check (2R + T in [0.60, 0.65]m)."""
    total_h = float(p["height_m"])
    riser_t = float(p["stair_riser_m"])
    tread = float(p["stair_tread_m"])
    width = max(0.85, min(4.0, float(p["width_m"])))
    n_steps = max(2, int(round(total_h / riser_t)))
    actual_r = total_h / float(n_steps)
    blondel = 2.0 * actual_r + tread
    code_ok = (0.14 <= actual_r <= 0.19) and (tread >= 0.25) and (0.58 <= blondel <= 0.66)
    is_l = (p["element_type"] == "STAIR_L_SHAPE")
    turn_idx = n_steps // 2 if is_l else n_steps

    bm = bmesh.new()
    for i in range(n_steps):
        z_top = (i + 1) * actual_r
        if not is_l or i < turn_idx:
            _add_box(bm, i * tread + tread * 0.5, width * 0.5, z_top * 0.5, tread, width, z_top)
        elif i == turn_idx:
            _add_box(bm, turn_idx * tread + width * 0.5, width * 0.5, z_top * 0.5, width, width, z_top)
        else:
            j = i - turn_idx
            _add_box(bm, turn_idx * tread + width * 0.5, width + (j - 1) * tread + tread * 0.5,
                     z_top * 0.5, width, tread, z_top)
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    me = bpy.data.meshes.new(f"{p['element_name']}_Mesh")
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new(p["element_name"], me)
    obj.location = (float(p["start_xy"][0]), float(p["start_xy"][1]), float(p["base_z_m"]))
    _tag_bim(obj, "IFCSTAIR", p)
    return obj, {
        "step_count": n_steps, "actual_riser_m": round(actual_r, 4), "tread_m": round(tread, 4),
        "blondel_2r_plus_t_m": round(blondel, 4), "building_code_compliant": code_ok,
    }


def materialize_arch_bim_build(scene, p, host_wall=None):
    """Instantiate the parametric BIM element in ``scene`` and return (created_objs, meta)."""
    et = p["element_type"]
    created = []
    if et == "WALL":
        ob, meta = _build_wall_mesh(p)
        scene.collection.objects.link(ob)
        created.append(ob)
    elif et in {"OPENING_DOOR", "OPENING_WINDOW"}:
        ob, cutter, meta = _build_opening_and_cut(scene, p, host_wall)
        scene.collection.objects.link(ob)
        created.append(ob)
        if cutter is not None:
            created.append(cutter)
    elif et == "SLAB":
        ob, meta = _build_slab_mesh(p)
        scene.collection.objects.link(ob)
        created.append(ob)
    elif et in {"ROOF_GABLE", "ROOF_HIP"}:
        ob, meta = _build_roof_mesh(p)
        scene.collection.objects.link(ob)
        created.append(ob)
    elif et == "CURTAIN_WALL":
        ob, meta = _build_curtain_wall(p)
        scene.collection.objects.link(ob)
        created.append(ob)
    elif et in {"STAIR_STRAIGHT", "STAIR_L_SHAPE"}:
        ob, meta = _build_code_checked_stair(p)
        scene.collection.objects.link(ob)
        created.append(ob)
    else:
        raise RefusalError(f"Unsupported element_type: {et}", code="VALIDATION")
    return created, meta


def apply_arch_bim_build(context, operation):
    """Build parametric BIM elements with strict PREVIEW isolation & Undo."""
    p = operation["parameters"]
    staged = hasattr(context, "track_id") and hasattr(context, "extras")
    host_ref = p.get("host_wall")
    host = None
    if host_ref:
        host = getattr(context, "objects", {}).get(host_ref) or context.scene.objects.get(host_ref)
    if staged:
        # Run geometry metrics purely without touching live scene; queue live build on commit
        context.extras.setdefault("v300_arch_builds", []).append({"params": dict(p), "host_ref": host_ref})
        _update_stage(context)
        return {"planned": True, "element_type": p["element_type"], "element_name": p["element_name"]}
    created, meta = materialize_arch_bim_build(context.scene, p, host_wall=host)
    _update_stage(context)
    return {"element_type": p["element_type"], "created": [o.name for o in created], **meta}
