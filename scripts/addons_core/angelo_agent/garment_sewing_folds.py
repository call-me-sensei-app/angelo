# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Sewing-driven gather folds ("lazy folds from sewing") orchestrator and simulation driver.

Pure-Python module-level imports (``NO_NUMPY_OK``); lazy-imports ``numpy``, ``bmesh``, and ``mathutils`` inside
functions so bare host contract/schema tests remain dependency-free across macOS, Windows, and Linux.
"""

import json

from .garment_sewing_builders import (
    align_wide_loop_phase as _align_wide_loop_phase,  # noqa: F401
    build_skirt_gather_geometry as _build_skirt_gather_geometry,
    build_surface_tucks_geometry as _build_surface_tucks_geometry,
    create_sewing_bridges as _create_sewing_bridges,
)
from .garment_sewing_geom import (  # noqa: F401
    bridge_gathered_rims_faces,
    cumulative_loop_arc,
    extract_ordered_boundary_loops,
    face_island_map,
    measure_true_fold_depth_mm,
    merge_second_garment_into_bmesh,
    opening_axis,
    orient_loop_ccw,
    orthonormal_plane,
    resample_closed_loop,
    resolve_auto_gather_mode,
    select_opening_loop,
    select_tuck_ring,
    world_axis_for_loop,
)
from .garment_sewing_helpers import (  # noqa: F401
    GATHER_ANCHOR_VGROUP,
    SEW_REST_ATTR,
    SEW_SCALE_ATTR,
    SEW_THREAD_ATTR,
    apply_coupled_stitch_attrs,
    extract_mesh_sewing_stitches,
    filter_gather_safe_weld_groups,
    finish_deformable_seam_ramp,
    init_live_sew_ramp,
    load_pin_group_indices,
    measure_stitch_gap_mm,
    prepare_deformable_seam_ramp,
    remove_loose_edges_from_object,
    resolve_floor_enabled,
    split_mesh_face_and_loose_edges,
    step_deformable_seam_ramp,
    step_live_sew_ramp,
    sync_cloth_rest_attribute,
)

GATHER_META_PROP = "angelo_gather_sew"
GATHER_VGROUP_NAME = "angelo_gather_panel"


def _setup_gather_pins(garment_obj, panel_vert_ids, tight_rim_ids, *, anchor_pin_mode="ANCHOR_ISLAND", is_tuck=False):
    """Create temporary ``Angelo_GatherAnchor`` pin group protecting the bodice/anchor island without clobbering ``angelo_pin``."""
    mode = str(anchor_pin_mode or "ANCHOR_ISLAND").upper()
    if mode == "NONE":
        return "", False, 0
    existing_pin = garment_obj.vertex_groups.get("angelo_pin")
    if mode == "EXISTING_ONLY":
        cnt = len(load_pin_group_indices(garment_obj, names=("angelo_pin",))) if existing_pin is not None else 0
        return ("angelo_pin" if existing_pin is not None else ""), False, cnt

    nv = len(garment_obj.data.vertices)
    panel_set = set(panel_vert_ids)
    anchor_all = [i for i in range(nv) if i not in panel_set]
    if not anchor_all:
        return ("angelo_pin" if existing_pin is not None else ""), False, 0

    if mode == "TOP_BAND" or is_tuck:
        mw = garment_obj.matrix_world
        zs = [(float((mw @ garment_obj.data.vertices[i].co).z), i) for i in anchor_all]
        zs.sort(reverse=True)
        pin_ids = [i for _, i in zs[:max(4, len(zs) // 4)]]
    else:
        pin_ids = anchor_all

    user_pins = load_pin_group_indices(garment_obj, names=("angelo_pin",))
    all_pins = sorted(set(pin_ids) | set(user_pins))
    vg = garment_obj.vertex_groups.get(GATHER_ANCHOR_VGROUP) or garment_obj.vertex_groups.new(name=GATHER_ANCHOR_VGROUP)
    vg.add(all_pins, 1.0, "REPLACE")
    return GATHER_ANCHOR_VGROUP, True, len(all_pins)


def _snapshot_object_state(obj):
    return obj.data.copy(), [vg.name for vg in obj.vertex_groups]


def _restore_object_state(obj, snapshot):
    import bpy

    orig_mesh, orig_vgs = snapshot
    old_data = obj.data
    obj.data = orig_mesh
    if old_data is not None and old_data != orig_mesh and old_data.users == 0:
        bpy.data.meshes.remove(old_data)
    keep = set(orig_vgs)
    for vg in list(obj.vertex_groups):
        if vg.name not in keep:
            obj.vertex_groups.remove(vg)
    obj.data.update()


def apply_sew_gather_folds(
    garment_obj, scene, *, body_obj=None, garment_object=None, gather_mode="AUTO", opening="BOTTOM",
    tuck_target="OPENING", tuck_vertex_group="", gather_ratio=1.8, panel_length_mm=340.0,
    panel_resolution_mm=None, radial_scale=1.12, iterations=10, tuck_pattern="STAGGERED_TUCKS",
    tuck_bias=0.35, seam_finish="AUTO", anchor_pin_mode="ANCHOR_ISLAND", simulate_gather=True,
    sim_frames=18, stitch_stiffness=1800.0, remove_loose_edges=None, has_floor="AUTO",
    fabric_preset=None, track_id=None, view_layer=None,
):
    """Author world-space sewing-driven gather folds, optionally drape with progressive ramp, and finish seam cleanly."""
    import bmesh
    import bpy

    if garment_obj is None or garment_obj.type != "MESH" or not garment_obj.data.polygons:
        raise ValueError("SEW_GATHER_FOLDS requires a valid MESH garment with faces")

    mode_req = str(gather_mode or "AUTO").upper()
    if mode_req not in ("AUTO", "SKIRT_GATHER", "BRIDGE_RIMS", "SURFACE_TUCKS"):
        raise ValueError("Unsupported gather_mode %r" % (gather_mode,))
    pat_u = str(tuck_pattern or "STAGGERED_TUCKS").upper()
    if pat_u not in ("RADIAL", "STAGGERED_TUCKS", "DIRECTIONAL_PLEATS"):
        raise ValueError("Unsupported tuck_pattern %r" % (tuck_pattern,))
    fin_req = str(seam_finish or "AUTO").upper()
    if fin_req not in ("AUTO", "BRIDGE_FACES", "KEEP_THREADS", "REMOVE"):
        raise ValueError("Unsupported seam_finish %r" % (seam_finish,))

    warnings = []
    req_frames = int(sim_frames)
    eff_frames = max(4, min(120, req_frames))
    if simulate_gather and req_frames != eff_frames:
        warnings.append("sim_frames %d clamped to %d" % (req_frames, eff_frames))

    snapshot = _snapshot_object_state(garment_obj)
    tmp_pin_name, created_tmp_pin = "", False
    try:
        bm = bmesh.new()
        bm.from_mesh(garment_obj.data)
        bm.verts.ensure_lookup_table(); bm.edges.ensure_lookup_table(); bm.faces.ensure_lookup_table()
        orig_nv = len(bm.verts)
        has_sel = any(v.select for v in bm.verts) and not all(v.select for v in bm.verts)
        added_faces = 0
        if garment_object is not None and garment_object != garment_obj:
            _vmap, merged_f = merge_second_garment_into_bmesh(bm, garment_obj, garment_object)
            added_faces += merged_f

        mw = garment_obj.matrix_world
        loops = extract_ordered_boundary_loops(bm, matrix_world=mw)
        mode_u = resolve_auto_gather_mode(
            bm, loops, has_garment_object=(garment_object is not None and garment_object != garment_obj),
            tuck_target=tuck_target, has_selection=has_sel,
        ) if mode_req == "AUTO" else mode_req

        panel_vert_ids, hem_vert_ids, tight_rim_ids, wide_rim_ids, primary_map = [], [], [], [], []
        loop_closed, measured_ratio = True, float(gather_ratio)
        axis_w = opening_axis(opening)
        tight_rim_len_pre = 0.0

        try:
            if mode_u == "SKIRT_GATHER":
                loop = select_opening_loop(loops, opening)
                if loop is None:
                    raise ValueError("SKIRT_GATHER requires an open garment boundary loop at opening %r; use SURFACE_TUCKS on closed meshes" % (opening,))
                (panel_vs, hem_vs, tight_vs, aligned_w, primary_map, loop_closed,
                 skirt_f, loose_created, measured_ratio, axis_w) = _build_skirt_gather_geometry(
                    bm, loop, obj=garment_obj, opening=opening, gather_ratio=gather_ratio,
                    panel_length_m=max(0.03, float(panel_length_mm) * 0.001),
                    panel_resolution_mm=panel_resolution_mm, radial_scale=radial_scale,
                    iterations=max(4, int(iterations)), tuck_pattern=pat_u, tuck_bias=tuck_bias,
                )
                added_faces += skirt_f
                bm.verts.index_update()
                panel_vert_ids = [v.index for v in panel_vs if v.is_valid]
                hem_vert_ids = [v.index for v in hem_vs if v.is_valid]
                tight_rim_ids = [v.index for v in tight_vs if v.is_valid]
                wide_rim_ids = [v.index for v in aligned_w if v.is_valid]
                tight_rim_len_pre = max(loop["circumference"], 1e-5)
            elif mode_u == "BRIDGE_RIMS":
                cross_pairs = [
                    (lp_i, lp_j) for i, lp_i in enumerate(loops) for lp_j in loops[i + 1:]
                    if lp_i["island"] != lp_j["island"]
                ]
                if not cross_pairs:
                    raise ValueError("BRIDGE_RIMS requires two separate mesh islands (join your bodice and skirt or pass the skirt via garment_object)")
                loop_a, loop_b = min(cross_pairs, key=lambda pr: (pr[0]["center_w"] - pr[1]["center_w"]).length)
                lp_t, lp_w = (loop_a, loop_b) if loop_a["circumference"] <= loop_b["circumference"] else (loop_b, loop_a)
                bv = lp_w["center_w"] - lp_t["center_w"]
                axis_w = bv.normalized() if bv.length > 1e-4 else opening_axis(opening)
                measured_ratio = round(lp_w["circumference"] / max(lp_t["circumference"], 1e-5), 3)
                loop_closed = bool(lp_t["closed"] and lp_w["closed"])
                vt = orient_loop_ccw(lp_t["verts"], lp_t["center_w"], axis_w, matrix_world=mw) if lp_t["closed"] else list(lp_t["verts"])
                vw = orient_loop_ccw(lp_w["verts"], lp_w["center_w"], axis_w, matrix_world=mw) if lp_w["closed"] else list(lp_w["verts"])
                loose_created, aligned_w, primary_map = _create_sewing_bridges(
                    bm, vt, vw, closed=loop_closed, tuck_pattern=pat_u, tuck_bias=tuck_bias, matrix_world=mw,
                )
                bm.verts.index_update()
                vert_isl, _ = face_island_map(bm)
                panel_vert_ids = [v.index for v in bm.verts if vert_isl.get(v.index) == lp_w["island"]]
                tight_rim_ids = [v.index for v in vt if v.is_valid]
                wide_rim_ids = [v.index for v in aligned_w if v.is_valid]
                tight_rim_len_pre = max(lp_t["circumference"], 1e-5)
            else:
                ring_vs, loose_created, measured_ratio = _build_surface_tucks_geometry(
                    bm, loops, obj=garment_obj, opening=opening, gather_ratio=gather_ratio,
                    tuck_pattern=pat_u, tuck_bias=tuck_bias, tuck_target=tuck_target, tuck_vertex_group=tuck_vertex_group,
                )
                bm.verts.index_update()
                panel_vert_ids = [v.index for v in ring_vs if v.is_valid]
                tight_rim_ids = list(panel_vert_ids)
                tight_rim_len_pre = max(cumulative_loop_arc(ring_vs, closed=True, matrix_world=mw)[-1], 1e-5)

            bm.normal_update()
            bm.to_mesh(garment_obj.data)
        finally:
            bm.free()

        garment_obj.data.update()
        added_verts = max(0, len(garment_obj.data.vertices) - orig_nv)
        if added_verts > 0:
            sync_cloth_rest_attribute(garment_obj, list(range(orig_nv, len(garment_obj.data.vertices))))
        if panel_vert_ids:
            vg_g = garment_obj.vertex_groups.get(GATHER_VGROUP_NAME) or garment_obj.vertex_groups.new(name=GATHER_VGROUP_NAME)
            vg_g.add(panel_vert_ids, 1.0, "REPLACE")
        if hem_vert_ids:
            if (vg_h := garment_obj.vertex_groups.get("angelo_hem")) is not None:
                garment_obj.vertex_groups.remove(vg_h)
            garment_obj.vertex_groups.new(name="angelo_hem").add(hem_vert_ids, 1.0, "REPLACE")

        tmp_pin_name, created_tmp_pin, pins_created = _setup_gather_pins(
            garment_obj, panel_vert_ids, tight_rim_ids, anchor_pin_mode=anchor_pin_mode, is_tuck=(mode_u == "SURFACE_TUCKS"),
        )

        if fin_req == "AUTO":
            if not simulate_gather or remove_loose_edges is False:
                fin_u = "KEEP_THREADS"
            elif mode_u in ("SKIRT_GATHER", "BRIDGE_RIMS"):
                fin_u = "BRIDGE_FACES"
            else:
                fin_u = "REMOVE"
        else:
            fin_u = fin_req

        sim_meta, loose_removed, bridged_faces = {}, 0, 0
        if simulate_gather and loose_created > 0:
            from .deformable_solver_ops import run_deformable_simulation

            sim_meta = run_deformable_simulation(
                garment_obj, scene, role="CLOTH",
                colliders=([body_obj] if (body_obj is not None and body_obj != garment_obj) else ()),
                pin_group=tmp_pin_name, fabric_preset=fabric_preset or "AUTO",
                frames=eff_frames, substeps=4, iterations=8,
                preserve_rest_shape=False, self_collision=True, enable_dat=True,
                stitch_stiffness=float(stitch_stiffness), ramp_seams=True,
                remove_loose_edges=(fin_u == "REMOVE"), has_floor=has_floor,
                loose_edge_filter="TAGGED_FIRST", bake_mode="APPLY_FRAME",
                compute_backend="AUTO", optimizer_mode="ANALYTICAL",
                track_id=track_id, view_layer=view_layer,
            )
            loose_removed = int(sim_meta.get("loose_edges_removed", 0))
            if fin_u == "BRIDGE_FACES" and tight_rim_ids and wide_rim_ids and primary_map:
                bm_br = bmesh.new()
                bm_br.from_mesh(garment_obj.data)
                bm_br.verts.ensure_lookup_table()
                t_vs = [bm_br.verts[i] for i in tight_rim_ids if 0 <= i < len(bm_br.verts)]
                w_vs = [bm_br.verts[i] for i in wide_rim_ids if 0 <= i < len(bm_br.verts)]
                bridged_faces = bridge_gathered_rims_faces(bm_br, t_vs, w_vs, primary_map, closed=loop_closed)
                if bridged_faces > 0:
                    bm_br.normal_update()
                    bm_br.to_mesh(garment_obj.data)
                    garment_obj.data.update()
                bm_br.free()
                loose_removed = remove_loose_edges_from_object(garment_obj, loose_edge_filter="TAGGED_FIRST")
            if created_tmp_pin and (vg_tmp := garment_obj.vertex_groups.get(tmp_pin_name)) is not None:
                garment_obj.vertex_groups.remove(vg_tmp)
                created_tmp_pin = False
    except Exception:
        _restore_object_state(garment_obj, snapshot)
        raise
    else:
        orig_mesh, _ = snapshot
        if orig_mesh != garment_obj.data and orig_mesh.users == 0:
            bpy.data.meshes.remove(orig_mesh)

    fold_depth_mm, fold_count = measure_true_fold_depth_mm(garment_obj, panel_vert_ids, axis_w)
    bm_chk = bmesh.new()
    bm_chk.from_mesh(garment_obj.data)
    bm_chk.verts.ensure_lookup_table()
    _, island_count = face_island_map(bm_chk)
    achieved_ratio = measured_ratio
    if wide_rim_ids and tight_rim_len_pre > 1e-5:
        w_post = [bm_chk.verts[i] for i in wide_rim_ids if 0 <= i < len(bm_chk.verts)]
        post_len = cumulative_loop_arc(w_post, closed=loop_closed, matrix_world=garment_obj.matrix_world)[-1]
        if post_len > 1e-5:
            achieved_ratio = round(measured_ratio * (tight_rim_len_pre / max(post_len, 1e-5)), 3)
    bm_chk.free()

    max_gap = float(sim_meta.get("max_seam_gap_mm", 0.0))
    mean_gap = float(sim_meta.get("mean_seam_gap_mm", 0.0))
    seam_closed = bool(simulate_gather and max_gap <= 12.0)
    if simulate_gather and not seam_closed:
        warnings.append("Gather seam max gap %.1f mm (> 12 mm); increase sim_frames or stitch_stiffness" % max_gap)
    if simulate_gather and int(sim_meta.get("crossing_edges_final", 0)) > 0:
        warnings.append("Residual cloth self-crossings: %d" % int(sim_meta["crossing_edges_final"]))
    next_actions = (
        ["Edit loose sewing threads or run Live Cloth Drape (angelo.garment_live_drape) to watch & sculpt folds live"]
        if not simulate_gather else
        ["garment_stylized_folds(PHYSICS_PLANAR_FINISH) for stylized planar fold bevels",
         "garment_quad_finalize for game-ready quad normals"]
    )
    out = {
        "gather_mode": mode_req, "resolved_mode": mode_u, "opening": str(opening or "BOTTOM").upper(),
        "tuck_pattern": pat_u, "tuck_target": str(tuck_target or "OPENING").upper(), "seam_finish": fin_u,
        "gather_ratio": round(float(gather_ratio), 3), "measured_gather_ratio": round(float(measured_ratio), 3),
        "achieved_gather_ratio": round(float(achieved_ratio), 3),
        "added_faces": int(added_faces), "added_verts": int(added_verts), "bridged_seam_faces": int(bridged_faces),
        "loose_edges_created": int(loose_created), "loose_edges_removed": int(loose_removed),
        "island_count": int(island_count), "simulated": bool(simulate_gather and loose_created > 0),
        "frames_simulated": int(sim_meta.get("frames", 0)), "seams_ramped": bool(sim_meta.get("seams_ramped", False)),
        "seam_closed": seam_closed, "primary_gap_max_mm": max_gap, "max_seam_gap_mm": max_gap,
        "mean_seam_gap_mm": mean_gap, "fold_depth_mm": float(fold_depth_mm), "fold_count": int(fold_count),
        "crossing_edges_final": int(sim_meta.get("crossing_edges_final", 0)),
        "effective_stitch_stiffness": float(sim_meta.get("effective_stitch_stiffness", stitch_stiffness)),
        "vertex_groups": [vg.name for vg in garment_obj.vertex_groups], "pins_created": int(pins_created),
        "uv_layers": [uv.name for uv in garment_obj.data.uv_layers],
        "compute_backend": str(sim_meta.get("effective_backend", "CPU")) if simulate_gather else "NONE",
        "warnings": warnings, "next_actions": next_actions,
    }
    garment_obj.data[GATHER_META_PROP] = json.dumps(out)
    return out
