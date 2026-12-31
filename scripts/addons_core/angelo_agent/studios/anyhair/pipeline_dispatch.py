# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Staged & live dispatch helpers connecting native AnyHair to mesh_to_hair_groom and Hair Card Studio."""

import json
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree
import numpy as np

from ...action_budget import _update_stage
from ...action_context import _readback
from ...groom_abc_export import export_groom_abc
from ...hair_card_build import build_guide_preview_obj, resolve_head_verts_tris, stage_new_obj, store_studio_meta
from ...hair_card_scalp_math import build_scalp_chart, pack_scalp_chart
from ...hair_card_studio_spec import HAIR_CARD_MODE_PROP
from ...refusal_codes import RefusalError
from .blender_cards_v2 import build_cards_v2_material, materialize_cards_v2_mesh
from .blender_extract import extract_curves_for_anyhair, extract_mesh_for_anyhair
from .blender_materialize import materialize_volumetric_groom
from .ctypes_abi import AnyHairError, load_anyhair_library
from .curves_fingerprint import MAX_HAIR_CURVES_BYTES, MAX_HAIR_CURVES_POINTS
from .curves_to_anime import convert_curves_to_anime_blades
from .export_xgen import export_groom_xgen
from .presets import HAIR_STYLE_SPECS, estimate_mesh_to_hair_counts, native_only_reason as _native_only_reason
from .solver import solve_hair_cards_v2, solve_volumetric_facial_groom, solve_volumetric_head_groom
from .xgen_io import xgen_bundle_paths

HC_CONVERSION_PROP = "angelo_hc_conversion_v2"


def should_use_native_volumetric(params):
    """Decide whether ``mesh_to_hair_groom`` routes to native C++20 volumetric solver vs legacy NumPy."""
    backend = str(params.get("solver_backend") or "AUTO").upper()
    native_req = _native_only_reason(params)
    cstyle = str(params.get("card_style") or "AUTO").upper()
    out_mode = str(params.get("output_mode") or "CURVES").upper()
    if cstyle in ("ANIME_BLADES", "REALISTIC_LAYERS") and out_mode != "HAIR_CARDS":
        raise RefusalError(f"mesh_to_hair_groom: card_style='{cstyle}' requires output_mode='HAIR_CARDS'", code="VALIDATION")
    if backend == "NUMPY_LEGACY":
        if native_req:
            raise RefusalError(f"mesh_to_hair_groom: {native_req} requires solver_backend='NATIVE_VOLUMETRIC' (not NUMPY_LEGACY)", code="VALIDATION")
        return False
    lib_ok = load_anyhair_library() is not None
    if backend == "NATIVE_VOLUMETRIC":
        if not lib_ok:
            raise RefusalError("mesh_to_hair_groom: solver_backend='NATIVE_VOLUMETRIC' requested but bf_intern_angelo_anyhair is unavailable", code="UNSUPPORTED")
        return True
    if native_req and not lib_ok:
        raise RefusalError(f"mesh_to_hair_groom: {native_req} requires bf_intern_angelo_anyhair which is unavailable on this host", code="UNSUPPORTED")
    return bool(native_req and lib_ok)


