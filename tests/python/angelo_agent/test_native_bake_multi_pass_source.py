# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A multi-pass bake (object.bake's angelo_passes) in one engine session, pinned in the sources.

doc/angelo/long_jobs.rst, "Lighting maps" ("One session for all of them"). Every pass of one object.bake bakes in one
kept render engine, and each must bake what its own bake would: test_blender_bake_light_node_maps proves the values
(one session against one bake each, on a target, from two sources, with margins). This file pins the chain a host
without Blender can read, each link one of the defects that comparison found while the feature was built: the engine
is kept only for the bake's next pass and freed after the last, on every exit; Cycles keeps its sync and device for a
kept engine (render_frame_finish freed them, and the next pass crashed), puts back what a pass set (a Combined
without Emit left emission off for the next), tags the shadow catcher a Shadow pass sets (the change went unseen) and
its bake manager (a second source baked with the first one's index); each engine bake names its images' layers afresh
(a second source's result was dropped); the margin is replayed only where it was found for the same image.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_native_cycles_bake_device_error import body, code, read  # noqa: E402


class EngineTests(unittest.TestCase):
    def test_a_kept_engine_skips_its_update_and_is_freed_by_release(self):
        engine = code(body(read("source/blender/render/intern/engine.cc"), "bool RE_bake_engine("))
        self.assertIn("if (type->update && !(engine->flag & RE_ENGINE_BAKE_SYNCED)) {", engine)
        self.assertIn("engine->flag |= RE_ENGINE_BAKE_SYNCED;", engine)
        self.assertIn("engine->flag &= ~RE_ENGINE_BAKE_KEPT;", engine)
        # Marked before the frame finishes, so the renderer keeps its session for the next pass...
        mark = engine.index("if (kept_engine) { engine->flag |= RE_ENGINE_BAKE_KEPT; }")
        self.assertLess(mark, engine.index("type->render_frame_finish(engine);"))
        # ...the bake's own from creation to release: a kept bake never reads or writes the scene's render engine
        # (re->engine), which a Persistent Data change on the main thread frees (review M2, three times); kept only
        # when it baked, a failed pass freeing it.
        self.assertIn("engine = kept_engine ? *kept_engine : re->engine;", engine)
        self.assertIn("engine = RE_engine_create(type); if (kept_engine == nullptr) { re->engine = engine; }", engine)
        kept = engine[engine.index("if (kept_engine) { engine->flag &= ~RE_ENGINE_RENDERING;"):]
        self.assertNotIn("re->engine", kept[:kept.index("return baked; }")])
        self.assertIn("if (baked) { engine->flag |= RE_ENGINE_BAKE_KEPT; *kept_engine = engine; return baked; }", kept)
        # A stopped bake bakes no further tile.
        self.assertIn("if (RE_engine_test_break(engine)) { break; }", engine)
        release = code(body(read("source/blender/render/intern/engine.cc"), "void RE_bake_engine_release("))
        self.assertIn("*kept_engine = nullptr; engine_depsgraph_free(engine); RE_engine_free(engine);", release)
        keeps = code(body(read("source/blender/render/intern/engine.cc"), "bool RE_bake_engine_keeps_session("))
        self.assertIn('STREQ(type->idname, "CYCLES")', keeps)

    def test_the_operator_releases_the_engine_after_every_pass_and_checks_stop_between(self):
        passes = code(body(read("source/blender/editors/object/object_bake_api.cc"), "static bool angelo_bake_passes("))
        loop = passes.index("for (int p = 0; p < passes_num && ok; p++) { if (bake_has_been_canceled(bkr)) {")
        self.assertLess(passes.index("targets[p].images[k].render_layer_name[0] = '\\0';", loop),
                        passes.index("ok = RE_bake_engine(re,", loop))
        self.assertIn("RenderEngine **keep = RE_bake_engine_keeps_session(re) ? &kept : nullptr;", passes)
        self.assertIn("targets[p].result, keep);", passes)
        release = passes.index("RE_bake_engine_release(&kept);")
        self.assertLess(passes.index("ok = RE_bake_engine(re,"), release)
        self.assertLess(release, passes.index("bake_targets_output("), "freed before anything is written")
        self.assertIn("pass_bkr.angelo_margins = &margins;", passes)
        writes = passes[release:]
        self.assertLess(writes.index("if (bake_has_been_canceled(bkr)) { ok = false; break; }"),
                        writes.index("bake_targets_output("), "a Stop while the passes are written writes no more")

    def test_every_destination_is_checked_before_anything_is_cleared(self):
        bake = code(read("source/blender/editors/object/object_bake_api.cc"))
        check = code(body(read("source/blender/editors/object/object_bake_api.cc"),
                          "static bool angelo_passes_destinations_check("))
        for part in ("if (!seen.add(pass.image)) {", "angelo_float_tiles(pass.image) != tiles",
                     "ED_object_get_active_image(ob, i + 1, &image, nullptr, &node, nullptr);", "if (image != first) {"):
            self.assertIn(part, check)
        execute = code(body(read("source/blender/editors/object/object_bake_api.cc"), "static wmOperatorStatus bake_exec("))
        self.assertLess(execute.index("angelo_passes_check(&bkr, bkr.reports)"), execute.index("bake_targets_clear("))
        job = code(body(read("source/blender/editors/object/object_bake_api.cc"), "static void bake_startjob("))
        self.assertLess(job.index("angelo_passes_check(bkr, bkr->reports)"), job.index("bake_targets_clear("))
        self.assertIn("BKE_image_get_tile(pass.image, base.images[i].tile_number) == nullptr", bake)

    def test_only_a_multi_pass_bake_takes_the_new_path(self):
        bake = code(read("source/blender/editors/object/object_bake_api.cc"))
        baking = code(body(read("source/blender/editors/object/object_bake_api.cc"), "static bool bake(const BakeAPIRender"))
        self.assertEqual(baking.count("if (!bkr->angelo_passes.is_empty()) {"), 2)   # Low poly, and from sources.
        self.assertIn("angelo_passes_check(&bkr, bkr.reports)", bake)
        self.assertIn("angelo_passes_check(bkr, bkr->reports)", bake)


class CoverageTests(unittest.TestCase):
    def test_a_coverage_pass_is_where_the_passes_wrote(self):
        bake = code(read("source/blender/editors/object/object_bake_api.cc"))
        self.assertIn('if (fields.size() == 3 && fields[0] == "COVERAGE" && (fields[1].empty() || fields[1] == "HITS")) {',
                      bake)
        # The hits pass is written without the margin (in high to low a miss is outside the writer's mask, so the
        # margin pads it from the hits: review r4 M1).
        passes_code = code(body(read("source/blender/editors/object/object_bake_api.cc"), "static bool angelo_bake_passes("))
        self.assertIn("if (bkr->angelo_passes[p].hits) { pass_bkr.margin = 0; }", passes_code)
        fill = code(body(read("source/blender/editors/object/object_bake_api.cc"), "static void angelo_coverage_fill("))
        self.assertIn("(pixels[i].primitive_id != -1 && !pixels[i].is_margin) ? 1.0f : 0.0f", fill)
        passes = code(body(read("source/blender/editors/object/object_bake_api.cc"), "static bool angelo_bake_passes("))
        self.assertIn("angelo_coverage_fill(targets[p], bkr->is_selected_to_active ? pixel_array_high : "
                      "pixel_array_low);", passes)
        # No engine bakes it; it is written as the passes are (their mask, their replayed margin).
        self.assertIn("if (pass.coverage) { continue; }", passes)
        targets = code(body(read("source/blender/editors/object/object_bake_api.cc"), "static bool angelo_pass_targets("))
        self.assertIn("targets->channels_num = pass.coverage ? 4 : RE_pass_depth(pass.pass_type);", targets)

    def test_lighting_steps_read_their_own_coverage(self):
        steps = read("scripts/addons_core/angelo_agent/bake_maps_steps.py")
        self.assertIn('["COVERAGE\\t\\t%s" % self.cover_image.name, "COVERAGE\\tHITS\\t%s" % self.hits_image.name]',
                      steps)
        self.assertNotIn("plan.cover", steps)
        self.assertNotIn("cover:", read("scripts/addons_core/angelo_agent/bake_maps_plan.py"))


class DestinationTests(unittest.TestCase):
    def test_the_evaluated_image_table_captures_ids_and_buffers_under_one_lock(self):
        source = read("source/blender/editors/object/object_bake_api.cc")
        snapshot = code(body(source, "static bool bake_targets_init_internal("))
        self.assertLess(snapshot.index("const AngeloMainThreadLock"), snapshot.index("bake_targets_init_image_textures("))
        self.assertLess(snapshot.index("bake_targets_init_image_textures("), snapshot.index("BKE_image_acquire_ibuf("))
        table = code(body(source, "static bool bake_targets_init_image_textures("))
        self.assertNotIn("ID_TAG_DOIT", table)
        self.assertLess(table.index("baseline->uid == image.id.session_uid"), table.index("image->tiles"))
        self.assertLess(table.index("slot_image_uids[i] = image->id.session_uid"), table.index("image->tiles"))
        guard = code(body(source, "static bool angelo_target_check("))
        self.assertIn("const uint32_t uid = slot_image_uids[slot];", guard)
        self.assertNotIn("material_to_image", guard)

    def test_nothing_is_cleared_before_the_evaluated_table_is_checked(self):
        source = read("source/blender/editors/object/object_bake_api.cc")
        # The destination-only guard protects even a non-Emit bake in both entry points.
        for signature, member in (("static wmOperatorStatus bake_exec(", "."), ("static void bake_startjob(", "->")):
            entry = code(body(source, signature))
            guard = f"if (bkr{member}is_clear && !angelo_guarded_bake("
            self.assertLess(entry.index(guard), entry.index("bake_targets_clear("))
        # A guarded bake (passes, given materials, a target image or a texture-set job) never clears up front.
        guarded = code(body(source, "static bool angelo_guarded_bake("))
        for needle in ("angelo_passes.is_empty()", "angelo_image != 0", "angelo_materials_given",
                       "angelo_input_job.empty()"):
            self.assertIn(needle, guarded)
        bake = code(body(source, "static bool bake(const BakeAPIRender"))
        self.assertIn("if (bkr->angelo_image != 0 || bkr->angelo_materials_given) {", bake)
        self.assertLess(bake.index("angelo_target_check("), bake.index("angelo_bake_passes("))
        targets = code(body(source, "static bool angelo_pass_targets("))
        self.assertIn("if (shared != first) {", targets)
        check = code(body(read("source/blender/editors/object/object_bake_api.cc"), "static bool angelo_passes_check("))
        self.assertIn("if (!bkr->is_selected_to_active && bkr->selected_objects.size() != 1) {", check)
        destinations = code(body(read("source/blender/editors/object/object_bake_api.cc"),
                                 "static bool angelo_passes_destinations_check("))
        self.assertIn("if (ELEM(pass.image->type, IMA_TYPE_R_RESULT, IMA_TYPE_COMPOSITE) || "
                      "!ELEM(pass.image->source, IMA_SRC_GENERATED, IMA_SRC_FILE, IMA_SRC_TILED))", destinations)

    def test_pass_identity_is_checked_under_the_lock_before_any_image_read(self):
        source = read("source/blender/editors/object/object_bake_api.cc")
        alive = code(body(source, "static bool angelo_pass_images_alive("))
        self.assertEqual(alive.count("bkr->main->images"), 1)
        self.assertNotIn("angelo_image_alive(", alive)
        self.assertNotIn("pass.image->", alive)
        self.assertLess(alive.index("pending.add_overwrite(pass.image_uid, pass.image);"),
                        alive.index("for (const Image &image : bkr->main->images)"))
        self.assertLess(alive.index("pending.lookup_default(image.id.session_uid, nullptr) == &image"),
                        alive.index("ID_IS_LINKED(&image.id)"))
        check = code(body(source, "static bool angelo_passes_check("))
        self.assertIn("angelo_pass_images_alive(bkr, reports) && angelo_passes_destinations_check(bkr, reports)", check)
        job = code(body(source, "static void bake_startjob("))
        self.assertLess(job.index("std::in_place, bkr->angelo_wm_job"), job.index("angelo_passes_check("))
        passes = code(body(source, "static bool angelo_bake_passes("))
        self.assertLess(passes.index("const AngeloMainThreadLock main_thread("),
                        passes.index("angelo_pass_images_alive("))
        self.assertLess(passes.index("angelo_pass_images_alive("), passes.index("angelo_pass_targets("))

    def test_invoked_bake_proves_the_captured_context_after_callbacks(self):
        source = read("source/blender/editors/object/object_bake_api.cc")
        invoke = code(body(source, "static wmOperatorStatus bake_invoke("))
        self.assertLess(invoke.index("BKE_CB_EVT_OBJECT_BAKE_PRE"), invoke.index("angelo_bake_context_alive("))
        self.assertLess(invoke.index("angelo_bake_context_alive("), invoke.index("bake_hold_native_inputs("))
        self.assertLess(invoke.index("bake_hold_native_inputs("), invoke.index("WM_jobs_start("))
        check = code(body(source, "static bool angelo_bake_context_alive("))
        self.assertIn("BKE_libblock_find_session_uid(bkr.main, ID_SCE, scene_uid)", check)
        self.assertIn("layer.runtime->lifetime == layer_lifetime", check)
        self.assertIn("objects.lookup_default(object.id.session_uid, nullptr) == &object", check)


class FailureTests(unittest.TestCase):
    def test_a_batch_reports_its_outcome_and_keeps_its_images_changed_state(self):
        bake = read("source/blender/editors/object/object_bake_api.cc")
        passes = code(body(bake, "static bool angelo_bake_passes("))
        self.assertIn("progress->angelo_ok = ok;", passes)
        self.assertNotIn("IB_BITMAPDIRTY", code(bake))   # A partial write stays marked changed (review r4 S1).
        mark = code(body(bake, "static void angelo_mark("))
        self.assertIn('bke::idprop::create("angelo_bake_complete", complete ? 1 : 0)', mark)
        self.assertIn("Image *image = bkr->angelo_first_image;", mark)   # Found even when its line is refused.
        self.assertLess(mark.index("ID_IS_LINKED("), mark.index("IDP_EnsureProperties("))   # Never on a refused image.
        self.assertIn("ELEM(image->type, IMA_TYPE_R_RESULT, IMA_TYPE_COMPOSITE)", mark)
        # Each run clears its mark first, on the main thread (review r5 S1).
        self.assertIn("bake_init_api_data(op, C, &bkr); angelo_mark(&bkr, false);",
                      code(body(bake, "static wmOperatorStatus bake_exec(")))
        invoke = code(body(bake, "static wmOperatorStatus bake_invoke("))
        self.assertLess(invoke.index("angelo_mark(bkr, false);"), invoke.index("WM_jobs_start("))
        self.assertLess(invoke.index("angelo_mark_stale(bkr, true);"), invoke.index("WM_jobs_start("))
        self.assertIn("if (bkr->angelo_passes[p].coverage) { pass_bkr.is_clear = true; }",
                      code(body(bake, "static bool angelo_bake_passes(")))
        end = code(body(bake, "static void bake_job_end("))
        self.assertLess(end.index("bkr.angelo_ok &= completed && !interrupted"),
                        end.index("angelo_mark_complete(&bkr);"))
        self.assertIn("bake_job_end(*static_cast<BakeAPIRender *>(bkv), false);",
                      code(body(bake, "static void bake_job_canceled(")))
        self.assertIn("angelo_mark_complete(&bkr);", code(body(bake, "static wmOperatorStatus bake_exec(")))
        steps = read("scripts/addons_core/angelo_agent/bake_maps_steps.py")
        self.assertIn('return self.image.get("angelo_bake_complete") == 1', steps)

    def test_every_texel_gets_its_result_or_the_bake_fails(self):
        engine = read("source/blender/render/intern/engine.cc")
        bake = code(body(engine, "bool RE_bake_engine("))
        self.assertIn("engine->bake.delivered = delivered.data();", bake)
        check = bake[bake.index("type->render_frame_finish(engine);"):]
        self.assertIn("if (pixel.primitive_id != -1 && pixel.object_id == object_id && !pixel.is_margin && "
                      "!delivered[i]) {", check)
        # Reading the bake's inputs is no result (review r5 M3); an empty sample range fails in Cycles.
        self.assertIn("RE_engine_end_result(&b_engine_, b_rr, b_engine_.bake.targets != nullptr, false, false);",
                      code(read("intern/cycles/blender/output_driver.cpp")))
        cycles = code(body(read("intern/cycles/blender/session.cpp"), "void BlenderSession::bake("))
        self.assertLess(cycles.index("session_params.sample_subset_offset >= session_params.samples"),
                        cycles.index("scene->bake_manager->set_baking(scene, true);"))
        self.assertIn("engine->bake.delivered[image->offset + bake_offset + tx] = true;",
                      code(body(engine, "static void render_result_to_bake(")))
        self.assertIn('"cycles.use_sample_subset": False',
                      read("scripts/addons_core/angelo_agent/bake_maps_steps.py"))

    def test_every_face_bakes_through_the_table_and_writes_as_checked(self):
        bake = read("source/blender/editors/object/object_bake_api.cc")
        passes = code(body(bake, "static bool angelo_bake_passes("))
        self.assertIn("if (bkr->angelo_image == 0 && BKE_object_material_count_eval(ob_low_eval) > base.materials_num) {",
                      passes)
        # Checked under the write's lock before any tile of an image is written (angelo_tiles_ready, since the
        # 2.2.0 bake-writer fix; before, inside write_internal_bake_pixels for a margin replay only).
        ready = code(body(bake, "static const char *angelo_tiles_ready("))
        self.assertIn("found = found || tile.tile_number == bk_image.tile_number;", ready)   # Exact, no fallback.
        # Whatever the image's source is now: a UDIM image made a single image since keeps only its first tile.
        self.assertIn("if (!found) { return ANGELO_TILE_CHANGED; }", ready)
        self.assertIn("ibuf->x != bk_image.width || ibuf->y != bk_image.height || (multipass && "
                      "(!ibuf->float_data() || ibuf->channels != 4))", ready)
        writer = code(body(bake, "static bool bake_targets_output_internal("))
        self.assertIn("angelo_tiles_ready(*targets, first, end, bkr->angelo_margins != nullptr)", writer)

    def test_the_progress_is_one_bar_over_the_batch(self):
        passes = code(body(read("source/blender/editors/object/object_bake_api.cc"), "static bool angelo_bake_passes("))
        self.assertIn("const float slots = float(objects_num * baked_num + 1);", passes)
        self.assertIn("progress->angelo_progress_base = float(slot++) / slots;", passes)
        update = code(body(read("source/blender/editors/object/object_bake_api.cc"), "static void bake_progress_update("))
        self.assertIn("progress = bj->angelo_progress_base + bj->angelo_progress_span * progress;", update)
        engine = code(body(read("source/blender/render/intern/engine.cc"), "void RE_engine_update_progress("))
        self.assertIn("progress = image < 0 ? 1.0f : (float(image) + progress) / float(engine->bake.targets->images_num);",
                      engine)

    def test_rgba_destinations_and_every_evaluated_slot(self):
        bake = code(read("source/blender/editors/object/object_bake_api.cc"))
        self.assertIn("const bool usable = ibuf && ibuf->float_data() && ibuf->channels == 4;", bake)
        targets = code(body(read("source/blender/editors/object/object_bake_api.cc"), "static bool angelo_pass_targets("))
        self.assertIn("if (image != shared && !(bkr->angelo_image != 0 && image == nullptr)) {", targets)
        self.assertIn("targets->material_to_image[i] = image ? pass.image : nullptr;", targets)


class ReadBackTests(unittest.TestCase):
    def test_a_result_is_placed_by_its_layer_and_inside_its_image(self):
        engine = read("source/blender/render/intern/engine.cc")
        start = code(body(engine, "static RenderResult *render_result_from_bake("))
        self.assertIn("int image_id = bake_image_of_layer(engine, layername);", start)
        self.assertIn("const bool placed = image != nullptr && bake_rect_inside(image, x, y, w, h);", start)
        self.assertIn("if (!placed) { bake_result_misplaced(engine); }", start)
        self.assertIn("if (image_id == -1 && engine->bake.image_id >= 0) {", start)   # Read-back registers no layer.
        self.assertIn("engine->bake.image_id = -1; type->render_frame_finish(engine);", code(engine))
        back = code(body(engine, "static void render_result_to_bake("))
        self.assertIn("bake_result_misplaced(engine); return;", back)
        # A read-back file with placeholder tiles no render wrote (zeros Cycles adds so the file is whole) fails the
        # bake (review r6).
        self.assertIn("wrote_placeholder_tiles_ = true;", code(read("intern/cycles/session/tile.cpp")))
        cycles_finish = code(body(read("intern/cycles/blender/session.cpp"), "void BlenderSession::render_frame_finish("))
        self.assertIn("if (baking && session->wrote_placeholder_tiles() && !RE_engine_test_break(&b_engine)) {",
                      cycles_finish)
        self.assertIn("if (b_engine.bake.image_id == 0) { session->clear_placeholder_tiles(); }",
                      code(body(read("intern/cycles/blender/session.cpp"), "void BlenderSession::bake(")))
        driver = code(read("intern/cycles/blender/output_driver.cpp"))
        self.assertIn('if (baking && strcmp(b_pass.name, "Combined") == 0) {', driver)
        self.assertIn("b_engine_.flag |= blender::RE_ENGINE_BAKE_ERROR;", driver)
        self.assertIn("engine->flag |= RE_ENGINE_BAKE_ERROR;", code(body(engine, "static void bake_result_misplaced(")))

    def test_a_stop_reads_and_writes_no_further_tile(self):
        finish = code(body(read("intern/cycles/blender/session.cpp"), "void BlenderSession::render_frame_finish("))
        loop = finish.index("for (const string_view filename : full_buffer_files_) { if (baking && "
                            "RE_engine_test_break(&b_engine)) { break; }")
        self.assertLess(loop, finish.index("for (const string_view filename : full_buffer_files_) { path_remove("))
        writer = code(body(read("source/blender/editors/object/object_bake_api.cc"),
                           "static bool bake_targets_output_internal("))
        # Any bake (a multi-pass one included) stopped while its images are written writes no further image: read
        # under the write's lock, before its private copies and again before the hand-over.
        # The private tiles own their buffers, so leaving the loop frees them (no explicit free on this path).
        stop = "if (bake_has_been_canceled(bkr)) { all_ok = false; break; }"
        lock = "const AngeloMainThreadLock main_thread(wm_job);"
        self.assertGreaterEqual(writer.count(stop), 2)
        last_lock = writer.rindex(lock)
        self.assertLess(last_lock, writer.index(stop, last_lock))
        self.assertLess(writer.index(stop, last_lock), writer.index("angelo_publish_tile(", last_lock))
        passes = code(body(read("source/blender/editors/object/object_bake_api.cc"), "static bool angelo_bake_passes("))
        writes = passes[passes.index("bake_targets_output("):]
        self.assertIn("if (ok && bake_has_been_canceled(bkr)) { ok = false; }", writes)


class CyclesTests(unittest.TestCase):
    def test_a_kept_engine_keeps_the_sync_and_device(self):
        finish = code(body(read("intern/cycles/blender/session.cpp"), "void BlenderSession::render_frame_finish("))
        self.assertIn("if ((b_render->mode & blender::R_PERSISTENT_DATA) == 0 && (b_engine.flag & "
                      "blender::RE_ENGINE_BAKE_KEPT) == 0) {", finish)

    def test_each_bake_starts_from_the_synced_state_and_tags_what_it_changes(self):
        bake = code(body(read("intern/cycles/blender/session.cpp"), "void BlenderSession::bake("))
        self.assertLess(bake.index("scene->bake_manager->set_baking(scene, true);"),
                        bake.index("scene->bake_manager->tag_update();"))
        for setting in ("direct_light", "indirect_light", "diffuse", "glossy", "transmission", "emission"):
            saved = bake.index("const bool was_%s = integrator->get_use_%s();" % (
                {"direct_light": "direct", "indirect_light": "indirect"}.get(setting, setting), setting))
            self.assertLess(saved, bake.index("bake_setup_pass(scene, bake_type, bake_filter)"))
            self.assertIn("integrator->set_use_%s(was_%s);" % (
                setting, {"direct_light": "direct", "indirect_light": "indirect"}.get(setting, setting)), bake)
        self.assertIn("film->set_use_approximate_shadow_catcher(was_approximate_catcher);", bake)
        marked = bake.index("bake_object->set_is_shadow_catcher(true); bake_object->tag_update(scene);")
        self.assertLess(marked, bake.index("session->start();"))
        self.assertIn("bake_object->set_is_shadow_catcher(was_shadow_catcher); bake_object->tag_update(scene);", bake)


class DelayedReadTests(unittest.TestCase):
    def test_a_bake_whose_read_back_fails_fails(self):
        finish = code(body(read("intern/cycles/blender/session.cpp"), "void BlenderSession::render_frame_finish("))
        self.assertIn("const bool baking = b_engine.bake.targets != nullptr;", finish)
        self.assertIn("if (baking && session->progress.get_error()) { RE_engine_report(&b_engine, 1 << 5, "
                      "session->progress.get_error_message().c_str()); b_engine.flag |= blender::RE_ENGINE_BAKE_ERROR; "
                      "break; }", finish)
        self.assertIn("if (!baking && check_and_report_session_error()) { break; }", finish)


class MarginTests(unittest.TestCase):
    def test_a_margin_is_replayed_only_for_the_image_it_was_found_for(self):
        replayed = code(body(read("source/blender/render/intern/texture_margin.cc"),
                             "void RE_generate_texturemargin_adjacentfaces_replayed("))
        for part in ("replay.width == ibuf->x", "replay.height == ibuf->y", "replay.margin == margin",
                     "replay.mesh == mesh", "StringRef(replay.uv_layer) == uv_layer",
                     "replay.conservative == conservative", "replay.uv_offset == float2(uv_offset[0], uv_offset[1])",
                     "mask != nullptr", "memcmp(replay.mask_in.data(), mask, pixels_num) == 0"):
            self.assertIn(part, replayed)
        margin = code(read("source/blender/render/intern/texture_margin.cc"))
        # The replay follows the first image's steps in order: extend by 2, the margin pixels, extend by the margin.
        replay = margin[margin.index("static void replay_margin("):]
        self.assertLess(replay.index("IMB_filter_extend(ibuf, tmpmask.data(), 2);"),
                        replay.index("for (const int i : replay.pixels.index_range())"))
        self.assertLess(replay.index("for (const int i : replay.pixels.index_range())"),
                        replay.index("IMB_filter_extend(ibuf, mask.data(), replay.margin);"))


if __name__ == "__main__":
    unittest.main()
