# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Wave 2B-3 host unit tests: safe driver math (affine C F-modifiers + double-gated simple expressions)."""

import suite_isolation  # noqa: F401

import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
ADDON_PARENT = ROOT / "scripts" / "addons_core"
if str(ADDON_PARENT) not in sys.path:
    sys.path.insert(0, str(ADDON_PARENT))

from angelo_agent import (  # noqa: E402
    driver_rules,
    v330_driver_commit as drv_commit,
    v330_domain_rig_anim_spec as rig_spec,
)
from angelo_agent.action_schema_types import _validate  # noqa: E402
from angelo_agent.program_jobs import ProgramError  # noqa: E402


def _fake_var(name="var", vtype="TRANSFORMS", target_id=None, data_path="", bone_target="",
              transform_type="LOC_X", transform_space="WORLD_SPACE"):
    t0 = SimpleNamespace(id=target_id, id_type="OBJECT", data_path=data_path, bone_target=bone_target,
                         transform_type=transform_type, transform_space=transform_space, rotation_mode="AUTO",
                         use_fallback_value=False, fallback_value=0.0)
    t1 = SimpleNamespace(id=None, id_type="OBJECT", data_path="", bone_target="", transform_type=transform_type,
                         transform_space="WORLD_SPACE", rotation_mode="AUTO", use_fallback_value=False, fallback_value=0.0)
    return SimpleNamespace(name=name, type=vtype, targets=[t0, t1] if vtype in ("LOC_DIFF", "ROTATION_DIFF") else [t0])

def _fake_gen(offset=0.0, scale=1.0, mute=False):
    return SimpleNamespace(type="GENERATOR", mode="POLYNOMIAL", poly_order=1, use_additive=False, mute=mute, coefficients=[offset, scale])

def _fake_lim(min_y=None, max_y=None, mute=False):
    return SimpleNamespace(type="LIMITS", mute=mute, use_min_x=False, min_x=0.0, use_max_x=False, max_x=0.0,
                           use_min_y=(min_y is not None), min_y=(0.0 if min_y is None else float(min_y)),
                           use_max_y=(max_y is not None), max_y=(0.0 if max_y is None else float(max_y)))

def _fake_curve(dtype="AVERAGE", expr="", is_simple=False, use_self=False, variables=(), modifiers=(), data_path="location", array_index=2):
    drv = SimpleNamespace(type=dtype, expression=expr, is_simple_expression=is_simple, use_self=use_self, variables=list(variables))
    return SimpleNamespace(data_path=data_path, array_index=array_index, mute=False, is_valid=True, driver=drv, modifiers=list(modifiers))

class _FakeKpCollection(list):
    def clear(self): del self[:]
    def insert(self, frame, value, options=None):
        kp = SimpleNamespace(co=(float(frame), float(value)), interpolation="BEZIER", easing="AUTO",
                             handle_left_type="AUTO", handle_right_type="AUTO",
                             handle_left=(float(frame) - 1.0, float(value)), handle_right=(float(frame) + 1.0, float(value)))
        self.append(kp); return kp

class _FakeModCollection(list):
    def new(self, type="GENERATOR"):
        m = _fake_gen() if type == "GENERATOR" else (_fake_lim() if type == "LIMITS" else SimpleNamespace(type=type, mute=False))
        m.type = type; self.append(m); return m

class _FakeVarCollection(list):
    def new(self):
        v = _fake_var(vtype="LOC_DIFF"); v.type = "TRANSFORMS"; self.append(v); return v

class _FakeDriverCollection(list): pass

