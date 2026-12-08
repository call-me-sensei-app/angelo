# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Hover, pressed, keyboard-focus and disabled states of canvas controls (``canvas_controls``), without Blender.

The window suite ``test_blender_canvas_states`` proves the same states in the
running app with screenshots; these tests pin the rules.

Coverage limits (review ag1-0301, constructed): the edge fixtures rebuild press selection and use the chat's release
helper, and the Studio guard checks for the name ``takes``, so swapping ``x`` and ``y`` in Studio's tile-release check
(``studio_input``) would still pass here; Studio's right press is not driven through its handler. The scaled-tooltip
fixture supplies its own logical-height accessor, so removing ``chat_view.layout_height()`` from the tooltip fit, or
returning device pixels from it, would also still pass.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import canvas_controls as cc  # noqa: E402

TEAM = ((10, 100, 200, 40), "welcome_team", "")
CLAUDE = ((10, 50, 200, 40), "welcome_connect", "claude_subscription")
SEND = ((250, 50, 28, 28), cc.DISABLED, cc.SEND_EMPTY)
LINK = ((10, 10, 120, 20), "settings", None)
HITS = [TEAM, CLAUDE, SEND, LINK]


class Window:
    def __init__(self):
        self.cursors = []

    def cursor_set(self, cursor):
        self.cursors.append(cursor)


class Redraw:
    def __init__(self):
        self.count = 0

    def __call__(self):
        self.count += 1


def key(kind, shift=False, unicode="", value='PRESS'):
    return SimpleNamespace(type=kind, value=value, shift=shift, ctrl=False, oskey=False, alt=False, unicode=unicode)


