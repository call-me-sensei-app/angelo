# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-math solvers for Limb Twist Chains, Anisotropic Edge-Loop Weight Ramps & Corrective Bones (NO_NUMPY_OK).

Importable with zero ``bpy``, ``bmesh``, ``mathutils``, or ``numpy``. Uses NumPy opportunistically when available
for Jacobi-preconditioned Conjugate Gradient harmonic solves, with deterministic pure-Python SOR fallback.
"""

from __future__ import annotations

import heapq
import math
from collections import deque

from ...v330_domain_rig_anim_spec import validate_simple_driver_expr

MAX_EXPR_BYTES = 255
MIN_PRUNE_WEIGHT = 1.0 / 255.0  # 8-bit GPU skinning quantization floor


# ---------------------------------------------------------------------------
# Basic vector & quaternion helpers (pure Python, zero mathutils dependency)
# ---------------------------------------------------------------------------

def v_add(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def v_sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def v_scale(a, s):
    return (a[0] * s, a[1] * s, a[2] * s)


def v_dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def v_cross(a, b):
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def v_len(a):
    return math.sqrt(a[0] * a[0] + a[1] * a[1] + a[2] * a[2])


def v_norm(a, fallback=(0.0, 1.0, 0.0)):
    n = v_len(a)
    if n <= 1e-12:
        return fallback
    return (a[0] / n, a[1] / n, a[2] / n)


def smoothstep(edge0, edge1, x):
    """Exact match to Blender's ``op_smoothstep`` (``expr_pylike_eval.cc:335``)."""
    denom = float(edge1) - float(edge0)
    if abs(denom) < 1e-15:
        return 1.0 if x >= edge1 else 0.0
    t = (float(x) - float(edge0)) / denom
    if t <= 0.0:
        return 0.0
    if t >= 1.0:
        return 1.0
    return t * t * (3.0 - 2.0 * t)


# ---------------------------------------------------------------------------
# Twist count & LBS radius retention formulas
# ---------------------------------------------------------------------------

def recommended_twist_count(design_twist_deg=80.0, radius_retention=0.97):
    """Minimum interval count M in [2, 6] keeping LBS midpoint radius >= ``radius_retention`` at ``design_twist_deg``."""
    tau = math.radians(max(1.0, min(175.0, float(design_twist_deg))))
    rho = max(0.5, min(0.999, float(radius_retention)))
    max_half_step = math.acos(rho)
    if max_half_step <= 1e-9:
        return 6
    m = int(math.ceil(tau / (2.0 * max_half_step)))
    return max(2, min(6, m))


def predicted_radius_retention(design_twist_deg=80.0, interval_count=3):
    """Minimum LBS cross-sectional radius fraction ``cos(tau / (2*M))`` for ``interval_count`` intervals."""
    tau = math.radians(abs(float(design_twist_deg)))
    m = max(1, int(interval_count))
    return float(math.cos(tau / (2.0 * m)))


def node_positions(twist_count, mode="DISTAL"):
    """Return ``(node_ts, twist_child_ts)`` for a segment with ``twist_count`` intervals.

    * ``DISTAL``: segment S sits at ``u=0``, N twist children sit at ``1/N .. N/N`` (total N+1 nodes).
    * ``PROXIMAL``: N twist children sit at ``0 .. (N-1)/N``, segment S sits at ``u=1`` (total N+1 nodes).
    * ``BOTH``: N+1 twist children span ``0 .. N/N``, segment S carries 0 weight in the limb span.
    """
    n = max(1, int(twist_count))
    m = str(mode or "DISTAL").upper()
    all_ts = tuple(i / float(n) for i in range(n + 1))
    if m == "PROXIMAL":
        return all_ts, all_ts[:-1]
    if m == "BOTH":
        return all_ts, all_ts
    return all_ts, all_ts[1:]


# ---------------------------------------------------------------------------
# C simple-expression formatting & driver expression generators
# ---------------------------------------------------------------------------

def format_driver_const(value, decimals=6):
    """Format a finite float for Blender's C simple-expression evaluator without scientific notation."""
    val = float(value)
    if not math.isfinite(val):
        raise ValueError(f"Non-finite driver constant: {value!r}")
    if abs(val) < 0.5 * (10.0 ** (-decimals)):
        return "0"
    text = f"{val:.{decimals}f}".rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


def _ensure_valid_simple_expr(expr, var_names):
    if len(expr.encode("utf-8")) > MAX_EXPR_BYTES:
        raise ValueError(f"Driver expression exceeds {MAX_EXPR_BYTES} bytes ({len(expr)} bytes): {expr}")
    validate_simple_driver_expr(expr, var_names=var_names)
    return expr


def build_twist_driver_expr(t_k, mode="DISTAL", *, child_aligned=True, child_axis_in_c=(0.0, 1.0, 0.0)):
    """Return ``(expression, var_names)`` for a twist bone at normalized position ``t_k in [0, 1]``.

    Relative to parent ``P``, twist bone ``k`` (child of segment ``S``) achieves:
    * ``DISTAL`` (``S`` at u=0, child ``C`` carries twist): ``theta_k = t_k * tau_out``
    * ``PROXIMAL`` (``S`` at u=1, ``S`` carries twist): ``theta_k = -(1 - t_k) * tau_in``
    * ``BOTH`` (twist children span [0, 1], ``S`` unweighted): ``theta_k = t_k * tau_out - (1 - t_k) * tau_in``
    """
    t = max(0.0, min(1.0, float(t_k)))
    m = str(mode or "DISTAL").upper()
    c_out = t if m in ("DISTAL", "BOTH") else 0.0
    c_in = (1.0 - t) if m in ("PROXIMAL", "BOTH") else 0.0

    parts = []
    used_vars = []
    if c_out > 1e-7:
        k_out = format_driver_const(c_out)
        if child_aligned:
            parts.append("to" if k_out == "1" else f"{k_out}*to")
            used_vars.append("to")
        else:
            ax, ay, az = v_norm(child_axis_in_c)
            terms = []
            for coeff, vn in ((ax, "x"), (ay, "y"), (az, "z")):
                if abs(coeff) >= 1e-6:
                    cf = format_driver_const(coeff)
                    if cf == "1":
                        terms.append(vn)
                    elif cf == "-1":
                        terms.append(f"-{vn}")
                    else:
                        terms.append(f"{cf}*{vn}")
            if not terms:
                terms = ["y"]
            dot_expr = terms[0]
            for tm in terms[1:]:
                dot_expr += tm if tm.startswith("-") else ("+" + tm)
            scale2 = format_driver_const(2.0 * c_out)
            proj = f"atan2(({dot_expr})*w,w*w)"
            parts.append(proj if scale2 == "1" else f"{scale2}*{proj}")
            used_vars.extend(["w", "x", "y", "z"])

    if c_in > 1e-7:
        k_in = format_driver_const(c_in)
        term = "ti" if k_in == "1" else f"{k_in}*ti"
        parts.append(f"-{term}")
        used_vars.append("ti")

    if not parts:
        expr = "0"
    else:
        expr = parts[0]
        for p in parts[1:]:
            expr += p if p.startswith("-") else ("+" + p)
    dedup_vars = tuple(dict.fromkeys(used_vars))
    return _ensure_valid_simple_expr(expr, dedup_vars), dedup_vars


