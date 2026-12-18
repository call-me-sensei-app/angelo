# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""STEP ADVANCED_FACE trim loop sampler & curved entity tessellation orchestrator."""

import math

from .cad_nurbs_eval import (
    _Vec3,
    _fvals,
    _split_step_args,
    _step_bool,
    _step_ref,
    _step_refs,
    eval_nurbs_curve,
)
from .cad_step_surfaces import (
    _CURVED_SURFACE_TYPES,
    _axis_frame,
    _parse_step_bspline_curve_data,
    _tessellate_step_curved_surface,
)


def _sample_step_edge_curve(entities, pts, dirs, p_start, p_end, geom_id, forward, scale, arc_segs=16):
    """Sample a STEP EDGE_CURVE (LINE, CIRCLE, B_SPLINE_CURVE) from p_start to p_end."""
    if geom_id is not None and geom_id in entities:
        gtype, gbody = entities[geom_id]
        if gtype == "CIRCLE":
            args = _split_step_args(gbody)
            pl_id = _step_ref(args[1]) if len(args) > 1 else _step_ref(gbody)
            nums = _fvals(args[2] if len(args) > 2 else gbody)
            if pl_id is not None and nums:
                orig, xa, ya, _za = _axis_frame(entities, pts, dirs, pl_id)
                r = abs(nums[-1]) * scale
                d0 = _Vec3(p_start) - orig
                d1 = _Vec3(p_end) - orig
                a0 = math.atan2(d0.dot(ya), d0.dot(xa))
                a1 = math.atan2(d1.dot(ya), d1.dot(xa))
                is_full = math.dist(p_start, p_end) <= max(1e-6, r * 1e-5)
                if is_full:
                    da = (2.0 * math.pi) if forward else (-2.0 * math.pi)
                elif forward:
                    da = (a1 - a0) % (2.0 * math.pi)
                    if da < 1e-7:
                        da = 2.0 * math.pi
                else:
                    da = -((a0 - a1) % (2.0 * math.pi))
                    if abs(da) < 1e-7:
                        da = -2.0 * math.pi
                n_s = max(4, int(math.ceil(abs(da) / (2.0 * math.pi) * max(16, arc_segs))))
                out = []
                for k in range(n_s + 1):
                    th = a0 + da * (k / float(n_s))
                    pt = orig + (xa * math.cos(th) + ya * math.sin(th)) * r
                    out.append((pt.x, pt.y, pt.z))
                if not is_full:
                    out[0] = p_start
                    out[-1] = p_end
                return out
        elif gtype in {"B_SPLINE_CURVE_WITH_KNOTS", "B_SPLINE_CURVE"}:
            cpts, w, knots, deg = _parse_step_bspline_curve_data(gbody, pts)
            if len(cpts) >= 2:
                sampled = eval_nurbs_curve(cpts, w, knots, deg, n_samples=max(8, arc_segs))
                if math.dist(sampled[0], p_end) + math.dist(sampled[-1], p_start) < math.dist(sampled[0], p_start) + math.dist(sampled[-1], p_end):
                    sampled = list(reversed(sampled))
                sampled[0] = p_start
                sampled[-1] = p_end
                return sampled
    # Straight ruling / LINE: subdivide lightly for accurate UV boundary tracking
    n_sub = 4
    return [
        (
            p_start[0] + (p_end[0] - p_start[0]) * (k / float(n_sub)),
            p_start[1] + (p_end[1] - p_start[1]) * (k / float(n_sub)),
            p_start[2] + (p_end[2] - p_start[2]) * (k / float(n_sub)),
        )
        for k in range(n_sub + 1)
    ]


def _sample_step_edge_loop(loop_id, bound_orient, entities, pts, dirs, vpts, edge_curves, orient_edges, edge_loops, scale, segs):
    """Walk EDGE_LOOP -> ORIENTED_EDGE -> EDGE_CURVE into an ordered 3D boundary polyline."""
    oe_ids = edge_loops.get(loop_id, ())
    if not oe_ids:
        return []
    ordered_oes = list(oe_ids) if bound_orient else list(reversed(oe_ids))
    poly = []
    for oe_id in ordered_oes:
        if oe_id not in orient_edges:
            continue
        ec_id, oe_orient = orient_edges[oe_id]
        if ec_id not in edge_curves:
            continue
        v1_id, v2_id, geom_id, ec_same_sense = edge_curves[ec_id]
        if v1_id not in vpts or v2_id not in vpts:
            continue
        eff_orient = oe_orient if bound_orient else (not oe_orient)
        p_start, p_end = (vpts[v1_id], vpts[v2_id]) if eff_orient else (vpts[v2_id], vpts[v1_id])
        forward = (ec_same_sense == eff_orient)
        seg_pts = _sample_step_edge_curve(entities, pts, dirs, p_start, p_end, geom_id, forward, scale, arc_segs=segs)
        if not seg_pts:
            continue
        if poly and math.dist(poly[-1], seg_pts[0]) <= 1e-6:
            poly.extend(seg_pts[1:])
        else:
            poly.extend(seg_pts)
    return poly


