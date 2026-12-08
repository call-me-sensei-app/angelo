# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The welcome at the person's interface scale fits its 3D view, folds or scrolls, in all 21 languages
(``welcome_screen.layout``). No Blender.

2.2.0 issue this pins (test_blender_studio_discoverability): German at the default window shrank the welcome to 0.844
of the person's scale and still ended 0.3 units taller than its room (the margin shrank with it, and the loop stopped
after four steps); in a 1024 x 700 window it ran past the view at every scale. The class: fitting by shrinking what
the person sized to read by. The welcome is never drawn smaller than the interface scale (the cards' rule, FR-12).
Covered, with the real catalogues and ``test_native_welcome_slides``' stand-in view: every language at Resolution
Scales 1, 1.25, 1.5, 2, 3 and 4 (on a 100-dpi display too) in the 3D view of a 1024 x 700, a 1280 x 775, a 1440 x 875 and a
1600 x 1000 window: it fits its view less the margin, as it is or folded (the slideshow without its picture); in less
room it scrolls as it is, its top at the edge, its bottom in view at the end, every control able to come wholly into
view; a view with room keeps it whole, picture and all.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from types import SimpleNamespace as NS
from unittest import mock

import test_native_welcome_slides as slides
from i18n import languages  # noqa: E402

welcome_screen, welcome_slides = slides.welcome_screen, slides.welcome_slides
WINDOWS = ((1024, 700), (1280, 775), (1440, 875), (1600, 1000))
SCALES = (1.0, 100 / 96, 1.25, 1.5, 2.0, 3.0, 4.0)
CODES = ("en",) + tuple("ar" if language.code == "ar" else language.po for language in languages.LANGUAGES)


def view_size(window, scale):
    """The 3D view beside the chat in Director, in region pixels: about two thirds of the window's width, its height
    less the top bar and the shelf (both grow with the scale). The GUI run's default window: 1037 x 971 at 1.04."""
    width, height = window
    return int(width * 0.65), int(height - 28 * scale)


def laid_out(code, width, height, scale, slide, scroll=0.0, hover=None):
    table = slides.catalogue(code)

    def iface(text, context=""):
        return table.get((context or "", text)) or table.get(("", text)) or text
    with mock.patch.object(welcome_screen, "iface_", iface), mock.patch.object(welcome_slides, "iface_", iface), \
            mock.patch.object(welcome_screen, "shortcut_keys", lambda: ["Ctrl", "Alt", "M"]):
        return welcome_screen.layout(slides.View(), width, height, scale, slide=slide, scroll=scroll, hover=hover)


def broken_words(plan, title):
    """Words of the slideshow's headline drawn broken: tokens of its lines (17 x scale, inside the slideshow's box)
    that are not words of ``title`` (compared in reading order). Scripts without spaces break anywhere: none."""
    from angelo_agent import rtl_text, text_layout
    if any(text_layout.breaks_anywhere(character) or character == text_layout.BREAK for character in title):
        return []
    s, box = plan["scale"], plan["slides"]
    lines = [op[1] for op in plan["ops"] if op[0] == "text" and op[4] == 17 * s and box[1] <= op[3] <= box[1] + box[3]]

    def logical(text):
        return rtl_text.to_logical(text) if rtl_text.is_visual(text) else text
    words = set(logical(title).split())
    return [token for line in lines for token in logical(line).split() if token not in words]


class WelcomeFitTests(unittest.TestCase):
    def test_the_welcome_fits_its_view_or_scrolls_at_every_scale_in_every_language(self):
        self.assertEqual(len(CODES), 21)
        scrolled = 0
        for code in CODES:
            for window in WINDOWS:
                for scale in SCALES:
                    width, height = view_size(window, scale)
                    for slide in (1,):   # Media Studio's; every slide has one height (test_native_welcome_slides).
                        plan = laid_out(code, width, height, scale, slide)
                        room = height - welcome_screen.MARGIN * scale
                        with self.subTest(language=code, window=window, scale=round(scale, 3), slide=slide):
                            self.assertEqual(plan["scale"], scale, "never shrunk below the person's scale")
                            headline = slides.catalogue(code).get(("", welcome_slides.ALL_SLIDES[slide][1]),
                                                                  welcome_slides.ALL_SLIDES[slide][1])
                            self.assertEqual(broken_words(plan, headline), [], "no headline word broken")
                            if plan["scroll"]["most"] == 0:   # As it is, or folded (no picture): it fits.
                                self.assertLessEqual(plan["height"], room + 0.01)
                                continue
                            scrolled += 1   # Too tall even folded: as it is, scrolling.
                            self.assertFalse(plan["compact"], "scrolling keeps the picture")
                            top = plan["card"]
                            end = laid_out(code, width, height, scale, slide, plan["scroll"]["most"])
                            edge = welcome_screen.MARGIN * scale / 2
                            self.assertAlmostEqual(top[1] + top[3], height - edge, places=6, msg="its top at the edge")
                            self.assertGreaterEqual(end["card"][1], edge - 0.01, "its bottom in view at the end")
                            shown = height - 2 * edge
                            if scale <= 2:   # At 3 a 1024 x 700 window is 341 x 205 points: a demo tile can be
                                self.assertTrue(all(rect[3] <= shown for rect, _, _ in end["focus_hits"]),   # taller than
                                                "every control can be scrolled wholly into view")   # the view itself.
        self.assertGreater(scrolled, 0, "the matrix has a view too short for the welcome (1024 x 700)")

    def test_a_tall_view_keeps_the_welcome_at_the_interface_scale(self):
        width, height = view_size((1600, 1000), 1.0)
        plan = laid_out("en", width, height * 2, 1.0, 0)
        self.assertEqual((plan["scale"], plan["compact"], plan["scroll"]["most"]), (1.0, False, 0), "whole, picture and all")

    def test_width_folded_slides_are_only_laid_out_once_at_high_scale(self):
        for code, width, height, scale, slide in (("en", 665, 588, 4, 1), ("de", 713, 612.5, 3.75, 2),
                                                 ("ja", 787, 552, 3.5, 0)):
            with self.subTest(code=code, size=(width, height), scale=scale):
                with mock.patch.object(welcome_slides, "layout", wraps=welcome_slides.layout) as layout:
                    plan = laid_out(code, width, height, scale, slide)
                layout.assert_called_once()
                self.assertFalse(slides.ops(plan, "slide_picture"))
                self.assertEqual(plan["scale"], scale)
                self.assertGreater(plan["scroll"]["most"], 0)
                button = slides.ops(plan, "slide_button")[0][1]
                self.assertIn(button, [rect for rect, action, _ in plan["focus_hits"] if action == "slide_try"])

    def test_scale_four_keeps_folded_slide_geometry_and_the_footer_reachable(self):
        for code, window, slide in (("en", (1024, 700), 1), ("ar", (1280, 775), 0), ("de", (1440, 875), 2)):
            with self.subTest(language=code, window=window, slide=slide):
                scale = 4
                width, height = view_size(window, scale)
                plan = laid_out(code, width, height, scale, slide)
                self.assertGreater(plan["scroll"]["most"], 0)
                end = laid_out(code, width, height, scale, slide, plan["scroll"]["most"])
                self.assertGreaterEqual(end["card"][1], welcome_screen.EDGE * scale - 0.01)
                start, = [rect for rect, action, _ in end["hits"] if action == "start"]
                self.assertEqual(start[3], 46 * scale)
                x, y, w, h = plan["slides"]
                names = {"slide_button", "slide_arrow", "slide_dot"}
                for kind, (rx, ry, rw, rh), *_ in (op for op in plan["ops"] if op[0] in names):
                    self.assertTrue(x <= rx and rx + rw <= x + w + .01, kind)
                    self.assertTrue(y <= ry and ry + rh <= y + h + .01, kind)

    def test_demo_titles_fold_at_their_measured_width_and_stay_inside_the_tiles(self):
        from angelo_agent.welcome_fit import DEMO_END
        for code, width, height, scale in (("en", 665, 616, 3), ("de", 601, 740, 2.75),
                                           ("ru", 496, 580, 2.5), ("ja", 583, 585, 2.25), ("ar", 702, 604, 3)):
            with self.subTest(language=code, width=width, scale=scale):
                plan = laid_out(code, width, height, scale, slide=0)
                measure = slides.View().measure
                for _, (x, _, w, _), lines, _, pad, stacked in slides.ops(plan, "tile"):
                    self.assertTrue(lines)
                    self.assertGreaterEqual(x, 0)
                    self.assertLessEqual(x + w, width)
                    end = pad if stacked else DEMO_END * scale
                    self.assertGreater(w - pad - end, 13 * scale)
                    self.assertLessEqual(max(measure(line, 13 * scale) for line in lines) + pad + end, w + 0.1)
                self.assertTrue(all(0 <= x < x + w <= width + 0.01 for (x, _, w, _), _, _ in plan["focus_hits"]))
                for _, value, x, _, size, _ in slides.ops(plan, "text"):
                    self.assertLessEqual(x + measure(value, size), width + 0.5, value)

    def test_scrolled_tooltip_uses_the_visible_anchor_outside_the_gpu_translation(self):
        from angelo_agent import canvas_controls

        width, height, scale = 691, 601, 2.0
        initial = laid_out("en", width, height, scale, 0)
        button, = [rect for rect, action, _ in initial["focus_hits"] if action == "slide_try"]
        offsets = [0.30 * height - button[1], height - 2 - button[1] - button[3]]
        self.assertGreater(initial["scroll"]["most"], offsets[-1])
        for offset in offsets:
            with self.subTest(offset=offset):
                plan = laid_out("en", width, height, scale, 0, offset, ("slide_try", "chat"))
                anchor, = [rect for rect, action, _ in plan["hits"] if action == "slide_try"]
                self.assertEqual(slides.ops(plan, "slide_tip")[0][1], anchor)
                self.assertGreater(plan["shift"], 0)
                active, drawn = [], []
                gpu = NS(matrix=NS(push=lambda: active.append(0), pop=active.pop,
                                   translate=lambda point: active.__setitem__(-1, point[1])))

                def tip(view, rect, message, s, region_w, region_h):
                    self.assertEqual(active, [], "the scrolled body transform was already popped")
                    self.assertEqual((region_w, region_h), (width, height))
                    self.assertEqual(rect, anchor)
                    bubble = canvas_controls.tip_rect(rect, 130, 70, s, region_w, region_h)
                    self.assertGreaterEqual(bubble[1], 0)
                    self.assertLessEqual(bubble[1] + bubble[3], height)
                    drawn.append(bubble)

                with mock.patch.dict(sys.modules, {"gpu": gpu}), \
                        mock.patch.object(welcome_screen, "_draw_op"), mock.patch.object(canvas_controls, "tip", tip):
                    welcome_screen.draw(NS(shape=lambda *args: None), plan)
                self.assertEqual(len(drawn), 1)



class ScrollSnapTests(unittest.TestCase):
    """``welcome_screen._scrolled``: offsets are whole pixels, so the scroll's end is too, rounded up."""

    def plan(self, bottom):
        return {"scale": 1.0, "card": (0.0, bottom, 100.0, 900.0), "hits": [((0.0, bottom + 2, 50.0, 20.0), "start", None)]}

    def test_the_last_scroll_shows_the_bottom_whole_for_any_fractional_overrun(self):
        for bottom in (-0.37, -15.63 + 16 - 32, -100.5, -7.999, -3.0):   # Held-out overruns, whole and fractional.
            with self.subTest(bottom=bottom):
                plan = welcome_screen._scrolled(self.plan(bottom), 600, 1e9, None)
                self.assertEqual(plan["scroll"]["most"], float(int(plan["scroll"]["most"])), "a whole pixel")
                self.assertEqual(plan["scroll"]["offset"], plan["scroll"]["most"])
                self.assertGreaterEqual(plan["card"][1], welcome_screen.EDGE * 1.0, "its bottom at or above the edge")
                self.assertLess(plan["card"][1], welcome_screen.EDGE * 1.0 + 1, "never more than a pixel past it")

    def test_a_welcome_that_fits_does_not_scroll(self):
        plan = welcome_screen._scrolled(self.plan(40.0), 600, 50.0, None)
        self.assertEqual((plan["scroll"]["most"], plan["scroll"]["offset"]), (0.0, 0.0))

if __name__ == "__main__":
    unittest.main()