class TooltipFitTests(unittest.TestCase):
    def test_chat_canvas_tooltips_use_logical_height_at_scaled_sizes(self):
        import angelo_agent
        for width, height, scale in ((84, 117, 4), (117, 126, 2), (150, 138, 1.5)):
            with self.subTest(width=width, height=height, scale=scale):
                region = SimpleNamespace(width=width * scale, height=height * scale)
                view = SimpleNamespace(_font=0, layout_height=lambda: region.height / scale,
                                       wrap=lambda value, *_: [(value, 0)], shape=lambda *args: None,
                                       text=lambda *args: None, measure=lambda value, size, font: len(value) * size / 2)
                bpy = SimpleNamespace(context=SimpleNamespace(region=region))
                gpu = SimpleNamespace(state=SimpleNamespace(blend_set=lambda mode: None))
                anchor = (8, 24, 28, 28)
                state = dict(hits=[(anchor, "attach", None)], hover=("attach", None), hover_since=0,
                             hit_labels={("attach", None): "Add"}, composer_card=(2, 2, width - 4, height - 2))
                with patch.dict(sys.modules, {"gpu": gpu, "bpy": bpy, "angelo_agent.chat_view": view}), \
                        patch.object(angelo_agent, "chat_view", view, create=True), patch.object(cc, "ring"):
                    cc.draw_canvas(state, width)
                self.assertIsNotNone(state["tip_rect"], "the canvas can fit a whole tooltip above the anchor")
                x, y, w, h = state["tip_rect"]
                self.assertLessEqual(y + h, height - 8, "the tooltip's bound is in canvas layout units")
                self.assertGreater(y, anchor[1] + anchor[3])

    def test_short_tooltips_stream_only_visible_rows_and_one_overflow_probe(self):
        for width, height, scale, maximum in ((84, 117, 1, 5), (169, 129.5, 1.25, 4), (84, 22, 1, 0)):
            with self.subTest(width=width, height=height, scale=scale):
                consumed, painted = [], []

                def stream(text, room, size, font, *, scale):
                    for row in text.split():
                        consumed.append(row)
                        yield row, 0

                def cached_wrap(*args):
                    self.fail("a tooltip must not materialize the full draft before taking its visible rows")

                view = SimpleNamespace(_font=0, iter_wrap=stream, wrap=cached_wrap, shape=lambda *a: None,
                                       text=lambda value, *_: painted.append(value),
                                       measure=lambda value, size, font: len(value) * size / 2)
                gpu = SimpleNamespace(state=SimpleNamespace(blend_set=lambda mode: None))
                with patch.dict(sys.modules, {"gpu": gpu}), patch.object(cc, "ring"):
                    rect = cc.tip(view, (20, 36, 30, 18), "preview " * 4000, scale, width, height, allow_window=False)
                    fit_rows = len(consumed)
                    cc.tip_fits(view, "preview " * 4000, scale, width, height)   # The window hand-off's test.
                    self.assertLess(len(consumed) - fit_rows, 4000, "deciding whether it fits is lazy too")
                    del consumed[fit_rows:]
                self.assertEqual(len(consumed), maximum + bool(maximum))
                self.assertEqual(len(painted), maximum)
                if maximum:
                    x, y, w, h = rect
                    self.assertTrue(0 <= x < x + w <= width and 0 <= y < y + h <= height)
                    self.assertTrue(painted[-1].endswith("…"))
                else:
                    self.assertIsNone(rect)

    @staticmethod
    def _rows_view(painted):
        def stream(text, room, size, font, *, scale):
            return ((row, 0) for row in text.split())
        return SimpleNamespace(_font=0, iter_wrap=stream, wrap=None, shape=lambda *a: None,
                               text=lambda value, *_: painted.append(value),
                               measure=lambda value, size, font: len(value) * size / 2)

    def test_the_fit_check_and_the_painter_share_the_anchored_row_budget(self):
        # Window tooltip r7 MUST 4: a 160 x 160 region holds eight rows, but with the bubble kept beside the anchor
        # (20, 67, 100, 26) each side holds two. The fit check must judge by the painter's budget, or a tip the
        # painter shortens is never offered to the window whole. Fails if tip_fits ignores the anchor again.
        anchor, gpu = (20, 67, 100, 26), SimpleNamespace(state=SimpleNamespace(blend_set=lambda mode: None))
        self.assertEqual(cc.tip_row_limit(1, 160, anchor, keep_anchor=True), 2)
        self.assertEqual(cc.tip_row_limit(1, 160), 8)
        for rows, fits in ((2, True), (3, False), (6, False)):
            with self.subTest(rows=rows):
                painted, message = [], " ".join("row%d" % i for i in range(rows))
                view = self._rows_view(painted)
                self.assertEqual(cc.tip_fits(view, message, 1, 160, 160, anchor, keep_anchor=True), fits)
                self.assertTrue(cc.tip_fits(view, message, 1, 160, 160), "the whole region holds all of them")
                with patch.dict(sys.modules, {"gpu": gpu}), patch.object(cc, "ring"):
                    cc.tip(view, anchor, message, 1, 160, 160, keep_anchor=True, allow_window=False)
                self.assertEqual(len(painted), min(rows, 2))
                self.assertEqual(painted[-1].endswith("…"), not fits, "only a tip judged too big is shortened")

    def test_tip_reports_the_window_request_apart_from_the_painted_rectangle(self):
        # Window tooltip r7 MUST 2: the window's accepted request (renewed by cached waiting frames) and the painted
        # rectangle (covered by the chat) are different values. Fails if tip() returns or stores one as the other.
        request, painted = ("row", (1, 2, 3, 4), True), []
        view = self._rows_view(painted)
        with patch.object(cc, "tip_fits", return_value=False), \
                patch.object(cc.window_tips, "in_window", return_value=request):
            self.assertIsNone(cc.tip(view, (20, 67, 100, 26), "row", 1, 160, 160, keep_anchor=True))
        self.assertEqual(cc.last_window_request, request)
        self.assertEqual(painted, [], "nothing painted in the region when the window took the tip")
        gpu = SimpleNamespace(state=SimpleNamespace(blend_set=lambda mode: None))
        with patch.dict(sys.modules, {"gpu": gpu}), patch.object(cc, "ring"):
            rect = cc.tip(view, (20, 67, 100, 26), "row", 1, 160, 160, keep_anchor=True, allow_window=False)
        self.assertEqual(len(rect), 4)
        self.assertIsNone(cc.last_window_request, "a painted tip leaves no window request behind")

    def test_the_chat_keeps_the_request_and_the_painted_rectangle_in_their_own_fields(self):
        import angelo_agent
        request, box = ("row", (1, 2, 3, 4), True), (5, 6, 70, 30)
        view = SimpleNamespace(layout_height=lambda: 200)

        def window_draw(*_args, **_kwargs):
            cc.last_window_request = request

        def painted_draw(*_args, **_kwargs):
            cc.last_tip_layout = box
            return box

        for draw, tip, rect in ((window_draw, request, None), (painted_draw, None, box)):
            with self.subTest(window=tip is not None):
                state = {}
                with patch.dict(sys.modules, {"angelo_agent.chat_view": view}), \
                        patch.object(angelo_agent, "chat_view", view, create=True), \
                        patch.object(cc, "draw", draw):
                    cc.draw_canvas(state, 300)
                self.assertEqual(state["window_tip"], tip, "marble_frames renews this request")
                self.assertEqual(state["tip_rect"], rect, "chat covers take this rectangle")


