# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""``mesh_transform``: which matrices mirror or are flat, and a scan that keeps every bake of a matrix into mesh
data on ``mesh_transform.bake`` (or on a site that reverses the faces itself, named below with how).

``Mesh.transform``/``BMesh.transform`` keep each face's corner order: a site that baked a mirroring matrix without
reversing the faces left them inside out (collision hulls under a mirrored mesh, a placed character's mirrored GLB
parts: 2.2.0 final audit), and one that inverted a flat matrix raised a bare ``ValueError``. The bake itself runs in a
real Blender in ``test_blender_mirrored_bakes``. No Blender needed here.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import math
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(ADDON.parent))
from angelo_agent import mesh_transform  # noqa: E402


def diagonal(x, y, z):
    return [[x, 0, 0, 0], [0, y, 0, 0], [0, 0, z, 0], [0, 0, 0, 1]]


def turned(angle, scale):
    c, s = math.cos(angle), math.sin(angle)
    x, y, z = scale
    return [[c * x, -s * y, 0, 3], [s * x, c * y, 0, -2], [0, 0, z, 1], [0, 0, 0, 1]]


class Part:
    """An object's scale channels, parent and world matrix, as ``mesh_transform.collapsed`` reads them. Its world
    matrix composes the chain's scales unless given (a constraint's basis)."""
    def __init__(self, scale=(1.0, 1.0, 1.0), delta_scale=(1.0, 1.0, 1.0), parent=None, matrix_world=None):
        self.scale, self.delta_scale, self.parent = scale, delta_scale, parent
        above = parent.matrix_world if parent is not None else diagonal(1, 1, 1)
        own = [a * b for a, b in zip(scale, delta_scale)]
        self.matrix_world = matrix_world or [[above[r][c] * (own[c] if c < 3 else 1.0) for c in range(4)]
                                             for r in range(4)]


