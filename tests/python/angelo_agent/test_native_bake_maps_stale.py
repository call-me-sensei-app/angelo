# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A bake whose image changed while it sampled publishes nothing, says so, and offers the same bake again.

Maintainer's audit of F5final16 (the #303 race): Blender's bake job wrote its result into the live image after checking
its size, with no lock between, so a tile resized, reloaded or painted meanwhile could take stale pixels (or a freed
buffer could be written). Now ``bake_targets_output_internal`` (object_bake_api.cc) holds the job's main-thread lock
from its checks to the last pixel and writes only into the image it recorded before sampling (session UID, tile,
size, pixel revision and source revision unchanged; a buffer Cycles' bake sync frees and reads again changes neither),
and marks the run's scene ``angelo_bake_stale`` when it refused one (cleared at each bake's start). Here, on a
stand-in ``bpy``: a texture-set step never reads a refused bake as written and takes the mark once
(``StepRun.stale``); the set then fails with ``DESTINATION_CHANGED`` unless an earlier failure stands
(``bake_maps_lifecycle.undone``); the bake job reads its own destination evidence; the card's failed
corner offers Try Again for that reason only. The write itself is proved in GUI and background builds (red/green).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import contextlib
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(HERE))
import card_gallery  # noqa: E402
import host_waits  # noqa: E402  Waits on the work's own signal, capped only against a hang.
from addon_stand_in_import import import_against_stand_ins  # noqa: E402
from angelo_agent import bake_maps_card_corner as corner, card_kit as kit  # noqa: E402
from test_native_bake_card_fold import KEY, SMALL, VIEW_1600, laid_out  # noqa: E402


class Image(dict):
    """An image's ID properties (``pop`` as bpy_struct's)."""


class StepTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        (cls.steps, cls.lifecycle, cls.targets) = import_against_stand_ins(
            mock.MagicMock(), ["bake_maps_steps", "bake_maps_lifecycle", "job_bake_targets"])

    def run_of(self, marked):
        """A step whose bake's scene carries the run's mark (``marked``), with one scratch image."""
        cls = self.steps.StepRun
        run = cls.__new__(cls)
        scene = Image(angelo_bake_stale=1) if marked else Image()
        image = Image()
        run.__dict__.update(image=image, images=[image], cover_image=None, hits_image=None, windowed=True)
        run.scene = scene
        run.undo = mock.Mock(return_value=None)
        return run, scene

    def test_a_step_reads_the_runs_mark_once(self):
        for marked in (False, True):
            with self.subTest(marked=marked):
                run, scene = self.run_of(marked)
                self.assertEqual(run.stale(), marked)
                self.assertNotIn("angelo_bake_stale", scene, "the mark read is removed")
                self.assertFalse(run.stale(), "read once: a later run starts clean")
        run, scene = self.run_of(True)
        run._window = mock.Mock(side_effect=RuntimeError("The bake's window closed."))
        self.assertTrue(run.stale(), "closing the window leaves the job's scene to read")
        self.assertNotIn("angelo_bake_stale", scene)
        run.scene = None
        self.assertFalse(run.stale(), "the job's scene was removed")

    def test_a_refused_step_never_reads_as_written(self):
        """Review of 67d29f4254c (MUST 2): the person's paint or resize marks the image changed (``is_dirty``), so a
        refused single-pass step read as written and the job took their pixels. The mark decides first, and is
        left for ``undone`` to read."""
        for marked in (True, False):
            with self.subTest(marked=marked):
                run, scene = self.run_of(marked)
                run.step = SimpleNamespace(bake_type="AO")
                run.image.is_dirty = True
                self.assertEqual(run.wrote(), not marked)
                self.assertEqual(scene.get("angelo_bake_stale"), 1 if marked else None, "left for undone")

    def runner(self, failure=None, write_error=None):
        return SimpleNamespace(failure=failure, notes={}, overrides=SimpleNamespace(note=mock.Mock()),
                               writer=SimpleNamespace(release_bake=mock.Mock(), error=write_error))

    def test_a_stale_bake_is_the_sets_failure_and_its_scratch_data_goes_back(self):
        runner, (run, _scene) = self.runner(), self.run_of(True)
        self.assertIsNone(self.lifecycle.undone(runner, run))
        self.assertEqual(str(runner.failure), self.steps.DESTINATION_CHANGED)
        run.undo.assert_called_once_with()
        runner.writer.release_bake.assert_called_once_with()
        runner.overrides.note.assert_called_once_with(self.steps.NOTES_KEY, runner.notes)

    def test_any_other_unwritten_bake_and_an_earlier_failure_stay_as_they_were(self):
        earlier = RuntimeError("the merge failed")
        for failure, write_error, marked in ((None, None, False), (earlier, None, True), (None, OSError(28), True)):
            with self.subTest(failure=failure, write_error=write_error, marked=marked):
                runner, (run, scene) = self.runner(failure, write_error), self.run_of(marked)
                self.lifecycle.undone(runner, run)
                self.assertIs(runner.failure, failure)
                self.assertNotIn("angelo_bake_stale", scene, "the mark removed either way")
                run.undo.assert_called_once_with()

    def test_unresolved_cleanup_retains_its_records_and_an_earlier_write_error(self):
        for write_error in (None, OSError("disk full")):
            with self.subTest(write_error=write_error):
                runner, (run, _scene) = self.runner(write_error=write_error), self.run_of(False)
                runner.notes = {"graphs": [{"material": 1}]}
                run.undo.return_value = runner.notes
                self.lifecycle.undone(runner, run)
                runner.overrides.note.assert_called_once_with(self.steps.NOTES_KEY, runner.notes)
                if write_error is None:
                    self.assertEqual(runner.failure.code, "RECOVERY_REQUIRED")
                else:
                    self.assertIsNone(runner.failure)
                    self.assertIs(runner.writer.error, write_error)

    def test_a_bake_job_takes_its_own_destination_records(self):
        scene = Image(_angelo_bake_destinations=[7, 42, 2, 2, -1, 56, 3, 1], angelo_bake_stale=[9])
        write = self.targets.DestinationWrite
        self.assertEqual(self.targets.take_destination_evidence(scene),
                         {7: write((42, 2), False, True), 0xFFFFFFFF: write((56, 3), True, False)})
        self.assertEqual(scene, {"angelo_bake_stale": [9]}, "a stock bake's scene mark is independent")
        self.assertEqual(self.targets.take_destination_evidence(scene), {})


class CardTests(unittest.TestCase):
    def card(self, stack, reason):
        card = card_gallery.FACTORIES[KEY](stack)
        card.phase, card.record = "failed", {"status": "failed", "reason": reason}
        return card

    def actions(self, card):
        plan = laid_out(card, SMALL, region=VIEW_1600)
        return plan, {action for _rect, action, _value in plan.hits}

    def test_only_a_changed_image_offers_try_again(self):
        from angelo_agent.bake_maps_spec import DESTINATION_CHANGED
        for reason, offered in ((DESTINATION_CHANGED, True), ("Blender's bake wrote no texel", False), ("", False)):
            with self.subTest(reason=reason), contextlib.ExitStack() as stack:
                _plan, actions = self.actions(self.card(stack, reason))
                self.assertEqual("again" in actions, offered, actions)
                self.assertIn("close", actions)

    def test_try_again_bakes_the_cards_choices_again(self):
        from angelo_agent.bake_maps_spec import DESTINATION_CHANGED
        with contextlib.ExitStack() as stack:
            card = self.card(stack, DESTINATION_CHANGED)
            plan, _actions = self.actions(card)
            rect = next(rect for rect, action, _value in plan.hits if action == "again")
            self.assertEqual(kit.hit_test(plan, rect[0] + rect[2] / 2, rect[1] + rect[3] / 2), ("again", None))
            phases = []
            with mock.patch.object(type(card), "_bake", lambda self, host, node: phases.append((self.phase, node))):
                card.act("again", None, SimpleNamespace(redraw=lambda: None))
                self.assertEqual(phases, [("compose", card.light.node)], "baked from the compose state")
                card.phase = "running"
                card.act("again", None, SimpleNamespace(redraw=lambda: None))
                card.phase, card.record = "failed", {"status": "failed", "reason": "Blender's bake wrote no texel"}
                card.act("again", None, SimpleNamespace(redraw=lambda: None))
                self.assertEqual(len(phases), 1, "a running card's or another failure's stray click bakes nothing")
            self.assertIn("again", type(card).scene_actions, "only in a window showing the card's scene, as Bake")


