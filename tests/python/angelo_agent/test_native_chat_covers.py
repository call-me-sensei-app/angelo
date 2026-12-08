# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What the chat canvas paints over its own controls takes every interaction inside its rectangle (``chat_covers``;
2.2.0 final audit of F5final16: the @-mention list let a press through to the Changes pill beneath it; the
blocked-tool notice, the approval pointer and the reveal shields left the controls beneath them live in C's consent
regions).

For every cover the chat draws (the @ list, the approval pointer, an approval's reveal shield, a renewed card's
shield): no hit and no C region (``canvas_focus.controls``, what ``grant_guard.canvas_regions`` registers) lies beneath
it except its own controls; the first live hit at any point inside it is the cover's (its control, else its inert
hit); a timed cover's controls come back when it lapses. The input handler gives a pointer on a cover to the cover
only (source order). The blocked notice draws with Blender's translations, so the running app proves it
(test_blender_chat_overlays_gui, which also presses through the window and fails on 6434e7ca097).

Run: python3 -m unittest test_native_chat_covers (host Python, no Blender).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import approval_wait, canvas_controls, canvas_focus, chat_covers, composer_mention_ui  # noqa: E402
from angelo_agent import approval_arming, review_again  # noqa: E402
from angelo_agent.chat_hit_testing import clipped_hits  # noqa: E402
from angelo_agent.canvas_focus import INERT  # noqa: E402

CHANGES = ((120, 140, 180, 35), "changes", None)   # The Changes pill over the composer (chat_card_draw).
ROW = ((16, 220, 300, 24), "url", "https://example.invalid")   # A transcript row's link.


def overlap(a, b):
    return min(a[0] + a[2], b[0] + b[2]) > max(a[0], b[0]) and min(a[1] + a[3], b[1] + b[3]) > max(a[1], b[1])


def points(rect, steps=12):
    x, y, w, h = rect
    return [(x + w * i / steps, y + h * j / steps) for i in range(steps + 1) for j in range(steps + 1)]


class View:
    """The chat_view drawing API, recording nothing (host test)."""
    def shape(self, *args, **kwargs):
        pass

    def text(self, *args, **kwargs):
        pass

    def measure(self, value, size=14, *args, **kwargs):
        return len(value) * size * 0.55

    def elide(self, value, width, size=14):
        return value


class Rule(unittest.TestCase):
    def assert_covers(self, state, cover, own=()):
        """Nothing but the cover's own hits lies under ``cover``, for the pointer or for C; every point of it is the
        cover's at the first live hit."""
        own_rects = [hit[0] for hit in own]
        beneath = [hit for hit in state["hits"] if hit[1] != INERT and hit not in own and overlap(hit[0], cover)]
        self.assertEqual(beneath, [], "hits under the cover")
        regions = [hit for hit in canvas_focus.controls(state["hits"]) if hit not in own and overlap(hit[0], cover)]
        self.assertEqual(regions, [], "C consent regions under the cover")
        for x, y in points(cover):
            top = canvas_controls.hit_at(state["hits"], x, y)
            self.assertIsNotNone(top, (x, y))
            self.assertTrue(top[1] == INERT or top[0] in own_rects, (x, y, top))
            self.assertTrue(chat_covers.at(state, x, y), (x, y))


