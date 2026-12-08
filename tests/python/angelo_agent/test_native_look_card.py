# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Camera Look card without Blender (``look_card``): its layout (the presets but Clean, breathing only where the
look's lens breathes, Match Exposure's shutter and ISO and the stops they make, Take Off only with a look on), the
request it hands ``look_system.apply`` (Clean takes the look off; exposure as ``look_spec.exposure_stops`` reads it),
the result, and layouts that fit with no overlapping controls. Contract: doc/angelo/camera_look.rst, "The card".
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import importlib
import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
import angelo_agent  # noqa: E402
from angelo_agent import card_kit as kit, look_card, look_spec  # noqa: E402
from notices_fakes import Notices  # noqa: E402


class FakeView:
    _font, _mono = 1, 2

    @staticmethod
    def measure(text, size, font):
        return len(text) * size * (0.60 if font == 2 else 0.52)

    def wrap(self, value, width, size, font):
        out, offset = [], 0
        for paragraph in value.split("\n"):
            line = ""
            for word in paragraph.split(" "):
                trial = (line + " " + word) if line else word
                if line and self.measure(trial, size, font) > width:
                    out.append((line + " ", offset))
                    offset += len(line) + 1
                    line = word
                else:
                    line = trial
            out.append((line, offset))
            offset += len(line) + 1
        return tuple(out)


VIEW = FakeView()


class Host:
    def __init__(self):
        self.closed = None

    def redraw(self):
        pass

    def close(self, how="done"):
        self.closed = how

    def after(self, seconds, function):
        pass

    def window(self):
        return None


def hits(plan, action=None):
    return [(value, rect) for rect, name, value in plan.hits if action is None or name == action]


def texts(plan):
    """The words the card draws: its text, and its kit controls' (a notice's title and body)."""
    words = []
    for op in plan.ops:
        if op[0] in {"text", "mono"}:
            words.append(op[1])
        elif op[0] == "kit":
            words.extend(str(op[3][key]) for key in ("title", "body", "label", "caption") if op[3].get(key))
    return " ".join(words)


EDGE = 1e-6   # Controls that only touch (a segmented control's neighbours) do not overlap.
OVERLAY = {"preset"}   # The open Look list's options: a popover drawn over the content, whose hits win.


def overlap(a, b):
    return (a[0] < b[0] + b[2] - EDGE and b[0] < a[0] + a[2] - EDGE and a[1] < b[1] + b[3] - EDGE
            and b[1] < a[1] + a[3] - EDGE)


