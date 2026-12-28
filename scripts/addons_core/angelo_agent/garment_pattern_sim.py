# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared KES GPU simulation runner & quality gate for 2D Pattern Graph garments."""

import json
import numpy as np

from . import mesh_buffers
from .cloth_fabric_kes import PANEL_FABRICS_PROP, read_panel_fabrics
from .deformable_ortho_cloth import (
    apply_seam_puckering,
    build_per_panel_cloth_buffers,
    compute_uv_triangle_rest_data,
    configure_session_aniso,
    extract_metric_uv_verts,
)
from .deformable_solver_colliders import _extract_evaluated_colliders, _make_evaluated_collider_query
from .deformable_solver_core import DeformableSimSession
from .garment_closure import build_drape_status, smooth_pull_and_weld_seams
from .garment_darts import filter_weldable_seam_pairs
from .garment_interlining import (
    apply_fold_hinge_weights,
    extract_mesh_structure_maps,
    step_session_until_settled,
)
from .garment_quality_audit import audit_mesh_damage, weld_closed_seam_pairs_detailed
from .garment_studio_helpers import read_fastener_pairs, remap_garment_meta_after_weld
from .garment_studio_spec import ATTR_PANEL_ID, PATTERN_META_PROP


def apply_mesh_panel_fabrics_to_session(sess, obj, *, fallback_preset="COTTON_POPLIN", vert_offset=0, tri_offset=0):
    """Apply per-panel KES fabrics, metric UVs, GSM mass, directional hinges & puckering from ``obj`` to ``sess``."""
    mesh = getattr(obj, "data", None)
    if mesh is None or PANEL_FABRICS_PROP not in mesh or len(sess.tris) == 0:
        return False
    panel_fabrics = read_panel_fabrics(mesh)
    if not panel_fabrics:
        return False
    meta = {}
    if PATTERN_META_PROP in mesh:
        try:
            meta = json.loads(str(mesh[PATTERN_META_PROP]))
        except (TypeError, ValueError):
            meta = {}
    panel_names = list(meta.get("panel_names") or sorted(panel_fabrics.keys()))
    mesh.calc_loop_triangles()
    n_obj_tris = len(mesh.loop_triangles)
    tri_pids = np.zeros(len(sess.tris), dtype=np.int32)
    pid_attr = mesh.attributes.get(ATTR_PANEL_ID)
    if pid_attr is not None and len(pid_attr.data) == len(mesh.polygons):
        p_ids = np.empty(len(mesh.polygons), dtype=np.int32)
        pid_attr.data.foreach_get("value", p_ids)
        obj_pids = np.array([p_ids[lt.polygon_index] for lt in mesh.loop_triangles], dtype=np.int32)
        end_t = min(len(sess.tris), tri_offset + n_obj_tris)
        tri_pids[tri_offset:end_t] = obj_pids[:end_t - tri_offset]

    uvs_obj = extract_metric_uv_verts(mesh)
    uvs = None
    if uvs_obj is not None:
        uvs = np.zeros((len(sess.pos), 2), dtype=np.float64)
        end_v = min(len(sess.pos), vert_offset + len(uvs_obj))
        uvs[vert_offset:end_v] = uvs_obj[:end_v - vert_offset]

    grain_angles = meta.get("grain_angles_deg") or {}
    if not grain_angles and "angelo_pattern_graph" in mesh:
        try:
            g = json.loads(str(mesh["angelo_pattern_graph"]))
            grain_angles = {idx: float(p.get("grain_angle_deg", 0.0)) for idx, p in enumerate(g.get("panels") or ())}
        except (TypeError, ValueError):
            grain_angles = {}

    sess.uv_coords, sess.grain_angles_deg, sess.tri_panel_ids = uvs, grain_angles, tri_pids
    hinges = sess._native_hinges if sess._native_hinges is not None else np.zeros((0, 4), dtype=np.int32)
    buf = build_per_panel_cloth_buffers(
        len(sess.pos), sess.tris, hinges, uv_coords=uvs, tri_panel_ids=tri_pids,
        panel_names=panel_names, panel_fabrics=panel_fabrics, grain_angles_deg=grain_angles,
        default_preset=fallback_preset,
    )
    uv_shrunk = uvs.copy() if uvs is not None else None
    if uv_shrunk is not None and np.any(np.abs(buf["vert_elastic_shrink"] - 1.0) > 1e-4):
        for pid in range(max(1, len(panel_names))):
            p_verts = np.unique(sess.tris[tri_pids == pid])
            if len(p_verts) > 0:
                shr = float(np.median(buf["vert_elastic_shrink"][p_verts]))
                if abs(shr - 1.0) > 1e-4:
                    c_uv = uv_shrunk[p_verts].mean(axis=0)
                    uv_shrunk[p_verts] = c_uv[None, :] + (uv_shrunk[p_verts] - c_uv[None, :]) * shr
    dm_inv, areas = compute_uv_triangle_rest_data(sess.rest_pos, sess.tris, uv_shrunk, grain_angles, tri_pids)
    sess._tri_dm_inv, sess._tri_area = dm_inv, areas
    sess._base_tri_dm_inv, sess._base_tri_area = dm_inv.copy(), areas.copy()

    if buf["vert_mass_kg"] is not None:
        sess.set_vertex_mass(buf["vert_mass_kg"])
    if uv_shrunk is not None and len(sess.edges):
        sess.rest_lens = np.maximum(np.linalg.norm(uv_shrunk[sess.edges[:, 1]] - uv_shrunk[sess.edges[:, 0]], axis=1), 1e-5)
        sess._base_rest_lens = sess.rest_lens.copy()
    puck_map = dict(buf["panel_puckering"])
    for k, v in (meta.get("vert_puckering") or {}).items():
        vi = int(k) + vert_offset
        puck_map[vi] = max(puck_map.get(vi, 0.0), float(v))
    fold_map = {tuple(sorted((int(k.split(",")[0]) + vert_offset, int(k.split(",")[1]) + vert_offset))): float(v)
                for k, v in (meta.get("fold_edge_angles") or {}).items()} if meta.get("fold_edge_angles") else None
    new_h_wt = new_h_rest = None
    if sess._native_hinges is not None and len(sess._native_hinges) > 0:
        base_hw = sess._base_native_hinge_weight if sess._base_native_hinge_weight is not None else sess._native_hinge_weight
        new_h_wt = (base_hw * buf["hinge_dir_mult"]).astype(np.float32)
        new_h_rest = apply_seam_puckering(sess._native_hinges, sess._native_hinge_rest, puck_map, uv_coords=uvs, fold_edge_angles=fold_map)
        sess._native_hinge_weight, sess._native_hinge_rest = new_h_wt, new_h_rest
    if sess.native is not None:
        sess.native.update_rest_state(
            tri_dm_inv=dm_inv, tri_area=areas, hinge_rest=new_h_rest, hinge_weight=new_h_wt,
            edge_rest_len=sess.rest_lens.astype(np.float32) if len(sess.edges) else None,
        )
    s_rest = np.asarray(meta["stitch_rest"], dtype=np.float32) if meta.get("stitch_rest") else None
    s_scale = np.asarray(meta["stitch_scale"], dtype=np.float32) if meta.get("stitch_scale") else None
    if s_rest is not None and len(s_rest) != len(sess.stitches):
        s_rest = None
    if s_scale is not None and len(s_scale) != len(sess.stitches):
        s_scale = None
    if sess.strain_limit <= 0.0:
        sess.strain_limit = float(buf["strain_limit"])
    configure_session_aniso(
        sess, tri_ortho=buf["tri_ortho"], stitch_rest=s_rest, stitch_scale=s_scale, bend_nonlinear=buf["bend_nonlinear"],
    )
    return True


