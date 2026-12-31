# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Dependency-free host tests for Custom Shelves / Pie Menu Editor & Workflow Migrator Coach (no bpy, no numpy)."""

import suite_isolation  # noqa: F401

import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import (  # noqa: E402
    card_kit as kit,
    custom_shelves_store as store,
    shelves_migrator_card as card_mod,
    shelves_migrator_spec as spec,
    ui_text,
)
from test_native_cloth_refit import VIEW  # noqa: E402


class FakeHost:
    def __init__(self):
        self.closed = None
        self.redraws = 0

    def close(self, reason):
        self.closed = reason

    def redraw(self):
        self.redraws += 1


class ShelvesMigratorSpecTests(unittest.TestCase):
    def test_safe_operator_allowlist_blocks_grants_and_scripts(self):
        # Allowed safe scene/card operators
        self.assertTrue(spec.is_safe_shelf_operator("angelo.mesh_set_flow"))
        self.assertTrue(spec.is_safe_shelf_operator("angelo.takes_card"))
        self.assertTrue(spec.is_safe_shelf_operator("angelo.toggle_proportional_edit"))
        self.assertTrue(spec.is_safe_shelf_operator("object.shade_smooth"))
        self.assertTrue(spec.is_safe_shelf_operator("mesh.bevel"))
        self.assertTrue(spec.is_safe_shelf_operator("view3d.localview"))
        self.assertFalse(hasattr(spec, "SAFE_BLENDER_PREFIXES"))

        # Blocked grants, system, file, script, destructive/export/IO, and malformed strings
        for bad in (
            "angelo.settings",
            "angelo.ai_render",
            "angelo.forget_agent_changes",
            "angelo.external_app_connect",
            "angelo.execute_python",
            "wm.open_mainfile",
            "script.python_file_run",
            "preferences.addon_enable",
            "object.delete",
            "object.unlink_data",
            "mesh.delete",
            "uv.export_layout",
            "anim.keying_set_export",
            "mesh.bevel; import os",
            "",
        ):
            self.assertFalse(spec.is_safe_shelf_operator(bad), f"Should reject {bad!r}")

    def test_json_persistence_sanitizes_unsafe_entries(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = store.load_shelves(base_dir=tmp)
            cfg = spec.add_shelf_item(cfg, "My Studio", "Smooth Shade", "object.shade_smooth")
            cfg = spec.set_pie_slot(cfg, 0, "Metric UV", "angelo.uv_real_world_scale")
            store.save_shelves(cfg, base_dir=tmp)

            # Inject malicious entry directly on disk and verify load_shelves strips it cleanly
            path = store.shelves_config_path(base_dir=tmp)
            raw = path.read_text(encoding="utf-8").replace(
                '"angelo.uv_real_world_scale"', '"wm.quit_blender"'
            )
            path.write_text(raw, encoding="utf-8")

            reloaded = store.load_shelves(base_dir=tmp)
            self.assertIn("My Studio", reloaded["shelves"])
            pie_ops = [it["operator"] for it in reloaded["pie"]]
            self.assertNotIn("wm.quit_blender", pie_ops)

            with self.assertRaises(ValueError):
                spec.add_shelf_item(reloaded, "My Studio", "Bad", "angelo.settings")

            # Test shelf CRUD, reorder, and mtime-cached load_shelves
            cfg2 = spec.create_shelf(reloaded, "Sculpting")
            cfg2 = spec.add_shelf_item(cfg2, "Sculpting", "A", "angelo.mesh_set_flow")
            cfg2 = spec.add_shelf_item(cfg2, "Sculpting", "B", "angelo.volume_sdf_build")
            cfg2 = spec.reorder_shelf_item(cfg2, "Sculpting", 1, -1)
            self.assertEqual([i["label"] for i in cfg2["shelves"]["Sculpting"]], ["B", "A"])
            cfg2 = spec.rename_shelf(cfg2, "Sculpting", "Sculpt Kit")
            self.assertIn("Sculpt Kit", cfg2["shelves"])
            self.assertEqual(cfg2["active_shelf"], "Sculpt Kit")
            cfg2 = spec.delete_shelf(cfg2, "Sculpt Kit")
            self.assertNotIn("Sculpt Kit", cfg2["shelves"])
            store.save_shelves(cfg2, base_dir=tmp)

            reads = {"n": 0}
            orig_rt = Path.read_text

            def _cnt(p, *a, **kw):
                if p.name == store.SHELVES_FILE:
                    reads["n"] += 1
                return orig_rt(p, *a, **kw)

            with mock.patch.object(Path, "read_text", _cnt):
                _ = store.load_shelves(base_dir=tmp)
                _ = store.load_shelves(base_dir=tmp)
            self.assertEqual(reads["n"], 0)

    def test_workflow_migrator_coach_search_and_clean_room(self):
        all_entries = spec.search_migrator_entries("", "ALL")
        self.assertGreaterEqual(len(all_entries), 18)

        iso = spec.search_migrator_entries("isolate")
        self.assertEqual(iso[0]["operator"], "view3d.localview")
        soft = spec.search_migrator_entries("soft selection")
        self.assertEqual(soft[0]["operator"], "angelo.toggle_proportional_edit")

        retopo = spec.search_migrator_guide("retopo")
        self.assertTrue(any(e["operator"] == "angelo.retopo_surface_draw" for e in retopo))

        uv = spec.search_migrator_guide("tile size", category="CAD_ARCHITECTURAL")
        self.assertEqual(len(uv), 1)
        self.assertEqual(uv[0]["operator"], "angelo.uv_real_world_scale")

        space = spec.search_migrator_guide("zero pop", category="ANIMATION_LAYOUT")
        self.assertEqual(len(space), 1)
        self.assertEqual(space[0]["operator"], "angelo.anim_space_switch")


class ShelvesMigratorCardTests(unittest.TestCase):
    def test_card_ltr_rtl_and_actions(self):
        calls = []
        snap = card_mod.Snapshot(
            active_shelf="Modeling Essentials",
            shelf_names=("Modeling Essentials", "Lookdev & Render"),
            items=(("Set Flow", "angelo.mesh_set_flow"), ("Volume SDF", "angelo.volume_sdf_build")),
        )
        src = types.SimpleNamespace(
            snapshot=lambda: snap,
            apply=lambda action, value, host: (calls.append((action, value)) or True, "success", action, ""),
        )
        card = card_mod.ShelvesMigratorCard(src)
        host = FakeHost()
        for rtl in (False, True):
            with self.subTest(rtl=rtl), mock.patch.object(ui_text, "is_rtl", lambda: rtl):
                plan = card.layout(VIEW, 1280, 800, 1.0, kit.UiState())
                self.assertGreater(plan.card[2], 200)
                self.assertLessEqual(plan.card[3], 640)
        card.act("select_shelf", "Lookdev & Render", host)
        card.act("run_item", "angelo.mesh_set_flow", host)
        card.act("open_pie", None, host)
        card.act("create_shelf", None, host)
        card.act("toggle_edit", None, host)
        edit_plan = card.layout(VIEW, 1280, 1000, 1.0, kit.UiState())   # The open editor whole (it scrolls at 800).
        self.assertIn("edit_index", edit_plan.hit_actions())
        edit_vals = [val for _rect, act, val in edit_plan.hits if act == "edit_index"]
        self.assertIn(1, edit_vals)
        card.act("edit_index", 1, host)
        self.assertEqual(card.edit_index, 1)
        card.act("move_item_up", None, host)
        self.assertEqual(card.edit_index, 0)
        card.act("pie_slot", "3", host)
        card.act("pin_pie_tool", "angelo.takes_card", host)
        card.act("move_item_down", 0, host)
        card.act("reset_shelves", None, host)
        card.act("toggle_migrator", None, host)
        card.act("category", "LOOKDEV_RENDER", host)
        card.act("filter_query", "light", host)
        card.act("done", None, host)
        self.assertEqual(host.closed, "done")
        self.assertIn(("pin_pie_tool", {"operator": "angelo.takes_card", "slot": 2}), calls)
        self.assertIn(("move_item_up", 1), calls)
        self.assertEqual(len(calls), 8)


if __name__ == "__main__":
    unittest.main()
