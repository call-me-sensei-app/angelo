# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cards stand in the same place in every reading direction and clear of what is drawn over the 3D view
(``card_room``; doc/angelo/ui_kit.rst, "Cards over the 3D view").

Evidence: the 2.2.0 engine export's Arabic capture. ``card_host`` mirrored every card across the whole 3D view, so the
bottom-right report card stood bottom-left, over Blender's unmirrored toolbar, Adjust Last Operation and the asset
shelf's Media Studio and Generation Flows pills. A card is now mirrored about its own rectangle (``card_room.axis``),
input maps the pointer about that axis (``canvas_rtl.layout_x``), C's consent regions are registered where the card is
drawn (``card_host_input.drawn_hits``), and every card is placed inside the free span between the side strips and above
the lower rectangles drawn over the view (``card_host_input.measure``, ``card_room.place``).

Generated: every card class in the add-on (``card_gallery``; a card without a factory fails) x a tall and a short view
x interface scale 1 and 2 (narrow) x what is drawn over the view (nothing; the toolbar, Adjust Last Operation and the
shelf with its pills on the left; the sidebar on the right; all of them) x left to right and right to left. Each
plan is also drawn through ``card_draw`` (a ``gpu`` that only tracks the matrix): every hit's control is drawn exactly
where C registers its consent region, including inside a box the draw keeps left to right (the 2.2.0 card-rtl-corner
review's SHOULD-1: the skeleton report's findings were drawn unmirrored over mirrored hits).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import contextlib
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HERE = Path(__file__).resolve().parent
ADDON = HERE.parents[2] / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
sys.path.insert(0, str(HERE))
import card_gallery  # noqa: E402
from angelo_agent import canvas_rtl, card_host_input, card_kit as kit, card_room, ui_text  # noqa: E402
from test_native_scatter_card import VIEW  # noqa: E402

REGIONS = ((1245, 1051), (663, 671))   # The 3D view of a 1920 x 1080 Director window and of a 1024 x 700 one.
SCALES = (1.0, 2.0)                     # 2: the narrow window (fewer interface units across, as plus_menu_audit).
SHELF = 96.0
EPS = 0.5
# Anchored to a point on screen, a card may stand on the other side of it right to left (before it in reading order).
ANCHORED = {("photo_drop_card", "PhotoDropCard")}


def overlays(name, w, h, s):
    """``(items, bottom inset)``: ``(type, rect)`` drawn over a ``w`` x ``h`` view at scale ``s``, as Blender places
    them (``card_room.sort_overlays`` sorts strips by type, never size)."""
    toolbar = ('TOOLS', (0, 0, 46 * s, h))
    hud = ('HUD', (46 * s + 8 * s, SHELF + 40 * s, 270 * s, 150 * s))   # Adjust Last Operation, above the shelf.
    pills = ('PILL', (46 * s + 8 * s, SHELF + 6 * s, 290 * s, 28 * s))   # asset_shelf_add: the shelf's top edge.
    sidebar = ('UI', (w - 280 * s, 0, 280 * s, h))
    header = ('HEADER', (0, h - 26 * s, w, 26 * s))          # The transparent 3D View header,
    tool_header = ('TOOL_HEADER', (0, h - 52 * s, w, 26 * s))   # with the tool header below it.
    footer = ('HEADER', (0, 0, w, 26 * s))                    # The header placed at the bottom (or a footer).
    shelf = ('ASSET_SHELF', (0, 0, w, h * 0.55))              # A tall shelf (two rows at 2x): a cover, never a strip.
    return {"none": ([], 0.0), "left": ([toolbar, hud, pills], SHELF), "right": ([sidebar], 0.0),
            "all": ([toolbar, hud, pills, sidebar], SHELF), "header": ([header, tool_header, toolbar, sidebar], 0.0),
            "bottom": ([footer, toolbar], 0.0), "shelf": ([shelf, toolbar], h * 0.55)}[name]


def no_free_height(covers, x, cw, ch, h, s, inset):
    """Whether no height for a card ``cw`` x ``ch`` at ``x`` is free of every cover in its column (between the shelf
    and the view's top): only then may it stand over one (``card_room.place`` would have found the slot)."""
    gap = card_room.GAP * s
    lowest, top = (inset + gap + ch if inset else ch), h - gap
    column = [c for c in covers if c[0] < x + cw and c[0] + c[2] > x]
    return not any(not any(c[1] < at and c[1] + c[3] > at - ch for c in column)
                   for at in range(int(lowest), int(top) + 1))


