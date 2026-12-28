# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host tests for Angelo v4.0.0 render-loop view upgrades:

1. ``rendered.target_region`` camera-space projection (perspective & ortho near/far clipping,
   two-floor outward rounding, visibility consistency, no camera leak on region looks).
2. ``rendered.change`` consecutive-look pixel diff witness (full matching key including device
   and draft flags, colour-management edits included, changed_region full-frame mapping,
   invalidation on ``view_cache.clear()``).
3. ``FINISHED_IMAGE`` animation job strips (``image`` + ``frames`` validation, default 1024
   resolution, ``on_grid`` missing frames, decoded-pixel duplicates, flat vs transparent frames,
   mixed sizes, ``region`` + ``file`` support, deadline truncation, and ``request_path`` receipt
   classification).
"""

import suite_isolation  # noqa: F401  First: never see a real provider login.

import math
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import picture_fakes  # noqa: E402
from rendered_view_case import GREY, LOOK, RED, LookCase  # noqa: E402
from angelo_agent import request_path, view_cache, view_framing, view_job_strip, view_spec  # noqa: E402
from angelo_agent.job_store import new_record  # noqa: E402


def _persp_camera(loc=(0.0, 0.0, 5.0), lens=50.0, aspect=16 / 9, clip_start=0.1, clip_end=100.0):
    near = clip_start
    half_w = 36.0 / 2.0 * near / lens
    half_h = half_w / aspect
    pm = view_framing.perspective_projection(half_w, half_h, near, clip_end)
    world = [
        [1.0, 0.0, 0.0, loc[0]],
        [0.0, 1.0, 0.0, loc[1]],
        [0.0, 0.0, 1.0, loc[2]],
        [0.0, 0.0, 0.0, 1.0],
    ]
    vm = [
        [1.0, 0.0, 0.0, -loc[0]],
        [0.0, 1.0, 0.0, -loc[1]],
        [0.0, 0.0, 1.0, -loc[2]],
        [0.0, 0.0, 0.0, 1.0],
    ]
    return {"projection": "PERSPECTIVE", "source": "SCENE_CAMERA", "matrix_world": world,
            "view_matrix": vm, "projection_matrix": pm, "aspect": aspect,
            "details": {"clip_start": clip_start, "clip_end": clip_end}}


def _ortho_camera(loc=(0.0, 0.0, 5.0), ortho_scale=6.0, aspect=16 / 9, clip_start=0.1, clip_end=100.0):
    half_w = ortho_scale / 2.0
    half_h = half_w / aspect
    pm = view_framing.orthographic_clip_projection(half_w, half_h, clip_start, clip_end)
    world = [
        [1.0, 0.0, 0.0, loc[0]],
        [0.0, 1.0, 0.0, loc[1]],
        [0.0, 0.0, 1.0, loc[2]],
        [0.0, 0.0, 0.0, 1.0],
    ]
    vm = [
        [1.0, 0.0, 0.0, -loc[0]],
        [0.0, 1.0, 0.0, -loc[1]],
        [0.0, 0.0, 1.0, -loc[2]],
        [0.0, 0.0, 0.0, 1.0],
    ]
    return {"projection": "ORTHOGRAPHIC", "source": "SCENE_CAMERA", "matrix_world": world,
            "view_matrix": vm, "projection_matrix": pm, "aspect": aspect,
            "details": {"clip_start": clip_start, "clip_end": clip_end}}


def _box_corners(center, half):
    cx, cy, cz = center
    hx, hy, hz = half
    return [
        (cx - hx, cy - hy, cz - hz),
        (cx + hx, cy - hy, cz - hz),
        (cx + hx, cy + hy, cz - hz),
        (cx - hx, cy + hy, cz - hz),
        (cx - hx, cy - hy, cz + hz),
        (cx + hx, cy - hy, cz + hz),
        (cx + hx, cy + hy, cz + hz),
        (cx - hx, cy + hy, cz + hz),
    ]


class ProjectionTests(unittest.TestCase):
    def test_tiny_targets_always_satisfy_check_region_and_pixel_floor(self):
        cam = _persp_camera()
        for res in ((1920, 1080), (640, 360), (320, 180)):
            for pos in ((0.0, 0.0, 0.0), (1.2, 0.6, 0.0), (-1.4, -0.7, 0.0)):
                box = _box_corners(pos, (0.002, 0.002, 0.002))
                reg = view_framing.project_points_to_region(box, cam, res, margin=0.0, target_resolution=512)
                self.assertIsNotNone(reg, f"expected valid region for {res} at {pos}")
                # Must pass view_spec.check_region without rounding below MIN_REGION (Opus bug #9).
                checked = view_spec.check_region(reg)
                self.assertEqual(checked, reg)
                self.assertGreaterEqual(round((reg[2] - reg[0]) * res[0]), 8)
                self.assertGreaterEqual(round((reg[3] - reg[1]) * res[1]), 8)

    def test_orthographic_camera_rejects_objects_behind_camera(self):
        # Camera at z=5 looking down -Z (clip_start=0.1 -> visible z <= 4.9).
        ortho = _ortho_camera(loc=(0.0, 0.0, 5.0), clip_start=0.1, clip_end=50.0)
        behind = _box_corners((0.0, 0.0, 8.0), (0.5, 0.5, 0.5))
        self.assertIsNone(view_framing.project_points_to_region(behind, ortho, (1920, 1080)),
                          "Opus bug #10: objects behind an orthographic camera must not count as visible")
        past_far = _box_corners((0.0, 0.0, -60.0), (0.5, 0.5, 0.5))
        self.assertIsNone(view_framing.project_points_to_region(past_far, ortho, (1920, 1080)))
        in_front = _box_corners((0.0, 0.0, 0.0), (0.5, 0.5, 0.5))
        reg = view_framing.project_points_to_region(in_front, ortho, (1920, 1080))
        self.assertIsNotNone(reg)
        self.assertEqual(view_spec.check_region(reg), reg)

    def test_perspective_clips_straddling_near_plane_and_rejects_offscreen(self):
        cam = _persp_camera(loc=(0.0, 0.0, 5.0), clip_start=0.5)
        behind = _box_corners((0.0, 0.0, 7.0), (0.5, 0.5, 0.5))
        self.assertIsNone(view_framing.project_points_to_region(behind, cam, (1920, 1080)))
        offscreen = _box_corners((50.0, 0.0, 0.0), (0.5, 0.5, 0.5))
        self.assertIsNone(view_framing.project_points_to_region(offscreen, cam, (1920, 1080)))
        straddling = _box_corners((0.0, 0.0, 4.6), (0.3, 0.3, 1.0))
        reg = view_framing.project_points_to_region(straddling, cam, (1920, 1080))
        self.assertIsNotNone(reg)
        self.assertEqual(view_spec.check_region(reg), reg)


class RenderedChangeAndTargetRegionTests(LookCase):
    def setUp(self):
        super().setUp()
        self.cam = _persp_camera()
        self.capture = sys.modules["angelo_agent.view_capture"]
        self.cam_patch = patch.object(self.capture, "_scene_camera", lambda window, epoch, resolution: self.cam)
        self.cam_patch.start()
        self.addCleanup(self.cam_patch.stop)

    def test_consecutive_looks_emit_change_and_changed_region(self):
        _p1, first = self.run_look()
        self.assertNotIn("change", first["rendered"], "first look has no baseline")

        # Second identical look -> identical=True, no changed_region.
        _p2, second = self.run_look()
        ch = second["rendered"]["change"]
        self.assertTrue(ch["identical"])
        self.assertEqual((ch["changed_pixels"], ch["changed_pct"], ch["max_abs_diff"]), (0, 0.0, 0))
        self.assertEqual(ch["previous_view_id"], first["views"][0]["view_id"])
        self.assertNotIn("changed_region", ch)
        self.assertIn("Pixels are identical to the previous look.", second["note"])

        # Third look with a localized edit -> changed_region covers it and passes check_region.
        def paint_patch(width, height):
            rows = np.full((height, width, 4), GREY, dtype=np.uint8)
            rows[20:80, 100:220] = RED
            return rows

        orig_end = self.blender.end

        def end_with_patch(written=True):
            if written:
                w, h = self.blender.scene.render.resolution_x, self.blender.scene.render.resolution_y
                # Respect crop size as fakes.Blender.end does.
                if self.blender.scene.render.use_border and self.blender.scene.render.use_crop_to_border:
                    r = self.blender.scene.render
                    w = max(1, round((r.border_max_x - r.border_min_x) * w))
                    h = max(1, round((r.border_max_y - r.border_min_y) * h))
                self.blender.write(picture_fakes.png_bytes(paint_patch(w, h)))
            self.blender.progress = None

        self.blender.end = end_with_patch
        try:
            _p3, third = self.run_look()
        finally:
            self.blender.end = orig_end

        ch3 = third["rendered"]["change"]
        self.assertFalse(ch3["identical"])
        self.assertGreater(ch3["changed_pixels"], 5000)
        self.assertGreater(ch3["max_abs_diff"], 100)
        self.assertIn("changed_region", ch3)
        self.assertEqual(view_spec.check_region(ch3["changed_region"]), ch3["changed_region"])
        self.assertIn("% of pixels changed vs the previous look", third["note"])

    def test_one_lsb_gpu_rounding_reports_no_pixels_beyond_rounding(self):
        _p1, _first = self.run_look()
        self.blender.scene.pixels = (
            min(255, GREY[0] + 1), GREY[1], GREY[2], GREY[3],
        )
        _p2, second = self.run_look()
        ch = second["rendered"]["change"]
        self.assertFalse(ch["identical"])
        self.assertEqual((ch["changed_pixels"], ch["changed_pct"], ch["max_abs_diff"]), (0, 0.0, 1))
        self.assertNotIn("changed_region", ch)
        self.assertIn("No pixels changed beyond 8-bit rounding vs the previous look (max diff 1).", second["note"])

    def test_view_transform_edit_is_witnessed_while_key_mismatches_withhold_change(self):
        _p1, first = self.run_look()
        # Changing view_transform / exposure IS an edit whose effect should be compared.
        self.blender.scene.view_settings.values["exposure"] = 1.0
        self.blender.scene.pixels = RED
        _p2, after_exposure = self.run_look()
        self.assertIn("change", after_exposure["rendered"])
        self.assertFalse(after_exposure["rendered"]["change"]["identical"])

        # Changing sample count must withhold change (Opus 32-vs-24 finding).
        self.blender.scene.cycles.samples = 16
        _p3, after_samples = self.run_look()
        self.assertNotIn("change", after_samples["rendered"])

        # Changing camera must withhold change.
        self.cam = _persp_camera(loc=(1.0, 0.0, 5.0))
        _p4, after_cam = self.run_look()
        self.assertNotIn("change", after_cam["rendered"])

        # view_cache.clear() (Undo/load) invalidates baseline.
        view_cache.clear()
        _p5, after_clear = self.run_look()
        self.assertNotIn("change", after_clear["rendered"])

        # Partial timed-out look must withhold change and drop stale baseline.
        pending = self.begin()
        self.blender.progress = 0.5
        self.manager.poll()
        self.clock.now += 130.0
        self.manager.poll()
        self.blender.end()
        self.manager.poll()
        partial = pending.poll()
        self.assertFalse(partial["rendered"]["complete"])
        self.assertNotIn("change", partial["rendered"])
        _p6, after_partial = self.run_look()
        self.assertNotIn("change", after_partial["rendered"])

    def test_region_look_matches_without_leaking_camera_and_projects_target_region(self):
        obj = SimpleNamespace(name="Hero", visible_get=lambda view_layer=None: True, hide_render=False)
        box = _box_corners((0.0, 0.0, 0.0), (0.5, 0.5, 0.5))
        with patch.object(self.capture, "_targets", lambda window, handles: ([obj], [{"object": handles[0]}])), \
             patch.object(self.capture, "_framing_points", lambda window, objects: (box, False)):
            _p1, whole = self.run_look(targets=["doc:object:hero"])
        treg = whole["rendered"].get("target_region")
        self.assertIsNotNone(treg)
        self.assertEqual(view_spec.check_region(treg), treg)

        # Hidden-in-render mismatch omits target_region without failing the look.
        hidden_obj = SimpleNamespace(name="Ghost", visible_get=lambda view_layer=None: True, hide_render=True)
        with patch.object(self.capture, "_targets", lambda window, handles: ([hidden_obj], [{"object": handles[0]}])):
            _p_h, hidden_res = self.run_look(targets=["doc:object:ghost"])
        self.assertNotIn("target_region", hidden_res["rendered"])

        # Consecutive region looks compare pixels without leaking camera into view["camera"] or view_cache.cameras.
        view_cache.clear()
        _pr1, r1 = self.run_look(region=[0.25, 0.25, 0.75, 0.75])
        self.assertEqual(r1["views"][0]["camera"], {"source": "SCENE_CAMERA"})
        self.assertEqual(len(view_cache.cameras), 0)
        self.blender.scene.pixels = RED
        _pr2, r2 = self.run_look(region=[0.25, 0.25, 0.75, 0.75])
        self.assertEqual(r2["views"][0]["camera"], {"source": "SCENE_CAMERA"})
        self.assertIn("change", r2["rendered"])
        ch = r2["rendered"]["change"]
        self.assertFalse(ch["identical"])
        # changed_region from a sub-region must map back into full-frame bounds around [0.25, 0.25, 0.75, 0.75].
        creg = ch["changed_region"]
        self.assertGreaterEqual(creg[0], 0.20)
        self.assertLessEqual(creg[2], 0.80)


class JobStripTests(LookCase):
    def _write_frame(self, folder, frame, rgba, size=(160, 90), filename=None):
        if callable(rgba):
            arr = np.zeros((size[1], size[0], 4), dtype=np.uint8)
            rgba(arr)
        else:
            arr = np.full((size[1], size[0], 4), rgba, dtype=np.uint8)
        p = folder / (filename or ("frame_%04d.png" % frame))
        p.write_bytes(picture_fakes.png_bytes(arr))
        return p

    def _plant_anim(self, folder, *, status="done", frames_range=(1, 4), step=1, outputs=None):
        store = self.manager.store
        rec = new_record(store.allocate(), self.controller.state["id"], "",
                         {"kind": "RENDER_ANIMATION", "output": "renders/" + folder.name}, now=1.0)
        rec["status"] = status
        rec["detail"] = {"output_path": str(folder), "engine": "CYCLES", "samples": 32,
                         "frames": list(frames_range), "frame_step": step}
        if outputs is not None:
            rec["receipt"] = {"output": "renders/" + folder.name, "outputs": outputs}
        else:
            rec["receipt"] = {"output": "renders/" + folder.name}
        store.add(rec)
        return rec["id"]

    def test_validation_contract_for_job_strips(self):
        # Job strip validates and defaults resolution to 1024.
        ok = view_spec.validate_view("angelo_view", {
            "views": ["SCENE_CAMERA"], "shading": "RENDERED", "image": "j3", "frames": [1, 2, 3],
        })
        self.assertEqual((ok["resolution"], ok["frames"]), (1024, [1, 2, 3]))
        ok_last = view_spec.validate_view("angelo_view", {
            "views": ["SCENE_CAMERA"], "shading": "RENDERED", "image": "LAST_JOB", "frames": [1, 4],
            "region": [0.1, 0.1, 0.5, 0.5], "file": "shot_####.png",
        })
        self.assertEqual(ok_last["frames"], [1, 4])

        # Refusals: frame+frames, pass suffix, non-job image, RENDERED without image.
        for bad, pat in (
            ({"views": ["SCENE_CAMERA"], "shading": "RENDERED", "image": "j3", "frame": 1, "frames": [1, 2]}, "not both"),
            ({"views": ["SCENE_CAMERA"], "shading": "RENDERED", "image": "j3:Depth", "frames": [1, 2]}, "suffix"),
            ({"views": ["SCENE_CAMERA"], "shading": "RENDERED", "image": "RENDER_RESULT", "frames": [1, 2]}, "RENDER_ANIMATION"),
            ({"views": ["SCENE_CAMERA"], "shading": "RENDERED", "frames": [1, 2]}, "viewport look"),
        ):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, pat):
                view_spec.validate_view("angelo_view", bad)

    def test_job_strip_facts_missing_duplicates_flat_transparent_and_receipt_class(self):
        import angelo_agent.view_finished as vf
        import angelo_agent.job_ui as job_ui

        shot = Path(self.temp.name).resolve() / "shot"
        shot.mkdir()
        # Frame 1 & 2: identical gradient (adjacent on-grid duplicate, non-flat).
        def grad(arr):
            arr[..., 0] = np.linspace(10, 220, arr.shape[1], dtype=np.uint8)[None, :]
            arr[..., 1] = 80
            arr[..., 2] = 120
            arr[..., 3] = 255
        self._write_frame(shot, 1, grad)
        self._write_frame(shot, 2, grad)
        # Frame 3: flat dark grey (opaque, range 0).
        self._write_frame(shot, 3, (40, 40, 40, 255))
        # Frame 4: fully transparent (must be flagged fully_transparent, NOT flat despite checkerboard!).
        self._write_frame(shot, 4, (0, 0, 0, 0))
        # Frame 5: missing on disk (job grid is 1..5).
        job_id = self._plant_anim(shot, frames_range=(1, 5), step=1)
        job_ui.output_path = lambda rec: Path(rec["detail"]["output_path"])

        checked = view_spec.validate_view("angelo_view", {
            "views": ["SCENE_CAMERA"], "shading": "RENDERED", "image": job_id, "frames": [1, 2, 3, 4, 5],
        })
        result = vf.finished_image(self.blender.window, checked, self.references, self.controller)

        view = result["views"][0]
        self.assertEqual((view["framing"], result["coverage"]), ("FINISHED_IMAGE", "FINISHED_IMAGE"))
        self.assertEqual((view["frames"], view["grid"]), ([1, 2, 3, 4, 5], [3, 2]))
        strip = result["rendered"]["strip"]
        self.assertEqual(strip["identical_adjacent_pairs"], [[1, 2]])
        self.assertEqual(strip["flat_frames"], [3])
        self.assertEqual(strip["fully_transparent_frames"], [4])
        self.assertEqual(strip["missing_frames"], [5])
        self.assertEqual((strip["job_missing_frame_count"], strip["job_missing_frames"]), (1, [5]))
        self.assertEqual(len(strip["per_frame"]), 4)
        self.assertNotIn("flicker", result["note"].lower())
        self.assertIn("missing 1 on-grid frame(s) on disk: 5", result["note"])

        # Off-grid frame is refused cleanly.
        off = view_spec.validate_view("angelo_view", {
            "views": ["SCENE_CAMERA"], "shading": "RENDERED", "image": job_id, "frames": [1, 9],
        })
        with self.assertRaisesRegex(RuntimeError, "outside job"):
            vf.finished_image(self.blender.window, off, self.references, self.controller)

        # PathFacts must classify FINISHED_IMAGE strips as existing (capture_edits=None), NOT CURRENT_FRAMINGS!
        tracker = request_path.PathFacts()
        tracker.tool("angelo_view", {"views": ["SCENE_CAMERA"], "shading": "RENDERED", "image": job_id, "frames": [1, 2, 3, 4, 5]}, result)
        known = tracker._known[view["id"]]
        self.assertIsNone(known[2], "FINISHED_IMAGE job strip must never be receipted as a live capture")

    def test_mixed_frame_sizes_and_timeout_produce_clean_strip(self):
        import angelo_agent.view_finished as vf
        import angelo_agent.job_ui as job_ui

        shot = Path(self.temp.name).resolve() / "mixed"
        shot.mkdir()
        self._write_frame(shot, 1, (200, 50, 50, 255), size=(160, 90))
        self._write_frame(shot, 2, (50, 200, 50, 255), size=(120, 90))
        self._write_frame(shot, 3, (50, 50, 200, 255), size=(160, 90))
        job_id = self._plant_anim(shot, frames_range=(1, 3), step=1)
        job_ui.output_path = lambda rec: Path(rec["detail"]["output_path"])

        checked = view_spec.validate_view("angelo_view", {
            "views": ["SCENE_CAMERA"], "shading": "RENDERED", "image": job_id, "frames": [1, 2, 3],
        })
        res = vf.finished_image(self.blender.window, checked, self.references, self.controller)
        self.assertTrue(res["rendered"]["strip"].get("mixed_sizes"))

        with patch.object(view_job_strip, "JOB_STRIP_SECONDS", 0.0):
            trunc = vf.finished_image(self.blender.window, checked, self.references, self.controller)
        self.assertEqual(trunc["rendered"]["strip"]["missing_frames"], [2, 3])
        self.assertEqual([u["code"] for u in trunc["uncertainty"]], ["strip_truncated"])


if __name__ == "__main__":
    unittest.main()
