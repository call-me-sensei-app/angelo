# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests covering all Angelo v3.0.0 improvements from Matsuri production feedback.

Tests Priorities 1-6 (Review Provenance, Garment Pattern/Seam/KES/Surface Verification,
Pose Connector Clock/Contacts/Continuity, Build Dependency Graph & Exact-Prefix Checkpoints,
Facial Motion/Bilinear Sweep, Morph Channel Units/CEL/Decoded Budgets/Runtime Evidence)
plus Reuse Audits (Rig Bind Fingerprint, Exact Shape-Key Diff, Character Recipe) and
Deep Hair Spec Audits.
"""

import suite_isolation  # noqa: F401

import math
import struct
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import (  # noqa: E402
    action_catalog,
    agent_catalog_ux,
    blockout_video_card,
    blockout_video_spec,
    build_dependency_graph as bdg,
    char_conform_motion_audit as face_audit,
    cloth_fabric_kes as kes,
    cloth_motion_audit as cm_audit,
    cloth_pattern_checks as pat_chk,
    cloth_refit_pose_spec as pose_spec,
    device_budget,
    engine_export_card,
    engine_runtime_evidence as rte,
    garment_pattern_editor_audit as editor_audit,
    garment_pattern_graph as pat_graph,
    garment_pattern_templates as pat_tmpl,
    hair_sculpt_spec_deep_audit as hair_deep,
    hair_sculpt_spec_map as hair_map,
    job_resume,
    morph_channel_units as mcu,
    motion_checks,
    motion_combo_clock as clock,
    motion_combo_spec as combo_spec,
    motion_combo_timeline as timeline,
    motion_contact_clearance as contact,
    review_provenance as prov,
    rig_bind_audit as bind_audit,
    sim_checkpoint as ckpt,
    view_png,
    vrm_glb,
    vrm_validate,
    vrm_verify,
)


def _tiny_png_bytes():
    rgba = bytes([128, 128, 128, 255] * 64)
    return view_png.encode_png(rgba, 8, 8, bottom_up=False)


class Priority1ReviewProvenanceTests(unittest.TestCase):
    def test_png_itxt_roundtrip_and_sidecar_integrity(self):
        rec = prov.build_provenance_record(
            source_files={"body": "sha256:aaa"},
            inferred_views=["top"],
            bind={"armature": "Rig", "digest": "bind1"},
            meshes={"Body": "m1"},
            uvs={"Body": "uv1"},
            atlases={"atlas.png": "img_v1"},
            shaders={"Skin": "sh1"},
            lighting={"world": "w1", "exposure": 0.0},
            camera={"name": "Cam", "lens_mm": 50.0},
            outfit="kimono",
            performer="matsuri",
            frame=12,
        )
        png = prov.embed_png_provenance(_tiny_png_bytes(), rec)
        extracted = prov.extract_png_provenance(png)
        self.assertIsNotNone(extracted)
        self.assertEqual(extracted["input_digest"], rec["input_digest"])
        self.assertEqual(extracted["inputs"]["inferred_views"], ["top"])
        self.assertEqual(extracted["inputs"]["frame"], 12.0)

        with tempfile.TemporaryDirectory() as td:
            img_path = Path(td) / "review.png"
            img_path.write_bytes(png)
            prov.write_provenance_sidecar(img_path, rec)
            loaded = prov.read_provenance_sidecar(img_path)
            self.assertEqual(loaded["input_digest"], rec["input_digest"])

    def test_stale_atlas_geometry_and_light_drift_detected(self):
        base = prov.build_provenance_record(
            meshes={"Body": "mesh_v1"},
            atlases={"atlas.png": "px_v1"},
            lighting={"exposure": 0.0, "lights": ["Key"]},
            camera={"lens_mm": 50.0},
            frame=1,
        )
        # 1. Atlas changed, geometry unchanged -> flagged immediately.
        atlas_changed = prov.build_provenance_record(
            meshes={"Body": "mesh_v1"},
            atlases={"atlas.png": "px_v2"},
            lighting={"exposure": 0.0, "lights": ["Key"]},
            camera={"lens_mm": 50.0},
            frame=1,
        )
        v1 = prov.verify_provenance(base, atlas_changed)
        self.assertFalse(v1["ok"])
        self.assertIn("atlases", v1["stale_fields"])
        self.assertNotIn("meshes", v1["stale_fields"])

        # 2. Geometry changed under the same filename -> flagged immediately.
        geom_changed = prov.build_provenance_record(
            meshes={"Body": "mesh_v2"},
            atlases={"atlas.png": "px_v1"},
            lighting={"exposure": 0.0, "lights": ["Key"]},
            camera={"lens_mm": 50.0},
            frame=1,
        )
        v2 = prov.verify_provenance(base, geom_changed)
        self.assertFalse(v2["ok"])
        self.assertIn("meshes", v2["stale_fields"])

        # 3. Lighting / lens changed -> flagged.
        light_changed = prov.build_provenance_record(
            meshes={"Body": "mesh_v1"},
            atlases={"atlas.png": "px_v1"},
            lighting={"exposure": 0.5, "lights": ["Key"]},
            camera={"lens_mm": 85.0},
            frame=1,
        )
        v3 = prov.verify_provenance(base, light_changed)
        self.assertFalse(v3["ok"])
        self.assertIn("lighting", v3["stale_fields"])
        self.assertIn("camera", v3["stale_fields"])


class Priority2GarmentPatternAndClothTests(unittest.TestCase):
    def test_open_stitch_line_matsuri_shoulder_mismatch_ease_branch_gap_notches(self):
        # Exact Matsuri 20.086 mm shoulder seam length mismatch test (in mm).
        front_pts = [[0.0, 0.0], [45.0, 0.0], [90.0, 0.0]]
        back_pts = [[0.0, 0.0], [55.043, 0.0], [110.086, 0.0]]
        line_f = pat_chk.walk_stitch_line(front_pts, notches=(1,))
        line_b = pat_chk.walk_stitch_line(back_pts, notches=(1,))
        cmp = pat_chk.compare_stitch_lines(line_f, line_b, ratio=1.0)
        self.assertAlmostEqual(cmp["residual_mm"], 20.086, places=3)

        # Explicit ease ratio (1.2x gather) passes when ratio & interior notch match.
        ease_a = pat_chk.walk_stitch_line([[0.0, 0.0], [50.0, 0.0], [100.0, 0.0]], notches=(1,))
        ease_b = pat_chk.walk_stitch_line([[0.0, 0.0], [60.0, 0.0], [120.0, 0.0]], notches=(1,))
        cmp_ease = pat_chk.compare_stitch_lines(ease_a, ease_b, ratio=1.2)
        self.assertAlmostEqual(cmp_ease["residual_mm"], 0.0, places=5)
        self.assertAlmostEqual(cmp_ease["max_abs_drift_mm"], 0.0, places=5)

        # Unpaired notch counts are rejected cleanly.
        with self.assertRaises(ValueError):
            pat_chk.compare_stitch_lines(
                pat_chk.walk_stitch_line([[0.0, 0.0], [50.0, 0.0], [100.0, 0.0]], notches=(1,)),
                pat_chk.walk_stitch_line([[0.0, 0.0], [50.0, 0.0], [100.0, 0.0]], notches=()),
            )

        # T-junction branch and disconnected gap must be rejected by chain_open_stitch_line.
        pts4 = {0: (0.0, 0.0), 1: (1.0, 0.0), 2: (2.0, 0.0), 3: (1.0, 1.0)}
        with self.assertRaises(ValueError):
            pat_chk.chain_open_stitch_line(pts4, [(0, 1), (1, 2), (1, 3)])  # T-branch
        with self.assertRaises(ValueError):
            pat_chk.chain_open_stitch_line(pts4, [(0, 1), (2, 3)])  # gap

    def test_inverted_paper_cut_and_strict_template_validation(self):
        cw_square = [(0.0, 0.0), (0.0, 200.0), (200.0, 200.0), (200.0, 0.0)]  # CW -> negative signed area
        with self.assertRaises(ValueError):
            pat_graph.ensure_ccw_outline(cw_square, reject_inverted=True)
        with self.assertRaises(ValueError):
            pat_graph.tessellate_panel_2d({"name": "front", "outline_mm": cw_square}, reject_inverted=True)

        graph = {
            "panels": [
                {
                    "id": "front",
                    "outline_mm": cw_square,
                    "edges": {"e0": [0, 1]},
                },
            ],
            "seams": [],
        }
        v_strict = pat_tmpl.validate_pattern_graph_structure(graph, strict_winding=True)
        self.assertFalse(v_strict["valid"])
        self.assertTrue(any("inverted" in e.lower() or "clockwise" in e.lower() for e in v_strict["errors"]))

    def test_kes_provenance_and_paper_uv_metric_stretch(self):
        fab = kes.resolve_directional_fabric("SILK_CHIFFON")
        self.assertIn("citation", fab)
        self.assertTrue(fab["citation"])
        self.assertIn("units", fab)
        self.assertIn("grain_direction", fab)
        self.assertGreater(fab["measured_extension_warp_pct"], 0.0)

        # Metric paper UV gradient: 100mm x 100mm triangle stretched 15% along warp (+X).
        pat_mm = np.array([[[0.0, 0.0], [100.0, 0.0], [0.0, 100.0]]], dtype=np.float64)
        draped_mm = np.array([[[0.0, 0.0, 0.0], [115.0, 0.0, 0.0], [0.0, 100.0, 0.0]]], dtype=np.float64)
        axial, angle = pat_chk.measure_paper_uv_stretch(pat_mm, draped_mm)
        self.assertAlmostEqual(float(axial[0, 0]), 0.15, places=4)  # warp +15% strain
        self.assertAlmostEqual(float(axial[0, 1]), 0.0, places=4)   # weft 0%
        self.assertAlmostEqual(float(angle[0]), 0.0, places=4)      # no shear
        summ = pat_chk.summarize_paper_uv_stretch(axial, angle)
        self.assertAlmostEqual(summ["axes"][0]["high"]["pct"], 15.0, places=3)
        kes_cmp = pat_chk.check_stretch_against_kes(axial, fab)
        self.assertFalse(kes_cmp["ok"])
        self.assertGreater(kes_cmp["extrapolated_faces"], 0)  # 15% far exceeds silk's measured KES extension!

    def test_free_edge_back_neckline_vs_front_seam_and_loose_sleeve_control(self):
        def body_query(pts):
            pts = np.asarray(pts, dtype=np.float64)
            near = pts.copy()
            near[:, 1] = 0.0
            nrm = np.tile(np.array([0.0, 1.0, 0.0]), (len(pts), 1))
            sd = pts[:, 1]
            return near, nrm, sd

        verts = np.array([
            [0.0, 0.002, 1.4], [0.1, 0.002, 1.4],   # front neckline seam (2 mm gap -> pass)
            [0.0, 0.032, 1.4], [0.1, 0.035, 1.4],   # back neckline free edge (35 mm lift -> FAIL!)
            [-0.4, 0.04, 1.1], [-0.4, 0.14, 1.1],   # loose sleeve cuff (100 mm opening -> PASS negative control)
        ])
        groups = [
            {"region": "neckline_front", "kind": "seam", "side": "front",
             "opposite_region": "neckline_back", "vertex_indices": [0, 1], "max_gap_mm": 10.0},
            {"region": "neckline_back", "kind": "free_edge", "side": "back",
             "opposite_region": "neckline_front", "vertex_indices": [2, 3], "max_gap_mm": 12.0},
            {"region": "left_sleeve_cuff", "kind": "free_edge", "side": "L",
             "vertex_indices": [4, 5]},
        ]
        res = pat_chk.evaluate_fit_boundaries(
            verts, groups, body_query, pose="arms_raised", ply_stack=["under_layer", "outer_kimono"],
            open_rim_controls={"left_sleeve_cuff": {"min_opening_mm": 60.0}},
        )
        self.assertFalse(res["ok"])
        self.assertEqual(res["failing_regions"], ["neckline_back"])
        by_r = {r["region"]: r for r in res["regions"]}
        self.assertTrue(by_r["neckline_front"]["ok"])
        self.assertTrue(by_r["left_sleeve_cuff"]["ok"])
        self.assertTrue(by_r["left_sleeve_cuff"]["negative_control"])
        self.assertAlmostEqual(by_r["neckline_back"]["opposite_side_mm"], 2.0, places=2)
        self.assertIn("PRE_SIM_SCREEN", pose_spec.POSE_PROFILES)

    def test_solver_clean_but_displayed_surface_self_crossing_and_wind_parity(self):
        v_clean = np.array([
            [0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0],
            [0.0, 0.0, 0.1], [1.0, 0.0, 0.1], [0.0, 1.0, 0.1],
        ])
        tris = np.array([[0, 1, 2], [3, 4, 5]], dtype=np.int32)
        v_cross = np.array([
            [0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0],
            [0.2, 0.2, -0.2], [0.2, 0.2, 0.2], [0.5, 0.2, 0.0],
        ])
        cmp = pat_chk.compare_solver_and_display_surfaces([(v_clean, tris)], [(v_cross, tris)])
        self.assertFalse(cmp["ok"])
        self.assertEqual(cmp["solver_crossings"], 0)
        self.assertGreater(cmp["display_crossings"], 0)
        self.assertTrue(cmp["display_only_regression"])
        self.assertEqual(cmp["failing_display_frames"], [0])

        parity = pat_chk.verify_wind_motion_parity(
            {"bearing_deg": 45.0, "elevation_deg": 0.0, "speed_mps": 3.0,
             "geometry_digest": "g1", "contact_state_digest": "c1"},
            {"bearing_deg": 45.0, "elevation_deg": 0.0, "speed_mps": 3.0,
             "geometry_digest": "g1", "contact_state_digest": "c2"},
        )
        self.assertFalse(parity["ok"])
        self.assertTrue(any("contact_state_digest" in m for m in parity["mismatches"]))


class Priority3PoseConnectorClockAndContactsTests(unittest.TestCase):
    def test_shared_boundary_packing_reorder_and_repeated_clip(self):
        # Matsuri acceptance test: 221 + 181 + 234 -> 634 samples (0..633).
        c1 = timeline.clip_slot("ActA", 0, 221, clip_id="s1", fps=30.0, start_pose={"Hips": (0, 0, 1)}, end_pose={"Hips": (0, 0, 1)})
        c2 = timeline.clip_slot("ActB", 0, 181, clip_id="s2", fps=30.0, start_pose={"Hips": (0, 0, 1)}, end_pose={"Hips": (0, 0, 1)})
        c3 = timeline.clip_slot("ActC", 0, 234, clip_id="s3", fps=30.0, start_pose={"Hips": (0, 0, 1)}, end_pose={"Hips": (0, 0, 1)})
        joined = clock.join_compatible_clips([c1, c2, c3], start_frame=0)
        self.assertEqual(joined["sample_count"], 634)
        self.assertEqual(joined["end_frame"], 633)
        self.assertAlmostEqual(joined["last_frame_time"], 633.0 / 30.0, places=5)

        # Reordering preserves shared-boundary count (634) with zero phantom 1-frame gaps.
        reordered = clock.join_compatible_clips([c2, c3, c1], start_frame=0)
        self.assertEqual(reordered["sample_count"], 634)
        self.assertEqual(timeline.find_timeline_gaps(joined["items"]), [])

        # Repeated clip: 61 + 5 + 61 -> 125 samples.
        rep_a = timeline.clip_slot("Idle", 0, 61, clip_id="r1", fps=30.0, start_pose={"H": (0.0,)}, end_pose={"H": (0.0,)})
        bridge = timeline.clip_slot("Bridge", 0, 5, clip_id="b1", fps=30.0, start_pose={"H": (0.0,)}, end_pose={"H": (0.0,)})
        rep_b = timeline.clip_slot("Idle", 0, 61, clip_id="r2", fps=30.0, start_pose={"H": (0.0,)}, end_pose={"H": (0.0,)})
        rep_join = clock.join_compatible_clips([rep_a, bridge, rep_b], start_frame=0)
        self.assertEqual(rep_join["sample_count"], 125)

        # Serialization round-trip preserves metadata.
        blob = clock.serialize_timeline({"items": joined["items"], "transitions": {}})
        restored = clock.deserialize_timeline(blob)
        self.assertIsNotNone(restored)
        self.assertEqual(len(restored["items"]), 3)
        self.assertEqual(restored["items"][0]["sample_count"], 221)

    def test_refusal_on_support_prop_fps_and_pose_mismatches(self):
        stand = timeline.clip_slot(
            "Stand", 0, 61, clip_id="s1", fps=30.0,
            support={"mode": "standing_planted"}, end_pose={"H": (0.0,)},
        )
        seated = timeline.clip_slot(
            "Seat", 60, 61, clip_id="s2", fps=30.0,
            support={"mode": "seated"}, start_pose={"H": (0.0,)},
        )
        v_sup = contact.validate_slot_joins([stand, seated])
        self.assertFalse(v_sup["ok"])
        self.assertTrue(any(e["code"] == "SUPPORT_MISMATCH" for e in v_sup["issues"]))

        sip = timeline.clip_slot(
            "Sip", 60, 61, clip_id="s3", fps=30.0,
            support={"mode": "standing_planted"},
            prop_occupancy={"hand_r": {"required": True, "occupied": False, "prop_id": None}},
            start_pose={"H": (0.0,)},
        )
        v_prop = contact.validate_slot_joins([stand, sip])
        self.assertFalse(v_prop["ok"])
        self.assertTrue(any(e["code"] == "MISSING_REQUIRED_PROP" for e in v_prop["issues"]))

        fps24 = timeline.clip_slot("FPS24", 60, 61, clip_id="s4", fps=24.0, start_pose={"H": (0.0,)})
        with self.assertRaises(ValueError):
            clock.join_compatible_clips([stand, fps24])

    def test_obi_clearance_bilateral_shoulder_and_velocity_carrythrough(self):
        c_verts = np.array([[0.0, -1.0, -1.0], [0.0, 1.0, -1.0], [0.0, 0.0, 2.0]], dtype=np.float64)
        c_tris = np.array([[0, 1, 2]], dtype=np.int32)
        frames = [
            np.array([[0.010, 0.0, 0.0], [0.015, 0.0, 0.0]]),
            np.array([[-0.003, 0.0, 0.0], [0.015, 0.0, 0.0]]),
        ]
        scr = contact.screen_body_garment_clearance(
            frames, c_verts, c_tris, clearance_mm=4.0, side_labels=["L", "R"], region_labels=["arm", "arm"],
        )
        self.assertFalse(scr["ok"])
        self.assertEqual(scr["failing_frames"], [1])
        self.assertEqual(scr["worst"]["side"], "L")
        self.assertTrue(scr["warning_segments"])

        # Bilateral shoulder solver corrects ONLY the left side, leaving right untouched (0 deg).
        corr = contact.solve_bilateral_shoulder_clearance(
            scr["side_min_signed_mm"]["L"], scr["side_min_signed_mm"]["R"], target_clearance_mm=4.0,
        )
        self.assertTrue(corr["L"]["needed"])
        self.assertGreater(corr["L"]["abduction_delta_deg"], 0.0)
        self.assertFalse(corr["R"]["needed"])
        self.assertEqual(corr["R"]["abduction_delta_deg"], 0.0)

        # Continuous join sim carries velocity across clip boundary vs audition cut reset.
        def step_fn(frame_idx, pos, vel, _body):
            dt = 0.1
            accel = np.array([[0.0, 0.0, -1.0]], dtype=np.float32) if frame_idx < 3 else np.zeros((1, 3), dtype=np.float32)
            v_new = vel + accel * dt
            return pos + v_new * dt, v_new, {}

        cont = contact.run_continuous_join_sim(
            step_fn, list(range(6)), init_pos=np.zeros((1, 3), dtype=np.float32),
            mode="CONTINUOUS_PERFORMANCE", join_frames=(3,),
        )
        cut = contact.run_continuous_join_sim(
            step_fn, list(range(6)), init_pos=np.zeros((1, 3), dtype=np.float32),
            mode="AUDITION_CUT", join_frames=(3,),
        )
        self.assertLess(float(cont["final_pos"][0, 2]), float(cut["final_pos"][0, 2]) - 0.05)

        # motion_checks.measure uses (frames - 1) / fps and unrounded rest drift.
        mc = motion_checks.measure(
            {"LeftFoot": np.array([[0.0, 0.0, 0.0], [0.0, 0.0, 0.0002], [0.0, 0.0, 0.0002]])},
            {"LeftFoot": np.array([True, True, True])},
            np.zeros((3, 3)),
            height=1.6, floor=0.0, fps=30.0,
            rest_feet={"LeftFoot": (0.0, 0.0, 0.0)},
        )
        self.assertEqual(mc["sample_count"], 3)
        self.assertAlmostEqual(mc["seconds"], round(2.0 / 30.0, 3), places=5)
        self.assertAlmostEqual(mc["endpoint_duration"], 2.0 / 30.0, places=5)
        self.assertAlmostEqual(mc["max_distance_from_rest_mm"]["LeftFoot"], 0.2, places=3)


class Priority4BuildDagAndCheckpointsTests(unittest.TestCase):
    def test_content_hashed_dag_isolation_and_first_changed_input(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "atlas.png").write_bytes(b"atlas-v1")
            (root / "pattern.json").write_text('{"seam_mm": 90}', encoding="utf-8")
            (root / "body.json").write_text('{"shoulder_x": 0.18}', encoding="utf-8")
            (root / "cloth_cache.bin").write_bytes(b"sim-v1")
            (root / "render.png").write_bytes(b"img-v1")

            recipe = bdg.build_character_stage_recipe({
                "atlas": {"files": ["atlas.png"]},
                "body": {"files": ["body.json"]},
                "pattern": {"files": ["pattern.json"], "needs": ["body"]},
                "cloth_solve": {"needs": ["body", "pattern"], "products": ["cloth_cache.bin"]},
                "review_render": {"needs": ["atlas", "cloth_solve"], "products": ["render.png"]},
            })
            snap0 = bdg.snapshot_build_graph(root, recipe)

            # 1. Color-only edit -> atlas & review_render affected, cloth_solve UNCHANGED & reusable!
            (root / "atlas.png").write_bytes(b"atlas-v2")
            snap1 = bdg.snapshot_build_graph(root, recipe)
            d1 = bdg.diff_build_graphs(snap0, snap1)
            self.assertIn("atlas", d1["affected"])
            self.assertIn("review_render", d1["affected"])
            self.assertIn("cloth_solve", d1["unchanged"])
            self.assertIn("atlas.png", d1["details"]["review_render"]["first_changed_input"])

            # 2. Seam edit (same byte length!) -> pattern, cloth_solve, review_render affected; body & atlas unchanged!
            (root / "pattern.json").write_text('{"seam_mm": 95}', encoding="utf-8")
            snap2 = bdg.snapshot_build_graph(root, recipe)
            d2 = bdg.diff_build_graphs(snap1, snap2)
            self.assertIn("pattern", d2["affected"])
            self.assertIn("cloth_solve", d2["affected"])
            self.assertIn("atlas", d2["unchanged"])
            self.assertIn("body", d2["unchanged"])
            self.assertIn("pattern.json", d2["details"]["cloth_solve"]["first_changed_input"])

            # 3. Cycle and direct-output-as-file errors are rejected.
            bad_cycle = {"format": 1, "nodes": {"a": {"needs": ["b"]}, "b": {"needs": ["a"]}}}
            with self.assertRaises(ValueError):
                bdg.snapshot_build_graph(root, bad_cycle)
            bad_direct = {
                "format": 1,
                "nodes": {
                    "prod": {"files": ["body.json"], "products": ["cloth_cache.bin"]},
                    "cons": {"files": ["cloth_cache.bin"]},
                },
            }
            with self.assertRaises(ValueError):
                bdg.snapshot_build_graph(root, bad_direct)

    def test_frame_cache_and_exact_prefix_sim_checkpoint(self):
        with tempfile.TemporaryDirectory() as td:
            fc = bdg.FrameCache(Path(td) / "cache", revision="v3.0.0")
            key = bdg.content_digest("frame_0", np.array([1.0, 2.0], dtype=np.float32))
            arr = np.array([[0.1, 0.2, 0.3]], dtype=np.float32)
            self.assertIsNone(fc.get(key, "cloth_pos", arr.shape, arr.dtype))
            fc.put(key, "cloth_pos", arr)
            got = fc.get(key, "cloth_pos", arr.shape, arr.dtype)
            np.testing.assert_array_equal(got, arr)
            self.assertEqual((fc.hits, fc.misses), (1, 1))

            prefix_a = ckpt.compute_prefix_hash([{"f": 0, "hip": 0.0}, {"f": 1, "hip": 0.1}], solver_revision="v3.0.0")
            prefix_b = ckpt.compute_prefix_hash([{"f": 0, "hip": 0.01}, {"f": 1, "hip": 0.1}], solver_revision="v3.0.0")
            cp_path = Path(td) / "frame_001.npz"
            ckpt.save_sim_checkpoint(
                cp_path, frame=1, prefix_hash=prefix_a,
                pos=np.array([[0.0, 0.0, 1.0], [0.1, 0.0, 1.0]]),
                vel=np.array([[0.0, 0.2, -0.5], [0.0, 0.2, -0.5]]),
                solver_revision="v3.0.0", settings_digest="cfg1",
            )
            loaded = ckpt.load_sim_checkpoint(cp_path)
            self.assertTrue(ckpt.verify_prefix_match(loaded, expected_prefix_hash=prefix_a, expected_frame=1)["ok"])
            mismatch = ckpt.verify_prefix_match(loaded, expected_prefix_hash=prefix_b, expected_frame=1)
            self.assertFalse(mismatch["ok"])
            self.assertEqual(mismatch["first_changed_input"], "prefix_hash")

            saved_job = {"blend": "/p/a.blend", "scene": "Scene", "plan": [], "format": "PNG", "input_digest": "d1"}
            self.assertIsNone(job_resume.resume_refusal(saved_job, blend="/p/a.blend", scene="Scene", input_digest="d1"))
            self.assertEqual(
                job_resume.resume_refusal(saved_job, blend="/p/a.blend", scene="Scene", input_digest="d2"),
                job_resume.RESUME_CHANGED,
            )


class Priority5FacialSweepAndHairDeepAuditTests(unittest.TestCase):
    def _build_synthetic_head(self, scale=1.0):
        xs = np.linspace(0.02, 0.06, 7) * scale
        l_up = np.column_stack([xs, np.full(7, -0.08 * scale), (0.04 + 0.008 * np.sin(np.linspace(0, math.pi, 7))) * scale])
        l_lo = np.column_stack([xs, np.full(7, -0.08 * scale), (0.04 - 0.005 * np.sin(np.linspace(0, math.pi, 7))) * scale])
        r_up = l_up.copy()
        r_up[:, 0] *= -1.0
        r_lo = l_lo.copy()
        r_lo[:, 0] *= -1.0
        jaw = np.array([[0.0, -0.07 * scale, -0.065 * scale], [0.02 * scale, -0.06 * scale, -0.065 * scale]])
        neck = np.array([[0.0, -0.05 * scale, -0.07 * scale], [0.02 * scale, -0.05 * scale, -0.07 * scale]])
        verts = np.vstack([l_up, l_lo, r_up, r_lo, jaw, neck])
        tris = np.array([[0, 1, 7], [1, 2, 8], [14, 15, 21]], dtype=np.int32)
        eye_arcs = {
            "L": {"upper": np.arange(0, 7), "lower": np.arange(7, 14)},
            "R": {"upper": np.arange(14, 21), "lower": np.arange(21, 28)},
        }
        frame = {
            "origin": np.zeros(3),
            "lat": np.array([1.0, 0.0, 0.0]),
            "fwd": np.array([0.0, -1.0, 0.0]),
            "up": np.array([0.0, 0.0, 1.0]),
            "scale": scale,
        }
        return verts, tris, eye_arcs, np.array([28, 29]), np.array([30, 31]), frame

    def test_facial_sweep_catches_high_blink_pinch_gap_eyeball_and_bilinear_fix(self):
        for scale in (1.0, 1.35):
            verts, tris, eye_arcs, jaw_i, neck_i, frame = self._build_synthetic_head(scale=scale)
            nv = len(verts)
            blink_l = np.zeros((nv, 3))
            blink_l[0:7, 2] = verts[7:14, 2] - verts[0:7, 2]
            squint_l = np.zeros((nv, 3))
            squint_l[0:14, 2] = 0.009 * scale
            jaw_open = np.zeros((nv, 3))
            jaw_open[28:30, 2] = -0.025 * scale
            blink_r = np.zeros((nv, 3))
            blink_r[14:21, 2] = verts[21:28, 2] - verts[14:21, 2]
            blink_r[15, 2] -= 0.006 * scale  # nasal corner pinch

            res_bad = face_audit.sweep_facial_motion(
                verts, tris,
                {"eyeBlinkLeft": blink_l, "cheekSquintLeft": squint_l, "eyeBlinkRight": blink_r, "jawOpen": jaw_open},
                eye_arcs=eye_arcs, jaw_indices=jaw_i, neck_indices=neck_i, head_frame=frame,
                eye_spheres={"L": (np.array([0.04 * scale, -0.068 * scale, 0.04 * scale]), 0.015 * scale)},
            )
            codes = {i["code"] for i in res_bad["issues"]}
            self.assertFalse(res_bad["ok"])
            self.assertIn("BLINK_TOO_HIGH", codes)
            self.assertIn("EYE_CORNER_PINCH", codes)
            self.assertIn("JAW_NECK_SEPARATION", codes)
            self.assertIn("EYEBALL_PENETRATION", codes)

            # Adding bilinear corrective `cheekSquintLeft*eyeBlinkLeft` fixes BLINK_TOO_HIGH!
            corr = np.zeros((nv, 3))
            corr[0:14, 2] = -0.008 * scale
            res_fixed = face_audit.sweep_facial_motion(
                verts, tris,
                {"eyeBlinkLeft": blink_l, "cheekSquintLeft": squint_l, "cheekSquintLeft*eyeBlinkLeft": corr},
                eye_arcs=eye_arcs, jaw_indices=jaw_i, neck_indices=neck_i, head_frame=frame,
            )
            fixed_codes = {i["code"] for i in res_fixed["issues"]}
            self.assertNotIn("BLINK_TOO_HIGH", fixed_codes)
            # Rest-relative H16 check: poses with zero jaw motion MUST NOT false-positive JAW_NECK_SEPARATION!
            self.assertNotIn("JAW_NECK_SEPARATION", fixed_codes)

    def test_hair_deep_audit_map_gates_multi_fragment_and_root_width(self):
        gates = hair_deep.evaluate_map_audit_gates({
            "id_matte_fragments": {
                "sliced_lock_count": 1,
                "sliced_locks": [{"lock": "bang_main"}],
            },
            "map_structure_fidelity": {
                "checked_views": ["front"],
                "total_slab_merges": 2,
                "slab_merges": [{"built_lock": "side_L"}],
                "mean_boundary_recall": 0.30,
                "worst_asymmetry_gap": 0.40,
            },
        })
        self.assertFalse(gates["passed"])
        self.assertEqual(len(gates["failures"]), 4)

        # >2 fragment slicer walk catches every crossing across 3 fragments (using realistic fragment sizes).
        rgba = np.zeros((32, 96, 4), dtype=np.uint8)
        rgba[6:26, 4:24, :3] = (255, 0, 0)    # bang_main frag 1 (400 px)
        rgba[6:26, 24:36, :3] = (0, 255, 0)   # strand_a slicer 1
        rgba[6:26, 36:56, :3] = (255, 0, 0)   # bang_main frag 2 (400 px)
        rgba[6:26, 56:68, :3] = (0, 0, 255)   # strand_b slicer 2
        rgba[6:26, 68:88, :3] = (255, 0, 0)   # bang_main frag 3 (400 px)
        rgba[:, :, 3] = 255
        frag = hair_map.audit_id_matte_fragments(
            {"front": rgba},
            {
                "bang_main": {"layer": "L2_Front", "rgb_255": (255, 0, 0), "srgb_255": (255, 0, 0)},
                "strand_a": {"layer": "L2_Front", "rgb_255": (0, 255, 0), "srgb_255": (0, 255, 0)},
                "strand_b": {"layer": "L2_Front", "rgb_255": (0, 0, 255), "srgb_255": (0, 0, 255)},
            },
            min_fragment_px=40,
            min_bridge_px=3,
        )
        self.assertEqual(frag["sliced_lock_count"], 1)
        self.assertEqual(frag["sliced_locks"][0]["fragments"], 3)
        self.assertEqual(set(frag["sliced_locks"][0]["all_slicers"]), {"strand_a", "strand_b"})

        # All-layer root width audit catches pinched root on back layer.
        narrow_lock = np.array([
            [0.0, 0.0, 0.2], [0.001, 0.0, 0.2],  # 1 mm root -> pinched!
            [0.0, 0.0, 0.0], [0.02, 0.0, 0.0],
        ])
        rw = hair_deep.audit_true_root_widths_all_layers(
            [{"name": "back_01", "layer": "back", "verts": narrow_lock}], min_root_width_mm=3.0,
        )
        self.assertEqual(rw["pinched_count"], 1)
        self.assertEqual(rw["pinched_locks"][0]["layer"], "back")


class Priority6MorphUnitsCelBudgetsAndRuntimeTests(unittest.TestCase):
    def test_dyadic_morph_units_bit_exact_reconstruction_and_safety(self):
        guide = [
            {"source": 0, "multiplier": 1.0, "name": "mode_0_pos"},
            {"source": 1, "multiplier": 1.0, "name": "mode_1_pos"},
            {"source": 1, "multiplier": -1.0, "name": "mode_1_neg"},
        ]
        # Compute dyadic scales from raw signed driver samples.
        raw_drivers = np.array([[0.5, 3.5], [0.0, -2.25]], dtype=np.float64)
        scales = mcu.compute_dyadic_scales(raw_drivers, guide)
        self.assertEqual(scales, [1, 4, 4])

        # Unify morph deltas + coefficient layers onto one lossless dyadic basis.
        deltas = np.array([[[0.01, 0.0, 0.0]], [[0.0, 0.02, 0.0]], [[0.0, 0.0, 0.03]]], dtype=np.float32)
        layer_a = np.array([[0.5, 3.5, 0.0], [0.25, 0.0, 2.25]], dtype=np.float32)
        layer_b = np.array([[0.0, 1.5, 0.25]], dtype=np.float32)
        out = mcu.unify_channel_layers(
            guide, deltas, {"layer_a": layer_a, "layer_b": layer_b}, wind_guides={"wind_0": list(guide)},
        )
        self.assertTrue(out["verified"])
        self.assertEqual(out["max_reconstruction_err"], 0.0)
        for arr in out["layers"].values():
            self.assertTrue(np.all(arr >= 0.0) and np.all(arr <= 1.0))

        # Reject non-finite values and unrepresented negative driver sign.
        with self.assertRaises(ValueError):
            mcu.compute_dyadic_scales(np.array([[float("nan"), 0.0]]), guide)
        with self.assertRaises(ValueError):
            mcu.compute_dyadic_scales(np.array([[-0.5, 0.0]]), guide)

        # audit_morph_channel_ranges catches out-of-range weights & unphysical deltas.
        aud = mcu.audit_morph_channel_ranges(
            {"cloth_0": [0.0, 1.4, -0.3]},
            morph_deltas={"cloth_0": np.array([[0.0, 0.0, 2.5]])},
        )
        self.assertFalse(aud["ok"])
        codes = {i["code"] for i in aud["issues"]}
        self.assertIn("MORPH_WEIGHT_EXCEEDS_RANGE", codes)
        self.assertIn("MORPH_WEIGHT_BELOW_MIN", codes)
        self.assertIn("UNPHYSICAL_MORPH_DELTA", codes)

    def test_cel_pass_frame_counter_calibration_and_runtime_evidence(self):
        rgb = np.full((32, 48, 3), 0.7, dtype=np.float32)
        nrm = np.full((32, 48, 3), 0.5, dtype=np.float32)
        nrm[:, :, 2] = 0.9
        cel = rte.synthesize_cel_pass(rgb, nrm)
        self.assertEqual(cel.shape, rgb.shape)
        stamped = rte.stamp_frame_counter_rgb(cel, 42, total_frames=120, digest_tag="ab12cd")
        self.assertFalse(np.array_equal(cel, stamped))
        self.assertIn("CEL", blockout_video_spec.BLOCKOUT_PASSES)
        self.assertIn("COLOR_CLAY_CEL", blockout_video_spec.BLOCKOUT_PRESETS)

        src = {"bones": {"Head": [0, 0, 1.6]}, "controls": ["blink", "smile"], "control_values": {"blink": 1.0}}
        bad = {"bones": {"Head": [0, 0, 1.62]}, "controls": ["smile", "blink"], "control_values": {"blink": 0.5}}
        cal = rte.verify_calibration_pose_and_controls(src, bad, pos_tol_mm=1.0)
        self.assertFalse(cal["ok"])
        self.assertFalse(cal["control_order_match"])

        # Runtime evidence separates compile vs device measurements and rejects 0 rendered frames.
        ev_zero = rte.build_runtime_evidence(
            artifact_name="matsuri.glb", artifact_sha256="a" * 64, platform="WebGL",
            compile_status={"ok": True}, rendered_frames=0, frame_counter_verified=False, peak_rss_mib=120.0,
        )
        self.assertFalse(ev_zero["device_measurements"]["measured"])
        ver_zero = rte.verify_runtime_evidence(ev_zero, expected_artifact_sha256="a" * 64)
        self.assertFalse(ver_zero["ok"])
        self.assertTrue(any("rendered frames" in msg.lower() for msg in ver_zero["issues"]))

        ev_ok = rte.build_runtime_evidence(
            artifact_name="matsuri.glb", artifact_sha256="a" * 64, platform="WebGL",
            compile_status={"ok": True}, rendered_frames=120, frame_counter_verified=True, peak_rss_mib=120.0,
        )
        self.assertTrue(ev_ok["device_measurements"]["measured"])
        self.assertTrue(rte.verify_runtime_evidence(ev_ok, expected_artifact_sha256="a" * 64)["ok"])

        # Decoded animation memory measured from real GLB bytes via device_budget.measure_bytes.
        n_kf = 634
        anim_bin = bytearray()
        anim_bin.extend(struct.pack(f"<{n_kf}f", *[i / 30.0 for i in range(n_kf)]))
        anim_bin.extend(struct.pack(f"<{n_kf * 4}f", *([0.0, 0.0, 0.0, 1.0] * n_kf)))
        anim_doc = {
            "asset": {"version": "2.0"},
            "scenes": [{"nodes": [0]}],
            "nodes": [{"name": "Hips"}],
            "buffers": [{"byteLength": len(anim_bin)}],
            "bufferViews": [
                {"buffer": 0, "byteOffset": 0, "byteLength": n_kf * 4},
                {"buffer": 0, "byteOffset": n_kf * 4, "byteLength": n_kf * 16},
            ],
            "accessors": [
                {"bufferView": 0, "count": n_kf, "type": "SCALAR", "componentType": 5126},
                {"bufferView": 1, "count": n_kf, "type": "VEC4", "componentType": 5126},
            ],
            "animations": [{
                "name": "Perform",
                "samplers": [{"input": 0, "output": 1}],
                "channels": [{"sampler": 0, "target": {"node": 0, "path": "rotation"}}],
            }],
        }
        measured = device_budget.measure_bytes(vrm_glb.build_glb(anim_doc, anim_bin))
        anim_bytes = measured["animation_memory"]
        self.assertEqual(anim_bytes["clips"], 1)
        self.assertEqual(anim_bytes["keyframes"], 634)
        self.assertEqual(anim_bytes["decoded_bytes"], 634 * (1 + 4) * 4)

    def test_vrm_verify_flags_unphysical_morph_deltas(self):
        bin_data = bytearray()
        doc = {
            "asset": {"version": "2.0"},
            "scenes": [{"nodes": [0]}],
            "nodes": [{"name": "Mesh", "mesh": 0}],
            "meshes": [{"name": "M", "primitives": [{"attributes": {"POSITION": 0}, "targets": [{"POSITION": 1}]}]}],
            "accessors": [
                {"bufferView": 0, "componentType": 5126, "count": 1, "type": "VEC3", "min": [0, 0, 0], "max": [0, 0, 0]},
                {"bufferView": 1, "componentType": 5126, "count": 1, "type": "VEC3", "min": [0, 0, 0], "max": [5.0, 0, 0]},
            ],
            "bufferViews": [
                {"buffer": 0, "byteOffset": 0, "byteLength": 12},
                {"buffer": 0, "byteOffset": 12, "byteLength": 12},
            ],
            "buffers": [{"byteLength": 24}],
        }
        bin_data.extend(struct.pack("<6f", 0, 0, 0, 5.0, 0, 0))
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "bad_morph.vrm"
            p.write_bytes(vrm_glb.build_glb(doc, bin_data))
            rep = vrm_verify.verify_vrm_file(str(p))
            codes = {i["code"] for i in rep["issues"]}
            self.assertIn("vrm_morph_unphysical_delta", codes)


class ReuseRigBindShapeKeyAndRecipeTests(unittest.TestCase):
    def test_rig_bind_fingerprint_shape_key_diff_and_recipe_validation(self):
        ident = [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]
        b1 = bind_audit.fingerprint_armature_data(
            "RigA",
            [
                {"name": "Hips", "parent": None, "head_local": [0, 0, 1], "tail_local": [0, 0, 1.1], "matrix_local": ident, "use_deform": True},
                {"name": "Spine", "parent": "Hips", "head_local": [0, 0, 1.1], "tail_local": [0, 0, 1.3], "matrix_local": ident, "use_deform": True},
            ],
            unit_scale=1.0, matrix_world=ident,
        )
        b2 = bind_audit.fingerprint_armature_data(
            "RigB",
            [
                {"name": "Hips", "parent": None, "head_local": [0, 0, 1], "tail_local": [0, 0, 1.1], "matrix_local": ident, "use_deform": True},
                {"name": "Spine", "parent": "Hips", "head_local": [0, 0, 1.1], "tail_local": [0, 0, 1.35], "matrix_local": ident, "use_deform": True},
            ],
            unit_scale=1.0, matrix_world=ident,
        )
        self.assertTrue(bind_audit.compare_armature_binds(b1, b1)["match"])
        diff_b = bind_audit.compare_armature_binds(b1, b2)
        self.assertFalse(diff_b["match"])
        self.assertIn("Spine", diff_b["changed_rest_bones"])

        # Exact shape-key library diff catches single-coord edit, reorder, and mask/mute change.
        lib_a = {
            "rest": "r1", "vertices": 100, "topology": "t1", "unit": 1.0,
            "keys": [
                ("eyeBlinkLeft", "d1", False, ""),
                ("mouthSmileLeft", "d2", False, ""),
            ],
        }
        lib_b = {
            "rest": "r1", "vertices": 100, "topology": "t1", "unit": 1.0,
            "keys": [
                ("mouthSmileLeft", "d2", False, ""),
                ("eyeBlinkLeft", "d1_edited", True, "HeadMask"),
            ],
        }
        sk_diff = bind_audit.compare_shape_key_libraries(lib_a, lib_b)
        self.assertFalse(sk_diff["match"])
        self.assertTrue(sk_diff["reordered"])
        self.assertIn("eyeBlinkLeft", sk_diff["channels"])

        # Character recipe validation flags incompatible form/wearer/rig/socket.
        catalog = {
            "bodies": {
                "matsuri_body": {"form": "human_adult_f", "rig_bind_hash": b1["bind"], "measurements": {"shoulder_cm": 36.0}},
            },
            "items": {
                "kimono_v1": {"kind": "GARMENT", "forms": ["human_adult_f"], "approved_bodies": ["matsuri_body"], "rig_bind_hash": b1["bind"]},
                "hairpin_a": {"kind": "ACCESSORY", "forms": ["human_adult_f"], "socket": "head_crown"},
                "hairpin_b": {"kind": "ACCESSORY", "forms": ["human_adult_f"], "socket": "head_crown"},
                "other_form_hat": {"kind": "ACCESSORY", "forms": ["chibi"], "socket": "hat"},
            },
        }
        ok_rec = bind_audit.validate_character_recipe(
            {"form": "human_adult_f", "body_id": "matsuri_body", "rig_bind_hash": b1["bind"],
             "item_ids": ["kimono_v1"], "accessory_ids": ["hairpin_a"]},
            catalog,
        )
        self.assertTrue(ok_rec["ok"])
        bad_rec = bind_audit.validate_character_recipe(
            {"form": "human_adult_f", "body_id": "matsuri_body",
             "item_ids": ["kimono_v1"], "accessory_ids": ["hairpin_a", "hairpin_b", "other_form_hat"]},
            catalog,
        )
        self.assertFalse(bad_rec["ok"])
        self.assertTrue(any("socket" in e.lower() for e in bad_rec["errors"]))
        self.assertTrue(any("incompatible with form" in e.lower() for e in bad_rec["errors"]))


class AuditFixRegressionTests(unittest.TestCase):
    """Regression pins for every correctness, completeness, optimization, and UX audit fix."""

    def test_view_png_itxt_validation_crc_truncated_and_zlib_bomb(self):
        import zlib

        png = prov.embed_png_provenance(_tiny_png_bytes(), {"hello": "matsuri"})
        # Valid round-trip via zero-copy memoryview path.
        chunks = view_png.read_png_text_chunks(png)
        self.assertIn("hello", chunks[prov.PROVENANCE_PNG_KEY])

        # Corrupt a byte inside the iTXt chunk payload -> CRC32 mismatch rejected.
        idx = png.index(b"iTXt")
        bad_crc = bytearray(png)
        bad_crc[idx + 12] ^= 0xFF
        with self.assertRaises(ValueError):
            view_png.read_png_text_chunks(bytes(bad_crc))

        # Truncated chunk length -> rejected.
        with self.assertRaises(ValueError):
            view_png.read_png_text_chunks(png[: idx + 6])

        # Oversized zlib-bomb compressed iTXt (> 4 MiB decompressed) -> rejected cleanly.
        huge = b"A" * (5 * 1024 * 1024)
        zpayload = prov.PROVENANCE_PNG_KEY.encode("ascii") + b"\x00\x01\x00\x00\x00" + zlib.compress(huge)
        bomb_chunk = (
            struct.pack(">I", len(zpayload))
            + b"iTXt"
            + zpayload
            + struct.pack(">I", zlib.crc32(b"iTXt" + zpayload) & 0xFFFFFFFF)
        )
        raw_base = _tiny_png_bytes()
        iend_pos = raw_base.index(b"IEND") - 4
        bomb_png = raw_base[:iend_pos] + bomb_chunk + raw_base[iend_pos:]
        with self.assertRaises(ValueError):
            view_png.read_png_text_chunks(bomb_png)

    def test_cloth_small_edge_crossing_sap_and_cramer_mask_index_and_motion_audit(self):
        # 1 mm scale triangles crossing cleanly -> caught by scale-invariant Möller-Trumbore (both C++ & SAP!).
        v_mm = np.array([
            [0.0, 0.0, 0.0], [0.001, 0.0, 0.0], [0.0, 0.001, 0.0],
            [0.0002, 0.0002, -0.0004], [0.0002, 0.0002, 0.0004], [0.0006, 0.0002, 0.0],
        ], dtype=np.float64)
        tris = np.array([[0, 1, 2], [3, 4, 5]], dtype=np.int32)
        c_res = pat_chk.count_mesh_self_crossings(v_mm, tris)
        self.assertGreater(c_res["crossing_count"], 0)

        # tri_mask on check_stretch_against_kes must map worst_triangle back to the ORIGINAL unmasked triangle index!
        axial = np.array([[0.50, 0.0], [0.01, 0.0], [0.18, 0.02]], dtype=np.float64)
        fab = kes.resolve_directional_fabric("SILK_CHIFFON")
        kes_m = pat_chk.check_stretch_against_kes(axial, fab, tri_mask=np.array([False, True, True]))
        self.assertEqual(kes_m["worst_triangle"], 2)

        # sensei_check v0.4.0 / v0.5.0 motion audits:
        ax_frames = [
            np.array([[0.01, 0.01], [0.02, 0.01]]),
            np.array([[0.08, 0.02], [0.02, 0.01]]),
            np.array([[0.09, 0.01], [0.07, 0.01]]),
            np.array([[0.01, 0.01], [0.01, 0.01]]),
        ]
        ext = cm_audit.summarize_extension_frames(ax_frames, [10.0, 15.0], threshold=0.05, frame_numbers=[1, 2, 3, 4])
        self.assertFalse(ext["ok"])
        self.assertEqual(len(ext["excursion_runs"]), 1)
        self.assertEqual((ext["excursion_runs"][0]["start_frame"], ext["excursion_runs"][0]["end_frame"]), (2, 3))
        self.assertAlmostEqual(ext["max_simultaneous_area_cm2"], 25.0, places=3)
        self.assertEqual(ext["persistent_triangle"], {"triangle": 0, "frames": 2})

        # Stitched path bend: 90 deg sharp fold at frame 1.
        p_frames = [
            np.array([[0.0, 0.0, 0.0], [0.1, 0.0, 0.0], [0.2, 0.0, 0.0]]),
            np.array([[0.0, 0.0, 0.0], [0.1, 0.0, 0.0], [0.1, 0.1, 0.0]]),
        ]
        bend = cm_audit.audit_stitched_path_bend(p_frames, [0, 1, 2])
        self.assertAlmostEqual(bend["max_bend_deg"], 90.0, places=2)
        self.assertEqual(bend["worst_frame"], 1)

        # Free opening cuff audit & hem return audit.
        cuff = [np.array([[0.0, 0.0, 0.0], [0.1, 0.0, 0.0], [0.1, 0.1, 0.0], [0.0, 0.1, 0.0]])]
        open_rep = cm_audit.audit_free_opening(cuff, [0, 1, 2, 3], min_opening_mm=100.0)
        self.assertTrue(open_rep["ok"])
        self.assertAlmostEqual(open_rep["perimeter_mm_min"], 400.0, places=2)
        hem = cm_audit.measure_before_after_hem_return(
            np.array([[0.0, 0.0, 0.2], [0.1, 0.0, 0.2]]),
            np.array([[0.0, 0.0, 0.23], [0.1, 0.0, 0.2]]),
            [0, 1],
            max_drift_mm=15.0,
        )
        self.assertFalse(hem["ok"])
        self.assertAlmostEqual(hem["max_drift_mm"], 30.0, places=2)

    def test_pattern_templates_single_edge_reversed_notches_and_5mm_mismatch(self):
        # Single-edge [0, 0] + Matsuri 20.086 mm shoulder seam mismatch warning + reversed notch flipping + editor audit cache!
        graph = {
            "panels": [
                {
                    "id": "front",
                    "outline_mm": [(0.0, 0.0), (45.0, 0.0), (90.0, 0.0), (90.0, 200.0), (0.0, 200.0)],
                },
                {
                    "id": "back",
                    "outline_mm": [(0.0, 0.0), (55.043, 0.0), (110.086, 0.0), (110.086, 200.0), (0.0, 200.0)],
                },
            ],
            "seams": [
                {
                    "id": "s_sh",
                    "panel_a": "front", "edge_a": [0, 2],
                    "panel_b": "back", "edge_b": [0, 2],
                    "reversed": True,
                    "notches_a": [1], "notches_b": [1],
                },
                {
                    "id": "s_side",
                    "panel_a": "front", "edge_a": [2, 2],
                    "panel_b": "back", "edge_b": [2, 2],
                },
            ],
        }
        val = pat_tmpl.validate_pattern_graph_structure(graph)
        self.assertTrue(val["valid"], val["errors"])
        self.assertTrue(any(iss["code"] == "SEAM_LENGTH_MISMATCH" and iss.get("fix") for iss in val["issues"]))
        summ = pat_tmpl.inspect_pattern_graph_summary(graph)
        self.assertIn("valid", summ)
        self.assertIn("seam_audits", summ)
        sh_audit = next(a for a in summ["seam_audits"] if a["seam_id"] == "s_sh")
        self.assertAlmostEqual(sh_audit["residual_mm"], 20.086, places=2)
        self.assertAlmostEqual(sh_audit["max_abs_drift_mm"], 20.086, places=2)

        class _DummySt:
            def __init__(self, g):
                self.graph = g
        aud = editor_audit.cached_canvas_audit(_DummySt(graph))
        self.assertIn("s_sh", aud["mismatched_seams"])
        self.assertGreater(aud["warning_count"], 0)
        self.assertTrue(editor_audit.is_error_notice("Seam length mismatch > 5 mm"))

    def test_pose_connector_clock_timeline_revision_and_streaming_clearance(self):
        # Infinite/bool FPS rejected; (None, 24, 30) FPS mismatch caught!
        for bad_fps in (float("inf"), float("nan"), True, -30.0):
            with self.assertRaises(ValueError):
                clock.normalize_fps(bad_fps)
        c0 = timeline.clip_slot("A", 0, 10, clip_id="c0", fps=None)
        c1 = timeline.clip_slot("B", 10, 10, clip_id="c1", fps=24.0)
        c2 = timeline.clip_slot("C", 20, 10, clip_id="c2", fps=30.0)
        with self.assertRaises(ValueError):
            clock.join_compatible_clips([c0, c1, c2])

        # Reordering preserves sample_count on shared_terminal clips.
        s1 = timeline.clip_slot("A", 0, 21, clip_id="s1", fps=30.0, start_pose={"H": (0.0,)}, end_pose={"H": (0.0,)})
        s2 = timeline.clip_slot("B", 0, 15, clip_id="s2", fps=30.0, start_pose={"H": (0.0,)}, end_pose={"H": (0.0,)})
        joined = clock.join_compatible_clips([s1, s2], start_frame=0)
        reord = timeline.reorder_timeline_item(joined["items"], 0, 1)
        self.assertEqual(sorted(it["sample_count"] for it in reord), [15, 21])

        # shared_terminal=True boundary pose mismatch checked when start == prev["end"] + 1!
        p1 = timeline.clip_slot("P1", 0, 10, clip_id="p1", fps=30.0, end_pose={"H": (0.0, 0.0, 0.0)})
        p1["shared_terminal"] = True
        p2 = timeline.clip_slot("P2", 10, 10, clip_id="p2", fps=30.0, start_pose={"H": (0.5, 0.0, 0.0)})
        v_join = contact.validate_slot_joins([p1, p2], pose_tol=0.01)
        self.assertFalse(v_join["ok"])
        self.assertGreater(v_join["issue_count"], 0)
        self.assertTrue(any(i["code"] == "SHARED_BOUNDARY_POSE_MISMATCH" and i.get("fix") for i in v_join["issues"]))

        # revise_single_gap shifts downstream transitions accurately when slack absorbs part of push.
        it0 = timeline.clip_slot("K0", 0, 5, clip_id="k0")
        it1 = timeline.clip_slot("K1", 10, 5, clip_id="k1")
        it2 = timeline.clip_slot("K2", 30, 5, clip_id="k2")
        gen = combo_spec.generate_all_missing_gaps({"items": [it0, it1, it2], "transitions": {}})
        rev = combo_spec.revise_single_gap(gen["timeline"], 0, delta_frames=4)
        # Gap 1 had 15 frames of slack; K1 shifted by +4 while K2 stayed at 30 -> gap 1 re-synthesized to [18..30]!
        t1 = rev["timeline"]["transitions"][1]
        self.assertEqual((t1["start_frame"], t1["end_frame"]), (18, 30))

        # Streaming generator body_frames + animated collider_frames + keep_history=False.
        c_tris = np.array([[0, 1, 2]], dtype=np.int32)
        def _body_gen():
            yield np.array([[0.010, 0.0, 0.0]])
            yield np.array([[-0.002, 0.0, 0.0]])
        def _col_gen():
            base = np.array([[0.0, -1.0, -1.0], [0.0, 1.0, -1.0], [0.0, 0.0, 2.0]], dtype=np.float64)
            yield (base, c_tris)
            yield (base, c_tris)
        scr = contact.screen_body_garment_clearance(_body_gen(), None, c_tris, collider_frames=_col_gen(), clearance_mm=4.0)
        self.assertFalse(scr["ok"])
        self.assertGreater(scr["issue_count"], 0)
        self.assertTrue(scr.get("fix"))

        seen_f = []
        res_stream = contact.run_continuous_join_sim(
            lambda fi, pos, vel, _b: (pos + 0.1, vel, {}),
            [0, 1, 2],
            init_pos=np.zeros((1, 3), dtype=np.float32),
            keep_history=False,
            on_frame=lambda fi, p, v, _m: seen_f.append(fi),
        )
        self.assertEqual(seen_f, [0, 1, 2])
        self.assertEqual(res_stream["history"], [])

    def test_checkpoint_dotted_paths_frame_cache_and_resume_symmetry(self):
        with tempfile.TemporaryDirectory() as td:
            # Dotted filename must NOT strip '.0001'!
            cp = Path(td) / "matsuri.0001.npz"
            sh = ckpt.StreamingPrefixHasher(solver_revision="v3.0.0")
            sh.update({"f": 0, "hip": 0.0})
            sh.update({"f": 1, "hip": 0.1})
            expected_h = ckpt.compute_prefix_hash([{"f": 0, "hip": 0.0}, {"f": 1, "hip": 0.1}], solver_revision="v3.0.0")
            self.assertEqual(sh.hexdigest(), expected_h)
            ckpt.save_sim_checkpoint(cp, frame=1, prefix_hash=expected_h, pos=np.zeros((2, 3)), vel=np.zeros((2, 3)))
            self.assertTrue((Path(td) / "matsuri.0001.checkpoint.json").exists())
            loaded = ckpt.load_sim_checkpoint(cp)
            self.assertEqual(loaded["prefix_hash"], expected_h)

            # FrameCache.put must NOT increment hits/misses counters.
            fc = bdg.FrameCache(Path(td) / "fc", revision="v3.0.0")
            arr = np.ones((2, 3), dtype=np.float32)
            k1 = bdg.content_digest("k1")
            fc.put(k1, "pos", arr)
            self.assertEqual((fc.hits, fc.misses), (0, 0))
            fc.put(k1, "pos", arr)
            self.assertEqual((fc.hits, fc.misses), (0, 0))

            # diff_build_graphs reports specific changed setting key!
            (Path(td) / "a.txt").write_text("x", encoding="utf-8")
            r1 = bdg.build_character_stage_recipe({"s": {"files": ["a.txt"], "settings": {"substeps": 4, "drag": 0.1}}})
            r2 = bdg.build_character_stage_recipe({"s": {"files": ["a.txt"], "settings": {"substeps": 8, "drag": 0.1}}})
            d = bdg.diff_build_graphs(bdg.snapshot_build_graph(td, r1), bdg.snapshot_build_graph(td, r2))
            self.assertEqual(d["details"]["s"]["first_changed_input"], "s: Setting changed: substeps")

            # Symmetric resume refusal when saved record lacks input_digest.
            saved_no_digest = {"blend": "/p/a.blend", "scene": "Scene", "plan": [], "format": "PNG"}
            self.assertEqual(
                job_resume.resume_refusal(saved_no_digest, blend="/p/a.blend", scene="Scene", input_digest="abc"),
                job_resume.RESUME_CHANGED,
            )

    def test_cel_edges_polarity_runtime_tamper_morph_edge_cases_vrm_and_catalog(self):
        # Bright edge lines (white on black) MUST NOT invert character interior!
        rgb = np.full((16, 16, 3), 0.8, dtype=np.float32)
        nrm = np.tile(np.array([0.0, 0.0, 1.0], dtype=np.float32), (16, 16, 1))
        edges_bright = np.zeros((16, 16, 3), dtype=np.float32)
        edges_bright[8, :, :] = 1.0
        cel = rte.synthesize_cel_pass(rgb, nrm, edge_hw3=edges_bright, edges_are_bright=True)
        self.assertGreater(float(cel[2, 2, 0]), 0.4)   # interior stays bright
        self.assertLess(float(cel[8, 2, 0]), 0.2)      # white edge line becomes dark ink!

        # stamp_frame_counter_rgb defaults to non-mutating (in_place=False).
        before = cel.copy()
        stamped = rte.stamp_frame_counter_rgb(cel, 7, total_frames=24)
        np.testing.assert_array_equal(cel, before)
        self.assertFalse(np.array_equal(cel, stamped))

        # verify_calibration_pose_and_controls rejects NaN.
        cal_nan = rte.verify_calibration_pose_and_controls(
            {"bones": {"Head": [0, 0, float("nan")]}, "controls": ["a"], "control_values": {"a": 1.0}},
            {"bones": {"Head": [0, 0, 0]}, "controls": ["a"], "control_values": {"a": 1.0}},
        )
        self.assertFalse(cal_nan["ok"])

        # verify_runtime_evidence catches tampered evidence_digest & NaN/negative RSS.
        ev = rte.build_runtime_evidence(
            artifact_name="m.glb", artifact_sha256="b" * 64, platform="WebGL",
            compile_status={"ok": True}, rendered_frames=10, frame_counter_verified=True, peak_rss_mib=64.0,
        )
        tampered = dict(ev, rendered_frames=999)
        tampered["device_measurements"] = dict(ev["device_measurements"], rendered_frames=999)
        self.assertFalse(rte.verify_runtime_evidence(tampered, expected_artifact_sha256="b" * 64)["ok"])
        with self.assertRaises(ValueError):
            rte.build_runtime_evidence(
                artifact_name="m.glb", artifact_sha256="b" * 64, platform="WebGL",
                compile_status={"ok": True}, rendered_frames=10, frame_counter_verified=True, peak_rss_mib=-5.0,
            )

        # Morph units: 0-frame layer, overflow guard (> 2^126), non-dyadic factor rejection, abs(lo) scale.
        aud_neg = mcu.audit_morph_channel_ranges({"neg_ch": [-3.5, 0.5]})
        self.assertEqual(aud_neg["recommended_dyadic_scales"]["neg_ch"], 4)
        with self.assertRaises(ValueError):
            mcu.audit_morph_channel_ranges({"huge": [0.0, 2.0 ** 130]})
        with self.assertRaises(ValueError):
            mcu.checked_dyadic_scale(np.ones((2, 1), dtype=np.float32), [3.0])
        guide = [{"source": 0, "multiplier": 1.0, "name": "m0"}]
        deltas = np.zeros((1, 2, 3), dtype=np.float32)
        out0 = mcu.unify_channel_layers(guide, deltas, {"empty": np.zeros((0, 1), dtype=np.float32)})
        self.assertTrue(out0["verified"])

        # device_budget rejects bool/NaN profiles & evaluates animation_memory_mb.
        with self.assertRaisesRegex(ValueError, "triangles"):
            device_budget.validate_profile({"schema": 1, "id": "b1", "name": "BadBool", "fps": 60, "budgets": {"triangles": True}})
        with self.assertRaisesRegex(ValueError, "triangles"):
            device_budget.validate_profile({"schema": 1, "id": "b2", "name": "BadNan", "fps": 60, "budgets": {"triangles": float("nan")}})
        chk = device_budget.check(
            {
                "triangles": 1000, "vertices": 600, "draw_calls": 1, "bytes": 1024,
                "textures": {"images": []}, "bones": {"largest_skin": 0},
                "influences": 0, "morph_targets": {"largest_mesh": 0},
                "animation_memory": {"decoded_mb": 99.0},
            },
            {"schema": 1, "id": "mobile_test", "name": "Mobile", "fps": 60, "budgets": {"animation_memory_mb": 16.0}},
        )
        self.assertFalse(chk["passed"])
        self.assertIn("animation_memory_mb", chk["failed"])

        # Blockout COLOR_CLAY_CEL uses true COLOR pass & card exposes burn_frame_counter.
        self.assertEqual(blockout_video_spec.BLOCKOUT_PRESETS["COLOR_CLAY_CEL"], ("COLOR", "CLAY", "CEL"))
        self.assertIn("morph_channel_range", engine_export_card.TITLES)
        self.assertIn("morph_channel_range", engine_export_card.FIXES)
        for code in ("vrm_morph_nonfinite", "vrm_morph_unphysical_delta", "vrm_morph_bad_accessor", "vrm_morph_missing_bounds"):
            self.assertIn(code, vrm_validate.VRM_CARD_TITLES)
            self.assertIn(code, vrm_validate.VRM_CARD_FIXES)

        # Hair deep audit gates pinched_roots & hollow_undersides; facial sweep handles unequal lid arc lengths.
        gates_deep = hair_deep.evaluate_map_audit_gates({
            "all_layer_root_widths": {"checked_locks": 2, "pinched_count": 1, "pinched_locks": [{"lock": "b0"}]},
            "hidden_undersides": {"checked_locks": 2, "hollow_underside_count": 1, "findings": [{"lock": "b1"}]},
        })
        self.assertFalse(gates_deep["passed"])
        self.assertEqual(len(gates_deep["failures"]), 2)

        gap_uneq = face_audit._resampled_lid_gap_mm(
            np.array([[0.0, 0.0, 0.01], [0.02, 0.0, 0.01], [0.04, 0.0, 0.01]]),
            np.array([[0.0, 0.0, 0.0], [0.01, 0.0, 0.0], [0.02, 0.0, 0.0], [0.03, 0.0, 0.0], [0.04, 0.0, 0.0]]),
            np.array([1.0, 0.0, 0.0]),
            np.array([0.0, 0.0, 1.0]),
        )
        self.assertAlmostEqual(gap_uneq, 10.0, places=3)

        # Agent catalog semantic alias search discovers Matsuri workflows with zero new action kinds!
        self.assertEqual(len(action_catalog.ACTION_SCHEMAS), 201)
        for term in ("provenance", "kes_stretch", "facial_sweep", "pose_connector", "decoded_budget"):
            hits = agent_catalog_ux.search_action_catalog(term, limit=5)
            self.assertTrue(hits.get("matches"), f"Expected catalog match for alias {term!r}")


if __name__ == "__main__":
    unittest.main()
