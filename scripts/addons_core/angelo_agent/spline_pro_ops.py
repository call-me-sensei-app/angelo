# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pro Spline Toolkit: 2D Boolean, Offset/Outline, Chamfer/Fillet, Bridge, Trim & Uniform Arc-Length Resample."""

import math

import bpy
from mathutils import Vector

from .action_budget import _update_stage
from .action_context import _readback
from .refusal_codes import RefusalError
from .spline_pro_surfaces import (
    boolean_3d_loops,
    loft_multi_rail_to_mesh,
    sweep_profile_to_mesh,
)


def _require_curve(obj):
    if obj is None or obj.type != "CURVE":
        raise RefusalError("Expected a local CURVE object", code="VALIDATION")
    return obj.data


def _extract_spline_pts(sp):
    if sp.type == "BEZIER" and sp.bezier_points:
        return [Vector(bp.co) for bp in sp.bezier_points], bool(sp.use_cyclic_u)
    return [Vector(pt.co[:3]) for pt in sp.points], bool(sp.use_cyclic_u)


def _write_poly_splines(curve_data, loops_with_cyclic):
    curve_data.splines.clear()
    for pts, cyclic in loops_with_cyclic:
        if len(pts) < 2:
            continue
        sp = curve_data.splines.new("POLY")
        sp.points.add(len(pts) - 1)
        for i, co in enumerate(pts):
            sp.points[i].co = (float(co[0]), float(co[1]), float(co[2]), 1.0)
        sp.use_cyclic_u = bool(cyclic)


def _offset_loop(pts, cyclic, dist):
    n = len(pts)
    if n < 2:
        return pts
    out = []
    for i in range(n):
        p_cur = pts[i]
        p_prev = pts[(i - 1) % n] if cyclic else pts[max(0, i - 1)]
        p_next = pts[(i + 1) % n] if cyclic else pts[min(n - 1, i + 1)]
        e1 = Vector((p_cur.x - p_prev.x, p_cur.y - p_prev.y, 0.0))
        e2 = Vector((p_next.x - p_cur.x, p_next.y - p_cur.y, 0.0))
        n1 = Vector((e1.y, -e1.x, 0.0)).normalized() if e1.length > 1e-7 else Vector((0, 0, 0))
        n2 = Vector((e2.y, -e2.x, 0.0)).normalized() if e2.length > 1e-7 else Vector((0, 0, 0))
        if not cyclic and i == 0:
            nrm, miter_scale = n2, 1.0
        elif not cyclic and i == n - 1:
            nrm, miter_scale = n1, 1.0
        else:
            bis = n1 + n2
            if bis.length < 1e-6:
                nrm, miter_scale = n1, 1.0
            else:
                nrm = bis.normalized()
                miter_scale = min(2.5, 1.0 / max(0.4, abs(nrm.dot(n1))))
        out.append(p_cur + nrm * (dist * miter_scale))
    return out


def _chamfer_fillet_loop(pts, cyclic, radius, segs):
    n = len(pts)
    if n < 3:
        return pts
    out = []
    for i in range(n):
        if not cyclic and (i == 0 or i == n - 1):
            out.append(pts[i].copy())
            continue
        p0, p1, p2 = pts[(i - 1) % n], pts[i], pts[(i + 1) % n]
        v_in, v_out = (p0 - p1), (p2 - p1)
        l1, l2 = v_in.length, v_out.length
        if l1 < 1e-6 or l2 < 1e-6:
            out.append(p1.copy())
            continue
        cut = min(radius, 0.45 * min(l1, l2))
        a = p1 + v_in.normalized() * cut
        b = p1 + v_out.normalized() * cut
        for k in range(segs + 1):
            t = k / float(segs)
            q = (1.0 - t) ** 2 * a + 2.0 * (1.0 - t) * t * p1 + (t ** 2) * b
            out.append(q)
    return out