def _format_bilinear_dot(nx, nz, decimals=5):
    """Build compact ``NX*(x*y-w*z)+NZ*(y*z+w*x)`` dropping near-zero components."""
    terms = []
    if abs(nx) >= 1e-5:
        cf = format_driver_const(nx, decimals=decimals)
        if cf == "1":
            terms.append("(x*y-w*z)")
        elif cf == "-1":
            terms.append("-(x*y-w*z)")
        else:
            terms.append(f"{cf}*(x*y-w*z)")
    if abs(nz) >= 1e-5:
        cf = format_driver_const(nz, decimals=decimals)
        if cf == "1":
            terms.append("(y*z+w*x)")
        elif cf == "-1":
            terms.append("-(y*z+w*x)")
        else:
            terms.append(f"{cf}*(y*z+w*x)")
    if not terms:
        return "0"
    out = terms[0]
    for tm in terms[1:]:
        out += tm if tm.startswith("-") else ("+" + tm)
    return out


def build_planar_trigger_expr(
    n_c,
    a0_rad,
    a1_rad,
    *,
    out_of_plane_k=None,
    gate_outer=0.7,
    gate_inner=0.4,
    scale_coeff=None,
    base_offset=None,
):
    """Build roll-, twist-, and sign-flip-invariant PLANAR trigger C simple expression (<=255 bytes).

    Measures signed bend angle of child bone ``+Y`` in the plane spanned by ``(Y, n_c)``:
    ``atan2(NX*(x*y-w*z) + NZ*(y*z+w*x), 0.5-x*x-z*z)`` with ``smoothstep(A0, A1, ...)``.
    """
    a0, a1 = float(a0_rad), float(a1_rad)
    if a0 < 0.05:
        raise ValueError(f"PLANAR trigger requires a0_rad >= 0.05 for strict rest identity, got {a0:.4f}")
    if a1 <= a0 + 1e-3:
        raise ValueError(f"PLANAR trigger requires a1_rad > a0_rad, got [{a0:.4f}, {a1:.4f}]")
    nx, ny, nz = float(n_c[0]), float(n_c[1]), float(n_c[2])
    if abs(ny) > 0.25:
        raise ValueError(f"PLANAR bend direction must lie near XZ plane (|y| <= 0.25), got y={ny:.4f}")
    mag = math.hypot(nx, nz)
    if mag < 1e-6:
        raise ValueError("PLANAR bend direction has zero XZ projection")
    nx, nz = nx / mag, nz / mag

    s_a0 = format_driver_const(a0, decimals=5)
    s_a1 = format_driver_const(a1, decimals=5)
    num = _format_bilinear_dot(nx, nz, decimals=5)
    w_expr = f"smoothstep({s_a0},{s_a1},atan2({num},0.5-x*x-z*z))"

    if out_of_plane_k is not None:
        kx, ky, kz = float(out_of_plane_k[0]), float(out_of_plane_k[1]), float(out_of_plane_k[2])
        kmag = math.hypot(kx, kz)
        if kmag > 1e-6:
            kx, kz = kx / kmag, kz / kmag
            k_dot = _format_bilinear_dot(kx, kz, decimals=4)
            go = format_driver_const(gate_outer, decimals=3)
            gi = format_driver_const(gate_inner, decimals=3)
            w_expr = f"{w_expr}*smoothstep({go},{gi},abs(2*({k_dot})))"

    expr = _wrap_driver_output(w_expr, scale_coeff=scale_coeff, base_offset=base_offset)
    var_names = ("w", "x", "y", "z")
    return _ensure_valid_simple_expr(expr, var_names), var_names


def build_cone_trigger_expr(
    t_c,
    outer_rad,
    inner_rad,
    *,
    scale_coeff=None,
    base_offset=None,
):
    """Build roll-, twist-, and sign-flip-invariant CONE direction trigger C simple expression (<=255 bytes).

    Triggers as child bone ``+Y`` rotates into cone around target unit vector ``t_c`` in child rest space.
    Requires ``t_y <= cos(outer_rad) - 0.02`` so rest pose ``q = (1, 0, 0, 0)`` evaluates identically to 0.
    """
    tx, ty, tz = v_norm(t_c)
    outer, inner = float(outer_rad), float(inner_rad)
    if outer <= inner + 1e-3:
        raise ValueError(f"CONE trigger requires outer_rad > inner_rad, got outer={outer:.4f}, inner={inner:.4f}")
    c0 = math.cos(outer)
    c1 = math.cos(inner)
    if ty > c0 - 0.02:
        raise ValueError(
            f"CONE trigger violates rest identity: t_y={ty:.4f} must be <= cos(outer)-0.02 ({c0 - 0.02:.4f})"
        )

    xz_dot = _format_bilinear_dot(tx, tz, decimals=5)
    parts = []
    if xz_dot != "0":
        parts.append(f"2*({xz_dot})")
    if abs(ty) >= 1e-5:
        cf_ty = format_driver_const(ty, decimals=5)
        if cf_ty == "1":
            parts.append("(1-2*(x*x+z*z))")
        elif cf_ty == "-1":
            parts.append("-(1-2*(x*x+z*z))")
        else:
            parts.append(f"{cf_ty}*(1-2*(x*x+z*z))")
    cos_expr = parts[0] if parts else "0"
    for p in parts[1:]:
        cos_expr += p if p.startswith("-") else ("+" + p)
    s_c0 = format_driver_const(c0, decimals=5)
    s_c1 = format_driver_const(c1, decimals=5)
    w_expr = f"smoothstep({s_c0},{s_c1},{cos_expr})"
    expr = _wrap_driver_output(w_expr, scale_coeff=scale_coeff, base_offset=base_offset)
    var_names = ("w", "x", "y", "z")
    return _ensure_valid_simple_expr(expr, var_names), var_names


