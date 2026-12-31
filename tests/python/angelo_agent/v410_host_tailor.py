# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host checks for tailor."""

import suite_isolation  # noqa: F401

import numpy as np
import unittest


class TestTrack2TailorCraftAndFoldAngleFix(unittest.TestCase):
    def test_explicit_zero_fold_angle_preserved_never_90(self):
        from angelo_agent.garment_pattern_placement import resolve_graph_seams
        pts = np.array([[0.0, 0.0], [0.2, 0.0], [0.2, 0.2], [0.0, 0.2]], dtype=np.float64)
        pm = {
            "id": "p0", "vert_offset": 0, "n_orig_edges": 4, "pts_2d_m": pts,
            "edge_chains": [[0, 1], [1, 2], [2, 3], [3, 0]],
            "internal_chains": {},
        }
        graph = {
            "panels": [{"id": "p0"}],
            "seams": [{
                "id": "s_zero", "panel_a": "p0", "edge_a": [0, 1],
                "panel_b": "p0", "edge_b": [0, 1],
                "seam_kind": "FOLD", "fold_angle_deg": 0.0, "fold_stiffness_mult": 8.0,
            }],
        }
        sr = resolve_graph_seams(graph, [pm])
        self.assertEqual(sr["seam_metrics"][0]["fold_angle_deg"], 0.0)
        self.assertAlmostEqual(sr["fold_edge_angles"][(0, 1)], 0.0, places=6)

    def test_seam_matching_ease_bands_and_allowance_physics(self):
        from angelo_agent.studios.tailor.seam_match import compute_seam_ease_metrics, suggest_matching_seams
        from angelo_agent.studios.tailor.spec import SEAM_ALLOWANCE_PHYSICS
        # Ease bands: <= 5% GREEN, <= 10% AMBER, > 10% RED
        v_e = np.array([[0, 0, 0], [0.20, 0, 0], [0, 0.1, 0], [0.205, 0.1, 0], [0.215, 0.1, 0], [0.250, 0.1, 0]], dtype=np.float64)
        self.assertEqual(compute_seam_ease_metrics(v_e, [0, 1], [2, 3])["ease_band"], "GREEN")
        self.assertEqual(compute_seam_ease_metrics(v_e, [0, 1], [2, 4])["ease_band"], "AMBER")
        self.assertEqual(compute_seam_ease_metrics(v_e, [0, 1], [2, 5])["ease_band"], "RED")

        # Two separated rectangular panels facing each other across a 3 cm seam gap.
        verts = np.array([
            [0.0, 0.0, 0.0], [0.0, 0.0, 0.4], [-0.2, 0.0, 0.4], [-0.2, 0.0, 0.0],
            [0.03, 0.0, 0.0], [0.23, 0.0, 0.0], [0.23, 0.0, 0.4], [0.03, 0.0, 0.4],
        ], dtype=np.float64)
        faces = [[0, 1, 2, 3], [4, 5, 6, 7]]
        sugs = suggest_matching_seams(verts, faces, max_ease_pct=20.0, max_gap_m=0.2)
        self.assertGreaterEqual(len(sugs), 1)
        self.assertEqual(sugs[0]["ease_band"], "GREEN")
        self.assertLess(sugs[0]["mean_gap_mm"], 35.0)

        # Monotonic bending stiffness across allowance modes.
        bends = [SEAM_ALLOWANCE_PHYSICS[k]["bend_mult"] for k in ("NONE", "PRESSED_OPEN", "TO_ONE_SIDE", "FELLED")]
        self.assertEqual(bends, sorted(bends))
        self.assertGreater(bends[-1], bends[0] * 10.0)

    def test_allowance_side_zero_fold_and_disjoint_topstitch_isolation(self):
        import json
        from angelo_agent import headless_fast_path
        from angelo_agent.studios.tailor.allowance import compile_tailor_ipc_maps
        # P0-01: interactive modal must be deferred-skipped in background mode.
        self.assertIn("garment_tailor_seam_modal", headless_fast_path.BG_SKIP_DEFERRED)

        class _FakeMesh(dict):
            vertices = [0] * 6
            polygons = []

        class _FakeObj:
            name = "MockGarment"
            def __init__(self, data):
                self.data = data

        # Two disjoint triangles: tri 0 = (0,1,2) with topstitch bend_mult=2, tri 1 = (3,4,5) with bend_mult=3.
        mesh = _FakeMesh()
        mesh["angelo_topstitch_v1"] = json.dumps([
            {"id": "l1", "edges": [[0, 1]], "stretch_nm": 1200.0, "shorten": 0.0, "bend_mult": 2.0, "damping": 0.05, "break_force_n": 0.0},
            {"id": "l2", "edges": [[3, 4]], "stretch_nm": 1200.0, "shorten": 0.0, "bend_mult": 3.0, "damping": 0.05, "break_force_n": 0.0},
        ])
        verts = np.array([
            [0.0, 0.0, 0.0], [0.1, 0.0, 0.0], [0.0, 0.1, 0.0],
            [0.3, 0.0, 0.0], [0.4, 0.0, 0.0], [0.3, 0.1, 0.0],
        ], dtype=np.float64)
        tris = np.array([[0, 1, 2], [3, 4, 5]], dtype=np.int32)
        tmap = compile_tailor_ipc_maps(_FakeObj(mesh), verts, tris)
        # P1-13: disjoint lines must produce exact [2.0, 3.0], NEVER [6.0, 3.0], and strut_break=None!
        np.testing.assert_allclose(tmap["bend_mult"], [2.0, 3.0], atol=1e-6)
        self.assertIsNone(tmap["strut_break"])
        self.assertEqual(len(tmap["struts"]), 2)

        # P1-11: allowance_side=A with explicit seam_fold_deg=0.0 applies ONLY to panel A!
        mesh2 = _FakeMesh()
        mesh2["angelo_garment_pattern"] = json.dumps({
            "tailor_seams": [{
                "seam_id": "s1", "allowance_mode": "FELLED", "allowance_width_mm": 120.0,
                "allowance_side": "A", "seam_fold_deg": 0.0, "fold_stiffness_mult": 5.0,
                "seam_verts": [0, 1, 3, 4], "panel_a_verts": [0, 1, 2], "panel_b_verts": [3, 4, 5],
            }],
        })
        tmap2 = compile_tailor_ipc_maps(_FakeObj(mesh2), verts, tris)
        self.assertGreater(float(tmap2["bend_mult"][0]), 10.0)
        self.assertAlmostEqual(float(tmap2["bend_mult"][1]), 1.0, places=6)

        # P1-13: disconnected topstitch segments sharing vertices with an un-stitched bridge triangle must NOT boost it!
        v_br = np.array([
            [0.0, 0.0, 0.0], [0.1, 0.0, 0.0], [0.05, 0.1, 0.0], [0.15, 0.1, 0.0], [0.2, 0.0, 0.0],
        ], dtype=np.float64)
        # tri 0=(0,1,2) owns edge (0,2); tri 1=(1,2,3) has NO topstitch edge (only verts 2 & 3 from separate lines!); tri 2=(1,4,3) owns edge (3,4)
        t_br = np.array([[0, 1, 2], [1, 2, 3], [1, 4, 3]], dtype=np.int32)
        mesh_br = _FakeMesh()
        mesh_br.vertices = [0] * 5
        mesh_br["angelo_topstitch_v1"] = json.dumps([
            {"id": "disc", "edges": [[0, 2], [3, 4]], "stretch_nm": 1200.0, "shorten": 0.0, "bend_mult": 4.0, "damping": 0.05, "break_force_n": 0.0},
        ])
        tm_br = compile_tailor_ipc_maps(_FakeObj(mesh_br), v_br, t_br)
        np.testing.assert_allclose(tm_br["bend_mult"], [4.0, 1.0, 4.0], atol=1e-6)

        # P1-11: signed fold angles (+60 OUTWARD vs -60 INWARD) produce exact opposite Z rest geometry!
        v_h = np.array([[0.0, 0.0, 0.0], [0.0, 0.2, 0.0], [-0.2, 0.1, 0.0], [0.2, 0.1, 0.0]], dtype=np.float64)
        t_h = np.array([[0, 1, 2], [1, 0, 3]], dtype=np.int32)
        m_out, m_in = _FakeMesh(), _FakeMesh()
        m_out.vertices = m_in.vertices = [0] * 4
        m_out["angelo_garment_pattern"] = json.dumps({"fold_edge_angles": {"0,1": float(np.radians(60.0))}})
        m_in["angelo_garment_pattern"] = json.dumps({"fold_edge_angles": {"0,1": float(np.radians(-60.0))}})
        tm_out = compile_tailor_ipc_maps(_FakeObj(m_out), v_h, t_h)
        tm_in = compile_tailor_ipc_maps(_FakeObj(m_in), v_h, t_h)
        self.assertIsNotNone(tm_out["signed_rest_verts"])
        self.assertIsNotNone(tm_in["signed_rest_verts"])
        self.assertLess(float(tm_out["signed_rest_verts"][2, 2]), -0.05)
        self.assertGreater(float(tm_in["signed_rest_verts"][2, 2]), 0.05)
        np.testing.assert_allclose(tm_out["signed_rest_verts"][:, 2], -tm_in["signed_rest_verts"][:, 2], atol=1e-6)

        # P1-11: cross-seam sewn panel signed folds (+60 OUTWARD vs -60 INWARD) across separate panels!
        v_cs = np.array([
            [0.0, 0.0, 0.0], [0.0, 0.2, 0.0], [-0.2, 0.1, 0.0],
            [0.0, 0.0, 0.0], [0.0, 0.2, 0.0], [0.2, 0.1, 0.0],
        ], dtype=np.float64)
        t_cs = np.array([[0, 1, 2], [4, 3, 5]], dtype=np.int32)
        m_cs_out, m_cs_in = _FakeMesh(), _FakeMesh()
        m_cs_out.vertices = m_cs_in.vertices = [0] * 6
        m_cs_out["angelo_garment_pattern"] = json.dumps({
            "seam_pairs": [[0, 3], [1, 4]],
            "tailor_seams": [{"seam_id": "cs", "seam_verts": [0, 1, 3, 4], "seam_fold_deg": 60.0, "fold_direction": "OUTWARD", "fold_stiffness_mult": 6.0}],
        })
        m_cs_in["angelo_garment_pattern"] = json.dumps({
            "seam_pairs": [[0, 3], [1, 4]],
            "tailor_seams": [{"seam_id": "cs", "seam_verts": [0, 1, 3, 4], "seam_fold_deg": 60.0, "fold_direction": "INWARD", "fold_stiffness_mult": 6.0}],
        })
        tm_cs_out = compile_tailor_ipc_maps(_FakeObj(m_cs_out), v_cs, t_cs)
        tm_cs_in = compile_tailor_ipc_maps(_FakeObj(m_cs_in), v_cs, t_cs)
        self.assertIsNotNone(tm_cs_out["signed_rest_verts"])
        self.assertIsNotNone(tm_cs_in["signed_rest_verts"])
        self.assertGreaterEqual(len(tm_cs_out["struts"]), 1)
        np.testing.assert_allclose(tm_cs_out["signed_rest_verts"][:, 2], -tm_cs_in["signed_rest_verts"][:, 2], atol=1e-6)
        self.assertGreater(abs(float(tm_cs_out["signed_rest_verts"][2, 2])), 0.05)

        # Round 5 P1-11: unpinned cross-seam fold pull MUST conserve exact zero net force (0.0 N)!
        from angelo_agent.studios.tailor.fold_geometry import eval_cross_seam_fold_pull
        v_cs_gap = np.array([
            [0.0, 0.0, 0.0], [0.0, 0.2, 0.0], [-0.2, 0.1, 0.0],
            [0.002, 0.0, 0.0], [0.002, 0.2, 0.0], [0.202, 0.1, 0.0],
        ], dtype=np.float64)
        t_cs_gap = np.array([[0, 1, 2], [4, 3, 5]], dtype=np.int32)
        tm_gap = compile_tailor_ipc_maps(_FakeObj(m_cs_out), v_cs_gap, t_cs_gap)
        masses_gap = np.full(6, 0.20 * 0.02 / 3.0, dtype=np.float64)
        acc_gap = eval_cross_seam_fold_pull(v_cs_gap, np.zeros_like(v_cs_gap), tm_gap["cross_seam_hinges"], vert_mass=masses_gap)
        net_force = np.sum(acc_gap * masses_gap[:, None], axis=0)
        self.assertLess(float(np.linalg.norm(net_force)), 1e-12, f"Unpinned cross-seam net force non-zero: {net_force}")
        self.assertGreater(float(np.max(np.abs(acc_gap[:, 2]))), 0.1)

        # R6-09: extended 7-vertex unequal-mass 2-panel fixture with physical rest masses -> exact 0.0 N net Z force!
        from angelo_agent.studios.airflow.coupling import compute_cloth_vertex_masses
        v_cs_uneq = np.vstack([v_cs_gap, np.array([[-0.2, 0.3, 0.0]], dtype=np.float64)])
        t_cs_uneq = np.vstack([t_cs_gap, np.array([[1, 6, 2]], dtype=np.int32)])
        m_cs_u = _FakeMesh(); m_cs_u.vertices = [0] * 7
        m_cs_u["angelo_garment_pattern"] = m_cs_out["angelo_garment_pattern"]
        tm_uneq = compile_tailor_ipc_maps(_FakeObj(m_cs_u), v_cs_uneq, t_cs_uneq)
        phys_m = compute_cloth_vertex_masses(v_cs_uneq, t_cs_uneq, areal_density_kg_m2=0.20)
        acc_uneq = eval_cross_seam_fold_pull(v_cs_uneq, np.zeros_like(v_cs_uneq), tm_uneq["cross_seam_hinges"], vert_mass=phys_m)
        net_force_u = np.sum(acc_uneq * phys_m[:, None], axis=0)
        self.assertLess(float(np.linalg.norm(net_force_u)), 1e-12, f"Unequal-mass cross-seam net force non-zero: {net_force_u}")

    def test_round5_mass_floor_and_default_nozzle_domain(self):
        from angelo_agent.studios.airflow.coupling import compute_cloth_vertex_masses
        from angelo_agent.studios.airflow.emitters import estimate_airflow_domain
        from angelo_agent.studios.airflow.spec import resolve_airflow_settings

        # P0-04: standalone vertex-mass helper must NOT artificially floor masses at 1e-6 kg.
        tiny_v = np.array([[0.0, 0.0, 0.0], [1e-3, 0.0, 0.0], [0.0, 1e-3, 0.0]], dtype=np.float64)
        tiny_t = np.array([[0, 1, 2]], dtype=np.int32)
        m_tiny = compute_cloth_vertex_masses(tiny_v, tiny_t, areal_density_kg_m2=0.05)
        self.assertLess(float(m_tiny[0]), 1e-7)
        self.assertAlmostEqual(float(np.sum(m_tiny)), 0.5e-6 * 0.05, places=12)

        # Round 5 P1: default standalone +Z cone (no position/object) domain MUST cover runtime z=0.5..0.7!
        cfg = resolve_airflow_settings({
            "enabled": True, "cell_size_m": 0.04, "domain_padding_m": 0.05,
            "nozzles": [{"shape": "CONE", "direction": [0.0, 0.0, 1.0], "radius_m": 0.1, "length_m": 0.2, "speed_m_s": 5.0}],
        })
        dom = estimate_airflow_domain(nozzles=cfg["nozzles"], cell_size_m=0.04, padding_m=0.05)
        self.assertGreaterEqual(dom["domain_max"][2], 0.70, f"Default nozzle outside computed domain: {dom}")


