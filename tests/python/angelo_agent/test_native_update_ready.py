# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Installing updates inside Blender: update_ready (background preparation, the card's phases, throttling,
retries) and update_restart (never during work, the save prompt, the installer's hand-over, the next launch).

On the stand-in bpy of test_native_app_notices; preparation and the installer are stood in for (their own rules
are test_native_update_flow and test_native_update_install). The real thing: the end-to-end updates.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).
from host_waits import CAP_S  # noqa: E402  A completion wait's cap: only a hang reaches it.

import hashlib
import os
import io
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
import itertools  # noqa: E402
_WINDOW_UIDS = itertools.count(1)   # Window stand-ins' session numbers (input_policy keys by them).

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
import update_fixtures as ufx  # noqa: E402
import notices_fakes  # noqa: E402
from notices_fakes import Notices  # noqa: E402
from angelo_agent import app_version, managed_policy, update_check, update_feed, update_flow, update_state, work_guard  # noqa: E402

# The offered update: always newer than the running Angelo, whatever version this tree is labelled (a literal "1.1.0"
# became the running version on 1.1's label commit, and an update of the version that runs is no update).
_RUNNING = app_version.parse(app_version.current())
NEXT = "%d.%d.0" % (_RUNNING[0], _RUNNING[1] + 1)
LATER = "%d.%d.0" % (_RUNNING[0], _RUNNING[1] + 2)   # A release newer than NEXT.

NOTICE_VARIABLES = ("ANGELO_DISABLE_INTRO", "ANGELO_DISABLE_DEFAULT_CHAT", "ANGELO_ENABLE_APP_NOTICES")


class Policy:
    """The update keys of ``managed_policy.Policy``, and ``team_only`` that ``managed_policy.current`` reads."""
    team_only = False
    disable_update_check = False
    update_feed_url = ""
    disable_crash_reporting = False


class FakePreparer:
    """``update_flow.Preparer`` as update_ready uses it."""

    def __init__(self, root, outcome=None, reason=""):
        self.root, self.outcome, self.reason, self.prepared, self.valid = Path(root), outcome, reason, [], True
        self.cleaned, self.result_list = [], []

    def support(self):
        return self.reason, "/Applications/Angelo.app"

    def prepare(self, release, download, cancel=None, limit=None, progress=None):
        self.prepared.append(release.version)
        self.limit = limit
        if progress is not None:
            progress(download.size, download.size)
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome or update_flow.Ready(release.version, "macos", str(self.root / release.version / "staged"),
                                                 str(self.root / release.version), "/Applications/Angelo.app", "f", "full",
                                                 download_sha256=download.sha256)

    def still_valid(self, ready):
        return self.valid

    def work(self, version):
        return self.root / version

    def results(self):
        return list(self.result_list)

    def clean(self, keep=()):
        self.cleaned.append(set(keep))
        return []

    def clean_older(self, version):
        self.cleaned.append(("older than", version))
        return []

    def forget(self, version, unless=None):
        self.cleaned.append(("forget", version))
        return []

    def recall(self, version, download=None):
        return None


