# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Restart to Update goes on only after its own save, and leaves nothing registered behind it, whatever happens while
it waits (the maintainer's final audit of 2.2.0, P1-13 and P2; the review of 7dcf445cc78; ``update_restart_phase``).

* An untitled file's Save As is the restart's own operator (``update_restart_save_as``, one ``token`` per restart):
  only its confirmed save goes on, its cancel ends the watch at once, and no other save (an ordinary File > Save,
  while its File Browser is up or after it was cancelled), no Asset Browser and no other operator's File Browser
  ever counts. A browser left from an ended restart still saves, and starts nothing. A restored document's first Save
  asks a native question the restart can't see answered: Save and Restart says to save it first.
* A second answer (the card answered twice, Restart to Update pressed again) replaces the first watch: one timer,
  one handler, and the first browser's token no longer counts.
* A setup that fails part-way, a Save As that cannot open, an error in the settle and the add-on's unregister each
  end the phase with every handler and timer it added; the watch's poll is persistent, so a refused Restore that
  drops plain timers without a load still ends it.
* Handler lists are compared by identity: no other add-on's ``__eq__`` runs (``handler_owner``, restore_load_handlers,
  chat_launcher).

Every case fails on 6434e7ca097 (its own-save control too: there the restart opened Blender's own Save As), on the
stand-in bpy of test_native_app_notices.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HERE = Path(__file__).resolve().parent
ADDON = HERE.parents[2] / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(HERE))
import test_native_update_ready as ready  # noqa: E402
import notices_fakes  # noqa: E402
from test_native_update_restart_saves import Catalogs  # noqa: E402
from angelo_agent import restore_load_handlers, update_restart_handoff as handoff  # noqa: E402

LATER = 5.0   # Past the watch's wait for its own File Browser.
OWN = "ANGELO_OT_restart_save_as"


def browser(pointer, ui_type="FILES", operator=None, token=None):
    """A ``FILE_BROWSER`` area: the File Browser an operator runs in (``operator``: its C idname, ``token`` its
    restart), or an Asset Browser (``ui_type='ASSETS'``, no operator)."""
    op = None if operator is None else SimpleNamespace(bl_idname=operator, properties=SimpleNamespace(token=token))
    return SimpleNamespace(type='FILE_BROWSER', ui_type=ui_type, spaces=SimpleNamespace(active=SimpleNamespace(
        active_operator=op)), as_pointer=lambda: pointer, session_uid=pointer)


class Nosy:
    """Another add-on's handler whose ``__eq__`` must never run (it counts every call)."""

    calls = 0

    def __call__(self, *_args):
        pass

    def __eq__(self, other):
        Nosy.calls += 1
        return False

    __hash__ = object.__hash__


