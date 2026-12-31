# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender fixtures for groom rollback."""

import suite_isolation  # noqa: F401

import bpy
import json
import numpy as np
import tempfile
from pathlib import Path


def verify_groom_rollback(sc_r3):
    from types import SimpleNamespace as _PipeSNS
    from angelo_agent import v27_physics_ui as _v27_ui
    from angelo_agent.studios.tailor.seam_service import apply_seam_canonical
    from angelo_agent.studios.tailor.seam_service import remove_seam_canonical
    from angelo_agent.studios.sim_pipeline.executor_rollback import restore_garment_snapshot
    from angelo_agent.studios.sim_pipeline.executor_rollback import restore_hair_snapshot
    from angelo_agent.studios.sim_pipeline.executor_rollback import snapshot_garment_state
    from angelo_agent.studios.sim_pipeline.executor_rollback import snapshot_hair_state
    # L2 (Astra P1-04 + Neon P2-02 + Astra P2-03): Legacy CURVE rebake rollback restores Action FCurves,
    #    shape-key drivers, AND extended slider range [-1, 3] value 2.0 without clamping!
    cd_l2 = bpy.data.curves.new("CurveL2", "CURVE")
    sp_l2 = cd_l2.splines.new("POLY")
    sp_l2.points.add(1)
    sp_l2.points[0].co = (0.0, 0.0, 0.0, 1.0); sp_l2.points[1].co = (0.0, 0.0, 0.2, 1.0)
    co_l2 = bpy.data.objects.new("CurveL2_Obj", cd_l2)
    sc_r3.collection.objects.link(co_l2)
    co_l2.shape_key_add(name="Basis", from_mix=False)
    sk_l2_f1 = co_l2.shape_key_add(name="AngeloCosserat_F0001", from_mix=False)
    sk_l2_f1.slider_min = -1.0; sk_l2_f1.slider_max = 3.0; sk_l2_f1.value = 2.0
    sk_l2_f1.keyframe_insert(data_path="value", frame=1)
    # Author frame-1 value to 0.35 on the action, plus attach a driver on a second key!
    from angelo_agent.studios.ipc_refine.anim_backup import iter_action_fcurves
    sk_l2_act = co_l2.data.shape_keys.animation_data.action
    for fc_l2 in iter_action_fcurves(sk_l2_act):
        if "AngeloCosserat_F0001" in fc_l2.data_path:
            fc_l2.keyframe_points[0].co[1] = 0.35
            fc_l2.update()
    sk_l2_drv = co_l2.shape_key_add(name="AngeloCosserat_F0002", from_mix=False)
    fc_d_l2 = sk_l2_drv.driver_add("value")
    fc_d_l2.driver.expression = "0.42"
    sn_l2 = snapshot_hair_state(co_l2)
    # Mutate in-place like a failed rebake: remove both keys (destroying driver) & overwrite action frame 1 to 1.0!
    co_l2.shape_key_remove(sk_l2_drv)
    co_l2.shape_key_remove(sk_l2_f1)
    sk_new_f1 = co_l2.shape_key_add(name="AngeloCosserat_F0001", from_mix=False)
    sk_new_f1.value = 1.0
    sk_new_f1.keyframe_insert(data_path="value", frame=1)
    restore_hair_snapshot(sn_l2)
    kb_rest_f1 = co_l2.data.shape_keys.key_blocks["AngeloCosserat_F0001"]
    assert abs(kb_rest_f1.slider_min - (-1.0)) < 1e-5 and abs(kb_rest_f1.slider_max - 3.0) < 1e-5 and abs(kb_rest_f1.value - 2.0) < 1e-5, (
        f"Extended slider value clamped: min={kb_rest_f1.slider_min} max={kb_rest_f1.slider_max} val={kb_rest_f1.value}"
    )
    rest_fcs = [fc for fc in iter_action_fcurves(co_l2.data.shape_keys.animation_data.action) if "AngeloCosserat_F0001" in fc.data_path]
    assert rest_fcs and abs(float(rest_fcs[0].keyframe_points[0].co[1]) - 0.35) < 1e-5, "Rebake-mutated FCurve not restored to 0.35!"
    rest_drvs = [d for d in co_l2.data.shape_keys.animation_data.drivers if "AngeloCosserat_F0002" in d.data_path]
    assert rest_drvs and rest_drvs[0].driver.expression == "0.42", "Removed shape-key driver not restored!"

    # L3 (Astra P1-06): Fresh mesh tests ALL 3 zipper-weld sequences (missing stitch_kinds, A STITCH->ZIPPER, A STITCH->B ZIPPER->A STITCH)!
    from angelo_agent.studios.tailor.finished_view_seams import _compute_authorized_seam_merge_classes
    me_l3 = bpy.data.meshes.new("SeamL3_Mesh")
    me_l3.from_pydata([(0, 0, 0), (0, 0.1, 0), (0.001, 0, 0), (0.001, 0.1, 0), (-0.1, 0.05, 0), (0.15, 0.05, 0)], [], [[0, 1, 4], [2, 3, 5]])
    o_l3 = bpy.data.objects.new("SeamL3_Obj", me_l3)
    sc_r3.collection.objects.link(o_l3)
    # Case 1: Missing stitch_kinds array -> A STITCH then A ZIPPER -> 0 merge classes!
    me_l3["angelo_garment_pattern"] = json.dumps({"seam_pairs": [], "sim_stitches": []})
    apply_seam_canonical(o_l3, seam_id="front_a", seam_pairs=[[0, 2], [1, 3]], seam_kind="STITCH")
    assert _compute_authorized_seam_merge_classes(o_l3)["merged_classes"] == 2
    apply_seam_canonical(o_l3, seam_id="front_a", seam_pairs=[[0, 2], [1, 3]], seam_kind="ZIPPER")
    assert _compute_authorized_seam_merge_classes(o_l3)["merged_classes"] == 0, "Missing-array STITCH->ZIPPER remained weldable!"
    # Case 2: Overlapping A STITCH -> B ZIPPER -> A STITCH -> B's ZIPPER stays protected (0 merge classes)!
    me_l3["angelo_garment_pattern"] = json.dumps({"seam_pairs": [], "seam_pair_ids": [], "sim_stitches": [], "stitch_seam_ids": [], "stitch_kinds": []})
    apply_seam_canonical(o_l3, seam_id="ov_a", seam_pairs=[[0, 2], [1, 3]], seam_kind="STITCH")
    apply_seam_canonical(o_l3, seam_id="ov_b", seam_pairs=[[0, 2], [1, 3]], seam_kind="ZIPPER")
    apply_seam_canonical(o_l3, seam_id="ov_a", seam_pairs=[[0, 2], [1, 3]], seam_kind="STITCH")
    mk_l3 = json.loads(str(me_l3["angelo_garment_pattern"]))
    assert all(k == "ZIPPER" for k in mk_l3["stitch_kinds"]), f"Overlapping A STITCH clobbered B ZIPPER: {mk_l3}"
    assert _compute_authorized_seam_merge_classes(o_l3)["merged_classes"] == 0, "Active overlapping ZIPPER remained weldable!"

    # L4 (Neon P2-01 / P2-02 / Astra P2-06): Place Nozzle force_bind_obj binds ONLY the placed nozzle (NOT unrelated free nozzles!) under _no_default_nozzle=True!
    sc_r3["angelo_airflow_recipe_v1"] = json.dumps({"airflow": {"enabled": True, "nozzles": [], "_no_default_nozzle": True}})
    o_free_l4 = bpy.data.objects.new("OtherFree_L4", None)
    o_free_l4["angelo_airflow_nozzle_v1"] = True; o_free_l4["angelo_nozzle_radius_m"] = 0.22
    sc_r3.collection.objects.link(o_free_l4)
    o_new_nz = bpy.data.objects.new("PlacedAfterClear_L4", None)
    o_new_nz["angelo_airflow_nozzle_v1"] = True; o_new_nz["angelo_nozzle_radius_m"] = 0.22
    sc_r3.collection.objects.link(o_new_nz)
    cfg_l4 = _v27_ui._build_merged_airflow_cfg(sc_r3, {"airflow_preset": "HAIR_DRYER"}, force_bind_obj=o_new_nz.name)
    bound_l4 = {nz.get("object") for nz in (cfg_l4.get("nozzles") or ())}
    assert o_new_nz.name in bound_l4 and o_free_l4.name not in bound_l4, f"force_bind_obj leaked unrelated nozzle: {bound_l4}"

    # L5 (Astra P1-03 + Neon P2-01): Live CONFIGURE preserves purged_foreign_cache_paths & disconnected_nozzle_objects!
    from angelo_agent.studios.airflow.ops import handle_multiphysics_airflow_op
    from angelo_agent.studios.sim_pipeline.ops import sync_ir_airflow_to_scene
    sc_r3["angelo_airflow_recipe_v1"] = json.dumps({
        "doc_path": "/docA_live.blend", "airflow": {"enabled": True, "cache_path": "/work/A_live.agaf"},
        "purged_foreign_cache_paths": ["/work/A_live.agaf"], "disconnected_nozzle_objects": ["JetA_K5"],
    })
    handle_multiphysics_airflow_op(
        _PipeSNS(scene=sc_r3, collection=sc_r3.collection, track_id=None, extras={}),
        {"parameters": {"operation": "CONFIGURE", "airflow": {"enabled": True, "cache_path": "/work/B_live.agaf"}}},
    )
    blob_l5 = json.loads(str(sc_r3["angelo_airflow_recipe_v1"]))
    assert "/work/A_live.agaf" in (blob_l5.get("purged_foreign_cache_paths") or ()), f"CONFIGURE wiped purge history: {blob_l5}"
    assert "JetA_K5" in (blob_l5.get("disconnected_nozzle_objects") or ()), f"CONFIGURE wiped disconnected nozzles: {blob_l5}"
    sync_ir_airflow_to_scene(sc_r3, {
        "schema_version": 1, "graph_id": "l5_stale", "revision": 12,
        "nodes": [
            {"id": "solve_ipc", "type": "COUPLED_IPC_SOLVE"},
            {"id": "air_domain", "type": "AIR_DOMAIN", "params": {"enabled": True, "cache_path": "/work/A_live.agaf"}},
        ],
        "links": [{"from_node": "air_domain", "from_socket": "airflow", "to_node": "solve_ipc", "to_socket": "airflow"}],
    })
    assert json.loads(str(sc_r3["angelo_airflow_recipe_v1"]))["airflow"].get("cache_path") is None, "Stale graph resurrected /work/A_live.agaf after CONFIGURE!"

    # M1 (Astra P1-02): Live saved-.blend unbaked internal Cloth modifier -> external bake sets is_baked=True -> rollback restores is_baked=False!
    with tempfile.TemporaryDirectory() as td_m1:
        blend_m1 = Path(td_m1) / "saved_m1.blend"
        me_m1 = bpy.data.meshes.new("ClothM1_Mesh")
        me_m1.from_pydata([(0, 0, 0), (0.2, 0, 0), (0.2, 0.2, 0), (0, 0.2, 0)], [], [[0, 1, 2, 3]])
        o_m1 = bpy.data.objects.new("ClothM1", me_m1)
        sc_r3.collection.objects.link(o_m1)
        m_c1 = o_m1.modifiers.new("ClothM1", "CLOTH")
        bpy.ops.wm.save_as_mainfile(filepath=str(blend_m1))
        try:
            m_c1.point_cache.use_disk_cache = True
            m_c1.point_cache.use_external = False
            assert m_c1.point_cache.is_baked is False
            sn_m1 = snapshot_garment_state(o_m1)
            with bpy.context.temp_override(point_cache=m_c1.point_cache):
                bpy.ops.ptcache.bake_from_cache()
            assert m_c1.point_cache.is_baked is True
            restore_garment_snapshot(sn_m1)
            assert m_c1.point_cache.is_baked is False, "Rollback left originally unbaked Cloth modifier marked is_baked=True!"
        finally:
            bpy.data.objects.remove(o_m1, do_unlink=True)

    # M2 (Astra P1-04): Custom driver mapping curve (1.0, 0.25) AND unassigned shared Blender 5.3 Action slot rollback!
    cd_m2 = bpy.data.curves.new("CurveM2", "CURVE")
    sp_m2 = cd_m2.splines.new("POLY"); sp_m2.points.add(1)
    sp_m2.points[0].co = (0, 0, 0, 1); sp_m2.points[1].co = (0, 0, 0.2, 1)
    co_m2 = bpy.data.objects.new("CurveM2_Obj", cd_m2)
    sc_r3.collection.objects.link(co_m2)
    co_m2.shape_key_add(name="Basis", from_mix=False)
    sk_m2 = co_m2.shape_key_add(name="AngeloCosserat_F0001", from_mix=False)
    fc_dm2 = sk_m2.driver_add("value")
    fc_dm2.driver.expression = "1.0"
    for m_d in list(fc_dm2.modifiers): fc_dm2.modifiers.remove(m_d)
    fc_dm2.keyframe_points.insert(0.0, 0.0)
    fc_dm2.keyframe_points.insert(1.0, 0.25)
    fc_dm2.update()
    # Also bind a shared Action with 2 existing slots while co_m2 has action_slot=None!
    sh_act_m2 = bpy.data.actions.new("SharedActM2")
    sl_a = sh_act_m2.slots.new(id_type="KEY", name="OtherSlotA")
    sl_b = sh_act_m2.slots.new(id_type="KEY", name="OtherSlotB")
    lay_m2 = sh_act_m2.layers.new("Layer")
    str_m2 = lay_m2.strips.new(type="KEYFRAME")
    str_m2.channelbag(sl_a, ensure=True).fcurves.new(data_path='key_blocks["Basis"].value')
    str_m2.channelbag(sl_b, ensure=True).fcurves.new(data_path='key_blocks["Basis"].value')
    co_m2.data.shape_keys.animation_data.action = sh_act_m2
    co_m2.data.shape_keys.animation_data.action_slot = None
    sn_m2 = snapshot_hair_state(co_m2)
    co_m2.shape_key_remove(sk_m2)
    restore_hair_snapshot(sn_m2)
    rest_dm2 = [d for d in co_m2.data.shape_keys.animation_data.drivers if "AngeloCosserat_F0001" in d.data_path]
    assert rest_dm2 and len(rest_dm2[0].keyframe_points) == 2 and abs(float(rest_dm2[0].keyframe_points[1].co[1]) - 0.25) < 1e-5, "Driver custom mapping curve (1.0, 0.25) lost!"
    assert co_m2.data.shape_keys.animation_data.action is sh_act_m2 and co_m2.data.shape_keys.animation_data.action_slot is None, "Unassigned shared Action slot corrupted!"
    assert len(sh_act_m2.slots) == 2, f"Spurious slot added on unassigned shared Action: {len(sh_act_m2.slots)}"

    # M3 (Astra Additional P1): Default graph POINT_CACHE_PC2 bake succeeds on macOS without private-root RefusalError!
    from angelo_agent.deformable_solver_helpers import bake_sim_frames_to_object
    me_m3 = bpy.data.meshes.new("PC2DefaultM3")
    me_m3.from_pydata([(0, 0, 0), (0.2, 0, 0), (0.2, 0.2, 0)], [], [[0, 1, 2]])
    o_m3 = bpy.data.objects.new("PC2DefaultM3_Obj", me_m3)
    sc_r3.collection.objects.link(o_m3)
    frames_m3 = [np.array([[0, 0, 0], [0.2, 0, 0], [0.2, 0.2, 0.01 * i]], dtype=np.float32) for i in range(2)]
    bm3, pc2_m3, _ = bake_sim_frames_to_object(o_m3, sc_r3, frames_m3, bake_mode="POINT_CACHE_PC2", cache_dir=None)
    assert bm3 == "POINT_CACHE_PC2" and Path(pc2_m3).is_file(), f"Default POINT_CACHE_PC2 failed: {bm3}, {pc2_m3}"
    Path(pc2_m3).unlink(missing_ok=True)
    bpy.data.objects.remove(o_m3, do_unlink=True)

    # M4 (Astra P2-01): CONFIGURE with stale disconnected JetA in BOTH inherited recipe & disconnected_nozzle_objects keeps JetA disconnected!
    sc_r3["angelo_airflow_recipe_v1"] = json.dumps({
        "doc_path": str(getattr(bpy.data, "filepath", "") or ""),
        "airflow": {"enabled": True, "nozzles": [{"id": "n_a", "object": "JetA_K5"}], "cache_path": "/work/old.agaf"},
        "disconnected_nozzle_objects": ["JetA_K5"],
    })
    handle_multiphysics_airflow_op(
        _PipeSNS(scene=sc_r3, track_id=None, extras={}),
        {"parameters": {"operation": "CONFIGURE", "airflow": {"enabled": True, "cache_path": "/work/new_m4.agaf"}}},
    )
    blob_m4 = json.loads(str(sc_r3["angelo_airflow_recipe_v1"]))
    assert "JetA_K5" in (blob_m4.get("disconnected_nozzle_objects") or ()), f"CONFIGURE resurrected stale JetA_K5: {blob_m4}"
    assert not any(nz.get("object") == "JetA_K5" for nz in (blob_m4["airflow"].get("nozzles") or ())), f"Stale JetA_K5 left in nozzles: {blob_m4}"

    # M5 (Neon P1-01 + Astra P1-05): Live Physics Card synchronous 2-groom implicit airflow writes 2 DISTINCT files & never chains suffixes!
    with tempfile.TemporaryDirectory() as td_m5:
        base_m5 = (Path(td_m5) / "base_card.agaf").resolve()
        sc_r3["angelo_airflow_cache_v1"] = str(base_m5)
        sc_r3["angelo_airflow_cache_doc"] = str(getattr(bpy.data, "filepath", "") or "")
        sc_r3["angelo_airflow_recipe_v1"] = json.dumps({"doc_path": str(getattr(bpy.data, "filepath", "") or ""), "airflow": {"enabled": True, "preset": "WIND_TUNNEL", "backend": "CPU", "cell_size_m": 0.25}})
        h_m5_a = bpy.data.hair_curves.new("CardHairA"); h_m5_a.add_curves([3])
        h_m5_b = bpy.data.hair_curves.new("CardHairB"); h_m5_b.add_curves([3])
        o_ha = bpy.data.objects.new("CardHairA_Obj", h_m5_a)
        o_hb = bpy.data.objects.new("CardHairB_Obj", h_m5_b)
        sc_r3.collection.objects.link(o_ha); sc_r3.collection.objects.link(o_hb)
        from unittest.mock import patch as _mp_m5
        seen_m5 = []
        def _rec_hair(_ctx_m5, op_m5):
            cp_m5 = str(((op_m5["parameters"].get("airflow") or {}).get("cache_path") or ""))
            seen_m5.append(cp_m5)
            sc_r3["angelo_airflow_cache_v1"] = cp_m5
            return {"ok": True, "details": {"coupled_airflow": {"cache_path": cp_m5}}}
        src_m5 = _v27_ui._V27PhysicsSource(scope=None)
        src_m5.card = None
        with _mp_m5.object(_v27_ui.card_ctx, "make_live_context", return_value=_PipeSNS(scene=sc_r3)), \
             _mp_m5.object(_v27_ui.card_ctx, "scope_active_mesh", return_value=None), \
             _mp_m5.object(_v27_ui.card_ctx, "scope_selected", return_value=[o_ha, o_hb]), \
             _mp_m5.object(_v27_ui.card_ctx, "push_undo", return_value=None), \
             _mp_m5("angelo_agent.studios.hair_dynamics.ops.apply_hair_dynamics_sim", side_effect=_rec_hair):
            for _run_i in range(2):
                ok_m5, _sev, _msg, _ = src_m5.apply("multiphysics", None, params={"enable_airflow": True, "airflow_preset": "WIND_TUNNEL", "sim_frames": 4})
                assert ok_m5, f"Physics card apply failed: {_msg}"
        assert seen_m5[:2] == [str(base_m5.with_name("base_card_g0.agaf")), str(base_m5)], f"Multi-groom Physics card collision: {seen_m5}"
        assert seen_m5[2:] == seen_m5[:2], f"Physics card chained suffixes on rerun: {seen_m5}"

    # N1 (Astra P1-03 + P2-04): Live Blender array-valued shape-key driver `data[0].co` index 0 AND real keyframe_insert slot cleanup!
    cd_n1 = bpy.data.curves.new("CurveN1", "CURVE")
    sp_n1 = cd_n1.splines.new("POLY"); sp_n1.points.add(1)
    sp_n1.points[0].co = (0, 0, 0, 1); sp_n1.points[1].co = (0, 0, 0.2, 1)
    co_n1 = bpy.data.objects.new("CurveN1_Obj", cd_n1)
    sc_r3.collection.objects.link(co_n1)
    co_n1.shape_key_add(name="Basis", from_mix=False)
    sk_n1 = co_n1.shape_key_add(name="AngeloCosserat_F0001", from_mix=False)
    fc_arr = co_n1.data.shape_keys.driver_add('key_blocks["Basis"].data[0].co', 0)
    fc_arr.driver.expression = "0.123"
    sh_act_n1 = bpy.data.actions.new("SharedActN1")
    sh_act_n1.slots.new(id_type="KEY", name="PreA"); sh_act_n1.slots.new(id_type="KEY", name="PreB")
    co_n1.data.shape_keys.animation_data.action = sh_act_n1
    co_n1.data.shape_keys.animation_data.action_slot = None
    sn_n1 = snapshot_hair_state(co_n1)
    # Real keyframe_insert allocates a 3rd slot on sh_act_n1; rollback MUST remove that 3rd slot & restore array driver!
    sk_n1.keyframe_insert(data_path="value", frame=1)
    assert len(sh_act_n1.slots) == 3
    restore_hair_snapshot(sn_n1)
    assert len(sh_act_n1.slots) == 2, f"Newly allocated slot leaked on rollback: {len(sh_act_n1.slots)}"
    arr_drvs = [d for d in co_n1.data.shape_keys.animation_data.drivers if 'data[0].co' in d.data_path and d.array_index == 0]
    assert arr_drvs and arr_drvs[0].driver.expression == "0.123", "Array-valued driver lost on rollback!"

    # N2 (Astra P1-06): Live PC2 playback starting at frame 40 evaluates distinct samples at frames 40, 41, 42!
    me_n2 = bpy.data.meshes.new("PC2Start40_Mesh")
    me_n2.from_pydata([(0, 0, 0), (0.2, 0, 0), (0.2, 0.2, 0)], [], [[0, 1, 2]])
    o_n2 = bpy.data.objects.new("PC2Start40", me_n2)
    sc_r3.collection.objects.link(o_n2)
    frames_n2 = [np.array([[0, 0, 0.1 * i], [0.2, 0, 0.1 * i], [0.2, 0.2, 0.1 * i]], dtype=np.float32) for i in range(3)]
    _, pc2_n2, _ = bake_sim_frames_to_object(o_n2, sc_r3, frames_n2, bake_mode="POINT_CACHE_PC2", cache_dir=None, start_frame=40)
    z_evals = []
    prev_win_sc_n2 = bpy.context.window.scene
    bpy.context.window.scene = sc_r3
    try:
        for fr_q in (40, 41, 42):
            sc_r3.frame_set(fr_q)
            dg_n2 = bpy.context.evaluated_depsgraph_get()
            ev_n2 = o_n2.evaluated_get(dg_n2); ev_m = ev_n2.to_mesh()
            try: z_evals.append(round(float(ev_m.vertices[0].co.z), 4))
            finally: ev_n2.to_mesh_clear()
    finally:
        bpy.context.window.scene = prev_win_sc_n2
    assert z_evals == [0.0, 0.1, 0.2], f"PC2 start_frame=40 playback frozen/wrong: {z_evals}"
    Path(pc2_n2).unlink(missing_ok=True); bpy.data.objects.remove(o_n2, do_unlink=True); sc_r3.frame_set(1)

    # N3 (Astra P2-02 + P2-03 + P2-05): CONFIGURE digest matches INSPECT_RECIPE; removing overlapping ZIPPER restores STITCH; forced nozzle isolation persists!
    sc_r3["angelo_airflow_recipe_v1"] = json.dumps({
        "doc_path": str(getattr(bpy.data, "filepath", "") or ""),
        "airflow": {"enabled": True, "nozzles": [{"id": "n_a", "object": "JetA_K5"}], "cache_path": "/work/old.agaf"},
        "disconnected_nozzle_objects": ["JetA_K5"],
    })
    cfg_r_n3 = handle_multiphysics_airflow_op(_PipeSNS(scene=sc_r3, track_id=None, extras={}), {"parameters": {"operation": "CONFIGURE", "airflow": {"enabled": True, "cache_path": "/work/n3.agaf"}}})
    insp_r_n3 = handle_multiphysics_airflow_op(_PipeSNS(scene=sc_r3, track_id=None, extras={}), {"parameters": {"operation": "INSPECT_RECIPE"}})
    assert cfg_r_n3["recipe_digest"] == insp_r_n3["recipe_digest"], f"CONFIGURE digest stale: {cfg_r_n3['recipe_digest']} vs {insp_r_n3['recipe_digest']}"

    remove_seam_canonical(o_l3, seam_id="ov_b")
    assert _compute_authorized_seam_merge_classes(o_l3)["merged_classes"] == 2, "Removing overlapping ZIPPER left stale ZIPPER exclusion!"

    sc_r3["angelo_airflow_recipe_v1"] = json.dumps({"airflow": {"enabled": True, "preset": "HAIR_DRYER", "nozzles": [], "_no_default_nozzle": True}})
    cfg_place_n3 = _v27_ui._build_merged_airflow_cfg(sc_r3, {"airflow_preset": "HAIR_DRYER"}, force_bind_obj=o_new_nz.name)
    handle_multiphysics_airflow_op(_PipeSNS(scene=sc_r3, track_id=None, extras={}), {"parameters": {"operation": "CONFIGURE", "airflow": cfg_place_n3}})
    cfg_next_n3 = _v27_ui._build_merged_airflow_cfg(sc_r3, {"airflow_preset": "HAIR_DRYER"})
    bound_next_n3 = {nz.get("object") for nz in (cfg_next_n3.get("nozzles") or ())}
    assert o_new_nz.name in bound_next_n3 and o_free_l4.name not in bound_next_n3, f"Forced nozzle isolation expired on next run: {bound_next_n3}"
