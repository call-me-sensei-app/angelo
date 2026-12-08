# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Bake Maps' admission waits while a Blender job's thread syncs the file's scenes, and says which (bake_maps_writers).

doc/angelo/long_jobs.rst, "Node maps" (admission waits). Against stand-ins of ``bpy`` and ``_bpy._angelo_jobs``:

* a preview job refuses only while one draws or evaluates a document depsgraph (a scene's or a pose's preview,
  ``_angelo_jobs.document_previews``); a material preview never does (2.2.0 review r24, M1);
* a build that cannot tell fails closed: without the native classification it refuses UNSUPPORTED (nothing else sees
  every such job, so an idle file is never mistaken for a busy one, r24, nor a busy one for idle, r25 M1); without
  ``document_previews`` any running preview refuses;
* the refusal names the jobs for the agent (their types) and the card (their kinds, translated), also from a queued
  job's failure receipt, where Try Again bakes the same choices (r25 S1); a status query that fails has its own
  sentence (r24, the nit);
* the labels cover the C++ classification, and the native count covers exactly the preview types whose thread uses
  the document's depsgraph (render_preview.cc).
* every scene preview draws a graph that was evaluated (2.2.0 sweep B10: a scene nothing showed crashed its preview),
  evaluated without handlers on the main thread only while no job evaluates or writes the document: in the preview
  job's init, which the window manager holds until then, or in the synchronous render, which defers instead.

The real jobs, in a real Blender: test_blender_bake_writers_gui (a scene thumbnail as the live writer, the card) and
test_blender_bake_writers (two-scene Undo, idle).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import re
import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from addon_stand_in_import import import_against_stand_ins  # noqa: E402
from test_native_scene_jobs import switch  # noqa: E402

def native(**functions):
    fake = types.ModuleType("_bpy")
    fake._angelo_jobs = SimpleNamespace(**functions)
    return fake


