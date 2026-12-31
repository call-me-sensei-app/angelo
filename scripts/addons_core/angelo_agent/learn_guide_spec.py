# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Read-only ``angelo_coach_guide`` tool schema, validation, and pure-Python fit scoring.

Deferred tool (``plan_kinds.DEFERRED_TOOLS``) with ZERO Blender or NumPy top-level imports.
Every module-level lookup table read by ``validate_learn_guide`` is frozen via ``read_only``
so in-place mutations from agent code cannot alter validation (``test_native_dialog_consent``).
"""

import math

from . import hair_sculpt_math as hmath, learn_lessons_spec as lspec, read_only

TOOL_NAME = "angelo_coach_guide"
ACTIONS = ("SHOW", "CLEAR", "HAIR_PRESET", "MEASURE_FIT", "LIST_LESSONS", "LIST_CONTROLS")
HAIR_PRESETS = ("FRONT_BANGS", "SIDE_LOCKS", "BACK_LAYER", "BRAID_PATH")
ACCENT_COLORS = ("TEAL", "AMBER", "CORAL", "RUNNING", "FOCUS")

LEARN_GUIDE_TOOLS = [
    {
        "name": TOOL_NAME,
        "description": (
            "Read-only 3D overlay, card spotlight & fit check "
            "(SHOW|CLEAR|HAIR_PRESET|MEASURE_FIT|LIST_LESSONS|LIST_CONTROLS). "
            "SHOW: shapes, highlight_object, highlight_control ('card:action'), "
            "spotlight_hint, steps, current_step, shortcut. "
            "HAIR_PRESET fits scalp_object; MEASURE_FIT scores object_name/active."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": list(ACTIONS)},
                "hair_preset": {"type": "string", "enum": list(HAIR_PRESETS)},
                "scalp_object": {"type": "string"},
                "highlight_object": {"type": "string"},
                "highlight_control": {"type": "string"},
                "spotlight_hint": {"type": "string"},
                "object_name": {"type": "string"},
                "step_label": {"type": "string"},
                "title": {"type": "string"},
                "hint": {"type": "string"},
                "shortcut": {"type": "string"},
                "steps": {"type": "array", "items": {"type": "string"}},
                "current_step": {"type": "integer", "minimum": 1, "maximum": 12},
                "color": {"type": "string", "enum": list(ACCENT_COLORS)},
                "curves": {"type": "array", "items": {"type": "object"}},
                "ribbons": {"type": "array", "items": {"type": "object"}},
                "arrows": {"type": "array", "items": {"type": "object"}},
                "rings": {"type": "array", "items": {"type": "object"}},
                "boxes": {"type": "array", "items": {"type": "object"}},
                "spheres": {"type": "array", "items": {"type": "object"}},
                "points": {"type": "array", "items": {"type": "object"}},
            },
            "required": ["action"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False},
    },
]

LEARN_GUIDE_NAMES = frozenset(tool["name"] for tool in LEARN_GUIDE_TOOLS)
LEARN_GUIDE_PROPERTIES = frozenset(LEARN_GUIDE_TOOLS[0]["inputSchema"]["properties"])
LEARN_GUIDE_SCHEMA = read_only.frozen(LEARN_GUIDE_TOOLS[0]["inputSchema"])
SHAPE_FIELDS = frozenset({"curves", "ribbons", "arrows", "rings", "boxes", "spheres", "points"})
LIMITS = read_only.frozen({
    "coord": 100000.0, "radius_max": 10000.0,
    "curves": 16, "curve_points": 128, "ribbons": 8, "ribbon_verts": 512, "ribbon_tris": 1024,
    "arrows": 16, "rings": 16, "boxes": 12, "spheres": 24, "points": 32,
    "steps": 12, "step_title": 64, "shortcut": 32, "title": 120, "hint": 240,
    "step_label": 48, "label": 24, "object_ref": 128,
})


def _text(value, field, limit, *, allow_empty=False):
    if not isinstance(value, str):
        raise ValueError(f"{field} must be a string")
    if len(value) > limit or any(ord(ch) < 32 for ch in value):
        raise ValueError(f"{field} requires printable text up to {limit} characters")
    if not allow_empty and not value.strip():
        raise ValueError(f"{field} cannot be empty")
    return value


def _num(value, field, low, high, *, low_open=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{field} must be a finite number")
    val = float(value)
    if val < low or val > high or (low_open and val == low):
        raise ValueError(f"{field} must be within ({low}, {high}]" if low_open else f"{field} must be in [{low}, {high}]")
    return val


def _vec3(value, field):
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError(f"{field} must be a 3D vector [x, y, z]")
    bound = LIMITS["coord"]
    return [_num(c, field, -bound, bound) for c in value]


def _validate_curves(raw):
    if not isinstance(raw, list) or len(raw) > LIMITS["curves"]:
        raise ValueError(f"curves accepts at most {LIMITS['curves']} guide curves")
    out = []
    for idx, item in enumerate(raw):
        if isinstance(item, dict):
            if set(item) - {"points", "label", "closed"}:
                raise ValueError("curve item only takes points, label, closed")
            pts_raw = item.get("points")
            label = _text(item["label"], "curve.label", LIMITS["label"], allow_empty=True) if "label" in item else str(idx + 1)
            closed = item.get("closed", False)
            if not isinstance(closed, bool):
                raise ValueError("curve.closed must be a boolean")
        elif isinstance(item, list):
            pts_raw, label, closed = item, str(idx + 1), False
        else:
            raise ValueError("Each curve must be {points, label?, closed?} or a point list")
        if not isinstance(pts_raw, list) or not 2 <= len(pts_raw) <= LIMITS["curve_points"]:
            raise ValueError(f"Each curve requires 2-{LIMITS['curve_points']} 3D points")
        out.append({"points": [_vec3(p, "curve.points") for p in pts_raw], "label": label, "closed": closed})
    return out


def _validate_ribbons(raw):
    if not isinstance(raw, list) or len(raw) > LIMITS["ribbons"]:
        raise ValueError(f"ribbons accepts at most {LIMITS['ribbons']} ghost shells")
    out = []
    for item in raw:
        if not isinstance(item, dict) or set(item) - {"verts", "tris", "edges", "grid"}:
            raise ValueError("Each ribbon must be {verts, tris, edges?} or {grid}")
        if "grid" in item:
            grid = item["grid"]
            if not isinstance(grid, list) or len(grid) < 2 or not all(isinstance(r, list) for r in grid):
                raise ValueError("ribbon.grid must be a 2D list of [x, y, z] rows")
            cols = len(grid[0])
            if cols < 2 or any(len(r) != cols for r in grid) or len(grid) * cols > LIMITS["ribbon_verts"]:
                raise ValueError(f"ribbon.grid must be rectangular with <= {LIMITS['ribbon_verts']} points")
            out.append({"grid": [[_vec3(p, "ribbon.grid") for p in row] for row in grid]})
            continue
        verts_raw, tris_raw = item.get("verts"), item.get("tris")
        if not isinstance(verts_raw, list) or not 3 <= len(verts_raw) <= LIMITS["ribbon_verts"]:
            raise ValueError(f"ribbon.verts requires 3-{LIMITS['ribbon_verts']} 3D points")
        if not isinstance(tris_raw, list) or not 1 <= len(tris_raw) <= LIMITS["ribbon_tris"]:
            raise ValueError(f"ribbon.tris requires 1-{LIMITS['ribbon_tris']} triangle index triples")
        verts = [_vec3(p, "ribbon.verts") for p in verts_raw]
        nv = len(verts)
        tris = []
        for tri in tris_raw:
            if not isinstance(tri, list) or len(tri) != 3 or any(type(i) is not int or not 0 <= i < nv for i in tri):
                raise ValueError("ribbon.tris entries must be 3 valid vertex indices")
            tris.append(list(tri))
        edges = []
        for edge in item.get("edges", ()):
            if not isinstance(edge, list) or len(edge) != 2 or any(type(i) is not int or not 0 <= i < nv for i in edge):
                raise ValueError("ribbon.edges entries must be 2 valid vertex indices")
            edges.append(list(edge))
        out.append({"verts": verts, "tris": tris, "edges": edges})
    return out


def _validate_arrows(raw):
    if not isinstance(raw, list) or len(raw) > LIMITS["arrows"]:
        raise ValueError(f"arrows accepts at most {LIMITS['arrows']} items")
    out = []
    for item in raw:
        if not isinstance(item, dict) or set(item) - {"start", "end", "label"} or "start" not in item or "end" not in item:
            raise ValueError("Each arrow requires {start, end, label?}")
        s, e = _vec3(item["start"], "arrow.start"), _vec3(item["end"], "arrow.end")
        if math.dist(s, e) < 1e-6:
            raise ValueError("arrow start and end must be distinct points")
        label = _text(item["label"], "arrow.label", LIMITS["label"], allow_empty=True) if "label" in item else ""
        out.append({"start": s, "end": e, "label": label})
    return out


def _validate_rings(raw):
    if not isinstance(raw, list) or len(raw) > LIMITS["rings"]:
        raise ValueError(f"rings accepts at most {LIMITS['rings']} items")
    out = []
    for item in raw:
        if not isinstance(item, dict) or set(item) - {"center", "normal", "radius", "label"} or "center" not in item:
            raise ValueError("Each ring requires {center, radius, normal?, label?}")
        c = _vec3(item["center"], "ring.center")
        n = _vec3(item.get("normal", [0.0, 0.0, 1.0]), "ring.normal")
        if math.hypot(*n) < 1e-6:
            raise ValueError("ring.normal cannot be a zero vector")
        r = _num(item.get("radius"), "ring.radius", 0.0, LIMITS["radius_max"], low_open=True)
        label = _text(item["label"], "ring.label", LIMITS["label"], allow_empty=True) if "label" in item else ""
        out.append({"center": c, "normal": n, "radius": r, "label": label})
    return out


def _validate_boxes(raw):
    if not isinstance(raw, list) or len(raw) > LIMITS["boxes"]:
        raise ValueError(f"boxes accepts at most {LIMITS['boxes']} items")
    out = []
    for item in raw:
        if not isinstance(item, dict) or set(item) - {"center", "size", "rotation", "min", "max", "label"}:
            raise ValueError("Each box takes {center, size, rotation?, label?} or {min, max, label?}")
        label = _text(item["label"], "box.label", LIMITS["label"], allow_empty=True) if "label" in item else ""
        if "min" in item and "max" in item:
            out.append({"min": _vec3(item["min"], "box.min"), "max": _vec3(item["max"], "box.max"), "label": label})
        elif "center" in item and "size" in item:
            center, raw_sz = _vec3(item["center"], "box.center"), item["size"]
            size = ([_num(raw_sz, "box.size", 0.0, LIMITS["radius_max"], low_open=True)] * 3
                    if isinstance(raw_sz, (int, float)) and not isinstance(raw_sz, bool)
                    else [_num(c, "box.size", 0.0, LIMITS["radius_max"], low_open=True) for c in _vec3(raw_sz, "box.size")])
            rot = _vec3(item["rotation"], "box.rotation") if "rotation" in item else [0.0, 0.0, 0.0]
            out.append({"center": center, "size": size, "rotation": rot, "label": label})
        else:
            raise ValueError("Each box requires either (center, size) or (min, max)")
    return out


def _validate_spheres(raw):
    if not isinstance(raw, list) or len(raw) > LIMITS["spheres"]:
        raise ValueError(f"spheres accepts at most {LIMITS['spheres']} items")
    out = []
    for item in raw:
        if not isinstance(item, dict) or set(item) - {"center", "radius", "label"} or "center" not in item:
            raise ValueError("Each sphere requires {center, radius, label?}")
        c = _vec3(item["center"], "sphere.center")
        r = _num(item.get("radius"), "sphere.radius", 0.0, LIMITS["radius_max"], low_open=True)
        label = _text(item["label"], "sphere.label", LIMITS["label"], allow_empty=True) if "label" in item else ""
        out.append({"center": c, "radius": r, "label": label})
    return out


def _validate_points(raw):
    if not isinstance(raw, list) or len(raw) > LIMITS["points"]:
        raise ValueError(f"points accepts at most {LIMITS['points']} items")
    out = []
    for item in raw:
        if isinstance(item, dict):
            if set(item) - {"location", "co", "label"} or ("location" not in item and "co" not in item):
                raise ValueError("Each point requires {location, label?}")
            loc = _vec3(item["location"] if "location" in item else item["co"], "point.location")
            label = _text(item["label"], "point.label", LIMITS["label"], allow_empty=True) if "label" in item else ""
        elif isinstance(item, list):
            loc, label = _vec3(item, "point"), ""
        else:
            raise ValueError("Each point must be {location, label?} or [x, y, z]")
        out.append({"location": loc, "label": label})
    return out


def validate_learn_guide(name, args):
    """Canonicalize and validate ``angelo_coach_guide`` arguments; raise ``ValueError`` if invalid."""
    if name != TOOL_NAME or not isinstance(args, dict):
        raise ValueError("Unknown coach guide tool or invalid arguments")
    extra = set(args) - LEARN_GUIDE_PROPERTIES
    if extra:
        raise ValueError(f"{TOOL_NAME} does not take: " + ", ".join(sorted(extra)))
    raw_action = args.get("action")
    if not isinstance(raw_action, str) or raw_action.strip().upper() not in ACTIONS:
        raise ValueError("action must be one of " + ", ".join(ACTIONS))
    action = raw_action.strip().upper()
    out = {"action": action}

    if action in ("CLEAR", "LIST_LESSONS", "LIST_CONTROLS"):
        if set(args) - {"action"}:
            raise ValueError(f"{action} takes no extra arguments")
        return out
    if action == "MEASURE_FIT":
        if set(args) - {"action", "object_name"}:
            raise ValueError("MEASURE_FIT only takes optional object_name")
        if "object_name" in args:
            out["object_name"] = _text(args["object_name"], "object_name", LIMITS["object_ref"])
        return out
    if "object_name" in args:
        raise ValueError("object_name belongs to action MEASURE_FIT")

    if "color" in args:
        raw_col = args["color"]
        if not isinstance(raw_col, str) or raw_col.strip().upper() not in ACCENT_COLORS:
            raise ValueError("color must be one of " + ", ".join(ACCENT_COLORS))
        out["color"] = raw_col.strip().upper()
    for field in ("step_label", "title", "hint", "shortcut"):
        if field in args:
            out[field] = _text(args[field], field, LIMITS[field], allow_empty=True)
    if "steps" in args:
        steps = args["steps"]
        if not isinstance(steps, list) or not 1 <= len(steps) <= LIMITS["steps"]:
            raise ValueError(f"steps requires 1-{LIMITS['steps']} short step titles")
        out["steps"] = [_text(s, "steps[]", LIMITS["step_title"]) for s in steps]
    if "current_step" in args:
        cs = args["current_step"]
        max_step = len(out["steps"]) if "steps" in out else LIMITS["steps"]
        if type(cs) is not int or not 1 <= cs <= max_step:
            raise ValueError(f"current_step must be an integer in 1..{max_step}")
        out["current_step"] = cs

    if action == "HAIR_PRESET":
        if set(args) & (SHAPE_FIELDS | {"highlight_object", "highlight_control", "spotlight_hint"}):
            raise ValueError("HAIR_PRESET cannot be combined with custom shapes or highlight targets")
        raw_preset = args.get("hair_preset")
        if not isinstance(raw_preset, str) or raw_preset.strip().upper() not in HAIR_PRESETS:
            raise ValueError("HAIR_PRESET requires hair_preset: " + ", ".join(HAIR_PRESETS))
        out["hair_preset"] = raw_preset.strip().upper()
        if "scalp_object" in args:
            out["scalp_object"] = _text(args["scalp_object"], "scalp_object", LIMITS["object_ref"])
        return out

    if "hair_preset" in args or "scalp_object" in args:
        raise ValueError("hair_preset and scalp_object belong to action HAIR_PRESET")
    if "highlight_object" in args:
        out["highlight_object"] = _text(args["highlight_object"], "highlight_object", LIMITS["object_ref"])
    if "highlight_control" in args:
        parsed_ctrl = lspec.parse_control_spotlight(args["highlight_control"])
        if parsed_ctrl is None:
            raise ValueError("highlight_control cannot be empty")
        out["highlight_control"] = parsed_ctrl["spec"]
    if "spotlight_hint" in args:
        out["spotlight_hint"] = _text(args["spotlight_hint"], "spotlight_hint", LIMITS["hint"], allow_empty=True)
    has_shape = False
    for key, fn in (("curves", _validate_curves), ("ribbons", _validate_ribbons), ("arrows", _validate_arrows),
                    ("rings", _validate_rings), ("boxes", _validate_boxes), ("spheres", _validate_spheres),
                    ("points", _validate_points)):
        if key in args:
            parsed = fn(args[key])
            out[key] = parsed
            has_shape = has_shape or bool(parsed)
    has_hud = any(bool(out.get(k)) for k in ("title", "hint", "step_label", "highlight_object", "highlight_control", "steps", "shortcut"))
    if not (has_shape or has_hud):
        raise ValueError("SHOW requires at least one shape, highlight_object, highlight_control, or HUD text field")
    return out


# ---------------------------------------------------------------------------
# Pure-Python quantitative fit scoring for action="MEASURE_FIT"
# ---------------------------------------------------------------------------

def _polyline_length(pts):
    return sum(hmath.v_dist(pts[i], pts[i - 1]) for i in range(1, len(pts)))


def _bbox_diag(pts):
    if not pts:
        return 0.0
    lo = [min(p[a] for p in pts) for a in range(3)]
    hi = [max(p[a] for p in pts) for a in range(3)]
    return math.sqrt(sum((hi[a] - lo[a]) ** 2 for a in range(3)))


def _axis_hint(delta):
    ax = max(range(3), key=lambda i: abs(delta[i]))
    val = delta[ax]
    if abs(val) < 1e-4:
        return ""
    sign = "+" if val >= 0.0 else "-"
    return f"{sign}{abs(val) * 1000.0:.1f} mm {sign}{'XYZ'[ax]}"


def _reference_samples(guide):
    """Return ``(kind, samples[(pt, region_tag)], ref_length)`` from active guide geometry."""
    from . import learn_viewport_guide as vg
    if guide.get("curves"):
        samples, total_len = [], 0.0
        for idx, curve in enumerate(guide["curves"], 1):
            pts = curve["points"]
            total_len += _polyline_length(pts)
            res = hmath.resample_polyline(pts, 24, cyclic=bool(curve.get("closed")))
            lbl = curve.get("label") or str(idx)
            n = max(1, len(res) - 1)
            for k, pt in enumerate(res):
                frac = k / float(n)
                part = "root" if frac < 0.25 else ("tip" if frac > 0.75 else "middle")
                samples.append((pt, f"curve {lbl} {part}"))
        return "curves", samples, total_len

    samples, kinds = [], []
    for idx, ring in enumerate(guide.get("rings", ()), 1):
        kinds.append("rings")
        lbl = ring.get("label") or f"ring {idx}"
        for pt in vg.build_ring_polyline(ring["center"], ring["normal"], ring["radius"], segments=28)[:-1]:
            samples.append((pt, lbl))
    for idx, box in enumerate(guide.get("boxes", ()), 1):
        kinds.append("boxes")
        lbl = box.get("label") or f"box {idx}"
        edges = vg.build_box_edges(box["center"], box["size"], box["rotation"])
        for i in range(0, len(edges), 2):
            a, b = edges[i], edges[i + 1]
            for k in range(5):
                samples.append((hmath.v_lerp(a, b, k / 4.0), lbl))
    for idx, sph in enumerate(guide.get("spheres", ()), 1):
        kinds.append("spheres")
        lbl = sph.get("label") or f"sphere {idx}"
        samples.append((sph["center"], lbl))
        for circle in vg.build_sphere_circles(sph["center"], sph["radius"], segments=16):
            for pt in circle[:-1]:
                samples.append((pt, lbl))
    for idx, arrow in enumerate(guide.get("arrows", ()), 1):
        kinds.append("arrows")
        lbl = arrow.get("label") or f"arrow {idx}"
        for k in range(12):
            part = "start" if k < 3 else ("tip" if k > 8 else "shaft")
            samples.append((hmath.v_lerp(arrow["start"], arrow["end"], k / 11.0), f"{lbl} {part}"))
    for idx, pt in enumerate(guide.get("points", ()), 1):
        kinds.append("points")
        samples.append((pt["location"], pt.get("label") or f"point {idx}"))
    if not samples and guide.get("ribbons"):
        kinds.append("ribbons")
        for rib in guide["ribbons"]:
            for v in rib["verts"]:
                samples.append((v, "ribbon"))
    kind = kinds[0] if len(set(kinds)) == 1 else ("mixed" if kinds else "none")
    return kind, samples, _bbox_diag([p for p, _t in samples])


def measure_fit_points(guide, *, user_polylines=(), user_vertices=(), matched_objects=()):
    """Quantitatively score user curves/mesh samples against active 3D guide shapes."""
    if not guide:
        return {"ok": False, "error": "No active 3D viewport guide to measure against"}
    ref_kind, ref_samples, ref_len = _reference_samples(guide)
    if not ref_samples:
        return {"ok": False, "error": "Active guide has no 3D reference shapes to measure against"}

    user_pts, user_len = [], 0.0
    if user_polylines:
        for poly in user_polylines:
            if len(poly) >= 2:
                user_len += _polyline_length(poly)
                user_pts.extend(hmath.resample_polyline(poly, 24, cyclic=False))
    elif user_vertices:
        step = max(1, len(user_vertices) // 360)
        user_pts = [tuple(user_vertices[i]) for i in range(0, len(user_vertices), step)]
        user_len = _bbox_diag(user_pts)
    if not user_pts:
        return {"ok": False, "error": "No target object geometry found to measure"}

    ref_pts = [p for p, _t in ref_samples]
    ref_tags = [t for _p, t in ref_samples]
    tol_m = max(0.015, min(0.040, 0.12 * max(_bbox_diag(ref_pts), 0.05)))

    # Forward distances: user -> nearest reference point
    sum_d, max_d, worst_u_tag, worst_u_delta = 0.0, -1.0, ref_tags[0], (0.0, 0.0, 0.0)
    for up in user_pts:
        best_d, best_i = float("inf"), 0
        for idx, rp in enumerate(ref_pts):
            d = hmath.v_dist(up, rp)
            if d < best_d:
                best_d, best_i = d, idx
        sum_d += best_d
        if best_d > max_d:
            max_d, worst_u_tag, worst_u_delta = best_d, ref_tags[best_i], hmath.v_sub(up, ref_pts[best_i])

    # Reverse coverage: reference -> nearest user point
    covered, worst_r_d, worst_r_tag = 0, -1.0, ref_tags[0]
    for idx, rp in enumerate(ref_pts):
        best_d = min(hmath.v_dist(rp, up) for up in user_pts)
        if best_d <= tol_m:
            covered += 1
        if best_d > worst_r_d:
            worst_r_d, worst_r_tag = best_d, ref_tags[idx]

    mean_mm = round((sum_d / float(len(user_pts))) * 1000.0, 1)
    max_mm = round(max_d * 1000.0, 1)
    coverage = round(covered / float(len(ref_pts)), 3)
    length_ratio = round(user_len / ref_len, 3) if ref_len > 1e-5 else 1.0
    if coverage < 0.70 and worst_r_d > max_d:
        worst_region = f"{worst_r_tag} (uncovered, {worst_r_d * 1000.0:.1f} mm gap)"
    else:
        hint_dir = _axis_hint(worst_u_delta)
        worst_region = f"{worst_u_tag} ({hint_dir})" if hint_dir else worst_u_tag
    grade = ("EXCELLENT" if (mean_mm <= 8.0 and coverage >= 0.85)
             else "GOOD" if (mean_mm <= 18.0 and coverage >= 0.65)
             else "CLOSE" if (mean_mm <= 35.0 and coverage >= 0.40)
             else "NEEDS_ADJUSTMENT")
    return {
        "ok": True, "matched_objects": list(matched_objects), "reference_kind": ref_kind,
        "preset": guide.get("preset", ""), "mean_error_mm": mean_mm, "max_error_mm": max_mm,
        "coverage_ratio": coverage, "length_ratio": length_ratio, "worst_point_region": worst_region,
        "fit_grade": grade, "user_sample_count": len(user_pts), "ref_sample_count": len(ref_pts),
    }
