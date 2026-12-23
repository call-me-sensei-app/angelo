# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Hair Card Studio Display Switcher (Curves | Solid | Textured) & Synchronized Diagnostic Triptych Renderer."""

import json
import math
import os
import tempfile

import bpy
from mathutils import Vector
import numpy as np

from .hair_card_shader import HC_MAT_PROP, build_solid_debug_material
from .hair_card_studio_spec import HAIR_CARD_MODE_PROP, HAIR_CARD_STUDIO_PROP
from .v300_path_guard import require_write_path


def _find_guide_child(hair_obj):
    return next((c for c in hair_obj.children if c.get("angelo_hc_guides_preview")), None)


def _find_solid_material(hair_obj):
    for m in hair_obj.data.materials:
        if m is not None and m.get(HC_MAT_PROP) == "SOLID":
            return m
    name = f"{hair_obj.name}_SolidDebug"
    return bpy.data.materials.get(name) or build_solid_debug_material(name)


def _find_textured_material(hair_obj):
    stored = hair_obj.get("angelo_hc_textured_mat")
    if stored:
        m = bpy.data.materials.get(str(stored))
        if m is not None and m.get(HC_MAT_PROP) != "SOLID":
            return m
    for m in hair_obj.data.materials:
        if m is not None and m.get(HC_MAT_PROP) == "TEXTURED":
            return m
    m0 = hair_obj.data.materials[0] if len(hair_obj.data.materials) > 0 else None
    return m0 if (m0 is not None and m0.get(HC_MAT_PROP) != "SOLID") else None


def set_hair_card_display_mode(hair_obj, mode):
    """Non-destructively switch a Hair Card Studio object between ``CURVES``, ``SOLID``, and ``TEXTURED``."""
    m = str(mode or "TEXTURED").upper()
    if m == "TRIPTYCH":
        m = "TEXTURED"
    guide_obj = _find_guide_child(hair_obj)
    tex_mat = _find_textured_material(hair_obj)
    if tex_mat is not None:
        hair_obj["angelo_hc_textured_mat"] = tex_mat.name
        tex_mat.use_fake_user = True

    if m == "CURVES":
        hair_obj.hide_viewport = True
        hair_obj.hide_render = True
        if guide_obj is not None:
            guide_obj.hide_viewport = False
            guide_obj.hide_render = False
    elif m == "SOLID":
        hair_obj.hide_viewport = False
        hair_obj.hide_render = False
        if guide_obj is not None:
            guide_obj.hide_viewport = True
            guide_obj.hide_render = True
        solid_mat = _find_solid_material(hair_obj)
        if len(hair_obj.data.materials) == 0:
            hair_obj.data.materials.append(solid_mat)
        else:
            hair_obj.data.materials[0] = solid_mat
    else:  # TEXTURED
        hair_obj.hide_viewport = False
        hair_obj.hide_render = False
        if guide_obj is not None:
            guide_obj.hide_viewport = True
            guide_obj.hide_render = True
        if tex_mat is not None:
            if len(hair_obj.data.materials) == 0:
                hair_obj.data.materials.append(tex_mat)
            else:
                hair_obj.data.materials[0] = tex_mat

    hair_obj[HAIR_CARD_MODE_PROP] = m
    return m


