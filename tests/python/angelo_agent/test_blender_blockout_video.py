# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Real Blender 5.3 background suite for Multi-Pass 3D Blockout Reference Video Guides (Priority 1B)."""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
from pathlib import Path
import tempfile
import traceback

import addon_utils
import bpy
import numpy as np

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-blockout-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)
REPORT = OUT / "blockout-video.json"

from angelo_agent import blockout_video_ops, scene_settings, ui  # noqa: E402
from test_blender_cloth_refit import _run_program  # noqa: E402

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False


def _load_png_rgb(path):
    img = bpy.data.images.load(str(path), check_existing=False)
    try:
        w, h = img.size[0], img.size[1]
        buf = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(buf)
        return buf.reshape((h, w, 4))[..., :3]
    finally:
        bpy.data.images.remove(img)


def _build_fixture_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.frame_start = 1
    scene.frame_end = 3

    bpy.ops.mesh.primitive_cube_add(size=1.4, location=(-0.8, 0.0, 0.7))
    hero = bpy.context.active_object
    hero.name = "HeroBlock"
    hero.pass_index = 99

    bpy.ops.mesh.primitive_uv_sphere_add(radius=0.65, location=(0.9, 0.8, 0.65))
    prop = bpy.context.active_object
    prop.name = "PropSphere"

    bpy.ops.object.camera_add(location=(0.2, -5.2, 2.0), rotation=(1.22, 0.0, 0.04))
    cam = bpy.context.active_object
    cam.name = "GuideCam"
    scene.camera = cam
    return scene, hero, prop, cam


