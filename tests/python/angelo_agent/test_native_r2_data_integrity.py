# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Round 2 P0/P1 Data Integrity, Playback, EXR, Pose Connector, and Mesh-Buffer regression tests."""

import suite_isolation  # noqa: F401  First: never sees real provider accounts.

import copy
import json
import math
from pathlib import Path
import re
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(ROOT / "scripts/angelo"))

from blender_stand_in import StandIn  # noqa: E402
from test_native_v300_safety_fixes import (  # noqa: E402
    _FakeMesh,
    _FakeNamedCollection,
    _FakeObj,
    _FakeScene,
    _Mat4,
    _Vec3,
)


class _FastPosAttrData:
    """Mock Blender 5.x ``mesh.attributes['position'].data`` that tracks fast-path usage."""

    def __init__(self, coords_n3):
        self._co = np.array(coords_n3, dtype=np.float32).reshape((-1, 3))
        self.gets = 0
        self.sets = 0

    def __len__(self):
        return len(self._co)

    def foreach_get(self, attr, dst):
        assert attr == "vector"
        self.gets += 1
        dst[:] = self._co.ravel()

    def foreach_set(self, attr, src):
        assert attr == "vector"
        self.sets += 1
        self._co = np.array(src, dtype=np.float32).reshape((-1, 3))


class _FastMesh(_FakeMesh):
    """Mesh mock exposing Blender 5.x ``attributes['position']`` so ``mesh_buffers`` uses the C fast path."""

    def __init__(self, name, verts_n3, polys=(), edges=(), session_uid=0, users=1):
        super().__init__(name, verts_n3, polys=polys, edges=edges)
        self.session_uid = session_uid
        self.users = users
        self.pos_data = _FastPosAttrData(verts_n3)
        self.attributes["position"] = types.SimpleNamespace(
            name="position", domain="POINT", data_type="FLOAT_VECTOR", data=self.pos_data,
        )
        # Keep legacy vertices synced for length queries; fail loudly if legacy co foreach_get/set is called!
        orig_verts = self.vertices

        class _StrictVerts:
            def __len__(self_v):
                return len(self.pos_data._co)

            def __iter__(self_v):
                for i in range(len(self.pos_data._co)):
                    yield types.SimpleNamespace(co=_Vec3(self.pos_data._co[i]), index=i, groups=[])

            def foreach_get(self_v, attr, dst):
                if attr == "normal":
                    dst[:] = np.tile(np.array([0.0, 0.0, 1.0], dtype=np.float32), (len(self.pos_data._co), 1)).ravel()
                    return
                raise AssertionError(f"Legacy vertices.foreach_get({attr!r}) should use mesh_buffers!")

            def foreach_set(self_v, attr, src):
                raise AssertionError(f"Legacy vertices.foreach_set({attr!r}) should use mesh_buffers!")

        self._orig_verts = orig_verts
        self.vertices = _StrictVerts()
        self.shape_keys = None

    __eq__ = object.__eq__
    __ne__ = object.__ne__
    __hash__ = object.__hash__

    def copy(self):
        cloned = _FastMesh(
            f"{self.name}.001", self.pos_data._co.copy(),
            polys=[p.vertices for p in self.polygons],
            edges=[e.vertices for e in self.edges],
            session_uid=self.session_uid + 10000 if self.session_uid else 0,
            users=1,
        )
        for k, v in self.items():
            cloned[k] = v
        return cloned


class _FakeAttrWithLen:
    def __init__(self, name, vals, *, domain="POINT", data_type="FLOAT"):
        self.name = name
        self.domain = domain
        self.data_type = data_type
        self.data = self._Data(vals)

    class _Data:
        def __init__(self, vals):
            self._vals = np.array(vals, dtype=np.float32).ravel()

        def __len__(self):
            return len(self._vals)

        def foreach_get(self, attr, dst):
            assert attr == "value"
            dst[:] = self._vals

        def foreach_set(self, attr, src):
            assert attr == "value"
            self._vals = np.array(src, dtype=np.float32).ravel()


class _FakeKeyPoint:
    def __init__(self, frame, value):
        self.co = [float(frame), float(value)]
        self.interpolation = "BEZIER"
        self.handle_left_type = "AUTO_CLAMPED"
        self.handle_right_type = "AUTO_CLAMPED"


class _FakeKeyPoints(list):
    def insert(self, frame, value, options=None):
        kp = _FakeKeyPoint(frame, value)
        self.append(kp)
        self.sort(key=lambda p: p.co[0])
        return kp

    def remove(self, kp, fast=False):
        super().remove(kp)


class _FakeFCurve:
    def __init__(self, data_path, array_index, keys=()):
        self.data_path = data_path
        self.array_index = int(array_index)
        self.group = None
        self.keyframe_points = _FakeKeyPoints(_FakeKeyPoint(f, v) for f, v in keys)
        self.updated = 0

    def update(self):
        self.keyframe_points.sort(key=lambda p: p.co[0])
        self.updated += 1


class _FakeFCurves(list):
    def new(self, data_path, index=0):
        fc = _FakeFCurve(data_path, index)
        self.append(fc)
        return fc


class _FakeGroups(dict):
    def new(self, name):
        g = types.SimpleNamespace(name=name)
        self[name] = g
        return g


class _FakeNlaStrips(list):
    def new(self, name, start, action):
        s = types.SimpleNamespace(
            name=name, frame_start=float(start), frame_end=float(start) + 10.0,
            action=action, action_frame_start=1.0, action_frame_end=10.0, scale=1.0,
        )
        self.append(s)
        return s

    def remove(self, strip):
        super().remove(strip)


class _FakeNlaTrack:
    def __init__(self, name):
        self.name = name
        self.strips = _FakeNlaStrips()


class _FakeNlaTracks(list):
    def get(self, name, default=None):
        for t in self:
            if t.name == name:
                return t
        return default

    def new(self):
        t = _FakeNlaTrack("NlaTrack")
        self.append(t)
        return t


class _FakeAction(dict):
    def __init__(self, name, frame_range=(1, 10)):
        super().__init__()
        self.name = name
        self.frame_range = frame_range
        self.slots = types.SimpleNamespace(new=lambda id_type="OBJECT", name="": types.SimpleNamespace(name=name))


