# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A placeholder and the Latin text at its edges are laid out whole inside Arabic, and every catalogue keeps its
placeholders byte for byte.

2.2.0 (orchestrator, 11-28): ``rtl_text`` knew a ``{field}`` only without a comma, so "{count:,}" was split into a
Latin "count" and neutral punctuation, reversed to "{,:count}" in po/ar.po (22 entries; KeyError when formatted). The
validator compared only the reading-order source, which was right. Also drawn wrong: a sign or unit on a placeholder
("{count}+", "°{degrees}"), "#include" ("include#"), and the neutrals at the edges of a Latin text in brackets or
quotes ("«…-recovered»", "angelo` CLI`"). Each is fixed as a rule of ``to_visual``, never in a catalogue line.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(ROOT / "scripts/angelo"))
from angelo_agent import rtl_text, ui_text  # noqa: E402
from i18n import languages, po, validate  # noqa: E402

# Reading order -> the Latin unit a reader must see whole in the drawn line.
CASES = [
    ("إنشاء هذا الملف ({count:,} بايت) في", "{count:,}"),
    ("مضافة: +{count}", "+{count}"),
    ("محذوفة: −{count}", "−{count}"),
    ("تغيّرت: ~{count}", "~{count}"),
    ("الساق اليسرى {degrees}°", "{degrees}°"),
    ("نسبة {value}% من الهدف", "{value}%"),
    ("عبر #include.", "#include"),
    ("اللون #FFAA00 هنا", "#FFAA00"),
    ("واجهة `angelo` CLI؛ تنتظر", "`angelo` CLI"),
    ("تعرض ملف «recovered-…». صار", "«recovered-…»"),
    ("قائمة نماذج (/v1/models). تحقّق", "(/v1/models)"),
    ("مثل http://localhost:11434 (Ollama) أو", "http://localhost:11434 (Ollama)"),
    ("يعمل Nano Banana (Gemini) وSeedream بأفضل", "Nano Banana (Gemini)"),
    ("باسم «{title}» · {shared}", "«{title}» · {shared}"),
    ("واجهة \"/v1/models/\" هنا", "\"/v1/models/\""),
    ("اللون #123ABC هنا", "#123ABC"),
    ("قيمة {value: #x} هنا", "{value: #x}"),
    ("قيمة {value:{width}.{precision}f} هنا", "{value:{width}.{precision}f}"),
    ("التقرير %2$d من %1$s هنا", "%2$d"),
]


class LatinUnitTests(unittest.TestCase):
    def test_each_unit_is_drawn_whole_and_reads_back(self):
        for logical, unit in CASES:
            with self.subTest(text=logical):
                visual = rtl_text.to_visual(logical)
                self.assertIn(unit, visual)
                self.assertEqual(logical, rtl_text.to_logical(visual))

    def test_a_sign_or_unit_joins_only_a_placeholder_it_touches(self):
        """A sign belongs to the placeholder only at a word's start ("نص+{x}" keeps the sentence's "+"), a unit only
        before the word's end ("{x}%ب" is not a percentage), so the visual line reads back the same. (A sign written
        after a placeholder and before a space, "{x}- نص", reads back as "-{x} نص": the one-sided-sign case
        ``to_logical`` documents for digits.)"""
        for logical in ("نص+{x} هنا", "قيمة {x}%ب هنا", "قيمة {x} % هنا", "نص -{x}"):
            with self.subTest(text=logical):
                self.assertEqual(logical, rtl_text.to_logical(rtl_text.to_visual(logical)))

    def test_any_format_spec_is_one_unit(self):
        for spec in ("{count:,}", "{size:.1f}", "{x:>8}", "{0}", "{}", "{name!r}", "{ratio:.0%}", "{n:_d}"):
            with self.subTest(spec=spec):
                visual = rtl_text.to_visual(f"العدد {spec} هنا")
                self.assertIn(spec, visual)


