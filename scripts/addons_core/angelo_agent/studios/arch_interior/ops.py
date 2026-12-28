# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender operators & kernels for Architecture & Interior Design Suite."""

import base64
import csv
import html as _html
import json
import math
from pathlib import Path
import random
import struct
import time
import zlib

import bmesh
import bpy
from mathutils import Matrix, Vector
import numpy as np

from ...action_budget import _update_stage
from ...studio_command_palette import resolve_project_output_dir
from ...ui_shell.receipts import make_error_receipt, make_success_receipt
from ...v300_path_guard import require_read_path, require_write_path

KELVIN_RGB = {
    "WARM_2700K": (1.0, 0.72, 0.44),
    "NEUTRAL_3500K": (1.0, 0.85, 0.68),
    "DAYLIGHT_5000K": (1.0, 0.96, 0.92),
    "OVERCAST_6500K": (0.88, 0.94, 1.0),
}
SQM_TO_SQFT = 10.7639104167


def _maybe_update_stage(context):
    if hasattr(context, "track_id") or getattr(context, "is_live_card", False):
        _update_stage(context)
    elif hasattr(context, "view_layer") and context.view_layer is not None:
        context.view_layer.update()


def _polygon_area_perimeter(pts):
    """Signed area (m^2) and perimeter (m) of a closed 2D polygon."""
    n = len(pts)
    if n < 3:
        return 0.0, 0.0
    area2 = 0.0
    perim = 0.0
    for i in range(n):
        x0, y0 = float(pts[i][0]), float(pts[i][1])
        x1, y1 = float(pts[(i + 1) % n][0]), float(pts[(i + 1) % n][1])
        area2 += x0 * y1 - x1 * y0
        perim += math.hypot(x1 - x0, y1 - y0)
    return abs(area2) * 0.5, perim


def _ensure_arch_mat(name, base_rgb, roughness=0.45, metallic=0.0):
    mat = bpy.data.materials.get(name)
    if mat is not None:
        return mat
    mat = bpy.data.materials.new(name)
    if mat.node_tree is None:
        mat.use_nodes = True
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    if bsdf is not None:
        bsdf.inputs["Base Color"].default_value = (*base_rgb, 1.0)
        bsdf.inputs["Roughness"].default_value = roughness
        bsdf.inputs["Metallic"].default_value = metallic
    return mat


def _make_gi_safe_cutaway_material(base_mat=None):
    """Build Light Path -> Is Camera Ray -> Transparent BSDF wall cutaway (preserving original wall color/roughness & GI)."""
    if base_mat is not None and base_mat.name.endswith("_GICutaway"):
        return base_mat
    base_col = (0.86, 0.85, 0.82, 1.0)
    base_rgh = 0.72
    if base_mat is not None and base_mat.node_tree:
        b_bsdf = base_mat.node_tree.nodes.get("Principled BSDF")
        if b_bsdf is not None:
            if "Base Color" in b_bsdf.inputs:
                c = b_bsdf.inputs["Base Color"].default_value
                base_col = (float(c[0]), float(c[1]), float(c[2]), 1.0)
            if "Roughness" in b_bsdf.inputs:
                base_rgh = float(b_bsdf.inputs["Roughness"].default_value)
    mname = f"{base_mat.name}_GICutaway" if base_mat is not None else "Angelo_Wall_GICutaway"
    mat = bpy.data.materials.get(mname) or bpy.data.materials.new(mname)
    if mat.node_tree is None:
        mat.use_nodes = True
    mat.use_backface_culling = True
    if hasattr(mat, "blend_method"):
        try:
            mat.blend_method = "CLIP"
        except Exception:
            pass
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    mix = nt.nodes.new("ShaderNodeMixShader")
    lp = nt.nodes.new("ShaderNodeLightPath")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Base Color"].default_value = base_col
    bsdf.inputs["Roughness"].default_value = base_rgh
    transp = nt.nodes.new("ShaderNodeBsdfTransparent")
    # Camera Ray = 1 -> Transparent (see right inside the room); Diffuse/Glossy/Shadow Ray = 0 -> Solid Wall (GI intact!)
    nt.links.new(lp.outputs["Is Camera Ray"], mix.inputs["Fac"])
    nt.links.new(bsdf.outputs["BSDF"], mix.inputs[1])
    nt.links.new(transp.outputs["BSDF"], mix.inputs[2])
    nt.links.new(mix.outputs["Shader"], out.inputs["Surface"])
    return mat


def restore_gi_cutaway_walls(scene, wall_names=None):
    """Losslessly restore original wall materials & per-face material indices after GI cutaway."""
    targets = []
    if wall_names:
        for wn in wall_names:
            wo = scene.objects.get(wn)
            if wo is not None and wo.type == "MESH":
                targets.append(wo)
    else:
        targets = [o for o in scene.objects if o.type == "MESH" and o.get("angelo_gi_cutaway")]
    restored = []
    for wo in targets:
        prev_raw = wo.get("angelo_gi_prev_materials_v1")
        fake_raw = wo.get("angelo_gi_prev_fake_users_v1")
        fake_map = json.loads(fake_raw) if isinstance(fake_raw, str) and fake_raw.startswith("{") else {}
        if isinstance(prev_raw, str) and prev_raw.startswith("["):
            names = json.loads(prev_raw)
            wo.data.materials.clear()
            for mn in names:
                mt = bpy.data.materials.get(mn) if mn else None
                wo.data.materials.append(mt)
                if mt is not None and mn in fake_map:
                    mt.use_fake_user = bool(fake_map[mn])
            wo.pop("angelo_gi_prev_materials_v1", None)
        wo.pop("angelo_gi_prev_fake_users_v1", None)
        idx_raw = wo.get("angelo_gi_prev_mat_indices_v1")
        if isinstance(idx_raw, str) and idx_raw.startswith("["):
            indices = json.loads(idx_raw)
            if len(indices) == len(wo.data.polygons) and len(wo.data.materials) > 0:
                max_s = len(wo.data.materials) - 1
                wo.data.polygons.foreach_set("material_index", [max(0, min(max_s, int(iv))) for iv in indices])
            wo.pop("angelo_gi_prev_mat_indices_v1", None)
        wo.pop("angelo_gi_cutaway", None)
        restored.append(wo.name)
    return {"restored_walls": restored, "count": len(restored)}


def _build_box_mesh(scene, name, sx, sy, sz, location=(0, 0, 0), rotation_z=0.0, mat=None):
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    for v in bm.verts:
        v.co.x *= float(sx)
        v.co.y *= float(sy)
        v.co.z *= float(sz)
    me = bpy.data.meshes.new(f"{name}_Mesh")
    bm.to_mesh(me)
    bm.free()
    if mat is not None:
        me.materials.append(mat)
    ob = bpy.data.objects.new(name, me)
    ob.location = Vector(location)
    ob.rotation_euler = (0.0, 0.0, float(rotation_z))
    scene.collection.objects.link(ob)
    return ob


