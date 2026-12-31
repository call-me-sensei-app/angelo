# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Scalp-fitted 3D Hair Trace Reference shape presets, operators, and coach guide host dispatch.

Computes anatomically fitted non-destructive 3D reference curves, translucent ghost hair
wall silhouettes, and tapered braid volume rings from the active character head/scalp mesh
using ``hair_sculpt_core`` head framing and evaluated world-space BVH clearance.
"""

import math

import bpy
from mathutils import Vector

from . import hair_sculpt_core as core, hair_sculpt_draw as hdraw, hair_sculpt_math as hmath
from . import learn_guide_spec as gspec, learn_viewport_guide as guide_overlay
from .anime_char_common import LANDMARK_PROP
from .hair_sculpt_spec import GUIDE_TAG, PANEL_TAG, WALL_TAG
from .identifiers import LONG_HANDLE
from .refusal_codes import RefusalError
from .ui_text import iface_, n_

PRESET_ITEMS = (
    ("FRONT_BANGS", n_("Front Bangs"), ""),
    ("SIDE_LOCKS", n_("Side Locks"), ""),
    ("BACK_LAYER", n_("Back Layer"), ""),
    ("BRAID_PATH", n_("Braid Path"), ""),
    ("OFF", n_("Off"), ""),
)

PRESET_COPY = {
    "FRONT_BANGS": (
        n_("Step 1/3"),
        n_("Trace Front Bangs"),
        n_("Trace curves 1 -> 2 -> 3 with Draw Hair, then press F to bridge & E to thicken"),
        "F",
    ),
    "SIDE_LOCKS": (
        n_("Step 1/2"),
        n_("Trace Side Locks"),
        n_("Trace curves 1 & 2 along each cheek with Draw Hair, then press F to bridge & E to thicken"),
        "F",
    ),
    "BACK_LAYER": (
        n_("Step 1/3"),
        n_("Trace Back Layer"),
        n_("Trace curves 1 -> 2 -> 3 down the back crown, then press F to bridge & E to thicken"),
        "F",
    ),
    "BRAID_PATH": (
        n_("Step 1/2"),
        n_("Trace Braid Path"),
        n_("Trace curve 1 along the shoulder, then click Braid on the Hair card"),
        "",
    ),
}

_STANDALONE_FRAME = {"center": Vector((0.0, 0.0, 1.50)), "radii": [0.095, 0.105, 0.115], "head_height": 0.23, "eye_z": 1.49}


def _smoothstep(t):
    s = hmath.clamp(t, 0.0, 1.0)
    return s * s * (3.0 - 2.0 * s)


def _metric_frame_and_mapper(head_obj, depsgraph=None, cursor_loc=None):
    """Return ``(metric_frame, to_world_fn, ref_world, bvh)`` for ``head_obj`` or standalone fallback."""
    if head_obj is None:
        base_c = Vector(cursor_loc) if cursor_loc is not None else _STANDALONE_FRAME["center"].copy()
        frame = {"center": Vector((0.0, 0.0, 0.0)), "radii": list(_STANDALONE_FRAME["radii"]),
                 "head_height": _STANDALONE_FRAME["head_height"], "eye_z": -0.01}
        return frame, (lambda mx, my, mz: (base_c.x + mx, base_c.y + my, base_c.z + mz)), tuple(base_c), None

    raw = core.estimate_head_frame(head_obj, depsgraph=depsgraph)
    eval_obj = head_obj.evaluated_get(depsgraph) if depsgraph is not None else head_obj
    mw = eval_obj.matrix_world
    m3 = mw.to_3x3()
    det = m3.determinant()
    if not math.isfinite(det) or abs(det) < 1e-12:
        raise RefusalError(f"Head mesh {head_obj.name!r} has zero scale", code="VALIDATION")
    sx, sy, sz = (max(m3.col[i].length, 1e-6) for i in range(3))
    local_hc = raw["center"].copy()
    frame = {
        "center": Vector((0.0, 0.0, 0.0)),
        "radii": [raw["radii"][0] * sx, raw["radii"][1] * sy, raw["radii"][2] * sz],
        "head_height": raw["head_height"] * sz,
        "eye_z": (raw["eye_z"] - local_hc.z) * sz,
    }
    bvh = core.build_world_bvh(head_obj, depsgraph=depsgraph)

    def to_world(mx, my, mz):
        wp = mw @ Vector((local_hc.x + mx / sx, local_hc.y + my / sy, local_hc.z + mz / sz))
        return (float(wp.x), float(wp.y), float(wp.z))

    return frame, to_world, tuple(mw @ local_hc), bvh


def _clear_polyline(pts, bvh, clearance_m, ref_world, *, smooth_passes=0):
    if bvh is None:
        return list(pts)
    cur = list(pts)
    for _ in range(max(0, smooth_passes)):
        cur = core.project_points_to_bvh(cur, bvh, clearance_m=clearance_m, ref_center=ref_world)
        if len(cur) >= 3:
            cur = [cur[0]] + [hmath.v_lerp(cur[i], hmath.v_lerp(cur[i - 1], cur[i + 1], 0.5), 0.30)
                              for i in range(1, len(cur) - 1)] + [cur[-1]]
    for _ in range(4):
        cur = core.project_points_to_bvh(cur, bvh, clearance_m=clearance_m, ref_center=ref_world)
        worst = min(
            ((Vector(p) - loc).dot(norm.normalized()) if (loc is not None and norm.length > 1e-6) else clearance_m)
            for p in cur
            for loc, norm, _i, _d in (bvh.find_nearest(Vector(p)),)
        )
        if worst >= clearance_m - 1e-4:
            break
    return cur


def _bangs_point(frame, th, vf, clearance_m):
    rx, ry, rz = frame["radii"]
    head_h, eye_z = frame["head_height"], frame["eye_z"]
    z_top = rz * 0.90
    z_bot = eye_z + 0.05 * head_h - 0.04 * head_h * math.cos(min(math.pi * 0.5, abs(th) * 1.45))
    z_i = z_top + (z_bot - z_top) * vf
    cp = math.cos(math.asin(hmath.clamp(z_i / max(rz, 1e-4), -0.82, 0.94)))
    loft = clearance_m + 0.014 * math.sin(math.pi * vf) + 0.004 * vf
    return ((rx + loft) * cp * math.sin(th), -(ry + loft) * cp * math.cos(th), z_i)


def _side_lock_point(frame, sgn, uf, vf, clearance_m):
    rx, ry, rz = frame["radii"]
    taper = 1.0 - 0.55 * (vf ** 1.2)
    th = sgn * (1.04 + 0.14 * math.sin(math.pi * vf * 0.7) + (uf - 0.5) * 0.30 * taper)
    z_top = rz * 0.76
    z_i = z_top - frame["head_height"] * 0.96 * vf
    dz = z_i / max(rz, 1e-4)
    drape = 1.0 - _smoothstep((dz + 0.65) / 0.85)
    lat = math.cos(math.asin(hmath.clamp(dz, -0.82, 0.94))) * (1.0 - drape) + 1.05 * drape
    flare = clearance_m + 0.010 * math.sin(math.pi * vf) + 0.014 * drape
    return ((rx * lat + flare) * math.sin(th), -(ry * lat + flare) * math.cos(th) - 0.018 * drape, z_i)


def _back_layer_point(frame, th, vf, clearance_m):
    rx, ry, rz = frame["radii"]
    z_top = rz * 0.86
    z_i = z_top - frame["head_height"] * 1.24 * vf
    dz = z_i / max(rz, 1e-4)
    drape = 1.0 - _smoothstep((dz + 0.65) / 0.85)
    lat = math.cos(math.asin(hmath.clamp(dz, -0.82, 0.94))) * (1.0 - drape) + 1.08 * drape
    flare = clearance_m + 0.014 * math.sin(math.pi * vf) + 0.018 * (vf ** 1.15)
    return ((rx * lat + flare) * math.sin(th), -(ry * lat + flare) * math.cos(th) + 0.028 * drape, z_i)


def _braid_spine_point(frame, vf, clearance_m):
    rx, ry, rz = frame["radii"]
    th = 2.42 - 1.98 * _smoothstep(vf * 1.06)
    z_top, z_bot = rz * 0.56, -frame["head_height"] * 1.15
    z_i = z_top + (z_bot - z_top) * vf
    dz = z_i / max(rz, 1e-4)
    drape = 1.0 - _smoothstep((dz + 0.45) / 0.85)
    lat = math.cos(math.asin(hmath.clamp(dz, -0.80, 0.90))) * (1.0 - drape) + 0.92 * drape
    shoulder_out = 0.012 * math.sin(math.pi * vf)
    chest_fwd = -0.056 * _smoothstep((vf - 0.32) / 0.68)
    return ((rx * lat + clearance_m + shoulder_out) * math.sin(th),
            -(ry * lat + clearance_m + 0.010 * drape) * math.cos(th) + chest_fwd, z_i)


def measure_min_clearance_mm(payload, bvh):
    """Measure minimum outward signed distance (mm) from guide curves & ribbons to ``bvh``."""
    if bvh is None:
        return None
    pts = [p for c in payload.get("curves", ()) for p in c["points"]]
    for rib in payload.get("ribbons", ()):
        pts.extend((p for row in rib["grid"] for p in row) if "grid" in rib else rib.get("verts", ()))
    min_signed = float("inf")
    for pt in pts:
        v = Vector(pt)
        loc, norm, _idx, dist = bvh.find_nearest(v)
        if loc is not None:
            signed = (v - loc).dot(norm.normalized()) if norm.length > 1e-6 else float(dist)
            if signed < min_signed:
                min_signed = signed
    return round(min_signed * 1000.0, 2) if math.isfinite(min_signed) else None


def build_hair_preset(preset, head_obj=None, *, depsgraph=None, clearance_mm=6.0, cursor_loc=None, localize=True):
    """Build scalp-fitted 3D hair trace guide data for ``preset``."""
    key = str(preset or "FRONT_BANGS").strip().upper()
    if key not in PRESET_COPY:
        raise RefusalError(f"Unknown hair guide preset {preset!r}", code="VALIDATION")
    clearance_m = max(0.004, float(clearance_mm) * 0.001)
    frame, to_world, ref_world, bvh = _metric_frame_and_mapper(head_obj, depsgraph=depsgraph, cursor_loc=cursor_loc)

    curves, ribbons, rings = [], [], []
    if key == "FRONT_BANGS":
        for idx, (th0, th1) in enumerate(((-0.50, -0.60), (0.0, 0.03), (0.50, 0.60)), 1):
            raw = [to_world(*_bangs_point(frame, th0 + (th1 - th0) * (i / 13.0), i / 13.0, clearance_m)) for i in range(14)]
            curves.append({"points": _clear_polyline(raw, bvh, clearance_m, ref_world, smooth_passes=1), "label": str(idx)})
        grid = [_clear_polyline([to_world(*_bangs_point(frame, -0.60 + 1.20 * (iu / 8.0), iv / 11.0, clearance_m))
                                 for iu in range(9)], bvh, clearance_m, ref_world) for iv in range(12)]
        ribbons.append({"grid": grid})
    elif key == "SIDE_LOCKS":
        for idx, sgn in enumerate((-1.0, 1.0), 1):
            raw = [to_world(*_side_lock_point(frame, sgn, 0.5, i / 13.0, clearance_m)) for i in range(14)]
            curves.append({"points": _clear_polyline(raw, bvh, clearance_m, ref_world, smooth_passes=1), "label": str(idx)})
            grid = [_clear_polyline([to_world(*_side_lock_point(frame, sgn, iu / 4.0, iv / 11.0, clearance_m))
                                     for iu in range(5)], bvh, clearance_m, ref_world) for iv in range(12)]
            ribbons.append({"grid": grid})
    elif key == "BACK_LAYER":
        for idx, th in enumerate((-2.28, math.pi, 2.28), 1):
            raw = [to_world(*_back_layer_point(frame, th, i / 13.0, clearance_m)) for i in range(14)]
            curves.append({"points": _clear_polyline(raw, bvh, clearance_m, ref_world, smooth_passes=2), "label": str(idx)})
        grid = []
        for iv in range(12):
            row = []
            for iu in range(10):
                th = 1.30 + (iu / 9.0) * (2.0 * math.pi - 2.60)
                row.append(to_world(*_back_layer_point(frame, th - 2.0 * math.pi if th > math.pi else th, iv / 11.0, clearance_m)))
            grid.append(_clear_polyline(row, bvh, clearance_m, ref_world))
        ribbons.append({"grid": grid})
    else:  # BRAID_PATH
        raw = [to_world(*_braid_spine_point(frame, i / 17.0, clearance_m)) for i in range(18)]
        spine = _clear_polyline(raw, bvh, clearance_m + 0.024, ref_world, smooth_passes=3)
        curves.append({"points": spine, "label": "1"})
        n_pts = len(spine)
        for idx_ring in range(8):
            frac = 0.08 + idx_ring * (0.84 / 7.0)
            fi = frac * (n_pts - 1)
            i0 = min(n_pts - 2, int(fi))
            a, b = spine[i0], spine[i0 + 1]
            rings.append({"center": hmath.v_lerp(a, b, fi - i0), "normal": hmath.v_sub(b, a),
                          "radius": max(0.008, 0.022 * (1.0 - 0.62 * (frac ** 1.15))), "label": ""})

    step_lbl, title, hint, shortcut = PRESET_COPY[key]
    if localize:
        step_lbl, title, hint = iface_(step_lbl), iface_(title), iface_(hint)
    payload = {"preset": key, "step_label": step_lbl, "title": title, "hint": hint, "shortcut": shortcut,
               "curves": curves, "ribbons": ribbons, "rings": rings, "color": "TEAL"}
    return payload, measure_min_clearance_mm(payload, bvh)


def _resolve_object_ref(window, scene, ref):
    if not ref or scene is None:
        return None
    if isinstance(ref, str) and LONG_HANDLE.fullmatch(ref):
        from .scene_queries import SceneQueryError, resolve_object
        try:
            return resolve_object(window, ref)
        except SceneQueryError as err:
            raise RefusalError(str(err), code="VALIDATION") from None
    return scene.objects.get(ref)


def resolve_scalp_object(window, scene, active_obj=None, explicit_ref=""):
    """Find the target character head/scalp mesh cleanly without guessing arbitrary meshes."""
    if explicit_ref:
        obj = _resolve_object_ref(window, scene, explicit_ref)
        if obj is None or obj.type != "MESH":
            raise RefusalError(f"Scalp object {explicit_ref!r} not found or not a MESH", code="VALIDATION")
        return obj
    found = hdraw.find_scalp_in_scene(scene, active_obj)
    if found is not None or scene is None:
        return found
    view_layer = getattr(window, "view_layer", None) if window is not None else None
    if view_layer is not None:
        sel = [o for o in view_layer.objects if o.type == "MESH" and not o.get(PANEL_TAG)
               and not o.get(WALL_TAG) and o.select_get(view_layer=view_layer)]
        if sel:
            return sel[0]
    landmarks = [o for o in scene.objects if o.type == "MESH" and o.get(LANDMARK_PROP)
                 and not o.get(PANEL_TAG) and not o.get(WALL_TAG)]
    return landmarks[0] if len(landmarks) == 1 else None


def show_hair_preset(
    preset, *, window=None, scene=None, view_layer=None, active_obj=None, scalp_ref="", clearance_mm=6.0,
    title="", hint="", step_label="", steps=(), current_step=0, shortcut="", color=None, localize=True,
):
    """Build and activate a scalp-fitted hair trace guide preset on the 3D Viewport."""
    scene = scene or (getattr(window, "scene", None) if window is not None else getattr(bpy.context, "scene", None))
    view_layer = view_layer or (getattr(window, "view_layer", None) if window is not None else getattr(bpy.context, "view_layer", None))
    active_obj = active_obj or (getattr(view_layer.objects, "active", None) if view_layer is not None else None)
    scalp = resolve_scalp_object(window, scene, active_obj=active_obj, explicit_ref=scalp_ref)
    depsgraph = None
    if scalp is not None:
        if view_layer is not None and hasattr(view_layer, "depsgraph"):
            view_layer.update()
            depsgraph = view_layer.depsgraph
        elif hasattr(bpy.context, "evaluated_depsgraph_get"):
            depsgraph = bpy.context.evaluated_depsgraph_get()
    cursor = tuple(scene.cursor.location) if (scene is not None and hasattr(scene, "cursor")) else None
    payload, min_clear = build_hair_preset(
        preset, scalp, depsgraph=depsgraph, clearance_mm=clearance_mm, cursor_loc=cursor, localize=localize,
    )
    summary = guide_overlay.show(
        title=title or payload["title"], hint=hint or payload["hint"], step_label=step_label or payload["step_label"],
        steps=steps, current_step=current_step, shortcut=shortcut or payload["shortcut"],
        curves=payload["curves"], ribbons=payload["ribbons"], rings=payload["rings"],
        color=color or payload["color"], preset=payload["preset"],
        scene_uid=getattr(scene, "session_uid", 0) if scene is not None else 0,
    )
    summary["scalp_object"], summary["standalone"] = (scalp.name if scalp is not None else None), (scalp is None)
    if min_clear is not None:
        summary["min_scalp_clearance_mm"] = min_clear
    return summary


def _sample_curve_splines_world(obj, samples_v=24):
    """Sample every spline of a CURVE object (or hair CURVES object) into world-space polylines."""
    mw, out = obj.matrix_world, []
    if obj.type == "CURVES" and hasattr(obj.data, "curves"):
        for curve in obj.data.curves:
            pts = [tuple(mw @ p.position) for p in curve.points]
            if len(pts) >= 2:
                out.append(hmath.resample_polyline(pts, samples_v, cyclic=False))
        return out
    splines = list(obj.data.splines)
    if len(splines) == 1:
        try:
            return [core.sample_curve_world(obj, samples_v=samples_v)]
        except RefusalError:
            return []
    from mathutils.geometry import interpolate_bezier
    for sp in splines:
        raw = []
        if sp.type == "BEZIER" and len(sp.bezier_points) >= 2:
            bps = list(sp.bezier_points)
            res = max(4, int(getattr(sp, "resolution_u", 12) or 12))
            for i in range(len(bps) - 1):
                seg = interpolate_bezier(bps[i].co, bps[i].handle_right, bps[i + 1].handle_left, bps[i + 1].co, res + 1)
                raw.extend(tuple(mw @ p) for k, p in enumerate(seg) if i == 0 or k > 0)
        elif len(sp.points) >= 2:
            raw = [tuple(mw @ Vector(p.co[:3])) for p in sp.points]
        if len(raw) >= 2:
            out.append(hmath.resample_polyline(raw, samples_v, cyclic=bool(sp.use_cyclic_u)))
    return out


def measure_fit(window, object_name=""):
    """Read-only quantitative fit evaluation of user curve(s)/mesh against active 3D guide."""
    guide = guide_overlay.active()
    if guide is None:
        return {"ok": False, "error": "No active 3D viewport guide to measure against"}  # i18n: model-facing tool result
    scene = window.scene if window is not None else getattr(bpy.context, "scene", None)
    layer = window.view_layer if window is not None else getattr(bpy.context, "view_layer", None)
    if scene is None:
        return {"ok": False, "error": "No active scene to measure"}  # i18n: model-facing tool result

    targets = []
    if object_name:
        obj = _resolve_object_ref(window, scene, object_name)
        if obj is None:
            return {"ok": False, "error": f"Object {object_name!r} not found in scene"}  # i18n: model-facing tool result
        targets = [obj]
    else:
        selected = ([o for o in layer.objects if o.select_get(view_layer=layer)] if layer is not None else [])
        active_obj = getattr(layer.objects, "active", None) if layer is not None else None
        if guide.get("curves"):
            curves = [o for o in selected if o.type == "CURVE"]
            if not curves and active_obj is not None and active_obj.type == "CURVE":
                curves = [active_obj]
            if not curves:
                curves = [o for o in scene.objects if o.type == "CURVE" and o.get(GUIDE_TAG)]
            targets = curves or ([active_obj] if active_obj is not None else selected[:1])
        else:
            targets = [active_obj] if active_obj is not None else selected[:1]
    if not targets:
        return {"ok": False, "error": "Select an object or pass object_name to measure"}  # i18n: model-facing tool result

    if layer is not None:
        layer.update()
    depsgraph = layer.depsgraph if (layer is not None and hasattr(layer, "depsgraph")) else None
    polylines, vertices, names = [], [], []
    for obj in targets:
        names.append(obj.name)
        if obj.type in ("CURVE", "CURVES") and obj.data is not None:
            polylines.extend(_sample_curve_splines_world(obj, samples_v=24))
        elif obj.type == "MESH" and obj.data is not None:
            eval_obj = obj.evaluated_get(depsgraph) if depsgraph is not None else obj
            mesh = eval_obj.to_mesh() if depsgraph is not None else obj.data
            try:
                mw = eval_obj.matrix_world
                step = max(1, len(mesh.vertices) // 360)
                for idx in range(0, len(mesh.vertices), step):
                    wp = mw @ mesh.vertices[idx].co
                    vertices.append((float(wp.x), float(wp.y), float(wp.z)))
            finally:
                if depsgraph is not None:
                    eval_obj.to_mesh_clear()
        else:
            wp = obj.matrix_world.translation
            vertices.append((float(wp.x), float(wp.y), float(wp.z)))
    return gspec.measure_fit_points(guide, user_polylines=polylines, user_vertices=vertices, matched_objects=names)


def _spotlight_live_status(ctrl_spec):
    """Evaluate live spotlight visibility against the Teachable Control Registry and active card."""
    from . import card_host, learn_lessons_spec as lspec
    parsed = lspec.parse_control_spotlight(ctrl_spec)
    if parsed is None:
        return {}
    entry = lspec.get_teachable_control(ctrl_spec)
    state = getattr(card_host, "_active", None)
    active_card = state.card if state is not None else None
    active_kind = active_card.kind if active_card is not None else None
    in_hits = False
    if state is not None and active_kind == parsed["card_kind"] and state.plan is not None:
        for _rect, act, val in getattr(state.plan, "hits", ()):
            if act == parsed["action"] and (parsed["value"] is None or str(val) == str(parsed["value"])):
                in_hits = True
                break
    if entry is None and not in_hits:
        return {
            "spotlight_status": "UNKNOWN_CONTROL",
            "did_you_mean": lspec.suggest_teachable_controls(ctrl_spec),
        }
    if active_kind != parsed["card_kind"]:
        out = {"spotlight_status": "CARD_CLOSED"}
        if entry is not None:
            out["card_operator"] = entry["card_operator"]
        return out
    if in_hits:
        return {"spotlight_status": "VISIBLE"}
    out = {"spotlight_status": "SECTION_CLOSED"}
    if entry is not None:
        out["section"] = entry["section"]
    return out


def execute_tool(window, arguments):
    """Host dispatch for the read-only ``angelo_coach_guide`` tool."""
    action = arguments["action"]
    if action == "CLEAR":
        return guide_overlay.clear()
    if action == "LIST_LESSONS":
        from . import learn_lessons_spec as lspec
        return {"ok": True, "lessons": lspec.list_lessons()}
    if action == "LIST_CONTROLS":
        from . import card_host, learn_lessons_spec as lspec
        active = card_host.active_card()
        return {
            "ok": True,
            "active_card": active.kind if active is not None else None,
            "controls": lspec.list_teachable_controls(),
        }
    if action == "MEASURE_FIT":
        return measure_fit(window, object_name=arguments.get("object_name", ""))
    scene = window.scene if window is not None else getattr(bpy.context, "scene", None)
    view_layer = window.view_layer if window is not None else getattr(bpy.context, "view_layer", None)
    if action == "HAIR_PRESET":
        return show_hair_preset(
            arguments["hair_preset"], window=window, scene=scene, view_layer=view_layer,
            scalp_ref=arguments.get("scalp_object", ""), title=arguments.get("title", ""),
            hint=arguments.get("hint", ""), step_label=arguments.get("step_label", ""),
            steps=arguments.get("steps", ()), current_step=arguments.get("current_step", 0),
            shortcut=arguments.get("shortcut", ""), color=arguments.get("color"), localize=False,
        )
    highlight = arguments.get("highlight_object", "")
    if highlight:
        resolved = _resolve_object_ref(window, scene, highlight)
        if resolved is not None:
            highlight = resolved.name
    ctrl = arguments.get("highlight_control", "")
    res = guide_overlay.show(
        title=arguments.get("title", ""), hint=arguments.get("hint", ""), step_label=arguments.get("step_label", ""),
        steps=arguments.get("steps", ()), current_step=arguments.get("current_step", 0),
        shortcut=arguments.get("shortcut", ""), curves=arguments.get("curves", ()),
        ribbons=arguments.get("ribbons", ()), arrows=arguments.get("arrows", ()), rings=arguments.get("rings", ()),
        boxes=arguments.get("boxes", ()), spheres=arguments.get("spheres", ()), points=arguments.get("points", ()),
        highlight_object=highlight, highlight_control=ctrl,
        spotlight_hint=arguments.get("spotlight_hint", ""), color=arguments.get("color"), preset="",
        scene_uid=getattr(scene, "session_uid", 0) if scene is not None else 0,
    )
    if ctrl:
        res.update(_spotlight_live_status(ctrl))
    return res


class ANGELO_OT_learn_hair_guide(bpy.types.Operator):
    bl_idname = "angelo.learn_hair_guide"
    bl_label = "Hair Trace Guide"
    bl_description = "Show or clear a non-destructive 3D viewport trace guide fitted to the active character head"
    bl_options = {"REGISTER"}

    preset: bpy.props.EnumProperty(name="Preset", items=PRESET_ITEMS, default="FRONT_BANGS")
    scalp_object: bpy.props.StringProperty(name="Scalp Object", default="")
    clearance_mm: bpy.props.FloatProperty(name="Clearance (mm)", default=6.0, min=1.0, max=40.0)

    @classmethod
    def poll(cls, context):
        return context.scene is not None

    def execute(self, context):
        if self.preset == "OFF":
            guide_overlay.clear()
            return {"FINISHED"}
        try:
            show_hair_preset(
                self.preset, window=getattr(context, "window", None), scene=context.scene,
                view_layer=getattr(context, "view_layer", None), active_obj=getattr(context, "active_object", None),
                scalp_ref=self.scalp_object, clearance_mm=self.clearance_mm, localize=True,
            )
        except RefusalError as err:
            self.report({"ERROR"}, str(err))  # i18n: model/validation refusal reason from hair_sculpt_core
            return {"CANCELLED"}
        return {"FINISHED"}


class ANGELO_OT_learn_guide_clear(bpy.types.Operator):
    bl_idname = "angelo.learn_guide_clear"
    bl_label = "Clear Viewport Guide"
    bl_description = "Clear the active 3D viewport reference guide overlay"
    bl_options = {"REGISTER"}

    def execute(self, context):
        guide_overlay.clear()
        return {"FINISHED"}


CLASSES = (ANGELO_OT_learn_hair_guide, ANGELO_OT_learn_guide_clear)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    guide_overlay.clear()
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
