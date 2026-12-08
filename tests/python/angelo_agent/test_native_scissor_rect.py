# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Every clip is scoped: inside its caller's, empty when it shows nothing, and the caller's scissor (rectangle AND
test) put back however its draw ends (``scissor_rect``; 2.2.0 audits F5final16 P2 and P1-11).

P2: ``ui_kit.clip`` read a zero-area caller's clip as unbounded (a 0x0 parent let a 90x30 field draw) and widened a
disjoint intersection to a pixel. P1-11: a Media Studio field turned the test on and never off; popovers and the
transcript left their rectangles behind for the next frame; Library's panel had no ``finally``.

The stand-in ``gpu`` models what each of Blender's backends does with the scissor it is given: OpenGL clips to the
rectangle as set; Metal turns the test off for a rectangle with no width or height (``MTLContext::set_scissor``), so
it draws everything; Vulkan widens it to a pixel (``VKFrameBuffer`` render area). ``painted`` is the area of a box a
draw would write. Each case runs on all three, so a fix that holds only where a zero-size scissor clips (OpenGL)
fails here."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import contextlib
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ADDON = HERE.parents[2] / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
from angelo_agent import canvas_rtl, scissor_rect, ui_kit  # noqa: E402

BACKENDS = ("opengl", "metal", "vulkan")
VIEWPORT = (0, 0, 400, 300)
WHOLE = 400 * 300
WRITERS = ("scissor_set", "scissor_test_set", "color_mask_set")


def meet(a, b):
    """The overlap of two ``(x, y, w, h)`` boxes, empty as ``(x, y, 0, 0)``: the model's own, independent of the
    helper's ``intersect``."""
    left, bottom = max(a[0], b[0]), max(a[1], b[1])
    right, top = min(a[0] + max(0, a[2]), b[0] + max(0, b[2])), min(a[1] + max(0, a[3]), b[1] + max(0, b[3]))
    return (left, bottom, max(0, right - left), max(0, top - bottom))


class Gpu(types.ModuleType):
    """A ``gpu`` whose scissor and colour mask behave as ``backend``'s do."""

    def __init__(self, backend, viewport=VIEWPORT):
        super().__init__("gpu")
        self.backend, self.viewport, self.rect, self.test, self.mask = backend, viewport, viewport, False, (True,) * 4
        self.depth = True   # Depth writes on, as a 3D view's overlay framebuffer leaves them (depth attached).
        self.outside = False   # Whether Vulkan was ever given a render area past the attachment.
        outer = self
        self.state = types.SimpleNamespace(
            blend_set=lambda mode: None, viewport_get=lambda: outer.viewport, scissor_get=lambda: outer.rect,
            scissor_set=lambda *r: setattr(outer, "rect", tuple(r)),
            scissor_test_set=lambda on: setattr(outer, "test", bool(on)),
            color_mask_set=lambda *m: setattr(outer, "mask", tuple(bool(v) for v in m)),
            scissor_test_get=lambda: outer.test, color_mask_get=lambda: outer.mask,
            depth_mask_get=lambda: outer.depth, depth_mask_set=lambda value: setattr(outer, "depth", bool(value)))

    def effective(self):
        """The box a draw may write now: the viewport unclipped, empty when colour writes are masked."""
        x, y, w, h = self.rect
        if self.test and self.backend == "vulkan":   # VKFrameBuffer: origin clamped into the attachment, extent >= 1.
            vw, vh = self.viewport[2], self.viewport[3]
            x, y = min(max(x, 0), vw), min(max(y, 0), vh)
            w, h = min(max(w, 1), max(1, vw - x)), min(max(h, 1), max(1, vh - y))
            self.outside = self.outside or x + w > vw or y + h > vh   # Judged whatever the mask: an invalid area.
        if not any(self.mask):
            return (0, 0, 0, 0)
        if not self.test or (self.backend == "metal" and (self.rect[2] <= 0 or self.rect[3] <= 0)):
            return self.viewport   # MTLContext::set_scissor: an empty rectangle turns the test off.
        return (x, y, max(0, w), max(0, h))

    def painted(self, box):
        """The pixel area of ``box`` a draw writes now (inside the viewport and the effective scissor)."""
        area = meet(meet(box, self.viewport), self.effective())
        return area[2] * area[3]

    def snapshot(self):
        return self.rect, self.test, self.mask, self.depth


