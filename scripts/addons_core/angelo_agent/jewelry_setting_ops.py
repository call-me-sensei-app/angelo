# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Angelo 5.3.1 builders for unioned manifold prong heads, bezels, seat-cut booleans & setting dispatcher."""

import json
import math

import bmesh
import bpy
from mathutils import Matrix, Vector

from .jewelry_build_ops import ensure_alloy_material, scene_mm_scale, setup_millimeter_scene
from .jewelry_gem_math import build_gem_seat_cutter, cut_contour_2d, cut_prong_anchors, offset_contour_2d
from .jewelry_pave_engrave_ops import (
    _scene_depsgraph,
    build_pave_curve as _build_pave_curve_impl,
    build_ring_engraving,
)
from .jewelry_spec import JEWELRY_GEM_PROP, JEWELRY_SETTING_PROP
from .refusal_codes import RefusalError


def _gem_info_from_obj(gem_obj, sc):
    """Read calibrated gem dimensions (mm), cut & world matrix from ``gem_obj`` (honoring ``scale_length``)."""
    if gem_obj is None:
        return {"cut": "ROUND_BRILLIANT", "width_mm": 6.5, "length_mm": 6.5, "depth_mm": 4.0, "matrix": Matrix.Identity(4)}
    meta = {}
    if isinstance(gem_obj.get(JEWELRY_GEM_PROP), str):
        try:
            meta = json.loads(gem_obj[JEWELRY_GEM_PROP])
        except ValueError:
            meta = {}
    if meta.get("width_mm") and meta.get("depth_mm"):
        return {
            "cut": str(meta.get("cut", "ROUND_BRILLIANT")).upper(),
            "width_mm": float(meta["width_mm"]),
            "length_mm": float(meta.get("length_mm", meta["width_mm"])),
            "depth_mm": float(meta["depth_mm"]),
            "matrix": gem_obj.matrix_world.copy(),
        }
    bb = [Vector(c) for c in gem_obj.bound_box]
    xs, ys, zs = [v.x for v in bb], [v.y for v in bb], [v.z for v in bb]
    return {
        "cut": "ROUND_BRILLIANT",
        "width_mm": max(1.0, (max(xs) - min(xs)) / sc),
        "length_mm": max(1.0, (max(ys) - min(ys)) / sc),
        "depth_mm": max(0.8, (max(zs) - min(zs)) / sc),
        "matrix": gem_obj.matrix_world.copy(),
    }


def _add_tapered_prong(bm, base_pt, tip_pt, r_base, r_tip, segs=12, is_v_tip=False):
    """Add one watertight rounded-tip prong cylinder (or protective V-tip prong) into ``bm``."""
    axis = tip_pt - base_pt
    length = axis.length
    if length < 1e-7:
        return
    z_ax = axis.normalized()
    ref = Vector((1.0, 0.0, 0.0)) if abs(z_ax.x) < 0.85 else Vector((0.0, 1.0, 0.0))
    x_ax = z_ax.cross(ref).normalized()
    y_ax = z_ax.cross(x_ax).normalized()
    sx = 1.25 if is_v_tip else 1.0
    sy = 0.92 if is_v_tip else 1.0

    rings_spec = [
        (0.0, r_base * 0.92),
        (0.08, r_base),
        (0.65, 0.55 * r_base + 0.45 * r_tip),
        (0.92, r_tip),
        (1.0, r_tip * 0.68),
        (1.0 + (r_tip * 0.45 / max(1e-6, length)), r_tip * 0.25),
    ]
    ring_verts = []
    for t, r in rings_spec:
        c = base_pt + axis * t
        rv = []
        for k in range(segs):
            a = 2.0 * math.pi * k / float(segs)
            rv.append(bm.verts.new(c + (x_ax * (math.cos(a) * sx) + y_ax * (math.sin(a) * sy)) * r))
        ring_verts.append(rv)

    b_ctr = bm.verts.new(base_pt - z_ax * (r_base * 0.12))
    t_ctr = bm.verts.new(tip_pt + z_ax * (r_tip * 0.58))
    for k in range(segs):
        nk = (k + 1) % segs
        bm.faces.new([ring_verts[0][nk], ring_verts[0][k], b_ctr])
    for r0, r1 in zip(ring_verts, ring_verts[1:]):
        for k in range(segs):
            nk = (k + 1) % segs
            bm.faces.new([r0[k], r0[nk], r1[nk], r1[k]])
    top_r = ring_verts[-1]
    for k in range(segs):
        nk = (k + 1) % segs
        bm.faces.new([top_r[k], top_r[nk], t_ctr])


