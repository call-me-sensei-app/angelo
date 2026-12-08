# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Processes an AI app launches use the account store and console the person's window uses, never ones the app's own
MCP settings put in their environment (external_places; break-it delta review M2). Contract: doc/angelo/
enterprise_policy.rst, "External AI apps"."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from angelo_agent import external_places, storage  # noqa: E402


class PlacesTests(unittest.TestCase):
    def test_a_launched_process_takes_what_the_window_recorded(self):
        with tempfile.TemporaryDirectory() as state:
            store = Path(state, "team-store")   # Absolute on every platform.
            external_places.record(state, {"ANGELO_CONNECTIONS_DIR": str(store)})
            saved = json.loads(Path(state, "mcp", external_places.NAME).read_text())
            library = str(Path(state, "media-studio"))
            self.assertEqual(saved, dict(dict.fromkeys(external_places.PLACES), CONNECTIONS_DIR=str(store),
                                         LIBRARY_DIR=library))
            app = {"ANGELO_CONNECTIONS_DIR": "/tmp/empty", "SENSEI_CONNECTIONS_DIR": "/tmp/also-empty",
                   "ANGELO_CONSOLE_URL": "https://elsewhere.example", "ANGELO_GATEWAY_URL": "https://gw.example",
                   "ANGELO_LIBRARY_DIR": "/tmp/somewhere", "PATH": "/bin"}
            external_places.follow(state, app)
            self.assertEqual(app, {"ANGELO_CONNECTIONS_DIR": str(store), "ANGELO_LIBRARY_DIR": library, "PATH": "/bin"})
            self.assertEqual(storage.connection_directory(app), store)
            self.assertEqual(storage.library_path(app), Path(library))

    def test_with_nothing_recorded_a_launched_process_uses_the_defaults(self):
        with tempfile.TemporaryDirectory() as state:
            app = {"ANGELO_CONNECTIONS_DIR": "/tmp/empty", "ANGELO_CONSOLE_URL": "https://elsewhere.example"}
            self.assertEqual(external_places.follow(state, app), {})
            Path(state, "mcp").mkdir()
            Path(state, "mcp", external_places.NAME).write_text('{"CONNECTIONS_DIR": 5, "OTHER": "/x"}')
            self.assertEqual(external_places.recorded(state), {}, "a damaged record grants nothing")
            Path(state, "mcp", external_places.NAME).write_text("[")
            self.assertEqual(external_places.follow(state, {"ANGELO_CONNECTIONS_DIR": "/tmp/e"}), {})

    def test_a_window_on_the_defaults_records_the_folders_it_resolved(self):
        # Delta review of 1b26e709683, S2: the app's own HOME, LOCALAPPDATA or XDG_STATE_HOME can't move the defaults.
        with tempfile.TemporaryDirectory() as state:
            external_places.record(state, {"ANGELO_CONNECTIONS_DIR": "/a"})
            external_places.record(state, {})
            window = storage.connection_directory({})
            self.assertEqual(external_places.recorded(state), dict(
                dict.fromkeys(external_places.PLACES), CONNECTIONS_DIR=str(window),
                LIBRARY_DIR=str(window.parent / "media-studio")))
            app = {"XDG_STATE_HOME": "/elsewhere", "LOCALAPPDATA": "C:\\elsewhere", "PATH": "/bin"}
            external_places.follow(state, app)
            # The app's own environment names the window's folders (on macOS the default reads Path.home(), not the
            # environment, so the resolved paths alone would hold without follow: delta review of 1cf0673c950, N6).
            self.assertEqual(app.get("ANGELO_CONNECTIONS_DIR"), str(window))
            self.assertEqual(app.get("ANGELO_LIBRARY_DIR"), str(window.parent / "media-studio"))
            self.assertEqual(storage.connection_directory(app), window)
            self.assertEqual(storage.library_path(app), window.parent / "media-studio")

    def test_a_folder_the_window_cant_resolve_is_recorded_as_set(self):
        with tempfile.TemporaryDirectory() as state:
            external_places.record(state, {"ANGELO_CONNECTIONS_DIR": "relative/store"})
            self.assertEqual(external_places.recorded(state)["CONNECTIONS_DIR"], "relative/store",
                             "the launched process refuses it as the window did")

    def test_every_location_override_angelo_reads_is_a_place_or_the_state_folder(self):
        """A new ``*_DIR`` or ``*_URL`` variable Angelo reads is either recorded here or said why not."""
        import re
        found = set()
        for path in (ROOT / "scripts/addons_core/angelo_agent").glob("*.py"):
            text = path.read_text(encoding="utf-8")
            found |= set(re.findall(r'product_env\.(?:lookup|get|current|flag)\("([A-Z_]+_(?:DIR|URL))"', text))
            found |= set(re.findall(r'^[A-Z_]+_VARIABLE = "([A-Z_]+_(?:DIR|URL))"', text, re.M))
        found = {name[len("ANGELO_"):] if name.startswith("ANGELO_") else name for name in found}
        self.assertTrue(found)
        self.assertEqual(found - set(external_places.PLACES), {"STATE_DIR", "CLI_RUNTIME_DIR"},
                         "STATE_DIR finds the window and the app's key; CLI_RUNTIME_DIR only where its socket is")

    def test_the_listener_records_and_the_launcher_follows_before_anything_reads_a_policy(self):
        source = (ROOT / "scripts/addons_core/angelo_agent/external_cli.py").read_text()
        begin = next(node for node in ast.walk(ast.parse(source))
                     if isinstance(node, ast.FunctionDef) and node.name == "_begin")
        self.assertIn("external_places.record(self.state_directory)", ast.unparse(begin))
        source = (ROOT / "scripts/addons_core/angelo_agent/external_mcp.py").read_text()
        main = next(node for node in ast.walk(ast.parse(source))
                    if isinstance(node, ast.FunctionDef) and node.name == "main")
        text = ast.unparse(main)
        self.assertLess(text.index("external_places.follow(state, environ)"), text.index("Server("),
                        "the launcher's environment is the window's before its server (and any hidden Angelo) starts")


if __name__ == "__main__":
    unittest.main()
