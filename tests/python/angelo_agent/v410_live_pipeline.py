# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender fixtures for pipeline."""

import suite_isolation  # noqa: F401

import bpy
import json
from angelo_agent import deformable_solver_ops, garment_pattern_graph_ops
from angelo_agent.studios.tailor.finished_view import (
    build_finished_view, inspect_finished_view, remove_finished_view,
)
from v410_live_fixture import _make_grid_mesh


def verify_pipeline(layer, scene):
    from angelo_agent.studios.ipc_refine.ops import refine_shells_from_animation
    from angelo_agent.studios.ipc_refine.ops import restore_coarse_mesh_op
    # --- TRACK 4: Unified Simulation Pipeline Graph IR, Native AngeloSimNodeTree & Direct Read-Only Executor ---
    from angelo_agent.studios.sim_pipeline.node_tree import (
        sync_ir_to_nodetree, sync_nodetree_to_ir,
    )
    from angelo_agent.studios.sim_pipeline.ops import handle_sim_pipeline_op
    from angelo_agent.studios.sim_pipeline.spec import SIM_TREE_IDNAME
    from angelo_agent.agent_catalog_readonly import execute_read_only_program

    # Verify Finished View active plies/handmade/piping/outward offset/lining material + auto-suspend/rebuild during Refine!
    fv_ref_obj = _make_grid_mesh("FVRefineCombo", nx=4, ny=4, sx=0.5, sy=0.5, z=0.5, pin_row=True)
    m_out_fv = bpy.data.materials.new("FV_OuterMat")
    m_lin_fv = bpy.data.materials.new("FV_LiningMat")
    m_rim_fv = bpy.data.materials.new("FV_RimMat")
    fv_ref_obj.data.materials.append(m_out_fv)
    from angelo_agent.studios.tailor.spec import (
        FINISHED_VIEW_MAT_MOD_NAME, FINISHED_VIEW_MOD_NAME, FINISHED_VIEW_SOLIDIFY_NAME,
    )
    fv_b_res = build_finished_view(
        fv_ref_obj, smoothness=1, thickness_mm=2.5, plies=2, piping_mm=1.2, handmade=0.4,
        lining_material=m_lin_fv.name, edge_material=m_rim_fv.name,
    )
    assert fv_b_res["finished_view_active"] is True
    assert fv_ref_obj.modifiers[FINISHED_VIEW_SOLIDIFY_NAME].offset == 1.0
    assert fv_ref_obj.modifiers.get(FINISHED_VIEW_MAT_MOD_NAME) is not None
    fv_insp_live = inspect_finished_view(fv_ref_obj)
    assert fv_insp_live.get("evaluated_verts", 0) > fv_insp_live["base_verts"]
    # Refinement MUST accept verified Angelo-owned Finished View, suspend & rebuild cleanly!
    deformable_solver_ops.run_deformable_simulation(
        fv_ref_obj, scene, role="CLOTH", pin_group="angelo_pin", solver_mode="IPC_EXACT",
        fabric_preset="SILK_CHIFFON", frames=4, wind_strength=6.0, bake_mode="SHAPE_KEYS", view_layer=layer,
    )
    ref_with_fv = refine_shells_from_animation(fv_ref_obj, max_increase=2.0, contact_gap_mm=1.0)
    assert ref_with_fv["refined"] is True
    assert fv_ref_obj.modifiers.get(FINISHED_VIEW_MOD_NAME) is not None
    # Corrupt backup payload MUST fail BEFORE mutating mesh!
    orig_nv_corrupt = len(fv_ref_obj.data.vertices)
    fv_ref_obj.data["angelo_ipc_coarse_backup_v1"] = "NOT_VALID_BASE64_ZLIB!!!"
    corrupt_blocked = False
    try:
        restore_coarse_mesh_op(fv_ref_obj, force=True)
    except ValueError:
        corrupt_blocked = True
    assert corrupt_blocked and len(fv_ref_obj.data.vertices) == orig_nv_corrupt
    remove_finished_view(fv_ref_obj)
    assert len(fv_ref_obj.data.materials) == 1, "remove_finished_view must clean appended lining/rim materials!"
    bpy.data.objects.remove(fv_ref_obj, do_unlink=True)

    # Native AngeloSimNodeTree bidirectional sync & direct read-only executor test!
    from types import SimpleNamespace as _PipeSNS
    pipe_ctx = _PipeSNS(scene=scene, view_layer=layer, track_id=None, extras={})
    insp_p = handle_sim_pipeline_op(pipe_ctx, {"parameters": {"operation": "INSPECT_PIPELINE"}})
    assert insp_p["validation"]["valid"] is True
    patch_p = handle_sim_pipeline_op(pipe_ctx, {"parameters": {
        "operation": "PATCH_PIPELINE", "sync_node_tree": True,
        "pipeline_patch": {"set_params": {"solve_ipc": {"frames": 18}}},
    }})
    assert patch_p["patched"] is True and patch_p["node_tree_synced"] is True
    nt = bpy.data.node_groups.get("Angelo_Sim_Pipeline")
    assert nt is not None and nt.bl_idname == SIM_TREE_IDNAME and len(nt.nodes) >= 2
    solve_nd = next(n for n in nt.nodes if getattr(n, "angelo_node_id", "") == "solve_ipc")
    solve_nd.p_frames = 22
    synced_ir = sync_nodetree_to_ir(scene, nt)
    assert any(n["id"] == "solve_ipc" and n["params"]["frames"] == 22 for n in synced_ir["nodes"])
    # Direct read-only executor runs INSPECT_PIPELINE, VALIDATE_PIPELINE, PLAN_SIMULATION without staging!
    sc_h = "scn:" + "0" * 32 + ":1"
    ro_win = _PipeSNS(scene=scene, view_layer=layer)
    ro_out = execute_read_only_program(ro_win, {"operations": [
        {"kind": "multiphysics_coupled_sim", "target": sc_h, "parameters": {"operation": "INSPECT_PIPELINE"}},
        {"kind": "multiphysics_coupled_sim", "target": sc_h, "parameters": {"operation": "VALIDATE_PIPELINE"}},
        {"kind": "multiphysics_coupled_sim", "target": sc_h, "parameters": {"operation": "PLAN_SIMULATION"}},
    ]})
    assert ro_out is not None and ro_out["read_only"] is True and ro_out["scene_changed"] is False
    assert len(ro_out["operation_results"]) == 3 and ro_out["operation_results"][1]["result"]["valid"] is True

    # === Re-Audit #1 Live Blender Regressions (P0/P1) ===
    # A. v27_physics_ui GUST curve merge & +Z nozzle placement/aiming (Neon P0-3, Astra P1-06).
    from angelo_agent import v27_physics_ui
    gust_cfg = v27_physics_ui._build_merged_airflow_cfg(scene, {"airflow_preset": "HAIR_DRYER", "airflow_curve_preset": "GUST"})
    assert any(r.get("output_node") == "timing_curve" for r in (gust_cfg.get("recipes") or ())), "GUST curve must bind into recipes!"
    # B. Finished View single-quad exact material assignment (outer=0, lining=1, rim=2; zero cap bleed!) & artist VG protection (Astra P0-04, P1-12).
    sq_me = bpy.data.meshes.new("SingleQuadFV_Mesh")
    sq_me.from_pydata([(0, 0, 0), (0.3, 0, 0), (0.3, 0.3, 0), (0, 0.3, 0)], [], [(0, 1, 2, 3)])
    sq_me.update()
    sq_obj = bpy.data.objects.new("SingleQuadFV", sq_me)
    scene.collection.objects.link(sq_obj)
    m_sq_o = bpy.data.materials.new("SQ_Outer"); m_sq_l = bpy.data.materials.new("SQ_Lining"); m_sq_r = bpy.data.materials.new("SQ_Rim")
    sq_me.materials.append(m_sq_o)
    build_finished_view(sq_obj, smoothness=0, thickness_mm=4.0, plies=1, lining_material=m_sq_l.name, edge_material=m_sq_r.name)
    deps_sq = bpy.context.evaluated_depsgraph_get()
    ev_sq = sq_obj.evaluated_get(deps_sq).to_mesh()
    mat_counts = {}
    for poly in ev_sq.polygons:
        mat_counts[int(poly.material_index)] = mat_counts.get(int(poly.material_index), 0) + 1
    sq_obj.evaluated_get(deps_sq).to_mesh_clear()
    assert mat_counts.get(0) == 1 and mat_counts.get(1) == 1 and mat_counts.get(2) == 4, f"Expected 1 outer, 1 lining, 4 rim faces; got {mat_counts}"
    remove_finished_view(sq_obj)
    # Artist pre-existing _angelo_fv_shell VG MUST cause build_finished_view refusal!
    from angelo_agent.studios.tailor.spec import FV_SHELL_VG
    sq_obj.vertex_groups.new(name=FV_SHELL_VG)
    vg_refused = False
    try:
        build_finished_view(sq_obj, smoothness=0, thickness_mm=4.0, plies=1, lining_material=m_sq_l.name)
    except ValueError:
        vg_refused = True
    assert vg_refused, "Pre-existing artist-owned _angelo_fv_shell VG must refuse build_finished_view!"
    bpy.data.objects.remove(sq_obj, do_unlink=True)

    # C. Seam removal reference counting (Astra P1-09) & garment_tailor_seam_modal refresh + exec (Neon P0-2, Astra P1-08).
    from angelo_agent.studios.tailor.seam_service import apply_seam_canonical, remove_seam_canonical
    from angelo_agent.garment_tailor_seam_modal import ANGELO_OT_garment_tailor_seam_modal
    rc_me = bpy.data.meshes.new("RefCntSeam_Mesh")
    rc_me.from_pydata([(0,0,0),(0.1,0,0),(0.1,0.1,0),(0,0.1,0),(0.12,0,0),(0.22,0,0),(0.22,0.1,0),(0.12,0.1,0)], [], [(0,1,2,3),(4,5,6,7)])
    rc_me.update()
    rc_obj = bpy.data.objects.new("RefCntSeam", rc_me)
    scene.collection.objects.link(rc_obj)
    apply_seam_canonical(rc_obj, seam_pairs=[[1, 4], [2, 7]], seam_id="seam_a")
    apply_seam_canonical(rc_obj, seam_pairs=[[2, 7]], seam_id="seam_b")
    remove_seam_canonical(rc_obj, seam_id="seam_a")
    rem_meta = json.loads(str(rc_obj.data["angelo_garment_pattern"]))
    assert [2, 7] in rem_meta["seam_pairs"] and [1, 4] not in rem_meta["seam_pairs"], "Shared seam pair must survive ref-counted removal!"
    # Re-Audit #2 P1-08: sim_stitches MUST also preserve [2, 7] and reassign its owner to seam_b!
    rem_st = rem_meta.get("sim_stitches") or []
    assert any({int(p[0]), int(p[1])} == {2, 7} for p in rem_st), f"Shared stitch [2,7] stripped from sim_stitches: {rem_st}"
    if rem_meta.get("stitch_seam_ids"):
        assert "seam_b" in rem_meta["stitch_seam_ids"] and "seam_a" not in rem_meta["stitch_seam_ids"], rem_meta["stitch_seam_ids"]
    # Verify modal _refresh_mesh_snapshot AND execute(auto_suggest_on_exec=True) work on real Blender Object!
    class _PickerHarness:
        _world_verts = ANGELO_OT_garment_tailor_seam_modal._world_verts
        _refresh_mesh_snapshot = ANGELO_OT_garment_tailor_seam_modal._refresh_mesh_snapshot
    picker_dummy = _PickerHarness()
    picker_dummy._refresh_mesh_snapshot(rc_obj)
    assert len(picker_dummy._topo_rev) == 16 and len(picker_dummy._sewn_pairs) >= 1
    if not hasattr(bpy.types, "ANGELO_OT_garment_tailor_seam_modal"):
        bpy.utils.register_class(ANGELO_OT_garment_tailor_seam_modal)
    rc_auto_me = bpy.data.meshes.new("AutoExecSeam_Mesh")
    rc_auto_me.from_pydata([(0,0,0),(0.1,0,0),(0.1,0.1,0),(0,0.1,0),(0.11,0,0),(0.21,0,0),(0.21,0.1,0),(0.11,0.1,0)], [], [(0,1,2,3),(4,5,6,7)])
    rc_auto_me.update()
    rc_auto_obj = bpy.data.objects.new("AutoExecSeam", rc_auto_me)
    scene.collection.objects.link(rc_auto_obj)
    res_modal_exec = bpy.ops.angelo.garment_tailor_seam_modal("EXEC_DEFAULT", garment_name=rc_auto_obj.name, auto_suggest_on_exec=True)
    assert "FINISHED" in res_modal_exec, f"Expected FINISHED from auto_suggest_on_exec, got {res_modal_exec}"
    bpy.data.objects.remove(rc_auto_obj, do_unlink=True)
    bpy.data.objects.remove(rc_obj, do_unlink=True)

    # C2. Direct read-only garment_pattern_graph INSPECT works via execute_read_only_program (Astra P1-24).
    ro_pg_obj, _ro_pg_r = garment_pattern_graph_ops.execute_pattern_graph_op(
        scene, operation="BUILD", name="ROInspectGarment", mesh_resolution_mm=60.0,
        panels=[{"id": "front", "outline_mm": [[0, 0], [180, 0], [180, 220], [0, 220]], "placement": "FLAT"}],
    )
    from angelo_agent import scene_queries as _sq
    pg_handle = _sq.object_handle(ro_pg_obj)
    ro_pg_out = execute_read_only_program(ro_win, {"operations": [
        {"kind": "garment_pattern_graph", "target": sc_h, "parameters": {"operation": "INSPECT", "garment_object": pg_handle}},
    ]})
    assert ro_pg_out is not None and ro_pg_out["read_only"] is True and len(ro_pg_out["operation_results"]) == 1
    bpy.data.objects.remove(ro_pg_obj, do_unlink=True)

    # D. Per-scene AngeloSimNodeTree isolation (Astra P1-22) & muted COUPLED_IPC_SOLVE refusal (Astra P1-18).
    from angelo_agent.studios.sim_pipeline.ops import execute_pipeline_graph
    from angelo_agent.studios.sim_pipeline.node_tree import sync_ir_to_nodetree
    sc_b = bpy.data.scenes.new("AngeloSimIsolationSceneB")
    try:
        nt_b = sync_ir_to_nodetree(sc_b)
        assert nt_b.name != nt.name, f"Scene B must get isolated NodeTree, got shared {nt_b.name!r}"
        # Muting COUPLED_IPC_SOLVE must cause execute_pipeline_graph to refuse!
        handle_sim_pipeline_op(_PipeSNS(scene=sc_b, view_layer=sc_b.view_layers[0], track_id=None, extras={}), {"parameters": {
            "operation": "PATCH_PIPELINE", "pipeline_patch": {"update_nodes": [{"id": "solve_ipc", "muted": True}]},
        }})
        muted_refused = False
        try:
            execute_pipeline_graph(sc_b)
        except ValueError:
            muted_refused = True
        assert muted_refused, "Muted COUPLED_IPC_SOLVE must refuse execute_pipeline_graph!"
    finally:
        bpy.data.scenes.remove(sc_b)

    # E. Re-Audit #2 P0-01: Pattern Graph REBUILD preserves authored tailor_mesh_seams!
    pg_rb_obj, _ = garment_pattern_graph_ops.execute_pattern_graph_op(
        scene, operation="BUILD", name="RebuildKeepSeam", mesh_resolution_mm=90.0,
        panels=[
            {"id": "front", "outline_mm": [[0, 0], [180, 0], [180, 200], [0, 200]], "placement": "TORSO_FRONT"},
            {"id": "back", "outline_mm": [[0, 0], [180, 0], [180, 200], [0, 200]], "placement": "TORSO_BACK"},
        ],
    )
    apply_seam_canonical(pg_rb_obj, seam_pairs=[[0, len(pg_rb_obj.data.vertices) - 1]], seam_id="manual_keep_1")
    garment_pattern_graph_ops.execute_pattern_graph_op(scene, operation="EDIT_PANEL", garment_obj=pg_rb_obj, mesh_resolution_mm=90.0)
    pg_after = json.loads(str(pg_rb_obj.data["angelo_pattern_graph"]))
    assert any(s.get("id") == "manual_keep_1" for s in (pg_after.get("tailor_mesh_seams") or ())), f"EDIT_PANEL rebuild stripped tailor_mesh_seams: {pg_after}"
    pm_after = json.loads(str(pg_rb_obj.data["angelo_garment_pattern"]))
    assert "manual_keep_1" in (pm_after.get("tailor_seam_records") or {}), f"EDIT_PANEL rebuild lost tailor_seam_records: {pm_after}"
    bpy.data.objects.remove(pg_rb_obj, do_unlink=True)

    # F. Re-Audit #2 P0-02, P1-15, P1-06 & Copied-Scene Isolation:
    #    1) Copied scene retains angelo_sim_nodetree_name -> sync_ir_to_nodetree MUST allocate a separate tree (never clobber original!).
    sc_copy = scene.copy()
    try:
        orig_nodes_cnt = len(nt.nodes)
        nt_copy = sync_ir_to_nodetree(sc_copy)
        assert nt_copy.name != nt.name, f"Copied scene overwrote original tree {nt.name!r}!"
        assert len(nt.nodes) == orig_nodes_cnt and nt.get("angelo_owner_scene_name") == scene.name
    finally:
        if nt_copy is not None and nt_copy.name != nt.name and bpy.data.node_groups.get(nt_copy.name) is not None:
            bpy.data.node_groups.remove(bpy.data.node_groups[nt_copy.name])
        bpy.data.scenes.remove(sc_copy)

    #    2) Live execute_pipeline_graph: target-specific FINISHED_VIEW + check_fit_slide + transactional QA rollback!
    sc_exec = bpy.data.scenes.new("AngeloSimExecReaudit2")
    try:
        gA_me = bpy.data.meshes.new("PipeGarmentA_Mesh")
        gA_me.from_pydata([(0,0,1.0),(0.2,0,1.0),(0.2,0.2,1.0),(0,0.2,1.0)], [], [(0,1,2,3)])
        gA_me.update()
        gA_obj = bpy.data.objects.new("PipeGarmentA", gA_me)
        gA_obj.data["angelo_garment_pattern"] = json.dumps({"seam_pairs": []})
        sc_exec.collection.objects.link(gA_obj)

        gB_me = bpy.data.meshes.new("PipeGarmentB_Mesh")
        gB_me.from_pydata([(0.5,0,1.0),(0.7,0,1.0),(0.7,0.2,1.0),(0.5,0.2,1.0)], [], [(0,1,2,3)])
        gB_me.update()
        gB_obj = bpy.data.objects.new("PipeGarmentB", gB_me)
        gB_obj.data["angelo_garment_pattern"] = json.dumps({"seam_pairs": []})
        sc_exec.collection.objects.link(gB_obj)

        body_p = bpy.data.meshes.new("PipeBody_Mesh")
        body_p.from_pydata([(-0.1,-0.1,0.5),(0.9,-0.1,0.5),(0.9,0.3,0.5),(-0.1,0.3,0.5),(-0.1,-0.1,0.8),(0.9,-0.1,0.8),(0.9,0.3,0.8),(-0.1,0.3,0.8)], [], [(0,1,2,3),(4,5,6,7),(0,1,5,4),(2,3,7,6),(1,2,6,5),(0,3,7,4)])
        body_p.update()
        body_p_obj = bpy.data.objects.new("PipeBody", body_p)
        sc_exec.collection.objects.link(body_p_obj)

        from angelo_agent.studios.sim_pipeline.ir import write_scene_pipeline_ir
        pipe_ir = {
            "schema_version": 1, "graph_id": "test_exec_r2", "revision": 1,
            "nodes": [
                {"id": "gA", "type": "GARMENT_INPUT", "params": {"object": gA_obj.name}},
                {"id": "gB", "type": "GARMENT_INPUT", "params": {"object": gB_obj.name}},
                {"id": "b1", "type": "BODY_COLLIDER", "params": {"object": body_p_obj.name}},
                {"id": "solve_ipc", "type": "COUPLED_IPC_SOLVE", "params": {"frames": 2, "bake_mode": "APPLY_FRAME", "solver_mode": "IPC_EXACT"}},
                {"id": "qa_gate", "type": "QUALITY_CHECK", "params": {"check_fit_slide": True, "max_crossings": 0, "max_penetrations": 0, "body_object": body_p_obj.name}},
                {"id": "fv_B", "type": "FINISHED_VIEW", "params": {"target_object": gB_obj.name, "smoothness": 0, "thickness_mm": 2.0, "plies": 1, "seam_lines": False}},
            ],
            "links": [
                {"from_node": "gA", "from_socket": "geometry", "to_node": "solve_ipc", "to_socket": "garment"},
                {"from_node": "gB", "from_socket": "geometry", "to_node": "solve_ipc", "to_socket": "garment"},
                {"from_node": "b1", "from_socket": "geometry", "to_node": "solve_ipc", "to_socket": "collider"},
                {"from_node": "solve_ipc", "from_socket": "result", "to_node": "qa_gate", "to_socket": "result"},
                {"from_node": "solve_ipc", "from_socket": "garment_out", "to_node": "fv_B", "to_socket": "garment"},
            ],
        }
        write_scene_pipeline_ir(sc_exec, pipe_ir)
        # First test transactional rollback on QA failure (stubbed WARNING status)!
        pre_gA_z = [round(v.co.z, 5) for v in gA_obj.data.vertices]
        from unittest.mock import patch as _mp2
        from angelo_agent import deformable_solver_ops as _dso
        def _mutating_warn_solver(obj_t, sc_t, **kw_t):
            for v in obj_t.data.vertices:
                v.co.z -= 0.25
            obj_t.data.update()
            return {"status": "WARNING", "frames_simulated": 2, "crossing_edges_final": 0, "ipc_unsolved_steps": 1}
        qa_rolled_back = False
        try:
            with _mp2.object(_dso, "run_deformable_simulation", side_effect=_mutating_warn_solver):
                execute_pipeline_graph(sc_exec, view_layer=sc_exec.view_layers[0])
        except ValueError as exc_qa:
            qa_rolled_back = ("WARNING" in str(exc_qa) or "unsolved" in str(exc_qa))
        assert qa_rolled_back, "WARNING receipt must fail QUALITY_CHECK gate!"
        post_rb_z = [round(v.co.z, 5) for v in gA_obj.data.vertices]
        assert post_rb_z == pre_gA_z, f"Failed QA gate left mutated garment geometry: {pre_gA_z} -> {post_rb_z}"
        assert not gB_obj.modifiers, "Failed QA gate must NOT install Finished View!"

        # Now run live execute_pipeline_graph (with check_fit_slide=True + target-specific fv_B)!
        exec_ok = execute_pipeline_graph(sc_exec, view_layer=sc_exec.view_layers[0])
        assert "fit_report" in exec_ok["metrics"], f"check_fit_slide did not populate fit_report: {exec_ok['metrics']}"
        assert len(gB_obj.modifiers) > 0 and len(gA_obj.modifiers) == 0, (
            f"Target-specific FINISHED_VIEW must apply ONLY to GarmentB (A={len(gA_obj.modifiers)}, B={len(gB_obj.modifiers)})"
        )
    finally:
        bpy.data.scenes.remove(sc_exec)

    # G. Re-Audit #2 P1-06: v300_commit_hooks Flow View clear & AngeloSimNodeTree rollback!
    sc_rb2 = bpy.data.scenes.new("AngeloCommitHooksRB2")
    try:
        from angelo_agent import v300_commit_hooks as _v300_ch
        fv_me = bpy.data.meshes.new("Angelo_FlowView_RBTest_Mesh")
        fv_me.from_pydata([(0,0,0),(1,0,0),(0,1,0)], [], [(0,1,2)])
        fv_obj = bpy.data.objects.new("Angelo_FlowView_RBTest", fv_me)
        fv_obj["angelo_flow_view"] = "STREAMLINES"
        sc_rb2.collection.objects.link(fv_obj)
        nt_rb0 = sync_ir_to_nodetree(sc_rb2)
        orig_nt_cnt = len(nt_rb0.nodes)
        patched_ir_rb = {
            "schema_version": 1, "graph_id": "rb_pipe", "revision": 2,
            "nodes": [{"id": "solve_ipc", "type": "COUPLED_IPC_SOLVE"}], "links": [],
        }
        j_rb2 = []
        st_rb2 = _PipeSNS(
            extras={
                "v300_flow_view_clear": True,
                "v300_scene_prop_syncs": [("angelo_sim_pipeline_v1", json.dumps(patched_ir_rb))],
                "v300_sim_pipeline_sync": True,
            },
            originals={}, context=_PipeSNS(aliases={}),
        )
        _v300_ch.apply(st_rb2, sc_rb2, undo_journal=j_rb2)
        assert fv_obj.name not in sc_rb2.objects, "Flow View object should be unlinked before rollback"
        assert len(nt_rb0.nodes) == 1, "Node tree should reflect patched 1-node IR before rollback"
        for rb_fn in reversed(j_rb2):
            rb_fn()
        assert fv_obj.name in sc_rb2.objects, "Rollback must re-link cleared Flow View object!"
        assert len(nt_rb0.nodes) == orig_nt_cnt, f"Rollback must restore original NodeTree ({len(nt_rb0.nodes)} != {orig_nt_cnt})!"
    finally:
        bpy.data.scenes.remove(sc_rb2)
    return _mutating_warn_solver, nt
