# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A ``guard_work.Pool`` worker keeps nothing of a job it finished (guard_work._run_next).

Maintainer's audit of F5final16: an idle worker kept its last job and future while it waited for the next, so a
texture set's channels stayed alive after the write queue counted them freed (test_native_bake_maps_memory has the
set itself). Here the pool alone: a finished job's arguments are collectable while the worker idles; a failed job's
frames, and those of the exceptions it chains (cause and context both), drop their locals; an exception whose
attributes raise still settles its future, and the worker carries on.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import gc
import sys
import unittest
import weakref
from pathlib import Path
from unittest import mock

import host_waits  # Waits on the work's own signal, capped only against a hang.

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
from angelo_agent import guard_work  # noqa: E402


class Held:
    """Something a job holds, watched by a weak reference."""


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.pool = guard_work.Pool(1, "test-release")
        self.addCleanup(self.pool.shutdown, wait=False)

    def released(self, refs, what):
        def gone():
            gc.collect()
            return all(ref() is None for ref in refs)
        host_waits.until(gone, what=what)
        self.assertTrue(all(thread.is_alive() for thread in self.pool._threads), "the worker idles, not ended")

    def test_a_finished_jobs_arguments_and_result_are_collectable_while_the_worker_idles(self):
        argument, result = Held(), Held()
        refs = [weakref.ref(argument), weakref.ref(result)]
        future = self.pool.submit(lambda held: result, argument)
        self.assertIs(future.result(timeout=host_waits.CAP_S), result)
        del argument, result, future
        self.released(refs, "the finished job's release")

    def test_a_failed_jobs_frames_and_its_chained_exceptions_keep_no_locals(self):
        """Each probe lives in a frame reached through one link only: the outer error's cause (raised outside every
        handler, so it has no context), and that cause's context. Read with ``future.exception`` (``assertRaises``
        would detach the traceback and prove nothing)."""
        refs = []

        def context_frame():
            held = Held()
            refs.append(weakref.ref(held))
            raise ValueError("context")

        def cause_frame():
            held = Held()
            refs.append(weakref.ref(held))
            raise KeyError("cause")

        def fails():
            try:
                try:
                    context_frame()
                except ValueError:
                    cause_frame()
            except KeyError as error:
                cause = error
            raise RuntimeError("outer") from cause
        future = self.pool.submit(fails)
        error = future.exception(timeout=host_waits.CAP_S)
        self.assertIsInstance(error, RuntimeError)
        self.assertIsNone(error.__context__, "the cause is reachable through __cause__ only")
        self.assertIsInstance(error.__cause__, KeyError)
        self.assertIsInstance(error.__cause__.__context__, ValueError)
        self.assertIsNotNone(error.__cause__.__traceback__, "the traceback stays for a log")
        del error
        self.released(refs, "the chained frames' locals")

    def test_an_exceptions_own_overrides_are_never_read_and_its_future_settles(self):
        """BaseException's own descriptors are read, never a subclass's properties."""
        calls = []

        class Odd(Exception):
            @property
            def __traceback__(self):
                calls.append("__traceback__")
                raise KeyboardInterrupt()

            @property
            def __cause__(self):
                calls.append("__cause__")
                raise RuntimeError("unreadable")

            @property
            def __context__(self):
                calls.append("__context__")
                return None

        def odd():
            raise Odd()
        self.assertIsInstance(self.pool.submit(odd).exception(timeout=host_waits.CAP_S), Odd)
        self.assertEqual(calls, [], "no override was read")
        self.assertEqual(self.pool.submit(lambda: 7).result(timeout=host_waits.CAP_S), 7, "the worker carries on")

    def test_a_clean_up_that_fails_never_stops_the_error_or_the_worker(self):
        """Out of memory while capturing the traceback, or while clearing it afterwards: the job's own error is
        published and the worker takes the next job (review of 9f2e536af51)."""
        def out_of_memory(*_args):
            raise MemoryError()
        for helper in ("_tracebacks", "_clear_frames"):
            with self.subTest(helper=helper):
                with mock.patch.object(guard_work, helper, out_of_memory):
                    pool = guard_work.Pool(1, "test-clean-up")   # Its worker binds the helper as it starts:
                    self.addCleanup(pool.shutdown, wait=False)
                    self.assertEqual(pool.submit(lambda: 0).result(timeout=host_waits.CAP_S), 0)   # it started.

                def fails():
                    raise ValueError("original")
                error = pool.submit(fails).exception(timeout=host_waits.CAP_S)
                self.assertIsInstance(error, ValueError)
                self.assertEqual(str(error), "original")
                self.assertEqual(pool.submit(lambda: 7).result(timeout=host_waits.CAP_S), 7, "the worker goes on")

    def test_the_future_is_settled_before_the_job_lets_go_of_anything(self):
        """Letting go of a job's item, or clearing a failed job's frames, can run a destructor that waits for the
        job's own future: it must already be settled (review of 87db83c93cc), on success and on failure. The job waits
        until the test has let go of its own reference, so only the worker's release can run the destructor; a probe
        only the failing frame owns watches the frame clearing too."""
        import threading
        for fails in (False, True):
            with self.subTest(fails=fails):
                seen, go = [], threading.Event()

                class Watches:
                    def __init__(self, what):
                        self.what = what

                    def __del__(self):
                        seen.append((self.what, self.future.done()))

                watches = Watches("item")

                def job(holder):
                    go.wait(host_waits.CAP_S)
                    if fails:
                        probe = Watches("frame")
                        probe.future = holder.future
                        raise ValueError("failed")
                    return 1
                future = watches.future = self.pool.submit(job, watches)
                del watches
                go.set()
                future.exception(timeout=host_waits.CAP_S)
                expected = [("item", True)] + ([("frame", True)] if fails else [])
                host_waits.until(lambda: len(seen) == len(expected), what="the job's release")
                self.assertEqual(sorted(seen), sorted(expected), "settled before anything was let go")
                future = None

if __name__ == "__main__":
    unittest.main()
