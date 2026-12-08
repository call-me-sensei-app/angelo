# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Every file or folder of this repository that Angelo's documentation names is in the tree.

The web live link's documents named ``web_link/angelo-live/README.md`` and its Node tests while only ``PROTOCOL.md``
had landed (2026-11-16; the package source came with the 2.0.0 port of #194). A cited path is a double-backquoted
literal under one of the repository's own top folders; a Python module may be named without ``.py``.

A folder the published sources leave out (``source_release.EXCLUDED``: Blender's ``tests/files`` regression data, which
Blender's own source archive leaves out too) may be named although the tree lacks it: the public repository is checked
out without it, and its 2.1.0 commit failed this test on both documents that tell how to fetch it (2026-11-25).
Dependency-free.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/angelo"))
import source_release  # noqa: E402  The one list of what the published sources leave out.

DOCS = ROOT / "doc/angelo"
TOP = ("build_files/", "doc/", "locale/", "release/", "scripts/", "source/", "tests/", "web_link/")
LITERAL = re.compile(r"``([A-Za-z0-9_./-]+)``")


def cited(text):
    """The repository paths a reStructuredText document names (no patterns, no placeholders)."""
    return sorted({path.rstrip("/") for path in LITERAL.findall(text) if path.startswith(TOP)})


def exists(path):
    return (ROOT / path).exists() or (ROOT / (path + ".py")).is_file()


def in_published_tree(path):
    """In the tree, or in a folder the published sources leave out (named, never shipped)."""
    return exists(path) or source_release.excluded(path)


class DocPathTests(unittest.TestCase):
    def test_every_path_the_documentation_names_is_in_the_tree(self):
        documents = sorted(DOCS.rglob("*.rst"))
        self.assertGreater(len(documents), 20)
        missing = ["%s names %s" % (doc.relative_to(ROOT), path) for doc in documents
                   for path in cited(doc.read_text(encoding="utf-8")) if not in_published_tree(path)]
        self.assertEqual(missing, [])

    def test_the_web_links_package_source_is_in_the_tree(self):
        text = (DOCS / "web_link.rst").read_text(encoding="utf-8")
        for path in ("web_link/angelo-live/README.md", "web_link/angelo-live/PROTOCOL.md", "web_link/angelo-live/test",
                     "web_link/angelo-studio"):
            self.assertIn(path, cited(text))

    def test_the_check_finds_a_missing_path(self):
        self.assertEqual(cited("see ``web_link/nowhere/README.md`` and ``scripts/angelo/library_index``, "
                               "not ``bpy.ops`` or ``<folder>/x``"),
                         ["scripts/angelo/library_index", "web_link/nowhere/README.md"])
        self.assertFalse(exists("web_link/nowhere/README.md"))
        self.assertTrue(exists("scripts/angelo/library_index"))

    def test_only_what_the_published_sources_leave_out_may_be_missing(self):
        for path in source_release.EXCLUDED:
            with self.subTest(path=path):
                self.assertTrue(in_published_tree(path.rstrip("/")))
                self.assertTrue(in_published_tree(path + "anything/below.blend"))
        for path in ("tests/file", "tests/filesystem/x.py", "tests/nowhere", "web_link/nowhere/README.md"):
            with self.subTest(path=path):
                self.assertFalse(in_published_tree(path))


if __name__ == "__main__":
    unittest.main()
