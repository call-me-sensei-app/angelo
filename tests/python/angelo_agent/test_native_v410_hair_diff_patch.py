# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native pure-Python/NumPy verification suite for Entry #6 (Semantic cm² Diff, Per-Lock Blame & In-Place Patching)."""

import sys
import time
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts" / "addons_core"))

from angelo_agent import hair_lock_patch, hair_semantic_diff
from angelo_agent.studios.hair_salon import compiler as hsc, presets as hsp


def _lock_to_quad_triangles(points_xyz, widths_mm):
    """Build simple 2D-facing ribbon triangles from a lock centerline for fast pure-NumPy closed-loop tests."""
    pts = np.asarray(points_xyz, dtype=np.float64)
    ws = np.asarray(widths_mm, dtype=np.float64) * 0.001
    n = len(pts)
    verts = np.zeros((2 * n, 3), dtype=np.float64)
    for i in range(n):
        hw = 0.5 * float(ws[i])
        verts[2 * i] = pts[i] + np.array([-hw, 0.0, 0.0])
        verts[2 * i + 1] = pts[i] + np.array([hw, 0.0, 0.0])
    tris = []
    for i in range(n - 1):
        a, b, c, d = 2 * i, 2 * i + 1, 2 * (i + 1), 2 * (i + 1) + 1
        tris.append([a, b, d])
        tris.append([a, d, c])
    return verts, np.asarray(tris, dtype=np.int32)