class Covers(Rule):
    def test_a_cover_takes_what_lies_under_it_and_keeps_the_rest(self):
        state = {"hits": [CHANGES, ROW]}
        chat_covers.begin(state)
        own = [((20, 150, 60, 20), "pick", 0)]
        cover = (16, 130, 200, 60)
        chat_covers.cover(state, cover, own=own)
        self.assert_covers(state, cover, own)
        self.assertIn(ROW, state["hits"])   # Clear of it: as it was.
        self.assertTrue(any(a == "changes" for _r, a, _v in state["hits"]))   # Its strip right of the cover.
        self.assertFalse(chat_covers.at(state, 290, 150))

    def test_a_timed_cover_lapses_and_redraws(self):
        state = {"hits": [ROW]}
        chat_covers.begin(state)
        chat_covers.cover(state, (0, 200, 400, 60), until=10.0)
        self.assertTrue(chat_covers.at(state, 50, 230, now=9.0))
        self.assertFalse(chat_covers.at(state, 50, 230, now=10.5))
        self.assertEqual(chat_covers.next_lapse(state, now=9.0), 10.0)
        self.assertIsNone(chat_covers.next_lapse(state, now=10.5))

    def lapse(self, covers, now):
        registered, tagged = [], []
        area = SimpleNamespace(as_pointer=lambda: 0xA1, session_uid=0xA1, tag_redraw=lambda: tagged.append(1))
        fake = SimpleNamespace(
            app=SimpleNamespace(timers=SimpleNamespace(
                register=lambda fn, first_interval: registered.append((fn, first_interval)),
                is_registered=lambda fn: False, unregister=lambda fn: None)),
            context=SimpleNamespace(window_manager=SimpleNamespace(windows=[SimpleNamespace(
                screen=SimpleNamespace(areas=[area]))])))
        state = {"hits": [ROW]}
        chat_covers.begin(state)
        for until in covers:
            chat_covers.cover(state, (0, 200, 400, 60), until=until)
        return state, registered, tagged, fake

    def test_the_lapse_redraw_fires_once_per_lapse_and_finds_its_area_then(self):
        state, registered, tagged, fake = self.lapse([100.5], now=100.0)
        with patch.dict(sys.modules, {"bpy": fake}):
            chat_covers.redraw_at_lapse(state, 0xA1, now=100.0)
            chat_covers.redraw_at_lapse(state, 0xA1, now=100.1)   # The next frame, same deadline: no second timer.
            self.assertEqual(registered[0][0].__name__, "fire", "through edit_tool_hold.guarded")
            self.assertEqual(len(registered), 1)
            self.assertTrue(0.5 < registered[0][1] < 0.6, registered[0][1])
            self.assertIsNone(registered[0][0].__wrapped__())
        self.assertEqual(tagged, [1])

    def test_a_lapse_redraws_only_an_area_that_still_shows_the_chat(self):
        state, registered, tagged, fake = self.lapse([100.5], now=100.0)
        with patch.dict(sys.modules, {"bpy": fake}):
            chat_covers.redraw_at_lapse(state, 0xA1, owns=lambda area: False, now=100.0)   # Switched to another editor.
            registered[0][0].__wrapped__()
        self.assertEqual(tagged, [])

    def test_a_superseded_lapse_does_nothing_and_a_past_one_redraws_at_once(self):
        state, registered, tagged, fake = self.lapse([100.5], now=100.0)
        with patch.dict(sys.modules, {"bpy": fake}):
            chat_covers.redraw_at_lapse(state, 0xA1, now=100.0)
            chat_covers.begin(state)
            chat_covers.cover(state, (0, 200, 400, 60), until=99.0)   # Already past when this frame published it.
            chat_covers.redraw_at_lapse(state, 0xA1, now=100.0)
            self.assertEqual(registered[1][1], 0.0, "on the next tick")
            registered[0][0].__wrapped__()   # The superseded callback: nothing.
            self.assertEqual(tagged, [])
            registered[1][0].__wrapped__()
        self.assertEqual(tagged, [1])

    def test_what_is_painted_later_takes_its_rectangle_from_earlier_covers(self):
        state = {"hits": [ROW]}
        chat_covers.begin(state)
        chat_covers.cover(state, (100, 90, 200, 35), own=[((100, 90, 200, 35), "approval_reveal", "c")])
        chat_covers.paint_over(state, (0, 0, 400, 100))   # The composer, painted next, over the pill's bottom.
        self.assertFalse(chat_covers.at(state, 150, 95), "the composer's spot is the composer's")
        self.assertTrue(chat_covers.at(state, 150, 115))
        self.assertFalse(any(hit[0][1] < 100 for hit in state["hits"]), "no earlier hit under the composer")

    def test_c_holds_no_focus_for_a_control_a_cover_took(self):
        state = {"hits": [ROW], "focus": ("url", ROW[2])}
        self.assertEqual(chat_covers.shown_focus(state), ("url", ROW[2]))
        chat_covers.begin(state)
        chat_covers.cover(state, (0, 200, 400, 60))
        self.assertEqual(chat_covers.shown_focus(state), ("", None))


class Rounding(unittest.TestCase):
    def test_a_strip_beside_a_cover_never_reaches_its_pixel_at_a_fractional_scale(self):
        from angelo_agent import consent_cap
        scale = 0.7
        cover = (16, 100, 320, 80)                      # The @ list, ending at layout x = 336.
        strip = canvas_focus.occlude([((300, 110, 100, 35), "changes", None)], cover)
        right = next(rect for rect, _a, _v in strip if rect[0] > 300)
        box = consent_cap.inward(right[0] * scale, right[1] * scale, right[2] * scale, right[3] * scale)
        self.assertGreaterEqual(box[0], (cover[0] + cover[2]) * scale, "C's strip starts past the cover's last pixel")
        self.assertEqual(consent_cap.inward(10, 20, 120, 24), (10, 20, 120, 24), "whole pixels stay as they are")

    def test_a_region_never_takes_a_pixel_the_base_truncation_left_out(self):
        """Codex r3b: rounding the end down alone gave a 92-point Approve at x = 32, scale 0.8, the pixel 98 the base's
        [25, 98) never had. Every region is inside the base's and inside the control."""
        from angelo_agent import consent_cap
        self.assertEqual(consent_cap.inward(32 * 0.8, 0, 92 * 0.8, 10)[:3], (26, 0, 72))
        for scale in (0.7, 0.75, 0.8, 1.04, 1.25, 1.5, 2.0):
            for start in range(0, 400, 7):
                for size in (5, 28, 35, 92, 120):
                    x, w = start * scale, size * scale
                    x0, _y, width, _h = consent_cap.inward(x, 0, w, 1)
                    base = (int(x), int(x) + int(w))
                    self.assertTrue(base[0] <= x0 and x0 + width <= base[1], (scale, start, size))
                    self.assertTrue(x <= x0 + 1e-6 and x0 + width <= x + w + 1e-6, (scale, start, size))


