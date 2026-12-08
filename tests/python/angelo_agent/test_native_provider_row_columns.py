# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A row of AI Providers keeps its text a readable column whatever its controls (providers_page_layout.MIN_TEXT).

Found on the External AI apps card (2026-11-26 QA capture of the 2.2.0 app policy, also in 2.1.0): a connected app's
"Connected" chip, Copy setup and Disconnect took so much of the row that its sentence wrapped a few words a line.
The class is any row whose right-hand controls leave the text less than ``MIN_TEXT``: they move under the text.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from angelo_agent import card_kit as kit, providers_page_layout as page  # noqa: E402
from test_native_notice_cards import FakeView  # noqa: E402

SENTENCE = "Works through Angelo's agent: sends it messages, follows its progress and sees what it sees."
ROWS = {   # Rows of several cards with wide controls: the class, not the one row that showed it.
    "connected app": {"kind": "connection", "tile": "C", "name": "Claude Code", "lines": [SENTENCE],
                      "chip": ("Connected", "teal", False), "app": "claude_code",
                      "buttons": [("Connect Claude Code", "mcp_connect", "claude_code", "primary"),
                                  ("Copy Setup", "mcp_copy", "claude_code", "ghost"),
                                  ("Disconnect", "mcp_disconnect", "claude_code", "ghost")]},
    "connection with icons": {"kind": "connection", "tile": "O", "name": "OpenAI API key",
                              "lines": ["Billed to your OpenAI account per request; the key stays in your keychain."],
                              "chip": ("Ready", "teal", False),
                              "icons": [("gear", "edit", "k", "Edit"), ("trash", "rm", "k", "Remove")],   # With tips.
                              "buttons": [("Test connection", "test", "k", "secondary")]},
    "short row": {"kind": "connection", "tile": "V", "name": "VS Code", "lines": ["Any other app."],
                  "buttons": [("Copy Setup", "mcp_copy", "vscode", "secondary")]},
}


def plan_at(width, row):
    section = {"title": "External AI apps (MCP)", "rows": [dict(row)]}
    built = {"hero": {"title": "AI Providers", "purpose": "The accounts Angelo's agent works with."},
             "attention": [], "team": None, "sections": [section], "trust": "Keys stay private."}
    return page.layout(FakeView(), built, width, 2000, 1.0, kit.UiState())


class RowColumnTests(unittest.TestCase):
    def test_the_text_keeps_a_readable_column_and_no_control_covers_it(self):
        for label, row in ROWS.items():
            for width in (1100, 900, 840, 700, 620, 520, 380):
                with self.subTest(row=label, width=width):
                    plan = plan_at(width, row)
                    card_x, _, card_w, _ = plan.card
                    line = row["lines"][0]
                    texts = [op for op in plan.ops if op[0] == "text" and op[1].strip() and op[1].strip() in line]
                    pieces = [op for op in texts if op[1].strip() != line.strip()] or texts
                    widest = min(card_w - 120, page.MIN_TEXT)
                    self.assertLessEqual(len(pieces), math.ceil(FakeView.measure(line, 12.5, 1) / widest) + 1,
                                         [op[1] for op in pieces])
                    controls = [rect for rect, action, _ in plan.hits if action in {b[1] for b in row["buttons"]}]
                    self.assertEqual(len(controls), len(row["buttons"]), "every button stays clickable")
                    for bx, by, bw, bh in controls:
                        self.assertGreaterEqual(bx, card_x - 1)
                        self.assertLessEqual(bx + bw, card_x + card_w + 1)
                        for op in texts:
                            tx, ty, size = op[2], op[3], op[4]
                            tw = FakeView.measure(op[1], size, 1)
                            apart = tx + tw <= bx or bx + bw <= tx or ty + size <= by or by + bh <= ty - 0.4 * size
                            self.assertTrue(apart, (op[1], (bx, by, bw, bh)))

    def test_tab_follows_reading_order(self):
        for label, row in ROWS.items():
            for width in (1100, 620, 380):
                with self.subTest(row=label, width=width):
                    plan = plan_at(width, row)
                    ours = {(b[1], b[2]) for b in row["buttons"]} | {(i[1], i[2]) for i in row.get("icons", ())}
                    where = {(action, value): (round(-y), x) for (x, y, _, _), action, value in plan.hits}
                    order = [key for key in plan.focus_order if key in ours]
                    self.assertEqual(len(order), len(ours), "every control is reachable with Tab")
                    self.assertEqual(order, sorted(order, key=lambda key: where[key]), "top to bottom, left to right")

    def test_a_wide_page_keeps_the_controls_beside_the_text(self):
        plan = plan_at(1100, ROWS["short row"])
        (bx, by, _, _), = [rect for rect, action, _ in plan.hits if action == "mcp_copy"]
        text = next(op for op in plan.ops if op[0] == "text" and op[1].strip() == "VS Code")
        self.assertGreater(bx, text[2] + FakeView.measure("VS Code", text[4], 1), "beside, as before")


if __name__ == "__main__":
    unittest.main()
