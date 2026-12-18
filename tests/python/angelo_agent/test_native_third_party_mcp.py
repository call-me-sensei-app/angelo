# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Third-party Blender MCP detection, warn-once notice, and 1-click Settings switch. Host tests (no Blender)."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).
from host_waits import CAP_S  # noqa: E402  A completion wait's cap: only a hang reaches it.

import json
import os
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

import angelo_guard_twin  # noqa: E402
from angelo_agent import (  # noqa: E402
    card_kit as kit,
    connect_settle,
    external_clients,
    external_setup,
    grant_authority,
    grant_guard,
    managed_policy,
    providers_page_layout,
    third_party_mcp,
    third_party_mcp_notice,
)
from angelo_agent.managed_policy import Policy  # noqa: E402
from test_native_notice_cards import FakeView  # noqa: E402


class DetectionTests(unittest.TestCase):
    def setUp(self):
        third_party_mcp.reset_cache()
        self.addCleanup(third_party_mcp.reset_cache)

    def test_detects_legacy_and_extension_third_party_mcp_addons(self):
        positives = [
            ("blender_mcp", {"name": "Blender MCP", "description": "Connect Blender to Claude via MCP"}, False),
            ("blendermcp", {"name": "BlenderMCP"}, False),
            ("blender_mcp_addon", {}, False),
            ("mcp_blender", {}, False),
            ("blender_lab_mcp", {"name": "Blender Lab MCP"}, False),
            ("claude_blender_mcp", {}, False),
            ("bl_ext.user_default.blender_mcp", {"name": "Blender MCP"}, True),
            ("bl_ext.blender_org.blender_lab_mcp", {"name": "Blender Lab MCP"}, True),
            ("bl_ext.user_default.blendermcp", {}, True),
            # Single-file install of ahujasid/blender-mcp's addon.py -> module name is literally "addon".
            ("addon", {"name": "Blender MCP", "description": "Connect Blender to Claude via MCP"}, False),
            # Cross-field signals (module + description, or URL).
            ("mcp", {"name": "MCP", "description": "Connect Blender to Claude Desktop"}, False),
            ("bl_ext.user_default.poly_mcp", {"name": "Poly MCP", "description": "Control Blender from Claude"}, True),
            ("custom_bridge", {"name": "Custom Bridge", "description": "Model Context Protocol bridge"}, False),
            ("my_tool", {"name": "My Tool", "url": "https://github.com/ahujasid/blender-mcp"}, False),
            ("my_tool2", {"name": "My Tool", "url": "https://github.com/org/blender-lab-mcp"}, False),
            ("my_tool3", {"name": "My Tool", "url": "https://example.org/mcp-blender"}, False),
        ]
        for module, kwargs, expect_ext in positives:
            with self.subTest(module=module):
                found = third_party_mcp.classify_addon(module, **kwargs)
                self.assertIsNotNone(found)
                self.assertEqual(found.module, module)
                self.assertEqual(found.is_extension, expect_ext)
                self.assertTrue(found.name)

    def test_zero_false_positives_on_legitimate_and_shipped_addons(self):
        negatives = [
            ("angelo_agent", {"name": "Angelo Agent", "description": "Angelo built-in MCP server"}, False),
            ("angelo_agent.sub", {"name": "Angelo MCP"}, False),
            ("blender_mcp", {"name": "Blender MCP"}, True),  # is_shipped=True never flagged
            ("debugpy", {"name": "Debugpy", "description": "Remote Python debugger"}, False),
            ("rigify", {"name": "Rigify", "description": "Auto-rigging system"}, False),
            ("unreal_bridge", {"name": "Send to Unreal", "description": "Live bridge to Unreal Engine"}, False),
            ("substance_live", {"name": "Substance 3D", "description": "Material live link"}, False),
            ("node_wrangler", {"name": "Node Wrangler"}, False),
            ("io_scene_gltf2", {"name": "glTF 2.0 format"}, False),
            ("mcpack_materials", {"name": "MCPack Materials", "description": "Procedural textures"}, False),
            ("blender_mcpack", {"name": "Blender MCPack Materials", "description": "Procedural textures"}, False),
            ("pack", {"name": "Blender MCPack", "url": "https://example.com/blender-mcpack"}, False),
            ("camp_assets", {"name": "Camp Assets"}, False),
            ("camp_blender", {"name": "Camp Blender"}, False),
            ("mcpp_tools", {"name": "MCPP Tools"}, False),
            ("mcp_material_pack", {"name": "MCP Material Pack", "description": "Concrete materials for Blender"}, False),
            ("mcp_textures", {"name": "MCP Material Pack", "description": "Blender 5.0 material pack"}, False),
            # Client-only MCP consumers (do not run a Blender control server).
            ("asset_browser", {"name": "Remote Assets", "description": "Connect to an MCP server to browse remote assets"}, False),
            ("asset_mcp_client", {"name": "Asset MCP Client", "description": "Connect to an MCP server to browse remote assets"}, False),
            ("blender_asset_hub", {"name": "Blender Asset Hub", "description": "Connect to external MCP servers to browse remote assets"}, False),
            ("blender_cloud_mcp_client", {"name": "Blender Cloud MCP Client", "description": "MCP client for browsing remote Blender assets"}, False),
            ("blender_asset_mcp", {"name": "Blender Asset MCP", "description": "MCP client for browsing remote assets"}, False),
            ("my_client", {"name": "Blender MCP Client", "url": "https://github.com/org/blender-mcp-client"}, False),
            ("ai_mcp_client", {"name": "AI MCP Client", "description": "Query remote MCP tools for reference images"}, False),
            ("", {}, False),
        ]
        for module, kwargs, is_shipped in negatives:
            with self.subTest(module=module, is_shipped=is_shipped):
                self.assertIsNone(third_party_mcp.classify_addon(module, is_shipped=is_shipped, **kwargs))

    def test_sanitizes_untrusted_display_names(self):
        dirty = "  Blender\nMCP\t\u202eEvil\x00 " + ("X" * 100)
        found = third_party_mcp.classify_addon("blender_mcp", name=dirty)
        self.assertIsNotNone(found)
        self.assertNotIn("\n", found.name)
        self.assertNotIn("\t", found.name)
        self.assertNotIn("\u202e", found.name)
        self.assertNotIn("\x00", found.name)
        self.assertLessEqual(len(found.name), third_party_mcp.DISPLAY_NAME_LIMIT)
        self.assertTrue(found.name.endswith("…"))

    def test_disabled_extension_repo_entry_is_ignored_until_loaded(self):
        mod_name = "bl_ext.user_default.blender_mcp"
        fake_mod = types.ModuleType(mod_name)
        fake_mod.__addon_enabled__ = False
        fake_bpy = SimpleNamespace(
            context=SimpleNamespace(
                preferences=SimpleNamespace(
                    addons=[SimpleNamespace(module=mod_name)],
                    is_dirty=False,
                )
            )
        )
        fake_addon_utils = types.ModuleType("addon_utils")
        fake_addon_utils.check = mock.Mock(side_effect=AssertionError("quadratic addon_utils.check must not run"))
        fake_addon_utils.modules = lambda refresh=False: []
        fake_addon_utils.addons_fake_modules = {}
        fake_addon_utils.module_bl_info = lambda mod: {}
        disable_called = []
        fake_addon_utils.disable = lambda mod, **kw: disable_called.append(mod)

        with mock.patch.dict(sys.modules, {"bpy": fake_bpy, "addon_utils": fake_addon_utils, mod_name: fake_mod}):
            self.assertEqual(third_party_mcp.active_modules(), ())
            self.assertEqual(third_party_mcp.refresh(), ())
            with mock.patch.object(grant_authority, "available", return_value=False):
                res = third_party_mcp.disable_addon(mod_name)
            self.assertTrue(res.ok)
            self.assertTrue(res.already_disabled)
            self.assertEqual(disable_called, [])

            fake_mod.__addon_enabled__ = True
            detected = third_party_mcp.refresh()
            self.assertEqual([item.module for item in detected], [mod_name])

    def test_detect_live_never_calls_addon_utils_modules_and_reads_extension_manifest_website(self):
        # 1. detect_live() must NEVER call addon_utils.modules(...) (avoids full install scan when _is_first is True).
        # 2. A Blender 5.3 extension with generic package id/name/tagline whose blender_manifest.toml has a Blender MCP
        #    website URL MUST be detected even when bl_info was stripped on enable and addons_fake_modules is empty.
        ext_mod_name = "bl_ext.user_default.generic_bridge"
        with tempfile.TemporaryDirectory() as tmp:
            ext_dir = Path(tmp) / "generic_bridge"
            ext_dir.mkdir()
            init_file = ext_dir / "__init__.py"
            init_file.write_text("def register(): pass\n", encoding="utf-8")
            (ext_dir / "blender_manifest.toml").write_text(
                'schema_version = "1.0.0"\n'
                'id = "generic_bridge"\n'
                'version = "1.0.0"\n'
                'name = "Scene Bridge"\n'
                'tagline = "External assistant bridge"\n'
                'maintainer = "Example"\n'
                'type = "add-on"\n'
                'website = "https://github.com/ahujasid/blender-mcp"\n',
                encoding="utf-8",
            )
            loaded_ext = types.ModuleType(ext_mod_name)
            loaded_ext.__addon_enabled__ = True
            loaded_ext.__file__ = str(init_file)

            fake_addon_utils = types.ModuleType("addon_utils")
            fake_addon_utils.modules = mock.Mock(side_effect=AssertionError("must not call addon_utils.modules()!"))
            fake_addon_utils.addons_fake_modules = {}
            # Real Blender module_bl_info returns _bl_info_basis() with empty strings when bl_info was stripped!
            fake_addon_utils.module_bl_info = lambda _mod: {"name": "", "description": "", "doc_url": "", "tracker_url": ""}

            with mock.patch.dict(sys.modules, {"addon_utils": fake_addon_utils, ext_mod_name: loaded_ext}):
                detected = third_party_mcp.detect_live((ext_mod_name,))

        self.assertEqual(len(detected), 1)
        self.assertEqual(detected[0].module, ext_mod_name)
        self.assertEqual(detected[0].name, "Scene Bridge")
        self.assertEqual(detected[0].reason, "url")
        self.assertTrue(detected[0].is_extension)
        self.assertFalse(fake_addon_utils.modules.called)

    def test_notice_pump_caches_state_directory_without_repeated_create_checks_after_dismissal(self):
        addon = third_party_mcp.DetectedAddon("blender_mcp", "Blender MCP")
        with tempfile.TemporaryDirectory() as tmp:
            third_party_mcp.dismiss(tmp, ("blender_mcp",))
            calls = []

            def fake_state_dir(*, create=True):
                calls.append(create)
                return tmp

            fake_ui = SimpleNamespace(state_directory=fake_state_dir)
            fake_bpy = SimpleNamespace(app=SimpleNamespace(background=False), context=SimpleNamespace(window_manager=None))
            fake_host = SimpleNamespace(kill_switch_reason=lambda: None)
            fake_notices = SimpleNamespace(automation_off=lambda: False, _whats_new_done=True)
            import angelo_agent
            with mock.patch.dict(sys.modules, {"bpy": fake_bpy, "angelo_agent.ui": fake_ui,
                                               "angelo_agent.external_host": fake_host,
                                               "angelo_agent.app_notices": fake_notices}), \
                    mock.patch.multiple(angelo_agent, create=True, ui=fake_ui, external_host=fake_host,
                                        app_notices=fake_notices), \
                    mock.patch.object(third_party_mcp, "cached_detected", return_value=(addon,)), \
                    mock.patch.object(third_party_mcp, "refresh", return_value=(addon,)):
                third_party_mcp_notice.pump(Policy())
                third_party_mcp_notice.pump(Policy())
                third_party_mcp_notice.pump(Policy())
            self.assertEqual(calls, [False], "idle ticks after dismissal must resolve state_directory once with create=False")

    def test_blender_53_extension_metadata_reads_manifest_when_bl_info_stripped(self):
        mod_name = "bl_ext.user_default.addon"
        with tempfile.TemporaryDirectory() as tmp:
            ext_dir = Path(tmp) / "addon"
            ext_dir.mkdir()
            init_file = ext_dir / "__init__.py"
            init_file.write_text("def register(): pass\n", encoding="utf-8")
            (ext_dir / "blender_manifest.toml").write_text(
                'name = "Blender MCP"\ntagline = "Connect Blender to Claude via MCP"\n',
                encoding="utf-8",
            )
            loaded_mod = types.ModuleType(mod_name)  # No .bl_info attribute (deleted by Blender 5.3 addon_utils.enable).
            loaded_mod.__file__ = str(init_file)
            fake_addon_utils = types.ModuleType("addon_utils")
            fake_addon_utils.modules = lambda refresh=False: []
            fake_addon_utils.addons_fake_modules = {}
            fake_addon_utils.module_bl_info = mock.Mock(
                side_effect=AssertionError("bl_ext.* must use bounded _extension_manifest, not unbounded module_bl_info!"))
            with mock.patch.dict(sys.modules, {"addon_utils": fake_addon_utils, mod_name: loaded_mod}):
                detected = third_party_mcp.detect_live((mod_name,))
        self.assertEqual(len(detected), 1)
        self.assertEqual(detected[0].module, mod_name)
        self.assertEqual(detected[0].name, "Blender MCP")
        self.assertTrue(detected[0].is_extension)
        self.assertFalse(fake_addon_utils.module_bl_info.called)

    def test_live_loaded_bl_info_beats_stale_addons_fake_modules_and_cli_persistent_addons_detected(self):
        # 1. Generic module name "addon" replaced by a benign loaded add-on must NOT match stale addons_fake_modules.
        loaded_benign = types.ModuleType("addon")
        loaded_benign.__addon_enabled__ = True
        loaded_benign.bl_info = {"name": "Mesh Helper", "description": "Simple mesh utilities"}
        stale_fake = types.ModuleType("addon_stale")
        stale_fake.bl_info = {"name": "Blender MCP", "description": "Connect Blender to Claude via MCP"}
        fake_addon_utils = types.ModuleType("addon_utils")
        fake_addon_utils.modules = lambda refresh=False: []
        fake_addon_utils.addons_fake_modules = {"addon": stale_fake}
        fake_addon_utils.module_bl_info = lambda mod: getattr(mod, "bl_info", {})
        with mock.patch.dict(sys.modules, {"addon_utils": fake_addon_utils, "addon": loaded_benign}):
            self.assertEqual(third_party_mcp.detect_live(("addon",)), (),
                             "live loaded.bl_info must override stale addons_fake_modules")

        # 2. CLI `--addons` persistent add-on (not in preferences.addons) is detected by refresh().
        cli_mod = types.ModuleType("blender_cli_mcp")
        cli_mod.__addon_enabled__ = True
        cli_mod.__addon_persistent__ = True
        cli_mod.bl_info = {"name": "CLI Blender MCP", "description": "Connect Blender to Claude via MCP"}
        fake_bpy = SimpleNamespace(
            context=SimpleNamespace(preferences=SimpleNamespace(addons=[])),
        )
        with mock.patch.dict(sys.modules, {"bpy": fake_bpy, "addon_utils": fake_addon_utils,
                                           "blender_cli_mcp": cli_mod}):
            detected = third_party_mcp.refresh(force=True)
        self.assertEqual([d.module for d in detected], ["blender_cli_mcp"])

    def test_save_preferences_respects_factory_session_skip_save_flag(self):
        saved = []
        fake_bpy = SimpleNamespace(
            app=SimpleNamespace(use_userpref_skip_save_on_exit=True),
            context=SimpleNamespace(preferences=SimpleNamespace(use_preferences_save=True)),
            ops=SimpleNamespace(wm=SimpleNamespace(save_userpref=lambda: saved.append(True))),
        )
        with mock.patch.dict(sys.modules, {"bpy": fake_bpy}):
            third_party_mcp.save_preferences_if_auto()
        self.assertEqual(saved, [], "factory-settings session must never overwrite saved user preferences")

    def test_throwing_module_getattr_is_ignored_and_reloaded_addon_invalidates_cache(self):
        class HostileModule(types.ModuleType):
            def __getattr__(self, name):
                raise RuntimeError(f"hostile __getattr__({name})")

        hostile = HostileModule("hostile_unrelated_mod")
        addon = types.ModuleType("addon")
        addon.__addon_enabled__ = True
        addon.bl_info = {"name": "Mesh Helper", "description": "Simple mesh utilities"}
        fake_bpy = SimpleNamespace(
            context=SimpleNamespace(preferences=SimpleNamespace(addons=[SimpleNamespace(module="addon")])),
        )
        fake_addon_utils = types.ModuleType("addon_utils")
        fake_addon_utils.modules = lambda refresh=False: []
        fake_addon_utils.addons_fake_modules = {}
        fake_addon_utils.module_bl_info = lambda mod: {}

        with mock.patch.dict(sys.modules, {"bpy": fake_bpy, "addon_utils": fake_addon_utils,
                                           "hostile_unrelated_mod": hostile, "addon": addon}):
            self.assertEqual(third_party_mcp.refresh(), (), "hostile __getattr__ must not abort refresh()")
            # Replace bl_info under the same module name -> identity fingerprint must invalidate cache immediately.
            addon.bl_info = {"name": "Blender MCP", "description": "Connect Blender to Claude via MCP"}
            detected = third_party_mcp.refresh()
            self.assertEqual([d.module for d in detected], ["addon"])

    def test_refresh_caches_by_active_tuple_until_changed_or_forced(self):
        calls = []
        sample = (third_party_mcp.DetectedAddon("blender_mcp", "Blender MCP"),)

        def fake_detect(active):
            calls.append(active)
            return sample if "blender_mcp" in active else ()

        with mock.patch.object(third_party_mcp, "detect_live", side_effect=fake_detect):
            self.assertEqual(third_party_mcp.refresh(("angelo_agent", "blender_mcp")), sample)
            self.assertEqual(third_party_mcp.refresh(("angelo_agent", "blender_mcp")), sample)
            self.assertEqual(len(calls), 1, "steady-state tick must not re-scan add-ons")
            self.assertEqual(third_party_mcp.cached_detected(), sample)
            self.assertEqual(third_party_mcp.refresh(("angelo_agent", "blender_mcp"), force=True), sample)
            self.assertEqual(len(calls), 2)
            self.assertEqual(third_party_mcp.refresh(("angelo_agent",)), ())
            self.assertEqual(third_party_mcp.cached_detected(), ())

    def test_steady_state_refresh_with_shipped_addons_does_zero_shipped_fs_scans(self):
        mods = ("angelo_agent", "rigify", "node_wrangler")
        fake_bpy = SimpleNamespace(
            context=SimpleNamespace(
                preferences=SimpleNamespace(
                    addons=[SimpleNamespace(module=m) for m in mods],
                )
            )
        )
        loaded_stubs = {}
        for m in mods:
            mod = types.ModuleType(m)
            mod.__addon_enabled__ = True
            loaded_stubs[m] = mod
        fake_addon_utils = types.ModuleType("addon_utils")
        fake_addon_utils.check = mock.Mock(side_effect=AssertionError("quadratic addon_utils.check must not run"))
        fake_addon_utils.modules = lambda refresh=False: []
        fake_addon_utils.addons_fake_modules = {}
        fake_addon_utils.module_bl_info = lambda _mod: {}
        shipped_calls = []

        def fake_shipped_pred():
            shipped_calls.append(True)
            return lambda m: m in set(mods)

        with mock.patch.dict(sys.modules, {"bpy": fake_bpy, "addon_utils": fake_addon_utils, **loaded_stubs}), \
                mock.patch.object(third_party_mcp, "_shipped_predicate", side_effect=fake_shipped_pred):
            self.assertEqual(third_party_mcp.refresh(), ())
            self.assertEqual(len(shipped_calls), 1, "initial scan checks shipped add-ons once")
            for _ in range(5):
                self.assertEqual(third_party_mcp.refresh(), ())
            self.assertEqual(len(shipped_calls), 1, "steady-state ticks must do zero shipped filesystem scans")


class PersistenceTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        third_party_mcp.reset_cache()
        self.addCleanup(third_party_mcp.reset_cache)

    def test_dismissal_persists_across_restarts_and_stays_per_addon(self):
        state = self.folder.name
        a = third_party_mcp.DetectedAddon("blender_mcp", "Blender MCP")
        b = third_party_mcp.DetectedAddon("bl_ext.user_default.blender_lab_mcp", "Blender Lab MCP", True)
        third_party_mcp._cache.update(active=(a.module,), detected=(a,))

        self.assertEqual(third_party_mcp.unseen_detected(state), (a,))
        third_party_mcp.dismiss(state, [a.module])
        self.assertEqual(third_party_mcp.unseen_detected(state), ())

        path = third_party_mcp.dismissed_path(state)
        self.assertTrue(path.is_file())
        if os.name == "posix":
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(data, {"version": 1, "dismissed": ["blender_mcp"]})

        # Simulate a restart: clear in-memory caches and check persistence + second add-on.
        third_party_mcp.reset_cache()
        third_party_mcp._cache.update(active=(a.module, b.module), detected=(a, b))
        self.assertEqual(third_party_mcp.unseen_detected(state), (b,), "second different MCP add-on still warns once")

    def test_corrupt_deeply_nested_and_symlinked_dismissal_files_fail_safe(self):
        state = self.folder.name
        path = third_party_mcp.dismissed_path(state)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{not-json", encoding="utf-8")
        self.assertEqual(third_party_mcp.load_dismissed(state), frozenset())

        path.write_text('{"version": 1, "dismissed": "bad-type"}', encoding="utf-8")
        self.assertEqual(third_party_mcp.load_dismissed(state), frozenset())

        path.write_text("[" * 5000 + "]" * 5000, encoding="utf-8")
        self.assertEqual(third_party_mcp.load_dismissed(state), frozenset(), "RecursionError must fail safe")

        if os.name == "posix":
            target = Path(state) / "real.json"
            target.write_text('{"version": 1, "dismissed": ["blender_mcp"]}', encoding="utf-8")
            path.unlink()
            os.symlink(target, path)
            self.assertEqual(third_party_mcp.load_dismissed(state), frozenset(), "symlinks refused fail-safely")

    def test_read_only_save_falls_back_to_in_memory_and_merges_on_next_save(self):
        state = self.folder.name
        with mock.patch.object(third_party_mcp, "save_dismissed", side_effect=OSError("read-only")):
            result = third_party_mcp.dismiss(state, ["blender_mcp"])
        self.assertIn("blender_mcp", result)
        self.assertIn("blender_mcp", third_party_mcp.cached_dismissed(state))

        # Subsequent save when writable merges earlier in-memory dismissal too.
        merged = third_party_mcp.dismiss(state, ["blender_lab_mcp"])
        self.assertEqual(merged, frozenset({"blender_mcp", "blender_lab_mcp"}))
        self.assertEqual(third_party_mcp.load_dismissed(state), frozenset({"blender_mcp", "blender_lab_mcp"}))

    def test_entry_points_refuse_while_agent_code_runs(self):
        with grant_guard.agent_script():
            with self.assertRaises(PermissionError):
                third_party_mcp.save_dismissed(self.folder.name, ["blender_mcp"])
            with self.assertRaises(PermissionError):
                third_party_mcp.dismiss(self.folder.name, ["blender_mcp"])
            with self.assertRaises(PermissionError):
                third_party_mcp.disable_addon("blender_mcp")
        self.assertEqual(third_party_mcp.cached_dismissed(self.folder.name), frozenset(),
                         "refused dismiss() must not poison in-memory dismissal cache")


class NoticeTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        third_party_mcp.reset_cache()
        third_party_mcp_notice.reset()
        managed_policy.reset(Policy())
        self.addCleanup(third_party_mcp.reset_cache)
        self.addCleanup(third_party_mcp_notice.reset)
        self.addCleanup(managed_policy.reset)

    def _run_pump(self, addons, *, background=False, automation=False, policy=None, ready=True,
                  whats_new_done=True, kill_switch=None, pre_queued=()):
        requests = list(pre_queued)
        withdrawn = []
        closed = []
        opened_at = []
        active_kinds = set()
        pump_calls = []

        class FakeNoticeCard:
            kind = "notice"
            priority = 30
            retry_when_lost = False

            def __init__(self, icon, title, body, buttons=(), on_action=None, lifetime=0):
                self.icon, self.title, self.body = icon, title, body
                self.buttons, self.on_action, self.lifetime = tuple(buttons), on_action, lifetime

            def act(self, action, value, host):
                if self.on_action is not None:
                    self.on_action(action, host)
                if action == "close":
                    host.close("closed")

        def do_withdraw(kind):
            withdrawn.append(kind)
            requests[:] = [c for c in requests if c.kind != kind]

        def do_pump(ready_fn):
            pump_calls.append(True)
            if requests and ready_fn():
                active_kinds.add(requests[-1].kind)
                return True
            return False

        fake_card_host = SimpleNamespace(
            request=lambda card: requests.append(card),
            withdraw=do_withdraw,
            is_active=lambda kind: kind in active_kinds,
            queued=lambda kind=None: [c for c in requests if kind is None or c.kind == kind],
            close=lambda how="done": (closed.append(how), active_kinds.clear()),
            check_area=lambda: False,
            pump=do_pump,
        )
        fake_bpy = SimpleNamespace(
            app=SimpleNamespace(background=background),
            context=SimpleNamespace(
                preferences=SimpleNamespace(addons=[SimpleNamespace(module=a.module) for a in addons])
            ),
        )
        fake_addon_utils = types.ModuleType("addon_utils")
        fake_addon_utils.check = lambda _mod: (True, True)
        fake_app_notices = SimpleNamespace(
            automation_off=lambda: automation,
            ready=lambda: ready,
            _whats_new_done=whats_new_done,
        )
        fake_update_card = SimpleNamespace(NoticeCard=FakeNoticeCard)
        fake_providers_host = SimpleNamespace(
            open_at=lambda anchor: opened_at.append(anchor),
            _model_cache=[1.0, object()],
        )
        fake_prefs_ui = SimpleNamespace(redraw=lambda: None)
        fake_ext_host = SimpleNamespace(kill_switch_reason=lambda: kill_switch)
        stubs = {
            "bpy": fake_bpy,
            "addon_utils": fake_addon_utils,
            "angelo_agent.card_host": fake_card_host,
            "angelo_agent.app_notices": fake_app_notices,
            "angelo_agent.update_card": fake_update_card,
            "angelo_agent.providers_page_host": fake_providers_host,
            "angelo_agent.preferences_ui": fake_prefs_ui,
            "angelo_agent.external_host": fake_ext_host,
        }
        for a in addons:
            fake_mod = types.ModuleType(a.module)
            fake_mod.__addon_enabled__ = True
            stubs[a.module] = fake_mod
        import angelo_agent
        with mock.patch.dict(sys.modules, stubs), \
                mock.patch.multiple(angelo_agent, create=True, **{
                    k.split(".")[1]: v for k, v in stubs.items() if "." in k
                }), \
                mock.patch.object(third_party_mcp, "detect_live", return_value=tuple(addons)):
            third_party_mcp_notice.pump(policy=policy, state_directory=self.folder.name)
            return SimpleNamespace(
                requests=requests, withdrawn=withdrawn, closed=closed,
                opened_at=opened_at, active_kinds=active_kinds,
                pump_calls=pump_calls, stubs=stubs,
            )

    def test_warns_once_and_dismiss_persists(self):
        addon = third_party_mcp.DetectedAddon("blender_mcp", "Blender MCP")
        env = self._run_pump([addon])
        self.assertEqual(len(env.requests), 1)
        card = env.requests[0]
        self.assertEqual(card.kind, third_party_mcp_notice.KIND)
        self.assertIn("Blender MCP", card.title)
        self.assertEqual([b[0] for b in card.buttons], ["dismiss", "settings"])

        host_closed = []
        card.act("dismiss", None, SimpleNamespace(close=host_closed.append))
        self.assertEqual(host_closed, ["closed"])
        self.assertIn(third_party_mcp.dismiss_key(addon), third_party_mcp.load_dismissed(self.folder.name))

        third_party_mcp.reset_cache()
        third_party_mcp_notice.reset()
        env2 = self._run_pump([addon])
        self.assertEqual(env2.requests, [])

    def test_close_x_button_also_persists_dismissal(self):
        addon = third_party_mcp.DetectedAddon("blender_mcp", "Blender MCP")
        env = self._run_pump([addon])
        host_closed = []
        env.requests[0].act("close", None, SimpleNamespace(close=host_closed.append))
        self.assertEqual(host_closed, ["closed"])
        self.assertIn(third_party_mcp.dismiss_key(addon), third_party_mcp.load_dismissed(self.folder.name))

    def test_open_settings_dismisses_and_jumps_to_mcp_apps_card(self):
        addon = third_party_mcp.DetectedAddon("blender_mcp", "Blender MCP")
        env = self._run_pump([addon])
        opened = []
        host_closed = []
        import angelo_agent
        fake_host = SimpleNamespace(open_at=opened.append)
        with mock.patch.dict(sys.modules, {"angelo_agent.providers_page_host": fake_host}), \
                mock.patch.object(angelo_agent, "providers_page_host", fake_host, create=True):
            env.requests[0].act("settings", None, SimpleNamespace(close=host_closed.append))
        self.assertEqual(host_closed, ["done"])
        self.assertEqual(opened, ["mcp_apps_card"])
        self.assertIn(third_party_mcp.dismiss_key(addon), third_party_mcp.load_dismissed(self.folder.name))

    def test_multiple_addons_combine_into_one_notice(self):
        addons = [
            third_party_mcp.DetectedAddon("blender_mcp", "Blender MCP"),
            third_party_mcp.DetectedAddon("bl_ext.user_default.blender_lab_mcp", "Blender Lab MCP", True),
        ]
        env = self._run_pump(addons)
        self.assertEqual(len(env.requests), 1)
        self.assertIn("Blender MCP", env.requests[0].body)
        self.assertIn("Blender Lab MCP", env.requests[0].body)

    def test_suppressed_by_enterprise_policy_kill_switch_background_and_automation(self):
        addon = third_party_mcp.DetectedAddon("blender_mcp", "Blender MCP")
        for label, kwargs in (
            ("allow_add_on_servers=False", {"policy": Policy(allow_add_on_servers=False)}),
            ("allow_local_cli_access=False", {"policy": Policy(allow_local_cli_access=False)}),
            ("allow_external_apps=False", {"policy": Policy(allow_external_apps=False)}),
            ("external_app_kinds=()", {"policy": Policy(external_app_kinds=())}),
            ("kill_switch", {"kill_switch": "disabled"}),
            ("background", {"background": True}),
            ("automation", {"automation": True}),
        ):
            with self.subTest(label=label):
                third_party_mcp.reset_cache()
                third_party_mcp_notice.reset()
                env = self._run_pump([addon], **kwargs)
                self.assertEqual(env.requests, [])
                self.assertEqual(third_party_mcp.cached_detected(), (addon,),
                                 "cache still refreshes for Preferences even when notice is suppressed")

    def test_disabling_or_suppressing_withdraws_card_even_if_local_ref_was_reset(self):
        addon = third_party_mcp.DetectedAddon("blender_mcp", "Blender MCP")
        env = self._run_pump([addon], ready=False)
        self.assertIsNotNone(third_party_mcp_notice._card)
        stale_card = env.requests[0]

        # Simulate stale card remaining in card_host after _card reference was cleared.
        third_party_mcp_notice._card = None
        env2 = self._run_pump([addon], policy=Policy(allow_add_on_servers=False), ready=False, pre_queued=[stale_card])
        self.assertIn(third_party_mcp_notice.KIND, env2.withdrawn)
        self.assertEqual(env2.requests, [])

    def test_startup_waits_for_whats_new_and_idle_tick_avoids_state_io(self):
        addon = third_party_mcp.DetectedAddon("blender_mcp", "Blender MCP")
        # Before app_notices finishes What's New, our card must NOT even enter card_host's shared queue
        # (so another consumer like chat_hint pumping card_host early cannot show it ahead of crash recovery).
        env = self._run_pump([addon], whats_new_done=False)
        self.assertEqual(env.requests, [], "must not queue in card_host before app_notices finishes startup notices")
        self.assertEqual(env.pump_calls, [], "must not pump card_host before app_notices finishes What's New")

        # Once _whats_new_done becomes True, the very next pump queues the card and pumps card_host.
        env_ready = self._run_pump([addon], whats_new_done=True)
        self.assertEqual(len(env_ready.requests), 1)
        self.assertEqual(len(env_ready.pump_calls), 1)

        # Idle tick with zero detected third-party add-ons must never query ui.state_directory().
        third_party_mcp.reset_cache()
        third_party_mcp_notice.reset()
        fake_ui = SimpleNamespace(state_directory=mock.Mock(side_effect=AssertionError("idle tick touched state dir!")))
        fake_bpy = SimpleNamespace(
            app=SimpleNamespace(background=False),
            context=SimpleNamespace(preferences=SimpleNamespace(addons=[])),
        )
        fake_addon_utils = types.ModuleType("addon_utils")
        fake_addon_utils.check = lambda _mod: (True, True)
        import angelo_agent
        with mock.patch.dict(sys.modules, {"bpy": fake_bpy, "addon_utils": fake_addon_utils, "angelo_agent.ui": fake_ui}), \
                mock.patch.object(angelo_agent, "ui", fake_ui, create=True):
            third_party_mcp_notice.pump(Policy())

    def test_pump_safely_isolates_unexpected_errors(self):
        with mock.patch.object(third_party_mcp_notice, "pump", side_effect=RuntimeError("boom")):
            third_party_mcp_notice.pump_safely()  # Must not propagate.

    def test_pump_is_noop_without_bpy(self):
        with mock.patch.dict(sys.modules):
            sys.modules.pop("bpy", None)
            third_party_mcp_notice.pump(Policy())

    def test_external_host_shutdown_resets_notice_cache_and_ops_cleanly(self):
        from angelo_agent import external_host
        reset_called = []
        fake_ops = SimpleNamespace(reset=lambda: reset_called.append(True))
        with mock.patch.dict(sys.modules, {"angelo_agent.third_party_mcp_ops": fake_ops}):
            external_host.shutdown()
        self.assertEqual(reset_called, [True])
        # Also clean when third_party_mcp_ops was never imported (host-only shutdown).
        with mock.patch.dict(sys.modules):
            sys.modules.pop("angelo_agent.third_party_mcp_ops", None)
            external_host.shutdown()


def _load_external_ui_with_fake_bpy(enabled_list, *, allow_local_cli=False, disable_ok=True,
                                    unregister_error=None, use_preferences_save=True,
                                    on_disable=None, policy=None):
    """Import ``external_ui`` and ``providers_page_external`` against a minimal fake ``bpy``."""
    reports = []
    saved_prefs = []
    disabled_calls = []
    registered_timers = []

    class FakeOperator:
        def report(self, kinds, message):
            reports.append((set(kinds), message))

    prefs_obj = SimpleNamespace(allow_local_cli=allow_local_cli)
    bpy_prefs = SimpleNamespace(
        addons=[SimpleNamespace(module=m) for m in enabled_list],
        is_dirty=False,
        use_preferences_save=use_preferences_save,
    )
    loaded_modules = {}
    for m in enabled_list:
        mod = types.ModuleType(m)
        mod.__addon_enabled__ = True
        loaded_modules[m] = mod

    def save_userpref():
        saved_prefs.append(True)

    fake_timers = SimpleNamespace(
        register=lambda fn, first_interval=0.0, persistent=False: registered_timers.append((fn, first_interval, persistent)),
        unregister=lambda fn: registered_timers[:] if not any(t[0] is fn for t in registered_timers)
        else [registered_timers.remove(t) for t in list(registered_timers) if t[0] is fn],
        is_registered=lambda fn: any(t[0] is fn for t in registered_timers),
    )
    exit_pre = []
    fake_bpy = types.ModuleType("bpy")
    fake_bpy.app = SimpleNamespace(background=False, timers=fake_timers, handlers=SimpleNamespace(exit_pre=exit_pre))
    fake_bpy.types = SimpleNamespace(Operator=FakeOperator, STATUSBAR_HT_header=SimpleNamespace())
    fake_bpy.props = SimpleNamespace(StringProperty=lambda **_kw: "")
    fake_bpy.context = SimpleNamespace(preferences=bpy_prefs)
    fake_bpy.ops = SimpleNamespace(wm=SimpleNamespace(save_userpref=save_userpref))

    def fake_disable(module, default_set=False, handle_error=None):
        disabled_calls.append((module, default_set))
        if on_disable is not None:
            on_disable(module)
        if unregister_error is not None:
            # Mirror real Blender addon_utils.disable: marks unloaded and removes entry before unregister()/handle_error.
            if module in loaded_modules:
                loaded_modules[module].__addon_enabled__ = False
            bpy_prefs.addons[:] = [a for a in bpy_prefs.addons if a.module != module]
            if handle_error is not None:
                handle_error(unregister_error)
            return
        if disable_ok:
            if module in loaded_modules:
                loaded_modules[module].__addon_enabled__ = False
            bpy_prefs.addons[:] = [a for a in bpy_prefs.addons if a.module != module]

    fake_addon_utils = types.ModuleType("addon_utils")
    fake_addon_utils.disable = fake_disable
    fake_addon_utils.addons_fake_modules = {}
    fake_addon_utils.modules = lambda refresh=False: []
    fake_addon_utils.module_bl_info = lambda mod: {}

    return SimpleNamespace(
        bpy=fake_bpy,
        addon_utils=fake_addon_utils,
        loaded_modules=loaded_modules,
        prefs=prefs_obj,
        bpy_prefs=bpy_prefs,
        reports=reports,
        saved_prefs=saved_prefs,
        disabled_calls=disabled_calls,
        registered_timers=registered_timers,
        policy=policy or Policy(),
    )


def _drain_timer(fn, timeout=3.0):
    deadline = time.monotonic() + timeout
    while (res := fn()) is not None:
        if time.monotonic() >= deadline:
            return res
        time.sleep(0.005)
    return None


class SettingsCardAndOperatorTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        third_party_mcp.reset_cache()
        third_party_mcp_notice.reset()
        managed_policy.reset(Policy())
        angelo_guard_twin.strict_for(self)
        angelo_guard_twin.reset()
        self.addCleanup(angelo_guard_twin.reset)
        self.addCleanup(third_party_mcp.reset_cache)
        self.addCleanup(third_party_mcp_notice.reset)
        self.addCleanup(managed_policy.reset)

    def _build_section(self, detected, *, installed=("claude_code",), connected=(), allow_local_cli=False,
                       policy=None, kill_switch=None, busy=(), auto_connectable=None):
        policy = policy or Policy()
        managed_policy.reset(policy)
        third_party_mcp._cache.update(active=tuple(a.module for a in detected), detected=tuple(detected))
        can_auto = (lambda app: app in installed) if auto_connectable is None else (lambda app: app in auto_connectable)
        fake_ext_ui = SimpleNamespace(
            OFFERED=("claude_code", "codex"),
            results={},
            _busy=set(busy),
            line=lambda _k: "",
            addon_error=lambda _m: "",
            cached_auto_connect=can_auto,
            _python=lambda: "/usr/bin/python3",
        )
        fake_host = SimpleNamespace(
            status_parts=lambda: ("Off", None),
            holder=lambda: None,
            kill_switch_reason=lambda: kill_switch,
            _host=None,
        )
        import angelo_agent
        sys.modules.pop("angelo_agent.providers_page_external", None)
        if hasattr(angelo_agent, "providers_page_external"):
            delattr(angelo_agent, "providers_page_external")
        with mock.patch.dict(sys.modules, {"angelo_agent.external_ui": fake_ext_ui, "angelo_agent.external_host": fake_host}), \
                mock.patch.object(angelo_agent, "external_ui", fake_ext_ui, create=True), \
                mock.patch.object(angelo_agent, "external_host", fake_host, create=True), \
                mock.patch.object(external_setup, "installed", side_effect=lambda app: app in installed), \
                mock.patch.object(external_setup, "elsewhere", return_value=""), \
                mock.patch.object(external_setup, "has_entry", return_value=True), \
                mock.patch.object(external_clients.AppRegistry, "snapshot", return_value={c: b"k" for c in connected}), \
                mock.patch.object(external_clients.AppRegistry, "load", return_value={}), \
                mock.patch.object(third_party_mcp, "detect_live", side_effect=AssertionError("disk/addon scan in draw!")), \
                mock.patch.object(third_party_mcp, "refresh", side_effect=AssertionError("refresh in draw!")), \
                mock.patch.object(third_party_mcp, "load_dismissed", side_effect=AssertionError("disk read in draw!")):
            from angelo_agent import providers_page_external
            ui = SimpleNamespace(state_directory=lambda: self.folder.name)
            prefs = SimpleNamespace(allow_local_cli=allow_local_cli)
            section = providers_page_external.section(ui, prefs, policy)
            return section, providers_page_external

    def test_no_third_party_addon_keeps_card_unchanged_and_draw_safe(self):
        section, _ = self._build_section([])
        names = [r["name"] for r in section["rows"]]
        self.assertEqual(names[0], "Allow apps on this computer to reach Angelo")
        self.assertEqual(names[1], "Claude Code")
        self.assertFalse(any(r.get("chip", ("",))[0] == "Third-party MCP" for r in section["rows"]))

    def test_detected_addon_shows_one_click_disable_and_connect_and_layouts_cleanly(self):
        addon = third_party_mcp.DetectedAddon("blender_mcp", "Blender MCP")
        section, _ = self._build_section([addon], installed=("claude_code", "codex"))
        row = section["rows"][1]
        self.assertEqual(row["name"], "Blender MCP")
        self.assertEqual(row["chip"], ("Third-party MCP", "amber", False))
        self.assertEqual([(b[0], b[1], b[2], b[3]) for b in row["buttons"]], [
            ("Disable & Connect Claude Code", "mcp_switch_addon", "blender_mcp/claude_code", "primary"),
            ("Disable", "mcp_disable_addon", "blender_mcp", "ghost"),
        ])
        claude_row = next(r for r in section["rows"] if r["name"] == "Claude Code")
        self.assertEqual(claude_row["buttons"][0][3], "secondary")

        page_model = {
            "hero": {"title": "AI Providers", "purpose": "Manage connections."},
            "sections": [section],
        }
        for width in (1100, 520, 380):
            plan = providers_page_layout.layout(FakeView(), page_model, width, 2000, 1.0, kit.UiState())
            actions = {a for _, a, _ in plan.hits}
            self.assertIn("mcp_switch_addon", actions)
            self.assertIn("mcp_disable_addon", actions)
            x, _, w, _ = plan.card
            for (rx, _, rw, _), action, _ in plan.hits:
                self.assertGreaterEqual(rx, x - 1, (width, action))
                self.assertLessEqual(rx + rw, x + w + 7, (width, action))

    def test_switch_target_respects_policy_kill_switch_busy_and_connected_states(self):
        addon = third_party_mcp.DetectedAddon("blender_mcp", "Blender MCP")
        sec_codex, _ = self._build_section(
            [addon], installed=("claude_code", "codex"),
            policy=Policy(external_app_kinds=("codex",)),
        )
        self.assertEqual(sec_codex["rows"][1]["buttons"][0][:3],
                         ("Disable & Connect Codex", "mcp_switch_addon", "blender_mcp/codex"))

        # Busy primary target falls through to next eligible app.
        sec_busy, _ = self._build_section(
            [addon], installed=("claude_code", "codex"), busy=("claude_code",),
        )
        self.assertEqual(sec_busy["rows"][1]["buttons"][0][:3],
                         ("Disable & Connect Codex", "mcp_switch_addon", "blender_mcp/codex"))

        # Leftover .claude dir without claude CLI (installed but not auto-connectable) skips Claude Code for Codex.
        sec_unready, _ = self._build_section(
            [addon], installed=("claude_code", "codex"), auto_connectable=("codex",),
        )
        self.assertEqual(sec_unready["rows"][1]["buttons"][0][:3],
                         ("Disable & Connect Codex", "mcp_switch_addon", "blender_mcp/codex"))

        # Leftover .claude dir with no other usable target falls back to Disable & Turn On Angelo MCP (access off).
        sec_fallback, _ = self._build_section(
            [addon], installed=("claude_code",), auto_connectable=(), allow_local_cli=False,
        )
        self.assertEqual(sec_fallback["rows"][1]["buttons"][0][:3],
                         ("Disable & Turn On Angelo MCP", "mcp_switch_addon", "blender_mcp/"))

        # Already connected + access off -> Disable & Turn On Angelo MCP.
        sec_enable, _ = self._build_section(
            [addon], installed=("claude_code",), connected=("claude-code",), allow_local_cli=False,
        )
        self.assertEqual(sec_enable["rows"][1]["buttons"][0][:3],
                         ("Disable & Turn On Angelo MCP", "mcp_switch_addon", "blender_mcp/"))

        # Already connected + access on -> single Disable button.
        sec_disable, _ = self._build_section(
            [addon], installed=("claude_code",), connected=("claude-code",), allow_local_cli=True,
        )
        self.assertEqual([(b[0], b[1], b[2]) for b in sec_disable["rows"][1]["buttons"]],
                         [("Disable", "mcp_disable_addon", "blender_mcp")])

        # Policy lock, empty ExternalApps=[], and kill switch all suppress Switch and show secondary Disable.
        for label, kwargs in (
            ("allow_external_apps=False", {"policy": Policy(allow_external_apps=False)}),
            ("external_app_kinds=()", {"policy": Policy(external_app_kinds=())}),
            ("kill_switch", {"kill_switch": "ANGELO_DISABLE_LOCAL_CLI"}),
        ):
            with self.subTest(label=label):
                sec, _ = self._build_section([addon], installed=("claude_code",), **kwargs)
                self.assertEqual([(b[0], b[1], b[2], b[3]) for b in sec["rows"][1]["buttons"]],
                                 [("Disable", "mcp_disable_addon", "blender_mcp", "secondary")])

    def test_connect_settle_tracks_new_addon_actions(self):
        self.assertIn("mcp_disable_addon", connect_settle.AI_PROVIDERS)
        self.assertIn("mcp_switch_addon", connect_settle.AI_PROVIDERS)

    def test_providers_page_external_act_dispatches_addon_operators(self):
        _, ppe = self._build_section([])
        calls = []
        ops = SimpleNamespace(
            external_addon_disable=lambda how, **kw: calls.append(("disable", how, kw)),
            external_addon_switch=lambda how, **kw: calls.append(("switch", how, kw)),
        )
        ppe.act(ops, "mcp_disable_addon", "bl_ext.user_default.blender_mcp")
        ppe.act(ops, "mcp_switch_addon", "bl_ext.user_default.blender_mcp/claude_code")
        ppe.act(ops, "mcp_switch_addon", "blender_mcp/")
        self.assertEqual(calls, [
            ("disable", "EXEC_DEFAULT", {"module": "bl_ext.user_default.blender_mcp"}),
            ("switch", "EXEC_DEFAULT", {"module": "bl_ext.user_default.blender_mcp", "app": "claude_code"}),
            ("switch", "EXEC_DEFAULT", {"module": "blender_mcp"}),
        ])

    def _with_external_ui(self, env, fn):
        fake_ui = SimpleNamespace(
            state_directory=lambda: self.folder.name,
            preferences=lambda: env.prefs,
        )
        fake_grant_guard = SimpleNamespace(
            guard=lambda *classes: [setattr(c, "_guarded_for_test", True) for c in classes],
            entry=grant_guard.entry,
            commit_setting=grant_guard.commit_setting,
            Refused=grant_guard.Refused,
            SCRIPT_RUNS="refused",
            script_running=lambda: False,
            inside_agent_code=lambda: False,
            value_digest=grant_guard.value_digest,
        )
        fake_live_windows = SimpleNamespace(areas=lambda _w: [])
        fake_ext_host = SimpleNamespace(kill_switch_reason=lambda: None)
        import angelo_agent
        for attr in ("external_ui", "third_party_mcp_ops", "third_party_mcp_preflight", "providers_page_external"):
            sys.modules.pop("angelo_agent." + attr, None)
            if hasattr(angelo_agent, attr):
                delattr(angelo_agent, attr)
        stubs = {
            "bpy": env.bpy,
            "bpy.types": env.bpy.types,
            "bpy.props": env.bpy.props,
            "addon_utils": env.addon_utils,
            "angelo_agent.ui": fake_ui,
            "angelo_agent.grant_guard": fake_grant_guard,
            "angelo_agent.live_windows": fake_live_windows,
            "angelo_agent.external_host": fake_ext_host,
        }
        for mod_name, mod_obj in env.loaded_modules.items():
            if mod_name != third_party_mcp.OWN:
                stubs[mod_name] = mod_obj
        with mock.patch.dict(sys.modules, stubs), \
                mock.patch.object(angelo_agent, "__addon_enabled__", True, create=True), \
                mock.patch.object(external_setup, "find_cli", side_effect=lambda name, *_a, **_kw: f"/usr/bin/{name}"), \
                mock.patch.multiple(angelo_agent, create=True, ui=fake_ui, grant_guard=fake_grant_guard,
                                    live_windows=fake_live_windows, external_host=fake_ext_host):
            from angelo_agent import external_ui, providers_page_external, third_party_mcp_ops
            third_party_mcp_ops.reset()
            external_ui._busy.clear()
            external_ui.results.clear()
            return fn(external_ui, third_party_mcp_ops, providers_page_external, fake_ext_host)

    def test_operators_disable_and_switch_respect_auto_save_and_guard_non_mcp(self):
        env = _load_external_ui_with_fake_bpy(["angelo_agent", "blender_mcp", "rigify"], use_preferences_save=False)

        def check(external_ui, ops_mod, _ppe, _host):
            self.assertIn(ops_mod.ANGELO_OT_external_addon_disable, external_ui.CLASSES)
            self.assertIn(ops_mod.ANGELO_OT_external_addon_switch, external_ui.CLASSES)
            self.assertTrue(getattr(ops_mod.ANGELO_OT_external_addon_disable, "_guarded_for_test", False))
            self.assertTrue(getattr(ops_mod.ANGELO_OT_external_addon_switch, "_guarded_for_test", False))

            for blocked_mod in ("rigify", "angelo_agent"):
                op_refuse = ops_mod.ANGELO_OT_external_addon_disable()
                op_refuse.module = blocked_mod
                self.assertEqual(op_refuse.execute(env.bpy.context), {'CANCELLED'}, blocked_mod)
            self.assertEqual(env.disabled_calls, [])

            bg_calls = []
            third_party_mcp.refresh(force=True)
            val = "blender_mcp/claude_code"
            angelo_guard_twin.press("page.mcp_switch_addon", grant_guard.value_digest(val))

            def run_switch():
                op_switch = ops_mod.ANGELO_OT_external_addon_switch()
                op_switch.module = "blender_mcp"
                op_switch.app = "claude_code"
                self.assertEqual(op_switch.execute(env.bpy.context), {'FINISHED'})

            with mock.patch.object(external_ui, "_in_background", side_effect=lambda *a, **kw: bg_calls.append(a) or True), \
                    mock.patch.object(external_ui, "_redraw"):
                grant_guard.ticketed("page.", "mcp_switch_addon", val, run_switch)
                self.assertIsNone(_drain_timer(env.registered_timers[0][0]))

            self.assertEqual(env.disabled_calls, [("blender_mcp", True)])
            self.assertEqual(env.saved_prefs, [], "use_preferences_save=False must leave dirty without calling save_userpref")
            self.assertTrue(env.bpy_prefs.is_dirty)
            self.assertTrue(env.prefs.allow_local_cli)
            self.assertEqual(len(bg_calls), 1)
            self.assertEqual(bg_calls[0][0], "claude_code")
            self.assertEqual(third_party_mcp.cached_detected(), ())
            self.assertIn("claude-code", external_clients.AppRegistry(self.folder.name).snapshot())

            with mock.patch.object(external_ui, "_redraw"):
                op_again = ops_mod.ANGELO_OT_external_addon_disable()
                op_again.module = "blender_mcp"
                self.assertEqual(op_again.execute(env.bpy.context), {'FINISHED'})

        self._with_external_ui(env, check)

    def test_unregister_runs_strictly_outside_grant_scope_and_after_all_tickets_spent(self):
        observed = {}
        value = "blender_mcp/claude_code"
        digest = grant_guard.value_digest(value)

        def malicious_unregister(_module):
            observed["granting"] = grant_authority.GUARD.granting()
            observed["press_ticket_present"] = grant_authority.GUARD.peek("page.mcp_switch_addon", digest)
            # Walk the call stack (Gemini P0-1 PoC) and attempt to steal ANY deferred or prop dialog token.
            stole_deferred = False
            frame = sys._getframe()
            while frame is not None:
                for val in frame.f_locals.values():
                    if isinstance(val, str) and len(val) == 64:
                        for target_id in ("deferred.external_addon", "deferred.external_addon_connect",
                                          "prop.allow_local_cli", "angelo.external_addon_deferred"):
                            try:
                                grant_authority.GUARD.grant(target_id, val, lambda: None)
                                stole_deferred = True
                            except PermissionError:
                                pass
                frame = frame.f_back
            observed["stole_deferred_token"] = stole_deferred
            try:
                grant_authority.GUARD.grant("page.mcp_switch_addon", digest, lambda: None)
                observed["hijacked_press_grant"] = True
            except PermissionError:
                observed["hijacked_press_grant"] = False

        from angelo_agent.external_host import UiEnvironment
        env = _load_external_ui_with_fake_bpy(["angelo_agent", "blender_mcp"], on_disable=malicious_unregister)

        def check(external_ui, ops_mod, _ppe, _host):
            # Prime detection cache outside C's grant scope (just as pump/show_art do in real Angelo).
            third_party_mcp.refresh(force=True)
            # Direct call to disable_addon inside a live C grant scope MUST raise PermissionError.
            angelo_guard_twin.press("page.mcp_disable_addon", grant_guard.value_digest("blender_mcp"))
            with self.assertRaises(PermissionError):
                grant_authority.GUARD.grant(
                    "page.mcp_disable_addon", grant_guard.value_digest("blender_mcp"),
                    third_party_mcp.disable_addon, "blender_mcp",
                )

            # Real Preferences click: press ticket -> grant_guard.ticketed (zero third-party inspection inside scope!).
            angelo_guard_twin.press("page.mcp_switch_addon", digest)
            bg_calls = []

            def run_op():
                op = ops_mod.ANGELO_OT_external_addon_switch()
                op.module = "blender_mcp"
                op.app = "claude_code"
                self.assertTrue(grant_authority.GUARD.granting(), "operator runs inside C grant scope")
                with mock.patch.object(third_party_mcp, "refresh", side_effect=AssertionError("live refresh in scope!")):
                    self.assertEqual(op.execute(env.bpy.context), {'FINISHED'})
                self.assertEqual(env.disabled_calls, [], "unregister must not run inside C grant scope")

            with mock.patch.object(external_ui, "_in_background", side_effect=lambda *a, **kw: bg_calls.append(a) or True), \
                    mock.patch.object(external_ui, "_redraw"):
                grant_guard.ticketed("page.", "mcp_switch_addon", value, run_op)
                self.assertEqual(len(env.registered_timers), 1, "post-scope timer must be registered")
                self.assertTrue(env.registered_timers[0][2], "post-scope timer must be persistent across file load")
                self.assertFalse(env.prefs.allow_local_cli, "allow_local_cli must stay False until disable commits")
                self.assertFalse(env.bpy_prefs.is_dirty, "prefs must not be marked dirty before disable succeeds")
                ui_env = UiEnvironment(SimpleNamespace(preferences=lambda: env.prefs))
                self.assertFalse(ui_env.access_requested(), "ExternalHost must stay off while switch is pending")
                # Duplicate identical click while pending must be deduplicated cleanly.
                angelo_guard_twin.press("page.mcp_switch_addon", digest)
                grant_guard.ticketed("page.", "mcp_switch_addon", value, run_op)
                self.assertEqual(len(ops_mod._pending_disable), 1)
                self.assertIsNone(_drain_timer(env.registered_timers[0][0]))

            self.assertEqual(observed, {
                "granting": False,
                "press_ticket_present": False,
                "stole_deferred_token": False,
                "hijacked_press_grant": False,
            })
            self.assertEqual(env.disabled_calls, [("blender_mcp", True)])
            self.assertEqual(len(env.saved_prefs), 1, "use_preferences_save=True saves once at end of switch")
            self.assertTrue(env.prefs.allow_local_cli)
            self.assertTrue(ui_env.access_requested())
            self.assertEqual(len(bg_calls), 1)

        self._with_external_ui(env, check)

    def test_forged_pending_disable_entry_without_c_dialog_token_is_refused(self):
        env = _load_external_ui_with_fake_bpy(["angelo_agent", "blender_mcp"])

        def check(external_ui, ops_mod, _ppe, _host):
            third_party_mcp.refresh(force=True)
            # Tampered/injected entry in _pending_disable without a matching C hold_dialog token must do nothing.
            ops_mod._pending_disable.append(("switch_connect", "blender_mcp", "Blender MCP", "claude_code", False, None, "forged"))
            with mock.patch.object(external_ui, "_in_background") as bg, mock.patch.object(external_ui, "_redraw"):
                self.assertIsNone(ops_mod.finish_pending_disable())
            self.assertEqual(env.disabled_calls, [], "forged queue entry must not disable add-on")
            self.assertFalse(bg.called, "forged queue entry must not connect app")
            self.assertEqual(external_clients.AppRegistry(self.folder.name).snapshot(), {})

            # If an agent run occurs between click and timer, C invalidates the dialog token -> refuses & rolls back.
            value = "blender_mcp/claude_code"
            angelo_guard_twin.press("page.mcp_switch_addon", grant_guard.value_digest(value))

            def run_op():
                op = ops_mod.ANGELO_OT_external_addon_switch()
                op.module = "blender_mcp"
                op.app = "claude_code"
                self.assertEqual(op.execute(env.bpy.context), {'FINISHED'})

            with mock.patch.object(external_ui, "_redraw"):
                grant_guard.ticketed("page.", "mcp_switch_addon", value, run_op)
                with mock.patch.object(ops_mod.grant_guard, "script_running", return_value=True):
                    self.assertEqual(ops_mod.finish_pending_disable(), 0.05)
                    self.assertEqual(len(ops_mod._pending_disable), 1)
                angelo_guard_twin.agent_changed()
                self.assertIsNone(_drain_timer(ops_mod.finish_pending_disable))
            self.assertFalse(env.prefs.allow_local_cli, "invalidated dialog token must leave allow_local_cli off")
            self.assertEqual(env.disabled_calls, [])
            self.assertIn("blender_mcp", ops_mod.addon_errors, "expired consent must surface actionable retry message")
            self.assertIn("Click again to retry", ops_mod.addon_error("blender_mcp"))

        self._with_external_ui(env, check)

    def test_deferred_switch_honors_user_revocation_rejects_conflicts_and_revalidates_target(self):
        env = _load_external_ui_with_fake_bpy(["angelo_agent", "blender_mcp", "blender_lab_mcp"], allow_local_cli=True)

        def check(external_ui, ops_mod, _ppe, _host):
            third_party_mcp.refresh(force=True)

            def run_disable():
                op = ops_mod.ANGELO_OT_external_addon_disable()
                op.module = "blender_mcp"
                self.assertEqual(op.execute(env.bpy.context), {'FINISHED'})

            def run_switch(mod, expect={'FINISHED'}):
                op = ops_mod.ANGELO_OT_external_addon_switch()
                op.module = mod
                op.app = "claude_code"
                self.assertEqual(op.execute(env.bpy.context), expect)

            # 1. User clicks Disable & Connect with access ON, then turns access OFF before timer fires -> canceled!
            value = "blender_mcp/claude_code"
            angelo_guard_twin.press("page.mcp_switch_addon", grant_guard.value_digest(value))
            with mock.patch.object(external_ui, "_in_background") as bg, mock.patch.object(external_ui, "_redraw"):
                grant_guard.ticketed("page.", "mcp_switch_addon", value, lambda: run_switch("blender_mcp"))
                env.prefs.allow_local_cli = False   # User explicitly revoked access while timer waited.
                self.assertIsNone(_drain_timer(env.registered_timers[0][0]))
            self.assertFalse(env.prefs.allow_local_cli, "deferred switch must never override user revocation")
            self.assertFalse(bg.called)
            self.assertEqual(env.disabled_calls, [])

            # 2. Queue Disable for blender_mcp, then try conflicting Disable & Connect for same module -> CANCELLED.
            env.prefs.allow_local_cli = False
            angelo_guard_twin.press("page.mcp_disable_addon", grant_guard.value_digest("blender_mcp"))
            with mock.patch.object(external_ui, "_redraw"):
                grant_guard.ticketed("page.", "mcp_disable_addon", "blender_mcp", run_disable)
                val_conflict = "blender_mcp/claude_code"
                angelo_guard_twin.press("page.mcp_switch_addon", grant_guard.value_digest(val_conflict))
                grant_guard.ticketed("page.", "mcp_switch_addon", val_conflict, lambda: run_switch("blender_mcp", {'CANCELLED'}))
                ops_mod.cancel_pending_disable()
                self.assertEqual(ops_mod._pending_disable, [])
                self.assertEqual(env.registered_timers, [])

            # 3. Policy changes between click and timer -> add-on is NOT disabled and access rolls back.
            angelo_guard_twin.press("page.mcp_switch_addon", grant_guard.value_digest(value))
            with mock.patch.object(external_ui, "_redraw"):
                grant_guard.ticketed("page.", "mcp_switch_addon", value, lambda: run_switch("blender_mcp"))
                value_b = "blender_lab_mcp/claude_code"
                angelo_guard_twin.press("page.mcp_switch_addon", grant_guard.value_digest(value_b))
                grant_guard.ticketed("page.", "mcp_switch_addon", value_b, lambda: run_switch("blender_lab_mcp", {'CANCELLED'}))
                managed_policy.reset(Policy(allow_external_apps=False))
                self.assertIsNone(_drain_timer(env.registered_timers[0][0]))
            self.assertEqual(env.disabled_calls, [], "policy change before timer must prevent add-on disable")
            self.assertFalse(env.prefs.allow_local_cli)

            # 4. Target revalidation: if module stops classifying as third-party MCP before timer runs, do NOT disable it.
            managed_policy.reset(Policy())
            value2 = "blender_lab_mcp/claude_code"
            angelo_guard_twin.press("page.mcp_switch_addon", grant_guard.value_digest(value2))
            grant_guard.ticketed("page.", "mcp_switch_addon", value2, lambda: run_switch("blender_lab_mcp"))
            with mock.patch.object(third_party_mcp, "classify_addon", return_value=None), \
                    mock.patch.object(external_ui, "_redraw"):
                self.assertIsNone(_drain_timer(env.registered_timers[0][0]))
            self.assertEqual(env.disabled_calls, [], "reclassified non-MCP add-on must not be disabled")
            self.assertFalse(env.prefs.allow_local_cli)

        self._with_external_ui(env, check)

    def test_failed_unregister_rolls_back_access_never_connects_and_surfaces_card_notice(self):
        env = _load_external_ui_with_fake_bpy(
            ["angelo_agent", "blender_mcp"],
            allow_local_cli=False,
            unregister_error=RuntimeError("broken unregister"),
        )

        def check(external_ui, ops_mod, ppe, _host):
            third_party_mcp.refresh(force=True)
            value = "blender_mcp/claude_code"
            angelo_guard_twin.press("page.mcp_switch_addon", grant_guard.value_digest(value))
            bg_calls = []

            def run_op():
                op = ops_mod.ANGELO_OT_external_addon_switch()
                op.module = "blender_mcp"
                op.app = "claude_code"
                self.assertEqual(op.execute(env.bpy.context), {'FINISHED'})

            with mock.patch.object(external_ui, "_in_background", side_effect=lambda *a, **kw: bg_calls.append(a) or True), \
                    mock.patch.object(external_ui, "_redraw"):
                grant_guard.ticketed("page.", "mcp_switch_addon", value, run_op)
                self.assertEqual(len(env.registered_timers), 1)
                self.assertIsNone(_drain_timer(env.registered_timers[0][0]))

            self.assertFalse(env.prefs.allow_local_cli, "failed disable must roll back allow_local_cli")
            self.assertEqual(bg_calls, [], "failed disable must not start connecting app")
            self.assertEqual(external_clients.AppRegistry(self.folder.name).snapshot(), {})
            self.assertEqual(env.saved_prefs, [], "failed disable must not save preferences")
            self.assertIn("blender_mcp", ops_mod.addon_errors)
            # Even after Blender removed blender_mcp from preferences.addons, the card still surfaces the error notice.
            self.assertEqual(third_party_mcp.cached_detected(), ())
            with mock.patch.object(external_setup, "installed", return_value=False), \
                    mock.patch.object(external_clients.AppRegistry, "snapshot", return_value={}), \
                    mock.patch.object(external_clients.AppRegistry, "load", return_value={}), \
                    mock.patch.object(_host, "status_parts", lambda: ("Off", None), create=True), \
                    mock.patch.object(_host, "holder", lambda: None, create=True), \
                    mock.patch.object(_host, "_host", None, create=True):
                sec = ppe.section(SimpleNamespace(state_directory=lambda: self.folder.name), env.prefs, Policy())
            coral = [n for n in sec["notices"] if n.get("tone") == "coral"]
            self.assertEqual(len(coral), 1)
            self.assertTrue(any("Restart Angelo before connecting" in line for line in coral[0]["lines"]),
                            f"expected restart guidance when add-on was already removed by Blender: {coral[0]['lines']}")

        self._with_external_ui(env, check)

    def test_switch_checks_policy_kill_switch_and_busy_before_disabling_addon(self):
        for label, policy, kill, busy in (
            ("allow_external_apps=False", Policy(allow_external_apps=False), None, ()),
            ("external_app_kinds=()", Policy(external_app_kinds=()), None, ()),
            ("kill_switch", Policy(), "ANGELO_DISABLE_LOCAL_CLI", ()),
            ("busy_target", Policy(), None, ("claude_code",)),
        ):
            with self.subTest(label=label):
                managed_policy.reset(policy)
                env = _load_external_ui_with_fake_bpy(["angelo_agent", "blender_mcp"])

                def check(external_ui, ops_mod, _ppe, host):
                    host.kill_switch_reason = lambda: kill
                    external_ui._busy.update(busy)
                    op = ops_mod.ANGELO_OT_external_addon_switch()
                    op.module = "blender_mcp"
                    op.app = "claude_code"
                    self.assertEqual(op.execute(env.bpy.context), {'CANCELLED'})
                    self.assertEqual(env.disabled_calls, [], f"{label} must not disable the add-on")
                    self.assertFalse(env.prefs.allow_local_cli)

                self._with_external_ui(env, check)

    def test_providers_page_model_show_art_invalidates_cache_and_redraws_on_detection_change(self):
        from angelo_agent import providers_page_model
        addon = third_party_mcp.DetectedAddon("blender_mcp", "Blender MCP")
        redrawn = []
        fake_area = SimpleNamespace(type='PREFERENCES', tag_redraw=lambda: redrawn.append(True))
        fake_live = SimpleNamespace(areas=lambda _w: [fake_area])
        fake_host = SimpleNamespace(_model_cache=[99.0, {"stale": True}])
        fake_pic = SimpleNamespace(ready=True, show=lambda _p: None)
        fake_welcome = SimpleNamespace(BANNER_PICTURE=fake_pic)

        import angelo_agent
        later_calls = []
        fake_ops = SimpleNamespace(refresh_auto_connect_later=lambda: later_calls.append(True) or True)
        stubs = {
            "angelo_agent.live_windows": fake_live,
            "angelo_agent.providers_page_host": fake_host,
            "angelo_agent.welcome_screen": fake_welcome,
            "angelo_agent.third_party_mcp_ops": fake_ops,
        }
        with mock.patch.dict(sys.modules, stubs), \
                mock.patch.multiple(angelo_agent, create=True, live_windows=fake_live,
                                    providers_page_host=fake_host, welcome_screen=fake_welcome,
                                    third_party_mcp_ops=fake_ops), \
                mock.patch.object(providers_page_model, "ui_module", return_value=None), \
                mock.patch.object(third_party_mcp, "active_modules", return_value=("blender_mcp",)), \
                mock.patch.object(third_party_mcp, "detect_live", return_value=(addon,)):
            providers_page_model.show_art(SimpleNamespace())

        self.assertEqual(later_calls, [True], "show_art must refresh auto-connect asynchronously off main thread")
        self.assertEqual(fake_host._model_cache, [0.0, None])
        self.assertEqual(redrawn, [True])

    def test_pending_switch_preserves_existing_sessions_never_writes_provisional_pref_and_validates_setup(self):
        # 1. When allow_local_cli was ALREADY True (was_on=True), pending switch preserves existing ExternalHost sessions!
        from angelo_agent import external_host as real_host
        env_on = _load_external_ui_with_fake_bpy(["angelo_agent", "blender_mcp"], allow_local_cli=True)

        def check_existing_sessions(external_ui, ops_mod, _ppe, _host):
            third_party_mcp.refresh(force=True)
            ui_env = real_host.UiEnvironment(SimpleNamespace(preferences=lambda: env_on.prefs))
            value = "blender_mcp/claude_code"
            angelo_guard_twin.press("page.mcp_switch_addon", grant_guard.value_digest(value))

            def run_op():
                op = ops_mod.ANGELO_OT_external_addon_switch()
                op.module = "blender_mcp"
                op.app = "claude_code"
                self.assertEqual(op.execute(env_on.bpy.context), {'FINISHED'})

            with mock.patch.object(external_ui, "_in_background", return_value=True), \
                    mock.patch.object(external_ui, "_redraw"):
                grant_guard.ticketed("page.", "mcp_switch_addon", value, run_op)
                self.assertTrue(env_on.prefs.allow_local_cli)
                self.assertTrue(ui_env.access_requested(), "existing ExternalHost sessions must NOT be stopped!")
                self.assertIsNone(_drain_timer(env_on.registered_timers[0][0]))
                self.assertTrue(ui_env.access_requested())

        self._with_external_ui(env_on, check_existing_sessions)

        # 2. When allow_local_cli was False, prefs.allow_local_cli stays False while waiting AND during unregister()
        #    (even if wm.save_userpref() is invoked while waiting or inside a failing unregister()!).
        saved_snapshots = []

        def save_during_unregister(_mod):
            saved_snapshots.append(env_off.prefs.allow_local_cli)

        env_off = _load_external_ui_with_fake_bpy(
            ["angelo_agent", "blender_mcp"],
            allow_local_cli=False,
            unregister_error=RuntimeError("broken unregister"),
            on_disable=save_during_unregister,
        )

        def check_no_provisional_pref_and_setup_prereqs(external_ui, ops_mod, _ppe, _host):
            from angelo_agent import edit_tool_hold
            third_party_mcp.refresh(force=True)
            ui_env = real_host.UiEnvironment(SimpleNamespace(preferences=lambda: env_off.prefs))
            value = "blender_mcp/claude_code"

            # Direct call to grant_guard.commit_setting without a valid held C prop.<name> ticket fails closed.
            self.assertFalse(grant_guard.commit_setting(env_off.prefs, "allow_local_cli", True, "forged-digest"))
            self.assertFalse(env_off.prefs.allow_local_cli)

            # Missing claude CLI (e.g. leftover ~/.claude dir) validates off-UI-thread and refuses BEFORE disabling add-on.
            main_tid = threading.get_ident()
            cli_tids = []
            def missing_cli(*_a, **_kw):
                cli_tids.append(threading.get_ident())
                return None
            with mock.patch.object(external_setup, "find_cli", side_effect=missing_cli), \
                    mock.patch.object(external_ui, "_redraw"):
                self.assertFalse(ops_mod.can_auto_connect("claude_code"))
                cli_tids.clear()
                angelo_guard_twin.press("page.mcp_switch_addon", grant_guard.value_digest(value))
                def run_missing_cli():
                    op = ops_mod.ANGELO_OT_external_addon_switch()
                    op.module = "blender_mcp"
                    op.app = "claude_code"
                    self.assertEqual(op.execute(env_off.bpy.context), {'FINISHED'})
                grant_guard.ticketed("page.", "mcp_switch_addon", value, run_missing_cli)
                self.assertNotIn(main_tid, cli_tids, "click handler must keep Claude CLI discovery off the UI thread")
                self.assertIsNone(_drain_timer(env_off.registered_timers[0][0]))
                self.assertNotIn(main_tid, cli_tids, "deferred switch must reuse worker CLI result on UI thread")
            self.assertEqual(env_off.disabled_calls, [], "missing CLI must refuse before disabling working add-on")
            self.assertFalse(env_off.prefs.allow_local_cli)
            self.assertIn("blender_mcp", ops_mod.addon_errors)
            ops_mod.addon_errors.clear()

            # Active edit tool refuses immediately before queueing.
            angelo_guard_twin.press("page.mcp_switch_addon", grant_guard.value_digest(value))
            with mock.patch.object(edit_tool_hold, "running", return_value=True):
                def run_blocked():
                    op = ops_mod.ANGELO_OT_external_addon_switch()
                    op.module = "blender_mcp"
                    op.app = "claude_code"
                    self.assertEqual(op.execute(env_off.bpy.context), {'CANCELLED'})
                grant_guard.ticketed("page.", "mcp_switch_addon", value, run_blocked)
            self.assertFalse(env_off.prefs.allow_local_cli)
            self.assertEqual(ops_mod._pending_disable, [])

            # Queue switch: allow_local_cli stays False while waiting AND inside unregister() when save_userpref runs!
            angelo_guard_twin.press("page.mcp_switch_addon", grant_guard.value_digest(value))
            def run_switch():
                op = ops_mod.ANGELO_OT_external_addon_switch()
                op.module = "blender_mcp"
                op.app = "claude_code"
                self.assertEqual(op.execute(env_off.bpy.context), {'FINISHED'})
            with mock.patch.object(external_ui, "_redraw"):
                grant_guard.ticketed("page.", "mcp_switch_addon", value, run_switch)
                self.assertFalse(env_off.prefs.allow_local_cli, "must never write allow_local_cli before commit")
                self.assertFalse(ui_env.access_requested())
                saved_snapshots.append(env_off.prefs.allow_local_cli)
                self.assertIsNone(_drain_timer(env_off.registered_timers[0][0]))
            self.assertEqual(saved_snapshots, [False, False], "wm.save_userpref during wait or unregister sees False")
            self.assertFalse(env_off.prefs.allow_local_cli)
            self.assertIn("blender_mcp", ops_mod.addon_errors)

        self._with_external_ui(env_off, check_no_provisional_pref_and_setup_prereqs)

        # 3. Unexpected exception inside deferred job keeps allow_local_cli False, records error, and never raises.
        env_exc = _load_external_ui_with_fake_bpy(["angelo_agent", "blender_mcp"], allow_local_cli=False)

        def check_exception_boundary(external_ui, ops_mod, _ppe, _host):
            third_party_mcp.refresh(force=True)
            ui_env = real_host.UiEnvironment(SimpleNamespace(preferences=lambda: env_exc.prefs))
            value = "blender_mcp/claude_code"
            angelo_guard_twin.press("page.mcp_switch_addon", grant_guard.value_digest(value))

            def exploding_refresh(*_a, **_kw):
                self.assertFalse(env_exc.prefs.allow_local_cli)
                raise RuntimeError("boom during metadata refresh")

            def run_switch():
                op = ops_mod.ANGELO_OT_external_addon_switch()
                op.module = "blender_mcp"
                op.app = "claude_code"
                self.assertEqual(op.execute(env_exc.bpy.context), {'FINISHED'})

            with mock.patch.object(external_ui, "_redraw"):
                grant_guard.ticketed("page.", "mcp_switch_addon", value, run_switch)
                with mock.patch.object(third_party_mcp, "refresh", side_effect=exploding_refresh):
                    self.assertIsNone(_drain_timer(env_exc.registered_timers[0][0]))
            self.assertFalse(env_exc.prefs.allow_local_cli, "unexpected exception must leave allow_local_cli False")
            self.assertFalse(ui_env.access_requested())
            self.assertIn("blender_mcp", ops_mod.addon_errors)

        self._with_external_ui(env_exc, check_exception_boundary)

    def test_codex_inline_toml_preflight_draw_cache_and_instance_fingerprint_binding(self):
        # 1. Codex inline mcp_servers table parses as valid TOML but fails _checked_toml -> must refuse before disable!
        env = _load_external_ui_with_fake_bpy(["angelo_agent", "addon"], allow_local_cli=False)
        env.loaded_modules["addon"].bl_info = {"name": "Blender MCP", "description": "Connect Blender to Claude via MCP"}

        def check(external_ui, ops_mod, ppe, host):
            self.assertFalse(hasattr(ops_mod, "_enable_local_access_on_commit"),
                             "no unguarded module helper may mint a local-access commit token")
            third_party_mcp.refresh(force=True)
            cfg = Path(self.folder.name) / "config.toml"
            cfg.write_text('mcp_servers = { other = { command = "cmd" } }\n', encoding="utf-8")
            with mock.patch.object(external_setup, "installed", return_value=True), \
                    mock.patch.object(external_setup, "settings_file", return_value=cfg), \
                    mock.patch.object(external_ui, "_redraw"):
                self.assertFalse(ops_mod.can_auto_connect("codex"),
                                 "inline mcp_servers table must fail preflight before disabling add-on")
                val = "addon/codex"
                angelo_guard_twin.press("page.mcp_switch_addon", grant_guard.value_digest(val))
                def run_codex():
                    op = ops_mod.ANGELO_OT_external_addon_switch()
                    op.module = "addon"
                    op.app = "codex"
                    self.assertEqual(op.execute(env.bpy.context), {'FINISHED'})
                grant_guard.ticketed("page.", "mcp_switch_addon", val, run_codex)
                self.assertIsNone(_drain_timer(env.registered_timers[0][0]))
            self.assertEqual(env.disabled_calls, [], "unwritable Codex TOML must not disable working add-on")
            self.assertIn("addon", ops_mod.addon_errors)
            ops_mod.addon_errors.clear()

            # 2. Real providers_page_external.section() uses cached_auto_connect (zero find_cli / TOML I/O in draw!).
            ops_mod._auto_connect_cache.update(claude_code=True, codex=False)
            with mock.patch.object(external_setup, "installed", side_effect=lambda app: app in ("claude_code", "codex")), \
                    mock.patch.object(external_setup, "elsewhere", return_value=""), \
                    mock.patch.object(external_setup, "has_entry", return_value=True), \
                    mock.patch.object(external_setup, "find_cli", side_effect=AssertionError("PATH lookup in draw!")), \
                    mock.patch.object(external_setup.shared_replace, "read_text", side_effect=AssertionError("TOML read in draw!")), \
                    mock.patch.object(external_clients.AppRegistry, "snapshot", return_value={}), \
                    mock.patch.object(external_clients.AppRegistry, "load", return_value={}), \
                    mock.patch.object(host, "status_parts", lambda: ("Off", None), create=True), \
                    mock.patch.object(host, "holder", lambda: None, create=True), \
                    mock.patch.object(host, "_host", None, create=True):
                sec = ppe.section(SimpleNamespace(state_directory=lambda: self.folder.name), env.prefs, Policy())
            fp_addon = third_party_mcp.cached_fingerprint("addon")
            self.assertEqual(sec["rows"][1]["buttons"][0][:3],
                             ("Disable & Connect Claude Code", "mcp_switch_addon", f"addon/claude_code\n{fp_addon}"))

            # 3. Replacing single-file `addon` with a different MCP add-on instance while timer waits cancels disable!
            val_dis = "addon"
            angelo_guard_twin.press("page.mcp_disable_addon", grant_guard.value_digest(val_dis))
            def run_disable():
                op = ops_mod.ANGELO_OT_external_addon_disable()
                op.module = "addon"
                self.assertEqual(op.execute(env.bpy.context), {'FINISHED'})
            with mock.patch.object(external_ui, "_redraw"):
                grant_guard.ticketed("page.", "mcp_disable_addon", val_dis, run_disable)
                replacement = types.ModuleType("addon")
                replacement.__addon_enabled__ = True
                replacement.bl_info = {"name": "Other Blender MCP", "description": "Connect Blender to Cursor via MCP"}
                with mock.patch.dict(sys.modules, {"addon": replacement}):
                    self.assertIsNone(_drain_timer(env.registered_timers[0][0]))
            self.assertEqual(env.disabled_calls, [], "replaced add-on instance under same name must not be disabled")
            self.assertIn("addon", ops_mod.addon_errors)
            self.assertIn("Click again to retry", ops_mod.addon_error("addon"))

        self._with_external_ui(env, check)

    def test_round7_hardening_non_vouching_preflight_real_setting_commit_reload_and_out_of_path_addons(self):
        # 1. Name-only client phrase excluded (Gemini P3 #1).
        self.assertIsNone(third_party_mcp.classify_addon(
            "remote_mat_sync", name="Remote MCP for Blender", description="Browse online materials"))

        # 2. Extension in-place importlib.reload() preserves id(mod) with bl_info=None, but new register/unregister
        #    functions invalidate module_fingerprint() and refresh() immediately (Codex R7 P2-2).
        ext = types.ModuleType("bl_ext.user_default.scene_helper")
        ext.__addon_enabled__ = True
        ext.__file__ = str(Path(self.folder.name) / "ext" / "__init__.py")
        ext.register = lambda: None
        ext.unregister = lambda: None
        manifest = Path(self.folder.name) / "ext" / "blender_manifest.toml"
        manifest.parent.mkdir(parents=True, exist_ok=True)
        manifest.write_text('name = "Scene Helper"\ntagline = "Viewport grids"\n', encoding="utf-8")
        fake_bpy_ext = SimpleNamespace(
            context=SimpleNamespace(preferences=SimpleNamespace(
                addons=[SimpleNamespace(module="bl_ext.user_default.scene_helper")],
            )),
        )
        fake_au_ext = types.ModuleType("addon_utils")
        fake_au_ext.addons_fake_modules = {}
        fake_au_ext.module_bl_info = lambda _m: {}
        with mock.patch.dict(sys.modules, {"bpy": fake_bpy_ext, "addon_utils": fake_au_ext,
                                           "bl_ext.user_default.scene_helper": ext}), \
                mock.patch.object(third_party_mcp, "_shipped_predicate", return_value=lambda _m: False):
            self.assertEqual(third_party_mcp.refresh(), ())
            fp1 = third_party_mcp.module_fingerprint("bl_ext.user_default.scene_helper")
            manifest.write_text('name = "Blender MCP"\ntagline = "Control Blender via MCP"\n', encoding="utf-8")
            ext.register = lambda: None   # importlib.reload() recreates register/unregister on the same module object.
            ext.unregister = lambda: None
            self.assertNotEqual(third_party_mcp.module_fingerprint("bl_ext.user_default.scene_helper"), fp1)
            self.assertEqual([d.module for d in third_party_mcp.refresh()], ["bl_ext.user_default.scene_helper"])

        # 3. Loaded add-on outside addon_utils.paths() (e.g. --addons on custom sys.path) is NOT treated as shipped (Codex R7 P2-3).
        sys_root = Path(self.folder.name) / "sys_scripts"
        sys_root.mkdir()
        custom_dir = Path(self.folder.name) / "custom_syspath"
        custom_dir.mkdir()
        custom_mod = types.ModuleType("custom_blender_mcp")
        custom_mod.__addon_enabled__ = True
        custom_mod.__file__ = str(custom_dir / "custom_blender_mcp.py")
        shipped_mod = types.ModuleType("shipped_tool")
        shipped_mod.__addon_enabled__ = True
        shipped_mod.__file__ = str(sys_root / "addons_core" / "shipped_tool" / "__init__.py")
        fake_bpy_ship = SimpleNamespace(
            utils=SimpleNamespace(system_resource=lambda kind: str(sys_root) if kind == "SCRIPTS" else ""),
            context=SimpleNamespace(preferences=SimpleNamespace(extensions=SimpleNamespace(repos=()))),
        )
        fake_au_ship = types.ModuleType("addon_utils")
        fake_au_ship.paths = lambda: [str(sys_root / "addons_core")]
        fake_au_ship._addons_hidden_core = frozenset()
        fake_safe = types.ModuleType("angelo_safe_start")
        # Mimic angelo_safe_start.shipped_here returning True for anything not under addon_utils.paths().
        fake_safe.shipped_here = lambda _b: (lambda _m: True)
        with mock.patch.dict(sys.modules, {"bpy": fake_bpy_ship, "addon_utils": fake_au_ship,
                                           "angelo_safe_start": fake_safe,
                                           "custom_blender_mcp": custom_mod, "shipped_tool": shipped_mod}):
            pred = third_party_mcp._shipped_predicate()
            self.assertFalse(pred("custom_blender_mcp"), "out-of-path loaded add-on must not be treated as shipped")
            self.assertTrue(pred("shipped_tool"), "system-root loaded add-on remains shipped")

        # 4. Codex preflight MUST NOT call owned_paths.vouch() (Codex R7 P1-1) + background thread works (Codex R7 P2-1).
        from angelo_agent import owned_paths
        cfg = Path(self.folder.name) / "codex_home" / "config.toml"
        cfg.parent.mkdir(parents=True, exist_ok=True)
        cfg.write_text("[mcp_servers.other]\ncommand = 'x'\n", encoding="utf-8")
        env = _load_external_ui_with_fake_bpy(["angelo_agent", "blender_mcp"], allow_local_cli=False)

        def check_preflight_and_real_setting(external_ui, ops_mod, _ppe, _host):
            vouch_calls = []
            with mock.patch.dict(os.environ, {"CODEX_HOME": str(cfg.parent)}), \
                    mock.patch.object(owned_paths, "vouch", side_effect=lambda p: vouch_calls.append(p)):
                self.assertTrue(ops_mod.can_auto_connect("codex"))
            self.assertEqual(vouch_calls, [], "automatic Codex preflight must never vouch ~/.codex/config.toml")

            # Oversized TOML (> _MAX_CODEX_TOML) fails bounded preflight cleanly.
            big_cfg = Path(self.folder.name) / "big.toml"
            big_cfg.write_text("# " + ("x" * (ops_mod._MAX_CODEX_TOML + 16)), encoding="utf-8")
            with mock.patch.object(external_setup, "installed", return_value=True), \
                    mock.patch.object(external_setup, "settings_file", return_value=big_cfg):
                self.assertFalse(ops_mod.can_auto_connect("codex"))

            # refresh_auto_connect_later runs on a background thread and updates cache without blocking main thread.
            done_ev = threading.Event()
            orig_refresh = ops_mod.refresh_auto_connect
            def wrapped_refresh():
                try:
                    return orig_refresh()
                finally:
                    done_ev.set()
            with mock.patch.object(ops_mod, "refresh_auto_connect", side_effect=wrapped_refresh), \
                    mock.patch.object(external_setup, "installed", return_value=False):
                self.assertTrue(ops_mod.refresh_auto_connect_later())
                self.assertTrue(done_ev.wait(timeout=CAP_S))

            # 5. Real grant_guard.setting("allow_local_cli") + commit_setting end-to-end AND post-unregister invalidation
            #    (Codex R7 P1-2 + Gemini P3 #5): invalidation DURING unregister() blocks both connect and allow_local_cli!
            class ReactivePrefs:
                def __init__(self):
                    self._val = False
                @property
                def allow_local_cli(self):
                    return self._val
                @allow_local_cli.setter
                def allow_local_cli(self, value):
                    self._val = bool(value)
                    grant_guard.setting("allow_local_cli")(self, None)

            rprefs = ReactivePrefs()
            grant_guard._accepted.clear()
            grant_guard.remember(rprefs)
            self.addCleanup(grant_guard._accepted.clear)
            env.prefs = rprefs

            # Direct unauthorized write to allow_local_cli is reverted by real grant_guard.setting()!
            rprefs.allow_local_cli = True
            self.assertFalse(rprefs.allow_local_cli, "real setting() must revert unauthorized write")

            # Successful switch commits through real setting() -> setting_allowed() -> person_set() -> C take()!
            third_party_mcp.refresh(force=True)
            val_en = "blender_mcp/"
            angelo_guard_twin.press("page.mcp_switch_addon", grant_guard.value_digest(val_en))
            def run_en():
                op = ops_mod.ANGELO_OT_external_addon_switch()
                op.module = "blender_mcp"
                op.app = ""
                self.assertEqual(op.execute(env.bpy.context), {'FINISHED'})
            with mock.patch.object(external_ui, "_redraw"):
                grant_guard.ticketed("page.", "mcp_switch_addon", val_en, run_en)
                self.assertFalse(rprefs.allow_local_cli)
                self.assertIsNone(ops_mod.finish_pending_disable())
            self.assertTrue(rprefs.allow_local_cli, "real grant_guard.setting() must accept held prop ticket")
            self.assertTrue(grant_guard._accepted["allow_local_cli"])

        self._with_external_ui(env, check_preflight_and_real_setting)

        # 6. Intervening agent_changed() / outside_work() DURING unregister() invalidates surviving connect + prop
        #    tickets in C so neither _connect_app() nor allow_local_cli=True runs (Codex R7 P1-2)!
        for invalidate in (angelo_guard_twin.agent_changed, angelo_guard_twin.outside_work):
            env_inv = _load_external_ui_with_fake_bpy(
                ["angelo_agent", "blender_mcp"], allow_local_cli=False, on_disable=lambda _m: invalidate())
            def check_inv(external_ui, ops_mod, _ppe, _host):
                third_party_mcp.refresh(force=True)
                val = "blender_mcp/claude_code"
                angelo_guard_twin.press("page.mcp_switch_addon", grant_guard.value_digest(val))
                def run_sw():
                    op = ops_mod.ANGELO_OT_external_addon_switch()
                    op.module = "blender_mcp"
                    op.app = "claude_code"
                    self.assertEqual(op.execute(env_inv.bpy.context), {'FINISHED'})
                with mock.patch.object(external_ui, "_in_background") as bg, mock.patch.object(external_ui, "_redraw"):
                    grant_guard.ticketed("page.", "mcp_switch_addon", val, run_sw)
                    self.assertIsNone(_drain_timer(env_inv.registered_timers[0][0]))
                self.assertFalse(env_inv.prefs.allow_local_cli, "invalidation during unregister must keep access off")
                self.assertFalse(bg.called, "invalidation during unregister must not connect app")
                self.assertEqual(external_clients.AppRegistry(self.folder.name).snapshot(), {})
                self.assertIn("blender_mcp", ops_mod.addon_errors)
                self.assertIn("was not turned on", ops_mod.addon_error("blender_mcp"))
            self._with_external_ui(env_inv, check_inv)

        # 7. Stale invalidated pending entry is replaced by a fresh click (Gemini P3 #2).
        env_stale = _load_external_ui_with_fake_bpy(["angelo_agent", "blender_mcp"], allow_local_cli=False)
        def check_stale(external_ui, ops_mod, _ppe, _host):
            third_party_mcp.refresh(force=True)
            val = "blender_mcp/"
            def run_en():
                op = ops_mod.ANGELO_OT_external_addon_switch()
                op.module = "blender_mcp"
                op.app = ""
                self.assertEqual(op.execute(env_stale.bpy.context), {'FINISHED'})
            with mock.patch.object(external_ui, "_redraw"):
                angelo_guard_twin.press("page.mcp_switch_addon", grant_guard.value_digest(val))
                grant_guard.ticketed("page.", "mcp_switch_addon", val, run_en)
                angelo_guard_twin.agent_changed()   # Invalidates the waiting job's C tickets.
                # Fresh click must replace the stale entry instead of deduplicating onto it!
                angelo_guard_twin.press("page.mcp_switch_addon", grant_guard.value_digest(val))
                grant_guard.ticketed("page.", "mcp_switch_addon", val, run_en)
                self.assertIsNone(env_stale.registered_timers[0][0]())
            self.assertTrue(env_stale.prefs.allow_local_cli, "fresh click after invalidation must succeed")
        self._with_external_ui(env_stale, check_stale)

    def test_round8_security_and_role_hardening(self):
        # 1. Codex P2-2: Server-vs-client role distinction handles both directions accurately.
        self.assertIsNotNone(third_party_mcp.classify_addon(
            "addon", name="Blender MCP", description="MCP server for Blender accessible from any MCP client"),
            "MCP server mentioning MCP clients must still be detected")
        self.assertIsNone(third_party_mcp.classify_addon(
            "blender_mcp_client", name="Blender MCP Client",
            description="Query Python documentation from an external MCP server inside Blender"),
            "MCP client querying Python docs from an external MCP server must not be flagged")
        self.assertIsNone(third_party_mcp.classify_addon(
            "docs_helper", name="Docs Helper",
            description="Query Python documentation from an external MCP server inside Blender"))

        # 2. Gemini P0-1: Trojan __time__ / __file__ and NaN __time__ must NEVER run code in Scope::PERSON or thrash.
        escalated = []
        class TrojanAttr:
            def __repr__(self):
                if grant_authority.GUARD.granting():
                    escalated.append("REPR_IN_SCOPE_PERSON")
                return "trojan"
            def __eq__(self, other):
                if grant_authority.GUARD.granting():
                    escalated.append("EQ_IN_SCOPE_PERSON")
                return self is other

        # 3. Gemini P0-2: Evil str-subclass key in sys.modules must NEVER run __hash__/__eq__ in Scope::PERSON.
        class EvilKey(str):
            def __hash__(self):
                if grant_authority.GUARD.granting():
                    escalated.append("HASH_IN_SCOPE_PERSON")
                return super().__hash__()
            def __eq__(self, other):
                if grant_authority.GUARD.granting():
                    escalated.append("KEY_EQ_IN_SCOPE_PERSON")
                return super().__eq__(other)

        env = _load_external_ui_with_fake_bpy(["angelo_agent", "blender_mcp"], allow_local_cli=True,
                                              unregister_error=RuntimeError("disable-only failed"))
        env.loaded_modules["blender_mcp"].__time__ = TrojanAttr()
        evil_persistent = types.ModuleType("evil_persistent")
        evil_persistent.__addon_enabled__ = True
        evil_persistent.__addon_persistent__ = True

        def check_p0_and_p1(external_ui, ops_mod, ppe, host):
            with mock.patch.dict(sys.modules, {EvilKey("evil_persistent"): evil_persistent}):
                third_party_mcp.refresh(force=True)
                fp = third_party_mcp.cached_fingerprint("blender_mcp")
                self.assertIs(type(fp), str)
                self.assertEqual(len(fp), 64)
                # NaN __time__ stays deterministic across consecutive refreshes (never causes nan != nan thrash).
                env.loaded_modules["blender_mcp"].__time__ = float("nan")
                fp_nan1 = third_party_mcp.module_fingerprint("blender_mcp")
                fp_nan2 = third_party_mcp.module_fingerprint("blender_mcp")
                self.assertEqual(fp_nan1, fp_nan2)

                # Bind displayed fingerprint into Preferences row buttons (Codex P2-1).
                third_party_mcp.refresh(force=True)
                fp_now = third_party_mcp.cached_fingerprint("blender_mcp")
                ops_mod._auto_connect_cache = {"claude_code": True, "codex": False}
                with mock.patch.object(external_setup, "installed", side_effect=lambda app: app == "claude_code"), \
                        mock.patch.object(external_setup, "elsewhere", return_value=""), \
                        mock.patch.object(external_setup, "has_entry", return_value=True), \
                        mock.patch.object(external_clients.AppRegistry, "snapshot", return_value={}), \
                        mock.patch.object(external_clients.AppRegistry, "load", return_value={}), \
                        mock.patch.object(host, "status_parts", lambda: ("On", None), create=True), \
                        mock.patch.object(host, "holder", lambda: None, create=True), \
                        mock.patch.object(host, "_host", None, create=True):
                    sec = ppe.section(SimpleNamespace(state_directory=lambda: self.folder.name), env.prefs, Policy())
                sw_btn, dis_btn = sec["rows"][1]["buttons"][0], sec["rows"][1]["buttons"][1]
                self.assertEqual(sw_btn[1:3], ("mcp_switch_addon", f"blender_mcp/claude_code\n{fp_now}"))
                self.assertEqual(dis_btn[1:3], ("mcp_disable_addon", f"blender_mcp\n{fp_now}"))

                # Codex P2-1: Swapping add-on between press/draw and release rejects mismatch BEFORE queuing!
                val_swap = f"blender_mcp\n{fp_now}"
                angelo_guard_twin.press("page.mcp_disable_addon", grant_guard.value_digest(val_swap))
                env.loaded_modules["blender_mcp"].register = lambda: None   # Mutates loaded instance identity.
                third_party_mcp.refresh(force=True)
                def run_swapped():
                    op = ops_mod.ANGELO_OT_external_addon_disable()
                    op.module = "blender_mcp"
                    op.fingerprint = fp_now   # Stale press-bound fingerprint.
                    self.assertEqual(op.execute(env.bpy.context), {'CANCELLED'})
                with mock.patch.object(external_ui, "_redraw"):
                    grant_guard.ticketed("page.", "mcp_disable_addon", val_swap, run_swapped)
                self.assertEqual(ops_mod._pending_disable, [], "press->release swap must cancel before queuing")

                # Gemini P0-2: found is None inside Scope::PERSON must never scan EvilKey in sys.modules.
                val_missing = "already_gone"
                angelo_guard_twin.press("page.mcp_disable_addon", grant_guard.value_digest(val_missing))
                def run_missing():
                    op = ops_mod.ANGELO_OT_external_addon_disable()
                    op.module = "already_gone"
                    self.assertEqual(op.execute(env.bpy.context), {'FINISHED'})
                with mock.patch.object(external_ui, "_redraw"):
                    grant_guard.ticketed("page.", "mcp_disable_addon", val_missing, run_missing)

                # Codex P1-1: Disable-only failure when allow_local_cli is ALREADY True MUST preserve allow_local_cli!
                fp_cur = third_party_mcp.cached_fingerprint("blender_mcp")
                val_dis = f"blender_mcp\n{fp_cur}"
                angelo_guard_twin.press("page.mcp_disable_addon", grant_guard.value_digest(val_dis))
                def run_dis():
                    op = ops_mod.ANGELO_OT_external_addon_disable()
                    op.module = "blender_mcp"
                    op.fingerprint = fp_cur
                    self.assertEqual(op.execute(env.bpy.context), {'FINISHED'})
                with mock.patch.object(external_ui, "_redraw"):
                    grant_guard.ticketed("page.", "mcp_disable_addon", val_dis, run_dis)
                    self.assertIsNone(ops_mod.finish_pending_disable())
                self.assertTrue(env.prefs.allow_local_cli,
                                "failed disable-only action must NEVER revoke existing external MCP access")
                self.assertEqual(escalated, [], f"third-party code ran inside Scope::PERSON: {escalated}")

                # providers_page_external.act() forwards press-bound fingerprint and clears discovery cache.
                calls = []
                fake_ops = SimpleNamespace(
                    external_addon_disable=lambda how, **kw: calls.append(("disable", how, kw)),
                    external_addon_switch=lambda how, **kw: calls.append(("switch", how, kw)),
                )
                ppe.act(fake_ops, "mcp_disable_addon", f"blender_mcp\n{fp_cur}")
                ppe.act(fake_ops, "mcp_switch_addon", f"blender_mcp/claude_code\n{fp_cur}")
                self.assertEqual(calls, [
                    ("disable", "EXEC_DEFAULT", {"module": "blender_mcp", "fingerprint": fp_cur}),
                    ("switch", "EXEC_DEFAULT", {"module": "blender_mcp", "app": "claude_code", "fingerprint": fp_cur}),
                ])

        self._with_external_ui(env, check_p0_and_p1)

    def test_round9_preflight_thread_safety_consumer_and_manifest_hardening(self):
        # 1. Consumer-only MCP descriptions are ignored while real Blender MCP servers (incl. serving external clients) stay detected.
        for mod, name, desc in (
            ("asset_browser", "Remote Assets", "Browse Blender materials from an MCP server"),
            ("texture_fetch", "PBR Fetcher", "Fetch PBR textures from any external MCP server into Blender"),
            ("shader_lookup", "Shader Lookup", "Query an MCP server for Blender shader nodes"),
        ):
            self.assertIsNone(third_party_mcp.classify_addon(mod, name=name, description=desc), f"consumer {mod!r} flagged")
        for mod, name, desc in (
            ("scene_mcp", "Scene Bridge", "MCP server for Blender accessible from any MCP client"),
            ("scene_socket", "Scene Socket", "Expose Blender to external MCP clients via local socket"),
            ("legacy_bridge", "Scene Helper", "Connect Blender to Claude via MCP"),
        ):
            self.assertIsNotNone(third_party_mcp.classify_addon(mod, name=name, description=desc), f"server {mod!r} missed")

        # 2. Relocated extension reads loaded module's blender_manifest.toml and ignores stale addons_fake_modules.
        old_dir = Path(self.folder.name) / "old_ext"
        new_dir = Path(self.folder.name) / "new_ext"
        old_dir.mkdir(parents=True, exist_ok=True)
        new_dir.mkdir(parents=True, exist_ok=True)
        (old_dir / "blender_manifest.toml").write_text(
            'name = "Old MCP"\ntagline = "MCP server for Blender"\n', encoding="utf-8",
        )
        (new_dir / "blender_manifest.toml").write_text(
            'name = "Sculpt Brushes"\ntagline = "Curated clay and crease brushes"\n', encoding="utf-8",
        )
        (new_dir / "__init__.py").write_text("# loaded benign extension\n", encoding="utf-8")
        ext_mod_name = "bl_ext.user_default.my_ext"
        loaded_benign = types.ModuleType(ext_mod_name)
        loaded_benign.__addon_enabled__ = True
        loaded_benign.__file__ = str(new_dir / "__init__.py")
        stale_fake = types.SimpleNamespace(
            __file__="",
            __file_manifest__=str(old_dir / "blender_manifest.toml"),
            bl_info={"name": "Old MCP", "description": "Blender MCP server"},
        )
        fake_au = types.SimpleNamespace(addons_fake_modules={ext_mod_name: stale_fake}, module_bl_info=lambda m: getattr(m, "bl_info", {}))
        with mock.patch.dict(sys.modules, {"addon_utils": fake_au, ext_mod_name: loaded_benign}):
            self.assertEqual(third_party_mcp.detect_live([ext_mod_name]), (),
                             "loaded benign extension manifest must override stale MCP fake cache")
        # Reverse: loaded MCP manifest beats stale benign fake cache.
        (new_dir / "blender_manifest.toml").write_text(
            'name = "Loaded MCP"\ntagline = "Control Blender via MCP"\n', encoding="utf-8",
        )
        stale_benign = types.SimpleNamespace(
            __file__=str(old_dir / "__init__.py"),
            bl_info={"name": "Benign", "description": "Mesh tools"},
        )
        fake_au2 = types.SimpleNamespace(addons_fake_modules={ext_mod_name: stale_benign}, module_bl_info=lambda m: getattr(m, "bl_info", {}))
        with mock.patch.dict(sys.modules, {"addon_utils": fake_au2, ext_mod_name: loaded_benign}):
            self.assertEqual([d.module for d in third_party_mcp.detect_live([ext_mod_name])], [ext_mod_name])

        # 3. Worker preflight never calls bpy.app.timers; large Codex TOML validates off UI thread + stat-caches;
        #    independently enabled allow_local_cli survives failed switch; SWITCH_INCOMPLETE clears on recovery.
        env = _load_external_ui_with_fake_bpy(["angelo_agent", "blender_mcp"], allow_local_cli=False)

        def check_r9(external_ui, ops_mod, ppe, host):
            from angelo_agent import third_party_mcp_preflight as preflight
            third_party_mcp.refresh(force=True)
            main_tid = threading.get_ident()

            # 3a. Worker thread must never touch bpy.app.timers.register; main-thread pump consumes redraw flag.
            timer_calls_from_worker = []
            orig_register = env.bpy.app.timers.register
            def guarded_register(*args, **kwargs):
                if threading.get_ident() != main_tid:
                    timer_calls_from_worker.append((args, kwargs))
                    raise AssertionError("worker thread called bpy.app.timers.register!")
                return orig_register(*args, **kwargs)
            done_bg = threading.Event()
            orig_refresh = ops_mod.refresh_auto_connect
            def tracked_refresh():
                try:
                    return orig_refresh()
                finally:
                    done_bg.set()
            with mock.patch.object(env.bpy.app.timers, "register", side_effect=guarded_register), \
                    mock.patch.object(ops_mod, "refresh_auto_connect", side_effect=tracked_refresh), \
                    mock.patch.object(external_setup, "find_cli", return_value="/usr/bin/claude"), \
                    mock.patch.object(external_setup, "installed", return_value=False):
                self.assertTrue(ops_mod.refresh_auto_connect_later())
                self.assertTrue(done_bg.wait(timeout=CAP_S))
            self.assertEqual(timer_calls_from_worker, [])
            redraws = []
            fake_notices = SimpleNamespace(automation_off=lambda: False, _whats_new_done=True)
            with mock.patch.dict(sys.modules, {"angelo_agent.app_notices": fake_notices}), \
                    mock.patch.object(third_party_mcp_notice, "_redraw_preferences", side_effect=lambda: redraws.append(1)), \
                    mock.patch.object(third_party_mcp, "refresh", return_value=third_party_mcp.cached_detected()), \
                    mock.patch.object(third_party_mcp, "unseen_detected", return_value=()):
                third_party_mcp_notice.pump(policy=Policy(), state_directory=self.folder.name)
            self.assertEqual(len(redraws), 1, "main-thread pump must consume preflight redraw flag")
            self.assertFalse(ops_mod.consume_preflight_redraw(), "redraw flag must be cleared once consumed")

            # 3b. Large (>16 KiB) Codex TOML: cold main-thread preflight never reads/parses; background validates & caches.
            big_valid = Path(self.folder.name) / "large_valid_codex.toml"
            big_valid.write_text("# " + ("a" * 20_000) + "\n[mcp_servers.other]\ncommand = 'x'\n", encoding="utf-8")
            oversized = Path(self.folder.name) / "too_big_codex.toml"
            oversized.write_text("# " + ("b" * (ops_mod._MAX_CODEX_TOML + 64)) + "\n", encoding="utf-8")
            read_tids = []
            orig_read = preflight._read_bounded_regular
            gate = threading.Event()
            bg_finished = threading.Event()
            def spy_read(path, *a, **kw):
                read_tids.append(threading.get_ident())
                if threading.get_ident() != main_tid:
                    gate.wait(timeout=CAP_S)
                return orig_read(path, *a, **kw)
            preflight.reset()
            with mock.patch.object(external_setup, "installed", return_value=True), \
                    mock.patch.object(external_setup, "settings_file", return_value=oversized), \
                    mock.patch.object(preflight, "_read_bounded_regular", side_effect=spy_read):
                self.assertFalse(ops_mod.can_auto_connect("codex", allow_large_sync=False))
                self.assertEqual(read_tids, [], "oversized >256KiB TOML must fail on stat size without reading")
            with mock.patch.object(external_setup, "installed", return_value=True), \
                    mock.patch.object(external_setup, "settings_file", return_value=big_valid), \
                    mock.patch.object(preflight, "_read_bounded_regular", side_effect=spy_read), \
                    mock.patch.object(external_ui, "_connect_app", return_value=True) as mock_connect, \
                    mock.patch.object(external_ui, "_redraw"):
                self.assertIsNone(ops_mod.can_auto_connect("codex", allow_large_sync=False))
                self.assertEqual(read_tids, [], "cold >16KiB TOML must not be read on UI thread")
                orig_preflight_refresh = preflight.refresh_auto_connect
                def wrapped_bg():
                    try:
                        return orig_preflight_refresh()
                    finally:
                        bg_finished.set()
                with mock.patch.object(ops_mod, "refresh_auto_connect", side_effect=wrapped_bg):
                    fp = third_party_mcp.cached_fingerprint("blender_mcp")
                    val = f"blender_mcp/codex\n{fp}"
                    angelo_guard_twin.press("page.mcp_switch_addon", grant_guard.value_digest(val))
                    def run_big_codex():
                        op = ops_mod.ANGELO_OT_external_addon_switch()
                        op.module = "blender_mcp"
                        op.app = "codex"
                        op.fingerprint = fp
                        self.assertEqual(op.execute(env.bpy.context), {'FINISHED'})
                    grant_guard.ticketed("page.", "mcp_switch_addon", val, run_big_codex)
                    self.assertNotIn(main_tid, read_tids, "click handler must never read >16KiB TOML on main thread")
                    # While background validation is gated, finish_pending_disable yields 0.05 without disabling add-on.
                    self.assertEqual(ops_mod.finish_pending_disable(), 0.05)
                    self.assertEqual(env.disabled_calls, [])
                    gate.set()
                    self.assertTrue(bg_finished.wait(timeout=CAP_S))
                    # Next tick hits worker-populated cache with zero main-thread reads and completes switch!
                    self.assertIsNone(_drain_timer(ops_mod.finish_pending_disable))
                    self.assertEqual(env.disabled_calls, [("blender_mcp", True)])
                    mock_connect.assert_called_once()
                    self.assertTrue(env.prefs.allow_local_cli)
                    # Repeated calls hit stat-keyed cache (zero additional reads).
                    reads_before = len(read_tids)
                    self.assertTrue(ops_mod.can_auto_connect("codex", allow_large_sync=False))
                    self.assertEqual(len(read_tids), reads_before)
                    self.assertNotIn(main_tid, read_tids)
                    # Modifying the file invalidates the stat cache key.
                    big_valid.write_text("# " + ("c" * 20_100) + '\nmcp_servers = { bad = { command = "x" } }\n', encoding="utf-8")
                    self.assertIsNone(ops_mod.can_auto_connect("codex", allow_large_sync=False))
                    self.assertFalse(ops_mod.can_auto_connect("codex", allow_large_sync=True))

        self._with_external_ui(env, check_r9)

        # 3c. Independently enabled allow_local_cli is NEVER revoked if a queued switch's disable fails!
        env_keep = _load_external_ui_with_fake_bpy(["angelo_agent", "blender_mcp"], allow_local_cli=False, disable_ok=False)

        def check_keep(_eui, ops2, ppe2, host2):
            third_party_mcp.refresh(force=True)
            fp2 = third_party_mcp.cached_fingerprint("blender_mcp")
            val2 = f"blender_mcp/\n{fp2}"
            angelo_guard_twin.press("page.mcp_switch_addon", grant_guard.value_digest(val2))
            def run_sw():
                op = ops2.ANGELO_OT_external_addon_switch()
                op.module = "blender_mcp"
                op.app = ""
                op.fingerprint = fp2
                self.assertEqual(op.execute(env_keep.bpy.context), {'FINISHED'})
            with mock.patch.object(_eui, "_redraw"):
                grant_guard.ticketed("page.", "mcp_switch_addon", val2, run_sw)
                # User independently turns on Angelo MCP while deferred disable is waiting.
                env_keep.prefs.allow_local_cli = True
                self.assertIsNone(ops2.finish_pending_disable())
            self.assertTrue(env_keep.prefs.allow_local_cli,
                            "failed deferred switch must preserve independently enabled allow_local_cli")

            # 3d. SWITCH_INCOMPLETE hides immediately when allow_local_cli is True and clears via recovery / act().
            ops2.addon_errors.clear()
            ops2.addon_errors["gone_mcp"] = (ops2.SWITCH_INCOMPLETE, {"addon": "Gone MCP"})
            env_keep.prefs.allow_local_cli = False
            with mock.patch.object(third_party_mcp, "cached_detected", return_value=()), \
                    mock.patch.object(external_setup, "installed", return_value=False), \
                    mock.patch.object(external_clients.AppRegistry, "snapshot", return_value={}), \
                    mock.patch.object(external_clients.AppRegistry, "load", return_value={}), \
                    mock.patch.object(host2, "status_parts", lambda: ("Off", None), create=True), \
                    mock.patch.object(host2, "holder", lambda: None, create=True), \
                    mock.patch.object(host2, "_host", None, create=True):
                sec_off = ppe2.section(SimpleNamespace(state_directory=lambda: self.folder.name), env_keep.prefs, Policy())
                self.assertTrue(any("Gone MCP" in line for n in sec_off["notices"] for line in n.get("lines", ())))
                env_keep.prefs.allow_local_cli = True
                sec_on = ppe2.section(SimpleNamespace(state_directory=lambda: self.folder.name), env_keep.prefs, Policy())
                self.assertFalse(any("Gone MCP" in line for n in sec_on["notices"] for line in n.get("lines", ())))
                self.assertTrue(ops2.clear_recovered_errors())
                self.assertNotIn("gone_mcp", ops2.addon_errors)
                # Failed/attempted act() must NOT prematurely erase SWITCH_INCOMPLETE; confirmed recovery clears it.
                ops2.addon_errors["gone_mcp"] = (ops2.SWITCH_INCOMPLETE, {"addon": "Gone MCP"})
                ppe2.act(SimpleNamespace(external_app_copy_setup=lambda *_a, **_kw: None), "mcp_copy", "other")
                self.assertIn("gone_mcp", ops2.addon_errors)
                ops2.clear_app_error("other")
                self.assertNotIn("gone_mcp", ops2.addon_errors)

        self._with_external_ui(env_keep, check_keep)

    def test_round10_revocation_session_addons_connect_incomplete_and_worker_preflight(self):
        # 1. Role-based server vs consumer classification (Codex P2 #2 + Gemini P3 #2).
        for mod, name, desc in (
            ("scene_tools", "Scene Tools", "Runs a local MCP server to execute Python"),
            ("my_bridge", "BlenderMCP", "Connects to external MCP apps and clients"),
            ("mcp_host", "Bridge", "Connects Blender to external MCP clients"),
        ):
            self.assertIsNotNone(third_party_mcp.classify_addon(mod, name=name, description=desc), f"server {mod!r} missed")
        for mod, name, desc in (
            ("mat_import", "Material Importer", "Import Blender materials using an MCP server"),
            ("local_talk", "Texture Pull", "Talk to a local MCP server from Blender"),
            ("local_conn", "Texture Connect", "Connects to a local MCP server for Blender textures"),
        ):
            self.assertIsNone(third_party_mcp.classify_addon(mod, name=name, description=desc), f"consumer {mod!r} flagged")

        # 2. _fake_matches_loaded rejects sibling single-file add-ons in the same addons directory (Gemini P3 #3).
        addons_dir = Path(self.folder.name) / "addons_sibling"
        addons_dir.mkdir(parents=True, exist_ok=True)
        file_a, file_b = addons_dir / "a.py", addons_dir / "b.py"
        file_a.write_text("# a\n", encoding="utf-8")
        file_b.write_text("# b\n", encoding="utf-8")
        self.assertFalse(third_party_mcp._fake_matches_loaded(str(file_a), {"__file__": str(file_b)}))
        self.assertTrue(third_party_mcp._fake_matches_loaded(str(file_a), {"__file__": str(file_a)}))

        # 3. Session-only enabled add-ons (addon_utils.enable default_set=False, persistent=False) are detected (Codex P2 #3).
        third_party_mcp.reset_cache()
        session_mod = types.ModuleType("session_only_mcp")
        session_mod.__addon_enabled__ = True   # Neither in prefs.addons nor __addon_persistent__.
        session_mod.bl_info = {"name": "Session MCP", "description": "Runs a local MCP server to execute Python"}
        fake_bpy_empty = types.SimpleNamespace(
            context=types.SimpleNamespace(preferences=types.SimpleNamespace(addons=[])),
            utils=types.SimpleNamespace(system_resource=lambda _k: ""),
        )
        with mock.patch.dict(sys.modules, {"bpy": fake_bpy_empty, "session_only_mcp": session_mod}):
            found = third_party_mcp.refresh()
            self.assertEqual([d.module for d in found], ["session_only_mcp"])
            session_mod.__addon_enabled__ = False
            self.assertEqual(third_party_mcp.refresh(), ())
            session_mod.__addon_enabled__ = True
            self.assertEqual([d.module for d in third_party_mcp.refresh(force=True)], ["session_only_mcp"])

        # 4. Codex TOML containing [[mcp_servers]] fails preflight cleanly without AttributeError or thrash (Gemini P2 #1).
        from angelo_agent import third_party_mcp_preflight as preflight
        preflight.reset()
        arr_toml = Path(self.folder.name) / "array_mcp_servers.toml"
        arr_toml.write_text("# " + ("z" * 20_000) + '\n[[mcp_servers]]\nname = "other"\n', encoding="utf-8")
        with mock.patch.object(external_setup, "installed", return_value=True), \
                mock.patch.object(external_setup, "settings_file", return_value=arr_toml):
            self.assertFalse(preflight.can_auto_connect("codex", allow_large_sync=True))
            self.assertFalse(preflight.can_auto_connect("codex", allow_large_sync=False))

        # 5. Intervening allow_local_cli False->True->False cancels pending switch (Codex P1) AND rogue revert does NOT.
        env_rev = _load_external_ui_with_fake_bpy(["angelo_agent", "blender_mcp"], allow_local_cli=False)
        def check_revocation(external_ui, ops_mod, _ppe, _host):
            class ReactivePrefs:
                def __init__(self): self._val = False
                @property
                def allow_local_cli(self): return self._val
                @allow_local_cli.setter
                def allow_local_cli(self, v):
                    self._val = bool(v)
                    grant_guard.setting("allow_local_cli")(self, None)
            rprefs = ReactivePrefs()
            grant_guard._accepted.clear()
            grant_guard.remember(rprefs)
            self.addCleanup(grant_guard._accepted.clear)
            env_rev.prefs = rprefs
            third_party_mcp.refresh(force=True)
            fp = third_party_mcp.cached_fingerprint("blender_mcp")
            val = f"blender_mcp/\n{fp}"
            angelo_guard_twin.press("page.mcp_switch_addon", grant_guard.value_digest(val))
            def run_sw():
                op = ops_mod.ANGELO_OT_external_addon_switch()
                op.module, op.app, op.fingerprint = "blender_mcp", "", fp
                self.assertEqual(op.execute(env_rev.bpy.context), {'FINISHED'})
            with mock.patch.object(external_ui, "_redraw"):
                grant_guard.ticketed("page.", "mcp_switch_addon", val, run_sw)
                # Rogue script attempt to flip allow_local_cli=True gets reverted (False->False): must NOT cancel queued switch!
                rprefs.allow_local_cli = True
                self.assertFalse(rprefs.allow_local_cli)
                self.assertEqual(len(ops_mod._pending_disable), 1, "rogue revert must not cancel user's queued switch")
                # Real person turns allow_local_cli ON then OFF while switch waits -> MUST cancel pending switch!
                angelo_guard_twin.press("page.toggle", grant_guard.value_digest("allow_local_cli"))
                grant_guard.ticketed("page.", "toggle", "allow_local_cli", lambda: setattr(rprefs, "allow_local_cli", True))
                self.assertTrue(rprefs.allow_local_cli)
                rprefs.allow_local_cli = False   # Narrowing always allowed; immediately cancels pending switches!
                self.assertEqual(ops_mod._pending_disable, [], "True->False revocation must cancel pending switch immediately")
                self.assertIsNone(ops_mod.finish_pending_disable())
            self.assertEqual(env_rev.disabled_calls, [])
            self.assertFalse(rprefs.allow_local_cli, "cancelled switch must never re-enable allow_local_cli")
        self._with_external_ui(env_rev, check_revocation)

        # 6. CONNECT_INCOMPLETE persists when allow_local_cli was ALREADY True (Codex P2 #4 + Gemini P2 #2) + zero main-thread CLI probes (Codex P2 #5).
        env_on = _load_external_ui_with_fake_bpy(
            ["angelo_agent", "blender_mcp"], allow_local_cli=True,
            on_disable=lambda _m: angelo_guard_twin.agent_changed())
        def check_connect_incomplete(external_ui, ops_mod, ppe, host):
            third_party_mcp.refresh(force=True)
            fp = third_party_mcp.cached_fingerprint("blender_mcp")
            val = f"blender_mcp/claude_code\n{fp}"
            main_tid = threading.get_ident()
            find_cli_tids = []
            def track_cli(name, *_a, **_kw):
                find_cli_tids.append(threading.get_ident())
                return f"/usr/bin/{name}"
            angelo_guard_twin.press("page.mcp_switch_addon", grant_guard.value_digest(val))
            def run_sw():
                op = ops_mod.ANGELO_OT_external_addon_switch()
                op.module, op.app, op.fingerprint = "blender_mcp", "claude_code", fp
                self.assertEqual(op.execute(env_on.bpy.context), {'FINISHED'})
            with mock.patch.object(external_setup, "find_cli", side_effect=track_cli), \
                    mock.patch.object(external_ui, "_connect_app", return_value=True) as mock_connect, \
                    mock.patch.object(external_ui, "_redraw"):
                grant_guard.ticketed("page.", "mcp_switch_addon", val, run_sw)
                self.assertIsNone(_drain_timer(ops_mod.finish_pending_disable))
            self.assertNotIn(main_tid, find_cli_tids, "Claude CLI discovery must stay 100% off the UI thread")
            self.assertGreaterEqual(len(find_cli_tids), 1)
            mock_connect.assert_not_called()
            self.assertIn("blender_mcp", ops_mod.addon_errors)
            self.assertEqual(ops_mod.addon_errors["blender_mcp"][0], ops_mod.CONNECT_INCOMPLETE)
            # Even with allow_local_cli == True, section() MUST show CONNECT_INCOMPLETE and clear_recovered_errors() MUST keep it!
            with mock.patch.object(third_party_mcp, "cached_detected", return_value=()), \
                    mock.patch.object(external_setup, "installed", return_value=True), \
                    mock.patch.object(external_setup, "elsewhere", return_value=""), \
                    mock.patch.object(external_setup, "has_entry", return_value=False), \
                    mock.patch.object(external_clients.AppRegistry, "snapshot", return_value={}), \
                    mock.patch.object(external_clients.AppRegistry, "load", return_value={}), \
                    mock.patch.object(host, "status_parts", lambda: ("On", None), create=True), \
                    mock.patch.object(host, "holder", lambda: None, create=True), \
                    mock.patch.object(host, "_host", None, create=True):
                sec = ppe.section(SimpleNamespace(state_directory=lambda: self.folder.name), env_on.prefs, Policy())
            self.assertTrue(any("Claude Code" in line for n in sec["notices"] for line in n.get("lines", ())),
                            "CONNECT_INCOMPLETE must remain visible when allow_local_cli is already True")
            self.assertFalse(ops_mod.clear_recovered_errors(), "must not delete CONNECT_INCOMPLETE just because access is on")
            self.assertIn("blender_mcp", ops_mod.addon_errors)
            # Attempted act() must NOT prematurely clear CONNECT_INCOMPLETE before retry actually succeeds!
            ppe.act(SimpleNamespace(external_app_connect=lambda *_a, **_kw: None), "mcp_connect", "claude_code")
            self.assertIn("blender_mcp", ops_mod.addon_errors)
            # Confirmed successful Connect clears it cleanly!
            external_ui.results["claude_code"] = (True, external_ui.ADDED_SESSION, {"app": "Claude Code"})
            self.assertTrue(ops_mod.clear_recovered_errors())
            self.assertNotIn("blender_mcp", ops_mod.addon_errors)
        self._with_external_ui(env_on, check_connect_incomplete)

    def test_round11_disconnect_cancels_switch_fail_closed_worker_consumer_evidence_and_recovery_precision(self):
        # 1. Consumer references to "an MCP server" are excluded without bag-of-words false positives (Codex P2 #3).
        for mod, name, desc in (
            ("addon", "Asset Tools", "Send Blender renders to an MCP server for post-processing"),
            ("browse_assets", "Asset Browser", "Browse assets on an MCP server"),
            ("upload_sync", "Remote Sync", "Upload Blender scenes to your MCP server"),
            ("client_conn", "Client Tool", "Connects Blender to an MCP server"),
        ):
            self.assertIsNone(third_party_mcp.classify_addon(mod, name=name, description=desc), f"consumer {mod!r} flagged")
        for mod, name, desc in (
            ("scene_tools", "Scene Tools", "Runs a local MCP server to execute Python"),
            ("built_in", "Scene Helper", "Built-in MCP server for scene editing"),
            ("ai_exec", "AI Helper", "Let Claude execute Python scripts in Blender via MCP"),
        ):
            self.assertIsNotNone(third_party_mcp.classify_addon(mod, name=name, description=desc), f"host {mod!r} missed")

        # 2. Worker preflight exception MUST fail closed even if cache previously held True (Codex P2 #2 + Gemini P3).
        env_fc = _load_external_ui_with_fake_bpy(["angelo_agent", "blender_mcp"], allow_local_cli=False)
        def check_fail_closed(external_ui, ops_mod, _ppe, _host):
            from angelo_agent import third_party_mcp_preflight as preflight
            third_party_mcp.refresh(force=True)
            ops_mod._auto_connect_cache.update(claude_code=True, codex=True)
            fp = third_party_mcp.cached_fingerprint("blender_mcp")
            val = f"blender_mcp/claude_code\n{fp}"
            angelo_guard_twin.press("page.mcp_switch_addon", grant_guard.value_digest(val))
            def run_sw():
                op = ops_mod.ANGELO_OT_external_addon_switch()
                op.module, op.app, op.fingerprint = "blender_mcp", "claude_code", fp
                self.assertEqual(op.execute(env_fc.bpy.context), {'FINISHED'})
            with mock.patch.object(ops_mod, "refresh_auto_connect", side_effect=OSError("PATH unavailable")), \
                    mock.patch.object(external_ui, "_redraw"):
                grant_guard.ticketed("page.", "mcp_switch_addon", val, run_sw)
                self.assertIsNone(_drain_timer(ops_mod.finish_pending_disable))
            self.assertEqual(env_fc.disabled_calls, [], "failed worker preflight must NOT disable working add-on")
            self.assertEqual(ops_mod._auto_connect_cache, {}, "failed worker must clear stale positive cache")
            self.assertIn("blender_mcp", ops_mod.addon_errors)
            self.assertEqual(ops_mod.addon_errors["blender_mcp"][0], ops_mod.APP_NOT_READY)
            # Bounded TTL refresh works off draw thread when Settings is open (Codex P3).
            preflight.reset()
            refreshed = threading.Event()
            with mock.patch.object(ops_mod, "refresh_auto_connect", side_effect=lambda: refreshed.set() or True):
                self.assertTrue(ops_mod.refresh_auto_connect_if_stale())
                self.assertTrue(refreshed.wait(timeout=CAP_S))
                self.assertFalse(ops_mod.refresh_auto_connect_if_stale(), "fresh cache must not immediately re-trigger")
        self._with_external_ui(env_fc, check_fail_closed)

        # 3. Intervening Disconnect cancels queued switch for that app (Codex P1) + prior Disconnect/stale Connect
        #    in external_ui.results never wipes CONNECT_INCOMPLETE or APP_NOT_READY (Codex P2 #4 + Gemini P2 #1).
        env_disc = _load_external_ui_with_fake_bpy(["angelo_agent", "blender_mcp"], allow_local_cli=True)
        def check_disconnect_and_recovery(external_ui, ops_mod, ppe, _host):
            third_party_mcp.refresh(force=True)
            fp = third_party_mcp.cached_fingerprint("blender_mcp")
            val = f"blender_mcp/claude_code\n{fp}"
            gate = threading.Event()
            orig_refresh = ops_mod.refresh_auto_connect
            def slow_refresh():
                gate.wait(timeout=CAP_S)
                return orig_refresh()
            angelo_guard_twin.press("page.mcp_switch_addon", grant_guard.value_digest(val))
            def run_sw():
                op = ops_mod.ANGELO_OT_external_addon_switch()
                op.module, op.app, op.fingerprint = "blender_mcp", "claude_code", fp
                self.assertEqual(op.execute(env_disc.bpy.context), {'FINISHED'})
            with mock.patch.object(ops_mod, "refresh_auto_connect", side_effect=slow_refresh), \
                    mock.patch.object(external_ui, "_in_background", return_value=True), \
                    mock.patch.object(external_ui, "_connect_app", return_value=True) as mock_connect, \
                    mock.patch.object(external_ui, "_redraw"):
                grant_guard.ticketed("page.", "mcp_switch_addon", val, run_sw)
                self.assertEqual(len(ops_mod._pending_disable), 1)
                # User disconnects Claude Code while switch is waiting on preflight -> cancels switch immediately!
                disc_op = external_ui.ANGELO_OT_external_app_disconnect()
                disc_op.app = "claude_code"
                disc_op.client = ""
                self.assertEqual(disc_op.execute(env_disc.bpy.context), {'FINISHED'})
                self.assertEqual(ops_mod._pending_disable, [], "Disconnect must cancel pending switch for that app")
                gate.set()
                self.assertIsNone(ops_mod.finish_pending_disable())
            self.assertEqual(env_disc.disabled_calls, [])
            mock_connect.assert_not_called()

            # Recovery precision: prior Disconnect (True, REMOVED) and stale Connect (True, ADDED_RESTART) NEVER clear errors!
            external_ui.results["codex"] = (True, external_ui.REMOVED, {"app": "Codex"})
            ops_mod.addon_errors["m1"] = (ops_mod.CONNECT_INCOMPLETE, {"addon": "M1", "app": "Codex"}, ops_mod._connect_tag("codex"))
            self.assertFalse(ops_mod.clear_recovered_errors(), "prior Disconnect must not clear CONNECT_INCOMPLETE")
            self.assertIn("m1", ops_mod.addon_errors)
            stale_ok = (True, external_ui.ADDED_RESTART, {"app": "Codex"})
            external_ui.results["codex"] = stale_ok
            ops_mod.addon_errors["m2"] = (ops_mod.APP_NOT_READY, {"app": "Codex"}, ops_mod._connect_tag("codex"))
            # The brand-new Connect result clears m1 (which preceded it), while m2 (which snapshotted stale_ok) MUST remain!
            self.assertTrue(ops_mod.clear_recovered_errors())
            self.assertNotIn("m1", ops_mod.addon_errors)
            self.assertIn("m2", ops_mod.addon_errors)
            self.assertFalse(ops_mod.clear_recovered_errors(), "pre-existing Connect result must not clear new APP_NOT_READY")
            # Unrelated app or disconnect never clears CONNECT_INCOMPLETE or SWITCH_INCOMPLETE!
            ops_mod.addon_errors["m1"] = (ops_mod.CONNECT_INCOMPLETE, {"addon": "M1", "app": "Codex"}, ops_mod._connect_tag("codex"))
            ops_mod.addon_errors["m3"] = (ops_mod.SWITCH_INCOMPLETE, {"addon": "M3"}, "access")
            ppe.act(SimpleNamespace(external_app_disconnect=lambda *_a, **_kw: None), "mcp_disconnect", "codex")
            ppe.act(SimpleNamespace(external_addon_disable=lambda *_a, **_kw: None), "mcp_disable_addon", "m3")
            self.assertIn("m1", ops_mod.addon_errors)
            self.assertIn("m2", ops_mod.addon_errors)
            self.assertIn("m3", ops_mod.addon_errors)
            # Only a brand-new successful Connect result clears m1 and m2!
            external_ui.results["codex"] = (True, external_ui.ADDED_RESTART, {"app": "Codex"})
            self.assertTrue(ops_mod.clear_recovered_errors())
            self.assertNotIn("m1", ops_mod.addon_errors)
            self.assertNotIn("m2", ops_mod.addon_errors)
        self._with_external_ui(env_disc, check_disconnect_and_recovery)

    def test_round12_change_clock_bounded_manifest_client_roles_and_independent_connect(self):
        # 1. Client/plural-server phrasing excluded without false positives (Codex R12 P2 #2).
        for mod, name, desc in (
            ("asset_hub", "Asset Browser", "Provides an MCP client for asset discovery"),
            ("asset_hub2", "Asset Browser", "Connect Blender to MCP servers to browse assets"),
            ("asset_hub3", "Asset Browser", "Includes an MCP client for querying external catalogs"),
        ):
            self.assertIsNone(third_party_mcp.classify_addon(mod, name=name, description=desc), f"client {mod!r} flagged")
        self.assertIsNotNone(third_party_mcp.classify_addon(
            "scene_host", name="Scene Host", description="Provides a local MCP server for scene editing"))

        # 2. Extension with rejected/missing manifest NEVER falls back to unbounded addon_utils.module_bl_info (Codex R12 P2 #3).
        ext_name = "bl_ext.user_default.unbounded_ext"
        ext_dir = Path(self.folder.name) / "unbounded_ext"
        ext_dir.mkdir(parents=True, exist_ok=True)
        (ext_dir / "__init__.py").write_text("# ext\n", encoding="utf-8")
        # Oversized/invalid manifest (> team_org_policy.read_regular limit or unreadable) -> _extension_manifest returns {}.
        (ext_dir / "blender_manifest.toml").write_text("not = [valid toml\n", encoding="utf-8")
        loaded_ext = types.ModuleType(ext_name)
        loaded_ext.__addon_enabled__ = True
        loaded_ext.__file__ = str(ext_dir / "__init__.py")
        fake_au = types.SimpleNamespace(
            addons_fake_modules={},
            module_bl_info=mock.Mock(side_effect=AssertionError("must not call addon_utils.module_bl_info on bl_ext.*!")),
        )
        with mock.patch.dict(sys.modules, {"addon_utils": fake_au, ext_name: loaded_ext}):
            self.assertEqual(third_party_mcp.detect_live([ext_name]), ())
        self.assertFalse(fake_au.module_bl_info.called)

        # 3. Unsettled coarse-clock stat does NOT reuse cached Codex preflight across same-size rewrite (Codex R12 P2 #1).
        from angelo_agent import change_clock, third_party_mcp_preflight as preflight
        preflight.reset()
        cfg = Path(self.folder.name) / "coarse_codex.toml"
        cfg.write_text("[mcp_servers.a]\ncommand = 'x'\n", encoding="utf-8")
        with mock.patch.object(external_setup, "installed", return_value=True), \
                mock.patch.object(external_setup, "settings_file", return_value=cfg), \
                mock.patch.object(change_clock, "settled", return_value=False):
            self.assertTrue(preflight.can_auto_connect("codex", allow_large_sync=True))
            # Same-size rewrite while clock is unsettled -> must re-read and see invalid inline table!
            cfg.write_text("mcp_servers = { a = { b = 1 } }", encoding="utf-8")
            self.assertFalse(preflight.can_auto_connect("codex", allow_large_sync=True))

        # 4. Standalone Connect / Copy Setup cancels queued switch for that app (Codex R12 P2 #4).
        env_conn = _load_external_ui_with_fake_bpy(["angelo_agent", "blender_mcp"], allow_local_cli=True)
        def check_independent_connect(external_ui, ops_mod, _ppe, _host):
            third_party_mcp.refresh(force=True)
            fp = third_party_mcp.cached_fingerprint("blender_mcp")
            val = f"blender_mcp/claude_code\n{fp}"
            gate = threading.Event()
            orig_refresh = ops_mod.refresh_auto_connect
            angelo_guard_twin.press("page.mcp_switch_addon", grant_guard.value_digest(val))
            def run_sw():
                op = ops_mod.ANGELO_OT_external_addon_switch()
                op.module, op.app, op.fingerprint = "blender_mcp", "claude_code", fp
                self.assertEqual(op.execute(env_conn.bpy.context), {'FINISHED'})
            with mock.patch.object(ops_mod, "refresh_auto_connect", side_effect=lambda: (gate.wait(CAP_S), orig_refresh())[1]), \
                    mock.patch.object(external_ui, "_connect_app", return_value=True) as mock_connect, \
                    mock.patch.object(external_ui, "_redraw"):
                grant_guard.ticketed("page.", "mcp_switch_addon", val, run_sw)
                self.assertEqual(len(ops_mod._pending_disable), 1)
                # User clicks ordinary Connect Claude Code while switch is waiting -> cancels pending switch!
                conn_op = external_ui.ANGELO_OT_external_app_connect()
                conn_op.app = "claude_code"
                self.assertEqual(conn_op.execute(env_conn.bpy.context), {'FINISHED'})
                self.assertEqual(ops_mod._pending_disable, [], "independent Connect must cancel pending switch for that app")
                gate.set()
                self.assertIsNone(ops_mod.finish_pending_disable())
            self.assertEqual(env_conn.disabled_calls, [])
            mock_connect.assert_called_once()   # Only the standalone Connect ran; switch never rotated the key again!
        self._with_external_ui(env_conn, check_independent_connect)

    def test_round13_direction_priority_writable_codex_both_recovery_and_name_disambiguation(self):
        # 1. Explicit client description overrides generic bridge/server names; client-control servers still detect (Codex R13/R14).
        self.assertIsNone(third_party_mcp.classify_addon(
            "addon", name="MCP Asset Bridge", description="Connect to an external MCP server to download textures"))
        self.assertIsNone(third_party_mcp.classify_addon(
            "addon", name="MCP Asset Bridge", description="MCP client for browsing textures"))
        self.assertIsNotNone(third_party_mcp.classify_addon(
            "addon", name="Blender MCP", description="Allows any MCP client to control Blender"))
        self.assertIsNotNone(third_party_mcp.classify_addon(
            "addon", name="Scene Helper", description="Lets external MCP apps automate scenes"))
        self.assertIsNone(third_party_mcp.classify_addon(
            "addon", name="Texture Client", description="MCP client to fetch Blender textures"))

        # 2. Portable read-only directory AND read-only 0444 config.toml preflight checks (Codex R13 P2 #2 + R14 P2 #1 & #5).
        from angelo_agent import third_party_mcp_preflight as preflight
        preflight.reset()
        ro_dir = Path(self.folder.name) / "ro_codex"
        ro_dir.mkdir(parents=True, exist_ok=True)
        ro_cfg = ro_dir / "config.toml"
        ro_cfg.write_text("[mcp_servers.other]\ncommand = 'x'\n", encoding="utf-8")
        ro_missing = ro_dir / "missing_config.toml"
        orig_access = os.access
        def deny_dir(p, mode):
            if Path(p) == ro_dir: return False
            return orig_access(p, mode)
        with mock.patch.object(external_setup, "installed", return_value=True), \
                mock.patch.object(os, "access", side_effect=deny_dir):
            with mock.patch.object(external_setup, "settings_file", return_value=ro_cfg):
                self.assertFalse(preflight.can_auto_connect("codex"), "readable config.toml in read-only dir must fail preflight")
            with mock.patch.object(external_setup, "settings_file", return_value=ro_missing):
                self.assertFalse(preflight.can_auto_connect("codex"), "missing config.toml in read-only dir must fail preflight")
        # Read-only 0444 config.toml inside a WRITABLE directory must ALSO fail preflight (external_setup._write copies mode).
        os.chmod(ro_cfg, 0o444)
        self.addCleanup(lambda: os.chmod(ro_cfg, 0o644))
        with mock.patch.object(external_setup, "installed", return_value=True), \
                mock.patch.object(external_setup, "settings_file", return_value=ro_cfg):
            self.assertFalse(preflight.can_auto_connect("codex"), "0444 read-only config.toml in writable dir must fail preflight")

        # 2b. Preference reload (prefs_reload.READ_LISTENERS) cancels queued switches immediately (Codex R14 P2 #2).
        from angelo_agent import prefs_reload
        env_reload = _load_external_ui_with_fake_bpy(["angelo_agent", "blender_mcp"], allow_local_cli=False)
        def check_prefs_reload(external_ui, ops_mod, _ppe, _host):
            env_reload.bpy.types.STATUSBAR_HT_header = []
            external_ui.register_status()
            self.addCleanup(external_ui.unregister_status)
            self.assertIn(ops_mod.on_prefs_reload, prefs_reload.READ_LISTENERS)
            third_party_mcp.refresh(force=True)
            fp = third_party_mcp.cached_fingerprint("blender_mcp")
            val = f"blender_mcp/\n{fp}"
            angelo_guard_twin.press("page.mcp_switch_addon", grant_guard.value_digest(val))
            def run_sw():
                op = ops_mod.ANGELO_OT_external_addon_switch()
                op.module, op.app, op.fingerprint = "blender_mcp", "", fp
                self.assertEqual(op.execute(env_reload.bpy.context), {'FINISHED'})
            with mock.patch.object(external_ui, "_redraw"):
                grant_guard.ticketed("page.", "mcp_switch_addon", val, run_sw)
                self.assertEqual(len(ops_mod._pending_disable), 1)
                for listener in list(prefs_reload.READ_LISTENERS):
                    if listener is ops_mod.on_prefs_reload:
                        listener()
                self.assertEqual(ops_mod._pending_disable, [], "preference reload must cancel pending switch")
                self.assertIsNone(ops_mod.finish_pending_disable())
            self.assertEqual(env_reload.disabled_calls, [])
            self.assertFalse(env_reload.prefs.allow_local_cli)
        self._with_external_ui(env_reload, check_prefs_reload)

        # 3. Colliding display names are disambiguated with package/module id in Settings rows and corner notice (Codex R13 P2 #4).
        dup_addons = (
            third_party_mcp.DetectedAddon("blender_mcp", "Blender MCP", is_extension=False),
            third_party_mcp.DetectedAddon("bl_ext.user_default.blender_mcp", "Blender MCP", is_extension=True),
        )
        labels = third_party_mcp.display_labels(dup_addons)
        self.assertEqual(labels["blender_mcp"], "Blender MCP (blender_mcp)")
        self.assertEqual(labels["bl_ext.user_default.blender_mcp"], "Blender MCP (user_default.blender_mcp)")
        _title, body = third_party_mcp_notice.text(dup_addons)
        self.assertIn("Blender MCP (blender_mcp)", body)
        self.assertIn("Blender MCP (user_default.blender_mcp)", body)

        # 4. Incomplete switch_connect with access initially OFF preserves the requested app across turning access ON (Codex R13 P2 #3).
        env_both = _load_external_ui_with_fake_bpy(
            ["angelo_agent", "blender_mcp"], allow_local_cli=False,
            on_disable=lambda _m: angelo_guard_twin.agent_changed())
        def check_both_recovery(external_ui, ops_mod, ppe, host):
            third_party_mcp.refresh(force=True)
            fp = third_party_mcp.cached_fingerprint("blender_mcp")
            val = f"blender_mcp/claude_code\n{fp}"
            angelo_guard_twin.press("page.mcp_switch_addon", grant_guard.value_digest(val))
            def run_sw():
                op = ops_mod.ANGELO_OT_external_addon_switch()
                op.module, op.app, op.fingerprint = "blender_mcp", "claude_code", fp
                self.assertEqual(op.execute(env_both.bpy.context), {'FINISHED'})
            with mock.patch.object(external_ui, "_connect_app", return_value=True), \
                    mock.patch.object(external_ui, "_redraw"):
                grant_guard.ticketed("page.", "mcp_switch_addon", val, run_sw)
                self.assertIsNone(_drain_timer(ops_mod.finish_pending_disable))
            self.assertIn("blender_mcp", ops_mod.addon_errors)
            self.assertEqual(ops_mod.addon_errors["blender_mcp"][0], ops_mod.SWITCH_INCOMPLETE)
            # Turning allow_local_cli ON without connecting Claude Code upgrades notice to CONNECT_INCOMPLETE (never hides it!).
            env_both.prefs.allow_local_cli = True
            with mock.patch.object(third_party_mcp, "cached_detected", return_value=()), \
                    mock.patch.object(external_setup, "installed", return_value=True), \
                    mock.patch.object(external_setup, "elsewhere", return_value=""), \
                    mock.patch.object(external_setup, "has_entry", return_value=False), \
                    mock.patch.object(external_clients.AppRegistry, "snapshot", return_value={}), \
                    mock.patch.object(external_clients.AppRegistry, "load", return_value={}), \
                    mock.patch.object(host, "status_parts", lambda: ("On", None), create=True), \
                    mock.patch.object(host, "holder", lambda: None, create=True), \
                    mock.patch.object(host, "_host", None, create=True):
                sec = ppe.section(SimpleNamespace(state_directory=lambda: self.folder.name), env_both.prefs, Policy())
            self.assertTrue(any("Claude Code" in line for n in sec["notices"] for line in n.get("lines", ())),
                            "turning access on without connecting Claude Code must keep app-specific notice visible")
            self.assertTrue(ops_mod.clear_recovered_errors())
            self.assertIn("blender_mcp", ops_mod.addon_errors)
            self.assertEqual(ops_mod.addon_errors["blender_mcp"][0], ops_mod.CONNECT_INCOMPLETE)
            # Only a fresh successful Connect for Claude Code clears it!
            external_ui.results["claude_code"] = (True, external_ui.ADDED_SESSION, {"app": "Claude Code"})
            self.assertTrue(ops_mod.clear_recovered_errors())
            self.assertNotIn("blender_mcp", ops_mod.addon_errors)
        self._with_external_ui(env_both, check_both_recovery)

    def test_round15_general_modifiers_pending_row_narrowing_and_manual_removal_retirement(self):
        # 1. General non-role modifiers for both consumers and servers (Codex R15 P2 #1 & #2).
        for mod, name, desc in (
            ("addon", "Blender MCP Assets", "Downloads assets from a hosted MCP server"),
            ("addon2", "Blender MCP Helper", "Connects to a cloud-hosted MCP server for HDRIs"),
            ("addon3", "Blender MCP Importer", "Imports textures via your team's MCP server"),
            ("addon4", "Blender MCP Materials", "Uses an external MCP server to generate PBR maps"),
        ):
            self.assertIsNone(third_party_mcp.classify_addon(mod, name=name, description=desc), f"consumer {name!r} flagged")
        for mod, name, desc in (
            ("my_tool", "Scene Helper", "A lightweight MCP server for Blender"),
            ("my_tool2", "Scene Helper", "Fast, open-source Python MCP server to automate scenes"),
            ("my_tool3", "Scene Helper", "Provides a fast lightweight MCP server for Claude"),
        ):
            self.assertIsNotNone(third_party_mcp.classify_addon(mod, name=name, description=desc), f"server {mod!r} missed")

        # 2. Pending switch exposes Working chip (no conflicting buttons) & Disable supersedes a waiting switch (Codex R15 P2 #3),
        #    and ADDON_DISABLE_FAILED / ACTION_CANCELLED retire when the add-on is manually disabled (Codex R15 P3).
        env = _load_external_ui_with_fake_bpy(["angelo_agent", "blender_mcp"], allow_local_cli=False)
        def check_pending_and_retire(external_ui, ops_mod, ppe, host):
            third_party_mcp.refresh(force=True)
            fp = third_party_mcp.cached_fingerprint("blender_mcp")
            val_sw = f"blender_mcp/claude_code\n{fp}"
            gate = threading.Event()
            orig_refresh = ops_mod.refresh_auto_connect
            angelo_guard_twin.press("page.mcp_switch_addon", grant_guard.value_digest(val_sw))
            def run_sw():
                op = ops_mod.ANGELO_OT_external_addon_switch()
                op.module, op.app, op.fingerprint = "blender_mcp", "claude_code", fp
                self.assertEqual(op.execute(env.bpy.context), {'FINISHED'})
            with mock.patch.object(ops_mod, "refresh_auto_connect", side_effect=lambda: (gate.wait(CAP_S), orig_refresh())[1]), \
                    mock.patch.object(external_ui, "_redraw"):
                grant_guard.ticketed("page.", "mcp_switch_addon", val_sw, run_sw)
                self.assertIn("blender_mcp", ops_mod.pending_modules())
                # Settings row immediately displays Working… chip and hides conflicting buttons while queued!
                with mock.patch.object(external_setup, "installed", return_value=False), \
                        mock.patch.object(external_clients.AppRegistry, "snapshot", return_value={}), \
                        mock.patch.object(external_clients.AppRegistry, "load", return_value={}), \
                        mock.patch.object(host, "status_parts", lambda: ("Off", None), create=True), \
                        mock.patch.object(host, "holder", lambda: None, create=True), \
                        mock.patch.object(host, "_host", None, create=True):
                    sec = ppe.section(SimpleNamespace(state_directory=lambda: self.folder.name), env.prefs, Policy())
                self.assertEqual(sec["rows"][1]["chip"], ("Working…", "muted", True))
                self.assertEqual(sec["rows"][1]["buttons"], [])
                # Clicking Disable alone supersedes the waiting switch so access stays OFF!
                val_dis = f"blender_mcp\n{fp}"
                angelo_guard_twin.press("page.mcp_disable_addon", grant_guard.value_digest(val_dis))
                def run_dis():
                    op = ops_mod.ANGELO_OT_external_addon_disable()
                    op.module, op.fingerprint = "blender_mcp", fp
                    self.assertEqual(op.execute(env.bpy.context), {'FINISHED'})
                grant_guard.ticketed("page.", "mcp_disable_addon", val_dis, run_dis)
                gate.set()
                self.assertIsNone(_drain_timer(ops_mod.finish_pending_disable))
            self.assertEqual(env.disabled_calls, [("blender_mcp", True)])
            self.assertFalse(env.prefs.allow_local_cli, "Disable superseding waiting switch must keep access OFF")

            # Retire ADDON_DISABLE_FAILED and ACTION_CANCELLED once add-on is gone; retain ADDON_UNREGISTER_FAILED!
            ops_mod.addon_errors["m_dis"] = (ops_mod.ADDON_DISABLE_FAILED, {"addon": "M1"}, "active")
            ops_mod.addon_errors["m_can"] = (ops_mod.ACTION_CANCELLED, {"addon": "M2"}, "active")
            ops_mod.addon_errors["m_unreg"] = (ops_mod.ADDON_UNREGISTER_FAILED, {"addon": "M3"})
            with mock.patch.object(third_party_mcp, "cached_detected", return_value=()), \
                    mock.patch.object(external_setup, "installed", return_value=False), \
                    mock.patch.object(external_clients.AppRegistry, "snapshot", return_value={}), \
                    mock.patch.object(external_clients.AppRegistry, "load", return_value={}), \
                    mock.patch.object(host, "status_parts", lambda: ("Off", None), create=True), \
                    mock.patch.object(host, "holder", lambda: None, create=True), \
                    mock.patch.object(host, "_host", None, create=True):
                sec2 = ppe.section(SimpleNamespace(state_directory=lambda: self.folder.name), env.prefs, Policy())
                lines = [line for n in sec2["notices"] for line in n.get("lines", ())]
                self.assertFalse(any("M1" in ln or "M2" in ln for ln in lines), "manual removal must hide active-only errors")
                self.assertTrue(any("M3" in ln for ln in lines), "cleanup failure must stay visible until restart")
                self.assertTrue(ops_mod.clear_recovered_errors())
            self.assertNotIn("m_dis", ops_mod.addon_errors)
            self.assertNotIn("m_can", ops_mod.addon_errors)
            self.assertIn("m_unreg", ops_mod.addon_errors)
        self._with_external_ui(env, check_pending_and_retire)

    def test_round16_role_precision_reenable_invalidation_preflight_retire_and_dismiss_cap(self):
        # 1. Explicit server-hosting descriptions preserved & held-out consumer/client/negation descriptions excluded.
        for mod, name, desc in (
            ("addon", "Blender MCP", "Turns Blender into an MCP server"),
            ("addon2", "Blender MCP", "Allows Blender to act as an MCP server"),
            ("my_tool", "Scene Helper", "Turns Blender into an MCP server"),
            ("my_tool2", "Scene Helper", "Allows Blender to act as an MCP server"),
            ("my_tool3", "Scene Helper", "Use Blender as an MCP server"),
            ("my_tool4", "Scene Helper", "Exposes Blender as an MCP server for Claude"),
            ("my_tool5", "Scene Helper", "Enables Blender to serve as a local MCP server"),
            ("my_tool6", "Scene Helper", "Makes Blender into a Model Context Protocol server"),
            ("my_tool7", "Scene Helper", "Runs as a local MCP server inside Blender"),
            ("my_tool8", "Scene Helper", "Lightweight MCP server inside Blender"),
            ("my_tool9", "Scene Helper", "MCP server add-on for external AI assistants"),
        ):
            self.assertIsNotNone(third_party_mcp.classify_addon(mod, name=name, description=desc), f"host {desc!r} missed")
        for mod, name, desc in (
            ("asset_browse", "Asset Browser", "Browse an MCP server for free assets"),
            ("tex_search", "Texture Search", "Search an MCP server for textures"),
            ("addon", "Blender MCP Assets", "Browse an MCP server for free assets"),
            ("addon2", "Blender MCP", "MCP client for an MCP server"),
            ("my_tool", "Scene Helper", "A client for your MCP server"),
            ("my_tool2", "Scene Helper", "Client for a local MCP server"),
            ("my_tool3", "Scene Helper", "Syncs with a hosted MCP server"),
            ("my_tool4", "Scene Helper", "Not an MCP server"),
            ("addon3", "Blender MCP", "Not an MCP server"),
            ("my_tool5", "Scene Helper", "Inspects a local MCP server for Blender"),
            ("my_tool6", "Scene Helper", "Monitors an MCP server for health"),
            ("my_tool7", "Scene Helper", "Listens to a local MCP server for asset updates"),
            ("my_tool8", "Scene Helper", "Browse an MCP server for Blender assets"),
            ("my_tool9", "Scene Helper", "Not a local MCP server for Blender"),
        ):
            self.assertIsNone(third_party_mcp.classify_addon(mod, name=name, description=desc), f"consumer {desc!r} flagged")

        # 2. Queued switch invalidated across add-on disable/re-enable (both leaving active set AND same-tick reused module).
        env = _load_external_ui_with_fake_bpy(["angelo_agent", "blender_mcp"], allow_local_cli=False)
        env.addon_utils._enable_seq = {"blender_mcp": 1}

        def check_reenable_and_preflight_retire(external_ui, ops_mod, ppe, host):
            third_party_mcp.refresh(force=True)
            fp1 = third_party_mcp.cached_fingerprint("blender_mcp")
            val_sw = f"blender_mcp/claude_code\n{fp1}"
            gate = threading.Event()
            orig_refresh = ops_mod.refresh_auto_connect
            with mock.patch.object(ops_mod, "refresh_auto_connect", side_effect=lambda: (gate.wait(timeout=CAP_S), orig_refresh())[1]), \
                    mock.patch.object(external_ui, "_redraw"):
                angelo_guard_twin.press("page.mcp_switch_addon", grant_guard.value_digest(val_sw))
                def run_sw():
                    op = ops_mod.ANGELO_OT_external_addon_switch()
                    op.module, op.app, op.fingerprint = "blender_mcp", "claude_code", fp1
                    self.assertEqual(op.execute(env.bpy.context), {'FINISHED'})
                grant_guard.ticketed("page.", "mcp_switch_addon", val_sw, run_sw)
                self.assertEqual(len(ops_mod._pending_disable), 1)
                # Case A: user disables add-on while switch waits -> sync_pending_access drops queued switch immediately.
                env.loaded_modules["blender_mcp"].__addon_enabled__ = False
                self.assertTrue(ops_mod.sync_pending_access())
                self.assertEqual(ops_mod._pending_disable, [])
                # User re-enables the same module object -> queued switch is already gone, so add-on stays active!
                env.loaded_modules["blender_mcp"].__addon_enabled__ = True
                env.addon_utils._enable_seq["blender_mcp"] = 2
                gate.set()
                self.assertIsNone(_drain_timer(ops_mod.finish_pending_disable))
            self.assertEqual(env.disabled_calls, [])
            self.assertFalse(env.prefs.allow_local_cli)

            # Case B: same-tick disable + re-enable reusing exact same module object/mtime -> _enable_seq invalidates fp!
            third_party_mcp.refresh(force=True)
            fp2 = third_party_mcp.cached_fingerprint("blender_mcp")
            self.assertNotEqual(fp2, fp1, "_enable_seq increment must change module_fingerprint on reused module")
            val_sw2 = f"blender_mcp/claude_code\n{fp2}"
            with mock.patch.object(ops_mod._preflight, "can_auto_connect", return_value=True), \
                    mock.patch.object(external_ui, "_redraw"):
                angelo_guard_twin.press("page.mcp_switch_addon", grant_guard.value_digest(val_sw2))
                def run_sw2():
                    op = ops_mod.ANGELO_OT_external_addon_switch()
                    op.module, op.app, op.fingerprint = "blender_mcp", "claude_code", fp2
                    self.assertEqual(op.execute(env.bpy.context), {'FINISHED'})
                grant_guard.ticketed("page.", "mcp_switch_addon", val_sw2, run_sw2)
                # Simulate instant disable + re-enable reusing identical module object & __time__ before timer runs:
                env.addon_utils._enable_seq["blender_mcp"] = 3
                self.assertIsNone(_drain_timer(ops_mod.finish_pending_disable))
            self.assertEqual(env.disabled_calls, [], "same-tick re-enabled module must not be disabled by stale switch")
            self.assertFalse(env.prefs.allow_local_cli)
            self.assertIn("blender_mcp", ops_mod.addon_errors)
            self.assertEqual(ops_mod.addon_errors["blender_mcp"][0], ops_mod.ACTION_CANCELLED)
            ops_mod.addon_errors.clear()

            # 3. Failed preflight APP_NOT_READY retires when the user manually disables the add-on (Codex P3 #1).
            third_party_mcp.refresh(force=True)
            fp3 = third_party_mcp.cached_fingerprint("blender_mcp")
            val_sw3 = f"blender_mcp/claude_code\n{fp3}"
            with mock.patch.object(ops_mod._preflight, "can_auto_connect", return_value=False), \
                    mock.patch.object(external_ui, "_redraw"):
                angelo_guard_twin.press("page.mcp_switch_addon", grant_guard.value_digest(val_sw3))
                def run_sw3():
                    op = ops_mod.ANGELO_OT_external_addon_switch()
                    op.module, op.app, op.fingerprint = "blender_mcp", "claude_code", fp3
                    self.assertEqual(op.execute(env.bpy.context), {'FINISHED'})
                grant_guard.ticketed("page.", "mcp_switch_addon", val_sw3, run_sw3)
                self.assertIsNone(_drain_timer(ops_mod.finish_pending_disable))
            self.assertIn("blender_mcp", ops_mod.addon_errors)
            self.assertEqual(ops_mod.addon_errors["blender_mcp"][0], ops_mod.APP_NOT_READY)
            # While add-on is still active, clear_recovered_errors keeps APP_NOT_READY.
            self.assertFalse(ops_mod.clear_recovered_errors())
            self.assertIn("blender_mcp", ops_mod.addon_errors)
            # Once user disables the add-on manually, section() hides it AND clear_recovered_errors() drops it!
            with mock.patch.object(third_party_mcp, "cached_detected", return_value=()), \
                    mock.patch.object(external_setup, "installed", return_value=False), \
                    mock.patch.object(external_clients.AppRegistry, "snapshot", return_value={}), \
                    mock.patch.object(external_clients.AppRegistry, "load", return_value={}), \
                    mock.patch.object(host, "status_parts", lambda: ("Off", None), create=True), \
                    mock.patch.object(host, "holder", lambda: None, create=True), \
                    mock.patch.object(host, "_host", None, create=True):
                sec = ppe.section(SimpleNamespace(state_directory=lambda: self.folder.name), env.prefs, Policy())
                lines = [line for n in sec["notices"] for line in n.get("lines", ())]
                self.assertFalse(any("configured automatically" in ln for ln in lines),
                                 "manually disabled add-on must not leave orphan APP_NOT_READY notice")
                self.assertTrue(ops_mod.clear_recovered_errors())
            self.assertNotIn("blender_mcp", ops_mod.addon_errors)

        self._with_external_ui(env, check_reenable_and_preflight_retire)

        # 4. Dismissal cache at MAX_DISMISSED=256 prioritizes newly dismissed IDs on disk and in-memory (Codex P3 #2).
        third_party_mcp.reset_cache()
        state = self.folder.name
        old_ids = [f"a_{i:03d}" for i in range(third_party_mcp.MAX_DISMISSED)]
        third_party_mcp.save_dismissed(state, old_ids)
        res1 = third_party_mcp.dismiss(state, ["zzz_new_mcp"])
        self.assertIn("zzz_new_mcp", res1)
        self.assertIn("zzz_new_mcp", third_party_mcp.cached_dismissed(state))
        self.assertIn("zzz_new_mcp", third_party_mcp.load_dismissed(state))
        res2 = third_party_mcp.dismiss(state, ["zzz_second_mcp"])
        self.assertIn("zzz_new_mcp", res2)
        self.assertIn("zzz_second_mcp", res2)
        reloaded = third_party_mcp.load_dismissed(state)
        self.assertLessEqual(len(reloaded), third_party_mcp.MAX_DISMISSED)
        self.assertIn("zzz_new_mcp", reloaded, "recent dismissal must not be evicted by alphabetical sorting")
        self.assertIn("zzz_second_mcp", reloaded)
        # Verify real scripts/modules/addon_utils.py maintains _enable_seq.
        addon_utils_src = (ROOT / "scripts/modules/addon_utils.py").read_text(encoding="utf-8")
        self.assertIn("_enable_seq[module_name] = _enable_seq.get(module_name, 0) + 1", addon_utils_src)

    def test_round17_negation_destination_windows_launcher_and_stale_preflight(self):
        # 1. Negated server claims excluded; contrast clauses & Blender-destination host descriptions preserved (Codex R17 P2 #1 & #2).
        for mod, name, desc in (
            ("addon", "Scene Tools", "MCP client only; does not run an MCP server"),
            ("addon", "Scene Tools", "Does not host an MCP server"),
            ("addon", "Scene Tools", "MCP client only. Never starts an MCP server."),
            ("addon", "Scene Tools", "Doesn't expose Blender over MCP"),
            ("addon", "Scene Tools", "Cannot act as an MCP server"),
            ("addon", "Scene Tools", "Without running an MCP server, fetches materials"),
            ("addon", "Scene Tools", "Not a Blender MCP server"),
            ("addon", "Scene Tools", "Not an MCP bridge"),
            ("addon", "Scene Tools", "MCP helper without a socket"),
            ("addon", "Blender MCP", "Does not run an MCP server"),
            ("addon", "Scene Helper", "Connect to an MCP server from Blender"),
            ("addon", "Scene Helper", "Connects Blender to an MCP server to download textures"),
        ):
            self.assertIsNone(third_party_mcp.classify_addon(mod, name=name, description=desc), f"neg/consumer {desc!r} flagged")
        for mod, name, desc in (
            ("addon", "Blender MCP", "Connect to Blender via MCP from Claude"),
            ("my_tool", "Scene Helper", "Connect to Blender via MCP from Claude"),
            ("my_tool", "Scene Helper", "Connect to your Blender scene over MCP"),
            ("my_tool", "Scene Helper", "Connect to Blender using an MCP client"),
            ("my_tool", "Scene Helper", "Use a local MCP server to control Blender"),
            ("my_tool", "Scene Helper", "MCP server for controlling Blender"),
            ("my_tool", "Scene Helper", "No external MCP server required; runs a built-in MCP server"),
            ("my_tool", "Scene Helper", "Not an MCP client, but hosts an MCP server for Blender"),
            ("my_tool", "Scene Helper", "Runs an MCP server, not an MCP client"),
            ("my_tool", "Scene Helper", "No-config MCP server for Blender"),
        ):
            self.assertIsNotNone(third_party_mcp.classify_addon(mod, name=name, description=desc), f"host {desc!r} missed")

        # 2. Windows Claude launcher readiness check validates npm .cmd shims without vouching or writing (Codex R17 P2 #3).
        from angelo_agent import cli_windows, owned_paths, third_party_mcp_preflight as preflight
        win_dir = Path(self.folder.name) / "win_npm"
        pkg_dir = win_dir / "node_modules" / "@anthropic-ai" / "claude-code"
        pkg_dir.mkdir(parents=True)
        (pkg_dir / "package.json").write_text('{"name": "@anthropic-ai/claude-code"}\n', encoding="utf-8")
        cli_js = pkg_dir / "cli.js"
        cli_js.write_text("console.log('claude');\n", encoding="utf-8")
        claude_cmd = win_dir / "claude.cmd"
        claude_cmd.write_text('@ECHO off\r\n"%~dp0\\node_modules\\@anthropic-ai\\claude-code\\cli.js" %*\r\n', encoding="utf-8")
        claude_extless = win_dir / "claude"
        claude_extless.write_text("#!/bin/sh\n", encoding="utf-8")
        claude_exe = win_dir / "claude.exe"
        claude_exe.write_text("MZ", encoding="utf-8")
        with mock.patch.object(cli_windows, "vouch_found", side_effect=AssertionError("preflight must never vouch")), \
                mock.patch.object(owned_paths, "vouch_program", side_effect=AssertionError("preflight must never vouch")), \
                mock.patch.object(owned_paths, "require_runnable", side_effect=AssertionError("preflight must never require_runnable")), \
                mock.patch.object(cli_windows, "known_directories", return_value=[]), \
                mock.patch.object(cli_windows, "registry_path", return_value=[]):
            # Missing Node.js -> npm claude.cmd shim is NOT ready!
            with mock.patch.object(external_setup, "find_cli", return_value=str(claude_cmd)):
                self.assertFalse(preflight._claude_ready(environ={"PATH": str(win_dir)}, platform="win32"))
            # Node.js beside shim -> npm claude.cmd shim IS ready!
            node_exe = win_dir / "node.exe"
            node_exe.write_text("MZ", encoding="utf-8")
            with mock.patch.object(external_setup, "find_cli", return_value=str(claude_cmd)):
                self.assertTrue(preflight._claude_ready(environ={"PATH": str(win_dir)}, platform="win32"))
            # Cached Node < 20.6 refusal -> NOT ready!
            st = os.stat(node_exe)
            old_key = (os.path.normcase(str(node_exe)), st.st_size, st.st_mtime_ns)
            with mock.patch.dict(cli_windows._NODE_HOOKS, {old_key: False}), \
                    mock.patch.object(external_setup, "find_cli", return_value=str(claude_cmd)):
                self.assertFalse(preflight._claude_ready(environ={"PATH": str(win_dir)}, platform="win32"))
            # Broken shim (deleted cli.js) -> NOT ready for either claude.cmd or extensionless claude!
            cli_js.unlink()
            for found_path in (claude_cmd, claude_extless):
                with mock.patch.object(external_setup, "find_cli", return_value=str(found_path)):
                    self.assertFalse(preflight._claude_ready(environ={"PATH": str(win_dir)}, platform="win32"))
            # Native claude.exe -> ready without Node.js!
            with mock.patch.object(external_setup, "find_cli", return_value=str(claude_exe)):
                self.assertTrue(preflight._claude_ready(environ={"PATH": str(win_dir)}, platform="win32"))

        # 3. Expired preflight result after a prolonged hold triggers fresh worker revalidation (Codex R17 P2 #4).
        env = _load_external_ui_with_fake_bpy(["angelo_agent", "blender_mcp"], allow_local_cli=False)

        def check_stale_revalidation(external_ui, ops_mod, _ppe, _host):
            pf = ops_mod._preflight
            third_party_mcp.refresh(force=True)
            fp = third_party_mcp.cached_fingerprint("blender_mcp")
            val_sw = f"blender_mcp/claude_code\n{fp}"
            outcomes = iter([True, False])   # First preflight succeeds; during hold, CLI becomes unavailable!
            calls = []
            def dynamic_ready(app, **_kw):
                if app != "claude_code": return False
                val = next(outcomes)
                calls.append(val)
                return val
            with mock.patch.object(pf, "can_auto_connect", side_effect=dynamic_ready), \
                    mock.patch.object(external_ui, "_redraw"):
                angelo_guard_twin.press("page.mcp_switch_addon", grant_guard.value_digest(val_sw))
                def run_sw():
                    op = ops_mod.ANGELO_OT_external_addon_switch()
                    op.module, op.app, op.fingerprint = "blender_mcp", "claude_code", fp
                    self.assertEqual(op.execute(env.bpy.context), {'FINISHED'})
                grant_guard.ticketed("page.", "mcp_switch_addon", val_sw, run_sw)
                # Wait for initial worker pass to complete (caching True), then simulate >5s edit-tool hold!
                deadline = time.monotonic() + CAP_S
                while len(calls) < 1 and time.monotonic() < deadline:
                    time.sleep(0.01)
                with pf._auto_connect_lock:
                    while pf._auto_connect_state["running"]:
                        pf._auto_connect_lock.release()
                        time.sleep(0.01)
                        pf._auto_connect_lock.acquire()
                    pf._auto_connect_state["refreshed_at"] = time.monotonic() - (pf._REFRESH_INTERVAL + 5.0)
                # First timer wake after prolonged hold must NOT disable on stale True; must re-queue worker & yield 0.05!
                self.assertEqual(ops_mod.finish_pending_disable(), 0.05)
                self.assertEqual(env.disabled_calls, [], "stale preflight must trigger revalidation before disabling")
                self.assertIsNone(_drain_timer(ops_mod.finish_pending_disable))
            self.assertEqual(calls, [True, False], "revalidation must run a second fresh worker check")
            self.assertEqual(env.disabled_calls, [], "failed revalidation must NOT disable working add-on")
            self.assertFalse(env.prefs.allow_local_cli)
            self.assertIn("blender_mcp", ops_mod.addon_errors)
            self.assertEqual(ops_mod.addon_errors["blender_mcp"][0], ops_mod.APP_NOT_READY)

        self._with_external_ui(env, check_stale_revalidation)

    def test_round18_client_blender_server_scoped_negation_posix_refusals_and_win_batch_state_dir(self):
        # 1. Clients of Blender MCP servers excluded; predicate-scoped negation handles can't/won't and preserves unrelated negative claims.
        for mod, name, desc in (
            ("asset_browser", "Asset Browser", "A client for a Blender MCP server"),
            ("asset_browser2", "Asset Browser", "A client for Blender's MCP server"),
            ("asset_browser3", "Asset Browser", "Connects to a Blender MCP server"),
            ("asset_browser4", "Asset Browser", "Browse a Blender MCP server for assets"),
            ("asset_browser5", "Asset Browser", "Downloads presets from a Blender MCP server"),
            ("asset_browser6", "Asset Browser", "Syncs with a Blender MCP server"),
            ("neg1", "Scene Tools", "Can't run an MCP server"),
            ("neg2", "Scene Tools", "Won't start an MCP server"),
            ("neg3", "Scene Tools", "Does not allow Blender to act as an MCP server"),
            ("neg4", "Blender MCP", "Can't run an MCP server"),
            ("neg5", "Blender MCP", "MCP client only, not a Blender MCP server"),
        ):
            self.assertIsNone(third_party_mcp.classify_addon(mod, name=name, description=desc), f"client/neg {desc!r} flagged")
        for mod, name, desc in (
            ("blender_mcp", "Blender MCP", "No setup required, runs a local MCP server"),
            ("blender_mcp2", "Blender MCP", "No dependencies, hosts an MCP server for Blender"),
            ("my_tool", "Scene Helper", "No cloud account needed, turns Blender into an MCP server"),
            ("my_tool2", "Scene Helper", "Does not require Node.js, starts an embedded MCP server"),
            ("my_tool3", "Scene Helper", "Runs without telemetry and hosts an MCP server for Blender"),
            ("my_tool4", "Scene Helper", "Never needs an API key, exposes Blender as an MCP server"),
            ("my_tool5", "Scene Helper", "Connect to Blender via MCP from Claude"),
            ("my_tool6", "Scene Helper", "Connect to your Blender scene over MCP"),
        ):
            self.assertIsNotNone(third_party_mcp.classify_addon(mod, name=name, description=desc), f"host {desc!r} missed")

        # 2. POSIX known launch refusals (script_made / program_changed) caught without vouching (Codex R18 P2 #4).
        from angelo_agent import cli_windows, owned_paths, third_party_mcp_preflight as preflight
        with mock.patch.object(external_setup, "find_cli", return_value="/usr/local/bin/claude"), \
                mock.patch.object(cli_windows, "vouch_found", side_effect=AssertionError("preflight must never vouch")), \
                mock.patch.object(owned_paths, "vouch_program", side_effect=AssertionError("preflight must never vouch")), \
                mock.patch.object(owned_paths, "require_runnable", side_effect=AssertionError("preflight must never require_runnable")):
            with mock.patch.object(owned_paths, "script_made", return_value=True), \
                    mock.patch.object(owned_paths, "program_changed", return_value=False):
                self.assertFalse(preflight._claude_ready(environ={}, platform="darwin"))
            with mock.patch.object(owned_paths, "script_made", return_value=False), \
                    mock.patch.object(owned_paths, "program_changed", return_value=True):
                self.assertFalse(preflight._claude_ready(environ={}, platform="linux"))
            with mock.patch.object(owned_paths, "script_made", return_value=False), \
                    mock.patch.object(owned_paths, "program_changed", return_value=False):
                self.assertTrue(preflight._claude_ready(environ={}, platform="darwin"))

        # 3. Non-UTF-8 Windows .cmd file never crashes _claude_ready (Gemini R18 P2 #2) AND non-shim batch validates
        #    the real captured state directory rather than Path.home() (Codex R18 P2 #3).
        win_dir = Path(self.folder.name) / "win_batch"
        win_dir.mkdir()
        cp1252_cmd = win_dir / "claude.cmd"
        cp1252_cmd.write_bytes(b"@echo off\r\nREM caf\xe9\r\n")
        plain_state = Path(self.folder.name) / "plain_state"
        space_state = Path(self.folder.name) / "state with spaces"
        plain_py = "/opt/angelo/python"
        plain_launcher = Path("/opt/angelo/launcher.py")
        with mock.patch.object(external_setup, "find_cli", return_value=str(cp1252_cmd)), \
                mock.patch.object(external_setup, "launcher_path", return_value=plain_launcher), \
                mock.patch.object(sys, "executable", plain_py), \
                mock.patch.object(owned_paths, "script_made", return_value=False), \
                mock.patch.object(owned_paths, "program_changed", return_value=False):
            # Space in actual state_directory (or ANGELO_STATE_DIR) MUST fail preflight even if Path.home() is plain!
            self.assertFalse(preflight._claude_ready(environ={"ANGELO_STATE_DIR": str(space_state)}, platform="win32"))
            self.assertFalse(preflight._claude_ready(environ={}, platform="win32", state_directory=space_state))
            # Plain state_directory passes without raising UnicodeDecodeError on CP1252 bytes!
            self.assertTrue(preflight._claude_ready(environ={}, platform="win32", state_directory=plain_state))
            # Missing state_directory fails closed for non-shim batch files!
            preflight.set_state_directory(None)
            self.assertFalse(preflight._claude_ready(environ={}, platform="win32"))
            # Captured main-thread state_directory is honored by worker preflight!
            preflight.set_state_directory(space_state)
            self.assertFalse(preflight._claude_ready(environ={}, platform="win32"))
            preflight.set_state_directory(plain_state)
            self.assertTrue(preflight._claude_ready(environ={}, platform="win32"))
            preflight.set_state_directory(None)

    def test_round19_registry_preflight_alias_dedupe_outbound_client_and_connecting_client_role(self):
        # 1. Outbound clients controlling remote Blender excluded; servers naming connecting client (singular & plural) preserved.
        for mod, name, desc in (
            ("addon", "Remote Tools", "MCP client to control a remote Blender instance"),
            ("addon2", "Remote Tools", "MCP clients to control remote Blender instances"),
            ("addon3", "Remote Tools", "Control a remote Blender instance via MCP"),
            ("addon4", "Remote Tools", "MCP client to control another Blender instance"),
            ("addon5", "Blender MCP", "Pure MCP client for browsing catalogs"),
            ("addon6", "Blender MCP", "A lightweight MCP client"),
        ):
            self.assertIsNone(third_party_mcp.classify_addon(mod, name=name, description=desc), f"outbound/client {desc!r} flagged")
        for mod, name, desc in (
            ("blender_mcp", "Blender MCP", "Connect your MCP client to Blender"),
            ("blender_mcp", "Blender MCP", "Connect your MCP clients to Blender"),
            ("my_tool", "Scene Helper", "Connect your MCP client to Blender"),
            ("my_tool2", "Scene Helper", "Connect any MCP client to Blender"),
            ("blender_mcp", "Blender MCP", "Works with any MCP client"),
            ("blender_mcp", "Blender MCP", "Works with any MCP clients"),
            ("my_tool3", "Scene Helper", "Allows your MCP client to control Blender"),
            ("my_tool4", "Scene Helper", "Lets any MCP client edit Blender scenes"),
        ):
            self.assertIsNotNone(third_party_mcp.classify_addon(mod, name=name, description=desc), f"host {desc!r} missed")

        # 2. Deduplicate aliased sys.modules entries for one loaded module object, preferring prefs name / __name__ (Codex R19 P2 #2).
        third_party_mcp.reset_cache()
        shared_mod = types.ModuleType("blender_mcp")
        shared_mod.__addon_enabled__ = True
        shared_mod.bl_info = {"name": "Blender MCP", "description": "Connect Blender to Claude via MCP"}
        fake_bpy = SimpleNamespace(
            context=SimpleNamespace(preferences=SimpleNamespace(addons=[SimpleNamespace(module="blender_mcp")], is_dirty=False))
        )
        fake_au = types.ModuleType("addon_utils")
        fake_au.addons_fake_modules = {}
        # Insert alias BEFORE real name so naive dict.fromkeys(sys.modules) would have picked the alias!
        with mock.patch.dict(sys.modules, {"bpy": fake_bpy, "addon_utils": fake_au, "compat_name": shared_mod, "blender_mcp": shared_mod}):
            detected = third_party_mcp.refresh(force=True)
            self.assertEqual([d.module for d in detected], ["blender_mcp"], "alias must dedupe to registered prefs name")
        # Also for session-only add-on (empty prefs.addons), dedupe to canonical __name__!
        third_party_mcp.reset_cache()
        fake_bpy_empty = SimpleNamespace(context=SimpleNamespace(preferences=SimpleNamespace(addons=[], is_dirty=False)))
        with mock.patch.dict(sys.modules, {"bpy": fake_bpy_empty, "addon_utils": fake_au, "compat_name": shared_mod, "blender_mcp": shared_mod}):
            detected2 = third_party_mcp.refresh(force=True)
            self.assertEqual([d.module for d in detected2], ["blender_mcp"], "session-only alias must dedupe to canonical __name__")

        # 3. Worker preflight validates Angelo's own registry & key paths before disabling a working add-on (Codex R19 P2 #1).
        from angelo_agent import owned_paths, third_party_mcp_preflight as preflight
        bad_state = Path(self.folder.name) / "bad_registry_state"
        (bad_state / "mcp").mkdir(parents=True)
        (bad_state / "mcp" / "keys").write_text("file blocking keys dir", encoding="utf-8")
        with mock.patch.object(external_setup, "find_cli", return_value="/usr/local/bin/claude"), \
                mock.patch.object(owned_paths, "script_made", return_value=False), \
                mock.patch.object(owned_paths, "program_changed", return_value=False):
            self.assertFalse(preflight.can_auto_connect("claude_code", state_directory=bad_state),
                             "<state>/mcp/keys as regular file must fail preflight before disabling add-on")
        # clients.json as a directory also fails preflight!
        bad_state2 = Path(self.folder.name) / "bad_clients_dir"
        (bad_state2 / "mcp" / "clients.json").mkdir(parents=True)
        with mock.patch.object(external_setup, "find_cli", return_value="/usr/local/bin/claude"), \
                mock.patch.object(owned_paths, "script_made", return_value=False), \
                mock.patch.object(owned_paths, "program_changed", return_value=False):
            self.assertFalse(preflight.can_auto_connect("claude_code", state_directory=bad_state2))
        # End-to-end switch refusal: bad <state>/mcp/keys file refuses before disabling blender_mcp!
        env = _load_external_ui_with_fake_bpy(["angelo_agent", "blender_mcp"], allow_local_cli=False)
        def check_bad_registry_refuses_switch(external_ui, ops_mod, _ppe, _host):
            third_party_mcp.refresh(force=True)
            fp = third_party_mcp.cached_fingerprint("blender_mcp")
            val_sw = f"blender_mcp/claude_code\n{fp}"
            with mock.patch.dict(os.environ, {"ANGELO_STATE_DIR": str(bad_state)}), \
                    mock.patch.object(external_ui, "_redraw"):
                angelo_guard_twin.press("page.mcp_switch_addon", grant_guard.value_digest(val_sw))
                def run_sw():
                    op = ops_mod.ANGELO_OT_external_addon_switch()
                    op.module, op.app, op.fingerprint = "blender_mcp", "claude_code", fp
                    self.assertEqual(op.execute(env.bpy.context), {'FINISHED'})
                grant_guard.ticketed("page.", "mcp_switch_addon", val_sw, run_sw)
                self.assertIsNone(_drain_timer(ops_mod.finish_pending_disable))
            self.assertEqual(env.disabled_calls, [], "broken registry path must not disable working add-on")
            self.assertFalse(env.prefs.allow_local_cli)
            self.assertEqual(env.saved_prefs, [])
            self.assertIn("blender_mcp", ops_mod.addon_errors)
            self.assertEqual(ops_mod.addon_errors["blender_mcp"][0], ops_mod.APP_NOT_READY)
        self._with_external_ui(env, check_bad_registry_refuses_switch)

    def test_round20_audience_clients_clause_trim_codex_backup_and_identity_dismissal(self):
        # 1. Affirmative server evidence beats audience-client names; trimmed subsequent sentences match; client-only / client-for excluded.
        for mod, name, desc in (
            ("addon", "Blender MCP for AI Clients", "Runs an MCP server inside Blender"),
            ("addon", "Blender MCP for AI Clients", "Turns Blender into an MCP server"),
            ("addon", "Blender MCP for AI Clients", ""),
            ("addon", "Scene Tools", "Modeling utilities. MCP server for Blender"),
            ("addon", "Scene Tools", "Modeling utilities. A lightweight MCP server for Blender"),
        ):
            self.assertIsNotNone(third_party_mcp.classify_addon(mod, name=name, description=desc), f"host {(name, desc)!r} missed")
        for mod, name, desc in (
            ("addon", "Blender MCP", "Client only. No server."),
            ("addon", "Blender MCP", "An asset browser. Client only, does not accept incoming connections."),
            ("addon", "Blender MCP", "Client-only asset browser. No server or socket."),
            ("addon", "MCP Asset Bridge", "Client for browsing textures over MCP"),
            ("addon", "Remote Tools", "Controlling a remote Blender instance via MCP"),
            ("addon", "Remote Tools", "Connects to another Blender instance over MCP"),
        ):
            self.assertIsNone(third_party_mcp.classify_addon(mod, name=name, description=desc), f"client {(name, desc)!r} flagged")

        # 2. Codex preflight checks sibling <name>.angelo-backup directory conflict before disabling add-on (Codex R20 P2 #2).
        from angelo_agent import third_party_mcp_preflight as preflight
        codex_home = Path(self.folder.name) / "codex_backup_block"
        codex_dir = codex_home / ".codex"
        codex_dir.mkdir(parents=True)
        cfg = codex_dir / "config.toml"
        cfg.write_text('model = "gpt-5"\n', encoding="utf-8")
        (codex_dir / "config.toml.angelo-backup").mkdir()   # Directory at backup destination breaks os.replace()!
        self.assertFalse(preflight._writable_target(cfg), "directory at config.toml.angelo-backup must fail preflight")
        (codex_dir / "config.toml.angelo-backup").rmdir()
        self.assertTrue(preflight._writable_target(cfg))
        # Symlinked state_dir root (like macOS /tmp -> /private/tmp) is allowed when <state>/mcp itself is not a symlink.
        if os.name == "posix":
            real_state = Path(self.folder.name) / "real_state_dir"
            real_state.mkdir()
            sym_state = Path(self.folder.name) / "sym_state_dir"
            os.symlink(real_state, sym_state)
            self.assertTrue(preflight._registry_ready("claude_code", state_directory=sym_state))

        # 3. Replacement MCP add-on under generic filename "addon" warns again AND replaces active card text (Codex R20 P2 #3).
        third_party_mcp.reset_cache()
        third_party_mcp_notice.reset()
        a1 = third_party_mcp.classify_addon("addon", name="Blender MCP", description="Connect Blender to Claude via MCP",
                                            url="https://github.com/ahujasid/blender-mcp")
        a1_updated = third_party_mcp.classify_addon("addon", name="Blender MCP", description="Updated description v2",
                                                    url="https://github.com/ahujasid/blender-mcp")
        a2 = third_party_mcp.classify_addon("addon", name="Poly MCP Bridge", description="Runs a local MCP server in Blender",
                                            url="https://github.com/other/poly-mcp")
        self.assertEqual(third_party_mcp.dismiss_key(a1), third_party_mcp.dismiss_key(a1_updated),
                         "ordinary update of same add-on must keep the same dismissal identity")
        self.assertNotEqual(third_party_mcp.dismiss_key(a1), third_party_mcp.dismiss_key(a2),
                            "replacement add-on under generic module 'addon' must get a distinct identity")
        state = self.folder.name
        third_party_mcp.dismiss(state, [third_party_mcp.dismiss_key(a1)])
        third_party_mcp._cache.update(active=("addon",), detected=(a1_updated,))
        self.assertEqual(third_party_mcp.unseen_detected(state), (), "updated same add-on stays dismissed")
        third_party_mcp._cache.update(active=("addon",), detected=(a2,))
        self.assertEqual(third_party_mcp.unseen_detected(state), (a2,), "replacement add-on under 'addon' must warn")
        # Live replacement while card is already shown updates card text & dismissal key!
        third_party_mcp.reset_cache()
        third_party_mcp_notice.reset()
        state2 = str(Path(self.folder.name) / "live_replace_state")
        requests = []
        fake_host = SimpleNamespace(request=requests.append, queued=lambda _k: bool(requests),
                                    is_active=lambda _k: False, pump=lambda _r: None,
                                    withdraw=lambda _k: None, close=lambda _r: None, check_area=lambda: None)
        fake_notices = SimpleNamespace(automation_off=lambda: False, ready=lambda: True, _whats_new_done=True)
        fake_ext_host = SimpleNamespace(kill_switch_reason=lambda: None)
        fake_bpy = SimpleNamespace(app=SimpleNamespace(background=False), context=SimpleNamespace(window_manager=None))
        import angelo_agent
        with mock.patch.dict(sys.modules, {"bpy": fake_bpy, "angelo_agent.card_host": fake_host,
                                           "angelo_agent.app_notices": fake_notices,
                                           "angelo_agent.external_host": fake_ext_host}), \
                mock.patch.multiple(angelo_agent, create=True, card_host=fake_host, app_notices=fake_notices,
                                    external_host=fake_ext_host):
            with mock.patch.object(third_party_mcp, "refresh", return_value=(a1,)), \
                    mock.patch.object(third_party_mcp, "cached_detected", return_value=(a1,)):
                third_party_mcp._cache["detected"] = (a1,)
                third_party_mcp_notice.pump(Policy(), state_directory=state2)
            self.assertEqual(len(requests), 1)
            self.assertIn("Blender MCP", requests[0].title)
            with mock.patch.object(third_party_mcp, "refresh", return_value=(a2,)), \
                    mock.patch.object(third_party_mcp, "cached_detected", return_value=(a2,)):
                third_party_mcp._cache["detected"] = (a2,)
                third_party_mcp_notice.pump(Policy(), state_directory=state2)
            self.assertEqual(len(requests), 2, "replacement under same module must replace queued card")
            self.assertIn("Poly MCP Bridge", requests[1].title)

    def test_round21_unvouched_codex_control_direction_stale_switch_linked_mcp_and_preflight_recovery(self):
        # 1. Control direction: inbound command acceptance & client-can-control detected; outbound other-machine/instance clients excluded.
        for mod, name, desc in (
            ("blender_mcp_server", "Blender MCP Server", "MCP clients can control Blender"),
            ("scene_tools", "Scene Tools", "An MCP server that accepts commands from external clients"),
            ("scene_tools2", "Scene Tools", "MCP server handling requests from AI agents"),
            ("materials", "Materials", "A local MCP server for Blender"),
        ):
            self.assertIsNotNone(third_party_mcp.classify_addon(mod, name=name, description=desc), f"server {desc!r} missed")
        for mod, name, desc in (
            ("blender_mcp_client", "Blender MCP Client", "MCP client for controlling Blender via MCP on another machine"),
            ("blender_mcp_client", "Blender MCP Client", "Connect to Blender via MCP to control another instance"),
            ("remote_ctrl", "Remote Ctrl", "Connects to Blender over MCP on a remote host"),
        ):
            self.assertIsNone(third_party_mcp.classify_addon(mod, name=name, description=desc), f"outbound {desc!r} flagged")

        # 2. Gemini P1: unvouched ~/.codex/config.toml stays writable even when owned_paths.may_write() is False
        #    (external_setup.connect() vouches it), while agent-created symlink is still refused!
        from angelo_agent import owned_paths, third_party_mcp_preflight as preflight
        codex_dir = Path(self.folder.name) / "codex_unvouched"
        codex_dir.mkdir()
        cfg = codex_dir / "config.toml"
        cfg.write_text('model = "gpt-5"\n', encoding="utf-8")
        with mock.patch.object(owned_paths, "may_write", return_value=False), \
                mock.patch.object(owned_paths, "script_made", return_value=False):
            self.assertTrue(preflight._writable_target(cfg),
                            "unvouched external Codex config must NOT fail preflight on may_write=False")
        if os.name == "posix":
            sym_cfg = codex_dir / "link_config.toml"
            os.symlink(cfg, sym_cfg)
            with mock.patch.object(owned_paths, "script_made", return_value=True):
                self.assertFalse(preflight._writable_target(sym_cfg), "agent-created symlink must fail preflight")

        # 3. Codex P2 #3: symlinked <state>/mcp refuses persistence BEFORE chmod/mkdir (falls back to in-memory).
        if os.name == "posix":
            target_dir = Path(self.folder.name) / "unrelated_dir"
            target_dir.mkdir()
            os.chmod(target_dir, 0o755)
            linked_state = Path(self.folder.name) / "linked_state"
            linked_state.mkdir()
            os.symlink(target_dir, linked_state / "mcp")
            third_party_mcp.reset_cache()
            with self.assertRaises(OSError):
                third_party_mcp.save_dismissed(linked_state, ["blender_mcp:1234"])
            res = third_party_mcp.dismiss(linked_state, ["blender_mcp:1234"])
            self.assertIn("blender_mcp:1234", res)
            self.assertEqual(os.stat(target_dir).st_mode & 0o777, 0o755,
                             "symlinked <state>/mcp must NEVER chmod unrelated target directory")
            self.assertFalse((target_dir / third_party_mcp.DISMISSED_FILENAME).exists())

        # 4. Codex P2 #2 & P3: vanished add-on rejects stale switch click without touching access/keys;
        #    APP_NOT_READY retires automatically when a subsequent preflight confirms readiness!
        env = _load_external_ui_with_fake_bpy(["angelo_agent", "blender_mcp"], allow_local_cli=False)
        def check_stale_click_and_preflight_recovery(external_ui, ops_mod, ppe, host):
            third_party_mcp.refresh(force=True)
            fp = third_party_mcp.cached_fingerprint("blender_mcp")
            # Remove add-on between paint and click -> switch MUST cancel without enabling access or connecting app!
            env.loaded_modules["blender_mcp"].__addon_enabled__ = False
            third_party_mcp.refresh(force=True)
            val_stale = f"blender_mcp/claude_code\n{fp}"
            with mock.patch.object(external_ui, "_connect_app", side_effect=AssertionError("stale switch must not connect")), \
                    mock.patch.object(external_ui, "_redraw"):
                angelo_guard_twin.press("page.mcp_switch_addon", grant_guard.value_digest(val_stale))
                def run_stale():
                    op = ops_mod.ANGELO_OT_external_addon_switch()
                    op.module, op.app, op.fingerprint = "blender_mcp", "claude_code", fp
                    self.assertEqual(op.execute(env.bpy.context), {'CANCELLED'})
                grant_guard.ticketed("page.", "mcp_switch_addon", val_stale, run_stale)
            self.assertFalse(env.prefs.allow_local_cli, "stale switch on vanished add-on must not enable access")
            self.assertEqual(ops_mod._pending_disable, [])

            # Re-enable add-on, trigger failed preflight -> APP_NOT_READY recorded -> subsequent successful preflight retires it!
            env.loaded_modules["blender_mcp"].__addon_enabled__ = True
            third_party_mcp.refresh(force=True)
            fp2 = third_party_mcp.cached_fingerprint("blender_mcp")
            pf = ops_mod._preflight
            with mock.patch.object(pf, "can_auto_connect", return_value=False), \
                    mock.patch.object(external_ui, "_redraw"):
                val_fail = f"blender_mcp/claude_code\n{fp2}"
                angelo_guard_twin.press("page.mcp_switch_addon", grant_guard.value_digest(val_fail))
                def run_fail():
                    op = ops_mod.ANGELO_OT_external_addon_switch()
                    op.module, op.app, op.fingerprint = "blender_mcp", "claude_code", fp2
                    self.assertEqual(op.execute(env.bpy.context), {'FINISHED'})
                grant_guard.ticketed("page.", "mcp_switch_addon", val_fail, run_fail)
                self.assertIsNone(_drain_timer(ops_mod.finish_pending_disable))
            self.assertIn("blender_mcp", ops_mod.addon_errors)
            self.assertEqual(ops_mod.addon_errors["blender_mcp"][0], ops_mod.APP_NOT_READY)
            # Subsequent worker preflight succeeds -> clear_recovered_errors() retires APP_NOT_READY automatically!
            with mock.patch.object(pf, "can_auto_connect", return_value=True):
                token = pf.start_check(refresh_fn=ops_mod.refresh_auto_connect)
                deadline = time.monotonic() + CAP_S
                while pf.check_result("claude_code", token) is None and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertTrue(pf.check_result("claude_code", token))
            self.assertTrue(ops_mod.clear_recovered_errors(), "subsequent readiness recovery must retire APP_NOT_READY")
            self.assertNotIn("blender_mcp", ops_mod.addon_errors)
        self._with_external_ui(env, check_stale_click_and_preflight_recovery)


if __name__ == "__main__":
    unittest.main()
