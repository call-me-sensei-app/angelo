# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""5-View Reference Board silhouette audit & live 3D IN/OUT gap marker overlay.

Surfaces Angelo's reference silhouette scoring and mobile device-budget bounds into:
- Pure-NumPy orthographic 5-view (``front``, ``back``, ``left``, ``right``, ``top``) triangle
  silhouette rasterization (runs identically in headless background Blender and GUI viewports).
- Quantitative per-view silhouette IoU, mean/p95/max outline distance in mm, 3D ``IN`` (under-volume)
  and ``OUT`` (over-volume) silhouette gap markers, and triangle/budget verdict.
- Non-destructive ``POST_VIEW`` 3D gap marker overlay + RTL-safe ``POST_PIXEL`` summary HUD with
  ``load_pre`` and ``unregister`` teardown (zero ``.blend`` mutation).
"""

import json, math, os
from pathlib import Path

from .char_precision_spec import REF_VIEWS
from .ui_text import iface_, n_

HUD_TITLE = n_("5-View Reference Audit ({mode})")
HUD_SUMMARY_FMT = n_("Min IoU: {iou} | Worst p95: {p95} mm | {tris} tris")
MODE_LABELS = {"REFERENCE_MESH": n_("Ref Mesh"), "REFERENCE_IMAGES": n_("Ref Images"), "SELF_SYMMETRY": n_("Self Symmetry")}
_OVERLAY_STATE = {
    "active": False, "gaps_in": (), "gaps_out": (), "min_iou": 1.0,
    "worst_p95_mm": 0.0, "tri_count": 0, "mode": "SELF_SYMMETRY", "passed": True, "h3d": None, "h2d": None,
}
_VIEW_BASES = {
    "front": ((1.0, 0.0, 0.0), (0.0, 0.0, 1.0), (0.0, -1.0, 0.0)),
    "back": ((-1.0, 0.0, 0.0), (0.0, 0.0, 1.0), (0.0, 1.0, 0.0)),
    "left": ((0.0, -1.0, 0.0), (0.0, 0.0, 1.0), (-1.0, 0.0, 0.0)),
    "right": ((0.0, 1.0, 0.0), (0.0, 0.0, 1.0), (1.0, 0.0, 0.0)),
    "top": ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)),
}


def compute_shared_ortho_bounds(verts_a, verts_b=None, padding_ratio=0.12):
    """Compute a shared bounding center and cubic half-extent covering ``verts_a`` (and optional ``verts_b``)."""
    import numpy as np
    pts = np.asarray(verts_a, dtype=np.float64)
    if verts_b is not None and len(verts_b) > 0:
        pts = np.vstack([pts, np.asarray(verts_b, dtype=np.float64)])
    lo, hi = pts.min(axis=0), pts.max(axis=0)
    return 0.5 * (lo + hi), max(0.05, 0.5 * float(np.max(hi - lo)) * (1.0 + float(padding_ratio)))


def rasterize_ortho_silhouette(verts, tris, view_id, center, half_ext, resolution=160):
    """Vectorized orthographic silhouette mask and nearest depth buffer for ``view_id``."""
    import numpy as np
    res = max(32, min(512, int(resolution)))
    rx, ux, dx = _VIEW_BASES[str(view_id).lower()]
    rel = np.asarray(verts, dtype=np.float64) - np.asarray(center, dtype=np.float64)[None, :]
    scale = (res - 1) / (2.0 * float(half_ext))
    px = (rel @ np.array(rx, dtype=np.float64) + float(half_ext)) * scale
    py = (rel @ np.array(ux, dtype=np.float64) + float(half_ext)) * scale
    pz = rel @ np.array(dx, dtype=np.float64)
    mask, depth = np.zeros((res, res), dtype=bool), np.full((res, res), -1e9, dtype=np.float64)
    t_arr = np.asarray(tris, dtype=np.int64).reshape(-1, 3)
    if len(t_arr) == 0 or len(rel) == 0:
        return mask, depth
    x0, y0, z0 = px[t_arr[:, 0]], py[t_arr[:, 0]], pz[t_arr[:, 0]]
    x1, y1, z1 = px[t_arr[:, 1]], py[t_arr[:, 1]], pz[t_arr[:, 1]]
    x2, y2, z2 = px[t_arr[:, 2]], py[t_arr[:, 2]], pz[t_arr[:, 2]]
    area = (x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0)
    ix0 = np.maximum(0, np.floor(np.minimum(np.minimum(x0, x1), x2)).astype(np.int64))
    ix1 = np.minimum(res - 1, np.ceil(np.maximum(np.maximum(x0, x1), x2)).astype(np.int64))
    iy0 = np.maximum(0, np.floor(np.minimum(np.minimum(y0, y1), y2)).astype(np.int64))
    iy1 = np.minimum(res - 1, np.ceil(np.maximum(np.maximum(y0, y1), y2)).astype(np.int64))
    vis = (np.abs(area) >= 1e-6) & (ix1 >= ix0) & (iy1 >= iy0)
    if not np.any(vis):
        return mask, depth
    x0, y0, z0, x1, y1, z1 = x0[vis], y0[vis], z0[vis], x1[vis], y1[vis], z1[vis]
    x2, y2, z2, inv_a = x2[vis], y2[vis], z2[vis], 1.0 / area[vis]
    ix0, iy0, bw, bh = ix0[vis], iy0[vis], (ix1[vis] - ix0[vis] + 1), (iy1[vis] - iy0[vis] + 1)

    def _splat(tid, gx, gy):
        w0 = ((x1[tid] - gx) * (y2[tid] - gy) - (x2[tid] - gx) * (y1[tid] - gy)) * inv_a[tid]
        w1 = ((x2[tid] - gx) * (y0[tid] - gy) - (x0[tid] - gx) * (y2[tid] - gy)) * inv_a[tid]
        w2 = 1.0 - w0 - w1
        ins = (w0 >= -1e-4) & (w1 >= -1e-4) & (w2 >= -1e-4)
        if np.any(ins):
            ti, oy, ox = tid[ins], gy[ins].astype(np.int64), gx[ins].astype(np.int64)
            mask[oy, ox] = True
            np.maximum.at(depth, (oy, ox), w0[ins] * z0[ti] + w1[ins] * z1[ti] + w2[ins] * z2[ti])

    one = (bw == 1) & (bh == 1)
    if np.any(one):
        oi = np.flatnonzero(one)
        _splat(oi, ix0[oi].astype(np.float64), iy0[oi].astype(np.float64))
    rem = np.flatnonzero(~one)
    if len(rem):
        counts = bw[rem] * bh[rem]
        cs, n, s0 = np.cumsum(counts), len(rem), 0
        while s0 < n:
            s1 = max(int(np.searchsorted(cs, (cs[s0 - 1] if s0 > 0 else 0) + 250000, side="right")), s0 + 1)
            cc = counts[s0:s1]
            tid = np.repeat(rem[s0:s1], cc)
            loc = np.arange(len(tid), dtype=np.int64) - np.repeat(np.cumsum(cc) - cc, cc)
            bwr = bw[tid]
            _splat(tid, (ix0[tid] + (loc % bwr)).astype(np.float64), (iy0[tid] + (loc // bwr)).astype(np.float64))
            s0 = s1
    return mask, depth


def _boundary_pixels(mask):
    import numpy as np
    if not np.any(mask):
        return np.zeros((0, 2), dtype=np.float64)
    p = np.pad(mask, 1, mode="constant", constant_values=False)
    eroded = p[1:-1, 1:-1] & p[:-2, 1:-1] & p[2:, 1:-1] & p[1:-1, :-2] & p[1:-1, 2:]
    ys, xs = np.nonzero(mask & (~eroded))
    return np.column_stack([xs.astype(np.float64), ys.astype(np.float64)])


def _symmetric_outline_error(mask_tgt, mask_ref):
    import numpy as np
    from .char_conform_sil2d_sdf import _boundary_mask, _edt2d_sq
    bt, br = _boundary_mask(mask_tgt), _boundary_mask(mask_ref)
    if not np.any(bt) or not np.any(br):
        return 0.0, 0.0, 0.0
    dt = np.sqrt(np.maximum(_edt2d_sq(br)[bt].astype(np.float64), 0.0))
    dr = np.sqrt(np.maximum(_edt2d_sq(bt)[br].astype(np.float64), 0.0))
    both = np.concatenate([dt, dr])
    return float(np.mean(both)), float(np.percentile(both, 95)), float(np.max(both))


def _unproject_pixel(ix, iy, depth_val, view_id, center, half_ext, resolution):
    import numpy as np
    rx, ux, dx = _VIEW_BASES[str(view_id).lower()]
    inv_scale = (2.0 * float(half_ext)) / float(max(1, resolution - 1))
    r_c, u_c, d_c = float(ix) * inv_scale - float(half_ext), float(iy) * inv_scale - float(half_ext), float(depth_val) if depth_val > -1e8 else 0.0
    pt = np.asarray(center, dtype=np.float64) + np.array(rx) * r_c + np.array(ux) * u_c + np.array(dx) * d_c
    return (round(float(pt[0]), 4), round(float(pt[1]), 4), round(float(pt[2]), 4))


def _extract_image_coverage(img):
    """Extract continuous ``[0, 1]`` foreground coverage from an image (alpha or chroma-weighted adaptive RGB)."""
    import numpy as np
    from .char_conform_sil2d_sdf import clean_mask_specks
    w, h = int(img.size[0]), int(img.size[1])
    if w <= 0 or h <= 0:
        return None
    px = np.empty(w * h * 4, dtype=np.float32)
    img.pixels.foreach_get(px)
    rgba = px.reshape((h, w, 4))
    if float(np.min(rgba[:, :, 3])) < 0.95:
        cov = np.clip(rgba[:, :, 3].astype(np.float64), 0.0, 1.0)
    else:
        rgb = rgba[:, :, :3].astype(np.float64)
        border = np.concatenate([rgb[0, :], rgb[-1, :], rgb[1:-1, 0], rgb[1:-1, -1]], axis=0) if (h >= 2 and w >= 2) else rgb.reshape(-1, 3)
        diff = rgb - np.median(border, axis=0)[None, None, :]
        dl = 0.299 * diff[:, :, 0] + 0.587 * diff[:, :, 1] + 0.114 * diff[:, :, 2]
        dist = np.sqrt(dl * dl + 2.25 * np.sum((diff - dl[:, :, None]) ** 2, axis=2))
        bd = np.concatenate([dist[0, :], dist[-1, :], dist[1:-1, 0], dist[1:-1, -1]]) if (h >= 2 and w >= 2) else dist.ravel()
        med_b = float(np.median(bd))
        sigma = max(1.4826 * float(np.median(np.abs(bd - med_b))), med_b)
        thr = float(np.clip(max(0.06, 4.5 * sigma), 0.05, 0.16))
        cov = np.clip(0.5 + (dist - thr) / (2.0 * max(0.35 * thr, 0.025)), 0.0, 1.0)
    fg_raw = cov >= 0.5
    cnt = int(np.count_nonzero(fg_raw))
    if not (0 < cnt < fg_raw.size):
        return None
    fg = clean_mask_specks(fg_raw)
    if not np.any(fg):
        return None
    dil = fg
    for _ in range(2):
        p = np.pad(dil, 1, mode="constant", constant_values=False)
        dil = p[:-2, :-2] | p[:-2, 1:-1] | p[:-2, 2:] | p[1:-1, :-2] | p[1:-1, 1:-1] | p[1:-1, 2:] | p[2:, :-2] | p[2:, 1:-1] | p[2:, 2:]
    return np.where(dil, cov, 0.0)


def _extract_image_foreground(img):
    cov = _extract_image_coverage(img)
    return None if cov is None else (cov >= 0.5)


def _sample_ref_plane_masks(scene, views, center, half_ext, resolution):
    """Extract orthographic silhouette masks from loaded ``Angelo_Ref_{VIEW}`` EMPTY image planes."""
    import numpy as np
    if scene is None:
        return {}
    res = max(32, min(512, int(resolution)))
    rc, uc = np.meshgrid(*([np.linspace(-float(half_ext), float(half_ext), res, dtype=np.float64)] * 2))
    c_arr, masks = np.asarray(center, dtype=np.float64), {}
    for vid in views:
        want = f"angelo_ref_{str(vid).lower()}"
        emp = next((o for o in scene.objects if o.name.lower() == want and getattr(o, "type", "") == "EMPTY"
                    and getattr(o, "empty_display_type", "") == "IMAGE"), None)
        img = getattr(emp, "data", None) if emp is not None else None
        fg = _extract_image_foreground(img) if (img is not None and hasattr(img, "pixels")) else None
        if fg is None:
            continue
        ih, iw = fg.shape
        disp = float(getattr(emp, "empty_display_size", 1.0))
        plane_w, plane_h = max(1e-5, disp * iw / max(iw, ih)), max(1e-5, disp * ih / max(iw, ih))
        off, mw = getattr(emp, "empty_image_offset", (-0.5, -0.5)), np.array(emp.matrix_world, dtype=np.float64)
        loc, ex, ey = mw[:3, 3], mw[:3, 0], mw[:3, 1]
        ex2, ey2 = max(1e-8, float(np.dot(ex, ex))), max(1e-8, float(np.dot(ey, ey)))
        rx, ux, dx = _VIEW_BASES[str(vid).lower()]
        r_ax, u_ax, d_ax = np.array(rx, dtype=np.float64), np.array(ux, dtype=np.float64), np.array(dx, dtype=np.float64)
        base = (c_arr - loc) - float(np.dot(c_arr - loc, d_ax)) * d_ax
        rel = base[None, None, :] + rc[:, :, None] * r_ax + uc[:, :, None] * u_ax
        u_norm, v_norm = ((rel @ ex) / ex2) / plane_w - float(off[0]), ((rel @ ey) / ey2) / plane_h - float(off[1])
        valid = (u_norm >= 0.0) & (u_norm <= 1.0) & (v_norm >= 0.0) & (v_norm <= 1.0)
        ix = np.clip(np.round(u_norm * max(iw - 1, 1)).astype(np.int32), 0, iw - 1)
        iy = np.clip(np.round(v_norm * max(ih - 1, 1)).astype(np.int32), 0, ih - 1)
        out = np.zeros((res, res), dtype=bool)
        out[valid] = fg[iy[valid], ix[valid]]
        if np.any(out):
            masks[str(vid).upper()] = out
    return masks


def _resolve_ref_masks(views, center, half_ext, resolution, scene, ref_image_masks):
    import numpy as np

    if ref_image_masks:
        res = max(32, min(512, int(resolution)))
        return {str(k).upper(): arr for k, m in ref_image_masks.items() for arr in (np.asarray(m, dtype=bool),) if arr.shape == (res, res) and np.any(arr)}
    if scene is None:
        try:
            import bpy
            scene = getattr(bpy.context, "scene", None)
        except Exception:
            scene = None
    return _sample_ref_plane_masks(scene, views, center, half_ext, resolution)


def audit_meshes_five_views(
    target_verts, target_tris, ref_verts=None, ref_tris=None, *,
    views=REF_VIEWS, resolution=160, iou_min=0.85, p95_mm_max=12.0,
    tri_budget=25000, scene=None, ref_image_masks=None,
):
    """Score target mesh silhouette against a reference mesh, loaded 2D ref-board images, or self-symmetry."""
    import numpy as np

    tv, tt = np.asarray(target_verts, dtype=np.float64), np.asarray(target_tris, dtype=np.int32).reshape(-1, 3)
    img_masks = {}
    if ref_verts is None or ref_tris is None:
        rv, rt = tv.copy(), tt[:, ::-1].copy()
        rv[:, 0] = -rv[:, 0]
        center, half_ext = compute_shared_ortho_bounds(tv, rv)
        img_masks = _resolve_ref_masks(views, center, half_ext, resolution, scene, ref_image_masks)
        mode = "REFERENCE_IMAGES" if img_masks else "SELF_SYMMETRY"
    else:
        rv, rt = np.asarray(ref_verts, dtype=np.float64), np.asarray(ref_tris, dtype=np.int32).reshape(-1, 3)
        center, half_ext = compute_shared_ortho_bounds(tv, rv)
        mode = "REFERENCE_MESH"

    mm_per_px = (2.0 * half_ext * 1000.0) / float(max(1, int(resolution) - 1))
    per_view, gaps_in, gaps_out, compared_n = {}, [], [], 0
    min_iou, worst_p95, all_passed = 1.0, 0.0, True

    for vid in views:
        vkey = str(vid).upper()
        if mode == "REFERENCE_IMAGES" and vkey not in img_masks:
            per_view[vid] = {"status": "not_compared", "source": "NONE", "passed": None}
            continue
        m_t, d_t = rasterize_ortho_silhouette(tv, tt, vid, center, half_ext, resolution=resolution)
        if vkey in img_masks:
            m_r, d_r, v_src = img_masks[vkey], np.zeros_like(d_t), "REFERENCE_IMAGE"
        else:
            m_r, d_r = rasterize_ortho_silhouette(rv, rt, vid, center, half_ext, resolution=resolution)
            v_src = mode if mode == "REFERENCE_MESH" else "SELF_SYMMETRY"
        inter, union = int(np.count_nonzero(m_t & m_r)), int(np.count_nonzero(m_t | m_r))
        iou = float(inter) / float(union) if union > 0 else 1.0
        mean_px, p95_px, max_px = _symmetric_outline_error(m_t, m_r)
        mean_mm, p95_mm, max_mm = mean_px * mm_per_px, p95_px * mm_per_px, max_px * mm_per_px
        v_pass = (iou >= float(iou_min)) and (p95_mm <= float(p95_mm_max))
        min_iou, worst_p95, all_passed = min(min_iou, iou), max(worst_p95, p95_mm), all_passed and v_pass
        compared_n += 1
        in_ys, in_xs = np.nonzero(m_r & (~m_t))
        out_ys, out_xs = np.nonzero(m_t & (~m_r))
        for xs, ys, dep, dst in ((in_xs, in_ys, d_r, gaps_in), (out_xs, out_ys, d_t, gaps_out)):
            for k in range(0, len(xs), max(1, len(xs) // 8)):
                ix, iy = int(xs[k]), int(ys[k])
                dst.append(_unproject_pixel(ix, iy, dep[iy, ix], vid, center, half_ext, resolution))
        per_view[vid] = {
            "status": "compared", "iou": round(iou, 4), "mean_mm": round(mean_mm, 3), "p95_mm": round(p95_mm, 3),
            "max_mm": round(max_mm, 3), "in_pixels": int(len(in_xs)), "out_pixels": int(len(out_xs)),
            "source": v_src, "passed": v_pass,
        }
    if compared_n == 0:
        min_iou, all_passed = 0.0, False

    tri_count = int(len(tt))
    within_budget = tri_count <= int(tri_budget)
    return {
        "mode": mode, "views": per_view, "min_iou": round(min_iou, 4),
        "worst_p95_mm": round(worst_p95, 3), "tri_count": tri_count,
        "tri_budget": int(tri_budget), "within_budget": within_budget,
        "passed": all_passed and within_budget, "gaps_in": gaps_in[:40], "gaps_out": gaps_out[:40],
    }


def _cross_lines(pts, arm=0.008):
    segs = []
    for x, y, z in pts:
        segs.extend(((x - arm, y, z), (x + arm, y, z), (x, y - arm, z), (x, y + arm, z), (x, y, z - arm), (x, y, z + arm)))
    return segs


def _draw_ref_audit_3d():
    if not _OVERLAY_STATE["active"]:
        return
    import gpu
    from gpu_extras.batch import batch_for_shader
    from . import ui_tokens as tk
    prev = (gpu.state.blend_get(), gpu.state.depth_test_get(), gpu.state.point_size_get(), gpu.state.line_width_get())
    try:
        gpu.state.depth_test_set("NONE"); gpu.state.blend_set("ALPHA")
        gpu.state.point_size_set(8.0); gpu.state.line_width_set(2.0)
        shader = gpu.shader.from_builtin("UNIFORM_COLOR"); shader.bind()
        with tk.themed():
            for key, col in (("gaps_in", tk.CORAL), ("gaps_out", tk.TEAL)):
                pts = list(_OVERLAY_STATE[key])
                if pts:
                    shader.uniform_float("color", col)
                    batch_for_shader(shader, "POINTS", {"pos": pts}).draw(shader)
                    batch_for_shader(shader, "LINES", {"pos": _cross_lines(pts)}).draw(shader)
    finally:
        gpu.state.blend_set(prev[0]); gpu.state.depth_test_set(prev[1])
        gpu.state.point_size_set(prev[2]); gpu.state.line_width_set(prev[3])


def draw_ref_audit_hud(context=None):
    """Bottom-center glass HUD pill showing 5-View Reference Audit mode and summary metrics."""
    if not _OVERLAY_STATE["active"]:
        return
    import bpy
    from . import canvas_rtl, viewport_hud
    region = getattr(context or bpy.context, "region", None)
    if region is None:
        return
    mode_lbl = iface_(MODE_LABELS.get(_OVERLAY_STATE.get("mode", "SELF_SYMMETRY"), MODE_LABELS["SELF_SYMMETRY"]))
    line1 = iface_(HUD_TITLE, mode=mode_lbl)
    line2 = iface_(HUD_SUMMARY_FMT, iou="%.3f" % _OVERLAY_STATE["min_iou"],
                   p95="%.2f" % _OVERLAY_STATE["worst_p95_mm"], tris=_OVERLAY_STATE["tri_count"])
    canvas_rtl.begin(region.width)
    try:
        with canvas_rtl.unmirrored():
            viewport_hud.draw_hud_pill(region, canvas_rtl.visual(line1), canvas_rtl.visual(line2),
                                       position="bottom_center", accent_warn=not _OVERLAY_STATE.get("passed", True))
    finally:
        canvas_rtl.end()


def set_overlay_report(report):
    """Activate or update the live 3D IN/OUT silhouette gap marker overlay."""
    import bpy
    from . import viewport_hud
    _OVERLAY_STATE.update({
        "gaps_in": tuple(report.get("gaps_in") or ()), "gaps_out": tuple(report.get("gaps_out") or ()),
        "min_iou": float(report.get("min_iou", 1.0)), "worst_p95_mm": float(report.get("worst_p95_mm", 0.0)),
        "tri_count": int(report.get("tri_count", 0)), "mode": str(report.get("mode", "SELF_SYMMETRY")),
        "passed": bool(report.get("passed", True)), "active": True,
    })
    if not bpy.app.background:
        if _OVERLAY_STATE["h3d"] is None:
            _OVERLAY_STATE["h3d"] = bpy.types.SpaceView3D.draw_handler_add(_draw_ref_audit_3d, (), "WINDOW", "POST_VIEW")
        if _OVERLAY_STATE["h2d"] is None:
            _OVERLAY_STATE["h2d"] = bpy.types.SpaceView3D.draw_handler_add(draw_ref_audit_hud, (), "WINDOW", "POST_PIXEL")
        viewport_hud.tag_3d_redraw()


def stage_pending_ref_board_overlay(context, report):
    """Store a ref-board audit report in staged extras so PREVIEW never leaks global overlay state."""
    context.extras["v250_ref_board_overlay"] = dict(report)


def install_pending_ref_board_overlay(stage, live_scene=None, undo_journal=None):
    """Install a staged ref-board audit overlay onto the live viewport during APPLY, with rollback safety."""
    extras = getattr(stage, "extras", None)
    report = extras.get("v250_ref_board_overlay") if isinstance(extras, dict) else None
    if not report:
        return False
    prev_state = {k: _OVERLAY_STATE[k] for k in ("active", "gaps_in", "gaps_out", "min_iou", "worst_p95_mm", "tri_count", "mode", "passed")}
    if undo_journal is not None:
        undo_journal.append(lambda prev=prev_state: set_overlay_report(prev) if prev["active"] else clear_overlay())
    set_overlay_report(report)
    return True


def load_reference_board_images(scene, image_paths_by_view, *, target_height_m=1.70, distance_m=1.20):
    """Create camera-matched orthographic EMPTY reference image planes for FRONT/BACK/LEFT/RIGHT/TOP."""
    import bpy
    from . import policy_deny_read, refusal_codes, v300_path_guard
    from .refusal_codes import RefusalError
    if scene is None: raise ValueError("load_reference_board_images requires a valid scene")
    h, d = max(0.1, float(target_height_m)), max(0.1, float(distance_m))
    transforms = {
        "FRONT": ((0.0, d, h * 0.5), (math.pi * 0.5, 0.0, 0.0)), "BACK": ((0.0, -d, h * 0.5), (math.pi * 0.5, 0.0, math.pi)),
        "LEFT": ((-d, 0.0, h * 0.5), (math.pi * 0.5, 0.0, -math.pi * 0.5)), "RIGHT": ((d, 0.0, h * 0.5), (math.pi * 0.5, 0.0, math.pi * 0.5)),
        "TOP": ((0.0, 0.0, -0.05), (0.0, 0.0, 0.0)),
    }
    validated = []
    for raw_view, raw_path in (image_paths_by_view or {}).items():
        vid = str(raw_view).upper()
        if vid not in transforms or not raw_path: continue
        raw_text = str(raw_path).strip()
        abs_text = bpy.path.abspath(raw_text) if hasattr(getattr(bpy, "path", None), "abspath") else raw_text
        try:
            resolved = v300_path_guard.require_read_path(abs_text or raw_text, forbid_symlinks=True)
        except RefusalError as err:
            if str(err) == policy_deny_read.TOOL_DENIED:
                raise refusal_codes.coded(policy_deny_read.Denied(policy_deny_read.TOOL_DENIED), "READ_ONLY") from err
            raise
        if not resolved.is_file():
            raise FileNotFoundError(f"Reference image not found for {vid}: {resolved.name}")
        validated.append((vid, resolved))
    col = bpy.data.collections.get("Angelo_RefBoard") or bpy.data.collections.new("Angelo_RefBoard")
    if col.name not in scene.collection.children: scene.collection.children.link(col)
    loaded_views, obj_names = [], []
    for vid, p in validated:
        img, name = bpy.data.images.load(str(p), check_existing=True), f"Angelo_Ref_{vid}"
        emp = scene.objects.get(name) or bpy.data.objects.get(name)
        if emp is None or emp.type != "EMPTY": emp = bpy.data.objects.new(name, None); col.objects.link(emp)
        elif emp.name not in col.objects: col.objects.link(emp)
        emp.empty_display_type, emp.data, emp.empty_display_size = "IMAGE", img, h
        emp.use_empty_image_alpha, emp.color = True, (1.0, 1.0, 1.0, 0.55)
        emp.location, emp.rotation_euler = transforms[vid]
        loaded_views.append(vid); obj_names.append(emp.name)
    return {"loaded_views": loaded_views, "objects": obj_names, "missing_paths": []}


def export_pre_review_audit_sheet(obj, report, out_path=None):
    """Build (and optionally save as JSON) a structured geometry + budget + 5-view IoU pre-review audit sheet."""
    vert_count, poly_count, quad_ratio, non_manifold_edges = 0, 0, 0.0, 0
    obj_name = getattr(obj, "name", "") if obj is not None else ""
    if obj is not None and getattr(obj, "type", "") == "MESH" and getattr(obj, "data", None) is not None:
        import bmesh
        mesh = obj.data
        vert_count, poly_count = len(mesh.vertices), len(mesh.polygons)
        if poly_count > 0:
            quad_ratio = round(sum(1 for p in mesh.polygons if len(p.vertices) == 4) / float(poly_count), 4)
        bm = bmesh.new(); bm.from_mesh(mesh)
        try:
            non_manifold_edges = sum(1 for e in bm.edges if not e.is_manifold and not e.is_boundary)
        finally:
            bm.free()
    sheet = {
        "object": obj_name,
        "geometry": {"vertices": vert_count, "polygons": poly_count, "quad_ratio": quad_ratio, "non_manifold_edges": non_manifold_edges},
        "budget": {"tri_count": int(report.get("tri_count", 0)), "tri_budget": int(report.get("tri_budget", 25000)), "within_budget": bool(report.get("within_budget", True))},
        "silhouette": {
            "mode": str(report.get("mode", "SELF_SYMMETRY")), "min_iou": float(report.get("min_iou", 1.0)),
            "worst_p95_mm": float(report.get("worst_p95_mm", 0.0)), "views": dict(report.get("views") or {}),
            "gaps_in_count": len(report.get("gaps_in") or ()), "gaps_out_count": len(report.get("gaps_out") or ()),
        },
        "passed": bool(report.get("passed", False)) and non_manifold_edges == 0,
    }
    if out_path is not None:
        from . import owned_paths
        dest = Path(os.path.abspath(os.path.expanduser(str(out_path))))
        owned_paths.require_writable(dest); dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(json.dumps(sheet, indent=2, sort_keys=True), encoding="utf-8")
        sheet["out_path"] = str(dest)
    return sheet


def clear_overlay():
    """Clear 5-view reference audit overlay and remove GPU draw handlers cleanly."""
    import bpy
    from . import viewport_hud
    _OVERLAY_STATE["active"], _OVERLAY_STATE["gaps_in"], _OVERLAY_STATE["gaps_out"] = False, (), ()
    for attr in ("h3d", "h2d"):
        if _OVERLAY_STATE[attr] is not None:
            bpy.types.SpaceView3D.draw_handler_remove(_OVERLAY_STATE[attr], "WINDOW")
            _OVERLAY_STATE[attr] = None
    viewport_hud.tag_3d_redraw()


def _on_load_pre(*_args): clear_overlay()
_on_load_pre._bpy_persistent = True


def register():
    try:
        import bpy
        from . import app_hooks
        app_hooks.add_handler(bpy.app.handlers.load_pre, _on_load_pre)
    except ImportError:
        return


def unregister():
    clear_overlay()
    try:
        import bpy
        from . import app_hooks
        app_hooks.remove_handler(bpy.app.handlers.load_pre, _on_load_pre)
    except ImportError:
        return
