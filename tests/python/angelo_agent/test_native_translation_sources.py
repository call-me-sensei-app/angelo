# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Angelo's C/C++ and RNA interface text is in the template, and no catalogue loses a translation it had. No Blender.

5603da2fb20 re-extracted ``angelo.pot`` while the extractor kept C/C++ text only from a hand-kept list of files: 292
entries left the template (Edit Bevels' reports, the Tension modifier and overlay, Swing Twist, region overlap...),
their translations went obsolete (``#~``) in every catalogue, and the text showed in English in all 20 languages;
about 90 more messages had never been in it. The rule now decides (``scripts/angelo/i18n/blender_text.py``): text a
C/C++ source marks for translation or writes as RNA interface text is Angelo's when Blender's catalogues do not know
it and Blender's own sources do not write it (``locale/angelo/blender_text.json``, generated with git by
``extract_pot.py``). This guard reads the sources the same way, so a dropped message or a file nobody listed fails
here: at R3 (8625639d12b) it counts every such message by (context, msgid), with their translations kept only as
obsolete (Voxel Remesh as a dialog title, Edit Bevels' reports, the Tension modifier's RNA...).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/angelo"))
sys.path.insert(0, str(ROOT / "scripts"))
from i18n import blender_text, catalogs, languages, po, sources  # noqa: E402


def missing(found, template):
    """``{(context, msgid): files}`` of Angelo's C/C++ text the template lacks: by (context, msgid), or by msgid alone
    for RNA text (its context is the definition's)."""
    ids = {msgid for _, msgid in template}
    return {key: files for key, files in found.items()
            if (key[1] not in ids if key[0] is blender_text.ANY else key not in template)}


class Template(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.template = {(entry.ctxt, entry.id) for entry in po.read(str(sources.POT))[1]}
        cls.found = blender_text.angelo_c_text()

    def test_angelo_c_and_rna_text_is_in_the_template(self):
        gone = missing(self.found, self.template)
        report = ["%r %s  (%s)" % (key[0], key[1][:90], ", ".join(files[:2])) for key, files in sorted(
            gone.items(), key=lambda item: (item[0][1], item[0][0] or ""))]
        self.assertEqual([], report, "Regenerate the template inside the app (scripts/angelo/i18n/extract_pot.py) "
                                     "and translate the new entries (locale/angelo/README.md)")

    def test_a_template_without_one_files_text_fails_and_counts_it(self):
        """The guard on a template that lost one file's messages (what 5603da2fb20 did to Edit Bevels' reports)."""
        path = "source/blender/editors/mesh/editmesh_bevel_edit_facts.cc"
        own = {key for key, files in self.found.items() if path in files}
        self.assertGreaterEqual(len(own), 5, "the fixture file's messages are Angelo's by the rule")
        self.assertEqual(set(missing(self.found, self.template - own)), own)

    def test_blender_text_in_a_new_context_is_angelos(self):
        """Voxel Remesh is Blender's operator name (context Operator); Angelo's confirmation dialog shows it as a
        title in the default context, which no Blender catalogue holds (review 62c0e1f1ac2)."""
        for key in (("", "Voxel Remesh"), ("", "Load Factory Preferences")):
            with self.subTest(key=key):
                self.assertIn(key, self.found)
                self.assertIn(key, self.template)

    def test_the_rule_reads_reports_contexts_rna_and_enum_text(self):
        table = {"BLT_I18NCONTEXT_OPERATOR_DEFAULT": "Operator"}
        text = ('BKE_report(op->reports, RPT_ERROR, "Edit Bevels changed %s");\n'
                'CTX_IFACE_(BLT_I18NCONTEXT_OPERATOR_DEFAULT, "Bevel")\n'
                'RNA_def_property_ui_text(prop, "Stretch Range", "Stretch shown as full red");\n'
                '{MOD_TENSION_REST_BASIS, "BASIS", ICON_NONE, "Basis", "The mesh before \\"keys\\"\\n"},\n'
                'RNA_def_function_ui_description(func, "The region, or None");\n'
                'parm = RNA_def_int(func, "x", 0, INT_MIN, INT_MAX, "X", "Window x in pixels", INT_MIN, INT_MAX);\n'
                'RNA_def_string(func, "path", nullptr, 0, "Path", "A path");\n'
                '#ifdef WITH_GTESTS\nBKE_report(r, RPT_INFO, "A test only message");\n#endif\n'
                '#if defined(WITH_GTESTS) && defined(WITH_PYTHON)\nBKE_report(r, RPT_INFO, "Another test message");\n'
                '#endif\n')
        any_ = blender_text.ANY
        self.assertEqual(blender_text.messages(text, table), {
            ("", "Edit Bevels changed %s"), ("Operator", "Bevel"), (any_, "Stretch Range"),
            (any_, "Stretch shown as full red"), (any_, "Basis"), (any_, 'The mesh before "keys"\n'),
            (any_, "The region, or None"), (any_, "X"), (any_, "Window x in pixels"), (any_, "Path"),
            (any_, "A path")})
        self.assertEqual(blender_text.clean('"Delimiter must not be \\\\n"'), "Delimiter must not be \\n")
        self.assertTrue(blender_text.is_test("source/blender/windowmanager/intern/wm_angelo_job_reports_test.cc"))
        self.assertTrue(blender_text.is_test("source/blender/blenlib/tests/BLI_x.cc"))
        self.assertFalse(blender_text.is_test("source/blender/editors/mesh/editmesh_bevel_edit_facts.cc"))

    def test_a_message_blender_holds_only_trimmed_is_angelos_under_its_exact_key(self):
        """Blender's catalogues key ``"Graphics card:"`` and the slot prefix warning without the report's trailing
        newline; the runtime key keeps it, so Blender's lookup misses and the exact key is Angelo's to carry (2.3.0
        review tk-tr: ten reports 2.2.0 translated showed in English). Text Blender holds exactly, or not at all, stays
        Blender's."""
        known = {("WindowManager", "Graphics card:"), ("", "Setting to \"%s\" instead.")}
        known_ids = {m for _, m in known}
        upstream = {"Graphics card:\n", "Setting to \"%s\" instead.\n", "Only upstream\n"}
        self.assertTrue(blender_text.angelos("WindowManager", "Graphics card:\n", known, known_ids, upstream))
        self.assertTrue(blender_text.angelos("", "Setting to \"%s\" instead.\n", known, known_ids, upstream))
        self.assertTrue(blender_text.angelos(blender_text.ANY, "Graphics card:\n", known, known_ids, upstream))
        self.assertFalse(blender_text.angelos("", "Only upstream\n", known, known_ids, upstream))
        self.assertFalse(blender_text.angelos("WindowManager", "Graphics card:", known, known_ids, upstream))
        # Trimmed in another context only: Blender's text in neither form there.
        self.assertFalse(blender_text.angelos("Operator", "Graphics card:\n", known, known_ids, upstream))
        for key in (("WindowManager", "Graphics card:\n"), ("", "Attempted to set slot identifier to \"%s\", but the "
                    "type prefix does not match the slot's 'target_id_type' \"%s\". Setting to \"%s\" instead.\n")):
            with self.subTest(key=key[1][:30]):   # The shipped template carries the exact runtime key.
                self.assertIn(key, self.template)

    def test_an_escape_that_cannot_decode_keeps_its_raw_characters_only_in_the_broad_scan(self):
        """A C++ comment in the FBX importer quotes Windows' ``"\\\\?\\UNC\\"`` prefix (a bare ``\\U`` with no hex
        digits). The broad scan (``_literals``, which reads every quoted string, comments included) keeps that escape as
        written, so no extraction stops on it; a MARKED message with such an escape is reported with its file and line
        (review tk-tr SHOULD), since the catalogues would key a string the program never passes."""
        literal = '"\\\\?\\UNC\\"'   # The source's own characters: "\\?\UNC\"
        self.assertEqual(blender_text.runtime(literal), '"\\?\\UNC"')
        self.assertEqual(blender_text.runtime('Tab\\tthen \\U0001F600 and \\x41 kept: \\UNC'),
                         "Tab\tthen \U0001F600 and A kept: \\UNC")
        with self.assertRaises(blender_text.UndecodableEscape):
            blender_text.runtime(literal, strict=True)
        comment = '/* a UNC spelling\'s server and share are its root (after a ' + literal + ' prefix too) */\n'
        self.assertEqual(blender_text.messages(comment + 'BKE_report(r, RPT_WARNING, "Texture path \\\\server");\n'),
                         {("", "Texture path \\server")})   # The comment is no message.
        marked = comment + '\nBKE_report(r, RPT_WARNING, "Texture path " "\\\\?\\UNC\\\\server");\n'
        with self.assertRaisesRegex(ValueError, r"^source/x\.cc:3: a marked message has an escape"):
            blender_text.messages(marked, path="source/x.cc")
        fbx = sources.ROOT / "source/blender/io/fbx/importer/fbx_import_material.cc"
        if fbx.exists():   # The file that stopped extract_pot on R11, through both scans.
            body = fbx.read_text(encoding="utf-8")
            self.assertIn('\\?\\UNC" prefix too), so ', blender_text._literals(body, False))
            blender_text.messages(body, path=str(fbx.relative_to(sources.ROOT)))

    def test_rna_constructor_text_is_read_where_angelo_declares_it(self):
        """``Area.region_at``'s parameters declare their names and descriptions in RNA_def_int (review 62c0e1f1ac2)."""
        for msgid in ("Window x in pixels", "Window y in pixels"):
            with self.subTest(msgid=msgid):
                self.assertIn((blender_text.ANY, msgid), self.found)

    def test_the_upstream_list_holds_only_text_the_catalogues_lack(self):
        data = json.loads(blender_text.BLENDER_TEXT.read_text(encoding="utf-8"))
        self.assertEqual(set(data["upstream"]), {blender_text.UPSTREAM_BRANCH, blender_text.UPSTREAM_MAIN})
        known = blender_text.catalogue_ids()
        self.assertEqual([msgid for msgid in data["msgids"] if msgid in known], [])
        self.assertEqual(data["msgids"], sorted(set(data["msgids"])))


class Catalogues(unittest.TestCase):
    def test_every_catalogue_keeps_every_translation_it_had(self):
        """A template message whose catalogue holds its translation only as a retired (#~) entry lost it: whether or
        not a blank live entry stands beside it (5603da2fb20's catalogues). Every language's catalogue exists."""
        template = {entry.key for entry in po.read(str(sources.POT))[1]}
        paths = [catalogs.PO_DIR / f"{language.po}.po" for language in languages.LANGUAGES]
        paths += [catalogs.SRC_DIR / "ar.po"]
        lost = []
        for path in paths:
            self.assertTrue(path.exists(), path)
            entries = po.read(str(path))[1]
            live = {entry.key for entry in entries if not entry.obsolete and entry.str}
            retired = {entry.key for entry in entries if entry.obsolete and entry.str}
            lost += ["%s: %r" % (path.name, key[1][:80]) for key in sorted(template & retired - live)]
        self.assertEqual([], lost, "cli.py update revives a retired translation; run it after the template changes")


if __name__ == "__main__":
    unittest.main()