class _FakeObj:
    def __init__(self, name="Obj", *, strict_dup=False, truncate_len=None):
        self.name, self.animation_data, self.updated = name, None, False
        self._strict_dup, self._truncate_len = strict_dup, truncate_len

    def driver_add(self, dp, idx=-1):
        if self.animation_data is None:
            self.animation_data = SimpleNamespace(drivers=_FakeDriverCollection(), action=None, nla_tracks=[])
        if self._strict_dup and any(fc.data_path == dp and (idx < 0 or fc.array_index == idx) for fc in self.animation_data.drivers):
            raise RuntimeError(f"F-Curve '{dp}[{idx}]' already exists")
        trunc = self._truncate_len
        class _FakeDrv:
            def __init__(self):
                self.type, self._expr, self.use_self, self.is_simple_expression = "AVERAGE", "", False, False
                self.variables = _FakeVarCollection()
            @property
            def expression(self): return self._expr
            @expression.setter
            def expression(self, val): self._expr = val[:trunc] if trunc is not None else val
        fc = SimpleNamespace(data_path=dp, array_index=idx, mute=False, is_valid=True, extrapolation="CONSTANT",
                             driver=_FakeDrv(), modifiers=_FakeModCollection(), keyframe_points=_FakeKpCollection())
        self.animation_data.drivers.append(fc); return fc

    def animation_data_clear(self): self.animation_data = None
    def update_tag(self): self.updated = True


