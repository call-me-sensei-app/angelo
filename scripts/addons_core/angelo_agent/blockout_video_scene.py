# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Scene setup, state snapshot/restore, compositor rig, and VSE MP4 encoding for Blockout Video Guides."""

import math
import os
from pathlib import Path

import bpy
from mathutils import Matrix, Vector
import numpy as np

from . import blockout_video_passes as vp, color_spaces
from .owned_paths import vouch


def scene_mesh_bounds(scene):
    pts = []
    for obj in scene.objects:
        if obj.type not in {"MESH", "CURVE", "SURFACE", "FONT", "GPENCIL"}:
            continue
        mw = obj.matrix_world
        for corner in obj.bound_box:
            pts.append(mw @ Vector(corner))
    if not pts:
        return Vector((0.0, 0.0, 0.0)), 2.5
    lo = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
    hi = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
    center = 0.5 * (lo + hi)
    radius = max(0.5, 0.5 * (hi - lo).length)
    return center, radius


def look_at_matrix(eye, target):
    direction = target - eye
    if direction.length < 1e-6:
        direction = Vector((0.0, 1.0, 0.0))
    mat = direction.to_track_quat("-Z", "Y").to_matrix().to_4x4()
    mat.translation = eye
    return mat


def build_color_id_groups(scene, mode):
    mode_u = str(mode or "OBJECT").upper()
    names = []
    obj_key = {}
    for obj in sorted(scene.objects, key=lambda o: o.name):
        if obj.type not in {"MESH", "CURVE", "SURFACE", "FONT"}:
            continue
        if mode_u == "COLLECTION":
            cols = [c.name for c in obj.users_collection]
            key = sorted(cols)[0] if cols else obj.name
        elif mode_u == "MATERIAL":
            mats = [m.name for m in obj.data.materials if m is not None] if hasattr(obj.data, "materials") else []
            key = mats[0] if mats else obj.name
        else:
            key = obj.name
        obj_key[obj.name] = key
        names.append(key)
    return obj_key, vp.assign_id_palette(names)


def camera_pose_for_t(move, base_mat, target, radius, t, angle_deg, dolly_dist):
    move_u = str(move or "SCENE_CAMERA").upper()
    if move_u == "SCENE_CAMERA":
        return base_mat
    base_pos = base_mat.translation.copy()
    rel = base_pos - target
    if rel.length < 0.1:
        rel = Vector((0.0, -max(2.0, radius * 2.8), radius * 0.9))
    rad = math.radians(float(angle_deg) * t)
    if move_u in {"TURNTABLE", "ORBIT"}:
        eye = target + (Matrix.Rotation(rad, 3, "Z") @ rel)
        if move_u == "ORBIT":
            eye.z += math.sin(t * math.pi) * radius * 0.25
        return look_at_matrix(eye, target)
    if move_u == "DOLLY":
        fwd = (target - base_pos).normalized()
        return look_at_matrix(base_pos + fwd * (float(dolly_dist) * (t - 0.5)), target)
    if move_u == "CRANE":
        eye = base_pos + Vector((0.0, 0.0, float(dolly_dist) * (t - 0.5) * 1.1))
        rot_z = Matrix.Rotation(math.radians(float(angle_deg) * 0.35 * (t - 0.5)), 3, "Z")
        return look_at_matrix(target + (rot_z @ (eye - target)), target)
    return base_mat


def create_clay_material():
    mat = bpy.data.materials.new("__AngeloBlockoutClay__")
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Base Color"].default_value = (0.64, 0.64, 0.66, 1.0)
    bsdf.inputs["Roughness"].default_value = 0.68
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return mat


def ensure_clay_world(scene):
    world = bpy.data.worlds.new("__AngeloBlockoutWorld__")
    world.use_nodes = True
    bg = world.node_tree.nodes.get("Background")
    if bg is not None:
        bg.inputs["Color"].default_value = (0.04, 0.045, 0.055, 1.0)
        bg.inputs["Strength"].default_value = 0.85
    scene.world = world
    return world


def ensure_key_fill_lights(scene, target, radius):
    if any(o.type == "LIGHT" and not o.hide_render for o in scene.objects):
        return []
    created = []
    d = max(3.0, radius * 3.0)
    for name, pos, energy in (
        ("__AngeloClayKey__", target + Vector((d * 0.7, -d * 0.7, d * 0.9)), 180.0),
        ("__AngeloClayRim__", target + Vector((-d * 0.8, d * 0.8, d * 0.6)), 90.0),
    ):
        ldata = bpy.data.lights.new(name, type="AREA")
        ldata.energy = energy
        ldata.size = max(1.0, radius)
        lobj = bpy.data.objects.new(name, ldata)
        scene.collection.objects.link(lobj)
        lobj.matrix_world = look_at_matrix(pos, target)
        created.append((lobj, ldata))
    return created


def load_image_hwc(path):
    img = bpy.data.images.load(str(path), check_existing=False)
    try:
        w, h = img.size[0], img.size[1]
        buf = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(buf)
        return buf.reshape((h, w, 4))
    finally:
        bpy.data.images.remove(img)


