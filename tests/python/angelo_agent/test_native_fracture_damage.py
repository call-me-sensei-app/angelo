# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host (NO_NUMPY_OK) verification for Pillar 10 — Procedural Fracture & Edge Damage Studio."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import hashlib
import os
import sys
import unittest

_REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
_ADDONS = os.path.join(_REPO, "scripts", "addons_core")
if _ADDONS not in sys.path:
    sys.path.insert(0, _ADDONS)

from angelo_agent import (  # noqa: E402
    action_catalog,
    action_schema_types,
    action_v330_registry,
    agent_catalog_ux,
    fracture_damage_card as fcard,
    fracture_damage_spec as fspec,
)

NO_NUMPY_OK = (
    "angelo_agent.fracture_damage_presets",
    "angelo_agent.fracture_damage_spec",
    "angelo_agent.fracture_damage_card",
)


class _FakeSource:
    def __init__(self, initial=None, snap=None):
        self._init = dict(initial or {})
        self._snap = snap or fcard.FractureDamageSnapshot(
            object_name="StoneCube", has_modifier=True, is_manifold=True, method="AUTO", island_count=8,
        )
        self.calls = []

    def initial_state(self):
        return dict(self._init)

    def snapshot(self):
        return self._snap

    def apply(self, action, params):
        self.calls.append((action, dict(params)))
        return {"status": f"OK:{action}", "detail": "8 pieces"}


class _FakeHost:
    def __init__(self):
        self.redraws = 0
        self.closed = None

    def redraw(self):
        self.redraws += 1

    def close(self, reason):
        self.closed = reason