class TestDriverRulesDoubleGate(unittest.TestCase):
    def test_native_types_unchanged(self):
        self.assertEqual(driver_rules.NATIVE_TYPES, frozenset({"AVERAGE", "SUM", "MIN", "MAX"}))
        self.assertNotIn("SCRIPTED", driver_rules.NATIVE_TYPES)

    def test_simple_scripted_double_gate(self):
        var = _fake_var("var")
        ok = _fake_curve("SCRIPTED", "sin(var * 2.0) * 0.5 + 1.0", is_simple=True, use_self=False, variables=[var])
        self.assertTrue(driver_rules.is_native_simple_scripted(ok.driver))
        self.assertIsNone(driver_rules.problem(ok))

        ternary = _fake_curve("SCRIPTED", "var if var > 0 else 0", is_simple=True, use_self=False, variables=[var])
        self.assertTrue(driver_rules.is_native_simple_scripted(ternary.driver))
        self.assertIsNone(driver_rules.problem(ternary))

        # Missing or False is_simple_expression must refuse with exact reason
        not_simple = _fake_curve("SCRIPTED", "sin(var)", is_simple=False, use_self=False, variables=[var])
        self.assertFalse(driver_rules.is_native_simple_scripted(not_simple.driver))
        self.assertEqual(driver_rules.problem(not_simple), "a scripted driver")

        # use_self=True must always refuse even if is_simple_expression=True
        uses_self = _fake_curve("SCRIPTED", "var * 2.0", is_simple=True, use_self=True, variables=[var])
        self.assertFalse(driver_rules.is_native_simple_scripted(uses_self.driver))
        self.assertEqual(driver_rules.problem(uses_self), "a scripted driver")

        # Unsafe Python expressions must fail AST gate even if fake driver claims is_simple_expression=True
        for bad_expr in (
            "__import__('os').system('echo pwn')",
            "bpy.data.objects",
            "self.location.x",
            "[x for x in range(3)]",
            "lambda x: x",
            "noise(frame, 1.0)",
            "var // 2",
            "var % 2",
            "=var * 2",
            "undeclared_var + 1",
            "",
        ):
            with self.subTest(expr=bad_expr):
                bad = _fake_curve("SCRIPTED", bad_expr, is_simple=True, use_self=False, variables=[var])
                self.assertFalse(driver_rules.is_native_simple_scripted(bad.driver))
                self.assertEqual(driver_rules.problem(bad), "a scripted driver")

        # Non-native variable still refused even on valid simple scripted driver
        ctx_var = _fake_var("var", vtype="CONTEXT_PROP")
        bad_var = _fake_curve("SCRIPTED", "var * 2.0", is_simple=True, use_self=False, variables=[ctx_var])
        self.assertEqual(driver_rules.problem(bad_var), "a context_prop driver variable")

    def test_non_simple_scripted_never_reads_expression_property(self):
        class _GuardedDriver:
            type = "SCRIPTED"
            variables = []

            @property
            def expression(self):
                raise AssertionError("expression must not be read when is_simple_expression is False")

        curve = SimpleNamespace(data_path="location", array_index=0, mute=False, is_valid=True, driver=_GuardedDriver())
        self.assertFalse(driver_rules.is_native_simple_scripted(curve.driver))
        self.assertEqual(driver_rules.problem(curve), "a scripted driver")
        desc = driver_rules.describe(curve, lambda s, n=64: str(s)[:n])
        self.assertFalse(desc["native"])
        self.assertFalse(desc["is_simple_expression"])
        self.assertEqual(desc["expression"], "")
        self.assertEqual(desc["modifiers"], [])

    def test_describe_fingerprints_expression_and_fmodifiers(self):
        lbl = lambda s, n=64: str(s)[:n]  # noqa: E731
        var = _fake_var("var")
        c1 = _fake_curve("SCRIPTED", "sin(var)", is_simple=True, variables=[var],
                         modifiers=[_fake_gen(0.5, 2.5), _fake_lim(0.0, 3.0)])
        c2 = _fake_curve("SCRIPTED", "cos(var)", is_simple=True, variables=[var],
                         modifiers=[_fake_gen(0.5, 2.5), _fake_lim(0.0, 3.0)])
        c3 = _fake_curve("SCRIPTED", "sin(var)", is_simple=True, variables=[var],
                         modifiers=[_fake_gen(0.5, 3.0), _fake_lim(0.0, 3.0)])
        c4 = _fake_curve("SCRIPTED", "sin(var)", is_simple=True, variables=[var],
                         modifiers=[_fake_gen(0.5, 2.5), _fake_lim(0.0, 4.0)])
        d1, d2, d3, d4 = (driver_rules.describe(c, lbl) for c in (c1, c2, c3, c4))
        self.assertTrue(d1["native"])
        self.assertTrue(d1["is_simple_expression"])
        self.assertEqual(d1["expression"], "sin(var)")
        self.assertEqual(len(d1["modifiers"]), 2)
        self.assertEqual(d1["modifiers"][0]["coefficients"], [0.5, 2.5])
        self.assertEqual((d1["modifiers"][1]["min_y"], d1["modifiers"][1]["max_y"]), (0.0, 3.0))
        self.assertNotEqual(d1, d2)
        self.assertNotEqual(d1, d3)
        self.assertNotEqual(d1, d4)

        # Non-GENERATOR/LIMITS F-modifiers (NOISE), keyframes, extrapolation & use_self change describe()
        n1 = SimpleNamespace(type="NOISE", mute=False, strength=1.5, scale=2.0, phase=0.25)
        n2 = SimpleNamespace(type="NOISE", mute=False, strength=3.0, scale=2.0, phase=0.25)
        kp1 = SimpleNamespace(co=(0.0, 1.0), interpolation="BEZIER", easing="AUTO",
                              handle_left_type="FREE", handle_right_type="FREE",
                              handle_left=(-1.0, 0.5), handle_right=(1.0, 1.5))
        kp2 = SimpleNamespace(co=(0.0, 2.0), interpolation="BEZIER", easing="AUTO",
                              handle_left_type="FREE", handle_right_type="FREE",
                              handle_left=(-1.0, 0.5), handle_right=(1.0, 1.5))
        c_n1 = _fake_curve("AVERAGE", variables=[var], modifiers=[n1])
        c_n1.keyframe_points = [kp1]
        c_n1.extrapolation = "LINEAR"
        c_n2 = _fake_curve("AVERAGE", variables=[var], modifiers=[n2])
        c_n2.keyframe_points = [kp1]
        c_n2.extrapolation = "LINEAR"
        c_kp2 = _fake_curve("AVERAGE", variables=[var], modifiers=[n1])
        c_kp2.keyframe_points = [kp2]
        c_kp2.extrapolation = "LINEAR"
        c_self = _fake_curve("AVERAGE", use_self=True, variables=[var], modifiers=[n1])
        c_self.keyframe_points = [kp1]
        c_self.extrapolation = "LINEAR"
        dn1, dn2, dkp2, dself = (driver_rules.describe(c, lbl) for c in (c_n1, c_n2, c_kp2, c_self))
        self.assertEqual(dn1["modifiers"][0]["strength"], 1.5)
        self.assertEqual(dn1["extrapolation"], "LINEAR")
        self.assertEqual(dn1["keyframes"][0]["co"], [0.0, 1.0])
        self.assertNotEqual(dn1, dn2)
        self.assertNotEqual(dn1, dkp2)
        self.assertNotEqual(dn1, dself)
        self.assertTrue(dself["use_self"])


