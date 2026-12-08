# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A person's Stop on a paused fal request (reviews r6 and r8) and one follower per request across Angelos (r9,
``studio_claims``): a stop outlives other writes of the asset record and other instances' older copies of it, never
hides a result that still arrives, each Stop button does only what it said on the request it showed, and no Angelo
follows a request another follows, finished, or had stopped. bpy-free: ``studio_asset_ops`` (which imports bpy) is
read as source."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import json
import os as os_module
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import file_times  # noqa: E402  A stamp put back exactly, or an error (file_times.py).
from angelo_agent import change_clock, fal_queue, fal_video, studio_claims, ui_text, video_resume  # noqa: E402
from angelo_agent.studio_claims import FollowedElsewhere  # noqa: E402
from angelo_agent.studio_generation import StudioJobs  # noqa: E402
from angelo_agent.studio_http import GenerationError  # noqa: E402
from angelo_agent.studio_state import STOP_FILE, StudioLibrary, request_of  # noqa: E402
from test_native_fal_3d import CONNECTION, REQUEST, binding  # noqa: E402
from test_native_fal_hunyuan import MODEL, TEXT, Fal, wait  # noqa: E402
from host_waits import until  # noqa: E402
from host_test_policy import environment_skip  # noqa: E402

ROOT = Path(__file__).resolve().parents[3]
VIDEO_MODEL, VIDEO_APP = "veo-3.1", "fal-ai/veo3.1"   # Held out: a fal video, the other kind with a local Stop.
NEWER = "019a1b2c-3d4e-7f80-9a1b-2c3d4e5f6a99"   # A newer request of the same asset.


def saved_handle(app, request=REQUEST):
    queued = f"https://queue.fal.run/{app}/requests/{request}"
    return fal_queue.checked_handle(app, {"request_id": request, "status_url": queued + "/status",
                                          "response_url": queued, "cancel_url": queued + "/cancel"}).saved()


def paused(root, kind="3D"):
    """A library with one paused request (saved at fal, no worker), as two instances would each load it."""
    library = StudioLibrary(root)
    if kind == "3D":
        asset = library.add("3D", "a chest", "Hunyuan 3D v3.6", CONNECTION, mode="fal_api", model_id=MODEL)
        handle = saved_handle(TEXT)
    else:
        asset = library.add("VIDEO", "a ball rolls", "Veo 3.1", CONNECTION, mode="fal_api", model_id=VIDEO_MODEL)
        handle = saved_handle(VIDEO_APP)
    state = library.result_directory(asset["id"]) / "job-state.json"
    state.write_text(json.dumps({"status": "queued", "fal": handle, "task_id": REQUEST}))
    return asset["id"], state, handle


def never_resumed(test, library):
    """A pump tick that must not follow anything: the real resume path runs (its claim too) and fal is never read."""
    calls = []

    def fal(url, *args, **kwargs):
        calls.append(url)
        raise GenerationError("no provider read was expected")
    jobs = StudioJobs(library, fal)
    video_resume._next_resume.clear()
    video_resume.tick(library, jobs, lambda _i: binding(), lambda *a: False)
    wait(jobs)
    test.assertEqual(calls, [])


class TwoInstanceTests(unittest.TestCase):
    def test_an_older_copy_of_the_record_never_erases_the_stop(self):   # r6 MUST 1, a fal 3D model and a video.
        for kind in ("3D", "VIDEO"):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as root:
                identity, _state, _handle = paused(root, kind)
                a, b = StudioLibrary(root), StudioLibrary(root)   # Two Angelos on one library.
                video_resume.stop_following(a, a.assets[identity])
                b.update(dict(b.assets[identity], folder="older-copy"))   # B saves a folder move from its old copy.
                self.assertNotIn("stopped_request", b.assets[identity])
                never_resumed(self, b)   # B, not reloaded, would follow it again: the stop on disk holds it.
                self.assertEqual(b.assets[identity]["status"], "stopped")
                reloaded = StudioLibrary(root)
                self.assertEqual((reloaded.assets[identity]["status"], reloaded.assets[identity]["stopped_request"]),
                                 ("stopped", REQUEST))
                never_resumed(self, reloaded)

    def test_a_newer_request_of_the_same_asset_is_not_stopped(self):   # Held out: the stop names one request.
        with tempfile.TemporaryDirectory() as root:
            identity, state, _handle = paused(root)
            library = StudioLibrary(root)
            video_resume.stop_following(library, library.assets[identity])
            state.write_text(json.dumps({"status": "queued", "fal": saved_handle(TEXT, NEWER)}))
            reloaded = StudioLibrary(root)
            self.assertEqual(reloaded.assets[identity]["status"], "queued")
            jobs = StudioJobs(reloaded, Fal(TEXT))
            video_resume._next_resume.clear()
            with patch.object(jobs, "resume") as resume:
                video_resume.tick(reloaded, jobs, lambda _i: binding(), lambda *a: False)
            resume.assert_called_once()