class TestRound2DataIntegrityFixes(unittest.TestCase):
    """Comprehensive regressions for all 11 Round 2 P0/P1 & latency fixes."""

    # ---- 1. R2-P0-03: playback_cache_rest.py & playback_cache_live.py ----
    def test_01_playback_cache_rename_replace_linked_dups_topology_and_mesh_buffers(self):
        with StandIn(["playback_cache_live", "playback_cache_rest", "skin_voxel_ops",
                      "skin_voxel_spec", "edit_tool_hold", "mesh_buffers"]) as mods:
            pcl = mods["playback_cache_live"]
            pcr = mods["playback_cache_rest"]
            svo = mods["skin_voxel_ops"]
            bpy = sys.modules["bpy"]
            bpy.app.background = True
            bpy.app.handlers.frame_change_pre = []
            bpy.app.handlers.depsgraph_update_post = []
            bpy.app.handlers.load_pre = []
            bpy.app.handlers.save_pre = []
            bpy.app.timers.is_registered = lambda _fn: False

            scene = _FakeScene("AnimScene", session_uid=55)
            rest_co = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]], dtype=np.float32)
            hero_mesh = _FastMesh("HeroMesh", rest_co, polys=[(0, 1, 2)], edges=[(0, 1), (1, 2), (2, 0)], session_uid=201)
            hero = _FakeObj("HeroChar", "MESH", hero_mesh)
            hero.session_uid = 101
            hero["angelo_cached_playback_swap"] = True
            m_arm = hero.modifiers.new("Rig", "ARMATURE")
            scene.objects.add(hero)

            bpy.data.scenes = _FakeNamedCollection({"AnimScene": scene})
            bpy.data.objects = _FakeNamedCollection({"HeroChar": hero})
            bpy.data.meshes = _FakeNamedCollection({"HeroMesh": hero_mesh})

            pcl.reset_playback_cache_state()
            f1_co = (rest_co + 3.0).ravel()
            svo.PLAYBACK_FRAME_CACHE[("AnimScene", 1)] = {"HeroChar": f1_co}
            pcl._CACHE_STATE["scene_name"] = "AnimScene"
            pcl._CACHE_STATE["cached_frames"] = {1}

            scene.frame_current = 1
            pcl._on_frame_change_cached(scene)
            # Fast mesh_buffers path used (strict _FastMesh asserts zero legacy foreach_get/set!)
            self.assertGreater(hero_mesh.pos_data.gets, 0)
            self.assertGreater(hero_mesh.pos_data.sets, 0)
            self.assertFalse(m_arm.show_viewport)
            np.testing.assert_allclose(hero_mesh.pos_data._co.ravel(), f1_co)

            # Astra's rename-restore repro: rename HeroChar -> HeroChar_Renamed and create brand-new HeroChar!
            scene.objects.pop("HeroChar")
            bpy.data.objects.pop("HeroChar")
            hero.name = "HeroChar_Renamed"
            scene.objects.add(hero)
            bpy.data.objects.add(hero)

            new_co = np.array([[9.0, 9.0, 9.0], [10.0, 9.0, 9.0], [9.0, 10.0, 9.0]], dtype=np.float32)
            new_mesh = _FastMesh("NewMesh", new_co, polys=[(0, 1, 2)], edges=[(0, 1), (1, 2), (2, 0)], session_uid=998)
            new_obj = _FakeObj("HeroChar", "MESH", new_mesh)
            new_obj.session_uid = 999
            m_new = new_obj.modifiers.new("Rig", "ARMATURE")
            m_new.show_viewport = False
            scene.objects.add(new_obj)
            bpy.data.objects.add(new_obj)
            bpy.data.meshes.add(new_mesh)

            # Restore must target HeroChar_Renamed by session_uid and NEVER touch new HeroChar!
            pcl._on_save_pre()
            np.testing.assert_allclose(hero_mesh.pos_data._co, rest_co)
            self.assertTrue(m_arm.show_viewport)
            np.testing.assert_allclose(new_mesh.pos_data._co, new_co)
            self.assertFalse(m_new.show_viewport)
            self.assertEqual(len(pcr.last_restore_failures()), 0)

            # Linked duplicates sharing ONE mesh datablock capture ONE true rest pose before first deformation!
            shared_rest = np.array([[0.0, 0.0, 0.0], [2.0, 0.0, 0.0], [0.0, 2.0, 0.0]], dtype=np.float32)
            shared_mesh = _FastMesh("SharedM", shared_rest, polys=[(0, 1, 2)], edges=[(0, 1), (1, 2), (2, 0)], session_uid=301, users=2)
            dup_a = _FakeObj("DupA", "MESH", shared_mesh)
            dup_a.session_uid = 310
            dup_a["angelo_cached_playback_swap"] = True
            ma = dup_a.modifiers.new("RigA", "ARMATURE")
            dup_b = _FakeObj("DupB", "MESH", shared_mesh)
            dup_b.session_uid = 311
            dup_b["angelo_cached_playback_swap"] = True
            mb = dup_b.modifiers.new("RigB", "ARMATURE")
            scene.objects.add(dup_a)
            scene.objects.add(dup_b)
            bpy.data.objects.add(dup_a)
            bpy.data.objects.add(dup_b)
            bpy.data.meshes.add(shared_mesh)

            svo.PLAYBACK_FRAME_CACHE[("AnimScene", 2)] = {
                "DupA": (shared_rest + 4.0).ravel(),
                "DupB": (shared_rest + 7.0).ravel(),
            }
            pcl._CACHE_STATE["cached_frames"].add(2)
            scene.frame_current = 2
            pcl._on_frame_change_cached(scene)
            # Only ONE mesh rest snapshot stored for SharedM with true pre-deformation coords!
            self.assertEqual(len(pcr._MESH_REST_STATE), 1)
            np.testing.assert_allclose(pcr._REST_STATE["DupA"]["co"], shared_rest.ravel())
            np.testing.assert_allclose(pcr._REST_STATE["DupB"]["co"], shared_rest.ravel())
            self.assertFalse(ma.show_viewport)
            self.assertFalse(mb.show_viewport)

            pcl.restore_rest_state(scene)
            np.testing.assert_allclose(shared_mesh.pos_data._co, shared_rest)
            self.assertTrue(ma.show_viewport)
            self.assertTrue(mb.show_viewport)

            # Topology mismatch (same vertex count, different edge/poly count) refuses write & logs failure cleanly
            scene.frame_current = 2
            pcl._on_frame_change_cached(scene)
            deformed_before_topo_edit = shared_mesh.pos_data._co.copy()
            shared_mesh.polygons.append(types.SimpleNamespace(vertices=(0, 2, 1)))
            pcl.restore_rest_state(scene)
            np.testing.assert_allclose(shared_mesh.pos_data._co, deformed_before_topo_edit)
            fails = pcr.last_restore_failures()
            self.assertTrue(any(f["reason"] == "topology_mismatch" for f in fails), fails)
            self.assertEqual(len(pcr._MESH_REST_STATE), 0)

    # ---- 2. R2-P0-04: v300_commit_helpers.py, perf_deep_exr_ops.py & perf_deep_exr_trace.py ----
    def test_02_deep_exr_multiframe_rollback_evaluated_depsgraph_and_ray_budget(self):
        with StandIn(["perf_deep_exr_trace", "refusal_codes", "v300_commit_helpers",
                      "v300_commit_hooks", "v300_path_guard", "owned_paths"]) as mods:
            perf_deep_exr_trace = mods["perf_deep_exr_trace"]
            refusal_codes = mods["refusal_codes"]
            v300_commit_helpers = mods["v300_commit_helpers"]
            v300_commit_hooks = mods["v300_commit_hooks"]
            self._run_deep_exr_checks(perf_deep_exr_trace, refusal_codes, v300_commit_helpers, v300_commit_hooks)

    def _run_deep_exr_checks(self, perf_deep_exr_trace, refusal_codes, v300_commit_helpers, v300_commit_hooks):

        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td).resolve()
            # Pre-existing frames 1..3 including beauty_multilayer_f0001..0003.exr!
            pre_contents = {}
            for fr in (1, 2, 3):
                names = v300_commit_helpers.deep_exr_frame_filenames(fr)
                for key, fname in names.items():
                    fp = out_dir / fname
                    payload = f"OLD_{key}_FRAME_{fr}".encode("utf-8")
                    fp.write_bytes(payload)
                    pre_contents[fp] = payload
            pre_chan = out_dir / v300_commit_helpers.DEEP_EXR_CAMERA_CHAN_NAME
            pre_chan.write_bytes(b"OLD_CHAN")
            pre_contents[pre_chan] = b"OLD_CHAN"

            params = {
                "operation": "EXPORT_DEEP_AND_COMP", "output_dir": str(out_dir),
                "frame_start": 1, "frame_end": 3, "width": 4, "height": 4, "depth_slices": 2,
            }
            live_scene = types.SimpleNamespace(name="Scene", frame_start=1, frame_end=3, objects={})
            with patch.object(v300_commit_helpers, "require_write_path", side_effect=lambda p: Path(p)):
                planned = v300_commit_helpers._planned_deep_exr_files(out_dir, live_scene, params)
            for fr in (1, 2, 3):
                self.assertIn(out_dir / f"beauty_multilayer_f{fr:04d}.exr", planned)
                self.assertIn(out_dir / f"deep_f{fr:04d}.npz", planned)
                self.assertIn(out_dir / f"deep_scanline_f{fr:04d}.exr", planned)

            # Simulate commit overwriting all frames 1..3, then run rollback -> ALL pre-existing frames 1..3 restored!
            def _fake_exec(_sc, p, _nulls):
                od = Path(p["output_dir"])
                written = []
                for fr in (1, 2, 3):
                    for fn in v300_commit_helpers.deep_exr_frame_filenames(fr).values():
                        fp = od / fn
                        fp.write_bytes(f"NEW_OVERWRITE_{fr}".encode("utf-8"))
                        written.append(str(fp))
                (od / "camera_track.chan").write_bytes(b"NEW_CHAN")
                (od / "compositor_exchange.json").write_bytes(b"{}")
                written.extend([str(od / "camera_track.chan"), str(od / "compositor_exchange.json")])
                return {"written_files": written, "frames_exported": 3}

            fake_mod = types.ModuleType("angelo_agent.perf_deep_exr_ops")
            fake_mod.execute_deep_exr_exchange = _fake_exec
            stage = types.SimpleNamespace(
                originals={}, context=types.SimpleNamespace(aliases={}),
                extras={"v300_deep_exr": [{"params": params, "null_handles": []}]},
            )
            journal = []
            with (
                patch.dict(sys.modules, {"angelo_agent.perf_deep_exr_ops": fake_mod}),
                patch.object(v300_commit_helpers, "require_write_path", side_effect=lambda p: Path(p)),
            ):
                v300_commit_hooks.apply(stage, live_scene, undo_journal=journal)
            for fp in pre_contents:
                self.assertNotEqual(fp.read_bytes(), pre_contents[fp])
            for fn in reversed(journal):
                fn()
            # Every single pre-existing frame 1..3 (especially beauty_multilayer_f0002/0003.exr) MUST be restored!
            for fp, orig in pre_contents.items():
                self.assertTrue(fp.is_file(), f"Rollback deleted pre-existing file {fp.name}!")
                self.assertEqual(fp.read_bytes(), orig)
            self.assertFalse((out_dir / "compositor_exchange.json").exists())

        # Evaluated depsgraph deformation & to_mesh_clear() in perf_deep_exr_trace
        cleared = []
        seen_meshes = []
        rest_mesh = types.SimpleNamespace(name="RestPoseMesh")
        posed_mesh = types.SimpleNamespace(name="PosedDeformedMesh")

        class _EvalObj:
            matrix_world = _Mat4()

            def to_mesh(self):
                return posed_mesh

            def to_mesh_clear(self):
                cleared.append(True)

        posed_obj = types.SimpleNamespace(
            name="RiggedHero", type="MESH", hide_render=False, data=rest_mesh,
            matrix_world=_Mat4(), active_material=None,
            evaluated_get=lambda _dg: _EvalObj(),
        )
        cam_mw = np.eye(4, dtype=np.float64)
        cam_mw[:3, 3] = [0.0, -5.0, 0.0]
        cam = types.SimpleNamespace(
            name="Cam", type="CAMERA", matrix_world=_Mat4(cam_mw),
            data=types.SimpleNamespace(view_frame=lambda scene=None: [
                _Vec3((0.5, 1.0, 0.5)), _Vec3((0.5, 1.0, -0.5)),
                _Vec3((-0.5, 1.0, -0.5)), _Vec3((-0.5, 1.0, 0.5)),
            ]),
        )
        fake_bm = types.SimpleNamespace(
            verts=[types.SimpleNamespace(co=_Vec3((0, 0, 0)))], faces=[],
            from_mesh=lambda m: seen_meshes.append(m), normal_update=lambda: None, free=lambda: None,
        )
        bm_mod = types.SimpleNamespace(
            new=lambda: fake_bm,
            ops=types.SimpleNamespace(transform=lambda *a, **k: None, reverse_faces=lambda *a, **k: None),
        )
        bvh_cls = types.SimpleNamespace(FromBMesh=lambda _bm: types.SimpleNamespace(ray_cast=lambda *a: (None, None, None, None)))
        sc = types.SimpleNamespace(objects=[posed_obj, cam])
        perf_deep_exr_trace._trace_deep_strata_full(
            sc, cam, 2, 2, 2, vector_cls=_Vec3, bvh_cls=bvh_cls, bmesh_mod=bm_mod, depsgraph=object(),
        )
        self.assertEqual(seen_meshes, [posed_mesh])
        self.assertEqual(cleared, [True])

        # Huge mesh count triggers LIMIT_EXCEEDED refusal
        huge_scene = types.SimpleNamespace(
            objects=[types.SimpleNamespace(type="MESH", hide_render=False)
                     for _ in range(perf_deep_exr_trace.MAX_DEEP_MESH_OBJECTS + 1)]
        )
        with self.assertRaises(refusal_codes.RefusalError) as cm:
            perf_deep_exr_trace._trace_deep_strata_full(
                huge_scene, cam, 4, 4, 2, vector_cls=_Vec3, bvh_cls=bvh_cls, bmesh_mod=bm_mod,
            )
        self.assertEqual(cm.exception.code, "LIMIT_EXCEEDED")

    # ---- 3. R2-P0-05 & R2-P1-03: Pose Connector ----
    def test_03_pose_connector_unrelated_keys_nla_preserve_stale_gaps_and_ghost_root(self):
        from angelo_agent import motion_combo_nla as cnla, motion_combo_preview as preview, motion_combo_spec as spec

        # 3a. Stale transition invalidation on nudge, reorder, drop, and delete
        p1 = spec.pose_slot(1, pose_id="pose:a", pose={"location": (0.0, 0.0, 0.0)}, root=(0.0, 0.0, 0.0))
        c1 = spec.clip_slot("Walk", 20, 11, clip_id="clip:w", start_pose={"location": (0.0, 1.0, 0.0)}, end_pose={"location": (0.0, 2.0, 0.0)})
        p2 = spec.pose_slot(50, pose_id="pose:b", pose={"location": (0.0, 3.0, 0.0)}, root=(0.0, 3.0, 0.0))
        p3 = spec.pose_slot(80, pose_id="pose:c", pose={"location": (0.0, 4.0, 0.0)}, root=(0.0, 4.0, 0.0))
        filled = spec.generate_all_missing_gaps(spec.timeline_state([p1, c1, p2, p3]))["timeline"]
        self.assertEqual(sorted(filled["transitions"].keys()), [0, 1, 2])
        self.assertIn("fingerprint", filled["transitions"][0])

        # Nudge clip:w forward by +5 without pushing following -> gaps 0 and 1 invalidated, gap 2 preserved!
        nudged_items, _ = spec.drag_clip_offset(filled["items"], 1, 5, push_following=False)
        pruned_nudge = spec.prune_stale_transitions(nudged_items, filled["transitions"])
        self.assertNotIn(0, pruned_nudge)
        self.assertNotIn(1, pruned_nudge)
        self.assertIn(2, pruned_nudge)
        gaps_after_nudge = spec.find_timeline_gaps(nudged_items, existing_transitions=filled["transitions"])
        self.assertFalse(gaps_after_nudge[0]["filled"])
        self.assertFalse(gaps_after_nudge[1]["filled"])
        self.assertTrue(gaps_after_nudge[2]["filled"])
        # Overlay rejects stale gap transitions automatically (draws unfilled preview gap instead of stale generated lines)
        ov_stale = preview.build_ghost_and_root_path_overlay(nudged_items, transitions=filled["transitions"])
        self.assertGreater(ov_stale["stats"]["gap_segments"], 0)

        # Reorder items -> changed endpoint IDs invalidate affected gaps
        reordered = spec.reorder_timeline_item(filled["items"], 1, 2)
        pruned_reord = spec.prune_stale_transitions(reordered, filled["transitions"])
        self.assertEqual(len(pruned_reord), 0)

        # Delete pose:b -> adjacent gaps 1 and 2 invalidated, gap 0 preserved!
        del_items, del_trans = spec.delete_timeline_item(filled["items"], 2, transitions=filled["transitions"])
        self.assertEqual(list(del_trans.keys()), [0])
        self.assertEqual(len(del_items), 3)

        # 3b. Ghost root double-offset fix (1x root position, NOT 2x!)
        # Rig sits at (3, 4, 0) rotated 90 deg around Z; Pose 1 captured at (0, 0, 0), Pose 2 at (3, 4, 0)
        rot90_at_340 = _Mat4([
            [0.0, -1.0, 0.0, 3.0],
            [1.0, 0.0, 0.0, 4.0],
            [0.0, 0.0, 1.0, 0.0],
            [0.0, 0.0, 0.0, 1.0],
        ])
        snap1 = types.SimpleNamespace(
            channels={"location": ("Object Transforms", (0.0, 0.0, 0.0), False)},
            lines=(((0.0, 0.0, 0.0), (1.0, 0.0, 1.5)),),
        )
        snap2 = types.SimpleNamespace(
            channels={"location": ("Object Transforms", (3.0, 4.0, 0.0), False)},
            lines=(((0.0, 0.0, 0.0), (1.0, 0.0, 1.5)),),
        )
        ov = preview.overlay_from_combo_entries(
            [({"ease": "FLOW"}, snap1, ()), ({"ease": "FLOW"}, snap2, ())],
            [(1, 1), (20, 20)],
            rig_matrix=rot90_at_340,
        )
        # Pose 1 root = (0,0,0), Pose 2 root = (3,4,0) — NOT (6,8,0)!
        self.assertEqual(ov["path_key_pose_points"][0], (0.0, 0.0, 0.0))
        self.assertEqual(ov["path_key_pose_points"][1], (3.0, 4.0, 0.0))
        # Pose 2 bone tail: Rz(90)@(1,0,1.5) + (3,4,0) = (0,1,1.5) + (3,4,0) = (3,5,1.5)
        pose2_bone_head = ov["ghost_key_pose_lines"][2]
        pose2_bone_tail = ov["ghost_key_pose_lines"][3]
        np.testing.assert_allclose(pose2_bone_head, (3.0, 4.0, 0.0), atol=1e-6)
        np.testing.assert_allclose(pose2_bone_tail, (3.0, 5.0, 1.5), atol=1e-6)

        # 3c. Unrelated-key preservation during retiming (revise_single_gap_on_rig) + cardless NLA preservation
        with StandIn(["motion_combo", "motion_combo_ops", "motion_combo_nla", "motion_combo_spec",
                      "motion_combo_timeline", "motion_combo_preview", "motion_combo_text",
                      "anim_channels", "motion_workspace", "card_kit", "card_scene", "motion_card", "ui_text"]) as mods:
            mc = mods["motion_combo"]
            mops = mods["motion_combo_ops"]
            bpy = sys.modules["bpy"]

            act = _FakeAction("RigAction", frame_range=(1, 60))
            bag = types.SimpleNamespace(fcurves=_FakeFCurves(), groups=_FakeGroups())
            # User-authored unrelated curves inside frames 5..25!
            face_fc = _FakeFCurve('pose.bones["Face"]["blink"]', 0, keys=[(10, 0.8), (15, 0.2)])
            prop_fc = _FakeFCurve('["custom_mood"]', 0, keys=[(12, 1.0)])
            con_fc = _FakeFCurve('pose.bones["Hand.R"].constraints["Copy"].influence', 0, keys=[(14, 0.5)])
            extra_fc = _FakeFCurve('pose.bones["ExtraTail"].location', 2, keys=[(16, 0.35)])
            bag.fcurves.extend([face_fc, prop_fc, con_fc, extra_fc])

            nla_tracks = _FakeNlaTracks()
            ad = types.SimpleNamespace(action=act, action_slot=None, nla_tracks=nla_tracks)
            rig = _FakeObj("HeroRig", "ARMATURE", None)
            rig.animation_data = ad
            rig.animation_data_create = lambda: ad
            rig.update_tag = lambda **_kw: None

            mods["anim_channels"].channelbag = lambda _r, ensure=True: bag
            bpy.data.actions = _FakeNamedCollection({"RigAction": act})

            tl0 = spec.timeline_state([
                spec.pose_slot(1, pose_id="p0", pose={"location": (0.0, 0.0, 0.0), 'pose.bones["Hips"].location': (0.0, 0.0, 1.0)}),
                spec.pose_slot(21, pose_id="p1", pose={"location": (2.0, 0.0, 0.0), 'pose.bones["Hips"].location': (0.0, 0.0, 1.2)}),
            ])
            gen = mc.generate_all_missing_gaps_on_rig(rig, tl0, seed=1)
            self.assertIn(cnla.GAP_CHANNELS_PROP, act)

            # Now retime gap 0 by +8 frames: old interior generated keys cleared, ALL unrelated user keys survive!
            mc.revise_single_gap_on_rig(rig, gen["timeline"], 0, seed=9, delta_frames=8)
            self.assertEqual([kp.co[0] for kp in face_fc.keyframe_points], [10.0, 15.0])
            self.assertEqual([kp.co[0] for kp in prop_fc.keyframe_points], [12.0])
            self.assertEqual([kp.co[0] for kp in con_fc.keyframe_points], [14.0])
            self.assertEqual([kp.co[0] for kp in extra_fc.keyframe_points], [16.0])

            # 3d. Cardless drop_clip preserves existing NLA strips on both PoseConnectorClips and user tracks!
            act_walk = _FakeAction("WalkAct", frame_range=(1, 15))
            act_user = _FakeAction("UserBaseAct", frame_range=(1, 40))
            act_jump = _FakeAction("JumpAct", frame_range=(1, 10))
            bpy.data.actions = _FakeNamedCollection({"WalkAct": act_walk, "UserBaseAct": act_user, "JumpAct": act_jump})
            rig.pop(spec.TIMELINE_PROPERTY, None)
            nla_tracks.clear()
            t_user = nla_tracks.new()
            t_user.name = "UserBaseTrack"
            t_user.strips.new("BaseWalk", 1, act_user)
            t_pc = nla_tracks.new()
            t_pc.name = spec.NLA_TRACK_NAME
            st_ex = t_pc.strips.new("ExistingWalk", 1, act_walk)
            st_ex.frame_end = 15.0

            mops._active_combo_card = lambda: None
            mc.capture_action_clip_slot = lambda _r, a, sf, track_name=spec.NLA_TRACK_NAME: spec.clip_slot(
                a.name, sf, 10, nla_track=track_name,
            )
            op = mops.ANGELO_OT_motion_combo_drop_clip()
            op.action_name = "JumpAct"
            op.start_frame = 25
            op.use_current_frame = False
            op.report = lambda *a: None
            ctx = types.SimpleNamespace(active_object=rig, scene=types.SimpleNamespace(frame_current=25))
            self.assertEqual(op.execute(ctx), {"FINISHED"})
            # UserBaseTrack untouched AND ExistingWalk preserved alongside newly dropped JumpAct!
            self.assertEqual([s.action.name for s in nla_tracks.get("UserBaseTrack").strips], ["UserBaseAct"])
            pc_actions = [s.action.name for s in nla_tracks.get(spec.NLA_TRACK_NAME).strips]
            self.assertEqual(pc_actions, ["WalkAct", "JumpAct"])

    # ---- 4. R2-P1-04: pro_scene_ops.py UNGROUP protection ----
    def test_04_pro_scene_ungroup_refuses_mesh_and_non_angelo_empty(self):
        with StandIn(["pro_scene_ops", "pro_scene_group_live", "mograph_fields_gizmo",
                      "action_budget", "action_context", "refusal_codes"]) as mods:
            pso = mods["pro_scene_ops"]
            rc = mods["refusal_codes"]
            bpy = sys.modules["bpy"]

            scene = _FakeScene("Main")
            mesh_obj = _FakeObj("HeroMesh", "MESH", _FakeMesh("HM", [[0, 0, 0]]))
            plain_empty = _FakeObj("PlainEmpty", "EMPTY", None)
            angelo_grp = _FakeObj("RealGroup", "EMPTY", None)
            angelo_grp[pso.GROUP_PROP] = json.dumps({"group_name": "RealGroup", "members": ["HeroMesh"]})
            mesh_obj.parent = angelo_grp
            for o in (mesh_obj, plain_empty, angelo_grp):
                scene.objects.add(o)
            removed = []
            bpy.data.objects = _FakeNamedCollection({o.name: o for o in (mesh_obj, plain_empty, angelo_grp)})
            bpy.data.objects.remove = lambda o, do_unlink=True: (removed.append(o.name), scene.objects.pop(o.name, None))

            # Refuses real MESH
            with self.assertRaises(rc.RefusalError) as cm1:
                pso._exec_group_live(scene, "UNGROUP", "HeroMesh", [], [0, 0, 0], True, "BEVEL", {})
            self.assertEqual(cm1.exception.code, "VALIDATION")
            self.assertIn("HeroMesh", scene.objects)

            # Refuses non-Angelo EMPTY (missing GROUP_PROP)
            with self.assertRaises(rc.RefusalError) as cm2:
                pso._exec_group_live(scene, "UNGROUP", "PlainEmpty", [], [0, 0, 0], True, "BEVEL", {})
            self.assertEqual(cm2.exception.code, "VALIDATION")
            self.assertIn("PlainEmpty", scene.objects)

            # Genuine Angelo EMPTY with GROUP_PROP succeeds cleanly
            res = pso._exec_group_live(scene, "UNGROUP", "RealGroup", [], [0, 0, 0], True, "BEVEL", {})
            self.assertEqual(res["ungrouped"], "RealGroup")
            self.assertEqual(res["released"], 1)
            self.assertIsNone(mesh_obj.parent)
            self.assertEqual(removed, ["RealGroup"])

    # ---- 5. R2-P1-05: arch_drawing_site_ops.py explicit target refusal ----
    def test_05_arch_2d_drawing_refuses_missing_explicit_targets(self):
        with StandIn(["arch_drawing_site_ops", "arch_drawing_site_gis", "scene_checkpoint_ops",
                      "action_budget", "refusal_codes", "v300_path_guard", "owned_paths"]) as mods:
            ads = mods["arch_drawing_site_ops"]
            rc = mods["refusal_codes"]
            ads._update_stage = lambda _c: None

            scene = _FakeScene("ArchScene")
            wall_a = _FakeObj("Wall_A", "MESH", _FakeMesh("WM", [[0, 0, 0]]))
            wall_b = _FakeObj("Wall_B", "MESH", _FakeMesh("WBM", [[1, 0, 0]]))
            scene.objects.add(wall_a)
            scene.objects.add(wall_b)
            ctx = types.SimpleNamespace(scene=scene, objects={}, aliases={}, track_id=lambda x: x, extras={})

            # ALL missing -> STALE_DEPENDENCY (must NOT fall back to all visible meshes!)
            with self.assertRaises(rc.RefusalError) as cm1:
                ads.apply_arch_2d_drawing(ctx, {"kind": "arch_2d_drawing", "parameters": {
                    "operation": "SECTION_CUT_POCHE", "cut_height_m": 1.2, "target_objects": ["GhostWall"],
                }})
            self.assertEqual(cm1.exception.code, "STALE_DEPENDENCY")

            # PARTIAL missing (1 valid + 1 missing) -> STALE_DEPENDENCY!
            with self.assertRaises(rc.RefusalError) as cm2:
                ads.apply_arch_2d_drawing(ctx, {"kind": "arch_2d_drawing", "parameters": {
                    "operation": "SECTION_CUT_POCHE", "cut_height_m": 1.2, "target_objects": ["Wall_A", "MissingWall"],
                }})
            self.assertEqual(cm2.exception.code, "STALE_DEPENDENCY")

            # Empty/omitted target_objects -> targets all visible meshes cleanly
            res = ads.apply_arch_2d_drawing(ctx, {"kind": "arch_2d_drawing", "parameters": {
                "operation": "SECTION_CUT_POCHE", "cut_height_m": 1.2, "target_objects": [],
            }})
            self.assertTrue(res["planned"])
            self.assertEqual(sorted(ctx.extras["v300_arch_sections"][0]["targets"]), ["Wall_A", "Wall_B"])

    # ---- 6. R2-P1-06: arch_ifc_solids.py IFCBOOLEANRESULT ----
    def test_06_ifc_boolean_union_disjoint_intersection_and_unsupported_diagnostics(self):
        from angelo_agent.arch_ifc_parse import _parse_ifc_entities
        from angelo_agent.arch_ifc_solids import _IfcGeometryResolver

        ifc_text = """ISO-10303-21;
DATA;
#1=IFCCARTESIANPOINT((0.,0.,0.));
#2=IFCDIRECTION((0.,0.,1.));
#3=IFCDIRECTION((1.,0.,0.));
#4=IFCAXIS2PLACEMENT3D(#1,#2,#3);
#5=IFCRECTANGLEPROFILEDEF(.AREA.,$,$,2.,2.);
#10=IFCEXTRUDEDAREASOLID(#5,#4,#2,2.);
#11=IFCCARTESIANPOINT((5.,0.,0.));
#12=IFCAXIS2PLACEMENT3D(#11,#2,#3);
#13=IFCEXTRUDEDAREASOLID(#5,#12,#2,2.);
#14=IFCCARTESIANPOINT((0.5,0.,0.));
#15=IFCAXIS2PLACEMENT3D(#14,#2,#3);
#16=IFCEXTRUDEDAREASOLID(#5,#15,#2,2.);
#20=IFCBOOLEANRESULT(.UNION.,#10,#13);
#21=IFCBOOLEANRESULT(.INTERSECTION.,#10,#13);
#22=IFCBOOLEANRESULT(.INTERSECTION.,#10,#16);
#23=IFCBOOLEANRESULT(.DIFFERENCE.,#10,#16);
#24=IFCBOOLEANRESULT(.DIFFERENCE.,#10,#13);
ENDSEC;
"""
        ents = _parse_ifc_entities(ifc_text)
        res = _IfcGeometryResolver(ents, 1.0, 1.0)
        v1, t1 = res.eval_rep_item(10)
        v2, t2 = res.eval_rep_item(13)

        # UNION merges BOTH operands with offset indices and combined bounding box
        vu, tu = res.eval_rep_item(20)
        self.assertEqual(len(vu), len(v1) + len(v2))
        self.assertEqual(len(tu), len(t1) + len(t2))
        xs = [p[0] for p in vu]
        self.assertAlmostEqual(min(xs), -1.0, places=5)
        self.assertAlmostEqual(max(xs), 6.0, places=5)
        self.assertEqual(res.unsupported_booleans, [])

        # Disjoint INTERSECTION returns clean empty geometry without warning
        vi_dis, ti_dis = res.eval_rep_item(21)
        self.assertEqual((vi_dis, ti_dis), ([], []))
        self.assertEqual(res.unsupported_booleans, [])

        # Disjoint DIFFERENCE returns exact operand 1 without warning
        vd_dis, td_dis = res.eval_rep_item(24)
        self.assertEqual(len(vd_dis), len(v1))
        self.assertEqual(len(td_dis), len(t1))
        self.assertEqual(res.unsupported_booleans, [])

        # Overlapping unsupported solid INTERSECTION & DIFFERENCE do NOT silently return operand 1 & record diagnostics!
        vi_ov, ti_ov = res.eval_rep_item(22)
        self.assertEqual((vi_ov, ti_ov), ([], []))
        vd_ov, td_ov = res.eval_rep_item(23)
        self.assertEqual((vd_ov, td_ov), ([], []))
        reasons = [w["reason"] for w in res.unsupported_booleans]
        self.assertIn("unsupported_solid_intersection", reasons)
        self.assertIn("unsupported_solid_difference", reasons)

    # ---- 7. R2-P1-07: sculpt_proc_ops.py Laplacian SMOOTH brush ----
    def test_07_sculpt_smooth_brush_uses_real_laplacian_neighbors_not_global_centroid(self):
        with StandIn(["sculpt_proc_ops", "action_budget", "action_context", "pbr_bake_maps",
                      "proc_texture_graph_engine", "refusal_codes", "v27_world_spec", "mesh_buffers"]) as mods:
            spo = mods["sculpt_proc_ops"]
            spo._mesh = lambda _c, _o: None
            spo._update_stage = lambda _c: None
            spo._readback = lambda o, op, **kw: {"object": o.name, **kw}

            # 3x3 grid centered at x=+100 with a central Z spike at vertex 4 (100, 0, 4.0)
            # PLUS a faraway second island at x=-100 so global centroid is near x=0!
            coords = []
            for iy in (-1.0, 0.0, 1.0):
                for ix in (-1.0, 0.0, 1.0):
                    z = 4.0 if (ix == 0.0 and iy == 0.0) else 0.0
                    coords.append([100.0 + ix, iy, z])
            edges = [
                (0, 1), (1, 2), (3, 4), (4, 5), (6, 7), (7, 8),
                (0, 3), (3, 6), (1, 4), (4, 7), (2, 5), (5, 8),
            ]
            # Faraway counterweight island at x=-100
            for iy in (-1.0, 1.0):
                for ix in (-1.0, 1.0):
                    coords.append([-100.0 + ix, iy, 0.0])
            edges.extend([(9, 10), (10, 12), (12, 11), (11, 9)])

            mesh = _FastMesh("SculptM", coords, edges=edges)
            obj = _FakeObj("SculptObj", "MESH", mesh)
            spo.apply_sculpt_layer_ops(types.SimpleNamespace(), obj, {
                "kind": "sculpt_layer_ops", "target": "SculptObj",
                "parameters": {
                    "operation": "STAMP_BRUSH", "layer_name": "SmoothPass",
                    "strength": 1.0, "muted": False, "solo": False, "invert": False,
                    "brush_type": "SMOOTH", "center": [100.0, 0.0, 4.0],
                    "radius": 6.0, "brush_strength": 0.5,
                },
            })
            after = mesh.pos_data._co
            # Center spike vertex 4 must move downward in Z toward neighbor average (0.0) with ZERO X drift toward 0!
            self.assertLess(float(after[4, 2]), 3.0)
            self.assertAlmostEqual(float(after[4, 0]), 100.0, places=4)
            self.assertAlmostEqual(float(after[4, 1]), 0.0, places=4)

            # Safe fallback when 0 edges
            no_edge_mesh = _FastMesh("PtsOnly", [[0.0, 0.0, 0.0], [2.0, 0.0, 0.0]], edges=[])
            nbr = spo._laplacian_neighbor_mean(no_edge_mesh, np.array([[0.0, 0.0, 0.0], [2.0, 0.0, 0.0]], dtype=np.float32))
            np.testing.assert_allclose(nbr, [[1.0, 0.0, 0.0], [1.0, 0.0, 0.0]])

    # ---- 8. R2-P1-08: batch_pipeline_ops.py duplicate basenames + export status checks ----
    def test_08_batch_pipeline_duplicate_basenames_cache_hit_and_cancelled_export(self):
        with StandIn(["batch_pipeline_ops", "action_budget", "build_dependency_graph",
                      "cad_import_ops", "pbr_bake_maps", "refusal_codes", "v300_path_guard", "owned_paths"]) as mods:
            bpo = mods["batch_pipeline_ops"]
            bpy = sys.modules["bpy"]
            bpo.require_read_path = lambda p: Path(p)
            bpo.require_write_path = lambda p: Path(p)

            with tempfile.TemporaryDirectory() as td:
                root = Path(td).resolve()
                dir_a, dir_b, out_dir = root / "a", root / "b", root / "out"
                dir_a.mkdir()
                dir_b.mkdir()
                in_a = dir_a / "chair.obj"
                in_b = dir_b / "chair.obj"
                in_a.write_text("v 0 0 0\n# A\n", encoding="utf-8")
                in_b.write_text("v 1 0 0\n# B_v1\n", encoding="utf-8")

                # Minimal Blender scene/data mocks for batch loop
                class _BatchScene:
                    def __init__(self, name):
                        self.name = name
                        self.objects = _FakeNamedCollection()
                        self.collection = types.SimpleNamespace(objects=self.objects)
                        self.view_layers = [types.SimpleNamespace(name="VL")]

                class _Col(list):
                    def new(self, name):
                        s = _BatchScene(name)
                        self.append(s)
                        return s

                    def remove(self, item, **_kw):
                        if item in self:
                            super().remove(item)

                bpy.data.scenes = _Col()
                for attr in ("meshes", "materials", "images", "armatures", "actions",
                             "node_groups", "curves", "lights", "cameras", "collections", "objects"):
                    setattr(bpy.data, attr, _Col())

                class _TempOv:
                    def __enter__(self):
                        return self

                    def __exit__(self, *a):
                        return False

                bpy.context.temp_override = lambda **_kw: _TempOv()
                bpo._import_asset_into_scene = lambda _sc, fp: [_FakeObj(fp.stem, "MESH", _FakeMesh("M", [[0, 0, 0]]))]

                export_mode = {"status": {"FINISHED"}, "write_bytes": True}

                def _fake_gltf(filepath="", **_kw):
                    if export_mode["write_bytes"]:
                        Path(filepath).write_bytes(f"GLB:{Path(filepath).name}".encode("utf-8"))
                    return export_mode["status"]

                bpy.ops.export_scene = types.SimpleNamespace(gltf=_fake_gltf)

                # Run 1: both chair.obj inputs get distinct stems chair & 001_chair
                r1 = bpo.run_batch_pipeline_live({
                    "input_files": [str(in_a), str(in_b)], "output_dir": str(out_dir),
                    "steps": ["EXPORT_GLB"], "max_triangles": 10000, "decimate_ratio": 0.5, "skip_cached": True,
                })
                self.assertEqual(r1["passed_assets"], 2)
                glb_a = out_dir / "chair_processed.glb"
                glb_b = out_dir / "001_chair_processed.glb"
                self.assertTrue(glb_a.is_file())
                self.assertTrue(glb_b.is_file())
                glb_a_bytes = glb_a.read_bytes()

                # Run 2: dir_a is a cache hit, dir_b changed -> dir_b MUST still write 001_chair_processed.glb!
                in_b.write_text("v 2 0 0\n# B_v2_modified\n", encoding="utf-8")
                r2 = bpo.run_batch_pipeline_live({
                    "input_files": [str(in_a), str(in_b)], "output_dir": str(out_dir),
                    "steps": ["EXPORT_GLB"], "max_triangles": 10000, "decimate_ratio": 0.5, "skip_cached": True,
                })
                self.assertTrue(r2["assets"][0].get("cache_hit"))
                self.assertFalse(r2["assets"][1].get("cache_hit"))
                self.assertEqual(r2["assets"][1]["exports"], [str(glb_b)])
                self.assertEqual(glb_a.read_bytes(), glb_a_bytes)

                # Run 3: cancelled export operator -> ok=False, error set, NOT cached!
                in_c = dir_b / "broken.obj"
                in_c.write_text("v 3 0 0\n", encoding="utf-8")
                export_mode["status"] = {"CANCELLED"}
                export_mode["write_bytes"] = False
                r3 = bpo.run_batch_pipeline_live({
                    "input_files": [str(in_c)], "output_dir": str(out_dir),
                    "steps": ["EXPORT_GLB"], "max_triangles": 10000, "decimate_ratio": 0.5, "skip_cached": True,
                })
                self.assertEqual(r3["passed_assets"], 0)
                self.assertFalse(r3["assets"][0]["ok"])
                self.assertIn("CANCELLED", r3["assets"][0]["error"])
                cache_data = json.loads((out_dir / ".angelo_batch_cache.json").read_text(encoding="utf-8"))
                self.assertFalse(any("broken.obj" in k for k in cache_data))

                # Run 4: operator returns FINISHED but writes 0 bytes -> ok=False!
                export_mode["status"] = {"FINISHED"}
                export_mode["write_bytes"] = False
                (out_dir / "broken_processed.glb").write_bytes(b"")
                r4 = bpo.run_batch_pipeline_live({
                    "input_files": [str(in_c)], "output_dir": str(out_dir),
                    "steps": ["EXPORT_GLB"], "max_triangles": 10000, "decimate_ratio": 0.5, "skip_cached": True,
                })
                self.assertFalse(r4["assets"][0]["ok"])
                self.assertIn("missing or empty", r4["assets"][0]["error"])

    # ---- 9. R2-P1-10: terrain_crowd_ops.py & garment_pattern_editor_modal.py ----
    def test_09_terrain_validation_undo_order_and_garment_shared_mesh_isolation(self):
        # 9a. terrain_crowd_ops.py validation before mutation + undo registered before mutation
        with StandIn(["terrain_crowd_ops", "action_budget", "action_context", "gpu_sim_native_bridge",
                      "gpu_sim_ext_bridge", "pbr_bake_maps", "refusal_codes", "mesh_buffers"]) as mods:
            tco = mods["terrain_crowd_ops"]
            rc = mods["refusal_codes"]
            bpy = sys.modules["bpy"]
            tco._mesh = lambda _c, _o: None
            tco._update_stage = lambda _c: None
            tco._readback = lambda o, op, **kw: {"object": o.name, **kw}
            tco.run_erosion_native = lambda *a, **k: None

            # Explicit create_new=False on <4 verts -> RefusalError(VALIDATION)
            tiny_m = _FastMesh("Tiny", [[0, 0, 0], [1, 0, 0]])
            tiny_o = _FakeObj("TinyObj", "MESH", tiny_m)
            with self.assertRaises(rc.RefusalError) as cm_tiny:
                tco.apply_terrain_erosion_sim(types.SimpleNamespace(scene=_FakeScene()), tiny_o, {
                    "kind": "terrain_erosion_sim", "target": "TinyObj",
                    "parameters": {
                        "grid_size": 8, "terrain_size_m": 10.0, "height_scale": 5.0,
                        "hydraulic_steps": 2, "thermal_steps": 1, "rain_rate": 0.05,
                        "evaporation": 0.1, "talus_angle_deg": 30.0, "seed": 1,
                        "bake_masks": False, "create_new": False,
                    },
                })
            self.assertEqual(cm_tiny.exception.code, "VALIDATION")

            # Existing mask attribute with wrong domain ("FACE") -> refused BEFORE mutating any vertex!
            xs = np.linspace(-2.0, 2.0, 4, dtype=np.float32)
            yy, xx = np.meshgrid(xs, xs, indexing="ij")
            verts = np.stack([xx.ravel(), yy.ravel(), np.zeros(16, dtype=np.float32)], axis=1)
            bad_m = _FastMesh("BadAttrM", verts)
            bad_m.attributes["angelo_flow_mask"] = _FakeAttrWithLen("angelo_flow_mask", np.zeros(4), domain="FACE", data_type="FLOAT")
            bad_o = _FakeObj("BadAttrO", "MESH", bad_m)
            with self.assertRaises(rc.RefusalError) as cm_attr:
                tco.apply_terrain_erosion_sim(types.SimpleNamespace(scene=_FakeScene()), bad_o, {
                    "kind": "terrain_erosion_sim", "target": "BadAttrO",
                    "parameters": {
                        "grid_size": 8, "terrain_size_m": 10.0, "height_scale": 5.0,
                        "hydraulic_steps": 2, "thermal_steps": 1, "rain_rate": 0.05,
                        "evaporation": 0.1, "talus_angle_deg": 30.0, "seed": 1,
                        "bake_masks": False, "create_new": False,
                    },
                })
            self.assertEqual(cm_attr.exception.code, "VALIDATION")
            np.testing.assert_allclose(bad_m.pos_data._co, verts)

            # Undo rollback closure MUST be registered BEFORE vertex mutation (survives mid-write error!)
            ok_m = _FastMesh("GoodM", verts.copy())
            ok_m.pos_data._co[5, 2] = 3.0  # Make peak so erosion actually changes Z
            orig_snap = ok_m.pos_data._co.copy()
            ok_o = _FakeObj("GoodO", "MESH", ok_m)
            bpy.data.objects = _FakeNamedCollection({"GoodO": ok_o})
            orig_new = ok_m.attributes.new
            ok_m.attributes.new = lambda **_kw: (_ for _ in ()).throw(RuntimeError("simulated attr write crash"))
            undo = []
            with self.assertRaisesRegex(RuntimeError, "simulated attr write crash"):
                tco.apply_terrain_erosion_sim(types.SimpleNamespace(scene=_FakeScene()), ok_o, {
                    "kind": "terrain_erosion_sim", "target": "GoodO",
                    "parameters": {
                        "grid_size": 8, "terrain_size_m": 10.0, "height_scale": 5.0,
                        "hydraulic_steps": 4, "thermal_steps": 2, "rain_rate": 0.05,
                        "evaporation": 0.1, "talus_angle_deg": 30.0, "seed": 1,
                        "bake_masks": False, "create_new": False,
                    },
                }, undo_journal=undo)
            ok_m.attributes.new = orig_new
            self.assertEqual(len(undo), 1)
            undo[0]()
            np.testing.assert_allclose(ok_m.pos_data._co, orig_snap)

        # 9b. garment_pattern_editor_modal.py clones single-user preview mesh when garment.data.users > 1
        with StandIn(["garment_pattern_editor_modal", "garment_pattern_editor", "garment_pattern_editor_draw",
                      "garment_pattern_editor_input", "garment_pattern_editor_sim", "garment_pattern_graph_mesh",
                      "garment_pattern_graph_ops", "garment_pattern_sim", "garment_pattern_templates",
                      "cloth_fabric_kes", "input_policy", "live_windows", "ui_text"]) as mods:
            gmod = mods["garment_pattern_editor_modal"]
            bpy = sys.modules["bpy"]
            bpy.app.background = False

            orig_co = np.array([[0.0, 0.0, 1.0], [0.5, 0.0, 1.0], [0.0, 0.5, 1.0]], dtype=np.float32)
            shared_m = _FastMesh("SharedDress", orig_co, users=2)
            shared_m[gmod.PATTERN_GRAPH_PROP] = json.dumps({"name": "Dress", "panels": [{"id": "front", "outline_mm": [[0, 0], [100, 0], [100, 100]]}], "seams": []})
            garment_a = _FakeObj("DressA", "MESH", shared_m)
            garment_b = _FakeObj("DressB", "MESH", shared_m)
            sc = _FakeScene("Studio")
            sc.objects.add(garment_a)
            sc.objects.add(garment_b)

            removed_meshes = []
            bpy.data.meshes = types.SimpleNamespace(remove=lambda m: removed_meshes.append(m))
            bpy.types.SpaceView3D = types.SimpleNamespace(
                draw_handler_add=lambda *a: "h1", draw_handler_remove=lambda *a: None,
            )
            gmod.detect_body_and_garment = lambda _ctx, _bn, _gn: (None, garment_a)
            gmod.read_garment_graph = lambda _g, allow_fallback=False: {"name": "Dress", "panels": [{"id": "front", "outline_mm": [[0, 0], [100, 0], [100, 100]]}], "seams": []}
            gmod.read_panel_fabrics = lambda _m: {}
            gmod.manage_pattern_snapshots = lambda _g, mode="LIST": {"snapshots": ()}
            gmod.body_silhouette_mm = lambda _b: None
            gmod.editor_layout = lambda *a, **k: {}
            gmod.PatternEditorState = lambda **kw: types.SimpleNamespace(
                sim_stats={}, dirty_mesh=False, dirty_fabric=False, dirty_layout=False,
                graph=kw.get("graph"), panels=lambda: [], seams=lambda: [],
            )

            ctx = types.SimpleNamespace(
                scene=sc, area=types.SimpleNamespace(type="VIEW_3D", tag_redraw=lambda: None),
                region=types.SimpleNamespace(width=1000, height=700, session_uid=77),
                window=object(),
                window_manager=types.SimpleNamespace(
                    event_timer_add=lambda *a, **k: "t1", event_timer_remove=lambda _t: None,
                    modal_handler_add=lambda _o: None,
                ),
            )
            op = gmod.ANGELO_OT_garment_pattern_editor()
            op.body_name = ""
            op.garment_name = "DressA"
            op.template = "PULLOVER_HOODIE"
            self.assertEqual(op.invoke(ctx, types.SimpleNamespace()), {"RUNNING_MODAL"})

            # DressA now uses an isolated single-user preview copy while DressB keeps shared_m!
            temp_mesh = garment_a.data
            self.assertIsNot(temp_mesh, shared_m)
            self.assertIs(garment_b.data, shared_m)
            # Mutate temp_mesh during live simulation -> shared_m / DressB untouched!
            temp_mesh.pos_data._co[:] = 99.0
            np.testing.assert_allclose(shared_m.pos_data._co, orig_co)

            # Cancel restores exact original shared_m datablock onto DressA & cleans up temp_mesh!
            temp_mesh.users = 0
            op.cancel(ctx)
            self.assertIs(garment_a.data, shared_m)
            self.assertIs(garment_b.data, shared_m)
            np.testing.assert_allclose(shared_m.pos_data._co, orig_co)
            self.assertIn(temp_mesh, removed_meshes)

    # ---- 10. R2-P1-11: openpbr POM link restore, game_uv overlap count, scene_checkpoint rotation/uid/topo ----
    def test_10_pom_mapping_restore_uv_overlaps_and_checkpoint_rotations_uid_topology(self):
        # 10a. POM Mapping/UV link preservation & restoration
        with StandIn(["openpbr_ops", "openpbr_pom", "materialx_io", "openpbr_spec",
                      "color_spaces", "action_budget", "action_context", "refusal_codes", "v300_path_guard"]) as mods:
            opo = mods["openpbr_ops"]
            bpy = sys.modules["bpy"]

            class _Sock:
                def __init__(self, node, name):
                    self.node, self.name, self.links, self.default_value = node, name, [], 0.0

                @property
                def is_linked(self):
                    return bool(self.links)

            class _SockCol(list):
                def __getitem__(self, key):
                    if isinstance(key, str):
                        for s in self:
                            if s.name == key:
                                return s
                        raise KeyError(key)
                    return super().__getitem__(key)

                def __contains__(self, key):
                    return any(s.name == key for s in self) if isinstance(key, str) else super().__contains__(key)

            class _Node(dict):
                def __init__(self, name, ntype, ins, outs):
                    super().__init__()
                    self.name, self.type, self.label = name, ntype, name
                    self.inputs = _SockCol(_Sock(self, n) for n in ins)
                    self.outputs = _SockCol(_Sock(self, n) for n in outs)
                    self.node_tree = None
                    self.image = None
                    self.uv_map = ""

                def __bool__(self):
                    return True

                __eq__ = object.__eq__
                __hash__ = object.__hash__

            class _Links(list):
                def new(self, fs, ts):
                    lk = types.SimpleNamespace(from_socket=fs, to_socket=ts, from_node=fs.node, to_node=ts.node)
                    self.append(lk)
                    ts.links.append(lk)
                    return lk

                def remove(self, lk):
                    if lk in self:
                        super().remove(lk)
                    if lk in lk.to_socket.links:
                        lk.to_socket.links.remove(lk)

            class _Nodes(list):
                def get(self, name, default=None):
                    return next((n for n in self if n.name == name), default)

                def new(self, idname):
                    spec_map = {
                        "ShaderNodeGroup": ("GROUP", ["UV", "Depth Scale", "Shadow Softness"], ["Displaced UV", "Height", "Self Shadow"]),
                        "ShaderNodeUVMap": ("UVMAP", [], ["UV"]),
                        "ShaderNodeBump": ("BUMP", ["Distance", "Strength", "Height", "Normal"], ["Normal"]),
                        "ShaderNodeMix": ("MIX", ["0", "1", "2", "3", "4", "5", "6", "7"], ["0", "1", "2"]),
                    }
                    tp, ins, outs = spec_map[idname]
                    n = _Node(idname, tp, ins, outs)
                    self.append(n)
                    return n

                def remove(self, node):
                    for lk in list(nt.links):
                        if lk.from_node == node or lk.to_node == node:
                            nt.links.remove(lk)
                    super().remove(node)

            nt = types.SimpleNamespace(nodes=_Nodes(), links=_Links())
            bsdf = _Node("Principled BSDF", "BSDF_PRINCIPLED", ["Base Color", "Normal"], ["BSDF"])
            mapping = _Node("UserMapping", "MAPPING", ["Vector"], ["Vector"])
            uv2_node = _Node("UserUV2", "UVMAP", [], ["UV"])
            albedo = _Node("AlbedoTex", "TEX_IMAGE", ["Vector"], ["Color"])
            normal_t = _Node("NormalTex", "TEX_IMAGE", ["Vector"], ["Color"])
            for nd in (bsdf, mapping, uv2_node, albedo, normal_t):
                nt.nodes.append(nd)
            nt.links.new(mapping.outputs["Vector"], albedo.inputs["Vector"])
            nt.links.new(uv2_node.outputs["UV"], normal_t.inputs["Vector"])
            nt.links.new(albedo.outputs["Color"], bsdf.inputs["Base Color"])

            mat = types.SimpleNamespace(name="TileMat", use_nodes=True, node_tree=nt)
            obj = _FakeObj("Floor", "MESH", _FastMesh("FM", [[0, 0, 0]]))
            obj.active_material = mat
            bpy.data.materials = _FakeNamedCollection({"TileMat": mat})
            bpy.data.images = _FakeNamedCollection()
            opo._mesh = lambda _c, _o: None
            opo._update_stage = lambda _c: None
            opo._readback = lambda o, op, **kw: {"object": o.name, **kw}
            opo._ensure_pom_height_image = lambda context=None: types.SimpleNamespace(name="HImg")
            opo._build_pom_node_group = lambda *a, **k: types.SimpleNamespace(name="POM_Grp")

            # INSTALL_POM, then re-run INSTALL_POM (idempotent), then REMOVE_POM -> original Mapping & UV2 restored!
            for _ in range(2):
                opo.apply_parallax_occlusion_map(types.SimpleNamespace(), obj, {
                    "kind": "parallax_occlusion_map",
                    "parameters": {"operation": "INSTALL_POM", "material_name": "TileMat", "steps": 8},
                })
            self.assertEqual(albedo.inputs["Vector"].links[0].from_node.name, "Angelo_POM")
            self.assertEqual(normal_t.inputs["Vector"].links[0].from_node.name, "Angelo_POM")

            opo.apply_parallax_occlusion_map(types.SimpleNamespace(), obj, {
                "kind": "parallax_occlusion_map",
                "parameters": {"operation": "REMOVE_POM", "material_name": "TileMat"},
            })
            self.assertTrue(albedo.inputs["Vector"].is_linked)
            self.assertIs(albedo.inputs["Vector"].links[0].from_node, mapping)
            self.assertTrue(normal_t.inputs["Vector"].is_linked)
            self.assertIs(normal_t.inputs["Vector"].links[0].from_node, uv2_node)

        # 10b. game_uv_engine_ops real AABB UV-chart overlap count
        with StandIn(["game_uv_engine_ops", "action_budget", "action_context", "pbr_bake_maps",
                      "refusal_codes", "v300_path_guard", "owned_paths"]) as mods:
            guv = mods["game_uv_engine_ops"]
            self.assertEqual(guv._count_uv_chart_overlaps([(0.0, 0.0, 0.4, 0.4), (0.5, 0.0, 0.9, 0.4)]), 0)
            self.assertEqual(guv._count_uv_chart_overlaps([(0.0, 0.0, 0.6, 0.6), (0.4, 0.4, 0.9, 0.9)]), 1)
            self.assertEqual(guv._count_uv_chart_overlaps([(0.0, 0.0, 0.8, 0.8), (0.2, 0.2, 0.9, 0.9), (0.3, 0.3, 0.7, 0.7)]), 3)

        # 10c. scene_checkpoint_ops: session_uid, rotation_mode + quat/axis_angle, and (vert_count, poly_count)
        with StandIn(["scene_checkpoint_ops", "action_budget", "refusal_codes", "mesh_buffers"]) as mods:
            sco = mods["scene_checkpoint_ops"]
            bpy = sys.modules["bpy"]
            bpy.app.handlers.load_post = []
            sco.clear_all_checkpoints()

            sc = _FakeScene("RotScene", session_uid=888)
            q_mesh = _FastMesh("QM", [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]], polys=[(0, 1, 2, 3)])
            q_obj = _FakeObj("QuatRig", "MESH", q_mesh)
            q_obj.session_uid = 404
            q_obj.rotation_mode = "QUATERNION"
            q_obj.rotation_quaternion = (0.7071, 0.7071, 0.0, 0.0)
            q_obj.rotation_axis_angle = (0.0, 0.0, 0.0, 1.0)

            aa_obj = _FakeObj("AxisRig", "MESH", _FastMesh("AAM", [[0, 0, 0], [1, 0, 0], [0, 1, 0]], polys=[(0, 1, 2)]))
            aa_obj.session_uid = 405
            aa_obj.rotation_mode = "AXIS_ANGLE"
            aa_obj.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
            aa_obj.rotation_axis_angle = (1.5708, 0.0, 1.0, 0.0)

            sc.objects.add(q_obj)
            sc.objects.add(aa_obj)
            bpy.data.scenes = _FakeNamedCollection({"RotScene": sc})

            sco.execute_scene_checkpoint(sc, {"operation": "SAVE", "checkpoint_name": "cp_rot"})

            # Mutate rotation mode, quaternion, axis_angle, rename QuatRig, and change poly_count with SAME vert_count!
            q_obj.rotation_mode = "XYZ"
            q_obj.rotation_euler = (1.0, 2.0, 3.0)
            q_obj.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
            q_obj.data.pos_data._co[:] = 42.0
            # Keep 4 verts, split quad into 2 tris -> poly_count 1 -> 2 (must flag topology_mismatch!)
            q_obj.data.polygons = [types.SimpleNamespace(vertices=(0, 1, 2)), types.SimpleNamespace(vertices=(0, 2, 3))]
            sc.objects.pop("QuatRig")
            q_obj.name = "QuatRig_Renamed"
            sc.objects.add(q_obj)

            # Replacement object with old name "QuatRig" & different session_uid must NOT be clobbered!
            impostor = _FakeObj("QuatRig", "MESH", _FastMesh("ImpM", [[7, 7, 7]]))
            impostor.session_uid = 999
            impostor.rotation_mode = "ZYX"
            sc.objects.add(impostor)

            aa_obj.rotation_mode = "XYZ"
            aa_obj.rotation_axis_angle = (0.0, 1.0, 0.0, 0.0)

            res = sco.execute_scene_checkpoint(sc, {"operation": "RESTORE", "checkpoint_name": "cp_rot"})
            # QuatRig_Renamed resolved via session_uid=404; rotation_mode & quat restored; topology mismatch detected!
            self.assertEqual(q_obj.rotation_mode, "QUATERNION")
            np.testing.assert_allclose(q_obj.rotation_quaternion, (0.7071, 0.7071, 0.0, 0.0), atol=1e-4)
            self.assertIn("QuatRig", res["topology_mismatch_objects"])
            # Verts NOT overwritten on mismatched polygon count!
            np.testing.assert_allclose(q_obj.data.pos_data._co[0], [42.0, 42.0, 42.0])
            # Impostor untouched!
            self.assertEqual(impostor.rotation_mode, "ZYX")
            # AxisRig rotation mode & axis_angle restored!
            self.assertEqual(aa_obj.rotation_mode, "AXIS_ANGLE")
            np.testing.assert_allclose(aa_obj.rotation_axis_angle, (1.5708, 0.0, 1.0, 0.0), atol=1e-4)

    # ---- 11. Latency: mesh_buffers migration across all 7 modules ----
    def test_11_mesh_buffers_migration_source_audit_and_runtime_fast_path(self):
        migrated = (
            "playback_cache_rest.py",
            "garment_pattern_editor_sim.py",
            "garment_pattern_sim.py",
            "garment_pattern_graph_mesh.py",
            "foliage_points.py",
            "engine_winding.py",
            "hair_texture_ops.py",
        )
        legacy_pat = re.compile(r"\b(?:vertices|verts)\.foreach_(?:get|set)\s*\(\s*[\"']co[\"']")
        for fname in migrated:
            src = (ADDON / fname).read_text(encoding="utf-8")
            self.assertIn("mesh_buffers", src, f"{fname} must import mesh_buffers")
            self.assertIsNone(legacy_pat.search(src), f"{fname} still contains legacy vertices.foreach_get/set('co')!")

        # Runtime check: engine_winding._read_mesh_triangles & foliage_points.read_point_cloud hit fast position path
        from angelo_agent import engine_winding, mesh_buffers

        m = _FastMesh("FastCube", [[0, 0, 0], [1, 0, 0], [0, 1, 0]], polys=[(0, 1, 2)])
        buf = np.empty(9, dtype=np.float32)
        mesh_buffers.read_positions(m, buf)
        self.assertEqual(m.pos_data.gets, 1)
        mesh_buffers.write_positions(m, buf + 1.0)
        self.assertEqual(m.pos_data.sets, 1)
        np.testing.assert_allclose(m.pos_data._co.ravel(), buf + 1.0)

        class _FakeLoopTris(list):
            def foreach_get(self, attr, dst):
                dst[:] = [0, 1, 2] if attr == "vertices" else [0]

        m.loop_triangles = _FakeLoopTris([types.SimpleNamespace(vertices=(0, 1, 2), polygon_index=0)])
        pos, tris, poly_idx, raw_cnt = engine_winding._read_mesh_triangles(m)
        self.assertEqual(raw_cnt, 1)
        self.assertEqual(m.pos_data.gets, 2)
        self.assertEqual(pos.shape, (3, 3))
        self.assertEqual(tris.shape, (1, 3))
        self.assertEqual(poly_idx.tolist(), [0])


if __name__ == "__main__":
    unittest.main()
