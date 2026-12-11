# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The window's own tooltip for a control a canvas draws (``window_tips``, ``Window.tooltip_request``).

Covered: lines broken in reading order and handed over in Blender's drawing form (Arabic reads right), an empty
message closing it, a build without the window's tooltip falling back to the caller's bubble; ``canvas_controls.tip``
handing a bubble its region cannot hold whole and readable (``tip_fits``) to the window, through the current matrix
(a translated or mirrored surface's control is where it shows), and drawing the bubble when it fits; the native
contract pinned at its source (opened and closed from a timer, never inside the draw that asked; only under the
pointer; withdrawn only by the control that asked; closed when the pointer leaves or on a press).
The running app's proof is ``test_blender_shelf_empty`` (a narrow view at 1x and 2x, en/de/ja/ar).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import contextlib
import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "source/blender"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import canvas_controls, rtl_text, window_tips  # noqa: E402


class Recorder:
    def __init__(self, width=600, advance=10, accepted=True):
        self.calls = []
        self.limit, self.advance, self.accepted = width, advance, accepted

    def tooltip_measure(self, text):
        return len(text) * self.advance, self.limit

    def tooltip_request(self, text, rect, immediate=False):
        self.calls.append((text, rect, immediate))
        return self.accepted


def words(width_per_char=10):
    """A view whose wrap breaks at spaces by a fixed width per character, as ``chat_view.wrap`` returns lines."""
    def wrap(text, width, size, font):
        lines, line = [], ""
        for word in text.split():
            trial = (line + " " + word).strip()
            if line and len(trial) * width_per_char > width:
                lines.append((line, None))
                line = word
            else:
                line = trial
        return lines + [(line, None)] if line else lines
    return SimpleNamespace(_font=0, wrap=wrap)


class WindowTipTests(unittest.TestCase):
    def test_lines_are_broken_here_and_each_paragraph_keeps_its_own(self):
        window = Recorder(width=15, advance=1)
        message = "one two three four five six seven\nLabel"
        self.assertTrue(window_tips.window_tip(window, (10.4, 20.6, 100, 30), message))
        text, rect, immediate = window.calls[-1]
        self.assertEqual(text.split("\n"), ["one two three", "four five six", "seven", "Label"],
                         "broken at the native font's usable row width")
        self.assertEqual(rect, (10, 21, 100, 30))
        self.assertFalse(immediate, "Blender's own tooltip delay unless the caller waited its own")
        self.assertEqual(window_tips.last, (message, (10, 21, 100, 30)))

    def test_arabic_is_broken_in_reading_order_then_handed_over_as_drawn(self):
        window = Recorder(advance=1)
        logical = "مرحبا جدار منزل"
        window_tips.window_tip(window, (0, 0, 10, 10), logical)
        self.assertEqual(window.calls[-1][0], rtl_text.to_visual(logical))
        window.limit = 5
        window_tips.window_tip(window, (0, 0, 10, 10), rtl_text.to_visual(logical))
        lines = window.calls[-1][0].split("\n")
        self.assertEqual(lines, [rtl_text.to_visual(word) for word in logical.split()],
                         "each line in reading order, so the first line holds the first words")

    def test_an_empty_message_closes_it(self):
        window = Recorder()
        window_tips.window_tip(window, (1, 2, 3, 4), "")
        self.assertEqual(window.calls, [("", (1, 2, 3, 4), False)])
        self.assertIsNone(window_tips.last)

    def test_a_build_without_the_window_tooltip_says_so(self):
        self.assertFalse(window_tips.window_tip(SimpleNamespace(), (0, 0, 1, 1), "Hello"))


class WindowTipEdges(unittest.TestCase):
    def test_a_narrow_window_gets_lines_blender_never_breaks_again(self):
        """Blender wraps at min(600 x scale, the window less padding): lines are broken here under both, so an Arabic
        line in visual order is never broken again (the review of 6254b053a1c, SHOULD-3)."""
        window = Recorder(width=140, advance=23)
        window.width = 200  # Logical window width, deliberately different from the native text budget.
        window_tips.window_tip(window, (0, 0, 10, 10), "aaaa bbbb cccc dddd eeee ffff gggg")
        lines = window.calls[-1][0].split("\n")
        self.assertTrue(all(window.tooltip_measure(line)[0] <= window.limit for line in lines), lines)
        self.assertGreater(len(lines), 1)

    def test_a_refused_request_lets_the_caller_draw_its_own(self):
        def refused(**_kw):
            raise RuntimeError("refused")
        window = Recorder()
        window.tooltip_request = refused
        self.assertFalse(window_tips.window_tip(window, (0, 0, 1, 1), "x"))
        self.assertFalse(window_tips.window_tip(Recorder(accepted=False), (0, 0, 1, 1), "x"))

    def test_a_cluster_wider_than_the_native_budget_uses_the_canvas(self):
        window = Recorder(width=15, advance=10)
        self.assertFalse(window_tips.window_tip(window, (0, 0, 10, 10), "❤️‍🔥"))
        self.assertEqual(window.calls, [])

    def test_cached_renewal_reuses_rows_only_in_the_same_draw_context(self):
        window = Recorder()
        window.as_pointer, window.session_uid, window.width, window.height = lambda: 8, 8, 600, 480
        region = SimpleNamespace(as_pointer=lambda: 9, session_uid=9, x=120, y=30, width=60, height=240)
        stubs = blender(window, region, Matrix())
        system = SimpleNamespace(dpi=99, pixel_size=1, ui_scale=1.0)
        view = SimpleNamespace(font_path_ui="", text_hinting='AUTO', use_text_antialiasing=True,
                               use_text_render_subpixelaa=False, language='en_US')
        font = SimpleNamespace(points=12, character_weight=400, revision=0)
        window.tooltip_font_style = lambda: (font.points, font.character_weight, 0, 0, 0, font.revision)
        stubs["bpy"].context.preferences = SimpleNamespace(system=system, view=view)
        with mock.patch.dict(sys.modules, stubs):
            request = window_tips.in_window((3, 4, 20, 12), "A label", 60, 240)
            kept = window_tips.for_frame(request)
            with mock.patch.object(window, "tooltip_measure") as measure:
                self.assertTrue(window_tips.renew(kept))
                self.assertEqual(window.calls, [("A label", (123, 34, 20, 12), True)] * 2)
                region.x += 1
                self.assertFalse(window_tips.renew(kept))
                region.x -= 1
                system.dpi += 1
                self.assertFalse(window_tips.renew(kept))
                self.assertEqual(len(window.calls), 2)
                system.dpi -= 1
                for settings, name, changed in ((font, "points", 20), (font, "character_weight", 700),
                                                (font, "revision", 1),
                                                (view, "font_path_ui", "different-font.ttf")):
                    old = getattr(settings, name)
                    setattr(settings, name, changed)
                    self.assertFalse(window_tips.renew(kept), f"changing only {name} must invalidate cached rows")
                    setattr(settings, name, old)
                self.assertEqual(len(window.calls), 2)
                window.accepted = False
                self.assertFalse(window_tips.renew(kept))
                measure.assert_not_called()

    def test_overtall_text_stops_wrapping_before_materializing_every_row(self):
        # Window tooltip r7 SHOULD: a multi-thousand-word draft must not materialize every wrapped row before
        # rejecting excess height for the native window tooltip.
        measures = 0

        class CountingWindow(Recorder):
            height = 120

            def tooltip_font_style(self):
                return (11.0, 400, 0, 0, 0, 0)

            def tooltip_measure(self, text):
                nonlocal measures
                measures += 1
                return super().tooltip_measure(text)

        window = CountingWindow(width=80, advance=10)
        self.assertFalse(window_tips.window_tip(window, (0, 0, 10, 10), "preview " * 4000))
        self.assertEqual(window.calls, [])
        self.assertLess(measures, 1000, "preparation must stop once the window's vertical row budget is exceeded")


class Matrix:
    """``gpu.matrix``'s model-view matrix for a draw translated by ``dx`` and mirrored about ``about``."""
    def __init__(self, dx=0.0, about=None, scale=1.0):
        self.dx, self.about, self.scale = dx, about, scale

    def __getitem__(self, row):
        sx = self.scale if self.about is None else -self.scale
        return ((sx, 0), (0, self.scale))[row]

    def __matmul__(self, vector):
        x = vector[0] if self.about is None else self.about - vector[0]
        return (x * self.scale + self.dx, vector[1] * self.scale, vector[2], vector[3])


def blender(window, region, matrix):
    bpy = types.ModuleType("bpy")
    bpy.context = SimpleNamespace(region=region, window=window)
    gpu = types.ModuleType("gpu")
    gpu.matrix = SimpleNamespace(get_model_view_matrix=lambda: matrix)
    gpu.state = SimpleNamespace(blend_set=lambda mode: None)
    mathutils = types.ModuleType("mathutils")
    mathutils.Vector = tuple
    return {"bpy": bpy, "gpu": gpu, "mathutils": mathutils}


class CanvasTipTests(unittest.TestCase):
    def view(self):
        view = words()
        view.shape = view.text = lambda *a, **k: None
        return view

    def test_a_region_too_small_for_the_bubble_hands_it_to_the_window(self):
        window, region = Recorder(), SimpleNamespace(x=300, y=40, width=60, height=400)
        with mock.patch.dict(sys.modules, blender(window, region, Matrix(dx=5))), \
                mock.patch("angelo_agent.ui_kit.measure", lambda view, text, size: len(text) * 10):
            self.assertFalse(canvas_controls.tip_fits(self.view(), "A tooltip", 1.0, 60, 400))
            canvas_controls.last_tip = (1, 1, 1, 1)
            canvas_controls.tip(self.view(), (10, 20, 30, 12), "A tooltip", 1.0, 60, 400)
        self.assertEqual(window.calls, [("A tooltip", (315, 60, 30, 12), True)],
                         "the control where the draw put it (translated), in window pixels; its delay already waited")
        self.assertIsNone(canvas_controls.last_tip, "no bubble drawn in the region")

    def test_a_mirrored_draw_points_at_the_control_where_it_shows(self):
        window, region = Recorder(), SimpleNamespace(x=0, y=0, width=60, height=400)
        with mock.patch.dict(sys.modules, blender(window, region, Matrix(about=60))), \
                mock.patch("angelo_agent.ui_kit.measure", lambda view, text, size: len(text) * 10):
            canvas_controls.tip(self.view(), (10, 20, 30, 12), "A tooltip", 1.0, 60, 400)
        self.assertEqual(window.calls[-1][1], (20, 20, 30, 12))

    def test_a_bubble_that_fits_is_drawn_in_the_region(self):
        window, region = Recorder(), SimpleNamespace(x=0, y=0, width=800, height=400)
        with mock.patch.dict(sys.modules, blender(window, region, Matrix())), \
                mock.patch("angelo_agent.ui_kit.measure", lambda view, text, size: len(text) * 10), \
                mock.patch("angelo_agent.canvas_controls.ring", lambda *a: None):
            self.assertTrue(canvas_controls.tip_fits(self.view(), "A tooltip", 1.0, 800, 400))
            canvas_controls.last_tip = None
            canvas_controls.tip(self.view(), (10, 20, 30, 12), "A tooltip", 1.0, 800, 400)
        self.assertEqual(window.calls, [])
        self.assertIsNotNone(canvas_controls.last_tip)

    def test_a_rect_in_another_regions_pixels_keeps_the_bubble(self):
        window, region = Recorder(), SimpleNamespace(x=0, y=0, width=500, height=400)
        with mock.patch.dict(sys.modules, blender(window, region, Matrix())):
            self.assertFalse(window_tips.in_window((0, 0, 1, 1), "A tooltip", 60, 400))
        self.assertEqual(window.calls, [])

    def test_too_short_a_region_does_not_fit(self):
        with mock.patch("angelo_agent.ui_kit.measure", lambda view, text, size: len(text) * 10):
            self.assertFalse(canvas_controls.tip_fits(self.view(), "A tooltip", 1.0, 800, 24))

    def test_scaled_disabled_send_fits_against_the_layout_height(self):
        import angelo_agent

        width, height = 176, 56
        anchor = (140, 8, 24, 24)
        for scale in (2.0, 1.375):
            with self.subTest(scale=scale):
                window = Recorder()
                region = SimpleNamespace(x=40, y=20, width=int(width * scale), height=int(height * scale))
                state = {"pointer": (150, 20), "hits": [(anchor, canvas_controls.DISABLED, canvas_controls.SEND_EMPTY)]}
                view = self.view()
                with mock.patch.dict(sys.modules, blender(window, region, Matrix(scale=scale))), \
                        mock.patch.object(angelo_agent, "chat_view", view, create=True), \
                        mock.patch.object(canvas_controls, "iface_", str), \
                        mock.patch.object(canvas_controls, "ring"), \
                        mock.patch("angelo_agent.ui_kit.measure", lambda _, text, size: len(text) * 10):
                    self.assertFalse(canvas_controls.tip_fits(view, canvas_controls.SEND_EMPTY, 1, width, height))
                    self.assertTrue(canvas_controls.tip_fits(view, canvas_controls.SEND_EMPTY, 1, width, region.height))
                    canvas_controls.draw_canvas(state, width)
                box = (40 + int(140 * scale + 0.5), 20 + int(8 * scale), int(24 * scale), int(24 * scale))
                self.assertEqual(window.calls, [(canvas_controls.SEND_EMPTY, box, True)])
                self.assertIsNone(state["tip_rect"])

    def draw_elided_row(self, window, region, matrix, keyboard):
        from angelo_agent import chat_add_draw, chat_add_menu

        width, height = 96, 240
        anchor = (7, 90, 61, 50)
        target = ("popup_add_pick", "sphere")
        row = {"kind": "row", "action": target[0], "value": target[1], "elided": True, "label": "A longer label"}
        popup = {"keyboard": keyboard, "cursor": 0, "stops": [target], "hover": None if keyboard else target}
        state = {"popover": popup, "popup_hits": []}
        view = self.view()
        view._scissor = lambda *rect: rect
        labels = []
        view.text = lambda text, x, y, *_: labels.append((text, x, y))

        def draw_list(*_args):
            chat_add_menu.draw_rows(view, state, popup, [row], [anchor], (0, 0, width, height), width, height)

        with mock.patch.dict(sys.modules, blender(window, region, matrix)), \
                mock.patch.object(chat_add_draw, "_draw", side_effect=draw_list), \
                mock.patch.object(chat_add_draw.scissor_rect, "scope", contextlib.nullcontext), \
                mock.patch.object(chat_add_menu.scissor_rect, "clip", lambda *args: contextlib.nullcontext()), \
                mock.patch.object(chat_add_menu, "draw_row"), mock.patch.object(canvas_controls, "ring"), \
                mock.patch("angelo_agent.ui_kit.focus_ring"), \
                mock.patch("angelo_agent.ui_kit.measure", lambda _, text, size: len(text) * 10):
            chat_add_draw.draw(view, state, None, width, height, "")
        return labels

    def test_scaled_elided_menu_row_follows_the_mirrored_draw(self):
        for scale in (2.0, 1.375):
            with self.subTest(scale=scale):
                window = Recorder()
                region = SimpleNamespace(x=50, y=20, width=int(96 * scale), height=int(240 * scale))
                self.draw_elided_row(window, region, Matrix(dx=3, about=96, scale=scale), keyboard=False)
                left, right = (int(edge * scale + 0.5) for edge in (96 - 7 - 61, 96 - 7))
                bottom, top = (int(edge * scale + 0.5) for edge in (90, 140))
                self.assertNotEqual(left, int(7 * scale + 0.5), "the RTL check must distinguish a mirror")
                box = (53 + left, 20 + bottom, right - left, top - bottom)
                self.assertEqual(window.calls, [("A longer label", box, True)])

    def test_keyboard_and_refused_menu_tips_still_draw(self):
        region = SimpleNamespace(x=0, y=0, width=96, height=240)
        for keyboard in (True, False):
            window = Recorder(accepted=False)
            labels = self.draw_elided_row(window, region, Matrix(), keyboard=keyboard)
            self.assertEqual(bool(window.calls), not keyboard)
            self.assertIsNotNone(canvas_controls.last_tip_layout)
            self.assertEqual(" ".join(label for label, _, _ in labels), "A longer label")
            for label, x, y in labels:
                self.assertLessEqual(x + 10 * len(label), region.width)
                self.assertGreaterEqual(y, 0)

    def test_shared_card_focus_wins_even_when_the_pointer_is_on_the_same_icon(self):
        from angelo_agent import card_tips

        window, region = Recorder(), SimpleNamespace(x=10, y=20, width=96, height=240)
        anchor = (5, 50, 20, 20)
        target = ("edit", None)
        plan = SimpleNamespace(scale=1.0, hits=[(anchor, *target)], tips={target: "Edit this item"})
        ui = SimpleNamespace(focus=None, hover=target, pointer=(12, 58), tip_seen=target, hover_since=1.0)
        view = self.view()
        labels = []
        view.text = lambda text, *_: labels.append(text)
        stubs = blender(window, region, Matrix())
        stubs["bpy"].context.area = None
        with mock.patch.dict(sys.modules, stubs), \
                mock.patch.object(card_tips, "text", str), mock.patch.object(canvas_controls, "ring"), \
                mock.patch("angelo_agent.ui_kit.measure", lambda _, text, size: len(text) * 10):
            card_tips.draw(view, plan, ui, region.width, region.height, now=3.0)
            self.assertEqual(window.calls, [("Edit this item", (15, 70, 20, 20), True)])
            self.assertEqual(labels, [])
            ui.focus = target
            card_tips.draw(view, plan, ui, region.width, region.height, now=3.0)
        self.assertEqual(len(window.calls), 1, "keyboard focus must bypass even an accepted native hover")
        self.assertEqual(" ".join(labels), "Edit this item")

    def test_a_keyboard_grant_hint_draws_without_a_pointer_handoff(self):
        import angelo_agent
        from angelo_agent import grant_hints

        window, region = Recorder(), SimpleNamespace(x=0, y=0, width=96, height=240, as_pointer=lambda: 7, session_uid=7)
        view = self.view()
        view.ui_scale = lambda: 1.0
        with mock.patch.dict(sys.modules, blender(window, region, Matrix())), \
                mock.patch.object(angelo_agent, "chat_view", view, create=True), \
                mock.patch.dict(grant_hints._texts, {7: grant_hints.KEY_HINT}), \
                mock.patch.dict(grant_hints._shown, {7: ((8, 50, 20, 18), float("inf"))}), \
                mock.patch.object(canvas_controls, "ring"), \
                mock.patch("angelo_agent.ui_kit.measure", lambda _, text, size: len(text) * 10):
            grant_hints._draw()
        self.assertEqual(window.calls, [])
        self.assertIsNotNone(canvas_controls.last_tip_layout)


class NativeContractTests(unittest.TestCase):
    def test_no_window_no_tooltip_and_no_crash(self):
        """Background mode and a file's windows without an OS window have no pointer state (the review of
        6254b053a1c, MUST-1): both entry points return first."""
        for name in ("bool WM_tooltip_script_request(", "void WM_tooltip_script_event("):
            body = self.wm.split(name, 1)[1].split("\n}\n", 1)[0]
            prefix = body.split("bke::WindowRuntime", 1)[0]
            self.assertRegex(prefix, r"if \([^\n]*!script_tip_possible\(win\)", name)
            self.assertRegex(prefix, r"return(?: false)?;", name)
        possible = self.wm.split("static bool script_tip_possible(", 1)[1].split("\n}\n", 1)[0]
        for part in ("G.background", "ghostwin != nullptr", "eventstate != nullptr"):
            self.assertIn(part, possible)

    def test_renew_or_close_with_its_region_and_screen(self):
        """A draw of the asking region that does not ask again closes it; its region's exit and its screen's exit
        close it, the screen's before the region walk; gestures and NDOF close it (SHOULD-1, SHOULD-2)."""
        area = (SOURCE / "editors/screen/area.cc").read_text(encoding="utf-8")
        draw = area.split("void ED_region_do_draw(bContext *C, ARegion *region)", 1)[1].split("\n}\n", 1)[0]
        begin, drawn = draw.index("WM_tooltip_script_region_draw_begin("), draw.index("WM_tooltip_script_region_drawn(")
        self.assertLess(begin, draw.index("at->draw(C, region);"))
        self.assertGreater(drawn, draw.index("ED_region_draw_cb_draw(C, region, REGION_DRAW_POST_PIXEL);"),
                           "after the POST_PIXEL handlers, where a script's canvas asks")
        edit = (SOURCE / "editors/screen/screen_edit.cc").read_text(encoding="utf-8")
        self.assertIn("WM_tooltip_script_region_exit(C, win, region);", edit.split("void ED_region_exit(", 1)[1])
        exit_ = edit.split("void ED_screen_exit(", 1)[1].split("\n}\n", 1)[0]
        self.assertLess(exit_.index("WM_tooltip_screen_exit(C, window, screen);"), exit_.index("ED_region_exit("))
        self.assertIn("ISMOUSE_GESTURE(event->type) || ISNDOF(event->type)", self.event)
        self.assertIn("if (runtime.script_tip_text.empty() && !owned) {", self.event, "decided by ownership too")
        visibility = area.split("static void region_evaluate_visibility(", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("hidden && region->runtime->visible", visibility)
        self.assertIn("WM_tooltip_script_region_hidden(", visibility)
        pending = self.function("static ARegion *script_tip_init(\n")
        self.assertLess(pending.index("script_tip_can_open("), pending.index("tooltip_create_from_text("))
        self.assertIn("script_tip_requester_visible(win, *screen)", self.function("static bool script_tip_can_open("))

    def test_the_rect_is_clamped_to_the_window(self):
        self.assertIn("const int2 size = WM_window_native_pixel_size(win);", self.request)
        self.assertIn("const std::array<int, 4> wanted = script_tip_clamped(size, rect);", self.request)

    def setUp(self):
        self.wm = (SOURCE / "windowmanager/intern/wm_tooltip.cc").read_text(encoding="utf-8")
        self.request = self.function("bool WM_tooltip_script_request(")
        self.event = self.function("void WM_tooltip_script_event(")

    def function(self, header):
        return self.wm.split(header, 1)[1].split("\n}\n", 1)[0]

    def test_opened_changed_and_closed_from_a_timer_never_in_the_draw(self):
        self.assertNotIn("WM_tooltip_clear(", self.request, "the request comes from a draw: no region freed in it")
        self.assertNotIn("tooltip_create", self.request)
        self.assertIn("tooltip_timer_start(wm, win, screen, nullptr, nullptr, script_tip_init,", self.request)
        self.assertIn("runtime.script_tip_transfer = WM_event_timer_add(", self.request)
        self.assertNotIn("tooltip_clear(C", self.request)

    def test_only_for_a_control_under_the_pointer(self):
        self.assertIn("!script_tip_has(wanted, runtime.eventstate->xy)", self.request)

    def test_only_the_control_that_asked_withdraws_it(self):
        empty = self.request.split("if (text.is_empty()) {", 1)[1].split("    return same_control;", 1)[0]
        self.assertIn("if (same_control)", empty)
        identity = self.request.split("const bool same_control", 1)[1].split(";", 1)[0]
        for member in ("runtime.script_tip_rect == wanted", "runtime.script_tip_region == region"):
            self.assertIn(member, identity)

    def test_an_unchanged_request_does_nothing(self):
        same = self.request.split("if (same_control &&", 1)[1].split("return true", 1)[0]
        for condition in ("StringRef(runtime.script_tip_text) == text", "runtime.script_tip_suppressed ||",
                          "same_geometry &&", "runtime.script_tip_transfer != nullptr || replacing"):
            self.assertIn(condition, same)
        self.assertRegex(self.request, r"const bool same_geometry = runtime.script_tip_geometry == geometry &&\s*"
                                       r"runtime.script_tip_font_revision == g_tooltip_font_revision;")
        self.assertIn("replacing && !same_geometry", self.request)
        self.assertIn("{size.x, size.y, U.dpi, int(U.pixelsize)}", self.request)
        self.assertIn("runtime.script_tip_geometry = geometry;", self.request)
        self.assertIn("runtime.script_tip_font_revision = g_tooltip_font_revision;", self.request)

    def test_closed_when_the_pointer_leaves_or_on_a_press_and_asked_afresh_after_leaving(self):
        self.assertIn("const bool moved = ISMOUSE_MOTION(event->type);", self.event)
        self.assertIn("const bool left = moved && !script_tip_has(", self.event)
        self.assertIn("event->val == KM_PRESS", self.event)
        self.assertIn("if (pressed && !runtime.script_tip_text.empty())", self.event)
        self.assertIn("runtime.script_tip_suppressed = true;", self.event)
        self.assertIn("else {\n    script_tip_reset(wm, win);", self.event)
        self.assertIn("script_tip_owns(screen)", self.event, "never another kind of tooltip")
        loop = (SOURCE / "windowmanager/intern/wm_event_system.cc").read_text(encoding="utf-8")
        self.assertIn("WM_tooltip_script_event(C, &win, event);\n\n      /* Clear tool-tip on mouse move. */", loop)

    def test_deactivation_cancels_and_gates_the_next_request(self):
        self.assertIn("event->type == WINDEACTIVATE", self.event)
        self.assertIn("runtime.script_tip_needs_hover = true;", self.event)
        self.assertIn("runtime.script_tip_needs_hover = false;", self.event)
        self.assertIn("!gesture && !deactivated", self.event)
        self.assertIn("!win->active || runtime.script_tip_needs_hover", self.request)
        self.assertIn("WM_EVENT_CURSOR_REFRESH | WM_EVENT_CURSOR_INACTIVE", self.event)
        loop = (SOURCE / "windowmanager/intern/wm_event_system.cc").read_text(encoding="utf-8")
        self.assertIn("ISMOUSE_MOTION(event->type) && !win->active", loop)
        self.assertIn("event->flag |= WM_EVENT_CURSOR_INACTIVE;", loop)
        self.assertIn("event_last->flag &= WM_EVENT_CURSOR_REFRESH | WM_EVENT_CURSOR_INACTIVE;", loop)

    def test_native_clear_and_replacement_cancel_the_script_request(self):
        clear = self.wm.split("void WM_tooltip_clear(", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("script_tip_reset(CTX_wm_manager(C), win)", clear)
        self.assertIn("win->runtime->script_tip_transfer != nullptr", clear)
        hover_clear = self.function("void WM_tooltip_clear_on_motion(")
        self.assertIn("if (script_tip_owns(screen))", hover_clear)
        self.assertNotIn("script_tip_transfer", hover_clear)
        for initializer in ("WM_tooltip_immediate_init", "WM_tooltip_timer_init_ex", "WM_tooltip_timer_clear"):
            native = self.wm.split(f"void {initializer}(", 1)[1].split("\n}\n", 1)[0]
            self.assertLess(native.index("script_tip_owns(screen)"), native.index("WM_tooltip_clear(C, win)"))
        timer_clear = self.function("void WM_tooltip_timer_clear(")
        self.assertNotIn("script_tip_withdraw(", timer_clear,
                         "deferring close leaves screen->tool_tip->region alive and blocks tooltipdisabled re-enable")
        self.assertNotIn("static void script_tip_withdraw(wmWindowManager *wm, wmWindow *win);", self.wm,
                         "first call to script_tip_withdraw follows its definition; no stale forward declaration")

    def test_stock_slot_is_cleared_before_a_fresh_script_state_is_started(self):
        transfer = self.function("void WM_tooltip_script_timer(")
        clear = transfer.index("tooltip_clear(C, win, screen)")
        self.assertLess(transfer.index("script_tip_cancel_transfer("), clear)
        self.assertLess(clear, transfer.index("tooltip_timer_start("))
        self.assertLess(clear, transfer.index("WM_tooltip_immediate_init("))
        self.assertIn("MEM_new_zeroed<wmTooltipState>", self.function("static void tooltip_timer_start("))
        loop = (SOURCE / "windowmanager/intern/wm_event_system.cc").read_text(encoding="utf-8")
        self.assertIn("WM_tooltip_script_timer(C, &win, event);", loop)

    def test_kept_by_the_window_and_placed_beside_the_control(self):
        runtime = (SOURCE / "blenkernel/BKE_wm_runtime.hh").read_text(encoding="utf-8")
        self.assertIn("std::string script_tip_text", runtime)
        tooltip = (SOURCE / "editors/interface/regions/interface_region_tooltip.cc").read_text(encoding="utf-8")
        create = tooltip.split("ARegion *tooltip_create_from_text(", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("control_rect, window, content_width + 2 * pad_x, data->toth + 2 * pad_y", create)
        self.assertIn("return bubble ? tooltip_region_create(C, std::move(data), *bubble) : nullptr;", create)
        place = tooltip.split("static std::optional<rcti> script_tooltip_place(", 1)[1].split("\n}\n", 1)[0]
        self.assertLess(place.index("std::clamp(start.y"), place.index("x + width < anchor.xmin"))
        self.assertIn("y >= anchor.ymax", place)
        self.assertIn("return std::nullopt;", place)
        rna = (SOURCE / "makesrna/intern/rna_wm_api.cc").read_text(encoding="utf-8")
        for name in ('"tooltip_request"', '"tooltip_rect"', '"immediate"'):
            self.assertIn(name, rna)
        self.assertIn("The control, in window device pixels", rna)
        self.assertIn("True when the window takes ownership of the request", rna)

    def test_prepared_rows_share_the_native_font_budget_and_skip_wrapping(self):
        tooltip = (SOURCE / "editors/interface/regions/interface_region_tooltip.cc").read_text(encoding="utf-8")
        for function in ("void tooltip_measure_text(", "ARegion *tooltip_create_from_text("):
            body = tooltip.split(function, 1)[1].split("\n}\n", 1)[0]
            for part in ("style_get()->tooltip", "fontstyle_set(", "script_tooltip_width_limit(", "script_tooltip_row_width("):
                self.assertIn(part, body)
        self.assertIn("fs_params.word_wrap = !data->prepared_rows;", tooltip)

    def test_tooltip_measure_checks_the_actual_draw_owner(self):
        rna = (SOURCE / "makesrna/intern/rna_wm_api.cc").read_text(encoding="utf-8")
        measure = rna.split("static void rna_Window_tooltip_measure(", 1)[1].split("\n}\n", 1)[0]
        call = measure.index("ui::tooltip_measure_text(")
        for guard in ("BLI_thread_is_main()", "wm->runtime->windrawable == win",
                      "win->runtime->script_tip_draw_region == region"):
            self.assertLess(measure.index(guard), call)

    def test_font_notifier_sets_each_windows_dpi_before_rewrap(self):
        # Window tooltip r8 SHOULD: mixed-DPI font reload must rewrap each window's retained labels using that
        # window's own DPI rather than whichever window happened to be drawable last, and restore afterward.
        loop = (SOURCE / "windowmanager/intern/wm_event_system.cc").read_text(encoding="utf-8")
        notifiers = loop.split("void wm_event_do_notifiers(", 1)[1].split("\n}\n", 1)[0]
        set_dpi = notifiers.index("WM_window_dpi_set_userdef(&win);")
        self.assertLess(notifiers.index("CTX_wm_window_set(C, &win);"), set_dpi)
        self.assertLess(set_dpi, notifiers.index("ED_region_do_listen(&region_params);"))
        self.assertIn("WM_window_dpi_set_userdef(prev_drawable);", notifiers[set_dpi:])

    def test_an_agent_script_cannot_ask_for_it(self):
        guard = (SOURCE / "python/intern/bpy_angelo_guard_confine_ops.cc").read_text(encoding="utf-8")
        window = guard.split("if (RNA_struct_is_a(ptr->type, RNA_Window)) {\n    /* tooltip_request", 1)[1].split("}", 1)[0]
        self.assertIn('STREQ(function, "tooltip_request")', window)
        self.assertIn('STREQ(function, "tooltip_measure")', window)


if __name__ == "__main__":
    unittest.main()
