# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Non-destructive 3D Viewport Reference Shape & Step Guide Overlay System.

Pure GPU ``SpaceView3D`` ``POST_VIEW`` + ``POST_PIXEL`` overlay for manual guided learning:
renders glowing 3D reference curves (start dots + chevrons), translucent ghost ribbons,
arrows, rings, wireframe boxes, joint spheres, target points, live object bounding-box
callouts, projected 2D badges, and a compact RTL-aware Step Guide HUD pill with mini
progress bar and shortcut keycap. Performs ZERO ``.blend`` mutations or ``as_pointer()``.
"""

import copy
import math

from . import hair_sculpt_math as hmath, ui_tokens

_ACCENT_TOKENS = ("TEAL", "AMBER", "CORAL", "RUNNING", "FOCUS")
_BOX_EDGES = ((0, 1), (1, 2), (2, 3), (3, 0), (4, 5), (5, 6), (6, 7), (7, 4), (0, 4), (1, 5), (2, 6), (3, 7))
_STATE = {"guide": None}
_HANDLES = {"view": None, "pixel": None}


def _vec3(raw):
    if not isinstance(raw, (list, tuple)) or len(raw) != 3:
        raise ValueError("Expected a 3D point [x, y, z]")
    out = tuple(float(v) for v in raw if not isinstance(v, bool) and isinstance(v, (int, float)) and math.isfinite(v))
    if len(out) != 3:
        raise ValueError("Coordinates must be finite numbers")
    return out

def _orthonormal_basis(axis):
    n = hmath.v_norm(axis, (0.0, 0.0, 1.0))
    u = hmath.v_norm(hmath.v_cross((1.0, 0.0, 0.0) if abs(n[2]) > 0.9 else (0.0, 0.0, 1.0), n), (1.0, 0.0, 0.0))
    return u, hmath.v_norm(hmath.v_cross(n, u), (0.0, 1.0, 0.0)), n

def _rotate_euler(pt, rot):
    x, y, z = pt; rx, ry, rz = rot
    if abs(rx) > 1e-9:
        c, s = math.cos(rx), math.sin(rx); y, z = y * c - z * s, y * s + z * c
    if abs(ry) > 1e-9:
        c, s = math.cos(ry), math.sin(ry); x, z = x * c + z * s, -x * s + z * c
    if abs(rz) > 1e-9:
        c, s = math.cos(rz), math.sin(rz); x, y = x * c - y * s, x * s + y * c
    return (x, y, z)

def build_curve_chevrons(pts, *, fracs=(0.35, 0.70)):
    """Build directional 3D chevron line pairs along a polyline ``pts``."""
    if len(pts) < 2:
        return []
    cum = [0.0]
    for i in range(1, len(pts)):
        cum.append(cum[-1] + hmath.v_dist(pts[i], pts[i - 1]))
    total = cum[-1]
    if total < 1e-5:
        return []
    wing, segs = max(0.006, min(0.022, total * 0.075)), []
    for frac in fracs:
        target, idx = total * frac, 0
        while idx + 1 < len(cum) - 1 and cum[idx + 1] < target:
            idx += 1
        a, b = pts[idx], pts[idx + 1]
        t = hmath.clamp((target - cum[idx]) / max(cum[idx + 1] - cum[idx], 1e-8), 0.0, 1.0)
        tip, tang = hmath.v_lerp(a, b, t), hmath.v_norm(hmath.v_sub(b, a), (0.0, 0.0, -1.0))
        u, v, _n = _orthonormal_basis(tang)
        back = hmath.v_sub(tip, hmath.v_scale(tang, wing))
        for axis in (u, v):
            segs.extend((hmath.v_add(back, hmath.v_scale(axis, wing * 0.62)), tip,
                         hmath.v_sub(back, hmath.v_scale(axis, wing * 0.62)), tip))
    return segs

def build_arrow_segments(start, end):
    """Build 3D arrow shaft + 4-fin arrowhead segments."""
    delta = hmath.v_sub(end, start)
    length = hmath.v_len(delta)
    if length < 1e-6:
        return []
    tang = hmath.v_scale(delta, 1.0 / length)
    u, v, _n = _orthonormal_basis(tang)
    hlen = max(0.012, min(0.08, length * 0.20))
    base = hmath.v_sub(end, hmath.v_scale(tang, hlen))
    return [start, end] + [p for side in (u, hmath.v_scale(u, -1.0), v, hmath.v_scale(v, -1.0))
                           for p in (hmath.v_add(base, hmath.v_scale(side, hlen * 0.42)), end)]

def build_ring_polyline(center, normal=(0.0, 0.0, 1.0), radius=0.05, segments=32):
    """Build closed 3D circle points around ``center`` orthogonal to ``normal``."""
    u, v, _n = _orthonormal_basis(normal)
    r, n = max(1e-4, float(radius)), max(12, int(segments))
    return [(center[0] + u[0] * math.cos(a) * r + v[0] * math.sin(a) * r,
             center[1] + u[1] * math.cos(a) * r + v[1] * math.sin(a) * r,
             center[2] + u[2] * math.cos(a) * r + v[2] * math.sin(a) * r)
            for a in ((2.0 * math.pi * i) / float(n) for i in range(n + 1))]

def build_box_edges(center, size, rotation=(0.0, 0.0, 0.0)):
    """Build 12 edges (24 line endpoints) of an oriented wireframe box."""
    hx, hy, hz = size[0] * 0.5, size[1] * 0.5, size[2] * 0.5
    corners = [hmath.v_add(center, _rotate_euler(pt, rotation)) for pt in (
        (-hx, -hy, -hz), (hx, -hy, -hz), (hx, hy, -hz), (-hx, hy, -hz),
        (-hx, -hy, hz), (hx, -hy, hz), (hx, hy, hz), (-hx, hy, hz))]
    return [corners[i] for pair in _BOX_EDGES for i in pair]

def build_sphere_circles(center, radius, segments=24):
    """Build 3 orthogonal great circles representing a target/joint sphere."""
    return tuple(build_ring_polyline(center, ax, radius, segments) for ax in ((0.0, 0.0, 1.0), (0.0, 1.0, 0.0), (1.0, 0.0, 0.0)))


def _normalize_ribbon(item):
    if "grid" in item:
        grid = item["grid"]
        if not isinstance(grid, (list, tuple)) or len(grid) < 2 or len(grid[0]) < 2:
            raise ValueError("Ribbon grid needs at least 2x2 points")
        nv, nu = len(grid), len(grid[0])
        verts = tuple(_vec3(pt) for row in grid for pt in row)
        tris = tuple(t for iv in range(nv - 1) for iu in range(nu - 1)
                     for t in ((iv * nu + iu, iv * nu + iu + 1, (iv + 1) * nu + iu + 1),
                               (iv * nu + iu, (iv + 1) * nu + iu + 1, (iv + 1) * nu + iu)))
        edges = tuple([(iu, iu + 1) for iu in range(nu - 1)] + [((nv - 1) * nu + iu, (nv - 1) * nu + iu + 1) for iu in range(nu - 1)]
                      + [(iv * nu, (iv + 1) * nu) for iv in range(nv - 1)] + [(iv * nu + nu - 1, (iv + 1) * nu + nu - 1) for iv in range(nv - 1)])
        return {"verts": verts, "tris": tris, "edges": edges}
    verts = tuple(_vec3(pt) for pt in item.get("verts", ()))
    nv = len(verts)
    return {"verts": verts,
            "tris": tuple((t[0], t[1], t[2]) for t in item.get("tris", ()) if len(t) == 3 and all(isinstance(i, int) and 0 <= i < nv for i in t)),
            "edges": tuple((e[0], e[1]) for e in item.get("edges", ()) if len(e) == 2 and all(isinstance(i, int) and 0 <= i < nv for i in e))}


def _normalize_color(color):
    if isinstance(color, str):
        tok = color.strip().upper()
        return tok if tok in _ACCENT_TOKENS else "TEAL"
    if isinstance(color, (list, tuple)) and len(color) in (3, 4):
        vals = [max(0.0, min(1.0, float(c))) for c in color]
        return tuple(vals + ([1.0] if len(vals) == 3 else []))
    return "TEAL"


def _normalize_boxes(raw_boxes):
    out = []
    for it in raw_boxes or ():
        if not isinstance(it, dict):
            continue
        if "min" in it and "max" in it:
            lo, hi = _vec3(it["min"]), _vec3(it["max"])
            c, sz, rot = tuple(0.5 * (lo[i] + hi[i]) for i in range(3)), tuple(max(1e-4, abs(hi[i] - lo[i])) for i in range(3)), (0.0, 0.0, 0.0)
        elif "center" in it and "size" in it:
            c, rsz = _vec3(it["center"]), it["size"]
            sz = tuple(max(1e-4, abs(v)) for v in ((float(rsz),) * 3 if isinstance(rsz, (int, float)) else _vec3(rsz)))
            rot = _vec3(it.get("rotation", (0.0, 0.0, 0.0)))
        else:
            continue
        out.append({"center": c, "size": sz, "rotation": rot, "label": str(it.get("label", ""))[:24]})
    return tuple(out)


def _normalize_curves(raw_curves):
    out = []
    for idx, it in enumerate(raw_curves or (), 1):
        pts, lbl, closed = ((tuple(_vec3(p) for p in it.get("points", ())), str(it["label"]) if it.get("label") is not None else str(idx), bool(it.get("closed", False)))
                            if isinstance(it, dict) else (tuple(_vec3(p) for p in it), str(idx), False))
        if len(pts) >= 2:
            if closed and hmath.v_dist(pts[0], pts[-1]) > 1e-6:
                pts = pts + (pts[0],)
            out.append({"points": pts, "label": lbl[:24], "closed": closed})
    return tuple(out)


def _normalize_payload(
    *, title="", hint="", step_label="", steps=(), current_step=0, shortcut="", curves=(), ribbons=(),
    arrows=(), rings=(), boxes=(), spheres=(), points=(), highlight_object="", color=None, preset="", scene_uid=0,
):
    nsteps = tuple(str(s).strip()[:64] for s in (steps or ()) if str(s).strip())[:12]
    cstep = max(1, min(len(nsteps), int(current_step or 1))) if nsteps else max(0, int(current_step or 0))
    return {
        "title": str(title or "")[:120] or (nsteps[cstep - 1] if (nsteps and 1 <= cstep <= len(nsteps)) else ""),
        "hint": str(hint or "")[:240],
        "step_label": str(step_label or "")[:48] or (f"{cstep} / {len(nsteps)}" if (nsteps and cstep) else ""),
        "steps": nsteps, "current_step": cstep, "shortcut": str(shortcut or "").strip()[:32],
        "curves": _normalize_curves(curves),
        "ribbons": tuple(r for it in (ribbons or ()) if isinstance(it, dict) for r in (_normalize_ribbon(it),) if r["verts"] and r["tris"]),
        "arrows": tuple({"start": s, "end": e, "label": str(it.get("label", ""))[:24]} for it in (arrows or ())
                        if isinstance(it, dict) and "start" in it and "end" in it
                        for s, e in ((_vec3(it["start"]), _vec3(it["end"])),) if hmath.v_dist(s, e) > 1e-6),
        "rings": tuple({"center": _vec3(it["center"]), "normal": hmath.v_norm(_vec3(it.get("normal", (0.0, 0.0, 1.0))), (0.0, 0.0, 1.0)),
                        "radius": max(1e-4, float(it.get("radius", 0.05))), "label": str(it.get("label", ""))[:24]}
                       for it in (rings or ()) if isinstance(it, dict) and "center" in it),
        "boxes": _normalize_boxes(boxes),
        "spheres": tuple({"center": _vec3(it["center"]), "radius": max(1e-4, float(it.get("radius", 0.03))),
                          "label": str(it.get("label", ""))[:24]} for it in (spheres or ()) if isinstance(it, dict) and "center" in it),
        "points": tuple({"location": _vec3(it["location"] if "location" in it else it["co"]), "label": str(it.get("label", ""))[:24]}
                        if isinstance(it, dict) else {"location": _vec3(it), "label": ""} for it in (points or ())),
        "highlight_object": str(highlight_object or "")[:128], "color": _normalize_color(color),
        "preset": str(preset or ""), "scene_uid": int(scene_uid or 0),
    }


def _summary(guide):
    out = {"active": True, "preset": guide["preset"], "title": guide["title"], "step_label": guide["step_label"],
           "hint": guide["hint"], "highlight_object": guide["highlight_object"],
           "counts": {k: len(guide[k]) for k in ("curves", "ribbons", "arrows", "rings", "boxes", "spheres", "points")}}
    if guide["steps"]:
        out["steps"], out["current_step"] = list(guide["steps"]), guide["current_step"]
    if guide["shortcut"]:
        out["shortcut"] = guide["shortcut"]
    return out


def compute_pill_rect(region_w, region_h, scale, pill_w, pill_h):
    """Clamp top-center HUD pill rect ``(x, y, w, h)`` strictly inside viewport region."""
    m = 16.0 * scale
    w, h = min(pill_w, max(60.0 * scale, region_w - 2.0 * m)), min(pill_h, max(28.0 * scale, region_h - 2.0 * m))
    return (max(m, min(0.5 * (region_w - w), region_w - w - m)),
            max(m, min(region_h - 52.0 * scale - h, region_h - h - m)), w, h)


def _resolve_accent(spec):
    return getattr(ui_tokens, spec, ui_tokens.TEAL) if isinstance(spec, str) else spec


def _tag_view3d_redraw():
    try:
        import bpy
        if not getattr(bpy.app, "background", True):
            from . import live_windows
            wm = getattr(bpy.context, "window_manager", None)
            [a.tag_redraw() for _w, a in (live_windows.window_areas(wm) if wm is not None else ()) if a.type == "VIEW_3D"]
    except Exception:  # noqa: BLE001
        pass


def _same_scene(guide, ctx):
    if ctx is None:
        return False
    uid, scene = guide.get("scene_uid", 0), getattr(ctx, "scene", None)
    return not (uid and scene is not None and getattr(scene, "session_uid", 0) != uid)


def _object_bbox_edges(scene, name):
    obj = scene.objects.get(name) if (name and scene is not None) else None
    if obj is None or not hasattr(obj, "bound_box"):
        return []
    from mathutils import Vector
    world = [obj.matrix_world @ Vector(c) for c in obj.bound_box]
    if len(world) != 8:
        return []
    center = sum(world, Vector((0.0, 0.0, 0.0))) * 0.125
    pad = [tuple(center + (pt - center) * 1.02) for pt in world]
    return [pad[i] for pair in _BOX_EDGES for i in pair]


def _draw_3d():
    guide = _STATE["guide"]
    if guide is None:
        return
    import bpy, gpu  # noqa: E401
    from gpu_extras.batch import batch_for_shader
    if bpy.app.background or not _same_scene(guide, bpy.context):
        return
    with ui_tokens.themed():
        accent, focus, amber = _resolve_accent(guide["color"]), ui_tokens.FOCUS, ui_tokens.AMBER
        lsh, fsh = gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR"), gpu.shader.from_builtin("UNIFORM_COLOR")
        lsh.uniform_float("viewportSize", gpu.state.viewport_get()[2:])
        prev_depth = gpu.state.depth_test_get()
        gpu.state.blend_set("ALPHA")
        try:
            if guide["ribbons"]:
                gpu.state.depth_test_set("LESS_EQUAL"); gpu.state.depth_mask_set(False)
                fsh.uniform_float("color", ui_tokens.alpha(accent, 0.16))
                for rib in guide["ribbons"]:
                    batch_for_shader(fsh, "TRIS", {"pos": rib["verts"]}, indices=rib["tris"]).draw(fsh)
                epts = [rib["verts"][i] for rib in guide["ribbons"] for pair in rib["edges"] for i in pair]
                if epts:
                    lsh.uniform_float("lineWidth", 1.35); lsh.uniform_float("color", ui_tokens.alpha(accent, 0.36))
                    batch_for_shader(lsh, "LINES", {"pos": epts}).draw(lsh)
                gpu.state.depth_mask_set(True)
            strips = ([c["points"] for c in guide["curves"]]
                      + [build_ring_polyline(r["center"], r["normal"], r["radius"]) for r in guide["rings"]]
                      + [c for s in guide["spheres"] for c in build_sphere_circles(s["center"], s["radius"])])
            segs = ([p for c in guide["curves"] for p in build_curve_chevrons(c["points"])]
                    + [p for a in guide["arrows"] for p in build_arrow_segments(a["start"], a["end"])]
                    + [p for b in guide["boxes"] for p in build_box_edges(b["center"], b["size"], b["rotation"])]
                    + [e for pt in guide["points"] for x, y, z in (pt["location"],)
                       for e in ((x - 0.018, y, z), (x + 0.018, y, z), (x, y - 0.018, z), (x, y + 0.018, z),
                                 (x, y, z - 0.018), (x, y, z + 0.018))])
            for dmode, width, av in (("NONE", 5.0, 0.18), ("NONE", 1.8, 0.44), ("LESS_EQUAL", 3.0, 0.96)):
                gpu.state.depth_test_set(dmode); lsh.uniform_float("lineWidth", width); lsh.uniform_float("color", ui_tokens.alpha(accent, av))
                for strip in strips:
                    batch_for_shader(lsh, "LINE_STRIP", {"pos": strip}).draw(lsh)
                if segs:
                    batch_for_shader(lsh, "LINES", {"pos": segs}).draw(lsh)
            gpu.state.depth_test_set("NONE")
            dots = ([c["points"][0] for c in guide["curves"]] + [a["start"] for a in guide["arrows"]]
                    + [s["center"] for s in guide["spheres"]] + [p["location"] for p in guide["points"]])
            if dots:
                for ptsz, col in ((11.0, ui_tokens.alpha(accent, 0.35)), (6.5, focus)):
                    gpu.state.point_size_set(ptsz); fsh.uniform_float("color", col)
                    batch_for_shader(fsh, "POINTS", {"pos": dots}).draw(fsh)
                gpu.state.point_size_set(1.0)
            bbox = _object_bbox_edges(getattr(bpy.context, "scene", None), guide["highlight_object"])
            if bbox:
                for dmode, width, av in (("NONE", 1.8, 0.40), ("LESS_EQUAL", 2.8, 0.95)):
                    gpu.state.depth_test_set(dmode); lsh.uniform_float("lineWidth", width); lsh.uniform_float("color", ui_tokens.alpha(amber, av))
                    batch_for_shader(lsh, "LINES", {"pos": bbox}).draw(lsh)
        finally:
            gpu.state.depth_mask_set(True); gpu.state.depth_test_set(prev_depth); gpu.state.blend_set("NONE")


def _projected_badges(guide, region, rv3d):
    from bpy_extras import view3d_utils
    from mathutils import Vector
    anchors = ([(c["points"][0], c["label"]) for c in guide["curves"] if c["label"]]
               + [(a["end"], a["label"]) for a in guide["arrows"] if a["label"]]
               + [(r["center"], r["label"]) for r in guide["rings"] if r["label"]]
               + [(b["center"], b["label"]) for b in guide["boxes"] if b["label"]]
               + [(s["center"], s["label"]) for s in guide["spheres"] if s["label"]]
               + [(p["location"], p["label"]) for p in guide["points"] if p["label"]])
    return [(float(xy.x), float(xy.y), label) for co, label in anchors
            for xy in (view3d_utils.location_3d_to_region_2d(region, rv3d, Vector(co)),)
            if xy is not None and -40.0 <= xy.x <= region.width + 40.0 and -40.0 <= xy.y <= region.height + 40.0]


def _draw_chip(chat_view, ui_kit, text, x, y, w, h, rad, sz, fill, stroke, sw, tcol):
    chat_view.shape(x, y, w, h, fill, rad)
    if sw > 0.0:
        ui_kit.outline((x, y, w, h), rad, sw, stroke)
    tw = chat_view.measure(text, sz, font=0, scale=1.0)
    chat_view.text(text, x + (w - tw) * 0.5, y + (h - sz) * 0.5 + sz * 0.12, sz, tcol, font=0)


def _draw_2d():
    guide = _STATE["guide"]
    if guide is None:
        return
    import bpy, gpu  # noqa: E401
    from . import canvas_rtl, chat_view, ui_kit
    ctx = bpy.context
    region, rv3d = getattr(ctx, "region", None), getattr(ctx, "region_data", None)
    if bpy.app.background or not _same_scene(guide, ctx) or region is None or rv3d is None or region.width < 60 or region.height < 60:
        return
    rsc = getattr(getattr(getattr(ctx, "preferences", None), "system", None), "ui_scale", 1.0)
    sc = float(rsc) if isinstance(rsc, (int, float)) and not isinstance(rsc, bool) and math.isfinite(rsc) and rsc > 0 else 1.0
    step_lbl, title, hint, steps, cur_step, shortcut = (
        guide["step_label"], guide["title"], guide["hint"], guide["steps"], guide["current_step"], guide["shortcut"])
    with ui_tokens.themed():
        accent = _resolve_accent(guide["color"])
        gpu.state.blend_set("ALPHA")
        try:
            b_sz = ui_tokens.TYPE_MICRO * sc
            for sx, sy, label in _projected_badges(guide, region, rv3d):
                vis = canvas_rtl.visual(label)
                bh = max(20.0 * sc, b_sz * 1.45)
                bw = max(bh, chat_view.measure(vis, b_sz, font=0, scale=1.0) + 12.0 * sc)
                _draw_chip(chat_view, ui_kit, vis, max(8.0 * sc, min(sx - bw * 0.5, region.width - bw - 8.0 * sc)),
                           max(8.0 * sc, min(sy + 8.0 * sc, region.height - bh - 8.0 * sc)), bw, bh, bh * 0.5, b_sz,
                           accent, ui_tokens.OVERLAY_FILL, max(1.0, sc), ui_tokens.INK)
            if not (step_lbl or title or hint or shortcut or steps):
                return
            canvas_rtl.begin(region.width)
            try:
                pad_x, pad_y, gap = 14.0 * sc, 9.0 * sc, 8.0 * sc
                t_sz, h_sz, s_sz = ui_tokens.TYPE_BODY * sc, ui_tokens.TYPE_SMALL * sc, ui_tokens.TYPE_MICRO * sc
                max_in = max(160.0 * sc, min(500.0 * sc, region.width - 140.0 * sc))
                m = lambda sz: (lambda s: chat_view.measure(s, sz, font=0, scale=1.0))  # noqa: E731
                vis_step = canvas_rtl.visual(step_lbl) if step_lbl else ""
                chip_w = (m(s_sz)(vis_step) + 14.0 * sc) if vis_step else 0.0
                key_w = (m(s_sz)(shortcut) + 16.0 * sc) if shortcut else 0.0
                res = (chip_w + gap if chip_w else 0.0) + (key_w + gap if key_w else 0.0)
                t_txt = canvas_rtl.elide(title, m(t_sz), max(40.0 * sc, max_in - res)) if title else ""
                h_rows = canvas_rtl.limited_rows(hint, m(h_sz), max_in, 2) if hint else []
                has_bar = len(steps) >= 2 and cur_step >= 1
                row1_h = max(22.0 * sc if (vis_step or shortcut) else 0.0, t_sz * 1.35 if t_txt else 0.0)
                bar_h, line_h = (5.0 * sc if has_bar else 0.0), h_sz * 1.35
                in_w = max(res + (m(t_sz)(t_txt) if t_txt else 0.0) - (gap if not t_txt and res else 0.0),
                           max((m(h_sz)(r) for r in h_rows), default=0.0), 160.0 * sc if has_bar else 0.0)
                in_h = row1_h + (6.0 * sc + bar_h if has_bar else 0.0) + (5.0 * sc + len(h_rows) * line_h if h_rows else 0.0)
                px, py, pw, ph = compute_pill_rect(region.width, region.height, sc, in_w + 2.0 * pad_x, in_h + 2.0 * pad_y)
                rad = min(ui_tokens.RADIUS_PANEL * sc, ph * 0.5)
                chat_view.shape(px, py, pw, ph, ui_tokens.OVERLAY_FILL, rad)
                ui_kit.outline((px, py, pw, ph), rad, max(1.0, sc), ui_tokens.alpha(accent, 0.55))
                cy = py + ph - pad_y
                if row1_h > 0.0:
                    cy -= row1_h
                    cx = px + pad_x
                    if vis_step:
                        _draw_chip(chat_view, ui_kit, vis_step, cx, cy + (row1_h - 20.0 * sc) * 0.5, chip_w, 20.0 * sc, 10.0 * sc, s_sz, accent, accent, 0.0, ui_tokens.INK)
                        cx += chip_w + gap
                    if t_txt:
                        chat_view.text(t_txt, cx, cy + (row1_h - t_sz) * 0.5 + t_sz * 0.12, t_sz, ui_tokens.OVERLAY_TEXT, font=0)
                    if shortcut:
                        _draw_chip(chat_view, ui_kit, shortcut, px + pw - pad_x - key_w, cy + (row1_h - 21.0 * sc) * 0.5,
                                   key_w, 21.0 * sc, 5.0 * sc, s_sz, ui_tokens.alpha(ui_tokens.OVERLAY_TEXT, 0.14), ui_tokens.AMBER, max(1.2, 1.2 * sc), ui_tokens.OVERLAY_TEXT)
                if has_bar:
                    cy -= 6.0 * sc + bar_h
                    n_seg, sg = len(steps), 4.0 * sc
                    sw = max(4.0 * sc, (pw - 2.0 * pad_x - sg * (n_seg - 1)) / float(n_seg))
                    for i in range(n_seg):
                        col = ui_tokens.FOCUS if (i + 1) == cur_step else (accent if (i + 1) < cur_step else ui_tokens.alpha(ui_tokens.OVERLAY_MUTED, 0.28))
                        chat_view.shape(px + pad_x + i * (sw + sg), cy, sw, bar_h, col, bar_h * 0.5)
                if h_rows:
                    cy -= 5.0 * sc
                    for row in h_rows:
                        cy -= line_h
                        chat_view.text(row, px + pad_x, cy + line_h * 0.2, h_sz, ui_tokens.OVERLAY_MUTED, font=0)
            finally:
                canvas_rtl.end()
        finally:
            gpu.state.blend_set("NONE")


def _set_handlers(install):
    try:
        import bpy
        space = None if (install and getattr(bpy.app, "background", True)) else getattr(bpy.types, "SpaceView3D", None)
    except ImportError:
        space = None
    if install:
        if space is not None:
            _HANDLES["view"] = _HANDLES["view"] or space.draw_handler_add(_draw_3d, (), "WINDOW", "POST_VIEW")
            _HANDLES["pixel"] = _HANDLES["pixel"] or space.draw_handler_add(_draw_2d, (), "WINDOW", "POST_PIXEL")
        return
    for key in ("view", "pixel"):
        handle, _HANDLES[key] = _HANDLES[key], None
        if handle is not None and space is not None:
            try:
                space.draw_handler_remove(handle, "WINDOW")
            except (ValueError, ReferenceError, RuntimeError):
                pass


def show(*, title="", hint="", step_label="", steps=(), current_step=0, shortcut="", curves=(), ribbons=(),
         arrows=(), rings=(), boxes=(), spheres=(), points=(), highlight_object="", color=None, preset="", scene_uid=None):
    """Display a non-destructive 3D viewport reference overlay and step HUD pill."""
    if scene_uid is None:
        try:
            import bpy
            scene_uid = getattr(getattr(bpy.context, "scene", None), "session_uid", 0)
        except ImportError:
            scene_uid = 0
    _STATE["guide"] = _normalize_payload(
        title=title, hint=hint, step_label=step_label, steps=steps, current_step=current_step, shortcut=shortcut,
        curves=curves, ribbons=ribbons, arrows=arrows, rings=rings, boxes=boxes, spheres=spheres, points=points,
        highlight_object=highlight_object, color=color, preset=preset, scene_uid=scene_uid)
    _set_handlers(True); _tag_view3d_redraw()
    return _summary(_STATE["guide"])


def clear():
    """Clear any active 3D viewport reference overlay and remove GPU draw handlers."""
    was_active, _STATE["guide"] = (_STATE["guide"] is not None), None
    _set_handlers(False); _tag_view3d_redraw()
    return {"active": False, "cleared": was_active}


def active():
    """Return a copy of the active viewport guide state, or ``None`` when inactive."""
    return copy.deepcopy(_STATE["guide"]) if _STATE["guide"] is not None else None


def active_preset():
    """Return the active hair trace preset name (or ``""`` when none/custom)."""
    return _STATE["guide"]["preset"] if _STATE["guide"] is not None else ""


def _on_load_pre(*_args):
    clear()


_on_load_pre._bpy_persistent = True   # bpy.app.handlers.persistent's mark, without bpy at import: survives a load.


def register():
    try:
        import bpy
        from . import app_hooks
    except ImportError:
        return
    if hasattr(bpy.app.handlers, "load_pre"):
        app_hooks.add_handler(bpy.app.handlers.load_pre, _on_load_pre)


def unregister():
    clear()
    try:
        import bpy
        from . import app_hooks
    except ImportError:
        return
    if hasattr(bpy.app.handlers, "load_pre"):
        app_hooks.remove_handler(bpy.app.handlers.load_pre, _on_load_pre)
