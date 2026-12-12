# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A Cycles bake that bakes nothing fails, instead of writing empty images, read from the sources.

When Cycles cannot bake on its device (kernels that fail to load or compile, memory), the session ends with an
error. The bake path read nothing of it: its progress callback, unlike the render one, never checks the session's
error, and RE_bake_engine always succeeded, so the bake operator wrote the cleared images and reported nothing
(doc/angelo/render_engines.rst, "A bake whose render device fails"). The failure itself is proven by hand with a
forced kernel-load failure (the document's Validation section); this file pins the chain a machine without a
failing device cannot run: Cycles reports the error after the bake session and flags the engine, RE_bake_engine
clears the flag at entry, stops at a flagged image and fails, and the operator then writes nothing. The same holds
for a bake that finds no target object, now with its reason, translated; an object no texel takes its result from is
skipped before the engine sees it (a Selected to Active source with no surface must not stop the bake). With Persistent Data (which keeps the session of an earlier render) the bake
used to bake nothing twice over: its scene sync was skipped, leaving no object marked as the target, and the render's
own "Combined" pass, empty in a bake, stayed beside the bake's and was the one read back; once it baked, the
render's Cryptomatte setting had the bake's kernel write at the render's pass offsets. test_blender_bake_targets runs
the object types, failures and Persistent Data bakes in Blender.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def read(path):
    return (ROOT / path).read_text(encoding="utf-8")


def body(text, signature):
    match = re.search(re.escape(signature) + r".*?\n\}", text, re.S)
    assert match, signature
    return match.group(0)


def code(text):
    """``text`` without comments, whitespace collapsed."""
    text = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)
    text = re.sub(r"//[^\n]*", " ", text)
    return re.sub(r"\s+", " ", text)


