# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A host test file imports the add-on's modules under its own stand-in ``bpy`` afresh (a ratchet).

``from angelo_agent import x`` inside a ``mock.patch.dict(sys.modules, ...)`` block reads the package's attribute
first, and so does ``import angelo_agent.x`` while ``x`` is still in ``sys.modules``. When an earlier file in the same
process left a copy there, imported under that file's own stand-in, the block hands this file that copy, bound to the
other ``bpy``. Which file met it depends on which files share a shard: 2.3.0 R11, Windows shard 4,
test_native_approval_note kept the package imported, test_native_asset_shelf_add's copies (``bpy.app.background``
True) reached test_native_shelf_empty, and seven of its tests failed there while the file passed alone.

A file imports such modules through ``addon_stand_in_import.import_against_stand_ins`` (fresh, and the package put
back), or pops the exact name from ``sys.modules`` in the block before importing it by that name. This scans every
``test_native_*.py`` file's module-level ``sys.modules`` patch blocks (functions and classes are not module level):

* a file not in ``KNOWN`` with such an import fails: a new file uses the helper;
* a ``KNOWN`` file that no longer has one fails too, so the list only shrinks (each file's conversion is on 2.4.0's
  backlog, and its entry goes with it).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import unittest
import warnings
from pathlib import Path

HERE = Path(__file__).resolve().parent
PACKAGE = "angelo_agent"

# File -> why it is still here. Each imports the named modules at module level under its stand-in ``bpy`` without
# importing them fresh; converting it to ``import_against_stand_ins`` is on 2.4.0's backlog.
KNOWN = {
    "test_native_asset_shelf_add.py": "takes asset_shelf_add and media_shelf from the package under its stand-in",
    "test_native_attachment_file.py": "takes attachment_file from the package under its stand-in",
    "test_native_download_tool.py": "takes download_tool from the package under its stand-in",
    "test_native_engine_link_recheck.py": "takes engine_link modules from the package; its tests share them",
    "test_native_engine_link_state.py": "takes engine_link modules from the package; its tests share them",
    "test_native_engine_link_tool.py": "takes engine_link modules from the package; its tests share them",
    "test_native_engine_setup.py": "takes engine_setup from the package under its stand-in",
    "test_native_flow_run_approval.py": "takes flow modules from the package under its stand-in",
    "test_native_flow_step_binding.py": "takes flow modules from the package under its stand-in",
    "test_native_flow_split_reuse.py": "takes flow_split_host from the package under its stand-in (with numpy)",
    "test_native_live_hold.py": "takes its live-preview modules from the package under its stand-in",
    "test_native_media_drop.py": "takes media drop modules from the package under its stand-in",
    "test_native_preview_preparing.py": "takes preview_preparing from the package under its stand-in",
    "test_native_render_region.py": "takes render region modules from the package under its stand-in",
    "test_native_shelf_collapse.py": "takes asset_shelf_add and media_shelf from the package under its stand-in",
    "test_native_shelf_under_cover.py": "takes the shelf modules from the package under its stand-in",
    "test_native_shot_capture_ui.py": "takes shot capture modules from the package under its stand-in",
    "test_native_studio_assets.py": "takes studio asset modules from the package under its stand-in",
    "test_native_studio_assets_space.py": "takes studio asset modules from the package under its stand-in",
    "test_native_studio_assets_unknown.py": "takes studio asset modules from the package under its stand-in",
    "test_native_studio_assets_unreadable.py": "takes studio asset modules from the package under its stand-in",
    "test_native_studio_assets_writer.py": "takes studio asset modules from the package under its stand-in",
    "test_native_studio_discoverability.py": "takes studio modules from the package under its stand-in",
    "test_native_studio_item_menu.py": "takes studio modules from the package under its stand-in",
    "test_native_studio_library_cards.py": "takes studio library modules from the package under its stand-in",
    "test_native_studio_off_owed.py": "takes studio modules from the package under its stand-in",
    "test_native_studio_tab_build.py": "takes studio modules from the package under its stand-in",
    "test_native_studio_to_flow.py": "takes studio and flow modules from the package under its stand-in",
    "test_native_timer_jobs.py": "takes timer job modules from the package under its stand-in",
    "test_native_uv_inspect.py": "takes uv_inspect from the package under its stand-in",
    "test_native_welcome_slides.py": "takes welcome_slides from the package under its stand-in",
}


def _is_modules_patch(node):
    return any("patch.dict" in (text := ast.unparse(item.context_expr)) and "sys.modules" in text
               for item in node.items)


def _popped(node):
    """The constant name ``sys.modules.pop(name, ...)`` removes, for an expression statement that is one."""
    call = node.value if isinstance(node, ast.Expr) else None
    if (isinstance(call, ast.Call) and ast.unparse(call.func) == "sys.modules.pop" and call.args
            and isinstance(call.args[0], ast.Constant) and isinstance(call.args[0].value, str)):
        return call.args[0].value
    return None


