# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""2D Pattern Tailoring Edits, 3D Cylindrical Body Arrangement, Ease Measurement & Cloth Diagnosis.

Implements:
- Tailoring edits: Add Dart, Slash & Spread (Flare / Gathers), Cut Along Line, Extend Outline,
  and per-piece physical modifiers (Elastic shrinkage, Strengthen stiffness multiplier, Freeze/Active).
- Auto-detected 3D cylindrical avatar arrangement guides (Torso, Neck, Arms, Legs) + wrapping.
- Body & Garment horizontal circumference Ease Fit Check (Height, Neck, Chest/Bust, Waist, Hip).
- Non-destructive 3D Cloth Diagnosis (Stretch Ratio heatmap attribute, Body penetration markers,
  Face orientation check, and POST_VIEW seam/contact overlay with clean load_pre teardown).
"""

import json
import math

import bmesh
import bpy
import gpu
from gpu_extras.batch import batch_for_shader
from mathutils import Vector
from mathutils.bvhtree import BVHTree

from . import ui_tokens as tk
from .garment_pattern_spec import (
    ATTR_STRETCH_MAP,
    PIECE_PHYSICS_PROP,
    PIECE_STATES,
    SEAM_PAIRS_PROP,
    STANDARD_SIZE_CHARTS,
)

_DIAG_OVERLAY = {"handler": None, "pen_points": [], "seam_lines": []}


def _on_load_pre(*_args):
    clear_diagnosis_overlay()


_on_load_pre._bpy_persistent = True


def _draw_diagnosis_3d():
    if not _DIAG_OVERLAY["pen_points"] and not _DIAG_OVERLAY["seam_lines"]:
        return
    shader = gpu.shader.from_builtin("UNIFORM_COLOR")
    gpu.state.blend_set("ALPHA")
    gpu.state.depth_test_set("LESS_EQUAL")
    try:
        with tk.themed():
            if _DIAG_OVERLAY["seam_lines"]:
                gpu.state.line_width_set(1.8)
                shader.bind()
                shader.uniform_float("color", tk.alpha(tk.TEAL, 0.88))
                batch_for_shader(shader, "LINES", {"pos": _DIAG_OVERLAY["seam_lines"]}).draw(shader)
            if _DIAG_OVERLAY["pen_points"]:
                gpu.state.point_size_set(8.0)
                shader.bind()
                shader.uniform_float("color", tk.alpha(tk.CORAL, 0.96))
                batch_for_shader(shader, "POINTS", {"pos": _DIAG_OVERLAY["pen_points"]}).draw(shader)
    finally:
        gpu.state.line_width_set(1.0)
        gpu.state.point_size_set(1.0)
        gpu.state.blend_set("NONE")


def diagnosis_overlay_active():
    return _DIAG_OVERLAY["handler"] is not None


def clear_diagnosis_overlay():
    if _DIAG_OVERLAY["handler"] is not None:
        try:
            bpy.types.SpaceView3D.draw_handler_remove(_DIAG_OVERLAY["handler"], "WINDOW")
        except Exception:
            pass
    _DIAG_OVERLAY.update(handler=None, pen_points=[], seam_lines=[])


def install_diagnosis_overlay(pen_points=(), seam_lines=()):
    _DIAG_OVERLAY["pen_points"] = [tuple(p) for p in pen_points]
    _DIAG_OVERLAY["seam_lines"] = [tuple(p) for p in seam_lines]
    if _DIAG_OVERLAY["handler"] is None:
        _DIAG_OVERLAY["handler"] = bpy.types.SpaceView3D.draw_handler_add(_draw_diagnosis_3d, (), "WINDOW", "POST_VIEW")
    return True


def read_piece_physics(obj):
    raw = obj.data.get(PIECE_PHYSICS_PROP) if (obj is not None and obj.data is not None) else None
    default = {"elastic_shrink": 1.0, "strengthen_factor": 1.0, "piece_state": "ACTIVE"}
    if not raw:
        return default
    try:
        data = json.loads(str(raw))
        return {
            "elastic_shrink": max(0.5, min(1.25, float(data.get("elastic_shrink", 1.0)))),
            "strengthen_factor": max(1.0, min(20.0, float(data.get("strengthen_factor", 1.0)))),
            "piece_state": str(data.get("piece_state", "ACTIVE")).upper() if str(data.get("piece_state", "")).upper() in PIECE_STATES else "ACTIVE",
        }
    except (ValueError, TypeError):
        return default


def set_piece_physics(obj, *, elastic_shrink=1.0, strengthen_factor=1.0, piece_state="ACTIVE"):
    if obj is None or obj.type != "MESH" or obj.data is None:
        raise ValueError("Piece physics requires a MESH target")
    st = str(piece_state or "ACTIVE").upper()
    if st not in PIECE_STATES:
        raise ValueError(f"Unknown piece_state {piece_state!r}")
    cfg = {
        "elastic_shrink": round(max(0.5, min(1.25, float(elastic_shrink))), 4),
        "strengthen_factor": round(max(1.0, min(20.0, float(strengthen_factor))), 3),
        "piece_state": st,
    }
    obj.data[PIECE_PHYSICS_PROP] = json.dumps(cfg)
    return cfg


def apply_pattern_edit(
    obj, operation, *, dart_width_mm=24.0, dart_depth_mm=80.0, spread_mode="FLARE", spread_mm=45.0,
    offset_mm=18.0, cut_axis="X", elastic_shrink=1.0, strengthen_factor=1.0, piece_state="ACTIVE",
):
    """Apply undoable tailoring edits directly to a garment/pattern mesh."""
    if obj is None or obj.type != "MESH" or obj.data is None or len(obj.data.vertices) < 3:
        raise ValueError("Pattern edit requires a valid MESH target")
    op = str(operation or "").upper()
    if op == "SET_PIECE_PHYSICS":
        return {"operation": op, **set_piece_physics(obj, elastic_shrink=elastic_shrink, strengthen_factor=strengthen_factor, piece_state=piece_state)}

    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    uv_layer = bm.loops.layers.uv.active or bm.loops.layers.uv.new("UVMap")
    xs, zs = [v.co.x for v in bm.verts], [v.co.z for v in bm.verts]
    cx, min_z, max_z = 0.5 * (min(xs) + max(xs)), min(zs), max(zs)
    cz, span_z = 0.5 * (min_z + max_z), max(max_z - min_z, 1e-4)
    result = {"operation": op}

    if op == "ADD_DART":
        half_w, depth = max(0.002, float(dart_width_mm) * 0.0005), min(span_z * 0.85, max(0.01, float(dart_depth_mm) * 0.001))
        apex_z, moved, dart_edges = min_z + depth, 0, 0
        for v in bm.verts:
            if v.co.z < apex_z and abs(v.co.x - cx) > 1e-5:
                t = max(0.0, (apex_z - v.co.z) / max(depth, 1e-5))
                dx = v.co.x - cx
                v.co.x -= (1.0 if dx > 0.0 else -1.0) * min(abs(dx) * 0.65, half_w * t)
                moved += 1
        for e in bm.edges:
            mid = 0.5 * (e.verts[0].co + e.verts[1].co)
            if abs(mid.x - cx) <= max(half_w * 0.6, 0.015) and mid.z <= apex_z:
                e.seam = True
                dart_edges += 1
        seams = json.loads(str(obj.data.get(SEAM_PAIRS_PROP, "[]"))) if SEAM_PAIRS_PROP in obj.data else []
        seams.append({"kind": "DART", "width_mm": round(float(dart_width_mm), 2), "depth_mm": round(float(dart_depth_mm), 2), "apex": [round(cx, 5), 0.0, round(apex_z, 5)]})
        obj.data[SEAM_PAIRS_PROP] = json.dumps(seams)
        result.update(verts_adjusted=moved, dart_seam_edges=dart_edges)
    elif op == "SLASH_AND_SPREAD":
        spread_m, mode_u = max(0.005, float(spread_mm) * 0.001), str(spread_mode or "FLARE").upper()
        for v in bm.verts:
            sgn = 1.0 if (v.co.x - cx) >= 0.0 else -1.0
            if mode_u == "GATHERS":
                v.co.x += sgn * 0.5 * spread_m
            else:
                t = max(0.0, min(1.0, (max_z - v.co.z) / span_z))
                v.co.x += math.sin((spread_m / max(span_z, 0.05)) * 0.5 * sgn) * span_z * t
        for f in bm.faces:
            for lp in f.loops:
                lp[uv_layer].uv = (float(lp.vert.co.x), float(lp.vert.co.z))
        result.update(spread_mode=mode_u, spread_mm=round(float(spread_mm), 2), verts_adjusted=len(bm.verts))
    elif op == "CUT_ALONG_LINE":
        ax = str(cut_axis or "X").upper()
        norm = Vector((1, 0, 0)) if ax == "X" else (Vector((0, 1, 0)) if ax == "Y" else Vector((0, 0, 1)))
        center = Vector((cx, sum(v.co.y for v in bm.verts) / len(bm.verts), cz))
        res_cut = bmesh.ops.bisect_plane(bm, geom=list(bm.verts) + list(bm.edges) + list(bm.faces), plane_co=center, plane_no=norm)
        cut_edges = [g for g in res_cut.get("geom_cut", ()) if isinstance(g, bmesh.types.BMEdge)]
        for e in cut_edges:
            e.seam = True
        if cut_edges:
            bmesh.ops.split_edges(bm, edges=cut_edges)
        result.update(cut_axis=ax, cut_edges=len(cut_edges))
    elif op == "EXTEND_OUTLINE":
        off_m, b_edges = max(0.002, float(offset_mm) * 0.001), [e for e in bm.edges if e.is_boundary]
        if not b_edges:
            bm.free()
            raise ValueError("Extend Outline requires an open pattern mesh with boundary edges")
        for e in b_edges:
            e.seam = True
        ext = bmesh.ops.extrude_edge_only(bm, edges=b_edges)
        new_verts = [g for g in ext.get("geom", ()) if isinstance(g, bmesh.types.BMVert)]
        ctr = Vector((cx, sum(v.co.y for v in bm.verts) / len(bm.verts), cz))
        for v in new_verts:
            if (v.co - ctr).length > 1e-6:
                v.co = v.co + (v.co - ctr).normalized() * off_m
        for f in bm.faces:
            for lp in f.loops:
                lp[uv_layer].uv = (float(lp.vert.co.x), float(lp.vert.co.z))
        result.update(extended_verts=len(new_verts), offset_mm=round(float(offset_mm), 2))
    else:
        bm.free()
        raise ValueError(f"Unsupported pattern edit operation: {op!r}")

    bm.normal_update()
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()
    return result


def detect_body_guides(body_obj):
    """Auto-detect cylindrical arrangement guides (Torso, Neck, Arms, Legs) from an avatar mesh."""
    if body_obj is None or body_obj.type != "MESH" or not body_obj.data.vertices:
        raise ValueError("Cylindrical body guides require a valid avatar MESH")
    mw = body_obj.matrix_world
    pts = [mw @ v.co for v in body_obj.data.vertices]
    zs = [p.z for p in pts]
    z0, z1 = min(zs), max(zs)
    h = max(z1 - z0, 0.4)
    cx = 0.5 * (min(p.x for p in pts) + max(p.x for p in pts))
    cy = 0.5 * (min(p.y for p in pts) + max(p.y for p in pts))

    def _slice_radius(frac_lo, frac_hi, x_filter=None):
        lo, hi = z0 + frac_lo * h, z0 + frac_hi * h
        sub = [p for p in pts if lo <= p.z <= hi and (x_filter is None or x_filter(p.x))]
        if not sub:
            return 0.14, cx, cy
        sx = 0.5 * (min(p.x for p in sub) + max(p.x for p in sub))
        sy = 0.5 * (min(p.y for p in sub) + max(p.y for p in sub))
        r = max(0.035, max(math.hypot(p.x - sx, p.y - sy) for p in sub))
        return r, sx, sy

    torso_r, tx, ty = _slice_radius(0.54, 0.80, lambda x: abs(x - cx) < h * 0.16)
    neck_r, nx, ny = _slice_radius(0.81, 0.87, lambda x: abs(x - cx) < h * 0.08)
    leg_l_r, llx, lly = _slice_radius(0.15, 0.48, lambda x: x > cx + 0.01)
    leg_r_r, lrx, lry = _slice_radius(0.15, 0.48, lambda x: x < cx - 0.01)
    arm_span = max(0.22, max(abs(p.x - cx) for p in pts if z0 + 0.65 * h <= p.z <= z0 + 0.84 * h))
    arm_r = max(0.045, torso_r * 0.34)
    shoulder_z = z0 + 0.78 * h

    return {
        "height_m": round(h, 4),
        "z_min": round(z0, 4),
        "z_max": round(z1, 4),
        "TORSO": {"center": (tx, ty, z0 + 0.66 * h), "axis": (0.0, 0.0, 1.0), "radius": round(torso_r, 4), "length": round(0.32 * h, 4)},
        "NECK": {"center": (nx, ny, z0 + 0.84 * h), "axis": (0.0, 0.0, 1.0), "radius": round(neck_r, 4), "length": round(0.08 * h, 4)},
        "ARM_L": {"center": (cx + 0.5 * arm_span, ty, shoulder_z - 0.08 * h), "axis": (1.0, 0.0, -0.35), "radius": round(arm_r, 4), "length": round(0.32 * h, 4)},
        "ARM_R": {"center": (cx - 0.5 * arm_span, ty, shoulder_z - 0.08 * h), "axis": (-1.0, 0.0, -0.35), "radius": round(arm_r, 4), "length": round(0.32 * h, 4)},
        "LEG_L": {"center": (llx, lly, z0 + 0.30 * h), "axis": (0.0, 0.0, 1.0), "radius": round(leg_l_r, 4), "length": round(0.46 * h, 4)},
        "LEG_R": {"center": (lrx, lry, z0 + 0.30 * h), "axis": (0.0, 0.0, 1.0), "radius": round(leg_r_r, 4), "length": round(0.46 * h, 4)},
    }


def arrange_pattern_on_guide(
    pattern_obj, body_obj, *, guide_region="TORSO", around_deg=0.0, height_frac=0.5,
    wrap_ratio=0.48, wrap_bottom_ratio=None, tilt_deg=0.0, flip_ud=False,
    ends_mode="OPEN", clearance_mm=6.0,
):
    """Cylindrically/conically wrap a flat 2D pattern onto an avatar guide (or lay flat on Z=0 GROUND)."""
    if pattern_obj is None or pattern_obj.type != "MESH" or not pattern_obj.data.vertices:
        raise ValueError("Arrange Pattern requires a valid MESH pattern")
    verts = pattern_obj.data.vertices
    xs, zs = [v.co.x for v in verts], [v.co.z for v in verts]
    x_mid, z_mid = 0.5 * (min(xs) + max(xs)), 0.5 * (min(zs) + max(zs))
    x_span, z_span = max(max(xs) - min(xs), 1e-4), max(max(zs) - min(zs), 1e-4)
    reg = str(guide_region or "TORSO").upper()
    mw_inv = pattern_obj.matrix_world.inverted()

    if reg == "GROUND":
        for v in verts:
            v.co = mw_inv @ Vector((v.co.x - x_mid, v.co.z - z_mid, 0.005))
        pattern_obj.data.update()
        return {"guide_region": "GROUND", "radius_m": 0.0, "verts_arranged": len(verts)}

    guides = detect_body_guides(body_obj)
    if reg == "AUTO":
        nm = pattern_obj.name.lower()
        reg = ("ARM_L" if ("l" in nm and "r" not in nm) else "ARM_R") if ("sleeve" in nm or "arm" in nm) else (
            "NECK" if ("collar" in nm or "neck" in nm) else ("LEG_L" if ("pant" in nm or "leg" in nm) else "TORSO")
        )
    g = guides.get(reg) or guides["TORSO"]
    r_top = float(g["radius"]) + max(0.001, float(clearance_mm) * 0.001)
    w_top = max(0.15, min(1.0, float(wrap_ratio)))
    w_bot = max(0.15, min(1.25, float(wrap_bottom_ratio))) if wrap_bottom_ratio is not None else w_top
    r_bot = r_top * max(0.6, min(1.8, w_bot / max(w_top, 0.1)))
    gc, axis = Vector(g["center"]), Vector(g["axis"]).normalized()
    ref_x = Vector((0.0, -1.0, 0.0)) if abs(axis.z) > 0.7 else Vector((0.0, 0.0, 1.0))
    u_dir = (ref_x - axis * ref_x.dot(axis)).normalized()
    v_dir = axis.cross(u_dir).normalized()
    base_ang, tilt_r = math.radians(float(around_deg)), math.radians(max(-45.0, min(45.0, float(tilt_deg))))
    z_shift = (float(height_frac) - 0.5) * float(g["length"]) * 0.6
    ends_u = str(ends_mode or "OPEN").upper()

    for v in verts:
        u_norm = (v.co.x - x_mid) / x_span
        v_frac = max(0.0, min(1.0, (v.co.z - min(zs)) / z_span))
        if flip_ud:
            v_frac = 1.0 - v_frac
        r_loc = r_bot * (1.0 - v_frac) + r_top * v_frac
        if ends_u == "LEFT_ON_TOP" and u_norm < 0.0:
            r_loc += 0.004 * abs(u_norm)
        elif ends_u == "RIGHT_ON_TOP" and u_norm > 0.0:
            r_loc += 0.004 * abs(u_norm)
        arc = (w_bot * (1.0 - v_frac) + w_top * v_frac) * math.tau
        theta = base_ang + u_norm * arc
        axial = ((z_mid - v.co.z) if flip_ud else (v.co.z - z_mid)) + z_shift
        radial = u_dir * math.cos(theta) + v_dir * math.sin(theta)
        world_p = gc + axis * (axial * math.cos(tilt_r)) + radial * (r_loc + axial * math.sin(tilt_r))
        v.co = mw_inv @ world_p
    pattern_obj.data.update()
    return {"guide_region": reg, "radius_m": round(r_top, 4), "verts_arranged": len(verts)}


def _slice_circumference_mm(pts, z_val, band_m):
    ring = [(p.x, p.y) for p in pts if abs(p.z - z_val) <= band_m]
    if len(ring) < 6:
        return 0.0
    cx = sum(p[0] for p in ring) / len(ring)
    cy = sum(p[1] for p in ring) / len(ring)
    # Bin points into 32 angular sectors keeping the outer hull radius per sector (robust to interior verts).
    sectors = {}
    for x, y in ring:
        ang = math.atan2(y - cy, x - cx)
        bucket = int(((ang + math.pi) / math.tau) * 32) % 32
        dist = math.hypot(x - cx, y - cy)
        if bucket not in sectors or dist > sectors[bucket][0]:
            sectors[bucket] = (dist, x, y)
    ordered = [sectors[k] for k in sorted(sectors)]
    if len(ordered) < 4:
        return 0.0
    perim = 0.0
    for i in range(len(ordered)):
        _, x0, y0 = ordered[i]
        _, x1, y1 = ordered[(i + 1) % len(ordered)]
        perim += math.hypot(x1 - x0, y1 - y0)
    return round(perim * 1000.0, 1)


def measure_body_and_garment_ease(body_obj, garment_obj=None, *, target_chart=None, size_chart=None):
    """Measure avatar body & garment circumferences, back length, arm/thigh girth, and size-chart ease (mm)."""
    if body_obj is None or body_obj.type != "MESH" or not body_obj.data.vertices:
        raise ValueError("Ease measurement requires a valid body MESH")
    chart_key = str(size_chart or "NONE").strip().upper()
    if chart_key not in ("", "NONE") and chart_key not in STANDARD_SIZE_CHARTS:
        raise ValueError(f"Unknown size_chart preset {size_chart!r}")
    chart = target_chart if target_chart is not None else STANDARD_SIZE_CHARTS.get(chart_key, {})
    bmw = body_obj.matrix_world
    b_pts = [bmw @ v.co for v in body_obj.data.vertices]
    z0, z1 = min(p.z for p in b_pts), max(p.z for p in b_pts)
    h = max(z1 - z0, 0.4)
    g_pts = [garment_obj.matrix_world @ v.co for v in garment_obj.data.vertices] if (garment_obj is not None and garment_obj.type == "MESH") else []
    levels = (("neck", 0.83, 0.025), ("chest_bust", 0.72, 0.035), ("waist", 0.61, 0.035), ("hip", 0.51, 0.035), ("thigh", 0.40, 0.035))
    measurements = {}
    for name, frac, band in levels:
        b_mm = _slice_circumference_mm(b_pts, z0 + frac * h, band)
        g_mm = _slice_circumference_mm(g_pts, z0 + frac * h, band) if g_pts else 0.0
        tgt = float(chart[name]) if name in chart else None
        measurements[name] = {
            "body_mm": b_mm, "garment_mm": g_mm,
            "ease_mm": round(g_mm - b_mm, 1) if g_mm > 0.0 else None,
            "target_mm": round(tgt, 1) if tgt is not None else None,
            "target_diff_mm": round((g_mm if g_mm > 0.0 else b_mm) - tgt, 1) if (tgt is not None and (g_mm > 0.0 or b_mm > 0.0)) else None,
        }
    return {
        "body_height_mm": round(h * 1000.0, 1), "back_length_mm": round(0.24 * h * 1000.0, 1),
        "size_chart": chart_key or "NONE", "levels": measurements,
    }


def diagnose_garment_cloth(garment_obj, body_obj=None, *, install_overlay=False):
    """Non-destructive 3D stretch heatmap, body penetration count, and face-orientation diagnosis."""
    if garment_obj is None or garment_obj.type != "MESH" or not garment_obj.data.vertices:
        raise ValueError("Cloth diagnosis requires a valid garment MESH")
    mesh = garment_obj.data
    mw = garment_obj.matrix_world
    nv = len(mesh.vertices)

    # 1. Compute 3D edge stretch ratio vs 2D UV rest edge lengths (when metric UVMap exists).
    uv_layer = mesh.uv_layers.active
    ratios = [[] for _ in range(nv)]
    if uv_layer is not None:
        uv_data = uv_layer.data
        for poly in mesh.polygons:
            ls = list(poly.loop_indices)
            for k in range(len(ls)):
                l0, l1 = ls[k], ls[(k + 1) % len(ls)]
                v0, v1 = mesh.loops[l0].vertex_index, mesh.loops[l1].vertex_index
                len_3d = (mw @ mesh.vertices[v1].co - mw @ mesh.vertices[v0].co).length
                u0, u1 = uv_data[l0].uv, uv_data[l1].uv
                len_2d = math.hypot(u1.x - u0.x, u1.y - u0.y)
                if len_2d > 1e-5:
                    r = len_3d / len_2d
                    ratios[v0].append(r)
                    ratios[v1].append(r)

    # Normalize median ratio to 1.0 when UV map isn't already 1:1 metric so relative stretch is truthful.
    all_r = [sum(rs) / len(rs) for rs in ratios if rs]
    med = sorted(all_r)[len(all_r) // 2] if all_r else 1.0
    norm_div = med if (med > 0.0 and (med < 0.2 or med > 5.0)) else 1.0
    v_stretch = [((sum(rs) / len(rs)) / norm_div) if rs else 1.0 for rs in ratios]
    max_stretch = round(max(v_stretch) if v_stretch else 1.0, 4)
    over_stretched = sum(1 for r in v_stretch if r > 1.05)

    # Write visual 3D stretch heatmap attribute (blue=relaxed, green=1.0, red>=1.15).
    col_attr = mesh.color_attributes.get(ATTR_STRETCH_MAP)
    if col_attr is None:
        col_attr = mesh.color_attributes.new(ATTR_STRETCH_MAP, "BYTE_COLOR", "POINT")
    for idx, r in enumerate(v_stretch):
        t = max(0.0, min(1.0, (r - 0.90) / 0.25))
        red = max(0.0, min(1.0, (t - 0.4) / 0.6))
        grn = max(0.0, min(1.0, 1.0 - abs(t - 0.45) * 2.0))
        blu = max(0.0, min(1.0, (0.5 - t) / 0.5))
        col_attr.data[idx].color = (red, grn, blu, 1.0)

    # 2. Body penetration check & outward face-orientation count.
    pen_points = []
    max_pen_mm = 0.0
    flipped_faces = 0
    if body_obj is not None and body_obj.type == "MESH" and len(body_obj.data.polygons) > 0:
        bmw = body_obj.matrix_world
        body_obj.data.calc_loop_triangles()
        bvh = BVHTree.FromPolygons(
            [bmw @ v.co for v in body_obj.data.vertices],
            [tuple(t.vertices) for t in body_obj.data.loop_triangles],
            all_triangles=True,
        )
        for v in mesh.vertices:
            p = mw @ v.co
            loc, nrm, _i, _d = bvh.find_nearest(p)
            if loc is not None and nrm.length > 1e-6:
                sd = float((p - loc).dot(nrm.normalized()))
                if sd < -5e-4:
                    pen_points.append((float(p.x), float(p.y), float(p.z)))
                    max_pen_mm = max(max_pen_mm, -sd * 1000.0)
        for poly in mesh.polygons:
            c = mw @ poly.center
            fn = (mw.to_3x3() @ poly.normal).normalized()
            loc, nrm, _i, _d = bvh.find_nearest(c)
            if loc is not None and nrm.length > 1e-6 and float(fn.dot(nrm.normalized())) < -0.2:
                flipped_faces += 1

    # Write Face Side color attribute (front = blue, back/flipped = red) & self-intersection check.
    side_attr = mesh.color_attributes.get("angelo_face_side") or mesh.color_attributes.new("angelo_face_side", "BYTE_COLOR", "CORNER")
    flipped_polys = set()
    if body_obj is not None and body_obj.type == "MESH" and len(body_obj.data.polygons) > 0:
        for poly in mesh.polygons:
            c, fn = mw @ poly.center, (mw.to_3x3() @ poly.normal).normalized()
            loc, nrm, _i, _d = bvh.find_nearest(c)
            if loc is not None and nrm.length > 1e-6 and float(fn.dot(nrm.normalized())) < -0.2:
                flipped_polys.add(poly.index)
    for poly in mesh.polygons:
        col = (0.95, 0.22, 0.20, 1.0) if poly.index in flipped_polys else (0.18, 0.56, 0.96, 1.0)
        for li in poly.loop_indices:
            side_attr.data[li].color = col
    mesh.calc_loop_triangles()
    g_bvh = BVHTree.FromPolygons([mw @ v.co for v in mesh.vertices], [tuple(t.vertices) for t in mesh.loop_triangles], all_triangles=True)
    raw_overlaps = g_bvh.overlap(g_bvh)
    tris_v = [set(t.vertices) for t in mesh.loop_triangles]
    self_intersections = sum(1 for a, b in raw_overlaps if a < b and tris_v[a].isdisjoint(tris_v[b]))

    seam_lines = []
    if SEAM_PAIRS_PROP in mesh:
        try:
            for item in json.loads(str(mesh[SEAM_PAIRS_PROP])):
                if "a_mid" in item and "b_mid" in item:
                    seam_lines.extend([tuple(item["a_mid"]), tuple(item["b_mid"])])
                elif "a_mid" in item:
                    m = item["a_mid"]
                    seam_lines.extend([(m[0], m[1], m[2] - 0.01), (m[0], m[1], m[2] + 0.01)])
        except (ValueError, TypeError):
            pass

    if install_overlay:
        install_diagnosis_overlay(pen_points=pen_points[:500], seam_lines=seam_lines[:500])

    from .garment_pattern_editor_audit import extra_cloth_diagnosis
    extra = extra_cloth_diagnosis(garment_obj)
    return {
        "max_stretch_ratio": max_stretch, "over_stretched_verts": over_stretched,
        "penetrating_verts": len(pen_points), "max_penetration_mm": round(max_pen_mm, 3),
        "flipped_faces": flipped_faces, "self_intersections": self_intersections,
        "stretch_attribute": ATTR_STRETCH_MAP, "face_side_attribute": "angelo_face_side",
        "overlay_active": diagnosis_overlay_active(), **extra,
    }


def register():
    if _on_load_pre not in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.append(_on_load_pre)


def unregister():
    clear_diagnosis_overlay()
    if _on_load_pre in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.remove(_on_load_pre)
