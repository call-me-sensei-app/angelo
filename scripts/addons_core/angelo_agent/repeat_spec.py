# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python schema & deterministic transform expander for ``repeat`` (NO_NUMPY_OK)."""

import math
import re

from .action_schema_types import (
    HANDLE,
    MAX_EDGES,
    MAX_FACES,
    MAX_VERTICES,
    NULLABLE_POINTER,
    OBJECT_REFERENCE,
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
from .safe_math_ast import SafeMathError, compile_expr, is_expr_string
from .safe_math_noise import hash1

MAX_REPEAT_COUNT = 1024
REPEAT_PATTERNS = ("LINEAR", "GRID", "RADIAL", "ALONG_CURVE", "ON_SURFACE", "VALUES")
REPEAT_AXES = ("X", "Y", "Z")
INLINE_PRIMITIVES = ("CUBE", "UV_SPHERE", "ICO_SPHERE", "CYLINDER", "CONE", "PLANE", "CIRCLE", "TORUS")

_IDENT_PATTERN = r"^[A-Za-z][A-Za-z0-9_]{0,31}$"
_NUM_OR_EXPR = {"oneOf": [number(-100000.0, 100000.0), text(512)]}
_ROT_OR_EXPR = {"oneOf": [number(-3600.0, 3600.0), text(512)]}
_SCALE_OR_EXPR = {"oneOf": [number(-1000.0, 1000.0), text(512)]}
_CURVE_FIELD = {
    "oneOf": [HANDLE, OBJECT_REFERENCE, array(vector(), 2, 256), {"type": "null"}],
    "default": None,
}
_VALUES_FIELD = nullable({
    "oneOf": [
        array(number(-100000.0, 100000.0), 1, MAX_REPEAT_COUNT),
        array(array(number(-100000.0, 100000.0), 1, 6), 1, MAX_REPEAT_COUNT),
    ],
})
_LET_SCHEMA = {
    "type": "object",
    "properties": {},
    "additionalProperties": _NUM_OR_EXPR,
    "propertyNames": {"pattern": _IDENT_PATTERN},
    "maxProperties": 32,
    "default": {},
}
_INLINE_PRIMITIVE_SCHEMA = obj({
    "primitive": enum(INLINE_PRIMITIVES, "CUBE"),
    "name": text(default="RepeatItem"),
    "size": number(1e-5, 1000.0, 1.0),
    "radius": number(1e-5, 1000.0, 0.5),
    "radius_top": number(0.0, 1000.0, 0.0),
    "depth": number(1e-5, 1000.0, 1.0),
    "segments": integer(3, 64, 24),
    "rings": integer(3, 64, 12),
    "subdivisions": integer(1, 4, 2),
    "major_radius": number(1e-5, 1000.0, 1.0),
    "minor_radius": number(1e-5, 1000.0, 0.25),
    "major_segments": integer(3, 64, 32),
    "minor_segments": integer(3, 32, 12),
    "cap_ends": boolean(True),
    "fill": boolean(True),
    "material": nullable(text()),
    "base_color": nullable(array(number(0.0, 1.0), 4, 4)),
}, ["primitive"])

REPEAT_SCHEMA = obj({
    "source": NULLABLE_POINTER,
    "primitive": nullable(_INLINE_PRIMITIVE_SCHEMA),
    "pattern": enum(REPEAT_PATTERNS, "LINEAR"),
    "count": integer(1, MAX_REPEAT_COUNT, 1),
    "grid": nullable(array(integer(1, MAX_REPEAT_COUNT), 2, 3)),
    "step": vector([1.0, 0.0, 0.0]),
    "radius": number(0.0, 100000.0, 1.0),
    "axis": enum(REPEAT_AXES, "Z"),
    "angle_deg": number(-3600.0, 3600.0, 360.0),
    "curve": _CURVE_FIELD,
    "surface": NULLABLE_POINTER,
    "values": _VALUES_FIELD,
    "var": text(32, default="i", pattern=_IDENT_PATTERN),
    "let": _LET_SCHEMA,
    "condition": nullable(text(512)),
    "location": nullable(array(_NUM_OR_EXPR, 3, 3)),
    "rotation_deg": nullable(array(_ROT_OR_EXPR, 3, 3)),
    "scale": nullable(array(_SCALE_OR_EXPR, 3, 3)),
    "name_pattern": text(64, default="{base}_{i:02d}"),
    "instance_of": boolean(True),
    "align_to_path": boolean(False),
    "align_normal": boolean(False),
    "seed": integer(0, 2147483647, 0),
    "collection": nullable(text()),
    "parent": NULLABLE_POINTER,
    "alias_prefix": nullable(text(24, pattern=r"^[A-Za-z][A-Za-z0-9_]{0,23}$")),
    "merge": boolean(False),
    "name": nullable(text(64)),
    "alias": nullable(text(32, pattern=r"^\$?[A-Za-z][A-Za-z0-9_]{0,31}$")),
})

REPEAT_SCHEMAS = {"repeat": REPEAT_SCHEMA}
REPEAT_SCENE_KINDS = frozenset()
REPEAT_CREATE_KINDS = frozenset({"repeat"})
REPEAT_MUTATIONS = {"repeat": ["object", "transforms"]}
REPEAT_CREATES = {"repeat": ["object", "data_if_full"]}
REPEAT_GEOMETRY_KEEPS = frozenset({"repeat"})
REPEAT_NOTES = {
    "repeat": (
        "repeat: deterministically places up to 1024 linked/full copies (or merge=true into 1 single mesh object with name/alias) "
        "along LINEAR/GRID/RADIAL/ALONG_CURVE/ON_SURFACE/VALUES with safe '=expr' (vars: i,j,k,n,t,x,y,z,seed; rand(idx))."
    ),
}

_TMPL_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)(?::(0?[0-9]+d))?\}")
_BASE_VARS = ("i", "j", "k", "n", "t", "x", "y", "z", "seed")