class R3(unittest.TestCase):
    """Codex r2 of the chat covers (656be12a94c)."""

    def test_a_popover_key_acts_only_on_a_row_it_still_shows(self):
        from angelo_agent import chat_cover_input
        calls = []
        state = {"popover": {"kind": "models", "cursor": 3, "rows": [("a", 1)] * 6}, "popup_hits": [],
                 "popup_rect": (0, 0, 200, 300)}
        event = SimpleNamespace(type='RET', value='PRESS')
        with patch("angelo_agent.chat_popovers.key_focus", lambda s: ("popup_model", 3)):
            chat_cover_input.popover_event(lambda *a: calls.append(a), None, None, state, event, 10, 10)
            self.assertEqual(calls, [], "its row was wheeled out of view: Return does nothing")
            state["popup_hits"] = [((0, 0, 200, 30), "popup_model", 3)]
            chat_cover_input.popover_event(lambda *a: calls.append(a), None, None, state, event, 10, 10)
        self.assertEqual(len(calls), 1)

    def test_a_closed_popover_and_its_tip_stay_covers_until_the_next_frame(self):
        from angelo_agent import chat_cover_input
        state = {"popover": {"kind": "controls"}, "popup_hits": [], "popup_rect": (0, 300, 200, 150),
                 "popup_tip_rect": (0, 250, 200, 40), "covers": []}

        def closes(context, controller, state_, event, x, y):
            state_.pop("popover")
        chat_cover_input.popover_event(closes, None, None, state, SimpleNamespace(type='ESC', value='PRESS'),
                                       10, 260)
        self.assertTrue(chat_covers.at(state, 10, 260) and chat_covers.at(state, 10, 400))
        chat_covers.begin(state)   # The next frame draws without them.
        self.assertFalse(chat_covers.at(state, 10, 260))

    def test_a_tip_owns_the_tile_pixels_and_the_part_outside_the_panel(self):
        from angelo_agent import chat_add_draw, chat_cover_input, scissor_rect
        from contextlib import nullcontext

        for panel, tile, tip in (((20, 20, 160, 100), (25, 72, 140, 40), (30, 90, 120, 62)),
                                 ((12, 40, 220, 108), (25, 105, 190, 34), (43, 111, 155, 80))):
            with self.subTest(panel=panel, tip=tip):
                state = {"popover": {"kind": "add", "keyboard": True}, "hits": [ROW], "popup_hits": []}
                chat_covers.begin(state)

                def draw(_view, state, *args):
                    state.update(popup_rect=panel, popup_hits=[(tile, "popup_add_group", "render")])
                    state["popover"]["tip_due"] = tile, "A full description"

                with patch.object(scissor_rect, "scope", nullcontext), patch.object(chat_add_draw, "_draw", draw), \
                        patch.object(canvas_controls, "tip", return_value=tip):
                    chat_add_draw.draw(None, state, None, 260, 240, "")
                self.assertEqual(state["popup_tip_rect"], tip)
                # The tip owns its pixels through covers (the route agreed with team-chat-230, which owns the popover's
                # event handling): an inert popover hit over the whole tip, the rows beneath it gone, and a canvas
                # cover for the part past the panel.
                inside = lambda rect, x, y: rect[0] <= x <= rect[0] + rect[2] and rect[1] <= y <= rect[1] + rect[3]
                for x, y in ((tip[0] + 6, tip[1] + 6), (tip[0] + 6, panel[1] + panel[3] + 6)):
                    self.assertTrue(any(action == chat_covers.INERT and inside(rect, x, y)
                                        for rect, action, _ in state["popup_hits"]))
                    self.assertFalse(any(inside(rect, x, y) for rect, *_ in canvas_focus.controls(state["popup_hits"])))
                self.assertTrue(chat_covers.at(state, tip[0] + 6, panel[1] + panel[3] + 6))
                chat_cover_input.close_popover(state)
                self.assertTrue(chat_covers.at(state, tip[0] + 6, panel[1] + panel[3] + 6))

    def test_a_folded_row_stays_clickable_and_key_activatable_with_its_tip_painted(self):
        from contextlib import nullcontext
        from test_native_welcome_card import FakeBlf
        from angelo_agent import chat_add_draw, chat_cover_input, chat_hit_testing, scissor_rect

        font = FakeBlf()
        gpu = SimpleNamespace(state=SimpleNamespace(blend_set=lambda mode: None))
        with patch.dict(sys.modules, {"blf": font, "gpu": gpu}):
            from angelo_agent import canvas_wrap

            class Surface(View):
                _font = 0

                def iter_wrap(self, value, width, size, face, *, scale):
                    return canvas_wrap.iter_wrap(value, width, size, face, scale=scale)

            for width, height, anchor in ((84, 117, (12, 27, 60, 33)), (104, 132, (10, 73, 84, 32))):
                with self.subTest(width=width, height=height):
                    target = ("popup_add_composer", "send")
                    row = (anchor, *target)
                    popup = dict(kind="add", keyboard=True, cursor=0, stops=[(*target, 0, 0, anchor)])
                    state = dict(popover=popup, hits=[])

                    def draw(_view, state, *args):
                        state.update(popup_rect=(0, 0, width, height), popup_hits=[row])
                        popup["tip_due"] = anchor, "Warm daylight\nGive the glass a slight blue tint.\n" * 200

                    with patch.object(scissor_rect, "scope", nullcontext), patch.object(chat_add_draw, "_draw", draw), \
                            patch.object(canvas_wrap, "blf", font), patch.object(canvas_controls, "ring"):
                        chat_add_draw.draw(Surface(), state, None, width, height, "")
                    tip = state["popup_tip_rect"]
                    self.assertIsNone(chat_hit_testing.clip_rect(anchor, tip))
                    self.assertIn(row, state["popup_hits"])
                    self.assertEqual(chat_covers.shown_focus(state), target)
                    calls = []
                    for kind in ("LEFTMOUSE", "RET"):
                        event = SimpleNamespace(type=kind, value="PRESS")
                        chat_cover_input.popover_event(lambda *a: calls.append(a), None, None, state, event,
                                                      anchor[0] + 3, anchor[1] + 3)
                    self.assertEqual([call[3].type for call in calls], ["LEFTMOUSE", "RET"])

    def test_a_held_key_lets_go_when_its_control_is_gone(self):
        from angelo_agent import chat_key_arming
        state = {chat_key_arming._OWNER: SimpleNamespace(key=("url", "x"))}
        chat_key_arming.gone(state, [("url", "x")])
        self.assertIn(chat_key_arming._OWNER, state)
        chat_key_arming.gone(state, [("send", None)])
        self.assertNotIn(chat_key_arming._OWNER, state)

    def test_the_popovers_focus_is_cs_only_while_drawn(self):
        state = {"popover": {"kind": "models"}, "popup_hits": []}
        with patch("angelo_agent.chat_popovers.key_focus", lambda s: ("popup_model", 3)):
            self.assertEqual(chat_covers.shown_focus(state), ("", None))
            state["popup_hits"] = [((0, 0, 1, 1), "popup_model", 3)]
            self.assertEqual(chat_covers.shown_focus(state), ("popup_model", 3))

    def test_a_superseded_or_forgotten_lapse_is_unregistered(self):
        registered, removed = [], []
        fake = SimpleNamespace(app=SimpleNamespace(timers=SimpleNamespace(
            register=lambda fn, first_interval: registered.append(fn),
            is_registered=lambda fn: fn in registered and fn not in removed,
            unregister=lambda fn: removed.append(fn))))
        state = {"hits": []}
        chat_covers.begin(state)
        chat_covers.cover(state, (0, 0, 10, 10), until=time.monotonic() + 5)
        with patch.dict(sys.modules, {"bpy": fake}):
            chat_covers.redraw_at_lapse(state, 1)
            chat_covers.begin(state)
            chat_covers.cover(state, (0, 0, 10, 10), until=time.monotonic() + 9)
            chat_covers.redraw_at_lapse(state, 1)
            self.assertEqual(removed, [registered[0]], "the old deadline's callback is unregistered")
            chat_covers.cancel_lapse(state)
        self.assertEqual(removed, registered)

    def test_a_covers_own_controls_overlapping_go_by_paint_order(self):
        tab, save = ((10, 10, 80, 26), "rules_scope", "all"), ((60, 12, 60, 30), "rules_save", "x")   # Save on top.
        state = {"hits": []}
        chat_covers.begin(state)
        chat_covers.cover(state, (0, 0, 200, 60), own=[tab, save])
        self.assertEqual(canvas_controls.hit_at(state["hits"], 70, 20)[1], "rules_save")
        self.assertFalse(any(a == "rules_scope" and overlap(r, save[0]) for r, a, _v in state["hits"]),
                         "no C region of the tab under Save")

    def test_a_grant_a_cover_touches_is_dropped_whole_never_cut(self):
        """Codex r4: a strip of an Approve left beside the @ list, or below the Rules page, took pixels and aim the
        frame without covers never gave it. A grant touched by a cover goes whole; an ordinary control keeps strips."""
        approve, url = ((40, 172, 92, 30), "approve", "c"), ((40, 172, 92, 30), "url", "u")
        for hit, strips in ((approve, False), (url, True)):
            with self.subTest(action=hit[1]):
                state = {"hits": [hit]}
                chat_covers.begin(state)
                chat_covers.cover(state, (16, 100, 320, 82))   # Ends at 182: the hit's top part is under it.
                left = [h for h in state["hits"] if h[1] == hit[1]]
                self.assertEqual(bool(left), strips)
                self.assertEqual(state["covered_controls"], 1, "cut or taken, it counts against the cap")

    def test_a_grant_a_cover_moved_forward_stays_past_the_cap(self):
        from angelo_agent import consent_cap
        rows = [((0, i, 10, 1), "url", i) for i in range(250)] + [((0, 300, 50, 20), "approve", "c")]
        self.assertIn(rows[-1], consent_cap.base_bounded(rows, 5, {"approve"}, 256))
        self.assertNotIn(rows[-1], consent_cap.base_bounded(rows, 6, {"approve"}, 256),
                         "six controls taken whole may all come before it: the earlier batch had no room")

    def test_a_grant_on_a_pixel_a_cover_paints_is_left_out(self):
        """Codex r5b: at scale 5/9 an Approve starting at y = 208.2, clear of an @ list ending at 208 in layout, starts
        its native region on the list's last pixel row (int(115.67) = 115 < ceil(115.56))."""
        approve, url = ((40, 208.2, 92, 30), "approve", "c"), ((200, 208.2, 92, 30), "url", "u")
        state = {"hits": [approve, url]}
        chat_covers.begin(state)
        chat_covers.cover(state, (16, 100, 320, 108))
        chat_covers.grants_clear_of_covers(state, 5 / 9, False, 0, 600)
        actions = [hit[1] for hit in state["hits"]]
        self.assertNotIn("approve", actions)
        self.assertIn("url", actions, "an ordinary control is the cover's strips' business, not this rule's")

    def test_a_grant_that_overlapped_a_control_a_cover_cut_stays_out(self):
        """Codex r6: a Rules tab over Revise plan made C refuse the press where they met; the composer then took the
        tab away under it, and the grant would have taken that press. A grant overlapping such a control stays out."""
        tab, revise = ((40, 100, 80, 26), "rules_scope", "all"), ((60, 105, 92, 22), "plan_chip_revise", "p")
        state = {"hits": [tab]}
        chat_covers.begin(state)
        chat_covers.paint_over(state, (0, 0, 400, 112))   # The composer takes the tab's lower part.
        state["hits"].append(revise)
        chat_covers.grants_clear_of_covers(state, 1.0, False, 0, 600)
        self.assertNotIn(revise, state["hits"])
        state = {"hits": [revise]}
        chat_covers.begin(state)
        chat_covers.grants_clear_of_covers(state, 1.0, False, 0, 600)
        self.assertIn(revise, state["hits"], "alone, it stays")

    def test_a_grant_whose_overlap_a_cover_or_rounding_removed_stays_out(self):
        """Codex r7: C refused a press where two regions met. Whatever removes the other one (a cover taking another
        grant, a cover cutting a control, the other's own inward rounding) leaves the grant out; never wider."""
        first, second = ((20, 100, 60, 30), "approve", "a"), ((60, 100, 60, 30), "approve", "b")
        state = {"hits": [first, second]}
        chat_covers.begin(state)
        chat_covers.cover(state, (100, 90, 100, 60))   # Takes the second grant whole.
        chat_covers.grants_clear_of_covers(state, 1.0, False, 0, 600)
        self.assertNotIn(first, state["hits"], "the press at 70 met two regions before; it takes none now")
        plain = ((45, 100, 20, 30), "url", "u")   # At 0.75 its region starts at 34 now, at 33 before covers.
        grant = ((30, 100, 20, 30), "approve", "c")   # ... while this one ends past 33.
        state = {"hits": [plain, grant]}
        chat_covers.begin(state)
        chat_covers.grants_clear_of_covers(state, 0.75, False, 0, 600)
        self.assertNotIn(grant, state["hits"])
        state = {"hits": [first, second]}   # Both still drawn and placed as before: the overlap stands, both stay.
        chat_covers.begin(state)
        chat_covers.grants_clear_of_covers(state, 1.0, False, 0, 600)
        self.assertEqual(state["hits"], [first, second])

    def test_a_grant_suspended_under_the_pointer_needs_an_exit(self):
        """Orchestrator 12-03 (Codex r10 MUST 1): C keeps a cursor warped onto a grant refused until it leaves; a panel
        that suspends the grant took that record with its region. A grant suspended with the pointer on it stays out
        (hit and C region) until a pointer move in the chat lands outside it; then it takes presses as before."""
        from angelo_agent import chat_cover_input
        approve = ((300, 400, 92, 30), "approve", "call-1")
        inside, outside = (340, 410), (200, 200)
        region, area = SimpleNamespace(width=800, height=800, x=0, y=0), SimpleNamespace(tag_redraw=lambda: None)
        window, op = SimpleNamespace(cursor_set=lambda c: None), SimpleNamespace(dragging=False, pending_click=None)

        def frame(panel):
            state["hits"], state["hit_region"] = [approve], (800, 800)
            chat_covers.begin(state)
            if panel:
                chat_covers.cover(state, (0, 0, 100, 60))   # The @ list, elsewhere in the chat.
            chat_covers.grants_clear_of_covers(state, 1.0, False, 0, 800, 800)
            return approve in chat_cover_input.for_c(state)

        def move(point):
            state["pointer"] = point   # As canvas_controls.pointer records it on the same move.
            chat_cover_input.gate(op, state, SimpleNamespace(type='MOUSEMOVE', value='NOTHING'), point, window, area,
                                  region, True, False)
        state = {"pointer": inside}   # The cursor was warped onto Approve.
        self.assertTrue(frame(panel=False))
        self.assertFalse(frame(panel=True), "held while the panel shows")
        move((345, 412))   # A move within Approve while the panel shows.
        self.assertFalse(frame(panel=False), "the panel went: still out, the pointer never left it")
        move((350, 415))
        self.assertFalse(frame(panel=False), "a move within it is no exit")
        move(outside)
        self.assertTrue(frame(panel=False), "left once: a control again (C then asks for its own move in)")
        state = {"pointer": outside}   # Suspended with the pointer elsewhere: no exit needed.
        frame(panel=True)
        self.assertTrue(frame(panel=False))
        state = {"pointer": inside}   # Approve scrolled under a still pointer while a panel shows: not marked.
        self.assertFalse(frame(panel=True))
        self.assertTrue(frame(panel=False), "content moved under it: C's own arming asks for a move in, as before")

    def test_a_panel_on_the_chat_holds_every_grant_a_tooltip_does_not(self):
        """Codex r9b: what a panel cuts, adds or moves (cap slots, copies, cut edges) could change which grant C would
        accept a press on; while any panel but a tooltip is on the chat, no grant takes a press at all."""
        far = ((300, 400, 92, 30), "approve", "far")
        state = {"hits": [far]}
        chat_covers.begin(state)
        chat_covers.cover(state, (0, 0, 50, 50))   # A panel nowhere near it.
        chat_covers.grants_clear_of_covers(state, 1.0, False, 0, 600)
        self.assertNotIn(far, state["hits"])
        state = {"hits": [far]}
        chat_covers.begin(state)
        chat_covers.cover(state, (0, 0, 50, 50), tip=True)   # A tooltip: only its own pixels.
        chat_covers.grants_clear_of_covers(state, 1.0, False, 0, 600)
        self.assertIn(far, state["hits"])

    def test_r8_cases_leave_the_grant_out(self):
        """Codex r8: a disabled hit a cover cut took the press first before; a copy of a dropped grant; the window's
        vertical origin in the device placement."""
        disabled, grant = ((92, 100, 24, 20), "disabled", "why"), ((70, 100, 29.75, 20), "approve", "a")
        state = {"hits": [disabled, grant]}
        chat_covers.begin(state)
        chat_covers.cover(state, (100, 90, 50, 40))
        chat_covers.grants_clear_of_covers(state, 4.0, False, 0, 2000)
        self.assertNotIn(grant, state["hits"])
        twin_a, twin_b = ((10, 100, 30, 20), "approve", "same"), ((300, 100, 30, 20), "approve", "same")
        state = {"hits": [twin_a, twin_b]}
        chat_covers.begin(state)
        chat_covers.cover(state, (0, 90, 50, 40))   # Takes the first copy.
        chat_covers.grants_clear_of_covers(state, 1.0, False, 0, 600)
        self.assertNotIn(twin_b, state["hits"], "a copy of a grant left out goes too")
        taken, near = ((40, 127.99999999999999, 50, 14), "approve", "t"), ((40, 140, 50, 14), "approve", "n")
        state = {"hits": [taken, near]}
        chat_covers.begin(state)
        chat_covers.cover(state, (0, 120, 200, 10))   # Touches the first only.
        chat_covers.grants_clear_of_covers(state, 0.75, False, 0, 600, region_y=512)
        self.assertNotIn(near, state["hits"], "window rows [608, 618) and [617, ...) met before")

    def test_the_rules_page_takes_what_it_touches_whole_as_before(self):
        copy = ((10, 232, 60, 20), "copy", "x")
        state = {"hits": [copy]}
        chat_covers.begin(state)
        chat_covers.cover(state, (0, 239.25, 400, 100), whole=True)
        self.assertNotIn("copy", [hit[1] for hit in state["hits"]])

    def test_every_control_a_cover_cuts_counts_against_the_cap(self):
        state = {"hits": [((190, 0, 30, 20), "url", 1)]}
        chat_covers.begin(state)
        chat_covers.cover(state, (180, 0, 20, 20))   # A strip is left, which the final clip may remove.
        self.assertEqual(state["covered_controls"], 1)

    def test_a_drag_pages_only_in_its_own_chat_and_conversation(self):
        from angelo_agent import chat_scrollbar
        fake = SimpleNamespace(app=SimpleNamespace(timers=SimpleNamespace(is_registered=lambda f: True)))
        base = {"history_range": (100, 150, 300), "history_scroll": 900, "max_scroll": 900, "session": "s1"}
        with patch.dict(sys.modules, {"bpy": fake}):
            for began, owner, pages in (((7, "s1"), 7, True), ((7, "s2"), 7, False), ((8, "s1"), 7, False)):
                with self.subTest(began=began, owner=owner):
                    state = dict(base, scroll_drag=(0, 0, began))
                    chat_scrollbar.end_bar_drag(state, True, owner)
                    self.assertEqual("history_transition" in state, pages)

    def test_a_cancelled_bar_drag_never_pages(self):
        from angelo_agent import chat_scrollbar
        fake = SimpleNamespace(app=SimpleNamespace(timers=SimpleNamespace(is_registered=lambda f: True)))
        state = {"scroll_drag": (0, 0), "history_range": (100, 150, 300), "history_scroll": 900, "max_scroll": 900}
        with patch.dict(sys.modules, {"bpy": fake}):
            self.assertTrue(chat_scrollbar.end_bar_drag(state, commit=False))
        self.assertNotIn("history_transition", state)
        self.assertNotIn("scroll_drag", state)

    def test_painted_bounds_include_everything_drawn_through_it(self):
        drawn = []
        view = SimpleNamespace(shape=lambda *a, **k: drawn.append(a), text=lambda *a, **k: drawn.append(a),
                               measure=lambda value, size=14, *a: len(value) * size * 0.5)
        painted = chat_covers.Painted(view, (10, 100, 200, 100))
        painted.shape(20, 40, 50, 30, "c")   # Below the panel, as a short viewport pushes the tabs.
        painted.text("Hello", 15, 20, 12)
        x, y, w, h = painted.bounds()
        self.assertLessEqual(y, 20 - 12 * 0.3)
        self.assertEqual((x, x + w, y + h), (10, 210, 200))
        self.assertEqual(len(drawn), 2, "drawing goes on through it")