class PhaseCase(ready.RestartCase):
    def setUp(self):
        super().setUp()
        phases = getattr(self.restart, "phases", None)   # None before the fix (6434e7ca097): these tests still run.
        if phases is not None:
            phases.end_live()   # Nothing of another test's restart.
            self.addCleanup(phases.end_live)
        self.catalogs = Catalogs(unsaved=False)
        patch = mock.patch.object(self.restart, "_native_jobs", lambda: self.catalogs)
        patch.start()
        self.addCleanup(patch.stop)
        self.areas = self.bpy.context.window_manager.windows[0].screen.areas
        self.doubled = []
        timers, register = self.bpy.app.timers, self.bpy.app.timers.register

        def counting(function, first_interval=0.0, persistent=False):
            if timers.is_registered(function):
                self.doubled.append(function.__name__)   # Blender would run it twice.
            register(function, first_interval=first_interval, persistent=persistent)
        timers.register = counting
        self.saved_as = []

        def save_as(*args, **kwargs):   # The save the restart's own File Browser runs (its path given).
            self.saved_as.append(kwargs.get("filepath"))
            self.catalogs.saved()
            return {'FINISHED'}
        self.bpy.ops.wm.save_as_mainfile = save_as

    def restart_handlers(self):
        """Every handler of the restart's watch and settle in any app-handler list (a started installer's own change
        handler, ``_installer_document_changed``, belongs to the installer's record, not to a phase)."""
        mine = (self.restart.__name__, handoff.__name__)
        return [getattr(h, "__name__", h) for name in notices_fakes.APP_HANDLER_LISTS
                for h in getattr(self.bpy.app.handlers, name) if getattr(h, "__module__", "") in mine
                and h is not self.restart._installer_document_changed]

    def restart_timers(self):
        mine = (self.restart.__name__, handoff.__name__)
        return [f.__name__ for f in self.bpy.app.timers.registered if f.__module__ in mine
                and f is not self.restart._poll_installer]   # A started installer's own poll, not a phase's.

    def later(self):
        with mock.patch.object(self.restart.time, "monotonic", return_value=time.monotonic() + LATER):
            self.run_timers()

    def save_card(self):
        self.bpy.data.is_dirty = True
        self.press()
        self.shown("update_save").act("save", None, self.host)

    def token(self):
        """The token the restart's own Save As was opened with (its last opening)."""
        opened = [op for op in self.n.record.operators if op[0] == "angelo.restart_save_as"]
        self.assertTrue(opened, "the restart opens its own Save As, never wm.save_as_mainfile's File Browser")
        return opened[-1][2]["token"]

    def own_browser(self, pointer=904):
        area = browser(pointer, operator=OWN, token=self.token())
        self.areas.append(area)   # Blender opens it on a later event-loop pass.
        return area

    def confirm(self, token, path="/work/new.blend"):
        """The person's Save in that File Browser: Blender runs the operator's execute."""
        return self.restart._saved_as(token, path)

    def an_ordinary_save(self, path="/work/new.blend"):
        """The person's own File > Save (or a Save As elsewhere): Blender saves and runs save_post."""
        self.bpy.data.filepath, self.bpy.data.is_dirty = path, False
        for handler in list(self.bpy.app.handlers.save_post):
            handler(path, None)
        self.run_timers()
        self.settle()

    def assert_nothing_left(self):
        self.assertIsNone(self.restart._watch)
        self.assertEqual((self.restart_handlers(), self.restart_timers()), ([], []))
        self.assertFalse(self.catalogs.save_with_file, "the quit dialog's catalog setting is as it was")

    def assert_nothing_started(self):
        self.assertEqual((self.started, self.quit_requests()), ([], []))