class ResultWinsTests(unittest.TestCase):
    def test_a_result_another_instance_finished_is_shown_not_hidden_by_the_stop(self):   # r6 MUST 2.
        for status, files in (("ready", ["model.glb"]), ("failed", [])):   # Held out: a failure is shown too.
            with self.subTest(status=status), tempfile.TemporaryDirectory() as root:
                identity, state, handle = paused(root)
                a = StudioLibrary(root)
                video_resume.stop_following(a, a.assets[identity])   # A stops a request B is finishing.
                finished = {"status": status, "fal": handle, "task_id": REQUEST, "files": files}
                if status == "failed":
                    finished["error"] = "fal said it failed"
                state.write_text(json.dumps(finished))
                asset = StudioLibrary(root).assets[identity]
                self.assertEqual((asset["status"], asset["files"]), (status, files))
                self.assertEqual(asset["error"], finished.get("error", ""))   # No stale stop notice beside it.

    def test_a_newer_requests_result_drops_the_old_stop_notice(self):   # r6 NIT.
        with tempfile.TemporaryDirectory() as root:
            identity, state, _handle = paused(root)
            library = StudioLibrary(root)
            video_resume.stop_following(library, library.assets[identity])
            self.assertTrue(library.assets[identity]["error"])
            state.write_text(json.dumps({"status": "ready", "fal": saved_handle(TEXT, NEWER),
                                         "files": ["model.glb"]}))
            asset = StudioLibrary(root).assets[identity]
            self.assertEqual((asset["status"], asset["error"], request_of(asset)), ("ready", "", NEWER))

    def test_the_stop_is_in_its_own_file_and_the_workers_state_is_untouched(self):   # r3's MUST stays closed.
        with tempfile.TemporaryDirectory() as root:
            identity, state, _handle = paused(root)
            before = state.read_bytes()
            library = StudioLibrary(root)
            video_resume.stop_following(library, library.assets[identity])
            self.assertEqual(state.read_bytes(), before)
            stop = json.loads((Path(root) / "outputs" / identity / STOP_FILE).read_text())
            self.assertEqual(stop, {"requests": [REQUEST]})