def _wrap_driver_output(w_expr, *, scale_coeff=None, base_offset=None):
    expr = w_expr
    if scale_coeff is not None:
        sc = format_driver_const(scale_coeff, decimals=5)
        if sc == "0":
            expr = "0"
        elif sc == "-1":
            expr = f"-({expr})"
        elif sc != "1":
            expr = f"{sc}*{expr}"
    if base_offset is not None:
        bo = format_driver_const(base_offset, decimals=5)
        if bo != "0":
            if expr == "0":
                expr = bo
            elif expr.startswith("-"):
                expr = f"{bo}{expr}"
            else:
                expr = f"{bo}+{expr}"
    return expr


def eval_quat_planar_trigger(q, n_c, a0_rad, a1_rad, *, out_of_plane_k=None, gate_outer=0.7, gate_inner=0.4):
    """Pure-Python reference evaluator for ``build_planar_trigger_expr`` (for host verification)."""
    w, x, y, z = (float(c) for c in q)
    nx, nz = float(n_c[0]), float(n_c[2])
    mag = math.hypot(nx, nz)
    nx, nz = nx / mag, nz / mag
    angle = math.atan2(nx * (x * y - w * z) + nz * (y * z + w * x), 0.5 - x * x - z * z)
    val = smoothstep(a0_rad, a1_rad, angle)
    if out_of_plane_k is not None:
        kx, kz = float(out_of_plane_k[0]), float(out_of_plane_k[2])
        kmag = math.hypot(kx, kz)
        if kmag > 1e-6:
            kx, kz = kx / kmag, kz / kmag
            oop = abs(2.0 * (kx * (x * y - w * z) + kz * (y * z + w * x)))
            val *= smoothstep(gate_outer, gate_inner, oop)
    return val


def eval_quat_cone_trigger(q, t_c, outer_rad, inner_rad):
    """Pure-Python reference evaluator for ``build_cone_trigger_expr`` (for host verification)."""
    w, x, y, z = (float(c) for c in q)
    tx, ty, tz = v_norm(t_c)
    vx = 2.0 * (x * y - w * z)
    vy = 1.0 - 2.0 * (x * x + z * z)
    vz = 2.0 * (y * z + w * x)
    dot_val = tx * vx + ty * vy + tz * vz
    return smoothstep(math.cos(outer_rad), math.cos(inner_rad), dot_val)


# ---------------------------------------------------------------------------
# Anisotropic positive-weight harmonic Laplace solver (coil-spring scalar u)
# ---------------------------------------------------------------------------

def _spatial_weld_pairs(coords, tol):
    """Return pairs ``(i, j)`` of local vertices coincident within ``tol`` (FBX hard-edge / UV-seam welding)."""
    if tol <= 0.0 or len(coords) < 2:
        return []
    inv = 1.0 / tol
    buckets = {}
    pairs = []
    for i, (x, y, z) in enumerate(coords):
        cx, cy, cz = int(math.floor(x * inv)), int(math.floor(y * inv)), int(math.floor(z * inv))
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    for j in buckets.get((cx + dx, cy + dy, cz + dz), ()):
                        qx, qy, qz = coords[j]
                        if (x - qx) ** 2 + (y - qy) ** 2 + (z - qz) ** 2 <= tol * tol:
                            pairs.append((j, i))
        buckets.setdefault((cx, cy, cz), []).append(i)
    return pairs


def _anisotropic_edge_weight(pa, pb, axis_hat, kappa, eta2):
    """Positive inverse-anisotropic-length weight: circumferential edges are ``kappa`` times stiffer."""
    ex, ey, ez = pb[0] - pa[0], pb[1] - pa[1], pb[2] - pa[2]
    ea = ex * axis_hat[0] + ey * axis_hat[1] + ez * axis_hat[2]
    cx = ex - ea * axis_hat[0]
    cy = ey - ea * axis_hat[1]
    cz = ez - ea * axis_hat[2]
    ec2 = cx * cx + cy * cy + cz * cz
    return 1.0 / math.sqrt(ea * ea + ec2 / (kappa * kappa) + eta2)


