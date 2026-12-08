# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Every card is drawn where its hits are, at every interface scale, scrolled anywhere, in both reading directions
(doc/angelo/ui_kit.rst, "Cards and the interface scale"; 2.2.0 card kit review MUST-1, SHOULD-2, SHOULD-3, SHOULD-5).

Evidence: at Resolution Scale 2 in a 1024 x 700 window the preview review card scrolled below its heading, and its
"What this preview does" list (a scroll box) ended the card's clip: the checkbox, Cancel and Accept were drawn outside
the card, dead, and the wheel over the list scrolled the card instead. The scale check saw nothing: it read hits only,
on 6 of the 26 card kinds.

Generated over ``card_gallery`` (every card class), a tall and a short 3D view, scale 1, 2 and 4, left to right and
right to left, each scroll box scrolled through to its end. ``card_draw.draw`` runs on a stand-in ``gpu`` that keeps
the scissor in force; each control is recorded as it is drawn:

- the part of it the scissor lets through is inside the card;
- right to left, it is drawn mirrored with the card (where ``card_host_input.drawn_hits`` puts its hit);
- the wheel over a scroll box turns that box (the innermost), and the card's own section around it once it is at
  its end;
- Tab to any control brings it whole into its scroll window;
- a card that scrolls keeps its title in view.
"""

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
from test_native_scatter_card import VIEW  # noqa: E402

REGIONS = ((1037, 971), (663, 671))   # The 3D view of a 1600 x 1000 and of a 1024 x 700 Director window.
SCALES = (1.0, 2.0, 4.0)
EPS = 1.0
CONTROLS = ("_button", "_checkbox", "_disclosure", "_close_button")


class Permissive(types.ModuleType):
    """A stand-in ``gpu``: what a card's own picture draws with (shaders, batches) does nothing."""

    def __getattr__(self, name):
        return mock.MagicMock(name="gpu." + name)


def fake_gpu():
    gpu = Permissive("gpu")
    gpu.scissor = None
    on = {"test": False}

    def test_set(value):
        on["test"] = value
        if not value:
            gpu.scissor = None

    def scissor_set(*rect):
        on["rect"] = rect   # Kept while the test is off, as a GPU keeps it (``scissor_get``).
        gpu.scissor = rect if on["test"] else None
    gpu.state = types.SimpleNamespace(blend_set=lambda mode: None, scissor_test_set=test_set, scissor_set=scissor_set,
                                      scissor_get=lambda: on.get("rect", (0, 0, 4096, 4096)),
                                      color_mask_set=lambda *m: None, viewport_get=lambda: (0, 0, 4096, 4096),
                                      depth_mask_get=lambda: True, depth_mask_set=lambda value: None)
    gpu.matrix = types.SimpleNamespace(push=lambda: None, pop=lambda: None, translate=lambda v: None,
                                       scale=lambda v: None)
    return gpu


class DrawView:
    _font, _mono = VIEW._font, VIEW._mono

    def __getattr__(self, name):
        return getattr(VIEW, name) if name in ("measure", "wrap") else (lambda *a, **k: None)


def cut(rect, scissor):
    if scissor is None:
        return rect
    x0, y0 = max(rect[0], scissor[0]), max(rect[1], scissor[1])
    x1, y1 = min(rect[0] + rect[2], scissor[0] + scissor[2]), min(rect[1] + rect[3], scissor[1] + scissor[3])
    return (x0, y0, x1 - x0, y1 - y0) if x1 > x0 and y1 > y0 else None


def inside(rect, outer):
    return (rect[0] >= outer[0] - EPS and rect[1] >= outer[1] - EPS and rect[0] + rect[2] <= outer[0] + outer[2] + EPS
            and rect[1] + rect[3] <= outer[1] + outer[3] + EPS)


