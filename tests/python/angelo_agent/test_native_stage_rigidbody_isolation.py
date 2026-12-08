# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host tests for isolated private copies (stage_copy, admission override guard, kernels, bake check)."""

import suite_isolation  # noqa: F401  First: no real provider login (provider_isolation.py).

import ast
import subprocess
import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import host_file_modules
from addon_stand_in_import import import_against_stand_ins

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import exact_fence, program_admission, program_collection_guard, stage_copy  # noqa: E402
from angelo_agent.program_jobs import ProgramError  # noqa: E402


class FakeObject:
    def __init__(self, name, *, rigid_body=None, rigid_body_constraint=None, copy_links=(),
                 library=None, override_library=None, obj_type="MESH"):
        self.name = name
        self.type = obj_type
        self.rigid_body = rigid_body
        self.rigid_body_constraint = rigid_body_constraint
        self.library = library
        self.override_library = override_library
        self.is_editable = library is None
        self.users = 0
        self.users_collection = ()
        self._copy_links = tuple(copy_links)
        self.copy_calls = 0

    def copy(self):
        self.copy_calls += 1
        dup = FakeObject(self.name + ".001", rigid_body=self.rigid_body,
                         rigid_body_constraint=self.rigid_body_constraint, obj_type=self.type)
        dup.users_collection = self._copy_links
        dup.users = len(self._copy_links)
        return dup


class _ForbiddenDirectCopy:
    """Source object whose direct ``.copy()`` explodes if any caller bypasses ``stage_copy.copy_isolated``."""

    def __init__(self, name, *, obj_type="MESH", data=None, rigid_body=None):
        self.name = name
        self.type = obj_type
        self.data = data
        self.rigid_body = rigid_body
        self.rigid_body_constraint = None
        self.library = None
        self.override_library = None
        self.animation_data = None
        self.parent = None
        self.matrix_world = "MAT_W"
        self.location = (0.0, 0.0, 0.0)
        self.material_slots = []
        self.bound_box = [(0.0, 0.0, 0.0)] * 8

    def copy(self):
        raise AssertionError("Direct %s.copy() bypassed stage_copy.copy_isolated" % self.name)