class WritersTests(unittest.TestCase):
    def setUp(self):
        self.bpy = mock.MagicMock()
        self.writers, self.spec, self.text, self.corner = import_against_stand_ins(
            self.bpy, ["bake_maps_writers", "job_spec", "bake_maps_text", "bake_maps_card_corner"])

    def check(self, fake):
        with mock.patch.dict(sys.modules, {"_bpy": fake}):
            self.writers.check_writers()

    def refused(self, fake):
        with self.assertRaises(self.spec.JobRequestError) as caught:
            self.check(fake)
        return caught.exception

    def test_only_a_preview_that_borrows_the_documents_depsgraph_refuses(self):
        borrows = []
        fake = native(running_scene_jobs=lambda: ("RENDER_PREVIEW",), document_previews=lambda: bool(borrows))
        self.check(fake)        # Material, world and object previews: their own Main.
        borrows.append(True)    # A scene thumbnail.
        error = self.refused(fake)
        self.assertEqual((error.code, self.writers.busy_jobs(error)), ("WRITER_BUSY", ("RENDER_PREVIEW",)))
        self.assertIn("Scene or pose preview (RENDER_PREVIEW)", str(error))

    def test_a_build_that_cannot_tell_a_thumbnail_from_a_material_preview_refuses_while_one_runs(self):
        previews = ["RENDER_PREVIEW"]
        fake = native(running_scene_jobs=lambda: tuple(previews))   # A 2.2.0 binary: no document_previews.
        error = self.refused(fake)
        self.assertEqual(self.writers.busy_jobs(error), ("PREVIEW",))   # Any preview: never "a scene's" (r26 N1).
        self.assertIn("Preview (PREVIEW)", str(error))
        self.assertEqual(self.text.admission_refusal(error),
                         "Another job is running in this file: Preview. Start the texture set once it ends.")
        previews.clear()
        self.check(fake)

    def test_a_build_without_the_classification_refuses_unsupported_whatever_else_it_has(self):
        progress = lambda scene, kind: None   # noqa: E731  Angelo's progress lookup sees nine job types only.
        for fake in (native(), native(progress=progress, document_previews=lambda: False),
                     types.ModuleType("_bpy")):
            with self.subTest(fake=fake):
                error = self.refused(fake)
                self.assertEqual((error.code, str(error)), ("UNSUPPORTED", self.writers.UNSUPPORTED))
                self.assertEqual(self.text.admission_refusal(error), self.writers.UNSUPPORTED)
        with mock.patch.dict(sys.modules):   # No _bpy at all (outside Blender).
            sys.modules.pop("_bpy", None)
            with mock.patch("builtins.__import__", side_effect=self.no_bpy(__import__)):
                with self.assertRaises(self.spec.JobRequestError) as caught:
                    self.writers.check_writers()
            self.assertEqual(caught.exception.code, "UNSUPPORTED")

    @staticmethod
    def no_bpy(real):
        def importer(name, *args, **kwargs):
            if name == "_bpy":
                raise ImportError("No module named '_bpy'")
            return real(name, *args, **kwargs)
        return importer

    def test_a_refusal_names_each_job_once_in_order_and_the_card_names_their_kinds(self):
        jobs = ("POINTCACHE", "RENDER", "POINTCACHE", "ALEMBIC_IMPORT", "OBJECT_SIM_OCEAN", "TRACE_IMAGE",
                "A_TYPE_BLENDER_ADDS")
        error = self.refused(native(running_scene_jobs=lambda: jobs, document_previews=lambda: False))
        self.assertEqual(error.details, {"busy_jobs": ["POINTCACHE", "RENDER", "ALEMBIC_IMPORT", "OBJECT_SIM_OCEAN",
                                                       "TRACE_IMAGE", "A_TYPE_BLENDER_ADDS"]})
        self.assertEqual(str(error), "Another job is running in this file: Baking (POINTCACHE), Rendering (RENDER), "
                                     "Importing (ALEMBIC_IMPORT), Baking (OBJECT_SIM_OCEAN), Another Angelo job "
                                     "(TRACE_IMAGE), Another Angelo job (A_TYPE_BLENDER_ADDS). Start the texture set "
                                     "once it ends")
        shown = ("Another job is running in this file: Baking, Rendering, Importing, Another Angelo job. "
                 "Start the texture set once it ends.")
        self.assertEqual(self.text.admission_refusal(error), shown)

    def test_a_queued_start_refused_busy_names_the_jobs_and_offers_the_same_bake_again(self):
        # job_manager keeps a refusal's details in the failed job's receipt (refusal_codes.error_result).
        from angelo_agent import refusal_codes
        error = self.refused(native(running_scene_jobs=lambda: ("ALEMBIC_IMPORT",), document_previews=lambda: False))
        receipt = refusal_codes.error_result(error, scene_changed=False)
        record = {"status": "failed", "reason": receipt.pop("error"), "receipt": receipt}
        card = SimpleNamespace(phase="failed", record=record, objects=["Crate"],
                               held=SimpleNamespace(label=lambda key: key))
        with mock.patch.dict(sys.modules, {"bpy": self.bpy, "bpy.types": self.bpy.types, "bpy.props": self.bpy.props}):
            icon, _title, subtitle, _parts = self.corner.phase_text(card)
        self.assertEqual(icon, "alert")
        self.assertEqual(subtitle, "Another job is running in this file: Importing. Start the texture set once it "
                                   "ends.")
        self.assertTrue(self.corner.retries(record))
        self.assertFalse(self.corner.retries(dict(record, receipt=dict(receipt, error_code="VALIDATION"))))

    def test_a_failed_status_query_refuses_busy_with_its_own_sentence(self):
        def broken():
            raise RuntimeError("Work status requires Blender's main thread")
        for fake in (native(running_scene_jobs=broken, document_previews=lambda: False),
                     native(running_scene_jobs=lambda: ("RENDER_PREVIEW",), document_previews=broken)):
            with self.subTest(fake=fake):
                error = self.refused(fake)
                self.assertEqual((error.code, str(error), self.writers.busy_jobs(error)),
                                 ("WRITER_BUSY", self.writers.UNKNOWN, ()))
                self.assertEqual(self.text.admission_refusal(error), self.writers.UNKNOWN)


