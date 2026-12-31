# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Core profile-free garment refit pipeline execution (align -> XPBD collision -> weight repaint -> SK).

Evaluates active body morph shape keys, accelerates queries via C++17 ``NativeBvh`` (with ``BVHTree``
fallback), accounts for unapplied ``SOLIDIFY`` inward thickness, preserves prior avatars' ``Refit_*``
keys, and wraps all mutations in ``GarmentTransaction`` for atomic rollback across geometry, weights,
and Armature modifiers.
"""

from .cloth_aniso_cage import extract_vertex_uvs_from_mesh
from .cloth_body_eval import (
    eval_body_rest_world,
    find_body_armature,
    garment_solidify_inward_m,
    mesh_world_arrays_fast as _mesh_world_arrays,  # noqa: F401
)
from .cloth_fabric_library import resolve_fabric_physics
from .cloth_fabric_settings import refit_overrides, remember_fabric, resolve_garment_fabric
from .cloth_geodesic_weights import compute_spring_bone_overhang, write_spring_hem_group
from .cloth_multilayer_sim import ClothLayerInput, solve_multilayer_cloth
from .cloth_refit_align import align_garment_profile_free, infer_body_frame
from .cloth_refit_export import export_refit_shape_key
from .cloth_refit_poses import armature_bones_world
from .cloth_refit_query import make_fast_body_query
from .cloth_refit_sim import solve_cloth_refit
from .cloth_refit_spec import (
    MAX_BODY_VERTS,
    MAX_GARMENT_VERTS,
    ORIG_FP_PROP,
    refit_shape_key_name,
)
from .cloth_refit_state import (
    check_invertible_matrix,
    check_mesh_finite_coords,
    effective_garment_local_coords,
    is_refit_export_key_name,
    mark_refit_export_key,
    read_key_block_coords,
    read_mesh_rest_coords,
    read_original_coords,
    write_key_block_coords,
    write_original_coords,
)
from .cloth_refit_transaction import GarmentTransaction
from .cloth_refit_weights import repaint_garment_weights
from .ui_text import rpt_, n_
from .display_text import Text
from . import mesh_buffers


def _effective_pin_groups(garment_obj, pin_groups):
    """Honor explicit groups first, then Garment Studio's soft anchors."""
    if pin_groups:
        return tuple(pin_groups)
    return ("angelo_pin",) if garment_obj.vertex_groups.get("angelo_pin") is not None else ()


def _read_pin_weights(garment_obj, pin_groups):
    import numpy as np

    n = len(garment_obj.data.vertices)
    out = np.zeros(n, dtype=np.float64)
    if not pin_groups or n == 0:
        return out
    g_indices = {
        vg.index for name in pin_groups
        if (vg := garment_obj.vertex_groups.get(name)) is not None
    }
    if not g_indices:
        return out
    for v in garment_obj.data.vertices:
        best = 0.0
        for g in v.groups:
            if g.group in g_indices and g.weight > best:
                best = float(g.weight)
        out[v.index] = best
    return out


def _write_world_verts_to_garment(garment_obj, world_verts):
    """Write solved world verts to Basis + mesh vertices, preserving prior avatars' ``Refit_*`` keys."""
    import numpy as np

    n = len(garment_obj.data.vertices)
    if len(world_verts) != n or n == 0:
        return
    check_invertible_matrix(garment_obj.matrix_world, garment_obj.name)
    inv_mw = np.array(garment_obj.matrix_world.inverted(), dtype=np.float64)
    local_co = np.asarray(world_verts, dtype=np.float64) @ inv_mw[:3, :3].T + inv_mw[:3, 3]
    flat = local_co.astype(np.float32).ravel()
    if not np.all(np.isfinite(local_co)) or not np.all(np.isfinite(flat)):
        raise ValueError("Refit produced non-finite garment coordinates")

    keys = getattr(garment_obj.data, "shape_keys", None)
    if keys is not None and len(keys.key_blocks) >= 1:
        basis = keys.key_blocks[0]
        old_basis = read_key_block_coords(basis, n)
        delta = local_co - old_basis
        write_key_block_coords(basis, local_co)
        for kb in keys.key_blocks[1:]:
            if kb.name == "Original_Fit":
                kb.value = 0.0
                continue
            if is_refit_export_key_name(garment_obj, kb.name):
                # Preserve previously exported Refit_<OtherAvatar> coordinates intact while deactivating it!
                kb.value = 0.0
                continue
            write_key_block_coords(kb, read_key_block_coords(kb, n) + delta)
    mark_refit_export_key(garment_obj, None)
    mesh_buffers.write_positions(garment_obj.data, flat)
    garment_obj.data.update()


