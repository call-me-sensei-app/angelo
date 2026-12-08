# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""No scissor outlives the card draw that set it, and no kit component leaves its own on (``ui_kit.clip``,
``scissor_rect.host``, ``card_draw.draw``).

On a GPU the scissor rectangle stays set when its test is turned off. A card that scrolled its section left that
section's rectangle behind; laid out again whole (a language change, a taller view, less content), its file-name
field (``ui_kit.clip``) read the stale rectangle as its caller's clip and left the test on with it, so Cancel and
Bake, drawn after, were cut away (2.2.0 F5b, ``bake_card_states@de``: German scrolled, then Arabic whole). Each draw
callback is now a ``scissor_rect.host``, which reads the test from ``gpu.state.scissor_test_get``. Every control a
card draws after any earlier frame must be drawn where it is laid out.

The stand-in ``gpu`` keeps the rectangle and the test apart, as a GPU does, and the card's real kit components draw
(``ui_kit.draw_op``): the earlier ``test_native_card_draw`` stand-in dropped the rectangle with the test and stubbed
the kit's draw, so neither half of the fault could show there."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import contextlib
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
sys.path.insert(0, str(HERE))
import card_gallery  # noqa: E402
from angelo_agent import canvas_rtl, card_kit as kit, ui_text  # noqa: E402
from test_native_bake_card_scroll import KEY, VIEW_1024, actions, laid_out, options, tallest  # noqa: E402
from test_native_scatter_card import VIEW  # noqa: E402

TALL = (1488, 1380)   # A view the tallest Bake card fits whole in (the F5b Mac view, layout pixels at 1x).


class Gpu(types.ModuleType):
    """A ``gpu`` whose scissor behaves as a GPU's: the rectangle and the test are separate state, the rectangle kept
    while the test is off. ``drawn`` collects each primitive's box with the scissor in force (None: not clipped)."""

    def __init__(self, viewport):
        super().__init__("gpu")
        self.viewport, self.rect, self.test = tuple(viewport), tuple(viewport), False
        outer = self
        self.state = types.SimpleNamespace(
            color_mask_set=lambda *m: None, blend_set=lambda mode: None, viewport_get=lambda: outer.viewport,
            scissor_test_get=lambda: outer.test,
            depth_mask_get=lambda: True, depth_mask_set=lambda value: None,
            scissor_get=lambda: outer.rect, scissor_set=lambda *r: setattr(outer, "rect", tuple(r)),
            scissor_test_set=lambda on: setattr(outer, "test", bool(on)))
        self.matrix = types.SimpleNamespace(push=lambda: None, pop=lambda: None, translate=lambda v: None,
                                            scale=lambda v: None, get_model_view_matrix=mock.MagicMock())

    def __getattr__(self, name):   # Shaders, batches: nothing a scissor check needs.
        return mock.MagicMock(name="gpu." + name)

    def scissor(self):
        return self.rect if self.test else None


class RecordingView:
    """``VIEW``'s measuring, every shape and text recorded with the scissor in force as it is drawn."""
    _font, _mono = VIEW._font, VIEW._mono

    def __init__(self, gpu):
        self.gpu, self.drawn = gpu, []

    def _keep(self, box):
        """The box as laid out, and where it lands on screen as it is drawn (the mirror axis read now, while the
        draw's ``canvas_rtl.begin`` holds), with the scissor in force."""
        width = canvas_rtl._width if canvas_rtl.mirrored() else None
        box = tuple(box)
        on_screen = box if width is None else (width - box[0] - box[2], box[1], box[2], box[3])
        self.drawn.append((box, on_screen, self.gpu.scissor()))

    def shape(self, x, y, w, h, *_rest, **_kw):
        self._keep((x, y, w, h))

    def stroke(self, x1, y1, x2, y2, *_rest, **_kw):
        self._keep((min(x1, x2), min(y1, y2), abs(x2 - x1) + 1, abs(y2 - y1) + 1))

    def text(self, value, x, y, size=14, *_rest, **_kw):
        self._keep((x, y, max(1.0, VIEW.measure(value, size, self._font)), size))

    def __getattr__(self, name):
        return getattr(VIEW, name) if name in ("measure", "wrap") else (lambda *a, **k: None)


