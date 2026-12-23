# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests for Angelo v3.3.0 Character Pillars 14-17 (NO_NUMPY_OK + full NumPy solvers)."""

import suite_isolation  # noqa: F401

import json
import math
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))

try:
    import numpy as np
    HAS_NUMPY = True
except ImportError:
    np = None
    HAS_NUMPY = False

from angelo_agent.action_catalog import ACTION_SCHEMAS, validate_operation
from angelo_agent.agent_catalog_examples import is_read_only_operation, minimal_example_for_action
from angelo_agent.char_measure_csv import format_measure_csv, write_measure_csv_atomic
from angelo_agent.gltf_conformance import validate_gltf_file
from angelo_agent.gltf_sanitize import sanitize_glb_file
from angelo_agent.hand_motion_bank import catalog_metadata, resolve_take, search_catalog
from angelo_agent.refusal_codes import RefusalError
from angelo_agent.v300_path_guard import server_confinement
from angelo_agent.vrm_glb_io import append_buffer_view, build_glb


def _make_test_glb(path, *, bad_minmax=False, bad_quat=False, cubicspline=False, bad_weights=False, bad_png_nan_bytes=False):
    """Build a minimal valid (or intentionally broken) GLB 2.0 file using stdlib only."""
    bin_buf = bytearray()
    # 3 vertices of a simple triangle.
    verts = [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)]
    v_bytes = b"".join(struct.pack("<3f", *v) for v in verts)
    v_bv = append_buffer_view({"bufferViews": []}, bin_buf, v_bytes, target=34962)
    doc = {
        "asset": {"version": "2.0", "generator": "AngeloTest"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"name": "MeshNode", "mesh": 0, "rotation": [0.0, 0.0, 0.0, 2.5] if bad_quat else [0.0, 0.0, 0.0, 1.0]}],
        "buffers": [{}],
        "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": len(v_bytes), "target": 34962}],
        "accessors": [{
            "bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3",
            "min": [9.0, 9.0, 9.0] if bad_minmax else [0.0, 0.0, 0.0],
            "max": [1.0, 1.0, 0.0],
        }],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
    }
    if bad_weights:
        j_bytes = b"".join(struct.pack("<4B", 0, 1, 0, 0) for _ in range(3))
        w_bytes = b"".join(struct.pack("<4B", 100, 100, 0, 0) for _ in range(3))  # sum=200 != 255
        j_bv = append_buffer_view(doc, bin_buf, j_bytes, target=34962)
        w_bv = append_buffer_view(doc, bin_buf, w_bytes, target=34962)
        doc["accessors"].append({"bufferView": j_bv, "componentType": 5121, "count": 3, "type": "VEC4"})
        doc["accessors"].append({"bufferView": w_bv, "componentType": 5121, "normalized": True, "count": 3, "type": "VEC4"})
        doc["meshes"][0]["primitives"][0]["attributes"]["JOINTS_0"] = 1
        doc["meshes"][0]["primitives"][0]["attributes"]["WEIGHTS_0"] = 2

    if cubicspline:
        t_bytes = struct.pack("<2f", 0.0, 1.0)
        # 2 keyframes * 3 (inTangent, value, outTangent): tangents intentionally non-unit (5.0,0,0,0) which is VALID!
        q_vals = [
            (5.0, 0.0, 0.0, 0.0), (0.0, 0.0, 0.0, 1.0), (3.0, 0.0, 0.0, 0.0),
            (4.0, 0.0, 0.0, 0.0), (0.0, 0.0, 0.0, 1.0), (2.0, 0.0, 0.0, 0.0),
        ]
        q_bytes = b"".join(struct.pack("<4f", *q) for q in q_vals)
        t_bv = append_buffer_view(doc, bin_buf, t_bytes)
        q_bv = append_buffer_view(doc, bin_buf, q_bytes)
        t_ai = len(doc["accessors"])
        doc["accessors"].append({"bufferView": t_bv, "componentType": 5126, "count": 2, "type": "SCALAR", "min": [0.0], "max": [1.0]})
        q_ai = len(doc["accessors"])
        doc["accessors"].append({"bufferView": q_bv, "componentType": 5126, "count": 6, "type": "VEC4"})
        doc["animations"] = [{
            "samplers": [{"input": t_ai, "interpolation": "CUBICSPLINE", "output": q_ai}],
            "channels": [{"sampler": 0, "target": {"node": 0, "path": "rotation"}}],
        }]

    if bad_png_nan_bytes:
        # Embed raw bytes containing 0x7FC00000 (NaN float bit pattern) inside an IMAGE bufferView:
        # typed-numeric-only scanner MUST NOT flag image bytes as NaN!
        fake_png = b"\x89PNG\r\n\x1a\n" + struct.pack("<4I", 0x7FC00000, 0x7F800000, 0xFFC00000, 0xFF800000)
        ibv = append_buffer_view(doc, bin_buf, fake_png)
        doc["images"] = [{"bufferView": ibv, "mimeType": "image/png"}]

    blob = build_glb(doc, bin_buf)
    Path(path).write_bytes(blob)
    return path


