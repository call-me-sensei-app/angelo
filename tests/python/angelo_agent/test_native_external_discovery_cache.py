# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""External-app discovery is reused across page builds, not across inputs or completed setup work.

Host-only: Blender is stood in, all discovery is mocked, and monotonic time is explicit (no sleeps).
"""

import suite_isolation  # noqa: F401  First: never use real provider logins.

import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
from blender_stand_in import StandIn  # noqa: E402


class DiscoveryCacheTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        stand_in = StandIn(("external_ui", "external_setup", "external_clients", "providers_page_external"))
        cls.addClassCleanup(stand_in.__exit__, None, None, None)
        cls.modules = stand_in.__enter__()

    def setUp(self):
        self.page = self.modules["providers_page_external"]
        self.setup = self.modules["external_setup"]
        self.ui = self.modules["external_ui"]
        self.page.forget_discovery()
        self.addCleanup(self.page.forget_discovery)
        self.clock = self.enterContext(mock.patch("time.monotonic", return_value=100.0))
        self.enterContext(mock.patch.object(self.ui, "results", {}))
        self.enterContext(mock.patch.object(self.ui, "_busy", set()))
        self.enterContext(mock.patch.object(self.page, "_live_clients", return_value=set()))
        self.installed = self.enterContext(mock.patch.object(self.setup, "installed", return_value=True))
        self.entry = self.enterContext(mock.patch.object(self.setup, "has_entry", return_value=True))
        self.elsewhere = self.enterContext(mock.patch.object(self.setup, "elsewhere", return_value=""))
        self.python = self.enterContext(mock.patch.object(self.ui, "_python", return_value="/angelo/python"))
        self.state = Path(self.enterContext(tempfile.TemporaryDirectory())) / "state"
        registry = self.modules["external_clients"].AppRegistry(self.state)
        for app in self.ui.OFFERED:
            registry.connect(app)

    def build(self):
        return self.page._app_rows(self.state, False)

    def test_repeated_builds_scan_each_offered_app_only_once_per_ttl(self):
        first = self.build()
        for tick in range(1, 100):
            self.clock.return_value = 100.0 + tick * 0.05
            self.assertEqual(self.build(), first)
        apps = list(self.ui.OFFERED)
        self.assertEqual(self.installed.call_args_list, [mock.call(app) for app in apps])
        self.assertEqual(self.entry.call_count, len(apps))
        self.assertEqual(self.elsewhere.call_count, len(apps))
        self.clock.return_value = 100.0 + self.page.DISCOVERY_SECONDS
        self.installed.return_value = False
        refreshed = self.build()
        self.assertEqual(self.installed.call_count, 2 * len(apps))
        self.assertTrue(all("mcp_connect" not in [b[1] for b in row["buttons"]] for row in refreshed))

    def test_elsewhere_separates_state_python_and_default_client(self):
        self.elsewhere.side_effect = lambda *args: tuple(args)
        first = self.page._elsewhere("codex", self.state)
        other_state = self.page._elsewhere("codex", self.state.parent / "other")
        self.assertNotEqual(first, other_state)
        self.python.return_value = "/other/python"
        other_python = self.page._elsewhere("codex", self.state)
        self.assertNotEqual(first, other_python)
        with mock.patch.dict(self.page.DEFAULT_CLIENT, {"codex": "another-client"}):
            other_client = self.page._elsewhere("codex", self.state)
            self.assertNotEqual(other_python, other_client)
        self.assertEqual(self.elsewhere.call_count, 4)
        self.assertEqual(self.page._elsewhere("codex", self.state), other_python)
        self.assertEqual(self.elsewhere.call_count, 4)

    def test_action_invalidates_without_advancing_time_and_forwards_properties(self):
        cases = {
            "mcp_disable_addon": ("blender_mcp\nfp1", {"module": "blender_mcp", "fingerprint": "fp1"}),
            "mcp_switch_addon": ("blender_mcp/codex\nfp1", {"module": "blender_mcp", "app": "codex", "fingerprint": "fp1"}),
        }
        for action, operator in self.page.ACTIONS.items():
            with self.subTest(action=action):
                self.page.forget_discovery()
                self.installed.return_value = True
                self.assertTrue(self.page._installed("codex"))
                self.installed.return_value = False
                op = mock.Mock()
                value, expected = cases.get(action, ("codex/client-id", {"app": "codex", "client": "client-id"}))
                self.page.act(SimpleNamespace(**{operator: op}), action, value)
                op.assert_called_once_with("EXEC_DEFAULT", **expected)
                if action in cases:
                    self.assertTrue(self.page._installed("codex"))   # Add-on actions keep app discovery cached.
                else:
                    self.assertFalse(self.page._installed("codex"))

    def test_background_completion_refreshes_a_build_cached_while_working(self):
        self.build()

        def work():
            self.entry.return_value = False

        def connect(*args, **kwargs):
            return self.ui._in_background("codex", work, self.ui.ADDED_SESSION)

        # Run the real background wrapper, but explicitly schedule its worker: no threads or sleeps.
        with mock.patch.object(self.ui.threading, "Thread") as thread, \
                mock.patch.object(self.ui.bpy.app.timers, "register") as redraw:
            self.page.act(SimpleNamespace(external_app_connect=connect), "mcp_connect", "codex")
            thread.return_value.start.assert_called_once_with()
            working = self.build()
            codex = next(row for row in working if row["app"] == "codex")
            self.assertEqual(codex["chip"][0], "Working…")
            before = self.entry.call_count
            thread.call_args.kwargs["target"]()
            redraw.assert_called_once_with(self.ui._redraw, first_interval=0.0)
        completed = self.build()
        codex = next(row for row in completed if row["app"] == "codex")
        self.assertEqual(codex["chip"][0], "Not set up in Codex")
        self.assertEqual(self.entry.call_count, before + 1, "only the completed app needs another scan")

    def test_completion_between_builds_and_failed_work_also_invalidate(self):
        for ok in (True, False):
            with self.subTest(ok=ok):
                self.page.forget_discovery()
                self.entry.return_value = True
                self.assertTrue(self.page._has_entry("codex"))
                # A quick operation can start and finish without a build ever seeing _busy.
                self.entry.return_value = False
                self.ui.results["codex"] = (ok, "result", {"app": "Codex"})
                self.assertFalse(self.page._has_entry("codex"))

    def test_expired_contexts_are_evicted_and_missing_apps_are_cached(self):
        self.installed.return_value = False
        self.assertFalse(self.page._installed("codex"))
        self.assertFalse(self.page._installed("codex"))
        self.installed.assert_called_once_with("codex")
        self.page._elsewhere("codex", self.state)
        self.page._elsewhere("codex", self.state.parent / "other")
        self.assertEqual(len(self.page._discovery), 3)
        self.clock.return_value += self.page.DISCOVERY_SECONDS
        self.assertFalse(self.page._installed("codex"))
        self.assertEqual(len(self.page._discovery), 1, "expired profile contexts do not accumulate")

    def test_replaced_discovery_function_is_not_given_its_predecessors_answer(self):
        self.assertTrue(self.page._installed("codex"))
        with mock.patch.object(self.setup, "installed", return_value=False) as replaced:
            self.assertFalse(self.page._installed("codex"))
            replaced.assert_called_once_with("codex")

    def test_live_connections_are_not_cached_with_filesystem_discovery(self):
        self.entry.return_value = False
        first = next(row for row in self.build() if row["app"] == "codex")
        self.assertEqual(first["chip"][0], "Not set up in Codex")
        with mock.patch.object(self.page, "_live_clients", return_value={"codex"}):
            live = next(row for row in self.build() if row["app"] == "codex")
        self.assertEqual(live["chip"][0], "Connected")
        self.assertEqual(self.installed.call_count, len(self.ui.OFFERED))


if __name__ == "__main__":
    unittest.main()