def materialize_volumetric_payload(scene, payload, *, allow_file_export=True, on_alloc=None):
    """Materialize a staged or live native AnyHair payload into Blender objects, materials & optional exports."""
    before_mats, before_ngs, before_imgs = set(bpy.data.materials), set(bpy.data.node_groups), set(bpy.data.images)
    name, kind, solved = payload["name"], payload.get("anyhair_kind", "GROOM"), payload["solved"]
    extra_objs = []

    if kind == "CARDS_V2":
        me = bpy.data.meshes.new(f"{name}_CardsV2Mesh")
        if on_alloc is not None:
            on_alloc("mesh", me)
        materialize_cards_v2_mesh(me, solved)
        obj = bpy.data.objects.new(name, me)
        if on_alloc is not None:
            on_alloc("object", obj)
        scene.collection.objects.link(obj)
        obj["angelo_mesh_to_hair_v1"] = True
        obj["angelo_anyhair_volumetric"] = True
        obj["angelo_output_mode"] = "HAIR_CARDS"
        obj["angelo_card_style"] = str(solved.get("card_style", "ANIME_BLADES"))
        if str(payload.get("hair_shader") or "ANISOTROPIC_CARD").upper() != "NONE":
            mat, _am = build_cards_v2_material(f"{name}_CardV2Mat", solved, on_alloc=on_alloc)
            me.materials.append(mat)
    else:
        scalp_obj = bpy.data.objects.get(payload.get("scalp_object_name") or "") if payload.get("scalp_object_name") else None
        obj, extra_objs = materialize_volumetric_groom(
            scene, solved, name=name,
            shader_mode=str(payload.get("hair_shader") or "PRINCIPLED_HAIR_HUANG"),
            style_preset=str(payload.get("hair_style_preset") or "DEFAULT"),
            base_color=tuple(float(c) for c in payload.get("base_color", [0.18, 0.11, 0.07])[:3]),
            scalp_object=scalp_obj,
            create_guides_object=bool(payload.get("create_guides_object", False)),
            under_scalp_root_cap=bool(payload.get("under_scalp_root_cap", False)),
            on_alloc=on_alloc,
        )
        if allow_file_export and obj.type == "CURVES":
            if payload.get("export_abc_path"):
                export_groom_abc(
                    obj, payload["export_abc_path"],
                    coord_preset=payload.get("export_abc_preset", "ALEMBIC_YUP_CM"),
                    ue5_scale=float(payload.get("ue5_scale", 1.0)),
                    ue5_offset_cm=tuple(payload.get("ue5_offset_cm", (0.0, 0.0, 0.0))),
                    export_groups=payload.get("export_groups"),
                    cubic_bezier=bool(payload.get("export_abc_cubic", False)),
                    verify=True,
                )
            if payload.get("export_xgen_path"):
                export_groom_xgen(
                    obj, payload["export_xgen_path"],
                    profile=payload.get("xgen_profile", "GUIDES"),
                    scale_mode=payload.get("xgen_scale_mode", "SCENE_METERS_TO_CM"),
                    custom_scale_cm=float(payload.get("xgen_scale_cm", 100.0)),
                )

    created_mats = [m for m in bpy.data.materials if m not in before_mats]
    created_ngs = [g for g in bpy.data.node_groups if g not in before_ngs]
    if on_alloc is not None:
        for im in bpy.data.images:
            if im not in before_imgs:
                on_alloc("image", im)
        for g in created_ngs:
            on_alloc("node_group", g)
    return obj, extra_objs, created_mats, created_ngs