@contextlib.contextmanager
def gpu_for(backend, test=False, rect=None):
    """A draw callback on ``backend``: Blender's scissor ``rect`` (default the whole view) with the test ``test``,
    inside the callback's boundary (``scissor_rect.host``)."""
    fake = Gpu(backend)
    fake.test, fake.rect = test, rect or VIEWPORT
    with mock.patch.dict(sys.modules, {"gpu": fake}), scissor_rect.host():
        yield fake


class EmptyClipTests(unittest.TestCase):
    def test_a_clip_inside_an_empty_caller_draws_nothing(self):
        """The audit's case: a 0x0 caller clip must not expand into the component's own 90x30 box."""
        for backend in BACKENDS:
            with self.subTest(backend=backend), gpu_for(backend) as gpu:
                with scissor_rect.clip(50, 50, 0, 0):
                    with ui_kit.clip(10, 10, 90, 30):
                        self.assertTrue(scissor_rect.empty(gpu.rect), gpu.rect)   # Never the component's own box,
                        self.assertEqual(gpu.painted((10, 10, 90, 30)), 0)
                    self.assertEqual(gpu.rect, (50, 50, 0, 0))   # the caller's own scissor is back,
                    self.assertEqual(gpu.painted(VIEWPORT), 0)   # and still draws nothing,
                self.assertEqual(gpu.painted(VIEWPORT), WHOLE)   # until it ends its clip.

    def test_a_clip_beside_its_caller_draws_nothing(self):
        """The audit's second case: disjoint rectangles give an empty clip, never a pixel of the component."""
        for backend in BACKENDS:
            with self.subTest(backend=backend), gpu_for(backend) as gpu:
                with scissor_rect.clip(0, 0, 50, 50):
                    with ui_kit.clip(100, 100, 20, 20):
                        self.assertTrue(scissor_rect.empty(gpu.rect), gpu.rect)
                        self.assertEqual(gpu.painted((100, 100, 20, 20)), 0)
                        self.assertEqual(gpu.painted(VIEWPORT), 0)
                    self.assertEqual((gpu.rect, gpu.painted((0, 0, 50, 50))), ((0, 0, 50, 50), 2500))

    def test_an_overlapping_clip_draws_the_shared_part(self):
        """Positive control: where the boxes overlap, exactly that part draws."""
        for backend in BACKENDS:
            with self.subTest(backend=backend), gpu_for(backend) as gpu:
                with scissor_rect.clip(0, 0, 50, 50), ui_kit.clip(40, 40, 20, 20):
                    self.assertEqual(gpu.painted((40, 40, 20, 20)), 100)

    def test_nested_clips_stay_empty_until_the_empty_one_ends(self):
        for backend in BACKENDS:
            with self.subTest(backend=backend), gpu_for(backend) as gpu:
                with ui_kit.clip(10, 10, 0, 40):
                    with ui_kit.clip(10, 10, 30, 30):
                        self.assertEqual(gpu.painted((10, 10, 30, 30)), 0)
                    self.assertEqual(gpu.painted((10, 10, 30, 30)), 0)
                self.assertEqual(gpu.painted((10, 10, 30, 30)), 900)

    def test_pixels_keep_an_empty_box_empty(self):
        """A box under half a pixel rounds to nothing, never to a one-pixel sliver."""
        self.assertEqual(canvas_rtl.pixels(10.2, 10, 0.2, 5)[2], 0)
        self.assertEqual(canvas_rtl.pixels(10, 10, -5, 5)[2], 0)
        self.assertEqual(canvas_rtl.pixels(10.4, 10, 0.2, 5)[2], 1)   # [10.4, 10.6) crosses 10.5: one pixel.
        self.assertEqual(canvas_rtl.pixels(10.4, 10, 4.2, 5), (10, 10, 5, 5))

    def test_the_model_sees_a_zero_size_scissor_leak(self):
        """Negative control: without the colour mask, the empty clip draws on Metal (everything) and Vulkan (a
        pixel), so the backend model can see the fault the mask prevents."""
        leaks = {}
        for backend in BACKENDS:
            with gpu_for(backend) as gpu, mock.patch.object(gpu.state, "color_mask_set", lambda *m: None):
                with scissor_rect.clip(0, 0, 50, 50), ui_kit.clip(100, 100, 20, 20):
                    leaks[backend] = gpu.painted((100, 100, 20, 20))
        self.assertEqual(leaks, {"opengl": 0, "metal": 400, "vulkan": 1})


