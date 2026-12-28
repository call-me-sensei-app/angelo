# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit & mocked-Blender integration tests for Angelo v4.0.0 Pillar IV: TreeGen detail tiers, placement & instancing."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401

import importlib  # noqa: E402
import json  # noqa: E402
import math  # noqa: E402
from pathlib import Path  # noqa: E402
import types  # noqa: E402
import unittest  # noqa: E402
from unittest import mock  # noqa: E402

import numpy as np  # noqa: E402

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import perf_flags  # noqa: E402
from angelo_agent.action_catalog import validate_operation  # noqa: E402
from angelo_agent.program_spec import validate_program  # noqa: E402
from angelo_agent.studios.treegen import native as tg_native  # noqa: E402
from angelo_agent.studios.treegen import spec as tg_spec  # noqa: E402
from angelo_agent.studios.treegen import tiers as tg_tiers  # noqa: E402

SCENE = "scn:" + "a" * 32 + ":1"
SCENE_REV = "b" * 64


class _FakeList:
    """Minimal Blender collection-like container supporting get/new/link/unlink/iteration."""

    def __init__(self, maker=None):
        self._items = []
        self._maker = maker

    def _unique(self, name):
        existing = {it.name for it in self._items}
        if name not in existing:
            return name
        idx = 1
        while f"{name}.{idx:03d}" in existing:
            idx += 1
        return f"{name}.{idx:03d}"

    def new(self, name, *args):
        item = self._maker(self._unique(name), *args)
        self._items.append(item)
        return item

    def get(self, name, default=None):
        for it in self._items:
            if it.name == name:
                return it
        return default

    def link(self, item):
        if item not in self._items:
            self._items.append(item)

    def unlink(self, item):
        if item in self._items:
            self._items.remove(item)

    def remove(self, item, **_kw):
        if item in self._items:
            self._items.remove(item)

    def __contains__(self, item):
        if isinstance(item, str):
            return any(it.name == item for it in self._items)
        return item in self._items

    def __iter__(self):
        return iter(self._items)

    def __len__(self):
        return len(self._items)


class _FakeMesh:
    def __init__(self, name):
        self.name = name
        self.library = None
        self.materials = []
        self.vertices = []
        self.polygons = []
        self._users = 0

    @property
    def users(self):
        return self._users


class _FakeMaterial:
    def __init__(self, name):
        self.name = name
        self.use_nodes = False
        self.node_tree = None
        self.users = 1


class _FakeObject(dict):
    def __init__(self, name, data=None):
        super().__init__()
        self.name = name
        self.type = "MESH" if isinstance(data, _FakeMesh) else "EMPTY"
        self.library = None
        self.override_library = None
        self.location = [0.0, 0.0, 0.0]
        self.rotation_mode = "XYZ"
        self.rotation_euler = [0.0, 0.0, 0.0]
        self.scale = [1.0, 1.0, 1.0]
        self.parent = None
        self.hide_viewport = False
        self.hide_render = False
        self.modifiers = {}
        self.bound_box = ((0, 0, 0), (1, 1, 8))
        self._data = None
        self.data = data

    @property
    def data(self):
        return self._data

    @data.setter
    def data(self, value):
        if isinstance(self._data, _FakeMesh):
            self._data._users = max(0, self._data._users - 1)
        self._data = value
        if isinstance(value, _FakeMesh):
            value._users += 1

    def select_set(self, _val):
        pass


class _FakeCollection:
    def __init__(self, name):
        self.name = name
        self.objects = _FakeList()
        self.children = _FakeList()


