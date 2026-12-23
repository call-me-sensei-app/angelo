# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host tests for Hair Card Studio: NO_NUMPY_OK isolation, schemas, presets, atlas, scalp/flow/geom math & card UI."""

import suite_isolation  # noqa: F401  First: never sees a real provider login.

import math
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
    agent_catalog_examples,
    agent_catalog_ux,
    card_kit as kit,
    hair_card_atlas_math as atlas_math,
    hair_card_audit_math as audit_math,
    hair_card_encode_math as enc_math,
    hair_card_geom_math as geom_math,
    hair_card_groom_math as groom_math,
    hair_card_scalp_math as scalp_math,
    hair_card_studio_card as hc_card,
    hair_card_studio_presets as hc_presets,
    hair_card_studio_spec as hc_spec,
    ui_text,
)
from test_native_cloth_refit import VIEW  # noqa: E402


def _make_head_mesh(scale=1.0, rot_z_deg=0.0):
    nu, nv = 40, 24
    u = np.linspace(0.0, 2.0 * math.pi, nu, endpoint=False)
    v = np.linspace(0.05, math.pi - 0.05, nv)
    uu, vv = np.meshgrid(u, v)
    x = 0.082 * scale * np.sin(vv) * np.cos(uu)
    y = 0.098 * scale * np.sin(vv) * np.sin(uu)
    z = 0.112 * scale * np.cos(vv) + 1.65 * scale
    verts = np.stack([x.ravel(), y.ravel(), z.ravel()], axis=-1).astype(np.float64)
    if rot_z_deg:
        rad = math.radians(rot_z_deg)
        c, s = math.cos(rad), math.sin(rad)
        rot = np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]], dtype=np.float64)
        verts = verts @ rot.T
    tris = []
    for j in range(nv - 1):
        for i in range(nu):
            i2 = (i + 1) % nu
            a, b, c_i, d = j * nu + i, j * nu + i2, (j + 1) * nu + i2, (j + 1) * nu + i
            tris.append([a, b, c_i])
            tris.append([a, c_i, d])
    return verts, np.asarray(tris, dtype=np.int32)


class _FakeSource:
    def __init__(self, snap=None):
        self._snap = snap or hc_card.Snapshot(
            head_name="HeadMesh", hair_name="HairCards_WAVY_PONYTAIL", display_mode="TEXTURED",
            revision=2, tris=19800, budget=26000, cards=470, coverage_pct=100.0, penetrations=0,
            layers=(("scalp_cap", "Scalp Cap", "#72C8F0", True, False, 1400),
                    ("ponytail_body", "Ponytail Body", "#F7D982", True, True, 9200)),
        )
        self.calls = []

    def snapshot(self):
        return self._snap

    def apply(self, action, params, host=None):
        self.calls.append((action, dict(params)))
        return (True, "done", f"OK:{action}", "")


class _FakeHost:
    def __init__(self):
        self.redraws = 0
        self.closed = None

    def redraw(self):
        self.redraws += 1

    def close(self, reason="done"):
        self.closed = reason


