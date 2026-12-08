# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""The chat approval card offers Approve only while its disclosure is whole inside the transcript's viewport
(approval_disclosure; Codex review of c20323b5aa7, MUST 3). Covered: the disclosure's copy drawn directly above Approve (its rows, its
room, where it is drawn) and gated on; ``offered`` against the viewport (inside, partly above, partly below, not found, no viewport measured, nothing to
disclose); Fab's approval message carries its acquisition note as the disclosure, ending the body, and none for an
owned listing; the card and the review wire it (Approve's only hit goes through the gate). The real chat is
``test_blender_chat_approval_gate``.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import approval_disclosure, disclosure_gate  # noqa: E402

NOTE = "Also adds it to your Fab library, accepting the Fab Standard License."


def row(text):
    return SimpleNamespace(logical=text, value=text)


class View:
    """A chat view stand-in: wraps at spaces by character count, records what is drawn."""

    _font = None

    def __init__(self):
        self.drawn = []

    def wrap(self, text, width, size, font):
        rows, row = [], ""
        for word in text.split():
            if row and len(row) + 1 + len(word) > width / 8:
                rows.append((row, 0))
                row = word
            else:
                row = (row + " " + word).strip()
        return rows + [(row, 0)] if row else rows

    def text(self, value, x, y, size, color, *args, **kwargs):
        self.drawn.append((value, x, y))


class FooterTests(unittest.TestCase):
    """The disclosure is drawn again directly above Approve and Approve is gated on that copy: the two are on screen
    together however short the chat (Codex review of 6a7d3ba4f72, SHOULD 1)."""

    def card(self, disclosure=NOTE, width=300):
        view = View()
        rows = approval_disclosure.footer_rows(view, disclosure, width, 13)
        return {"disclosure": disclosure, "footer": rows}, view

    def test_its_rows_and_room(self):
        message, _view = self.card()
        self.assertGreater(len(message["footer"]), 1)
        self.assertEqual("".join(r[0] for r in message["footer"]).replace(" ", ""), NOTE.replace(" ", ""))
        self.assertEqual(approval_disclosure.footer_height(message, 20),
                         len(message["footer"]) * 20 + approval_disclosure.GAP)
        self.assertEqual(approval_disclosure.footer_rows(View(), "", 300, 13), ())
        self.assertEqual(approval_disclosure.footer_height({"footer": ()}, 20), 0)

    def test_drawn_right_above_the_buttons_and_offered_only_whole(self):
        message, view = self.card()
        rows = len(message["footer"])
        state = {"message_viewport": (0, 0, 400, 400)}
        self.assertTrue(approval_disclosure.footer(message, state, "call", 56, 20, 13, view))
        baselines = [y for _v, _x, y in view.drawn]
        self.assertEqual(len(baselines), rows)
        self.assertEqual(baselines[-1], 56 + approval_disclosure.GAP + 6)   # The last row sits on the buttons.
        self.assertEqual([b - baselines[0] for b in baselines], [-20 * i for i in range(rows)])
        top = baselines[0] + 13
        state = {"message_viewport": (0, 0, 400, top - 1)}   # Its first row cut by the viewport's top.
        self.assertFalse(approval_disclosure.footer(message, state, "call", 56, 20, 13, View()))
        state = {"message_viewport": (0, 0, 400, top + 1)}
        self.assertTrue(approval_disclosure.footer(message, state, "call", 56, 20, 13, View()))

    def test_nothing_to_disclose_draws_nothing_and_offers(self):
        view = View()
        self.assertTrue(approval_disclosure.footer({"footer": ()}, {}, "call", 56, 20, 13, view))
        self.assertEqual(view.drawn, [])


class OfferedTests(unittest.TestCase):
    """Rows 2-3 of a body whose first baseline is 300, 20 px apart, size 13: the note spans 236.1 to 273."""

    def offered(self, viewport, found=(2, 3), disclosure=NOTE):
        state = {} if viewport == "unmeasured" else {"message_viewport": viewport}
        message = {"disclosure": disclosure, "disclosure_rows": found}
        return approval_disclosure.offered(message, state, "call", 300, 20, 13), state

    def test_only_while_the_whole_note_is_inside_the_viewport(self):
        self.assertEqual(self.offered((0, 100, 400, 300))[0], True)
        self.assertEqual(disclosure_gate.DISCLOSED["approve_card"], True)
        self.assertEqual(self.offered((0, 100, 400, 170))[0], False, "its first row above the viewport")
        self.assertEqual(disclosure_gate.DISCLOSED["approve_card"], False)
        self.assertEqual(self.offered((0, 250, 400, 300))[0], False, "its last row under the composer")
        self.assertEqual(self.offered((0, 100, 400, 300), found=None)[0], False, "not found whole")
        self.assertEqual(self.offered("unmeasured")[0], False, "no viewport measured")
        offered, state = self.offered((0, 100, 400, 300))
        self.assertEqual(state["approval_disclosed"], {"call": True})

    def test_half_a_pixel_at_every_scale(self):
        """The viewport's top half a layout unit under the note's top (273): half a pixel at 1x, as the drawn glyphs
        allow, but a whole pixel at 2x, where the scissor cuts the note (the Mac Retina run: glyph top 484 px,
        scissor 483 px, Approve offered). The gate compares in pixels at the chat's own scale."""
        message = {"disclosure": NOTE, "disclosure_rows": (2, 3)}
        for scale, offered in ((1.0, True), (2.0, False), (4.0, False)):
            with self.subTest(scale=scale):
                view = SimpleNamespace(_font=None, _scale=scale)
                state = {"message_viewport": (0, 100, 400, 172.5)}
                self.assertEqual(approval_disclosure.offered(message, state, "call", 300, 20, 13, view=view), offered)
        state = {"message_viewport": (0, 100, 400, 172.8)}   # 0.2 under: 0.4 px at 2x, inside the half pixel.
        self.assertTrue(approval_disclosure.offered(message, state, "call", 300, 20, 13,
                                                    view=SimpleNamespace(_font=None, _scale=2.0)))
        self.assertFalse(disclosure_gate.inside((0, 0, 10, 10.6), (0, 0, 10, 10), scale=1.0))
        self.assertTrue(disclosure_gate.inside((0, 0, 10, 10.4), (0, 0, 10, 10), scale=1.0))
        self.assertFalse(disclosure_gate.inside((0, 0, 10, 10.4), (0, 0, 10, 10), scale=2.0))
        # A caller that has not said its scale fails closed: no slack at all, never half a unit of its own.
        self.assertFalse(disclosure_gate.inside((0, 0, 10, 10.1), (0, 0, 10, 10)))
        self.assertTrue(disclosure_gate.inside((0, 0, 10, 10), (0, 0, 10, 10)))
        gate = disclosure_gate.Gate("probe")
        self.assertFalse(gate.part(True, rect=(0, 0, 10, 10.1), clip=(0, 0, 10, 10)))

    def test_never_under_what_is_drawn_over_the_transcript(self):
        """The covers chat_covers holds, those known ahead (the Rules page, the @ list, the blocked notice) and timed
        ones while they last: one source of truth for the gate and the chat's input (Codex review of 6a7d3ba4f72)."""
        from angelo_agent import chat_covers
        message = {"disclosure": NOTE, "disclosure_rows": (2, 3)}
        state = {"message_viewport": (0, 100, 400, 300)}
        chat_covers.begin(state)
        chat_covers.ahead(state, [None, (12, 260, 376, 140)])   # Over its first row.
        self.assertFalse(approval_disclosure.offered(message, state, "call", 300, 20, 13))
        chat_covers.begin(state)
        chat_covers.ahead(state, [(16, 100, 320, 150)])   # The @ list (100 to 250), over its last row (236 up).
        self.assertFalse(approval_disclosure.offered(message, state, "call", 300, 20, 13))
        chat_covers.begin(state)
        chat_covers.ahead(state, [(12, 280, 376, 120)])   # Above it.
        self.assertTrue(approval_disclosure.offered(message, state, "call", 300, 20, 13))
        state["covers"] = [((12, 200, 376, 100), 0.0)]   # A shield that lapsed long ago.
        self.assertTrue(approval_disclosure.offered(message, state, "call", 300, 20, 13))

    def test_the_covers_ahead_are_the_rectangles_the_overlays_draw(self):
        from angelo_agent import chat_overlays_ahead, composer_mention_ui
        state = {"mention": {"rows": [("object", "Cube", None), ("object", "Chair", None)], "cursor": 0}}
        listed = composer_mention_ui.rect(state, 16, 204, 400)
        self.assertEqual(listed, (16, 204, 320, composer_mention_ui.ROW * 2 + 8))
        self.assertIsNone(composer_mention_ui.rect({}, 16, 204, 400))
        found = chat_overlays_ahead.rects(None, state, None, (0, 200, 400, 300), 400, 200)
        self.assertIn(listed, found)   # As chat_view draws it: 4 above the composer's top.
        registered = dict(state, covers=[])
        chat_overlays_ahead.viewport(None, registered, None, (0, 200, 400, 300), 200)
        self.assertEqual([rect for rect, _until in registered["covers"]], [listed])   # Width: the viewport's.
        draw = (ADDON / "composer_mention_ui.py").read_text(encoding="utf-8")
        body = draw[draw.index("def draw("):]
        self.assertIn("_x, _y, w, h = rect(state, left, bottom, width)", body)   # Drawn where it is said to be.
        view = (ADDON / "chat_view.py").read_text(encoding="utf-8")
        self.assertIn("composer_mention_ui.draw(_this_module(), state, 16, composer_bottom + composer_height + 4", view)
        self.assertIn("chat_start_states.draw_blocked(sys.modules[__name__], state, width, composer_bottom + "
                      "composer_height + 8)", view)
        starts = (ADDON / "chat_start_states.py").read_text(encoding="utf-8")
        self.assertIn("layout = blocked_layout(view, state, width, bottom)", starts)

    def test_the_open_mention_list_has_first_refusal_on_its_keys(self):
        view = (ADDON / "chat_view.py").read_text(encoding="utf-8")
        self.assertLess(view.index("chat_cover_input.mention_first("),
                        view.index("handled = chat_key_arming.key("))   # Tab completes a mention, never moves focus.

    def test_rows_reach_at_least_an_em_and_are_measured_when_a_font_is_given(self):
        self.assertEqual(disclosure_gate.row_top(None, "Also adds it", 100, 13), 113)   # No font: an em.
        self.assertEqual(disclosure_gate.row_top(SimpleNamespace(_font=0), "", 100, 13), 113)   # Nothing drawn.
        gui = (ROOT / "tests/python/angelo_agent/test_blender_chat_approval_gate.py").read_text(encoding="utf-8")
        self.assertIn("qa_text_draws", gui)   # The glyphs really drawn judge it in the running app (Arabic marks).

    def test_a_card_with_nothing_to_disclose_is_offered(self):
        self.assertTrue(approval_disclosure.offered({}, {}, "call", 300, 20, 13))
        self.assertTrue(self.offered("unmeasured", found=None, disclosure="")[0])


class WiringTests(unittest.TestCase):
    def test_fab_carries_its_acquisition_note_as_the_disclosure(self):
        source = (ADDON / "library_approvals.py").read_text(encoding="utf-8")
        fab = source[source.index("def _fab_message"):]
        self.assertIn("note = fab_ui.acquisition_note(facts['license'])", fab)
        self.assertIn("body += '\\n' + note", fab)
        self.assertIn("'disclosure': note", fab)

    def test_the_card_gates_its_only_approve_hit(self):
        draw = (ADDON / "chat_card_draw.py").read_text(encoding="utf-8")
        approval = draw[draw.index("def _draw_approval"):draw.index("def _count_chips")]
        self.assertEqual(approval.count('"approve"'), 1)
        self.assertIn('"approve", key, "primary")\n         if approval_disclosure.footer(message, state, key, '
                      'bottom + BUTTON_Y + BUTTON_H', approval)
        self.assertIn("else approval_disclosure.withheld(", approval)
        block = draw[draw.index("def approval_block"):draw.index("PREVIEW_TITLE")]
        self.assertIn("footer=approval_disclosure.footer_rows(", block)
        self.assertIn("approval_disclosure.footer_height(card, line_height)", block)   # Its room in the card.
        self.assertIn("approval_disclosure.footer_height(message, line_height), button)", approval)   # Standing above.
        review = (ADDON / "approval_review.py").read_text(encoding="utf-8")
        self.assertIn('transcript["disclosure"] = message.get("disclosure") or ""', review)
        self.assertEqual(disclosure_gate.COMMITS["approve_card"], ("approval_disclosure", "offered"))
        view = (ADDON / "chat_view.py").read_text(encoding="utf-8")
        # What is drawn over the transcript after it is known before it draws (chat_covers.ahead).
        self.assertLess(view.index("chat_overlays_ahead.viewport(_this_module(), state, controller, message_viewport"),
                        view.index("for role, message, rows, block_height"))

    def test_the_hint_is_translated_already(self):
        catalog = (ROOT / "locale/angelo/angelo.pot").read_text(encoding="utf-8")
        self.assertIn('msgid "%s"' % approval_disclosure.SCROLL_HINT, catalog)


if __name__ == "__main__":
    unittest.main()