def overlap(a, b):
    return min(a[0] + a[2], b[0] + b[2]) > max(a[0], b[0]) and min(a[1] + a[3], b[1] + b[3]) > max(a[1], b[1])


def cut_away(plan, view, action):
    """How much of ``action``'s control the scissor cut, in pixels: each primitive drawn on its hit (layout pixels),
    measured where it landed on screen against the scissor in force as it was drawn; and how many were drawn on it
    (a control nothing painted proves nothing)."""
    worst, painted = 0.0, 0
    for hit, act, _value in plan.hits:
        if act != action:
            continue
        for box, (x, y, w, h), scissor in view.drawn:
            if not overlap(box, hit):
                continue
            painted += 1
            if scissor is not None:
                sx, sy, sw, sh = scissor
                worst = max(worst, sx - x, sy - y, (x + w) - (sx + sw), (y + h) - (sy + sh))
    return worst, painted


def draw(gpu, plan, rtl):
    from angelo_agent import card_draw, card_host_input
    view = RecordingView(gpu)
    with mock.patch.object(ui_text, "is_rtl", lambda: rtl):
        canvas_rtl.begin(card_host_input.mirror_axis(plan) or 0)
        try:
            card_draw.draw(view, plan)
        finally:
            canvas_rtl.end()
    return view


@contextlib.contextmanager
def gpu_for(region):
    gpu = Gpu((0, 0) + tuple(region))
    batch = types.ModuleType("gpu_extras.batch")
    batch.batch_for_shader = lambda *a, **k: mock.MagicMock()
    extras = types.ModuleType("gpu_extras")
    extras.batch = batch
    with mock.patch.dict(sys.modules, {"gpu": gpu, "gpu.types": gpu,
                                       "gpu_extras": extras, "gpu_extras.batch": batch}):
        from angelo_agent import canvas_controls, card_draw
        with mock.patch.object(card_draw, "gpu", gpu), mock.patch.object(canvas_controls, "_shader", None):
            yield gpu


