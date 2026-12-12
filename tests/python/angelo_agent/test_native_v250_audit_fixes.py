# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host regression tests for the v2.5.0 release audit fixes (policy, bridge, Takes, UX, guides)."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import (  # noqa: E402
    animator_pack_card,
    deformable_native_bridge,
    deformable_solver_core,
    deformable_solver_utils,
    feature_guide_v230,
    policy_deny_read,
    shelves_migrator_spec,
    takes_spec,
    team_view,
)


class V250AuditFixTests(unittest.TestCase):
    def test_org_policy_preserves_denied_read_folders_invalid_across_roundtrip(self):
        raw = {
            "orgId": "org_1",
            "deniedReadFoldersInvalid": True,
            "deniedReadFolders": [],
        }
        parsed = team_view.org_policy(raw)
        self.assertTrue(parsed.get("deniedReadFoldersInvalid"))
        roundtripped = team_view.org_policy(json.loads(json.dumps(parsed)))
        self.assertTrue(roundtripped.get("deniedReadFoldersInvalid"))

    def test_policy_deny_read_tracks_project_roots_across_open_workspace(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp) / "project"
            proj.mkdir()
            policy_deny_read.note_projects(str(proj))
            active = policy_deny_read._active_projects()
            self.assertTrue(any(Path(p).resolve() == proj.resolve() for p in active))

    def test_deformable_bridge_respects_confinement_without_latching_lib_tried(self):
        class FakeConfined(Exception):
            pass

        saved_cache = deformable_native_bridge._LIB_CACHE
        saved_tried = deformable_native_bridge._LIB_TRIED
        try:
            deformable_native_bridge._LIB_CACHE = None
            deformable_native_bridge._LIB_TRIED = False
            with mock.patch.object(deformable_native_bridge, "find_native_library", side_effect=FakeConfined("confined")):
                with mock.patch("angelo_agent.script_confinement.ScriptConfined", FakeConfined):
                    with self.assertRaises(FakeConfined):
                        deformable_native_bridge._load_library()
            self.assertFalse(deformable_native_bridge._LIB_TRIED)
        finally:
            deformable_native_bridge._LIB_CACHE = saved_cache
            deformable_native_bridge._LIB_TRIED = saved_tried

    def test_deformable_npz_rejects_oversized_zip_member(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "bomb.npz"
            with zipfile.ZipFile(p, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("big.npy", b"\x00" * (2 * 1024 * 1024))
            with mock.patch.object(deformable_solver_utils, "MAX_WEIGHTS_BYTES", 1024 * 64):
                with self.assertRaises(ValueError):
                    deformable_solver_utils.load_neural_step_weights(str(p), confined=False)

    def test_takes_unicode_suffix_reserved_stems_and_case_insensitive_batch_plan(self):
        self.assertEqual("日本語_Take", takes_spec.sanitize_output_suffix("日本語 Take"))
        reserved = takes_spec.sanitize_output_suffix("CON")
        self.assertNotEqual(reserved.upper(), "CON")
        reserved2 = takes_spec.sanitize_output_suffix("nul")
        self.assertNotEqual(reserved2.upper(), "NUL")
        store = takes_spec.default_store()
        store["order"] = ["Hero", "hero"]
        store["takes"]["Hero"] = takes_spec.build_take_record("Hero", marked=True, output_suffix="Hero")
        store["takes"]["hero"] = takes_spec.build_take_record("hero", marked=True, output_suffix="hero")
        plan = takes_spec.plan_batch_render(store, "shot")
        self.assertEqual(len(plan), 2)
        self.assertEqual(len({p["output_stem"].casefold() for p in plan}), 2)

    def test_animator_picker_headings_match_viewer_facing_right_left_columns(self):
        self.assertEqual("Right Arm / Left Arm", animator_pack_card.PICKER_GRP_ARMS)
        self.assertEqual("Right Leg / Left Leg", animator_pack_card.PICKER_GRP_LEGS)
        snap = animator_pack_card.Snapshot(
            armature_name="Rig",
            picker_bones=("Arm.L", "Arm.R"),
        )
        rows = animator_pack_card._spatial_picker_rows(snap)
        arm_rows = [bones for grp, bones in rows if grp == animator_pack_card.PICKER_GRP_ARMS]
        self.assertEqual(arm_rows, [["Arm.R", "Arm.L"]])

    def test_deformable_solver_reports_requested_backend_and_fallback_reason(self):
        import numpy as np
        verts = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]], dtype=np.float64)
        edges = np.array([[0, 1], [1, 2], [2, 0]], dtype=np.int32)
        tris = np.array([[0, 1, 2]], dtype=np.int32)
        with mock.patch.object(deformable_solver_core, "native_backend_info", return_value={"available": False}):
            sess = deformable_solver_core.DeformableSimSession(
                verts, tris, edges, compute_backend="METAL",
            )
        self.assertEqual(sess.requested_backend, "METAL")
        self.assertEqual(sess.active_backend, "NUMPY")
        self.assertEqual(sess.fallback_reason, "native_library_unavailable")

    def test_viewport_hud_nav_events_include_numpad_and_home(self):
        tree = ast.parse((ROOT / "scripts/addons_core/angelo_agent/viewport_hud.py").read_text(encoding="utf-8"))
        nav_vals = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "NAV_EVENTS" for t in node.targets):
                for sub in ast.walk(node.value):
                    if isinstance(sub, ast.Constant) and isinstance(sub.value, str):
                        nav_vals.add(sub.value)
        for ev in ("NUMPAD_2", "NUMPAD_4", "NUMPAD_6", "NUMPAD_8", "NUMPAD_9", "NUMPAD_PLUS", "NUMPAD_MINUS", "HOME", "ACCENT_GRAVE"):
            self.assertIn(ev, nav_vals)

    def test_migrator_search_finds_cross_dcc_terms(self):
        for q in ("quad draw", "make live", "freeze transformations", "dynamesh", "sewing"):
            self.assertTrue(shelves_migrator_spec.search_migrator_guide(q), f"Expected migrator hit for {q!r}")

    def test_garment_studio_guide_does_not_discourage_physics_or_wrinkles(self):
        gs = next(g for g in feature_guide_v230.V230_GUIDES if g.id == "garment_studio")
        self.assertNotIn("deformable_physics_sim", gs.instead_of)
        self.assertNotIn("wrinkle_tension_maps", gs.instead_of)


if __name__ == "__main__":
    unittest.main()