class Classification(unittest.TestCase):
    def test_mirrors_is_an_odd_number_of_flipped_axes(self):
        for matrix, mirrors in ((diagonal(1, 1, 1), False), (diagonal(-1, 1, 1), True), (diagonal(1, -1, 1), True),
                                (diagonal(-1, -1, -1), True), (diagonal(-1, -1, 1), False),
                                (turned(0.6, (1.2, -0.8, 1.0)), True), (turned(2.1, (0.3, 0.3, 4.0)), False),
                                (turned(0.785, (-1.0, 2 ** -22, 1.0)), True)):   # Thin and mirrored: still a side.
            with self.subTest(matrix=matrix):
                self.assertEqual(mesh_transform.mirrors(matrix), mirrors)

    def test_a_boolean_operand_is_refused_only_when_collapsed(self):
        """W-25 sweep reviews: mesh_boolean's fixed 1e-12 determinant cutoff let a cutter under a zero-scale parent
        through when its own matrix cleared the cutoff (rounding residue then chose its winding), and a cutoff on
        degenerate() refused thin, full-rank operands. A collapsed operand (mesh_transform.collapsed) is a
        VALIDATION refusal before its mesh is read; a thin one is kept."""
        import importlib
        from types import SimpleNamespace
        from unittest import mock
        from angelo_agent.refusal_codes import RefusalError, refusal_code

        class M(list):   # A 4x4 matrix as the kernel uses one: rows, @, copy.
            def __matmul__(self, other):
                return M([[sum(self[r][k] * other[k][c] for k in range(4)) for c in range(4)] for r in range(4)])

            def copy(self):
                return M([list(row) for row in self])

            def determinant(self):
                return mesh_transform.determinant(self)
        package = sys.modules["angelo_agent"]
        before = set(vars(package))
        self.addCleanup(lambda: [delattr(package, name) for name in set(vars(package)) - before])
        stand_ins = {"bpy": SimpleNamespace(types=SimpleNamespace(), data=SimpleNamespace(), context=SimpleNamespace(),
                                            ops=SimpleNamespace()),
                     "bmesh": SimpleNamespace(), "mathutils": SimpleNamespace(Vector=tuple, Matrix=tuple)}
        with mock.patch.dict(sys.modules, stand_ins):
            sys.modules.pop("angelo_agent.action_boolean_ops", None)
            ops = importlib.import_module("angelo_agent.action_boolean_ops")
            sys.modules.pop("angelo_agent.action_boolean_ops", None)
        identity = M(diagonal(1, 1, 1))

        def refusal(call):
            with self.assertRaises(RefusalError) as caught:
                call()
            self.assertEqual(refusal_code(caught.exception), "VALIDATION")
            return str(caught.exception)
        # A zero-scale parent; the cutter's own matrix clears the old cutoff (det 1e-6): refused before its mesh.
        flat = Part(parent=Part(scale=(1.0, 0.0, 1.0)), matrix_world=M(turned(0.3, (1.0, 1e-6, 1.0))))
        flat.data = None   # Never read: the refusal comes first.
        self.assertGreater(abs(mesh_transform.determinant(flat.matrix_world)), 1e-12)
        self.assertIn("collapsed", refusal(lambda: ops._prepare_local_cutter(flat, identity, [], None)))
        # A thin cutter, full rank: past the transform checks (its mesh is read next: here it has none).
        thin = Part(scale=(1.0, 2 ** -22, 1.0), matrix_world=M(diagonal(1.0, 2 ** -22, 1.0)))
        thin.data = None
        self.assertIn("evaluated to no mesh", refusal(lambda: ops._prepare_local_cutter(thin, identity, [], None)))
        # The target: a thin one has its inverse; a collapsed one is refused.
        target = Part(scale=(1.0, 2 ** -22, 1.0), matrix_world=M(diagonal(1.0, 2 ** -22, 1.0)))
        self.assertAlmostEqual(ops._target_inverse(target)[1][1], 2.0 ** 22)
        self.assertIn("collapsed", refusal(lambda: ops._target_inverse(Part(parent=Part(scale=(0.0, 1.0, 1.0))))))

    def test_collapsed_is_a_zero_scale_on_the_object_or_a_parent(self):
        self.assertFalse(mesh_transform.collapsed(Part(parent=Part(scale=(1.0, 1e-9, 1.0)))))   # Thin, not zero.
        self.assertFalse(mesh_transform.collapsed(Part(scale=(-1.0, 2 ** -22, 1.0))))
        for part in (Part(scale=(1.0, 0.0, 1.0)), Part(delta_scale=(0.0, 1.0, 1.0)),
                     Part(parent=Part(parent=Part(scale=(1.0, 1.0, -0.0))))):
            with self.subTest(part=vars(part)):
                self.assertTrue(mesh_transform.collapsed(part))
        # A bone parent is judged by the basis it gives: a pose bone's zero scale inherited collapses it; Rest
        # Position, or a bone that does not inherit its parent's scale, gives a full one.
        attachment = Part(parent=Part(), matrix_world=diagonal(1, 0, 1))
        attachment.parent_type = "BONE"
        self.assertTrue(mesh_transform.collapsed(attachment))
        attachment.matrix_world = diagonal(1, 1, 1)
        self.assertFalse(mesh_transform.collapsed(attachment))
        # Through plain parenting a zero always collapses, whatever scales compensate it (1024 and 2**-10).
        self.assertTrue(mesh_transform.collapsed(Part(scale=(2 ** -10, 1.0, 2 ** -10),
                                                      parent=Part(scale=(1024.0, 0.0, 1024.0)),
                                                      matrix_world=turned(0.5, (1.0, 2 ** -15, 1.0)))))
        # A constraint (or a vertex parent) can replace the basis: a full one is not collapsed, a copied flat one is.
        constrained = Part(scale=(1.0, 0.0, 1.0), matrix_world=diagonal(1, 1, 1))
        constrained.constraints = [type("Constraint", (), {"mute": False, "influence": 1.0})()]
        self.assertFalse(mesh_transform.collapsed(constrained))
        copier = Part(matrix_world=diagonal(1, 0, 1))
        copier.constraints = constrained.constraints
        self.assertTrue(mesh_transform.collapsed(copier))
        vertex_child = Part(parent=Part(scale=(1.0, 0.0, 1.0)), matrix_world=diagonal(1, 1, 1))
        vertex_child.parent_type = "VERTEX"
        self.assertFalse(mesh_transform.collapsed(vertex_child))

    def test_an_inverse_is_used_whenever_its_determinant_is_finite_and_not_zero(self):
        # Usable: millimetres, very uneven square axes, thin bases turned (nearly parallel axes in the inverse).
        for matrix in (diagonal(1e-3, 1e-3, 1e-3), diagonal(1e-4, 1, 1e4), diagonal(1e6, 1e-12, 1e6),
                       turned(0.785, (1.0, 2 ** -22, 1.0)), turned(0.785, (-1000.0, 0.00025, 1000.0))):
            with self.subTest(matrix=matrix):
                found = mesh_transform.inverse(matrix)
                self.assertEqual(mesh_transform.mirrors(found), mesh_transform.mirrors(matrix))
        # None: a zero scale, axes on one line, a value that is no number.
        for matrix in (diagonal(1, 0, 1), diagonal(0, 0, 0), [[1, 1, 0, 0], [2, 2, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]],
                       diagonal(float("nan"), 1, 1), diagonal(float("inf"), 1, 1)):
            with self.subTest(matrix=matrix):
                with self.assertRaises(mesh_transform.SingularTransform):
                    mesh_transform.inverse(matrix)

    def test_no_share_alone_decides_flatness(self):
        # Round 7 of the 2.2.0 review: any numeric line was crossed both ways (a usable 2**-22 basis below it, a
        # zero scale's rounding residue above it), so a collapse needs an authored zero, and an inverse is used
        # whenever its determinant is finite and not zero and its own entries are finite.
        self.assertFalse(hasattr(mesh_transform, "singular") or hasattr(mesh_transform, "FLAT_SHARE"))
        self.assertFalse(mesh_transform.collapsed(Part(matrix_world=turned(0.785, (1.0, 2 ** -22, 1.0)))))

    def test_triangles_read_in_a_mirroring_space_are_wound_as_drawn(self):
        import numpy as np
        tris = np.array([[0, 1, 2], [2, 3, 0]])
        self.assertEqual(mesh_transform.wound(tris, diagonal(-1, 1, 1)).tolist(), [[0, 2, 1], [2, 0, 3]])
        self.assertEqual(mesh_transform.wound(tris, diagonal(-1, -1, 1)).tolist(), tris.tolist())   # A turn.
        self.assertEqual(mesh_transform.wound(tris, diagonal(-1, 1, 1), flat=True).tolist(), tris.tolist())

    def test_array_readers_of_mirrorable_spaces_wind_their_triangles(self):
        # Numpy-applied matrices the bake scan cannot see: the hand skin's armature-space triangles. (The bake
        # cage's world triangles stay as on 6434e7ca097: open, two-sided sources need their own handling, 2.3.0.)
        for name, needle in (("rig_read.py", "mesh_transform.wound(tris.reshape(-1, 3), to_armature,"),):
            with self.subTest(name=name):
                self.assertIn(needle, (ADDON / name).read_text(encoding="utf-8"))

    def test_a_refusal_is_a_value_error_callers_already_catch(self):
        self.assertTrue(issubclass(mesh_transform.SingularTransform, ValueError))


