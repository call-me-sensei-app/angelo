# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Garment Studio core Blender execution pipeline (pattern create, sew/drape, quad finalize, trim/shade).

Split out of ``garment_studio_ops`` so every module stays strictly under the 500-line ceiling.
"""

import json

import bmesh
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree

from .cloth_body_eval import eval_body_rest_world
from .cloth_fabric_library import resolve_fabric_physics
from .cloth_fabric_settings import remember_fabric, resolve_garment_fabric
from .cloth_geodesic_weights import compute_spring_bone_overhang, write_spring_hem_group
from .cloth_multilayer_sim import ClothLayerInput, solve_multilayer_cloth
from .cloth_refit_align import bind_rigid_islands, detect_rigid_islands, infer_body_frame
from .cloth_refit_pipeline import _mesh_world_arrays, _write_world_verts_to_garment
from .cloth_refit_poses import armature_bones_world
from .cloth_refit_sim import make_bvh_body_query
from .cloth_refit_spec import MAX_BODY_VERTS
from .cloth_refit_transaction import GarmentTransaction
from .cloth_refit_weights import find_body_armature, repaint_garment_weights
from .garment_clean_polish import (
    add_rigid_hardware,
    add_seam_piping_tubes,
    add_structured_collar,
    apply_rolled_hem_rim,
    audit_garment_topology,
    weld_pattern_seams,
    write_garment_bake_attributes,
)
from .garment_patterns_2d import draft_parametric_garment
from .garment_quad_transfer import compute_packed_pattern_uvs, filter_clean_folds
from .garment_shading import (
    apply_proxy_blended_normals,
    build_stylized_fabric_material,
    install_clamped_garment_outline,
)
from .garment_studio_spec import PATTERN_META_PROP, UV_METRIC_NAME, UV_PACKED_NAME


def _read_pattern_meta(garment_obj):
    raw = garment_obj.data.get(PATTERN_META_PROP)
    if not raw:
        return {}
    try:
        return json.loads(str(raw))
    except (ValueError, TypeError):
        return {}


def _write_pattern_meta(garment_obj, meta):
    garment_obj.data[PATTERN_META_PROP] = json.dumps(meta)


def _body_query_and_frame(body_obj, armature_obj=None):
    if len(body_obj.data.vertices) > MAX_BODY_VERTS:
        raise OverflowError("Target body vertex count exceeds %d limit" % MAX_BODY_VERTS)
    if len(body_obj.data.vertices) < 4 or len(body_obj.data.polygons) == 0:
        raise ValueError("Target body mesh must contain valid geometry with faces")
    arm = armature_obj or find_body_armature(body_obj)
    b_world, _be, b_tris, _source = eval_body_rest_world(body_obj)
    frame = infer_body_frame(b_world, armature_bones_world(arm))
    bvh = BVHTree.FromPolygons([Vector(tuple(p)) for p in b_world], [tuple(t) for t in b_tris], all_triangles=True)
    return make_bvh_body_query(bvh, (frame.center_x, frame.center_y)), frame, arm


def create_pattern_garment_obj(
    body_obj,
    *,
    name="Tailored Garment",
    block="FITTED_TEE",
    armature_obj=None,
    fabric_preset=None,
    layer_order=None,
    ease_mm=None,
    hem_offset_mm=0.0,
    pleat_count=None,
    quad_density_cm=2.8,
    open_front=None,
    collection=None,
    link_to_collection=True,
    track_id=None,
):
    """Draft a clean all-quad tailored garment object around ``body_obj`` with 1:1 metric pattern UVs."""
    _bq, frame, _arm = _body_query_and_frame(body_obj, armature_obj)
    draft = draft_parametric_garment(
        frame, block,
        fabric_preset=fabric_preset, layer_order=layer_order, ease_mm=ease_mm,
        hem_offset_mm=hem_offset_mm, pleat_count=pleat_count,
        quad_density_cm=quad_density_cm, open_front=open_front,
    )
    packed_uvs, pack_scale = compute_packed_pattern_uvs(draft.uv_2d_metric)

    bm = bmesh.new()
    uv_m_layer = bm.loops.layers.uv.new(UV_METRIC_NAME)
    uv_p_layer = bm.loops.layers.uv.new(UV_PACKED_NAME)
    bm_verts = [bm.verts.new(Vector(tuple(p))) for p in draft.verts_3d]
    for qi, quad in enumerate(draft.quads):
        try:
            f = bm.faces.new((bm_verts[int(quad[0])], bm_verts[int(quad[1])], bm_verts[int(quad[2])], bm_verts[int(quad[3])]))
            f.smooth = True
            f.material_index = int(draft.panel_ids[qi])
            for loop, vi in zip(f.loops, quad):
                ivi = int(vi)
                loop[uv_m_layer].uv = (float(draft.uv_2d_metric[ivi, 0]), float(draft.uv_2d_metric[ivi, 1]))
                loop[uv_p_layer].uv = (float(packed_uvs[ivi, 0]), float(packed_uvs[ivi, 1]))
        except ValueError:
            pass
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)

    mesh = bpy.data.meshes.new(name + "_Mesh")
    if track_id is not None:
        track_id(mesh)
    bm.to_mesh(mesh)
    bm.free()

    obj = bpy.data.objects.new(name, mesh)
    if track_id is not None:
        track_id(obj)
    if collection is not None:
        collection.objects.link(obj)
    elif link_to_collection:
        bpy.context.scene.collection.objects.link(obj)

    for gname, vlist in (
        ("angelo_hem", draft.hem_verts),
        ("angelo_cuff", draft.cuff_verts),
        ("angelo_collar", draft.collar_verts),
        ("angelo_seam", draft.seam_verts),
        ("angelo_pleat", draft.pleat_verts),
    ):
        if vlist:
            obj.vertex_groups.new(name=gname).add(vlist, 1.0, "REPLACE")
    pin_vg = obj.vertex_groups.new(name="angelo_pin")
    for vi, w in enumerate(draft.pin_weights):
        if float(w) > 1e-4:
            pin_vg.add([vi], float(w), "REPLACE")

    fwd_xy = [0.0, -1.0]
    orient = getattr(frame, "orient", None)
    if orient is not None:
        fx, fy, _fz = orient.world_vec_from_canonical_tuple(0.0, -1.0, 0.0)
        fwd_xy = [round(float(fx), 6), round(float(fy), 6)]
    _write_pattern_meta(obj, {
        "block": draft.block,
        "fabric_preset": draft.fabric_preset,
        "layer_order": int(draft.layer_order),
        "panel_names": list(draft.panel_names),
        "seam_pairs": [[int(a), int(b)] for a, b in draft.seam_pairs],
        "uv_pack_scale": pack_scale,
        "seams_welded": False,
        "forward_xy": fwd_xy,
    })
    audit = audit_garment_topology(obj)
    if fabric_preset and fabric_preset != "AUTO":
        remember_fabric(obj, draft.fabric_preset)
    return obj, {
        "name": obj.name,
        "block": draft.block,
        "fabric_preset": draft.fabric_preset,
        "layer_order": int(draft.layer_order),
        "panel_count": len(draft.panel_names),
        "seam_pair_count": len(draft.seam_pairs),
        "uv_pack_scale": pack_scale,
        **audit,
    }


def sew_and_drape_garment(
    garment_obj,
    body_obj,
    *,
    stacked_garments=(),
    armature_obj=None,
    fabric_preset=None,
    layer_order=None,
    layer_gap_mm=2.0,
    sim_steps=26,
    seam_stiffness=0.96,
    variant_seed=0,
    self_collision=True,
    transfer_weights=True,
    weight_smooth_iters=4,
    tag_spring_chains=False,
):
    """Sew pattern seam pairs and drape ``garment_obj`` (plus optional stacked garments) over ``body_obj``."""
    import numpy as np

    body_query, _frame, arm = _body_query_and_frame(body_obj, armature_obj)
    all_objs = [garment_obj] + [o for o in stacked_garments if o != garment_obj]
    layer_inputs = []
    target_meta = _read_pattern_meta(garment_obj)

    for idx, g_obj in enumerate(all_objs):
        meta = target_meta if idx == 0 else _read_pattern_meta(g_obj)
        g_verts, g_edges, g_tris = _mesh_world_arrays(g_obj)
        cloth_mask, rigid_islands = detect_rigid_islands(g_verts, g_edges)
        rigid_bindings = bind_rigid_islands(g_verts, g_tris, cloth_mask, rigid_islands)
        eff_fab, overrides = resolve_garment_fabric(
            g_obj, fabric_preset if idx == 0 else None, fallback="COTTON_POPLIN",
        )
        eff_lo = (int(layer_order) if (idx == 0 and layer_order is not None) else int(meta.get("layer_order", min(4, 1 + idx))))
        seams_raw = () if meta.get("seams_welded") else list(meta.get("seam_pairs") or ())
        sim_seams_raw = list(seams_raw) + list(meta.get("button_pairs") or ())
        seam_arr = np.asarray(sim_seams_raw, dtype=np.int32).reshape(-1, 2) if sim_seams_raw else None
        if seam_arr is not None and len(seam_arr):
            n_v = len(g_verts)
            ok = (seam_arr[:, 0] >= 0) & (seam_arr[:, 0] < n_v) & (seam_arr[:, 1] >= 0) & (seam_arr[:, 1] < n_v)
            seam_arr = seam_arr[ok]

        pin_w = np.zeros(len(g_verts), dtype=np.float64)
        pin_vg = g_obj.vertex_groups.get("angelo_pin")
        if pin_vg is not None:
            for v in g_obj.data.vertices:
                for gr in v.groups:
                    if gr.group == pin_vg.index:
                        pin_w[v.index] = max(pin_w[v.index], float(gr.weight))

        layer_inputs.append(ClothLayerInput(
            name=g_obj.name, verts=g_verts, edges=g_edges, tris=g_tris,
            layer_order=eff_lo, fabric_preset=eff_fab, fabric_overrides=overrides,
            cloth_mask=cloth_mask, rigid_islands=rigid_islands, rigid_bindings=rigid_bindings,
            pin_weights=pin_w, seam_pairs=seam_arr, seam_stiffness=seam_stiffness,
            pattern_verts=g_verts,
        ))

    solved_list, sim_rec = solve_multilayer_cloth(
        layer_inputs, body_query,
        substeps=sim_steps, variant_seed=variant_seed,
        layer_gap_mm=layer_gap_mm, self_collision=self_collision,
    )

    weights_written = []
    with GarmentTransaction(all_objs):
        for g_obj, layer, solved in zip(all_objs, layer_inputs, solved_list):
            _write_world_verts_to_garment(g_obj, solved)
            if transfer_weights and arm is not None:
                w_res = repaint_garment_weights(
                    body_obj, g_obj, arm,
                    smooth_iters=weight_smooth_iters, preserve_rigid_islands=True,
                    max_influences=4, cloth_mask=layer.cloth_mask, rigid_islands=layer.rigid_islands,
                    garment_world_co=solved, weight_transfer_mode="GEODESIC", seam_pairs=layer.seam_pairs,
                )
                weights_written.append({"garment": g_obj.name, **w_res})
            if tag_spring_chains:
                _n, _nm, sd = body_query(solved)
                sw, _sm = compute_spring_bone_overhang(solved, layer.edges, sd, cloth_mask=layer.cloth_mask)
                write_spring_hem_group(g_obj, sw)
        # Automatic materials and layer numbers are local to this solve.
        explicit = fabric_preset and fabric_preset != "AUTO"
        if layer_order is not None:
            target_meta["layer_order"] = layer_inputs[0].layer_order
        if explicit and target_meta:
            target_meta["fabric_preset"] = layer_inputs[0].fabric_preset
        if layer_order is not None or (explicit and target_meta):
            _write_pattern_meta(garment_obj, target_meta)
        if explicit:
            remember_fabric(garment_obj, layer_inputs[0].fabric_preset)

    return {**sim_rec, "weights_written": weights_written}


def finalize_garment_quads(
    garment_obj,
    body_obj,
    *,
    clean_fold_strength=0.45,
    clean_fold_iters=4,
    weld_seams=True,
    metric_uvs=True,
    proxy_normal_blend=0.45,
    recompute_seam_ao=True,
):
    """Clean-fold micro-noise filter, manifold seam weld, metric UV check, proxy normals, and Seam AO."""
    body_query, frame, _arm = _body_query_and_frame(body_obj)
    meta = _read_pattern_meta(garment_obj)
    preset, overrides = resolve_garment_fabric(garment_obj, fallback="COTTON_POPLIN")
    phys = resolve_fabric_physics(preset, overrides=overrides)

    welded = 0
    if weld_seams and not meta.get("seams_welded") and meta.get("seam_pairs"):
        welded = weld_pattern_seams(garment_obj, meta["seam_pairs"])
        meta["seams_welded"] = True
        meta["seam_pairs"] = []
        _write_pattern_meta(garment_obj, meta)

    g_verts, g_edges, _g_tris = _mesh_world_arrays(garment_obj)
    locked = set()
    for gname in ("angelo_hem", "angelo_cuff", "angelo_collar", "angelo_seam"):
        vg = garment_obj.vertex_groups.get(gname)
        if vg is not None:
            locked.update(v.index for v in garment_obj.data.vertices if any(g.group == vg.index and g.weight > 0.2 for g in v.groups))
    creases = set()
    pvg = garment_obj.vertex_groups.get("angelo_pleat")
    if pvg is not None:
        creases.update(v.index for v in garment_obj.data.vertices if any(g.group == pvg.index and g.weight > 0.2 for g in v.groups))

    filtered, filt_meta = filter_clean_folds(
        g_verts, g_edges,
        strength=clean_fold_strength, iterations=clean_fold_iters,
        locked_indices=locked, crease_indices=creases,
        body_query=body_query, clearance_m=max(0.002, phys["clearance_mm"] * 0.001),
    )
    _write_world_verts_to_garment(garment_obj, filtered)

    if metric_uvs and UV_METRIC_NAME not in garment_obj.data.uv_layers:
        garment_obj.data.uv_layers.new(name=UV_METRIC_NAME)

    normals_ok = apply_proxy_blended_normals(garment_obj, body_frame=frame, blend=proxy_normal_blend)
    ao_meta = write_garment_bake_attributes(garment_obj) if recompute_seam_ao else {}
    audit = audit_garment_topology(garment_obj)
    return {
        "fabric_preset": preset,
        "fabric_overrides": overrides,
        "seams_welded": welded,
        "clean_fold_iters": filt_meta["iterations_run"],
        "clean_fold_mean_disp_mm": filt_meta["mean_disp_mm"],
        "proxy_normals_applied": normals_ok,
        "has_metric_uvs": UV_METRIC_NAME in garment_obj.data.uv_layers,
        "has_packed_uvs": UV_PACKED_NAME in garment_obj.data.uv_layers,
        **ao_meta,
        **audit,
    }


def apply_garment_trim_and_shade(
    garment_obj,
    *,
    fabric_preset=None,
    base_color=(0.22, 0.28, 0.42, 1.0),
    shadow_color=None,
    rim_strength=0.18,
    rolled_hem_mm=2.4,
    seam_piping_mm=1.4,
    add_collar=False,
    add_hardware="NONE",
    outline_mm=1.2,
    bake_seam_ao=True,
    material_name=None,
    context=None,
):
    """Apply rolled hems, collar, seam piping, rigid hardware, Seam AO attributes, stylized shader, and outline."""
    # A shader-only choice must leave the garment's saved simulation settings alone.
    eff_fab, _overrides = resolve_garment_fabric(garment_obj, fabric_preset, fallback="COTTON_POPLIN")
    collar_faces = add_structured_collar(garment_obj) if add_collar else 0
    hem_verts = apply_rolled_hem_rim(garment_obj, rolled_hem_mm) if float(rolled_hem_mm) > 0.0 else 0
    piping_faces = add_seam_piping_tubes(garment_obj, seam_piping_mm) if float(seam_piping_mm) > 0.0 else 0
    hw_count = add_rigid_hardware(garment_obj, add_hardware) if str(add_hardware).upper() != "NONE" else 0
    ao_meta = write_garment_bake_attributes(garment_obj) if bake_seam_ao else {}
    mat = build_stylized_fabric_material(
        garment_obj, fabric_preset=eff_fab, base_color=base_color,
        shadow_color=shadow_color, rim_strength=rim_strength,
        material_name=material_name, context=context,
    )
    outline_mod = install_clamped_garment_outline(garment_obj, outline_mm, context=context) if float(outline_mm) > 0.0 else None
    audit = audit_garment_topology(garment_obj)
    return {
        "fabric_preset": eff_fab,
        "rolled_hem_verts": hem_verts,
        "collar_faces": collar_faces,
        "piping_faces": piping_faces,
        "hardware_items": hw_count,
        "material": mat.name,
        "outline_modifier": outline_mod,
        **ao_meta,
        **audit,
    }