class FilledLineTests(unittest.TestCase):
    """2.2.0 review MUST 1: the template kept "−{count}" and "{degrees}°" whole, but filling them laid the line out
    again and drew "3−" and "°45". A sign or unit beside the digits is bound as it is beside the field (``_classify``).
    Through ``iface_`` as the chips and the pose labels call it, with an int and a numeric string."""

    CASES = [("محذوفة: −{count}", {"count": 3}, "−3"), ("معدّلة: ~{count}", {"count": "3"}, "~3"),
             ("مضافة: +{count}", {"count": 12}, "+12"), ("الساق اليسرى {degrees}°", {"degrees": 45}, "45°"),
             ("الساق اليسرى {degrees}°", {"degrees": "45"}, "45°"), ("نسبة {value}% من الهدف", {"value": 12.5}, "12.5%"),
             ("بفارق ±{value} هنا", {"value": "0.5"}, "±0.5")]

    def test_a_filled_sign_or_unit_stays_on_its_number(self):
        for template, fields, drawn in self.CASES:
            for value in fields.values():
                with self.subTest(template=template, value=repr(value)), patch.object(
                        ui_text, "_gettext", lambda kind, message, context=None, t=template: rtl_text.to_visual(t)):
                    line = ui_text.iface_("English", **fields)
                    self.assertIn(drawn, line)
                    self.assertEqual(template.replace("{" + next(iter(fields)) + "}", str(value)), rtl_text.to_logical(line))

    def test_a_filled_path_reads_left_to_right(self):
        """A path's segments keep their order, an Arabic folder's too; a phrase with one slash keeps its own."""
        template = rtl_text.to_visual("افتح {path} الآن")
        with patch.object(ui_text, "_gettext", lambda kind, message, context=None: template):
            self.assertIn("/ﻒﻠﻣ/test/", ui_text.iface_("Open {path} now", path="/ملف/test/"))
        for phrase in ("نعم/لا", "and/or"):
            self.assertFalse(rtl_text.is_path(phrase), phrase)

    def test_a_sign_binds_at_an_ellipsis_and_the_surrounding_text_stays_in_place(self):
        template = "قبل، ~{count}… بعد"
        before, after = map(rtl_text.to_visual, ("قبل", "بعد"))
        self.assertEqual(f"{after} …~{{count}} ،{before}", rtl_text.to_visual(template))
        for count in (3, "12"):
            with self.subTest(count=count), patch.object(ui_text, "_gettext", return_value=rtl_text.to_visual(template)):
                drawn = ui_text.iface_("English", count=count)
                self.assertEqual(f"{after} …~{count} ،{before}", drawn)
                self.assertEqual(template.format(count=count), rtl_text.to_logical(drawn))

    def test_format_specs_reach_the_filled_field(self):
        for template, fields, visible in (
                ("نسخ ~{count:,}… الآن", {"count": 12345}, "~12,345"),
                ("زاوية {value:.1f}° هنا", {"value": 17.25}, "17.2°")):
            with self.subTest(template=template), patch.object(ui_text, "_gettext", return_value=rtl_text.to_visual(template)):
                drawn = ui_text.iface_("English", **fields)
                self.assertIn(visible, drawn)
                self.assertEqual(template.format(**fields), rtl_text.to_logical(drawn))


class FormatGrammarTests(unittest.TestCase):
    """2.2.0 review SHOULD 1: one tokenizer (``format_tokens``) for the layout and the validator."""

    def test_full_fields_are_one_token(self):
        for text, tokens in (("{value: #x} {value:{width}} {{no}}", ["{value: #x}", "{value:{width}}"]),
                             ("{row.name[2]!r:>8} {draft copy} {name!z}", ["{row.name[2]!r:>8}"]),
                             ("%u %(name2)s %2$d %lld %zu %% 50% done", ["%u", "%(name2)s", "%2$d", "%lld", "%zu", "%%"])):
            with self.subTest(text=text):
                self.assertEqual(tokens, validate._format_tokens().tokens(text))

    def test_braced_prose_and_percentages_are_not_protected_fields(self):
        _, spans = rtl_text.logical_for_cut("لا {draft copy} 50% done")
        self.assertEqual([], spans)

    def test_a_literal_inside_a_field_keeps_its_format_spec(self):
        visual = rtl_text.to_visual("قيمة {value: #x} و {name:-^10} هنا")
        self.assertIn("{value: #x}", visual)
        self.assertIn("{name:-^10}", visual)


class CataloguePlaceholderTests(unittest.TestCase):
    def test_the_shipped_arabic_file_keeps_every_placeholder(self):
        """po/ar.po is what the app loads: each msgstr has the msgid's placeholders, name and format spec alike."""
        broken = []
        for entry in po.read(str(ROOT / "locale/angelo/po/ar.po"))[1]:
            if entry.str and not entry.obsolete and validate.format_problem(
                    entry.id, entry.str, entry.extracted, "ar", entry.key, generated=True):
                broken.append(f"{entry.id[:50]!r}: {validate.placeholders(entry.str)}")
        self.assertEqual([], broken[:10], f"{len(broken)} entr(ies): run cli.py build-arabic after fixing rtl_text")

    def test_every_catalogue_keeps_every_placeholder(self):
        for language in languages.LANGUAGES:
            path = ROOT / "locale/angelo" / ("src" if language.rtl else "po") / f"{language.po}.po"
            broken = [entry.id[:50] for entry in po.read(str(path))[1] if entry.str and not entry.obsolete
                      and validate.placeholders(entry.id) != validate.placeholders(entry.str)]
            with self.subTest(language=language.code):
                self.assertEqual([], broken[:10])

    def test_a_reordered_format_spec_is_an_error(self):
        arabic = next(language for language in languages.LANGUAGES if language.code == "ar")
        source = po.Entry("Save {count:,} bytes")
        issues = validate.check_entry(arabic, source, po.Entry(source.id, "احفظ {,:count} بايت"))
        self.assertIn("error", [issue.severity for issue in issues])
        self.assertNotEqual(validate.placeholders("{count:,}"), validate.placeholders("{,:count}"))


if __name__ == "__main__":
    unittest.main()