class OwnSaveTests(PhaseCase):
    def test_its_own_confirmed_save_hands_over(self):   # The positive control.
        self.save_card()
        token = self.token()
        self.own_browser()
        self.later()
        self.assertIsNotNone(self.restart._watch, "waits while its own File Browser is up")
        self.assertFalse(self.catalogs.save_with_file, "the catalog setting changes only around its own save")
        self.assertEqual(self.confirm(token), {'FINISHED'})
        self.settle()
        self.assertEqual((self.saved_as, self.started[0].open_file), (["/work/new.blend"], "/work/new.blend"))
        self.assertEqual((self.catalogs.seen_at_save, self.catalogs.save_with_file), ([True], False))
        self.assert_nothing_left()

    def test_an_ordinary_save_while_its_browser_is_up_never_hands_over(self):   # Review MUST 1.
        self.save_card()
        self.own_browser()
        self.an_ordinary_save()
        self.assert_nothing_started()
        self.assertIsNotNone(self.restart._watch, "still waiting for its own Save")

    def test_an_ordinary_save_after_its_cancel_never_hands_over(self):   # Review MUST 1: the sequence it named.
        self.save_card()
        token = self.token()
        self.own_browser()
        self.restart._save_as_cancelled(token)   # The person cancels the restart's File Browser.
        self.assert_nothing_left()
        self.an_ordinary_save()
        self.assert_nothing_started()

    def test_an_asset_browser_never_keeps_it_waiting_and_a_later_save_never_quits(self):
        self.areas.extend([browser(901, ui_type="ASSETS"), browser(902, operator="WM_OT_open_mainfile"),
                           browser(903, operator="WM_OT_save_as_mainfile"), browser(905, operator=OWN, token="old")])
        self.save_card()
        self.later()   # Its own File Browser never came up (or is gone): the others never count.
        self.assert_nothing_left()
        self.an_ordinary_save("/work/castle.blend")
        self.assert_nothing_started()

    def test_a_browser_of_an_ended_restart_saves_and_starts_nothing(self):
        self.save_card()
        token = self.token()
        self.restart.phases.end_live()   # Ended meanwhile (a newer decision, an open, the add-on's unregister).
        self.assertEqual(self.confirm(token), {'FINISHED'})
        self.settle()
        self.assertEqual(self.saved_as, ["/work/new.blend"], "the person asked for that save")
        self.assert_nothing_started()

    def test_the_name_confirmed_is_the_name_written(self):   # Review of 4418105e54b, MUST 1.
        from angelo_agent.update_restart_save_as import ANGELO_OT_restart_save_as as operator, blend_path
        self.assertEqual([blend_path(p) for p in ("/w/scene", "/w/scene.", "/w/a.ble", "/w/a.blend.gz", "/w/A.BLEND",
                                                  "/w/a.txt")],
                         ["/w/scene.blend", "/w/scene.blend", "/w/a.ble", "/w/a.blend.gz", "/w/A.BLEND",
                          "/w/a.txt.blend"])   # Blender's wm_save_mainfile_check, before its Overwrite warning.
        edited = SimpleNamespace(filepath="/w/scene")
        self.assertTrue(operator.check(edited, None))
        self.assertEqual(edited.filepath, "/w/scene.blend")
        self.assertFalse(operator.check(edited, None))
        long_name = SimpleNamespace(filepath="/" + "a" * 1018)   # 1019 bytes: no room for ".blend" in FILE_MAX.
        self.assertFalse(operator.check(long_name, None))
        self.assertEqual(long_name.filepath, "/" + "a" * 1018, "never extended past Blender's path buffer")
        for cut in ("/" + "a" * 1016 + ".blend",   # 1,023 bytes: Blender's cut join.
                    "/" + "a" * 1011 + ".blend"):   # 1,018: the cut after RNA dropped 5 bytes of a 6-byte sequence.
            refused = SimpleNamespace(filepath=cut, token="old")
            self.assertEqual(operator.execute(refused, None), {'CANCELLED'}, "a path Blender may have cut: never written")
        self.assertIn("Angelo did not restart", [c.title for c in self.queued("notice")], "said, even superseded")
        self.n.card_host._queue.clear()
        self.save_card()
        unshown = SimpleNamespace(filepath="/w/scene", token=self.token())
        self.assertEqual(operator.execute(unshown, None), {'CANCELLED'})   # Never written under another name.
        self.assertEqual(self.saved_as, [])
        self.assertIn("Angelo did not restart", [c.title for c in self.queued("notice")])
        self.assert_nothing_left()
        self.save_card()
        shown = SimpleNamespace(filepath="/w/scene.blend", token=self.token(), report=lambda *a: None)
        self.assertEqual(operator.execute(shown, None), {'FINISHED'})
        self.assertEqual(self.saved_as, ["/w/scene.blend"], "the confirmed path, unchanged")

    def test_a_decision_revoked_during_its_save_never_hands_over(self):   # Review of 4418105e54b, MUST 2.
        self.save_card()

        def save_as(*args, **kwargs):   # A save_post callback (another add-on) answers a newer card meanwhile.
            self.saved_as.append(kwargs["filepath"])
            self.restart.phases.end_live()
            return {'FINISHED'}
        self.bpy.ops.wm.save_as_mainfile = save_as
        self.assertEqual(self.confirm(self.token()), {'FINISHED'})
        self.settle()
        self.assertEqual(self.saved_as, ["/work/new.blend"])
        self.assert_nothing_started()
        self.assert_nothing_left()

    def test_a_save_that_leaves_another_file_open_never_hands_over(self):   # Review of 4418105e54b, MUST 2.
        self.save_card()

        def save_as(*args, **kwargs):   # A save_post callback saved elsewhere and made that file the document.
            self.bpy.data.filepath = "/work/elsewhere.blend"
            return {'FINISHED'}
        self.bpy.ops.wm.save_as_mainfile = save_as
        self.assertEqual(self.confirm(self.token()), {'FINISHED'})
        self.settle()
        self.assert_nothing_started()
        self.assertIn("Angelo did not restart", [c.title for c in self.queued("notice")])
        self.assert_nothing_left()

    def test_a_restored_document_is_never_saved_through_a_question_the_restart_cannot_see(self):
        self.bpy.data.filepath = "/work/stool.blend"
        with mock.patch.object(self.restart, "_restored_question", lambda: True):
            self.save_card()
        self.assertIn("Angelo did not restart", [c.title for c in self.queued("notice")])
        self.assertEqual([op[0] for op in self.n.record.operators if op[0].startswith("wm.save")], [])
        self.assert_nothing_left()
        self.an_ordinary_save("/work/stool.blend")   # Their own File > Save (its question answered) afterwards.
        self.assert_nothing_started()


