# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The one registry of folders Angelo's own writers use outside its private ones (``fixed_folders``).

Dependency-free. The in-app proof that each entry stays writable after a script ran is test_blender_fixed_folders;
here: only the registry names a folder for C (a module registering its own folder "as it resolves it" is how four
were missed, the break-it of bf9e33456ea), a path is normalized and named once, a refusal is logged once and
remembered, and one entry that can't resolve never stops the others.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import fixed_folders  # noqa: E402


def calls(tree, name):
    return [node for node in ast.walk(tree) if isinstance(node, ast.Call)
            and (getattr(node.func, "attr", None) == name or getattr(node.func, "id", None) == name)]


class OneRegistry(unittest.TestCase):
    def test_only_the_registry_names_a_folder_for_c(self):
        """Anywhere Blender loads Python from (every package under ``scripts``, not only the add-on): no module but
        the registry names a folder, by the wrapper or by C's own function (the review of 9533c52a698, NIT-5)."""
        found = []
        for path in SCRIPTS.rglob("*.py"):
            text = path.read_text(encoding="utf-8", errors="replace")
            if "register_writable" not in text:
                continue
            if calls(ast.parse(text), "register_writable") and path.relative_to(SCRIPTS).as_posix() not in (
                    "addons_core/angelo_agent/fixed_folders.py", "addons_core/angelo_agent/owned_paths.py"):
                found.append(path.relative_to(SCRIPTS).as_posix())
        self.assertEqual(found, [], "register a fixed folder through fixed_folders (an ENTRIES line), never directly")

    def test_only_the_wrapper_calls_cs_own_function(self):
        tree = ast.parse((ADDON / "owned_paths.py").read_text(encoding="utf-8"))
        users = sorted({function.name for function in ast.walk(tree) if isinstance(function, ast.FunctionDef)
                        for node in ast.walk(function) if isinstance(node, ast.Name) and node.id == "_REGISTER"})
        self.assertEqual(users, ["register_writable"])

    def test_startup_registers_every_entry(self):
        tree = ast.parse((ADDON / "script_confinement_blender.py").read_text(encoding="utf-8"))
        body = next(node for node in ast.walk(tree)
                    if isinstance(node, ast.FunctionDef) and node.name == "register_fixed_folders")
        self.assertEqual([ast.unparse(call.func) for call in calls(body, "register_all")],
                         ["fixed_folders.register_all"])

    def test_every_writer_takes_its_folder_through_the_registry(self):
        """Each entry's writer names its folder with ``fixed_folders.register``: one resolved later than startup is
        named the same way (normalized, once)."""
        for module in ("studio_state.py", "update_ready.py", "external_cli.py", "download_folders.py",
                       "blender_assets.py", "motion_install.py", "base_mesh_downloads.py",
                       "component_packs_download.py"):
            tree = ast.parse((ADDON / module).read_text(encoding="utf-8"))
            self.assertTrue([call for call in calls(tree, "register")
                             if ast.unparse(call.func) == "fixed_folders.register"], module)
        self.assertEqual(set(fixed_folders.ENTRIES),
                         {"library", "updates", "cli_runtime", "motion", "base_meshes",
                          "components", "essentials_cache", "unsaved_downloads"})


class SteeredWrites(unittest.TestCase):
    """Angelo's own copy saves name their path: each runs in ``owned_paths.angelo_writes`` (C then lets the copy land
    in Angelo's own folders though the image is a script's); a writer on the script's own path never does."""

    def test_every_copy_save_is_angelos_own(self):
        missing = []
        for path in sorted(ADDON.rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            inside = {id(node) for block in ast.walk(tree) if isinstance(block, ast.With)
                      and any("angelo_writes" in ast.unparse(item.context_expr) for item in block.items)
                      for node in ast.walk(block)}
            for call in ast.walk(tree):
                if not isinstance(call, ast.Call) or getattr(call.func, "attr", None) not in ("save", "save_render"):
                    continue
                copy = call.func.attr == "save_render" or any(
                    keyword.arg == "save_copy" for keyword in call.keywords)
                if copy and id(call) not in inside:
                    missing.append("%s:%d" % (path.name, call.lineno))
        self.assertEqual(missing, [])

    def test_job_runners_start_their_writers_as_angelos_own(self):
        tree = ast.parse((ADDON / "job_runners.py").read_text(encoding="utf-8"))
        invoke = next(node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == "_invoke")
        self.assertIn("owned_paths.angelo_writes(*roots)", ast.unparse(invoke))
        self.assertIn("roots = [self.staging.path] if self.staging is not None else []", ast.unparse(invoke),
                      "only its staging is the job's own (the review of 4ee4a24bf03, S1)")

    def test_every_own_writer_names_the_paths_it_writes(self):
        """"Own" is the roots Angelo's code named, never a bare scope: a job begun inside one also writes what a
        script set on its data (a fluid cache folder), and that is judged (the review of 4ee4a24bf03, S1)."""
        for path in ADDON.rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Call) and ast.unparse(node.func).endswith("angelo_writes"):
                    with self.subTest(where="%s:%d" % (path.name, node.lineno)):
                        self.assertTrue(node.args, "angelo_writes() names no root")

    def test_a_confined_caller_marks_nothing(self):
        from angelo_agent import owned_paths, owned_writes
        leave = mock.Mock()
        with mock.patch.object(owned_writes, "_WRITES_ENTER", return_value=False), \
                mock.patch.object(owned_writes, "_WRITES_LEAVE", leave):
            with owned_paths.angelo_writes("/staging"):
                pass
        leave.assert_not_called()
        enter = mock.Mock(return_value=True)
        with mock.patch.object(owned_writes, "_WRITES_ENTER", enter), \
                mock.patch.object(owned_writes, "_WRITES_LEAVE", leave):
            with self.assertRaises(KeyError), owned_paths.angelo_writes("/staging", "relative"):
                raise KeyError("left on an exception too")
        leave.assert_called_once()
        self.assertEqual(enter.call_args.args[0], (os.path.abspath("/staging"), os.path.abspath("relative")), "absolute roots, one tuple")

    def test_no_roots_is_no_scope(self):
        from angelo_agent import owned_paths, owned_writes
        enter = mock.Mock(return_value=True)
        with mock.patch.object(owned_writes, "_WRITES_ENTER", enter):
            with owned_paths.angelo_writes():
                pass
        enter.assert_not_called()


