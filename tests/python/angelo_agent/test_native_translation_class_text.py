# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Every label, tooltip and property text of the add-on's classes can be translated, and no tooltip is a docstring.

Blender translates this text itself, so nothing marks it and ``test_native_translation`` (which follows the marks)
never looked: on 2026-11-12 about 80 operator tooltips and 10 labels were in no catalogue ("Delete Chat", "Move
this chat to Recently Deleted, where you can restore it"), in Angelo 1.0.11 as on the 1.1 line. The app's own
extraction cannot find a Python class's tooltip either (``i18n/class_text.py``), so the text is read here from the
sources: each must be in ``locale/angelo/angelo.pot`` or be text Blender's own catalogues translate.

Where a class sets no ``bl_description`` Blender registers its docstring as the tooltip. Nine docstrings that were
notes for developers were shown that way, and translated. A registered class now states its tooltip: a real
``bl_description``, or ``""`` for none.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/angelo"))
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import key_store  # noqa: E402
from i18n import catalogs, class_text, languages, po, sources  # noqa: E402

WORDS = re.compile(r"[A-Za-z]{2}")   # Text a person reads: an icon, a number or a single letter is not.


def module_paths():
    return sorted(sources.ADDON.glob("*.py"))


class ClassTextTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.template = {entry.id for entry in po.read(str(sources.POT))[1]}
        cls.blender = set()
        for name in ("zh_HANS", "ja"):   # The two most complete Blender catalogues, as the extractor uses.
            cls.blender.update(entry.id for entry in po.read(str(ROOT / "locale/po" / f"{name}.po"))[1])

    def test_every_class_text_is_in_the_template(self):
        missing = []
        for path in module_paths():
            for kind, text, owner, line in class_text.messages(path.read_text(encoding="utf-8")):
                if WORDS.search(text) and text not in self.template and text not in self.blender:
                    missing.append(f"{path.name}:{line} {owner or 'a property'} {kind}: {text!r}")
        self.assertGreater(len(module_paths()), 100)
        self.assertEqual([], missing, "Add each to locale/angelo/angelo.pot and translate it "
                                      "(locale/angelo/README.md); the app's extraction cannot see a class's tooltip")

    def test_no_registered_class_leaves_its_tooltip_to_its_docstring(self):
        relying = []
        for path in module_paths():
            relying += [f"{path.name}:{line} {name}"
                        for name, line in class_text.docstring_tooltips(path.read_text(encoding="utf-8"))]
        self.assertEqual([], relying, "Blender registers a class docstring as its tooltip: give the class a "
                                      "bl_description (\"\" for no tooltip)")


class ReaderTests(unittest.TestCase):
    SOURCE = '''
class ANGELO_OT_sample(Operator):
    """A note for developers."""
    bl_idname = "angelo.sample"
    bl_label = "Sample Label"
    bl_description = ("A tooltip written "
                      "over two lines")
    mode: EnumProperty(name="Mode", description="How it runs", items=[
        ("A", "First Way", "Runs the first way"), ("B", "Second Way", "")])
    count: IntProperty(name=NAME)


class Helper:
    """Not registered: it has no bl_idname or bl_label."""
    bl_description = "Never read"


class ANGELO_MT_plain(Menu):
    """Shown as the menu's tooltip."""
    bl_label = "Plain"


size: FloatProperty(name="Size outside a class")
'''

    def test_it_reads_labels_tooltips_and_property_text_as_literals(self):
        found = {(kind, text, owner) for kind, text, owner, _line in class_text.messages(self.SOURCE)}
        self.assertEqual(found, {
            ("bl_label", "Sample Label", "ANGELO_OT_sample"),
            ("bl_description", "A tooltip written over two lines", "ANGELO_OT_sample"),
            ("property name", "Mode", "ANGELO_OT_sample"), ("property description", "How it runs", "ANGELO_OT_sample"),
            ("enum item name", "First Way", "ANGELO_OT_sample"),
            ("enum item description", "Runs the first way", "ANGELO_OT_sample"),
            ("enum item name", "Second Way", "ANGELO_OT_sample"),
            ("bl_label", "Plain", "ANGELO_MT_plain"), ("property name", "Size outside a class", "")})

    def test_it_names_only_registered_classes_that_rely_on_a_docstring(self):
        self.assertEqual([name for name, _line in class_text.docstring_tooltips(self.SOURCE)], ["ANGELO_MT_plain"])
        self.assertEqual(class_text.docstrings(self.SOURCE), {
            "A note for developers.", "Not registered: it has no bl_idname or bl_label.",
            "Shown as the menu's tooltip."})

    def test_a_docstring_over_several_lines_is_known_as_the_dump_writes_it(self):
        """The dump takes a docstring with its indentation removed (2.1.0: a two-line note for developers reached the
        template, so its every language, because only the indented form was known)."""
        source = 'class ANGELO_OT_two(Operator):\n    """First line for developers.\n    Second line, indented."""\n' \
                 '    bl_idname = "angelo.two"\n    bl_description = "The real tooltip"\n'
        docstrings, tooltips = class_text.docstrings(source), class_text.tooltips({"angelo_agent/two.py": source})
        self.assertTrue(class_text.dump_artifact("First line for developers.\nSecond line, indented.",
                                                 {"bpy.types.ANGELO_OT_two"}, docstrings, tooltips))

    def test_the_extraction_takes_tooltips_from_the_sources_and_drops_a_docstring_the_dump_took(self):
        tooltips = class_text.tooltips({"angelo_agent/sample.py": self.SOURCE})
        self.assertEqual(tooltips, {"A tooltip written over two lines": {"angelo_agent/sample.py"}})
        docstrings = class_text.docstrings(self.SOURCE)

        def dumped(msgid, *origins):
            return class_text.dump_artifact(msgid, set(origins), docstrings, tooltips)

        self.assertTrue(dumped("A note for developers.", "bpy.types.ANGELO_OT_sample"))
        self.assertFalse(dumped("A note for developers.", "bpy.types.ANGELO_OT_sample", "angelo_agent/sample.py"),
                         "the same words marked in a Python source are interface text")
        self.assertFalse(dumped("Sample Label", "bpy.types.ANGELO_OT_sample"))
        self.assertFalse(dumped("A tooltip written over two lines", "bpy.types.ANGELO_OT_sample"))
        self.assertFalse(dumped("A note for developers."), "a message without an origin is not the dump's")
        source = (ROOT / "scripts/angelo/i18n/extract_pot.py").read_text(encoding="utf-8")
        for needed in ("class_text.dump_artifact(msgid, origins, class_docstrings, class_tooltips)",
                       "for msgid, origins in class_tooltips.items():",
                       "for ctxt, msgid, origin in sources.extra_msgids(root):"):
            self.assertIn(needed, source)
        self.assertNotIn("for ctxt, msgid, origin in sources.EXTRA_MSGIDS:", source)
        self.assertNotIn("for ctxt, msgid, origin in sources.platform_rna_msgids(root):", source)


class PlatformLabelTests(unittest.TestCase):
    """Platform-chosen RNA labels must be extracted and translated for EVERY platform (macOS, Windows, Linux, fallback)."""

    NON_PLATFORM_DYNAMIC_RNA = frozenset({
        ("flow_nodes.py", "FlowSocket", "bl_label"),
        ("ui.py", "ANGELO_Preferences.always_allow_scripts", "description"),
    })

    @classmethod
    def setUpClass(cls):
        _, entries = po.read(str(sources.POT))
        cls.template_keys = {entry.key for entry in entries if not entry.obsolete}

    def test_every_store_text_platform_variant_is_in_the_template_and_all_catalogues(self):
        variants = key_store.all_store_texts()
        self.assertGreaterEqual(len(variants), 4, "macOS, Windows, Linux and fallback StoreText variants")
        required = []
        for text in variants:
            required += [
                ("Operator", text.load_label),
                ("", text.load_description),
                ("", text.remove_description),
                ("", text.remember),
                ("", text.remember_description),
            ]
        missing_pot = [key for key in required if key not in self.template_keys]
        self.assertEqual([], missing_pot, "Every platform variant of key_store.StoreText RNA text must be in angelo.pot")

        for language in languages.LANGUAGES:
            with self.subTest(language=language.code):
                _, entries = po.read(str(catalogs.catalog_path(language)))
                active = {entry.key: entry.str for entry in entries if not entry.obsolete and entry.str.strip()}
                missing_cat = [key for key in required if key not in active]
                self.assertEqual([], missing_cat, f"{language.code} missing translations for platform RNA labels")
                if language.rtl:
                    _, built = po.read(str(catalogs.build_catalog_path(language)))
                    active_built = {entry.key: entry.str for entry in built if not entry.obsolete and entry.str.strip()}
                    self.assertEqual([], [key for key in required if key not in active_built],
                                     f"{language.code} built visual catalogue missing platform RNA labels")

    def test_platform_rna_extractor_emits_all_os_variants_on_any_host_os(self):
        outputs = {}
        for host in ("linux", "darwin", "win32"):
            with mock.patch.object(sys, "platform", host):
                outputs[host] = sources.platform_rna_msgids()
        self.assertEqual(outputs["linux"], outputs["darwin"])
        self.assertEqual(outputs["linux"], outputs["win32"])
        emitted = set(outputs["linux"])
        expected = set()
        for text in key_store.all_store_texts():
            expected |= {
                ("Operator", text.load_label, "bpy.types.ANGELO_OT_connection_load_key"),
                ("", text.load_description, "angelo_agent/ui.py"),
                ("", text.remove_description, "angelo_agent/ui.py"),
                ("", text.remember, "bpy.types.ANGELO_OT_new_connection.remember_key"),
                ("", text.remember_description, "bpy.types.ANGELO_OT_new_connection.remember_key"),
            }
        self.assertTrue(expected <= emitted, f"missing expected per-field RNA entries: {expected - emitted}")
        extra = set(sources.EXTRA_MSGIDS)
        self.assertTrue(emitted <= extra, "sources.EXTRA_MSGIDS must include all platform_rna_msgids()")

        # Cross-check pure-AST StoreText parsing against live runtime StoreText records so they never drift.
        ast_records = class_text.table_records((sources.ADDON / "key_store.py").read_text(encoding="utf-8"), "StoreText")
        runtime_records = [
            {field: getattr(text, field).template if hasattr(getattr(text, field), "template") else getattr(text, field)
             for field in text.__dataclass_fields__}
            for text in key_store.all_store_texts()
        ]
        self.assertEqual(runtime_records, ast_records)

    def test_extra_msgids_reads_platform_variants_only_from_selected_source_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            addon = Path(tmp) / "scripts/addons_core/angelo_agent"
            addon.mkdir(parents=True)
            (addon / "key_store.py").write_text(
                'T = (StoreText(load_label="Alt OS Load"),)\n', encoding="utf-8")
            (addon / "ui.py").write_text(
                'class ANGELO_OT_alt(Operator):\n'
                '    bl_idname = "angelo.alt"\n'
                '    bl_label = saved_keys_ui.TEXT.load_label\n', encoding="utf-8")
            entries = set(sources.extra_msgids(Path(tmp)))
            self.assertIn(("Operator", "Alt OS Load", "bpy.types.ANGELO_OT_alt"), entries)
            self.assertNotIn(("Operator", "Load Saved Key from Keychain", "bpy.types.ANGELO_OT_connection_load_key"),
                             entries)

    def test_platform_messages_expands_table_lookups_aliases_and_inline_conditionals(self):
        sample = '''
LOAD_ALIAS = saved_keys_ui.TEXT.load_label

class ANGELO_OT_from_table(Operator):
    bl_idname = "angelo.from_table"
    bl_label = saved_keys_ui.TEXT.load_label
    bl_description = saved_keys_ui.TEXT.load_description
    remember: BoolProperty(name=saved_keys_ui.TEXT.remember, description=saved_keys_ui.TEXT.remember_description,
                           translation_context="Angelo")

class ANGELO_OT_custom_ctxt(Operator):
    bl_idname = "angelo.custom_ctxt"
    bl_translation_context = "Angelo"
    bl_label = LOAD_ALIAS

class ANGELO_OT_empty_ctxt(Operator):
    bl_idname = "angelo.empty_ctxt"
    bl_translation_context = ""
    bl_label = LOAD_ALIAS

class ANGELO_OT_star_ctxt(Operator):
    bl_idname = "angelo.star_ctxt"
    bl_translation_context = "*"
    bl_label = LOAD_ALIAS

class ANGELO_OT_inline_if(Operator):
    bl_idname = "angelo.inline_if"
    bl_label = "Open in Finder" if sys.platform == "darwin" else "Open in Explorer"

class ANGELO_PT_panel(Panel):
    bl_label = "Mac Panel" if sys.platform == "darwin" else "Other Panel"
'''
        tables = {
            "saved_keys_ui.TEXT": [
                {"load_label": "Mac Load", "load_description": "Mac Desc", "remember": "Mac Rem",
                 "remember_description": "Mac Rem Desc"},
                {"load_label": "Win Load", "load_description": "Win Desc", "remember": "Win Rem",
                 "remember_description": "Win Rem Desc"},
            ]
        }
        got = set(class_text.platform_messages({"angelo_agent/demo.py": sample}, tables))
        self.assertEqual(got, {
            ("Operator", "Mac Load", "bpy.types.ANGELO_OT_from_table"),
            ("Operator", "Win Load", "bpy.types.ANGELO_OT_from_table"),
            ("", "Mac Desc", "angelo_agent/demo.py"),
            ("", "Win Desc", "angelo_agent/demo.py"),
            ("Angelo", "Mac Rem", "bpy.types.ANGELO_OT_from_table.remember"),
            ("Angelo", "Win Rem", "bpy.types.ANGELO_OT_from_table.remember"),
            ("", "Mac Rem Desc", "bpy.types.ANGELO_OT_from_table.remember"),
            ("", "Win Rem Desc", "bpy.types.ANGELO_OT_from_table.remember"),
            ("Angelo", "Mac Load", "bpy.types.ANGELO_OT_custom_ctxt"),
            ("Angelo", "Win Load", "bpy.types.ANGELO_OT_custom_ctxt"),
            ("Operator", "Mac Load", "bpy.types.ANGELO_OT_empty_ctxt"),
            ("Operator", "Win Load", "bpy.types.ANGELO_OT_empty_ctxt"),
            ("", "Mac Load", "bpy.types.ANGELO_OT_star_ctxt"),
            ("", "Win Load", "bpy.types.ANGELO_OT_star_ctxt"),
            ("Operator", "Open in Finder", "bpy.types.ANGELO_OT_inline_if"),
            ("Operator", "Open in Explorer", "bpy.types.ANGELO_OT_inline_if"),
            ("", "Mac Panel", "bpy.types.ANGELO_PT_panel"),
            ("", "Other Panel", "bpy.types.ANGELO_PT_panel"),
        })

    def test_every_dynamic_rna_attribute_is_accounted_for(self):
        """Every dynamic/platform-switched RNA attribute must be individually covered by platform_rna_msgids."""
        covered = sources.platform_rna_attributes()
        unaccounted = []
        for path in module_paths():
            origin = "angelo_agent/" + path.name
            for owner, attr, expr, line in class_text.dynamic_attributes(path.read_text(encoding="utf-8")):
                if (path.name, owner, attr) in self.NON_PLATFORM_DYNAMIC_RNA:
                    continue
                if (origin, owner, attr) not in covered:
                    unaccounted.append(f"{path.name}:{line} {owner}.{attr} = {expr}")
        self.assertEqual([], unaccounted,
                         "Register any new platform-switched text table in sources.PLATFORM_TEXT_TABLES")
        self.assertTrue({
            ("angelo_agent/ui.py", "ANGELO_OT_connection_load_key", "bl_label"),
            ("angelo_agent/ui.py", "ANGELO_OT_connection_load_key", "bl_description"),
            ("angelo_agent/ui.py", "ANGELO_OT_connection_remove", "bl_description"),
            ("angelo_agent/ui.py", "ANGELO_OT_new_connection.remember_key", "name"),
            ("angelo_agent/ui.py", "ANGELO_OT_new_connection.remember_key", "description"),
        } <= covered)


if __name__ == "__main__":
    unittest.main()
