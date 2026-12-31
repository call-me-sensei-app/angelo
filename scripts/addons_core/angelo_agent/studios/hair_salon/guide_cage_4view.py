# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cross-platform 4-view orthographic inspection sheet renderer for Hair Guide Cage (Front/Right/Back/Top)."""

from pathlib import Path
import tempfile

import bpy
from mathutils import Matrix, Vector
import numpy as np

from ...hair_turnaround_view import _atomic_write_journaled
from ...refusal_codes import RefusalError
from ...v300_path_guard import require_write_path
from ...view_png import encode_png
from . import guide_cage_4view_sw as gc4v_sw
from . import guide_cage_scene as gcsn
from .guide_cage_spec import HAIR_GUIDE_CAGE_PROP, HAIR_GUIDE_ROLE_PROP

QUADRANT_LAYOUT = {
    "FRONT": "top_left",
    "RIGHT": "top_right",
    "BACK": "bottom_left",
    "TOP": "bottom_right",
}


def _collect_head_and_cage_bounds(root_obj, head_frame=None, owner_label=None, scene=None):
    """Frame strictly on the hair guide cage + anatomical HeadFrame (NEVER full-body legs!)."""
    pts = []
    for o in gcsn.owned_children_in_scene(root_obj, scene, owner_label):
        if o is None or o.hide_viewport:
            continue
        if o.type in ("MESH", "CURVE"):
            mw = o.matrix_world
            for corner in o.bound_box:
                v = mw @ Vector(corner)
                pts.append((float(v.x), float(v.y), float(v.z)))
    if head_frame is not None:
        c = head_frame.center
        rx, ry, rz = head_frame.radii
        for sx in (-1.0, 1.0):
            for sy in (-1.0, 1.0):
                for sz in (-1.35, 1.05):
                    p = c + sx * rx * head_frame.right + sy * ry * head_frame.forward + sz * rz * head_frame.up
                    pts.append((float(p[0]), float(p[1]), float(p[2])))
    if not pts:
        return Vector((0.0, 0.0, 1.58)), 0.34
    arr = np.asarray(pts, dtype=np.float64)
    lo, hi = arr.min(axis=0), arr.max(axis=0)
    center = Vector(((lo + hi) * 0.5).tolist())
    span = float(np.max(hi - lo))
    return center, max(0.24, span * 1.24)


def _orient_ortho_camera_basis(cam_obj, center, r_ax, u_ax, f_ax, dist, ortho_scale):
    """Orient camera cleanly from head-local orthonormal basis (right, up, view-toward-cam)."""
    pos = center + Vector(f_ax.tolist()).normalized() * dist
    cam_obj.location = pos
    # Blender camera local axes: +X = right, +Y = up, +Z = toward viewer (f_ax)
    rot_m = Matrix((
        (float(r_ax[0]), float(u_ax[0]), float(f_ax[0]), 0.0),
        (float(r_ax[1]), float(u_ax[1]), float(f_ax[1]), 0.0),
        (float(r_ax[2]), float(u_ax[2]), float(f_ax[2]), 0.0),
        (0.0, 0.0, 0.0, 1.0),
    ))
    cam_obj.rotation_euler = rot_m.to_euler()
    cam_obj.data.type = "ORTHO"
    cam_obj.data.ortho_scale = float(ortho_scale)
    cam_obj.data.clip_start = 0.01
    cam_obj.data.clip_end = 20.0


def _render_tile_rgba(scene, tmp_png):
    scene.render.filepath = str(tmp_png)
    bpy.ops.render.render(write_still=True)
    img = bpy.data.images.load(str(tmp_png), check_existing=False)
    try:
        w, h = int(img.size[0]), int(img.size[1])
        buf = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(buf)
        return buf.reshape((h, w, 4)).copy()
    finally:
        bpy.data.images.remove(img)


def _save_rgba_png_atomic(rgba_bottom_up, out_path, disk_journal=None):
    """Encode bottom-up RGBA float [0,1] directly to PNG bytes (zero double AgX!) and replace atomically."""
    h, w, _c = rgba_bottom_up.shape
    rgba_u8 = np.clip(np.round(rgba_bottom_up * 255.0), 0, 255).astype(np.uint8)
    png_bytes = encode_png(rgba_u8.tobytes(), int(w), int(h), bottom_up=True)
    return _atomic_write_journaled(str(out_path), png_bytes, disk_journal)