def restore_garment_original(garment_obj):
    """Restore ``garment_obj`` back to its cached pre-refit coordinates from ``ORIG_COORDS_ATTR``."""
    import numpy as np

    n = len(garment_obj.data.vertices)
    orig_co = read_original_coords(garment_obj, check_fingerprint=False)
    if orig_co is None or len(orig_co) != n:
        raise ValueError(Text(n_("No cached original pre-refit geometry found on '{name}'"), name=garment_obj.name))

    keys = getattr(garment_obj.data, "shape_keys", None)
    if keys is not None and len(keys.key_blocks) >= 1:
        basis = keys.key_blocks[0]
        old_basis = read_key_block_coords(basis, n)
        delta = orig_co - old_basis
        write_key_block_coords(basis, orig_co)
        for kb in keys.key_blocks[1:]:
            if kb.name == "Original_Fit" or is_refit_export_key_name(garment_obj, kb.name):
                kb.value = 0.0
                continue
            write_key_block_coords(kb, read_key_block_coords(kb, n) + delta)
    mark_refit_export_key(garment_obj, None)
    mesh_buffers.write_positions(garment_obj.data, np.asarray(orig_co, dtype=np.float32).ravel())
    if ORIG_FP_PROP in garment_obj.data:
        del garment_obj.data[ORIG_FP_PROP]
    garment_obj.data.update()
    return {"garment": garment_obj.name, "restored_verts": n}


def _has_active_shape_keys(obj):
    sk = getattr(obj.data, "shape_keys", None)
    if sk is None or len(sk.key_blocks) <= 1:
        return False
    return any((not getattr(kb, "mute", False)) and abs(float(kb.value)) > 1e-6 for kb in sk.key_blocks[1:])