class LayoutTests(unittest.TestCase):
    def layout(self, card, region=(1200, 900), scale=1.0):
        plan = card.layout(VIEW, region[0], region[1], scale, kit.UiState())
        x, y, w, h = plan.card
        self.assertGreaterEqual(x, 0)
        self.assertLessEqual(x + w, region[0] + 1e-6)
        rects = [rect for rect, name, _value in plan.hits if name not in OVERLAY]
        for index, first in enumerate(rects):
            for second in rects[index + 1:]:
                self.assertFalse(overlap(first, second), (first, second))
        return plan

    def test_without_a_camera_it_says_how_to_start(self):
        plan = self.layout(look_card.LookCard(None))
        self.assertIn("Add a camera", texts(plan))
        self.assertEqual(hits(plan, "apply"), [])

    def test_presets_breathing_and_take_off(self):
        card = look_card.LookCard("Camera", 2.8)
        plan = self.layout(card)
        self.assertTrue(hits(plan, "apply"))
        self.assertEqual(hits(plan, "take_off"), [])   # No look on the scene yet.
        card.act("preset_open", None, Host())
        options = [value for value, _ in hits(self.layout(card), "preset")]
        self.assertEqual(options, [name for name in look_spec.PRESETS if name != "CLEAN"])
        card.act("preset", "NOIR", Host())
        self.assertFalse(card.breathes())   # Noir's lens does not breathe: the toggle is off and disabled.
        self.assertEqual(hits(self.layout(card), "breathing"), [])
        card.act("preset", "ANAMORPHIC", Host())
        self.assertTrue(hits(self.layout(card), "breathing"))
        self.assertTrue(hits(self.layout(look_card.LookCard("Camera", 2.8, applied="NOIR")), "take_off"))
        self.assertEqual(look_card.LookCard("Camera", 2.8, applied="NOIR").preset, "NOIR")

    def test_match_exposure_shows_shutter_iso_and_stops(self):
        card = look_card.LookCard("Camera", 4.0)
        self.assertEqual(hits(self.layout(card), "iso"), [])
        card.act("match", None, Host())
        plan = self.layout(card)
        self.assertEqual([v for v, _ in hits(plan, "iso")], [str(n) for n in look_card.ISOS])
        self.assertEqual([v for v, _ in hits(plan, "shutter")], [str(n) for n in look_card.SHUTTERS])
        self.assertIn("Lit for f/4", texts(plan))
        self.assertIn("+0.0 stops", texts(plan))
        card.act("iso", "400", Host())
        card.act("shutter", "100", Host())
        self.assertAlmostEqual(card.stops(), 1.0)   # Two stops of ISO, one less of shutter.
        self.assertIn("+1.0 stops", texts(self.layout(card)))

    def test_small_regions_and_scales_fit(self):
        card = look_card.LookCard("Camera", 2.8, applied="VINTAGE")
        card.act("match", None, Host())
        for region, scale in (((900, 760), 1.0), ((1400, 1100), 1.5), ((760, 620), 0.8)):
            self.layout(card, region, scale)

    def test_the_result_names_the_look_and_stages(self):
        card = look_card.LookCard("Camera", 2.8)
        card.phase, card.receipt = "done", {"preset": "VINTAGE", "camera": "Camera", "group": "Angelo Look",
                                            "stages": ["lens", "vignette", "grain"]}
        plan = card.layout(VIEW, 1200, 900, 1.0, kit.UiState())
        self.assertIn("Vintage look on Camera", texts(plan))
        self.assertIn("Lens, Vignette, Grain", texts(plan))


class RequestTests(unittest.TestCase):
    def test_request_follows_the_choices(self):
        card = look_card.LookCard("Camera", 5.6)
        card.act("preset", "VINTAGE", Host())
        self.assertEqual(card.request(), {"preset": "VINTAGE", "breathing": 0.0, "show_in_viewport": True,
                                          "exposure": None})
        card.act("breathing", None, Host())
        card.act("show", None, Host())
        card.act("match", None, Host())
        card.act("iso", "200", Host())
        request = card.request()
        self.assertEqual(request["breathing"], look_spec.PRESETS["VINTAGE"]["camera"]["breathing"])
        self.assertFalse(request["show_in_viewport"])
        self.assertAlmostEqual(look_spec.exposure_stops(request["exposure"], 5.6), 1.0)
        self.assertEqual(card.request("CLEAN"), {"preset": "CLEAN"})

    def test_close_closes(self):
        host = Host()
        look_card.LookCard("Camera").act("close", None, host)
        self.assertEqual(host.closed, "closed")

    def test_every_preset_and_stage_has_a_label(self):
        self.assertEqual(set(look_card.PRESET_LABELS), set(look_spec.PRESETS))
        self.assertEqual(set(look_card.STAGE_LABELS), set(look_spec.ORDER))


def _event(kind, value='NOTHING', x=0, y=0):
    return SimpleNamespace(type=kind, value=value, mouse_x=x, mouse_y=y, mouse_prev_y=y, shift=False)


class _ScanDropped(RuntimeError):
    """Stand-in for ``_bpy._angelo_driver_scan.ScanDropped`` on the host."""


class _WaitingCard(kit.BaseCard):
    kind, priority, modal, cancel_action, default_action, outside_dismisses = "update", 10, False, "close", None, False

    def layout(self, view, region_w, region_h, scale, ui):
        return kit.Plan(card=(100, 100, 200, 100))

    def act(self, action, value, host):
        if action == "close":
            host.close("closed")


