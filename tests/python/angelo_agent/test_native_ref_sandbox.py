# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests for Reference & Fold Sandbox (Pillar 22): NO_NUMPY_OK, schemas, math & card UI."""

import suite_isolation  # noqa: F401  First: never sees a real provider login.

import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import (  # noqa: E402
    action_catalog,
    agent_catalog_ux,
    card_kit as kit,
    hand_rig,
    ref_hand_math as hand_math,
    ref_mannequin_math as man_math,
    ref_sandbox_card as card_mod,
    ref_sandbox_presets as presets,
    ref_sandbox_spec as spec,
    ui_text,
)
from test_native_cloth_refit import VIEW  # noqa: E402


class _FakeSource:
    def __init__(self, snap=None):
        self._snap = snap or card_mod.Snapshot(
            body_name="Angelo_Ref_Mannequin",
            armature_name="Angelo_Ref_Mannequin_Rig",
            garment_name="Angelo_Ref_Shirt",
            hand_armature="Angelo_Ref_Hand_Rig",
            shading="DEFAULT",
            saved_folds=("Fold_01",),
        )
        self.calls = []

    def snapshot(self):
        return self._snap

    def apply(self, action, params, host=None):
        self.calls.append((action, dict(params)))
        return True, "done", f"OK:{action}", ""


class _FakeHost:
    def __init__(self):
        self.redraws = 0
        self.closed = None

    def redraw(self):
        self.redraws += 1

    def close(self, reason="done"):
        self.closed = reason