# Sites that bake a matrix without ``mesh_transform.bake``, and why the faces still face out there.
OWN_REVERSAL = {
    ("action_mesh.py", "_pattern_radial"):
        "pattern_radial's copies turn rigidly: world_inv @ T @ R @ T^-1 @ world has R's determinant (+1) whatever "
        "world's scale, so it never mirrors; it moves copied vertices, not a whole mesh the helper bakes",
    ("collision_fit.py", "_world_bmesh"):
        "its winding is never read (voxel ray parity, sampled points): reversing would change a warped face's "
        "tessellation and the decomposition; the hulls it writes are baked with mesh_transform.bake",
    ("character_compose.py", "_bvh"):
        "a covering tree read for hit or miss only (_mask_hidden); its parts are already baked to identity",
    ("script_kit_geometry.py", "world_volume"):
        "measures only: it turns the volume's sign for a mirroring matrix instead of reversing the faces, which would "
        "split a warped face on the other diagonal",
    ("action_object_management.py", "apply_transform"):
        "transform_bake.bake returns whether the matrix mirrors (the faces are then flipped) and refuses a singular "
        "basis where it needs an inverse; a flat scale applied alone flattens, as Blender's Apply does",
    ("detail_insert.py", "_prepare_part"):
        "reverses the faces after each of its two bakes when that matrix's determinant is negative",
    ("skeleton_check.py", "check"): "a rule check's transform step, not a matrix",
}


