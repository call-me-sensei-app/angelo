# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Angelo 5.3.1 builders for gap-spaced pave/halo/shoulder/eternity rows and surface-conformed ring engraving."""

import json
import math

import bmesh
import bpy
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

from .jewelry_build_ops import ensure_alloy_material, ensure_gem_material, scene_mm_scale
from .jewelry_gem_math import build_gem_geometry, build_gem_seat_cutter, cut_contour_2d, offset_contour_2d
from .jewelry_math import distribute_pave_along_polyline, gem_dimensions_and_carat
from .jewelry_spec import JEWELRY_GEM_PROP, JEWELRY_RING_PROP, JEWELRY_SETTING_PROP
from .refusal_codes import RefusalError
from .v300_path_guard import require_read_path

MAX_PAVE_STONES = 512


def _scene_depsgraph(scene):
    vl = scene.view_layers[0] if scene.view_layers else bpy.context.view_layer
    vl.update()
    dg = vl.depsgraph
    dg.update()
    return dg


def _resolve_pave_path(params, sc, gem_info_fn, curve_obj=None, gem_obj=None, host_obj=None):
    """Resolve (points_bu, closed, default_normal_mode, center_bu) for all pavé modes."""
    mode = str(params.get("pave_mode", "AUTO")).upper()
    if mode == "AUTO":
        if curve_obj is not None and curve_obj.type == "CURVE":
            mode = "CURVE"
        elif gem_obj is not None:
            mode = "HALO_AROUND_GEM"
        elif host_obj is not None and host_obj.get(JEWELRY_RING_PROP):
            mode = "ETERNITY_BAND"
        else:
            mode = "HALO_AROUND_GEM"

    if mode == "CURVE" and curve_obj is not None and curve_obj.type == "CURVE" and curve_obj.data.splines:
        sp = curve_obj.data.splines[0]
        wm = curve_obj.matrix_world
        pts = [tuple(wm @ Vector(bp.co)) for bp in sp.bezier_points] if sp.type == "BEZIER" else [tuple(wm @ Vector(pt.co[:3])) for pt in sp.points]
        return pts, bool(sp.use_cyclic_u), "PLANE_NORMAL", Vector((0.0, 0.0, 0.0))

    if mode in ("RING_SHOULDERS", "ETERNITY_BAND") and host_obj is not None:
        r_out_mm = 10.6
        if isinstance(host_obj.get(JEWELRY_RING_PROP), str):
            try:
                rm = json.loads(host_obj[JEWELRY_RING_PROP])
                r_out_mm = float(rm.get("crown_outer_z_mm", 0.5 * float(rm.get("inner_diameter_mm", 17.32)) + float(rm.get("thickness_top_mm", 2.0))))
            except ValueError:
                pass
        wm = host_obj.matrix_world
        r_bu = r_out_mm * sc
        if mode == "RING_SHOULDERS":
            n_seg = 48
            pts = [tuple(wm @ Vector((r_bu * math.sin(a), 0.0, r_bu * math.cos(a))))
                   for k in range(n_seg + 1) for a in (math.radians(-65.0 + 130.0 * k / n_seg),)]
            return pts, False, "RADIAL_OUTWARD", wm.translation.copy()
        n_seg = 72
        pts = [tuple(wm @ Vector((r_bu * math.sin(2.0 * math.pi * k / n_seg), 0.0, r_bu * math.cos(2.0 * math.pi * k / n_seg))))
               for k in range(n_seg)]
        return pts, True, "RADIAL_OUTWARD", wm.translation.copy()

    # HALO_AROUND_GEM (or fallback XY halo): follows gem's actual contour at gem Z with +Z table normals!
    start_d = float(params.get("start_gem_mm", 1.5))
    gap_mm = float(params.get("gap_mm", 0.20))
    if gem_obj is not None:
        ginfo = gem_info_fn(gem_obj, sc)
        base_c = cut_contour_2d(ginfo["cut"], ginfo["width_mm"], ginfo["length_mm"], n=48)
        off_mm = 0.5 * start_d + gap_mm + 0.35
        halo_2d = offset_contour_2d(base_c, off_mm)
        wm = ginfo["matrix"]
        pts = [tuple(wm @ Vector((px * sc, py * sc, 0.0))) for px, py in halo_2d]
        return pts, True, "PLANE_NORMAL", wm.translation.copy()

    ctr_mm = params.get("halo_center_mm") or [0.0, 0.0, 0.0]
    ctr = Vector((float(ctr_mm[0]) * sc, float(ctr_mm[1]) * sc, float(ctr_mm[2]) * sc))
    r_bu = float(params.get("halo_radius_mm", 8.8)) * sc
    pts = [(ctr.x + r_bu * math.cos(2.0 * math.pi * k / 64.0), ctr.y + r_bu * math.sin(2.0 * math.pi * k / 64.0), ctr.z) for k in range(64)]
    return pts, True, "PLANE_NORMAL", ctr


