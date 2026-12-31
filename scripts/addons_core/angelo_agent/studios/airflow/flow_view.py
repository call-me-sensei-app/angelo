# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Managed Blender 5.3 Flow View: cached-batch POST_VIEW GPU overlay + scrub sync + headless bakeable geometry."""

import numpy as np

from .cache import AirflowCacheError, read_airflow_cache_frame
from .spec import FLOW_VIEW_OBJ_PREFIX

_OVERLAY_STATE = {
    "handler": None, "lines": [], "batch": None, "batch_shader": None, "mode": "OFF",
    "max_speed": 1.0, "cache_path": "", "frame": 1, "axis": "Y", "fraction": 0.5,
    "count": 36, "expected_recipe_digest": None, "scene_ptr": 0,
}

_BOX_EDGES = ((0, 1), (1, 2), (2, 3), (3, 0), (4, 5), (5, 6), (6, 7), (7, 4), (0, 4), (1, 5), (2, 6), (3, 7))


def speed_to_rgba(speed_norm):
    """Perceptually clear dark-blue -> cyan -> yellow -> orange heatmap for airflow speed."""
    t = max(0.0, min(1.0, float(speed_norm)))
    if t < 0.35:
        u = t / 0.35
        return (0.08 + 0.02 * u, 0.16 + 0.58 * u, 0.48 + 0.44 * u, 0.92)
    if t < 0.7:
        u = (t - 0.35) / 0.35
        return (0.10 + 0.85 * u, 0.74 + 0.18 * u, 0.92 - 0.68 * u, 0.95)
    u = (t - 0.7) / 0.3
    return (0.95 + 0.05 * u, 0.92 - 0.48 * u, 0.24 - 0.18 * u, 0.98)


def _domain_corners(domain_min, nx, ny, nz, dx):
    d0 = np.asarray(domain_min, dtype=np.float32)
    x0, y0, z0 = float(d0[0]), float(d0[1]), float(d0[2])
    x1, y1, z1 = x0 + nx * dx, y0 + ny * dx, z0 + nz * dx
    return np.array([
        [x0, y0, z0], [x1, y0, z0], [x1, y1, z0], [x0, y1, z0],
        [x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1],
    ], dtype=np.float32)


def _point_is_open(solid, dmin, dx, pt):
    nz, ny, nx = solid.shape
    g = (pt - dmin) / float(dx)
    if g[0] < 0.0 or g[1] < 0.0 or g[2] < 0.0 or g[0] >= nx or g[1] >= ny or g[2] >= nz:
        return False
    ci = min(nx - 1, max(0, int(np.floor(g[0]))))
    cj = min(ny - 1, max(0, int(np.floor(g[1]))))
    ck = min(nz - 1, max(0, int(np.floor(g[2]))))
    return solid[ck, cj, ci] == 0


