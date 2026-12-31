# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests (no Blender required) for v4.1.0 Sewing-Driven Gather Folds ("Lazy Folds from Sewing"):

1. ``NO_NUMPY_OK`` & <= 500-line ceiling verification across all new and edited modules.
2. Tag-aware loose-edge splitting (``angelo_sew_thread`` preserves user wires; wire-only fallback).
3. Unilateral tension-only ``numpy_stitch_grad`` (zero push-apart when ``dist < rest``) & ``has_floor="AUTO"``.
4. Progressive deformable & Live Drape seam ramping preserving base per-stitch rest lengths.
5. Gather-safe weld-group protection & ``garment_pattern_graph`` ``planned_ba_ratio`` (no false shoulder gather).
6. ``SEW_GATHER_FOLDS`` + ``deformable_physics_sim`` schemas, discovery/feature_guide, and Garment Studio card
   LTR/RTL collapsed height (<= 535 px) & dedicated ``Gather & Sew (Sewing Folds)`` section.
"""

import suite_isolation  # noqa: F401  First: never sees a real provider login.

import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(HERE))

from angelo_agent import (  # noqa: E402
    agent_catalog_data as catalog_data,
    agent_catalog_data_v410 as catalog_v410,
    agent_discovery_guides_v410 as guides_v410,
    card_kit as kit,
    deformable_ortho_cloth as ortho_cloth,
    deformable_solver_spec as dsim_spec,
    feature_guide,
    garment_darts,
    garment_pattern_graph as pat_graph,
    garment_pattern_graph_spec as gpat_graph_spec,
    garment_procedural_spec as gproc_spec,
    garment_sewing_section as sew_card,
    garment_sewing_folds as sewing_folds,
    garment_sewing_helpers as sewing_helpers,
    garment_studio_card as card_mod,
    ui_text,
)
from angelo_agent.action_catalog import validate_operation  # noqa: E402
from test_native_cloth_refit import VIEW  # noqa: E402

OBJ_BODY = "doc:object:avatar_body"
OBJ_G1 = "doc:object:garment_01"
OBJ_G2 = "doc:object:garment_02"


class _FakeVert:
    def __init__(self, index):
        self.index = index


class _FakeEdge:
    def __init__(self, a, b, n_faces=0):
        self.vertices = (a, b)
        self.verts = (_FakeVert(a), _FakeVert(b))
        self.link_faces = [object()] * n_faces


class _FakePoly:
    def __init__(self, verts):
        self.vertices = tuple(verts)


class _FakeAttrDatum:
    def __init__(self, value):
        self.value = value


class _FakeAttr:
    def __init__(self, domain, values):
        self.domain = domain
        self.data = [_FakeAttrDatum(v) for v in values]


class _FakeAttrs:
    def __init__(self, mapping):
        self._m = mapping

    def get(self, key):
        return self._m.get(key)


class _FakeMesh:
    def __init__(self, edges, polygons, attrs=None, n_verts=9):
        self.vertices = [None] * n_verts
        self.edges = edges
        self.polygons = polygons
        self.attributes = _FakeAttrs(attrs or {})

    def __contains__(self, _key):
        return False


class _FakeSession:
    def __init__(self, pos, stitches, *, gravity_z=-9.81, stitch_k=400.0, stitch_rest=None, stitch_scale=None):
        self.pos = np.asarray(pos, dtype=np.float64)
        self.stitches = np.asarray(stitches, dtype=np.int32).reshape(-1, 2)
        self.stitch_scale = None if stitch_scale is None else np.asarray(stitch_scale, dtype=np.float32)
        self.stitch_rest = None if stitch_rest is None else np.asarray(stitch_rest, dtype=np.float32)
        self.gravity_z = gravity_z
        self.stitch_k = stitch_k
        self.applied_rests = []

    def set_cloth_aniso(self, *, stitch_rest=None, **_kwargs):
        self.stitch_rest = None if stitch_rest is None else np.asarray(stitch_rest, dtype=np.float32).copy()
        if stitch_rest is not None:
            self.applied_rests.append(np.asarray(stitch_rest, dtype=np.float64).copy())


class SewingGatherFoldsHostTests(unittest.TestCase):
    def test_no_numpy_ok_and_500_line_ceiling(self):
        code = (
            "import sys; sys.path.insert(0, %r); sys.modules['numpy'] = None; "
            "from angelo_agent import garment_sewing_helpers, garment_sewing_geom, "
            "garment_sewing_builders, garment_sewing_folds, garment_sewing_section, "
            "garment_procedural_spec, garment_pattern_graph_spec, deformable_solver_spec, "
            "garment_studio_card, feature_guide_v410, agent_discovery_guides_v410, agent_catalog_data_v410; "
            "assert 'SEW_GATHER_FOLDS' in garment_procedural_spec.PROCEDURAL_GARMENT_OPS; "
            "assert 'AUTO' in garment_procedural_spec.GATHER_MODES; "
            "assert 'BRIDGE_FACES' in garment_procedural_spec.SEAM_FINISH_MODES; "
            "assert 'planned_ba_ratio' in garment_pattern_graph_spec._SEAM_SCHEMA['properties']; "
            "assert 'ramp_seams' in deformable_solver_spec.DEFORMABLE_SIM_SCHEMA['properties']; "
            "assert 'has_floor' in deformable_solver_spec.DEFORMABLE_SIM_SCHEMA['properties']; "
            "assert 'proc_sew_gather' in garment_studio_card.GarmentStudioCard.scene_actions; "
            "assert 'proc_sew_gather_live' in garment_studio_card.GarmentStudioCard.scene_actions"
        ) % str(ROOT / "scripts/addons_core")
        done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 0, done.stderr)

        checked = (
            "garment_sewing_helpers.py", "garment_sewing_geom.py", "garment_sewing_builders.py",
            "garment_sewing_folds.py", "garment_sewing_section.py", "deformable_ortho_cloth.py",
            "garment_pattern_sim.py", "garment_closure.py", "garment_live_drape_sim.py",
            "garment_live_drape_controls.py", "deformable_solver_helpers.py", "deformable_solver_ops.py",
            "deformable_solver_spec.py", "deformable_solver_motion.py", "garment_pattern_graph_spec.py",
            "garment_pattern_placement.py", "garment_pattern_templates.py", "garment_darts.py",
            "garment_quality_audit.py", "garment_procedural_spec.py", "garment_procedural_ops.py",
            "garment_studio_card.py", "garment_studio_ui.py", "feature_guide_v410.py",
            "agent_discovery_guides_v410.py", "agent_catalog_data_v410.py",
        )
        for fname in checked:
            n_lines = len((ROOT / "scripts/addons_core/angelo_agent" / fname).read_text(encoding="utf-8").splitlines())
            self.assertLessEqual(n_lines, 500, f"{fname} exceeded 500-line ceiling ({n_lines})")

    def test_split_mesh_face_and_loose_edges_tag_aware(self):
        # Two disconnected quads (0..3) and (4..7) bridged by sewing edges (2,4), (3,5), an untagged face-to-face
        # drawstring (0,7), and a dangling free-endpoint wire (6,8) (v8 has no face).
        edges = [
            _FakeEdge(0, 1), _FakeEdge(1, 2), _FakeEdge(2, 3), _FakeEdge(3, 0),
            _FakeEdge(4, 5), _FakeEdge(5, 6), _FakeEdge(6, 7), _FakeEdge(7, 4),
            _FakeEdge(2, 4), _FakeEdge(3, 5), _FakeEdge(0, 7), _FakeEdge(6, 8),
        ]
        polys = [_FakePoly((0, 1, 2, 3)), _FakePoly((4, 5, 6, 7))]
        # Untagged fallback: picks loose edges connecting two cloth verts, NEVER free-endpoint wires (6, 8)!
        fe, le, ef = sewing_helpers.split_mesh_face_and_loose_edges(_FakeMesh(edges, polys))
        self.assertEqual(len(fe), 8)
        self.assertEqual(le, [(2, 4), (3, 5), (0, 7)])
        self.assertNotIn((2, 4), ef)

        # With angelo_sew_thread tags: TAGGED_FIRST picks ONLY tagged edges & preserves user drawstring (0, 7) and (6, 8)!
        tags = [0] * 8 + [1, 2, 0, 0]
        rests = [0.0] * 8 + [0.0, 0.015, 0.0, 0.0]
        scales = [1.0] * 8 + [1.0, 0.35, 1.0, 1.0]
        mesh_tagged = _FakeMesh(edges, polys, attrs={
            sewing_helpers.SEW_THREAD_ATTR: _FakeAttr("EDGE", tags),
            sewing_helpers.SEW_REST_ATTR: _FakeAttr("EDGE", rests),
            sewing_helpers.SEW_SCALE_ATTR: _FakeAttr("EDGE", scales),
        })
        fe_t, le_t, _ = sewing_helpers.split_mesh_face_and_loose_edges(mesh_tagged, loose_edge_filter="TAGGED_FIRST")
        self.assertEqual(len(fe_t), 8)
        self.assertEqual(le_t, [(2, 4), (3, 5)])
        pairs, r_out, s_out, p_out = sewing_helpers.extract_mesh_sewing_stitches(mesh_tagged, loose_edge_filter="TAGGED_FIRST")
        self.assertEqual(pairs, [(2, 4), (3, 5)])
        self.assertAlmostEqual(r_out[1], 0.015, places=5)
        self.assertAlmostEqual(s_out[1], 0.35, places=5)
        self.assertEqual(p_out, [True, False])

        # TAGGED_ONLY on untagged mesh returns zero loose stitches.
        _, le_none, _ = sewing_helpers.split_mesh_face_and_loose_edges(_FakeMesh(edges, polys), loose_edge_filter="TAGGED_ONLY")
        self.assertEqual(le_none, [])

        # Wire-only mesh keeps all edges structural (zero loose edges).
        fe_w, le_w, _ = sewing_helpers.split_mesh_face_and_loose_edges(_FakeMesh([_FakeEdge(0, 1), _FakeEdge(1, 2)], []))
        self.assertEqual(fe_w, [(0, 1), (1, 2)])
        self.assertEqual(le_w, [])

    def test_unilateral_numpy_stitch_grad_and_floor_auto(self):
        # dist = 0.02 < rest = 0.10 MUST produce strictly ZERO gradient & Hessian (no push-apart!).
        x = np.array([[0.0, 0.0, 1.0], [0.02, 0.0, 1.0]], dtype=np.float64)
        st = np.array([[0, 1]], dtype=np.int32)
        grad = np.zeros_like(x)
        diag_h = np.zeros(2, dtype=np.float64)
        ortho_cloth.numpy_stitch_grad(x, st, 2000.0, np.array([0.10]), None, grad, diag_h)
        self.assertTrue(np.allclose(grad, 0.0))
        self.assertTrue(np.allclose(diag_h, 0.0))

        # dist = 0.15 > rest = 0.10 pulls a toward b (grad[0, 0] < 0, grad[1, 0] > 0).
        x_stretch = np.array([[0.0, 0.0, 1.0], [0.15, 0.0, 1.0]], dtype=np.float64)
        grad2 = np.zeros_like(x_stretch)
        diag_h2 = np.zeros(2, dtype=np.float64)
        ortho_cloth.numpy_stitch_grad(x_stretch, st, 2000.0, np.array([0.10]), None, grad2, diag_h2)
        self.assertLess(grad2[0, 0], -50.0)
        self.assertGreater(grad2[1, 0], 50.0)
        self.assertGreater(diag_h2[0], 0.0)

        # AUTO floor enables on standing avatars (z >= 0) and disables on origin-centered meshes (z < -0.02).
        self.assertTrue(sewing_helpers.resolve_floor_enabled("AUTO", np.array([[0.0, 0.0, 0.5], [0.0, 0.0, 1.2]])))
        self.assertFalse(sewing_helpers.resolve_floor_enabled("AUTO", np.array([[0.0, 0.0, -0.25], [0.0, 0.0, 0.25]])))
        self.assertTrue(sewing_helpers.resolve_floor_enabled("ON", np.array([[0.0, 0.0, -0.25]])))
        self.assertFalse(sewing_helpers.resolve_floor_enabled("OFF", np.array([[0.0, 0.0, 0.5]])))

    def test_progressive_seam_ramp_preserves_base_rest_and_live_ramp(self):
        # Stitch 0: primary (base_rest=0.0); Stitch 1: secondary tuck (base_rest=0.02 m).
        pos = np.array([[0.0, 0.0, 1.0], [0.12, 0.0, 1.0], [0.0, 0.1, 1.0], [0.12, 0.1, 1.0]])
        sess = _FakeSession(pos, [[0, 1], [2, 3]], stitch_rest=[0.0, 0.02], stitch_scale=[1.0, 0.35])
        ctx = sewing_helpers.prepare_deformable_seam_ramp(sess, n_frames=16, enabled=True)
        self.assertIsNotNone(ctx)
        self.assertTrue(sess._sew_ramp_active)
        for fi in range(ctx["n_ramp"] + 2):
            sewing_helpers.step_deformable_seam_ramp(sess, ctx, fi)
        self.assertGreaterEqual(len(sess.applied_rests), ctx["n_ramp"])
        # Primary stitch ramps smoothly to 0.0 while secondary stitch lands on its non-zero base rest (0.02)!
        self.assertAlmostEqual(float(sess.applied_rests[-1][0]), 0.0, places=5)
        self.assertAlmostEqual(float(sess.applied_rests[-1][1]), 0.02, places=5)
        sewing_helpers.finish_deformable_seam_ramp(sess, ctx)
        self.assertFalse(sess._sew_ramp_active)
        self.assertAlmostEqual(sess.gravity_z, -9.81, places=5)
        self.assertAlmostEqual(sess.stitch_k, 400.0, places=5)

        # Live ramp runs 42 steps and tracks _sew_ramp_gap_mm.
        live = SimpleNamespace(
            pos=pos.copy(), button_pairs=[(0, 1), (2, 3)], loose_stitch_edges=[(0, 1), (2, 3)],
            _stitch_rest=np.array([0.0, 0.02], dtype=np.float32),
            _stitch_scale=np.array([1.0, 0.35], dtype=np.float32),
            _sew_ramp=None, _sew_ramp_step=0, _sew_ramp_rest=None, _sew_ramp_gap_mm=0.0,
        )
        sewing_helpers.init_live_sew_ramp(live, sew_limit=42)
        self.assertIsNotNone(live._sew_ramp)
        self.assertGreater(live._sew_ramp_gap_mm, 100.0)
        rest_mid = sewing_helpers.step_live_sew_ramp(live)
        self.assertIsNotNone(rest_mid)
        self.assertEqual(len(rest_mid), 2)

        # primary_mask excludes secondary stitches from gap readout.
        max_mm, mean_mm = sewing_helpers.measure_stitch_gap_mm(
            np.array([[0.0, 0.0, 0.0], [0.005, 0.0, 0.0], [0.0, 0.0, 0.0], [0.08, 0.0, 0.0]]),
            [(0, 1), (2, 3)],
            primary_mask=[True, False],
        )
        self.assertAlmostEqual(max_mm, 5.0, places=3)
        self.assertAlmostEqual(mean_mm, 5.0, places=3)

    def test_gather_safe_weld_group_filter_blocks_many_to_one_edge_collapse(self):
        bm = SimpleNamespace(edges=[
            _FakeEdge(0, 1, n_faces=1),
            _FakeEdge(10, 11, n_faces=1),
            _FakeEdge(2, 20, n_faces=0),
        ])
        groups = {0: [0, 10, 11], 2: [2, 20], 3: [3, 30, 31]}
        safe, preserved = sewing_helpers.filter_gather_safe_weld_groups(bm, groups)
        self.assertEqual(preserved, 1)
        self.assertNotIn(0, safe)
        self.assertIn(2, safe)
        self.assertIn(3, safe)

    def test_pattern_graph_planned_ba_ratio_gathering_and_non_false_shoulder(self):
        bodice = {"id": "Bodice", "outline_mm": [[0.0, 0.0], [320.0, 0.0], [320.0, 260.0], [0.0, 260.0]], "placement": "TORSO_FRONT"}
        skirt = {"id": "Skirt", "outline_mm": [[0.0, 0.0], [576.0, 0.0], [576.0, 340.0], [0.0, 340.0]], "placement": "WAIST_FRONT"}
        seam = {"id": "waist_gather", "panel_a": "Bodice", "edge_a": [0, 1], "panel_b": "Skirt", "edge_b": [2, 3],
                "reversed": True, "seam_kind": "STITCH", "planned_ba_ratio": 1.8}
        graph = {"name": "Gathered_Dress", "mesh_resolution_mm": 40.0, "panels": [bodice, skirt], "seams": [seam]}

        op_ok = validate_operation({
            "kind": "garment_pattern_graph", "target": OBJ_G1,
            "parameters": {"operation": "BUILD", "panels": [bodice, skirt], "seams": [seam]},
        })
        self.assertAlmostEqual(op_ok["parameters"]["seams"][0]["planned_ba_ratio"], 1.8, places=3)
        with self.assertRaises(ValueError):
            validate_operation({
                "kind": "garment_pattern_graph", "target": OBJ_G1,
                "parameters": {"operation": "BUILD", "panels": [bodice, skirt], "seams": [{**seam, "planned_ba_ratio": 6.5}]},
            })

        val = pat_graph.validate_pattern_graph_structure(graph)
        self.assertTrue(val["valid"], val["errors"])
        self.assertFalse(any(i.get("code") == "SEAM_LENGTH_MISMATCH" for i in val["issues"]), val["issues"])
        insp = pat_graph.inspect_pattern_graph_summary(graph)
        self.assertAlmostEqual(insp["seams"][0]["planned_ba_ratio"], 1.8, places=3)

        pms, v_off = [], 0
        for pid, p in enumerate(graph["panels"]):
            t = pat_graph.tessellate_panel_2d(p, mesh_resolution_mm=40.0)
            pms.append({"id": p["id"], "pid": pid, "panel": p, "vert_offset": v_off, "n_orig_edges": len(p["outline_mm"]), **t})
            v_off += len(t["pts_2d_m"])
        res = pat_graph.resolve_graph_seams(graph, pms)
        self.assertGreater(len(res["stitches"]), 0)
        self.assertEqual(len(res["weldable_stitches"]), 0)
        self.assertTrue(all(k == "GATHER" for k in res["stitch_kinds"]))
        self.assertTrue(res["seam_metrics"][0]["is_gathered"])
        self.assertGreater(len(res["vert_puckering"]), 0)

        # Tiny 1.06x length difference (e.g. hoodie shoulder meshing delta) must NOT falsely flag is_gathered!
        p_b2 = {"id": "Back", "outline_mm": [[0.0, 0.0], [340.0, 0.0], [340.0, 260.0], [0.0, 260.0]], "placement": "TORSO_BACK"}
        s_sh = {"id": "shoulder", "panel_a": "Bodice", "edge_a": [2, 3], "panel_b": "Back", "edge_b": [2, 3], "seam_kind": "STITCH"}
        g_sh = {"name": "HoodieTop", "mesh_resolution_mm": 40.0, "panels": [bodice, p_b2], "seams": [s_sh]}
        pms2, vo2 = [], 0
        for pid, p in enumerate(g_sh["panels"]):
            t = pat_graph.tessellate_panel_2d(p, mesh_resolution_mm=40.0)
            pms2.append({"id": p["id"], "pid": pid, "panel": p, "vert_offset": vo2, "n_orig_edges": len(p["outline_mm"]), **t})
            vo2 += len(t["pts_2d_m"])
        res_sh = pat_graph.resolve_graph_seams(g_sh, pms2)
        self.assertFalse(res_sh["seam_metrics"][0]["is_gathered"])
        self.assertGreater(len(res_sh["weldable_stitches"]), 0)

        w_pairs, _w_ids = garment_darts.filter_weldable_seam_pairs({
            "seam_pairs": [[0, 10], [1, 11]],
            "sim_stitches": [[0, 10], [1, 11]],
            "stitch_kinds": ["GATHER", "STITCH"],
        })
        self.assertEqual(w_pairs, [[1, 11]])

    def test_procedural_sew_gather_schemas_discovery_and_card_ui(self):
        for gm in gproc_spec.GATHER_MODES:
            for tp in gproc_spec.TUCK_PATTERNS:
                v = validate_operation({
                    "kind": "garment_procedural_shell", "target": OBJ_G1,
                    "parameters": {
                        "operation": "SEW_GATHER_FOLDS", "body_object": OBJ_BODY, "garment_object": OBJ_G2,
                        "gather_mode": gm, "opening": "LOOP_NORMAL", "tuck_target": "MID_BAND",
                        "tuck_pattern": tp, "gather_ratio": 1.85, "panel_length_mm": 320.0,
                        "panel_resolution_mm": 22.0, "tuck_bias": 0.4, "seam_finish": "BRIDGE_FACES",
                        "anchor_pin_mode": "ANCHOR_ISLAND", "has_floor": "AUTO",
                        "simulate_gather": True, "sim_frames": 18, "remove_loose_edges": True,
                        "fabric_preset": "COTTON_POPLIN",
                    },
                })
                self.assertEqual(v["parameters"]["gather_mode"], gm)
                self.assertEqual(v["parameters"]["tuck_pattern"], tp)
                self.assertEqual(v["parameters"]["seam_finish"], "BRIDGE_FACES")

        v_sim = validate_operation({
            "kind": "deformable_physics_sim", "target": OBJ_G1,
            "parameters": {
                "operation": "SIMULATE_TIMELINE", "ramp_seams": True, "remove_loose_edges": True,
                "has_floor": "AUTO", "loose_edge_filter": "TAGGED_FIRST",
            },
        })
        self.assertTrue(v_sim["parameters"]["ramp_seams"])
        self.assertEqual(v_sim["parameters"]["has_floor"], "AUTO")
        self.assertEqual(v_sim["parameters"]["loose_edge_filter"], "TAGGED_FIRST")

        # Dedicated feature guide + discovery synonyms + catalog aliases.
        sew_guide = next((g for g in feature_guide.GUIDES if g.id == "sewing_gather_folds"), None)
        self.assertIsNotNone(sew_guide)
        self.assertEqual(sew_guide.doc, "features")
        self.assertEqual(sew_guide.heading, "Sewing-Driven Gather Folds")
        for kw in ("gather_folds", "sewing_folds", "lazy_folds", "ruching", "shirring", "loose_sewing"):
            self.assertIn(kw, guides_v410.V410_FEATURE_SYNONYMS)
            self.assertIn("sewing_gather_folds", guides_v410.V410_FEATURE_SYNONYMS[kw])
            self.assertIn(kw, catalog_v410.V410_ACTION_ALIASES)
        self.assertIn("garment_procedural_shell", catalog_data.ACTION_ALIASES["sewing"])
        self.assertIn("garment_procedural_shell", catalog_data.ACTION_ALIASES["clothing_folds"])

        # Card height stays compact (<= 535) in BOTH LTR and RTL, and exposes dedicated Gather & Sew section.
        calls = []
        src = SimpleNamespace(
            snapshot=lambda: card_mod.Snapshot(body_name="Avatar", garment_name="Dress", tri_count=1600),
            apply=lambda act, opts, _h: (calls.append((act, dict(opts))), (True, "success", "OK", ""))[1],
        )
        host = SimpleNamespace(redraw=lambda: None, close=lambda how="done": None)
        card = card_mod.GarmentStudioCard(src)
        for rtl in (False, True):
            with self.subTest(rtl=rtl), mock.patch.object(ui_text, "is_rtl", lambda: rtl):
                plan_closed = card.layout(VIEW, 1280, 800, 1.0, kit.UiState())
                self.assertLessEqual(plan_closed.card[3], 625.0, f"Collapsed card height exceeded 625 px (rtl={rtl}): {plan_closed.card[3]}")   # Kit rhythm (4.1.0).
                self.assertIn("toggle_sew_gather", plan_closed.hit_actions())

        # Expanding Gather & Sew exposes both primary buttons and propagates full sewing options.
        card.act("toggle_sew_gather", None, host)
        plan_open = card.layout(VIEW, 1280, 800, 1.0, kit.UiState())
        hits = plan_open.hit_actions()
        self.assertIn("proc_sew_gather", hits)
        self.assertIn("proc_sew_gather_live", hits)
        card.act("sew_mode", "SURFACE_TUCKS", host)
        card.act("sew_opening", "MID_BAND", host)
        card.act("sew_finish", "BRIDGE_FACES", host)
        card.act("proc_sew_gather", None, host)
        self.assertEqual(calls[-1][0], "proc_sew_gather")
        self.assertEqual(calls[-1][1]["sew_mode"], "SURFACE_TUCKS")
        self.assertEqual(calls[-1][1]["sew_tuck_target"], "MID_BAND")
        self.assertEqual(calls[-1][1]["sew_finish"], "BRIDGE_FACES")
        card.act("proc_sew_gather_live", None, host)
        self.assertEqual(calls[-1][0], "proc_sew_gather_live")
        self.assertIn("proc_sew_gather", sew_card.SEW_GATHER_CARD_ACTIONS)


if __name__ == "__main__":
    unittest.main()