def _frame_for_pave(pos_v, tang_v, host_bvh, host_wmat, orient_mode, center_v):
    if host_bvh is not None:
        local_p = host_wmat.inverted_safe() @ pos_v
        loc, nrm, _idx, _d = host_bvh.find_nearest(local_p)
        if loc is not None and nrm is not None:
            w_nrm = (host_wmat.to_3x3().inverted_safe().transposed() @ nrm).normalized()
            x_ax = (tang_v - w_nrm * tang_v.dot(w_nrm))
            x_ax = x_ax.normalized() if x_ax.length > 1e-6 else w_nrm.orthogonal().normalized()
            y_ax = w_nrm.cross(x_ax).normalized()
            m = Matrix((x_ax, y_ax, w_nrm)).transposed().to_4x4()
            m.translation = host_wmat @ loc
            return m
    if orient_mode == "RADIAL_OUTWARD":
        rad = pos_v - center_v
        z_ax = rad.normalized() if rad.length > 1e-6 else Vector((0.0, 0.0, 1.0))
    else:
        z_ax = Vector((0.0, 0.0, 1.0))
    x_ax = (tang_v - z_ax * tang_v.dot(z_ax))
    x_ax = x_ax.normalized() if x_ax.length > 1e-6 else Vector((1.0, 0.0, 0.0))
    y_ax = z_ax.cross(x_ax).normalized()
    m = Matrix((x_ax, y_ax, z_ax)).transposed().to_4x4()
    m.translation = pos_v
    return m


