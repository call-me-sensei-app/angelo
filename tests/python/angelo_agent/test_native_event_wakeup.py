# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Event-driven main-thread wakeup (`main_wake`, `_bpy._angelo_wake_main`, `wm_angelo_wake.cc`).

Verifies:
- Coalesced thread-safe signaling from worker/provider threads.
- Native `_bpy._angelo_wake_main` / `_bpy._angelo_wake_set_timer` binding and unbinding.
- Pure-Python fallback (`main_wake.wait` + optional hook) wakes in sub-millisecond latency instead
  of waiting on the 20-100 ms fallback timer.
- `event_queue.put`, `pending_delivery.publish`, and `controller.emit` wake the main loop.
- C++ WM/BLI_timer/bpy wiring invariants remain intact.
"""

import suite_isolation  # noqa: F401  First: never see a real provider login (provider_isolation.py).
import host_waits  # noqa: E402  A completion wait's cap: only a hang reaches it.

import pathlib
import queue
import sys
import threading
import time
import types
import unittest

from angelo_agent import event_queue, main_wake

ROOT = pathlib.Path(__file__).resolve().parents[3]


class MainWakeUnitTests(unittest.TestCase):
    def setUp(self):
        main_wake._reset_for_tests(clear_native_cache=True)

    def tearDown(self):
        main_wake._reset_for_tests(clear_native_cache=True)

    def test_coalesces_concurrent_worker_wakes_until_acknowledged(self):
        hooks = []
        main_wake.set_hook(lambda: hooks.append(1))
        barrier = threading.Barrier(4)

        def worker():
            barrier.wait()
            for _ in range(50):
                main_wake.wake()

        threads = [threading.Thread(target=worker) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=host_waits.CAP_S)

        self.assertTrue(main_wake.pending())
        self.assertEqual(len(hooks), 1, "concurrent wakes must coalesce into one hook invocation")
        st = main_wake.stats()
        self.assertEqual(st["requests"], 200)
        self.assertEqual(st["coalesced"], 199)

        self.assertTrue(main_wake.acknowledge())
        self.assertFalse(main_wake.pending())
        self.assertFalse(main_wake.acknowledge())

        # Next wave fires a fresh wakeup after acknowledge.
        self.assertTrue(main_wake.wake())
        self.assertEqual(len(hooks), 2)

    def test_native_bpy_primitive_binding_and_coalescing(self):
        native_calls = []
        bound = []
        fake_bpy = types.SimpleNamespace(
            _angelo_wake_main=lambda: native_calls.append(1),
            _angelo_wake_set_timer=lambda fn: bound.append(fn),
        )
        previous = sys.modules.get("_bpy")
        sys.modules["_bpy"] = fake_bpy
        try:
            main_wake._reset_for_tests(clear_native_cache=True)
            self.assertTrue(main_wake.native_available())

            def dummy_pump():
                return 0.1

            self.assertTrue(main_wake.bind_timer(dummy_pump))
            self.assertEqual(bound, [dummy_pump])

            self.assertTrue(main_wake.wake())
            self.assertFalse(main_wake.wake())
            self.assertEqual(len(native_calls), 1)
            self.assertEqual(main_wake.stats()["native_wakes"], 1)

            main_wake.acknowledge()
            self.assertTrue(main_wake.wake())
            self.assertEqual(len(native_calls), 2)

            self.assertTrue(main_wake.unbind_timer())
            self.assertEqual(bound, [dummy_pump, None])
            self.assertFalse(main_wake.pending())
        finally:
            if previous is None:
                sys.modules.pop("_bpy", None)
            else:
                sys.modules["_bpy"] = previous

    def test_event_queue_put_wakes_sleeping_main_loop_promptly(self):
        chat = types.SimpleNamespace(events=queue.Queue(maxsize=64))
        latencies_ms = []

        for idx in range(10):
            main_wake.acknowledge()
            sent_at = [0.0]

            def push():
                time.sleep(0.002)
                sent_at[0] = time.perf_counter()
                event_queue.put(chat, "delta", {"text": f"chunk-{idx}"})

            t = threading.Thread(target=push)
            t.start()
            woken = main_wake.wait(timeout=host_waits.CAP_S)
            woke_at = time.perf_counter()
            t.join(timeout=host_waits.CAP_S)
            self.assertTrue(woken)
            latencies_ms.append((woke_at - sent_at[0]) * 1000.0)

        median_ms = sorted(latencies_ms)[len(latencies_ms) // 2]
        # Far below the 20 ms busy / 100 ms idle timer poll interval.
        self.assertLess(median_ms, 5.0, f"expected prompt wakeup, got median {median_ms:.3f} ms ({latencies_ms})")

    def test_work_arriving_mid_tick_rearms_pending(self):
        chat = types.SimpleNamespace(events=queue.Queue(maxsize=16))
        event_queue.put(chat, "delta", {"text": "before"})
        self.assertTrue(main_wake.acknowledge())
        self.assertFalse(main_wake.pending())
        # Work arriving while pump runs re-sets pending so pump returns 0.001 instead of 0.02/0.1.
        event_queue.put(chat, "delta", {"text": "during"})
        self.assertTrue(main_wake.pending())

    def test_bind_timer_reissues_wake_when_already_pending(self):
        native_calls = []
        bound = []
        fake_bpy = types.SimpleNamespace(
            _angelo_wake_main=lambda: native_calls.append(1),
            _angelo_wake_set_timer=lambda fn: bound.append(fn),
        )
        previous = sys.modules.get("_bpy")
        sys.modules["_bpy"] = fake_bpy
        try:
            main_wake._reset_for_tests(clear_native_cache=True)
            # Worker signals before bind_timer() runs.
            self.assertTrue(main_wake.wake())
            self.assertEqual(len(native_calls), 1)
            self.assertTrue(main_wake.pending())

            def dummy_pump():
                return 0.1

            # Binding the timer while already pending must re-issue native wake so the bound timer fires immediately.
            self.assertTrue(main_wake.bind_timer(dummy_pump))
            self.assertEqual(bound, [dummy_pump])
            self.assertEqual(len(native_calls), 2)
        finally:
            if previous is None:
                sys.modules.pop("_bpy", None)
            else:
                sys.modules["_bpy"] = previous

    def test_set_held_suppresses_native_wake_spin_and_resumes_on_release(self):
        native_calls = []
        bound = []
        fake_bpy = types.SimpleNamespace(
            _angelo_wake_main=lambda: native_calls.append(1),
            _angelo_wake_set_timer=lambda fn: bound.append(fn),
        )
        previous = sys.modules.get("_bpy")
        sys.modules["_bpy"] = fake_bpy
        try:
            main_wake._reset_for_tests(clear_native_cache=True)

            def dummy_pump():
                return 0.1

            main_wake.bind_timer(dummy_pump)
            self.assertEqual(bound, [dummy_pump])

            # Entering hold unbinds the native timer so modal/edit tools cannot spin pump().
            main_wake.set_held(True)
            self.assertEqual(bound, [dummy_pump, None])
            self.assertTrue(main_wake.wake())
            self.assertTrue(main_wake.pending())
            self.assertEqual(native_calls, [], "native wake must not fire while held")

            # Leaving hold rebinds the timer and fires one native wake for pending work.
            main_wake.set_held(False)
            self.assertEqual(bound, [dummy_pump, None, dummy_pump])
            self.assertEqual(len(native_calls), 1)
        finally:
            if previous is None:
                sys.modules.pop("_bpy", None)
            else:
                sys.modules["_bpy"] = previous

    def test_cpp_event_wakeup_wiring_present(self):
        wm_wake_hh = (ROOT / "source/blender/windowmanager/WM_angelo_wake.hh").read_text(encoding="utf-8")
        wm_wake_cc = (ROOT / "source/blender/windowmanager/intern/wm_angelo_wake.cc").read_text(encoding="utf-8")
        wm_window = (ROOT / "source/blender/windowmanager/intern/wm_window.cc").read_text(encoding="utf-8")
        wm_event = (ROOT / "source/blender/windowmanager/intern/wm_event_system.cc").read_text(encoding="utf-8")
        bli_timer = (ROOT / "source/blender/blenlib/intern/BLI_timer.cc").read_text(encoding="utf-8")
        bpy_wake = (ROOT / "source/blender/python/intern/bpy_angelo_wake.cc").read_text(encoding="utf-8")
        bpy_cc = (ROOT / "source/blender/python/intern/bpy.cc").read_text(encoding="utf-8")

        self.assertIn("WM_angelo_wake_main()", wm_wake_hh)
        self.assertIn("state->pending.exchange(true", wm_wake_cc)
        self.assertIn("new (std::nothrow) AngeloWakeState()", wm_wake_cc)
        # Auto-reset, never reset by hand: a manual-reset event a late worker's SetEvent left signalled with nothing
        # pending made the main loop's wait return at once, forever (100% CPU; 2.3.0 Windows audit, AUD-W4-03).
        self.assertIn("wake_event(CreateEventW(nullptr, FALSE, FALSE, nullptr))", wm_wake_cc)
        self.assertNotIn("ResetEvent(", wm_wake_cc)
        self.assertIn("WM_angelo_sleep_or_wake_us(sleep_us)", wm_window)
        self.assertIn("WM_angelo_wake_consume_for_timers()", wm_event)
        self.assertIn("BLI_timer_wake_now(", bli_timer)
        self.assertIn("BPY_angelo_wake_main", bpy_wake)
        self.assertIn("Py_INCREF", bpy_wake)
        self.assertIn('"_angelo_wake_main"', bpy_cc)
        self.assertIn('"_angelo_wake_set_timer"', bpy_cc)


if __name__ == "__main__":
    unittest.main()
