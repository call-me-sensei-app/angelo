# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Flesh's words in every language (doc/angelo/flesh.rst): the card's step words keep their own context.

Flesh's two scales (Strength: Off, Subtle, Natural, Strong; how much contacts press in: Off, Gentle, Natural, Deep) are
adjectives or adverbs that agree with Flesh's own labels. The same English words in other cards (Scatter's wind
"Strong" and "Gentle", Detail's "Deep") agree with different labels, so a bare entry would give one of them the wrong
form in many languages (Russian "Сильный"/"Сильно", Japanese "強い"/"強め"): after the 2.2.0 merge one bare entry served
both. Flesh's words therefore live in the context ``flesh_logic.LEVELS``; this checks the card asks in it, the marks
name it literally (Blender's extractor reads only a literal), and every catalogue translates each word there.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from angelo_agent import card_kit as kit, flesh_logic as logic  # noqa: E402
from test_native_flesh import FakeSource  # noqa: E402
from test_native_tension_map import FakeView  # noqa: E402

STEPS = {text for scale in (logic.STRENGTH_STEPS, logic.INFLUENCE_STEPS) for _, text in scale}


def catalogue_entries(path):
    i18n = str(ROOT / "scripts/angelo/i18n")
    sys.path.insert(0, i18n)
    try:
        import po
    finally:
        sys.path.remove(i18n)
    return {entry.key: entry for entry in po.read(str(path))[1] if not entry.obsolete}


class StepWordTests(unittest.TestCase):
    def setUp(self):
        from angelo_agent import flesh_card
        flesh_card.SESSION.update(collapsed=None, anchor=None)
        self.addCleanup(flesh_card.SESSION.update, collapsed=None, anchor=None)

    def test_the_card_asks_for_every_step_word_in_its_context(self):
        from angelo_agent import flesh_card
        asked, real = [], flesh_card.iface_

        def record(message, msgctxt=None, /, **fields):
            asked.append((message, msgctxt))
            return real(message, msgctxt, **fields)
        for strength in (0.0, 0.5, 1.0, 2.0):   # The folded title names the chosen Strength step.
            source = FakeSource(strength=strength)
            with mock.patch.object(flesh_card, "iface_", record):
                flesh_card.FleshCard(source)._build(FakeView(), 1.0, 1000, kit.UiState(), source.snapshot(),
                                                    compact=False)
                flesh_card.summary(source.snapshot())
        self.assertEqual({message for message, _ in asked if message in STEPS}, STEPS)
        self.assertEqual({ctxt for message, ctxt in asked if message in STEPS}, {logic.LEVELS})

    def test_every_mark_names_the_context_literally(self):
        tree = ast.parse(Path(logic.__file__).read_text(encoding="utf-8"))
        marks = [node for node in ast.walk(tree) if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "n_"
                 and node.args and isinstance(node.args[0], ast.Constant) and node.args[0].value in STEPS]
        self.assertEqual({node.args[0].value for node in marks}, STEPS)
        for node in marks:
            self.assertEqual([arg.value for arg in node.args[1:2] if isinstance(arg, ast.Constant)], [logic.LEVELS])

    def test_every_language_translates_each_step_word_in_the_context(self):
        template = catalogue_entries(ROOT / "locale/angelo/angelo.pot")
        for word in STEPS:
            self.assertIn((logic.LEVELS, word), template)
        catalogues = sorted((ROOT / "locale/angelo/po").glob("*.po")) + [ROOT / "locale/angelo/src/ar.po"]
        self.assertGreater(len(catalogues), 20)
        for path in catalogues:
            entries = catalogue_entries(path)
            for word in STEPS:
                entry = entries.get((logic.LEVELS, word))
                self.assertTrue(entry is not None and entry.str, (path.name, word))


class NameListTests(unittest.TestCase):
    """Object names inside Flesh's sentences (the reports, the card's "on" line, the folded title) are joined in the
    language's own list separator and reading order (``ui_text.list_join``): a bare ``", ".join`` showed a Latin comma
    in Japanese and Chinese and laid an Arabic list out last-first (the 2.2.0 UI audit's FR-13 class)."""

    def test_names_take_the_languages_separator(self):
        from angelo_agent import flesh_card, ui_text
        for code, separator in (("en", ", "), ("ja", "、"), ("zh_HANS", "、"), ("de", ", ")):
            with mock.patch.object(ui_text, "language", lambda code=code: code):
                self.assertEqual(flesh_card.collider_summary(["Seat", "Hand"]), "Seat" + separator + "Hand")
                names = ["Name%d" % i for i in range(flesh_card.SHOWN_NAMES + 2)]   # Two more than it shows.
                self.assertEqual(flesh_card.collider_summary(names),
                                 separator.join(names[:flesh_card.SHOWN_NAMES]) + " +2")

    def test_no_flesh_module_joins_names_with_a_bare_comma(self):
        addon = ROOT / "scripts/addons_core/angelo_agent"
        for path in sorted(addon.glob("flesh*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "join"
                        and isinstance(node.func.value, ast.Constant) and node.func.value.value.strip() == ","):
                    self.fail("%s:%d joins with %r: use ui_text.list_join" % (path.name, node.lineno,
                                                                            node.func.value.value))


class FoldedTitleTests(unittest.TestCase):
    def test_a_folded_title_joins_in_reading_order(self):
        """card_fold.title (every card that folds, Flesh's too) joins its pieces as ui_text.join does: shaped Arabic
        pieces joined with a plain join were laid out last-first."""
        from angelo_agent import card_fold, rtl_text, ui_text
        pieces = [rtl_text.to_visual("اللحم"), rtl_text.to_visual("طبيعي"), "Seat"]
        self.assertEqual(card_fold.title(pieces[0], pieces[1:]), ui_text.join(pieces, card_fold.SEPARATOR))
        self.assertNotEqual(card_fold.title(pieces[0], pieces[1:]), card_fold.SEPARATOR.join(pieces))
        self.assertEqual(card_fold.title("Flesh", ["Natural", "", "Seat"]), "Flesh · Natural · Seat")


if __name__ == "__main__":
    unittest.main()
