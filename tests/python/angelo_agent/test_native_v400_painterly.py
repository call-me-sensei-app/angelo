# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests for Angelo v4.0.0 3D Painterly Brushstroke Studio (NO_NUMPY_OK compatible)."""

from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[3]
ADDON_PARENT = ROOT / "scripts" / "addons_core"
if str(ADDON_PARENT) not in sys.path:
    sys.path.insert(0, str(ADDON_PARENT))

from angelo_agent import (
    action_catalog,
    action_v400_registry as v4r,
    agent_discovery_guides,
    anime_card,
    feature_guide,
)
from angelo_agent.studios._shared import compositor_stack as cstack
from angelo_agent.studios.painterly import math_layout as ml
from angelo_agent.studios.painterly import spec as pspec


class _FakeEffect:
    def __init__(self, name):
        self.name = name
        self.node_group = None
        self.enable_for_render = True
        self.enable_for_preview = True


class _FakeEffectsList(list):
    def __init__(self):
        super().__init__()
        self.active = None

    def new(self, name):
        eff = _FakeEffect(name)
        self.append(eff)
        # Replicate Blender 5.3 C++ compositor.cc:281 behavior: new() makes the new effect active!
        self.active = eff
        return eff

    def remove(self, eff):
        super().remove(eff)
        if self.active == eff:
            self.active = self[-1] if self else None


class _FakeNodeGroup(dict):
    def __init__(self, name):
        super().__init__()
        self.name = name
        self.users = 1


class _FakeScene:
    def __init__(self):
        self.compositor_effects = _FakeEffectsList()
        self.render = SimpleNamespace(use_compositing=False)


class PainterlyMathTests(unittest.TestCase):
    def test_splitmix64_order_independent_and_numpy_bit_identical(self):
        vals = [ml.splitmix64_u01(42, 0, i, 3) for i in range(64)]
        for v in vals:
            self.assertGreaterEqual(v, 0.0)
            self.assertLess(v, 1.0)
        # Different passes never collide
        vals_p1 = [ml.splitmix64_u01(42, 1, i, 3) for i in range(64)]
        self.assertNotEqual(vals, vals_p1)
        # Bit-identical between pure Python and NumPy uint64
        vec = ml.splitmix64_u01_vec(42, 0, list(range(64)), 3)
        for a, b in zip(vals, vec):
            self.assertEqual(float(a), float(b))

    def test_oklab_and_srgb_round_trip(self):
        for srgb in ((0.0, 0.0, 0.0), (0.95, 0.92, 0.86), (0.22, 0.48, 0.31), (0.85, 0.34, 0.19)):
            lin = ml.srgb_to_linear(srgb)
            back_srgb = ml.linear_to_srgb(lin)
            for a, b in zip(srgb, back_srgb):
                self.assertAlmostEqual(a, b, places=5)
            lab = ml.linear_to_oklab(lin)
            back_lin = ml.oklab_to_linear(lab)
            for a, b in zip(lin, back_lin):
                self.assertAlmostEqual(a, b, places=4)

        shifted = ml.shift_oklab_lch((0.5, 0.4, 0.3), delta_l=0.1, delta_hue_deg=10.0)
        for c in shifted:
            self.assertGreaterEqual(c, 0.0)
            self.assertLessEqual(c, 1.0)

    def test_toon_band_matches_cycles_analytic_formula(self):
        # At size=0.5 (45 deg), smooth=0.1 (9 deg): 1.0 below 45 deg, linear 2/3 at 48 deg, 0 past 54 deg
        self.assertAlmostEqual(ml.toon_band_intensity(math.cos(math.radians(10.0)), 0.5, 0.1), 1.0, places=6)
        self.assertAlmostEqual(ml.toon_band_intensity(math.cos(math.radians(48.0)), 0.5, 0.1), 2.0 / 3.0, places=4)
        self.assertAlmostEqual(ml.toon_band_intensity(math.cos(math.radians(60.0)), 0.5, 0.1), 0.0, places=6)
        # Normalization for sun energy 2.0: 2.0 / (2*pi*(1 - cos(54 deg))) = 0.7722 -> 2.0/pi * norm = 0.7722
        plateau = (2.0 / math.pi) * ml.toon_band_normalization(0.5, 0.1)
        self.assertAlmostEqual(plateau, 0.7722, places=3)

    def test_stratification_lift_strictly_monotonic_and_bounded(self):
        budget = ml.compute_lift_budget(2.0, near=0.1, z_far=6.0, num_passes=6, min_radius=0.03)
        self.assertGreater(budget["delta"], 0.0)
        self.assertGreater(budget["h_max"], budget["h0"])
        lifts = []
        for p in range(6):
            for r in range(20):
                lifts.append(ml.unique_stroke_lift(p, r, 20, budget))
        for a, b in zip(lifts, lifts[1:]):
            self.assertLess(a, b, "Unique stroke lifts must be strictly increasing across passes & ranks")

    def test_rosy_smoothing_is_sign_free(self):
        # Opposite initial vectors (+X and -X) along the same line must reinforce, not cancel!
        normals = [(0.0, 0.0, 1.0)] * 4
        init_dirs = [(1.0, 0.0, 0.0), (-1.0, 0.0, 0.0), (1.0, 0.0, 0.0), (-1.0, 0.0, 0.0)]
        nbs = [[1, 2], [0, 3], [0, 3], [1, 2]]
        out_dirs, out_mags = ml.smooth_rosy_field_pure(normals, init_dirs, nbs, iterations=6)
        for d, m in zip(out_dirs, out_mags):
            self.assertGreater(m, 0.95, "Opposite 2-RoSy directions should reinforce rather than cancel")
            self.assertGreater(abs(d[0]), 0.99)

    def test_blue_noise_hash_select_enforces_spacing_and_determinism(self):
        pts = [(ml.splitmix64_u01(7, 0, i, 0), ml.splitmix64_u01(7, 0, i, 1), 0.0) for i in range(400)]
        s1 = ml.blue_noise_hash_select(pts, 0.12, seed=42, pass_id=0, max_count=60)
        s2 = ml.blue_noise_hash_select(pts, 0.12, seed=42, pass_id=0, max_count=60)
        self.assertEqual(s1, s2)
        self.assertGreater(len(s1), 15)
        for i in range(len(s1)):
            for j in range(i + 1, len(s1)):
                a, b = pts[s1[i]], pts[s1[j]]
                dist = math.hypot(a[0] - b[0], a[1] - b[1])
                self.assertGreaterEqual(dist, 0.12 - 1e-9)

    def test_quantized_layout_hash_immune_to_ulp_drift(self):
        p1 = [0.123456789, -0.5, 1.0000001]
        p2 = [0.123456791, -0.5, 1.0000000]
        self.assertEqual(ml.quantized_layout_hash(p1, 2.0), ml.quantized_layout_hash(p2, 2.0))

    def test_budget_estimator_and_tod_curve(self):
        est = ml.estimate_stroke_budget(12.0, 2.5, "GOUACHE", pspec.DEFAULT_PASSES, density=1.0, max_strokes=5000)
        self.assertTrue(est["within_budget"])
        self.assertLessEqual(est["total_strokes"], 5000)
        noon = ml.tod_lighting_params(0.0)
        sunset = ml.tod_lighting_params(1.0)
        self.assertGreater(noon["elevation_deg"], sunset["elevation_deg"])
        self.assertGreater(noon["temperature_k"], sunset["temperature_k"])