class PointerTests(unittest.TestCase):
    def test_a_control_under_the_pointer_shows_a_hand_and_redraws_once(self):
        window, redraw, state = Window(), Redraw(), {}
        self.assertTrue(cc.pointer(window, redraw, state, 20, 60, HITS))
        self.assertEqual(state["hover"], ("welcome_connect", "claude_subscription"))
        self.assertEqual(window.cursors, ["HAND_POINT"])
        self.assertTrue(cc.pointer(window, redraw, state, 30, 70, HITS))
        self.assertEqual(redraw.count, 1, "Moving within the same control does not redraw again")
        self.assertFalse(cc.pointer(window, redraw, state, 400, 400, HITS))
        self.assertIsNone(state["hover"])
        self.assertEqual(redraw.count, 2)

    def test_a_disabled_control_gets_the_not_allowed_pointer_and_its_reason(self):
        window, state = Window(), {}
        self.assertTrue(cc.pointer(window, Redraw(), state, 260, 60, HITS))
        self.assertEqual(window.cursors, ["STOP"])
        self.assertEqual(state["hover"], (cc.DISABLED, cc.SEND_EMPTY))
        self.assertNotIn((cc.DISABLED, cc.SEND_EMPTY), cc.focus_order(HITS), "Disabled controls take no focus")

    def test_the_first_containing_hit_wins_as_on_click(self):
        overlapping = [((0, 0, 100, 100), "first", None), ((0, 0, 50, 50), "second", None)]
        self.assertEqual(cc.hit_at(overlapping, 10, 10)[1], "first")

    def test_hover_takes_an_edge_as_a_click_does(self):
        """An inset control registered first, on its exact top and right edges: hover names what a click there runs
        (chat_hit_testing.contains, half-open), never the inset when the click would go to the control under it."""
        from angelo_agent.chat_hit_testing import contains
        inset, under = ((78, 78, 20, 20), "attach", None), ((0, 0, 100, 100), "choose", None)
        hits = [inset, under]
        for x, y in ((98, 88), (88, 98), (98, 98), (78, 78), (88, 88), (99, 99)):
            clicked = next((hit for hit in hits if contains(hit[0], x, y)), None)
            self.assertEqual(cc.hit_at(hits, x, y), clicked, (x, y))
        self.assertEqual(cc.hit_at(hits, 98, 88)[1], "choose", "the inset's right edge is outside it")


    def test_press_shows_until_release_and_leaving_clears_everything(self):
        redraw, state = Redraw(), {"focus": ("settings", None)}
        cc.pointer(Window(), redraw, state, 20, 60, HITS)
        cc.press(redraw, state, CLAUDE)
        self.assertEqual(cc.state_of(state, *CLAUDE[1:]), "pressed")
        self.assertIsNone(state["focus"], "A pointer click ends keyboard focus")
        cc.release(redraw, state)
        self.assertEqual(cc.state_of(state, *CLAUDE[1:]), "hover")
        cc.press(redraw, state, CLAUDE)
        cc.leave(redraw, state)
        self.assertIsNone(state["hover"])
        self.assertIsNone(state["pressed"])
        self.assertNotIn("pointer", state)


