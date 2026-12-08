# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host-only unit tests for test_blender_program_commit_effects's comparator and Waves geometric predicates."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import math
import os
from pathlib import Path
import runpy
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))

from angelo_agent import stage_links


class _FakeID:
    def __init__(self, name, session_uid, ptr, *, id_type="WORLD", user=None, props=None):
        self.name = name
        self.session_uid = session_uid
        self._ptr = ptr
        self.id_type = id_type
        self.user = user
        self.is_embedded_data = False
        self._props = dict(props or {})

    def as_pointer(self):
        return self._ptr

    def get(self, key, default=None):
        return self._props.get(key, default)

    def keys(self):
        return self._props.keys()


class _FakeKey(_FakeID):
    def __init__(self, name, session_uid, ptr, user, *, props=None):
        super().__init__(name, session_uid, ptr, id_type="KEY", user=user, props=props)


class _FakeCollection(list):
    def get(self, name, default=None):
        return next((item for item in self if item.name == name), default)


class _FakeKeyframe:
    def __init__(self, x, y, *, interpolation="LINEAR", easing="AUTO",
                 handle_left=(0.0, 0.0), handle_right=(0.0, 0.0),
                 handle_left_type="AUTO_CLAMPED", handle_right_type="AUTO_CLAMPED",
                 back=0.0, amplitude=0.0, period=0.0):
        self.co = (x, y)
        self.interpolation = interpolation
        self.easing = easing
        self.handle_left = handle_left
        self.handle_right = handle_right
        self.handle_left_type = handle_left_type
        self.handle_right_type = handle_right_type
        self.back = back
        self.amplitude = amplitude
        self.period = period


class _FakeFCurve:
    def __init__(self, data_path, keyframe_points, *, array_index=0, mute=False,
                 extrapolation="CONSTANT", modifiers=()):
        self.data_path = data_path
        self.array_index = array_index
        self.mute = mute
        self.extrapolation = extrapolation
        self.modifiers = [types.SimpleNamespace(type=kind) for kind in modifiers]
        self.keyframe_points = list(keyframe_points)


class _FakeChannelbag:
    def __init__(self, fcurves):
        self.fcurves = list(fcurves)


class _FakeSlot:
    def __init__(self, identifier, handle):
        self.identifier = identifier
        self.handle = handle


class _FakeKeyframeStrip:
    def __init__(self, bags_by_slot):
        self._bags = dict(bags_by_slot)
        self.channelbags = list(bags_by_slot.values())

    def channelbag(self, slot):
        return self._bags.get(slot)


class _FakeAction:
    def __init__(self, name, bags_by_slot):
        self.name = name
        self.layers = [types.SimpleNamespace(strips=[_FakeKeyframeStrip(bags_by_slot)])]


class _Vec:
    def __init__(self, coords):
        self._c = tuple(float(v) for v in coords)

    def __sub__(self, other):
        return _Vec(a - b for a, b in zip(self._c, other._c))

    def __neg__(self):
        return _Vec(-a for a in self._c)

    def dot(self, other):
        return sum(a * b for a, b in zip(self._c, other._c))

    def normalized(self):
        length = math.sqrt(self.dot(self))
        return _Vec(a / length for a in self._c) if length else _Vec((0.0, 0.0, 0.0))


class _Mat3:
    def __init__(self, rows):
        self._rows = [tuple(float(v) for v in row) for row in rows]

    def __matmul__(self, vec):
        return _Vec(sum(r[i] * vec._c[i] for i in range(3)) for r in self._rows)


class _Mat4:
    def __init__(self, rows, translation):
        self._rot = _Mat3(rows)
        self.translation = _Vec(translation)

    def to_3x3(self):
        return self._rot


