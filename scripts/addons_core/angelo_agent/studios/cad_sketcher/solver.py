# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""2D Geometric Constraint Solver: damped LM, SVD DOF/redundancy/conflict analysis & AST variables."""

from __future__ import annotations

import math

from .._shared.fingerprint import resolve_variable_dag, safe_eval_math_expr


def expand_rect_entities(sketch: dict) -> dict:
    """Expand high-level ``RECT`` helper entities into 4 points + 4 lines + H/V/width/height constraints."""
    pts = {p["id"]: dict(p) for p in (sketch.get("points") or ())}
    ents = []
    cons = list(sketch.get("constraints") or ())
    existing_cids = {c["id"] for c in cons}

    for ent in sketch.get("entities") or ():
        if str(ent.get("type", "")).upper() != "RECT":
            ents.append(dict(ent))
            continue
        rid = ent["id"]
        w = float(ent.get("width_mm") or 40.0)
        h = float(ent.get("height_mm") or 30.0)
        cx = float(pts[ent["center"]]["x_mm"]) if ent.get("center") in pts else 0.0
        cy = float(pts[ent["center"]]["y_mm"]) if ent.get("center") in pts else 0.0
        p_ids = [f"{rid}_p0", f"{rid}_p1", f"{rid}_p2", f"{rid}_p3"]
        coords = [(cx - 0.5 * w, cy - 0.5 * h), (cx + 0.5 * w, cy - 0.5 * h),
                  (cx + 0.5 * w, cy + 0.5 * h), (cx - 0.5 * w, cy + 0.5 * h)]
        for pid, (x, y) in zip(p_ids, coords):
            if pid not in pts:
                pts[pid] = {"id": pid, "x_mm": x, "y_mm": y, "fixed": pid == p_ids[0]}
        l_ids = [f"{rid}_l0", f"{rid}_l1", f"{rid}_l2", f"{rid}_l3"]
        for k in range(4):
            ents.append({"id": l_ids[k], "type": "LINE", "p0": p_ids[k], "p1": p_ids[(k + 1) % 4],
                         "construction": bool(ent.get("construction", False))})
        auto_cons = [
            {"id": f"{rid}_c_h0", "type": "HORIZONTAL", "entities": [l_ids[0]]},
            {"id": f"{rid}_c_v1", "type": "VERTICAL", "entities": [l_ids[1]]},
            {"id": f"{rid}_c_h2", "type": "HORIZONTAL", "entities": [l_ids[2]]},
            {"id": f"{rid}_c_v3", "type": "VERTICAL", "entities": [l_ids[3]]},
            {"id": f"{rid}_c_w", "type": "DISTANCE", "entities": [p_ids[0], p_ids[1]], "value": w},
            {"id": f"{rid}_c_h", "type": "DISTANCE", "entities": [p_ids[1], p_ids[2]], "value": h},
        ]
        for ac in auto_cons:
            if ac["id"] not in existing_cids:
                cons.append(ac)
                existing_cids.add(ac["id"])

    return {
        "plane": sketch.get("plane", "XY"),
        "points": list(pts.values()),
        "entities": ents,
        "constraints": cons,
        "variables": dict(sketch.get("variables") or {}),
    }