def save_rgb_png(path, rgb_hw3):
    h, w, _ = rgb_hw3.shape
    img = bpy.data.images.new("__AngeloSaveTmp__", width=w, height=h, alpha=False, float_buffer=False)
    try:
        color_spaces.mark_srgb(img.colorspace_settings)
        img.pixels.foreach_set(vp.rgba_pixels_from_rgb(rgb_hw3))
        img.file_format = "PNG"
        img.filepath_raw = str(path)
        vouch(path, persist=False)
        img.save()
    finally:
        bpy.data.images.remove(img)


def stitch_mp4(png_paths, dest_mp4, width, height, fps):
    if len(png_paths) < 2:
        return ""
    # Fast zero-Blender hardware-accelerated FFmpeg stitch (VideoToolbox/NVENC/QSV) when available.
    if os.environ.get("ANGELO_BLOCKOUT_FAST_FFMPEG", "1").strip().lower() not in {"0", "false", "off"}:
        try:
            from . import video_conform_ffmpeg as vff

            ff_bin = vff.find_ffmpeg_binary("ffmpeg")
            if ff_bin:
                vouch(dest_mp4, persist=False)
                res = vff.encode_image_sequence(
                    png_paths,
                    dest_mp4,
                    width=int(width),
                    height=int(height),
                    fps=int(fps),
                    codec="h264",
                    crf=18,
                    ffmpeg_bin=ff_bin,
                )
                if res.get("path") and Path(res["path"]).is_file():
                    return str(res["path"])
        except Exception:  # noqa: BLE001 - fall back seamlessly to Blender's built-in VSE encoder.
            pass
    if not getattr(bpy.app.ffmpeg, "supported", False):
        return ""
    enc_scene = bpy.data.scenes.new("__AngeloBlockoutEncode__")
    try:
        render = enc_scene.render
        render.resolution_x, render.resolution_y, render.resolution_percentage = int(width), int(height), 100
        editor = enc_scene.sequence_editor_create()
        strip = editor.strips.new_image("guide", str(png_paths[0]), 1, 1, fit_method="STRETCH")
        for fp in png_paths[1:]:
            strip.elements.append(Path(fp).name)
        color_spaces.mark_srgb(strip.colorspace_settings)
        enc_scene.frame_start, enc_scene.frame_end = 1, len(png_paths)
        render.fps, render.fps_base = int(fps), 1.0
        render.use_sequencer, render.use_compositing = True, False
        if hasattr(render, "compositor_device"):
            render.compositor_device = "CPU"
        color_spaces.view_untonemapped(enc_scene.view_settings)
        enc_scene.view_settings.look = "None"
        enc_scene.view_settings.exposure, enc_scene.view_settings.gamma = 0.0, 1.0
        color_spaces.mark_srgb(enc_scene.sequencer_colorspace_settings)
        image = render.image_settings
        image.media_type, image.file_format = "VIDEO", "FFMPEG"
        ffmpeg = render.ffmpeg
        ffmpeg.format, ffmpeg.codec, ffmpeg.audio_codec = "MPEG4", "H264", "NONE"
        ffmpeg.constant_rate_factor, ffmpeg.ffmpeg_preset = "HIGH", "GOOD"
        ffmpeg.gopsize = max(1, int(fps))
        render.use_file_extension = True
        render.filepath = str(dest_mp4).replace("{", "{{").replace("}", "}}")
        vouch(dest_mp4, persist=False)
        bpy.ops.render.render(animation=True, scene=enc_scene.name)
        actual = Path(render.frame_path(frame=enc_scene.frame_start))
        return str(actual) if actual.is_file() else (str(dest_mp4) if Path(dest_mp4).is_file() else "")
    finally:
        bpy.data.scenes.remove(enc_scene, do_unlink=True)


def setup_exr_compositor(scene, view_layer, want_normal, want_index, exr_dir):
    view_layer.use_pass_z = True
    view_layer.use_pass_normal = bool(want_normal)
    view_layer.use_pass_object_index = bool(want_index)
    scene.render.use_compositing = True
    if hasattr(scene.render, "compositor_device"):
        # Pure FileOutput EXR readout needs no GPU; CPU compositor avoids EGL/Vulkan aborts on CPU-only headless servers.
        scene.render.compositor_device = "CPU"
    ng = bpy.data.node_groups.new("__AngeloBlockoutComp__", "CompositorNodeTree")
    ng.interface.new_socket(name="Image", in_out="OUTPUT", socket_type="NodeSocketColor")
    ef = scene.compositor_effects.new(name="__AngeloBlockoutComp__")
    ef.node_group = ng
    rl = ng.nodes.new("CompositorNodeRLayers")
    gout = ng.nodes.new("NodeGroupOutput")
    ng.links.new(rl.outputs["Image"], gout.inputs[0])
    fo = ng.nodes.new("CompositorNodeOutputFile")
    fo.directory = str(exr_dir)
    fo.file_name = "raw_"
    fo.format.media_type = "IMAGE"
    fo.format.file_format = "OPEN_EXR"
    fo.format.color_depth = "32"
    fo.format.color_mode = "RGBA"
    fo.file_output_items.clear()
    for sock_name, kind in (("Image", "RGBA"), ("Depth", "FLOAT"), ("Normal", "RGBA"), ("Object Index", "FLOAT")):
        if sock_name in rl.outputs:
            item = fo.file_output_items.new(kind, sock_name)
            ng.links.new(rl.outputs[sock_name], fo.inputs[item.name])
    return ng, ef