def build_pave_curve(scene, params, gem_info_fn, add_prong_fn, curve_obj=None, host_obj=None, gem_obj=None,
                     *, assign_material_now=True, track_id=None, link_to_scene=True):
    """Distribute exact edge-to-edge gap-spaced pavé stones with paired castable shared prongs & seat cutters."""
    sc = scene_mm_scale(scene)
    pts, closed, default_orient, ctr_v = _resolve_pave_path(params, sc, gem_info_fn, curve_obj=curve_obj, gem_obj=gem_obj, host_obj=host_obj)
    orient_req = str(params.get("orientation_mode", "AUTO")).upper()
    orient_mode = default_orient if orient_req == "AUTO" else orient_req

    stones, prongs = distribute_pave_along_polyline(
        pts,
        start_dia_mm=float(params.get("start_gem_mm", 1.5)),
        end_dia_mm=float(params.get("end_gem_mm", 1.5)),
        gap_mm=float(params.get("gap_mm", 0.20)),
        closed=closed,
        unit_scale_m=sc,
    )
    if len(stones) > MAX_PAVE_STONES:
        raise RefusalError(f"Pavé stone count {len(stones)} exceeds safety limit ({MAX_PAVE_STONES})", code="BUDGET")

    cut = str(params.get("gem_cut", "ROUND_BRILLIANT")).upper()
    species = str(params.get("gem_species", "DIAMOND")).upper()
    alloy = str(params.get("alloy", "GOLD_18K_YELLOW")).upper()
    name = str(params.get("setting_name") or "Pave_Row")

    host_bvh = None
    host_wmat = Matrix.Identity(4)
    if host_obj is not None and host_obj.type == "MESH" and orient_req == "AUTO":
        bm_h = bmesh.new()
        try:
            bm_h.from_mesh(host_obj.data)
            bm_h.faces.ensure_lookup_table()
            host_bvh = BVHTree.FromBMesh(bm_h)
            host_wmat = host_obj.matrix_world.copy()
        finally:
            bm_h.free()

    gem_mat = ensure_gem_material(species) if assign_material_now else None
    created_gems = []
    total_ct = 0.0
    bm_cut = bmesh.new() if params.get("create_cutters", True) else None
    bm_pr = bmesh.new() if params.get("add_shared_prongs", True) else None
    try:
        for idx, st in enumerate(stones):
            dims = gem_dimensions_and_carat(cut, species=species, size_mm=st["diameter_mm"])
            total_ct += dims["carat"]
            frame = _frame_for_pave(Vector(st["pos_m"]), Vector(st["tangent"]), host_bvh, host_wmat, orient_mode, ctr_v)
            verts, faces = build_gem_geometry(cut, dims["width_mm"], dims["length_mm"], dims["depth_mm"], unit_scale_m=sc)
            bm_g = bmesh.new()
            try:
                gv = [bm_g.verts.new(v) for v in verts]
                for f in faces:
                    face = bm_g.faces.new([gv[i] for i in f])
                    face.smooth = (cut == "CABOCHON")
                bmesh.ops.recalc_face_normals(bm_g, faces=list(bm_g.faces))
                me = bpy.data.meshes.new(f"{name}_Gem_{idx:03d}_Mesh")
                bm_g.to_mesh(me)
                me.update()
                if callable(track_id):
                    track_id(me)
            finally:
                bm_g.free()
            if gem_mat is not None:
                me.materials.append(gem_mat)
            go = bpy.data.objects.new(f"{name}_Gem_{idx:03d}", me)
            if callable(track_id):
                track_id(go)
            go.matrix_world = frame
            go[JEWELRY_GEM_PROP] = json.dumps(dims)
            if link_to_scene:
                scene.collection.objects.link(go)
            created_gems.append(go)

            if bm_cut is not None:
                cv, cf = build_gem_seat_cutter(cut, dims["width_mm"], dims["length_mm"], dims["depth_mm"], unit_scale_m=sc)
                c_bmv = [bm_cut.verts.new(frame @ Vector(v)) for v in cv]
                for f in cf:
                    bm_cut.faces.new([c_bmv[i] for i in f])

        if bm_pr is not None:
            for pr in prongs:
                frame = _frame_for_pave(Vector(pr["pos_m"]), Vector(pr["tangent"]), host_bvh, host_wmat, orient_mode, ctr_v)
                pr_r = max(0.31 * sc, 0.5 * pr["diameter_mm"] * sc)
                lat = float(pr.get("lateral_offset_mm", 0.35)) * sc
                for side in (-1.0, 1.0):
                    p_base = frame @ Vector((0.0, side * lat, -pr_r * 2.2))
                    p_tip = frame @ Vector((0.0, side * lat, pr_r * 1.15))
                    add_prong_fn(bm_pr, p_base, p_tip, pr_r * 1.04, pr_r * 0.94, segs=10)

        cutter_obj = None
        if bm_cut is not None and bm_cut.faces:
            bmesh.ops.recalc_face_normals(bm_cut, faces=list(bm_cut.faces))
            c_me = bpy.data.meshes.new(f"{name}_Cutters_Mesh")
            bm_cut.to_mesh(c_me)
            c_me.update()
            if callable(track_id):
                track_id(c_me)
            cutter_obj = bpy.data.objects.new(f"{name}_Cutters", c_me)
            if callable(track_id):
                track_id(cutter_obj)
            cutter_obj.display_type = "WIRE"
            cutter_obj.hide_render = True
            cutter_obj[JEWELRY_SETTING_PROP] = json.dumps({"kind": "PAVE_CUTTERS", "alloy": alloy})
            if link_to_scene:
                scene.collection.objects.link(cutter_obj)

        prong_obj = None
        if bm_pr is not None and bm_pr.faces:
            for f in bm_pr.faces:
                f.smooth = True
            bmesh.ops.recalc_face_normals(bm_pr, faces=list(bm_pr.faces))
            p_me = bpy.data.meshes.new(f"{name}_SharedProngs_Mesh")
            bm_pr.to_mesh(p_me)
            p_me.update()
            if callable(track_id):
                track_id(p_me)
            if assign_material_now:
                p_me.materials.append(ensure_alloy_material(alloy))
            prong_obj = bpy.data.objects.new(f"{name}_SharedProngs", p_me)
            if callable(track_id):
                track_id(prong_obj)
            prong_obj[JEWELRY_SETTING_PROP] = json.dumps({"kind": "PAVE_SHARED_PRONGS", "alloy": alloy})
            if link_to_scene:
                scene.collection.objects.link(prong_obj)
    finally:
        if bm_cut is not None:
            bm_cut.free()
        if bm_pr is not None:
            bm_pr.free()

    return created_gems, prong_obj, cutter_obj, {
        "object": prong_obj.name if prong_obj else (created_gems[0].name if created_gems else name),
        "created_gems": [g.name for g in created_gems],
        "stone_count": len(created_gems),
        "total_carat": round(total_ct, 4),
        "shared_prongs": prong_obj.name if prong_obj else None,
        "cutters": cutter_obj.name if cutter_obj else None,
        "gap_mm": float(params.get("gap_mm", 0.20)),
        "orientation_mode": orient_mode,
    }