_MAX_DXF_BYTES = 25 * 1024 * 1024
_MAX_DXF_VERTS = 10_000


def _csv_safe(val):
    s = str(val)
    if s and s[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + s
    return s


def _json_for_script_tag(obj):
    return (
        json.dumps(obj)
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def _parse_dxf_2d_polygon(dxf_path, scale):
    """Extract ordered 2D vertices from ASCII DXF ENTITIES section (LWPOLYLINE or chained LINE)."""
    p = Path(require_read_path(dxf_path))
    if p.stat().st_size > _MAX_DXF_BYTES:
        raise ValueError(f"DXF file exceeds 25 MB safety limit: {p.name}")
    txt = p.read_text(encoding="utf-8", errors="replace").splitlines()
    in_entities = False
    has_section_marker = any(line.strip() == "SECTION" for line in txt[:200])
    if not has_section_marker:
        in_entities = True  # Minimal DXF fragment containing raw entity records

    cur_entity = ""
    lw_pts = []
    line_segs = []
    cur_x = cur_y = cur_x2 = cur_y2 = None
    i = 0
    while i + 1 < len(txt) and (len(lw_pts) + len(line_segs) * 2) < _MAX_DXF_VERTS:
        code = txt[i].strip()
        val = txt[i + 1].strip()
        i += 2
        if code == "0":
            # Flush pending LINE entity
            if cur_entity == "LINE" and cur_x is not None and cur_y is not None and cur_x2 is not None and cur_y2 is not None:
                line_segs.append(([cur_x, cur_y], [cur_x2, cur_y2]))
            cur_x = cur_y = cur_x2 = cur_y2 = None
            uval = val.upper()
            if uval == "ENDSEC":
                in_entities = False
                cur_entity = ""
            elif uval == "SECTION":
                cur_entity = "SECTION"
            else:
                cur_entity = uval
            continue
        if cur_entity == "SECTION" and code == "2":
            in_entities = (val.upper() == "ENTITIES")
            continue
        if not in_entities:
            continue
        if cur_entity in {"LWPOLYLINE", "POLYLINE", "VERTEX"}:
            if code == "10":
                try:
                    cur_x = float(val) * scale
                except ValueError:
                    cur_x = None
            elif code == "20" and cur_x is not None:
                try:
                    lw_pts.append([cur_x, float(val) * scale])
                except ValueError:
                    pass
                cur_x = None
        elif cur_entity == "LINE":
            try:
                if code == "10":
                    cur_x = float(val) * scale
                elif code == "20":
                    cur_y = float(val) * scale
                elif code == "11":
                    cur_x2 = float(val) * scale
                elif code == "21":
                    cur_y2 = float(val) * scale
            except ValueError:
                pass
    if cur_entity == "LINE" and cur_x is not None and cur_y is not None and cur_x2 is not None and cur_y2 is not None:
        line_segs.append(([cur_x, cur_y], [cur_x2, cur_y2]))

    pts = lw_pts
    if len(pts) < 3 and line_segs:
        # Chain LINE segments greedily by endpoint proximity into an ordered polygon loop
        remaining = list(line_segs)
        chain = [remaining[0][0], remaining[0][1]]
        remaining.pop(0)
        while remaining and len(chain) < _MAX_DXF_VERTS:
            end = chain[-1]
            best_i = -1
            best_d = 0.05
            flip = False
            for idx, (a, b) in enumerate(remaining):
                da = math.hypot(a[0] - end[0], a[1] - end[1])
                db = math.hypot(b[0] - end[0], b[1] - end[1])
                if da < best_d:
                    best_d, best_i, flip = da, idx, False
                if db < best_d:
                    best_d, best_i, flip = db, idx, True
            if best_i < 0:
                break
            a, b = remaining.pop(best_i)
            chain.append(a if flip else b)
        pts = chain

    clean = []
    for pt in pts:
        if not clean or math.hypot(pt[0] - clean[-1][0], pt[1] - clean[-1][1]) > 1e-4:
            clean.append(pt)
    if len(clean) >= 2 and math.hypot(clean[0][0] - clean[-1][0], clean[0][1] - clean[-1][1]) < 1e-4:
        clean.pop()
    if len(clean) < 3:
        raise ValueError(f"DXF '{p.name}' did not contain a valid closed 2D polygon (>= 3 vertices) in ENTITIES.")
    return clean


def build_floor_plan_bim(scene, p):
    """Convert calibrated 2D floor plan polygon or DXF into editable BIM walls + floor slab with provenance tags."""
    rname = str(p.get("room_name") or "LivingRoom")
    scale = float(p.get("scale_m_per_unit", 1.0))
    pts = []
    if p.get("dxf_path"):
        pts = _parse_dxf_2d_polygon(p["dxf_path"], scale)
        default_prov = "inferred"
    else:
        raw_poly = p.get("room_polygon") or []
        if len(raw_poly) >= 3:
            pts = [[float(xy[0]) * scale, float(xy[1]) * scale] for xy in raw_poly]
            default_prov = "MEASURED"
        else:
            w, d = float(p.get("room_width_m", 4.5)), float(p.get("room_depth_m", 3.6))
            pts = [[-0.5 * w, -0.5 * d], [0.5 * w, -0.5 * d], [0.5 * w, 0.5 * d], [-0.5 * w, 0.5 * d]]
            default_prov = "INFERRED"

    area_m2, perim_m = _polygon_area_perimeter(pts)
    wh = float(p.get("wall_height_m", 2.8))
    wt = float(p.get("wall_thickness_m", 0.18))
    prov = str(p.get("provenance") or default_prov)
    mat_wall = _ensure_arch_mat("Angelo_Arch_PlasterWall", (0.88, 0.87, 0.84), roughness=0.72)
    mat_slab = _ensure_arch_mat("Angelo_Arch_FloorSlab", (0.58, 0.54, 0.49), roughness=0.62)

    wall_names = []
    n = len(pts)
    for i in range(n):
        x0, y0 = pts[i]
        x1, y1 = pts[(i + 1) % n]
        seg_len = math.hypot(x1 - x0, y1 - y0)
        if seg_len < 0.05:
            continue
        ang = math.atan2(y1 - y0, x1 - x0)
        mx, my = 0.5 * (x0 + x1), 0.5 * (y0 + y1)
        wobj = _build_box_mesh(scene, f"{rname}_Wall_{i + 1:02d}", seg_len + wt, wt, wh, (mx, my, wh * 0.5), ang, mat_wall)
        wobj["angelo_ifc_class"] = "IFCWALL"
        wobj["angelo_bim_room"] = rname
        wobj["angelo_provenance"] = prov
        wobj["angelo_wall_length_m"] = round(seg_len, 4)
        wall_names.append(wobj.name)

    # Closed-loop Floor Slab mesh
    bm = bmesh.new()
    bverts = [bm.verts.new((pt[0], pt[1], 0.0)) for pt in pts]
    if len(bverts) >= 3:
        f = bm.faces.new(bverts)
        bmesh.ops.extrude_face_region(bm, geom=[f])
        for v in bm.verts:
            if v not in bverts:
                v.co.z = -0.15
    me = bpy.data.meshes.new(f"{rname}_FloorSlab_Mesh")
    bm.to_mesh(me)
    bm.free()
    me.materials.append(mat_slab)
    slab = bpy.data.objects.new(f"{rname}_FloorSlab", me)
    slab["angelo_ifc_class"] = "IFCSLAB"
    slab["angelo_bim_room"] = rname
    slab["angelo_provenance"] = prov
    slab["angelo_room_area_m2"] = round(area_m2, 3)
    slab["angelo_room_area_sqft"] = round(area_m2 * SQM_TO_SQFT, 2)
    slab["angelo_room_perimeter_m"] = round(perim_m, 3)
    slab["angelo_room_polygon_json"] = json.dumps(pts)
    scene.collection.objects.link(slab)

    return {
        "room_name": rname,
        "closed_loop_valid": area_m2 > 0.1,
        "area_m2": round(area_m2, 3),
        "area_sqft": round(area_m2 * SQM_TO_SQFT, 2),
        "perimeter_m": round(perim_m, 3),
        "provenance": prov,
        "walls": wall_names,
        "slab": slab.name,
    }


def setup_one_click_interior_shot(scene, p):
    """Create 2-point architectural perspective camera + GI-safe wall cutaway + Kelvin interior lighting."""
    loc = Vector(p.get("camera_location", [0.0, -3.2, 1.5]))
    tgt = Vector(p.get("camera_target", [0.0, 1.0, 1.4]))
    lens = float(p.get("focal_length_mm", 24.0))
    kelvin_key = str(p.get("kelvin_preset") or "WARM_2700K").upper()
    rgb = KELVIN_RGB.get(kelvin_key, KELVIN_RGB["WARM_2700K"])

    # Exact 2-point perspective: camera gaze stays strictly horizontal (X-rot = 90 deg, Y-rot = 0)
    # and vertical framing uses optical lens shift_y so every vertical wall edge stays 100% plumb!
    horiz = Vector((tgt.x - loc.x, tgt.y - loc.y, 0.0))
    h_dist = max(0.2, horiz.length)
    yaw = math.atan2(-horiz.x, horiz.y)  # Blender camera looks down -Z with +Y up when rot_x=pi/2
    dz = tgt.z - loc.z
    shift_y = max(-0.45, min(0.45, (dz / h_dist) * (lens / 36.0)))

    cam_data = bpy.data.cameras.new("Angelo_Interior_2PtCam_Data")
    cam_data.lens = lens
    cam_data.shift_y = shift_y
    cam_obj = bpy.data.objects.new("Angelo_Interior_2PtCam", cam_data)
    cam_obj.location = loc
    cam_obj.rotation_euler = (math.pi * 0.5, 0.0, yaw)
    scene.collection.objects.link(cam_obj)
    scene.camera = cam_obj

    # Kelvin Architectural Area Key Light + Fill Bounce
    l_data = bpy.data.lights.new(f"Angelo_ArchLight_{kelvin_key}", type="AREA")
    l_data.energy = 180.0
    l_data.size = 1.6
    l_data.color = rgb
    l_obj = bpy.data.objects.new(f"Angelo_ArchLight_{kelvin_key}", l_data)
    l_obj.location = Vector((tgt.x, tgt.y, max(loc.z + 1.0, 2.55)))
    l_obj.rotation_euler = (0.0, 0.0, 0.0)
    scene.collection.objects.link(l_obj)

    # Apply reversible GI-safe camera-ray wall cutaway shader on specified walls (preserving original materials!)
    cut_names = list(p.get("cutaway_walls") or [])
    missing_walls = [wn for wn in cut_names if (scene.objects.get(wn) is None or scene.objects.get(wn).type != "MESH")]
    if missing_walls:
        raise ValueError(f"Unknown or non-mesh cutaway wall(s): {missing_walls}")
    cut_applied = []
    for wn in cut_names:
        wo = scene.objects.get(wn)
        if "angelo_gi_prev_materials_v1" not in wo:
            slot_names = []
            fake_map = {}
            for mt in wo.data.materials:
                if mt is not None:
                    fake_map[mt.name] = bool(mt.use_fake_user)
                    mt.use_fake_user = True
                    slot_names.append(mt.name)
                else:
                    slot_names.append("")
            wo["angelo_gi_prev_materials_v1"] = json.dumps(slot_names)
            wo["angelo_gi_prev_fake_users_v1"] = json.dumps(fake_map)
            n_p = len(wo.data.polygons)
            if n_p > 0:
                pi = np.empty(n_p, dtype=np.int32)
                wo.data.polygons.foreach_get("material_index", pi)
                wo["angelo_gi_prev_mat_indices_v1"] = json.dumps(pi.tolist())
        base_m = wo.data.materials[0] if wo.data.materials else None
        cmat = _make_gi_safe_cutaway_material(base_m)
        wo.data.materials.clear()
        wo.data.materials.append(cmat)
        wo["angelo_gi_cutaway"] = True
        cut_applied.append(wo.name)

    return {
        "camera": cam_obj.name,
        "focal_length_mm": lens,
        "two_point_tilt_deg": 0.0,
        "shift_y": round(shift_y, 4),
        "kelvin_preset": kelvin_key,
        "light_rgb": list(rgb),
        "light_object": l_obj.name,
        "gi_cutaway_walls": cut_applied,
    }


def _point_in_poly_2d(px, py, poly):
    inside = False
    n = len(poly)
    j = n - 1
    for i in range(n):
        xi, yi = float(poly[i][0]), float(poly[i][1])
        xj, yj = float(poly[j][0]), float(poly[j][1])
        if ((yi > py) != (yj > py)) and (px < (xj - xi) * (py - yi) / max(1e-12, (yj - yi) if abs(yj - yi) > 1e-12 else 1e-12) + xi):
            inside = not inside
        j = i
    return inside


def build_floor_generator(scene, p):
    """Parametric FloorGenerator (HERRINGBONE, CHEVRON, STAGGERED_PLANK) with polygon clipping & honest coverage."""
    pattern = str(p.get("floor_pattern") or "HERRINGBONE").upper()
    raw_poly = p.get("room_polygon") or []
    poly = [(float(xy[0]), float(xy[1])) for xy in raw_poly] if len(raw_poly) >= 3 else None
    if poly is not None:
        xs = [pt[0] for pt in poly]
        ys = [pt[1] for pt in poly]
        min_x, max_x = min(xs), max(xs)
        min_y, max_y = min(ys), max(ys)
        rw, rd = max(0.5, max_x - min_x), max(0.5, max_y - min_y)
        cx_off, cy_off = 0.5 * (min_x + max_x), 0.5 * (min_y + max_y)
        target_area, _ = _polygon_area_perimeter(poly)
    else:
        rw = float(p.get("room_width_m", 4.5))
        rd = float(p.get("room_depth_m", 3.6))
        cx_off, cy_off = 0.0, 0.0
        target_area = rw * rd
    pl = max(0.15, float(p.get("plank_length_m", 0.60)))
    pw = max(0.04, float(p.get("plank_width_m", 0.12)))
    gap = max(0.0005, float(p.get("plank_gap_m", 0.002)))
    thick = 0.018
    rng = random.Random(42)

    bm = bmesh.new()
    uv_lay = bm.loops.layers.uv.verify()
    plank_count = 0
    attempted_planks = 0
    max_planks = 2500

    def _add_plank(cx, cy, length, width, angle_rad, skew_x=0.0):
        nonlocal plank_count, attempted_planks
        wcx, wcy = cx + cx_off, cy + cy_off
        if poly is not None and not _point_in_poly_2d(wcx, wcy, poly):
            return
        attempted_planks += 1
        if plank_count >= max_planks:
            return
        hl, hw = 0.5 * (length - gap), 0.5 * (width - gap)
        if hl <= 0.005 or hw <= 0.005:
            return
        z_jit = rng.uniform(-0.0004, 0.0004)
        ca, sa = math.cos(angle_rad), math.sin(angle_rad)
        corners_2d = [(-hl + skew_x, -hw), (hl + skew_x, -hw), (hl - skew_x, hw), (-hl - skew_x, hw)]
        bot, top = [], []
        for lx, ly in corners_2d:
            wx = wcx + lx * ca - ly * sa
            wy = wcy + lx * sa + ly * ca
            bot.append(bm.verts.new((wx, wy, 0.0)))
            top.append(bm.verts.new((wx, wy, thick + z_jit)))
        faces = [
            bm.faces.new(top),
            bm.faces.new(list(reversed(bot))),
            bm.faces.new((bot[0], bot[1], top[1], top[0])),
            bm.faces.new((bot[1], bot[2], top[2], top[1])),
            bm.faces.new((bot[2], bot[3], top[3], top[2])),
            bm.faces.new((bot[3], bot[0], top[0], top[3])),
        ]
        uo, vo = rng.uniform(0.0, 0.7), rng.uniform(0.0, 0.7)
        for f in faces:
            for idx, lp in enumerate(f.loops):
                lp[uv_lay].uv = (uo + 0.25 * (idx in (1, 2)), vo + 0.25 * (idx in (2, 3)))
        plank_count += 1

    if pattern == "HERRINGBONE":
        step = pl * 0.7071
        cols = max(1, int(math.ceil(rw / step)) + 1)
        rows = max(1, int(math.ceil(rd / (pw * 1.4142))) + 1)
        for c in range(cols):
            for r in range(rows):
                ang = math.radians(45.0 if (c % 2 == 0) else -45.0)
                cx = -0.5 * rw + c * step
                cy = -0.5 * rd + r * (pw * 1.4142) + (0.5 * pw if c % 2 else 0.0)
                if abs(cx) <= 0.5 * rw + pl * 0.5 and abs(cy) <= 0.5 * rd + pl * 0.5:
                    _add_plank(cx, cy, pl, pw, ang)
    elif pattern == "CHEVRON":
        step_x = pl * 0.7071
        step_y = pw * 1.4142
        cols = max(1, int(math.ceil(rw / step_x)) + 1)
        rows = max(1, int(math.ceil(rd / step_y)) + 1)
        for c in range(cols):
            sgn = 1.0 if (c % 2 == 0) else -1.0
            for r in range(rows):
                cx = -0.5 * rw + c * step_x
                cy = -0.5 * rd + r * step_y
                _add_plank(cx, cy, pl, pw, math.radians(45.0 * sgn), skew_x=pw * 0.45 * sgn)
    else:  # STAGGERED_PLANK
        rows = max(1, int(math.ceil(rd / pw)))
        cols = max(1, int(math.ceil(rw / pl)) + 1)
        for r in range(rows):
            stagger = (r % 3) * (pl / 3.0)
            cy = -0.5 * rd + (r + 0.5) * pw
            for c in range(cols):
                cx = -0.5 * rw + c * pl - stagger + 0.5 * pl
                if cx - 0.5 * pl < 0.5 * rw and cx + 0.5 * pl > -0.5 * rw:
                    _add_plank(cx, cy, pl, pw, 0.0)

    me = bpy.data.meshes.new(f"Angelo_Floor_{pattern}_Mesh")
    bm.to_mesh(me)
    bm.free()
    mat_oak = _ensure_arch_mat("Angelo_Arch_OakPlank", (0.56, 0.41, 0.26), roughness=0.42)
    me.materials.append(mat_oak)
    obj = bpy.data.objects.new(f"Angelo_Floor_{pattern}", me)
    obj["angelo_ifc_class"] = "IFCCOVERING"
    obj["angelo_ffe_category"] = "Flooring"
    obj["angelo_floor_pattern"] = pattern
    obj["angelo_plank_count"] = plank_count
    covered_m2 = round(min(target_area, plank_count * pl * pw), 3)
    obj["angelo_floor_area_m2"] = covered_m2
    scene.collection.objects.link(obj)
    return {
        "object": obj.name, "pattern": pattern, "plank_count": plank_count,
        "capped": attempted_planks > max_planks,
        "area_m2": round(target_area, 3),
        "covered_area_m2": covered_m2,
        "area_sqft": round(covered_m2 * SQM_TO_SQFT, 2),
    }


def build_molding_or_millwork(scene, p):
    """Build parametric Baseboards/Crown Molding OR Cabinetry/Millwork with doors, countertop & handles."""
    mtype = str(p.get("millwork_type") or "BASE_CABINET").upper()
    w = float(p.get("millwork_width_m", 2.4))
    h = float(p.get("millwork_height_m", 0.88))
    d = float(p.get("millwork_depth_m", 0.60))
    mods = max(1, int(p.get("module_count", 4)))

    if mtype in {"BASEBOARD", "CROWN_MOLDING"}:
        rw, rd = float(p.get("room_width_m", 4.5)), float(p.get("room_depth_m", 3.6))
        z_base = 0.0 if mtype == "BASEBOARD" else (float(p.get("wall_height_m", 2.8)) - 0.12)
        mh = 0.11 if mtype == "BASEBOARD" else 0.12
        md = 0.022 if mtype == "BASEBOARD" else 0.08
        mat = _ensure_arch_mat("Angelo_Arch_TrimWhite", (0.94, 0.93, 0.90), roughness=0.35)
        bm = bmesh.new()
        segs = [
            ((-0.5 * rw, -0.5 * rd), (0.5 * rw, -0.5 * rd)),
            ((0.5 * rw, -0.5 * rd), (0.5 * rw, 0.5 * rd)),
            ((0.5 * rw, 0.5 * rd), (-0.5 * rw, 0.5 * rd)),
            ((-0.5 * rw, 0.5 * rd), (-0.5 * rw, -0.5 * rd)),
        ]
        for (x0, y0), (x1, y1) in segs:
            slen = math.hypot(x1 - x0, y1 - y0)
            ang = math.atan2(y1 - y0, x1 - x0)
            mat_x = Matrix.Translation(((x0 + x1) * 0.5, (y0 + y1) * 0.5, z_base + mh * 0.5)) @ Matrix.Rotation(ang, 4, "Z") @ Matrix.Diagonal((slen, md, mh, 1.0))
            bmesh.ops.create_cube(bm, size=1.0, matrix=mat_x)
        me = bpy.data.meshes.new(f"Angelo_{mtype}_Mesh")
        bm.to_mesh(me)
        bm.free()
        me.materials.append(mat)
        ob = bpy.data.objects.new(f"Angelo_{mtype}", me)
        ob["angelo_ifc_class"] = "IFCCOVERING"
        ob["angelo_ffe_category"] = "Molding"
        scene.collection.objects.link(ob)
        return {"object": ob.name, "millwork_type": mtype, "linear_m": round(2.0 * (rw + rd), 3)}

    # Parametric Cabinetry / Millwork (carcass + toe-kick + modular doors + countertop + brass handles)
    mat_cab = _ensure_arch_mat("Angelo_Millwork_Lacquer", (0.88, 0.87, 0.84), roughness=0.34)
    mat_top = _ensure_arch_mat("Angelo_Millwork_QuartzTop", (0.92, 0.91, 0.89), roughness=0.16)
    mat_hw = _ensure_arch_mat("Angelo_Millwork_Brass", (0.82, 0.66, 0.30), roughness=0.22, metallic=0.95)
    bm = bmesh.new()
    toe_h = 0.10 if mtype in {"BASE_CABINET", "KITCHEN_ISLAND"} else 0.0
    top_t = 0.035 if mtype in {"BASE_CABINET", "KITCHEN_ISLAND"} else 0.02
    body_h = max(0.2, h - toe_h - top_t)

    # Toe-kick recessed slightly
    if toe_h > 0.0:
        bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Translation((0.0, 0.04, toe_h * 0.5)) @ Matrix.Diagonal((w - 0.04, d - 0.08, toe_h, 1.0)))
    # Carcass
    bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Translation((0.0, 0.0, toe_h + body_h * 0.5)) @ Matrix.Diagonal((w, d - 0.025, body_h, 1.0)))
    # Countertop with 2.5cm front overhang
    top_res = bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Translation((0.0, -0.012, toe_h + body_h + top_t * 0.5)) @ Matrix.Diagonal((w + 0.04, d + 0.03, top_t, 1.0)))
    for v in top_res["verts"]:
        for f in v.link_faces:
            f.material_index = 1

    # Modular Shaker Doors + Brass Handles
    mod_w = w / float(mods)
    for i in range(mods):
        cx = -0.5 * w + (i + 0.5) * mod_w
        bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Translation((cx, -0.5 * d, toe_h + body_h * 0.5)) @ Matrix.Diagonal((mod_w - 0.006, 0.02, body_h - 0.01, 1.0)))
        hx = cx + (mod_w * 0.35 if i % 2 == 0 else -mod_w * 0.35)
        hw_res = bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Translation((hx, -0.5 * d - 0.022, toe_h + body_h * 0.78)) @ Matrix.Diagonal((0.014, 0.025, 0.14, 1.0)))
        for v in hw_res["verts"]:
            for f in v.link_faces:
                f.material_index = 2

    me = bpy.data.meshes.new(f"Angelo_{mtype}_Mesh")
    bm.to_mesh(me)
    bm.free()
    for m in (mat_cab, mat_top, mat_hw):
        me.materials.append(m)
    ob = bpy.data.objects.new(f"Angelo_{mtype}", me)
    ob["angelo_ifc_class"] = "IFCFURNITURE"
    ob["angelo_ffe_category"] = "Millwork"
    ob["angelo_millwork_modules"] = mods
    scene.collection.objects.link(ob)
    return {"object": ob.name, "millwork_type": mtype, "modules": mods, "dimensions_m": [round(w, 3), round(d, 3), round(h, 3)]}