def stale_imports(source):
    """``(line, module)`` for each import of an ``angelo_agent`` module, at module level inside a ``sys.modules``
    patch block, that can return a copy already there: ``from angelo_agent import x`` always (it reads the package's
    attribute), ``import angelo_agent.x`` / ``from angelo_agent.x import ...`` unless ``angelo_agent.x`` was popped
    from ``sys.modules`` earlier in the block."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", SyntaxWarning)
        tree = ast.parse(source)
    found = []

    def walk(statements, patched, popped):
        for node in statements:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue   # Runs later, under whatever its test patches: not the file's import.
            if isinstance(node, (ast.With, ast.AsyncWith)):
                opens = not patched and _is_modules_patch(node)
                walk(node.body, patched or opens, set() if opens else popped)
                continue
            if patched:
                name = _popped(node)
                if name:
                    popped.add(name)
                if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    if node.module == PACKAGE:
                        found.extend((node.lineno, PACKAGE + "." + alias.name) for alias in node.names)
                    elif node.module.startswith(PACKAGE + ".") and node.module not in popped:
                        found.append((node.lineno, node.module))
                elif isinstance(node, ast.Import):
                    found.extend((node.lineno, alias.name) for alias in node.names
                                 if alias.name.startswith(PACKAGE + ".") and alias.name not in popped)
            for field in ("body", "orelse", "finalbody"):
                walk(getattr(node, field, None) or [], patched, popped)
            for handler in getattr(node, "handlers", None) or []:
                walk(handler.body, patched, popped)

    walk(tree.body, False, set())
    return found


def files_with_stale_imports(folder=HERE):
    return {path.name: hits for path in sorted(folder.glob("test_native_*.py"))
            if (hits := stale_imports(path.read_text(encoding="utf-8")))}


class ScanTests(unittest.TestCase):
    def test_the_scan_sees_what_returns_an_existing_copy(self):
        stale = ("import sys\nfrom unittest import mock\n"
                 "with mock.patch.dict(sys.modules, {}):\n"
                 "    from angelo_agent import shelf_empty\n"
                 "    import angelo_agent.media_shelf\n"
                 "    from angelo_agent.asset_shelf_add import places\n"
                 "if True:\n"
                 "    with mock.patch.dict(sys.modules, {'bpy': object()}):\n"
                 "        try:\n"
                 "            from angelo_agent import chat_view\n"
                 "        except ImportError:\n"
                 "            pass\n")
        self.assertEqual(stale_imports(stale), [(4, "angelo_agent.shelf_empty"), (5, "angelo_agent.media_shelf"),
                                                (6, "angelo_agent.asset_shelf_add"), (10, "angelo_agent.chat_view")])

    def test_the_scan_passes_fresh_imports_and_code_that_runs_later(self):
        fresh = ("import sys\nfrom unittest import mock\nimport addon_stand_in_import\n"
                 "a, b = addon_stand_in_import.import_against_stand_ins(bpy, ('a', 'b'))\n"
                 "with mock.patch.dict(sys.modules, {}):\n"
                 "    sys.modules.pop('angelo_agent.chat_launcher', None)\n"
                 "    import angelo_agent.chat_launcher as launcher\n"
                 "    sys.modules.pop('angelo_agent.flow', None)\n"
                 "    from angelo_agent.flow import run\n"
                 "    from helpers import thing\n"
                 "from angelo_agent import outside_any_patch\n"
                 "with open('x') as handle:\n"
                 "    from angelo_agent import not_a_modules_patch\n"
                 "def load():\n"
                 "    with mock.patch.dict(sys.modules, {}):\n"
                 "        from angelo_agent import inside_a_function\n"
                 "class Tests:\n"
                 "    with mock.patch.dict(sys.modules, {}):\n"
                 "        from angelo_agent import inside_a_class\n")
        self.assertEqual(stale_imports(fresh), [])

    def test_a_pop_counts_only_for_its_own_name_and_block(self):
        source = ("import sys\nfrom unittest import mock\n"
                  "with mock.patch.dict(sys.modules, {}):\n"
                  "    sys.modules.pop('angelo_agent.one', None)\n"
                  "with mock.patch.dict(sys.modules, {}):\n"
                  "    import angelo_agent.one\n"
                  "    sys.modules.pop('angelo_agent.two', None)\n"
                  "    import angelo_agent.three\n")
        self.assertEqual(stale_imports(source), [(6, "angelo_agent.one"), (8, "angelo_agent.three")])


class RatchetTests(unittest.TestCase):
    def test_no_new_file_takes_an_existing_copy_under_its_stand_in(self):
        new = {name: hits for name, hits in files_with_stale_imports().items() if name not in KNOWN}
        self.assertEqual(new, {}, "import these through addon_stand_in_import.import_against_stand_ins (or pop the "
                                  "exact name from sys.modules first in the block): an earlier file's copy, bound to "
                                  "its own stand-in bpy, can be returned otherwise")

    def test_every_known_file_still_has_the_pattern(self):
        found = files_with_stale_imports()
        gone = sorted(name for name in KNOWN if name not in found)
        self.assertEqual(gone, [], "these files no longer import an existing copy: take them out of KNOWN, so the "
                                   "list only shrinks")

    def test_every_known_entry_says_why(self):
        self.assertTrue(all(reason.strip() for reason in KNOWN.values()))


if __name__ == "__main__":
    unittest.main()
