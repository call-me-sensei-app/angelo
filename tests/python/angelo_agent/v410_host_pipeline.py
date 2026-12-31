# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host checks for pipeline."""

import suite_isolation  # noqa: F401

import json
import numpy as np
import tempfile
import unittest
from pathlib import Path


class TestAuditFixRegressionsAndSimPipelineIR(unittest.TestCase):
    def test_agaf_f16_overflow_promotion_strict_frame_and_nan_rejection(self):
        from angelo_agent.studios.airflow.cache import (
            AirflowCacheError,
            AirflowCacheWriter,
            inspect_airflow_cache,
            read_airflow_cache_frame,
        )

        with tempfile.TemporaryDirectory() as td:
            cpath = Path(td) / "hi_vel.agaf"
            w = AirflowCacheWriter(
                cpath, nx=2, ny=2, nz=2, dx=0.1,
                domain_min=(0.0, 0.0, 0.0), recipe_digest="abc",
            )
            vel_hi = np.full((2, 2, 2, 3), 70000.0, dtype=np.float32)
            p_zero = np.zeros((2, 2, 2), dtype=np.float32)
            s_zero = np.zeros((2, 2, 2), dtype=np.uint8)
            w.append_frame(1, vel_hi, p_zero, s_zero)
            with self.assertRaises(AirflowCacheError):
                w.append_frame(2, np.full((2, 2, 2, 3), np.nan, dtype=np.float32), p_zero, s_zero)
            w.finalize(publish=True)
            info = inspect_airflow_cache(cpath)
            self.assertEqual(info["meta"].get("pressure_unit"), "Pa")
            self.assertEqual(info["meta"].get("frame_dtypes", {}).get("1"), "f4")
            fr = read_airflow_cache_frame(cpath, 1, strict_frame=True)
            self.assertTrue(np.all(np.isfinite(fr["vel"])))
            self.assertAlmostEqual(float(fr["vel"][0, 0, 0, 0]), 70000.0, places=1)
            with self.assertRaises(AirflowCacheError):
                read_airflow_cache_frame(cpath, 99, strict_frame=True)

    def test_resolution_independent_allowance_mass_and_flat_fold_floor(self):
        from angelo_agent.studios.ipc_refine.subdivision import compute_fold_indicators, subdivide_conforming_red_green
        from angelo_agent.studios.tailor.allowance import compile_tailor_ipc_maps

        class _FM(dict):
            def __init__(self, nv):
                super().__init__()
                self.vertices = [0] * nv
                self.polygons = []
        class _FO:
            def __init__(self, me):
                self.data = me; self.type = "MESH"; self.name = "G"

        # Coarse (2 tris) vs Fine (32 tris) identical 0.2 x 0.2 m panel with 12 mm allowance along x = 0.0 -> same mass!
        def _panel_mass(n):
            v = np.array([[i * 0.2 / n, j * 0.2 / n, 0.0] for j in range(n + 1) for i in range(n + 1)], dtype=np.float64)
            t = []
            for j in range(n):
                for i in range(n):
                    k = j * (n + 1) + i
                    t.append([k, k + 1, k + n + 2]); t.append([k, k + n + 2, k + n + 1])
            t = np.asarray(t, dtype=np.int32)
            seam_vs = [j * (n + 1) for j in range(n + 1)]
            me = _FM(len(v))
            me["angelo_tailor_v1"] = json.dumps({"seam_allowances": {"s0": {
                "seam_verts": seam_vs, "allowance_mode": "PRESSED_OPEN", "allowance_width_mm": 12.0, "allowance_side": "BOTH",
            }}})
            tm = compile_tailor_ipc_maps(_FO(me), v, t, base_areal_density=0.20)
            return float(np.sum(tm["extra_mass_kg"]))

        m_coarse, m_fine = _panel_mass(1), _panel_mass(4)
        self.assertGreater(m_coarse, 1e-6)
        self.assertAlmostEqual(m_coarse, m_fine, delta=m_fine * 0.08)

        # Flat sheet with 1e-5 rad FP jitter MUST score 0.0 (below 0.05 rad physical floor -> zero false refinement!).
        v_fl = np.array([[0, 0, 0], [0.1, 0, 0], [0.1, 0.1, 0], [0, 0.1, 0]], dtype=np.float64)
        t_fl = np.array([[0, 1, 2], [0, 2, 3]], dtype=np.int32)
        v_jit = v_fl.copy(); v_jit[2, 2] = 1e-6
        ind_fl = compute_fold_indicators([v_fl, v_jit], t_fl, rest_verts=v_fl)
        self.assertEqual(max(ind_fl.values()), 0.0)

        # Collider clearance guard rejects split midpoint pinching a nearby collider triangle!
        v_cl = np.array([[0.0, 0.0, 0.0], [0.1, 0.0, 0.0], [0.05, 0.1, 0.0]], dtype=np.float64)
        t_cl = np.array([[0, 1, 2]], dtype=np.int32)
        col_v = np.array([[0.0, -0.05, 0.0004], [0.1, -0.05, 0.0004], [0.05, 0.05, 0.0004]], dtype=np.float64)
        col_t = np.array([[0, 1, 2]], dtype=np.int32)
        sub_c = subdivide_conforming_red_green(
            v_cl, t_cl, {(0, 1): 1.0}, rest_verts=v_cl, max_tris=6, min_edge_len_m=0.003,
            clearance_m=0.002, collider_tris_world=(col_v, col_t),
        )
        self.assertFalse(sub_c["refined"])
        self.assertGreaterEqual(sub_c["skipped_clearance"], 1)

    def test_unified_sim_pipeline_ir_validation_patch_plan_and_results(self):
        from angelo_agent.studios.sim_pipeline.ir import (
            compare_results, compute_pipeline_digest, default_pipeline_ir, diff_pipeline_digests,
            patch_pipeline_ir, plan_simulation, record_simulation_result, validate_pipeline_ir,
        )

        ir = default_pipeline_ir()
        self.assertTrue(validate_pipeline_ir(ir)["valid"])
        # Patch adds garment, airflow domain, adaptive refine & finished view cleanly.
        ir2 = patch_pipeline_ir(ir, {
            "expected_revision": 1,
            "add_nodes": [
                {"id": "g1", "type": "GARMENT_INPUT", "params": {"object": "Dress"}},
                {"id": "air1", "type": "AIR_DOMAIN", "params": {"preset": "WIND_TUNNEL", "cell_size_m": 0.06}},
                {"id": "ref1", "type": "ADAPTIVE_REFINE", "params": {"passes": 2, "max_increase": 2.0}},
                {"id": "fv1", "type": "FINISHED_VIEW", "params": {"thickness_mm": 2.0}},
            ],
            "add_links": [
                {"from_node": "g1", "from_socket": "geometry", "to_node": "solve_ipc", "to_socket": "garment"},
                {"from_node": "air1", "from_socket": "airflow", "to_node": "solve_ipc", "to_socket": "airflow"},
                {"from_node": "solve_ipc", "from_socket": "result", "to_node": "ref1", "to_socket": "result"},
                {"from_node": "solve_ipc", "from_socket": "garment_out", "to_node": "ref1", "to_socket": "garment"},
                {"from_node": "ref1", "from_socket": "garment_out", "to_node": "fv1", "to_socket": "garment"},
            ],
        })
        self.assertEqual(ir2["revision"], 2)
        self.assertTrue(validate_pipeline_ir(ir2)["valid"])
        # Optimistic concurrency conflict MUST refuse!
        with self.assertRaises(ValueError):
            patch_pipeline_ir(ir2, {"expected_revision": 1, "set_params": {"solve_ipc": {"frames": 10}}})
        # Socket type mismatch MUST refuse!
        with self.assertRaises(ValueError):
            patch_pipeline_ir(ir2, {"add_links": [{"from_node": "air1", "from_socket": "airflow", "to_node": "solve_ipc", "to_socket": "garment"}]})
        # Structural downstream invariant: FINISHED_VIEW feeding upstream into ADAPTIVE_REFINE MUST refuse!
        bad_ir = patch_pipeline_ir(ir2, {"remove_links": [{"from_node": "solve_ipc", "from_socket": "result", "to_node": "ref1", "to_socket": "result"}]})
        with self.assertRaises(ValueError):
            patch_pipeline_ir(bad_ir, {"add_links": [{"from_node": "fv1", "from_socket": "result", "to_node": "ref1", "to_socket": "result"}]})

        # Dry-run planner + dirty-node digest + result compare!
        d1 = compute_pipeline_digest(ir2)
        ir3 = patch_pipeline_ir(ir2, {"set_params": {"air1": {"cell_size_m": 0.04}}})
        d2 = compute_pipeline_digest(ir3)
        diff = diff_pipeline_digests(d1["node_digests"], d2["node_digests"])
        self.assertIn("air1", diff["dirty_nodes"])
        self.assertIn("solve_ipc", diff["dirty_nodes"])
        self.assertIn("g1", diff["clean_nodes"])
        plan = plan_simulation(ir3)
        self.assertTrue(plan["valid"])
        self.assertGreater(plan["estimated_airflow_voxels"], 0)
        sc_fake = {}
        r1, _ = record_simulation_result(sc_fake, ir2, {"crossings": 0, "final_tris": 4000}, solve_id="s1")
        r2, _ = record_simulation_result(sc_fake, ir3, {"crossings": 0, "final_tris": 6200}, solve_id="s2")
        cmp = compare_results(r1, r2)
        self.assertEqual(cmp["metric_deltas"]["final_tris"]["delta"], 2200.0)
        self.assertIn("air1", cmp["changed_nodes"])

    def test_reaudit_p0_p1_regressions_host(self):
        from angelo_agent import action_catalog, agent_catalog_examples
        from angelo_agent.refusal_codes import RefusalError
        from angelo_agent.studios.airflow.bridge import AirflowError, AirflowSession, airflow_backend_summary
        from angelo_agent.studios.airflow.cache import AirflowCacheError, AirflowCacheWriter
        from angelo_agent.studios.ipc_refine.backup_validate import b64_encode, decode_and_validate_backup
        from angelo_agent.studios.ipc_refine.subdivision import subdivide_conforming_red_green
        from angelo_agent.studios.sim_pipeline.ir import default_pipeline_ir, patch_pipeline_ir, validate_pipeline_ir
        from angelo_agent.studios.sim_pipeline.ops import handle_sim_pipeline_op
        from angelo_agent.studios.sim_pipeline.scene_sync import sync_ir_from_scene
        import base64, copy, zlib

        # 1. Native airflow ingress validation: OOB strand_diam_m & NaN buffers refused cleanly (Astra P0-01, P0-02).
        if airflow_backend_summary()["available"]:
            with AirflowSession(backend="CPU", nx=8, ny=8, nz=8, dx=0.1, domain_min=(-0.4, -0.4, -0.4)) as s:
                sp = np.array([[0.0, 0.0, 0.0], [0.0, 0.0, 0.1]], dtype=np.float32)
                sv = np.zeros_like(sp); sm = np.ones(2, dtype=np.float32); ss = np.array([[0, 1]], dtype=np.int32)
                with self.assertRaises(AirflowError):
                    s.step_coupled(frame_dt=1/24.0, strand_pos=sp, strand_vel=sv, strand_vert_mass=sm, strand_segs=ss,
                                   strand_diam_m=np.array([70e-6], dtype=np.float32))
                with self.assertRaises(AirflowError):
                    s.step_coupled(frame_dt=1/24.0, cloth_pos=np.array([[np.nan, 0, 0], [0.1, 0, 0], [0, 0.1, 0]], dtype=np.float32),
                                   cloth_vel=np.zeros((3, 3), dtype=np.float32), cloth_vert_mass=np.ones(3, dtype=np.float32),
                                   cloth_tris=np.array([[0, 1, 2]], dtype=np.int32))
                with self.assertRaises(AirflowError):
                    s.sample_points(np.array([[np.nan, 0.0, 0.0]], dtype=np.float32))
                with self.assertRaises(AirflowError):
                    s.trace_streamlines(np.array([[np.inf, 0.0, 0.0]], dtype=np.float32))
                with self.assertRaises(AirflowError):
                    s.advect_tracers(np.array([[np.nan, 0.0, 0.0]], dtype=np.float32), dt=1/24.0)

        # 2. Non-AGAF overwrite refusal (Astra P0-05 + Re-Audit #2 P1-05 upfront guard).
        with tempfile.TemporaryDirectory() as td:
            victim = Path(td) / "artist_file.blend"
            victim.write_bytes(b"BLENDER-v503_important_data")
            # Upfront refusal in __init__ BEFORE any simulation or mesh bake!
            with self.assertRaises(AirflowCacheError):
                AirflowCacheWriter(victim, nx=2, ny=2, nz=2, dx=0.1, domain_min=(0, 0, 0), recipe_digest="d")
            # Also verify late-appearing non-AGAF file at finalize(publish=True) is refused!
            victim2 = Path(td) / "late_artist_file.blend"
            w = AirflowCacheWriter(victim2, nx=2, ny=2, nz=2, dx=0.1, domain_min=(0, 0, 0), recipe_digest="d")
            w.append_frame(1, np.zeros((2, 2, 2, 3), np.float32), np.zeros((2, 2, 2), np.float32), np.zeros((2, 2, 2), np.uint8))
            victim2.write_bytes(b"BLENDER-v503_late_data")
            with self.assertRaises(AirflowCacheError):
                w.finalize(publish=True)
            self.assertEqual(victim.read_bytes(), b"BLENDER-v503_important_data")
            self.assertEqual(victim2.read_bytes(), b"BLENDER-v503_late_data")

        # 3. Adjacent-triangle cloth clearance guard (Neon P0-5) & collider vertex-number invariance (Astra P1-13).
        v_fold = np.array([
            [0.0, 0.0, 0.0], [0.1, 0.0, 0.0], [0.0, 0.1, 0.0],
            [0.1, 0.0, 0.0005],  # tri 1 (0, 2, 3) folds sharply right over midpoint (0.05, 0, 0)!
        ], dtype=np.float64)
        t_fold = np.array([[0, 1, 2], [0, 2, 3]], dtype=np.int32)
        sub_f = subdivide_conforming_red_green(
            v_fold, t_fold, {(0, 1): 1.0}, rest_verts=v_fold, max_tris=8, min_edge_len_m=0.003, clearance_m=0.002,
        )
        self.assertFalse(sub_f["refined"])
        self.assertGreaterEqual(sub_f["skipped_clearance"], 1)
        # Collider edge-edge check MUST be invariant to collider vertex renumbering!
        v_sq = np.array([[0.0, 0.0, 0.0], [0.1, 0.0, 0.0], [0.05, 0.1, 0.0]], dtype=np.float64)
        t_sq = np.array([[0, 1, 2]], dtype=np.int32)
        c_v0 = np.array([[0.02, 0.03, 0.0004], [0.08, 0.03, 0.0004], [0.05, 0.09, 0.0004]], dtype=np.float64)
        c_t0 = np.array([[0, 1, 2]], dtype=np.int32)
        c_v1 = np.vstack([np.full((10, 3), 9.0), c_v0])
        c_t1 = c_t0 + 10
        r_c0 = subdivide_conforming_red_green(v_sq, t_sq, {(0, 1): 1.0}, rest_verts=v_sq, max_tris=6, min_edge_len_m=0.003, clearance_m=0.002, collider_tris_world=(c_v0, c_t0))
        r_c1 = subdivide_conforming_red_green(v_sq, t_sq, {(0, 1): 1.0}, rest_verts=v_sq, max_tris=6, min_edge_len_m=0.003, clearance_m=0.002, collider_tris_world=(c_v1, c_t1))
        self.assertFalse(r_c0["refined"]); self.assertFalse(r_c1["refined"])

        # 4. Pre-mutation coarse backup validator rejects bad loose_edges & mismatched custom_attrs (Astra P1-15).
        def _pack(d):
            return base64.b64encode(zlib.compress(json.dumps(d).encode("utf-8"))).decode("ascii")
        v_ok = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], dtype=np.float32)
        with self.assertRaises(ValueError):
            decode_and_validate_backup(_pack({"n_verts": 3, "verts_b64": b64_encode(v_ok), "polys": [[0, 1, 2]], "loose_edges": [[0, 99]]}))
        with self.assertRaises(ValueError):
            decode_and_validate_backup(_pack({"n_verts": 3, "verts_b64": b64_encode(v_ok), "polys": [[0, 1, 2]], "custom_attrs": [
                {"name": "bad_attr", "domain": "FACE", "data_type": "FLOAT", "dtype": "float32", "b64": b64_encode(np.zeros(5, np.float32))}
            ]}))

        # 5. Pipeline IR strict param validation + FIELD_EXPR AST validation + COMPARE_RESULTS unknown ID refusal (Astra P1-18, P1-20, P1-21).
        ir0 = default_pipeline_ir()
        with self.assertRaises(ValueError):
            patch_pipeline_ir(ir0, {"set_params": {"solve_ipc": {"frames": "not_an_int"}}})
        ir_bad_expr = patch_pipeline_ir(ir0, {"add_nodes": [{"id": "fe1", "type": "FIELD_EXPR", "params": {"parameter": "wind_speed", "curve_preset": "GUST"}}]})
        self.assertTrue(validate_pipeline_ir(ir_bad_expr)["valid"])
        ir_bad_ast = copy.deepcopy(ir_bad_expr)
        ir_bad_ast["nodes"][-1]["params"].update({"output_node": "n1", "nodes": [{"id": "n1", "op": "NONEXISTENT_OP"}]})
        self.assertFalse(validate_pipeline_ir(ir_bad_ast)["valid"])
        # Single-input artist AIR_DOMAIN link preserved by sync_ir_from_scene (Astra P1-20).
        class _FakeSc(dict):
            objects = []
        sc_a = _FakeSc(angelo_airflow_recipe_v1=json.dumps({"airflow": {"enabled": True, "preset": "WIND_TUNNEL"}}))
        ir_art = patch_pipeline_ir(ir0, {
            "add_nodes": [{"id": "custom_air", "type": "AIR_DOMAIN"}],
            "add_links": [{"from_node": "custom_air", "from_socket": "airflow", "to_node": "solve_ipc", "to_socket": "airflow"}],
        })
        synced_a = sync_ir_from_scene(sc_a, base_ir=ir_art)
        self.assertTrue(validate_pipeline_ir(synced_a)["valid"])
        # COMPARE_RESULTS refuses unknown result_id explicitly.
        from types import SimpleNamespace as _SNS
        sc_r = _FakeSc(angelo_sim_results_v1=json.dumps([
            {"solve_id": "s1", "metrics": {}, "node_digests": {}},
            {"solve_id": "s2", "metrics": {}, "node_digests": {}},
        ]))
        with self.assertRaises(RefusalError):
            handle_sim_pipeline_op(_SNS(scene=sc_r, track_id=None), {"parameters": {"operation": "COMPARE_RESULTS", "result_id": "does_not_exist"}})

        # 6. ALL query-conditioned catalog examples pass strict validate_operation (Neon P1-8, Astra P1-25).
        for kind_q, q_str, exp_op in (
            ("garment_pattern_graph", "add seam allowance", "ADD_SEAM"),
            ("garment_pattern_graph", "apply seam", "APPLY_SEAM"),
            ("deformable_physics_sim", "airflow cloth sim", "SIMULATE_TIMELINE"),
            ("multiphysics_coupled_sim", "swirl nozzle airflow", "SIMULATE"),
        ):
            ex = agent_catalog_examples.minimal_example_for_action(kind_q, query=q_str)
            action_catalog.validate_operation(ex)
            self.assertEqual(ex["parameters"]["operation"], exp_op)
            if q_str == "airflow cloth sim":
                self.assertIn("airflow", ex["parameters"])
            if q_str == "swirl nozzle airflow":
                self.assertTrue(ex["parameters"]["airflow"]["nozzles"][0]["swirl_rad_s"] != 0.0)

    def test_reaudit2_all_p0_p1_regressions_host(self):
        """Regression suite for ALL Dual-Model Re-Audit #2 findings (P1-01..P1-16)."""
        import base64, copy, json, zlib
        from types import SimpleNamespace as _SNS
        import numpy as np
        from angelo_agent import action_catalog, agent_catalog_examples
        from angelo_agent.refusal_codes import RefusalError
        from angelo_agent.studios.airflow.bridge import AirflowError, AirflowSession, airflow_backend_summary
        from angelo_agent.studios.airflow.flow_view import _clamp_segment_to_open
        from angelo_agent.studios.ipc_refine.backup_validate import b64_encode, decode_and_validate_backup
        from angelo_agent.studios.ipc_refine.meta_transfer import _merge_waist_anchors
        from angelo_agent.studios.ipc_refine.subdivision import subdivide_conforming_red_green
        from angelo_agent.studios.sim_pipeline.ir import default_pipeline_ir, patch_pipeline_ir, sync_ir_from_scene, validate_pipeline_ir
        from angelo_agent.studios.sim_pipeline.ops import handle_sim_pipeline_op, sync_ir_airflow_to_scene

        # 1. Native Airflow 128-substep parity, finite wall_thickness/strand_diam guards & 3D DDA diagonal solid blocking (P1-01..03).
        caps = airflow_backend_summary()
        if caps.get("available"):
            nzl = [{"shape": "CONE", "xform_row_major": (1,0,0,0.4, 0,1,0,0.4, 0,0,1,0.4),
                    "velocity_mps": (12.0, 0.0, 0.0), "velocity_space": "WORLD", "radius_m": 0.25, "length_m": 0.35, "strength": 0.9}]
            for bk in (["CPU", "METAL"] if caps.get("has_metal") else ["CPU"]):
                s1 = AirflowSession(nx=8, ny=8, nz=8, dx=0.1, domain_min=(0,0,0), backend=bk, substeps=128)
                s2 = AirflowSession(nx=8, ny=8, nz=8, dx=0.1, domain_min=(0,0,0), backend=bk, substeps=64)
                try:
                    r1 = s1.step_coupled(frame_dt=0.4, nozzles=nzl)
                    r2a = s2.step_coupled(frame_dt=0.2, nozzles=nzl)
                    r2b = s2.step_coupled(frame_dt=0.2, nozzles=nzl)
                    self.assertEqual(r1["stats"]["substeps_run"], 128)
                    self.assertEqual(r2a["stats"]["substeps_run"], 64)
                    self.assertEqual(r2b["stats"]["substeps_run"], 64)
                    v1, _, _ = s1.read_field()
                    v2, _, _ = s2.read_field()
                    self.assertLess(float(np.max(np.abs(v1 - v2))), 1e-4)
                    with self.assertRaises(AirflowError):
                        s1.set_solid_mesh(np.zeros((1, 3, 3), np.float32), wall_thickness_m=float("inf"))
                    with self.assertRaises(AirflowError):
                        s1.step_coupled(frame_dt=0.01, strand_pos=np.array([[0.4,0.4,0.4]], np.float32),
                                        strand_vel=np.zeros((1,3), np.float32), strand_diam_m=np.array([0.0], np.float32))
                finally:
                    s1.close(); s2.close()
            # C++ 3D Amanatides-Woo DDA blocks diagonal corner crossing through solid cell (1,0,0).
            sd = AirflowSession(nx=8, ny=8, nz=8, dx=0.1, domain_min=(0,0,0), backend="CPU")
            try:
                tri = np.array([[[0.11, 0.01, 0.05], [0.19, 0.01, 0.05], [0.15, 0.09, 0.05]]], dtype=np.float32)
                sd.set_solid_mesh(tri, wall_thickness_m=0.045)
                sd.step_coupled(frame_dt=0.05, ambient_wind=(0.2, 0.2, 0.0))
                out_t, _ = sd.advect_tracers(np.array([[0.094, 0.093, 0.05]], np.float32), dt=0.1)
                self.assertTrue(out_t[0, 0] < 0.102 or out_t[0, 1] < 0.102, f"C++ DDA jumped diagonal solid: {out_t}")
            finally:
                sd.close()
        # Python DDA blocks identical diagonal crossing through solid (1,0,0).
        sol_arr = np.zeros((4, 4, 4), dtype=np.uint8)
        sol_arr[0, 0, 1] = 1
        _p_hit, did_hit = _clamp_segment_to_open(sol_arr, np.zeros(3, np.float32), 1.0,
                                                 np.array([0.94, 0.93, 0.5], np.float32), np.array([1.14, 1.13, 0.5], np.float32))
        self.assertTrue(did_hit)

        # 2. Intra-parent non-incident child-edge clearance guard rejects 1.50 mm vs 2.0 mm split (P1-10).
        v_thin = np.array([[0.0, 0.0, 0.0], [0.02, 0.0, 0.0], [0.01, 0.003, 0.0]], dtype=np.float64)
        t_thin = np.array([[0, 1, 2]], dtype=np.int32)
        sub_side = subdivide_conforming_red_green(
            v_thin, t_thin, {(1, 2): 1.0, (0, 2): 1.0},
            rest_verts=v_thin, max_tris=8, min_edge_len_m=0.001, clearance_m=0.002,
        )
        self.assertFalse(sub_side["refined"])
        self.assertEqual(sub_side["skipped_clearance"], 2)
        # Splitting all 3 edges must accept ONLY the valid 2.87 mm green split (0,1) and reject both 1.50 mm sides!
        sub_thin = subdivide_conforming_red_green(
            v_thin, t_thin, {(0, 1): 1.0, (1, 2): 1.0, (0, 2): 1.0},
            rest_verts=v_thin, max_tris=8, min_edge_len_m=0.001, clearance_m=0.002,
        )
        self.assertTrue(sub_thin["refined"])
        self.assertEqual(sub_thin["edges_split"], 1)
        self.assertEqual(sub_thin["skipped_clearance"], 2)
        self.assertEqual(sub_thin["midpoints"], [(3, 0, 1)])

        # 3. Multi-pass cross-triangle waist split preserves exact 75%/25% sub_anchors (P1-12).
        a0 = {"v": 0, "body_v": 0, "body_tri": [0, 1, 2], "bary": [1.0, 0.0, 0.0], "local_offset": [0.0, 0.0, 0.002]}
        a1 = {"v": 1, "body_v": 3, "body_tri": [3, 4, 5], "bary": [0.0, 1.0, 0.0], "local_offset": [0.0, 0.0, 0.004]}
        m1 = _merge_waist_anchors(a0, a1, 10)
        m2 = _merge_waist_anchors(a0, m1, 11)
        self.assertIn("sub_anchors", m2)
        wt_by_tri = {tuple(sa["body_tri"]): sa["weight"] for sa in m2["sub_anchors"]}
        self.assertAlmostEqual(wt_by_tri[(0, 1, 2)], 0.75, places=5)
        self.assertAlmostEqual(wt_by_tri[(3, 4, 5)], 0.25, places=5)

        # 4. Coarse backup validator rejects empty geometry & duplicate polygon vertex indices (P1-13).
        def _pack(d):
            return base64.b64encode(zlib.compress(json.dumps(d).encode("utf-8"))).decode("ascii")
        v3 = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], dtype=np.float32)
        with self.assertRaises(ValueError):
            decode_and_validate_backup(_pack({"n_verts": 0, "verts_b64": b64_encode(np.zeros((0, 3), np.float32)), "polys": []}))
        with self.assertRaises(ValueError):
            decode_and_validate_backup(_pack({"n_verts": 3, "verts_b64": b64_encode(v3), "polys": [[0, 1, 1]]}))

        # 5. Shipped PATCH_PIPELINE example passes validate_operation -> handle_sim_pipeline_op (24.0 -> int 24), null frames rejected (P1-16).
        ex_patch = agent_catalog_examples.minimal_example_for_action("multiphysics_coupled_sim", query="patch simulation pipeline")
        norm_op = action_catalog.validate_operation(ex_patch)
        class _FakeSc(dict):
            objects = []
        sc_p = _FakeSc()
        res_p = handle_sim_pipeline_op(_SNS(scene=sc_p, track_id=None, extras={}), norm_op)
        self.assertTrue(res_p["patched"])
        ir_saved = json.loads(sc_p["angelo_sim_pipeline_v1"])
        solve_n = next(n for n in ir_saved["nodes"] if n["id"] == "solve_ipc")
        self.assertIs(type(solve_n["params"]["frames"]), int)
        self.assertEqual(solve_n["params"]["frames"], 24)
        with self.assertRaises(ValueError):
            patch_pipeline_ir(default_pipeline_ir(), {"set_params": {"solve_ipc": {"frames": None}}})

        # 6. Lossless AIR_DOMAIN round-trip sync (CPU, permeability=0.9, air_density=2.0) & disconnected-garment preservation (P1-15).
        sc_air = _FakeSc(angelo_airflow_recipe_v1=json.dumps({
            "airflow": {"enabled": True, "preset": "CUSTOM", "backend": "CPU", "cloth_permeability": 0.9, "air_density": 2.0},
        }))
        ir_air = sync_ir_from_scene(sc_air)
        sync_ir_airflow_to_scene(sc_air, ir_air)
        re_air = json.loads(sc_air["angelo_airflow_recipe_v1"])["airflow"]
        self.assertEqual(re_air["backend"], "CPU")
        self.assertAlmostEqual(re_air["cloth_permeability"], 0.9, places=4)
        self.assertAlmostEqual(re_air["air_density"], 2.0, places=4)

        # Intentionally disconnected garment stays disconnected in BOTH sync_ir_from_scene AND INSPECT_PIPELINE!
        fake_g = _SNS(name="DressA", type="MESH", data={"angelo_garment_pattern": "{}"})
        class _FakeObjs(list):
            def get(self, nm, default=None):
                return next((o for o in self if getattr(o, "name", None) == nm), default)
        class _FakeScG(dict):
            objects = _FakeObjs([fake_g])
        sc_g = _FakeScG()
        ir_g0 = sync_ir_from_scene(sc_g)
        ir_g1 = patch_pipeline_ir(ir_g0, {"remove_links": [
            {"from_node": "garment_DressA", "from_socket": "geometry", "to_node": "solve_ipc", "to_socket": "garment"},
        ]})
        sc_g["angelo_sim_pipeline_v1"] = json.dumps(ir_g1)
        insp = handle_sim_pipeline_op(_SNS(scene=sc_g, track_id=None, extras={}), {"parameters": {"operation": "INSPECT_PIPELINE"}})
        self.assertFalse(any(l["from_node"] == "garment_DressA" and l["to_node"] == "solve_ipc" for l in insp["pipeline"]["links"]))
        ir_g2 = sync_ir_from_scene(sc_g)
        self.assertFalse(any(l["from_node"] == "garment_DressA" and l["to_node"] == "solve_ipc" for l in ir_g2["links"]))

        # 7. Catalog examples P2 fixes: "remove seam" -> REMOVE_SEAM, "trim tack" -> TRIM_TACK_ADD.
        ex_rm = agent_catalog_examples.minimal_example_for_action("garment_pattern_graph", query="remove seam")
        action_catalog.validate_operation(ex_rm)
        self.assertEqual(ex_rm["parameters"]["operation"], "REMOVE_SEAM")
        ex_tk = agent_catalog_examples.minimal_example_for_action("garment_procedural_shell", query="trim tack")
        action_catalog.validate_operation(ex_tk)
        self.assertEqual(ex_tk["parameters"]["operation"], "TRIM_TACK_ADD")