class CompositorStackOwnershipTests(unittest.TestCase):
    def test_ensure_owned_effect_preserves_active_and_isolates_studios(self):
        sc = _FakeScene()
        user_eff = sc.compositor_effects.new("UserGrade")
        user_eff.node_group = _FakeNodeGroup("UserGradeNG")
        self.assertIs(sc.compositor_effects.active, user_eff)

        paper_ng = _FakeNodeGroup("PaperNG")
        p_eff, created, prev = cstack.ensure_owned_effect(sc, "painterly_studio", "Angelo Painterly Paper", paper_ng)
        self.assertTrue(created)
        self.assertEqual(prev, "UserGrade")
        self.assertIs(sc.compositor_effects.active, user_eff, "Appending studio effect must preserve previous active")
        self.assertEqual(cstack.read_gen_studio(paper_ng), "painterly_studio")
        self.assertTrue(cstack.is_effect_terminal(sc, p_eff))

        # Re-applying updates in place without duplicating
        paper_ng2 = _FakeNodeGroup("PaperNG2")
        p_eff2, created2, _ = cstack.ensure_owned_effect(sc, "painterly_studio", "Angelo Painterly Paper", paper_ng2)
        self.assertFalse(created2)
        self.assertIs(p_eff2, p_eff)
        self.assertEqual(len(sc.compositor_effects), 2)

        # Removing removes only the owned effect and leaves user effect active & intact
        self.assertTrue(cstack.remove_owned_effect(sc, "painterly_studio"))
        self.assertEqual(len(sc.compositor_effects), 1)
        self.assertIs(sc.compositor_effects.active, user_eff)