class CardClickTests(unittest.TestCase):
    """Real card clicks through ``card_host.ANGELO_OT_card_host.modal`` into ``look_card`` and ``look_scan.one_scan``."""

    def setUp(self):
        had_scan = hasattr(angelo_agent, "look_scan")
        prior_scan = getattr(angelo_agent, "look_scan", None)
        self.notices = Notices(chat_view=SimpleNamespace(_views={}))
        self.n = self.notices.__enter__()
        self.addCleanup(self._restore_scan, had_scan, prior_scan)
        self.addCleanup(self.notices.__exit__, None, None, None)
        self.host = self.n.card_host
        self.wm = self.n.bpy.context.window_manager
        self.window = self.wm.windows[0]
        self.camera = SimpleNamespace(name="Camera", type='CAMERA', session_uid=42)
        self.scene = SimpleNamespace(name="Scene", objects=[self.camera])
        self.window.scene = self.scene
        self.n.bpy.context.scene = self.scene
        self.n.bpy.data.objects = [self.camera]
        self.undo_pushes = []
        self.n.bpy.ops.ed = SimpleNamespace(
            undo_push=lambda message="": self.undo_pushes.append(message) or {'FINISHED'})
        self.context = SimpleNamespace(window=self.window, window_manager=self.wm)
        self.host._queue.clear()
        self.host.history.clear()
        self.n.bpy.ops.angelo.card_host = self._invoke

        sys.modules.pop("angelo_agent.look_scan", None)
        self.scan = importlib.import_module("angelo_agent.look_scan")
        self.scan._DROPPED = _ScanDropped
        self.scan._SCOPE.clear()

        self.applied = []
        stub_system = types.ModuleType("angelo_agent.look_system")
        stub_system.LookError = look_spec.LookError

        @self.scan.one_scan
        def _apply(scene, camera, preset="CLEAN", **kwargs):
            self.applied.append((scene.name, camera.name, preset, kwargs))
            if preset == "CLEAN":
                return {"cleared": True, "camera": camera.name, "group": None}
            return {"preset": preset, "camera": camera.name, "group": "Angelo Look", "stages": ["lens", "vignette"]}

        stub_system.apply = _apply
        sys.modules["angelo_agent.look_system"] = stub_system
        had_system = hasattr(angelo_agent, "look_system")
        prior_system = getattr(angelo_agent, "look_system", None)
        angelo_agent.look_system = stub_system
        self.addCleanup(self._restore_attr, "look_system", had_system, prior_system)
        self.look_system = stub_system

    @staticmethod
    def _restore_attr(name, had, prior):
        if had:
            setattr(angelo_agent, name, prior)
        elif hasattr(angelo_agent, name):
            delattr(angelo_agent, name)

    def _restore_scan(self, had, prior):
        self.scan._SCOPE.clear()
        self._restore_attr("look_scan", had, prior)

    def _invoke(self, mode):
        self.operator = self.host.ANGELO_OT_card_host()
        return self.operator.invoke(self.context, _event('NONE'))

    def _relayout(self):
        if self.host._active is not None:
            card = self.host._active.card
            self.host._active.plan = card.layout(VIEW, 1200, 800, 1.0, self.host._active.ui)

    def show(self, card):
        self.host.request(card)
        self.assertTrue(self.host.pump(lambda: True))
        self._relayout()
        return card

    def click(self, action, value=None):
        plan = self.host._active.plan
        rect = next((r for r, name, val in reversed(plan.hits)
                     if name == action and (value is None or val == value)), None)
        self.assertIsNotNone(rect, f"no hit rect for {action!r} {value!r}")
        x, y = rect[0] + rect[2] / 2, rect[1] + rect[3] / 2
        press = self.operator.modal(self.context, _event('LEFTMOUSE', 'PRESS', x, y))
        release = self.operator.modal(self.context, _event('LEFTMOUSE', 'RELEASE', x, y))
        self._relayout()
        return press, release

    def test_apply_click_keeps_card_interactive_and_retryable_when_scan_raises(self):
        calls = []

        class FailingOnce:
            @staticmethod
            def scan():
                calls.append(1)
                if len(calls) == 1:
                    raise RuntimeError("the add-on's own error")
                return []

        self.scan._native = FailingOnce
        card = self.show(look_card.LookCard("Camera", 2.8, camera_uid=42))
        self.assertEqual(self.click("apply"), ({'RUNNING_MODAL'}, {'RUNNING_MODAL'}))
        self.assertIs(self.host.active_card(), card)
        self.assertEqual(card.phase, "compose")
        self.assertTrue(card.modal)
        self.assertIn("RuntimeError", card.error)
        self.assertIn("the add-on's own error", card.error)
        self.assertIn("the add-on's own error", texts(self.host._active.plan))
        self.assertEqual(self.applied, [])
        self.assertEqual(self.scan._SCOPE, [])

        # Retry succeeds on the same card once the scan succeeds.
        self.assertEqual(self.click("apply"), ({'RUNNING_MODAL'}, {'RUNNING_MODAL'}))
        self.assertEqual(card.phase, "done")
        self.assertEqual(card.error, "")
        self.assertEqual(len(self.applied), 1)
        self.assertEqual(self.undo_pushes, ["Camera Look"])

    def test_apply_click_error_stays_dismissible_and_unblocks_the_queue(self):
        class Failing:
            @staticmethod
            def scan():
                raise RuntimeError("the add-on's own error")

        self.scan._native = Failing
        card = self.show(look_card.LookCard("Camera", 2.8, camera_uid=42))
        waiting = _WaitingCard()
        self.host.request(waiting)
        self.assertEqual(self.click("apply"), ({'RUNNING_MODAL'}, {'RUNNING_MODAL'}))
        self.assertIs(self.host.active_card(), card)
        self.assertIn("the add-on's own error", card.error)

        # Clicking Cancel/Close dismisses the card and lets the queued card show.
        self.assertEqual(self.click("close"), ({'RUNNING_MODAL'}, {'RUNNING_MODAL'}))
        self.assertIsNone(self.host.active_card())
        self.assertTrue(self.host.pump(lambda: True))
        self.assertIs(self.host.active_card(), waiting)
        self.host.close("closed")

        # Escape dismisses after a scan error too, and unblocks the queue.
        card = self.show(look_card.LookCard("Camera", 2.8, camera_uid=42))
        queued = _WaitingCard()
        self.host.request(queued)
        self.assertEqual(self.click("apply"), ({'RUNNING_MODAL'}, {'RUNNING_MODAL'}))
        self.assertIn("the add-on's own error", card.error)
        self.assertEqual(self.operator.modal(self.context, _event('ESC', 'PRESS', 600, 400)), {'RUNNING_MODAL'})
        self.assertIsNone(self.host.active_card())
        self.assertTrue(self.host.pump(lambda: True))
        self.assertIs(self.host.active_card(), queued)

    def test_take_off_click_keeps_card_interactive_dismissible_and_retryable_when_scan_raises(self):
        calls = []

        class FailingOnce:
            @staticmethod
            def scan():
                calls.append(1)
                if len(calls) == 1:
                    raise RuntimeError("take off ctor error")
                return []

        self.scan._native = FailingOnce
        card = self.show(look_card.LookCard("Camera", 2.8, applied="VINTAGE", camera_uid=42))
        self.assertEqual(self.click("take_off"), ({'RUNNING_MODAL'}, {'RUNNING_MODAL'}))
        self.assertIs(self.host.active_card(), card)
        self.assertEqual(card.phase, "compose")
        self.assertIn("RuntimeError", card.error)
        self.assertIn("take off ctor error", card.error)
        self.assertIn("take off ctor error", texts(self.host._active.plan))
        self.assertEqual(self.applied, [])
        self.assertEqual(self.scan._SCOPE, [])

        # Retry Take Off succeeds on the same card.
        self.assertEqual(self.click("take_off"), ({'RUNNING_MODAL'}, {'RUNNING_MODAL'}))
        self.assertEqual(card.phase, "done")
        self.assertEqual(card.error, "")
        self.assertEqual(card.receipt.get("cleared"), True)
        self.assertEqual(self.click("close"), ({'RUNNING_MODAL'}, {'RUNNING_MODAL'}))
        self.assertIsNone(self.host.active_card())

    def test_empty_exception_message_still_renders_an_error_notice(self):
        class SilentError:
            @staticmethod
            def scan():
                raise RuntimeError()

        self.scan._native = SilentError
        card = self.show(look_card.LookCard("Camera", 2.8, camera_uid=42))
        self.assertEqual(self.click("apply"), ({'RUNNING_MODAL'}, {'RUNNING_MODAL'}))
        self.assertEqual(card.phase, "compose")
        self.assertEqual(card.error, "RuntimeError")
        self.assertIn("RuntimeError", texts(self.host._active.plan))

    def test_scan_dropped_still_reports_stale_context_refusal_on_click(self):
        class Refusing:
            @staticmethod
            def scan():
                raise _ScanDropped("the file changed while it was read")

        self.scan._native = Refusing
        card = self.show(look_card.LookCard("Camera", 2.8, camera_uid=42))
        self.assertEqual(self.click("apply"), ({'RUNNING_MODAL'}, {'RUNNING_MODAL'}))
        self.assertEqual(card.phase, "compose")
        self.assertIn("Camera Look could not read this file's drivers", card.error)
        self.assertIn("the file changed while it was read", card.error)
        self.assertFalse(card.error.startswith("_ScanDropped:"))
        self.assertEqual(self.click("close"), ({'RUNNING_MODAL'}, {'RUNNING_MODAL'}))
        self.assertIsNone(self.host.active_card())

    def test_interrupted_marker_installation_clears_scope_and_next_apply_scans(self):
        scans = []

        class Counting:
            @staticmethod
            def scan():
                scans.append(1)
                return []

        self.scan._native = Counting
        fired, previous = [], sys.getprofile()

        def interrupt(frame, event, arg):
            if (event == "c_return" and getattr(arg, "__self__", None) is self.scan._SCOPE
                    and getattr(arg, "__name__", "") == "append"):
                sys.setprofile(previous)
                fired.append(len(self.scan._SCOPE))
                raise RuntimeError("interrupted after append")

        sys.setprofile(interrupt)
        try:
            with self.assertRaisesRegex(RuntimeError, "interrupted after append"):
                self.look_system.apply(self.scene, self.camera, "VINTAGE")
        finally:
            sys.setprofile(previous)
        self.assertEqual(fired, [1])
        self.assertEqual(scans, [])
        self.assertEqual(self.scan._SCOPE, [])
        receipt = self.look_system.apply(self.scene, self.camera, "VINTAGE")
        self.assertEqual(receipt["preset"], "VINTAGE")
        self.assertEqual(scans, [1])

    def test_reentry_guard_refuses_nested_apply_and_enters_scan_once(self):
        inner, entries, attempted = [], 0, False

        class Reentering:
            @staticmethod
            def scan():
                nonlocal entries, attempted
                entries += 1
                if not attempted:
                    attempted = True
                    try:
                        self.look_system.apply(self.scene, self.camera, "NOIR")
                        inner.append("applied")
                    except look_spec.LookError as error:
                        inner.append(error.code)
                    try:
                        self.scan.driver_reads()
                        inner.append("read")
                    except look_spec.LookError as error:
                        inner.append(error.code)
                return []

        self.scan._native = Reentering
        receipt = self.look_system.apply(self.scene, self.camera, "VINTAGE")
        self.assertEqual(entries, 1)
        self.assertEqual(inner, ["STALE_CONTEXT", "STALE_CONTEXT"])
        self.assertEqual(receipt["preset"], "VINTAGE")


if __name__ == "__main__":
    unittest.main()