class HairCardStudioHostTests(unittest.TestCase):
    def test_no_numpy_ok_isolation(self):
        code = (
            "import sys\n"
            "class _Block:\n"
            "    def find_spec(self, name, path=None, target=None):\n"
            "        if name == 'numpy' or name.startswith('numpy.') or name == 'bpy':\n"
            "            raise ImportError('blocked ' + name)\n"
            "sys.meta_path.insert(0, _Block())\n"
            f"sys.path.insert(0, {str(ROOT / 'scripts/addons_core')!r})\n"
            "from angelo_agent import hair_card_studio_spec, hair_card_studio_presets, hair_card_studio_card\n"
            "assert len(hair_card_studio_presets.preset_catalog_summary()) == 6\n"
            "print('NO_NUMPY_OK')\n"
        )
        res = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
        self.assertEqual(res.returncode, 0, msg=res.stderr)
        self.assertIn("NO_NUMPY_OK", res.stdout)

    def test_catalog_schemas_aliases_and_readonly_gate(self):
        obj_h = "obj:" + "a" * 32 + ":0"
        scn_h = "scn:" + "0" * 32 + ":0"
        ops = [
            {"kind": "create_hair_cards", "target": None, "parameters": {"preset": "WAVY_PONYTAIL", "color_preset": "CHESTNUT", "alias": "hc_1"}},
            {"kind": "edit_hair_cards", "target": obj_h, "parameters": {"ops": [{"op": "set", "path": "macros.length", "value": "1.2"}]}},
            {"kind": "view_hair_cards", "target": obj_h, "parameters": {"mode": "TRIPTYCH", "cameras": ["front34", "back"]}},
            {"kind": "inspect_hair_cards", "target": scn_h, "parameters": {"include": ["presets", "schema"]}},
        ]
        for op in ops:
            validated = action_catalog.validate_operation(op)
            self.assertEqual(validated["kind"], op["kind"])

        found = agent_catalog_ux.search_action_catalog("ponytail")
        self.assertIn("create_hair_cards", [m["kind"] for m in found["matches"]])
        found2 = agent_catalog_ux.search_action_catalog("hair_cards")
        self.assertIn("edit_hair_cards", [m["kind"] for m in found2["matches"]])

        self.assertTrue(agent_catalog_examples.is_read_only_program({
            "mode": "PREVIEW", "operations": [{"kind": "inspect_hair_cards", "target": None, "parameters": {"include": ["presets"]}}],
        }))
        self.assertFalse(agent_catalog_examples.is_read_only_program({
            "mode": "APPLY", "operations": [{"kind": "create_hair_cards", "target": None, "parameters": {"preset": "LAYERED_BOB"}}],
        }))

    def test_recipe_validation_patch_engine_and_locked_protection(self):
        rec = hc_presets.build_preset_recipe("WAVY_PONYTAIL")
        # Unknown key raises helpful nearest-key hint
        bad = dict(rec)
        bad["tri_budgt"] = 12000
        with self.assertRaises(ValueError) as ctx:
            hc_spec.validate_recipe(bad)
        self.assertIn("tri_budget", str(ctx.exception))

        # Geometry-only edit keeps atlas_dirty == False
        rec2, dirty, atlas_dirty = hc_spec.apply_recipe_patches(rec, [
            {"op": "mul", "path": "macros.length", "value": 1.15},
        ])
        self.assertAlmostEqual(rec2["macros"]["length"], 1.15, places=4)
        self.assertFalse(atlas_dirty)
        self.assertTrue(len(dirty) >= 1)

        # Color edit sets atlas_dirty == True
        rec3, _dirty, atlas_dirty2 = hc_spec.apply_recipe_patches(rec2, [
            {"op": "set", "path": "color.grey_pct", "value": 0.35},
        ])
        self.assertTrue(atlas_dirty2)
        self.assertAlmostEqual(rec3["color"]["grey_pct"], 0.35, places=4)

        # Lock layer & verify preserve_locked protects it
        first_lid = rec3["layers"][1]["id"]
        rec4, _, _ = hc_spec.apply_recipe_patches(rec3, [{"op": "set", "path": f"{first_lid}.locked", "value": True}], preserve_locked=False)
        with self.assertRaises(ValueError):
            hc_spec.apply_recipe_patches(rec4, [{"op": "set", "path": f"{first_lid}.shape.length_hu", "value": 0.9}], preserve_locked=True)
        # Global macro edit & wholesale layers replacement must ALSO refuse when a layer is locked!
        with self.assertRaises(ValueError):
            hc_spec.apply_recipe_patches(rec4, [{"op": "set", "path": "macros.length", "value": 1.2}], preserve_locked=True)
        with self.assertRaises(ValueError):
            hc_spec.apply_recipe_patches(rec4, [{"op": "set", "path": "layers", "value": []}], preserve_locked=True)
        # Unlock and verify wave=0.0, color.preset palette update, and shader_profile atlas_dirty flag
        rec_u, _, _ = hc_spec.apply_recipe_patches(rec4, [{"op": "set", "path": f"{first_lid}.locked", "value": False}], preserve_locked=True)
        rec_b, _, ad_b = hc_spec.apply_recipe_patches(rec_u, [
            {"op": "set", "path": "macros.wave", "value": 0.0},
            {"op": "set", "path": "color.preset", "value": "BLONDE"},
            {"op": "set", "path": "shader_profile", "value": "BEAUTY"},
        ])
        self.assertTrue(ad_b)
        self.assertEqual(rec_b["macros"]["wave"], 0.0)
        self.assertEqual(rec_b["color"]["preset"], "BLONDE")
        _, bl_mid, _ = enc_math.resolve_hair_palette_linear(rec_b["color"])
        _, rv_mid, _ = enc_math.resolve_hair_palette_linear({"preset": "RAVEN"})
        self.assertGreater(float(bl_mid.mean()), float(rv_mid.mean()) * 3.0)
        # Unknown zone & mul on missing field must fail closed
        with self.assertRaises(ValueError):
            hc_spec.apply_recipe_patches(rec_u, [{"op": "set", "path": f"{first_lid}.region.zones", "value": ["bogus_zone"]}])
        with self.assertRaises(ValueError):
            hc_spec.apply_recipe_patches(rec_u, [{"op": "mul", "path": f"{first_lid}.cards.nonexistent", "value": 1.2}])

        # Add & remove layer round-trip
        new_layer = {
            "id": "extra_wisps", "name": "Extra Wisps", "tier": "flyaway", "shell": 3, "color_hex": "#F4907B",
            "region": {"band": [0.1, 0.7]}, "flow": {"type": "fall"},
            "shape": {"length_hu": 0.65}, "cards": {"slot": "WISPY", "profile": "FLAT", "width_hu": 0.04, "count": 16, "segments": 6},
        }
        rec5, _, _ = hc_spec.apply_recipe_patches(rec4, [{"op": "add_layer", "value": new_layer}])
        self.assertIn("extra_wisps", [l["id"] for l in rec5["layers"]])
        rec6, _, _ = hc_spec.apply_recipe_patches(rec5, [{"op": "remove_layer", "layer_id": "extra_wisps"}])
        self.assertNotIn("extra_wisps", [l["id"] for l in rec6["layers"]])

    def test_procedural_atlas_determinism_gutters_mip_drift_and_pigment(self):
        enc1, raw1 = enc_math.bake_hair_card_atlas(resolution=512, seed=19, color_cfg={"preset": "CHESTNUT"})
        enc2, _raw2 = enc_math.bake_hair_card_atlas(resolution=512, seed=19, color_cfg={"preset": "CHESTNUT"}, cached_raw=raw1)
        np.testing.assert_allclose(enc1["basecolor_srgb_rgba"], enc2["basecolor_srgb_rgba"], atol=1e-5)
        np.testing.assert_allclose(enc1["normal_rgb"], enc2["normal_rgb"], atol=1e-6)
        self.assertLess(enc1["mip_stats"]["max_mip_drift_pct"], 6.0)
        self.assertTrue(0.18 <= enc1["alpha_cutoff"] <= 0.62)

        # Verify gutter column between DENSE_A and DENSE_B has zero alpha in raw raster!
        w = raw1["alpha"].shape[1]
        _x0, _y0, x1, _y1, _g = atlas_math.slot_pixel_box("DENSE_A", w)
        self.assertLess(float(raw1["alpha"][:, max(0, x1 - 1)].max()), 0.05)

        # Natural melanin ordering: RAVEN darker than BLONDE, AUBURN redder than CHESTNUT
        _, raven_m, _ = enc_math.resolve_hair_palette_linear({"preset": "RAVEN"})
        _, blonde_m, _ = enc_math.resolve_hair_palette_linear({"preset": "BLONDE"})
        _, auburn_m, _ = enc_math.resolve_hair_palette_linear({"preset": "AUBURN"})
        _, chest_m, _ = enc_math.resolve_hair_palette_linear({"preset": "CHESTNUT"})
        self.assertLess(float(raven_m.mean()), float(blonde_m.mean()))
        self.assertGreater(float(auburn_m[0] - auburn_m[2]), float(chest_m[0] - chest_m[2]))

    def test_all_six_presets_zero_penetration_zero_flips_within_budget(self):
        hv, ht = _make_head_mesh()
        for pid in hc_spec.STYLE_PRESETS:
            with self.subTest(preset=pid):
                rec = hc_presets.build_preset_recipe(pid)
                chart = scalp_math.build_scalp_chart(hv, ht, hairline_cfg=rec["hairline"])
                solved = groom_math.solve_hair_card_layers(chart, rec)
                mesh = geom_math.build_hair_card_mesh(chart, solved, rec)
                rep = audit_math.audit_hair_card_build(chart, solved, mesh, rec, {"alpha_cutoff": 0.36, "mip_stats": {"max_mip_drift_pct": 1.8}})
                self.assertTrue(np.isfinite(mesh["verts"]).all())
                self.assertTrue(np.isfinite(mesh["loop_normals"]).all())
                self.assertEqual(rep["penetration"]["verts"], 0, f"{pid} penetrated head")
                self.assertEqual(rep["flipped_faces"], 0, f"{pid} had flipped faces")
                self.assertLessEqual(rep["tris"], rep["budget"])
                self.assertGreaterEqual(rep["coverage"]["with_cap"], 0.98)
                if pid == "WAVY_PONYTAIL":
                    self.assertGreaterEqual(len(mesh["accessories"]), 3)

    def test_hu_scale_and_rotation_invariance(self):
        hv1, ht1 = _make_head_mesh(scale=1.0, rot_z_deg=0.0)
        hv2, ht2 = _make_head_mesh(scale=3.2, rot_z_deg=37.0)
        rec = hc_presets.build_preset_recipe("SHORT_CROP")
        c1 = scalp_math.build_scalp_chart(hv1, ht1, hairline_cfg=rec["hairline"])
        c2 = scalp_math.build_scalp_chart(hv2, ht2, hairline_cfg=rec["hairline"])
        self.assertAlmostEqual(c2["hu"] / c1["hu"], 3.2, delta=0.12)
        s2 = groom_math.solve_hair_card_layers(c2, rec)
        m2 = geom_math.build_hair_card_mesh(c2, s2, rec)
        rep2 = audit_math.audit_hair_card_build(c2, s2, m2, rec, {"alpha_cutoff": 0.36, "mip_stats": {"max_mip_drift_pct": 1.8}})
        self.assertEqual(rep2["penetration"]["verts"], 0)
        self.assertEqual(rep2["flipped_faces"], 0)
        self.assertGreaterEqual(rep2["coverage"]["with_cap"], 0.98)

    def test_card_ui_layout_ltr_rtl_and_actions(self):
        src = _FakeSource()
        host = _FakeHost()
        card = hc_card.HairCardStudioCard(src)

        for lang, rtl in (("en_US", False), ("ar_EG", True)):
            with mock.patch.object(ui_text, "language", return_value=lang), mock.patch.object(ui_text, "is_rtl", return_value=rtl):
                plan = card.layout(VIEW, 1280, 800, 1.0, kit.UiState())
                actions = plan.hit_actions()
                self.assertIn("view_mode", actions)
                self.assertIn("source_mode", actions)
                self.assertIn("apply", actions)
                self.assertIn("triptych", actions)
                self.assertIn("export_glb", actions)

        # Expand color + layer stack & exercise actions
        card.act("sec_color", None, host)
        plan_c = card.layout(VIEW, 1280, 800, 1.0, kit.UiState())
        self.assertIn("pick_color", plan_c.hit_actions())
        card.act("pick_color", "AUBURN", host)
        self.assertEqual(card.color_preset, "AUBURN")

        card.act("sec_layers", None, host)
        plan_l = card.layout(VIEW, 1280, 800, 1.0, kit.UiState())
        self.assertIn("layer_vis", plan_l.hit_actions())
        card.act("layer_vis", "ponytail_body", host)
        card.act("view_mode", "SOLID", host)
        card.act("reseed", None, host)
        card.act("export_glb", None, host)
        called = [c[0] for c in src.calls]
        self.assertEqual(called, ["toggle_layer_vis", "view_mode", "reseed", "export_glb"])
        # Verify Snapshot recipe hydration & diff-only apply ops!
        self.assertIn({"op": "set", "path": "color.preset", "value": "AUBURN"}, card._changed_ops())
        self.assertFalse(any(op["path"] == "macros.length" for op in card._changed_ops()))

        card.act("collapse", None, host)
        self.assertTrue(card.fold.folded)
        plan_f = card.layout(VIEW, 1280, 800, 1.0, kit.UiState())
        self.assertIn("collapse", plan_f.hit_actions())
        card.act("done", None, host)
        self.assertEqual(host.closed, "done")


if __name__ == "__main__":
    unittest.main()
