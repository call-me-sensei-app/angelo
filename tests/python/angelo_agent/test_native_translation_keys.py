# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A hint's key names reach every language as printed on the key (``validate.hint_keys``), no bpy.

The person presses the key the hint names, so "Enter Build Rig" is Enter in German too, never "Eingabe" (2.2.0's Rig
from Markers drag hint had Eingabe, Intro, Entrée, Invio and Retur while its sibling hint kept Enter). Outside a key
legend or a bracketed key list, Enter or a capital letter is an ordinary word and may be translated.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/angelo"))

from i18n import languages, po, validate  # noqa: E402

GERMAN = languages.BY_CODE["de"]


def key_errors(english, text, language=GERMAN):
    return [i.message for i in validate.check_entry(language, po.Entry(english, "", ""), po.Entry(english, text, ""))
            if i.severity == "error" and i.message.startswith("key ")]


class HintKeyTests(unittest.TestCase):
    def test_a_legends_keys_are_found_and_a_sentences_words_are_not(self):
        self.assertEqual(["F", "M", "Enter", "Esc"], validate.hint_keys(
            "Drag a point  ·  F Frame Hand  ·  M Mirror: {mirror}  ·  Enter Build  ·  Esc Cancel"))
        self.assertEqual(["Enter", "Esc", "F"], validate.hint_keys("Point at the view to use its keys (Enter, Esc, F)"))
        self.assertEqual(["Tab", "Ctrl+Z"], validate.hint_keys("Tab Next Field  ·  Ctrl+Z Undo"))
        for sentence in ("Enter a message", "Press Enter to send", "A pose · T pose", "Delete {path}",
                         "Axes (x, y, z)", "Mirror along (X, Y, Z)", "Pick one (A, B)",
                         "One entry  ·  F Frame Hand"):
            self.assertEqual([], validate.hint_keys(sentence), sentence)

    def test_a_translated_key_name_is_refused_and_a_literal_one_passes(self):
        legend = "Drag a marker  ·  F Frame Hand  ·  Enter Build Rig  ·  Esc Cancel"
        german = "Marker ziehen  ·  F Hand einrahmen  ·  {}  ·  Esc Abbrechen"
        self.assertEqual([], key_errors(legend, german.format("Enter Rig bauen")))
        self.assertTrue(key_errors(legend, german.format("Eingabe Rig bauen")))
        listed = "Point at the 3D view to use the markers' keys (Enter, Esc, F, M, R)"
        french = languages.BY_CODE["fr"]
        self.assertTrue(key_errors(listed, "Pointez sur la vue 3D (Entrée, Esc, F, M, R)", french))
        self.assertEqual([], key_errors(listed, "Pointez sur la vue 3D (Enter, Esc, F, M, R)", french))
        arabic = languages.BY_CODE["ar"]   # its own list comma; the keys themselves unchanged
        self.assertEqual([], key_errors(listed, "أشِر إلى العرض (Enter، Esc، F، M، R)", arabic))

    def test_a_single_letter_key_must_stand_alone(self):
        legend = "F Frame Hand  ·  R Find Again"
        self.assertTrue(key_errors(legend, "Fx Hand einrahmen  ·  R Erneut suchen"))
        self.assertTrue(key_errors(legend, "Hand einrahmen  ·  Erneut suchen"))

    def test_an_ordinary_enter_may_be_translated(self):
        self.assertEqual([], key_errors("Enter a name for the clip", "Geben Sie einen Namen für den Clip ein"))


if __name__ == "__main__":
    unittest.main()