class StopButtonTests(unittest.TestCase):
    """r6 MUST 3: a resume may attach a worker between the dialog's draw and the click."""

    def stop_shown(self):
        tree = ast.parse((ROOT / "scripts/addons_core/angelo_agent/studio_asset_ops.py").read_text())
        node = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "_stop_shown")
        namespace = {"__package__": "angelo_agent", "request_of": request_of, "rpt_": ui_text.rpt_,
                     "RESUMABLE": fal_video.RESUMABLE}
        exec(compile(ast.Module(body=[node], type_ignores=[]), "studio_asset_ops.py", "exec"), namespace)
        return namespace["_stop_shown"], namespace

    def click(self, library, identity, action, request, active):
        function, namespace = self.stop_shown()
        jobs = SimpleNamespace(active={identity: object()} if active else {}, stopped=[])
        jobs.stop = lambda i, remote=True: jobs.stopped.append((i, remote))
        namespace.update(library=lambda: library, core=SimpleNamespace(_jobs=jobs), redraw=lambda: None)
        reports = []
        operator = SimpleNamespace(asset_id=identity, request=request, report=lambda kind, text: reports.append(kind))
        return function(operator, action == "CANCEL"), jobs.stopped, reports

    def test_each_button_does_only_what_it_said(self):
        with tempfile.TemporaryDirectory() as root:
            identity, _state, _handle = paused(root)
            library = StudioLibrary(root)
            # Stop local monitoring clicked after a resume attached a worker: never a cancel at fal.
            result, stopped, reports = self.click(library, identity, "STOP_LOCAL", REQUEST, active=True)
            self.assertEqual((result, stopped, reports), ({'CANCELLED'}, [], [{'WARNING'}]))
            # Cancel at fal clicked after the worker paused: not turned into another action.
            result, stopped, _reports = self.click(library, identity, "CANCEL", REQUEST, active=False)
            self.assertEqual((result, stopped, library.assets[identity]["status"]), ({'CANCELLED'}, [], "queued"))
            # A button drawn for an older request does nothing to the newer one.
            result, stopped, _reports = self.click(library, identity, "CANCEL", "an-older-request", active=True)
            self.assertEqual((result, stopped), ({'CANCELLED'}, []))
            # As shown: each does its own action.
            result, stopped, _reports = self.click(library, identity, "CANCEL", REQUEST, active=True)
            self.assertEqual((result, stopped), ({'FINISHED'}, [(identity, True)]))
            result, stopped, _reports = self.click(library, identity, "STOP_LOCAL", REQUEST, active=False)
            self.assertEqual((result, stopped, library.assets[identity]["status"]), ({'FINISHED'}, [], "stopped"))

    def test_both_buttons_carry_their_own_action_and_request(self):   # Source-level: the dialog's draw (bpy-free).
        source = (ROOT / "scripts/addons_core/angelo_agent/studio_asset_ops.py").read_text()
        self.assertIn('op.action, op.asset_id, op.request = "CANCEL", self.asset_id, request_of(asset)', source)
        self.assertIn('op.action, op.asset_id, op.request = "STOP_LOCAL", self.asset_id, request_of(asset)', source)


def free(outputs):
    """Whether the asset's claim can be taken (and is released again at once)."""
    try:
        studio_claims.take(outputs, {}).close()
        return True
    except FollowedElsewhere:
        return False


def revoked(*_args, **_kwargs):
    """fal refusing every read: the key was revoked (a terminal read, ``fal_video.TERMINAL_READS``)."""
    error = GenerationError("fal refused the key")
    error.status = 401
    raise error