def _load_modules(fake_data):
    fake_bpy = types.SimpleNamespace(
        app=types.SimpleNamespace(
            background=False,
            binary_path="/fake/Angelo",
            timers=types.SimpleNamespace(register=lambda *a, **k: None),
        ),
        data=fake_data,
        props=types.SimpleNamespace(StringProperty=lambda **k: ""),
        types=types.SimpleNamespace(
            Node=types.SimpleNamespace(bl_rna=types.SimpleNamespace(properties=[])),
            Operator=object,
            Key=_FakeKey,
        ),
    )
    fake_mathutils = types.SimpleNamespace(Matrix=object, Vector=_Vec)
    modules = {
        "bpy": fake_bpy,
        "mathutils": fake_mathutils,
        "qa_humanoid": types.SimpleNamespace(FRAMES=(1, 20), humanoid=lambda *a, **k: None, walk=lambda *a, **k: None),
        "wrapped_ops_qa": types.SimpleNamespace(ROLES=()),
    }
    fixture = HERE / "test_blender_program_commit_effects.py"
    with tempfile.TemporaryDirectory() as tmp:
        with patch.dict(sys.modules, modules), \
                patch.object(sys, "argv", [str(fixture), "--factory-startup"]), \
                patch.object(sys, "path", list(sys.path)), \
                patch.dict(os.environ, {"ANGELO_QA_DIR": tmp}):
            # Drop cached waves modules so they bind against this run's fake bpy/mathutils.
            for name in ("program_commit_waves_cases", "program_commit_waves_fixtures"):
                sys.modules.pop(name, None)
            suite_ns = runpy.run_path(str(fixture))
            waves_mod = suite_ns["waves_cases"]
    return suite_ns, waves_mod