def overlaps(a, b):
    return (a[0] < b[0] + b[2] - EPS and a[0] + a[2] > b[0] + EPS
            and a[1] < b[1] + b[3] - EPS and a[1] + a[3] > b[1] + EPS)


def rtl(on):
    return mock.patch.object(ui_text, "is_rtl", lambda: on)


def layout(key, w, h, s, ui, right_to_left):
    """The card's plan, and the axis its draw mirrors about (``card_host_input.mirror_axis``), in that direction."""
    with card_gallery.built(key) as card, rtl(right_to_left):
        plan = card.layout(VIEW, w, h, s, ui)
        return plan, card_host_input.mirror_axis(plan)


class _Gpu:
    """``gpu`` for card_draw and canvas_rtl: no drawing, only the x transform the matrix stack applies (screen x =
    ``t + s * x``) and, at each scissor, the transform its box is drawn with."""

    VIEWPORT = (0, 0, 8192, 8192)   # The whole view (ui_kit.unclipped): never a box of the card's.

    def __init__(self):
        self.stack = [(1.0, 0.0)]
        self.matrix = SimpleNamespace(push=lambda: self.stack.append(self.stack[-1]), pop=self.stack.pop,
                                      translate=self._translate, scale=self._scale)
        self.held = self.VIEWPORT   # The scissor rectangle, kept as a GPU keeps it (scissor_get).
        self.state = SimpleNamespace(
            color_mask_set=lambda *m: None, depth_mask_get=lambda: True, depth_mask_set=lambda value: None,
            blend_set=lambda *a: None, scissor_test_set=lambda *a: None, scissor_get=lambda: self.held,
            scissor_set=self._scissor_set, viewport_get=lambda: self.VIEWPORT)
        self.sets = []   # (scissor, transform) at each scissor_set, a closing inner clip's restore of its outer too

    def _scissor_set(self, *rect):
        self.held = rect
        if rect != self.VIEWPORT:   # card_draw's unclipped baseline: no box.
            self.sets.append((rect, self.stack[-1]))

    @property
    def boxes(self):
        """The transform each clip's box is drawn with: a scissor set again (an inner clip closed, card_draw's clip
        stack restoring the box around it) is that box, not another."""
        seen, out = set(), []
        for rect, transform in self.sets:
            if rect not in seen:
                seen.add(rect)
                out.append(transform)
        return out

    def _translate(self, offset):
        s, t = self.stack[-1]
        self.stack[-1] = (s, t + s * offset[0])

    def _scale(self, factors):
        s, t = self.stack[-1]
        self.stack[-1] = (s * factors[0], t)


class _View:
    """card_draw's ``view`` (chat_view): measures as the layout's VIEW, draws nothing."""
    _font, _mono = VIEW._font, VIEW._mono
    measure = staticmethod(VIEW.measure)

    def __getattr__(self, name):
        return lambda *args, **kwargs: None


def _old_unmirrors(ops, start, hits):
    """card_draw's rule before the 2.2.0 review (S1): a box is unmirrored unless it holds right-to-left text."""
    for op in ops[start + 1:]:
        if op[0] == "unclip":
            return True
        if op[0] in {"text", "mono"} and canvas_rtl.has_rtl(op[1]):
            return False
    return True


