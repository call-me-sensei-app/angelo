# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A card's ``status`` follows the card kit's contract: None, or ``(notice kind, title, body)`` drawn as
``kind, title, body = self.status; b.notice(kind, title, body)`` (endpoint_sheet, providers_sheet, the gallery's
harness). Never ``b.notice(*self.status)``: the translation scanner cannot read a spread argument
(test_native_translation guards it; found on W-17's first VM CI run).

Found on release/v2.3.0 R1 (W-17): the Anime & Stylized, Hand Grab and Shape Key cards kept a bare string (Shape
Key with a separate status_kind), so test_native_every_surface_scrolls' gallery sweep, which gives every card a long
status notice, raised at the first of them and checked no card after it. Checked on every card in the gallery, and in
the source of every card module."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ADDON = HERE.parents[2] / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))

import card_gallery  # noqa: E402
from host_test_policy import required_skip  # noqa: E402

try:
    import numpy as np
except ImportError:
    np = None


class StatusContractTests(unittest.TestCase):
    @unittest.skipIf(np is None, required_skip("NumPy is not installed"))
    def test_every_cards_status_is_none_or_a_notice(self):
        found, checked = [], 0
        for key in sorted(card_gallery.FACTORIES):
            with card_gallery.built(key) as card:
                if not hasattr(card, "status"):
                    continue
                checked += 1
                status = card.status
                if status is not None and not (isinstance(status, tuple) and len(status) == 3
                                               and all(isinstance(part, str) for part in status)):
                    found.append("%s: status %r" % (key[1], status))
        self.assertEqual([], found)
        self.assertGreater(checked, 3)

    def test_an_empty_success_message_shows_no_notice(self):
        """R1 drew no notice for an empty message (a falsy string); the contract keeps that: None, never a tuple with
        no title (review of c67775d6716)."""
        from angelo_agent import anime_card, hand_grab_card, shape_key_card
        from types import SimpleNamespace
        host = SimpleNamespace(redraw=lambda: None, close=lambda how="done": None)
        for key, action in ((("anime_card", "AnimeCard"), "apply_cel"), (("hand_grab_card", "HandGrabCard"), "apply"),
                            (("shape_key_card", "ShapeKeyCard"), "cleanup")):
            with card_gallery.built(key) as card:
                card.source.apply = lambda *args, **kwargs: (True, "")
                card.act(action, None, host)
                self.assertIsNone(card.status, key)
        del anime_card, hand_grab_card, shape_key_card

    def test_no_card_draws_its_status_as_one_argument(self):
        """``notice(kind, self.status)`` passes the whole status as the title: the contract unpacks it."""
        found = []
        for path in sorted(ADDON.glob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "notice"
                        and any(isinstance(arg, ast.Attribute) and arg.attr == "status"
                                and isinstance(arg.value, ast.Name) and arg.value.id == "self" for arg in node.args)):
                    found.append("%s:%d" % (path.name, node.lineno))
        self.assertEqual([], found, "draw a status as kind, title, body = self.status; b.notice(kind, title, body)")


if __name__ == "__main__":
    unittest.main()
