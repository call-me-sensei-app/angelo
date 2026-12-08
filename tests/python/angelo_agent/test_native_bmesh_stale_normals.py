# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A bmesh the add-on moves is never tessellated, or handed back, with its old face normals. No Blender.

``BMesh.transform`` and ``v.co`` writes move vertices without touching face normals, and ``faces.new`` makes faces
without one (a ``bmesh.ops`` call flagged ``BMO_OPTYPE_FLAG_NORMALS_CALC`` in bmesh_opdefines.cc -- transform, rotate,
scale, translate, mirror, reverse_faces and others -- refreshes them on return). ``BMesh.calc_loop_triangles``,
``BVHTree.FromBMesh`` and ``bmesh.update_edit_mesh`` (unless ``loop_triangles=False``) tessellate each non-triangle
along its stored normal (``bmesh_mesh_tessellate.cc``), and ``BMesh.calc_volume`` splits it the same way
(``BM_face_calc_tessellation``): a concave ngon of a turned or mirrored object can then be
triangulated across its notch. On 2026-12-02 an L-shaped cap turned 180 degrees about Y gave triangles of area 4.0
for a face of 3.0 and 188 of 1521 rays wrong in a release build. collision_fit's world-space bmesh (colliders covering
the inner corner), character_compose's covering-part BVH and script_kit_geometry.world_volume (calc_volume after a
transform) did this. Blender's assert builds report the tessellation case as ``face_normal ||
BM_face_is_normal_valid``.

The check, per function in the add-on's sources, in source order. A bmesh is a name bound to ``bmesh.new()`` or
``bmesh.from_edit_mesh(...)``, or a parameter the function uses as one (normal_update, to_mesh, from_mesh, from_object,
calc_loop_triangles, calc_volume, bmesh.ops on it, FromBMesh of it). It goes stale when it is transformed, gets
``faces.new``, or a vertex of it (``for v in bm.verts``, a comprehension over them, ``bm.verts[i]``) gets a new ``co``;
``bm.normal_update()`` or a flagged ``bmesh.ops`` call (read from bmesh_opdefines.cc) makes it current. A stale bmesh
is never tessellated (the four calls above), never read for a face normal (``face.normal`` over its faces) and never
returned; a parameter the function moved ends current or written to a Mesh (``to_mesh``: a Mesh computes its own
normals from its positions).
``ALLOWED`` lists audited exceptions with the reason each one is correct.

What it does not follow (so a pass is not a proof for these): branches (source order: a refresh in one branch counts
for the others), a helper that moves a bmesh it does not otherwise use as one, ``bm.faces[i].normal``, and a bmesh
still used after ``to_mesh``. An ``ALLOWED`` function is skipped whole; its audit checks only that the entry gives a
reason and that the function would be reported without it, so each entry's reason is the reviewed claim."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
OPDEFINES = ROOT / "source/blender/bmesh/intern/bmesh_opdefines.cc"


def refreshing_ops():
    """bmesh.ops whose definition carries BMO_OPTYPE_FLAG_NORMALS_CALC: normals are current when they return."""
    text = OPDEFINES.read_text(encoding="utf-8")
    ops = set()
    for block in re.findall(r"static BMOpDefine \w+ = \{(.*?)\n\};", text, re.S):
        name = re.search(r'/\*opname\*/ "(\w+)"', block)
        if name and "BMO_OPTYPE_FLAG_NORMALS_CALC" in block:
            ops.add(name.group(1))
    return ops


REFRESHING_OPS = refreshing_ops()
SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)


def _own_nodes(scope):
    stack = list(ast.iter_child_nodes(scope))
    while stack:
        node = stack.pop()
        yield node
        if not isinstance(node, SCOPES):
            stack.extend(ast.iter_child_nodes(node))


def _is_bmesh_call(node, names):
    return (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in names
            and getattr(node.func.value, "id", None) == "bmesh")


def _name(node):
    return node.id if isinstance(node, ast.Name) else None


BMESH_USES = {"normal_update", "to_mesh", "from_mesh", "from_object", "calc_loop_triangles", "calc_volume"}

# Audited: "module.function": why a move without normal_update is correct there.
ALLOWED = {
    "action_mesh._bend": "reads no normal; its one caller, action_mesh._mesh_edit, calls bm.normal_update() before "
                         "to_mesh",
}