def _solve_harmonic_numpy(n_loc, src, dst, w_edge, fixed_mask, u_init, max_iterations, tolerance):
    import numpy as np

    u = np.asarray(u_init, dtype=np.float64).copy()
    free = np.flatnonzero(~fixed_mask)
    if len(free) == 0:
        return u.tolist(), True, 0, 0.0

    src_a = np.asarray(src, dtype=np.int64)
    dst_a = np.asarray(dst, dtype=np.int64)
    w_a = np.asarray(w_edge, dtype=np.float64)
    # Build undirected edge list (both directions)
    es = np.concatenate([src_a, dst_a])
    ed = np.concatenate([dst_a, src_a])
    ew = np.concatenate([w_a, w_a])

    diag = np.bincount(ed, weights=ew, minlength=n_loc)
    # Map full indices -> free indices (-1 for fixed)
    free_idx = np.full(n_loc, -1, dtype=np.int64)
    free_idx[free] = np.arange(len(free), dtype=np.int64)
    nf = len(free)

    # Right-hand side b_I = -L_IB * u_B = sum_{j in B} w_ij * u_j
    is_ib = (~fixed_mask[ed]) & fixed_mask[es]
    rhs = np.bincount(free_idx[ed[is_ib]], weights=ew[is_ib] * u[es[is_ib]], minlength=nf)

    # Interior-interior edges for L_II * x
    is_ii = (~fixed_mask[ed]) & (~fixed_mask[es])
    ii_src = free_idx[es[is_ii]]
    ii_dst = free_idx[ed[is_ii]]
    ii_w = ew[is_ii]
    d_free = np.maximum(diag[free], 1e-15)
    inv_d = 1.0 / d_free

    def matvec(vec):
        out = d_free * vec
        if len(ii_dst):
            out -= np.bincount(ii_dst, weights=ii_w * vec[ii_src], minlength=nf)
        return out

    x = u[free].copy()
    r = rhs - matvec(x)
    b_norm = float(np.linalg.norm(rhs))
    scale_ref = max(b_norm, 1.0)
    res_rel = float(np.linalg.norm(r)) / scale_ref
    if res_rel < tolerance:
        u[free] = np.clip(x, 0.0, 1.0)
        return u.tolist(), True, 0, res_rel

    z = inv_d * r
    p = z.copy()
    rz_old = float(np.dot(r, z))
    budget = max(1, int(max_iterations))
    converged = False
    iters = 0
    for iters in range(1, budget + 1):
        ap = matvec(p)
        denom = float(np.dot(p, ap))
        if denom <= 1e-30:
            break
        alpha = rz_old / denom
        x += alpha * p
        r -= alpha * ap
        res_rel = float(np.linalg.norm(r)) / scale_ref
        if res_rel < tolerance:
            converged = True
            break
        z = inv_d * r
        rz_new = float(np.dot(r, z))
        if abs(rz_old) <= 1e-30:
            break
        p = z + (rz_new / rz_old) * p
        rz_old = rz_new

    u[free] = np.clip(x, 0.0, 1.0)
    return u.tolist(), converged, iters, float(res_rel)


def _solve_harmonic_python_sor(n_loc, adj, fixed_mask, u_init, max_iterations, tolerance):
    """Pure-Python Gauss-Seidel SOR (omega=1.7) solver for ``NO_NUMPY_OK`` environments."""
    u = list(u_init)
    free = [i for i in range(n_loc) if not fixed_mask[i] and adj[i]]
    if not free:
        return u, True, 0, 0.0

    diag_inv = [0.0] * n_loc
    for i in free:
        s = sum(w for _, w in adj[i])
        diag_inv[i] = (1.0 / s) if s > 1e-15 else 0.0

    omega = 1.7
    budget = max(20, int(max_iterations))
    sor_tol = max(float(tolerance), 1e-6)
    converged = False
    rel_res = 0.0
    iters = 0
    for iters in range(1, budget + 1):
        max_delta = 0.0
        for i in free:
            inv_d = diag_inv[i]
            if inv_d <= 0.0:
                continue
            target = sum(w * u[j] for j, w in adj[i]) * inv_d
            nxt = u[i] + omega * (target - u[i])
            if nxt < 0.0:
                nxt = 0.0
            elif nxt > 1.0:
                nxt = 1.0
            d = abs(nxt - u[i])
            if d > max_delta:
                max_delta = d
            u[i] = nxt
        if max_delta < sor_tol * 0.5 or iters == budget:
            # Verify true discrete harmonic relative residual ||L_II u + L_IB u_B|| / max(||b||, 1)
            res_sq = 0.0
            rhs_sq = 0.0
            for i in free:
                inv_d = diag_inv[i]
                if inv_d <= 0.0:
                    continue
                d_ii = 1.0 / inv_d
                r_i = d_ii * u[i]
                b_i = 0.0
                for j, w in adj[i]:
                    r_i -= w * u[j]
                    if fixed_mask[j]:
                        b_i += w * u[j]
                res_sq += r_i * r_i
                rhs_sq += b_i * b_i
            rel_res = math.sqrt(res_sq) / max(math.sqrt(rhs_sq), 1.0)
            if rel_res < max(float(tolerance), 1e-4) or max_delta < 1e-9:
                converged = True
                break
    return u, converged, iters, float(rel_res)


