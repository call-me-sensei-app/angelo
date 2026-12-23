# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python heightfield and parametric surface mesh builders using safe_math_ast (NO_NUMPY_OK)."""

from collections import OrderedDict
import hashlib
import json
import math

from .safe_math_ast import SafeMathError, compile_expr, resolve_number_or_expr

MAX_SURFACE_GRID = 65_536
MAX_COORD = 100_000.0
_HEIGHTFIELD_VARS = ("x", "y", "u", "v", "r", "seed")
_PARAMETRIC_VARS = ("u", "v", "tu", "tv", "seed")
_HF_CACHE_KEYS = ("size", "resolution", "seed", "height", "heights", "clamp_min", "clamp_max", "skirt_z", "emit_attributes")
_HF_CACHE = OrderedDict()


def _hf_cache_key(params):
    try:
        payload = json.dumps([params.get(k) for k in _HF_CACHE_KEYS], separators=(",", ":"), sort_keys=True, allow_nan=False)
    except (TypeError, ValueError):
        return None
    return hashlib.blake2b(payload.encode("utf-8"), digest_size=16).digest()


def _parse_heights_grid(raw, nx, ny):
    if not isinstance(raw, list) or not raw:
        raise ValueError("mesh_heightfield heights must be a non-empty flat or nested array")
    if isinstance(raw[0], (list, tuple)):
        if len(raw) == ny and all(isinstance(row, (list, tuple)) and len(row) == nx for row in raw):
            grid = [[float(raw[j][i]) for i in range(nx)] for j in range(ny)]
        elif len(raw) == nx and all(isinstance(row, (list, tuple)) and len(row) == ny for row in raw):
            grid = [[float(raw[i][j]) for i in range(nx)] for j in range(ny)]
        else:
            raise ValueError(f"mesh_heightfield nested heights shape must match resolution [{nx}, {ny}]")
    else:
        if len(raw) != nx * ny:
            raise ValueError(f"mesh_heightfield flat heights length {len(raw)} does not match {nx}*{ny}={nx * ny}")
        grid = [[float(raw[j * nx + i]) for i in range(nx)] for j in range(ny)]
    for j in range(ny):
        for i in range(nx):
            val = grid[j][i]
            if not math.isfinite(val) or abs(val) > MAX_COORD:
                raise ValueError(f"mesh_heightfield heights[{j}][{i}] is non-finite or out of bounds")
    return grid


def _compute_slopes(grid, sx, sy, nx, ny):
    dx = sx / max(1, nx - 1)
    dy = sy / max(1, ny - 1)
    slopes = []
    for j in range(ny):
        j0, j1 = max(0, j - 1), min(ny - 1, j + 1)
        span_y = max(1e-12, (j1 - j0) * dy)
        for i in range(nx):
            i0, i1 = max(0, i - 1), min(nx - 1, i + 1)
            span_x = max(1e-12, (i1 - i0) * dx)
            gx = (grid[j][i1] - grid[j][i0]) / span_x
            gy = (grid[j1][i] - grid[j0][i]) / span_y
            g2 = gx * gx + gy * gy
            slopes.append(math.sqrt(g2 / (1.0 + g2)))
    return slopes