class StageCopyIsolationTests(unittest.TestCase):
    def tearDown(self):
        exact_fence.end()

    def test_uses_native_copy_isolated_when_available_and_tracks_result(self):
        rb_obj = FakeObject("RBCube", rigid_body=object())
        isolated_dup = FakeObject("RBCube.iso", rigid_body=object())
        tracked = []

        def fake_native(block):
            self.assertIs(block, rb_obj)
            return isolated_dup

        with mock.patch.object(stage_copy, "_native_copy_isolated", return_value=fake_native):
            result = stage_copy.copy_isolated(rb_obj, tracked.append)
        self.assertIsNone(result)
        self.assertEqual(tracked, [isolated_dup])
        self.assertEqual(rb_obj.copy_calls, 0)

        with mock.patch.object(stage_copy, "_native_copy_isolated", return_value=fake_native):
            kept = stage_copy.copy_isolated(rb_obj, lambda item: item)
        self.assertIs(kept, isolated_dup)
        self.assertEqual(rb_obj.copy_calls, 0)

    def test_fails_closed_before_calling_copy_for_rigid_body_without_native_helper(self):
        for label, obj in (
            ("rigid_body", FakeObject("RBCube", rigid_body=object())),
            ("rigid_body_constraint", FakeObject("RBCon", rigid_body_constraint=object())),
        ):
            with self.subTest(kind=label):
                with mock.patch.object(stage_copy, "_native_copy_isolated", return_value=None):
                    with self.assertRaises(ProgramError) as ctx:
                        stage_copy.copy_isolated(obj)
                self.assertEqual(ctx.exception.code, "UNSUPPORTED")
                self.assertEqual(obj.copy_calls, 0)

    def test_nonphysics_member_in_rbw_collection_uses_fallback_without_scanning_scenes(self):
        """A camera placed in a fixture Rigid Body World collection succeeds under fallback without scanning scenes."""
        camera = FakeObject("SceneCam", obj_type="CAMERA")
        rb_body = FakeObject("RBCube", rigid_body=object())
        rbw_collection = SimpleNamespace(name="RigidBodyWorld", objects=[camera, rb_body])
        camera.users_collection = (rbw_collection,)
        camera.users = 1
        rb_body.users_collection = (rbw_collection,)
        rb_body.users = 1
        scene_scans = []

        class _NoScanScenes:
            def __iter__(self):
                scene_scans.append("iter")
                raise AssertionError("stage_copy fallback must not scan bpy.data.scenes")

            def __len__(self):
                scene_scans.append("len")
                raise AssertionError("stage_copy fallback must not inspect bpy.data.scenes")

        fake_bpy = types.ModuleType("bpy")
        fake_bpy.data = SimpleNamespace(scenes=_NoScanScenes())
        rbw_scene = SimpleNamespace(rigidbody_world=SimpleNamespace(collection=rbw_collection, constraints=None))
        self.assertIn(camera, rbw_scene.rigidbody_world.collection.objects)

        with mock.patch.dict(sys.modules, {"bpy": fake_bpy}), \
                mock.patch.object(stage_copy, "_native_copy_isolated", return_value=None):
            result = stage_copy.copy_isolated(camera, lambda item: item)
            self.assertEqual(camera.copy_calls, 1)
            self.assertEqual(result.name, "SceneCam.001")
            self.assertEqual(scene_scans, [])

            # A real rigid-body object in the exact same RBW collection still fails closed without scanning scenes.
            with self.assertRaises(ProgramError) as ctx:
                stage_copy.copy_isolated(rb_body, lambda item: item)
            self.assertEqual(ctx.exception.code, "UNSUPPORTED")
            self.assertEqual(rb_body.copy_calls, 0)
            self.assertEqual(scene_scans, [])

    def test_tracks_then_refuses_if_copy_joined_a_live_collection(self):
        live_coll = SimpleNamespace(name="RigidBodyWorld")
        leaker = FakeObject("Leaker", copy_links=(live_coll,))
        tracked = []

        def track(block):
            tracked.append(block)
            return block

        with mock.patch.object(stage_copy, "_native_copy_isolated", return_value=None):
            with self.assertRaises(ProgramError) as ctx:
                stage_copy.copy_isolated(leaker, track)
        self.assertEqual(ctx.exception.code, "INTERNAL_ERROR")
        self.assertEqual(len(tracked), 1)

    def test_falls_back_to_copy_for_non_rigid_body_when_native_helper_absent(self):
        plain = FakeObject("PlainCube")
        with mock.patch.object(stage_copy, "_native_copy_isolated", return_value=None):
            result = stage_copy.copy_isolated(plain, lambda item: item)
        self.assertEqual(plain.copy_calls, 1)
        self.assertEqual(result.name, "PlainCube.001")

    def test_native_copy_returning_none_raises_unsupported(self):
        plain = FakeObject("Embedded")
        with mock.patch.object(stage_copy, "_native_copy_isolated", return_value=lambda _b: None):
            with self.assertRaises(ProgramError) as ctx:
                stage_copy.copy_isolated(plain)
        self.assertEqual(ctx.exception.code, "UNSUPPORTED")

    def test_library_override_refused_at_admission_verify_and_stage_copy(self):
        override = SimpleNamespace(
            name="OverEmpty", mode="OBJECT", data=None, library=None,
            override_library=object(), is_editable=True, instance_collection=None, type="EMPTY",
        )
        with self.assertRaises(ProgramError) as ctx:
            program_admission.admit_input(override, (1000, 1000, 1000), handle="scn:e:1")
        self.assertEqual(ctx.exception.code, "UNSUPPORTED")
        self.assertEqual(ctx.exception.details, {"handles": ["scn:e:1"]})

        with self.assertRaises(ProgramError) as verify_ctx:
            program_admission.assert_still_admitted(override, "scn:e:1", False)
        self.assertEqual(verify_ctx.exception.code, "UNSUPPORTED")

        override_copy_target = FakeObject("OverEmpty", override_library=object(), obj_type="EMPTY")
        called_native = []
        with mock.patch.object(stage_copy, "_native_copy_isolated", return_value=lambda b: called_native.append(b) or b):
            with self.assertRaises(ProgramError) as copy_ctx:
                stage_copy.copy_isolated(override_copy_target)
            self.assertEqual(copy_ctx.exception.code, "UNSUPPORTED")
            self.assertEqual(called_native, [])
            # Scratch comparison renders (bake_check_host) opt out of the stage override guard.
            allowed = stage_copy.copy_isolated(override_copy_target, reject_override=False)
            self.assertIs(allowed, override_copy_target)
            self.assertEqual(len(called_native), 1)

    def test_copy_isolated_batch_validates_once_tracks_and_falls_back(self):
        a = FakeObject("PropA")
        b = FakeObject("PropB", rigid_body=object())
        batch_calls = []

        def fake_native_batch(sources, count):
            batch_calls.append((sources, count))
            return [FakeObject(f"{src.name}.iso.{i}") for i in range(count) for src in sources]

        tracked = []
        with mock.patch.object(stage_copy, "_native_copy_isolated_batch", return_value=fake_native_batch):
            result = stage_copy.copy_isolated_batch((a, b), 3, lambda item: (tracked.append(item), item)[1])
        self.assertEqual(len(batch_calls), 1)
        self.assertEqual(batch_calls[0], ((a, b), 3))
        self.assertEqual(len(result), 6)
        self.assertEqual(tracked, result)
        self.assertEqual(a.copy_calls, 0)
        self.assertEqual(b.copy_calls, 0)

        # Library override in sources is refused before calling the native batch helper.
        override = FakeObject("OverA", override_library=object())
        batch_calls.clear()
        with mock.patch.object(stage_copy, "_native_copy_isolated_batch", return_value=fake_native_batch):
            with self.assertRaises(ProgramError) as ctx:
                stage_copy.copy_isolated_batch((a, override), 2)
        self.assertEqual(ctx.exception.code, "UNSUPPORTED")
        self.assertEqual(batch_calls, [])

        # Multi-result isolation fault: every returned ID is journaled before INTERNAL_ERROR propagates.
        live_coll = SimpleNamespace(name="RigidBodyWorld")
        leaked = FakeObject("Leaked")
        leaked.users_collection = (live_coll,)
        leaked.users = 1
        clean_1, clean_2 = FakeObject("Clean1"), FakeObject("Clean2")
        tracked.clear()
        with mock.patch.object(stage_copy, "_native_copy_isolated_batch",
                               return_value=lambda _s, _c: [leaked, clean_1, clean_2]):
            with self.assertRaises(ProgramError) as leak_ctx:
                stage_copy.copy_isolated_batch((a,), 3, lambda item: (tracked.append(item), item)[1])
        self.assertEqual(leak_ctx.exception.code, "INTERNAL_ERROR")
        self.assertEqual(tracked, [leaked, clean_1, clean_2])

        # Multi-result isolation fault without a tracker frees every returned ID before raising.
        removed_ids = []
        fake_bpy = types.ModuleType("bpy")
        fake_bpy.data = SimpleNamespace(batch_remove=lambda *, ids: removed_ids.extend(ids))
        with mock.patch.dict(sys.modules, {"bpy": fake_bpy}), \
                mock.patch.object(stage_copy, "_native_copy_isolated_batch",
                                  return_value=lambda _s, _c: [leaked, clean_1, clean_2]):
            with self.assertRaises(ProgramError) as untrack_leak_ctx:
                stage_copy.copy_isolated_batch((a,), 3, None)
        self.assertEqual(untrack_leak_ctx.exception.code, "INTERNAL_ERROR")
        self.assertEqual(removed_ids, [leaked, clean_1, clean_2])

        # Multi-result tracking fault: suffix copies that fail tracking are freed before re-raising.
        ok_0, bad_1, tail_2 = FakeObject("Ok0"), FakeObject("Bad1"), FakeObject("Tail2")
        tracked.clear()
        removed_ids.clear()

        def failing_track(item):
            if len(tracked) >= 1:
                raise ProgramError("budget exceeded", code="LIMIT_EXCEEDED")
            tracked.append(item)
            return item

        with mock.patch.dict(sys.modules, {"bpy": fake_bpy}), \
                mock.patch.object(stage_copy, "_native_copy_isolated_batch",
                                  return_value=lambda _s, _c: [ok_0, bad_1, tail_2]):
            with self.assertRaises(ProgramError) as track_ctx:
                stage_copy.copy_isolated_batch((a,), 3, failing_track)
        self.assertEqual(track_ctx.exception.code, "LIMIT_EXCEEDED")
        self.assertEqual(tracked, [ok_0])
        self.assertEqual(removed_ids, [bad_1, tail_2])

        # Fallback when native batch helper is absent delegates to copy_isolated.
        plain = FakeObject("Plain")
        with mock.patch.object(stage_copy, "_native_copy_isolated_batch", return_value=None), \
                mock.patch.object(stage_copy, "_native_copy_isolated", return_value=None):
            fallback = stage_copy.copy_isolated_batch((plain,), 2, lambda item: item)
        self.assertEqual(len(fallback), 2)
        self.assertEqual(plain.copy_calls, 2)

    def test_staged_and_bake_check_object_copy_sites_route_through_copy_isolated(self):
        targets = {
            "program_object_clones.py": ("copy_object", "stage_copy.copy_isolated"),   # Where the branch keeps it.
            "program_objects.py:create_stage": ("create_stage", "stage_copy.copy_isolated_batch"),
            "action_batch.py": ("_copy", "stage_copy.copy_isolated"),
            "action_batch.py:_copy_batch": ("_copy_batch", "stage_copy.copy_isolated_batch"),
            "action_join_separate.py": ("separate", "stage_copy.copy_isolated_batch"),
            "action_object_management.py": ("duplicate", "stage_copy.copy_isolated"),
            "bake_check_host.py": ("_setup", "stage_copy.copy_isolated"),
        }
        for key, (func_name, expected_call) in targets.items():
            filename = key.split(":", 1)[0]
            with self.subTest(module=filename, function=func_name):
                tree = ast.parse((ADDON / filename).read_text(encoding="utf-8"))
                funcs = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == func_name]
                self.assertEqual(len(funcs), 1)
                calls = [ast.unparse(n.func) for n in ast.walk(funcs[0]) if isinstance(n, ast.Call)]
                self.assertIn(expected_call, calls)
                self.assertNotIn("obj.copy", calls)
                self.assertNotIn("source.copy", calls)
                self.assertNotIn("self.target.copy", calls)


