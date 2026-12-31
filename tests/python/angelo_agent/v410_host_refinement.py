# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host checks for refinement."""

import suite_isolation  # noqa: F401

import json
import numpy as np
import unittest
from v410_host_fixture import ADDON_PARENT, _ensure_fake_card_view


class TestRefinementRegressions(unittest.TestCase):
    def test_reaudit3_all_p0_p1_regressions_host(self):
        import base64, zlib
        from types import SimpleNamespace as _SNS
        from angelo_agent.studios.airflow.bridge import AirflowSession, airflow_backend_summary
        from angelo_agent.studios.airflow.spec import resolve_airflow_settings
        from angelo_agent.studios.ipc_refine.backup_validate import b64_encode, decode_and_validate_backup
        from angelo_agent.studios.sim_pipeline.executor_helpers import check_quality_gates, collect_reachable_downstream
        from angelo_agent.studios.sim_pipeline.ir import patch_pipeline_ir, sync_ir_from_scene
        from angelo_agent.studios.sim_pipeline.ops import _active_graph_maps, handle_sim_pipeline_op, sync_ir_airflow_to_scene

        # 1. Native exact face-aligned impermeable cloth sheet (z=0.5, dx=0.125) couples pressure lift & momentum!
        caps = airflow_backend_summary()
        if caps["available"]:
            verts = np.array([[0.25, 0.25, 0.5], [0.75, 0.25, 0.5], [0.75, 0.75, 0.5], [0.25, 0.75, 0.5]], dtype=np.float32)
            tris = np.array([[0, 1, 2], [0, 2, 3]], dtype=np.int32)
            vel = np.zeros_like(verts)
            masses = np.full(4, 0.01, dtype=np.float32)  # 0.16 kg/m^2 cotton on 0.25 m^2 sheet
            backends = ["CPU"] + (["METAL"] if caps.get("has_metal") else [])
            fz_by_bk = {}
            for bk in backends:
                s = AirflowSession(nx=8, ny=8, nz=8, dx=0.125, domain_min=(0, 0, 0), cloth_permeability=0.0, two_way=True, backend=bk)
                try:
                    out = None
                    for _st in range(3):
                        out = s.step_coupled(frame_dt=0.02, ambient_wind=(0.0, 0.0, 6.0), cloth_pos=verts, cloth_vel=vel, cloth_tris=tris, cloth_vert_mass=masses)
                    mean_fz = float(np.mean(out["cloth_pull"][:, 2]))
                    fz_by_bk[bk] = mean_fz
                    self.assertGreater(mean_fz, 1.5, f"{bk}: face-aligned impermeable sheet missed upward pressure lift ({mean_fz})")
                    self.assertLess(float(out["stats"]["impulse_balance_rel"]), 1e-4, f"{bk}: impulse balance failed ({out['stats']})")
                finally:
                    s.close()
            if "CPU" in fz_by_bk and "METAL" in fz_by_bk:
                self.assertAlmostEqual(fz_by_bk["CPU"], fz_by_bk["METAL"], delta=1e-2)

        # 2. backup_validate strictly rejects null/bool/negative mat_idx and null poly_smooth.
        def _pack(d):
            return base64.b64encode(zlib.compress(json.dumps(d).encode("utf-8"))).decode("ascii")
        v3 = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], dtype=np.float32)
        for bad in ({"mat_idx": [None]}, {"mat_idx": [True]}, {"mat_idx": [-1]}, {"poly_smooth": [None]}):
            with self.assertRaises(ValueError):
                decode_and_validate_backup(_pack({"n_verts": 3, "verts_b64": b64_encode(v3), "polys": [[0, 1, 2]], **bad}))

        # 3. Lossless AIR_NOZZLE + AIR_DOMAIN + Flow View sync & persistent last-nozzle disconnect!
        class _FakeSc(dict):
            objects = []
        sc_n = _FakeSc(angelo_airflow_recipe_v1=json.dumps({
            "airflow": {
                "enabled": True, "preset": "HAIR_DRYER", "backend": "CPU",
                "flow_view_mode": "SLICE_SPEED", "slice_axis": "X", "slice_fraction": 0.25,
                "streamline_count": 48, "tracer_count": 120,
                "verify_recipe_digest": True, "strict_frame": True, "keep_for_render": True,
                "nozzles": [{
                    "id": "slot_top", "shape": "SLOT", "position": [0.1, 0.2, 0.3], "direction": [0, 0, 1],
                    "velocity_mps": [0, 0, 9.0], "slot_height_m": 0.07, "inherit_motion": True,
                    "active": False, "start_frame": 3, "end_frame": 18,
                }],
            },
        }))
        ir_n = sync_ir_from_scene(sc_n)
        sc_n["angelo_sim_pipeline_v1"] = json.dumps(ir_n)
        handle_sim_pipeline_op(
            _SNS(scene=sc_n, track_id=None, extras={}),
            {"parameters": {"operation": "PATCH_PIPELINE", "pipeline_patch": {"set_params": {"solve_ipc": {"frames": 12}}}}},
        )
        af_rt = json.loads(sc_n["angelo_airflow_recipe_v1"])["airflow"]
        self.assertEqual(af_rt["flow_view_mode"], "SLICE_SPEED")
        self.assertEqual(af_rt["slice_axis"], "X")
        self.assertAlmostEqual(af_rt["slice_fraction"], 0.25, places=4)
        self.assertTrue(af_rt["verify_recipe_digest"] and af_rt["strict_frame"] and af_rt["keep_for_render"])
        self.assertEqual(len(af_rt["nozzles"]), 1)
        nz0 = af_rt["nozzles"][0]
        self.assertEqual(nz0["id"], "slot_top")
        self.assertAlmostEqual(nz0["slot_height_m"], 0.07, places=4)
        self.assertTrue(nz0["inherit_motion"])
        self.assertFalse(nz0["active"])
        self.assertEqual((nz0["start_frame"], nz0["end_frame"]), (3, 18))

        # Disconnect final nozzle from HAIR_DRYER domain -> MUST persist nozzles=[] even across resolve_airflow_settings!
        ir_cur = json.loads(sc_n["angelo_sim_pipeline_v1"])
        nz_id = next(n["id"] for n in ir_cur["nodes"] if n["type"] == "AIR_NOZZLE")
        handle_sim_pipeline_op(
            _SNS(scene=sc_n, track_id=None, extras={}),
            {"parameters": {"operation": "PATCH_PIPELINE", "pipeline_patch": {"remove_links": [
                {"from_node": nz_id, "from_socket": "field", "to_node": "air_domain", "to_socket": "nozzles"},
            ]}}},
        )
        af_disc = json.loads(sc_n["angelo_airflow_recipe_v1"])["airflow"]
        self.assertEqual(af_disc["nozzles"], [])
        self.assertEqual(resolve_airflow_settings(af_disc)["nozzles"], [])

        # 4. Downstream BFS catches Solve -> Finished View -> Quality Check!
        ir_chain = {
            "schema_version": 1, "graph_id": "chain", "revision": 1,
            "nodes": [
                {"id": "solve_ipc", "type": "COUPLED_IPC_SOLVE"},
                {"id": "fv_1", "type": "FINISHED_VIEW"},
                {"id": "qa_1", "type": "QUALITY_CHECK", "params": {"max_crossings": 0, "max_penetrations": 0}},
            ],
            "links": [
                {"from_node": "solve_ipc", "from_socket": "garment_out", "to_node": "fv_1", "to_socket": "garment"},
                {"from_node": "fv_1", "from_socket": "result", "to_node": "qa_1", "to_socket": "result"},
            ],
        }
        an_c, _in_c, out_c = _active_graph_maps(ir_chain)
        _r_c, fv_c, qa_c, _fl_c = collect_reachable_downstream(["solve_ipc"], an_c, out_c)
        self.assertEqual([n["id"] for n in fv_c], ["fv_1"])
        self.assertEqual([n["id"] for n in qa_c], ["qa_1"])
        with self.assertRaises(ValueError):
            check_quality_gates(qa_c, {"status": "WARNING", "crossing_edges_final": 0}, None, [], None)

        # 5. Physics UI explicit {"enabled": False} overrides persisted enabled scene recipe!
        self.assertFalse(resolve_airflow_settings({"enabled": False, "preset": "HAIR_DRYER"})["enabled"])
        p_ui_src = (ADDON_PARENT / "angelo_agent" / "v27_physics_ui.py").read_text(encoding="utf-8")
        self.assertIn('{"enabled": False}', p_ui_src)
        a_ops_src = (ADDON_PARENT / "angelo_agent" / "studios" / "airflow" / "ops.py").read_text(encoding="utf-8")
        self.assertIn('if raw_airflow.get("enabled") is False:', a_ops_src)

    def test_reaudit4_all_p1_regressions_host(self):
        import base64, zlib
        from types import SimpleNamespace as _SNS
        from unittest.mock import patch
        from angelo_agent import action_catalog, v27_physics_card as vpc
        from angelo_agent.studios.airflow.bridge import AirflowSession, airflow_backend_summary
        from angelo_agent.studios.airflow.emitters import resolve_frame_nozzles
        from angelo_agent.studios.ipc_refine.backup_validate import b64_encode, decode_and_validate_backup
        from angelo_agent.studios.sim_pipeline.ir import sync_ir_from_scene, validate_pipeline_ir
        from angelo_agent.studios.sim_pipeline.ops import handle_sim_pipeline_op

        class _FakeSc(dict):
            objects = []

        # 1. Analytic nozzle orientation/position & follow_transform=False & slot_height_m=6.0 survive round-trip (P1-09, P2-07).
        sc_nz = _FakeSc(angelo_airflow_recipe_v1=json.dumps({
            "airflow": {
                "enabled": True, "preset": "CUSTOM", "backend": "CPU",
                "nozzles": [
                    {"id": "jet1", "shape": "CONE", "position": [0.0, 0.0, 1.0], "velocity_mps": [10.0, 0.0, 0.0], "velocity_space": "LOCAL"},
                    {"id": "slot_big", "shape": "SLOT", "slot_height_m": 6.0, "follow_transform": False, "velocity_mps": [0.0, 0.0, 5.0]},
                ],
            },
        }))
        ir_nz = sync_ir_from_scene(sc_nz)
        self.assertTrue(validate_pipeline_ir(ir_nz)["valid"])
        sc_nz["angelo_sim_pipeline_v1"] = json.dumps(ir_nz)
        handle_sim_pipeline_op(
            _SNS(scene=sc_nz, track_id=None, extras={}),
            {"parameters": {"operation": "PATCH_PIPELINE", "pipeline_patch": {"set_params": {"solve_ipc": {"frames": 10}}}}},
        )
        nz_out = json.loads(sc_nz["angelo_airflow_recipe_v1"])["airflow"]["nozzles"]
        self.assertEqual(len(nz_out), 2)
        self.assertNotIn("direction", nz_out[0])
        self.assertFalse(nz_out[1]["follow_transform"])
        # Resolved analytic jet1 must aim along +X (NOT rotated to +Y/+Z!).
        rn_j, _ = resolve_frame_nozzles([nz_out[0]], frame=1)
        xf = rn_j[0]["xform_row_major"]
        # Local +Z column is (xf[2], xf[6], xf[10]); must point along +X!
        self.assertGreater(xf[2], 0.99)

        # 2. Disabled nozzle active=False emits ZERO cells/velocity (P1-10) & large tracer dt stays bounded (P2-08).
        rn_off, _ = resolve_frame_nozzles([{"id": "off", "shape": "CONE", "active": False, "velocity_mps": [0, 0, 10]}], frame=1)
        self.assertFalse(rn_off[0]["active"])
        if airflow_backend_summary()["available"]:
            s_off = AirflowSession(nx=8, ny=8, nz=8, dx=0.125, domain_min=(0, 0, 0), backend="CPU")
            try:
                r_off = s_off.step_coupled(frame_dt=0.02, nozzles=rn_off)
                self.assertEqual(r_off["stats"]["nozzle_cells"], 0)
                self.assertAlmostEqual(r_off["stats"]["max_speed_mps"], 0.0, places=5)
                # Large dt tracer advection must not overflow int32_t cast.
                s_off.step_coupled(frame_dt=0.02, ambient_wind=(0.0, 0.0, 6.0))
                tp, sp = s_off.advect_tracers(np.array([[0.3, 0.3, 0.3]], dtype=np.float32), dt=2.0e7)
                self.assertTrue(np.all(np.isfinite(tp)) and np.all(np.isfinite(sp)))
            finally:
                s_off.close()

        # 3. Disconnecting nozzle A from A/B graph keeps B connected across reopen (P1-11).
        ir_ab = json.loads(sc_nz["angelo_sim_pipeline_v1"])
        nid_a = next(n["id"] for n in ir_ab["nodes"] if n["type"] == "AIR_NOZZLE" and n["params"]["id"] == "jet1")
        nid_b = next(n["id"] for n in ir_ab["nodes"] if n["type"] == "AIR_NOZZLE" and n["params"]["id"] == "slot_big")
        handle_sim_pipeline_op(
            _SNS(scene=sc_nz, track_id=None, extras={}),
            {"parameters": {"operation": "PATCH_PIPELINE", "pipeline_patch": {"remove_links": [
                {"from_node": nid_a, "from_socket": "field", "to_node": "air_domain", "to_socket": "nozzles"},
            ]}}},
        )
        ir_reopen = sync_ir_from_scene(sc_nz)
        self.assertTrue(any(l["from_node"] == nid_b and l["to_node"] == "air_domain" for l in ir_reopen["links"]))

        # 4. Save As foreign cache_path stays cleared across MULTIPLE unrelated patches (P1-07).
        sc_sa = _FakeSc(
            angelo_airflow_recipe_v1=json.dumps({"doc_path": "/A.blend", "airflow": {"enabled": True, "cache_path": "/A.agaf"}}),
            angelo_airflow_cache_doc="/A.blend",
            angelo_sim_pipeline_v1=json.dumps({
                "schema_version": 1, "graph_id": "sa", "revision": 1,
                "nodes": [
                    {"id": "solve_ipc", "type": "COUPLED_IPC_SOLVE"},
                    {"id": "air_domain", "type": "AIR_DOMAIN", "params": {"enabled": True, "cache_path": "/A.agaf"}},
                ],
                "links": [{"from_node": "air_domain", "from_socket": "airflow", "to_node": "solve_ipc", "to_socket": "airflow"}],
            }),
        )
        for fr_i in (10, 14):
            handle_sim_pipeline_op(
                _SNS(scene=sc_sa, track_id=None, extras={}),
                {"parameters": {"operation": "PATCH_PIPELINE", "pipeline_patch": {"set_params": {"solve_ipc": {"frames": fr_i}}}}},
            )
        self.assertIsNone(json.loads(sc_sa["angelo_airflow_recipe_v1"])["airflow"].get("cache_path"))
        ad_after = next(n for n in json.loads(sc_sa["angelo_sim_pipeline_v1"])["nodes"] if n["id"] == "air_domain")
        self.assertEqual(ad_after["params"]["cache_path"], "")

        # 5. backup_validate rejects null mat_idx/poly_smooth tables and poly_smooth=[-1] (P2-06).
        def _pack(d):
            return base64.b64encode(zlib.compress(json.dumps(d).encode("utf-8"))).decode("ascii")
        v3 = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], dtype=np.float32)
        for bad in ({"mat_idx": None}, {"poly_smooth": None}, {"poly_smooth": [-1]}):
            with self.assertRaises(ValueError):
                decode_and_validate_backup(_pack({"n_verts": 3, "verts_b64": b64_encode(v3), "polys": [[0, 1, 2]], **bad}))

        # 6. PATCH_PIPELINE schema accepts domain_bounds (6 floats), FIELD_EXPR.nodes AST, and update_nodes[].params (Neon P1-03).
        for pp in (
            {"set_params": {"air_domain": {"domain_bounds": [-1, -1, 0, 1, 1, 2]}}},
            {"set_params": {"field_expr_0": {"nodes": [{"id": "c0", "op": "CONSTANT", "value": 4.0}, {"id": "p0", "op": "CURVE", "inputs": ["c0"], "points": [[0.0, 0.0], [1.0, 1.0]]}]}}},
            {"update_nodes": [{"id": "air_domain", "params": {"cell_size_m": 0.05}}]},
        ):
            action_catalog.validate_operation({"kind": "multiphysics_coupled_sim", "target": "scn:Scene", "parameters": {"operation": "PATCH_PIPELINE", "pipeline_patch": pp}})

        # 7. V27PhysicsCard enables "multiphysics" when enable_airflow=True even with no active mesh (Neon P1-04) & SLICE_ARROWS controls (Neon P2).
        class _NoMeshSrc:
            def snapshot(self): return vpc.Snapshot(mesh_name="", selected_count=0, has_physics_mod=False)
            def apply(self, *_a, **_kw): return (True, "ok", "OK", "")
        view = _ensure_fake_card_view()
        vc = vpc.V27PhysicsCard(_NoMeshSrc())
        vc.ipc_open = True; vc.enable_airflow = True; vc.flow_view_mode = "SLICE_ARROWS"
        built_arr = vc._build(view, 1.0, 1280, None, vc.source.snapshot(), folded=False)
        self.assertTrue(any(h[4] == "multiphysics" for h in built_arr.hits), "Run Multi-Physics must be clickable when enable_airflow=True even with no active mesh!")
        vc.flow_view_mode = "STREAMLINES"
        built_str = vc._build(view, 1.0, 1280, None, vc.source.snapshot(), folded=False)
        self.assertGreater(built_arr.height(), built_str.height(), "SLICE_ARROWS must expose slice axis/fraction controls!")

    def test_reaudit5_all_p1_regressions_host(self):
        from types import SimpleNamespace as _SNS
        from angelo_agent.studios.sim_pipeline.ir import record_simulation_result, sync_ir_from_scene
        from angelo_agent.studios.sim_pipeline.ops import handle_sim_pipeline_op, restore_result_by_id, sync_ir_airflow_to_scene
        from angelo_agent.studios.sim_pipeline.spec import PARAM_CONSTRAINTS

        class _FakeSc(dict):
            objects = []

        # 1. Neon P1-05: Save As preserves a newly patched explicit cache_path (while still purging inherited /A.agaf!).
        sc_exp = _FakeSc(
            angelo_airflow_recipe_v1=json.dumps({"doc_path": "/A.blend", "airflow": {"enabled": True, "cache_path": "/A.agaf"}}),
            angelo_airflow_cache_doc="/A.blend",
            angelo_sim_pipeline_v1=json.dumps({
                "schema_version": 1, "graph_id": "sa_exp", "revision": 1,
                "nodes": [
                    {"id": "solve_ipc", "type": "COUPLED_IPC_SOLVE"},
                    {"id": "air_domain", "type": "AIR_DOMAIN", "params": {"enabled": True, "cache_path": "/A.agaf"}},
                ],
                "links": [{"from_node": "air_domain", "from_socket": "airflow", "to_node": "solve_ipc", "to_socket": "airflow"}],
            }),
        )
        handle_sim_pipeline_op(
            _SNS(scene=sc_exp, track_id=None, extras={}),
            {"parameters": {"operation": "PATCH_PIPELINE", "pipeline_patch": {"set_params": {"air_domain": {"cache_path": "/B_explicit_new.agaf"}}}}},
        )
        self.assertEqual(json.loads(sc_exp["angelo_airflow_recipe_v1"])["airflow"]["cache_path"], "/B_explicit_new.agaf")

        # 2. Astra P1-03: restore_result_by_id from foreign doc clears foreign cache_path!
        ir_a = {
            "schema_version": 1, "graph_id": "res_a", "revision": 1,
            "nodes": [
                {"id": "solve_ipc", "type": "COUPLED_IPC_SOLVE"},
                {"id": "air_domain", "type": "AIR_DOMAIN", "params": {"enabled": True, "cache_path": "/A.agaf"}},
            ],
            "links": [{"from_node": "air_domain", "from_socket": "airflow", "to_node": "solve_ipc", "to_socket": "airflow"}],
        }
        sc_rr = _FakeSc(angelo_airflow_cache_doc="/A.blend")
        rec_a, _ = record_simulation_result(sc_rr, ir_a, {"frames_simulated": 4}, solve_id="solve_doc_a")
        store_rr = json.loads(sc_rr["angelo_sim_results_v1"])
        store_rr[0]["doc_path"] = "/A.blend"
        sc_rr["angelo_sim_results_v1"] = json.dumps(store_rr)
        restore_result_by_id(sc_rr, "solve_doc_a", sync_node_tree=False)
        self.assertIsNone(json.loads(sc_rr["angelo_airflow_recipe_v1"])["airflow"].get("cache_path"))

        # 3. Astra P2-08: Agent-authored nozzle id="fan" never duplicates across repeated syncs; disconnected JetA persisted!
        sc_dup = _FakeSc(angelo_sim_pipeline_v1=json.dumps({
            "schema_version": 1, "graph_id": "dup", "revision": 1,
            "nodes": [
                {"id": "solve_ipc", "type": "COUPLED_IPC_SOLVE"},
                {"id": "air_domain", "type": "AIR_DOMAIN", "params": {"enabled": True}},
                {"id": "fan", "type": "AIR_NOZZLE", "params": {"id": "fan", "object": "JetB"}},
                {"id": "nz_a", "type": "AIR_NOZZLE", "params": {"id": "JetA", "object": "JetA"}},
            ],
            "links": [
                {"from_node": "air_domain", "from_socket": "airflow", "to_node": "solve_ipc", "to_socket": "airflow"},
                {"from_node": "fan", "from_socket": "field", "to_node": "air_domain", "to_socket": "nozzles"},
            ],
        }))
        for _ in range(3):
            ir_d = json.loads(sc_dup["angelo_sim_pipeline_v1"])
            sync_ir_airflow_to_scene(sc_dup, ir_d)
            ir_d2 = sync_ir_from_scene(sc_dup)
            sc_dup["angelo_sim_pipeline_v1"] = json.dumps(ir_d2)
        nz_nodes = [n for n in json.loads(sc_dup["angelo_sim_pipeline_v1"])["nodes"] if n["type"] == "AIR_NOZZLE" and n["params"].get("id") == "fan"]
        self.assertEqual(len(nz_nodes), 1, f"Agent nozzle 'fan' duplicated: {nz_nodes}")
        rblob_d = json.loads(sc_dup["angelo_airflow_recipe_v1"])
        self.assertIn("JetA", rblob_d.get("disconnected_nozzle_objects") or ())

        # 4. Astra P2-03 & Neon P1-01: fold_stiffness_mult bounds aligned [0.5, 40.0] & v250_commit_hooks dispatches post-link rewrites!
        self.assertEqual(PARAM_CONSTRAINTS["SEAM_ALLOWANCE"]["fold_stiffness_mult"], ("float", 0.5, 40.0))
        v250_src = (ADDON_PARENT / "angelo_agent" / "v250_commit_hooks.py").read_text(encoding="utf-8")
        self.assertIn("v300_published_airflow_rewrites", v250_src)