def drawn_on_screen(plan, axis, unmirrors=None):
    """Each of ``plan.hits`` where card_draw draws it (region pixels): through the transform in force when the control
    under it is drawn (each control op records its own: a button, checkbox, disclosure, close button or kit
    component), else that of the innermost box clipped around it, else the draw's own (``canvas_rtl.begin(axis)``, as
    card_host's draw); and how many lie in a clipped box and are not symmetric about the card's centre (the hits a box
    drawn the wrong way would move). ``unmirrors`` replaces card_draw's rule (the sensitivity test)."""
    import angelo_agent
    fake, controls = _Gpu(), []

    def record(rect):
        if isinstance(rect, (tuple, list)) and len(rect) == 4:
            controls.append((tuple(rect), fake.stack[-1]))
    from angelo_agent import ui_kit   # The real kit (its unclipped baseline on the stand-in gpu); its draw recorded.
    kit_draw = lambda view, op, *args: record(op[2] if len(op) > 2 else None)   # noqa: E731
    loaded = "angelo_agent.card_draw" in sys.modules

    def still(op):   # A card's own picture (GPU only) draws nothing here, also inside a "screen" op.
        if op[0] == "screen":
            return ("screen", still(op[1])) + tuple(op[2:])
        return ("paint", lambda rect: None, op[2]) if op[0] == "paint" else op
    ops = [still(op) for op in plan.ops]
    try:
        with mock.patch.dict(sys.modules, {"gpu": fake}), mock.patch.object(ui_kit, "draw_op", kit_draw), \
                rtl(axis is not None):
            from angelo_agent import card_draw
            with contextlib.ExitStack() as patches:
                patches.enter_context(mock.patch.object(card_draw, "gpu", fake))
                for name in ("_button", "_checkbox", "_disclosure", "_close_button"):
                    patches.enter_context(mock.patch.object(card_draw, name, lambda view, rect, *a: record(rect)))
                if unmirrors is not None:
                    patches.enter_context(mock.patch.object(card_draw, "unmirrors", unmirrors))
                canvas_rtl.begin(axis or 0)
                base = fake.stack[-1]
                try:
                    card_draw.draw(_View(), SimpleNamespace(ops=ops, hits=plan.hits))
                finally:
                    canvas_rtl.end()
    finally:
        if not loaded:   # Imported here with the stand-in gpu: no later test finds this copy.
            sys.modules.pop("angelo_agent.card_draw", None)
            angelo_agent.__dict__.pop("card_draw", None)
    clips = [op[1] for op in ops if op[0] == "clip"]
    assert len(clips) == len(fake.boxes), (len(clips), len(fake.boxes))

    def inside(rect, cx, cy):
        return rect[0] - EPS <= cx <= rect[0] + rect[2] + EPS and rect[1] - EPS <= cy <= rect[1] + rect[3] + EPS
    shown, boxed = [], 0
    for (x, y, w, h), _action, _value in plan.hits:
        cx, cy = x + w / 2, y + h / 2
        drawn = [(r[2] * r[3], t) for r, t in controls if inside(r, cx, cy)]
        around = [(bw * bh, t) for (bx, by, bw, bh), t in zip(clips, fake.boxes) if inside((bx, by, bw, bh), cx, cy)]
        s, t = min(drawn)[1] if drawn else min(around)[1] if around else base
        boxed += bool(around) and axis is not None and abs((axis - x - w) - x) > EPS
        left, right = sorted((t + s * x, t + s * (x + w)))
        shown.append((left, y, right - left, h))
    return shown, boxed


class GalleryTests(unittest.TestCase):
    def test_every_card_class_has_a_factory(self):
        self.assertEqual(card_gallery.card_classes() - set(card_gallery.FACTORIES), set(),
                         "add a factory to card_gallery for each new card")
        self.assertEqual(set(card_gallery.FACTORIES) - card_gallery.card_classes(), set(), "a factory for no card")


