# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native pure-Python/NumPy verification suite for Entry #5 (Composable Virtual Hairdressing Pipeline)."""

import subprocess
import sys
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts" / "addons_core"))

from angelo_agent.studios.hair_salon import compiler, presets, spec


class TestHairSalonPipeline(unittest.TestCase):
    def test_no_numpy_ok_for_spec_and_presets(self):
        code = (
            "import sys; sys.modules['numpy'] = None; "
            f"sys.path.insert(0, {str(ROOT / 'scripts' / 'addons_core')!r}); "
            "from angelo_agent.studios.hair_salon import spec, presets, card_section; "
            "lst = presets.list_salon_presets(); "
            "assert len(lst) == 7; "
            "r = spec.validate_salon_recipe(presets.get_salon_preset('HALF_UP_BUN')); "
            "p = spec.patch_salon_recipe(r, patch_action='UNTIE_ALL'); "
            "assert all(not s['enabled'] for s in p['steps'] if s['kind'] in ('tie','bun','ornament'))"
        )
        res = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)

    def test_all_7_curated_presets_compile_to_both_emitters(self):
        hf = compiler.default_head_frame()
        for pinfo in presets.list_salon_presets():
            raw = presets.get_salon_preset(pinfo["id"])
            comp = compiler.compile_salon_recipe(raw, head=hf)
            self.assertGreaterEqual(len(comp["guides"]), 20, pinfo["id"])

            # Verify every guide clears the head surface ellipsoid cleanly
            for g in comp["guides"]:
                rel = g.points - hf.center[None, :]
                loc = np.column_stack([rel @ hf.right, rel @ hf.forward, rel @ hf.up])
                d2 = np.sum((loc / hf.radii[None, :]) ** 2, axis=1)
                self.assertGreater(float(d2.min()), 0.99, f"{pinfo['id']}:{g.lock_id} clipped head")

            # Emitter 1: StylizedHairSpec (Entry #6 compatible)
            sh_spec = compiler.emit_stylized_hair_spec(comp, head_object="TestHead")
            self.assertEqual(sh_spec["head_object"], "TestHead")
            all_locks = [lk for ly in sh_spec["layers"] for lk in ly["locks"]]
            self.assertEqual(len(all_locks), len(comp["guides"]))
            # Deterministic unique lock IDs
            lock_ids = [lk["id"] for lk in all_locks]
            self.assertEqual(len(lock_ids), len(set(lock_ids)))

            # Emitter 2: Hair Card Studio portable glTF contract
            hc_spec = compiler.emit_hair_card_recipe(comp)
            self.assertTrue(hc_spec["portable_gltf"])
            self.assertGreaterEqual(len(hc_spec["layers"]), 1)

    def test_french_vs_dutch_braid_and_untie_invertibility(self):
        hf = compiler.default_head_frame()
        rec_f = presets.get_salon_preset("CROWN_FRENCH_BRAID")
        comp_f = compiler.compile_salon_recipe(rec_f, head=hf)
        rec_d = presets.get_salon_preset("CROWN_FRENCH_BRAID")
        rec_d["steps"][1]["style"] = "DUTCH"
        comp_d = compiler.compile_salon_recipe(rec_d, head=hf)

        braid_f = [g for g in comp_f["guides"] if g.role == "braid_strand"]
        braid_d = [g for g in comp_d["guides"] if g.role == "braid_strand"]
        feeders_f = [g for g in comp_f["guides"] if g.role == "braid_feeder"]
        self.assertEqual(len(braid_f), 3)
        self.assertEqual(len(braid_d), 3)
        self.assertGreaterEqual(len(feeders_f), 4)
        # Dutch sits slightly prouder off the scalp than French
        rad_f = np.mean([np.linalg.norm(g.points - hf.center[None, :], axis=1).mean() for g in braid_f])
        rad_d = np.mean([np.linalg.norm(g.points - hf.center[None, :], axis=1).mean() for g in braid_d])
        self.assertGreater(rad_d, rad_f)

        # Untie cleanly returns to base straight hair (zero braid/bun/ornament extras)
        bun_rec = presets.get_salon_preset("HALF_UP_BUN")
        untied = spec.patch_salon_recipe(bun_rec, patch_action="UNTIE_ALL")
        comp_untied = compiler.compile_salon_recipe(untied, head=hf)
        self.assertEqual(len(comp_untied["ornaments"]), 0)
        self.assertTrue(all(g.role == "base" for g in comp_untied["guides"]))

    def test_semantic_zone_dye_and_bleach_stages(self):
        dark_hair = np.full((32, 32, 3), [0.05, 0.03, 0.02], dtype=np.float32)
        l0 = compiler.bleach_lift_linear_rgb(dark_hair, 0)
        l1 = compiler.bleach_lift_linear_rgb(dark_hair, 1)
        l2 = compiler.bleach_lift_linear_rgb(dark_hair, 2)
        l3 = compiler.bleach_lift_linear_rgb(dark_hair, 3)
        self.assertLess(l0.mean(), l1.mean())
        self.assertLess(l1.mean(), l2.mean())
        self.assertLess(l2.mean(), l3.mean())

        for z in ("WHOLE", "INNER", "TIPS", "STREAKS"):
            dyed, mask = compiler.apply_zone_dye_and_bleach(
                dark_hair, dye_zone=z, dye_rgb=(0.95, 0.30, 0.60), bleach_stage=3, strength=0.9
            )
            self.assertGreater(float(mask.max()), 0.5, z)
            self.assertGreater(float(dyed[..., 0].max()), 0.5, z)
        reset, rmask = compiler.apply_zone_dye_and_bleach(dark_hair, dye_zone="RESET")
        self.assertTrue(np.allclose(reset, dark_hair))
        self.assertEqual(float(rmask.max()), 0.0)

    def test_blow_dry_airflow_preserves_roots_and_lengths(self):
        hf = compiler.default_head_frame()
        comp = compiler.compile_salon_recipe(presets.get_salon_preset("HALF_UP_BUN"), head=hf)
        roots_before = [g.points[0].copy() for g in comp["guides"]]
        lens_before = [np.linalg.norm(np.diff(g.points, axis=0), axis=1).sum() for g in comp["guides"]]
        affected = compiler.apply_blow_dry_airflow(
            comp["guides"], hf, origin=hf.center + np.array([0.2, 0.0, 0.0]), direction=[-1.0, 0.2, 0.0],
            radius_m=0.8, strength=0.9,
        )
        self.assertGreater(affected, 0)
        for g, r0, l0 in zip(comp["guides"], roots_before, lens_before):
            self.assertLess(float(np.linalg.norm(g.points[0] - r0)), 1e-9)
            l1 = float(np.linalg.norm(np.diff(g.points, axis=0), axis=1).sum())
            self.assertLess(abs(l1 - l0), 0.015)


if __name__ == "__main__":
    unittest.main()
