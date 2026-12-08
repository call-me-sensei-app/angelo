# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Rig from Markers on the inputs people have, no Blender (the break-it of cbf0cb68986; doc/angelo/rigging.rst):

* **Refused first** (``rig_auto_skin.refusal_code``): not a mesh, linked or overridden, shared mesh data, any Armature
  modifier (with or without a rig), an armature parent, a parent scaled unevenly or sheared (the rig goes under it and
  would shear); a plain parent (an empty, turned or scaled evenly) is kept, never refused (M1, M4, N8).
* **The stand-in's voxel** is the character's height over ``PROXY_VOXELS`` in world units whatever the object's scale
  (0.01, 1, 100), never more than ``PROXY_CAP`` voxels along an axis (M3).
* **Standing only** (S1): every shape of ``rig_auto_shapes`` stands; each lying along Y (a Y-up import) is refused
  by ``Body.lying``; a four-legged body opens with every marker to check (``Body.upright_doubt``).
* **Cost** (M6): ``Body`` measures at most ``VERTEX_CAP`` of the mesh's vertices plus its samples, keeping the
  outermost ones, so a 1M-vertex mesh is measured on as many points as a 40k one.
* **Every refusal is said** (M4): each code ``rig_auto``, ``rig_auto_skin`` and the modal raise has its own translated
  message, never the fallback; a failed built-in step names the step.
* **The modal ends with its file or view** (M5, source-level as bpy is a stand-in here): it has ``cancel``, a
  ``load_pre`` handler clears its session, and a closed view ends it instead of passing every event through.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import re
import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(HERE))
from angelo_agent import rig_auto_body  # noqa: E402
import rig_auto_shapes  # noqa: E402

rig_auto_skin = RigError = explain = None
_before, _modules = set(), None


def setUpModule():
    """``rig_auto_skin`` and ``rig_edit`` imported over a plain stand-in ``bpy`` (a module with nothing in it, so
    ``ui_text`` still finds no translations and says English); the stand-in and every module imported meanwhile go
    after (the host suite runs in one process)."""
    global rig_auto_skin, RigError, explain, _before, _modules
    _before = set(sys.modules)
    _modules = mock.patch.dict(sys.modules, {"bpy": types.ModuleType("bpy")})
    _modules.start()
    from angelo_agent import rig_auto_skin as skin
    from angelo_agent.rig_edit import RigError as error, explain as said
    rig_auto_skin, RigError, explain = skin, error, said


def tearDownModule():
    added = [name for name in sys.modules if name not in _before and name.startswith("angelo_agent.")]
    _modules.stop()
    package = sys.modules.get("angelo_agent")
    for name in added:
        if package is not None and name.count(".") == 1:
            package.__dict__.pop(name.split(".", 1)[1], None)


def _mesh(**changes):
    data = SimpleNamespace(library=None, override_library=None, users=1, use_fake_user=False, name="BodyMesh")
    obj = SimpleNamespace(type='MESH', library=None, override_library=None, data=data, modifiers=[], parent=None,
                          name="Body")
    for key, value in changes.items():
        target = data if key.startswith("data_") else obj
        setattr(target, key[5:] if key.startswith("data_") else key, value)
    return obj


def _parent(matrix):
    return SimpleNamespace(type='EMPTY', name="Root", matrix_world=matrix)


class Refusals(unittest.TestCase):
    def test_each_class_is_refused_by_name_and_a_plain_parent_is_not(self):
        armature = SimpleNamespace(type='ARMATURE', name="Someone")
        cases = {
            "no_mesh": [None, SimpleNamespace(type='CURVE')],
            "not_editable": [_mesh(library="lib.blend"), _mesh(override_library=object()),
                             _mesh(data_library="lib.blend")],
            "shared_mesh": [_mesh(data_users=2)],
            "already_rigged": [_mesh(modifiers=[SimpleNamespace(type='ARMATURE', object=None)]),
                               _mesh(modifiers=[SimpleNamespace(type='ARMATURE', object=armature)])],
            "parented_to_armature": [_mesh(parent=armature)],
            "parent_scaled": [_mesh(parent=_parent(np.diag([1.0, 1.0, 2.0, 1.0]))),
                              _mesh(parent=_parent([[1, 0.5, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]])),
                              _mesh(parent=_parent(np.diag([1.0, 1.0, 0.0, 1.0])))],
        }
        for code, objects in cases.items():
            for obj in objects:
                with self.subTest(code=code):
                    self.assertEqual(rig_auto_skin.refusal_code(obj).args[0], code)
        turned = np.eye(4)
        turned[:3, :3] = [[0.0, -2.0, 0.0], [2.0, 0.0, 0.0], [0.0, 0.0, 2.0]]   # turned and scaled evenly: kept
        for obj in (_mesh(), _mesh(parent=_parent(np.eye(4))), _mesh(parent=_parent(turned)),
                    _mesh(data_users=2, data_use_fake_user=True)):
            self.assertIsNone(rig_auto_skin.refusal_code(obj))


