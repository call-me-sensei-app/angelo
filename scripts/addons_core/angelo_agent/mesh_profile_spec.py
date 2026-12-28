# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python schema, 2D contour primitives, rules & work estimates for ``mesh_profile`` (NO_NUMPY_OK)."""

import math

from .action_parametric_math import dedup_2d, polygon_signed_area_2d
from .action_schema_types import (
    ALIAS,
    ANGLES,
    MAX_EDGES,
    MAX_FACES,
    MAX_VERTICES,
    NULLABLE_POINTER,
    SCALE,
    array,
    boolean,
    enum,
    integer,
    nullable,
    number,
    obj,
    text,
    vector,
)

PROFILE_PRIMITIVE_KINDS = (
    "rect", "rounded_rect", "circle", "ellipse", "polygon", "regular", "star", "gear", "arch",
    "RECT", "ROUNDED_RECT", "CIRCLE", "ELLIPSE", "POLYGON", "REGULAR", "STAR", "GEAR", "ARCH",
)
PROFILE_OP_KINDS = (
    "union", "subtract", "intersect", "offset", "array", "mirror",
    "UNION", "SUBTRACT", "INTERSECT", "OFFSET", "ARRAY", "MIRROR",
)
ARCH_STYLES = ("SEMICIRCLE", "POINTED", "SEGMENTAL", "TUDOR")
PROFILE_PLANES = ("XY", "XZ", "YZ")
PROFILE_OPS = ("EXTRUDE", "REVOLVE", "SWEEP", "LOFT")
PROFILE_SHADES = ("FLAT", "SMOOTH", "AUTO_SMOOTH")
PROFILE_UV_MODES = ("PARAMETRIC", "BOX", "SMART", "NONE")

_PT2 = array(number(-10000.0, 10000.0), 2, 2)


def _profile_node_schema(child_schema=None):
    props = {
        "kind": enum(PROFILE_PRIMITIVE_KINDS + (PROFILE_OP_KINDS if child_schema is not None else ())),
        "width": nullable(number(1e-5, 10000.0)),
        "height": nullable(number(1e-5, 10000.0)),
        "radius": nullable(number(1e-5, 10000.0)),
        "rx": nullable(number(1e-5, 10000.0)),
        "ry": nullable(number(1e-5, 10000.0)),
        "corner_radius": nullable(number(0.0, 5000.0)),
        "points": nullable(array(_PT2, 3, 256)),
        "sides": nullable(integer(3, 128)),
        "inner_radius": nullable(number(1e-5, 10000.0)),
        "outer_radius": nullable(number(1e-5, 10000.0)),
        "teeth": nullable(integer(4, 128)),
        "module": nullable(number(1e-4, 100.0)),
        "pressure_angle_deg": nullable(number(5.0, 35.0)),
        "arch_style": nullable(enum(ARCH_STYLES)),
        "arch_rise": nullable(number(1e-5, 10000.0)),
        "segments": nullable(integer(3, 128)),
        "center": nullable(_PT2),
        "angle_deg": nullable(number(-3600.0, 3600.0)),
    }
    if child_schema is not None:
        props.update({
            "a": nullable(child_schema),
            "b": nullable(child_schema),
            "target": nullable(child_schema),
            "shapes": nullable(array(child_schema, 2, 16)),
            "holes": nullable(array(child_schema, 0, 16)),
            "distance": nullable(number(-1000.0, 1000.0)),
            "count": nullable(integer(1, 32)),
            "step": nullable(_PT2),
            "axis": nullable(enum(("X", "Y"))),
        })
    return obj(props, ["kind"])


_NODE_ATOM = {"oneOf": [number(-1e6, 1e6), text(512), {"type": "boolean"}, {"type": "null"}]}
_NODE_MAP_L1 = {"type": "object", "properties": {}, "additionalProperties": {
    "oneOf": [_NODE_ATOM, array(_NODE_ATOM, 0, 256), array(array(number(-1e4, 1e4), 2, 2), 0, 256)]
}, "maxProperties": 32}
_PROFILE_CHILD = {"type": "object", "properties": {}, "additionalProperties": {
    "oneOf": [_NODE_ATOM, _NODE_MAP_L1, array({"oneOf": [_NODE_ATOM, _NODE_MAP_L1, array(number(-1e4, 1e4), 2, 2)]}, 0, 256)]
}, "maxProperties": 32}
PROFILE_SCHEMA = _profile_node_schema(_PROFILE_CHILD)