class KernelAndBakeCheckBehaviorTests(unittest.TestCase):
    """Behavioral tests: reverting copy_isolated -> .copy() in ANY kernel or bake_check_host fails immediately."""

    def _stand_in_bpy(self):
        bpy = types.ModuleType("bpy")
        bpy.types = types.ModuleType("bpy.types")
        for name in ("Scene", "World", "Object", "Camera", "Light", "Operator", "Panel", "PropertyGroup", "Menu", "Mesh"):
            setattr(bpy.types, name, type(name, (), {}))
        bpy.props = types.ModuleType("bpy.props")
        bpy.props.__getattr__ = lambda _n: (lambda *a, **k: None)
        bpy.data = SimpleNamespace(
            objects=SimpleNamespace(
                get=lambda _n: None,
                new=lambda name, data=None: SimpleNamespace(name=name, data=data, rotation_euler=None),
            ),
            scenes=SimpleNamespace(new=lambda name: SimpleNamespace(
                name=name,
                render=SimpleNamespace(image_settings=SimpleNamespace()),
                view_settings=SimpleNamespace(),
                cycles=SimpleNamespace(),
                collection=SimpleNamespace(objects=SimpleNamespace(link=lambda _o: None)),
            )),
            worlds=SimpleNamespace(new=lambda name: SimpleNamespace(name=name)),
            lights=SimpleNamespace(new=lambda name, _k: SimpleNamespace(name=name)),
            cameras=SimpleNamespace(new=lambda name: SimpleNamespace(name=name)),
        )
        bpy.context = SimpleNamespace(preferences=SimpleNamespace(addons={}))
        bpy.app = SimpleNamespace(background=True, handlers=SimpleNamespace(persistent=lambda f: f, render_init=[]))
        return bpy

    def _stand_in_mathutils(self):
        mathutils = types.ModuleType("mathutils")

        class _Vec(tuple):
            def __new__(cls, values=(0.0, 0.0, 0.0)):
                return super().__new__(cls, tuple(values))

            def to_track_quat(self, *_a):
                return SimpleNamespace(to_euler=lambda: (0.0, 0.0, 0.0))

        mathutils.Vector = _Vec
        mathutils.Matrix = type("Matrix", (), {})
        mathutils.Euler = type("Euler", (), {})
        return mathutils

    def _fake_data(self, name):
        return SimpleNamespace(name=name, shape_keys=None, polygons=[SimpleNamespace(index=0)],
                               vertices=[SimpleNamespace()], copy=lambda: self._fake_data(name + ".copy"))

    def test_program_objects_copy_object_routes_through_copy_isolated(self):
        bpy = self._stand_in_bpy()
        (po_mod,) = import_against_stand_ins(bpy, ["program_objects"],
                                             extra_modules={"mathutils": self._stand_in_mathutils()})
        source = _ForbiddenDirectCopy("StageRB", data=None, rigid_body=object())
        seen, tracked = [], []
        made_copy = SimpleNamespace(
            name="StageRB.iso", data=None, material_slots=[], modifiers=[], constraints=[],
            pose=None, animation_data=None, parent=None,
        )

        def spy_copy(block, track=None, **_kw):
            seen.append(block)
            return track(made_copy) if track else made_copy

        mixin = po_mod.ProgramObjectsMixin()
        mixin._track = lambda _stage, block: (tracked.append(block), block)[1]
        mixin._clone_action = lambda _stage, _block: None
        stage = SimpleNamespace(
            objects={},
            originals={"h1": source},
            logical_names={},
            scene={po_mod.PROGRAM_STAGE[0]: "deadbeef1234"},
            collection=SimpleNamespace(objects=SimpleNamespace(link=lambda _o: None)),
            binding={"program": {"mode": "APPLY", "operations": []}},
            extras={},
            borrowing=None,
        )
        with mock.patch.object(stage_copy, "copy_isolated", side_effect=spy_copy), \
                mock.patch.object(po_mod.stage_copy, "copy_isolated", side_effect=spy_copy):
            mixin.copy_object(stage, "h1")
        self.assertEqual(seen, [source])
        self.assertIn(made_copy, tracked)
        self.assertIs(stage.objects["h1"], made_copy)

    def test_action_batch_copy_routes_through_copy_isolated(self):
        bpy = self._stand_in_bpy()
        (batch_mod,) = import_against_stand_ins(bpy, ["action_batch"],
                                                extra_modules={"mathutils": self._stand_in_mathutils()})
        source = _ForbiddenDirectCopy("BatchRB", data=self._fake_data("M"), rigid_body=object())
        tracked, seen, batch_seen = [], [], []
        made_copy = SimpleNamespace(name="BatchRB.iso", data=None)

        def spy_copy(block, track=None, **_kw):
            seen.append(block)
            return track(made_copy) if track else made_copy

        def spy_batch(sources, count=1, track=None, **_kw):
            batch_seen.append((tuple(sources), count))
            out = [SimpleNamespace(name=f"{src.name}.iso.{i}", data=None) for i in range(count) for src in sources]
            return [track(item) if track else item for item in out]

        ctx = SimpleNamespace(track_id=lambda b: (tracked.append(b), b)[1])
        with mock.patch.object(stage_copy, "copy_isolated", side_effect=spy_copy):
            result = batch_mod._copy(ctx, source, linked=False)
        self.assertIs(result, made_copy)
        self.assertEqual(seen, [source])
        self.assertIn(made_copy, tracked)

        tracked.clear()
        with mock.patch.object(stage_copy, "copy_isolated_batch", side_effect=spy_batch):
            rows = batch_mod._copy_batch(ctx, [source], 3, linked=True)
        self.assertEqual(batch_seen, [((source,), 3)])
        self.assertEqual(len(rows), 3)
        self.assertEqual(len(tracked), 3)
        # Bulk-created copies receive private temporary names before planned naming runs.
        self.assertTrue(all(row[0].name.startswith("__angelo_rename_") for row in rows))
        self.assertEqual(len({row[0].name for row in rows}), 3)

    def test_action_duplicate_routes_through_copy_isolated(self):
        bpy = self._stand_in_bpy()
        (om_mod,) = import_against_stand_ins(bpy, ["action_object_management"],
                                             extra_modules={"mathutils": self._stand_in_mathutils()})
        source = _ForbiddenDirectCopy("DupRB", data=self._fake_data("M"), rigid_body=object())
        seen, added = [], []
        made_copy = SimpleNamespace(name="DupRB.iso", type="MESH", data=None, location=(0.0, 0.0, 0.0))

        def spy_copy(block, track=None, **_kw):
            seen.append(block)
            return track(made_copy) if track else made_copy

        ctx = SimpleNamespace(
            resolve=lambda _r: source,
            track_id=lambda b: b,
            add_object=lambda obj, alias=None: added.append((obj, alias)),
            extras={"live_names": {"h1": "DupRB"}, "live_memberships": {"h1": ["Scene Collection"]}},
        )
        op = {"kind": "object_duplicate", "target": None,
              "parameters": {"source": "h1", "alias": "dup1", "name": None, "location": None, "linked": False}}
        with mock.patch.object(stage_copy, "copy_isolated", side_effect=spy_copy), \
                mock.patch.object(om_mod, "_readback", return_value={"ok": True}):
            res = om_mod.duplicate(ctx, op)
        self.assertEqual(res, {"ok": True})
        self.assertEqual(seen, [source])
        self.assertEqual(added, [(made_copy, "dup1")])

    def test_action_separate_routes_through_copy_isolated(self):
        bpy = self._stand_in_bpy()
        bmesh = types.ModuleType("bmesh")
        js_mod, om_mod = import_against_stand_ins(
            bpy, ["action_join_separate", "action_object_management"],
            extra_modules={"mathutils": self._stand_in_mathutils(), "bmesh": bmesh},
        )
        mesh = self._fake_data("TwoIslands")
        source = _ForbiddenDirectCopy("SepRB", data=mesh, rigid_body=object())
        seen, added = [], []

        def spy_batch(sources, count=1, track=None, **_kw):
            seen.append((tuple(sources), count))
            parts_out = [SimpleNamespace(name=f"SepRB.part.{i}", data=None) for i in range(count) for _s in sources]
            return [track(part) if track else part for part in parts_out]

        ctx = SimpleNamespace(
            track_id=lambda b: b,
            add_object=lambda obj: added.append(obj),
            extras={"live_names": {"h1": "SepRB"}, "live_memberships": {"h1": ["Scene Collection"]}},
            topology_versions={},
        )
        op = {"kind": "mesh_separate", "target": "h1", "parameters": {"mode": "LOOSE"}}
        with host_file_modules.bound({"angelo_agent.action_object_management": om_mod}), \
                mock.patch.object(stage_copy, "copy_isolated_batch", side_effect=spy_batch), \
                mock.patch.object(js_mod, "_plain_mesh", return_value=mesh), \
                mock.patch.object(js_mod, "_parts", return_value=[{0}, {1}]), \
                mock.patch.object(js_mod, "_keep_only", lambda _m, _f: None), \
                mock.patch.object(js_mod, "_readback", return_value={"ok": True}):
            res = js_mod.separate(ctx, source, op)
        self.assertEqual(res, {"ok": True})
        self.assertEqual(seen, [((source,), 1)])
        self.assertEqual(len(added), 1)

    def test_bake_check_host_setup_routes_through_copy_isolated(self):
        bpy = self._stand_in_bpy()
        (host_mod,) = import_against_stand_ins(bpy, ["bake_check_host"],
                                               extra_modules={"mathutils": self._stand_in_mathutils()})
        target = _ForbiddenDirectCopy("BakedRB", rigid_body=object())
        source_hi = _ForbiddenDirectCopy("HighRB", rigid_body=object())
        baked_mat = SimpleNamespace(name="BakedMat")
        seen = []

        def spy_copy(block, track=None, *, reject_override=True):
            seen.append((block, reject_override))
            slot = SimpleNamespace(link="DATA", material=None)
            dup = SimpleNamespace(name=block.name + ".iso", material_slots=[slot], parent="OLD", matrix_world=None)
            return track(dup) if track else dup

        pics = host_mod.Pictures.__new__(host_mod.Pictures)
        pics.__dict__.update(target=target, baked=baked_mat, sources=(source_hi,), size=16, samples=2, ids=[])
        with mock.patch.object(stage_copy, "copy_isolated", side_effect=spy_copy), \
                mock.patch.object(host_mod.color_spaces, "view_untonemapped", lambda _v: None):
            pics._setup()
        self.assertEqual(seen, [(source_hi, False), (target, False)])
        self.assertEqual(len(pics.copies[0]), 1)
        self.assertEqual(len(pics.copies[1]), 1)
        self.assertEqual(pics.copies[1][0].material_slots[0].link, "OBJECT")
        self.assertIs(pics.copies[1][0].material_slots[0].material, baked_mat)

    def test_stand_in_imports_never_evict_or_reload_numpy(self):
        """Cold-import regression in a fresh subprocess: numpy starts unloaded and is never evicted/reloaded."""
        script = f"""
import sys, types, warnings
sys.path.insert(0, {str(Path(__file__).resolve().parent)!r})
sys.path.insert(0, {str(ROOT / "scripts/addons_core")!r})
assert "numpy" not in sys.modules, "numpy must not be preloaded before the first stand-in import"
from addon_stand_in_import import import_against_stand_ins

bpy = types.ModuleType("bpy")
bpy.types = types.ModuleType("bpy.types")
for name in ("Scene", "World", "Object", "Camera", "Light", "Operator", "Panel", "PropertyGroup", "Menu", "Mesh"):
    setattr(bpy.types, name, type(name, (), {{}}))
bpy.props = types.ModuleType("bpy.props")
bpy.props.__getattr__ = lambda _n: (lambda *a, **k: None)
mathutils = types.ModuleType("mathutils")
mathutils.Vector = tuple
mathutils.Matrix = type("Matrix", (), {{}})
mathutils.Euler = type("Euler", (), {{}})
extra = {{"mathutils": mathutils}}

with warnings.catch_warnings(record=True) as caught:
    warnings.simplefilter("always")
    import_against_stand_ins(bpy, ["action_batch"], extra_modules=extra)
    first_numpy = sys.modules.get("numpy")
    assert first_numpy is not None, "action_batch stand-in import should load numpy"
    (host_mod,) = import_against_stand_ins(bpy, ["bake_check_host"], extra_modules=extra)

assert sys.modules.get("numpy") is first_numpy, "numpy module identity changed across stand-in imports"
assert host_mod.bake_check._WHITE is not None
reload_warnings = [str(w.message) for w in caught if "NumPy module was reloaded" in str(w.message)]
assert not reload_warnings, f"unexpected NumPy reload warnings: {{reload_warnings}}"
"""
        proc = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(proc.returncode, 0, f"cold NumPy subprocess failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")

    def test_stand_in_import_exception_restores_package_and_stand_ins(self):
        """A failure mid-import restores sys.modules and angelo_agent attributes without parting modules."""
        bpy = self._stand_in_bpy()
        parted_before = host_file_modules.parted()
        with self.assertRaises(ModuleNotFoundError):
            import_against_stand_ins(
                bpy,
                ["stage_copy", "__missing_stand_in_rollback_probe__"],
                extra_modules={"mathutils": self._stand_in_mathutils()},
            )
        self.assertNotIn("bpy", sys.modules)
        self.assertNotIn("mathutils", sys.modules)
        self.assertEqual(host_file_modules.parted(), parted_before)
        self.assertIs(sys.modules.get("angelo_agent.stage_copy"), stage_copy)


