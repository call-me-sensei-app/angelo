# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender fixtures for retessellation."""

import suite_isolation  # noqa: F401

import bpy
import json
import tempfile
from pathlib import Path


def verify_retessellation(_mutating_warn_solver, sc_r3):
    from types import SimpleNamespace as _PipeSNS
    from angelo_agent import deformable_solver_ops as _dso
    from unittest.mock import patch as _mp2
    from angelo_agent.studios.sim_pipeline.ops import execute_pipeline_graph
    from angelo_agent.studios.sim_pipeline.node_tree import sync_ir_to_nodetree
    from angelo_agent.studios.sim_pipeline.ir import write_scene_pipeline_ir
    from angelo_agent.garment_pattern_graph_ops import execute_pattern_graph_op
    from angelo_agent.studios.tailor.seam_service import apply_seam_canonical, remove_seam_canonical

    rg_obj, _r_b0 = execute_pattern_graph_op(
        sc_r3, operation="BUILD", name="RetessGarment", mesh_resolution_mm=45.0,
        panels=[
            {"id": "front", "outline_mm": [[0.0, 0.0], [180.0, 0.0], [180.0, 180.0], [0.0, 180.0]], "zone": "TORSO_FRONT"},
            {"id": "back", "outline_mm": [[0.0, 0.0], [180.0, 0.0], [180.0, 180.0], [0.0, 180.0]], "zone": "TORSO_BACK"},
        ],
        seams=[
            {"id": "nat_right", "panel_a": "front", "edge_a": [1, 2], "panel_b": "back", "edge_b": [1, 2]},
        ],
        link_to_collection=True,
    )
    # Find outer left-edge vertices on front (pid=0) and back (pid=1) via metric UV (u minimum per panel).
    def _vert_panel_map(me):
        pid_a = me.attributes.get("angelo_panel_id")
        pvals = [int(d.value) for d in pid_a.data]
        vpm = {}
        for pi, poly in enumerate(me.polygons):
            for vi in poly.vertices:
                vpm.setdefault(int(vi), pvals[pi])
        return vpm
    vpm0 = _vert_panel_map(rg_obj.data)
    f_verts = [v for v, p in vpm0.items() if p == 0]
    b_verts = [v for v, p in vpm0.items() if p == 1]
    fx_min = min(rg_obj.data.vertices[v].co.x for v in f_verts)
    bx_min = min(rg_obj.data.vertices[v].co.x for v in b_verts)
    f_left = sorted([v for v in f_verts if rg_obj.data.vertices[v].co.x <= fx_min + 0.005], key=lambda i: rg_obj.data.vertices[i].co.z)
    b_left = sorted([v for v in b_verts if rg_obj.data.vertices[v].co.x <= bx_min + 0.005], key=lambda i: rg_obj.data.vertices[i].co.z)
    assert len(f_left) >= 2 and len(b_left) >= 2, f"Expected left edge verts on both panels: {f_left}, {b_left}"
    man_pairs = [[f_left[i], b_left[i]] for i in range(min(len(f_left), len(b_left)))]
    apply_seam_canonical(rg_obj, seam_pairs=man_pairs, seam_id="manual_left")

    # Retessellate 45 mm -> 30 mm, then 30 mm -> 25 mm!
    for next_res in (30.0, 25.0):
        execute_pattern_graph_op(
            sc_r3, operation="EDIT_PANEL", garment_obj=rg_obj,
            panels=[{"id": "front"}], mesh_resolution_mm=next_res,
        )
        gmeta_r = json.loads(str(rg_obj.data["angelo_garment_pattern"]))
        rec_ml = (gmeta_r.get("tailor_seam_records") or {}).get("manual_left")
        assert rec_ml and len(rec_ml.get("pairs") or ()) >= 2, f"Retessellated seam lost at {next_res}mm: {rec_ml}"
        vpm_r = _vert_panel_map(rg_obj.data)
        for va, vb in rec_ml["pairs"]:
            assert vpm_r.get(va) != vpm_r.get(vb), f"P0-01 regression at {next_res}mm: intra-panel pair ({va},{vb}) on panel {vpm_r.get(va)}!"

    # H3 (P1-08): Overlapping Tailor seams + native Pattern Graph stitch ownership!
    gmeta_n = json.loads(str(rg_obj.data["angelo_garment_pattern"]))
    nat_pair = list(gmeta_n["seam_pairs"][0])
    apply_seam_canonical(rg_obj, seam_pairs=[nat_pair], seam_id="ov1")
    apply_seam_canonical(rg_obj, seam_pairs=[nat_pair], seam_id="ov2")
    _o_rm, r_rm1 = execute_pattern_graph_op(sc_r3, operation="REMOVE_SEAM", garment_obj=rg_obj, seam_id="ov1")
    assert r_rm1.get("seam_removed"), f"Removing overlapping Tailor seam ov1 must succeed: {r_rm1}"
    remove_seam_canonical(rg_obj, seam_id="ov2")
    gmeta_after = json.loads(str(rg_obj.data["angelo_garment_pattern"]))
    nk = (min(nat_pair[0], nat_pair[1]), max(nat_pair[0], nat_pair[1]))
    sp_keys_after = {(min(p[0], p[1]), max(p[0], p[1])) for p in gmeta_after.get("seam_pairs", ())}
    assert nk in sp_keys_after, "Removing overlapping Tailor seams must preserve native Pattern Graph stitch!"

    # H2 (P0-02): Artist POINT/STRING attribute survives BOTH preflight-refused ADAPTIVE_REFINE AND failed QA rollback!
    str_attr = rg_obj.data.attributes.new("artist_tag", "STRING", "POINT")
    for i_s in range(len(rg_obj.data.vertices)):
        str_attr.data[i_s].value = f"tag_{i_s}".encode("utf-8")
    orig_tags = [str_attr.data[i_s].value for i_s in range(len(rg_obj.data.vertices))]
    ir_ref = {
        "schema_version": 1, "graph_id": "p02_ref", "revision": 1,
        "nodes": [
            {"id": "g1", "type": "GARMENT_INPUT", "params": {"object": rg_obj.name}},
            {"id": "solve_ipc", "type": "COUPLED_IPC_SOLVE", "params": {"frames": 2, "bake_mode": "APPLY_FRAME"}},
            {"id": "ref_1", "type": "ADAPTIVE_REFINE", "params": {"target_object": rg_obj.name, "passes": 1}},
        ],
        "links": [
            {"from_node": "g1", "from_socket": "geometry", "to_node": "solve_ipc", "to_socket": "garment"},
            {"from_node": "solve_ipc", "from_socket": "garment_out", "to_node": "ref_1", "to_socket": "garment"},
        ],
    }
    write_scene_pipeline_ir(sc_r3, ir_ref)
    refused_str = False
    try:
        execute_pipeline_graph(sc_r3, view_layer=sc_r3.view_layers[0])
    except ValueError as exc_str:
        refused_str = "artist_tag" in str(exc_str) or "unsupported" in str(exc_str).lower()
    assert refused_str, "ADAPTIVE_REFINE must refuse mesh with unsupported POINT/STRING attribute"
    assert "artist_tag" in rg_obj.data.attributes, "P0-02 regression: refused ADAPTIVE_REFINE destroyed artist_tag!"
    assert [rg_obj.data.attributes["artist_tag"].data[i_s].value for i_s in range(len(rg_obj.data.vertices))] == orig_tags

    # Also test non-refine QA-failure rollback preserves POINT/STRING attribute in-place!
    ir_qa_str = {
        "schema_version": 1, "graph_id": "p02_qa", "revision": 2,
        "nodes": [
            {"id": "g1", "type": "GARMENT_INPUT", "params": {"object": rg_obj.name}},
            {"id": "solve_ipc", "type": "COUPLED_IPC_SOLVE", "params": {"frames": 2, "bake_mode": "APPLY_FRAME"}},
            {"id": "qa_1", "type": "QUALITY_CHECK", "params": {"max_crossings": 0, "max_penetrations": 0}},
        ],
        "links": [
            {"from_node": "g1", "from_socket": "geometry", "to_node": "solve_ipc", "to_socket": "garment"},
            {"from_node": "solve_ipc", "from_socket": "result", "to_node": "qa_1", "to_socket": "result"},
        ],
    }
    write_scene_pipeline_ir(sc_r3, ir_qa_str)
    qa_str_failed = False
    try:
        with _mp2.object(_dso, "run_deformable_simulation", side_effect=_mutating_warn_solver):
            execute_pipeline_graph(sc_r3, view_layer=sc_r3.view_layers[0])
    except ValueError:
        qa_str_failed = True
    assert qa_str_failed
    assert "artist_tag" in rg_obj.data.attributes, "P0-02 regression: QA rollback destroyed artist_tag!"
    assert [rg_obj.data.attributes["artist_tag"].data[i_s].value for i_s in range(len(rg_obj.data.vertices))] == orig_tags

    # H4: Hair-only execute_pipeline_graph executes cleanly via _Ctx without AttributeError!
    h_cd = bpy.data.curves.new("ReAudit3Hair_Data", type="CURVE")
    h_cd.dimensions = "3D"
    sp_h = h_cd.splines.new("POLY")
    sp_h.points.add(3)
    for pi_h in range(4):
        sp_h.points[pi_h].co = (0.0, 0.0, 1.5 - 0.1 * pi_h, 1.0)
    h_obj = bpy.data.objects.new("ReAudit3Hair", h_cd)
    sc_r3.collection.objects.link(h_obj)
    ir_hair = {
        "schema_version": 1, "graph_id": "hair_only", "revision": 3,
        "nodes": [
            {"id": "h1", "type": "HAIR_GROOM", "params": {"object": h_obj.name}},
            {"id": "solve_ipc", "type": "COUPLED_IPC_SOLVE", "params": {"frames": 2}},
        ],
        "links": [{"from_node": "h1", "from_socket": "geometry", "to_node": "solve_ipc", "to_socket": "hair"}],
    }
    write_scene_pipeline_ir(sc_r3, ir_hair)
    h_out = execute_pipeline_graph(sc_r3, view_layer=sc_r3.view_layers[0])
    assert h_out["metrics"]["mode"] == "HAIR_COSSERAT" and h_out["metrics"]["hair_grooms"] == 1

    # H5: Renamed-scene AngeloSimNodeTree isolation!
    from angelo_agent.studios.sim_pipeline.spec import SCENE_TREE_PROP
    sc_iso_a = bpy.data.scenes.new("IsoSceneA")
    sc_iso_b = bpy.data.scenes.new("IsoSceneB")
    try:
        nt_a = sync_ir_to_nodetree(sc_iso_a)
        sc_iso_a.name = "IsoSceneA_Renamed"
        nt_b = sync_ir_to_nodetree(sc_iso_b)
        assert nt_a.name != nt_b.name, f"Renamed scene tree collision: {nt_a.name} == {nt_b.name}"
        assert sc_iso_a[SCENE_TREE_PROP] == nt_a.name and sc_iso_b[SCENE_TREE_PROP] == nt_b.name
    finally:
        bpy.data.scenes.remove(sc_iso_a)
        bpy.data.scenes.remove(sc_iso_b)

    # H6: v300_airflow_commit_hooks DEFORMABLE_META_PROP rewrite + post-link Flow View replacement + rollback!
    from angelo_agent import v300_airflow_commit_hooks as _v300_air
    from angelo_agent.deformable_solver_spec import DEFORMABLE_META_PROP
    with tempfile.TemporaryDirectory() as td_h6:
        tmp_agaf = (Path(td_h6) / "staged_tmp.agaf").resolve()
        dst_agaf = (Path(td_h6) / "live_dst.agaf").resolve()
        tmp_agaf.write_bytes(b"AGAF0001STAGED_PAYLOAD")
        rg_obj.data[DEFORMABLE_META_PROP] = json.dumps({"coupled_airflow": {"cache_path": str(tmp_agaf)}})
        j_h6, pm_h6, ex_h6 = [], {}, {}
        _v300_air.publish_staged_airflow_cache(
            {"tmp_path": str(tmp_agaf), "dest_path": str(dst_agaf), "explicit_path": str(dst_agaf)},
            sc_r3, ex_h6, j_h6, pm_h6,
        )
        assert dst_agaf.is_file() and pm_h6.get(str(tmp_agaf)) == str(dst_agaf)
        rewritten_cp = json.loads(str(rg_obj.data[DEFORMABLE_META_PROP]))["coupled_airflow"]["cache_path"]
        assert rewritten_cp == str(dst_agaf), f"DEFORMABLE_META_PROP cache_path not rewritten: {rewritten_cp}"
        # Post-link Flow View swap + rollback!
        old_fv_m = bpy.data.meshes.new("FVSwapOld_M"); old_fv_m.from_pydata([(0,0,0),(1,0,0),(0,1,0)],[],[(0,1,2)])
        new_fv_m = bpy.data.meshes.new("FVSwapNew_M"); new_fv_m.from_pydata([(0,0,1),(1,0,1),(0,1,1)],[],[(0,1,2)])
        old_fv = bpy.data.objects.new("Angelo_FlowView_Slice", old_fv_m); old_fv["angelo_flow_view"] = "SLICE_SPEED"
        new_fv = bpy.data.objects.new("Angelo_FlowView_Slice", new_fv_m); new_fv["angelo_flow_view"] = "SLICE_SPEED"
        sc_r3.collection.objects.link(old_fv); sc_r3.collection.objects.link(new_fv)
        assert new_fv.name != "Angelo_FlowView_Slice"
        st_h6 = _PipeSNS(extras={"v300_flow_view_replacements": [("Angelo_FlowView_Slice", new_fv.name)]})
        _v300_air.apply_post_link(st_h6, sc_r3, j_h6)
        assert new_fv.name == "Angelo_FlowView_Slice" and old_fv.name not in sc_r3.objects
        for rb_f in reversed(j_h6):
            rb_f()
        assert old_fv.name == "Angelo_FlowView_Slice" and old_fv.name in sc_r3.objects
        assert not dst_agaf.is_file()
        assert json.loads(str(rg_obj.data[DEFORMABLE_META_PROP]))["coupled_airflow"]["cache_path"] == str(tmp_agaf)

    # H7: Adaptive-refine deferred cache + failing QUALITY_CHECK must NOT publish .agaf or mutate scene cache prop!
    with tempfile.TemporaryDirectory() as td_h7:
        cpath_h7 = Path(td_h7) / "refine_qa_fail.agaf"
        me_h7 = bpy.data.meshes.new("RefineQA_Mesh")
        me_h7.from_pydata([(0,0,1.0),(0.2,0,1.0),(0.2,0.2,1.0),(0,0.2,1.0)], [], [(0,1,2),(0,2,3)])
        me_h7.update()
        g_h7 = bpy.data.objects.new("RefineQA_Garment", me_h7)
        sc_r3.collection.objects.link(g_h7)
        sc_r3.pop("angelo_airflow_cache_v1", None)
        ir_h7 = {
            "schema_version": 1, "graph_id": "ref_qa_defer", "revision": 4,
            "nodes": [
                {"id": "g1", "type": "GARMENT_INPUT", "params": {"object": g_h7.name}},
                {"id": "air_1", "type": "AIR_DOMAIN", "params": {"enabled": True, "preset": "WIND_TUNNEL", "backend": "CPU", "cell_size_m": 0.12, "cache_path": str(cpath_h7)}},
                {"id": "solve_ipc", "type": "COUPLED_IPC_SOLVE", "params": {"frames": 2, "bake_mode": "SHAPE_KEYS"}},
                {"id": "ref_1", "type": "ADAPTIVE_REFINE", "params": {"target_object": g_h7.name, "passes": 1}},
                {"id": "qa_1", "type": "QUALITY_CHECK", "params": {"max_crossings": 0, "max_penetrations": 0}},
            ],
            "links": [
                {"from_node": "g1", "from_socket": "geometry", "to_node": "solve_ipc", "to_socket": "garment"},
                {"from_node": "air_1", "from_socket": "airflow", "to_node": "solve_ipc", "to_socket": "airflow"},
                {"from_node": "solve_ipc", "from_socket": "garment_out", "to_node": "ref_1", "to_socket": "garment"},
                {"from_node": "ref_1", "from_socket": "result", "to_node": "qa_1", "to_socket": "result"},
            ],
        }
        write_scene_pipeline_ir(sc_r3, ir_h7)
        _real_sim_h7 = _dso.run_deformable_simulation
        def _sim_with_crossing_h7(o_t, s_t, **kw_t):
            r_real = _real_sim_h7(o_t, s_t, **kw_t)
            r_real["crossing_edges_final"] = 1
            return r_real
        h7_failed = False
        try:
            with _mp2.object(_dso, "run_deformable_simulation", side_effect=_sim_with_crossing_h7):
                execute_pipeline_graph(sc_r3, view_layer=sc_r3.view_layers[0])
        except ValueError as exc_h7:
            h7_failed = "Quality gate" in str(exc_h7)
        assert h7_failed, "QUALITY_CHECK must fail on crossing_edges_final=1!"
        assert not cpath_h7.is_file(), f"Deferred refine .agaf leaked to disk on QA failure: {cpath_h7}"
        assert "angelo_airflow_cache_v1" not in sc_r3, "Scene cache prop leaked on refine QA failure!"

    # I. Re-Audit #4 live Blender regressions (I1-I5)!
    # I1 (P1-01, P1-02, P1-03): Numeric panel IDs "1"/"2" + 60 mm 3D panel shift + retessellation 45 -> 20 mm preserves seams & allowances!
    num_obj, _ = execute_pattern_graph_op(
        sc_r3, operation="BUILD", name="NumericPanelGarment", mesh_resolution_mm=45.0,
        panels=[
            {"id": "1", "outline_mm": [[0.0, 0.0], [180.0, 0.0], [180.0, 180.0], [0.0, 180.0]], "zone": "TORSO_FRONT"},
            {"id": "2", "outline_mm": [[0.0, 0.0], [180.0, 0.0], [180.0, 180.0], [0.0, 180.0]], "zone": "TORSO_BACK"},
        ],
        seams=[{"id": "nat_num", "panel_a": "1", "edge_a": [1, 2], "panel_b": "2", "edge_b": [1, 2]}],
        link_to_collection=True,
    )
    vpm_n0 = _vert_panel_map(num_obj.data)
    p1_vs = sorted([v for v, p in vpm_n0.items() if p == 0], key=lambda i: (num_obj.data.vertices[i].co.x, num_obj.data.vertices[i].co.z))[:2]
    p2_vs = sorted([v for v, p in vpm_n0.items() if p == 1], key=lambda i: (num_obj.data.vertices[i].co.x, num_obj.data.vertices[i].co.z))[:2]
    apply_seam_canonical(num_obj, seam_pairs=[[p1_vs[0], p2_vs[0]], [p1_vs[1], p2_vs[1]]], seam_id="num_seam", allowance_mode="PRESSED_OPEN", allowance_width_mm=12.0)
    # Shift panel "2" 60 mm in 3D via offset_mm AND retessellate 45 mm -> 20 mm!
    execute_pattern_graph_op(
        sc_r3, operation="EDIT_PANEL", garment_obj=num_obj,
        panels=[{"id": "2", "offset_mm": [0.0, 60.0, 0.0]}], mesh_resolution_mm=20.0,
    )
    gm_n1 = json.loads(str(num_obj.data["angelo_garment_pattern"]))
    rec_ns = (gm_n1.get("tailor_seam_records") or {}).get("num_seam")
    assert rec_ns and len(rec_ns.get("pairs") or ()) >= 2, f"I1 failed: numeric moved panel dropped seam: {rec_ns}"
    vpm_n1 = _vert_panel_map(num_obj.data)
    for va, vb in rec_ns["pairs"]:
        assert vpm_n1.get(va) == 0 and vpm_n1.get(vb) == 1, f"I1 wrong panels for ({va},{vb}): {vpm_n1.get(va)},{vpm_n1.get(vb)}"
    tm_n1 = json.loads(str(num_obj.data["angelo_tailor_v1"]))["seam_allowances"]["num_seam"]
    assert tm_n1["panel_a_verts"] and tm_n1["panel_b_verts"]
    assert all(vpm_n1.get(v) == 0 for v in tm_n1["panel_a_verts"]) and all(vpm_n1.get(v) == 1 for v in tm_n1["panel_b_verts"]), (
        f"I1 P1-03 allowance verts stale after retessellation: {tm_n1}"
    )

    # I2 (Astra P1-04 / Neon P1-01): Replacing overlapping Tailor seam preserves native stitch & syncs seam_pair_ids (zero ghost seam!).
    nat_p0 = list(gm_n1["seam_pairs"][0])
    other_p = [rec_ns["pairs"][0][0], rec_ns["pairs"][0][1]]
    apply_seam_canonical(num_obj, seam_id="edit_ov", seam_pairs=[nat_p0, other_p])
    apply_seam_canonical(num_obj, seam_id="edit_ov", seam_pairs=[other_p])
    gm_ed = json.loads(str(num_obj.data["angelo_garment_pattern"]))
    sp_keys_ed = {(min(p[0], p[1]), max(p[0], p[1])) for p in gm_ed["seam_pairs"]}
    assert (min(nat_p0[0], nat_p0[1]), max(nat_p0[0], nat_p0[1])) in sp_keys_ed, "Editing overlapping Tailor seam deleted native stitch!"
    assert len(gm_ed["seam_pair_ids"]) == len(gm_ed["seam_pairs"]), "seam_pair_ids desynchronized!"
    remove_seam_canonical(num_obj, seam_id="edit_ov")
    remove_seam_canonical(num_obj, seam_id="num_seam")
    gm_clean = json.loads(str(num_obj.data["angelo_garment_pattern"]))
    sp_keys_cl = {(min(p[0], p[1]), max(p[0], p[1])) for p in gm_clean["seam_pairs"]}
    assert (min(other_p[0], other_p[1]), max(other_p[0], other_p[1])) not in sp_keys_cl, "Ghost seam remained after remove!"

    # I3 (Astra P1-08): Renamed scene + new scene with original name -> callback routes strictly to renamed owner!
    from angelo_agent.studios.sim_pipeline.node_tree import _resolve_owner_scene
    sc_rn1 = bpy.data.scenes.new("OrigSceneName")
    try:
        nt_rn1 = sync_ir_to_nodetree(sc_rn1)
        sc_rn1.name = "OrigSceneName_Renamed"
        sc_rn2 = bpy.data.scenes.new("OrigSceneName")
        try:
            assert _resolve_owner_scene(nt_rn1) is sc_rn1, "Renamed scene callback resolved wrong scene!"
        finally:
            bpy.data.scenes.remove(sc_rn2)
    finally:
        bpy.data.scenes.remove(sc_rn1)

    # I4 (Astra P1-06 + P2-05): Staged airflow cache publish updates DEFORMABLE_META_PROP & keeps post_refine_digest valid!
    from angelo_agent.studios.ipc_refine.backup import REFINE_META_PROP, _mesh_digest
    with tempfile.TemporaryDirectory() as td_i4:
        t_i4, d_i4 = (Path(td_i4) / "tmp_i4.agaf").resolve(), (Path(td_i4) / "dst_i4.agaf").resolve()
        t_i4.write_bytes(b"AGAF0001I4_BYTES")
        num_obj.data[DEFORMABLE_META_PROP] = json.dumps({"coupled_airflow": {"cache_path": str(t_i4)}})
        num_obj.data[REFINE_META_PROP] = json.dumps({"post_refine_digest": _mesh_digest(num_obj)})
        j_i4, pm_i4, ex_i4 = [], {}, {}
        _v300_air.publish_staged_airflow_cache(
            {"tmp_path": str(t_i4), "dest_path": str(d_i4), "explicit_path": str(d_i4)},
            sc_r3, ex_i4, j_i4, pm_i4,
        )
        rm_after = json.loads(str(num_obj.data[REFINE_META_PROP]))
        assert rm_after["post_refine_digest"] == _mesh_digest(num_obj), "Staged airflow publish invalidated post_refine_digest!"

    # I5 (Astra P1-05, P1-12, P1-13, P1-15): Seam Pair passthrough + PC2 QA rollback + Hair QA & NURBS rollback!
    with tempfile.TemporaryDirectory() as td_i5:
        pc2_p = (Path(td_i5) / "prior.pc2").resolve()
        pc2_p.write_bytes(b"PRIOR_PC2_CONTENT")
        m_pc2 = g_h7.modifiers.new("Angelo_SimCache", "MESH_CACHE")
        m_pc2.cache_format = "PC2"; m_pc2.filepath = str(pc2_p)
        from angelo_agent.deformable_pc2 import _OWNER, _owner, remove_owned
        g_h7[_OWNER] = _owner(m_pc2)
        ir_sp_pc2 = {
            "schema_version": 1, "graph_id": "sp_pc2", "revision": 5,
            "nodes": [
                {"id": "g1", "type": "GARMENT_INPUT", "params": {"object": g_h7.name}},
                {"id": "sp1", "type": "SEAM_PAIR", "params": {"seam_id": "s_pass"}},
                {"id": "solve_ipc", "type": "COUPLED_IPC_SOLVE", "params": {"frames": 2, "bake_mode": "POINT_CACHE_PC2"}},
                {"id": "qa_1", "type": "QUALITY_CHECK", "params": {"max_crossings": 0, "max_penetrations": 0}},
            ],
            "links": [
                {"from_node": "g1", "from_socket": "geometry", "to_node": "sp1", "to_socket": "geometry"},
                {"from_node": "sp1", "from_socket": "geometry", "to_node": "solve_ipc", "to_socket": "garment"},
                {"from_node": "solve_ipc", "from_socket": "result", "to_node": "qa_1", "to_socket": "result"},
            ],
        }
        write_scene_pipeline_ir(sc_r3, ir_sp_pc2)
        def _pc2_warn_sim(o_t, s_t, **kw_t):
            pc2_p.write_bytes(b"REJECTED_PC2")
            nm_m = o_t.modifiers["Angelo_SimCache"]
            nm_m.cache_format = "PC2"; nm_m.filepath = str(pc2_p)
            return {"status": "WARNING", "frames_simulated": 2, "ipc_unsolved_steps": 1}
        pc2_failed = False
        try:
            with _mp2.object(_dso, "run_deformable_simulation", side_effect=_pc2_warn_sim):
                execute_pipeline_graph(sc_r3, view_layer=sc_r3.view_layers[0])
        except ValueError as exc_pc2:
            pc2_failed = "Quality gate" in str(exc_pc2)
        assert pc2_failed, "GARMENT_INPUT->SEAM_PAIR->COUPLED_IPC_SOLVE must execute garment and hit QA gate!"
        assert pc2_p.read_bytes() == b"PRIOR_PC2_CONTENT", "Failed QA did not restore prior PC2 file bytes!"
        assert g_h7.modifiers.get("Angelo_SimCache") is not None and g_h7.modifiers["Angelo_SimCache"].filepath == str(pc2_p)

        remove_owned(g_h7)
        assert g_h7.modifiers.get("Angelo_SimCache") is None and _OWNER not in g_h7

    # Hair NURBS QA gate & rollback!
    nh_cd = bpy.data.curves.new("ReAudit4NurbsHair_Data", type="CURVE")
    nh_cd.dimensions = "3D"
    sp_n = nh_cd.splines.new("NURBS")
    sp_n.points.add(3)
    for pi_n in range(4):
        sp_n.points[pi_n].co = (1.0, 0.0, 1.5 - 0.1 * pi_n, 1.0)
    nh_obj = bpy.data.objects.new("ReAudit4NurbsHair", nh_cd)
    sc_r3.collection.objects.link(nh_obj)
    ir_nh = {
        "schema_version": 1, "graph_id": "hair_qa_rb", "revision": 6,
        "nodes": [
            {"id": "h1", "type": "HAIR_GROOM", "params": {"object": nh_obj.name}},
            {"id": "solve_ipc", "type": "COUPLED_IPC_SOLVE", "params": {"frames": 2, "start_frame": 5}},
            {"id": "qa_1", "type": "QUALITY_CHECK", "params": {"max_crossings": 0, "max_penetrations": 0}},
        ],
        "links": [
            {"from_node": "h1", "from_socket": "geometry", "to_node": "solve_ipc", "to_socket": "hair"},
            {"from_node": "solve_ipc", "from_socket": "result", "to_node": "qa_1", "to_socket": "result"},
        ],
    }
    write_scene_pipeline_ir(sc_r3, ir_nh)
    from angelo_agent.studios.hair_dynamics import ops as _hd_ops
    def _hair_warn_mut(ctx_h, op_h):
        assert op_h["parameters"]["frame_start"] == 5
        nh_obj.data.splines[0].points[0].co = (1.0, 1.0, 1.5, 1.0)
        return {"ok": True, "details": {"status": "WARNING", "unsolved": 2, "through": 1}}
    hair_qa_failed = False
    try:
        with _mp2.object(_hd_ops, "apply_hair_dynamics_sim", side_effect=_hair_warn_mut):
            execute_pipeline_graph(sc_r3, view_layer=sc_r3.view_layers[0])
    except ValueError as exc_hq:
        hair_qa_failed = "Quality gate" in str(exc_hq)
    assert hair_qa_failed, "Hair solve must NOT bypass connected QUALITY_CHECK gate!"
    assert tuple(round(v, 4) for v in nh_obj.data.splines[0].points[0].co) == (1.0, 0.0, 1.5, 1.0), "Failed hair QA did not roll back NURBS point!"

    # J. Re-Audit #5 live Blender regressions (J1-J6)!
    return _vert_panel_map, h_obj
