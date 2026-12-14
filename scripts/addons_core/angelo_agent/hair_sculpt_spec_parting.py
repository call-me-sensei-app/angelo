# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Declarative parting-line, crown-whorl, and scalp-hairline root seating + root-hygiene audit.

Supports ``PARTING_LINE``, ``WHORL``, ``PARTING_AND_WHORL`` (with ``layered`` or deep concave
``scalp_valley`` parting dip + arched crown takeoff), plus ``hairline`` nape/sideburn seating.
"""

import json
import math

import bmesh
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree

from . import hair_sculpt_camera_trace as ctrace
from . import hair_sculpt_collision as hcoll
from . import hair_sculpt_depth_fit as dfit

PARTING_STYLES = frozenset({'PARTING_LINE', 'WHORL', 'PARTING_AND_WHORL'})
ROOT_ANCHORS = frozenset({'none', 'parting', 'whorl', 'hairline'})


def _quintic(t):
    t = max(0.0, min(1.0, float(t)))
    return t * t * t * (10.0 - 15.0 * t + 6.0 * t * t)


def _project_onto_bvh(pt, bvh, ref_center):
    """Project 3D point onto ``bvh`` and return ``(loc, outward_normal)``."""
    v, rc = Vector(pt), Vector(ref_center)
    rad = v - rc
    loc = nrm = None
    if rad.length > 1e-6:
        d = rad.normalized()
        loc, nrm, _fi, _dist = bvh.ray_cast(rc + d * max(0.35, rad.length * 2.5), -d)
    if loc is None:
        loc, nrm, _fi, _dist = bvh.find_nearest(v)
    if loc is None:
        return v, (rad.normalized() if rad.length > 1e-6 else Vector((0.0, 0.0, 1.0)))
    out_n = (loc - rc).normalized() if (loc - rc).length > 1e-6 else Vector((0.0, 0.0, 1.0))
    return loc, (nrm.normalized() if (nrm is not None and nrm.length > 1e-6 and nrm.dot(out_n) > 0.15) else out_n)


def _top_px_to_scalp(px, top_cam, scene, scalp_bvh, ref_center, img_w, img_h):
    ro, rd = ctrace.camera_ray_from_px(top_cam, scene, (float(px[0]), float(px[1])), img_w, img_h)
    loc, nrm, _fi, _d = scalp_bvh.ray_cast(ro, rd)
    if loc is not None:
        out_n = (loc - Vector(ref_center)).normalized()
        return loc, (nrm.normalized() if (nrm is not None and nrm.length > 1e-6 and nrm.dot(out_n) > 0.15) else out_n)
    return _project_onto_bvh(ro + rd * max(0.0, (Vector(ref_center) - ro).dot(rd)), scalp_bvh, ref_center)


def _resample_polyline_3d(pts, n=48):
    if len(pts) < 2:
        return list(pts)
    cum = [0.0]
    for i in range(1, len(pts)):
        cum.append(cum[-1] + (pts[i] - pts[i - 1]).length)
    if cum[-1] < 1e-6:
        return [pts[0].copy() for _ in range(n)]
    out, seg = [], 0
    for k in range(n):
        target = cum[-1] * (k / float(n - 1))
        while seg < len(cum) - 2 and cum[seg + 1] < target:
            seg += 1
        f = max(0.0, min(1.0, (target - cum[seg]) / max(cum[seg + 1] - cum[seg], 1e-9)))
        out.append(pts[seg].lerp(pts[seg + 1], f))
    return out


def build_parting_guide(spec, scalp_bvh, head_frame, cams=None, scene=None):
    """Resolve optional declarative ``parting`` config into scalp-projected 3D polyline + whorl data."""
    cfg = spec.get('parting')
    if not isinstance(cfg, dict) or scalp_bvh is None:
        return None
    rc = Vector(head_frame['center'])
    img_w = int(spec.get('img_w', 512))
    img_h = int(spec.get('img_h', 512))
    top_cam = (cams or {}).get('top')

    line_pts = []
    if cfg.get('line_xyz'):
        raw = [Vector(p) for p in cfg['line_xyz']]
        line_pts = [_project_onto_bvh(p, scalp_bvh, rc)[0] for p in _resample_polyline_3d(raw, 48)]
    elif cfg.get('line_top_px') and top_cam is not None and scene is not None:
        raw = [_top_px_to_scalp(px, top_cam, scene, scalp_bvh, rc, img_w, img_h)[0] for px in cfg['line_top_px']]
        line_pts = [_project_onto_bvh(p, scalp_bvh, rc)[0] for p in _resample_polyline_3d(raw, 48)]

    whorl_loc, whorl_nrm = None, None
    if cfg.get('whorl_xyz'):
        whorl_loc, whorl_nrm = _project_onto_bvh(cfg['whorl_xyz'], scalp_bvh, rc)
    elif cfg.get('whorl_top_px') and top_cam is not None and scene is not None:
        whorl_loc, whorl_nrm = _top_px_to_scalp(cfg['whorl_top_px'], top_cam, scene, scalp_bvh, rc, img_w, img_h)
    elif line_pts:
        whorl_loc, whorl_nrm = _project_onto_bvh(line_pts[0], scalp_bvh, rc)

    line_nrms = [_project_onto_bvh(p, scalp_bvh, rc)[1] for p in line_pts] if line_pts else []
    seat_mode = str(cfg.get('seat_mode', 'layered')).lower()
    is_valley = seat_mode == 'scalp_valley'
    return {
        'style': str(cfg.get('style', 'PARTING_AND_WHORL' if (line_pts and whorl_loc) else ('PARTING_LINE' if line_pts else 'WHORL'))).upper(),
        'line_pts': line_pts, 'line_nrms': line_nrms, 'whorl_loc': whorl_loc, 'whorl_nrm': whorl_nrm,
        'clearance_m': float(cfg.get('clearance_mm', 2.0 if is_valley else 1.4)) * 0.001,
        'groove_depth_m': float(cfg.get('groove_depth_mm', 13.5 if is_valley else 8.5)) * 0.001,
        'groove_sigma_m': float(cfg.get('groove_width_mm', 15.0 if is_valley else 20.0)) * 0.001,
        'pillow_lift_m': float(cfg.get('pillow_lift_mm', 4.5 if is_valley else 0.0)) * 0.001,
        'valley_clear_m': float(cfg.get('valley_clearance_mm', 2.2 if is_valley else 3.0)) * 0.001,
        'seat_mode': seat_mode, 'preserve_arch': bool(cfg.get('preserve_arch', is_valley)),
        'default_arch_m': float(cfg.get('default_arch_mm', 10.5 if is_valley else 8.5)) * 0.001,
        'default_part_offset_m': float(cfg.get('part_offset_mm', 1.2)) * 0.001,
        'default_blend_v': max(0.18, min(0.55, float(cfg.get('blend_end_v', 0.34)))),
        'scalp_bvh': scalp_bvh, 'ref_center': rc,
    }


def _sample_parting_line(guide, t):
    pts, nrms = guide['line_pts'], guide['line_nrms']
    if not pts:
        return None, None, None
    t = max(0.0, min(1.0, float(t)))
    pos = t * (len(pts) - 1)
    i0 = min(int(math.floor(pos)), len(pts) - 1)
    i1 = min(i0 + 1, len(pts) - 1)
    f = pos - i0
    p = pts[i0].lerp(pts[i1], f)
    n = nrms[i0].lerp(nrms[i1], f)
    n = n.normalized() if n.length > 1e-6 else Vector((0.0, 0.0, 1.0))
    j0 = max(0, i0 - 1)
    j1 = min(len(pts) - 1, i1 + 1)
    tan = pts[j1] - pts[j0]
    tan = tan.normalized() if tan.length > 1e-6 else Vector((0.0, 1.0, 0.0))
    return p, n, tan


def _read_lock_rings(obj):
    meta = json.loads(obj.get('angelo_hair_wall_meta') or '{}')
    nu, nv = int(meta.get('n_u', 0)), int(meta.get('n_v', 0))
    if nu < 2 or nv < 4 or len(obj.data.vertices) != 2 * (nv - 1) * nu + 1: return None
    mw, body_v = obj.matrix_world.copy(), nv - 1
    rings = [([mw @ obj.data.vertices[r * nu + u].co for u in range(nu)],
              [mw @ obj.data.vertices[(body_v + r) * nu + u].co for u in range(nu)]) for r in range(body_v)]
    return rings, nu, nv, 2 * body_v * nu


def _write_lock_rings(obj, rings, nu, nv):
    mw_inv, body_v, verts = obj.matrix_world.inverted(), nv - 1, obj.data.vertices
    for r, (front, back) in enumerate(rings):
        for u in range(nu):
            verts[r * nu + u].co = mw_inv @ front[u]
            verts[(body_v + r) * nu + u].co = mw_inv @ back[u]
    obj.data.update()


def infer_root_anchor(lk, lay):
    """Determine root anchor mode ('parting' | 'whorl' | 'hairline' | 'tie' | 'none') for a lock."""
    explicit = lk.get('root_anchor', lay.get('root_anchor'))
    if explicit: return str(explicit).lower()
    if lk.get('part_t_range') is not None: return 'parting'
    if lk.get('whorl_angle_range') is not None: return 'whorl'
    return 'none'


def carve_parting_valley_on_bmesh(
    bm, parting_pts, head_frame, groove_sigma_m=0.020, groove_depth_m=0.0085, valley_clear_m=0.003, pillow_lift_m=0.0,
):
    """Carve a concave parting groove along ``parting_pts`` with optional flanking crown pillow arches."""
    if not parting_pts or len(parting_pts) < 2:
        return
    rc = Vector(head_frame['center'])
    rx, ry, rz = (max(float(r), 1e-4) for r in head_frame['radii'])
    pts_u = [(Vector(p) - rc).normalized() for p in parting_pts if (Vector(p) - rc).length > 1e-5]
    if len(pts_u) < 2:
        return
    z_floor = rc.z + rz * 0.25
    sigma = max(float(groove_sigma_m), 0.005)
    inv2s2 = 1.0 / (2.0 * sigma * sigma)
    p_lift = max(0.0, float(pillow_lift_m))
    max_d2 = (sigma * (4.2 if p_lift > 1e-6 else 3.2)) ** 2
    for v in bm.verts:
        if v.co.z < z_floor:
            continue
        rel = v.co - rc
        r_cur = rel.length
        if r_cur < 1e-5:
            continue
        d_u = rel / r_cur
        best_d2 = 1e9
        for i in range(len(pts_u) - 1):
            a, b = pts_u[i] * r_cur, pts_u[i + 1] * r_cur
            ab = b - a
            ab2 = ab.length_squared
            t = max(0.0, min(1.0, (rel - a).dot(ab) / ab2)) if ab2 > 1e-9 else 0.0
            d2 = (rel - (a + ab * t)).length_squared
            if d2 < best_d2:
                best_d2 = d2
        if best_d2 > max_d2:
            continue
        g = math.exp(-best_d2 * inv2s2)
        r_skull = 1.0 / math.sqrt((d_u.x / rx) ** 2 + (d_u.y / ry) ** 2 + (d_u.z / rz) ** 2)
        r_target = max(r_skull + valley_clear_m, r_cur - groove_depth_m)
        carve_w = 1.0 if p_lift > 1e-6 else 0.90
        r_new = r_cur - max(0.0, r_cur - r_target) * (carve_w * g)
        if p_lift > 1e-6:
            dist = math.sqrt(best_d2)
            # Smooth bimodal pillow arches flanking the concave parting dip!
            r_new += p_lift * math.exp(-((dist - 1.75 * sigma) / (0.95 * sigma)) ** 2)
        v.co = rc + d_u * r_new


def _apply_arched_takeoff(rings, nu, nv, p0, p1, n_mid, side_dir, clearance_m, arch_m, blend_v, root_thick_m=0.0005, ref_center=None, surf_bvh=None, preserve_arch=False):
    """Seat v=0 broadly flush on the parting valley along [p0, p1] and drape smoothly over the carved dome ``surf_bvh``."""
    body_v = nv - 1
    join_r = max(2, min(body_v - 2, int(round(blend_v * body_v))))
    jf, jb = rings[join_r]
    join_ctr = sum(jf + jb, Vector((0, 0, 0))) / float(2 * nu)
    nf_, nb_ = rings[min(body_v - 1, join_r + 1)]
    pf_, pb_ = rings[max(0, join_r - 1)]
    next_ctr = sum(nf_ + nb_, Vector((0, 0, 0))) / float(2 * nu)
    prev_ctr = sum(pf_ + pb_, Vector((0, 0, 0))) / float(2 * nu)
    join_span = jf[-1] - jf[0]
    join_u_dir = join_span.normalized() if join_span.length > 1e-6 else Vector((1.0, 0.0, 0.0))
    join_w = max(join_span.length, 0.006)
    join_n = (sum(jf, Vector((0, 0, 0))) - sum(jb, Vector((0, 0, 0)))) / float(nu)
    join_th, join_n_dir = max(join_n.length, 0.0015), (join_n.normalized() if join_n.length > 1e-6 else n_mid)
    root_ctr = 0.5 * (p0 + p1) + n_mid * clearance_m
    flow_vec = join_ctr - root_ctr
    chord_len = max(flow_vec.length, 0.008)
    flow_dir = flow_vec / chord_len
    root_edge = p1 - p0
    root_w = max(root_edge.length, 0.008)
    raw_u = root_edge.normalized() if root_edge.length > 1e-6 else join_u_dir
    if abs(raw_u.dot(flow_dir)) > 0.65:
        ortho = n_mid.cross(flow_dir)
        root_u_dir = ortho.normalized() if ortho.length > 1e-6 else join_u_dir
    else:
        tan_u = raw_u - n_mid * raw_u.dot(n_mid)
        root_u_dir = tan_u.normalized() if tan_u.length > 1e-6 else join_u_dir
    if join_u_dir.dot(root_u_dir) < 0.0:
        root_u_dir = -root_u_dir
    flow_tan = flow_dir - n_mid * flow_dir.dot(n_mid)
    flow_tan = flow_tan.normalized() if flow_tan.length > 1e-6 else flow_dir
    lift_w = min(0.62, max(0.18, (arch_m / 0.014) * 0.48)) if preserve_arch else min(0.35, max(0.12, (arch_m / 0.016) * 0.28))
    t0_dir = (flow_tan * (1.0 - (0.35 if preserve_arch else 0.20) * lift_w) + n_mid * lift_w).normalized()
    t1_raw = next_ctr - prev_ctr
    t1_dir = t1_raw.normalized() if t1_raw.length > 1e-6 else flow_dir
    m0, m1 = t0_dir * min(chord_len * 0.55, 0.036), t1_dir * min(chord_len * 0.55, 0.036)
    j_off_f, j_off_b = [jf[u] - join_ctr for u in range(nu)], [jb[u] - join_ctr for u in range(nu)]
    rc_v = Vector(ref_center) if ref_center is not None else None
    r0_len, rj_len = ((root_ctr - rc_v).length, (join_ctr - rc_v).length) if rc_v is not None else (0.0, 0.0)
    max_arch_lift = min(arch_m * 0.85, 0.016) if preserve_arch else min(arch_m * 0.35, 0.004)
    j_rad_off = 0.0
    if surf_bvh is not None and rc_v is not None and not preserve_arch:
        j_rad_off = (join_ctr - rc_v).length - (_project_onto_bvh(join_ctr, surf_bvh, rc_v)[0] - rc_v).length
    out_mix = flow_tan * 0.65 + side_dir * 0.35
    out_mix = out_mix.normalized() if out_mix.length > 1e-5 else flow_tan
    arch_ctrs = None
    if preserve_arch:
        eff_a = min(arch_m, chord_len * 0.28)
        apex = root_ctr + out_mix * (max((join_ctr - root_ctr).dot(out_mix), 0.016) * 0.78) + n_mid * (eff_a * 1.75)
        dense = [(((1 - t) ** 2) * root_ctr + (2 * (1 - t) * t) * apex + (t * t) * join_ctr) for t in (k / 24.0 for k in range(25))]
        arch_ctrs = _resample_polyline_3d(dense, join_r + 1)
    for r in range(join_r):
        tau = r / float(join_r)
        if arch_ctrs is not None:
            b_ctr = arch_ctrs[r]
        else:
            t2, t3 = tau * tau, tau * tau * tau
            b_ctr = (2 * t3 - 3 * t2 + 1) * root_ctr + (t3 - 2 * t2 + tau) * m0 + (-2 * t3 + 3 * t2) * join_ctr + (t3 - t2) * m1
        if not preserve_arch and surf_bvh is not None and rc_v is not None and r > 0:
            s_loc, s_n = _project_onto_bvh(b_ctr, surf_bvh, rc_v)
            b_ctr = s_loc + s_n * (clearance_m * (1.0 - tau) + j_rad_off * (tau * tau))
        elif not preserve_arch and rc_v is not None:
            rel_b = b_ctr - rc_v
            r_b, r_env = rel_b.length, r0_len * (1.0 - tau) + rj_len * tau + max_arch_lift * math.sin(math.pi * tau)
            if r_b > r_env and r_b > 1e-5:
                b_ctr = rc_v + rel_b * (r_env / r_b)
        w_blend = _quintic(tau)
        n_dir = n_mid.lerp(join_n_dir, w_blend); n_dir = n_dir.normalized() if n_dir.length > 1e-6 else n_mid
        u_dir = root_u_dir.lerp(join_u_dir, w_blend); u_dir = u_dir - n_dir * u_dir.dot(n_dir)
        u_dir = u_dir.normalized() if u_dir.length > 1e-6 else join_u_dir
        cur_w, th_t = root_w * (1.0 - w_blend) + join_w * w_blend, min(1.0, tau / 0.45)
        st = th_t * th_t * (3.0 - 2.0 * th_t); cur_th = root_thick_m * (1.0 - st) + join_th * st
        new_f, new_b = [], []
        for u in range(nu):
            uf = (u / float(nu - 1)) - 0.5
            rd = n_dir * (0.5 * cur_th * (0.45 + 0.55 * (1.0 - abs(2.0 * uf) if nu >= 3 else 0.5)))
            uw = u_dir * (uf * cur_w)
            new_f.append(b_ctr + (uw + rd).lerp(j_off_f[u], w_blend))
            new_b.append(b_ctr + (uw - rd).lerp(j_off_b[u], w_blend))
        rings[r] = (new_f, new_b)
    end_sm = min(body_v - 2, join_r + 2)
    keep_arch = (surf_bvh is not None) or preserve_arch
    start_sm = max(1, join_r - 1) if keep_arch else 1
    for _ in range(2 if keep_arch else 4):
        ctrs = [sum(f + b, Vector((0, 0, 0))) / float(2 * nu) for f, b in rings]
        for r in range(start_sm, end_sm + 1):
            d = (ctrs[r] * 0.50 + (ctrs[r - 1] + ctrs[r + 1]) * 0.25) - ctrs[r]
            rings[r] = ([p + d for p in rings[r][0]], [p + d for p in rings[r][1]])
    if preserve_arch:
        for _ in range(5):
            ctrs = [sum(f + b, Vector((0, 0, 0))) / float(2 * nu) for f, b in rings]
            hit = False
            for r in range(1, min(body_v - 1, join_r + 1)):
                va, vb = ctrs[r] - ctrs[r - 1], ctrs[r + 1] - ctrs[r]
                if va.length > 1e-4 and vb.length > 1e-4 and math.degrees(va.angle(vb)) > 31.5:
                    d = (ctrs[r - 1].lerp(ctrs[r + 1], 0.5) - ctrs[r]) * 0.30
                    rings[r] = ([p + d for p in rings[r][0]], [p + d for p in rings[r][1]])
                    hit = True
            if not hit:
                break


def compute_root_anchor_frame(anchor, guide, scalp_bvh, ref_center, lk, lay, *, mid_ctr, root_pt=None, root_span_pts=None, guide_bvh=None):
    """Resolve broad root edge ``(p0, p1)``, scalp normal, outward side dir, arch and clearance."""
    seat_mode = (guide or {}).get('seat_mode', 'layered')
    use_guide = guide_bvh is not None and guide and seat_mode == 'layered'
    preserve_arch = bool(lk.get('preserve_arch', lay.get('preserve_arch', (guide or {}).get('preserve_arch', seat_mode == 'scalp_valley'))))
    seat_bvh = guide_bvh if use_guide else ((guide or {}).get('scalp_bvh') or scalp_bvh)
    if guide is not None and anchor in ('parting', 'whorl'):
        lay_clear = min(4.5, float(lay.get('dome_offset_mm', 14.0)) * 0.14) if seat_mode == 'scalp_valley' else guide['clearance_m'] * 1000.0
        clearance_m = 0.0 if use_guide else float(lk.get('part_clearance_mm', lay.get('part_clearance_mm', lay_clear))) * 0.001
        arch_m = float(lk.get('root_arch_mm', lay.get('root_arch_mm', guide['default_arch_m'] * 1000.0))) * 0.001
        blend_v = float(lk.get('root_blend_v', lay.get('root_blend_v', guide['default_blend_v'])))

    if anchor == 'parting' and guide is not None and guide.get('line_pts'):
        tr = lk.get('part_t_range')
        if tr is None or len(tr) != 2:
            return None
        t0, t1 = float(tr[0]), float(tr[1])
        if abs(t1 - t0) < 1e-4:
            t0, t1 = max(0.0, t0 - 0.06), min(1.0, t0 + 0.06)
        p0, _n0, _ = _sample_parting_line(guide, t0)
        p1, _n1, _ = _sample_parting_line(guide, t1)
        _pm, n_mid, tan = _sample_parting_line(guide, 0.5 * (t0 + t1))
        side_raw = n_mid.cross(tan)
        side_raw = side_raw.normalized() if side_raw.length > 1e-6 else Vector((1.0, 0.0, 0.0))
        pside = str(lk.get('part_side', '')).upper()
        if pside == 'L':
            side_dir = side_raw if side_raw.x >= 0.0 else -side_raw
        elif pside == 'R':
            side_dir = side_raw if side_raw.x <= 0.0 else -side_raw
        else:
            side_dir = side_raw if side_raw.dot(mid_ctr - 0.5 * (p0 + p1)) >= 0.0 else -side_raw
        part_off = float(lk.get('part_offset_mm', lay.get('part_offset_mm', guide['default_part_offset_m'] * 1000.0))) * 0.001
        p0_s = _project_onto_bvh(p0 + side_dir * part_off, seat_bvh, ref_center)[0]
        p1_s = _project_onto_bvh(p1 + side_dir * part_off, seat_bvh, ref_center)[0]
        return {'p0': p0_s, 'p1': p1_s, 'n_mid': n_mid, 'side_dir': side_dir, 'clearance_m': clearance_m,
                'arch_m': arch_m, 'blend_v': blend_v, 'surf_bvh': (guide_bvh if use_guide else None), 'preserve_arch': preserve_arch}

    if anchor == 'whorl' and guide is not None and guide.get('whorl_loc') is not None:
        wloc, wnrm = guide['whorl_loc'], guide['whorl_nrm']
        e_fwd = Vector((0.0, -1.0, 0.0))
        e_fwd = (e_fwd - wnrm * e_fwd.dot(wnrm)).normalized()
        e_left = wnrm.cross(e_fwd).normalized()
        e_left = -e_left if e_left.x < 0.0 else e_left
        ar = lk.get('whorl_angle_range')
        if ar is not None and len(ar) == 2:
            a0, a1 = math.radians(float(ar[0])), math.radians(float(ar[1]))
        else:
            d_mid = mid_ctr - wloc
            ang = math.atan2(d_mid.dot(e_left), d_mid.dot(e_fwd))
            a0, a1 = ang - math.radians(16.0), ang + math.radians(16.0)
        w_rad = float(lk.get('whorl_radius_mm', lay.get('whorl_radius_mm', 12.0))) * 0.001
        d0, d1 = e_fwd * math.cos(a0) + e_left * math.sin(a0), e_fwd * math.cos(a1) + e_left * math.sin(a1)
        am = 0.5 * (a0 + a1)
        side_dir = (e_fwd * math.cos(am) + e_left * math.sin(am)).normalized()
        p0_s = _project_onto_bvh(wloc + d0 * w_rad, seat_bvh, ref_center)[0]
        p1_s = _project_onto_bvh(wloc + d1 * w_rad, seat_bvh, ref_center)[0]
        return {'p0': p0_s, 'p1': p1_s, 'n_mid': wnrm, 'side_dir': side_dir, 'clearance_m': clearance_m,
                'arch_m': arch_m, 'blend_v': blend_v, 'surf_bvh': (guide_bvh if use_guide else None), 'preserve_arch': preserve_arch}

    if anchor == 'hairline' and scalp_bvh is not None:
        tuck_up = float(lk.get('hairline_tuck_mm', lay.get('hairline_tuck_mm', 7.0))) * 0.001
        blend_v = float(lk.get('root_blend_v', lay.get('root_blend_v', 0.42)))
        clearance_m = float(lk.get('hairline_clearance_mm', lay.get('hairline_clearance_mm', 0.8))) * 0.001
        if root_span_pts is not None:
            p0_raw, p1_raw = root_span_pts[0] + Vector((0.0, 0.0, tuck_up)), root_span_pts[1] + Vector((0.0, 0.0, tuck_up))
        else:
            rp = Vector(root_pt) if root_pt is not None else mid_ctr
            out_r = rp - Vector(ref_center); out_r = out_r.normalized() if out_r.length > 1e-6 else Vector((0.0, 1.0, 0.0))
            flow = mid_ctr - rp; lat = out_r.cross(flow) if flow.length > 1e-4 else Vector((0.0, 0.0, 0.0))
            lat = lat.normalized() if lat.length > 1e-4 else (Vector((0.0, 0.0, 1.0)).cross(out_r).normalized() if Vector((0.0, 0.0, 1.0)).cross(out_r).length > 1e-4 else Vector((1.0, 0.0, 0.0)))
            p0_raw, p1_raw = rp - lat * 0.006 + Vector((0.0, 0.0, tuck_up)), rp + lat * 0.006 + Vector((0.0, 0.0, tuck_up))
        p0_s, p1_s = scalp_bvh.find_nearest(p0_raw)[0], scalp_bvh.find_nearest(p1_raw)[0]
        if p0_s is None or p1_s is None:
            return None
        if (p1_s - p0_s).length < 0.006:
            orig_span = p1_raw - p0_raw
            w_dir = orig_span.normalized() if orig_span.length > 1e-6 else Vector((1.0, 0.0, 0.0))
            half, c_s = max(0.005, 0.5 * orig_span.length), 0.5 * (p0_s + p1_s)
            p0_s = scalp_bvh.find_nearest(c_s - w_dir * half)[0] or (c_s - w_dir * half)
            p1_s = scalp_bvh.find_nearest(c_s + w_dir * half)[0] or (c_s + w_dir * half)
        n_mid = (p0_s + p1_s) * 0.5 - Vector(ref_center); n_mid = n_mid.normalized() if n_mid.length > 1e-6 else Vector((0.0, 1.0, 0.0))
        side_dir = mid_ctr - 0.5 * (p0_s + p1_s); side_dir = side_dir.normalized() if side_dir.length > 1e-6 else Vector((0.0, 0.0, -1.0))
        return {'p0': p0_s, 'p1': p1_s, 'n_mid': n_mid, 'side_dir': side_dir, 'clearance_m': clearance_m,
                'arch_m': float(lk.get('root_arch_mm', lay.get('root_arch_mm', 1.8))) * 0.001,
                'blend_v': blend_v, 'surf_bvh': None, 'preserve_arch': False, 'root_thick_m': 0.0006}
    return None


def apply_root_anchor(lock_obj, guide, scalp_bvh, anatomy_bvh, ref_center, lk, lay, guide_bvh=None):
    """Apply declarative parting-line, crown-whorl, or scalp-hairline root seating to ``lock_obj``."""
    anchor = infer_root_anchor(lk, lay)
    if anchor == 'none':
        return False
    parsed = _read_lock_rings(lock_obj)
    if parsed is None:
        return False
    rings, nu, nv, _tip = parsed
    body_v = nv - 1
    mid_r = min(body_v - 1, max(2, int(round(0.45 * body_v))))
    mid_ctr = sum(rings[mid_r][0] + rings[mid_r][1], Vector((0, 0, 0))) / float(2 * nu)
    rf0 = rings[0][0]
    frame = compute_root_anchor_frame(
        anchor, guide, scalp_bvh, ref_center, lk, lay,
        mid_ctr=mid_ctr, root_span_pts=(rf0[0], rf0[-1]), guide_bvh=guide_bvh,
    )
    if frame is None:
        return False
    _apply_arched_takeoff(
        rings, nu, nv, frame['p0'], frame['p1'], frame['n_mid'], frame['side_dir'],
        frame['clearance_m'], frame['arch_m'], frame['blend_v'],
        root_thick_m=frame.get('root_thick_m', 0.0005), ref_center=ref_center,
        surf_bvh=frame['surf_bvh'], preserve_arch=frame['preserve_arch'],
    )
    _write_lock_rings(lock_obj, rings, nu, nv)
    return True


def audit_crown_and_roots(result, depsgraph):
    """Measure floating roots, pinched stems, protruding crown tabs, and single-pole pileup across all locks."""
    scalp_objs = result['built_by_layer'].get('L1_Scalp', [])
    scalp_bvh = hcoll.build_combined_world_bvh(scalp_objs, depsgraph) if scalp_objs else None
    anat_bvh = hcoll.build_combined_world_bvh(result['anatomy_objs'], depsgraph) if result.get('anatomy_objs') else None
    ref_bvh = scalp_bvh if scalp_bvh is not None else anat_bvh
    head_frame = result['head_frame']
    rc = Vector(head_frame['center'])
    rx_h, ry_h, rz_h = (max(float(v), 1e-4) for v in head_frame['radii'])
    mean_r, skull_top_z = (rx_h + ry_h + rz_h) / 3.0, rc.z + rz_h
    floating, pinched, protruding, kinks, crown_gaps = [], [], [], [], []
    crown_xy_by_layer, max_root_gap_mm, crown_root_gap_mm = {}, 0.0, 0.0
    seat_mode = (result.get('parting_guide') or {}).get('seat_mode', 'layered')
    lay_top_by_name = {l['name']: float(l.get('top_offset_mm', l.get('dome_offset_mm', 14.0)))
                       for l in (result.get('spec') or {}).get('layers', [])}

    for lname, objs in result['built_by_layer'].items():
        if lname == 'L1_Scalp': continue
        is_crown_layer = not any(k in lname.lower() for k in ('nape', 'mid1', 'l2'))
        lay_top_mm = lay_top_by_name.get(lname, 14.0)
        for o in objs:
            parsed = _read_lock_rings(o)
            if parsed is None:
                sr = o.get('angelo_sheet_root_verts')
                if sr and ref_bvh is not None:
                    sg = max((float(ref_bvh.find_nearest(o.matrix_world @ o.data.vertices[vi].co)[3] or 0.0) * 1000.0 for vi in sr if 0 <= vi < len(o.data.vertices)), default=0.0)
                    if is_crown_layer:
                        crown_root_gap_mm = max(crown_root_gap_mm, sg)
                        if sg > 2.5: crown_gaps.append({'id': o.name, 'layer': lname, 'gap_mm': round(sg, 1)})
                    else: max_root_gap_mm = max(max_root_gap_mm, sg)
                continue
            rings, nu, _nv, _tip = parsed
            (rf0, rb0), (rf1, rb1) = rings[0], rings[1]
            r0_ctr = sum(rf0 + rb0, Vector((0, 0, 0))) / float(2 * nu)
            r1_ctr = sum(rf1 + rb1, Vector((0, 0, 0))) / float(2 * nu)
            r0_w_mm, r1_w_mm = (rf0[-1] - rf0[0]).length * 1000.0, (rf1[-1] - rf1[0]).length * 1000.0
            tie_pt = o.get('angelo_tie_anchor')
            if tie_pt is not None:
                gap_mm = max(0.0, ((r0_ctr - Vector(tie_pt)).length - float(o.get('angelo_tie_radius_m', 0.018))) * 1000.0)
            else:
                dist = ref_bvh.find_nearest(r0_ctr)[3] if ref_bvh is not None else None
                gap_mm = float(dist) * 1000.0 if dist is not None else 0.0
            if not is_crown_layer: max_root_gap_mm = max(max_root_gap_mm, gap_mm)
            else:
                crown_root_gap_mm = max(crown_root_gap_mm, gap_mm)
                if gap_mm > 2.5: crown_gaps.append({'id': o.name, 'layer': lname, 'gap_mm': round(gap_mm, 1)})
            if gap_mm > (max(14.0, lay_top_mm + 4.0) if is_crown_layer else 5.0): floating.append({'id': o.name, 'layer': lname, 'gap_mm': round(gap_mm, 1)})
            if is_crown_layer:
                if tie_pt is None and r0_ctr.z > rc.z + rz_h * 0.45:
                    crown_xy_by_layer.setdefault(lname, []).append((r0_ctr.x, r0_ctr.y))
                    if r0_w_mm < 5.0 or (r1_w_mm > 2.0 and r0_w_mm < 0.45 * r1_w_mm): pinched.append({'id': o.name, 'root_w_mm': round(r0_w_mm, 1), 'ring1_w_mm': round(r1_w_mm, 1)})
                    e0 = math.sqrt(((r0_ctr.x - rc.x) / rx_h) ** 2 + ((r0_ctr.y - rc.y) / ry_h) ** 2 + ((r0_ctr.z - rc.z) / rz_h) ** 2)
                    e1 = math.sqrt(((r1_ctr.x - rc.x) / rx_h) ** 2 + ((r1_ctr.y - rc.y) / ry_h) ** 2 + ((r1_ctr.z - rc.z) / rz_h) ** 2)
                    rad_flare_mm, z_above_mm = (e0 - e1) * mean_r * 1000.0, (r0_ctr.z - skull_top_z) * 1000.0
                    if z_above_mm > max(22.0, lay_top_mm + 8.0) or rad_flare_mm > 6.0: protruding.append({'id': o.name, 'z_above_skull_mm': round(z_above_mm, 1), 'rad_flare_mm': round(rad_flare_mm, 1)})
                ctrs = [sum(f + b, Vector((0, 0, 0))) / float(2 * nu) for f, b in rings]
                bends = [math.degrees((ctrs[ri] - ctrs[ri - 1]).angle(ctrs[ri + 1] - ctrs[ri])) for ri in range(1, max(2, len(ctrs) // 2)) if (ctrs[ri] - ctrs[ri - 1]).length > 1e-4 and (ctrs[ri + 1] - ctrs[ri]).length > 1e-4]
                if bends and max(bends) > 38.0: kinks.append({'id': o.name, 'max_bend_deg': round(max(bends), 1)})

    max_pole_cluster = max((sum(1 for x1, y1 in pts_l if math.hypot(x1 - x0, y1 - y0) <= 0.010)
                            for pts_l in crown_xy_by_layer.values() for x0, y0 in pts_l), default=0)
    return {
        'seat_mode': seat_mode, 'floating_root_locks': len(floating), 'floating_details': floating[:12],
        'pinched_root_locks': len(pinched), 'pinched_details': pinched[:12],
        'protruding_root_tabs': len(protruding), 'protruding_details': protruding[:12],
        'sharp_takeoff_kinks': len(kinks), 'kink_details': sorted(kinks, key=lambda d: -d['max_bend_deg'])[:10],
        'max_root_gap_mm': round(max_root_gap_mm, 1), 'crown_root_gap_mm': round(crown_root_gap_mm, 1),
        'crown_gap_details': sorted(crown_gaps, key=lambda d: -d['gap_mm'])[:12], 'pole_pileup_count': max_pole_cluster,
    }