class EveryCardTests(unittest.TestCase):
    def test_every_card_stands_in_its_corner_clear_of_the_overlays_in_both_directions(self):
        self.boxed, self.crowded, self.total = 0, 0, 0
        for key in sorted(card_gallery.FACTORIES):
            for w, h in REGIONS:
                for s in SCALES:
                    for name in ("none", "left", "right", "all", "header", "bottom", "shelf"):
                        with self.subTest(card=key[1], region=(w, h), scale=s, overlays=name):
                            self.check(key, w, h, s, name)
        self.assertGreater(self.boxed, 0, "no hit inside a clipped box: the draw check would prove nothing")
        self.assertLess(self.crowded, self.total, "every configuration crowded: the slot search would be unchecked")
        self.assertGreater(self.crowded, 0, "none crowded: the band rule would be unchecked")

    def check(self, key, w, h, s, name):
        raw, inset = overlays(name, w, h, s)
        room, covers = card_room.sort_overlays(w, h, raw)
        # No span for the narrowest card (scale 2, 663 px, toolbar and sidebar: 11 px): card_host shows it over
        # another area (card_host_area.choose, AreaTests). Only where it stands is exempt here; the draw, the C
        # registration, the mirror and the scale are checked as everywhere.
        handed = bool(room) and room[1] - room[0] < card_room.min_span(s)
        strips = [rect for kind, rect in raw if kind in card_room.STRIPS]
        plans = {}
        for right_to_left in (False, True):
            ui = kit.UiState(bottom_inset=inset, room=room, covers=covers)
            plan, axis = layout(key, w, h, s, ui, right_to_left)
            plans[right_to_left] = plan
            x, y, cw, ch = plan.card
            self.assertEqual(plan.scale, s, "never drawn smaller than the interface scale (FR-12)")
            self.assertTrue(-EPS <= x and x + cw <= w + EPS, ("inside the view", plan.card))
            self.assertLessEqual(y + ch, h + EPS, ("its top (title, close) in the view", plan.card))
            # Its band: from its floor (``Plan.inset``: the highest cover under it, the shelf) to its top. A card
            # taller than its band is scrolled in it by the kit (FR-12: never shrunk), so the band is what must be
            # clear: of every cover in its column and inside the view, crowded or not (no exemption: the review of
            # e959718f024, MUST-2: a card stood over Adjust Last Operation with Accept and Cancel under it).
            floor = float(plan.inset or 0.0)
            band = (x, floor, cw, y + ch - floor)   # No cover's top lies between its floor and its bottom.
            # Crowded by its whole height: the kit scrolls a card taller than its band, so ch is the band's.
            self.crowded += no_free_height(covers, x, cw, plan.full_height or ch, h, s, inset)
            self.total += 1
            self.assertGreaterEqual(floor, (inset or 0) - EPS, "its floor never below the shelf")
            self.assertGreaterEqual(band[1], -EPS, ("its band inside the view", band))
            if not handed:   # The card stands inside the span, never under a side strip or a cover it could clear.
                span = card_room.span(ui) or (0, w)
                self.assertTrue(x >= span[0] - EPS and x + cw <= span[1] + EPS, ("under a strip", span, plan.card))
                for cover in covers:
                    self.assertFalse(overlaps(band, cover), ("over", cover, band))
            self.assertEqual(axis is None, not right_to_left)
            if right_to_left:
                self.assertAlmostEqual(axis, 2 * x + cw)
            # Where the draw puts each hit's control on screen (card_draw through canvas_rtl, as card_host draws
            # it) is where C registers its consent region and the pointer finds it (drawn_hits, layout_x).
            on_screen, boxed = drawn_on_screen(plan, axis)
            self.boxed += boxed
            registered = card_host_input.drawn_hits(plan.hits, axis)
            for (rect, action, _value), shown, (region_rect, _a, _v) in zip(plan.hits, on_screen, registered):
                self.assertEqual([round(v, 3) for v in shown], [round(v, 3) for v in region_rect],
                                 ("drawn where C does not register it", action, rect))
                self.assertTrue(x - EPS <= shown[0] and shown[0] + shown[2] <= x + cw + EPS
                                and y - EPS <= shown[1] and shown[1] + shown[3] <= y + ch + EPS,
                                ("drawn outside the card", action))
                for strip in strips if not handed else ():   # Blender draws them over the card's controls.
                    self.assertFalse(overlaps(shown, strip), ("a control under a side strip", action, strip))
                if not handed:   # The kit cuts every hit to its window above the floor (the card-rtl review, SHOULD-2).
                    self.assertGreaterEqual(shown[1], floor - EPS, ("a control below the card's floor", action))
                for cover in covers if not handed else ():
                    self.assertFalse(overlaps(shown, cover), ("a control under", cover, action))
                px = canvas_rtl.layout_x(shown[0] + shown[2] / 2, axis)
                self.assertAlmostEqual(px, rect[0] + rect[2] / 2, delta=EPS, msg=("press lands elsewhere", action))
            if not handed:   # Scrolled to its end, the last row clears every cover too.
                for box, shown_box in plan.scroll.items():
                    ui = kit.UiState(bottom_inset=inset, room=room, covers=covers,
                                     scroll={box: shown_box["content"]})
                    end, end_axis = layout(key, w, h, s, ui, right_to_left)
                    for (rect, action, _value), shown in zip(end.hits, drawn_on_screen(end, end_axis)[0]):
                        self.assertGreaterEqual(shown[1], float(end.inset or 0.0) - EPS, ("below the floor", action))
                        for cover in covers:
                            self.assertFalse(overlaps(shown, cover), ("at its end, under", cover, action, box))
        if key not in ANCHORED:
            self.assertEqual([round(v, 3) for v in plans[True].card], [round(v, 3) for v in plans[False].card],
                             "the same place in both directions")


