# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""JUPITER-09 (WORLD-MODEL-TO-APVM): Multi-view RGB-D & point-cloud -> APVM-Lite compiler (NO_NUMPY_OK).

Cross-platform (macOS, Windows, Linux) pure-Python + optional NumPy + native Silicon bridge
(zero top-level ``bpy``):
* ``lift_rgbd_views_to_pointcloud``: unprojects 1..N calibrated RGB-D frames (VGGT / DUSt3R / Genie
  rollout schema) into a fused metric-scale 3D world point cloud with per-point RGB colors.
* ``load_pointcloud_ply_xyz``: zero-dependency reader for ``.xyz`` and ASCII ``.ply`` captures.
* ``segment_world_pointcloud``: calls ``jupiter_silicon_bridge.pointcloud_segment_native`` with an
  exact pure-Python RANSAC ground-plane + 3D spatial-hash DBSCAN clustering fallback.
* ``compile_world_to_apvm``: fits clusters via ``mars_silicon_bridge.ransac_fit_native`` (with
  CAD-Recode PCA/OBB/sphere/cylinder/cone/torus fallback), extracts per-cluster albedo colors,
  emits editable ``APVM-Lite`` source, and compiles via ``apvm_lite.compile_script_to_program``.
"""

import json, math, os, random, time

from . import apvm_lite, jupiter_silicon_bridge, mars_inverse_apvm as _inv, mars_silicon_bridge, perf_flags

_PRIM_BIAS = {"sphere": 0.0, "box": 1e-4, "cyl": 2e-4, "torus": 3e-4, "cone": 4e-4}
_PRIM_LABELS = {"box": "Box", "sphere": "Sphere", "cyl": "Cylinder", "cone": "Cone", "torus": "Torus"}


class WorldToApvmError(ValueError):
    """Raised when JUPITER-09 world-model lifting, segmentation, or APVM compilation fails."""


class WorldToApvmDisabledError(WorldToApvmError):
    """Raised when JUPITER-09 WORLD-MODEL-TO-APVM is disabled via ``ANGELO_JUPITER_WORLD_APVM=0``."""


def _require_enabled(environ=None):
    if not perf_flags.jupiter_world_apvm(environ):
        raise WorldToApvmDisabledError("JUPITER-09 WORLD-MODEL-TO-APVM is disabled via ANGELO_JUPITER_WORLD_APVM=0")


def _try_numpy():
    try:
        import numpy as np
        return np
    except ImportError:
        return None


def _norm_rgb(c):
    r, g, b = float(c[0]), float(c[1]), float(c[2])
    if max(r, g, b) > 1.001:
        r, g, b = r / 255.0, g / 255.0, b / 255.0
    return (max(0.0, min(1.0, r)), max(0.0, min(1.0, g)), max(0.0, min(1.0, b)))


def _camera_basis(cam_pos, cam_look_at, cam_up=(0.0, 0.0, 1.0)):
    fwd = _inv._unit(_inv._sub(cam_look_at, cam_pos))
    up0 = _inv._unit(cam_up)
    if abs(_inv._dot(fwd, up0)) > 0.999:
        up0 = (0.0, 1.0, 0.0)
    right = _inv._unit(_inv._cross(fwd, up0))
    return right, _inv._unit(_inv._cross(right, fwd)), fwd


def _intrinsics(view, w, h, fov_deg):
    fx = float(view.get("fx") or ((0.5 * w) / math.tan(math.radians(fov_deg) * 0.5)))
    fy = float(view.get("fy") or fx)
    cx = float(view["cx"]) if view.get("cx") is not None else (w - 1) * 0.5
    cy = float(view["cy"]) if view.get("cy") is not None else (h - 1) * 0.5
    return fx, fy, cx, cy


def lift_rgbd_views_to_pointcloud(views, *, min_depth=1e-3, max_depth=100.0, stride=1, environ=None):
    """Unproject 1..N calibrated RGB-D frames into a fused metric world point cloud + RGB colors."""
    _require_enabled(environ)
    t0 = time.perf_counter()
    if not isinstance(views, (list, tuple)) or not views:
        raise WorldToApvmError("views must be a non-empty list of RGB-D frame dicts")
    st, pts_out, cols_out, any_rgb, np = max(1, int(stride)), [], [], False, _try_numpy()
    for vi, view in enumerate(views):
        if not isinstance(view, dict) or "depth" not in view:
            raise WorldToApvmError(f"views[{vi}] must be a dict containing 'depth'")
        depth, rgb = view["depth"], view.get("rgb")
        has_rgb = rgb is not None; any_rgb = any_rgb or has_rgb
        cam_pos = tuple(float(x) for x in view.get("cam_pos", (0.0, -4.0, 2.0)))
        cam_look = tuple(float(x) for x in view.get("cam_look_at", (0.0, 0.0, 0.0)))
        fov_deg = float(view.get("fov_deg", 60.0))
        if not (1.0 <= fov_deg <= 175.0):
            raise WorldToApvmError(f"views[{vi}].fov_deg out of bounds: {fov_deg}")
        right, up, fwd = _camera_basis(cam_pos, cam_look, tuple(float(x) for x in view.get("cam_up", (0.0, 0.0, 1.0))))
        if np is not None:
            d_arr = np.asarray(depth, dtype=np.float64)
            if d_arr.ndim != 2 or d_arr.shape[0] == 0 or d_arr.shape[1] == 0:
                raise WorldToApvmError(f"views[{vi}].depth must be a non-empty 2D grid")
            h, w = d_arr.shape
            fx, fy, cx, cy = _intrinsics(view, w, h, fov_deg)
            ug, vg = np.meshgrid(np.arange(0, w, st, dtype=np.float64), np.arange(0, h, st, dtype=np.float64))
            ds = d_arr[::st, ::st]
            valid = np.isfinite(ds) & (ds > min_depth) & (ds < max_depth)
            if np.any(valid):
                dv = ds[valid]
                world = np.asarray(cam_pos)[None, :] + (((ug[valid] - cx) / fx) * dv)[:, None] * np.asarray(right)[None, :] + (((cy - vg[valid]) / fy) * dv)[:, None] * np.asarray(up)[None, :] + dv[:, None] * np.asarray(fwd)[None, :]
                pts_out.extend(tuple(float(c) for c in row) for row in world.tolist())
                if has_rgb:
                    c_arr = np.asarray(rgb, dtype=np.float64)[::st, ::st, :3]
                    if c_arr.size and float(np.max(c_arr)) > 1.001:
                        c_arr = c_arr / 255.0
                    cols_out.extend(tuple(float(c) for c in row) for row in np.clip(c_arr[valid], 0.0, 1.0).tolist())
                elif any_rgb:
                    cols_out.extend([(0.72, 0.72, 0.72)] * int(world.shape[0]))
        else:
            h, w = len(depth), (len(depth[0]) if depth else 0)
            if h == 0 or w == 0:
                raise WorldToApvmError(f"views[{vi}].depth must be a non-empty 2D grid")
            fx, fy, cx, cy = _intrinsics(view, w, h, fov_deg)
            for v in range(0, h, st):
                d_row, c_row, yn = depth[v], (rgb[v] if has_rgb else None), (cy - v) / fy
                for u in range(0, w, st):
                    d = float(d_row[u])
                    if not math.isfinite(d) or d <= min_depth or d >= max_depth:
                        continue
                    xn = (u - cx) / fx
                    pts_out.append((cam_pos[0] + (xn * right[0] + yn * up[0] + fwd[0]) * d, cam_pos[1] + (xn * right[1] + yn * up[1] + fwd[1]) * d, cam_pos[2] + (xn * right[2] + yn * up[2] + fwd[2]) * d))
                    if has_rgb: cols_out.append(_norm_rgb(c_row[u]))
                    elif any_rgb: cols_out.append((0.72, 0.72, 0.72))
    bounds = (tuple(min(p[a] for p in pts_out) for a in range(3)), tuple(max(p[a] for p in pts_out) for a in range(3))) if pts_out else None
    perf_flags.record_since("jupiter_world_lift_rgbd", t0, tool="jupiter_world_apvm", extra={"views": len(views), "points": len(pts_out)}, environ=environ)
    return {"points": pts_out, "colors": cols_out if (any_rgb and len(cols_out) == len(pts_out)) else None, "num_points": len(pts_out), "num_views": len(views), "bounds": bounds}


def _check_safe_path(path):
    raw = os.fspath(path)
    if not isinstance(raw, str) or not raw.strip() or any(ch in raw for ch in ("\x00", "\r", "\n")):
        raise WorldToApvmError(f"Unsafe point-cloud path: {raw!r}")
    if ".." in raw.replace("\\", "/").split("/"):
        raise WorldToApvmError(f"Path traversal disallowed: {raw!r}")
    return raw


def _fin_f(val, label="coord"):
    try: f = float(val)
    except (TypeError, ValueError) as exc: raise WorldToApvmError(f"Invalid numeric {label}: {val!r}") from exc
    if not math.isfinite(f): raise WorldToApvmError(f"Non-finite {label}: {val!r}")
    return f


def load_pointcloud_ply_xyz(path, *, max_points=2000000, environ=None):
    """Zero-dependency reader for ``.xyz`` and ASCII ``.ply`` point clouds."""
    _require_enabled(environ)
    safe = _check_safe_path(path)
    try:
        with open(safe, "r", encoding="utf-8", errors="replace") as fh:
            first = fh.readline()
            if not first: raise WorldToApvmError(f"Empty point-cloud file: {safe}")
            return _parse_ascii_ply(fh, max_points=int(max_points)) if first.strip().lower() == "ply" else _parse_xyz(first, fh, max_points=int(max_points))
    except OSError as exc:
        raise WorldToApvmError(f"Cannot read point-cloud file {safe}: {exc}") from exc


def _parse_xyz(first_line, fh, *, max_points=2000000):
    pts, cols, has_rgb = [], [], False
    for raw in (first_line, *fh):
        s = raw.strip()
        if not s or s.startswith("#"): continue
        parts = s.replace(",", " ").split()
        if len(parts) < 3: raise WorldToApvmError(f"Malformed XYZ row: {s!r}")
        if len(pts) >= max_points: raise WorldToApvmError(f"Point cloud exceeds max_points={max_points}")
        pts.append((_fin_f(parts[0]), _fin_f(parts[1]), _fin_f(parts[2])))
        if len(parts) >= 6: has_rgb = True; cols.append(_norm_rgb((_fin_f(parts[3], "rgb"), _fin_f(parts[4], "rgb"), _fin_f(parts[5], "rgb"))))
        elif has_rgb: cols.append((0.72, 0.72, 0.72))
    if not pts: raise WorldToApvmError("XYZ file contains no points")
    return {"points": pts, "colors": cols if (has_rgb and len(cols) == len(pts)) else None, "num_points": len(pts), "format": "xyz"}


def _parse_ascii_ply(fh, *, max_points=2000000):
    n_verts, in_v, props, seen_end = -1, False, [], False
    for raw in fh:
        toks = raw.strip().split()
        if not toks: continue
        if toks[0] == "format":
            if len(toks) < 2 or toks[1] != "ascii": raise WorldToApvmError(f"Only ASCII PLY supported (got {toks[1:]!r})")
        elif toks[0] == "element":
            if len(toks) < 3: raise WorldToApvmError(f"Malformed PLY element header: {raw.strip()!r}")
            in_v = toks[1] == "vertex"
            if in_v:
                try: n_verts = int(toks[2])
                except ValueError as exc: raise WorldToApvmError(f"Invalid PLY vertex count: {toks[2]!r}") from exc
                if not (0 < n_verts <= max_points): raise WorldToApvmError(f"PLY vertex count out of bounds: {n_verts}")
        elif toks[0] == "property" and in_v:
            if len(toks) < 3: raise WorldToApvmError(f"Malformed PLY property line: {raw.strip()!r}")
            props.append(toks[-1])
        elif toks[0] == "end_header": seen_end = True; break
    if not seen_end or n_verts <= 0: raise WorldToApvmError("Incomplete or empty ASCII PLY header")
    im = {name: i for i, name in enumerate(props)}
    if not all(k in im for k in ("x", "y", "z")): raise WorldToApvmError("ASCII PLY missing x/y/z vertex properties")
    ck = ("red", "green", "blue") if all(k in im for k in ("red", "green", "blue")) else (("r", "g", "b") if all(k in im for k in ("r", "g", "b")) else None)
    need_cols = max([im["x"], im["y"], im["z"]] + ([im[c] for c in ck] if ck else [])) + 1
    pts, cols = [], []
    for raw in fh:
        if len(pts) >= n_verts: break
        toks = raw.strip().split()
        if not toks: continue
        if len(toks) < need_cols: raise WorldToApvmError(f"Truncated PLY row (expected >= {need_cols} fields)")
        pts.append((_fin_f(toks[im["x"]]), _fin_f(toks[im["y"]]), _fin_f(toks[im["z"]])))
        if ck is not None: cols.append(_norm_rgb((_fin_f(toks[im[ck[0]]], "rgb"), _fin_f(toks[im[ck[1]]], "rgb"), _fin_f(toks[im[ck[2]]], "rgb"))))
    if len(pts) != n_verts: raise WorldToApvmError(f"Truncated ASCII PLY: expected {n_verts} vertices, got {len(pts)}")
    return {"points": pts, "colors": cols if ck is not None else None, "num_points": len(pts), "format": "ply"}


def _refine_plane(pts):
    n = len(pts)
    if n < 3: return (0.0, 0.0, 1.0, 0.0)
    cx, cy, cz = sum(p[0] for p in pts) / n, sum(p[1] for p in pts) / n, sum(p[2] for p in pts) / n
    cov = [[0.0] * 3 for _ in range(3)]
    for x, y, z in pts:
        dx, dy, dz = x - cx, y - cy, z - cz
        cov[0][0] += dx * dx; cov[0][1] += dx * dy; cov[0][2] += dx * dz
        cov[1][1] += dy * dy; cov[1][2] += dy * dz; cov[2][2] += dz * dz
    cov[1][0], cov[2][0], cov[2][1] = cov[0][1], cov[0][2], cov[1][2]
    _e0, _e1, normal = _inv._jacobi_sym3(cov)
    if normal[2] < 0.0: normal = (-normal[0], -normal[1], -normal[2])
    return (normal[0], normal[1], normal[2], -(normal[0] * cx + normal[1] * cy + normal[2] * cz))


def _segment_python(pts, plane_dist_tol, cluster_eps, min_cluster_pts, seed):
    n = len(pts)
    labels = [-1] * n
    if n < 3: return 0, labels, (0.0, 0.0, 1.0, 0.0)
    rng, sample = random.Random(int(seed)), pts[::max(1, n // 450)]
    zs = sorted(p[2] for p in sample)
    z_low = zs[min(len(zs) - 1, max(0, int(0.05 * len(zs))))]
    cands, ns = [(0.0, 0.0, 1.0, -z_low)], len(sample)
    for _ in range(96):
        i0, i1, i2 = rng.randrange(ns), rng.randrange(ns), rng.randrange(ns)
        if i0 == i1 or i1 == i2 or i0 == i2: continue
        p0, p1, p2 = sample[i0], sample[i1], sample[i2]
        cr = _inv._cross(_inv._sub(p1, p0), _inv._sub(p2, p0))
        ln = _inv._norm(cr)
        if ln < 1e-7: continue
        nx, ny, nz = cr[0] / ln, cr[1] / ln, cr[2] / ln
        if nz < 0.0: nx, ny, nz = -nx, -ny, -nz
        cands.append((nx, ny, nz, -(nx * p0[0] + ny * p0[1] + nz * p0[2])))
    best_plane, best_score = (0.0, 0.0, 1.0, -z_low), -1.0
    for a, b, c, d in cands:
        sc = sum(1 for x, y, z in sample if abs(a * x + b * y + c * z + d) <= plane_dist_tol) * (1.35 if abs(c) >= 0.75 else 0.7)
        if sc > best_score: best_score, best_plane = sc, (a, b, c, d)
    a, b, c, d = best_plane
    g_idxs = [i for i, (x, y, z) in enumerate(pts) if abs(a * x + b * y + c * z + d) <= plane_dist_tol]
    if len(g_idxs) >= max(min_cluster_pts, 12) and abs(c) >= 0.75:
        a, b, c, d = _refine_plane([pts[i] for i in g_idxs]); best_plane = (a, b, c, d)
        if abs(c) >= 0.75:
            for i, (x, y, z) in enumerate(pts):
                if abs(a * x + b * y + c * z + d) <= plane_dist_tol: labels[i] = -2
    eps = max(1e-4, float(cluster_eps))
    inv_eps, eps2, grid, non_g = 1.0 / eps, eps * eps, {}, [i for i in range(n) if labels[i] != -2]
    for i in non_g:
        x, y, z = pts[i]
        grid.setdefault((math.floor(x * inv_eps), math.floor(y * inv_eps), math.floor(z * inv_eps)), []).append(i)
    visited, raw_clusters = set(), []
    for seed_i in non_g:
        if seed_i in visited: continue
        comp, stack = [], [seed_i]; visited.add(seed_i)
        while stack:
            ci = stack.pop(); comp.append(ci)
            x, y, z = pts[ci]
            gx, gy, gz = math.floor(x * inv_eps), math.floor(y * inv_eps), math.floor(z * inv_eps)
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for dz in (-1, 0, 1):
                        for ni in grid.get((gx + dx, gy + dy, gz + dz), ()):
                            if ni not in visited and (pts[ni][0] - x) ** 2 + (pts[ni][1] - y) ** 2 + (pts[ni][2] - z) ** 2 <= eps2:
                                visited.add(ni); stack.append(ni)
        if len(comp) >= min_cluster_pts: raw_clusters.append(comp)
    raw_clusters.sort(key=lambda c: (-len(c), sum(pts[i][0] for i in c) / len(c), sum(pts[i][1] for i in c) / len(c)))
    for cid, comp in enumerate(raw_clusters):
        for i in comp: labels[i] = cid
    return len(raw_clusters), labels, best_plane


def segment_world_pointcloud(points_xyz, *, colors_rgb=None, plane_dist_tol=0.05, cluster_eps=0.35, min_cluster_pts=12, seed=42, environ=None):
    """Segment ground plane + sorted object clusters + per-cluster dominant albedo color."""
    _require_enabled(environ)
    t0, pts = time.perf_counter(), [tuple(float(c) for c in p) for p in points_xyz]
    if not pts: raise WorldToApvmError("points_xyz must be non-empty")
    cols = [_norm_rgb(c) for c in colors_rgb] if colors_rgb is not None else None
    if cols is not None and len(cols) != len(pts): raise WorldToApvmError(f"colors_rgb length ({len(cols)}) != points_xyz ({len(pts)})")
    native = jupiter_silicon_bridge.pointcloud_segment_native(pts, plane_dist_tol=plane_dist_tol, cluster_eps=cluster_eps, min_cluster_pts=min_cluster_pts, seed=seed)
    if native is not None:
        lbl_seq = native["labels"].tolist() if hasattr(native["labels"], "tolist") else native["labels"]
        raw_labels, plane, backend = [int(x) for x in lbl_seq], tuple(float(x) for x in native["ground_plane"]), "NATIVE_SEGMENT"
    else:
        _k, raw_labels, plane = _segment_python(pts, float(plane_dist_tol), float(cluster_eps), int(min_cluster_pts), int(seed))
        backend = "PYTHON_SEGMENT"
    by_cid, g_idxs, noise_cnt = {}, [], 0
    for i, lbl in enumerate(raw_labels):
        if lbl == -2: g_idxs.append(i)
        elif lbl < 0: noise_cnt += 1
        else: by_cid.setdefault(lbl, []).append(i)
    ordered = sorted(by_cid.values(), key=lambda idxs: (-len(idxs), sum(pts[i][0] for i in idxs) / len(idxs), sum(pts[i][1] for i in idxs) / len(idxs)))
    labels, clusters = list(raw_labels), []
    for cid, idxs in enumerate(ordered):
        for i in idxs: labels[i] = cid
        c_pts = [pts[i] for i in idxs]
        cen = tuple(round(sum(p[a] for p in c_pts) / len(c_pts), 5) for a in range(3))
        bnds = (tuple(min(p[a] for p in c_pts) for a in range(3)), tuple(max(p[a] for p in c_pts) for a in range(3)))
        dom = [round(sum(cols[i][a] for i in idxs) / len(idxs), 4) for a in range(3)] if cols is not None else [0.72, 0.72, 0.72]
        clusters.append({"cluster_id": cid, "points": c_pts, "num_points": len(c_pts), "centroid": cen, "bounds": bnds, "dominant_color": dom})
    g_pts = [pts[i] for i in g_idxs]
    g_bnds = (tuple(min(p[a] for p in g_pts) for a in range(3)), tuple(max(p[a] for p in g_pts) for a in range(3))) if g_pts else None
    g_col = [round(sum(cols[i][a] for i in g_idxs) / len(g_idxs), 4) for a in range(3)] if (cols is not None and g_idxs) else [0.55, 0.55, 0.55]
    perf_flags.record_since("jupiter_world_segment", t0, tool="jupiter_world_apvm", extra={"points": len(pts), "clusters": len(clusters), "ground": len(g_idxs), "backend": backend}, environ=environ)
    return {"ground_plane": tuple(round(x, 6) for x in plane), "ground_count": len(g_idxs), "ground_color": g_col, "ground_bounds": g_bnds, "noise_count": noise_cnt, "num_clusters": len(clusters), "labels": labels, "clusters": clusters, "backend": backend}


def _try_native_cluster_fit(c_pts, tolerance):
    fn = getattr(mars_silicon_bridge, "ransac_fit_primitive_native", None) or getattr(mars_silicon_bridge, "ransac_fit_native", None)
    if fn is None: return None
    try:
        nf = fn(c_pts, tolerance=tolerance)
        if not isinstance(nf, dict) or nf.get("primitive") in (None, "MESH_FALLBACK") or float(nf["rms_error"]) > tolerance * 1.25:
            return None
        pt, ctr, ax, dims, err = nf["primitive"], [round(float(x), 5) for x in nf["center"]], nf["axis"], nf["dims"], float(nf["rms_error"])
        if pt == "SPHERE":
            rad = sum(_inv._norm(_inv._sub(p, ctr)) for p in c_pts) / len(c_pts)
            return {"primitive": "sphere", "params": {"r": round(rad, 5)}, "at": ctr, "rot": [0.0, 0.0, 0.0], "error": err, "_fit_backend": "NATIVE_RANSAC"}
        if pt == "BOX":
            return {"primitive": "box", "params": {"size": [round(max(float(d), 1e-4), 5) for d in dims]}, "at": ctr, "rot": [0.0, 0.0, 0.0], "error": err, "_fit_backend": "NATIVE_RANSAC"}
        ex, ey, ez = _inv._frame_from_z(ax)
        zs = [_inv._dot(_inv._sub(p, ctr), ez) for p in c_pts]
        h, rot = max(max(zs) - min(zs), 1e-4), _inv._frame_to_euler_xyz((ex, ey, ez))
        if pt == "CYLINDER": return {"primitive": "cyl", "params": {"r": round(max(float(nf["major_r"]), 1e-4), 5), "h": round(h, 5)}, "at": ctr, "rot": rot, "error": err, "_fit_backend": "NATIVE_RANSAC"}
        if pt == "CONE": return {"primitive": "cone", "params": {"r1": round(max(float(nf["r_bottom"]), 1e-4), 5), "r2": round(max(float(nf["r_top"]), 0.0), 5), "h": round(h, 5)}, "at": ctr, "rot": rot, "error": err, "_fit_backend": "NATIVE_RANSAC"}
        if pt == "TORUS": return {"primitive": "torus", "params": {"major": round(max(float(nf["major_r"]), 1e-4), 5), "minor": round(max(float(nf["minor_r"]), 1e-4), 5)}, "at": ctr, "rot": rot, "error": err, "_fit_backend": "NATIVE_RANSAC"}
    except Exception:
        return None
    return None


def _fit_cluster_primitive(c_pts, tolerance):
    if (native_fit := _try_native_cluster_fit(c_pts, tolerance)) is not None:
        return native_fit
    sub_pts = c_pts[::max(1, len(c_pts) // 512)][:512] if len(c_pts) > 512 else c_pts
    uniq, surf, weighted, normals, scale = _inv._prepare_samples(sub_pts, ())
    frames, axes = _inv._candidate_frames_and_axes(uniq, weighted, normals)
    b_fit, s_fit = _inv._fit_box(uniq, surf, frames, scale), _inv._fit_sphere(uniq, surf, scale)
    if s_fit is not None and s_fit["params"]["r"] > scale * 2.5: s_fit = None
    cy_fit, co_fit = _inv._fit_cyl_and_cone(uniq, surf, axes, scale)
    t_fit = _inv._fit_torus(uniq, surf, axes, scale)
    cands = [c for c in (b_fit, s_fit, cy_fit, co_fit, t_fit) if c is not None and c["error"] <= tolerance]
    if cands:
        best = min(cands, key=lambda c: c["error"] + _PRIM_BIAS.get(c["primitive"], 0.0))
    elif b_fit is not None:
        best = b_fit
    else:
        bmin, bmax = [min(p[a] for p in c_pts) for a in range(3)], [max(p[a] for p in c_pts) for a in range(3)]
        best = {"primitive": "box", "params": {"size": [round(max(bmax[a] - bmin[a], 0.05), 5) for a in range(3)]}, "at": [round(0.5 * (bmin[a] + bmax[a]), 5) for a in range(3)], "rot": [0.0, 0.0, 0.0], "error": 0.0}
    best.pop("surf_error", None); best["_fit_backend"] = "PYTHON_PCA"
    return best


def _snap_to_ground(fit, z_ground, snap_tol):
    p, pr, at = fit["primitive"], fit["params"], list(fit["at"])
    if p == "box" and _inv._is_zero(fit["rot"], tol=0.15):
        sx, sy, sz = pr["size"]
        if 0.0 < ((at[2] - 0.5 * sz) - z_ground) <= snap_tol:
            nsz = max((at[2] + 0.5 * sz) - z_ground, 1e-4)
            pr["size"], at[2] = [sx, sy, round(nsz, 5)], round(z_ground + 0.5 * nsz, 5)
    elif p in ("cyl", "cone") and _inv._is_zero(fit["rot"], tol=0.15):
        h = pr["h"]
        if 0.0 < ((at[2] - 0.5 * h) - z_ground) <= snap_tol:
            nh = max((at[2] + 0.5 * h) - z_ground, 1e-4)
            pr["h"], at[2] = round(nh, 5), round(z_ground + 0.5 * nh, 5)
    elif p == "sphere" and abs((at[2] - pr["r"]) - z_ground) <= snap_tol:
        at[2] = round(z_ground + pr["r"], 5)
    fit["at"] = at


def compile_world_to_apvm(points_xyz, *, colors_rgb=None, scene_name="WorldCapture", tolerance=0.08, plane_dist_tol=0.05, cluster_eps=0.35, min_cluster_pts=12, add_ground=True, seed=42, environ=None):
    """Segment a world-model point cloud and reverse-compile it into runnable APVM-Lite code."""
    _require_enabled(environ)
    t0 = time.perf_counter()
    seg = segment_world_pointcloud(points_xyz, colors_rgb=colors_rgb, plane_dist_tol=plane_dist_tol, cluster_eps=cluster_eps, min_cluster_pts=min_cluster_pts, seed=seed, environ=environ)
    a, b, c, d = seg["ground_plane"]
    has_ground = bool(add_ground and seg["ground_count"] >= max(min_cluster_pts, 12) and abs(c) >= 0.75)
    z_ground = (-d / c) if has_ground else None
    used_vars, lines = set(), [f"# Reverse-compiled by Angelo JUPITER-09 WORLD-MODEL-TO-APVM ({scene_name})"]
    if has_ground and seg["ground_bounds"] is not None:
        gmin, gmax = seg["ground_bounds"]
        gx, gy = max(gmax[0] - gmin[0], 1.0), max(gmax[1] - gmin[1], 1.0)
        gcx, gcy = 0.5 * (gmin[0] + gmax[0]), 0.5 * (gmin[1] + gmax[1])
        m_g = _inv._safe_var("m_ground", used_vars, prefix="m")
        lines.append(f'{m_g} = mat("Ground_Mat", color={_inv._fmt_vec((*seg["ground_color"], 1.0))}, rough=0.82, metal=0)')
        lines.append(f'ground = plane("Ground", size=({_inv._fmt_num(gx)}, {_inv._fmt_num(gy)}), at={_inv._fmt_vec((gcx, gcy, z_ground))}, mat={m_g})')
    fitted_objects, fit_backends = [], []
    for idx, cl in enumerate(seg["clusters"]):
        fit = _fit_cluster_primitive(cl["points"], float(tolerance))
        if has_ground: _snap_to_ground(fit, z_ground, max(float(plane_dist_tol) * 2.5, 0.08))
        obj_name = f"{_PRIM_LABELS.get(fit['primitive'], 'Object')}_{idx + 1}"
        fit["name"], fit["color"], fit["num_points"] = obj_name, list(cl["dominant_color"]), cl["num_points"]
        fit_backends.append(fit.pop("_fit_backend", "PYTHON_PCA"))
        mvar, ovar = _inv._safe_var(f"m_{obj_name}", used_vars, prefix="m"), _inv._safe_var(obj_name, used_vars, prefix="o")
        lines.append(f'{mvar} = mat({json.dumps(obj_name + "_Mat")}, color={_inv._fmt_vec((*cl["dominant_color"], 1.0))}, rough=0.45, metal=0.05)')
        lines.append(f"{ovar} = {_inv._emit_prim_call(fit, mvar)}")
        fitted_objects.append(fit)
    all_pts = [p for cl in seg["clusters"] for p in cl["points"]]
    if seg["ground_bounds"] is not None: all_pts.extend(seg["ground_bounds"])
    if not all_pts: all_pts = [tuple(float(x) for x in p) for p in points_xyz]
    bmin, bmax = [min(p[k] for p in all_pts) for k in range(3)], [max(p[k] for p in all_pts) for k in range(3)]
    sc, diag = [0.5 * (bmin[k] + bmax[k]) for k in range(3)], max(math.sqrt(sum((bmax[k] - bmin[k]) ** 2 for k in range(3))), 1.5)
    lines.append(f'cam = camera("CaptureCam", at={_inv._fmt_vec((sc[0] + diag * 0.85, sc[1] - diag * 1.05, sc[2] + diag * 0.55))}, look_at={_inv._fmt_vec(sc)}, lens=35)')
    apvm_source = "\n".join(lines) + "\n"
    program = apvm_lite.compile_script_to_program(apvm_source, environ=environ)
    operations = program.get("operations") if "operations" in program else [op for ch in program.get("programs", ()) for op in ch.get("operations", ())]
    mean_rms = sum(f["error"] for f in fitted_objects) / max(len(fitted_objects), 1)
    backend = f"{seg['backend']}+{'NATIVE_RANSAC' if 'NATIVE_RANSAC' in fit_backends else 'PYTHON_PCA'}"
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    perf_flags.record_since("jupiter_world_compile_apvm", t0, tool="jupiter_world_apvm", extra={"objects": len(fitted_objects), "ops": len(operations), "mean_rms": round(mean_rms, 5), "backend": backend}, environ=environ)
    return {"scene_name": str(scene_name), "num_objects": len(fitted_objects), "ground_plane": seg["ground_plane"], "has_ground": has_ground, "objects": fitted_objects, "mean_rms_error": round(mean_rms, 6), "compiled_ops_count": len(operations), "apvm_source": apvm_source, "program": program, "operations": operations, "backend": backend, "elapsed_ms": round(elapsed_ms, 3)}