def build_heightfield(params):
    """Build heightfield mesh -> ``(verts, faces, uvs, attributes)`` in pure Python."""
    sx, sy = float(params["size"][0]), float(params["size"][1])
    nx, ny = int(params["resolution"][0]), int(params["resolution"][1])
    if nx < 2 or ny < 2 or nx > 256 or ny > 256 or nx * ny > MAX_SURFACE_GRID:
        raise ValueError(f"mesh_heightfield resolution [{nx}, {ny}] exceeds bounds (2..256, nx*ny <= {MAX_SURFACE_GRID})")
    if sx <= 0.0 or sy <= 0.0 or not (math.isfinite(sx) and math.isfinite(sy)):
        raise ValueError("mesh_heightfield size components must be positive and finite")
    cache_key = _hf_cache_key(params) if (params.get("heights") is not None or nx * ny >= 64) else None
    if cache_key is not None and cache_key in _HF_CACHE:
        _HF_CACHE.move_to_end(cache_key)
        cv, cf, cu, ca = _HF_CACHE[cache_key]
        return list(cv), list(cf), list(cu), {k: list(v) for k, v in ca.items()}

    seed = float(params.get("seed", 0))
    height_expr = params.get("height")
    heights_arr = params.get("heights")
    if isinstance(height_expr, list) and heights_arr is None:
        heights_arr, height_expr = height_expr, None
    if height_expr is not None and heights_arr is not None:
        raise ValueError("mesh_heightfield cannot specify both 'height' expression and 'heights' array")
    if height_expr is None and heights_arr is None:
        raise ValueError("mesh_heightfield requires either 'height' expression or 'heights' array")

    clamp_min = params.get("clamp_min")
    clamp_max = params.get("clamp_max")
    if clamp_min is not None and clamp_max is not None and float(clamp_min) > float(clamp_max):
        raise ValueError("mesh_heightfield clamp_min cannot exceed clamp_max")

    if heights_arr is not None:
        grid = _parse_heights_grid(heights_arr, nx, ny)
    else:
        try:
            compiled = compile_expr(str(height_expr), allowed_vars=_HEIGHTFIELD_VARS, require_prefix=False)
        except SafeMathError as err:
            raise ValueError(f"mesh_heightfield invalid height expression: {err}") from None
        grid = []
        env = {"seed": seed}
        for j in range(ny):
            v = j / (ny - 1)
            y = (v - 0.5) * sy
            row = []
            for i in range(nx):
                u = i / (nx - 1)
                x = (u - 0.5) * sx
                env["x"], env["y"], env["u"], env["v"], env["r"] = x, y, u, v, math.hypot(x, y)
                try:
                    z = compiled.eval(env)
                except SafeMathError as err:
                    raise ValueError(f"mesh_heightfield height evaluation failed: {err}") from None
                row.append(z)
            grid.append(row)

    c_lo = float(clamp_min) if clamp_min is not None else None
    c_hi = float(clamp_max) if clamp_max is not None else None
    verts, uv_pts = [], []
    min_z = float("inf")
    for j in range(ny):
        v = j / (ny - 1)
        y = (v - 0.5) * sy
        for i in range(nx):
            u = i / (nx - 1)
            x = (u - 0.5) * sx
            z = grid[j][i]
            if c_lo is not None and z < c_lo:
                z = c_lo
            if c_hi is not None and z > c_hi:
                z = c_hi
            if not math.isfinite(z) or abs(z) > MAX_COORD:
                raise ValueError("mesh_heightfield produced non-finite or unbounded height")
            grid[j][i] = z
            if z < min_z:
                min_z = z
            verts.append((x, y, z))
            uv_pts.append((u, v))

    faces, face_uvs = [], []
    for j in range(ny - 1):
        row0, row1 = j * nx, (j + 1) * nx
        for i in range(nx - 1):
            a, b, c, d = row0 + i, row0 + i + 1, row1 + i + 1, row1 + i
            faces.append((a, b, c, d))
            face_uvs.append((uv_pts[a], uv_pts[b], uv_pts[c], uv_pts[d]))

    emit = {str(a).lower() for a in (params.get("emit_attributes") or ())}
    attrs = {}
    if "height" in emit:
        attrs["height"] = [v[2] for v in verts]
    if "slope" in emit:
        attrs["slope"] = _compute_slopes(grid, sx, sy, nx, ny)

    skirt_z = params.get("skirt_z")
    if skirt_z is not None:
        sz = float(skirt_z)
        if not math.isfinite(sz) or abs(sz) > MAX_COORD:
            raise ValueError("mesh_heightfield skirt_z must be finite and within bounds")
        if sz >= min_z - 1e-6:
            raise ValueError(f"mesh_heightfield skirt_z ({sz:g}) must be strictly below minimum height ({min_z:g})")
        perim_top = (
            [i for i in range(nx)]
            + [j * nx + (nx - 1) for j in range(1, ny)]
            + [(ny - 1) * nx + i for i in range(nx - 2, -1, -1)]
            + [j * nx for j in range(ny - 2, 0, -1)]
        )
        perim_bot = []
        for top_idx in perim_top:
            tx, ty, _ = verts[top_idx]
            perim_bot.append(len(verts))
            verts.append((tx, ty, sz))
            if "height" in attrs:
                attrs["height"].append(sz)
            if "slope" in attrs:
                attrs["slope"].append(1.0)
        p_len = len(perim_top)
        for k in range(p_len):
            kn = (k + 1) % p_len
            t0, t1 = perim_top[k], perim_top[kn]
            b0, b1 = perim_bot[k], perim_bot[kn]
            faces.append((t0, b0, b1, t1))
            u0, u1 = k / p_len, (k + 1) / p_len
            face_uvs.append(((u0, 1.0), (u0, 0.0), (u1, 0.0), (u1, 1.0)))
        center_idx = len(verts)
        verts.append((0.0, 0.0, sz))
        if "height" in attrs:
            attrs["height"].append(sz)
        if "slope" in attrs:
            attrs["slope"].append(0.0)
        for k in range(p_len):
            kn = (k + 1) % p_len
            faces.append((center_idx, perim_bot[kn], perim_bot[k]))
            face_uvs.append(((0.5, 0.5), (0.5, 0.0), (0.0, 0.0)))

    if cache_key is not None:
        _HF_CACHE[cache_key] = (tuple(verts), tuple(faces), tuple(face_uvs), {k: tuple(v) for k, v in attrs.items()})
        if len(_HF_CACHE) > 4:
            _HF_CACHE.popitem(last=False)
    return verts, faces, face_uvs, attrs


