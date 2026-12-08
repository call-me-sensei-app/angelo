# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender's own catalogues (``locale/po``, compiled to ``blender.mo``) never name a GPU or compute API as another one.

Preferences > System > Backend, the Cycles device list and their tooltips name APIs (OpenGL, Vulkan, Metal, CUDA,
OptiX, HIP, oneAPI, OpenCL). A translation that keeps one name or none is fine; a translation that swaps in a different
API tells the user the wrong thing. Blender 5.2's Italian and Vietnamese catalogues (and 5.3's Italian) rendered
the backend item "OpenGL" as "OpenCL"; Angelo corrects them in its copy (to be offered upstream). An upstream
catalogue refresh must keep the corrections, so the corrected entries are pinned too. No Blender.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/angelo"))
from i18n import languages, po  # noqa: E402

APIS = ("OpenGL", "Vulkan", "Metal", "OpenCL", "CUDA", "OptiX", "HIP", "oneAPI")


def entries(name):
    _, found = po.read(str(ROOT / "locale/po" / f"{name}.po"))
    return [entry for entry in found if entry.id and entry.str and not entry.obsolete]


class BlenderCatalogueApiNameTests(unittest.TestCase):
    def test_no_shipped_catalogue_swaps_one_api_name_for_another(self):
        swapped = []
        for language in languages.LANGUAGES:
            for entry in entries(language.po):
                for name in APIS:
                    if name in entry.id and name not in entry.str:
                        others = [other for other in APIS if other in entry.str and other not in entry.id]
                        if others:
                            swapped.append(f"{language.code}: {entry.id!r} -> {entry.str!r}")
        self.assertEqual([], swapped, "Correct the msgstr in locale/po/<language>.po; the app shows it as is")

    def test_corrected_opengl_backend_entries_keep_their_name(self):
        for language in ("it", "vi"):   # Corrected in Angelo's copy; an upstream refresh must not undo them.
            with self.subTest(language=language):
                backend = [entry.str for entry in entries(language) if entry.ctxt == "" and entry.id == "OpenGL"]
                self.assertEqual(["OpenGL"], backend)


class BlenderArabicTooltipTests(unittest.TestCase):
    def test_the_object_font_tooltip_names_the_prefix_blender_matches(self):
        """2.2.0 review (d615f87b0be) MUST 3: the Arabic tooltip told people to enter "-family", and Blender matches
        the literal prefix the English names. Read from the RNA definition itself, the drawn Arabic shows that literal
        exactly, in its quotes, read left to right."""
        sys.path.insert(0, str(ROOT / "scripts/addons_core"))
        from angelo_agent import rtl_text
        rna = (ROOT / "source/blender/makesrna/intern/rna_curve.cc").read_text(encoding="utf-8")
        literal = re.search(r"set this setting to '([^']+)'", rna).group(1)
        entry = next(entry for entry in entries("ar") if "set this setting to '%s'" % literal in entry.id)
        shown = entry.str.replace("\ufeff", "")
        self.assertEqual(1, shown.count("'%s'" % literal), shown)
        self.assertIn("'%s'" % literal, rtl_text.to_logical(shown))


class BlenderGermanFormOfAddressTests(unittest.TestCase):
    def test_the_german_rewording_stays(self):
        """Blender's German in the form Angelo's German uses (``blender_catalogue_de_sie.json``, 110 entries): an
        upstream catalogue refresh that brings a "du" form back also fails test_native_translation_register, but a
        reverted typo or wrong word would not, so every entry is pinned."""
        data = json.loads((Path(__file__).with_name("blender_catalogue_de_sie.json")).read_text(encoding="utf-8"))
        shipped = {(entry.ctxt, entry.id): entry.str for entry in entries("de")}
        changed = [f"{row['context']!r} {row['message']!r}: {shipped.get((row['context'], row['message']))!r}"
                   for row in data["entries"] if shipped.get((row["context"], row["message"])) != row["now"]]
        self.assertEqual([], changed[:10], f"{len(changed)} pinned German entr(ies) changed: put the 'now' text back")


if __name__ == "__main__":
    unittest.main()
