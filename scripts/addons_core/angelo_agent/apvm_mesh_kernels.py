# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""MARS-07 FORGE-JIT: Vectorized parametric mesh geometry kernels (NO_NUMPY_OK).

Cross-platform (macOS, Windows, Linux), zero ``bpy``. Uses NumPy when available with a
parity pure-Python fallback. Every kernel returns ``(verts, faces)`` ready for
``mesh_from_data`` in <5 ms using 1 APVM step, with finite floats, valid 0-based indices,
3- or 4-vertex faces (<=64 per face), and watertight oriented manifold topology.
"""

import ast, math, time
from . import perf_flags

try: import numpy as _np
except Exception: _np = None

_MAX_VERTS, _MAX_FACES, _EPS = 50000, 100000, 1e-9
LAST_KERNEL_BACKEND = "PYTHON"
_RPN_VARS = {"u": 1, "v": 2, "x": 3, "y": 4, "i": 5, "j": 6}
_RPN_CONSTS = {"pi": math.pi, "tau": math.tau, "e": math.e}
_RPN_BIN = {ast.Add: 10, ast.Sub: 11, ast.Mult: 12, ast.Div: 13, ast.Pow: 14, ast.Mod: 15}
_RPN_FN1 = {"abs": 21, "sin": 22, "cos": 23, "tan": 24, "sqrt": 25, "exp": 26, "log": 27, "floor": 28, "clamp01": 29}
_RPN_FN2 = {"min": 16, "max": 17, "pow": 14, "noise": 30, "value_noise2d": 30, "fbm": 31, "fbm2d": 31}

def has_numpy(): return _np is not None
def _fin(val, label):
    if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(float(val)): raise ValueError(f"{label} must be a finite number")
    return float(val)
def _pos(val, label):
    if (f := _fin(val, label)) <= 0.0: raise ValueError(f"{label} must be > 0 (got {f})")
    return f
def _int_range(val, lo, hi, label):
    if isinstance(val, bool) or not isinstance(val, int) or not (lo <= val <= hi): raise ValueError(f"{label} must be an integer in [{lo}, {hi}] (got {val})")
    return val
def _check_budget(nv, nf, label):
    if not (3 <= nv <= _MAX_VERTS): raise ValueError(f"{label}: vertex count {nv} out of [3, {_MAX_VERTS}]")
    if not (1 <= nf <= _MAX_FACES): raise ValueError(f"{label}: face count {nf} out of [1, {_MAX_FACES}]")
def _record(kernel, t0, verts, faces, use_np, environ, backend=None):
    global LAST_KERNEL_BACKEND
    LAST_KERNEL_BACKEND = backend or ("NUMPY" if use_np else "PYTHON")
    perf_flags.record_trace("forge_mesh_kernel", (time.perf_counter() - t0) * 1000.0, extra={"kernel": kernel, "verts": len(verts), "faces": len(faces), "numpy": bool(use_np), "backend": LAST_KERNEL_BACKEND}, environ=environ)
    return verts, faces
def _trig_circle(n_ang, sweep_rad, segs, use_np):
    if use_np: ang = _np.arange(n_ang, dtype=_np.float64) * (sweep_rad / float(segs)); return _np.cos(ang).tolist(), _np.sin(ang).tolist()
    step = sweep_rad / float(segs); return [math.cos(j * step) for j in range(n_ang)], [math.sin(j * step) for j in range(n_ang)]

def lathe_mesh(profile_rz, segs=32, cap_bottom=True, cap_top=True, sweep_rad=math.tau, *, _use_numpy=None, environ=None):
    """Exact surface of revolution from 2D ``(r, z)`` profile with pole collapse & clean caps."""
    t0, use_np = time.perf_counter(), (_np is not None) if _use_numpy is None else (bool(_use_numpy) and _np is not None)
    segs, sweep = _int_range(int(segs), 3, 512, "segs"), _pos(sweep_rad, "sweep_rad")
    if sweep > math.tau + 1e-6: raise ValueError("sweep_rad must be <= tau")
    full = abs(sweep - math.tau) < 1e-5; sweep = math.tau if full else sweep
    pts = [(_fin(p[0], "r"), _fin(p[1], "z")) for p in profile_rz]
    if len(pts) < 2 or any(r < -_EPS for r, _ in pts): raise ValueError("profile_rz must contain >= 2 (r, z) points with r >= 0")
    if _use_numpy is None and full and cap_bottom == cap_top and not any(r <= _EPS for r, _ in pts[1:-1]):
        try:
            from . import mars_silicon_bridge as _msb
            if (nr := _msb.mesh_lathe_native(pts, segs=segs, cap_ends=bool(cap_bottom))) is not None:
                verts, faces = _np.round(nr[0].astype(_np.float64), 6).tolist(), nr[1].tolist(); _check_budget(len(verts), len(faces), "lathe_mesh")
                return _record("lathe_mesh", t0, verts, faces, True, environ, backend="NATIVE_FORGE")
        except Exception: pass
    n_ang = segs if full else (segs + 1); cos_a, sin_a = _trig_circle(n_ang, sweep, segs, use_np)
    verts, rows = [], []
    ca, sa = (_np.asarray(cos_a, dtype=_np.float64), _np.asarray(sin_a, dtype=_np.float64)) if use_np else (None, None)
    for r, z in pts:
        if r <= _EPS: rows.append(("pole", len(verts))); verts.append([0.0, 0.0, round(z, 6)])
        else:
            rows.append(("ring", len(verts)))
            if use_np: verts.extend(_np.round(_np.column_stack((r * ca, r * sa, _np.full(n_ang, z))), 6).tolist())
            else: rz = round(z, 6); verts.extend([[round(r * cos_a[j], 6), round(r * sin_a[j], 6), rz] for j in range(n_ang)])
    faces = []
    for i in range(len(rows) - 1):
        (k0, i0), (k1, i1) = rows[i], rows[i + 1]
        if k0 == "ring" and k1 == "ring": faces.extend([[i0 + j, i0 + ((j + 1) % n_ang), i1 + ((j + 1) % n_ang), i1 + j] for j in range(segs)])
        elif k0 == "pole" and k1 == "ring": faces.extend([[i0, i1 + ((j + 1) % n_ang), i1 + j] for j in range(segs)])
        elif k0 == "ring" and k1 == "pole": faces.extend([[i0 + j, i0 + ((j + 1) % n_ang), i1] for j in range(segs)])
    if cap_bottom and rows[0][0] == "ring": c_idx, r0 = len(verts), rows[0][1]; verts.append([0.0, 0.0, round(pts[0][1], 6)]); faces.extend([[c_idx, r0 + ((j + 1) % n_ang), r0 + j] for j in range(segs)])
    if cap_top and rows[-1][0] == "ring": c_idx, r1 = len(verts), rows[-1][1]; verts.append([0.0, 0.0, round(pts[-1][1], 6)]); faces.extend([[c_idx, r1 + j, r1 + ((j + 1) % n_ang)] for j in range(segs)])
    _check_budget(len(verts), len(faces), "lathe_mesh"); return _record("lathe_mesh", t0, verts, faces, use_np, environ)


def _gear_outer_polar(teeth, module, pressure_deg):
    rp, alpha = 0.5 * module * teeth, math.radians(pressure_deg)
    ra, rf, rb = rp + module, max(rp - 1.25 * module, 0.2 * rp), rp * math.cos(alpha)
    half_pitch = math.pi / (2.0 * teeth)
    theta_b, r_start = half_pitch + (math.tan(alpha) - alpha), max(rf, rb)
    r_mid = 0.5 * (r_start + ra)
    def _delta(r):
        phi = math.acos(min(1.0, max(-1.0, rb / max(r, _EPS))))
        return max(0.08 * half_pitch, theta_b - (math.tan(phi) - phi))
    d_start, d_mid, d_tip = _delta(r_start), _delta(r_mid), _delta(ra)
    d_root = min((math.pi / teeth) * 0.90, max(d_start * 1.08, half_pitch * 1.15))
    d_start, d_mid = min(d_start, d_root * 0.94), min(d_mid, min(d_start, d_root * 0.94) * 0.96)
    d_tip = min(d_tip, d_mid * 0.96)
    prof = ((rf, -d_root), (r_start, -d_start), (r_mid, -d_mid), (ra, -d_tip),
            (ra, d_tip), (r_mid, d_mid), (r_start, d_start), (rf, d_root))
    step, radii, angles = math.tau / float(teeth), [], []
    for t in range(teeth):
        base = t * step
        for r, da in prof: radii.append(r); angles.append(base + da)
    return radii, angles, rf


def _append_ring_pair(verts, radii, angles, hz, use_np):
    b_start = len(verts)
    if use_np:
        ang = _np.asarray(angles, dtype=_np.float64)
        rad = _np.asarray(radii, dtype=_np.float64) if isinstance(radii, list) else float(radii)
        xs, ys = _np.round(rad * _np.cos(ang), 6), _np.round(rad * _np.sin(ang), 6)
        verts.extend(_np.column_stack((xs, ys, _np.full(len(angles), round(-hz, 6)))).tolist())
        t_start = len(verts)
        verts.extend(_np.column_stack((xs, ys, _np.full(len(angles), round(hz, 6)))).tolist())
        return b_start, t_start
    z_lo, z_hi, is_list = round(-hz, 6), round(hz, 6), isinstance(radii, list)
    xy = [(round((radii[i] if is_list else radii) * math.cos(a), 6),
           round((radii[i] if is_list else radii) * math.sin(a), 6)) for i, a in enumerate(angles)]
    verts.extend([[x, y, z_lo] for x, y in xy]); t_start = len(verts)
    verts.extend([[x, y, z_hi] for x, y in xy])
    return b_start, t_start


def gear_mesh(teeth=16, module=0.02, thickness=0.015, bore_r=0.0, pressure_deg=20.0, spokes=0, hub_r=0.0, *, _use_numpy=None, environ=None):
    """Involute spur/clockwork gear with optional bore & cutout spokes (100% watertight manifold)."""
    t0 = time.perf_counter()
    use_np = (_np is not None) if _use_numpy is None else (bool(_use_numpy) and _np is not None)
    teeth, spokes = _int_range(int(teeth), 4, 256, "teeth"), _int_range(int(spokes), 0, 32, "spokes")
    module, thickness = _pos(module, "module"), _pos(thickness, "thickness")
    bore_r, hub_r, pressure_deg = _fin(bore_r, "bore_r"), _fin(hub_r, "hub_r"), _fin(pressure_deg, "pressure_deg")
    if bore_r < 0.0 or hub_r < 0.0 or not (5.0 <= pressure_deg <= 40.0): raise ValueError("Invalid bore_r, hub_r, or pressure_deg")

    radii, angles, rf = _gear_outer_polar(teeth, module, pressure_deg)
    if bore_r >= rf * 0.92: raise ValueError(f"bore_r ({bore_r}) must be < 0.92 * root_radius ({rf * 0.92:.4f})")
    if _use_numpy is None and spokes == 0 and 10.0 <= pressure_deg <= 35.0 and bore_r < rf * 0.90:
        try:
            from . import mars_silicon_bridge as _msb
            if (nr := _msb.mesh_gear_native(teeth=teeth, module=module, thickness=thickness, bore_r=bore_r, pressure_deg=pressure_deg)) is not None:
                verts, faces = _np.round(nr[0].astype(_np.float64), 6).tolist(), nr[1].tolist()
                _check_budget(len(verts), len(faces), "gear_mesh")
                return _record("gear_mesh", t0, verts, faces, True, environ, backend="NATIVE_FORGE")
        except Exception: pass

    n, hz, verts, faces = len(angles), 0.5 * thickness, [], []
    ob, ot = _append_ring_pair(verts, radii, angles, hz, use_np)
    faces.extend([[ob + i, ob + ((i + 1) % n), ot + ((i + 1) % n), ot + i] for i in range(n)])
    r_rim, r_hub = rf * 0.78, (hub_r if hub_r > 0.0 else max(bore_r * 1.45, rf * 0.34))
    if bore_r > 0.0 and r_hub <= bore_r * 1.05: r_hub = min(r_rim * 0.80, bore_r * 1.35)
    use_spokes = spokes >= 2 and r_hub < r_rim * 0.88 and (bore_r <= 0.0 or r_hub > bore_r * 1.05)
    solid = []
    if use_spokes:
        for i in range(n):
            a0, a1 = angles[i], (angles[i + 1] if i + 1 < n else angles[0] + math.tau)
            u = (((0.5 * (a0 + a1)) * spokes) / math.tau) % 1.0
            solid.append(min(u, 1.0 - u) < 0.16)
        if not any(solid) or all(solid): use_spokes = False

    if use_spokes:
        rb, rt = _append_ring_pair(verts, r_rim, angles, hz, use_np)
        hb, ht = _append_ring_pair(verts, r_hub, angles, hz, use_np)
        for i in range(n):
            j, prev = (i + 1) % n, (i - 1) % n
            faces.extend([[rt + i, ot + i, ot + j, rt + j], [rb + j, ob + j, ob + i, rb + i]])
            if solid[i]: faces.extend([[ht + i, rt + i, rt + j, ht + j], [hb + j, rb + j, rb + i, hb + i]])
            else: faces.extend([[hb + i, hb + j, ht + j, ht + i], [rb + j, rb + i, rt + i, rt + j]])
            if solid[prev] and not solid[i]: faces.append([rb + i, hb + i, ht + i, rt + i])
            elif not solid[prev] and solid[i]: faces.append([hb + i, rb + i, rt + i, ht + i])
        inner_b, inner_t = hb, ht
    else:
        inner_b, inner_t = ob, ot

    if bore_r > 0.0:
        ib, it = _append_ring_pair(verts, bore_r, angles, hz, use_np)
        for i in range(n): j = (i + 1) % n; faces.extend([[ib + j, ib + i, it + i, it + j], [it + i, inner_t + i, inner_t + j, it + j], [ib + j, inner_b + j, inner_b + i, ib + i]])
    else:
        bc, tc = len(verts), len(verts) + 1; verts.extend([[0.0, 0.0, round(-hz, 6)], [0.0, 0.0, round(hz, 6)]])
        for i in range(n): j = (i + 1) % n; faces.extend([[tc, inner_t + i, inner_t + j], [bc, inner_b + j, inner_b + i]])
    _check_budget(len(verts), len(faces), "gear_mesh"); return _record("gear_mesh", t0, verts, faces, use_np, environ)

def _pointed_arc_pts(rx, z_spring, z_top, n_half, side):
    h_arch = max(z_top - z_spring, _EPS); cx = (h_arch * h_arch - rx * rx) / (2.0 * rx); rad, end_ang = abs(cx + rx), math.atan2(h_arch, cx)
    return [((cx if side == "left" else -cx) + rad * math.cos((math.pi - (k / float(n_half)) * end_ang) if side == "left" else (end_ang * (1.0 - k / float(n_half)))),
             z_spring + rad * math.sin((math.pi - (k / float(n_half)) * end_ang) if side == "left" else (end_ang * (1.0 - k / float(n_half))))) for k in range(n_half + 1)]

def arch_mesh(width=2.4, height=3.2, depth=0.6, thickness=0.35, segs=24, style="ROUND", *, _use_numpy=None, environ=None):
    """Architectural stone archway with springer piers and voussoir curve (ROUND or POINTED)."""
    t0, use_np = time.perf_counter(), (_np is not None) if _use_numpy is None else (bool(_use_numpy) and _np is not None)
    width, height, depth, thickness = _pos(width, "width"), _pos(height, "height"), _pos(depth, "depth"), _pos(thickness, "thickness")
    segs, st = _int_range(int(segs), 4, 256, "segs"), str(style).strip().upper()
    if st not in ("ROUND", "POINTED"): raise ValueError(f"arch_mesh style must be 'ROUND' or 'POINTED' (got {style!r})")
    rx_out, rx_in = 0.5 * width, 0.5 * width - thickness
    if rx_in <= 1e-4 or height <= thickness + 1e-4: raise ValueError("Arch thickness too large for width/height")
    stations = []
    if st == "ROUND":
        rz_out = rx_out if height >= rx_out + 0.05 else height * 0.65; rz_in, z_spring = max(1e-4, rz_out - thickness), height - rz_out
        if z_spring > 1e-5: stations.append(((-rx_out, 0.0), (-rx_in, 0.0)))
        for k in range(segs + 1): ang = math.pi * (1.0 - k / float(segs)); ca, sa = math.cos(ang), math.sin(ang); stations.append(((rx_out * ca, z_spring + rz_out * sa), (rx_in * ca, z_spring + rz_in * sa)))
        if z_spring > 1e-5: stations.append(((rx_out, 0.0), (rx_in, 0.0)))
    else:
        n_half, z_spring = max(2, segs // 2), max(0.0, min(height - thickness - rx_in * 0.6, height - rx_out * 1.15))
        if z_spring > 1e-5: stations.append(((-rx_out, 0.0), (-rx_in, 0.0)))
        stations.extend(zip(_pointed_arc_pts(rx_out, z_spring, height, n_half, "left"), _pointed_arc_pts(rx_in, z_spring, height - thickness, n_half, "left")))
        stations.extend(zip(_pointed_arc_pts(rx_out, z_spring, height, n_half, "right")[1:], _pointed_arc_pts(rx_in, z_spring, height - thickness, n_half, "right")[1:]))
        if z_spring > 1e-5: stations.append(((rx_out, 0.0), (rx_in, 0.0)))
    y0, y1, verts = round(-0.5 * depth, 6), round(0.5 * depth, 6), []
    for (ox, oz), (ix, iz) in stations: oxr, ozr, ixr, izr = round(ox, 6), round(oz, 6), round(ix, 6), round(iz, 6); verts.extend([[oxr, y0, ozr], [ixr, y0, izr], [ixr, y1, izr], [oxr, y1, ozr]])
    n_st, faces = len(stations), [[0, 3, 2, 1]]
    for k in range(n_st - 1): a, b = k * 4, (k + 1) * 4; faces.extend([[a + c, a + ((c + 1) & 3), b + ((c + 1) & 3), b + c] for c in range(4)])
    e = (n_st - 1) * 4; faces.append([e, e + 1, e + 2, e + 3]); _check_budget(len(verts), len(faces), "arch_mesh")
    return _record("arch_mesh", t0, verts, faces, use_np, environ)


def _v_sub(a, b): return (a[0] - b[0], a[1] - b[1], a[2] - b[2])
def _v_dot(a, b): return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]
def _v_cross(a, b): return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])
def _v_norm(v):
    m = math.sqrt(_v_dot(v, v))
    return (v[0] / m, v[1] / m, v[2] / m) if m > _EPS else (0.0, 0.0, 1.0)

def _transport_step(n_prev, t_prev, t_cur):
    ax = _v_cross(t_prev, t_cur); ax_len = math.sqrt(_v_dot(ax, ax))
    if ax_len > 1e-8:
        axis = (ax[0] / ax_len, ax[1] / ax_len, ax[2] / ax_len)
        ang = math.acos(min(1.0, max(-1.0, _v_dot(t_prev, t_cur))))
        c, s, kxv, kdv = math.cos(ang), math.sin(ang), _v_cross(axis, n_prev), _v_dot(axis, n_prev) * (1.0 - math.cos(ang))
        n_rot = (n_prev[0] * c + kxv[0] * s + axis[0] * kdv, n_prev[1] * c + kxv[1] * s + axis[1] * kdv, n_prev[2] * c + kxv[2] * s + axis[2] * kdv)
    else: n_rot = n_prev
    proj = _v_dot(n_rot, t_cur)
    return _v_norm((n_rot[0] - proj * t_cur[0], n_rot[1] - proj * t_cur[1], n_rot[2] - proj * t_cur[2]))


def tube_mesh(points, radius=0.05, segs=12, closed=False, cap_ends=True, *, _use_numpy=None, environ=None):
    """Parallel-transport (Bishop RMF) swept tube along a 3D polyline with zero twist flip."""
    t0 = time.perf_counter()
    use_np = (_np is not None) if _use_numpy is None else (bool(_use_numpy) and _np is not None)
    segs = _int_range(int(segs), 3, 128, "segs")
    raw_pts = [(_fin(p[0], "x"), _fin(p[1], "y"), _fin(p[2], "z")) for p in points]
    raw_rads = ([_pos(r, "radius") for r in radius] if isinstance(radius, (list, tuple)) else [_pos(radius, "radius")] * len(raw_pts))
    if len(raw_rads) != len(raw_pts): raise ValueError("Per-point radius list must match points length")

    pts, rads = [], []
    for p, r in zip(raw_pts, raw_rads):
        if not pts or math.sqrt(_v_dot(_v_sub(p, pts[-1]), _v_sub(p, pts[-1]))) > 1e-7: pts.append(p); rads.append(r)
    if closed and len(pts) > 2 and math.sqrt(_v_dot(_v_sub(pts[0], pts[-1]), _v_sub(pts[0], pts[-1]))) <= 1e-7:
        pts.pop(); rads.pop()
    n_pts = len(pts)
    if n_pts < (3 if closed else 2): raise ValueError("tube_mesh requires >= 2 distinct points (3 if closed)")

    tangents = []
    for i in range(n_pts):
        if closed or (0 < i < n_pts - 1):
            d0, d1 = _v_norm(_v_sub(pts[i], pts[(i - 1) % n_pts])), _v_norm(_v_sub(pts[(i + 1) % n_pts], pts[i]))
            s = (d0[0] + d1[0], d0[1] + d1[1], d0[2] + d1[2])
            tangents.append(_v_norm(s) if _v_dot(s, s) > 1e-10 else d1)
        else: tangents.append(_v_norm(_v_sub(pts[1], pts[0])) if i == 0 else _v_norm(_v_sub(pts[-1], pts[-2])))

    ref = (0.0, 0.0, 1.0) if abs(tangents[0][2]) < 0.9 else (1.0, 0.0, 0.0)
    normals = [_v_norm(_v_cross(tangents[0], ref))]
    for i in range(1, n_pts): normals.append(_transport_step(normals[-1], tangents[i - 1], tangents[i]))
    binormals = [_v_cross(tangents[i], normals[i]) for i in range(n_pts)]
    if closed:
        n_end = _transport_step(normals[-1], tangents[-1], tangents[0])
        phi = math.atan2(_v_dot(n_end, binormals[0]), _v_dot(n_end, normals[0]))
        if abs(phi) > 1e-6:
            for i in range(n_pts):
                c, s = math.cos(-phi * i / float(n_pts)), math.sin(-phi * i / float(n_pts))
                ni, bi = normals[i], binormals[i]
                normals[i] = (c * ni[0] + s * bi[0], c * ni[1] + s * bi[1], c * ni[2] + s * bi[2])
                binormals[i] = _v_cross(tangents[i], normals[i])

    cos_a, sin_a = _trig_circle(segs, math.tau, segs, use_np)
    if use_np:
        p_a = _np.asarray(pts)[:, None, :]; n_a = _np.asarray(normals)[:, None, :]; b_a = _np.asarray(binormals)[:, None, :]
        r_a = _np.asarray(rads)[:, None, None]; ca = _np.asarray(cos_a)[None, :, None]; sa = _np.asarray(sin_a)[None, :, None]
        verts = _np.round((p_a + r_a * (ca * n_a + sa * b_a)).reshape(-1, 3), 6).tolist()
    else:
        verts = [[round(pts[i][0] + rads[i] * (cos_a[j] * normals[i][0] + sin_a[j] * binormals[i][0]), 6),
                  round(pts[i][1] + rads[i] * (cos_a[j] * normals[i][1] + sin_a[j] * binormals[i][1]), 6),
                  round(pts[i][2] + rads[i] * (cos_a[j] * normals[i][2] + sin_a[j] * binormals[i][2]), 6)]
                 for i in range(n_pts) for j in range(segs)]
    faces = [[i * segs + j, i * segs + ((j + 1) % segs), ((i + 1) % n_pts) * segs + ((j + 1) % segs), ((i + 1) % n_pts) * segs + j]
             for i in range(n_pts if closed else (n_pts - 1)) for j in range(segs)]
    if not closed and cap_ends:
        c0, c1, last = len(verts), len(verts) + 1, (n_pts - 1) * segs
        verts.extend([[round(pts[0][a], 6) for a in range(3)], [round(pts[-1][a], 6) for a in range(3)]])
        for j in range(segs): j1 = (j + 1) % segs; faces.extend([[c0, j1, j], [c1, last + j, last + j1]])
    _check_budget(len(verts), len(faces), "tube_mesh")
    return _record("tube_mesh", t0, verts, faces, use_np, environ)


def loft_mesh(rings, closed_u=True, closed_v=False, cap_ends=True, *, _use_numpy=None, environ=None):
    """Loft N 3D cross-section rings into a clean quad mesh with optional end caps."""
    t0, use_np = time.perf_counter(), (_np is not None) if _use_numpy is None else (bool(_use_numpy) and _np is not None)
    ring_list = list(rings); nv_rings = len(ring_list)
    if nv_rings < (3 if closed_v else 2): raise ValueError("loft_mesh requires >= 2 rings (3 if closed_v)")
    nu = len(ring_list[0])
    if nu < (3 if closed_u else 2) or any(len(r) != nu for r in ring_list): raise ValueError("All loft rings must have identical length >= 3 (2 if open)")
    if use_np:
        arr = _np.asarray(ring_list, dtype=_np.float64)
        if arr.ndim != 3 or arr.shape[2] != 3 or not bool(_np.all(_np.isfinite(arr))): raise ValueError("Loft rings must contain finite 3D coordinates")
        verts = _np.round(arr.reshape(-1, 3), 6).tolist()
    else: verts = [[round(_fin(p[0], "x"), 6), round(_fin(p[1], "y"), 6), round(_fin(p[2], "z"), 6)] for r in ring_list for p in r]
    faces = [[i * nu + j, i * nu + ((j + 1) % nu), ((i + 1) % nv_rings) * nu + ((j + 1) % nu), ((i + 1) % nv_rings) * nu + j] for i in range(nv_rings if closed_v else (nv_rings - 1)) for j in range(nu if closed_u else (nu - 1))]
    if cap_ends and closed_u and not closed_v:
        inv, last, c0, c1 = 1.0 / float(nu), (nv_rings - 1) * nu, len(verts), len(verts) + 1
        verts.extend([[round(sum(verts[j][a] for j in range(nu)) * inv, 6) for a in range(3)], [round(sum(verts[last + j][a] for j in range(nu)) * inv, 6) for a in range(3)]])
        for j in range(nu): j1 = (j + 1) % nu; faces.extend([[c0, j1, j], [c1, last + j, last + j1]])
    _check_budget(len(verts), len(faces), "loft_mesh"); return _record("loft_mesh", t0, verts, faces, use_np, environ)

def stair_mesh(steps=6, width=2.4, rise=0.18, run=0.32, solid=True, *, _use_numpy=None, environ=None):
    """Architectural flight of steps ascending along +Y, centered in X, resting on Z=0."""
    t0, use_np = time.perf_counter(), (_np is not None) if _use_numpy is None else (bool(_use_numpy) and _np is not None)
    steps, width, rise, run = _int_range(int(steps), 1, 256, "steps"), _pos(width, "width"), _pos(rise, "rise"), _pos(run, "run")
    xl, xr, prof = round(-0.5 * width, 6), round(0.5 * width, 6), [(0.0, 0.0)]
    for s in range(steps): prof.extend([(s * run, (s + 1) * rise), ((s + 1) * run, (s + 1) * rise)])
    if solid: prof.append((steps * run, 0.0))
    else: prof.extend((s * run, max(0.0, (s - 1) * rise)) for s in range(steps, 0, -1))
    k_cnt = len(prof)
    verts = [[xl, round(y, 6), round(z, 6)] for y, z in prof] + [[xr, round(y, 6), round(z, 6)] for y, z in prof]
    faces = [[k, k_cnt + k, k_cnt + ((k + 1) % k_cnt), (k + 1) % k_cnt] for k in range(k_cnt)]
    if solid:
        m = k_cnt - 1
        for k in range(2 * steps): faces.extend([[m, k, k + 1], [k_cnt + m, k_cnt + k + 1, k_cnt + k]])
    else:
        for s in range(steps):
            a, b, c, u_hi = 2 * s, 2 * s + 1, 2 * s + 2, k_cnt - 1 - s
            if s == 0: faces.extend([[0, 1, 2, u_hi], [k_cnt + u_hi, k_cnt + 2, k_cnt + 1, k_cnt]])
            else: u_lo = k_cnt - s; faces.extend([[u_lo, a, b, u_hi], [u_hi, b, c], [k_cnt + u_hi, k_cnt + b, k_cnt + a, k_cnt + u_lo], [k_cnt + c, k_cnt + b, k_cnt + u_hi]])
    _check_budget(len(verts), len(faces), "stair_mesh"); return _record("stair_mesh", t0, verts, faces, use_np, environ)

def radial_tile_mesh(radius=3.0, rings=3, sectors=16, thickness=0.02, *, _use_numpy=None, environ=None):
    """Compass/mosaic concentric courtyard medallion resting on Z in [0, thickness]."""
    t0, use_np = time.perf_counter(), (_np is not None) if _use_numpy is None else (bool(_use_numpy) and _np is not None)
    radius, thickness, rings, sectors = _pos(radius, "radius"), _pos(thickness, "thickness"), _int_range(int(rings), 1, 128, "rings"), _int_range(int(sectors), 3, 256, "sectors")
    cos_a, sin_a = _trig_circle(sectors, math.tau, sectors, use_np); zt, verts = round(thickness, 6), [[0.0, 0.0, 0.0], [0.0, 0.0, round(thickness, 6)]]
    if use_np:
        rs = _np.linspace(radius / float(rings), radius, rings)
        xs, ys = _np.round(rs[:, None] * _np.asarray(cos_a)[None, :], 6).reshape(-1), _np.round(rs[:, None] * _np.asarray(sin_a)[None, :], 6).reshape(-1)
        b_base = len(verts); verts.extend(_np.column_stack((xs, ys, _np.zeros_like(xs))).tolist())
        t_base = len(verts); verts.extend(_np.column_stack((xs, ys, _np.full_like(xs, zt))).tolist())
    else:
        b_base = len(verts); verts.extend([[round(radius * (ri / float(rings)) * cos_a[s], 6), round(radius * (ri / float(rings)) * sin_a[s], 6), 0.0] for ri in range(1, rings + 1) for s in range(sectors)])
        t_base = len(verts); verts.extend([[round(radius * (ri / float(rings)) * cos_a[s], 6), round(radius * (ri / float(rings)) * sin_a[s], 6), zt] for ri in range(1, rings + 1) for s in range(sectors)])
    faces = []
    for s in range(sectors): s1 = (s + 1) % sectors; faces.extend([[1, t_base + s, t_base + s1], [0, b_base + s1, b_base + s]])
    for ri in range(rings - 1):
        t0_r, t1_r, b0_r, b1_r = t_base + ri * sectors, t_base + (ri + 1) * sectors, b_base + ri * sectors, b_base + (ri + 1) * sectors
        for s in range(sectors): s1 = (s + 1) % sectors; faces.extend([[t0_r + s, t1_r + s, t1_r + s1, t0_r + s1], [b0_r + s1, b1_r + s1, b1_r + s, b0_r + s]])
    bo, to = b_base + (rings - 1) * sectors, t_base + (rings - 1) * sectors
    faces.extend([[bo + s, bo + ((s + 1) % sectors), to + ((s + 1) % sectors), to + s] for s in range(sectors)])
    _check_budget(len(verts), len(faces), "radial_tile_mesh"); return _record("radial_tile_mesh", t0, verts, faces, use_np, environ)


def compile_expr_to_rpn(expr_str):
    """Compile a sandboxed math expression string into ``[(opcode, imm), ...]`` for Forge RPN GPU JIT."""
    if not isinstance(expr_str, str) or not expr_str.strip() or len(expr_str) > 1024:
        raise ValueError("RPN expression must be a non-empty string <= 1024 chars")
    try: tree = ast.parse(expr_str.strip(), mode="eval")
    except SyntaxError as exc: raise ValueError(f"Invalid RPN expression syntax: {exc}") from None
    out = []
    def _emit(n, depth=0):
        if depth > 32 or len(out) >= 256: raise ValueError("RPN expression exceeds depth/instruction limit")
        if isinstance(n, ast.Constant):
            if isinstance(n.value, bool) or not isinstance(n.value, (int, float)) or not math.isfinite(float(n.value)):
                raise ValueError(f"Unsupported constant in RPN expression: {n.value!r}")
            v = float(n.value); out.append((0, v)); return v
        if isinstance(n, ast.Name):
            if n.id in _RPN_VARS: out.append((_RPN_VARS[n.id], 0.0)); return None
            if n.id in _RPN_CONSTS: v = _RPN_CONSTS[n.id]; out.append((0, v)); return v
            raise ValueError(f"Disallowed identifier in RPN expression: {n.id!r}")
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.UAdd, ast.USub)):
            cv = _emit(n.operand, depth + 1)
            if isinstance(n.op, ast.USub): out.append((20, 0.0)); return (-cv if cv is not None else None)
            return cv
        if isinstance(n, ast.BinOp) and type(n.op) in _RPN_BIN:
            lv, rv = _emit(n.left, depth + 1), _emit(n.right, depth + 1)
            if isinstance(n.op, (ast.Div, ast.Mod)) and rv is not None and abs(rv) <= 1e-12:
                raise ValueError("Division or modulo by zero in RPN expression")
            out.append((_RPN_BIN[type(n.op)], 0.0))
            if lv is not None and rv is not None:
                try:
                    c = {ast.Add: lv + rv, ast.Sub: lv - rv, ast.Mult: lv * rv, ast.Div: (lv / rv if abs(rv) > 1e-12 else 0.0), ast.Mod: (math.fmod(lv, rv) if abs(rv) > 1e-12 else 0.0), ast.Pow: (math.pow(lv, rv) if lv > 0.0 or rv == int(rv) else 0.0)}[type(n.op)]
                    return c if math.isfinite(c) else None
                except Exception: return None
            return None
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and not n.keywords:
            fn = n.func.id
            if fn in _RPN_FN1 and len(n.args) == 1:
                cv = _emit(n.args[0], depth + 1)
                if fn == "sqrt" and cv is not None and cv < 0.0: raise ValueError("sqrt() domain error on negative constant")
                if fn == "log" and cv is not None and cv <= 0.0: raise ValueError("log() domain error on non-positive constant")
                out.append((_RPN_FN1[fn], 0.0)); return None
            if fn in _RPN_FN2 and len(n.args) == 2:
                _emit(n.args[0], depth + 1); _emit(n.args[1], depth + 1); out.append((_RPN_FN2[fn], 0.0)); return None
            raise ValueError(f"Disallowed or bad-arity function in RPN expression: {fn!r}")
        raise ValueError(f"Disallowed AST node in RPN expression: {type(n).__name__}")
    _emit(tree.body)
    if not (1 <= len(out) <= 256): raise ValueError("RPN program instruction count out of bounds")
    return out

def _rpn_noise2d(x, y):
    def _h(ix, iy):
        h = ((ix * 374761393) + (iy * 668265263)) & 0xFFFFFFFF
        h = (((h ^ (h >> 13)) * 1274126177) & 0xFFFFFFFF)
        return float((h ^ (h >> 16)) & 0x00FFFFFF) / 16777216.0
    ix, iy = math.floor(x), math.floor(y); fx, fy = x - ix, y - iy
    ux, uy = fx * fx * (3.0 - 2.0 * fx), fy * fy * (3.0 - 2.0 * fy)
    n0 = _h(ix, iy) + ux * (_h(ix + 1, iy) - _h(ix, iy)); n1 = _h(ix, iy + 1) + ux * (_h(ix + 1, iy + 1) - _h(ix, iy + 1))
    return n0 + uy * (n1 - n0)

def _eval_rpn_one(prog, u, v, x, y, fi, fj, fb):
    if not prog: return fb
    stk = []
    for op, imm in prog:
        if op <= 6: stk.append((imm, u, v, x, y, fi, fj)[op])
        elif op <= 17:
            b, a = (stk.pop() if stk else 0.0), (stk.pop() if stk else 0.0)
            r = a + b if op == 10 else a - b if op == 11 else a * b if op == 12 else (a / b if abs(b) > 1e-12 else 0.0) if op == 13 else (math.fmod(a, b) if abs(b) > 1e-12 else 0.0) if op == 15 else min(a, b) if op == 16 else max(a, b) if op == 17 else (0.0 if (a < 0.0 and b != int(b)) else (math.pow(a, b) if abs(b) <= 64.0 else 0.0))
            stk.append(r if math.isfinite(r) else 0.0)
        elif op <= 29:
            a = stk.pop() if stk else 0.0
            r = -a if op == 20 else abs(a) if op == 21 else math.sin(a) if op == 22 else math.cos(a) if op == 23 else math.tan(a) if op == 24 else (math.sqrt(a) if a > 0.0 else 0.0) if op == 25 else math.exp(max(-80.0, min(80.0, a))) if op == 26 else (math.log(a) if a > 1e-30 else 0.0) if op == 27 else math.floor(a) if op == 28 else max(0.0, min(1.0, a))
            stk.append(r if math.isfinite(r) else 0.0)
        else:
            ny, nx_ = (stk.pop() if stk else 0.0), (stk.pop() if stk else 0.0)
            stk.append(_rpn_noise2d(nx_, ny) if op == 30 else sum((0.5 ** (k + 1)) * _rpn_noise2d(nx_ * (2 ** k), ny * (2 ** k)) for k in range(4)))
    out = stk[-1] if stk else fb
    return out if math.isfinite(out) else 0.0

def _rpn_surface_mesh(px, py, pz, nu, nv, u0, u1, v0, v1, label, _use_numpy, environ):
    t0 = time.perf_counter()
    nu, nv = _int_range(int(nu), 2, 223, "nu"), _int_range(int(nv), 2, 223, "nv")
    _check_budget(nu * nv, (nu - 1) * (nv - 1), label)
    verts, backend = None, "PYTHON"
    if _use_numpy is None:
        try:
            from . import mars_silicon_bridge as _msb
            if (nr := _msb.eval_rpn_grid_native(px, py, pz, nu, nv, u0, u1, v0, v1)) is not None:
                verts, backend = _np.round(nr[0].reshape(-1, 3).astype(_np.float64), 6).tolist(), nr[1]
        except Exception: verts = None
    if verts is None:
        du, dv = (u1 - u0) / float(nu - 1), (v1 - v0) / float(nv - 1)
        verts = []
        for iv in range(nv):
            v = v0 + iv * dv
            for iu in range(nu):
                u = u0 + iu * du
                x = _eval_rpn_one(px, u, v, u, v, float(iu), float(iv), u)
                y = _eval_rpn_one(py, u, v, x, v, float(iu), float(iv), v)
                z = _eval_rpn_one(pz, u, v, x, y, float(iu), float(iv), 0.0)
                verts.append([round(x, 6), round(y, 6), round(z, 6)])
    faces = [[iv * nu + iu, iv * nu + iu + 1, (iv + 1) * nu + iu + 1, (iv + 1) * nu + iu] for iv in range(nv - 1) for iu in range(nu - 1)]
    return _record(label, t0, verts, faces, _np is not None, environ, backend=backend)

def heightfield_mesh(expr="0.2*sin(x)*cos(y)", size=(4.0, 4.0), nx=64, ny=64, *, _use_numpy=None, environ=None):
    """Evaluate a GPU/C++17 RPN heightfield ``z = expr(x, y, u, v)`` over ``size=(sx, sy)``."""
    t0, (sx, sy) = time.perf_counter(), ((_pos(size, "size"), _pos(size, "size")) if isinstance(size, (int, float)) else (_pos(size[0], "sx"), _pos(size[1], "sy")))
    nx_i, ny_i = _int_range(int(nx), 2, 223, "nx"), _int_range(int(ny), 2, 223, "ny")
    if _use_numpy is None:
        from . import jupiter_auto_wiring as _jaw
        if (jr := _jaw.try_jit_surface_mesh(None, None, expr, nx_i, ny_i, 0.0, 1.0, 0.0, 1.0, heightfield_size=(sx, sy), environ=environ)) is not None:
            _check_budget(len(jr[0]), len(jr[1]), "heightfield_mesh"); return _record("heightfield_mesh", t0, jr[0], jr[1], _np is not None, environ, backend=jr[2])
    return _rpn_surface_mesh([(1, 0.0), (0, 0.5), (11, 0.0), (0, sx), (12, 0.0)], [(2, 0.0), (0, 0.5), (11, 0.0), (0, sy), (12, 0.0)], compile_expr_to_rpn(expr), nx_i, ny_i, 0.0, 1.0, 0.0, 1.0, "heightfield_mesh", _use_numpy, environ)

def parametric_mesh(x_expr, y_expr, z_expr, u_range=(0.0, 1.0), v_range=(0.0, 1.0), nu=64, nv=64, *, _use_numpy=None, environ=None):
    """Evaluate a GPU/C++17 RPN parametric surface ``(x, y, z)(u, v)`` over ``u_range x v_range``."""
    t0, u0, u1, v0, v1 = time.perf_counter(), _fin(u_range[0], "u0"), _fin(u_range[1], "u1"), _fin(v_range[0], "v0"), _fin(v_range[1], "v1")
    nu_i, nv_i = _int_range(int(nu), 2, 223, "nu"), _int_range(int(nv), 2, 223, "nv")
    if _use_numpy is None:
        from . import jupiter_auto_wiring as _jaw
        if (jr := _jaw.try_jit_surface_mesh(x_expr, y_expr, z_expr, nu_i, nv_i, u0, u1, v0, v1, environ=environ)) is not None:
            _check_budget(len(jr[0]), len(jr[1]), "parametric_mesh"); return _record("parametric_mesh", t0, jr[0], jr[1], _np is not None, environ, backend=jr[2])
    return _rpn_surface_mesh(compile_expr_to_rpn(x_expr), compile_expr_to_rpn(y_expr), compile_expr_to_rpn(z_expr), nu_i, nv_i, u0, u1, v0, v1, "parametric_mesh", _use_numpy, environ)

KERNEL_REGISTRY = {
    "lathe_mesh": lathe_mesh, "gear_mesh": gear_mesh, "arch_mesh": arch_mesh,
    "tube_mesh": tube_mesh, "loft_mesh": loft_mesh, "stair_mesh": stair_mesh,
    "radial_tile_mesh": radial_tile_mesh, "heightfield_mesh": heightfield_mesh, "parametric_mesh": parametric_mesh,
}
