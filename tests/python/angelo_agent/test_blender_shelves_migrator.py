# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Real Blender 5.3 background integration suite for Custom Shelves / Pie Menu & Workflow Migrator Coach (Lane L8)."""

import os, sys  # noqa: E401
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: never sees a real provider login.

import json
import tempfile
import traceback
from pathlib import Path
from unittest import mock

import addon_utils
import bpy

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-shelves-migrator-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)
REPORT = OUT / "shelves-migrator.json"

from angelo_agent import (  # noqa: E402
    card_kit as kit,
    custom_shelves_store as store,
    shelves_migrator_card as card_mod,
    shelves_migrator_spec as spec,
    shelves_migrator_ui as sm_ui,
    ui,
)
from test_native_cloth_refit import VIEW  # noqa: E402

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False


def _op_registered(op_id):
    return store.is_operator_registered(op_id)


def main():
    checks = {}
    details = {}
    try:
        bpy.ops.wm.read_factory_settings(use_empty=True)

        # 1. Dynamic pie menu & operators registered via real .get_rna_type() (never hasattr tautology!)
        checks["pie_menu_registered"] = hasattr(bpy.types, "ANGELO_MT_custom_pie")
        checks["shelf_ops_registered"] = (
            _op_registered("angelo.shelf_run_item")
            and _op_registered("angelo.custom_pie_open")
            and _op_registered("angelo.shelves_migrator_card")
            and _op_registered("angelo.toggle_proportional_edit")
            and not _op_registered("angelo.definitely_nonexistent_op_xyz")
        )

        # 2. JSON persistence round-trip, reorder, create/rename/delete shelf, and pie slot 3 (not 8!)
        store.reset_shelves()
        cfg = store.load_shelves()
        cfg = spec.create_shelf(cfg, "Pipeline QA")
        cfg = spec.add_shelf_item(cfg, "Pipeline QA", "Real-World UV", "angelo.uv_real_world_scale")
        cfg = spec.add_shelf_item(cfg, "Pipeline QA", "Set Flow", "angelo.mesh_set_flow")
        cfg = spec.reorder_shelf_item(cfg, "Pipeline QA", 1, -1)
        cfg = spec.set_pie_slot(cfg, 2, "Light Mixer", "angelo.light_mixer_setup")
        store.save_shelves(cfg)
        reloaded = store.load_shelves()
        checks["json_persistence_roundtrip"] = (
            "Pipeline QA" in reloaded["shelves"]
            and reloaded["shelves"]["Pipeline QA"][0]["operator"] == "angelo.mesh_set_flow"
            and reloaded["shelves"]["Pipeline QA"][1]["operator"] == "angelo.uv_real_world_scale"
            and reloaded["pie"][2]["operator"] == "angelo.light_mixer_setup"
            and reloaded["pie"][7]["operator"] != "angelo.light_mixer_setup"
        )

        # 2b. Cached load_shelves performs ZERO extra file reads when unchanged
        read_calls = {"n": 0}
        orig_read_text = Path.read_text

        def _counting_read(self, *a, **kw):
            if self.name == store.SHELVES_FILE:
                read_calls["n"] += 1
            return orig_read_text(self, *a, **kw)

        with mock.patch.object(Path, "read_text", _counting_read):
            _ = store.load_shelves()
            _ = store.load_shelves()
            _ = store.load_shelves()
        checks["load_shelves_mtime_cached_zero_reads"] = read_calls["n"] == 0
        details["cached_read_calls"] = read_calls["n"]

        # 2c. Card pie slot picker writes slot 3 (index 2), NOT slot 8
        src = sm_ui._ShelvesSource()
        card = card_mod.ShelvesMigratorCard(src)
        src.card = card

        class _Host:
            def close(self, _r): pass
            def redraw(self): pass

        card.act("pie_slot", "3", _Host())
        card.act("pin_pie_tool", "angelo.takes_card", _Host())
        after_pin = store.load_shelves()
        checks["card_pie_slot_3_wired"] = (
            after_pin["pie"][2]["operator"] == "angelo.takes_card"
            and after_pin["pie"][7]["operator"] != "angelo.takes_card"
        )

        # 2d. Live ShelvesMigratorCard emits clickable "edit_index" hit actions and reorders selected item
        card.act("toggle_edit", None, _Host())
        edit_plan = card.layout(VIEW, 1280, 800, 1.0, kit.UiState())
        edit_hits = [val for _rect, act, val in edit_plan.hits if act == "edit_index"]
        before_order = [it["operator"] for it in store.load_shelves()["shelves"]["Pipeline QA"]]
        card.act("edit_index", 1, _Host())
        card.act("move_item_up", None, _Host())
        after_order = [it["operator"] for it in store.load_shelves()["shelves"]["Pipeline QA"]]
        checks["card_edit_index_hit_and_reorder"] = (
            "edit_index" in edit_plan.hit_actions()
            and 1 in edit_hits
            and len(before_order) >= 2
            and after_order[0] == before_order[1]
            and after_order[1] == before_order[0]
        )

        # 3. Safe shelf operator runs cleanly on a real Blender mesh & Object-mode proportional edit toggles use_proportional_edit_objects
        bpy.ops.mesh.primitive_plane_add(size=2.0)
        plane = bpy.context.active_object
        bpy.context.view_layer.objects.active = plane
        plane.select_set(True)
        res_ok = bpy.ops.angelo.shelf_run_item(operator_idname="angelo.uv_real_world_scale")
        checks["safe_shelf_operator_executes"] = "FINISHED" in res_ok

        ts = bpy.context.scene.tool_settings
        ts.use_proportional_edit = False
        ts.use_proportional_edit_objects = True
        res_prop_off = bpy.ops.angelo.shelf_run_item(operator_idname="angelo.toggle_proportional_edit")
        off_obj = bool(ts.use_proportional_edit_objects)
        off_edit = bool(ts.use_proportional_edit)
        res_prop_on = bpy.ops.angelo.shelf_run_item(operator_idname="angelo.toggle_proportional_edit")
        on_obj = bool(ts.use_proportional_edit_objects)
        on_edit = bool(ts.use_proportional_edit)
        checks["proportional_edit_operator_toggles"] = (
            "FINISHED" in res_prop_off
            and "FINISHED" in res_prop_on
            and off_obj is False
            and off_edit is False
            and on_obj is True
            and on_edit is True
        )

        # 4. Guarded / risky operators are strictly refused at spec AND runtime (B21 closed allowlist)
        risky_ops = (
            "angelo.settings",
            "wm.quit_blender",
            "anim.keying_set_export",
            "mesh.delete",
            "uv.export_layout",
            "object.unlink_data",
            "object.delete",
        )
        risky_spec_ok = all(not spec.is_safe_shelf_operator(op) for op in risky_ops)
        risky_runtime_ok = True
        for bad_op in risky_ops:
            try:
                r = bpy.ops.angelo.shelf_run_item(operator_idname=bad_op)
                if "CANCELLED" not in r:
                    risky_runtime_ok = False
            except RuntimeError:
                pass
        checks["unsafe_and_risky_operators_refused"] = risky_spec_ok and risky_runtime_ok

        # 4b. CANCELLED operator is NEVER masked as success
        bpy.ops.object.select_all(action="DESELECT")
        bpy.context.view_layer.objects.active = None
        ok_cancel, _detail = store.run_safe_shelf_operator("angelo.uv_real_world_scale")
        checks["cancelled_operator_not_masked"] = ok_cancel is False

        # 5. Reset starter shelves restores clean defaults
        reset_cfg = store.reset_shelves()
        checks["reset_restores_starter_shelves"] = (
            "Modeling Essentials" in reset_cfg["shelves"]
            and "Pipeline QA" not in reset_cfg["shelves"]
            and len(reset_cfg["pie"]) == 8
        )

        # 6. Every starter shelf, pie, and migrator operator is registered via .get_rna_type()
        missing_ops = []
        for s_items in reset_cfg["shelves"].values():
            for it in s_items:
                if not _op_registered(it["operator"]):
                    missing_ops.append(it["operator"])
        for it in reset_cfg["pie"]:
            if not _op_registered(it["operator"]):
                missing_ops.append(it["operator"])
        for entry in spec.WORKFLOW_MIGRATOR_ENTRIES:
            if not _op_registered(entry["operator"]):
                missing_ops.append(entry["operator"])
        checks["all_starter_pie_and_migrator_ops_registered"] = len(missing_ops) == 0
        details["missing_ops"] = missing_ops

        # 7. Workflow Migrator Coach B13 fixes verified
        iso = spec.search_migrator_entries("isolate")
        soft = spec.search_migrator_entries("soft selection")
        checks["migrator_b13_fixes_exact"] = (
            len(iso) >= 1
            and iso[0]["operator"] == "view3d.localview"
            and iso[0]["operator"] != "angelo.tidy_mesh"
            and len(soft) >= 1
            and soft[0]["operator"] == "angelo.toggle_proportional_edit"
            and soft[0]["operator"] != "mesh.select_mode"
        )

        success = all(checks.values())
    except Exception:
        details["traceback"] = traceback.format_exc()
        success = False

    REPORT.write_text(json.dumps({"success": success, "checks": checks, "details": details}, indent=2))
    print("SHELVES MIGRATOR CHECKS:", json.dumps(checks, indent=2))
    if not success:
        print("SHELVES MIGRATOR DETAILS:", json.dumps(details, indent=2))
        sys.exit(1)
    print("ANGELO_SHELVES_MIGRATOR_TEST_OK")


if __name__ == "__main__":
    main()
