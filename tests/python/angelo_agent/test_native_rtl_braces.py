# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Each positional brace field ("{}", "{:s}", "{0}") of an Arabic translation fills with its own argument.

2.3.0 review (B6 r6, SHOULD 6): Arabic ships in visual order, where a sentence's fields stand last-first, and
``str.format`` and fmt fill automatic "{}" fields left to right, so "collection '{}' (object '{}')" put the object's
name beside "collection". ``catalogs.visual_text`` numbered printf directives but not brace fields; "Stopped baking
because frame {} could not be written to {}" shipped swapped. An Angelo message may no longer have two or more unnamed
fields, or fields whose reading order can't be checked (``validate.unnamed_fields_problem``, every Angelo catalogue:
name them or number them; both offenders now name theirs). The build never numbers brace fields; the validator
compares each occurrence's field (``validate.brace_problem``), and ``catalogs.brace_reads`` reads a visual line back
independently of the build. The sentences below are held out: none is a catalogue entry.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(ROOT / "scripts/angelo"))
from angelo_agent import format_tokens, rtl_text  # noqa: E402
from i18n import catalogs, languages, po, validate  # noqa: E402

ARABIC = next(language for language in languages.LANGUAGES if language.code == "ar")
MOVED = "نُقل الكائن '{}' إلى المجموعة '{}'"   # "Moved object '{}' to collection '{}'"
THREE = "الملف {} يحتوي على {:d} عنصر و {!r} مفقود"


def _filled(visual, *values):
    """The sentence a person reads: the visual line formatted as the app formats it, read back in logical order."""
    return rtl_text.to_logical(visual.format(*values))


class BuildTests(unittest.TestCase):
    def test_unnamed_fields_swap_in_a_visual_line(self):
        """The defect the rule prevents: drawn last-first, two "{}" fill left to right with each other's value."""
        visual = rtl_text.to_visual(MOVED)
        self.assertEqual([1, 0], catalogs.brace_reads(visual))
        self.assertIn("الكائن 'Props'", _filled(visual, "Cube", "Props"))   # The object beside "collection".

    def test_named_and_numbered_fields_read_in_place(self):
        named = catalogs.visual_text("نُقل الكائن '{name}' إلى المجموعة '{target}'")
        sentence = rtl_text.to_logical(named.format(name="Cube", target="Props"))
        self.assertIn("الكائن 'Cube'", sentence)
        self.assertIn("المجموعة 'Props'", sentence)
        numbered = catalogs.visual_text("نُقل الكائن '{0}' إلى المجموعة '{1:s}'")
        self.assertEqual([0, 1], catalogs.brace_reads(numbered))
        self.assertIn("الكائن 'Cube'", _filled(numbered, "Cube", "Props"))

    def test_the_build_never_numbers_brace_fields(self):
        for logical in (MOVED, THREE, "مبني على {:s} {:s}", "حُذف {count} عنصر من '{}'"):
            with self.subTest(text=logical):
                built = catalogs.visual_text(logical)
                order = format_tokens.brace_order(built) or []
                self.assertEqual(format_tokens.number_braces(built, [None] * len(order)), built)

    def test_the_readback_is_independent_of_the_build(self):
        swapped = rtl_text.to_visual("القيمة {1} قبل {0}")   # Numbered by its author: read by number.
        self.assertEqual([1, 0], catalogs.brace_reads(swapped))


class ValidatorTests(unittest.TestCase):
    def test_two_unnamed_fields_are_an_error_in_every_language(self):
        german = next(language for language in languages.LANGUAGES if language.code == "de")
        for english in ("Moved '{}' to '{}'", "Based on {:s} {:s}", "{!r} and {:d}"):
            with self.subTest(english=english):
                for language in (german, ARABIC):
                    issues = validate.check_entry(language, po.Entry(english), po.Entry(english, english))
                    self.assertTrue(any("unnamed {} fields" in issue.message for issue in issues), issues)
        for english in ("Moved '{name}' to '{target}'", "Moved '{0}' to '{1}'", "Moved '{}' to {target}", "{} items"):
            with self.subTest(english=english):
                self.assertIsNone(validate.unnamed_fields_problem(english))

    def test_fields_whose_order_cant_be_checked_are_refused(self):   # Review r1 MUST 1.
        for english in ("Value {:{}} here {}", "Width {:{}}", "{} and {0}", "Value {value:ا>{}}"):   # r2: RTL fill.
            with self.subTest(english=english):
                self.assertIn("name them", validate.unnamed_fields_problem(english))

    def test_numbered_fields_only_where_the_english_numbers_them(self):
        self.assertIn("write them as the English does",
                      validate.format_problem("Moved object '{name}' after {}", "{0} ... {name}"))
        self.assertIsNone(validate.format_problem("Moved {0} to {1}", "{1} ... {0}"))

    def test_each_occurrence_keeps_its_own_spec(self):   # Review r1 MUST 2: a repeated argument counts each time.
        english = "{0:d} {0:x} {1:b} {1:x}"
        self.assertIn("format an argument differently", validate.format_problem(english, "{0:b} {0:x} {1:d} {1:x}"))
        self.assertIsNone(validate.format_problem(english, "{1:b} {0:x} {1:x} {0:d}"))
        self.assertIn("format an argument differently", validate.format_problem("{0:d} at {1}", "{0} at {1:d}"))

    def test_arguments_must_match(self):
        self.assertIn("read different arguments", validate.format_problem("{0} {1}", "{0} {0}"))
        self.assertIn("mix automatic and numbered", validate.format_problem("{0} {1}", "{} {0}"))