def _add_contour_rail(bm, contour_xy, z_pos, tube_r, tube_segs=10):
    """Sweep a watertight circular gallery rail along closed 2D contour ``[(x, y), ...]`` at ``z_pos``."""
    nu = len(contour_xy)
    if nu < 3:
        return
    rings = []
    for i in range(nu):
        p_prev = contour_xy[(i - 1) % nu]
        p_cur = contour_xy[i]
        p_next = contour_xy[(i + 1) % nu]
        tx, ty = p_next[0] - p_prev[0], p_next[1] - p_prev[1]
        tl = math.hypot(tx, ty) or 1.0
        rad_v = Vector((ty / tl, -tx / tl, 0.0))
        up_v = Vector((0.0, 0.0, 1.0))
        ctr = Vector((p_cur[0], p_cur[1], z_pos))
        rv = []
        for j in range(tube_segs):
            b = 2.0 * math.pi * j / float(tube_segs)
            rv.append(bm.verts.new(ctr + (rad_v * math.cos(b) + up_v * math.sin(b)) * tube_r))
        rings.append(rv)
    for i in range(nu):
        ni = (i + 1) % nu
        r0, r1 = rings[i], rings[ni]
        for j in range(tube_segs):
            nj = (j + 1) % tube_segs
            bm.faces.new([r0[j], r1[j], r1[nj], r0[nj]])


def _boolean_union_shells(scene, parts_bms, name, track_id=None, temp_coll=None, stage_ctx=None):
    """Fuse multiple watertight shell BMeshes into a single manifold mesh via EXACT Boolean union."""
    if not parts_bms:
        raise RefusalError(f"Setting '{name}' produced no geometry", code="INTERNAL_ERROR")
    coll = temp_coll or scene.collection
    owned = getattr(stage_ctx, "owned_ids", None)

    def _to_obj(bm_part, suffix):
        bmesh.ops.recalc_face_normals(bm_part, faces=list(bm_part.faces))
        m = bpy.data.meshes.new(f"{name}_{suffix}_TmpM")
        bm_part.to_mesh(m)
        m.update()
        o = bpy.data.objects.new(f"{name}_{suffix}_TmpO", m)
        if stage_ctx is not None:
            stage_ctx.track_id(o)
            stage_ctx.track_id(m)
        coll.objects.link(o)
        return o, m

    if len(parts_bms) == 1:
        bm0 = parts_bms[0]
        bmesh.ops.recalc_face_normals(bm0, faces=list(bm0.faces))
        for f in bm0.faces:
            f.smooth = True
        me = bpy.data.meshes.new(f"{name}_Mesh")
        bm0.to_mesh(me)
        me.update()
        if callable(track_id):
            track_id(me)
        return me

    tmp_objs, tmp_meshes = [], []
    try:
        base_obj, base_me = _to_obj(parts_bms[0], "0")
        tmp_objs.append(base_obj)
        tmp_meshes.append(base_me)
        for idx, bm_p in enumerate(parts_bms[1:], start=1):
            po, pm = _to_obj(bm_p, str(idx))
            tmp_objs.append(po)
            tmp_meshes.append(pm)
            mod = base_obj.modifiers.new(f"Union_{idx}", "BOOLEAN")
            mod.operation = "UNION"
            mod.solver = "EXACT"
            mod.object = po
        if stage_ctx is not None:
            from .action_budget import _update_stage
            _update_stage(stage_ctx)
        elif scene.view_layers:
            scene.view_layers[0].update()
        dg = _scene_depsgraph(scene)
        ev = base_obj.evaluated_get(dg)
        raw = ev.to_mesh()
        bm_out = bmesh.new()
        try:
            bm_out.from_mesh(raw)
            bmesh.ops.remove_doubles(bm_out, verts=list(bm_out.verts), dist=1e-6)
            bmesh.ops.recalc_face_normals(bm_out, faces=list(bm_out.faces))
            for f in bm_out.faces:
                f.smooth = True
            me = bpy.data.meshes.new(f"{name}_Mesh")
            bm_out.to_mesh(me)
            me.update()
            if callable(track_id):
                track_id(me)
            return me
        finally:
            bm_out.free()
            ev.to_mesh_clear()
    finally:
        for o in tmp_objs:
            o.modifiers.clear()
            if o.name in coll.objects:
                coll.objects.unlink(o)
            if stage_ctx is None:
                bpy.data.objects.remove(o, do_unlink=True)
        if stage_ctx is None:
            for m in tmp_meshes:
                if m.users == 0:
                    bpy.data.meshes.remove(m)


