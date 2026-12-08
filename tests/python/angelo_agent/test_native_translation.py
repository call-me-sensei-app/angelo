# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Angelo's interface is translatable in 21 languages, and stays that way.

Dependency-free (no ``bpy``). Pins: no user-facing string bypasses Blender's
translation system (scanner over the UI modules, chat notices everywhere);
every marked message is in ``locale/angelo/angelo.pot``; the 20 catalogues are
complete and keep placeholders, shortcuts and product names; Arabic ships in
Blender's shaped visual order; the runtime and build plumbing (second text
domain) is wired; and no translated byte can reach a model.

The refresh procedure after strings move is in ``locale/angelo/README.md``.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import re
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/angelo"))
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from i18n import catalogs, languages, po, pseudo, release_labels, scan, sources, validate  # noqa: E402
from angelo_agent import detail_keys, review_text, rtl_text, ui_text  # noqa: E402

ADDON = sources.ADDON


def module_paths():
    return sorted(ADDON.glob("*.py"))


class BypassScannerTests(unittest.TestCase):
    def test_ui_modules_have_no_untranslatable_string(self):
        for path in module_paths():
            if path.stem not in sources.UI_MODULES:
                continue
            with self.subTest(module=path.name):
                findings, _ = scan.scan(path.read_text(encoding="utf-8"), path.name)
                self.assertEqual([], findings, "Wrap with n_/iface_/tip_/rpt_/plural_/notice, or add `# i18n: reason`")

    def test_every_module_keeps_chat_notices_translatable(self):
        for path in module_paths():
            with self.subTest(module=path.name):
                findings, _ = scan.scan(path.read_text(encoding="utf-8"), path.name, net=False)
                self.assertEqual([], findings)

    def test_startup_scripts_have_no_untranslatable_string(self):
        for relative in sources.STARTUP_FILES:
            with self.subTest(file=relative):
                findings, _ = scan.scan((ROOT / relative).read_text(encoding="utf-8"), relative)
                self.assertEqual([], findings)

    def test_exemptions_state_a_reason(self):
        for path in module_paths():
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if "# i18n:" in line:
                    self.assertTrue(scan.EXEMPT.search(line), f"{path.name}:{number} needs a reason after '# i18n:'")

    def test_ui_looking_modules_are_classified(self):
        indicators = ("blf.", "layout.", "bl_label", ".report(", "iface_(", "n_(", "tip_(", "rpt_(")
        for path in module_paths():
            source = path.read_text(encoding="utf-8")
            if any(token in source for token in indicators):
                with self.subTest(module=path.name):
                    self.assertTrue(path.stem in sources.UI_MODULES or path.stem in sources.NON_UI_MODULES
                                    or path.stem in MODEL_SIDE_UI_USERS,
                                    f"classify {path.name} in scripts/angelo/i18n/sources.py (UI_MODULES or NON_UI_MODULES)")

    def test_marked_strings_are_single_literals(self):
        for path in module_paths():
            with self.subTest(module=path.name):
                findings, _ = scan.scan(path.read_text(encoding="utf-8"), path.name, net=False)
                self.assertEqual([], [f for f in findings if f.kind == "fragment"])

    def test_scanner_recognises_the_bypasses_it_exists_for(self):
        cases = {
            "text('Accept', 1, 2)": "bare",
            "layout.label(text=f'Connected to {name}')": "built",
            "self.report({'INFO'}, 'Placed ' + str(n) + ' objects')": "built",
            "x = iface_('A' + 'B')": "fragment",
            "emit('message', {'role': 'system', 'text': 'Document changed.'})": "notice",
            "layout.label(text=name + ' · ' + kind)": "data",
            "layout.operator('a.b', text=iface_('Accept'))": "double",
            "layout.operator('a.b', text=n_('Use'))": "context",
            "layout.operator('a.b', text=label)": "context",
        }
        for source, kind in cases.items():
            with self.subTest(source=source):
                findings, _ = scan.scan(source, "case.py")
                self.assertIn(kind, {finding.kind for finding in findings})

    def test_scanner_accepts_the_correct_spellings(self):
        for source in ("text(iface_('Accept'), 1, 2)", "layout.label(text='Done')", "class A:\n bl_label = 'Run'",
                       "emit('message', {'role': 'system', **notice('Document changed.')})",
                       "raise ValueError('internal wording')", "text(f'{n} items', 1, 2)  # i18n: demo",
                       "layout.label(text=name + ' · ' + kind, translate=False)",
                       "layout.operator('a.b', text=iface_('Accept'), translate=False)",
                       "layout.operator('a.b', text='Save' if new else 'Continue')",
                       "layout.operator('a.b', text=name, translate=False)"):
            with self.subTest(source=source):
                self.assertEqual([], scan.scan(source, "case.py")[0])

    def test_file_text_is_a_wrapper_every_tool_reads(self):
        """``ui_text.file_text`` translates text that leaves the interface (a file's name or contents). A literal it
        marks must reach the template from any module, UI ones too (Blender's extractor does not know the name), or
        it ships in English without a failing test."""
        _, marked = scan.scan("name = file_text('Your previous Angelo', 'Angelo')", "case.py", net=False)
        self.assertEqual([(msgid, kind) for msgid, _, kind in marked], [("Your previous Angelo", "file_text")])
        self.assertIn("fragment", {f.kind for f in scan.scan("x = file_text('A' + 'B')", "case.py")[0]})
        self.assertEqual(scan.explicit_contexts("file_text('Keys', 'Angelo')"), {(1, "Keys"): "Angelo"})
        self.assertEqual(scan.angelo_only_messages("file_text('Keys', 'Angelo')\nfile_text(NAME)\nfile_text('Note')"),
                         [("Angelo", "Keys"), ("", "Note")])
        extractor = (ROOT / "scripts/angelo/i18n/extract_pot.py").read_text(encoding="utf-8")
        for needed in ("scan.angelo_only_messages(source)", "scan.explicit_contexts(source)"):
            self.assertIn(needed, extractor)


