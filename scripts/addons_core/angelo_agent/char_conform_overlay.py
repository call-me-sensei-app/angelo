# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Character Conform per-vertex error heatmap attributes and 3D/HUD hotspot overlay."""

import bpy
import gpu
import numpy as np
from gpu_extras.batch import batch_for_shader

from . import app_hooks, canvas_rtl, char_conform_regions as regions, ui_tokens as tk, viewport_hud
from .ui_text import iface_, n_

HEATMAP_MM_ATTR = "angelo_conform_error_mm"
HEATMAP_COLOR_ATTR = "angelo_conform_error"

HUD_HEATMAP_TITLE = n_("Conform Error Heatmap — Worst: {region}")
HUD_HEATMAP_TITLE_PLAIN = n_("Conform Error Heatmap")
HUD_HEATMAP_LEGEND = n_("Mean {mean} mm · p95 {p95} mm | Green <1 mm · Yellow 1–3 mm · Red 5+ mm · Blue Locked")

_PART_LABELS = {
    "head": n_("Head"), "cranium": n_("Cranium"), "eyes": n_("Eyes"), "nose": n_("Nose"),
    "mouth": n_("Mouth"), "cheeks_jaw": n_("Cheeks & Jaw"), "ears": n_("Ears"), "neck": n_("Neck"),
    "torso": n_("Torso"), "arms": n_("Arms"), "hands": n_("Hands"), "legs": n_("Legs"), "feet": n_("Feet"),
}

_HEATMAP_VIEW = {}
_OVERLAY_STATE = {
    "active": False, "hotspots": (), "worst_region": "",
    "mean_mm": 0.0, "p95_mm": 0.0, "h3d": None, "h2d": None,
}


def _obj_key(obj):
    uid = getattr(obj, "session_uid", None)
    return int(uid) if uid is not None else id(obj)


def is_heatmap_visible(obj):
    """Return True if the error heatmap display is currently toggled ON for ``obj``."""
    return obj is not None and _obj_key(obj) in _HEATMAP_VIEW


def _ensure_attr(mesh, name, data_type, domain):
    existing = mesh.attributes.get(name)
    if existing is not None:
        if existing.data_type == data_type and existing.domain == domain:
            return existing
        mesh.attributes.remove(existing)
    return mesh.attributes.new(name=name, type=data_type, domain=domain)


def write_error_heatmap_attrs(obj, per_vert_mm, lock_weights=None):
    """Write ``angelo_conform_error_mm`` and ``angelo_conform_error`` preserving active color attr."""
    if obj is None or getattr(obj, "type", "") != "MESH" or getattr(obj, "data", None) is None:
        return False
    mesh, err = obj.data, np.asarray(per_vert_mm, dtype=np.float32).reshape(-1)
    n = len(mesh.vertices)
    if n == 0 or len(err) != n:
        return False
    err = np.where(np.isfinite(err), np.maximum(err, 0.0), 0.0).astype(np.float32)

    color_attrs = getattr(mesh, "color_attributes", None)
    prev_active = getattr(color_attrs, "active_color_name", "") if color_attrs is not None else ""
    prev_render = getattr(color_attrs, "render_color_index", -1) if color_attrs is not None else -1

    _ensure_attr(mesh, HEATMAP_MM_ATTR, "FLOAT", "POINT").data.foreach_set("value", err)
    rgba = regions.error_mm_to_rgba(err, lock_weights=lock_weights)
    _ensure_attr(mesh, HEATMAP_COLOR_ATTR, "BYTE_COLOR", "POINT").data.foreach_set("color", rgba.ravel())

    if color_attrs is not None:
        if is_heatmap_visible(obj):
            color_attrs.active_color_name = HEATMAP_COLOR_ATTR
        elif prev_active and prev_active in color_attrs:
            color_attrs.active_color_name = prev_active
        if 0 <= prev_render < len(color_attrs) and not is_heatmap_visible(obj):
            color_attrs.render_color_index = prev_render
    mesh.update()
    return True


def _view3d_spaces(context):
    import angelo_live_windows as live_windows
    ctx, spaces = context or bpy.context, []
    area = getattr(ctx, "area", None)
    if area is not None and area.type == "VIEW_3D" and getattr(area, "spaces", None):
        spaces.append(area.spaces.active)
    window = getattr(ctx, "window", None)
    for a in live_windows.areas(window):
        if a.type == "VIEW_3D" and a.spaces.active not in spaces:
            spaces.append(a.spaces.active)
    return spaces


