# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host-only unit tests for Angelo v2.3.0 W2.5 Shape Key Toolkit (zero bpy)."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import json
import math
import os
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from host_test_policy import environment_skip  # noqa: E402
import machine_clock  # noqa: E402
import ntfs_sharing  # noqa: E402
from angelo_agent import face_rig_spec, plan_schema, shape_key_analyze as ska, shape_key_spec  # noqa: E402
from angelo_agent.action_catalog import affected_references, validate_operation, written_references  # noqa: E402
from angelo_agent.program_spec import validate_program  # noqa: E402
from angelo_agent.tool_specs import native_plan_schema  # noqa: E402
from angelo_agent.validation_spec import CHECK_KINDS, check_references, validate_check  # noqa: E402

OBJ_A = "scn:" + "a" * 32 + ":1"
OBJ_B = "scn:" + "a" * 32 + ":2"
OBJ_C = "scn:" + "a" * 32 + ":3"
REV_A = "1" * 64
REV_B = "2" * 64
REV_C = "3" * 64


class PureModuleBoundaryTests(unittest.TestCase):
    def test_pure_modules_have_no_blender_imports_and_fit_line_limit(self):
        addon = ROOT / "scripts/addons_core/angelo_agent"
        for name in ("shape_key_analyze.py", "shape_key_classify.py", "shape_key_presets.py", "shape_key_spec.py"):
            source = (addon / name).read_text(encoding="utf-8")
            self.assertLessEqual(len(source.splitlines()), 500, name)
            for node in ast.walk(ast.parse(source)):
                if isinstance(node, ast.ImportFrom):
                    self.assertNotIn(node.module, {"bpy", "bmesh", "mathutils"}, name)
                elif isinstance(node, ast.Import):
                    self.assertFalse({"bpy", "bmesh", "mathutils"} & {a.name for a in node.names}, name)

    def test_catalog_and_spec_import_without_numpy(self):
        import subprocess
        code = (
            "import sys; sys.modules['numpy'] = None; "
            f"sys.path.insert(0, {str(ROOT / 'scripts/addons_core')!r}); "
            "import angelo_agent.shape_key_presets, "
            "angelo_agent.shape_key_spec, angelo_agent.action_catalog, "
            "angelo_agent.derived_checks, angelo_agent.kept_values; "
            "print('OK')"
        )
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.strip(), "OK")


class ClassificationTests(unittest.TestCase):
    def test_all_52_arkit_shapes_and_variants(self):
        self.assertEqual(len(face_rig_spec.SHAPES), 52)
        for shape in face_rig_spec.SHAPES:
            self.assertEqual(ska.classify_shape_key(shape), "ARKIT", shape)
        for variant in ("Mouth_Smile_L", "eye_blink_R", "EYE_WIDE_LEFT", "brow.Down.R", "arkit_jawOpen", "BS_cheekPuff"):
            self.assertEqual(ska.classify_shape_key(variant), "ARKIT", variant)

    def test_vrchat_visemes_and_eyelids(self):
        visemes = ["sil", "pp", "ff", "th", "dd", "kk", "ch", "ss", "nn", "rr", "aa", "e", "ih", "oh", "ou"]
        for v in visemes:
            self.assertEqual(ska.classify_shape_key("vrc.v_" + v), "VRCHAT", v)
        for name in ("vrc.blink", "vrc.blink_left", "vrc.lowerlid_right", "vrc.eyelid_left", "VRC.V_AA"):
            self.assertEqual(ska.classify_shape_key(name), "VRCHAT", name)

    def test_mmd_japanese_and_romaji_morphs(self):
        mmd_keys = [
            "あ", "い", "う", "え", "お", "ワ", "ω", "▲", "∧", "□", "口角上げ", "a", "i", "u", "e", "o",
            "まばたき", "笑い", "ウィンク", "ウィンク右", "じと目", "びっくり", "瞳小", "blink", "blink_l", "wink", "wink2",
            "真面目", "困る", "にこり", "怒り", "上", "下", "眉上",
            "涙", "照れ", "青ざめ", "はぅ", "＞＜",
        ]
        for name in mmd_keys:
            self.assertEqual(ska.classify_shape_key(name), "MMD", name)

    def test_facial_body_corrective_and_other(self):
        for name in ("smile_wide", "eyelash_curl", "lip_bite", "cheek_blush", "viseme_oo", "frown_deep"):
            self.assertEqual(ska.classify_shape_key(name), "FACIAL", name)
        for name in (
            "breast_up", "chest_wide", "waist_slim", "hip_curve", "thigh_thick", "height_tall",
            "muscle_flex", "shrink_legs", "hide_shirt", "fit_jacket", "cloth_puff", "sleeve_short",
            "collar_open", "skirt_flare", "shoe_flat", "heel_high", "bust_size",
            "胸大", "体型スリム", "服調整", "貫通防止",
        ):
            self.assertEqual(ska.classify_shape_key(name), "BODY", name)
        for name in ("jcm_elbow_90", "psd_shoulder_up", "corr_knee_bend", "mouthOpen_corrective", "arm_twist_fix"):
            self.assertEqual(ska.classify_shape_key(name), "CORRECTIVE", name)
        for name in ("Basis", "custom_prop_01", "zzz_misc", ""):
            self.assertEqual(ska.classify_shape_key(name), "OTHER", name)

    def test_categorize_and_filter_keys(self):
        names = ["eyeBlinkLeft", "vrc.v_aa", "あ", "breast_up", "jcm_elbow", "smile_big", "misc_key"]
        grouped = ska.categorize_keys(names)
        self.assertEqual(grouped["ARKIT"], ["eyeBlinkLeft"])
        self.assertEqual(grouped["VRCHAT"], ["vrc.v_aa"])
        self.assertEqual(grouped["MMD"], ["あ"])
        self.assertEqual(grouped["BODY"], ["breast_up"])
        self.assertEqual(grouped["CORRECTIVE"], ["jcm_elbow"])
        self.assertEqual(grouped["FACIAL"], ["smile_big"])
        self.assertEqual(grouped["OTHER"], ["misc_key"])
        self.assertEqual(ska.filter_keys(names, categories=["ARKIT", "VRCHAT"]), ["eyeBlinkLeft", "vrc.v_aa"])
        self.assertEqual(ska.filter_keys(names, query="blink"), ["eyeBlinkLeft"])
        self.assertEqual(ska.filter_keys(names, query=r"^(vrc|jcm)", regex=True), ["vrc.v_aa", "jcm_elbow"])
        self.assertEqual(ska.filter_keys(names, prefix="vrc."), ["vrc.v_aa"])
        with self.assertRaises(ValueError):
            ska.filter_keys(names, categories=["BOGUS"])
        with self.assertRaises(ValueError):
            ska.filter_keys(names, query="[unclosed", regex=True)


