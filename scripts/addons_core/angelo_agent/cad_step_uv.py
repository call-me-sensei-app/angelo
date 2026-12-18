# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Parametric (u, v) periodic unwrapping, pole splitting, point-in-polygon trim & UV patch tessellation."""

import math

from .cad_nurbs_eval import _eval_nurbs_surface_pt


def _unwrap_periodic_u(uv_pts, period=2.0 * math.pi):
    """Unwrap periodic u coordinate continuously along a boundary polyline."""
    if not uv_pts:
        return []
    half = 0.5 * period
    out = [uv_pts[0]]
    prev_u = uv_pts[0][0]
    for u, v in uv_pts[1:]:
        du = ((u - prev_u + half) % period) - half
        nu = prev_u + du
        out.append((nu, v))
        prev_u = nu
    return out


def _unwrap_periodic_uv(uv_pts, period=2.0 * math.pi):
    """Unwrap both periodic u and periodic v coordinates continuously along a polyline."""
    if not uv_pts:
        return []
    half = 0.5 * period
    out = [uv_pts[0]]
    pu, pv = uv_pts[0]
    for u, v in uv_pts[1:]:
        du = ((u - pu + half) % period) - half
        dv = ((v - pv + half) % period) - half
        pu, pv = pu + du, pv + dv
        out.append((pu, pv))
    return out


def _poly_area_2d(poly):
    n = len(poly)
    if n < 3:
        return 0.0
    a = 0.0
    for i in range(n):
        x0, y0 = poly[i]
        x1, y1 = poly[(i + 1) % n]
        a += x0 * y1 - x1 * y0
    return 0.5 * a


def _point_in_poly_2d(px, py, poly):
    """Ray-casting point-in-polygon in 2D UV space."""
    n = len(poly)
    if n < 3:
        return False
    inside = False
    x0, y0 = poly[-1]
    for x1, y1 in poly:
        if (y0 > py) != (y1 > py):
            x_int = x0 + (py - y0) * (x1 - x0) / (y1 - y0)
            if px < x_int:
                inside = not inside
        x0, y0 = x1, y1
    return inside


def _shift_loop_to_u_band(loop_uv, target_u_mid, period=2.0 * math.pi):
    if not loop_uv:
        return loop_uv
    mid = 0.5 * (min(p[0] for p in loop_uv) + max(p[0] for p in loop_uv))
    k = round((target_u_mid - mid) / period)
    if k == 0:
        return loop_uv
    shift = k * period
    return [(u + shift, v) for u, v in loop_uv]


def _compact_mesh(verts, faces):
    """Remove vertices unused by any face so emitted vertices strictly match trimmed faces."""
    used = {}
    new_verts = []
    new_faces = []
    for f in faces:
        nf = []
        for vi in f:
            ni = used.get(vi)
            if ni is None:
                ni = len(new_verts)
                used[vi] = ni
                new_verts.append(verts[vi])
            if not nf or nf[-1] != ni:
                nf.append(ni)
        if len(nf) >= 3 and nf[0] == nf[-1]:
            nf.pop()
        if len(nf) >= 3:
            new_faces.append(nf)
    return new_verts, new_faces