def _resolve_range(raw_range, label, seed):
    if not isinstance(raw_range, (list, tuple)) or len(raw_range) != 2:
        raise ValueError(f"mesh_parametric {label} must be a 2-element [start, end] range")
    env = {"seed": float(seed)}
    vals = []
    for idx, item in enumerate(raw_range):
        try:
            if isinstance(item, str) and not item.strip().startswith("="):
                v = compile_expr(item, allowed_vars=("seed",), require_prefix=False).eval(env)
            else:
                v = resolve_number_or_expr(item, env=env, allowed_vars=("seed",))
        except SafeMathError as err:
            raise ValueError(f"mesh_parametric {label}[{idx}] invalid: {err}") from None
        vals.append(v)
    if abs(vals[1] - vals[0]) <= 1e-12:
        raise ValueError(f"mesh_parametric {label} endpoints must be distinct")
    return vals[0], vals[1]


def _compile_coord(raw, axis_label):
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        val = float(raw)
        if not math.isfinite(val) or abs(val) > MAX_COORD:
            raise ValueError(f"mesh_parametric {axis_label} constant out of bounds")
        return lambda _env, _v=val: _v
    try:
        comp = compile_expr(str(raw), allowed_vars=_PARAMETRIC_VARS, require_prefix=False)
    except SafeMathError as err:
        raise ValueError(f"mesh_parametric invalid {axis_label} expression: {err}") from None
    return comp.eval


def _row_is_pole(row_pts, tol=1e-7):
    p0 = row_pts[0]
    return all(math.dist(p, p0) <= tol for p in row_pts[1:])


