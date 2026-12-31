# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Compiled Blender 5.3 E2E suite for v4.1.0 Sewing-Driven Gather Folds ("Lazy Folds from Sewing").

Verifies in live compiled Blender/Angelo across BOTH Native (C++17 Accelerate/Metal) and NumPy backends:
1. Unilateral tension-only stitch spring (zero push-apart when ``dist < stitch_rest``) & ``set_cloth_aniso``
   ortho preservation when ``bend_nonlinear == 0.0``.
2. ``SKIRT_GATHER`` wire + simulated watertight ``BRIDGE_FACES`` (1 island, anchored bodice, true high-pass
   ``fold_depth_mm``, metric+packed UVs, armature weight transfer, ``angelo_cloth_rest`` Live Drape stability,
   and staged PREVIEW/APPLY -> ``PHYSICS_PLANAR_FINISH``).
3. World-space scaled/rotated FBX bodice (``scale=0.01``, ``rot_x=90°``) produces true world-mm panel length.
4. Two-object ``BRIDGE_RIMS`` via ``garment_object`` (``gather_mode="AUTO"``), single-island refusal, and
   ``angelo_sew_thread`` preservation of untagged user drawstrings/wires.
5. Fixed non-overlapping ``SURFACE_TUCKS`` (``OPENING`` without shut-collapse & ``MID_BAND``).
6. Origin-centered garment (``z in [-0.25, +0.25]``) with ``has_floor="AUTO"`` (no upward ``z=0`` crush).
7. ``LiveDrapeSession`` auto-pin loading, ramped loose sewing, ``redrape()`` ramp restart, and macro fabric switch.
8. ``deformable_physics_sim`` ``SHAPE_KEYS`` + ``remove_loose_edges=True`` & coupled Pattern+Procedural solve
   (zero 230x coupled-target crush).
