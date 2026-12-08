# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Angelo's catalogues compiled in plain Python (scripts/angelo/i18n/mo.py) for a test app made before a string was
added, read back as gettext reads them: the entries msgfmt compiles, and where GNU msgfmt is installed, exactly its
catalogue for every shipped language (a Windows test machine has no gettext, so this is what it installs)."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import gettext
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/angelo"))
from i18n import mo  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent))
from host_test_policy import environment_skip  # noqa: E402

SAMPLE = '''msgid ""
msgstr ""
"Content-Type: text/plain; charset=UTF-8\\n"

msgid "Quit"
msgstr "Beenden"

msgctxt "Operator"
msgid "Quit"
msgstr "Programm beenden"

#, fuzzy
msgid "Maybe"
msgstr "Vielleicht"

msgid "Not yet"
msgstr ""

#~ msgid "Gone"
#~ msgstr "Weg"
'''


def catalogue(path):
    with open(path, "rb") as handle:
        return gettext.GNUTranslations(handle)._catalog


class CompileTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="angelo-mo-"))
        self.addCleanup(shutil.rmtree, self.folder, True)

    def test_only_what_msgfmt_compiles_with_a_context_as_gettext_keys_it(self):
        po_path = self.folder / "de.po"
        po_path.write_text(SAMPLE, encoding="utf-8")
        mo.compile_catalog(po_path, self.folder / "de.mo")
        read = catalogue(self.folder / "de.mo")
        self.assertEqual(read["Quit"], "Beenden")
        self.assertEqual(read["Operator\x04Quit"], "Programm beenden")
        for skipped in ("Maybe", "Not yet", "Gone"):
            self.assertNotIn(skipped, read, "fuzzy, empty and obsolete entries are never compiled")

    def test_every_shipped_catalogue_reads_back_as_written(self):
        written = mo.install(ROOT / "locale/angelo/po", self.folder)
        self.assertGreaterEqual(len(written), 20)
        for name in written:
            with self.subTest(language=name):
                expected = {key.decode("utf-8"): value.decode("utf-8")
                            for key, value in mo.messages(ROOT / "locale/angelo/po" / (name + ".po")).items()}
                self.assertEqual(catalogue(self.folder / name / "LC_MESSAGES" / "angelo.mo"), expected)

    @unittest.skipUnless(shutil.which("msgfmt"), environment_skip("GNU gettext's msgfmt is not installed here"))
    def test_the_same_catalogue_as_gnu_msgfmt(self):
        for po_path in sorted((ROOT / "locale/angelo/po").glob("*.po")):
            with self.subTest(language=po_path.stem):
                ours, theirs = self.folder / (po_path.stem + ".ours.mo"), self.folder / (po_path.stem + ".gnu.mo")
                mo.compile_catalog(po_path, ours)
                subprocess.run(["msgfmt", "-o", str(theirs), str(po_path)], check=True, capture_output=True)
                self.assertEqual(catalogue(ours), catalogue(theirs))


if __name__ == "__main__":
    unittest.main()