def _clamp_segment_to_open(solid, dmin, dx, p0, p1):
    """Exact 3D Amanatides-Woo DDA traversal along p0 -> p1; halts before any crossed solid voxel or domain exit."""
    nz, ny, nx = solid.shape
    inv_dx = 1.0 / max(1e-9, float(dx))
    g0 = (np.asarray(p0, dtype=np.float64) - np.asarray(dmin, dtype=np.float64)) * inv_dx
    g1 = (np.asarray(p1, dtype=np.float64) - np.asarray(dmin, dtype=np.float64)) * inv_dx
    dg = g1 - g0
    if float(np.dot(dg, dg)) < 1e-14:
        return p0.copy(), not _point_is_open(solid, dmin, dx, p0)
    ci, cj, ck = int(np.floor(g0[0])), int(np.floor(g0[1])), int(np.floor(g0[2]))
    if not (0 <= ci < nx and 0 <= cj < ny and 0 <= ck < nz) or solid[ck, cj, ci] != 0:
        return p0.copy(), True
    ti, tj, tk = int(np.floor(g1[0])), int(np.floor(g1[1])), int(np.floor(g1[2]))
    sx = 1 if dg[0] > 0.0 else (-1 if dg[0] < 0.0 else 0)
    sy = 1 if dg[1] > 0.0 else (-1 if dg[1] < 0.0 else 0)
    sz = 1 if dg[2] > 0.0 else (-1 if dg[2] < 0.0 else 0)
    tmx = ((ci + (1 if sx > 0 else 0)) - g0[0]) / dg[0] if sx != 0 else 1e30
    tmy = ((cj + (1 if sy > 0 else 0)) - g0[1]) / dg[1] if sy != 0 else 1e30
    tmz = ((ck + (1 if sz > 0 else 0)) - g0[2]) / dg[2] if sz != 0 else 1e30
    tdx, tdy, tdz = (abs(1.0 / dg[0]) if sx else 1e30), (abs(1.0 / dg[1]) if sy else 1e30), (abs(1.0 / dg[2]) if sz else 1e30)
    last_t, delta = 0.0, np.asarray(p1, dtype=np.float64) - np.asarray(p0, dtype=np.float64)
    for _ in range(abs(ti - ci) + abs(tj - cj) + abs(tk - ck) + 4):
        t_next = min(tmx, tmy, tmz)
        if t_next > 1.0 + 1e-9:
            break
        if sx != 0 and tmx <= t_next + 1e-12: ci += sx; tmx += tdx
        if sy != 0 and tmy <= t_next + 1e-12: cj += sy; tmy += tdy
        if sz != 0 and tmz <= t_next + 1e-12: ck += sz; tmz += tdz
        if not (0 <= ci < nx and 0 <= cj < ny and 0 <= ck < nz) or solid[ck, cj, ci] != 0:
            hit_t = max(0.0, min(1.0, t_next - 1e-4))
            return (np.asarray(p0, dtype=np.float64) + delta * hit_t).astype(np.float32), True
        last_t = min(1.0, t_next)
    if not _point_is_open(solid, dmin, dx, p1):
        return (np.asarray(p0, dtype=np.float64) + delta * last_t).astype(np.float32), True
    return p1.copy(), False


def _sample_vel_trilinear(vel, solid, domain_min, dx, pt):
    nz, ny, nx, _ = vel.shape
    if not _point_is_open(solid, domain_min, dx, pt):
        return None
    g = (pt - domain_min) / float(dx) - 0.5
    i0 = max(0, min(nx - 1, int(np.floor(g[0]))))
    j0 = max(0, min(ny - 1, int(np.floor(g[1]))))
    k0 = max(0, min(nz - 1, int(np.floor(g[2]))))
    i1, j1, k1 = min(i0 + 1, nx - 1), min(j0 + 1, ny - 1), min(k0 + 1, nz - 1)
    tx = max(0.0, min(1.0, float(g[0] - i0)))
    ty = max(0.0, min(1.0, float(g[1] - j0)))
    tz = max(0.0, min(1.0, float(g[2] - k0)))
    c00 = vel[k0, j0, i0] * (1.0 - tx) + vel[k0, j0, i1] * tx
    c10 = vel[k0, j1, i0] * (1.0 - tx) + vel[k0, j1, i1] * tx
    c01 = vel[k1, j0, i0] * (1.0 - tx) + vel[k1, j0, i1] * tx
    c11 = vel[k1, j1, i0] * (1.0 - tx) + vel[k1, j1, i1] * tx
    return (c00 * (1.0 - ty) + c10 * ty) * (1.0 - tz) + (c01 * (1.0 - ty) + c11 * ty) * tz


