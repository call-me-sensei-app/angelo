# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Consecutive-look pixel diff and target-region projection helpers for ``view_render``."""

from . import takes_review, view_cache
from .view_framing import clamp_region_fractions, project_points_to_region
from .view_picture import MIN_REGION_PIXELS
from .view_spec import MIN_REGION

_last_looks = view_cache.LastLookStore()
view_cache.register_clear_hook("view_render_last_looks", _last_looks.clear)

# Engines verified deterministic on A/A looks under engine retention; withheld for any other engine.
CHANGE_ENGINES = frozenset({"CYCLES", "BLENDER_EEVEE", "BLENDER_EEVEE_NEXT", "BLENDER_WORKBENCH"})


def _camera_key(camera):
    """Hashable 7-decimal camera fingerprint for matching consecutive looks, or None."""
    if not isinstance(camera, dict):
        return None
    mw, pm = camera.get("matrix_world"), camera.get("projection_matrix")
    if mw is None or pm is None:
        return None
    try:
        return (
            camera.get("projection"),
            tuple(round(float(v), 7) for row in mw for v in row),
            tuple(round(float(v), 7) for row in pm for v in row),
        )
    except (TypeError, ValueError):
        return None


def _target_region(window, objects, proj_camera, full_size, resolution, view_capture):
    """Project visible targets into a ready-to-use ``[left, top, right, bottom]`` region, or None."""
    if not objects or proj_camera is None:
        return None
    layer = getattr(window, "view_layer", None)
    for obj in objects:
        vp_visible = bool(obj.visible_get(view_layer=layer)) if hasattr(obj, "visible_get") else True
        render_visible = not bool(getattr(obj, "hide_render", False))
        # Omit rather than emit a misleading box when viewport and render visibility disagree.
        if not vp_visible or vp_visible != render_visible:
            return None
    try:
        points, _truncated = view_capture._framing_points(window, objects)
    except RuntimeError:
        return None
    return project_points_to_region(
        points, proj_camera, full_size, margin=0.06,
        min_region=MIN_REGION, min_pixels=MIN_REGION_PIXELS, target_resolution=resolution,
    )


def _changed_region(prev_rgb, curr_rgb, region, full_size, resolution, threshold):
    """Bounding box of changed pixels mapped to full-frame top-left fractions, ready for ``region``."""
    np = takes_review.np
    if np is not None and isinstance(prev_rgb, np.ndarray) and isinstance(curr_rgb, np.ndarray):
        if prev_rgb.shape != curr_rgb.shape or prev_rgb.ndim != 3:
            return None
        height, width = prev_rgb.shape[:2]
        mask = np.abs(curr_rgb.astype(np.int16) - prev_rgb.astype(np.int16)).max(axis=2) > threshold
        if not np.any(mask):
            return None
        ys, xs = np.nonzero(mask)
        x0, x1 = int(xs.min()) / float(width), (int(xs.max()) + 1) / float(width)
        y0, y1 = int(ys.min()) / float(height), (int(ys.max()) + 1) / float(height)
    else:
        return None
    if region:
        rl, rt, rr, rb = region
        fl, fr = rl + x0 * (rr - rl), rl + x1 * (rr - rl)
        ft, fb = rt + y0 * (rb - rt), rt + y1 * (rb - rt)
    else:
        fl, ft, fr, fb = x0, y0, x1, y1
    return clamp_region_fractions(
        fl, ft, fr, fb, full_size, margin=0.02,
        min_region=MIN_REGION, min_pixels=MIN_REGION_PIXELS, target_resolution=resolution,
    )


def _compare_and_remember(context, ref_path, view_id, width, height, *, complete, engine, samples,
                          device, cpu_fast_gi, cpu_draft, denoised):
    """Compare a finished look against the conversation's previous matching look and update the baseline."""
    session = context["session"]
    camera_key = context.get("camera_key")
    if not (complete and not context.get("own_border") and camera_key is not None and engine in CHANGE_ENGINES):
        _last_looks.drop(session)
        return None
    try:
        decoded = takes_review.decode_png_rgb(ref_path)
    except OSError:
        decoded = None
    if decoded is None:
        _last_looks.drop(session)
        return None
    dec_w, dec_h, _bd, _ch, curr_rgb = decoded
    key = (
        session,
        context["epoch"],
        context["scene"],
        context["frame"],
        camera_key,
        (int(width), int(height)),
        tuple(context["region"]) if context.get("region") else None,
        tuple(context["frame_size"]),
        engine,
        samples,
        device,
        bool(cpu_fast_gi),
        bool(cpu_draft),
        denoised,
    )
    prev = _last_looks.get(session)
    _last_looks.put(session, key=key, view_id=view_id, rgb=curr_rgb, width=dec_w, height=dec_h)
    if prev is None or prev["key"] != key or (prev["width"], prev["height"]) != (dec_w, dec_h):
        return None
    diff = takes_review.compute_rgb_diff(prev["rgb"], curr_rgb)
    if diff is None:
        return None
    change = {
        "previous_view_id": prev["view_id"],
        "identical": diff["identical"],
        "changed_pixels": diff["changed_pixels"],
        "changed_pct": diff["changed_pct"],
        "mean_abs_diff": diff["mean_abs_diff"],
        "max_abs_diff": diff["max_abs_diff"],
    }
    if diff["changed_pixels"] > 0:
        ch_reg = _changed_region(
            prev["rgb"], curr_rgb, context.get("region"),
            context.get("full_size") or context["frame_size"], context["resolution"], diff["threshold"],
        )
        if ch_reg is not None:
            change["changed_region"] = ch_reg
    return change
