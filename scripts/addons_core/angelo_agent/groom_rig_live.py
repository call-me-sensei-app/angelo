# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Groom Geometry Nodes interpolated child strands, interactive groom brush ops & multi-gait creature fitting."""

import math

import bpy
from mathutils import Euler, Vector


def attach_child_strands_geonodes(groom_obj, child_multiplier=8, spread_radius=0.025, seed=19):
    """Attach GPU-evaluated Geometry Nodes interpolated child-strand multiplier onto ``groom_obj``."""
    mult = max(1, min(64, int(child_multiplier)))
    if mult <= 1:
        return None
    ng = bpy.data.node_groups.new(f"Angelo_GroomChildren_{groom_obj.name[:16]}", "GeometryNodeTree")
    ng.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    ng.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    n_in, n_out = ng.nodes.new("NodeGroupInput"), ng.nodes.new("NodeGroupOutput")

    # Duplicate guide curves ``mult`` times and apply tip-weighted radial clump/frizz offset on GPU
    dup = ng.nodes.new("GeometryNodeDuplicateElements")
    dup.domain = "SPLINE"
    ng.links.new(n_in.outputs["Geometry"], dup.inputs["Geometry"])
    dup.inputs["Amount"].default_value = mult

    rnd = ng.nodes.new("FunctionNodeRandomValue")
    rnd.data_type = "FLOAT_VECTOR"
    r = float(spread_radius)
    rnd.inputs["Min"].default_value = (-r, -r, -r * 0.5)
    rnd.inputs["Max"].default_value = (r, r, r * 0.5)
    rnd.inputs["Seed"].default_value = int(seed)
    ng.links.new(dup.outputs["Duplicate Index"], rnd.inputs["ID"])

    spl_param = ng.nodes.new("GeometryNodeSplineParameter")
    v_sc = ng.nodes.new("ShaderNodeVectorMath")
    v_sc.operation = "SCALE"
    ng.links.new(rnd.outputs["Value"], v_sc.inputs[0])
    ng.links.new(spl_param.outputs["Factor"], v_sc.inputs["Scale"])

    set_p = ng.nodes.new("GeometryNodeSetPosition")
    ng.links.new(dup.outputs["Geometry"], set_p.inputs["Geometry"])
    ng.links.new(v_sc.outputs["Vector"], set_p.inputs["Offset"])

    join = ng.nodes.new("GeometryNodeJoinGeometry")
    ng.links.new(n_in.outputs["Geometry"], join.inputs["Geometry"])
    ng.links.new(set_p.outputs["Geometry"], join.inputs["Geometry"])
    ng.links.new(join.outputs["Geometry"], n_out.inputs["Geometry"])

    mod = groom_obj.modifiers.get("Angelo_Groom_Children") or groom_obj.modifiers.new("Angelo_Groom_Children", "NODES")
    mod.node_group = ng
    return mod


def apply_groom_brush_stroke(groom_obj, brush_mode, stroke_origin, stroke_dir, radius=0.18, strength=0.65):
    """Apply COMB, CUT, LENGTH, or PUFF groom brush stroke directly to curve guide splines (pins roots)."""
    if groom_obj is None or groom_obj.type != "CURVE":
        return {"edited_strands": 0}
    orig = Vector(stroke_origin)
    sdir = Vector(stroke_dir)
    if sdir.length > 1e-6:
        sdir.normalize()
    rad = max(0.01, float(radius))
    st = max(0.01, min(1.0, float(strength)))
    inv_mw = groom_obj.matrix_world.inverted() if abs(groom_obj.matrix_world.determinant()) > 1e-12 else groom_obj.matrix_world
    loc_orig = inv_mw @ orig
    loc_dir = (inv_mw.to_3x3() @ sdir).normalized() if sdir.length > 1e-6 else Vector((0, 0, -1))
    mode = str(brush_mode or "COMB").upper()
    edited = 0

    for sp in groom_obj.data.splines:
        pts = sp.points
        n = len(pts)
        if n < 2:
            continue
        root_co = Vector(pts[0].co[:3])
        hit_any = False
        if mode == "CUT":
            keep_n = n
            for i in range(1, n):
                p = Vector(pts[i].co[:3])
                if (p - loc_orig).length <= rad:
                    keep_n = max(2, i)
                    hit_any = True
                    break
            if hit_any:
                # Pull remaining points back to cut point to preserve spline count smoothly
                cut_co = Vector(pts[keep_n - 1].co[:3])
                for i in range(keep_n, n):
                    pts[i].co = (cut_co.x, cut_co.y, cut_co.z, 1.0)
                edited += 1
            continue

        # Record rest segment lengths to preserve hair length during COMB
        rest_lens = [(Vector(pts[i].co[:3]) - Vector(pts[i - 1].co[:3])).length for i in range(1, n)]
        for i in range(1, n):
            p = Vector(pts[i].co[:3])
            d = (p - loc_orig).length
            if d < rad:
                w = (1.0 - d / rad) * st * (i / float(n - 1))
                if mode == "COMB":
                    p = p + loc_dir * (rad * 0.35 * w)
                elif mode == "LENGTH":
                    seg = p - Vector(pts[i - 1].co[:3])
                    p = p + seg * (0.45 * w)
                elif mode == "PUFF":
                    out_v = p - root_co
                    if out_v.length > 1e-6:
                        p = p + out_v.normalized() * (rad * 0.2 * w)
                pts[i].co = (p.x, p.y, p.z, 1.0)
                hit_any = True
        if hit_any and mode == "COMB":
            # Inextensible strand length preservation pass from root to tip
            for i in range(1, n):
                prev = Vector(pts[i - 1].co[:3])
                cur = Vector(pts[i].co[:3])
                dv = cur - prev
                if dv.length > 1e-7:
                    np_co = prev + dv.normalized() * rest_lens[i - 1]
                    pts[i].co = (np_co.x, np_co.y, np_co.z, 1.0)
        if hit_any:
            edited += 1
    return {"brush_mode": mode, "edited_strands": edited}


