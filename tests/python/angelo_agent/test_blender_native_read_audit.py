# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native read and stage regressions for AUD-W4-09, AUD-W4-10 and r7 S2."""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import _bpy
import bpy

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
from angelo_agent import action_kernels, native_fingerprint, native_programs, native_scene_pass, scene_queries
from angelo_agent.program_jobs import ProgramError
from angelo_agent.program_verification import ProgramVerificationMixin
from program_qa_helpers import FullStore, args_for, move, no_stages


class NativeReadAuditTests(unittest.TestCase):
    def setUp(self):
        self.read = _bpy._angelo_read
        self.fingerprint = _bpy._angelo_fingerprint
        self.window = bpy.context.window
        previous = self.window.scene
        self.scene = bpy.data.scenes.new("Native read audit")
        self.addCleanup(bpy.data.scenes.remove, self.scene)
        self.addCleanup(setattr, self.window, "scene", previous)
        self.window.scene = self.scene
        self.layer = self.window.view_layer
        self.mesh = bpy.data.meshes.new("Audit mesh")
        self.addCleanup(bpy.data.meshes.remove, self.mesh)
        self.mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
        self.obj = self.new_object("Audit object", self.mesh)
        self.layer.update()
        scene_queries.invalidate()

    def new_object(self, name, data=None, *, link=True):
        obj = bpy.data.objects.new(name, data)
        # One test deliberately replaces its own object. Track this allocation by session
        # number so that cleanup does not mistake the replacement for the original.
        uid = obj.session_uid

        def remove():
            for block in bpy.data.objects:
                if block.session_uid == uid:
                    bpy.data.objects.remove(block, do_unlink=True)
                    break

        self.addCleanup(remove)
        if link:
            self.scene.collection.objects.link(obj)
        return obj

    def capture(self, uids=None, budgets=None):
        return self.read.scene_pass_capture(self.scene, self.layer, uids, budgets)

    def fast_fields(self, obj):
        self.layer.update()
        rows, *_ = self.capture((obj.session_uid,))
        self.assertEqual(len(rows), 1)
        uid, fast, payload = rows[0]
        self.assertEqual(uid, obj.session_uid)
        self.assertTrue(fast, "Expected a native scene-pass row")
        return dict(zip(native_scene_pass._FAST_FIELD_NAMES, payload[9]))

    def test_argument_values_are_snapshotted_before_conversion_callbacks(self):
        expected = self.capture(budgets=[1, 100, 100])
        budgets = []

        class ResizeBudget:
            def __index__(self):
                budgets[:] = [0] * 500
                return 1

        budgets[:] = [ResizeBudget(), 100, 100]
        self.assertEqual(self.capture(budgets=budgets), expected)

        expected = self.capture(budgets={"max_objects": 1, "max_items": 100})
        named = {}

        class ReassignBudget:
            def __index__(self):
                named["max_items"] = 0
                return 1

        named.update(max_objects=ReassignBudget(), max_items=100)
        self.assertEqual(self.capture(budgets=named), expected)

    def test_argument_conversion_revalidates_scene_and_layer(self):
        scene = bpy.data.scenes.new("Temporary read scene")
        layer = scene.view_layers[0]

        class RemoveScene:
            def __index__(self):
                bpy.data.scenes.remove(scene)
                return 1

        with self.assertRaises(ReferenceError):
            self.read.scene_pass_capture(scene, layer, None, (RemoveScene(),))

        extra = self.scene.view_layers.new("Temporary view layer")

        class RemoveLayer:
            def __iter__(inner_self):
                self.scene.view_layers.remove(extra)
                return iter((self.obj.session_uid,))

        try:
            result = self.read.scene_pass_capture(self.scene, extra, RemoveLayer())
        except ReferenceError:
            pass
        else:
            self.assertIsNone(result)

        stage_scene = bpy.data.scenes.new("Temporary stage scene")

        class RemoveStage:
            def __iter__(self):
                bpy.data.scenes.remove(stage_scene)
                return iter(())

        with self.assertRaises(ReferenceError):
            self.fingerprint.check_stage_isolation(stage_scene, RemoveStage())

    def test_deep_scene_check_does_not_load_unread_image_pixels(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "unloaded.png")
            original = bpy.data.images.new("Temporary pixel data", width=2, height=2)
            original.filepath_raw = str(path)
            original.file_format = "PNG"
            original.save()
            bpy.data.images.remove(original)
            image = bpy.data.images.load(str(path), check_existing=False)
            self.addCleanup(bpy.data.images.remove, image)
            self.assertFalse(image.has_data)
            snapshot, complete = self.read.scene_check_snapshot(self.scene, True, True)
            self.assertTrue(complete)
            self.assertTrue(any(uid == image.session_uid for _, uid in snapshot))
            self.assertFalse(image.has_data)
            from angelo_agent import view_scene_check, view_scene_check_native
            with patch.object(view_scene_check_native, "bridge", return_value=None):
                view_scene_check.SceneCheck(self.window, deep=True)
            self.assertFalse(image.has_data)
            self.assertGreater(len(image.pixels), 0)  # The fixture really does have readable pixels.

    def test_physics_storage_changes_revision_on_each_path(self):
        self.obj.angelo_physics.body = "RIGID"
        self.obj.angelo_physics.mass = 2.0
        self.assertNotIn("angelo_physics", self.obj.keys())
        before = self.fast_fields(self.obj)["settings"]
        original = scene_queries.object_revision(self.window, self.obj)
        self.obj.angelo_physics.mass = 3.5
        self.assertNotEqual(before, self.fast_fields(self.obj)["settings"])
        self.assertNotEqual(original, scene_queries.object_revision(self.window, self.obj))
        with patch.object(native_scene_pass, "bridge", return_value=None):
            before = scene_queries.object_revision(self.window, self.obj)
            self.obj.angelo_physics.offset = (0.25, -0.5, 0.75)
            self.assertNotEqual(before, scene_queries.object_revision(self.window, self.obj))

    def test_shader_fields_and_interface_change_both_native_digests(self):
        material = bpy.data.materials.new("Audit shader")
        self.addCleanup(bpy.data.materials.remove, material)
        material.use_nodes = True
        self.mesh.materials.append(material)
        tree = material.node_tree
        mix = tree.nodes.new("ShaderNodeMix")
        mix.data_type = "RGBA"
        map_range = tree.nodes.new("ShaderNodeMapRange")
        panel = tree.interface.new_panel("Settings")
        socket = tree.interface.new_socket("Amount", in_out="INPUT", socket_type="NodeSocketFloat",
                                           parent=panel)

        def digests():
            native = self.fingerprint.material_nodes_digest(material)
            self.assertIsNotNone(native)
            return native[0], self.fast_fields(self.obj)["node_trees"]

        for owner, name, value in (
                (mix, "clamp_factor", not mix.clamp_factor),
                (mix, "clamp_result", not mix.clamp_result),
                (map_range, "clamp", not map_range.clamp),
                (map_range, "interpolation_type", "SMOOTHSTEP"),
                (mix, "use_custom_color", not mix.use_custom_color),
                (mix, "label", "Layered blend"),
                (panel, "default_closed", not panel.default_closed),
                (socket, "description", "Socket description " * 24),
                (socket, "default_value", 0.75)):
            with self.subTest(field=name):
                before = digests()
                setattr(owner, name, value)
                after = digests()
                self.assertTrue(all(a != b for a, b in zip(before, after)))

        with patch.object(native_scene_pass, "bridge", return_value=None), \
             patch.object(native_fingerprint, "materials_digest", return_value=None):
            before = scene_queries.object_revision(self.window, self.obj)
            socket.description += " changed after the label limit"
            self.assertNotEqual(before, scene_queries.object_revision(self.window, self.obj))

    def test_vertex_group_rename_and_lock_change_rig_field(self):
        group = self.obj.vertex_groups.new(name="Weights")
        group.add([0], 0.5, "REPLACE")
        before = self.fast_fields(self.obj)["rig"]
        group.name = "Renamed weights"
        after = self.fast_fields(self.obj)["rig"]
        self.assertNotEqual(before, after)
        group.lock_weight = True
        self.assertNotEqual(after, self.fast_fields(self.obj)["rig"])

    def test_scene_pass_requires_an_original_view_layer_from_its_scene(self):
        other = bpy.data.scenes.new("Other view-layer owner")
        self.addCleanup(bpy.data.scenes.remove, other)
        self.assertIsNotNone(self.capture())
        self.assertIsNone(self.read.scene_pass_capture(self.scene, other.view_layers[0]))
        depsgraph = bpy.context.evaluated_depsgraph_get()
        self.assertIsNone(self.read.scene_pass_capture(self.scene, depsgraph.view_layer_eval))

    def test_rebuilding_view_layer_bases_preserves_object_revisions(self):
        empty = self.new_object("Audit empty")
        objects = (self.obj, empty)
        self.obj.select_set(False, view_layer=self.layer)
        self.layer.update()

        def single_revisions():
            return {scene_queries.object_handle(obj): scene_queries.object_revision(self.window, obj)
                    for obj in objects}

        def snapshot_revisions(snapshot):
            return {handle: row["summary"]["object_revision"] for handle, row in snapshot["objects"].items()}

        scene_fingerprint = scene_queries._scene_snapshot(self.window)["fingerprint"]

        def scene_revisions():
            snapshot = scene_queries._scene_snapshot(self.window)
            self.assertEqual(snapshot["fingerprint"], scene_fingerprint)
            return snapshot_revisions(snapshot)

        readers = {
            "single": single_revisions,
            "scene": scene_revisions,
            "objects": lambda: snapshot_revisions(
                scene_queries._objects_observation(self.window, objects, scene_queries._read_budget())),
        }
        expected = single_revisions()
        unrelated = bpy.data.collections.new("Unrelated empty collection")
        self.addCleanup(bpy.data.collections.remove, unrelated)
        children = self.scene.collection.children
        evaluations = []

        def record_evaluation(_scene, _depsgraph):
            evaluations.append(True)

        handlers = bpy.app.handlers.depsgraph_update_post
        handlers.append(record_evaluation)
        self.addCleanup(handlers.remove, record_evaluation)
        for name, read in readers.items():
            with self.subTest(reader=name):
                children.link(unrelated)
                try:
                    self.assertIsNone(self.capture())  # The raw native pass leaves dirty layers alone.
                    evaluations.clear()
                    self.assertEqual(read(), expected)
                    self.assertFalse(evaluations)
                finally:
                    children.unlink(unrelated)

        handle = scene_queries.object_handle(self.obj)
        self.obj.select_set(True, view_layer=self.layer)
        self.assertNotEqual(scene_queries.object_revision(self.window, self.obj), expected[handle])

    def test_bulk_digest_binds_object_identity_and_total_scene_count(self):
        obj = self.new_object("Replacement")
        self.layer.update()
        before = self.capture()
        uid = obj.session_uid
        bpy.data.objects.remove(obj, do_unlink=True)
        replacement = self.new_object("Replacement")
        self.layer.update()
        self.assertNotEqual(uid, replacement.session_uid)
        after = self.capture()
        self.assertEqual(before[1], after[1])
        self.assertNotEqual(before[2], after[2])

        uids = (replacement.session_uid,)
        before = self.capture(uids)
        self.new_object("Outside the requested rows")
        self.layer.update()
        after = self.capture(uids)
        self.assertEqual(before[0], after[0])
        self.assertEqual(before[1] + 1, after[1])
        self.assertNotEqual(before[2], after[2])

    def stage(self):
        return SimpleNamespace(scene=self.scene, owned_ids=[self.scene, self.obj],
                               context=SimpleNamespace(created_ids=[self.mesh]), originals={},
                               objects={}, binding={"writes": ()})

    def test_stage_refuses_a_mutable_dependency_outside_its_ledger(self):
        stage = self.stage()
        verify = ProgramVerificationMixin()
        verify.check_stage(stage)  # The kernel-created mesh is owned too.
        stage.context.created_ids.clear()
        for force_fallback in (False, True):
            with self.subTest(force_fallback=force_fallback), \
                 patch.object(native_fingerprint, "bridge",
                              return_value=None if force_fallback else self.fingerprint):
                with self.assertRaises(ProgramError) as caught:
                    verify.check_stage(stage)
                self.assertEqual(caught.exception.code, "INTERNAL_ERROR")

    def test_stage_follows_id_values_in_both_storage_maps(self):
        outside = self.new_object("External object", link=False)
        stage = self.stage()
        verify = ProgramVerificationMixin()
        for storage in (self.obj, self.obj.bl_system_properties_get(do_create=True)):
            storage["unregistered_link"] = {"nested": outside}
            try:
                for force_fallback in (False, True):
                    with self.subTest(storage=type(storage), force_fallback=force_fallback), \
                         patch.object(native_fingerprint, "bridge",
                                      return_value=None if force_fallback else self.fingerprint):
                        with self.assertRaisesRegex(ProgramError, "outside its isolated scene"):
                            verify.check_stage(stage)
            finally:
                del storage["unregistered_link"]

    def test_stage_follows_id_values_stored_on_embedded_nodes(self):
        # Review r8 MUST 3: a node keeps (and saves) ID links in its own storage maps, also once no
        # declaration names them; both stage checks must see them like links on the root ID.
        outside = self.new_object("External object", link=False)
        material = bpy.data.materials.new("Embedded node storage")
        if material.node_tree is None:
            material.use_nodes = True
        self.mesh.materials.append(material)
        stage = self.stage()
        stage.context.created_ids.append(material)
        verify = ProgramVerificationMixin()
        verify.check_stage(stage)  # Control: nothing outside yet.
        node = material.node_tree.nodes[0]
        for storage in (node, node.bl_system_properties_get(do_create=True)):
            storage["unregistered_link"] = {"nested": outside}
            try:
                for force_fallback in (False, True):
                    with self.subTest(storage=type(storage), force_fallback=force_fallback), \
                         patch.object(native_fingerprint, "bridge",
                                      return_value=None if force_fallback else self.fingerprint):
                        with self.assertRaisesRegex(ProgramError, "outside its isolated scene"):
                            verify.check_stage(stage)
            finally:
                del storage["unregistered_link"]
        verify.check_stage(stage)

    def test_stage_audits_world_and_detached_light_node_storage(self):
        outside = self.new_object("Undeclared dependency", link=False)
        world = bpy.data.worlds.new("Private World")
        self.addCleanup(bpy.data.worlds.remove, world)
        light = bpy.data.lights.new("Detached staged light", "POINT")
        self.addCleanup(bpy.data.lights.remove, light)
        self.scene.world = world
        if world.node_tree is None:
            world.use_nodes = True
        stage = self.stage()
        stage.context.created_ids.extend((world, light))
        verify = ProgramVerificationMixin()
        for owner in (world, light):
            self.assertIsNotNone(owner.node_tree)
            node = owner.node_tree.nodes[0]
            verify.check_stage(stage)
            for force_fallback in (False, True):
                with self.subTest(owner=owner.name, force_fallback=force_fallback), \
                     patch.object(native_fingerprint, "bridge",
                                  return_value=None if force_fallback else self.fingerprint):
                    node["stored_link"] = {"nested": outside}
                    try:
                        with self.assertRaisesRegex(ProgramError, "outside its isolated scene"):
                            verify.check_stage(stage)
                    finally:
                        del node["stored_link"]

        material = bpy.data.materials.new("Live mutable dependency")
        self.addCleanup(bpy.data.materials.remove, material)
        light.node_tree.nodes[0]["stored_link"] = {"nested": material}
        for force_fallback in (False, True):
            with self.subTest(force_fallback=force_fallback), \
                 patch.object(native_fingerprint, "bridge",
                              return_value=None if force_fallback else self.fingerprint):
                with self.assertRaisesRegex(ProgramError, "aliases original data"):
                    verify.check_stage(stage)

    def test_light_edit_keeps_its_admitted_still_receivers(self):
        receivers = bpy.data.collections.new("Still receivers")
        self.addCleanup(bpy.data.collections.remove, receivers)
        receivers.objects.link(self.obj)
        data = bpy.data.lights.new("Linked light", "POINT")
        self.addCleanup(bpy.data.lights.remove, data)
        light = self.new_object("Linked light", data)
        light.light_linking.receiver_collection = receivers
        self.layer.update()
        scene_queries.invalidate()
        native_programs.register()
        for force_fallback, x in ((False, 2), (True, 3)):
            with self.subTest(force_fallback=force_fallback), \
                 patch.object(native_fingerprint, "bridge",
                              return_value=None if force_fallback else self.fingerprint):
                job = native_programs.begin(self.window, "angelo_scene_program", move(self.window, light, (x, 0, 0)))
                try:
                    for _ in range(2000):
                        result = job.poll()
                        if result.get("ready_to_commit") or result.get("final"):
                            break
                    self.assertTrue(result.get("ready_to_commit"), result)
                    result = job.commit()
                    self.assertTrue(result.get("success"), result)
                finally:
                    job.cancel()
                self.assertEqual(light.location.x, x)
                self.assertEqual(light.light_linking.receiver_collection, receivers)
                self.assertEqual(tuple(self.obj.location), (0, 0, 0))
                self.assertTrue(no_stages())

    def test_python_inventory_requires_the_actual_route_proof(self):
        from angelo_agent import stage_links, stage_routes
        image = bpy.data.images.new("Permitted stage image", width=1, height=1)
        self.addCleanup(bpy.data.images.remove, image)
        material = bpy.data.materials.new("Stage material source")
        self.addCleanup(bpy.data.materials.remove, material)
        material.node_tree.nodes.new("ShaderNodeTexImage").image = image
        self.mesh.materials.append(material)
        self.layer.update()
        scene_queries.invalidate()
        native_programs.register()
        store = FullStore()
        handle = scene_queries.object_handle(self.obj)
        arguments = args_for(
            self.window, [{"kind": "transform", "target": handle, "parameters": {"location": [2, 0, 0]}}],
            writes=[self.obj], mode="PREVIEW", store=store)
        job = native_programs.begin(self.window, "angelo_scene_program", arguments, store=store)
        stage = None
        try:
            stage = job.backend.create_stage(job.backend.bind(job.program))
            with patch.object(stage_links, "_module", return_value=None), \
                 patch.object(self.fingerprint, "check_stage_serialized_links", None), \
                 patch.object(native_fingerprint, "bridge", return_value=None):
                job.backend.validate_stage(stage)
                self.assertIn(image.session_uid, stage_routes.admitted_uids(stage))
                staged_material = next(iter(stage.objects.values())).data.materials[0]
                staged_material.node_tree.nodes[0]["unrouted_material"] = {"target": material}
                with self.assertRaisesRegex(ProgramError, "aliases original data"):
                    job.backend.check_stage(stage)
        finally:
            if stage is not None:
                job.backend.discard(stage)
            job.cancel()

    def test_stage_refuses_excessive_depth_in_node_storage(self):
        world = bpy.data.worlds.new("World with deep storage")
        self.addCleanup(bpy.data.worlds.remove, world)
        self.scene.world = world
        if world.node_tree is None:
            world.use_nodes = True
        nested = 0
        for _ in range(20):
            nested = {"child": nested}
        world.node_tree.nodes[0]["deep_storage"] = nested
        stage = self.stage()
        stage.owned_ids.append(world)
        for force_fallback in (False, True):
            with self.subTest(force_fallback=force_fallback), \
                 patch.object(native_fingerprint, "bridge",
                              return_value=None if force_fallback else self.fingerprint):
                with self.assertRaises(ProgramError) as caught:
                    ProgramVerificationMixin().check_stage(stage)
                self.assertEqual(caught.exception.code, "LIMIT_EXCEEDED")

    def test_blender_callbacks_read_computed_rna_during_a_staged_kernel(self):
        observed = {}
        staged_scene_uid = None
        real_apply = action_kernels.apply_operation

        def update(obj, _context):
            observed["update"] = obj.audit_computed

        def transform(obj, value, _current, _is_set):
            observed["set_transform"] = obj.audit_computed
            return value

        def handler(scene, _depsgraph):
            if scene.session_uid == staged_scene_uid:
                observed["depsgraph"] = next(iter(scene.objects)).audit_computed

        def apply(context, operation):
            nonlocal staged_scene_uid
            outcome = real_apply(context, operation)
            obj = context.resolve(operation["target"])
            self.assertNotEqual(obj.session_uid, self.obj.session_uid)
            staged_scene_uid = context.scene.session_uid
            try:
                obj.audit_trigger = 2
                obj.update_tag()
                context.view_layer.update()
            finally:
                staged_scene_uid = None
            with self.assertRaises(bpy.types._AngeloExactReadRefused):
                _ = obj.audit_computed
            return outcome

        bpy.types.Object.audit_computed = bpy.props.IntProperty(get=lambda _self: 71)
        self.addCleanup(delattr, bpy.types.Object, "audit_computed")
        bpy.types.Object.audit_trigger = bpy.props.IntProperty(update=update, set_transform=transform)
        self.addCleanup(delattr, bpy.types.Object, "audit_trigger")
        bpy.app.handlers.depsgraph_update_post.append(handler)
        self.addCleanup(bpy.app.handlers.depsgraph_update_post.remove, handler)

        native_programs.register()
        job = native_programs.begin(self.window, "angelo_scene_program", move(self.window, self.obj))
        try:
            with patch.object(action_kernels, "apply_operation", new=apply):
                for _ in range(2000):
                    result = job.poll()
                    if result.get("ready_to_commit") or result.get("final"):
                        break
                else:
                    self.fail("Staged callback probe did not settle")
            self.assertTrue(result.get("ready_to_commit"), result)
            self.assertEqual(observed, {"set_transform": 71, "update": 71, "depsgraph": 71})
            self.assertEqual(tuple(self.obj.location), (0, 0, 0))
        finally:
            job.cancel()
        self.assertTrue(no_stages())


if __name__ == "__main__":
    assert bpy.app.background and "--factory-startup" in sys.argv
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(NativeReadAuditTests)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if result.wasSuccessful():
        print("ANGELO_NATIVE_READ_AUDIT_OK")
    sys.exit(0 if result.wasSuccessful() else 1)
