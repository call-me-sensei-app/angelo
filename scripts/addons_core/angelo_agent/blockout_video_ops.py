# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Multi-Pass 3D Blockout Reference Video Guide exporter inside Blender 5.3."""

import ctypes
import json
import os
from pathlib import Path
import sys
import tempfile

import bpy
from mathutils import Vector
import numpy as np

from . import blockout_video_passes as vp, blockout_video_scene as bs, color_spaces, owned_paths
from .action_budget import _update_stage
from .blockout_video_spec import plan_blockout_manifest, resolve_passes
from .v300_path_guard import require_write_path


def _can_use_headless_eevee():
    """Return False on GPU-less headless Linux servers so AUTO picks CPU Cycles before EGL aborts."""
    if not getattr(bpy.app, "background", False) or not sys.platform.startswith("linux"):
        return True
    try:
        ctypes.CDLL("libEGL.so.1")
    except OSError:
        return False
    if os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"):
        return True
    return Path("/dev/nvidia0").exists() or any(Path("/dev/dri").glob("renderD*"))


def render_blockout_video(scene, view_layer, params):
    """Execute or plan Multi-Pass 3D Blockout Reference Video Guide rendering."""
    params = dict(params or {})
    passes = list(resolve_passes(params.get("preset", "CUSTOM"), params.get("passes")))
    move = str(params.get("camera_move") or "SCENE_CAMERA").upper()
    scene_start = int(scene.frame_start)
    scene_end = int(scene.frame_end)
    if params.get("frame_end") is None and move != "SCENE_CAMERA" and scene_end <= scene_start:
        scene_end = scene_start + 7
    plan = plan_blockout_manifest(params, scene_start=scene_start, scene_end=scene_end, scene_fps=int(scene.render.fps))
    if params.get("dry_run"):
        return {
            **plan,
            "dry_run": True,
            "output_dir": str(params.get("output_dir") or ""),
            "pass_outputs": {p: {"frames": [], "mp4": ""} for p in passes},
        }

    raw_out = str(params.get("output_dir") or "").strip()
    if raw_out:
        out_dir = require_write_path(raw_out)
    else:
        out_dir = Path(tempfile.mkdtemp(prefix="angelo-blockout-")).resolve()
        owned_paths.own(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    for p in passes:
        (out_dir / p.lower()).mkdir(parents=True, exist_ok=True)

    exr_dir = Path(tempfile.mkdtemp(prefix="angelo-blockout-exr-")).resolve()
    owned_paths.own(exr_dir)
    saved = bs.snapshot_scene_state(scene, view_layer)
    created_cam = created_mat = created_world = comp_ng = comp_ef = None
    created_lights = []
    cam = None
    saved_cam_mat = None

    try:
        center, radius = bs.scene_mesh_bounds(scene)
        cam = scene.camera
        if cam is None:
            cdata = bpy.data.cameras.new("__AngeloBlockoutCam__")
            cdata.lens = 42.0
            cobj = bpy.data.objects.new("__AngeloBlockoutCam__", cdata)
            scene.collection.objects.link(cobj)
            cobj.matrix_world = bs.look_at_matrix(center + Vector((0.0, -max(2.6, radius * 2.9), radius * 0.85)), center)
            scene.camera = cobj
            cam = cobj
            created_cam = (cobj, cdata)
        saved_cam_mat = cam.matrix_world.copy()

        from . import engine_runtime_evidence as ere, review_provenance
        provenance = None
        provenance_error = None
        try:
            provenance = review_provenance.capture_scene_provenance(scene, camera=cam)
        except Exception as exc:  # noqa: BLE001
            provenance_error = f"{type(exc).__name__}: {exc}"

        obj_key, palette = bs.build_color_id_groups(scene, plan["color_id_mode"])
        id_colors = {info["id"]: info["color"] for info in palette.values()}
        for obj in scene.objects:
            if obj.name in obj_key:
                info = palette[obj_key[obj.name]]
                obj.pass_index = int(info["id"])
                obj.color = (*info["color"], 1.0)

        # An explicit worker device also applies to the AUTO fallback. Leave the scene choice alone by default.
        if plan["cycles_device"] != "SCENE":
            scene.cycles.device = plan["cycles_device"]
        requested_engine = plan["engine"]
        if requested_engine == "AUTO":
            primary_engine = "BLENDER_EEVEE" if _can_use_headless_eevee() else "CYCLES"
        else:
            primary_engine = requested_engine

        created_mat = bs.create_clay_material()
        created_world = bs.ensure_clay_world(scene)
        created_lights = bs.ensure_key_fill_lights(scene, center, radius)

        scene.render.resolution_x, scene.render.resolution_y = plan["width"], plan["height"]
        scene.render.resolution_percentage = 100
        scene.render.fps, scene.render.fps_base = plan["fps"], 1.0
        scene.render.engine = primary_engine
        if primary_engine == "CYCLES":
            scene.cycles.samples = int(params.get("cycles_samples") or 8)

        need_color_id = "COLOR_ID" in passes or "EDGE" in passes
        need_color = "COLOR" in passes or "CEL" in passes
        comp_ng, comp_ef = bs.setup_exr_compositor(
            scene, view_layer, want_normal=True, want_index=(primary_engine == "CYCLES" and need_color_id),
            exr_dir=exr_dir,
        )

        fs, fe = plan["frame_start"], plan["frame_end"]
        n_frames = plan["frame_count"]
        raw_frames = []
        clay_world = scene.world
        view_layer.material_override = created_mat
        color_spaces.view_untonemapped(scene.view_settings)

        def _render_primary_frame(f):
            t = (f - fs) / max(1, fe - fs)
            scene.frame_set(f)
            cam.matrix_world = bs.camera_pose_for_t(
                move, saved_cam_mat, center, radius, t,
                params.get("angle_deg", 45.0), params.get("dolly_distance", 1.2),
            )
            view_layer.update()
            bpy.ops.render.render(write_still=False, scene=scene.name)

        try:
            _render_primary_frame(fs)
        except RuntimeError:
            if requested_engine != "AUTO" or primary_engine == "CYCLES":
                raise
            primary_engine = "CYCLES"
            scene.render.engine = "CYCLES"
            scene.cycles.samples = int(params.get("cycles_samples") or 8)
            scene.compositor_effects.remove(comp_ef)
            bpy.data.node_groups.remove(comp_ng)
            comp_ng, comp_ef = bs.setup_exr_compositor(
                scene, view_layer, want_normal=True, want_index=need_color_id, exr_dir=exr_dir,
            )
            _render_primary_frame(fs)

        def _grab_exr(name):
            p = exr_dir / f"raw_{name}.exr"
            return bs.load_image_hwc(p) if p.is_file() else None

        wb_supported = primary_engine != "CYCLES" and need_color_id
        for idx_f, f in enumerate(range(fs, fe + 1)):
            if idx_f > 0:
                _render_primary_frame(f)
            clay_rgba = _grab_exr("Image")
            depth_rgba = _grab_exr("Depth")
            normal_rgba = _grab_exr("Normal")
            index_rgba = _grab_exr("Object Index") if primary_engine == "CYCLES" else None
            cam_rot_3x3 = np.asarray(cam.matrix_world.to_3x3(), dtype=np.float32)

            wb_rgb = None
            if wb_supported:
                view_layer.material_override = None
                scene.render.engine = "BLENDER_WORKBENCH"
                scene.render.use_compositing = False
                scene.display.shading.light = "FLAT"
                scene.display.shading.color_type = "OBJECT"
                scene.display.shading.background_type = "VIEWPORT"
                scene.display.shading.background_color = (0.0, 0.0, 0.0)
                wb_path = exr_dir / f"wb_{f:04d}.png"
                scene.render.image_settings.media_type = "IMAGE"
                scene.render.image_settings.file_format = "PNG"
                scene.render.filepath = str(wb_path)
                owned_paths.vouch(wb_path, persist=False)
                bpy.ops.render.render(write_still=True, scene=scene.name)
                wb_rgb = bs.load_image_hwc(wb_path)[..., :3]
                scene.render.engine = primary_engine
                scene.render.use_compositing = True
                view_layer.material_override = created_mat

            color_rgba = None
            if need_color:
                view_layer.material_override = saved["mat_override"]
                if saved["world"] is not None:
                    scene.world = saved["world"]
                scene.view_settings.view_transform = saved["view_transform"]
                scene.view_settings.look = saved["look"]
                bpy.ops.render.render(write_still=False, scene=scene.name)
                color_rgba = _grab_exr("Image")
                scene.world = clay_world
                view_layer.material_override = created_mat
                color_spaces.view_untonemapped(scene.view_settings)

            raw_frames.append({
                "frame": f,
                "color": np.clip(color_rgba[..., :3], 0.0, 1.0) if color_rgba is not None else None,
                "clay": np.clip(clay_rgba[..., :3], 0.0, 1.0) if clay_rgba is not None else None,
                "depth": depth_rgba[..., 0] if depth_rgba is not None else None,
                "world_normal": normal_rgba[..., :3] if normal_rgba is not None else None,
                "index": index_rgba[..., 0] if index_rgba is not None else None,
                "wb_color_id": wb_rgb,
                "cam_rot": cam_rot_3x3,
            })

        near, far = params.get("depth_near"), params.get("depth_far")
        if near is None or far is None:
            g_near, g_far = vp.compute_global_depth_bounds([rf["depth"] for rf in raw_frames if rf["depth"] is not None])
            near = float(g_near if near is None else near)
            far = float(g_far if far is None else far)
        else:
            near, far = float(near), float(far)

        burn_counter = bool(params.get("burn_frame_counter", False))
        dig_tag = (provenance.get("input_digest") or "")[:8] if provenance else None

        pass_outputs = {p: {"frames": [], "mp4": ""} for p in passes}
        for i, rf in enumerate(raw_frames, start=1):
            d_hw = rf["depth"]
            if d_hw is None:
                d_hw = np.full((plan["height"], plan["width"]), float(far), dtype=np.float32)
            cam_n = (vp.world_normals_to_camera_space(rf["world_normal"], rf["cam_rot"], depth_hw=d_hw)
                     if rf["world_normal"] is not None else np.zeros(d_hw.shape + (3,), dtype=np.float32))
            cid_rgb = (vp.color_id_from_index(rf["index"], id_colors) if rf["index"] is not None
                       else (rf["wb_color_id"] if rf["wb_color_id"] is not None
                             else np.zeros(d_hw.shape + (3,), dtype=np.float32)))
            edge_rgb = vp.compute_crisp_edge_map(
                d_hw, cam_n, index_hw=rf["index"], color_id_hw3=rf["wb_color_id"],
                near=near, far=far, threshold=plan["edge_threshold"], invert=plan["edge_invert"],
            )
            cel_src = rf["color"] if rf["color"] is not None else (rf["clay"] if rf["clay"] is not None else cid_rgb)
            buffers = {
                "COLOR": rf["color"] if rf["color"] is not None else rf["clay"],
                "CLAY": rf["clay"],
                "COLOR_ID": cid_rgb,
                "CEL": ere.synthesize_cel_pass(
                    cel_src, cam_n, edge_rgb, edges_are_bright=bool(plan["edge_invert"]),
                ),
                "DEPTH": vp.normalize_linear_depth(d_hw, near, far, invert=plan["invert_depth"]),
                "CAMERA_NORMAL": cam_n,
                "EDGE": edge_rgb,
            }
            for p in passes:
                buf = buffers.get(p)
                if buf is None:
                    buf = np.zeros((plan["height"], plan["width"], 3), dtype=np.float32)
                if burn_counter:
                    buf = ere.stamp_frame_counter_rgb(buf, plan["frame_start"] + i - 1, total_frames=n_frames, digest_tag=dig_tag)
                png_p = out_dir / p.lower() / f"frame_{i:04d}.png"
                bs.save_rgb_png(png_p, buf)
                if provenance is not None and png_p.is_file():
                    png_p.write_bytes(review_provenance.embed_png_provenance(png_p.read_bytes(), provenance))
                pass_outputs[p]["frames"].append(str(png_p))

        if plan["export_mp4"] and n_frames >= 2:
            for p in passes:
                mp4_path = bs.stitch_mp4(
                    pass_outputs[p]["frames"], out_dir / f"guide_{p.lower()}.mp4",
                    plan["width"], plan["height"], plan["fps"],
                )
                pass_outputs[p]["mp4"] = mp4_path
                if mp4_path and provenance is not None:
                    sidecar = Path(mp4_path).with_suffix(".provenance.json")
                    require_write_path(sidecar).write_text(json.dumps(provenance, indent=2), encoding="utf-8")

        manifest = {
            **plan,
            "engine_used": primary_engine,
            "output_dir": str(out_dir),
            "depth_bounds_m": [near, far],
            "color_id_legend": palette,
            "pass_outputs": pass_outputs,
            "provenance": provenance,
            "provenance_error": provenance_error,
            "burn_frame_counter": burn_counter,
        }
        mpath = require_write_path(out_dir / "manifest.json")
        mpath.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        manifest["manifest_path"] = str(mpath)
        scene["angelo_blockout_video_last"] = json.dumps({"output_dir": str(out_dir), "passes": passes, "frames": n_frames})
        return manifest
    finally:
        if cam is not None and saved_cam_mat is not None and cam.name in bpy.data.objects:
            cam.matrix_world = saved_cam_mat
        bs.restore_scene_state(
            scene, view_layer, saved, created_cam, created_lights,
            created_mat, created_world, comp_ng, comp_ef,
        )
        owned_paths.remove_tree(exr_dir)


def apply_blockout_video_render(context, operation):
    """Staged kernel for ``blockout_video_render``: plans deterministically; renders post-commit if not dry_run."""
    params = dict(operation["parameters"])
    plan = plan_blockout_manifest(
        params,
        scene_start=int(context.scene.frame_start),
        scene_end=int(context.scene.frame_end),
        scene_fps=int(context.scene.render.fps),
    )
    context.extras.setdefault("v260_blockout_render_jobs", []).append({"params": params, "plan": plan})
    context.scene["angelo_blockout_video_plan"] = json.dumps(plan)
    _update_stage(context)
    return {"planned": True, "dry_run": bool(params.get("dry_run")), **plan}


def commit_blockout_video_renders(stage, live_scene, undo_journal=None):
    jobs = stage.extras.get("v260_blockout_render_jobs") or ()
    if not jobs:
        return ()
    had_prop = "angelo_blockout_video_plan" in live_scene
    prev_prop = str(live_scene["angelo_blockout_video_plan"]) if had_prop else None
    sc_name = live_scene.name
    if undo_journal is not None:
        def _rollback(sn=sc_name, hp=had_prop, pv=prev_prop):
            sc = bpy.data.scenes.get(sn)
            if sc is None:
                return
            if hp:
                sc["angelo_blockout_video_plan"] = pv
            elif "angelo_blockout_video_plan" in sc:
                del sc["angelo_blockout_video_plan"]
        undo_journal.append(_rollback)
    layer = bpy.context.view_layer
    results = []
    for item in jobs:
        live_scene["angelo_blockout_video_plan"] = json.dumps(item["plan"])
        if not item["params"].get("dry_run"):
            results.append(render_blockout_video(live_scene, layer, item["params"]))
        else:
            results.append(dict(item["plan"], dry_run=True))
    return tuple(results)