class TestHairSemanticDiffAndPatch(unittest.TestCase):
    def test_3class_semantic_diff_and_honest_2class_fallback(self):
        # Synthetic 512x512 ID/class buffers (0.5 mm/px => 256x256 mm canvas; 1 px = 0.0025 cm²)
        H = W = 512
        lid = np.zeros((H, W), dtype=np.int32)
        cls = np.zeros((H, W), dtype=np.uint8)
        ref_cls = np.zeros((H, W), dtype=np.uint8)

        # Lock 1 (hair) shifted 20 px right vs reference -> creates both missing (left) & excess (right)
        lid[100:220, 140:200] = 1
        cls[100:220, 140:200] = hair_semantic_diff.CLASS_HAIR
        ref_cls[100:220, 120:180] = hair_semantic_diff.CLASS_HAIR

        # Lock 2 rendered as hair where reference says accessory -> wrong_class (Yellow)
        lid[260:320, 260:320] = 2
        cls[260:320, 260:320] = hair_semantic_diff.CLASS_HAIR
        ref_cls[260:320, 260:320] = hair_semantic_diff.CLASS_ACCESSORY

        t0 = time.perf_counter()
        diff3 = hair_semantic_diff.compute_semantic_cm2_diff_and_blame(
            lid, cls, ref_cls > 0, ref_class_buf=ref_cls,
            lock_id_map={1: "bang_L", 2: "ribbon_R"}, mm_per_px_x=0.5, mm_per_px_y=0.5,
        )
        dt_ms = (time.perf_counter() - t0) * 1000.0
        self.assertEqual(diff3["mode"], "3_CLASS")
        self.assertLess(dt_ms, 250.0, f"512x512 semantic diff took {dt_ms:.1f} ms")
        # 120 * 20 px * 0.0025 cm² = 6.0 cm² missing and 6.0 cm² excess; 60 * 60 * 0.0025 = 9.0 cm² wrong_class
        self.assertAlmostEqual(diff3["missing_cm2"], 6.0, places=3)
        self.assertAlmostEqual(diff3["excess_cm2"], 6.0, places=3)
        self.assertAlmostEqual(diff3["wrong_class_cm2"], 9.0, places=3)
        self.assertAlmostEqual(diff3["total_mismatch_cm2"], 21.0, places=3)
        by_id = {r["lock_id"]: r for r in diff3["per_lock_blame"]}
        self.assertEqual(by_id["ribbon_R"]["class"], "wrong_class")
        self.assertEqual(by_id["ribbon_R"]["suggested_shift_mm"], [0.0, 0.0])
        self.assertIn("bang_L", by_id)
        # Missing on left -> shift left (< 0)
        self.assertLess(by_id["bang_L"]["suggested_shift_mm"][0], -2.0)

        # Honest 2-class fallback when ref_class_buf is omitted
        diff2 = hair_semantic_diff.compute_semantic_cm2_diff_and_blame(
            lid, cls, ref_cls > 0, ref_class_buf=None,
            lock_id_map={1: "bang_L", 2: "ribbon_R"}, mm_per_px_x=0.5, mm_per_px_y=0.5,
        )
        self.assertEqual(diff2["mode"], "2_CLASS")
        self.assertEqual(diff2["wrong_class_cm2"], 0.0)
        self.assertAlmostEqual(diff2["total_mismatch_cm2"], 12.0, places=3)

        # Visual compositor emits valid RGBA with header
        base_img = np.full((H, W, 4), 220, dtype=np.uint8)
        overlay = hair_semantic_diff.compose_semantic_diff_overlay(base_img, diff3, add_header=True)
        self.assertEqual(overlay.shape, (H + hair_semantic_diff.HEADER_H, W, 4))

    def test_in_place_patch_and_closed_loop_cm2_convergence(self):
        # Compile a real multi-lock salon style, perturb 1 lock, then run closed-loop blame -> single-lock patch!
        hf = hsc.default_head_frame()
        comp = hsc.compile_salon_recipe(hsp.get_salon_preset("BRAIDED_PONYTAIL"), head=hf)
        target_spec = hsc.emit_stylized_hair_spec(comp, head_object="Head")
        all_locks = [lk for ly in target_spec["layers"] for lk in ly["locks"]]
        # Pick an outermost silhouette lock (max +X) and shift it OUTWARD so it creates visible silhouette error
        hero_lock = max(all_locks, key=lambda lk: float(np.mean([p[0] for p in lk["points_xyz"]])))
        hero_id = hero_lock["id"]
        untouched_ids = [lk["id"] for lk in all_locks if lk["id"] != hero_id]

        # Render ground-truth reference silhouette from target_spec
        bounds = (-0.25, 0.25, 1.15, 1.85)
        ref_meshes = [
            {"lock_id": lk["id"], "verts": v, "tris": t}
            for lk in all_locks
            for v, t in [_lock_to_quad_triangles(lk["points_xyz"], lk["widths_mm"])]
        ]
        _, ref_cls, _, _, mmx, mmy = hair_semantic_diff.rasterize_locks_ortho_id_depth(
            ref_meshes, width=256, height=256, view="FRONT", bounds_xy=bounds
        )

        # Perturb ONLY hero_id outward by +24 mm in X using our patcher
        cur_spec, dirty, _, _ = hair_lock_patch.patch_stylized_hair_spec(
            target_spec,
            [{"op": "update_lock", "lock_id": hero_id, "shift_mm": [24.0, 0.0], "pin_root": False}],
        )
        self.assertEqual(dirty, [hero_id])

        # Verify untouched locks are bit-for-bit identical!
        cur_by_id = {lk["id"]: lk for ly in cur_spec["layers"] for lk in ly["locks"]}
        tgt_by_id = {lk["id"]: lk for lk in all_locks}
        for uid in untouched_ids:
            self.assertEqual(cur_by_id[uid]["points_xyz"], tgt_by_id[uid]["points_xyz"])

        # Closed-loop agent convergence: measure cm² -> read blame -> patch ONLY blamed lock
        cm2_history = []
        for _step in range(5):
            cur_locks = [lk for ly in cur_spec["layers"] for lk in ly["locks"]]
            cur_meshes = [
                {"lock_id": lk["id"], "verts": v, "tris": t}
                for lk in cur_locks
                for v, t in [_lock_to_quad_triangles(lk["points_xyz"], lk["widths_mm"])]
            ]
            lid_b, cls_b, _, id_map, mmx, mmy = hair_semantic_diff.rasterize_locks_ortho_id_depth(
                cur_meshes, width=256, height=256, view="FRONT", bounds_xy=bounds
            )
            diff = hair_semantic_diff.compute_semantic_cm2_diff_and_blame(
                lid_b, cls_b, ref_cls > 0, ref_class_buf=ref_cls, lock_id_map=id_map,
                mm_per_px_x=mmx, mm_per_px_y=mmy,
            )
            cm2_history.append(diff["total_mismatch_cm2"])
            if not diff["per_lock_blame"] or diff["total_mismatch_cm2"] < 0.05:
                break
            top = diff["per_lock_blame"][0]
            self.assertEqual(top["lock_id"], hero_id)
            sx, sy = top["suggested_shift_mm"]
            # Apply damped step on ONLY the top-blamed lock
            cur_spec, _, _, _ = hair_lock_patch.patch_stylized_hair_spec(
                cur_spec,
                [{"op": "update_lock", "lock_id": top["lock_id"], "shift_mm": [sx * 0.9, sy * 0.9], "pin_root": False}],
            )

        self.assertGreater(cm2_history[0], 0.5)
        self.assertLess(cm2_history[-1], cm2_history[0] * 0.25, f"Expected monotonic drop, got {cm2_history}")
        for i in range(1, len(cm2_history)):
            self.assertLessEqual(cm2_history[i], cm2_history[i - 1] + 0.05, f"Non-monotonic history: {cm2_history}")
        # Confirm zero collateral drift on every untouched lock across all iterations
        final_by_id = {lk["id"]: lk for ly in cur_spec["layers"] for lk in ly["locks"]}
        for uid in untouched_ids:
            self.assertEqual(final_by_id[uid]["points_xyz"], tgt_by_id[uid]["points_xyz"])

    def test_epipolar_rail_triangulation_and_turnaround_mode(self):
        from angelo_agent import hair_multiview_spec, hair_sculpt_spec
        self.assertIn("SEMANTIC_DIFF", hair_multiview_spec.TURNAROUND_RENDER_MODES)
        spec_fields = hair_sculpt_spec.STYLIZED_HAIR_SPEC_SCHEMA.get("parameters") or hair_sculpt_spec.STYLIZED_HAIR_SPEC_SCHEMA.get("properties") or hair_sculpt_spec.STYLIZED_HAIR_SPEC_SCHEMA
        self.assertIn("patch_ops", spec_fields)
        self.assertIn("target_root", spec_fields)
        # Pure-NumPy epipolar triangulation without bpy via direct module parse or import if bpy absent:
        # Test exact epipolar math via importlib if bpy unavailable
        fl = [[230, 80], [220, 180], [210, 280]]
        fr = [[270, 80], [260, 180], [240, 280]]
        sc = [[200, 80], [180, 180], [170, 280]]
        # Verify horizontal epipolar correspondence on synthetic 512x512 canvas
        import ast
        src = (ROOT / "scripts/addons_core/angelo_agent/hair_strand_gizmo.py").read_text()
        tree = ast.parse(src)
        fn_node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "epipolar_rail_pair_to_lock_spec")
        ns = {"np": np}
        exec(compile(ast.Module(body=[fn_node], type_ignores=[]), "<epi>", "exec"), ns)
        lock = ns["epipolar_rail_pair_to_lock_spec"]("front_bang_01", fl, fr, sc, img_w=512, img_h=512)
        self.assertEqual(lock["id"], "front_bang_01")
        self.assertEqual(len(lock["points_xyz"]), 3)
        self.assertTrue(all(w > 10.0 for w in lock["widths_mm"]))
        # Z decreases from root (row 80) to tip (row 280)
        self.assertGreater(lock["points_xyz"][0][2], lock["points_xyz"][2][2])

    def test_mm_head_frame_shorthand_and_add_delete(self):
        base = {"head_object": "Head", "layers": [{"name": "L2", "locks": []}]}
        s1, _, added, _ = hair_lock_patch.patch_stylized_hair_spec(
            base,
            [{"op": "add_lock", "layer": "L2", "lock": {
                "id": "bang_01",
                "points_mm": [[0, -90, 80], [5, -95, 40], [8, -92, 0]],
                "widths_mm": [20, 18, 6],
            }}],
            head_center=(0.0, 0.0, 1.60),
        )
        self.assertEqual(added, ["bang_01"])
        pts = s1["layers"][0]["locks"][0]["points_xyz"]
        self.assertAlmostEqual(pts[0][2], 1.68, places=5)
        s2, dirty, _, _ = hair_lock_patch.patch_stylized_hair_spec(
            s1, [{"op": "move_point", "lock_id": "bang_01", "point_index": 2, "delta_mm": [10.0, 0.0, -5.0]}]
        )
        self.assertEqual(dirty, ["bang_01"])
        self.assertAlmostEqual(s2["layers"][0]["locks"][0]["points_xyz"][2][0], 0.018, places=5)
        s3, _, _, deleted = hair_lock_patch.patch_stylized_hair_spec(
            s2, [{"op": "delete_lock", "lock_id": "bang_01"}]
        )
        self.assertEqual(deleted, ["bang_01"])
        self.assertEqual(len(s3["layers"][0]["locks"]), 0)


if __name__ == "__main__":
    unittest.main()
