# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""``qa_look`` changes the interface language/scale and puts back exactly the look the run started in.

Without Blender: a plain object stands in for ``Preferences.view``.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import unittest
from types import SimpleNamespace

import qa_look


def german_view():
    return SimpleNamespace(language="de_DE", use_translate_interface=True, use_translate_tooltips=True,
                           use_translate_reports=True, ui_scale=1.0)


class LookTests(unittest.TestCase):
    def test_restore_returns_to_the_variant_language_not_to_english(self):
        view = german_view()
        token = qa_look.apply(language="en_US", view=view)
        self.assertEqual(("en_US", False), (view.language, view.use_translate_interface))
        qa_look.restore(token)
        self.assertEqual(("de_DE", True), (view.language, view.use_translate_interface))

    def test_scale_alone_keeps_the_language(self):
        view = german_view()
        with qa_look.look(scale=2.0, view=view):
            self.assertEqual(("de_DE", True, 2.0), (view.language, view.use_translate_interface, view.ui_scale))
        self.assertEqual(1.0, view.ui_scale)

    def test_another_language_turns_translation_on_and_is_undone(self):
        view = SimpleNamespace(language="en_US", use_translate_interface=False, use_translate_tooltips=False,
                               use_translate_reports=False, ui_scale=1.0)
        with qa_look.look(language="ar_EG", view=view):
            self.assertEqual(("ar_EG", True), (view.language, view.use_translate_interface))
        self.assertEqual(("en_US", False, False), (view.language, view.use_translate_interface,
                                                   view.use_translate_tooltips))

    def test_restored_even_when_the_block_fails(self):
        view = german_view()
        with self.assertRaises(RuntimeError):
            with qa_look.look(language="ja_JP", scale=4.0, view=view):
                raise RuntimeError("step failed")
        self.assertEqual(("de_DE", 1.0), (view.language, view.ui_scale))


if __name__ == "__main__":
    unittest.main()