def _co_target(node, vertex_names, bmeshes):
    """The bmesh whose vertex an assignment target writes: ``v.co``, ``v.co[i]``, ``v.co.x``, ``bm.verts[i].co``."""
    while isinstance(node, (ast.Subscript, ast.Attribute)) and not (isinstance(node, ast.Attribute)
                                                                       and node.attr == "co"):
        node = node.value
    if not (isinstance(node, ast.Attribute) and node.attr == "co"):
        return None
    owner = node.value
    if _name(owner) in vertex_names:
        return vertex_names[_name(owner)]
    if isinstance(owner, ast.Subscript) and isinstance(owner.value, ast.Attribute) and owner.value.attr == "verts":
        return _name(owner.value.value) if _name(owner.value.value) in bmeshes else None
    return None


def _element_names(scope, bmeshes, collection):
    """Loop and comprehension names over ``bm.<collection>`` (also ``list(...)``, ``[:]``): {name: bmesh}."""
    names = {}
    for node in _own_nodes(scope):
        pairs = [(node.target, node.iter)] if isinstance(node, ast.For) else (
            [(g.target, g.iter) for g in node.generators] if isinstance(node, (ast.ListComp, ast.SetComp,
                                                                                 ast.GeneratorExp, ast.DictComp))
            else [])
        for target, source in pairs:
            while isinstance(source, (ast.Call, ast.Subscript)):
                source = source.args[0] if isinstance(source, ast.Call) and source.args else getattr(source, "value",
                                                                                                    None)
            if (isinstance(target, ast.Name) and isinstance(source, ast.Attribute) and source.attr == collection
                    and _name(source.value) in bmeshes):
                names[target.id] = _name(source.value)
    return names


def _parameters_used_as_bmesh(scope):
    if not isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return set()
    params = {a.arg for a in scope.args.args + scope.args.kwonlyargs}
    used = set()
    for node in _own_nodes(scope):
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Attribute) and func.attr in BMESH_USES and _name(func.value) in params:
                used.add(_name(func.value))
            if ((getattr(func, "attr", None) == "FromBMesh" or (isinstance(func, ast.Attribute)
                 and isinstance(func.value, ast.Attribute) and func.value.attr == "ops"
                 and getattr(func.value.value, "id", None) == "bmesh"))
                    and node.args and _name(node.args[0]) in params):
                used.add(_name(node.args[0]))
    return used


