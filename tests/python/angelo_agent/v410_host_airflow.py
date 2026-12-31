# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host checks for airflow."""

import suite_isolation  # noqa: F401

import numpy as np
import tempfile
import unittest
from pathlib import Path
from host_test_policy import environment_skip


class TestTrack1CoupledAirflowNativeAndRecipes(unittest.TestCase):
    def test_declarative_recipe_ast_evaluation_and_cycle_refusal(self):
        from angelo_agent.studios.airflow.recipe import (
            RecipeValidationError,
            compile_physics_recipe,
            evaluate_recipe_binding,
        )
        cfg = {
            "preset": "HAIR_DRYER",
            "recipes": [{
                "parameter": "wind_speed",
                "output_node": "clamped",
                "nodes": [
                    {"id": "f", "op": "FRAME"},
                    {"id": "ramp", "op": "SMOOTHSTEP", "inputs": ["f"], "in_min": 0.0, "in_max": 1.0},
                    {"id": "k", "op": "CONSTANT", "value": 12.0},
                    {"id": "prod", "op": "MULTIPLY", "inputs": ["ramp", "k"]},
                    {"id": "clamped", "op": "CLAMP", "inputs": ["prod"], "min_val": 0.0, "max_val": 10.0},
                ],
            }],
        }
        c1 = compile_physics_recipe(cfg)
        c2 = compile_physics_recipe(cfg)
        self.assertEqual(c1["digest"], c2["digest"])
        self.assertEqual(c1["binding_count"], 1)
        b = c1["recipe"]["bindings"][0]
        v_start = evaluate_recipe_binding(b, frame=1, frame_start=1, frame_end=24)
        v_mid = evaluate_recipe_binding(b, frame=12, frame_start=1, frame_end=24)
        v_end = evaluate_recipe_binding(b, frame=24, frame_start=1, frame_end=24)
        self.assertAlmostEqual(v_start, 0.0, places=5)
        self.assertGreater(v_mid, 4.0)
        self.assertAlmostEqual(v_end, 10.0, places=5)

        # Cycle must be refused deterministically (zero eval / zero infinite loop).
        cyc = {
            "recipes": [{
                "parameter": "wind_speed",
                "output_node": "a",
                "nodes": [
                    {"id": "a", "op": "ADD", "inputs": ["b", "b"]},
                    {"id": "b", "op": "ADD", "inputs": ["a", "a"]},
                ],
            }],
        }
        with self.assertRaises(RecipeValidationError):
            compile_physics_recipe(cyc)

        # P1-09: omitted nullable CLAMP bounds & ATTRIBUTE evaluation work; unsupported target refused.
        cfg_null = {
            "pressure_iters": 16,
            "recipes": [{
                "parameter": "air_density",
                "output_node": "cl",
                "nodes": [
                    {"id": "a", "op": "ATTRIBUTE", "attribute": "density_scale", "default": 1.0},
                    {"id": "cl", "op": "CLAMP", "inputs": ["a"], "min_val": None, "max_val": None},
                ],
            }],
        }
        c_a = compile_physics_recipe(cfg_null)
        c_b = compile_physics_recipe({**cfg_null, "pressure_iters": 64})
        self.assertNotEqual(c_a["digest"], c_b["digest"])  # P2-03: pressure_iters changes digest
        self.assertAlmostEqual(
            evaluate_recipe_binding(c_a["recipe"]["bindings"][0], attributes={"density_scale": 0.75}),
            0.75, places=5,
        )
        self.assertAlmostEqual(
            evaluate_recipe_binding(c_a["recipe"]["bindings"][0], attributes={"density_scale": 2.25}),
            1.0, places=5,
        )
        with self.assertRaises(RecipeValidationError):
            compile_physics_recipe({
                "recipes": [{
                    "parameter": "cloth_permeability",
                    "output_node": "k",
                    "nodes": [{"id": "k", "op": "CONSTANT", "value": 0.5}],
                }],
            })

    def test_emitter_local_orientation_and_large_domain_non_clipping(self):
        from angelo_agent.studios.airflow.emitters import estimate_airflow_domain, resolve_frame_nozzles
        # P1-07: positional LOCAL nozzle with velocity_mps=(4,0,0) must emit world (+4,0,0), NOT double-rotate to -Z!
        nozs, _orig = resolve_frame_nozzles(
            [{"shape": "CONE", "position": [0, 0, 0], "velocity_mps": [4.0, 0.0, 0.0], "velocity_space": "LOCAL", "strength": 0.0}],
        )
        self.assertEqual(len(nozs), 1)
        noz = nozs[0]
        xf = np.asarray(noz["xform_row_major"], dtype=np.float64).reshape(3, 4)
        world_jet = xf[:, :3] @ np.asarray(noz["velocity_mps"], dtype=np.float64)
        np.testing.assert_allclose(world_jet, [4.0, 0.0, 0.0], atol=1e-5)
        self.assertEqual(noz["strength"], 0.0)
        # P1-08: 10 m domain at 40 mm spacing must grow dx and cover full requested bounds (never silently clip!).
        dom = estimate_airflow_domain(
            points_list=[], cell_size_m=0.04,
            domain_bounds=(-5.0, -5.0, -5.0, 5.0, 5.0, 5.0),
        )
        self.assertTrue(dom["budget_adjusted"])
        for ax in range(3):
            self.assertLessEqual(dom["domain_min"][ax], -5.0 + 1e-6)
            self.assertGreaterEqual(dom["domain_max"][ax], 5.0 - 1e-6)

    def test_agaf_cache_roundtrip_and_crc_tamper_detection(self):
        from angelo_agent.studios.airflow.cache import (
            AirflowCacheError,
            AirflowCacheWriter,
            inspect_airflow_cache,
            read_airflow_cache_frame,
        )
        with tempfile.TemporaryDirectory() as td:
            cpath = Path(td) / "test_flow.agaf"
            vel = np.arange(8 * 8 * 8 * 3, dtype=np.float32).reshape(8, 8, 8, 3) * 0.01
            press = np.linspace(-1.0, 1.0, 8 * 8 * 8, dtype=np.float32).reshape(8, 8, 8)
            solid = np.zeros((8, 8, 8), dtype=np.uint8)
            solid[0, 0, 0] = 1
            w = AirflowCacheWriter(
                cpath, nx=8, ny=8, nz=8, dx=0.05, domain_min=(-0.2, -0.2, -0.2),
                recipe_digest="abc123", fps=24.0, backend="CPU",
            )
            w.append_frame(1, vel, press, solid, stats={"max_speed_mps": 4.2})
            with self.assertRaises(AirflowCacheError):
                w.append_frame(1, vel, press, solid)  # P2-03: duplicate frame rejected
            w.append_frame(2, vel * 2.0, press * 0.5, solid, stats={"max_speed_mps": 8.4})
            info = w.finalize()
            self.assertEqual(info["frame_count"], 2)

            insp = inspect_airflow_cache(cpath)
            self.assertEqual(sorted(insp["index"].keys()), [1, 2])
            f2 = read_airflow_cache_frame(cpath, 2, expected_recipe_digest="abc123")
            np.testing.assert_allclose(f2["vel"], vel * 2.0, atol=2e-2)
            np.testing.assert_allclose(f2["pressure"], press * 0.5, atol=2e-3)
            self.assertEqual(int(f2["solid"][0, 0, 0]), 1)
            with self.assertRaises(AirflowCacheError):
                read_airflow_cache_frame(cpath, 2, expected_recipe_digest="wrong_digest")

            # Corrupt a payload byte -> CRC32 mismatch must raise AirflowCacheError.
            raw = bytearray(cpath.read_bytes())
            raw[len(raw) - 5] ^= 0xFF
            cpath.write_bytes(bytes(raw))
            with self.assertRaises(AirflowCacheError):
                read_airflow_cache_frame(cpath, 2)

    def test_live_native_airflow_metal_cpu_conservation_and_nozzles(self):
        from angelo_agent.studios.airflow.bridge import (
            AirflowBackendUnavailableError,
            AirflowSession,
            airflow_backend_summary,
        )
        caps = airflow_backend_summary()
        if not caps["available"]:
            self.skipTest(environment_skip("bf_intern_angelo_gpu_sim without airflow symbols on host"))

        # Truthful Intel oneAPI refusal when unavailable.
        if not caps["has_oneapi"]:
            with self.assertRaises(AirflowBackendUnavailableError):
                AirflowSession(nx=8, ny=8, nz=8, dx=0.1, domain_min=(-0.4, -0.4, -0.4), backend="ONEAPI")

        cloth_pos = np.array([[-0.3, -0.3, 0.0], [0.3, -0.3, 0.0], [0.3, 0.3, 0.0], [-0.3, 0.3, 0.0]], dtype=np.float32)
        cloth_vel = np.zeros_like(cloth_pos)
        cloth_mass = np.full(4, 0.05, dtype=np.float32)
        cloth_tris = np.array([[0, 1, 2], [0, 2, 3]], dtype=np.int32)
        strand_pos = np.array([[-0.12, 0.0, -0.18], [0.12, 0.0, -0.18]], dtype=np.float32)
        strand_vel = np.zeros_like(strand_pos)
        strand_mass = np.full(2, 0.0005, dtype=np.float32)
        strand_segs = np.array([[0, 1]], dtype=np.int32)
        nozzles = [{
            "shape": "CONE", "velocity_space": "WORLD",
            "xform_row_major": [1, 0, 0, 0.0, 0, 1, 0, 0.0, 0, 0, 1, -0.45],
            "velocity_mps": [0.0, 0.0, 10.0],
            "radius_m": 0.28, "length_m": 0.42, "spread_rad": 0.35, "strength": 1.0, "falloff": 0.2,
        }]

        backends = ["CPU"]
        if caps["has_metal"]:
            backends.insert(0, "METAL")
        out = {}
        for be in backends:
            with AirflowSession(
                backend=be, nx=20, ny=20, nz=20, dx=0.09,
                domain_min=(-0.9, -0.9, -0.9), pressure_iters=44, substeps=2, max_accel_mps2=15.0,
            ) as s:
                s.snapshot()
                for _ in range(3):
                    res = s.step_coupled(
                        frame_dt=1.0 / 24.0, ambient_wind=(0.0, 0.0, 0.5), nozzles=nozzles,
                        cloth_pos=cloth_pos, cloth_vel=cloth_vel, cloth_vert_mass=cloth_mass, cloth_tris=cloth_tris,
                        strand_pos=strand_pos, strand_vel=strand_vel, strand_vert_mass=strand_mass, strand_segs=strand_segs,
                    )
                st = res["stats"]
                self.assertEqual(st["backend_used"], be)
                self.assertLess(st["pressure_residual"], 0.01)
                self.assertLess(st["impulse_balance_rel"], 1e-4)  # P0-03: clamped conservation holds!
                self.assertGreater(float(res["cloth_pull"][:, 2].mean()), 0.5)
                self.assertGreater(float(res["strand_pull"][:, 2].mean()), 0.25)
                # Zero-leak directional cloth blocking: high stagnation pressure below cloth, shielded wake behind, deflected jet at edge!
                pts_q = np.array([[0.0, 0.0, -0.22], [0.0, 0.0, -0.05], [0.0, 0.0, 0.22], [0.45, 0.0, 0.22]], dtype=np.float32)
                samp_v, samp_p = s.sample_points(pts_q)
                self.assertGreater(float(samp_v[0, 2]), 2.0)   # upwind jet
                self.assertGreater(float(samp_p[1]), float(samp_p[2]) + 50.0)  # stagnation pressure drop across 95% cloth
                self.assertGreater(float(samp_v[3, 2]), 2.0)   # deflected jet around cloth edge
                self.assertLess(float(samp_v[2, 2]), 0.5 * float(samp_v[3, 2]))  # leeward wake shielded behind cloth!
                lines = s.trace_streamlines(np.array([[0.0, 0.0, -0.3]], dtype=np.float32), max_steps=16, step_m=0.04)
                self.assertEqual(len(lines), 1)
                self.assertGreaterEqual(len(lines[0][0]), 3)
                tr_p, _tr_spd = s.advect_tracers(np.array([[0.0, 0.0, -0.2]], dtype=np.float32), dt=1.0 / 24.0)
                self.assertGreater(float(tr_p[0, 2]), -0.2)
                # Snapshot / restore returns field to exact zero.
                s.restore()
                u0 = s.read_field()[0]
                self.assertLess(float(np.abs(u0).max()), 1e-6)
                out[be] = res

            # P0-05: one-way cloth must NEVER alter fluid velocity; P1-07: strength=0.0 emits zero jet!
            with AirflowSession(
                backend=be, nx=14, ny=14, nz=14, dx=0.1, domain_min=(-0.7, -0.7, -0.7), two_way=False,
            ) as s_plain, AirflowSession(
                backend=be, nx=14, ny=14, nz=14, dx=0.1, domain_min=(-0.7, -0.7, -0.7), two_way=False,
            ) as s_cloth:
                s_plain.step_coupled(frame_dt=1.0 / 24.0, ambient_wind=(0.0, 0.0, 3.0))
                s_cloth.step_coupled(
                    frame_dt=1.0 / 24.0, ambient_wind=(0.0, 0.0, 3.0),
                    cloth_pos=cloth_pos, cloth_vel=cloth_vel, cloth_vert_mass=cloth_mass, cloth_tris=cloth_tris,
                )
                self.assertAlmostEqual(float(np.abs(s_plain.read_field()[0] - s_cloth.read_field()[0]).max()), 0.0, places=6)
            with AirflowSession(backend=be, nx=12, ny=12, nz=12, dx=0.1, domain_min=(-0.6, -0.6, -0.6)) as s_zero:
                z_noz = [{**nozzles[0], "strength": 0.0}]
                rz = s_zero.step_coupled(frame_dt=1.0 / 24.0, ambient_wind=(0.0, 0.0, 0.0), nozzles=z_noz)
                self.assertAlmostEqual(rz["stats"]["max_speed_mps"], 0.0, places=6)

        if "METAL" in out and "CPU" in out:
            diff_c = float(np.abs(out["METAL"]["cloth_pull"] - out["CPU"]["cloth_pull"]).max())
            diff_h = float(np.abs(out["METAL"]["strand_pull"] - out["CPU"]["strand_pull"]).max())
            self.assertLess(diff_c, 1e-3)
            self.assertLess(diff_h, 1e-3)

    def test_native_airflow_mixed_pin_micro_underfur_nested_colliders_and_solid_restore(self):
        from angelo_agent.studios.airflow.bridge import AirflowSession, airflow_backend_summary
        from angelo_agent.studios.airflow.coupling import compute_strand_segments_and_masses
        caps = airflow_backend_summary()
        if not caps["available"]:
            self.skipTest(environment_skip("bf_intern_angelo_gpu_sim without airflow symbols on host"))

        def _cube_tris(cx, cy, cz, h):
            v = [
                (cx - h, cy - h, cz - h), (cx + h, cy - h, cz - h), (cx + h, cy + h, cz - h), (cx - h, cy + h, cz - h),
                (cx - h, cy - h, cz + h), (cx + h, cy - h, cz + h), (cx + h, cy + h, cz + h), (cx - h, cy + h, cz + h),
            ]
            idx = [
                (0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4),
                (2, 3, 7), (2, 7, 6), (1, 2, 6), (1, 6, 5), (3, 0, 4), (3, 4, 7),
            ]
            return np.array([[*v[a], *v[b], *v[c]] for a, b, c in idx], dtype=np.float32)

        # P0-02: tapered 3.75 um underfur strand (0.8 mm seg -> 5.83e-12 kg < old 1e-11 cutoff!) must remain FREE!
        first = np.array([0, 2], dtype=np.int32)
        s_pts = np.array([[0.0, 0.0, 0.0], [0.0, 0.0, 0.0008]], dtype=np.float64)
        s_diams = np.array([3.75e-6, 3.75e-6], dtype=np.float32)
        s_segs, s_masses = compute_strand_segments_and_masses(first, s_pts, diameter_m=3.75e-6, diameters_m=s_diams)
        self.assertEqual(float(s_masses[0]), 0.0)
        self.assertGreater(float(s_masses[1]), 1e-12)
        self.assertLess(float(s_masses[1]), 1e-11)

        c_pos = np.array([[-0.25, -0.25, 0.0], [0.25, -0.25, 0.0], [0.25, 0.25, 0.0], [-0.25, 0.25, 0.0]], dtype=np.float32)
        c_vel = np.zeros_like(c_pos)
        c_tris = np.array([[0, 1, 2], [0, 2, 3]], dtype=np.int32)
        backends = ["CPU"] + (["METAL"] if caps["has_metal"] else [])
        for be in backends:
            # P0-03: mixed-pin AND fully-pinned momentum separation & conservation.
            with AirflowSession(backend=be, nx=16, ny=16, nz=16, dx=0.08, domain_min=(-0.64, -0.64, -0.64),
                                pressure_iters=36, substeps=2, max_accel_mps2=25.0) as s:
                r_mix = s.step_coupled(
                    frame_dt=1.0 / 24.0, ambient_wind=(0.0, 0.0, 8.0),
                    cloth_pos=c_pos, cloth_vel=c_vel,
                    cloth_vert_mass=np.array([0.0, 0.05, 0.05, 0.0], dtype=np.float32), cloth_tris=c_tris,
                )
                self.assertLess(r_mix["stats"]["impulse_balance_rel"], 1e-4)
                self.assertEqual(float(np.abs(r_mix["cloth_pull"][0]).max()), 0.0)
                self.assertGreater(float(r_mix["cloth_pull"][1, 2]), 0.05)
                r_pin = s.step_coupled(
                    frame_dt=1.0 / 24.0, ambient_wind=(0.0, 0.0, 8.0),
                    cloth_pos=c_pos, cloth_vel=c_vel,
                    cloth_vert_mass=np.zeros(4, dtype=np.float32), cloth_tris=c_tris,
                )
                self.assertLess(r_pin["stats"]["impulse_balance_rel"], 1e-4)
                self.assertEqual(float(np.abs(r_pin["cloth_pull"]).max()), 0.0)

            # P0-02: 3.75 um micro-underfur (5.83e-12 kg) stays FREE (no pinning cutoff!) AND a 512-strand fur tuft
            # accumulates cleanly in double precision to conserve momentum (< 1e-3 relative error on float32 grid!).
            n_tuft = 1024
            tuft_first = np.arange(0, 2 * n_tuft + 1, 2, dtype=np.int32)
            tuft_pts = np.zeros((2 * n_tuft, 3), dtype=np.float64)
            for ti_s in range(n_tuft):
                ox = ((ti_s % 32) - 15.5) * 0.0005
                oy = ((ti_s // 32) - 15.5) * 0.0005
                tuft_pts[2 * ti_s] = [ox, oy, 0.0]
                tuft_pts[2 * ti_s + 1] = [ox, oy, 0.0008]
            tuft_diams = np.full(2 * n_tuft, 3.75e-6, dtype=np.float32)
            tuft_segs, tuft_masses = compute_strand_segments_and_masses(
                tuft_first, tuft_pts, diameter_m=3.75e-6, diameters_m=tuft_diams,
            )
            with AirflowSession(backend=be, nx=14, ny=14, nz=14, dx=0.02, domain_min=(-0.14, -0.14, -0.14),
                                pressure_iters=36, substeps=1, max_accel_mps2=250.0) as s_fur:
                r_fur1 = s_fur.step_coupled(
                    frame_dt=1.0 / 24.0, ambient_wind=(6.0, 0.0, 0.0),
                    strand_pos=s_pts.astype(np.float32), strand_vel=np.zeros((2, 3), dtype=np.float32),
                    strand_vert_mass=s_masses, strand_segs=s_segs, strand_diam_m=s_diams,
                )
                self.assertGreater(float(r_fur1["strand_pull"][1, 0]), 1.0)
                # P0-03: single 3.75 um micro-underfur (5.83e-12 kg) must conserve momentum losslessly & converge!
                self.assertLess(r_fur1["stats"]["impulse_balance_rel"], 1e-4)
                self.assertTrue(r_fur1["stats"]["converged"])
                self.assertLess(r_fur1["stats"]["max_div"], 1e-4)
                r_tuft = s_fur.step_coupled(
                    frame_dt=1.0 / 24.0, ambient_wind=(6.0, 0.0, 0.0),
                    strand_pos=tuft_pts.astype(np.float32), strand_vel=np.zeros((2 * n_tuft, 3), dtype=np.float32),
                    strand_vert_mass=tuft_masses, strand_segs=tuft_segs, strand_diam_m=tuft_diams,
                )
                self.assertGreater(float(r_tuft["strand_pull"][1::2, 0].mean()), 1.0)
                self.assertLess(r_tuft["stats"]["impulse_balance_rel"], 1e-4)
                self.assertTrue(r_tuft["stats"]["converged"])

            # R2-NEW-02: shared-vertex nested solid cubes (exact 2-manifold edge-union, NOT vertex-union!) + P0-04 wall reaction!
            outer = _cube_tris(0.0, 0.0, 0.0, 0.30)
            inner = _cube_tris(0.06, 0.06, 0.06, 0.24)  # shares corner (0.30, 0.30, 0.30) with outer!
            nested = np.vstack([outer, inner])
            with AirflowSession(backend=be, nx=16, ny=16, nz=16, dx=0.06, domain_min=(-0.48, -0.48, -0.48),
                                pressure_iters=24, substeps=1) as s_col:
                col_vel = np.tile(np.array([2.0, 0.0, 0.0], dtype=np.float32), (len(nested), 1))
                s_col.set_solid_mesh(nested, vel_xyz=col_vel)
                _, _, sol_nested = s_col.read_field()
                # All 27 central cells inside BOTH shared-vertex cubes must remain solid=1 (never parity-cancelled to 0!).
                self.assertEqual(int(sol_nested[7:10, 7:10, 7:10].sum()), 27)
                # P0-04: cloth adjacent to solid wall conserves momentum (no impulse lost into prescribed solid MAC face!).
                c_wall = np.array([[0.32, -0.1, -0.1], [0.32, 0.1, -0.1], [0.32, 0.1, 0.1], [0.32, -0.1, 0.1]], dtype=np.float32)
                r_wall = s_col.step_coupled(
                    frame_dt=1.0 / 24.0, ambient_wind=(0.0, 4.0, 0.0),
                    cloth_pos=c_wall, cloth_vel=np.zeros_like(c_wall),
                    cloth_vert_mass=np.full(4, 0.05, dtype=np.float32), cloth_tris=c_tris,
                )
                self.assertLess(r_wall["stats"]["impulse_balance_rel"], 1e-4)
                self.assertTrue(r_wall["stats"]["converged"])
                s_col.snapshot()
                s_col.set_solid_mesh(None)
                _, _, sol_empty = s_col.read_field()
                self.assertEqual(int(sol_empty.sum()), 0)
                s_col.restore()
                _, _, sol_restored = s_col.read_field()
                self.assertEqual(int(sol_restored[7:10, 7:10, 7:10].sum()), 27)
                self.assertEqual(int(sol_restored.sum()), int(sol_nested.sum()))

            # Round 4 P1: coincident duplicate closed cubes preserve interior solid cells (dedup before 2-manifold edge-union!).
            dup_cubes = np.vstack([outer, outer])
            with AirflowSession(backend=be, nx=16, ny=16, nz=16, dx=0.06, domain_min=(-0.48, -0.48, -0.48),
                                pressure_iters=24, substeps=1) as s_dup:
                s_dup.set_solid_mesh(dup_cubes)
                _, _, sol_dup = s_dup.read_field()
                self.assertEqual(int(sol_dup[8, 8, 8]), 1)

            # Round 4 P1: moving wall arriving next to cell with carried sub-ULP U residual preserves momentum balance!
            with AirflowSession(backend=be, nx=14, ny=14, nz=14, dx=0.04, domain_min=(-0.28, -0.28, -0.28),
                                pressure_iters=32, substeps=1, max_accel_mps2=250.0) as s_mv:
                r_m1 = s_mv.step_coupled(
                    frame_dt=1.0 / 24.0, ambient_wind=(4.0, 2.0, 0.0),
                    strand_pos=s_pts.astype(np.float32), strand_vel=np.zeros((2, 3), dtype=np.float32),
                    strand_vert_mass=s_masses, strand_segs=s_segs, strand_diam_m=s_diams,
                )
                self.assertLess(r_m1["stats"]["impulse_balance_rel"], 1e-4)
                wall_left = _cube_tris(-0.14, 0.0, 0.0, 0.12)
                s_mv.set_solid_mesh(wall_left)
                r_m2 = s_mv.step_coupled(
                    frame_dt=1.0 / 24.0, ambient_wind=(4.0, 2.0, 0.0),
                    strand_pos=s_pts.astype(np.float32), strand_vel=np.zeros((2, 3), dtype=np.float32),
                    strand_vert_mass=s_masses, strand_segs=s_segs, strand_diam_m=s_diams,
                )
                self.assertLess(r_m2["stats"]["impulse_balance_rel"], 1e-4)
                self.assertTrue(r_m2["stats"]["converged"])

    def test_unbound_attribute_refusal_canonical_participants_and_missing_nozzle_refusal(self):
        from angelo_agent.studios.airflow.emitters import resolve_frame_nozzles
        from angelo_agent.studios.airflow.recipe import RecipeValidationError, compile_physics_recipe, evaluate_recipe_binding
        # Unbound ATTRIBUTE without default must raise RecipeValidationError.
        c_req = compile_physics_recipe({
            "recipes": [{
                "parameter": "wind_speed", "output_node": "a",
                "nodes": [{"id": "a", "op": "ATTRIBUTE", "attribute": "missing_prop"}],
            }],
        })
        with self.assertRaises(RecipeValidationError):
            evaluate_recipe_binding(c_req["recipe"]["bindings"][0], attributes={})
        # Canonical participants: empty lists ignored & names sorted so INSPECT_RECIPE and SIMULATE match!
        d1 = compile_physics_recipe({"preset": "HAIR_DRYER"}, participants={"cloth": ["B", "A"], "strands": []})["digest"]
        d2 = compile_physics_recipe({"preset": "HAIR_DRYER"}, participants={"cloth": ["A", "B"]})["digest"]
        self.assertEqual(d1, d2)
        # Missing named nozzle object must raise explicit ValueError (no silent positional fallback).
        class _EmptyScene:
            objects = {}
        with self.assertRaises(ValueError):
            resolve_frame_nozzles([{"shape": "CONE", "object": "NonExistentNozzle"}], scene=_EmptyScene())

    def test_cone_tip_radius_memory_report_and_hair_nozzle_handle_remapping(self):
        from angelo_agent.action_v410_registry import extract_v410_extra_refs, remap_v410_extra_refs
        from angelo_agent.studios.airflow.emitters import estimate_airflow_domain
        # P1-08: wide-angle CONE tip radius r_tip = radius + length*tan(spread) must be inside domain!
        dom = estimate_airflow_domain(
            points_list=[], cell_size_m=0.08,
            nozzles=[{
                "shape": "CONE", "position": [0.0, 0.0, 0.0], "velocity_mps": [0.0, 0.0, 5.0],
                "radius_m": 0.1, "length_m": 1.0, "spread_rad": float(np.radians(60.0)),
            }],
        )
        r_tip = 0.1 + 1.0 * np.tan(np.radians(60.0))
        self.assertLessEqual(dom["domain_min"][0], -r_tip + 1e-4)
        self.assertGreaterEqual(dom["domain_max"][0], r_tip - 1e-4)
        # R3-NEW-03: honest host memory footprint reports persistent (121 B/cell) and peak (>= 215 B/cell).
        self.assertGreater(dom["peak_memory_mb"], dom["persistent_memory_mb"])
        self.assertGreaterEqual(dom["persistent_memory_mb"], dom["total_cells"] * 120 / (1024 * 1024) - 0.05)
        self.assertGreaterEqual(dom["peak_memory_mb"], dom["total_cells"] * 214 / (1024 * 1024) - 0.05)
        # P1-08: rotated wide CONE direction=(1,0,1), r=0.1, L=1.0, spread=atan(0.9) covers x >= 1.30815!
        dom_rot = estimate_airflow_domain(
            points_list=[], cell_size_m=0.04, padding_m=0.05,
            nozzles=[{
                "shape": "CONE", "position": [0.0, 0.0, 0.0], "direction": [1.0, 0.0, 1.0],
                "radius_m": 0.1, "length_m": 1.0, "spread_rad": float(np.arctan(0.9)),
            }],
        )
        self.assertGreaterEqual(dom_rot["domain_max"][0], 1.30815)
        # P0-04: 3 mm right triangle at 0.20 kg/m^2 -> exact 3e-7 kg/vert (no 1e-6 floor!).
        from angelo_agent.studios.airflow.coupling import compute_solid_or_cloth_vertex_masses
        v_small = np.array([[0.0, 0.0, 0.0], [0.003, 0.0, 0.0], [0.0, 0.003, 0.0]], dtype=np.float64)
        t_small = np.array([[0, 1, 2]], dtype=np.int32)
        m_small = compute_solid_or_cloth_vertex_masses(v_small, t_small, fabrics_list=[{"density": 0.20}], fabric_of=[0])
        np.testing.assert_allclose(m_small, [3e-7, 3e-7, 3e-7], rtol=1e-4)
        # R2-NEW-07: sparse 8^3 field with 1 active cell requesting 8 tracers returns 8 streaks!
        from angelo_agent.studios.airflow.flow_view import _sample_tracer_streaks
        vel_1 = np.zeros((8, 8, 8, 3), dtype=np.float32)
        vel_1[4, 4, 4] = [3.0, 0.0, 0.0]
        sol_1 = np.zeros((8, 8, 8), dtype=np.uint8)
        streaks_8 = _sample_tracer_streaks(vel_1, sol_1, domain_min=(0.0, 0.0, 0.0), dx=0.1, count=8)
        self.assertEqual(len(streaks_8), 8)
        # Round 4 P1: toggling airflow ON in physics card auto-disables enable_tearing so default UI runs cleanly!
        from angelo_agent import v27_physics_card as vpc
        class _DummySrc:
            def snapshot(self): return vpc.Snapshot()
            def apply(self, *_a, **_kw): return (True, "ok", "OK", "")
        vc_t = vpc.V27PhysicsCard(_DummySrc())
        self.assertTrue(vc_t.enable_tearing)
        from angelo_agent.studios.airflow.card_section import handle_airflow_ui_action
        handle_airflow_ui_action(vc_t, "toggle_airflow", None)
        self.assertTrue(vc_t.enable_airflow)
        self.assertFalse(vc_t.enable_tearing)
        # P1-06: hair_dynamics_sim airflow.nozzles[*].object extracts & remaps $alias / obj: handles!
        params = {"operation": "BAKE_COSSERAT", "groom_object": "$hair", "airflow": {"nozzles": [{"shape": "CONE", "object": "$dryer"}]}}
        handles = extract_v410_extra_refs("hair_dynamics_sim", {"parameters": params})
        self.assertIn("$dryer", handles)
        remap_map = {"$hair": "HairObj", "$dryer": "DryerObj"}
        remap_v410_extra_refs("hair_dynamics_sim", params, lambda r: remap_map.get(r, r))
        self.assertEqual(params["airflow"]["nozzles"][0]["object"], "DryerObj")
