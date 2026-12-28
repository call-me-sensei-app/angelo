# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""JUPITER-07 DIFF-XPBD-ENGINEERING: Implicit adjoint differentiable XPBD cloth & structural solver (NO_NUMPY_OK).

Cross-platform across macOS, Windows, and Linux with zero top-level ``bpy`` imports.
Wraps ``angelo_jupiter_diff_xpbd_step_adjoint`` via ``jupiter_silicon_bridge`` and provides
an exact discrete reverse-mode adjoint pure-Python parity solver plus Adam-based inverse
cloth drape fitting and truss sag stabilization.
"""

import ctypes, math, time

from . import jupiter_silicon_bridge as _jb
from . import perf_flags

_SMOOTH_EPS2 = 1e-16


class DiffXpbdError(RuntimeError):
    """Base error for JUPITER-07 Differentiable XPBD operations."""


class DiffXpbdDisabledError(DiffXpbdError):
    """Raised when ``ANGELO_JUPITER_DIFF_XPBD`` is disabled."""


def _require_enabled(environ=None):
    if not perf_flags.jupiter_diff_xpbd(environ=environ):
        raise DiffXpbdDisabledError("JUPITER-07 Differentiable XPBD is disabled (ANGELO_JUPITER_DIFF_XPBD=0)")


def build_cloth_grid(nx=7, ny=7, size=1.0, z0=1.2, pin_mode="TOP_CORNERS"):
    """Build a structural + shear cloth spring grid with configurable pin boundary conditions."""
    nx_i, ny_i = int(nx), int(ny)
    if nx_i < 2 or ny_i < 2:
        raise DiffXpbdError(f"Cloth grid requires nx >= 2 and ny >= 2, got ({nx_i}, {ny_i})")
    sz, z_init = float(size), float(z0)
    dx, dy = sz / float(nx_i - 1), sz / float(ny_i - 1)
    verts = [[-0.5 * sz + ix * dx, -0.5 * sz + iy * dy, z_init] for iy in range(ny_i) for ix in range(nx_i)]
    mode = str(pin_mode or "TOP_CORNERS").upper()
    if mode == "TOP_CORNERS": pinned = {(ny_i - 1) * nx_i, (ny_i - 1) * nx_i + (nx_i - 1)}
    elif mode == "TOP_EDGE": pinned = {(ny_i - 1) * nx_i + ix for ix in range(nx_i)}
    elif mode == "FOUR_CORNERS": pinned = {0, nx_i - 1, (ny_i - 1) * nx_i, (ny_i - 1) * nx_i + (nx_i - 1)}
    elif mode == "NONE": pinned = set()
    else: raise DiffXpbdError(f"Unknown pin_mode: {pin_mode!r}")
    inv_mass = [0.0 if i in pinned else 1.0 for i in range(nx_i * ny_i)]
    edges, rest_lengths, faces = [], [], []
    diag = math.hypot(dx, dy)
    for iy in range(ny_i):
        for ix in range(nx_i):
            i = iy * nx_i + ix
            if ix + 1 < nx_i: edges.append([i, i + 1]); rest_lengths.append(dx)
            if iy + 1 < ny_i: edges.append([i, i + nx_i]); rest_lengths.append(dy)
            if ix + 1 < nx_i and iy + 1 < ny_i:
                edges.append([i, i + nx_i + 1]); rest_lengths.append(diag)
                edges.append([i + 1, i + nx_i]); rest_lengths.append(diag)
                faces.append([i, i + 1, i + nx_i + 1, i + nx_i])
    return {
        "verts": verts, "init_pos": [list(v) for v in verts], "inv_mass": inv_mass,
        "edges": edges, "rest_lengths": rest_lengths, "faces": faces,
        "nx": nx_i, "ny": ny_i, "pin_mode": mode,
    }


def _xpbd_forward_adjoint_py(
    init_pos, inv_mass, edges, rest_lengths,
    compliance, gravity_z, floor_z, damping, dt, substeps, solver_iters,
    target_pos, target_mask,
):
    """Exact discrete forward + reverse-mode adjoint XPBD solver in float64."""
    n_v, n_e = len(init_pos), len(edges)
    h = float(dt) / float(substeps)
    inv_h, inv_h2 = 1.0 / h, 1.0 / (h * h)
    alpha_tilde, damp_fac, gz_step = float(compliance) * inv_h2, 1.0 - float(damping), float(gravity_z) * h * h
    need_grad = target_pos is not None
    x, v = [list(p) for p in init_pos], [[0.0, 0.0, 0.0] for _ in range(n_v)]
    tape = [] if need_grad else None

    for _s in range(substeps):
        x_prev = [list(p) for p in x]
        for i in range(n_v):
            if inv_mass[i] > 0.0:
                x[i][0] += h * damp_fac * v[i][0]
                x[i][1] += h * damp_fac * v[i][1]
                x[i][2] += h * damp_fac * v[i][2] + gz_step
        lam, iter_recs = [0.0] * n_e, ([] if need_grad else None)
        for _k in range(solver_iters):
            rec = [] if need_grad else None
            for e in range(n_e):
                i, j = edges[e]
                wi, wj = inv_mass[i], inv_mass[j]
                w_sum = wi + wj
                if w_sum <= 0.0:
                    continue
                dx, dy, dz = x[i][0] - x[j][0], x[i][1] - x[j][1], x[i][2] - x[j][2]
                ell = math.sqrt(dx * dx + dy * dy + dz * dz + _SMOOTH_EPS2)
                inv_ell = 1.0 / ell
                nx_, ny_, nz_ = dx * inv_ell, dy * inv_ell, dz * inv_ell
                denom = w_sum + alpha_tilde
                dlam = (-(ell - rest_lengths[e]) - alpha_tilde * lam[e]) / denom
                lam_new = lam[e] + dlam; lam[e] = lam_new
                si, sj = wi * dlam, wj * dlam
                x[i][0] += si * nx_; x[i][1] += si * ny_; x[i][2] += si * nz_
                x[j][0] -= sj * nx_; x[j][1] -= sj * ny_; x[j][2] -= sj * nz_
                if need_grad:
                    rec.append((e, i, j, wi, wj, denom, inv_ell, nx_, ny_, nz_, dlam, lam_new))
            if need_grad:
                iter_recs.append(rec)
        floor_hits = []
        for i in range(n_v):
            if inv_mass[i] > 0.0 and x[i][2] < floor_z:
                x[i][2] = floor_z
                if need_grad:
                    floor_hits.append(i)
        for i in range(n_v):
            v[i][0] = (x[i][0] - x_prev[i][0]) * inv_h
            v[i][1] = (x[i][1] - x_prev[i][1]) * inv_h
            v[i][2] = (x[i][2] - x_prev[i][2]) * inv_h
        if need_grad:
            tape.append((iter_recs, floor_hits))

    if not need_grad or (mask_sum := sum(target_mask)) <= 1e-12:
        return x, 0.0, 0.0, [[0.0, 0.0, 0.0] for _ in range(n_v)], [0.0] * n_e
    inv_m, loss = 1.0 / mask_sum, 0.0
    gx, gv = [[0.0, 0.0, 0.0] for _ in range(n_v)], [[0.0, 0.0, 0.0] for _ in range(n_v)]
    for i in range(n_v):
        mi = target_mask[i]
        if mi > 0.0:
            ex, ey, ez = x[i][0] - target_pos[i][0], x[i][1] - target_pos[i][1], x[i][2] - target_pos[i][2]
            loss += mi * (ex * ex + ey * ey + ez * ez)
            c2 = 2.0 * mi * inv_m
            gx[i][0], gx[i][1], gx[i][2] = c2 * ex, c2 * ey, c2 * ez
    loss *= inv_m
    g_alpha_tilde, g_rest = 0.0, [0.0] * n_e

    for iter_recs, floor_hits in reversed(tape):
        gx_prev_vel = [[0.0, 0.0, 0.0] for _ in range(n_v)]
        for i in range(n_v):
            vx, vy, vz = gv[i][0] * inv_h, gv[i][1] * inv_h, gv[i][2] * inv_h
            gx[i][0] += vx; gx[i][1] += vy; gx[i][2] += vz
            gx_prev_vel[i][0], gx_prev_vel[i][1], gx_prev_vel[i][2] = -vx, -vy, -vz
        for i in floor_hits:
            gx[i][2] = 0.0
        glam = [0.0] * n_e
        for rec in reversed(iter_recs):
            for e, i, j, wi, wj, denom, inv_ell, nx_, ny_, nz_, dlam, lam_new in reversed(rec):
                inv_d = 1.0 / denom
                g0, g1, g2 = wi * gx[i][0] - wj * gx[j][0], wi * gx[i][1] - wj * gx[j][1], wi * gx[i][2] - wj * gx[j][2]
                g_dot_n = g0 * nx_ + g1 * ny_ + g2 * nz_
                g_dlam = glam[e] + g_dot_n
                g_ell = -g_dlam * inv_d
                g_rest[e] += g_dlam * inv_d
                glam[e] -= alpha_tilde * inv_d * g_dlam
                g_alpha_tilde -= g_dlam * lam_new * inv_d
                fac = dlam * inv_ell
                gn0, gn1, gn2 = g_ell * nx_ + fac * (g0 - g_dot_n * nx_), g_ell * ny_ + fac * (g1 - g_dot_n * ny_), g_ell * nz_ + fac * (g2 - g_dot_n * nz_)
                gx[i][0] += gn0; gx[i][1] += gn1; gx[i][2] += gn2
                gx[j][0] -= gn0; gx[j][1] -= gn1; gx[j][2] -= gn2
        hd = h * damp_fac
        for i in range(n_v):
            if inv_mass[i] > 0.0:
                gv[i][0], gv[i][1], gv[i][2] = hd * gx[i][0], hd * gx[i][1], hd * gx[i][2]
            else:
                gv[i][0] = gv[i][1] = gv[i][2] = 0.0
            gx[i][0] += gx_prev_vel[i][0]; gx[i][1] += gx_prev_vel[i][1]; gx[i][2] += gx_prev_vel[i][2]
    return x, float(loss), float(g_alpha_tilde * inv_h2), gx, g_rest


def eval_diff_xpbd(
    init_pos, inv_mass, edges, rest_lengths, *,
    compliance=1e-4, gravity_z=-9.81, floor_z=0.0, damping=0.02, dt=0.016,
    substeps=8, solver_iters=4, target_pos=None, target_mask=None, backend="AUTO", environ=None,
):
    """Run forward + exact reverse-mode adjoint Differentiable XPBD simulation."""
    _require_enabled(environ=environ)
    t0 = time.perf_counter()
    pos_l = [[float(p[0]), float(p[1]), float(p[2])] for p in init_pos]
    im_l = [max(0.0, float(m)) for m in inv_mass]
    e_l = [(int(e[0]), int(e[1])) for e in edges]
    rl_l = [max(1e-6, float(r)) for r in rest_lengths]
    n_v, n_e = len(pos_l), len(e_l)
    if n_v == 0 or len(im_l) != n_v or len(rl_l) != n_e:
        raise DiffXpbdError("Mismatched vertex/mass or edge/rest_length counts")
    if not math.isfinite(float(dt)) or float(dt) <= 0.0 or not math.isfinite(float(damping)) or not (0.0 <= float(damping) <= 1.0):
        raise DiffXpbdError(f"Invalid dt={dt!r} or damping={damping!r}")
    for i, j in e_l:
        if not (0 <= i < n_v and 0 <= j < n_v):
            raise DiffXpbdError(f"Edge vertex index out of range [0, {n_v}): {(i, j)}")
    comp, s_steps, s_iters = max(0.0, float(compliance)), max(1, int(substeps)), max(1, int(solver_iters))
    t_pos = [[float(p[0]), float(p[1]), float(p[2])] for p in target_pos] if target_pos is not None else None
    t_mask = ([max(0.0, float(m)) for m in target_mask] if target_mask is not None else [1.0] * n_v) if t_pos is not None else None
    if t_pos is not None and (len(t_pos) != n_v or len(t_mask) != n_v):
        raise DiffXpbdError(f"target_pos ({len(t_pos)}) and target_mask ({len(t_mask)}) must match vertex count ({n_v})")

    if str(backend or "AUTO").upper() not in ("PYTHON", "FALLBACK"):
        lib = _jb.get_lib()
        if lib is not None and hasattr(lib, "angelo_jupiter_diff_xpbd_step_adjoint"):
            out_loss, out_gc, np = ctypes.c_float(0.0), ctypes.c_float(0.0), _jb._msb._try_numpy()
            if np is not None:
                c_pos = np.ascontiguousarray(pos_l, dtype=np.float32); c_im = np.ascontiguousarray(im_l, dtype=np.float32)
                c_ed = np.ascontiguousarray(e_l if n_e else [(0, 0)], dtype=np.int32); c_rl = np.ascontiguousarray(rl_l if n_e else [1.0], dtype=np.float32)
                c_tp = np.ascontiguousarray(t_pos, dtype=np.float32) if t_pos is not None else None
                c_tm = np.ascontiguousarray(t_mask, dtype=np.float32) if t_mask is not None else None
                op, ogp, ogr = np.empty((n_v, 3), dtype=np.float32), np.zeros((n_v, 3), dtype=np.float32), np.zeros(max(n_e, 1), dtype=np.float32)
                fp = lambda a: a.ctypes.data_as(ctypes.POINTER(ctypes.c_float)) if a is not None else ctypes.POINTER(ctypes.c_float)()
                rc = lib.angelo_jupiter_diff_xpbd_step_adjoint(fp(c_pos), fp(c_im), n_v, c_ed.ctypes.data_as(ctypes.POINTER(ctypes.c_int32)), fp(c_rl), n_e, float(comp), float(gravity_z), float(floor_z), float(damping), float(dt), s_steps, s_iters, fp(c_tp), fp(c_tm), fp(op), ctypes.byref(out_loss), ctypes.byref(out_gc), fp(ogp), fp(ogr), _jb._bcode(backend))
                if rc >= 0:
                    f_pos, g_pos, g_rl = op.astype(np.float64).tolist(), ogp.astype(np.float64).tolist(), ogr[:n_e].astype(np.float64).tolist()
            else:
                c_pos, c_im = (ctypes.c_float * (n_v * 3))(*[c for p in pos_l for c in p]), (ctypes.c_float * n_v)(*im_l)
                c_ed, c_rl = (ctypes.c_int32 * (max(n_e, 1) * 2))(*([i for e in e_l for i in e] if n_e else [0, 0])), (ctypes.c_float * max(n_e, 1))(*(rl_l if n_e else [1.0]))
                c_tp = (ctypes.c_float * (n_v * 3))(*[c for p in t_pos for c in p]) if t_pos is not None else ctypes.POINTER(ctypes.c_float)()
                c_tm = (ctypes.c_float * n_v)(*t_mask) if t_mask is not None else ctypes.POINTER(ctypes.c_float)()
                out_pos, out_gp, out_gr = (ctypes.c_float * (n_v * 3))(), (ctypes.c_float * (n_v * 3))(), (ctypes.c_float * max(n_e, 1))()
                rc = lib.angelo_jupiter_diff_xpbd_step_adjoint(c_pos, c_im, n_v, c_ed, c_rl, n_e, float(comp), float(gravity_z), float(floor_z), float(damping), float(dt), s_steps, s_iters, c_tp, c_tm, out_pos, ctypes.byref(out_loss), ctypes.byref(out_gc), out_gp, out_gr, _jb._bcode(backend))
                if rc >= 0:
                    f_pos = [[float(out_pos[i * 3]), float(out_pos[i * 3 + 1]), float(out_pos[i * 3 + 2])] for i in range(n_v)]
                    g_pos = [[float(out_gp[i * 3]), float(out_gp[i * 3 + 1]), float(out_gp[i * 3 + 2])] for i in range(n_v)]
                    g_rl = [float(out_gr[e]) for e in range(n_e)]
            if rc >= 0:
                ms, bname = (time.perf_counter() - t0) * 1000.0, _jb.BACKEND_NAMES.get(rc, "CPU")
                perf_flags.record_trace("jupiter_diff_xpbd", ms, extra={"verts": n_v, "edges": n_e, "loss": round(out_loss.value, 6), "backend": bname}, environ=environ)
                return {"final_pos": f_pos, "loss": float(out_loss.value), "grad_compliance": float(out_gc.value), "grad_init_pos": g_pos, "grad_rest_lengths": g_rl, "backend": bname, "elapsed_ms": ms}

    f_pos, loss, g_comp, g_pos, g_rl = _xpbd_forward_adjoint_py(pos_l, im_l, e_l, rl_l, comp, float(gravity_z), float(floor_z), float(damping), float(dt), s_steps, s_iters, t_pos, t_mask)
    ms = (time.perf_counter() - t0) * 1000.0
    perf_flags.record_trace("jupiter_diff_xpbd", ms, extra={"verts": n_v, "edges": n_e, "loss": round(loss, 6), "backend": "PYTHON"}, environ=environ)
    return {"final_pos": f_pos, "loss": loss, "grad_compliance": g_comp, "grad_init_pos": g_pos, "grad_rest_lengths": g_rl, "backend": "PYTHON", "elapsed_ms": ms}


def _adam_step(val, grad, m, v, step, lr, lo=None, hi=None, b1=0.9, b2=0.999, eps=1e-16):
    g = max(-1e4, min(1e4, grad))
    m = b1 * m + (1.0 - b1) * g
    v = b2 * v + (1.0 - b2) * g * g
    nv = val - lr * (m / (1.0 - b1 ** step)) / (math.sqrt(v / (1.0 - b2 ** step)) + eps)
    if lo is not None: nv = max(lo, nv)
    if hi is not None: nv = min(hi, nv)
    return nv, m, v


def optimize_cloth_drape(
    init_pos, inv_mass, edges, rest_lengths, target_pos, target_mask=None, *,
    init_compliance=1e-2, steps=25, lr=0.1, mode="COMPLIANCE_AND_PINS",
    gravity_z=-9.81, floor_z=0.0, damping=0.02, dt=0.016, substeps=8, solver_iters=4, backend="AUTO", environ=None,
):
    """Inverse differentiable cloth drape solver using Adam with log-parameterized compliance."""
    _require_enabled(environ=environ)
    t0 = time.perf_counter()
    pos = [[float(p[0]), float(p[1]), float(p[2])] for p in init_pos]
    im = [max(0.0, float(m)) for m in inv_mass]
    rl = [max(1e-6, float(r)) for r in rest_lengths]
    n_v, theta = len(pos), math.log(max(float(init_compliance), 1e-8))
    m_mode = str(mode or "COMPLIANCE_AND_PINS").upper()
    if m_mode not in ("COMPLIANCE", "PINS", "COMPLIANCE_AND_PINS", "INIT_POS", "ALL"):
        raise DiffXpbdError(f"Unknown optimize_cloth_drape mode: {mode!r}")
    opt_comp = m_mode in ("COMPLIANCE", "COMPLIANCE_AND_PINS", "ALL")
    opt_pins = m_mode in ("PINS", "COMPLIANCE_AND_PINS")
    opt_all = m_mode in ("INIT_POS", "ALL")
    m_th = v_th = 0.0
    m_pos = [[0.0, 0.0, 0.0] for _ in range(n_v)]
    v_pos = [[0.0, 0.0, 0.0] for _ in range(n_v)]
    initial_loss, best, history, last_backend = None, None, [], "PYTHON"

    for step in range(1, max(1, int(steps)) + 1):
        comp = math.exp(theta)
        ev = eval_diff_xpbd(pos, im, edges, rl, compliance=comp, gravity_z=gravity_z, floor_z=floor_z, damping=damping, dt=dt, substeps=substeps, solver_iters=solver_iters, target_pos=target_pos, target_mask=target_mask, backend=backend, environ=environ)
        loss, last_backend = ev["loss"], ev["backend"]
        if initial_loss is None: initial_loss = loss
        history.append(loss)
        if best is None or loss < best[0]:
            best = (loss, comp, [list(p) for p in pos], [list(p) for p in ev["final_pos"]])
        if opt_comp:
            theta, m_th, v_th = _adam_step(theta, ev["grad_compliance"] * comp, m_th, v_th, step, float(lr), -18.0, 4.0)
        if opt_pins or opt_all:
            gp, pos_lr = ev["grad_init_pos"], min(float(lr) * 0.25, max(0.5 * math.sqrt(max(loss, 0.0)), 1e-7))
            for i in range(n_v):
                if opt_all or im[i] == 0.0:
                    for c in range(3):
                        pos[i][c], m_pos[i][c], v_pos[i][c] = _adam_step(pos[i][c], gp[i][c], m_pos[i][c], v_pos[i][c], step, pos_lr)

    comp_f = math.exp(theta)
    ev_f = eval_diff_xpbd(pos, im, edges, rl, compliance=comp_f, gravity_z=gravity_z, floor_z=floor_z, damping=damping, dt=dt, substeps=substeps, solver_iters=solver_iters, target_pos=target_pos, target_mask=target_mask, backend=backend, environ=environ)
    if ev_f["loss"] < best[0]:
        best = (ev_f["loss"], comp_f, [list(p) for p in pos], [list(p) for p in ev_f["final_pos"]])
    final_loss, solved_comp, solved_pos, final_pos = best
    ms = (time.perf_counter() - t0) * 1000.0
    perf_flags.record_trace("jupiter_diff_xpbd_opt", ms, extra={"initial_loss": round(initial_loss, 6), "final_loss": round(final_loss, 6), "backend": last_backend}, environ=environ)
    return {
        "initial_loss": float(initial_loss), "final_loss": float(final_loss),
        "solved_compliance": float(solved_comp), "solved_init_pos": solved_pos, "final_pos": final_pos,
        "converged": bool(final_loss < initial_loss * 0.5 or final_loss < 1e-6),
        "loss_history": history, "backend": last_backend, "elapsed_ms": ms,
    }


def stabilize_truss_structure(
    nodes, edges, pinned_indices, *,
    floor_z=0.0, steps=20, lr=0.05, compliance=1e-3,
    gravity_z=-9.81, damping=0.02, dt=0.016, substeps=8, solver_iters=4, backend="AUTO", environ=None,
):
    """Optimize truss bar rest lengths and pin camber to minimize gravitational sag under load."""
    _require_enabled(environ=environ)
    t0 = time.perf_counter()
    design = [[float(p[0]), float(p[1]), float(p[2])] for p in nodes]
    n_v, e_l = len(design), [(int(e[0]), int(e[1])) for e in edges]
    n_e, pin_set = len(e_l), {int(i) for i in pinned_indices if 0 <= int(i) < n_v}
    if n_v < 2 or n_e == 0:
        raise DiffXpbdError("Truss requires >= 2 nodes and >= 1 edge")
    inv_mass = [0.0 if i in pin_set else 1.0 for i in range(n_v)]
    target_mask = [0.0 if i in pin_set else 1.0 for i in range(n_v)]
    rl0 = [max(1e-4, math.sqrt(sum((design[i][c] - design[j][c]) ** 2 for c in range(3)))) for i, j in e_l]
    rl, pos, theta = list(rl0), [list(p) for p in design], math.log(max(float(compliance), 1e-8))
    m_rl, v_rl, m_th, v_th = [0.0] * n_e, [0.0] * n_e, 0.0, 0.0
    m_pin, v_pin = {i: [0.0, 0.0, 0.0] for i in pin_set}, {i: [0.0, 0.0, 0.0] for i in pin_set}
    free = [i for i in range(n_v) if i not in pin_set]

    def _sag(f_pos):
        return math.sqrt(sum((f_pos[i][2] - design[i][2]) ** 2 for i in free) / len(free)) if free else 0.0

    initial_sag = initial_loss = best = None
    last_backend = "PYTHON"
    for step in range(1, max(1, int(steps)) + 1):
        comp = math.exp(theta)
        ev = eval_diff_xpbd(pos, inv_mass, e_l, rl, compliance=comp, gravity_z=gravity_z, floor_z=floor_z, damping=damping, dt=dt, substeps=substeps, solver_iters=solver_iters, target_pos=design, target_mask=target_mask, backend=backend, environ=environ)
        sag, loss, last_backend = _sag(ev["final_pos"]), ev["loss"], ev["backend"]
        if initial_sag is None: initial_sag, initial_loss = sag, loss
        if best is None or loss < best[0]:
            best = (loss, sag, list(rl), [list(p) for p in pos], [list(p) for p in ev["final_pos"]])
        theta, m_th, v_th = _adam_step(theta, ev["grad_compliance"] * comp, m_th, v_th, step, float(lr) * 2.0, -16.0, 2.0)
        for e, g in enumerate(ev["grad_rest_lengths"]):
            rl[e], m_rl[e], v_rl[e] = _adam_step(rl[e], g, m_rl[e], v_rl[e], step, float(lr), 0.65 * rl0[e], 1.35 * rl0[e])
        gp = ev["grad_init_pos"]
        for i in pin_set:
            for c in range(3):
                pos[i][c], m_pin[i][c], v_pin[i][c] = _adam_step(pos[i][c], gp[i][c], m_pin[i][c], v_pin[i][c], step, float(lr) * 0.5)

    comp_f = math.exp(theta)
    ev_f = eval_diff_xpbd(pos, inv_mass, e_l, rl, compliance=comp_f, gravity_z=gravity_z, floor_z=floor_z, damping=damping, dt=dt, substeps=substeps, solver_iters=solver_iters, target_pos=design, target_mask=target_mask, backend=backend, environ=environ)
    if ev_f["loss"] < best[0]:
        best = (ev_f["loss"], _sag(ev_f["final_pos"]), list(rl), [list(p) for p in pos], [list(p) for p in ev_f["final_pos"]], comp_f)
    final_loss, final_sag, solved_rl, solved_nodes, final_pos = best[:5]
    solved_comp_t = best[5] if len(best) > 5 else math.exp(theta)
    ms = (time.perf_counter() - t0) * 1000.0
    perf_flags.record_trace("jupiter_truss_stabilize", ms, extra={"initial_sag": round(initial_sag, 6), "final_sag": round(final_sag, 6), "backend": last_backend}, environ=environ)
    return {
        "initial_sag": float(initial_sag), "final_sag": float(final_sag),
        "initial_loss": float(initial_loss), "final_loss": float(final_loss),
        "solved_compliance": float(solved_comp_t),
        "solved_rest_lengths": solved_rl, "solved_nodes": solved_nodes, "final_pos": final_pos,
        "sag_reduction_ratio": float(initial_sag / max(final_sag, 1e-9)),
        "converged": bool(final_sag < initial_sag * 0.7 or final_sag < 1e-5),
        "backend": last_backend, "elapsed_ms": ms,
    }