class ReentryTests(PhaseCase):
    def check_one_watch(self, first):
        self.assertEqual(self.doubled, [], "never two of the watch's timer")
        self.assertEqual(sum(h is self.restart._document_replaced for h in self.bpy.app.handlers.load_post), 1)
        second = self.token()
        self.assertNotEqual(first, second)
        self.restart._save_as_cancelled(first)   # The first browser's cancel: not this restart's.
        self.assertIsNotNone(self.restart._watch)
        self.restart._save_as_cancelled(second)
        self.assert_nothing_left()
        self.an_ordinary_save()
        self.assert_nothing_started()

    def test_the_save_card_answered_twice_watches_once(self):
        self.bpy.data.is_dirty = True
        self.press()
        card = self.shown("update_save")
        card.on_choice("save")
        first = self.token()
        card.on_choice("save")   # The same answer arrives again while the first Save As is up.
        self.check_one_watch(first)

    def test_restart_pressed_again_while_the_save_as_is_up_watches_once(self):
        self.save_card()
        first = self.token()
        self.press()   # The update card's Restart to Update again: the save card again.
        self.shown("update_save").act("save", None, self.host)
        self.check_one_watch(first)

    def test_a_refused_press_still_ends_the_earlier_watch(self):   # Review SHOULD 1.
        self.save_card()
        self.reasons.append("an agent turn")   # This press is refused (work in progress).
        self.restart.begin(self.offer_, self.prepared, self.host)
        self.assert_nothing_left()

    def test_a_press_with_no_prepared_update_still_ends_the_earlier_watch(self):   # Review of 4418105e54b, SHOULD 1.
        self.save_card()
        self.restart.begin(self.offer_, None, self.host)   # Its ready entry evicted meanwhile.
        self.assert_nothing_left()

    def test_a_second_answer_of_dont_save_ends_the_watch_and_settles_once(self):
        self.save_card()
        self.press()
        self.shown("update_save").act("dont_save", None, self.host)
        self.assertIsNone(self.restart._watch)
        self.settle()
        self.assertEqual(len(self.started), 1)
        self.assertEqual(self.restart_handlers(), [])


class FailureTests(PhaseCase):
    def act_without_raising(self, card):
        try:
            card.act("save", None, self.host)
        except Exception as error:   # Before the fix: out of the card, with the watch left registered.
            self.fail("raised %r" % error)

    def test_a_save_as_that_cannot_open_leaves_nothing_watching(self):
        def broken(*_args, **_kwargs):
            raise RuntimeError("context is incorrect")
        self.bpy.ops.angelo.restart_save_as = broken
        self.bpy.ops.wm.save_as_mainfile = broken
        self.bpy.data.is_dirty = True
        self.press()
        self.act_without_raising(self.shown("update_save"))
        self.assertIn("Angelo did not restart", [c.title for c in self.queued("notice")])
        self.assert_nothing_left()

    def test_a_setup_that_fails_part_way_is_rolled_back(self):   # Review MUST 2.
        phases = getattr(self.restart, "phases", None)
        self.assertIsNotNone(phases, "one owner of the restart's handlers and timers")
        phase_type = type(phases.start(self.bpy, "probe"))
        phases.end_live()

        def failing(*_args, **_kwargs):
            raise RuntimeError("a stand-in timer failure")
        with mock.patch.object(phase_type, "timer", failing):
            self.bpy.data.is_dirty = True
            self.press()
            self.act_without_raising(self.shown("update_save"))
        self.assertIn("Angelo did not restart", [c.title for c in self.queued("notice")])
        self.assert_nothing_left()

    def test_a_refused_restore_that_drops_plain_timers_still_ends_the_watch(self):   # Review SHOULD 2.
        self.save_card()
        timers = self.bpy.app.timers
        for function in [f for f in timers.registered if f not in timers.persistent]:
            timers.registered.pop(function)   # Blender's window teardown before a Restore it then refused: no load.
        self.later()
        self.assert_nothing_left()

    def test_an_error_while_settling_ends_the_wait_and_says_so(self):
        stamp = self.restart._document_stamp
        calls = []

        def failing():
            calls.append(1)
            if len(calls) > 1:
                raise RuntimeError("a stand-in failure in the settle")
            return stamp()
        self.bpy.data.filepath = "/work/castle.blend"   # Saved: no save card, the settle starts at once.
        with mock.patch.object(self.restart, "_document_stamp", failing):
            self.restart.begin(self.offer_, self.prepared, self.host)
            self.assertTrue(self.restart_handlers(), "the settle listens for edits")
            try:
                self.settle()
            except RuntimeError as error:
                self.fail("raised %r" % error)
        self.assertEqual((self.restart_handlers(), self.restart_timers()), ([], []))
        self.assertIn("The update could not start", [c.title for c in self.queued("notice")])
        self.assertEqual(self.started, [])