class EdgeTests(unittest.TestCase):
    """2.3.0 (Codex r1 of the hover-edge fix): hover, press and release agree on every edge because each takes its
    hit through one selector, ``canvas_controls.takes``: a control half-open, as a release is revalidated
    (``chat_hit_testing.release_active``); an INERT cover or shield with its edges, as it owns them everywhere."""

    def hover(self, hits, x, y):
        state = {}
        cc.pointer(Window(), Redraw(), state, x, y, hits)
        return state.get("hover")

    def press_release(self, hits, x, y, order=list):
        """The chat's press (first taking hit, live) and Studio's (last drawn), then the release at the same point."""
        from angelo_agent.chat_hit_testing import release_active
        pressed = next((hit for hit in order(hits) if cc.takes(hit, x, y) and cc.live(hit)), None)
        return pressed, pressed is not None and pressed[1] != cc.INERT and release_active(pressed, hits, x, y)

    def test_adjacent_controls_share_an_edge_once(self):
        left, right = ((0, 0, 50, 20), "left", None), ((50, 0, 50, 20), "right", None)
        for hits in ([left, right], [right, left]):
            for order in (list, lambda h: list(reversed(h))):
                self.assertEqual(self.press_release(hits, 50, 10, order), (right, True))
                self.assertEqual(self.hover(hits, 50, 10), ("right", None))
                self.assertEqual(self.press_release(hits, 49.5, 10, order), (left, True))
        self.assertEqual(self.press_release([left, right], 100, 10), (None, False), "the right edge of the last")
        self.assertIsNone(self.hover([left, right], 100, 10))

    def test_a_zero_area_tile_takes_nothing(self):
        """A grid tile scrolled exactly to the grid's top registers a zero-height hit (studio_draw)."""
        tile, under = ((10, 100, 80, 0), "asset", "a1"), ((0, 0, 200, 300), "grid", None)
        for x, y in ((10, 100), (50, 100), (90, 100)):
            self.assertIsNone(self.hover([tile], x, y))
            self.assertEqual(self.press_release([tile], x, y, lambda h: list(reversed(h))), (None, False))
            self.assertEqual(self.press_release([tile, under], x, y)[0], under)

    def test_a_shield_owns_its_edges_while_live_and_nothing_once_lapsed(self):
        shield = ((88, 348, 224, 59), cc.INERT, 5.0)
        button = ((0, 300, 400, 200), "approve", "chat/c1")
        hits = [shield, button]
        edges = ((88, 380), (312, 380), (200, 348), (200, 407), (312, 407))
        from unittest.mock import patch
        with patch("time.monotonic", return_value=4.0):
            for x, y in edges:
                self.assertEqual(self.press_release(hits, x, y), (shield, False), (x, y))
                self.assertIsNone(self.hover(hits, x, y), (x, y))   # Never drawn hovered; nor what is under it.
        with patch("time.monotonic", return_value=6.0):
            for x, y in edges:
                self.assertEqual(self.press_release(hits, x, y), (button, True), (x, y))
                self.assertEqual(self.hover(hits, x, y), ("approve", "chat/c1"), (x, y))

    def test_a_cover_owns_its_edges_for_hover_press_and_chat_covers(self):
        from angelo_agent import chat_covers
        state = {"hits": [((16, 150, 300, 24), "url", "https://example.invalid")]}
        chat_covers.begin(state)
        chat_covers.cover(state, (16, 130, 200, 60))
        for x, y in ((16, 190), (216, 160), (216, 190), (16, 130)):
            self.assertTrue(chat_covers.at(state, x, y), (x, y))
            self.assertEqual(cc.hit_at(state["hits"], x, y)[1], cc.INERT, (x, y))
            self.assertEqual(self.press_release(state["hits"], x, y)[0][1], cc.INERT, (x, y))

    def test_every_modal_selects_its_hit_through_takes(self):
        """The modals' own press and release paths (chat_view, studio_input): no hit list is searched with another
        predicate, so a press can never land where hover showed nothing, or the reverse."""
        import ast
        import re
        checked = 0
        for name in ("chat_view.py", "studio_input.py"):
            tree = ast.parse((ADDON / name).read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.For):
                    sources, tests = [node.iter], [ast.unparse(item.test) for item in node.body
                                                   if isinstance(item, ast.If)]
                elif isinstance(node, (ast.GeneratorExp, ast.ListComp, ast.SetComp)):   # Its element and ifs.
                    sources = [generator.iter for generator in node.generators]
                    tests = [ast.unparse(node.elt)] + [ast.unparse(test) for generator in node.generators
                                                       for test in generator.ifs]
                else:
                    continue
                if not any(re.search(r"""['"]hits['"]""", ast.unparse(s)) or ast.unparse(s) == "hits"
                           for s in sources):
                    continue
                checked += any("takes(" in test for test in tests)
                for test in tests:
                    with self.subTest(file=name, line=node.lineno, test=test):
                        self.assertNotRegex(test, r"\b(inside|contains)\(", "select hits with canvas_controls.takes")
        self.assertGreaterEqual(checked, 4, "the chat's press, Studio's two presses and its tile release")