def _attach_gem_cutter_boolean(scene, host_obj, gem_obj, track_id=None, link_to_scene=True):
    """Find or create an unparented matched gem seat cutter and attach BOOLEAN DIFFERENCE (EXACT) to ``host_obj``."""
    cutter = None
    g_loc = gem_obj.matrix_world.translation
    for cand in scene.objects:
        if cand.type != "MESH" or cand == host_obj or cand == gem_obj:
            continue
        is_cut = bool(cand.get("angelo_jewelry_cutter") or "SEAT_CUTTER" in str(cand.get(JEWELRY_SETTING_PROP, ""))
                      or cand.name.endswith("_Cutter"))
        if not is_cut:
            continue
        if (cand.parent == gem_obj or cand.get("angelo_jewelry_cutter") == gem_obj.name
                or (cand.matrix_world.translation - g_loc).length < 1e-4):
            cutter = cand
            break
    if cutter is not None and cutter.parent is not None:
        mw = cutter.matrix_world.copy()
        cutter.parent = None
        cutter.matrix_world = mw
    created_cutter = None
    if cutter is None:
        sc = scene_mm_scale(scene)
        ginfo = _gem_info_from_obj(gem_obj, sc)
        cv, cf = build_gem_seat_cutter(ginfo["cut"], ginfo["width_mm"], ginfo["length_mm"], ginfo["depth_mm"], unit_scale_m=sc)
        bm = bmesh.new()
        try:
            bmv = [bm.verts.new(v) for v in cv]
            for f in cf:
                bm.faces.new([bmv[i] for i in f])
            bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
            c_me = bpy.data.meshes.new(f"{gem_obj.name}_Cutter_Mesh")
            bm.to_mesh(c_me)
            c_me.update()
            if callable(track_id):
                track_id(c_me)
        finally:
            bm.free()
        cutter = bpy.data.objects.new(f"{gem_obj.name}_Cutter", c_me)
        if callable(track_id):
            track_id(cutter)
        cutter.display_type = "WIRE"
        cutter.hide_render = True
        cutter.matrix_world = gem_obj.matrix_world.copy()
        cutter["angelo_jewelry_cutter"] = gem_obj.name
        cutter[JEWELRY_SETTING_PROP] = json.dumps({"kind": "SEAT_CUTTER", "gem": gem_obj.name})
        if link_to_scene:
            scene.collection.objects.link(cutter)
        created_cutter = cutter

    raw_tag = gem_obj.name
    if raw_tag.startswith("__angelo_"):
        raw_tag = "Gem"
    mod = host_obj.modifiers.new(f"SeatCut_{raw_tag[:16]}", "BOOLEAN")
    mod.operation = "DIFFERENCE"
    mod.solver = "EXACT"
    mod.object = cutter
    return mod.name, created_cutter