def export_ffe_and_room_schedule(scene, out_dir):
    """Generate Room Area (m2 / ft2) + FF&E Schedule takeoff in CSV and JSON."""
    out_p = Path(require_write_path(out_dir))
    out_p.mkdir(parents=True, exist_ok=True)
    rooms = []
    ffe_items = []

    for o in scene.objects:
        if o.type != "MESH":
            continue
        if "angelo_room_area_m2" in o:
            am2 = float(o["angelo_room_area_m2"])
            rooms.append({
                "room": str(o.get("angelo_bim_room") or o.name),
                "area_m2": round(am2, 3),
                "area_sqft": round(am2 * SQM_TO_SQFT, 2),
                "perimeter_m": round(float(o.get("angelo_room_perimeter_m", 0.0)), 3),
                "provenance": str(o.get("angelo_provenance", "MEASURED")),
            })
        ifc_cls = str(o.get("angelo_ifc_class", ""))
        cat = str(o.get("angelo_ffe_category", "")) or (ifc_cls if ifc_cls else "Furniture")
        if ifc_cls or o.get("angelo_ffe_category"):
            d = o.dimensions
            ffe_items.append({
                "name": o.name,
                "category": cat,
                "ifc_class": ifc_cls or "IFCFURNITURE",
                "room": str(o.get("angelo_bim_room", "Unassigned")),
                "width_m": round(float(d.x), 3),
                "depth_m": round(float(d.y), 3),
                "height_m": round(float(d.z), 3),
                "material": o.data.materials[0].name if (o.data and o.data.materials and o.data.materials[0]) else "Default",
                "provenance": str(o.get("angelo_provenance", "MEASURED")),
            })

    total_m2 = round(sum(r["area_m2"] for r in rooms), 3)
    schedule = {
        "rooms": rooms,
        "total_area_m2": total_m2,
        "total_area_sqft": round(total_m2 * SQM_TO_SQFT, 2),
        "ffe_count": len(ffe_items),
        "ffe_items": ffe_items,
    }
    json_path = out_p / "angelo_ffe_room_schedule.json"
    json_path.write_text(json.dumps(schedule, indent=2, sort_keys=True), encoding="utf-8")

    csv_path = out_p / "angelo_ffe_room_schedule.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["name", "category", "ifc_class", "room", "width_m", "depth_m", "height_m", "material", "provenance"])
        w.writeheader()
        for row in ffe_items:
            w.writerow({k: (_csv_safe(v) if isinstance(v, str) else v) for k, v in row.items()})
    return {"schedule": schedule, "artifacts": [str(json_path), str(csv_path)]}