def misread(entries, name, sentence=None):
    """The entries of a shipped Arabic catalogue (``name``: "angelo" or "blender") whose built brace fields read
    other arguments than the sentence gives them, or format them otherwise. Angelo's sentence order is its
    reading-order source's (``sentence``: key -> order, from src/ar.po: a numbered translation may put the arguments
    in another order than the msgid, review r4); Blender's catalogue has no source: the msgid's."""
    wrong = []
    for entry in entries:
        if not entry.str or entry.obsolete or not format_tokens.brace_order(entry.id):
            continue
        order = ((sentence or {}).get(entry.key) if name == "angelo" else None) or format_tokens.brace_order(entry.id)
        problem = validate.format_problem(entry.id, entry.str, entry.extracted, "ar", entry.key, name, generated=True)
        if catalogs.brace_reads(entry.str) != order or problem:
            wrong.append(f"{entry.id[:50]!r}: reads {catalogs.brace_reads(entry.str)} {problem or ''}")
    return wrong


class CatalogueTests(unittest.TestCase):
    def test_the_shipped_arabic_files_read_every_brace_field_in_place(self):
        """Angelo's built ``po/ar.po`` and Blender's own ``locale/po/ar.po``: every positional brace field reads, in
        the sentence, the argument the msgid gives that place, formatted as the msgid formats it."""
        sentence = {entry.key: format_tokens.brace_order(entry.str)
                    for entry in po.read(str(catalogs.catalog_path(ARABIC)))[1] if entry.str and not entry.obsolete}
        checked = 0
        for path, name in ((catalogs.build_catalog_path(ARABIC), "angelo"), (ROOT / "locale/po/ar.po", "blender")):
            entries = po.read(str(path))[1]
            checked += sum(1 for entry in entries   # Only the entries misread() examines.
                           if entry.str and not entry.obsolete and format_tokens.brace_order(entry.id))
            with self.subTest(catalogue=name):
                self.assertEqual([], misread(entries, name, sentence))
        self.assertGreater(checked, 0)

    def test_a_numbered_translation_reordering_its_arguments_reads_them_from_the_source(self):   # Review r4 MUST 2.
        """``Moved {0} to {1}`` translated ``إلى {1} نُقل {0}`` reads [1, 0] in reading order; built and read back
        through the shipped catalogue's own comparison it passes against its source, and would fail against the
        msgid's order (review r5 NIT)."""
        logical = "إلى {1} نُقل {0}"
        built = po.Entry("Moved {0} to {1}", catalogs.visual_text(logical), "")
        sentence = {built.key: format_tokens.brace_order(logical)}
        self.assertEqual([], misread([built], "angelo", sentence))
        self.assertTrue(misread([built], "angelo", {}))   # The msgid's order: [0, 1], which the sentence is not.

    def test_no_angelo_message_has_two_unnamed_fields(self):
        """Angelo's template: its own messages and the Blender ones it carries or edits. Blender's own catalogues keep
        upstream's msgids (renaming their fields would drop every existing translation); their right-to-left ones are
        checked where Angelo ships them (``test_the_shipped_arabic_files_read_every_brace_field_in_place``)."""
        found = sorted(entry.id[:60] for entry in po.read(str(ROOT / "locale/angelo/angelo.pot"))[1]
                       if not entry.obsolete and validate.unnamed_fields_problem(entry.id))
        self.assertEqual([], found)

    def test_no_other_language_numbers_automatic_fields(self):
        found = []
        for folder in ("locale/angelo/po", "locale/angelo/src"):
            for path in sorted((ROOT / folder).glob("*.po")):   # The built Arabic too: the build never numbers them.
                for entry in po.read(str(path))[1]:
                    if entry.str and not entry.obsolete and validate.brace_problem(entry.id, entry.str):
                        found.append(f"{path.relative_to(ROOT)}: {entry.id[:40]!r}")
        self.assertEqual([], found)


if __name__ == "__main__":
    unittest.main()
