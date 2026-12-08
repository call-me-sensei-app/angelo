# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Recovery over native image buffers and suffix admission over native compositor nodes.

Run through ``run_native_suites.py --include test_blender_bake_output_safety``
or an isolated compiled Angelo using --background --factory-startup
--python-exit-code 1 --python <this file> -- <receipt.json>. The standard runner
uses ANGELO_QA_DIR/bake-output-safety.json. No render or bake job runs: image
writes plant the mixed completion state directly. Actual job completion and
GUI controls remain the production bake/render suites' remit.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

from array import array
import json
import os
from pathlib import Path
import sys
import unittest

import bpy

assert "--factory-startup" in sys.argv and bpy.app.background, "Use an isolated factory-startup background instance"

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
from angelo_agent import job_bakes, job_bake_targets, job_render_outputs, job_render_scene  # noqa: E402
from angelo_agent.job_spec import JobRequestError  # noqa: E402


class NativeSafetyTests(unittest.TestCase):
    def image(self, name, floating):
        image = bpy.data.images.new(name, 2, 2, alpha=True, float_buffer=floating)
        image.pixels.foreach_set(array("f", [0.1, 0.2, 0.3, 1.0]) * 4)
        image.update()
        self.addCleanup(bpy.data.images.remove, image)
        return image

    def runner(self, floating, changed):
        runner = job_bakes.TextureBakeRunner.__new__(job_bakes.TextureBakeRunner)
        runner.images = [self.image("BakeEvidence%d" % index, floating) for index in range(len(changed))]
        runner.snapshots = job_bake_targets.snapshot(runner.images)
        before = [values[:] for _image, values in runner.snapshots]
        for image, wrote in zip(runner.images, changed):
            if wrote:
                image.pixels.foreach_set(array("f", [1.0, 0.5, 0.0, 1.0]) * 4)
                image.update()
        runner.created = runner.created_id = runner.staging = runner.output = None
        runner.reload, runner.rollback_note = [], None
        runner.destination_evidence = {
            image.session_uid: job_bake_targets.DestinationWrite(
                job_bake_targets.destination_revisions(image), wrote, False)
            for image, wrote in zip(runner.images, changed)
        }
        runner._outputs = lambda: []
        return runner, before

    def test_mixed_and_cancelled_results_restore_float_and_byte_pixels(self):
        for floating in (False, True):
            for stopped in (False, True):
                with self.subTest(floating=floating, stopped=stopped):
                    runner, before = self.runner(floating, [True, False])
                    self.assertEqual(job_bake_targets.destination_results(runner.images, runner.destination_evidence),
                                     ([True, False], False))
                    result = runner._finish(stopped)
                    self.assertEqual((result[0], result[2]["note"]),
                                     ("cancelled" if stopped else "failed", job_bakes.PUT_BACK))
                    self.assertEqual([values for _image, values in job_bake_targets.snapshot(runner.images)], before)
                    self.assertEqual(runner.snapshots, [])

    def test_success_and_untouched_controls_preserve_pixels(self):
        for changed in ([True, True], [False, False]):
            with self.subTest(changed=changed):
                runner, _before = self.runner(True, changed)
                expected = job_bake_targets.snapshot(runner.images)
                result = runner._finish(False)
                self.assertEqual(result[0], "done" if all(changed) else "failed")
                self.assertEqual(job_bake_targets.snapshot(runner.images), expected)

    def test_a_refused_image_keeps_its_change_and_the_written_one_goes_back(self):
        """object.bake refused one image (it changed while baking) and wrote the other: all or nothing, the written
        image's pixels go back and the refused one keeps the person's change (2.2.0 review of c79fdd488f0, MUST 2)."""
        for floating in (False, True):
            with self.subTest(floating=floating):
                runner, before = self.runner(floating, [False, True])
                edited = runner.images[0]
                edited.pixels.foreach_set(array("f", [0.6, 0.4, 0.2, 1.0]) * 4)
                edited.update()
                kept = job_bake_targets.snapshot([edited])[0][1]
                result = runner._finish(False)
                self.assertEqual((result[0], result[1], result[2].get("note")),
                                 ("failed", job_bakes.DESTINATION_CHANGED, job_bakes.PUT_BACK))
                self.assertEqual(job_bake_targets.snapshot([runner.images[0]])[0][1], kept, "the change stays")
                self.assertEqual(job_bake_targets.snapshot([runner.images[1]])[0][1], before[1], "put back")

    def test_resized_native_image_reports_partial_and_restores_other_image(self):
        runner, before = self.runner(True, [True, True, False])
        runner.images[0].scale(4, 4)
        result = runner._finish(False)
        self.assertEqual((result[0], result[2]["note"]), ("failed", job_bakes.PARTIAL))
        self.assertEqual(job_bake_targets.snapshot([runner.images[1]])[0][1], before[1])
        self.assertEqual(tuple(runner.images[0].size), (4, 4))

    def test_native_compositor_individual_formats_validate_suffixes(self):
        scene = bpy.data.scenes.new("SuffixAdmission")
        self.addCleanup(bpy.data.scenes.remove, scene)
        scene.render.use_multiview = True
        scene.render.views_format = "STEREO_3D"
        scene.render.image_settings.file_format = "OPEN_EXR"
        scene.render.image_settings.views_format = "MULTIVIEW"
        tree = bpy.data.node_groups.new("SuffixAdmission", "CompositorNodeTree")
        self.addCleanup(bpy.data.node_groups.remove, tree)
        scene.compositing_node_group = tree
        source = tree.nodes.new("CompositorNodeRLayers")
        output = tree.nodes.new("CompositorNodeOutputFile")
        output.name = "Passes"
        output.file_output_items.new("RGBA", "Beauty")
        tree.links.new(source.outputs["Image"], output.inputs["Beauty"])
        for file_format in ("PNG", "OPEN_EXR_MULTILAYER"):
            output.format.media_type = "MULTI_LAYER_IMAGE" if file_format == "OPEN_EXR_MULTILAYER" else "IMAGE"
            output.format.file_format = file_format
            output.format.views_format = "INDIVIDUAL"
            for left, right, message in (("/../../../escaped", "_R", "own file suffix"),
                                         ("_same", "_same", "own file suffix"),
                                         ("_L", "_l", "same file ignoring case"),
                                         ("_Straße", "_STRASSE", "same file ignoring case")):
                with self.subTest(format=file_format, suffixes=(left, right)):
                    scene.render.views["left"].file_suffix = left
                    scene.render.views["right"].file_suffix = right
                    with self.assertRaisesRegex(JobRequestError, message):
                        job_render_scene.Plan(scene, "OPEN_EXR")
            scene.render.views["left"].file_suffix = "_L"
            scene.render.views["right"].file_suffix = "_R"
            plan = job_render_scene.Plan(scene, "OPEN_EXR")
            self.assertEqual(len(plan.outputs), 3)
            names = [job_render_outputs.file_name(item, 1) for item in plan.outputs]
            self.assertEqual(names[0], "frame_0001.exr")
            self.assertTrue(names[1].startswith("Passes/"))

    def _guarded_bake_scene(self, prefix):
        scene = bpy.context.scene
        mesh = bpy.data.meshes.new(prefix + "Mesh")
        mesh.from_pydata([(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (1.0, 1.0, 0.0), (0.0, 1.0, 0.0)], [], [(0, 1, 2, 3)])
        mesh.uv_layers.new(name="UVMap")
        obj = bpy.data.objects.new(prefix + "Object", mesh)
        scene.collection.objects.link(obj)
        material = bpy.data.materials.new(prefix + "Material")
        tree = material.node_tree
        bsdf = tree.nodes["Principled BSDF"]
        image = bpy.data.images.new(prefix + "Image", 4, 4, alpha=True)
        tex = tree.nodes.new("ShaderNodeTexImage")
        tex.image = image
        tree.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
        group_tree = bpy.data.node_groups.new(prefix + "Group", "ShaderNodeTree")
        group_node = tree.nodes.new("ShaderNodeGroup")
        group_node.node_tree = group_tree
        action = bpy.data.actions.new(prefix + "Action")
        obj.animation_data_create().action = action
        mesh.materials.append(material)

        def cleanup():
            if obj.name in bpy.data.objects:
                bpy.data.objects.remove(obj, do_unlink=True)
            if mesh.name in bpy.data.meshes:
                bpy.data.meshes.remove(mesh, do_unlink=True)
            if material.name in bpy.data.materials:
                bpy.data.materials.remove(material, do_unlink=True)
            if group_tree.name in bpy.data.node_groups:
                bpy.data.node_groups.remove(group_tree, do_unlink=True)
            if image.name in bpy.data.images:
                bpy.data.images.remove(image, do_unlink=True)
            if action.name in bpy.data.actions:
                bpy.data.actions.remove(action, do_unlink=True)

        self.addCleanup(cleanup)
        return scene, obj, mesh, material, image, group_tree, action, tex, bsdf

    def test_non_object_id_renames_keep_guarded_bake_inputs_valid(self):
        """Identity-preserving renames of held non-object, non-collection IDs never invalidate a
        guarded bake's inputs, while preserving Blender's own depsgraph updates and still rejecting
        real parameter edits."""
        from _bpy import _angelo_jobs

        scene, _obj, mesh, material, image, group_tree, action, _tex, bsdf = self._guarded_bake_scene("KeepInputs")
        depsgraph = bpy.context.evaluated_depsgraph_get()
        job_id = "bake-rename-keeps-inputs"
        self.assertTrue(_angelo_jobs.bake_inputs(job_id, "OPEN", scene=scene))
        self.addCleanup(_angelo_jobs.bake_inputs, job_id, "CLOSE")
        self.assertTrue(_angelo_jobs.bake_inputs(job_id, "VERIFY"))

        material.name = "KeepInputsMaterialRenamed"
        self.assertTrue(_angelo_jobs.bake_inputs(job_id, "VERIFY"))
        material.rename("KeepInputsMaterialDirect")
        self.assertTrue(_angelo_jobs.bake_inputs(job_id, "VERIFY"))

        image.name = "KeepInputsImageRenamed"
        self.assertTrue(_angelo_jobs.bake_inputs(job_id, "VERIFY"))
        image.rename("KeepInputsImageDirect")
        self.assertTrue(_angelo_jobs.bake_inputs(job_id, "VERIFY"))

        action.name = "KeepInputsActionRenamed"
        self.assertTrue(_angelo_jobs.bake_inputs(job_id, "VERIFY"))
        action.rename("KeepInputsActionDirect")
        self.assertTrue(_angelo_jobs.bake_inputs(job_id, "VERIFY"))

        group_tree.name = "KeepInputsGroupRenamed"
        self.assertTrue(_angelo_jobs.bake_inputs(job_id, "VERIFY"))
        mesh.name = "KeepInputsMeshRenamed"
        self.assertTrue(_angelo_jobs.bake_inputs(job_id, "VERIFY"))

        # Blender's own depsgraph tags stay intact: evaluated data-blocks reflect the new names.
        depsgraph.update()
        self.assertEqual(material.evaluated_get(depsgraph).name, "KeepInputsMaterialDirect")
        self.assertEqual(image.evaluated_get(depsgraph).name, "KeepInputsImageDirect")
        self.assertEqual(action.evaluated_get(depsgraph).name, "KeepInputsActionDirect")
        self.assertEqual(mesh.evaluated_get(depsgraph).name, "KeepInputsMeshRenamed")

        # Real shader/material edits still invalidate guarded bake inputs.
        bsdf.inputs["Roughness"].default_value = 0.25
        self.assertFalse(_angelo_jobs.bake_inputs(job_id, "VERIFY"))

    def test_object_and_subdata_renames_invalidate_guarded_bake_inputs(self):
        """Object (ID_OB) renames and non-ID sub-data renames still mark guarded bake inputs changed."""
        from _bpy import _angelo_jobs

        cases = (
            ("object_rna_name", lambda obj, _mesh, _tex: setattr(obj, "name", "RenamedObjRNA")),
            ("object_bke_rename", lambda obj, _mesh, _tex: obj.rename("RenamedObjBKE")),
            ("uv_map_name", lambda _obj, mesh, _tex: setattr(mesh.uv_layers[0], "name", "UVRenamed")),
            ("shader_node_name", lambda _obj, _mesh, tex: setattr(tex, "name", "TexNodeRenamed")),
        )
        for label, mutate in cases:
            with self.subTest(case=label):
                scene, obj, mesh, _material, _image, _group, _action, tex, _bsdf = self._guarded_bake_scene(
                    "Inv_" + label)
                job_id = "bake-rename-invalidates-" + label
                self.assertTrue(_angelo_jobs.bake_inputs(job_id, "OPEN", scene=scene))
                self.addCleanup(_angelo_jobs.bake_inputs, job_id, "CLOSE")
                self.assertTrue(_angelo_jobs.bake_inputs(job_id, "VERIFY"))
                mutate(obj, mesh, tex)
                self.assertFalse(_angelo_jobs.bake_inputs(job_id, "VERIFY"))

    def _ordered_collection_gn_scene(self, prefix):
        """A Geometry Nodes modifier picking fixed Instance Index 0 from a parent collection whose
        two child collections hold distinguishable meshes (3 verts at z=1 vs 4 verts at z=2)."""
        scene = bpy.context.scene
        src_mesh = bpy.data.meshes.new(prefix + "Mesh")
        src_mesh.from_pydata([(0.0, 0.0, 0.0)], [], [])
        obj = bpy.data.objects.new(prefix + "Object", src_mesh)

        host = bpy.data.collections.new(prefix + "Host")
        scene.collection.children.link(host)
        host.objects.link(obj)

        parent = bpy.data.collections.new(prefix + "Parent")
        scene.collection.children.link(parent)
        child_a = bpy.data.collections.new(prefix + "A")
        child_b = bpy.data.collections.new(prefix + "B")
        parent.children.link(child_a)
        parent.children.link(child_b)

        mesh_a = bpy.data.meshes.new(prefix + "MeshA")
        mesh_a.from_pydata([(0.0, 0.0, 1.0), (1.0, 0.0, 1.0), (0.0, 1.0, 1.0)], [], [(0, 1, 2)])
        obj_a = bpy.data.objects.new(prefix + "ObjA", mesh_a)
        child_a.objects.link(obj_a)

        mesh_b = bpy.data.meshes.new(prefix + "MeshB")
        mesh_b.from_pydata(
            [(0.0, 0.0, 2.0), (1.0, 0.0, 2.0), (1.0, 1.0, 2.0), (0.0, 1.0, 2.0)], [], [(0, 1, 2, 3)])
        obj_b = bpy.data.objects.new(prefix + "ObjB", mesh_b)
        child_b.objects.link(obj_b)

        tree = bpy.data.node_groups.new(prefix + "GeoNodes", "GeometryNodeTree")
        tree.interface.new_socket("Geometry", in_out='INPUT', socket_type='NodeSocketGeometry')
        tree.interface.new_socket("Geometry", in_out='OUTPUT', socket_type='NodeSocketGeometry')
        group_in = tree.nodes.new("NodeGroupInput")
        group_out = tree.nodes.new("NodeGroupOutput")

        cinfo = tree.nodes.new("GeometryNodeCollectionInfo")
        cinfo.inputs["Collection"].default_value = parent
        cinfo.inputs["Separate Children"].default_value = True
        inst = tree.nodes.new("GeometryNodeInstanceOnPoints")
        inst.inputs["Pick Instance"].default_value = True
        inst.inputs["Instance Index"].default_value = 0
        realize = tree.nodes.new("GeometryNodeRealizeInstances")
        tree.links.new(group_in.outputs["Geometry"], inst.inputs["Points"])
        tree.links.new(cinfo.outputs["Instances"], inst.inputs["Instance"])
        tree.links.new(inst.outputs["Instances"], realize.inputs["Geometry"])
        tree.links.new(realize.outputs["Geometry"], group_out.inputs["Geometry"])

        mod = obj.modifiers.new(prefix + "Nodes", 'NODES')
        mod.node_group = tree

        def cleanup():
            for each in (obj, obj_a, obj_b):
                if each.name in bpy.data.objects:
                    bpy.data.objects.remove(each, do_unlink=True)
            for each in (src_mesh, mesh_a, mesh_b):
                if each.name in bpy.data.meshes:
                    bpy.data.meshes.remove(each, do_unlink=True)
            if tree.name in bpy.data.node_groups:
                bpy.data.node_groups.remove(tree, do_unlink=True)
            for col in (child_a, child_b, parent, host):
                if col.name in bpy.data.collections:
                    bpy.data.collections.remove(col, do_unlink=True)

        self.addCleanup(cleanup)
        return scene, obj, host, child_a

    def _evaluated_mesh_signature(self, obj, depsgraph, *, force_reexec=False):
        if force_reexec:
            obj.update_tag()
        depsgraph.update()
        eval_obj = obj.evaluated_get(depsgraph)
        eval_mesh = eval_obj.to_mesh()
        try:
            z = round(eval_mesh.vertices[0].co.z, 3) if eval_mesh.vertices else None
            return len(eval_mesh.vertices), z
        finally:
            eval_obj.to_mesh_clear()

    def test_unchanged_object_and_collection_names_keep_guarded_bake_inputs_valid(self):
        """Confirming an unchanged name on a held object or collection (via RNA or BKE_id_rename)
        never invalidates guarded bake inputs."""
        from _bpy import _angelo_jobs

        scene, obj, host, _child_a = self._ordered_collection_gn_scene("ColUnchanged_")
        job_id = "bake-unchanged-name"
        self.assertTrue(_angelo_jobs.bake_inputs(job_id, "OPEN", scene=scene))
        self.addCleanup(_angelo_jobs.bake_inputs, job_id, "CLOSE")
        self.assertTrue(_angelo_jobs.bake_inputs(job_id, "VERIFY"))

        host.name = host.name
        self.assertTrue(_angelo_jobs.bake_inputs(job_id, "VERIFY"))
        host.rename(host.name)
        self.assertTrue(_angelo_jobs.bake_inputs(job_id, "VERIFY"))

        obj.name = obj.name
        self.assertTrue(_angelo_jobs.bake_inputs(job_id, "VERIFY"))
        obj.rename(obj.name)
        self.assertTrue(_angelo_jobs.bake_inputs(job_id, "VERIFY"))

    def test_collection_renames_always_invalidate_guarded_bake_inputs(self):
        """Held collection (ID_GR) renames always invalidate guarded bake inputs (both name-ordered
        Geometry Nodes consumers where the sampled output flips and plain containing collections)
        while updating the depsgraph."""
        from _bpy import _angelo_jobs

        cases = (
            ("cosmetic_host_rna", lambda host, _child: setattr(host, "name", "CosmHostRenamed")),
            ("cosmetic_host_bke", lambda host, _child: host.rename("CosmHostDirect")),
            ("collection_info_separate_children", lambda _host, child: setattr(child, "name", "ColInv_ordered_Z")),
        )
        for label, mutate in cases:
            with self.subTest(case=label):
                prefix = "ColInv_ordered_" if label == "collection_info_separate_children" else ("ColInv_" + label + "_")
                scene, obj, host, child_a = self._ordered_collection_gn_scene(prefix)
                depsgraph = bpy.context.evaluated_depsgraph_get()
                before_sig = self._evaluated_mesh_signature(obj, depsgraph)
                self.assertEqual(before_sig, (3, 1.0))

                job_id = "bake-col-rename-" + label
                self.assertTrue(_angelo_jobs.bake_inputs(job_id, "OPEN", scene=scene))
                self.addCleanup(_angelo_jobs.bake_inputs, job_id, "CLOSE")
                self.assertTrue(_angelo_jobs.bake_inputs(job_id, "VERIFY"))

                mutate(host, child_a)
                self.assertFalse(_angelo_jobs.bake_inputs(job_id, "VERIFY"))

                depsgraph.update()
                target_col = host if label.startswith("cosmetic_") else child_a
                self.assertEqual(target_col.evaluated_get(depsgraph).name, target_col.name)
                # Cycles builds a fresh render depsgraph per bake step; re-evaluating the modifier
                # proves the sampled mesh flips from child_a to child_b when child_a renames A -> Z.
                after_sig = self._evaluated_mesh_signature(obj, depsgraph, force_reexec=True)
                if label == "collection_info_separate_children":
                    self.assertEqual(after_sig, (4, 2.0))
                else:
                    self.assertEqual(after_sig, (3, 1.0))


if __name__ == "__main__":
    arguments = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    receipt = Path(arguments[0]) if arguments else Path(os.environ["ANGELO_QA_DIR"]) / "bake-output-safety.json"
    receipt.parent.mkdir(parents=True, exist_ok=True)
    result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(NativeSafetyTests))
    receipt.write_text(json.dumps({"success": result.wasSuccessful(), "tests": result.testsRun,
                                   "failures": len(result.failures), "errors": len(result.errors),
                                   "scope": "native images and compositor admission; no renderer or bake job",
                                   "blender": bpy.app.version_string}, indent=2) + "\n")
    if not result.wasSuccessful():
        raise AssertionError("Native bake/output safety checks failed; see the receipt and process log")