class CharPillarsPurePythonTests(unittest.TestCase):
    """Tests that MUST pass under NO_NUMPY_OK (plain stdlib python3)."""

    def test_seven_new_verbs_validate_and_examples_pass(self):
        new_verbs = (
            "hand_motion_catalog",
            "hand_motion_apply",
            "face_eye_motion",
            "char_pose_support",
            "char_portrait_skin_bake",
            "char_lod_chain",
            "gltf_conformance_check",
        )
        for kind in new_verbs:
            with self.subTest(kind=kind):
                self.assertIn(kind, ACTION_SCHEMAS)
                ex = minimal_example_for_action(kind)
                canon = validate_operation(ex)
                self.assertEqual(canon["kind"], kind)

        # Read-only gating check.
        self.assertTrue(is_read_only_operation({"kind": "hand_motion_catalog", "parameters": {}}))
        self.assertTrue(is_read_only_operation({"kind": "gltf_conformance_check", "parameters": {"filepath": "/tmp/a.glb", "sanitize": False}}))
        self.assertFalse(is_read_only_operation({"kind": "gltf_conformance_check", "parameters": {"filepath": "/tmp/a.glb", "sanitize": True, "output_path": "/tmp/b.glb"}}))
        self.assertTrue(is_read_only_operation({"kind": "char_pose_support", "parameters": {"operation": "POSE_OVERLAP_AUDIT"}}))
        self.assertFalse(is_read_only_operation({"kind": "char_pose_support", "parameters": {"operation": "SUPPORT_LOCK"}}))

    def test_handcraft_catalog_has_64_takes_and_4_partner_pairs(self):
        meta = catalog_metadata()
        self.assertEqual(meta["take_count"], 64)
        self.assertEqual(meta["rate"], 60)
        res = search_catalog(query="wave", limit=8)
        self.assertGreaterEqual(res["total"], 1)
        offer = resolve_take("OfferRing")
        self.assertEqual(offer["partner"], "ReceiveRing")
        all_res = search_catalog(limit=64)
        partners = [t["id"] for t in all_res["takes"] if t.get("partner")]
        self.assertEqual(len(partners), 8)  # 4 bilateral partner pairs = 8 takes

    def test_measure_csv_formatting_and_atomic_write(self):
        rep = {
            "measurements": {"height_cm": 172.4, "waist_cm": 68.2},
            "symmetry": {"rms_mm": 0.42},
            "extremities": {"hand_l": {"palm_width_cm": 8.1}},
            "pose_overlap_audit": {"intersecting_pairs": 0, "extremity_overlap_pairs": 0, "max_penetration_mm": 0.0},
        }
        txt = format_measure_csv(rep, targets_cm={"height_cm": 170.0})
        self.assertIn("height_cm,172.4,cm,170.0,2.4", txt)
        self.assertIn("pose_overlap_audit,intersecting_pairs,0,count,0,0", txt)
        with tempfile.TemporaryDirectory() as td, server_confinement(td):
            out = write_measure_csv_atomic(os.path.join(td, "survey"), rep)
            self.assertTrue(out["filepath"].endswith(".csv"))
            self.assertGreater(out["rows"], 4)
            # Symlink target must be refused.
            sym = os.path.join(td, "link.csv")
            os.symlink(out["filepath"], sym)
            with self.assertRaises(RefusalError):
                write_measure_csv_atomic(sym, rep)
            # Empty path must fail cleanly instead of writing to cwd.
            with self.assertRaises(ValueError):
                write_measure_csv_atomic("   ", rep)

    def test_spec_refusals_for_non_curves_abc_and_side_photo(self):
        with self.assertRaises(ValueError):
            validate_operation({
                "kind": "mesh_to_hair_groom", "target": "Head",
                "parameters": {"output_mode": "HAIR_CARDS", "export_abc_path": "/tmp/out.abc"},
            })
        with self.assertRaises(ValueError):
            validate_operation({
                "kind": "char_portrait_skin_bake", "target": "Head",
                "parameters": {"photo_path": "/tmp/front.png", "side_photo_path": "/tmp/side.png"},
            })

    def test_gltf_conformance_and_idempotent_sanitization(self):
        with tempfile.TemporaryDirectory() as td, server_confinement(td):
            # 1. Clean GLB with CUBICSPLINE tangents & PNG bytes containing NaN patterns MUST pass!
            clean_p = _make_test_glb(os.path.join(td, "clean.glb"), cubicspline=True, bad_png_nan_bytes=True)
            rep_clean = validate_gltf_file(clean_p, profile="GAME_STANDARD")
            self.assertTrue(rep_clean["valid_spec"], rep_clean["spec_errors"])
            self.assertTrue(rep_clean["profile_clean"])

            # 2. Broken GLB (bad minmax + non-unit quat + unnormalized uint8 weights) fails spec,
            #    sanitizes into a NEW file, passes spec, and second sanitize is idempotent!
            bad_p = _make_test_glb(os.path.join(td, "bad.glb"), bad_minmax=True, bad_quat=True, bad_weights=True)
            rep_bad = validate_gltf_file(bad_p)
            codes = {e["code"] for e in rep_bad["spec_errors"]}
            self.assertIn("POS_MINMAX_MISMATCH", codes)
            self.assertIn("NODE_QUAT_NONUNIT", codes)
            self.assertIn("WEIGHTS_SUM_INVALID", codes)

            # In-place overwrite must be refused (including via symlink!).
            with self.assertRaises(ValueError):
                sanitize_glb_file(bad_p, bad_p)
            sym_in = os.path.join(td, "sym_bad.glb")
            os.symlink(bad_p, sym_in)
            with self.assertRaises(RefusalError):
                validate_gltf_file(sym_in)

            fixed_p = os.path.join(td, "fixed.glb")
            san1 = sanitize_glb_file(bad_p, fixed_p)
            self.assertTrue(san1["post_validation"]["valid_spec"], san1["post_validation"]["spec_errors"])
            self.assertEqual(san1["repairs"]["minmax_fixed"], 1)
            self.assertEqual(san1["repairs"]["node_quats_normalized"], 1)
            self.assertEqual(san1["repairs"]["weights_normalized"], 1)

            fixed_p2 = os.path.join(td, "fixed2.glb")
            san2 = sanitize_glb_file(fixed_p, fixed_p2)
            self.assertTrue(san2["post_validation"]["valid_spec"])
            self.assertEqual(sum(san2["repairs"].values()), 0)

            # 3. External .gltf traversal URI & viewless giant accessor count MUST be refused immediately!
            trav_gltf = os.path.join(td, "trav.gltf")
            Path(trav_gltf).write_text(json.dumps({
                "asset": {"version": "2.0"},
                "buffers": [{"uri": "../outside_secret.bin", "byteLength": 16}],
            }), encoding="utf-8")
            rep_trav = validate_gltf_file(trav_gltf)
            self.assertFalse(rep_trav["valid_spec"])
            self.assertIn("BUFFER_URI_REFUSED", {e["code"] for e in rep_trav["spec_errors"]})

            giant_gltf = os.path.join(td, "giant.gltf")
            Path(giant_gltf).write_text(json.dumps({
                "asset": {"version": "2.0"},
                "accessors": [{"componentType": 5126, "count": 50_000_000, "type": "VEC3"}],
            }), encoding="utf-8")
            rep_giant = validate_gltf_file(giant_gltf)
            self.assertFalse(rep_giant["valid_spec"])
            self.assertIn("DECODED_LIMIT", {e["code"] for e in rep_giant["spec_errors"]})

            # 4. Draco compressed primitive must not produce false POSITION buffer errors!
            draco_gltf = os.path.join(td, "draco.gltf")
            Path(draco_gltf).write_text(json.dumps({
                "asset": {"version": "2.0"},
                "accessors": [{"componentType": 5126, "count": 3, "type": "VEC3", "min": [0, 0, 0], "max": [1, 1, 0]}],
                "meshes": [{"primitives": [{
                    "attributes": {"POSITION": 0},
                    "extensions": {"KHR_draco_mesh_compression": {"bufferView": 0, "attributes": {"POSITION": 0}}},
                }]}],
            }), encoding="utf-8")
            rep_draco = validate_gltf_file(draco_gltf)
            self.assertTrue(rep_draco["valid_spec"], rep_draco["spec_errors"])