def _resample_arc_length(pts, cyclic, count):
    work = list(pts) + ([pts[0]] if cyclic and len(pts) >= 2 else [])
    if len(work) < 2:
        return pts
    cum = [0.0]
    for i in range(1, len(work)):
        cum.append(cum[-1] + (work[i] - work[i - 1]).length)
    total = cum[-1]
    if total < 1e-7:
        return pts
    res = []
    n_out = max(2, int(count))
    denom = float(n_out if cyclic else max(1, n_out - 1))
    seg_idx = 0
    for k in range(n_out):
        target = total * (k / denom)
        while seg_idx < len(cum) - 2 and cum[seg_idx + 1] < target:
            seg_idx += 1
        span = max(1e-8, cum[seg_idx + 1] - cum[seg_idx])
        t = (target - cum[seg_idx]) / span
        res.append(work[seg_idx].lerp(work[seg_idx + 1], max(0.0, min(1.0, t))))
    return res


def _trim_loop(pts, cyclic, t0, t1):
    densified = _resample_arc_length(pts, cyclic, max(24, len(pts) * 6))
    n = len(densified)
    i0 = max(0, min(n - 2, int(round(t0 * (n - 1)))))
    i1 = max(i0 + 2, min(n, int(round((1.0 - t1) * n))))
    return densified[i0:i1]


def _seg_intersect_2d(p, p2, q, q2):
    r, s = (p2[0] - p[0], p2[1] - p[1]), (q2[0] - q[0], q2[1] - q[1])
    den = r[0] * s[1] - r[1] * s[0]
    if abs(den) < 1e-10:
        return None
    qp = (q[0] - p[0], q[1] - p[1])
    t = (qp[0] * s[1] - qp[1] * s[0]) / den
    u = (qp[0] * r[1] - qp[1] * r[0]) / den
    if 1e-6 < t < 1.0 - 1e-6 and 1e-6 < u < 1.0 - 1e-6:
        return (t, (p[0] + t * r[0], p[1] + t * r[1]))
    return None


def _pt_in_poly_2d(pt, poly):
    x, y = pt
    inside = False
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if (y1 > y) != (y2 > y):
            x_int = (x2 - x1) * (y - y1) / ((y2 - y1) + 1e-12) + x1
            if x < x_int:
                inside = not inside
    return inside


def _signed_area_2d(poly):
    return 0.5 * sum(poly[i][0] * poly[(i + 1) % len(poly)][1] - poly[(i + 1) % len(poly)][0] * poly[i][1]
                     for i in range(len(poly)))


def _boolean_2d_loops(poly_a, poly_b, op):
    if _signed_area_2d(poly_a) < 0:
        poly_a = list(reversed(poly_a))
    if _signed_area_2d(poly_b) < 0:
        poly_b = list(reversed(poly_b))

    def _split(p_main, p_other):
        segs = []
        n, m = len(p_main), len(p_other)
        for i in range(n):
            a, b = p_main[i], p_main[(i + 1) % n]
            cuts = [(0.0, a), (1.0, b)]
            for j in range(m):
                hit = _seg_intersect_2d(a, b, p_other[j], p_other[(j + 1) % m])
                if hit is not None:
                    cuts.append(hit)
            cuts.sort(key=lambda c: c[0])
            for k in range(len(cuts) - 1):
                if math.hypot(cuts[k + 1][1][0] - cuts[k][1][0], cuts[k + 1][1][1] - cuts[k][1][1]) > 1e-7:
                    segs.append((cuts[k][1], cuts[k + 1][1]))
        return segs

    segs_a, segs_b = _split(poly_a, poly_b), _split(poly_b, poly_a)
    keep = []
    for u, v in segs_a:
        mid = ((u[0] + v[0]) * 0.5, (u[1] + v[1]) * 0.5)
        inside = _pt_in_poly_2d(mid, poly_b)
        if (op == "UNION" and not inside) or (op == "INTERSECT" and inside) or (op == "DIFFERENCE" and not inside):
            keep.append((u, v))
    for u, v in segs_b:
        mid = ((u[0] + v[0]) * 0.5, (u[1] + v[1]) * 0.5)
        inside = _pt_in_poly_2d(mid, poly_a)
        if (op == "UNION" and not inside) or (op == "INTERSECT" and inside):
            keep.append((u, v))
        elif op == "DIFFERENCE" and inside:
            keep.append((v, u))

    # Chain directed segments into closed 2D loops
    loops = []
    used = [False] * len(keep)
    for start_idx in range(len(keep)):
        if used[start_idx]:
            continue
        used[start_idx] = True
        u0, v_cur = keep[start_idx]
        ring = [Vector((u0[0], u0[1], 0.0)), Vector((v_cur[0], v_cur[1], 0.0))]
        while math.hypot(v_cur[0] - u0[0], v_cur[1] - u0[1]) > 1e-4:
            nxt = next((idx for idx, (su, _sv) in enumerate(keep)
                        if not used[idx] and math.hypot(su[0] - v_cur[0], su[1] - v_cur[1]) < 1e-4), None)
            if nxt is None:
                break
            used[nxt] = True
            v_cur = keep[nxt][1]
            ring.append(Vector((v_cur[0], v_cur[1], 0.0)))
        if len(ring) > 3 and (ring[-1] - ring[0]).length < 1e-4:
            ring.pop()
        if len(ring) >= 3:
            loops.append((ring, True))
    return loops