class BakeDeviceErrorTest(unittest.TestCase):
    def test_the_flag_is_a_render_engine_flag(self):
        flags = re.search(r"enum RenderEngineFlag \{(.*?)\};", read("source/blender/render/RE_engine.h"), re.S)
        self.assertRegex(flags.group(1), r"RE_ENGINE_BAKE_ERROR = \(1 << \d+\),")

    def test_cycles_reports_the_session_error_after_the_bake_and_flags_the_engine(self):
        bake = code(body(read("intern/cycles/blender/session.cpp"), "void BlenderSession::bake("))
        wait = bake.index("session->wait();")
        check = bake.index("if (session->progress.get_error()) {")
        self.assertLess(wait, check, "the error is read once the session has ended")
        failed = bake[check:bake.index("}", check)]
        # Every bake reports its own error (no de-duplication against an earlier render's message)...
        self.assertIn("RE_engine_report(&b_engine, 1 << 5, session->progress.get_error_message().c_str());", failed)
        self.assertIn("b_engine.flag |= blender::RE_ENGINE_BAKE_ERROR;", failed)
        # ...and never writes it onto the last render's result, which the bake shares the Render with.
        self.assertNotIn("RE_engine_set_error_message", failed)
        self.assertNotIn("check_and_report_session_error", failed)

    def test_the_bake_fails_on_a_flagged_engine(self):
        engine = code(body(read("source/blender/render/intern/engine.cc"), "bool RE_bake_engine("))
        clear = engine.index("engine->flag &= ~RE_ENGINE_BAKE_ERROR;")
        loop = engine.index("for (int i = 0; i < targets->images_num; i++) {")
        self.assertLess(clear, loop, "a flag from an earlier bake never fails this one")
        call = engine.index("type->bake(", loop)
        stop = engine.index("if (engine->flag & RE_ENGINE_BAKE_ERROR) { break; }", call)
        self.assertLess(stop, engine.index("type->render_frame_finish"), "the break is inside the image loop")
        self.assertIn("const bool baked = (engine->flag & RE_ENGINE_BAKE_ERROR) == 0;", engine)
        self.assertIn("return baked;", engine)
        self.assertNotIn("return true;", engine)

    def test_the_operator_writes_nothing_when_the_bake_fails(self):
        bake = code(read("source/blender/editors/object/object_bake_api.cc"))
        failed = bake.index('if (!ok) { BKE_reportf(reports, RPT_ERROR, "Problem baking object \\"%s\\"", '
                            'ob_low->id.name + 2); }')
        written = bake.index("ok = bake_targets_output(", failed)
        self.assertIn("else {", bake[failed:written])

    def test_a_new_bake_target_syncs_the_scene_again(self):
        # Persistent Data keeps the session (and its synced scene) of an earlier render; without an update the
        # bake's sync_data returns at once and no object is marked as the bake target. The further images of one
        # bake keep the target and need no sync.
        target = code(body(read("intern/cycles/blender/sync.cpp"), "void BlenderSync::set_bake_target("))
        # A transform-only update would skip marking the new bake target.
        self.assertIn(
            "if (b_bake_target != &b_object || b_bake_depsgraph != &b_depsgraph) { "
            "has_updates_ = true; transform_only_eligible_ = false; transform_only_objects_.clear(); }",
            target,
        )
        self.assertIn("b_bake_target = &b_object; b_bake_depsgraph = &b_depsgraph;", target)
        self.assertIn("sync->set_bake_target(b_object, *b_depsgraph);", code(read("intern/cycles/blender/session.cpp")))
        sync = code(body(read("intern/cycles/blender/sync.cpp"), "void BlenderSync::sync_data("))
        self.assertIn("if (!has_updates_ && !auto_refresh_update) { return; }", sync)

    def test_a_bake_that_finds_no_target_fails_with_the_reason(self):
        source = read("intern/cycles/blender/session.cpp")
        bake = code(body(source, "void BlenderSession::bake("))
        missing = bake.index("if (!bake_object && !session->progress.get_cancel()) {")
        failed = bake[missing:bake.index("}", missing)]
        self.assertIn("b_engine.flag |= blender::RE_ENGINE_BAKE_ERROR;", failed)
        self.assertIn("RE_engine_report(&b_engine, 1 << 5, bake_target_miss_message(sync->get_bake_target_miss()));",
                      failed)
        self.assertLess(bake.index("session->wait();"), missing)
        # One constant sentence per reason, each listed for translation (Blender translates reports by their text).
        helper = body(source, "static const char *bake_target_miss_message(")
        sentences = ["".join(re.findall(r'"((?:[^"\\]|\\.)*)"', ret))
                     for ret in re.findall(r"return (\"[^;]*);", helper)]
        self.assertEqual(len(sentences), 4, sentences)
        sys.path.insert(0, str(ROOT / "scripts/angelo/i18n"))
        import sources
        listed = [message for _ctxt, message, _origin in sources.EXTRA_MSGIDS]
        for sentence in sentences:
            self.assertTrue(sentence.startswith("Cycles does not render this object"), sentence)
            self.assertIn(sentence, listed)
        enum = re.search(r"enum class BakeTargetMiss \{([^}]*)\}", read("intern/cycles/blender/sync.h")).group(1)
        for value in (v.strip() for v in enum.split(",")):
            self.assertIn("BlenderSync::BakeTargetMiss::%s:" % value, helper)

    def test_the_sync_records_why_it_left_the_bake_target_out(self):
        objects = read("intern/cycles/blender/object.cpp")
        sync = code(body(objects, "Object *BlenderSync::sync_object("))
        for test, reason in (("if (!object_is_geometry(b_ob_info)) {", "NO_SURFACE"),
                             ("if (visibility == PATH_RAY_VISIBILITY_NONE) {", "NO_RAY_VISIBILITY")):
            branch = sync[sync.index(test):sync.index("return nullptr;", sync.index(test))]
            self.assertIn("if (is_bake_target) { bake_target_miss_ = BakeTargetMiss::%s; }" % reason, branch)
        self.assertIn("object->set_is_bake_target(is_bake_target); if (is_bake_target) "
                      "{ bake_target_miss_ = BakeTargetMiss::NONE; }", sync)
        # Simplify's culling is measured from the scene camera, which a bake does not look through: it never
        # leaves out the bake target (the active object, or the Selected to Active source being baked), and leaves
        # out every other object as in a render.
        self.assertIn("else if (!is_bake_target && culling.test(scene, b_ob, tfm)) { return nullptr; }", sync)
        # Only the object's own geometry is the target (itself, or the instances it makes of its evaluated curve,
        # text or metaball geometry): the bake bakes from the first object marked so, and an instance of the target
        # made by another object (synced first when its instancer comes first) would bake the texels at its place.
        self.assertIn("const bool is_bake_target = b_bake_target && b_ob_info.real_object == b_bake_target && "
                      "b_parent == b_bake_target && !use_particle_hair;", sync)
        self.assertNotIn("CULLED", sync + read("intern/cycles/blender/sync.h"))
        loop = code(body(objects, "void BlenderSync::sync_objects("))
        self.assertIn("const int target_visibility = BKE_object_visibility(b_bake_target, blender::DAG_EVAL_RENDER); "
                      "bake_target_miss_ = (target_visibility & blender::OB_VISIBLE_SELF) ? BakeTargetMiss::NOT_SYNCED : "
                      "BakeTargetMiss::NOT_SHOWN;", loop)

    def test_an_object_without_texels_is_not_baked(self):
        # A Selected to Active source no ray hits, or with no surface (a metaball other than its family's basis),
        # has nothing to bake; the engine finding nothing of it must not fail the whole bake.
        engine = read("source/blender/render/intern/engine.cc")
        helper = code(body(engine, "static bool bake_object_has_pixels("))
        # primitive_id first: object_id is unset where no primitive was hit (2.2.0 bake review r5).
        self.assertIn("if (pixel.primitive_id != -1 && pixel.object_id == object_id && !pixel.is_margin) "
                      "{ return true; }", helper)
        self.assertIn("if (type->bake && bake_object_has_pixels(pixel_array, targets, object_id)) {",
                      code(body(engine, "bool RE_bake_engine(")))

    def test_the_kernel_pass_state_follows_the_passes(self):
        # A bake replaces a Persistent Data render's passes: offsets of passes that are gone must not survive.
        film = code(body(read("intern/cycles/scene/film.cpp"), "void Film::device_update("))
        loop = film.index("for (size_t i = 0; i < scene->passes.size(); i++) {")
        for offset in ("pass_cryptomatte", "pass_aov_color", "pass_aov_value", "pass_mist",
                       "pass_volume_majorant_sample_count", "pass_bake_primitive", "pass_bake_differential"):
            self.assertLess(film.index("kfilm->%s = PASS_UNUSED;" % offset), loop, offset)
        self.assertLess(film.index("kfilm->pass_bake_seed = 0;"), loop)  # its kernel test is != 0
        self.assertIn("kfilm->cryptomatte_passes = have_cryptomatte ? cryptomatte_passes : CRYPT_NONE;", film)
        aov = code(read("intern/cycles/kernel/film/aov_passes.h"))
        for kind in ("value", "color"):
            self.assertIn("if (kernel_data.film.pass_aov_%s == PASS_UNUSED) { return; }" % kind, aov)

    def test_cryptomatte_work_follows_the_updated_scene(self):
        # The scheduler decides Cryptomatte post-processing when it schedules a work: from the scene just updated,
        # not the previous render's (a bake after a Persistent Data render with Cryptomatte sorted the floats of
        # its Combined pass at 1 sample), and the post-processing never runs without the pass.
        update = code(body(read("intern/cycles/session/session.cpp"), "RenderWork Session::run_update_for_next_iteration("))
        flag = update.index("render_scheduler_.set_need_schedule_cryptomatte(scene->dscene.data.film.cryptomatte_passes "
                            "!= 0);")
        self.assertLess(update.index("update_scene("), flag)
        self.assertLess(flag, update.index("render_scheduler_.get_render_work();"))
        trace = code(read("intern/cycles/integrator/path_trace.cpp"))
        self.assertNotIn("set_need_schedule_cryptomatte", trace)
        self.assertIn("if (!render_work.cryptomatte.postprocess || device_scene_->data.film.cryptomatte_passes == 0) "
                      "{ return; }", trace)

    def test_a_bake_frees_the_depsgraph_a_kept_render_engine_holds(self):
        engine = code(body(read("source/blender/render/intern/engine.cc"), "bool RE_bake_engine("))
        kept = engine.index("Depsgraph *kept_depsgraph = engine->depsgraph; engine->depsgraph = nullptr;")
        self.assertLess(kept, engine.index("engine->depsgraph = depsgraph;"))
        self.assertIn("engine->depsgraph = kept_depsgraph; engine_depsgraph_free(engine); RE_engine_free(engine);",
                      engine)

    def test_the_bake_result_is_the_only_pass(self):
        # Persistent Data keeps an earlier render's passes, its "Combined" among them; Blender reads the bake's
        # result by that name, so the render's (empty) pass must be gone before the bake's is made.
        setup = code(body(read("intern/cycles/blender/session.cpp"), "static bool bake_setup_pass("))
        delete = setup.index("scene->delete_nodes(set<Pass *>(scene_passes.begin(), scene_passes.end()));")
        self.assertLess(delete, setup.index("Pass *pass = scene->create_node<Pass>();"))
        self.assertIn('pass->set_name(ustring("Combined"));', setup)


if __name__ == "__main__":
    unittest.main()