_LOFT_SECTION_SCHEMA = obj({
    "profile": PROFILE_SCHEMA,
    "z": number(-10000.0, 10000.0, 0.0),
    "offset": array(number(-10000.0, 10000.0), 2, 2, [0.0, 0.0]),
    "scale": number(0.001, 1000.0, 1.0),
    "twist_deg": number(-3600.0, 3600.0, 0.0),
}, ["profile"])

MESH_PROFILE_SCHEMA = obj({
    "name": text(default="Angelo Profile"),
    "alias": ALIAS,
    "profile": nullable(PROFILE_SCHEMA),
    "plane": enum(PROFILE_PLANES, "XY"),
    "op": enum(PROFILE_OPS, "EXTRUDE"),
    "depth": number(1e-5, 10000.0, 1.0),
    "taper": number(0.001, 100.0, 1.0),
    "twist_deg": number(-3600.0, 3600.0, 0.0),
    "bevel": number(0.0, 100.0, 0.0),
    "axis": enum(("X", "Y", "Z"), "Z"),
    "segments": integer(3, 128, 32),
    "angle_deg": number(1.0, 360.0, 360.0),
    "path": nullable(array(vector(limit=10000.0), 2, 256)),
    "scale_along": nullable(array(number(0.001, 100.0), 1, 64)),
    "sections": nullable(array(_LOFT_SECTION_SCHEMA, 2, 64)),
    "closed": boolean(False),
    "subd_caps": boolean(False),
    "uv": enum(PROFILE_UV_MODES, "PARAMETRIC"),
    "shade": enum(PROFILE_SHADES, "AUTO_SMOOTH"),
    "smooth_angle_deg": number(0.0, 180.0, 35.0),
    "material": nullable(text()),
    "base_color": nullable(array(number(0.0, 1.0), 4, 4)),
    "collection": nullable(text()),
    "parent": NULLABLE_POINTER,
    "location": vector([0, 0, 0]),
    "rotation": ANGLES,
    "rotation_deg": nullable(vector(limit=3600.0)),
    "scale": SCALE,
})

MESH_PROFILE_SCHEMAS = {"mesh_profile": MESH_PROFILE_SCHEMA}
MESH_PROFILE_SCENE_KINDS = frozenset()
MESH_PROFILE_CREATE_KINDS = frozenset({"mesh_profile"})
MESH_PROFILE_MUTATIONS = {"mesh_profile": ["object", "mesh"]}
MESH_PROFILE_CREATES = {"mesh_profile": ["object", "mesh"]}
MESH_PROFILE_GEOMETRY_KEEPS = frozenset({"mesh_profile"})
MESH_PROFILE_NOTES = {
    "mesh_profile": (
        "mesh_profile: builds 2D contours (rect/rounded_rect/circle/ellipse/polygon/regular/star/gear/arch) with "
        "2D CSG (union/subtract/intersect/offset/array/mirror/holes) and turns them into 3D via EXTRUDE, REVOLVE, SWEEP, or LOFT."
    ),
}


def ensure_winding_2d(pts, ccw=True):
    """Deduplicate closed 2D loop and enforce CCW (``ccw=True``) or CW winding."""
    clean = dedup_2d(pts, closed=True)
    area = polygon_signed_area_2d(clean) if len(clean) >= 3 else 0.0
    if abs(area) <= 1e-12:
        return []
    return clean if (area > 0.0) == ccw else list(reversed(clean))


def offset_loop_2d(loop, distance):
    """Miter-clamped 2D polygon offset (positive expands CCW outer / shrinks CW hole); returns [] on collapse."""
    n = len(loop)
    if n < 3 or abs(distance) <= 1e-12:
        return list(loop)
    orig_area = polygon_signed_area_2d(loop)
    if abs(orig_area) <= 1e-12:
        return []
    norms = []
    for i in range(n):
        dx, dy = loop[(i + 1) % n][0] - loop[i][0], loop[(i + 1) % n][1] - loop[i][1]
        ln = math.hypot(dx, dy)
        norms.append((dy / ln, -dx / ln) if ln > 1e-12 else (0.0, 0.0))
    out = []
    for i in range(n):
        n0, n1 = norms[(i - 1) % n], norms[i]
        bx, by = n0[0] + n1[0], n0[1] + n1[1]
        bl = math.hypot(bx, by)
        if bl > 1e-6:
            mx, my = bx / bl, by / bl
            sc = min(1.0 / max(mx * n1[0] + my * n1[1], 0.25), 2.5)
            out.append((loop[i][0] + mx * distance * sc, loop[i][1] + my * distance * sc))
        else:
            out.append((loop[i][0] + n1[0] * distance, loop[i][1] + n1[1] * distance))
    new_area = polygon_signed_area_2d(out)
    if new_area * orig_area <= 1e-12:
        return []
    for i in range(n):
        odx, ody = loop[(i + 1) % n][0] - loop[i][0], loop[(i + 1) % n][1] - loop[i][1]
        ndx, ndy = out[(i + 1) % n][0] - out[i][0], out[(i + 1) % n][1] - out[i][1]
        if odx * ndx + ody * ndy <= 1e-12 * (odx * odx + ody * ody):
            return []
    return ensure_winding_2d(out, ccw=(orig_area > 0.0))