def build_parametric(params):
    """Build parametric surface mesh -> ``(verts, faces, uvs)`` in pure Python."""
    u_steps = int(params.get("u_steps", 32))
    v_steps = int(params.get("v_steps", 24))
    if u_steps < 2 or v_steps < 2 or u_steps > 256 or v_steps > 256 or u_steps * v_steps > MAX_SURFACE_GRID:
        raise ValueError(f"mesh_parametric steps ({u_steps}, {v_steps}) exceed bounds (2..256, product <= {MAX_SURFACE_GRID})")

    close_u = bool(params.get("close_u", False))
    close_v = bool(params.get("close_v", False))
    if close_u and u_steps < 3:
        raise ValueError("mesh_parametric close_u=True requires u_steps >= 3")
    if close_v and v_steps < 3:
        raise ValueError("mesh_parametric close_v=True requires v_steps >= 3")

    seed = float(params.get("seed", 0))
    u0, u1 = _resolve_range(params.get("u_range", [0.0, 1.0]), "u_range", seed)
    v0, v1 = _resolve_range(params.get("v_range", [0.0, 1.0]), "v_range", seed)

    fx = _compile_coord(params["x"], "x")
    fy = _compile_coord(params["y"], "y")
    fz = _compile_coord(params["z"], "z")

    u_div = u_steps if close_u else (u_steps - 1)
    v_div = v_steps if close_v else (v_steps - 1)
    sample_grid = []
    env = {"seed": seed}
    for j in range(v_steps):
        tv = j / v_div
        v_val = v0 + (v1 - v0) * tv
        row = []
        for i in range(u_steps):
            tu = i / u_div
            u_val = u0 + (u1 - u0) * tu
            env["u"], env["v"], env["tu"], env["tv"] = u_val, v_val, tu, tv
            try:
                px, py, pz = fx(env), fy(env), fz(env)
            except SafeMathError as err:
                raise ValueError(f"mesh_parametric evaluation failed: {err}") from None
            if not (math.isfinite(px) and math.isfinite(py) and math.isfinite(pz)) or max(abs(px), abs(py), abs(pz)) > MAX_COORD:
                raise ValueError("mesh_parametric produced non-finite or unbounded coordinates")
            row.append((px, py, pz))
        sample_grid.append(row)

    verts, idx_grid, row_pole = [], [], []
    for j in range(v_steps):
        row_pts = sample_grid[j]
        if not close_v and (j == 0 or j == v_steps - 1) and _row_is_pole(row_pts):
            pid = len(verts)
            verts.append(row_pts[0])
            idx_grid.append([pid] * u_steps)
            row_pole.append(True)
        else:
            b0 = len(verts)
            verts.extend(row_pts)
            idx_grid.append(list(range(b0, b0 + u_steps)))
            row_pole.append(False)

    faces, face_uvs = [], []
    n_u_spans = u_steps if close_u else (u_steps - 1)
    n_v_spans = v_steps if close_v else (v_steps - 1)
    for j in range(n_v_spans):
        jn = (j + 1) % v_steps
        vt0, vt1 = j / v_div, (1.0 if (close_v and j == n_v_spans - 1) else (jn / v_div))
        for i in range(n_u_spans):
            inext = (i + 1) % u_steps
            ut0, ut1 = i / u_div, (1.0 if (close_u and i == n_u_spans - 1) else (inext / u_div))
            a, b, c, d = idx_grid[j][i], idx_grid[j][inext], idx_grid[jn][inext], idx_grid[jn][i]
            if a == b and c == d:
                continue
            if a == b:
                if len({a, c, d}) == 3:
                    faces.append((a, c, d))
                    face_uvs.append(((0.5 * (ut0 + ut1), vt0), (ut1, vt1), (ut0, vt1)))
            elif c == d:
                if len({a, b, c}) == 3:
                    faces.append((a, b, c))
                    face_uvs.append(((ut0, vt0), (ut1, vt0), (0.5 * (ut0 + ut1), vt1)))
            else:
                if len({a, b, c, d}) == 4:
                    faces.append((a, b, c, d))
                    face_uvs.append(((ut0, vt0), (ut1, vt0), (ut1, vt1), (ut0, vt1)))

    cap_v = str(params.get("cap_v") or "NONE").upper()
    if close_u and not close_v and cap_v != "NONE":
        targets = []
        if cap_v in ("START", "BOTH") and not row_pole[0]:
            targets.append((0, True))
        if cap_v in ("END", "BOTH") and not row_pole[-1]:
            targets.append((v_steps - 1, False))
        for r_idx, reverse_cap in targets:
            ring = idx_grid[r_idx]
            cx = sum(verts[vid][0] for vid in ring) / u_steps
            cy = sum(verts[vid][1] for vid in ring) / u_steps
            cz = sum(verts[vid][2] for vid in ring) / u_steps
            cid = len(verts)
            verts.append((cx, cy, cz))
            for i in range(u_steps):
                inext = (i + 1) % u_steps
                u_a, u_b = i / u_steps, (i + 1) / u_steps
                if reverse_cap:
                    faces.append((cid, ring[inext], ring[i]))
                    face_uvs.append(((0.5, 0.5), (u_b, 0.0), (u_a, 0.0)))
                else:
                    faces.append((cid, ring[i], ring[inext]))
                    face_uvs.append(((0.5, 0.5), (u_a, 1.0), (u_b, 1.0)))

    if not faces:
        raise ValueError("mesh_parametric produced no valid faces")
    return verts, faces, face_uvs