def _encode_png_rgb(rgb_u8):
    """Pure-Python deterministic RGB PNG encoder returning raw PNG bytes."""
    h, w, _ = rgb_u8.shape
    raw_rows = b"".join(b"\x00" + rgb_u8[y].tobytes() for y in range(h))

    def _chunk(tag, data):
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", zlib.compress(raw_rows, level=6))
        + _chunk(b"IEND", b"")
    )


def _hex_to_rgb01(hx):
    s = str(hx or "#CCCCCC").lstrip("#")
    if len(s) != 6:
        return np.array([0.8, 0.8, 0.8], dtype=np.float32)
    return np.array([int(s[0:2], 16) / 255.0, int(s[2:4], 16) / 255.0, int(s[4:6], 16) / 255.0], dtype=np.float32)


def _render_equirectangular_room_pano(rw, rd, rh, palette, width=512, height=256):
    """Analytically raytrace a true 2:1 equirectangular 360° panorama of the room interior with floorboards,
    wall corner ambient occlusion, ceiling luminaire, and daylight window bounce."""
    u = (np.arange(width, dtype=np.float32) + 0.5) / float(width)
    v = (np.arange(height, dtype=np.float32) + 0.5) / float(height)
    lon = (u - 0.5) * (2.0 * math.pi)
    lat = (0.5 - v) * math.pi
    cl, sl = np.cos(lat)[:, None], np.sin(lat)[:, None]
    dx = cl * np.sin(lon)[None, :]
    dy = cl * np.cos(lon)[None, :]
    dz = np.broadcast_to(sl, (height, width))

    eye_z = min(1.55, rh * 0.55)
    hx, hy = 0.5 * max(1.5, rw), 0.5 * max(1.5, rd)
    eps = 1e-5
    tx = np.where(dx > eps, hx / np.maximum(eps, dx), np.where(dx < -eps, -hx / np.minimum(-eps, dx), 1e6))
    ty = np.where(dy > eps, hy / np.maximum(eps, dy), np.where(dy < -eps, -hy / np.minimum(-eps, dy), 1e6))
    tz = np.where(dz > eps, (rh - eye_z) / np.maximum(eps, dz), np.where(dz < -eps, -eye_z / np.minimum(-eps, dz), 1e6))
    t_hit = np.minimum(np.minimum(tx, ty), tz)
    px, py, pz = dx * t_hit, dy * t_hit, eye_z + dz * t_hit

    wall_c = _hex_to_rgb01(palette["wall"])
    wood_c = _hex_to_rgb01(palette["wood"])
    ceil_c = np.clip(wall_c * 1.04 + 0.03, 0.0, 1.0)
    kelvin = float(palette.get("kelvin", 3500))
    warm = np.array([1.0, 0.88 if kelvin < 3200 else 0.96, 0.72 if kelvin < 3200 else 0.96], dtype=np.float32)

    # Corner & baseboard ambient occlusion
    edge_x = np.minimum(hx - np.abs(px), 0.65) / 0.65
    edge_y = np.minimum(hy - np.abs(py), 0.65) / 0.65
    edge_z = np.minimum(np.minimum(pz, rh - pz), 0.45) / 0.45
    ao = 0.62 + 0.38 * np.clip(edge_x * edge_y * 0.5 + edge_z * 0.5, 0.0, 1.0)

    is_floor = (tz <= tx) & (tz <= ty) & (dz < 0.0)
    is_ceil = (tz <= tx) & (tz <= ty) & (dz >= 0.0)
    is_wall = ~(is_floor | is_ceil)

    # Floor plank grain & joints
    plank_u = np.floor(px / 0.14)
    plank_v = np.floor((py + (plank_u % 3) * 0.22) / 0.65)
    plank_var = 0.88 + 0.20 * np.mod(np.sin(plank_u * 12.9898 + plank_v * 78.233) * 43758.5453, 1.0)
    seam = ((np.abs(np.mod(px, 0.14)) < 0.005) | (np.abs(np.mod(py + (plank_u % 3) * 0.22, 0.65)) < 0.005)).astype(np.float32)
    floor_shade = plank_var * (1.0 - 0.35 * seam)

    # Daylight window on +Y wall & ceiling recessed luminaire
    win_mask = is_wall & (py > hy - 0.03) & (np.abs(px) < hx * 0.55) & (pz > 0.85) & (pz < rh - 0.45)
    mullion = (np.abs(px) < 0.035) | (np.abs(pz - (0.85 + (rh - 1.3) * 0.5)) < 0.035)
    lamp_mask = is_ceil & ((px * px + py * py) < 0.18)

    img = np.zeros((height, width, 3), dtype=np.float32)
    # Soft key light falloff from ceiling luminaire + window bounce
    d_lamp = np.sqrt(px * px + py * py + (rh - pz) ** 2)
    lamp_lit = 0.45 + 0.65 / (1.0 + 0.18 * d_lamp * d_lamp)
    win_bounce = 0.22 * np.clip((py + hy) / max(1e-3, 2.0 * hy), 0.0, 1.0)
    lit = (lamp_lit[..., None] * warm[None, None, :] + win_bounce[..., None] * np.array([0.85, 0.92, 1.0], dtype=np.float32)[None, None, :]) * ao[..., None]

    for ch in range(3):
        base = np.where(is_floor, wood_c[ch] * floor_shade, np.where(is_ceil, ceil_c[ch], wall_c[ch]))
        # Baseboard trim along bottom 12cm of walls
        base = np.where(is_wall & (pz < 0.12), 0.94, base)
        pix = base * lit[..., ch]
        pix = np.where(win_mask & (~mullion), (0.92 + 0.08 * (pz / max(1.0, rh))), pix)
        pix = np.where(win_mask & mullion, 0.22, pix)
        pix = np.where(lamp_mask, 1.0, pix)
        img[..., ch] = np.clip(pix, 0.0, 1.0)
    return (img * 255.0 + 0.5).astype(np.uint8)