def region_min_inradius_2d(regions):
    """Conservative positive inradius bound across 2D regions for bevel-cap clamping."""
    best = float("inf")
    for outer, holes in regions:
        loops = [outer, *holes]
        net_area = abs(sum(polygon_signed_area_2d(lp) for lp in loops))
        tot_perim = 0.0
        for lp in loops:
            m = len(lp)
            xs, ys = [p[0] for p in lp], [p[1] for p in lp]
            perim = sum(math.hypot(lp[(i + 1) % m][0] - lp[i][0], lp[(i + 1) % m][1] - lp[i][1]) for i in range(m))
            tot_perim += perim
            if perim > 1e-12:
                best = min(best, 0.5 * min(max(xs) - min(xs), max(ys) - min(ys)), 2.0 * abs(polygon_signed_area_2d(lp)) / perim)
        if tot_perim > 1e-12:
            best = min(best, (net_area if holes else 2.0 * net_area) / tot_perim)
    return 0.0 if best == float("inf") else max(0.0, best)


def resample_loop_2d(loop, n_out):
    """Resample closed 2D loop to ``n_out`` points, preserving all corner vertices when ``n_out >= len(loop)``."""
    m = len(loop)
    if m == n_out or m < 2:
        return list(loop)
    lens = [math.hypot(loop[(i + 1) % m][0] - loop[i][0], loop[(i + 1) % m][1] - loop[i][1]) for i in range(m)]
    total = sum(lens)
    if total <= 1e-12:
        return [loop[0]] * n_out
    if n_out > m:
        extra = n_out - m
        raw = [extra * (ln / total) for ln in lens]
        subs = [int(math.floor(v)) for v in raw]
        rem = extra - sum(subs)
        for idx in sorted(range(m), key=lambda i: (raw[i] - subs[i], lens[i]), reverse=True)[:rem]:
            subs[idx] += 1
        out = []
        for i in range(m):
            a, b, steps = loop[i], loop[(i + 1) % m], subs[i] + 1
            for s in range(steps):
                t = s / steps
                out.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
        return out
    acc, out, seg = [0.0], [], 0
    for ln in lens:
        acc.append(acc[-1] + ln / total)
    for k in range(n_out):
        s = k / n_out
        while seg < m - 1 and s > acc[seg + 1] + 1e-12:
            seg += 1
        d = acc[seg + 1] - acc[seg]
        t = 0.0 if abs(d) <= 1e-12 else max(0.0, min(1.0, (s - acc[seg]) / d))
        a, b = loop[seg], loop[(seg + 1) % m]
        out.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
    return out


def align_shift_2d(ref_loop, loop):
    """Cyclic shift index minimizing summed squared 2D vertex distance from ``loop`` to ``ref_loop``."""
    n = len(loop)
    if n <= 1 or len(ref_loop) != n:
        return 0
    return min(
        range(n),
        key=lambda s: sum(
            (ref_loop[j][0] - loop[(j + s) % n][0]) ** 2 + (ref_loop[j][1] - loop[(j + s) % n][1]) ** 2
            for j in range(n)
        ),
    )