def extract_slice_data(vel, pressure, solid, *, domain_min, dx, axis="Y", fraction=0.5, quantity="SPEED"):
    """Extract a 2D slice plane of cell centers, normalized values, and velocity vectors from cached 3D arrays."""
    nz, ny, nx = pressure.shape
    ax = str(axis or "Y").upper()
    frac = max(0.0, min(1.0, float(fraction)))
    dmin = np.asarray(domain_min, dtype=np.float32)

    if ax == "X":
        si = min(nx - 1, max(0, int(round(frac * (nx - 1)))))
        v_sl, p_sl, s_sl = vel[:, :, si, :], pressure[:, :, si], solid[:, :, si]
        jj, kk = np.meshgrid(np.arange(ny, dtype=np.float32), np.arange(nz, dtype=np.float32))
        pts = np.stack([np.full_like(jj, dmin[0] + (si + 0.5) * dx), dmin[1] + (jj + 0.5) * dx, dmin[2] + (kk + 0.5) * dx], axis=-1)
    elif ax == "Z":
        sk = min(nz - 1, max(0, int(round(frac * (nz - 1)))))
        v_sl, p_sl, s_sl = vel[sk, :, :, :], pressure[sk, :, :], solid[sk, :, :]
        ii, jj = np.meshgrid(np.arange(nx, dtype=np.float32), np.arange(ny, dtype=np.float32))
        pts = np.stack([dmin[0] + (ii + 0.5) * dx, dmin[1] + (jj + 0.5) * dx, np.full_like(ii, dmin[2] + (sk + 0.5) * dx)], axis=-1)
    else:
        sj = min(ny - 1, max(0, int(round(frac * (ny - 1)))))
        v_sl, p_sl, s_sl = vel[:, sj, :, :], pressure[:, sj, :], solid[:, sj, :]
        ii, kk = np.meshgrid(np.arange(nx, dtype=np.float32), np.arange(nz, dtype=np.float32))
        pts = np.stack([dmin[0] + (ii + 0.5) * dx, np.full_like(ii, dmin[1] + (sj + 0.5) * dx), dmin[2] + (kk + 0.5) * dx], axis=-1)

    spd = np.linalg.norm(v_sl, axis=-1)
    if str(quantity).upper() == "PRESSURE":
        lim = max(1e-4, float(np.max(np.abs(p_sl))))
        norm_val = np.clip(0.5 + 0.5 * (p_sl / lim), 0.0, 1.0)
    else:
        lim = max(0.1, float(np.max(spd)))
        norm_val = np.clip(spd / lim, 0.0, 1.0)
    return {
        "axis": ax, "points": pts.astype(np.float32), "vel": v_sl.astype(np.float32),
        "speed": spd.astype(np.float32), "pressure": p_sl.astype(np.float32),
        "solid": s_sl.astype(np.uint8), "norm_val": norm_val.astype(np.float32), "peak_value": float(lim),
    }


