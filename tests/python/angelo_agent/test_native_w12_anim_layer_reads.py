# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Regression & held-out tests for W-12 multi-layer Animation Layer reads in Waves 1-4 code.

Dependency-free (zero NumPy or Blender requirement on stock Python 3). Covers:
1. ``action_recipes.scale_facts`` (bevel-and-shade ``apply_scale`` guard, short-circuiting scan)
2. ``motion_world`` (``_curves``, ``_object_moves``, ``unbounded``, ``_animated_paths``, ``takes_over``, ``of``,
   empty F-Curve exclusion, replacement policy, per-axis 100% REPLACE resolution, pure-Python 3x3 spectral norm)
3. ``motion_layers``, ``motion_workspace``, ``motion_revision``, ``motion_between_card`` (shared playback eligibility
   across admission, starting snapshot, animated-path checks, and preserved stored-curve fingerprinting)
4. ``validation_reader.ValidationReader.curves`` & ``validation_checks`` ``animation`` predicate (empty/muted curve
   filtering, pre-iteration 96-curve budget, and early stop on a second contributing layer)
5. ``motion_control_rig.modes_change`` known-limit documentation (dormant layered switch evaluator removed)
"""

import suite_isolation  # noqa: F401  First: no real provider login in host tests (provider_isolation.py).

import ast
import math
import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from angelo_agent import (  # noqa: E402
    action_recipes,
    anim_channels,
    motion_layers,
    validation_checks,
    validation_reader,
)


class _FakeSlot:
    def __init__(self, identifier, handle, name_display, target_id_type="OBJECT"):
        self.identifier = identifier
        self.handle = handle
        self.name_display = name_display
        self.target_id_type = target_id_type


SLOT_A = _FakeSlot("OBArmatureA", 1, "ArmatureA")
SLOT_B = _FakeSlot("OBArmatureB", 2, "ArmatureB")


class _FakeCo:
    def __init__(self, x, y):
        self.x = float(x)
        self.y = float(y)

    def __iter__(self):
        yield self.x
        yield self.y

    def __getitem__(self, idx):
        return (self.x, self.y)[idx]

    def __len__(self):
        return 2


class _FakeKeyframes(list):
    def add(self, count):
        for _ in range(count):
            self.append(NS(co=_FakeCo(0.0, 0.0)))

    def foreach_set(self, attr, flat):
        assert attr == "co"
        for i in range(0, len(flat), 2):
            idx = i // 2
            self[idx].co = _FakeCo(flat[i], flat[i + 1])

    def insert(self, frame, value, options=None):
        pt = NS(co=_FakeCo(frame, value))
        self.append(pt)
        return pt

    def sort(self):
        super().sort(key=lambda p: p.co.x)

    def deduplicate(self):
        out = []
        for pt in self:
            if out and abs(out[-1].co.x - pt.co.x) < 1e-6:
                out[-1] = pt
            else:
                out.append(pt)
        self[:] = out

    def handles_recalc(self):
        pass


class _FakeFCurve:
    def __init__(self, data_path, array_index=0, points=(), *, mute=False, lock=False, modifiers=(),
                 sampled_points=(), is_valid=True, is_empty=None, evaluator=None):
        self.data_path = data_path
        self.array_index = array_index
        self.keyframe_points = _FakeKeyframes(NS(co=_FakeCo(f, v)) for f, v in points)
        self.mute = mute
        self.lock = lock
        self.modifiers = list(modifiers)
        self.sampled_points = list(sampled_points)
        self.is_valid = is_valid
        self.is_empty = (not self.keyframe_points and not self.modifiers and not self.sampled_points and evaluator is None) if is_empty is None else bool(is_empty)
        self.group = None
        self._evaluator = evaluator

    def evaluate(self, frame):
        if self._evaluator is not None:
            return float(self._evaluator(frame))
        if not self.keyframe_points:
            return 0.0
        pts = sorted(self.keyframe_points, key=lambda p: p.co.x)
        if frame <= pts[0].co.x:
            return float(pts[0].co.y)
        if frame >= pts[-1].co.x:
            return float(pts[-1].co.y)
        for a, b in zip(pts, pts[1:]):
            if a.co.x <= frame <= b.co.x:
                span = b.co.x - a.co.x
                t = (frame - a.co.x) / span if span else 0.0
                return float(a.co.y + (b.co.y - a.co.y) * t)
        return float(pts[-1].co.y)

    def update(self):
        pass


class _CountingFCurves:
    """RNA-like collection that counts iterations without being materialized via ``list()``."""

    def __init__(self, items):
        self._items = list(items)
        self.iterated = 0

    def __len__(self):
        return len(self._items)

    def __iter__(self):
        for item in self._items:
            self.iterated += 1
            yield item


class _FakeFCurves(list):
    def find(self, data_path, index=0):
        for curve in self:
            if curve.data_path == data_path and curve.array_index == index:
                return curve
        return None

    def new(self, data_path, index=0):
        curve = _FakeFCurve(data_path, index)
        self.append(curve)
        return curve


class _FakeGroups(dict):
    def new(self, name):
        g = NS(name=name)
        self[name] = g
        return g


class _FakeBag:
    def __init__(self, curves=()):
        self.fcurves = curves if isinstance(curves, _CountingFCurves) else _FakeFCurves(curves)
        self.groups = _FakeGroups()


class _FakeStrip:
    def __init__(self, bags_by_slot=None, strip_type="KEYFRAME"):
        self.type = strip_type
        self._bags = dict(bags_by_slot or {})

    def channelbag(self, slot, ensure=False):
        bag = self._bags.get(slot)
        if bag is None and ensure and slot is not None:
            bag = _FakeBag()
            self._bags[slot] = bag
        return bag

    @property
    def channelbags(self):
        return list(self._bags.values())


class _FakeStrips(list):
    def new(self, type="KEYFRAME"):
        s = _FakeStrip(strip_type=type)
        self.append(s)
        return s


class _LayerWrapper:
    """Mimics Blender handing out a fresh wrapper on every ActionLayer access."""

    def __init__(self, inner):
        object.__setattr__(self, "_inner", inner)

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def __setattr__(self, name, value):
        setattr(self._inner, name, value)

    def __eq__(self, other):
        return isinstance(other, _LayerWrapper) and other._inner is self._inner

    def as_pointer(self):
        return id(self._inner)


class _FakeLayers(list):
    def __init__(self, layers, active_index=-1):
        super().__init__(layers)
        self._active_index = active_index if active_index >= 0 else (len(layers) - 1 if layers else -1)

    @property
    def active(self):
        if 0 <= self._active_index < len(self):
            return _LayerWrapper(list.__getitem__(self, self._active_index))
        return None

    def __iter__(self):
        return (_LayerWrapper(layer) for layer in list.__iter__(self))

    def __getitem__(self, index):
        found = list.__getitem__(self, index)
        return [_LayerWrapper(layer) for layer in found] if isinstance(index, slice) else _LayerWrapper(found)

    def new(self, name):
        layer = _make_layer(name)
        self.append(layer)
        self._active_index = len(self) - 1
        return _LayerWrapper(layer)


def _make_layer(name, slot_curves=None, *, mix_mode="OFFSET", influence=1.0, mute=False, solo=False,
                strips=None):
    if strips is None:
        if slot_curves is None:
            strips = _FakeStrips([_FakeStrip({})])
        else:
            bags = {slot: _FakeBag(curves) for slot, curves in slot_curves.items()}
            strips = _FakeStrips([_FakeStrip(bags)])
    return NS(name=name, strips=strips, mix_mode=mix_mode, influence=influence, mute=mute, solo=solo)


def _make_action(layers, *, active_index=-1, name="TestAction", slots=()):
    return NS(
        name=name,
        layers=_FakeLayers(layers, active_index=active_index),
        slots=list(slots),
        library=None,
        override_library=None,
    )


class _FakeMatrix:
    """Dependency-free 3x3 / 4x4 matrix stand-in (zero NumPy required)."""

    def __init__(self, rows=None):
        if rows is None:
            self._m = [[1.0 if i == j else 0.0 for j in range(4)] for i in range(4)]
        else:
            self._m = [[float(v) for v in r] for r in rows]

    def to_3x3(self):
        return _FakeMatrix([row[:3] for row in self._m[:3]])

    def __iter__(self):
        return (list(row) for row in self._m)

    def __matmul__(self, other):
        if hasattr(other, "_v"):
            vec = other._v
            return _FakeVector([sum(a * b for a, b in zip(row, vec)) for row in self._m])
        other_rows = [list(r) for r in other]
        cols = len(other_rows[0])
        return _FakeMatrix([
            [sum(a * other_rows[k][j] for k, a in enumerate(row)) for j in range(cols)]
            for row in self._m
        ])


class _FakeVector:
    def __init__(self, values):
        self._v = [float(v) for v in values]

    @property
    def length(self):
        return math.sqrt(sum(v * v for v in self._v))


def _fake_blender_modules():
    """Minimal dependency-free ``bpy`` and ``mathutils`` stand-ins for importing Blender-bound modules."""
    bpy = types.ModuleType("bpy")
    bpy_types = types.ModuleType("bpy.types")
    bpy_types.Object = object
    bpy_types.Armature = object
    bpy_types.Operator = object
    bpy.types = bpy_types
    bpy.props = types.ModuleType("bpy.props")
    bpy.utils = NS(escape_identifier=lambda s: str(s).replace("\\", "\\\\").replace('"', '\\"'))
    bpy.data = NS(objects=[], actions=NS(new=lambda name: _make_action([], name=name)))
    bpy.app = NS(
        handlers=NS(persistent=lambda fn: fn, undo_post=[], redo_post=[], load_post=[]),
        timers=NS(is_registered=lambda fn: False, register=lambda *a, **k: None),
    )
    mathutils = types.ModuleType("mathutils")
    mathutils.Matrix = _FakeMatrix
    mathutils.Euler = type("_FakeEuler", (), {})
    mathutils.Quaternion = type("_FakeQuaternion", (), {})
    mathutils.Vector = _FakeVector
    return {"bpy": bpy, "bpy.types": bpy_types, "mathutils": mathutils}


import addon_stand_in_import  # noqa: E402

_stand_ins = _fake_blender_modules()
(
    _hand_grab_keys,
    _job_motion,
    _job_motion_apply,
    _job_motion_between,
    _motion_between_card,
    _motion_card,
    _motion_conditions,
    _motion_revision,
    _motion_workspace,
    _motion_world,
) = addon_stand_in_import.import_against_stand_ins(
    _stand_ins["bpy"],
    (
        "hand_grab_keys",
        "job_motion",
        "job_motion_apply",
        "job_motion_between",
        "motion_between_card",
        "motion_card",
        "motion_conditions",
        "motion_revision",
        "motion_workspace",
        "motion_world",
    ),
    extra_modules={"mathutils": _stand_ins["mathutils"]},
)


class DependencyFreeHostTestTests(unittest.TestCase):
    """MUST 7: This host test file has zero NumPy dependency and runs on stock Python 3."""

    def test_this_file_has_no_numpy_import(self):
        tree = ast.parse(Path(__file__).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    self.assertNotEqual(alias.name.split(".")[0], "numpy")
            elif isinstance(node, ast.ImportFrom) and node.module:
                self.assertNotEqual(node.module.split(".")[0], "numpy")

    def test_pure_python_3x3_spectral_norm_matches_exact_values(self):
        sn = _motion_world._spectral_norm_3x3
        self.assertAlmostEqual(sn([[1, 0, 0], [0, 1, 0], [0, 0, 1]]), 1.0, places=9)
        self.assertAlmostEqual(sn([[3, 0, 0], [0, 1, 0], [0, 0, 1]]), 3.0, places=9)
        self.assertAlmostEqual(sn([[0, 0, 0], [0, 0, 0], [0, 0, 0]]), 0.0, places=9)
        # Pure rotation preserves lengths -> largest singular value is 1.
        c, s = math.cos(0.7), math.sin(0.7)
        self.assertAlmostEqual(sn([[c, -s, 0], [s, c, 0], [0, 0, 1]]), 1.0, places=9)
        # Simple 2D shear [[1, 1, 0], [0, 1, 0], [0, 0, 1]] has singular value golden ratio (1 + sqrt(5)) / 2.
        self.assertAlmostEqual(sn([[1, 1, 0], [0, 1, 0], [0, 0, 1]]), (1.0 + math.sqrt(5.0)) / 2.0, places=9)
        self.assertAlmostEqual(_motion_world._largest([[3, 0, 0], [0, 1, 0], [0, 0, 1]]), 3.0, places=9)
        # SHOULD-2: Non-finite matrices must be rejected explicitly, never collapsed to 0.0 stretch.
        for bad in (
            [[math.nan, 0, 0], [0, 1, 0], [0, 0, 1]],
            [[math.inf, 0, 0], [0, 1, 0], [0, 0, 1]],
            [[1, -math.inf, 0], [0, 1, 0], [0, 0, 1]],
        ):
            with self.assertRaises(ValueError):
                sn(bad)
            with self.assertRaises(ValueError):
                _motion_world._largest(bad)


class ActionRecipesScaleFactsLayerTests(unittest.TestCase):
    """T2 site 1 + NIT: ``action_recipes.scale_facts`` reads scale keys across layers and short-circuits."""

    def _obj(self, animation_data):
        basis = [[2, 0, 0, 0], [0, 0.5, 0, 0], [0, 0, 1.5, 0], [0, 0, 0, 1]]
        return NS(
            scale=(2, 0.5, 1.5), type="MESH", children=(), constraints=(), animation_data=animation_data,
            delta_location=(0, 0, 0), delta_rotation_euler=(0, 0, 0), delta_scale=(1, 1, 1),
            delta_rotation_quaternion=(1, 0, 0, 0), modifiers=(), matrix_basis=basis, matrix_world=basis,
        )

    def test_scale_keyed_on_base_layer_while_empty_layer2_is_active(self):
        base = _make_layer("Base", {SLOT_A: [_FakeFCurve("scale", 0, [(1, 1.0), (10, 2.0)])]})
        layer2 = _make_layer("Layer 2", {})
        action = _make_action([base, layer2], active_index=1)
        ad = NS(action=action, action_slot=SLOT_A, drivers=[], nla_tracks=[])
        self.assertTrue(action_recipes.scale_facts(self._obj(ad))["animated_scale"])

    def test_delta_scale_keyed_on_layer2_while_base_layer_is_empty_and_active(self):
        base = _make_layer("Base", {})
        layer2 = _make_layer("Layer 2", {SLOT_A: [_FakeFCurve("delta_scale", 1, [(1, 1.0), (10, 1.5)])]})
        action = _make_action([base, layer2], active_index=0)
        ad = NS(action=action, action_slot=SLOT_A, drivers=[], nla_tracks=[])
        self.assertTrue(action_recipes.scale_facts(self._obj(ad))["animated_scale"])

    def test_multi_slot_action_ignores_other_slots_scale_keys(self):
        base = _make_layer("Base", {SLOT_A: [_FakeFCurve("location", 0, [(1, 0.0)])]})
        layer2 = _make_layer("Layer 2", {SLOT_B: [_FakeFCurve("scale", 0, [(1, 2.0)])]})
        action = _make_action([base, layer2], active_index=1)
        ad = NS(action=action, action_slot=SLOT_A, drivers=[], nla_tracks=[])
        self.assertFalse(action_recipes.scale_facts(self._obj(ad))["animated_scale"])

    def test_muted_base_layer_scale_still_refuses_scale_bake_conservatively(self):
        base = _make_layer("Base", {SLOT_A: [_FakeFCurve("scale", 0, [(1, 2.0)])]}, mute=True)
        layer2 = _make_layer("Layer 2", {}, solo=True)
        action = _make_action([base, layer2], active_index=1)
        ad = NS(action=action, action_slot=SLOT_A, drivers=[], nla_tracks=[])
        self.assertTrue(action_recipes.scale_facts(self._obj(ad))["animated_scale"])

    def test_scale_facts_short_circuits_on_first_scale_curve(self):
        base_curves = _CountingFCurves([
            _FakeFCurve("location", 0, [(1, 0.0)]),
            _FakeFCurve("scale", 0, [(1, 2.0)]),
            *(_FakeFCurve("location", i % 3, [(1, 0.0)]) for i in range(200)),
        ])
        upper_curves = _CountingFCurves([_FakeFCurve("location", 0, [(1, 0.0)]) for _ in range(50)])
        base = _make_layer("Base", {SLOT_A: base_curves})
        layer2 = _make_layer("Layer 2", {SLOT_A: upper_curves})
        action = _make_action([base, layer2], active_index=1)
        ad = NS(action=action, action_slot=SLOT_A, drivers=[], nla_tracks=[])
        self.assertTrue(action_recipes.scale_facts(self._obj(ad))["animated_scale"])
        self.assertEqual(base_curves.iterated, 2)
        self.assertEqual(upper_curves.iterated, 0)

    def test_legacy_action_fcurves_fallback(self):
        legacy = NS(fcurves=[_FakeFCurve("scale", 0, [(1, 2.0)])])
        ad = NS(action=legacy, action_slot=None, drivers=[], nla_tracks=[])
        self.assertTrue(action_recipes.scale_facts(self._obj(ad))["animated_scale"])


class MotionWorldLayerTests(unittest.TestCase):
    """T2 site 2 + MUST 1 + MUST 3: ``motion_world`` playback rules, replacement policy, per-axis REPLACE."""

    mw = _motion_world

    def _rig(self, action, slot=SLOT_A, *, name="Rig", pose_bones=None, parent=None,
             scale=(1.0, 1.0, 1.0), matrix_world=None):
        ident = _FakeMatrix()
        world = matrix_world if matrix_world is not None else _FakeMatrix([
            [scale[0], 0, 0, 0], [0, scale[1], 0, 0], [0, 0, scale[2], 0], [0, 0, 0, 1],
        ])
        ad = NS(action=action, action_slot=slot, drivers=[], nla_tracks=[], use_nla=False) if action is not None else None
        return NS(
            name=name, parent=parent, parent_type="OBJECT",
            constraints=[], animation_data=ad,
            pose=NS(bones=pose_bones if pose_bones is not None else []),
            data=NS(bones={}),
            scale=scale, delta_scale=(1.0, 1.0, 1.0),
            matrix_world=world, matrix_parent_inverse=ident,
        )

    def test_base_layer_scale_keys_seen_while_empty_layer2_is_active(self):
        base = _make_layer("Base", {
            SLOT_A: [_FakeFCurve("scale", i, [(1, 1.0), (10, 3.0)]) for i in range(3)],
        })
        layer2 = _make_layer("Layer 2", {})
        rig = self._rig(_make_action([base, layer2], active_index=1))
        self.assertTrue(self.mw._object_moves(rig))
        self.assertIsNone(self.mw.unbounded(rig))
        world = self.mw.of(rig, (1, 10), 1.0)
        self.assertAlmostEqual(world.stretch(1), 1.0, places=6)
        self.assertAlmostEqual(world.stretch(10), 3.0, places=6)

    def test_layer2_scale_keys_seen_while_base_layer_is_empty_and_active(self):
        # action_layers.cc:544 reserves raw evaluation for layer index 0 only:
        # - layer 2 at 100% REPLACE plays raw 2.5 even when Base (layer 0) is empty & active;
        # - layer 2 in OFFSET/ADD/partial influence blends over channel defaults and is refused as blended;
        # - layer 0 alone plays raw 2.5 regardless of mix_mode or influence.
        base = _make_layer("Base", {})
        layer2_rep = _make_layer("Layer 2", {
            SLOT_A: [_FakeFCurve("scale", i, [(1, 1.0), (10, 2.5)]) for i in range(3)],
        }, mix_mode="REPLACE", influence=1.0)
        rig_rep = self._rig(_make_action([base, layer2_rep], active_index=0))
        self.assertTrue(self.mw._object_moves(rig_rep))
        self.assertIsNone(self.mw.unbounded(rig_rep))
        world_rep = self.mw.of(rig_rep, (1, 10), 1.0)
        self.assertAlmostEqual(world_rep.stretch(10), 2.5, places=6)

        for mode, infl in (("OFFSET", 0.4), ("ADD", 1.0), ("REPLACE", 0.5)):
            layer2_blend = _make_layer("Layer 2", {
                SLOT_A: [_FakeFCurve("scale", i, [(1, 1.0), (10, 2.5)]) for i in range(3)],
            }, mix_mode=mode, influence=infl)
            rig_blend = self._rig(_make_action([base, layer2_blend], active_index=0))
            self.assertTrue(self.mw._object_moves(rig_blend))
            self.assertIn("layered animation", self.mw.unbounded(rig_blend))

        base_off = _make_layer("Base", {
            SLOT_A: [_FakeFCurve("scale", i, [(1, 1.0), (10, 2.5)]) for i in range(3)],
        }, mix_mode="OFFSET", influence=0.4)
        rig_base = self._rig(_make_action([base_off, _make_layer("Layer 2", {})], active_index=1))
        self.assertIsNone(self.mw.unbounded(rig_base))
        self.assertAlmostEqual(self.mw.of(rig_base, (1, 10), 1.0).stretch(10), 2.5, places=6)

    def test_empty_scale_fcurve_on_parent_base_uses_static_x_scale_not_zero(self):
        # MUST 1: deleting keys and removing a Generator leaves an empty F-Curve (is_empty=True).
        # Blender skips it and holds the parent's static X scale (3.0), NOT 0.0.
        base = _make_layer("Base", {SLOT_A: [_FakeFCurve("scale", 0, [], is_empty=True)]})
        layer2 = _make_layer("Layer 2", {})
        parent = self._rig(_make_action([base, layer2], active_index=1), name="Parent", scale=(3.0, 1.0, 1.0))
        rig = self._rig(None, name="Rig", parent=parent, matrix_world=_FakeMatrix([
            [3.0, 0, 0, 0], [0, 1.0, 0, 0], [0, 0, 1.0, 0], [0, 0, 0, 1],
        ]))
        self.assertFalse(self.mw._object_moves(parent))
        world = self.mw.of(rig, (1, 10), 1.0)
        self.assertAlmostEqual(world.stretch(1), 3.0, places=6)
        self.assertAlmostEqual(world.metres(_FakeVector((0.006, 0.0, 0.0)), 1), 0.018, places=6)

        # Even when the parent also has a keyed location (so the dynamic per-frame bound path runs),
        # the empty X scale F-Curve must still fall back to static scale[0] = 3.0, never 0.0!
        base_moving = _make_layer("Base", {SLOT_A: [
            _FakeFCurve("location", 0, [(1, 0.0), (10, 5.0)]),
            _FakeFCurve("scale", 0, [], is_empty=True),
        ]})
        parent_moving = self._rig(_make_action([base_moving, layer2], active_index=1), name="ParentMoving",
                                  scale=(3.0, 1.0, 1.0))
        rig_moving = self._rig(None, name="Rig", parent=parent_moving)
        self.assertTrue(self.mw._object_moves(parent_moving))
        world_moving = self.mw.of(rig_moving, (1, 10), 1.0)
        self.assertAlmostEqual(world_moving.stretch(1), 3.0, places=6)
        self.assertAlmostEqual(world_moving.stretch(10), 3.0, places=6)

    def test_replacing_own_layered_scale_allowed_at_probe_and_world_recheck(self):
        # MUST 3(a): A control rig's own layered scale must NOT block Motion from Words (replacing=True).
        base = _make_layer("Base", {SLOT_A: [_FakeFCurve("scale", 0, [(1, 1.0), (10, 2.0)])]})
        layer2 = _make_layer("Layer 2", {SLOT_A: [_FakeFCurve("scale", 0, [(1, 1.0), (10, 3.0)])]},
                             mix_mode="OFFSET", influence=0.5)
        rig = self._rig(_make_action([base, layer2], active_index=1), scale=(2.0, 2.0, 2.0))
        # Retained action (In-between, replacing=False): still refused!
        self.assertIn("layered animation", self.mw.unbounded(rig, replacing=False))
        with self.assertRaises(ValueError):
            self.mw.of(rig, (1, 10), 1.0, replacing=False)
        with self.assertRaises(_job_motion.JobRequestError):
            _job_motion.refuse_scaling(rig, None, replacing=False)
        # Replaced action (Motion from Words, replacing=True): admitted, and uses held static scale 2.0!
        self.assertIsNone(self.mw.unbounded(rig, replacing=True))
        _job_motion.refuse_scaling(rig, None, replacing=True)
        world = self.mw.of(rig, (1, 10), 1.0, replacing=True)
        self.assertAlmostEqual(world.stretch(1), 2.0, places=6)
        self.assertAlmostEqual(world.stretch(10), 2.0, places=6)
        self.assertTrue(_job_motion.MotionRunner.replaces_action)

    def test_retained_parent_full_replace_layer_supported_per_axis_while_blends_refused(self):
        # MUST 3(b): On a retained parent Action, a topmost active 100% REPLACE layer keying all 3 scale axes
        # stays supported and reads the exact playing scale from that layer.
        base = _make_layer("Base", {
            SLOT_A: [_FakeFCurve("scale", i, [(1, 1.0), (10, 2.0)]) for i in range(3)],
        })
        replace_all = _make_layer("ReplaceAll", {
            SLOT_A: [_FakeFCurve("scale", i, [(1, 1.5), (10, 4.0)]) for i in range(3)],
        }, mix_mode="REPLACE", influence=1.0)
        parent = self._rig(_make_action([base, replace_all], active_index=1), name="Parent")
        rig = self._rig(None, name="Rig", parent=parent)
        self.assertIsNone(self.mw.unbounded(rig, replacing=True))
        world = self.mw.of(rig, (1, 10), 1.0, replacing=True)
        self.assertAlmostEqual(world.stretch(1), 1.5, places=6)
        self.assertAlmostEqual(world.stretch(10), 4.0, places=6)

        # Per-axis 100% REPLACE (X replaced to 5.0 while Y/Z remain on Base at 2.0) also resolves cleanly!
        replace_x = _make_layer("ReplaceX", {
            SLOT_A: [_FakeFCurve("scale", 0, [(1, 1.0), (10, 5.0)])],
        }, mix_mode="REPLACE", influence=1.0)
        parent_px = self._rig(_make_action([base, replace_x], active_index=1), name="ParentPX")
        rig_px = self._rig(None, name="Rig", parent=parent_px)
        self.assertIsNone(self.mw.unbounded(rig_px, replacing=True))
        world_px = self.mw.of(rig_px, (1, 10), 1.0, replacing=True)
        self.assertAlmostEqual(world_px.stretch(1), 1.0, places=6)
        self.assertAlmostEqual(world_px.stretch(10), 5.0, places=6)

        # A 100% REPLACE layer on top of an earlier blended layer supersedes that axis cleanly too.
        offset_mid = _make_layer("Mid", {
            SLOT_A: [_FakeFCurve("scale", i, [(1, 1.0), (10, 3.0)]) for i in range(3)],
        }, mix_mode="OFFSET", influence=0.5)
        parent_sup = self._rig(_make_action([base, offset_mid, replace_all], active_index=2), name="ParentSup")
        rig_sup = self._rig(None, name="Rig", parent=parent_sup)
        self.assertIsNone(self.mw.unbounded(rig_sup, replacing=True))
        self.assertAlmostEqual(self.mw.of(rig_sup, (1, 10), 1.0, replacing=True).stretch(10), 4.0, places=6)

        # Retained blends (OFFSET, ADD, SUBTRACT, MULTIPLY, or partial-influence REPLACE) MUST still refuse!
        for mode, influence in (("OFFSET", 1.0), ("OFFSET", 0.5), ("ADD", 1.0), ("SUBTRACT", 1.0),
                                ("MULTIPLY", 1.0), ("REPLACE", 0.5)):
            upper = _make_layer("Blend", {SLOT_A: [_FakeFCurve("scale", 0, [(1, 1.0), (10, 2.0)])]},
                                mix_mode=mode, influence=influence)
            parent_b = self._rig(_make_action([base, upper], active_index=1), name="ParentBlend")
            rig_b = self._rig(None, name="Rig", parent=parent_b)
            why = self.mw.unbounded(rig_b, replacing=True)
            self.assertIsNotNone(why, (mode, influence))
            self.assertIn("layered animation", why)
            with self.assertRaises(ValueError):
                self.mw.of(rig_b, (1, 10), 1.0, replacing=True)

    def test_multi_layer_blended_scale_on_location_base_is_refused_as_unbounded(self):
        base = _make_layer("Base", {SLOT_A: [_FakeFCurve("location", 0, [(1, 0.0), (10, 1.0)])]})
        layer2 = _make_layer("Layer 2", {SLOT_A: [_FakeFCurve("scale", 0, [(1, 1.0), (10, 2.0)])]},
                             mix_mode="OFFSET", influence=0.5)
        rig = self._rig(_make_action([base, layer2], active_index=1))
        why = self.mw.unbounded(rig)
        self.assertIsNotNone(why)
        self.assertIn("layered animation", why)
        with self.assertRaises(ValueError):
            self.mw.of(rig, (1, 10), 1.0)

    def test_upper_layer_location_only_does_not_refuse_base_scale(self):
        base = _make_layer("Base", {SLOT_A: [_FakeFCurve("scale", 0, [(1, 1.0), (10, 2.0)])]})
        layer2 = _make_layer("Layer 2", {SLOT_A: [_FakeFCurve("location", 0, [(1, 0.0), (10, 5.0)])]})
        rig = self._rig(_make_action([base, layer2], active_index=1))
        self.assertIsNone(self.mw.unbounded(rig))
        world = self.mw.of(rig, (1, 10), 1.0)
        self.assertAlmostEqual(world.stretch(10), 2.0, places=6)

    def test_muted_zero_influence_solo_and_muted_solo_layer_rules(self):
        muted = _make_layer("Base", {SLOT_A: [_FakeFCurve("location", 0, [(1, 0.0), (10, 5.0)])]}, mute=True)
        self.assertFalse(self.mw._object_moves(self._rig(_make_action([muted], active_index=0))))
        zero = _make_layer("Base", {SLOT_A: [_FakeFCurve("location", 0, [(1, 0.0), (10, 5.0)])]}, influence=0.0)
        self.assertFalse(self.mw._object_moves(self._rig(_make_action([zero], active_index=0))))
        base = _make_layer("Base", {SLOT_A: [_FakeFCurve("location", 0, [(1, 0.0), (10, 5.0)])]})
        solo_empty = _make_layer("Solo", {}, solo=True)
        self.assertFalse(self.mw._object_moves(self._rig(_make_action([base, solo_empty], active_index=1))))
        muted_solo = _make_layer("MutedSolo", {}, solo=True, mute=True)
        self.assertTrue(self.mw._object_moves(self._rig(_make_action([base, muted_solo], active_index=1))))

    def test_multi_slot_action_ignores_other_slots_transforms(self):
        base = _make_layer("Base", {SLOT_B: [_FakeFCurve("scale", 0, [(1, 1.0), (10, 4.0)])]})
        layer2 = _make_layer("Layer 2", {SLOT_B: [_FakeFCurve("location", 0, [(1, 0.0), (10, 4.0)])]})
        rig = self._rig(_make_action([base, layer2], active_index=1), slot=SLOT_A)
        self.assertFalse(self.mw._object_moves(rig))
        self.assertIsNone(self.mw.unbounded(rig))

    def test_constraint_keyed_on_non_active_layer_detected_while_muted_or_empty_excluded(self):
        c_path = 'pose.bones["Hips"].constraints["Copy"].influence'
        base = _make_layer("Base", {SLOT_A: [_FakeFCurve(c_path, 0, [(1, 0.0), (10, 1.0)])]})
        layer2 = _make_layer("Layer 2", {})
        rig = self._rig(_make_action([base, layer2], active_index=1))
        self.assertIn(c_path, self.mw._animated_paths(rig, rig.animation_data))
        # Muted upper layer or empty curve must NOT show up as a playing animated path.
        muted_upper = _make_layer("Muted", {SLOT_A: [_FakeFCurve(c_path, 0, [(1, 1.0)])]}, mute=True)
        empty_base = _make_layer("Base", {SLOT_A: [_FakeFCurve(c_path, 0, [], is_empty=True)]})
        rig_sup = self._rig(_make_action([empty_base, muted_upper], active_index=1))
        self.assertNotIn(c_path, self.mw._animated_paths(rig_sup, rig_sup.animation_data))

    def test_sheared_world_matrix_with_world_space_limit_is_refused_even_when_replacing(self):
        # MUST-3: Rotated 45 deg under nonuniform scale (2, 1, 1) produces sheared columns that an
        # unparented work copy cannot reproduce. World-space Limit Location must stay refused.
        s2 = math.sqrt(0.5)
        sheared = _FakeMatrix([[2.0 * s2, -2.0 * s2, 0, 0], [s2, s2, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]])
        uniform_rot = _FakeMatrix([[2.0 * s2, -2.0 * s2, 0, 0], [2.0 * s2, 2.0 * s2, 0, 0], [0, 0, 2, 0], [0, 0, 0, 1]])
        lim = NS(name="Floor", type="LIMIT_LOCATION", enabled=True, influence=1.0,
                 owner_space="WORLD", target=None, space_object=None,
                 use_min_x=False, use_max_x=False, use_min_y=False, use_max_y=False,
                 use_min_z=True, use_max_z=False)
        pb = NS(name="Hips", constraints=[lim])
        rot_act = _make_action([_make_layer("Base", {SLOT_A: [_FakeFCurve("rotation_euler", 2, [(1, 0.0), (10, 1.0)])]})])
        rig_sheared = self._rig(rot_act, pose_bones=[pb], matrix_world=sheared)
        why = self.mw.unbounded(rig_sheared, replacing=True)
        self.assertIsNotNone(why)
        self.assertIn("sheared", why)
        # Non-sheared uniform scale + 45 deg rotation with replaced outgoing rotation action IS admitted.
        rig_ortho = self._rig(rot_act, pose_bones=[pb], matrix_world=uniform_rot)
        self.assertIsNone(self.mw.unbounded(rig_ortho, replacing=True))

    def test_sheared_world_matrix_with_same_rig_world_target_space_transform_refused(self):
        # Round 4 MUST-3: Transform constraint with LOCAL owner space reading a same-rig helper bone in WORLD
        # target space still multiplies by rig.matrix_world (constraint.cc:774) and must be refused under shear.
        s2 = math.sqrt(0.5)
        sheared = _FakeMatrix([[2.0 * s2, -2.0 * s2, 0, 0], [s2, s2, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]])
        uniform_rot = _FakeMatrix([[2.0 * s2, -2.0 * s2, 0, 0], [2.0 * s2, 2.0 * s2, 0, 0], [0, 0, 2, 0], [0, 0, 0, 1]])
        tr = NS(name="Transformation", type="TRANSFORM", enabled=True, influence=1.0,
                owner_space="LOCAL", target=None, subtarget="Helper", target_space="WORLD", space_object=None)
        pb = NS(name="Hips", constraints=[tr])
        rot_act = _make_action([_make_layer("Base", {SLOT_A: [_FakeFCurve("rotation_euler", 2, [(1, 0.0), (10, 1.0)])]})])
        rig_sheared = self._rig(rot_act, pose_bones=[pb], matrix_world=sheared)
        tr.target = rig_sheared   # Same-rig target!
        why = self.mw.unbounded(rig_sheared, replacing=True)
        self.assertIsNotNone(why)
        self.assertIn("sheared", why)
        # With target_space="LOCAL", rig.matrix_world is not used -> admitted even under shear.
        tr.target_space = "LOCAL"
        self.assertIsNone(self.mw.unbounded(rig_sheared, replacing=True))
        # Non-sheared uniform scale + 45 deg with WORLD target_space and replaced outgoing rotation -> admitted.
        tr.target_space = "WORLD"
        rig_ortho = self._rig(rot_act, pose_bones=[pb], matrix_world=uniform_rot)
        tr.target = rig_ortho
        self.assertIsNone(self.mw.unbounded(rig_ortho, replacing=True))

        # Round 5 MUST-1: Copy Location with LOCAL owner space reading a same-rig helper in WORLD target space
        # under shear (and under motion!) must also be refused, while WORLD/WORLD on unsheared moving stays admitted.
        cl = NS(name="Copy Location", type="COPY_LOCATION", enabled=True, influence=1.0,
                owner_space="LOCAL", target=None, subtarget="Helper", target_space="WORLD", space_object=None)
        pb_cl = NS(name="Hips", constraints=[cl])
        rig_cl_sh = self._rig(rot_act, pose_bones=[pb_cl], matrix_world=sheared)
        cl.target = rig_cl_sh
        why_cl = self.mw.unbounded(rig_cl_sh, replacing=True)
        self.assertIsNotNone(why_cl)
        self.assertIn("sheared", why_cl)
        # Moving unsheared rig with mixed-space Copy Location (LOCAL owner / WORLD target) -> refused!
        rig_cl_mv = self._rig(rot_act, pose_bones=[pb_cl], matrix_world=uniform_rot)
        cl.target = rig_cl_mv
        self.assertIsNotNone(self.mw.unbounded(rig_cl_mv, replacing=False))
        # Moving unsheared rig with same-space WORLD/WORLD Copy Location -> admitted (Rigify-compatible!).
        cl.owner_space = "WORLD"
        self.assertIsNone(self.mw.unbounded(rig_cl_mv, replacing=False))
        # Sheared rig with LOCAL/LOCAL Copy Location -> admitted!
        cl.owner_space = cl.target_space = "LOCAL"
        cl.target = rig_cl_sh
        self.assertIsNone(self.mw.unbounded(rig_cl_sh, replacing=True))
        # Sheared rig with _ALWAYS_WORLD constraint (same-rig DAMPED_TRACK) -> refused!
        dt = NS(name="Damped Track", type="DAMPED_TRACK", enabled=True, influence=1.0, target=None, subtarget="Helper")
        rig_dt = self._rig(rot_act, pose_bones=[NS(name="Hips", constraints=[dt])], matrix_world=sheared)
        dt.target = rig_dt
        self.assertIn("sheared", self.mw.unbounded(rig_dt, replacing=True) or "")

    def test_same_rig_world_constraint_equivariance_under_motion_and_shear(self):
        # Round 6 MUST-1 & MUST-2: pose-space equivariance of same-rig World-to-World bone constraints.
        s2 = math.sqrt(0.5)
        sheared = _FakeMatrix([[2.0 * s2, -2.0 * s2, 0, 0], [s2, s2, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]])
        parent_act = _make_action([_make_layer("Base", {SLOT_A: [_FakeFCurve("location", 0, [(1, 0.0), (10, 3.0)])]})])
        moving_parent = self._rig(parent_act, name="MovingCarrier")

        # MUST-1: World-to-World Copy Location under animated parent along X.
        cl = NS(name="Copy Location", type="COPY_LOCATION", enabled=True, influence=1.0,
                owner_space="WORLD", target_space="WORLD", target=None, subtarget="Helper", space_object=None,
                use_offset=True, use_x=True, use_y=True, use_z=True, invert_x=False, invert_y=False, invert_z=False)
        rig_mv = self._rig(None, parent=moving_parent, pose_bones=[NS(name="Hips", constraints=[cl])])
        cl.target = rig_mv
        self.assertIn("moves", self.mw.unbounded(rig_mv, replacing=True) or "")
        cl.use_offset = False
        self.assertIsNone(self.mw.unbounded(rig_mv, replacing=True))
        cl.invert_x = True
        self.assertIn("moves", self.mw.unbounded(rig_mv, replacing=True) or "")
        # Round 7 MUST-4: on a translation-only carrier, partial-axis Copy Location (no offset/active invert) is valid!
        cl.invert_x, cl.use_y = False, False
        self.assertIsNone(self.mw.unbounded(rig_mv, replacing=True))
        # Once the carrier also rotates, partial-axis Copy Location breaks equivariance and MUST be refused.
        rot_act = _make_action([_make_layer("Base", {SLOT_A: [_FakeFCurve("rotation_euler", 2, [(1, 0.0), (10, 0.8)])]})])
        rot_parent = self._rig(rot_act, name="RotatingCarrier")
        rig_rot = self._rig(None, parent=rot_parent, pose_bones=[NS(name="Hips", constraints=[cl])])
        cl.target = rig_rot
        self.assertIn("rotation or scale", self.mw.unbounded(rig_rot, replacing=True) or "")
        cl.target = rig_mv

        # MUST-2: World-to-World Copy Transforms REPLACE on sheared rig admitted; non-equivariant settings refused.
        ct = NS(name="Copy Transforms", type="COPY_TRANSFORMS", enabled=True, influence=1.0,
                owner_space="WORLD", target_space="WORLD", target=None, subtarget="Helper", space_object=None,
                mix_mode="REPLACE", remove_target_shear=False)
        rig_sh = self._rig(None, pose_bones=[NS(name="Hips", constraints=[ct])], matrix_world=sheared)
        ct.target = rig_sh
        self.assertIsNone(self.mw.unbounded(rig_sh, replacing=True))
        ct.remove_target_shear = True
        self.assertIn("sheared", self.mw.unbounded(rig_sh, replacing=True) or "")
        ct.remove_target_shear, ct.mix_mode = False, "AFTER_FULL"
        self.assertIn("sheared", self.mw.unbounded(rig_sh, replacing=True) or "")
        ct.mix_mode, ct.influence = "REPLACE", 0.5
        self.assertIn("sheared", self.mw.unbounded(rig_sh, replacing=True) or "")
        # Even LOCAL/LOCAL Copy Transforms with influence < 1 diverges under shear (world-space interp_m4_m4m4).
        ct.owner_space = ct.target_space = "LOCAL"
        self.assertIn("sheared", self.mw.unbounded(rig_sh, replacing=True) or "")
        ct.influence = 1.0
        self.assertIsNone(self.mw.unbounded(rig_sh, replacing=True))
        # Mixed space LOCAL/WORLD at full influence under shear -> refused.
        ct.target_space = "WORLD"
        self.assertIn("sheared", self.mw.unbounded(rig_sh, replacing=True) or "")

        # Non-equivariant Copy Rotation / Copy Scale / Maintain Volume / Track To / partial Child Of under motion.
        cr = NS(name="Copy Rot", type="COPY_ROTATION", enabled=True, influence=1.0,
                owner_space="WORLD", target_space="WORLD", target=rig_mv, subtarget="Helper", space_object=None,
                mix_mode="REPLACE", use_x=True, use_y=True, use_z=True, invert_x=False, invert_y=False, invert_z=False)
        rig_mv.pose.bones = [NS(name="Hips", constraints=[cr])]
        self.assertIsNone(self.mw.unbounded(rig_mv, replacing=True))
        cr.mix_mode = "ADD"
        self.assertIsNotNone(self.mw.unbounded(rig_mv, replacing=True))
        cs = NS(name="Copy Scale", type="COPY_SCALE", enabled=True, influence=1.0,
                owner_space="WORLD", target_space="WORLD", target=rig_mv, subtarget="Helper", space_object=None,
                use_offset=False, power=1.0)
        rig_mv.pose.bones = [NS(name="Hips", constraints=[cs])]
        self.assertIsNone(self.mw.unbounded(rig_mv, replacing=True))
        cs.use_offset = True
        self.assertIsNotNone(self.mw.unbounded(rig_mv, replacing=True))
        mv = NS(name="Maintain Vol", type="MAINTAIN_VOLUME", enabled=True, influence=1.0,
                owner_space="WORLD", space_object=None)
        rig_mv.pose.bones = [NS(name="Hips", constraints=[mv])]
        self.assertIsNotNone(self.mw.unbounded(rig_mv, replacing=True))
        tt = NS(name="Track To", type="TRACK_TO", enabled=True, influence=1.0,
                owner_space="WORLD", target_space="WORLD", target=rig_mv, subtarget="Helper", space_object=None,
                use_target_z=False)
        rig_mv.pose.bones = [NS(name="Hips", constraints=[tt])]
        self.assertIsNotNone(self.mw.unbounded(rig_mv, replacing=True))
        tt.use_target_z = True
        self.assertIsNone(self.mw.unbounded(rig_mv, replacing=True))

        # Animated nonuniform parent scale warps the rig: Copy Rotation refused, Copy Transforms Replace 1.0 admitted.
        ns_act = _make_action([_make_layer("Base", {SLOT_A: [_FakeFCurve("scale", 0, [(1, 1.0), (10, 2.5)])]})])
        ns_parent = self._rig(ns_act, name="NonUniformParent")
        cr_ns = NS(name="Copy Rot", type="COPY_ROTATION", enabled=True, influence=1.0,
                   owner_space="WORLD", target_space="WORLD", target=None, subtarget="Helper", space_object=None,
                   mix_mode="REPLACE", use_x=True, use_y=True, use_z=True, invert_x=False, invert_y=False, invert_z=False)
        rig_ns = self._rig(None, parent=ns_parent, pose_bones=[NS(name="Hips", constraints=[cr_ns])])
        cr_ns.target = rig_ns
        self.assertIsNotNone(self.mw.unbounded(rig_ns, replacing=True))
        ct_ns = NS(name="Copy Transforms", type="COPY_TRANSFORMS", enabled=True, influence=1.0,
                   owner_space="WORLD", target_space="WORLD", target=rig_ns, subtarget="Helper", space_object=None,
                   mix_mode="REPLACE", remove_target_shear=False)
        rig_ns.pose.bones = [NS(name="Hips", constraints=[ct_ns])]
        self.assertIsNone(self.mw.unbounded(rig_ns, replacing=True))

    def test_r7_armature_preserve_volume_evaluated_scale_curves_and_translation_copy_loc(self):
        # Round 7 MUST-2, MUST-3, MUST-4 host regressions + held-out cases.
        s2 = math.sqrt(0.5)
        sheared = _FakeMatrix([[2.0 * s2, -2.0 * s2, 0, 0], [s2, s2, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]])

        # MUST-2: Armature constraint with Preserve Volume (two equally weighted helpers) refused when world transform
        # shears or changes scale ratios, while linear blend (PV=False) stays admitted and Rigify-style PV on a
        # rigid/translation-only carrier or static unsheared rig stays admitted.
        arm_c = NS(name="Armature", type="ARMATURE", enabled=True, influence=1.0,
                   owner_space="WORLD", target_space="WORLD", space_object=None,
                   use_bone_envelopes=False, use_deform_preserve_volume=True, targets=[])
        rig_sh = self._rig(None, pose_bones=[NS(name="Driven", constraints=[arm_c])], matrix_world=sheared)
        arm_c.targets = [NS(target=rig_sh, subtarget="H1", weight=0.5), NS(target=rig_sh, subtarget="H2", weight=0.5)]
        self.assertIn("sheared", self.mw.unbounded(rig_sh, replacing=True) or "")
        arm_c.use_deform_preserve_volume = False
        self.assertIsNone(self.mw.unbounded(rig_sh, replacing=True))
        # Static unsheared rig and rigid translation-only carrier with Preserve Volume -> admitted (Rigify skin_parents).
        arm_c.use_deform_preserve_volume = True
        rig_still = self._rig(None, pose_bones=[NS(name="Driven", constraints=[arm_c])])
        arm_c.targets = [NS(target=rig_still, subtarget="H1", weight=0.5), NS(target=rig_still, subtarget="H2", weight=0.5)]
        self.assertIsNone(self.mw.unbounded(rig_still, replacing=True))
        trans_act = _make_action([_make_layer("Base", {SLOT_A: [_FakeFCurve("location", 0, [(1, 0.0), (10, 3.0)])]})])
        trans_parent = self._rig(trans_act, name="TransParent")
        rig_mv = self._rig(None, parent=trans_parent, pose_bones=[NS(name="Driven", constraints=[arm_c])])
        arm_c.targets = [NS(target=rig_mv, subtarget="H1", weight=0.5), NS(target=rig_mv, subtarget="H2", weight=0.5)]
        self.assertIsNone(self.mw.unbounded(rig_mv, replacing=True))
        # Carrier scaling (1,1,1) -> (2,1,1) with Preserve Volume -> refused; PV=False admitted; keyed PV refused.
        ns_act = _make_action([_make_layer("Base", {SLOT_A: [
            _FakeFCurve("scale", 0, [(1, 1.0), (10, 2.0)]),
            _FakeFCurve("scale", 1, [(1, 1.0), (10, 1.0)]),
            _FakeFCurve("scale", 2, [(1, 1.0), (10, 1.0)]),
        ]})])
        ns_parent = self._rig(ns_act, name="NonUnifScaleParent")
        rig_ns = self._rig(None, parent=ns_parent, pose_bones=[NS(name="Driven", constraints=[arm_c])])
        arm_c.targets = [NS(target=rig_ns, subtarget="H1", weight=0.5), NS(target=rig_ns, subtarget="H2", weight=0.5)]
        self.assertIn("rotation or scale", self.mw.unbounded(rig_ns, replacing=True) or "")
        arm_c.use_deform_preserve_volume = False
        self.assertIsNone(self.mw.unbounded(rig_ns, replacing=True))
        pv_key_path = 'pose.bones["Driven"].constraints["Armature"].use_deform_preserve_volume'
        rig_ns.animation_data = NS(
            action=_make_action([_make_layer("Base", {SLOT_A: [_FakeFCurve(pv_key_path, 0, [(1, 0.0), (10, 1.0)])]})]),
            action_slot=SLOT_A, drivers=[], nla_tracks=[], use_nla=True, use_tweak_mode=False,
        )
        rig_ns.path_resolve = lambda p, coerce=True: (
            arm_c if p == 'pose.bones["Driven"].constraints["Armature"]'
            else (False if p == pv_key_path else None)
        )
        self.assertIn("rotation or scale", self.mw.unbounded(rig_ns, replacing=False) or "")

        # SHOULD-1: Same-rig Damped Track with mixed POSE/WORLD spaces under translating carrier -> refused.
        dt_mix = NS(name="Damped Track", type="DAMPED_TRACK", enabled=True, influence=1.0,
                    owner_space="POSE", target_space="WORLD", target=None, subtarget="H1", space_object=None)
        rig_dt = self._rig(None, parent=trans_parent, pose_bones=[NS(name="Hips", constraints=[dt_mix])])
        dt_mix.target = rig_dt
        self.assertIn("moves", self.mw.unbounded(rig_dt, replacing=True) or "")
        dt_mix.owner_space = "WORLD"
        self.assertIsNone(self.mw.unbounded(rig_dt, replacing=True))

        # SHOULD-2: Full-influence Copy Transforms Replace does NOT invoke _linear_animated_reason on baked scale.
        baked_pts = [(float(f), 1.0 + f * 0.01) for f in range(1, 201)]
        baked_parent = self._rig(_make_action([_make_layer("Base", {SLOT_A: [
            _FakeFCurve("scale", i, baked_pts) for i in range(3)
        ]})]), name="BakedScaleCarrier")
        ct_full = NS(name="Copy Trans", type="COPY_TRANSFORMS", enabled=True, influence=1.0,
                     owner_space="WORLD", target_space="WORLD", target=None, subtarget="H1", space_object=None,
                     mix_mode="REPLACE", remove_target_shear=False)
        rig_ct = self._rig(None, parent=baked_parent, pose_bones=[NS(name="Hips", constraints=[ct_full])])
        ct_full.target = rig_ct
        with mock.patch.object(self.mw, "_linear_animated_reason",
                               side_effect=AssertionError("must defer carrier check")) as wspy:
            self.assertIsNone(self.mw.unbounded(rig_ct, replacing=True))
            self.assertEqual(wspy.call_count, 0)

        # Under 2.3.0 narrow static-linear carrier scope, any scale-keyed carrier on COPY_ROTATION is cleanly refused.
        def _scale_rig(x_eval):
            curves = [
                _FakeFCurve("scale", 0, [(1, 1.0), (10, 1.0)], evaluator=x_eval),
                _FakeFCurve("scale", 1, [(1, 1.0), (10, 1.0)]),
                _FakeFCurve("scale", 2, [(1, 1.0), (10, 1.0)]),
            ]
            p = self._rig(_make_action([_make_layer("Base", {SLOT_A: curves})]), name="HandleScaleParent")
            cr = NS(name="Copy Rot", type="COPY_ROTATION", enabled=True, influence=1.0,
                    owner_space="WORLD", target_space="WORLD", target=None, subtarget="Helper", space_object=None,
                    mix_mode="REPLACE", use_x=True, use_y=True, use_z=True, invert_x=False, invert_y=False, invert_z=False)
            r = self._rig(None, parent=p, pose_bones=[NS(name="Hips", constraints=[cr])])
            cr.target = r
            return r

        for ev in (None, lambda t: 1.0 + max(0.0, t - 10.0) * 0.5):
            why_sc = self.mw.unbounded(_scale_rig(ev), replacing=True) or ""
            self.assertIn("rotation or scale", why_sc)
            self.assertIn("keep rotation and scale", why_sc)

        # MUST-4: Translation-only carrier admits partial-axis Copy Location (including off-axis invert & In-between
        # bone rotations), while refusing offset/active invert and refusing partial axes when carrier rotates or shears.
        cl = NS(name="Copy Loc", type="COPY_LOCATION", enabled=True, influence=0.5,
                owner_space="WORLD", target_space="WORLD", target=None, subtarget="Helper", space_object=None,
                use_offset=False, use_x=False, use_y=False, use_z=True, invert_x=True, invert_y=False, invert_z=False)
        bone_rot_act = _make_action([_make_layer("Base", {SLOT_A: [_FakeFCurve('pose.bones["Arm"].rotation_euler', 0, [(1, 0.0), (10, 0.5)])]})])
        rig_cl = self._rig(bone_rot_act, parent=trans_parent, pose_bones=[NS(name="Hips", constraints=[cl])])
        cl.target = rig_cl
        self.assertIsNone(self.mw.unbounded(rig_cl, replacing=True))
        self.assertIsNone(self.mw.unbounded(rig_cl, replacing=False))
        cl.invert_z = True
        self.assertIn("moves", self.mw.unbounded(rig_cl, replacing=True) or "")
        cl.invert_z, cl.use_offset = False, True
        self.assertIn("moves", self.mw.unbounded(rig_cl, replacing=True) or "")
        # Static sheared rig with partial Copy Location -> refused.
        cl.use_offset, cl.invert_x = False, False
        rig_cl_sh = self._rig(None, pose_bones=[NS(name="Hips", constraints=[cl])], matrix_world=sheared)
        cl.target = rig_cl_sh
        self.assertIn("sheared", self.mw.unbounded(rig_cl_sh, replacing=True) or "")

    def test_r9_narrow_static_linear_carrier_and_four_review_setups(self):
        # Ruling 0108 (Option c-narrow): motion_world_carrier removed; constrained control rigs admit provably static
        # 3x3 linear carriers (static unsheared incl. mirrored/non-uniform, or translating positive-det OBJECT chains)
        # and cleanly refuse rotation/scale-keyed/driven carriers, VERTEX/VERTEX_3 under moving ancestors, and mid-job
        # parent edits.
        self.assertFalse((ROOT / "scripts/addons_core/angelo_agent/motion_world_carrier.py").exists())

        def _diag(sx, sy, sz):
            return _FakeMatrix([[sx, 0, 0, 0], [0, sy, 0, 0], [0, 0, sz, 0], [0, 0, 0, 1]])

        # MUST 1 (host): motion_revision.rig_print records ancestor matrix_world + ancestor slot print / drivers.
        mr_src = (ROOT / "scripts/addons_core/angelo_agent/motion_revision.py").read_text(encoding="utf-8")
        self.assertIn("_plain(obj.matrix_world)", mr_src)
        self.assertIn("_slot_print(getattr(p_ad", mr_src)

        # MUST 2: VERTEX / VERTEX_3 parent on a static mesh whose grandparent moves -> refused!
        gp_anim = self._rig(_make_action([_make_layer("Base", {SLOT_A: [
            _FakeFCurve("rotation_euler", 0, [(1, 0.0), (10, 1.0)]),
        ]})]), name="V3AnimGrandParent")
        mesh_p = self._rig(None, name="StaticMesh", parent=gp_anim)
        mesh_p.data = NS(shape_keys=None, animation_data=None)
        mesh_p.modifiers = []
        rig_v3 = self._rig(None, name="V3Rig", parent=mesh_p)
        rig_v3.parent_type = "VERTEX_3"
        why_v3 = self.mw.unbounded(rig_v3, replacing=True) or ""
        self.assertIn("vertex parent", why_v3)
        rig_v3.parent_type = "VERTEX"
        self.assertIn("vertex parent", self.mw.unbounded(rig_v3, replacing=True) or "")
        # Static grandparent + static mesh -> admitted!
        mesh_p.parent = self._rig(None, name="StaticGrandParent")
        rig_v3.parent_type = "VERTEX_3"
        self.assertIsNone(self.mw.unbounded(rig_v3, replacing=True))

        # MUST 3: Fully overridden Offset scale layer (Base + OFFSET + top 100% REPLACE) -> admitted via single
        # motion_world._scale_channels rule (sticky scale_unknown gone), while un-overridden Offset stays refused!
        act_over = _make_action([
            _make_layer("Base", {SLOT_A: [_FakeFCurve("scale", 0, [(1, 1.0), (10, 1.0)])]}),
            _make_layer("Off", {SLOT_A: [_FakeFCurve("scale", 0, [(1, 0.5), (10, 0.5)])]},
                        mix_mode="OFFSET", influence=1.0),
            _make_layer("TopRep", {SLOT_A: [_FakeFCurve("scale", 0, [(1, 3.0), (10, 3.0)])]},
                        mix_mode="REPLACE", influence=1.0),
        ], active_index=2)
        p_over = self._rig(act_over, name="OverriddenScaleP")
        ct_full = NS(name="Copy Trans", type="COPY_TRANSFORMS", enabled=True, influence=1.0,
                     owner_space="WORLD", target_space="WORLD", target=None, subtarget="H1", space_object=None,
                     mix_mode="REPLACE", remove_target_shear=False)
        rig_over = self._rig(None, parent=p_over, pose_bones=[NS(name="Hips", constraints=[ct_full])])
        ct_full.target = rig_over
        self.assertIsNone(self.mw.unbounded(rig_over, replacing=True))
        self.assertAlmostEqual(self.mw.of(rig_over, (1, 10), 1.0, replacing=True).stretch(10), 3.0, places=5)
        # Un-overridden Offset layer (mute top Replace) -> refused by _layered_scale!
        act_over.layers[2].mute = True
        self.assertIn("layered animation", self.mw.unbounded(rig_over, replacing=True) or "")

        # MUST 4: Static unsheared mirrored (-1, 1, 1) & (-2, 1, 1) Preserve Volume (and replacing=True with outgoing
        # flat keys on rig itself) AND translating positive-det (2, 1, 1) Preserve Volume -> admitted!
        arm_pv = NS(name="Armature", type="ARMATURE", enabled=True, influence=1.0,
                    owner_space="WORLD", target_space="WORLD", space_object=None,
                    use_bone_envelopes=False, use_deform_preserve_volume=True, targets=[])
        rig_m_static = self._rig(None, pose_bones=[NS(name="Driven", constraints=[arm_pv])],
                                 scale=(-1.0, 1.0, 1.0), matrix_world=_diag(-1.0, 1.0, 1.0))
        arm_pv.targets = [NS(target=rig_m_static, subtarget="H1", weight=0.5),
                          NS(target=rig_m_static, subtarget="H2", weight=0.5)]
        self.assertIsNone(self.mw.unbounded(rig_m_static, replacing=False))
        # Replacing outgoing flat keys on mirrored rig itself -> admitted!
        flat_out = _make_action([_make_layer("Base", {SLOT_A: [
            _FakeFCurve("scale", 0, [(1, -1.0), (10, -1.0)]),
            _FakeFCurve("location", 0, [(1, 0.0), (10, 0.0)]),
        ]})])
        rig_m_rep = self._rig(flat_out, pose_bones=[NS(name="Driven", constraints=[arm_pv])],
                              scale=(-1.0, 1.0, 1.0), matrix_world=_diag(-1.0, 1.0, 1.0))
        arm_pv.targets = [NS(target=rig_m_rep, subtarget="H1", weight=0.5),
                          NS(target=rig_m_rep, subtarget="H2", weight=0.5)]
        self.assertIsNone(self.mw.unbounded(rig_m_rep, replacing=True))
        # Translating positive-det (2, 1, 1) Preserve Volume -> admitted!
        p_tr_211 = self._rig(_make_action([_make_layer("Base", {SLOT_A: [
            _FakeFCurve("location", 0, [(1, 0.0), (10, 3.0)]),
        ]})]), name="Trans211P", scale=(2.0, 1.0, 1.0))
        rig_tr_211 = self._rig(None, parent=p_tr_211, pose_bones=[NS(name="Driven", constraints=[arm_pv])],
                               matrix_world=_diag(2.0, 1.0, 1.0))
        arm_pv.targets = [NS(target=rig_tr_211, subtarget="H1", weight=0.5),
                          NS(target=rig_tr_211, subtarget="H2", weight=0.5)]
        self.assertIsNone(self.mw.unbounded(rig_tr_211, replacing=True))
        # Translating negative-det (-1, 1, 1) Preserve Volume -> refused (mat4_to_dquat diverges under translation)!
        p_tr_neg = self._rig(_make_action([_make_layer("Base", {SLOT_A: [
            _FakeFCurve("location", 0, [(1, 0.0), (10, 3.0)]),
        ]})]), name="TransNegP", scale=(-1.0, 1.0, 1.0))
        rig_tr_neg = self._rig(None, parent=p_tr_neg, pose_bones=[NS(name="Driven", constraints=[arm_pv])],
                               matrix_world=_diag(-1.0, 1.0, 1.0))
        arm_pv.targets = [NS(target=rig_tr_neg, subtarget="H1", weight=0.5),
                          NS(target=rig_tr_neg, subtarget="H2", weight=0.5)]
        self.assertIn("moves", self.mw.unbounded(rig_tr_neg, replacing=True) or "")

        # 2.3.0 narrow limit: rotation-keyed, scale-keyed, and rotation/scale-driven carriers on constrained control
        # rigs refused with clear actionable remedy!
        cr = NS(name="Copy Rot", type="COPY_ROTATION", enabled=True, influence=1.0,
                owner_space="WORLD", target_space="WORLD", target=None, subtarget="H1", space_object=None,
                mix_mode="REPLACE", use_x=True, use_y=True, use_z=True, invert_x=False, invert_y=False, invert_z=False)
        p_rot = self._rig(_make_action([_make_layer("Base", {SLOT_A: [
            _FakeFCurve("rotation_euler", 2, [(1, 0.2), (10, 0.2)]),
        ]})]), name="RotKeyedP")
        rig_rot = self._rig(None, parent=p_rot, pose_bones=[NS(name="Hips", constraints=[cr])])
        cr.target = rig_rot
        why_rot = self.mw.unbounded(rig_rot, replacing=True) or ""
        self.assertIn("rotation or scale animation on RotKeyedP", why_rot)
        self.assertIn("keep rotation and scale unkeyed", why_rot)
        p_drv = self._rig(None, name="RotDrivenP")
        p_drv.animation_data = NS(
            action=None, action_slot=None, drivers=[NS(data_path="rotation_euler", mute=False)],
            nla_tracks=[], use_nla=True, use_tweak_mode=False,
        )
        rig_drv = self._rig(None, parent=p_drv, pose_bones=[NS(name="Hips", constraints=[cr])])
        cr.target = rig_drv
        why_drv = self.mw.unbounded(rig_drv, replacing=True) or ""
        self.assertIn("driven rotation or scale on RotDrivenP", why_drv)
        self.assertIn("keep rotation and scale fixed", why_drv)
        # runner_frames helper computes exact motion window for segments & between requests.
        runner_frames = _job_motion_apply.runner_frames
        sc_24 = NS(frame_current=10, render=NS(fps=24, fps_base=1.0))
        self.assertEqual(runner_frames(NS(request={"between": [15, 45]}, scene=sc_24)), (15, 45))
        seg_frames = runner_frames(NS(request={"segments": [{"text": "walk", "seconds": 2.0}]},
                                      start_frame=10, scene=sc_24, work=NS(fps=24.0)))
        self.assertEqual(seg_frames, (10, 58))

    def test_takes_over_scans_animated_paths_once_across_many_constraints(self):
        # Round 4 NIT + Round 5 NIT + Round 6 NIT: lazy index builds ONCE across many constraints and NEVER on a
        # constraint-free rig (verified directly against _constraint_keys even when replacing=False!).
        bag_free = _CountingFCurves([_FakeFCurve("location", i % 3, [(1, 0.0), (10, 1.0)]) for i in range(5)])
        rig_free = self._rig(_make_action([_make_layer("Base", {SLOT_A: bag_free})]),
                             pose_bones=[NS(name="Hips", constraints=[])])
        with mock.patch.object(self.mw, "_constraint_keys", side_effect=AssertionError("must not scan")) as spy:
            with mock.patch.dict(sys.modules, {"angelo_agent.ik_controls": NS(own_constraints=lambda _rig: [])}):
                self.assertFalse(self.mw.takes_over(rig_free))
            self.assertEqual(bag_free.iterated, 0)
            self.assertIsNone(self.mw.unbounded(rig_free, replacing=False))
            self.assertIsNone(self.mw.unbounded(rig_free, replacing=True))
            self.assertEqual(spy.call_count, 0)

        constraints = [
            NS(name=f"C{i}", type="COPY_LOCATION", enabled=True, influence=1.0, as_pointer=lambda i=i: 100 + i)
            for i in range(20)
        ]
        pb = NS(name="Hips", constraints=constraints)
        bag_curves = _CountingFCurves([_FakeFCurve("location", i % 3, [(1, 0.0), (10, 1.0)]) for i in range(5)])
        rig = self._rig(_make_action([_make_layer("Base", {SLOT_A: bag_curves})]), pose_bones=[pb])
        rig.path_resolve = lambda p, coerce=True: (0.0, 0.0, 0.0)
        with mock.patch.dict(sys.modules, {"angelo_agent.ik_controls": NS(own_constraints=lambda _rig: [])}):
            self.assertFalse(self.mw.takes_over(rig))
        # Iterated once (5 curves), NOT 20 * 5 = 100 times!
        self.assertEqual(bag_curves.iterated, 5)

    def test_replacement_policy_ignores_discarded_outgoing_constraint_influence_but_keeps_live_and_drivers(self):
        # MUST-4: Rig under moving parent; world-space Limit Location at live influence 0.0 keyed to 1.0
        # only in the outgoing Action's Base layer (empty upper layer active).
        parent_act = _make_action([_make_layer("Base", {SLOT_A: [_FakeFCurve("location", 0, [(1, 0.0), (10, 2.0)])]})])
        parent = self._rig(parent_act, name="MovingEmpty")
        lim = NS(name="Limit Location", type="LIMIT_LOCATION", enabled=True, influence=0.0,
                 owner_space="WORLD", target=None, space_object=None,
                 use_min_x=False, use_max_x=False, use_min_y=False, use_max_y=False,
                 use_min_z=True, use_max_z=False)
        pb = NS(name="Hips", constraints=[lim])
        c_path = 'pose.bones["Hips"].constraints["Limit Location"].influence'
        rig_act = _make_action([
            _make_layer("Base", {SLOT_A: [_FakeFCurve(c_path, 0, [(1, 0.0), (10, 1.0)])]}),
            _make_layer("EmptyUpper", {}),
        ], active_index=1)
        rig = self._rig(rig_act, parent=parent, pose_bones=[pb])
        rig.path_resolve = lambda p: lim if p == 'pose.bones["Hips"].constraints["Limit Location"]' else 0.0
        # Motion from Words (replacing=True): discarded outgoing curve does NOT block!
        self.assertIsNone(self.mw.unbounded(rig, replacing=True))
        # In-between (replacing=False): retained Action curve DOES block!
        self.assertIsNotNone(self.mw.unbounded(rig, replacing=False))
        # Live influence > 0 still blocks under replacing=True!
        lim.influence = 1.0
        self.assertIsNotNone(self.mw.unbounded(rig, replacing=True))
        lim.influence = 0.0
        # Driver on influence still blocks under replacing=True!
        rig.animation_data.drivers.append(NS(data_path=c_path, mute=False))
        self.assertIsNotNone(self.mw.unbounded(rig, replacing=True))
        rig.animation_data.drivers.clear()
        # plan_bones(replacing=True) skips a muted helper constraint enabled only in the outgoing Action.
        helper_c = NS(name="Copy", type="COPY_TRANSFORMS", enabled=False, influence=1.0,
                      target=None, subtarget="Helper")
        h_path = 'pose.bones["Hips"].constraints["Copy"].enabled'
        rig_h_act = _make_action([_make_layer("Base", {SLOT_A: [_FakeFCurve(h_path, 0, [(1, 0.0), (10, 1.0)])]})])
        rig_h = self._rig(rig_h_act, pose_bones={"Hips": NS(name="Hips", constraints=[helper_c]),
                                                 "Helper": NS(name="Helper", constraints=[])})
        helper_c.target = rig_h
        rig_h.data = NS(bones={"Hips": NS(name="Hips", parent=None), "Helper": NS(name="Helper", parent=None)})
        rig_h.path_resolve = lambda p: helper_c if p == 'pose.bones["Hips"].constraints["Copy"]' else 0.0
        plan = NS(roles={"Hips": "Hips"}, handles={"Hips": "Hips"}, order=())
        self.assertEqual(self.mw.plan_bones(rig_h, plan, replacing=True), {"Hips"})
        self.assertEqual(self.mw.plan_bones(rig_h, plan, replacing=False), {"Hips", "Helper"})

    def test_soloed_empty_nla_track_suppresses_action_and_refuses_motion_world(self):
        # MUST-6: Soloed empty NLA track with use_nla=True suppresses active Action -> unbounded refuses.
        base = _make_layer("Base", {SLOT_A: [_FakeFCurve("scale", 0, [(1, 1.0), (10, 0.5)])]})
        empty_upper = _make_layer("Upper", {})
        rig = self._rig(_make_action([base, empty_upper], active_index=1), scale=(3.0, 1.0, 1.0))
        rig.animation_data.use_nla = True
        rig.animation_data.nla_tracks = [NS(strips=[], mute=False, is_solo=True)]
        why = self.mw.unbounded(rig)
        self.assertIsNotNone(why)
        self.assertIn("NLA", why)
        self.assertEqual(motion_layers.playing_layer_curves(rig), [])
        # When use_nla is False, NLA is bypassed and the active Action plays directly.
        rig.animation_data.use_nla = False
        self.assertIsNone(self.mw.unbounded(rig))


class InBetweenPlaybackEligibilityTests(unittest.TestCase):
    """MUST 4, MUST 2, MUST 5, MUST 7, SHOULD 1, NIT: shared playback rules, unkeyed_changed, rest_values, short-circuit."""

    def _rig(self, action, slot=SLOT_A, *, resolve_map=None):
        ad = NS(action=action, action_slot=slot, drivers=[], nla_tracks=[], use_nla=False)
        rig = NS(animation_data=ad)
        if resolve_map is not None:
            def _resolve(path, coerce=True):
                if path in resolve_map:
                    return resolve_map[path]
                raise ValueError(path)
            rig.path_resolve = _resolve
        return rig

    def test_muted_upper_constraint_layer_does_not_pollute_values_at_or_animated_paths_but_stays_fingerprinted(self):
        bone_path = 'pose.bones["Hips"].location'
        c_path = 'pose.bones["Hips"].constraints["Copy Transforms"].influence'
        base = _make_layer("Base", {SLOT_A: [_FakeFCurve(bone_path, 0, [(1, 0.5), (20, 1.5)])]})
        # SHOULD-1: Distinct frames (5, 15) on muted upper layer prove card key_frames truly skips muted layers.
        muted_upper = _make_layer("TestCopy", {SLOT_A: [_FakeFCurve(c_path, 0, [(5, 1.0), (15, 1.0)])]}, mute=True)
        rig = self._rig(_make_action([base, muted_upper], active_index=1))

        self.assertFalse(motion_layers.absolute_refused(rig))
        snap = _motion_workspace.values_at(rig, 1)
        self.assertEqual(snap, {(bone_path, 0): 0.5})
        self.assertNotIn((c_path, 0), snap)
        paths = _motion_revision.animated_paths(rig, action=True)
        self.assertIn(bone_path, paths)
        self.assertNotIn(c_path, paths)
        self.assertEqual(_motion_between_card.key_frames(rig), [1, 20])
        self.assertEqual(len(motion_layers.bags(rig)), 2)
        self.assertEqual({c.data_path for c in motion_layers.curves(rig)}, {bone_path, c_path})

    def test_rest_values_keeps_muted_outgoing_finger_curve_while_values_at_skips_it(self):
        # MUST-7: Motion from Words rest_values() must still reset a muted outgoing finger-curl channel,
        # while In-between values_at() skips muted curves.
        finger = 'pose.bones["Finger01"].rotation_euler'
        hips = 'pose.bones["Hips"].location'
        base = _make_layer("Base", {SLOT_A: [
            _FakeFCurve(hips, 0, [(1, 0.5)]),
            _FakeFCurve(finger, 0, [(1, 1.2)], mute=True),
        ]})
        rig = self._rig(_make_action([base], active_index=0))
        rest = _motion_workspace.rest_values(rig)
        self.assertIn((finger, 0), rest)
        self.assertEqual(rest[(finger, 0)], 0.0)
        snap = _motion_workspace.values_at(rig, 1)
        self.assertIn((hips, 0), snap)
        self.assertNotIn((finger, 0), snap)

    def test_unkeyed_changed_does_not_exempt_muted_upper_layer_or_other_slot(self):
        # MUST-2: Live foot-scale edit must be caught at handover when foot scale is keyed only on a muted
        # upper layer (or another slot), while playing curves in the destination slot ARE exempted.
        foot_scale = 'pose.bones["Foot"].scale'
        hips_loc = 'pose.bones["Hips"].location'
        pb_foot = NS(name="Foot", location=(0, 0, 0), rotation_quaternion=(1, 0, 0, 0),
                     rotation_euler=(0, 0, 0), rotation_axis_angle=(0, 0, 1, 0), scale=(1.0, 1.0, 1.0))
        pb_hips = NS(name="Hips", location=(0, 0, 0), rotation_quaternion=(1, 0, 0, 0),
                     rotation_euler=(0, 0, 0), rotation_axis_angle=(0, 0, 1, 0), scale=(1.0, 1.0, 1.0))
        base = _make_layer("Base", {SLOT_A: [_FakeFCurve(hips_loc, i, [(1, 0.0)]) for i in range(3)]})
        muted_upper = _make_layer("MutedFoot", {
            SLOT_A: [_FakeFCurve(foot_scale, i, [(1, 1.0)]) for i in range(3)],
        }, mute=True)
        other_slot_upper = _make_layer("OtherSlot", {
            SLOT_B: [_FakeFCurve(foot_scale, i, [(1, 1.0)]) for i in range(3)],
        })
        staged = _make_action([base, muted_upper, other_slot_upper], active_index=0, slots=[SLOT_A, SLOT_B])
        rig = NS(
            animation_data=NS(action=staged, action_slot=SLOT_A, drivers=[], nla_tracks=[], use_nla=False),
            pose=NS(bones=[pb_hips, pb_foot]),
        )
        before = _motion_revision.pose_values(rig)
        # Moving Hips location (which Base plays on SLOT_A) is exempted; changing Foot scale (only muted / SLOT_B) is caught!
        pb_hips.location = (0.5, 0.0, 0.0)
        self.assertEqual(_motion_revision.unkeyed_changed(before, rig, staged, SLOT_A.identifier), [])
        pb_foot.scale = (1.5, 1.0, 1.0)
        moved = _motion_revision.unkeyed_changed(before, rig, staged, SLOT_A.identifier)
        self.assertEqual(moved, [foot_scale])

    def test_unresolved_custom_property_and_out_of_range_index_on_upper_layer_are_skipped(self):
        # MUST-5: Removed custom property or out-of-range array index on upper layer does not refuse Base.
        bone_path = 'pose.bones["Hips"].location'
        base = _make_layer("Base", {SLOT_A: [_FakeFCurve(bone_path, 0, [(1, 0.5)])]})
        upper = _make_layer("UpperStale", {SLOT_A: [
            _FakeFCurve('["removed_prop"]', 0, [(1, 1.0)]),
            _FakeFCurve(bone_path, 5, [(1, 9.0)]),   # Out-of-range index on length-3 location.
        ]})
        rig = self._rig(
            _make_action([base, upper], active_index=1),
            resolve_map={bone_path: (0.0, 0.0, 0.0)},
        )
        self.assertFalse(motion_layers.absolute_refused(rig))
        self.assertEqual(_motion_workspace.values_at(rig, 1), {(bone_path, 0): 0.5})
        # Stored curves remain available for fingerprinting!
        self.assertEqual(len(motion_layers.curves(rig)), 3)

    def test_absolute_refused_short_circuits_upper_layers_without_scanning_base(self):
        # NIT: absolute_refused never scans Base curves and stops at the first playing upper curve.
        base_c = _CountingFCurves([_FakeFCurve("location", i % 3, [(1, 0.0)]) for i in range(100)])
        upper_c = _CountingFCurves([_FakeFCurve("location", i % 3, [(1, 1.0)]) for i in range(50)])
        rig = self._rig(_make_action([
            _make_layer("Base", {SLOT_A: base_c}),
            _make_layer("Upper", {SLOT_A: upper_c}),
        ], active_index=1))
        self.assertTrue(motion_layers.absolute_refused(rig))
        self.assertEqual(base_c.iterated, 0)
        self.assertEqual(upper_c.iterated, 1)

    def test_muted_layer_with_solo_true_does_not_refuse_admission(self):
        bone_path = 'pose.bones["Hips"].location'
        c_path = 'pose.bones["Hips"].constraints["Copy Transforms"].influence'
        base = _make_layer("Base", {SLOT_A: [_FakeFCurve(bone_path, 0, [(1, 0.0), (20, 1.0)])]})
        muted_solo = _make_layer("MutedSolo", {SLOT_A: [_FakeFCurve(c_path, 0, [(1, 1.0)])]}, mute=True, solo=True)
        rig = self._rig(_make_action([base, muted_solo], active_index=1))
        self.assertFalse(motion_layers.absolute_refused(rig))
        self.assertEqual(_motion_workspace.values_at(rig, 1), {(bone_path, 0): 0.0})
        self.assertNotIn(c_path, _motion_revision.animated_paths(rig, action=True))

    def test_playing_upper_layer_with_only_muted_or_empty_curves_is_admitted_and_skipped(self):
        bone_path = 'pose.bones["Hips"].location'
        c_path = 'pose.bones["Hips"].constraints["Copy Transforms"].influence'
        base = _make_layer("Base", {SLOT_A: [_FakeFCurve(bone_path, 0, [(1, 2.0)])]})
        upper = _make_layer("UpperNoPlay", {SLOT_A: [
            _FakeFCurve(c_path, 0, [(1, 1.0)], mute=True),
            _FakeFCurve(bone_path, 1, [], is_empty=True),
        ]})
        rig = self._rig(_make_action([base, upper], active_index=1))
        self.assertFalse(motion_layers.absolute_refused(rig))
        self.assertEqual(_motion_workspace.values_at(rig, 1), {(bone_path, 0): 2.0})
        self.assertEqual(_motion_revision.animated_paths(rig, action=True), {bone_path})

    def test_dest_slot_resolves_integer_handle_and_playing_bags_respects_solo(self):
        # F9 integration: integer slot handle resolves to ActionSlot (not raw int) and _playing_bags stays exported.
        s1 = _FakeSlot("OBHero", 101, "Hero")
        s2 = _FakeSlot("OBWalk", 202, "Walk")
        bone_path = 'pose.bones["Hips"].location'
        base = _make_layer("Base", {s2: [_FakeFCurve(bone_path, 0, [(1, 1.0)])]})
        muted_solo = _make_layer("MutedSolo", {s2: [_FakeFCurve(bone_path, 1, [(1, 2.0)])]}, mute=True, solo=True)
        act = _make_action([base, muted_solo], active_index=0)
        act.slots = [s1, s2]
        rig = self._rig(act, slot=s2)
        self.assertIs(_motion_revision._dest_slot(rig, act, 202), s2)
        self.assertEqual([layer.name for layer, _bag in motion_layers._playing_bags(rig)], ["Base"])


class MotionControlRigKnownLimitTests(unittest.TestCase):
    """SHOULD 1 & SHOULD 2: Dormant layered switch evaluator and dormant modes_change helper are both absent."""

    def test_dormant_switch_evaluator_removed_and_known_limit_documented(self):
        self.assertFalse(hasattr(_motion_world, "_eval_layered_scalar"))
        src = (ROOT / "scripts/addons_core/angelo_agent/motion_control_rig.py").read_text(encoding="utf-8")
        tree = ast.parse(src)
        fns = [n.name for n in tree.body if isinstance(n, ast.FunctionDef)]
        self.assertNotIn("modes_change", fns)
        self.assertNotIn("_eval_layered_scalar", src)


class ValidationReaderCurvesLayerTests(unittest.TestCase):
    """T2 site 4 + MUST 2 + MUST 5: ``ValidationReader.curves`` playback filtering and pre-iteration budget."""

    TARGET = "scn:" + "a" * 32 + ":1"

    def _obj(self, action, slot=SLOT_A):
        ad = NS(action=action, action_slot=slot, drivers=[], nla_tracks=[])
        return NS(animation_data=ad, constraints=[], rotation_mode="XYZ")

    def _reader(self, obj):
        return validation_reader.ValidationReader(NS(objects={self.TARGET: obj}))

    def _loc_curves(self, y0=0.0, y10=10.0):
        return [_FakeFCurve("location", i, [(1, y0), (10, y10)]) for i in range(3)]

    def _anim_check(self, expected, *, require_keyframes=True):
        vec = expected if isinstance(expected, list) else [expected] * 3
        return {
            "kind": "animation", "target": self.TARGET,
            "property": "location", "require_keyframes": require_keyframes,
            "samples": [{"frame": 10, "expected": vec}],
            "tolerance": 1e-4,
        }

    def test_base_layer_keys_pass_when_empty_layer2_is_active(self):
        base = _make_layer("Base", {SLOT_A: self._loc_curves(0.0, 10.0)})
        layer2 = _make_layer("Layer 2", {})
        obj = self._obj(_make_action([base, layer2], active_index=1))
        ok, details = validation_checks.evaluate_check(self._reader(obj), self._anim_check(10.0))
        self.assertTrue(ok, details)

    def test_layer2_keys_pass_when_base_layer_is_empty(self):
        base = _make_layer("Base", {})
        layer2_rep = _make_layer("Layer 2", {SLOT_A: self._loc_curves(0.0, 7.0)}, mix_mode="REPLACE", influence=1.0)
        obj = self._obj(_make_action([base, layer2_rep], active_index=0))
        ok, details = validation_checks.evaluate_check(self._reader(obj), self._anim_check(7.0))
        self.assertTrue(ok, details)
        # action_layers.cc:544: non-REPLACE or partial-influence layer above index 0 blends over defaults -> Inconclusive.
        for mode, infl in (("OFFSET", 1.0), ("ADD", 1.0), ("REPLACE", 0.5)):
            layer2_blend = _make_layer("Layer 2", {SLOT_A: self._loc_curves(0.0, 7.0)}, mix_mode=mode, influence=infl)
            obj_b = self._obj(_make_action([base, layer2_blend], active_index=0))
            with self.assertRaises(validation_reader.Inconclusive):
                self._reader(obj_b).curves(obj_b)
        # Layer 0 alone plays raw even in OFFSET / partial influence.
        base_off = _make_layer("Base", {SLOT_A: self._loc_curves(0.0, 7.0)}, mix_mode="OFFSET", influence=0.5)
        obj0 = self._obj(_make_action([base_off], active_index=0))
        ok0, details0 = validation_checks.evaluate_check(self._reader(obj0), self._anim_check(7.0))
        self.assertTrue(ok0, details0)

    def test_empty_fcurve_on_x_never_passes_as_zero_when_require_keyframes_false(self):
        # MUST 2(a): Base has valid Y and Z location keys and an empty X F-Curve (after removing a Generator);
        # X is manually held at 2 in Blender. require_keyframes=False expecting X=0 must NOT pass!
        base = _make_layer("Base", {SLOT_A: [
            _FakeFCurve("location", 0, [], is_empty=True),
            _FakeFCurve("location", 1, [(1, 0.0), (10, 5.0)]),
            _FakeFCurve("location", 2, [(1, 0.0), (10, 6.0)]),
        ]})
        layer2 = _make_layer("Layer 2", {})
        obj = self._obj(_make_action([base, layer2], active_index=1))
        ok, details = validation_checks.evaluate_check(
            self._reader(obj), self._anim_check([0.0, 5.0, 6.0], require_keyframes=False)
        )
        self.assertFalse(ok, details)
        self.assertEqual(details.get("channel_count"), 2)

    def test_upper_layer_with_only_muted_or_empty_curves_does_not_reject_valid_base(self):
        # MUST 2(b): Upper layer with only muted/empty curves does NOT count as a second contributing layer.
        base = _make_layer("Base", {SLOT_A: self._loc_curves(0.0, 8.0)})
        upper = _make_layer("Upper", {SLOT_A: [
            _FakeFCurve("location", 0, [(1, 99.0), (10, 99.0)], mute=True),
            _FakeFCurve("location", 1, [], is_empty=True),
        ]})
        obj = self._obj(_make_action([base, upper], active_index=1))
        ok, details = validation_checks.evaluate_check(self._reader(obj), self._anim_check(8.0))
        self.assertTrue(ok, details)

    def test_two_playing_layers_with_slot_curves_fail_closed_as_inconclusive(self):
        base = _make_layer("Base", {SLOT_A: self._loc_curves(0.0, 5.0)})
        layer2 = _make_layer("Layer 2", {SLOT_A: self._loc_curves(0.0, 2.0)})
        obj = self._obj(_make_action([base, layer2], active_index=1))
        with self.assertRaises(validation_reader.Inconclusive):
            self._reader(obj).curves(obj)

    def test_curve_budget_checks_collection_lengths_before_iteration_and_short_circuits(self):
        # MUST 5(a): Single-layer Action with >96 curves fails via len() without iterating any curve!
        huge = _CountingFCurves([_FakeFCurve("location", 0, [(1, 0.0)]) for _ in range(200)])
        obj_single = self._obj(_make_action([_make_layer("Base", {SLOT_A: huge})], active_index=0))
        with self.assertRaises(validation_reader.Inconclusive):
            self._reader(obj_single).curves(obj_single)
        self.assertEqual(huge.iterated, 0)

        # MUST 5(b): Legacy action.fcurves >96 also fails via len() without iterating!
        huge_legacy = _CountingFCurves([_FakeFCurve("location", 0, [(1, 0.0)]) for _ in range(150)])
        obj_legacy = self._obj(NS(fcurves=huge_legacy), slot=None)
        with self.assertRaises(validation_reader.Inconclusive):
            self._reader(obj_legacy).curves(obj_legacy)
        self.assertEqual(huge_legacy.iterated, 0)

        # MUST 5(c): Budget is enforced across layers before iterating the overflowing layer!
        c1 = _CountingFCurves([_FakeFCurve("location", 0, [(1, 0.0)], mute=True) for _ in range(60)])
        c2 = _CountingFCurves([_FakeFCurve("location", 0, [(1, 0.0)], mute=True) for _ in range(60)])
        obj_budget = self._obj(_make_action([
            _make_layer("Base", {SLOT_A: c1}),
            _make_layer("Layer 2", {SLOT_A: c2}),
        ], active_index=1))
        with self.assertRaises(validation_reader.Inconclusive):
            self._reader(obj_budget).curves(obj_budget)
        self.assertEqual(c2.iterated, 0)

        # MUST 5(d): Second contributing layer stops on its FIRST playing curve without materializing all curves!
        base_c = _CountingFCurves(self._loc_curves(0.0, 5.0))
        upper_c = _CountingFCurves([_FakeFCurve("location", i % 3, [(1, 1.0)]) for i in range(50)])
        obj_two = self._obj(_make_action([
            _make_layer("Base", {SLOT_A: base_c}),
            _make_layer("Layer 2", {SLOT_A: upper_c}),
        ], active_index=1))
        with self.assertRaises(validation_reader.Inconclusive):
            self._reader(obj_two).curves(obj_two)
        self.assertEqual(upper_c.iterated, 1)

    def test_multi_slot_action_ignores_other_slots_playing_layer2(self):
        base = _make_layer("Base", {SLOT_A: self._loc_curves(0.0, 4.0)})
        layer2 = _make_layer("Layer 2", {SLOT_B: self._loc_curves(0.0, 99.0)})
        obj = self._obj(_make_action([base, layer2], active_index=1), slot=SLOT_A)
        ok, details = validation_checks.evaluate_check(self._reader(obj), self._anim_check(4.0))
        self.assertTrue(ok, details)

    def test_muted_zero_influence_solo_and_muted_solo_layer_rules(self):
        muted = _make_layer("Base", {SLOT_A: self._loc_curves(0.0, 10.0)}, mute=True)
        muted_obj = self._obj(_make_action([muted], active_index=0))
        self.assertEqual(self._reader(muted_obj).curves(muted_obj), [])
        zero = _make_layer("Base", {SLOT_A: self._loc_curves(0.0, 10.0)}, influence=0.0)
        zero_obj = self._obj(_make_action([zero], active_index=0))
        self.assertEqual(self._reader(zero_obj).curves(zero_obj), [])
        layer2 = _make_layer("Layer 2", {SLOT_A: self._loc_curves(0.0, 6.0)}, mix_mode="REPLACE", influence=1.0)
        obj_ml2 = self._obj(_make_action([muted, layer2], active_index=0))
        ok, _ = validation_checks.evaluate_check(self._reader(obj_ml2), self._anim_check(6.0))
        self.assertTrue(ok)
        base_live = _make_layer("Base", {SLOT_A: self._loc_curves(0.0, 10.0)})
        solo_l2 = _make_layer("Layer 2", {SLOT_A: self._loc_curves(0.0, 3.0)}, mix_mode="REPLACE", influence=1.0, solo=True)
        obj_solo = self._obj(_make_action([base_live, solo_l2], active_index=0))
        ok_solo, _ = validation_checks.evaluate_check(self._reader(obj_solo), self._anim_check(3.0))
        self.assertTrue(ok_solo)
        # Soloed non-REPLACE layer above index 0 blends over defaults -> Inconclusive.
        solo_l2_add = _make_layer("Layer 2", {SLOT_A: self._loc_curves(0.0, 3.0)}, mix_mode="ADD", solo=True)
        obj_solo_add = self._obj(_make_action([base_live, solo_l2_add], active_index=0))
        with self.assertRaises(validation_reader.Inconclusive):
            self._reader(obj_solo_add).curves(obj_solo_add)
        muted_solo_l2 = _make_layer("Layer 2", {SLOT_A: self._loc_curves(0.0, 3.0)}, mute=True, solo=True)
        obj_ms = self._obj(_make_action([base_live, muted_solo_l2], active_index=1))
        ok_ms, _ = validation_checks.evaluate_check(self._reader(obj_ms), self._anim_check(10.0))
        self.assertTrue(ok_ms)

    def test_unresolved_custom_property_on_upper_layer_skipped_within_budget(self):
        # MUST 5: Removed custom property & out-of-range array index on an upper layer are skipped, while the
        # curve budget is still charged before iterating.
        base = _make_layer("Base", {SLOT_A: self._loc_curves(0.0, 9.0)})
        upper = _make_layer("Upper", {SLOT_A: [
            _FakeFCurve('["removed_prop"]', 0, [(1, 1.0), (10, 5.0)]),
            _FakeFCurve("location", 4, [(1, 99.0)]),
        ]})
        obj = self._obj(_make_action([base, upper], active_index=1))

        def _resolve(path, coerce=True):
            if path == "location":
                return (0.0, 0.0, 0.0)
            raise ValueError(f"unresolved: {path}")

        obj.path_resolve = _resolve
        ok, details = validation_checks.evaluate_check(self._reader(obj), self._anim_check(9.0))
        self.assertTrue(ok, details)

        # Tiny element budget must refuse before iterating the upper layer's curves.
        upper_c = _CountingFCurves([_FakeFCurve('["removed_prop"]', 0, [(1, 1.0)]) for _ in range(10)])
        obj_tiny = self._obj(_make_action([base, _make_layer("Upper", {SLOT_A: upper_c})], active_index=1))
        obj_tiny.path_resolve = _resolve
        tiny_reader = validation_reader.ValidationReader(NS(objects={self.TARGET: obj_tiny}), max_elements=5)
        with self.assertRaises(validation_reader.Inconclusive):
            tiny_reader.curves(obj_tiny)
        self.assertEqual(upper_c.iterated, 0)

    def test_soloed_empty_nla_track_fails_closed_as_inconclusive(self):
        # MUST 6: Soloed empty NLA track (e.g. after deleting its last strip) suppresses active Action when use_nla=True.
        base = _make_layer("Base", {SLOT_A: self._loc_curves(0.0, 10.0)})
        layer2 = _make_layer("Layer 2", {})
        obj = self._obj(_make_action([base, layer2], active_index=1))
        obj.animation_data.use_nla = True
        obj.animation_data.nla_tracks = [NS(strips=[], mute=False, is_solo=True)]
        with self.assertRaises(validation_reader.Inconclusive):
            self._reader(obj).curves(obj)
        # With use_nla=False, NLA does not suppress the active Action and Base passes.
        obj.animation_data.use_nla = False
        ok, details = validation_checks.evaluate_check(self._reader(obj), self._anim_check(10.0))
        self.assertTrue(ok, details)

    def test_enum_property_without_is_array_resolves_without_attribute_error(self):
        # Round 4 MUST-1: Blender's EnumProperty descriptor (e.g. Display As ``display_type``) has ``is_animatable``
        # and ``type == 'ENUM'`` but NO ``is_array`` attribute. Keying it alongside location must NOT crash.
        enum_prop = NS(type="ENUM", is_animatable=True)   # Deliberately no ``is_array`` attribute!
        str_prop = NS(type="STRING", is_animatable=False)
        loc_prop = NS(type="FLOAT", is_animatable=True, is_array=True, array_length=3)
        bl_rna = NS(properties={"display_type": enum_prop, "name": str_prop, "location": loc_prop})
        bpy_prop = type("bpy_prop", (), {})
        bpy_prop_array = type("bpy_prop_array", (), {"__len__": lambda self: 3, "__getitem__": lambda self, i: 0.0})

        base = _make_layer("Base", {SLOT_A: [
            _FakeFCurve("display_type", 0, [(1, 1.0), (10, 2.0)]),
            *self._loc_curves(0.0, 12.0),
        ]})
        upper = _make_layer("Upper", {SLOT_A: [
            _FakeFCurve('["removed_custom"]', 0, [(1, 5.0)]),
            _FakeFCurve("name", 0, [(1, 0.0)]),
        ]})
        obj = self._obj(_make_action([base, upper], active_index=1))
        obj.bl_rna = bl_rna

        def _resolve(path, coerce=True):
            if path == "display_type":
                if not coerce:
                    p = bpy_prop()
                    p.data = obj
                    return p
                return "WIRE"
            if path == "name":
                if not coerce:
                    p = bpy_prop()
                    p.data = obj
                    return p
                return "Cube"
            if path == "location":
                if not coerce:
                    p = bpy_prop_array()
                    p.data = obj
                    return p
                return (0.0, 0.0, 0.0)
            raise ValueError(f"unresolved: {path}")

        obj.path_resolve = _resolve
        self.assertTrue(motion_layers.curve_resolves(obj, _FakeFCurve("display_type", 0, [(1, 1.0)])))
        self.assertFalse(motion_layers.curve_resolves(obj, _FakeFCurve("name", 0, [(1, 0.0)])))
        self.assertFalse(motion_layers.curve_resolves(obj, _FakeFCurve('["removed_custom"]', 0, [(1, 1.0)])))
        ok, details = validation_checks.evaluate_check(self._reader(obj), self._anim_check(12.0))
        self.assertTrue(ok, details)
        # In-between card key frames must also open cleanly on a rig with a keyed enum property.
        self.assertEqual(_motion_between_card.key_frames(obj), [1, 10])


class MotionConditionsNlaPlaybackTests(unittest.TestCase):
    """Round 4 MUST-2: Destination NLA playback guard at admission and handover (independent of control-rig plan)."""

    def test_nla_playback_refused_at_admission_and_handover_for_fk_rest_rig(self):
        JobRequestError = _job_motion.JobRequestError
        ad = NS(use_nla=True, use_tweak_mode=False, nla_tracks=[], drivers=[], action=None, action_slot=None)
        data = NS(pose_position="POSE", animation_data=None)
        rig = NS(name="FKRestRig", data=data, animation_data=ad)
        scene = NS(render=NS(fps=24, fps_base=1.0, frame_map_old=100, frame_map_new=100))
        runner = NS(target=rig, scene=scene, plan=None, work=NS(fps=24.0, rate=(24, 1.0), rate_disturbed=None))

        with mock.patch.dict(sys.modules, {"angelo_agent.job_motion": _job_motion}):
            # Initially clean: admission & handover hold() both pass.
            _motion_conditions.refuse_nla_playback(rig, rig.name)
            _motion_conditions.hold(runner)

            # Solo an empty NLA track AFTER staging on an FK rig at rest pose -> hold() MUST refuse with template!
            ad.nla_tracks = [NS(strips=[], mute=False, is_solo=True)]
            with self.assertRaises(JobRequestError) as cm:
                _motion_conditions.hold(runner)
            self.assertEqual(cm.exception.code, "VALIDATION")
            self.assertIn("NLA", str(cm.exception))
            self.assertEqual(getattr(cm.exception, "template", None), _motion_conditions.NLA_SUPPRESSED)
            self.assertEqual(getattr(cm.exception, "fields", None), {"name": "FKRestRig"})

            # Active unmuted NLA strip with use_nla=True -> refused as UNSUPPORTED with FK/control-rig template.
            ad.nla_tracks = [NS(strips=[NS(action=None)], mute=False, is_solo=False)]
            with self.assertRaises(JobRequestError) as cm2:
                _motion_conditions.refuse_nla_playback(rig, rig.name)
            self.assertEqual(cm2.exception.code, "UNSUPPORTED")
            self.assertEqual(getattr(cm2.exception, "template", None), _motion_conditions.NLA_TRACKS_PLAY)
            self.assertIn("control rigs", str(cm2.exception))

            # Muted unsoloed NLA stash track does NOT suppress active Action -> allowed.
            ad.nla_tracks = [NS(strips=[NS(action=None)], mute=True, is_solo=False)]
            _motion_conditions.hold(runner)

            # NLA tweak mode -> refused as VALIDATION.
            ad.use_tweak_mode = True
            with self.assertRaises(JobRequestError) as cm3:
                _motion_conditions.hold(runner)
            self.assertEqual(cm3.exception.code, "VALIDATION")
            ad.use_tweak_mode = False

            # With use_nla=False, a soloed empty track does not suppress active Action -> allowed.
            ad.use_nla = False
            ad.nla_tracks = [NS(strips=[], mute=False, is_solo=True)]
            _motion_conditions.hold(runner)


class HandGrabKeysLayerTests(unittest.TestCase):
    """Round 4 MUST-4: Hand Grab routes writes to the absolute destination bag and enforces cross-layer slot budgets."""

    def _armature(self, action, *, slot=SLOT_A, nla_tracks=(), use_nla=True, use_tweak_mode=False,
                  blend="REPLACE", influence=1.0, last_slot=""):
        ad = NS(action=action, action_slot=slot, drivers=[], nla_tracks=list(nla_tracks),
                use_nla=use_nla, use_tweak_mode=use_tweak_mode,
                action_blend_type=blend, action_influence=influence, last_slot_identifier=last_slot)
        pb = NS(name="LeftHandIndex1", rotation_mode="QUATERNION")
        return NS(name="ArmatureA", animation_data=ad, pose=NS(bones={"LeftHandIndex1": pb}))

    def test_empty_active_offset_layer_routes_preflight_and_flush_to_base_layer(self):
        RefusalError = _hand_grab_keys.RefusalError
        path = 'pose.bones["LeftHandIndex1"].rotation_quaternion'
        base_curves = [_FakeFCurve(path, i, [(1, 1.0 if i == 0 else 0.0)]) for i in range(4)]
        base = _make_layer("Base", {SLOT_A: base_curves})
        offset = _make_layer("Offset", {}, mix_mode="OFFSET")
        action = _make_action([base, offset], active_index=1, slots=[SLOT_A])
        arm = self._armature(action)

        # Active layer is empty Offset: absolute_channelbag + flush must target Base, keeping Offset empty!
        self.assertIs(anim_channels.absolute_channelbag(arm, ensure=True), base.strips[0].channelbag(SLOT_A))
        _hand_grab_keys.check_keying_preflight(arm, ["LeftHandIndex1"])
        buf = {(path, i, "LeftHandIndex1"): [(5.0, 0.5)] for i in range(4)}
        _hand_grab_keys.flush_rotation_keys(arm, buf)
        self.assertIsNone(offset.strips[0].channelbag(SLOT_A))
        self.assertEqual(len(base.strips[0].channelbag(SLOT_A).fcurves.find(path, index=0).keyframe_points), 2)

        # Locked curve on Base is caught by preflight even while empty Offset is active!
        base.strips[0].channelbag(SLOT_A).fcurves.find(path, index=0).lock = True
        with self.assertRaises(RefusalError) as cm:
            _hand_grab_keys.check_keying_preflight(arm, ["LeftHandIndex1"])
        self.assertEqual(cm.exception.code, "VALIDATION")
        base.strips[0].channelbag(SLOT_A).fcurves.find(path, index=0).lock = False

        # Playing curve on Offset refuses BOTH preflight (RefusalError VALIDATION w/ ACTION_LAYERED) and flush!
        offset_bag = offset.strips[0].channelbag(SLOT_A, ensure=True)
        offset_bag.fcurves.append(_FakeFCurve(path, 0, [(1, 0.2)]))
        with self.assertRaises(RefusalError) as cm_pre:
            _hand_grab_keys.check_keying_preflight(arm, ["LeftHandIndex1"])
        self.assertEqual(cm_pre.exception.code, "VALIDATION")
        self.assertIn("ACTION_LAYERED", str(cm_pre.exception))
        with self.assertRaises(anim_channels.AnimationError) as cm_fl:
            _hand_grab_keys.flush_rotation_keys(arm, buf)
        self.assertEqual(cm_fl.exception.code, "ACTION_LAYERED")

    def test_cross_layer_key_and_channel_budgets_count_stored_muted_layers(self):
        RefusalError = _hand_grab_keys.RefusalError
        path = 'pose.bones["LeftHandIndex1"].rotation_quaternion'
        # Muted upper layer carries 7,996 keys; adding 8 new keys on Base pushes the slot to 8,004 > MAX_KEYS (8,000)!
        base = _make_layer("Base", {SLOT_A: [_FakeFCurve(path, 0, [(1, 1.0)])]})
        heavy_pts = [(float(f), 0.0) for f in range(1, 2000)]
        muted_keys = _make_layer("MutedHeavy", {SLOT_A: [_FakeFCurve("location", i, heavy_pts) for i in range(4)]}, mute=True)
        arm_k = self._armature(_make_action([base, muted_keys], active_index=0, slots=[SLOT_A]))
        buf_k = {(path, i, "LeftHandIndex1"): [(10.0, 0.2), (11.0, 0.3)] for i in range(4)}
        with self.assertRaises(RefusalError) as cm_k:
            _hand_grab_keys.flush_rotation_keys(arm_k, buf_k)
        self.assertEqual(cm_k.exception.code, "LIMIT_EXCEEDED")
        self.assertIn("TOO_MANY_KEYS", str(cm_k.exception))
        # Refused BEFORE mutating Base!
        self.assertEqual(len(base.strips[0].channelbag(SLOT_A).fcurves), 1)

        # Muted upper layer carries 1,022 channels; adding 3 new channels on Base pushes the slot to 1,026 > 1,024!
        base2 = _make_layer("Base", {SLOT_A: [_FakeFCurve(path, 0, [(1, 1.0)])]})
        many_ch = [_FakeFCurve(f'["p{i}"]', 0, [(1, 0.0)]) for i in range(1022)]
        muted_ch = _make_layer("MutedChannels", {SLOT_A: many_ch}, mute=True)
        arm_c = self._armature(_make_action([base2, muted_ch], active_index=0, slots=[SLOT_A]))
        with self.assertRaises(RefusalError) as cm_c:
            _hand_grab_keys.flush_rotation_keys(arm_c, buf_k)
        self.assertEqual(cm_c.exception.code, "LIMIT_EXCEEDED")
        self.assertIn("TOO_MANY_CHANNELS", str(cm_c.exception))
        self.assertEqual(len(base2.strips[0].channelbag(SLOT_A).fcurves), 1)

    def test_hand_grab_refuses_soloed_empty_nla_track_and_muted_solo_layer_does_not_block(self):
        RefusalError = _hand_grab_keys.RefusalError
        path = 'pose.bones["LeftHandIndex1"].rotation_quaternion'
        base = _make_layer("Base", {SLOT_A: [_FakeFCurve(path, 0, [(1, 1.0)])]})
        muted_solo = _make_layer("MutedSolo", {SLOT_A: [_FakeFCurve(path, 0, [(1, 0.5)])]}, mute=True, solo=True)
        # Muted+solo upper layer does NOT silence Base -> preflight admits!
        arm_ok = self._armature(_make_action([base, muted_solo], active_index=1, slots=[SLOT_A]))
        _hand_grab_keys.check_keying_preflight(arm_ok, ["LeftHandIndex1"])
        # Soloed empty NLA track suppresses active Action -> BOTH preflight & flush refuse!
        arm_nla = self._armature(_make_action([base], active_index=0, slots=[SLOT_A]),
                                 nla_tracks=[NS(strips=[], mute=False, is_solo=True)])
        with self.assertRaises(RefusalError) as cm_nla:
            _hand_grab_keys.check_keying_preflight(arm_nla, ["LeftHandIndex1"])
        self.assertEqual(cm_nla.exception.code, "UNSUPPORTED")
        with self.assertRaises(RefusalError):
            _hand_grab_keys.flush_rotation_keys(arm_nla, {(path, 0, "LeftHandIndex1"): [(2.0, 0.5)]})

    def test_hand_grab_native_bottom_faded_offset_use_nla_off_scoped_drivers_and_helpers(self):
        # Round 5 MUST-2 & MUST-3:
        # 1. 50% OFFSET layer at the bottom with other layer muted is admitted (action_layers.cc:419).
        # 2. Saved Action blend/influence with use_nla=False (or no active NLA strips) is admitted (anim_sys.cc:3758).
        # 3. Unrelated drivers (e.g. Rigify IK/FK switches) are admitted while a driver on a keyed finger refuses.
        # 4. check_time_map, register_followed_keys, and loc/scale snapshot rollback exist and work.
        RefusalError = _hand_grab_keys.RefusalError
        path = 'pose.bones["LeftHandIndex1"].rotation_quaternion'
        off50 = _make_layer("Off50", {SLOT_A: [_FakeFCurve(path, 0, [(1, 1.0)])]}, mix_mode="OFFSET", influence=0.5)
        muted_top = _make_layer("OldBase", {SLOT_A: [_FakeFCurve(path, 0, [(1, 0.2)])]}, mute=True)
        arm = self._armature(
            _make_action([off50, muted_top], active_index=0, slots=[SLOT_A]),
            use_nla=False, blend="ADD", influence=0.25,
        )
        arm.animation_data.drivers.append(NS(data_path='pose.bones["torso"]["IK_FK"]'))
        _hand_grab_keys.check_keying_preflight(arm, ["LeftHandIndex1"])
        # Driver on the finger rotation itself MUST still refuse!
        arm.animation_data.drivers.append(NS(data_path=path))
        with self.assertRaises(RefusalError) as cm_drv:
            _hand_grab_keys.check_keying_preflight(arm, ["LeftHandIndex1"])
        self.assertEqual(cm_drv.exception.code, "UNSUPPORTED")
        arm.animation_data.drivers.pop()
        # check_time_map refuses stretched time and allows equal map.
        _hand_grab_keys.check_time_map(NS(render=NS(frame_map_old=100, frame_map_new=100)))
        with self.assertRaises(RefusalError) as cm_tm:
            _hand_grab_keys.check_time_map(NS(render=NS(frame_map_old=100, frame_map_new=200)))
        self.assertEqual(cm_tm.exception.code, "UNSUPPORTED")
        # register_followed_keys records exact paths in kept_values.FOLLOW.
        from angelo_agent import kept_values
        ctx = NS(extras={})
        _hand_grab_keys.register_followed_keys(ctx, "ref1", {(path, 0, "LeftHandIndex1"): [(1.0, 1.0)]})
        self.assertEqual(ctx.extras[kept_values.FOLLOW]["ref1"], [path])
        # snapshot_live_armature / restore_live_armature round-trips location & scale as well as rotations.
        pb = arm.pose.bones["LeftHandIndex1"]
        pb.rotation_quaternion, pb.rotation_euler, pb.rotation_axis_angle = (1, 0, 0, 0), (0, 0, 0), (0, 0, 1, 0)
        pb.location, pb.scale = (0.1, 0.2, 0.3), (1.1, 1.2, 1.3)
        class _Bones(dict):
            def __iter__(self):
                return iter(self.values())

        arm.pose.bones = _Bones({"LeftHandIndex1": pb})
        snap = _hand_grab_keys.snapshot_live_armature(arm)
        pb.location, pb.scale = (9.0, 9.0, 9.0), (2.0, 2.0, 2.0)
        _hand_grab_keys.restore_live_armature(arm, snap)
        self.assertEqual(tuple(pb.location), (0.1, 0.2, 0.3))
        self.assertEqual(tuple(pb.scale), (1.1, 1.2, 1.3))
        # Round 6 MUST-3: shared execute_grab entry point calls K.check_time_map and K.register_followed_keys.
        import ast
        src = (ROOT / "scripts/addons_core/angelo_agent/hand_grab_ops.py").read_text(encoding="utf-8")
        tree = ast.parse(src)
        exec_fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "execute_grab")
        calls = {
            f"{n.func.value.id}.{n.func.attr}"
            for n in ast.walk(exec_fn)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and isinstance(n.func.value, ast.Name)
        }
        self.assertIn("K.check_time_map", calls)
        self.assertIn("K.register_followed_keys", calls)

    def test_r7_hand_grab_preview_commit_time_map_check(self):
        # Round 7 MUST-1: keyed Hand Grab PREVIEW -> Time Stretching changed before commit -> STALE_SETTING.
        from angelo_agent.program_jobs import ProgramError
        eq100 = NS(render=NS(frame_map_old=100, frame_map_new=100))
        eq200 = NS(render=NS(frame_map_old=200, frame_map_new=200))
        stretch = NS(render=NS(frame_map_old=100, frame_map_new=200))
        # Unflagged extras (unkeyed grab) are untouched even under stretched time.
        _hand_grab_keys.check_commit_time_map(stretch, {})
        extras = {_hand_grab_keys.KEYED_TIME_MAP: True}
        # Equal maps (including equal 200/200) keep exact 1:1 scene->action mapping.
        _hand_grab_keys.check_commit_time_map(eq100, extras, eq100)
        _hand_grab_keys.check_commit_time_map(eq200, extras, eq100)
        # Live scene changed to unequal Time Stretching after preview -> STALE_SETTING.
        with self.assertRaises(ProgramError) as cm_live:
            _hand_grab_keys.check_commit_time_map(stretch, extras, eq100)
        self.assertEqual(cm_live.exception.code, "STALE_SETTING")
        # Stage scene stretched in-program -> STALE_SETTING.
        with self.assertRaises(ProgramError) as cm_stage:
            _hand_grab_keys.check_commit_time_map(eq100, extras, stretch)
        self.assertEqual(cm_stage.exception.code, "STALE_SETTING")
        # Missing scene -> STALE_SETTING.
        with self.assertRaises(ProgramError) as cm_none:
            _hand_grab_keys.check_commit_time_map(None, extras, eq100)
        self.assertEqual(cm_none.exception.code, "STALE_SETTING")
        # Shared stage_time_map.check (invoked by program_final_checks.final_checks) also refuses both live and stage stretch.
        from angelo_agent import stage_time_map
        stage_time_map.check(eq100, extras, eq100)
        stage_time_map.check(eq200, extras, eq100)
        with self.assertRaises(ProgramError) as cm_st_live:
            stage_time_map.check(stretch, extras, eq100)
        self.assertEqual(cm_st_live.exception.code, "STALE_SETTING")
        with self.assertRaises(ProgramError) as cm_st_stage:
            stage_time_map.check(eq100, extras, stretch)
        self.assertEqual(cm_st_stage.exception.code, "STALE_SETTING")
        # AST wiring: execute_grab sets KEYED_TIME_MAP and ProgramVerificationMixin.final_checks -> program_final_checks calls stage_time_map.check.
        ops_src = (ROOT / "scripts/addons_core/angelo_agent/hand_grab_ops.py").read_text(encoding="utf-8")
        ver_src = (ROOT / "scripts/addons_core/angelo_agent/program_verification.py").read_text(encoding="utf-8")
        fc_src = (ROOT / "scripts/addons_core/angelo_agent/program_final_checks.py").read_text(encoding="utf-8")
        self.assertIn("K.KEYED_TIME_MAP", ops_src)
        ver_tree = ast.parse(ver_src)
        cls = next(n for n in ver_tree.body if isinstance(n, ast.ClassDef) and n.name == "ProgramVerificationMixin")
        ver_fn = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == "final_checks")
        self.assertIn("program_final_checks", ast.unparse(ver_fn))
        fc_tree = ast.parse(fc_src)
        fc_fn = next(n for n in fc_tree.body if isinstance(n, ast.FunctionDef) and n.name == "final_checks")
        self.assertIn("stage_time_map.check", ast.unparse(fc_fn))


class L5AndUiUxAuditRegressionTests(unittest.TestCase):
    """Regression suite for all v2.4.0 RC1 L5 (L5-01..L5-11) & MotionCard UI/UX P0 audit findings."""

    mw = _motion_world

    def _rig(self, action=None, slot=SLOT_A, *, name="Rig", pose_bones=None, parent=None,
             parent_type="OBJECT", scale=(1.0, 1.0, 1.0), matrix_world=None, ik_solver="LEGACY",
             obj_type="ARMATURE", data=None):
        ident = _FakeMatrix()
        world = matrix_world if matrix_world is not None else _FakeMatrix([
            [scale[0], 0, 0, 0], [0, scale[1], 0, 0], [0, 0, scale[2], 0], [0, 0, 0, 1],
        ])
        ad = NS(action=action, action_slot=slot, drivers=[], nla_tracks=[], use_nla=False) if action is not None else None
        return NS(
            name=name, type=obj_type, parent=parent, parent_type=parent_type, parent_bone="",
            constraints=[], animation_data=ad, modifiers=[], rigid_body=None,
            pose=NS(bones=pose_bones if pose_bones is not None else [], ik_solver=ik_solver),
            data=data if data is not None else NS(bones={}, animation_data=None, pose_position="POSE"),
            scale=scale, delta_scale=(1.0, 1.0, 1.0),
            matrix_world=world, matrix_parent_inverse=ident,
        )

    def test_l5_01_strict_equivariance_for_child_of_armature_ik_and_itasc(self):
        s2 = math.sqrt(0.5)
        sheared = _FakeMatrix([[2.0 * s2, -2.0 * s2, 0, 0], [s2, s2, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]])
        trans_parent = self._rig(_make_action([_make_layer("Base", {SLOT_A: [
            _FakeFCurve("location", 0, [(1, 0.0), (10, 10.0)]),
        ]})]), name="MovingParent")

        # CHILD_OF: WORLD/WORLD and POSE/LOCAL MUST be refused; POSE/WORLD, LOCAL/WORLD, LOCAL_WITH_PARENT/WORLD admitted.
        child_axes = {f"use_{p}_{a}": True for p in ("location", "rotation", "scale") for a in "xyz"}
        for bad_own, bad_tar in (("WORLD", "WORLD"), ("POSE", "LOCAL"), ("CUSTOM", "WORLD")):
            co = NS(name="ChildOf", type="CHILD_OF", enabled=True, influence=1.0,
                    owner_space=bad_own, target_space=bad_tar, target=None, subtarget="H1",
                    space_object=None, **child_axes)
            rig_mv = self._rig(None, parent=trans_parent, pose_bones=[NS(name="B", constraints=[co])])
            co.target = rig_mv
            self.assertIsNotNone(self.mw.unbounded(rig_mv, replacing=True), (bad_own, bad_tar))
            rig_sh = self._rig(None, matrix_world=sheared, pose_bones=[NS(name="B", constraints=[co])])
            co.target = rig_sh
            self.assertIsNotNone(self.mw.unbounded(rig_sh, replacing=True), (bad_own, bad_tar))
        for ok_own in ("POSE", "LOCAL", "LOCAL_WITH_PARENT"):
            co = NS(name="ChildOf", type="CHILD_OF", enabled=True, influence=1.0,
                    owner_space=ok_own, target_space="WORLD", target=None, subtarget="H1",
                    space_object=None, **child_axes)
            rig_mv = self._rig(None, parent=trans_parent, pose_bones=[NS(name="B", constraints=[co])])
            co.target = rig_mv
            self.assertIsNone(self.mw.unbounded(rig_mv, replacing=True), ok_own)

        # ARMATURE: owner_space != 'WORLD' MUST be refused under moving/sheared; owner_space='WORLD' admitted.
        arm_pose = NS(name="Arm", type="ARMATURE", enabled=True, influence=1.0, owner_space="POSE",
                      target_space="WORLD", space_object=None, use_bone_envelopes=False,
                      use_deform_preserve_volume=False, targets=[])
        rig_arm = self._rig(None, parent=trans_parent, pose_bones=[NS(name="B", constraints=[arm_pose])])
        arm_pose.targets = [NS(target=rig_arm, subtarget="H1", weight=1.0)]
        self.assertIsNotNone(self.mw.unbounded(rig_arm, replacing=True))
        arm_pose.owner_space = "WORLD"
        self.assertIsNone(self.mw.unbounded(rig_arm, replacing=True))

        # IK: target_space != 'WORLD' (POSE/POSE) refused; ITASC solver refused when moving/sheared; LEGACY/WORLD admitted.
        ik_pose = NS(name="IK", type="IK", enabled=True, influence=1.0, owner_space="POSE", target_space="POSE",
                     target=None, subtarget="Goal", pole_target=None, space_object=None)
        rig_ik = self._rig(None, parent=trans_parent, pose_bones=[NS(name="Shin", constraints=[ik_pose])])
        ik_pose.target = rig_ik
        self.assertIsNotNone(self.mw.unbounded(rig_ik, replacing=True))
        ik_pose.target_space = "WORLD"
        self.assertIsNone(self.mw.unbounded(rig_ik, replacing=True))
        rig_itasc_mv = self._rig(None, parent=trans_parent, pose_bones=[NS(name="Shin", constraints=[ik_pose])],
                                 ik_solver="ITASC")
        ik_pose.target = rig_itasc_mv
        self.assertIsNotNone(self.mw.unbounded(rig_itasc_mv, replacing=True))
        rig_itasc_sh = self._rig(None, matrix_world=sheared, pose_bones=[NS(name="Shin", constraints=[ik_pose])],
                                 ik_solver="ITASC")
        ik_pose.target = rig_itasc_sh
        self.assertIsNotNone(self.mw.unbounded(rig_itasc_sh, replacing=True))
        # Static unsheared iTaSC IK is still admitted (W_work == W_live).
        rig_itasc_still = self._rig(None, pose_bones=[NS(name="Shin", constraints=[ik_pose])], ik_solver="ITASC")
        ik_pose.target = rig_itasc_still
        self.assertIsNone(self.mw.unbounded(rig_itasc_still, replacing=True))

    def test_l5_02_curve_plays_checks_is_valid_and_group_mute_and_refuse_muted_base(self):
        c_disabled = _FakeFCurve("location", 0, [(1, 1.0)], is_valid=False)
        self.assertFalse(anim_channels.curve_plays(c_disabled))
        c_grp_muted = _FakeFCurve("location", 0, [(1, 1.0)])
        c_grp_muted.group = NS(name="Grp", mute=True)
        self.assertFalse(anim_channels.curve_plays(c_grp_muted))
        c_grp_ok = _FakeFCurve("location", 0, [(1, 1.0)])
        c_grp_ok.group = NS(name="Grp", mute=False)
        self.assertTrue(anim_channels.curve_plays(c_grp_ok))

        # Muted-group upper REPLACE scale curve must NOT mask Base's playing scale curve.
        base = _make_layer("Base", {SLOT_A: [_FakeFCurve("scale", 0, [(1, 2.0), (10, 2.0)])]})
        upper_c = _FakeFCurve("scale", 0, [(1, 0.5), (10, 0.5)])
        upper_c.group = NS(name="MutedGrp", mute=True)
        upper = _make_layer("Replace", {SLOT_A: [upper_c]}, mix_mode="REPLACE", influence=1.0)
        rig = self._rig(_make_action([base, upper], active_index=1))
        self.assertAlmostEqual(self.mw.of(rig, (1, 10), 1.0).stretch(10), 2.0, places=6)

        # refuse_muted_base catches existing muted-group curve, disabled curve, and newly targeted muted Base group.
        bag = _FakeBag([c_grp_muted])
        bag.groups["MutedNew"] = NS(name="MutedNew", mute=True)
        curves_map = {("location", 0): c_grp_muted}
        with self.assertRaises(ValueError):
            motion_layers.refuse_muted_base(bag, curves_map, {("location", 0): ("Grp", [(5, 1.0)], 1.0, 1.0)})
        with self.assertRaises(ValueError):
            motion_layers.refuse_muted_base(bag, {("location", 1): c_disabled},
                                            {("location", 1): ("", [(5, 1.0)], 1.0, 1.0)})
        with self.assertRaises(ValueError):
            motion_layers.refuse_muted_base(bag, {}, {("location", 2): ("MutedNew", [(5, 1.0)], 1.0, 1.0)})

    def test_l5_03_outside_targets_in_local_space_parent_chain_moves_and_extra_constraints(self):
        # 1. External animated target in LOCAL/LOCAL space (uses_world=False) MUST be refused!
        ext_mv = self._rig(_make_action([_make_layer("Base", {SLOT_A: [
            _FakeFCurve("location", 0, [(1, 0.0), (10, 5.0)]),
        ]})]), name="MovingTarget")
        cl_local = NS(name="CopyLoc", type="COPY_LOCATION", enabled=True, influence=1.0,
                      owner_space="LOCAL", target_space="LOCAL", target=ext_mv, subtarget="", space_object=None)
        rig = self._rig(None, pose_bones=[NS(name="B", constraints=[cl_local])])
        self.assertIsNotNone(self.mw.unbounded(rig, replacing=True))

        # 2. Static external target parented to an animated ancestor -> _moves walks _chain(obj) -> refused!
        ext_child = self._rig(None, name="StaticChild", parent=ext_mv)
        self.assertTrue(self.mw._moves(ext_child))
        cl_local.target = ext_child
        self.assertIsNotNone(self.mw.unbounded(rig, replacing=True))

        # 3. SHRINKWRAP with project_axis_space='CUSTOM' and moving space_object, plus deforming target!
        static_mesh = self._rig(None, name="MeshTarget", obj_type="MESH",
                                data=NS(shape_keys=None, animation_data=None))
        sw = NS(name="Shrink", type="SHRINKWRAP", enabled=True, influence=1.0, owner_space="WORLD",
                target_space="WORLD", target=static_mesh, subtarget="", project_axis_space="CUSTOM",
                space_object=ext_child, space_subtarget="")
        self.assertIn((ext_child, ""), self.mw._targets(sw))
        rig_sw = self._rig(None, pose_bones=[NS(name="B", constraints=[sw])])
        self.assertIsNotNone(self.mw.unbounded(rig_sw, replacing=True))
        # Deforming mesh target on GEOMETRY_ATTRIBUTE -> refused via _deforms!
        deforming_mesh = self._rig(None, name="DefMesh", obj_type="MESH",
                                   data=NS(shape_keys=NS(animation_data=NS(action=object(), drivers=[], nla_tracks=[],
                                                                           use_nla=False)),
                                           animation_data=None))
        ga = NS(name="GeoAttr", type="GEOMETRY_ATTRIBUTE", enabled=True, influence=1.0,
                owner_space="WORLD", target_space="WORLD", target=deforming_mesh, subtarget="", space_object=None)
        rig_ga = self._rig(None, pose_bones=[NS(name="B", constraints=[ga])])
        self.assertIsNotNone(self.mw.unbounded(rig_ga, replacing=True))

        # 4. FOLLOW_TRACK / OBJECT_SOLVER / CAMERA_SOLVER -> covered in targets() & refused by unbounded().
        cam = self._rig(None, name="Cam", obj_type="CAMERA")
        for ctype in ("FOLLOW_TRACK", "OBJECT_SOLVER", "CAMERA_SOLVER"):
            ft = NS(name=ctype, type=ctype, enabled=True, influence=1.0, camera=cam, depth_object=None, object="")
            self.assertIn((cam, ""), self.mw._targets(ft))
            rig_ft = self._rig(None, pose_bones=[NS(name="B", constraints=[ft])])
            self.assertIsNotNone(self.mw.unbounded(rig_ft, replacing=True))

    def test_l5_04_read_curves_inside_preserves_renamed_slot_and_dest_slot_explicit_none(self):
        # 1. read_curves_inside does NOT mutate ad.action when already bound (preserves renamed Blender 5 slot).
        renamed = _FakeSlot("OBRenamed", 77, "Renamed")
        other = _FakeSlot("OBOther", 88, "Other")
        act = _make_action([_make_layer("Base", {renamed: [_FakeFCurve("location", 0, [(1, 0.0), (5, 2.0), (10, 4.0)])]})],
                           active_index=0, slots=[other, renamed])

        class _StrictAD:
            def __init__(self, action, slot):
                self._action = action
                self.action_slot = slot
                self.assigns = 0

            @property
            def action(self):
                return self._action

            @action.setter
            def action(self, value):
                self.assigns += 1
                self._action = value
                # Mimic Blender 5 clearing/auto-matching slot on action assignment!
                self.action_slot = other

        ad_same = _StrictAD(act, renamed)
        out = motion_layers.read_curves_inside(NS(animation_data=ad_same), act, 1, 10)
        self.assertEqual(ad_same.assigns, 0)
        self.assertIs(ad_same.action_slot, renamed)
        self.assertIn(("location", 0), out)

        # When switching to a different action, BOTH keep_action AND keep_slot are restored in finally!
        other_act = _make_action([_make_layer("Base", {other: [_FakeFCurve("location", 1, [(1, 0.0), (5, 3.0), (10, 6.0)])]})],
                                 active_index=0, slots=[other])
        ad_diff = _StrictAD(act, renamed)
        out2 = motion_layers.read_curves_inside(NS(animation_data=ad_diff), other_act, 1, 10)
        self.assertIs(ad_diff.action, act)
        self.assertIs(ad_diff.action_slot, renamed)
        self.assertIn(("location", 1), out2)

        # 2. _dest_slot with explicit None MUST return None (never slots[0]!), so foreign slot never exempts live edits.
        foreign_slot = _FakeSlot("OBForeign", 5, "Foreign")
        loc_path = 'pose.bones["Hips"].location'
        single_slot_act = _make_action([_make_layer("Base", {foreign_slot: [_FakeFCurve(loc_path, 0, [(1, 0.0)])]})],
                                       active_index=0, slots=[foreign_slot])
        pb = NS(name="Hips", location=(0, 0, 0), rotation_quaternion=(1, 0, 0, 0),
                rotation_euler=(0, 0, 0), rotation_axis_angle=(0, 0, 1, 0), scale=(1, 1, 1))
        rig = NS(animation_data=NS(action=single_slot_act, action_slot=None, drivers=[], nla_tracks=[], use_nla=False),
                 pose=NS(bones=[pb]))
        self.assertIsNone(_motion_revision._dest_slot(rig, single_slot_act, None))
        before = _motion_revision.pose_values(rig)
        pb.location = (1.0, 0.0, 0.0)
        self.assertEqual(_motion_revision.unkeyed_changed(before, rig, single_slot_act, None), [loc_path])

    def test_l5_05_rotation_mode_rigid_body_and_curve_path_parent_refused(self):
        # Keyed rotation_mode marks object as moving.
        rot_mode_act = _make_action([_make_layer("Base", {SLOT_A: [_FakeFCurve("rotation_mode", 0, [(1, 0.0), (10, 1.0)])]})])
        rig_rm = self._rig(rot_mode_act)
        self.assertTrue(self.mw._object_moves(rig_rm))

        # rigid_body carrier refused in _object_moves and unbounded.
        rig_rb = self._rig(None)
        rig_rb.rigid_body = NS(type="ACTIVE")
        self.assertTrue(self.mw._object_moves(rig_rb))
        self.assertIn("rigid body", self.mw.unbounded(rig_rb) or "")

        # CURVE parent with use_path=True (including path-radius animated eval_time) refused; use_path=False admitted.
        curve_p = self._rig(None, name="Rail", obj_type="CURVE",
                            data=NS(use_path=True, use_radius=True, animation_data=None))
        rig_cp = self._rig(None, parent=curve_p)
        self.assertTrue(self.mw._object_moves(rig_cp))
        self.assertIn("curve path", self.mw.unbounded(rig_cp) or "")
        curve_p.data.use_path = False
        self.assertFalse(self.mw._object_moves(rig_cp))
        self.assertIsNone(self.mw.unbounded(rig_cp))

    def test_l5_06_action_print_covers_unbagged_layers_solo_and_index0_insertion(self):
        base = _make_layer("Base", {SLOT_A: []})
        empty_top = _make_layer("EmptyTop", None)
        act = _make_action([base, empty_top], active_index=0, slots=[SLOT_A])
        act.session_uid = 123
        act.use_frame_range = False
        act.use_cyclic = False
        act.frame_start, act.frame_end = 1.0, 20.0
        rig = self._rig(act, slot=SLOT_A)
        p0 = _motion_revision.action_print(rig)
        # Toggling solo=True on un-bagged layer changes action_print!
        act.layers[1].solo = True
        p1 = _motion_revision.action_print(rig)
        self.assertNotEqual(p0, p1)
        act.layers[1].solo = False
        # Inserting an un-bagged layer at index 0 changes action_print!
        act2 = _make_action([_make_layer("NewBottom", None), base, empty_top], active_index=0, slots=[SLOT_A])
        act2.session_uid, act2.use_frame_range, act2.use_cyclic = 123, False, False
        act2.frame_start, act2.frame_end = 1.0, 20.0
        p2 = _motion_revision.action_print(self._rig(act2, slot=SLOT_A))
        self.assertNotEqual(p0, p2)

    def test_l5_07_tweak_storage_legacy_fcurves_and_unified_nla_checks(self):
        # _animated_pose_position catches action_tweak_storage & legacy fcurves.
        tweak_act = _make_action([_make_layer("Base", {SLOT_A: [_FakeFCurve("pose_position", 0, [(1, 0.0)])]})])
        data_tw = NS(animation_data=NS(drivers=[], action=None, action_tweak_storage=tweak_act,
                                       use_nla=False, use_tweak_mode=True, nla_tracks=[]))
        self.assertTrue(_motion_conditions._animated_pose_position(data_tw))
        legacy_act = NS(layers=[], fcurves=[_FakeFCurve("pose_position", 0, [(1, 0.0)])])
        data_leg = NS(animation_data=NS(drivers=[], action=legacy_act, action_tweak_storage=None,
                                        use_nla=False, use_tweak_mode=False, nla_tracks=[]))
        self.assertTrue(_motion_conditions._animated_pose_position(data_leg))

        # Unified NLA checks cover target.data, stale action_tweak_storage, nla_animated, and honor use_nla=False.
        rig_data_nla = self._rig(None, data=NS(
            bones={}, pose_position="POSE",
            animation_data=NS(action=None, action_slot=None, action_tweak_storage=None, use_tweak_mode=False,
                              use_nla=True, drivers=[], nla_tracks=[NS(name="T", mute=False, is_solo=False,
                                                                       strips=[NS(action=None, strips=[])])]),
        ))
        with mock.patch.dict(sys.modules, _fake_blender_modules()):
            with self.assertRaises(_job_motion.JobRequestError):
                _motion_conditions.refuse_nla_playback(rig_data_nla, "Rig")
            self.assertIn("NLA strips", self.mw.unbounded(rig_data_nla) or "")

            # Stale action_tweak_storage (even with use_tweak_mode=False and use_nla=False) refuses everywhere!
            rig_stale_tw = self._rig(None)
            rig_stale_tw.animation_data = NS(action=None, action_slot=None, action_tweak_storage=object(),
                                             use_tweak_mode=False, use_nla=False, drivers=[], nla_tracks=[])
            with self.assertRaises(_job_motion.JobRequestError):
                _motion_conditions.refuse_nla_playback(rig_stale_tw, "Rig")
            self.assertIn("tweak", self.mw.unbounded(rig_stale_tw) or "")

            # use_nla=False bypasses unmuted strips in refuse_nla_playback and unbounded!
            rig_nla_off = self._rig(None)
            rig_nla_off.animation_data = NS(action=None, action_slot=None, action_tweak_storage=None,
                                            use_tweak_mode=False, use_nla=False, drivers=[],
                                            nla_tracks=[NS(name="T", mute=False, is_solo=False,
                                                           strips=[NS(action=None, strips=[])])])
            _motion_conditions.refuse_nla_playback(rig_nla_off, "Rig")
            self.assertIsNone(self.mw.unbounded(rig_nla_off))

    def test_l5_08_to_l5_11_copy_rig_strip_takes_over_curve_resolves_rig_print_and_nan_curve_max(self):
        # L5-09: takes_over ignores dormant muted NLA stash tracks (effective_nla=True), and nla_animated covers legacy/tweak!
        c_path = 'pose.bones["Hips"].constraints["Copy"].influence'
        stash_act = _make_action([_make_layer("Base", {SLOT_A: [_FakeFCurve(c_path, 0, [(1, 1.0)])]})])
        con = NS(name="Copy", type="COPY_LOCATION", enabled=True, influence=0.0)
        rig_fk = self._rig(None, pose_bones=[NS(name="Hips", constraints=[con])])
        rig_fk.animation_data = NS(
            action=None, action_slot=None, action_tweak_storage=None, use_tweak_mode=False, use_nla=True, drivers=[],
            nla_tracks=[NS(name="Stash", mute=True, is_solo=False,
                           strips=[NS(action=stash_act, action_slot=SLOT_A, strips=[])])],
        )
        rig_fk.path_resolve = lambda p, coerce=True: con if p == 'pose.bones["Hips"].constraints["Copy"]' else 0.0
        with mock.patch.dict(sys.modules, {"angelo_agent.ik_controls": NS(own_constraints=lambda _rig: [])}):
            self.assertIsNone(self.mw.takes_over(rig_fk))
        # Legacy unslotted action keying animation_data detected by nla_animated.
        leg_nla_ad = NS(drivers=[], action=NS(layers=[], fcurves=[_FakeFCurve("animation_data.use_nla", 0, [(1, 1.0)])]),
                        action_slot=None, action_tweak_storage=None, use_nla=False, use_tweak_mode=False, nla_tracks=[])
        self.assertEqual(self.mw.nla_animated(leg_nla_ad), "animation_data.use_nla")

        # L5-10: curve_resolves checks is_animatable on subscripted IDProperties and accepts animatable PROP_ENUM strings!
        class bpy_prop:
            def __init__(self, data):
                self.data = data

        noanim_prop = NS(identifier="locked_val", type="FLOAT", is_animatable=False, is_array=False)
        enum_prop = NS(identifier="mode_enum", type="ENUM", is_animatable=True, is_array=False)
        fake_rna = NS(identifier="FakeObj", is_runtime=True, properties=[noanim_prop, enum_prop])
        holder = NS(bl_rna=fake_rna)
        holder.path_resolve = lambda p, coerce=True: (
            bpy_prop(holder) if not coerce else (1.0 if "locked_val" in p else "OPT_A")
        )
        self.assertFalse(anim_channels.curve_resolves(holder, _FakeFCurve('["locked_val"]', 0, [(1, 1.0)])))
        self.assertTrue(anim_channels.curve_resolves(holder, _FakeFCurve('["mode_enum"]', 0, [(1, 0.0)])))

        # L5-11(a): rig_print includes ancestor nla_tracks!
        parent = self._rig(None, name="Parent")
        parent.animation_data = NS(
            use_nla=True, use_tweak_mode=False, action=None, action_slot=None, action_tweak_storage=None,
            action_slot_handle_tweak_storage=0, drivers=[],
            nla_tracks=[NS(name="T1", mute=True, is_solo=False, strips=[])],
        )
        child = self._rig(None, name="Child", parent=parent)
        child.keys = lambda: ()
        scene = NS(unit_settings=NS(scale_length=1.0), render=NS(frame_map_old=100, frame_map_new=100))
        child.data = NS(bones=[], pose_position="POSE")
        rp0 = _motion_revision.rig_print(child, scene=scene)
        parent.animation_data.nla_tracks[0].mute = False
        rp1 = _motion_revision.rig_print(child, scene=scene)
        self.assertNotEqual(rp0, rp1)

        # L5-11(b): curve_max_abs refuses NaN Bezier handles (proven=False, finite bound)!
        nan_pt0 = NS(co=_FakeCo(1.0, 1.0), interpolation="BEZIER",
                     handle_left=_FakeCo(0.5, 1.0), handle_right=_FakeCo(2.0, math.nan))
        nan_pt1 = NS(co=_FakeCo(10.0, 1.0), interpolation="BEZIER",
                     handle_left=_FakeCo(9.0, 1.0), handle_right=_FakeCo(11.0, 1.0))
        nan_curve = NS(keyframe_points=[nan_pt0, nan_pt1], modifiers=[], sampled_points=[],
                       evaluate=lambda _t: 1.0)
        val, proven = self.mw._curve_max_abs(nan_curve, 1.0, 10.0)
        self.assertFalse(proven)
        self.assertTrue(math.isfinite(val))

        # UI/UX P0: MotionCard.editor_fields exposes nested FieldStates to card_host_input._fields/end_editing!
        from angelo_agent import card_host_input, ui_kit_field
        card = object.__new__(_motion_card.MotionCard)
        fs0 = ui_kit_field.FieldState(text="walk", editing=True)
        fs1 = ui_kit_field.FieldState(text="turn", editing=False)
        card.steps = [[fs0, 4], [fs1, 3]]
        found_fields = list(card_host_input._fields(card))
        self.assertEqual(found_fields, [fs0, fs1])
        self.assertTrue(card_host_input.editing(card))
        self.assertTrue(card_host_input.end_editing(card))
        self.assertFalse(fs0.editing)
        self.assertFalse(card_host_input.editing(card))

    def test_l5_08_copy_rig_and_copy_reader_rig_preserve_parent_frame(self):
        class _TrackData:
            def __init__(self):
                self.pose_position = "POSE"
                self.animation_data = None
                self._props = {}

            def __setitem__(self, k, v):
                self._props[k] = v

        class _TrackObj:
            def __init__(self, name, *, parent=None, matrix_world=None, location=None, parent_inv=None, action=None, slot=None):
                self.name = name
                self.parent = parent
                self.parent_type = "OBJECT"
                self.matrix_world = matrix_world if matrix_world is not None else _FakeMatrix()
                self.matrix_parent_inverse = parent_inv if parent_inv is not None else _FakeMatrix()
                self.location = list(location if location is not None else [0.0, 0.0, 0.0])
                self.rotation_mode = "XYZ"
                self.rotation_euler = [0.0, 0.0, 0.0]
                self.rotation_quaternion = [1.0, 0.0, 0.0, 0.0]
                self.rotation_axis_angle = [0.0, 0.0, 1.0, 0.0]
                self.scale = [1.0, 1.0, 1.0]
                self.delta_location = [0.0, 0.0, 0.0]
                self.delta_rotation_euler = [0.0, 0.0, 0.0]
                self.delta_rotation_quaternion = [1.0, 0.0, 0.0, 0.0]
                self.delta_scale = [1.0, 1.0, 1.0]
                self.pose = NS(bones={"Hips": NS(location=[0.0, 0.0, 0.0])})
                self.data = _TrackData()
                self.animation_data = NS(action=action, action_slot=slot, drivers=[]) if action is not None else None
                self._props = {}

            def __setitem__(self, k, v):
                self._props[k] = v

            def path_resolve(self, p):
                if p == 'pose.bones["Hips"]':
                    return self.pose.bones["Hips"]
                raise ValueError(p)

            def animation_data_create(self):
                if self.animation_data is None:
                    self.animation_data = NS(action=None, action_slot=None, drivers=[])
                return self.animation_data

            def copy(self):
                c = _TrackObj(self.name + ".copy", parent=self.parent, matrix_world=self.matrix_world.copy(),
                              location=list(self.location), parent_inv=self.matrix_parent_inverse.copy())
                c.data = self.data
                return c

        # Add .copy() to _FakeMatrix for this test.
        _FakeMatrix.copy = lambda self: _FakeMatrix([list(r) for r in self._m])
        p_world = _FakeMatrix([[1, 0, 0, 10], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]])
        r_world = _FakeMatrix([[1, 0, 0, 12], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]])
        parent = _TrackObj("Parent", matrix_world=p_world)
        act = _make_action([_make_layer("Base", {SLOT_A: []})], active_index=0, slots=[SLOT_A])
        rig = _TrackObj("Rig", parent=parent, matrix_world=r_world, location=[2.0, 0.0, 0.0], action=act, slot=SLOT_A)
        rig_free = _TrackObj("FreeRig", parent=None, matrix_world=r_world, location=[12.0, 0.0, 0.0])

        linked = []
        class _WS(_motion_workspace.Workspace):
            scene = None
        ws = object.__new__(_WS)
        ws.made = []
        ws.scene = NS(collection=NS(objects=NS(link=lambda o: linked.append(o))),
                      view_layers=[NS(update=lambda: None)])

        created_empties = []
        fake_bpy_objects = NS(new=lambda name, data: created_empties.append(_TrackObj(name)) or created_empties[-1])
        with mock.patch("angelo_agent.motion_job_safety.own_copy", side_effect=lambda _d: _TrackData()), \
             mock.patch.object(_motion_workspace.bpy.data, "objects", fake_bpy_objects):
            # copy_rig strips object location on parented rig but keeps bone transform!
            c_parented = ws.copy_rig(rig, values={("location", 0): 77.0, ('pose.bones["Hips"].location', 0): 0.5})
            self.assertEqual(c_parented.pose.bones["Hips"].location[0], 0.5)
            # Parented copy was unparented at r_world without overwriting location with parent-local 77.0!
            self.assertEqual(c_parented.location[0], 2.0)
            self.assertEqual(c_parented.matrix_world._m[0][3], 12.0)
            self.assertIsNone(c_parented.parent)
            # Unparented copy DOES receive object location value!
            c_free = ws.copy_rig(rig_free, values={("location", 0): 9.0})
            self.assertEqual(c_free.location[0], 9.0)
            # copy_reader_rig attaches static parent Empty at parent.matrix_world with rig's local transforms + action/slot!
            reader = ws.copy_reader_rig(rig)
            self.assertEqual(len(created_empties), 1)
            self.assertIs(reader.parent, created_empties[0])
            self.assertEqual(reader.parent.matrix_world._m[0][3], 10.0)
            self.assertEqual(reader.location, [2.0, 0.0, 0.0])
            self.assertIs(reader.animation_data.action, act)
            self.assertIs(reader.animation_data.action_slot, SLOT_A)

    def test_l5_04_and_07_between_admit_unbound_slot_and_refuse_nla_use_nla_false(self):
        jmb = _job_motion_between

        # L5-04: BetweenRunner.admit refuses action_slot is None!
        act = _make_action([_make_layer("Base", {SLOT_A: []})], active_index=0, slots=[SLOT_A])
        runner = object.__new__(jmb.BetweenRunner)
        runner.target = self._rig(act, slot=None)
        runner.scene = NS(render=NS(fps=30, fps_base=1.0, frame_map_old=100, frame_map_new=100))
        runner.request = {"between": [1, 30]}
        with mock.patch.object(jmb, "admit_rig", return_value="Rig"):
            with self.assertRaises(_job_motion.JobRequestError) as cm:
                runner.admit()
            self.assertEqual(cm.exception.code, "VALIDATION")

        # L5-07: _refuse_nla honors use_nla=False while refusing tweak_storage and nla_animated!
        rig_off = self._rig(None)
        rig_off.animation_data = NS(
            action=None, action_slot=None, action_tweak_storage=None, use_tweak_mode=False, use_nla=False,
            drivers=[], nla_tracks=[NS(name="T", mute=False, is_solo=False, strips=[NS(action=None, strips=[])])],
        )
        jmb._refuse_nla(rig_off, "Rig")
        rig_off.animation_data.action_tweak_storage = object()
        with self.assertRaises(_job_motion.JobRequestError):
            jmb._refuse_nla(rig_off, "Rig")


if __name__ == "__main__":
    unittest.main()
