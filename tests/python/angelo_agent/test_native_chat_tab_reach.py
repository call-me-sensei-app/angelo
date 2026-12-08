# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Tab reaches every control of the chat, those scrolled out of view too, and scrolls to them
(``canvas_focus.key``'s ``reach`` and ``reveal``, ``chat_focus_reach``).

Evidence (2.2.0 UI/UX audit, the plan card captures): the chat registered only the controls on screen, so Tab could
not reach a card's Go with this or Approve scrolled out of view, and never scrolled. The class: every control of every
chat card, and any Angelo surface that scrolls. Safety kept: a control is activated only on screen (Return on a focused
control out of view only reveals it), and a control off screen is never recorded as drawn (approval consent).
"""

import suite_isolation  # noqa: F401  Standalone provider isolation.

import ast
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import canvas_focus, chat_focus_reach  # noqa: E402

VIEWPORT = (0, 100, 400, 500)   # The transcript: y 100 to 600 (region pixels, y up).
HEADER = ((0, 610, 400, 30), "usage", None)
SEND = ((360, 40, 28, 28), "send", None)
ABOVE = ((20, 900, 120, 30), "plan_go", ("call-1", 0))     # Scrolled above the transcript's top.
SHOWN = ((20, 300, 120, 30), "plan_go", ("call-1", 1))
BELOW = ((20, -200, 120, 30), "approve", "call-2")       # Below its bottom (scrolled to an older row).


def key(kind, value='PRESS', shift=False):
    return SimpleNamespace(type=kind, value=value, shift=shift, ctrl=False, oskey=False, alt=False, is_repeat=False)


def drawn_state():
    """A chat as drawn: the transcript's hits clipped to SHOWN, then the header and the composer."""
    state = {"message_viewport": VIEWPORT, "hits": [SHOWN, HEADER, SEND]}
    chat_focus_reach.note(state, [ABOVE, SHOWN, BELOW, ((0, 0, 1, 1), canvas_focus.DISABLED, "why")], 1)
    return state


class ReachOrderTests(unittest.TestCase):
    def test_the_chat_reads_header_then_transcript_then_composer(self):
        order = [(hit[1], hit[2]) for hit in chat_focus_reach.reach(drawn_state())]
        self.assertEqual(order, [("usage", None), ("plan_go", ("call-1", 0)), ("plan_go", ("call-1", 1)),
                                 ("approve", "call-2"), ("send", None)])

    def test_no_reach_before_a_draw(self):
        self.assertIsNone(chat_focus_reach.reach({"hits": [SEND]}))


class RevealTests(unittest.TestCase):
    def test_a_control_above_scrolls_the_content_down_and_one_below_up_just_enough(self):
        state = {"message_viewport": VIEWPORT}
        chat_focus_reach.reveal(state, ABOVE[0])
        self.assertEqual(chat_focus_reach.scrolled(state, 50), 50 + (930 - 600) + chat_focus_reach.MARGIN)
        chat_focus_reach.reveal(state, BELOW[0])
        self.assertEqual(chat_focus_reach.scrolled(state, 500), 500 - (100 + 200 + chat_focus_reach.MARGIN))
        self.assertEqual(chat_focus_reach.scrolled(state, 7), 7)   # Applied once.

    def test_a_control_taller_than_the_transcript_shows_its_top_and_one_within_its_margin_moves(self):
        state = {"message_viewport": VIEWPORT}
        chat_focus_reach.reveal(state, (20, -300, 100, 800))   # 800 tall in a 500 transcript, its top at 500.
        self.assertEqual(chat_focus_reach.scrolled(state, 0), 500 - 600 + chat_focus_reach.MARGIN)
        chat_focus_reach.reveal(state, (20, 570, 100, 28))   # Whole, but its ring would be cut at the top.
        self.assertEqual(chat_focus_reach.scrolled(state, 0), 598 - 600 + chat_focus_reach.MARGIN)
        chat_focus_reach.reveal(state, (20, 300, 100, 28))   # Whole with room: nothing moves.
        self.assertEqual(chat_focus_reach.scrolled(state, 0), 0)


class KeyTests(unittest.TestCase):
    def press(self, state, event, revealed):
        reach = chat_focus_reach.reach(state)
        return canvas_focus.key(event, state, lambda: None, reach=reach, drawn=True, reveal=revealed.append)

    def test_tab_reaches_a_control_out_of_view_and_asks_for_it_to_be_shown(self):
        state, revealed = drawn_state(), []
        self.press(state, key('TAB'), revealed)
        self.assertEqual(state["focus"], ("usage", None))
        self.press(state, key('TAB'), revealed)
        self.assertEqual(state["focus"], ("plan_go", ("call-1", 0)))
        self.assertEqual(revealed, [ABOVE[0]])
        self.press(state, key('TAB'), revealed)   # On screen: nothing to reveal.
        self.assertEqual(revealed, [ABOVE[0]])
        self.press(state, key('TAB', shift=True), revealed)
        self.assertEqual(state["focus"], ("plan_go", ("call-1", 0)))

    def test_return_on_a_control_out_of_view_only_shows_it(self):
        state, revealed = drawn_state(), []
        state["focus"] = ("approve", "call-2")
        self.assertIs(self.press(state, key('RET'), revealed), False)   # Not activated unseen.
        self.assertEqual(revealed, [BELOW[0]])
        self.assertEqual(state["focus"], ("approve", "call-2"))   # Kept: not a control that went away.
        state["hits"] = [((20, 300, 120, 30), "approve", "call-2"), HEADER, SEND]   # Drawn on screen now.
        self.assertEqual(self.press(state, key('RET'), revealed), ("approve", "call-2"))

    def test_a_surface_without_reach_is_unchanged(self):
        state = {"hits": [SHOWN, SEND]}
        canvas_focus.key(key('TAB'), state, lambda: None)
        self.assertEqual(state["focus"], ("plan_go", ("call-1", 1)))
        self.assertEqual(canvas_focus.key(key('RET'), state, lambda: None), ("plan_go", ("call-1", 1)))


class DrawSiteTests(unittest.TestCase):
    def test_controls_off_screen_are_never_recorded_as_drawn(self):
        # chat_guard.shown_approvals records each Approve as seen (worker consent): it gets only the clipped hits; the
        # transcript's full list goes to chat_focus_reach.note alone.
        tree = ast.parse((ADDON / "chat_view.py").read_text(encoding="utf-8"))
        shown = [node for node in ast.walk(tree) if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                 and node.func.attr == "shown_approvals"]
        self.assertTrue(shown)
        for call in shown:
            argument = call.args[1]
            self.assertTrue(isinstance(argument, ast.Call) and getattr(argument.func, "id", "") == "clipped_hits",
                            ast.unparse(call))
        noted = [node for node in ast.walk(tree) if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                 and node.func.attr == "note" and getattr(node.func.value, "id", "") == "chat_focus_reach"]
        self.assertEqual(len(noted), 1)


if __name__ == "__main__":
    unittest.main()
