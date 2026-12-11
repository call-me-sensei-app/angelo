# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Core profile-free garment refit pipeline execution (align -> XPBD collision -> weight repaint -> SK).

Split out of ``cloth_refit_ops`` so every module stays strictly under the 500-line ceiling.
"""

from .cloth_refit_align import align_garment_profile_free, infer_body_frame
from .cloth_refit_export import export_refit_shape_key
from .cloth_refit_poses import armature_bones_world
from .cloth_refit_rollback import restore_garment_geom, snapshot_garment_geom
from .cloth_refit_sim import make_bvh_body_query, solve_cloth_refit
from .cloth_refit_spec import MAX_BODY_VERTS, MAX_GARMENT_VERTS, refit_shape_key_name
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
from .cloth_refit_weights import find_body_armature, repaint_garment_weights
from .ui_text import rpt_


def _mesh_world_arrays(obj, *, local_override=None):
    import numpy as np

    mesh = obj.data
    n = len(mesh.vertices)
    if n == 0:
        return np.zeros((0, 3), dtype=np.float64), np.zeros((0, 2), dtype=np.int32), np.zeros((0, 3), dtype=np.int32)
    mesh.calc_loop_triangles()
    mw = obj.matrix_world
    if local_override is not None and len(local_override) == n:
        mw_arr = np.array(mw, dtype=np.float64)
        verts = np.asarray(local_override, dtype=np.float64) @ mw_arr[:3, :3].T + mw_arr[:3, 3]
    else:
        verts = np.array([tuple(mw @ v.co) for v in mesh.vertices], dtype=np.float64)
    edges = (
        np.array([(e.vertices[0], e.vertices[1]) for e in mesh.edges], dtype=np.int32).reshape(-1, 2)
        if len(mesh.edges) else np.zeros((0, 2), dtype=np.int32)
    )
    tris = (
        np.array([tuple(t.vertices) for t in mesh.loop_triangles], dtype=np.int32).reshape(-1, 3)
        if len(mesh.loop_triangles) else np.zeros((0, 3), dtype=np.int32)
    )
    if len(tris) and float(mw.to_3x3().determinant()) < 0.0:
        tris = tris[:, ::-1].copy()
    return verts, edges, tris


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
    """Write solved world verts to Basis + mesh vertices, rebasing relative keys without doubling ``Refit_*``."""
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
                write_key_block_coords(kb, local_co)
                kb.value = 0.0
                continue
            write_key_block_coords(kb, read_key_block_coords(kb, n) + delta)
    mark_refit_export_key(garment_obj, None)
    garment_obj.data.vertices.foreach_set("co", flat)
    garment_obj.data.update()


def run_avatar_refit(
    garment_obj,
    body_obj,
    *,
    source_body=None,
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
    weight_smooth_iters=4,
    preserve_rigid_islands=True,
    max_bone_influences=4,
    store_as_shape_key=False,
    shape_key_name=None,
    avatar_label=None,
    depsgraph=None,
    identity_map=None,
    stage_context=None,
):
    """Execute full profile-free garment refit (preflight -> align -> XPBD -> weight repaint -> optional SK)."""
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree

    if len(garment_obj.data.vertices) > MAX_GARMENT_VERTS:
        raise OverflowError(rpt_("Garment vertex count exceeds the {limit} vertex limit", limit=MAX_GARMENT_VERTS))
    if len(body_obj.data.vertices) > MAX_BODY_VERTS:
        raise OverflowError(rpt_("Target body vertex count exceeds the {limit} vertex limit", limit=MAX_BODY_VERTS))
    if len(garment_obj.data.vertices) < 3 or len(body_obj.data.vertices) < 4 or len(body_obj.data.polygons) == 0:
        raise ValueError(rpt_("Garment and body meshes must contain valid geometry"))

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
    b_world, _b_edges, b_tris = _mesh_world_arrays(body_obj)
    if len(b_tris) == 0:
        raise ValueError(rpt_("Garment and body meshes must contain valid geometry"))
    target_frame = infer_body_frame(b_world, armature_bones_world(arm))
    source_frame = None
    if source_body is not None:
        s_world, _se, _st = _mesh_world_arrays(source_body)
        source_frame = infer_body_frame(s_world, armature_bones_world(src_arm))

    aligned, align_info, cloth_mask, rigid_islands, rigid_bindings = align_garment_profile_free(
        g_world, g_edges, g_tris, target_frame, source_frame,
        align_mode=align_mode, match_rest_pose=match_rest_pose,
        preserve_rigid_islands=preserve_rigid_islands,
    )

    b_vecs = [Vector((float(p[0]), float(p[1]), float(p[2]))) for p in b_world]
    body_bvh = BVHTree.FromPolygons(b_vecs, [tuple(t) for t in b_tris], all_triangles=True)
    body_query = make_bvh_body_query(body_bvh, (target_frame.center_x, target_frame.center_y))
    pin_w = _read_pin_weights(garment_obj, pin_groups)

    solved, sim_info = solve_cloth_refit(
        aligned, g_edges, g_tris, body_query,
        cloth_mask=cloth_mask, rigid_islands=rigid_islands, rigid_bindings=rigid_bindings,
        pin_weights=pin_w, clearance_mm=clearance_mm, ease_mm=ease_mm,
        hem_offset_mm=hem_offset_mm, stiffness=stiffness,
        bend_stiffness=bend_stiffness, sim_steps=sim_steps,
        garment_region=align_info.get("detected_region") or align_info.get("region"),
    )

    geom_snap = snapshot_garment_geom(garment_obj)
    try:
        _write_world_verts_to_garment(garment_obj, solved)
        solved_local = read_mesh_rest_coords(garment_obj)
        write_original_coords(garment_obj, orig_to_cache, refitted_co=solved_local)

        w_info = {}
        if transfer_weights:
            w_info = repaint_garment_weights(
                body_obj, garment_obj, arm,
                smooth_iters=weight_smooth_iters,
                preserve_rigid_islands=preserve_rigid_islands,
                max_influences=max_bone_influences,
                cloth_mask=cloth_mask, rigid_islands=rigid_islands,
                garment_world_co=solved, pin_groups=pin_groups,
            )

        sk_info = {}
        if store_as_shape_key:
            sk_info = export_refit_shape_key(
                garment_obj, body_obj, original_key=False, shape_key_name=eff_sk_name,
                sync_body_shape_keys=False, depsgraph=depsgraph,
                identity_map=identity_map, stage_context=stage_context,
            )
    except Exception:
        restore_garment_geom(garment_obj, geom_snap)
        raise

    return {
        "align_region": align_info.get("region", "AUTO"),
        "used_source_body": bool(source_body is not None),
        "sleeve_delta_deg": align_info.get("sleeve_delta_deg", {}),
        "pre_clipped_verts": sim_info["pre_clipped_verts"],
        "pre_max_penetration_mm": sim_info["pre_max_penetration_mm"],
        "post_clipped_verts": sim_info["post_clipped_verts"],
        "post_max_penetration_mm": sim_info["post_max_penetration_mm"],
        "sim_steps_run": sim_info["sim_steps_run"],
        "edge_strain_mean": sim_info["edge_strain_mean"],
        "rigid_islands_preserved": sim_info["rigid_islands_preserved"],
        **w_info,
        **sk_info,
    }
