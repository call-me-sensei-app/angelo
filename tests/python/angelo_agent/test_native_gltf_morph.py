# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Angelo's own glTF imports weld files that have morph targets (``angelo_agent/gltf_morph.py``).

Dependency-free. ``has_morph_targets`` reads only a file's glTF JSON (a GLB's JSON chunk, or a .gltf): any mesh
primitive with ``targets`` counts, and anything unreadable (a missing file, another format, a truncated or oversized
chunk, JSON of another shape) counts as none, so the importer reports its own error. Every ``import_scene.gltf`` call
Angelo's add-on makes passes ``import_options``, so a new import path cannot forget it; the importer's warning for an
unwelded morph file is in Blender's bundled importer. The real imports run in test_blender_gltf_morph_weld.py.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import json
import shutil
import struct
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(ADDON))
import gltf_morph  # noqa: E402


def glb(document, kind=gltf_morph.JSON_CHUNK, length=None):
    data = json.dumps(document).encode()
    data += b" " * (-len(data) % 4)
    chunk = struct.pack("<II", len(data) if length is None else length, kind) + data
    return b"glTF" + struct.pack("<II", 2, 12 + len(chunk)) + chunk


def morph_mesh(targets):
    return {"primitives": [{"attributes": {"POSITION": 0}, **({"targets": targets} if targets is not None else {})}]}


class MorphTargetTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="angelo-gltf-morph-"))
        self.addCleanup(shutil.rmtree, self.folder, True)

    def write(self, name, data):
        path = self.folder / name
        path.write_bytes(data if isinstance(data, bytes) else json.dumps(data).encode())
        return path

    def test_a_primitive_with_targets_in_a_glb_or_a_gltf(self):
        document = {"asset": {"version": "2.0"}, "meshes": [morph_mesh(None), morph_mesh([{"POSITION": 1}])]}
        for path in (self.write("model.glb", glb(document)), self.write("model.gltf", document)):
            self.assertTrue(gltf_morph.has_morph_targets(path), path.name)
            self.assertEqual(gltf_morph.import_options(path), {"merge_vertices": True})

    def test_no_targets_imports_as_blender_s_default(self):
        for document in ({"asset": {"version": "2.0"}}, {"meshes": [morph_mesh(None)]}, {"meshes": [morph_mesh([])]},
                         {"meshes": []}):
            path = self.write("plain.glb", glb(document))
            self.assertFalse(gltf_morph.has_morph_targets(path), document)
            self.assertEqual(gltf_morph.import_options(path), {})

    def test_anything_unreadable_counts_as_none(self):
        document = {"meshes": [morph_mesh([{"POSITION": 1}])]}
        cases = {
            "missing": None,
            "another format": b"PK\x03\x04 not a model",
            "truncated header": b"glTF\x02\x00",
            "binary chunk first": glb(document, kind=0x004E4942),
            "oversized chunk": glb(document, length=gltf_morph.MAX_JSON + 1),
            "broken json": b"glTF" + struct.pack("<IIII", 2, 30, 6, gltf_morph.JSON_CHUNK) + b'{"mes',
            "json of another shape": json.dumps([document]).encode(),
            "meshes of another shape": json.dumps({"meshes": {"0": morph_mesh([{}])}}).encode(),
        }
        for label, data in cases.items():
            path = self.folder / "case.glb" if data is None else self.write("case.glb", data)
            self.assertFalse(gltf_morph.has_morph_targets(path), label)


