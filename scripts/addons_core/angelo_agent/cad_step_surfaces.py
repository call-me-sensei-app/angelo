# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""STEP analytic & NURBS surface tessellation (Cylinder, Cone, Sphere, Torus, B-Spline) with trim loops."""

import math
import re

from .cad_nurbs_eval import (
    _Vec3,
    _eval_nurbs_surface_pt,
    _fvals,
    _norm_knots,
    _split_step_args,
    _step_ref,
    _step_refs,
    eval_nurbs_surface,
)
from .cad_step_uv import (
    _project_periodic_loop_with_poles,
    _project_pt_to_bspline_uv,
    _tessellate_trimmed_uv_patch,
    _unwrap_periodic_u,
    _unwrap_periodic_uv,
)


def _axis_frame(entities, pts, dirs, pl_id):
    if pl_id not in entities or entities[pl_id][0] != "AXIS2_PLACEMENT_3D":
        return _Vec3((0, 0, 0)), _Vec3((1, 0, 0)), _Vec3((0, 1, 0)), _Vec3((0, 0, 1))
    args = _split_step_args(entities[pl_id][1])
    orig_id = _step_ref(args[1]) if len(args) > 1 else None
    z_id = _step_ref(args[2]) if len(args) > 2 else None
    x_id = _step_ref(args[3]) if len(args) > 3 else None
    orig = _Vec3(pts.get(orig_id, (0.0, 0.0, 0.0))) if orig_id is not None else _Vec3((0, 0, 0))
    z_ax = _Vec3(dirs.get(z_id, (0.0, 0.0, 1.0))).normalized() if z_id is not None else _Vec3((0, 0, 1))
    if z_ax.length <= 1e-9:
        z_ax = _Vec3((0, 0, 1))
    x_raw = _Vec3(dirs.get(x_id, (1.0, 0.0, 0.0))) if x_id is not None else z_ax.orthogonal()
    x_ax = x_raw - z_ax * x_raw.dot(z_ax)
    x_ax = x_ax.normalized() if x_ax.length > 1e-6 else z_ax.orthogonal().normalized()
    y_ax = z_ax.cross(x_ax).normalized()
    return orig, x_ax, y_ax, z_ax


def _expand_step_knots(mults, knots):
    out = []
    for m, k in zip(mults, knots):
        cnt = max(1, min(32, int(round(m))))
        out.extend([float(k)] * cnt)
    return out


def _parse_step_bspline_curve_data(body, pts):
    """Parse STEP B_SPLINE_CURVE_WITH_KNOTS arguments into (ctrl_pts, weights, knots, degree)."""
    args = _split_step_args(body)
    if len(args) < 3:
        return [], None, None, 3
    deg_vals = _fvals(args[1])
    deg = int(round(deg_vals[0])) if deg_vals else 3
    cp_ids = _step_refs(args[2])
    cpts = [pts[r] for r in cp_ids if r in pts]
    knots = None
    if len(args) >= 8:
        mults = _fvals(args[6])
        kvals = _fvals(args[7])
        if mults and len(mults) == len(kvals):
            knots = _expand_step_knots(mults, kvals)
    return cpts, None, knots, deg


def _parse_step_bspline_surface_data(body, pts):
    """Parse STEP B_SPLINE_SURFACE_WITH_KNOTS into (grid, weights, knots_u, knots_v, deg_u, deg_v)."""
    args = _split_step_args(body)
    deg_u = int(round(_fvals(args[1])[0])) if len(args) > 1 and _fvals(args[1]) else 3
    deg_v = int(round(_fvals(args[2])[0])) if len(args) > 2 and _fvals(args[2]) else 3
    cp_tok = args[3] if len(args) > 3 else body
    rows_m = re.findall(r"\(\s*(?:#\d+\s*,?\s*)+\)", cp_tok)
    grid = []
    for rm in rows_m:
        r_ids = _step_refs(rm)
        row = [pts[r] for r in r_ids if r in pts]
        if len(row) >= 2:
            grid.append(row)
    if len(grid) < 2 or not all(len(r) == len(grid[0]) for r in grid):
        return [], None, None, None, 1, 1
    knots_u = knots_v = None
    if len(args) >= 12:
        u_m, v_m = _fvals(args[8]), _fvals(args[9])
        u_k, v_k = _fvals(args[10]), _fvals(args[11])
        if u_m and len(u_m) == len(u_k):
            knots_u = _expand_step_knots(u_m, u_k)
        if v_m and len(v_m) == len(v_k):
            knots_v = _expand_step_knots(v_m, v_k)
    return grid, None, knots_u, knots_v, min(deg_u, len(grid) - 1), min(deg_v, len(grid[0]) - 1)