class AgreementTests(unittest.TestCase):
    def setUp(self):
        (self.writers,) = import_against_stand_ins(mock.MagicMock(), ["bake_maps_writers"])

    def test_every_job_that_evaluates_the_scene_has_a_kind(self):
        _body, evaluates = switch()
        others = {name for name, [answer] in evaluates.items()
                  if answer and self.writers.label(name) == self.writers.OTHER_JOB}
        self.assertEqual(others, {"CLIP_TRACK_MARKERS", "CLIP_SOLVE_CAMERA", "QUADRIFLOW_REMESH", "TRACE_IMAGE",
                                  "UV_PACK"})
        self.assertTrue(set(self.writers.LABELS) - {self.writers.ANY_PREVIEW}
                        <= {name for name, [answer] in evaluates.items() if answer})

    def test_the_native_count_covers_the_previews_that_use_the_documents_depsgraph(self):
        preview = (ROOT / "source/blender/editors/render/render_preview.cc").read_text(encoding="utf-8")
        # The functions whose job thread reads an IconPreview's depsgraph (the document's) ...
        readers = set(re.findall(r"^static \w+ \*?(\w+)\([^)]*IconPreview \*preview[^)]*\)\n\{(?:(?!^\}).)*?"
                                 r"preview->depsgraph", preview, re.S | re.M))
        self.assertEqual(readers, {"action_preview_render_prepare", "action_preview_render", "scene_preview_render"})
        # ... are reached from exactly the switch cases the count names.
        start = preview.index("static void icon_preview_startjob_all_sizes(")
        sizes = preview[start:preview.index("\n}\n", start)]
        cases = re.findall(r"case (ID_\w+):\n((?:(?!case ID_|default:).)*)", sizes, re.S)
        using = {kind for kind, block in cases if re.search(r"\b(action_preview_render|scene_preview_render)\(", block)}
        self.assertEqual(using, {"ID_AC", "ID_SCE"})
        borrows = preview[preview.index("static bool preview_borrows_document_depsgraph("):]
        self.assertIn("ELEM(GS(id->name), ID_SCE, ID_AC)", borrows[:borrows.index("\n}\n")])
        # Counted from the job's set-up until its data is freed, whichever way the job ends or is replaced.
        job = preview[preview.index("bool ED_preview_icon_job("):]
        job = job[:job.index("\n}\n")]
        self.assertLess(job.index("ip->borrows_document_depsgraph = preview_borrows_document_depsgraph(id);"),
                        job.index("WM_jobs_customdata_set(wm_job, ip, icon_preview_free);"))
        free = preview[preview.index("static void icon_preview_free(void *customdata)"):]
        free = free[:free.index("\n}\n")]
        self.assertLess(free.index("document_depsgraph_previews--;"), free.index("MEM_delete(ip);"))
        self.assertEqual(preview.count("document_depsgraph_previews++;"), 1)
        self.assertEqual(preview.count("document_depsgraph_previews--;"), 1)
        work = (ROOT / "source/blender/python/intern/bpy_angelo_jobs_work.cc").read_text(encoding="utf-8")
        self.assertIn("return PyBool_FromLong(ED_preview_document_depsgraph_jobs());", work)


    def test_every_scene_preview_draws_a_graph_that_was_evaluated(self):
        # B10: a scene nothing showed has no evaluated graph (its evaluated scene is null). Reviews r32 and r33: that
        # first evaluation must never run while a job's thread evaluates or writes the document, nor run a handler
        # (one can free the preview or start a job), nor allocate the graph before it may run.
        preview = (ROOT / "source/blender/editors/render/render_preview.cc").read_text(encoding="utf-8")
        def body(signature):
            text = preview[preview.index(signature):]
            return text[:text.index("\n}\n")]
        helper = body("static Depsgraph *scene_preview_depsgraph(Main *bmain, Scene *scene)")
        self.assertEqual(preview.count("BKE_scene_ensure_depsgraph("), 1)
        self.assertLess(helper.index("BKE_scene_ensure_depsgraph("),
                        helper.index("BKE_scene_graph_evaluate_for_preview(depsgraph, bmain)"))
        # r34: an agent's stage scene gets nothing allocated (its unevaluated graph's scene must not be read).
        self.assertLess(helper.index("if (BKE_angelo_is_stage_scene(*scene)) {\n    return nullptr;"),
                        helper.index("BKE_scene_ensure_depsgraph("))
        self.assertNotIn("BKE_scene_graph_evaluated_ensure", preview)
        # The job: no evaluation or graph at its set-up; the window manager holds it while such jobs run, and its
        # init (main thread, when it really starts) takes the graph.
        job = body("bool ED_preview_icon_job(")
        fetched = job.index("WM_jobs_get(")
        self.assertLess(job.index("depsgraph = CTX_data_ensure_evaluated_depsgraph(C);"), fetched)
        self.assertLess(job.index("if (!scene_preview && preview_borrows_document_depsgraph(id)) {"),
                        job.index("CTX_data_ensure_evaluated_depsgraph(C)"))
        self.assertIn("(scene_preview ? WM_JOB_AFTER_DOCUMENT_WRITERS :", job)
        self.assertIn("icon_preview_startjob_all_sizes, icon_preview_initjob, nullptr, icon_preview_endjob", job)
        self.assertNotIn("scene_preview_depsgraph(", job)
        init = body("static void icon_preview_initjob(void *customdata)")
        # r34: decided by the preview's own flag, and never touching a scene deleted while its job waited.
        self.assertLess(init.index("if (!ip->scene_preview || ip->depsgraph != nullptr) {"),
                        init.index("PRV_TAG_DEFERRED_DELETE"))
        self.assertLess(init.index("PRV_TAG_DEFERRED_DELETE"),
                        init.index("ip->depsgraph = scene_preview_depsgraph(ip->bmain, ip->scene);"))
        self.assertIn("ip->scene_preview = scene_preview;", job)
        # r35: every evaluation that runs handlers or drivers runs with the preview held (a free meanwhile is
        # deferred and drops the request), and the rendered ID, which need not own it, is found by session UID; the
        # job's start (its init may evaluate) is held too. Behaviour: test_blender_preview_requests_gui.
        held = body("static ID *preview_evaluate_held(const bContext *C,")
        self.assertLess(held.index("BKE_previewimg_angelo_hold(prv_img);"), held.index("evaluate();"))
        self.assertLess(held.index("evaluate();"), held.index("if (!BKE_previewimg_angelo_release(prv_img)) {"))
        self.assertIn("return BKE_libblock_find_session_uid(CTX_data_main(C), id_type, session_uid);", held)
        self.assertNotIn("BKE_previewimg_id_get", held)   # Generate Preview from Object: not the ID's own preview.
        self.assertLess(job.index("preview_evaluate_held(C, prv_img, id"),
                        job.index("BKE_previewimg_render_start(prv_img"))
        # r39 nit 2: only a preview that reads the document's evaluated graph (an action's pose) evaluates it at the
        # request; the others (materials, worlds, objects, ...) take the graph unevaluated, so a request from a draw
        # or a search list runs no handler that could free what the caller walks.
        self.assertLess(job.index("if (!scene_preview && preview_borrows_document_depsgraph(id)) {"),
                        job.index("preview_evaluate_held(C, prv_img, id"))
        self.assertIn("depsgraph = CTX_data_depsgraph_pointer(C);", job)
        self.assertEqual(job.count("CTX_data_ensure_evaluated_depsgraph(C)"), 1)
        self.assertLess(job.index("BKE_previewimg_angelo_hold(prv_img);\n  WM_jobs_start("),
                        job.index("return BKE_previewimg_angelo_release(prv_img);"))
        # The synchronous render cannot wait: while such a job runs it leaves a cold scene's preview for later.
        render = body("bool ED_preview_icon_render(")
        busy = render.index("WM_jobs_document_evaluating_running(CTX_wm_manager(C))")
        self.assertLess(render.index("!scene_preview_graph_evaluated(icon_scene)"), busy)
        self.assertLess(busy, render.index("scene_preview_defer(prv_img, icon_size);"))
        self.assertLess(render.index("scene_preview_defer(prv_img, icon_size);"),
                        render.index("ip.depsgraph = scene_preview_depsgraph(ip.bmain, icon_scene);"))
        # r35 S3: the synchronous scene path's evaluation (drivers) is held like the others.
        self.assertLess(render.index("id = preview_evaluate_held(C, prv_img, id, [&]() {\n      "
                                     "ip.depsgraph = scene_preview_depsgraph("),
                        render.index("BKE_previewimg_render_start(prv_img"))
        exists = body("static bool scene_preview_graph_evaluated(Scene *scene)")
        self.assertIn("BKE_scene_get_depsgraph(", exists)
        self.assertNotIn("ensure", exists)
        draw = body("static void scene_preview_render(")
        self.assertLess(draw.index("if (depsgraph == nullptr || !DEG_evaluated_scene_is_available(depsgraph)) {"),
                        draw.index("DEG_get_evaluated_scene(depsgraph)"))
        # The evaluation itself: no callback, no write-back, never an agent's stage scene.
        scene = (ROOT / "source/blender/blenkernel/intern/scene.cc").read_text(encoding="utf-8")
        own = scene[scene.index("bool BKE_scene_graph_evaluate_for_preview(Depsgraph *depsgraph, Main *bmain)"):]
        own = own[:own.index("\n}\n")]
        self.assertNotIn("BKE_callback_exec", own)
        self.assertNotIn("WRITEBACK_YES", own)
        self.assertLess(own.index("if (BKE_angelo_is_stage_scene(*scene)) {\n    return false;"),
                        own.index("DEG_evaluate_on_refresh(depsgraph);"))
        # The window manager holds a job with the flag while one of those types runs.
        jobs = (ROOT / "source/blender/windowmanager/intern/wm_jobs.cc").read_text(encoding="utf-8")
        suspend = jobs[jobs.index("static void wm_jobs_test_suspend_stop("):]
        suspend = suspend[:suspend.index("\n}\n")]
        self.assertIn("(test->flag & WM_JOB_AFTER_DOCUMENT_WRITERS) &&\n          "
                      "WM_jobs_type_evaluates_document(wm_job.job_type)", suspend)
        # r34/r35: a kill asked from inside a job's own init (a driver evaluated there) waits until the init returns
        # and is done then, with no thread started; a run asked for after it starts, unless the job's window was
        # closed meanwhile. No window timer is needed. Behaviour: test_blender_preview_requests_gui.
        kill = jobs[jobs.index("static void wm_jobs_kill_job(wmWindowManager *wm, wmJob *wm_job)"):]
        kill = kill[:kill.index("\n}\n")]
        self.assertLess(kill.index("if (wm_job->angelo_initializing) {"), kill.index("BLI_threadpool_end("))
        start = jobs[jobs.index("static bool wm_jobs_start_ex(wmWindowManager *wm, wmJob *wm_job)\n{"):]
        start = start[:start.index("\n}\n")]
        self.assertLess(start.index("wm_job->angelo_initializing = true;"), start.index("wm_job->initjob("))
        self.assertLess(start.index("return wm_jobs_end_killed_run(wm, wm_job);"), start.index("BLI_threadpool_init("))
        ended = jobs[jobs.index("static bool wm_jobs_end_killed_run(wmWindowManager *wm, wmJob *wm_job)\n{"):]
        ended = ended[:ended.index("\n}\n")]
        self.assertLess(ended.index("wm_job_end(wm, wm_job);"), ended.index("return wm_jobs_start_ex(wm, wm_job);"))
        self.assertLess(ended.index("if (wm_job->angelo_window_gone) {"),
                        ended.index("return wm_jobs_start_ex(wm, wm_job);"))
        self.assertNotIn("angelo_kill_pending", jobs[jobs.index("void wm_jobs_timer(wmWindowManager *wm"):])
        # r36 MUST: a window closed by code a timer ran only tags its timers; the outermost timer loop deletes them.
        window = (ROOT / "source/blender/windowmanager/intern/wm_window.cc").read_text(encoding="utf-8")
        self.assertEqual(window.count("wm_window_timers_delete_removed(wm);"), 2)
        self.assertEqual(window.count("if (wm_timers_processing == 0) {\n    wm_window_timers_delete_removed(wm);"), 2)
        timer_end = jobs[jobs.index("void wm_jobs_timer_end(wmWindowManager *wm, wmTimer *wt)"):]
        timer_end = timer_end[:timer_end.index("\n}\n")]
        self.assertIn("wm_job->wt = nullptr;", timer_end)
        # r37 MUST 1: a file read (it replaces the window manager with its timers and jobs) is refused from code a
        # timer loop or a job's init runs; r37 MUST 2: preview walks request nothing from inside an ID walk.
        files = (ROOT / "source/blender/windowmanager/intern/wm_files.cc").read_text(encoding="utf-8")
        admit = files[files.index("static bool wm_file_restore_admit(ReportList *reports)"):]
        admit = admit[:admit.index("\n}\n")]
        self.assertIn("wm_file_undo_restore_admit(reports)", admit)   # test_native_document_gate pins the rest.
        operators = (ROOT / "source/blender/windowmanager/intern/wm_operators.cc").read_text(encoding="utf-8")
        walk = operators[operators.index("static int previews_id_ensure_callback("):]
        walk = walk[:walk.index("\n}\n")]
        self.assertNotIn("icon_render_id", walk)
        restart = preview[preview.index("void ED_preview_restart_work(const bContext *C)"):]
        restart = restart[:restart.index("\n}\n")]
        walk_end = restart.index("FOREACH_MAIN_ID_END;")
        self.assertNotIn("icon_render_id", restart[:walk_end])
        query = (ROOT / "source/blender/depsgraph/intern/depsgraph_query.cc").read_text(encoding="utf-8")
        available = query[query.index("bool DEG_evaluated_scene_is_available(const Depsgraph *graph)"):]
        self.assertIn("return scene_cow != nullptr && deg::deg_eval_copy_is_expanded(&scene_cow->id);",
                      available[:available.index("\n}\n")])

if __name__ == "__main__":
    unittest.main()