def run_mesh_to_hair_volumetric(context, obj, operation, *, scalp_obj, col_obj, abc_path_canon, xgen_path_canon):
    """Execute native C++20 volumetric head hair, sculpted beard, or Cards v2 for ``mesh_to_hair_groom``."""
    p = operation["parameters"]
    scene = context.scene
    out_mode = str(p.get("output_mode") or "CURVES").upper()
    groom_mode = str(p.get("groom_mode") or "HEAD_HAIR").upper()
    if out_mode == "POLY_CURVE":
        raise RefusalError("mesh_to_hair_groom: NATIVE_VOLUMETRIC emits CURVES or HAIR_CARDS (use solver_backend='NUMPY_LEGACY' for POLY_CURVE)", code="VALIDATION")
    if groom_mode == "FACIAL_HAIR" and out_mode == "HAIR_CARDS":
        raise RefusalError("mesh_to_hair_groom: groom_mode='FACIAL_HAIR' emits CURVES (HAIR_CARDS is only supported for HEAD_HAIR)", code="VALIDATION")
    if groom_mode == "FACIAL_HAIR" and p.get("groom_preset"):
        raise RefusalError("mesh_to_hair_groom: groom_mode='FACIAL_HAIR' uses facial_preset (omit groom_preset)", code="VALIDATION")
    if out_mode == "HAIR_CARDS" and str(p.get("card_style") or "AUTO").upper() == "STANDARD":
        raise RefusalError("mesh_to_hair_groom: NATIVE_VOLUMETRIC HAIR_CARDS uses card_style='ANIME_BLADES' or 'REALISTIC_LAYERS' (use NUMPY_LEGACY for STANDARD ribbons)", code="VALIDATION")
    if bool(p.get("simulate_dynamics")):
        raise RefusalError("mesh_to_hair_groom: simulate_dynamics=True is legacy-only; run hair_dynamics_sim(BAKE_COSSERAT|BAKE_XPBD) on the volumetric groom", code="VALIDATION")
    if str(p.get("chroma_key_mode") or "AUTO").upper() == "FORCE" or bool(p.get("keep_isolated_mesh")) or bool(p.get("reconstruct_dermis")):
        raise RefusalError("mesh_to_hair_groom: chroma_key_mode='FORCE', keep_isolated_mesh, and reconstruct_dermis require solver_backend='NUMPY_LEGACY'", code="VALIDATION")
    est = estimate_mesh_to_hair_counts(p, native_available=True)
    if out_mode == "CURVES" and (est["total_points"] > MAX_HAIR_CURVES_POINTS or est["estimated_bytes"] > MAX_HAIR_CURVES_BYTES):
        raise RefusalError(
            f"mesh_to_hair_groom: requested groom exceeds exact-revision budget ({est['total_points']} pts / {est['estimated_bytes']} B > {MAX_HAIR_CURVES_POINTS} pts / {MAX_HAIR_CURVES_BYTES} B)",
            code="BUDGET_EXCEEDED",
        )
    dg = context.depsgraph() if hasattr(context, "depsgraph") else None
    ext = extract_mesh_for_anyhair(obj, extract_appearance=bool(p.get("sample_albedo", True)), depsgraph=dg)
    off = ext["origin_offset"]
    head_ext = extract_mesh_for_anyhair(col_obj, extract_appearance=False, origin_offset=off, depsgraph=dg) if col_obj is not None else None
    scalp_ext = extract_mesh_for_anyhair(scalp_obj, extract_appearance=False, uv_only=True, origin_offset=off, depsgraph=dg) if scalp_obj is not None else None

    warns = []
    use_scalp_obj = scalp_obj
    if scalp_ext is not None and scalp_ext.get("tri_uv") is None:
        warns.append("scalp_object_missing_uv_auto_scalp_used")
        if head_ext is None:
            head_ext = scalp_ext
        scalp_ext = None
        use_scalp_obj = None

    gname = p.get("groom_name") or "Angelo_MeshHair"
    base_rgb = tuple(float(c) for c in (p.get("base_color") or (0.18, 0.11, 0.07))[:3])
    front_axis = str(p.get("facing_axis") or "AUTO")
    style_preset = str(p.get("hair_style_preset") or "DEFAULT").upper()
    seed = int(p.get("seed", 19))

    try:
        if out_mode == "HAIR_CARDS":
            cstyle = str(p.get("card_style") or "AUTO").upper()
            eff_style = "REALISTIC_LAYERS" if cstyle == "REALISTIC_LAYERS" else "ANIME_BLADES"
            solved = solve_hair_cards_v2(
                ext["verts"], ext["tris"], tri_uv=ext["tri_uv"], normal_uv=ext["normal_uv"],
                colors_rgba=ext["colors_rgba"], color_domain=ext["color_domain"],
                materials=ext["materials"], tri_mat_slot=ext["tri_mat_slot"],
                head_verts=head_ext["verts"] if head_ext else None, head_tris=head_ext["tris"] if head_ext else None,
                scalp_verts=scalp_ext["verts"] if scalp_ext else None, scalp_tris=scalp_ext["tris"] if scalp_ext else None,
                scalp_tri_uv=scalp_ext["tri_uv"] if scalp_ext else None,
                card_style=eff_style,
                triangle_budget=int(p.get("card_triangle_budget", 16000)),
                atlas_resolution=int(p.get("card_atlas_resolution", 1024)),
                front_axis=front_axis, parting_mode=str(p.get("parting_mode") or "AUTO"),
                flow_precision=str(p.get("flow_precision") or "STANDARD"),
                seed=seed, fallback_color=base_rgb, origin_offset=off,
            )
            warns.extend(solved.get("warnings") or ())
            ah_kind = "CARDS_V2"
        elif groom_mode == "FACIAL_HAIR":
            raw_rad = float(p.get("strand_radius", 0.0018))
            w_scale = (raw_rad / 0.0018) if abs(raw_rad - 0.0018) > 1e-6 else 1.0
            solved = solve_volumetric_facial_groom(
                ext["verts"], ext["tris"], tri_uv=ext["tri_uv"], normal_uv=ext["normal_uv"],
                colors_rgba=ext["colors_rgba"], color_domain=ext["color_domain"],
                materials=ext["materials"], tri_mat_slot=ext["tri_mat_slot"],
                base_verts=scalp_ext["verts"] if scalp_ext else None, base_tris=scalp_ext["tris"] if scalp_ext else None,
                base_tri_uv=scalp_ext["tri_uv"] if scalp_ext else None,
                collider_verts=head_ext["verts"] if head_ext else None, collider_tris=head_ext["tris"] if head_ext else None,
                facial_preset=str(p.get("facial_preset") or "SHORT_BEARD"),
                topology_mode=str(p.get("facial_topology_mode") or "AUTO"),
                forward_axis=front_axis, width_scale=w_scale,
                strand_count=int(p["strand_count"]) if p.get("strand_count") is not None else 0,
                points_per_curve=int(p["segments_per_strand"]) if p.get("segments_per_strand") is not None else 0,
                seed=seed, origin_offset=off,
            )
            ah_kind = "GROOM"
        else:
            raw_rad = float(p.get("strand_radius", 0.0018))
            r_root_ov = r_tip_ov = None
            if abs(raw_rad - 0.0018) > 1e-6:
                sp = HAIR_STYLE_SPECS.get(style_preset, HAIR_STYLE_SPECS["DEFAULT"])
                mul = raw_rad / 0.0018
                r_root_ov, r_tip_ov = float(sp["root_radius_mm"]) * mul, float(sp["tip_radius_mm"]) * mul
            solved = solve_volumetric_head_groom(
                ext["verts"], ext["tris"], tri_uv=ext["tri_uv"], normal_uv=ext["normal_uv"],
                colors_rgba=ext["colors_rgba"], color_domain=ext["color_domain"],
                materials=ext["materials"], tri_mat_slot=ext["tri_mat_slot"],
                head_verts=head_ext["verts"] if head_ext else None, head_tris=head_ext["tris"] if head_ext else None,
                scalp_verts=scalp_ext["verts"] if scalp_ext else None, scalp_tris=scalp_ext["tris"] if scalp_ext else None,
                scalp_tri_uv=scalp_ext["tri_uv"] if scalp_ext else None,
                groom_preset=p.get("groom_preset"), hair_style_preset=style_preset,
                strand_count=int(p["strand_count"]) if p.get("strand_count") is not None else None,
                points_per_curve=int(p["segments_per_strand"]) if p.get("segments_per_strand") is not None else None,
                max_macro_locks=int(p["macro_lock_count"]) if p.get("macro_lock_count") is not None else 0,
                front_axis=front_axis, parting_mode=str(p.get("parting_mode") or "AUTO"),
                flow_precision=str(p.get("flow_precision") or "AUTO"),
                root_radius_mm=r_root_ov, tip_radius_mm=r_tip_ov,
                seed=seed, fallback_color=base_rgb, origin_offset=off,
            )
            if solved.get("frame", {}).get("front_axis_fallback_used"):
                warns.append("front_axis_auto_ambiguous_fallback_neg_y")
            ah_kind = "GROOM"
        if ah_kind == "GROOM" and int(solved["point_count"]) > MAX_HAIR_CURVES_POINTS:
            raise RefusalError(
                f"mesh_to_hair_groom: solved groom ({int(solved['point_count'])} pts) exceeds exact-revision cap ({MAX_HAIR_CURVES_POINTS})",
                code="BUDGET_EXCEEDED",
            )
    except (AnyHairError, ValueError) as exc:
        raise RefusalError(f"mesh_to_hair_groom: {exc}", code="VALIDATION") from exc

    payload = {
        "anyhair_volumetric": True, "anyhair_kind": ah_kind, "name": gname,
        "output_mode": out_mode, "solved": solved, "hair_style_preset": style_preset,
        "hair_shader": p.get("hair_shader", "PRINCIPLED_HAIR_HUANG"), "base_color": list(base_rgb),
        "scalp_object_ref": p.get("scalp_object") if use_scalp_obj is not None else None,
        "scalp_object_name": use_scalp_obj.name if use_scalp_obj is not None else "",
        "under_scalp_root_cap": bool(p.get("under_scalp_root_cap", False)),
        "create_guides_object": bool(xgen_path_canon),
        "export_abc_path": abc_path_canon, "export_abc_preset": str(p.get("export_abc_preset") or "ALEMBIC_YUP_CM"),
        "export_abc_cubic": bool(p.get("export_abc_cubic", False)), "export_groups": p.get("export_groups"),
        "ue5_scale": float(p.get("ue5_scale", 1.0)), "ue5_offset_cm": list(p.get("ue5_offset_cm", [0.0, 0.0, 0.0])),
        "export_xgen_path": xgen_path_canon, "xgen_profile": str(p.get("xgen_profile") or "GUIDES"),
        "xgen_scale_mode": str(p.get("xgen_scale_mode") or "SCENE_METERS_TO_CM"),
        "xgen_scale_cm": float(p.get("xgen_scale_cm", 100.0)),
        "hide_source_ref": operation.get("target") if p.get("hide_source_mesh") else None,
        "hide_source_name": obj.name if p.get("hide_source_mesh") else None,
    }
    created_scalp = created_cap = None
    if hasattr(context, "track_id") and hasattr(context, "extras"):
        context.extras.setdefault("v300_mesh_hair_builds", []).append(payload)
    else:
        alloc = {"object": [], "data": [], "material": [], "image": [], "node_group": []}
        def _on_live(k, b, al=alloc):
            kk = "data" if k in ("mesh", "curves", "curve") else k
            if b is not None and kk in al and b not in al[kk]: al[kk].append(b)
        try:
            _o, ex_o, _m, _g = materialize_volumetric_payload(scene, payload, allow_file_export=True, on_alloc=_on_live)
        except Exception:
            for o in reversed(alloc["object"]):
                if o is not None and o.name in bpy.data.objects: bpy.data.objects.remove(o, do_unlink=True)
            for k, col in (("data", bpy.data.meshes), ("data", bpy.data.hair_curves), ("material", bpy.data.materials), ("image", bpy.data.images), ("node_group", bpy.data.node_groups)):
                for b in reversed(alloc[k]):
                    try:
                        if b is not None and b.name in col and b.users == 0: col.remove(b)
                    except ReferenceError: pass
            raise
        created_scalp = next((x.name for x in ex_o if x.get("angelo_anyhair_scalp")), None)
        created_cap = next((x.name for x in ex_o if x.get("angelo_anyhair_root_cap")), None)
        if p.get("hide_source_mesh"):
            obj.hide_viewport = True

    _update_stage(context)
    st = solved["stats"]
    xg_files = list(xgen_bundle_paths(xgen_path_canon, include_scalp=True, include_script=True)) if xgen_path_canon else []
    rb = {
        "groom_name": gname, "solver_backend": "NATIVE_VOLUMETRIC", "groom_mode": groom_mode,
        "output_mode": out_mode, "ue5_attributes": out_mode == "CURVES",
        "export_abc_path": abc_path_canon, "export_abc_cubic": bool(p.get("export_abc_cubic", False)),
        "export_xgen_path": xgen_path_canon, "export_xgen_files": [f for f in xg_files if f],
        "scalp_object": None if ah_kind == "CARDS_V2" else (created_scalp or (use_scalp_obj.name if use_scalp_obj is not None else f"{gname}_Scalp")),
        "root_cap_object": None if ah_kind == "CARDS_V2" else (created_cap or (f"{gname}_RootCap" if (p.get("under_scalp_root_cap") and use_scalp_obj) else (f"{gname}_Scalp" if p.get("under_scalp_root_cap") else None))),
        "warnings": warns,
    }
    if ah_kind == "CARDS_V2":
        rb.update({
            "card_style": solved["card_style"], "material_mode": solved["material_mode"],
            "card_count": int(st["card_count"]), "triangle_count": int(st["triangle_count"]),
            "closed_tubes": int(st["closed_tube_count"]), "motion_rig": solved.get("motion_rig"),
            "atlas_width": int(st.get("atlas_width", 1024)), "atlas_height": int(st.get("atlas_height", 1024)),
            "front_axis_fallback_used": bool(solved.get("front_axis_fallback_used")),
        })
    else:
        rb.update({
            "effective": solved.get("effective", {}),
            "guide_strands": int(solved["guide_curve_count"]), "effective_strands": int(solved["curve_count"]),
            "total_points": int(solved["point_count"]), "macro_locks": int(solved["macro_lock_count"]),
            "front_axis_fallback_used": bool(solved.get("frame", {}).get("front_axis_fallback_used")),
            "surface_support_p50_mm": round(float(st["surface_support_p50_mm"]), 3),
            "surface_support_p90_mm": round(float(st["surface_support_p90_mm"]), 3),
            "elapsed_ms": round(float(st["elapsed_ms"]), 1),
        })
    return _readback(obj, operation, mesh_to_hair=rb)