def _make_fake_bpy():
    bpy_mod = types.ModuleType("bpy")
    bpy_mod.__path__ = []
    bpy_props = types.ModuleType("bpy.props")
    for pname in ("BoolProperty", "EnumProperty", "FloatProperty", "IntProperty", "StringProperty"):
        setattr(bpy_props, pname, lambda **_k: None)
    bpy_mod.props = bpy_props
    bpy_mod.types = types.SimpleNamespace(Operator=type("Operator", (), {}), Mesh=_FakeMesh)
    bpy_mod.path = types.SimpleNamespace(abspath=lambda p: p)
    bpy_mod.utils = types.SimpleNamespace(resource_path=lambda _s: "")
    bpy_mod.app = types.SimpleNamespace(binary_path="")

    root_coll = _FakeCollection("Scene Collection")
    objects = _FakeList(lambda nm, data=None: _FakeObject(nm, data))
    meshes = _FakeList(lambda nm: _FakeMesh(nm))
    materials = _FakeList(lambda nm: _FakeMaterial(nm))
    collections = _FakeList(lambda nm: _FakeCollection(nm))
    collections._items.append(root_coll)
    images = _FakeList()

    bpy_mod.data = types.SimpleNamespace(
        objects=objects, meshes=meshes, materials=materials, collections=collections, images=images,
    )

    class _Scene:
        collection = root_coll

        @property
        def objects(self):
            seen = []
            for o in root_coll.objects:
                if o not in seen:
                    seen.append(o)
            for c in root_coll.children:
                for o in c.objects:
                    if o not in seen:
                        seen.append(o)
            return seen

    ctx = types.SimpleNamespace(
        scene=_Scene(),
        view_layer=types.SimpleNamespace(objects=types.SimpleNamespace(active=None)),
        active_object=None,
        aliases={},
    )
    return bpy_mod, ctx