def solve_sketch_2d(sketch: dict, *, drag_weight: float = 1e-4, max_iters: int = 60, tol: float = 1e-5):
    """Solve 2D geometric constraints with damped LM + exact SVD DOF/redundancy/conflict analysis."""
    import numpy as np

    work = expand_rect_entities(sketch)
    variables = resolve_variable_dag(work.get("variables") or {}, default_unit_mm=True)

    pts_list = sorted(work.get("points") or (), key=lambda p: p["id"])
    ents_map = {e["id"]: dict(e) for e in (work.get("entities") or ())}
    cons_list = list(work.get("constraints") or ())

    # Parameter vector: [x0, y0, x1, y1, ..., r_c0, r_c1, ...]
    var_index: dict[str, int] = {}
    x0_vals = []
    for p in pts_list:
        var_index[f"P:{p['id']}:x"] = len(x0_vals)
        x0_vals.append(float(p.get("x_mm", 0.0)))
        var_index[f"P:{p['id']}:y"] = len(x0_vals)
        x0_vals.append(float(p.get("y_mm", 0.0)))

    circle_ids = sorted(eid for eid, e in ents_map.items() if str(e.get("type", "")).upper() in {"CIRCLE", "ARC"})
    for cid in circle_ids:
        var_index[f"R:{cid}"] = len(x0_vals)
        x0_vals.append(float(ents_map[cid].get("radius_mm") or 10.0))

    n_vars = len(x0_vals)
    if n_vars == 0:
        return {
            "ok": True, "status": "UNDER", "dof": 0, "rank": 0, "residual": 0.0,
            "conflicts": [], "redundant": [], "variables": variables, "sketch": work,
        }

    x = np.asarray(x0_vals, dtype=np.float64)
    x_prev = x.copy()

    def _pt(xv, pid):
        ix = var_index[f"P:{pid}:x"]
        return xv[ix], xv[ix + 1]

    def _line_pts(xv, lid):
        e = ents_map[lid]
        return _pt(xv, e["p0"]), _pt(xv, e["p1"])

    def _cval(c, default=0.0):
        if c.get("expr"):
            return safe_eval_math_expr(c["expr"], variables, default_unit_mm=True)
        if c.get("value") is not None:
            return float(c["value"])
        return float(default)

    # Implicit FIXED constraints for points flagged fixed=True
    all_cons = list(cons_list)
    existing_fixed = {c["entities"][0] for c in cons_list if str(c.get("type", "")).upper() == "FIXED" and c.get("entities")}
    for p in pts_list:
        if p.get("fixed") and p["id"] not in existing_fixed:
            all_cons.append({"id": f"_fixed_{p['id']}", "type": "FIXED", "entities": [p["id"]],
                             "x_mm": float(p.get("x_mm", 0.0)), "y_mm": float(p.get("y_mm", 0.0))})

    def _eval_residuals(xv):
        res = []
        owners = []
        for c in all_cons:
            cid = c["id"]
            ct = str(c.get("type", "")).upper()
            es = c.get("entities") or []
            if ct == "FIXED" and len(es) >= 1 and f"P:{es[0]}:x" in var_index:
                px, py = _pt(xv, es[0])
                tx = float(c.get("x_mm", x_prev[var_index[f"P:{es[0]}:x"]]))
                ty = float(c.get("y_mm", x_prev[var_index[f"P:{es[0]}:y"]]))
                res.extend([px - tx, py - ty])
                owners.extend([cid, cid])
            elif ct == "COINCIDENT" and len(es) >= 2:
                # Two scalar equations (x1-x0=0, y1-y0=0) have smooth non-zero Jacobian at 0 (no sqrt singularity)
                (x0, y0), (x1, y1) = _pt(xv, es[0]), _pt(xv, es[1])
                res.extend([x1 - x0, y1 - y0])
                owners.extend([cid, cid])
            elif ct == "HORIZONTAL":
                if len(es) == 1 and es[0] in ents_map:
                    (_, y0), (_, y1) = _line_pts(xv, es[0])
                elif len(es) >= 2:
                    (_, y0), (_, y1) = _pt(xv, es[0]), _pt(xv, es[1])
                else:
                    continue
                res.append(y1 - y0)
                owners.append(cid)
            elif ct == "VERTICAL":
                if len(es) == 1 and es[0] in ents_map:
                    (x0, _), (x1, _) = _line_pts(xv, es[0])
                elif len(es) >= 2:
                    (x0, _), (x1, _) = _pt(xv, es[0]), _pt(xv, es[1])
                else:
                    continue
                res.append(x1 - x0)
                owners.append(cid)
            elif ct == "DISTANCE" and len(es) >= 2:
                d_tgt = _cval(c, 10.0)
                (x0, y0), (x1, y1) = _pt(xv, es[0]), _pt(xv, es[1])
                d = math.hypot(x1 - x0, y1 - y0)
                res.append(d - d_tgt)
                owners.append(cid)
            elif ct == "POINT_ON_LINE" and len(es) >= 2 and es[1] in ents_map:
                (px, py) = _pt(xv, es[0])
                (ax, ay), (bx, by) = _line_pts(xv, es[1])
                L = max(math.hypot(bx - ax, by - ay), 1e-6)
                res.append(((px - ax) * (by - ay) - (py - ay) * (bx - ax)) / L)
                owners.append(cid)
            elif ct == "PARALLEL" and len(es) >= 2 and es[0] in ents_map and es[1] in ents_map:
                (a0, a1), (b0, b1) = _line_pts(xv, es[0]), _line_pts(xv, es[1])
                dx1, dy1 = a1[0] - a0[0], a1[1] - a0[1]
                dx2, dy2 = b1[0] - b0[0], b1[1] - b0[1]
                s = max(math.hypot(dx1, dy1) * math.hypot(dx2, dy2), 1e-6)
                res.append((dx1 * dy2 - dy1 * dx2) / s * 10.0)
                owners.append(cid)
            elif ct == "PERPENDICULAR" and len(es) >= 2 and es[0] in ents_map and es[1] in ents_map:
                (a0, a1), (b0, b1) = _line_pts(xv, es[0]), _line_pts(xv, es[1])
                dx1, dy1 = a1[0] - a0[0], a1[1] - a0[1]
                dx2, dy2 = b1[0] - b0[0], b1[1] - b0[1]
                s = max(math.hypot(dx1, dy1) * math.hypot(dx2, dy2), 1e-6)
                res.append((dx1 * dx2 + dy1 * dy2) / s * 10.0)
                owners.append(cid)
            elif ct == "EQUAL" and len(es) >= 2 and es[0] in ents_map and es[1] in ents_map:
                e0, e1 = ents_map[es[0]], ents_map[es[1]]
                if str(e0.get("type")).upper() in {"CIRCLE", "ARC"} and str(e1.get("type")).upper() in {"CIRCLE", "ARC"}:
                    res.append(xv[var_index[f"R:{es[0]}"]] - xv[var_index[f"R:{es[1]}"]])
                else:
                    (a0, a1), (b0, b1) = _line_pts(xv, es[0]), _line_pts(xv, es[1])
                    res.append(math.hypot(a1[0] - a0[0], a1[1] - a0[1]) - math.hypot(b1[0] - b0[0], b1[1] - b0[1]))
                owners.append(cid)
            elif ct == "ANGLE" and len(es) >= 2 and es[0] in ents_map and es[1] in ents_map:
                expr_s = str(c.get("expr") or "")
                if expr_s and ("deg" in expr_s.lower() or "rad" in expr_s.lower()):
                    tgt_rad = _cval(c, math.pi * 0.5)
                else:
                    tgt_rad = math.radians(_cval(c, 90.0))
                (a0, a1), (b0, b1) = _line_pts(xv, es[0]), _line_pts(xv, es[1])
                dx1, dy1 = a1[0] - a0[0], a1[1] - a0[1]
                dx2, dy2 = b1[0] - b0[0], b1[1] - b0[1]
                ang = math.atan2(dx1 * dy2 - dy1 * dx2, dx1 * dx2 + dy1 * dy2)
                diff = math.atan2(math.sin(ang - tgt_rad), math.cos(ang - tgt_rad))
                res.append(diff * 10.0)
                owners.append(cid)
            elif ct == "RADIUS" and len(es) >= 1 and f"R:{es[0]}" in var_index:
                res.append(xv[var_index[f"R:{es[0]}"]] - _cval(c, 10.0))
                owners.append(cid)
            elif ct == "CONCENTRIC" and len(es) >= 2 and es[0] in ents_map and es[1] in ents_map:
                c0, c1 = _pt(xv, ents_map[es[0]]["center"]), _pt(xv, ents_map[es[1]]["center"])
                res.extend([c1[0] - c0[0], c1[1] - c0[1]])
                owners.extend([cid, cid])
            elif ct == "TANGENT" and len(es) >= 2 and es[0] in ents_map and es[1] in ents_map:
                e0, e1 = ents_map[es[0]], ents_map[es[1]]
                t0, t1 = str(e0.get("type")).upper(), str(e1.get("type")).upper()
                if t0 == "LINE" and t1 in {"CIRCLE", "ARC"}:
                    line_id, circ_id = es[0], es[1]
                elif t1 == "LINE" and t0 in {"CIRCLE", "ARC"}:
                    line_id, circ_id = es[1], es[0]
                else:
                    # Circle-circle external tangent
                    c0, c1 = _pt(xv, e0["center"]), _pt(xv, e1["center"])
                    r0, r1 = xv[var_index[f"R:{es[0]}"]], xv[var_index[f"R:{es[1]}"]]
                    res.append(math.hypot(c1[0] - c0[0], c1[1] - c0[1]) - (r0 + r1))
                    owners.append(cid)
                    continue
                (ax, ay), (bx, by) = _line_pts(xv, line_id)
                (cx, cy) = _pt(xv, ents_map[circ_id]["center"])
                r = xv[var_index[f"R:{circ_id}"]]
                L = max(math.hypot(bx - ax, by - ay), 1e-6)
                signed_d = ((cx - ax) * (by - ay) - (cy - ay) * (bx - ax)) / L
                # Smooth distance-squared residual (|d| - r -> (d^2 - r^2) / (|d| + r + eps)): no sign-flip Jacobian spike
                res.append((signed_d * signed_d - r * r) / max(abs(signed_d) + abs(r), 1e-3))
                owners.append(cid)
            elif ct == "SYMMETRIC" and len(es) >= 3 and es[2] in ents_map:
                (x0, y0), (x1, y1) = _pt(xv, es[0]), _pt(xv, es[1])
                (ax, ay), (bx, by) = _line_pts(xv, es[2])
                mx, my = 0.5 * (x0 + x1), 0.5 * (y0 + y1)
                L = max(math.hypot(bx - ax, by - ay), 1e-6)
                # Midpoint on axis + chord perpendicular to axis
                res.append(((mx - ax) * (by - ay) - (my - ay) * (bx - ax)) / L)
                res.append(((x1 - x0) * (bx - ax) + (y1 - y0) * (by - ay)) / L)
                owners.extend([cid, cid])
        return np.asarray(res, dtype=np.float64), owners

    def _jacobian(xv, r0):
        m = len(r0)
        J = np.zeros((m, n_vars), dtype=np.float64)
        eps = 1e-6
        for j in range(n_vars):
            xp = xv.copy()
            xp[j] += eps
            rp, _ = _eval_residuals(xp)
            J[:, j] = (rp - r0) / eps
        return J

    r, owners = _eval_residuals(x)
    m_eq = len(r)
    lam = 1e-3
    dw = max(float(drag_weight), 0.0)
    total_iters = max(2, int(max_iters))
    polish_start = max(1, total_iters // 2)

    for it in range(total_iters):
        if m_eq == 0:
            break
        cost = float(np.dot(r, r))
        rms_now = math.sqrt(cost / max(m_eq, 1))
        # Phase 1 keeps gentle drag bias near initial guess; Phase 2 drops drag bias to 0 so
        # satisfiable hard constraints converge to machine precision without residual bias.
        cur_dw = dw if (it < polish_start and rms_now > tol * 50.0) else 0.0
        if rms_now < tol and cur_dw == 0.0:
            break
        J = _jacobian(x, r)
        H = J.T @ J + (lam + cur_dw) * np.eye(n_vars)
        g = J.T @ r + cur_dw * (x - x_prev)
        try:
            dx = -np.linalg.solve(H, g)
        except np.linalg.LinAlgError:
            dx = -np.linalg.lstsq(H, g, rcond=None)[0]
        x_try = x + dx
        # Keep circle radii positive
        for cid in circle_ids:
            idx_r = var_index[f"R:{cid}"]
            x_try[idx_r] = max(0.05, x_try[idx_r])
        r_try, _ = _eval_residuals(x_try)
        cost_try = float(np.dot(r_try, r_try))
        if cost_try < cost:
            x, r = x_try, r_try
            lam = max(lam * 0.5, 1e-7)
            if float(np.linalg.norm(dx)) < 1e-9 and cur_dw == 0.0:
                break
        else:
            lam = min(lam * 5.0, 1e6)

    # Exact SVD DOF, redundancy, and conflict diagnostics at solution
    rms = float(math.sqrt(np.mean(r * r))) if m_eq > 0 else 0.0
    rank = 0
    conflicts = []
    redundant = []
    if m_eq > 0:
        J_final = _jacobian(x, r)
        u_s, s_vals, _vt = np.linalg.svd(J_final, full_matrices=True)
        s_thresh = max(float(s_vals[0]) * 1e-6, 1e-7) if len(s_vals) else 1e-7
        rank = int((s_vals > s_thresh).sum())
        if rms > tol * 50.0:
            # Distinguish truly over-constrained (m_eq > rank) from non-converged under/exact systems
            status = "OVER" if m_eq > rank else "NOT_CONVERGED"
            bad_rows = np.argsort(-np.abs(r))[:8]
            seen_c = set()
            for row_i in bad_rows:
                if abs(r[row_i]) > tol * 10.0 and owners[row_i] not in seen_c:
                    seen_c.add(owners[row_i])
                    conflicts.append({"id": owners[row_i], "residual": round(float(r[row_i]), 5)})
        elif m_eq > rank:
            status = "REDUNDANT" if (n_vars - rank) == 0 else "UNDER"
            # Null-space of J^T (columns rank..m_eq-1 of U) identifies redundant rows
            null_u = u_s[:, rank:]
            row_scores = np.linalg.norm(null_u, axis=1)
            seen_r = set()
            for row_i in np.argsort(-row_scores):
                if row_scores[row_i] > 0.15 and owners[row_i] not in seen_r:
                    seen_r.add(owners[row_i])
                    redundant.append(owners[row_i])
        else:
            status = "FULLY_CONSTRAINED" if (n_vars - rank) == 0 else "UNDER"
    else:
        status = "UNDER"

    dof = max(0, n_vars - rank)

    # Write solved coordinates back into sketch copy
    solved_pts = []
    for p in pts_list:
        pc = dict(p)
        pc["x_mm"] = round(float(x[var_index[f"P:{p['id']}:x"]]), 5)
        pc["y_mm"] = round(float(x[var_index[f"P:{p['id']}:y"]]), 5)
        solved_pts.append(pc)
    solved_ents = []
    for eid in sorted(ents_map.keys()):
        ec = dict(ents_map[eid])
        if f"R:{eid}" in var_index:
            ec["radius_mm"] = round(float(x[var_index[f"R:{eid}"]]), 5)
        solved_ents.append(ec)

    work["points"] = solved_pts
    work["entities"] = solved_ents
    work["resolved_variables"] = variables
    return {
        "ok": status != "OVER",
        "status": status,
        "dof": int(dof),
        "rank": int(rank),
        "n_vars": int(n_vars),
        "n_equations": int(m_eq),
        "residual": round(rms, 6),
        "conflicts": conflicts,
        "redundant": redundant[:12],
        "variables": variables,
        "sketch": work,
    }


def extract_closed_profile_loops_mm(solved_sketch: dict):
    """Extract ordered 2D polygon loop(s) in millimeters from solved LINE / CIRCLE / ARC entities."""
    pts = {p["id"]: (float(p["x_mm"]), float(p["y_mm"])) for p in (solved_sketch.get("points") or ())}
    loops = []

    # Circles become standalone 48-segment loops
    adj: dict[str, list[tuple[str, str]]] = {}
    for e in solved_sketch.get("entities") or ():
        if e.get("construction"):
            continue
        et = str(e.get("type", "")).upper()
        if et == "CIRCLE" and e.get("center") in pts:
            cx, cy = pts[e["center"]]
            r = max(float(e.get("radius_mm") or 10.0), 0.05)
            seg = 48
            ring = [(cx + r * math.cos(2.0 * math.pi * k / seg), cy + r * math.sin(2.0 * math.pi * k / seg)) for k in range(seg)]
            loops.append({"entity_id": e["id"], "points_mm": ring, "analytic": "CYLINDER"})
        elif et == "ARC" and e.get("center") in pts and e.get("p0") in pts and e.get("p1") in pts:
            # Discretize ARC into sequential curve points between p0 and p1 along the circle
            u, v = e["p0"], e["p1"]
            cx, cy = pts[e["center"]]
            p0x, p0y = pts[u]
            p1x, p1y = pts[v]
            r = max(float(e.get("radius_mm") or math.hypot(p0x - cx, p0y - cy)), 0.05)
            a0 = math.atan2(p0y - cy, p0x - cx)
            a1 = math.atan2(p1y - cy, p1x - cx)
            da = (a1 - a0) % (2.0 * math.pi)
            if da < 1e-6:
                da = 2.0 * math.pi
            segs = max(4, min(32, int(round(da / (math.pi / 12.0)))))
            mid_pts = [
                (cx + r * math.cos(a0 + da * (k / float(segs))), cy + r * math.sin(a0 + da * (k / float(segs))))
                for k in range(1, segs)
            ]
            adj.setdefault(u, []).append((v, e["id"], mid_pts))
            adj.setdefault(v, []).append((u, e["id"], list(reversed(mid_pts))))
        elif et == "LINE" and e.get("p0") in pts and e.get("p1") in pts:
            u, v = e["p0"], e["p1"]
            adj.setdefault(u, []).append((v, e["id"], ()))
            adj.setdefault(v, []).append((u, e["id"], ()))

    # Trace closed line/arc loops deterministically (merging geometrically coincident endpoints via tolerance)
    visited_edges = set()
    for start in sorted(adj.keys()):
        for nxt, eid, mid_pts in adj[start]:
            if eid in visited_edges:
                continue
            ring = [pts[start], *mid_pts]
            edge_ids = [eid]
            visited_edges.add(eid)
            cur = nxt
            guard = 0
            while cur != start and guard < 1024:
                guard += 1
                ring.append(pts[cur])
                cands = [(nb, ne, mp) for nb, ne, mp in adj.get(cur, ()) if ne not in visited_edges]
                if not cands:
                    # Check coincident point snap within 1e-3 mm
                    cx, cy = pts[cur]
                    for other_id, other_xy in pts.items():
                        if other_id != cur and math.hypot(other_xy[0] - cx, other_xy[1] - cy) < 1e-3:
                            cands = [(nb, ne, mp) for nb, ne, mp in adj.get(other_id, ()) if ne not in visited_edges]
                            if cands:
                                break
                if not cands:
                    break
                nb, ne, mp = cands[0]
                visited_edges.add(ne)
                edge_ids.append(ne)
                ring.extend(mp)
                cur = nb
            closed_ok = (cur == start) or (math.hypot(pts[cur][0] - pts[start][0], pts[cur][1] - pts[start][1]) < 1e-3)
            if closed_ok and len(ring) >= 3:
                area2 = sum(ring[i][0] * ring[(i + 1) % len(ring)][1] - ring[(i + 1) % len(ring)][0] * ring[i][1] for i in range(len(ring)))
                if area2 < 0.0:
                    ring.reverse()
                loops.append({"entity_id": edge_ids[0], "points_mm": ring, "analytic": "PLANAR"})
    return loops


__all__ = (
    "expand_rect_entities",
    "extract_closed_profile_loops_mm",
    "solve_sketch_2d",
)