def format_instance_name(pattern, values):
    """Safe restricted template formatter supporting ``{base}`` and ``{i:02d}`` with zero attribute access."""
    def _sub(match):
        key, spec = match.group(1), match.group(2)
        if key not in values:
            return match.group(0)
        val = values[key]
        if spec:
            return format(int(val), spec)
        return str(val)

    out = _TMPL_RE.sub(_sub, str(pattern or "{base}_{i:02d}")).strip()
    return (out or f"{values.get('base', 'Item')}_{int(values.get('i', 0)):02d}")[:63]


def _euler_from_tangent(tangent):
    tx, ty, tz = tangent
    ln = math.sqrt(tx * tx + ty * ty + tz * tz)
    if ln <= 1e-12:
        return (0.0, 0.0, 0.0)
    tx, ty, tz = tx / ln, ty / ln, tz / ln
    yaw = math.degrees(math.atan2(ty, tx))
    pitch = math.degrees(-math.atan2(tz, math.hypot(tx, ty)))
    return (0.0, pitch, yaw)


def _euler_from_normal(normal):
    nx, ny, nz = normal
    ln = math.sqrt(nx * nx + ny * ny + nz * nz)
    if ln <= 1e-12:
        return (0.0, 0.0, 0.0)
    nx, ny, nz = nx / ln, ny / ln, nz / ln
    if abs(nz) > 1.0 - 1e-7:
        return (0.0, 0.0, 0.0) if nz > 0.0 else (180.0, 0.0, 0.0)
    yaw = math.degrees(math.atan2(ny, nx))
    tilt = math.degrees(math.acos(max(-1.0, min(1.0, nz))))
    return (0.0, tilt, yaw)


def sample_polyline_points(points, count):
    """Arc-length sample ``count`` ``(position, tangent)`` pairs along a 3D polyline."""
    pts = [(float(p[0]), float(p[1]), float(p[2])) for p in points]
    if len(pts) < 2:
        raise ValueError("repeat ALONG_CURVE requires a curve with at least 2 points")
    segs = [math.dist(pts[k], pts[k + 1]) for k in range(len(pts) - 1)]
    total = sum(segs)
    if total <= 1e-9:
        raise ValueError("repeat ALONG_CURVE path has zero total length")
    dists = [0.0] if count == 1 else [total * idx / (count - 1) for idx in range(count)]
    out, seg_i, acc = [], 0, 0.0
    for d in dists:
        while seg_i < len(segs) - 1 and d > acc + segs[seg_i] + 1e-9:
            acc += segs[seg_i]
            seg_i += 1
        a, b = pts[seg_i], pts[seg_i + 1]
        sl = segs[seg_i]
        u = 0.0 if sl <= 1e-12 else max(0.0, min(1.0, (d - acc) / sl))
        pos = (a[0] + (b[0] - a[0]) * u, a[1] + (b[1] - a[1]) * u, a[2] + (b[2] - a[2]) * u)
        tan = ((b[0] - a[0]) / sl, (b[1] - a[1]) / sl, (b[2] - a[2]) / sl) if sl > 1e-12 else (1.0, 0.0, 0.0)
        out.append((pos, tan))
    return out


