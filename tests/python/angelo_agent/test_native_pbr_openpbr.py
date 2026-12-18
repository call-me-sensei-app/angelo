# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host tests for L1 (3D PBR Paint) & L2 (OpenPBR, MaterialX .mtlx XML, POM specs & cards) (NO_NUMPY_OK)."""

import suite_isolation  # noqa: F401

import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import card_keep_clear, card_kit as kit, ui_text  # noqa: E402
from angelo_agent.action_catalog import validate_operation  # noqa: E402
from angelo_agent.materialx_io import openpbr_to_mtlx_xml, parse_mtlx_xml  # noqa: E402
from angelo_agent.openpbr_card import OpenPbrCard, Snapshot as OpenPbrSnap  # noqa: E402
from angelo_agent.openpbr_spec import OPENPBR_PRESETS  # noqa: E402
from angelo_agent.pbr_paint_card import PbrPaintCard, Snapshot as PaintSnap  # noqa: E402
from angelo_agent.pbr_paint_spec import SMART_MATERIAL_PRESETS  # noqa: E402
from test_native_cloth_refit import VIEW  # noqa: E402

MESH = "obj:" + "b" * 32 + ":0"
SCENE = "scn:" + "c" * 32 + ":0"


class FakeHost:
    def __init__(self):
        self.closed = None
        self.redraws = 0

    def close(self, reason):
        self.closed = reason

    def redraw(self):
        self.redraws += 1


class FakePaintSource:
    def __init__(self):
        self.calls = []

    def snapshot(self):
        return PaintSnap(object_name="HeroArmor", layer_count=3, keep_clear=card_keep_clear.NOTHING)

    def apply(self, action, preset, _host=None, params=None):
        self.calls.append((action, preset))
        self.last_params = params
        return (True, "success", "Updated", "")


class FakeOpenPbrSource:
    def __init__(self):
        self.calls = []

    def snapshot(self):
        return OpenPbrSnap(object_name="HeroArmor", material_name="SteelOpenPBR", keep_clear=card_keep_clear.NOTHING)

    def apply(self, action, preset, _host=None, params=None):
        self.calls.append((action, preset))
        self.last_params = params
        return (True, "success", "Applied", "")


class PbrAndOpenPbrHostTests(unittest.TestCase):
    def test_l1_pbr_paint_schema_and_validation(self):
        op = validate_operation({
            "kind": "pbr_paint_layer",
            "target": MESH,
            "parameters": {"operation": "APPLY_SMART_MATERIAL", "smart_preset": "WORN_STEEL", "resolution": 256},
        })
        self.assertEqual(op["parameters"]["smart_preset"], "WORN_STEEL")
        self.assertIn("ANIME_FABRIC_WEAVE", SMART_MATERIAL_PRESETS)

        with self.assertRaises(ValueError):
            validate_operation({"kind": "pbr_paint_layer", "target": MESH, "parameters": {"operation": "UPDATE_LAYER"}})
        with self.assertRaises(ValueError):
            validate_operation({
                "kind": "pbr_paint_layer", "target": MESH,
                "parameters": {"operation": "REORDER_LAYER", "layer_name": "Base"},
            })

    def test_l2_openpbr_materialx_pom_schemas(self):
        op_m = validate_operation({
            "kind": "openpbr_material",
            "target": MESH,
            "parameters": {"operation": "APPLY_PRESET", "preset": "SOAP_FILM_IRIDESCENT"},
        })
        self.assertEqual(op_m["parameters"]["preset"], "SOAP_FILM_IRIDESCENT")
        self.assertGreater(OPENPBR_PRESETS["SOAP_FILM_IRIDESCENT"]["thin_film_thickness"], 0.0)

        op_p = validate_operation({
            "kind": "parallax_occlusion_map",
            "target": MESH,
            "parameters": {"operation": "INSTALL_POM", "depth_scale": 0.05, "steps": 16, "self_shadow": True},
        })
        self.assertEqual(op_p["parameters"]["steps"], 16)

        with self.assertRaises(ValueError):
            validate_operation({"kind": "materialx_io", "target": SCENE, "parameters": {"operation": "IMPORT_MTLX"}})

    def test_materialx_xml_roundtrip_and_xxe_refusal(self):
        params = dict(OPENPBR_PRESETS["ANODIZED_METAL"])
        params["base_weight"] = 0.92
        params["geometry_thin_walled"] = True
        xml_txt = openpbr_to_mtlx_xml("Test_Armor_Shader", params)
        self.assertIn('<materialx version="1.39">', xml_txt)
        self.assertIn("<open_pbr_surface", xml_txt)

        parsed = parse_mtlx_xml(xml_txt)
        self.assertEqual(parsed["material_name"], "Test_Armor_Shader")
        self.assertAlmostEqual(parsed["params"]["base_metalness"], 0.94, places=4)
        self.assertAlmostEqual(parsed["params"]["base_weight"], 0.92, places=4)
        self.assertTrue(parsed["params"]["geometry_thin_walled"])

        with self.assertRaises(ValueError):
            parse_mtlx_xml('<!DOCTYPE foo [<!ENTITY xxe "bad">]><materialx><open_pbr_surface/></materialx>')

    def test_cards_layout_ltr_rtl_and_actions(self):
        for card_cls, src_cls, btn in (
            (PbrPaintCard, FakePaintSource, "apply_smart"),
            (OpenPbrCard, FakeOpenPbrSource, "install_pom"),
        ):
            src = src_cls()
            card = card_cls(src)
            host = FakeHost()
            for rtl in (False, True):
                with mock.patch.object(ui_text, "is_rtl", return_value=rtl):
                    plan = card.layout(VIEW, 1280, 800, 1.0, kit.UiState())
                    self.assertGreater(plan.card[2], 200)
                    self.assertLessEqual(plan.card[2], 535)
            card.act(btn, None, host)
            self.assertEqual(src.calls[0][0], btn)
            self.assertIsNotNone(card.status)
            card.act("done", None, host)
            self.assertEqual(host.closed, "done")


if __name__ == "__main__":
    unittest.main()