def solve_anisotropic_harmonic_u(
    positions,
    edges,
    head,
    tail,
    region_indices=None,
    *,
    anisotropy=6.0,
    solver="AUTO",
    max_iterations=400,
    tolerance=1e-6,
    ring_snap=False,
    quad_ratio=0.0,
):
    """Compute monotonic coil-spring parameter ``u in [0, 1]`` on limb vertices via anisotropic Laplace solve.

    * Circumferential edges (perpendicular to ``tail - head``) are ``anisotropy`` times stiffer than axial edges.
    * Coincident UV/hard-edge split vertices (``< 1e-6 * L``) are welded via virtual edges so seams stay coherent.
    * Only connected components touching BOTH ``a <= 0`` and ``a >= 1`` solve harmonically; disconnected islands
      (cuffs, buttons, floating sleeves) cleanly fall back to clamped axial projection ``clamp(a, 0, 1)``.
    * Returns ``{u_by_vertex, converged, iterations, residual, solver_used, harmonic_components, fallback_components,
      welded_pairs}``.
    """
    n_total = len(positions)
    if n_total == 0:
        return {
            "u_by_vertex": {}, "converged": True, "iterations": 0, "residual": 0.0,
            "solver_used": "NONE", "harmonic_components": 0, "fallback_components": 0, "welded_pairs": 0,
        }

    axis_vec = v_sub(tail, head)
    length = v_len(axis_vec)
    if length < 1e-9:
        raise ValueError("Segment bone has near-zero length")
    d_hat = v_scale(axis_vec, 1.0 / length)
    kappa = max(1.0, float(anisotropy))
    eta2 = (1e-6 * length) ** 2

    if region_indices is None:
        reg = list(range(n_total))
    else:
        reg = sorted({int(i) for i in region_indices if 0 <= int(i) < n_total})
    n_loc = len(reg)
    if n_loc == 0:
        return {
            "u_by_vertex": {}, "converged": True, "iterations": 0, "residual": 0.0,
            "solver_used": "NONE", "harmonic_components": 0, "fallback_components": 0, "welded_pairs": 0,
        }

    g2l = {gi: li for li, gi in enumerate(reg)}
    loc_coords = [tuple(float(c) for c in positions[gi]) for gi in reg]
    axial = [v_dot(v_sub(p, head), d_hat) / length for p in loc_coords]
    u_axial = [0.0 if a <= 0.0 else (1.0 if a >= 1.0 else a) for a in axial]

    # Weld coincident UV/hard-edge split vertices via union-find into shared harmonic unknowns (exact seam_err == 0,
    # zero stiffness blowup for pure-Python SOR and NumPy CG!)
    weld_tol = max(1e-6, 1e-5 * length)
    weld_pairs = _spatial_weld_pairs(loc_coords, weld_tol)
    uf_parent = list(range(n_loc))

    def _uf_find(x):
        while uf_parent[x] != x:
            uf_parent[x] = uf_parent[uf_parent[x]]
            x = uf_parent[x]
        return x

    for la, lb in weld_pairs:
        ra, rb = _uf_find(la), _uf_find(lb)
        if ra != rb:
            if ra < rb:
                uf_parent[rb] = ra
            else:
                uf_parent[ra] = rb

    rep_to_compact = {}
    loc_to_c = [0] * n_loc
    c_coords_sum = []
    c_axial_sum = []
    c_counts = []
    for i in range(n_loc):
        r = _uf_find(i)
        ci = rep_to_compact.get(r)
        if ci is None:
            ci = len(rep_to_compact)
            rep_to_compact[r] = ci
            c_coords_sum.append([0.0, 0.0, 0.0])
            c_axial_sum.append(0.0)
            c_counts.append(0)
        loc_to_c[i] = ci
        p = loc_coords[i]
        c_coords_sum[ci][0] += p[0]
        c_coords_sum[ci][1] += p[1]
        c_coords_sum[ci][2] += p[2]
        c_axial_sum[ci] += axial[i]
        c_counts[ci] += 1

    n_c = len(rep_to_compact)
    c_coords = [(s[0] / cnt, s[1] / cnt, s[2] / cnt) for s, cnt in zip(c_coords_sum, c_counts)]
    c_axial = [s / cnt for s, cnt in zip(c_axial_sum, c_counts)]
    c_u_axial = [0.0 if a <= 0.0 else (1.0 if a >= 1.0 else a) for a in c_axial]

    # Collect interior region edges & compute anisotropic weights on merged cluster graph
    edge_w_map = {}
    for a_g, b_g in edges:
        la = g2l.get(int(a_g))
        lb = g2l.get(int(b_g))
        if la is None or lb is None:
            continue
        ca, cb = loc_to_c[la], loc_to_c[lb]
        if ca == cb:
            continue
        w = _anisotropic_edge_weight(loc_coords[la], loc_coords[lb], d_hat, kappa, eta2)
        key = (ca, cb) if ca < cb else (cb, ca)
        edge_w_map[key] = edge_w_map.get(key, 0.0) + w

    src, dst, weights = [], [], []
    adj = [[] for _ in range(n_c)]
    for (ca, cb), w in edge_w_map.items():
        src.append(ca)
        dst.append(cb)
        weights.append(w)
        adj[ca].append((cb, w))
        adj[cb].append((ca, w))

    # Boundary classification: strict Dirichlet a <= 0 -> 0.0, a >= 1 -> 1.0
    is_low = [a <= 0.0 for a in c_axial]
    is_high = [a >= 1.0 for a in c_axial]
    # If a limb patch sits strictly inside (0, 1) (e.g., cropped open sleeve), promote extreme 2% rings if wide enough
    if not any(is_low) and n_c >= 6:
        amin = min(c_axial)
        if amin < 0.25:
            is_low = [a <= amin + 0.02 for a in c_axial]
    if not any(is_high) and n_c >= 6:
        amax = max(c_axial)
        if amax > 0.75:
            is_high = [a >= amax - 0.02 for a in c_axial]

    # Connected components: solve harmonically ONLY on components touching both boundary sets
    comp_id = [-1] * n_c
    harm_verts = set()
    harm_comps = 0
    fallback_comps = 0
    for start in range(n_c):
        if comp_id[start] != -1:
            continue
        cid = harm_comps + fallback_comps
        q = deque([start])
        comp_id[start] = cid
        members = [start]
        has_lo = is_low[start]
        has_hi = is_high[start]
        while q:
            u_i = q.popleft()
            for nb, _w in adj[u_i]:
                if comp_id[nb] == -1:
                    comp_id[nb] = cid
                    members.append(nb)
                    if is_low[nb]:
                        has_lo = True
                    if is_high[nb]:
                        has_hi = True
                    q.append(nb)
        if has_lo and has_hi and len(members) >= 3:
            harm_comps += 1
            harm_verts.update(members)
        else:
            fallback_comps += 1

    u_c = list(c_u_axial)
    converged = True
    iters = 0
    residual = 0.0
    solver_used = "AXIAL_FALLBACK"

    if harm_verts:
        fixed_mask = [(i not in harm_verts) or is_low[i] or is_high[i] for i in range(n_c)]
        # Preserve exact linear continuation c_u_axial[i] on cropped boundary rings (0.0 for a<=0, 1.0 for a>=1)
        u_init = [float(c_u_axial[i]) for i in range(n_c)]
        choice = str(solver or "AUTO").upper()
        use_np = False
        if choice in ("AUTO", "NUMPY"):
            try:
                import numpy as _np  # noqa: F401
                use_np = True
            except ImportError:
                if choice == "NUMPY":
                    raise RuntimeError("NUMPY solver requested but numpy is not available")
                use_np = False
        if use_np:
            import numpy as np
            u_c, converged, iters, residual = _solve_harmonic_numpy(
                n_c, src, dst, weights, np.asarray(fixed_mask, dtype=bool), u_init, max_iterations, tolerance,
            )
            solver_used = "NUMPY_CG"
        else:
            u_c, converged, iters, residual = _solve_harmonic_python_sor(
                n_c, adj, fixed_mask, u_init, max_iterations, tolerance,
            )
            solver_used = "PYTHON_SOR"

    # Optional circumferential ring snap on quad-dominant limbs (>= 90% quads)
    if ring_snap and float(quad_ratio) >= 0.90 and harm_verts:
        u_c = _snap_circumferential_rings(c_coords, adj, d_hat, u_c, harm_verts, is_low, is_high)

    u_out = [float(u_c[loc_to_c[i]]) for i in range(n_loc)]

    return {
        "u_by_vertex": {reg[i]: float(u_out[i]) for i in range(n_loc)},
        "converged": bool(converged),
        "iterations": int(iters),
        "residual": float(residual),
        "solver_used": solver_used,
        "harmonic_components": int(harm_comps),
        "fallback_components": int(fallback_comps),
        "welded_pairs": int(len(weld_pairs)),
    }