class FocusTests(unittest.TestCase):
    def test_reading_order_is_top_to_bottom_then_left_to_right(self):
        row = [((300, 50, 40, 20), "right", None), ((10, 50, 40, 20), "left", None), ((10, 200, 40, 20), "top", None)]
        self.assertEqual([action for action, _ in cc.focus_order(row)], ["top", "left", "right"])

    def test_tab_walks_the_controls_and_returns_to_the_text_field(self):
        state, redraw = {"hits": HITS}, Redraw()
        order = cc.focus_order(HITS)
        self.assertFalse(cc.key(key('TAB'), state, redraw))
        self.assertEqual(state["focus"], order[0])
        for expected in order[1:]:
            cc.key(key('TAB'), state, redraw)
            self.assertEqual(state["focus"], expected)
        cc.key(key('TAB'), state, redraw)
        self.assertIsNone(state["focus"], "Past the last control focus returns to the text field")
        cc.key(key('TAB', shift=True), state, redraw)
        self.assertEqual(state["focus"], order[-1])

    def test_return_or_space_activates_escape_and_typing_return_to_the_text_field(self):
        state, redraw = {"hits": HITS, "focus": ("welcome_team", "")}, Redraw()
        self.assertFalse(cc.key(key('RET'), state, redraw))
        self.assertEqual(cc.key(key('RET', value='RELEASE'), state, redraw), ("welcome_team", ""))
        self.assertFalse(cc.key(key('SPACE'), state, redraw))
        self.assertEqual(cc.key(key('SPACE', value='RELEASE'), state, redraw), ("welcome_team", ""))
        self.assertFalse(cc.key(key('ESC'), state, redraw))
        self.assertIsNone(state["focus"])
        state["focus"] = ("welcome_team", "")
        self.assertIsNone(cc.key(key('A', unicode="a"), state, redraw), "The letter still goes to the text field")
        self.assertIsNone(state["focus"])
        self.assertIsNone(cc.key(key('RET'), state, redraw), "Without focus, Return sends the message")

    def test_one_focus_indicator_a_resting_pointer_hides_its_hover_until_it_moves(self):
        """1.0.5 review: Tab drew the focus ring while a resting pointer kept another control's hover outline."""
        window, redraw, state = Window(), Redraw(), {"hits": HITS}
        cc.pointer(window, redraw, state, 20, 60, HITS)
        self.assertEqual(cc.hover_shown(state), CLAUDE[1:])
        cc.key(key('TAB'), state, redraw)
        self.assertEqual(state["focus"], cc.focus_order(HITS)[0])
        self.assertIsNone(cc.hover_shown(state), "Keyboard focus shows alone")
        cc.pointer(window, redraw, state, 20, 60, HITS)   # A motionless refresh is not a move.
        self.assertIsNone(cc.hover_shown(state))
        cc.pointer(window, redraw, state, 24, 62, HITS)
        self.assertEqual(cc.hover_shown(state), CLAUDE[1:], "Moving the pointer shows its hover again")

    def test_focus_survives_a_redraw_by_identity(self):
        state = {"hits": HITS, "focus": ("welcome_connect", "claude_subscription")}
        state["hits"] = [((10, 300, 200, 40), "welcome_connect", "claude_subscription")]  # Moved by a redraw.
        self.assertEqual(cc.focused_hit(state)[0], (10, 300, 200, 40))


class CodeMovedFocusTests(unittest.TestCase):
    """The break-it review of 98423469593 (S2): focus a draw hands on (its control went away) is code's: shown, never
    reported to C as the person's, and Return there only shows it until the person's own key moves focus."""

    def test_focus_a_draw_moved_is_not_reported_and_return_only_shows_it(self):
        from angelo_agent import canvas_focus
        redraw = Redraw()
        state = {"hits": HITS, "focus": ("welcome_team", ""), "focus_index": 0}
        self.assertEqual(canvas_focus.reported_focus(state), ("welcome_team", ""), "the person's Tab put it there")
        state["hits"] = [CLAUDE, SEND, LINK]   # Its control went away.
        self.assertTrue(canvas_focus.refollow(state))
        self.assertEqual(state["focus"], ("welcome_connect", "claude_subscription"))
        self.assertIsNone(canvas_focus.reported_focus(state), "code moved it")
        self.assertFalse(canvas_focus.key(key('RET'), state, redraw), "the first Return shows where focus went")
        self.assertEqual(canvas_focus.key(key('RET'), state, redraw), state["focus"], "the next one acts (SB)")
        self.assertIsNone(canvas_focus.reported_focus(state), "still never C's as the person's")
        canvas_focus.key(key('TAB'), state, redraw)
        self.assertEqual(canvas_focus.reported_focus(state), state["focus"], "their Tab makes it theirs")
        self.assertEqual(canvas_focus.key(key('RET'), state, redraw), state["focus"])


class CardIdentityTests(unittest.TestCase):
    """S1 of the same review: every card host card draws on the one surface "card", most values None; C binds each
    control to the card shown, so a new card never inherits the old one's shown time (or its tickets)."""

    def test_two_cards_bind_their_controls_apart(self):
        from angelo_agent import card_host_input, grant_guard
        first, second = SimpleNamespace(), SimpleNamespace()
        a, b = card_host_input.ident(first, None), card_host_input.ident(second, None)
        self.assertNotEqual(grant_guard.value_digest(a), grant_guard.value_digest(b))
        self.assertEqual(card_host_input.ident(first, None), a, "the same card keeps its identity")


class ModelCursorTests(unittest.TestCase):
    """The review of c846441acc8 (SA): the model list keeps its cursor on the row it was on while rows come and go
    (models loading), never on whatever row now sits at its index."""

    def test_the_cursor_stays_on_its_model_across_a_rebuild(self):
        from angelo_agent import chat_popovers
        rows = [{"kind": "model", "value": "a"}, {"kind": "model", "value": "b"}]
        popup = {"cursor": 1, "cursor_key": ("model", "b")}
        self.assertEqual(chat_popovers.keep_cursor(popup, rows), 1)
        rebuilt = [{"kind": "provider", "value": "p"}, {"kind": "model", "value": "z"}] + rows
        self.assertEqual(chat_popovers.keep_cursor(popup, rebuilt), 3, "still on b, not on z at index 1")
        self.assertIsNone(chat_popovers.keep_cursor(popup, [{"kind": "model", "value": "a"}]), "b gone: no cursor (N3)")
        self.assertIsNone(popup["cursor_key"])
        self.assertEqual(chat_popovers.keep_cursor({"cursor": 1}, rows), 1, "no key chosen yet: the same place")


