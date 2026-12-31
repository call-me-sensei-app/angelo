# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Garment Studio core Blender execution pipeline (pattern create, sew/drape, quad finalize, trim/shade).

Split out of ``garment_studio_ops`` so every module stays strictly under the 500-line ceiling.
"""

import json

import bmesh
import bpy
from mathutils import Vector

from .cloth_body_eval import eval_body_rest_world
from .cloth_fabric_library import resolve_fabric_physics
from .cloth_fabric_settings import remember_fabric, resolve_garment_fabric
from .cloth_geodesic_weights import compute_spring_bone_overhang, write_spring_hem_group
from .cloth_multilayer_sim import ClothLayerInput, solve_multilayer_cloth
from .cloth_refit_align import bind_rigid_islands, detect_rigid_islands, infer_body_frame
from .cloth_refit_pipeline import _mesh_world_arrays, _write_world_verts_to_garment
from .cloth_refit_poses import armature_bones_world
from .cloth_refit_query import make_fast_body_query
from .cloth_refit_spec import MAX_BODY_VERTS
from .cloth_refit_transaction import GarmentTransaction
from .cloth_refit_weights import find_body_armature, repaint_garment_weights
from .garment_clean_polish import (
    add_rigid_hardware, add_seam_piping_tubes, add_structured_collar,
    apply_rolled_hem_rim, audit_garment_topology, weld_pattern_seams, write_garment_bake_attributes,
)
from .garment_closure import build_drape_status, derive_seam_pair_ids, derive_seam_pair_ids_from_mesh
from .garment_darts import apply_size_grade_to_studio_params, filter_weldable_seam_pairs
from .garment_interlining import VGROUP_INTERLINING, VGROUP_LAPEL, extract_mesh_structure_maps
from .garment_pattern_spec import PIECE_PHYSICS_PROP
from .garment_patterns_2d import draft_parametric_garment
from .garment_quad_transfer import compute_packed_pattern_uvs, filter_clean_folds
from .garment_quality_audit import audit_mesh_damage
from .garment_shading import (
    apply_proxy_blended_normals, build_stylized_fabric_material, install_clamped_garment_outline,
)
from .garment_sleeves import draft_kimono_jacket
from .garment_studio_helpers import (
    discover_inner_garments, extract_flat_pattern_rest, read_fastener_pairs, remap_garment_meta_after_weld,
)
from .garment_studio_spec import (
    ATTR_PANEL_ID, DEFAULT_STUDIO_SIM_STEPS, PATTERN_META_PROP, UV_METRIC_NAME, UV_PACKED_NAME, get_block_spec,
)
from .garment_tailoring import enhance_tailored_studio_draft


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
    return make_fast_body_query(b_world, b_tris, center_xy=(frame.center_x, frame.center_y)), frame, arm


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
    pleat_style="AUTO",
    pleat_depth_ratio=0.55,
    quad_density_cm=2.8,
    open_front=None,
    size_preset="AVATAR_FIT",
    collection=None,
    link_to_collection=True,
    track_id=None,
):
    """Draft a clean all-quad tailored garment object around ``body_obj`` with 1:1 metric pattern UVs."""
    _bq, frame, _arm = _body_query_and_frame(body_obj, armature_obj)
    _bq.close()
    block_spec = get_block_spec(block)
    eff_size, eff_ease_mm, eff_hem_mm = apply_size_grade_to_studio_params(
        block_spec, size_preset=size_preset, ease_mm=ease_mm, hem_offset_mm=hem_offset_mm, body_height_m=frame.height,
    )
    tail_ex = {}
    if block_spec.key == "KIMONO_JACKET":
        draft = draft_kimono_jacket(
            frame, fabric_preset=fabric_preset, layer_order=layer_order,
            ease_mm=eff_ease_mm, hem_offset_mm=eff_hem_mm, quad_density_cm=quad_density_cm,
            open_front=True if open_front is None else bool(open_front),
        )
    else:
        draft = draft_parametric_garment(
            frame, block_spec.key,
            fabric_preset=fabric_preset, layer_order=layer_order, ease_mm=eff_ease_mm,
            hem_offset_mm=eff_hem_mm, pleat_count=pleat_count,
            pleat_style=pleat_style, pleat_depth_ratio=pleat_depth_ratio,
            quad_density_cm=quad_density_cm, open_front=open_front,
        )
        if block_spec.key in ("TAILORED_BLAZER", "COLLARED_SHIRT"):
            draft, tail_ex = enhance_tailored_studio_draft(draft, frame, block_spec)
    packed_uvs, pack_scale = compute_packed_pattern_uvs(draft.uv_2d_metric)

    bm = bmesh.new()
    uv_m_layer = bm.loops.layers.uv.new(UV_METRIC_NAME)
    uv_p_layer = bm.loops.layers.uv.new(UV_PACKED_NAME)
    bm_verts = [bm.verts.new(Vector(tuple(p))) for p in draft.verts_3d]
    face_pids = []
    for qi, quad in enumerate(draft.quads):
        try:
            f = bm.faces.new((bm_verts[int(quad[0])], bm_verts[int(quad[1])], bm_verts[int(quad[2])], bm_verts[int(quad[3])]))
            f.smooth = True
            pid = int(draft.panel_ids[qi])
            f.material_index = pid
            face_pids.append(pid)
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
    if len(face_pids) == len(mesh.polygons):
        pid_attr = mesh.attributes.new(name=ATTR_PANEL_ID, type="INT", domain="FACE")
        pid_attr.data.foreach_set("value", face_pids)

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
        (VGROUP_LAPEL, tail_ex.get("lapel_verts") or ()),
        ("angelo_vent", getattr(draft, "vent_verts", ()) or ()),
    ):
        if vlist:
            obj.vertex_groups.new(name=gname).add(list(vlist), 1.0, "REPLACE")
    pin_vg = obj.vertex_groups.new(name="angelo_pin")
    for vi, w in enumerate(draft.pin_weights):
        if float(w) > 1e-4:
            pin_vg.add([vi], float(w), "REPLACE")
    il_w = tail_ex.get("interlining_weights")
    if il_w is not None and any(float(w) > 1e-4 for w in il_w):
        il_vg = obj.vertex_groups.new(name=VGROUP_INTERLINING)
        for vi, w in enumerate(il_w):
            if float(w) > 1e-4:
                il_vg.add([vi], float(w), "REPLACE")
    if tail_ex.get("per_panel_interlining"):
        mesh[PIECE_PHYSICS_PROP] = json.dumps({"per_panel": tail_ex["per_panel_interlining"]})

    fwd_xy = [0.0, -1.0]
    orient = getattr(frame, "orient", None)
    if orient is not None:
        fx, fy, _fz = orient.world_vec_from_canonical_tuple(0.0, -1.0, 0.0)
        fwd_xy = [round(float(fx), 6), round(float(fy), 6)]
    seam_pair_ids = derive_seam_pair_ids(draft.seam_pairs, draft.panel_names, draft.quads, draft.panel_ids)
    meta_out = {
        "block": draft.block, "size_preset": eff_size, "fabric_preset": draft.fabric_preset,
        "layer_order": int(draft.layer_order), "panel_names": list(draft.panel_names),
        "seam_pairs": [[int(a), int(b)] for a, b in draft.seam_pairs],
        "seam_pair_ids": seam_pair_ids,
        "button_pairs": list(tail_ex.get("button_pairs") or ()),
        "closure_pairs": list(tail_ex.get("closure_pairs") or ()),
        "uv_pack_scale": pack_scale, "seams_welded": False, "forward_xy": fwd_xy,
    }
    merged_fold_ang = dict(draft.fold_edge_angles or {})
    merged_fold_wt = dict(draft.fold_edge_weights or {})
    if tail_ex.get("fold_edge_angles"):
        merged_fold_ang.update(tail_ex["fold_edge_angles"])
        merged_fold_wt.update(tail_ex.get("fold_edge_weights") or {})
    if merged_fold_ang:
        meta_out["fold_edge_angles"] = merged_fold_ang
        meta_out["fold_edge_weights"] = merged_fold_wt
    if isinstance(draft.tailor_meta, dict) and draft.tailor_meta:
        for tk, tv in draft.tailor_meta.items():
            if not hasattr(tv, "tolist"):
                meta_out[tk] = tv
    _write_pattern_meta(obj, meta_out)
    audit = audit_garment_topology(obj)
    if fabric_preset and fabric_preset != "AUTO":
        remember_fabric(obj, draft.fabric_preset)
    extra_rec = (
        {tk: tv for tk, tv in draft.tailor_meta.items() if not hasattr(tv, "tolist")}
        if isinstance(draft.tailor_meta, dict) else {}
    )
    return obj, {
        "name": obj.name, "block": draft.block, "size_preset": eff_size,
        "fabric_preset": draft.fabric_preset, "layer_order": int(draft.layer_order),
        "panel_count": len(draft.panel_names), "seam_pair_count": len(draft.seam_pairs),
        "button_pair_count": len(meta_out["button_pairs"]), "uv_pack_scale": pack_scale,
        **extra_rec, **audit,
    }


def sew_and_drape_garment(
    garment_obj,
    body_obj,
    *,
    stacked_garments=(),
    inner_garments=None,
    auto_inner_garments=True,
    armature_obj=None,
    fabric_preset=None,
    layer_order=None,
    layer_gap_mm=2.0,
    sim_steps=DEFAULT_STUDIO_SIM_STEPS,
    convergence_eps_mm=0.08,
    seam_stiffness=0.96,
    variant_seed=0,
    self_collision=True,
    transfer_weights=True,
    weight_smooth_iters=4,
    tag_spring_chains=False,
    strict_seams=False,
    max_seam_gap_mm=8.0,
):
    """Sew pattern seam pairs and drape ``garment_obj`` (plus stacked & inner obstacle garments) over ``body_obj``."""
    import numpy as np

    body_query, _frame, arm = _body_query_and_frame(body_obj, armature_obj)
    try:
        all_objs = [garment_obj] + [o for o in stacked_garments if o != garment_obj]
        inner_objs = discover_inner_garments(garment_obj, body_obj, stacked_garments, inner_garments, auto_inner_garments)
        layer_inputs, layer_uvs, layer_weld_seams = [], [], []
        target_meta = _read_pattern_meta(garment_obj)

        for idx, g_obj in enumerate(all_objs):
            meta = target_meta if idx == 0 else _read_pattern_meta(g_obj)
            g_verts, g_edges, g_tris = _mesh_world_arrays(g_obj)
            pat_verts, uv_2d, drape_mode = extract_flat_pattern_rest(g_obj, g_verts, UV_METRIC_NAME)
            cloth_mask, rigid_islands = detect_rigid_islands(g_verts, g_edges)
            rigid_bindings = bind_rigid_islands(g_verts, g_tris, cloth_mask, rigid_islands)
            eff_fab, overrides = resolve_garment_fabric(
                g_obj, fabric_preset if idx == 0 else None, fallback="COTTON_POPLIN",
            )
            eff_lo = (int(layer_order) if (idx == 0 and layer_order is not None) else int(meta.get("layer_order", min(4, 1 + idx))))
            weld_raw, weld_ids = (([], []) if meta.get("seams_welded") else filter_weldable_seam_pairs(meta, extra_fasteners=read_fastener_pairs(g_obj)))
            if weld_raw and (not meta.get("seam_pair_ids") or len(weld_ids) < len(weld_raw)):
                weld_ids = derive_seam_pair_ids_from_mesh(g_obj, weld_raw, meta.get("panel_names") or ())
            closure_sim = list(meta.get("button_pairs") or ())
            for cp in meta.get("closure_pairs") or ():
                if isinstance(cp, dict) and float(cp.get("scale", 1.0)) > 0.0:
                    pair = [int(cp["a"]), int(cp["b"])]
                    if pair not in closure_sim:
                        closure_sim.append(pair)
            sim_seams_raw = list(weld_raw) + closure_sim
            seam_arr = np.asarray(sim_seams_raw, dtype=np.int32).reshape(-1, 2) if sim_seams_raw else None
            if seam_arr is not None and len(seam_arr):
                n_v = len(g_verts)
                ok = (seam_arr[:, 0] >= 0) & (seam_arr[:, 0] < n_v) & (seam_arr[:, 1] >= 0) & (seam_arr[:, 1] < n_v) & (seam_arr[:, 0] != seam_arr[:, 1])
                seam_arr = seam_arr[ok]

            pin_w = np.zeros(len(g_verts), dtype=np.float64)
            pin_vg = g_obj.vertex_groups.get("angelo_pin")
            if pin_vg is not None:
                for v in g_obj.data.vertices:
                    for gr in v.groups:
                        if gr.group == pin_vg.index:
                            pin_w[v.index] = max(pin_w[v.index], float(gr.weight))

            smap = extract_mesh_structure_maps(g_obj, len(g_verts), panel_names=meta.get("panel_names") or ())
            stiff_map = smap["stiff_mult"] if bool(np.any(smap["stiff_mult"] > 1.001)) else None
            bend_map = smap["bend_mult"] if bool(np.any(smap["bend_mult"] > 1.001)) else None
            eff_ov = dict(overrides or {})
            if bool(np.any(smap["gsm_add"] > 1e-4)):
                mean_gsm_add = float(np.mean(smap["gsm_add"]))
                if mean_gsm_add > 1e-4:
                    eff_ov["gsm"] = round(float(resolve_fabric_physics(eff_fab, overrides=eff_ov)["gsm"]) + mean_gsm_add, 3)
            if bool(np.any(smap["anchor_weights"] > 1e-4)):
                anc = smap["anchor_weights"].copy()
                if seam_arr is not None and len(seam_arr):
                    anc[seam_arr.ravel()] = 0.0
                pin_w = np.maximum(pin_w, np.clip(anc, 0.0, 0.65))

            layer_inputs.append(ClothLayerInput(
                name=g_obj.name, verts=g_verts, edges=g_edges, tris=g_tris,
                layer_order=eff_lo, fabric_preset=eff_fab, fabric_overrides=eff_ov,
                cloth_mask=cloth_mask, rigid_islands=rigid_islands, rigid_bindings=rigid_bindings,
                pin_weights=pin_w, seam_pairs=seam_arr, seam_stiffness=seam_stiffness,
                pattern_verts=pat_verts, uv_coords=uv_2d, drape_mode=drape_mode,
                stiffness_map=stiff_map, bending_map=bend_map,
            ))
            layer_uvs.append(uv_2d)
            layer_weld_seams.append((weld_raw, weld_ids))

        # Append any inner garments (e.g. kimono juban undersleeve) as fixed L0 collision obstacles.
        for in_obj in inner_objs:
            iv, ie, it = _mesh_world_arrays(in_obj)
            layer_inputs.append(ClothLayerInput(
                name=in_obj.name, verts=iv, edges=ie, tris=it,
                layer_order=0, fabric_preset="COTTON_POPLIN",
                pin_weights=np.ones(len(iv), dtype=np.float64), pattern_verts=iv,
            ))

        solved_all, sim_rec = solve_multilayer_cloth(
            layer_inputs, body_query,
            substeps=sim_steps, convergence_eps_mm=convergence_eps_mm, variant_seed=variant_seed,
            layer_gap_mm=layer_gap_mm, self_collision=self_collision,
        )
        solved_list = solved_all[:len(all_objs)]

        weights_written, all_unclosed, total_spikes, total_crossings, open_pair_count, max_gap_mm = [], [], 0, 0, 0, 0.0
        primary_damage = None
        with GarmentTransaction(all_objs):
            for idx, (g_obj, layer, solved, uv_2d, (w_seams, w_ids)) in enumerate(
                zip(all_objs, layer_inputs[:len(all_objs)], solved_list, layer_uvs, layer_weld_seams)
            ):
                pv = layer.pattern_verts
                rl = np.linalg.norm(pv[layer.edges[:, 1]] - pv[layer.edges[:, 0]], axis=1) if len(layer.edges) else None
                dmg = audit_mesh_damage(
                    solved, layer.tris, layer.edges, rest_lens=rl, uv_2d_m=uv_2d,
                    seam_pairs=w_seams if w_seams else None, seam_ids=w_ids if w_ids else None,
                    max_seam_gap_mm=max_seam_gap_mm, crossing_count=None,
                )
                if strict_seams and dmg["seam_audit"]["unclosed_seams"]:
                    bad_str = ", ".join(f"{u['id']}={u['max_gap_mm']:.1f}mm" for u in dmg["seam_audit"]["unclosed_seams"][:6])
                    raise ValueError(f"Seam closure failed on {g_obj.name!r} (limit {max_seam_gap_mm:.1f} mm): {bad_str}")
                _write_world_verts_to_garment(g_obj, solved)
                if idx == 0:
                    primary_damage = dmg
                all_unclosed.extend(dmg["seam_audit"]["unclosed_seams"])
                total_spikes += int(dmg["spikes"]["spike_count"])
                total_crossings += int(dmg["crossing_count"])
                max_gap_mm = max(max_gap_mm, float(dmg["seam_audit"]["max_seam_gap_mm"]))
                open_pair_count += sum(int(u["pair_count"]) for u in dmg["seam_audit"]["unclosed_seams"])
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
            explicit = fabric_preset and fabric_preset != "AUTO"
            if layer_order is not None:
                target_meta["layer_order"] = layer_inputs[0].layer_order
            if explicit and target_meta:
                target_meta["fabric_preset"] = layer_inputs[0].fabric_preset
            if layer_order is not None or (explicit and target_meta):
                _write_pattern_meta(garment_obj, target_meta)
            if explicit:
                remember_fabric(garment_obj, layer_inputs[0].fabric_preset)

        st_info = build_drape_status(
            all_unclosed, settled=bool(sim_rec.get("converged", True)),
            max_seam_gap_mm=max_seam_gap_mm, crossing_count=total_crossings, spike_count=total_spikes,
        )
        return {
            **sim_rec, **st_info, "weights_written": weights_written, "unclosed_seams": all_unclosed,
            "spike_count": total_spikes, "crossing_count": total_crossings,
            "unwelded_seam_pairs": open_pair_count, "max_seam_gap_mm": round(max_gap_mm, 2),
            "damage_report": primary_damage, "inner_garments_used": [o.name for o in inner_objs],
        }
    finally:
        body_query.close()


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
    """Clean-fold micro-noise filter, honest manifold seam weld, metric UV check, proxy normals, and Seam AO."""
    body_query, frame, _arm = _body_query_and_frame(body_obj)
    try:
        meta = _read_pattern_meta(garment_obj)
        preset, overrides = resolve_garment_fabric(garment_obj, fallback="COTTON_POPLIN")
        phys = resolve_fabric_physics(preset, overrides=overrides)

        weldable_pairs, weldable_ids = (
            ([], []) if meta.get("seams_welded")
            else filter_weldable_seam_pairs(meta, extra_fasteners=read_fastener_pairs(garment_obj))
        )
        weld_res = {
            "welded_verts": 0, "welded_pairs": 0, "skipped_pairs": len(weldable_pairs),
            "max_skipped_gap_mm": 0.0, "unclosed_seams": [], "remaining_pairs": weldable_pairs,
        }
        if weld_seams and not meta.get("seams_welded") and weldable_pairs:
            weld_res = weld_pattern_seams(
                garment_obj, weldable_pairs, seam_ids=weldable_ids or None, return_details=True,
            )
            meta["seams_welded"] = (int(weld_res["skipped_pairs"]) == 0)
            meta["seam_pairs"] = [list(p) for p in weldable_pairs]
            if meta.get("seam_pair_ids") is not None:
                meta["seam_pair_ids"] = list(weldable_ids)
            remap_garment_meta_after_weld(garment_obj, meta, weld_res["old_to_new"])
            _write_pattern_meta(garment_obj, meta)

        g_verts, g_edges, g_tris = _mesh_world_arrays(garment_obj)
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
        rem_pairs = list(weld_res["remaining_pairs"])
        rem_src_ids = meta.get("seam_pair_ids") if (weld_seams and weld_res.get("welded_pairs", 0) > 0) else weldable_ids
        rem_ids = derive_seam_pair_ids_from_mesh(garment_obj, rem_pairs, meta.get("panel_names") or (), existing_ids=rem_src_ids) if rem_pairs else None
        damage = audit_mesh_damage(
            filtered, g_tris, g_edges,
            seam_pairs=rem_pairs if rem_pairs else None, seam_ids=rem_ids, max_seam_gap_mm=8.0, crossing_count=None,
        )
        unw_pairs = int(weld_res["skipped_pairs"])
        max_unw_mm = max(float(weld_res["max_skipped_gap_mm"]), float(damage["seam_audit"]["max_seam_gap_mm"]))
        unclosed = list(weld_res["unclosed_seams"]) or list(damage["seam_audit"]["unclosed_seams"])
        return {
            "fabric_preset": preset, "fabric_overrides": overrides,
            "seams_welded": int(weld_res["welded_verts"]), "welded_seam_pairs": int(weld_res["welded_pairs"]),
            "seams_all_welded": bool(meta.get("seams_welded", unw_pairs == 0)),
            "unwelded_seam_pairs": unw_pairs, "max_unwelded_gap_mm": round(max_unw_mm, 2),
            "unclosed_seams": unclosed, "spike_count": int(damage["spikes"]["spike_count"]),
            "damage_report": damage, "clean_fold_iters": filt_meta["iterations_run"],
            "clean_fold_mean_disp_mm": filt_meta["mean_disp_mm"], "proxy_normals_applied": normals_ok,
            "has_metric_uvs": UV_METRIC_NAME in garment_obj.data.uv_layers,
            "has_packed_uvs": UV_PACKED_NAME in garment_obj.data.uv_layers, **ao_meta, **audit,
        }
    finally:
        body_query.close()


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
    eff_fab, _overrides = resolve_garment_fabric(garment_obj, fabric_preset, fallback="COTTON_POPLIN")
    meta = _read_pattern_meta(garment_obj)
    has_panel_collar = "Collar_Panel" in (meta.get("panel_names") or ())
    collar_faces = add_structured_collar(garment_obj) if (add_collar and not has_panel_collar) else 0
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
        "fabric_preset": eff_fab, "rolled_hem_verts": hem_verts, "collar_faces": collar_faces,
        "piping_faces": piping_faces, "hardware_items": hw_count, "material": mat.name,
        "outline_modifier": outline_mod, **ao_meta, **audit,
    }