def set_heatmap_visible(context, obj, visible):
    """Toggle viewport Solid/Attribute heatmap display on ``obj``, restoring original state on off."""
    if obj is None or getattr(obj, "type", "") != "MESH" or getattr(obj, "data", None) is None:
        return False
    key, color_attrs = _obj_key(obj), getattr(obj.data, "color_attributes", None)
    if visible:
        if color_attrs is None or HEATMAP_COLOR_ATTR not in color_attrs:
            return False
        if key not in _HEATMAP_VIEW:
            saved_spaces = [
                (sp, str(sp.shading.type), str(sp.shading.color_type))
                for sp in _view3d_spaces(context) if getattr(sp, "shading", None) is not None
            ]
            _HEATMAP_VIEW[key] = {"active_color_name": str(getattr(color_attrs, "active_color_name", "")), "spaces": saved_spaces}
        color_attrs.active_color_name = HEATMAP_COLOR_ATTR
        for sp, _st, _ct in _HEATMAP_VIEW[key]["spaces"]:
            try:
                sp.shading.type, sp.shading.color_type = "SOLID", "VERTEX"
            except (ReferenceError, AttributeError, TypeError):
                pass
        obj.data.update(); viewport_hud.tag_3d_redraw(context)
        return True
    saved = _HEATMAP_VIEW.pop(key, None)
    if saved is not None:
        prev_name = saved.get("active_color_name", "")
        if color_attrs is not None and prev_name and prev_name in color_attrs:
            color_attrs.active_color_name = prev_name
        for sp, st, ct in saved.get("spaces", ()):
            try:
                sp.shading.type, sp.shading.color_type = st, ct
            except (ReferenceError, AttributeError):
                pass
        obj.data.update()
    viewport_hud.tag_3d_redraw(context)
    return False


def _cross_lines(pts, arm=0.012):
    segs = []
    for x, y, z in pts:
        segs.extend(((x - arm, y, z), (x + arm, y, z), (x, y - arm, z), (x, y + arm, z), (x, y, z - arm), (x, y, z + arm)))
    return segs


def _draw_conform_hotspots_3d():
    if not _OVERLAY_STATE["active"] or not _OVERLAY_STATE["hotspots"]:
        return
    prev = (gpu.state.blend_get(), gpu.state.depth_test_get(), gpu.state.point_size_get(), gpu.state.line_width_get())
    try:
        gpu.state.depth_test_set("NONE"); gpu.state.blend_set("ALPHA")
        gpu.state.point_size_set(9.0); gpu.state.line_width_set(2.0)
        sh = gpu.shader.from_builtin("UNIFORM_COLOR"); sh.bind()
        high, mid, low = [], [], []
        for item in _OVERLAY_STATE["hotspots"]:
            pt, mm = tuple(float(c) for c in item["point"][:3]), float(item.get("mm", 0.0))
            (high if mm >= 5.0 else (mid if mm >= 1.5 else low)).append(pt)
        with tk.themed():
            for pts, col in ((high, tk.CORAL), (mid, tk.AMBER), (low, tk.TEAL)):
                if pts:
                    sh.uniform_float("color", col)
                    batch_for_shader(sh, "POINTS", {"pos": pts}).draw(sh)
                    batch_for_shader(sh, "LINES", {"pos": _cross_lines(pts)}).draw(sh)
    finally:
        gpu.state.blend_set(prev[0]); gpu.state.depth_test_set(prev[1])
        gpu.state.point_size_set(prev[2]); gpu.state.line_width_set(prev[3])


def _draw_conform_hud(context=None):
    if not _OVERLAY_STATE["active"]:
        return
    region = getattr(context or bpy.context, "region", None)
    if region is None:
        return
    worst_key = str(_OVERLAY_STATE.get("worst_region") or "")
    if worst_key in _PART_LABELS:
        line1 = iface_(HUD_HEATMAP_TITLE, region=iface_(_PART_LABELS[worst_key]))
    elif worst_key:
        line1 = iface_(HUD_HEATMAP_TITLE, region=worst_key)
    else:
        line1 = iface_(HUD_HEATMAP_TITLE_PLAIN)
    line2 = iface_(HUD_HEATMAP_LEGEND, mean="%.2f" % float(_OVERLAY_STATE.get("mean_mm", 0.0)),
                   p95="%.2f" % float(_OVERLAY_STATE.get("p95_mm", 0.0)))
    canvas_rtl.begin(region.width)
    try:
        with canvas_rtl.unmirrored():
            viewport_hud.draw_hud_pill(region, canvas_rtl.visual(line1), canvas_rtl.visual(line2),
                                       position="bottom_center", accent_warn=float(_OVERLAY_STATE.get("p95_mm", 0.0)) >= 3.0)
    finally:
        canvas_rtl.end()


