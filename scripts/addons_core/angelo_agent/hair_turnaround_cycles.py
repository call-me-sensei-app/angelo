# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Isolated disposable-scene Cycles orthographic renderer for per-angle turnaround comparison.

Renders strictly the requested target and context meshes inside a temporary scene with a neutral
studio world and key light so user scene settings (``media_type="VIDEO"``, ``use_border``,
compositor, sequencer, extra floor/body objects) never interfere or get mutated.
"""

import contextlib
from pathlib import Path
import tempfile

import bpy
import numpy as np
from mathutils import Matrix, Vector

from . import hair_multiview_math as mvmath, hair_turnaround_render as trend
from .action_animation import channelbag
from .refusal_codes import RefusalError

TMP_PREFIX = ".angelo_ta_cyc_"
TMP_FRAME_FILE = "frame.png"


def _orthonormal_basis_from_z(z_vec, up_hint):
    z_a = np.asarray(z_vec, dtype=np.float64)
    z_a /= max(float(np.linalg.norm(z_a)), 1e-8)
    u_a = np.asarray(up_hint, dtype=np.float64)
    x_a = np.cross(u_a, z_a)
    if float(np.linalg.norm(x_a)) < 1e-6:
        x_a = np.cross(np.array([1.0, 0.0, 0.0], dtype=np.float64), z_a)
    x_a /= max(float(np.linalg.norm(x_a)), 1e-8)
    y_a = np.cross(z_a, x_a)
    return x_a, y_a, z_a


def _load_temp_png_u8(png_path):
    img = bpy.data.images.load(str(png_path), check_existing=False)
    try:
        w, h = int(img.size[0]), int(img.size[1])
        if w <= 0 or h <= 0:
            raise RefusalError("Cycles turnaround render produced an empty image", code="INTERNAL_ERROR")
        buf = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(buf)
        return np.clip(buf.reshape((h, w, 4))[::-1] * 255.0 + 0.5, 0.0, 255.0).astype(np.uint8)
    finally:
        with contextlib.suppress(RuntimeError, ReferenceError):
            bpy.data.images.remove(img)


def render_cycles_ortho_isolated(
    targets, context_objects, angle_id, center, half_ext, resolution, samples, *, tmp_parent=None, src_scene=None,
):
    """Render ``targets + context_objects`` in a disposable Cycles scene, returning ``(rgba_u8, mask_bool)``."""
    rx, ux, tc, _ld = mvmath.angle_camera_basis(angle_id)
    res = max(64, min(1024, int(resolution)))
    tmp_scene = tmp_world = cam_data = cam_obj = key_data = key_obj = None
    linked_user_objs = []
    saved_hide_render = []
    saved_hide_fcurves = []

    try:
        tmp_scene = bpy.data.scenes.new("_Angelo_Turnaround_Cycles")
        if not hasattr(tmp_scene, "cycles") or tmp_scene.cycles is None:
            raise RefusalError("Cycles render engine is unavailable in this Blender build", code="UNSUPPORTED")

        tmp_world = bpy.data.worlds.new("_Angelo_Turnaround_World")
        tmp_world.use_nodes = True
        bg_node = next((n for n in tmp_world.node_tree.nodes if n.type == "BACKGROUND"), None)
        if bg_node is not None:
            bg_node.inputs[0].default_value = (0.86, 0.88, 0.91, 1.0)
            bg_node.inputs[1].default_value = 0.75
        tmp_scene.world = tmp_world

        key_dir = 0.45 * np.array(rx) + 0.55 * np.array(ux) + 0.70 * np.array(tc)
        kx, ky, kz = _orthonormal_basis_from_z(key_dir, ux)
        key_data = bpy.data.lights.new("_Angelo_Turnaround_Key", type="SUN")
        key_data.energy = 2.4
        key_data.angle = 0.25
        key_obj = bpy.data.objects.new("_Angelo_Turnaround_Key", key_data)
        key_obj.matrix_world = Matrix((
            (kx[0], ky[0], kz[0], 0.0), (kx[1], ky[1], kz[1], 0.0),
            (kx[2], ky[2], kz[2], 0.0), (0.0, 0.0, 0.0, 1.0),
        ))
        tmp_scene.collection.objects.link(key_obj)

        cam_data = bpy.data.cameras.new("_Angelo_Turnaround_Cam")
        cam_data.type = "ORTHO"
        cam_data.ortho_scale = float(half_ext) * 2.0
        cam_data.clip_start = 0.01
        cam_data.clip_end = max(50.0, float(half_ext) * 20.0)
        cam_obj = bpy.data.objects.new("_Angelo_Turnaround_Cam", cam_data)
        rot_mat = Matrix((
            (rx[0], ux[0], tc[0], 0.0), (rx[1], ux[1], tc[1], 0.0),
            (rx[2], ux[2], tc[2], 0.0), (0.0, 0.0, 0.0, 1.0),
        ))
        cam_obj.matrix_world = Matrix.Translation(Vector(center) + Vector(tc) * max(1.5, float(half_ext) * 4.0)) @ rot_mat
        tmp_scene.collection.objects.link(cam_obj)

        seen_uids = set()
        for u_obj in (*(targets or ()), *(context_objects or ())):
            if u_obj is not None and int(u_obj.session_uid) not in seen_uids:
                seen_uids.add(int(u_obj.session_uid))
                tmp_scene.collection.objects.link(u_obj)
                linked_user_objs.append(u_obj)
                # Temporarily mute animated hide_render fcurves before frame_set so Cycles evaluates visibly (P2-3)
                bag = channelbag(u_obj) if getattr(u_obj, "animation_data", None) is not None else None
                fc = bag.fcurves.find("hide_render") if bag is not None else None
                if fc is not None and not fc.mute:
                    saved_hide_fcurves.append((fc, False))
                    fc.mute = True
                if getattr(u_obj, "hide_render", False):
                    saved_hide_render.append((u_obj, True))
                    u_obj.hide_render = False

        if src_scene is not None:
            tmp_scene.render.fps = src_scene.render.fps
            tmp_scene.render.fps_base = src_scene.render.fps_base
            tmp_scene.render.frame_map_old = src_scene.render.frame_map_old
            tmp_scene.render.frame_map_new = src_scene.render.frame_map_new
            tmp_scene.frame_set(int(src_scene.frame_current), subframe=float(src_scene.frame_subframe))
        for u_obj in linked_user_objs:
            if getattr(u_obj, "hide_render", False):
                if not any(o == u_obj for o, _ in saved_hide_render):
                    saved_hide_render.append((u_obj, True))
                u_obj.hide_render = False

        tmp_scene.camera = cam_obj
        tmp_scene.render.engine = "CYCLES"
        tmp_scene.cycles.device = "CPU"
        tmp_scene.cycles.samples = max(4, int(samples))
        tmp_scene.render.resolution_x = res
        tmp_scene.render.resolution_y = res
        tmp_scene.render.resolution_percentage = 100
        tmp_scene.render.film_transparent = True
        tmp_scene.render.use_border = False
        tmp_scene.render.use_compositing = False
        tmp_scene.render.use_sequencer = False
        if hasattr(tmp_scene, "view_settings") and hasattr(tmp_scene.view_settings, "view_transform"):
            with contextlib.suppress(TypeError, ValueError):
                tmp_scene.view_settings.view_transform = "Standard"
        img_s = tmp_scene.render.image_settings
        if hasattr(img_s, "media_type"):
            img_s.media_type = "IMAGE"
        img_s.file_format = "PNG"
        img_s.color_mode = "RGBA"
        img_s.color_depth = "8"

        parent_arg = str(tmp_parent) if tmp_parent is not None else None
        with tempfile.TemporaryDirectory(prefix=TMP_PREFIX, dir=parent_arg) as tmp_dir:
            tmp_png = Path(tmp_dir) / TMP_FRAME_FILE
            tmp_scene.render.filepath = str(tmp_png)
            vl = tmp_scene.view_layers[0]
            with bpy.context.temp_override(scene=tmp_scene, view_layer=vl):
                bpy.ops.render.render(write_still=True)
            if not tmp_png.is_file():
                raise RefusalError("Cycles turnaround render did not produce output PNG", code="INTERNAL_ERROR")
            rgba = _load_temp_png_u8(tmp_png)
        return trend.fit_rgba_letterbox(rgba, res, res), (rgba[:, :, 3] >= 120)
    finally:
        for fc, was_muted in saved_hide_fcurves:
            with contextlib.suppress(RuntimeError, ReferenceError):
                fc.mute = was_muted
        for u_obj, was_hidden in saved_hide_render:
            with contextlib.suppress(RuntimeError, ReferenceError):
                u_obj.hide_render = was_hidden
        if tmp_scene is not None:
            for u_obj in linked_user_objs:
                with contextlib.suppress(RuntimeError, ReferenceError):
                    tmp_scene.collection.objects.unlink(u_obj)
        for datablocks, item in (
            (bpy.data.objects, cam_obj),
            (bpy.data.objects, key_obj),
            (bpy.data.scenes, tmp_scene),
            (bpy.data.cameras, cam_data),
            (bpy.data.lights, key_data),
            (bpy.data.worlds, tmp_world),
        ):
            if item is not None:
                with contextlib.suppress(RuntimeError, ReferenceError):
                    datablocks.remove(item)