def _has_gpu_backend():
    try:
        import gpu
        return gpu.platform.backend_type_get() != "NONE"
    except Exception:
        return False


def render_guide_cage_4view(
    scene,
    root_obj,
    *,
    head_obj=None,
    head_frame=None,
    output_path="",
    resolution=1024,
    show_head=True,
    disk_journal=None,
    owner_label=None,
):
    """Render a 2x2 orthographic sheet: Front (TL), Right Side (TR), Back (BL), Top-Down (BR)."""
    if root_obj is None:
        raise RefusalError("GUIDE_CAGE_RENDER_4VIEW requires a target guide cage root", code="VALIDATION")
    raw_out = str(output_path or "").strip()
    if not raw_out:
        raise RefusalError("GUIDE_CAGE_RENDER_4VIEW requires 'output_path'", code="VALIDATION")
    if Path(raw_out).suffix.lower() != ".png":
        raise RefusalError(f"GUIDE_CAGE_RENDER_4VIEW output_path must end with '.png', got {raw_out!r}", code="VALIDATION")
    safe_out = Path(require_write_path(raw_out, forbid_symlinks=True))
    safe_out.parent.mkdir(parents=True, exist_ok=True)

    req_res = max(256, min(2048, int(resolution)))
    tile = max(128, req_res // 2)
    applied_res = tile * 2
    center, ortho_scale = _collect_head_and_cage_bounds(root_obj, head_frame=head_frame, owner_label=owner_label, scene=scene)
    dist = max(1.2, ortho_scale * 3.5)

    # Select GPU vs CPU backend BEFORE allocating GPU-specific Blender objects!
    use_gpu = _has_gpu_backend()
    tiles = {}
    backend = "CPU_ORTHO_RASTER"

    if use_gpu:
        rd = scene.render
        prev_cam, prev_engine, prev_world = scene.camera, rd.engine, scene.world
        prev_rx, prev_ry, prev_pct = rd.resolution_x, rd.resolution_y, rd.resolution_percentage
        prev_fmt, prev_cm, prev_fp = rd.image_settings.file_format, rd.image_settings.color_mode, rd.filepath
        prev_film = rd.film_transparent
        prev_disp_light = getattr(scene.display.shading, "light", None)
        prev_disp_color = getattr(scene.display.shading, "color_type", None)
        prev_hide_render = {}
        cam_data = cam_obj = temp_world = None
        try:
            # Isolate ONLY owned visible root_obj children + optional head_obj; match CPU dye shading!
            owned_vis = [ch for ch in gcsn.owned_children_in_scene(root_obj, scene, owner_label) if not ch.hide_viewport]
            allowed = {ch.name for ch in owned_vis}
            has_dye = any(
                ch.type == "MESH" and ch.data is not None and "angelo_salon_dye" in ch.data.color_attributes
                for ch in owned_vis
            )
            if show_head and head_obj is not None:
                allowed.add(head_obj.name)
            for o in scene.objects:
                prev_hide_render[o.name] = o.hide_render
                if o.name in allowed:
                    o.hide_render = False
                elif o.type in ("MESH", "CURVE", "SURFACE", "FONT", "META", "VOLUME", "GPENCIL", "GREASEPENCIL"):
                    o.hide_render = True

            cam_data = bpy.data.cameras.new("_AngeloGuideCageCam")
            cam_obj = bpy.data.objects.new("_AngeloGuideCageCam", cam_data)
            scene.collection.objects.link(cam_obj)
            temp_world = bpy.data.worlds.new("_AngeloGuideCageWorld")
            if getattr(temp_world, "node_tree", None) is not None:
                bg = next((n for n in temp_world.node_tree.nodes if n.type == "BACKGROUND"), None)
                if bg is not None:
                    bg.inputs["Color"].default_value = (0.93, 0.94, 0.96, 1.0)
                    bg.inputs["Strength"].default_value = 1.0

            scene.camera = cam_obj
            scene.world = temp_world
            rd.engine = "BLENDER_WORKBENCH"
            scene.display.shading.light = "STUDIO"
            scene.display.shading.color_type = "VERTEX" if has_dye else "MATERIAL"
            rd.resolution_x = tile
            rd.resolution_y = tile
            rd.resolution_percentage = 100
            rd.image_settings.file_format = "PNG"
            rd.image_settings.color_mode = "RGBA"
            rd.film_transparent = False

            backend = "WORKBENCH_GPU"
            with tempfile.TemporaryDirectory(prefix="angelo-gc-4view-") as tdir:
                for vname in ("FRONT", "RIGHT", "BACK", "TOP"):
                    r_ax, u_ax, f_ax = gc4v_sw.view_basis(vname, head_frame=head_frame)
                    _orient_ortho_camera_basis(cam_obj, center, r_ax, u_ax, f_ax, dist, ortho_scale)
                    tiles[vname] = _render_tile_rgba(scene, Path(tdir) / f"{vname.lower()}.png")
        except (RuntimeError, TypeError, AttributeError):
            use_gpu = False
            tiles.clear()
        finally:
            for oname, was_h in prev_hide_render.items():
                try:
                    o = scene.objects.get(oname)
                    if o is not None:
                        o.hide_render = was_h
                except Exception:
                    pass
            for fn in (
                lambda: setattr(scene, "camera", prev_cam),
                lambda: setattr(scene, "world", prev_world),
                lambda: setattr(rd, "engine", prev_engine),
                lambda: (setattr(rd, "resolution_x", prev_rx), setattr(rd, "resolution_y", prev_ry), setattr(rd, "resolution_percentage", prev_pct)),
                lambda: (setattr(rd.image_settings, "file_format", prev_fmt), setattr(rd.image_settings, "color_mode", prev_cm)),
                lambda: (setattr(rd, "filepath", prev_fp), setattr(rd, "film_transparent", prev_film)),
                lambda: setattr(scene.display.shading, "light", prev_disp_light) if prev_disp_light is not None else None,
                lambda: setattr(scene.display.shading, "color_type", prev_disp_color) if prev_disp_color is not None else None,
                lambda: bpy.data.objects.remove(cam_obj, do_unlink=True) if cam_obj is not None else None,
                lambda: bpy.data.cameras.remove(cam_data) if cam_data is not None else None,
                lambda: bpy.data.worlds.remove(temp_world) if temp_world is not None else None,
            ):
                try:
                    fn()
                except Exception:
                    pass

    if not use_gpu:
        backend = "CPU_ORTHO_RASTER"
        tiles = gc4v_sw.render_4view_software(
            root_obj, head_obj, center_vec=center, ortho_scale=ortho_scale,
            tile=tile, show_head=bool(show_head), head_frame=head_frame, owner_label=owner_label, scene=scene,
        )

    sheet = np.ones((applied_res, applied_res, 4), dtype=np.float32)
    sheet[tile:, :tile, :] = tiles["FRONT"]
    sheet[tile:, tile:, :] = tiles["RIGHT"]
    sheet[:tile, :tile, :] = tiles["BACK"]
    sheet[:tile, tile:, :] = tiles["TOP"]
    div_col = np.array([0.74, 0.77, 0.82, 1.0], dtype=np.float32)
    sheet[tile - 1:tile + 1, :, :] = div_col
    sheet[:, tile - 1:tile + 1, :] = div_col
    written = _save_rgba_png_atomic(sheet, safe_out, disk_journal=disk_journal)

    artifact = {
        "kind": "image",
        "path": str(written),
        "requested_resolution": req_res,
        "width": applied_res,
        "height": applied_res,
        "render_backend": backend,
        "quadrants": dict(QUADRANT_LAYOUT),
    }
    target_lbl = owner_label or root_obj.name
    return {
        "ok": True,
        "operation": "GUIDE_CAGE_RENDER_4VIEW",
        "target": target_lbl,
        "output_path": str(written),
        "requested_resolution": req_res,
        "width": applied_res,
        "height": applied_res,
        "views": ["FRONT", "RIGHT", "BACK", "TOP"],
        "quadrants": dict(QUADRANT_LAYOUT),
        "render_backend": backend,
        "has_guide_cage": HAIR_GUIDE_CAGE_PROP in root_obj,
        "details": {"target": target_lbl, "output_path": str(written), "width": applied_res, "height": applied_res, "render_backend": backend},
        "artifacts": [artifact],
    }
