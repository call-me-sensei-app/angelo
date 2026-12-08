# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The native snapshot segmentation in the built app (BACKGROUND, one factory process; no provider or paid call).

``_bpy._angelo_checkpoint._segment_blend_file`` reads a whole scene file with the GIL released (2.3.0 Windows audit,
AUD-W4-04). Proved here on the compiled binding, on every platform:

* a descriptor that is not open is refused with ``ValueError`` before the C runtime sees it (Windows' ends the
  process for one), and a ``cancelled`` that is not callable with ``TypeError``;
* the read asks ``cancelled()`` every 64 MiB, in a plain file (the fixed tail) and in a structured ``.blend``
  Blender wrote (its blocks): a true answer stops it (the call returns None) and it is never asked again after; a
  false one reads the whole file; an exception it raises reaches the caller as it was raised;
* the read uses a duplicate of the descriptor: the caller's stays open and usable after every way out;
* an ingest cancelled by the native read's own ask, or by the ask just before its manifest is committed, raises
  ``IngestCancelled``: the snapshot stays a full copy with its bytes, and no manifest is written.

Writes ``snapshot-segmentation.json`` with every check; exits non-zero on any failure.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
from pathlib import Path
import tempfile
import traceback
import unittest

import bpy
import _bpy

assert "--factory-startup" in sys.argv and bpy.app.background, "Requires an isolated background factory process"
ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
OUT = Path(os.environ["ANGELO_QA_DIR"]).resolve()
OUT.mkdir(parents=True, exist_ok=True)
RECEIPT = OUT / "snapshot-segmentation.json"
REPORT = {"success": False, "results": {}}
STOP_CHECK_BYTES = 64 * 1024 * 1024   # BlendFdStream::STOP_CHECK_BYTES
SEGMENT = _bpy._angelo_checkpoint._segment_blend_file


class Refused(Exception):
    """What a ``cancelled`` raises here: it must reach the caller as itself."""


class SegmentationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory(prefix="angelo-segment-")
        # Past two asks' worth of reading: not a .blend, so the whole file is the fixed tail.
        cls.path = Path(cls.folder.name) / "large.bin"
        with open(cls.path, "wb") as handle:
            block = bytes(range(256)) * 4096
            for _ in range((2 * STOP_CHECK_BYTES) // len(block) + 8):
                handle.write(block)
        cls.size = cls.path.stat().st_size
        # A structured .blend past the boundary, as Blender writes it: one mesh's vertex and edge blocks.
        mesh = bpy.data.meshes.new("Large")
        mesh.vertices.add(4_000_000)
        mesh.edges.add(4_000_000)
        cls.blend = Path(cls.folder.name) / "large.blend"
        bpy.data.libraries.write(str(cls.blend), {mesh}, compress=False)
        bpy.data.meshes.remove(mesh)
        cls.blend_size = cls.blend.stat().st_size
        small = bpy.data.meshes.new("Small")
        small.vertices.add(16)
        cls.small = Path(cls.folder.name) / "small.blend"
        bpy.data.libraries.write(str(cls.small), {small}, compress=False)
        bpy.data.meshes.remove(small)

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    def opened(self, path=None):
        descriptor = os.open(path or self.path, os.O_RDONLY | getattr(os, "O_BINARY", 0))
        self.addCleanup(os.close, descriptor)
        return descriptor

    def assert_still_open(self, descriptor):
        os.lseek(descriptor, 0, os.SEEK_SET)
        self.assertEqual(len(os.read(descriptor, 16)), 16, "the caller's descriptor did not survive the call")

    def test_a_descriptor_that_is_not_open_is_refused(self):
        descriptor = os.open(self.path, os.O_RDONLY | getattr(os, "O_BINARY", 0))
        os.close(descriptor)
        with self.assertRaises(ValueError):
            SEGMENT(descriptor, self.size)
        with self.assertRaises(TypeError):
            SEGMENT(self.opened(), self.size, 42)

    def test_a_true_answer_stops_the_read_and_is_never_asked_again(self):
        descriptor, asked = self.opened(), []

        def cancelled():
            asked.append(True)
            return True
        self.assertIsNone(SEGMENT(descriptor, self.size, cancelled))
        self.assertEqual(len(asked), 1)
        self.assert_still_open(descriptor)

    def test_a_false_answer_reads_the_whole_file(self):
        descriptor, asked = self.opened(), []

        def cancelled():
            asked.append(True)
            return False
        segments, _digest, _format, _blocks, _fallback, read_bytes = SEGMENT(descriptor, self.size, cancelled)
        self.assertEqual(read_bytes, self.size)
        self.assertGreaterEqual(len(asked), 2, "a file past twice the boundary was asked fewer than twice")
        self.assertEqual(sum(length for _offset, length, _key in segments), self.size)
        self.assert_still_open(descriptor)

    def test_an_error_cancelled_raises_reaches_the_caller(self):
        descriptor = self.opened()

        def cancelled():
            raise Refused("stop here")
        with self.assertRaises(Refused):
            SEGMENT(descriptor, self.size, cancelled)
        self.assert_still_open(descriptor)

    def test_a_structured_blend_is_read_by_its_blocks_and_stopped_inside_them(self):
        self.assertGreater(self.blend_size, STOP_CHECK_BYTES, "the .blend does not cross the boundary")
        _segments, _digest, fmt, blocks, fallback, read_bytes = SEGMENT(self.opened(self.blend), self.blend_size,
                                                                        lambda: False)
        self.assertNotEqual(fmt, "fixed", "Blender's own file was not read by its blocks")
        self.assertGreater(blocks, 0)
        self.assertEqual((fallback, read_bytes), ("", self.blend_size))
        asked = []

        def cancelled():
            asked.append(True)
            return True
        descriptor = self.opened(self.blend)
        self.assertIsNone(SEGMENT(descriptor, self.blend_size, cancelled))
        self.assertEqual(len(asked), 1)
        self.assert_still_open(descriptor)

    def ingest(self, source, cancelled):
        """Ingest a snapshot of ``source``: raises what the ingest raised; asserts it stayed a full copy."""
        from angelo_agent import checkpoints, snapshot_ingest, snapshot_store
        from angelo_agent.checkpoint_policy import checkpoint_ref
        with tempfile.TemporaryDirectory(prefix="angelo-ingest-") as folder:
            root = Path(folder)
            store = checkpoints.CheckpointStore(root, "44444444-4444-4444-8444-444444444444")
            record, path = store.reserve("", purpose="request")
            data = source.read_bytes()
            path.write_bytes(data)
            record = store.complete(record["id"])
            chunks = snapshot_store.SnapshotStore(root)
            try:
                snapshot_ingest.ingest_snapshot(store, record["id"], store=chunks, cancelled=cancelled)
            finally:
                self.assertEqual(store.load(record["id"]).get("storage", "full"), "full")
                self.assertEqual(path.read_bytes(), data, "the full copy changed")
                self.assertFalse(chunks.has_manifest(checkpoint_ref(store.session_id, record["id"])))

    def test_an_ingest_the_native_read_cancels_stays_a_full_copy(self):
        from angelo_agent import snapshot_blocks, snapshot_ingest
        asked, answers = [], []
        real = snapshot_ingest.segment_file_native

        def recorded(descriptor, size, cancelled=None):   # The real binding's answer, kept.
            answers.append(real(descriptor, size, cancelled))
            return answers[-1]

        def cancelled():   # Not the ingest's first ask (before the read): the native read's own.
            asked.append(True)
            return len(asked) > 1
        snapshot_ingest.segment_file_native = recorded
        try:
            with self.assertRaises(snapshot_ingest.IngestCancelled):
                self.ingest(self.blend, cancelled)
        finally:
            snapshot_ingest.segment_file_native = real
        self.assertEqual(answers, [snapshot_blocks.CANCELLED], "the native read did not stop for the ask")
        self.assertEqual(len(asked), 2, "asked other than before the read and once inside it")

    def test_an_ingest_cancelled_just_before_its_manifest_stays_a_full_copy(self):
        """A small file's read asks nothing (under 64 MiB): the ask before the manifest is the one that stops it."""
        from angelo_agent import snapshot_ingest
        asked = []

        def cancelled():
            asked.append(True)
            return len(asked) > 1
        with self.assertRaises(snapshot_ingest.IngestCancelled):
            self.ingest(self.small, cancelled)
        self.assertEqual(len(asked), 2, "the small file was asked more than before the read and before the manifest")


def main():
    result = unittest.TextTestRunner(stream=sys.stdout, verbosity=2).run(
        unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__]))
    for case, error in result.failures + result.errors:
        REPORT["results"][case.id()] = "FAILED: " + error.splitlines()[-1]
    REPORT["ran"], REPORT["skipped"] = result.testsRun, len(result.skipped)
    REPORT["success"] = result.wasSuccessful() and not result.skipped
    return REPORT["success"]


try:
    passed = main()
except Exception:
    traceback.print_exc()
    passed = False
finally:
    RECEIPT.write_text(json.dumps(REPORT, indent=1, default=str))
    print("ANGELO_SNAPSHOT_SEGMENTATION", json.dumps({"success": REPORT["success"], "ran": REPORT.get("ran")}),
          flush=True)
if not passed:
    sys.exit(1)