def _compile_channel(raw_vec, allowed_vars, label, abs_limit):
    if raw_vec is None:
        return None
    compiled = []
    for axis_i, item in enumerate(raw_vec):
        if isinstance(item, (int, float)) and not isinstance(item, bool):
            val = float(item)
            if not math.isfinite(val) or abs(val) > abs_limit:
                raise ValueError(f"repeat {label}[{axis_i}] out of finite bounds (+/-{abs_limit})")
            compiled.append((False, val))
        elif is_expr_string(item):
            try:
                expr = compile_expr(item, allowed_vars=allowed_vars, require_prefix=True)
            except SafeMathError as err:
                raise ValueError(f"repeat {label}[{axis_i}] invalid expression: {err}") from None
            compiled.append((True, expr))
        else:
            raise ValueError(f"repeat {label}[{axis_i}] must be a number or '=expr' string")
    return compiled


def _pattern_slots(params, *, curve_points=None, surface_samples=None):
    pat = str(params.get("pattern") or "LINEAR").upper()
    seed = int(params.get("seed", 0))
    step = params.get("step") or [1.0, 0.0, 0.0]
    slots = []
    if pat == "LINEAR":
        n = int(params.get("count", 1))
        for idx in range(n):
            t = idx / (n - 1) if n > 1 else 0.0
            slots.append((idx, idx, 0, 0, t, (step[0] * idx, step[1] * idx, step[2] * idx), (0.0, 0.0, 0.0)))
    elif pat == "GRID":
        grid = params.get("grid")
        if not grid or len(grid) not in (2, 3):
            raise ValueError("repeat GRID requires grid=[nx, ny] or [nx, ny, nz]")
        nx, ny, nz = int(grid[0]), int(grid[1]), int(grid[2]) if len(grid) == 3 else 1
        total = nx * ny * nz
        if total < 1 or total > MAX_REPEAT_COUNT:
            raise ValueError(f"repeat GRID total {total} exceeds limit {MAX_REPEAT_COUNT}")
        idx = 0
        for k in range(nz):
            for j in range(ny):
                for i in range(nx):
                    t = idx / (total - 1) if total > 1 else 0.0
                    slots.append((idx, i, j, k, t, (step[0] * i, step[1] * j, step[2] * k), (0.0, 0.0, 0.0)))
                    idx += 1
    elif pat == "RADIAL":
        n = int(params.get("count", 1))
        r = float(params.get("radius", 1.0))
        axis = str(params.get("axis") or "Z").upper()
        angle_deg = float(params.get("angle_deg", 360.0))
        align = bool(params.get("align_to_path", False))
        full = abs(abs(angle_deg) - 360.0) <= 1e-4
        for idx in range(n):
            t = idx / (n - 1) if n > 1 else 0.0
            ang_d = (angle_deg * idx / n) if full else (angle_deg * t)
            ang = math.radians(ang_d)
            c, s = math.cos(ang), math.sin(ang)
            if axis == "Z":
                pos, rot = (r * c, r * s, 0.0), ((0.0, 0.0, ang_d) if align else (0.0, 0.0, 0.0))
            elif axis == "Y":
                pos, rot = (r * s, 0.0, r * c), ((0.0, ang_d, 0.0) if align else (0.0, 0.0, 0.0))
            else:
                pos, rot = (0.0, r * c, r * s), ((ang_d, 0.0, 0.0) if align else (0.0, 0.0, 0.0))
            slots.append((idx, idx, 0, 0, t, pos, rot))
    elif pat == "ALONG_CURVE":
        n = int(params.get("count", 1))
        pts = curve_points if curve_points is not None else (params.get("curve") if isinstance(params.get("curve"), list) else None)
        if pts is None:
            if not isinstance(params.get("curve"), str):
                raise ValueError("repeat ALONG_CURVE requires curve (object pointer or 3D polyline points)")
            pts = [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0]]
        align = bool(params.get("align_to_path", False))
        for idx, (pos, tan) in enumerate(sample_polyline_points(pts, n)):
            t = idx / (n - 1) if n > 1 else 0.0
            rot = _euler_from_tangent(tan) if align else (0.0, 0.0, 0.0)
            slots.append((idx, idx, 0, 0, t, pos, rot))
    elif pat == "ON_SURFACE":
        n = int(params.get("count", 1))
        if not params.get("surface") and surface_samples is None:
            raise ValueError("repeat ON_SURFACE requires surface object pointer")
        align = bool(params.get("align_normal", False))
        samples = surface_samples if surface_samples is not None else [
            ((hash1(idx * 2, seed) - 0.5, hash1(idx * 2 + 1, seed) - 0.5, 0.0), (0.0, 0.0, 1.0))
            for idx in range(n)
        ]
        for idx, (pos, nrm) in enumerate(samples[:MAX_REPEAT_COUNT]):
            t = idx / (len(samples) - 1) if len(samples) > 1 else 0.0
            rot = _euler_from_normal(nrm) if align else (0.0, 0.0, 0.0)
            slots.append((idx, idx, 0, 0, t, pos, rot))
    elif pat == "VALUES":
        vals = params.get("values")
        if not vals:
            raise ValueError("repeat VALUES requires a non-empty values list")
        n = len(vals)
        if n > MAX_REPEAT_COUNT:
            raise ValueError(f"repeat VALUES length {n} exceeds limit {MAX_REPEAT_COUNT}")
        for idx, entry in enumerate(vals):
            t = idx / (n - 1) if n > 1 else 0.0
            if isinstance(entry, (int, float)):
                pos, rot = (float(entry), 0.0, 0.0), (0.0, 0.0, 0.0)
            else:
                e = [float(v) for v in entry]
                pos = (e[0], e[1] if len(e) > 1 else 0.0, e[2] if len(e) > 2 else 0.0)
                rot = (e[3] if len(e) > 3 else 0.0, e[4] if len(e) > 4 else 0.0, e[5] if len(e) > 5 else 0.0)
            slots.append((idx, idx, 0, 0, t, pos, rot))
    else:
        raise ValueError(f"Unsupported repeat pattern: {pat!r}")
    return slots


