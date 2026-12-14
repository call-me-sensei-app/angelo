# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Offline review page, lock identity and integrity checks."""

import suite_isolation  # noqa: F401

import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest


def _load_picker():
    path = Path(__file__).resolve().parents[3] / "scripts/angelo/hair_review/pick_locks.py"
    module = importlib.util.spec_from_file_location("hair_picker", path)
    picker = importlib.util.module_from_spec(module)
    module.loader.exec_module(picker)
    return picker


class Picker(unittest.TestCase):
    def setUp(self):
        self.picker = _load_picker()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.spec = self.root / "hair_spec.json"
        self.lock = {"id": "</script><p>波", "view": "000", "widths_mm": [4, 0]}
        self.spec.write_text(json.dumps({"layers": [{"name": "Empty"}, {"name": "B", "locks": [self.lock]}]}))
        audit = {
            "spec_sha256": hashlib.sha256(self.spec.read_bytes()).hexdigest(),
            "locks": [{"id": self.lock["id"], "tris": 68}], "total_locks": 1,
            "id_matte_fragments": {"color_space": "srgb"},
        }
        legend = {self.lock["id"]: {"layer": "B", "mode": "spline_3d", "srgb_255": [1, 2, 3]}}
        (self.root / "id_matte_legend.json").write_text(json.dumps(legend))
        (self.root / "audit_spec.json").write_text(json.dumps(audit))
        renders = self.root / ".spec_renders"
        renders.mkdir()
        for mode in ("cel", "clay", "id"):
            (renders / f"{mode}_000.png").write_bytes(b"\x89PNG\r\n\x1a\n")

    def test_embedded_data_preserves_original_indices_and_escapes_html(self):
        page = self.picker.report(self.spec)
        self.assertNotIn("</script><p>", page)
        data = json.loads(page.split('id="data">')[1].split("</script>")[0])
        self.assertEqual(list(data["views"]), ["000"])
        self.assertEqual(data["locks"][0]["lock"], self.lock)
        self.assertEqual(data["locks"][0]["rgb"], [1, 2, 3])
        self.assertEqual(data["locks"][0]["path"], "/layers/1/locks/0")

    def test_rejects_stale_projection(self):
        self.spec.write_bytes(self.spec.read_bytes() + b" ")
        with self.assertRaisesRegex(ValueError, "changed"):
            self.picker.report(self.spec)

    def test_requires_matching_renders(self):
        (self.root / ".spec_renders" / "clay_000.png").rename(self.root / "other.png")
        with self.assertRaisesRegex(ValueError, "matching"):
            self.picker.report(self.spec)


if __name__ == "__main__":
    unittest.main()