class PainterlyCatalogAndCardTests(unittest.TestCase):
    def test_action_registered_and_discoverable(self):
        self.assertIn("painterly_studio_ops", v4r.V400_SCHEMAS)
        self.assertIn(("painterly_studio_ops", "INSPECT"), v4r._READ_ONLY_V400_OPS)
        self.assertIn(("painterly_studio_ops", "ESTIMATE"), v4r._READ_ONLY_V400_OPS)

        # Schema validation round-trip
        op = action_catalog.validate_operation({
            "kind": "painterly_studio_ops",
            "target": "scn:active",
            "parameters": {
                "operation": "APPLY_LOOK",
                "target_object": "Rock",
                "style": "WATERCOLOR",
                "passes": ["BASE", "FILL", "MOSS"],
                "time_of_day": 0.5,
            },
        })
        self.assertEqual(op["parameters"]["style"], "WATERCOLOR")

        # BAKE_EXPORT without export fails cleanly
        with self.assertRaises(ValueError):
            action_catalog.validate_operation({
                "kind": "painterly_studio_ops",
                "target": "scn:active",
                "parameters": {"operation": "BAKE_EXPORT"},
            })

        # FEATURE discovery & synonyms
        feat_ids = {g.id for g in feature_guide.GUIDES}
        self.assertIn("painterly_studio", feat_ids)
        for q in ("painterly", "watercolor", "gouache", "brushstroke", "ghibli"):
            res = agent_discovery_guides.search_feature_catalog(q)
            ids = [m["id"] for m in res["matches"]]
            self.assertIn("painterly_studio", ids, f"FEATURE search for {q!r} missed painterly_studio")

    def test_anime_card_painterly_tab_state_machine(self):
        calls = []

        class _FakeSrc:
            def snapshot(self):
                return anime_card.Snapshot(
                    names=("Rock",),
                    painterly_strokes=1200,
                    painterly_style="GOUACHE",
                    painterly_paper=True,
                )

            def apply(self, action, options, _host):
                calls.append((action, dict(options)))
                return True, f"ok:{action}"

        class _FakeHost:
            def redraw(self):
                pass

            def close(self, _why):
                pass

        card = anime_card.AnimeCard(_FakeSrc())
        host = _FakeHost()
        card.select_target_tab("painterly")
        self.assertEqual(card.active_tab, "PAINTERLY")
        card.act("painterly_style", "WATERCOLOR", host)
        self.assertEqual(card.painterly_style, "WATERCOLOR")
        card.act("painterly_tod", "1.0", host)
        self.assertEqual(calls[-1][0], "painterly_relight")
        self.assertAlmostEqual(calls[-1][1]["painterly_tod"], 1.0)
        # Remove requires two clicks (Confirm?)
        card.act("painterly_remove", None, host)
        self.assertEqual(card.confirm_remove, "painterly")
        card.act("painterly_remove", None, host)
        self.assertIsNone(card.confirm_remove)
        self.assertEqual(calls[-1][0], "painterly_remove")

    def test_audit_export_path_underpaint_budget_and_card_snapshot_seeding(self):
        # P1-31: canonical export suffix guard
        self.assertEqual(pspec.canonical_export_path("/tmp/rock", "REALIZED_CARDS"), "/tmp/rock.glb")
        self.assertEqual(pspec.canonical_export_path("/tmp/albedo", "UV_TEXTURE"), "/tmp/albedo.png")
        with self.assertRaises(ValueError):
            pspec.canonical_export_path("/tmp/rock.gltf", "REALIZED_CARDS")
        with self.assertRaises(ValueError):
            pspec.canonical_export_path("/tmp/albedo.exr", "UV_TEXTURE")

        # P1-8: underpaint budget accounting
        est_small = ml.estimate_stroke_budget(10.0, 2.0, "GOUACHE", ("BASE", "FILL"), underpaint_verts=1000)
        self.assertFalse(est_small["underpaint_skipped_budget"])
        self.assertEqual(est_small["underpaint_verts"], 1000)
        est_huge = ml.estimate_stroke_budget(10.0, 2.0, "GOUACHE", ("BASE", "FILL"), underpaint_verts=900000)
        self.assertTrue(est_huge["underpaint_skipped_budget"])
        self.assertEqual(est_huge["underpaint_verts"], 0)

        # P1-33: AnimeCard seeds style & ToD from existing scene snapshot
        class _ExistingSrc:
            def snapshot(self):
                return anime_card.Snapshot(
                    names=("Rock",),
                    painterly_strokes=600,
                    painterly_style="WATERCOLOR",
                    painterly_paper=True,
                    painterly_tod=0.95,
                )

            def apply(self, action, options, _host):
                return True, ""

        card = anime_card.AnimeCard(_ExistingSrc())
        self.assertEqual(card.painterly_style, "WATERCOLOR")
        self.assertEqual(card.painterly_tod, "1.0")


if __name__ == "__main__":
    unittest.main()
