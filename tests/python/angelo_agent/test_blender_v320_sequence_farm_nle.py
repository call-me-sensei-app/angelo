# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""In-Blender integration test for v3.2.0 Blockout Video FrameStore sparse reuse & fast MP4 stitch."""

from __future__ import annotations

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

from pathlib import Path
import tempfile
import unittest

import bpy

_REPO_ROOT = Path(__file__).resolve().parents[3]
for _rel in ("scripts/addons_core", "scripts/angelo"):
    _p = str(_REPO_ROOT / _rel)
    if _p not in sys.path:
        sys.path.insert(0, _p)

from angelo_agent import blockout_video_ops, frame_store, owned_paths


class BlockoutFrameStoreBlenderTests(unittest.TestCase):
    def test_blockout_video_sparse_frame_store_reuse_and_fast_mp4(self):
        with tempfile.TemporaryDirectory(prefix="angelo-v320-seq-") as tmp:
            root = Path(tmp).resolve()
            owned_paths.own(root)
            fstore_dir = root / "frame_store"
            out1 = root / "run1"
            out2 = root / "run2"
            out3 = root / "run3"

            scene = bpy.context.scene
            vl = bpy.context.view_layer
            base_params = {
                "preset": "CUSTOM",
                "passes": ["CLAY"],
                "frame_start": 1,
                "frame_end": 4,
                "width": 160,
                "height": 120,
                "fps": 24,
                "engine": "CYCLES",
                "cycles_device": "CPU",
                "cycles_samples": 1,
                "export_mp4": True,
                "use_frame_store": True,
                "frame_store_dir": str(fstore_dir),
            }

            # 1. Cold run: renders all 4 frames and caches them in FrameStore.
            m1 = blockout_video_ops.render_blockout_video(scene, vl, {**base_params, "output_dir": str(out1)})
            self.assertEqual(m1["frame_store"]["rendered_frames"], 4)
            self.assertEqual(m1["frame_store"]["cached_frames"], 0)
            self.assertEqual(len(m1["pass_outputs"]["CLAY"]["frames"]), 4)
            self.assertTrue(Path(m1["pass_outputs"]["CLAY"]["mp4"]).is_file())

            # 2. Warm repeat on unchanged scene: renders 0 frames (100% cache hit)!
            m2 = blockout_video_ops.render_blockout_video(scene, vl, {**base_params, "output_dir": str(out2)})
            self.assertEqual(m2["frame_store"]["rendered_frames"], 0)
            self.assertEqual(m2["frame_store"]["cached_frames"], 4)
            self.assertEqual(m2["frame_store"]["hit_rate"], 1.0)
            self.assertTrue(Path(m2["pass_outputs"]["CLAY"]["mp4"]).is_file())

            # 3. Delete 1 cached frame + corrupt 1 cached frame in FrameStore -> sparse repair renders ONLY 2!
            blobs = sorted((fstore_dir / "objects").glob("*/*.png"))
            self.assertEqual(len(blobs), 4)
            blobs[0].unlink()
            blobs[1].write_bytes(b"corrupt")
            m3 = blockout_video_ops.render_blockout_video(scene, vl, {**base_params, "output_dir": str(out3)})
            self.assertEqual(m3["frame_store"]["rendered_frames"], 2)
            self.assertEqual(m3["frame_store"]["cached_frames"], 2)
            self.assertEqual(len(m3["pass_outputs"]["CLAY"]["frames"]), 4)
            for fp in m3["pass_outputs"]["CLAY"]["frames"]:
                self.assertTrue(frame_store.verify_frame_integrity(fp)[0])


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
    res = unittest.TextTestRunner(verbosity=2).run(suite)
    if not res.wasSuccessful():
        sys.exit(1)
    print("ANGELO_V320_SEQUENCE_FARM_NLE_TEST_OK", flush=True)