class ClaimTests(unittest.TestCase):
    """One follower per request, across Angelos (``studio_claims``)."""

    def follow(self, library, identity, transport):
        jobs = StudioJobs(library, transport)
        with patch.object(fal_video, "POLL_SECONDS", 0):
            jobs.resume(library.assets[identity], binding())
            wait(jobs)
        return jobs

    def test_a_claim_held_by_another_follower_is_refused_and_released_with_it(self):
        with tempfile.TemporaryDirectory() as root:
            held = studio_claims.take(root, {})
            with self.assertRaises(FollowedElsewhere) as refused:
                studio_claims.take(root, {})   # Another open of the file: as another Angelo's would be.
            self.assertEqual((refused.exception.saved, refused.exception.stopped), ({}, False))
            held.close()   # As a worker ending, or its process (the OS releases it then).
            studio_claims.take(root, {}).close()

    def test_no_angelo_follows_a_request_another_is_following(self):   # r9 1, 2, 4: no second follower at all.
        with tempfile.TemporaryDirectory() as root:
            identity, _state, _handle = paused(root)
            a, b = StudioLibrary(root), StudioLibrary(root)
            reading, release = threading.Event(), threading.Event()

            def slow(url, *args, **kwargs):   # B's fal: its first read waits until A has had its turn.
                reading.set()
                release.wait(30)
                raise GenerationError("fal unreachable")   # Retried, then a pause: B's claim ends with its worker.
            b_jobs = StudioJobs(b, slow)
            b_jobs.resume(b.assets[identity], binding())
            self.assertTrue(reading.wait(30))
            never_resumed(self, a)   # A's tick: the claim is B's, so A reads nothing and starts nothing.
            self.assertEqual(a.assets[identity]["status"], "queued")
            with patch.object(fal_video, "STATUS_FAILURES", 1):   # Before B reads on: it pauses at once.
                release.set()
                wait(b_jobs)
            self.assertEqual(b_jobs.active, {})
            until(lambda: free(Path(root) / "outputs" / identity),   # It closes as B's thread ends (r10).
                  what="B's claim to end with its worker")

    def test_a_request_another_angelo_ended_is_not_followed_again(self):   # A failure never replaces a result.
        for status, files in (("ready", ["model.glb"]), ("failed", []), ("stopped", [])):
            with self.subTest(status=status), tempfile.TemporaryDirectory() as root:
                identity, _state, _handle = paused(root)
                a, b = StudioLibrary(root), StudioLibrary(root)   # A keeps its older copy: still queued.
                if status == "ready":
                    self.follow(b, identity, Fal(TEXT))   # B finishes it: model.glb saved, ready.
                else:
                    state = Path(root) / "outputs" / identity / "job-state.json"
                    state.write_text(json.dumps(dict(json.loads(state.read_text()), status=status, error="ended")))
                never_resumed(self, a)   # A's late tick, with a revoked key: it never reads fal again.
                asset = a.assets[identity]
                self.assertEqual((asset["status"], asset["files"]), (status, files))
                self.assertEqual(StudioLibrary(root).assets[identity]["status"], status)

    def test_a_result_on_disk_ends_the_request_even_when_its_ready_was_never_saved(self):   # r10 MUST 1.
        for kind, name in (("3D", "model.glb"), ("VIDEO", "video.mp4")):   # Held out: a fal video.
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as root:
                identity, state, _handle = paused(root, kind)   # Saved state still "queued": ready was never saved.
                library = StudioLibrary(root)   # Read before the file lands: its follower finds it under the claim.
                fal_video._write(Path(root) / "outputs" / identity, name, b"installed whole")   # As a worker does.
                never_resumed(self, library)   # A revoked key would have failed it; it is never read again.
                asset = library.assets[identity]
                self.assertEqual((asset["status"], asset["files"], asset["error"]), ("ready", [name], ""))
                self.assertEqual(json.loads(state.read_text())["status"], "queued")   # The worker's file untouched.

    def test_refresh_shows_an_installed_result_connected_or_not_and_after_a_stop(self):   # r11 MUST 1.
        cases = (("3D", "model.glb", "fal", False), ("VIDEO", "video.mp4", "fal", True),
                 ("VIDEO", "video.mp4", "byteplus", False))   # Held out: BytePlus, and a stop made elsewhere.
        for kind, name, provider, stopped in cases:
            with self.subTest(kind=kind, provider=provider, stopped=stopped), tempfile.TemporaryDirectory() as root:
                identity, state, _handle = paused(root, kind)
                if provider == "byteplus":   # A Seedance task on a BytePlus key: its id is the request.
                    state.write_text(json.dumps({"status": "generating", "byteplus_task": "cgt-20261201"}))
                outputs = Path(root) / "outputs" / identity
                library = StudioLibrary(root)   # Open before the result lands, as Studio is.
                if stopped:
                    video_resume.stop_following(library, library.assets[identity])
                fal_video._write(outputs, name, b"installed whole")   # Then its follower ended before saving ready.
                library.reload()   # Refresh (studio.py), with no connection bound at all.
                asset = library.assets[identity]
                self.assertEqual((asset["status"], asset["files"], asset["error"]), ("ready", [name], ""))

    @unittest.skipIf(sys.platform == "win32", environment_skip("a symbolic link needs a privilege and folder modes "
                                                               "don't hide on Windows"))
    def test_an_odd_result_path_never_stops_the_library_reload(self):   # r12 MUST 2: per asset, never followed.
        import os
        with tempfile.TemporaryDirectory() as root:
            identity, _state, _handle = paused(root)
            other = StudioLibrary(root).add("IMAGE", "a cat", "Image", status="ready")
            hidden = Path(root) / "hidden"
            (hidden / "inner").mkdir(parents=True)
            (hidden / "inner" / "model.glb").write_bytes(b"not this request's")
            (Path(root) / "outputs" / identity / "model.glb").symlink_to(hidden / "inner" / "model.glb")
            os.chmod(hidden, 0)   # A link into a folder Angelo may not read.
            try:
                library = StudioLibrary(root)
            finally:
                os.chmod(hidden, 0o700)
            self.assertEqual(library.assets[identity]["status"], "queued")   # A link is never its result.
            self.assertIn(other["id"], library.assets)   # And every other asset still loads.

    def test_a_file_put_there_any_other_way_is_never_taken_for_the_result(self):   # r13 1-2, r14 1-2: evidence.
        import os
        GENUINE = b"the provider's bytes!"
        cases = ("no receipt", "another file's receipt", "equal length, its time kept", "another request's copy")
        for case in cases:
            with self.subTest(case=case), tempfile.TemporaryDirectory() as root:
                identity, _state, handle = paused(root)
                outputs = Path(root) / "outputs" / identity
                library = StudioLibrary(root)   # Open: a stale follower would look under the claim.
                if case == "no receipt":
                    (outputs / "model.glb").write_bytes(GENUINE)
                elif case == "another file's receipt":
                    fal_video.publish(outputs, "model.glb", b"other bytes, other size")
                    (outputs / "model.glb").write_bytes(GENUINE)
                elif case == "equal length, its time kept":   # Same size and modification time, other bytes.
                    fal_video._write(outputs, "model.glb", GENUINE)
                    kept = os.stat(outputs / "model.glb")
                    (outputs / "model.glb").unlink()
                    (outputs / "model.glb").write_bytes(b"x" * len(GENUINE))
                    file_times.set_path_times(outputs / "model.glb", ns=(kept.st_atime_ns, kept.st_mtime_ns))
                else:   # Another asset's genuine result and receipt, copied in whole.
                    other, _other_state, _ = paused(root)
                    elsewhere = Path(root) / "outputs" / other
                    (elsewhere / "job-state.json").write_text(json.dumps(
                        {"status": "queued", "fal": saved_handle(TEXT, NEWER)}))
                    fal_video._write(elsewhere, "model.glb", GENUINE)
                    for name in ("model.glb", fal_video.PUBLISHED_FILE):
                        (outputs / name).write_bytes((elsewhere / name).read_bytes())
                self.assertEqual(StudioLibrary(root).assets[identity]["status"], "queued")   # Reload: not a result.
                studio_claims.take(outputs, {"fal": handle}, "3D").close()   # The claim: still pending, followed.
                self.assertEqual(library.assets[identity]["status"], "queued")

    @unittest.skipIf(sys.platform == "win32", environment_skip("folder modes don't hide on Windows"))
    def test_an_asset_folder_angelo_cannot_search_never_stops_the_reload(self):   # r13 MUST 3.
        import os
        with tempfile.TemporaryDirectory() as root:
            identity, _state, handle = paused(root)
            library = StudioLibrary(root)
            library.update(dict(library.assets[identity], fal=handle))   # Its request is in the readable record.
            other = library.add("IMAGE", "a cat", "Image", status="ready")
            outputs = Path(root) / "outputs" / identity
            os.chmod(outputs, 0)
            try:
                library = StudioLibrary(root)
            finally:
                os.chmod(outputs, 0o700)
            self.assertIn(other["id"], library.assets)
            self.assertNotEqual(library.assets[identity]["status"], "ready")

    def test_a_result_is_hashed_once_and_a_settled_one_never(self):   # Coordinator 12:50; r15 5 and 8.
        import os
        with tempfile.TemporaryDirectory() as root:
            identity, state, handle = paused(root, "VIDEO")
            outputs = Path(root) / "outputs" / identity
            clip = b"\0\0\0\x18ftypmp42 the provider's clip"
            fal_video._write(outputs, "video.mp4", clip)
            settle = lambda: [change_clock.settle(os.lstat(outputs / name))   # Past the clock's step: a cache
                              for name in ("video.mp4", fal_video.PUBLISHED_FILE)]   # may keep the verdict.
            settle()
            studio_claims._SEEN.clear()
            judged = []
            real = studio_claims._judged

            def counted(*args):
                judged.append(args[0].name)
                return real(*args)
            with patch.object(studio_claims, "_judged", side_effect=counted):
                self.assertEqual(StudioLibrary(root).assets[identity]["status"], "ready")   # Hashed once.
                self.assertEqual(StudioLibrary(root).assets[identity]["status"], "ready")   # Then only opened.
                self.assertEqual(len(judged), 1)
                kept = os.stat(outputs / "video.mp4")   # Rewritten in place, same length, its time put back:
                with open(outputs / "video.mp4", "r+b") as same_file:   # the change time moved, so judged again.
                    same_file.write(b"x" * len(clip))
                file_times.set_path_times(outputs / "video.mp4", ns=(kept.st_atime_ns, kept.st_mtime_ns))
                settle()
                self.assertNotEqual(StudioLibrary(root).assets[identity]["status"], "ready")
                self.assertNotEqual(StudioLibrary(root).assets[identity]["status"], "ready")
                self.assertEqual(len(judged), 2)   # A rejected file is not hashed again either.
            state.write_text(json.dumps({"status": "ready", "fal": handle, "files": ["video.mp4"]}))   # Settled:
            with patch.object(studio_claims, "_regular", side_effect=AssertionError("a ready asset was examined")):
                self.assertEqual(StudioLibrary(root).assets[identity]["status"], "ready")   # nothing read at all.

    @unittest.skipIf(not hasattr(os_module, "mkfifo"), environment_skip("no FIFOs on this system"))
    def test_a_receipt_that_is_a_fifo_never_hangs_a_reload(self):   # r15 3.
        import os
        with tempfile.TemporaryDirectory() as root:
            identity, _state, _handle = paused(root)
            outputs = Path(root) / "outputs" / identity
            (outputs / "model.glb").write_bytes(b"some bytes")
            os.mkfifo(outputs / fal_video.PUBLISHED_FILE)
            self.assertEqual(StudioLibrary(root).assets[identity]["status"], "queued")

    def test_a_receipt_takes_the_request_from_the_record_when_the_state_file_lags(self):   # r15 new MUST 1.
        with tempfile.TemporaryDirectory() as root:
            identity, state, handle = paused(root)
            library = StudioLibrary(root)
            library.update(dict(library.assets[identity], fal=handle))   # The pump delivered the request.
            state.write_text(json.dumps({"status": "submitting"}))   # Its later saves were refused.
            fal_video._write(Path(root) / "outputs" / identity, "model.glb", b"the provider's bytes")
            receipt = json.loads((Path(root) / "outputs" / identity / fal_video.PUBLISHED_FILE).read_text())
            self.assertEqual(receipt["request"], REQUEST)
            self.assertEqual(StudioLibrary(root).assets[identity]["status"], "ready")

    @unittest.skipIf(sys.platform == "win32" or not hasattr(os_module, "geteuid") or os_module.geteuid() == 0,
                     environment_skip("file modes don't hide a file on Windows or from the superuser"))
    def test_a_verified_result_that_becomes_unreadable_is_not_shown_ready(self):   # r14 2: a cache hit opens it.
        import os
        with tempfile.TemporaryDirectory() as root:
            identity, _state, _handle = paused(root)
            outputs = Path(root) / "outputs" / identity
            fal_video._write(outputs, "model.glb", b"the provider's bytes")
            self.assertEqual(StudioLibrary(root).assets[identity]["status"], "ready")
            os.chmod(outputs / "model.glb", 0)
            try:
                self.assertNotEqual(StudioLibrary(root).assets[identity]["status"], "ready")
            finally:
                os.chmod(outputs / "model.glb", 0o600)

    def test_the_receipt_names_the_request_the_worker_holds_when_both_files_lag(self):   # r16: no crash needed.
        with tempfile.TemporaryDirectory() as root:
            identity, state, _handle = paused(root)
            state.write_text(json.dumps({"status": "submitting"}))   # Both saves held back by a reader:
            outputs = Path(root) / "outputs" / identity             # the record has no request either.
            fal_video._write(outputs, "model.glb", b"the provider's bytes", REQUEST)
            receipt = json.loads((outputs / fal_video.PUBLISHED_FILE).read_text())
            self.assertEqual(receipt["request"], REQUEST)

    def test_a_record_whose_saves_were_all_held_takes_the_receipts_request(self):   # r17: no saved request at all.
        with tempfile.TemporaryDirectory() as root:
            identity, state, _handle = paused(root)
            state.write_text(json.dumps({"status": "submitting"}))   # The job's state and the record both held back:
            outputs = Path(root) / "outputs" / identity              # neither names the request.
            fal_video._write(outputs, "model.glb", b"the provider's bytes", REQUEST)   # The worker knew it.
            asset = StudioLibrary(root).assets[identity]
            self.assertEqual((asset["status"], asset["task_id"]), ("ready", REQUEST))   # Its request ID shown too.
            (outputs / "model.glb").write_bytes(b"an export of other bytes")   # Bytes the receipt doesn't name: no.
            self.assertNotEqual(StudioLibrary(root).assets[identity]["status"], "ready")

    def test_an_earlier_attempts_staged_copy_is_removed(self):   # r17 SHOULD: no 512 MiB copies piling up.
        with tempfile.TemporaryDirectory() as root:
            outputs = Path(root)
            (outputs / (".video.mp4." + "0123456789abcdef" * 2 + ".part")).write_bytes(b"a copy a scanner held")
            (outputs / ".video.mp4.render.part").write_bytes(b"another program's own stage")   # Never ours: kept,
            theirs = ".VIDEO.MP4." + "fedcba9876543210" * 2 + ".part"   # by case too (a helper's own names).
            (outputs / theirs).write_bytes(b"another's")
            suffix = ".video.mp4." + "00112233445566778899aabbccddeeff" + ".PART"
            (outputs / suffix).write_bytes(b"another's, its suffix in capitals")
            fal_video._write(outputs, "video.mp4", b"\0\0\0\x18ftypmp42 now")
            self.assertEqual(sorted(p.name for p in outputs.iterdir()),
                             sorted([fal_video.PUBLISHED_FILE, ".video.mp4.render.part", theirs, suffix, "video.mp4"]))

    def test_a_folder_that_cannot_be_listed_never_stops_the_install(self):   # r21: listing is best effort.
        with tempfile.TemporaryDirectory() as root:
            with patch.object(fal_video.os, "listdir", side_effect=PermissionError("listing denied")):
                fal_video._write(Path(root), "model.glb", b"the provider's bytes", REQUEST)
            self.assertEqual((Path(root) / "model.glb").read_bytes(), b"the provider's bytes")

    def test_a_read_refused_once_is_asked_again(self):   # r16 5: a held file is not remembered as no match.
        with tempfile.TemporaryDirectory() as root:
            identity, _state, _handle = paused(root)
            fal_video._write(Path(root) / "outputs" / identity, "model.glb", b"the provider's bytes")
            studio_claims._SEEN.clear()
            with patch.object(studio_claims, "_open", return_value=None):   # A program holds it for now.
                self.assertEqual(StudioLibrary(root).assets[identity]["status"], "queued")
            self.assertEqual(StudioLibrary(root).assets[identity]["status"], "ready")   # Released: shown.

    def test_the_opened_file_is_not_compared_by_change_time(self):   # r16: a Windows path's st_ctime is creation.
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "model.glb"
            path.write_bytes(b"bytes")
            stamp = studio_claims._stamp(path)
            fd = studio_claims._open(path, stamp[:3] + (stamp[3] + 1,))   # Its descriptor says another ctime.
            self.assertIsNotNone(fd)
            os_module.close(fd)
            self.assertIsNone(studio_claims._open(path, (stamp[0], stamp[1] + 1) + stamp[2:]))   # Another size: no.

    def test_a_held_staged_file_never_turns_the_pause_into_a_failure(self):   # r16 6.
        with tempfile.TemporaryDirectory() as root:
            outputs = Path(root)
            real_unlink = Path.unlink

            def held(self, *args, **kwargs):
                if self.name.endswith(".part"):
                    raise PermissionError("held by a scanner")
                return real_unlink(self, *args, **kwargs)
            refused = PermissionError("held")
            with patch.object(fal_video.shared_replace, "_WINDOWS", True), \
                    patch.object(fal_video.shared_replace, "replace", side_effect=refused), \
                    patch.object(Path, "unlink", held):
                with self.assertRaises(fal_video.MonitoringPaused):
                    fal_video._write(outputs, "video.mp4", b"never installed")

    def test_a_refused_install_leaves_no_receipt(self):   # r14 6, r15 8: only the media's rename refused.
        with tempfile.TemporaryDirectory() as root:
            outputs = Path(root)
            real = fal_video.shared_replace.replace

            def media_refused(source, target, *args, **kwargs):
                if Path(target).name == "video.mp4":
                    raise OSError("refused")
                return real(source, target, *args, **kwargs)
            with patch.object(fal_video.shared_replace, "replace", side_effect=media_refused):
                with self.assertRaises(OSError):
                    fal_video._write(outputs, "video.mp4", b"never installed")
            self.assertEqual(sorted(p.name for p in outputs.iterdir()), [])

    def test_export_never_writes_into_the_library(self):   # r12 1, r14 1: by identity, never by spelling.
        source = (ROOT / "scripts/addons_core/angelo_agent/studio_asset_ops.py").read_text()
        self.assertIn("if inside(target, library().directory):", source)
        self.assertIn('n_("Choose a folder outside the Media Studio library")', source)
        tree = ast.parse(source)
        node = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "inside")
        namespace = {"Path": Path}
        exec(compile(ast.Module(body=[node], type_ignores=[]), "studio_asset_ops.py", "exec"), namespace)
        inside = namespace["inside"]
        with tempfile.TemporaryDirectory() as root:
            library = Path(root) / "Library"
            (library / "outputs" / "a").mkdir(parents=True)
            (Path(root) / "elsewhere").mkdir()
            self.assertTrue(inside(library / "outputs" / "a" / "video.mp4", library))
            self.assertTrue(inside(library / "outputs" / "new" / "deeper" / "video.mp4", library))   # Not made yet.
            self.assertTrue(inside(Path(root) / "elsewhere" / ".." / "Library" / "x.glb", library))
            self.assertFalse(inside(Path(root) / "elsewhere" / "x.glb", library))
            if hasattr(os_module, "symlink") and sys.platform != "win32":   # A link outside, into an output folder.
                (Path(root) / "elsewhere" / "into").symlink_to(library / "outputs" / "a")
                self.assertTrue(inside(Path(root) / "elsewhere" / "into" / "x.glb", library))
            alias = Path(root) / "LIBRARY"   # A case alias: the same folder where the volume ignores case.
            if alias.exists():
                self.assertTrue(inside(alias / "outputs" / "a" / "x.glb", library))

    def test_a_record_without_a_request_is_left_as_it_is(self):   # Held out: Tripo/Meshy/image keep their status.
        with tempfile.TemporaryDirectory() as root:
            library = StudioLibrary(root)
            asset = library.add("3D", "a chair", "Tripo P2", CONNECTION, mode="tripo_api", model_id="P2-20260801",
                                status="failed")
            (library.result_directory(asset["id"]) / "model.glb").write_bytes(b"from somewhere")
            self.assertEqual(StudioLibrary(root).assets[asset["id"]]["status"], "failed")

    def test_a_late_tick_in_an_older_copy_honours_a_stop_made_elsewhere(self):   # r8 1: the check is under the claim.
        with tempfile.TemporaryDirectory() as root:
            identity, _state, _handle = paused(root)
            a, b = StudioLibrary(root), StudioLibrary(root)
            video_resume.stop_following(a, a.assets[identity])
            never_resumed(self, b)
            self.assertEqual(b.assets[identity]["status"], "stopped")

    def test_an_unreadable_stop_file_holds_the_request_until_it_can_be_read(self):   # r8 SHOULD: fails closed.
        with tempfile.TemporaryDirectory() as root:
            identity, _state, _handle = paused(root)
            (Path(root) / "outputs" / identity / STOP_FILE).write_text("{")
            library = StudioLibrary(root)
            never_resumed(self, library)
            self.assertEqual(library.assets[identity]["status"], "queued")   # Not stopped either: asked again later.

    def test_the_claim_reads_a_byteplus_task_as_its_request(self):   # Held out: BytePlus, the other resumable kind.
        with tempfile.TemporaryDirectory() as root:
            (Path(root) / "job-state.json").write_text(json.dumps({"status": "ready", "byteplus_task": "cgt-20261201"}))
            with self.assertRaises(FollowedElsewhere) as ended:
                studio_claims.take(root, {"byteplus_task": "cgt-20261201"})
            self.assertEqual(ended.exception.saved["status"], "ready")
            (Path(root) / STOP_FILE).write_text(json.dumps({"requests": ["cgt-20261201"]}))
            (Path(root) / "job-state.json").write_text(json.dumps({"status": "queued", "byteplus_task": "cgt-20261201"}))
            with self.assertRaises(FollowedElsewhere) as stopped:
                studio_claims.take(root, {"byteplus_task": "cgt-20261201"})
            self.assertTrue(stopped.exception.stopped)
            studio_claims.take(root, {"byteplus_task": "cgt-another"}).close()   # Another task: followed.

    def test_a_stale_stop_never_erases_another_requests_stop(self):   # r8 MUST: every stop is kept.
        with tempfile.TemporaryDirectory() as root:
            identity, _state, _handle = paused(root)
            library = StudioLibrary(root)
            library.keep_stop(identity, NEWER)
            library.keep_stop(identity, REQUEST)
            self.assertEqual(library.stopped_requests(identity), {NEWER, REQUEST})

if __name__ == "__main__":
    unittest.main()