def run_avatar_refit(
    garment_obj,
    body_obj,
    *,
    source_body=None,
    source_frame=None,
    armature_obj=None,
    align_mode="AUTO",
    match_rest_pose=True,
    clearance_mm=3.5,
    ease_mm=0.0,
    hem_offset_mm=0.0,
    stiffness=0.82,
    bend_stiffness=0.35,
    sim_steps=18,
    pin_groups=(),
    transfer_weights=True,
    weight_transfer_mode="GEODESIC",
    weight_smooth_iters=4,
    inpaint_mode="POINT",
    anatomy_guard="AUTO",
    transfer_mask="",
    inpaint_mask="",
    invert_transfer_mask=False,
    invert_inpaint_mask=False,
    inpaint_threshold=0.5,
    max_distance=None,
    max_normal_angle=60.0,
    smooth_strength=0.25,
    preserve_rigid_islands=True,
    max_bone_influences=4,
    fabric_preset=None,
    drape_mode="STANDARD",
    anisotropic_grain=True,
    variant_seed=0,
    tag_spring_chains=False,
    store_as_shape_key=False,
    shape_key_name=None,
    avatar_label=None,
    depsgraph=None,
    identity_map=None,
    stage_context=None,
):
    """Execute full profile-free garment refit (preflight -> align -> XPBD -> weight repaint -> optional SK)."""
    if len(garment_obj.data.vertices) > MAX_GARMENT_VERTS:
        raise OverflowError(Text(n_("Garment vertex count exceeds the {limit} vertex limit"), limit=MAX_GARMENT_VERTS))
    if len(body_obj.data.vertices) > MAX_BODY_VERTS:
        raise OverflowError(Text(n_("Target body vertex count exceeds the {limit} vertex limit"), limit=MAX_BODY_VERTS))
    if len(garment_obj.data.vertices) < 3 or len(body_obj.data.vertices) < 4 or len(body_obj.data.polygons) == 0:
        raise ValueError(Text(n_("Garment and body meshes must contain valid geometry")))

    arm = armature_obj or find_body_armature(body_obj)
    src_arm = find_body_armature(source_body) if source_body is not None else None

    check_mesh_finite_coords(garment_obj.data, garment_obj.name)
    check_mesh_finite_coords(body_obj.data, body_obj.name)
    check_invertible_matrix(garment_obj.matrix_world, garment_obj.name)
    check_invertible_matrix(body_obj.matrix_world, body_obj.name)
    if source_body is not None:
        check_mesh_finite_coords(source_body.data, source_body.name)
        check_invertible_matrix(source_body.matrix_world, source_body.name)
    if arm is not None:
        check_invertible_matrix(arm.matrix_world, arm.name)
    eff_sk_name = None
    if store_as_shape_key:
        label = avatar_label or body_obj.name
        eff_sk_name = refit_shape_key_name(label, shape_key_name, original_key=False)
        sk_cur = getattr(garment_obj.data, "shape_keys", None)
        if sk_cur is not None and len(sk_cur.key_blocks) >= 1 and eff_sk_name == sk_cur.key_blocks[0].name:
            raise ValueError("shape_key_name '%s' cannot match the reference Basis key" % eff_sk_name)

    cached_orig = read_original_coords(garment_obj, check_fingerprint=True)
    cur_eff_local = effective_garment_local_coords(garment_obj)
    orig_to_cache = cached_orig if cached_orig is not None else cur_eff_local.copy()
    base_local = orig_to_cache if align_mode != "NONE" else cur_eff_local

    g_world, g_edges, g_tris = _mesh_world_arrays(garment_obj, local_override=base_local)
    b_world, _b_edges, b_tris, body_source = eval_body_rest_world(body_obj)
    if len(b_tris) == 0:
        raise ValueError(Text(n_("Garment and body meshes must contain valid geometry")))
    target_frame = infer_body_frame(b_world, armature_bones_world(arm))
    eff_source_frame = source_frame
    if eff_source_frame is None and source_body is not None:
        s_world, _se, _st, _ss = eval_body_rest_world(source_body)
        eff_source_frame = infer_body_frame(s_world, armature_bones_world(src_arm))

    aligned, align_info, cloth_mask, rigid_islands, rigid_bindings = align_garment_profile_free(
        g_world, g_edges, g_tris, target_frame, eff_source_frame,
        align_mode=align_mode, match_rest_pose=match_rest_pose,
        preserve_rigid_islands=preserve_rigid_islands,
    )

    solidify_mm = round(garment_solidify_inward_m(garment_obj) * 1000.0, 3)
    eff_clearance_mm = float(clearance_mm) + solidify_mm
    pin_groups = _effective_pin_groups(garment_obj, pin_groups)
    pin_w = _read_pin_weights(garment_obj, pin_groups)
    region = align_info.get("detected_region") or align_info.get("region")
    requested_fabric = fabric_preset
    fabric_preset, tuning = resolve_garment_fabric(garment_obj, fabric_preset)
    fabric_info = {}

    uv_coords = extract_vertex_uvs_from_mesh(garment_obj.data)
    body_query = make_fast_body_query(b_world, b_tris, center_xy=(target_frame.center_x, target_frame.center_y))
    solver_backend = getattr(body_query, "backend", "BLENDER_BVH")
    try:
        if fabric_preset:
            tuning = refit_overrides(fabric_preset, tuning, stiffness, bend_stiffness)
            phys = resolve_fabric_physics(fabric_preset, overrides=tuning)
            layer_in = ClothLayerInput(
                name=garment_obj.name, verts=aligned, edges=g_edges, tris=g_tris,
                layer_order=phys["recommended_layer"], fabric_preset=fabric_preset,
                fabric_overrides=tuning,
                cloth_mask=cloth_mask, rigid_islands=rigid_islands, rigid_bindings=rigid_bindings,
                pin_weights=pin_w, clearance_mm=eff_clearance_mm, ease_mm=ease_mm,
                hem_offset_mm=hem_offset_mm, garment_region=region, pattern_verts=g_world,
                uv_coords=uv_coords, drape_mode=drape_mode, anisotropic_grain=anisotropic_grain,
            )
            solved_list, multi_info = solve_multilayer_cloth(
                [layer_in], body_query, substeps=sim_steps, variant_seed=variant_seed,
            )
            solved = solved_list[0]
            solver_backend = multi_info.get("solver_backend", solver_backend)
            l_rec = multi_info["layers"][0]
            sim_info = {
                "pre_clipped_verts": l_rec["pre_body_clipped_verts"],
                "pre_max_penetration_mm": l_rec["pre_body_penetration_mm"],
                "post_clipped_verts": l_rec["post_body_clipped_verts"],
                "post_max_penetration_mm": l_rec["post_body_penetration_mm"],
                "sim_steps_run": multi_info["substeps_run"],
                "edge_strain_mean": l_rec["edge_strain_mean"],
                "pattern_strain_mean": l_rec["pattern_strain_mean"],
                "pattern_strain_max": l_rec["pattern_strain_max"],
                "warp_strain_mean": l_rec.get("warp_strain_mean", 0.0),
                "weft_strain_mean": l_rec.get("weft_strain_mean", 0.0),
                "bias_shear_mean": l_rec.get("bias_shear_mean", 0.0),
                "proxy_cage_used": bool(multi_info.get("proxy_cage_used", False)),
                "vt_pairs_resolved": int(multi_info.get("vt_pairs_resolved", 0)),
                "ee_pairs_resolved": int(multi_info.get("ee_pairs_resolved", 0)),
                "dat_truncations": int(multi_info.get("dat_truncations", 0)),
                "rigid_islands_preserved": len(rigid_islands),
            }
            fabric_info = {
                "converged": multi_info["converged"],
                "fabric_preset": l_rec["fabric_preset"],
                "fabric_gsm": l_rec["gsm"],
                "fabric_overrides": tuning,
                "bend_compliance": phys["bend_compliance"],
                "stretch_compliance": phys["stretch_compliance"],
                "variant_seed": int(variant_seed),
                "out_of_physical_range": multi_info["out_of_physical_range"],
                "physical_warnings": multi_info["physical_warnings"],
            }
        else:
            solved, sim_info = solve_cloth_refit(
                aligned, g_edges, g_tris, body_query,
                cloth_mask=cloth_mask, rigid_islands=rigid_islands, rigid_bindings=rigid_bindings,
                pin_weights=pin_w, clearance_mm=eff_clearance_mm, ease_mm=ease_mm,
                hem_offset_mm=hem_offset_mm, stiffness=stiffness,
                bend_stiffness=bend_stiffness, sim_steps=sim_steps,
                garment_region=region, pattern_verts=g_world,
                drape_mode=drape_mode, uv_coords=uv_coords, anisotropic_grain=anisotropic_grain,
            )

        with GarmentTransaction(garment_obj):
            _write_world_verts_to_garment(garment_obj, solved)
            write_original_coords(garment_obj, orig_to_cache, refitted_co=read_mesh_rest_coords(garment_obj))

            w_info = {}
            if transfer_weights:
                w_info = repaint_garment_weights(
                    body_obj, garment_obj, arm,
                    smooth_iters=weight_smooth_iters,
                    preserve_rigid_islands=preserve_rigid_islands,
                    max_influences=max_bone_influences,
                    cloth_mask=cloth_mask, rigid_islands=rigid_islands,
                    garment_world_co=solved, pin_groups=pin_groups,
                    weight_transfer_mode=weight_transfer_mode,
                    inpaint_mode=inpaint_mode,
                    anatomy_guard=anatomy_guard,
                    transfer_mask=transfer_mask,
                    inpaint_mask=inpaint_mask,
                    invert_transfer_mask=invert_transfer_mask,
                    invert_inpaint_mask=invert_inpaint_mask,
                    inpaint_threshold=inpaint_threshold,
                    max_distance=max_distance,
                    max_normal_angle=max_normal_angle,
                    smooth_strength=smooth_strength,
                )

            spring_info = {}
            if tag_spring_chains:
                _sn, _snm, ssd = body_query(solved)
                sw, smeta = compute_spring_bone_overhang(solved, g_edges, ssd, cloth_mask=cloth_mask)
                spring_info = {**smeta, **write_spring_hem_group(garment_obj, sw)}

            sk_info = {}
            if store_as_shape_key:
                sk_info = export_refit_shape_key(
                    garment_obj, body_obj, original_key=False, shape_key_name=eff_sk_name,
                    sync_body_shape_keys=False, depsgraph=depsgraph,
                    identity_map=identity_map, stage_context=stage_context,
                )
            if requested_fabric and requested_fabric != "AUTO":
                remember_fabric(garment_obj, fabric_preset)
    finally:
        body_query.close()

    extra_diag = {}
    if solidify_mm > 0.0:
        extra_diag["solidify_clearance_added_mm"] = solidify_mm
    for k_opt in ("proxy_cage_used", "proxy_cage_verts", "drape_mode", "warp_strain_mean", "weft_strain_mean", "bias_shear_mean", "vt_pairs_resolved", "ee_pairs_resolved", "dat_truncations"):
        if k_opt in sim_info:
            extra_diag[k_opt] = sim_info[k_opt]

    return {
        "align_region": align_info.get("region", "AUTO"),
        "used_source_body": bool(eff_source_frame is not None),
        "body_source": body_source,
        "solver_backend": solver_backend,
        "sleeve_delta_deg": align_info.get("sleeve_delta_deg", {}),
        "pre_clipped_verts": sim_info["pre_clipped_verts"],
        "pre_max_penetration_mm": sim_info["pre_max_penetration_mm"],
        "post_clipped_verts": sim_info["post_clipped_verts"],
        "post_max_penetration_mm": sim_info["post_max_penetration_mm"],
        "sim_steps_run": sim_info["sim_steps_run"],
        "edge_strain_mean": sim_info["edge_strain_mean"],
        "pattern_strain_mean": sim_info.get("pattern_strain_mean", sim_info["edge_strain_mean"]),
        "pattern_strain_max": sim_info.get("pattern_strain_max", 0.0),
        "rigid_islands_preserved": sim_info["rigid_islands_preserved"],
        **extra_diag,
        **fabric_info,
        **w_info,
        **spring_info,
        **sk_info,
    }