class KeyFocusWiringTests(unittest.TestCase):
    """Where the person's keys meet C (the review of 395860caf94): the chat takes a Tab even while a popover is open
    (S1), and the Flows menu says the person opened it (N6). Pinned on the source: both run inside Blender's modal."""

    def test_a_tab_in_an_open_chat_popover_is_the_chats(self):
        source = (ADDON / "chat_view.py").read_text(encoding="utf-8")
        branch = source[source.index("        if state.get(\"popover\"):"):]
        self.assertLess(branch.index("canvas_focus.tab_taken(window, \"chat:%d\" % area.session_uid, event)"),
                        branch.index("popover_event(popover_event, bpy.context"))

    def test_the_flows_menu_says_it_opened(self):
        source = (ADDON / "flow_menu.py").read_text(encoding="utf-8")
        invoke = source[source.index("    def invoke(self, context, event):"):]
        self.assertLess(invoke.index("grant_guard.opened(window, flow_menu_guard.SURFACE)"),
                        invoke.index("modal_handler_add(self)"))

    def test_tab_taken_takes_only_a_tab_press(self):
        from unittest.mock import patch
        from angelo_agent import canvas_focus, grant_authority
        calls = []
        guard = SimpleNamespace(take_tab=lambda window, surface: calls.append((window, surface)))
        with patch.object(grant_authority, "available", lambda: True), patch.object(grant_authority, "GUARD", guard):
            canvas_focus.tab_taken(7, "chat:1", key('A', unicode="a"))
            canvas_focus.tab_taken(7, "chat:1", key('TAB', value='RELEASE'))
            canvas_focus.tab_taken(7, "chat:1", key('TAB'))
        self.assertEqual(calls, [(7, "chat:1")])