def _seed_flow_points(vel, solid, dmin, dx, count):
    spd = np.linalg.norm(vel, axis=-1)
    coords = np.argwhere((solid == 0) & (spd > 1e-3))
    if len(coords) == 0:
        return np.zeros((0, 3), dtype=np.float32)
    scores = spd[coords[:, 0], coords[:, 1], coords[:, 2]]
    order = np.argsort(-scores)
    stride = max(1, len(order) // max(1, int(count)))
    chosen = coords[order[::stride][:max(1, int(count))]]
    return (dmin[None, :] + (chosen[:, ::-1].astype(np.float32) + 0.5) * float(dx)).astype(np.float32)


def trace_cached_streamlines(vel, solid, *, domain_min, dx, count=36, max_steps=44, session=None):
    """Bidirectional solid-guarded RK2 streamline tracer (uses native AirflowSession when supplied)."""
    dmin = np.asarray(domain_min, dtype=np.float32)
    seeds = _seed_flow_points(vel, solid, dmin, dx, count)
    if len(seeds) == 0:
        return []
    if session is not None and hasattr(session, "trace_streamlines"):
        return session.trace_streamlines(seeds, max_steps=max_steps, step_m=float(dx) * 0.65)

    step_m = float(dx) * 0.65
    half_steps = max(2, int(max_steps) // 2)

    def _march(seed, sign):
        pts, spds = [], []
        p = seed.copy()
        for _ in range(half_steps):
            v1 = _sample_vel_trilinear(vel, solid, dmin, dx, p)
            if v1 is None:
                break
            s1 = float(np.linalg.norm(v1))
            if s1 < 1e-3:
                break
            mid_cand = p + (0.5 * sign * step_m / s1) * v1
            mid, hit_m = _clamp_segment_to_open(solid, dmin, dx, p, mid_cand)
            if hit_m:
                break
            vm = _sample_vel_trilinear(vel, solid, dmin, dx, mid)
            if vm is None:
                break
            sm = float(np.linalg.norm(vm))
            if sm < 1e-3:
                break
            nxt_cand = p + (sign * step_m / sm) * vm
            nxt, hit_n = _clamp_segment_to_open(solid, dmin, dx, p, nxt_cand)
            vc = _sample_vel_trilinear(vel, solid, dmin, dx, nxt)
            if vc is None:
                break
            pts.append(nxt.copy())
            spds.append(float(np.linalg.norm(vc)))
            p = nxt
            if hit_n:
                break
        return pts, spds

    lines = []
    for seed in seeds:
        v0 = _sample_vel_trilinear(vel, solid, dmin, dx, seed)
        if v0 is None:
            continue
        b_pts, b_spds = _march(seed, -1.0)
        f_pts, f_spds = _march(seed, 1.0)
        pts_list = list(reversed(b_pts)) + [seed.copy()] + f_pts
        spds_list = list(reversed(b_spds)) + [float(np.linalg.norm(v0))] + f_spds
        if len(pts_list) >= 2:
            lines.append((np.asarray(pts_list, dtype=np.float32), np.asarray(spds_list, dtype=np.float32)))
    return lines


def _sample_tracer_streaks(vel, solid, *, domain_min, dx, count=64, dt=1.0 / 24.0, session=None):
    """Build ``count`` solid-guarded RK2 tracer streaks (zero solid-wall penetration; optional native session)."""
    spd = np.linalg.norm(vel, axis=3)
    coords = np.argwhere((~solid.astype(bool)) & (spd > 1e-3))
    if len(coords) == 0:
        return []
    n_want = max(1, int(count))
    dmin = np.asarray(domain_min, dtype=np.float32)
    rng = np.random.default_rng(41007)
    if len(coords) >= n_want:
        idxs = np.linspace(0, len(coords) - 1, n_want, dtype=np.int32)
        jitters = np.zeros((n_want, 3), dtype=np.float32)
    else:
        idxs = np.arange(n_want, dtype=np.int32) % len(coords)
        jitters = rng.uniform(-0.35, 0.35, size=(n_want, 3)).astype(np.float32)
        jitters[0] = 0.0

    seeds = np.empty((n_want, 3), dtype=np.float32)
    for k_i, cell_idx in enumerate(idxs):
        ck, cj, ci = coords[cell_idx]
        seeds[k_i] = dmin + (np.array([ci, cj, ck], dtype=np.float32) + 0.5 + jitters[k_i]) * float(dx)

    if session is not None and hasattr(session, "advect_tracers"):
        p_mid, s_mid = session.advect_tracers(seeds, dt=0.5 * float(dt))
        p_end, s_end = session.advect_tracers(p_mid, dt=0.5 * float(dt))
        v_init, _ = session.sample_points(seeds)
        s0_all = np.linalg.norm(v_init, axis=1).astype(np.float32)
        return [
            (np.vstack([seeds[i], p_mid[i], p_end[i]]).astype(np.float32),
             np.array([float(s0_all[i]), float(s_mid[i]), float(s_end[i])], dtype=np.float32))
            for i in range(n_want)
        ]

    streaks = []
    dt_f = float(dt)
    for k_i in range(n_want):
        p0 = seeds[k_i]
        v0 = _sample_vel_trilinear(vel, solid, dmin, dx, p0)
        if v0 is None:
            continue
        s0 = float(np.linalg.norm(v0))
        pmid, hit1 = _clamp_segment_to_open(solid, dmin, dx, p0, p0 + 0.5 * dt_f * v0)
        vm = _sample_vel_trilinear(vel, solid, dmin, dx, pmid)
        if vm is None or hit1:
            p1, s1 = pmid.copy(), s0
        else:
            p1, _hit2 = _clamp_segment_to_open(solid, dmin, dx, pmid, pmid + 0.5 * dt_f * vm)
            v1 = _sample_vel_trilinear(vel, solid, dmin, dx, p1)
            s1 = float(np.linalg.norm(v1 if v1 is not None else vm))
        streaks.append((np.vstack([p0, pmid, p1]).astype(np.float32), np.array([s0, s1, s1], dtype=np.float32)))
    return streaks


def _sample_active_cells(vel, solid, *, domain_min, dx, max_cells=512):
    """Extract 3D centroids and speeds of high-velocity open air cells (> 20% peak speed)."""
    spd = np.linalg.norm(vel, axis=3)
    peak = float(np.max(spd)) if spd.size else 0.0
    thresh = max(1e-3, 0.2 * peak)
    coords = np.argwhere((~solid.astype(bool)) & (spd >= thresh))
    if len(coords) == 0:
        return np.zeros((0, 3), dtype=np.float32), np.zeros(0, dtype=np.float32), peak
    step = max(1, len(coords) // max(1, int(max_cells)))
    picked = coords[::step][:max(1, int(max_cells))]
    dmin = np.asarray(domain_min, dtype=np.float32)
    pts = dmin[None, :] + (picked[:, ::-1].astype(np.float32) + 0.5) * float(dx)
    spds = spd[picked[:, 0], picked[:, 1], picked[:, 2]].astype(np.float32)
    return pts, spds, max(peak, 1e-3)


def _build_overlay_lines(decoded, *, mode_u, axis, fraction, count, session=None):
    meta = decoded["meta"]
    vel, press, solid = decoded["vel"], decoded["pressure"], decoded["solid"]
    lines_out = []
    if mode_u == "DOMAIN_PREVIEW":
        corners = _domain_corners(meta["domain_min"], int(meta["nx"]), int(meta["ny"]), int(meta["nz"]), float(meta["dx"]))
        col = np.array([[0.22, 0.78, 0.98, 0.9], [0.22, 0.78, 0.98, 0.9]], dtype=np.float32)
        for a, b in _BOX_EDGES:
            lines_out.append((np.vstack([corners[a], corners[b]]).astype(np.float32), col))
        return lines_out
    if mode_u == "STREAMLINES":
        traced = trace_cached_streamlines(vel, solid, domain_min=meta["domain_min"], dx=float(meta["dx"]), count=count, session=session)
        peak = max([float(s.max()) for _p, s in traced] or [1.0])
        for pts, spds in traced:
            cols = np.asarray([speed_to_rgba(float(s) / max(0.1, peak)) for s in spds], dtype=np.float32)
            lines_out.append((pts, cols))
    elif mode_u == "TRACERS":
        streaks = _sample_tracer_streaks(vel, solid, domain_min=meta["domain_min"], dx=float(meta["dx"]), count=count, dt=1.0 / max(1.0, float(meta.get("fps", 24.0))), session=session)
        peak = max([float(s.max()) for _p, s in streaks] or [1.0])
        for pts, spds in streaks:
            cols = np.asarray([speed_to_rgba(float(s) / max(0.1, peak)) for s in spds], dtype=np.float32)
            lines_out.append((pts, cols))
    elif mode_u == "CELLS":
        c_pts, c_spds, peak = _sample_active_cells(vel, solid, domain_min=meta["domain_min"], dx=float(meta["dx"]))
        half = float(meta["dx"]) * 0.25
        for p0, sp in zip(c_pts, c_spds):
            col = np.asarray(speed_to_rgba(float(sp) / peak), dtype=np.float32)
            lines_out.append((np.vstack([p0 - [half, 0, 0], p0 + [half, 0, 0]]).astype(np.float32), np.vstack([col, col])))
            lines_out.append((np.vstack([p0 - [0, 0, half], p0 + [0, 0, half]]).astype(np.float32), np.vstack([col, col])))
    else:
        is_press = (mode_u == "SLICE_PRESSURE")
        sl = extract_slice_data(vel, press, solid, domain_min=meta["domain_min"], dx=float(meta["dx"]), axis=axis, fraction=fraction, quantity="PRESSURE" if is_press else "SPEED")
        pts, vecs, nv, p_sl, pk = sl["points"], sl["vel"], sl["norm_val"], sl["pressure"], sl["peak_value"]
        dx_f = float(meta["dx"])
        h, w = pts.shape[:2]
        stride = max(1, max(h, w) // 18)
        cross = dx_f * 0.24
        for r in range(0, h, stride):
            for c in range(0, w, stride):
                if sl["solid"][r, c]:
                    continue
                p0, v = pts[r, c], vecs[r, c]
                vm = float(np.linalg.norm(v))
                col = np.asarray(speed_to_rgba(float(nv[r, c])), dtype=np.float32)
                if vm >= 1e-3:
                    p1 = p0 + (v / vm) * (dx_f * (0.4 + 0.8 * float(nv[r, c])))
                    lines_out.append((np.vstack([p0, p1]).astype(np.float32), np.vstack([col, col])))
                elif is_press and abs(float(p_sl[r, c])) > 1e-4 * pk:
                    lines_out.append((np.vstack([p0 - [cross, 0, 0], p0 + [cross, 0, 0]]).astype(np.float32), np.vstack([col, col])))
                    lines_out.append((np.vstack([p0 - [0, 0, cross], p0 + [0, 0, cross]]).astype(np.float32), np.vstack([col, col])))
    return lines_out


def _rebuild_cached_gpu_batch():
    import gpu
    from gpu_extras.batch import batch_for_shader

    _OVERLAY_STATE["batch"] = None
    _OVERLAY_STATE["batch_shader"] = None
    pos_segs, col_segs = [], []
    for pts, cols in _OVERLAY_STATE["lines"]:
        n = len(pts)
        if n < 2:
            continue
        for k in range(n - 1):
            pos_segs.append(pts[k])
            pos_segs.append(pts[k + 1])
            col_segs.append(cols[k])
            col_segs.append(cols[k + 1])
    if not pos_segs:
        return
    try:
        shader = gpu.shader.from_builtin("SMOOTH_COLOR")
        batch = batch_for_shader(shader, "LINES", {"pos": np.asarray(pos_segs, dtype=np.float32).tolist(), "color": np.asarray(col_segs, dtype=np.float32).tolist()})
        _OVERLAY_STATE["batch"] = batch
        _OVERLAY_STATE["batch_shader"] = shader
    except Exception:
        _OVERLAY_STATE["batch"] = None
        _OVERLAY_STATE["batch_shader"] = None


def _draw_overlay_cb():
    import gpu

    if _OVERLAY_STATE["mode"] == "OFF" or not _OVERLAY_STATE["lines"]:
        return
    sc_ptr = _OVERLAY_STATE.get("scene_ptr")
    if sc_ptr:
        import bpy
        cur_sc = getattr(bpy.context, "scene", None)
        if cur_sc is not None and hasattr(cur_sc, "as_pointer") and int(cur_sc.as_pointer()) != int(sc_ptr):
            return
    if _OVERLAY_STATE["batch"] is None:
        _rebuild_cached_gpu_batch()
    batch, shader = _OVERLAY_STATE["batch"], _OVERLAY_STATE["batch_shader"]
    if batch is None or shader is None:
        return
    prev_blend, prev_lw = gpu.state.blend_get(), gpu.state.line_width_get()
    gpu.state.blend_set("ALPHA")
    gpu.state.line_width_set(2.0)
    try:
        shader.bind()
        batch.draw(shader)
    finally:
        gpu.state.line_width_set(prev_lw)
        gpu.state.blend_set(prev_blend)


def _on_frame_change(scene, _depsgraph=None):
    if _OVERLAY_STATE["mode"] == "OFF" or not _OVERLAY_STATE["cache_path"]:
        return
    sc_ptr = _OVERLAY_STATE.get("scene_ptr")
    if sc_ptr and scene is not None and hasattr(scene, "as_pointer") and int(scene.as_pointer()) != int(sc_ptr):
        return
    cf = int(getattr(scene, "frame_current", 1))
    if cf == int(_OVERLAY_STATE["frame"]):
        return
    try:
        decoded = read_airflow_cache_frame(
            _OVERLAY_STATE["cache_path"], cf,
            expected_recipe_digest=_OVERLAY_STATE["expected_recipe_digest"],
            strict_frame=bool(_OVERLAY_STATE.get("strict_frame", False)),
        )
    except AirflowCacheError:
        _OVERLAY_STATE["lines"] = []
        _OVERLAY_STATE["batch"] = None
        _OVERLAY_STATE["frame"] = cf
        return
    _OVERLAY_STATE["lines"] = _build_overlay_lines(
        decoded, mode_u=_OVERLAY_STATE["mode"], axis=_OVERLAY_STATE["axis"],
        fraction=_OVERLAY_STATE["fraction"], count=_OVERLAY_STATE["count"],
    )
    _OVERLAY_STATE["frame"] = int(decoded["frame"])
    _OVERLAY_STATE["batch"] = None


def _on_load_pre(_dummy=None):
    disable_flow_view_overlay()


def disable_flow_view_overlay():
    """Unregister SpaceView3D POST_VIEW draw handler & scrub handler cleanly (zero leaks across reload/Undo)."""
    import bpy

    h = _OVERLAY_STATE.get("handler")
    if h is not None:
        try:
            bpy.types.SpaceView3D.draw_handler_remove(h, "WINDOW")
        except Exception:
            pass
    for lst, fn in (
        (bpy.app.handlers.load_pre, _on_load_pre),
        (bpy.app.handlers.undo_post, _on_load_pre),
        (bpy.app.handlers.frame_change_post, _on_frame_change),
    ):
        try:
            if fn in lst:
                lst.remove(fn)
        except Exception:
            pass
    _OVERLAY_STATE.update({"handler": None, "lines": [], "batch": None, "batch_shader": None, "mode": "OFF"})


def enable_flow_view_overlay(cache_path, *, frame=1, mode="STREAMLINES", axis="Y", fraction=0.5, count=36,
                             expected_recipe_digest=None, scene=None, strict_frame=False, session=None):
    """Enable cached-batch SpaceView3D POST_VIEW Flow View overlay with timeline scrubbing sync."""
    import bpy

    mode_u = str(mode or "STREAMLINES").upper()
    if mode_u == "OFF":
        disable_flow_view_overlay()
        return {"mode": "OFF", "primitives": 0}
    decoded = read_airflow_cache_frame(
        cache_path, frame, expected_recipe_digest=expected_recipe_digest, strict_frame=strict_frame,
    )
    lines_out = _build_overlay_lines(decoded, mode_u=mode_u, axis=axis, fraction=fraction, count=count, session=session)
    _OVERLAY_STATE.update({
        "lines": lines_out, "batch": None, "batch_shader": None, "mode": mode_u,
        "cache_path": str(cache_path), "frame": int(decoded["frame"]),
        "axis": str(axis or "Y").upper(), "fraction": float(fraction), "count": int(count),
        "expected_recipe_digest": expected_recipe_digest,
        "strict_frame": bool(strict_frame),
        "scene_ptr": int(scene.as_pointer()) if (scene is not None and hasattr(scene, "as_pointer")) else 0,
    })
    if _OVERLAY_STATE["handler"] is None and not bpy.app.background:
        _OVERLAY_STATE["handler"] = bpy.types.SpaceView3D.draw_handler_add(_draw_overlay_cb, (), "WINDOW", "POST_VIEW")
        for lst, fn in (
            (bpy.app.handlers.load_pre, _on_load_pre),
            (bpy.app.handlers.undo_post, _on_load_pre),
            (bpy.app.handlers.frame_change_post, _on_frame_change),
        ):
            try:
                if fn not in lst:
                    lst.append(fn)
            except Exception:
                pass
    return {
        "mode": mode_u, "frame": int(decoded["frame"]),
        "requested_frame": int(decoded["requested_frame"]),
        "frame_substituted": bool(decoded["frame_substituted"]),
        "primitives": len(lines_out),
    }


from .flow_view_bake import (  # noqa: E402, F401
    _unlink_owned_from_scene,
    bake_flow_view_objects,
    clear_flow_view_objects,
)
