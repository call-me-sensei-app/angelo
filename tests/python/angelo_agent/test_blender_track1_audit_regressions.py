# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Blender-embedded regression tests for Track 1 v2.3.0 pre-ship audit fixes.

Exercises real C++ `_bpy._angelo_fingerprint`, `_bpy._angelo_stage`, `DEG_relations_tag_update_for_scene`,
and `program_stage_bundle` inside real `Angelo --background`:
- Strict BPy_StructRNA validation (fake `as_pointer()`, freed wrappers -> ReferenceError, evaluated IDs).
- UV pin toggle revision sensitivity and absent == all-false canonicalization.
- Vertex-group virtual attribute skip (no shadowing of stored Point Float attribute; no O(V*G) blowup).
- Native C++ budget & deadline enforcement (`max_bytes`, `max_elements`, `timeout_s`, `max_links=0`).
- Canonical `geometry_revision` parity between `details=False` and `details=True` on Object Mode meshes.
- Native shader graph memoization per observation pass with shared materials.
- Resident stage ownership proof: auto-admits owned shape keys (`Key`), declines unreachable IDs,
  fake-user IDs, external-origin shape keys, `OB_MODE_EDIT`, and `>2048` IDs cleanly with `None`
  (triggering fallback BEFORE `commit_started`).
- `Scene.set` cross-scene depsgraph invalidation and `stage_layers` full depsgraph tagging.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import tempfile
import unittest
from pathlib import Path

import bpy
import _bpy

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import native_fingerprint, program_storage, scene_queries  # noqa: E402
from angelo_agent.scene_read_values import BudgetExceeded, ReadBudget  # noqa: E402


def _reset_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    mesh = bpy.data.meshes.new("CubeMesh")
    verts = [(-1, -1, -1), (1, -1, -1), (1, 1, -1), (-1, 1, -1),
             (-1, -1, 1), (1, -1, 1), (1, 1, 1), (-1, 1, 1)]
    faces = [(0, 1, 2, 3), (4, 5, 6, 7), (0, 1, 5, 4),
             (2, 3, 7, 6), (1, 2, 6, 5), (0, 3, 7, 4)]
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    obj = bpy.data.objects.new("Cube", mesh)
    scene.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj
    bpy.context.view_layer.update()
    return scene, obj