class CollectionEditabilityGuardTests(unittest.TestCase):
    """Host unit tests for Blender BKE_collection_is_content_editable validation (MUST 1)."""

    def _col(self, name, *, objects=(), children=(), library=None, override_library=None,
             is_editable=True, importer=None):
        token = object()
        return SimpleNamespace(
            name=name, objects=list(objects), children=list(children),
            library=library, override_library=override_library,
            is_editable=is_editable, importer=importer,
            _token=token, as_pointer=lambda t=token: id(t), session_uid=(lambda t=token: id(t))(),
        )

    def _obj(self, name, ptr):
        return SimpleNamespace(name=name, as_pointer=lambda: ptr, session_uid=ptr)

    def _scene(self, children=(), master_objects=(), *, scene_override=None):
        master = self._col("Scene Collection", objects=master_objects, children=children)
        return SimpleNamespace(collection=master, override_library=scene_override, library=None, is_editable=True)

    def test_collection_content_uneditable_reason_matches_bke_rules(self):
        reason = program_collection_guard.collection_content_uneditable_reason
        self.assertIsNone(reason(self._col("Local")))
        self.assertIn("override", reason(self._col("Over", override_library=object())))
        self.assertIn("linked", reason(self._col("Linked", library=object(), is_editable=False)))
        self.assertIn("not editable", reason(self._col("ReadOnly", is_editable=False)))
        self.assertIn("importer", reason(self._col("Imported", importer=object())))
        over_scene = self._scene(scene_override=object())
        self.assertIn("overridden", reason(over_scene.collection, scene=over_scene))

    def test_check_planned_collections_refuses_make_local_empty_duplicate_and_allows_move(self):
        emp = self._obj("LinkedEmpty", 101)
        over_col = self._col("LinkedCol", objects=[emp], override_library=object())
        imp_col = self._col("ImportedCol", importer=object())
        scene = self._scene(children=[over_col, imp_col])
        originals = {"h1": emp}

        # 1. Duplicate alone inherits overridden collection -> UNSUPPORTED at bind time.
        dup_only = {"operations": [{"kind": "object_duplicate", "target": None,
                                    "parameters": {"source": "h1", "alias": "dup", "linked": False}}]}
        with self.assertRaises(ProgramError) as ctx:
            program_collection_guard.check_planned_collections(scene, originals, dup_only)
        self.assertEqual(ctx.exception.code, "UNSUPPORTED")
        self.assertIn("LinkedCol", str(ctx.exception))

        # 2. Duplicate + MOVE to Scene Collection -> allowed.
        dup_moved = {"operations": [
            {"kind": "object_duplicate", "target": None,
             "parameters": {"source": "h1", "alias": "dup", "linked": False}},
            {"kind": "collection_link", "target": "$dup",
             "parameters": {"collection": "Scene Collection", "mode": "MOVE"}},
        ]}
        program_collection_guard.check_planned_collections(scene, originals, dup_moved)

        # 3. Transform alone does not touch collections -> allowed.
        transform_only = {"operations": [{"kind": "transform", "target": "h1", "parameters": {"location": [1, 2, 3]}}]}
        program_collection_guard.check_planned_collections(scene, originals, transform_only)

        # 4. Deleting an object inside an overridden collection -> UNSUPPORTED (unlink would fail).
        delete_op = {"operations": [{"kind": "object_delete", "target": "h1", "parameters": {}}]}
        with self.assertRaises(ProgramError) as del_ctx:
            program_collection_guard.check_planned_collections(scene, originals, delete_op)
        self.assertEqual(del_ctx.exception.code, "UNSUPPORTED")

        # 5. Moving duplicate into an importer collection -> UNSUPPORTED.
        dup_to_imp = {"operations": [
            {"kind": "object_duplicate", "target": None,
             "parameters": {"source": "h1", "alias": "dup", "linked": False}},
            {"kind": "collection_link", "target": "$dup",
             "parameters": {"collection": "ImportedCol", "mode": "MOVE"}},
        ]}
        with self.assertRaises(ProgramError) as imp_ctx:
            program_collection_guard.check_planned_collections(scene, originals, dup_to_imp)
        self.assertEqual(imp_ctx.exception.code, "UNSUPPORTED")
        self.assertIn("importer", str(imp_ctx.exception))

    def test_validate_planned_collections_blocks_uneditable_and_stale_before_writes(self):
        orig = self._obj("LinkedEmpty", 201)
        staged_orig = self._obj("__angelo_copy_LinkedEmpty", 202)
        new_dup = self._obj("LinkedEmpty.001", 203)
        over_col = self._col("LinkedCol", objects=[orig], override_library=object())
        scene = self._scene(children=[over_col])
        backend = SimpleNamespace(scene=scene)
        stage_extras = {"memberships": {"$dup": ["LinkedCol"]}, "live_memberships": {"h1": ["LinkedCol"]}}
        stage = SimpleNamespace(
            scene=SimpleNamespace(objects=[staged_orig, new_dup]),
            objects={"h1": staged_orig},
            originals={"h1": orig},
            extras=stage_extras,
            context=SimpleNamespace(aliases={"dup": new_dup}, extras=stage_extras),
        )
        with self.assertRaises(ProgramError) as ctx:
            program_collection_guard.validate_planned_collections(backend, stage)
        self.assertEqual(ctx.exception.code, "UNSUPPORTED")

        # Missing collection -> STALE_DEPENDENCY (preserves r4_stale contract).
        stage_extras["memberships"]["$dup"] = ["RenamedAway"]
        with self.assertRaises(ProgramError) as stale_ctx:
            program_collection_guard.validate_planned_collections(backend, stage)
        self.assertEqual(stale_ctx.exception.code, "STALE_DEPENDENCY")

    def test_validate_planned_collections_resolves_created_destination_for_second_declared_object(self):
        obj_a, obj_b = self._obj("ObjA", 301), self._obj("ObjB", 302)
        staged_a, staged_b = self._obj("__copy_A", 303), self._obj("__copy_B", 304)
        scene = self._scene(master_objects=[obj_a, obj_b])
        backend = SimpleNamespace(scene=scene)
        stage_extras = {
            "created_collections": ["Props"],
            "collections": {
                "h1": [{"collection": "Props", "mode": "MOVE", "create": True}],
                "h2": [{"collection": "Props", "mode": "LINK", "create": False}],
            },
            "memberships": {"h1": ["Props"], "h2": ["Scene Collection", "Props"]},
        }
        stage = SimpleNamespace(
            scene=SimpleNamespace(objects=[staged_a, staged_b]),
            objects={"h1": staged_a, "h2": staged_b},
            originals={"h1": obj_a, "h2": obj_b},
            extras=stage_extras,
            context=SimpleNamespace(aliases={}, extras=stage_extras),
        )
        self.assertTrue(program_collection_guard.validate_planned_collections(backend, stage))

    def test_linked_scene_planned_collection_creation_refused_at_bind_and_validate(self):
        linked_scene = SimpleNamespace(
            collection=self._col("Scene Collection"),
            override_library=None,
            library=object(),
            is_editable=False,
        )
        prog = {"operations": [
            {"kind": "create_primitive", "target": None, "parameters": {"alias": "box"}},
            {"kind": "collection_link", "target": "$box",
             "parameters": {"collection": "Props", "mode": "MOVE", "create": True}},
        ]}
        with self.assertRaises(ProgramError) as bind_ctx:
            program_collection_guard.check_planned_collections(linked_scene, {}, prog)
        self.assertEqual(bind_ctx.exception.code, "UNSUPPORTED")
        self.assertIn("Props", str(bind_ctx.exception))

        new_box = self._obj("LinkedBox", 401)
        stage_extras = {"created_collections": ["Props"], "memberships": {"$box": ["Props"]}}
        stage = SimpleNamespace(
            scene=SimpleNamespace(objects=[new_box]),
            objects={},
            originals={},
            extras=stage_extras,
            context=SimpleNamespace(aliases={"box": new_box}, extras=stage_extras),
        )
        with self.assertRaises(ProgramError) as val_ctx:
            program_collection_guard.validate_planned_collections(SimpleNamespace(scene=linked_scene), stage)
        self.assertEqual(val_ctx.exception.code, "UNSUPPORTED")
        self.assertIn("Props", str(val_ctx.exception))

    def test_validate_planned_collections_zero_object_visits_when_editable_and_once_per_fence(self):
        visits = []

        class _CountingObjects:
            def __init__(self, items):
                self._items = items

            def __iter__(self):
                for item in self._items:
                    visits.append(item.name)
                    yield item

        objs = [self._obj(f"Obj{i}", 500 + i) for i in range(32)]
        staged = {f"h{i}": self._obj(f"__copy_{i}", 600 + i) for i in range(32)}
        originals = {f"h{i}": objs[i] for i in range(32)}
        editable_col = self._col("EditableCol")
        editable_col.objects = _CountingObjects(objs)
        scene = self._scene(children=[editable_col])
        scene.collection.objects = _CountingObjects([])
        backend = SimpleNamespace(scene=scene)
        stage_extras = {
            "collections": {f"h{i}": [{"collection": "EditableCol", "mode": "LINK", "create": False}]
                            for i in range(32)},
            "memberships": {f"h{i}": ["EditableCol"] for i in range(32)},
        }
        stage = SimpleNamespace(
            scene=SimpleNamespace(objects=list(staged.values())),
            objects=staged,
            originals=originals,
            extras=stage_extras,
            context=SimpleNamespace(aliases={}, extras=stage_extras),
        )
        # All-editable scene: zero col.objects visits, and cached inside one exact_fence.
        with exact_fence.fence():
            program_collection_guard.validate_planned_collections(backend, stage)
            program_collection_guard.validate_planned_collections(backend, stage)
        self.assertEqual(visits, [])

        # With one uneditable collection, a single pass visits its objects once per fence even when validated twice.
        uneditable_col = self._col("OverCol", override_library=object())
        uneditable_col.objects = _CountingObjects(objs[:4])
        scene.collection.children.append(uneditable_col)
        with exact_fence.fence():
            program_collection_guard.validate_planned_collections(backend, stage)
            program_collection_guard.validate_planned_collections(backend, stage)
        self.assertEqual(len(visits), 4)

    def test_check_planned_collections_zero_visits_for_transform_in_50k_mixed_scene(self):
        """MUST 1: transform in a 50,000-object local + linked scene builds no bind-time membership index (0 visits)."""
        visits = 0

        class _CountingObjects:
            def __init__(self, items):
                self._items = items

            def __iter__(self):
                nonlocal visits
                for item in self._items:
                    visits += 1
                    yield item

        local_objs = [self._obj(f"Local_{i}", 10000 + i) for i in range(50000)]
        linked_obj = self._obj("LinkedProp", 999999)
        local_col = self._col("Local50k")
        local_col.objects = _CountingObjects(local_objs)
        linked_col = self._col("UnrelatedLinked", library=object(), is_editable=False)
        linked_col.objects = _CountingObjects([linked_obj])
        scene = self._scene(children=[local_col, linked_col])
        scene.collection.objects = _CountingObjects([])

        # Transform-only program on a local object: linked collection takes binding off the all-editable
        # fast path, yet the bind-time guard must perform 0 collection membership visits.
        transform_prog = {"operations": [
            {"kind": "transform", "target": "h1", "parameters": {"location": [1.0, 2.0, 3.0]}},
        ]}
        program_collection_guard.check_planned_collections(scene, {"h1": local_objs[0]}, transform_prog)
        self.assertEqual(visits, 0)

        # Deleting a local object only inspects uneditable collections, never the 50,000-object local collection.
        delete_prog = {"operations": [{"kind": "object_delete", "target": "h1", "parameters": {}}]}
        program_collection_guard.check_planned_collections(scene, {"h1": local_objs[0]}, delete_prog)
        self.assertEqual(visits, 1)

        # An operation that genuinely needs membership (duplicating an object in an uneditable collection)
        # still builds the index lazily and refuses cleanly.
        visits = 0
        dup_prog = {"operations": [
            {"kind": "object_duplicate", "target": None,
             "parameters": {"source": "h_linked", "alias": "dup", "linked": False}},
        ]}
        with self.assertRaises(ProgramError) as dup_ctx:
            program_collection_guard.check_planned_collections(scene, {"h_linked": linked_obj}, dup_prog)
        self.assertEqual(dup_ctx.exception.code, "UNSUPPORTED")
        self.assertGreater(visits, 0)

    def test_validate_planned_collections_catches_main_wide_local_name_collision(self):
        """MUST 2: planned collection validation reuses staging's Main-wide local-name check before live writes."""
        orig = self._obj("CubeA", 701)
        staged_orig = self._obj("__copy_CubeA", 702)
        scene_a = self._scene(master_objects=[orig])
        backend = SimpleNamespace(scene=scene_a)
        stage_extras = {
            "created_collections": ["Props"],
            "collections": {"h1": [{"collection": "Props", "mode": "MOVE", "create": True}]},
            "memberships": {"h1": ["Props"]},
        }
        stage = SimpleNamespace(
            scene=SimpleNamespace(objects=[staged_orig]),
            objects={"h1": staged_orig},
            originals={"h1": orig},
            extras=stage_extras,
            context=SimpleNamespace(aliases={}, extras=stage_extras),
        )
        # Scene B created a local "Props" collection in Main while Scene A's preview waited.
        scene_b_props = self._col("Props")
        fake_bpy = types.ModuleType("bpy")
        fake_bpy.data = SimpleNamespace(
            collections=SimpleNamespace(get=lambda key: scene_b_props if key == ("Props", None) else None),
        )
        with mock.patch.dict(sys.modules, {"bpy": fake_bpy}):
            with self.assertRaises(ProgramError) as ctx:
                program_collection_guard.validate_planned_collections(backend, stage)
        self.assertEqual(ctx.exception.code, "STALE_DEPENDENCY")
        self.assertIn("NAME_TAKEN", str(ctx.exception))

        # A linked-only "Props" collection in Main does not occupy the local ("Props", None) slot.
        linked_only_bpy = types.ModuleType("bpy")
        linked_only_bpy.data = SimpleNamespace(
            collections=SimpleNamespace(get=lambda _key: None),
        )
        with mock.patch.dict(sys.modules, {"bpy": linked_only_bpy}):
            self.assertTrue(program_collection_guard.validate_planned_collections(backend, stage))

        # Staging (action_object_management.link_collection) routes through the exact same shared helper.
        om_tree = ast.parse((ADDON / "action_object_management.py").read_text(encoding="utf-8"))
        link_fn = next(n for n in ast.walk(om_tree) if isinstance(n, ast.FunctionDef) and n.name == "link_collection")
        calls = [ast.unparse(n.func) for n in ast.walk(link_fn) if isinstance(n, ast.Call)]
        self.assertIn("local_collection_name_taken", calls)


if __name__ == "__main__":
    unittest.main()