def _snap_circumferential_rings(coords, adj, d_hat, u_vals, harm_verts, is_low, is_high):
    """Group strongly circumferential edge rings (|e·d̂| / |e| < 0.25) and average ``u`` per ring."""
    n = len(u_vals)
    visited = [False] * n
    out = list(u_vals)
    for start in range(n):
        if visited[start] or start not in harm_verts or is_low[start] or is_high[start]:
            continue
        ring = [start]
        visited[start] = True
        q = deque([start])
        while q:
            i = q.popleft()
            pi = coords[i]
            for j, _w in adj[i]:
                if visited[j] or j not in harm_verts or is_low[j] or is_high[j]:
                    continue
                e = v_sub(coords[j], pi)
                el = v_len(e)
                if el > 1e-12 and abs(v_dot(e, d_hat)) / el < 0.25 and abs(u_vals[j] - u_vals[i]) < 0.08:
                    visited[j] = True
                    ring.append(j)
                    q.append(j)
        if len(ring) >= 3:
            mean_u = sum(u_vals[idx] for idx in ring) / len(ring)
            for idx in ring:
                out[idx] = mean_u
    return out


# ---------------------------------------------------------------------------
# 2-node partition-of-unity basis & chain-aware max-influence capping
# ---------------------------------------------------------------------------

def eval_partition_basis(u, node_ts, *, basis="LINEAR", seam_half_width=None):
    """Evaluate 2-node partition-of-unity weights over sorted ``node_ts`` (at most 2 non-zero entries).

    * ``LINEAR``: exact linear hats reproducing ``sum(B_j * t_j) == u`` (minimum peak twist shear).
    * ``SMOOTHSTEP``: C1 smoothstep ``v^2 * (3 - 2*v)`` per interval (recommended for N <= 2).
    * ``seam_half_width`` (float > 0, Rigify B-bone ``SEAM`` mode): holds 1.0 on each segment interior and
      smoothly transitions across ``±seam_half_width`` around the midpoint between consecutive ``node_ts``.
    """
    m = len(node_ts)
    if m == 0:
        return ()
    if m == 1:
        return ((0, 1.0),)

    u_clamped = 0.0 if u <= node_ts[0] else (1.0 if u >= node_ts[-1] else float(u))
    if u_clamped <= node_ts[0]:
        return ((0, 1.0),)
    if u_clamped >= node_ts[-1]:
        return ((m - 1, 1.0),)

    # Find interval [node_ts[k], node_ts[k+1]]
    k = 0
    for idx in range(m - 1):
        if node_ts[idx] <= u_clamped <= node_ts[idx + 1]:
            k = idx
            break
    t0, t1 = float(node_ts[k]), float(node_ts[k + 1])
    span = t1 - t0
    if span <= 1e-12:
        return ((k, 1.0),)

    if seam_half_width is not None and float(seam_half_width) > 0.0:
        mid = 0.5 * (t0 + t1)
        hw = min(float(seam_half_width), 0.5 * span)
        if u_clamped <= mid - hw:
            return ((k, 1.0),)
        if u_clamped >= mid + hw:
            return ((k + 1, 1.0),)
        frac = smoothstep(mid - hw, mid + hw, u_clamped)
    else:
        nu = (u_clamped - t0) / span
        frac = (nu * nu * (3.0 - 2.0 * nu)) if str(basis or "LINEAR").upper() == "SMOOTHSTEP" else nu

    w0 = 1.0 - frac
    w1 = frac
    out = []
    if w0 > 1e-9:
        out.append((k, w0))
    if w1 > 1e-9:
        out.append((k + 1, w1))
    return tuple(out)