@contextlib.contextmanager
def drawing():
    """``card_draw`` on the stand-in ``gpu``, its controls recorded as ``(name, rect on screen, mirrored)``."""
    gpu = fake_gpu()
    with mock.patch.dict(sys.modules, {"gpu": gpu, "gpu.types": Permissive("gpu.types")}):
        from angelo_agent import card_draw, ui_kit
        drawn = []

        def recorder(name):
            def record(view, rect, *rest, **_kw):
                mirrored = canvas_rtl.mirrored()
                if mirrored:
                    rect = (canvas_rtl._width - rect[0] - rect[2], rect[1], rect[2], rect[3])
                drawn.append((name, cut(rect, gpu.scissor), mirrored))
            return record
        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.object(card_draw, "gpu", gpu))
            for name in CONTROLS:
                stack.enter_context(mock.patch.object(card_draw, name, recorder(name)))
            kit_record = recorder("kit")
            stack.enter_context(mock.patch.object(ui_kit, "draw_op", lambda view, op, scale: kit_record(
                view, op[2]) if not op[1].endswith("popover") else None))
            yield card_draw, drawn


def draw(plan, rtl):
    from angelo_agent import card_host_input
    with drawing() as (card_draw, drawn), mock.patch.object(ui_text, "is_rtl", lambda: rtl):
        axis = card_host_input.mirror_axis(plan)
        canvas_rtl.begin(axis or 0)
        try:
            card_draw.draw(DrawView(), plan)
        finally:
            canvas_rtl.end()
    return drawn


def layout(card, region, scale, rtl, ui):
    """``card`` (built once per check by ``card_gallery.built``) laid out again, as the host does on every redraw."""
    ui.view_w = float(region[0])   # As card_host_input.measure reads it.
    with mock.patch.object(ui_text, "is_rtl", lambda: rtl):
        return card.layout(VIEW, region[0], region[1], scale, ui)


def scrolled(plan):
    """``UiState`` scroll offsets that show every part of every scroll box once (one box at a time)."""
    offsets = [{}]
    for key, box in plan.scroll.items():
        offset, step = 0.0, max(1.0, box["visible"] / 2)
        while offset < box["content"] - box["visible"]:
            offset = min(offset + step, box["content"] - box["visible"])
            offsets.append({key: offset})
    return offsets