def _camera_pose_for_view(center, hu, view_name, focus="FULL", basis=None):
    """Return deterministic ``(cam_loc, target_loc, lens_mm)`` aligned to cranial basis."""
    c = Vector(center)
    b = basis or {}
    r_v = Vector(b.get("right", (1.0, 0.0, 0.0))).normalized()
    f_v = Vector(b.get("front", (0.0, -1.0, 0.0))).normalized()
    u_v = Vector(b.get("up", (0.0, 0.0, 1.0))).normalized()
    dist = hu * 3.15
    lens = 58.0
    tgt = c - u_v * (0.05 * hu)
    f = str(focus or "FULL").upper()
    if f == "HAIRLINE_FRONT":
        tgt = c + f_v * (0.22 * hu) + u_v * (0.24 * hu); dist = hu * 1.65; lens = 72.0
    elif f == "FADE_L":
        tgt = c - r_v * (0.25 * hu) - f_v * (0.05 * hu) - u_v * (0.04 * hu); dist = hu * 1.75; lens = 70.0
    elif f == "TIE":
        tgt = c - f_v * (0.32 * hu) + u_v * (0.22 * hu); dist = hu * 1.95; lens = 65.0
    elif f == "TIPS":
        tgt = c - u_v * (0.45 * hu); dist = hu * 2.25; lens = 62.0

    angles = {
        "front34": (math.radians(-32.0), math.radians(6.0)),
        "side_L": (math.radians(-88.0), math.radians(4.0)),
        "side_R": (math.radians(88.0), math.radians(4.0)),
        "back": (math.radians(162.0), math.radians(8.0)),
        "top": (math.radians(-18.0), math.radians(68.0)),
    }
    az, el = angles.get(str(view_name), angles["front34"])
    d_vec = (r_v * (math.cos(el) * math.sin(az)) + f_v * (math.cos(el) * math.cos(az)) + u_v * math.sin(el)).normalized()
    loc = tgt + d_vec * dist
    return loc, tgt, lens


def _setup_lighting_rig(scene, center, hu, lighting="STUDIO", basis=None):
    """Create temporary studio/rim/outdoor 3-point lighting rig aligned to cranial basis."""
    created = []
    lt = str(lighting or "STUDIO").upper()
    b = basis or {}
    r_v = Vector(b.get("right", (1.0, 0.0, 0.0))).normalized()
    f_v = Vector(b.get("front", (0.0, -1.0, 0.0))).normalized()
    u_v = Vector(b.get("up", (0.0, 0.0, 1.0))).normalized()
    specs = {
        "STUDIO": [
            ("Key", (1.2, 1.6, 1.3), 180.0, (1.0, 0.97, 0.94), 0.7),
            ("Fill", (-1.5, 1.1, 0.6), 75.0, (0.88, 0.93, 1.0), 1.1),
            ("Rim", (0.2, -1.8, 1.1), 150.0, (0.95, 0.97, 1.0), 0.6),
        ],
        "RIM": [
            ("Key", (0.8, 1.5, 0.8), 65.0, (1.0, 0.98, 0.96), 0.8),
            ("RimL", (-1.3, -1.4, 0.9), 260.0, (0.95, 0.98, 1.0), 0.45),
            ("RimR", (1.3, -1.4, 0.9), 240.0, (1.0, 0.95, 0.90), 0.45),
        ],
        "OUTDOOR": [
            ("SunKey", (1.4, 1.4, 2.0), 220.0, (1.0, 0.96, 0.88), 0.4),
            ("SkyFill", (-1.2, 0.8, 1.4), 115.0, (0.80, 0.90, 1.0), 1.5),
            ("Bounce", (0.0, 1.2, -0.9), 40.0, (0.95, 0.90, 0.85), 1.4),
        ],
    }.get(lt, [])
    c = Vector(center)
    scale = max(0.8, hu * 3.8)
    for lname, (rx, fy, uz), energy, col, size in specs:
        ld = bpy.data.lights.new(f"_HC_Light_{lname}", "AREA")
        ld.energy = float(energy) * max(0.25, (hu / 0.24) ** 2)
        ld.color = col
        ld.size = float(size) * max(0.5, hu / 0.24)
        lo = bpy.data.objects.new(f"_HC_Light_{lname}", ld)
        lo.location = c + (r_v * rx + f_v * fy + u_v * uz) * scale
        lo.rotation_euler = (c - lo.location).to_track_quat("-Z", "Y").to_euler()
        scene.collection.objects.link(lo)
        created.append((lo, ld))
    return created