class VoxelSize(unittest.TestCase):
    def test_the_voxel_is_the_same_share_of_the_character_at_any_object_scale(self):
        for data_scale in (100.0, 1.0, 0.01):   # centimetres at 0.01, metres, a hundredth at 100
            matrix = np.diag([1.0 / data_scale] * 3 + [1.0])
            low, high = np.zeros(3), np.array([0.5, 0.3, 1.8]) * data_scale
            voxel = rig_auto_skin.voxel_size(1.8, matrix, low, high)
            with self.subTest(scale=1.0 / data_scale):
                self.assertAlmostEqual(high[2] / voxel, rig_auto_skin.PROXY_VOXELS, places=6)

    def test_a_squashed_object_never_gets_more_than_the_cap_along_an_axis(self):
        matrix = np.diag([1.0, 1.0, 0.001, 1.0])
        low, high = np.zeros(3), np.array([0.5, 0.3, 1800.0])
        voxel = rig_auto_skin.voxel_size(1.8, matrix, low, high)
        self.assertLessEqual(float(max(high - low)) / voxel, rig_auto_skin.PROXY_CAP + 1e-6)


def _turned(vertices, axis):
    c, s = 0.0, 1.0
    turn = np.array([[1, 0, 0], [0, c, -s], [0, s, c]]) if axis == "X" else np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])
    return vertices @ turn.T


def _quadruped():
    parts = [rig_auto_shapes.tube([0, -0.6, 0.8], [0, 0.6, 0.8], 0.25, 0.25)]
    parts += [rig_auto_shapes.tube([x, y, 0.8], [x, y, 0.0], 0.06, 0.05) for x in (-0.2, 0.2) for y in (-0.5, 0.5)]
    parts.append(rig_auto_shapes.ellipsoid([0, -0.8, 1.1], [0.12, 0.2, 0.12]))
    vertices, triangles, offset = [], [], 0
    for v, t in parts:
        vertices.append(v)
        triangles.append(t + offset)
        offset += len(v)
    return np.concatenate(vertices), np.concatenate(triangles)


class Standing(unittest.TestCase):
    SHAPES = {**rig_auto_shapes.DEVELOPMENT, **rig_auto_shapes.SEEN, **rig_auto_shapes.HELD_OUT}

    def test_every_standing_shape_stands(self):
        for name, shape in self.SHAPES.items():
            vertices, triangles, _ = rig_auto_shapes.build(shape)
            with self.subTest(shape=name):
                self.assertIsNone(rig_auto_body.Body(vertices, triangles).lying())

    def test_a_y_up_import_lying_along_y_is_refused(self):
        for name, shape in self.SHAPES.items():
            vertices, triangles, _ = rig_auto_shapes.build(shape)
            if shape["face"] not in ("-Y", "+Y"):
                continue   # Turned about X it lies on its side (documented: its extents are a standing body's).
            with self.subTest(shape=name):
                self.assertIsNotNone(rig_auto_body.Body(_turned(vertices, "X"), triangles).lying())

    def test_a_four_legged_body_opens_with_every_marker_to_check(self):
        """Longer than tall on four legs: not refused (only a lying body is), but no marker is vouched for."""
        body = rig_auto_body.Body(*_quadruped())
        self.assertIsNone(body.lying())
        self.assertIsNotNone(body.upright_doubt())
        self.assertFalse(body.two_legs())


class Cost(unittest.TestCase):
    def test_a_dense_mesh_is_measured_on_a_bounded_number_of_points_keeping_its_extremes(self):
        rng = np.random.default_rng(3)
        dense = rng.normal(size=(1_000_000, 3))
        kept = rig_auto_body.some_vertices(dense)
        self.assertLessEqual(len(kept), rig_auto_body.VERTEX_CAP)
        np.testing.assert_array_equal(kept.max(axis=0), dense.max(axis=0))
        np.testing.assert_array_equal(kept.min(axis=0), dense.min(axis=0))
        np.testing.assert_array_equal(kept, rig_auto_body.some_vertices(dense))   # The same mesh, the same points.
        small = dense[:1000]
        self.assertIs(rig_auto_body.some_vertices(small), small)


