# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python unit tests for v4.1.0 Anisotropic Micro-Scratches (math, schema, UI, discovery, budgets)."""

from __future__ import annotations

import json
import math
from pathlib import Path
import sys
import unittest

import suite_isolation  # noqa: F401  Isolate from host provider logins.

REPO_ROOT = Path(__file__).resolve().parents[3]
ADDON_PARENT = REPO_ROOT / "scripts" / "addons_core"
if str(ADDON_PARENT) not in sys.path:
    sys.path.insert(0, str(ADDON_PARENT))


class AnisotropicScratchesMathTests(unittest.TestCase):
    def test_principled_to_glossy_sign_and_axis_match(self):
        from angelo_agent.studios.weathering.scratches_math import (
            cycles_principled_axes,
            principled_to_glossy_anisotropy,
        )

        self.assertEqual(principled_to_glossy_anisotropy(0.0), 0.0)
        for r in (0.1, 0.25, 0.45):
            r2 = r * r
            for a_p in (0.1, 0.4, 0.75, 0.95, 1.0):
                ax_p, ay_p = cycles_principled_axes(r, a_p)
                a_g = principled_to_glossy_anisotropy(a_p)
                self.assertLess(a_g, 0.0)
                # Glossy negative branch: alpha_x = r^2 / (1 + a_g), alpha_y = r^2 * (1 + a_g)
                ax_g = min(1.0, r2 / (1.0 + a_g))
                ay_g = min(1.0, r2 * (1.0 + a_g))
                self.assertAlmostEqual(ax_p, ax_g, places=6)
                self.assertAlmostEqual(ay_p, ay_g, places=6)

    def test_cycles_to_gltf_exact_remapping_grid(self):
        from angelo_agent.studios.weathering.scratches_math import (
            cycles_principled_axes,
            cycles_to_gltf_anisotropy,
            encode_gltf_anisotropy_rgb,
            gltf_to_cycles_axes,
        )

        # Spot check canonical example from audit: r=0.2, A=1.0 -> rg~0.112468, s~0.339559
        rg, s = cycles_to_gltf_anisotropy(0.20, 1.0)
        self.assertAlmostEqual(rg, 0.112468265, places=6)
        self.assertAlmostEqual(s, 0.33955919, places=6)

        max_err = 0.0
        for ri in range(1, 51):
            r = ri / 50.0
            for ai in range(0, 51):
                a = ai / 50.0
                ax_c, ay_c = cycles_principled_axes(r, a)
                rg_i, s_i = cycles_to_gltf_anisotropy(r, a)
                at_g, ab_g = gltf_to_cycles_axes(rg_i, s_i)
                max_err = max(max_err, abs(ax_c - at_g), abs(ay_c - ab_g))
        self.assertLess(max_err, 1e-12)

        rgb = encode_gltf_anisotropy_rgb(math.pi / 2.0, s)
        self.assertAlmostEqual(rgb[0], 0.5, places=6)
        self.assertAlmostEqual(rgb[1], 1.0, places=6)
        self.assertAlmostEqual(rgb[2], s, places=6)

    def test_double_angle_preconversion_eliminates_quarter_weight_wrap_halo(self):
        import numpy as np
        from angelo_agent.studios.weathering.scratches_math import (
            decode_double_angle,
            preconvert_scalar_rotation_rgb_to_double_angle,
        )

        # Adjacent texels at 0.99 and 0.01 turns (nearly identical horizontal orientation 0 deg):
        # Naive 25%/75% linear blend gives 0.745 turns -> ~90-degree rotated halo!
        naive_quarter = 0.75 * 0.99 + 0.25 * 0.01
        self.assertAlmostEqual(naive_quarter, 0.745, places=3)  # Proves the scalar hazard

        # Double-angle preconversion produces coherent ~0-turn angle at ALL interpolation weights.
        rgba = np.array([
            0.99, 0.20, 1.0, 1.0,
            0.01, 0.20, 1.0, 1.0,
        ], dtype=np.float32)
        conv = preconvert_scalar_rotation_rgb_to_double_angle(rgba, 2, 1, rotate_90=False).reshape(1, 2, 4)
        for w in (0.0, 0.25, 0.5, 0.75, 1.0):
            r_blend = (1.0 - w) * float(conv[0, 0, 0]) + w * float(conv[0, 1, 0])
            g_blend = (1.0 - w) * float(conv[0, 0, 1]) + w * float(conv[0, 1, 1])
            turn, coh = decode_double_angle(r_blend, g_blend)
            # Distance from 0 mod 0.5 (axial symmetry) must remain <= 0.015 turns (< 5.4 deg), never ~0.25 (90 deg)!
            axial_dist = min(turn % 0.5, 0.5 - (turn % 0.5))
            self.assertLess(axial_dist, 0.015, f"wrap halo at weight={w}: turn={turn}")
            self.assertGreater(coh, 0.98)


