# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender fixtures for graph rollback."""

import suite_isolation  # noqa: F401

import bpy
import json
import tempfile
from pathlib import Path


def verify_graph_rollback(_vert_panel_map, h_obj, sc_r3):
    from angelo_agent.studios.tailor.seam_service import apply_seam_canonical, remove_seam_canonical
    from angelo_agent.deformable_solver_spec import DEFORMABLE_META_PROP
    from types import SimpleNamespace as _PipeSNS
    from angelo_agent.studios.sim_pipeline.node_tree import _resolve_owner_scene
    from angelo_agent.garment_pattern_graph_ops import execute_pattern_graph_op
    from angelo_agent.studios.sim_pipeline.ops import execute_pipeline_graph
    from angelo_agent.studios.sim_pipeline.node_tree import sync_ir_to_nodetree
    from angelo_agent.studios.sim_pipeline.ir import write_scene_pipeline_ir
    # J1 (Neon P1-04 / Astra P1-01): Deleting panel "1" drops Tailor seam & allowance cleanly (zero self-stitch on "2"!).
    tri_p, _ = execute_pattern_graph_op(
        sc_r3, operation="BUILD", name="ThreePanelDel", mesh_resolution_mm=90.0,
        panels=[
            {"id": "1", "outline_mm": [[0.0, 0.0], [180.0, 0.0], [180.0, 180.0], [0.0, 180.0]], "zone": "TORSO_FRONT"},
            {"id": "2", "outline_mm": [[0.0, 0.0], [180.0, 0.0], [180.0, 180.0], [0.0, 180.0]], "zone": "TORSO_BACK"},
            {"id": "3", "outline_mm": [[0.0, 0.0], [180.0, 0.0], [180.0, 180.0], [0.0, 180.0]], "zone": "SLEEVE_LEFT"},
        ],
        seams=[{"id": "nat_23", "panel_a": "2", "edge_a": [1, 2], "panel_b": "3", "edge_b": [1, 2]}],
        link_to_collection=True,
    )
    vpm_3 = _vert_panel_map(tri_p.data)
    p1_3 = [v for v, p in vpm_3.items() if p == 0][:2]
    p2_3 = [v for v, p in vpm_3.items() if p == 1][:2]
    apply_seam_canonical(tri_p, seam_pairs=[[p1_3[0], p2_3[0]], [p1_3[1], p2_3[1]]], seam_id="del_seam", allowance_mode="FELLED", allowance_width_mm=12.0)
    execute_pattern_graph_op(sc_r3, operation="DELETE_PANEL", garment_obj=tri_p, panel_id="1")
    gm_del = json.loads(str(tri_p.data["angelo_garment_pattern"]))
    assert "del_seam" not in (gm_del.get("tailor_seam_records") or {}), f"Deleted panel seam survived: {gm_del.get('tailor_seam_records')}"
    tm_del = json.loads(str(tri_p.data["angelo_tailor_v1"]))["seam_allowances"]["del_seam"]
    assert tm_del["seam_verts"] == [], f"Deleted panel allowance kept stale verts: {tm_del}"

    # J2 (Astra P1-02 & P2-01): REMOVE_SEAM(seam_id + seam_pairs) protects native stitch; reapplying FELLED moves allowance!
    nat_x = list(gm_del["seam_pairs"][0])
    vpm_d = _vert_panel_map(tri_p.data)
    p2_d = [v for v, p in vpm_d.items() if p == 0]
    p3_d = [v for v, p in vpm_d.items() if p == 1]
    excl_y = [p2_d[-1], p3_d[-1]]
    apply_seam_canonical(tri_p, seam_id="shared_T", seam_pairs=[nat_x, excl_y], allowance_mode="FELLED", allowance_width_mm=12.0)
    # Reapply shared_T to [nat_x, [p2_d[0], p3_d[0]]] without respecifying allowance -> allowance verts must update!
    alt_y = [p2_d[0], p3_d[0]]
    apply_seam_canonical(tri_p, seam_id="shared_T", seam_pairs=[nat_x, alt_y])
    tm_mv = json.loads(str(tri_p.data["angelo_tailor_v1"]))["seam_allowances"]["shared_T"]
    assert alt_y[0] in tm_mv["panel_a_verts"] and alt_y[1] in tm_mv["panel_b_verts"], f"Reapplied FELLED allowance verts stale: {tm_mv}"
    remove_seam_canonical(tri_p, seam_id="shared_T", seam_pairs=[alt_y])
    gm_j2 = json.loads(str(tri_p.data["angelo_garment_pattern"]))
    sp_j2 = {(min(p[0], p[1]), max(p[0], p[1])) for p in gm_j2["seam_pairs"]}
    assert (min(nat_x[0], nat_x[1]), max(nat_x[0], nat_x[1])) in sp_j2, "REMOVE_SEAM(seam_id+seam_pairs) deleted native stitch!"

    # J3 (Astra P1-04): Rename Old->Renamed, create new Old, Sync Renamed -> keeps same tree owned by Renamed!
    sc_j3a = bpy.data.scenes.new("OldJ3")
    try:
        nt_j3a = sync_ir_to_nodetree(sc_j3a)
        sc_j3a.name = "RenamedJ3"
        sc_j3b = bpy.data.scenes.new("OldJ3")
        try:
            nt_j3a_sync = sync_ir_to_nodetree(sc_j3a)
            assert nt_j3a_sync is nt_j3a, "Sync after rename allocated replacement tree!"
            assert _resolve_owner_scene(nt_j3a) is sc_j3a, "Original tree redirected to new scene!"
        finally:
            bpy.data.scenes.remove(sc_j3b)
    finally:
        bpy.data.scenes.remove(sc_j3a)

    # J4 (Astra P1-05 & P1-07): Rollback preserves foreign pre-existing default PC2 & rolls back modern CURVES without me.update() crash!
    from angelo_agent.deformable_solver_helpers import safe_pc2_filepath
    from angelo_agent.studios.sim_pipeline.executor_rollback import restore_garment_snapshot, restore_hair_snapshot, snapshot_garment_state, snapshot_hair_state
    def_pc2 = Path(safe_pc2_filepath(None, tri_p.name))
    def_pc2.parent.mkdir(parents=True, exist_ok=True)
    had_def_pc2 = def_pc2.is_file()
    prev_def_bytes = def_pc2.read_bytes() if had_def_pc2 else None
    try:
        def_pc2.write_bytes(b"FOREIGN_DOC_PC2_KEEP_ME")
        sn_j4 = snapshot_garment_state(tri_p)
        m_tmp = tri_p.modifiers.new("Angelo_SimCache", "MESH_CACHE")
        m_tmp.cache_format = "PC2"; m_tmp.filepath = str(def_pc2)
        from angelo_agent.deformable_pc2 import _OWNER, _owner
        tri_p[_OWNER] = _owner(m_tmp)
        def_pc2.write_bytes(b"REJECTED_OVERWRITE")
        restore_garment_snapshot(sn_j4)
        assert tri_p.modifiers.get("Angelo_SimCache") is None
        assert def_pc2.is_file() and def_pc2.read_bytes() == b"FOREIGN_DOC_PC2_KEEP_ME", "PC2 rollback deleted foreign default PC2!"
    finally:
        if had_def_pc2 and prev_def_bytes is not None: def_pc2.write_bytes(prev_def_bytes)
        elif def_pc2.is_file(): def_pc2.unlink()

    cd_mod = bpy.data.hair_curves.new("ModernCurvesJ4")
    cd_mod.add_curves([3])
    co_j4 = bpy.data.objects.new("ModernCurvesJ4_Obj", cd_mod)
    sc_r3.collection.objects.link(co_j4)
    co_j4.data["_angelo_cosserat_frames_v1"] = json.dumps({"start_frame": 13, "frames": []})
    sn_hc = snapshot_hair_state(co_j4)
    co_j4.data["_angelo_cosserat_frames_v1"] = json.dumps({"start_frame": 20, "frames": []})
    restore_hair_snapshot(sn_hc)
    assert json.loads(str(co_j4.data["_angelo_cosserat_frames_v1"]))["start_frame"] == 13, "_angelo_cosserat_frames_v1 not restored!"

    # J5 (Neon P1-02/03, Astra P1-08/09, P2-06): Hair-only + airflow + verify_recipe_digest Flow View & standalone strict_frame rollback!
    with tempfile.TemporaryDirectory() as td_j5:
        h_agaf = (Path(td_j5) / "hair_pub.agaf").resolve()
        sc_r3.frame_set(1)
        ir_hj5 = {
            "schema_version": 1, "graph_id": "hair_air_fv", "revision": 7,
            "nodes": [
                {"id": "h1", "type": "HAIR_GROOM", "params": {"object": h_obj.name}},
                {"id": "air_1", "type": "AIR_DOMAIN", "params": {
                    "enabled": True, "preset": "WIND_TUNNEL", "backend": "CPU", "cell_size_m": 0.2,
                    "cache_path": str(h_agaf), "verify_recipe_digest": True, "flow_view_mode": "STREAMLINES",
                }},
                {"id": "solve_ipc", "type": "COUPLED_IPC_SOLVE", "params": {"frames": 2, "start_frame": 1}},
                {"id": "fv_out", "type": "FLOW_VIEW_OUTPUT", "params": {"mode": "STREAMLINES", "keep_for_render": False}},
            ],
            "links": [
                {"from_node": "h1", "from_socket": "geometry", "to_node": "solve_ipc", "to_socket": "hair"},
                {"from_node": "air_1", "from_socket": "airflow", "to_node": "solve_ipc", "to_socket": "airflow"},
                {"from_node": "air_1", "from_socket": "airflow", "to_node": "fv_out", "to_socket": "airflow"},
            ],
        }
        write_scene_pipeline_ir(sc_r3, ir_hj5)
        hj5_res = execute_pipeline_graph(sc_r3, view_layer=sc_r3.view_layers[0])
        assert Path(hj5_res["metrics"]["cache_path"]).resolve() == h_agaf and h_agaf.is_file(), f"Hair deferred cache path wrong: {hj5_res['metrics']}"

        # Standalone strict_frame failure preserves prior valid AGAF!
        prior_bytes_j5 = h_agaf.read_bytes()
        sc_r3.frame_set(13)
        ir_st_fail = {
            "schema_version": 1, "graph_id": "st_fail_fv", "revision": 8,
            "nodes": [
                {"id": "air_1", "type": "AIR_DOMAIN", "params": {
                    "enabled": True, "preset": "WIND_TUNNEL", "backend": "CPU", "cell_size_m": 0.2,
                    "cache_path": str(h_agaf), "strict_frame": True, "flow_view_mode": "STREAMLINES",
                }},
                {"id": "solve_ipc", "type": "COUPLED_IPC_SOLVE", "params": {"frames": 2, "start_frame": 1}},
                {"id": "fv_out", "type": "FLOW_VIEW_OUTPUT", "params": {"mode": "STREAMLINES", "keep_for_render": False}},
            ],
            "links": [
                {"from_node": "air_1", "from_socket": "airflow", "to_node": "solve_ipc", "to_socket": "airflow"},
                {"from_node": "air_1", "from_socket": "airflow", "to_node": "fv_out", "to_socket": "airflow"},
            ],
        }
        write_scene_pipeline_ir(sc_r3, ir_st_fail)
        st_failed = False
        try:
            execute_pipeline_graph(sc_r3, view_layer=sc_r3.view_layers[0])
        except Exception:
            st_failed = True
        assert st_failed and h_agaf.read_bytes() == prior_bytes_j5, "Failed standalone Flow View overwrote previous valid AGAF!"
        sc_r3.frame_set(1)

    # J6 (Neon P1-01 / Astra P2-07): v250_commit_hooks.apply_post_link rewrites newly linked garment cache_path WITHOUT v300_flow_view_overlay!
    from angelo_agent import v250_commit_hooks as _v250_ch
    tri_p.data[DEFORMABLE_META_PROP] = json.dumps({"coupled_airflow": {"cache_path": "/tmp/fake_staged_j6.agaf"}})
    st_j6 = _PipeSNS(
        extras={"v300_published_airflow_rewrites": [({"/tmp/fake_staged_j6.agaf"}, "/tmp/live_j6.agaf")]},
        objects={}, aliases={},
    )
    j_j6 = []
    _v250_ch.apply_post_link(st_j6, sc_r3, j_j6)
    assert json.loads(str(tri_p.data[DEFORMABLE_META_PROP]))["coupled_airflow"]["cache_path"] == "/tmp/live_j6.agaf", "Post-link rewrite skipped without flow_view_overlay!"

    # K1 (Astra P1-04): Legacy CURVE shape-key mute & relative_key faithfully restored on rollback!
    cd_k1 = bpy.data.curves.new("CurveK1", "CURVE")
    sp_k1 = cd_k1.splines.new("POLY")
    sp_k1.points.add(1)
    sp_k1.points[0].co = (0.0, 0.0, 0.0, 1.0); sp_k1.points[1].co = (0.0, 0.0, 0.2, 1.0)
    co_k1 = bpy.data.objects.new("CurveK1_Obj", cd_k1)
    sc_r3.collection.objects.link(co_k1)
    co_k1.shape_key_add(name="Basis", from_mix=False)
    sk_c1 = co_k1.shape_key_add(name="AngeloCosserat_F0001", from_mix=False)
    sk_c1.mute = True
    sk_art_k1 = co_k1.shape_key_add(name="ArtistWave", from_mix=False)
    sk_art_k1.relative_key = sk_c1
    sn_k1 = snapshot_hair_state(co_k1)
    co_k1.shape_key_remove(sk_c1)
    restore_hair_snapshot(sn_k1)
    assert co_k1.data.shape_keys.key_blocks["AngeloCosserat_F0001"].mute is True, "Curve shape-key mute lost on rollback!"
    assert co_k1.data.shape_keys.key_blocks["ArtistWave"].relative_key.name == "AngeloCosserat_F0001", "Curve relative_key lost on rollback!"

    # K2 (Astra P2-01): Overlapping STITCH + ZIPPER seam ownership transfer updates stitch_kinds to ZIPPER!
    me_k2 = bpy.data.meshes.new("SeamKindK2")
    me_k2.from_pydata([(0, 0, 0), (0, 0.1, 0), (0.05, 0, 0), (0.05, 0.1, 0), (-0.1, 0.05, 0), (0.15, 0.05, 0)], [], [[0, 1, 4], [2, 3, 5]])
    o_k2 = bpy.data.objects.new("SeamKindK2_Obj", me_k2)
    sc_r3.collection.objects.link(o_k2)
    me_k2["angelo_garment_pattern"] = json.dumps({"seam_pairs": [], "seam_pair_ids": [], "sim_stitches": [], "stitch_seam_ids": [], "stitch_kinds": []})
    apply_seam_canonical(o_k2, seam_id="base_st", seam_pairs=[[0, 2], [1, 3]], seam_kind="STITCH")
    apply_seam_canonical(o_k2, seam_id="zip_st", seam_pairs=[[0, 2], [1, 3]], seam_kind="ZIPPER")
    remove_seam_canonical(o_k2, seam_id="base_st", seam_pairs=[[0, 2], [1, 3]])
    mk2 = json.loads(str(me_k2["angelo_garment_pattern"]))
    assert mk2["stitch_seam_ids"] == ["zip_st", "zip_st"] and mk2["stitch_kinds"] == ["ZIPPER", "ZIPPER"], f"stitch_kinds not transferred: {mk2}"

    # K3 (Astra P2-03): Same-topology rollback restores REFINE_META_PROP & COARSE_BACKUP_PROP!
    from angelo_agent.studios.ipc_refine.backup import COARSE_BACKUP_PROP, REFINE_META_PROP
    tri_p.data[COARSE_BACKUP_PROP] = "ORIG_BACKUP_TOKEN"
    tri_p.data[REFINE_META_PROP] = json.dumps({"post_refine_digest": "DIG_ORIG"})
    sn_k3 = snapshot_garment_state(tri_p)
    tri_p.data[REFINE_META_PROP] = json.dumps({"post_refine_digest": "DIG_CORRUPT"})
    del tri_p.data[COARSE_BACKUP_PROP]
    restore_garment_snapshot(sn_k3)
    assert tri_p.data.get(COARSE_BACKUP_PROP) == "ORIG_BACKUP_TOKEN" and json.loads(str(tri_p.data[REFINE_META_PROP]))["post_refine_digest"] == "DIG_ORIG"

    # K4 (Astra P2-07 & P2-08 & P2-10): Standalone receipt reports published=True/tmp_path=None; hair-only without AIR_DOMAIN has cache_path=None!
    with tempfile.TemporaryDirectory() as td_k4:
        sa_agaf = (Path(td_k4) / "sa_pub.agaf").resolve()
        sc_r3.frame_set(1)
        ir_sa_k4 = {
            "schema_version": 1, "graph_id": "sa_k4", "revision": 9,
            "nodes": [
                {"id": "air_1", "type": "AIR_DOMAIN", "params": {"enabled": True, "preset": "WIND_TUNNEL", "backend": "CPU", "cell_size_m": 0.25, "cache_path": str(sa_agaf)}},
                {"id": "solve_ipc", "type": "COUPLED_IPC_SOLVE", "params": {"frames": 2, "start_frame": 1}},
            ],
            "links": [{"from_node": "air_1", "from_socket": "airflow", "to_node": "solve_ipc", "to_socket": "airflow"}],
        }
        write_scene_pipeline_ir(sc_r3, ir_sa_k4)
        sa_k4_res = execute_pipeline_graph(sc_r3, view_layer=sc_r3.view_layers[0])
        cinfo_k4 = (sa_k4_res.get("result") or {}).get("cache") or {}
        assert cinfo_k4.get("published") is True and cinfo_k4.get("tmp_path") is None, f"Stale standalone receipt: {cinfo_k4}"

        # Now run hair-only WITHOUT AIR_DOMAIN -> MUST NOT inherit stale scene['angelo_airflow_cache_v1']!
        ir_h_noair = {
            "schema_version": 1, "graph_id": "h_noair", "revision": 10,
            "nodes": [
                {"id": "h1", "type": "HAIR_GROOM", "params": {"object": h_obj.name}},
                {"id": "solve_ipc", "type": "COUPLED_IPC_SOLVE", "params": {"frames": 2, "start_frame": 1}},
            ],
            "links": [{"from_node": "h1", "from_socket": "geometry", "to_node": "solve_ipc", "to_socket": "hair"}],
        }
        write_scene_pipeline_ir(sc_r3, ir_h_noair)
        h_noair_res = execute_pipeline_graph(sc_r3, view_layer=sc_r3.view_layers[0])
        assert h_noair_res["metrics"]["cache_path"] is None, f"Hair-only without AIR_DOMAIN inherited stale cache_path: {h_noair_res['metrics']}"

    # K5 (Neon P1-01 / Astra P2-05): Real v27_physics_ui._build_merged_airflow_cfg honors disconnected_nozzle_objects & muted AIR_NOZZLE!
    from angelo_agent import v27_physics_ui as _v27_ui
    nz_objs_k5 = []
    for nm_k5 in ("JetA_K5", "JetB_K5", "JetM_K5", "JetFree_K5"):
        o_nz = bpy.data.objects.new(nm_k5, None)
        o_nz["angelo_airflow_nozzle_v1"] = True
        o_nz["angelo_nozzle_radius_m"] = 0.2
        sc_r3.collection.objects.link(o_nz)
        nz_objs_k5.append(o_nz)
    sc_r3["angelo_airflow_recipe_v1"] = json.dumps({
        "airflow": {"enabled": True, "nozzles": [{"id": "fan_b", "object": "JetB_K5"}]},
        "disconnected_nozzle_objects": ["JetA_K5"],
    })
    write_scene_pipeline_ir(sc_r3, {
        "schema_version": 1, "graph_id": "k5_ui_noz", "revision": 11,
        "nodes": [
            {"id": "solve_ipc", "type": "COUPLED_IPC_SOLVE"},
            {"id": "air_domain", "type": "AIR_DOMAIN", "params": {"enabled": True}},
            {"id": "nz_b", "type": "AIR_NOZZLE", "params": {"id": "fan_b", "object": "JetB_K5"}},
            {"id": "nz_m", "type": "AIR_NOZZLE", "muted": True, "params": {"id": "fan_m", "object": "JetM_K5"}},
        ],
        "links": [
            {"from_node": "air_domain", "from_socket": "airflow", "to_node": "solve_ipc", "to_socket": "airflow"},
            {"from_node": "nz_b", "from_socket": "field", "to_node": "air_domain", "to_socket": "nozzles"},
            {"from_node": "nz_m", "from_socket": "field", "to_node": "air_domain", "to_socket": "nozzles"},
        ],
    })
    cfg_k5 = _v27_ui._build_merged_airflow_cfg(sc_r3, {"airflow_preset": "HAIR_DRYER"})
    bound_k5 = {nz.get("object") for nz in (cfg_k5.get("nozzles") or ())}
    assert "JetB_K5" in bound_k5 and "JetFree_K5" in bound_k5, f"Missing expected nozzles: {bound_k5}"
    assert "JetA_K5" not in bound_k5 and "JetM_K5" not in bound_k5, f"Disconnected/muted nozzle leaked back in: {bound_k5}"

    # L1 (Neon P1-01 / Astra P1-02): Live saved-.blend PointCache rollback NEVER destroys internal disk cache
    #    OR clobbers external pc.index=2 via Blender's C++ rna_Cache_toggle_disk_cache callback!
    with tempfile.TemporaryDirectory() as td_l1:
        blend_l1 = Path(td_l1) / "saved_l1.blend"
        ext_dir_l1 = Path(td_l1) / "ext_cache_l1"
        ext_dir_l1.mkdir()
        me_l1 = bpy.data.meshes.new("ClothL1_Mesh")
        me_l1.from_pydata([(0, 0, 0), (0.2, 0, 0), (0.2, 0.2, 0), (0, 0.2, 0)], [], [[0, 1, 2, 3]])
        o_l1 = bpy.data.objects.new("ClothL1", me_l1)
        sc_r3.collection.objects.link(o_l1)
        m_int = o_l1.modifiers.new("ClothInt", "CLOTH")
        m_ext = o_l1.modifiers.new("SoftExt", "SOFT_BODY")
        bpy.ops.wm.save_as_mainfile(filepath=str(blend_l1))
        try:
            bc_dir = Path(td_l1) / f"blendcache_{blend_l1.stem}"
            bc_dir.mkdir(exist_ok=True)
            m_int.point_cache.use_disk_cache = True
            m_int.point_cache.use_external = False
            m_int.point_cache.name = "MyClothInt"
            int_f = bc_dir / "MyClothInt_000001_00.bphys"
            int_f.write_bytes(b"BPHYSICS_INT_KEEP")
            other_f = bc_dir / "OtherObj_000001_00.bphys"
            other_f.write_bytes(b"BPHYSICS_OTHER_KEEP")

            m_ext.point_cache.use_disk_cache = False
            m_ext.point_cache.filepath = str(ext_dir_l1)
            m_ext.point_cache.name = "ArtistExt"
            m_ext.point_cache.index = 2
            m_ext.point_cache.use_external = True
            ext_f = ext_dir_l1 / "ArtistExt_000001_02.bphys"
            ext_f.write_bytes(b"BPHYSICS_EXT_KEEP")

            sn_l1 = snapshot_garment_state(o_l1)
            # Mutate both modifiers & add an extra own frame, then roll back!
            (bc_dir / "MyClothInt_000002_00.bphys").write_bytes(b"NEW_TEMP_OWN")
            int_f.write_bytes(b"OVERWRITTEN")
            m_ext.point_cache.use_external = False
            m_ext.point_cache.index = 0
            restore_garment_snapshot(sn_l1)
            assert int_f.is_file() and int_f.read_bytes() == b"BPHYSICS_INT_KEEP", "Live Blender rollback wiped internal .bphys!"
            assert other_f.is_file() and other_f.read_bytes() == b"BPHYSICS_OTHER_KEEP", "Unrelated .bphys deleted!"
            assert not (bc_dir / "MyClothInt_000002_00.bphys").exists(), "Temp own .bphys not cleaned!"
            assert m_ext.point_cache.use_external is True and m_ext.point_cache.index == 2, f"External pc.index clobbered: {m_ext.point_cache.index}"
            assert ext_f.is_file() and ext_f.read_bytes() == b"BPHYSICS_EXT_KEEP", "External .bphys lost!"
        finally:
            bpy.data.objects.remove(o_l1, do_unlink=True)
