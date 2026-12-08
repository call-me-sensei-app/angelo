# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Each printf directive of a translation reads its own argument, as the msgid's type, in every Arabic catalogue.

2.2.0 review MUST 2: Arabic is stored in visual order, where a sentence's directives stand last-first, and C reads
unnumbered directives left to right: the retopology report ("%d faces, %.0f%% quads, %d irregular vertices, deviation
%.2f%%") read its int as a double, and the Tension messages swapped their two counts. The multiset check passed both.
The build numbers such directives (``catalogs.visual_text``), the validator compares arguments by position and type
(``validate.printf_problem``), and ``catalogs.printf_reads`` reads a visual line back independently of the build, so a
regeneration that drops the numbers fails here.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(ROOT / "scripts/angelo"))
from angelo_agent import format_tokens, rtl_text  # noqa: E402
from i18n import catalogs, languages, po, positional, validate, workflow  # noqa: E402

ARABIC = next(language for language in languages.LANGUAGES if language.code == "ar")
RETOPOLOGY = "Retopology: %d faces, %.0f%% quads, %d irregular vertices, deviation %.2f%% of the size"
TENSION = "Shape key has %d vertices, the mesh has %d: move Tension above modifiers that add geometry"
# The function each audited call formats through, and the formatter its body calls (``string.cc`` routes those to
# ``BLI_vsnprintf_positional``: test_native_positional_printf).
ROUTES = {"BKE_reportf": ("source/blender/blenkernel/intern/report.cc", "BLI_vsprintfN("),
          "WM_global_reportf": ("source/blender/windowmanager/intern/wm_event_system.cc", "BLI_vsprintfN("),
          "BKE_modifier_set_error": ("source/blender/blenkernel/intern/modifier.cc", "BLI_vsnprintf_positional("),
          "BLO_reportf_wrap": ("source/blender/blenloader/intern/readfile.cc", "BLI_vsnprintf_positional("),
          "format_message": ("source/blender/blenkernel/intern/mesh_remesh_voxel_estimate.cc", "BLI_sprintfN(")}
CATALOGUES = {"angelo": None, "blender": ROOT / "locale/po/ar.po"}


def _printf_entries(path):
    return [entry for entry in po.read(str(path))[1]
            if entry.str and not entry.obsolete and len(format_tokens.printf_order(entry.id)) >= 2]


class BuildTests(unittest.TestCase):
    def test_a_reordered_sentence_is_numbered_and_reads_in_order(self):
        logical = "إعادة الطوبولوجيا: %d وجه، %.0f%% رباعيات، %d نقطة غير منتظمة، انحراف %.2f%% من الحجم"
        built = catalogs.visual_text(logical)
        self.assertEqual([4, 3, 2, 1], format_tokens.printf_order(built))
        self.assertEqual([1, 2, 3, 4], catalogs.printf_reads(built))
        self.assertEqual(format_tokens.printf_arguments(RETOPOLOGY), format_tokens.printf_arguments(built))
        self.assertEqual(rtl_text.to_logical(rtl_text.to_visual(logical)), rtl_text.to_logical(
            format_tokens.number(built, [None] * 4)))   # Numbering never moves a directive.

    def test_a_line_read_in_order_anyway_stays_unnumbered(self):
        for logical in ("الإطار %d x %d", "%s: '%s' هنا"):
            with self.subTest(text=logical):
                self.assertNotIn("$", catalogs.visual_text(logical))

    def test_a_regeneration_without_numbers_is_caught(self):
        """The check reads the line back itself: a build that dropped the numbering would pass a byte comparison
        with its own output, never this one."""
        logical = "للشبكة الأصلية %d رأس وللمدخل %d: شغّل Add Rest Position"
        self.assertEqual([2, 1], catalogs.printf_reads(rtl_text.to_visual(logical)))
        self.assertEqual([1, 2], catalogs.printf_reads(catalogs.visual_text(logical)))


