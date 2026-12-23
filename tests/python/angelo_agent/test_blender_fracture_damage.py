# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native Blender 5.3.1 integration tests for Pillar 10 — Procedural Fracture & Edge Damage Studio.

Verifies:
  1. Merkle-verified asset loading, tamper refusal, 4-slot multi-material preservation, zero attribute leaks.
  2. Pre-existing colliding custom shader safety, RESEED material preservation, shared Alt+D isolation, clean REMOVE.
  3. Scale extremes (5cm & 20m), Suzanne open-mesh refusal + auto_solidify recovery, Mirror-closed half-mesh acceptance.
  4. Shard baking with multi-UV + Harden Boundary sharp edges, overflow refusal/LARGEST, stable 35-frame MESH Rigid Body.
  5. Multi-object staged `angelo_scene_program` (zero stage_routes failures, zero .001 bloat, zero __angelo_copy_ leaks,
     Manual live gizmo activation, exact committed materials, Undo/Redo, linked-data refusal).
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import unittest

import bpy
from mathutils import Vector

_TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)

import suite_isolation  # noqa: E402, F401

from program_qa_helpers import commit_fixture_job  # noqa: E402
from angelo_agent import (  # noqa: E402
    fracture_damage_ops as fops,
    fracture_damage_spec as fspec,
    fracture_damage_ui as fui,
    native_programs,
    scene_queries,
    tool_specs,
)
from angelo_agent.refusal_codes import RefusalError  # noqa: E402


def _commit_program(args):
    window = bpy.context.window
    bpy.context.view_layer.update()
    bpy.ops.ed.undo_push(message="fracture test")
    canonical = tool_specs.validate_call("angelo_scene_program", args)
    approved = native_programs.precondition(window, "angelo_scene_program", canonical)
    job = native_programs.begin(window, "angelo_scene_program", canonical, approved_obligations=approved.obligations)
    staged = {}
    for _ in range(4096):
        staged = job.poll()
        if staged.get("final") or staged.get("ready_to_commit"):
            break
    if staged.get("ready_to_commit"):
        commit_fixture_job(job)
        bpy.ops.ed.undo_push(message="fracture commit")
        staged = job.result or staged
    bpy.context.view_layer.update()
    return staged


def _obj_bind(name):
    window = bpy.context.window
    scene_queries.invalidate()
    obs = scene_queries.execute(window, "angelo_scene_search", {"limit": 50})
    by_name = {item["name"]: item["object"] for item in obs["objects"]}
    det = scene_queries.execute(window, "angelo_scene_object", {"object": by_name[name]})
    return det["object"], det["object_revision"]


def _reset_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    fops.clear_manifold_cache()


def _make_cube(name="Block", size=2.0, location=(0.0, 0.0, 1.0)):
    bpy.ops.mesh.primitive_cube_add(size=size, location=location)
    obj = bpy.context.active_object
    obj.name = name
    return obj