class Surfaces(Rule):
    def test_a_reveal_pads_the_pill_as_painted_not_a_fragment(self):
        pill = (100, 300, 200, 35)
        state = {"hits": [((260, 300, 40, 35), "approval_reveal", "c"), ((100, 330, 160, 5), "approval_reveal", "c")],
                 "approval_pointer_drawn": pill}   # The @ list covered the pill's lower left: two fragments left.
        controller = SimpleNamespace(state={"id": "chat-1"}, pending={})
        with patch.object(approval_wait, "request_reveal", lambda *a, **k: None), \
                patch.object(approval_wait, "awaiting", lambda c: None):
            approval_wait.reveal(state, controller)
        pad = approval_wait.PAD
        self.assertEqual(state["approval_shield"][0],
                         (pill[0] - pad, pill[1] - pad, pill[2] + 2 * pad, pill[3] + 2 * pad))


    def test_the_mention_list_takes_every_press_over_the_changes_pill(self):
        state = {"hits": [ROW, CHANGES], "mention": {"start": 0, "query": "c", "cursor": 0,
                                                      "rows": [("OBJECT", "Cube", "u1"), ("OBJECT", "Camera", "u2"),
                                                               ("MATERIAL", "Clay", "u3")]}}
        chat_covers.begin(state)
        composer_mention_ui.draw(View(), state, 16, 130, 420)
        picks = [hit for hit in state["hits"] if hit[1] == composer_mention_ui.ACTION]
        self.assertEqual(sorted(hit[2] for hit in picks), [0, 1, 2])
        rect = state["covers"][0][0]
        self.assertTrue(overlap(rect, CHANGES[0]), "the fixture must put the list over the pill")
        self.assert_covers(state, rect, picks)
        state["hits"] = clipped_hits(state["hits"], (0, 0, 420, 600))   # chat_view's last clip keeps the order.
        x, y = picks[0][0][0] + 5, picks[0][0][1] + 5
        self.assertEqual(canvas_controls.hit_at(state["hits"], x, y)[1], composer_mention_ui.ACTION)

    def test_the_reveal_shield_is_as_before_covers(self):
        """approval_wait's reveal shield is no cover (12-03, test_blender_approval_wait): its inert hit goes first in
        Python and the revealed card's Approve stays C's region, whose own second of arming runs with the shield's, so
        Approve answers as soon as both pass, exactly as before covers."""
        approve = ((40, 240, 90, 30), "approve", "call-1")
        state = {"hits": [approve, ROW], "message_viewport": (0, 200, 400, 300),
                 "approval_shield": ((30, 230, 110, 50), None)}
        chat_covers.begin(state)
        approval_wait.draw_pointer(state, 400, 500)
        self.assertEqual(state["hits"][0][1], INERT)
        self.assertIn(approve, canvas_focus.controls(state["hits"]))
        self.assertEqual(state["covers"], [])