class TestDriverSetSchemaAndCanon(unittest.TestCase):
    def _canon(self, params):
        val = _validate(params, rig_spec.DRIVER_SET_SCHEMA, "driver_set")
        op = {"kind": "driver_set", "parameters": val}
        rig_spec.v330_rig_anim_spec_rules()["driver_set"](op, op)
        return op["parameters"]

    def test_affine_scale_offset_clamp_accepted_and_validated(self):
        p = self._canon({
            "operation": "SET", "data_path": "location", "index": 2,
            "driver_type": "AVERAGE", "scale": 2.5, "offset": 0.5, "clamp": [0.0, 3.0],
            "variables": [{"name": "x", "target": "$ctrl"}],
        })
        self.assertEqual(p["driver_type"], "AVERAGE")
        self.assertEqual(p["scale"], 2.5)
        self.assertEqual(p["offset"], 0.5)
        self.assertEqual(p["clamp"], [0.0, 3.0])

        # Partial clamps with null bound
        p_lo = self._canon({"operation": "SET", "data_path": "location", "index": 0, "clamp": [0.0, None]})
        self.assertEqual(p_lo["clamp"], [0.0, None])
        p_hi = self._canon({"operation": "SET", "data_path": "location", "index": 0, "clamp": [None, 1.5]})
        self.assertEqual(p_hi["clamp"], [None, 1.5])

        # Invalid clamp (min > max)
        with self.assertRaises(ValueError):
            self._canon({"operation": "SET", "data_path": "location", "index": 0, "clamp": [3.0, 1.0]})

    def test_simple_scripted_expression_accepted_and_unsafe_rejected(self):
        p = self._canon({
            "operation": "SET", "data_path": "location", "index": 2,
            "expression": "=sin(var * 2.0) * 0.5 + 1.0",
            "scale": 1.5, "offset": -0.25, "clamp": [-2.0, 2.0],
            "variables": [{"name": "var", "target": "$ctrl"}],
        })
        self.assertEqual(p["driver_type"], "SCRIPTED")
        self.assertEqual(p["expression"], "sin(var * 2.0) * 0.5 + 1.0")

        p_tern = self._canon({
            "operation": "SET", "data_path": "location", "index": 1,
            "driver_type": "SCRIPTED", "expression": "var if var > 0 else 0",
            "variables": [{"name": "var", "target": "$ctrl"}],
        })
        self.assertEqual(p_tern["driver_type"], "SCRIPTED")

        # SCRIPTED without expression rejected
        with self.assertRaises(ValueError):
            self._canon({"operation": "SET", "data_path": "location", "index": 0, "driver_type": "SCRIPTED"})

        # Non-SCRIPTED with expression rejected
        with self.assertRaises(ValueError):
            self._canon({
                "operation": "SET", "data_path": "location", "index": 0,
                "driver_type": "AVERAGE", "expression": "var * 2",
                "variables": [{"name": "var", "target": "$ctrl"}],
            })

        # Security break-it expressions rejected at schema/canon
        for bad in (
            "__import__('os').system('echo pwn')",
            "bpy.data.objects",
            "self.location.x",
            "[x for x in range(3)]",
            "(1).__class__.__base__",
            "eval('1+1')",
            "exec('pass')",
            "var[0]",
        ):
            with self.subTest(expr=bad):
                with self.assertRaises(ValueError):
                    self._canon({
                        "operation": "SET", "data_path": "location", "index": 0,
                        "expression": bad, "variables": [{"name": "var", "target": "$ctrl"}],
                    })

        # Reserved variable name 'self' rejected
        with self.assertRaises(ValueError):
            self._canon({
                "operation": "SET", "data_path": "location", "index": 0,
                "expression": "self * 2", "variables": [{"name": "self", "target": "$ctrl"}],
            })

        # Expression > 255 chars rejected (Blender DNA_anim_types.h char[256] limit); == 255 accepted
        over_255 = "sin(var + 0." + "0" * 244 + ")"  # 257 chars, shallow AST
        self.assertGreater(len(over_255), 255)
        with self.assertRaises(ValueError):
            self._canon({"operation": "SET", "data_path": "location", "index": 0,
                         "expression": over_255, "variables": [{"name": "var", "target": "$ctrl"}]})
        with self.assertRaises(ValueError):
            rig_spec.validate_simple_driver_expr(over_255, var_names=["var"])
        exact_255 = "sin(var + 0." + "0" * 242 + ")"  # 12 + 242 + 1 = 255 chars, shallow AST
        self.assertEqual(len(exact_255), 255)
        p255 = self._canon({"operation": "SET", "data_path": "location", "index": 0,
                            "expression": exact_255, "variables": [{"name": "var", "target": "$ctrl"}]})
        self.assertEqual(p255["expression"], exact_255)

    def test_spec_stays_no_numpy_ok(self):
        code = (
            "import sys\n"
            "for banned in ('bpy', 'bmesh', 'mathutils', 'numpy'): sys.modules[banned] = None\n"
            f"sys.path.insert(0, {str(ADDON_PARENT)!r})\n"
            "from angelo_agent import driver_rules, v330_domain_rig_anim_spec\n"
            "print('NO_NUMPY_OK')\n"
        )
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("NO_NUMPY_OK", proc.stdout)