def _tessellate_step_curved_surface(surf_id, entities, pts, dirs, scale, segs,
                                    outer_loops_3d=None, inner_loops_3d=None,
                                    flip_winding=False, degree_angles=False):
    """Tessellate a single curved STEP surface, bounded by trim loops if provided."""
    if surf_id not in entities:
        return [], []
    etype, body = entities[surf_id]
    outer_loops_3d = outer_loops_3d or []
    inner_loops_3d = inner_loops_3d or []
    has_trims = bool(outer_loops_3d or inner_loops_3d)

    if etype == "CYLINDRICAL_SURFACE":
        args = _split_step_args(body)
        pl_id = _step_ref(args[1]) if len(args) > 1 else _step_ref(body)
        nums = _fvals(args[2] if len(args) > 2 else body)
        if pl_id is None or not nums:
            return [], []
        orig, xa, ya, za = _axis_frame(entities, pts, dirs, pl_id)
        r = abs(nums[-1]) * scale
        if r <= 1e-9:
            return [], []

        def _proj(p):
            d = _Vec3(p) - orig
            return (math.atan2(d.dot(ya), d.dot(xa)), d.dot(za))

        def _eval(u, v):
            pt = orig + (xa * math.cos(u) + ya * math.sin(u)) * r + za * v
            return (pt.x, pt.y, pt.z)

        outer_uvs = [_unwrap_periodic_u([_proj(p) for p in lp]) for lp in outer_loops_3d if lp]
        inner_uvs = [_unwrap_periodic_u([_proj(p) for p in lp]) for lp in inner_loops_3d if lp]
        h_def = max(r * 2.0, 0.1)
        return _tessellate_trimmed_uv_patch(
            _eval, outer_uvs, inner_uvs,
            u_periodic=True, v_periodic=False,
            base_segs_u=segs, base_segs_v=max(4, segs // 3) if has_trims else 1,
            flip_winding=flip_winding, default_v=(0.0, h_def),
        )

    if etype == "CONICAL_SURFACE":
        args = _split_step_args(body)
        pl_id = _step_ref(args[1]) if len(args) > 1 else _step_ref(body)
        r_nums = _fvals(args[2]) if len(args) > 2 else []
        a_nums = _fvals(args[3]) if len(args) > 3 else []
        if not r_nums or not a_nums:
            nums = _fvals(body)
            if len(nums) < 2:
                return [], []
            r_val, ang_val = nums[-2], nums[-1]
        else:
            r_val, ang_val = r_nums[-1], a_nums[-1]
        if pl_id is None:
            return [], []
        orig, xa, ya, za = _axis_frame(entities, pts, dirs, pl_id)
        r0 = abs(r_val) * scale
        half_ang = math.radians(ang_val) if degree_angles else ang_val
        if abs(half_ang) >= 0.5 * math.pi - 1e-4:
            return [], []
        tan_a = math.tan(half_ang)

        def _proj_cone(p):
            d = _Vec3(p) - orig
            dx, dy, dz = d.dot(xa), d.dot(ya), d.dot(za)
            return (math.atan2(dy, dx), dz, math.hypot(dx, dy))

        def _eval(u, v):
            rr = max(0.0, r0 + v * tan_a)
            pt = orig + (xa * math.cos(u) + ya * math.sin(u)) * rr + za * v
            return (pt.x, pt.y, pt.z)

        outer_uvs = [_project_periodic_loop_with_poles(lp, _proj_cone, rad_eps=max(1e-7, r0 * 1e-6)) for lp in outer_loops_3d if lp]
        inner_uvs = [_project_periodic_loop_with_poles(lp, _proj_cone, rad_eps=max(1e-7, r0 * 1e-6)) for lp in inner_loops_3d if lp]
        h_def = max(r0 * 2.0, 0.1)
        return _tessellate_trimmed_uv_patch(
            _eval, outer_uvs, inner_uvs,
            u_periodic=True, v_periodic=False,
            base_segs_u=segs, base_segs_v=max(4, segs // 3) if has_trims else 1,
            flip_winding=flip_winding, default_v=(0.0, h_def),
        )

    if etype == "SPHERICAL_SURFACE":
        args = _split_step_args(body)
        pl_id = _step_ref(args[1]) if len(args) > 1 else _step_ref(body)
        nums = _fvals(args[2] if len(args) > 2 else body)
        if pl_id is None or not nums:
            return [], []
        orig, xa, ya, za = _axis_frame(entities, pts, dirs, pl_id)
        r = abs(nums[-1]) * scale
        if r <= 1e-9:
            return [], []

        def _proj_sphere(p):
            d = _Vec3(p) - orig
            dx, dy, dz = d.dot(xa), d.dot(ya), d.dot(za)
            s_val = max(-1.0, min(1.0, dz / r))
            return (math.atan2(dy, dx), math.asin(s_val), math.hypot(dx, dy))

        def _eval(u, v):
            cv, sv = math.cos(v), math.sin(v)
            pt = orig + (xa * math.cos(u) + ya * math.sin(u)) * (r * cv) + za * (r * sv)
            return (pt.x, pt.y, pt.z)

        outer_uvs = [_project_periodic_loop_with_poles(lp, _proj_sphere, rad_eps=max(1e-7, r * 1e-6)) for lp in outer_loops_3d if lp]
        inner_uvs = [_project_periodic_loop_with_poles(lp, _proj_sphere, rad_eps=max(1e-7, r * 1e-6)) for lp in inner_loops_3d if lp]
        return _tessellate_trimmed_uv_patch(
            _eval, outer_uvs, inner_uvs,
            u_periodic=True, v_periodic=False,
            base_segs_u=segs, base_segs_v=max(8, segs // 2),
            flip_winding=flip_winding,
            default_v=(-0.5 * math.pi, 0.5 * math.pi),
            clamp_v=(-0.5 * math.pi, 0.5 * math.pi),
        )

    if etype == "TOROIDAL_SURFACE":
        args = _split_step_args(body)
        pl_id = _step_ref(args[1]) if len(args) > 1 else _step_ref(body)
        nums = _fvals(body)
        if pl_id is None or len(nums) < 2:
            return [], []
        orig, xa, ya, za = _axis_frame(entities, pts, dirs, pl_id)
        r_maj, r_min = abs(nums[-2]) * scale, abs(nums[-1]) * scale
        if r_min <= 1e-9:
            return [], []

        def _proj(p):
            d = _Vec3(p) - orig
            dx, dy, dz = d.dot(xa), d.dot(ya), d.dot(za)
            u = math.atan2(dy, dx)
            rad = math.hypot(dx, dy)
            v = math.atan2(dz, rad - r_maj)
            return (u, v)

        def _eval(u, v):
            rad_dir = xa * math.cos(u) + ya * math.sin(u)
            pt = orig + rad_dir * (r_maj + r_min * math.cos(v)) + za * (r_min * math.sin(v))
            return (pt.x, pt.y, pt.z)

        outer_uvs = [_unwrap_periodic_uv([_proj(p) for p in lp]) for lp in outer_loops_3d if lp]
        inner_uvs = [_unwrap_periodic_uv([_proj(p) for p in lp]) for lp in inner_loops_3d if lp]
        return _tessellate_trimmed_uv_patch(
            _eval, outer_uvs, inner_uvs,
            u_periodic=True, v_periodic=True,
            base_segs_u=segs, base_segs_v=max(10, segs // 2),
            flip_winding=flip_winding,
            default_v=(0.0, 2.0 * math.pi),
        )

    if etype in {"B_SPLINE_SURFACE_WITH_KNOTS", "B_SPLINE_SURFACE"}:
        grid, grid_w, knots_u, knots_v, deg_u, deg_v = _parse_step_bspline_surface_data(body, pts)
        if len(grid) < 2:
            return [], []
        nu, nv = len(grid), len(grid[0])
        pu, pv = max(1, min(deg_u, nu - 1)), max(1, min(deg_v, nv - 1))
        U = _norm_knots(knots_u, nu, pu)
        V = _norm_knots(knots_v, nv, pv)
        u0, u1, v0, v1 = U[pu], U[nu], V[pv], V[nv]
        if u1 <= u0 or v1 <= v0:
            return [], []
        w_grid = grid_w if grid_w else [[1.0] * nv for _ in range(nu)]
        if not has_trims:
            sv, sf = eval_nurbs_surface(grid, w_grid, U, V, pu, pv, su=14, sv=14)
            if flip_winding:
                sf = [list(reversed(f)) for f in sf]
            return sv, sf

        # Coarse lookup table for projecting 3D trim loops into B-spline (u, v)
        coarse = []
        cn = 12
        for iu in range(cn + 1):
            cu = u0 + (u1 - u0) * (iu / float(cn))
            for iv in range(cn + 1):
                cv = v0 + (v1 - v0) * (iv / float(cn))
                coarse.append((cu, cv, _eval_nurbs_surface_pt(grid, w_grid, U, V, nu, nv, pu, pv, cu, cv)))

        outer_uvs = [
            [_project_pt_to_bspline_uv(p, grid, w_grid, U, V, nu, nv, pu, pv, coarse) for p in lp]
            for lp in outer_loops_3d if lp
        ]
        inner_uvs = [
            [_project_pt_to_bspline_uv(p, grid, w_grid, U, V, nu, nv, pu, pv, coarse) for p in lp]
            for lp in inner_loops_3d if lp
        ]

        def _eval(u, v):
            return _eval_nurbs_surface_pt(grid, w_grid, U, V, nu, nv, pu, pv, u, v)

        return _tessellate_trimmed_uv_patch(
            _eval, outer_uvs, inner_uvs,
            u_periodic=False, v_periodic=False,
            base_segs_u=14, base_segs_v=14,
            flip_winding=flip_winding,
            default_u=(u0, u1), default_v=(v0, v1),
        )

    return [], []


_CURVED_SURFACE_TYPES = frozenset({
    "CYLINDRICAL_SURFACE", "CONICAL_SURFACE", "SPHERICAL_SURFACE",
    "TOROIDAL_SURFACE", "B_SPLINE_SURFACE_WITH_KNOTS", "B_SPLINE_SURFACE",
})