class ComposerFitTests(unittest.TestCase):
    """1.0.5 review row 18: a 260 px chat drew "Approve …" and "Defau…" side by side. 2.2.0 uiux CW-6: at 1024 x 700 and
    Resolution Scale 2 the model chip, held at 60 px, covered + and the approval control."""

    def fit(self, right, label="Default", short="Default", approval="Approve for me", chip=True, lead=0,
            compact=None):
        from angelo_agent import chat_composer
        view = SimpleNamespace(measure=lambda value, size: 7 * len(value))
        return chat_composer.footer_fit(view, approval, label, short, 9, right, chip, lead=lead, compact=compact)

    def test_the_model_stays_whole_and_the_approval_keeps_its_icon_in_a_narrow_chat(self):
        text, shown, width, label = self.fit(190)
        self.assertEqual((text, shown, label), ("", True, "Default"))
        self.assertGreaterEqual(width, 7 * len("Default") + 9 + 14, "The chip holds its label without an ellipsis")

    def test_a_wide_chat_shows_everything_and_the_effort_goes_before_the_approval_label(self):
        text, shown, _, label = self.fit(600, "GPT-6.1 Sol Low", "GPT-6.1 Sol")
        self.assertEqual((text, shown, label), ("Approve for me", True, "GPT-6.1 Sol Low"))
        text, _, _, label = self.fit(290, "GPT-6.1 Sol Low", "GPT-6.1 Sol", approval="Read only")
        self.assertEqual((text, label), ("Read only", "GPT-6.1 Sol"))

    def test_a_label_too_long_for_the_widest_chip_drops_its_effort_before_an_ellipsis(self):
        long_name = "Claude Opus 5.5 Extended Thinking"   # 33 * 7 + 32 > 205
        self.assertEqual(self.fit(900, long_name + " High", long_name[:20])[3], long_name[:20])

    def test_a_trailing_qualifier_goes_before_an_ellipsis(self):
        """The narrow-chat GUI check met "Default (recommended) Low" (a catalogue's display name) at 299 px."""
        text, _, _, label = self.fit(190, "Default (recommended) Low", "Default (recommended)")
        self.assertEqual((text, label), ("", "Default"))

    def test_a_compact_name_comes_after_every_whole_longer_form_and_before_an_ellipsis(self):
        """uiux-audit-220 CM-1: hinted metrics cut a long default entry's name at 1024 x 700 (Linux, Windows)."""
        long_name = "Provider default"   # Chips: 7 * len + 32, so 144 (81 for "Default"); the icon ends at 82.
        self.assertEqual(self.fit(200, long_name + " High", long_name, compact="Default")[::3], ("", "Default"))
        self.assertEqual(self.fit(250, long_name + " High", long_name, compact="Default")[::3], ("", long_name),
                         "The longer name whole wins while it fits")
        text, _, _, label = self.fit(245, long_name + " High", long_name, approval="Read only", compact="Default")
        self.assertEqual((text, label), ("", long_name), "Never shortened to keep the approval label")
        self.assertEqual(self.fit(200, long_name, long_name)[3], long_name, "Without a compact name: elided as before")
        huge = "Provider default " * 2   # Wider than the widest chip: shown whole as its compact name instead.
        self.assertEqual(self.fit(900, huge, huge, compact="Default")[::3], ("Approve for me", "Default"))

    def test_without_a_model_chip_the_approval_label_takes_the_room(self):
        self.assertEqual(self.fit(190, chip=False)[:3], ("Approve for me", True, 0))

    def test_the_toolbar_gives_way_in_order_and_nothing_covers_plus(self):
        """Narrowing step by step: the label shortens (the approval icon stays), down to the chip's glyph alone; then
        the approval control folds; then the chip. At every width the chip starts right of what is shown: the
        approval icon, else +."""
        from angelo_agent import chat_composer
        glyph, plus_end, seen = chat_composer.chip_glyph(9), chat_composer.PLUS_END, []
        for right in range(420, 20, -1):
            text, shown, width, label = self.fit(right, "GPT-6.1 Sol Mittel")
            step = ("label" if text else "icon" if shown and width >= 7 * len(label) + 32 else
                    "short" if shown else "folded" if width else "gone")
            if not seen or seen[-1] != step:
                seen.append(step)
            if width:
                self.assertGreaterEqual(width, glyph, "never narrower than the chip's glyph")
                left = chat_composer.APPROVAL_ICON_END if shown else plus_end
                self.assertGreaterEqual(right - width, left + chat_composer.GAP, (right, shown, width))
        self.assertEqual(seen, ["label", "icon", "short", "folded", "gone"])

    def test_a_narrow_chats_lead_moves_the_edges_it_keeps_clear_of(self):
        self.assertFalse(self.fit(110, "GPT-6.1 Sol Mittel")[1], "no room for the chip's glyph beside the icon")
        _, shown, width, _ = self.fit(110, "GPT-6.1 Sol Mittel", lead=-10)
        self.assertTrue(shown and width >= 18, "+ and the approval icon moved 10 left: their room grows with it")
        self.assertGreaterEqual(110 - width, 82 - 10 + 10)

    def test_a_tooltip_for_a_composer_control_opens_above_the_composer(self):
        composer = (16, 10, 260, 90)
        send = (230, 28, 28, 28)
        x, y, w, h = cc.tip_rect(send, 200, 40, region_width=292, region_height=600, clear_of=composer)
        self.assertGreaterEqual(y, composer[1] + composer[3])
        self.assertEqual(cc.tip_rect(send, 200, 40, region_width=292, region_height=600)[1], 28 + 28 + 6,
                         "Without a card it stays right above the control")


class ShapeTests(unittest.TestCase):
    def test_states_follow_the_corners_of_the_shape_drawn_for_the_control(self):
        cc._radii.clear()
        cc.note_shape(10, 50, 200, 40, 8)
        self.assertEqual(cc.radius_for((10, 50, 200, 40)), 8)
        self.assertEqual(cc.radius_for((0, 0, 28, 28)), 14, "Icon buttons are round")
        self.assertEqual(cc.radius_for((0, 0, 200, 60)), 12, "Cards' corners otherwise")
        self.assertEqual(cc.radius_for((0, 0, 200, 60), 4), 4)

    def test_a_light_control_is_recognised_from_its_fill(self):
        cc._radii.clear()
        cc.note_shape(0, 0, 90, 28, 8, (0.95, 0.95, 0.95, 1))
        cc.note_shape(0, 40, 90, 28, 8, (0.205, 0.205, 0.205, 1))
        cc.note_shape(0, 80, 90, 28, 8, (1, 1, 1, 0.07))
        self.assertTrue(cc.is_light((0, 0, 90, 28)), "The primary Approve darkens on hover")
        self.assertFalse(cc.is_light((0, 40, 90, 28)))
        self.assertFalse(cc.is_light((0, 80, 90, 28)), "A translucent layer is not a light fill")
        self.assertFalse(cc.is_light((5, 5, 5, 5)), "Unknown shapes are treated as dark")

    def test_the_radius_memory_is_bounded(self):
        cc._radii.clear()
        for index in range(5000):
            cc.note_shape(index, 0, 10, 10, 2)
        self.assertLessEqual(len(cc._radii), 4097)