class Handler(unittest.TestCase):
    def gate(self, kind, value='PRESS', point=(50, 230), captured=False, dragging=False, **state_extra):
        from angelo_agent import chat_cover_input
        state = {"hits": [ROW], "hit_region": (400, 600), **state_extra}
        chat_covers.begin(state)
        chat_covers.cover(state, (0, 200, 400, 60))
        op = SimpleNamespace(dragging=dragging, pending_click=state_extra.pop("pending", None))
        area = SimpleNamespace(tag_redraw=lambda: None)
        window = SimpleNamespace(cursor_set=lambda cursor: None)
        region = SimpleNamespace(width=400, height=600)
        return chat_cover_input.gate(op, state, SimpleNamespace(type=kind, value=value), point, window, area, region,
                                     True, captured)

    def test_on_a_cover_only_the_cover_answers(self):
        taken = {'RUNNING_MODAL'}
        for kind, value in (('WHEELUPMOUSE', 'PRESS'), ('TRACKPADPAN', 'NOTHING'), ('RIGHTMOUSE', 'PRESS'),
                            ('MIDDLEMOUSE', 'PRESS'), ('LEFTMOUSE', 'DOUBLE_CLICK'), ('LEFTMOUSE', 'RELEASE'),
                            ('MOUSEMOVE', 'NOTHING')):
            with self.subTest(event=(kind, value)):
                self.assertEqual(self.gate(kind, value), (True, taken))
        self.assertEqual(self.gate('LEFTMOUSE', 'PRESS'), (True, None), "a press goes on to the cover's hits")
        self.assertEqual(self.gate('LEFTMOUSE', 'RELEASE', pending=("rect", "inert", 1.0, 1)), (True, None),
                         "the release of the cover's own press")
        self.assertEqual(self.gate('WHEELUPMOUSE', point=(50, 100)), (False, None), "off the cover: as before")
        for held in ({"scroll_drag": (1, 2)}, {"composer_bar_drag": (1, 2)}, {"captured": True}, {"dragging": True}):
            with self.subTest(held=held):   # A gesture begun beside it keeps its own motion and release ...
                self.assertEqual(self.gate('MOUSEMOVE', 'NOTHING', **held), (False, None))
                self.assertEqual(self.gate('LEFTMOUSE', 'RELEASE', **held), (False, None))
                self.assertEqual(self.gate('WHEELUPMOUSE', **held), (True, taken), "... and nothing else")
        self.assertEqual(self.gate('EVT_DROP', 'NOTHING'), (True, taken), "a drop on a cover attaches nothing")
        self.assertEqual(self.gate('WHEELUPMOUSE', popover={"kind": "controls"}), (False, None),
                         "an open popover takes every event itself")

    def test_the_input_handler_asks_the_cover_before_anything_beneath(self):
        source = (ROOT / "scripts/addons_core/angelo_agent/chat_view.py").read_text(encoding="utf-8")
        modal = source[source.index("    def modal(self, context, event):"):]
        decided = modal.index("chat_cover_input.gate(")
        self.assertLess(decided, modal.index("if event.type == 'EVT_DROP':"), "before a drop is taken")
        for beneath in ("composer_scroll.handle(", "chat_scrollbar.handle(", "\"hover_message\"] = hovered",
                        "inside(state.get(\"composer\"", "chat_selection.press(state, plain"):
            self.assertLess(decided, modal.index(beneath), beneath)
        for guard in ("not covered and composer_scroll.handle(", "not covered and chat_scrollbar.handle(",
                      "not covered and inside(state.get(\"composer\"", "select = (not covered and"):
            self.assertIn(guard, modal)
        self.assertLess(modal.index("chat_cover_input.mention_first("), modal.index("chat_key_arming.key(event"),
                        "the open @ list has first refusal on Tab")
        drawn = source[source.index("def _draw_chat():"):source.index("    def modal(self, context, event):")]
        self.assertLess(drawn.index("chat_covers.begin(state)"), drawn.index("chat_card_draw.draw_pills("))
        self.assertLess(drawn.index("composer_mention_ui.draw("), drawn.index("grant_guard.canvas_regions("))
        self.assertLess(drawn.index("chat_covers.paint_over(state"), drawn.index("chat_composer.draw("))
        self.assertLess(drawn.index("canvas_controls.draw_canvas("), drawn.index("chat_cover_input.after_canvas("))
        self.assertLess(drawn.index("chat_cover_input.after_canvas("), drawn.index("grant_guard.canvas_regions("))
        self.assertIn("focus=chat_covers.shown_focus(state)", drawn)
        self.assertIn("chat_cover_input.withdraw(", source)
        self.assertIn("chat_cover_input.withdrawing(area, region), tk.themed():", source)   # Inside the region's host.
        self.assertIn("chat_cover_input.popover_event(popover_event,", modal)
        self.assertIn("chat_cover_input.forget(_views)", source)
        self.assertIn("chat_cover_input.for_c(state)", drawn, "C's list is bounded by the earlier batch's cap")
        self.assertIn("routing.end_draft_drag(areas, _views, event=event)", modal, "pages only where it lands")
        routing = (ROOT / "scripts/addons_core/angelo_agent/chat_input_routing.py").read_text(encoding="utf-8")
        overlay = routing[routing.index("def overlay_release("):routing.index("def cancel_pointer(")]
        self.assertIn("commit=False", overlay, "a release another surface took never pages")
        press = routing[routing.index("if event.type == 'LEFTMOUSE' and event.value == 'PRESS':"):]
        self.assertIn("end_draft_drag(areas, views, commit=False)", press[:300], "a new press ends a left-over drag")
        self.assertIn("chat_cover_input.close_popover(state)", modal, "a drop closes the popover as a cover")
        for module in ("chat_picker_draw.py", "chat_add_draw.py"):
            popup = (ROOT / "scripts/addons_core/angelo_agent" / module).read_text(encoding="utf-8")
            self.assertIn("chat_cover_input.popover_tip(state,", popup, module)


if __name__ == "__main__":
    unittest.main()