def expand_repeat_transforms(params, *, base_name="Item", curve_points=None, surface_samples=None):
    """Deterministically expand ``repeat`` parameters into filtered per-instance transforms."""
    slots = _pattern_slots(params, curve_points=curve_points, surface_samples=surface_samples)
    total_n = len(slots)
    if total_n > MAX_REPEAT_COUNT:
        raise ValueError(f"repeat instance count {total_n} exceeds limit {MAX_REPEAT_COUNT}")

    var_name = str(params.get("var") or "i")
    seed = float(params.get("seed", 0))
    let_raw = params.get("let") or {}
    allowed = set(_BASE_VARS) | {var_name}

    compiled_let = []
    for key, val in let_raw.items():
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            compiled_let.append((key, False, float(val)))
        elif isinstance(val, str) and val.strip():
            try:
                expr = compile_expr(val, allowed_vars=allowed, require_prefix=False)
            except SafeMathError as err:
                raise ValueError(f"repeat let.{key} invalid expression: {err}") from None
            compiled_let.append((key, True, expr))
        else:
            raise ValueError(f"repeat let.{key} must be a number or '=expr' string (e.g. '=i * 0.5')")
        allowed.add(key)

    cond_expr = None
    if params.get("condition") is not None:
        try: cond_expr = compile_expr(params["condition"], allowed_vars=allowed, require_prefix=False)
        except SafeMathError as err: raise ValueError(f"repeat condition invalid expression: {err}") from None

    loc_c = _compile_channel(params.get("location"), allowed, "location", 100000.0)
    rot_c = _compile_channel(params.get("rotation_deg"), allowed, "rotation_deg", 3600.0)
    scl_c = _compile_channel(params.get("scale"), allowed, "scale", 1000.0)

    name_pat = params.get("name_pattern") or "{base}_{i:02d}"
    alias_prefix = params.get("alias_prefix")
    instances = []
    for idx, ic, jc, kc, t, bpos, brot in slots:
        env = {
            "i": float(ic), "j": float(jc), "k": float(kc),
            "n": float(total_n), "t": float(t),
            "x": float(bpos[0]), "y": float(bpos[1]), "z": float(bpos[2]),
            "seed": seed,
        }
        if var_name != "i":
            env[var_name] = float(idx)
        for key, is_ex, payload in compiled_let:
            try:
                env[key] = payload.eval(env) if is_ex else payload
            except SafeMathError as err:
                raise ValueError(f"repeat let.{key} failed at index {idx}: {err}") from None
        if cond_expr is not None:
            try:
                if not cond_expr.eval_bool(env):
                    continue
            except SafeMathError as err:
                raise ValueError(f"repeat condition failed at index {idx}: {err}") from None

        def _eval_vec(comp_list, default_vec, label, abs_lim):
            if comp_list is None:
                return [float(default_vec[0]), float(default_vec[1]), float(default_vec[2])]
            vec = []
            for ax_i, (is_ex, payload) in enumerate(comp_list):
                try:
                    v = payload.eval(env) if is_ex else payload
                except SafeMathError as err:
                    raise ValueError(f"repeat {label}[{ax_i}] failed at index {idx}: {err}") from None
                if not math.isfinite(v) or abs(v) > abs_lim:
                    raise ValueError(f"repeat {label}[{ax_i}] exceeded bounds (+/-{abs_lim}) at index {idx}")
                vec.append(float(v))
            return vec

        loc = _eval_vec(loc_c, bpos, "location", 100000.0)
        rot_deg = _eval_vec(rot_c, brot, "rotation_deg", 3600.0)
        scl = _eval_vec(scl_c, (1.0, 1.0, 1.0), "scale", 1000.0)
        if any(abs(v) < 1e-6 for v in scl):
            raise ValueError(f"repeat scale contains zero component at index {idx}")

        out_idx = len(instances)
        name = format_instance_name(name_pat, {"base": base_name, "i": ic, "j": jc, "k": kc, "idx": idx, "n": total_n, var_name: idx})
        alias = f"${alias_prefix}_{out_idx:02d}" if alias_prefix else None
        instances.append({
            "index": idx,
            "name": name,
            "alias": alias,
            "location": loc,
            "rotation_deg": rot_deg,
            "scale": scl,
        })
    return instances


