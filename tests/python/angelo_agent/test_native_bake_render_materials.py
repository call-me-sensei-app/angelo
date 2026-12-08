# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A texture set reads the materials its objects render with as the bake evaluates them, pinned in the sources.

doc/angelo/long_jobs.rst, "Node maps". The native bake builds a render graph of the job's view layer, so a modifier
enabled for render only (or a selection switched by Is Viewport) gives faces a material the viewport never shows,
and Cycles shades them with it. Admission, validation and Emit staging read the same render evaluation through
``ViewLayer.angelo_render_materials`` (review r7: they read the viewport graph, and such a face's emission leaked
into a node map). test_blender_bake_modifier_materials proves the values in Blender.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_native_cycles_bake_device_error import body, code, read  # noqa: E402


class RenderMaterialsTests(unittest.TestCase):
    def test_the_query_evaluates_for_render_without_handlers_write_back_or_python(self):
        query = code(body(read("source/blender/makesrna/intern/rna_layer.cc"),
                          "static void rna_ViewLayer_angelo_render_materials("))
        # Every scene the graph reached (background sets too), and only those, synced before evaluation (r19-r21).
        self.assertNotIn("BKE_main_view_layers_synced_ensure", query)
        self.assertLess(query.index("DEG_graph_build_from_ids(depsgraph, {&object->id});"),
                        query.index("BKE_scene_view_layers_synced_ensure(*bmain, id_cast<Scene *>(id));"))
        self.assertLess(query.index("BKE_scene_view_layers_synced_ensure(*bmain, id_cast<Scene *>(id));"),
                        query.index("DEG_evaluate_on_refresh(depsgraph);"))
        self.assertLess(query.index('"Expected a view layer and object of the current file"'),
                        query.index("DEG_graph_new("))
        for part in ("DEG_graph_new(bmain, scene, view_layer, DAG_EVAL_RENDER);",
                     "DEG_disable_visibility_optimization(depsgraph);",
                     "DEG_graph_build_from_ids(depsgraph, {&object->id});",
                     "BKE_angelo_driver_python_hold(depsgraph); DEG_evaluate_on_refresh(depsgraph); "
                     "BKE_angelo_driver_python_hold(nullptr);",
                     "Array<bool> used(BKE_object_material_count_eval(object_eval), false);",
                     "BKE_angelo_bake_mesh_used_material_slots(mesh, used, reached);",
                     "if (used[index]) { add(shaded, BKE_angelo_object_material_shaded(object_eval, index));",
                     "Array<bool> reached(object_eval->totcol, false);",
                     "if (material != nullptr || reached[index]) { add(table, material); }",
                     "material ? int(DEG_get_original(material)->id.session_uid) : 0;",
                     "DEG_graph_free(depsgraph);"):
            self.assertIn(part, query)
        # No depsgraph handlers run and nothing is written back to the original data.
        self.assertNotIn("BKE_scene_graph_update_tagged", query)
        self.assertNotIn("SYNC_WRITEBACK_YES", query)
        self.assertLess(query.index("if (!BLI_thread_is_main())"), query.index("DEG_graph_new("))
        self.assertIn("if ((object->id.tag | id_self->tag) & ID_TAG_COPIED_ON_EVAL)", query)

    def test_faces_slots_are_one_helper_clamped_as_cycles_and_the_image_table(self):
        # Discovery and the bake's own check share one reading of the slots faces use (review r10 M2, M3).
        helper = code(body(read("source/blender/blenkernel/intern/material.cc"),
                           "void BKE_angelo_bake_mesh_used_material_slots("))
        for part in ("mesh == nullptr || mesh->faces_num == 0",
                     '"material_index", bke::AttrDomain::Face, 0);',
                     "shaded[std::clamp<int64_t>(index, 0, shaded.size() - 1)] = true;",
                     "images[std::clamp<int64_t>(index, 0, images.size() - 1)] = true;"):
            self.assertIn(part, helper)
        # The shader of a slot is Cycles' own lookup (find_used_shaders -> BKE_object_material_get), without its write.
        shaded = code(body(read("source/blender/blenkernel/intern/material.cc"),
                           "Material *BKE_angelo_object_material_shaded("))
        for part in ("const int slot_index = std::clamp(index, 0, *len_p - 1);",
                     "const int totcol = std::min<int>(*len_p, ob_eval->totcol);",
                     "if (slot_index < totcol && ob_eval->matbits && ob_eval->matbits[slot_index]) {",
                     "return (materials && *materials) ? (*materials)[slot_index] : nullptr;"):
            self.assertIn(part, shaded)
        self.assertNotIn("ob_eval->totcol =", shaded)
        cycles = code(body(read("intern/cycles/blender/geometry.cpp"), "array<Node *> BlenderSync::find_used_shaders("))
        self.assertIn("BKE_object_material_get(&b_ob, i + 1);", cycles)

    def test_the_hold_and_its_setter_sit_outside_the_python_guard(self):
        # Declared, defined and read outside `#ifdef WITH_PYTHON` (review r10 S3; a source check, not a compile).
        drivers = read("source/blender/blenkernel/intern/fcurve_driver.cc")
        held = drivers.index("static std::atomic<const Depsgraph *> angelo_python_held")
        guarded = drivers.index("static Mutex python_driver_lock;\n#endif\n")
        self.assertLess(guarded, held)
        self.assertLess(held, drivers.index("void BKE_angelo_driver_python_hold("))
        self.assertLess(drivers.index("void BKE_angelo_driver_python_hold("), drivers.index("#ifdef WITH_PYTHON", held))

    def test_a_held_graph_runs_no_python_driver(self):
        drivers = code(read("source/blender/blenkernel/intern/fcurve_driver.cc"))
        python = drivers[drivers.index("static void evaluate_driver_python("):]
        hold = python.index("anim_eval_context->depsgraph == angelo_python_held.load()) { return; }")
        self.assertLess(hold, python.index("BPY_driver_exec("))
        # Simple expressions still evaluate natively first.
        self.assertLess(python.index("driver_try_evaluate_simple_expr("), hold)

    def test_the_bake_evaluates_the_same_way(self):
        source = read("source/blender/editors/object/object_bake_api.cc")
        bake = code(body(source, "static bool bake("))
        self.assertIn("DEG_graph_new(bmain, scene, view_layer, DAG_EVAL_RENDER);", bake)
        self.assertLess(bake.index("Mesh *mesh_eval = BKE_mesh_new_from_object("),
                        bake.index("BKE_angelo_bake_mesh_used_material_slots(mesh_eval, used);"))
        target = code(body(source, "static bool angelo_target_check("))
        self.assertIn("BKE_angelo_bake_mesh_used_material_slots(&mesh, used, reached);", target)

    def test_admission_reads_render_materials_and_the_bake_checks_what_was_staged(self):
        plan = read("scripts/addons_core/angelo_agent/bake_maps_plan.py")
        self.assertIn("shaded, table = view_layer.angelo_render_materials(obj)", plan)   # One evaluation (r11).
        # Never while a job's thread evaluates the file's scenes: refused, retryable (reviews r22, r23), first thing
        # in admission (before the cage's reach) and again before the query.
        self.assertLess(plan.index("check_writers()   # Again here"),
                        plan.index("shaded, table = view_layer.angelo_render_materials(obj)"))
        writers = read("scripts/addons_core/angelo_agent/bake_maps_writers.py")   # test_native_bake_writers.
        self.assertIn("from .bake_maps_writers import check_writers", plan)
        self.assertIn("for kind in tuple(native.running_scene_jobs()):", writers)
        self.assertIn('code="WRITER_BUSY")', writers)
        runner = read("scripts/addons_core/angelo_agent/job_bake_maps.py")
        admit = runner[runner.index("    def admit(self):"):]
        self.assertLess(admit.index("bake_maps_plan.check_writers()"), admit.index("bake_maps_facts.reach("))
        card = read("scripts/addons_core/angelo_agent/bake_maps_card.py")
        self.assertIn('self.refused = getattr(error, "code", None) != "WRITER_BUSY"', card)

    def test_a_busy_file_refuses_admission_and_never_falls_back(self):
        # Behaviour, against stand-ins: a running scene job makes discovery raise WRITER_BUSY before the supplied view
        # layer is asked anything, which the render read never turns into the viewport fallback; a preview that renders
        # copies in its own Main is no writer (reviews r23, r24).
        from unittest import mock
        from addon_stand_in_import import import_against_stand_ins
        bpy = mock.MagicMock()
        plan, spec, writers = import_against_stand_ins(bpy, ["bake_maps_plan", "job_spec", "bake_maps_writers"])

        def jobs(*running):
            fake = types.ModuleType("_bpy")
            fake._angelo_jobs = SimpleNamespace(running_scene_jobs=lambda: running, document_previews=lambda: False)
            return mock.patch.dict(sys.modules, {"bpy": bpy, "_bpy": fake})

        with jobs("OBJECT_BAKE"):
            layer, target = mock.MagicMock(), mock.MagicMock(name_full="Busy", session_uid=1)
            with mock.patch.object(plan, "_viewport_materials") as viewport:
                with self.assertRaises(spec.JobRequestError) as refused:
                    plan._render_read(target, layer, {})
            self.assertEqual(refused.exception.code, "WRITER_BUSY")
            self.assertEqual((layer.mock_calls, target.mock_calls), ([], []))   # Nothing asked of either.
            bpy.context.view_layer.angelo_render_materials.assert_not_called()
            viewport.assert_not_called()
        with jobs("RENDER_PREVIEW"):   # A material preview: its own Main.
            plan.check_writers()

if __name__ == "__main__":
    unittest.main()