class TestCommitHooksDriverModifiersAndRollback(unittest.TestCase):
    def test_snapshot_restore_roundtrips_fmodifiers_and_clears_empty(self):
        obj = _FakeObj("Target")
        ctrl = _FakeObj("Ctrl")
        fc = obj.driver_add("location", 2)
        fc.driver.type = "AVERAGE"
        v = fc.driver.variables.new()
        v.name, v.type = "x", "TRANSFORMS"
        v.targets[0].id = ctrl
        gen = fc.modifiers.new(type="GENERATOR")
        gen.mode, gen.poly_order, gen.use_additive = "POLYNOMIAL", 1, False
        gen.coefficients = [0.5, 2.5]
        lim = fc.modifiers.new(type="LIMITS")
        lim.use_min_y, lim.min_y, lim.use_max_y, lim.max_y = True, 0.0, True, 3.0

        had, snap = drv_commit._snapshot_drivers(obj)
        self.assertTrue(had)
        self.assertEqual(len(snap[0]["modifiers"]), 2)
        self.assertEqual(snap[0]["modifiers"][0]["coefficients"], [0.5, 2.5])
        self.assertEqual((snap[0]["modifiers"][1]["min_y"], snap[0]["modifiers"][1]["max_y"]), (0.0, 3.0))

        dst = _FakeObj("LiveTarget")
        drv_commit._restore_drivers(dst, had, snap, {})
        self.assertEqual(len(dst.animation_data.drivers), 1)
        mods = dst.animation_data.drivers[0].modifiers
        self.assertEqual([m.type for m in mods], ["GENERATOR", "LIMITS"])
        self.assertEqual(mods[0].coefficients, [0.5, 2.5])
        self.assertTrue(mods[1].use_min_y and mods[1].use_max_y)
        self.assertEqual((mods[1].min_y, mods[1].max_y), (0.0, 3.0))

        # Restoring empty snapshot when had_anim=False clears animation_data cleanly
        drv_commit._restore_drivers(dst, False, [], {})
        self.assertIsNone(dst.animation_data)

    def test_apply_drivers_refuses_non_simple_scripted_and_preserves_rollback(self):
        live = _FakeObj("Live")
        staged = _FakeObj("Staged")
        sfc = staged.driver_add("location", 0)
        sfc.driver.type = "SCRIPTED"
        sfc.driver.expression = "__import__('os').system('id')"
        sfc.driver.is_simple_expression = False
        stage = SimpleNamespace(
            extras={"v330_drivers": {"h1": True}, "v330_touched_driver_channels": {"h1": [["location", 0]]}},
            originals={"h1": live},
            objects={"h1": staged},
            context=SimpleNamespace(aliases={}),
        )
        undo = []
        with self.assertRaises(ProgramError):
            drv_commit.apply_drivers(stage, stage.originals, None, undo, [])
        self.assertIsNone(live.animation_data)

    def test_channel_scoped_commit_and_lossless_rollback_preserve_siblings_and_use_self(self):
        live = _FakeObj("Live", strict_dup=True)
        staged = _FakeObj("Staged", strict_dup=True)
        # Live has untouched sibling on location[0] with use_self=True, NOISE modifier, keyframe, fallback
        sib = live.driver_add("location", 0)
        sib.extrapolation = "LINEAR"
        sib.driver.type = "SCRIPTED"
        sib.driver.expression = "self.location.y * 2"
        sib.driver.use_self = True
        sv = sib.driver.variables.new()
        sv.name, sv.type = "a", "SINGLE_PROP"
        sv.targets[0].use_fallback_value, sv.targets[0].fallback_value = True, 4.25
        sn = sib.modifiers.new(type="NOISE")
        sn.strength, sn.scale = 2.5, 0.75
        kp = sib.keyframe_points.insert(10.0, 3.0)
        kp.handle_left_type, kp.handle_left = "FREE", (8.0, 2.0)

        # Live also has existing driver on touched channel location[2] with use_self=True & NOISE modifier
        old_z = live.driver_add("location", 2)
        old_z.extrapolation = "LINEAR"
        old_z.driver.type = "SCRIPTED"
        old_z.driver.expression = "self.scale.z"
        old_z.driver.use_self = True
        oz_m = old_z.modifiers.new(type="NOISE")
        oz_m.strength = 9.0
        old_z.keyframe_points.insert(5.0, 1.5)

        # Staged updates ONLY location[2] with a native AVERAGE LOC_DIFF driver
        new_z = staged.driver_add("location", 2)
        new_z.driver.type = "AVERAGE"
        nv = new_z.driver.variables.new()
        nv.name, nv.type = "d", "LOC_DIFF"
        nv.targets[0].transform_space = "LOCAL_SPACE"
        nv.targets[1].transform_space = "LOCAL_SPACE"

        stage = SimpleNamespace(
            extras={"v330_drivers": {"h1": True}, "v330_touched_driver_channels": {"h1": [["location", 2]]}},
            originals={"h1": live},
            objects={"h1": staged},
            context=SimpleNamespace(aliases={}),
        )
        undo = []
        with mock.patch.object(driver_rules, "destination_problem", return_value=None):
            drv_commit.apply_drivers(stage, stage.originals, None, undo, [])
        # Sibling driver object identity is untouched in place!
        by_ch = {(fc.data_path, fc.array_index): fc for fc in live.animation_data.drivers}
        self.assertIs(by_ch[("location", 0)], sib)
        self.assertTrue(by_ch[("location", 0)].driver.use_self)
        self.assertEqual(by_ch[("location", 0)].modifiers[0].strength, 2.5)
        self.assertEqual(by_ch[("location", 2)].driver.type, "AVERAGE")
        self.assertEqual(by_ch[("location", 2)].driver.variables[0].targets[1].transform_space, "LOCAL_SPACE")

        # Execute rollback -> touched channel restores use_self=True, NOISE strength=9.0, keyframe; sibling untouched!
        for fn in reversed(undo):
            fn()
        by_ch_rb = {(fc.data_path, fc.array_index): fc for fc in live.animation_data.drivers}
        self.assertIs(by_ch_rb[("location", 0)], sib)
        rb_z = by_ch_rb[("location", 2)]
        self.assertEqual(rb_z.driver.type, "SCRIPTED")
        self.assertEqual(rb_z.driver.expression, "self.scale.z")
        self.assertTrue(rb_z.driver.use_self)
        self.assertEqual(rb_z.extrapolation, "LINEAR")
        self.assertEqual(rb_z.modifiers[0].type, "NOISE")
        self.assertEqual(rb_z.modifiers[0].strength, 9.0)
        self.assertEqual(rb_z.keyframe_points[0].co, (5.0, 1.5))

    def test_remove_matching_drivers_and_line_limit(self):
        obj = _FakeObj("Strict", strict_dup=True)
        obj.driver_add("location", 0)
        obj.driver_add("location", 2)
        with self.assertRaises(RuntimeError):
            obj.driver_add("location", 2)
        removed = drv_commit.remove_matching_drivers(obj, "location", 2)
        self.assertEqual(removed, [("location", 2)])
        obj.driver_add("location", 2)  # Succeeds after removing existing channel!
        self.assertEqual(len(obj.animation_data.drivers), 2)
        src = (ADDON_PARENT / "angelo_agent" / "v330_driver_commit.py").read_text(encoding="utf-8")
        self.assertLessEqual(len(src.splitlines()), 260)


if __name__ == "__main__":
    unittest.main()