def chain_aware_cap_weights(vw_row, chains=(), *, max_influences=4, protected=(), min_weight=MIN_PRUNE_WEIGHT):
    """Enforce ``len <= max_influences`` without dropping a twist chain node mid-limb or breaking normalization.

    1. Drop negligible noise below ``1e-7`` first.
    2. While ``len > max_influences``: fold the smaller node of any multi-active twist chain into its larger
       sibling (preserving total chain share ``S_F``!).
    3. Keep ``protected`` bones when possible, then top-K by weight.
    4. Prune sub-``min_weight`` (default ``1/255``) dust unless it would empty the vertex, then renormalize to 1.0.
    """
    k_cap = max(1, int(max_influences))
    d = {b: float(w) for b, w in vw_row.items() if float(w) > 1e-7}
    if not d:
        return {}

    prot = set(protected)
    # Step 1: prune sub-min_weight dust first so negligible noise never forces unnecessary chain folding (Opus P2-8)
    if min_weight > 0.0 and len(d) > 1:
        tot_pre = sum(d.values())
        if tot_pre > 1e-12:
            pruned_pre = {b: w for b, w in d.items() if (w / tot_pre) >= min_weight}
            if pruned_pre:
                d = pruned_pre

    # Step 2: fold multi-node twist chains only if vertex STILL exceeds influence cap
    if len(d) > k_cap and chains:
        for chain in chains:
            if len(d) <= k_cap:
                break
            unique_chain = list(dict.fromkeys(chain))
            active = sorted(((d[b], b) for b in unique_chain if b in d), reverse=True)
            while len(active) > 1 and len(d) > k_cap:
                small_w, small_b = active.pop()
                big_w, big_b = active[0]
                d[big_b] = big_w + small_w
                del d[small_b]
                active[0] = (d[big_b], big_b)

    # Step 2: top-K cut with preference for protected influences
    if len(d) > k_cap:
        # Never let a tiny protected weight displace a dominant bone (>= 2x larger)
        by_weight = sorted(d.items(), key=lambda kv: (kv[1], kv[0]), reverse=True)
        kept = []
        for b, w in by_weight:
            if len(kept) < k_cap:
                kept.append((b, w))
            elif b in prot and w >= 0.05:
                # Replace smallest non-protected kept bone if present
                for idx in range(len(kept) - 1, -1, -1):
                    if kept[idx][0] not in prot and kept[idx][1] < w * 2.0:
                        kept[idx] = (b, w)
                        break
        d = dict(kept)

    # Step 3: prune below 8-bit quantization floor (1/255) if non-empty remains
    if min_weight > 0.0 and len(d) > 1:
        tot0 = sum(d.values())
        if tot0 > 1e-12:
            pruned = {b: w for b, w in d.items() if (w / tot0) >= min_weight}
            if pruned:
                d = pruned

    tot = sum(d.values())
    if tot <= 1e-12:
        return {}
    return {b: w / tot for b, w in d.items()}


# ---------------------------------------------------------------------------
# Geodesic donor-only corrective weight carving
# ---------------------------------------------------------------------------

def compute_corrective_carve_weights(
    positions,
    normals,
    edges,
    anchor,
    push_dir,
    joint_axes,
    radii,
    donor_weights,
    *,
    max_carve=0.85,
    geodesic_scale=1.6,
    hemisphere_cos=-0.2,
):
    """Compute localized corrective carve fractions ``{vid: phi}`` strictly inside donor-weighted geodesic patch.

    * ``joint_axes``: ``(ax_axial, ax_tangential, ax_depth)`` orthonormal unit vectors in armature rest space.
    * ``radii``: ``(r_axial, r_tangential, r_depth)`` positive ellipsoid semi-axes.
    * ``donor_weights``: ``{vid: w_donor}`` for vertices with ``w_donor > 0``.
    * Returns ``{vid: phi}`` where ``w_corrective = phi * w_donor`` and ``w_donor_new = (1 - phi) * w_donor``.
    """
    if not donor_weights or not positions:
        return {}
    p_dir = v_norm(push_dir)
    ax0, ax1, ax2 = (v_norm(joint_axes[0]), v_norm(joint_axes[1]), v_norm(joint_axes[2]))
    r0, r1, r2 = (max(1e-5, float(radii[0])), max(1e-5, float(radii[1])), max(1e-5, float(radii[2])))
    max_geo = float(geodesic_scale) * max(r0, r1, r2)
    carve_cap = max(0.0, min(0.95, float(max_carve)))

    # Restrict subgraph to donor vertices (prevents leaking onto opposite limb or torso)
    donor_set = {int(vi) for vi, w in donor_weights.items() if float(w) > 1e-6}
    if not donor_set:
        return {}

    # Seed vertex: nearest donor vertex to anchor on the matching hemisphere
    seed_v = None
    best_d2 = float("inf")
    for vi in donor_set:
        p = positions[vi]
        if normals and v_dot(normals[vi], p_dir) <= hemisphere_cos:
            continue
        d = v_sub(p, anchor)
        d2 = v_dot(d, d)
        if d2 < best_d2:
            best_d2 = d2
            seed_v = vi
    if seed_v is None:
        # Relax hemisphere solely for seed selection if mesh normals are inverted/flat
        for vi in donor_set:
            d = v_sub(positions[vi], anchor)
            d2 = v_dot(d, d)
            if d2 < best_d2:
                best_d2 = d2
                seed_v = vi
    if seed_v is None or best_d2 > (max_geo * 1.5) ** 2:
        return {}

    # Build adjacency over donor subgraph + spatial UV/hard-edge seam weld (zero-length weld edges)
    adj = {vi: [] for vi in donor_set}
    for a, b in edges:
        ai, bi = int(a), int(b)
        if ai in adj and bi in adj and ai != bi:
            el = v_len(v_sub(positions[bi], positions[ai]))
            adj[ai].append((bi, el))
            adj[bi].append((ai, el))
    donor_list = sorted(donor_set)
    donor_coords = [positions[vi] for vi in donor_list]
    for la, lb in _spatial_weld_pairs(donor_coords, max(1e-6, 1e-5 * max_geo)):
        va, vb = donor_list[la], donor_list[lb]
        adj[va].append((vb, 0.0))
        adj[vb].append((va, 0.0))

    # Bounded Dijkstra up to max_geo
    g_dist = {seed_v: 0.0}
    pq = [(0.0, seed_v)]
    while pq:
        du, u = heapq.heappop(pq)
        if du > g_dist.get(u, float("inf")) + 1e-12 or du > max_geo:
            continue
        for nb, el in adj[u]:
            nd = du + el
            if nd <= max_geo and nd < g_dist.get(nb, float("inf")):
                g_dist[nb] = nd
                heapq.heappush(pq, (nd, nb))

    carved = {}
    for vi, gd in g_dist.items():
        if normals and v_dot(normals[vi], p_dir) <= hemisphere_cos:
            continue
        rel = v_sub(positions[vi], anchor)
        u0 = v_dot(rel, ax0) / r0
        u1 = v_dot(rel, ax1) / r1
        u2 = v_dot(rel, ax2) / r2
        rho = math.sqrt(u0 * u0 + u1 * u1 + u2 * u2)
        if rho >= 1.0:
            continue
        # Combine ellipsoidal smoothstep with soft geodesic boundary taper
        geo_taper = smoothstep(max_geo, 0.75 * max_geo, gd)
        phi = carve_cap * smoothstep(1.0, 0.0, rho) * geo_taper
        if phi > 1e-5:
            carved[vi] = phi
    return carved