def main():
    checks = {}
    details = {}
    try:
        scene, hero, _prop, cam = _build_fixture_scene()
        saved_cam_mat = cam.matrix_world.copy()
        guide_dir = OUT / "guides_auto"
        res = blockout_video_ops.render_blockout_video(scene, bpy.context.view_layer, {
            "preset": "VIDEO_GEN_5PASS",
            "camera_move": "TURNTABLE",
            "engine": "AUTO",
            "width": 128,
            "height": 96,
            "fps": 24,
            "frame_start": 1,
            "frame_end": 3,
            "angle_deg": 35.0,
            "export_mp4": True,
            "output_dir": str(guide_dir),
        })
        details["engine_used"] = res["engine_used"]
        details["depth_bounds_m"] = res["depth_bounds_m"]

        mpath = guide_dir / "manifest.json"
        checks["manifest_written"] = mpath.is_file()
        manifest = json.loads(mpath.read_text(encoding="utf-8"))
        checks["five_passes_three_frames"] = all(
            len(manifest["pass_outputs"][p]["frames"]) == 3
            for p in ("CLAY", "COLOR_ID", "DEPTH", "CAMERA_NORMAL", "EDGE")
        )
        if getattr(bpy.app.ffmpeg, "supported", False):
            checks["mp4_videos_created"] = all(
                Path(manifest["pass_outputs"][p]["mp4"]).is_file()
                and Path(manifest["pass_outputs"][p]["mp4"]).stat().st_size > 100
                for p in ("CLAY", "COLOR_ID", "DEPTH", "CAMERA_NORMAL", "EDGE")
            )
        else:
            checks["mp4_videos_created"] = True

        clay = _load_png_rgb(manifest["pass_outputs"]["CLAY"]["frames"][0])
        cid = _load_png_rgb(manifest["pass_outputs"]["COLOR_ID"]["frames"][0])
        depth0 = _load_png_rgb(manifest["pass_outputs"]["DEPTH"]["frames"][0])
        camn0 = _load_png_rgb(manifest["pass_outputs"]["CAMERA_NORMAL"]["frames"][0])
        edge0 = _load_png_rgb(manifest["pass_outputs"]["EDGE"]["frames"][0])

        checks["clay_has_shaded_contrast"] = float(clay.max() - clay.min()) > 0.10
        # Two distinct objects -> multiple unique quantized non-black ID colors
        quant = np.rint(cid.reshape(-1, 3) * 20.0).astype(np.int32)
        fg_colors = {tuple(row) for row in quant if row.sum() > 2}
        checks["color_id_distinct_objects"] = len(fg_colors) >= 2
        checks["depth_non_zero_range"] = float(depth0.max() - depth0.min()) > 0.15
        # Corner background is black
        checks["depth_sky_masked"] = float(depth0[0, 0, 0]) < 0.02
        # Camera normal has strong camera-facing +Z pixels and black corner sky
        checks["camera_normal_valid"] = float(camn0[..., 2].max()) > 0.65 and float(camn0[0, 0, 2]) < 0.05
        # Crisp edge response present along geometry boundaries, zero in corner sky
        checks["edge_crisp_response"] = float(edge0.max()) > 0.70 and float(edge0[0, 0, 0]) < 0.05

        # Scene settings cleanly restored
        checks["scene_restored_cleanly"] = (
            scene.render.engine == "CYCLES"
            and hero.pass_index == 99
            and bpy.context.view_layer.material_override is None
            and not scene.compositor_effects
            and (cam.matrix_world.translation - saved_cam_mat.translation).length < 1e-4
        )

        # Explicitly verify Cycles CPU pass extraction path (IndexOB + Normal + Depth + Clay in 1 render)
        original_device = scene.cycles.device
        cycles_dir = OUT / "guides_cycles"
        res_c = blockout_video_ops.render_blockout_video(scene, bpy.context.view_layer, {
            "passes": ["CLAY", "COLOR_ID", "DEPTH", "CAMERA_NORMAL", "EDGE"],
            "camera_move": "SCENE_CAMERA",
            "engine": "CYCLES",
            "cycles_device": "CPU",
            "width": 96,
            "height": 72,
            "frame_start": 1,
            "frame_end": 1,
            "cycles_samples": 2,
            "export_mp4": False,
            "output_dir": str(cycles_dir),
        })
        cid_c = _load_png_rgb(res_c["pass_outputs"]["COLOR_ID"]["frames"][0])
        fg_c = {tuple(row) for row in np.rint(cid_c.reshape(-1, 3) * 20.0).astype(np.int32) if row.sum() > 2}
        checks["cycles_device_restored"] = scene.cycles.device == original_device and res_c["cycles_device"] == "CPU"
        checks["cycles_cpu_path_passes_ok"] = res_c["engine_used"] == "CYCLES" and len(fg_c) >= 2

        # Operator dry_run + staged angelo_scene_program PREVIEW/APPLY/Undo
        bpy.ops.angelo.blockout_video_render(dry_run=True, preset="VIDEO_GEN_4PASS", camera_move="DOLLY")
        window = bpy.context.window_manager.windows[0]
        scn_handle = scene_settings.scene_handle(scene)
        scn_rev = scene_settings.settings_revision(scene)
        base_prog = {
            "read_set": [{"handle": scn_handle, "revision": scn_rev}],
            "write_set": [{"handle": scn_handle, "revision": scn_rev}],
            "operations": [{
                "kind": "blockout_video_render",
                "target": scn_handle,
                "parameters": {"preset": "CLAY_AND_DEPTH", "camera_move": "ORBIT", "dry_run": True},
            }],
        }
        prev_res = _run_program(window, dict(base_prog, mode="PREVIEW"))
        checks["staged_preview_ok"] = prev_res.get("status") == "preview"
        bpy.ops.ed.undo_push(message="Before Blockout Apply")
        app_res = _run_program(window, dict(base_prog, mode="APPLY"))
        checks["staged_apply_ok"] = (
            app_res.get("status") == "committed"
            and "angelo_blockout_video_plan" in scene
        )
        bpy.ops.ed.undo()
        checks["staged_undo_restores"] = "angelo_blockout_video_plan" not in bpy.context.scene

        success = all(checks.values())
    except Exception:
        details["traceback"] = traceback.format_exc()
        success = False

    REPORT.write_text(json.dumps({"success": success, "checks": checks, "details": details}, indent=2))
    print("BLOCKOUT CHECKS:", json.dumps(checks, indent=2))
    if not success:
        print("BLOCKOUT DETAILS:", json.dumps(details, indent=2))
        sys.exit(1)
    print("ANGELO_BLOCKOUT_VIDEO_TEST_OK")


if __name__ == "__main__":
    main()