def _measure_head_penetration(verts_w, head_obj, hu, depsgraph=None):
    """Measure real head-mesh interior penetration counts/depth via BVHTree (returns unverified when no head)."""
    if head_obj is None or head_obj.type != "MESH" or head_obj.data is None or len(verts_w) == 0:
        return {"measured": False, "status": "UNVERIFIED", "verts": None, "max_depth_hu": None, "worst_zone": "unverified"}
    dg = depsgraph if depsgraph is not None else bpy.context.evaluated_depsgraph_get()
    mw = head_obj.evaluated_get(dg).matrix_world
    if abs(float(mw.determinant())) < 1e-12:
        return {"measured": False, "status": "UNVERIFIED", "verts": None, "max_depth_hu": None, "worst_zone": "unverified"}
    inv_mw = mw.inverted()
    bvh = BVHTree.FromObject(head_obj, dg, deform=True, cage=False)
    step = max(1, len(verts_w) // 2000)
    sampled = verts_w[::step]
    n_samp = int(len(sampled))
    pen_cnt, max_d = 0, 0.0
    for pt in sampled:
        p_l = inv_mw @ Vector((float(pt[0]), float(pt[1]), float(pt[2])))
        loc, nrm, _idx, dist = bvh.find_nearest(p_l)
        if loc is not None and nrm is not None and (p_l - loc).dot(nrm) < -1e-4:
            pen_cnt += 1
            d_w = float((mw @ p_l - mw @ loc).length)
            if d_w > max_d:
                max_d = d_w
    est_verts = pen_cnt if step == 1 else min(int(len(verts_w)), int(round(pen_cnt * (len(verts_w) / float(max(1, n_samp))))))
    return {
        "measured": True, "status": "MEASURED" if step == 1 else "SAMPLED_ESTIMATE",
        "sampled_verts": n_samp, "sampled_hits": int(pen_cnt), "total_verts": int(len(verts_w)),
        "verts": int(est_verts), "max_depth_hu": round(max_d / max(float(hu), 1e-4), 4),
        "worst_zone": "head_surface" if pen_cnt > 0 else "none",
    }


def _solve_cards_v2_payload(src_obj, head_obj, src_mode, card_style, *, tri_budget, atlas_res, facing_axis, seed, depsgraph):
    if src_mode == "FROM_CURVES":
        if card_style != "ANIME_BLADES":
            raise RefusalError(
                f"create_hair_cards: card_style='{card_style}' is unsupported with FROM_CURVES (use 'ANIME_BLADES' or 'STANDARD')",
                code="VALIDATION",
            )
        strands, cols, locks = extract_curves_for_anyhair(src_obj, depsgraph=depsgraph)
        if not strands:
            raise RefusalError(f"create_hair_cards: '{src_obj.name}' has no curves for ANIME_BLADES conversion", code="VALIDATION")
        c_ctr = None
        if head_obj is not None and head_obj.type == "MESH":
            hv, ht, _ = resolve_head_verts_tris(head_obj)
            c_ctr = build_scalp_chart(hv, ht, facing_axis=facing_axis)["origin"]
        solved = convert_curves_to_anime_blades(
            strands, strand_colors=cols, lock_ids=locks, cranial_center=c_ctr,
            triangle_budget=tri_budget, seed=seed, atlas_resolution=atlas_res, facing_axis=facing_axis,
        )
        return solved, (solved.get("blade_centerlines") or [])

    if src_obj.type != "MESH":
        raise RefusalError(f"create_hair_cards: card_style='{card_style}' with FROM_MESH requires a MESH source_object", code="VALIDATION")
    ext = extract_mesh_for_anyhair(src_obj, extract_appearance=True, depsgraph=depsgraph)
    off = ext["origin_offset"]
    h_ext = extract_mesh_for_anyhair(head_obj, extract_appearance=False, origin_offset=off, depsgraph=depsgraph) if head_obj is not None else None
    solved = solve_hair_cards_v2(
        ext["verts"], ext["tris"], tri_uv=ext["tri_uv"], normal_uv=ext["normal_uv"],
        colors_rgba=ext["colors_rgba"], color_domain=ext["color_domain"],
        materials=ext["materials"], tri_mat_slot=ext["tri_mat_slot"],
        head_verts=h_ext["verts"] if h_ext else None, head_tris=h_ext["tris"] if h_ext else None,
        card_style=card_style, triangle_budget=tri_budget, atlas_resolution=atlas_res,
        front_axis=facing_axis, seed=seed, origin_offset=off,
    )
    guide_lines = []
    vs = solved["vertices"]
    for rec in solved["card_ranges"][:120]:
        v0, vc = int(rec["first_vertex"]), int(rec["vertex_count"])
        if vc >= 8:
            pts_c = vs[v0:v0 + vc:max(1, vc // 8)]
            if len(pts_c) >= 2:
                guide_lines.append(pts_c.astype(np.float64))
    return solved, guide_lines


def run_hair_card_studio_v2(context, head_obj, src_obj, src_mode, card_style, operation,
                            *, staged, stage, hide_source, hide_targets, raw_src):
    """Execute Hair Card Studio native Cards v2 (FROM_MESH) or Curves-to-Anime-Blades (FROM_CURVES)."""
    p = operation["parameters"]
    scene = context.scene
    if src_obj is None:
        raise RefusalError(f"create_hair_cards: card_style='{card_style}' requires source_object", code="VALIDATION")
    dg = context.depsgraph() if hasattr(context, "depsgraph") else None
    facing_axis = str(p.get("facing_axis") or "AUTO")
    tri_budget = int(p.get("tri_budget", 16000))
    atlas_res = int(p.get("atlas_resolution", 1024))
    seed = int(p.get("seed", 19))
    shader_prof = str(p.get("shader_profile") or "PORTABLE").upper()
    hv, ht, head_name = resolve_head_verts_tris(head_obj)
    chart = build_scalp_chart(hv, ht, facing_axis=facing_axis)

    try:
        solved, guide_lines = _solve_cards_v2_payload(
            src_obj, head_obj, src_mode, card_style,
            tri_budget=tri_budget, atlas_res=atlas_res, facing_axis=facing_axis, seed=seed, depsgraph=dg,
        )
    except (AnyHairError, ValueError) as exc:
        raise RefusalError(f"create_hair_cards: {exc}", code="VALIDATION") from exc

    gname = str(p.get("name") or "Angelo_HairCards")
    live_alloc = [] if stage is None else None
    def _live_rec(k, b):
        if live_alloc is not None and b is not None: live_alloc.append((k, b))
    try:
        me = bpy.data.meshes.new(f"{gname}_Mesh")
        _live_rec("mesh", me)
        if stage is not None: stage.track_id(me)
        cstats = materialize_cards_v2_mesh(me, solved)
        keep_imgs = context.extras.setdefault("v330_keep_images", []) if staged else None
        tex_mat, atlas_meta = build_cards_v2_material(f"{gname}_Mat", solved, shader_profile=shader_prof, stage=stage, keep_images=keep_imgs, on_alloc=_live_rec if stage is None else None)
        me.materials.append(tex_mat)
        hair_obj = bpy.data.objects.new(gname, me)
        _live_rec("object", hair_obj)
        if stage is not None: stage.track_id(hair_obj)
        hair_obj["angelo_hc_textured_mat"], hair_obj[HAIR_CARD_MODE_PROP] = tex_mat.name, "TEXTURED"
        hair_obj["angelo_hc_scalp_cache"], hair_obj["angelo_card_style"] = pack_scalp_chart(chart), str(solved["card_style"])
        conv_meta = {
            "version": 2, "backend": "CURVES_TO_ANIME" if src_mode == "FROM_CURVES" else "ANYHAIR_CARDS_V2",
            "source_mode": src_mode, "source_object": src_obj.name, "head_object": head_obj.name if head_obj else "",
            "card_style": solved["card_style"], "tri_budget": tri_budget, "atlas_resolution": atlas_res,
            "facing_axis": facing_axis, "seed": seed, "shader_profile": shader_prof,
        }
        hair_obj[HC_CONVERSION_PROP] = json.dumps(conv_meta, separators=(",", ":"))
        alias_raw = str(p["alias"]).lstrip("$") if p.get("alias") else None
        if stage is not None and hasattr(stage, "add_object"): stage_new_obj(stage, hair_obj, gname, alias_raw)
        else:
            scene.collection.objects.link(hair_obj)
            if alias_raw and hasattr(context, "aliases"): context.aliases["$" + alias_raw] = hair_obj
        if guide_lines:
            build_guide_preview_obj(
                scene, hair_obj, [{"kind": "cards", "id": "cards_v2", "color_hex": "#F7D982", "strands": guide_lines}],
                stage=stage, hu=chart["hu"], on_alloc=_live_rec if stage is None else None,
            )
        st = solved["stats"]
        pen = _measure_head_penetration(solved["vertices"], head_obj, chart["hu"], depsgraph=dg)
        eff_aw, eff_ah = int(st.get("atlas_width", atlas_res)), int(st.get("atlas_height", atlas_res))
        audit = {
            "rev": 1, "tris": int(cstats["tris"]), "budget": int(st.get("triangle_budget", tri_budget)),
            "requested_budget": int(tri_budget), "cards": int(cstats["cards"]),
            "card_style": solved["card_style"], "material_mode": solved["material_mode"],
            "closed_tubes": int(cstats["closed_tubes"]), "conversion_backend": conv_meta["backend"],
            "coverage": {"measured": False, "status": "UNVERIFIED", "cards": None, "with_cap": None, "bald_pct": None, "worst_zone": "unverified"},
            "penetration": pen, "solid_legend": cstats["solid_legend"], "warnings": list(solved.get("warnings") or ()),
            "export_preflight": {
                "glb_ready": bool(cstats["tris"] > 0 and len(me.materials) > 0 and len(me.uv_layers) > 0 and np.all(np.isfinite(solved["vertices"]))),
                "alpha_mode": atlas_meta["alpha_mode"], "alpha_cutoff": atlas_meta["alpha_cutoff"], "double_sided": True,
                "has_custom_normals": True, "has_vertex_ao": bool(solved.get("has_baked_ao")),
                "atlas_resolution": eff_aw, "atlas_height": eff_ah, "shader_profile": shader_prof,
            },
            "hints": [],
        }
        conv_recipe = {
            "version": 1, "preset": f"CONVERTED_{solved['card_style']}", "seed": seed, "tri_budget": tri_budget,
            "atlas_resolution": eff_aw, "shader_profile": shader_prof, "layers": [], "conversion": conv_meta,
        }
        store_studio_meta(
            hair_obj, recipe=conv_recipe, revision=1, head_name=head_name if head_obj else "", chart=chart, audit=audit,
            atlas_meta=atlas_meta, source_mode=src_mode, facing_axis=facing_axis, source_object=src_obj.name,
        )
    except Exception:
        if live_alloc:
            for k, b in reversed(live_alloc):
                try:
                    if k == "object" and b.name in bpy.data.objects: bpy.data.objects.remove(b, do_unlink=True)
                except ReferenceError: pass
            for k_tgt, col in (("mesh", bpy.data.meshes), ("curve", bpy.data.curves), ("material", bpy.data.materials), ("image", bpy.data.images), ("node_group", bpy.data.node_groups)):
                for k, b in reversed(live_alloc):
                    try:
                        if k == k_tgt and b.name in col and b.users == 0: col.remove(b)
                    except ReferenceError: pass
        raise
    _update_stage(context)
    result = _readback(hair_obj, operation, hair_cards={
        "object": hair_obj.name, "revision": 1, "card_style": solved["card_style"],
        "material_mode": solved["material_mode"], "source_mode": src_mode,
        "conversion_backend": conv_meta["backend"], "warnings": audit["warnings"],
        "motion_rig": solved.get("motion_rig"), "audit": audit, "solid_legend": cstats["solid_legend"],
    })
    if hide_source and staged:
        context.extras.setdefault("v330_hair_card_commits", []).append({"kind": "hide_source", "target": raw_src})
    elif hide_targets:
        for ob in hide_targets:
            ob.hide_viewport = ob.hide_render = True
    return result