def build_prong_head(scene, params, gem_obj=None, *, assign_material_now=True, track_id=None,
                     link_to_scene=True, temp_coll=None, stage_ctx=None):
    """Build a single unioned, castable 3-12 prong head with cut-aware corners/V-tips & contoured gallery rails."""
    sc = scene_mm_scale(scene)
    ginfo = _gem_info_from_obj(gem_obj, sc)
    cut = ginfo["cut"]
    w_mm, l_mm, d_mm = ginfo["width_mm"], ginfo["length_mm"], ginfo["depth_mm"]
    n_prongs = max(3, min(12, int(params.get("prong_count", 4))))
    pr_r = 0.5 * max(0.65, float(params.get("prong_diameter_mm", 0.9))) * sc
    pr_h = float(params.get("prong_height_mm", max(2.2, d_mm * 0.78))) * sc
    d_bu = d_mm * sc
    z_top = (d_bu * 0.55 if cut == "CABOCHON" else 0.24 * d_bu) + pr_r * 0.65
    z_bot = (0.0 if cut == "CABOCHON" else -0.82 * d_bu) - max(0.35 * sc, pr_h * 0.22)
    name = str(params.get("setting_name") or f"ProngHead_{n_prongs}")

    anchors = cut_prong_anchors(cut, w_mm, l_mm, n_prongs)
    part_bms = []
    try:
        for ax_mm, ay_mm, is_v in anchors:
            px, py = ax_mm * sc, ay_mm * sc
            radial = Vector((px, py, 0.0))
            r_dir = radial.normalized() if radial.length > 1e-7 else Vector((1.0, 0.0, 0.0))
            top_pt = Vector((px, py, z_top)) + r_dir * (pr_r * 0.48)
            base_scale = 0.64 if cut != "CABOCHON" else 0.88
            base_pt = Vector((px * base_scale, py * base_scale, z_bot)) + r_dir * (pr_r * 0.35)
            bm_p = bmesh.new()
            _add_tapered_prong(bm_p, base_pt, top_pt, pr_r * 1.05, pr_r * 0.92, segs=12, is_v_tip=is_v)
            part_bms.append(bm_p)

        if params.get("gallery_rail", True):
            rail_r = max(0.36 * sc, pr_r * 0.78)
            contour_mm = cut_contour_2d(cut, w_mm, l_mm, n=28)
            outer_mm = offset_contour_2d(contour_mm, 0.42 * (pr_r / sc))
            z_upper = (0.12 * d_bu) if cut == "CABOCHON" else (-0.18 * d_bu)
            bm_r1 = bmesh.new()
            _add_contour_rail(bm_r1, [(p[0] * sc * 0.98, p[1] * sc * 0.98) for p in outer_mm], z_upper, rail_r, tube_segs=10)
            part_bms.append(bm_r1)

            lower_scale = 0.88 if cut == "CABOCHON" else 0.68
            bm_r2 = bmesh.new()
            _add_contour_rail(bm_r2, [(p[0] * sc * lower_scale, p[1] * sc * lower_scale) for p in outer_mm], z_bot + rail_r * 1.15, rail_r * 1.02, tube_segs=10)
            part_bms.append(bm_r2)

        me = _boolean_union_shells(scene, part_bms, name, track_id=track_id, temp_coll=temp_coll, stage_ctx=stage_ctx)
    finally:
        for bm_p in part_bms:
            bm_p.free()

    obj = bpy.data.objects.new(name, me)
    if callable(track_id):
        track_id(obj)
    obj.matrix_world = ginfo["matrix"]
    if link_to_scene:
        scene.collection.objects.link(obj)
    alloy = str(params.get("alloy", "GOLD_18K_YELLOW")).upper()
    if assign_material_now:
        me.materials.append(ensure_alloy_material(alloy))
    obj[JEWELRY_SETTING_PROP] = json.dumps({"kind": "PRONG_HEAD", "prong_count": n_prongs, "cut": cut, "alloy": alloy})

    seat_mod, new_cut = (
        _attach_gem_cutter_boolean(scene, obj, gem_obj, track_id=track_id, link_to_scene=link_to_scene)
        if (params.get("cut_gem_seats", False) and gem_obj is not None) else (None, None)
    )
    return obj, {
        "object": obj.name, "prong_count": n_prongs, "cut": cut, "alloy": alloy,
        "unioned_manifold": True, "seat_cut_modifier": seat_mod, "_new_cutter": new_cut,
        "vertices": len(me.vertices), "faces": len(me.polygons),
    }


