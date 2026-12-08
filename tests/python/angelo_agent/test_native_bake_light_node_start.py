# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Exercise bake admission, queue startup, and separate or shared output planning on stand-in Blender data."""

import suite_isolation  # noqa: F401  First (provider isolation); also next_session_uid for stubs.

import tempfile
import unittest
import weakref
from concurrent.futures import Future
from contextlib import nullcontext
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest import mock

import numpy

from addon_stand_in_import import import_against_stand_ins
from angelo_agent import approvals, stale_binding
from package_isolation import stubbed_modules
from test_native_bake_light_node_card import Materials, material, socket
import angelo_agent

GIB = 2 ** 30


class StartTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.bpy = mock.MagicMock()
        self.bpy.data.materials = Materials()
        with stubbed_modules({"mathutils": mock.MagicMock()}):
            (self.job, self.manager, self.runners, self.store, self.fluid, self.spec, self.atlas,
             self.emit, self.materials, self.host) = import_against_stand_ins(self.bpy, [
                "job_bake_maps", "job_manager", "job_runners", "job_store", "job_fluid", "job_spec",
                "bake_maps_atlas_job", "bake_maps_emit", "bake_maps_job_materials", "job_host"])
        actual = (self.job.bake_maps_plan, self.job.steps, self.job.bake_maps_nodes, self.job.edit_tool_hold,
                  self.spec, self.fluid, self.atlas, self.materials, self.job.bake_maps_facts)
        self.enterContext(stubbed_modules({"bpy": self.bpy, **{m.__name__: m for m in actual}}))
        self.enterContext(mock.patch.multiple(angelo_agent, create=True,
                                              **{m.__name__.split(".")[-1]: m for m in actual}))
        self.memory = self.enterContext(mock.patch.object(self.fluid, "physical_memory", return_value=None))
        self.enterContext(mock.patch.object(self.runners.job_outputs, "admit_output", return_value=self.folder / "maps"))
        self.enterContext(mock.patch.object(self.job.targets, "check_target"))
        self.enterContext(mock.patch.object(self.job.targets, "check_sources"))
        self.enterContext(mock.patch.object(self.job.bake_maps_plan, "_check_materials"))
        # No Blender job runs here: the stand-ins have no job status to ask (test_native_bake_writers checks it).
        self.enterContext(mock.patch.object(self.job.bake_maps_plan, "check_writers"))
        self.enterContext(mock.patch.object(self.job.bake_maps_plan, "uv_tiles", side_effect=lambda target: target.tiles))
        self.enterContext(mock.patch.object(self.job.bake_maps_plan.graph, "analyse",
                                            return_value={"values": {}, "approximated": (), "displacement": None}))
        self.enterContext(mock.patch.object(self.job.steps, "multi_pass", return_value=True))
        scene = SimpleNamespace(session_uid=1, get=lambda key: None, cycles=SimpleNamespace(samples=8, device="CPU"),
                                render=SimpleNamespace(bake=SimpleNamespace(cage_extrusion=0, max_ray_distance=0)))
        self.window = SimpleNamespace(scene=scene, view_layer=SimpleNamespace(name="ViewLayer", material_override=None))
        self.workspace = SimpleNamespace(root=self.folder)

    def target(self, name, paint, tiles=()):
        self.bpy.data.materials[paint.name] = paint
        uv_layers = SimpleNamespace(active=SimpleNamespace(name="UVMap"))
        target = SimpleNamespace(name=name, material_slots=[SimpleNamespace(material=paint)],
                                 tiles=list(tiles), data=SimpleNamespace(uv_layers=uv_layers),
                                 angelo_bake_transform_usable=lambda inverse=True: True)
        target.session_uid = suite_isolation.next_session_uid()
        return target

    def runner(self, targets, *, approved_outputs=None, **settings):
        request = self.spec.validate_job("angelo_job_start", {
            "kind": "BAKE_MAPS", "output": "maps", "resolution": [8, 8], "maps": [], "margin": 0,
            "targets": ["scn:" + "a" * 32 + f":{i + 1}" for i in range(len(targets))], **settings,
        }, person=True)
        return self.job.TextureSetRunner(self.window, request, self.workspace, targets, approved_outputs=approved_outputs)

    def queue_and_start(self, runner, edit):
        manager = self.manager.JobManager(self.store.JobStore(self.folder / "jobs.json"))
        with mock.patch.object(self.job.edit_tool_hold, "running", return_value=True):
            record = manager.submit("chat", "call", runner.request, runner)
        self.assertEqual(record["status"], "queued")
        edit()
        with (mock.patch.object(self.job.edit_tool_hold, "running", return_value=False),
              mock.patch.object(self.job.edit_tool_hold, "refuse_under"),
              mock.patch.object(self.manager, "_angelo_started", return_value=nullcontext()),
              mock.patch.object(self.runners, "native"),
              mock.patch.object(self.runners.render_extensions, "recheck"),
              mock.patch.object(self.runners.job_outputs, "Staging") as staging,
              mock.patch.object(runner, "_start") as launch):
            manager.poll()
        return record, staging, launch

    def assert_stale_before_staging(self, record, staging, launch, reason):
        self.assertEqual(record["status"], "failed")
        self.assertEqual(record["receipt"]["error_code"], "STALE_REVISION")
        self.assertIs(record["receipt"]["scene_changed"], False)
        self.assertEqual(record["reason"], reason)
        staging.assert_not_called()
        launch.assert_not_called()

    def agent_call(self, targets, **settings):
        """Build a real runner for each host admission against the stand-in scene."""
        manager = SimpleNamespace(admit=mock.Mock(), queue=["j1"], locks_interface=lambda: False,
                                  submit=mock.Mock(return_value={"id": "j1", "status": "queued"}))
        ui = ModuleType("angelo_agent.job_ui")
        ui.manager = lambda: manager
        self.enterContext(stubbed_modules({ui.__name__: ui}))
        self.enterContext(mock.patch.object(angelo_agent, "job_ui", ui, create=True))

        def admit(_controller, _window, arguments, *, bake_outputs=None):
            runner = self.runner(targets, approved_outputs=bake_outputs, **arguments)
            return runner.request, runner

        self.enterContext(mock.patch.object(self.host, "_admit", side_effect=admit))
        call = SimpleNamespace(id="call", name="angelo_job_start", precondition=None,
                               arguments=dict(kind="BAKE_MAPS", **settings))
        controller = SimpleNamespace(files=self.workspace, state={"id": "chat"}, executing_call=None,
                                     pending={call.id: call})
        arguments = controller, self.window, call.name, call.arguments
        call.precondition = self.host.precondition(*arguments)
        controller.executing_call = call
        return call, manager, arguments

    def test_agent_rejects_replacement_identities_with_identical_display_facts(self):
        for replaced in ("material", "renamed_material", "node", "group", "node_at_the_same_address"):
            with self.subTest(replaced=replaced):
                output = socket("Direction", "VectorSocket", kind="VECTOR")
                paint = material("Coating", "Sweep", [output])
                node = paint.node_tree.nodes.active
                node.node_tree = SimpleNamespace(name="Pattern", session_uid=61)
                node.angelo_identifier = 5   # Its identifier in its tree, as Blender's Node has it.
                target = self.target("Panel", paint, [1003, 1012])
                call, manager, arguments = self.agent_call(
                    [target], node_maps=[{"material": paint.name, "node": node.name, "output": output.identifier}])
                replacement = material(paint.name, node.name, [output])
                replacement.node_tree.nodes.active.node_tree = node.node_tree
                if replaced in {"material", "renamed_material"}:
                    # The material UID still distinguishes a replacement if a node address is reused.
                    replacement.node_tree.nodes.active.as_pointer = node.as_pointer
                    if replaced == "renamed_material":
                        paint.name = "Polished Coating"
                        self.bpy.data.materials[paint.name] = paint
                    self.bpy.data.materials[replacement.name] = target.material_slots[0].material = replacement
                elif replaced == "node":
                    paint.node_tree.nodes = replacement.node_tree.nodes
                elif replaced == "node_at_the_same_address":
                    # Deleted and replaced by a same-named node Blender put at the old one's address: its identifier
                    # in the tree (Node.angelo_identifier) differs (review r5 S5).
                    fresh = replacement.node_tree.nodes.active
                    fresh.as_pointer, fresh.angelo_identifier = node.as_pointer, 9
                    paint.node_tree.nodes = replacement.node_tree.nodes
                else:
                    node.node_tree = SimpleNamespace(name="Pattern", session_uid=82)
                with self.assertRaises(self.spec.JobRequestError) as caught:
                    self.host.precondition(*arguments)
                self.assertEqual(caught.exception.code, "STALE_REVISION")
                result = self.host.execute(*arguments)
                self.assertEqual(result["error"], str(caught.exception))
                self.assertEqual(result["error_code"], "STALE_REVISION")
                self.assertIs(result["scene_changed"], False)
                manager.submit.assert_not_called()

    def test_a_new_linked_namesake_and_rename_leave_the_approved_uid_admitted(self):
        paint = material("Ivory", "Noise", [socket("Color", "Color", kind="RGBA")])
        target = self.target("Panel", paint)
        call, manager, arguments = self.agent_call([target], node_maps=[{"material": "Ivory", "node": "Noise"}])
        namesake = material("Ivory", "Noise", [])
        namesake.library = SimpleNamespace(name="Finish Library.blend")
        self.bpy.data.materials["linked"] = namesake
        self.assertTrue(stale_binding.same(call.precondition, self.host.precondition(*arguments)))
        paint.name = "Warm White"
        self.bpy.data.materials[paint.name] = paint
        self.bpy.data.materials["Ivory"] = namesake
        current = self.host.precondition(*arguments)
        self.assertTrue(stale_binding.same(call.precondition, current))
        self.assertEqual(current.shown["node_maps"][0]["material"], paint.name)
        self.assertEqual(self.host.execute(*arguments)["status"], "queued")
        submitted = manager.submit.call_args.args[3]
        (choice, _name), = self.job.bake_maps_nodes.bound_maps(submitted.node_bindings)
        self.assertEqual(choice.material_uid, paint.session_uid)

    def test_agent_submission_carries_the_approved_binding_and_refuses_a_changed_atlas_file(self):
        paint = material("Stone", "Tint", [socket("Color", "Color", kind="RGBA")])
        targets = [self.target("Upper Shell", paint, [1003]), self.target("Lower Shell", paint, [1012, 1032])]
        call, manager, arguments = self.agent_call(
            targets, atlas=True, node_maps=[{"material": paint.name, "node": "Tint"}])
        approved_bindings, approved_files = call.precondition.bake_outputs
        self.assertEqual(approved_files, tuple(f"Upper_Shell_TintColor.{tile}.png" for tile in (1003, 1012, 1032)))
        self.assertEqual(approvals.review_arguments(call)["_facts"]["files"], 3)
        self.assertTrue(stale_binding.same(call.precondition, self.host.precondition(*arguments)))
        self.assertEqual(self.host.execute(*arguments)["status"], "queued")
        submitted = manager.submit.call_args.args[3]
        self.assertIs(submitted.node_bindings, approved_bindings)
        self.assertIs(submitted.output_files, approved_files)

        targets[1].tiles[-1] = 1042
        with self.assertRaisesRegex(self.spec.JobRequestError, "filenames changed"):
            self.host.precondition(*arguments)
        self.assertEqual(self.host.execute(*arguments), {
            "error": self.job.bake_maps_facts.FILES_CHANGED, "error_code": "STALE_REVISION", "scene_changed": False})
        manager.submit.assert_called_once()

    def test_reordered_default_socket_is_refused_before_staging(self):
        outputs = [socket("Factor", "MaskOne"), socket("Factor", "MaskTwo")]
        paint = material("Paint", "Group", outputs)
        runner = self.runner([self.target("Panel", paint)], node_maps=[{"material": "Paint", "node": "Group"}])
        admitted_plans = runner.plans
        record, staging, launch = self.queue_and_start(runner, outputs.reverse)
        self.assertEqual(record["status"], "failed")
        self.assertEqual(record["receipt"]["error_code"], "STALE_REVISION")
        self.assertIs(record["receipt"]["scene_changed"], False)
        self.assertIn("node's outputs changed since approval", record["reason"])
        self.assertEqual(record["detail"]["node_maps"][0]["output_identifier"], "MaskOne")
        self.assertIs(runner.plans, admitted_plans)
        staging.assert_not_called()
        launch.assert_not_called()

    def test_running_record_uses_facts_captured_before_launch_changes_the_socket(self):
        output = socket("Mask", "MaskSocket")
        paint = material("Concrete", "Edge Wear", [output])
        runner = self.runner([self.target("Trim", paint)], node_maps=[{"material": paint.name, "node": "Edge Wear"}])
        manager = self.manager.JobManager(self.store.JobStore(self.folder / "jobs.json"))
        with (mock.patch.object(self.job.edit_tool_hold, "running", return_value=False),
              mock.patch.object(self.job.edit_tool_hold, "refuse_under"),
              mock.patch.object(self.manager, "_angelo_started", return_value=nullcontext()),
              mock.patch.object(self.runners, "native"),
              mock.patch.object(self.runners.render_extensions, "recheck"),
              mock.patch.object(self.runners.job_outputs, "Staging"),
              mock.patch.object(runner, "_start", side_effect=lambda: setattr(output, "enabled", False))):
            record = manager.submit("chat", "call", runner.request, runner)
        self.assertEqual(record["status"], "running")
        self.assertEqual(record["detail"]["node_maps"][0]["output"], "Mask")
        self.assertIs(manager.active(), record)

    def test_explicit_socket_survives_reordering_but_a_changed_filename_or_missing_socket_refuses(self):
        for edit, explicit_name, expected in (("reorder", None, "running"), ("rename", None, "failed"),
                                              ("rename", "StableMap", "running"), ("disable", None, "failed")):
            with self.subTest(edit=edit, explicit_name=explicit_name):
                selected, other = socket("Rate", "RateSocket"), socket("Mask", "MaskSocket")
                outputs = [other, selected]
                paint = material("Coating", "Layer", outputs)
                asked = {"material": paint.name, "node": "Layer", "output": selected.identifier}
                if explicit_name:
                    asked["name"] = explicit_name
                runner = self.runner([self.target("Arm", paint)], node_maps=[asked])
                changes = {"reorder": outputs.reverse, "rename": lambda: setattr(selected, "name", "Blend Rate"),
                           "disable": lambda: setattr(selected, "enabled", False)}
                record, staging, launch = self.queue_and_start(runner, changes[edit])
                self.assertEqual(record["status"], expected, record["reason"])
                if expected == "failed":
                    self.assertEqual(record["receipt"]["error_code"], "STALE_REVISION")
                    staging.assert_not_called()
                    launch.assert_not_called()
                else:
                    staging.assert_called_once()
                    launch.assert_called_once()
                    self.assertEqual(record["detail"]["node_maps"][0]["output_identifier"], selected.identifier)

    def test_replacing_a_group_with_the_same_vector_socket_refuses_a_queued_start(self):
        paint = material("Weave", "Strand Direction", [socket("Direction", "Socket_6", kind="VECTOR")])
        node = paint.node_tree.nodes.active
        node.node_tree = SimpleNamespace(name="Weave Pattern", session_uid=153,
                                         library=SimpleNamespace(filepath="//weave.blend"))
        target = self.target("Fabric", paint)
        settings = {"node_maps": [{"material": paint.name, "node": node.name, "output": "Socket_6"}]}
        runner = self.runner([target], **settings)
        approved = runner.describe()

        def replace_group():
            node.node_tree = SimpleNamespace(name="Weave Pattern", session_uid=248,
                                             library=SimpleNamespace(filepath="//other-weave.blend"))
            node.outputs = [socket("Direction", "Socket_6", kind="VECTOR")]

        attempted = self.queue_and_start(runner, replace_group)
        self.assert_stale_before_staging(*attempted, self.job.bake_maps_nodes.OUTPUTS_CHANGED)
        current = self.runner([target], **settings)
        self.assertNotEqual(runner.node_bindings, current.node_bindings)
        self.assertEqual(current.describe(), approved)

    def test_moving_a_node_map_to_another_tiled_target_changes_the_approved_exr_paths(self):
        paint = material("Brushed Alloy", "Sweep", [socket("Color", "Color", kind="RGBA")])
        plain = material("Plain Alloy", "Tint", [])
        first = self.target("Collar L", paint, [1003, 1012])
        second = self.target("Collar-R", plain, [1022, 1034])
        settings = {"node_maps": [{"material": paint.name, "node": "Sweep", "name": "Brush"}],
                    "light_maps": [{"map": "SHADOW"}], "format": "OPEN_EXR"}
        runner = self.runner([first, second], **settings)
        approved = runner.output_files

        def move_material():
            first.material_slots[0].material, second.material_slots[0].material = plain, paint

        attempted = self.queue_and_start(runner, move_material)
        self.assert_stale_before_staging(*attempted, self.job.bake_maps_facts.FILES_CHANGED)
        changed = self.runner([first, second], **settings)
        self.assertEqual(changed.node_bindings, runner.node_bindings)
        self.assertEqual(runner.output_files, approved)
        self.assertEqual(len(changed.output_files), len(approved))
        self.assertEqual(set(approved) - set(changed.output_files), {"Collar_L_Brush.1003.exr", "Collar_L_Brush.1012.exr"})
        self.assertEqual(set(changed.output_files) - set(approved), {"Collar-R_Brush.1022.exr", "Collar-R_Brush.1034.exr"})

    def test_renaming_a_target_changes_its_approved_png_path(self):
        paint = material("Stone", "Tint", [socket("Color", "Color", kind="RGBA")])
        target = self.target("Trim", paint)
        runner = self.runner([target], node_maps=[{"material": paint.name, "node": "Tint"}])
        self.assertEqual(runner.output_files, ("Trim_TintColor.png",))
        attempted = self.queue_and_start(runner, lambda: setattr(target, "name", "Cap"))
        self.assert_stale_before_staging(*attempted, self.job.bake_maps_facts.FILES_CHANGED)

    def test_replacing_one_atlas_tile_refuses_start_with_the_same_file_count(self):
        paint = material("Stone", "Tint", [socket("Color", "Color", kind="RGBA")])
        first = self.target("Upper Shell", paint, [1003])
        second = self.target("Lower Shell", paint, [1012, 1032])
        shared = self.runner([first, second], atlas=True, node_maps=[{"material": paint.name, "node": "Tint"}])
        self.assertEqual(shared.output_files, tuple(f"Upper_Shell_TintColor.{tile}.png" for tile in (1003, 1012, 1032)))
        attempted = self.queue_and_start(shared, lambda: setattr(second, "tiles", [1012, 1042]))
        self.assert_stale_before_staging(*attempted, self.job.bake_maps_facts.FILES_CHANGED)

    def light_request(self, size, tiles):
        paint = material("Receiver Paint", "Color", [])
        targets = [self.target(f"Receiver {index}", paint, numbers) for index, numbers in enumerate(tiles)]
        settings = {"atlas": True, "resolution": size, "light_maps": [{"map": "GLOSSY"}, {"map": "SHADOW"}]}
        return targets, settings

    def light_estimates(self, targets, settings):
        runner = self.runner(targets, **settings)
        size = settings["resolution"]
        storage = runner.atlas.storage
        reserve = storage.resident + storage.merge

        def peak():
            return max(self.job.steps.memory_needed([plan], size) +
                       size[0] * size[1] * max(1, len(plan.tiles)) * len(plan.steps) for plan in runner.plans)

        batch = peak()
        self.job.steps.fit_lights(runner.plans, size, memory=1)
        serial = peak()
        self.assertLess(serial, batch)
        return batch, serial, reserve

    def assert_serial_set(self, runner, expected_need, memory):
        for plan in runner.plans:
            # Ignore the shared atlas's core-coverage bake. Each lighting map keeps its own single-map step.
            lights = [self.job.steps.passes(step) for step in plan.steps
                      if step.bake_type in {self.job.steps.LIGHTS, "GLOSSY", "SHADOW"}]
            self.assertEqual(lights, [1, 1])
        self.assertEqual(runner.budget, max(self.job.MEMORY_SHARE * memory, expected_need))

    def test_four_4k_tiles_on_a_16_gib_host_fit_only_if_the_full_serial_estimate_does(self):
        targets, settings = self.light_request([4096, 4096], [[1001, 1002, 1003, 1004]] * 2)
        batch, serial, reserve = self.light_estimates(targets, settings)
        memory = self.memory.return_value = 16 * GIB
        self.assertGreater(batch + reserve, memory)
        # Native lighting coverage raises both estimates. Refuse only if even the split set exceeds the host.
        if serial + reserve > memory:
            with self.assertRaisesRegex(self.job.JobRequestError, r"this computer has 16\.0 GiB") as caught:
                self.runner(targets, **settings)
            self.assertEqual(caught.exception.code, "LIMIT_EXCEEDED")
        else:
            self.assert_serial_set(self.runner(targets, **settings), serial + reserve, memory)

    def test_tall_tiles_split_when_the_batch_alone_fits_but_its_atlas_does_not(self):
        targets, settings = self.light_request([2048, 4096], [[1001, 1004, 1012], [1002, 1013, 1021]])
        batch, serial, reserve = self.light_estimates(targets, settings)
        memory = self.memory.return_value = max(batch, serial + reserve)
        self.assertLess(memory, batch + reserve)
        self.assert_serial_set(self.runner(targets, **settings), serial + reserve, memory)
        self.memory.return_value = batch + reserve
        runner = self.runner(targets, **settings)
        self.assertTrue(all(any(self.job.steps.passes(s) == 2 for s in plan.steps) for plan in runner.plans))

    def test_atlas_growth_and_preparation_are_admitted_against_the_whole_tile_union(self):
        for size, margin in (([4096, 4096], 0), ([3072, 1536], 7)):
            with self.subTest(size=size, margin=margin):
                tiles = [list(range(1002 + 3 * index, 1005 + 3 * index)) for index in range(16)]
                if margin:
                    for numbers in tiles:
                        numbers.insert(0, 1001)   # The rectangular case has both shared and disjoint tiles.
                targets, settings = self.light_request(size, tiles)
                settings.update(margin=margin)
                self.memory.return_value = None
                storage = self.runner(targets, **settings).atlas.storage
                tile = size[0] * size[1]
                union = tile * len(set().union(*tiles))
                intp = numpy.dtype(numpy.intp).itemsize
                self.assertEqual(storage.resident, union * (2 * (3 * 4 + 1) + 1))
                self.assertEqual(storage.merge, tile * (2 * max(map(len, tiles)) + 2 + 3 * 4 + 2 * intp))
                self.assertEqual(storage.writing, union * (2 * 3 * 4 + self.job.bake_maps_write.PREPARE_TEXEL_BYTES))
                # W-19: grow memory counted once, in the growth phase, at its measured peak (bake_maps_atlas's
                # GROW_TEXEL_BYTES 32 and GROW_APPLY_COMPONENT_BYTES 5; test_native_bake_atlas_grow_memory): two
                # cached arrays' int64 per grown texel per array key, then the larger of one grow's workspace and
                # applying it (3 components). No margin: only the filled mask's hashed copy.
                # Review r37: plus a border term, 10 B a texel of the one-texel ring around the tile.
                workspace = 32 * tile + 10 * (2 * (size[0] + size[1]) + 4)
                growth = union * 2 * (2 * 8) + max(workspace, 5 * 3 * tile) if margin else tile
                self.assertEqual(storage.growth, growth)
                limit = self.memory.return_value = max(storage.resident + growth, storage.writing)
                self.assertEqual(self.runner(targets, **settings).budget, limit)
                self.memory.return_value -= 1
                with self.assertRaises(self.job.JobRequestError) as caught:
                    self.runner(targets, **settings)
                self.assertEqual(caught.exception.code, "LIMIT_EXCEEDED")

    def test_atlas_releases_each_mask_buffer_after_successful_and_failed_merges(self):
        for failed in (False, True):
            with self.subTest(failed=failed):
                self.assert_mask_hold(failed)

    def assert_mask_hold(self, failed):
        paint = material("Stipple", "Bands", [socket("Near", "Near"), socket("Far", "Far")])
        targets = [self.target("Cabinet Door", paint, [1002, 1013]), self.target("Inset", paint, [1007])]
        requests = [{"material": paint.name, "node": "Bands", "output": output} for output in ("Near", "Far")]
        runner = self.runner(targets, atlas=True, node_maps=requests, resolution=[11, 7])
        atlas, plan = runner.atlas, runner.plans[0]
        packed, coverage = plan.steps
        shape = len(plan.tiles), 7, 11
        pixels = numpy.ones((*shape, 3), dtype=numpy.float32)
        core = numpy.ones((*shape, 1), dtype=numpy.float32)
        masks, core_masks = numpy.ones(shape, dtype=bool), numpy.ones(shape, dtype=bool)
        packed_arrays = {key: list(zip(plan.tiles, pixels[..., component:component + 1]))
                         for component, key in enumerate(packed.key)}
        coverage_arrays = {coverage.key: list(zip(plan.tiles, core))}
        array_bytes = pixels.nbytes + core.nbytes
        read_bytes = array_bytes + masks.nbytes + core_masks.nbytes
        atlas_bytes, merge_bytes = atlas.storage.resident, atlas.storage.merge

        future = Future()
        atlas.pool = mock.Mock()
        atlas.pool.submit.return_value = future
        writer = runner.writer = self.job.WriteQueue(None, atlas_bytes + merge_bytes + 2 * read_bytes)
        runner.sums, runner.queue, runner.overrides = {0: {}}, [(0, coverage)], mock.Mock()

        def complete(arrays, mask):
            runner.run = SimpleNamespace(index=0, masks=list(zip(plan.tiles, mask)), read=lambda: arrays,
                                         undo=lambda: None)
            writer.reserve_bake(read_bytes)
            runner._complete_step()

        with mock.patch.object(runner, "_next"), mock.patch.object(runner, "_note"):
            complete(packed_arrays, masks)
            self.assertEqual(writer.held, pixels.nbytes + masks.nbytes)
            self.assertEqual(writer.peak, read_bytes)   # The hold transferred bytes from the bake reservation.
            runner.queue.pop()
            complete(coverage_arrays, core_masks)

        mask_refs = [weakref.ref(mask) for mask in (masks, core_masks)]
        del masks, core_masks
        work = mock.Mock()
        self.assertEqual(writer.held, atlas_bytes + merge_bytes + read_bytes)
        next_bake = writer.budget - atlas_bytes - merge_bytes - array_bytes
        self.assertTrue(atlas.pump(writer, work))
        self.assertFalse(writer.room(next_bake))  # Would fit if the input masks were omitted.
        self.assertFalse(writer.room(writer.budget - atlas_bytes - read_bytes))  # Or if workspace were omitted.
        self.assertTrue(all(ref() is not None for ref in mask_refs))

        error = RuntimeError("Merge failed")

        def fail_merge(_name, _sums, held_masks, _constants):
            mask = held_masks[packed.key[0]][0][1]
            self.assertEqual(mask.shape, shape[1:])
            raise error

        task, *args = atlas.pool.submit.call_args.args
        with mock.patch.object(atlas.set, "merge", fail_merge) if failed else nullcontext():
            try:
                future.set_result(task(*args))
            except RuntimeError as raised:
                future.set_exception(raised)
        self.assertFalse(atlas.pump(writer, work))
        self.assertIs(atlas.error, error if failed else None)
        self.assertEqual(writer.baking, {self.atlas.KEY: atlas_bytes})
        self.assertEqual(writer.held, atlas_bytes)
        self.assertTrue(writer.room(next_bake))
        self.assertTrue(all(ref() is None for ref in mask_refs))
        work.assert_not_called()
        if failed:
            return

        last_merge, growth = Future(), Future()
        atlas.pool.submit.side_effect = [last_merge, growth]
        last_coverage = numpy.ones((*shape[1:], 1), dtype=numpy.float32)
        writer.hold_for(1, last_coverage.nbytes)
        atlas.merge(1, {coverage.key: [(targets[1].tiles[0], last_coverage)]}, writer)
        self.assertTrue(atlas.pump(writer, work))
        self.assertIsNone(atlas.finishing)
        task, *args = atlas.pool.submit.call_args.args
        last_merge.set_result(task(*args))
        self.assertTrue(atlas.pump(writer, work))
        self.assertEqual(writer.baking, {self.atlas.KEY: atlas_bytes, self.atlas.WORKSPACE: atlas.storage.growth})

        result, = atlas.pool.submit.call_args.args
        sums, facts = result()
        growth.set_result((sums, facts))
        with mock.patch.object(writer, "hand_over") as hand_over:
            self.assertFalse(atlas.pump(writer, work))
        hand_over.assert_called_once_with(self.atlas.KEY, work.return_value)
        self.assertEqual(writer.held, self.job.bake_maps_write.array_bytes(sums))
        self.assertEqual(atlas.set.core, {})

    def test_empty_separate_target_has_no_files_or_material_but_an_atlas_keeps_its_texels(self):
        blank = material("Plain Paint", "Plain Node", [])
        paint = material("Dappled Paint", "Mask", [socket("Vector", "Vec", kind="VECTOR")])
        targets = [self.target("Plain Panel", blank), self.target("Carved Panel", paint)]
        settings = {"node_maps": [{"material": paint.name, "node": "Mask"}], "material": True, "packing": "UNITY"}
        runner = self.runner(targets, **settings)
        empty, held = runner.plans
        channel, = held.channels
        self.assertEqual(empty.channels, [])
        self.assertEqual(runner.describe()["files"], 1)
        self.assertNotIn("material", runner.describe())
        self.assertEqual(self.job.bake_maps_write.widest_file_bytes(
            {"channels": empty.channels, "size": runner.request["resolution"], "request": runner.request}), 0)

        self.bpy.app.handlers.object_bake_complete = []
        self.bpy.app.handlers.object_bake_cancel = []
        runner.overrides = mock.Mock()
        runner.staging = SimpleNamespace(path=self.folder)
        with (stubbed_modules({"_bpy": SimpleNamespace(_angelo_jobs=SimpleNamespace(bake_inputs=lambda *_a, **_kw: True))}),
              mock.patch.object(runner, "_next"), mock.patch.object(self.job.guard_work, "Pool"),
              mock.patch.object(self.job.export_baked, "digests", return_value=("", "")),
              mock.patch.object(self.job, "WriteQueue") as queue):
            runner._start()
        writer = queue.return_value
        writer.hand_over.assert_not_called()
        runner.sums[1][channel] = [(None, numpy.ones((8, 8, 3), dtype=numpy.float32))]
        runner._write(1)
        index, work = writer.hand_over.call_args.args
        self.assertEqual(index, 1)
        entries, facts = self.job.bake_maps_write.write_set(work)
        self.assertEqual(len(entries), 1)
        self.assertTrue((self.folder / entries[0]["file"]).is_file())
        with mock.patch.object(self.materials.bake_maps_material, "create") as create:
            made = runner._materials({1: (entries, facts)})
        create.assert_not_called()
        self.assertEqual([item["target"] for item in made], [target.name for target in targets])
        self.assertTrue(all(item["skipped"] for item in made))

        shared = self.runner(targets, atlas=True, **settings)
        atlas = shared.atlas.set
        self.assertEqual(shared.plans[0].channels, [channel])
        self.assertEqual(shared.describe()["files"], 1)
        values = self.emit._value(SimpleNamespace(material=blank), blank.node_tree,
                                  shared.plans[0].mesh["nodes"][channel], None).rgb
        self.assertEqual(values, (0.0, 0.0, 0.0))
        for plan, columns, rgb in ((shared.plans[0], slice(0, 4), values),
                                   (shared.plans[1], slice(4, 8), (0.1, 0.3, 0.7))):
            coverage = numpy.zeros((8, 8, 1), dtype=numpy.float32)
            coverage[:, columns] = 1.0
            pixels = numpy.empty((8, 8, 3), dtype=numpy.float32)
            pixels[...] = rgb
            atlas.merge(plan.target.name, {"COVERAGE": [(None, coverage)], channel: [(None, pixels)]}, {}, {})
        merged = atlas.result()[0][channel][0][1]
        numpy.testing.assert_array_equal(merged[:, :4], numpy.zeros((8, 4, 3)))
        numpy.testing.assert_allclose(merged[:, 4:], numpy.broadcast_to((0.1, 0.3, 0.7), (8, 4, 3)))


if __name__ == "__main__":
    unittest.main()