def snapshot_scene_state(scene, view_layer):
    return {
        "engine": scene.render.engine,
        "res_x": scene.render.resolution_x,
        "res_y": scene.render.resolution_y,
        "res_pct": scene.render.resolution_percentage,
        "fps": scene.render.fps,
        "fps_base": scene.render.fps_base,
        "filepath": scene.render.filepath,
        "file_format": scene.render.image_settings.file_format,
        "media_type": scene.render.image_settings.media_type,
        "use_comp": scene.render.use_compositing,
        "comp_device": getattr(scene.render, "compositor_device", None),
        "camera": scene.camera,
        "frame_current": scene.frame_current,
        "world": scene.world,
        "mat_override": view_layer.material_override,
        "use_pass_z": view_layer.use_pass_z,
        "use_pass_normal": view_layer.use_pass_normal,
        "use_pass_obj_idx": view_layer.use_pass_object_index,
        "view_transform": scene.view_settings.view_transform,
        "look": scene.view_settings.look,
        "shading_light": scene.display.shading.light,
        "shading_color": scene.display.shading.color_type,
        "bg_type": scene.display.shading.background_type,
        "bg_color": tuple(scene.display.shading.background_color),
        "obj_pass_idx": {o.name: o.pass_index for o in scene.objects},
        "obj_colors": {o.name: tuple(o.color) for o in scene.objects},
        "cycles_device": scene.cycles.device if hasattr(scene, "cycles") else None,
        "samples": int(scene.cycles.samples) if hasattr(scene, "cycles") else 8,
    }


def restore_scene_state(scene, view_layer, saved, created_cam, created_lights, created_mat, created_world, comp_ng, comp_ef):
    if comp_ef is not None:
        try:
            scene.compositor_effects.remove(comp_ef)
        except Exception:
            pass
    if comp_ng is not None:
        try:
            bpy.data.node_groups.remove(comp_ng)
        except Exception:
            pass
    if scene.render.engine != saved["engine"]:
        scene.render.engine = saved["engine"]
    scene.render.resolution_x = saved["res_x"]
    scene.render.resolution_y = saved["res_y"]
    scene.render.resolution_percentage = saved["res_pct"]
    scene.render.fps = saved["fps"]
    scene.render.fps_base = saved["fps_base"]
    scene.render.filepath = saved["filepath"]
    scene.render.image_settings.media_type = saved["media_type"]
    scene.render.image_settings.file_format = saved["file_format"]
    scene.render.use_compositing = saved["use_comp"]
    if saved.get("comp_device") is not None and hasattr(scene.render, "compositor_device"):
        scene.render.compositor_device = saved["comp_device"]
    scene.camera = saved["camera"]
    scene.world = saved["world"]
    view_layer.material_override = saved["mat_override"]
    view_layer.use_pass_z = saved["use_pass_z"]
    view_layer.use_pass_normal = saved["use_pass_normal"]
    view_layer.use_pass_object_index = saved["use_pass_obj_idx"]
    scene.view_settings.view_transform = saved["view_transform"]
    scene.view_settings.look = saved["look"]
    scene.display.shading.light = saved["shading_light"]
    scene.display.shading.color_type = saved["shading_color"]
    scene.display.shading.background_type = saved["bg_type"]
    scene.display.shading.background_color = saved["bg_color"]
    if hasattr(scene, "cycles"):
        scene.cycles.samples = saved["samples"]
        if saved["cycles_device"] is not None and scene.cycles.device != saved["cycles_device"]:
            scene.cycles.device = saved["cycles_device"]
    for obj in scene.objects:
        if obj.name in saved["obj_pass_idx"]:
            obj.pass_index = saved["obj_pass_idx"][obj.name]
        if obj.name in saved["obj_colors"]:
            obj.color = saved["obj_colors"][obj.name]
    if created_cam is not None:
        cobj, cdata = created_cam
        bpy.data.objects.remove(cobj, do_unlink=True)
        bpy.data.cameras.remove(cdata, do_unlink=True)
    for lobj, ldata in created_lights:
        bpy.data.objects.remove(lobj, do_unlink=True)
        bpy.data.lights.remove(ldata, do_unlink=True)
    if created_mat is not None:
        bpy.data.materials.remove(created_mat, do_unlink=True)
    if created_world is not None:
        bpy.data.worlds.remove(created_world, do_unlink=True)
    scene.frame_set(saved["frame_current"])