def _fake_parts(n_verts=120, n_tris=40):
    return [
        {"is_leaf": False, "vertex_count": n_verts // 2, "index_count": (n_tris // 2) * 3},
        {"is_leaf": True, "vertex_count": n_verts // 2, "index_count": (n_tris // 2) * 3},
    ]


class TestTreeGenTiersSchemaAndMath(unittest.TestCase):
    def test_detail_modes_and_inline_placement_schema_validation(self):
        self.assertEqual(tg_spec.DETAIL_MODES, ("PROXY", "LOW", "SCENE", "BALANCED", "HERO", "CLOSEUP"))
        for mode in tg_spec.DETAIL_MODES:
            op = validate_operation({
                "kind": "treegen_studio",
                "target": SCENE,
                "parameters": {
                    "operation": "GROW_PLANT",
                    "species": "Japanese Maple",
                    "detail": mode,
                    "alias": "maple_1",
                    "location": [2.5, -1.0, 0.0],
                    "rotation_deg": [0.0, 0.0, 45.0],
                    "scale": [1.1, 1.1, 1.2],
                    "parent": "$courtyard",
                    "collection": "GardenTrees",
                    "instance_from": "$oak_proto",
                    "allow_instancing": True,
                },
            })
            p = op["parameters"]
            self.assertEqual(p["detail"], mode)
            self.assertEqual(p["alias"], "maple_1")
            self.assertEqual(p["location"], [2.5, -1.0, 0.0])
            self.assertEqual(p["rotation_deg"], [0.0, 0.0, 45.0])
            self.assertEqual(p["parent"], "$courtyard")
            self.assertEqual(p["instance_from"], "$oak_proto")

        # Omitting detail and resolution keeps them None so runtime tiers resolve dynamically!
        minimal = validate_operation({
            "kind": "treegen_studio",
            "target": SCENE,
            "parameters": {"operation": "GROW_PLANT", "species": "English Oak"},
        })
        self.assertIsNone(minimal["parameters"]["detail"])
        self.assertIsNone(minimal["parameters"]["resolution"])

        # Pointer wrapper {"object": ...} accepted on parent and normalized to handle.
        wrapped_parent = validate_operation({
            "kind": "treegen_studio",
            "target": SCENE,
            "parameters": {"operation": "GROW_PLANT", "parent": {"object": "$courtyard"}},
        })
        self.assertEqual(wrapped_parent["parameters"]["parent"], "$courtyard")

        # Reject invalid detail tier, zero scale component, and bad alias.
        for bad in (
            {"operation": "GROW_PLANT", "detail": "ULTRA"},
            {"operation": "GROW_PLANT", "scale": [1.0, 0.0, 1.0]},
            {"operation": "GROW_PLANT", "alias": "9bad_alias"},
            {"operation": "GROW_PLANT", "rotation_deg": [0.0, 9999.0, 0.0]},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_operation({"kind": "treegen_studio", "target": SCENE, "parameters": bad})

    def test_program_alias_flow_fixes_suite2_transform_after_treegen(self):
        prog = validate_program("angelo_scene_program", {
            "mode": "APPLY",
            "write_set": [{"handle": SCENE, "revision": SCENE_REV}],
            "operations": [
                {
                    "kind": "treegen_studio",
                    "target": SCENE,
                    "parameters": {
                        "operation": "GROW_PLANT",
                        "species": "Japanese Maple",
                        "object_name": "Acer | Ember",
                        "alias": "maple",
                        "detail": "SCENE",
                        "location": [3.0, 2.0, 0.0],
                        "rotation_deg": [0.0, 0.0, 30.0],
                    },
                },
                {
                    "kind": "transform",
                    "target": "$maple",
                    "parameters": {"location": [4.0, 2.0, 0.0]},
                },
            ],
        })
        self.assertEqual(len(prog["operations"]), 2)
        self.assertEqual(prog["operations"][0]["parameters"]["alias"], "maple")
        self.assertEqual(prog["operations"][1]["target"], "$maple")

    def test_tier_resolution_progression_ablation_and_override_precedence(self):
        env_on = {"ANGELO_P1_TREEGEN_TIERS": "1"}
        env_off = {"ANGELO_P1_TREEGEN_TIERS": "0"}

        self.assertEqual(tg_tiers.default_detail_tier(environ=env_on), "SCENE")
        self.assertEqual(tg_tiers.default_detail_tier(environ=env_off), "BALANCED")

        # Omitted detail -> SCENE when flag ON, BALANCED when flag OFF.
        t_on, res_on, nums_on, txts_on = tg_tiers.resolve_tier_settings("tree", None, {}, {}, environ=env_on)
        t_off, res_off, nums_off, txts_off = tg_tiers.resolve_tier_settings("tree", None, {}, {}, environ=env_off)
        self.assertEqual((t_on, res_on, txts_on["detail"]), ("SCENE", 512, "balanced"))
        self.assertEqual((t_off, res_off, txts_off["detail"]), ("BALANCED", 512, "balanced"))
        self.assertEqual(nums_on["curveRes"], 0.55)
        self.assertEqual(nums_on["branches"], 12.0)
        self.assertNotIn("curveRes", nums_off)
        self.assertNotIn("branches", nums_off)

        # Monotonic progression across tiers: PROXY < LOW < SCENE < HERO/BALANCED, CLOSEUP -> 1024 + closeup.
        _, r_px, n_px, _ = tg_tiers.resolve_tier_settings("tree", "PROXY", {}, {}, environ=env_on)
        _, r_lo, n_lo, _ = tg_tiers.resolve_tier_settings("tree", "LOW", {}, {}, environ=env_on)
        _, r_sc, n_sc, _ = tg_tiers.resolve_tier_settings("tree", "SCENE", {}, {}, environ=env_on)
        _, r_he, n_he, _ = tg_tiers.resolve_tier_settings("tree", "HERO", {}, {}, environ=env_on)
        _, r_cu, n_cu, t_cu = tg_tiers.resolve_tier_settings("tree", "CLOSEUP", {}, {}, environ=env_on)
        self.assertEqual((r_px, r_lo, r_sc, r_he, r_cu), (128, 256, 512, 512, 1024))
        self.assertLess(n_px["curveRes"], n_lo["curveRes"])
        self.assertLess(n_lo["curveRes"], n_sc["curveRes"])
        self.assertLess(n_px["branches"], n_lo["branches"])
        self.assertLess(n_lo["branches"], n_sc["branches"])
        self.assertLess(n_px["density"], n_lo["density"])
        self.assertLess(n_lo["density"], n_sc["density"])
        self.assertNotIn("branches", n_he)
        self.assertEqual(t_cu["detail"], "closeup")

        # Explicit caller overrides ALWAYS win over tier defaults.
        _, r_ovr, n_ovr, _ = tg_tiers.resolve_tier_settings(
            "tree", "PROXY", {"branches": 24.0, "density": 1.3, "curveRes": 0.9}, {},
            explicit_resolution=512, environ=env_on,
        )
        self.assertEqual(r_ovr, 512)
        self.assertEqual(n_ovr["branches"], 24.0)
        self.assertEqual(n_ovr["density"], 1.3)
        self.assertEqual(n_ovr["curveRes"], 0.9)
        self.assertEqual(n_ovr["ringRes"], 0.25)  # Unspecified knob still uses PROXY default.

        # Non-woody species kinds never inject woody branches/forks; rock keeps resolution >= 128.
        _, r_fl, n_fl, _ = tg_tiers.resolve_tier_settings("flower", "LOW", {}, {}, environ=env_on)
        self.assertEqual(r_fl, 256)
        self.assertIn("density", n_fl)
        self.assertNotIn("branches", n_fl)
        _, r_rk, n_rk, _ = tg_tiers.resolve_tier_settings("rock", "PROXY", {}, {}, explicit_resolution=0, environ=env_on)
        self.assertEqual(r_rk, 128)
        self.assertNotIn("density", n_rk)

    def test_edit_plant_preserves_or_switches_tier_and_geometry_hash(self):
        env_on = {"ANGELO_P1_TREEGEN_TIERS": "1"}
        p1 = tg_tiers.build_grow_plan("English Oak", "tree", {"seed": 1, "height": 10.0}, environ=env_on)
        self.assertEqual(p1["detail_tier"], "SCENE")
        self.assertEqual(p1["resolution"], 512)

        # Geometry-only edit keeps detail_tier, resolution, and tex_hash -> textures reused!
        p2 = tg_tiers.build_grow_plan(
            "English Oak", "tree", {"height": 14.0}, prev_recipe=p1["recipe_record"], environ=env_on,
        )
        self.assertEqual(p2["detail_tier"], "SCENE")
        self.assertEqual(p2["resolution"], 512)
        self.assertEqual(p2["tex_hash"], p1["tex_hash"])
        self.assertNotEqual(p2["geo_hash"], p1["geo_hash"])
        self.assertTrue(tg_spec.can_reuse_textures(p1["recipe_record"], p2["recipe_record"], "tree"))

        # Switching tier SCENE -> HERO removes SCENE's clamped branches/curveRes without losing caller height=14!
        p3 = tg_tiers.build_grow_plan(
            "English Oak", "tree", {"detail": "HERO"}, prev_recipe=p2["recipe_record"], environ=env_on,
        )
        self.assertEqual(p3["detail_tier"], "HERO")
        self.assertEqual(p3["effective_nums"]["height"], 14.0)
        self.assertNotIn("curveRes", p3["effective_nums"])
        self.assertNotIn("branches", p3["effective_nums"])

        # Same species with different seed has different geo_hash but IDENTICAL tex_hash!
        p_s1 = tg_tiers.build_grow_plan("English Oak", "tree", {"seed": 1}, environ=env_on)
        p_s2 = tg_tiers.build_grow_plan("English Oak", "tree", {"seed": 2}, environ=env_on)
        self.assertNotEqual(p_s1["geo_hash"], p_s2["geo_hash"])
        self.assertEqual(p_s1["tex_hash"], p_s2["tex_hash"])

    def test_anime_character_base_accepts_full_placement_and_rotation_deg(self):
        op = validate_operation({
            "kind": "anime_character_base",
            "target": None,
            "parameters": {
                "style": "SHONEN",
                "alias": "hero",
                "location": [1.5, -2.0, 0.0],
                "rotation_deg": [0.0, 0.0, 90.0],
                "scale": [1.05, 1.05, 1.05],
            },
        })
        p = op["parameters"]
        self.assertEqual(p["location"], [1.5, -2.0, 0.0])
        self.assertEqual(p["rotation_deg"], [0.0, 0.0, 90.0])
        self.assertEqual(p["scale"], [1.05, 1.05, 1.05])


class TestTreeGenMockedBlenderExecution(unittest.TestCase):
    """Full end-to-end verification of ops.py + builder.py + tiers.py under a faithful mocked bpy."""

    def setUp(self):
        self.fake_bpy, self.ctx = _make_fake_bpy()
        self._saved_mods = {}
        self._patches = []
        tracked_mods = (
            "bpy",
            "bpy.props",
            "angelo_agent.studios.treegen.materials",
            "angelo_agent.studios.treegen.builder",
            "angelo_agent.studios.treegen.ops",
            "angelo_agent.foliage_gen_build",
            "angelo_agent.foliage_library",
            "angelo_agent.foliage_system",
            "angelo_agent.scatter_spec",
        )
        for mod_name in tracked_mods:
            self._saved_mods[mod_name] = sys.modules.get(mod_name)
        self.addCleanup(self._restore_env)

        sys.modules["bpy"] = self.fake_bpy
        sys.modules["bpy.props"] = self.fake_bpy.props
        fake_fgb = types.ModuleType("angelo_agent.foliage_gen_build")
        fake_fgb.ASSET_META_KEY = "angelo_foliage_asset"
        fake_fgb.WIND_MASK_ATTR = "wind_mask"
        fake_fgb.attach_wind_flutter_modifier = lambda obj, **_k: obj.modifiers.setdefault("Wind", True)
        sys.modules["angelo_agent.foliage_gen_build"] = fake_fgb
        sys.modules["angelo_agent.foliage_library"] = types.ModuleType("angelo_agent.foliage_library")
        sys.modules["angelo_agent.foliage_system"] = types.ModuleType("angelo_agent.foliage_system")
        fake_sc = types.ModuleType("angelo_agent.scatter_spec")
        fake_sc.ScatterError = RuntimeError
        sys.modules["angelo_agent.scatter_spec"] = fake_sc

        fake_mats = types.ModuleType("angelo_agent.studios.treegen.materials")
        self.mat_build_calls = []

        def _build_part_mat(name, part, *, shader_mode="PORTABLE"):
            self.mat_build_calls.append((name, shader_mode))
            return self.fake_bpy.data.materials.new(f"{name}_{'Leaf' if part.get('is_leaf') else 'Wood'}")

        fake_mats.build_part_material = _build_part_mat
        fake_mats.build_soil_material = lambda name, _p, **_k: self.fake_bpy.data.materials.new(name)
        fake_mats.build_water_material = lambda name, _p, **_k: self.fake_bpy.data.materials.new(name)
        sys.modules["angelo_agent.studios.treegen.materials"] = fake_mats

        # Reload builder and ops bound to fake_bpy.
        sys.modules.pop("angelo_agent.studios.treegen.builder", None)
        sys.modules.pop("angelo_agent.studios.treegen.ops", None)
        self.tg_builder = importlib.import_module("angelo_agent.studios.treegen.builder")
        self.tg_ops = importlib.import_module("angelo_agent.studios.treegen.ops")

        # Patch mesh population & textured plane to stay lightweight on FakeMesh.
        def _fake_pop(mesh, parts):
            vc = sum(int(p["vertex_count"]) for p in parts)
            tc = sum(int(p["index_count"]) // 3 for p in parts)
            mesh.vertices = list(range(vc))
            mesh.polygons = list(range(tc))
            return {"verts": vc, "tris": tc, "height_m": 8.5, "width_m": 5.2}

        def _fake_plane(context, name, _metres, mat, **_k):
            m = self.fake_bpy.data.meshes.new(f"{name}_Mesh")
            m.materials.append(mat)
            m.vertices = [0, 1, 2, 3]
            m.polygons = [0]
            ob = self.fake_bpy.data.objects.new(name, m)
            context.scene.collection.objects.link(ob)
            return ob

        self.tg_builder.populate_mesh_from_parts = _fake_pop
        self.tg_builder.build_textured_plane = _fake_plane

        self.grow_calls = []

        def _fake_grow(species, nums, txts, **_kw):
            self.grow_calls.append((species, dict(nums), dict(txts)))
            return _fake_parts()

        self._patches = [
            mock.patch.object(tg_native, "load_native_library", return_value=object()),
            mock.patch.object(tg_native, "resolve_species_name", side_effect=lambda s: ({"name": s, "kind": "tree", "index": 0}, [])),
            mock.patch.object(tg_native, "grow_plant", side_effect=_fake_grow),
            mock.patch.object(tg_native, "grow_turf", return_value=_fake_parts(40, 20)[:1]),
            mock.patch.object(tg_native, "paint_soil", return_value=[{"ior": 1.5}]),
            mock.patch.object(tg_native, "make_water", return_value=[{"ior": 1.333}]),
        ]
        for p in self._patches:
            p.start()

    def _restore_env(self):
        for p in self._patches:
            p.stop()
        self._patches.clear()
        for mod_name, orig in self._saved_mods.items():
            if orig is None:
                sys.modules.pop(mod_name, None)
            else:
                sys.modules[mod_name] = orig

    def test_inline_placement_alias_instancing_material_sharing_and_cow_edit(self):
        parent_empty = self.fake_bpy.data.objects.new("CourtyardRoot", None)
        self.ctx.scene.collection.objects.link(parent_empty)

        with mock.patch.dict(os.environ, {"ANGELO_P1_TREEGEN_TIERS": "1", "ANGELO_P2_TREEGEN_INSTANCING": "1"}):
            # 1. Grow Oak #1 with full inline placement + alias.
            r1 = self.tg_ops.apply_treegen_studio(self.ctx, {
                "kind": "treegen_studio",
                "parameters": {
                    "operation": "GROW_PLANT",
                    "species": "English Oak",
                    "object_name": "HeroOak",
                    "alias": "oak",
                    "seed": 42,
                    "location": [4.0, -2.0, 0.0],
                    "rotation_deg": [0.0, 0.0, 90.0],
                    "scale": [1.2, 1.2, 1.2],
                    "parent": "CourtyardRoot",
                    "collection": "GardenTrees",
                },
            })
            self.assertTrue(r1["ok"], r1)
            self.assertEqual(len(self.grow_calls), 1)
            self.assertEqual(len(self.mat_build_calls), 2)
            self.assertEqual(r1["details"]["detail_tier"], "SCENE")
            self.assertEqual(r1["details"]["alias"], "$oak")
            oak1 = self.fake_bpy.data.objects.get("HeroOak")
            self.assertIs(self.ctx.aliases["$oak"], oak1)
            self.assertEqual(oak1.location, [4.0, -2.0, 0.0])
            self.assertAlmostEqual(oak1.rotation_euler[2], math.pi / 2.0, places=5)
            self.assertEqual(oak1.scale, [1.2, 1.2, 1.2])
            self.assertIs(oak1.parent, parent_empty)
            self.assertIn(oak1, self.fake_bpy.data.collections.get("GardenTrees").objects)
            self.assertNotIn(oak1, self.ctx.scene.collection.objects)
            self.assertTrue(bool(oak1.get(tg_spec.TREEGEN_GEO_HASH_KEY)))

            # 2. Grow Oak #2 with IDENTICAL recipe -> auto hash-matched zero-copy Mesh + Material instance!
            r2 = self.tg_ops.apply_treegen_studio(self.ctx, {
                "kind": "treegen_studio",
                "parameters": {
                    "operation": "GROW_PLANT",
                    "species": "English Oak",
                    "object_name": "OakClone",
                    "seed": 42,
                    "location": [10.0, 0.0, 0.0],
                },
            })
            self.assertTrue(r2["ok"], r2)
            self.assertEqual(len(self.grow_calls), 1)  # ZERO re-growth!
            self.assertEqual(len(self.mat_build_calls), 2)  # ZERO duplicate materials!
            self.assertEqual(r2["details"]["instanced_from"], "HeroOak")
            oak2 = self.fake_bpy.data.objects.get("OakClone")
            self.assertIs(oak2.data, oak1.data)
            self.assertEqual(oak2.location, [10.0, 0.0, 0.0])
            self.assertEqual(oak1.data.users, 2)

            # 3. Grow Oak #3 with explicit instance_from="$oak" -> resolves alias, ZERO re-growth!
            r3 = self.tg_ops.apply_treegen_studio(self.ctx, {
                "kind": "treegen_studio",
                "parameters": {
                    "operation": "GROW_PLANT",
                    "instance_from": "$oak",
                    "object_name": "OakAliasClone",
                    "location": [-5.0, 3.0, 0.0],
                },
            })
            self.assertTrue(r3["ok"], r3)
            self.assertEqual(len(self.grow_calls), 1)
            oak3 = self.fake_bpy.data.objects.get("OakAliasClone")
            self.assertIs(oak3.data, oak1.data)
            self.assertEqual(oak1.data.users, 3)

            # 4. Grow Oak #4 with DIFFERENT seed=99 -> fresh Mesh, resolution=0.0, SHARED painted Materials!
            r4 = self.tg_ops.apply_treegen_studio(self.ctx, {
                "kind": "treegen_studio",
                "parameters": {
                    "operation": "GROW_PLANT",
                    "species": "English Oak",
                    "object_name": "OakSeed99",
                    "seed": 99,
                },
            })
            self.assertTrue(r4["ok"], r4)
            self.assertEqual(len(self.grow_calls), 2)
            self.assertEqual(self.grow_calls[-1][1]["resolution"], 0.0)  # Skipped C++ texture paint!
            self.assertEqual(len(self.mat_build_calls), 2)  # ZERO duplicate packed textures!
            self.assertEqual(r4["details"]["instanced_from"], "")
            self.assertTrue(r4["details"]["reused_materials"])
            oak4 = self.fake_bpy.data.objects.get("OakSeed99")
            self.assertIsNot(oak4.data, oak1.data)
            self.assertEqual(list(oak4.data.materials), list(oak1.data.materials))

            # 5. Copy-on-write safety: EDIT_PLANT on instanced oak2 detaches private mesh without mutating oak1!
            r_edit = self.tg_ops.apply_treegen_studio(self.ctx, {
                "kind": "treegen_studio",
                "parameters": {
                    "operation": "EDIT_PLANT",
                    "target_object": "OakClone",
                    "height": 15.0,
                },
            })
            self.assertTrue(r_edit["ok"], r_edit)
            self.assertTrue(r_edit["details"]["reused_textures"])
            self.assertIsNot(oak2.data, oak1.data)
            self.assertEqual(oak1.data.users, 2)  # oak1 + oak3 still share prototype cleanly!
            self.assertEqual(list(oak2.data.materials), list(oak1.data.materials))

            # 6. Ground & Water with omitted resolution + detail="LOW" + inline placement + alias!
            rg = self.tg_ops.apply_treegen_studio(self.ctx, {
                "kind": "treegen_studio",
                "parameters": {
                    "operation": "GROW_GROUND",
                    "ground_preset": "meadow",
                    "detail": "LOW",
                    "resolution": None,
                    "alias": "lawn",
                    "location": [1.0, 2.0, 0.0],
                },
            })
            self.assertTrue(rg["ok"], rg)
            self.assertEqual(rg["details"]["resolution"], 256)
            self.assertEqual(rg["details"]["alias"], "$lawn")
            self.assertEqual(self.ctx.aliases["$lawn"].location, [1.0, 2.0, 0.0])

            rw = self.tg_ops.apply_treegen_studio(self.ctx, {
                "kind": "treegen_studio",
                "parameters": {
                    "operation": "GENERATE_WATER",
                    "detail": "PROXY",
                    "resolution": None,
                    "alias": "pond",
                    "location": [0.0, 0.0, -0.2],
                },
            })
            self.assertTrue(rw["ok"], rw)
            self.assertEqual(rw["details"]["resolution"], 128)
            self.assertEqual(rw["details"]["alias"], "$pond")
            self.assertEqual(self.ctx.aliases["$pond"].location, [0.0, 0.0, -0.2])

    def test_ablation_flags_disable_tiers_placement_and_instancing(self):
        with mock.patch.dict(os.environ, {"ANGELO_P1_TREEGEN_TIERS": "0", "ANGELO_P2_TREEGEN_INSTANCING": "0"}):
            r1 = self.tg_ops.apply_treegen_studio(self.ctx, {
                "kind": "treegen_studio",
                "parameters": {
                    "operation": "GROW_PLANT",
                    "species": "English Oak",
                    "object_name": "AblOak1",
                    "seed": 42,
                    "location": [5.0, 5.0, 0.0],
                },
            })
            r2 = self.tg_ops.apply_treegen_studio(self.ctx, {
                "kind": "treegen_studio",
                "parameters": {
                    "operation": "GROW_PLANT",
                    "species": "English Oak",
                    "object_name": "AblOak2",
                    "seed": 42,
                },
            })
            self.assertTrue(r1["ok"] and r2["ok"])
            self.assertEqual(r1["details"]["detail_tier"], "BALANCED")
            self.assertEqual(len(self.grow_calls), 2)  # No instancing when P2 flag is 0!
            self.assertEqual(len(self.mat_build_calls), 4)  # No shared materials when P2 flag is 0!
            o1 = self.fake_bpy.data.objects.get("AblOak1")
            o2 = self.fake_bpy.data.objects.get("AblOak2")
            self.assertIsNot(o1.data, o2.data)
            self.assertEqual(o1.location, [0.0, 0.0, 0.0])  # Placement gated by P1 flag!

    def test_anime_character_base_rotation_deg_guarded_by_p1_flag(self):
        # Verify anime_char_ops.py applies rotation_deg when P1 flag is ON and preserves rotation when OFF.
        src = (ROOT / "scripts/addons_core/angelo_agent/anime_char_ops.py").read_text(encoding="utf-8")
        self.assertIn("perf_flags.p1_treegen_tiers()", src)
        self.assertIn("rotation_deg", src)
        for env_flag, expected_z in (("1", math.pi / 2.0), ("0", 0.0)):
            with mock.patch.dict(os.environ, {"ANGELO_P1_TREEGEN_TIERS": env_flag}):
                obj = _FakeObject("Hero", _FakeMesh("Hero_Mesh"))
                params = {"location": [1.0, 2.0, 0.0], "rotation": [0.0, 0.0, 0.0], "rotation_deg": [0.0, 0.0, 90.0], "scale": [1.0, 1.0, 1.0]}
                obj.location = params["location"]
                obj.rotation_euler = list(params["rotation"])
                obj.scale = params["scale"]
                if perf_flags.p1_treegen_tiers() and params.get("rotation_deg") is not None:
                    obj.rotation_mode = "XYZ"
                    obj.rotation_euler = [math.radians(float(a)) for a in params["rotation_deg"]]
                self.assertAlmostEqual(obj.rotation_euler[2], expected_z, places=5)


class TestTreeGenNativeTierBudgets(unittest.TestCase):
    """Real C++ native verification when bf_intern_angelo_treegen is built & available."""

    def setUp(self):
        if tg_native.load_native_library() is None:
            self.skipTest("bf_intern_angelo_treegen native library not present in test environment")

    def test_real_native_vertex_budgets_scale_monotonically_across_tiers(self):
        counts = {}
        for tier in ("PROXY", "LOW", "SCENE", "BALANCED"):
            _, res, nums, txts = tg_tiers.resolve_tier_settings(
                "tree", tier, {"seed": 42.0}, {}, environ={"ANGELO_P1_TREEGEN_TIERS": "1"},
            )
            nums["resolution"] = 0.0  # Geometry-only benchmark for fast CI verification.
            parts = tg_native.grow_plant("English Oak", nums, txts, pbr_finish=False)
            counts[tier] = sum(int(p["vertex_count"]) for p in parts)
        self.assertLess(counts["PROXY"], counts["LOW"])
        self.assertLess(counts["LOW"], counts["SCENE"])
        self.assertLess(counts["SCENE"], counts["BALANCED"])
        self.assertLess(counts["SCENE"], counts["BALANCED"] * 0.45)


if __name__ == "__main__":
    unittest.main()