def parse_step_curved_entities(entities, pts, scale, segs=24, consumed_loops=None):
    """Tessellate curved STEP entities with ADVANCED_FACE trim loops (FACE_OUTER_BOUND / FACE_BOUND)."""
    dirs = {}
    vpts = {}
    edge_curves = {}
    orient_edges = {}
    edge_loops = {}
    face_bounds = {}
    degree_angles = False

    for eid, (etype, body) in entities.items():
        if etype == "DIRECTION":
            nums = _fvals(body)
            if len(nums) >= 3:
                dirs[eid] = (nums[0], nums[1], nums[2])
        elif etype == "VERTEX_POINT":
            refs = _step_refs(body)
            if refs and refs[0] in pts:
                vpts[eid] = pts[refs[0]]
        elif etype == "CONVERSION_BASED_UNIT" and "'DEGREE'" in body.upper():
            degree_angles = True

    for eid, (etype, body) in entities.items():
        if etype == "EDGE_CURVE":
            args = _split_step_args(body)
            if len(args) >= 4:
                v1, v2, gid = _step_ref(args[1]), _step_ref(args[2]), _step_ref(args[3])
                ss = _step_bool(args[4], True) if len(args) > 4 else True
                if v1 in vpts and v2 in vpts:
                    edge_curves[eid] = (v1, v2, gid, ss)
            else:
                refs = _step_refs(body)
                if len(refs) >= 2 and refs[0] in vpts and refs[1] in vpts:
                    edge_curves[eid] = (refs[0], refs[1], refs[2] if len(refs) >= 3 else None, ".F." not in body.upper())

    for eid, (etype, body) in entities.items():
        if etype == "ORIENTED_EDGE":
            args = _split_step_args(body)
            if len(args) >= 4:
                ec_id = _step_ref(args[3])
                ori = _step_bool(args[4], True) if len(args) > 4 else True
                if ec_id in edge_curves:
                    orient_edges[eid] = (ec_id, ori)
            else:
                refs = _step_refs(body)
                if refs and refs[0] in edge_curves:
                    orient_edges[eid] = (refs[0], ".F." not in body.upper())

    for eid, (etype, body) in entities.items():
        if etype == "EDGE_LOOP":
            edge_loops[eid] = _step_refs(body)
        elif etype in {"FACE_OUTER_BOUND", "FACE_BOUND"}:
            args = _split_step_args(body)
            lp_id = _step_ref(args[1]) if len(args) > 1 else _step_ref(body)
            ori = _step_bool(args[2], True) if len(args) > 2 else (".F." not in body.upper())
            if lp_id is not None:
                face_bounds[eid] = (lp_id, etype == "FACE_OUTER_BOUND", ori)

    verts, faces, edges = [], [], []
    referenced_surfaces = set()
    referenced_curves = {g for (_, _, g, _) in edge_curves.values() if g is not None}

    # 1. Trimmed ADVANCED_FACE curved surfaces
    for eid, (etype, body) in entities.items():
        if etype != "ADVANCED_FACE":
            continue
        args = _split_step_args(body)
        if len(args) < 3:
            continue
        bound_ids = _step_refs(args[1])
        surf_id = _step_ref(args[2])
        face_same_sense = _step_bool(args[3], True) if len(args) > 3 else True
        if surf_id is None or surf_id not in entities:
            continue
        if entities[surf_id][0] not in _CURVED_SURFACE_TYPES:
            continue

        referenced_surfaces.add(surf_id)
        outer_loops_3d, inner_loops_3d = [], []
        for bid in bound_ids:
            if bid not in face_bounds:
                continue
            lp_id, is_outer, b_ori = face_bounds[bid]
            if consumed_loops is not None:
                consumed_loops.add(lp_id)
            poly3 = _sample_step_edge_loop(
                lp_id, b_ori, entities, pts, dirs, vpts, edge_curves, orient_edges, edge_loops, scale, segs,
            )
            if len(poly3) >= 2:
                if is_outer:
                    outer_loops_3d.append(poly3)
                else:
                    inner_loops_3d.append(poly3)

        sv, sf = _tessellate_step_curved_surface(
            surf_id, entities, pts, dirs, scale, segs,
            outer_loops_3d=outer_loops_3d, inner_loops_3d=inner_loops_3d,
            flip_winding=(not face_same_sense), degree_angles=degree_angles,
        )
        if sv and sf:
            base = len(verts)
            verts.extend(sv)
            faces.extend([[vi + base for vi in f] for f in sf])

    # 2. Standalone untrimmed curved surfaces & free curves (backward compatibility)
    for eid, (etype, body) in entities.items():
        if etype in _CURVED_SURFACE_TYPES:
            if eid in referenced_surfaces:
                continue
            sv, sf = _tessellate_step_curved_surface(
                eid, entities, pts, dirs, scale, segs, degree_angles=degree_angles,
            )
            if sv and sf:
                base = len(verts)
                verts.extend(sv)
                faces.extend([[vi + base for vi in f] for f in sf])
        elif etype == "B_SPLINE_CURVE_WITH_KNOTS" and eid not in referenced_curves:
            cpts, w, knots, deg = _parse_step_bspline_curve_data(body, pts)
            if len(cpts) >= 2:
                sampled = eval_nurbs_curve(cpts, w, knots, deg, n_samples=segs)
                b = len(verts)
                verts.extend(sampled)
                for k in range(len(sampled) - 1):
                    edges.append((b + k, b + k + 1))
        elif etype == "CIRCLE" and not faces and eid not in referenced_curves:
            refs = _step_refs(body)
            nums = _fvals(body)
            if refs and nums:
                orig, xa, ya, _za = _axis_frame(entities, pts, dirs, refs[0])
                r = abs(nums[-1]) * scale
                b = len(verts)
                for iu in range(segs):
                    th = 2.0 * math.pi * iu / float(segs)
                    p = orig + (xa * math.cos(th) + ya * math.sin(th)) * r
                    verts.append((p.x, p.y, p.z))
                    edges.append((b + iu, b + ((iu + 1) % segs)))
    return verts, faces, edges