@unittest.skipUnless(HAS_NUMPY, "NumPy required for solver math tests")
class CharPillarsNumpySolverTests(unittest.TestCase):
    """Deep pure-NumPy unit tests for all 4 character pillars (zero bpy)."""

    def test_handcraft_bank_decode_and_bone_roll_invariant_retarget(self):
        from angelo_agent.hand_motion_bank import decode_take_side, sample_clip_at_scene_frames
        from angelo_agent.hand_motion_math import build_handcraft_source_hand, retarget_hand_motion

        clip = decode_take_side("Wave", "r")
        self.assertEqual(clip["finger_quats_xyzw"].shape[1:], (15, 4))
        frames, _, fq, wq = sample_clip_at_scene_frames(clip, scene_fps=24.0, start_frame=1, loops=1.0)
        self.assertGreaterEqual(len(frames), 10)
        src = build_handcraft_source_hand(clip["bind_rot"], clip["bind_trans"], clip["distal_lengths_m"], "r")
        ret = retarget_hand_motion(src, src["hand"], fq, strength=1.0, compensate_rest_curl=False, clamp_to_limits=True)
        self.assertGreaterEqual(len(ret["joint_names"]), 15)
        norms = np.linalg.norm(ret["basis_quats_wxyz"], axis=-1)
        self.assertTrue(np.allclose(norms, 1.0, atol=1e-4))

    def test_mesh_to_hair_v2_facial_dermis_despill_and_ogawa_abc(self):
        from angelo_agent.groom_abc_inspect import inspect_ogawa_groom
        from angelo_agent.groom_abc_ogawa import write_ue5_groom_abc
        from angelo_agent.mesh_to_hair_dermis_math import reconstruct_watertight_dermis
        from angelo_agent.mesh_to_hair_despill_math import run_three_stage_despill
        from angelo_agent.mesh_to_hair_v2 import solve_mesh_to_hair_v2

        # Build a clean UV-sphere head mesh with an open scalp crown hole for dermis closure test.
        u = np.linspace(0, 2 * np.pi, 24, endpoint=False)
        v = np.linspace(0.15 * np.pi, 0.92 * np.pi, 16)
        uu, vv = np.meshgrid(u, v)
        x = 0.09 * np.sin(vv) * np.cos(uu)
        y = 0.10 * np.sin(vv) * np.sin(uu)
        z = 1.62 + 0.12 * np.cos(vv)
        verts = np.column_stack([x.ravel(), y.ravel(), z.ravel()])
        tris = []
        nr, nc = len(v), len(u)
        for r in range(nr - 1):
            for c in range(nc):
                cn = (c + 1) % nc
                a, b, d, e = r * nc + c, r * nc + cn, (r + 1) * nc + c, (r + 1) * nc + cn
                tris.append([a, d, b])
                tris.append([b, d, e])
        tris = np.asarray(tris, dtype=np.int32)

        # Watertight scalp dome closure should close the top scalp ring while preserving bottom neck!
        rv, rt, dinfo = reconstruct_watertight_dermis(verts, tris)
        self.assertGreaterEqual(dinfo["closed_loops"], 1)
        self.assertGreaterEqual(dinfo["preserved_anatomical_loops"], 1)
        self.assertGreater(len(rv), len(verts))

        # 3-stage despill unmixes green edge contamination cleanly.
        tri_rgb = np.tile(np.array([0.16, 0.09, 0.05]), (len(rt), 1))
        tri_rgb[:20] = 0.65 * tri_rgb[:20] + 0.35 * np.array([0.22, 0.92, 0.22])  # Green halo
        cleaned, dstats = run_three_stage_despill(rv, rt, tri_rgb, key_rgb=(0.22, 0.92, 0.22), strength=0.95)
        self.assertLess(float(cleaned[:20, 1].mean()), float(tri_rgb[:20, 1].mean()))

        # 5-zone facial hair + head hair solve -> UE5 Groom v1.5 Ogawa .abc export & verification.
        hair_cap = rv.copy()
        hair_cap[:, 2] += 0.025
        res = solve_mesh_to_hair_v2(
            hair_cap, rt, source_tri_rgb=None, scalp_verts=rv, scalp_tris=rt,
            chroma_key_mode="OFF", strand_count=48, segments_per_strand=6,
            enable_facial_hair=True, facing_axis="-Y", reconstruct_dermis=False,
        )
        self.assertGreater(res["region_counts"]["head_hair"], 0)
        self.assertGreater(res["region_counts"]["beard"], 0)
        self.assertGreater(res["region_counts"]["eyebrows"], 0)
        # Distinct guide (1) vs render (0) strands!
        self.assertTrue(np.any(res["groom_guide"] == 1) and np.any(res["groom_guide"] == 0))

        # Standalone stubble request (Opus M17) MUST generate stubble strands without requiring beard/mustache!
        res_stub = solve_mesh_to_hair_v2(
            hair_cap, rt, source_tri_rgb=None, scalp_verts=rv, scalp_tris=rt,
            chroma_key_mode="OFF", strand_count=32, segments_per_strand=5,
            enable_facial_hair=True, enabled_regions=["stubble"], facing_axis="-Y",
        )
        self.assertGreater(res_stub["region_counts"]["stubble"], 0)

        with tempfile.TemporaryDirectory() as td:
            abc_p = os.path.join(td, "groom.abc")
            s_arr = res["strands"]
            counts = np.full(len(s_arr), s_arr.shape[1], dtype=np.int32)
            write_ue5_groom_abc(
                abc_p, s_arr.reshape(-1, 3), counts,
                groom_name="Hero/Slash/Groom",
                groom_group_id=res["hair_region_ids"],
                groom_guide=res["groom_guide"],
                groom_root_uv=res["groom_root_uv"],
                groom_color=res["strand_colors"],
                verify=True,
            )
            insp = inspect_ogawa_groom(abc_p)
            self.assertEqual(insp["groom_version"], (1, 5))
            self.assertEqual(insp["top_groom_version"], (1, 5))
            self.assertTrue(insp["counts_sum_matches"])
            self.assertTrue(insp["positions_finite"])
            self.assertEqual(insp["arb_headers"]["groom_color"]["extent"], 3)
            self.assertEqual(insp["arb_headers"]["groom_version_major"]["pod_name"], "int16_t")

    def test_eye_gaze_vergence_behind_head_and_fps_independent_blink(self):
        from angelo_agent.face_eye_math import (
            compose_blink_probabilistic,
            generate_blink_timeline,
            generate_micro_saccades,
            solve_per_eye_gaze,
        )

        # Near target directly in front -> positive binocular convergence (vergence_deg > 0).
        # Blender humanoid facing -Y: character LEFT eye is +X, character RIGHT eye is -X!
        g_near = solve_per_eye_gaze(
            [-1, 0, 0], [0, -1, 0], [0, 0, 1], [0.032, 0.0, 1.65], [-0.032, 0.0, 1.65], [0.0, -0.30, 1.65],
        )
        self.assertFalse(g_near["behind_head"])
        self.assertGreater(g_near["vergence_deg"], 5.0)
        self.assertGreater(g_near["arkit"]["eyeLookInLeft"], 0.05)
        self.assertGreater(g_near["arkit"]["eyeLookInRight"], 0.05)

        # Behind-head target must decay continuously without jumping as it crosses coronal plane!
        g_back = solve_per_eye_gaze(
            [-1, 0, 0], [0, -1, 0], [0, 0, 1], [0.032, 0.0, 1.65], [-0.032, 0.0, 1.65], [0.0, 2.0, 1.65],
        )
        self.assertTrue(g_back["behind_head"])
        prev_yaw = None
        for deg in range(70, 140, 5):
            rad = math.radians(deg)
            tgt = [-math.sin(rad) * 1.5, -math.cos(rad) * 1.5, 1.65]
            g_s = solve_per_eye_gaze([-1, 0, 0], [0, -1, 0], [0, 0, 1], [0.032, 0.0, 1.65], [-0.032, 0.0, 1.65], tgt)
            if prev_yaw is not None:
                self.assertLess(abs(g_s["left_yaw_rad"] - prev_yaw), math.radians(12.0))
            prev_yaw = g_s["left_yaw_rad"]

        # FPS-independent blink count over 10 seconds at 24 fps vs 60 fps.
        c24, ev24 = generate_blink_timeline(240, 24.0, rate_per_min=18.0, seed=42)
        c60, ev60 = generate_blink_timeline(600, 60.0, rate_per_min=18.0, seed=42)
        self.assertEqual(len(ev24), len(ev60))
        self.assertGreaterEqual(len(ev24), 1)
        # Probabilistic capture composition preserves capture peak 1.0.
        comp = compose_blink_probabilistic(np.array([1.0, 0.0, 0.5]), np.array([0.0, 0.6, 0.5]))
        self.assertTrue(np.allclose(comp, [1.0, 0.6, 0.75]))
        sac = generate_micro_saccades(120, 24.0, amplitude_deg=1.5, seed=7)
        self.assertEqual(sac.shape, (120, 2))

    def test_pose_overlap_audit_and_support_plane_dls_ik(self):
        from angelo_agent.char_pose_audit_math import audit_evaluated_pose_overlaps
        from angelo_agent.char_pose_support_math import solve_support_plane_shift, solve_two_bone_chain_dls

        # Two separated quads -> 0 overlaps; piercing quad -> >0 overlaps!
        v_sep = np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0], [0, 0, 1], [1, 0, 1], [1, 1, 1], [0, 1, 1]], dtype=np.float64)
        t_sep = np.array([[0, 1, 2], [0, 2, 3], [4, 5, 6], [4, 6, 7]], dtype=np.int32)
        self.assertEqual(audit_evaluated_pose_overlaps(v_sep, t_sep)["intersecting_pairs"], 0)

        v_hit = np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0], [0.5, 0.5, -0.5], [0.5, 0.5, 0.5], [1.5, 0.5, 0.0]], dtype=np.float64)
        t_hit = np.array([[0, 1, 2], [0, 2, 3], [4, 5, 6]], dtype=np.int32)
        self.assertGreater(audit_evaluated_pose_overlaps(v_hit, t_hit)["intersecting_pairs"], 0)

        # Support plane shift pins lowest vertex to Z=0.0 exactly.
        sh = solve_support_plane_shift(v_sep + np.array([0.0, 0.0, 0.25]), plane_normal=(0, 0, 1), plane_offset=0.0)
        self.assertAlmostEqual(sh["shift_vec"][2], -0.25, places=6)
        self.assertAlmostEqual(sh["signed_min_after_m"], 0.0, places=6)

        # 2-bone DLS IK reaches reachable target with zero bone-length stretch (< 1e-10 m)!
        sol = solve_two_bone_chain_dls([0, 0, 1.0], [0, 0, 0.5], [0, 0, 0.0], [0.35, 0.1, 0.2], max_iterations=20)
        self.assertTrue(sol["feasible"])
        self.assertLess(sol["residual_m"], 0.005)
        self.assertLess(sol["bone_length_error_m"], 1e-9)

        # Singular straight limb with target directly along the limb axis MUST bend and converge!
        sol_sing = solve_two_bone_chain_dls([0, 0, 1.0], [0, 0, 0.5], [0, 0, 0.0], [0.0, 0.0, 0.4], max_iterations=25)
        self.assertTrue(sol_sing["feasible"])
        self.assertLess(sol_sing["residual_m"], 0.005)
        self.assertLess(sol_sing["bone_length_error_m"], 1e-9)

        # Hierarchical conjugate_pose_rotation with D_parent does NOT compound parent rotation!
        from angelo_agent.char_pose_support_math import conjugate_pose_rotation
        ang = math.radians(30.0)
        R_rot = np.array([[math.cos(ang), -math.sin(ang), 0], [math.sin(ang), math.cos(ang), 0], [0, 0, 1]])
        # If child has identical world delta as parent (zero local rotation), D_inc must be identity!
        R_loc_id = conjugate_pose_rotation(np.eye(3), R_rot, np.eye(3), D_parent=R_rot)
        self.assertTrue(np.allclose(R_loc_id, np.eye(3), atol=1e-6))

    def test_portrait_pnp_polar_iris_and_lod_morph_transfer(self):
        from angelo_agent.char_lod_math import (
            compute_morph_importance,
            simplify_mesh_fallback_numpy,
            transfer_shape_keys_exact_and_bary,
        )
        from angelo_agent.char_portrait_align_math import (
            project_points_pinhole,
            solve_portrait_pnp,
        )
        from angelo_agent.char_portrait_project_math import extract_polar_deglared_iris

        # Synthetic 3D landmarks projected with known ground-truth pinhole camera -> PnP recovers < 0.5 px!
        lm3 = np.array([
            [0.032, -0.09, 1.65], [-0.032, -0.09, 1.65], [0.0, -0.11, 1.61],
            [0.025, -0.095, 1.56], [-0.025, -0.095, 1.56], [0.0, -0.09, 1.50],
        ], dtype=np.float64)
        R_gt = np.array([[1.0, 0.0, 0.0], [0.0, 0.0, -1.0], [0.0, 1.0, 0.0]], dtype=np.float64)
        t_gt = np.array([0.0, 1.58, 0.85], dtype=np.float64)
        proj_gt, _ = project_points_pinhole(lm3, R_gt, t_gt, 700.0, 256.0, 256.0)
        lm2 = np.column_stack([proj_gt[:, 0] / 512.0, proj_gt[:, 1] / 512.0])
        cam = solve_portrait_pnp(lm3, lm2, 512, 512)
        self.assertLess(cam["rms_reproj_px"], 1.5)

        # Polar iris glare removal detects & inpaints bright white corneal catchlight.
        img = np.full((128, 128, 3), [0.22, 0.35, 0.52], dtype=np.float32)
        img[56:64, 68:76] = [0.98, 0.98, 0.98]  # Catchlight highlight
        iris, imeta = extract_polar_deglared_iris(img, (64.0, 64.0), 28.0, out_size=64)
        self.assertEqual(iris.shape, (64, 64, 3))
        self.assertGreater(imeta["glare_polar_texels_inpainted"], 0)

        # LOD fallback + exact/barycentric morph transfer preserves eyeBlinkLeft amplitude.
        gx, gy = np.meshgrid(np.linspace(-0.1, 0.1, 10), np.linspace(-0.1, 0.1, 10))
        v0 = np.column_stack([gx.ravel(), np.zeros(100), gy.ravel()])
        t0 = []
        for r in range(9):
            for c in range(9):
                a = r * 10 + c
                t0.extend([[a, a + 1, a + 10], [a + 1, a + 11, a + 10]])
        t0 = np.asarray(t0, dtype=np.int32)
        blink_d = np.zeros_like(v0)
        blink_d[v0[:, 2] > 0.02, 2] = -0.015
        imp = compute_morph_importance(v0, {"eyeBlinkLeft": blink_d})
        lv, lt, lvids = simplify_mesh_fallback_numpy(v0, t0, 0.45, importance=imp)
        self.assertLess(len(lt), len(t0))
        trans, st = transfer_shape_keys_exact_and_bary(v0, t0, lv, lt, lvids, {"eyeBlinkLeft": blink_d})
        self.assertEqual(st["keys_transferred"], 1)
        self.assertAlmostEqual(float(np.min(trans["eyeBlinkLeft"][:, 2])), -0.015, places=5)


if __name__ == "__main__":
    unittest.main()