# Modules that mention UI helpers only to build notices or model-side text; the scanner still checks their notices.
MODEL_SIDE_UI_USERS = {"controller", "controller_external", "external_agent", "providers", "codex_plan", "plan_runaway", "voice", "sessions", "cli_runtime", "external_host",
                       "snapshot_service", "external_requests", "change_feed", "turn_context", "files", "memory_projects",
                       "references", "routing", "generative", "chat_changes", "session_validation", "credential_manager_windows",
                       "studio_generation", "studio_http", "studio_state", "studio_enhance", "fal_models", "fal_queue",
                       "fal_video", "video_resume", "fal_3d", "fal_image", "byteplus_models", "byteplus_video"}


class TemplateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.header, cls.template = po.read(str(sources.POT))
        cls.keys = {entry.key for entry in cls.template}
        cls.ids = {entry.id for entry in cls.template}

    def test_every_marked_message_is_in_the_template(self):
        missing = []
        for path in module_paths():
            _, marked = scan.scan(path.read_text(encoding="utf-8"), path.name, net=False)
            missing += [f"{path.name}:{line} {msgid!r}" for msgid, line, _ in marked if msgid not in self.ids]
        self.assertEqual([], missing, "Regenerate the template: scripts/angelo/i18n/extract_pot.py (see locale/angelo/README.md)")

    def test_text_angelo_adds_to_blenders_own_scripts_is_in_the_template(self):
        """Blender's UI scripts that Angelo edits (``sources.SHARED_PYTHON_FILES``: Help menu, splash, About,
        Preferences) keep Blender's catalogues for Blender's text; what those catalogues do not know is Angelo's
        and must be extracted, or it shows in English in every language (the extractor keeps the same set)."""
        known = set()
        for name in ("zh_HANS", "ja"):  # The two most complete Blender catalogues, as the extractor uses.
            known.update(entry.id for entry in po.read(str(ROOT / "locale/po" / f"{name}.po"))[1])
        wrappers = {"iface_", "tip_", "rpt_", "pgettext_iface", "pgettext_tip", "pgettext_rpt"}
        missing = []
        for relative in sources.SHARED_PYTHON_FILES:
            for node in ast.walk(ast.parse((ROOT / relative).read_text(encoding="utf-8"))):
                if not isinstance(node, ast.Call):
                    continue
                name = scan.function_name(node)
                texts = [node.args[0]] if name in wrappers and node.args else []
                texts += [kw.value for kw in node.keywords if kw.arg == "text" and name in scan.LAYOUT_CALLS]
                for value in texts:
                    message = value.value if isinstance(value, ast.Constant) and isinstance(value.value, str) else None
                    if (message and scan.human(message, single_word_ok=True) and message not in known
                            and message not in self.ids):
                        missing.append(f"{relative}:{node.lineno} {message!r}")
        self.assertEqual([], missing, "Regenerate the template: scripts/angelo/i18n/extract_pot.py (see locale/angelo/README.md)")

    def test_every_extra_message_is_in_the_template_and_still_in_its_source(self):
        """``sources.EXTRA_MSGIDS`` lists text the extractor cannot see (Angelo's C++ RNA items, the glTF importer,
        release notes). Each must be in the template, or it shows in English in every language, and each C++ entry
        must still be in the file it names, or the list goes stale: it kept "Generative AI" after rna_screen.cc
        called that editor Media Studio (9c0ccbebdb9). Lines only an undated release has join the template in its
        release commit (doc/angelo/localization.rst)."""
        import json
        releases = json.loads((ROOT / "scripts/addons_core/angelo_agent/assets/release_notes.json")
                              .read_text(encoding="utf-8"))["releases"]
        lines = {True: set(), False: set()}
        for release in releases:
            lines[release["date"] is None].update(
                [release["summary"], *release["highlights"]] +
                [text for section in release["sections"] for text in (section["heading"], *section["items"])])
        unreleased = lines[True] - lines[False]
        missing = [f"{origin}: {msgid!r}" for ctxt, msgid, origin in sources.EXTRA_MSGIDS
                   if (ctxt, msgid) not in self.keys and msgid not in unreleased]
        self.assertEqual([], missing, "Regenerate the template: scripts/angelo/i18n/extract_pot.py")
        stale = []
        for ctxt, msgid, origin in sources.EXTRA_MSGIDS:
            if origin.startswith("source/"):
                code = re.sub(r'"\s*\n\s*"', "", (ROOT / origin).read_text(encoding="utf-8"))
                if '"%s"' % msgid.replace('"', '\\"') not in code:
                    stale.append(f"{origin}: {msgid!r}")
        self.assertEqual([], stale, "sources.EXTRA_MSGIDS names text its file no longer has")

    def test_plural_families_cover_every_category(self):
        for entry in self.template:
            if entry.ctxt == "plural:one":
                other = [e for e in self.template if e.ctxt == "plural:other"]
                self.assertTrue(other, "a plural_ family needs its other form")
        categories = {e.ctxt for e in self.template if e.ctxt.startswith("plural:")}
        if categories:
            self.assertGreaterEqual(categories, {"plural:one", "plural:other", "plural:few", "plural:many"})

    def test_every_plural_call_names_its_forms_as_literals(self):
        """The extractor makes a counted family's plural:<category> entries only from literal forms, and plural_
        looks up only those, so a family passed through variables shows in English in every language."""
        found = []
        for path in sorted(sources.ADDON.glob("*.py")) + [sources.ROOT / name for name in sources.STARTUP_FILES]:
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                name = getattr(node, "func", None)
                name = getattr(name, "id", getattr(name, "attr", None)) if name is not None else None
                if name == "plural_" and not (len(node.args) >= 3 and all(
                        isinstance(arg, ast.Constant) and isinstance(arg.value, str) for arg in node.args[1:3])):
                    found.append(f"{path.name}:{node.lineno}")
        self.assertEqual([], found, "plural_(count, \"{count} thing\", \"{count} things\") with literal forms")

    def test_counted_words_use_plural_forms(self):
        """A count written as "3 layer(s)" has no correct translation: German showed "1 Decal(s) ... gebacken" (UI/UX audit DC-1,
        2026-11-27), and Arabic, Russian and Polish change the noun itself with the number. A counted noun is a
        ``plural_`` family (localization.rst), never a "(s)" or "(es)" suffix."""
        suffixed = re.compile(r"[A-Za-z]\((?:s|es)\)")
        release_notes = [f"src: {release_labels.NOTES}"]
        found = set()
        for entry in self.template:
            # Release notes can quote old UI wording. Keep checking it if any live source uses the same key.
            text = re.sub(r"“[^”]*”", " ", entry.id) if entry.extracted == release_notes else entry.id
            if suffixed.search(text):
                found.add(entry.id)
        self.assertEqual([], sorted(found), "plural_(count, \"{count} layer\", \"{count} layers\")")

    def test_each_message_is_in_the_template_once(self):
        self.assertEqual(len(self.template), len(self.keys), "one entry per (context, message)")

    def test_template_has_no_padded_fragments(self):
        """A message is a whole sentence or label, never a piece padded to be joined to another. The one end a
        message may have is the line break its C or C++ literal has: the catalogue is looked up with the literal
        as written, and upstream ends some reports and its graphics-card dialog line that way ("Graphics card:" and
        a line break; translated here because Blender's catalogues hold none of them:
        ``test_native_translation_cpp_text``)."""
        for entry in self.template:
            origins = [line[len("src: "):] for line in entry.extracted if line.startswith("src: ")]
            from_c = bool(origins) and all(origin.startswith("source/") and origin.endswith((".cc", ".c", ".hh", ".h"))
                                           for origin in origins)
            text = entry.id[:-1] if from_c and entry.id.endswith("\n") else entry.id
            self.assertEqual(text.strip(), text, entry.id)


class CatalogueTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.results = catalogs.check_all()

    def test_all_twenty_languages_exist_and_english_is_the_source(self):
        self.assertEqual(20, len(languages.LANGUAGES))
        self.assertEqual({"ar", "de", "es", "fr", "hi", "id", "it", "ja", "ko", "nl", "pl", "pt", "pt-BR", "ru", "sv", "th",
                          "tr", "vi", "zh", "zh-TW"}, {language.code for language in languages.LANGUAGES})

    def test_each_catalogue_is_complete_and_valid(self):
        for code, (issues, missing, translated, required) in self.results.items():
            with self.subTest(language=code):
                errors = [issue for issue in issues if issue.severity == "error"]
                self.assertEqual([], errors[:10])
                self.assertEqual(translated, required)

    def test_no_catalogue_file_holds_a_message_twice(self):
        """GNU msgfmt refuses a catalogue with two entries for one (context, message), a retired ``#~`` one included:
        every catalogue held "Camera" and "Rotation" twice after an entry merge kept the base's retired copy beside
        a lane's new one (release/v2.1.0, 2026-11-20). Each file here, the template and the Arabic source too."""
        import collections
        files = sorted((ROOT / "locale/angelo").rglob("*.po")) + [ROOT / "locale/angelo/angelo.pot"]
        found = []
        for path in files:
            _, entries = po.read(str(path))
            counts = collections.Counter(entry.key for entry in entries)
            found += [f"{path.relative_to(ROOT)}: {key}" for key, n in counts.items() if n > 1]
        self.assertEqual([], found[:10])

    def test_the_check_refuses_a_message_held_twice(self):
        german = languages.BY_CODE["de"]
        header = f"Content-Type: text/plain; charset=UTF-8\nLanguage: {german.po}\n{validate.STATUS_FIELD}: {validate.STATUS_VALUE}\n"
        template = [po.Entry("Camera", "", "")]
        active, retired = po.Entry("Camera", "Kamera", ""), po.Entry("Camera", "Kamera", "", obsolete=True)

        def duplicates(entries):
            issues, _ = validate.check_catalog(german, header, entries, template)
            return [i for i in issues if i.severity == "error" and "twice" in i.message]
        self.assertEqual([], duplicates([active]))
        self.assertTrue(duplicates([active, retired]))
        self.assertTrue(duplicates([active, po.Entry("Camera", "Kamera", "")]))
        self.assertEqual([], duplicates([active, po.Entry("Camera", "Kamera", "Angelo", obsolete=True)]))

    def test_catalogues_are_marked_machine_produced_pending_review(self):
        for language in languages.LANGUAGES:
            header, _ = po.read(str(catalogs.catalog_path(language)))
            self.assertTrue(validate.status_ok(po.header_fields(header).get(validate.STATUS_FIELD, "")), language.code)

    def test_review_status_is_machine_produced_or_a_named_sign_off(self):
        self.assertTrue(validate.status_ok(validate.STATUS_VALUE))
        self.assertTrue(validate.status_ok("reviewed by Aiko Tanaka on 2026-11-02"))
        for value in ("", "reviewed", "done", "machine-produced", "reviewed by  on 2026-11-02"):
            self.assertFalse(validate.status_ok(value), value)

    def test_a_line_break_at_either_end_matches_the_source(self):
        """msgfmt -c refuses an entry whose msgstr starts or ends with a line break its msgid does not (or the
        reverse), which stops the build's catalogue compile; counting breaks alone missed one moved to the end (the
        zh catalogues of the Bake Maps progress operator, 2026-10-31)."""
        chinese = languages.BY_CODE["zh"]
        source = po.Entry("First line.\nSecond line, ending here.", "", "")

        def errors(text):
            return [i.message for i in validate.check_entry(chinese, source, po.Entry(source.id, text, ""))
                    if i.severity == "error"]
        self.assertEqual([], errors("第一行。\n第二行，到此结束。"))
        self.assertTrue(errors("第一行。第二行，到此结束。\n"))
        self.assertTrue(errors("\n第一行。第二行，到此结束。"))
        ending = po.Entry("A full sentence.\n", "", "")
        self.assertTrue([i for i in validate.check_entry(chinese, ending, po.Entry(ending.id, "一个完整的句子。", ""))
                         if i.severity == "error"])

    def test_every_catalogue_starts_and_ends_each_entry_as_its_source_does(self):
        for path in sorted((ROOT / "locale/angelo").glob("*/*.po")):   # po/ catalogues and src/ar.po
            _header, entries = po.read(path)
            for entry in entries:
                if entry.str and not entry.obsolete:
                    with self.subTest(catalogue=path.name, message=entry.id[:60]):
                        self.assertEqual((entry.id.startswith("\n"), entry.id.endswith("\n")),
                                         (entry.str.startswith("\n"), entry.str.endswith("\n")))

    def test_positional_templates_from_blenders_scripts_are_checked_like_named_ones(self):
        # Blender's own UI scripts format with positional fields ("Version: {:s} {:s}" in About). An Angelo message
        # numbers them (two automatic fields are refused as authoring: unnamed_fields_problem), and the format
        # comparison still reads Blender's legacy automatic template as it reads named fields.
        japanese, source = languages.BY_CODE["ja"], po.Entry("Version: {0:s} {1:s}", "", "")

        def errors(text):
            return [i.message for i in validate.check_entry(japanese, source, po.Entry(source.id, text, ""))
                    if i.severity == "error"]
        self.assertEqual([], errors("バージョン: {0:s} {1:s}"))
        self.assertEqual([], errors("{1:s} のバージョン {0:s}"))   # Numbered: a translation may reorder them.
        self.assertTrue(errors("バージョン: {0:s}"))
        self.assertTrue(errors("バージョン: {0:s} {name}"))
        legacy = "Version: {:s} {:s}"
        self.assertTrue(validate.unnamed_fields_problem(legacy))
        self.assertIsNone(validate.format_problem(legacy, "バージョン: {:s} {:s}"))
        self.assertTrue(validate.format_problem(legacy, "バージョン: {:s}"))
        self.assertTrue(validate.format_problem(legacy, "バージョン: {:s} {name}"))
        positional, named = validate.format_arguments("{0} {1:d} {name}")
        self.assertEqual((2, ["name"]), (len(positional), list(named)))
        self.assertEqual("0 0 0", "{0} {1:d} {name}".format(*positional, **named))   # Each stand-in reads 0.
        _, typed = validate.format_arguments("{product:s} {name:>4.2s} {row.name:s} {items[0]:d} {items[key]:s}")
        self.assertEqual("       0 ", "{product:s} {name:>4.2s} {row.name:s} {items[0]:d} {items[key]:s}".format(**typed))

    def test_fields_the_layout_reads_as_prose_are_compared_on_both_sides(self):   # Brace review r3 MUST 2.
        """``str.format`` reads "{0:ا>5}" (a right-to-left fill) and "{0:ا>{1}}" as fields, which the layout tokenizer
        leaves as prose: a translation can't drop, add or nest one, and the source can't hide a mix behind one."""
        problem = validate.format_problem
        self.assertTrue(problem("Value {0:ا>5} again {0}", "القيمة {0}"))            # The padded field vanished.
        self.assertTrue(problem("Width {1}, value {0}", "Breite {0:ا>{1}}, Wert {0}"))   # A width became padding.
        self.assertIsNone(problem("Width {1}, value {0}", "Wert {0}, Breite {1}"))
        self.assertIsNone(problem("{name} has {count:,}", "{count:,} pour {name}"))
        self.assertTrue(validate.unnamed_fields_problem("Value {0:ا>5} then {}"))     # A hidden explicit index.
        self.assertTrue(validate.unnamed_fields_problem("Value {value:ا>5}"))         # A spec the layout splits.
        self.assertIsNone(validate.unnamed_fields_problem("Value {value:>5} at {frame}"))
        self.assertIsNone(problem("100% done", "100% fertig"))                       # Not a format: not compared.
        # Review r4: a printf message's translation may hold literal braces; only a brace template is read that way.
        self.assertIsNone(problem("BASE serialization failed (%s)", "La sérialisation BASE a échoué {%s}"))
        self.assertTrue(validate.unnamed_fields_problem("Value {+-} and {name}"))   # A field the layout reverses.
        self.assertTrue(validate.unnamed_fields_problem("Value {name:>5\n}"))      # A line break in a spec.
        french = languages.BY_CODE["fr"]
        nested = po.Entry("Value {value!s:.{precision}s}", "", "")   # Valid: a named nested precision.
        self.assertEqual([], [i.message for i in validate.check_entry(
            french, nested, po.Entry(nested.id, "Valeur {value!s:.{precision}s}", "")) if i.severity == "error"])
        typed = po.Entry("Value {value!s:.{precision:d}s}", "", "")   # Review r5: a formatted nested precision.
        self.assertEqual([], [i.message for i in validate.check_entry(
            french, typed, po.Entry(typed.id, "Valeur {value!s:.{precision:d}s}", "")) if i.severity == "error"])
        self.assertTrue(validate.unnamed_fields_problem("Value {+-}"))   # Review r5: a lone punctuation field.
        self.assertIsNone(problem("Could not open {%s}", "Impossible d’ouvrir « %s »"))   # printf braces: prose.
        printf_braces = po.Entry("Could not open {%s}", "", "")   # Review r6: kept braces pass the whole check.
        self.assertEqual([], [i.message for i in validate.check_entry(
            french, printf_braces, po.Entry(printf_braces.id, "Impossible d’ouvrir { %s }", "")) if i.severity == "error"])
        self.assertTrue(validate.unnamed_fields_problem("Value {part-id}"))   # A key no plain name.
        stray = po.Entry("Count {count}}", "", "")   # Urdu review r5: a template the formatter refuses still says so.
        self.assertTrue([i.message for i in validate.check_entry(
            french, stray, po.Entry(stray.id, "Total {count}}", "")) if "does not format" in i.message])
        percent = po.Entry("Count {count}} %%", "", "")   # Brace review r9: a literal %% makes no printf message.
        self.assertTrue([i.message for i in validate.check_entry(
            french, percent, po.Entry(percent.id, "Total {count}} %%", "")) if "does not format" in i.message])
        self.assertIsNone(validate.unnamed_fields_problem("Could not open {read-only}: %s"))   # printf braces: prose.

    def test_thai_word_breaks_sit_between_words_only(self):
        self.assertIsNone(validate.break_problem("ทำริก\u200bและ\u200bจัดท่า\u200bตัวละคร"))
        for text in ("\u200bตัวละคร", "ตัวละคร\u200b", "ตัว \u200bละคร", "เ\u200bปิด", "ต\u200b\u0e31ว", "Angelo\u200bApp"):
            self.assertIsNotNone(validate.break_problem(text), text)
        self.assertEqual(validate.width("ทำริกและ", "th"), validate.width("ทำริก\u200bและ", "th"))

    def test_chinese_and_japanese_word_marks_sit_between_cjk_characters_only(self):
        # A + menu tile breaks a marked Chinese or Japanese title only at its marks (text_layout.two_lines).
        for text in ("ライブ\u200bブラウザー\u200bプレビュー", "游戏\u200b引擎\u200b实时\u200b链接", "遊戲\u200b引擎"):
            self.assertIsNone(validate.break_problem(text), text)
        for text in ("\u200bライブ", "ライブ\u200b", "ライブ \u200bリンク", "AI\u200bレンダー", "ブラウザ\u200bー",
                     "動画\u200b。", "「\u200b動画」", "ショ\u200bット"):
            self.assertIsNotNone(validate.break_problem(text), text)

    def test_no_catalogue_entry_is_fuzzy(self):
        for language in languages.LANGUAGES:
            _, entries = po.read(str(catalogs.catalog_path(language)))
            self.assertEqual([], [e.id for e in entries if "fuzzy" in e.flags], language.code)

    def test_blenders_loader_can_read_every_catalogue(self):
        # The in-tree msgfmt (and so the .mo) needs UTF-8, an empty-msgid header and non-empty msgstr entries.
        for language in languages.LANGUAGES:
            path = catalogs.build_catalog_path(language)
            text = path.read_text(encoding="utf-8")
            self.assertTrue(text.startswith('msgid ""\nmsgstr ""'), language.code)
            self.assertIn("charset=UTF-8", text, language.code)

    def test_every_language_translates_every_plural_category_it_needs(self):
        _, template = po.read(str(sources.POT))
        for language in languages.LANGUAGES:
            _, entries = po.read(str(catalogs.catalog_path(language)))
            done = {e.key for e in entries if e.str.strip()}
            for entry in template:
                if entry.ctxt.startswith("plural:") and entry.ctxt[7:] in language.plurals:
                    self.assertIn(entry.key, done, (language.code, entry.ctxt, entry.id))