class CallSiteTests(unittest.TestCase):
    def test_every_gltf_import_in_the_add_on_passes_the_options(self):
        calls = []
        for path in sorted(ADDON.rglob("*.py")):
            if "tests" in path.relative_to(ADDON).parts:
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"))
            imports = [node for node in ast.walk(tree) if self._is_gltf_call(node)]
            if not imports:
                continue
            parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
            for node in imports:
                sources = [keyword.value for keyword in node.keywords if keyword.arg is None]
                passes = any(self._uses_import_options(node, value, parents) for value in sources)
                calls.append((path.name, node.lineno, passes))
        self.assertGreaterEqual(len(calls), 10, calls)
        self.assertIn("v330_asset_io_ops.py", {c[0] for c in calls}, "indirect _call_op(import_scene.gltf) must be detected")
        self.assertEqual([call for call in calls if not call[2]], [], "every import_scene.gltf passes import_options")

    def test_indirect_call_op_without_import_options_is_detected(self):
        bad_tree = ast.parse("_call_op(bpy.ops.import_scene.gltf, filepath=p, import_pack_images=True)\n")
        parents = {child: parent for parent in ast.walk(bad_tree) for child in ast.iter_child_nodes(parent)}
        imports = [node for node in ast.walk(bad_tree) if self._is_gltf_call(node)]
        self.assertEqual(len(imports), 1)
        sources = [kw.value for kw in imports[0].keywords if kw.arg is None]
        self.assertFalse(any(self._uses_import_options(imports[0], val, parents) for val in sources))

        good_tree = ast.parse("_call_op(bpy.ops.import_scene.gltf, filepath=p, **gltf_morph.import_options(p))\n")
        g_parents = {child: parent for parent in ast.walk(good_tree) for child in ast.iter_child_nodes(parent)}
        g_imports = [node for node in ast.walk(good_tree) if self._is_gltf_call(node)]
        self.assertEqual(len(g_imports), 1)
        g_sources = [kw.value for kw in g_imports[0].keywords if kw.arg is None]
        self.assertTrue(any(self._uses_import_options(g_imports[0], val, g_parents) for val in g_sources))

    @staticmethod
    def _is_gltf_op_ref(expr):
        return (isinstance(expr, ast.Attribute) and expr.attr == "gltf"
                and isinstance(expr.value, ast.Attribute) and expr.value.attr == "import_scene")

    @staticmethod
    def _is_gltf_call(node):
        return isinstance(node, ast.Call) and (
            CallSiteTests._is_gltf_op_ref(node.func)
            or any(CallSiteTests._is_gltf_op_ref(arg) for arg in node.args)
        )

    @staticmethod
    def _uses_import_options(call, value, parents):
        if isinstance(value, ast.Name):
            if any(node is not value and isinstance(node, ast.Name) and node.id == value.id for node in ast.walk(call)):
                return False
            value = CallSiteTests._preceding_assignment(call, value.id, parents)
        if isinstance(value, ast.Dict):
            for key, item in reversed(list(zip(value.keys, value.values))):
                if key is None:
                    value = item
                    break
                if not isinstance(key, ast.Constant) or key.value == "merge_vertices":
                    return False
        if not isinstance(value, ast.Call):
            return False
        if isinstance(value.func, ast.Name) and value.func.id == "import_options":
            return True
        return isinstance(value.func, ast.Attribute) and value.func.attr == "import_options"

    @staticmethod
    def _preceding_assignment(child, name, parents):
        """Follow a preceding assignment in the call's containing blocks."""
        nested_scopes = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)

        def touches(node):
            # Unpacking a local dictionary doesn't pass the dictionary itself.
            if isinstance(node, ast.keyword) and node.arg is None and isinstance(node.value, ast.Name):
                return False
            if isinstance(node, ast.Name):
                return node.id == name
            # An opaque call can mutate the binding through a closure or an alias.
            if isinstance(node, ast.Call) and ast.unparse(node.func) != "bpy.ops.import_scene.gltf":
                return True
            if isinstance(node, ast.alias):
                return (node.asname or node.name.split(".")[0]) == name
            if getattr(node, "name", None) == name:
                return True
            if isinstance(node, nested_scopes):
                body = node.body if isinstance(node.body, list) else [node.body]
                return bool(getattr(node, "decorator_list", [])) or any(
                    touches(part) for part in ast.iter_child_nodes(node) if part not in body)
            return any(touches(part) for part in ast.iter_child_nodes(node))

        while (parent := parents.get(child)) is not None:
            for _, block in ast.iter_fields(parent):
                if not isinstance(block, list) or child not in block:
                    continue
                for statement in reversed(block[:block.index(child)]):
                    if isinstance(statement, ast.Assign) and any(
                            isinstance(target, ast.Name) and target.id == name for target in statement.targets):
                        return statement.value
                    if touches(statement):
                        return None
                for part in ast.iter_child_nodes(parent):
                    # Body statements were considered above. Check the expressions that introduce the block.
                    if not isinstance(part, (ast.stmt, ast.ExceptHandler, ast.match_case)) and touches(part):
                        return None
                if isinstance(parent, ast.ExceptHandler) and parent.name == name:
                    return None
                if isinstance(parent, (ast.Try, ast.TryStar)) and block is not parent.body:
                    before_block = parent.body + (parent.orelse + parent.handlers if block is parent.finalbody else [])
                    if any(touches(statement) for statement in before_block):
                        return None
            if isinstance(parent, nested_scopes + (ast.ClassDef,)):
                break
            child = parent
        return None

    def test_the_model_path_builds_its_options_from_the_helper(self):
        text = (ADDON / "studio_assets_mesh.py").read_text(encoding="utf-8")
        self.assertIn("**import_options(path)}", text)

    def test_blender_s_importer_warns_and_keeps_its_default(self):
        importer = (ROOT / "scripts/addons_core/io_scene_gltf2/__init__.py").read_text(encoding="utf-8")
        merge = importer[importer.index("    merge_vertices: BoolProperty("):]
        self.assertIn("default=False,", merge[:merge.index(")\n") + 400])
        self.assertIn("unwelded_morph_targets(gltf_importer.data)", importer)


