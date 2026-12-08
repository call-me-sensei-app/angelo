# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""marble_frames.reuse with the status line's clock counter: a kept picture without a key is drawn again, never a crash.

The signed 1.0.4 build raised in the chat's draw callback (``current[:-1] == entry["key"][:-1]`` with a kept picture
whose key was still None, test_blender_turn_recovery at Mac 1 baseline), so that frame was not drawn. Dependency-free:
``bpy``, ``ui`` and ``chat_view`` are stand-ins; ``key`` and ``_wait`` are patched.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import contextlib
import importlib.util
import sys
import time
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))


class ReuseWithTheClock(unittest.TestCase):
    def setUp(self):
        added = "bpy" not in sys.modules
        if added:
            sys.modules["bpy"] = types.ModuleType("bpy")
            self.addCleanup(sys.modules.pop, "bpy", None)
        import angelo_agent
        from angelo_agent import marble_frames
        self.frames = marble_frames
        self.ui = SimpleNamespace(_controller=object())
        self.chat = SimpleNamespace(_views={})
        stubs = {"angelo_agent.ui": self.ui, "angelo_agent.chat_view": self.chat}
        patcher = mock.patch.dict(sys.modules, stubs)
        patcher.start()
        self.addCleanup(patcher.stop)
        for name, stub in (("ui", stubs["angelo_agent.ui"]), ("chat_view", stubs["angelo_agent.chat_view"])):
            attribute = mock.patch.object(angelo_agent, name, stub, create=True)
            attribute.start()
            self.addCleanup(attribute.stop)
        self.addCleanup(marble_frames._kept.clear)
        self.addCleanup(marble_frames._requested.clear)
        self.area, self.region = SimpleNamespace(as_pointer=lambda: 7, session_uid=7), SimpleNamespace(width=10, height=10)

    def reuse(self, kept, current):
        frames = self.frames
        frames._requested.add(7)
        frames._kept[7] = {"offscreen": None, "size": (10, 10), "key": kept, "at": time.monotonic(), "places": []}
        before = frames.stats["clock"]
        with mock.patch.object(frames, "_wait", return_value=object()), \
                mock.patch.object(frames, "key", return_value=current):
            drawn = frames.reuse(self.area, self.region)
        return drawn, frames.stats["clock"] - before

    def test_a_kept_picture_without_a_key_is_drawn_again_not_a_crash(self):
        self.assertEqual(self.reuse(None, ("size", "version", "1m 9s · ")), (False, 0))
        self.assertEqual(self.reuse(None, None), (False, 0))

    def test_an_error_in_reuse_is_a_full_draw_not_a_crashed_chat(self):
        self.addCleanup(setattr, self.frames, "last_error", None)
        with mock.patch.object(self.frames, "_reuse", side_effect=TypeError("boom")):
            self.assertFalse(self.frames.reuse(self.area, self.region))
        self.assertIn("boom", self.frames.last_error)
        self.assertEqual(self.reuse(("a", "b"), ("a", "b")), (False, 0), "reuse stays off after a failure")
        host = (Path(self.frames.__file__).parent / "marble_host.py").read_text(encoding="utf-8")
        self.assertIn("controller is None or last_error is not None:", host, "and a running wait ends with it")

    def test_only_a_changed_status_line_counts_as_the_clocks_refresh(self):
        self.assertEqual(self.reuse(("size", "version", "1m 9s · "), ("size", "version", "1m 10s · ")), (False, 1))
        self.assertEqual(self.reuse(("size", "version", "1m 9s · "), ("size", "other", "1m 10s · ")), (False, 0))
        self.assertEqual(self.reuse(("size", "version", "1m 9s · "), None), (False, 0))

    def test_a_due_tip_changes_the_picture_once_then_reuses_and_renews(self):
        import angelo_agent
        from angelo_agent import canvas_controls, live_progress, scissor_rect, window_tips

        now = time.monotonic()
        hover = ("add", None)
        state = self.chat._views[7] = {"hover": hover, "hit_labels": {hover: "Add"}, "hover_since": now}
        self.chat.ui_scale, self.chat._font, self.chat._scroll = lambda: 2.0, 0, {}
        self.area.spaces = SimpleNamespace(active=SimpleNamespace(history=[], font_size=14))
        controller = self.ui._controller = SimpleNamespace(
            pending={}, state={"id": "chat"}, version=0, status="working", attachments=[])
        wait = SimpleNamespace(hero_size=lambda t: 1.0)
        job_ui = SimpleNamespace(_shown={})
        frames = self.frames
        with mock.patch.dict(sys.modules, {"angelo_agent.job_ui": job_ui}), \
                mock.patch.object(angelo_agent, "job_ui", job_ui, create=True), \
                mock.patch.object(live_progress, "lead", return_value="Working"), \
                mock.patch.object(frames, "_wait", return_value=wait), \
                mock.patch.object(frames, "time", SimpleNamespace(monotonic=lambda: now + canvas_controls.TIP_DELAY + .1,
                                                                  perf_counter=lambda: now)), \
                mock.patch.object(frames, "_blit") as blit, \
                mock.patch.object(scissor_rect, "host", contextlib.nullcontext), \
                mock.patch.object(frames.marble_draw, "replay"), \
                mock.patch.object(window_tips, "renew", return_value=True) as renew:
            due_at = now + canvas_controls.TIP_DELAY + .1
            before = frames.key(self.area, self.region, controller, state, wait, now)
            after = frames.key(self.area, self.region, controller, state, wait, due_at)
            self.assertIsNotNone(after, "a painted tooltip is reusable")
            self.assertNotEqual(after, before)
            just_painted = frames.key(self.area, self.region, controller, state, wait, due_at, drawn=True)
            self.assertEqual(just_painted, before, "a delay expiring after paint cannot change the kept picture")
            entry = frames._kept[7] = {"size": (10, 10), "at": now, "key": before, "offscreen": None, "places": []}
            frames.request(self.area)
            self.assertFalse(frames.reuse(self.area, self.region), "the newly due label changes the picture")
            blit.assert_not_called()
            entry["key"] = after
            frames.request(self.area)
            self.assertTrue(frames.reuse(self.area, self.region), "a canvas label rides in the texture")
            renew.assert_not_called()

            entry["tip"] = object()
            frames.request(self.area)
            self.assertTrue(frames.reuse(self.area, self.region), "a native tooltip renews with the same texture")
            renew.assert_called_once_with(entry["tip"])
            self.assertEqual(blit.call_count, 2)

            renew.return_value = False
            frames.request(self.area)
            self.assertFalse(frames.reuse(self.area, self.region), "a refused renewal falls back to layout")
            self.assertEqual(blit.call_count, 2)

    def test_a_timer_requested_full_draw_updates_pacing(self):
        frames = self.frames
        for plain in (True, False):
            with self.subTest(plain=plain), \
                    mock.patch.object(frames, "keep", return_value=contextlib.nullcontext()), \
                    mock.patch.object(frames, "frame_cost", 0.000125), \
                    mock.patch.object(frames.time, "perf_counter", side_effect=[1.0, 1.03125]):
                frames.begin_tick()
                frames.request(self.area)
                draw = mock.Mock()
                frames.run(self.area, self.region, SimpleNamespace(plain=lambda: plain), draw)
                draw.assert_called_once_with()
                self.assertAlmostEqual(frames.frame_cost, 0.03125)
                self.assertNotIn(self.area.as_pointer(), frames._requested)


    def test_draws_from_one_timer_request_share_the_pacing_sample(self):
        frames = self.frames
        for full_first in (True, False):
            with self.subTest(full_first=full_first), mock.patch.object(frames, "frame_cost", 0.001):
                frames.begin_tick()
                draws = [(0.03125, True), (0.002, False)]
                for spent, full in draws if full_first else reversed(draws):
                    frames._record_draw(spent, full=full)
                self.assertAlmostEqual(frames.frame_cost, 0.03325)
                frames.begin_tick()
                frames._record_draw(0.001, full=False)
                frames._record_draw(0.002, full=False)
                self.assertAlmostEqual(frames.frame_cost, 0.8 * 0.03325 + 0.2 * 0.003)

    def test_the_next_timer_interval_includes_a_full_and_a_reused_chat_in_either_order(self):
        import angelo_agent
        from angelo_agent import live_progress, marble_wait, scissor_rect

        # Use the real scheduler with a private host instance so the clock and bpy double cannot leak.
        frames = self.frames
        spec = importlib.util.spec_from_file_location("angelo_agent._waiting_pacing_host_test",
                                                     Path(frames.__file__).with_name("marble_host.py"))
        host = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(host)
        self.chat._enabled = True
        self.ui._controller = SimpleNamespace(state={"id": "turn"})
        wait = SimpleNamespace(reduced=False, next_frame=lambda now: 0.0)
        tracker = SimpleNamespace(end=mock.Mock(), update=lambda *args: wait, waits={})
        console = SimpleNamespace(is_chat=lambda area: True)
        full, reused = self.area, SimpleNamespace(as_pointer=lambda: 8, session_uid=8)
        windows = [SimpleNamespace(screen=SimpleNamespace(areas=[area])) for area in (full, reused)]
        manager = SimpleNamespace(windows=windows)
        bpy = SimpleNamespace(context=SimpleNamespace(window_manager=manager))
        full_seconds, reused_seconds = 0.0015, 0.000375
        expected_interval = (full_seconds + reused_seconds) / marble_wait.MAX_SHARE
        full_host = SimpleNamespace(plain=lambda: False)
        reused_host = SimpleNamespace(plain=lambda: True)
        picture = mock.sentinel.cached_chat_picture

        for draw_order in ((full, reused), (reused, full)):
            with self.subTest(first=draw_order[0].as_pointer()), contextlib.ExitStack() as patches:
                scheduled = []
                now = cpu = 0.0

                def spend(seconds):
                    nonlocal cpu
                    cpu += seconds

                for area in (full, reused):
                    area.regions = [SimpleNamespace(type='WINDOW', tag_redraw=lambda area=area: scheduled.append(area))]
                cached = {reused.as_pointer(): {"size": (10, 10), "key": "picture", "at": now,
                                               "offscreen": picture, "places": []}}
                patches.enter_context(mock.patch.object(angelo_agent, "console", console, create=True))
                patches.enter_context(mock.patch.multiple(host, bpy=bpy, ready=True, tracker=tracker,
                    time=SimpleNamespace(monotonic=lambda: now), _last_frame=-1e9))
                patches.enter_context(mock.patch.object(host, "paused", return_value=None))
                patches.enter_context(mock.patch.object(live_progress, "started", return_value=None))
                patches.enter_context(mock.patch.multiple(
                    frames, frame_cost=0.0, _tick_cost=0.0, _previous_cost=0.0, _tick_has_full_draw=False,
                    _requested=set(), _kept=cached, stats=dict(frames.stats), last_error=None,
                    time=SimpleNamespace(monotonic=lambda: now, perf_counter=lambda: cpu)))
                patches.enter_context(mock.patch.object(frames, "_wait", return_value=wait))
                patches.enter_context(mock.patch.object(frames, "key", return_value="picture"))
                patches.enter_context(mock.patch.object(frames, "keep", side_effect=lambda *args: contextlib.nullcontext()))
                blit = patches.enter_context(
                    mock.patch.object(frames, "_blit", side_effect=lambda *args: spend(reused_seconds)))
                patches.enter_context(mock.patch.object(frames.marble_draw, "replay"))
                patches.enter_context(mock.patch.object(scissor_rect, "host", contextlib.nullcontext))

                first_interval = host._step()
                self.assertEqual(first_interval, marble_wait.MIN_REDRAW_INTERVAL)
                self.assertEqual(scheduled, [full, reused])
                full_paint = mock.Mock(side_effect=lambda: spend(full_seconds))
                reused_paint = mock.Mock()
                for area in draw_order:
                    if area is full:
                        frames.run(area, self.region, full_host, full_paint)
                    else:
                        frames.run(area, self.region, reused_host, reused_paint)
                full_paint.assert_called_once_with()
                reused_paint.assert_not_called()
                blit.assert_called_once_with(picture, self.region.width, self.region.height)
                self.assertFalse(frames._requested)
                scheduled.clear()

                now = first_interval
                self.assertAlmostEqual(host._step(), expected_interval - first_interval)
                self.assertFalse(scheduled, "A wake before the measured interval must defer redraw")
                now = expected_interval + 1e-9
                self.assertAlmostEqual(host._step(), expected_interval)
                self.assertEqual(scheduled, [full, reused])
                self.assertIsNone(host.last_error)

    def test_diagnostic_draws_restore_the_live_sample_and_requests(self):
        import chat_waiting_measure as gauge

        frames = self.frames
        area = self.area.as_pointer()
        live_pacing = (0.004, 0.003, 0.002, True)

        for marble, fail in ((True, False), (False, False), (True, True)):
            with self.subTest(marble=marble, fail=fail):
                samples = []

                def redraw(**_kwargs):
                    samples.append((set(frames._requested), frames._tick_cost, frames._previous_cost))
                    if marble:
                        frames._record_draw(0.001, full=False)
                    if fail:
                        raise RuntimeError("redraw failed")

                def observe(_window, draw):
                    draw()
                    return {"CONSOLE/WINDOW": 1.0}

                bpy = SimpleNamespace(context=SimpleNamespace(temp_override=lambda **kwargs: contextlib.nullcontext()),
                                      ops=SimpleNamespace(wm=SimpleNamespace(redraw_timer=redraw)))
                with mock.patch.multiple(frames, frame_cost=live_pacing[0], _tick_cost=live_pacing[1],
                        _previous_cost=live_pacing[2], _tick_has_full_draw=live_pacing[3], _requested={area + 1}), \
                        mock.patch.multiple(gauge, bpy=bpy, regions_drawn=observe, thread_cpu=lambda: 0.0):
                    if fail:
                        with self.assertRaisesRegex(RuntimeError, "redraw failed"):
                            gauge.frame_cost(None, self.area, self.region, marble, count=2)
                    else:
                        gauge.frame_cost(None, self.area, self.region, marble, count=2)
                    self.assertEqual(len(samples), 1 if fail else 3)
                    self.assertEqual(samples[0][2], 0.0, "Diagnostics start their own pacing estimate")
                    self.assertEqual([(requested, tick_cost) for requested, tick_cost, _ in samples],
                                     [({area} if marble else set(), 0.0)] * len(samples))
                    self.assertEqual((frames.frame_cost, frames._tick_cost, frames._previous_cost,
                                      frames._tick_has_full_draw), live_pacing)
                    self.assertEqual(frames._requested, {area + 1})


if __name__ == "__main__":
    unittest.main()