class ScopeTests(unittest.TestCase):
    """P1-11: whatever a clip does, the caller's rectangle and test are exactly as they were after it."""

    def test_a_clip_in_an_unclipped_host_leaves_it_unclipped(self):
        for backend in BACKENDS:
            with self.subTest(backend=backend), gpu_for(backend) as gpu:
                before = gpu.snapshot()
                with ui_kit.clip(500, 500, 10, 10):   # Wholly outside the view: empty, nothing drawn.
                    self.assertEqual(gpu.painted(VIEWPORT), 0)
                self.assertEqual(gpu.snapshot(), before)
                self.assertEqual((gpu.test, scissor_rect.masked()), (False, False))

    def test_a_clip_inside_a_clip_gives_the_callers_back(self):
        for backend in BACKENDS:
            with self.subTest(backend=backend), gpu_for(backend) as gpu:
                with scissor_rect.clip(100, 100, 200, 100):
                    before = gpu.snapshot()
                    with ui_kit.clip(150, 120, 300, 30):
                        self.assertEqual(gpu.rect, (150, 120, 150, 30))
                    self.assertEqual(gpu.snapshot(), before)
                    self.assertTrue(gpu.test)

    def test_a_draw_that_raises_inside_a_clip_restores_the_callers_scissor(self):
        for backend in BACKENDS:
            with self.subTest(backend=backend), gpu_for(backend) as gpu:
                before = gpu.snapshot()
                with self.assertRaises(ZeroDivisionError):
                    with scissor_rect.clip(0, 0, 50, 50), ui_kit.clip(60, 60, 5, 5):
                        1 / 0
                self.assertEqual(gpu.snapshot(), before)

    def test_a_scope_narrows_inside_the_callers_clip_and_only_while_open(self):
        for backend in BACKENDS:
            with self.subTest(backend=backend), gpu_for(backend) as gpu:
                with scissor_rect.clip(0, 0, 200, 200):
                    with scissor_rect.scope() as clipping:
                        self.assertEqual(clipping.narrow(150, 150, 100, 100), (150, 150, 50, 50))
                        self.assertEqual(clipping.narrow(300, 300, 10, 10)[2:], (0, 0))   # Outside: empty.
                        self.assertEqual(gpu.painted(VIEWPORT), 0)
                        self.assertEqual(clipping.narrow(10, 10, 20, 20), (10, 10, 20, 20))   # Visible again.
                    self.assertEqual(gpu.rect, (0, 0, 200, 200))
                with self.assertRaises(RuntimeError):
                    clipping.narrow(0, 0, 10, 10)
                self.assertFalse(gpu.test)
                with scissor_rect.scope() as outer, scissor_rect.clip(0, 0, 5, 5):
                    with self.assertRaises(RuntimeError):   # Only the innermost open scope narrows.
                        outer.narrow(0, 0, 100, 100)

    def test_a_stale_rectangle_with_the_test_off_never_reads_as_a_clip(self):
        """A rectangle a draw outside the add-on left behind with the test off is not the caller's clip."""
        for backend in BACKENDS:
            with self.subTest(backend=backend), gpu_for(backend) as gpu:
                gpu.rect = (0, 0, 5, 5)
                with ui_kit.clip(20, 20, 100, 100):
                    self.assertEqual(gpu.painted((20, 20, 100, 100)), 10000)
                self.assertEqual((gpu.rect, gpu.test), ((0, 0, 5, 5), False))

    def test_an_empty_clip_writes_no_depth_and_gives_it_back(self):
        """A 3D view's overlay draws with a depth attachment: a hidden card must not write scene depth."""
        for backend in BACKENDS:
            with self.subTest(backend=backend), gpu_for(backend) as gpu:
                with scissor_rect.clip(0, 0, 50, 50):
                    self.assertTrue(gpu.depth)
                    with ui_kit.clip(100, 100, 20, 20):
                        self.assertFalse(gpu.depth)
                    self.assertTrue(gpu.depth)
                gpu.depth = False   # A host that draws without depth writes keeps them off.
                with ui_kit.clip(10, 10, 20, 20):
                    self.assertFalse(gpu.depth)
                self.assertFalse(gpu.depth)

    def test_an_empty_clip_outside_the_view_is_given_inside_it(self):
        """Vulkan widens a zero-size scissor to a pixel at its clamped origin: the native rectangle of an empty clip
        stays inside the viewport, so that pixel is never outside the attachments (and is masked anyway)."""
        for corner in ((500, 500), (400, 300), (-20, -20)):
            with self.subTest(corner=corner), gpu_for("vulkan") as gpu:
                with ui_kit.clip(corner[0], corner[1], 10, 10):
                    x, y, w, h = gpu.rect
                    self.assertEqual((w, h), (0, 0))
                    self.assertTrue(0 <= x < 400 and 0 <= y < 300, gpu.rect)
                    self.assertEqual(gpu.painted(VIEWPORT), 0)
                    self.assertFalse(gpu.outside, "a render area past the attachment")

    def test_each_callback_leaves_its_window_as_it_found_it(self):
        """Blender keeps the scissor and write masks per GPU context (each window) and draws callbacks one after
        another: a callback that drew an empty clip in one window leaves that window's state, and the next window's
        callback draws and restores its own (2.2.0 empty-clip review r1: a cached mask skipped writes across
        contexts; r2: the next callback must see the scissor it would have seen without the add-on)."""
        first, second = Gpu("metal"), Gpu("metal")
        second.test, second.rect = True, (0, 0, 200, 150)   # A region drawn into its own frame-buffer.
        for window in (first, second, first):
            before = window.snapshot()
            with mock.patch.dict(sys.modules, {"gpu": window}), scissor_rect.host():
                with scissor_rect.clip(500, 500, 10, 10):
                    self.assertEqual((window.mask, window.depth), ((False,) * 4, False))
                with scissor_rect.clip(10, 10, 10, 10):
                    self.assertEqual((window.mask, window.depth, window.painted((10, 10, 10, 10))), (
                        (True,) * 4, True, 100))
            self.assertEqual(window.snapshot(), before)

    def test_a_host_puts_blenders_scissor_and_masks_back(self):
        """A region drawn into its own frame-buffer arrives with the test on over the whole region
        (``wm_draw_region_bind``): clips are cut to it, and after the callback the rectangle, the test and both write
        masks are exactly as Blender left them, depth writes off and a zero-width rectangle included."""
        for backend in BACKENDS:
            with self.subTest(backend=backend):
                gpu = Gpu(backend)
                gpu.test, gpu.rect, gpu.mask, gpu.depth = True, VIEWPORT, (True,) * 4, False
                before = gpu.snapshot()
                with mock.patch.dict(sys.modules, {"gpu": gpu}), scissor_rect.host():
                    with ui_kit.clip(350, 250, 100, 100):
                        self.assertEqual(gpu.rect, (350, 250, 50, 50))
                        self.assertEqual((gpu.mask, gpu.depth), ((True,) * 4, False))
                self.assertEqual(gpu.snapshot(), before)
                gpu.test, gpu.rect = False, (5, 5, 0, 20)   # Left with the test off: restored exactly, not normalised.
                before = gpu.snapshot()
                with mock.patch.dict(sys.modules, {"gpu": gpu}), scissor_rect.host(), ui_kit.clip(10, 10, 5, 5):
                    pass
                self.assertEqual(gpu.snapshot(), before)

    def test_an_enabled_empty_scissor_and_its_masks_come_back_verbatim(self):
        """Blender's (or a caller's) enabled, empty rectangle with an odd colour mask and depth writes on is put back
        exactly, at a host's end and at a scope's end, through an exception too: only a clip being installed is
        masked for being empty (2.2.0 empty-clip review r3)."""
        for backend in BACKENDS:
            with self.subTest(backend=backend):
                gpu = Gpu(backend)
                gpu.test, gpu.rect, gpu.mask, gpu.depth = True, (5, 5, 0, 20), (True, False, True, True), True
                before = gpu.snapshot()
                with mock.patch.dict(sys.modules, {"gpu": gpu}):
                    with self.assertRaises(KeyError), scissor_rect.host():
                        inside = gpu.snapshot()   # A foreign clip and mask: drawn over, whole, as 6434e7c did.
                        self.assertEqual(inside, (VIEWPORT, False, (True,) * 4, True))
                        with scissor_rect.scope():
                            self.assertEqual(gpu.snapshot(), inside)   # A scope that has not narrowed writes nothing.
                        self.assertEqual(gpu.snapshot(), inside)
                        with ui_kit.clip(500, 500, 5, 5):   # A clip of its own outside the view: empty, masked.
                            self.assertEqual((gpu.mask, gpu.depth), ((False,) * 4, False))
                        self.assertEqual(gpu.snapshot(), inside)
                        raise KeyError("draw")
                self.assertEqual(gpu.snapshot(), before)

    def test_only_the_hosts_exit_repairs_what_its_draw_left(self):
        """Negative control for the host's own restore: a draw that leaves junk behind directly (a rectangle, the
        test, both masks) gets Blender's state back from the host's exit alone, normally and through an exception."""
        for raising in (False, True):
            for backend in BACKENDS:
                with self.subTest(backend=backend, raising=raising):
                    gpu = Gpu(backend)
                    gpu.test, gpu.rect, gpu.mask, gpu.depth = True, (20, 20, 200, 100), (True, False, True, True), True
                    before = gpu.snapshot()
                    with mock.patch.dict(sys.modules, {"gpu": gpu}), contextlib.suppress(KeyError):
                        with scissor_rect.host():
                            gpu.rect, gpu.test, gpu.mask, gpu.depth = (1, 2, 3, 4), False, (False,) * 4, False
                            if raising:
                                raise KeyError("draw")
                    self.assertEqual(gpu.snapshot(), before)

    def test_a_foreign_scissor_is_drawn_over_as_6434e7c_did(self):
        """Blender draws a region's callbacks with the test off, or on over the whole region. A test left on over
        less (an empty rectangle included) is another draw's leak: the surface draws unclipped, as 6434e7c's
        ui_kit.unclipped did, so it shows wherever its hits and consent regions are, and on exit everything is as
        it was found (2.2.0 consent ruling)."""
        leaks = [(True, rect, (True,) * 4) for rect in ((30, 30, 0, 0), (20, 20, 200, 100), (0, 0, 400, 299))] + [
            (False, VIEWPORT, (False,) * 4), (True, VIEWPORT, (True, False, True, True))]   # A colour mask left off.
        for test, rect, mask in leaks:
            for backend in BACKENDS:
                with self.subTest(test=test, rect=rect, mask=mask, backend=backend):
                    gpu = Gpu(backend)
                    gpu.test, gpu.rect, gpu.mask, gpu.depth = test, rect, mask, True
                    before = gpu.snapshot()
                    with mock.patch.dict(sys.modules, {"gpu": gpu}), scissor_rect.host() as h:
                        self.assertEqual(gpu.painted(VIEWPORT), WHOLE)
                        self.assertEqual((gpu.test, gpu.mask), (False, (True,) * 4))   # Every channel, unclipped.
                        self.assertFalse(h.plain())   # The chat draws it in place, never from a kept picture.
                    self.assertEqual(gpu.snapshot(), before)

    def test_normal_states_keep_the_scoped_behaviour(self):
        """Positive control: the test off (any rectangle), or on over the whole region, is Blender's own state and
        is honoured as it is; nothing is drawn over."""
        for test, rect in ((False, (20, 20, 200, 100)), (False, (30, 30, 0, 0)), (True, VIEWPORT), (True, (-5, -5, 500, 400))):
            with self.subTest(test=test, rect=rect):
                gpu = Gpu("metal")
                gpu.test, gpu.rect = test, rect
                with mock.patch.dict(sys.modules, {"gpu": gpu}), scissor_rect.host() as h:
                    self.assertEqual((gpu.test, gpu.rect), (test, rect))
                    self.assertTrue(h.plain())

    def test_a_host_inside_an_add_on_clip_keeps_that_clip(self):
        """A host entered inside one of the add-on's own clips (a caller's narrowed clip, or an empty clip's mask)
        is nested, not a leak: it draws inside that clip and restores it (2.2.0 empty-clip review r10)."""
        for backend in BACKENDS:
            with self.subTest(backend=backend), gpu_for(backend) as gpu:
                with scissor_rect.clip(0, 0, 50, 50):
                    with scissor_rect.host() as h:
                        self.assertEqual((gpu.test, gpu.rect, h.foreign), (True, (0, 0, 50, 50), False))
                        with ui_kit.clip(20, 20, 100, 100):
                            self.assertEqual(gpu.painted((20, 20, 100, 100)), 900)
                    self.assertEqual((gpu.test, gpu.rect), (True, (0, 0, 50, 50)))
                with scissor_rect.clip(500, 500, 10, 10), scissor_rect.host() as h:   # An empty clip's mask.
                    self.assertEqual((h.foreign, gpu.painted(VIEWPORT)), (False, 0))

    def test_a_hosted_callback_under_a_foreign_scissor_shows_all_it_paints(self):
        """``@scissor_rect.hosted``: under a foreign scissor, paint before a renderer's own host (a card's showcase),
        inside it, and after it (a tooltip) shows as on 6434e7c, and the callback leaves the state exactly."""
        for backend in BACKENDS:
            with self.subTest(backend=backend):
                gpu = Gpu(backend)
                gpu.test, gpu.rect, gpu.mask, gpu.depth = True, (30, 30, 0, 0), (True,) * 4, True
                before, seen = gpu.snapshot(), []

                @scissor_rect.hosted
                def callback():
                    seen.append(gpu.painted(VIEWPORT))   # The showcase.
                    with scissor_rect.host(), ui_kit.clip(0, 0, 100, 100):   # The renderer.
                        seen.append(gpu.painted(VIEWPORT))
                    seen.append(gpu.test)   # The inner host left the outer's state: the test still off.
                    seen.append(gpu.painted(VIEWPORT))   # The tooltip.
                with mock.patch.dict(sys.modules, {"gpu": gpu}):
                    callback()
                self.assertEqual((seen, gpu.snapshot()), ([WHOLE, 10000, False, WHOLE], before))

    def test_a_host_is_plain_only_when_blender_clips_nothing_and_writes_every_channel(self):
        """The chat keeps its picture for marble frames only where drawing elsewhere and compositing is the same
        as drawing here (2.2.0 empty-clip review r4)."""
        cases = ((False, (5, 5, 10, 10), (True,) * 4, True), (True, VIEWPORT, (True,) * 4, True),
                 (True, (0, 0, 200, 300), (True,) * 4, False), (False, VIEWPORT, (True, True, True, False), False))
        for test, rect, mask, plain in cases:
            with self.subTest(test=test, rect=rect, mask=mask):
                gpu = Gpu("metal")
                gpu.test, gpu.rect, gpu.mask = test, rect, mask
                with mock.patch.dict(sys.modules, {"gpu": gpu}), scissor_rect.host() as h:
                    self.assertEqual(h.plain(), plain)

    def test_without_the_getter_the_region_contract_decides(self):
        """A build whose ``gpu.state`` cannot report the test: a region drawn into its own frame-buffer (the chat's
        Console) has it on; a ``GPUViewport`` region (the 3D view) is drawn with it off by the draw manager."""
        cases = (("CONSOLE", "WINDOW", True), ("PREFERENCES", "WINDOW", True), ("VIEW_3D", "WINDOW", False),
                 ("SEQUENCE_EDITOR", "PREVIEW", False), ("VIEW_3D", "UI", True))
        for kind, part, expected in cases:
            with self.subTest(kind=kind, part=part):
                gpu = Gpu("opengl")
                # On: the whole region, as Blender binds it. Off: any rectangle, a stale short one included.
                gpu.test, gpu.rect = expected, VIEWPORT if expected else (20, 20, 200, 100)
                rect = gpu.rect
                del gpu.state.scissor_test_get, gpu.state.color_mask_get
                context = types.SimpleNamespace(area=types.SimpleNamespace(type=kind),
                                                region=types.SimpleNamespace(type=part))
                bpy = types.SimpleNamespace(context=context)
                with mock.patch.dict(sys.modules, {"gpu": gpu, "bpy": bpy}), scissor_rect.host():
                    self.assertEqual(scissor_rect._state["test"], expected)   # The contract's test, recorded.
                    with ui_kit.clip(0, 0, 100, 100):
                        self.assertEqual(gpu.rect, (0, 0, 100, 100))
                self.assertEqual((gpu.rect, gpu.test), (rect, expected))

    def test_without_the_getter_a_nested_host_takes_the_outer_record(self):
        """An older build in the chat's Console: the callback's host draws over a leaked short clip (test off); a
        renderer's host inside it reads the record (off), never the region's kind (on), and leaves it off."""
        gpu = Gpu("opengl")
        gpu.test, gpu.rect = True, (20, 20, 200, 100)
        before = gpu.snapshot()
        del gpu.state.scissor_test_get, gpu.state.color_mask_get
        bpy = types.SimpleNamespace(context=types.SimpleNamespace(area=types.SimpleNamespace(type="CONSOLE"),
                                                                  region=types.SimpleNamespace(type="WINDOW")))
        with mock.patch.dict(sys.modules, {"gpu": gpu, "bpy": bpy}), scissor_rect.host():
            self.assertEqual((gpu.test, gpu.rect), (False, VIEWPORT))
            with scissor_rect.host():
                self.assertFalse(scissor_rect._state["test"])
            self.assertEqual((gpu.test, gpu.rect), (False, VIEWPORT))
        self.assertEqual(gpu.snapshot(), before)

    def test_a_card_scroll_box_beside_its_section_draws_nothing(self):
        """``card_draw``'s nested clip ops: a scroll box outside its scrolled section shows nothing, and the section
        and the card after them draw again."""
        for backend in BACKENDS:
            with self.subTest(backend=backend), gpu_for(backend) as gpu:
                from angelo_agent import card_draw
                view, clips = mock.MagicMock(), []
                with mock.patch.object(card_draw, "gpu", gpu):
                    for op, box, expected in ((("clip", (0, 0, 50, 50), "section"), (0, 0, 50, 50), 2500),
                                              (("clip", (100, 100, 20, 20)), (100, 100, 20, 20), 0),
                                              (("unclip",), (0, 0, 50, 50), 2500),
                                              (("unclip",), VIEWPORT, WHOLE)):
                        card_draw._op(view, [op], 0, op, clips)
                        self.assertEqual(gpu.painted(box), expected, op)
                    self.assertFalse(gpu.test)

    def test_a_card_draw_leaves_blenders_scissor_as_it_found_it(self):
        """A card drawn in a region Blender drew with the test on over the whole region (its own frame-buffer,
        ``wm_draw_region_bind``): after the draw the rectangle, the test and the masks are exactly Blender's, for the
        next callback and Blender's own drawing (2.2.0 empty-clip review r2: a host that reset to the whole view
        with the test off overwrote them)."""
        for backend in BACKENDS:
            with self.subTest(backend=backend):
                gpu = Gpu(backend)
                with mock.patch.dict(sys.modules, {"gpu": gpu}):
                    from angelo_agent import card_draw, card_kit as kit
                gpu.test, gpu.rect = True, VIEWPORT
                before, seen = gpu.snapshot(), []
                plan = kit.Plan(scale=1.0, card=(0, 0, 400, 300))
                plan.ops.extend([("clip", (0, 0, 100, 100)), ("paint", lambda rect: seen.append(gpu.rect), (0, 0, 1, 1)),
                                 ("unclip",)])
                with mock.patch.dict(sys.modules, {"gpu": gpu}), mock.patch.object(card_draw, "gpu", gpu):
                    card_draw.draw(mock.MagicMock(), plan)
                self.assertEqual(seen, [(0, 0, 100, 100)])
                self.assertEqual(gpu.snapshot(), before)

    def test_a_card_under_a_foreign_scissor_paints_every_hit_whole(self):
        """The consent case: a card drawn while another draw left the test on over part of the region paints every
        control wholly where its hit (and so its consent region) is, as 6434e7c did; nothing pressable is hidden."""
        for backend in BACKENDS:
            with self.subTest(backend=backend):
                gpu = Gpu(backend)
                with mock.patch.dict(sys.modules, {"gpu": gpu}):
                    from angelo_agent import card_draw, card_kit as kit
                gpu.test, gpu.rect, gpu.mask = True, (300, 200, 50, 50), (False,) * 4   # Misses them; writes off.
                before, painted = gpu.snapshot(), []
                plan = kit.Plan(scale=1.0, card=(0, 0, 400, 300))
                controls = ((20, 20, 120, 32), (160, 20, 120, 32), (20, 240, 360, 40))
                plan.ops.extend([("shape", box, (1, 1, 1, 1), 0) for box in controls])
                plan.hits.extend([(box, "approve" if i == 0 else "act", i) for i, box in enumerate(controls)])
                view = types.SimpleNamespace(shape=lambda x, y, w, h, *rest: painted.append(
                    ((x, y, w, h), gpu.painted((x, y, w, h)))))
                with mock.patch.dict(sys.modules, {"gpu": gpu}), mock.patch.object(card_draw, "gpu", gpu):
                    card_draw.draw(view, plan)
                drawn = {box: area for box, area in painted}
                for rect, _action, _value in plan.hits:
                    self.assertEqual(drawn.get(tuple(rect)), rect[2] * rect[3], rect)   # Painted whole where it is.
                self.assertEqual(gpu.snapshot(), before)

    def test_a_popover_row_scrolled_off_its_list_draws_nothing(self):
        """The conversations popover's rename field in a row scrolled out of the list: no one-pixel strip (P3)."""
        from angelo_agent import conversations_popover
        view = types.SimpleNamespace(_scissor=canvas_rtl.scissor)
        for backend in BACKENDS:
            with self.subTest(backend=backend), gpu_for(backend) as gpu:
                with scissor_rect.clip(50, 50, 100, 100):
                    with conversations_popover._clip(view, (50, 10, 100, 30)):
                        self.assertTrue(scissor_rect.empty(gpu.rect), gpu.rect)
                        self.assertEqual(gpu.painted((50, 10, 100, 30)), 0)
                    self.assertEqual(gpu.rect, (50, 50, 100, 100))

    def test_library_painter_clip_restores_however_it_ends(self):
        from angelo_agent import library_overlay_draw as look
        for backend in BACKENDS:
            with self.subTest(backend=backend), gpu_for(backend) as gpu:
                painter = look.Painter.__new__(look.Painter)
                painter.clipped = None
                with self.assertRaises(KeyError):
                    with painter.clip({}, (40, 60, 500, 300)):
                        self.assertEqual(painter.clipped, (40, 60, 360, 240))   # What shows: cut to the view.
                        raise KeyError("tile")
                self.assertEqual((gpu.rect, gpu.test, painter.clipped), (VIEWPORT, False, None))