class ValidatorTests(unittest.TestCase):
    def test_a_reordered_type_is_an_error(self):
        source = po.Entry(RETOPOLOGY)
        swapped = "Retopologie: %.2f%% Abweichung, %d Flächen, %.0f%% Vierecke, %d unregelmäßig"
        issues = validate.check_entry(ARABIC, source, po.Entry(source.id, swapped))
        self.assertTrue(any("position or type" in issue.message for issue in issues), issues)

    def test_numbered_directives_are_accepted_in_arabic_audited_native_entries_only(self):
        """2.2.0 review (d615f87b0be) MUST 1: German "Netz %2$d, Original %1$d" passed for a native source."""
        key = ("", TENSION)
        native = po.Entry(TENSION, extracted=("src: source/blender/modifiers/intern/MOD_tension.cc",))
        arabic = "للشكل %2$d وللشبكة %1$d"
        self.assertIsNone(validate.printf_problem(TENSION, arabic, native.extracted, "ar", key, generated=True))
        self.assertIn("Arabic", validate.printf_problem(
            TENSION, "Netz %2$d, Original %1$d", native.extracted, "de", key, generated=True))
        self.assertIn("traced", validate.printf_problem(
            TENSION, arabic, native.extracted, "ar", ("", "Elsewhere %d %d"), generated=True))
        self.assertIn("traced", validate.printf_problem(
            TENSION, arabic, native.extracted, "ar", ("ctx", TENSION), generated=True))
        self.assertIn("Python", validate.printf_problem(
            TENSION, arabic, ("src: scripts/addons_core/x.py",), "ar", key, generated=True))

    def test_every_percent_is_in_the_native_formatters_grammar(self):
        """MUST 1 and 2: "% d" beside a numbered directive, and types the formatter reads as another ("%zd", "%ju",
        "%ls"), are refused here as the formatter refuses them (``positional_printf_cases.cc``)."""
        key = ("", TENSION)
        for text in ("%1$d … % d", "%1$d %2$zd", "%1$ju %2$d", "%1$ls %2$d", "%1$Lf %2$d", "%1$u %2$d", "%1$c %2$d",
                     "%1$*d %2$d", "%1$d %33$d", "%1$d %2$d%", "%1$d 50% %2$d"):
            with self.subTest(text=text):
                self.assertIsNotNone(positional.grammar_problem(text), text)
                self.assertIsNotNone(validate.printf_problem("%d %d", text, (), "ar", key, generated=True), text)
        for text in ("%2$d %1$d", "%2$.0f%% %1$-5s", "%1$+.2e %2$i", "%2$.s %01$ 4d"):
            with self.subTest(text=text):
                self.assertIsNone(positional.grammar_problem(text), text)

    def test_native_flags_precision_and_per_argument_specs(self):
        english = "% 4d | %.s | %05.1f%%"
        key = ("", RETOPOLOGY)
        text = "%3$05.1f%% | %2$.s | %01$ 4d"
        self.assertIsNone(validate.format_problem(english, text, (), "ar", key, generated=True))
        self.assertEqual(["%3$05.1f", "%%", "%2$.s", "%01$ 4d"], format_tokens.tokens(text))
        for changed in (text.replace("%2$.s", "%2$1s"), text.replace("%%", "")):
            self.assertIn("directives differ", validate.format_problem(english, changed, (), "ar", key, generated=True))
        self.assertIn("directives differ", validate.format_problem(
            "%d %04d", "%2$d %1$04d", (), "ar", key, generated=True))
        self.assertEqual([], format_tokens.tokens("50% done"))

    def test_escaped_percents_do_not_start_numbering_but_count_toward_the_limit(self):
        self.assertFalse(positional.numbered("%%1$d: %d"))
        self.assertTrue(positional.numbered("%%%1$d"))
        self.assertIsNone(positional.grammar_problem("%%" * 63 + "%1$d"))
        self.assertIn("64", positional.grammar_problem("%%" * 64 + "%1$d"))

    def test_broken_numbering_is_an_error(self):
        for text in ("%1$d und %s", "%3$d und %1$d", "%1$d und %1$s", "%0$d"):
            with self.subTest(text=text):
                self.assertIsNotNone(positional.grammar_problem(text))
                self.assertIsNotNone(validate.printf_problem(
                    "%d und %s", text, (), "ar", ("", TENSION), generated=True))