class RoomTests(unittest.TestCase):
    def test_with_no_free_height_a_card_scrolls_above_the_covers_it_cannot_clear(self):
        """Scale 2, a 663 x 671 view with the shelf (96), Adjust Last Operation (176-476) and the shelf's pills
        (108-164) in the card's column: no height holds a 300, 420 or 560 px card whole, so its floor is the HUD's
        top and the kit scrolls it in the band above (review of e959718f024, MUST-2: it stood over the HUD)."""
        ui = kit.UiState(bottom_inset=96.0, room=(92.0, 663.0),
                         covers=((100.0, 176.0, 540.0, 300.0), (100.0, 108.0, 300.0, 56.0)))
        for height in (300.0, 420.0, 560.0):
            x0, y_top, floor = card_room.place(ui, 143.0, 647.0, 480.0, height, 2.0, (663.0, 671.0))
            self.assertEqual((y_top, floor), (671.0 - card_room.GAP * 2, 476.0), height)
            plan = SimpleNamespace(card=(x0, y_top - height, 480.0, height), inset=floor)
            self.assertGreaterEqual(card_room.band(plan), card_room.MIN_BAND * 2, "room for its title and a row")

    def test_with_no_free_height_the_title_stands_below_covers_reaching_down_from_the_top(self):
        ui = kit.UiState(room=(0.0, 800.0), covers=((0.0, 574.0, 800.0, 26.0), (0.0, 548.0, 800.0, 26.0),
                                                     (0.0, 100.0, 800.0, 200.0)))
        _x0, y_top, floor = card_room.place(ui, 100.0, 588.0, 300.0, 400.0, 1.0, (800.0, 600.0))
        self.assertEqual((y_top, floor), (548.0 - card_room.GAP, 300.0), "under the header and the tool header")

    def test_side_strips_and_covers_are_sorted_by_shape(self):
        room, covers = card_room.sort_overlays(1000, 800, [('TOOLS', (0, 0, 46, 800)), ('UI', (920, 0, 80, 800)),
                                                           ('HUD', (54, 100, 270, 150))])
        self.assertEqual(room, (46.0, 920.0))
        self.assertEqual(covers, ((54, 100, 270, 150),))
        self.assertEqual(card_room.sort_overlays(1000, 800, []), (None, ()))
        # Strips that meet (or cross) leave no span: a span of no width, never "no strips".
        meet = [('TOOLS', (0, 50, 117, 590)), ('UI', (117, 50, 542, 590))]
        self.assertEqual(card_room.sort_overlays(659, 640, meet)[0], (117.0, 117.0))
        cross = [('TOOLS', (0, 50, 300, 590)), ('UI', (200, 50, 459, 590))]
        self.assertEqual(card_room.sort_overlays(659, 640, cross)[0], (300.0, 300.0))

    def test_a_tall_shelf_is_a_cover_never_a_strip(self):
        """By kind, never by size: two rows of brush previews at 2x in a 600 px view are over half its height; read as
        a left strip, the view lost its whole span (the review of e7d89c4, SHOULD-3)."""
        room, covers = card_room.sort_overlays(1000, 600, [('ASSET_SHELF', (0, 0, 1000, 320)),
                                                           ('TOOLS', (0, 320, 92, 280))])
        self.assertEqual(room, (92.0, 1000.0))
        self.assertEqual(covers, ((0, 0, 1000, 320),))

    def test_stacked_covers_leave_no_card_under_one(self):
        """The nearest height free of every cover in the card's column (review N2): no oscillation."""
        ui = kit.UiState(covers=((0, 300, 500, 50), (0, 400, 500, 50)))
        _x, y_top, _floor = card_room.place(ui, 100, 460, 300, 120, 1.0, (1000, 800))
        for cover in ui.covers:
            self.assertFalse(overlaps((100, y_top - 120, 300, 120), cover), (y_top, cover))

    def test_a_card_moves_into_the_span_and_above_a_cover(self):
        ui = kit.UiState(room=(46.0, 720.0), covers=((54, 100, 400, 150),))
        x0, y_top, floor = card_room.place(ui, 600, 300, 400, 200, 1.0, (1000, 800))
        self.assertEqual(x0, 720 - 20 - 400)
        self.assertEqual(floor, 250.0)
        self.assertGreaterEqual(y_top - 200, 250 + card_room.GAP)

    def test_a_cover_above_the_card_never_lifts_it(self):
        """Adjust Last Operation high in the view (or any upper cover): a card below it stays put, never lifted to
        the view's top over it, and a card at the top stands under it."""
        ui = kit.UiState(covers=((600, 560, 300, 200),))
        self.assertEqual(card_room.place(ui, 600, 220, 400, 200, 1.0, (1000, 800)), (600, 220, 0.0))
        x0, y_top, floor = card_room.place(ui, 600, 780, 400, 200, 1.0, (1000, 800))
        self.assertEqual((x0, y_top, floor), (600, 560 - card_room.GAP, 0.0))
        # Both: above the lower cover, under the upper one.
        ui = kit.UiState(covers=((600, 0, 300, 150), (600, 600, 300, 150)))
        x0, y_top, floor = card_room.place(ui, 600, 250, 400, 200, 1.0, (1000, 800))
        self.assertEqual(floor, 150.0)
        self.assertTrue(y_top - 200 >= 150 + card_room.GAP and y_top <= 600 - card_room.GAP, y_top)

    def test_a_long_label_never_reaches_past_the_narrowest_card(self):
        """A card the span narrowed to MIN_WIDTH, with labels as long as a long translation's (German, Russian):
        every button stays inside the card, its label whole, wrapped inside the button (card_kit.Builder.buttons: text
        is wrapped, never cut)."""
        for s in SCALES:
            ui = kit.UiState(room=(0.0, card_room.MIN_WIDTH * s))   # Exactly the narrowest card: no margins left.
            b = kit.Builder(VIEW, s, 480 * s, ui)
            long = "Alle Ergebnisse dieser Prüfung erneut als Bericht in einem neuen Fenster öffnen"
            b.buttons([("ok", None, long, "primary", True)], left=[("other", None, long + " und", "ghost", True)])
            plan = b.place(0, 600 * s, False, (1000 * s, 800 * s))
            x, _y, w, _h = plan.card
            self.assertEqual(w, card_room.MIN_WIDTH * s)
            for (hx, _hy, hw, _hh), action, _value in plan.hits:
                with self.subTest(scale=s, action=action):
                    self.assertTrue(x - EPS <= hx and hx + hw <= x + w + EPS, ((hx, hw), (x, w)))
            labels = sorted(" ".join(op[2].split()) for op in plan.ops if op[0] == "button")
            self.assertEqual(labels, sorted([long, long + " und"]), "every label whole")

    def test_a_card_is_never_drawn_smaller_than_the_interface_scale(self):
        """FR-12: both sides of the threshold (card_room.min_span) at the interface scale itself. A span at least that
        wide holds the card at full size, narrowed to it, its controls inside; a narrower one leaves it at the
        narrowest width (the host shows it over another area: AreaTests), never a smaller card."""
        def plan_in(span, scale=2.0):
            def build(at):
                b = kit.Builder(VIEW, at, 480 * at, kit.UiState(room=(92.0, 92.0 + span)))
                b.buttons([("ok", None, "Accept", "primary", True)])
                return b.place(300, 600, False, (2000, 671))
            return kit.fit(build, 2000, 671, scale)
        usable = card_room.min_span(2.0)
        self.assertEqual(usable, (card_room.MIN_WIDTH + 2 * card_room.MARGIN) * 2.0)
        plan = plan_in(usable)
        x, _y, w, _h = plan.card
        self.assertEqual(plan.scale, 2.0)
        self.assertTrue(92 - EPS <= x and x + w <= 92 + usable + EPS, plan.card)
        for (hx, _hy, hw, _hh), _action, _value in plan.hits:
            self.assertTrue(92 - EPS <= hx and hx + hw <= 92 + usable + EPS)
        narrow = plan_in(11)   # Scale 2 in a 1024 x 700 window: the toolbar and the sidebar leave 11 px.
        self.assertEqual(narrow.scale, 2.0, "never drawn smaller")
        self.assertAlmostEqual(narrow.card[2], card_room.MIN_WIDTH * 2.0)

    def test_width_never_wider_than_the_span(self):
        self.assertEqual(card_room.width(kit.UiState(room=(46.0, 520.0)), 480, 1.0), 520 - 46 - 40)
        self.assertEqual(card_room.width(kit.UiState(), 480, 1.0), 480)
        self.assertEqual(card_room.width(kit.UiState(room=(0.0, 260.0)), 480, 1.0), card_room.MIN_WIDTH)
        self.assertEqual(card_room.width(kit.UiState(room=(0.0, 100.0)), 480, 1.0), card_room.MIN_WIDTH,
                         "too narrow: the narrowest card (its host avoids such a span: card_host_area)")
        self.assertEqual(card_room.place(kit.UiState(room=(0.0, 100.0)), 600, 300, 240, 200, 1.0, (1000, 800))[0],
                         0.0, "centred over the span, never past the view's edge")

    def test_a_card_wider_than_the_span_with_margins_is_centred_in_it(self):
        """Blender draws the sidebar over the view: a card under it is cut off (the narrow capture)."""
        x0 = card_room.place(kit.UiState(room=(116.0, 657.0)), 300, 400, 480, 200, 2.0, (1241, 1020))[0]
        self.assertTrue(116 <= x0 and x0 + 480 <= 657, x0)

    def test_without_overlays_nothing_moves(self):
        self.assertEqual(card_room.place(kit.UiState(), 600, 300, 400, 200, 1.0, (1000, 800)), (600, 300, 0.0))


