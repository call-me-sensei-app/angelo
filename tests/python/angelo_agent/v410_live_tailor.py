# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender fixtures for tailor."""

import suite_isolation  # noqa: F401

import bmesh
import bpy
import json
import numpy as np
from angelo_agent import garment_pattern_graph_ops, ipc_physics_ops
from angelo_agent.studios.tailor.finished_view import (
    build_finished_view, inspect_finished_view, remove_finished_view,
)
from v410_live_fixture import (
    _LiveCtx, _clear_scene, _count_mesh_islands, _make_closed_box, _make_grid_mesh,
)


def verify_tailor(report):
    from types import SimpleNamespace as _SNS
    # =========================================================================
    # TRACK 2: Tailor Craft, Seam Allowances, 0 deg Fold, Layered Dressing & Blender 5.3 Finished View
    # =========================================================================
    _clear_scene()
    scene = bpy.context.scene
    layer = bpy.context.view_layer
    ctx = _LiveCtx(scene, layer)

    # 1. Build 2-panel pattern garment with explicit FELLED allowance & 0.0 deg fold check.
    g_obj, g_res = garment_pattern_graph_ops.execute_pattern_graph_op(
        scene, operation="BUILD", name="TailorVest", mesh_resolution_mm=45.0,
        panels=[
            {"id": "front", "outline_mm": [[0, 0], [220, 0], [220, 260], [0, 260]], "placement": "TORSO_FRONT"},
            {"id": "back", "outline_mm": [[0, 0], [220, 0], [220, 260], [0, 260]], "placement": "TORSO_BACK"},
        ],
        seams=[
            {"id": "side_l", "panel_a": "front", "edge_a": [3, 0], "panel_b": "back", "edge_b": [1, 2],
             "seam_kind": "STITCH", "allowance_mode": "FELLED", "allowance_width_mm": 14.0, "seam_fold_deg": 0.0},
        ],
        collection=scene.collection, link_to_collection=True, view_layer=layer,
    )
    assert g_obj is not None and g_res["panel_count"] == 2
    gmeta = json.loads(str(g_obj.data["angelo_garment_pattern"]))
    assert gmeta.get("tailor_seams") and gmeta["tailor_seams"][0]["allowance_mode"] == "FELLED"
    assert gmeta["tailor_seams"][0]["seam_fold_deg"] == 0.0

    # 2. SUGGEST_SEAMS read-only ease matching.
    _o, sug_res = garment_pattern_graph_ops.execute_pattern_graph_op(
        scene, operation="SUGGEST_SEAMS", garment_obj=g_obj, max_ease_pct=35.0, max_gap_m=0.6,
    )
    assert sug_res["suggestion_count"] >= 1

    # 3. Topstitching + Rigid Trim Tack + Seam Allowance physics compilation inside Exact IPC.
    from angelo_agent.studios.tailor.ops import apply_tailor_deformable_op, apply_tailor_procedural_op
    ts_res = apply_tailor_procedural_op(ctx, g_obj, {"parameters": {
        "operation": "TOPSTITCH_ADD", "topstitch_id": "hem_stitch", "topstitch_shorten": 0.05,
    }})
    assert ts_res["edge_count"] > 0
    tk_res = apply_tailor_procedural_op(ctx, g_obj, {"parameters": {
        "operation": "TRIM_TACK_ADD", "tack_id": "btn_1", "tack_kind": "BUTTON", "tack_mass_grams": 12.0,
    }})
    assert tk_res["trim_tack"]["mass_kg"] == 0.012

    pre_sim_co = np.empty(len(g_obj.data.vertices) * 3, dtype=np.float32)
    g_obj.data.vertices.foreach_get("co", pre_sim_co)
    ipc_t = ipc_physics_ops.run_ipc_deformable_simulation(
        g_obj, scene, role="CLOTH", frames=4, bake_mode="APPLY_FRAME", view_layer=layer,
    )
    assert "tailor_physics" in ipc_t and ipc_t["tailor_physics"][g_obj.name]["trim_tacks"] == 1

    # 4. Layered Dressing: START_FROM_FRAME -> drape keeping immutable flat rest -> BACK_TO_FIRST_START (0.000 mm).
    start_co_orig = np.empty(len(g_obj.data.vertices) * 3, dtype=np.float32)
    g_obj.data.vertices.foreach_get("co", start_co_orig)
    # Displace slightly to simulate solved frame, then START_FROM_FRAME
    g_obj.data.vertices.foreach_set("co", (start_co_orig + 0.02).astype(np.float32))
    g_obj.data.update()
    sff = apply_tailor_deformable_op(ctx, g_obj, {"parameters": {"operation": "START_FROM_FRAME"}})
    assert sff["flat_rest_preserved"] is True and sff["first_start_preserved"] is True
    # Run another IPC pass -> separate_flat_rest must be True!
    ipc_layer = ipc_physics_ops.run_ipc_deformable_simulation(
        g_obj, scene, role="CLOTH", frames=3, bake_mode="APPLY_FRAME", view_layer=layer,
    )
    assert ipc_layer["separate_flat_rest"] is True
    # Restore first start pose -> MUST restore true pre-sim Angelo_SimRest (pre_sim_co), NOT already-draped pose!
    bfs = apply_tailor_deformable_op(ctx, g_obj, {"parameters": {"operation": "BACK_TO_FIRST_START"}})
    assert bfs["restored_first_start"] is True
    cur_co = np.empty(len(g_obj.data.vertices) * 3, dtype=np.float32)
    g_obj.data.vertices.foreach_get("co", cur_co)
    assert float(np.max(np.abs(cur_co - pre_sim_co))) < 1e-5

    # 5. CHECK_FIT_SLIDE + HOLD_WAIST against animated body (repeated hold preserves 0.37 weight + live animated tracking!).
    body_cyl = _make_closed_box("BodyTorso", size=0.35, loc=(0.0, 0.0, 0.0))
    layer.update()
    fit = apply_tailor_deformable_op(ctx, g_obj, {"parameters": {"operation": "CHECK_FIT_SLIDE"}}, colliders=[body_cyl])
    assert "will_slide" in fit and "predicted_slide_mm" in fit
    vg_pre = g_obj.vertex_groups.get("angelo_pin") or g_obj.vertex_groups.new(name="angelo_pin")
    vg_pre.add([0], 0.37, "REPLACE")
    hw = apply_tailor_deformable_op(ctx, g_obj, {"parameters": {"operation": "HOLD_WAIST"}}, colliders=[body_cyl])
    assert hw["held_vertices"] > 0
    # Repeat HOLD_WAIST a second time: clear=True MUST still restore the artist's original 0.37 (not 1.0!).
    apply_tailor_deformable_op(ctx, g_obj, {"parameters": {"operation": "HOLD_WAIST"}}, colliders=[body_cyl])
    # Animate body +0.12 m in X across frames 1..4 and run live Exact IPC WITHOUT explicit pin_group (tests 5-tuple unpack + auto-hold!).
    body_cyl.location = (0.0, 0.0, 0.0)
    body_cyl.keyframe_insert(data_path="location", frame=1)
    body_cyl.location = (0.12, 0.0, 0.0)
    body_cyl.keyframe_insert(data_path="location", frame=4)
    g_x0 = float(np.mean([v.co.x for v in g_obj.data.vertices]))
    ipc_hw = ipc_physics_ops.run_ipc_deformable_simulation(
        g_obj, scene, role="CLOTH", frames=4, start_frame=1, bake_mode="APPLY_FRAME", view_layer=layer,
    )
    g_x1 = float(np.mean([v.co.x for v in g_obj.data.vertices]))
    assert g_x1 > g_x0 + 0.02, f"Animated HOLD_WAIST did not pull garment with body: {g_x0:.4f} -> {g_x1:.4f}"
    from angelo_agent.studios.tailor.dressing import hold_waist_to_body
    hw_clr = hold_waist_to_body(g_obj, body_cyl, clear=True)
    assert hw_clr["cleared"] is True and abs(g_obj.vertex_groups["angelo_pin"].weight(0) - 0.37) < 1e-4

    # P1-15: rebinding HOLD_WAIST to a different pin_group_name restores prior pin_group cleanly!
    hold_waist_to_body(g_obj, body_cyl, pin_group_name="angelo_pin", vertex_indices=[0, 1])
    assert abs(g_obj.vertex_groups["angelo_pin"].weight(0) - 1.0) < 1e-4
    hold_waist_to_body(g_obj, body_cyl, pin_group_name="alt_pin", vertex_indices=[2, 3])
    assert abs(g_obj.vertex_groups["angelo_pin"].weight(0) - 0.37) < 1e-4
    hold_waist_to_body(g_obj, body_cyl, clear=True)

    # Round 4 & 5 P1: artist-authored angelo_waist_hold MUST survive BOTH unowned clear AND bind -> clear!
    art_wh = g_obj.vertex_groups.new(name="angelo_waist_hold")
    art_wh.add([0], 0.5, "REPLACE")
    art_wh.add([2], 0.42, "REPLACE")
    hw_unowned = hold_waist_to_body(g_obj, body_cyl, clear=True)
    assert hw_unowned["cleared"] is False and "angelo_waist_hold" in g_obj.vertex_groups
    hold_waist_to_body(g_obj, body_cyl, vertex_indices=[0, 1])
    hw_art_clr = hold_waist_to_body(g_obj, body_cyl, clear=True)
    assert hw_art_clr["cleared"] is True and "angelo_waist_hold" in g_obj.vertex_groups
    assert abs(g_obj.vertex_groups["angelo_waist_hold"].weight(0) - 0.5) < 1e-4
    assert abs(g_obj.vertex_groups["angelo_waist_hold"].weight(2) - 0.42) < 1e-4
    # R6-11: empty ownership metadata "{}" MUST NOT delete artist angelo_waist_hold!
    from angelo_agent.studios.tailor.spec import TAILOR_WAIST_HOLD_PROP
    g_obj.data[TAILOR_WAIST_HOLD_PROP] = "{}"
    hold_waist_to_body(g_obj, body_cyl, clear=True)
    assert "angelo_waist_hold" in g_obj.vertex_groups, "Empty waist metadata must NOT delete artist group!"
    g_obj.vertex_groups.remove(g_obj.vertex_groups["angelo_waist_hold"])

    # R3-NEW-01, Round 4, 5 & R6-05: Shared Blender 5.3 slot (direct, NLA, AND nested NLA meta strip!) + Angelo_Flare!
    from angelo_agent.studios.tailor.dressing import _is_action_slot_shared, _suspend_owned_sim_shape_keys
    sk_obj_a = _make_grid_mesh("SlotSharedA", nx=2, ny=2, sx=0.2, sy=0.2, z=0.2)
    sk_obj_b = _make_grid_mesh("SlotSharedB", nx=2, ny=2, sx=0.2, sy=0.2, z=0.2)
    for so in (sk_obj_a, sk_obj_b):
        so.shape_key_add(name="Basis", from_mix=False)
        so.shape_key_add(name="AngeloSim_F0001", from_mix=False)
    sk_flare = sk_obj_a.shape_key_add(name="Angelo_Flare", from_mix=False)
    sk_flare.value = 0.8
    shared_act = bpy.data.actions.new("SharedSimAction")
    ad_a = sk_obj_a.data.shape_keys.animation_data_create()
    ad_b = sk_obj_b.data.shape_keys.animation_data_create()
    ad_a.action = shared_act
    sk_obj_a.data.shape_keys.key_blocks["AngeloSim_F0001"].value = 1.0
    sk_obj_a.data.shape_keys.key_blocks["AngeloSim_F0001"].keyframe_insert("value", frame=1)
    trk_b = ad_b.nla_tracks.new()
    st_b = trk_b.strips.new("SharedNLA", 1, shared_act)
    if hasattr(st_b, "action_slot") and getattr(ad_a, "action_slot", None) is not None:
        st_b.action_slot = ad_a.action_slot
    slot_shared_h = getattr(getattr(ad_a, "action_slot", None), "handle", None)
    _suspend_owned_sim_shape_keys(sk_obj_a.data.shape_keys)
    from angelo_agent.studios.ipc_refine.backup import iter_action_fcurves
    fcs_shared = iter_action_fcurves(shared_act, slot_handle=slot_shared_h)
    assert len(fcs_shared) >= 1, "NLA-shared same-slot channelbag must preserve FCurves!"
    assert abs(sk_flare.value - 0.8) < 1e-5 and not sk_flare.mute, "Artist key Angelo_Flare must NOT be muted/zeroed!"
    # R6-05: Nested NLA meta strip helper check
    from angelo_agent.studios.tailor.dressing import _iter_nla_strips
    leaf_st = _SNS(action=shared_act, action_slot=ad_a.action_slot, strips=())
    meta_st = _SNS(action=None, strips=(leaf_st,))
    assert leaf_st in list(_iter_nla_strips((meta_st,))), "Nested NLA meta strip scan must recurse into .strips!"
    bpy.data.objects.remove(sk_obj_a, do_unlink=True)
    bpy.data.objects.remove(sk_obj_b, do_unlink=True)
    bpy.data.actions.remove(shared_act)

    # P1-13: add_topstitch_line refuses 0-edge mesh cleanly!
    me_0e = bpy.data.meshes.new("ZeroEdgeMesh")
    me_0e.from_pydata([(0.0, 0.0, 0.0), (0.1, 0.0, 0.0)], [], [])
    o_0e = bpy.data.objects.new("ZeroEdgeObj", me_0e)
    scene.collection.objects.link(o_0e)
    zero_edge_refused = False
    try:
        from angelo_agent.studios.tailor.allowance import add_topstitch_line
        add_topstitch_line(o_0e, [(0, 1)])
    except ValueError:
        zero_edge_refused = True
    assert zero_edge_refused, "Expected explicit ValueError on 0-edge mesh in add_topstitch_line"
    bpy.data.objects.remove(o_0e, do_unlink=True)

    # P1-11: Live Exact IPC opposite signed folds (+60 OUTWARD vs -60 INWARD) produce opposite physical Z bending!
    def _run_signed_fold_probe(name, fold_deg):
        bm_f = bmesh.new()
        vf = [bm_f.verts.new(c) for c in ((0.0, 0.0, 0.0), (0.0, 0.25, 0.0), (-0.20, 0.125, 0.0), (0.20, 0.125, 0.0))]
        bm_f.faces.new((vf[0], vf[1], vf[2]))
        bm_f.faces.new((vf[1], vf[0], vf[3]))
        me_f = bpy.data.meshes.new(name + "_Mesh")
        bm_f.to_mesh(me_f)
        bm_f.free()
        o_f = bpy.data.objects.new(name, me_f)
        scene.collection.objects.link(o_f)
        vg_f = o_f.vertex_groups.new(name="angelo_pin")
        vg_f.add([0, 1], 1.0, "REPLACE")
        o_f.data["angelo_garment_pattern"] = json.dumps({
            "fold_edge_angles": {"0,1": float(np.radians(fold_deg))},
            "fold_edge_weights": {"0,1": 12.0},
        })
        layer.update()
        ipc_physics_ops.run_ipc_deformable_simulation(
            o_f, scene, role="CLOTH", pin_group="angelo_pin", fabric_preset="COTTON_POPLIN",
            stiffness_scale=4.0, frames=6, gravity_z=0.0, has_floor="OFF", bake_mode="APPLY_FRAME", view_layer=layer,
        )
        return float(0.5 * (o_f.data.vertices[2].co.z + o_f.data.vertices[3].co.z))

    z_fold_out = _run_signed_fold_probe("FoldOutward", +60.0)
    z_fold_in = _run_signed_fold_probe("FoldInward", -60.0)
    assert z_fold_out < -0.001 and z_fold_in > 0.001 and abs(z_fold_out + z_fold_in) < 1e-4, (
        f"Expected symmetric opposite physical Z fold response (+60 vs -60 deg), got out={z_fold_out:.5f}, in={z_fold_in:.5f}"
    )

    # Round 4 P1-11: Live Exact IPC cross-seam signed fold across 2 SEPARATE sewn panels with 2 mm gap!
    def _run_cross_seam_fold_probe(name, direction):
        bm_cs = bmesh.new()
        va = [bm_cs.verts.new(c) for c in ((0.0, 0.0, 0.0), (0.0, 0.2, 0.0), (-0.2, 0.1, 0.0))]
        vb = [bm_cs.verts.new(c) for c in ((0.002, 0.0, 0.0), (0.002, 0.2, 0.0), (0.202, 0.1, 0.0))]
        bm_cs.faces.new((va[0], va[1], va[2]))
        bm_cs.faces.new((vb[1], vb[0], vb[2]))
        bm_cs.edges.new((va[0], vb[0]))
        bm_cs.edges.new((va[1], vb[1]))
        me_cs = bpy.data.meshes.new(name + "_Mesh")
        bm_cs.to_mesh(me_cs)
        bm_cs.free()
        o_cs = bpy.data.objects.new(name, me_cs)
        scene.collection.objects.link(o_cs)
        vg_cs = o_cs.vertex_groups.new(name="angelo_pin")
        vg_cs.add([0, 1], 1.0, "REPLACE")
        o_cs.data["angelo_garment_pattern"] = json.dumps({
            "seam_pairs": [[0, 3], [1, 4]],
            "tailor_seams": [{"seam_id": "cs", "seam_verts": [0, 1, 3, 4], "seam_fold_deg": 60.0, "fold_direction": direction, "fold_stiffness_mult": 10.0}],
        })
        layer.update()
        ipc_physics_ops.run_ipc_deformable_simulation(
            o_cs, scene, role="CLOTH", pin_group="angelo_pin", fabric_preset="COTTON_POPLIN",
            frames=12, gravity_z=0.0, has_floor="OFF", bake_mode="APPLY_FRAME", view_layer=layer,
        )
        return float(0.5 * (o_cs.data.vertices[2].co.z + o_cs.data.vertices[5].co.z))

    z_cs_out = _run_cross_seam_fold_probe("CrossSeamOut", "OUTWARD")
    z_cs_in = _run_cross_seam_fold_probe("CrossSeamIn", "INWARD")
    assert z_cs_out < -0.02 and z_cs_in > 0.02 and abs(z_cs_out + z_cs_in) < 0.01, (
        f"Expected opposite physical Z fold across disjoint sewn panels, got OUTWARD={z_cs_out:.5f}, INWARD={z_cs_in:.5f}"
    )

    # Headless Tailor Seam Modal honors auto_suggest_on_exec=False (refuses silent commit!).
    from angelo_agent import garment_tailor_seam_modal
    try:
        garment_tailor_seam_modal.register()
    except ValueError:
        pass
    seam_before = len(json.loads(str(g_obj.data["angelo_garment_pattern"])).get("seam_pairs") or ())
    m_cancel = bpy.ops.angelo.garment_tailor_seam_modal("EXEC_DEFAULT", garment_name=g_obj.name, auto_suggest_on_exec=False)
    assert "CANCELLED" in m_cancel
    seam_after_cancel = len(json.loads(str(g_obj.data["angelo_garment_pattern"])).get("seam_pairs") or ())
    assert seam_after_cancel == seam_before

    # P1-13: TRIM_TACK_ADD rejects out-of-range anchor_tri cleanly without mutating metadata.
    bad_tack_rejected = False
    try:
        apply_tailor_procedural_op(ctx, g_obj, {"parameters": {
            "operation": "TRIM_TACK_ADD", "tack_id": "bad_btn", "tack_anchor_tri": 999999,
        }})
    except ValueError:
        bad_tack_rejected = True
    assert bad_tack_rejected

    # 6. Non-destructive Blender 5.3 GeometryNodeMergePoints Finished View:
    # Construct 3 panels: Panel A and Panel B share 1 authorized closed seam (distance 0.1 mm),
    # while Panel C overlaps Panel A at distance 0.05 mm with NO seam!
    # Finished View MUST weld A+B into 1 island while keeping Panel C strictly separate (total 2 islands!).
    bm = bmesh.new()
    # Panel A (verts 0..3)
    pa = [bm.verts.new(c) for c in ((0.0, 0.0, 0.0), (0.2, 0.0, 0.0), (0.2, 0.2, 0.0), (0.0, 0.2, 0.0))]
    bm.faces.new(pa)
    # Panel B (verts 4..7): touches Panel A along x = 0.2 with 0.1 mm gap -> AUTHORIZED SEAM [(1,4), (2,7)]
    pb = [bm.verts.new(c) for c in ((0.2001, 0.0, 0.0), (0.4, 0.0, 0.0), (0.4, 0.2, 0.0), (0.2001, 0.2, 0.0))]
    bm.faces.new(pb)
    # Panel C (verts 8..11): overlaps Panel A at z = 0.00005 (0.05 mm away!) -> UNSEWN! MUST NOT MERGE!
    pc = [bm.verts.new(c) for c in ((0.0, 0.0, 0.00005), (0.2, 0.0, 0.00005), (0.2, 0.2, 0.00005), (0.0, 0.2, 0.00005))]
    bm.faces.new(pc)
    me_fv = bpy.data.meshes.new("FVTest_Mesh")
    bm.to_mesh(me_fv)
    bm.free()
    fv_obj = bpy.data.objects.new("FVTest", me_fv)
    scene.collection.objects.link(fv_obj)
    # P1-14: include transitive exclusion probe: (1,4) & (4,8) close, but (1,8) explicitly excluded as button!
    fv_obj.data["angelo_garment_pattern"] = json.dumps({
        "seam_pairs": [[1, 4], [2, 7], [4, 8]],
        "button_pairs": [[1, 8]],
    })
    layer.update()
    assert _count_mesh_islands(fv_obj.data) == 3

    fv_build = build_finished_view(fv_obj, smoothness=0, thickness_mm=2.0, seam_lines=False)
    assert fv_build["closed_seam_pairs"] == 2 and fv_build["merged_classes"] == 2
    # P0-10: staged rebuild + rollback restores prior GN node_group, Solidify thickness & material slots!
    from angelo_agent.studios.tailor.spec import FINISHED_VIEW_MOD_NAME, FINISHED_VIEW_SOLIDIFY_NAME
    prev_ng = fv_obj.modifiers[FINISHED_VIEW_MOD_NAME].node_group
    mat_lin = bpy.data.materials.new("TempLining")
    build_finished_view(fv_obj, smoothness=0, thickness_mm=5.0, lining_material=mat_lin.name, seam_lines=False, track_id=lambda _b: None)
    journal = []
    from angelo_agent.studios.tailor.finished_view import install_pending_finished_view_modifiers
    install_pending_finished_view_modifiers(scene, undo_journal=journal, target_objects=[fv_obj])
    assert abs(fv_obj.modifiers[FINISHED_VIEW_SOLIDIFY_NAME].thickness - 0.005) < 1e-5
    assert len(fv_obj.data.materials) == 1
    for fn in reversed(journal):
        fn()
    assert fv_obj.modifiers[FINISHED_VIEW_MOD_NAME].node_group == prev_ng
    assert abs(fv_obj.modifiers[FINISHED_VIEW_SOLIDIFY_NAME].thickness - 0.002) < 1e-5
    assert len(fv_obj.data.materials) == 0

    # Rebuild without thickness to count exact merged vertices/islands via GeometryNodeMergePoints.
    fv_build = build_finished_view(fv_obj, smoothness=0, thickness_mm=0.0, seam_lines=False)
    assert fv_build["closed_seam_pairs"] == 2 and fv_build["merged_classes"] == 2
    layer.update()
    dg = bpy.context.evaluated_depsgraph_get()
    ev_fv = fv_obj.evaluated_get(dg)
    ev_me = ev_fv.to_mesh()
    try:
        eval_verts = len(ev_me.vertices)
        eval_islands = _count_mesh_islands(ev_me)
    finally:
        ev_fv.to_mesh_clear()
    # 12 original verts - 2 merged pairs = 10 verts; 3 islands -> 2 islands (A+B welded, C untouched!)
    assert eval_verts == 10, f"Expected 10 verts after exact seam-ID merge, got {eval_verts}"
    assert eval_islands == 2, f"Expected 2 islands (A+B welded, unsewn C separate), got {eval_islands}"

    # P1-14: Live animated seam opening via Blender 5.3 GeometryNodeFieldAtIndex (ZERO Python handlers!):
    # Open Panel B by +50 mm (> 15 mm closure_tol_m) via a live shape key WITHOUT rebuilding Finished View ->
    # GeometryNodeMergePoints MUST automatically unweld back to 12 verts / 3 islands!
    fv_obj.shape_key_add(name="Basis", from_mix=False)
    sk_open = fv_obj.shape_key_add(name="TearOpenSeam", from_mix=False)
    for vi in (4, 5, 6, 7):
        sk_open.data[vi].co.x += 0.05
    sk_open.value = 1.0
    layer.update()
    dg2 = bpy.context.evaluated_depsgraph_get()
    ev_fv2 = fv_obj.evaluated_get(dg2)
    ev_me2 = ev_fv2.to_mesh()
    try:
        eval_verts_open = len(ev_me2.vertices)
        eval_islands_open = _count_mesh_islands(ev_me2)
    finally:
        ev_fv2.to_mesh_clear()
    assert eval_verts_open == 12, f"Expected live GN closure gate to unweld open seam to 12 verts, got {eval_verts_open}"
    assert eval_islands_open == 3, f"Expected 3 islands when seam opens past closure_tol_m, got {eval_islands_open}"
    sk_open.value = 0.0

    fv_insp = inspect_finished_view(fv_obj)
    assert fv_insp["finished_view_active"] is True
    fv_rem = remove_finished_view(fv_obj)
    assert fv_rem["finished_view_active"] is False and len(fv_obj.modifiers) == 0

    # P0-10: Artist-authored same-name modifier MUST cause explicit refusal on build and remain untouched on remove!
    artist_sol = fv_obj.modifiers.new(FINISHED_VIEW_SOLIDIFY_NAME, "SOLIDIFY")
    artist_sol.thickness = 0.0123
    collision_refused = False
    try:
        build_finished_view(fv_obj, smoothness=0, thickness_mm=2.0)
    except ValueError:
        collision_refused = True
    assert collision_refused, "Expected explicit ValueError on artist-authored Angelo_FinishedView_Thick collision"
    remove_finished_view(fv_obj)
    assert FINISHED_VIEW_SOLIDIFY_NAME in fv_obj.modifiers and abs(fv_obj.modifiers[FINISHED_VIEW_SOLIDIFY_NAME].thickness - 0.0123) < 1e-6
    fv_obj.modifiers.remove(fv_obj.modifiers[FINISHED_VIEW_SOLIDIFY_NAME])

    # P0-10: Artist-authored angelo_fv_plies (including EDGE FLOAT replacing a deleted POINT FLOAT!) MUST refuse & survive remove!
    build_finished_view(fv_obj, smoothness=0, thickness_mm=0.0)
    fv_obj.data.attributes.remove(fv_obj.data.attributes["angelo_fv_plies"])
    fv_obj.data.attributes.new(name="angelo_fv_plies", type="FLOAT", domain="EDGE")
    attr_collision_refused = False
    try:
        build_finished_view(fv_obj, smoothness=0, thickness_mm=0.0)
    except ValueError:
        attr_collision_refused = True
    assert attr_collision_refused, "Expected refusal on artist-authored EDGE FLOAT angelo_fv_plies attribute"
    remove_finished_view(fv_obj)
    assert fv_obj.data.attributes.get("angelo_fv_plies") is not None and fv_obj.data.attributes["angelo_fv_plies"].domain == "EDGE"
    fv_obj.data.attributes.remove(fv_obj.data.attributes["angelo_fv_plies"])

    # Round 5 P0-10: empty metadata "{}" + artist POINT/FLOAT angelo_fv_plies MUST NOT be deleted by remove_finished_view!
    from angelo_agent.studios.tailor.spec import FINISHED_VIEW_META_PROP
    fv_obj.data[FINISHED_VIEW_META_PROP] = "{}"
    art_plies = fv_obj.data.attributes.new(name="angelo_fv_plies", type="FLOAT", domain="POINT")
    art_plies.data.foreach_set("value", [3.0] * len(fv_obj.data.vertices))
    remove_finished_view(fv_obj)
    assert fv_obj.data.attributes.get("angelo_fv_plies") is not None, "Empty meta must NOT delete artist POINT/FLOAT angelo_fv_plies!"
    fv_obj.data.attributes.remove(fv_obj.data.attributes["angelo_fv_plies"])

    # P1-14 & Round 5 P1: order-independent seam authorization for X=0, 30, 31 mm with tol=15 mm MUST ALSO merge (3, 6)!
    from angelo_agent.studios.tailor.finished_view_seams import _compute_authorized_seam_merge_classes
    bm_ord = bmesh.new()
    vo_a = [bm_ord.verts.new(c) for c in ((0.0, 0.0, 0.0), (0.0, 0.1, 0.0), (-0.05, 0.05, 0.0))]
    vo_b = [bm_ord.verts.new(c) for c in ((0.030, 0.0, 0.0), (0.030, 0.1, 0.0), (0.08, 0.05, 0.0))]
    vo_c = [bm_ord.verts.new(c) for c in ((0.031, 0.0, 0.0), (0.031, 0.1, 0.0), (0.09, 0.05, 0.05))]
    bm_ord.faces.new(vo_a); bm_ord.faces.new(vo_b); bm_ord.faces.new(vo_c)
    me_ord = bpy.data.meshes.new("FVOrder_Mesh")
    bm_ord.to_mesh(me_ord); bm_ord.free()
    o_ord = bpy.data.objects.new("FVOrder", me_ord)
    scene.collection.objects.link(o_ord)
    o_ord.data["angelo_garment_pattern"] = json.dumps({"seam_pairs": [[0, 3], [3, 6]]})
    c_fwd = _compute_authorized_seam_merge_classes(o_ord, closure_tol_m=0.015)
    o_ord.data["angelo_garment_pattern"] = json.dumps({"seam_pairs": [[3, 6], [0, 3]]})
    c_rev = _compute_authorized_seam_merge_classes(o_ord, closure_tol_m=0.015)
    assert np.array_equal(c_fwd["merge_sel"], c_rev["merge_sel"]) and np.array_equal(c_fwd["merge_id"], c_rev["merge_id"])
    assert bool(c_fwd["merge_sel"][3]) and bool(c_fwd["merge_sel"][6]) and int(c_fwd["merge_id"][3]) == int(c_fwd["merge_id"][6])
    # Live GN evaluation MUST weld (3, 6) separated by 1 mm -> 9 verts become 8 verts!
    build_finished_view(o_ord, smoothness=0, thickness_mm=0.0, seam_lines=False, closure_tol_m=0.015)
    layer.update()
    ev_ord = o_ord.evaluated_get(bpy.context.evaluated_depsgraph_get())
    ev_ord_me = ev_ord.to_mesh()
    try:
        ord_verts = len(ev_ord_me.vertices)
    finally:
        ev_ord.to_mesh_clear()
    assert ord_verts == 8, f"Expected closed (30, 31 mm) seam to merge 9->8 verts, got {ord_verts}"
    bpy.data.objects.remove(o_ord, do_unlink=True)

    # P1-14: 3-vertex class {0,1,2} starting closed then animated to (0, +10 mm, -10 mm) with tol=15 mm
    # MUST NOT merge verts 1 and 2 (distance 20 mm > 15 mm)!
    bm3 = bmesh.new()
    v3_a = [bm3.verts.new(c) for c in ((0.0, 0.0, 0.0), (0.0, 0.2, 0.0), (-0.1, 0.1, 0.0))]
    v3_b = [bm3.verts.new(c) for c in ((0.004, 0.0, 0.0), (0.004, 0.2, 0.0), (0.1, 0.1, 0.0))]
    v3_c = [bm3.verts.new(c) for c in ((-0.004, 0.0, 0.0), (-0.004, 0.2, 0.0), (0.0, 0.1, 0.1))]
    bm3.faces.new(v3_a)
    bm3.faces.new(v3_b)
    bm3.faces.new(v3_c)
    me3 = bpy.data.meshes.new("FV3Way_Mesh")
    bm3.to_mesh(me3)
    bm3.free()
    o3 = bpy.data.objects.new("FV3Way", me3)
    scene.collection.objects.link(o3)
    o3.data["angelo_garment_pattern"] = json.dumps({"seam_pairs": [[0, 3], [0, 6]]})
    layer.update()
    build_finished_view(o3, smoothness=0, thickness_mm=0.0, seam_lines=False, closure_tol_m=0.015)
    o3.shape_key_add(name="Basis", from_mix=False)
    sk3 = o3.shape_key_add(name="Spread20mm", from_mix=False)
    sk3.data[3].co.x = 0.010
    sk3.data[6].co.x = -0.010
    sk3.value = 1.0
    layer.update()
    ev3 = o3.evaluated_get(bpy.context.evaluated_depsgraph_get())
    ev3_me = ev3.to_mesh()
    try:
        v3_cnt = len(ev3_me.vertices)
    finally:
        ev3.to_mesh_clear()
    assert v3_cnt == 9, f"Expected 3-way class at (0, +10, -10 mm) with 15 mm tol NOT to merge 20 mm pair, got {v3_cnt} verts"
    bpy.data.objects.remove(o3, do_unlink=True)

    report["tracks"]["track2_tailor"] = {
        "suggestions": sug_res["suggestion_count"],
        "felled_allowance_zero_fold_ok": True,
        "layered_flat_rest_ok": True,
        "fv_eval_verts": eval_verts,
        "fv_eval_islands": eval_islands,
    }