def build_arch_2d(node):
    """Build 2D arch contour for SEMICIRCLE, POINTED, SEGMENTAL, or TUDOR arch_style."""
    w, h = float(node.get("width") or 1.0), float(node.get("height") or 1.5)
    hw, hh = 0.5 * w, 0.5 * h
    style = str(node.get("arch_style") or "SEMICIRCLE").upper()
    segs = max(6, min(64, int(node.get("segments") or 24)))
    rise = node.get("arch_rise")
    pts = [(-hw, -hh), (hw, -hh)]
    if style == "SEMICIRCLE":
        r = min(hw, 0.9 * h)
        ys = hh - r
        pts.extend((hw * math.cos(math.pi * k / segs), ys + r * math.sin(math.pi * k / segs)) for k in range(segs + 1))
    elif style == "POINTED":
        r = min(float(rise) if rise is not None else hw * 1.15, 0.88 * h)
        ys, ar, half = hh - r, (hw * hw + r * r) / (2.0 * hw), max(3, segs // 2)
        cx, atop = hw - ar, math.atan2(r, ar - hw)
        for k in range(half + 1):
            a = atop * k / half
            pts.append((cx + ar * math.cos(a), ys + ar * math.sin(a)))
        for k in range(1, half + 1):
            a = math.pi - atop * (1.0 - k / half)
            pts.append((-cx + ar * math.cos(a), ys + ar * math.sin(a)))
    elif style == "SEGMENTAL":
        r = max(0.05 * hw, min(float(rise) if rise is not None else 0.42 * hw, 0.95 * hw, 0.85 * h))
        ys, ar = hh - r, (hw * hw + r * r) / (2.0 * r)
        cy = hh - ar
        a0, a1 = math.atan2(ys - cy, hw), math.atan2(ys - cy, -hw)
        for k in range(segs + 1):
            a = a0 + (a1 - a0) * k / segs
            pts.append((ar * math.cos(a), cy + ar * math.sin(a)))
    elif style == "TUDOR":
        r = min(float(rise) if rise is not None else 0.65 * hw, 0.85 * h)
        ys, rh, q = hh - r, 0.28 * hw, max(2, segs // 4)
        for k in range(q + 1):
            a = 0.35 * math.pi * k / q
            pts.append(((hw - rh) + rh * math.cos(a), ys + rh * math.sin(a)))
        pr = pts[-1]
        for k in range(1, q + 1):
            t = k / q
            pts.append((pr[0] * (1.0 - t), pr[1] + (hh - pr[1]) * math.sin(0.5 * math.pi * t)))
        for k in range(1, q + 1):
            t = k / q
            pts.append((-pr[0] * t, hh - (hh - pr[1]) * (1.0 - math.cos(0.5 * math.pi * t))))
        for k in range(1, q + 1):
            a = math.pi - 0.35 * math.pi * (1.0 - k / q)
            pts.append(((-hw + rh) + rh * math.cos(a), ys + rh * math.sin(a)))
    else:
        raise ValueError(f"Unsupported arch_style: {style!r}")
    return pts


def build_primitive_2d(node):
    """Build a CCW 2D contour loop for a primitive profile node."""
    if not isinstance(node, dict) or not node.get("kind"):
        raise ValueError("mesh_profile primitive node must be an object with a non-empty 'kind'")
    kind, segs = str(node["kind"]).lower(), int(node.get("segments") or 32)
    if kind == "rect":
        hw, hh = 0.5 * float(node.get("width") or 1.0), 0.5 * float(node.get("height") or 1.0)
        pts = [(-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh)]
    elif kind == "rounded_rect":
        w, h = float(node.get("width") or 1.0), float(node.get("height") or 1.0)
        r = min(float(node.get("corner_radius") or 0.1 * min(w, h)), 0.499 * min(w, h))
        hw, hh, cs = 0.5 * w, 0.5 * h, max(2, min(32, int(node.get("segments") or 6)))
        corners = (
            (hw - r, -hh + r, -0.5 * math.pi),
            (hw - r, hh - r, 0.0),
            (-hw + r, hh - r, 0.5 * math.pi),
            (-hw + r, -hh + r, math.pi),
        )
        pts = [
            (cx + r * math.cos(a0 + 0.5 * math.pi * k / cs), cy + r * math.sin(a0 + 0.5 * math.pi * k / cs))
            for cx, cy, a0 in corners
            for k in range(cs + 1)
        ]
    elif kind == "circle":
        r = float(node.get("radius") or 0.5)
        pts = [(r * math.cos(2.0 * math.pi * i / segs), r * math.sin(2.0 * math.pi * i / segs)) for i in range(segs)]
    elif kind == "ellipse":
        rx = float(node.get("rx") or 0.5 * float(node.get("width") or 1.0))
        ry = float(node.get("ry") or 0.5 * float(node.get("height") or 0.6))
        pts = [(rx * math.cos(2.0 * math.pi * i / segs), ry * math.sin(2.0 * math.pi * i / segs)) for i in range(segs)]
    elif kind == "polygon":
        raw = node.get("points") or []
        if len(raw) < 3:
            raise ValueError("mesh_profile polygon requires at least 3 points")
        pts = [(float(p[0]), float(p[1])) for p in raw]
    elif kind == "regular":
        sides, r = max(3, int(node.get("sides") or 6)), float(node.get("radius") or 0.5)
        pts = [(r * math.cos(2.0 * math.pi * i / sides), r * math.sin(2.0 * math.pi * i / sides)) for i in range(sides)]
    elif kind == "star":
        sides = max(3, int(node.get("sides") or 5))
        ro = float(node.get("outer_radius") or node.get("radius") or 0.5)
        ri = float(node.get("inner_radius") or 0.45 * ro)
        pts = [
            ((ro if i % 2 == 0 else ri) * math.cos(math.pi * i / sides),
             (ro if i % 2 == 0 else ri) * math.sin(math.pi * i / sides))
            for i in range(2 * sides)
        ]
    elif kind == "gear":
        teeth, mod = max(4, int(node.get("teeth") or 12)), float(node.get("module") or 0.08)
        rp = float(node.get("radius") or 0.5 * mod * teeth)
        rr, rt = max(0.15 * rp, rp - min(1.25 * mod, 0.45 * rp)), rp + min(mod, 0.35 * rp)
        pa = math.radians(max(5.0, min(35.0, float(node.get("pressure_angle_deg") or 20.0))))
        step = 2.0 * math.pi / teeth
        th, rh = step * max(0.10, 0.25 - 0.22 * math.tan(pa)), step * 0.26
        pts = [
            (rad * math.cos(i * step + da), rad * math.sin(i * step + da))
            for i in range(teeth)
            for rad, da in ((rr, -rh), (rt, -th), (rt, th), (rr, rh))
        ]
    elif kind == "arch":
        pts = build_arch_2d(node)
    else:
        raise ValueError(f"Unsupported mesh_profile primitive kind: {kind!r}")

    cx, cy = (float(v) for v in (node.get("center") or (0.0, 0.0)))
    ang = math.radians(float(node.get("angle_deg") or 0.0))
    if abs(ang) > 1e-9 or abs(cx) > 1e-12 or abs(cy) > 1e-12:
        c, s = math.cos(ang), math.sin(ang)
        pts = [(x * c - y * s + cx, x * s + y * c + cy) for x, y in pts]
    loop = ensure_winding_2d(pts, ccw=True)
    if len(loop) < 3:
        raise ValueError(f"mesh_profile {kind} collapsed to degenerate contour")
    return loop


def canonical_mesh_profile(result, _raw):
    """Cross-field and pure geometric validation for ``mesh_profile``."""
    from .mesh_profile_math import build_profile_mesh

    params = result["parameters"]
    scale = params.get("scale")
    if isinstance(scale, list) and any(abs(float(v)) < 1e-6 for v in scale):
        raise ValueError("mesh_profile scale components must be nonzero")
    op = params["op"]
    if op == "LOFT":
        if not params.get("sections") or len(params["sections"]) < (3 if params.get("closed") else 2):
            raise ValueError("mesh_profile LOFT requires at least 2 sections (3 when closed=True)")
    elif params.get("profile") is None:
        raise ValueError(f"mesh_profile {op} requires a profile specification")
    if op == "SWEEP" and not params.get("path"):
        raise ValueError("mesh_profile SWEEP requires a 3D path of at least 2 points")
    verts, faces, _ = build_profile_mesh(params)
    if not verts or not faces:
        raise ValueError("mesh_profile produced empty geometry")
    if len(verts) > MAX_VERTICES or len(faces) > MAX_FACES:
        raise ValueError("mesh_profile output exceeds topology limits")


def mesh_profile_spec_rules():
    return {"mesh_profile": canonical_mesh_profile}


def mesh_profile_references(operation):
    if operation.get("kind") != "mesh_profile":
        return []
    parent = (operation.get("parameters") or {}).get("parent")
    return [parent] if isinstance(parent, str) and parent.strip() else []


def mesh_profile_work_counts(kind, params, base_counts):
    if kind != "mesh_profile":
        return None
    op = str(params.get("op") or "EXTRUDE").upper()
    segs = max(8, int(params.get("segments") or 32))
    if op == "REVOLVE":
        v, f = min(MAX_VERTICES, segs * 64), min(MAX_FACES, segs * 64)
    elif op == "SWEEP":
        n = max(2, len(params.get("path") or ()))
        v, f = min(MAX_VERTICES, n * 64), min(MAX_FACES, n * 64)
    elif op == "LOFT":
        n = max(2, len(params.get("sections") or ()))
        v, f = min(MAX_VERTICES, n * 64), min(MAX_FACES, n * 64)
    else:
        steps = max(2, int(abs(float(params.get("twist_deg") or 0.0)) / 15.0) + 3)
        v, f = min(MAX_VERTICES, steps * 64), min(MAX_FACES, steps * 64)
    return v, min(MAX_EDGES, max(v, f * 2)), f