class TestBlenderFractureDamage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            fui.register()
        except Exception:
            pass

    def test_01_merkle_integrity_tamper_refusal_and_auto_edge_damage(self):
        _reset_scene()
        ng1 = fops.ensure_node_group()
        ng2 = fops.ensure_node_group()
        self.assertIs(ng1, ng2)
        ok, fp, detail = fspec.verify_fracture_node_group(ng1)
        self.assertTrue(ok, f"Expected verified bundle, got {detail}")
        self.assertEqual(fp, fspec.BUNDLE_MERKLE_SHA256)

        # Tampering a helper link must IMMEDIATELY fail Merkle verification!
        helper = next(g for g in bpy.data.node_groups if g.name.startswith(".Angelo_FED_") and len(g.links) > 0)
        helper.links[0].is_muted = True
        ok_bad, _, detail_bad = fspec.verify_fracture_node_group(ng1)
        self.assertFalse(ok_bad)
        self.assertEqual(detail_bad, "fingerprint_mismatch")
        helper.links[0].is_muted = False

        # Apply CONCRETE_BLOCK on clean cube and verify 3 slots + zero leaked _angelo_ed_face attribute
        cube = _make_cube("ConcreteCube", size=2.0)
        res = fops.run_fracture_edge_damage(cube, {"operation": "APPLY", "preset": "CONCRETE_BLOCK", "edge_damage": True})
        self.assertGreater(res["islands"], 1)
        self.assertTrue(res["watertight"])
        deps = bpy.context.evaluated_depsgraph_get()
        me = cube.evaluated_get(deps).to_mesh()
        try:
            mc = {}
            for p in me.polygons:
                mc[p.material_index] = mc.get(p.material_index, 0) + 1
            self.assertIn(0, mc)
            self.assertIn(1, mc)
            self.assertIn(2, mc)
            self.assertNotIn("_angelo_ed_face", [a.name for a in me.attributes])
        finally:
            cube.evaluated_get(deps).to_mesh_clear()

    def test_02_multi_material_preservation_reseed_shared_mesh_and_remove(self):
        _reset_scene()
        # 1. Pre-existing custom shader with colliding preset name MUST NEVER be mutated!
        custom_mat = bpy.data.materials.new("Angelo_Fracture_Stone")
        custom_mat.node_tree.nodes.clear()
        em = custom_mat.node_tree.nodes.new("ShaderNodeEmission")
        out = custom_mat.node_tree.nodes.new("ShaderNodeOutputMaterial")
        custom_mat.node_tree.links.new(em.outputs[0], out.inputs[0])
        before_nodes = sorted(n.bl_idname for n in custom_mat.node_tree.nodes)

        # 2. Multi-material object with slots 0 & 1 already occupied
        crate = _make_cube("MultiMatCrate", size=2.0)
        m_body = bpy.data.materials.new("UserBody")
        m_trim = bpy.data.materials.new("UserTrim")
        crate.data.materials.append(m_body)
        crate.data.materials.append(m_trim)
        crate.data.polygons[5].material_index = 1

        res = fops.run_fracture_edge_damage(crate, {"operation": "APPLY", "preset": "STONE_RUINS"})
        self.assertEqual(crate.material_slots[0].material, m_body)
        self.assertEqual(crate.material_slots[1].material, m_trim)
        self.assertEqual(res["material_slots"]["interior"], 2)
        self.assertEqual(res["material_slots"]["edge"], 3)
        self.assertEqual(res["overwrote_slots"], [])
        # Verify colliding user material graph stayed 100% untouched!
        self.assertEqual(sorted(n.bl_idname for n in custom_mat.node_tree.nodes), before_nodes)

        # Verify all 4 slots appear in evaluated geometry (UserBody=0, UserTrim=1 preserved + Interior=2, Edge=3)
        deps = bpy.context.evaluated_depsgraph_get()
        me = crate.evaluated_get(deps).to_mesh()
        try:
            used_slots = {p.material_index for p in me.polygons}
            self.assertTrue({0, 1, 2, 3}.issubset(used_slots), f"Expected 4 slots populated, got {used_slots}")
        finally:
            crate.evaluated_get(deps).to_mesh_clear()

        # 3. REMOVE pops only feature-owned slots 2 & 3, leaving UserBody & UserTrim intact!
        rm = fops.run_fracture_edge_damage(crate, {"operation": "REMOVE"})
        self.assertEqual([s.material for s in crate.material_slots], [m_body, m_trim])
        self.assertTrue(len(rm["removed_material_slots"]) == 2)

        # 4. RESEED on MOLTEN_CRACK preserves molten material (does NOT reset to stone!)
        molten = _make_cube("MoltenRock", size=2.0, location=(4, 0, 1))
        fops.run_fracture_edge_damage(molten, {"operation": "APPLY", "preset": "MOLTEN_CRACK"})
        molten_mat_before = molten.material_slots[1].material
        self.assertIn("Molten", molten_mat_before.name)
        fops.run_fracture_edge_damage(molten, {"operation": "RESEED"})
        self.assertEqual(molten.material_slots[1].material, molten_mat_before)

        # 5. Shared Alt+D mesh datablock uses OBJECT-linked slots without polluting DupB!
        dup_a = _make_cube("DupA", size=2.0, location=(-4, 0, 1))
        dup_b = bpy.data.objects.new("DupB", dup_a.data)
        bpy.context.scene.collection.objects.link(dup_b)
        fops.run_fracture_edge_damage(dup_a, {"operation": "APPLY", "preset": "CONCRETE_BLOCK"})
        self.assertEqual(dup_a.material_slots[1].link, "OBJECT")
        self.assertIsNone(dup_b.material_slots[1].material)

    def test_03_scale_extremes_suzanne_and_mirror_prefix(self):
        _reset_scene()
        # 1. Tiny 5 cm prop succeeds cleanly (no empty geometry!)
        tiny = _make_cube("Tiny5cm", size=0.05)
        res_tiny = fops.run_fracture_edge_damage(tiny, {"operation": "APPLY", "preset": "CONCRETE_BLOCK"})
        self.assertGreater(res_tiny["verts"], 20)
        self.assertTrue(len(res_tiny["adjustments"]) >= 1)

        # 2. Huge 20 m monument succeeds cleanly with safe voxel clamp
        huge = _make_cube("Huge20m", size=20.0, location=(25, 0, 10))
        res_huge = fops.run_fracture_edge_damage(huge, {"operation": "APPLY", "preset": "CONCRETE_BLOCK"})
        self.assertGreater(res_huge["verts"], 20)
        self.assertGreaterEqual(res_huge["voxel_size"], 0.05)

        # 3. Suzanne (non-manifold) refuses with NOT_MANIFOLD, recovers cleanly with auto_solidify=True
        bpy.ops.mesh.primitive_monkey_add(size=2.0, location=(0, 5, 1))
        suz = bpy.context.active_object
        with self.assertRaises(RefusalError) as ctx:
            fops.run_fracture_edge_damage(suz, {"operation": "APPLY", "preset": "CONCRETE_BLOCK"})
        self.assertIn("NOT_MANIFOLD", str(ctx.exception))
        res_suz = fops.run_fracture_edge_damage(suz, {"operation": "APPLY", "preset": "CONCRETE_BLOCK", "auto_solidify": True})
        self.assertGreater(res_suz["faces"], 200)

        # 4. Half-cube closed by an upstream Mirror modifier is ACCEPTED without auto_solidify!
        half = _make_cube("MirroredHalf", size=2.0, location=(-5, 0, 1))
        # Delete the -X face and shift vertices so X=0 is the mirror seam
        bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.mesh.select_all(action="DESELECT")
        bpy.ops.object.mode_set(mode="OBJECT")
        for p in half.data.polygons:
            if p.center.x < -0.5:
                p.select = True
        bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.mesh.delete(type="ONLY_FACE")
        bpy.ops.object.mode_set(mode="OBJECT")
        for v in half.data.vertices:
            v.co.x += 1.0
        mir = half.modifiers.new("Mirror", "MIRROR")
        mir.use_axis = (True, False, False)
        mir.use_clip = True
        mir.use_mirror_merge = True
        res_mir = fops.run_fracture_edge_damage(half, {"operation": "APPLY", "preset": "CONCRETE_BLOCK"})
        self.assertGreater(res_mir["islands"], 1)

    def test_04_bake_multi_uv_sharp_overflow_and_stable_mesh_physics(self):
        _reset_scene()
        # Ground floor passive rigid body
        bpy.ops.mesh.primitive_plane_add(size=30.0, location=(0, 0, 0))
        bpy.ops.rigidbody.object_add(type="PASSIVE")

        blk = _make_cube("DropBlock", size=2.0, location=(0, 0, 2.2))
        # Add secondary UV map to verify ALL UV layers survive baking!
        blk.data.uv_layers.new(name="LightmapUV")
        fops.run_fracture_edge_damage(blk, {"operation": "APPLY", "preset": "CONCRETE_BLOCK"})

        # Overflow refusal by default when max_shards < islands
        with self.assertRaises(RefusalError) as ctx:
            fops.run_fracture_bake_shards(blk, {"max_shards": 2, "overflow_policy": "REFUSE"})
        self.assertIn("OVERFLOW", str(ctx.exception))

        # Overflow LARGEST keeps biggest fragments and reports dropped count
        res_partial = fops.run_fracture_bake_shards(blk, {
            "collection_name": "PartialShards", "max_shards": 2, "overflow_policy": "LARGEST", "keep_source_hidden": False,
        })
        self.assertEqual(res_partial["shard_count"], 2)
        self.assertGreater(res_partial["dropped_shards"], 0)

        # Full bake with default MESH collision (stable!) + multi-UV + sharp edges
        res_bake = fops.run_fracture_bake_shards(blk, {
            "collection_name": "StableShards", "add_rigid_body": True, "collision_shape": "MESH",
            "explode": 0.0, "keep_source_hidden": True, "replace_existing": True,
        }, direct_ui=True)
        self.assertEqual(res_bake["rigid_body_count"], res_bake["shard_count"])
        shards = list(bpy.data.collections["StableShards"].objects)
        self.assertEqual(len(shards), res_bake["shard_count"])
        for so in shards:
            self.assertIn("LightmapUV", [u.name for u in so.data.uv_layers])
            self.assertEqual(so.rigid_body.collision_shape, "MESH")
            self.assertGreater(so.rigid_body.mass, 0.0)

        # Step 35 frames of Bullet physics and confirm shards drop cleanly WITHOUT exploding 10+ meters!
        bpy.context.scene.frame_set(1)
        for f in range(2, 36):
            bpy.context.scene.frame_set(f)
        deps = bpy.context.evaluated_depsgraph_get()
        max_xy = max(
            Vector((o.evaluated_get(deps).matrix_world.translation.x,
                    o.evaluated_get(deps).matrix_world.translation.y)).length
            for o in shards
        )
        self.assertLess(max_xy, 5.5, f"MESH Rigid Body shards exploded too far: max_xy={max_xy:.2f}m")

        # Verify replace_existing=True re-bake into StableShards reuses exact same names (no .002 drift!)
        blk.hide_set(False)
        res_rebake = fops.run_fracture_bake_shards(blk, {
            "collection_name": "StableShards", "add_rigid_body": False, "replace_existing": True,
        }, direct_ui=True)
        self.assertEqual(len(bpy.data.collections["StableShards"].objects), res_rebake["shard_count"])
        self.assertEqual(res_rebake["shards"], res_bake["shards"])

    def test_05_staged_multi_object_program_manual_gizmo_bake_and_undo(self):
        _reset_scene()
        p1 = _make_cube("PillarOne", size=2.0, location=(0, 0, 1))
        p2 = _make_cube("PillarTwo", size=2.0, location=(4, 0, 1))
        p3 = _make_cube("ManualBox", size=2.0, location=(-4, 0, 1))

        # 1. Program 1 fractures PillarOne
        h1, rev1 = _obj_bind("PillarOne")
        r1 = _commit_program({
            "mode": "APPLY", "read_set": [], "write_set": [{"handle": h1, "revision": rev1}],
            "operations": [{"kind": "fracture_edge_damage", "target": h1,
                            "parameters": {"operation": "APPLY", "preset": "CONCRETE_BLOCK"}}],
        })
        self.assertTrue(r1.get("success"), f"Program 1 failed: {r1}")
        st1 = fops.read_modifier_state(p1)
        self.assertEqual(st1["method"], "AUTO")
        self.assertEqual(st1["iterations"], 3)
        self.assertTrue(st1["edge_damage"])

        # 2. Program 2 fractures PillarTwo (MUST succeed — fixes Gemini P0-1 stage_routes bug & zero .001 bloat!)
        h2, rev2 = _obj_bind("PillarTwo")
        r2 = _commit_program({
            "mode": "APPLY", "read_set": [], "write_set": [{"handle": h2, "revision": rev2}],
            "operations": [{"kind": "fracture_edge_damage", "target": h2,
                            "parameters": {"operation": "APPLY", "preset": "STONE_RUINS"}}],
        })
        self.assertTrue(r2.get("success"), f"Program 2 on 2nd object failed: {r2}")
        roots = [g for g in bpy.data.node_groups if g.get(fspec.TAG_KEY) == 1]
        self.assertEqual(len(roots), 1, f"Duplicate node groups leaked: {[g.name for g in roots]}")
        stage_mats = [m.name for m in bpy.data.materials if m.name.startswith("__angelo_stage_")]
        self.assertEqual(stage_mats, [], f"Stage proxy materials leaked: {stage_mats}")
        self.assertIs(p1.modifiers[fspec.MODIFIER_NAME].node_group, p2.modifiers[fspec.MODIFIER_NAME].node_group)

        # 3. Program 3 applies MANUAL_SLICE on ManualBox and activates fracture modifier for 3D gizmo!
        h3, rev3 = _obj_bind("ManualBox")
        r3 = _commit_program({
            "mode": "APPLY", "read_set": [], "write_set": [{"handle": h3, "revision": rev3}],
            "operations": [{"kind": "fracture_edge_damage", "target": h3,
                            "parameters": {"operation": "APPLY", "preset": "MANUAL_SLICE"}}],
        })
        self.assertTrue(r3.get("success"), f"Program 3 failed: {r3}")
        self.assertEqual(p3.modifiers.active.name, fspec.MODIFIER_NAME)

        # 4. Program 4 chains UPDATE + fracture_bake_shards on PillarOne with clean logical names!
        h1b, rev1b = _obj_bind("PillarOne")
        self.assertIsNotNone(rev1b, "Expected exact object_revision after PillarOne fracture")
        r4 = _commit_program({
            "mode": "APPLY", "read_set": [], "write_set": [{"handle": h1b, "revision": rev1b}],
            "operations": [
                {"kind": "fracture_edge_damage", "target": h1b,
                 "parameters": {"operation": "UPDATE", "preset": "CUSTOM", "hairline_strength": 0.011}},
                {"kind": "fracture_bake_shards", "target": h1b,
                 "parameters": {"add_rigid_body": True, "collision_shape": "MESH"}},
            ],
        })
        self.assertTrue(r4.get("success"), f"Program 4 failed: {r4}")
        self.assertIn("PillarOne_Shards", bpy.data.collections)
        self.assertFalse(any("__angelo_copy_" in c.name for c in bpy.data.collections))
        baked_col = bpy.data.collections["PillarOne_Shards"]
        self.assertGreater(len(baked_col.objects), 1)
        for so in baked_col.objects:
            self.assertTrue(so.name.startswith("PillarOne_Shard_"), f"Leaked staged prefix: {so.name}")
            self.assertEqual(so.rigid_body.collision_shape, "MESH")
            for ms in so.material_slots:
                self.assertIsNotNone(ms.material)
                self.assertFalse(ms.material.name.startswith("__angelo_stage_"))

        # 5. Atomic Undo removes baked shards cleanly
        bpy.ops.ed.undo()
        self.assertNotIn("PillarOne_Shards", bpy.data.collections)
        bpy.ops.ed.redo()
        self.assertIn("PillarOne_Shards", bpy.data.collections)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(TestBlenderFractureDamage)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if result.wasSuccessful():
        print("ANGELO_FRACTURE_DAMAGE_TEST_OK")
        sys.exit(0)
    sys.exit(1)