class FarOff(unittest.TestCase):
    def test_a_point_far_off_the_character_is_named_and_one_on_it_is_not(self):
        from angelo_agent import rig_auto_review
        vertices, triangles, joints = rig_auto_shapes.build(rig_auto_shapes.SEEN["broad_a20"])
        body = rig_auto_body.Body(vertices, triangles)
        given = {"WRIST_L": np.asarray(joints["WRIST_L"], float), "KNEE_R": np.array([0.0, 0.0, 180.0]),
                 "ELBOW_L": np.array([1e6, -1e6, 3.0])}
        self.assertEqual(rig_auto_review.far_off(given, body), ["ELBOW_L", "KNEE_R"])


RAISED = re.compile(r'RigError\("([a-z_]+)"')


class Said(unittest.TestCase):
    def test_every_code_raised_has_its_own_message(self):
        fallback = explain(RigError("~"))
        codes = set()
        for name in ("rig_auto.py", "rig_auto_skin.py", "rig_auto_markers.py", "rigging_ops.py"):
            codes |= set(RAISED.findall((ADDON / name).read_text(encoding="utf-8")))
        self.assertTrue({"not_editable", "shared_mesh", "parented_to_armature", "parent_scaled", "moved",
                         "not_standing", "mesh_gone", "step_failed"} <= codes, codes)
        for code in sorted(codes):
            with self.subTest(code=code):
                self.assertNotEqual(explain(RigError(code, "x", "y")), fallback)

    def test_a_failed_step_is_named(self):
        for step in rig_auto_skin.STEPS:
            with self.subTest(step=step):
                said = explain(RigError("step_failed", step, "Modifier cannot be applied"))
                self.assertIn(rig_auto_skin.STEPS[step], said)
                self.assertIn("Modifier cannot be applied", said)


def _class(tree, name):
    return next(n for n in ast.walk(tree) if isinstance(n, ast.ClassDef) and n.name == name)


class ModalLife(unittest.TestCase):
    TREE = ast.parse((ADDON / "rig_auto_markers.py").read_text(encoding="utf-8"))

    def test_cancel_ends_the_session(self):
        cls = _class(self.TREE, "ANGELO_OT_auto_rig_markers")
        cancel = next((f for f in cls.body if isinstance(f, ast.FunctionDef) and f.name == "cancel"), None)
        self.assertIsNotNone(cancel)
        self.assertIn("_end", {n.func.id for n in ast.walk(cancel) if isinstance(n, ast.Call)
                               and isinstance(n.func, ast.Name)})

    def test_a_file_load_clears_the_session(self):
        source = (ADDON / "rig_auto_markers.py").read_text(encoding="utf-8")
        self.assertIn("bpy.app.handlers.load_pre.append(_forget)", source)
        self.assertIn("bpy.app.handlers.load_pre.remove(_forget)", source)
        forget = next(n for n in ast.walk(self.TREE) if isinstance(n, ast.FunctionDef) and n.name == "_forget")
        self.assertIn("_session", {t.id for n in ast.walk(forget) if isinstance(n, ast.Assign) for t in n.targets
                                   if isinstance(t, ast.Name)})

    def test_a_closed_view_ends_the_modal(self):
        cls = _class(self.TREE, "ANGELO_OT_auto_rig_markers")
        modal = next(f for f in cls.body if isinstance(f, ast.FunctionDef) and f.name == "modal")
        for node in ast.walk(modal):
            if isinstance(node, ast.If) and "region is None" in ast.unparse(node.test):
                body = ast.unparse(ast.Module(body=node.body, type_ignores=[]))
                self.assertIn("_end(context)", body)
                self.assertIn("CANCELLED", body)
                return
        self.fail("no branch for a closed view")

    def test_the_markers_modal_is_never_its_own_f3_entry(self):
        cls = _class(self.TREE, "ANGELO_OT_auto_rig_markers")
        options = next(n for n in cls.body if isinstance(n, ast.Assign) and n.targets[0].id == "bl_options")
        self.assertIn("INTERNAL", ast.literal_eval(options.value))


if __name__ == "__main__":
    unittest.main()