class UnregisterTests(PhaseCase):
    def test_unregister_ends_the_save_as_watch(self):
        self.save_card()
        token = self.token()
        self.assertIs(sys.modules[self.restart.__name__], self.restart)
        self.ready.unregister()   # An add-on reload, or Blender's quit (addon_utils.disable_all).
        self.assert_nothing_left()
        notices_fakes.open_file(self.bpy, "/work/other.blend")
        self.assertEqual(self.confirm(token), {'FINISHED'})   # Its browser, if still up, saves and starts nothing.
        self.settle()
        self.assert_nothing_started()

    def test_unregister_cancels_its_open_file_browser_first(self):   # Review of 4418105e54b, SHOULD 2.
        self.areas.append(browser(905, operator=OWN, token="superseded"))   # An earlier restart's, still open.
        self.save_card()
        own = self.own_browser()
        self.areas.append(browser(906, operator="WM_OT_save_as_mainfile"))   # Someone else's: left alone.
        self.restart.unregister()
        self.assertEqual([op[0] for op in self.n.record.operators if op[0] == "file.cancel"], ["file.cancel"] * 2,
                         "each browser of the restart's Save As is cancelled as its Cancel button does")
        self.assert_nothing_left()
        module = self.restart.save_watch   # A reload before the close fires: its code run again in its namespace,
        exec(compile(Path(module.__file__).read_text(encoding="utf-8"), module.__file__, "exec"), vars(module))
        own.spaces.active.active_operator = None   # The class's removal freed its handler before the cancel arrived.
        self.run_timers()
        self.assertEqual([op[0] for op in self.n.record.operators if op[0] in ("wm.window_close",
                                                                                "screen.back_to_previous")],
                         ["screen.back_to_previous"], "a browser left without Save or Cancel is closed")

    def test_unregister_closes_its_browser_whose_save_or_cancel_is_queued(self):   # Reviews of 86400b8525a/7dcb2fc6de0.
        self.save_card()
        own = browser(907, operator=OWN, token=self.token())
        queued = notices_fakes.Window(pointer=2, areas=[own])
        queued.screen.is_temporary = True
        unrelated = notices_fakes.Window(pointer=3, areas=[browser(908)])   # Someone's own operatorless File Browser.
        unrelated.screen.is_temporary = True
        self.bpy.context.window_manager.windows.extend([queued, unrelated])
        switched = browser(909, operator=OWN, token=self.token())   # Another of its own, then switched to Assets.
        self.bpy.context.window_manager.windows.append(notices_fakes.Window(pointer=4, areas=[switched]))
        self.later()   # The watch's poll sees its own File Browsers.
        own.spaces.active.active_operator = None   # Its Save or Cancel pressed: the operator cleared, the event queued.
        switched.ui_type, switched.spaces.active.active_operator = 'ASSETS', None   # Now someone's Asset Browser.
        self.restart.unregister()
        self.run_timers()
        self.assertEqual([op[0] for op in self.n.record.operators if op[0] == "wm.window_close"], ["wm.window_close"],
                         "its own closed once; the unrelated File Browser left alone")

    def test_unregister_ends_the_settle_and_its_persistent_listeners(self):
        self.bpy.data.filepath = "/work/castle.blend"
        self.restart.begin(self.offer_, self.prepared, self.host)
        self.assertEqual(len(self.restart_handlers()), len(handoff.CHANGE_KINDS))
        self.ready.unregister()
        self.assertEqual((self.restart_handlers(), self.restart_timers()), ([], []))
        notices_fakes.open_file(self.bpy, "/work/other.blend")   # Nothing of the restart is left to see it.
        self.settle()
        self.assertEqual((self.started, self.queued("notice")), ([], []))

    def test_the_addons_unregister_ends_the_restart_before_any_other_teardown(self):   # Review MUST 3.
        tree = ast.parse((ADDON / "__init__.py").read_text(encoding="utf-8"))
        unregister = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "unregister")
        calls = [ast.unparse(n.func) for n in sorted((n for n in ast.walk(unregister) if isinstance(n, ast.Call)),
                                                     key=lambda n: (n.lineno, n.col_offset))
                 if ast.unparse(n.func).endswith(".unregister")]   # In source order.
        self.assertEqual(calls[0], "restart.unregister", calls[:3])