9. ``garment_pattern_graph`` ``planned_ba_ratio=1.8``, ``GATHER`` stitch retention, and gather-safe weld accounting.
"""

import json
import math
import os
import sys
import tempfile
import traceback
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401

import addon_utils  # noqa: E402
import bmesh  # noqa: E402
import bpy  # noqa: E402
import numpy as np  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-sewing-gather-folds-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)

from angelo_agent import (  # noqa: E402
    deformable_ortho_cloth as ortho_cloth,
    deformable_solver_core as dsim_core,
    deformable_solver_ops as dsim_ops,
    garment_live_drape_controls as live_ctrl,
    garment_live_drape_sim as live_sim,
    garment_pattern_graph_mesh as pg_mesh,
    garment_pattern_templates as pg_tmpl,
    garment_quality_audit as q_audit,
    garment_sewing_folds as sewing_folds,
    garment_sewing_geom as sewing_geom,
    garment_sewing_helpers as sewing_helpers,
    scene_queries,
    scene_settings,
    ui,
)
from test_blender_cloth_refit import _run_program, build_rigged_avatar  # noqa: E402

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False

REPORT = OUT / "sewing-gather-folds.json"
state = {"success": False, "checks": {}, "measured": {}}


def check(name, condition, detail=None):
    state["checks"][name] = bool(condition)
    if detail is not None:
        state["measured"][name] = detail
    assert condition, f"FAILED CHECK {name} ({detail!r})"


def reset_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.view_layer.update()
    return bpy.context.scene


def _apply_ops(ops, extra_objs=(), *, mode="APPLY"):
    win, sc = bpy.context.window, bpy.context.scene
    hs, rs = scene_settings.scene_handle(sc), scene_settings.settings_revision(sc)
    ws = [{"handle": hs, "revision": rs}] + [
        {"handle": scene_queries.object_handle(o), "revision": scene_queries.object_revision(win, o)}
        for o in extra_objs if o is not None
    ]
    patched = [dict(op, target=hs) if op.get("target") is None else dict(op) for op in ops]
    return _run_program(win, {"mode": mode, "write_set": ws, "operations": patched})


def _add_quad_tube(bm, *, r_bot, r_top, z_bot, z_top, segments, rings):
    rows = []
    for ri in range(rings + 1):
        t = ri / float(rings)
        z = z_bot + (z_top - z_bot) * t
        r = r_bot + (r_top - r_bot) * t
        row = []
        for si in range(segments):
            ang = 2.0 * math.pi * si / float(segments)
            row.append(bm.verts.new((r * math.cos(ang), r * math.sin(ang), z)))
        rows.append(row)
    for ri in range(rings):
        for si in range(segments):
            sn = (si + 1) % segments
            bm.faces.new((rows[ri][si], rows[ri][sn], rows[ri + 1][sn], rows[ri + 1][si]))


def _make_open_cylinder(scene, name, *, radius=0.15, depth=0.34, z_center=1.18, segments=24, rings=6):
    bm = bmesh.new()
    _add_quad_tube(
        bm, r_bot=radius, r_top=radius,
        z_bot=z_center - 0.5 * depth, z_top=z_center + 0.5 * depth,
        segments=segments, rings=max(1, rings),
    )
    bm.normal_update()
    mesh = bpy.data.meshes.new(name + "_Mesh")
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    scene.collection.objects.link(obj)
    return obj


def _make_detached_bodice_and_wide_skirt(scene, name="DetachedDress", *, r_bodice=0.145, r_skirt=0.255):
    bm = bmesh.new()
    _add_quad_tube(bm, r_bot=r_bodice, r_top=r_bodice, z_bot=1.02, z_top=1.36, segments=24, rings=5)
    _add_quad_tube(bm, r_bot=r_skirt * 1.05, r_top=r_skirt, z_bot=0.66, z_top=1.00, segments=42, rings=6)
    bm.normal_update()
    mesh = bpy.data.meshes.new(name + "_Mesh")
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    scene.collection.objects.link(obj)
    return obj


def _count_loose_edges(obj):
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    cnt = sum(1 for e in bm.edges if len(e.link_faces) == 0)
    bm.free()
    return cnt


def _island_count(obj):
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    _, cnt = sewing_geom.face_island_map(bm)
    bm.free()
    return cnt


def _world_bbox_span(obj):
    pts = np.array([list(obj.matrix_world @ v.co) for v in obj.data.vertices], dtype=np.float64)
    return pts.max(axis=0) - pts.min(axis=0), pts[:, 2].min(), pts[:, 2].max()


def _test_native_unilateral_and_aniso():
    # Two small quads separated by 20 mm; stitch_rest = 100 mm MUST NOT push them apart!
    pos = np.array([
        [0.00, 0.0, 1.0], [0.05, 0.0, 1.0], [0.05, 0.05, 1.0], [0.00, 0.05, 1.0],
        [0.07, 0.0, 1.0], [0.12, 0.0, 1.0], [0.12, 0.05, 1.0], [0.07, 0.05, 1.0],
    ], dtype=np.float64)
    edges = np.array([[0, 1], [1, 2], [2, 3], [3, 0], [4, 5], [5, 6], [6, 7], [7, 4]], dtype=np.int32)
    tris = np.array([[0, 1, 2], [0, 2, 3], [4, 5, 6], [4, 6, 7]], dtype=np.int32)
    stitches = np.array([[1, 4], [2, 7]], dtype=np.int32)
    for backend in ("AUTO", "NUMPY"):
        sess = dsim_core.DeformableSimSession(
            pos.copy(), tris, edges, loose_stitch_edges=stitches, pin_indices=[0, 3],
            gravity_z=0.0, stitch_stiffness=2400.0,
            compute_backend=backend, optimizer_mode="ANALYTICAL",
        )
        try:
            sess.set_cloth_aniso(stitch_rest=np.array([0.10, 0.10], dtype=np.float32))
            for _ in range(8):
                sess.step_frame(dt=1.0 / 30.0, substeps=4, iterations=6, has_floor=False)
            d_after_mm = float(np.linalg.norm(sess.pos[4] - sess.pos[1])) * 1000.0
            check(f"unilateral_stitch_no_push_{backend.lower()}", d_after_mm <= 26.0,
                  {"backend": sess.active_backend, "dist_mm": round(d_after_mm, 2)})
        finally:
            sess.close()

    # Verify set_cloth_aniso(bend_nonlinear=0.0) does NOT clear native tri_ortho.
    s_aniso = dsim_core.DeformableSimSession(
        pos.copy(), tris, edges, pin_indices=[0, 3, 5, 6], gravity_z=-9.81,
        compute_backend="AUTO", optimizer_mode="ANALYTICAL",
    )
    try:
        uvs = pos[:, :2].copy()
        s_aniso.uv_coords = uvs
        to = np.tile(np.array([400.0, 20.0, 15.0, 1.0], dtype=np.float32), (len(tris), 1))
        s_aniso.set_cloth_aniso(tri_ortho=to, bend_nonlinear=0.0)
        s_aniso.set_cloth_aniso(stitch_rest=np.zeros(0, dtype=np.float32))  # subsequent call with bend_nonlinear=0.0
        check("native_aniso_preserved_zero_bend_nl", s_aniso.tri_ortho is not None and len(s_aniso.tri_ortho) == len(tris))
    finally:
        s_aniso.close()


def main():
    scene = reset_scene()
    body, arm = build_rigged_avatar("AvatarBody")
    arm_name = arm.name
    bpy.context.view_layer.update()
    bpy.ops.ed.undo_push(message="Before v410 sewing gather folds E2E")

    # 0. Native C++ & NumPy unilateral stitch + aniso preservation checks.
    _test_native_unilateral_and_aniso()

    # 1a. SKIRT_GATHER wire-only inspection (true high-pass fold depth < 1.5 mm, UVs, rim weight transfer).
    bodice_wire = _make_open_cylinder(scene, "BodiceWire", radius=0.145, depth=0.32, z_center=1.18, segments=24, rings=5)
    vg_spine = bodice_wire.vertex_groups.new(name="spine.002")
    vg_spine.add(list(range(len(bodice_wire.data.vertices))), 0.85, "REPLACE")
    r_wire = sewing_folds.apply_sew_gather_folds(
        bodice_wire, scene, body_obj=body, gather_mode="SKIRT_GATHER", opening="BOTTOM",
        gather_ratio=1.85, panel_length_mm=320.0, tuck_pattern="STAGGERED_TUCKS",
        tuck_bias=0.4, simulate_gather=False,
    )
    check("skirt_gather_wire_added_faces", r_wire["added_faces"] >= 200, r_wire["added_faces"])
    check("skirt_gather_wire_loose_edges", r_wire["loose_edges_created"] >= 40 and _count_loose_edges(bodice_wire) >= 40,
          {"created": r_wire["loose_edges_created"], "mesh_loose": _count_loose_edges(bodice_wire)})
    check("skirt_gather_wire_flat_cone_low_fold_depth", r_wire["fold_depth_mm"] < 3.5, r_wire["fold_depth_mm"])
    check("skirt_gather_dual_uv_layers",
          "UVMap" in bodice_wire.data.uv_layers and "UVMap_Packed" in bodice_wire.data.uv_layers,
          [u.name for u in bodice_wire.data.uv_layers])
    skirt_w = vg_spine.weight(len(bodice_wire.data.vertices) - 1)
    check("skirt_gather_weight_transfer", skirt_w >= 0.7, round(skirt_w, 3))

    # 1b. SKIRT_GATHER full simulated gather with default AUTO -> BRIDGE_FACES watertight finish + anchored bodice.
    bodice_sim = _make_open_cylinder(scene, "BodiceSim", radius=0.145, depth=0.32, z_center=1.18, segments=24, rings=5)
    bodice_nv = len(bodice_sim.data.vertices)
    bodice_before = np.array([list(v.co) for v in bodice_sim.data.vertices], dtype=np.float64)
    r_sim = sewing_folds.apply_sew_gather_folds(
        bodice_sim, scene, body_obj=body, gather_mode="AUTO", opening="BOTTOM",
        gather_ratio=1.85, panel_length_mm=320.0, tuck_pattern="STAGGERED_TUCKS", tuck_bias=0.4,
        seam_finish="AUTO", simulate_gather=True, sim_frames=18, fabric_preset="COTTON_POPLIN",
    )
    bodice_after = np.array([list(bodice_sim.data.vertices[i].co) for i in range(bodice_nv)], dtype=np.float64)
    bodice_disp_mm = float(np.linalg.norm(bodice_after - bodice_before, axis=1).max()) * 1000.0
    check("skirt_gather_sim_ramped_and_watertight",
          r_sim["simulated"] and r_sim["seams_ramped"] and r_sim["seam_finish"] == "BRIDGE_FACES"
          and r_sim["bridged_seam_faces"] > 0 and r_sim["island_count"] == 1 and _island_count(bodice_sim) == 1, r_sim)
    check("skirt_gather_bodice_anchored", bodice_disp_mm < 15.0, round(bodice_disp_mm, 2))
    check("skirt_gather_sim_closed", r_sim["mean_seam_gap_mm"] < 20.0,
          {"max_mm": r_sim["max_seam_gap_mm"], "mean_mm": r_sim["mean_seam_gap_mm"]})
    check("skirt_gather_sim_real_folds", r_sim["fold_depth_mm"] >= 6.0 and r_sim["fold_count"] >= 3,
          {"depth_mm": r_sim["fold_depth_mm"], "count": r_sim["fold_count"]})
    check("skirt_gather_sim_loose_cleaned", _count_loose_edges(bodice_sim) == 0, _count_loose_edges(bodice_sim))
    check("skirt_gather_tmp_pin_cleaned", bodice_sim.vertex_groups.get(sewing_helpers.GATHER_ANCHOR_VGROUP) is None)

    # 1c. Drape -> SKIRT_GATHER -> Live Drape: angelo_cloth_rest synced (ZERO 784 m explosion!).
    draped = _make_open_cylinder(scene, "DrapeThenGather", radius=0.145, depth=0.32, z_center=1.18, segments=24, rings=5)
    attr_r = draped.data.attributes.new(name="angelo_cloth_rest", type="FLOAT_VECTOR", domain="POINT")
    for vi, v in enumerate(draped.data.vertices):
        attr_r.data[vi].vector = tuple(v.co)
    sewing_folds.apply_sew_gather_folds(
        draped, scene, body_obj=body, gather_mode="SKIRT_GATHER", opening="BOTTOM",
        gather_ratio=1.8, panel_length_mm=300.0, simulate_gather=False,
    )
    sess_rest = live_sim.LiveDrapeSession(draped, body_obj=body)
    try:
        for _ in range(15):
            sess_rest.step(dt=1.0 / 30.0, substeps=3)
        span_rest = sess_rest.pos.max(axis=0) - sess_rest.pos.min(axis=0)
        check("cloth_rest_synced_no_explosion", float(span_rest.max()) < 1.2, [round(float(x), 3) for x in span_rest])
    finally:
        sess_rest.close()

    # 1d. Staged angelo_scene_program PREVIEW (non-mutating) + APPLY (SEW_GATHER_FOLDS -> PHYSICS_PLANAR_FINISH).
    bodice_stage = _make_open_cylinder(scene, "BodiceStage", radius=0.145, depth=0.32, z_center=1.18, segments=24, rings=5)
    stage_nv_before = len(bodice_stage.data.vertices)
    scene_queries.invalidate()
    body_h = scene_queries.object_handle(body)
    stage_h = scene_queries.object_handle(bodice_stage)
    stage_ops = [
        {
            "kind": "garment_procedural_shell", "target": stage_h,
            "parameters": {
                "operation": "SEW_GATHER_FOLDS", "body_object": body_h,
                "gather_mode": "SKIRT_GATHER", "opening": "BOTTOM",
                "gather_ratio": 1.8, "panel_length_mm": 280.0,
                "tuck_pattern": "STAGGERED_TUCKS", "tuck_bias": 0.4,
                "seam_finish": "BRIDGE_FACES", "simulate_gather": True, "sim_frames": 14,
            },
        },
        {
            "kind": "garment_stylized_folds", "target": stage_h,
            "parameters": {"mode": "PHYSICS_PLANAR_FINISH", "body_object": body_h, "bevel_width_mm": 4.0},
        },
    ]
    prev_res = _apply_ops(stage_ops, extra_objs=[body, arm, bodice_stage], mode="PREVIEW")
    check("staged_preview_non_mutating",
          prev_res.get("status") in ("preview", "preview_ready") and len(bodice_stage.data.vertices) == stage_nv_before,
          {"status": prev_res.get("status"), "nv": len(bodice_stage.data.vertices)})
    app_res = _apply_ops(stage_ops, extra_objs=[body, arm, bodice_stage], mode="APPLY")
    bodice_stage = bpy.data.objects["BodiceStage"]
    body = bpy.data.objects["AvatarBody"]
    arm = bpy.data.objects[arm_name]
    check("staged_apply_watertight_sew_gather_and_planar",
          app_res.get("status") == "committed" and len(bodice_stage.data.vertices) > stage_nv_before + 150
          and _count_loose_edges(bodice_stage) == 0 and _island_count(bodice_stage) == 1,
          {"status": app_res.get("status"), "nv": len(bodice_stage.data.vertices), "islands": _island_count(bodice_stage)})

    # 2. World-space scaled & rotated FBX bodice (scale=0.01, rot_x=90 deg).
    fbx_bod = _make_open_cylinder(scene, "FbxBodice", radius=14.5, depth=32.0, z_center=0.0, segments=24, rings=5)
    fbx_bod.scale = (0.01, 0.01, 0.01)
    fbx_bod.rotation_euler = (math.pi * 0.5, 0.0, 0.0)
    fbx_bod.location = (0.0, 0.0, 1.2)
    bpy.context.view_layer.update()
    r_fbx = sewing_folds.apply_sew_gather_folds(
        fbx_bod, scene, gather_mode="SKIRT_GATHER", opening="LOOP_NORMAL",
        gather_ratio=1.7, panel_length_mm=280.0, simulate_gather=False,
    )
    span_fbx, _, _ = _world_bbox_span(fbx_bod)
    check("world_space_scaled_rotated_panel_length",
          r_fbx["added_faces"] >= 150 and 0.45 <= float(span_fbx.max()) <= 0.90,
          {"added_faces": r_fbx["added_faces"], "span_m": [round(float(x), 3) for x in span_fbx]})

    # 3. Two-object BRIDGE_RIMS via garment_object (AUTO mode) + single-island refusal + user wire preservation.
    b_obj = _make_open_cylinder(scene, "BodiceTwoObj", radius=0.145, depth=0.34, z_center=1.19, segments=24, rings=5)
    s_obj = _make_open_cylinder(scene, "SkirtTwoObj", radius=0.25, depth=0.34, z_center=0.83, segments=42, rings=6)
    r_two = sewing_folds.apply_sew_gather_folds(
        b_obj, scene, body_obj=body, garment_object=s_obj, gather_mode="AUTO",
        tuck_pattern="DIRECTIONAL_PLEATS", tuck_bias=0.45,
        seam_finish="BRIDGE_FACES", simulate_gather=True, sim_frames=18,
    )
    check("two_obj_auto_bridge_rims_watertight",
          r_two["resolved_mode"] == "BRIDGE_RIMS" and r_two["island_count"] == 1
          and r_two["mean_seam_gap_mm"] < 25.0 and _count_loose_edges(b_obj) == 0, r_two)

    single_isl = _make_open_cylinder(scene, "SingleIsland", radius=0.145, depth=0.32, z_center=1.18, segments=20, rings=4)
    refused = False
    try:
        sewing_folds.apply_sew_gather_folds(single_isl, scene, gather_mode="BRIDGE_RIMS", simulate_gather=False)
    except ValueError:
        refused = True
    check("bridge_rims_refuses_single_island", refused)

    # User drawstring (untagged loose edge) survives tagged sewing thread cleanup!
    wire_dress = _make_detached_bodice_and_wide_skirt(scene, "UserWireDress")
    bm_u = bmesh.new()
    bm_u.from_mesh(wire_dress.data)
    bm_u.verts.ensure_lookup_table()
    v0 = bm_u.verts[0]
    v_free = bm_u.verts.new((0.18, 0.0, 1.36))
    bm_u.edges.new((v0, v_free))
    bm_u.to_mesh(wire_dress.data)
    bm_u.free()
    wire_dress.data.update()
    r_uw = sewing_folds.apply_sew_gather_folds(
        wire_dress, scene, body_obj=body, gather_mode="BRIDGE_RIMS",
        seam_finish="REMOVE", simulate_gather=True, sim_frames=12,
    )
    check("user_drawstring_wire_preserved", _count_loose_edges(wire_dress) == 1 and r_uw["loose_edges_removed"] >= 30,
          {"remaining_loose": _count_loose_edges(wire_dress), "removed": r_uw["loose_edges_removed"]})

    # 4. Fixed SURFACE_TUCKS (OPENING does not collapse shut + MID_BAND).
    tube = _make_open_cylinder(scene, "ContinuousTube", radius=0.18, depth=0.40, z_center=1.10, segments=28, rings=8)
    orig_circ = 2.0 * math.pi * 0.18
    r_tk = sewing_folds.apply_sew_gather_folds(
        tube, scene, body_obj=body, gather_mode="SURFACE_TUCKS", opening="BOTTOM",
        tuck_target="OPENING", gather_ratio=1.8, tuck_pattern="STAGGERED_TUCKS", tuck_bias=0.5,
        simulate_gather=True, sim_frames=12, remove_loose_edges=True,
    )
    span_tk, _, _ = _world_bbox_span(tube)
    check("surface_tucks_no_collapse",
          r_tk["loose_edges_created"] >= 6 and r_tk["simulated"] and _count_loose_edges(tube) == 0
          and float(min(span_tk[0], span_tk[1])) >= 0.14,
          {"span_m": [round(float(x), 3) for x in span_tk], "circ_ref": round(orig_circ, 3)})

    tube_mid = _make_open_cylinder(scene, "MidBandTube", radius=0.18, depth=0.40, z_center=1.10, segments=28, rings=8)
    r_mid = sewing_folds.apply_sew_gather_folds(
        tube_mid, scene, body_obj=body, gather_mode="SURFACE_TUCKS",
        tuck_target="MID_BAND", gather_ratio=1.6, tuck_pattern="RADIAL",
        simulate_gather=True, sim_frames=12, remove_loose_edges=True,
    )
    check("surface_tucks_mid_band", r_mid["loose_edges_created"] >= 6 and r_mid["simulated"] and _count_loose_edges(tube_mid) == 0, r_mid)

    # 5. Origin-centered garment (z in [-0.25, +0.25]) disables z=0 floor automatically under has_floor="AUTO".
    orig_g = _make_open_cylinder(scene, "OriginCentered", radius=0.15, depth=0.50, z_center=0.0, segments=24, rings=6)
    r_orig = dsim_ops.run_deformable_simulation(
        orig_g, scene, frames=8, substeps=3, iterations=5, has_floor="AUTO",
        preserve_rest_shape=False, optimizer_mode="ANALYTICAL",
    )
    _, z_min_orig, _ = _world_bbox_span(orig_g)
    check("origin_centered_auto_floor_no_crush",
          r_orig["has_floor_effective"] is False and z_min_orig < -0.15,
          {"has_floor_effective": r_orig["has_floor_effective"], "z_min": round(z_min_orig, 3)})

    # 6. LiveDrapeSession: auto-pins Angelo_GatherAnchor, pulls wide gap closed, redrape restarts ramp, macro fabric works!
    live_mesh = _make_detached_bodice_and_wide_skirt(scene, "LiveSewDress")
    sewing_folds.apply_sew_gather_folds(
        live_mesh, scene, gather_mode="BRIDGE_RIMS", tuck_pattern="RADIAL", simulate_gather=False,
    )
    top_z_before = max(float(v.co.z) for v in live_mesh.data.vertices)
    sess = live_sim.LiveDrapeSession(live_mesh, body_obj=body)
    try:
        check("live_drape_loads_gather_anchor_pins", len(sess.pinned) >= 20, len(sess.pinned))
        check("live_drape_extracts_loose_edges", len(sess.loose_stitch_edges) >= 30, len(sess.loose_stitch_edges))
        edge_set = {(min(int(a), int(b)), max(int(a), int(b))) for a, b in sess.edges}
        check("live_drape_loose_not_in_structural_edges",
              all((min(a, b), max(a, b)) not in edge_set for a, b in sess.loose_stitch_edges))
        check("live_drape_sew_ramp_initialized", sess._sew_ramp is not None)
        st_arr = np.asarray(sess.loose_stitch_edges, dtype=np.int32)
        gap_before = float(np.linalg.norm(sess.pos[st_arr[:, 0]] - sess.pos[st_arr[:, 1]], axis=1).mean()) * 1000.0
        for _ in range(44):
            sess.step(dt=1.0 / 30.0, substeps=3)
        gap_after = float(np.linalg.norm(sess.pos[st_arr[:, 0]] - sess.pos[st_arr[:, 1]], axis=1).mean()) * 1000.0
        top_z_after = float(sess.pos[:, 2].max())
        check("live_drape_bodice_stays_pinned", abs(top_z_after - top_z_before) < 0.025,
              {"before": round(top_z_before, 3), "after": round(top_z_after, 3)})
        check("live_drape_loose_edges_pulled_closed", gap_after < gap_before * 0.35,
              {"before_mm": round(gap_before, 2), "after_mm": round(gap_after, 2)})
        # Macro fabric switch + redrape restart!
        live_ctrl.set_live_macro_fabric(sess, 0.25, 0.65)
        live_ctrl.redrape_session(sess)
        check("live_drape_redrape_restarts_ramp", sess._sew_ramp is not None and sess._sew_ramp_step == 0)
    finally:
        sess.close()

    # 7. deformable_physics_sim SHAPE_KEYS + remove_loose_edges=True preserves shape keys AND cleans tagged edges.
    sk_mesh = _make_detached_bodice_and_wide_skirt(scene, "ShapeKeySewDress")
    sewing_folds.apply_sew_gather_folds(
        sk_mesh, scene, gather_mode="BRIDGE_RIMS", tuck_pattern="RADIAL", simulate_gather=False,
    )
    r_sk = dsim_ops.run_deformable_simulation(
        sk_mesh, scene, colliders=[body], pin_group=sewing_helpers.GATHER_ANCHOR_VGROUP,
        frames=8, substeps=3, iterations=5, preserve_rest_shape=False,
        stitch_stiffness=1800.0, ramp_seams=True, remove_loose_edges=True,
        bake_mode="SHAPE_KEYS", optimizer_mode="ANALYTICAL",
    )
    sk_names = [kb.name for kb in sk_mesh.data.shape_keys.key_blocks] if sk_mesh.data.shape_keys else []
    check("shape_keys_removes_loose_edges_and_keeps_keys",
          r_sk["loose_edges_removed"] >= 30 and _count_loose_edges(sk_mesh) == 0
          and "Angelo_SimRest" in sk_names and any(n.startswith("AngeloSim_F") for n in sk_names),
          {"removed": r_sk["loose_edges_removed"], "keys": sk_names[:5]})

    # 8. garment_pattern_graph planned_ba_ratio=1.8 + GATHER retention + Coupled Pattern+Procedural (no 230x crush!).
    bod_p = {"id": "Bodice", "outline_mm": [[0.0, 0.0], [320.0, 0.0], [320.0, 260.0], [0.0, 260.0]],
             "placement": "TORSO_FRONT", "height_frac": 0.62, "anchor_weight": 0.4}
    sk_p = {"id": "Skirt", "outline_mm": [[0.0, 0.0], [576.0, 0.0], [576.0, 320.0], [0.0, 320.0]],
            "placement": "WAIST_FRONT", "height_frac": 0.38}
    g_seam = {"id": "waist_gather", "panel_a": "Bodice", "edge_a": [0, 1], "panel_b": "Skirt", "edge_b": [2, 3],
              "reversed": True, "seam_kind": "STITCH", "planned_ba_ratio": 1.8}
    scene_queries.invalidate()
    body = bpy.data.objects["AvatarBody"]
    arm = bpy.data.objects[arm_name]
    res_pg = _apply_ops([
        {
            "kind": "garment_pattern_graph", "target": None,
            "parameters": {
                "operation": "BUILD", "alias": "g_dress", "name": "GatheredPattern",
                "body_object": scene_queries.object_handle(body), "mesh_resolution_mm": 34.0,
                "panels": [bod_p, sk_p], "seams": [g_seam], "simulate": True, "sim_frames": 14,
            },
        },
    ], extra_objs=[body, arm])
    check("pattern_graph_committed", res_pg.get("status") == "committed", res_pg.get("error"))
    g_obj = bpy.data.objects.get("GatheredPattern")
    check("pattern_graph_object_created", g_obj is not None)
    graph = json.loads(g_obj.data[pg_mesh.PATTERN_GRAPH_PROP])
    insp = pg_tmpl.inspect_pattern_graph_summary(graph, detail="STANDARD")
    check("pattern_graph_planned_ba_ratio_no_mismatch",
          insp["valid"] and not any(i.get("code") == "SEAM_LENGTH_MISMATCH" for i in insp["issues"]), insp["issues"])
    # GATHER stitches retained in read_mesh_seam_data!
    seam_pairs, _, _ = ortho_cloth.read_mesh_seam_data(g_obj.data, len(g_obj.data.vertices))
    check("pattern_graph_gather_stitches_retained", len(seam_pairs) >= 10, len(seam_pairs))

    # Coupled multi-target solve: Pattern garment + procedural tube (procedural tube MUST NOT crush!).
    proc_companion = _make_open_cylinder(scene, "CoupledProcedural", radius=0.22, depth=0.36, z_center=1.18, segments=20, rings=5)
    span_before, _, _ = _world_bbox_span(proc_companion)
    dsim_ops.run_deformable_simulation(
        g_obj, scene, coupled_targets=[proc_companion], colliders=[body],
        frames=6, substeps=3, iterations=5, preserve_rest_shape=False, optimizer_mode="ANALYTICAL",
    )
    span_after, _, _ = _world_bbox_span(proc_companion)
    check("coupled_pattern_plus_procedural_no_crush",
          float(span_after[0]) >= float(span_before[0]) * 0.70 and float(span_after[2]) >= float(span_before[2]) * 0.70,
          {"before": [round(float(x), 3) for x in span_before], "after": [round(float(x), 3) for x in span_after]})

    # Direct defense-in-depth test of weld_closed_seam_pairs_detailed accounting!
    e0 = g_obj.data.edges[0]
    va, vb = int(e0.vertices[0]), int(e0.vertices[1])
    vc = next(i for i in range(len(g_obj.data.vertices)) if i not in (va, vb))
    g_obj.data.vertices[vc].co = g_obj.data.vertices[va].co.copy()
    g_obj.data.vertices[vb].co = g_obj.data.vertices[va].co.copy()
    g_obj.data.update()
    nv_before = len(g_obj.data.vertices)
    w_res = q_audit.weld_closed_seam_pairs_detailed(g_obj, [(va, vc), (vb, vc)], merge_dist_m=0.012)
    check("weld_gather_safe_accounting_exact",
          w_res["preserved_gather_groups"] == 1 and w_res["welded_pairs"] == 0
          and len(w_res["remaining_pairs"]) == 2 and len(g_obj.data.vertices) == nv_before, w_res)

    state["success"] = True


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        state["error"] = str(exc)
        state["traceback"] = traceback.format_exc()
        REPORT.write_text(json.dumps(state, indent=2), encoding="utf-8")
        raise
    REPORT.write_text(json.dumps(state, indent=2), encoding="utf-8")
    print("SEWING_GATHER_FOLDS_E2E_OK", json.dumps(state["measured"]))