IMPORTER = ROOT / "scripts/addons_core/io_scene_gltf2/__init__.py"


def importer_class():
    tree = ast.parse(IMPORTER.read_text(encoding="utf-8"))
    return next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "ImportGLTF2")


class PersonsImportTests(unittest.TestCase):
    """The person's import (File > Import, the file browser, a dropped file) welds files with morph targets; a script's
    call keeps Blender's default (maintainer, 2026-11-15: "Menu import merges; scripts keep old default")."""

    def option(self):
        cls = importer_class()
        node = next(n for n in cls.body if isinstance(n, ast.AnnAssign)
                    and getattr(n.target, "id", "") == "merge_vertices_for_morph_targets")
        return {kw.arg: kw.value for kw in node.annotation.keywords}

    def test_the_option_is_off_for_scripts_and_never_remembered(self):
        option = self.option()
        self.assertIs(ast.literal_eval(option["default"]), False)
        self.assertIn("SKIP_SAVE", ast.unparse(option["options"]))

    def test_invoke_turns_it_on_for_the_person(self):
        invoke = next(n for n in importer_class().body if isinstance(n, ast.FunctionDef) and n.name == "invoke")
        self.assertIn("self.merge_vertices_for_morph_targets = True", ast.unparse(invoke))

    def test_the_file_browser_shows_it(self):
        panel = next(n for n in ast.parse(IMPORTER.read_text(encoding="utf-8")).body
                     if isinstance(n, ast.FunctionDef) and n.name == "import_mesh_panel")
        self.assertIn("'merge_vertices_for_morph_targets'", ast.unparse(panel))

    def test_each_file_decides_on_its_own_settings(self):
        """A multi-file import must not let one morph file weld the next plain one: each file gets a copy."""
        unit = next(n for n in importer_class().body if isinstance(n, ast.FunctionDef) and n.name == "unit_import")
        text = ast.unparse(unit)
        self.assertIn("glTFImporter(filename, dict(import_settings))", text)
        self.assertIn("merge_vertices_for_morph_targets", text)

    def test_its_text_is_in_angelo_s_catalogues(self):
        sys.path.insert(0, str(ROOT / "scripts/angelo"))
        from i18n import sources
        option = self.option()
        listed = {msgid for _ctxt, msgid, _origin in sources.EXTRA_MSGIDS}
        for key in ("name", "description"):
            self.assertIn(ast.literal_eval(option[key]), listed)

    def test_the_warning_is_in_angelo_s_catalogues(self):
        """The importer translates its warning through Blender's catalogue lookup, which falls through to Angelo's;
        the extractor cannot see the importer, so ``sources.EXTRA_MSGIDS`` carries the same text."""
        importer = ROOT / "scripts/addons_core/io_scene_gltf2/__init__.py"
        constant = next(ast.literal_eval(node.value) for node in ast.parse(importer.read_text(encoding="utf-8")).body
                        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "UNWELDED_MORPH_TARGETS")
        sys.path.insert(0, str(ROOT / "scripts/angelo"))
        from i18n import po, sources
        self.assertIn(("", constant, "io_scene_gltf2/__init__.py"), sources.EXTRA_MSGIDS)
        self.assertIn(constant, {entry.id for entry in po.read(str(sources.POT))[1]})


if __name__ == "__main__":
    unittest.main()