def _tessellate_trimmed_uv_patch(eval_fn, outer_uvs, inner_uvs, u_periodic=True, v_periodic=False,
                                 base_segs_u=24, base_segs_v=12, flip_winding=False,
                                 default_u=(0.0, 2.0 * math.pi), default_v=(0.0, 1.0),
                                 clamp_v=None):
    """Tessellate a parametric surface S(u, v) strictly bounded by projected outer/inner UV trim loops."""
    two_pi = 2.0 * math.pi
    all_loops = list(outer_uvs) + list(inner_uvs)
    if not all_loops:
        u_min, u_max = default_u
        v_min, v_max = default_v
        u_closed = u_periodic and (u_max - u_min >= two_pi - 1e-3)
        v_closed = v_periodic and (v_max - v_min >= two_pi - 1e-3)
        outer_polys, hole_polys = [], []
    else:
        # Classify full-revolution boundary loops (e.g., top & bottom circles of a cylindrical sleeve)
        full_u_loops = []
        partial_outer = []
        hole_polys = []
        for lp in outer_uvs:
            if not lp:
                continue
            u_delta = abs(lp[-1][0] - lp[0][0])
            u_span = max(p[0] for p in lp) - min(p[0] for p in lp)
            if u_periodic and (u_delta >= two_pi - 0.05 or (abs(_poly_area_2d(lp)) < 1e-6 and u_span >= two_pi - 0.05)):
                full_u_loops.append(lp)
            else:
                partial_outer.append(lp)
        for lp in inner_uvs:
            if not lp:
                continue
            u_delta = abs(lp[-1][0] - lp[0][0])
            u_span = max(p[0] for p in lp) - min(p[0] for p in lp)
            if u_periodic and (u_delta >= two_pi - 0.05 or (abs(_poly_area_2d(lp)) < 1e-6 and u_span >= two_pi - 0.05)):
                full_u_loops.append(lp)
            else:
                hole_polys.append(lp)

        if full_u_loops and not partial_outer:
            # Full-revolution band between boundary loops (e.g., cylinder/cone/sphere between z_min and z_max)
            all_vs = [p[1] for lp in full_u_loops for p in lp]
            v_min, v_max = min(all_vs), max(all_vs)
            if v_max - v_min < 1e-6:
                v_min, v_max = default_v
            u_min, u_max = 0.0, two_pi
            u_closed = True
            v_closed = False
            outer_polys = []
        else:
            ref_loops = partial_outer if partial_outer else [lp for lp in all_loops if lp]
            u_min = min(p[0] for lp in ref_loops for p in lp)
            u_max = max(p[0] for lp in ref_loops for p in lp)
            v_min = min(p[1] for lp in ref_loops for p in lp)
            v_max = max(p[1] for lp in ref_loops for p in lp)
            u_closed = u_periodic and ((u_max - u_min) >= two_pi - 1e-3)
            v_closed = v_periodic and ((v_max - v_min) >= two_pi - 1e-3)
            if u_closed:
                u_max = u_min + two_pi
            if v_closed:
                v_max = v_min + two_pi
            outer_polys = [lp for lp in ref_loops if abs(_poly_area_2d(lp)) > 1e-8]

        if clamp_v is not None:
            v_min = max(clamp_v[0], min(clamp_v[1], v_min))
            v_max = max(clamp_v[0], min(clamp_v[1], v_max))

        if u_max - u_min < 1e-8 or v_max - v_min < 1e-8:
            return [], []

        if u_periodic and hole_polys:
            u_mid = 0.5 * (u_min + u_max)
            hole_polys = [_shift_loop_to_u_band(hp, u_mid, two_pi) for hp in hole_polys]

    # Adaptive segment counts proportional to parameter span
    u_span = u_max - u_min
    v_span = v_max - v_min
    if u_periodic:
        nu = max(4, int(math.ceil(base_segs_u * (u_span / two_pi))))
    else:
        nu = max(4, int(base_segs_u))
    if v_periodic:
        nv = max(4, int(math.ceil(base_segs_v * (v_span / two_pi))))
    else:
        nv = max(2, int(base_segs_v))

    nu_pts = nu if u_closed else (nu + 1)
    nv_pts = nv if v_closed else (nv + 1)

    us = [u_min + u_span * (iu / float(nu)) for iu in range(nu_pts)]
    vs = [v_min + v_span * (iv / float(nv)) for iv in range(nv_pts)]

    grid_verts = []
    for iv in range(nv_pts):
        v = vs[iv]
        for iu in range(nu_pts):
            u = us[iu]
            grid_verts.append(eval_fn(u, v))

    faces = []
    for iv in range(nv):
        vc = v_min + v_span * ((iv + 0.5) / float(nv))
        niv = (iv + 1) % nv_pts if v_closed else (iv + 1)
        for iu in range(nu):
            uc = u_min + u_span * ((iu + 0.5) / float(nu))
            if outer_polys:
                in_outer = any(_point_in_poly_2d(uc, vc, op) for op in outer_polys)
                if not in_outer and u_periodic:
                    in_outer = any(
                        _point_in_poly_2d(uc + shift, vc, op)
                        for shift in (-two_pi, two_pi)
                        for op in outer_polys
                    )
                if not in_outer:
                    continue
            if hole_polys:
                in_hole = any(_point_in_poly_2d(uc, vc, hp) for hp in hole_polys)
                if not in_hole and u_periodic:
                    in_hole = any(
                        _point_in_poly_2d(uc + shift, vc, hp)
                        for shift in (-two_pi, two_pi)
                        for hp in hole_polys
                    )
                if in_hole:
                    continue
            niu = (iu + 1) % nu_pts if u_closed else (iu + 1)
            a = iv * nu_pts + iu
            b = iv * nu_pts + niu
            c = niv * nu_pts + niu
            d = niv * nu_pts + iu
            # Collapse degenerate pole/apex edges into triangles
            pa, pb, pc, pd = grid_verts[a], grid_verts[b], grid_verts[c], grid_verts[d]
            deg_ab = math.dist(pa, pb) < 1e-7
            deg_cd = math.dist(pc, pd) < 1e-7
            if deg_ab and deg_cd:
                continue
            if deg_ab:
                poly = [a, c, d]
            elif deg_cd:
                poly = [a, b, c]
            else:
                poly = [a, b, c, d]
            if flip_winding:
                poly.reverse()
            faces.append(poly)

    if not faces:
        return [], []
    return _compact_mesh(grid_verts, faces)