def findings(path, tree, allowed=None):
    """[(line, message)] for one source file (``allowed``: ALLOWED unless given)."""
    allowed = ALLOWED if allowed is None else allowed
    found = []

    def scan(scope, qualname):
        if qualname in allowed:
            return
        params = _parameters_used_as_bmesh(scope)
        bmeshes, edit_meshes, stale, moved_params, written = set(params), {}, {}, set(), set()
        for node in _own_nodes(scope):   # Names bound anywhere in the scope, so loops over them are known.
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and _name(node.targets[0]):
                if _is_bmesh_call(node.value, {"new", "from_edit_mesh"}):
                    bmeshes.add(_name(node.targets[0]))
        vertices = _element_names(scope, bmeshes, "verts")
        faces = _element_names(scope, bmeshes, "faces")
        kinds = (ast.Assign, ast.AugAssign, ast.Call, ast.Return, ast.Attribute) + SCOPES
        events = sorted((n for n in _own_nodes(scope) if isinstance(n, kinds)),
                        key=lambda n: (n.lineno, n.col_offset, not isinstance(n, (ast.Assign, ast.AugAssign))))

        def move(name, line):
            stale[name] = line
            if name in params:
                moved_params.add(name)

        def consume(name, line, what):
            if name in stale:
                found.append((line, "%s %s, moved at line %d, without normal_update()" % (what, name, stale[name])))

        for node in events:
            if isinstance(node, SCOPES):
                scan(node, "%s.%s" % (path.stem, getattr(node, "name", "<lambda>")))
            elif isinstance(node, (ast.Assign, ast.AugAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for target in targets:
                    owner = _co_target(target, vertices, bmeshes)
                    if owner:
                        move(owner, node.lineno)
                if isinstance(node, ast.Assign) and len(node.targets) == 1 and _name(node.targets[0]):
                    target = _name(node.targets[0])
                    if _is_bmesh_call(node.value, {"new", "from_edit_mesh"}):
                        stale.pop(target, None)
                        if _is_bmesh_call(node.value, {"from_edit_mesh"}) and node.value.args:
                            edit_meshes[ast.unparse(node.value.args[0])] = target
            elif isinstance(node, ast.Return):
                values = node.value.elts if isinstance(node.value, ast.Tuple) else [node.value]
                for value in values:
                    consume(_name(value), node.lineno, "returns")
            elif isinstance(node, ast.Attribute):
                if node.attr == "normal" and isinstance(node.ctx, ast.Load) and _name(node.value) in faces:
                    consume(faces[_name(node.value)], node.lineno, "reads a face normal of")
            else:
                func = node.func
                owner = _name(func.value) if isinstance(func, ast.Attribute) else None
                if owner in bmeshes and func.attr == "normal_update":
                    stale.pop(owner, None)
                elif (isinstance(func, ast.Attribute) and func.attr in REFRESHING_OPS
                      and isinstance(func.value, ast.Attribute) and func.value.attr == "ops"
                      and getattr(func.value.value, "id", None) == "bmesh"
                      and node.args and _name(node.args[0]) in bmeshes):
                    stale.pop(_name(node.args[0]), None)   # BMO_OPTYPE_FLAG_NORMALS_CALC: current on return.
                elif owner in bmeshes and func.attr == "to_mesh":
                    written.add(owner)
                elif owner in bmeshes and func.attr == "transform":
                    move(owner, node.lineno)
                elif (isinstance(func, ast.Attribute) and func.attr == "new" and isinstance(func.value, ast.Attribute)
                      and func.value.attr == "faces" and _name(func.value.value) in bmeshes):
                    move(_name(func.value.value), node.lineno)
                elif owner in bmeshes and func.attr in ("calc_loop_triangles", "calc_volume"):
                    consume(owner, node.lineno, "tessellates")
                elif getattr(func, "attr", None) == "FromBMesh" and node.args:
                    consume(_name(node.args[0]), node.lineno, "tessellates")
                elif _is_bmesh_call(node, {"update_edit_mesh"}) and node.args:
                    triangles = next((k.value for k in node.keywords if k.arg == "loop_triangles"), None)
                    if not (isinstance(triangles, ast.Constant) and triangles.value is False):
                        held = edit_meshes.get(ast.unparse(node.args[0]))
                        if held:
                            consume(held, node.lineno, "tessellates")
        for name in sorted(moved_params):
            if name in stale and name not in written:
                found.append((stale[name], "leaves the caller's bmesh %s moved without normal_update()" % name))

    scan(tree, path.stem)
    return found


class StaleNormals(unittest.TestCase):
    def test_no_moved_bmesh_is_tessellated_or_returned_with_old_normals(self):
        problems = []
        for path in sorted(ADDON.rglob("*.py")):
            for line, message in findings(path, ast.parse(path.read_text(encoding="utf-8"))):
                problems.append("%s:%d %s" % (path.relative_to(ROOT), line, message))
        self.assertEqual(problems, [])

    def test_the_check_sees_each_form(self):
        cases = {
            "def f(obj):\n    bm = bmesh.new()\n    bm.transform(m)\n    return bm\n": 1,
            "def f(obj):\n    bm = bmesh.new()\n    bm.transform(m)\n    bm.normal_update()\n    return bm\n": 0,
            "def f(obj):\n    bm = bmesh.new()\n    bm.transform(m)\n    tree = BVHTree.FromBMesh(bm)\n": 1,
            "def f(obj):\n    bm = bmesh.new()\n    bm.faces.new(vs)\n    bm.calc_loop_triangles()\n": 1,
            "def f(obj):\n    bm = bmesh.new()\n    bmesh.ops.rotate(bm, verts=bm.verts)\n"
            "    bm.calc_loop_triangles()\n": 0,   # The moving ops refresh normals on return.
            "def f(obj):\n    bm = bmesh.new()\n    bm.transform(m)\n    v = bm.calc_volume(signed=True)\n": 1,
            "def f(obj):\n    bm = bmesh.new()\n    bm.transform(m)\n    bmesh.ops.translate(bm, verts=bm.verts)\n"
            "    v = bm.calc_volume()\n": 0,
            "def f(obj):\n    bm = bmesh.new()\n    bm.transform(m)\n    bm.to_mesh(me)\n    bm.free()\n": 0,
            "def f(me):\n    bm = bmesh.from_edit_mesh(me)\n    bm.faces.new(vs)\n    bmesh.update_edit_mesh(me)\n": 1,
            "def f(me):\n    bm = bmesh.from_edit_mesh(me)\n    bm.faces.new(vs)\n"
            "    bmesh.update_edit_mesh(me, loop_triangles=False)\n": 0,
            "def f(obj):\n    obj.data.transform(m)\n    obj.data.calc_loop_triangles()\n": 0,   # A Mesh: not a bmesh.
            "def f(obj):\n    bm = bmesh.new()\n    bm.transform(m)\n    def g():\n        bm = bmesh.new()\n"
            "        return bm\n    return bm\n": 1,   # The outer return only: the nested bmesh is its own.
            "def f(obj):\n    bm = bmesh.new()\n    for v in bm.verts:\n        v.co = m @ v.co\n"
            "    return bm\n": 1,
            "def f(obj):\n    bm = bmesh.new()\n    for v in bm.verts:\n        v.co.z += 1\n"
            "    n = [f.normal for f in bm.faces]\n": 1,
            "def f(obj):\n    bm = bmesh.new()\n    bm.verts[0].co = c\n    bm.normal_update()\n"
            "    n = [f.normal for f in bm.faces]\n": 0,
            "def f(bm):\n    bm.from_mesh(me)\n    bm.transform(m)\n": 1,          # The caller's bmesh, moved.
            "def f(bm):\n    bm.transform(m)\n    bm.to_mesh(me)\n": 0,             # Written to a Mesh.
            "def f(bm):\n    bmesh.ops.rotate(bm, verts=bm.verts)\n    bm.normal_update()\n": 0,
            "def f(obj):\n    bm = bmesh.new()\n    for v in bm.verts[:3]:\n        v.co.x += 1\n"
            "    t = BVHTree.FromBMesh(bm)\n": 1,
        }
        for source, expected in cases.items():
            with self.subTest(source=source):
                self.assertEqual(len(findings(Path("case.py"), ast.parse(source))), expected)

    def test_the_refreshing_ops_are_read_from_blender(self):
        self.assertGreater(len(REFRESHING_OPS), 20, "read too few bmesh.ops definitions to trust")
        self.assertLessEqual({"transform", "rotate", "scale", "translate", "mirror", "reverse_faces"}, REFRESHING_OPS)
        defined = len(re.findall(r"static BMOpDefine \w+ = \{", OPDEFINES.read_text(encoding="utf-8")))
        self.assertLess(len(REFRESHING_OPS), defined, "some ops leave normals as they are: the flag is read per op")

    def test_allowed_entries_are_audited_and_still_needed(self):
        for qualname, reason in ALLOWED.items():
            with self.subTest(allowed=qualname):
                module, function = qualname.split(".", 1)
                self.assertGreater(len(reason), 20, "an allowed entry says why it is correct")
                tree = ast.parse((ADDON / (module + ".py")).read_text(encoding="utf-8"))
                node = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == function)
                self.assertTrue(findings(Path(module + ".py"), ast.parse(ast.unparse(node)), allowed={}),
                                "%s no longer needs its ALLOWED entry" % qualname)

    def test_the_known_sites_are_read(self):
        """The three functions fixed on 2026-12-02 are bmeshes the check follows, so a regression there fails."""
        for module, function in (("collision_fit", "_world_bmesh"), ("character_compose", "_bvh"),
                                 ("script_kit_geometry", "world_volume")):
            with self.subTest(module=module):
                tree = ast.parse((ADDON / (module + ".py")).read_text(encoding="utf-8"))
                node = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == function)
                calls = [n.func.attr for n in ast.walk(node) if isinstance(n, ast.Call)
                         and isinstance(n.func, ast.Attribute)]
                self.assertIn("transform", calls)
                self.assertIn("normal_update", calls)
                stripped = ast.parse(ast.unparse(node).replace("bm.normal_update()", "pass"))
                self.assertTrue(findings(Path(module + ".py"), stripped), "the check would miss %s" % function)


if __name__ == "__main__":
    unittest.main()