# ---------------------------------------------------------------------------
# Pure-math quantitative deformation metrics (ring twist, linearity, radius, volume)
# ---------------------------------------------------------------------------

def _wrap_pi(angle):
    a = math.fmod(angle + math.pi, 2.0 * math.pi)
    if a <= 0.0:
        a += 2.0 * math.pi
    return a - math.pi


def compute_ring_twist_metrics(rest_pts, posed_pts, head, tail, u_vals, twist_rad, *, num_bins=8):
    """Measure coil-spring ring twist uniformity, linearity/monotonicity, and min cross-section radius retention.

    ``rest_pts``, ``posed_pts``: sequences of 3D points in segment-parent-relative (or aligned) rest space.
    ``u_vals``: sequence of ``u in [0, 1]`` for each vertex in the limb patch.
    """
    tau = float(twist_rad)
    abs_tau = abs(tau)
    axis_vec = v_sub(tail, head)
    length = v_len(axis_vec)
    if length < 1e-9 or not rest_pts or len(rest_pts) != len(posed_pts):
        return {
            "ring_uniformity": 0.0, "linearity_error": 0.0, "monotonic": True,
            "min_radius_retention": 1.0, "bins_evaluated": 0, "ring_means_deg": [],
        }
    d_hat = v_scale(axis_vec, 1.0 / length)
    # Build orthonormal frame (e1, e2, d_hat)
    ref = (1.0, 0.0, 0.0) if abs(d_hat[0]) < 0.8 else (0.0, 0.0, 1.0)
    e1 = v_norm(v_cross(ref, d_hat))
    e2 = v_cross(d_hat, e1)

    bins = [[] for _ in range(max(2, int(num_bins)))]
    nb = len(bins)
    for rp, pp, uv in zip(rest_pts, posed_pts, u_vals):
        if uv < 0.02 or uv > 0.98:
            continue
        r_rel = v_sub(rp, head)
        p_rel = v_sub(pp, head)
        rx, ry = v_dot(r_rel, e1), v_dot(r_rel, e2)
        px, py = v_dot(p_rel, e1), v_dot(p_rel, e2)
        r_rad = math.hypot(rx, ry)
        if r_rad < 1e-5 * length:
            continue
        p_rad = math.hypot(px, py)
        d_ang = _wrap_pi(math.atan2(py, px) - math.atan2(ry, rx))
        bi = min(nb - 1, max(0, int(uv * nb)))
        bins[bi].append((uv, d_ang, p_rad / r_rad))

    max_spread = 0.0
    max_lin_err = 0.0
    min_rad_ret = 1.0
    ring_means = []
    ring_us = []
    for bucket in bins:
        if len(bucket) < 3:
            continue
        angs = [it[1] for it in bucket]
        us = [it[0] for it in bucket]
        rads = [it[2] for it in bucket]
        mean_a = math.atan2(sum(math.sin(a) for a in angs), sum(math.cos(a) for a in angs))
        mean_u = sum(us) / len(us)
        # Slope-detrended circular spread around the ring (isolates circumferential non-uniformity from axial bin width)
        spread = max(abs(_wrap_pi(a - mean_a - (u - mean_u) * tau)) for u, a, _ in bucket)
        if abs_tau > 1e-4:
            max_spread = max(max_spread, spread / abs_tau)
            max_lin_err = max(max_lin_err, abs(_wrap_pi(mean_a - mean_u * tau)) / abs_tau)
        mean_rad = sum(rads) / len(rads)
        if mean_rad < min_rad_ret:
            min_rad_ret = mean_rad
        ring_means.append(mean_a)
        ring_us.append(mean_u)

    # Check monotonicity along limb in direction of tau
    sign = 1.0 if tau >= 0.0 else -1.0
    monotonic = True
    tol_mono = math.radians(1.5)
    for i in range(1, len(ring_means)):
        if sign * (ring_means[i] - ring_means[i - 1]) < -tol_mono:
            monotonic = False
            break

    return {
        "ring_uniformity": round(float(max_spread), 6),
        "linearity_error": round(float(max_lin_err), 6),
        "monotonic": bool(monotonic),
        "min_radius_retention": round(float(min_rad_ret), 6),
        "bins_evaluated": len(ring_means),
        "ring_means_deg": [round(math.degrees(a), 2) for a in ring_means],
    }


def signed_tetra_volume(vertices, triangles, center):
    """Signed volume enclosed by ``triangles`` relative to ``center`` (for joint volume retention)."""
    cx, cy, cz = float(center[0]), float(center[1]), float(center[2])
    acc = 0.0
    for i0, i1, i2 in triangles:
        a = vertices[i0]
        b = vertices[i1]
        c = vertices[i2]
        ax, ay, az = a[0] - cx, a[1] - cy, a[2] - cz
        bx, by, bz = b[0] - cx, b[1] - cy, b[2] - cz
        cx_, cy_, cz_ = c[0] - cx, c[1] - cy, c[2] - cz
        acc += ax * (by * cz_ - bz * cy_) - ay * (bx * cz_ - bz * cx_) + az * (bx * cy_ - by * cx_)
    return abs(acc) / 6.0


__all__ = (
    "MAX_EXPR_BYTES",
    "MIN_PRUNE_WEIGHT",
    "build_cone_trigger_expr",
    "build_planar_trigger_expr",
    "build_twist_driver_expr",
    "chain_aware_cap_weights",
    "compute_corrective_carve_weights",
    "compute_ring_twist_metrics",
    "eval_partition_basis",
    "eval_quat_cone_trigger",
    "eval_quat_planar_trigger",
    "format_driver_const",
    "node_positions",
    "predicted_radius_retention",
    "recommended_twist_count",
    "signed_tetra_volume",
    "smoothstep",
    "solve_anisotropic_harmonic_u",
    "v_add",
    "v_cross",
    "v_dot",
    "v_len",
    "v_norm",
    "v_scale",
    "v_sub",
)