def _project_pt_to_bspline_uv(pt, grid_pts, w_grid, U, V, nu, nv, pu, pv, coarse_table):
    """Project a 3D point onto a B-spline surface (u, v) via coarse lookup + Gauss-Newton refinement."""
    px, py, pz = pt
    best_u, best_v, best_d2 = U[pu], V[pv], float("inf")
    for cu, cv, q in coarse_table:
        d2 = (q[0] - px) ** 2 + (q[1] - py) ** 2 + (q[2] - pz) ** 2
        if d2 < best_d2:
            best_d2, best_u, best_v = d2, cu, cv
    u_lo, u_hi = U[pu], U[nu]
    v_lo, v_hi = V[pv], V[nv]
    du_eps = max(1e-6, (u_hi - u_lo) * 1e-4)
    dv_eps = max(1e-6, (v_hi - v_lo) * 1e-4)
    u, v = best_u, best_v
    for _ in range(4):
        s0 = _eval_nurbs_surface_pt(grid_pts, w_grid, U, V, nu, nv, pu, pv, u, v)
        rx, ry, rz = s0[0] - px, s0[1] - py, s0[2] - pz
        if rx * rx + ry * ry + rz * rz < 1e-12:
            break
        u2 = min(u_hi, u + du_eps) if u + du_eps <= u_hi else max(u_lo, u - du_eps)
        v2 = min(v_hi, v + dv_eps) if v + dv_eps <= v_hi else max(v_lo, v - dv_eps)
        hu = (u2 - u) or du_eps
        hv = (v2 - v) or dv_eps
        su = _eval_nurbs_surface_pt(grid_pts, w_grid, U, V, nu, nv, pu, pv, u2, v)
        sv = _eval_nurbs_surface_pt(grid_pts, w_grid, U, V, nu, nv, pu, pv, u, v2)
        dux, duy, duz = (su[0] - s0[0]) / hu, (su[1] - s0[1]) / hu, (su[2] - s0[2]) / hu
        dvx, dvy, dvz = (sv[0] - s0[0]) / hv, (sv[1] - s0[1]) / hv, (sv[2] - s0[2]) / hv
        a00 = dux * dux + duy * duy + duz * duz + 1e-12
        a01 = dux * dvx + duy * dvy + duz * dvz
        a11 = dvx * dvx + dvy * dvy + dvz * dvz + 1e-12
        b0 = -(dux * rx + duy * ry + duz * rz)
        b1 = -(dvx * rx + dvy * ry + dvz * rz)
        det = a00 * a11 - a01 * a01
        if abs(det) < 1e-16:
            break
        step_u = (a11 * b0 - a01 * b1) / det
        step_v = (-a01 * b0 + a00 * b1) / det
        u = max(u_lo, min(u_hi, u + step_u))
        v = max(v_lo, min(v_hi, v + step_v))
    return (u, v)


def _project_periodic_loop_with_poles(loop_3d, proj_and_rad_fn, rad_eps=1e-6):
    """Project a 3D loop to (u, v), splitting pole/apex singularities where azimuth u is undefined."""
    raw = [proj_and_rad_fn(p) for p in loop_3d]
    n = len(raw)
    if n == 0:
        return []
    out = []
    for i, (u, v, rho) in enumerate(raw):
        if rho <= rad_eps:
            # Find nearest non-singular predecessor and successor azimuths
            u_prev = None
            for step in range(1, n):
                pu, _pv, pr = raw[(i - step) % n]
                if pr > rad_eps:
                    u_prev = pu
                    break
            u_next = None
            for step in range(1, n):
                nu, _nv, nr = raw[(i + step) % n]
                if nr > rad_eps:
                    u_next = nu
                    break
            if u_prev is not None and u_next is not None:
                out.append((u_prev, v))
                if abs(((u_next - u_prev + math.pi) % (2.0 * math.pi)) - math.pi) > 1e-5:
                    out.append((u_next, v))
            elif u_prev is not None:
                out.append((u_prev, v))
            elif u_next is not None:
                out.append((u_next, v))
            else:
                out.append((0.0, v))
        else:
            out.append((u, v))
    return _unwrap_periodic_u(out)