class ImportTests(unittest.TestCase):
    def test_apply_refuses_numbering_and_check_accepts_the_generated_report(self):
        source = po.Entry(TENSION, extracted=("src: source/blender/modifiers/intern/MOD_tension.cc",))
        logical = "لمفتاح الشكل %d رأس، وللشبكة %d: انقل Tension فوق المعدِّلات التي تضيف هندسة"
        numbered = format_tokens.number(logical, [1, 2])
        header = "Content-Type: text/plain; charset=UTF-8"
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            with patch.multiple(catalogs, SRC_DIR=folder / "src", PO_DIR=folder / "po"), \
                    patch.object(catalogs, "load_template", return_value=(header, [source])):
                (folder / "chunk-00.json").write_text(json.dumps([{"id": source.id, "ctxt": ""}]), encoding="utf-8")
                output = folder / "chunk-00.out.json"
                output.write_text(json.dumps([numbered]), encoding="utf-8")
                count, problems = workflow.apply(ARABIC, folder)
                self.assertEqual(0, count)
                self.assertEqual(1, len(problems), problems)
                self.assertIn("use unnumbered directives", problems[0])
                authoring = catalogs.catalog_path(ARABIC)
                self.assertEqual("", po.read(authoring)[1][0].str)

                output.write_text(json.dumps([logical]), encoding="utf-8")
                self.assertEqual((1, []), workflow.apply(ARABIC, folder))
                self.assertEqual(logical, po.read(authoring)[1][0].str)
                self.assertEqual(1, catalogs.build_arabic())
                built = po.read(catalogs.build_catalog_path(ARABIC))[1][0]
                self.assertTrue(positional.numbered(built.str))
                issues, missing, _, _ = catalogs.check_all(["ar"])["ar"]
                self.assertEqual(0, missing)
                self.assertEqual([], [issue for issue in issues if issue.severity == "error"])

                # A direct authoring edit meets the same rule as apply.
                authoring_header, entries = po.read(authoring)
                entries[0].str = numbered
                po.write(authoring, authoring_header, entries)
                issues, _, _, _ = catalogs.check_all(["ar"])["ar"]
                self.assertTrue(any("use unnumbered directives" in issue.message for issue in issues), issues)


class CatalogueTests(unittest.TestCase):
    def test_the_shipped_arabic_files_read_every_argument_in_place(self):
        """Angelo's built ``po/ar.po`` and Blender's own ``locale/po/ar.po``: every printf directive reads, in the
        sentence, the argument the msgid gives that place, as its type."""
        for path in (catalogs.build_catalog_path(ARABIC), ROOT / "locale/po/ar.po"):
            wrong = [f"{entry.id[:50]!r}: reads {catalogs.printf_reads(entry.str)}"
                     for entry in _printf_entries(path)
                     if catalogs.printf_reads(entry.str) != list(range(1, len(format_tokens.printf_order(entry.id)) + 1))
                     or format_tokens.printf_arguments(entry.str) != format_tokens.printf_arguments(entry.id)]
            with self.subTest(path=path.name):
                self.assertEqual([], wrong)

    def test_the_retopology_report_is_numbered(self):
        entry = next(entry for entry in _printf_entries(catalogs.build_catalog_path(ARABIC)) if entry.id == RETOPOLOGY)
        self.assertEqual([4, 3, 2, 1], format_tokens.printf_order(entry.str))

    def test_both_shipped_arabic_catalogues_pass_the_full_numbered_format_check(self):
        for name, path in CATALOGUES.items():
            path = path or catalogs.build_catalog_path(ARABIC)
            for entry in po.read(str(path))[1]:
                if entry.str and not entry.obsolete and positional.numbered(entry.str):
                    with self.subTest(catalogue=name, msgid=entry.id):
                        self.assertIsNone(validate.format_problem(entry.id, entry.str, entry.extracted,
                                                                  "ar", entry.key, name, generated=True))


def _numbered_keys(path):
    return {entry.key for entry in po.read(str(path))[1] if entry.str and not entry.obsolete
            and positional.numbered(entry.str)}


def _c_literal(text):
    return text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


