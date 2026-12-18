# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Comprehensive host unit tests covering all 11 P0/P1 safety, physics & sim fixes for Angelo v3.0.0."""

import suite_isolation  # noqa: F401  First: never sees real provider accounts.

import json
import math
from pathlib import Path
import queue
import re
import sys
import tempfile
import types
import unittest
from unittest.mock import MagicMock, patch
import wave

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(ROOT / "scripts/angelo"))

from blender_stand_in import StandIn  # noqa: E402
import shipped_sources  # noqa: E402
from i18n import cli as i18n_cli  # noqa: E402


# ---------- Minimal realistic Blender geometry/math/scene stand-in helpers ----------

class _Vec3:
    __slots__ = ("x", "y", "z")

    def __init__(self, coords=(0.0, 0.0, 0.0)):
        if isinstance(coords, _Vec3):
            self.x, self.y, self.z = coords.x, coords.y, coords.z
        else:
            c = tuple(coords)
            self.x = float(c[0])
            self.y = float(c[1])
            self.z = float(c[2]) if len(c) > 2 else 0.0

    def copy(self):
        return _Vec3((self.x, self.y, self.z))

    @property
    def length(self):
        return math.sqrt(self.x * self.x + self.y * self.y + self.z * self.z)

    def normalized(self):
        ln = self.length
        return _Vec3((self.x / ln, self.y / ln, self.z / ln)) if ln > 1e-12 else _Vec3((0.0, 0.0, 0.0))

    def dot(self, other):
        return self.x * other.x + self.y * other.y + self.z * other.z

    def lerp(self, other, t):
        return _Vec3((
            self.x + (other.x - self.x) * t,
            self.y + (other.y - self.y) * t,
            self.z + (other.z - self.z) * t,
        ))

    def __add__(self, o):
        return _Vec3((self.x + o.x, self.y + o.y, self.z + o.z))

    def __sub__(self, o):
        return _Vec3((self.x - o.x, self.y - o.y, self.z - o.z))

    def __neg__(self):
        return _Vec3((-self.x, -self.y, -self.z))

    def __mul__(self, s):
        return _Vec3((self.x * s, self.y * s, self.z * s))

    __rmul__ = __mul__

    def __iter__(self):
        yield self.x
        yield self.y
        yield self.z

    def __getitem__(self, idx):
        return (self.x, self.y, self.z)[idx]

    def __len__(self):
        return 3


class _Mat4:
    def __init__(self, mat=None):
        self._m = np.eye(4, dtype=np.float64) if mat is None else np.array(mat, dtype=np.float64)

    @property
    def translation(self):
        return _Vec3(self._m[:3, 3])

    def copy(self):
        return _Mat4(self._m.copy())

    def determinant(self):
        return float(np.linalg.det(self._m))

    def inverted(self):
        return _Mat4(np.linalg.inv(self._m))

    def to_3x3(self):
        m3 = np.eye(4, dtype=np.float64)
        m3[:3, :3] = self._m[:3, :3]
        return _Mat4(m3)

    def to_euler(self, _order="XYZ"):
        return _Vec3((0.0, 0.0, 0.0))

    def __matmul__(self, v):
        if isinstance(v, _Vec3):
            arr = self._m[:3, :3] @ np.array([v.x, v.y, v.z], dtype=np.float64) + self._m[:3, 3]
            return _Vec3(arr)
        return _Mat4(self._m @ v._m)

    def __array__(self, dtype=None):
        return np.array(self._m, dtype=dtype)

    def __iter__(self):
        for r in range(4):
            yield tuple(float(x) for x in self._m[r])


class _FakeVerts:
    def __init__(self, coords_n3):
        self._co = np.array(coords_n3, dtype=np.float32).reshape((-1, 3))

    def __len__(self):
        return len(self._co)

    def __iter__(self):
        for i in range(len(self._co)):
            yield types.SimpleNamespace(co=_Vec3(self._co[i]), index=i, groups=[])

    def foreach_get(self, attr, dst):
        assert attr == "co"
        dst[:] = self._co.ravel()

    def foreach_set(self, attr, src):
        assert attr == "co"
        self._co = np.array(src, dtype=np.float32).reshape((-1, 3))


class _FakeAttrData:
    def __init__(self, n):
        self._vals = np.zeros(n, dtype=np.float32)

    def foreach_get(self, attr, dst):
        assert attr == "value"
        dst[:] = self._vals

    def foreach_set(self, attr, src):
        assert attr == "value"
        self._vals = np.array(src, dtype=np.float32).ravel()


class _FakeAttrCol(dict):
    def __init__(self, mesh):
        super().__init__()
        self._mesh = mesh

    def new(self, name, type="FLOAT", domain="POINT"):
        a = types.SimpleNamespace(name=name, type=type, domain=domain, data=_FakeAttrData(len(self._mesh.vertices)))
        self[name] = a
        return a

    def remove(self, attr):
        self.pop(attr.name, None)


class _FakeMatSlots(list):
    def clear(self):
        super().clear()


class _FakeMesh(dict):
    def __init__(self, name, verts_n3, polys=(), edges=()):
        super().__init__()
        self.name = name
        self.vertices = _FakeVerts(verts_n3)
        self.polygons = [types.SimpleNamespace(vertices=tuple(p)) for p in polys]
        self.edges = [types.SimpleNamespace(vertices=tuple(e)) for e in edges]
        self.attributes = _FakeAttrCol(self)
        self.materials = _FakeMatSlots()
        self.uv_layers = [types.SimpleNamespace(name="UVMap")]
        self.updated = 0

    def update(self):
        self.updated += 1

    def __bool__(self):
        return True

    def clear_geometry(self):
        self.vertices = _FakeVerts(np.zeros((0, 3), dtype=np.float32))
        self.polygons = []
        self.edges = []

    def from_pydata(self, verts, edges, faces):
        self.vertices = _FakeVerts(verts)
        self.edges = [types.SimpleNamespace(vertices=tuple(e)) for e in edges]
        self.polygons = [types.SimpleNamespace(vertices=tuple(f)) for f in faces]


class _FakeModifier:
    def __init__(self, name, mtype, show_viewport=True):
        self.name = name
        self.type = mtype
        self.show_viewport = show_viewport


class _FakeModifiers(list):
    def get(self, name, default=None):
        for m in self:
            if m.name == name:
                return m
        return default

    def new(self, name, mtype):
        m = _FakeModifier(name, mtype)
        self.append(m)
        return m

    def remove(self, mod):
        super().remove(mod)

    def __contains__(self, item):
        if isinstance(item, str):
            return self.get(item) is not None
        return super().__contains__(item)

    def __getitem__(self, key):
        if isinstance(key, str):
            m = self.get(key)
            if m is None:
                raise KeyError(key)
            return m
        return super().__getitem__(key)


class _FakeObj(dict):
    def __init__(self, name, otype="MESH", data=None, location=(0.0, 0.0, 0.0)):
        super().__init__()
        self.name = name
        self.type = otype
        self.data = data
        self.location = _Vec3(location)
        self.rotation_euler = _Vec3((0.0, 0.0, 0.0))
        self.scale = _Vec3((1.0, 1.0, 1.0))
        self.matrix_world = _Mat4()
        self.matrix_parent_inverse = _Mat4()
        self.parent = None
        self.hide_viewport = False
        self.hide_render = False
        self.display_type = "TEXTURED"
        self.modifiers = _FakeModifiers()
        self.vertex_groups = _FakeVertexGroups()
        self.bound_box = ()
        self.active_material = None

    def __bool__(self):
        return True


class _FakeVertexGroup:
    def __init__(self, name):
        self.name = name
        self.weights = {}

    def add(self, indices, weight, _mode="REPLACE"):
        for idx in indices:
            self.weights[int(idx)] = float(weight)


class _FakeVertexGroups(list):
    def get(self, name, default=None):
        for g in self:
            if g.name == name:
                return g
        return default

    def new(self, name):
        g = _FakeVertexGroup(name)
        self.append(g)
        return g


class _FakeNamedCollection(dict):
    def __iter__(self):
        return iter(self.values())

    def add(self, obj):
        self[obj.name] = obj

    def remove(self, obj, **_kw):
        self.pop(obj.name, None)


class _FakeScene(dict):
    def __init__(self, name="Scene", session_uid=1001, frame_start=1, frame_end=24, fps=24):
        super().__init__()
        self.name = name
        self.session_uid = session_uid
        self.frame_current = frame_start
        self.frame_start = frame_start
        self.frame_end = frame_end
        self.objects = _FakeNamedCollection()
        self.collection = types.SimpleNamespace(objects=types.SimpleNamespace(link=lambda o: self.objects.add(o)))
        self.camera = None
        self.sequence_editor = None
        self.render = types.SimpleNamespace(
            fps=fps, fps_base=1.0, filepath="", resolution_x=16, resolution_y=16,
            engine="CYCLES",
            image_settings=types.SimpleNamespace(media_type="IMAGE", file_format="PNG"),
        )
        self.cycles = types.SimpleNamespace(samples=8, device="CPU")

    def frame_set(self, frame):
        self.frame_current = int(frame)

    def __bool__(self):
        return True