def writers(sources):
    """``(module, line, name)`` for every access to a GPU scissor or colour-mask writer outside ``scissor_rect``."""
    found = []
    for name, text in sources:
        if name == "scissor_rect":
            continue
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, ast.Attribute) and node.attr in WRITERS:
                found.append((name, node.lineno, node.attr))
            elif isinstance(node, ast.ImportFrom) and (any(alias.name in WRITERS for alias in node.names) or (
                    node.module == "gpu.state" and any(alias.name == "*" for alias in node.names))):
                found.append((name, node.lineno, "import"))
            elif isinstance(node, ast.Constant) and node.value in WRITERS:   # getattr(gpu.state, "scissor_set")
                found.append((name, node.lineno, "name"))
    return found


def addon_sources():
    for path in sorted(ADDON.rglob("*.py")):
        rel = path.relative_to(ADDON).with_suffix("")
        if "vendor" not in rel.parts and "web_preview" not in rel.parts:
            yield ".".join(rel.parts), path.read_text(encoding="utf-8")


class ScissorWriterScanTests(unittest.TestCase):
    def test_every_scissor_write_goes_through_scissor_rect(self):
        """A direct ``gpu.state.scissor_set`` could set an empty rectangle Metal ignores or leave a rectangle and its
        test behind; only ``scissor_rect``'s scopes write the scissor, and they always restore it."""
        self.assertEqual(writers(addon_sources()), [])

    def test_scissor_rect_writes_only_in_one_place(self):
        """Inside the helper, the GPU's scissor and masks are written in ``_apply`` alone (the host and the scopes
        call it), never at module level. A static scan cannot follow a name computed at run time
        (``getattr(state, "scissor_" + "set")``); such code would not pass review either."""
        tree = ast.parse((ADDON / "scissor_rect.py").read_text(encoding="utf-8"))
        owner = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef):
                for inner in ast.walk(node):
                    owner.setdefault(id(inner), node.name)
        names = WRITERS + ("depth_mask_set",)
        writes = {owner.get(id(node), "<module>") for node in ast.walk(tree)
                  if (isinstance(node, ast.Attribute) and node.attr in names)
                  or (isinstance(node, ast.Constant) and node.value in names)
                  or (isinstance(node, ast.ImportFrom) and any(alias.name in names + ("*",) for alias in node.names))}
        self.assertEqual(writes, {"_apply"})

    def test_the_scan_reads_the_addon_and_reports_a_direct_writer(self):
        sources = dict(addon_sources())
        self.assertIn("scissor_rect.clip", sources["ui_kit"], "ui_kit clips through the helper")
        for text in ("import gpu\ngpu.state.scissor_set(1, 2, 3, 4)\n",
                     "import gpu\nstate = gpu.state\nstate.scissor_test_set(False)\n",
                     "from gpu.state import color_mask_set\n",
                     "import gpu\ngetattr(gpu.state, 'scissor_set')(0, 0, 1, 1)\n",
                     "import gpu\ngpu.state.__dict__['scissor_test_set'](True)\n",
                     "from gpu.state import *\n"):
            with self.subTest(text=text):
                self.assertTrue(writers([("overlay", text)]))


if __name__ == "__main__":
    unittest.main()