class VectorizedDeltaAnalysisTests(unittest.TestCase):
    def test_empty_exact_duplicate_near_and_opposite_detection(self):
        rng = np.random.default_rng(42)
        basis = rng.uniform(-1.0, 1.0, size=(200, 3)).astype(np.float32)
        d_smile = np.zeros_like(basis)
        d_smile[10:25, 2] = 0.05
        d_jitter = d_smile.copy()
        d_jitter[10:25, 0] += 2e-6  # Below 1e-5 dup_epsilon
        d_half = d_smile * 0.5
        d_neg = -d_smile
        d_noop_tiny = np.zeros_like(basis)
        d_noop_tiny[0, 0] = 4e-6  # Below 1e-5 empty_epsilon

        key_dict = {
            "zzz_copy_first": basis + d_jitter,
            "mouthSmileLeft": basis + d_smile,
            "empty_exact": basis.copy(),
            "empty_tiny": basis + d_noop_tiny,
            "smile_half": basis + d_half,
            "smile_opposite": basis + d_neg,
        }
        res = ska.analyze_key_deltas(basis, key_dict, detect_near_duplicates=True)
        self.assertEqual(res["empty_keys"], ["empty_exact", "empty_tiny"])
        # Canonical keep prioritizes ARKit over OTHER even when OTHER appeared first!
        self.assertEqual(len(res["duplicate_groups"]), 1)
        self.assertEqual(res["duplicate_groups"][0]["keep"], "mouthSmileLeft")
        self.assertEqual(res["duplicate_groups"][0]["duplicates"], ["zzz_copy_first"])
        # Scaled and negated are NOT exact duplicates, but flagged in optional metadata
        near_pairs = {frozenset((p["a"], p["b"])) for p in res["near_duplicate_pairs"]}
        opp_pairs = {frozenset((p["a"], p["b"])) for p in res["opposite_pairs"]}
        self.assertIn(frozenset(("mouthSmileLeft", "smile_half")), near_pairs)
        self.assertIn(frozenset(("mouthSmileLeft", "smile_opposite")), opp_pairs)

        # Packed (K, N, 3) array yields identical empty/duplicate metrics
        names = list(key_dict.keys())
        packed = np.stack([key_dict[k] for k in names], axis=0)
        res_packed = ska.analyze_key_deltas(basis, packed, names)
        self.assertEqual(res_packed["empty_keys"], res["empty_keys"])
        self.assertEqual(res_packed["duplicate_groups"], res["duplicate_groups"])

        smile_row = next(r for r in res["keys"] if r["name"] == "mouthSmileLeft")
        self.assertEqual(smile_row["affected_verts"], 15)
        self.assertAlmostEqual(smile_row["max_disp"], 0.05, places=5)
        self.assertIsNotNone(smile_row["bbox"])

    def test_vectorized_performance_20k_verts_64_keys_under_100ms(self):
        rng = np.random.default_rng(7)
        basis = rng.uniform(-1.0, 1.0, size=(20000, 3)).astype(np.float32)
        coords = np.broadcast_to(basis, (64, 20000, 3)).copy()
        names = []
        for i in range(64):
            if i < 6:
                names.append(f"empty_{i}")
            elif i < 10:
                coords[i, 100:600, 1] += 0.03  # Exact duplicate cluster of 4
                names.append("eyeBlinkLeft" if i == 8 else f"dup_blink_{i}")
            else:
                start = (i * 250) % 19000
                coords[i, start:start + 400, i % 3] += 0.01 * (1 + (i % 7))
                names.append(f"morph_{i}")
        # Warm up once, then measure
        _ = ska.analyze_key_deltas(basis[:16], coords[:2, :16], names[:2])
        res = machine_clock.assert_cost(self, lambda: ska.analyze_key_deltas(basis, coords, names), 0.1,
                                        "the analyzer's 100 ms budget on the nominal machine")
        self.assertEqual(len(res["empty_keys"]), 6)
        self.assertEqual(len(res["duplicate_groups"]), 1)
        self.assertEqual(res["duplicate_groups"][0]["keep"], "eyeBlinkLeft")
        self.assertEqual(len(res["duplicate_groups"][0]["duplicates"]), 3)

    def test_compare_key_lists_sync_readiness(self):
        src = ["Basis", "eyeBlinkLeft", "Mouth_Smile_L", "breast_up", "jawOpen"]
        tgt = ["Basis", "eyeBlinkLeft", "mouth_smile_l", "skirt_flare"]
        cmp = ska.compare_key_lists(src, tgt)
        self.assertEqual(cmp["matched"], ["eyeBlinkLeft"])
        self.assertEqual(cmp["case_only_matches"], [{"source": "Mouth_Smile_L", "target": "mouth_smile_l"}])
        self.assertEqual(cmp["source_only"], ["breast_up", "jawOpen"])
        self.assertEqual(cmp["target_only"], ["skirt_flare"])
        self.assertAlmostEqual(cmp["coverage_ratio"], 0.25)

    def test_compare_key_lists_exact_first_and_ambiguous_case(self):
        cmp = ska.compare_key_lists(["Basis", "smile", "Smile"], ["Basis", "Smile"])
        self.assertEqual(cmp["matched"], ["Smile"])
        self.assertEqual(cmp["case_only_matches"], [])
        self.assertEqual(cmp["source_only"], ["smile"])
        amb = ska.compare_key_lists(["Basis", "foo", "FOO"], ["Basis", "Foo"])
        self.assertEqual(amb["matched"], [])
        self.assertEqual(amb["case_only_matches"], [])
        self.assertEqual(amb["ambiguous_case_matches"], [{"sources": ["foo", "FOO"], "targets": ["Foo"]}])

    def test_non_transitive_duplicates_float64_relative_meta_and_empty_mesh(self):
        # Non-transitive chain: A=1.0, B=1.0000075, C=1.000015 at eps=1e-5 -> C must NOT join A!
        basis = np.array([[0.0, 0.0, 0.0]], dtype=np.float64)
        chain = {"k0": np.array([[1.0, 0.0, 0.0]]), "k1": np.array([[1.0000075, 0.0, 0.0]]),
                 "k2": np.array([[1.000015, 0.0, 0.0]])}
        res = ska.analyze_key_deltas(basis, chain, dup_epsilon=1e-5)
        self.assertEqual(len(res["duplicate_groups"]), 1)
        self.assertEqual(res["duplicate_groups"][0]["keep"], "k0")
        self.assertEqual(res["duplicate_groups"][0]["duplicates"], ["k1"])
        self.assertAlmostEqual(res["duplicate_groups"][0]["max_diff"], 7.5e-6, places=9)

        # Float64 accuracy on large Basis coordinates (1e8): 0 vs 1 must NOT collapse to max_diff=0!
        big_basis = np.array([[1e8, 0.0, 0.0]], dtype=np.float64)
        big_keys = {"a": np.array([[0.0, 0.0, 0.0]]), "b": np.array([[1.0, 0.0, 0.0]])}
        big_res = ska.analyze_key_deltas(big_basis, big_keys, dup_epsilon=1e-5)
        self.assertEqual(big_res["duplicate_groups"], [])

        # Float64 accuracy on tight float32 vectors (1000, 8.644, 0) vs (1000, 8.644001, 0)
        z_basis = np.array([[0.0, 0.0, 0.0]], dtype=np.float32)
        tight = {
            "a": np.array([[1000.0, 8.644, 0.0]], dtype=np.float32),
            "b": np.array([[1000.0, 8.644001, 0.0]], dtype=np.float32),
        }
        tight_res = ska.analyze_key_deltas(z_basis, tight, dup_epsilon=1e-5)
        self.assertEqual(len(tight_res["duplicate_groups"]), 1)

        # Non-Basis relative_key: coordinates equal Basis but relative_key="Smile" -> NOT empty!
        b2 = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0]], dtype=np.float64)
        smile_co = np.array([[0.0, 0.0, 0.5], [1.0, 0.0, 0.0]], dtype=np.float64)
        rel_res = ska.analyze_key_deltas(
            b2, {"Smile": smile_co, "InvSmile": b2.copy()}, relative_keys=[None, "Smile"])
        self.assertEqual(rel_res["empty_keys"], [])

        # Metadata compatibility: Blink_L / Blink_R with identical coords but different vertex groups NOT duplicates!
        lr_res = ska.analyze_key_deltas(
            b2, {"Blink_L": smile_co, "Blink_R": smile_co.copy()},
            metadata=[("Eye.L", "Basis", "KEY_LINEAR", 0.0, 1.0), ("Eye.R", "Basis", "KEY_LINEAR", 0.0, 1.0)],
        )
        self.assertEqual(lr_res["duplicate_groups"], [])

        # Streaming analyzer matches non-transitive & enforces budget!
        s_names = ["k0", "k1", "k2"]
        s_arrs = [chain[n] for n in s_names]
        s_res = ska.analyze_key_stream(basis, s_names, lambda idx: s_arrs[idx], dup_epsilon=1e-5)
        self.assertEqual(s_res["duplicate_groups"], res["duplicate_groups"])
        with self.assertRaises(ska.ShapeKeyBudgetError):
            ska.analyze_key_stream(basis, s_names, lambda idx: s_arrs[idx], max_work=2)

        # Empty-mesh (K, 0, 3) preserves key axis and rejects malformed empty arrays & non-finite coords
        empty_b = np.empty((0, 3), dtype=np.float64)
        empty_k = np.empty((2, 0, 3), dtype=np.float64)
        e_res = ska.analyze_key_deltas(empty_b, empty_k, ["eyeBlinkLeft", "jawOpen"])
        self.assertEqual(e_res["key_count"], 2)
        self.assertEqual(e_res["vertex_count"], 0)
        self.assertEqual(e_res["empty_keys"], ["eyeBlinkLeft", "jawOpen"])
        with self.assertRaises(ValueError):
            ska.analyze_key_deltas(empty_b, np.empty((2, 0, 4)))
        with self.assertRaises(ValueError):
            ska.analyze_key_deltas(b2, {"bad": np.array([[math.nan, 0.0, 0.0], [1.0, 0.0, 0.0]])})