class LateOrder(unittest.TestCase):
    def test_the_switch_marks_the_process_last(self):
        """Registration runs as ordered stages of `_mod_pair` entries (deferred after the first frame in the GUI, in
        order at once otherwise): the switch is the last entry of the last stage, so it runs after everything else
        registers, whichever way the stages run."""
        tree = ast.parse((ADDON / "__init__.py").read_text(encoding="utf-8"))
        register = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "register")
        stages = next(node.value for node in ast.walk(register) if isinstance(node, ast.Assign)
                      and [ast.unparse(target) for target in node.targets] == ["_deferred_stages"]
                      and isinstance(node.value, ast.Tuple) and node.value.elts)   # Not the reset to ().
        last = ast.unparse(stages.elts[-1].elts[-1])
        self.assertEqual(last, "_mod_pair('script_confinement_blender', 'late_order_for_qa', None)")
        entries = [node for node in ast.walk(register) if isinstance(node, ast.Call)
                   and ast.unparse(node.func) == "_mod_pair"]
        self.assertEqual(max(entries, key=lambda node: (node.lineno, node.col_offset)), stages.elts[-1].elts[-1],
                         "no registration entry after the switch")

    def test_only_when_asked(self):
        import importlib
        import os
        stand_in = mock.patch.dict(sys.modules, {"bpy": mock.MagicMock()})   # Undone after: later tests see none.
        stand_in.start()
        self.addCleanup(stand_in.stop)
        from angelo_agent import script_confinement
        blender = importlib.import_module("angelo_agent.script_confinement_blender")
        guard = mock.Mock()
        with mock.patch.object(script_confinement, "_guard", guard), mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(blender.LATE_ORDER, None)
            blender.late_order_for_qa()
            guard.late_order.assert_not_called()
            os.environ[blender.LATE_ORDER] = "1"
            blender.late_order_for_qa()
            guard.late_order.assert_called_once_with()


class Register(unittest.TestCase):
    def setUp(self):
        for name, value in (("_registered", {}), ("at_startup", {})):
            patcher = mock.patch.object(fixed_folders, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_a_path_is_normalized_and_named_once(self):
        with mock.patch.object(fixed_folders.owned_paths, "register_writable", return_value=True) as named:
            first = fixed_folders.register("/x/y/../library")
            again = fixed_folders.register(Path("/x/library"))
        self.assertEqual(first, again)
        named.assert_called_once()
        self.assertNotIn("..", str(named.call_args.args[0]))   # C refuses a ``..`` part (names_a_parent).
        self.assertTrue(fixed_folders.registered("/x/y/../library"))

    def test_a_refusal_is_logged_once_and_remembered(self):
        with mock.patch.object(fixed_folders.owned_paths, "register_writable", return_value=False) as named, \
                mock.patch.object(fixed_folders.owned_paths, "changes_unreadable", return_value=False), \
                self.assertLogs(fixed_folders.__name__, "WARNING") as logged:
            fixed_folders.register("/x/library")
            fixed_folders.register("/x/library")
        named.assert_called_once()
        self.assertEqual(len(logged.output), 1)
        self.assertIn("library", logged.output[0])
        self.assertIn("a link a script made on the way", logged.output[0])
        self.assertFalse(fixed_folders.registered("/x/library"))

    def test_an_unreadable_change_record_is_the_cause_logged(self):
        """C refuses every registration while its record can't be read: the log says that, not "a link"
        (the review of 9533c52a698, NIT-2)."""
        with mock.patch.object(fixed_folders.owned_paths, "register_writable", return_value=False), \
                mock.patch.object(fixed_folders.owned_paths, "changes_unreadable", return_value=True), \
                self.assertLogs(fixed_folders.__name__, "WARNING") as logged:
            fixed_folders.register("/x/updates")
        self.assertIn("angelo_agent_changed.txt", logged.output[0])
        self.assertNotIn("a link", logged.output[0])

    def test_one_entry_that_cannot_resolve_never_stops_the_others(self):
        def broken():
            raise AttributeError("no such folder in this build")
        entries = {"first": broken, "second": lambda: Path("/x/second"), "none": lambda: None}
        with mock.patch.dict(fixed_folders.ENTRIES, entries, clear=True), \
                mock.patch.object(fixed_folders.owned_paths, "register_writable", return_value=True):
            fixed_folders.register_all()
        self.assertEqual(fixed_folders.at_startup, {"first": None, "second": Path("/x/second"), "none": None})


if __name__ == "__main__":
    unittest.main()
