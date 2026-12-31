# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender fixtures for refine animation."""

import suite_isolation  # noqa: F401

import bmesh
import bpy
import json
import numpy as np
import tempfile
from pathlib import Path
from angelo_agent import deformable_solver_ops
from angelo_agent.studios.airflow.bridge import airflow_backend_summary
from v410_live_fixture import _make_grid_mesh


def verify_refine_animation(
    _boom_after_clear, _make_two_tri_loose, fs_init, layer, mpr, orig_co, orig_f_cnt, orig_v_cnt, pn_init,
    report, scene, sheet,
):
    from angelo_agent.studios.ipc_refine.backup import COARSE_BACKUP_PROP
    from angelo_agent.studios.ipc_refine import ops as _ipc_ref_ops
    from unittest.mock import patch as _mock_patch
    from angelo_agent.studios.ipc_refine.transfer import _update_garment_metadata
    from angelo_agent.garment_darts import filter_weldable_seam_pairs
    from angelo_agent.studios.ipc_refine.ops import refine_shells_from_animation
    from angelo_agent.studios.ipc_refine.ops import restore_coarse_mesh_op
    from angelo_agent.studios.ipc_refine.ops import run_multipass_ipc_refinement
    from angelo_agent.studios.ipc_refine.anim_backup import serialize_sk_anim
    # Round 10 R9-01: Multi-layer Blender 5.3 Action on coupled garment preserves BOTH layers & evaluated playback!
    sh_ml_m = _make_grid_mesh("R10MLMain", nx=4, ny=4, sx=0.5, sy=0.5, z=0.5, pin_row=True)
    sh_ml_c = _make_grid_mesh("R10MLCoupled", nx=3, ny=3, sx=0.3, sy=0.3, z=0.6, pin_row=True)
    sh_ml_c.shape_key_add(name="Basis", from_mix=False)
    sk_ml_a = sh_ml_c.shape_key_add(name="ArtistLift", from_mix=False)
    act_ml = bpy.data.actions.new("LayeredArtistAct")
    slot_ml = act_ml.slots.new(id_type="KEY", name=sh_ml_c.data.shape_keys.name)
    l0 = act_ml.layers.new("BaseLift")
    cb0 = l0.strips.new(type="KEYFRAME").channelbag(slot_ml, ensure=True)
    fc_ml0 = cb0.fcurves.new('key_blocks["ArtistLift"].value')
    fc_ml0.keyframe_points.insert(1.0, 0.2); fc_ml0.keyframe_points.insert(4.0, 0.2)
    l1 = act_ml.layers.new("OverlayLift"); l1.influence = 0.5
    cb1 = l1.strips.new(type="KEYFRAME").channelbag(slot_ml, ensure=True)
    fc_ml1 = cb1.fcurves.new('key_blocks["ArtistLift"].value')
    fc_ml1.keyframe_points.insert(1.0, 0.8); fc_ml1.keyframe_points.insert(4.0, 0.8)
    ad_ml = sh_ml_c.data.shape_keys.animation_data_create()
    ad_ml.action = act_ml; ad_ml.action_slot = slot_ml
    scene.frame_set(2); layer.update()
    eval_before_ml = float(sh_ml_c.data.shape_keys.key_blocks["ArtistLift"].value)
    run_multipass_ipc_refinement(
        sh_ml_m, scene, passes=2, max_increase=2.0, contact_gap_mm=1.0,
        sim_runner=deformable_solver_ops.run_deformable_simulation,
        sim_kwargs={
            "role": "CLOTH", "pin_group": "angelo_pin", "coupled_targets": [sh_ml_c],
            "solver_mode": "IPC_EXACT", "fabric_preset": "SILK_CHIFFON",
            "frames": 4, "wind_strength": 6.0, "bake_mode": "SHAPE_KEYS", "view_layer": layer,
        },
    )
    merged_act_ml = sh_ml_c.data.shape_keys.animation_data.action
    assert merged_act_ml != act_ml and len(merged_act_ml.layers) >= 3
    assert any(lay.name == "OverlayLift" and abs(lay.influence - 0.5) < 1e-5 for lay in merged_act_ml.layers)
    scene.frame_set(2); layer.update()
    assert abs(float(sh_ml_c.data.shape_keys.key_blocks["ArtistLift"].value) - eval_before_ml) < 1e-4
    assert len(act_ml.layers) == 2, "R10 R9-01: orig layered Action must remain unmutated!"
    bpy.data.objects.remove(sh_ml_m, do_unlink=True); bpy.data.objects.remove(sh_ml_c, do_unlink=True)

    # Round 10 R10-01 & R10-03: Final-pass failure restores coupled artist Action AND in-place loose edges without destroying drivers/NLA!
    sh_r101_m = _make_grid_mesh("R1001Main", nx=4, ny=4, sx=0.5, sy=0.5, z=0.5, pin_row=True)
    sh_r101_c = _make_two_tri_loose("R1001Coupled")
    edges_c_orig = len(sh_r101_c.data.edges)
    sh_r101_c.shape_key_add(name="Basis", from_mix=False)
    sk_c_art = sh_r101_c.shape_key_add(name="ArtistLift", from_mix=False)
    sk_c_drv = sh_r101_c.shape_key_add(name="DrivenKey", from_mix=False)
    sk_c_art.value = 0.4; sk_c_art.keyframe_insert("value", frame=1)
    ad_r101 = sh_r101_c.data.shape_keys.animation_data
    orig_act_r101 = ad_r101.action
    drv_r101 = sk_c_drv.driver_add("value"); drv_r101.driver.expression = "0.5"
    trk_r101 = ad_r101.nla_tracks.new(); trk_r101.strips.new("ArtistNLA", 1, orig_act_r101)
    r101_calls = {"n": 0}
    def _fail_final_pass_after_loose_rm(o, sc, **kw_r):
        r101_calls["n"] += 1
        if r101_calls["n"] == 2:
            from angelo_agent.garment_sewing_helpers import remove_loose_edges_from_object
            remove_loose_edges_from_object(sh_r101_c)
            raise RuntimeError("injected final-pass failure after coupled loose-edge removal")
        return deformable_solver_ops.run_deformable_simulation(o, sc, **kw_r)
    r101_exc = False
    try:
        run_multipass_ipc_refinement(
            sh_r101_m, scene, passes=2, max_increase=2.0, contact_gap_mm=1.0,
            sim_runner=_fail_final_pass_after_loose_rm,
            sim_kwargs={
                "role": "CLOTH", "pin_group": "angelo_pin", "coupled_targets": [sh_r101_c],
                "solver_mode": "IPC_EXACT", "fabric_preset": "SILK_CHIFFON",
                "frames": 4, "wind_strength": 6.0, "remove_loose_edges": True,
                "bake_mode": "SHAPE_KEYS", "view_layer": layer,
            },
        )
    except RuntimeError:
        r101_exc = True
    assert r101_exc and r101_calls["n"] == 2
    assert sh_r101_c.data.shape_keys.animation_data.action == orig_act_r101, "R10-01: final-pass failure left coupled Action detached!"
    assert len(sh_r101_c.data.edges) == edges_c_orig, "R10-03: coupled loose edge not restored in-place!"
    assert len(sh_r101_c.data.shape_keys.animation_data.drivers) == 1, "R10-03: coupled shape-key driver destroyed by rollback!"
    assert len(sh_r101_c.data.shape_keys.animation_data.nla_tracks) == 1, "R10-03: coupled NLA track destroyed by rollback!"
    bpy.data.objects.remove(sh_r101_m, do_unlink=True); bpy.data.objects.remove(sh_r101_c, do_unlink=True)

    # Round 10 R9-02 (failed topology rollback clears scratch angelo_deformable_sim) & R10-04 (deferred airflow cache) & P2#2 (persisted loose_edges_removed)!
    sh_r92t = _make_grid_mesh("R10R902Topo", nx=3, ny=3, sx=0.3, sy=0.3, z=0.5, pin_row=True)
    sh_r92t.data["angelo_deformable_sim"] = json.dumps({"frames": 40, "bake_mode": "SHAPE_KEYS"})
    with tempfile.TemporaryDirectory() as r104_td:
        sent_agaf = Path(r104_td) / "sentinel_live.agaf"
        sent_agaf.write_bytes(b"AGAF0001_SENTINEL_BYTES")
        scene["angelo_airflow_cache_v1"] = str(sent_agaf)
        try:
            with _mock_patch.object(_ipc_ref_ops, "apply_refined_mesh_with_transfer", side_effect=_boom_after_clear), \
                 _mock_patch.object(_ipc_ref_ops, "restore_coarse_mesh", side_effect=RuntimeError("topo rollback crash")):
                run_multipass_ipc_refinement(
                    sh_r92t, scene, passes=2, max_increase=2.0, contact_gap_mm=1.0,
                    sim_runner=deformable_solver_ops.run_deformable_simulation,
                    sim_kwargs={
                        "role": "CLOTH", "pin_group": "angelo_pin", "solver_mode": "IPC_EXACT",
                        "fabric_preset": "SILK_CHIFFON", "frames": 3, "wind_strength": 6.0,
                        "airflow": {"enabled": True, "preset": "CUSTOM", "cell_size_m": 0.12, "ambient_wind": [4.0, 0.0, 0.0],
                                    "two_way": True, "substeps": 1, "pressure_iters": 12, "cache_path": str(sent_agaf)},
                        "bake_mode": "APPLY_FRAME", "view_layer": layer,
                    },
                )
        except RuntimeError:
            pass
        assert COARSE_BACKUP_PROP in sh_r92t.data
        assert json.loads(str(sh_r92t.data["angelo_deformable_sim"]))["frames"] == 40, "R10 R9-02: scratch sim meta leaked on failed topo rollback!"
        assert sent_agaf.read_bytes() == b"AGAF0001_SENTINEL_BYTES", "R10-04: intermediate pass overwrote live AGAF file!"
        assert scene.get("angelo_airflow_cache_v1") == str(sent_agaf), "R10-04: intermediate pass mutated scene airflow cache prop!"
    bpy.data.objects.remove(sh_r92t, do_unlink=True)

    # Round 10 P2#2: 2-target early-exit persists loose_edges_removed into DEFORMABLE_META_PROP!
    o_p2a = _make_two_tri_loose("R10P2A"); o_p2b = _make_two_tri_loose("R10P2B")
    p2_res = run_multipass_ipc_refinement(
        o_p2a, scene, passes=2, max_increase=2.0, contact_gap_mm=90.0,
        sim_runner=deformable_solver_ops.run_deformable_simulation,
        sim_kwargs={
            "role": "CLOTH", "pin_group": "angelo_pin", "coupled_targets": [o_p2b],
            "solver_mode": "IPC_EXACT", "fabric_preset": "SILK_CHIFFON",
            "frames": 2, "remove_loose_edges": True, "bake_mode": "SHAPE_KEYS", "view_layer": layer,
        },
    )
    assert p2_res.get("loose_edges_removed") == 2
    assert json.loads(str(o_p2a.data["angelo_deformable_sim"])).get("loose_edges_removed") == 2
    assert json.loads(str(o_p2b.data["angelo_deformable_sim"])).get("loose_edges_removed") == 2
    bpy.data.objects.remove(o_p2a, do_unlink=True); bpy.data.objects.remove(o_p2b, do_unlink=True)

    # Round 10 P2#4 & Round 11: scene_settings._exact_ipc_physics() exposes populated coupled_airflow_native backends (cross-platform)!
    from angelo_agent import scene_settings
    ss_ipc_air = scene_settings._exact_ipc_physics()
    assert "coupled_airflow_native" in ss_ipc_air and "CPU" in ss_ipc_air["coupled_airflow_native"]["backends"]
    for device in ("metal", "cuda", "hip", "oneapi"):
        assert (device.upper() in ss_ipc_air["coupled_airflow_native"]["backends"]) == airflow_backend_summary()["has_" + device]

    # Round 11 R11-01: muted solo layer MUST NOT suppress artist base layer, AND empty bottom layer survives serialize/restore!
    sh_ms_c = _make_grid_mesh("R11MutedSolo", nx=2, ny=2, sx=0.2, sy=0.2, z=0.5)
    sh_ms_c.shape_key_add(name="Basis", from_mix=False)
    sh_ms_c.shape_key_add(name="ArtistLift", from_mix=False)
    sh_ms_c.shape_key_add(name="AngeloSim_F0001", from_mix=False)
    act_ms = bpy.data.actions.new("MutedSoloArtist")
    slot_ms = act_ms.slots.new(id_type="KEY", name=sh_ms_c.data.shape_keys.name)
    lay_e = act_ms.layers.new("EmptyBase")
    lay_b = act_ms.layers.new("ArtistBase")
    fc_ms_b = lay_b.strips.new(type="KEYFRAME").channelbag(slot_ms, ensure=True).fcurves.new('key_blocks["ArtistLift"].value')
    fc_ms_b.keyframe_points.insert(1.0, 0.75)
    lay_m = act_ms.layers.new("MutedSoloOverlay"); lay_m.solo = True; lay_m.mute = True
    fc_ms_m = lay_m.strips.new(type="KEYFRAME").channelbag(slot_ms, ensure=True).fcurves.new('key_blocks["ArtistLift"].value')
    fc_ms_m.keyframe_points.insert(1.0, 0.1)
    ad_ms = sh_ms_c.data.shape_keys.animation_data_create()
    ad_ms.action = act_ms; ad_ms.action_slot = slot_ms
    ser_ms = serialize_sk_anim(sh_ms_c.data.shape_keys)
    assert len(ser_ms["layers"]) == 3 and ser_ms["layers"][0]["name"] == "EmptyBase", "R11-01: empty layer dropped during serialize!"
    act_sim_ms = bpy.data.actions.new("SimOnlyMS")
    sl_sim_ms = act_sim_ms.slots.new(id_type="KEY", name=sh_ms_c.data.shape_keys.name)
    fc_sim_ms = act_sim_ms.layers.new("Sim").strips.new(type="KEYFRAME").channelbag(sl_sim_ms, ensure=True).fcurves.new('key_blocks["AngeloSim_F0001"].value')
    fc_sim_ms.keyframe_points.insert(1.0, 1.0)
    ad_ms.action = act_sim_ms; ad_ms.action_slot = sl_sim_ms
    from angelo_agent.studios.ipc_refine.seam_transfer import merge_non_sim_fcurves
    merge_non_sim_fcurves(sh_ms_c.data.shape_keys, (act_ms, slot_ms))
    sim_lay_ms = next(l for l in sh_ms_c.data.shape_keys.animation_data.action.layers if l.name == "AngeloSim")
    assert not sim_lay_ms.solo, "R11-01: muted solo overlay wrongly set solo=True on AngeloSim (suppressing ArtistBase)!"
    scene.frame_set(1); layer.update()
    assert abs(float(sh_ms_c.data.shape_keys.key_blocks["ArtistLift"].value) - 0.75) < 1e-4
    bpy.data.objects.remove(sh_ms_c, do_unlink=True)

    # Round 11 R11-02 & R11-04: Final-pass merge failure restores pre-run frames=40 (NOT scratch Pass-0!) & leaves live AGAF untouched!
    sh_r112_m = _make_grid_mesh("R1102Main", nx=4, ny=4, sx=0.5, sy=0.5, z=0.5, pin_row=True)
    sh_r112_c = _make_grid_mesh("R1102Coupled", nx=3, ny=3, sx=0.3, sy=0.3, z=0.6, pin_row=True)
    sh_r112_m.data["angelo_deformable_sim"] = json.dumps({"frames": 40, "bake_mode": "SHAPE_KEYS"})
    sh_r112_c.shape_key_add(name="Basis", from_mix=False)
    sk_r112_a = sh_r112_c.shape_key_add(name="ArtistLift", from_mix=False)
    sk_r112_a.value = 0.5; sk_r112_a.keyframe_insert("value", frame=1)
    with tempfile.TemporaryDirectory() as r114_td:
        sent114 = Path(r114_td) / "live_r114.agaf"
        sent114.write_bytes(b"AGAF0001_LIVE_R114_SENTINEL")
        scene["angelo_airflow_cache_v1"] = str(sent114)
        from angelo_agent.studios.ipc_refine import seam_transfer as _st_mod
        r114_exc = False
        try:
            with _mock_patch.object(_st_mod, "merge_non_sim_fcurves", side_effect=RuntimeError("injected final merge crash")):
                run_multipass_ipc_refinement(
                    sh_r112_m, scene, passes=2, max_increase=2.0, contact_gap_mm=1.0,
                    sim_runner=deformable_solver_ops.run_deformable_simulation,
                    sim_kwargs={
                        "role": "CLOTH", "pin_group": "angelo_pin", "coupled_targets": [sh_r112_c],
                        "solver_mode": "IPC_EXACT", "fabric_preset": "SILK_CHIFFON",
                        "frames": 3, "wind_strength": 6.0,
                        "airflow": {"enabled": True, "preset": "CUSTOM", "cell_size_m": 0.12, "ambient_wind": [4.0, 0.0, 0.0],
                                    "two_way": True, "substeps": 1, "pressure_iters": 12, "cache_path": str(sent114)},
                        "bake_mode": "SHAPE_KEYS", "view_layer": layer,
                    },
                )
        except RuntimeError:
            r114_exc = True
        assert r114_exc
        assert json.loads(str(sh_r112_m.data["angelo_deformable_sim"]))["frames"] == 40, "R11-02: Pass-0 scratch sim metadata became rollback baseline!"
        assert sent114.read_bytes() == b"AGAF0001_LIVE_R114_SENTINEL", "R11-04: final-pass airflow cache published before Action merge!"
        assert scene.get("angelo_airflow_cache_v1") == str(sent114), "R11-04: scene airflow cache prop mutated before Action merge!"
    bpy.data.objects.remove(sh_r112_m, do_unlink=True); bpy.data.objects.remove(sh_r112_c, do_unlink=True)

    # Round 11 R11-03: Tagged loose-edge rollback preserves sewing attrs (rest=0.012, scale=0.3) AND keeps untagged drawstring untagged!
    from angelo_agent.garment_sewing_helpers import SEW_REST_ATTR, SEW_SCALE_ATTR, SEW_THREAD_ATTR, remove_loose_edges_from_object
    from angelo_agent.studios.ipc_refine.ops_helpers import _restore_loose_edges_in_place, _snapshot_loose_edges
    bm_r113 = bmesh.new()
    v113a = [bm_r113.verts.new(c) for c in ((0.0, 0.0, 0.5), (0.0, 0.2, 0.5), (-0.2, 0.1, 0.5))]
    v113b = [bm_r113.verts.new(c) for c in ((0.02, 0.0, 0.5), (0.02, 0.2, 0.5), (0.22, 0.1, 0.5))]
    bm_r113.faces.new(v113a); bm_r113.faces.new(v113b)
    bm_r113.edges.new((v113a[0], v113b[0]))  # tagged sewing stitch (0,3)
    bm_r113.edges.new((v113a[1], v113b[1]))  # untagged user drawstring (1,4)
    me_r113 = bpy.data.meshes.new("R1103_Mesh"); bm_r113.to_mesh(me_r113); bm_r113.free()
    o_r113 = bpy.data.objects.new("R1103", me_r113); scene.collection.objects.link(o_r113)
    ek_113 = [(min(e.vertices[0], e.vertices[1]), max(e.vertices[0], e.vertices[1])) for e in me_r113.edges]
    a_thr = me_r113.attributes.new(SEW_THREAD_ATTR, "INT", "EDGE")
    a_rst = me_r113.attributes.new(SEW_REST_ATTR, "FLOAT", "EDGE")
    a_scl = me_r113.attributes.new(SEW_SCALE_ATTR, "FLOAT", "EDGE")
    a_str = me_r113.attributes.new("angelo_edge_tag", "STRING", "EDGE")
    a_i2d = me_r113.attributes.new("angelo_edge_pair2d", "INT32_2D", "EDGE")
    a_m44 = me_r113.attributes.new("angelo_edge_xform", "FLOAT4X4", "EDGE")
    a_thr.data.foreach_set("value", [1 if ek == (0, 3) else 0 for ek in ek_113])
    a_rst.data.foreach_set("value", [0.012 if ek == (0, 3) else 0.0 for ek in ek_113])
    a_scl.data.foreach_set("value", [0.3 if ek == (0, 3) else 1.0 for ek in ek_113])
    from mathutils import Matrix as _BMMat
    m_sew = _BMMat.Translation((0.1, 0.2, 0.3))
    m_draw = _BMMat.Translation((0.4, 0.5, 0.6))
    for i_e, ek in enumerate(ek_113):
        a_str.data[i_e].value = b"sew_a" if ek == (0, 3) else (b"draw_b" if ek == (1, 4) else b"")
        a_i2d.data[i_e].value = (7, 9) if ek == (0, 3) else ((3, 4) if ek == (1, 4) else (0, 0))
        a_m44.data[i_e].value = m_sew if ek == (0, 3) else (m_draw if ek == (1, 4) else _BMMat.Identity(4))
    snap_113 = _snapshot_loose_edges(o_r113)
    assert remove_loose_edges_from_object(o_r113, loose_edge_filter="TAGGED_FIRST") == 1
    assert me_r113.attributes.get(SEW_THREAD_ATTR) is None
    _restore_loose_edges_in_place(o_r113, snap_113)
    ek_113_after = [(min(e.vertices[0], e.vertices[1]), max(e.vertices[0], e.vertices[1])) for e in me_r113.edges]
    idx_sew, idx_draw = ek_113_after.index((0, 3)), ek_113_after.index((1, 4))
    assert me_r113.attributes[SEW_THREAD_ATTR].data[idx_sew].value == 1 and me_r113.attributes[SEW_THREAD_ATTR].data[idx_draw].value == 0
    assert abs(me_r113.attributes[SEW_REST_ATTR].data[idx_sew].value - 0.012) < 1e-5
    assert abs(me_r113.attributes[SEW_SCALE_ATTR].data[idx_sew].value - 0.3) < 1e-5
    assert me_r113.attributes["angelo_edge_tag"].data[idx_sew].value == b"sew_a"
    assert me_r113.attributes["angelo_edge_tag"].data[idx_draw].value == b"draw_b"
    assert tuple(me_r113.attributes["angelo_edge_pair2d"].data[idx_sew].value) == (7, 9)
    assert tuple(me_r113.attributes["angelo_edge_pair2d"].data[idx_draw].value) == (3, 4)
    assert abs(me_r113.attributes["angelo_edge_xform"].data[idx_sew].value.translation.z - 0.3) < 1e-5
    assert abs(me_r113.attributes["angelo_edge_xform"].data[idx_draw].value.translation.z - 0.6) < 1e-5
    bpy.data.objects.remove(o_r113, do_unlink=True)

    # Round 12 R11-04: scene metadata failure inside cache commit() atomically restores previous live AGAF file & prev post_refine_digest!
    from angelo_agent.studios.airflow import ops as _air_ops_mod
    sh_r124 = _make_grid_mesh("R1204AtomicCommit", nx=4, ny=4, sx=0.5, sy=0.5, z=0.5, pin_row=True)
    deformable_solver_ops.run_deformable_simulation(
        sh_r124, scene, role="CLOTH", pin_group="angelo_pin", solver_mode="IPC_EXACT",
        fabric_preset="SILK_CHIFFON", frames=4, wind_strength=6.0, bake_mode="SHAPE_KEYS", view_layer=layer,
    )
    assert refine_shells_from_animation(sh_r124, max_increase=2.0, contact_gap_mm=1.0)["refined"] is True
    with tempfile.TemporaryDirectory() as r124_td:
        sent124 = Path(r124_td) / "live_r124.agaf"
        sent124.write_bytes(b"AGAF0001LIVE_R124_PREV_BYTES")
        scene["angelo_airflow_cache_v1"] = str(sent124)
        r124_exc = False
        try:
            with _mock_patch.object(_air_ops_mod, "record_scene_cache_path", side_effect=RuntimeError("injected scene meta write fail")):
                run_multipass_ipc_refinement(
                    sh_r124, scene, passes=2, max_increase=2.0, contact_gap_mm=90.0,
                    sim_runner=deformable_solver_ops.run_deformable_simulation,
                    sim_kwargs={
                        "role": "CLOTH", "pin_group": "angelo_pin", "solver_mode": "IPC_EXACT",
                        "fabric_preset": "SILK_CHIFFON", "frames": 2,
                        "airflow": {"enabled": True, "preset": "CUSTOM", "cell_size_m": 0.12, "ambient_wind": [4.0, 0.0, 0.0],
                                    "two_way": True, "substeps": 1, "pressure_iters": 12, "cache_path": str(sent124)},
                        "bake_mode": "SHAPE_KEYS", "view_layer": layer,
                    },
                )
        except RuntimeError:
            r124_exc = True
        assert r124_exc
        assert sent124.read_bytes() == b"AGAF0001LIVE_R124_PREV_BYTES", "R12 R11-04: failed scene meta write did NOT restore previous AGAF bytes!"
        assert scene.get("angelo_airflow_cache_v1") == str(sent124)
        assert restore_coarse_mesh_op(sh_r124, force=False)["restored_coarse"] is True, "R12 R11-04: post_refine_digest went stale on commit fail!"
    bpy.data.objects.remove(sh_r124, do_unlink=True)

    # Round 11 & 12 R11-05: inline dict/triple sim_stitches, untyped button_vert/hole_vert in seam_pairs, AND short stitch_kinds=["ZIPPER"]!
    for inline_meta in (
        {"sim_stitches": [{"a": 0, "b": 3, "kind": "ZIPPER"}], "seam_pairs": [[3, 0], [1, 4]]},
        {"sim_stitches": [[0, 3, "ZIPPER"]], "seam_pairs": [[3, 0], [1, 4]]},
        {"seam_pairs": [{"button_vert": 0, "hole_vert": 3}, [3, 0], [1, 4]]},
        {"sim_stitches": [[0, 3], [1, 4]], "stitch_kinds": ["ZIPPER"], "seam_pairs": [[0, 3], [1, 4]]},
    ):
        w_in, _ = filter_weldable_seam_pairs(inline_meta)
        assert [0, 3] not in w_in and [3, 0] not in w_in and [1, 4] in w_in, f"R11-05 leaked: {inline_meta} -> {w_in}"
        me_in = bpy.data.meshes.new("R1105_Mesh")
        me_in["angelo_garment_pattern"] = json.dumps({**inline_meta, "weldable_stitches": [[0, 3], [1, 4]]})
        _update_garment_metadata(me_in, [(6, 0, 1), (7, 3, 4)], [(6, 7)], [[0, 1, 2]], [[0, 6, 2]], [0])
        gm_in = json.loads(str(me_in["angelo_garment_pattern"]))
        assert [6, 7] not in gm_in["weldable_stitches"], f"R11-05 midpoint leaked into weldable_stitches: {gm_in}"
        w_in_mid, _ = filter_weldable_seam_pairs(gm_in)
        assert [6, 7] not in w_in_mid and [7, 6] not in w_in_mid, f"R11-05 midpoint leaked filter_weldable: {gm_in}"
        bpy.data.meshes.remove(me_in)

    # Exact lossless restore back to coarse mesh with force=True!
    rst = restore_coarse_mesh_op(sheet, force=True)
    assert rst["restored_coarse"] is True and rst["verts"] == orig_v_cnt and rst["polys"] == orig_f_cnt
    restored_co = np.empty(orig_v_cnt * 3, dtype=np.float32)
    sheet.data.vertices.foreach_get("co", restored_co)
    assert float(np.max(np.abs(restored_co - orig_co))) < 1e-5
    assert "ArtistLift" in sheet.data.shape_keys.key_blocks and "Angelo_Flare" in sheet.data.shape_keys.key_blocks
    assert abs(sheet.data.shape_keys.key_blocks["Angelo_Flare"].value - (-0.4)) < 1e-4
    assert list(sheet.data["angelo_custom"]) == [1, 2, 3], "R6-06: angelo_custom array must survive coarse restore!"
    assert sheet.data.attributes.get("angelo_panel_id") is not None
    # Verify exact .sculpt_face_set & .pn.UVMap restoration on coarse mesh!
    fs_rst = sheet.data.attributes.get(".sculpt_face_set")
    assert fs_rst is not None and fs_rst.domain == "FACE"
    fs_rst_v = np.empty(len(sheet.data.polygons), dtype=np.int32)
    fs_rst.data.foreach_get("value", fs_rst_v)
    assert fs_rst_v.tolist() == fs_init, "RESTORE_COARSE_MESH must restore exact .sculpt_face_set!"
    pn_rst = sheet.data.attributes.get(".pn.UVMap")
    assert pn_rst is not None and pn_rst.domain == "CORNER"
    pn_rst_v = np.empty(len(sheet.data.loops), dtype=np.bool_)
    pn_rst.data.foreach_get("value", pn_rst_v)
    assert pn_rst_v.tolist() == pn_init, "RESTORE_COARSE_MESH must restore exact .pn.UVMap!"
    assert any(e.use_seam for e in sheet.data.edges)

    report["tracks"]["track3_multipass_ipc"] = {
        "initial_tris": orig_f_cnt,
        "refined_tris": mpr["final_tris"],
        "passes_executed": mpr["passes_executed"],
        "coarse_restored_exact": True,
    }
    return ss_ipc_air