class SensitivityTests(unittest.TestCase):
    def test_the_draw_check_fails_with_the_unmirror_rule_before_the_review(self):
        """The generated check must be able to fail: with card_draw's old rule (a box is unmirrored unless it holds
        right-to-left text), the skeleton report's findings are drawn where C does not register them."""
        key = ("skeleton_report_card", "SkeletonReportCard")
        found = None
        for (w, h), s in ((size, scale) for size in ((663, 400),) + REGIONS for scale in SCALES):
            plan, axis = layout(key, w, h, s, kit.UiState(), True)   # A view short enough that its findings scroll.
            if drawn_on_screen(plan, axis)[1]:
                found = plan, axis
                break
        self.assertIsNotNone(found, "no size where the findings scroll: the sensitivity test proves nothing")
        plan, axis = found
        registered = [r for r, _a, _v in card_host_input.drawn_hits(plan.hits, axis)]
        now, _ = drawn_on_screen(plan, axis)
        old, _ = drawn_on_screen(plan, axis, unmirrors=_old_unmirrors)
        self.assertEqual([[round(v, 3) for v in r] for r in now], [[round(v, 3) for v in r] for r in registered])
        self.assertNotEqual([[round(v, 3) for v in r] for r in old], [[round(v, 3) for v in r] for r in registered])