def bakes(source):
    """``(function, line, call)`` for each direct ``.transform(matrix, ...)`` or ``bmesh.ops.transform(matrix=...)``
    in ``source`` whose matrix is not a plain translation (which can neither mirror nor flatten). Not seen: a call
    through another name, or a matrix applied to coordinates with numpy and written back (decal.py does that, and
    reverses the corners itself; test_blender_mirrored_bakes covers it)."""
    tree = ast.parse(source)
    owner = {}
    for function in ast.walk(tree):
        if isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for node in ast.walk(function):
                owner.setdefault(id(node), function.name)
    found = []
    for call in ast.walk(tree):
        if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute) and call.func.attr == "transform"):
            continue
        matrix = call.args[0] if call.args else next((k.value for k in call.keywords if k.arg == "matrix"), None)
        if matrix is None:
            continue
        if (isinstance(matrix, ast.Call) and isinstance(matrix.func, ast.Attribute)
                and matrix.func.attr == "Translation"):
            continue
        found.append((owner.get(id(call)), call.lineno, ast.unparse(call)))
    return found


class EveryBakeKeepsFacesOut(unittest.TestCase):
    def test_the_scan_finds_each_spelling_of_a_bake_and_skips_a_translation(self):
        sample = '''
def a(obj, bm, mesh, part):
    bm.transform(obj.matrix_world)
    mesh.transform(obj.matrix_world.inverted(), shape_keys=True)
    bmesh.ops.transform(bm, matrix=obj.matrix_world, verts=bm.verts)
    part.transform (world)
def fine(mesh, centre):
    mesh.transform(Matrix.Translation(-centre), shape_keys=True)
    mesh.update()
'''
        self.assertEqual([(function, line) for function, line, _call in bakes(sample)],
                         [("a", 3), ("a", 4), ("a", 5), ("a", 6)])

    def test_every_bake_goes_through_the_helper_or_reverses_the_faces_itself(self):
        offenders, used = [], set()
        for path in sorted(ADDON.rglob("*.py")):
            text = path.read_text(encoding="utf-8")
            if path.name == "mesh_transform.py" or "transform" not in text:
                continue
            for function, line, call in bakes(text):
                key = (path.relative_to(ADDON).as_posix(), function)
                if key in OWN_REVERSAL:
                    used.add(key)
                else:
                    offenders.append("%s:%d %s" % (key[0], line, call))
        self.assertEqual(offenders, [], "bake a matrix into mesh data with mesh_transform.bake: it reverses the "
                                        "faces when the matrix mirrors (and keeps them for a collapsed object)")
        self.assertEqual(sorted(set(OWN_REVERSAL) - used), [], "an exemption for a site that no longer bakes")


if __name__ == "__main__":
    unittest.main()
