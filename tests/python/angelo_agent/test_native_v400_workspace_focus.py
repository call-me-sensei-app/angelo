# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests for Angelo v4.0.0 Adaptive Workspace Focus artist discipline profiles."""

import suite_isolation  # noqa: F401

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
ADDON_PARENT = ROOT / "scripts/addons_core"
if str(ADDON_PARENT) not in sys.path:
    sys.path.insert(0, str(ADDON_PARENT))

from angelo_agent import (  # noqa: E402
    first_run,
    setup_card,
    shelves_migrator_spec as sms,
    studio_command_palette as pal,
    system_readiness,
    workspace_focus as wf,
)
from angelo_agent.ui_shell import StateBus, organize_group_page_rows  # noqa: E402
from angelo_agent.ui_shell.projections import project_v5_manifest  # noqa: E402


class WorkspaceFocusCoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="angelo-wf-")
        self.addCleanup(self.tmp.cleanup)
        self.cfg_dir = Path(self.tmp.name)
        wf.invalidate_focus_cache(self.cfg_dir)

    def test_all_seven_profiles_valid_and_no_numpy_importable(self):
        expected = {
            "ALL_AROUND",
            "VFX_FILM",
            "GAME_DEV",
            "CHARACTER_AVATAR",
            "ANIMATION_MOCAP",
            "ARCHVIZ_BIM",
            "PRODUCT_MAKER",
        }
        self.assertEqual(set(wf.VALID_PROFILE_IDS), expected)
        self.assertEqual(len(wf.FOCUS_PROFILES), 7)
        for pid in expected:
            prof = wf.get_profile(pid)
            self.assertEqual(prof.id, pid)
            self.assertTrue(prof.label and prof.short_label and prof.summary)
            self.assertTrue(prof.chat_examples)
            self.assertTrue(prof.starter_shelf)
            self.assertEqual(len(prof.starter_pie), 8)

        # Pure-stdlib NO_NUMPY_OK verification.
        code = (
            "import sys\n"
            "for banned in ('bpy', 'bmesh', 'mathutils', 'numpy'):\n"
            "    sys.modules[banned] = None\n"
            f"sys.path.insert(0, {str(ADDON_PARENT)!r})\n"
            "import angelo_agent.workspace_focus as wf\n"
            "assert len(wf.FOCUS_PROFILES) == 7\n"
            "print('WF_NO_NUMPY_OK')\n"
        )
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("WF_NO_NUMPY_OK", proc.stdout)

    def test_atomic_persistence_mtime_cache_and_statebus_notification(self):
        self.assertEqual(wf.active_profile_id(self.cfg_dir), "ALL_AROUND")

        bus = StateBus()
        seen = []

        class _Listener:
            def on_ev(self, ev):
                seen.append(ev)

        listener = _Listener()
        bus.subscribe(listener, ("PREF_UPDATE",), listener.on_ev)
        with mock.patch("angelo_agent.ui_shell.default_bus", return_value=bus):
            saved = wf.set_active_profile("VFX_FILM", ["GAME_DEV", "VFX_FILM", "BOGUS"], base_dir=self.cfg_dir)
        bus.flush()

        self.assertEqual(saved["primary"], "VFX_FILM")
        self.assertEqual(saved["secondary"], ["GAME_DEV"])
        self.assertEqual(wf.active_profile_id(self.cfg_dir), "VFX_FILM")
        self.assertEqual(wf.active_profile_ids(self.cfg_dir), ("VFX_FILM", "GAME_DEV"))
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0].kind, "PREF_UPDATE")
        self.assertEqual(dict(seen[0].payload).get("workspace_focus"), "VFX_FILM")

        # External edit bumps mtime and invalidates cache cleanly.
        cfg_file = wf.focus_config_path(self.cfg_dir)
        self.assertTrue(cfg_file.is_file())
        raw = json.loads(cfg_file.read_text(encoding="utf-8"))
        raw["primary"] = "ARCHVIZ_BIM"
        cfg_file.write_text(json.dumps(raw), encoding="utf-8")
        st = cfg_file.stat()
        os.utime(cfg_file, (st.st_atime + 2.0, st.st_mtime + 2.0))
        self.assertEqual(wf.active_profile_id(self.cfg_dir), "ARCHVIZ_BIM")

        # Corrupt JSON falls back safely without crashing.
        cfg_file.write_text("{not-valid-json", encoding="utf-8")
        os.utime(cfg_file, (st.st_atime + 4.0, st.st_mtime + 4.0))
        self.assertEqual(wf.active_profile_id(self.cfg_dir), "ALL_AROUND")

    def test_ranking_prioritizes_without_hiding_any_command_or_row(self):
        all_cmds = pal.STUDIO_COMMANDS
        self.assertGreaterEqual(len(all_cmds), 25)
        for pid in wf.VALID_PROFILE_IDS:
            ranked = pal.search_studio_commands("", profile_id=pid)
            self.assertEqual({c["id"] for c in ranked}, {c["id"] for c in all_cmds}, f"{pid} hid a command!")

        # VFX_FILM brings VFX/Light Mixer/Takes/Pipeline to the top of empty search.
        vfx_top = [c["id"] for c in pal.search_studio_commands("", profile_id="VFX_FILM")[:6]]
        self.assertTrue(any(cid in vfx_top for cid in ("light_mixer", "takes", "v30_pipeline")), vfx_top)

        # GAME_DEV brings game_dev_kit to the top.
        game_top = [c["id"] for c in pal.search_studio_commands("", profile_id="GAME_DEV")[:5]]
        self.assertIn("game_dev_kit", game_top)

        # Preferred tabs map cleanly to exact canonical lowercase StudioTab.id values.
        self.assertEqual(wf.preferred_tab_for("light_mixer", "VFX_FILM"), "vfx")
        self.assertEqual(wf.preferred_tab_for("takes", "VFX_FILM"), "vfx_layers")
        self.assertEqual(wf.preferred_tab_for("v30_pipeline", "VFX_FILM"), "vfx_pipeline")
        self.assertEqual(wf.preferred_tab_for("light_mixer", "ALL_AROUND"), "")

        # Every pinned_studios ID must exist in STUDIO_COMMANDS, and every preferred_tab must match a real StudioTab.id!
        from angelo_agent.ui_shell.registry import default_registry
        valid_cmd_ids = {c["id"] for c in all_cmds}
        reg = default_registry()
        tabs_by_card = {
            d.card_kind: {t.id for t in d.tabs}
            for d in reg.core() if d.tabs
        }
        for prof in wf.FOCUS_PROFILES:
            for sid in prof.pinned_studios:
                self.assertIn(sid, valid_cmd_ids, f"{prof.id} pinned_studios has invalid id {sid!r}")
            for ck, tid in prof.preferred_tabs:
                self.assertIn(ck, tabs_by_card, f"{prof.id} preferred_tabs unknown card_kind {ck!r}")
                self.assertIn(tid, tabs_by_card[ck], f"{prof.id} preferred_tab ({ck!r}, {tid!r}) not in {tabs_by_card[ck]}")

        # + menu intent section ordering preserves every single row while prioritizing active profile sections.
        model_rows = [
            {"kind": "row", "value": fid, "feature": fid, "label": fid}
            for fid in ("pro_scene", "retopology", "fracture_damage", "pbr_paint", "char_studio",
                        "mograph_fields", "v30_fluids", "arch_cad", "jewelry_studio")
        ]
        default_grouped = organize_group_page_rows("model", model_rows, profile_id="ALL_AROUND")
        arch_grouped = organize_group_page_rows("model", model_rows, profile_id="ARCHVIZ_BIM")
        self.assertEqual(
            {r["value"] for r in arch_grouped if r["kind"] == "row"},
            {r["value"] for r in default_grouped if r["kind"] == "row"},
        )
        arch_first_sec = next(r["label"] for r in arch_grouped if r["kind"] == "section")
        self.assertIn("Arch", arch_first_sec)

    def test_starter_shelves_and_pie_strictly_obey_safe_allowlist(self):
        for pid in wf.VALID_PROFILE_IDS:
            cfg = wf.starter_shelves_config_for(pid)
            self.assertIn("shelves", cfg)
            self.assertIn("pie", cfg)
            self.assertEqual(len(cfg["pie"]), 8)
            for shelf_name, items in cfg["shelves"].items():
                for item in items:
                    self.assertTrue(
                        sms.is_safe_shelf_operator(item["operator"]),
                        f"{pid} shelf {shelf_name!r} operator {item['operator']!r} not in safe allowlist",
                    )
            for slot in cfg["pie"]:
                if slot.get("operator"):
                    self.assertTrue(
                        sms.is_safe_shelf_operator(slot["operator"]),
                        f"{pid} pie operator {slot['operator']!r} not in safe allowlist",
                    )

        # Non-destructive merge preserves user-created custom shelves while adding & activating profile starter shelf.
        existing = {
            "version": 1,
            "active_shelf": "My Studio Favorites",
            "shelves": {
                "My Studio Favorites": [{"label": "Bevel", "operator": "mesh.bevel"}],
            },
            "pie": wf.starter_shelves_config_for("ALL_AROUND")["pie"],
        }
        merged = wf.merge_starter_shelves_config(existing, "VFX_FILM")
        self.assertIn("My Studio Favorites", merged["shelves"])
        self.assertEqual(merged["active_shelf"], wf.get_profile("VFX_FILM").starter_shelf_name)
        self.assertIn(wf.get_profile("VFX_FILM").starter_shelf_name, merged["shelves"])

    def test_first_run_suggestions_migrator_readiness_and_v5_manifest(self):
        # Default ALL_AROUND keeps exact legacy EXAMPLES + GENERATION_EXAMPLES unchanged.
        self.assertEqual(first_run.suggestions("ALL_AROUND"), first_run.EXAMPLES + first_run.GENERATION_EXAMPLES)
        vfx_sugg = first_run.suggestions("VFX_FILM")
        self.assertGreaterEqual(len(vfx_sugg), 3)
        self.assertNotEqual(vfx_sugg, first_run.EXAMPLES + first_run.GENERATION_EXAMPLES)

        # Migrator ranking never drops entries and puts VFX concepts first for VFX_FILM.
        all_entries = sms.search_migrator_guide("", profile_id="ALL_AROUND")
        vfx_entries = sms.search_migrator_guide("", profile_id="VFX_FILM")
        self.assertEqual(len(vfx_entries), len(all_entries))
        self.assertTrue(any("nuke" in e["concept"].lower() or "aces" in e["concept"].lower() or "stmap" in e["concept"].lower()
                            for e in vfx_entries[:6]))

        # System readiness reports workspace_focus read-only.
        with mock.patch("angelo_agent.workspace_focus.focus_config_path", return_value=self.cfg_dir / wf.FOCUS_FILE):
            wf.set_active_profile("VFX_FILM", base_dir=self.cfg_dir, notify_bus=False)
            snap = system_readiness.snapshot(domains=("workspace_focus",))
            self.assertIn("workspace_focus", snap)
            self.assertEqual(snap["workspace_focus"]["primary"], "VFX_FILM")
            compact = system_readiness.compact_capabilities_summary()
            self.assertEqual(compact["workspace_focus"]["primary"], "VFX_FILM")

        # v5 manifest advertises all 7 workspace_focus_profiles.
        manifest = project_v5_manifest()
        self.assertEqual(len(manifest["workspace_focus_profiles"]), 7)
        self.assertEqual({p["id"] for p in manifest["workspace_focus_profiles"]}, set(wf.VALID_PROFILE_IDS))

    def test_setup_card_focus_picker_saves_on_continue_and_skips_on_escape(self):
        saved = []

        class _Env:
            def language(self):
                return "en_US"

            def languages(self):
                return [("en_US", "English")]

            def look(self):
                return "dark"

            def workspace_focus(self):
                return "ALL_AROUND"

            def set_workspace_focus(self, pid):
                saved.append(pid)

            def import_source(self):
                return (None, None)

            def apps_menu_offer(self):
                return False

            def get(self, _key, default=None):
                return default

        class _Host:
            def __init__(self):
                self.closed_how = None
                self.redraws = 0

            def close(self, how):
                self.closed_how = how

            def redraw(self):
                self.redraws += 1

        # Escape closes open focus popover first, then skips without saving focus.
        host_esc = _Host()
        card_esc = setup_card.SetupCard(_Env(), lambda _done: None)
        card_esc.act("focus_menu", None, host_esc)
        self.assertTrue(card_esc.focus_open)
        card_esc.act("escape", None, host_esc)
        self.assertFalse(card_esc.focus_open)
        self.assertIsNone(host_esc.closed_how)
        card_esc.act("focus", "VFX_FILM", host_esc)
        card_esc.act("escape", None, host_esc)
        self.assertEqual(host_esc.closed_how, "skip")
        self.assertEqual(saved, [])

        # Continue persists selected focus.
        host_ok = _Host()
        done_calls = []
        card_ok = setup_card.SetupCard(_Env(), lambda res: done_calls.append(res))
        card_ok.act("focus", "VFX_FILM", host_ok)
        card_ok.act("continue", None, host_ok)
        card_ok.closed(host_ok.closed_how)
        self.assertEqual(saved, ["VFX_FILM"])
        self.assertEqual(done_calls, ["save"])


if __name__ == "__main__":
    unittest.main()