def canonical_repeat(result, _raw):
    """Cross-field and pure-Python dry-run validation for ``repeat``."""
    params = result["parameters"]
    if (params.get("source") is None) == (params.get("primitive") is None):
        raise ValueError("repeat requires exactly one of 'source' or inline 'primitive'")
    base = params["primitive"]["name"] if params.get("primitive") else "Item"
    expand_repeat_transforms(params, base_name=base)


def repeat_spec_rules():
    return {"repeat": canonical_repeat}


def repeat_references(operation):
    if operation.get("kind") != "repeat":
        return []
    p = operation.get("parameters") or {}
    refs = []
    for key in ("source", "surface", "parent"):
        val = p.get(key)
        if isinstance(val, str) and val.strip():
            refs.append(val)
    curve = p.get("curve")
    if isinstance(curve, str) and curve.strip():
        refs.append(curve)
    return refs


def sample_cubic_bezier(p0, p1, p2, p3, steps=12):
    """Evaluate ``steps + 1`` points along cubic Bezier ``(p0, p1, p2, p3)``."""
    n = max(1, int(steps))
    out = []
    for k in range(n + 1):
        t = k / float(n); u = 1.0 - t
        w0, w1, w2, w3 = u * u * u, 3.0 * u * u * t, 3.0 * u * t * t, t * t * t
        out.append(tuple(w0 * p0[c] + w1 * p1[c] + w2 * p2[c] + w3 * p3[c] for c in range(3)))
    return out


def repeat_program_aliases(operation, _state=None):
    """Return deterministic ``$<alias_prefix>_00``.. (or merged ``$<alias>``) aliases created by ``repeat``."""
    if not isinstance(operation, dict) or operation.get("kind") != "repeat": return []
    params = operation.get("parameters") or {}
    if params.get("merge"):
        raw = params.get("alias")
        return ["$" + str(raw).lstrip("$")] if isinstance(raw, str) and raw.strip() else []
    if not params.get("alias_prefix"): return []
    return [inst["alias"] for inst in expand_repeat_transforms(params) if inst.get("alias")]


def repeat_work_counts(kind, params, base_counts):
    if kind != "repeat":
        return None
    pat = str(params.get("pattern") or "LINEAR").upper()
    if pat == "GRID" and params.get("grid"): n = math.prod(int(x) for x in params["grid"])
    elif pat == "VALUES" and params.get("values"): n = len(params["values"])
    else: n = int(params.get("count", 1))
    n = max(1, min(MAX_REPEAT_COUNT, n))
    v, e, f = max(8, int(base_counts[0])), max(12, int(base_counts[1])), max(6, int(base_counts[2]))
    return min(MAX_VERTICES, v * n), min(MAX_EDGES, e * n), min(MAX_FACES, f * n)