def build_bezel_setting(scene, params, gem_obj=None, *, assign_material_now=True, track_id=None, link_to_scene=True):
    """Build a watertight contoured bezel setting with 2D curve-normal walls, cabochon support & open casting lip."""
    sc = scene_mm_scale(scene)
    ginfo = _gem_info_from_obj(gem_obj, sc)
    cut = ginfo["cut"]
    w_mm, l_mm, d_mm = ginfo["width_mm"], ginfo["length_mm"], ginfo["depth_mm"]
    wall_mm = max(0.65, float(params.get("bezel_wall_mm", 0.8)))
    taper_rad = math.radians(max(0.0, min(20.0, float(params.get("bezel_taper_deg", 8.0)))))
    open_cast = bool(params.get("open_for_setting", True))
    d_bu = d_mm * sc

    base_contour = cut_contour_2d(cut, w_mm, l_mm, n=32)
    n = len(base_contour)
    if cut == "CABOCHON":
        z_top, z_seat, z_bot = 0.42 * d_bu, 0.0, -max(0.85 * sc, 0.35 * d_bu)
        taper_mm = max(0.0, ((z_top - z_bot) / sc) * math.tan(taper_rad) * 0.4)
        lip_in = 0.06 if open_cast else -0.10
        profile_loops = [
            (offset_contour_2d(base_contour, max(wall_mm, wall_mm + lip_in)), z_top),
            (offset_contour_2d(base_contour, max(wall_mm, wall_mm - taper_mm)), z_bot),
            ([(p[0] * 0.72, p[1] * 0.72) for p in base_contour], z_bot),
            ([(p[0] * 0.72, p[1] * 0.72) for p in base_contour], z_seat),
            (offset_contour_2d(base_contour, 0.04), z_seat),
            (offset_contour_2d(base_contour, lip_in), z_top),
        ]
    else:
        z_top, z_girdle, z_seat, z_bot = 0.24 * d_bu, 0.0, -0.18 * d_bu, -0.78 * d_bu
        taper_mm = max(0.0, ((z_top - z_bot) / sc) * math.tan(taper_rad) * 0.35)
        lip_in = 0.06 if open_cast else -0.12
        profile_loops = [
            (offset_contour_2d(base_contour, max(wall_mm, wall_mm + lip_in)), z_top),
            (offset_contour_2d(base_contour, max(wall_mm, wall_mm - taper_mm)), z_bot),
            ([(p[0] * 0.62, p[1] * 0.62) for p in base_contour], z_bot),
            (offset_contour_2d(base_contour, -0.35), z_seat),
            (offset_contour_2d(base_contour, 0.04), z_girdle),
            (offset_contour_2d(base_contour, lip_in), z_top),
        ]

    bm = bmesh.new()
    try:
        rings = [[bm.verts.new((px * sc, py * sc, z)) for px, py in loop] for loop, z in profile_loops]
        m = len(rings)
        for ri in range(m):
            r0, r1 = rings[ri], rings[(ri + 1) % m]
            for k in range(n):
                nk = (k + 1) % n
                bm.faces.new([r0[k], r0[nk], r1[nk], r1[k]])
        bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
        for f in bm.faces:
            f.smooth = cut not in ("PRINCESS", "EMERALD", "ASSCHER", "BAGUETTE")
        name = str(params.get("setting_name") or f"Bezel_{cut.title().replace('_', '')}")
        me = bpy.data.meshes.new(f"{name}_Mesh")
        bm.to_mesh(me)
        me.update()
        if callable(track_id):
            track_id(me)
    finally:
        bm.free()

    obj = bpy.data.objects.new(name, me)
    if callable(track_id):
        track_id(obj)
    obj.matrix_world = ginfo["matrix"]
    if link_to_scene:
        scene.collection.objects.link(obj)
    alloy = str(params.get("alloy", "GOLD_18K_YELLOW")).upper()
    if assign_material_now:
        me.materials.append(ensure_alloy_material(alloy))
    obj[JEWELRY_SETTING_PROP] = json.dumps({
        "kind": "BEZEL_SETTING", "bezel_wall_mm": wall_mm, "cut": cut,
        "open_for_setting": open_cast, "alloy": alloy,
    })
    return obj, {
        "object": obj.name, "bezel_wall_mm": wall_mm, "cut": cut,
        "open_for_setting": open_cast, "alloy": alloy,
        "vertices": len(me.vertices), "faces": len(me.polygons),
    }