def build_pattern_sim_session(
    garment_obj, body_obj, *, thicken_collision_only=False, compute_backend="AUTO",
    view_layer=None, chebyshev_rho=0.85, air_damping=0.18, stitch_stiffness=1600.0,
    settle_damping=0.0, vel_sleep_eps=0.0,
):
    """Single shared solver session builder for BOTH batch ``SIMULATE`` and live 2D Pattern Editor."""
    mesh = garment_obj.data
    mw = garment_obj.matrix_world
    n_v = len(mesh.vertices)
    if n_v > 0 and (mesh_buffers._position_data(mesh) is not None or hasattr(mesh.vertices, "foreach_get")):
        raw_v = np.empty(n_v * 3, dtype=np.float32)
        mesh_buffers.read_positions(mesh, raw_v)
        mw_np = np.asarray(mw, dtype=np.float64)
        verts = raw_v.reshape(n_v, 3).astype(np.float64) @ mw_np[:3, :3].T + mw_np[:3, 3]
    else:
        verts = np.array([tuple(mw @ v.co) for v in mesh.vertices], dtype=np.float64).reshape(-1, 3)
    mesh.calc_loop_triangles()
    tris = np.array([tuple(t.vertices) for t in mesh.loop_triangles], dtype=np.int32).reshape(-1, 3) if mesh.loop_triangles else np.zeros((0, 3), dtype=np.int32)
    edges = np.array([(int(e.vertices[0]), int(e.vertices[1])) for e in mesh.edges], dtype=np.int32).reshape(-1, 2) if mesh.edges else np.zeros((0, 2), dtype=np.int32)
    uvs = extract_metric_uv_verts(mesh)

    meta = json.loads(str(mesh.get(PATTERN_META_PROP, "{}"))) if PATTERN_META_PROP in mesh else {}
    panel_fabrics = read_panel_fabrics(mesh)
    panel_names = tuple(meta.get("panel_names") or ())
    grain_angles = meta.get("grain_angles_deg")
    tri_pids = None
    pid_attr = mesh.attributes.get(ATTR_PANEL_ID)
    if pid_attr is not None and len(pid_attr.data) == len(mesh.polygons):
        poly_pids = np.empty(len(mesh.polygons), dtype=np.int32)
        pid_attr.data.foreach_get("value", poly_pids)
        tri_pids = np.array([poly_pids[t.polygon_index] for t in mesh.loop_triangles], dtype=np.int32)

    default_preset = meta.get("fabric_preset") or "COTTON_JERSEY"
    default_beh = next((f["behavior"] for f in panel_fabrics.values()), "LINEAR")
    pre_buf = build_per_panel_cloth_buffers(
        len(verts), tris, np.zeros((0, 4), dtype=np.int32), uv_coords=uvs, tri_panel_ids=tri_pids,
        panel_names=panel_names, panel_fabrics=panel_fabrics, grain_angles_deg=grain_angles,
        default_preset=default_preset, default_behavior=default_beh,
    )
    uv_shrunk = uvs.copy() if uvs is not None else None
    if uv_shrunk is not None and np.any(np.abs(pre_buf["vert_elastic_shrink"] - 1.0) > 1e-4):
        for pid in range(max(1, len(panel_names))):
            if tri_pids is not None:
                p_verts = np.unique(tris[tri_pids == pid])
                if len(p_verts) > 0:
                    shr = float(np.median(pre_buf["vert_elastic_shrink"][p_verts]))
                    if abs(shr - 1.0) > 1e-4:
                        c_uv = uv_shrunk[p_verts].mean(axis=0)
                        uv_shrunk[p_verts] = c_uv[None, :] + (uv_shrunk[p_verts] - c_uv[None, :]) * shr

    stitches_raw = meta.get("sim_stitches") or meta.get("seam_pairs") or ()
    stitches = np.asarray(stitches_raw, dtype=np.int32).reshape(-1, 2) if stitches_raw else np.zeros((0, 2), dtype=np.int32)
    weld_raw, weld_ids = (([], []) if meta.get("seams_welded") else filter_weldable_seam_pairs(meta, extra_fasteners=read_fastener_pairs(garment_obj)))
    weld_stitches = np.asarray(weld_raw, dtype=np.int32).reshape(-1, 2) if weld_raw else np.zeros((0, 2), dtype=np.int32)
    s_rest = np.asarray(meta["stitch_rest"], dtype=np.float32) if meta.get("stitch_rest") else None
    s_scale = np.asarray(meta["stitch_scale"], dtype=np.float32) if meta.get("stitch_scale") else None
    s_ids = list(meta.get("stitch_seam_ids") or ())
    s_kinds = list(meta.get("stitch_kinds") or ())
    if len(stitches):
        ok_s = (stitches[:, 0] >= 0) & (stitches[:, 0] < len(verts)) & (stitches[:, 1] >= 0) & (stitches[:, 1] < len(verts)) & (stitches[:, 0] != stitches[:, 1])
        if not np.all(ok_s):
            stitches = stitches[ok_s]
            if s_rest is not None and len(s_rest) == len(ok_s): s_rest = s_rest[ok_s]
            if s_scale is not None and len(s_scale) == len(ok_s): s_scale = s_scale[ok_s]
            if len(s_ids) == len(ok_s): s_ids = [s for s, k in zip(s_ids, ok_s) if k]
            if len(s_kinds) == len(ok_s): s_kinds = [s for s, k in zip(s_kinds, ok_s) if k]
    puck_map = dict(pre_buf["panel_puckering"])
    for k, v in (meta.get("vert_puckering") or {}).items():
        puck_map[int(k)] = max(puck_map.get(int(k), 0.0), float(v))

    # Extract interlining, shoulder pads, soft anchors, and fold crease lines BEFORE creating native session.
    smap = extract_mesh_structure_maps(garment_obj, len(verts), panel_names=panel_names)
    fold_map = dict(smap["fold_edge_angles"])
    fold_w_map = dict(smap["fold_edge_weights"])
    for k, v in (meta.get("fold_edge_angles") or {}).items():
        ek = tuple(sorted((int(k.split(",")[0]), int(k.split(",")[1]))))
        fold_map.setdefault(ek, float(v))
        fold_w_map.setdefault(ek, 10.0)
    for k, v in (meta.get("fold_edge_weights") or {}).items():
        ek = tuple(sorted((int(k.split(",")[0]), int(k.split(",")[1]))))
        fold_w_map[ek] = max(fold_w_map.get(ek, 1.0), float(v))
    if not fold_map:
        fold_map = None

    stiff_map = smap["stiff_mult"] if bool(np.any(smap["stiff_mult"] > 1.001)) else None
    bend_map = pre_buf["vert_bend_scale"] * smap["bend_mult"]
    vert_mass = pre_buf["vert_mass_kg"].copy() if pre_buf["vert_mass_kg"] is not None else None
    if vert_mass is not None and bool(np.any(smap["gsm_add"] > 1e-4)) and len(tris) > 0:
        v_area = np.zeros(len(verts), dtype=np.float64)
        ar = 0.5 * np.linalg.norm(np.cross(verts[tris[:, 1]] - verts[tris[:, 0]], verts[tris[:, 2]] - verts[tris[:, 0]]), axis=1) / 3.0
        for col in range(3):
            np.add.at(v_area, tris[:, col], ar)
        vert_mass = vert_mass + np.maximum(v_area, 1e-6) * (smap["gsm_add"] * 0.001)
    anc_w = smap["anchor_weights"].copy() if bool(np.any(smap["anchor_weights"] > 1e-4)) else None
    if anc_w is not None and len(stitches):
        anc_w[stitches.ravel()] = 0.0

    pin_ids = [int(i) for i in np.flatnonzero(verts[:, 2] >= float(verts[:, 2].max()) - 0.015)] if (body_obj is None and len(verts)) else []
    max_thick_mm = max([float(f.get("thickness_mm", 1.0)) for f in panel_fabrics.values()] or [1.5])
    body_clr_mm = (5.0 + max_thick_mm * 1.4) if thicken_collision_only else max(4.2, max_thick_mm * 1.2)
    self_fric = float(np.mean([float(f.get("friction_cloth", 0.35)) for f in panel_fabrics.values()] or [0.35]))

    sess = DeformableSimSession(
        verts, tris, edges, role="CLOTH", loose_stitch_edges=stitches,
        fabric_preset=default_preset, pin_indices=pin_ids,
        stiffness_map=stiff_map, bending_map=bend_map, mass_override=vert_mass,
        anchor_weights=anc_w, anchor_targets=(verts.copy() if anc_w is not None else None),
        air_damping=air_damping, settle_damping=settle_damping, vel_sleep_eps=vel_sleep_eps,
        preserve_rest_shape=False, body_thickness_mm=body_clr_mm,
        self_collision=True, self_friction=self_fric, enable_dat=True,
        stitch_stiffness=stitch_stiffness, chebyshev_rho=chebyshev_rho,
        strain_limit=float(pre_buf["strain_limit"]), compute_backend=compute_backend, optimizer_mode="ANALYTICAL",
        tri_ortho=pre_buf["tri_ortho"], stitch_rest=s_rest, stitch_scale=s_scale,
        bend_nonlinear=pre_buf["bend_nonlinear"], uv_coords=uv_shrunk,
        grain_angles_deg=grain_angles, tri_panel_ids=tri_pids,
    )
    el_map = {tuple(sorted((int(k.split(",")[0]), int(k.split(",")[1])))): float(v)
              for k, v in (meta.get("seam_edge_elastic") or {}).items()} if meta.get("seam_edge_elastic") else {}
    if el_map and len(sess.edges):
        for ei, (ea, eb) in enumerate(sess.edges):
            er = el_map.get((min(int(ea), int(eb)), max(int(ea), int(eb))))
            if er is not None:
                sess.rest_lens[ei] *= er
        sess._base_rest_lens = sess.rest_lens.copy()
    if sess._native_hinges is not None and len(sess._native_hinges) > 0:
        h_buf = build_per_panel_cloth_buffers(
            len(verts), tris, sess._native_hinges, uv_coords=uvs, tri_panel_ids=tri_pids,
            panel_names=panel_names, panel_fabrics=panel_fabrics, grain_angles_deg=grain_angles,
            default_preset=default_preset, default_behavior=default_beh,
        )
        base_hw = sess._base_native_hinge_weight if sess._base_native_hinge_weight is not None else sess._native_hinge_weight
        new_h_wt = (base_hw * h_buf["hinge_dir_mult"]).astype(np.float32)
        if fold_w_map:
            new_h_wt = apply_fold_hinge_weights(sess._native_hinges, new_h_wt, fold_w_map)
        wl = float(np.mean([float(f.get("puckering_wavelength_mm", 22.0)) for f in panel_fabrics.values()] or [22.0]))
        new_h_rest = apply_seam_puckering(sess._native_hinges, sess._native_hinge_rest, puck_map, uv_coords=uvs, wavelength_mm=wl, fold_edge_angles=fold_map)
        sess._native_hinge_weight, sess._native_hinge_rest = new_h_wt, new_h_rest
        if sess.native is not None:
            sess.native.update_rest_state(
                hinge_rest=new_h_rest, hinge_weight=new_h_wt,
                edge_rest_len=sess.rest_lens.astype(np.float32) if len(sess.edges) else None,
            )

    body_q = col_v = col_t = None
    if body_obj is not None and body_obj.type == "MESH":
        dg = getattr(view_layer, "depsgraph", None) if view_layer is not None else None
        col_v, col_t = _extract_evaluated_colliders([body_obj], depsgraph=dg)
        if sess.native is not None and col_v is not None:
            sess.set_collider_mesh(col_v, col_t)
        elif col_v is not None:
            body_q = _make_evaluated_collider_query(col_v, col_t)
    return sess, {
        "body_q": body_q, "col_v": col_v, "col_t": col_t, "stitches": stitches,
        "weld_stitches": weld_stitches, "weld_ids": weld_ids, "s_kinds": s_kinds,
        "s_rest": s_rest, "s_scale": s_scale, "s_ids": s_ids, "panel_names": panel_names,
        "puck_map": puck_map, "fold_map": fold_map, "tris": tris, "edges": edges,
        "rest_lens": sess.rest_lens.copy() if len(sess.edges) else np.zeros(0),
        "uvs": uvs, "tri_pids": tri_pids, "grain_angles": grain_angles, "meta": meta,
    }