def set_conform_overlay(hotspots, region_summary=None):
    """Activate or update the 3D hotspot crosshair + bottom-center heatmap legend overlay."""
    summary = region_summary if isinstance(region_summary, dict) else {}
    _OVERLAY_STATE.update({
        "hotspots": tuple(dict(h) for h in (hotspots or ()) if isinstance(h, dict) and len(h.get("point", ())) == 3),
        "worst_region": str(summary.get("worst_region") or ""),
        "mean_mm": float(summary.get("mean_mm", summary.get("mean_surface_mm", 0.0))),
        "p95_mm": float(summary.get("p95_mm", summary.get("worst_p95_mm", 0.0))),
        "active": True,
    })
    if not bpy.app.background:
        if _OVERLAY_STATE["h3d"] is None:
            _OVERLAY_STATE["h3d"] = bpy.types.SpaceView3D.draw_handler_add(_draw_conform_hotspots_3d, (), "WINDOW", "POST_VIEW")
        if _OVERLAY_STATE["h2d"] is None:
            _OVERLAY_STATE["h2d"] = bpy.types.SpaceView3D.draw_handler_add(_draw_conform_hud, (), "WINDOW", "POST_PIXEL")
        viewport_hud.tag_3d_redraw()


def clear_conform_overlay():
    """Tear down Character Conform 3D hotspot and HUD draw handlers cleanly."""
    _OVERLAY_STATE["active"], _OVERLAY_STATE["hotspots"] = False, ()
    for attr in ("h3d", "h2d"):
        if _OVERLAY_STATE[attr] is not None:
            bpy.types.SpaceView3D.draw_handler_remove(_OVERLAY_STATE[attr], "WINDOW")
            _OVERLAY_STATE[attr] = None
    viewport_hud.tag_3d_redraw()


def estimate_sil2d_vert_mm(verts, view_masks, v_bounds, res=160):
    """Estimate per-vertex silhouette exterior distance in mm for 2D-only heatmap and region diagnostics."""
    from . import char_conform_sil2d as sil2d, ref_board_overlay as ref_ov

    v = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    if not view_masks or len(v) == 0:
        return np.zeros(len(v), dtype=np.float64)
    if v_bounds is not None:
        center, half_ext = np.asarray(v_bounds[0], dtype=np.float64), float(v_bounds[1])
    else:
        center, half_ext = ref_ov.compute_shared_ortho_bounds(v)
    rel, worst = v - center[None, :], np.zeros(len(v), dtype=np.float64)
    for k, raw_m in view_masks.items():
        vid = str(k).lower()
        if vid not in ref_ov._VIEW_BASES or raw_m is None or not np.any(raw_m):
            continue
        m = np.asarray(raw_m, dtype=bool)
        mh, mw = m.shape
        rx, ux, _dx = ref_ov._VIEW_BASES[vid]
        sdf, _, _ = sil2d.compute_mask_sdf(m)
        px = np.clip((rel @ np.array(rx, dtype=np.float64) + half_ext) * (float(mw - 1) / (2.0 * max(half_ext, 1e-6))), 0.0, float(mw - 1))
        py = np.clip((rel @ np.array(ux, dtype=np.float64) + half_ext) * (float(mh - 1) / (2.0 * max(half_ext, 1e-6))), 0.0, float(mh - 1))
        x0, y0 = np.floor(px).astype(np.int64), np.floor(py).astype(np.int64)
        x1, y1, fx, fy = np.minimum(x0 + 1, mw - 1), np.minimum(y0 + 1, mh - 1), px - x0, py - y0
        val = (1.0 - fy) * ((1.0 - fx) * sdf[y0, x0] + fx * sdf[y0, x1]) + fy * ((1.0 - fx) * sdf[y1, x0] + fx * sdf[y1, x1])
        mm_px = (2.0 * half_ext * 1000.0) / float(max(1, max(mw, mh) - 1))
        worst = np.maximum(worst, np.maximum(0.0, val) * mm_px)
    return worst


def _on_load_pre(*_args):
    _HEATMAP_VIEW.clear()
    clear_conform_overlay()


_on_load_pre._bpy_persistent = True


def register():
    app_hooks.add_handler(bpy.app.handlers.load_pre, _on_load_pre)


def unregister():
    _HEATMAP_VIEW.clear()
    clear_conform_overlay()
    app_hooks.remove_handler(bpy.app.handlers.load_pre, _on_load_pre)