def build_design_takes_360_configurator(scene, p, out_dir):
    """Build Interactive WebGL2 360° Equirectangular Design Takes A/B/C Configurator with CSP & strict XSS escaping."""
    out_p = Path(require_write_path(out_dir))
    out_p.mkdir(parents=True, exist_ok=True)
    takes = [str(t) for t in (p.get("takes") or ["Take_A_WarmOak", "Take_B_NordicWhite", "Take_C_DarkWalnut"])]
    room = str(p.get("room_name") or "LivingRoom")
    rw = float(p.get("room_width_m", 4.5))
    rd = float(p.get("room_depth_m", 3.6))
    rh = float(p.get("wall_height_m", 2.8))

    palettes = [
        {"wood": "#9A7049", "wall": "#EAE6DF", "kelvin": 2700},
        {"wood": "#D8CBB8", "wall": "#F7F7F5", "kelvin": 5000},
        {"wood": "#4A3122", "wall": "#D7D2CA", "kelvin": 3500},
    ]
    take_defs = []
    pano_uris = []
    for idx, tname in enumerate(takes):
        pal = palettes[idx % len(palettes)]
        pano_rgb = _render_equirectangular_room_pano(rw, rd, rh, pal, width=512, height=256)
        png_bytes = _encode_png_rgb(pano_rgb)
        pano_file = out_p / f"take_{idx}_equirect_360.png"
        pano_file.write_bytes(png_bytes)
        pano_uris.append("data:image/png;base64," + base64.b64encode(png_bytes).decode("ascii"))
        take_defs.append({
            "id": f"take_{idx}", "label": tname, "room": room,
            "palette": pal, "panorama_fov_deg": 360, "panorama_file": pano_file.name,
        })
    scene["angelo_design_takes_v1"] = json.dumps(take_defs)
    manifest = {
        "schema": "angelo_360_design_takes_v1",
        "renderer": "webgl2_equirectangular_360",
        "equirectangular_size": [512, 256],
        "room": room,
        "takes": take_defs,
    }
    mpath = out_p / "design_takes_360.json"
    mpath.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    safe_title = _html.escape(room, quote=True)
    html_payload = {"room": room, "takes": [{**td, "panoDataUri": pano_uris[i]} for i, td in enumerate(take_defs)]}
    safe_manifest_js = _json_for_script_tag(html_payload)
    html = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'; script-src 'unsafe-inline'"><title>Angelo 360° Design Takes — {safe_title}</title>