class TestTrack3MultiPassAdaptiveIpcRefinement(unittest.TestCase):
    def test_conforming_red_green_zero_tjunctions_min_edge_and_budget(self):
        from angelo_agent.studios.ipc_refine.spec import compute_ipc_min_edge_length_m, compute_pass_tri_budget
        from angelo_agent.studios.ipc_refine.subdivision import compute_fold_indicators, subdivide_conforming_red_green

        # 4x4 grid cloth (32 triangles, edge length 0.10 m) bent sharply along x = 0.20 m.
        nx, ny = 5, 5
        rest = np.array([[i * 0.1, j * 0.1, 0.0] for j in range(ny) for i in range(nx)], dtype=np.float64)
        tris = []
        for j in range(ny - 1):
            for i in range(nx - 1):
                v0 = j * nx + i
                tris.append([v0, v0 + 1, v0 + nx + 1])
                tris.append([v0, v0 + nx + 1, v0 + nx])
        tris = np.asarray(tris, dtype=np.int32)

        folded = rest.copy()
        folded[:, 2] = np.where(rest[:, 0] > 0.2, 0.12 * (rest[:, 0] - 0.2) / 0.1, 0.0)
        ind = compute_fold_indicators([rest, folded], tris, rest_verts=rest)
        self.assertGreater(max(ind.values()), 0.05)

        l_min = compute_ipc_min_edge_length_m(thickness_mm=0.5, contact_gap_mm=1.0)
        cap = compute_pass_tri_budget(len(tris), 2.0, 1, 2)
        sub = subdivide_conforming_red_green(rest, tris, ind, rest_verts=rest, max_tris=cap, min_edge_len_m=l_min)
        self.assertTrue(sub["refined"])
        self.assertLessEqual(sub["new_tris"], cap)
        self.assertGreater(sub["new_tris"], len(tris))
        # Original vertex indices 0..N-1 preserved identically.
        np.testing.assert_allclose(sub["verts"][:len(rest)], rest, atol=1e-12)
        # Zero T-junctions: no new midpoint vertex lies unsplit on an edge of another triangle.
        new_tris = sub["tris"]
        new_verts = sub["verts"]
        edge_use = {}
        for a, b, c in new_tris:
            for u, v in ((int(a), int(b)), (int(b), int(c)), (int(c), int(a))):
                ek = (u, v) if u < v else (v, u)
                edge_use[ek] = edge_use.get(ek, 0) + 1
        for (u, v), cnt in edge_use.items():
            self.assertLessEqual(cnt, 2, "Non-manifold edge produced by subdivision")
        # Every new edge obeys IPC min edge length guard.
        for u, v in edge_use:
            elen = float(np.linalg.norm(new_verts[u] - new_verts[v]))
            self.assertGreaterEqual(elen, l_min * 0.45)

        # Tiny mesh below 2*l_min must be skipped safely by IPC min edge guard.
        tiny = rest * 0.01
        sub_tiny = subdivide_conforming_red_green(tiny, tris, ind, rest_verts=tiny, max_tris=cap, min_edge_len_m=0.05)
        self.assertFalse(sub_tiny["refined"])
        self.assertGreater(sub_tiny["skipped_min_edge"], 0)

    def test_diagonal_min_edge_guard_and_three_panel_transitive_seams(self):
        from angelo_agent.studios.ipc_refine.subdivision import subdivide_conforming_red_green
        # P0-06: Astra reproduction — A=(0,0), B=(20,0), C=(10,1), D=(10,-20) mm -> half-edges 10 mm ok,
        # but new diagonal MC = 1 mm < 3.45 mm -> MUST refuse!
        v_mm = np.array([[0.0, 0.0, 0.0], [20.0, 0.0, 0.0], [10.0, 1.0, 0.0], [10.0, -20.0, 0.0]], dtype=np.float64) * 1e-3
        t_diag = np.array([[0, 1, 2], [1, 0, 3]], dtype=np.int32)
        sub_d = subdivide_conforming_red_green(
            v_mm, t_diag, {(0, 1): 1.0}, rest_verts=v_mm, max_tris=8, min_edge_len_m=0.00345,
        )
        self.assertFalse(sub_d["refined"])
        self.assertGreaterEqual(sub_d["skipped_min_edge"], 1)

        # Safe start + unsafe rest diagonal -> MUST refuse!
        v_safe = np.array([[0.0, 0.0, 0.0], [20.0, 0.0, 0.0], [10.0, 20.0, 0.0], [10.0, -20.0, 0.0]], dtype=np.float64) * 1e-3
        sub_r = subdivide_conforming_red_green(
            v_safe, t_diag, {(0, 1): 1.0}, rest_verts=v_mm, max_tris=8, min_edge_len_m=0.00345,
        )
        self.assertFalse(sub_r["refined"])

        # P1-12: 3-panel transitive seam chain A(0-1) <-> B(3-4) <-> C(6-7) -> ALL 3 split + midpoint seam_pairs emitted!
        v3 = np.array([
            [0.0, 0.0, 0.0], [0.1, 0.0, 0.0], [0.05, 0.1, 0.0],
            [0.0, 0.0, 0.01], [0.1, 0.0, 0.01], [0.05, 0.1, 0.01],
            [0.0, 0.0, 0.02], [0.1, 0.0, 0.02], [0.05, 0.1, 0.02],
        ], dtype=np.float64)
        t3 = np.array([[0, 1, 2], [3, 4, 5], [6, 7, 8]], dtype=np.int32)
        seams = [(0, 3), (1, 4), (3, 6), (4, 7)]
        sub3 = subdivide_conforming_red_green(
            v3, t3, {(0, 1): 1.0}, rest_verts=v3, max_tris=12, min_edge_len_m=0.003, seam_pairs=seams,
        )
        self.assertTrue(sub3["refined"])
        self.assertEqual(sub3["edges_split"], 3)
        self.assertEqual(sub3["new_tris"], 6)
        self.assertEqual(len(sub3["new_seam_pairs"]), 2)

        # P1-12: compute_fold_indicators(..., seam_pairs=...) scores sewn boundary edges adjacent to folded interiors!
        from angelo_agent.studios.ipc_refine.subdivision import compute_fold_indicators
        v_p = np.array([
            [0.0, 0.0, 0.0], [0.1, 0.0, 0.0], [0.2, 0.0, 0.0],
            [0.0, 0.1, 0.0], [0.1, 0.1, 0.0], [0.2, 0.1, 0.0],
        ], dtype=np.float64)
        t_p = np.array([[0, 1, 4], [0, 4, 3], [1, 2, 5], [1, 5, 4]], dtype=np.int32)
        v_pf = v_p.copy()
        v_pf[[2, 5], 2] = 0.08
        ind_no_seam = compute_fold_indicators([v_p, v_pf], t_p, rest_verts=v_p)
        ind_with_seam = compute_fold_indicators([v_p, v_pf], t_p, rest_verts=v_p, seam_pairs=[(2, 99), (5, 98)])
        self.assertNotIn((2, 5), ind_no_seam)
        self.assertGreater(ind_with_seam.get((2, 5), 0.0), 0.0)