def _read_png_rgba(path):
    img = bpy.data.images.load(path, check_existing=False)
    try:
        w, h = int(img.size[0]), int(img.size[1])
        buf = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(buf)
        return buf.reshape((h, w, 4)).copy()
    finally:
        bpy.data.images.remove(img)


def _write_png_rgba(path, arr_hwc):
    h, w = int(arr_hwc.shape[0]), int(arr_hwc.shape[1])
    img = bpy.data.images.new("_HC_TriptychOut", width=w, height=h, alpha=True)
    try:
        img.pixels.foreach_set(np.clip(arr_hwc, 0.0, 1.0).astype(np.float32).ravel())
        img.filepath_raw = path
        img.file_format = "PNG"
        img.save()
    finally:
        bpy.data.images.remove(img)


def render_hair_card_triptych(scene, hair_obj, *, cameras=("front34", "back"), focus="FULL",
                              lighting="STUDIO", output_path=None, width=960, height=480):
    """Render synchronized ``Curves | Solid | Textured`` diagnostic grid PNG, restoring ALL scene state in finally."""
    if output_path:
        out_p = str(require_write_path(output_path, forbid_symlinks=True))
    else:
        out_p = os.path.join(tempfile.gettempdir(), f"angelo_hair_triptych_{hair_obj.name}.png")
        os.makedirs(os.path.dirname(out_p), exist_ok=True)

    meta = {}
    try:
        meta = json.loads(str(hair_obj.get(HAIR_CARD_STUDIO_PROP) or "{}"))
    except Exception:
        pass
    mw = hair_obj.matrix_world
    if meta.get("cranial_center_local"):
        center = list(mw @ Vector(meta["cranial_center_local"]))
    else:
        center = meta.get("cranial_center") or list(mw.translation)
    if meta.get("cranial_basis_local"):
        m3 = mw.to_3x3()
        bl = meta["cranial_basis_local"]
        basis = {k: list((m3 @ Vector(bl[k])).normalized()) for k in ("right", "front", "up")}
    else:
        basis = meta.get("cranial_basis") or None
    hu = float(meta.get("hu") or 0.24) * max(0.05, float(sum(abs(x) for x in mw.to_scale()) / 3.0))
    prev_mode = str(hair_obj.get(HAIR_CARD_MODE_PROP) or "TEXTURED")
    prev_hvp, prev_hr = bool(hair_obj.hide_viewport), bool(hair_obj.hide_render)
    guide_obj = _find_guide_child(hair_obj)
    prev_gvp = bool(guide_obj.hide_viewport) if guide_obj else True
    prev_gr = bool(guide_obj.hide_render) if guide_obj else True

    # Save every touched scene setting so rendering leaves ZERO mutation behind!
    prev_cam = scene.camera
    prev_engine = scene.render.engine
    prev_rx, prev_ry, prev_pct = scene.render.resolution_x, scene.render.resolution_y, scene.render.resolution_percentage
    prev_fmt = scene.render.image_settings.file_format
    prev_fp = scene.render.filepath
    prev_samples = getattr(scene.eevee, "taa_render_samples", 16) if hasattr(scene, "eevee") else 16
    prev_cyc_samples = getattr(scene.cycles, "samples", 32) if hasattr(scene, "cycles") else 32
    prev_world = scene.world

    cam_d = bpy.data.cameras.new("_HC_TriptychCam")
    cam_o = bpy.data.objects.new("_HC_TriptychCam", cam_d)
    scene.collection.objects.link(cam_o)
    lights = _setup_lighting_rig(scene, center, hu, lighting=lighting, basis=basis)

    tmp_world = bpy.data.worlds.new("_HC_TriptychWorld")
    tmp_world.use_nodes = True
    bg = next((n for n in tmp_world.node_tree.nodes if n.type == "BACKGROUND"), None)
    if bg is not None:
        bg.inputs["Color"].default_value = (0.045, 0.048, 0.056, 1.0)
        bg.inputs["Strength"].default_value = 0.65

    cams = list(cameras or ("front34",))[:5]
    panel_w = max(96, int(width) // 3)
    panel_h = max(96, int(height) // max(1, len(cams)))
    grid_img = np.zeros((panel_h * len(cams), panel_w * 3, 4), dtype=np.float32)
    grid_img[:, :, 3] = 1.0
    tmp_f = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
    tmp_tile = tmp_f.name
    tmp_f.close()

    try:
        scene.camera = cam_o
        scene.world = tmp_world
        try:
            scene.render.engine = "BLENDER_EEVEE"
        except Exception:
            scene.render.engine = "CYCLES"
        scene.render.resolution_x = panel_w
        scene.render.resolution_y = panel_h
        scene.render.resolution_percentage = 100
        scene.render.image_settings.file_format = "PNG"
        scene.render.filepath = tmp_tile
        if hasattr(scene, "eevee") and hasattr(scene.eevee, "taa_render_samples"):
            scene.eevee.taa_render_samples = 12
        if hasattr(scene, "cycles") and hasattr(scene.cycles, "samples"):
            scene.cycles.samples = 16

        modes = ("CURVES", "SOLID", "TEXTURED")
        for r_idx, cam_name in enumerate(cams):
            loc, tgt, lens = _camera_pose_for_view(center, hu, cam_name, focus=focus, basis=basis)
            cam_o.location = loc
            cam_o.rotation_euler = (tgt - loc).to_track_quat("-Z", "Y").to_euler()
            cam_d.lens = lens
            y0 = (len(cams) - 1 - r_idx) * panel_h
            for c_idx, md in enumerate(modes):
                set_hair_card_display_mode(hair_obj, md)
                with bpy.context.temp_override(scene=scene):
                    try:
                        bpy.ops.render.render(write_still=True)
                    except RuntimeError:
                        scene.render.engine = "CYCLES"
                        bpy.ops.render.render(write_still=True)
                tile = _read_png_rgba(tmp_tile)
                th, tw = min(panel_h, tile.shape[0]), min(panel_w, tile.shape[1])
                grid_img[y0:y0 + th, c_idx * panel_w:c_idx * panel_w + tw] = tile[:th, :tw]
                if c_idx > 0:
                    grid_img[y0:y0 + panel_h, c_idx * panel_w:c_idx * panel_w + 1, :3] = 0.25

        _write_png_rgba(out_p, grid_img)
    finally:
        set_hair_card_display_mode(hair_obj, prev_mode)
        hair_obj.hide_viewport = prev_hvp
        hair_obj.hide_render = prev_hr
        if guide_obj is not None:
            guide_obj.hide_viewport = prev_gvp
            guide_obj.hide_render = prev_gr
        scene.camera = prev_cam
        scene.world = prev_world
        scene.render.engine = prev_engine
        scene.render.resolution_x, scene.render.resolution_y, scene.render.resolution_percentage = prev_rx, prev_ry, prev_pct
        scene.render.image_settings.file_format = prev_fmt
        scene.render.filepath = prev_fp
        if hasattr(scene, "eevee") and hasattr(scene.eevee, "taa_render_samples"):
            scene.eevee.taa_render_samples = prev_samples
        if hasattr(scene, "cycles") and hasattr(scene.cycles, "samples"):
            scene.cycles.samples = prev_cyc_samples
        bpy.data.objects.remove(cam_o, do_unlink=True)
        bpy.data.cameras.remove(cam_d)
        for lo, ld in lights:
            bpy.data.objects.remove(lo, do_unlink=True)
            bpy.data.lights.remove(ld)
        bpy.data.worlds.remove(tmp_world)
        if os.path.exists(tmp_tile):
            os.remove(tmp_tile)

    return {
        "output_path": out_p,
        "width": int(panel_w * 3),
        "height": int(panel_h * len(cams)),
        "columns": ["CURVES", "SOLID", "TEXTURED"],
        "rows": cams,
        "solid_legend": meta.get("solid_legend") or {},
    }