class AnisotropicScratchesSchemaAndUITests(unittest.TestCase):
    def test_presets_schema_and_validation(self):
        from angelo_agent.studios.weathering.scratches_math import (
            SCRATCH_PRESETS,
            SCRATCH_PRESET_NAMES,
            resolve_scratch_config,
            validate_scratches_param,
        )
        from angelo_agent.studios.weathering.spec import WEATHERING_SCHEMA, validate_weathering_params

        self.assertEqual(len(SCRATCH_PRESETS), len(SCRATCH_PRESET_NAMES))
        self.assertIn("scratches", WEATHERING_SCHEMA["properties"])
        self.assertIn("effect", WEATHERING_SCHEMA["properties"])

        for pname in SCRATCH_PRESET_NAMES:
            cfg = resolve_scratch_config({"preset": pname})
            self.assertEqual(cfg["preset"], pname)
            self.assertGreater(cfg["width_m"], 0.0)
            self.assertGreater(cfg["length_m"], cfg["width_m"])

        # External image sources require scratches.image_source
        with self.assertRaises(ValueError) as ctx:
            validate_scratches_param({"source": "SCRATCH_RGB"})
        self.assertIn("WT_MISSING_SCRATCH_IMAGE", str(ctx.exception))

        # Valid weathering_ops scratch-only request passes schema validation
        validate_weathering_params({
            "operation": "APPLY_SHADER",
            "target_objects": ["o1"],
            "scratches": {"preset": "CIRCULAR_POLISH", "surface": "BASE", "amount": 0.6},
        })
        validate_weathering_params({
            "operation": "REMOVE",
            "effect": "SCRATCHES",
            "target_objects": ["o1"],
        })

    def test_pbr_paint_card_scratches_subtab_actions_and_sliders(self):
        from angelo_agent import pbr_paint_card as card_mod

        class _DummyHost:
            def redraw(self): pass
            def close(self, _r): pass

        class _DummySource:
            def __init__(self):
                self.calls = []
            def snapshot(self):
                return card_mod.Snapshot(
                    object_name="WatchCase", sc_applied=True, sc_preset="FINE_WIPE",
                    sc_badge="Cycles · Directional GGX", sc_amount=0.45,
                )
            def apply(self, action, preset, host=None, params=None):
                self.calls.append((action, preset, params))
                return (True, "success", "ok", "")

        src = _DummySource()
        card = card_mod.PbrPaintCard(src)
        host = _DummyHost()
        card.select_target_tab("SCRATCHES")
        self.assertEqual(card.active_tab, "WEATHERING")
        self.assertEqual(card.w_subtab, "SCRATCHES")

        card.act("sc_preset", "CIRCULAR_POLISH", host)
        self.assertEqual(card.sc_preset, "CIRCULAR_POLISH")
        card.act("w_apply_scratches", None, host)
        self.assertTrue(any(c[0] == "w_apply_scratches" for c in src.calls))
        card.act("w_sc_before_toggle", None, host)
        self.assertTrue(card.sc_before_active)
        card.act("w_remove_scratches", None, host)
        self.assertTrue(any(c[0] == "w_remove_scratches" for c in src.calls))

    def test_typed_shader_contract_and_discovery_budgets(self):
        from angelo_agent import (
            action_node_types,
            action_signature_card,
            agent_catalog_data,
            agent_discovery_guides,
            feature_guide,
            headless_mcp_contract,
            studio_profiles,
            v330_tools_registry,
        )

        # Principled typed contract includes Anisotropic Rotation, Tangent, and Coat Normal
        self.assertIn("Anisotropic Rotation", action_node_types._principled_inputs)
        bsdf_extra = action_node_types._extra_inputs["SHADER"]["BSDF_PRINCIPLED"]
        self.assertIn("Tangent", bsdf_extra)
        self.assertIn("Coat Normal", bsdf_extra)
        self.assertIn("TEX_ANGELO_SCRATCHES", action_node_types.SHADER_NODE_TYPES)
        self.assertIn("ShaderNodeTexAngeloScratches", v330_tools_registry._OFFLINE_NODES)

        # weathering_ops properly classified into Materials & lookdev profile
        self.assertEqual(
            action_signature_card.classify_domain("weathering_ops"),
            "Materials, Shaders & Compositor",
        )
        self.assertIn("weathering_ops", studio_profiles.STUDIO_PROFILES["lookdev"]["kinds"])

        # Feature guide & discovery reachability
        self.assertIn("anisotropic_scratches", {g.id for g in feature_guide.GUIDES})
        self.assertIn("weathering_ops", agent_catalog_data.ACTION_ALIASES["anisotropic_scratches"])
        self.assertIn("anisotropic_scratches", agent_discovery_guides._FEATURE_SYNONYMS["swirl_marks"])
        hits = agent_discovery_guides.search_feature_catalog("swirl marks")
        self.assertEqual(hits["matches"][0]["id"], "anisotropic_scratches")

        # Strict byte-budget ceilings
        core_card = headless_mcp_contract.build_core_signature_card()
        self.assertLessEqual(len(core_card.encode("utf-8")), 4096)

        cat = headless_mcp_contract.build_headless_manifest_standalone()
        cat_bytes = len(json.dumps(cat, separators=(",", ":")).encode("utf-8"))
        self.assertLessEqual(cat_bytes, headless_mcp_contract.MAX_HEADLESS_CATALOG_BYTES)

        w_sig = headless_mcp_contract.compact_kind_signature_entry("weathering_ops")
        w_bytes = len(json.dumps(w_sig, separators=(",", ":")).encode("utf-8"))
        self.assertLessEqual(w_bytes, headless_mcp_contract.MAX_TIER2_KIND_BYTES)
        self.assertIn("scratches", w_sig.get("params") or {})


if __name__ == "__main__":
    unittest.main()
