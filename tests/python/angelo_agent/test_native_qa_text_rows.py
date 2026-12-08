# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""``qa_text_draws.judge_rows``, the chat suites' judgement of a Details block's rows as drawn. No Blender.

Review 7 of 556aedb8eaa: rows at the transcript's edge ("edge" placement) were exempt from any clip check, so a
Details scissor lowered under a visible edge row passed. Given the transcript's intended viewport, an edge row must
show what that viewport shows of it: cut there, never further.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from qa_text_draws import Draw, intended, judge_rows  # noqa: E402

VIEWPORT = (0, 100, 400, 300)   # Framebuffer pixels: the transcript shows y 100 .. 400.


def row(text, baseline, clip):
    """One drawn row at ``baseline``: its glyph box from a quarter size below to 0.8 above (size 12)."""
    return Draw(0, text, (10, baseline - 3, 10 + 7 * len(text), baseline + 9.6), clip, baseline)


class EdgeRowTests(unittest.TestCase):
    def test_an_edge_row_cut_by_the_intended_viewport_passes(self):
        draws = [row("top line", 395, VIEWPORT), row("middle", 300, VIEWPORT)]
        judged = judge_rows(draws, ["top line", "middle"], ["edge", "whole"], VIEWPORT)
        self.assertTrue(judged["submitted"] and judged["placed"])

    def test_a_scissor_lowered_under_a_visible_edge_row_fails(self):
        lowered = (0, 100, 400, 290)   # Its ceiling at y 390: the top row's visible part (392 .. 400) is cut away.
        draws = [row("top line", 395, lowered), row("middle", 300, lowered)]
        self.assertFalse(judge_rows(draws, ["top line", "middle"], ["edge", "whole"], VIEWPORT)["placed"])
        # Without the viewport (as before), the edge row was exempt.
        self.assertTrue(judge_rows(draws, ["top line", "middle"], ["edge", "whole"])["placed"])

    def test_the_intended_viewport_comes_from_the_layout_not_the_chats_scissor(self):
        # Review 8: a scissor conversion that shortened the transcript clip would shorten an expectation taken from it.
        self.assertEqual(intended((0, 50, 200, 150), 2.0), (0.0, 100.0, 400.0, 300.0))
        shortened = (0, 100, 400, 290)   # A conversion's clip, 10 px short at the top.
        draws = [row("top line", 395, shortened), row("middle", 300, shortened)]
        self.assertFalse(judge_rows(draws, ["top line", "middle"], ["edge", "whole"],
                                    intended((0, 50, 200, 150), 2.0))["placed"])

    def test_a_row_moved_after_the_layout_chose_it_fails(self):
        # Review 9: the top edge row offset outward after layout chose it, then clipped away; judged by where it was
        # moved, nothing of it seemed due. Each drawn row must sit on its layout baseline.
        moved = [row("top line", 405, VIEWPORT), row("middle", 300, VIEWPORT)]   # Laid out at 395.
        self.assertFalse(judge_rows(moved, ["top line", "middle"], ["edge", "whole"], VIEWPORT, [395, 300])["placed"])
        kept = [row("top line", 395, VIEWPORT), row("middle", 300.5, VIEWPORT)]
        self.assertTrue(judge_rows(kept, ["top line", "middle"], ["edge", "whole"], VIEWPORT, [395, 300])["placed"])

    def test_an_edge_row_the_viewport_shows_none_of_may_be_dropped(self):
        draws = [row("past the top", 404, (0, 100, 400, 280)), row("middle", 300, (0, 100, 400, 280))]
        self.assertTrue(judge_rows(draws, ["past the top", "middle"], ["edge", "whole"], VIEWPORT)["placed"])


if __name__ == "__main__":
    unittest.main()