class ClipStateTests(unittest.TestCase):
    def frames(self, rtl_first, rtl_then, first=VIEW_1024, then=TALL):
        """The tallest Bake card drawn scrolled in ``first``, then laid out and drawn whole in ``then``, on one GPU
        (the viewport each frame's own): the second frame's draw."""
        with contextlib.ExitStack() as stack:
            card = tallest(stack)
            card.pack.name.editing = False
            scrolled = laid_out(card, first, 1.0, rtl_first)
            self.assertIn(options(), scrolled.scroll, "the first frame scrolls its options")
            whole = laid_out(card, then, 1.0, rtl_then)
            self.assertFalse(whole.scroll, "the second frame lays the card out whole")
            self.assertIn("bake", actions(whole))
            with gpu_for(first) as gpu:
                draw(gpu, scrolled, rtl_first)
                gpu.viewport = (0, 0) + tuple(then)   # The same GPU: its scissor rectangle is what the last draw left.
                view = draw(gpu, whole, rtl_then)
                after = gpu.scissor()
            return whole, view, after

    def test_a_card_laid_out_whole_after_scrolling_draws_cancel_and_bake_whole(self):
        for rtl_first, rtl_then in ((False, True), (True, True), (False, False), (True, False)):
            with self.subTest(first_rtl=rtl_first, then_rtl=rtl_then):
                whole, view, after = self.frames(rtl_first, rtl_then)
                for action in ("bake", "close"):
                    cut, painted = cut_away(whole, view, action)
                    self.assertGreater(painted, 0, "%s is drawn" % action)
                    self.assertLessEqual(cut, 1.0, "%s cut %.1f px by a scissor no op of this draw set"
                                         % (action, cut))
                self.assertIsNone(after, "no scissor is left on after the card's draw")

    def test_every_control_after_a_kit_clip_is_drawn_unclipped_when_the_card_does_not_scroll(self):
        """Held out from the Bake card's buttons: every hit of the whole card, each drawn where it is laid out."""
        whole, view, _after = self.frames(False, True)
        cut = {action: cut_away(whole, view, action)[0] for _h, action, _v in whole.hits}
        self.assertEqual({a: c for a, c in cut.items() if c > 1.0}, {})

    def test_a_kit_clip_in_an_unclipped_host_leaves_the_test_off_and_inside_a_clip_keeps_it(self):
        from angelo_agent import ui_kit
        gpu = Gpu((0, 0, 800, 600))
        from angelo_agent import scissor_rect
        with mock.patch.dict(sys.modules, {"gpu": gpu}), scissor_rect.host():
            with ui_kit.clip(10, 10, 50, 20):
                self.assertEqual(gpu.scissor(), (10, 10, 50, 20))
            self.assertIsNone(gpu.scissor(), "a clip in an unclipped host turns the test off after it")
            self.assertEqual(gpu.rect, gpu.viewport)
            with scissor_rect.clip(0, 100, 400, 300):   # A host's own clip (a scrolled section).
                with ui_kit.clip(10, 90, 50, 40):
                    self.assertEqual(gpu.scissor(), (10, 100, 50, 30), "cut to the host's clip")
                self.assertEqual(gpu.scissor(), (0, 100, 400, 300), "the host's clip, still on")

    def test_a_stale_rectangle_left_with_the_test_off_is_never_read_as_a_clip_by_a_card(self):
        """The fault's own shape, without the Bake card: a plan with a kit component, then a control, drawn after a
        rectangle some other draw left behind with the test off."""
        with gpu_for((800, 600)) as gpu:
            gpu.rect, gpu.test = (0, 300, 800, 300), False   # Left by an earlier draw.
            view = draw(gpu, field_then_bake(), False)
        cut, painted = cut_away(field_then_bake(), view, "bake")
        self.assertGreater(painted, 0)
        self.assertLessEqual(cut, 0.0)

    def test_a_field_after_a_clip_closed_in_the_same_draw_leaves_later_controls_whole(self):
        """A scroll box (or section) closed earlier in the same draw: its rectangle is not the field's caller's."""
        for rtl in (False, True):
            with self.subTest(rtl=rtl), gpu_for((800, 600)) as gpu:
                plan = field_then_bake(before=[("clip", (0, 300, 400, 200)), ("shape", (10, 310, 50, 20), (1, 1, 1, 1), 0),
                                               ("unclip",)])
                view = draw(gpu, plan, rtl)
                cut, painted = cut_away(plan, view, "bake")
                self.assertGreater(painted, 0)
                self.assertLessEqual(cut, 0.0)

    def test_a_draw_that_fails_leaves_no_scissor_behind(self):
        """Card and AI Providers draws closed on the way out: Blender's scissor exactly as the draw found it (the
        whole view with the test off, or a region's rectangle with the test on; scissor_rect.host)."""
        def fails(rect):
            raise RuntimeError("a picture that fails")
        plan = kit.Plan(scale=1.0, card=(0, 0, 400, 600))
        plan.ops.extend([("clip", (0, 300, 400, 200)), ("paint", fails, (10, 310, 50, 20))])
        with gpu_for((800, 600)) as gpu:
            with self.assertRaises(RuntimeError):
                draw(gpu, plan, False)
            self.assertEqual((gpu.rect, gpu.test), (gpu.viewport, False))
            from angelo_agent import card_draw, providers_page_draw   # On the stand-in gpu.
            page = types.SimpleNamespace(ops=[("clip", (0, 300, 400, 200)),
                                              ("button", (20, 320, 100, 36), "Use", "primary",
                                               (False, False, False, True), 13.5)], hits=[])
            gpu.rect, gpu.test = (5, 5, 10, 10), True
            with mock.patch.object(providers_page_draw, "gpu", gpu), \
                    mock.patch.object(card_draw, "_button", lambda *a: fails(None)), self.assertRaises(RuntimeError):
                providers_page_draw.draw(RecordingView(gpu), page, 800, 600)
            self.assertEqual((gpu.rect, gpu.test), ((5, 5, 10, 10), True))


def field_then_bake(before=()):
    """A plan with a kit component that clips (a text field's text) and, after it, a button."""
    from angelo_agent import ui_kit

    def field(rect):
        with ui_kit.clip(*rect):
            pass
    plan = kit.Plan(scale=1.0, card=(0, 0, 400, 600))
    plan.ops.extend(list(before) + [("paint", field, (20, 400, 200, 30)),
                                    ("button", (20, 40, 100, 36), "Bake", "primary", (False, False, False, True), 13.5)])
    plan.hits.append(((20, 40, 100, 36), "bake", None))
    return plan


if __name__ == "__main__":
    unittest.main()