def build_pave_curve(scene, params, curve_obj=None, host_obj=None, gem_obj=None, *,
                     assign_material_now=True, track_id=None, link_to_scene=True):
    return _build_pave_curve_impl(
        scene, params, _gem_info_from_obj, _add_tapered_prong,
        curve_obj=curve_obj, host_obj=host_obj, gem_obj=gem_obj,
        assign_material_now=assign_material_now, track_id=track_id, link_to_scene=link_to_scene,
    )


def apply_setting_operation(scene, params, gem_obj=None, host_obj=None, curve_obj=None,
                            *, assign_material_now=True, track_id=None, undo_journal=None,
                            link_to_scene=True, temp_coll=None, stage_ctx=None):
    op = str(params.get("operation", "PRONG_HEAD")).upper()
    if op == "SETUP_MILLIMETER_SCENE":
        return [], setup_millimeter_scene(scene, undo_journal=undo_journal)
    if op == "PRONG_HEAD":
        obj, info = build_prong_head(scene, params, gem_obj=gem_obj, assign_material_now=assign_material_now,
                                     track_id=track_id, link_to_scene=link_to_scene, temp_coll=temp_coll, stage_ctx=stage_ctx)
        new_cut = info.pop("_new_cutter", None)
        return ([obj, new_cut] if new_cut is not None else [obj]), info
    if op == "BEZEL_SETTING":
        obj, info = build_bezel_setting(scene, params, gem_obj=gem_obj, assign_material_now=assign_material_now,
                                        track_id=track_id, link_to_scene=link_to_scene)
        return [obj], info
    if op == "PAVE_CURVE":
        gems, pr, cut, info = build_pave_curve(
            scene, params, curve_obj=curve_obj, host_obj=host_obj, gem_obj=gem_obj,
            assign_material_now=assign_material_now, track_id=track_id, link_to_scene=link_to_scene,
        )
        created = ([pr] if pr else []) + list(gems) + ([cut] if cut else [])
        return created, info
    if op == "RING_ENGRAVE":
        obj, info = build_ring_engraving(scene, params, host_obj=host_obj, assign_material_now=assign_material_now,
                                         track_id=track_id, link_to_scene=link_to_scene, temp_coll=temp_coll, stage_ctx=stage_ctx)
        return [obj], info
    if op == "SEAT_CUT":
        if host_obj is None or host_obj.type != "MESH" or gem_obj is None:
            raise RefusalError("SEAT_CUT requires a MESH host_object and a gem_object", code="VALIDATION")
        mod_name, new_cut = _attach_gem_cutter_boolean(scene, host_obj, gem_obj, track_id=track_id, link_to_scene=link_to_scene)
        return ([new_cut] if new_cut is not None else []), {"object": host_obj.name, "gem": gem_obj.name, "modifier": mod_name}
    raise RefusalError(f"Unsupported jewelry_setting_build operation: {op!r}", code="VALIDATION")