class EveryCardDrawTests(unittest.TestCase):
    def test_every_card_is_drawn_where_its_hits_are(self):
        for key in sorted(card_gallery.FACTORIES):
            for region in REGIONS:
                for scale in SCALES:
                    for rtl in (False, True):
                        with self.subTest(card=key[1], region=region, scale=scale, rtl=rtl):
                            self.check(key, region, scale, rtl)

    def check(self, key, region, scale, rtl):
        with card_gallery.built(key) as card:
            self.check_card(card, region, scale, rtl)

    def check_card(self, card, region, scale, rtl):
        first = layout(card, region, scale, rtl, kit.UiState())
        for offsets in scrolled(first):
            plan = layout(card, region, scale, rtl, kit.UiState(scroll=dict(offsets)))
            for name, visible, mirrored in draw(plan, rtl):
                if visible is not None:
                    self.assertTrue(inside(visible, plan.card), ("drawn outside the card", name, visible, offsets))
                self.assertEqual(mirrored, rtl, ("drawn unmirrored, away from its hit", name))
            for (rect, action, value) in plan.hits:
                self.assertTrue(inside(rect, plan.card), ("a hit outside the card", action, value))
            self.wheel(plan)
        self.title_stays(first)
        self.tab_shows(card, region, scale, rtl, first)

    def wheel(self, plan):
        """At a point of each scroll box that no smaller box covers, the wheel turns it while it can move that way,
        and passes on at its end."""
        def area(rect):
            return rect[2] * rect[3]
        for key, box in plan.scroll.items():
            x, y, w, h = box["rect"]
            inner = [other["rect"] for name, other in plan.scroll.items()
                     if name != key and other["rect"][3] > 0 and area(other["rect"]) < area(box["rect"])]
            spot = next(((px, py) for px in (x + 2, x + w / 2, x + w - 2) for py in (y + 2, y + h / 2, y + h - 2)
                         if not any(r[0] <= px <= r[0] + r[2] and r[1] <= py <= r[1] + r[3] for r in inner)), None)
            if h <= 0 or spot is None:
                continue
            self.assertEqual(kit.scroll_box_at(plan, *spot), key, "the innermost box takes the wheel")
            most = box["content"] - box["visible"]
            for delta in (1.0, -1.0):
                can = box["offset"] < most - 1e-6 if delta > 0 else box["offset"] > 1e-6
                turned = kit.scroll_box_at(plan, *spot, delta)
                if can:
                    self.assertEqual(turned, key, ("the wheel turns the box under it", key, delta))
                else:
                    self.assertNotEqual(turned, key, ("a box at its end passes the wheel on", key, delta))
            for other in inner:   # Over a box inside it: that box first.
                cx, cy = other[0] + other[2] / 2, other[1] + other[3] / 2
                self.assertNotEqual(kit.scroll_box_at(plan, cx, cy), key, "an outer box took an inner box's wheel")

    def title_stays(self, plan):
        section = next((index for index, op in enumerate(plan.ops) if op[0] == "clip" and op[2:] == ("section",)),
                       None)
        if section is None or "card" not in plan.scroll or plan.scroll["card"].get("whole"):
            return   # A view too short for the title and a row's window scrolls all of it (card_kit_fit.auto_scroll).
        texts = [index for index, op in enumerate(plan.ops) if op[0] in ("text", "mono")]
        self.assertTrue(texts and texts[0] < section, "a scrolled card's title scrolls away")

    def tab_shows(self, card, region, scale, rtl, first):
        """Tab to each stop of a scrolling card, each copy of a control its own stop (``card_kit_focus``): the focused
        copy is drawn whole inside the window it scrolls in (or as much as the window holds), else inside the card."""
        if not first.scroll:
            return
        from angelo_agent import card_kit_focus
        for at, target in enumerate(first.focus_order):
            ui = kit.UiState()
            ui.focus, ui.focus_k = target, card_kit_focus.occurrence(first.focus_order, at)
            layout(card, region, scale, rtl, ui)
            moved = layout(card, region, scale, rtl, ui)   # As the host lays it out again at the offset Tab set.
            if target in moved.withheld:   # A licence group taller than any window here: offered nowhere, drawn so.
                self.assertEqual([rect for rect, action, value in moved.hits if (action, value) == target], [])
                continue
            rect = moved.focus_rect
            self.assertIsNotNone(rect, ("Tab focused nothing drawn", target))
            # Hit whole where it is drawn (pinned over the window's top, or wholly inside its window: a control
            # scrolled partly out has its hit cut to the window), or as much as a window shorter than it holds.
            hits = [r for r, action, value in moved.hits if (action, value) == target]
            whole = any(hit[0] - EPS <= rect[0] and hit[1] - EPS <= rect[1] and rect[0] + rect[2] <= hit[0] + hit[2] + EPS
                        and rect[1] + rect[3] <= hit[1] + hit[3] + EPS for hit in hits)   # Drawn inside a hit.
            windows = [box["rect"][3] for box in moved.scroll.values() if "whole" in box]   # Sections, not text boxes.
            self.assertTrue(whole or any(h[3] >= w - EPS for h in hits for w in windows),   # Fills its window.
                            ("Tab left a control out of view", target, rect, hits))


class CallerTests(unittest.TestCase):
    def test_a_page_that_draws_card_ops_hands_on_its_clips(self):
        """The AI Providers page draws its plan's card ops through ``card_draw._op``: it passes the open clips, so a clip
        among them nests like a card's (it passed an ExitStack, and its first clip raised)."""
        import test_native_providers_page as pages
        from angelo_agent import providers_page_layout as page
        plan = page.layout(pages.FakeView(), pages.model(), 1100, 2000, 1.0, kit.UiState())
        plan.ops[1:1] = [("clip", (0, 0, 400, 400)), ("clip", (100, 100, 400, 400)),
                         ("shape", (120, 120, 10, 10), (1, 1, 1, 1), 0), ("unclip",), ("unclip",)]
        with drawing() as (_card_draw, _drawn):
            import importlib
            from angelo_agent import providers_page_draw
            importlib.reload(providers_page_draw)   # On the stand-in gpu.
            providers_page_draw.draw(DrawView(), plan, 1100, 2000)
            self.assertIsNone(sys.modules["gpu"].scissor, "every clip closed")


if __name__ == "__main__":
    unittest.main()