class IdentityTests(PhaseCase):
    def setUp(self):
        super().setUp()
        Nosy.calls = 0
        for name in ("save_post", "save_post_fail", "load_post", *handoff.CHANGE_KINDS):
            getattr(self.bpy.app.handlers, name).insert(0, Nosy())

    def test_the_restart_never_runs_another_handlers_eq(self):
        self.save_card()
        self.restart._save_as_cancelled(self.token())
        self.save_card()
        self.assertEqual(self.confirm(self.token()), {'FINISHED'})
        self.settle()   # The settle's listeners come and go, then the hand-over adds its own.
        self.assertEqual(len(self.started), 1)
        self.restart._detach_change_handlers()
        self.assertEqual(Nosy.calls, 0)

    def test_the_chat_launchers_unregister_compares_by_identity(self):
        tree = ast.parse((ADDON / "chat_launcher.py").read_text(encoding="utf-8"))
        unregister = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "unregister")
        text = ast.unparse(unregister)
        self.assertNotIn("in bpy.app.handlers", text)
        self.assertNotIn("handlers.load_post.remove", text)
        self.assertIn("handler_owner.drop(bpy.app.handlers.load_post, _load_post)", text)


class SameFileTests(unittest.TestCase):
    def test_only_the_saved_file_itself_hands_over(self):   # Review of 2ba770f29d0, SHOULD 2.
        import os
        import tempfile
        from angelo_agent import update_restart_save
        with tempfile.TemporaryDirectory() as folder:
            saved, other = os.path.join(folder, "scene.blend"), os.path.join(folder, "other.blend")
            Path(saved).write_bytes(b"BLENDER")
            self.assertTrue(update_restart_save.same_file(saved, os.path.join(folder, ".", "scene.blend")))
            self.assertFalse(update_restart_save.same_file(saved, other))
            os.replace(saved, other)   # A save_post callback moved it away.
            self.assertFalse(update_restart_save.same_file(saved, saved), "a file that can't be found is not saved")


class RestoreLoadHandlerIdentityTests(unittest.TestCase):
    def test_suspend_and_resume_compare_by_identity(self):
        Nosy.calls = 0

        def addon_handler(*_args):
            pass
        addon_handler._bpy_persistent = None
        kept = Nosy()
        handlers = SimpleNamespace(load_pre=[kept, addon_handler], load_post=[Nosy(), addon_handler])
        ui = SimpleNamespace(bpy=SimpleNamespace(app=SimpleNamespace(handlers=handlers)))
        with mock.patch.object(restore_load_handlers, "bundled", lambda _ui, callback: isinstance(callback, Nosy)):
            saved = restore_load_handlers.suspend(ui)
            self.assertEqual([len(handlers.load_pre), len(handlers.load_post)], [1, 1])
            restore_load_handlers.resume(saved)
        self.assertEqual(handlers.load_pre, [kept, addon_handler])
        self.assertEqual(Nosy.calls, 0, "kept_by_a_load's no-user-code guarantee holds for the list's others too")


if __name__ == "__main__":
    unittest.main()