class ConsumerTests(unittest.TestCase):
    """Only traced consumers number their directives (2.2.0 review, d615f87b0be, MUST 1)."""

    def test_the_numbered_entries_are_exactly_the_audited_ones(self):
        audited = positional.consumers()
        for name, path in CATALOGUES.items():
            with self.subTest(catalogue=name):
                self.assertEqual(audited.get(name, set()), _numbered_keys(path or catalogs.build_catalog_path(ARABIC)))

    def test_check_names_an_audited_message_the_build_no_longer_numbers(self):
        """A regeneration that leaves an audited message out of the template (2.3.0 R11: three upstream reports became
        Blender's own text) fails ``cli.py check`` itself, not only this suite."""
        stale = ("", "A report Angelo no longer ships %s %s")
        real = positional.consumers()
        with patch.object(positional, "consumers", lambda: {**real, "angelo": real.get("angelo", set()) | {stale}}):
            issues = catalogs.stale_consumers()
        self.assertEqual([stale], [i.key for i in issues if i.severity == "error"])
        self.assertEqual([], catalogs.stale_consumers())   # The shipped list and build agree.
        # Through the command itself: a build keeping one real audited entry only as "#~" (msgfmt ships nothing for
        # it; 207451e0248 counted it as numbered) makes ``check ar`` exit 1 naming it.
        import contextlib
        import io
        from i18n import cli
        audited = sorted(real.get("angelo", set()))[0]
        header, built = po.read(str(catalogs.build_catalog_path(ARABIC)))
        for entry in built:
            if entry.key == audited:
                entry.obsolete = True
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ar.po"
            po.write(str(path), header, built)
            self.assertIn(audited, {e.key for e in po.read(str(path))[1] if e.obsolete})
            out = io.StringIO()
            with patch.object(catalogs, "build_catalog_path", lambda _language: path), contextlib.redirect_stdout(out):
                status = cli.main(["check", "ar"])
            # ``check de`` never reads Arabic: a malformed build of it changes nothing there.
            path.write_text('msgid "x"\nmsgid "y"\nmsgstr ""\n', encoding="utf-8")   # No msgstr for "x".
            with self.assertRaises(ValueError):
                po.read(str(path))
            # A minimal valid German catalogue and template: the assertion is about Arabic isolation, not about the
            # shipped German catalogue's completeness (pending translations there must not decide this test).
            german, real_path = languages.BY_CODE["de"], catalogs.catalog_path
            german_path = Path(directory) / "de.po"
            po.write(str(german_path), "Content-Type: text/plain; charset=UTF-8\nLanguage: %s\n%s: %s\n"
                     % (german.po, validate.STATUS_FIELD, validate.STATUS_VALUE), [po.Entry("Hello", "Hallo", "")])
            with patch.object(catalogs, "build_catalog_path", lambda _language: path), \
                    patch.object(catalogs, "catalog_path",
                                 lambda language: german_path if language.code == "de" else real_path(language)), \
                    patch.object(catalogs, "load_template", lambda: ("", [po.Entry("Hello", "", "")])), \
                    contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(0, cli.main(["check", "de"]))
        self.assertEqual(1, status)
        self.assertIn("positional_consumers.json audits a message", out.getvalue())
        self.assertIn(repr(audited[1][:70]), out.getvalue())

    def test_no_other_language_numbers_its_directives(self):
        found = [f"{path.relative_to(ROOT)}: {key[1][:40]!r}" for folder in ("locale/po", "locale/angelo/po",
                 "locale/angelo/src") for path in sorted((ROOT / folder).glob("*.po"))
                 if path not in (ROOT / "locale/po/ar.po", catalogs.build_catalog_path(ARABIC))
                 for key in _numbered_keys(path)]   # Arabic's reading-order source (src/ar.po) never numbers either.
        self.assertEqual([], found)

    def test_each_audited_call_formats_through_the_positional_formatter(self):
        for item in json.loads(positional.CONSUMERS.read_text(encoding="utf-8")):
            with self.subTest(msgid=item["msgid"][:40]):
                source = (ROOT / item["source"]).read_text(encoding="utf-8")
                start = source.find('"' + _c_literal(item["msgid"][:30]))
                self.assertGreaterEqual(start, 0, "the message is no longer in its source file")
                before = source[:start].rsplit("\n", 8)
                self.assertTrue(re.search(r"\b%s\(" % re.escape(item["call"]), "\n".join(before[1:])),
                                f"{item['call']} no longer formats it")
                definition, formatter = ROUTES[item["call"]]
                self.assertIn(formatter, (ROOT / definition).read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