class ArabicTests(unittest.TestCase):
    def test_build_file_is_the_shaped_visual_form_of_the_source(self):
        _, source = po.read(str(catalogs.catalog_path(languages.BY_CODE["ar"])))
        _, built = po.read(str(catalogs.build_catalog_path(languages.BY_CODE["ar"])))
        shipped = {e.key: e.str for e in built}
        for entry in source:
            if entry.str and not entry.obsolete:
                self.assertEqual(catalogs.visual_text(entry.str), shipped.get(entry.key), entry.id)

    def test_a_file_extension_never_shows_its_dot_on_the_wrong_side(self):
        """A bare leading dot (".blend" after a space, a bracket that holds Arabic, or "و") is drawn "blend." by the
        visual build; the source writes «.blend» (localization.rst). Every source entry, and check_entry refuses one
        (review tk-tr MUST 2, as a class)."""
        flagged = ("ملف .blend", "و.blend بنقرة", "(كما يحوّل Unity ملف .blend)", "ملف GLSL (.glsl أو .frag)",
                   "مجلدات .angelo-cleanup مخفية", "مجلدات «.angelo»-cleanup مخفية")
        fine = ("ملف «.blend»", "و«.blend»", "(.glsl, .frag)", "(.ply)", "مشهد مستعاد.blend", "\u200e.glb",
                "ImageInput.open(path).spec()", "Window.height", "1.0.5", "مجلدات «.angelo-cleanup» مخفية",
                ".po", "update main .po files")   # No Arabic letter: the shaper leaves the line in its order.
        for text in flagged:
            self.assertTrue(validate.bare_extensions(text), text)
        for text in fine:
            self.assertEqual([], validate.bare_extensions(text), text)
        self.assertEqual(["مجلدات .angelo-cleanup مخفية"], [t for t in flagged if ".angelo-cleanup" in
                                                               validate.bare_extensions(t)])   # Matched whole.
        # Dot placement in a complete mixed-direction sentence: bare, the dot lands after the name; quoted, it stays.
        for name in (".blend", ".angelo-cleanup"):
            bare, quoted = f"لا يترك مجلدات {name} مخفية.", f"لا يترك مجلدات «{name}» مخفية."
            self.assertIn(name[1:] + ".", catalogs.visual_text(bare))
            self.assertIn("«" + name + "»", catalogs.visual_text(quoted))
            self.assertNotIn(name[1:] + ".", catalogs.visual_text(quoted))
        arabic = languages.BY_CODE["ar"]
        _, source = po.read(str(catalogs.catalog_path(arabic)))
        self.assertEqual([], [e.id[:60] for e in source if e.str and not e.obsolete and validate.bare_extensions(e.str)])
        _, built = po.read(str(catalogs.build_catalog_path(arabic)))
        shown = next(e.str for e in built if e.id.startswith("Publishing a job's output to an exFAT"))
        self.assertIn("«.angelo-cleanup»", shown)   # The whole name survives in the rendered line (review tk-tr3).
        # The diagnostic names the whole repair, and following it passes (review tk-tr4): the exFAT note as
        # 207451e0248 shipped it, a bare name, and a line left in order beside an Arabic heading (not reported).
        exfat = ("Publishing a job's output to an exFAT or FAT drive on macOS no longer leaves hidden .angelo-cleanup "
                 "folders behind.")
        for english, text, repair in (
                (exfat, "لم يعد نشر مخرجات مهمة على محرك exFAT أو FAT في macOS يترك مجلدات «.angelo»-cleanup مخفية.",
                 "«.angelo-cleanup»"),
                ("Check a .blend file", "تحقق من ملف .blend", "«.blend»")):
            with self.subTest(text=text[-30:]):
                issues = validate.check_entry(arabic, po.Entry(english), po.Entry(english, text))
                named = [i.message for i in issues if "is cut or shows its dot" in i.message]
                self.assertEqual(1, len(named), issues)
                self.assertIn(repr(repair), named[0])
                fixed = validate.quote_bare_extensions(text)
                self.assertIn(repair, fixed)
                self.assertIn(repair, catalogs.visual_text(fixed))   # Whole in the rendered line.
                self.assertFalse(any("is cut or shows its dot" in i.message for i in validate.check_entry(
                    arabic, po.Entry(english), po.Entry(english, fixed))))
        self.assertEqual([], validate.bare_extensions("عنوان\n.po"))   # The shaper leaves that line in order.
        self.assertEqual(".po", catalogs.visual_text("عنوان\n.po").split("\n")[1])

    def test_shaping_matches_blenders_own_fribidi_built_catalogue(self):
        _, entries = po.read(str(ROOT / "locale/po/ar.po"))
        sample = [e.str.replace("\ufeff", "") for e in entries if e.str][:3000]
        same = sum(rtl_text.to_visual(rtl_text.to_logical(text)) == text for text in sample)
        self.assertGreaterEqual(same / len(sample), 0.995)

    def test_visual_form_round_trips(self):
        for text in ("تم تطبيق {count} تغييرات على Blender.", "اضغط Ctrl+Alt+D للتبديل", "(الإعدادات) 3.5%", "لا شيء"):
            self.assertEqual(text, rtl_text.to_logical(rtl_text.to_visual(text)))

    def test_a_vowel_mark_follows_its_letter_in_visual_order_as_in_blenders_catalogue(self):
        # Blender draws a mark over the glyph before it: "تخطَّ" must end visually as TAH, FATHA, SHADDA.
        visual = rtl_text.to_visual("تخطَّ هذا")
        self.assertTrue(visual.endswith("\ufec2\u064e\u0651\ufea8\ufe97"), [hex(ord(ch)) for ch in visual])
        _, entries = po.read(str(ROOT / "locale/po/ar.po"))
        marked = [e.str.replace("\ufeff", "") for e in entries if re.search("[\u064b-\u0652]", e.str)]
        self.assertGreater(len(marked), 100)
        for text in marked:  # Read back in reading order, no mark starts a word: each follows its letter.
            self.assertIsNone(re.search(r"(?:^| )[\u064b-\u0652]", rtl_text.to_logical(text)), text)
            self.assertEqual(text, rtl_text.to_visual(rtl_text.to_logical(text)))

    def test_a_template_is_filled_in_reading_order(self):
        # In visual order "{job} · {title}: {state}" is one left-to-right run; Arabic filled into it there
        # would read state, title, job. Filled in reading order, the sentence reads as written.
        template = "المهمة {job} · {title}: {state}"
        title, state = "جارٍ تصيير حركة", "أنهى Blender التصيير مبكرًا"
        catalogue = {"Job {job} · {title}: {state}": template, "Rendering": title, "Ended": state}
        lookup = lambda message, context=None: rtl_text.to_visual(catalogue.get(message, message))  # noqa: E731
        with patch.dict(ui_text._pgettext, {"iface": lookup, "tip": lookup, "rpt": lookup}):
            shown = ui_text.iface_("Job {job} · {title}: {state}", job="j3", title=ui_text.iface_("Rendering"),
                                   state=ui_text.iface_("Ended"))
        self.assertEqual("المهمة j3 · جارٍ تصيير حركة: أنهى Blender التصيير مبكرًا", rtl_text.to_logical(shown))
        self.assertEqual(shown, rtl_text.to_visual(rtl_text.to_logical(shown)))

    def test_pieces_are_joined_in_reading_order(self):
        frames, percent, eta = "72 من 240 إطارًا", "30%", "يتبقى نحو 2 د 22 ث"
        shown = ui_text.join([rtl_text.to_visual(frames), percent, rtl_text.to_visual(eta)])
        self.assertEqual(f"{frames} · {percent} · {eta}", rtl_text.to_logical(shown))
        self.assertEqual("Rendering · 30% · 2 min left", ui_text.join(["Rendering", "30%", "2 min left"]))
        for name in ("job_chat.py", "job_ui.py"):   # Translated pieces go through ui_text.join.
            source = (ROOT / "scripts/addons_core/angelo_agent" / name).read_text(encoding="utf-8")
            self.assertNotRegex(source, r'" · "\.join|\+ " · "|" · " \+', name)

    def test_every_shipped_arabic_message_reads_back_exactly(self):
        # Wrapping and browser pages read the visual form back; a lossy round trip would change the text.
        _, source = po.read(str(catalogs.catalog_path(languages.BY_CODE["ar"])))
        for entry in source:
            if entry.str and not entry.obsolete:
                self.assertEqual(entry.str, rtl_text.to_logical(rtl_text.to_visual(entry.str)), entry.id)

    def test_lam_alef_keeps_its_vowel_mark_and_drops_only_the_alef(self):
        visual = rtl_text.to_visual("أضف اتصالًا")
        self.assertEqual(2, visual.count("\u0627") + visual.count("\ufe8d") + visual.count("\ufe8e"),
                         "three alefs, the last drawn by the lam-alef ligature")
        self.assertRegex(visual, "[\ufefb\ufefc]\u064b", "the fathatan follows the ligature it sits on")

    def test_numbers_keep_their_places_and_stay_with_latin_names(self):
        visual = rtl_text.to_visual("الأطر 1–240 · 1920×1080 · 128 عينةً · PNG")
        self.assertEqual(["1–240", "1920×1080", "128"], re.findall(r"[\d–×]+", visual)[::-1],
                         "read right to left, the numbers come in reading order, each whole")
        self.assertIn("Angelo 1.1", rtl_text.to_visual("يتوفر Angelo 1.1"))

    def test_placeholders_and_names_stay_left_to_right_and_intact(self):
        visual = rtl_text.to_visual("تم تطبيق {count} تغييرات على Blender")
        self.assertIn("{count}", visual)
        self.assertIn("Blender", visual)

    def test_wrapping_happens_in_reading_order(self):
        logical = "هذه جملة طويلة جدا تحتاج إلى عدة أسطر لتظهر بالترتيب الصحيح"
        rows = rtl_text.rows_to_visual(rtl_text.to_visual(logical), lambda text: len(text) * 8.0, 160)
        self.assertGreater(len(rows), 1)
        self.assertEqual(logical.split()[0], rtl_text.to_logical(rows[0]).split()[0])