def fit_creature_bounds_from_mesh(target_mesh, default_len, default_hgt):
    """Auto-measure body_length and body_height directly from an arbitrary creature mesh's world bounds."""
    if target_mesh is None or target_mesh.type != "MESH" or not target_mesh.bound_box:
        return float(default_len), float(default_hgt), Vector((0.0, 0.0, 0.0))
    corners = [target_mesh.matrix_world @ Vector(c) for c in target_mesh.bound_box]
    min_y, max_y = min(v.y for v in corners), max(v.y for v in corners)
    min_z, max_z = min(v.z for v in corners), max(v.z for v in corners)
    min_x, max_x = min(v.x for v in corners), max(v.x for v in corners)
    blen = max(0.25, max_y - min_y)
    bhgt = max(0.15, (max_z - min_z) * 0.62)
    origin = Vector(((min_x + max_x) * 0.5, (min_y + max_y) * 0.5, min_z))
    return blen, bhgt, origin


def gait_phase_offset(gait, pair_idx, side_s):
    """Return physical footfall phase offset in [0, 1) for WALK, TROT, GALLOP, WING_FLAP, or SLITHER."""
    g = str(gait or "WALK").upper()
    if g == "TROT":
        return 0.0 if ((pair_idx % 2 == 0) == (side_s == "L")) else 0.5
    if g == "GALLOP":
        base = 0.0 if pair_idx == 0 else 0.52
        return (base + (0.14 if side_s == "R" else 0.0)) % 1.0
    return ((pair_idx * 0.25) + (0.5 if side_s == "R" else 0.0)) % 1.0


def animate_wings_and_spine(arm_obj, gait, frame, phase):
    """Animate wing flapping & serpentine/gallop spine undulation cleanly on pose bones."""
    g = str(gait or "WALK").upper()
    for pb in arm_obj.pose.bones:
        if pb.name.startswith("Wing_"):
            sgn = -1.0 if "_L_" in pb.name else 1.0
            amp = 0.72 if g == "WING_FLAP" else 0.18
            lag = 0.35 if pb.name.endswith("_Outer") else 0.0
            ang = math.sin(2.0 * math.pi * (phase - lag)) * amp * sgn
            pb.rotation_mode = "XYZ"
            pb.rotation_euler = Euler((0.0, ang, 0.0), "XYZ")
            pb.keyframe_insert("rotation_euler", frame=frame)
        elif pb.name.startswith("Spine_") and g in {"SLITHER", "GALLOP"}:
            idx = int(pb.name.split("_")[-1])
            pb.rotation_mode = "XYZ"
            if g == "SLITHER":
                yaw = 0.32 * math.sin(2.0 * math.pi * phase - idx * 0.55)
                pb.rotation_euler = Euler((0.0, 0.0, yaw), "XYZ")
            else:
                pitch = 0.18 * math.sin(2.0 * math.pi * phase - idx * 0.4)
                pb.rotation_euler = Euler((pitch, 0.0, 0.0), "XYZ")
            pb.keyframe_insert("rotation_euler", frame=frame)