def build_ring_engraving(scene, params, host_obj=None, *, assign_material_now=True, track_id=None,
                         link_to_scene=True, temp_coll=None, stage_ctx=None):
    """Wrap subdivided extruded 3D text onto a ring's actual inner/outer surface, honoring host transform & boolean."""
    sc = scene_mm_scale(scene)
    r_inner_mm = float(params.get("ring_diameter_mm", 17.32)) * 0.5
    r_outer_mm = r_inner_mm + 2.0
    if host_obj is not None and isinstance(host_obj.get(JEWELRY_RING_PROP), str):
        try:
            rmeta = json.loads(host_obj[JEWELRY_RING_PROP])
            r_inner_mm = 0.5 * float(rmeta.get("inner_diameter_mm", r_inner_mm * 2.0))
            r_outer_mm = r_inner_mm + float(rmeta.get("thickness_bottom_mm", 1.8))
        except ValueError:
            pass

    inside = bool(params.get("engrave_inside", True))
    recessed = bool(params.get("engrave_recessed", True))
    depth_bu = float(params.get("engrave_depth_mm", 0.25)) * sc
    font_bu = float(params.get("engrave_font_mm", 1.6)) * sc
    label = str(params.get("engrave_text") or "18K ANGELO")
    name = str(params.get("setting_name") or "Ring_Engraving")

    font_curve = bpy.data.curves.new(f"{name}_FontTmp", type="FONT")
    font_curve.body = label
    font_curve.size = font_bu
    font_curve.extrude = depth_bu * 0.85
    font_curve.align_x = "CENTER"
    font_curve.align_y = "CENTER"
    font_curve.resolution_u = 8
    font_path = params.get("font_path")
    if font_path:
        fp = require_read_path(font_path)
        if not fp.is_file():
            raise RefusalError(f"Engraving font not found: {fp}", code="VALIDATION")
        font_curve.font = bpy.data.fonts.load(str(fp), check_existing=True)

    coll = temp_coll or scene.collection
    tmp_obj = bpy.data.objects.new(f"{name}_TmpObj", font_curve)
    if stage_ctx is not None:
        stage_ctx.track_id(tmp_obj)
        stage_ctx.track_id(font_curve)
    coll.objects.link(tmp_obj)
    if stage_ctx is not None:
        from .action_budget import _update_stage
        _update_stage(stage_ctx)
    elif scene.view_layers:
        scene.view_layers[0].update()

    host_bvh = None
    if host_obj is not None and host_obj.type == "MESH":
        bm_h = bmesh.new()
        try:
            bm_h.from_mesh(host_obj.data)
            host_bvh = BVHTree.FromBMesh(bm_h)
        finally:
            bm_h.free()

    try:
        dg = _scene_depsgraph(scene)
        eval_o = tmp_obj.evaluated_get(dg)
        raw_me = eval_o.to_mesh()
        bm = bmesh.new()
        try:
            bm.from_mesh(raw_me)
            bmesh.ops.remove_doubles(bm, verts=list(bm.verts), dist=1e-6)
            max_edge = 0.15 * sc
            long_edges = [e for e in bm.edges if e.calc_length() > max_edge]
            if long_edges:
                bmesh.ops.subdivide_edges(bm, edges=long_edges, cuts=2)
            bmesh.ops.triangulate(bm, faces=list(bm.faces))

            base_r = (r_inner_mm if inside else r_outer_mm) * sc
            sign = (1.0 if recessed else -1.0) if inside else (-1.0 if recessed else 1.0)
            for v in bm.verts:
                theta = math.pi + (v.co.x / max(1e-6, base_r)) * (-1.0 if inside else 1.0)
                st, ct = math.sin(theta), math.cos(theta)
                surf_r = base_r
                if host_bvh is not None:
                    probe = Vector((base_r * st, v.co.y, base_r * ct))
                    loc, _nrm, _idx, _d = host_bvh.find_nearest(probe)
                    if loc is not None:
                        surf_r = math.hypot(loc.x, loc.z)
                rad = surf_r + sign * (v.co.z + 0.18 * depth_bu)
                v.co = Vector((rad * st, v.co.y, rad * ct))
            bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
            me = bpy.data.meshes.new(f"{name}_Mesh")
            bm.to_mesh(me)
            me.update()
            if callable(track_id):
                track_id(me)
        finally:
            bm.free()
            eval_o.to_mesh_clear()
    finally:
        if tmp_obj.name in coll.objects:
            coll.objects.unlink(tmp_obj)
        if stage_ctx is None:
            bpy.data.objects.remove(tmp_obj, do_unlink=True)
            if font_curve.users == 0:
                bpy.data.curves.remove(font_curve)

    eng_obj = bpy.data.objects.new(name, me)
    if callable(track_id):
        track_id(eng_obj)
    if host_obj is not None:
        eng_obj.matrix_world = host_obj.matrix_world.copy()
    if link_to_scene:
        scene.collection.objects.link(eng_obj)
    alloy = str(params.get("alloy", "GOLD_18K_YELLOW")).upper()
    if assign_material_now:
        me.materials.append(ensure_alloy_material(alloy))
    eng_obj[JEWELRY_SETTING_PROP] = json.dumps({"kind": "RING_ENGRAVE", "text": label, "recessed": recessed, "alloy": alloy})

    applied_bool = False
    if params.get("apply_boolean", True) and host_obj is not None and host_obj.type == "MESH":
        mod = host_obj.modifiers.new(f"Engrave_{name[:16]}", "BOOLEAN")
        mod.operation = "DIFFERENCE" if recessed else "UNION"
        mod.solver = "EXACT"
        mod.object = eng_obj
        eng_obj.display_type = "WIRE"
        eng_obj.hide_render = True
        applied_bool = True
    elif recessed:
        eng_obj.display_type = "WIRE"
        eng_obj.hide_render = True

    return eng_obj, {
        "object": eng_obj.name, "text": label, "inside": inside, "recessed": recessed,
        "depth_mm": round(depth_bu / sc, 3), "boolean_attached": applied_bool,
        "vertices": len(me.vertices), "faces": len(me.polygons),
    }