def simulate_pattern_graph_garment(
    garment_obj, body_obj, scene, *, frames=36, substeps=4, iterations=6,
    thicken_collision_only=False, compute_backend="AUTO", view_layer=None,
    strict_preflight=True, check_display_surface=True, checkpoint_path=None,
    settle_tol_mm=0.5, settle_damping=0.55, vel_sleep_eps=0.012,
    weld_seams=False, strict_seam_gate=False, max_seam_gap_mm=8.0,
):
    """Simulate a multi-panel Pattern Graph garment on Metal/CUDA/CPU with sew->settle convergence & damage audit."""
    from .cloth_pattern_checks import (
        check_stretch_against_kes,
        count_mesh_self_crossings,
        evaluate_displayed_surface_crossings,
        measure_paper_uv_stretch,
        summarize_paper_uv_stretch,
    )
    from .garment_pattern_templates import validate_pattern_graph_structure

    mesh_in = garment_obj.data
    if strict_preflight and "angelo_pattern_graph" in mesh_in:
        try:
            stored_graph = json.loads(str(mesh_in["angelo_pattern_graph"]))
        except (TypeError, ValueError):
            stored_graph = None
        if isinstance(stored_graph, dict):
            pre = validate_pattern_graph_structure(stored_graph, strict_winding=True)
            if not pre["valid"]:
                raise ValueError("Pre-sim pattern validation failed: " + "; ".join(pre["errors"][:4]))

    sess, ctx = build_pattern_sim_session(
        garment_obj, body_obj, thicken_collision_only=thicken_collision_only,
        compute_backend=compute_backend, view_layer=view_layer,
        settle_damping=settle_damping, vel_sleep_eps=vel_sleep_eps,
    )
    fps = float(getattr(scene.render, "fps", 24)) if scene is not None else 24.0
    dt = 1.0 / max(1.0, fps)
    n_f = max(1, min(120, int(frames)))
    native_cross = None
    try:
        drv = step_session_until_settled(
            sess, max_frames=n_f, dt=dt, substeps=substeps, iterations=iterations,
            settle_tol_mm=settle_tol_mm, consec_frames=3,
            min_gravity_frames=min(4, max(1, n_f // 3)),
            sew_max_frames=min(14, max(3, n_f // 2)), stitch_tol_mm=4.0,
            body_query=ctx["body_q"], init_mode="ADAPTIVE",
            settle_damping=settle_damping, vel_sleep_eps=vel_sleep_eps, repair_crossings=True,
        )
        total_dat, last_st = int(drv["dat_truncations"]), drv["last_stats"]
        final_w = sess.pos.copy()
        final_v = sess.vel.copy() if hasattr(sess, "vel") and sess.vel is not None else None
        if sess.native is not None and len(ctx["tris"]):
            try:
                cnt_c, pairs_c = sess.native.count_crossings(max_pairs=32)
                native_cross = {"crossing_count": int(cnt_c), "pairs": [(int(a), int(b)) for a, b in pairs_c]}
            except Exception:  # noqa: BLE001
                native_cross = None
        if checkpoint_path:
            from .build_dependency_graph import canonical_digest
            from .sim_checkpoint import compute_prefix_hash, save_sim_checkpoint
            f_ran = int(drv["frames_run"])
            s_dig = canonical_digest({"frames": f_ran, "substeps": substeps, "iterations": iterations, "garment": garment_obj.name})
            p_hash = compute_prefix_hash([{"frame": i} for i in range(f_ran)], settings={"substeps": substeps, "iterations": iterations})
            save_sim_checkpoint(
                checkpoint_path, frame=f_ran, prefix_hash=p_hash, pos=final_w,
                vel=final_v if final_v is not None else np.zeros_like(final_w),
                settings_digest=s_dig, layer_names=list(ctx["panel_names"]),
            )
    finally:
        sess.close()

    if not np.all(np.isfinite(final_w)):
        raise RuntimeError("Pattern graph simulation produced non-finite coordinates")

    p95 = float(last_st.get("p95_stretch_ratio", 1.0))
    if native_cross is not None:
        solver_cross = native_cross
    else:
        solver_cross = count_mesh_self_crossings(final_w, ctx["tris"], max_pairs=32) if len(ctx["tris"]) else {"crossing_count": 0, "pairs": []}

    damage = audit_mesh_damage(
        final_w, ctx["tris"], ctx["edges"], rest_lens=ctx["rest_lens"], uv_2d_m=ctx["uvs"],
        seam_pairs=ctx["stitches"], seam_ids=ctx["s_ids"], stitch_scale=ctx["s_scale"],
        stitch_rest=ctx["s_rest"], max_seam_gap_mm=max_seam_gap_mm,
        crossing_count=int(solver_cross["crossing_count"]),
    )
    seam_audit = damage["seam_audit"]
    max_gap_mm = float(seam_audit["max_seam_gap_mm"])
    if strict_seam_gate and seam_audit["unclosed_seams"]:
        bad_str = ", ".join(f"{u['id']}={u['max_gap_mm']:.1f}mm" for u in seam_audit["unclosed_seams"][:6])
        raise RuntimeError(f"Seam closure gate failed (limit {max_seam_gap_mm:.1f} mm): {bad_str}")

    mw_inv = np.asarray(garment_obj.matrix_world.inverted(), dtype=np.float64)
    local_co = (final_w @ mw_inv[:3, :3].T + mw_inv[:3, 3]).astype(np.float32).ravel()
    mesh = garment_obj.data
    mesh_buffers.write_positions(mesh, local_co)
    if mesh.shape_keys is not None and len(mesh.shape_keys.key_blocks) > 0:
        mesh.shape_keys.key_blocks[0].data.foreach_set("co", local_co)
    mesh.update()

    clipped_v = clipped_f = 0
    bq = None
    if ctx["col_v"] is not None and ctx["col_t"] is not None:
        bq = _make_evaluated_collider_query(ctx["col_v"], ctx["col_t"])
        _, _, sd_v = bq(final_w)
        clipped_v = int(np.count_nonzero(sd_v < -0.0005))
        if len(ctx["tris"]):
            fc = final_w[ctx["tris"]].mean(axis=1)
            _, _, sd_f = bq(fc)
            clipped_f = int(np.count_nonzero(sd_f < -0.001))

    weld_res = None
    weld_pairs = ctx.get("weld_stitches")
    if weld_seams and weld_pairs is not None and len(weld_pairs) > 0:
        w_ids = ctx.get("weld_ids") if len(ctx.get("weld_ids") or ()) == len(weld_pairs) else None
        weld_res = smooth_pull_and_weld_seams(
            garment_obj, weld_pairs, merge_dist_m=max_seam_gap_mm * 0.001, seam_ids=w_ids, body_query=bq,
        )
        meta_u = dict(ctx["meta"])
        meta_u["seam_pairs"] = [[int(p[0]), int(p[1])] for p in weld_pairs]
        if w_ids is not None:
            meta_u["seam_pair_ids"] = list(w_ids)
        meta_u["seams_welded"] = (int(weld_res["skipped_pairs"]) == 0)
        remap_garment_meta_after_weld(garment_obj, meta_u, weld_res["old_to_new"])
        mesh[PATTERN_META_PROP] = json.dumps(meta_u)

    display_cross = None
    if check_display_surface:
        dg = getattr(view_layer, "depsgraph", None) if view_layer is not None else None
        try:
            display_cross = evaluate_displayed_surface_crossings(garment_obj, depsgraph=dg, max_pairs=32)
        except Exception:  # noqa: BLE001 - safe fallback in synthetic mock tests without depsgraph.
            display_cross = None
    grain_report = None
    kes_extrap = 0
    if ctx["uvs"] is not None and len(ctx["tris"]):
        try:
            uv_mm = ctx["uvs"][ctx["tris"]] * 1000.0
            draped_mm = final_w[ctx["tris"]] * 1000.0
            axial, shear = measure_paper_uv_stretch(uv_mm, draped_mm)
            grain_report = summarize_paper_uv_stretch(axial, shear)
            panel_fabrics = read_panel_fabrics(mesh)
            tri_pids = ctx.get("tri_pids")
            p_names = list(ctx.get("panel_names") or ())
            if panel_fabrics:
                per_panel_kes = {}
                if tri_pids is not None and len(tri_pids) == len(axial) and p_names:
                    for pidx, pname in enumerate(p_names):
                        fab = panel_fabrics.get(pname) or next(iter(panel_fabrics.values()))
                        mask = (tri_pids == pidx)
                        if np.any(mask):
                            per_panel_kes[pname] = check_stretch_against_kes(axial, fab, tri_mask=mask)
                if per_panel_kes:
                    kes_extrap = sum(int(v["extrapolated_faces"]) for v in per_panel_kes.values())
                    max_r = max((float(v["max_ratio_vs_test"]) for v in per_panel_kes.values()), default=0.0)
                    grain_report["kes_check"] = {
                        "ok": kes_extrap == 0, "extrapolated_faces": kes_extrap,
                        "max_ratio_vs_test": round(max_r, 4), "per_panel": per_panel_kes,
                    }
                else:
                    kes_chk = check_stretch_against_kes(axial, next(iter(panel_fabrics.values())))
                    grain_report["kes_check"] = kes_chk
                    kes_extrap = int(kes_chk["extrapolated_faces"])
        except ValueError:
            grain_report = None
    q_warns = []
    if clipped_v > 10 or clipped_f > 15:
        q_warns.append("Body penetration detected (%d verts, %d face centers)" % (clipped_v, clipped_f))
    if p95 > 1.35:
        q_warns.append("Elevated cloth p95 stretch ratio (%.2f)" % p95)
    for us in seam_audit["unclosed_seams"]:
        q_warns.append("Open active seam %r (max %.1f mm)" % (us["id"], us["max_gap_mm"]))
    if not drv["settled"] and n_f >= 12:
        q_warns.append("Cloth did not settle to rest (max_frame_disp=%.2f mm)" % drv["max_frame_disp_mm"])
    if damage["spikes"]["spike_count"] > 0:
        q_warns.append("Detected %d mesh spike(s) (max %.1f mm)" % (damage["spikes"]["spike_count"], damage["spikes"]["max_spike_mm"]))
    if solver_cross["crossing_count"] > 0:
        q_warns.append("Solver cloth self-intersections detected (%d pairs)" % solver_cross["crossing_count"])
    if display_cross is not None and display_cross["crossing_count"] > 0:
        q_warns.append("Displayed/subdivided surface self-intersections detected (%d pairs)" % display_cross["crossing_count"])
    if kes_extrap > 0:
        q_warns.append("Cloth stretch extrapolated beyond measured KES test range on %d triangles" % kes_extrap)
    st_info = build_drape_status(
        seam_audit["unclosed_seams"], settled=bool(drv["settled"]),
        max_seam_gap_mm=max_seam_gap_mm, crossing_count=int(solver_cross["crossing_count"]),
        spike_count=int(damage["spikes"]["spike_count"]), extra_warnings=q_warns,
    )
    return {
        "name": garment_obj.name, "frames": int(frames), "frames_run": int(drv["frames_run"]),
        "ok": st_info["ok"], "status": st_info["status"], "seams_closed": st_info["seams_closed"],
        "warnings": st_info["warnings"], "settled": bool(drv["settled"]),
        "max_frame_disp_mm": float(drv["max_frame_disp_mm"]),
        "rms_frame_disp_mm": float(drv["rms_frame_disp_mm"]),
        "compute_backend": last_st.get("compute_backend", "CPU"), "device_name": last_st.get("device_name", "CPU"),
        "step_ms": float(last_st.get("step_ms", 0.0)), "dat_truncations": total_dat,
        "max_stretch_ratio": float(last_st.get("max_stretch_ratio", 1.0)),
        "p95_stretch_ratio": p95, "body_clipped_verts": clipped_v, "body_clipped_faces": clipped_f,
        "max_seam_gap_mm": max_gap_mm, "unclosed_seams": seam_audit["unclosed_seams"],
        "seam_audit": seam_audit, "weld_result": weld_res, "damage_report": damage,
        "thicken_collision_only": bool(thicken_collision_only),
        "panel_count": len(ctx["panel_names"]), "stitch_pair_count": int(len(ctx["stitches"])),
        "puckered_verts": len(ctx["puck_map"]),
        "solver_crossings": int(solver_cross["crossing_count"]),
        "display_crossings": None if display_cross is None else int(display_cross["crossing_count"]),
        "grain_stretch": grain_report,
        "kes_extrapolated_faces": kes_extrap,
        "quality": {
            "ok": len(q_warns) == 0, "warnings": q_warns, "max_seam_gap_mm": max_gap_mm,
            "unclosed_seams": seam_audit["unclosed_seams"], "settled": bool(drv["settled"]),
            "p95_stretch_ratio": p95,
        },
    }