class PresetTests(unittest.TestCase):
    def test_preset_roundtrip_and_diff(self):
        raw = ska.serialize_preset("Happy Smile", {"eyeBlinkLeft": 0.25, "あ": 0.8}, {"eyeBlinkLeft": False, "あ": True})
        parsed = ska.parse_preset(raw)
        self.assertEqual(parsed["schema"], ska.PRESET_SCHEMA)
        self.assertEqual(parsed["name"], "Happy Smile")
        self.assertEqual(parsed["values"], {"eyeBlinkLeft": 0.25, "あ": 0.8})
        self.assertEqual(parsed["mutes"], {"eyeBlinkLeft": False, "あ": True})
        diff = ska.diff_preset(parsed, {"eyeBlinkLeft": 0.25, "jawOpen": 0.1}, {"eyeBlinkLeft": False})
        self.assertEqual(diff["unchanged_count"], 1)
        self.assertEqual(diff["missing_keys"], ["あ"])
        self.assertEqual(diff["changed_values"], {})

    def test_preset_rejects_malformed_and_nonfinite(self):
        for bad in (
            "not json",
            json.dumps({"schema": "wrong.v1", "name": "x", "values": {}}),
            json.dumps({"schema": ska.PRESET_SCHEMA, "name": "x", "values": {}, "exec": "evil"}),
            {"schema": ska.PRESET_SCHEMA, "name": "x", "values": {"k": math.nan}},
            {"schema": ska.PRESET_SCHEMA, "name": "x", "values": {"k": math.inf}},
            {"schema": ska.PRESET_SCHEMA, "name": "x", "values": {"k": True}},
            {"schema": ska.PRESET_SCHEMA, "name": "x", "values": {"k": 99.0}},
            {"schema": ska.PRESET_SCHEMA, "name": "x", "values": {"k": 0.5}, "mutes": {"k": 1}},
            {"schema": ska.PRESET_SCHEMA, "name": "x", "values": {"bad\nkey": 0.5}},
            {"schema": ska.PRESET_SCHEMA, "name": "x", "values": {f"k{i}": 0.1 for i in range(513)}},
            '{"schema": "%s", "name": "x", "values": {"k": %s}}' % (ska.PRESET_SCHEMA, "9" * 400),
            "[" * 1500 + "]" * 1500,
            '{"schema": "%s", "name": "x", "values": {"k": 0.1, "k": 0.9}}' % ska.PRESET_SCHEMA,
            '{"schema": "%s", "name": "x", "values": {"k": NaN}}' % ska.PRESET_SCHEMA,
            {"schema": ska.PRESET_SCHEMA, "name": "x", "values": {"bad\ud800key": 0.5}},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                ska.parse_preset(bad)


class SchemaAndCatalogTests(unittest.TestCase):
    def test_deferred_placement_and_zero_lean_growth(self):
        for kind in shape_key_spec.KINDS:
            self.assertNotIn(kind, plan_schema.PLAN_CORE_ACTIONS)
            self.assertNotIn(kind, plan_schema.CLAUDE_CORE_ACTIONS)
            self.assertIn(kind, plan_schema.DEFERRED_ACTIONS)
        self.assertIn("shape_key_audit", CHECK_KINDS)
        self.assertIn("shape_key_audit", plan_schema.DEFERRED_CHECKS)
        looked = plan_schema.lookup("ACTIONS", sorted(shape_key_spec.KINDS))
        self.assertEqual(len(looked["actions"]), 3)
        self.assertNotIn("unknown_names", looked)
        chk = plan_schema.lookup("CHECKS", ["shape_key_audit"])
        self.assertEqual(len(chk["checks"]), 1)
        lean_bytes = len(json.dumps(native_plan_schema(lean=True), separators=(",", ":"), ensure_ascii=False).encode())
        # 2,618 base + 23 B deferred angelo_rig_hand_grab + 23 B deferred angelo_engine_export
        # + 21 B deferred angelo_coach_guide = 2,685 B (still <= 2,800 B LEAN_PLAN_BUDGET_BYTES).
        self.assertLessEqual(lean_bytes, 2800)
        self.assertEqual(lean_bytes, 2685)

    def test_sync_cleanup_batch_and_audit_validation(self):
        op_sync = validate_operation({
            "kind": "shape_key_sync", "target": OBJ_A,
            "parameters": {"targets": [{"object": OBJ_B}, "$shirt"], "match_mode": "CASE_INSENSITIVE",
                           "categories": ["ARKIT", "BODY"]},
        })
        self.assertEqual(op_sync["parameters"]["targets"], [OBJ_B, "$shirt"])
        self.assertEqual(affected_references(op_sync), (OBJ_A, OBJ_B, "$shirt"))
        self.assertEqual(written_references(op_sync), (OBJ_B, "$shirt"))

        # Program validation: source in read_set ONLY, target in write_set!
        prog = validate_program("angelo_scene_program", {
            "mode": "APPLY",
            "read_set": [{"handle": OBJ_A, "revision": REV_A}],
            "write_set": [{"handle": OBJ_B, "revision": REV_B}],
            "operations": [{"kind": "shape_key_sync", "target": OBJ_A, "parameters": {"targets": [OBJ_B]}}],
            "expected_checks": [{"kind": "shape_key_audit", "target": OBJ_A, "compare_targets": [OBJ_B],
                                 "require_synced": True}],
        })
        self.assertEqual(len(prog["operations"]), 1)

        # Self-target and bad combos refused
        for bad_op in (
            {"kind": "shape_key_sync", "target": OBJ_A, "parameters": {"targets": [OBJ_A]}},
            {"kind": "shape_key_sync", "target": OBJ_A, "parameters": {"targets": [OBJ_B], "all_drivers": True}},
            {"kind": "shape_key_cleanup", "target": OBJ_A, "parameters": {
                "remove_empty": False, "remove_duplicates": False, "remove_broken_drivers": False, "reset_values": False}},
            {"kind": "shape_key_batch", "target": OBJ_A, "parameters": {"mode": "SET_VALUES"}},
            {"kind": "shape_key_batch", "target": OBJ_A, "parameters": {"mode": "ZERO", "values": {"a": 0.5}}},
            {"kind": "shape_key_batch", "target": OBJ_A, "parameters": {"mode": "MUTE", "frame": 10}},
            {"kind": "shape_key_batch", "target": OBJ_A, "parameters": {"mode": "ZERO", "sync_targets": [OBJ_A]}},
            {"kind": "shape_key_batch", "target": OBJ_A, "parameters": {"mode": "SORT_BY_CATEGORY", "sync_targets": [OBJ_B]}},
            {"kind": "shape_key_batch", "target": OBJ_A, "parameters": {"mode": "SORT_BY_CATEGORY", "categories": ["ARKIT"]}},
            {"kind": "shape_key_batch", "target": OBJ_A, "parameters": {"mode": "SORT_BY_CATEGORY", "query": "blink"}},
        ):
            with self.subTest(bad_op=bad_op), self.assertRaises(ValueError):
                validate_operation(bad_op)

        chk = validate_check({"kind": "shape_key_audit", "target": OBJ_A,
                              "compare_targets": [{"object": OBJ_B}, OBJ_C], "max_empty": 0, "require_synced": True})
        self.assertEqual(check_references(chk), (OBJ_A, OBJ_B, OBJ_C))
        for bad_chk in (
            {"kind": "shape_key_audit", "target": OBJ_A, "compare_targets": [OBJ_A]},
            {"kind": "shape_key_audit", "target": OBJ_A, "require_synced": True},
        ):
            with self.subTest(bad_chk=bad_chk), self.assertRaises(ValueError):
                validate_check(bad_chk)

    def test_derived_checks_drop_written_shape_keys_only(self):
        from angelo_agent import derived_checks
        ops = [
            validate_operation({"kind": "shape_key_add", "target": OBJ_A, "parameters": {"name": "Smile", "value": 0.4}}),
            validate_operation({"kind": "shape_key_add", "target": OBJ_B, "parameters": {"name": "Smile", "value": 0.0}}),
            validate_operation({"kind": "shape_key_sync", "target": OBJ_A, "parameters": {"targets": [OBJ_B]}}),
        ]
        checks = derived_checks.derive_checks(ops)
        self.assertEqual([c["target"] for c in checks], [OBJ_A])
        ops_clean = [
            validate_operation({"kind": "shape_key_add", "target": OBJ_A, "parameters": {"name": "Tmp", "value": 0.2}}),
            validate_operation({"kind": "shape_key_cleanup", "target": OBJ_A, "parameters": {"remove_empty": True}}),
        ]
        self.assertEqual(derived_checks.derive_checks(ops_clean), [])
        ops_batch = [
            validate_operation({"kind": "shape_key_add", "target": OBJ_A, "parameters": {"name": "Tmp", "value": 0.2}}),
            validate_operation({"kind": "shape_key_batch", "target": OBJ_A, "parameters": {"mode": "ZERO"}}),
        ]
        self.assertEqual(derived_checks.derive_checks(ops_batch), [])

        # Batch sync_targets MUST drop earlier shape_key checks on those targets!
        ops_mirror = [
            validate_operation({"kind": "shape_key_value", "target": OBJ_B, "parameters": {"name": "Smile", "value": 0.3}}),
            validate_operation({"kind": "shape_key_batch", "target": OBJ_A,
                                "parameters": {"mode": "ZERO", "sync_targets": [OBJ_B]}}),
        ]
        self.assertEqual(derived_checks.derive_checks(ops_mirror), [])

        # Non-keying batch mode preserves unrelated keyframe checks; keying batch follows exact paths!
        ops_mute_keeps_kf = [
            validate_operation({"kind": "property_keyframe", "target": OBJ_A,
                                "parameters": {"frame": 1, "values": {"pass_index": 2}}}),
            validate_operation({"kind": "shape_key_batch", "target": OBJ_A, "parameters": {"mode": "MUTE"}}),
        ]
        self.assertTrue(any(c["kind"] == "keyframes" for c in derived_checks.derive_checks(ops_mute_keeps_kf)))

        from angelo_agent import kept_values
        prog_batch_keyed = validate_program("angelo_scene_program", {
            "mode": "APPLY",
            "read_set": [],
            "write_set": [{"handle": OBJ_A, "revision": REV_A}],
            "operations": [{"kind": "shape_key_batch", "target": OBJ_A,
                            "parameters": {"mode": "SET_VALUES", "values": {"Smile": 0.5}, "frame": 12}}],
        })
        followed = kept_values.follow(prog_batch_keyed)
        self.assertEqual(followed.get(OBJ_A), ['data.shape_keys.key_blocks["Smile"].value'])


class ShapeKeyPresetSharedReplaceTests(unittest.TestCase):
    def _fake_obj(self, value=0.4, mute=False):
        from types import SimpleNamespace

        class _KeyBlocks(list):
            def get(self, name):
                return next((b for b in self if b.name == name), None)

        basis = SimpleNamespace(name="Basis", value=0.0, mute=False, slider_min=0.0, slider_max=1.0, lock_shape=False)
        smile = SimpleNamespace(name="Smile", value=value, mute=mute, slider_min=0.0, slider_max=1.0, lock_shape=False)
        blocks = _KeyBlocks([basis, smile])
        key = SimpleNamespace(use_relative=True, key_blocks=blocks, animation_data=None)
        return SimpleNamespace(type="MESH", name="Head", data=SimpleNamespace(shape_keys=key)), smile

    def _with_audit(self, callback):
        import contextlib
        import importlib
        from types import SimpleNamespace
        from unittest.mock import patch
        import angelo_agent
        fake_bpy = SimpleNamespace(path=SimpleNamespace(abspath=lambda p: p))
        before_modules = set(sys.modules)
        before_attrs = set(vars(angelo_agent))
        try:
            with patch.dict(sys.modules, {"bpy": fake_bpy}):
                mod = importlib.import_module("angelo_agent.shape_key_audit")
                return callback(mod, fake_bpy)
        finally:
            for name in set(vars(angelo_agent)) - before_attrs:
                if f"angelo_agent.{name}" not in sys.modules:
                    with contextlib.suppress(AttributeError):
                        delattr(angelo_agent, name)
            for name in set(sys.modules) - before_modules:
                sys.modules.pop(name, None)

    def test_preset_save_lands_while_reader_holds_handle_and_reader_sees_old_bytes(self):
        obj_old, _ = self._fake_obj(value=0.25, mute=False)
        obj_new, _ = self._fake_obj(value=0.85, mute=True)
        obj_read, smile_read = self._fake_obj(value=0.0, mute=False)

        def _run(mod, fake_bpy):
            folder = tempfile.TemporaryDirectory()
            self.addCleanup(folder.cleanup)
            sharing = ntfs_sharing.Sharing(self)   # After folder: handles released before folder cleanup.
            preset_path = Path(folder.name) / "face.json"
            saved_during_read = []
            with patch.object(mod, "bpy", fake_bpy), \
                    patch.object(mod.owned_paths, "require_writable", side_effect=lambda p: p):
                initial = mod.save_preset_file(obj_old, str(preset_path), name="Old")
                self.assertEqual(initial["keys"], 1)
                sharing.while_open(
                    preset_path,
                    lambda: saved_during_read.append(mod.save_preset_file(obj_new, str(preset_path), name="New")),
                )
                loaded = mod.load_preset_file(obj_read, str(preset_path))
                self.assertEqual(sharing.action_errors, [], "save_preset_file was refused while load_preset_file read")
                self.assertEqual(sharing.refusals, [], "delete-sharing read must not trigger sharing violations")
                self.assertEqual(len(saved_during_read), 1, "load_preset_file never opened the preset")
                self.assertEqual(saved_during_read[0]["name"], "New")
                # Reader held the old handle and must observe the old bytes.
                self.assertEqual(loaded["name"], "Old")
                self.assertEqual(loaded["applied"], 1)
                self.assertAlmostEqual(smile_read.value, 0.25)
                self.assertFalse(smile_read.mute)
                # Next load sees the replacement that landed while the old handle was open.
                reloaded = mod.load_preset_file(obj_read, str(preset_path))
                self.assertEqual(reloaded["name"], "New")
                self.assertAlmostEqual(smile_read.value, 0.85)
                self.assertTrue(smile_read.mute)

        self._with_audit(_run)

    def test_preset_refused_replace_cleans_temp_and_oversize_uses_bounded_read(self):
        obj, _ = self._fake_obj(value=0.25)

        def _run(mod, fake_bpy):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                target = root / "held.json"
                target.write_text("{}", encoding="utf-8")
                with patch.object(mod, "bpy", fake_bpy), \
                        patch.object(mod.owned_paths, "require_writable", side_effect=lambda p: p), \
                        patch.object(mod.shared_replace, "replace",
                                     side_effect=mod.shared_replace.Refused("held by reader")):
                    with self.assertRaises(mod.shared_replace.Refused):
                        mod.save_preset_file(obj, str(target))
                leftovers = [p for p in root.iterdir() if p.name.startswith("angelo_preset_")]
                self.assertEqual(leftovers, [], "failed shared_replace.replace must unlink temp file")

                # Construct an otherwise valid JSON preset padded with legal trailing whitespace past MAX_PRESET_BYTES.
                valid_json = ska.serialize_preset("ValidOversize", {"Smile": 0.5}).encode("utf-8")
                oversize_bytes = valid_json + b" " * (mod.analyze.MAX_PRESET_BYTES + 16 - len(valid_json))
                self.assertEqual(json.loads(oversize_bytes.decode("utf-8"))["name"], "ValidOversize")
                oversize = root / "huge.json"
                oversize.write_bytes(oversize_bytes)

                read_sizes = []
                real_open = mod.shared_replace.open_file

                class _TrackedHandle:
                    def __init__(self, inner):
                        self._inner = inner

                    def __enter__(self):
                        return self

                    def __exit__(self, *exc):
                        return self._inner.__exit__(*exc)

                    def fileno(self):
                        return self._inner.fileno()

                    def read(self, size=-1):
                        read_sizes.append(size)
                        return self._inner.read(size)

                with patch.object(mod, "bpy", fake_bpy), \
                        patch.object(mod.shared_replace, "open_file",
                                     side_effect=lambda p, *a, **kw: _TrackedHandle(real_open(p, *a, **kw))), \
                        patch.object(mod.analyze, "parse_preset",
                                     side_effect=AssertionError("parser must not run for oversize file")):
                    with self.assertRaisesRegex(ValueError, "maximum size"):
                        mod.load_preset_file(obj, str(oversize))
                self.assertEqual(read_sizes, [mod.analyze.MAX_PRESET_BYTES + 1])

        self._with_audit(_run)

    def test_preset_rejects_symlink_on_save_and_load(self):
        obj, _ = self._fake_obj(value=0.25)

        def _run(mod, fake_bpy):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                target = root / "target.json"
                target.write_text(ska.serialize_preset("Orig", {"Smile": 0.3}), encoding="utf-8")
                link = root / "link.json"
                try:
                    link.symlink_to(target)
                except OSError as error:   # Ordinary Windows account without Developer Mode / symlink privilege.
                    self.skipTest(environment_skip("symbolic links cannot be created here: %s" % error))
                with patch.object(mod, "bpy", fake_bpy), \
                        patch.object(mod.owned_paths, "require_writable", side_effect=lambda p: p):
                    with self.assertRaisesRegex(ValueError, "symbolic link"):
                        mod.save_preset_file(obj, str(link))
                    with self.assertRaisesRegex(ValueError, "symbolic link"):
                        mod.load_preset_file(obj, str(link))

        self._with_audit(_run)

    def test_preset_load_uses_native_shared_read_on_windows_when_ctypes_is_confined(self):
        obj, smile = self._fake_obj(value=0.0, mute=False)

        def _run(mod, fake_bpy):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                allowed = root / "allowed.json"
                allowed.write_text(ska.serialize_preset("Confined", {"Smile": 0.65}, {"Smile": True}), encoding="utf-8")
                private_dir = root / "private"
                private_dir.mkdir()
                private = private_dir / "secret.json"
                private.write_text(ska.serialize_preset("Secret", {"Smile": 0.99}), encoding="utf-8")

                native_calls = []

                def _fake_open_shared_read(path, reparse_point=False):
                    native_calls.append((Path(path), bool(reparse_point)))
                    if Path(path).resolve().is_relative_to(private_dir.resolve()):
                        raise PermissionError("private root refused by confinement")
                    return os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0))

                fake_native_bpy = types.ModuleType("_bpy")
                fake_native_bpy._angelo_guard = types.SimpleNamespace(open_shared_read=_fake_open_shared_read)
                from angelo_agent import session_journal
                with patch.object(mod, "bpy", fake_bpy), \
                        patch.object(mod.shared_replace, "_WINDOWS", True), \
                        patch.object(mod.shared_replace, "_native_bpy", fake_native_bpy), \
                        patch.object(session_journal, "_win32",
                                     side_effect=PermissionError("ctypes refused while confined")):
                    loaded = mod.load_preset_file(obj, str(allowed))
                    self.assertEqual(loaded["name"], "Confined")
                    self.assertAlmostEqual(smile.value, 0.65)
                    self.assertTrue(smile.mute)
                    with self.assertRaisesRegex(ValueError, "private root refused"):
                        mod.load_preset_file(obj, str(private))
                    self.assertAlmostEqual(smile.value, 0.65)
                self.assertEqual(native_calls, [(allowed, False), (private, False)])

        self._with_audit(_run)

    def test_preset_save_uses_native_replace_shared_on_windows_when_ctypes_is_confined(self):
        obj, _ = self._fake_obj(value=0.72, mute=True)

        def _run(mod, fake_bpy):
            class _FakeScriptConfined(PermissionError):
                def __init__(self, reason, what=""):
                    super().__init__("%s (%s)" % (reason, what))
                    self.reason = reason
                    self.what = what

            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                workspace = root / "workspace"
                workspace.mkdir()
                allowed = workspace / "saved.json"
                private_dir = root / "private"
                private_dir.mkdir()
                private = private_dir / "secret.json"
                private.write_text('{"untouched": true}', encoding="utf-8")

                native_calls = []

                def _fake_replace_shared(source, target):
                    native_calls.append((Path(source), Path(target)))
                    if Path(target).resolve().is_relative_to(private_dir.resolve()):
                        raise _FakeScriptConfined("private", str(target))
                    os.replace(source, target)
                    return mod.shared_replace.win32_replace.POSIX

                fake_native_bpy = types.ModuleType("_bpy")
                fake_native_bpy._angelo_guard = types.SimpleNamespace(
                    ScriptConfined=_FakeScriptConfined,
                    replace_shared=_fake_replace_shared,
                )
                with patch.object(mod, "bpy", fake_bpy), \
                        patch.object(mod.owned_paths, "require_writable", side_effect=lambda p: p), \
                        patch.object(mod.shared_replace, "_WINDOWS", True), \
                        patch.object(mod.shared_replace, "_native_bpy", fake_native_bpy), \
                        patch.object(mod.shared_replace.time, "sleep",
                                     side_effect=AssertionError("must not sleep on confinement refusal")), \
                        patch.object(mod.shared_replace.win32_replace, "replace",
                                     side_effect=PermissionError("ctypes refused while confined")), \
                        patch.object(mod.shared_replace.win32_replace, "last", None):
                    saved = mod.save_preset_file(obj, str(allowed), name="ConfinedSaved")
                    self.assertEqual(saved["name"], "ConfinedSaved")
                    self.assertEqual(mod.shared_replace.win32_replace.last, mod.shared_replace.win32_replace.POSIX)
                    parsed = ska.parse_preset(allowed.read_bytes())
                    self.assertEqual(parsed["name"], "ConfinedSaved")
                    self.assertAlmostEqual(parsed["values"]["Smile"], 0.72)
                    self.assertTrue(parsed["mutes"]["Smile"])
                    self.assertEqual([p for p in workspace.iterdir() if p.name.startswith("angelo_preset_")], [])

                    with self.assertRaises(_FakeScriptConfined) as raised:
                        mod.save_preset_file(obj, str(private), name="Blocked")
                    self.assertEqual(raised.exception.reason, "private")
                    self.assertEqual(private.read_text(encoding="utf-8"), '{"untouched": true}')
                    self.assertEqual([p for p in private_dir.iterdir() if p.name.startswith("angelo_preset_")], [])
                self.assertEqual([dst for _, dst in native_calls], [allowed, private])

        self._with_audit(_run)


if __name__ == "__main__":
    unittest.main()