class SourceTests(unittest.TestCase):
    """The host draws, maps input and registers consent about the same axis; callers pass on-screen pixels."""

    def source(self, name):
        return (ADDON / name).read_text(encoding="utf-8")

    def test_the_host_mirrors_and_maps_about_the_cards_own_axis(self):
        host = self.source("card_host.py")
        self.assertIn("canvas_rtl.begin(state.axis or 0)", host)
        self.assertIn("canvas_rtl.layout_x(event.mouse_x - region.x, state.axis)", host)
        self.assertNotIn("pointer_x(", host, "never mirrored across the view")
        modal = host.split("    def modal(", 1)[1].split("\n    def ", 1)[0]
        self.assertIn("over = view_overlap.owns(area, region, event.mouse_x, event.mouse_y)", modal,
                      "a press Blender gives the sidebar or header never acts on the card (MUST-1)")
        self.assertIn("card_host_area.target_area(window, card)", host, "the area with room hosts the card")
        sync = self.source("card_host_input.py").split("def sync(", 1)[1].split("\ndef ", 1)[0]
        # Consent regions where the card is drawn: the hits as drawn about the card's axis, given to C unscaled and
        # never mirrored again (Wave 4 names them through ``mine``, with each control's identity).
        self.assertRegex(sync, r"mine = \[[^\n]*drawn_hits\(hits, state\.axis\)\]")
        self.assertRegex(sync, r"grant_guard\.canvas_regions\([^)]*\bmine, 1\.0, False")

    def test_the_consent_regions_c_gets_are_the_rectangles_as_drawn(self):
        """W-25 sweep review: sync gives C each grant's rectangle where the mirrored draw put it, with the control's
        identity, unscaled (1.0) and never mirrored again (False): run, not read from the source."""
        captured = []
        guard = SimpleNamespace(canvas_regions=lambda *args, **kwargs: captured.append((args, kwargs)))
        package = sys.modules["angelo_agent"]
        hits = [((10, 20, 30, 40), "approve", 1), ((60, 20, 30, 40), "other", 2)]
        state = SimpleNamespace(arming=SimpleNamespace(drawn=lambda _pairs: None), keyboard=False, serial=7,
                                card=SimpleNamespace(grants=frozenset({"approve"})), window=None, rebase=False,
                                plan=SimpleNamespace(hits=hits, card=(0, 0, 100, 100)))
        region = SimpleNamespace(x=5, y=6, width=200, height=200)
        with mock.patch.dict(sys.modules, {"bpy": SimpleNamespace(context=SimpleNamespace(window="W")),
                                           "angelo_agent.grant_guard": guard}), \
                mock.patch.object(package, "grant_guard", guard, create=True), \
                mock.patch.object(card_host_input, "mirror_axis", lambda _plan: 150), \
                mock.patch.object(card_host_input, "_cover", lambda *_args: None):
            card_host_input.sync(state, region)
        (window, given_region, surface, regions, scale, mirrored), kwargs = captured[0]
        self.assertEqual((window, given_region, surface, scale, mirrored), ("W", region, "card", 1.0, False))
        self.assertEqual(regions, [((110, 20, 30, 40), "approve", (7, 1)), ((60, 20, 30, 40), "other", (7, 2))])
        self.assertEqual(kwargs["shielded"], frozenset({"approve"}))

    def test_callers_ask_with_on_screen_pixels(self):
        for name in ("connect_hero.py", "session_rail_input.py"):
            for node in ast.walk(ast.parse(self.source(name))):
                if isinstance(node, ast.Call) and ast.unparse(node.func).endswith("card_host.takes_input"):
                    with self.subTest(module=name):
                        self.assertNotIn("pointer_x", ast.unparse(node.args[1]), "a mirrored x misses the card")
                        self.assertIn("region.x", ast.unparse(node.args[1]))

    def test_every_card_reads_its_width_back_from_the_builder(self):
        """A card that laid out from its own ``width`` after building drew past a card a sidebar narrowed (About's
        licence link, found by the generated check): it reads ``Builder.width`` (card_room.width) instead."""
        for path in sorted(ADDON.glob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for function in (n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)):
                for node in ast.walk(function):
                    if not (isinstance(node, ast.Assign) and isinstance(node.value, ast.Call)
                            and ast.unparse(node.value.func).endswith("Builder") and len(node.value.args) >= 3
                            and isinstance(node.value.args[2], ast.Name)):
                        continue
                    name, builder = node.value.args[2].id, ast.unparse(node.targets[0])
                    later = sorted(n.lineno for n in ast.walk(function) if isinstance(n, ast.Name) and n.id == name
                                   and n.lineno > node.end_lineno)
                    if later:
                        with self.subTest(module=path.name, function=function.name):
                            self.assertIn("%s = %s.width" % (name, builder),
                                          ast.get_source_segment(path.read_text(encoding="utf-8"), function))

    def test_the_scrim_and_anchors_are_never_mirrored(self):
        draw = self.source("card_draw.py")
        for kind in ('"scrim"', '"screen"'):
            branch = draw.split("kind == %s:" % kind, 1)[1].split("elif kind", 1)[0]
            self.assertIn("canvas_rtl.unmirrored()", branch, kind)


if __name__ == "__main__":
    unittest.main()