<style>body{{margin:0;overflow:hidden;background:#0d0e12;color:#f2f4f8;font-family:system-ui,-apple-system,sans-serif}}#hud{{position:fixed;top:14px;left:16px;background:rgba(16,18,24,.76);padding:8px 14px;border-radius:10px;font-size:13px;backdrop-filter:blur(8px)}}#bar{{position:fixed;bottom:16px;left:50%;transform:translateX(-50%);display:flex;gap:8px;background:rgba(16,18,24,.88);padding:8px 12px;border-radius:12px;backdrop-filter:blur(8px)}}button{{border:0;border-radius:7px;padding:8px 14px;cursor:pointer;background:#2a2f3d;color:#fff;font-weight:600}}button.active{{background:#4a8dff}}</style>
</head><body><canvas id="vp" style="width:100vw;height:100vh;display:block;cursor:grab"></canvas><div id="hud"></div><div id="bar"></div>
<script>
const DATA={safe_manifest_js};
const bar=document.getElementById('bar'),hud=document.getElementById('hud'),cv=document.getElementById('vp');
let cur=0,yaw=0,pitch=0,fov=75,drag=false,lx=0,ly=0;
const gl=cv.getContext('webgl2')||cv.getContext('webgl');
let prog=null,texList=[],uYaw=null,uPitch=null,uFov=null,uAspect=null;
function initGL(){{
  const vs=`attribute vec2 aPos;varying vec2 vUv;void main(){{vUv=aPos;gl_Position=vec4(aPos,0.0,1.0);}}`;
  const fs=`precision highp float;varying vec2 vUv;uniform sampler2D uTex;uniform float uYaw,uPitch,uFov,uAspect;
  const float PI=3.14159265359;
  void main(){{
    float tf=tan(radians(uFov)*0.5);
    vec3 d=normalize(vec3(vUv.x*uAspect*tf,1.0,vUv.y*tf));
    float cp=cos(uPitch),sp=sin(uPitch);
    d=vec3(d.x,d.y*cp-d.z*sp,d.y*sp+d.z*cp);
    float cy=cos(uYaw),sy=sin(uYaw);
    d=vec3(d.x*cy+d.y*sy,-d.x*sy+d.y*cy,d.z);
    float u=atan(d.x,d.y)/(2.0*PI)+0.5;
    float v=0.5-asin(clamp(d.z,-1.0,1.0))/PI;
    gl_FragColor=texture2D(uTex,vec2(fract(u),clamp(v,0.001,0.999)));
  }}`;
  const sh=(t,s)=>{{const o=gl.createShader(t);gl.shaderSource(o,s);gl.compileShader(o);return o;}};
  prog=gl.createProgram();gl.attachShader(prog,sh(gl.VERTEX_SHADER,vs));gl.attachShader(prog,sh(gl.FRAGMENT_SHADER,fs));gl.linkProgram(prog);gl.useProgram(prog);
  const buf=gl.createBuffer();gl.bindBuffer(gl.ARRAY_BUFFER,buf);gl.bufferData(gl.ARRAY_BUFFER,new Float32Array([-1,-1,1,-1,-1,1,1,1]),gl.STATIC_DRAW);
  const loc=gl.getAttribLocation(prog,'aPos');gl.enableVertexAttribArray(loc);gl.vertexAttribPointer(loc,2,gl.FLOAT,false,0,0);
  uYaw=gl.getUniformLocation(prog,'uYaw');uPitch=gl.getUniformLocation(prog,'uPitch');uFov=gl.getUniformLocation(prog,'uFov');uAspect=gl.getUniformLocation(prog,'uAspect');
  DATA.takes.forEach((t,i)=>{{
    const tex=gl.createTexture();gl.bindTexture(gl.TEXTURE_2D,tex);
    gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_MIN_FILTER,gl.LINEAR);gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_MAG_FILTER,gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_WRAP_S,gl.REPEAT);gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_WRAP_T,gl.CLAMP_TO_EDGE);
    const img=new Image();img.onload=()=>{{gl.bindTexture(gl.TEXTURE_2D,tex);gl.texImage2D(gl.TEXTURE_2D,0,gl.RGB,gl.RGB,gl.UNSIGNED_BYTE,img);draw();}};
    img.src=t.panoDataUri;texList[i]=tex;
  }});
}}
const ctx2d=gl?null:cv.getContext('2d');
const imgs2d=[];
if(gl)initGL();
else DATA.takes.forEach((t,i)=>{{const im=new Image();im.onload=()=>draw();im.src=t.panoDataUri;imgs2d[i]=im;}});
function draw(){{
  const dpr=Math.min(2,devicePixelRatio||1);cv.width=Math.max(1,Math.floor(innerWidth*dpr));cv.height=Math.max(1,Math.floor(innerHeight*dpr));
  const t=DATA.takes[cur];
  hud.textContent=DATA.room+' · '+t.label+' ('+t.palette.kelvin+'K) · Drag to orbit 360°, Scroll to zoom ('+Math.round(fov)+'°)';
  if(gl&&texList[cur]){{
    gl.viewport(0,0,cv.width,cv.height);gl.useProgram(prog);gl.activeTexture(gl.TEXTURE0);gl.bindTexture(gl.TEXTURE_2D,texList[cur]);
    gl.uniform1f(uYaw,yaw);gl.uniform1f(uPitch,pitch);gl.uniform1f(uFov,fov);gl.uniform1f(uAspect,cv.width/Math.max(1,cv.height));
    gl.drawArrays(gl.TRIANGLE_STRIP,0,4);
  }}else if(ctx2d&&imgs2d[cur]){{
    const im=imgs2d[cur];const ox=((yaw/(2*Math.PI))%1+1)%1*im.width;
    ctx2d.drawImage(im,ox,0,im.width-ox,im.height,0,0,cv.width*(1-ox/im.width),cv.height);
    ctx2d.drawImage(im,0,0,ox,im.height,cv.width*(1-ox/im.width),0,cv.width*(ox/im.width),cv.height);
  }}
}}
cv.onpointerdown=e=>{{drag=true;lx=e.clientX;ly=e.clientY;cv.style.cursor='grabbing';}};
addEventListener('pointerup',()=>{{drag=false;cv.style.cursor='grab';}});
addEventListener('pointermove',e=>{{if(!drag)return;yaw-=(e.clientX-lx)*0.005;pitch=Math.max(-1.25,Math.min(1.25,pitch+(e.clientY-ly)*0.005));lx=e.clientX;ly=e.clientY;draw();}});
cv.addEventListener('wheel',e=>{{e.preventDefault();fov=Math.max(35,Math.min(105,fov+e.deltaY*0.04));draw();}},{{passive:false}});
DATA.takes.forEach((t,i)=>{{const b=document.createElement('button');b.textContent=t.label;if(i===0)b.className='active';
b.onclick=()=>{{cur=i;[...bar.children].forEach((c,j)=>c.className=j===i?'active':'');draw();}};bar.appendChild(b);}});
addEventListener('resize',draw);draw();
</script></body></html>"""
    hpath = out_p / "design_takes_360.html"
    hpath.write_text(html, encoding="utf-8")
    pano_paths = [str(out_p / td["panorama_file"]) for td in take_defs]
    return {"manifest": manifest, "artifacts": [str(mpath), str(hpath), *pano_paths]}


def apply_arch_interior_suite(context, operation):
    """Execute ``arch_interior_suite`` native action."""
    t0 = time.perf_counter()
    p = operation["parameters"]
    op = str(p.get("operation") or "FLOOR_GENERATOR").upper()
    scene = context.scene
    out_dir = p.get("output_dir") or resolve_project_output_dir("Exports/ArchInterior")

    if op == "FLOOR_PLAN_TO_BIM":
        res = build_floor_plan_bim(scene, p)
        _maybe_update_stage(context)
        return make_success_receipt(
            "arch_interior_suite",
            changed=[{"name": n, "type": "OBJECT"} for n in [*res["walls"], res["slab"]]],
            checks=[{"name": "closed_loop_room", "actual": res["closed_loop_valid"], "passed": res["closed_loop_valid"]}],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0, details=res,
        )

    if op == "ONE_CLICK_INTERIOR_SHOT":
        try:
            res = setup_one_click_interior_shot(scene, p)
        except ValueError as exc:
            return make_error_receipt("arch_interior_suite", "MISSING_WALL", str(exc), field="cutaway_walls")
        _maybe_update_stage(context)
        return make_success_receipt(
            "arch_interior_suite",
            changed=[{"name": res["camera"], "type": "CAMERA"}, {"name": res["light_object"], "type": "LIGHT"}],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0, details=res,
        )

    if op == "CUTAWAY_RESTORE":
        res = restore_gi_cutaway_walls(scene, p.get("cutaway_walls") or None)
        _maybe_update_stage(context)
        return make_success_receipt(
            "arch_interior_suite",
            scene_changed=bool(res["count"]),
            undo_steps=1 if res["count"] else 0,
            changed=[{"name": n, "type": "OBJECT"} for n in res["restored_walls"]],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0, details=res,
        )

    if op == "FLOOR_GENERATOR":
        res = build_floor_generator(scene, p)
        _maybe_update_stage(context)
        return make_success_receipt(
            "arch_interior_suite",
            changed=[{"name": res["object"], "type": "OBJECT"}],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0, details=res,
        )

    if op == "MOLDING_MILLWORK":
        res = build_molding_or_millwork(scene, p)
        _maybe_update_stage(context)
        return make_success_receipt(
            "arch_interior_suite",
            changed=[{"name": res["object"], "type": "OBJECT"}],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0, details=res,
        )

    if op == "FFE_SCHEDULE":
        res = export_ffe_and_room_schedule(scene, out_dir)
        return make_success_receipt(
            "arch_interior_suite", scene_changed=False, undo_steps=0,
            artifacts=res["artifacts"],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0, details=res["schedule"],
        )

    if op == "DESIGN_TAKES_360":
        res = build_design_takes_360_configurator(scene, p, out_dir)
        _maybe_update_stage(context)
        return make_success_receipt(
            "arch_interior_suite", scene_changed=True, undo_steps=1,
            artifacts=res["artifacts"],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0, details=res["manifest"],
        )

    return make_error_receipt("arch_interior_suite", "UNSUPPORTED_OP", f"Unknown arch_interior op: {op}", field="operation")