class CommitEffectsComparatorTests(unittest.TestCase):
    def test_live_id_and_id_ref_resolve_world_and_arbitrary_reference_types(self):
        live_world = _FakeID("Commit driver world", 138, 1001, id_type="WORLD")
        staged_world = _FakeID(
            "__angelo_clone_Commit driver world", 201, 2001, id_type="WORLD",
            props={stage_links.REFERENCE: 138},
        )
        live_speaker = _FakeID("Room speaker", 139, 1002, id_type="SPEAKER")
        staged_speaker = _FakeID(
            "__angelo_clone_Room speaker", 202, 2002, id_type="SPEAKER",
            props={stage_links.REFERENCE_STAND_IN: 139},
        )
        live_mesh = _FakeID("OtherMesh", 140, 1003, id_type="MESH")
        live_key = _FakeKey("Key.001", 141, 1004, live_mesh)
        staged_mesh = _FakeID(
            "__angelo_clone_OtherMesh", 203, 2003, id_type="MESH",
            props={stage_links.REFERENCE: 140},
        )
        staged_key = _FakeKey(
            "__angelo_clone_Key.001", 204, 2004, staged_mesh,
            props={stage_links.REFERENCE: 141},
        )
        created_world = _FakeID(
            "KernelCopiedWorld", 205, 2005, id_type="WORLD",
            props={stage_links.REFERENCE: 138},
        )
        stale_world = _FakeID(
            "__angelo_clone_DeletedWorld", 206, 2006, id_type="WORLD",
            props={stage_links.REFERENCE: 999},
        )
        fake_data = types.SimpleNamespace(
            worlds=_FakeCollection([live_world, staged_world, created_world, stale_world]),
            speakers=_FakeCollection([live_speaker, staged_speaker]),
            meshes=_FakeCollection([live_mesh, staged_mesh]),
            shape_keys=_FakeCollection([live_key, staged_key]),
        )
        ns, _ = _load_modules(fake_data)
        sources = {
            "138": ["worlds", "Commit driver world"],
            "139": ["speakers", "Room speaker"],
            "140": ["meshes", "OtherMesh"],
            "141": ["shape_keys", "Key.001"],
            "999": ["worlds", "DeletedWorld"],
        }
        owned = {2001, 2002, 2003, 2004, 2005, 2006}
        # Known limit (file-backed comparison): bundle hydration constructs a fresh StagedActionContext with an
        # empty created_ids list, so this host test supplies the created-pointer set directly to verify the guard.
        created = {2005}

        # World reference copy resolves to live World (matching post-commit snapshot).
        self.assertIs(ns["live_id"](staged_world, sources, owned, created), live_world)
        self.assertEqual(ns["id_ref"](staged_world, {}, sources, owned, created), "Commit driver world")
        self.assertEqual(ns["id_ref"](live_world, {}), "Commit driver world")
        # Arbitrary non-listed ID type (Speaker stand-in) resolves generically through stage_links.SOURCES.
        self.assertEqual(ns["id_ref"](staged_speaker, {}, sources, owned, created), "Room speaker")
        # Direct Key reference copy resolves to its live owner mesh.
        self.assertEqual(ns["id_ref"](staged_key, {}, sources, owned, created), "key:OtherMesh")
        self.assertEqual(ns["id_ref"](live_key, {}), "key:OtherMesh")
        # Kernel-created copy that inherited the marker is NOT falsely normalized to live_world.
        self.assertEqual(ns["id_ref"](created_world, {}, sources, owned, created), "KernelCopiedWorld")
        # Missing/deleted live source is NOT falsely normalized.
        self.assertEqual(ns["id_ref"](stale_world, {}, sources, owned, created), "__angelo_clone_DeletedWorld")
        # Post-commit (no sources): an unrelinked staged reference copy stays unequal to live_world.
        self.assertNotEqual(ns["id_ref"](staged_world, {}), ns["id_ref"](live_world, {}))

    def test_linked_duplicate_own_mesh_and_own_key_targets_match_split_and_reject_stale(self):
        orig_mesh = _FakeID("FaceMesh", 10, 1001, id_type="MESH")
        orig_key = _FakeKey("Key", 11, 1002, orig_mesh)
        staged_mesh = _FakeID("__angelo_clone_FaceMesh", 20, 2001, id_type="MESH")
        staged_key = _FakeKey("__angelo_clone_Key", 21, 2002, staged_mesh)
        ref_orig_mesh = _FakeID(
            "__angelo_ref_FaceMesh", 22, 2003, id_type="MESH",
            props={stage_links.REFERENCE: 10},
        )
        ref_orig_key = _FakeKey(
            "__angelo_ref_Key", 23, 2004, ref_orig_mesh,
            props={stage_links.REFERENCE: 11},
        )
        split_mesh = _FakeID("FaceMesh.001", 30, 3001, id_type="MESH")
        split_key = _FakeKey("Key.001", 31, 3002, split_mesh)
        other_mesh = _FakeID("OtherMesh", 40, 4001, id_type="MESH")
        other_key = _FakeKey("Key.002", 41, 4002, other_mesh)
        fake_data = types.SimpleNamespace(
            meshes=_FakeCollection([orig_mesh, staged_mesh, ref_orig_mesh, split_mesh, other_mesh]),
            shape_keys=_FakeCollection([orig_key, staged_key, ref_orig_key, split_key, other_key]),
        )
        ns, _ = _load_modules(fake_data)
        id_ref = ns["id_ref"]
        snapshot = ns["snapshot"]

        def make_driver(path, id_type, target_id, target_path):
            target = types.SimpleNamespace(
                id_type=id_type, id=target_id, data_path=target_path,
                transform_type="LOC_X", transform_space="WORLD_SPACE",
                rotation_mode="AUTO", bone_target="",
            )
            var = types.SimpleNamespace(name="var", type="SINGLE_PROP", targets=[target])
            drv = types.SimpleNamespace(type="AVERAGE", expression="", use_self=False, variables=[var])
            return types.SimpleNamespace(
                data_path=path, mute=False, driver=drv, modifiers=[], keyframe_points=[],
            )

        def make_mesh_obj(name, ptr, mesh_id, key_id, drivers):
            mesh_id.vertices = []
            mesh_id.edges = []
            mesh_id.polygons = []
            mesh_id.uv_layers = []
            key_id.key_blocks = []
            key_id.animation_data = types.SimpleNamespace(
                action=None, action_slot=None, nla_tracks=[], drivers=list(drivers),
            )
            mesh_id.shape_keys = key_id
            obj = _FakeID(name, ptr, ptr, id_type="OBJECT")
            obj.type = "MESH"
            obj.rotation_mode = "XYZ"
            obj.location = (0.0, 0.0, 0.0)
            obj.rotation_euler = (0.0, 0.0, 0.0)
            obj.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
            obj.rotation_axis_angle = (0.0, 0.0, 1.0, 0.0)
            obj.scale = (1.0, 1.0, 1.0)
            obj.matrix_world = ((1, 0, 0, 0), (0, 1, 0, 0), (0, 0, 1, 0), (0, 0, 0, 1))
            obj.parent = None
            obj.parent_type = "OBJECT"
            obj.parent_bone = ""
            obj.vertex_groups = []
            obj.modifiers = []
            obj.constraints = []
            obj.animation_data = None
            obj.particle_systems = ()
            obj.data = mesh_id
            obj.material_slots = []
            obj.active_shape_key_index = 0
            obj.active_shape_key = None
            return obj

        staged_obj = make_mesh_obj(
            "__angelo_clone_FaceA", 5001, staged_mesh, staged_key,
            [
                make_driver('key_blocks["brow"].value', "MESH", staged_mesh, '["brow_gain"]'),
                make_driver('key_blocks["wink"].value', "KEY", staged_key, 'key_blocks["ctrl"].value'),
            ],
        )
        live_split_ok = make_mesh_obj(
            "FaceA", 5002, split_mesh, split_key,
            [
                make_driver('key_blocks["brow"].value', "MESH", split_mesh, '["brow_gain"]'),
                make_driver('key_blocks["wink"].value', "KEY", split_key, 'key_blocks["ctrl"].value'),
            ],
        )
        refs = {staged_obj.as_pointer(): "FaceA", staged_mesh.as_pointer(): "FaceMesh"}
        sources = {"10": ["meshes", "FaceMesh"], "11": ["shape_keys", "Key"]}
        owned = {2001, 2002, 2003, 2004, 5001}

        # Direct id_ref checks: own-mesh and own-Key normalize to self:data / self:key in both snapshots.
        self.assertEqual(id_ref(staged_mesh, refs, sources, owned, (), owner=staged_obj), "self:data")
        self.assertEqual(id_ref(split_mesh, {}, owner=live_split_ok), "self:data")
        self.assertEqual(id_ref(staged_key, refs, sources, owned, (), owner=staged_obj), "self:key")
        self.assertEqual(id_ref(split_key, {}, owner=live_split_ok), "self:key")
        # Stale post-commit targets still pointing at original shared FaceMesh / Key DO NOT match self:data / self:key.
        self.assertEqual(id_ref(orig_mesh, {}, owner=live_split_ok), "FaceMesh")
        self.assertNotEqual(id_ref(orig_mesh, {}, owner=live_split_ok), "self:data")
        self.assertEqual(id_ref(orig_key, {}, owner=live_split_ok), "key:FaceMesh")
        self.assertNotEqual(id_ref(orig_key, {}, owner=live_split_ok), "self:key")
        # A staged reference copy of the original mesh/Key is NOT confused with staged_obj's own private copy.
        self.assertEqual(id_ref(ref_orig_mesh, refs, sources, owned, (), owner=staged_obj), "FaceMesh")
        self.assertEqual(id_ref(ref_orig_key, refs, sources, owned, (), owner=staged_obj), "key:FaceMesh")
        # Unrelated external mesh/Key still compares by name.
        self.assertEqual(id_ref(other_mesh, {}, owner=live_split_ok), "OtherMesh")
        self.assertEqual(id_ref(other_key, {}, owner=live_split_ok), "key:OtherMesh")

        # Full snapshot checks: correct split commit matches staged snapshot; stale mesh or Key target fails!
        expected = snapshot(staged_obj, refs, sources, owned, ())
        self.assertEqual(snapshot(live_split_ok), expected)

        live_stale_mesh = make_mesh_obj(
            "FaceA", 5002, split_mesh, split_key,
            [
                make_driver('key_blocks["brow"].value', "MESH", orig_mesh, '["brow_gain"]'),
                make_driver('key_blocks["wink"].value', "KEY", split_key, 'key_blocks["ctrl"].value'),
            ],
        )
        self.assertNotEqual(snapshot(live_stale_mesh), expected)

        live_stale_key = make_mesh_obj(
            "FaceA", 5002, split_mesh, split_key,
            [
                make_driver('key_blocks["brow"].value', "MESH", split_mesh, '["brow_gain"]'),
                make_driver('key_blocks["wink"].value', "KEY", orig_key, 'key_blocks["ctrl"].value'),
            ],
        )
        self.assertNotEqual(snapshot(live_stale_key), expected)

    def test_nla_action_content_uses_assigned_slot_and_rejects_interpolation_or_handle_changes(self):
        fake_data = types.SimpleNamespace()
        ns, _ = _load_modules(fake_data)
        action_content = ns["action_content"]

        slot_used = _FakeSlot("KEUsed", 1)
        slot_other = _FakeSlot("KEOther", 2)

        def make_clip(name, interp="LINEAR", easing="AUTO", handle_left=(14.0, 0.9),
                      handle_right=(6.0, 0.3), handle_left_type="FREE", handle_right_type="FREE",
                      back=0.0, amplitude=0.0, period=0.0, other_y=0.9):
            used_curve = _FakeFCurve('key_blocks["squint"].value', [
                _FakeKeyframe(1.0, 0.1, interpolation=interp, easing=easing,
                              handle_right=handle_right, handle_right_type=handle_right_type,
                              back=back, amplitude=amplitude, period=period),
                _FakeKeyframe(20.0, 0.7, interpolation=interp, easing=easing,
                              handle_left=handle_left, handle_left_type=handle_left_type,
                              back=back, amplitude=amplitude, period=period),
            ])
            other_curve = _FakeFCurve('key_blocks["squint"].value', [
                _FakeKeyframe(1.0, other_y, interpolation="CONSTANT"),
            ])
            return _FakeAction(name, {slot_used: _FakeChannelbag([used_curve]),
                                      slot_other: _FakeChannelbag([other_curve])})

        base_lin = make_clip("Clip", interp="LINEAR")
        renamed_lin = make_clip("Clip.001", interp="LINEAR", other_y=0.123)
        # Renamed action + unrelated other-slot edit still matches the assigned slot's playback.
        self.assertEqual(action_content(base_lin, slot_used), action_content(renamed_lin, slot_used))
        # Linear -> constant on keys at frames 1 and 20 MUST NOT match.
        self.assertNotEqual(action_content(base_lin, slot_used),
                            action_content(make_clip("Clip.001", interp="CONSTANT"), slot_used))
        # Easing change on an interpolation mode (CUBIC) that consumes easing MUST NOT match.
        base_cubic = make_clip("Clip", interp="CUBIC", easing="EASE_IN")
        self.assertNotEqual(action_content(base_cubic, slot_used),
                            action_content(make_clip("Clip.001", interp="CUBIC", easing="EASE_OUT"), slot_used))
        # Bezier handle position or type change on BEZIER (which consumes handles) MUST NOT match.
        base_bez = make_clip("Clip", interp="BEZIER", handle_left=(14.0, 0.9), handle_right=(6.0, 0.3),
                             handle_left_type="FREE", handle_right_type="FREE")
        self.assertNotEqual(action_content(base_bez, slot_used),
                            action_content(make_clip("Clip.001", interp="BEZIER", handle_left=(12.0, 0.4)), slot_used))
        self.assertNotEqual(action_content(base_bez, slot_used),
                            action_content(make_clip("Clip.001", interp="BEZIER", handle_right=(8.0, 0.5)), slot_used))
        self.assertNotEqual(action_content(base_bez, slot_used),
                            action_content(make_clip("Clip.001", interp="BEZIER", handle_left_type="ALIGNED"), slot_used))
        self.assertNotEqual(action_content(base_bez, slot_used),
                            action_content(make_clip("Clip.001", interp="BEZIER", handle_right_type="VECTOR"), slot_used))
        # Back overshoot change on BACK (which consumes back) MUST NOT match.
        base_back = make_clip("Clip", interp="BACK", easing="EASE_OUT", back=1.70158)
        self.assertNotEqual(action_content(base_back, slot_used),
                            action_content(make_clip("Clip.001", interp="BACK", easing="EASE_OUT", back=3.0), slot_used))
        # Elastic amplitude / period changes on ELASTIC (which consumes both) MUST NOT match.
        base_elastic = make_clip("Clip", interp="ELASTIC", easing="EASE_OUT", amplitude=0.5, period=0.3)
        self.assertNotEqual(action_content(base_elastic, slot_used),
                            action_content(make_clip("Clip.001", interp="ELASTIC", easing="EASE_OUT",
                                                     amplitude=1.5, period=0.3), slot_used))
        self.assertNotEqual(action_content(base_elastic, slot_used),
                            action_content(make_clip("Clip.001", interp="ELASTIC", easing="EASE_OUT",
                                                     amplitude=0.5, period=0.8), slot_used))
        # Unassigned slot plays nothing (not flattened across other slots).
        self.assertEqual(action_content(base_lin, None), [])
        self.assertNotEqual(action_content(base_lin, slot_used), action_content(base_lin, slot_other))

    def test_nla_strip_signature_catches_blend_fade_auto_blend_and_animated_controls(self):
        fake_data = types.SimpleNamespace()
        ns, _ = _load_modules(fake_data)
        strip_sig = ns["nla_strip_signature"]
        snapshot = ns["snapshot"]

        slot_used = _FakeSlot("KEUsedSlot", 1)
        slot_other = _FakeSlot("KEUnusedSlot", 2)

        def make_strip(action_name="Clip", *, blend_in=0.0, blend_out=4.0, use_auto_blend=False,
                       use_animated_influence=False, influence=1.0, use_animated_time=False,
                       use_animated_time_cyclic=False, strip_time=0.0, fcurves=(), modifiers=(), other_y=0.9):
            used_curve = _FakeFCurve('key_blocks["squint"].value', [
                _FakeKeyframe(1.0, 0.1, interpolation="LINEAR"),
                _FakeKeyframe(20.0, 0.7, interpolation="LINEAR"),
            ])
            other_curve = _FakeFCurve('key_blocks["squint"].value', [
                _FakeKeyframe(1.0, other_y, interpolation="CONSTANT"),
            ])
            act = _FakeAction(action_name, {slot_used: _FakeChannelbag([used_curve]),
                                            slot_other: _FakeChannelbag([other_curve])})
            return types.SimpleNamespace(
                name="Commit key strip", type="CLIP", mute=False, action=act, action_slot=slot_used,
                frame_start=1.0, frame_end=20.0, action_frame_start=1.0, action_frame_end=20.0,
                scale=1.0, repeat=1.0, use_reverse=False, blend_type="REPLACE", extrapolation="HOLD",
                blend_in=blend_in, blend_out=blend_out, use_auto_blend=use_auto_blend,
                use_animated_influence=use_animated_influence, influence=influence,
                use_animated_time=use_animated_time, use_animated_time_cyclic=use_animated_time_cyclic,
                strip_time=strip_time, fcurves=list(fcurves),
                modifiers=[types.SimpleNamespace(type=kind) for kind in modifiers],
            )

        def snap_nla(strip):
            track = types.SimpleNamespace(name="Commit key nla", mute=False, strips=[strip])
            anim = types.SimpleNamespace(action=None, action_slot=None, nla_tracks=[track], drivers=[])
            keys = types.SimpleNamespace(key_blocks=[], animation_data=anim)
            mesh = types.SimpleNamespace(vertices=[], edges=[], polygons=[], uv_layers=[], shape_keys=keys)
            obj = types.SimpleNamespace(
                type="MESH", rotation_mode="XYZ", location=(0, 0, 0), rotation_euler=(0, 0, 0),
                rotation_quaternion=(1, 0, 0, 0), rotation_axis_angle=(0, 0, 1, 0), scale=(1, 1, 1),
                matrix_world=((1, 0, 0, 0), (0, 1, 0, 0), (0, 0, 1, 0), (0, 0, 0, 1)),
                parent=None, parent_type="OBJECT", parent_bone="", vertex_groups=[],
                modifiers=[], constraints=[], animation_data=None, particle_systems=(),
                data=mesh, material_slots=[], active_shape_key_index=0, active_shape_key=None,
            )
            return snapshot(obj)["shape_keys"]["nla"]

        base = make_strip()
        # Renamed action + unrelated other-slot edit with identical fade/controls matches.
        self.assertEqual(strip_sig(base), strip_sig(make_strip("Clip.001", other_y=0.2)))
        self.assertEqual(snap_nla(base), snap_nla(make_strip("Clip.001", other_y=0.2)))

        # Dropped manual Blend Out (4.0 -> 0.0) MUST be caught by both strip signature and full snapshot!
        dropped_blend_out = make_strip(blend_out=0.0)
        self.assertNotEqual(strip_sig(base), strip_sig(dropped_blend_out))
        self.assertNotEqual(snap_nla(base), snap_nla(dropped_blend_out))

        # Changed blend_in, use_auto_blend, animated influence/time controls, strip F-Curves, and strip modifiers MUST fail!
        self.assertNotEqual(strip_sig(base), strip_sig(make_strip(blend_in=2.0)))
        self.assertNotEqual(strip_sig(base), strip_sig(make_strip(use_auto_blend=True)))
        self.assertNotEqual(strip_sig(base), strip_sig(make_strip(use_animated_influence=True)))
        self.assertNotEqual(strip_sig(base), strip_sig(make_strip(use_animated_influence=True, influence=0.5)))
        self.assertNotEqual(strip_sig(base), strip_sig(make_strip(use_animated_time=True)))
        self.assertNotEqual(strip_sig(base), strip_sig(make_strip(use_animated_time=True, strip_time=8.0)))
        self.assertNotEqual(strip_sig(base), strip_sig(make_strip(use_animated_time=True, use_animated_time_cyclic=True)))
        inf_curve = _FakeFCurve("influence", [_FakeKeyframe(1.0, 1.0), _FakeKeyframe(20.0, 0.25)])
        inf_curve_alt = _FakeFCurve("influence", [_FakeKeyframe(1.0, 1.0), _FakeKeyframe(20.0, 0.75)])
        with_curve = make_strip(use_animated_influence=True, fcurves=[inf_curve])
        self.assertNotEqual(strip_sig(make_strip(use_animated_influence=True)), strip_sig(with_curve))
        self.assertNotEqual(strip_sig(with_curve), strip_sig(make_strip(use_animated_influence=True, fcurves=[inf_curve_alt])))
        self.assertNotEqual(strip_sig(base), strip_sig(make_strip(modifiers=("NOISE",))))

    def test_cyclorama_camera_space_depth_rejects_off_axis_front_wall_vertex(self):
        fake_data = types.SimpleNamespace()
        _, waves_mod = _load_modules(fake_data)
        behind = waves_mod.cyclorama_behind_subject

        # Camera at (0, -10, 0) looking straight along +Y: local -Z maps to world +Y.
        # Columns: X=(1,0,0), Y=(0,0,1), Z=(0,-1,0) -> M @ (0,0,-1) = (0,1,0).
        camera = types.SimpleNamespace(
            matrix_world=_Mat4(((1, 0, 0), (0, 0, -1), (0, 1, 0)), (0.0, -10.0, 0.0)),
        )
        # 2 m box centered at origin: corners span y in [-1, 1], camera-space depth in [9, 11].
        corners = [_Vec((x, y, z)) for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)]
        # Off-axis front wall vertex: x=20, y=-2 (depth 8 < farthest corner depth 11),
        # even though radial distance sqrt(20^2 + 8^2) = 21.54 > subject center radial distance 10!
        off_axis_front = [_Vec((20.0, -2.0, 5.0))]
        self.assertFalse(behind(camera, corners, off_axis_front))
        # High wall vertex directly above subject front face (depth 9.5 < farthest corner depth 11) is also rejected.
        high_front = [_Vec((0.0, -0.5, 25.0))]
        self.assertFalse(behind(camera, corners, high_front))
        # True wall behind the farthest corner (y = 5 -> depth 15 > 11) passes.
        true_back = [_Vec((-5.0, 5.0, 3.0)), _Vec((5.0, 5.0, 9.0))]
        self.assertTrue(behind(camera, corners, true_back))
        self.assertFalse(behind(camera, corners, []))


if __name__ == "__main__":
    unittest.main()
