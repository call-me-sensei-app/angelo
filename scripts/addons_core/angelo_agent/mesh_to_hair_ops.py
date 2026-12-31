# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender 5.3 Mesh-to-Hair Groom staged kernel, Hair Curves/Cards materializer & shaders.

Converts any sculpted or AI-generated (e.g. Tripo green-mannequin GLB) hairstyle mesh into:
- Native Blender 5.3 ``CURVES`` (``bpy.data.hair_curves``) with Catmull-Rom GPU Geometry
  Nodes child strands, outward scalp-safe offset, custom ``macro_lock_id``/``growth_zone_id``/
  ``strand_color`` attributes, and ``Principled Hair BSDF`` (Huang or Chiang);
- Real-time ``HAIR_CARDS`` (UV-mapped, root-to-tip tapered quad ribbons with feathered
  anisotropic strand-alpha shading ready for glTF/Three.js/Unity/Unreal/Godot); or
- Lightweight ``POLY_CURVE`` guides compatible with interactive brush editing.
"""

import math
import os

import bpy
import numpy as np

from .action_budget import _update_stage
from .action_context import _mesh, _readback
from .gpu_sim_ext_bridge import run_xpbd_strands_native
from .groom_rig_live import attach_child_strands_geonodes
from .mesh_to_hair_math import (
    build_hair_cards_geometry,
    resolve_bust_collisions,
    solve_mesh_to_hair_v2,
    srgb_to_linear,
)
from .mesh_to_hair_v2_ops import (
    apply_v2_materialization,
    extract_world_triangles_and_colors as _extract_world_triangles_and_colors,
)
from .multiphysics_ops import _step_strand_xpbd
from .refusal_codes import RefusalError
from .v300_path_guard import require_write_path
from .mesh_to_hair_materials import (  # noqa: F401
    _build_hair_cards_material,
    _build_hair_curves_material,
    _material_image_and_base_color,
    attach_hair_curves_children_geonodes,
)

TRIPO_MANNEQUIN_PROMPT_TEMPLATE = (
    "{style} hairstyle worn on a smooth, featureless bright chroma-key lime-green (#38EB38) "
    "mannequin head and shoulder bust, clean studio lighting, no facial features, sharp separation "
    "between hair strands and solid green mannequin"
)


def tripo_hairstyle_prompt(style_description):
    """Build a ready-to-use Tripo/Meshy prompt for generating a chroma-keyed mannequin hairstyle."""
    style = str(style_description or "long layered wavy brown").strip()
    return TRIPO_MANNEQUIN_PROMPT_TEMPLATE.format(style=style)


def _resolve_obj(context, scene, ref):
    if not ref:
        return None
    objs = getattr(context, "objects", {})
    aliases = getattr(context, "aliases", {})
    return objs.get(ref) or aliases.get(ref) or scene.objects.get(ref) or bpy.data.objects.get(ref)


def _materialize_submesh(scene, name, verts, tris):
    """Create a clean Blender MESH object from NumPy ``(verts, tris)``."""
    me = bpy.data.meshes.new(f"{name}_Mesh")
    me.from_pydata(verts.tolist(), [], tris.tolist())
    me.update()
    obj = bpy.data.objects.new(name, me)
    scene.collection.objects.link(obj)
    return obj


def materialize_mesh_to_hair(scene, payload, *, allow_file_export=True, on_alloc=None):
    """Materialize a solved Mesh-to-Hair payload into live Blender objects, materials & modifiers.

    Returns ``(primary_obj, extra_objects, created_materials, created_node_groups)``.
    Calls ``on_alloc(kind, block)`` immediately as datablocks are allocated so rollback journals stay
    complete even if a mid-build exception occurs.
    """
    if payload.get("anyhair_volumetric"):
        from .studios.anyhair.pipeline_dispatch import materialize_volumetric_payload
        return materialize_volumetric_payload(scene, payload, allow_file_export=allow_file_export, on_alloc=on_alloc)
    name = payload["name"]
    output_mode = payload["output_mode"]
    strands = np.asarray(payload["strands"], dtype=np.float64)
    lock_ids = np.asarray(payload["macro_lock_ids"], dtype=np.int32)
    zone_ids = np.asarray(payload["zone_ids"], dtype=np.int32)
    strand_colors = np.asarray(payload["strand_colors"], dtype=np.float64)
    strand_radius = float(payload["strand_radius"])
    child_mult = int(payload["child_multiplier"])
    head_width = float(payload["head_width"])
    cranial_center = np.asarray(payload["cranial_center"], dtype=np.float64)
    card_width = float(payload["card_width"])
    shader_mode = str(payload["hair_shader"])
    base_color = tuple(float(c) for c in payload["base_color"][:3])
    seed = int(payload["seed"])

    before_mats = set(bpy.data.materials)
    before_ngs = set(bpy.data.node_groups)
    extra_objs = []

    if output_mode == "CURVES":
        n_s, n_p, _ = strands.shape
        cd = bpy.data.hair_curves.new(f"{name}_Curves")
        cd.add_curves([int(n_p)] * int(n_s))
        pos_f32 = strands.reshape(-1, 3).astype(np.float32)
        cd.attributes["position"].data.foreach_set("vector", pos_f32.ravel())

        t_prof = np.linspace(0.0, 1.0, n_p, dtype=np.float32)
        rad_1d = np.maximum(strand_radius * (1.0 - 0.86 * (t_prof ** 1.25)), strand_radius * 0.12)
        radii = np.tile(rad_1d, n_s).astype(np.float32)
        rad_attr = cd.attributes.get("radius") or cd.attributes.new("radius", "FLOAT", "POINT")
        rad_attr.data.foreach_set("value", radii)

        lid_attr = cd.attributes.new("macro_lock_id", "INT", "CURVE")
        lid_attr.data.foreach_set("value", lock_ids.astype(np.int32))
        zid_attr = cd.attributes.new("growth_zone_id", "INT", "CURVE")
        zid_attr.data.foreach_set("value", zone_ids.astype(np.int32))

        rgba = np.ones((n_s, 4), dtype=np.float32)
        rgba[:, :3] = np.clip(strand_colors, 0.0, 1.0).astype(np.float32)
        col_attr = cd.attributes.new("strand_color", "FLOAT_COLOR", "CURVE")
        col_attr.data.foreach_set("color", rgba.ravel())

        obj = bpy.data.objects.new(name, cd)
        if on_alloc is not None:
            on_alloc("object", obj)
        scene.collection.objects.link(obj)
        obj["angelo_mesh_to_hair_v1"] = True
        obj["angelo_macro_locks"] = int(payload["unique_locks"])
        obj["angelo_scalp_source"] = str(payload["scalp_source"])

        if shader_mode != "NONE":
            mat = _build_hair_curves_material(f"{name}_HairMat", shader_mode, base_color, use_strand_color=True)
            if on_alloc is not None:
                on_alloc("material", mat)
            obj.data.materials.append(mat)
        # Area-adaptive scalp-coverage root spread: scales with inter-guide Voronoi cell radius so
        # scalp coverage stays seamless at any strand count or hairstyle length!
        gz_area = float(payload.get("growth_zone_area", 0.0))
        if gz_area > 1e-6 and n_s > 0:
            cell_r = 0.78 * math.sqrt(gz_area / float(n_s))
            spread = max(0.0040, min(0.016, max(cell_r, head_width * 0.025)))
        else:
            spread = max(0.0040, min(0.014, head_width * 0.030))
        attach_hair_curves_children_geonodes(
            obj, child_multiplier=child_mult, spread_radius=spread,
            strand_radius=strand_radius, cranial_center=cranial_center, seed=seed,
        )

    elif output_mode == "HAIR_CARDS":
        from .hair_card_geom_math import upgrade_strands_to_hair_cards
        from .hair_card_shader import build_upgraded_mesh_to_hair_card_material

        c_verts, c_faces, c_uvs, c_lnrms, c_lcols, c_rawcols = upgrade_strands_to_hair_cards(
            strands, lock_ids, cranial_center, card_width=card_width,
            strand_colors=strand_colors, atlas_res=1024, max_cards=min(len(strands), 900), profile="FLAT",
            base_color=base_color, return_raw_colors=True,
        )
        me = bpy.data.meshes.new(f"{name}_CardsMesh")
        me.from_pydata(c_verts.tolist(), [], c_faces)
        me.update()
        uv_layer = me.uv_layers.new(name="UVMap")
        if len(c_uvs) == len(uv_layer.data):
            uv_layer.data.foreach_set("uv", c_uvs.astype(np.float32).ravel())
        col_attr = me.color_attributes.new(name="Color", type="BYTE_COLOR", domain="CORNER")
        if len(c_lcols) == len(col_attr.data):
            col_attr.data.foreach_set("color", c_lcols.astype(np.float32).ravel())
        sc_attr = me.color_attributes.new(name="strand_color", type="FLOAT_COLOR", domain="CORNER")
        if len(c_rawcols) == len(sc_attr.data):
            sc_attr.data.foreach_set("color", c_rawcols.astype(np.float32).ravel())
        col_ref = me.color_attributes.get("Color")
        if col_ref is not None:
            me.color_attributes.active_color = col_ref
        for p in me.polygons:
            p.use_smooth = True
        if len(c_lnrms) == len(me.loops):
            me.normals_split_custom_set(c_lnrms.tolist())

        obj = bpy.data.objects.new(name, me)
        if on_alloc is not None:
            on_alloc("object", obj)
        scene.collection.objects.link(obj)
        obj["angelo_mesh_to_hair_v1"] = True
        obj["angelo_output_mode"] = "HAIR_CARDS"
        if shader_mode != "NONE":
            mat = build_upgraded_mesh_to_hair_card_material(
                f"{name}_CardMat", base_color, resolution=1024, seed=seed, on_alloc=on_alloc,
            )
            obj.data.materials.append(mat)

    else:  # POLY_CURVE
        cu = bpy.data.curves.new(f"{name}_Curve", "CURVE")
        cu.dimensions = "3D"
        cu.bevel_depth = float(strand_radius)
        cu.bevel_resolution = 1
        for pts in strands:
            if len(pts) < 2:
                continue
            sp = cu.splines.new("POLY")
            sp.points.add(len(pts) - 1)
            n = len(pts)
            for i, co in enumerate(pts):
                sp.points[i].co = (float(co[0]), float(co[1]), float(co[2]), 1.0)
                sp.points[i].radius = max(0.12, 1.0 - 0.86 * (i / float(max(1, n - 1))))
        obj = bpy.data.objects.new(name, cu)
        if on_alloc is not None:
            on_alloc("object", obj)
        scene.collection.objects.link(obj)
        obj["angelo_mesh_to_hair_v1"] = True
        if shader_mode != "NONE":
            mat = _build_hair_curves_material(f"{name}_HairMat", shader_mode, base_color, use_strand_color=False)
            if on_alloc is not None:
                on_alloc("material", mat)
            obj.data.materials.append(mat)
        if child_mult > 1:
            spread = max(0.0025, min(0.011, head_width * 0.019))
            attach_child_strands_geonodes(obj, child_multiplier=child_mult, spread_radius=spread, seed=seed)

    if payload.get("keep_isolated_mesh"):
        hv = np.asarray(payload["hair_verts"], dtype=np.float64)
        ht = np.asarray(payload["hair_tris"], dtype=np.int32)
        if len(ht) > 0:
            iso_h = _materialize_submesh(scene, f"{name}_IsolatedHair", hv, ht)
            if on_alloc is not None:
                on_alloc("object", iso_h)
            extra_objs.append(iso_h)
        mv = np.asarray(payload["mannequin_verts"], dtype=np.float64)
        mt = np.asarray(payload["mannequin_tris"], dtype=np.int32)
        if len(mt) > 0:
            iso_m = _materialize_submesh(scene, f"{name}_KeyedMannequin", mv, mt)
            if on_alloc is not None:
                on_alloc("object", iso_m)
            extra_objs.append(iso_m)

    apply_v2_materialization(scene, obj, payload, extra_objs, allow_file_export=allow_file_export, on_alloc=on_alloc)
    created_mats = [m for m in bpy.data.materials if m not in before_mats]
    created_ngs = [g for g in bpy.data.node_groups if g not in before_ngs]
    if on_alloc is not None:
        for g in created_ngs:
            on_alloc("node_group", g)
    return obj, extra_objs, created_mats, created_ngs


def apply_mesh_to_hair_groom(context, obj, operation):
    """Staged / live kernel for ``mesh_to_hair_groom``: converts a hair mesh into 3D strands/cards."""
    _mesh(context, obj, readonly=True)
    p = operation["parameters"]
    scene = context.scene

    abc_path_canon = None
    if p.get("export_abc_path") is not None and str(p["export_abc_path"]).strip():
        if str(p.get("output_mode") or "CURVES").upper() != "CURVES":
            raise RefusalError("mesh_to_hair_groom: export_abc_path requires output_mode='CURVES'", code="VALIDATION")
        abc_path_canon = str(require_write_path(p["export_abc_path"], forbid_symlinks=True))
        if not abc_path_canon.lower().endswith(".abc"):
            raise RefusalError("mesh_to_hair_groom: export_abc_path must end with '.abc'", code="VALIDATION")
    xgen_path_canon = None
    if p.get("export_xgen_path") is not None and str(p["export_xgen_path"]).strip():
        if str(p.get("output_mode") or "CURVES").upper() != "CURVES":
            raise RefusalError("mesh_to_hair_groom: export_xgen_path requires output_mode='CURVES'", code="VALIDATION")
        from .studios.anyhair.xgen_io import xgen_bundle_paths
        xgen_path_canon, _sc_p, _py_p = xgen_bundle_paths(
            p["export_xgen_path"], include_scalp=True, include_script=True, enforce_path_guard=True,
        )
        if not xgen_path_canon.lower().endswith(".abc"):
            raise RefusalError("mesh_to_hair_groom: export_xgen_path must end with '.abc'", code="VALIDATION")
    if abc_path_canon and xgen_path_canon and os.path.normcase(abc_path_canon) == os.path.normcase(xgen_path_canon):
        raise RefusalError("mesh_to_hair_groom: export_abc_path and export_xgen_path must be distinct files", code="VALIDATION")

    scalp_obj = _resolve_obj(context, scene, p.get("scalp_object"))
    col_obj = _resolve_obj(context, scene, p.get("collision_object"))
    if scalp_obj is not None and scalp_obj.type != "MESH":
        raise RefusalError(f"mesh_to_hair_groom: scalp_object {scalp_obj.name!r} must be a MESH", code="VALIDATION")
    if col_obj is not None and col_obj.type != "MESH":
        raise RefusalError(f"mesh_to_hair_groom: collision_object {col_obj.name!r} must be a MESH", code="VALIDATION")

    from .studios.anyhair.pipeline_dispatch import run_mesh_to_hair_volumetric, should_use_native_volumetric
    if should_use_native_volumetric(p):
        return run_mesh_to_hair_volumetric(
            context, obj, operation, scalp_obj=scalp_obj, col_obj=col_obj,
            abc_path_canon=abc_path_canon, xgen_path_canon=xgen_path_canon,
        )

    use_despill_v2 = bool(p.get("despill_v2", True))
    src_verts, src_tris, src_rgb, src_is_srgb, src_lookahead = _extract_world_triangles_and_colors(
        obj,
        sample_colors=(p["chroma_key_mode"] != "OFF" or bool(p["sample_albedo"])),
        use_uv_lookahead=use_despill_v2,
        key_rgb=p["chroma_key_color"],
        return_lookahead=True,
    )
    scalp_v, scalp_t = (_extract_world_triangles_and_colors(scalp_obj, sample_colors=False)[:2] if scalp_obj is not None else (None, None))
    col_v, col_t = (_extract_world_triangles_and_colors(col_obj, sample_colors=False)[:2] if col_obj is not None else (None, None))

    try:
        res = solve_mesh_to_hair_v2(
            src_verts, src_tris, source_tri_rgb=src_rgb,
            source_colors_srgb=src_is_srgb,
            source_tri_rgb_lookahead=src_lookahead,
            scalp_verts=scalp_v, scalp_tris=scalp_t,
            collision_verts=col_v, collision_tris=col_t,
            chroma_key_mode=p["chroma_key_mode"],
            chroma_key_color=p["chroma_key_color"],
            chroma_key_threshold=float(p["chroma_key_threshold"]),
            strand_count=int(p["strand_count"] if p.get("strand_count") is not None else 384),
            segments_per_strand=int(p["segments_per_strand"] if p.get("segments_per_strand") is not None else 12),
            macro_lock_count=int(p["macro_lock_count"] if p.get("macro_lock_count") is not None else 28),
            clump_strength=float(p["clump_strength"]),
            curl_amplitude=float(p["curl_amplitude"]),
            curl_frequency=float(p["curl_frequency"]),
            frizz_strength=float(p["frizz_strength"]),
            strand_radius=float(p["strand_radius"]),
            collision_margin=float(p["collision_margin"]),
            sample_albedo=bool(p["sample_albedo"]),
            despill_strength=float(p["despill_strength"]),
            base_color=p["base_color"],
            seed=int(p["seed"]),
            enable_facial_hair=bool(p.get("enable_facial_hair", False)),
            enabled_regions=p.get("enabled_regions"),
            facing_axis=str(p.get("facing_axis") or "AUTO"),
            reconstruct_dermis=bool(p.get("reconstruct_dermis", False)),
            despill_v2=use_despill_v2,
        )
    except ValueError as exc:
        raise RefusalError(f"mesh_to_hair_groom: {exc}", code="VALIDATION") from exc

    strand_colors = res["strand_colors"]
    if bool(p["sample_albedo"]) and src_is_srgb and not res.get("colors_already_linear"):
        strand_colors = srgb_to_linear(strand_colors)
    res["strand_colors"] = strand_colors

    strands = res["strands"]
    sim_backend = "none"
    if p.get("simulate_dynamics") and len(strands) > 0:
        rest_strands = strands.copy()
        sim_f = int(p.get("sim_frames", 8))
        wind_x = float(p.get("wind_strength", 0.35))
        grav = (0.0, 0.0, -9.81)
        wind = (wind_x, 0.0, 0.0)
        npts = strands.shape[1]
        if 2 <= npts <= 128:
            pos_b = strands.astype(np.float32)
            vel_b = np.zeros_like(pos_b)
            rl_b = np.linalg.norm(pos_b[:, 1:, :] - pos_b[:, :-1, :], axis=2).astype(np.float32)
            nat = run_xpbd_strands_native(
                pos_b, vel_b, rl_b, frames=sim_f, substeps=2, iters=4, dt=1.0 / 24.0,
                compliance_stretch=1e-4, compliance_bend=4e-3, damping=0.65,
                gravity=grav, wind=wind, floor_z=-1e6,
            )
            if nat is not None:
                out_p, _out_v, bk = nat
                strands = out_p.astype(np.float64)
                sim_backend = str(bk)
                sim_f = 0
        if sim_f > 0:
            grav_v = np.array(grav, dtype=np.float64)
            wind_v = np.array(wind, dtype=np.float64)
            for idx in range(len(strands)):
                arr = strands[idx].copy()
                segs_l = np.linalg.norm(arr[1:] - arr[:-1], axis=1)
                inv_m = np.ones(len(arr), dtype=np.float64)
                inv_m[0] = 0.0
                st = {"pos": arr, "vel": np.zeros_like(arr), "rest": segs_l, "inv_m": inv_m}
                for _ in range(sim_f):
                    _step_strand_xpbd(st, 1.0 / 48.0, grav_v, wind_v, 0.90, 0.28, -1e6, [])
                strands[idx] = st["pos"]
            sim_backend = "python_xpbd"

        # Rest-shape pose-matching blend: preserves sculpted parting, crown & bangs while
        # letting lower lengths and tips sway naturally under wind/gravity!
        t_dyn = np.linspace(0.0, 1.0, npts, dtype=np.float64)
        w_dyn = (0.42 * (t_dyn ** 1.75))[None, :, None]
        strands = rest_strands * (1.0 - w_dyn) + strands * w_dyn

        # Re-enforce exact segment rest lengths and smooth bust collision push-out.
        rest_lens = np.linalg.norm(rest_strands[:, 1:, :] - rest_strands[:, :-1, :], axis=2)
        for k in range(1, npts):
            dv = strands[:, k, :] - strands[:, k - 1, :]
            dl = np.linalg.norm(dv, axis=1)
            ok = dl > 1e-9
            strands[ok, k, :] = strands[ok, k - 1, :] + dv[ok] * (rest_lens[ok, k - 1] / dl[ok])[:, None]

        eff_col_v = col_v if col_v is not None else (scalp_v if scalp_v is not None else res["mannequin_verts"])
        eff_col_t = col_t if col_t is not None else (scalp_t if scalp_t is not None else res["mannequin_tris"])
        if eff_col_v is not None and len(eff_col_t) > 0:
            strands, dyn_push = resolve_bust_collisions(
                strands, eff_col_v, eff_col_t,
                collision_margin=float(p["collision_margin"]),
                cranial_center=res["cranial_center"], passes=3,
            )
            res["collision_pushes"] += int(dyn_push)

    gname = p.get("groom_name") or "Angelo_MeshHair"
    cmult = int(p["child_multiplier"])
    payload = {
        "name": gname,
        "output_mode": p["output_mode"],
        "strands": strands.tolist(),
        "macro_lock_ids": res["macro_lock_ids"].tolist(),
        "zone_ids": res["zone_ids"].tolist(),
        "hair_region_ids": res["hair_region_ids"].tolist(),
        "groom_guide": res["groom_guide"].tolist(),
        "groom_root_uv": res["groom_root_uv"].tolist(),
        "strand_radii": res["strand_radii"].tolist(),
        "strand_colors": res["strand_colors"].tolist(),
        "strand_radius": float(p["strand_radius"]),
        "child_multiplier": cmult,
        "head_width": float(res["head_width"]),
        "growth_zone_area": float(res.get("growth_zone_area", 0.0)),
        "cranial_center": res["cranial_center"].tolist(),
        "card_width": float(p["card_width"]),
        "hair_shader": p["hair_shader"],
        "base_color": list(p["base_color"]),
        "unique_locks": int(res["unique_locks"]),
        "scalp_source": res["scalp_source"],
        "write_ue5_attributes": bool(p.get("write_ue5_attributes", True)),
        "reconstruct_dermis": bool(p.get("reconstruct_dermis", False)),
        "reconstructed_scalp_verts": res["reconstructed_scalp_verts"].tolist() if p.get("reconstruct_dermis") else [],
        "reconstructed_scalp_tris": res["reconstructed_scalp_tris"].tolist() if p.get("reconstruct_dermis") else [],
        "export_abc_path": abc_path_canon,
        "export_abc_preset": str(p.get("export_abc_preset") or "ALEMBIC_YUP_CM"),
        "export_abc_cubic": bool(p.get("export_abc_cubic", False)),
        "export_groups": p.get("export_groups"),
        "ue5_scale": float(p.get("ue5_scale", 1.0)),
        "ue5_offset_cm": list(p.get("ue5_offset_cm", [0.0, 0.0, 0.0])),
        "keep_isolated_mesh": bool(p.get("keep_isolated_mesh", False)),
        "hair_verts": res["hair_verts"].tolist() if p.get("keep_isolated_mesh") else [],
        "hair_tris": res["hair_tris"].tolist() if p.get("keep_isolated_mesh") else [],
        "mannequin_verts": res["mannequin_verts"].tolist() if p.get("keep_isolated_mesh") else [],
        "mannequin_tris": res["mannequin_tris"].tolist() if p.get("keep_isolated_mesh") else [],
        "hide_source_ref": operation.get("target") if p.get("hide_source_mesh") else None,
        "hide_source_name": obj.name if p.get("hide_source_mesh") else None,
        "seed": int(p["seed"]),
    }

    if hasattr(context, "track_id") and hasattr(context, "extras"):
        context.extras.setdefault("v300_mesh_hair_builds", []).append(payload)
    else:
        materialize_mesh_to_hair(scene, payload, allow_file_export=True)
        if p.get("hide_source_mesh"):
            obj.hide_viewport = True

    _update_stage(context)
    eff_strands = len(strands) * (max(1, cmult) if p["output_mode"] != "HAIR_CARDS" else 1)
    rb_m2h = {
        "groom_name": gname,
        "output_mode": p["output_mode"],
        "guide_strands": int(len(strands)),
        "child_multiplier": cmult,
        "effective_strands": int(eff_strands),
        "points_per_strand": int(strands.shape[1]),
        "macro_locks": int(res["unique_locks"]),
        "growth_zone_tris": int(res["growth_zone_tris"]),
        "scalp_source": res["scalp_source"],
        "chroma_keyed": bool(res["key_info"]["keyed"]),
        "mannequin_tris": int(res["key_info"]["mannequin_tris"]),
        "hair_tris": int(res["key_info"]["hair_tris"]),
        "mean_strand_length_m": round(float(res["mean_strand_length"]), 4),
        "max_strand_length_m": round(float(res["max_strand_length"]), 4),
        "collision_pushes": int(res["collision_pushes"]),
        "dynamics_backend": sim_backend,
        "region_counts": res["region_counts"],
        "dermis_info": res["dermis_info"],
        "despill_info": res["despill_info"],
        "ue5_attributes": bool(p.get("write_ue5_attributes", True)),
        "export_abc_path": abc_path_canon,
    }
    if p["output_mode"] == "HAIR_CARDS":
        n_s, n_p = int(len(strands)), int(strands.shape[1]) if len(strands) > 0 else 0
        legacy_cards = min(n_s, max(4, min(n_s, 900))) if (n_s > 0 and n_p >= 2) else 0
        rb_m2h["card_count"] = int(legacy_cards)
        rb_m2h["triangle_count"] = int(legacy_cards * max(0, n_p - 1) * 2)
    return _readback(obj, operation, mesh_to_hair=rb_m2h)