class SurfaceSourceTests(unittest.TestCase):
    """Guards for draw sites a window fixture reaches only partly."""

    def test_every_connect_choice_is_drawn_the_same_way(self):
        source = (ADDON / "chat_welcome.py").read_text()
        option = source.split("\ndef _draw_option(", 1)[1].split("\ndef ", 1)[0]
        self.assertIn("ghost(view, rect, 12, working)", option)
        self.assertNotIn("view.USER", option)
        self.assertNotIn("view.CARD", option)
        self.assertNotIn("welcome_api_key", option, "No special case for the API key row")

    def test_preferences_is_a_link_and_cancel_is_a_button(self):
        source = (ADDON / "chat_welcome.py").read_text()
        self.assertIn('_draw_link(view, state, more, y, size, "settings", None, left)', source)
        self.assertIn('_draw_link(view, state, tip, y, size, "url", first_run.TIP_URL, left)', source,
                      "The tip is the same link")
        draw_link = source.split("\ndef _draw_link(", 1)[1].split("\ndef ", 1)[0]
        self.assertIn('canvas_controls.style(state, action, value, "link")', draw_link)
        self.assertIn('pill_button(view, hits, iface_("Cancel")', source)

    def test_canvases_keep_the_hand_by_consuming_moves_over_controls(self):
        for name in ("chat_view.py", "studio_input.py"):
            source = (ADDON / name).read_text()
            self.assertIn("canvas_controls.pointer(window, area.tag_redraw, state, x, y,", source, name)
        intro = (ADDON / "intro.py").read_text()
        self.assertIn("_open[\"cursor\"] = 'HAND_POINT' if control else 'DEFAULT'", intro)

    def test_send_without_anything_to_send_is_disabled_with_a_reason(self):
        source = (ADDON / "chat_composer.py").read_text()
        self.assertIn("(canvas_controls.DISABLED, canvas_controls.SEND_EMPTY)", source)

    def test_the_field_waits_until_the_chat_can_be_used_while_the_bar_navigates(self):
        """1.0.5: the chat bar is Angelo's navigation, so it is drawn before any account; only its field waits."""
        # The chat's full draw (``draw`` itself only reuses or keeps it while a turn waits, marble_frames).
        draw = (ADDON / "chat_view.py").read_text().split("\ndef _draw_chat():", 1)[1].split("\ndef ", 1)[0]
        self.assertIn("waiting = not (connected or blocks)", draw)
        self.assertNotIn("if connected or blocks:", draw, "The composer is always drawn")
        self.assertIn("waiting=waiting)", draw)
        self.assertIn('state["composer_hidden"] = True', draw)
        self.assertIn('state["focus_request"] = state["focused"] = True', draw, "The field takes focus once usable")
        composer = (ADDON / "chat_composer.py").read_text()
        self.assertIn("if line and not waiting and", composer, "No caret in a waiting field")
        modal = (ADDON / "chat_view.py").read_text().split("class ANGELO_OT_chat_input", 1)[1]
        self.assertIn('if state.get("composer_hidden"):', modal, "Nothing types into a hidden draft")

    def test_a_waiting_field_takes_no_typing_from_the_console_under_it(self):
        """The chat is a Console space: a key the waiting field passed through reached the Console keymap, which typed
        it into the field (slot studio-disc-105). Over the chat, keys that would edit it are swallowed; others pass."""
        from angelo_agent import input_policy
        modal = (ADDON / "chat_view.py").read_text().split("class ANGELO_OT_chat_input", 1)[1].split("\ndef ", 1)[0]
        self.assertIn("return {'RUNNING_MODAL'} if over_chat and edits_field(event) else {'PASS_THROUGH'}", modal)

        def key(kind, unicode="", ctrl=False, oskey=False, alt=False):
            return SimpleNamespace(type=kind, unicode=unicode, ctrl=ctrl, oskey=oskey, alt=alt)
        for event in (key("A", "a"), key("A", "\u00e5", alt=True), key("BACK_SPACE"), key("BACK_SPACE", ctrl=True),
                      key("UP_ARROW"), key("RET"), key("V", oskey=True), key("V", ctrl=True), key("ESC"),
                      key("TAB", ctrl=True), key("ONE", "1", ctrl=True), key("Q", "@", ctrl=True, alt=True)):
            self.assertTrue(input_policy.edits_field(event), event)
        for event in (key("TAB"), key("S", oskey=True), key("Z", ctrl=True), key("F3"), key("N", ctrl=True),
                      key("N", "\x0e", ctrl=True), key("ONE", "1", oskey=True)):
            self.assertFalse(input_policy.edits_field(event), event)

    def test_a_team_sign_in_in_progress_is_busy_with_cancel(self):
        source = (ADDON / "team_chat.py").read_text()
        self.assertIn('row.update(busy=True, cancel="welcome_team_cancel" if note == "signing_in" else None)', source)
        self.assertIn('elif action == "welcome_team_cancel":', (ADDON / "chat_welcome.py").read_text())


if __name__ == "__main__":
    unittest.main()