class RuntimeTests(unittest.TestCase):
    def test_plural_forms_follow_cldr_for_the_shipped_languages(self):
        expected = {("ru", 1): "one", ("ru", 3): "few", ("ru", 5): "many", ("ru", 21): "one", ("pl", 22): "few",
                    ("ar", 0): "zero", ("ar", 2): "two", ("ar", 7): "few", ("ar", 11): "many", ("ja", 5): "other",
                    ("fr", 0): "one", ("pt_BR", 1): "one", ("de", 2): "other"}
        for (code, count), category in expected.items():
            self.assertEqual(category, ui_text.plural_category(code, count), (code, count))

    def test_plural_picks_the_catalogue_form_and_falls_back_to_english(self):
        catalogue = {("plural:few", "{count} changes"): "{count} изменения", ("plural:other", "{count} changes"): "{count} изм."}
        calls = []

        def fake(message, context=None):
            calls.append(context)
            return catalogue.get((context, message), message)

        original, ui_text._pgettext["iface"] = ui_text._pgettext.get("iface"), fake
        language, ui_text.language = ui_text.language, lambda: "ru"
        try:
            self.assertEqual("3 изменения", ui_text.plural_(3, "{count} change", "{count} changes"))
            # No "many" entry: the "other" form is the next best thing, never a wrong English plural.
            self.assertEqual("5 изм.", ui_text.plural_(5, "{count} change", "{count} changes"))
            catalogue.clear()
            self.assertEqual("5 changes", ui_text.plural_(5, "{count} change", "{count} changes"))
        finally:
            ui_text.language = language
            ui_text._pgettext["iface"] = original
        self.assertEqual("1 change", ui_text.plural_(1, "{count} change", "{count} changes"))

    def test_a_message_marked_with_angelos_context_keeps_angelos_meaning(self):
        # Blender's catalogue knows "Keys" as keyframes; Angelo marks its own "Keys" (API keys) with the context.
        catalogue = {(None, "Keys"): "Puntos clave", ("Angelo", "Keys"): "Claves", (None, "Cancel"): "Cancelar"}
        original = ui_text._pgettext.get("iface")
        ui_text._pgettext["iface"] = lambda message, context=None: catalogue.get((context, message), message)
        try:
            self.assertEqual("Claves", ui_text.iface_(ui_text.n_("Keys", "Angelo")))
            self.assertEqual("Cancelar", ui_text.iface_("Cancel"), "everything else is Blender's lookup, unchanged")
            self.assertEqual("Puntos clave", catalogue[(None, "Keys")])
        finally:
            ui_text._pgettext["iface"] = original

    def test_explicit_angelo_context_keeps_equal_to_source_translation(self):
        catalogue = {
            ("Angelo", "Option"): "Option", (None, "Option"): "Флажки",
            ("Angelo", "Root"): "Root", (None, "Root"): "Wortel",
            ("Angelo", "Armature"): "Armature", (None, "Armature"): "Skelett",
        }
        fake = lambda message, context=None: catalogue.get((context, message), message)  # noqa: E731
        with patch.dict(ui_text._pgettext, {"iface": fake}):
            self.assertEqual("Option", ui_text.iface_("Option", "Angelo"))
            self.assertEqual("Root", detail_keys.translated("Root"))
            self.assertEqual("Armature", review_text._kind("ARMATURE"))

    def test_a_bad_translation_never_breaks_a_draw(self):
        original, ui_text._pgettext["iface"] = ui_text._pgettext.get("iface"), lambda message, context=None: "{missing} {count}"
        try:
            self.assertEqual("3 files", ui_text.iface_("{count} files", count=3))
        finally:
            ui_text._pgettext["iface"] = original

    def test_notice_keeps_english_text_and_a_display_recipe(self):
        message = ui_text.notice("Moved to {place}.", place="Library")
        self.assertEqual("Moved to Library.", message["text"])
        original = ui_text._pgettext.get("iface")
        ui_text._pgettext["iface"] = lambda text, context=None: {"Moved to {place}.": "{place}に移動しました。"}.get(text, text)
        try:
            self.assertEqual("Libraryに移動しました。", ui_text.display_notice({"role": "system", **message}))
            self.assertEqual("Moved to Library.", message["text"])
        finally:
            ui_text._pgettext["iface"] = original

    def test_the_second_text_domain_is_wired(self):
        translation = (ROOT / "source/blender/blentranslation/intern/blt_translation.cc").read_text()
        language = (ROOT / "source/blender/blentranslation/intern/blt_lang.cc").read_text()
        header = (ROOT / "source/blender/blentranslation/BLT_translation.hh").read_text()
        cmake = (ROOT / "source/creator/CMakeLists.txt").read_text()
        self.assertIn('#define ANGELO_TEXT_DOMAIN_NAME "angelo"', header)
        self.assertIn("{TEXT_DOMAIN_NAME, ANGELO_TEXT_DOMAIN_NAME}", language.replace("\n", " ").replace("  ", " "))
        self.assertIn("for (const int domain : {0, 1})", translation)
        self.assertIn("RENAME angelo.mo", cmake)
        self.assertIn("locale/angelo", cmake.replace("${_locale_dir}/angelo", "locale/angelo"))
        self.assertIn("ON  CACHE BOOL", (ROOT / "build_files/cmake/config/blender_release.cmake").read_text()
                      .split("WITH_INTERNATIONAL")[1].split("\n")[0])

    def test_console_editor_names_are_translated_when_drawn(self):
        source = (ROOT / "source/blender/editors/space_console/space_console.cc").read_text()
        for name in ("Media Studio", "Coding Agent", "Python Console"):
            self.assertIn(f'IFACE_("{name}")', source)

    def test_no_text_a_person_reads_says_generative_ai(self):
        """1.0.5 vocabulary (studio_entry_points.rst section 1): the generator is Media Studio (its OS window title,
        the editor-type menu, its texts) and the AI Providers category of image and 3D keys is Media generation.
        "Generative AI" was the legacy name of both; no interface string, catalogue entry or C++ (Blender-side)
        label may say it (internal idnames like GENERATIVE_AI and angelo_genai stay)."""
        import ast
        for path in ("source/blender/editors/space_console/space_console.cc",
                     "source/blender/makesrna/intern/rna_screen.cc", "source/blender/makesrna/intern/rna_space.cc"):
            self.assertNotIn('"Generative AI', (ROOT / path).read_text(), path)
        found = []
        for path in sorted(ADDON.rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            docstrings = {id(node.body[0].value) for node in ast.walk(tree)
                          if isinstance(node, (ast.Module, ast.FunctionDef, ast.ClassDef, ast.AsyncFunctionDef))
                          and node.body and isinstance(node.body[0], ast.Expr)
                          and isinstance(node.body[0].value, ast.Constant)}
            found += ["%s: %r" % (path.name, node.value) for node in ast.walk(tree)
                      if isinstance(node, ast.Constant) and isinstance(node.value, str)
                      and id(node) not in docstrings and "Generative AI" in node.value]
        self.assertEqual([], found)
        for catalogue in [ROOT / "locale/angelo/angelo.pot"] + sorted((ROOT / "locale/angelo").glob("*/*.po")):
            ids = [line for line in catalogue.read_text(encoding="utf-8").splitlines()
                   if line.startswith('msgid "') and "Generative AI" in line]
            self.assertEqual([], ids, catalogue.name)


class ModelVisibleBytesTests(unittest.TestCase):
    """Translation changes what a person reads, never what a model reads."""

    MODEL_FACING = sorted(sources.MODEL_FACING)

    def test_model_facing_modules_never_translate(self):
        for name in self.MODEL_FACING:
            path = ADDON / f"{name}.py"
            if not path.exists():
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"))
            with self.subTest(module=name):
                for node in ast.walk(tree):
                    if isinstance(node, ast.ImportFrom) and node.module and node.module.endswith("ui_text"):
                        self.fail("model-facing text must not go through ui_text")
                    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                        self.assertNotIn(node.func.id, {"iface_", "tip_", "rpt_", "plural_", "notice", "display_notice"})

    def test_pseudo_locale_marks_only_translated_text(self):
        self.assertTrue(pseudo.pseudo("Accept").startswith(pseudo.OPEN))
        marked = ui_text._pgettext.get("iface")
        ui_text._pgettext["iface"] = lambda text, context=None: pseudo.pseudo(text)
        try:
            self.assertIn(pseudo.OPEN, ui_text.iface_("Accept"))
            stored = ui_text.notice("Moved to {place}.", place="Library")["text"]
            self.assertNotIn(pseudo.OPEN, stored, "stored notice text must stay English")
        finally:
            ui_text._pgettext["iface"] = marked


if __name__ == "__main__":
    unittest.main()