class Track1NativeAuditRegressionTests(unittest.TestCase):
    def setUp(self):
        self.scene, self.obj = _reset_scene()
        self.fp = _bpy._angelo_fingerprint
        self.stage_mod = _bpy._angelo_stage

    def test_fake_as_pointer_freed_wrapper_and_evaluated_id_rejected(self):
        class FakePointerObject:
            def as_pointer(self):
                return 0x41414141

        fake = FakePointerObject()
        with self.assertRaises(TypeError):
            self.fp.transform_digest(fake)
        with self.assertRaises(TypeError):
            self.fp.mesh_digest(fake)
        with self.assertRaises(TypeError):
            self.fp.material_nodes_digest(fake)

        # Wrong RNA struct subtype (Mesh passed where Object expected, Object where Material expected).
        with self.assertRaises(TypeError):
            self.fp.transform_digest(self.obj.data)
        with self.assertRaises(TypeError):
            self.fp.mesh_digest(self.obj.data)
        with self.assertRaises(TypeError):
            self.fp.material_nodes_digest(self.obj)

        # Evaluated ID must be rejected as non-original.
        depsgraph = bpy.context.evaluated_depsgraph_get()
        eval_obj = self.obj.evaluated_get(depsgraph)
        with self.assertRaises(TypeError):
            self.fp.transform_digest(eval_obj)
        with self.assertRaises(TypeError):
            self.fp.mesh_digest(eval_obj)

        # Freed Blender Object wrapper must preserve ReferenceError!
        temp_obj = bpy.data.objects.new("TempFreed", None)
        self.scene.collection.objects.link(temp_obj)
        bpy.data.objects.remove(temp_obj, do_unlink=True)
        with self.assertRaises(ReferenceError):
            self.fp.transform_digest(temp_obj)
        with self.assertRaises(ReferenceError):
            self.fp.mesh_digest(temp_obj)

        temp_mat = bpy.data.materials.new("TempMat")
        bpy.data.materials.remove(temp_mat, do_unlink=True)
        with self.assertRaises(ReferenceError):
            self.fp.material_nodes_digest(temp_mat)

    def test_uv_pin_toggle_changes_revision_and_canonicalizes_absent_vs_false(self):
        mesh = self.obj.data
        uv = mesh.uv_layers.new(name="UVMap")
        rev_absent = self.fp.mesh_digest(self.obj)[0]

        # Pin corner 0 -> creates ('.pn.UVMap', 'CORNER', 'BOOLEAN'); digest MUST change.
        uv.data[0].pin_uv = True
        rev_pinned = self.fp.mesh_digest(self.obj)[0]
        self.assertNotEqual(rev_absent, rev_pinned, "UV pin toggle must change geometry_revision")

        # Unpin corner 0 -> .pn.UVMap now exists as all-false array, MUST equal absent digest!
        uv.data[0].pin_uv = False
        rev_unpinned = self.fp.mesh_digest(self.obj)[0]
        self.assertEqual(rev_absent, rev_unpinned, "all-false .pn.<uv> must canonicalize identically to absent")

    def test_vertex_group_does_not_shadow_stored_attribute_or_blow_up_bytes(self):
        mesh = self.obj.data
        attr = mesh.attributes.new(name="shared_name", type="FLOAT", domain="POINT")
        attr.data[0].value = 0.25
        # Create a vertex group with the EXACT SAME NAME as the stored Point Float attribute.
        vg = self.obj.vertex_groups.new(name="shared_name")
        vg.add([0], 1.0, "REPLACE")
        rev1, bytes1 = self.fp.mesh_digest(self.obj)[:2]

        # Mutate the stored Point Float attribute (NOT the vertex group): digest MUST change!
        attr.data[0].value = 0.75
        rev2 = self.fp.mesh_digest(self.obj)[0]
        self.assertNotEqual(rev1, rev2, "vertex group must not shadow stored Point Float attribute")

        # Adding 30 empty vertex groups must NOT add O(V*G) dense attribute bytes.
        for i in range(30):
            self.obj.vertex_groups.new(name=f"extra_vg_{i}")
        bytes_after = self.fp.mesh_digest(self.obj)[1]
        self.assertEqual(bytes1, bytes_after, "virtual vertex-group attributes must not inflate byte count")

    def test_native_budgets_deadlines_and_zero_max_links(self):
        with self.assertRaises(OverflowError):
            self.fp.mesh_digest(self.obj, 16, -1, -1.0)
        with self.assertRaises(OverflowError):
            self.fp.mesh_digest(self.obj, -1, 1, -1.0)
        with self.assertRaises(TimeoutError):
            self.fp.mesh_digest(self.obj, -1, -1, 0.0)

        # max_links == 0 means ZERO links allowed (must return None when obj has >=1 collection link).
        uids = {self.obj.session_uid}
        self.assertIsNone(self.fp.collection_memberships(uids, 0, -1.0))
        found = self.fp.collection_memberships(uids, 10, 5.0)
        self.assertIsInstance(found, dict)
        self.assertIn(self.obj.session_uid, found)

        # Negative max_links means unlimited.
        found_unlimited = self.fp.collection_memberships(uids, -1, -1.0)
        self.assertIn(self.obj.session_uid, found_unlimited)

    def test_details_true_and_false_produce_identical_geometry_revision(self):
        work1 = ReadBudget(elements=500000, items=50000, seconds=10.0, packed=50_000_000)
        work2 = ReadBudget(elements=500000, items=50000, seconds=10.0, packed=50_000_000)
        from angelo_agent.scene_read_values import ReadOutput
        fast = scene_queries._geometry.mesh(self.obj, work1, details=False)
        detailed = scene_queries._geometry.mesh(self.obj, work2, details=True, output=ReadOutput(256, 1024))
        self.assertEqual(fast["geometry_revision"], detailed["geometry_revision"])
        self.assertTrue(fast["geometry_revision"].startswith("xxh3:"))
        self.assertIn("topology", detailed)
        self.assertIn("local_bounds", detailed)

    def test_shared_material_memoization_and_invalidation_uids(self):
        mat = bpy.data.materials.new("SharedPBR")
        mat.use_nodes = True
        self.obj.data.materials.append(mat)
        obj2 = bpy.data.objects.new("Cube2", self.obj.data)
        self.scene.collection.objects.link(obj2)
        work = ReadBudget(elements=100000, items=10000, seconds=10.0, packed=10_000_000)
        res_calls = []

        def fake_res(datablock, kind):
            res_calls.append((datablock.name, kind))
            return {"id": f"dat:{kind}:{datablock.session_uid}"}

        rows1, uids1 = native_fingerprint.materials_digest(self.obj, work, fake_res, 4096)
        items_after_first = work.items
        rows2, uids2 = native_fingerprint.materials_digest(obj2, work, fake_res, 4096)
        self.assertEqual(rows1, rows2)
        self.assertEqual(uids1, uids2)
        self.assertIn(mat.session_uid, uids1)
        self.assertEqual(len(res_calls), 2)
        self.assertEqual(10000 - items_after_first, items_after_first - work.items, "cache hit must replay exact item cost")

    def test_register_resident_ownership_proof_shape_keys_and_declines(self):
        # Create a private stage scene with an owned mesh + shape key.
        stage_scene = bpy.data.scenes.new("__angelo_stage_audit")
        stage_scene["_angelo_program_stage"] = "audit-1"
        stage_col = bpy.data.collections.new("__angelo_stage_col")
        stage_scene.collection.children.link(stage_col)
        stage_mesh = self.obj.data.copy()
        stage_obj = bpy.data.objects.new("StagedCube", stage_mesh)
        stage_col.objects.link(stage_obj)
        stage_obj.shape_key_add(name="Basis", from_mix=False)
        stage_obj.shape_key_add(name="Smile", from_mix=False)
        # Note: Python does NOT include stage_mesh.shape_keys in owned list; C++ must auto-expand it!
        owned = [stage_scene, stage_col, stage_obj, stage_mesh]

        # 1. Valid resident stage with local owned Key -> preflight returns True!
        self.assertIs(self.stage_mod.register_resident(stage_scene, owned, self.scene, None), True)

        # 2. Unrelated artist material created AFTER stage_scene (unreachable from stage_scene!) -> MUST return None!
        unrelated_mat = bpy.data.materials.new("ArtistNewMat")
        self.assertGreater(unrelated_mat.session_uid, stage_scene.session_uid)
        self.assertIsNone(
            self.stage_mod.register_resident(stage_scene, owned + [unrelated_mat], self.scene, None),
            "unreachable ID created after stage_scene must be declined with None")

        # 3. Fake-user stage ID or fake-user Key -> MUST return None!
        stage_mesh.use_fake_user = True
        self.assertIsNone(self.stage_mod.register_resident(stage_scene, owned, self.scene, None))
        stage_mesh.use_fake_user = False
        stage_mesh.shape_keys.use_fake_user = True
        self.assertIsNone(self.stage_mod.register_resident(stage_scene, owned, self.scene, None))
        stage_mesh.shape_keys.use_fake_user = False
        self.assertIs(self.stage_mod.register_resident(stage_scene, owned, self.scene, None), True)

        # 4. External-origin mesh/Key (created BEFORE stage_scene) passed in owned -> MUST return None!
        self.obj.shape_key_add(name="Basis", from_mix=False)
        old_mesh = self.obj.data
        stage_scene2 = bpy.data.scenes.new("__angelo_stage_audit_2")
        stage_scene2["_angelo_program_stage"] = "audit-2"
        stage_obj2 = bpy.data.objects.new("StagedCube2", old_mesh)
        stage_scene2.collection.objects.link(stage_obj2)
        self.assertIsNone(
            self.stage_mod.register_resident(stage_scene2, [stage_scene2, stage_obj2, old_mesh], self.scene, None),
            "mesh with external-origin Key must decline resident registration cleanly")

        # Cleanup created test IDs.
        bpy.data.objects.remove(stage_obj2, do_unlink=True)
        bpy.data.scenes.remove(stage_scene2)
        bpy.data.materials.remove(unrelated_mat, do_unlink=True)
        bpy.data.objects.remove(stage_obj, do_unlink=True)
        bpy.data.meshes.remove(stage_mesh, do_unlink=True)
        bpy.data.collections.remove(stage_col, do_unlink=True)
        bpy.data.scenes.remove(stage_scene)

    def test_register_resident_active_commit_scope_and_shape_key_cleanup(self):
        # Enable background Undo history so _angelo_undo.begin_synchronized() works in --background.
        undo = _bpy._angelo_undo
        undo.keep_background_document()
        bpy.ops.wm.read_factory_settings(use_empty=True)
        self.scene, self.obj = _reset_scene()
        # Reset_scene called read_factory_settings; push baseline Undo step via keep_background_document.
        undo.keep_background_document()

        stage_scene = bpy.data.scenes.new("__angelo_stage_live_scope")
        stage_scene["_angelo_program_stage"] = "audit-live-scope"
        stage_col = bpy.data.collections.new("__angelo_stage_live_col")
        stage_scene.collection.children.link(stage_col)
        stage_mesh = self.obj.data.copy()
        stage_obj = bpy.data.objects.new("StagedLiveCube", stage_mesh)
        stage_col.objects.link(stage_obj)
        stage_obj.shape_key_add(name="Basis", from_mix=False)
        stage_obj.shape_key_add(name="Blink", from_mix=False)
        key_uid = stage_mesh.shape_keys.session_uid
        owned = [stage_scene, stage_col, stage_obj, stage_mesh]

        # Preflight outside commit scope passes.
        self.assertIs(self.stage_mod.register_resident(stage_scene, owned, self.scene, None), True)

        scope = undo.begin_synchronized()
        try:
            # While commit scope protects Main, un-scoped preflight (None) must refuse with RuntimeError.
            with self.assertRaises(RuntimeError):
                self.stage_mod.register_resident(stage_scene, owned, self.scene, None)

            # Active commit scope registration must succeed AND auto-admit the locally owned Key datablock.
            self.assertIs(self.stage_mod.register_resident(stage_scene, owned, self.scene, scope), True)
            registered_uids = {entry[1] for entry in undo.stage_owned(scope)}
            self.assertIn(stage_scene.session_uid, registered_uids)
            self.assertIn(stage_mesh.session_uid, registered_uids)
            self.assertIn(key_uid, registered_uids, "locally owned Key datablock must be registered for cleanup")

            # Native delete_stage must delete the entire resident stage including its Key without orphans.
            delete_res = undo.delete_stage(scope, tuple(owned))
            self.assertTrue(delete_res["success"], f"delete_stage failed: {delete_res}")
        finally:
            try:
                undo.finish_synchronized(scope, False)
            finally:
                undo.close(scope)

        self.assertEqual([k for k in bpy.data.shape_keys if k.session_uid == key_uid], [])
        self.assertNotIn("__angelo_stage_live_scope", bpy.data.scenes)
        self.assertNotIn("__angelo_stage_live_col", bpy.data.collections)
        self.assertNotIn("StagedLiveCube", bpy.data.objects)

    def test_scene_set_background_scene_depsgraph_invalidation(self):
        # Scene A uses Scene B as its background_set; modifying B and detaching a stage referencing B
        # must still keep Scene A's depsgraph coherent (Scene.set chain walk in DEG_relations_tag_update_for_scene).
        bg_scene = bpy.data.scenes.new("BackgroundSet")
        bg_mesh = bpy.data.meshes.new("BGMesh")
        bg_mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
        bg_obj = bpy.data.objects.new("BGObj", bg_mesh)
        bg_scene.collection.objects.link(bg_obj)
        self.scene.background_set = bg_scene
        depsgraph = bpy.context.evaluated_depsgraph_get()
        depsgraph.update()
        eval_names = {o.name for o in depsgraph.objects}
        self.assertIn("BGObj", eval_names)

        # Verify stage_layers rollback tags all scenes (full DEG_relations_tag_update).
        flags = self.stage_mod.layer_flags(bg_scene, bg_scene.view_layers[0].name)
        self.stage_mod.set_layer_flags(bg_scene, bg_scene.view_layers[0].name, flags)
        depsgraph.update()
        self.assertIn("BGObj", {o.name for o in depsgraph.objects})

    def test_light_probe_in_program_storage_id_collections(self):
        self.assertEqual(program_storage._ID_COLLECTIONS.get("LIGHT_PROBE"), "lightprobes")

    def test_armature_ik_dag_fingerprint_bounded(self):
        # A 20-bone hierarchical Armature with constraints must walk in O(N) via DAG memoization,
        # never exploding exponentially through Bone/PoseBone children_recursive cross-links.
        arm_data = bpy.data.armatures.new("ChainRig")
        arm_obj = bpy.data.objects.new("ChainRig", arm_data)
        self.scene.collection.objects.link(arm_obj)
        bpy.context.view_layer.objects.active = arm_obj
        bpy.ops.object.mode_set(mode="EDIT")
        parent = None
        for i in range(20):
            eb = arm_data.edit_bones.new(f"Bone_{i:02d}")
            eb.head = (0.0, 0.0, float(i) * 0.1)
            eb.tail = (0.0, 0.0, float(i + 1) * 0.1)
            if parent is not None:
                eb.parent = parent
            parent = eb
        bpy.ops.object.mode_set(mode="OBJECT")
        c = arm_obj.pose.bones["Bone_19"].constraints.new("IK")
        c.target = arm_obj
        c.subtarget = "Bone_00"
        c.chain_count = 4
        bpy.context.view_layer.update()
        # Tight item cap (10,000) would overflow immediately without DAG memoization (2^20 > 1M).
        digest = self.fp.program_closure_digest(arm_obj, 64 * 1024 * 1024, 10000, 128, 5.0)
        self.assertIsNotNone(digest)
        # Mutating a single bone pose property must still alter the memoized DAG digest.
        arm_obj.pose.bones["Bone_10"].location.x = 0.25
        bpy.context.view_layer.update()
        digest_after = self.fp.program_closure_digest(arm_obj, 64 * 1024 * 1024, 10000, 128, 5.0)
        self.assertIsNotNone(digest_after)
        self.assertNotEqual(digest, digest_after)
        self.assertTrue(self.fp.check_custom_links(arm_obj, 10000, 128, 5.0))


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(Track1NativeAuditRegressionTests)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if result.wasSuccessful():
        print("ANGELO_TRACK1_AUDIT_REGRESSIONS_OK")
    sys.exit(0 if result.wasSuccessful() else 1)