def apply_spline_pro_ops(context, obj, operation):
    """Apply Pro Spline operations (Offset, Fillet, Bridge, Trim, Resample, 2D Boolean) on ``obj``."""
    _require_curve(obj)
    p = operation["parameters"]
    op = p["operation"]
    splines = list(obj.data.splines)
    if not splines:
        raise RefusalError("spline_pro_ops requires at least one spline", code="VALIDATION")

    extracted = [_extract_spline_pts(s) for s in splines]
    out_loops = []
    if op == "OFFSET_OUTLINE":
        for pts, cyc in extracted:
            out_loops.append((pts, cyc))
            out_loops.append((_offset_loop(pts, cyc, float(p["offset_distance"])), cyc))
    elif op == "CHAMFER_FILLET":
        for pts, cyc in extracted:
            out_loops.append((_chamfer_fillet_loop(pts, cyc, float(p["fillet_radius"]), int(p["fillet_segments"])), cyc))
    elif op == "RESAMPLE_ARC_LENGTH":
        for pts, cyc in extracted:
            out_loops.append((_resample_arc_length(pts, cyc, int(p["resample_count"])), cyc))
    elif op == "TRIM_ENDPOINTS":
        for pts, cyc in extracted:
            out_loops.append((_trim_loop(pts, cyc, float(p["trim_start"]), float(p["trim_end"])), False))
    elif op == "BRIDGE_SPLINES":
        second = None
        ref2 = p.get("second_spline_object")
        if ref2:
            so = (getattr(context, "objects", {}).get(ref2)
                  or getattr(context, "aliases", {}).get(ref2)
                  or context.scene.objects.get(ref2))
            if so is not None and so.type == "CURVE" and so.data.splines:
                if abs(obj.matrix_world.determinant()) < 1e-12:
                    raise RefusalError("spline_pro_ops: target curve has singular transform", code="VALIDATION")
                pts2, cyc2 = _extract_spline_pts(so.data.splines[0])
                inv = obj.matrix_world.inverted() @ so.matrix_world
                second = ([inv @ v for v in pts2], cyc2)
        if second is None and len(extracted) >= 2:
            second = extracted[1]
        if second is None:
            raise RefusalError("BRIDGE_SPLINES needs >=2 splines or second_spline_object", code="VALIDATION")
        pts_a, cyc_a = extracted[0]
        pts_b, cyc_b = second
        out_loops = [(pts_a, cyc_a), ([pts_a[-1].copy(), pts_b[0].copy()], False), (pts_b, cyc_b)]
    elif op in {"BOOLEAN_2D", "BOOLEAN_3D"}:
        ref2 = p.get("second_spline_object")
        so = (getattr(context, "objects", {}).get(ref2)
              or getattr(context, "aliases", {}).get(ref2)
              or context.scene.objects.get(ref2)) if ref2 else None
        if so is None or so.type != "CURVE" or not so.data.splines:
            raise RefusalError(f"{op} requires a valid second CURVE object", code="VALIDATION")
        if abs(obj.matrix_world.determinant()) < 1e-12:
            raise RefusalError("spline_pro_ops: target curve has singular transform", code="VALIDATION")
        pts_a, _ = extracted[0]
        pts_b_raw, _ = _extract_spline_pts(so.data.splines[0])
        inv = obj.matrix_world.inverted() @ so.matrix_world
        pts_b = [inv @ v for v in pts_b_raw]
        if op == "BOOLEAN_3D":
            out_loops = boolean_3d_loops(pts_a, pts_b, p["boolean_op"], _boolean_2d_loops)
        else:
            poly_a = [(v.x, v.y) for v in pts_a]
            poly_b = [(v.x, v.y) for v in pts_b]
            out_loops = _boolean_2d_loops(poly_a, poly_b, p["boolean_op"])
    elif op == "SWEEP":
        ref_prof = p.get("sweep_profile_object")
        po = (getattr(context, "objects", {}).get(ref_prof)
              or getattr(context, "aliases", {}).get(ref_prof)
              or context.scene.objects.get(ref_prof)) if ref_prof else None
        if po is None or po.type != "CURVE" or not po.data.splines:
            raise RefusalError("SWEEP requires a valid sweep_profile_object CURVE", code="VALIDATION")
        prof_pts, prof_cyc = _extract_spline_pts(po.data.splines[0])
        path_pts, path_cyc = extracted[0]
        if len(path_pts) < int(p.get("resample_count", 24)):
            path_pts = _resample_arc_length(path_pts, path_cyc, max(8, int(p.get("resample_count", 24))))
        path_world = [obj.matrix_world @ v for v in path_pts]
        base_nm = obj.name.split("_", 3)[-1] if obj.name.startswith("__angelo_copy_") else obj.name
        out_name = p.get("output_mesh_name") or f"{base_nm}_Sweep"
        sw_obj = sweep_profile_to_mesh(
            context.scene, out_name, prof_pts, prof_cyc, path_world, path_cyc,
            twist_deg=float(p.get("sweep_twist_deg", 0.0)),
            taper=float(p.get("sweep_taper", 1.0)),
            cap_ends=bool(p.get("cap_ends", True)), context=context,
        )
        _update_stage(context)
        return _readback(obj, operation, spline_pro={
            "operation": op, "mesh_object": sw_obj.name if sw_obj else None,
            "vertices": len(sw_obj.data.vertices) if sw_obj else 0,
            "faces": len(sw_obj.data.polygons) if sw_obj else 0,
        })
    elif op == "LOFT":
        sections = [([obj.matrix_world @ v for v in pts], cyc) for pts, cyc in extracted]
        ref2 = p.get("second_spline_object")
        if ref2:
            so = (getattr(context, "objects", {}).get(ref2)
                  or getattr(context, "aliases", {}).get(ref2)
                  or context.scene.objects.get(ref2))
            if so is not None and so.type == "CURVE":
                for sp in so.data.splines:
                    spts, scyc = _extract_spline_pts(sp)
                    sections.append(([so.matrix_world @ v for v in spts], scyc))
        rails = []
        for rref in p.get("rail_spline_objects") or ():
            ro = (getattr(context, "objects", {}).get(rref)
                  or getattr(context, "aliases", {}).get(rref)
                  or context.scene.objects.get(rref))
            if ro is not None and ro.type == "CURVE" and ro.data.splines:
                rpts, rcyc = _extract_spline_pts(ro.data.splines[0])
                rails.append(([ro.matrix_world @ v for v in rpts], rcyc))
        if len(sections) < 2:
            raise RefusalError("LOFT requires >=2 cross-section splines (on target curve or second_spline_object)", code="VALIDATION")
        base_nm = obj.name.split("_", 3)[-1] if obj.name.startswith("__angelo_copy_") else obj.name
        out_name = p.get("output_mesh_name") or f"{base_nm}_Loft"
        lf_obj = loft_multi_rail_to_mesh(
            context.scene, out_name, sections, rails,
            v_segments=int(p.get("loft_segments", 24)),
            cap_ends=bool(p.get("cap_ends", True)),
            resample_fn=_resample_arc_length, context=context,
        )
        _update_stage(context)
        return _readback(obj, operation, spline_pro={
            "operation": op, "mesh_object": lf_obj.name if lf_obj else None,
            "section_count": len(sections), "rail_count": len(rails),
            "vertices": len(lf_obj.data.vertices) if lf_obj else 0,
            "faces": len(lf_obj.data.polygons) if lf_obj else 0,
        })

    _write_poly_splines(obj.data, out_loops)
    _update_stage(context)
    total_pts = sum(len(s.points) for s in obj.data.splines)
    return _readback(obj, operation, spline_pro={
        "operation": op, "spline_count": len(obj.data.splines), "point_count": total_pts,
    })
