# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Source-only release gate for Blender struct addresses and session-number domains."""

import suite_isolation  # noqa: F401  First: never use a real provider login.

from pathlib import Path
import tempfile
import textwrap
import unittest
from unittest.mock import patch

import address_identity_reading as reading


def planted(sources, outside=None):
    """Scan source fixtures without executing them. Line 1 is the first line after dedenting."""
    with tempfile.TemporaryDirectory() as folder:
        package = Path(folder) / "package"
        package.mkdir()
        for name, source in sources.items():
            (package / (name + ".py")).write_text(textwrap.dedent(source).lstrip("\n"), encoding="utf-8")
        extra = []
        for name, source in (outside or {}).items():
            path = Path(folder) / (name + ".py")
            path.write_text(textwrap.dedent(source).lstrip("\n"), encoding="utf-8")
            extra.append(path)
        return reading.scan(package, extra)


def scan_sources(sources, outside=None):
    return sorted({(Path(row.site.file).stem, row.scope, row.kind) for row in planted(sources, outside)})


def scan_sources_with_lines(sources):
    return sorted({(Path(row.site.file).stem, row.scope, row.kind, row.site.line) for row in planted(sources)})


def check_sites(test_case, sources):
    expected = set()
    for name, source in sources.items():
        for line, text in enumerate(textwrap.dedent(source).lstrip("\n").splitlines(), 1):
            _, mark, kind = text.rpartition("# expect ")
            if mark:
                expected.add((name + ".py", line, kind))
    rows = planted(sources)
    actual = {(Path(row.site.file).name, row.site.line, row.kind) for row in rows}
    test_case.assertEqual(actual, expected, "\n".join(row.display() for row in rows))


class GateCache(unittest.TestCase):
    def test_rows_are_reused_only_for_the_same_reader_inputs(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "package"
            root.mkdir()
            module = root / "source.py"
            lint = Path(folder) / "fixture.py"
            rows = Path(folder) / "rows"
            module.write_bytes(b"values = []\ndef retain(obj):\n    values.append(obj.as_pointer())\n")
            lint.write_bytes(b"pass\n")

            def scan():
                return reading.scan(root, lint_files=[lint], cache=True)

            # The release runner attests the reader it compiled (run_address_identity_gate.reader_sources).
            attested = reading.reader_hash().digest()
            with patch.object(reading, "cache_file", return_value=rows), \
                    patch.object(reading, "READER_AT_IMPORT", attested):
                first = scan()
                self.assertTrue(first)
                with patch.object(reading, "Index", side_effect=AssertionError("unexpected cold scan")):
                    self.assertEqual(scan(), first)
                lint.write_bytes(b"# bytes from the lint-only input also belong to the key\n")
                with patch.object(reading, "Index", wraps=reading.Index) as index:
                    self.assertEqual(scan(), first)
                    index.assert_called_once()
                module.write_bytes(b"pass\n")
                self.assertEqual(scan(), [])
                with patch.object(reading.sys, "version", "a different Python runtime"), \
                        patch.object(reading, "Index", wraps=reading.Index) as index:
                    self.assertEqual(scan(), [])
                    index.assert_called_once()
                rows.write_bytes(b"corrupt rows")
                with patch.object(reading, "Index", wraps=reading.Index) as index:
                    self.assertEqual(scan(), [])
                    index.assert_called_once()
                with patch.object(reading, "READER_AT_IMPORT", b"previous reader"), \
                        patch.object(reading, "Index", wraps=reading.Index) as index:
                    self.assertEqual(scan(), [])
                    index.assert_called_once()

    def test_an_unattested_import_never_uses_the_cache(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "package"
            root.mkdir()
            (root / "source.py").write_bytes(b"pass\n")
            rows = Path(folder) / "rows"
            with patch.object(reading, "cache_file", return_value=rows), \
                    patch.object(reading, "READER_AT_IMPORT", None), \
                    patch.object(reading, "Index", wraps=reading.Index) as index:
                reading.scan(root, cache=True)
                reading.scan(root, cache=True)
                self.assertEqual(index.call_count, 2)
                self.assertFalse(rows.exists())


if __name__ == "__main__":
    unittest.main()