class ReadyCase(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(__import__("shutil").rmtree, self.folder, True)
        environ = mock.patch.dict(os.environ)
        environ.start()
        self.addCleanup(environ.stop)
        for name in NOTICE_VARIABLES:
            os.environ.pop(name, None)
        managed_policy.reset(Policy())
        self.addCleanup(managed_policy.reset)
        notices = Notices()
        self.n = notices.__enter__()
        self.addCleanup(notices.__exit__, None, None, None)
        self.n.update_ui.directory = lambda: str(self.folder)
        self.n.card_host._queue.clear()
        self.ready, self.restart = self.n.update_ready, self.n.update_restart
        self.ready.register()
        self.reasons = []
        guard = mock.patch.object(work_guard, "reasons", lambda bpy=None: list(self.reasons))
        guard.start()
        self.addCleanup(guard.stop)
        self.preparer = FakePreparer(self.folder / "updates")
        self.ready.preparer = lambda: self.preparer
        self.seed, self.keys = ufx.new_key()

    def offer(self, version=NEXT, url=None, **changes):
        from datetime import datetime, timezone
        document = ufx.payload(version=version, **changes)
        document["latest"]["downloads"]["macos-arm64"]["url"] = url or (
            "https://downloads.angelo.studio/%s/Angelo-%s-macos-arm64.dmg" % (version, version))
        feed = update_feed.open_feed(ufx.envelope(document, self.seed), self.keys,
                                     datetime(2026, 10, 25, tzinfo=timezone.utc))
        return update_feed.offer_for(feed, "1.0.0", "macos-arm64")

    def finish_worker(self):
        job = self.ready._job
        if job is not None:
            job["thread"].join(CAP_S)
        self.ready.tick()

    def queued(self, kind=None):
        return self.n.card_host.queued(kind)

    def shown(self, kind):
        """The waiting card of ``kind``, taken off the queue as card_host does when it shows it."""
        card = self.queued(kind)[0]
        self.n.card_host._queue[:] = [item for item in self.n.card_host._queue if item[2] is not card]
        return card


class PreparationTests(ReadyCase):
    def test_an_automatic_check_prepares_quietly_then_offers_the_restart(self):
        offer = self.offer()
        self.n.update_ui.apply(update_check.Result(update_check.UPDATE, offer), manual=False)
        self.assertEqual(self.queued(), [], "nothing is shown while it downloads")
        self.finish_worker()
        self.assertEqual(self.preparer.prepared, [NEXT])
        self.assertEqual(self.ready.phase(offer), "ready")
        card = self.queued("update")[0]
        self.assertIs(card.live, self.ready)
        self.assertTrue(self.ready.ready_for(offer))
        self.assertEqual(self.n.update_ui._status_text(), "Restart to Update")

    def test_a_manual_check_shows_the_card_at_once(self):
        offer = self.offer()
        self.n.update_ui.apply(update_check.Result(update_check.UPDATE, offer), manual=True)
        self.assertEqual([c.kind for c in self.queued()], ["update"])
        self.finish_worker()

    def test_later_and_skip_hold_the_ready_card_back(self):
        offer = self.offer()
        self.n.update_ui.checker().snooze(offer)
        self.n.update_ui.apply(update_check.Result(update_check.UPDATE, offer, snoozed=True), manual=False)
        self.finish_worker()
        self.assertEqual(self.ready.phase(offer), "ready")
        self.assertEqual(self.queued(), [], "Later: ready, but no card yet")
        self.assertEqual(self.n.update_ui._status_text(), "Restart to Update", "the status bar still offers it")

    def test_an_install_that_cannot_update_itself_keeps_the_notice(self):
        self.preparer.reason = "permission"
        offer = self.offer()
        self.n.update_ui.apply(update_check.Result(update_check.UPDATE, offer), manual=False)
        self.assertEqual(self.preparer.prepared, [])
        self.assertEqual([c.kind for c in self.queued()], ["update"])
        self.assertEqual(self.ready.unsupported_reason(offer), "permission")

    def test_a_release_the_feed_says_to_install_by_hand(self):
        offer = self.offer()
        manual = type(offer)(type(offer.release)(**dict(offer.release.__dict__, automatic_install=False)),
                             offer.download, offer.critical, offer.unsupported)
        self.assertFalse(self.ready.consider(manual))
        self.assertEqual(self.ready.automatic(manual), "manual")

    def test_only_the_release_downloads_host_is_installed_from(self):
        for url in ("https://github.com/someone/angelo/releases/download/v1.1.0/Angelo-1.1.0-macos-arm64.dmg",
                    "https://angelo.studio/downloads/Angelo-1.1.0-macos-arm64.dmg"):
            with self.subTest(url=url):
                offer = self.offer(url=url)
                self.assertFalse(self.ready.consider(offer))
                self.assertEqual(self.ready.automatic(offer), "manual")
        self.assertEqual(self.preparer.prepared, [])

    def test_a_failed_preparation_falls_back_to_the_download_notice(self):
        self.preparer.outcome = update_flow.PrepareError("verify:signature")
        offer = self.offer()
        self.n.update_ui.apply(update_check.Result(update_check.UPDATE, offer), manual=False)
        self.finish_worker()
        self.assertEqual(self.ready.phase(offer), "notify")
        self.assertEqual(self.ready.unsupported_reason(offer), "failed")
        self.assertEqual([c.kind for c in self.queued()], ["update"])

    def test_a_passing_failure_is_tried_again_later_and_told_after_three(self):
        self.preparer.outcome = update_flow.PrepareError("download:offline", transient=True)
        offer = self.offer()
        self.n.update_ui.apply(update_check.Result(update_check.UPDATE, offer), manual=False)
        self.finish_worker()
        self.assertEqual(self.queued(), [])
        self.assertEqual(self.ready.automatic(offer), "", "still to be installed automatically")
        for attempt in range(2):
            code, transient, when, attempts = self.ready._failed[NEXT]
            self.ready._failed[NEXT] = (code, transient, when - 10 ** 6, attempts)   # The backoff has passed.
            self.ready.tick()
            self.finish_worker()
        self.assertEqual(self.preparer.prepared, [NEXT] * 3)
        self.assertEqual([c.kind for c in self.queued()], ["update"], "told after the third passing failure")

    def test_a_download_is_throttled_while_an_agent_turn_runs(self):
        offer = self.offer()
        self.ready.consider(offer)
        self.finish_worker()
        self.reasons = ["agent"]
        self.ready.tick()
        self.assertEqual(self.preparer.limit(), self.ready.AGENT_RATE)
        self.assertEqual(self.ready.wait_reason(), "agent")
        self.reasons = []
        self.ready.tick()
        self.assertIsNone(self.preparer.limit())
        self.assertEqual(self.ready.wait_reason(), "")

    def test_nothing_downloads_on_its_own_when_automatic_checks_are_off(self):
        self.n.update_ui.checker().set_automatic(False)
        offer = self.offer()
        self.assertFalse(self.ready.consider(offer))
        self.assertIsNone(self.ready._job)
        self.assertTrue(self.ready.consider(offer, manual=True), "Check for Updates… still gets it")
        self.finish_worker()
        self.assertEqual(self.preparer.prepared, [NEXT])

    def test_a_newer_release_supersedes_an_older_ones_retries(self):
        self.preparer.outcome = update_flow.PrepareError("download:offline", transient=True)
        self.ready.consider(self.offer(NEXT))
        self.finish_worker()
        self.assertIn(NEXT, self.ready._failed)
        self.preparer.outcome = None
        self.ready.consider(self.offer(LATER))
        self.finish_worker()
        self.assertEqual((list(self.ready._failed), list(self.ready._offers)), ([], [LATER]))
        self.assertEqual(self.preparer.cleaned[-1], ("older than", LATER), "never a newer version's folder")

    def test_a_newer_release_stops_an_older_ones_download_even_when_it_cannot_install_itself(self):
        import threading
        release_old = threading.Event()

        def slow(release, download, cancel=None, **kwargs):
            release_old.wait(CAP_S)
            raise update_flow.PrepareError("download:cancelled", transient=True)
        self.preparer.prepare = slow
        self.ready.consider(self.offer(NEXT))
        job = self.ready._job
        github = "https://github.com/someone/angelo/releases/download/v1.2.0/Angelo-1.2.0-macos-arm64.dmg"
        self.assertFalse(self.ready.consider(self.offer(LATER, url=github)))
        self.assertTrue(job["cancel"].is_set())
        self.assertIsNone(self.ready._job)
        release_old.set()
        job["thread"].join(CAP_S)
        self.ready.tick()
        self.assertEqual(list(self.ready._ready), [])

    def test_an_unexpected_error_is_tried_again_later(self):
        self.preparer.outcome = RuntimeError("a mount left behind")

        def prepare(*args, **kwargs):
            raise RuntimeError("boom")
        self.preparer.prepare = prepare
        self.ready.consider(self.offer())
        self.finish_worker()
        self.assertTrue(self.ready._failed[NEXT][1], "transient: retried, not a permanent download")

    def test_two_failed_installations_turn_the_version_into_a_download(self):
        state = update_state.load(self.folder)
        state.install_failed_version, state.install_failures = NEXT, 2
        update_state.save(self.folder, state)
        self.assertFalse(self.ready.consider(self.offer()))
        self.assertEqual(self.ready.automatic(self.offer()), "failed")


class RestartCase(ReadyCase):
    """A prepared update and stood-in hand-over; the tests are in RestartTests (and test_native_update_restart_saves)."""

    def setUp(self):
        super().setUp()
        self.offer_ = self.offer()
        self.ready.consider(self.offer_)
        self.finish_worker()
        self.prepared = self.ready._ready[NEXT]
        self.host = SimpleNamespace(closed=[], close=lambda how="done": self.host.closed.append(how), redraw=lambda: None)
        self.started, self.killed = [], []
        process = SimpleNamespace(stdin=io.BytesIO(), returncode=None)
        process.stdin.fileno = lambda: 123  # Fixture only: os.set_blocking is intercepted below.
        process.poll = lambda: process.returncode
        def kill():
            self.killed.append(True)
            process.returncode = 0
        process.kill = kill
        self.native_requests, self.native_states = [], {}
        def request(fd, invocation, catalog_generation):
            self.assertEqual(catalog_generation, 17)
            owner = object()
            self.native_requests.append((fd, invocation, owner))
            self.native_states[owner] = "PENDING"
            return owner
        def revoke(owner):
            self.native_states[owner] = "REVOKED"
            return True
        native = SimpleNamespace(_update_quit_protocol=lambda: 2,
            _update_quit_catalog_generation=lambda: 17, _update_quit_request=request,
            _update_quit_revoke=revoke, _update_quit_status=lambda owner: dict(schema=1,
            phase=self.native_states[owner], channel_closed=self.native_states[owner] == "REVOKED"))
        facade = mock.patch.object(self.restart, "_quit_native", return_value=native)
        facade.start()
        self.addCleanup(facade.stop)
        blocking = mock.patch.object(self.restart.os, "set_blocking")
        blocking.start()
        self.addCleanup(blocking.stop)
        start = mock.patch.object(self.restart.update_install, "start",
                                  lambda request: self.started.append(request) or process)
        requirement = mock.patch.object(self.restart, "_requirement", lambda ready: 'identifier "test"')
        requirement.start()
        self.addCleanup(requirement.stop)
        start.start()
        self.addCleanup(start.stop)
        others = mock.patch.object(self.restart, "_other_instances", lambda ready: [])
        others.start()
        self.addCleanup(others.stop)
        self.bpy = self.n.bpy
        self.n.card_host._queue.clear()
        if hasattr(self.restart, "phases"):   # The restart module is fresh per test; its phase owner is shared.
            self.addCleanup(self.restart.phases.end_live)
        save_watch = getattr(self.restart, "save_watch", None)
        if hasattr(save_watch, "same_file"):   # Stand-in paths are not on disk: compared by spelling here (the
            same = mock.patch.object(save_watch, "same_file",   # real check: test_native_update_restart_phases).
                                     lambda a, b: bool(a) and os.path.normpath(a) == os.path.normpath(b))
            same.start()
            self.addCleanup(same.stop)

    def press(self):
        self.restart.begin(self.offer_, self.prepared, self.host)
        self.settle()

    def settle(self):
        """Blender's event-loop passes until the hand-over has its settled document (or gave up): each a notifier
        pass, then the settle timer, as Blender runs them."""
        notices_fakes.settle(self.bpy)

    def run_timers(self):
        # First tick may request a kill; only a subsequent checked poll proves
        # leader exit and restores Ready. No mocked kill return is exit evidence.
        for _ in range(2):
            self.bpy.data.notifier_pass()   # Blender handles notifiers before the next timers run.
            for function in list(self.bpy.app.timers.registered):
                if function.__module__ != "angelo_agent.update_ui":
                    self.bpy.app.timers.registered.pop(function)
                    again = function()
                    if again is not None:
                        self.bpy.app.timers.registered[function] = again

    def quit_requests(self):
        # Native request is NOT a committed exit or an authorization frame.
        self.assertEqual([op for op in self.n.record.operators if op[0] == "wm.quit_blender"], [])
        return list(self.native_requests)


class RestartTests(RestartCase):
    def test_a_linux_hand_over_passes_and_records_the_translated_recovery_names(self):
        import dataclasses
        root = self.folder / "Apps" / "Angelo-1.0.0-linux-x64"
        root.mkdir(parents=True)
        linux = dataclasses.replace(self.prepared, family="linux", install_root=str(root))
        Path(linux.work).mkdir(parents=True, exist_ok=True)   # The update's folder, which preparation made.
        expected = self.restart.update_card.linux_recovery(root, linux.version)
        with mock.patch.object(self.restart, "_launcher", lambda ready: "angelo"), \
                mock.patch.object(self.restart, "_program", lambda ready: "blender"):
            self.restart.begin(self.offer_, linux, self.host)
            self.settle()
        request = self.started[0]
        self.assertEqual((request.family, request.kept, request.note, request.note_text), ("linux",) + expected)
        record = json.loads((Path(linux.work) / self.restart.update_flow.RECOVERY_FILE).read_text())
        self.assertEqual((record["kept"], record["note"]), expected[:2])
        # What cleanup matches later: this install folder (a rename keeps its device and inode), the running
        # version, and the note's exact bytes.
        status = os.lstat(root)
        self.assertEqual((record["root"], record["device"], record["inode"], record["version"]),
                         (str(root), status.st_dev, status.st_ino, self.n.update_restart.app_version.current()))
        self.assertEqual(record["note_sha256"], hashlib.sha256(os.fsencode(expected[2])).hexdigest())

    def test_the_scripts_fallback_from_its_own_inputs_leaves_what_cleanup_removes(self):
        """Every OS: the two-rename fallback of install_update_linux.sh, done from the exact environment the real
        hand-over gives the script, then the next launch's cleanup. The script itself needs Linux (/proc, GNU mv -T,
        stat -c), so its Linux test alone once hid that this path never matched the record (VM CI on 369d14b9f47)."""
        import dataclasses
        from angelo_agent import release_manifest
        script = (Path(update_flow.__file__).parent / "update_helpers/install_update_linux.sh").read_text()
        for line in ('previous=${ANGELO_UPDATE_KEPT:-', 'note=${ANGELO_UPDATE_NOTE:-',
                     'printf \'%s\' "$ANGELO_UPDATE_NOTE_TEXT" | create_note "$note"',
                     'printf \'%s\\n\' "$previous" > "$dir/previous.txt"', 'mv -T "$root" "$previous"',
                     'mv -T "$new" "$root"'):
            self.assertIn(line, script, "the moves below are the script's")
        current = self.n.update_restart.app_version.current()
        apps = self.folder / "Apps"
        root = apps / "Angelo-1.0.0-linux-x64"
        root.mkdir(parents=True)
        (root / release_manifest.MANIFEST_NAME).write_text(json.dumps({"version": current}))
        linux = dataclasses.replace(self.prepared, family="linux", install_root=str(root))
        Path(linux.work).mkdir(parents=True, exist_ok=True)
        with mock.patch.object(self.restart, "_launcher", lambda ready: "angelo"), \
                mock.patch.object(self.restart, "_program", lambda ready: "blender"):
            self.restart.begin(self.offer_, linux, self.host)
            self.settle()
        env = self.restart.update_install.helper_environment(self.started[0], {"PATH": "/usr/bin"})
        parent, previous, note = (os.path.dirname(env["ANGELO_UPDATE_ROOT"]), env["ANGELO_UPDATE_KEPT"],
                                  env["ANGELO_UPDATE_NOTE"])
        self.assertEqual((os.path.dirname(previous), os.path.dirname(note)), (parent, parent))
        # A stop before anything moved: the note written, the app still runs, so the note is stale.
        Path(note).write_bytes(os.fsencode(env["ANGELO_UPDATE_NOTE_TEXT"]))
        self.assertTrue(update_flow.forget_note(linux.work, root))
        self.assertFalse(Path(note).exists())
        # The whole fallback: note, previous.txt, old folder kept, new one in place, note removed.
        Path(note).write_bytes(os.fsencode(env["ANGELO_UPDATE_NOTE_TEXT"]))
        (Path(env["ANGELO_UPDATE_DIR"]) / "previous.txt").write_text(previous + "\n")
        os.rename(env["ANGELO_UPDATE_ROOT"], previous)
        new = apps / "new"
        new.mkdir()
        (new / release_manifest.MANIFEST_NAME).write_text(json.dumps({"version": linux.version}))
        os.rename(new, env["ANGELO_UPDATE_ROOT"])
        os.unlink(note)
        with mock.patch.object(update_flow.app_version, "current", lambda: "99.0.0"):   # The installed version.
            self.assertTrue(update_flow.remove_previous(linux.work, root))
        self.assertFalse(Path(previous).exists(), "the kept folder Angelo recorded is removed")
        self.assertTrue(root.is_dir())

    def test_nothing_happens_while_work_runs(self):
        self.reasons = ["agent"]
        self.press()
        self.assertEqual((self.started, self.queued()), ([], []))

    def test_a_saved_file_posts_one_owned_native_quit_after_exact_helper_readiness(self):
        self.bpy.data.filepath = "/work/castle.blend"
        self.press()
        request = self.started[0]
        self.assertEqual((request.family, request.version, request.open_file, request.pid),
                         ("macos", NEXT, "/work/castle.blend", os.getpid()))
        self.assertEqual(request.new, self.prepared.payload)
        self.assertEqual(self.ready.phase(self.offer_), "restarting")
        self.run_timers()
        self.assertEqual(self.quit_requests(), [], "never before the installer says it runs")
        Path(self.prepared.work).mkdir(parents=True, exist_ok=True)
        (Path(self.prepared.work) / "helper.ready").write_bytes((self.started[-1].invocation + "\n").encode("ascii"))
        self.run_timers()
        self.assertEqual(len(self.quit_requests()), 1)

    def test_work_that_began_while_the_installer_got_ready_stands_it_down(self):
        self.bpy.data.filepath = "/work/castle.blend"
        self.press()
        self.assertEqual(self.ready.phase(self.offer_), "restarting")
        self.reasons = ["activity"]   # e.g. a phone's capture started during the hand-over
        Path(self.prepared.work).mkdir(parents=True, exist_ok=True)
        (Path(self.prepared.work) / "helper.ready").write_bytes((self.started[-1].invocation + "\n").encode("ascii"))
        self.run_timers()
        self.assertEqual(self.quit_requests(), [], "never quits over work that began after the first check")
        self.assertEqual(self.killed, [True], "the installer stands down, as on a timeout")
        self.assertEqual(self.ready.phase(self.offer_), "ready")
        self.assertTrue(self.queued("update"), "the update card says why the restart waits")

    def test_an_installer_that_never_starts_leaves_angelo_running(self):
        self.press()
        self.assertEqual(self.started[0].requirement, 'identifier "test"', "re-checked at swap time")
        with mock.patch.object(self.restart.time, "monotonic", return_value=time.monotonic() + 60):
            self.run_timers()
        self.assertEqual(self.quit_requests(), [])
        self.assertEqual(self.killed, [True], "a late installer never acts behind Angelo's back")
        self.assertEqual(self.ready.phase(self.offer_), "ready")
        self.assertIn("The update could not start", [c.title for c in self.queued("notice")])

    def test_unsaved_changes_ask_first_and_dont_save_restarts(self):
        self.bpy.data.is_dirty, self.bpy.data.filepath = True, "/work/castle.blend"
        self.press()
        self.assertEqual(self.started, [])
        prompt = self.shown("update_save")
        self.assertEqual(prompt.name, "castle.blend")
        prompt.act("dont_save", None, self.host)
        self.settle()
        self.assertEqual(len(self.started), 1)

    def test_save_and_restart_saves_the_file_first(self):
        self.bpy.data.is_dirty, self.bpy.data.filepath = True, "/work/castle.blend"
        saves = []
        # As Blender does: the file reads as modified until the save's notifier is handled, after the call.
        self.bpy.ops.wm.save_mainfile = lambda *a, **k: saves.append(1) or {'FINISHED'}
        self.press()
        self.shown("update_save").act("save", None, self.host)
        self.assertEqual((len(saves), len(self.started)), (1, 0), "the stamp waits until Blender marks the save")
        self.settle()
        self.assertEqual(len(self.started), 1)

    def helper_ready(self):
        Path(self.prepared.work).mkdir(parents=True, exist_ok=True)
        (Path(self.prepared.work) / "helper.ready").write_bytes((self.started[-1].invocation + "\n").encode("ascii"))

    def test_save_and_restart_quits_once_blender_has_marked_the_save(self):
        # 2026-11-18, the Windows end-to-end update 1.0.11 -> 2.0.0: the hand-over took the document's stamp right after
        # the save call, while the file still read as modified; once Blender marked it saved the stamp no longer
        # matched, so every Save and Restart stood the installer down ("The update could not start").
        self.bpy.data.is_dirty, self.bpy.data.filepath = True, "/work/castle.blend"
        self.press()
        self.shown("update_save").act("save", None, self.host)
        self.settle()
        self.helper_ready()
        self.run_timers()
        self.assertEqual(len(self.quit_requests()), 1, "the saved file is the decision the hand-over keeps")
        self.assertEqual(self.killed, [])
        self.assertNotIn("The update could not start", [c.title for c in self.queued("notice")])
        self.assertEqual(self.ready.phase(self.offer_), "restarting")

    def keeps_its_stamp(self, dirty, choice):
        """The class: whatever path reaches the hand-over, the stamp it keeps is the document as Blender settles it, so
        the installer's readiness finds nothing changed and Angelo quits once."""
        self.bpy.data.is_dirty, self.bpy.data.filepath = dirty, "/work/castle.blend"
        self.press()
        if choice:
            self.shown("update_save").act(choice, None, self.host)
            self.settle()
        self.assertEqual(len(self.started), 1)
        self.helper_ready()
        self.run_timers()
        self.assertEqual((len(self.quit_requests()), self.killed), (1, []))

    def test_a_clean_file_keeps_its_stamp_to_the_helpers_readiness(self):
        self.keeps_its_stamp(False, None)

    def test_dont_save_keeps_its_stamp_to_the_helpers_readiness(self):
        self.keeps_its_stamp(True, "dont_save")

    def test_save_keeps_its_stamp_to_the_helpers_readiness(self):
        self.keeps_its_stamp(True, "save")

    def test_a_change_after_the_save_stops_the_restart_before_the_installer_starts(self):
        self.bpy.data.is_dirty, self.bpy.data.filepath = True, "/work/castle.blend"
        self.press()
        self.shown("update_save").act("save", None, self.host)
        self.bpy.data.notifier_pass()   # Saved; then an edit, before the hand-over: that work is not saved.
        self.bpy.data.is_dirty = True
        with mock.patch.object(self.restart.handoff.time, "monotonic", return_value=time.monotonic() + 60):
            self.settle()
        self.assertEqual(self.started, [], "never restarted over unsaved work")
        self.assertIn("Angelo did not restart", [c.title for c in self.queued("notice")])

    def image(self, name, dirty=True):
        image = SimpleNamespace(name=name, is_dirty=dirty)
        image.as_pointer = lambda: id(image)
        image.session_uid = id(image) + 1   # A session number, never the address.
        return image

    def save_images_and_file(self, order):
        def save_images(*args, **kwargs):
            order.append("images")
            for image in self.bpy.data.images:
                image.is_dirty = False   # Saved, or packed into the file.
            return {'FINISHED'}
        self.bpy.ops.image.save_all_modified = save_images
        self.bpy.ops.image.save_all_modified.poll = lambda: True
        self.bpy.ops.wm.save_mainfile = lambda *a, **k: order.append("file") or {'FINISHED'}

    def test_images_are_saved_before_the_file_that_packs_them(self):
        self.bpy.data.is_dirty, self.bpy.data.filepath = True, "/work/castle.blend"
        self.bpy.data.images = [self.image("Painted")]
        order = []
        self.save_images_and_file(order)
        self.press()
        self.shown("update_save").act("save", None, self.host)
        self.assertEqual(order, ["images", "file"])
        self.settle()
        self.assertEqual(len(self.started), 1)

    def test_only_unsaved_images_still_save_the_file(self):
        self.bpy.data.filepath = "/work/castle.blend"   # The file itself reads as saved.
        self.bpy.data.images = [self.image("Generated")]
        order = []
        self.save_images_and_file(order)
        self.press()
        self.assertEqual(self.shown("update_save").image_count, 1)
        self.n.card_host._queue.clear()
        self.restart._after_prompt("save", self.offer_, self.prepared)
        self.assertEqual(order, ["images", "file"], "a packed image is in the file only once the file is saved")

    def test_an_image_that_cannot_be_saved_stops_before_the_file(self):
        self.bpy.data.is_dirty, self.bpy.data.filepath = True, "/work/castle.blend"
        self.bpy.data.images = [self.image("Read-only")]
        order = []
        self.save_images_and_file(order)
        self.bpy.ops.image.save_all_modified = lambda *a, **k: order.append("images") or {'CANCELLED'}
        self.bpy.ops.image.save_all_modified.poll = lambda: True
        self.press()
        self.shown("update_save").act("save", None, self.host)
        self.assertEqual((order, self.started), (["images"], []))

    def test_a_release_withdrawn_from_automatic_install_is_never_installed(self):
        withdrawn = type(self.offer_)(type(self.offer_.release)(**dict(self.offer_.release.__dict__,
                                                                         automatic_install=False)),
                                      self.offer_.download, False, False)
        self.restart.begin(withdrawn, self.prepared, self.host)
        self.assertEqual(self.started, [])
        self.assertFalse(self.ready.ready_for(withdrawn))

    def test_a_file_that_could_not_be_saved_stops_the_restart(self):
        self.bpy.data.is_dirty, self.bpy.data.filepath = True, "/work/castle.blend"
        for answer in ({'CANCELLED'}, RuntimeError("Cannot write to a read-only folder")):
            with self.subTest(answer=answer):
                self.n.card_host._queue.clear()

                def save(*args, **kwargs):
                    if isinstance(answer, Exception):
                        raise answer
                    return answer
                self.bpy.ops.wm.save_mainfile = save
                self.press()
                self.shown("update_save").act("save", None, self.host)
                self.assertEqual(self.started, [])
                self.assertIn("Angelo did not restart", [c.title for c in self.queued("notice")])

    def test_an_untitled_file_is_saved_through_its_own_file_browser_or_not_at_all(self):
        self.bpy.data.is_dirty = True
        self.press()
        self.shown("update_save").act("save", None, self.host)
        name, _args, kwargs = self.n.record.operators[-1]
        self.assertEqual(name, "angelo.restart_save_as")   # The restart's own Save As (its token), never Blender's.
        self.assertEqual(self.started, [])
        browser = self.n.bpy.context.window_manager.windows[0].screen.areas
        operator = SimpleNamespace(bl_idname="ANGELO_OT_restart_save_as",
                                   properties=SimpleNamespace(token=kwargs["token"]))
        browser.append(SimpleNamespace(type='FILE_BROWSER', ui_type='FILES', as_pointer=lambda: 904, session_uid=904,
                                       spaces=SimpleNamespace(active=SimpleNamespace(active_operator=operator))))
        with mock.patch.object(self.restart.time, "monotonic", return_value=time.monotonic() + 5):
            self.run_timers()
        self.assertEqual(self.started, [], "waits while its File Browser is open")
        saves = []
        self.bpy.ops.wm.save_mainfile = lambda *a, **k: saves.append(1) or {'FINISHED'}
        self.assertEqual(self.restart._saved_as(kwargs["token"], "/work/new.blend"), {'FINISHED'})   # Its Save.
        self.run_timers()
        self.settle()   # The saved document read the same across passes: the hand-over starts.
        self.assertEqual(self.started[0].open_file, "/work/new.blend")
        self.assertEqual(saves, [], "saved once, by its own File Browser")

    def test_closing_the_file_browser_without_saving_keeps_angelo_open(self):
        self.bpy.data.is_dirty = True
        self.press()
        self.shown("update_save").act("save", None, self.host)
        with mock.patch.object(self.restart.time, "monotonic", return_value=time.monotonic() + 5):
            self.run_timers()
        self.assertEqual((self.started, self.quit_requests()), ([], []))

    def test_cancel_brings_the_update_card_back(self):
        self.bpy.data.is_dirty = True
        self.press()
        self.shown("update_save").act("cancel", None, self.host)
        self.assertEqual(self.started, [])
        self.assertEqual([c.kind for c in self.queued()], ["update"])

    def test_a_changed_stage_is_prepared_again_instead_of_installed(self):
        self.preparer.valid = False
        self.press()
        self.assertEqual(self.started, [])
        self.assertEqual(self.preparer.prepared, [NEXT, NEXT])

    def test_another_running_copy_stops_the_restart(self):
        with mock.patch.object(self.restart, "_other_instances", lambda ready: [4242]):
            self.press()
        self.assertEqual(self.started, [])
        self.assertIn("Close the other Angelo windows first", [c.title for c in self.queued("notice")])

    def test_idle_warm_daemon_is_stopped_async_before_other_instance_check(self):
        from angelo_agent import external_background_daemon as bg_daemon
        ep = bg_daemon.endpoint_path_for(self.folder)
        ep.parent.mkdir(parents=True, exist_ok=True)
        ep.write_text("{}")
        order = []
        with mock.patch.object(self.n.update_ui, "directory", return_value=str(self.folder)), \
                mock.patch.object(bg_daemon, "daemon_stop_if_idle_status",
                                  side_effect=lambda *_a, **_kw: (order.append("stop_daemon"), "stopped")[1]), \
                mock.patch.object(self.restart, "_other_instances",
                                  lambda ready: (order.append("other"), [4242])[1]):
            self.press()
            self.assertEqual(self.restart.phases.live().kind, "stop_daemon")
            deadline = time.monotonic() + 2.0
            while self.restart.phases.live() is not None and time.monotonic() < deadline:
                self.run_timers()
                time.sleep(0.01)
        self.assertEqual(order, ["stop_daemon", "other"])

    def test_later_and_skip_cancel_in_flight_stop_daemon_phase(self):
        import threading
        from angelo_agent import external_background_daemon as bg_daemon
        ep = bg_daemon.endpoint_path_for(self.folder)
        ep.parent.mkdir(parents=True, exist_ok=True)
        ep.write_text("{}")
        for choice in ("later", "skip"):
            with self.subTest(choice=choice):
                gate = threading.Event()
                self.addCleanup(gate.set)
                with mock.patch.object(self.n.update_ui, "directory", return_value=str(self.folder)), \
                        mock.patch.object(bg_daemon, "daemon_stop_if_idle_status",
                                          side_effect=lambda *_a, **_kw: (gate.wait(2.0), "stopped")[1]):
                    self.press()
                    self.assertEqual(self.restart.phases.live().kind, "stop_daemon")
                    self.n.update_ui.decide(choice, self.offer())
                    self.assertIsNone(self.restart.phases.live())
                    gate.set()
                    self.run_timers()
                self.assertEqual(self.started, [], f"{choice} must cancel pending stop_daemon restart")

    def test_busy_or_alive_daemon_refuses_restart_with_notice(self):
        from angelo_agent import external_background_daemon as bg_daemon
        ep = bg_daemon.endpoint_path_for(self.folder)
        ep.parent.mkdir(parents=True, exist_ok=True)
        ep.write_text("{}")
        for status, expected in (("busy", "background task finishes"), ("alive", "nothing was changed")):
            with self.subTest(status=status):
                self.n.card_host._queue.clear()
                with mock.patch.object(self.n.update_ui, "directory", return_value=str(self.folder)), \
                        mock.patch.object(bg_daemon, "daemon_stop_if_idle_status", return_value=status):
                    self.press()
                    deadline = time.monotonic() + 2.0
                    while self.restart.phases.live() is not None and time.monotonic() < deadline:
                        self.run_timers()
                        time.sleep(0.01)
                self.assertEqual(self.started, [])
                self.assertTrue(any(expected in c.body for c in self.queued("notice")))

    def test_inaccessible_daemon_endpoint_fails_closed(self):
        from angelo_agent import external_background_daemon as bg_daemon
        with mock.patch.object(self.n.update_ui, "directory", return_value=str(self.folder)), \
                mock.patch.object(bg_daemon, "daemon_endpoint_state", return_value="blocked"):
            self.press()
        self.assertEqual(self.started, [])
        self.assertIn("The update could not start", [c.title for c in self.queued("notice")])

    def test_withdrawn_or_superseded_update_is_blocked_through_quit_confirmation(self):
        import dataclasses
        import threading
        from angelo_agent import external_background_daemon as bg_daemon

        # 1. Feed returns CURRENT during stop_daemon wait: must never launch.
        ep = bg_daemon.endpoint_path_for(self.folder)
        ep.parent.mkdir(parents=True, exist_ok=True)
        ep.write_text("{}")
        self.n.update_ui.offer = self.offer_
        gate = threading.Event()
        self.addCleanup(gate.set)
        with mock.patch.object(self.n.update_ui, "directory", return_value=str(self.folder)), \
                mock.patch.object(bg_daemon, "daemon_stop_if_idle_status",
                                  side_effect=lambda *_a, **_kw: (gate.wait(2.0), "stopped")[1]):
            self.press()
            self.assertEqual(self.restart.phases.live().kind, "stop_daemon")
            self.n.update_ui.apply(update_check.Result(update_check.CURRENT), manual=False)
            gate.set()
            self.run_timers()
        self.assertEqual(self.started, [])
        ep.unlink(missing_ok=True)

        # 2. Feed disables automatic_install during settling: must never launch.
        self.ready.register()
        self.n.update_ui.last = None
        self.n.update_ui.apply(update_check.Result(update_check.UPDATE, self.offer_), manual=False)
        self.finish_worker()
        self.prepared = self.ready._ready[NEXT]
        self.restart.begin(self.offer_, self.prepared, self.host)
        self.assertEqual(self.restart.phases.live().kind, "settle")
        non_auto = dataclasses.replace(
            self.offer_, release=dataclasses.replace(self.offer_.release, automatic_install=False))
        self.n.update_ui.apply(update_check.Result(update_check.UPDATE, non_auto), manual=False)
        self.settle()
        self.assertEqual(self.started, [])

        # 3. Same-version Windows MSI digest changes before restart, during settling, and before quit confirmation.
        old_sha, new_sha = "1" * 64, "2" * 64
        win_old = dataclasses.replace(
            self.offer_, download=dataclasses.replace(self.offer_.download, sha256=old_sha))
        win_new = dataclasses.replace(
            self.offer_, download=dataclasses.replace(self.offer_.download, sha256=new_sha))
        win_ready_old = dataclasses.replace(self.prepared, family="windows", fingerprint=old_sha)
        self.ready.register()
        self.ready._ready[NEXT] = win_ready_old
        self.ready._offers[NEXT] = win_old
        self.n.update_ui.last = None
        self.n.update_ui.offer = win_old
        # Respin before restart invalidates old staged MSI instead of reusing it.
        self.preparer.prepared.clear()
        self.preparer.outcome = dataclasses.replace(win_ready_old, fingerprint=new_sha)
        self.n.update_ui.apply(update_check.Result(update_check.UPDATE, win_new), manual=False)
        self.assertNotIn(NEXT, self.ready._ready, "stale MSI must be dropped on digest change")
        self.finish_worker()
        self.assertEqual(self.ready._ready[NEXT].fingerprint, new_sha)
        # Pressing with stale ready object never launches old MSI.
        self.restart.begin(win_new, win_ready_old, self.host)
        self.settle()
        self.assertEqual(self.started, [])

        # Respin during settling blocks launch; respin after launch blocks quit confirmation.
        self.ready.register()
        self.ready._ready[NEXT] = win_ready_old
        self.ready._offers[NEXT] = win_old
        self.n.update_ui.last = None
        self.n.update_ui.offer = win_old
        self.restart.begin(win_old, win_ready_old, self.host)
        self.assertEqual(self.restart.phases.live().kind, "settle")
        self.n.update_ui.apply(update_check.Result(update_check.UPDATE, win_new), manual=False)
        self.settle()
        self.assertEqual(self.started, [])

        # Launch with valid win_old, then mutate offer to win_new before native quit confirmation -> False.
        self.ready.register()
        self.ready._ready[NEXT] = win_ready_old
        self.ready._offers[NEXT] = win_old
        self.n.update_ui.last = None
        self.n.update_ui.offer = win_old
        self.restart.begin(win_old, win_ready_old, self.host)
        self.settle()
        self.assertEqual(len(self.started), 1)
        self.helper_ready()
        self.run_timers()
        self.assertEqual(len(self.quit_requests()), 1)
        inv = self.started[-1].invocation
        self.assertTrue(self.restart._confirm_installer_quit(inv))
        self.n.update_ui.offer = win_new
        self.assertFalse(self.restart._confirm_installer_quit(inv))
        self.n.update_ui.offer = win_old
        with mock.patch.object(bg_daemon, "daemon_blocking_update", return_value=True):
            self.assertFalse(self.restart._confirm_installer_quit(inv))

    def test_persisted_feed_withdrawal_and_pending_inbox_block_quit_before_ui_tick(self):
        import dataclasses
        from datetime import datetime, timezone
        old_sha, new_sha = "1" * 64, "2" * 64
        now_dt = datetime(2026, 10, 25, tzinfo=timezone.utc)
        now_ts = now_dt.timestamp()
        current_ver = app_version.current()

        def signed_env(version, seq, *, auto=True, sha=old_sha):
            doc = ufx.payload(version=version, sequence=seq)
            doc["latest"]["automatic_install"] = auto
            doc["latest"]["downloads"]["macos-arm64"]["url"] = (
                "https://downloads.angelo.studio/%s/Angelo-%s-macos-arm64.dmg" % (version, version))
            doc["latest"]["downloads"]["macos-arm64"]["sha256"] = sha
            return ufx.envelope(doc, self.seed)

        def make_checker():
            return update_check.Checker(self.folder, current=current_ver, platform="macos-arm64",
                                        keys=self.keys, clock=lambda: now_ts)

        def start_fresh(request):
            self.started.append(request)
            proc = SimpleNamespace(stdin=io.BytesIO(), returncode=None)
            proc.stdin.fileno = lambda: 123
            proc.poll = lambda: proc.returncode
            def _kill():
                self.killed.append(True)
                proc.returncode = 0
            proc.kill = _kill
            return proc

        with mock.patch.object(self.n.update_ui, "checker", make_checker), \
                mock.patch.object(self.restart.update_install, "start", start_fresh):
            env8 = signed_env(NEXT, 8)
            feed8 = update_feed.open_feed(env8, self.keys, now_dt)
            offer8 = update_feed.offer_for(feed8, current_ver, "macos-arm64")
            update_state.save(self.folder, update_state.UpdateState(last_sequence=8, envelope=env8.decode("utf-8")))
            self.ready.register()
            self.n.update_ui.apply(update_check.Result(update_check.UPDATE, offer8), manual=False)
            self.finish_worker()
            self.prepared = self.ready._ready[NEXT]
            self.restart.begin(offer8, self.prepared, self.host)
            self.settle()
            self.helper_ready()
            self.run_timers()
            inv = self.started[-1].invocation
            self.assertTrue(self.restart._confirm_installer_quit(inv))

            # Completed check awaiting UI processing in _inbox blocks confirmation immediately.
            with self.n.update_ui._lock:
                self.n.update_ui._inbox.append((False, update_check.Result(update_check.CURRENT)))
            self.assertFalse(self.restart._confirm_installer_quit(inv))
            with self.n.update_ui._lock:
                self.n.update_ui._inbox.clear()

            # Persisted feed updates in updates.json (seq 9) block confirmation even with empty _inbox,
            # including download-host changes, unaccepted optional lines, and unverifiable envelopes.
            doc_gh = ufx.payload(version=NEXT, sequence=9)
            doc_gh["latest"]["downloads"]["macos-arm64"]["url"] = "https://github.com/org/angelo/releases/download/v%s/Angelo.dmg" % NEXT
            doc_gh["latest"]["downloads"]["macos-arm64"]["sha256"] = old_sha
            doc_opt = ufx.payload(version=current_ver, sequence=9)
            opt_rel = ufx.payload(version=NEXT)["latest"]
            opt_rel["downloads"]["macos-arm64"]["url"] = "https://downloads.angelo.studio/%s/Angelo-%s-macos-arm64.dmg" % (NEXT, NEXT)
            opt_rel["downloads"]["macos-arm64"]["sha256"] = old_sha
            doc_opt["lines"] = [opt_rel]
            for label, env9 in (
                ("CURRENT", signed_env(current_ver, 9)),
                ("automatic_install=False", signed_env(NEXT, 9, auto=False)),
                ("respin_sha", signed_env(NEXT, 9, sha=new_sha)),
                ("github_manual_host", ufx.envelope(doc_gh, self.seed)),
                ("moved_to_unaccepted_line", ufx.envelope(doc_opt, self.seed)),
            ):
                with self.subTest(label=label):
                    update_state.save(self.folder, update_state.UpdateState(last_sequence=9, envelope=env9.decode("utf-8")))
                    self.assertFalse(self.restart._confirm_installer_quit(inv))

            # Unverifiable persisted envelope (missing signing keys) must fail closed.
            update_state.save(self.folder, update_state.UpdateState(last_sequence=9, envelope=signed_env(current_ver, 9).decode("utf-8")))
            with mock.patch.object(self.n.update_ui, "checker", lambda: update_check.Checker(
                    self.folder, current=current_ver, platform="macos-arm64", keys={}, clock=lambda: now_ts)):
                self.assertFalse(self.restart._confirm_installer_quit(inv))

            # Feed changing in updates.json DURING cached_feed verification must fail final confirmation (TOCTOU).
            env9_same = signed_env(NEXT, 9, auto=True, sha=old_sha)
            env10_cur = signed_env(current_ver, 10)
            update_state.save(self.folder, update_state.UpdateState(last_sequence=9, envelope=env9_same.decode("utf-8")))
            real_cached = update_check.cached_feed
            def racing_cached(state, keys):
                feed = real_cached(state, keys)
                update_state.save(self.folder, update_state.UpdateState(last_sequence=10, envelope=env10_cur.decode("utf-8")))
                return feed
            with mock.patch.object(update_check, "cached_feed", side_effect=racing_cached):
                self.assertFalse(self.restart._confirm_installer_quit(inv))

            # Unchanged persisted release at matching sequence floor authorizes confirmation;
            # P1-3: envelope below floor or missing envelope with positive floor MUST fail closed.
            env10_same = signed_env(NEXT, 10, auto=True, sha=old_sha)
            update_state.save(self.folder, update_state.UpdateState(last_sequence=10, envelope=env9_same.decode("utf-8")))
            self.assertIsNone(update_check.cached_feed(update_state.load(self.folder), self.keys))
            self.assertFalse(self.restart._confirm_installer_quit(inv))
            update_state.save(self.folder, update_state.UpdateState(last_sequence=10, envelope=""))
            self.assertFalse(self.restart._confirm_installer_quit(inv))
            update_state.save(self.folder, update_state.UpdateState(last_sequence=10, envelope=env10_same.decode("utf-8")))
            self.assertTrue(self.restart._confirm_installer_quit(inv))

            # Stale Accept after automatic_install=False must not persist accepted_line or prepare.
            update_state.save(self.folder, update_state.UpdateState(last_sequence=11, envelope=signed_env(NEXT, 11, auto=False).decode("utf-8")))
            self.ready._accepted_line = ""
            self.preparer.prepared.clear()
            self.assertFalse(self.ready.accept(offer8))
            self.assertEqual(update_state.load(self.folder).accepted_line, "")
            self.assertEqual(self.preparer.prepared, [])

            # Persisted installation failures (even while session cache is stale) block Restart, Accept, and quit.
            env12_same = signed_env(NEXT, 12, auto=True, sha=old_sha)
            update_state.save(self.folder, update_state.UpdateState(
                last_sequence=12, envelope=env12_same.decode("utf-8"), install_failed_version=NEXT, install_failures=2))
            self.assertFalse(self.restart._confirm_installer_quit(inv))
            self.assertFalse(self.ready.accept(offer8))
            self.assertEqual(update_state.load(self.folder).accepted_line, "")

            # Second installation failure recorded DURING cached_feed() blocks quit confirmation.
            update_state.save(self.folder, update_state.UpdateState(
                last_sequence=12, envelope=env12_same.decode("utf-8"), install_failed_version=NEXT, install_failures=1))
            def racing_fail(state, keys):
                feed = real_cached(state, keys)
                update_state.save(self.folder, update_state.UpdateState(
                    last_sequence=12, envelope=env12_same.decode("utf-8"), install_failed_version=NEXT, install_failures=2))
                return feed
            with mock.patch.object(update_check, "cached_feed", side_effect=racing_fail):
                self.assertFalse(self.restart._confirm_installer_quit(inv))

            # Another checker recording Stay on an accepted optional line during verification blocks quit confirmation.
            major_next = "%d.0.0" % (_RUNNING[0] + 1)
            major_line = update_feed.line_of(major_next)
            doc_line = ufx.payload(version=current_ver, sequence=13)
            lrel = ufx.payload(version=major_next)["latest"]
            lrel["downloads"]["macos-arm64"]["url"] = "https://downloads.angelo.studio/%s/Angelo-%s-macos-arm64.dmg" % (major_next, major_next)
            lrel["downloads"]["macos-arm64"]["sha256"] = old_sha
            doc_line["lines"] = [lrel]
            env_line = ufx.envelope(doc_line, self.seed)
            update_state.save(self.folder, update_state.UpdateState(
                last_sequence=13, envelope=env_line.decode("utf-8"), accepted_line=major_line))
            feed_line = update_feed.open_feed(env_line, self.keys, now_dt)
            opt_offer = update_feed.offer_for(feed_line, current_ver, "macos-arm64", major_line)
            self.restart._installer = None
            self.started.clear()
            self.ready.register()
            self.ready._accepted_line = major_line
            self.n.update_ui.apply(update_check.Result(update_check.UPDATE, opt_offer), manual=False)
            self.finish_worker()
            self.prepared = self.ready._ready[major_next]
            self.restart.begin(opt_offer, self.prepared, self.host)
            self.settle()
            self.helper_ready()
            self.run_timers()
            inv_opt = self.started[-1].invocation
            self.assertTrue(self.restart._confirm_installer_quit(inv_opt))
            def racing_stay(state, keys):
                feed = real_cached(state, keys)
                update_state.save(self.folder, update_state.UpdateState(
                    last_sequence=13, envelope=env_line.decode("utf-8"), accepted_line="", skipped_line=major_line))
                return feed
            with mock.patch.object(update_check, "cached_feed", side_effect=racing_stay):
                self.assertFalse(self.restart._confirm_installer_quit(inv_opt))
            # Already-persisted Stay on disk also blocks even while in-memory _accepted_line is stale.
            self.assertFalse(self.restart._confirm_installer_quit(inv_opt))

            # Persisted Skip revokes non-critical ordinary release across all 4 timings, while keeping
            # unrelated skipped versions, critical releases, and manual reauthorization working.
            def setup_ordinary(version=NEXT, critical=False, seq=14):
                doc_s = ufx.payload(version=version, sequence=seq)
                doc_s["latest"]["critical"] = critical
                doc_s["latest"]["downloads"]["macos-arm64"]["url"] = (
                    "https://downloads.angelo.studio/%s/Angelo-%s-macos-arm64.dmg" % (version, version))
                doc_s["latest"]["downloads"]["macos-arm64"]["sha256"] = old_sha
                env_s = ufx.envelope(doc_s, self.seed)
                update_state.save(self.folder, update_state.UpdateState(last_sequence=seq, envelope=env_s.decode("utf-8")))
                feed_s = update_feed.open_feed(env_s, self.keys, now_dt)
                off_s = update_feed.offer_for(feed_s, current_ver, "macos-arm64")
                self.restart._installer = None
                self.started.clear()
                self.ready.register()
                self.n.update_ui.apply(update_check.Result(update_check.UPDATE, off_s), manual=False)
                self.finish_worker()
                self.prepared = self.ready._ready[version]
                return off_s, env_s.decode("utf-8")

            # (a) Skip recorded before Restart.
            off_s, env_txt = setup_ordinary()
            update_state.save(self.folder, update_state.UpdateState(last_sequence=14, envelope=env_txt, skipped_version=NEXT))
            self.restart.begin(off_s, self.prepared, self.host)
            self.settle()
            self.assertEqual(self.started, [])

            # (b) Skip recorded during settling.
            off_s, env_txt = setup_ordinary()
            self.restart.begin(off_s, self.prepared, self.host)
            self.assertEqual(self.restart.phases.live().kind, "settle")
            update_state.save(self.folder, update_state.UpdateState(last_sequence=14, envelope=env_txt, skipped_version=NEXT))
            self.settle()
            self.assertEqual(self.started, [])

            # (c) Skip recorded awaiting helper readiness & (d) immediately before quit confirmation.
            off_s, env_txt = setup_ordinary()
            self.restart.begin(off_s, self.prepared, self.host)
            self.settle()
            self.assertEqual(len(self.started), 1)
            update_state.save(self.folder, update_state.UpdateState(last_sequence=14, envelope=env_txt, skipped_version=NEXT))
            self.helper_ready()
            self.run_timers()
            self.assertTrue(self.restart._installer is None or self.restart._installer["stopping"])

            off_s, env_txt = setup_ordinary()
            self.restart.begin(off_s, self.prepared, self.host)
            self.settle()
            self.helper_ready()
            self.run_timers()
            inv_s = self.started[-1].invocation
            self.assertTrue(self.restart._confirm_installer_quit(inv_s))
            update_state.save(self.folder, update_state.UpdateState(last_sequence=14, envelope=env_txt, skipped_version=NEXT))
            self.assertFalse(self.restart._confirm_installer_quit(inv_s))
            # Unrelated skipped version is allowed; clearing skipped_version (manual check) reauthorizes.
            update_state.save(self.folder, update_state.UpdateState(last_sequence=14, envelope=env_txt, skipped_version="0.0.1"))
            self.assertTrue(self.restart._confirm_installer_quit(inv_s))
            update_state.save(self.folder, update_state.UpdateState(last_sequence=14, envelope=env_txt, skipped_version=""))
            self.assertTrue(self.restart._confirm_installer_quit(inv_s))

            # Critical release ignores skipped_version.
            off_c, env_c = setup_ordinary(critical=True, seq=15)
            self.restart.begin(off_c, self.prepared, self.host)
            self.settle()
            self.helper_ready()
            self.run_timers()
            inv_c = self.started[-1].invocation
            update_state.save(self.folder, update_state.UpdateState(last_sequence=15, envelope=env_c, skipped_version=NEXT))
            self.assertTrue(self.restart._confirm_installer_quit(inv_c))

            # Background retry in update_ready.tick() stops after persisted Stay instead of retrying.
            self.restart._installer = None
            self.ready.register()
            self.preparer.prepared.clear()
            self.preparer.outcome = update_flow.PrepareError("download:offline", transient=True)
            update_state.save(self.folder, update_state.UpdateState(
                last_sequence=13, envelope=env_line.decode("utf-8"), accepted_line=major_line))
            self.ready._accepted_line = major_line
            self.ready.consider(opt_offer, manual=True)
            self.finish_worker()
            self.assertIn(major_next, self.ready._failed)
            self.preparer.outcome = None
            code_f, tr_f, when_f, att_f = self.ready._failed[major_next]
            self.ready._failed[major_next] = (code_f, tr_f, when_f - 10 ** 6, att_f)
            update_state.save(self.folder, update_state.UpdateState(
                last_sequence=13, envelope=env_line.decode("utf-8"), accepted_line="", skipped_line=major_line))
            self.ready.tick()
            self.finish_worker()
            self.assertNotIn(major_next, self.ready._failed)
            self.assertNotIn(major_next, self.ready._ready)

            # Valid newer-line Accept after declining recommended intermediate line succeeds.
            line1 = "%d.%d.7" % (_RUNNING[0], _RUNNING[1] + 1)
            line2 = "%d.%d.2" % (_RUNNING[0], _RUNNING[1] + 2)
            doc_two = ufx.payload(version=current_ver, sequence=17)
            r1 = ufx.payload(version=line1)["latest"]
            r1["recommended"] = True
            r1["downloads"]["macos-arm64"]["url"] = "https://downloads.angelo.studio/%s/Angelo-%s-macos-arm64.dmg" % (line1, line1)
            r2 = ufx.payload(version=line2)["latest"]
            r2["downloads"]["macos-arm64"]["url"] = "https://downloads.angelo.studio/%s/Angelo-%s-macos-arm64.dmg" % (line2, line2)
            doc_two["lines"] = [r1, r2]
            env_two = ufx.envelope(doc_two, self.seed)
            update_state.save(self.folder, update_state.UpdateState(
                last_sequence=17, envelope=env_two.decode("utf-8"),
                skipped_line=update_feed.line_of(line1), skipped_recommended=True))
            feed_two = update_feed.open_feed(env_two, self.keys, now_dt)
            off_two = update_feed.offer_for(feed_two, current_ver, "macos-arm64", "", update_feed.line_of(line1))
            self.assertEqual(off_two.release.version, line2)
            self.ready.register()
            self.preparer.prepared.clear()
            self.n.update_ui.apply(update_check.Result(update_check.UPDATE, off_two), manual=False)
            self.assertTrue(self.ready.accept(off_two))
            self.finish_worker()
            self.assertIn(line2, self.preparer.prepared)
            self.prepared = self.ready._ready[line2]
            self.restart._installer = None
            self.restart.begin(off_two, self.prepared, self.host)
            self.settle()
            self.helper_ready()
            self.run_timers()
            self.assertTrue(self.restart._confirm_installer_quit(self.started[-1].invocation))

            # Round 8 P1-1a: Persisting Skip DURING the final daemon probe must fail confirm_installer_quit().
            from angelo_agent import external_background_daemon as bg_daemon
            off_d, env_d = setup_ordinary(seq=18)
            self.restart.begin(off_d, self.prepared, self.host)
            self.settle()
            self.helper_ready()
            self.run_timers()
            inv_d = self.started[-1].invocation
            def _skip_during_daemon(*_a, **_kw):
                update_state.save(self.folder, update_state.UpdateState(last_sequence=18, envelope=env_d, skipped_version=NEXT))
                return False
            with mock.patch.object(bg_daemon, "daemon_blocking_update", side_effect=_skip_during_daemon):
                self.assertFalse(self.restart._confirm_installer_quit(inv_d))

            # Round 8 P1-1b: Persisting Skip while an earlier manual check is fetching preserves Skip and never prepares.
            update_state.save(self.folder, update_state.UpdateState(last_sequence=18, envelope=env_d))
            def _fetch_raced_skip(_method, _url, headers=None):
                update_state.save(self.folder, update_state.UpdateState(last_sequence=18, envelope=env_d, skipped_version=NEXT))
                return SimpleNamespace(status=200, body=env_d.encode("utf-8"), headers={"etag": "e18"})
            raced_checker = update_check.Checker(
                self.folder, fetch=_fetch_raced_skip, current=current_ver, platform="macos-arm64",
                keys=self.keys, clock=lambda: now_ts)
            raced_res = raced_checker.check(manual=True)
            self.assertEqual(raced_res.kind, update_check.UPDATE)
            self.assertTrue(raced_res.skipped, "Skip persisted mid-fetch must not be cleared by manual check")
            self.assertEqual(update_state.load(self.folder).skipped_version, NEXT)
            self.ready.register()
            self.preparer.prepared.clear()
            self.n.update_ui.apply(raced_res, manual=True)
            self.finish_worker()
            self.assertEqual(self.preparer.prepared, [])
            self.assertIsNone(self.n.update_ui.offer)

            # Round 8 P1-2: Failed Accept persistence is permanently invalidated when a covering Stay is observed;
            # neither Check Now clearing Stay nor a later feed recommending the line can resurrect consent.
            l1 = "%d.%d.1" % (_RUNNING[0], _RUNNING[1] + 1)
            l1_line = update_feed.line_of(l1)
            doc_l1 = ufx.payload(version=current_ver, sequence=19)
            rel_l1 = ufx.payload(version=l1)["latest"]
            rel_l1["downloads"]["macos-arm64"]["url"] = "https://downloads.angelo.studio/%s/Angelo-%s-macos-arm64.dmg" % (l1, l1)
            rel_l1["downloads"]["macos-arm64"]["sha256"] = old_sha
            doc_l1["lines"] = [rel_l1]
            env_l1 = ufx.envelope(doc_l1, self.seed).decode("utf-8")
            feed_l1 = update_feed.open_feed(env_l1.encode("utf-8"), self.keys, now_dt)
            off_l1 = update_feed.offer_for(feed_l1, current_ver, "macos-arm64")
            update_state.save(self.folder, update_state.UpdateState(last_sequence=19, envelope=env_l1))
            self.ready.register()
            self.preparer.prepared.clear()
            self.n.update_ui.apply(update_check.Result(update_check.UPDATE, off_l1), manual=False)
            with mock.patch.object(update_state, "save", return_value=False):
                self.assertTrue(self.ready.accept(off_l1))
            self.finish_worker()
            self.assertEqual(self.ready._accepted_line_unsaved, l1_line)
            # Another instance persists Stay; original instance observes it and permanently clears unsaved acceptance.
            update_state.save(self.folder, update_state.UpdateState(last_sequence=19, envelope=env_l1, skipped_line=l1_line))
            self.assertFalse(self.n.update_ui.offer_authorizes(off_l1, ready=self.ready._ready[l1]))
            self.assertEqual(self.ready._accepted_line_unsaved, "")
            # Case A: Check Now clears Stay -> still requires fresh Accept.
            update_state.save(self.folder, update_state.UpdateState(last_sequence=19, envelope=env_l1))
            self.assertEqual(self.ready.automatic(off_l1, state=update_state.load(self.folder)), "choice")
            self.assertFalse(self.n.update_ui.offer_authorizes(off_l1, ready=self.ready._ready[l1]))
            # Case B: Re-accept with failed save, Stay persisted, then feed recommends l1 -> still asks again!
            self.ready.register()
            self.n.update_ui.apply(update_check.Result(update_check.UPDATE, off_l1), manual=False)
            with mock.patch.object(update_state, "save", return_value=False):
                self.assertTrue(self.ready.accept(off_l1))
            self.finish_worker()
            ready_l1 = self.ready._ready[l1]
            doc_l1_rec = ufx.payload(version=current_ver, sequence=20)
            rel_l1_rec = ufx.payload(version=l1)["latest"]
            rel_l1_rec["recommended"] = True
            rel_l1_rec["downloads"]["macos-arm64"]["url"] = "https://downloads.angelo.studio/%s/Angelo-%s-macos-arm64.dmg" % (l1, l1)
            rel_l1_rec["downloads"]["macos-arm64"]["sha256"] = old_sha
            doc_l1_rec["lines"] = [rel_l1_rec]
            env_l1_rec = ufx.envelope(doc_l1_rec, self.seed).decode("utf-8")
            update_state.save(self.folder, update_state.UpdateState(last_sequence=20, envelope=env_l1_rec, skipped_line=l1_line))
            feed_l1_rec = update_feed.open_feed(env_l1_rec.encode("utf-8"), self.keys, now_dt)
            off_l1_rec = update_feed.offer_for(feed_l1_rec, current_ver, "macos-arm64")
            self.preparer.prepared.clear()
            self.n.update_ui.apply(update_check.Result(update_check.UPDATE, off_l1_rec), manual=False)
            self.finish_worker()
            self.assertEqual(self.preparer.prepared, [], "renewed recommendation must not resume preparation after Stay")
            self.assertEqual(self.ready._accepted_line_unsaved, "")
            self.assertNotIn(l1, self.ready._ready)
            self.assertFalse(self.n.update_ui.offer_authorizes(off_l1_rec, ready=ready_l1))

            # Round 8 P2-1a: Formerly ordinary transient retry stops when persisted feed moves it to optional lines.
            self.ready.register()
            self.preparer.prepared.clear()
            self.preparer.outcome = update_flow.PrepareError("download:offline", transient=True)
            update_state.save(self.folder, update_state.UpdateState(last_sequence=18, envelope=env_d))
            self.ready.consider(off_d, manual=True)
            self.finish_worker()
            self.assertIn(NEXT, self.ready._failed)
            self.preparer.outcome = None
            c_f, t_f, w_f, a_f = self.ready._failed[NEXT]
            self.ready._failed[NEXT] = (c_f, t_f, w_f - 10 ** 6, a_f)
            doc_demote = ufx.payload(version=current_ver, sequence=22)
            dem_rel = ufx.payload(version=NEXT)["latest"]
            dem_rel["downloads"]["macos-arm64"]["url"] = "https://downloads.angelo.studio/%s/Angelo-%s-macos-arm64.dmg" % (NEXT, NEXT)
            dem_rel["downloads"]["macos-arm64"]["sha256"] = old_sha
            doc_demote["lines"] = [dem_rel]
            update_state.save(self.folder, update_state.UpdateState(
                last_sequence=22, envelope=ufx.envelope(doc_demote, self.seed).decode("utf-8")))
            self.ready.tick()
            self.finish_worker()
            self.assertNotIn(NEXT, self.ready._failed)
            self.assertNotIn(NEXT, self.ready._ready)

            # Round 8 P2-1b: Previously declined line promoted to ordinary latest still passes restart authorization.
            doc_prom = ufx.payload(version=l1, sequence=23)
            doc_prom["latest"]["downloads"]["macos-arm64"]["url"] = "https://downloads.angelo.studio/%s/Angelo-%s-macos-arm64.dmg" % (l1, l1)
            doc_prom["latest"]["downloads"]["macos-arm64"]["sha256"] = old_sha
            env_prom = ufx.envelope(doc_prom, self.seed).decode("utf-8")
            update_state.save(self.folder, update_state.UpdateState(last_sequence=23, envelope=env_prom, skipped_line=l1_line))
            feed_prom = update_feed.open_feed(env_prom.encode("utf-8"), self.keys, now_dt)
            off_prom = update_feed.offer_for(feed_prom, current_ver, "macos-arm64")
            self.assertFalse(off_prom.choice)
            self.ready.register()
            self.restart._installer = None
            self.n.update_ui.apply(update_check.Result(update_check.UPDATE, off_prom), manual=False)
            self.finish_worker()
            self.prepared = self.ready._ready[l1]
            self.restart.begin(off_prom, self.prepared, self.host)
            self.settle()
            self.helper_ready()
            self.run_timers()
            self.assertTrue(self.restart._confirm_installer_quit(self.started[-1].invocation))

            # Round 8 P0-1: Fresh support/still_valid failure after preparation blocks launch and quit confirmation.
            self.preparer.valid = False
            self.assertFalse(self.restart._confirm_installer_quit(self.started[-1].invocation))
            self.preparer.valid = True

            # Round 9 P1-1 & P1-2: Worker-start race (decision persisted AFTER start_check() BEFORE worker enters check()).
            import threading
            for mode in ("skip", "unsaved_stay"):
                with self.subTest(worker_start_race=mode):
                    gate = threading.Event()
                    self.addCleanup(gate.set)
                    env_use = env_d if mode == "skip" else env_l1
                    off_use = off_d if mode == "skip" else off_l1
                    ver_use = NEXT if mode == "skip" else l1
                    seq_use = 18 if mode == "skip" else 19
                    update_state.save(self.folder, update_state.UpdateState(last_sequence=seq_use, envelope=env_use))
                    self.ready.register()
                    self.preparer.prepared.clear()
                    self.n.update_ui.apply(update_check.Result(update_check.UPDATE, off_use), manual=False)
                    if mode == "unsaved_stay":
                        with mock.patch.object(update_state, "save", return_value=False):
                            self.assertTrue(self.ready.accept(off_l1))
                    self.finish_worker()
                    self.preparer.prepared.clear()
                    def _make_delayed_checker(env_body=env_use, ev=gate):
                        chk = update_check.Checker(
                            self.folder,
                            fetch=lambda *_a, **_kw: SimpleNamespace(status=200, body=env_body.encode("utf-8"), headers={"etag": "e24"}),
                            current=current_ver, platform="macos-arm64", keys=self.keys, clock=lambda: now_ts)
                        orig_check = chk.check
                        def _delayed_check(manual=False):
                            ev.wait(2.0)
                            return orig_check(manual=manual)
                        chk.check = _delayed_check
                        return chk
                    with mock.patch.object(self.n.update_ui, "checker", _make_delayed_checker):
                        self.assertTrue(self.n.update_ui.start_check(manual=True))
                        if mode == "skip":
                            update_state.save(self.folder, update_state.UpdateState(
                                last_sequence=seq_use, envelope=env_use, skipped_version=ver_use))
                        else:
                            update_state.save(self.folder, update_state.UpdateState(
                                last_sequence=seq_use, envelope=env_use, skipped_line=l1_line))
                        gate.set()
                        self.n.update_ui._busy.join(2.0)
                        with self.n.update_ui._lock:
                            finished, self.n.update_ui._inbox[:] = list(self.n.update_ui._inbox), []
                        self.assertEqual(len(finished), 1)
                        self.assertEqual(finished[0][1].kind, update_check.UPDATE)
                        self.assertTrue(finished[0][1].skipped)
                        for m_flag, res_item in finished:
                            self.n.update_ui.apply(res_item, m_flag)
                    self.finish_worker()
                    st_after = update_state.load(self.folder)
                    if mode == "skip":
                        self.assertEqual(st_after.skipped_version, ver_use)
                    else:
                        self.assertEqual(st_after.skipped_line, l1_line)
                        self.assertEqual(self.ready._accepted_line_unsaved, "")
                    self.assertEqual(self.preparer.prepared, [])
                    self.assertIsNone(self.n.update_ui.offer)

            # Round 9 P1-3: Slow overlapping check (seq 11 via HTTP 200 or 304) must never regress seq 12 withdrawal/disable.
            for status_code, label in ((200, "http200_withdraw"), (304, "http304_withdraw"), (200, "http200_auto_false")):
                with self.subTest(stale_seq=label):
                    env11 = signed_env(NEXT, 11, auto=True, sha=old_sha).decode("utf-8")
                    env12 = (signed_env(current_ver, 12).decode("utf-8") if "withdraw" in label
                             else signed_env(NEXT, 12, auto=False, sha=old_sha).decode("utf-8"))
                    update_state.save(self.folder, update_state.UpdateState(last_sequence=11, envelope=env11, etag="e11"))
                    def _slow_fetch(_m, _u, headers=None, sc=status_code, b11=env11, b12=env12):
                        # Another checker finishes first and persists sequence 12!
                        update_state.save(self.folder, update_state.UpdateState(last_sequence=12, envelope=b12, etag="e12"))
                        return SimpleNamespace(status=sc, body=(b"" if sc == 304 else b11.encode("utf-8")), headers={"etag": "e11"})
                    slow_chk = update_check.Checker(
                        self.folder, fetch=_slow_fetch, current=current_ver, platform="macos-arm64",
                        keys=self.keys, clock=lambda: now_ts)
                    slow_res = slow_chk.check(manual=False)
                    persisted = update_state.load(self.folder)
                    self.assertEqual(persisted.last_sequence, 12, "persisted sequence must never regress to 11")
                    self.assertEqual(persisted.envelope, env12)
                    if "withdraw" in label:
                        self.assertEqual(slow_res.kind, update_check.CURRENT)
                    else:
                        self.assertEqual(slow_res.kind, update_check.UPDATE)
                        self.assertFalse(slow_res.offer.release.automatic_install)

            # Round 9 P2: Demotion to optional before apply(), and raced mixed-offer manual check with skipped ordinary,
            # must not start background preparation.
            update_state.save(self.folder, update_state.UpdateState(
                last_sequence=22, envelope=ufx.envelope(doc_demote, self.seed).decode("utf-8")))
            self.ready.register()
            self.preparer.prepared.clear()
            self.n.update_ui.apply(update_check.Result(update_check.UPDATE, off_d), manual=False)
            self.finish_worker()
            self.assertEqual(self.preparer.prepared, [], "demoted release must not prepare without acceptance")

            doc_mix = ufx.payload(version=NEXT, sequence=26)
            doc_mix["latest"]["downloads"]["macos-arm64"]["url"] = "https://downloads.angelo.studio/%s/Angelo-%s-macos-arm64.dmg" % (NEXT, NEXT)
            doc_mix["latest"]["downloads"]["macos-arm64"]["sha256"] = old_sha
            doc_mix["lines"] = [lrel]
            env_mix = ufx.envelope(doc_mix, self.seed).decode("utf-8")
            update_state.save(self.folder, update_state.UpdateState(last_sequence=26, envelope=env_mix))
            def _fetch_mix_skip(_m, _u, headers=None):
                update_state.save(self.folder, update_state.UpdateState(last_sequence=26, envelope=env_mix, skipped_version=NEXT))
                return SimpleNamespace(status=200, body=env_mix.encode("utf-8"), headers={"etag": "e26"})
            mix_res = update_check.Checker(
                self.folder, fetch=_fetch_mix_skip, current=current_ver, platform="macos-arm64",
                keys=self.keys, clock=lambda: now_ts).check(manual=True)
            self.assertTrue(mix_res.offer.own_skipped)
            self.ready.register()
            self.preparer.prepared.clear()
            self.n.update_ui.apply(mix_res, manual=True)
            self.finish_worker()
            self.assertEqual(self.preparer.prepared, [], "raced mixed-offer manual check must not prepare skipped ordinary")

            # Cross-process state_lock contention & confinement denial fail closed (never commit unlocked).
            if update_state.fcntl is not None:
                import subprocess
                lock_file = self.folder / update_state.LOCK_FILE
                lock_file.touch()
                holder = subprocess.Popen(
                    [sys.executable, "-c",
                     "import fcntl, sys; f=open(sys.argv[1],'a+b'); fcntl.flock(f, fcntl.LOCK_EX); print('ok', flush=True); sys.stdin.readline()",
                     str(lock_file)],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
                try:
                    self.assertEqual(holder.stdout.readline().strip(), "ok")
                    env12 = signed_env(current_ver, 12).decode("utf-8")
                    update_state.save(self.folder, update_state.UpdateState(last_sequence=12, envelope=env12))
                    orig_lock = update_state.state_lock
                    with mock.patch.object(update_state, "state_lock", lambda d, timeout=5.0: orig_lock(d, timeout=0.05)):
                        busy_chk = update_check.Checker(
                            self.folder, fetch=lambda *_a, **_kw: SimpleNamespace(status=200, body=signed_env(NEXT, 13).decode("utf-8").encode("utf-8"), headers={}),
                            current=current_ver, platform="macos-arm64", keys=self.keys, clock=lambda: now_ts)
                        busy_res = busy_chk.check(manual=False)
                        self.assertEqual((busy_res.kind, busy_res.detail), (update_check.FAILED, "busy"))
                        self.assertEqual(update_state.load(self.folder).last_sequence, 12)
                        self.assertFalse(self.n.update_ui._persisted_offer_authorizes(off_d))
                finally:
                    holder.communicate("\n", timeout=5)
            with mock.patch.object(update_state.owned_paths, "require_writable", side_effect=PermissionError("denied")):
                self.assertFalse(self.n.update_ui._persisted_offer_authorizes(off_d))

            # Round 10 P1-2: state_lock fails closed on open EACCES, flock ENOLCK, and missing locking backends.
            import errno as _errno
            with mock.patch("builtins.open", side_effect=PermissionError(_errno.EACCES, "denied")):
                with self.assertRaises(update_state.LockBusyError):
                    with update_state.state_lock(self.folder): pass
            if update_state.fcntl is not None:
                with mock.patch.object(update_state.fcntl, "flock", side_effect=OSError(_errno.ENOLCK, "no locks")):
                    with self.assertRaises(update_state.LockBusyError):
                        with update_state.state_lock(self.folder): pass
            with mock.patch.object(update_state, "fcntl", None), mock.patch.object(update_state, "msvcrt", None):
                with self.assertRaises(update_state.LockBusyError):
                    with update_state.state_lock(self.folder): pass

            # Round 10 P1-4: Repeating the SAME Skip or Stay during manual check increments decision_revision and is preserved.
            for rep_mode in ("repeat_skip", "repeat_stay"):
                with self.subTest(repeat_decision=rep_mode):
                    env_r = env_d if rep_mode == "repeat_skip" else env_l1
                    off_r = off_d if rep_mode == "repeat_skip" else off_l1
                    seq_r = 18 if rep_mode == "repeat_skip" else 19
                    if rep_mode == "repeat_skip":
                        update_state.save(self.folder, update_state.UpdateState(
                            last_sequence=seq_r, envelope=env_r, skipped_version=NEXT, decision_revision=1))
                    else:
                        update_state.save(self.folder, update_state.UpdateState(
                            last_sequence=seq_r, envelope=env_r, skipped_line=l1_line, decision_revision=1))
                    gate_r = threading.Event()
                    self.addCleanup(gate_r.set)
                    def _mk_rep(eb=env_r, ev=gate_r):
                        chk = update_check.Checker(
                            self.folder, fetch=lambda *_a, **_kw: SimpleNamespace(status=200, body=eb.encode("utf-8"), headers={}),
                            current=current_ver, platform="macos-arm64", keys=self.keys, clock=lambda: now_ts)
                        orig_c = chk.check
                        chk.check = lambda manual=False: (ev.wait(2.0), orig_c(manual=manual))[1]
                        return chk
                    self.ready.register()
                    self.preparer.prepared.clear()
                    with mock.patch.object(self.n.update_ui, "checker", _mk_rep):
                        self.assertTrue(self.n.update_ui.start_check(manual=True))
                        # Another instance repeats the exact same Skip/Stay decision after start_check().
                        other_chk = update_check.Checker(self.folder, current=current_ver, platform="macos-arm64", keys=self.keys, clock=lambda: now_ts)
                        self.assertTrue(other_chk.skip(off_r))
                        self.assertEqual(update_state.load(self.folder).decision_revision, 2)
                        gate_r.set()
                        self.n.update_ui._busy.join(2.0)
                        with self.n.update_ui._lock:
                            fin, self.n.update_ui._inbox[:] = list(self.n.update_ui._inbox), []
                        self.assertEqual(len(fin), 1)
                        self.assertTrue(fin[0][1].skipped)
                        self.n.update_ui.apply(fin[0][1], fin[0][0])
                    self.finish_worker()
                    st_r = update_state.load(self.folder)
                    if rep_mode == "repeat_skip": self.assertEqual(st_r.skipped_version, NEXT)
                    else: self.assertEqual(st_r.skipped_line, l1_line)
                    self.assertEqual(self.preparer.prepared, [])

            # Round 10 P2-1: Stay computes highest declined line inside state_lock (6.0 followed by 5.0 stays 6.0).
            update_state.save(self.folder, update_state.UpdateState(skipped_line="6.0"))
            chk_stay = update_check.Checker(self.folder, current=current_ver, platform="macos-arm64", keys=self.keys, clock=lambda: now_ts)
            off_5 = dataclasses.replace(off_l1, release=dataclasses.replace(off_l1.release, version="5.0.0"))
            self.assertTrue(chk_stay.skip(off_5))
            self.assertEqual(update_state.load(self.folder).skipped_line, "6.0")

            # Round 10 P2-3: Skip recorded after worker completion before apply() does not resurrect the skipped card.
            update_state.save(self.folder, update_state.UpdateState(last_sequence=18, envelope=env_d, skipped_version=NEXT))
            self.ready.register()
            self.n.card_host._queue.clear()
            self.n.update_ui.apply(update_check.Result(update_check.UPDATE, off_d), manual=True)
            self.assertIsNone(self.n.update_ui.offer)
            self.assertEqual(self.queued("update"), [])

            # Round 10 P2-4: Transient state-lock failure during tick() backoff keeps retry queued rather than dropping it.
            update_state.save(self.folder, update_state.UpdateState(last_sequence=18, envelope=env_d))
            self.ready.register()
            self.ready._offers[NEXT] = off_d
            self.ready._failed[NEXT] = ("download:offline", True, time.time(), 1)
            with mock.patch.object(update_state, "state_lock", side_effect=update_state.LockBusyError("busy")):
                self.ready.tick()
            self.assertIn(NEXT, self.ready._failed, "transient lock busy must not drop queued retry")
            self.assertIn(NEXT, self.ready._offers)

            # Round 10 P2-2: Failed install receipt stays on disk when state_lock fails so the count is not lost.
            fail_work = self.preparer.root / "9.0.0"
            fail_work.mkdir(parents=True, exist_ok=True)
            fail_res = fail_work / self.restart.update_install.RESULT_FILE
            fail_res.write_text("status=failed\nstep=msiexec\ncode=1603\n")
            self.preparer.result_list = [("9.0.0", {"status": "failed", "step": "msiexec", "code": "1603"})]
            with mock.patch.object(update_state, "state_lock", side_effect=update_state.LockBusyError("busy")):
                self.restart.handle_results(self.preparer, str(self.folder))
            self.assertTrue(fail_res.exists(), "failed receipt must remain until count is persisted")
            self.restart.handle_results(self.preparer, str(self.folder))
            self.assertFalse(fail_res.exists())
            self.assertEqual(update_state.load(self.folder).install_failures, 1)

            # Round 11/12 P2-1: Overlapping launches observing the same failed result.txt count it ONCE whether
            # Launch 1 unlinks result.txt BEFORE Launch 2 enters _consume_receipt OR while Launch 2 waits on lock.
            update_state.save(self.folder, update_state.UpdateState())
            self.n.card_host._queue.clear()
            fail_res.write_text("status=failed\nstep=msiexec\ncode=1603\n")
            self.preparer.result_list = [("9.0.0", {"status": "failed", "step": "msiexec", "code": "1603"})]
            # Launch 1 consumes and unlinks result.txt.
            self.restart.handle_results(self.preparer, str(self.folder))
            self.assertEqual(update_state.load(self.folder).install_failures, 1)
            self.assertEqual(len(self.queued("notice")), 1)
            # Launch 2 had already snapshotted result_list BEFORE Launch 1 unlinked result.txt (pre-lock race!).
            self.assertFalse(fail_res.exists())
            self.restart.handle_results(self.preparer, str(self.folder))
            self.assertEqual(update_state.load(self.folder).install_failures, 1, "pre-lock consumed receipt must not double-count")
            self.assertEqual(len(self.queued("notice")), 1, "pre-lock consumed receipt must not duplicate notice")
            # Re-create fail_res, intercept state_lock to unlink before _apply enters (in-lock race).
            fail_res.write_text("status=failed\nstep=msiexec\ncode=1603\n")
            real_lock = update_state.state_lock
            from contextlib import contextmanager as _cm
            @_cm
            def _race_unlink(d, timeout=5.0):
                with real_lock(d, timeout=timeout):
                    fail_res.unlink(missing_ok=True)
                    yield
            with mock.patch.object(update_state, "state_lock", _race_unlink):
                self.restart.handle_results(self.preparer, str(self.folder))
            self.assertEqual(update_state.load(self.folder).install_failures, 1, "in-lock consumed receipt must not double-count")

            # Round 12 P2-2: Successful 3010 receipt retains work folder & result.txt when state_lock times out.
            update_state.save(self.folder, update_state.UpdateState(install_failed_version=current_ver, install_failures=1))
            self.n.card_host._queue.clear()
            ok_work = self.preparer.root / current_ver
            ok_work.mkdir(parents=True, exist_ok=True)
            ok_res = ok_work / self.restart.update_install.RESULT_FILE
            ok_res.write_text("status=installed\nstep=msiexec\ncode=3010\nreboot=required\n")
            self.preparer.result_list = [(current_ver, {"status": "installed", "step": "msiexec", "code": "3010", "reboot": "required"})]
            self.preparer.cleaned.clear()
            with mock.patch.object(self.restart.update_flow, "remove_previous"), \
                    mock.patch.object(update_state, "state_lock", side_effect=update_state.LockBusyError("busy")):
                self.restart.handle_results(self.preparer, str(self.folder))
            self.assertIn(current_ver, self.preparer.cleaned[-1], "lock timeout on success receipt must keep work folder")
            self.assertTrue(ok_res.exists(), "lock timeout on success receipt must keep result.txt")
            self.assertEqual(self.queued("notice"), [])
            self.assertEqual(update_state.load(self.folder).install_failures, 1)
            # Once lock recovers, next launch consumes the 3010 receipt, resets failures, shows notice, and allows cleanup.
            with mock.patch.object(self.restart.update_flow, "remove_previous"):
                self.restart.handle_results(self.preparer, str(self.folder))
            self.assertNotIn(current_ver, self.preparer.cleaned[-1])
            self.assertFalse(ok_res.exists())
            self.assertEqual(len(self.queued("notice")), 1)
            self.assertEqual(update_state.load(self.folder).install_failures, 0)

            # Round 11 P1-2: Failed Stay (during state_lock timeout) keeps withdrawal active in-session and flushes on recovery.
            update_state.save(self.folder, update_state.UpdateState(last_sequence=19, envelope=env_l1, accepted_line=l1_line))
            self.ready.register()
            self.preparer.prepared.clear()
            self.n.update_ui.apply(update_check.Result(update_check.UPDATE, off_l1), manual=False)
            self.finish_worker()
            self.assertIn(l1, self.ready._ready)
            with mock.patch.object(update_state, "state_lock", side_effect=update_state.LockBusyError("busy")):
                self.n.update_ui.decide("skip", off_l1)
                self.assertEqual(update_state.load(self.folder).accepted_line, l1_line, "disk still holds stale accept")
                self.preparer.prepared.clear()
                self.n.update_ui.apply(update_check.Result(update_check.UPDATE, off_l1), manual=False)
                self.finish_worker()
                self.assertEqual(self.preparer.prepared, [], "failed Stay must not silently restore download consent")
                self.assertIsNone(self.n.update_ui.offer)
            # Once lock recovers, tick() flushes the unsaved Stay to disk cleanly.
            self.ready.tick()
            st_flushed = update_state.load(self.folder)
            self.assertEqual(st_flushed.skipped_line, l1_line)
            self.assertEqual(st_flushed.accepted_line, "")

            # Round 11 P2-2: Mixed-offer apply() strips a declined optional line when Stay occurred before apply().
            doc_m2 = ufx.payload(version=NEXT, sequence=27)
            doc_m2["latest"]["downloads"]["macos-arm64"]["url"] = "https://downloads.angelo.studio/%s/Angelo-%s-macos-arm64.dmg" % (NEXT, NEXT)
            doc_m2["latest"]["downloads"]["macos-arm64"]["sha256"] = old_sha
            doc_m2["lines"] = [lrel]
            env_m2 = ufx.envelope(doc_m2, self.seed).decode("utf-8")
            feed_m2 = update_feed.open_feed(env_m2.encode("utf-8"), self.keys, now_dt)
            off_m2 = update_feed.offer_for(feed_m2, current_ver, "macos-arm64")
            self.assertIsNotNone(off_m2.later)
            update_state.save(self.folder, update_state.UpdateState(last_sequence=27, envelope=env_m2, skipped_line=major_line))
            self.ready.register()
            self.n.card_host._queue.clear()
            self.n.update_ui.apply(update_check.Result(update_check.UPDATE, off_m2), manual=False)
            self.assertIsNotNone(self.n.update_ui.offer)
            self.assertIsNone(self.n.update_ui.offer.later, "declined newer line must be stripped from stale mixed offer")
            self.assertEqual(self.n.update_ui.declined, off_m2.later)

            # Round 13 P1-1: Unsaved acceptance in Session A is invalidated when Session B selects Stay
            # (incrementing decision_revision) and later runs manual Check Now (clearing skipped_line),
            # tested for BOTH standalone optional offers and mixed offers (+ restart authorization).
            l1_next = "%d.%d.2" % (_RUNNING[0], _RUNNING[1] + 1)
            own_next = "%d.%d.%d" % (_RUNNING[0], _RUNNING[1], _RUNNING[2] + 1)
            for mixed_mode in (False, True):
                with self.subTest(round13_p1_mixed=mixed_mode):
                    doc_a = ufx.payload(version=(own_next if mixed_mode else current_ver), sequence=30)
                    if mixed_mode:
                        doc_a["latest"]["downloads"]["macos-arm64"]["url"] = "https://downloads.angelo.studio/%s/Angelo-%s-macos-arm64.dmg" % (own_next, own_next)
                        doc_a["latest"]["downloads"]["macos-arm64"]["sha256"] = old_sha
                    l1_rel_a = ufx.payload(version=l1)["latest"]
                    l1_rel_a["downloads"]["macos-arm64"]["url"] = "https://downloads.angelo.studio/%s/Angelo-%s-macos-arm64.dmg" % (l1, l1)
                    l1_rel_a["downloads"]["macos-arm64"]["sha256"] = old_sha
                    doc_a["lines"] = [l1_rel_a]
                    env_a = ufx.envelope(doc_a, self.seed).decode("utf-8")
                    feed_a = update_feed.open_feed(env_a.encode("utf-8"), self.keys, now_dt)
                    off_a = update_feed.offer_for(feed_a, current_ver, "macos-arm64")
                    chosen_a = off_a.later if mixed_mode else off_a
                    update_state.save(self.folder, update_state.UpdateState(last_sequence=30, envelope=env_a, decision_revision=4))
                    self.ready.register()
                    self.preparer.prepared.clear()
                    self.n.update_ui.apply(update_check.Result(update_check.UPDATE, off_a), manual=False)
                    self.finish_worker()
                    self.preparer.prepared.clear()
                    # Session A accepts optional line, but persisting to updates.json fails.
                    with mock.patch.object(update_state, "save", return_value=False):
                        self.assertTrue(self.ready.accept(chosen_a, off_a))
                    self.finish_worker()
                    self.assertEqual(self.ready._accepted_line_unsaved, l1_line)
                    self.assertEqual(self.ready._accepted_line_unsaved_rev, 4)
                    self.assertIn(l1, self.ready._ready)
                    # Session B selects Stay (decision_revision 4 -> 5), then runs manual Check Now (clears skipped_line).
                    session_b = update_check.Checker(str(self.folder), current=current_ver, platform="macos-arm64",
                                                     keys=self.keys, clock=lambda: now_dt.timestamp())
                    self.assertTrue(session_b.skip(chosen_a))
                    self.assertEqual(update_state.load(self.folder).decision_revision, 5)
                    doc_b = ufx.payload(version=(own_next if mixed_mode else current_ver), sequence=31)
                    if mixed_mode:
                        doc_b["latest"]["downloads"]["macos-arm64"]["url"] = "https://downloads.angelo.studio/%s/Angelo-%s-macos-arm64.dmg" % (own_next, own_next)
                        doc_b["latest"]["downloads"]["macos-arm64"]["sha256"] = old_sha
                    l1_rel_b = ufx.payload(version=l1_next)["latest"]
                    l1_rel_b["downloads"]["macos-arm64"]["url"] = "https://downloads.angelo.studio/%s/Angelo-%s-macos-arm64.dmg" % (l1_next, l1_next)
                    l1_rel_b["downloads"]["macos-arm64"]["sha256"] = old_sha
                    doc_b["lines"] = [l1_rel_b]
                    env_b_bytes = ufx.envelope(doc_b, self.seed)
                    session_b.fetch = lambda *_a, **_kw: SimpleNamespace(status=200, body=env_b_bytes, headers={})
                    session_b.check(manual=True)
                    st_after_b = update_state.load(self.folder)
                    self.assertEqual((st_after_b.skipped_line, st_after_b.accepted_line, st_after_b.decision_revision), ("", "", 5))
                    # Restart authorization for previously prepared l1 in Session A is now refused!
                    self.assertFalse(self.n.update_ui.offer_authorizes(off_a, chosen=chosen_a, ready=self.ready._ready[l1]))
                    # Session A's next automatic check receives l1_next: must NOT auto-prepare optional line!
                    feed_b = update_feed.open_feed(env_b_bytes, self.keys, now_dt)
                    off_b = update_feed.offer_for(feed_b, current_ver, "macos-arm64")
                    self.preparer.prepared.clear()
                    self.n.update_ui.apply(update_check.Result(update_check.UPDATE, off_b), manual=False)
                    self.finish_worker()
                    self.assertNotIn(l1_next, self.preparer.prepared, "unsaved accept must not survive unseen Stay + Check Now")
                    self.assertEqual(self.ready._accepted_line_unsaved, "")

            # Round 13 P2-1: Receipt unlink OSError after saving failure count does NOT double-count on next launch.
            update_state.save(self.folder, update_state.UpdateState())
            self.n.card_host._queue.clear()
            fail_res.write_text("status=failed\nstep=msiexec\ncode=1603\n")
            self.preparer.result_list = [("9.0.0", {"status": "failed", "step": "msiexec", "code": "1603"})]
            real_unlink = Path.unlink
            def _fail_result_unlink(self_path, *a, **kw):
                if self_path == fail_res:
                    raise OSError("locked by antivirus")
                return real_unlink(self_path, *a, **kw)
            with mock.patch.object(Path, "unlink", _fail_result_unlink):
                self.restart.handle_results(self.preparer, str(self.folder))
            self.assertEqual(update_state.load(self.folder).install_failures, 1)
            self.assertEqual(len(self.queued("notice")), 1)
            self.assertTrue(fail_res.exists())
            self.assertTrue(bool(update_state.load(self.folder).install_receipt_id))
            # Next launch: unlink succeeds, failure count stays 1 (not 2!), no second notice, receipt_id cleared.
            self.restart.handle_results(self.preparer, str(self.folder))
            self.assertEqual(update_state.load(self.folder).install_failures, 1, "partial unlink retry must not double-count")
            self.assertEqual(len(self.queued("notice")), 1, "partial unlink retry must not duplicate notice")
            self.assertFalse(fail_res.exists())
            self.assertEqual(update_state.load(self.folder).install_receipt_id, "")
            # A genuine subsequent failure of the same version still increments to 2 cleanly.
            fail_res.write_text("status=failed\nstep=msiexec\ncode=1603\n")
            self.restart.handle_results(self.preparer, str(self.folder))
            self.assertEqual(update_state.load(self.folder).install_failures, 2)

            # Round 13 P2-2: clean_older() preserves a retained matching-version 3010 receipt awaiting accounting.
            real_prep_win = update_flow.Preparer(self.folder / "updates_r13", current_ver, "windows-x64", "C:/Angelo/angelo.exe")
            cur_work = real_prep_win.work(current_ver)
            cur_work.mkdir(parents=True, exist_ok=True)
            cur_res = cur_work / self.restart.update_install.RESULT_FILE
            cur_res.write_text("status=installed\nstep=msiexec\ncode=3010\nreboot=required\n", encoding="utf-8")
            with mock.patch("angelo_agent.owned_paths.require_writable", side_effect=lambda p: p):
                real_prep_win.clean_older(NEXT)
            self.assertTrue(cur_res.exists(), "clean_older must preserve unconsumed matching-version 3010 receipt")

            # Round 14 P1-1: Unreadable updates.json fails closed on check(), authorization, and quit confirmation
            # (never resetting decision_revision to 0 or allowing confirm_installer_quit to pass).
            update_state.save(self.folder, update_state.UpdateState(
                last_sequence=31, envelope=env_b_bytes.decode("utf-8"), skipped_line=l1_line, decision_revision=5))
            chk_err = update_check.Checker(str(self.folder), current=current_ver, platform="macos-arm64",
                                           keys=self.keys, clock=lambda: now_dt.timestamp(),
                                           fetch=lambda *_a, **_kw: SimpleNamespace(status=200, body=env_b_bytes, headers={}))
            real_read_bytes = update_state.shared_replace.read_bytes
            reads = [0]
            def _fail_second_read(p):
                reads[0] += 1
                if reads[0] >= 2 and Path(p).name == update_state.STATE_FILE:
                    raise PermissionError("transient lock")
                return real_read_bytes(p)
            with mock.patch.object(update_state.shared_replace, "read_bytes", side_effect=_fail_second_read):
                res_err = chk_err.check(manual=True)
            self.assertEqual(res_err.kind, update_check.FAILED)
            st_intact = update_state.load(self.folder)
            self.assertEqual((st_intact.decision_revision, st_intact.skipped_line), (5, l1_line),
                             "failed state reload must never overwrite updates.json with default rev 0")
            with mock.patch.object(update_state.shared_replace, "read_bytes", side_effect=PermissionError("locked")):
                self.assertFalse(self.n.update_ui.offer_authorizes(off_b, chosen=off_b.later or off_b))
                self.assertFalse(self.restart._confirm_installer_quit(inv_opt))

            # Round 14 P1-2: Older Accept racing against a newer Stay on another thread fails cleanly without overwriting Stay.
            for with_check_now in (False, True):
                with self.subTest(round14_p1_2_check_now=with_check_now):
                    update_state.save(self.folder, update_state.UpdateState(
                        last_sequence=30, envelope=env_a, decision_revision=4))
                    self.ready.register()
                    self.preparer.prepared.clear()
                    self.n.update_ui.apply(update_check.Result(update_check.UPDATE, off_a), manual=False)
                    self.finish_worker()
                    self.preparer.prepared.clear()
                    raced_once = [False]
                    def _interleave_stay(st_arg, keys_arg):
                        feed_out = real_cached(st_arg, keys_arg)
                        if not raced_once[0]:
                            raced_once[0] = True
                            done_ev = threading.Event()
                            def _session_b():
                                sb = update_check.Checker(str(self.folder), current=current_ver, platform="macos-arm64",
                                                          keys=self.keys, clock=lambda: now_dt.timestamp(),
                                                          fetch=lambda *_a, **_kw: SimpleNamespace(status=200, body=env_a.encode("utf-8"), headers={}))
                                sb.skip(chosen_a)
                                if with_check_now:
                                    sb.check(manual=True)
                                done_ev.set()
                            t_b = threading.Thread(target=_session_b)
                            t_b.start()
                            self.assertTrue(done_ev.wait(CAP_S))
                            t_b.join(CAP_S)
                        return feed_out
                    with mock.patch.object(update_check, "cached_feed", side_effect=_interleave_stay):
                        self.assertFalse(self.ready.accept(chosen_a, off_a), "raced Accept must not overwrite newer Stay")
                    st_r14 = update_state.load(self.folder)
                    self.assertEqual((st_r14.decision_revision, st_r14.accepted_line), (5, ""))
                    self.assertEqual(self.ready._accepted_line_unsaved, "")
                    self.assertEqual(self.preparer.prepared, [])

            # Round 14 P2-1: Transient read_bytes/stat error during partial-unlink retry does NOT double-count.
            update_state.save(self.folder, update_state.UpdateState())
            self.n.card_host._queue.clear()
            fail_res.write_text("status=failed\nstep=msiexec\ncode=1603\n")
            self.preparer.result_list = [("9.0.0", {"status": "failed", "step": "msiexec", "code": "1603"})]
            with mock.patch.object(Path, "unlink", _fail_result_unlink):
                self.restart.handle_results(self.preparer, str(self.folder))
            self.assertEqual(update_state.load(self.folder).install_failures, 1)
            real_path_read_bytes = Path.read_bytes
            def _fail_res_read(self_path):
                if self_path == fail_res:
                    raise PermissionError("busy")
                return real_path_read_bytes(self_path)
            with mock.patch.object(Path, "read_bytes", _fail_res_read):
                self.restart.handle_results(self.preparer, str(self.folder))
            self.assertEqual(update_state.load(self.folder).install_failures, 1, "incomplete fingerprint must not double-count")
            self.assertEqual(len(self.queued("notice")), 1)
            self.assertTrue(fail_res.exists())
            self.restart.handle_results(self.preparer, str(self.folder))
            self.assertEqual(update_state.load(self.folder).install_failures, 1)
            self.assertFalse(fail_res.exists())

            # Round 14 P2-2: clean_older() / _remove() preserves folder on uncertain receipt stat error AND
            # when result.txt arrives right before the deferred remove() callback executes.
            cur_res.write_text("status=installed\nstep=msiexec\ncode=3010\nreboot=required\n", encoding="utf-8")
            real_lstat = os.lstat
            def _lstat_perm_err(p, *a, **kw):
                if Path(p) == cur_res:
                    raise PermissionError("locked")
                return real_lstat(p, *a, **kw)
            with mock.patch("angelo_agent.owned_paths.require_writable", side_effect=lambda p: p), \
                    mock.patch("angelo_agent.update_flow.os.lstat", side_effect=_lstat_perm_err):
                real_prep_win.clean_older(NEXT)
            self.assertTrue(cur_res.exists(), "uncertain lstat on receipt must preserve folder")
            cur_res.unlink()
            def _arrive_before_delete(folder, remove_fn, unless=None):
                cur_res.write_text("status=installed\nstep=msiexec\ncode=3010\nreboot=required\n", encoding="utf-8")
                remove_fn()
                return True
            with mock.patch("angelo_agent.owned_paths.require_writable", side_effect=lambda p: p), \
                    mock.patch("angelo_agent.update_flow.update_hold.remove", side_effect=_arrive_before_delete):
                real_prep_win.clean_older(NEXT)
            self.assertTrue(cur_res.exists(), "receipt arriving before deferred remove callback must survive")

            # Round 15 P1-1: Transient initial StateReadError in start_check() fails closed without launching worker,
            # so a newer Skip or Stay recorded right after start_check() cannot be erased by a manual check.
            update_state.save(self.folder, update_state.UpdateState(last_sequence=18, envelope=env_d, decision_revision=4))
            self.ready.register()
            self.n.update_ui._inbox.clear()
            worker_called = [False]
            def _make_r15_checker():
                chk = update_check.Checker(str(self.folder), current=current_ver, platform="macos-arm64",
                                           keys=self.keys, clock=lambda: now_dt.timestamp(),
                                           fetch=lambda *_a, **_kw: SimpleNamespace(status=200, body=env_d.encode("utf-8"), headers={}))
                orig_check = chk.check
                def _track_check(*a, **kw):
                    worker_called[0] = True
                    return orig_check(*a, **kw)
                chk.check = _track_check
                return chk
            with mock.patch.object(self.n.update_ui, "checker", _make_r15_checker), \
                    mock.patch.object(update_state.shared_replace, "read_bytes", side_effect=PermissionError("busy")):
                self.assertTrue(self.n.update_ui.start_check(manual=True))
            self.assertFalse(worker_called[0], "transient initial StateReadError must not start worker without baseline")
            self.assertEqual(len(self.n.update_ui._inbox), 1)
            self.assertEqual(self.n.update_ui._inbox[0][1].kind, update_check.FAILED)
            self.n.update_ui._inbox.clear()

            # Round 15 P1-2: Stay (+ Check Now) occurring DURING Accept's very first state read (both signed envelope
            # and empty-envelope cases) must be rejected without overwriting Stay!
            for empty_env in (False, True):
                with self.subTest(round15_p1_2_empty_env=empty_env):
                    init_st = (update_state.UpdateState(last_sequence=0, envelope="", decision_revision=0) if empty_env
                               else update_state.UpdateState(last_sequence=30, envelope=env_a, decision_revision=4))
                    update_state.save(self.folder, init_st)
                    self.ready.register()
                    self.preparer.prepared.clear()
                    self.n.update_ui.apply(update_check.Result(update_check.UPDATE, off_a), manual=False)
                    self.finish_worker()
                    self.preparer.prepared.clear()
                    interleaved = [False]
                    real_load_strict = update_state.load_strict
                    def _stay_on_first_read(d):
                        if not interleaved[0]:
                            interleaved[0] = True
                            sb = update_check.Checker(str(self.folder), current=current_ver, platform="macos-arm64",
                                                      keys=self.keys, clock=lambda: now_dt.timestamp(),
                                                      fetch=lambda *_a, **_kw: SimpleNamespace(status=200, body=env_a.encode("utf-8"), headers={}))
                            sb.skip(chosen_a)
                            if not empty_env:
                                sb.check(manual=True)
                        return real_load_strict(d)
                    with mock.patch.object(update_state, "load_strict", side_effect=_stay_on_first_read):
                        self.assertFalse(self.ready.accept(chosen_a, off_a), "Accept interrupted on first read must fail")
                    st_after_r15 = update_state.load(self.folder)
                    expected_rev = 1 if empty_env else 5
                    self.assertEqual((st_after_r15.decision_revision, st_after_r15.accepted_line), (expected_rev, ""))
                    self.assertEqual(self.preparer.prepared, [])
                    # Also verify empty-envelope direct authorization rejects covering Stay even when _offer_revision == -1.
                    if empty_env:
                        self.n.update_ui._offer_revision = -1
                        self.assertFalse(self.n.update_ui._persisted_offer_authorizes(chosen_a, allow_choice=True))

            # Round 15 P2: Startup handle_results() preserves matching-version 3010 receipt if read_result() fails transiently.
            cur_res.write_text("status=installed\nstep=msiexec\ncode=3010\nreboot=required\n", encoding="utf-8")
            with mock.patch("angelo_agent.owned_paths.require_writable", side_effect=lambda p: p), \
                    mock.patch.object(self.restart.update_install, "read_result", return_value=None):
                self.restart.handle_results(real_prep_win, str(self.folder))
            self.assertTrue(cur_res.exists(), "startup handle_results must preserve unreadable matching-version 3010 receipt")

            # Round 16 P1-2a: Later captures committed revision inside state_lock (immune to post-write read errors),
            # and if snooze fails to save on a visible offer, Accept is refused fail-closed (_offer_revision < 0).
            update_state.save(self.folder, update_state.UpdateState(
                last_sequence=30, envelope=env_a, decision_revision=4))
            self.ready.register()
            self.n.update_ui.apply(update_check.Result(update_check.UPDATE, off_a), manual=False)
            self.finish_worker()
            self.n.update_ui.decide("snooze", off_a)
            self.assertEqual(self.n.update_ui._offer_revision, 5)
            # Foreign Stay + Check Now advancing 5 -> 6 rejects Accept even during first read!
            sb_r16 = update_check.Checker(str(self.folder), current=current_ver, platform="macos-arm64",
                                          keys=self.keys, clock=lambda: now_dt.timestamp(),
                                          fetch=lambda *_a, **_kw: SimpleNamespace(status=200, body=env_a.encode("utf-8"), headers={}))
            sb_r16.skip(chosen_a)
            sb_r16.check(manual=True)
            self.assertFalse(self.ready.accept(chosen_a, off_a))
            self.assertEqual((update_state.load(self.folder).decision_revision, update_state.load(self.folder).accepted_line), (6, ""))
            # Visible offer whose Later failed to persist (_offer_revision == -1) refuses Accept fail-closed!
            update_state.save(self.folder, update_state.UpdateState(last_sequence=30, envelope=env_a, decision_revision=6))
            self.n.update_ui.apply(update_check.Result(update_check.UPDATE, off_a), manual=False)
            with mock.patch.object(update_state, "save", return_value=False):
                self.n.update_ui.decide("snooze", off_a)
            self.assertIsNotNone(self.n.update_ui.offer)
            self.assertEqual(self.n.update_ui._offer_revision, -1)
            self.assertFalse(self.ready.accept(chosen_a, off_a), "visible offer with unestablished revision must refuse Accept")

            # Round 16 P1-2b: Foreign Stay written right after local Stay commits cannot be mistaken for _local_stay_rev.
            update_state.save(self.folder, update_state.UpdateState(last_sequence=0, envelope="", decision_revision=0))
            self.ready.register()
            self.n.update_ui.offer = None
            real_skip_16 = update_check.Checker.skip
            after_local = [False]
            def _foreign_stay_after_local_skip(self_chk, off_arg):
                ok = real_skip_16(self_chk, off_arg)
                if not after_local[0]:
                    after_local[0] = True
                    sb2 = update_check.Checker(str(self.folder), current=current_ver, platform="macos-arm64",
                                               keys=self.keys, clock=lambda: now_dt.timestamp())
                    real_skip_16(sb2, chosen_a)   # Foreign Stay advances revision 1 -> 2 right after local Stay unlocks!
                return ok
            with mock.patch.object(update_check.Checker, "skip", _foreign_stay_after_local_skip):
                self.n.update_ui.decide("skip", chosen_a)
            self.assertEqual(self.n.update_ui._local_stay_rev, 1, "_local_stay_rev must pin proven local Stay rev, not foreign rev 2")
            self.assertEqual(update_state.load(self.folder).decision_revision, 2)
            self.assertFalse(self.ready.accept(chosen_a), "foreign Stay after local Stay must block immediate reaccept")

    def test_withdrawn_update_card_is_dismissed_and_cannot_recreate_authorization(self):
        from datetime import datetime, timezone
        now_dt = datetime(2026, 10, 25, tzinfo=timezone.utc)
        major_next = "%d.0.0" % (_RUNNING[0] + 1)
        doc = ufx.payload(version=app_version.current(), sequence=8)
        line_rel = ufx.payload(version=major_next)["latest"]
        line_rel["downloads"]["macos-arm64"]["url"] = (
            "https://downloads.angelo.studio/%s/Angelo-%s-macos-arm64.dmg" % (major_next, major_next))
        doc["lines"] = [line_rel]
        feed = update_feed.open_feed(ufx.envelope(doc, self.seed), self.keys, now_dt)
        opt_offer = update_feed.offer_for(feed, app_version.current(), "macos-arm64")

        self.ready.register()
        self.preparer.prepared.clear()
        self.n.card_host._queue.clear()
        self.n.update_ui.apply(update_check.Result(update_check.UPDATE, opt_offer), manual=False)
        cards = self.queued("update")
        self.assertEqual(len(cards), 1)
        stale_card = cards[0]

        # Newer CURRENT response withdraws queued cards and refuses stale card actions.
        self.n.update_ui.apply(update_check.Result(update_check.CURRENT), manual=False)
        self.assertEqual(self.queued("update"), [])
        self.assertIsNone(self.n.update_ui.offer)

        stale_card.act("accept", "later", self.host)
        self.finish_worker()
        self.assertEqual(self.preparer.prepared, [], "obsolete card Accept must not prepare withdrawn release")
        self.assertEqual(self.ready._accepted_line, "")
        stale_card.act("restart", None, self.host)
        self.settle()
        self.assertEqual(self.started, [])

    def test_legacy_macos_stage_without_download_sha256_is_rejected(self):
        import dataclasses
        legacy_ready = dataclasses.replace(self.prepared, family="macos", download_sha256="")
        # Even alongside an active prepared stage in _ready, a digest-less macOS Ready is rejected unconditionally.
        self.assertFalse(self.ready.ready_matches_offer(legacy_ready, self.offer_))
        # Also verify real Preparer.recall rejects a legacy macOS ready.json missing download_sha256,
        # and clean_older preserves a newer version's pending-reboot 3010 result.txt.
        work = self.folder / "updates" / NEXT
        work.mkdir(parents=True, exist_ok=True)
        staged = work / "staged" / "Angelo.app"
        staged.mkdir(parents=True, exist_ok=True)
        (work / update_flow.READY_FILE).write_text(json.dumps({
            "version": NEXT, "family": "macos", "payload": str(staged), "work": str(work),
            "install_root": "/Applications/Angelo.app", "fingerprint": "fp", "method": "full",
            "gatekeeper": "", "download_sha256": "", "key_id": "",
        }), encoding="utf-8")
        real_prep = update_flow.Preparer(self.folder / "updates", app_version.current(), "macos-arm64",
                                         "/Applications/Angelo.app/Contents/MacOS/Angelo")
        with mock.patch.object(real_prep, "support", return_value=("", "/Applications/Angelo.app")), \
                mock.patch.object(real_prep, "still_valid", return_value=True):
            self.assertIsNone(real_prep.recall(NEXT, self.offer_.download))
            self.assertIsNone(real_prep.recall(NEXT))
        # Pending-reboot result.txt in NEXT survives clean_older(LATER).
        result_file = work / self.restart.update_install.RESULT_FILE
        result_file.write_text("status=installed\nstep=msiexec\ncode=3010\nreboot=required\n", encoding="utf-8")
        with mock.patch("angelo_agent.owned_paths.require_writable", side_effect=lambda p: p):
            real_prep.clean_older(LATER)
        self.assertTrue(result_file.exists(), "pending-reboot evidence must survive clean_older")

    def test_idle_warm_daemon_is_not_stopped_while_work_runs(self):
        from angelo_agent import external_background_daemon as bg_daemon
        ep = bg_daemon.endpoint_path_for(self.folder)
        ep.parent.mkdir(parents=True, exist_ok=True)
        ep.write_text("{}")
        self.reasons = ["agent"]
        with mock.patch.object(self.n.update_ui, "directory", return_value=str(self.folder)), \
                mock.patch.object(bg_daemon, "daemon_stop_if_idle_status") as stop_daemon:
            self.press()
        stop_daemon.assert_not_called()


class NextLaunchTests(ReadyCase):
    def test_a_successful_install_is_cleaned_up_quietly(self):
        current = self.n.update_restart.app_version.current()
        self.preparer.result_list = [(current, {"status": "installed", "step": "swap"})]
        work = self.preparer.root / current
        work.mkdir(parents=True)
        (work / "result.txt").write_text("status=installed\nstep=swap\n")
        with mock.patch.object(self.restart.update_flow, "remove_previous") as removed:
            self.restart.handle_results(self.preparer, str(self.folder))
        removed.assert_called_once()
        self.assertEqual(self.queued(), [])
        self.assertEqual(update_state.load(self.folder).install_failures, 0)

    def test_pending_reboot_for_newer_version_keeps_result_and_blocks_reprepare(self):
        work = self.preparer.root / NEXT
        work.mkdir(parents=True)
        result_file = work / self.restart.update_install.RESULT_FILE
        result_file.write_text("status=installed\nstep=msiexec\ncode=3010\nreboot=required\n")
        self.preparer.result_list = [(NEXT, {"status": "installed", "step": "msiexec", "code": "3010", "reboot": "required"})]
        self.restart.handle_results(self.preparer, str(self.folder))
        self.assertTrue(result_file.exists(), "pending-reboot result must survive until the new version launches")
        self.assertTrue(any("installed" in c.title for c in self.queued("notice")))
        self.assertFalse(self.ready.consider(self.offer(), manual=True), "must not re-prepare pending-reboot version")
        # Applying the same update offer must not show a conflicting available/download card alongside the reboot notice.
        self.n.card_host._queue.clear()
        self.n.update_ui.apply(update_check.Result(update_check.UPDATE, self.offer()), manual=False)
        self.assertIsNone(self.n.update_ui.offer)
        self.assertEqual(self.queued("update"), [])
        self.assertEqual(self.preparer.prepared, [])

        # Round 8 P2-2: Mixed offer (own line + accepted newer line with 3010) refreshes acceptance before checking
        # pending reboot, and withdrawing the pending line never deletes its pending-reboot folder.
        import dataclasses
        later_ver = "%d.%d.1" % (_RUNNING[0], _RUNNING[1] + 1)
        later_line = update_feed.line_of(later_ver)
        later_work = self.preparer.root / later_ver
        later_work.mkdir(parents=True, exist_ok=True)
        later_res = later_work / self.restart.update_install.RESULT_FILE
        later_res.write_text("status=installed\nstep=msiexec\ncode=3010\nreboot=required\n")
        update_state.save(self.folder, update_state.UpdateState(accepted_line=later_line))
        self.ready.register()   # Fresh session: _accepted_line is "" until pending_reboot_for refreshes it.
        self.preparer.result_list = [(later_ver, {"status": "installed", "step": "msiexec", "code": "3010", "reboot": "required"})]
        later_offer = update_feed.Offer(
            release=dataclasses.replace(self.offer().release, version=later_ver),
            download=self.offer().download, critical=False, unsupported=False, choice=True)
        mixed = dataclasses.replace(self.offer(), later=later_offer)
        self.n.card_host._queue.clear()
        self.n.update_ui.apply(update_check.Result(update_check.UPDATE, mixed), manual=True)
        self.assertIsNone(self.n.update_ui.offer)
        self.assertEqual(self.queued("update"), [])
        self.assertTrue(self.ready.is_pending_reboot(later_ver))
        self.preparer.cleaned.clear()
        self.ready.withdraw(later_offer)
        self.assertNotIn(("forget", later_ver), self.preparer.cleaned)
        real_prep = update_flow.Preparer(self.preparer.root, app_version.current(), "windows-x64", "C:/Angelo/angelo.exe")
        self.assertEqual(real_prep.forget(later_ver), [], "Preparer.forget must preserve pending-reboot evidence")
        self.assertTrue(later_res.exists())

    def test_a_stop_after_the_new_version_was_in_place_counts_as_installed(self):
        """The Linux fallback records "interrupted" before its renames; when this running version is the one it was
        installing, the swap finished: it is cleaned up as an install, never counted as a failure."""
        current = self.n.update_restart.app_version.current()
        self.preparer.result_list = [(current, {"status": "failed", "step": "interrupted"})]
        work = self.preparer.root / current
        work.mkdir(parents=True)
        (work / "result.txt").write_text("status=failed\nstep=interrupted\n")
        with mock.patch.object(self.restart.update_flow, "remove_previous") as removed:
            self.restart.handle_results(self.preparer, str(self.folder))
        removed.assert_called_once()
        self.assertEqual(self.queued(), [])
        self.assertEqual(update_state.load(self.folder).install_failures, 0)

    def test_a_stop_before_the_swap_drops_the_recorded_note_at_the_next_launch(self):
        """A failed or interrupted attempt at a newer version left this app running: its recovery note is removed."""
        from angelo_agent import release_manifest
        root = self.folder / "Apps" / "Angelo-1.0.0-linux-x64"
        root.mkdir(parents=True)
        (root / release_manifest.MANIFEST_NAME).write_text("{}")
        note = root.parent / "note.txt"
        text = "Your previous Angelo is in: %s\nRename it back to: %s\n" % (root.parent / "kept", root)
        for step in ("interrupted", "move_old"):
            with self.subTest(step=step):
                work = self.preparer.root / "9.0.0"
                work.mkdir(parents=True, exist_ok=True)
                (work / "result.txt").write_text("status=failed\nstep=%s\n" % step)
                self.restart.update_flow.record_recovery(work, root, "1.0.0", root.parent / "kept", note, text)
                note.write_bytes(os.fsencode(text))   # Exact bytes: write_text gives \r\n on Windows.
                self.preparer.result_list = [("9.0.0", {"status": "failed", "step": step})]
                with mock.patch.object(self.preparer, "support", lambda: ("", str(root))):
                    self.restart.handle_results(self.preparer, str(self.folder))
                self.assertFalse(note.exists())

    def test_an_exception_from_cleanup_never_ends_the_update_timer(self):
        """Blender unregisters a timer whose callback raises (bpy_app_timers.cc): updates would stop for the
        session. update_ui._ready_tick logs it and keeps its pace."""
        ui = self.n.update_ui
        with mock.patch.object(ui, "enabled", lambda: True), \
                mock.patch.object(ui.update_ready, "tick", mock.Mock(side_effect=IsADirectoryError(21, "a folder"))), \
                mock.patch("traceback.print_exc"):
            self.assertIsInstance(ui._ready_tick(), float)

    def test_launch_cleanup_never_raises_into_any_caller(self):
        """update_ready._handle_results_once is the one way in, from the ready timer, update_ui.tick via consider()
        and the operators: an exception from cleanup is logged there and never ends a timer or an operator."""
        broken = SimpleNamespace(handle_results=mock.Mock(side_effect=PermissionError(1, "sticky folder")))
        with mock.patch.object(self.ready, "_restart_module", lambda: broken), \
                mock.patch.object(self.ready, "_results_handled", False), mock.patch("traceback.print_exc") as logged:
            self.ready._handle_results_once()
            self.ready._handle_results_once()   # Once: the flag is set before the call.
        broken.handle_results.assert_called_once()
        logged.assert_called_once()

    def test_the_updates_folder_is_normal_once_whatever_the_cache_path(self):
        cache = str(self.folder / "xdg" / ".." / "cache")
        with mock.patch.object(self.ready.bpy, "app", SimpleNamespace(cachedir=cache, tempdir="")), \
                mock.patch("angelo_agent.owned_paths.register_writable"):
            self.assertEqual(str(self.ready.directory()), os.path.normpath(str(self.folder / "cache" / "updates")))

    def test_a_failed_install_is_told_once_and_counted(self):
        self.preparer.result_list = [("9.0.0", {"status": "failed", "step": "move_new"})]
        work = self.preparer.root / "9.0.0"
        work.mkdir(parents=True)
        (work / "result.txt").write_text("status=failed\n")
        self.restart.handle_results(self.preparer, str(self.folder))
        self.assertIn("Angelo 9.0 could not be installed", [c.title for c in self.queued("notice")])
        self.assertFalse((work / "result.txt").exists(), "told once")
        state = update_state.load(self.folder)
        self.assertEqual((state.install_failed_version, state.install_failures), ("9.0.0", 1))
        self.assertIn("9.0.0", self.preparer.cleaned[-1], "the prepared update stays for another try")


class ResultOrderTests(ReadyCase):
    def test_the_last_installers_result_counts_before_the_version_is_considered(self):
        state = update_state.load(self.folder)
        state.install_failed_version, state.install_failures = NEXT, 1
        update_state.save(self.folder, state)
        self.preparer.result_list = [(NEXT, {"status": "failed", "step": "msiexec", "code": "1603"})]
        work_next = self.preparer.root / NEXT
        work_next.mkdir(parents=True)
        (work_next / "result.txt").write_text("status=failed\nstep=msiexec\ncode=1603\n")
        self.ready.register()   # A fresh launch: nothing handled yet.
        self.assertFalse(self.ready.consider(self.offer()), "the second failure turns it into a download")
        self.assertEqual(self.preparer.prepared, [])


class WorkGuardTests(unittest.TestCase):
    def test_each_kind_of_work_is_named_and_a_broken_owner_fails_closed(self):
        idle = SimpleNamespace(busy=False, pending={}, _native_preview_cards={})
        bpy = SimpleNamespace(app=SimpleNamespace(is_job_running=lambda kind: False),
                              data=SimpleNamespace(scenes=[]), context=SimpleNamespace(
                                  window_manager=SimpleNamespace(windows=[])))
        checks = {"_controllers": lambda: [idle], "_flow": lambda: False, "_generation": lambda: False,
                  "_job": lambda: False}
        with mock.patch.multiple(work_guard, **checks):
            self.assertEqual(work_guard.reasons(bpy), [])
            for attribute, value, code in (("busy", True, "agent"), ("pending", {"c": 1}, "agent"),
                                           ("_native_preview_cards", {"p": 1}, "preview")):
                busy = SimpleNamespace(**dict(vars(idle), **{attribute: value}))
                with mock.patch.object(work_guard, "_controllers", lambda: [busy]):
                    self.assertEqual(work_guard.reasons(bpy), [code])
            held = SimpleNamespace(**dict(vars(idle), busy=True, _held=True))   # Waits for its scene (R5-M-1).
            with mock.patch.object(work_guard, "_controllers", lambda: [held]):
                self.assertEqual(work_guard.reasons(bpy), ["scene", "agent"])
            rendering = SimpleNamespace(app=SimpleNamespace(is_job_running=lambda kind: kind == "RENDER"),
                                        data=bpy.data, context=bpy.context)
            self.assertEqual(work_guard.reasons(rendering), ["render"])

            def window(*names):
                return SimpleNamespace(session_uid=next(_WINDOW_UIDS), modal_operators=[SimpleNamespace(bl_idname=n, idname=n) for n in names],
                                       screen=SimpleNamespace(areas=[], is_temporary=False))
            for names, expected in ((("angelo.card_host",), []), (("angelo.card_host", "TRANSFORM_OT_translate"),
                                                                      ["interaction"])):
                with self.subTest(names=names):
                    with_cards = SimpleNamespace(app=bpy.app, data=bpy.data, context=SimpleNamespace(
                        window_manager=SimpleNamespace(windows=[window(*names)])))
                    with mock.patch("angelo_agent.input_policy.active_interactions", lambda w: [
                            op.bl_idname for op in w.modal_operators]):
                        self.assertEqual(work_guard.reasons(with_cards), expected,
                                         "the card the person presses is not their work")

            def broken():
                raise RuntimeError("owner changed")
            with mock.patch.object(work_guard, "_flow", broken):
                self.assertEqual(work_guard.reasons(bpy), ["unknown"])
            with mock.patch.object(work_guard, "_controllers", broken):
                self.assertEqual(work_guard.reasons(bpy), ["unknown"])


if __name__ == "__main__":
    unittest.main()