class NativeWriteTests(unittest.TestCase):
    """What the GUI proof exercises, pinned in the source: the write's checks and the lock sit before its first
    pixel, and the images it refused are marked on the main thread."""

    def body(self, source, signature):
        body = source[source.index(signature):]
        return body[:body.index("\n}\n")]

    def test_the_write_holds_the_lock_and_checks_the_destination_before_any_pixel(self):
        source = (ROOT / "source/blender/editors/object/object_bake_api.cc").read_text(encoding="utf-8")
        caller = self.body(source, "static bool bake_targets_output_internal(")
        # Checked under the lock, composed without it, checked again and handed over under it (review of c79fdd488f0:
        # held across the composing, the lock parked the main thread 0.6 s per 4K image).
        lock = "const AngeloMainThreadLock main_thread(wm_job);"
        order = [caller.index(lock), caller.index("const AngeloDestination state = check();"),
                 caller.index("angelo_private_tile("), caller.index("angelo_compose_tile("), caller.rindex(lock),
                 caller.index("AngeloDestination state = check();", caller.rindex(lock)),
                 caller.index("angelo_tile_matches("), caller.index("angelo_publish_tile(")]
        self.assertEqual(order, sorted(order), "lock, check, private copy | compose | lock, check, match, hand over")
        self.assertEqual(caller.count(lock), 2)
        first_section = caller[caller.index(lock):caller.index("angelo_compose_tile(")]
        self.assertIn("\n    }\n", first_section, "the first locked section ends before the composing")
        check = caller[caller.index("auto check = [&]()"):caller.index("auto refuse = [&]")]
        for needle in ("angelo_destination_state(bkr, targets->images[first])", "angelo_tiles_ready("):
            with self.subTest(needle=needle):
                self.assertIn(needle, check)
        state = self.body(source, "static AngeloDestination angelo_destination_state(")
        for needle in ("angelo_image_alive(*bkr, bk_image.image, bk_image.angelo_image_uid)",
                       "angelo_stale.contains(", "!angelo_destination_unchanged(bk_image)"):
            with self.subTest(needle=needle):
                self.assertIn(needle, state)
        unchanged = self.body(source, "static bool angelo_destination_unchanged(")
        for needle in ("BKE_image_angelo_pixel_revision(bk_image.image) == bk_image.angelo_revision",
                       "angelo_source_revision.load(std::memory_order_relaxed) ==\n             bk_image.angelo_source_revision"):
            with self.subTest(needle=needle):
                self.assertIn(needle, unchanged)
        init = self.body(source, "static bool bake_targets_init_internal(")
        self.assertLess(init.index("AngeloMainThreadLock main_thread(bkr->angelo_wm_job);"),
                        init.index("BKE_image_acquire_ibuf("))
        record = init.index("angelo_destination_record(")
        self.assertTrue(record < init.index("BKE_image_acquire_ibuf(") or init.rindex("BKE_image_release_ibuf(") < record,
                        "recorded with no buffer held (a Viewer's acquire holds its lock)")
        publish = self.body(source, "static ImplicitSharingPtr<> angelo_publish_tile(")
        self.assertIn("assign_float_data(work->float_buffer.data, work->float_buffer.sharing_info)", publish,
                      "handed over in constant time, shared")
        self.assertIn("replaced = ibuf->float_buffer.sharing_info;", publish, "the replaced pixels' share goes back")
        # The replaced buffers are let go of once the second locked section has closed: freeing an 8K float buffer
        # under the lock parked the main thread ~105 ms (review of c79fdd488f0, SHOULD 3).
        # They live in a vector declared before the locked section in the same scope, so they are destroyed after the
        # lock is released (scope order), never under it.
        declared = caller.index("Vector<ImplicitSharingPtr<>> replaced;")
        lock_after = caller.index("const AngeloMainThreadLock main_thread(wm_job);", declared)
        self.assertLess(declared, lock_after)
        self.assertLess(lock_after, caller.index("replaced.append(angelo_publish_tile(", lock_after))
        self.assertNotIn("replaced", caller[:declared].split("static bool bake_targets_output_internal(")[-1])
        start = self.body(source, "static void bake_startjob(")
        self.assertLess(start.index("main_thread(std::in_place, bkr->angelo_wm_job);"),
                        start.index("angelo_baseline_take(bkr);"))
        self.assertLess(start.index("angelo_baseline_take(bkr);"), start.index("bake_objects_check("),
                        "the run's baseline in the same locked section as the clear, before it (review MUST 1)")
        record = self.body(source, "static void angelo_destination_record(")
        self.assertIn("angelo_baseline->lookup_ptr(&bk_image->image->id)", record)
        self.assertIn("baseline->uid == bk_image->angelo_image_uid", record)
        self.assertIn("baseline->revisions", record, "a destination is recorded at the run's baseline")
        self.assertLess(start.index("main_thread(std::in_place, bkr->angelo_wm_job);"), start.index("bake_objects_check("))
        self.assertLess(start.index("bake_objects_check("), start.index("bake_targets_clear("))
        self.assertLess(start.index("bake_targets_clear("), start.index("main_thread.reset();"))
        record = self.body(source, "static void angelo_destination_record(")
        self.assertLess(record.index("angelo_tracks_revisions("), record.index("angelo_revisions("),
                        "a Viewer or Render Result is written as before 2.2.0, never recorded under its lock")
        tracks = self.body(source, "static bool angelo_tracks_revisions(")
        for kind in ("IMA_TYPE_R_RESULT", "IMA_TYPE_COMPOSITE"):
            self.assertIn(kind, tracks)
        stop = start[start.index("bake_has_been_canceled(bkr)"):]
        self.assertLess(stop.index("return;"), stop.index("RE_SetReports(bkr->render, bkr->reports);"),
                        "a Stop before the clear returns before attaching the reports")
        self.assertLess(stop.index("RE_SetReports(bkr->render, bkr->reports);"),
                        stop.index("RE_SetReports(bkr->render, nullptr);"))
        for callback in ("static void bake_job_end(",
                         "static wmOperatorStatus bake_exec("):
            with self.subTest(callback=callback):
                self.assertIn("angelo_mark_stale(", self.body(source, callback))


class PoolTests(unittest.TestCase):
    def test_a_failed_job_settles_its_future_and_keeps_no_locals(self):
        """Review of 67d29f4254c (SHOULD 4): a failed job's frames, its chained exceptions' included, drop their
        locals; an exception whose traceback cannot be read still settles its future."""
        import gc
        import weakref
        from angelo_agent import guard_work
        pool = guard_work.Pool(1, "test-stale")
        self.addCleanup(pool.shutdown, wait=False)

        class Held:
            pass

        refs = []

        def fails():
            held = Held()
            refs.append(weakref.ref(held))
            try:
                raise KeyError("inner")
            except KeyError:
                raise ValueError("outer")

        class Odd(Exception):
            @property
            def __traceback__(self):
                raise RuntimeError("unreadable")

        def odd():
            raise Odd()
        failed = pool.submit(fails)
        with self.assertRaises(ValueError):
            failed.result(timeout=host_waits.CAP_S)
        gc.collect()
        self.assertIsNone(refs[0](), "the failed frame's locals were cleared")
        with self.assertRaises(Odd):
            pool.submit(odd).result(timeout=host_waits.CAP_S)


if __name__ == "__main__":
    unittest.main()