class _FakeImage:
    def __init__(self, name, w, h, data=None):
        self.name = name
        self.size = (w, h)
        self._buf = np.zeros(w * h * 4, dtype=np.float32) if data is None else np.array(data, dtype=np.float32).ravel()
        self.colorspace_settings = types.SimpleNamespace(name="sRGB")
        self.update_count = 0
        self.pack_count = 0
        self.pixels = types.SimpleNamespace(
            foreach_get=lambda dst: dst.__setitem__(slice(None), self._buf),
            foreach_set=lambda src: setattr(self, "_buf", np.array(src, dtype=np.float32).ravel()),
        )

    def update(self):
        self.update_count += 1

    def pack(self):
        self.pack_count += 1


def _write_test_wav(path, samples_f32, sr=16000):
    pcm = np.clip(np.round(samples_f32 * 32767.0), -32768, 32767).astype("<i2")
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


class TestV300SafetyFixes(unittest.TestCase):
    """End-to-end host tests for all 11 P0/P1 safety, physics, and simulation fixes."""

    # ---- 1. P0-02 playback_cache_live.py ----
    def test_01_playback_cache_rest_pose_and_deform_modifier_restoration(self):
        with StandIn(["playback_cache_live", "skin_voxel_ops", "skin_voxel_spec", "edit_tool_hold"]) as mods:
            pcl = mods["playback_cache_live"]
            svo = mods["skin_voxel_ops"]
            bpy = sys.modules["bpy"]
            bpy.app.background = True
            bpy.app.handlers.frame_change_pre = []
            bpy.app.handlers.depsgraph_update_post = []
            bpy.app.handlers.load_pre = []
            bpy.app.handlers.save_pre = []
            bpy.app.timers.is_registered = lambda _fn: False

            scene = _FakeScene("AnimScene", session_uid=10)
            rest_co = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]], dtype=np.float32)
            mesh = _FakeMesh("CharMesh", rest_co)
            obj = _FakeObj("HeroChar", "MESH", mesh)
            obj["angelo_cached_playback_swap"] = True
            m_arm = obj.modifiers.new("Rig", "ARMATURE")
            m_cloth = obj.modifiers.new("Cloth", "CLOTH")
            m_disp = obj.modifiers.new("Disp", "DISPLACE")
            m_disp.show_viewport = False
            m_bevel = obj.modifiers.new("Bevel", "BEVEL")  # non-deforming
            scene.objects.add(obj)

            bpy.data.scenes = _FakeNamedCollection({"AnimScene": scene})
            bpy.data.objects = _FakeNamedCollection({"HeroChar": obj})

            pcl.reset_playback_cache_state()
            pcl.ensure_playback_hooks()
            self.assertIn(pcl._on_load_pre, bpy.app.handlers.load_pre)
            self.assertIn(pcl._on_save_pre, bpy.app.handlers.save_pre)

            f1_co = (rest_co + 2.5).ravel()
            f2_co = (rest_co + 5.0).ravel()
            svo.PLAYBACK_FRAME_CACHE[("AnimScene", 1)] = {"HeroChar": f1_co}
            svo.PLAYBACK_FRAME_CACHE[("AnimScene", 2)] = {"HeroChar": f2_co}
            pcl._CACHE_STATE["scene_name"] = "AnimScene"
            pcl._CACHE_STATE["cached_frames"] = {1, 2}

            # Frame 1 cache hit: snapshot rest pose, disable active deformers, apply cached frame 1
            scene.frame_current = 1
            pcl._on_frame_change_cached(scene)
            self.assertIn("HeroChar", pcl._REST_STATE)
            np.testing.assert_allclose(pcl._REST_STATE["HeroChar"]["co"], rest_co.ravel())
            self.assertFalse(m_arm.show_viewport)
            self.assertFalse(m_cloth.show_viewport)
            self.assertFalse(m_disp.show_viewport)
            self.assertTrue(m_bevel.show_viewport)
            np.testing.assert_allclose(mesh.vertices._co.ravel(), f1_co)

            # Frame 2 cache hit: rest snapshot must NOT be overwritten by frame 1!
            scene.frame_current = 2
            pcl._on_frame_change_cached(scene)
            np.testing.assert_allclose(pcl._REST_STATE["HeroChar"]["co"], rest_co.ravel())
            np.testing.assert_allclose(mesh.vertices._co.ravel(), f2_co)

            # save_pre must restore rest pose & original modifier flags before saving
            pcl._on_save_pre()
            self.assertEqual(len(pcl._REST_STATE), 0)
            np.testing.assert_allclose(mesh.vertices._co.ravel(), rest_co.ravel())
            self.assertTrue(m_arm.show_viewport)
            self.assertTrue(m_cloth.show_viewport)
            self.assertFalse(m_disp.show_viewport)

            # Cache hit again, then cache MISS must restore rest state so live evaluation runs properly
            scene.frame_current = 1
            pcl._on_frame_change_cached(scene)
            self.assertFalse(m_arm.show_viewport)
            scene.frame_current = 99
            pcl._on_frame_change_cached(scene)
            np.testing.assert_allclose(mesh.vertices._co.ravel(), rest_co.ravel())
            self.assertTrue(m_arm.show_viewport)

            # Cache hit again, then stop_background_cache & load_pre restore cleanly
            scene.frame_current = 1
            pcl._on_frame_change_cached(scene)
            pcl.stop_background_cache(scene)
            np.testing.assert_allclose(mesh.vertices._co.ravel(), rest_co.ravel())
            self.assertTrue(m_arm.show_viewport)

            scene.frame_current = 2
            pcl._on_frame_change_cached(scene)
            pcl._on_load_pre()
            np.testing.assert_allclose(mesh.vertices._co.ravel(), rest_co.ravel())
            self.assertTrue(m_arm.show_viewport)
            self.assertEqual(len(svo.PLAYBACK_FRAME_CACHE), 0)

    # ---- 2. P0-03 terrain_crowd_ops.py ----
    def test_02_terrain_erosion_preserves_existing_mesh_and_supports_undo(self):
        with StandIn(["terrain_crowd_ops", "action_budget", "action_context", "gpu_sim_native_bridge",
                      "gpu_sim_ext_bridge", "pbr_bake_maps", "refusal_codes"]) as mods:
            tco = mods["terrain_crowd_ops"]
            bpy = sys.modules["bpy"]
            tco._mesh = lambda _ctx, _obj: None
            tco._update_stage = lambda _ctx: None
            tco._readback = lambda obj, op, **kw: {"object": obj.name, **kw}
            tco.run_erosion_native = lambda *a, **k: None  # Exercise NumPy path deterministically

            # Sculpted 8x8 mountain with a tall peak at center (z=6.0) + valley (z=-1.0)
            xs = np.linspace(-5.0, 5.0, 8, dtype=np.float32)
            yy, xx = np.meshgrid(xs, xs, indexing="ij")
            r2 = xx * xx + yy * yy
            zz = 6.0 * np.exp(-r2 / 6.0) - 1.0
            verts = np.stack([xx.ravel(), yy.ravel(), zz.ravel()], axis=1)
            polys = [(iy * 8 + ix, iy * 8 + ix + 1, (iy + 1) * 8 + ix + 1, (iy + 1) * 8 + ix)
                     for iy in range(7) for ix in range(7)]
            mesh = _FakeMesh("SculptedPeak", verts, polys=polys)
            fake_mat = types.SimpleNamespace(name="MountainRock")
            mesh.materials.append(fake_mat)
            obj = _FakeObj("ArtistTerrain", "MESH", mesh, location=(10.0, -4.0, 2.0))
            obj.scale = _Vec3((2.0, 2.0, 1.5))
            bpy.data.objects = _FakeNamedCollection({"ArtistTerrain": obj})
            ctx = types.SimpleNamespace(scene=_FakeScene())
            orig_co = verts.copy()

            undo = []
            op = {"kind": "terrain_erosion_sim", "target": "ArtistTerrain", "parameters": {
                "grid_size": 16, "terrain_size_m": 20.0, "height_scale": 8.0,
                "hydraulic_steps": 12, "thermal_steps": 8, "rain_rate": 0.05,
                "evaporation": 0.1, "talus_angle_deg": 25.0, "seed": 7, "bake_masks": False,
            }}
            res = tco.apply_terrain_erosion_sim(ctx, obj, op, undo_journal=undo)
            self.assertTrue(res["terrain_erosion"]["eroded_existing"])
            # Topology, materials, UVs, XY coordinates, and transform must be preserved!
            self.assertEqual(len(mesh.vertices), 64)
            self.assertEqual(len(mesh.polygons), 49)
            self.assertEqual([m.name for m in mesh.materials], ["MountainRock"])
            self.assertEqual(tuple(obj.location), (10.0, -4.0, 2.0))
            self.assertEqual(tuple(obj.scale), (2.0, 2.0, 1.5))
            np.testing.assert_allclose(mesh.vertices._co[:, :2], orig_co[:, :2], atol=1e-6)
            # Peak should be eroded along Z (not replaced with unrelated noise!)
            z_diff = np.abs(mesh.vertices._co[:, 2] - orig_co[:, 2])
            self.assertGreater(float(z_diff.max()), 1e-4)
            # Center remains higher than perimeter (artist's sculpted form preserved!)
            center_z = float(mesh.vertices._co[:, 2].reshape(8, 8)[3:5, 3:5].mean())
            edge_z = float(mesh.vertices._co[:, 2].reshape(8, 8)[0, :].mean())
            self.assertGreater(center_z, edge_z + 2.0)
            # Attributes sized to existing mesh vertex count (64), not grid_size^2 (256)
            self.assertEqual(len(mesh.attributes["angelo_flow_mask"].data._vals), 64)

            # Undo must restore exact original vertex coordinates!
            self.assertEqual(len(undo), 1)
            undo[0]()
            np.testing.assert_allclose(mesh.vertices._co, orig_co, atol=1e-6)
            self.assertNotIn("angelo_flow_mask", mesh.attributes)

            # Explicit create_new=True or <4 verts synthesizes a new Perlin grid
            class _TinyBM:
                def __init__(self):
                    self._verts = []
                    self._faces = []
                    self.verts = types.SimpleNamespace(new=self._new_v)
                    self.faces = types.SimpleNamespace(new=self._new_f)
                    self.loops = types.SimpleNamespace(layers=types.SimpleNamespace(
                        uv=types.SimpleNamespace(verify=lambda: "uv")))
                def _new_v(self, co):
                    idx = len(self._verts)
                    self._verts.append(tuple(co))
                    return idx
                def _new_f(self, vs):
                    self._faces.append(tuple(vs))
                    lps = [{ "uv": types.SimpleNamespace(uv=(0.0, 0.0)) } for _ in vs]
                    return types.SimpleNamespace(smooth=False, loops=lps)
                def to_mesh(self, m):
                    m.from_pydata(self._verts, [], self._faces)
                def free(self):
                    pass

            tco.bmesh = types.SimpleNamespace(new=_TinyBM)
            empty_mesh = _FakeMesh("TinyM", np.zeros((2, 3), dtype=np.float32))
            empty_obj = _FakeObj("TinyTerrain", "MESH", empty_mesh)
            bpy.data.objects.add(empty_obj)
            undo_new = []
            res_new = tco.apply_terrain_erosion_sim(ctx, empty_obj, {
                "kind": "terrain_erosion_sim", "target": "TinyTerrain",
                "parameters": {
                    "grid_size": 8, "terrain_size_m": 10.0, "height_scale": 5.0,
                    "hydraulic_steps": 4, "thermal_steps": 2, "rain_rate": 0.05,
                    "evaporation": 0.1, "talus_angle_deg": 30.0, "seed": 1, "bake_masks": False,
                },
            }, undo_journal=undo_new)
            self.assertFalse(res_new["terrain_erosion"]["eroded_existing"])
            self.assertEqual(len(empty_mesh.vertices), 64)
            undo_new[0]()
            self.assertEqual(len(empty_mesh.vertices), 2)

    # ---- 3. P0-07 scene_checkpoint_ops.py ----
    def test_03_scene_checkpoint_isolation_load_post_and_explicit_partial_restore(self):
        with StandIn(["scene_checkpoint_ops", "action_budget", "refusal_codes"]) as mods:
            sco = mods["scene_checkpoint_ops"]
            rc = mods["refusal_codes"]
            bpy = sys.modules["bpy"]
            bpy.app.handlers.load_post = []
            sco.clear_all_checkpoints()
            sco.ensure_checkpoint_handlers()
            self.assertIn(sco._on_blend_load_post, bpy.app.handlers.load_post)

            mat_a = types.SimpleNamespace(name="MatA")
            mat_b = types.SimpleNamespace(name="MatB")
            bpy.data.materials = _FakeNamedCollection({"MatA": mat_a, "MatB": mat_b})

            scene_a = _FakeScene("SceneA", session_uid=101)
            scene_b = _FakeScene("SceneB", session_uid=202)
            hero_mesh = _FakeMesh("HeroM", [[0, 0, 0], [1, 0, 0], [0, 1, 0]], polys=[(0, 1, 2)])
            hero_mesh.materials.append(mat_a)
            hero = _FakeObj("Hero", "MESH", hero_mesh, location=(1.0, 2.0, 3.0))
            m_sub = hero.modifiers.new("Subsurf", "SUBSURF")
            m_sub.show_viewport = True

            gone_mesh = _FakeMesh("GoneM", [[0, 0, 0], [1, 0, 0], [0, 1, 0]], polys=[(0, 1, 2)])
            gone = _FakeObj("DeletedObj", "MESH", gone_mesh)

            topo_mesh = _FakeMesh("TopoM", [[0, 0, 0], [1, 0, 0], [0, 1, 0], [1, 1, 0]], polys=[(0, 1, 2, 3)])
            topo = _FakeObj("TopoChanged", "MESH", topo_mesh)

            for o in (hero, gone, topo):
                scene_a.objects.add(o)
            bpy.data.scenes = _FakeNamedCollection({"SceneA": scene_a, "SceneB": scene_b})

            # SAVE on SceneA
            sco.execute_scene_checkpoint(scene_a, {"operation": "SAVE", "checkpoint_name": "cp_base"})

            # SceneB must NOT see SceneA's checkpoint (no cross-scene fallback!)
            self.assertEqual(sco.execute_scene_checkpoint(scene_b, {"operation": "LIST"})["count"], 0)
            with self.assertRaises(rc.RefusalError):
                sco.execute_scene_checkpoint(scene_b, {"operation": "RESTORE", "checkpoint_name": "cp_base"})

            # Staged temp scene owned by SceneA bridges ONLY to SceneA
            staged = _FakeScene("__angelo_stage_deadbeef", session_uid=999)
            staged["angelo_live_scene_uid"] = 101
            self.assertEqual(sco.execute_scene_checkpoint(staged, {"operation": "LIST"})["count"], 1)

            # Mutate SceneA before RESTORE
            hero.location = _Vec3((9.0, 8.0, 7.0))
            hero.hide_viewport = True
            m_sub.show_viewport = False
            hero_mesh.materials.clear()
            hero_mesh.materials.append(mat_b)
            hero_mesh.vertices._co[:] = 99.0
            scene_a.objects.pop("DeletedObj")
            topo_mesh.vertices = _FakeVerts(np.zeros((6, 3), dtype=np.float32))
            added_obj = _FakeObj("AddedLater", "MESH", _FakeMesh("AddM", [[0, 0, 0]]))
            scene_a.objects.add(added_obj)

            undo = []
            res = sco.execute_scene_checkpoint(scene_a, {"operation": "RESTORE", "checkpoint_name": "cp_base"}, undo_journal=undo)
            self.assertEqual(tuple(hero.location), (1.0, 2.0, 3.0))
            self.assertFalse(hero.hide_viewport)
            self.assertTrue(m_sub.show_viewport)
            self.assertEqual([m.name for m in hero_mesh.materials], ["MatA"])
            np.testing.assert_allclose(hero_mesh.vertices._co, [[0, 0, 0], [1, 0, 0], [0, 1, 0]])
            self.assertEqual(res["skipped_missing_objects"], ["DeletedObj"])
            self.assertEqual(res["added_since_checkpoint"], ["AddedLater"])
            self.assertEqual(res["topology_mismatch_objects"], ["TopoChanged"])

            # Undo restores pre-restore state including modifier & material slots
            undo[0]()
            self.assertFalse(m_sub.show_viewport)
            self.assertEqual([m.name for m in hero_mesh.materials], ["MatB"])

            # load_post clears in-memory checkpoints and advances session counter
            prev_sid = sco._BLEND_SESSION_ID
            sco._on_blend_load_post()
            self.assertEqual(sco._BLEND_SESSION_ID, prev_sid + 1)
            self.assertEqual(sco.execute_scene_checkpoint(scene_a, {"operation": "LIST"})["count"], 0)

    # ---- 4. P0-09 & P1-08 Foliage refusal code, job_id race, paid approval & i18n ----
    def test_04_foliage_refusal_code_job_id_race_paid_approval_and_i18n(self):
        with StandIn(["foliage_gen_ops", "foliage_ops", "foliage_gen_spec", "foliage_gen_build",
                      "foliage_library", "foliage_props", "foliage_spec", "foliage_system",
                      "foliage_brush", "foliage_stroke", "scatter_spec", "scatter_system",
                      "scatter_wind", "scatter_card", "scatter_realize", "grant_guard",
                      "refusal_codes", "ui_text", "edit_tool_hold", "live_windows", "sidebar_tab"]) as mods:
            fgo = mods["foliage_gen_ops"]
            fops = mods["foliage_ops"]
            rc = mods["refusal_codes"]
            ss = mods["scatter_spec"]
            bpy = sys.modules["bpy"]
            bpy.path.abspath = lambda p: str(p)

            # 4a. BUSY -> WRITER_BUSY (valid code in refusal_codes.CODES)
            fgo._set_job(running=True)
            try:
                with self.assertRaises(ss.ScatterError) as cm:
                    fgo.start_generation(types.SimpleNamespace(scene=_FakeScene()), "/tmp/p.png")
                self.assertEqual(cm.exception.code, "WRITER_BUSY")
                self.assertIn(cm.exception.code, rc.CODES)
            finally:
                fgo._set_job(running=False)

            # 4b. Cancel / result-queue race: stale job_id payload dropped without touching new job
            while not fgo._RESULT_QUEUE.empty():
                fgo._RESULT_QUEUE.get_nowait()
            with fgo._JOB_LOCK:
                fgo._ACTIVE_JOB_ID[0] = 10
                fgo._JOB.update(running=True, job_id=10, step="ATLAS", error="")
                fgo._CANCELLED_JOBS.clear()
            cancelled = fgo.cancel_generation()
            self.assertTrue(cancelled)
            self.assertFalse(fgo.job_snapshot()["running"])

            # Start Job 11 as active running job
            with fgo._JOB_LOCK:
                fgo._ACTIVE_JOB_ID[0] = 11
                fgo._JOB.update(running=True, job_id=11, step="ATLAS", error="")
            # Stale Job 10 pushes an error & completion payload into queue
            fgo._RESULT_QUEUE.put({"job_id": 10, "error": "Stale boom"})
            fgo._RESULT_QUEUE.put({"job_id": 10, "scene_uid": 1001, "plant_name": "StalePlant"})
            next_tick = fgo._drain_result_queue()
            self.assertEqual(next_tick, 0.15)
            snap = fgo.job_snapshot()
            self.assertTrue(snap["running"])
            self.assertEqual(snap["job_id"], 11)
            self.assertEqual(snap["error"], "")
            fgo._set_job(running=False)

            # 4c. Paid AI approval binding on ANGELO_OT_foliage_generate
            fops.clear_paid_approvals()
            cloud_img = {"connection": "conn-1", "mode": "gemini_images_api", "id": "gemini-3.1-flash-image", "name": "Gemini"}
            fgo.discover_providers = lambda: (cloud_img, None)
            started_calls = []
            fgo.start_generation = lambda *a, **kw: (started_calls.append(kw) or {"object": "Rose"})

            def _make_op(**kwargs):
                op = fops.ANGELO_OT_foliage_generate()
                op.filepath = kwargs.get("filepath", "/tmp/rose.png")
                op.name = kwargs.get("name", "Rose")
                op.shape = kwargs.get("shape", "FLOWER")
                op.budget = kwargs.get("budget", "MEDIUM")
                op.use_ai = kwargs.get("use_ai", True)
                op.use_volumetric = kwargs.get("use_volumetric", False)
                op.add_lods = kwargs.get("add_lods", False)
                op.add_to_palette = True
                op.save_asset = False
                op.seed = 0
                op.sync = True
                op.approval = kwargs.get("approval", "")
                set_keys = set(kwargs.keys()) | {"filepath", "shape", "budget", "use_ai", "use_volumetric", "add_lods"}
                op.properties = types.SimpleNamespace(is_property_set=lambda k: k in set_keys)
                op._reports = []
                op.report = lambda lvl, msg: op._reports.append((lvl, msg))
                return op

            wm = types.SimpleNamespace(
                angelo_foliage_studio=None,
                invoke_props_dialog=lambda _op, **_kw: {"RUNNING_MODAL"},
            )
            ctx = types.SimpleNamespace(window_manager=wm, scene=_FakeScene())

            # Direct execute(use_ai=True) without UI approval -> REFUSED
            op_direct = _make_op(use_ai=True)
            self.assertEqual(op_direct.execute(ctx), {"CANCELLED"})
            self.assertEqual(len(started_calls), 0)

            # Invoke issues single-use token; tampering with budget -> REFUSED
            op_tamper = _make_op(use_ai=True, budget="MEDIUM")
            self.assertEqual(op_tamper.invoke(ctx, None), {"RUNNING_MODAL"})
            self.assertTrue(op_tamper.approval)
            op_tamper.budget = "HERO"
            self.assertEqual(op_tamper.execute(ctx), {"CANCELLED"})
            self.assertEqual(len(started_calls), 0)

            # Invoke -> cancel -> execute -> REFUSED
            op_cancel = _make_op(use_ai=True)
            op_cancel.invoke(ctx, None)
            tok_cancelled = op_cancel.approval
            op_cancel.cancel(ctx)
            op_cancel.approval = tok_cancelled
            self.assertEqual(op_cancel.execute(ctx), {"CANCELLED"})

            # Invoke -> execute with matching (photo_path, providers, budget) -> SUCCEEDS ONCE
            op_ok = _make_op(use_ai=True)
            self.assertEqual(op_ok.invoke(ctx, None), {"RUNNING_MODAL"})
            tok_ok = op_ok.approval
            self.assertEqual(op_ok.execute(ctx), {"FINISHED"})
            self.assertEqual(len(started_calls), 1)
            # Replaying token a second time -> REFUSED
            op_ok.approval = tok_ok
            self.assertEqual(op_ok.execute(ctx), {"CANCELLED"})
            self.assertEqual(len(started_calls), 1)

            # Free local cutout (use_ai=False) succeeds without paid approval
            op_local = _make_op(use_ai=False)
            self.assertEqual(op_local.execute(ctx), {"FINISHED"})
            self.assertEqual(len(started_calls), 2)

        # 4d. Zero i18n findings across all 6 foliage_*.py files and all other owned Python files
        owned_modules = {
            "foliage_ops", "foliage_approval", "foliage_gen_ops", "foliage_gen_build", "foliage_gen_spec",
            "foliage_library", "foliage_props", "playback_cache_live", "playback_cache_rest",
            "terrain_crowd_ops", "terrain_erosion_math", "scene_checkpoint_ops", "openpbr_ops", "openpbr_pom",
            "pro_scene_ops", "pbr_brush_tool", "multiphysics_ops", "multiphysics_strands",
            "perf_deep_exr_ops", "perf_deep_exr_trace", "deep_exr_native",
            "mograph_fields_ops", "mograph_fields_audio",
        }
        findings = i18n_cli.scan_modules(owned_modules)
        self.assertEqual(findings, [], f"Unexpected i18n findings: {findings}")

    # ---- 5. P0-10 C++ / CUDA / Packaging ----
    def test_05_cpp_cuda_and_shipped_sources_hardening(self):
        # 5a. gpu_sim_cuda.cu includes <vector> and checks every cudaMemcpy return value
        cuda_src = (ROOT / "intern/angelo_gpu_sim/gpu_sim_cuda.cu").read_text(encoding="utf-8")
        self.assertIn("#include <vector>", cuda_src)
        # No standalone statement starting with `cudaMemcpy(` or `if (...) cudaMemcpy(` ignoring return value
        for lineno, line in enumerate(cuda_src.splitlines(), start=1):
            stripped = line.strip()
            if "cudaMemcpy(" in stripped:
                self.assertTrue(
                    "== cudaSuccess" in stripped or "!= cudaSuccess" in stripped,
                    f"Unchecked cudaMemcpy at gpu_sim_cuda.cu:{lineno}: {stripped}",
                )

        # 5b. shipped_sources.py allowlists bf_intern_angelo_gpu_sim on macOS/Linux/Windows
        for fname in (
            "addons_core/angelo_agent/libbf_intern_angelo_gpu_sim.dylib",
            "addons_core/angelo_agent/libbf_intern_angelo_gpu_sim.so",
            "addons_core/angelo_agent/bf_intern_angelo_gpu_sim.dll",
        ):
            self.assertIn(fname, shipped_sources.BUILT_FILES)

        # 5c. deformable_internal.h, deformable_cuda.cu, deformable_cpu.cpp wire cuda_sync_rest_state
        def_h = (ROOT / "intern/angelo_deformable/deformable_internal.h").read_text(encoding="utf-8")
        def_cu = (ROOT / "intern/angelo_deformable/deformable_cuda.cu").read_text(encoding="utf-8")
        def_cpp = (ROOT / "intern/angelo_deformable/deformable_cpu.cpp").read_text(encoding="utf-8")
        self.assertIn("void cuda_sync_rest_state(CudaContext *ctx, const CoreState &st);", def_h)
        self.assertIn("void cuda_sync_rest_state(CudaContext *ctx, const CoreState &st)", def_cu)
        self.assertIn("ctx->d_torn_faces", def_cu)
        self.assertIn("ctx->d_edge_dead", def_cu)
        self.assertIn("angelo_def::cuda_sync_rest_state(st.cuda, st);", def_cpp)
        # Ensure angelo_def_update_rest_state no longer destroys st.cuda!
        m_upd = re.search(r"angelo_def_update_rest_state\b[\s\S]*?return 0;", def_cpp)
        self.assertIsNotNone(m_upd)
        self.assertNotIn("st.cuda = nullptr", m_upd.group(0))

    # ---- 6. P1-01 openpbr_ops.py ----
    def test_06_openpbr_node_previews_commit_and_remove_pom_reconnection(self):
        with StandIn(["openpbr_ops", "shader_node_previews", "materialx_io", "openpbr_spec",
                      "color_spaces", "action_budget", "action_context", "refusal_codes", "v300_path_guard"]) as mods:
            opo = mods["openpbr_ops"]
            snp = mods["shader_node_previews"]
            bpy = sys.modules["bpy"]
            bpy.app.background = True

            # 6a. commit_v260_openpbr_effects toggles node previews without ImportError & supports undo
            snp._NODE_PREVIEW_ENABLED = False
            stage = types.SimpleNamespace(
                extras={"v260_openpbr_node_previews": [True]},
                originals={},
                context=types.SimpleNamespace(aliases={}),
            )
            undo = []
            opo.commit_v260_openpbr_effects(stage, undo_journal=undo)
            self.assertTrue(snp._NODE_PREVIEW_ENABLED)
            self.assertEqual(len(undo), 1)
            undo[0]()
            self.assertFalse(snp._NODE_PREVIEW_ENABLED)

            # 6b. REMOVE_POM reconnects upstream Base Color & Normal links and deletes POM helper nodes
            class _Sock:
                def __init__(self, node, name):
                    self.node = node
                    self.name = name
                    self.links = []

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
                    if isinstance(key, str):
                        return any(s.name == key for s in self)
                    return super().__contains__(key)

            class _Node:
                def __init__(self, name, ntype, in_names, out_names):
                    self.name = name
                    self.type = ntype
                    self.inputs = _SockCol(_Sock(self, n) for n in in_names)
                    self.outputs = _SockCol(_Sock(self, n) for n in out_names)

            class _Links(list):
                def new(self, from_s, to_s):
                    lk = types.SimpleNamespace(from_socket=from_s, to_socket=to_s, from_node=from_s.node, to_node=to_s.node)
                    self.append(lk)
                    to_s.links.append(lk)
                    return lk

                def remove(self, lk):
                    if lk in self:
                        super().remove(lk)
                    if lk in lk.to_socket.links:
                        lk.to_socket.links.remove(lk)

            class _Nodes(list):
                def get(self, name, default=None):
                    for n in self:
                        if n.name == name:
                            return n
                    return default

                def remove(self, node):
                    for lk in list(nt.links):
                        if lk.from_node == node or lk.to_node == node:
                            nt.links.remove(lk)
                    super().remove(node)

            nt = types.SimpleNamespace(nodes=_Nodes(), links=_Links())
            bsdf = _Node("Principled BSDF", "BSDF_PRINCIPLED", ["Base Color", "Normal"], ["BSDF"])
            albedo = _Node("AlbedoTex", "TEX_IMAGE", ["Vector"], ["Color"])
            nrm_map = _Node("NormalMap", "NORMAL_MAP", ["Color"], ["Normal"])
            pom = _Node("Angelo_POM", "GROUP", ["UV"], ["Displaced UV", "Height", "Self Shadow"])
            pom_uv = _Node("Angelo_POM_UV", "UVMAP", [], ["UV"])
            pom_bump = _Node("Angelo_POM_Bump", "BUMP", ["Height", "Normal"], ["Normal"])
            pom_smx = _Node("Angelo_POM_ShadowMix", "MIX", ["Fac", "1", "2", "3", "4", "5", "A", "B"], ["0", "1", "Result"])
            for nd in (bsdf, albedo, nrm_map, pom, pom_uv, pom_bump, pom_smx):
                nt.nodes.append(nd)
            nt.links.new(pom_uv.outputs["UV"], pom.inputs["UV"])
            nt.links.new(pom.outputs["Displaced UV"], albedo.inputs["Vector"])
            nt.links.new(albedo.outputs["Color"], pom_smx.inputs[6])
            nt.links.new(pom.outputs["Self Shadow"], pom_smx.inputs[7])
            nt.links.new(pom_smx.outputs[2], bsdf.inputs["Base Color"])
            nt.links.new(nrm_map.outputs["Normal"], pom_bump.inputs["Normal"])
            nt.links.new(pom.outputs["Height"], pom_bump.inputs["Height"])
            nt.links.new(pom_bump.outputs["Normal"], bsdf.inputs["Normal"])

            mat = types.SimpleNamespace(name="BrickMat", use_nodes=True, node_tree=nt)
            mesh = _FakeMesh("Wall", [[0, 0, 0]])
            obj = _FakeObj("WallObj", "MESH", mesh)
            obj.active_material = mat
            bpy.data.materials = _FakeNamedCollection({"BrickMat": mat})
            opo._mesh = lambda _c, _o: None
            opo._update_stage = lambda _c: None
            opo._readback = lambda o, op, **kw: {"object": o.name, **kw}

            res = opo.apply_parallax_occlusion_map(
                types.SimpleNamespace(), obj,
                {"kind": "parallax_occlusion_map", "parameters": {"operation": "REMOVE_POM", "material_name": "BrickMat"}},
            )
            self.assertTrue(res["pom"]["removed"])
            self.assertTrue(res["pom"]["reconnected_base_color"])
            self.assertTrue(res["pom"]["reconnected_normal"])
            self.assertIsNone(nt.nodes.get("Angelo_POM"))
            self.assertIsNone(nt.nodes.get("Angelo_POM_Bump"))
            self.assertIsNone(nt.nodes.get("Angelo_POM_UV"))
            self.assertIsNone(nt.nodes.get("Angelo_POM_ShadowMix"))
            self.assertTrue(bsdf.inputs["Base Color"].is_linked)
            self.assertEqual(bsdf.inputs["Base Color"].links[0].from_node, albedo)
            self.assertTrue(bsdf.inputs["Normal"].is_linked)
            self.assertEqual(bsdf.inputs["Normal"].links[0].from_node, nrm_map)
            self.assertFalse(albedo.inputs["Vector"].is_linked)

    # ---- 7. P1-02 pro_scene_ops.py ----
    def test_07_pro_scene_ungroup_missing_group_does_not_fall_through(self):
        with StandIn(["pro_scene_ops", "pro_scene_group_live", "mograph_fields_gizmo",
                      "action_budget", "action_context", "refusal_codes"]) as mods:
            pso = mods["pro_scene_ops"]
            rc = mods["refusal_codes"]
            bpy = sys.modules["bpy"]
            scene = _FakeScene("Main")
            cube = _FakeObj("Cube", "MESH", _FakeMesh("CubeM", [[0, 0, 0]]))
            scene.objects.add(cube)
            bpy.data.collections = _FakeNamedCollection()

            with self.assertRaises(rc.RefusalError) as cm:
                pso._exec_group_live(scene, "UNGROUP", "NonExistentGroup", [cube], [0, 0, 0], True, "BEVEL", {})
            self.assertEqual(cm.exception.code, "VALIDATION")
            # Must NOT have fallen through into ADD_COLLECTION_MODIFIER!
            self.assertEqual(len(cube.modifiers), 0)

    # ---- 8. P1-03 pbr_brush_tool.py ----
    def test_08_pbr_brush_modal_bounds_esc_restore_and_single_compile(self):
        with StandIn(["pbr_brush_tool", "pbr_bake_maps", "pbr_paint_ops", "pbr_paint_spec", "color_spaces"]) as mods:
            pbt = mods["pbr_brush_tool"]
            pbm = mods["pbr_bake_maps"]
            ppo = mods["pbr_paint_ops"]
            bpy = sys.modules["bpy"]

            img_paint = _FakeImage("Cube_Paint_Paint_01", 16, 16, np.full(16 * 16 * 4, 0.25, dtype=np.float32))
            img_rmh = _FakeImage("Cube_RMH_Paint_01", 16, 16, np.full(16 * 16 * 4, 0.50, dtype=np.float32))
            orig_paint = img_paint._buf.copy()
            orig_rmh = img_rmh._buf.copy()
            bpy.data.images = _FakeNamedCollection({"Cube_Paint_Paint_01": img_paint, "Cube_RMH_Paint_01": img_rmh})

            mesh = _FakeMesh("CubeM", [[0, 0, 0]])
            obj = _FakeObj("Cube", "MESH", mesh)
            obj.ray_cast = lambda _o, _d: (True, _Vec3((0, 0, 0)), _Vec3((0, 0, 1)), 0)
            pbm.save_pbr_stack(obj, {
                "resolution": 16,
                "layers": [{
                    "name": "Paint_01", "layer_type": "PAINT", "blend_mode": "MIX",
                    "opacity": 1.0, "visible": True, "mask_source": "NONE",
                    "base_color": [0.9, 0.1, 0.1, 1.0], "roughness": 0.2, "metallic": 0.8, "height_offset": 0.0,
                    "paint_image": "Cube_Paint_Paint_01", "paint_rmh_image": "Cube_RMH_Paint_01",
                }],
            })
            bpy.data.objects = _FakeNamedCollection({"Cube": obj})

            pbt.project_world_points_to_uvs = lambda _o, _pts, mirror_x=False: [(0.5, 0.5)]
            pbm.save_image_data = lambda name, arr, non_color=False, context=None: (
                bpy.data.images[name].pixels.foreach_set(arr.ravel()) or bpy.data.images[name]
            )
            pbt.save_image_data = pbm.save_image_data
            pbt.load_image_hw4 = lambda name, w, h, default_rgba=(0, 0, 0, 0): bpy.data.images[name]._buf.reshape((h, w, 4)).copy()

            compile_calls = []
            ppo.compile_pbr_stack = lambda o, context=None: compile_calls.append(o.name)

            from bpy_extras import view3d_utils
            view3d_utils.region_2d_to_origin_3d = lambda _r, _rv, _c: _Vec3((0, 0, 5))
            view3d_utils.region_2d_to_vector_3d = lambda _r, _rv, _c: _Vec3((0, 0, -1))

            ctx = types.SimpleNamespace(
                area=types.SimpleNamespace(type="VIEW_3D"),
                region=types.SimpleNamespace(width=800, height=600),
                region_data=object(),
                active_object=obj,
                window_manager=types.SimpleNamespace(modal_handler_add=lambda _op: None),
            )

            op = pbt.ANGELO_OT_pbr_brush_paint()
            op.layer_name = "Paint_01"
            op.brush_radius = 0.25
            op.brush_hardness = 0.5
            op.brush_flow = 1.0
            op.roughness = 0.2
            op.metallic = 0.8
            op.height_offset = 0.1
            op.mirror_x = False
            op.paint_target = "CHANNELS"

            self.assertEqual(op.invoke(ctx, types.SimpleNamespace()), {"RUNNING_MODAL"})

            # Click OUTSIDE viewport region (e.g. sidebar/toolbar at x=850) -> PASS_THROUGH
            ev_out = types.SimpleNamespace(type="LEFTMOUSE", value="PRESS", mouse_region_x=850, mouse_region_y=300)
            self.assertEqual(op.modal(ctx, ev_out), {"PASS_THROUGH"})
            self.assertFalse(op._painting)
            self.assertEqual(len(compile_calls), 0)

            # Click INSIDE viewport + 4 MOUSEMOVE drags -> compiles ONCE (not 5x!), pixels change, img.update called
            ev_in = types.SimpleNamespace(type="LEFTMOUSE", value="PRESS", mouse_region_x=400, mouse_region_y=300)
            self.assertEqual(op.modal(ctx, ev_in), {"RUNNING_MODAL"})
            for dx in (405, 410, 415, 420):
                ev_mv = types.SimpleNamespace(type="MOUSEMOVE", value="NOTHING", mouse_region_x=dx, mouse_region_y=300)
                self.assertEqual(op.modal(ctx, ev_mv), {"RUNNING_MODAL"})
            self.assertEqual(len(compile_calls), 1)
            self.assertGreater(img_paint.update_count, 4)
            self.assertFalse(np.allclose(img_paint._buf, orig_paint))

            # Pressing ESC restores pre-stroke pixels and returns CANCELLED!
            ev_esc = types.SimpleNamespace(type="ESC", value="PRESS", mouse_region_x=420, mouse_region_y=300)
            self.assertEqual(op.modal(ctx, ev_esc), {"CANCELLED"})
            np.testing.assert_allclose(img_paint._buf, orig_paint, atol=1e-6)
            np.testing.assert_allclose(img_rmh._buf, orig_rmh, atol=1e-6)

            # Pressing RMB finishes and keeps painted pixels!
            self.assertEqual(op.invoke(ctx, types.SimpleNamespace()), {"RUNNING_MODAL"})
            op.modal(ctx, ev_in)
            self.assertFalse(np.allclose(img_paint._buf, orig_paint))
            ev_rmb = types.SimpleNamespace(type="RIGHTMOUSE", value="PRESS", mouse_region_x=400, mouse_region_y=300)
            self.assertEqual(op.modal(ctx, ev_rmb), {"FINISHED"})
            self.assertFalse(np.allclose(img_paint._buf, orig_paint))

    # ---- 9. P1-04 multiphysics_ops.py ----
    def test_09_multiphysics_cloth_truthful_backend_and_native_dispatch(self):
        with StandIn(["multiphysics_ops", "deformable_native_bridge", "gpu_sim_ext_bridge",
                      "v27_physics_spec", "action_budget", "refusal_codes"]) as mods:
            mpo = mods["multiphysics_ops"]
            dnb = mods["deformable_native_bridge"]

            mesh = _FakeMesh(
                "ClothM",
                [[0, 0, 2], [1, 0, 2], [1, 1, 2], [0, 1, 2]],
                polys=[(0, 1, 2, 3)],
                edges=[(0, 1), (1, 2), (2, 3), (3, 0)],
            )
            obj = _FakeObj("Cloth", "MESH", mesh)
            pos = np.array([[0, 0, 2], [1, 0, 2], [1, 1, 2], [0, 1, 2]], dtype=np.float64)
            edges = np.array([[0, 1], [1, 2], [2, 3], [3, 0]], dtype=np.int32)
            rest = np.ones(4, dtype=np.float64)
            mat_props = {"stiffness": 0.8, "friction": 0.3}
            grav = np.array([0.0, 0.0, -9.81])
            wind = np.array([1.0, 0.0, 0.0])

            # 9a. When native library reports Metal available but NativeDeformableSession cannot run,
            # NumPy fallback executes and MUST truthfully report VECTORIZED_XPBD (never METAL/CUDA!)
            dnb.native_backend_info = lambda: {"available": True, "has_metal": True, "has_cuda": False}

            class _FailingSession:
                def __init__(self, *a, **k):
                    raise RuntimeError("no native binary")

            dnb.NativeDeformableSession = _FailingSession
            cs_fb = {
                "obj": obj, "pos": pos.copy(), "vel": np.zeros_like(pos),
                "edges": edges, "rest": rest, "pinned": np.array([True, False, False, False]),
                "active_edges": np.ones(4, dtype=bool), "torn_indices": set(),
            }
            bk_fb = mpo._try_native_step_cloth([cs_fb], 0.016, grav, wind, [], 0.0, mat_props)
            self.assertEqual(bk_fb, "VECTORIZED_XPBD")

            # 9b. When NativeDeformableSession IS usable, _try_native_step_cloth dispatches to it and returns its real backend!
            step_calls = []

            class _WorkingSession:
                def __init__(self, *a, **k):
                    self.nv = len(a[0])

                def step_frame(self, **kw):
                    step_calls.append(kw)
                    return pos + np.array([0.0, 0.0, -0.05]), {"backend": "METAL"}

                def get_velocities(self):
                    return np.zeros((self.nv, 3), dtype=np.float64)

                def set_positions(self, _p, _v):
                    pass

                def close(self):
                    pass

            dnb.NativeDeformableSession = _WorkingSession
            cs_nat = {
                "obj": obj, "pos": pos.copy(), "vel": np.zeros_like(pos),
                "edges": edges, "rest": rest, "pinned": np.array([True, False, False, False]),
                "active_edges": np.ones(4, dtype=bool), "torn_indices": set(),
            }
            bk_nat = mpo._try_native_step_cloth([cs_nat], 0.016, grav, wind, [], 0.0, mat_props)
            self.assertEqual(bk_nat, "METAL")
            self.assertEqual(len(step_calls), 1)
            np.testing.assert_allclose(cs_nat["pos"][1, 2], 1.95, atol=1e-6)

    # ---- 10. P1-06 & P1-07 perf_deep_exr_ops.py & deep_exr_native.py ----
    def test_10_proxy_merge_and_deep_exr_multiframe_written_files_and_real_shading(self):
        with StandIn(["perf_deep_exr_ops", "deep_exr_native", "v30_anim_comp_spec",
                      "v300_path_guard", "owned_paths", "action_budget", "refusal_codes"]) as mods:
            pde = mods["perf_deep_exr_ops"]
            dxn = mods["deep_exr_native"]
            spec = mods["v30_anim_comp_spec"]
            bpy = sys.modules["bpy"]
            # Use our _Vec3 inside perf_deep_exr_ops
            pde.Vector = _Vec3

            # 10a. PROXY_OPTIMIZE merges across repeated invocations instead of overwriting with {}
            scene = _FakeScene("HeavyScene")
            dense_a = _FakeObj("DenseA", "MESH", _FakeMesh("AM", [[0, 0, 0]], polys=[(0, 1, 2)] * 500))
            dense_a.display_type = "SOLID"
            dense_b = _FakeObj("DenseB", "MESH", _FakeMesh("BM", [[0, 0, 0]], polys=[(0, 1, 2)] * 250))
            dense_b.display_type = "TEXTURED"
            scene.objects.add(dense_a)
            scene.objects.add(dense_b)
            bpy.data.scenes = _FakeNamedCollection({"HeavyScene": scene})

            r1 = pde.execute_heavy_scene_perf(scene, {"operation": "PROXY_OPTIMIZE", "poly_threshold": 400})
            self.assertEqual(r1["proxied_objects"], 1)
            self.assertEqual(json.loads(scene[spec.HEAVY_PROXY_PROP]), {"DenseA": "SOLID"})

            # Second invocation with lower threshold merges DenseB while keeping DenseA!
            r2 = pde.execute_heavy_scene_perf(scene, {"operation": "PROXY_OPTIMIZE", "poly_threshold": 200})
            self.assertEqual(r2["proxied_objects"], 1)
            self.assertEqual(json.loads(scene[spec.HEAVY_PROXY_PROP]), {"DenseA": "SOLID", "DenseB": "TEXTURED"})

            # Third invocation with 0 new objects must NOT wipe saved map!
            r3 = pde.execute_heavy_scene_perf(scene, {"operation": "PROXY_OPTIMIZE", "poly_threshold": 200})
            self.assertEqual(r3["proxied_objects"], 0)
            self.assertEqual(json.loads(scene[spec.HEAVY_PROXY_PROP]), {"DenseA": "SOLID", "DenseB": "TEXTURED"})

            # RESTORE_FULL restores BOTH DenseA and DenseB
            rr = pde.execute_heavy_scene_perf(scene, {"operation": "RESTORE_FULL"})
            self.assertEqual(rr["restored_objects"], 2)
            self.assertEqual(dense_a.display_type, "SOLID")
            self.assertEqual(dense_b.display_type, "TEXTURED")

            # 10b. execute_deep_exr_exchange: multi-frame renders, written_files, real BSDF shading & entry/exit ZBack
            with tempfile.TemporaryDirectory() as tmp:
                out_dir = Path(tmp) / "deep_out"
                # Allow writing inside temp dir
                pde.require_write_path = lambda p: Path(p)
                dxn.require_write_path = lambda p: Path(p)

                # Red semi-transparent emissive Principled BSDF cube
                bsdf_inputs = {
                    "Base Color": types.SimpleNamespace(default_value=(0.9, 0.1, 0.1, 1.0), is_linked=False, links=[]),
                    "Alpha": types.SimpleNamespace(default_value=0.6, is_linked=False),
                    "Roughness": types.SimpleNamespace(default_value=0.4, is_linked=False),
                    "Metallic": types.SimpleNamespace(default_value=0.0, is_linked=False),
                    "Emission Color": types.SimpleNamespace(default_value=(0.2, 0.0, 0.0, 1.0), is_linked=False),
                    "Emission Strength": types.SimpleNamespace(default_value=1.0, is_linked=False),
                }
                bsdf_node = types.SimpleNamespace(type="BSDF_PRINCIPLED", inputs=bsdf_inputs)
                red_mat = types.SimpleNamespace(
                    name="RedGlass", use_nodes=True,
                    node_tree=types.SimpleNamespace(nodes=[bsdf_node]),
                )
                cube_mesh = _FakeMesh("BoxM", [[-1, -1, -1], [1, 1, 1]], polys=[(0, 1, 0)])
                cube = _FakeObj("RedCube", "MESH", cube_mesh)
                cube.active_material = red_mat

                # Mock BVH returning an entry hit at d=4.0 (front normal facing camera -Y) and exit hit at d=6.0 (+Y)
                class _CubeBVH:
                    def ray_cast(self, orig, rdir, _maxd):
                        # Ray starts at y=-5 moving along +Y
                        y = orig.y
                        if y < -1.0:
                            dist = (-1.0 - y) / max(1e-6, rdir.y)
                            return (_Vec3((orig.x, -1.0, orig.z)), _Vec3((0.0, -1.0, 0.0)), 0, dist)
                        if y < 1.0:
                            dist = (1.0 - y) / max(1e-6, rdir.y)
                            return (_Vec3((orig.x, 1.0, orig.z)), _Vec3((0.0, 1.0, 0.0)), 1, dist)
                        return (None, None, None, None)

                pde.BVHTree = types.SimpleNamespace(FromBMesh=lambda _bm: _CubeBVH())
                fake_bm = types.SimpleNamespace(
                    verts=[types.SimpleNamespace(co=_Vec3((-1, -1, -1))), types.SimpleNamespace(co=_Vec3((1, 1, 1)))],
                    faces=[], from_mesh=lambda _m: None, normal_update=lambda: None, free=lambda: None,
                )
                pde.bmesh = types.SimpleNamespace(
                    new=lambda: fake_bm,
                    ops=types.SimpleNamespace(transform=lambda *a, **k: None, reverse_faces=lambda *a, **k: None),
                )

                # Camera at (0, -5, 0) looking along +Y
                cam_mw = np.eye(4, dtype=np.float64)
                cam_mw[:3, 3] = [0.0, -5.0, 0.0]
                cam_data = types.SimpleNamespace(
                    lens=50.0, sensor_width=36.0, angle_y=0.7,
                    view_frame=lambda scene=None: [
                        _Vec3((0.5, 1.0, 0.5)), _Vec3((0.5, 1.0, -0.5)),
                        _Vec3((-0.5, 1.0, -0.5)), _Vec3((-0.5, 1.0, 0.5)),
                    ],
                )
                cam = _FakeObj("MainCam", "CAMERA", cam_data)
                cam.matrix_world = _Mat4(cam_mw)

                deep_scene = _FakeScene("DeepScene", frame_start=1, frame_end=3)
                deep_scene.camera = cam
                deep_scene.objects.add(cube)
                deep_scene.objects.add(cam)

                rendered_frames = []
                def _fake_render(write_still=True, scene=None):
                    fp = Path(deep_scene.render.filepath)
                    fp.parent.mkdir(parents=True, exist_ok=True)
                    fp.write_bytes(b"EXR_STUB")
                    rendered_frames.append((deep_scene.frame_current, str(fp)))

                bpy.ops.render.render = _fake_render

                # Stub OpenEXR module so we verify the exact channels written to write_native_deep_exr!
                captured_exr = []
                fake_openexr = types.ModuleType("OpenEXR")
                fake_openexr.ZIPS_COMPRESSION = 1
                fake_openexr.deepscanline = 2

                class _FakeExrFile:
                    def __init__(self, header, channels):
                        self.header = header
                        self.channels = channels

                    def write(self, path):
                        Path(path).write_bytes(b"DEEP_EXR_STUB")
                        captured_exr.append((path, self.channels))

                fake_openexr.File = _FakeExrFile
                with patch.dict(sys.modules, {"OpenEXR": fake_openexr}):
                    res = pde.execute_deep_exr_exchange(deep_scene, {
                        "operation": "EXPORT_DEEP_AND_COMP",
                        "output_dir": str(out_dir),
                        "frame_start": 1, "frame_end": 3,
                        "width": 2, "height": 2, "depth_slices": 4,
                    }, [])

                # Rendered ALL 3 frames (not just frame 1!)
                self.assertEqual([f for f, _ in rendered_frames], [1, 2, 3])
                self.assertEqual(len(res["multilayer_exr_files"]), 3)
                self.assertEqual(len(res["deep_exr_files"]), 3)
                # written_files lists exact absolute paths for every file written
                # 3 npz + 3 deep exr + 3 beauty exr + 1 chan + 1 json = 11 files
                self.assertEqual(len(res["written_files"]), 11)
                for wf in res["written_files"]:
                    self.assertTrue(Path(wf).is_absolute(), wf)
                    self.assertTrue(Path(wf).is_file(), wf)

                # Verify real ZFront/ZBack thickness (~2.0m cube) and real BSDF color/alpha (not 0.85 or +0.01!)
                _p0, chs = captured_exr[0]
                zf = float(chs["Z"][0, 0][0])
                zb = float(chs["ZBack"][0, 0][0])
                a_v = float(chs["A"][0, 0][0])
                r_v = float(chs["R"][0, 0][0])
                g_v = float(chs["G"][0, 0][0])
                b_v = float(chs["B"][0, 0][0])
                self.assertGreater(zb - zf, 1.5, f"Expected real ~2m thickness, got zf={zf}, zb={zb}")
                self.assertAlmostEqual(a_v, 0.6, places=4)
                self.assertGreater(r_v, g_v * 2.5)
                self.assertGreater(r_v, b_v * 2.5)

    # ---- 11. P1-11 mograph_fields_ops.py ----
    def test_11_mograph_audio_wav_strip_and_stateful_delay_field(self):
        with StandIn(["mograph_fields_ops", "mograph_fields_gizmo", "action_budget",
                      "action_context", "v300_path_guard", "owned_paths", "refusal_codes"]) as mods:
            mfo = mods["mograph_fields_ops"]
            mfo.reset_delay_state()
            mfo._AUDIO_WAV_CACHE.clear()
            mfo.require_read_path = lambda p: Path(p)
            sys.modules["bpy"].path.abspath = lambda p: str(p)

            scene = _FakeScene("MoGraphScene", session_uid=777, frame_start=1, frame_end=48, fps=24)
            pts = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0]], dtype=np.float32)

            with tempfile.TemporaryDirectory() as tmp:
                wav_path = Path(tmp) / "beat.wav"
                sr = 16000
                # 0.0-0.5s: silence; 0.5-1.0s: loud 200Hz bass sine; 1.0-1.5s: loud 4000Hz high sine
                t_seg = np.arange(sr // 2, dtype=np.float32) / float(sr)
                sig = np.concatenate([
                    np.zeros(sr // 2, dtype=np.float32),
                    0.85 * np.sin(2.0 * math.pi * 200.0 * t_seg),
                    0.85 * np.sin(2.0 * math.pi * 4000.0 * t_seg),
                ])
                _write_test_wav(wav_path, sig, sr=sr)

                # 11a. Direct WAV audio_path evaluation at silent vs loud frames + band filtering
                meta_silent = {}
                w_sil = mfo.evaluate_field_stack(
                    pts, [{"name": "Audio1", "field_type": "AUDIO", "audio_path": str(wav_path)}],
                    frame=4, scene=scene, meta_out=meta_silent,
                )
                self.assertAlmostEqual(float(w_sil.max()), 0.0, places=4)
                self.assertEqual(meta_silent["audio_source"]["kind"], "WAV_FILE")
                self.assertIsNone(meta_silent["audio_source"]["warning"])

                meta_loud = {}
                w_loud = mfo.evaluate_field_stack(
                    pts, [{"name": "Audio1", "field_type": "AUDIO", "audio_path": str(wav_path)}],
                    frame=18, scene=scene, meta_out=meta_loud,
                )
                self.assertGreater(float(w_loud.min()), 0.7)

                # Band energy: HIGH band rejects 200Hz (frame 18) and passes 4000Hz (frame 30)
                w_hi_on_bass = mfo.evaluate_field_stack(
                    pts, [{"name": "HiBand", "field_type": "AUDIO", "audio_path": str(wav_path), "audio_band": "HIGH"}],
                    frame=18, scene=scene,
                )
                w_hi_on_treb = mfo.evaluate_field_stack(
                    pts, [{"name": "HiBand", "field_type": "AUDIO", "audio_path": str(wav_path), "audio_band": "HIGH"}],
                    frame=30, scene=scene,
                )
                self.assertLess(float(w_hi_on_bass.max()), 0.05)
                self.assertGreater(float(w_hi_on_treb.min()), 0.6)

                # 11b. Sequence Editor sound strip source
                strip = types.SimpleNamespace(
                    name="BeatStrip", type="SOUND", mute=False,
                    frame_start=1, frame_offset_start=0, frame_final_start=1, frame_final_end=48,
                    volume=1.0, sound=types.SimpleNamespace(filepath=str(wav_path)),
                )
                scene.sequence_editor = types.SimpleNamespace(strips_all=[strip])
                meta_strip = {}
                w_strip = mfo.evaluate_field_stack(
                    pts, [{"name": "SeqAudio", "field_type": "AUDIO"}],
                    frame=18, scene=scene, meta_out=meta_strip,
                )
                self.assertEqual(meta_strip["audio_source"]["kind"], "SEQUENCE_STRIP")
                self.assertEqual(meta_strip["audio_source"]["strip_name"], "BeatStrip")
                self.assertGreater(float(w_strip.min()), 0.7)

                # 11c. Missing audio source falls back cleanly to 0 with explicit warning (no fake sine!)
                scene.sequence_editor = None
                meta_none = {}
                w_none = mfo.evaluate_field_stack(
                    pts, [{"name": "EmptyAudio", "field_type": "AUDIO"}],
                    frame=18, scene=scene, meta_out=meta_none,
                )
                np.testing.assert_allclose(w_none, 0.0)
                self.assertEqual(meta_none["audio_source"]["kind"], "NONE")
                self.assertEqual(meta_none["audio_source"]["warning"], "no_audio_source_attached")
                self.assertIn("no_audio_source_attached", meta_none["warnings"])

            # 11d. Stateful DELAY field across frames (BLEND, EVEN, SPRING) + backward/reset behavior + key isolation
            for mode in ("BLEND", "EVEN", "SPRING"):
                mfo.reset_delay_state(scene)
                vals = []
                for f in range(1, 10):
                    # Step impulse: 0.0 on frame 1, 1.0 on frames 2..9
                    inp_val = 0.0 if f == 1 else 1.0
                    fields = [
                        {"name": "Driver", "field_type": "SPHERICAL", "center": [0, 0, 0], "outer_radius": 5.0, "strength": inp_val},
                        {"name": "Delay1", "field_type": "DELAY", "delay_mode": mode, "delay_spring": 0.65},
                    ]
                    w = mfo.evaluate_field_stack(pts, fields, frame=f, scene=scene, target_name="ObjA")
                    vals.append(float(w[0]))
                self.assertAlmostEqual(vals[0], 0.0, places=5, msg=mode)
                # Frame 2 lags strictly behind step input 1.0 and progresses over time!
                self.assertGreater(vals[1], 0.0, msg=mode)
                self.assertLess(vals[1], 1.0, msg=mode)
                self.assertGreater(vals[5], vals[1], msg=mode)

                # Idempotent re-evaluation on the same frame returns the exact same weight
                w_same = mfo.evaluate_field_stack(pts, fields, frame=9, scene=scene, target_name="ObjA")
                self.assertAlmostEqual(float(w_same[0]), vals[-1], places=6, msg=mode)

                # Backward jump resets state cleanly to instantaneous input
                w_back = mfo.evaluate_field_stack(
                    pts,
                    [
                        {"name": "Driver", "field_type": "SPHERICAL", "center": [0, 0, 0], "outer_radius": 5.0, "strength": 0.25},
                        {"name": "Delay1", "field_type": "DELAY", "delay_mode": mode, "delay_spring": 0.65},
                    ],
                    frame=4, scene=scene, target_name="ObjA",
                )
                self.assertAlmostEqual(float(w_back[0]), 0.25, places=5, msg=mode)

            # Target isolation: ObjB has independent delay state from ObjA
            mfo.reset_delay_state(scene)
            f_one = [{"name": "D", "field_type": "DELAY", "delay_mode": "BLEND", "delay_spring": 0.7, "input_weight": 1.0}]
            f_zero = [{"name": "D", "field_type": "DELAY", "delay_mode": "BLEND", "delay_spring": 0.7, "input_weight": 0.0}]
            mfo.evaluate_field_stack(pts, f_zero, frame=1, scene=scene, target_name="ObjA")
            mfo.evaluate_field_stack(pts, f_one, frame=1, scene=scene, target_name="ObjB")
            w_a2 = mfo.evaluate_field_stack(pts, f_one, frame=2, scene=scene, target_name="ObjA")
            w_b2 = mfo.evaluate_field_stack(pts, f_one, frame=2, scene=scene, target_name="ObjB")
            self.assertLess(float(w_a2[0]), 0.5)
            self.assertAlmostEqual(float(w_b2[0]), 1.0, places=5)


if __name__ == "__main__":
    unittest.main()