class TestNativeFractureDamage(unittest.TestCase):
    def test_bundled_asset_checksum_merkle_and_license(self):
        base = os.path.join(_ADDONS, "angelo_agent")
        blend_path = os.path.join(base, fspec.ASSET_REL_PATH)
        lic_path = os.path.join(base, "assets", "fracture_edge_damage_LICENSE.txt")
        self.assertTrue(os.path.isfile(blend_path), f"Missing {blend_path}")
        self.assertTrue(os.path.isfile(lic_path), f"Missing {lic_path}")
        with open(blend_path, "rb") as fh:
            digest = hashlib.sha256(fh.read()).hexdigest()
        self.assertEqual(digest, fspec.ASSET_SHA256)
        self.assertEqual(len(fspec.BUNDLE_MERKLE_SHA256), 64)
        with open(lic_path, "r", encoding="utf-8") as fh:
            lic_text = fh.read()
        self.assertIn("CC0", lic_text)
        self.assertIn("Jolan Huijskes", lic_text)
        self.assertIn(digest, lic_text)

    def test_socket_mapping_and_scale_adaptation(self):
        self.assertEqual(len(fspec.SOCKET_SPECS), 46)
        self.assertEqual(fspec.PARAM_TO_SOCKET["method"][0], "Socket_49")
        self.assertEqual(fspec.PARAM_TO_SOCKET["interior_material_slot"][0], "Socket_8")
        self.assertEqual(fspec.PARAM_TO_SOCKET["edge_damage_material_slot"][0], "Socket_60")

        # 5 cm tiny prop: damage_depth MUST be safely clamped so the prop never collapses!
        base_concrete = fspec.resolve_fracture_params({"preset": "CONCRETE_BLOCK"})
        tiny, adjs, warns = fspec.adapt_params_to_extent(base_concrete, (0.05, 0.05, 0.05))
        self.assertGreater(tiny["damage_depth"], -0.05 * 0.16 - 1e-5)
        self.assertTrue(len(adjs) >= 1)

        # Auto-solidify thin shell clamp
        thin, _, thin_warns = fspec.adapt_params_to_extent(
            base_concrete, (2.0, 2.0, 2.0), explicit_keys={"damage_depth"}, solidify_thickness=0.04,
        )
        self.assertGreaterEqual(thin["damage_depth"], -0.04 * 0.38 - 1e-5)
        self.assertTrue(len(thin_warns) >= 1)

        # Huge 20 m monument raises voxel floor safely
        huge_vox = fspec.compute_safe_voxel_size(0.012, (20.0, 20.0, 20.0), iterations=5, edge_subdivisions=2)
        self.assertGreaterEqual(huge_vox, 0.05)

    def test_presets_resolver_and_prospective_budget(self):
        for pname in fspec.PRESETS:
            res = fspec.resolve_fracture_params({"preset": pname})
            self.assertIn(res["method"], ("AUTO", "MANUAL"))
            self.assertGreaterEqual(res["voxel_size"], 0.012)
            work = fspec.estimate_fracture_work(
                enable_fracture=res["enable_fracture"], method=res["method"],
                iterations=res["iterations"], resolution=res["resolution"],
                edge_damage=res["edge_damage"], voxel_size=res["voxel_size"],
                edge_subdivisions=res["edge_subdivisions"],
            )
            self.assertLessEqual(work, fspec.MAX_FRACTURE_WORK, f"Preset {pname} exceeded budget: {work}")

        # Positive chip_depth maps to negative damage_depth; cut_orientation + BBOX center work
        man = fspec.resolve_fracture_params(
            {"preset": "CUSTOM", "method": "MANUAL", "chip_depth": 0.04, "cut_orientation": "DIAGONAL", "cut_center": "BBOX"},
            local_bbox_center=(0.0, 0.0, 1.25),
        )
        self.assertAlmostEqual(man["damage_depth"], -0.04, places=4)
        self.assertEqual(man["cut_rotation_deg"], [0.0, 35.0, 20.0])
        self.assertEqual(man["cut_position"], [0.0, 0.0, 1.25])

        # Extreme subdivision + tiny voxel exceeds budget prospectively
        extreme = fspec.estimate_fracture_work(
            enable_fracture=True, method="AUTO", iterations=8, resolution=100,
            edge_damage=True, voxel_size=0.012, edge_subdivisions=3, base_verts=2000,
        )
        self.assertGreater(extreme, fspec.MAX_FRACTURE_WORK)

    def test_schemas_registry_and_discovery_aliases(self):
        self.assertIn("fracture_edge_damage", action_v330_registry.V330_SCHEMAS)
        self.assertIn("fracture_bake_shards", action_v330_registry.V330_SCHEMAS)
        self.assertIn("fracture_edge_damage", action_catalog.ACTION_SCHEMAS)
        self.assertIn("fracture_bake_shards", action_catalog.ACTION_SCHEMAS)

        valid_apply = action_schema_types._validate(
            {"operation": "APPLY", "preset": "STONE_RUINS", "chip_depth": 0.03,
             "cut_orientation": "DIAGONAL", "interior_material_slot": 2, "edge_damage_material_slot": 3},
            fspec.FRACTURE_EDGE_DAMAGE_SCHEMA, "parameters",
        )
        self.assertEqual(valid_apply["preset"], "STONE_RUINS")
        self.assertAlmostEqual(valid_apply["chip_depth"], 0.03, places=4)

        valid_bake = action_schema_types._validate(
            {"add_rigid_body": True, "collision_shape": "MESH", "rigid_body_start": "DEACTIVATED",
             "overflow_policy": "LARGEST", "replace_existing": True},
            fspec.FRACTURE_BAKE_SHARDS_SCHEMA, "parameters",
        )
        self.assertEqual(valid_bake["collision_shape"], "MESH")
        self.assertEqual(valid_bake["rigid_body_start"], "DEACTIVATED")

        rules = fspec.fracture_damage_spec_rules()
        with self.assertRaises(ValueError):
            rules["fracture_edge_damage"]({"parameters": {"edge_mask_min": 0.5, "edge_mask_max": 0.2}})
        with self.assertRaises(ValueError):
            rules["fracture_edge_damage"]({"parameters": {"interior_material_slot": 2, "edge_damage_material_slot": 2}})

        # Natural artist/agent queries discover fracture verbs cleanly
        for query in ("chip concrete corners", "glowing magma cracks", "slice wall diagonally", "stone ruins"):
            hits = agent_catalog_ux.search_action_catalog(query, limit=6)
            kinds = [h["kind"] for h in hits["matches"]]
            self.assertIn("fracture_edge_damage", kinds, f"Query {query!r} missed fracture_edge_damage: {kinds}")

    def test_card_preset_dirty_update_and_rehydration(self):
        # 1. Scene-write guard includes 'preset'
        self.assertIn("preset", fcard.FractureDamageCard.scene_actions)

        # 2. Initial defaults match CONCRETE_BLOCK 100%
        src_empty = _FakeSource(snap=fcard.FractureDamageSnapshot(object_name="NewBox", has_modifier=False, is_manifold=True))
        card0 = fcard.FractureDamageCard(src_empty)
        concrete = fspec.resolve_fracture_params({"preset": "CONCRETE_BLOCK"})
        self.assertEqual(card0.iterations, concrete["iterations"])
        self.assertEqual(card0.edge_damage, concrete["edge_damage"])
        self.assertEqual(card0.material_style, concrete["material_style"])

        # 3. Preset selection sends full preset with reset=True (NEVER overwritten by CUSTOM!)
        host = _FakeHost()
        card0.act("preset", "STONE_RUINS", host)
        act_name, payload = src_empty.calls[-1]
        self.assertEqual(act_name, "apply_preset")
        self.assertEqual(payload["preset"], "STONE_RUINS")
        self.assertTrue(payload["reset"])

        # 4. Dirty-field UPDATE on existing modifier sends ONLY changed fields (preserves seed & gizmo!)
        src = _FakeSource(initial={"method": "MANUAL", "iterations": 3, "edge_damage": True, "mask_min_z": True})
        card = fcard.FractureDamageCard(src)
        card.act("slider", ("hairline_strength", 0.012), host)
        card.act("apply", None, host)
        act_name, payload = src.calls[-1]
        self.assertEqual(act_name, "apply")
        self.assertEqual(payload["operation"], "UPDATE")
        self.assertIn("hairline_strength", payload)
        self.assertNotIn("seed", payload)
        self.assertNotIn("cut_position", payload)
        self.assertNotIn("cut_rotation_deg", payload)

        # 5. Switching active object automatically rehydrates card & clears stale status!
        card.status = ("info", "Updated StoneCube", "8 pieces")
        src._snap = fcard.FractureDamageSnapshot(
            object_name="PillarB", has_modifier=True, is_manifold=True, method="AUTO", island_count=16,
            state_sig="pillar_b_sig",
            state_items=(("iterations", 5), ("edge_damage", False), ("material_style", "MOLTEN_GLOW")),
        )
        card.version()
        self.assertIsNone(card.status)
        self.assertEqual(card.iterations, 5)
        self.assertFalse(card.edge_damage)
        self.assertEqual(card.material_style, "MOLTEN_GLOW")

        card.act("cut_center", None, host)
        self.assertEqual(src.calls[-1][0], "cut_center")
        card.act("auto_solidify_apply", None, host)
        self.assertTrue(src.calls[-1][1]["auto_solidify"])
        card.act("bake_rigid_body", None, host)
        self.assertEqual(src.calls[-1][0], "bake_rigid_body")
        card.act("done", None, host)
        self.assertEqual(host.closed, "done")

    def test_every_chip_and_notice_kind_is_one_the_kit_draws(self):
        """A chip kind the kit does not know raised KeyError as soon as an object with the modifier was selected."""
        from angelo_agent import ui_kit_status
        for kind in (fcard.CHIP_DONE, fcard.CHIP_WARN, fcard.CHIP_LIVE):
            self.assertIn(kind, ui_kit_status.CHIP_KINDS)
        for kind in (fcard.INFO_KIND, fcard.ERROR_KIND):
            self.assertIn(kind, ui_kit_status.NOTICE_KINDS)


if __name__ == "__main__":
    unittest.main()