class RefSandboxHostTests(unittest.TestCase):
    def test_no_numpy_ok_isolation(self):
        code = (
            "import sys\n"
            "class _Block:\n"
            "    def find_spec(self, name, path=None, target=None):\n"
            "        if name == 'numpy' or name.startswith('numpy.') or name == 'bpy':\n"
            "            raise ImportError('blocked ' + name)\n"
            "sys.meta_path.insert(0, _Block())\n"
            f"sys.path.insert(0, {str(ROOT / 'scripts/addons_core')!r})\n"
            "from angelo_agent import ref_sandbox_spec, ref_sandbox_presets, ref_sandbox_card\n"
            "assert len(ref_sandbox_presets.HAND_POSE_PRESETS) == 16\n"
            "assert len(ref_sandbox_presets.BODY_POSE_PRESETS) == 11\n"
            "assert ref_sandbox_card.KIND == 'ref_sandbox'\n"
            "print('NO_NUMPY_OK')\n"
        )
        res = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
        self.assertEqual(res.returncode, 0, msg=res.stderr)
        self.assertIn("NO_NUMPY_OK", res.stdout)

    def test_schemas_validation_and_cross_field_refusals(self):
        obj_h = "obj:" + "a" * 32 + ":0"
        ops = [
            {"kind": "ref_sandbox_stage", "target": None, "parameters": {
                "alias": "ref1", "subject": "TOPS", "garment": "SHIRT", "body_pose": "ARM_UP", "shading": "NOTAN",
            }},
            {"kind": "ref_sandbox_stage", "target": None, "parameters": {
                "alias": "ref2", "subject": "HANDS", "hand_mode": "BOTH_HANDS", "hand_style": "PLANAR", "hand_pose": "VICTORY",
            }},
            {"kind": "ref_sandbox_pose", "target": obj_h, "parameters": {
                "subject": "BOTTOMS", "body_pose": "SQUAT", "wind_speed": 0.6, "wind_dir": "LEFT", "save_fold_name": "SquatWind",
            }},
            {"kind": "ref_sandbox_look", "target": obj_h, "parameters": {
                "shading": "LINE_ART", "line_width_mm": 1.4, "lighting": "REMBRANDT", "camera_view": "FRONT",
            }},
        ]
        for op in ops:
            out = action_catalog.validate_operation(op)
            self.assertEqual(out["kind"], op["kind"])

        # Cross-field refusals: mismatched garment for subject & simultaneous save+load fold.
        with self.assertRaises(ValueError):
            action_catalog.validate_operation({
                "kind": "ref_sandbox_stage", "target": None,
                "parameters": {"alias": "bad", "subject": "TOPS", "garment": "PLEATED_SKIRT"},
            })
        with self.assertRaises(ValueError):
            action_catalog.validate_operation({
                "kind": "ref_sandbox_pose", "target": obj_h,
                "parameters": {"subject": "TOPS", "save_fold_name": "A", "load_fold_name": "B"},
            })

        # Semantic alias discovery.
        for alias in ("handref", "hand_pose", "clothing_folds", "notan", "line_art"):
            found = agent_catalog_ux.search_action_catalog(alias)
            kinds = [r["kind"] for r in found["matches"]]
            self.assertTrue(any(k.startswith("ref_sandbox_") for k in kinds), f"alias {alias} missed: {kinds}")

    def test_mannequin_mesh_skeleton_weights_and_macro_physics(self):
        for cut in ("MENS", "WOMENS"):
            for mode in ("TOPS", "BOTTOMS", "FULL"):
                d = man_math.build_mannequin_data(cut=cut, mode=mode, include_floor_disc=(mode == "BOTTOMS"))
                self.assertGreater(len(d["verts"]), 250)
                self.assertGreater(len(d["faces"]), 250)
                self.assertTrue(np.all(np.isfinite(d["verts"])))
                self.assertEqual(len(d["weights"]), len(d["verts"]))
                for bw in d["weights"]:
                    self.assertLessEqual(len(bw), 4)
                    self.assertAlmostEqual(sum(bw.values()), 1.0, places=5)
                bnames = {b[0] for b in d["bones"]}
                self.assertTrue({"Hips", "Spine", "Chest", "UpperArm.L", "UpperArm.R", "Thigh.L", "Shin.R"} <= bnames)
                self.assertEqual(d["floor_disc"] is not None, mode == "BOTTOMS")

        soft = man_math.map_fabric_macros(0.0, 0.0)
        crisp = man_math.map_fabric_macros(1.0, 1.0)
        self.assertGreater(crisp["stretch_mult"], soft["stretch_mult"])
        self.assertGreater(crisp["bend_nonlinear"], soft["bend_nonlinear"])
        self.assertEqual(man_math.wind_vector_for_dir("FRONT", 0.0), (0.0, 0.0, 0.0))
        wf = man_math.wind_vector_for_dir("FRONT", 0.8)
        self.assertGreater(wf[1], 5.0)
        self.assertEqual(len(man_math.compute_active_button_pairs([(0, 1), (2, 3), (4, 5)], unbutton_top=2)), 1)
        dense_pairs = [(i, i + 100) for i in range(21)]
        self.assertEqual(len(man_math.compute_active_button_pairs(dense_pairs, unbutton_top=0)), 21)
        self.assertEqual(len(man_math.compute_active_button_pairs(dense_pairs, unbutton_top=3)), 12)
        self.assertEqual(len(man_math.compute_active_button_pairs(dense_pairs, unbutton_top=7)), 0)

    def test_reference_hand_styles_and_all_16_poses_clamped(self):
        for style in ("REALISTIC", "BJD", "PLANAR"):
            for side in ("RIGHT", "LEFT"):
                hd = hand_math.build_reference_hand_data(side=side, style=style)
                self.assertGreater(len(hd["verts"]), 100)
                self.assertEqual(len(hd["faces"]), len(hd["mat_indices"]))
                self.assertEqual(len(hd["weights"]), len(hd["verts"]))
                self.assertEqual(len(hd["bones"]), 17)
                self.assertTrue(np.all(np.isfinite(hd["verts"])))
                if style == "PLANAR":
                    self.assertEqual(set(hd["mat_indices"]), {0, 1, 2, 3})

        for pose_key in presets.HAND_POSE_KEYS:
            resolved = hand_math.resolve_hand_preset_angles(pose_key)
            self.assertEqual(set(resolved.keys()), set(spec.HAND_FINGERS))
            for digit, jlist in resolved.items():
                self.assertEqual(len(jlist), 3)
                for ji, ang in enumerate(jlist):
                    off = hand_rig.outside(ang, hand_rig.DEFAULT_LIMITS[digit][ji])
                    self.assertEqual(off, {}, f"{pose_key} {digit}[{ji}] exceeded limits: {off}")

        # Finger override + DIP coupling check.
        ov = hand_math.resolve_hand_preset_angles("FLAT", finger_overrides=[{"finger": "index", "joint": "PIP", "flex": 90.0}])
        self.assertAlmostEqual(ov["index"][1][0], 90.0, places=3)
        self.assertGreater(ov["index"][2][0], 50.0)

    def test_wind_scaling_and_both_hands_mirror_symmetry(self):
        # Verify scaled aerodynamic wind vector & updraft across directions.
        wl = man_math.wind_vector_for_dir("LEFT", 0.70)
        wr = man_math.wind_vector_for_dir("RIGHT", 0.70)
        self.assertLess(wl[0], -40.0)
        self.assertGreater(wr[0], 40.0)
        self.assertAlmostEqual(wl[0], -wr[0], places=3)
        self.assertGreater(wl[2], 5.0)
        # Verify exact X-mirror symmetry of RIGHT and LEFT procedural hand skeletons with signed twist!
        hr = hand_math.build_reference_hand_data(side="RIGHT", style="PLANAR", offset_x=-0.105)
        hl = hand_math.build_reference_hand_data(side="LEFT", style="PLANAR", offset_x=0.105)
        b_all = hr["bones"] + hl["bones"]
        idx = {b[0]: i for i, b in enumerate(b_all)}
        parents = [idx[b[3]] if b[3] else -1 for b in b_all]
        rests, tails = [], []
        for _bn, h, t, _p in b_all:
            hv, tv = np.asarray(h, dtype=np.float64), np.asarray(t, dtype=np.float64)
            y = tv - hv
            y /= max(float(np.linalg.norm(y)), 1e-8)
            ref = np.array([1.0, 0.0, 0.0]) if abs(y[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
            z = np.cross(ref, y); z /= np.linalg.norm(z)
            x = np.cross(y, z)
            m = np.eye(4, dtype=np.float64)
            m[:3, 0], m[:3, 1], m[:3, 2], m[:3, 3] = x, y, z, hv
            rests.append(m); tails.append(tv)
        ident = [np.eye(4, dtype=np.float64) for _ in b_all]
        skel = hand_rig.Skeleton([b[0] for b in b_all], parents, rests, tails, ident, rests, [True] * len(b_all))
        hands = hand_rig.find_hands(skel)
        self.assertEqual(len(hands), 2)
        hand_rig.set_palm_normals(hands, {h.name: np.array([0.0, -1.0, 0.0]) for h in hands})
        for pkey in ("CUP_GRIP", "VICTORY", "FIST", "PINCH"):
            angs = hand_math.resolve_hand_preset_angles(pkey)
            tips = {}
            for h in hands:
                frames = hand_rig.joint_frames(h)
                rels = {}
                for dig in h.digits:
                    for ji, bidx in enumerate(dig.joints):
                        fl, sp, tw = angs[dig.role][ji]
                        rels[bidx] = hand_rig.joint_rotation(frames[bidx], fl, sp, tw * frames[bidx].sign)
                bases = {}
                posed = hand_rig.forward_kinematics(skel, h.bone, rels, bases)
                tips[h.name] = {
                    dig.role: (posed[dig.joints[-1]] @ (np.linalg.inv(skel.rest[dig.joints[-1]]) @ np.append(skel.tails[dig.joints[-1]], 1.0)))[:3]
                    for dig in h.digits
                }
            for role in spec.HAND_FINGERS:
                tr, tl = tips["Hand.R"][role], tips["Hand.L"][role]
                err = float(np.linalg.norm(np.array([-tr[0], tr[1], tr[2]]) - tl))
                self.assertLess(err, 1e-4, f"{pkey} {role} mirror error {err}")

    def test_card_layout_ltr_rtl_and_actions(self):
        src = _FakeSource()
        host = _FakeHost()
        card = card_mod.RefSandboxCard(src)

        for rtl in (False, True):
            with mock.patch.object(ui_text, "is_rtl", return_value=rtl):
                for subj in ("TOPS", "BOTTOMS", "HANDS"):
                    card.act("subject", subj, host)
                    lay = card.layout(VIEW, 1280, 800, 1.0, kit.UiState())
                    self.assertLessEqual(lay.card[3], 625.0, f"{subj} default card too tall: {lay.card[3]}")   # Kit rhythm (4.1.0).
                    self.assertGreater(lay.card[2], 200.0)
                    self.assertIn("stage", lay.hit_actions())

        # Toggle sections, live sliders, custom garment & direct limb actions cleanly.
        card.act("subject", "TOPS", host)
        card.act("sec_limb", None, host)
        card.act("slider_inc", "limb_front", host)
        self.assertGreater(card.limb_front, 0.0)
        card.act("sec_fabric", None, host)
        card.act("slider_inc", "stiffness", host)
        self.assertGreater(card.stiffness, 0.5)
        card.act("stage", None, host)
        # Re-layout with active status notice (regression check: notice kind must be valid in NOTICE_KINDS).
        lay_after = card.layout(VIEW, 1280, 1200, 1.0, kit.UiState())   # Both drawers + notice open (scrolls at 800).
        self.assertIn("upload_garment", lay_after.hit_actions())
        self.assertIn("use_selected", lay_after.hit_actions())
        card.act("save_fold", None, host)
        card.act("sec_look", None, host)
        card.act("shading", "NOTAN", host)  # Immediately dispatches apply_look!
        card.act("view_preset", "FRONT", host)
        dispatched = [c[0] for c in src.calls]
        self.assertEqual(dispatched, ["limb_pose", "apply_pose", "stage", "save_fold", "apply_look", "view_preset"])

        # Hand finger overrides stay inactive on presets until user edits finger sliders.
        card.act("subject", "HANDS", host)
        self.assertFalse(card._payload()["finger_override_active"])
        card.act("hand_pose", "VICTORY", host)
        self.assertFalse(card._payload()["finger_override_active"])
        card.act("slider_inc", "finger_flex", host)
        self.assertTrue(card._payload()["finger_override_active"])
        card.act("hand_pose", "FIST", host)
        self.assertFalse(card._payload()["finger_override_active"])

        # Fold/expand & done close.
        card.act("collapse", None, host)
        self.assertTrue(card.fold.folded)
        card.act("expand", None, host)
        self.assertFalse(card.fold.folded)
        card.act("done", None, host)
        self.assertEqual(host.closed, "done")


if __name__ == "__main__":
    unittest.main()
