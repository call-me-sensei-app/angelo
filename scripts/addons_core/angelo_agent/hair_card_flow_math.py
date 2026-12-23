# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy Hair-Card Flow Generators & Surface-Slide Collision Proxies (zero bpy)."""

import math

import numpy as np

from .hair_card_scalp_math import (
    chart_to_world,
    eval_chart_radius,
    local_to_world,
    world_to_local,
)
from .mesh_to_hair_strands import _resample_polyline, _smooth_strands_interior


def slide_collision_proxies(strands, chart, *, margin_hu=0.004, tuck_ears=False, passes=3):
    """Push non-root strand points smoothly outside head mesh, ears, neck & shoulders (excluding root ring!)."""
    if len(strands) == 0 or strands.shape[1] < 2:
        return strands, 0
    out = strands.copy()
    hu = chart["hu"]
    margin = float(margin_hu) * hu
    rest_lens = np.linalg.norm(out[:, 1:, :] - out[:, :-1, :], axis=2)
    col_grid = chart["col_grid"]
    col_pts = chart["col_pts"]
    col_nrms = chart["col_nrms"]
    n_s, n_p, _ = out.shape
    pushed = 0

    proxies = [chart["neck_proxy"], chart["shoulder_proxy"]]
    if not tuck_ears:
        proxies = list(chart["ear_proxies"]) + proxies

    for p_idx in range(max(1, int(passes))):
        flat = out[:, 1:, :].reshape(-1, 3)
        ni, nd = col_grid.query_batch_nearest(flat)
        qp = col_pts[ni]
        qn = col_nrms[ni]
        signed = np.einsum("ij,ij->i", flat - qp, qn)
        hit = (nd < 0.24 * hu) & (signed < margin)
        if np.any(hit):
            pushed += int(np.count_nonzero(hit))
            flat[hit] += (margin - signed[hit])[:, None] * qn[hit]
            out[:, 1:, :] = flat.reshape(n_s, n_p - 1, 3)

        loc = world_to_local(chart, out[:, 1:, :].reshape(-1, 3))
        any_prx = False
        for prx in proxies:
            c = prx["center"]
            r = prx["radii"] + margin
            d = (loc - c[None, :]) / np.maximum(r[None, :], 1e-6)
            d2 = np.sum(d * d, axis=1)
            inside = (d2 < 1.0) & (d2 > 1e-8)
            if np.any(inside):
                any_prx = True
                pushed += int(np.count_nonzero(inside))
                scale = 1.0 / np.sqrt(d2[inside])
                loc[inside] = c[None, :] + (loc[inside] - c[None, :]) * scale[:, None]
        if any_prx:
            out[:, 1:, :] = local_to_world(chart, loc).reshape(n_s, n_p - 1, 3)

        if p_idx < passes - 1:
            out = _smooth_strands_interior(out, weight=0.26, passes=1)
        for k in range(1, n_p):
            dv = out[:, k, :] - out[:, k - 1, :]
            dl = np.linalg.norm(dv, axis=1)
            ok = dl > 1e-9
            out[ok, k, :] = out[ok, k - 1, :] + dv[ok] * (rest_lens[ok, k - 1] / dl[ok])[:, None]

    # Final non-shortening micro push-out guarantees zero grazing head penetrations after length restore!
    flat = out[:, 1:, :].reshape(-1, 3)
    ni, nd = col_grid.query_batch_nearest(flat)
    qp, qn = col_pts[ni], col_nrms[ni]
    signed = np.einsum("ij,ij->i", flat - qp, qn)
    hit = (nd < 0.22 * hu) & (signed < margin * 0.9)
    if np.any(hit):
        pushed += int(np.count_nonzero(hit))
        flat[hit] += (margin * 0.9 - signed[hit])[:, None] * qn[hit]
        out[:, 1:, :] = flat.reshape(n_s, n_p - 1, 3)

    return out, pushed


def resolve_tie_anchor(chart, anchors, anchor_name):
    """Resolve named anchor (e.g. ``tie``) into world position, outward dir, tangent basis, and radius."""
    anc = dict((anchors or {}).get(str(anchor_name or "tie")) or {"az": 180.0, "el": 44.0, "offset_hu": 0.055, "radius_hu": 0.068})
    az = float(anc.get("az", 180.0))
    el = float(anc.get("el", 44.0))
    off = float(anc.get("offset_hu", 0.055))
    rad = float(anc.get("radius_hu", 0.068)) * chart["hu"]
    pos_w, nrm_w = chart_to_world(chart, az, el, offset_hu=off)
    nrm = nrm_w / max(float(np.linalg.norm(nrm_w)), 1e-8)
    t_right = np.cross(chart["up"], nrm)
    if float(np.linalg.norm(t_right)) < 1e-5:
        t_right = chart["right"]
    t_right = t_right / max(float(np.linalg.norm(t_right)), 1e-8)
    t_up = np.cross(nrm, t_right)
    t_up = t_up / max(float(np.linalg.norm(t_up)), 1e-8)
    return {"pos": pos_w, "normal": nrm, "right": t_right, "up": t_up, "radius": rad, "az": az, "el": el, "offset_hu": off}


def gen_fall_or_part_guides(chart, root_info, flow, shape, n_pts, rng, macros):
    """Integrate scalp-tangent parting/whorl + gravity release guides for bobs, waves, sweeps & wisps."""
    roots, rnrms, row_frac = root_info["roots"], root_info["normals"], root_info["row_frac"]
    n_s, hu = len(roots), chart["hu"]
    ftype = flow.get("type", "fall")
    lift_hu = float(flow.get("lift", 0.03)) * float(macros.get("volume", 1.0))
    part_x = float(flow.get("part_x", 0.0)) * hu
    comb_rad = math.radians(float(flow.get("comb_az", 0.0)))
    comb_world = math.sin(comb_rad) * chart["right"] + math.cos(comb_rad) * chart["forward"]
    down_w = -chart["up"]
    tip_bevel = float(shape.get("tip_bevel", 0.0))

    base_len = float(shape.get("length_hu", 0.45)) * float(macros.get("length", 1.0)) * hu
    stagger = float(shape.get("tip_stagger", 0.25))
    len_var = np.maximum(0.025 * hu, base_len * (0.88 + 0.22 * row_frac) * (1.0 + rng.uniform(-0.5 * stagger, 0.5 * stagger, size=n_s)))

    loc_roots = world_to_local(chart, roots)
    strands = np.zeros((n_s, n_pts, 3), dtype=np.float64)
    embed = float(shape.get("root_embed_hu", 0.008)) * hu
    shell_clear = max(0.004 * hu, lift_hu * hu)

    for i in range(n_s):
        p = roots[i] - rnrms[i] * embed
        ds = float(len_var[i]) / float(max(1, n_pts - 1))
        lr = loc_roots[i]
        if ftype == "sweep":
            d0 = comb_world - float(np.dot(comb_world, rnrms[i])) * rnrms[i]
            if float(np.linalg.norm(d0)) < 1e-5:
                d0 = down_w - float(np.dot(down_w, rnrms[i])) * rnrms[i]
        elif ftype == "part":
            side = 1.0 if lr[0] >= part_x else -1.0
            # Only part strongly left/right over the front & top crown; behind the crown whorl flow smoothly down the back!
            front_t = max(0.0, min(1.0, (lr[1] + 0.16 * hu) / max(0.24 * hu, 1e-4)))
            front_w = front_t * front_t * (3.0 - 2.0 * front_t)
            part_w = (1.0 - min(1.0, abs(lr[0] - part_x) / max(0.16 * hu, 1e-4)) * 0.40) * (0.18 + 0.82 * front_w)
            back_flow = -0.78 * (1.0 - front_w) + 0.24 * front_w
            raw = (side * 0.85 * part_w) * chart["right"] + down_w * 0.82 + back_flow * chart["forward"]
            d0 = raw - float(np.dot(raw, rnrms[i])) * rnrms[i]
        else:
            raw = (lr[0] * chart["right"] + lr[1] * chart["forward"]) * 0.45 + down_w * 0.88
            d0 = raw - float(np.dot(raw, rnrms[i])) * rnrms[i]
        d_prev = d0 / max(float(np.linalg.norm(d0)), 1e-8)
        d_prev = d_prev * 0.92 + rnrms[i] * min(0.32, 0.10 + lift_hu * 1.4)
        d_prev /= max(float(np.linalg.norm(d_prev)), 1e-8)

        strands[i, 0] = p
        for k in range(1, n_pts):
            t = k / float(n_pts - 1)
            grav_w = (0.35 + 0.58 * (t ** 1.15)) if ftype != "sweep" else (0.18 + 0.35 * (t ** 1.4))
            d_cur = (1.0 - grav_w) * d_prev + grav_w * down_w
            if abs(tip_bevel) > 1e-4 and t > 0.55:
                out_rad = p - chart["origin"]
                out_rad -= float(np.dot(out_rad, chart["up"])) * chart["up"]
                ol = float(np.linalg.norm(out_rad))
                if ol > 1e-6:
                    d_cur = d_cur + (out_rad / ol) * (tip_bevel * ((t - 0.55) / 0.45) * 0.55)
            d_cur /= max(float(np.linalg.norm(d_cur)), 1e-8)
            p_next = p + d_cur * ds

            pl = world_to_local(chart, p_next[None, :])[0]
            r_cur = float(np.linalg.norm(pl))
            if r_cur > 1e-6 and pl[2] > -0.28 * hu:
                az_p = math.degrees(math.atan2(pl[0], pl[1])) % 360.0
                el_p = math.degrees(math.asin(max(-1.0, min(1.0, pl[2] / r_cur))))
                r_min = float(eval_chart_radius(chart, az_p, el_p)) + shell_clear * min(1.0, t * 2.2)
                if r_cur < r_min:
                    pl = pl * (r_min / r_cur)
                    p_next = local_to_world(chart, pl[None, :])[0]
            strands[i, k] = p_next
            dv = p_next - p
            dl = float(np.linalg.norm(dv))
            d_prev = dv / dl if dl > 1e-8 else d_cur
            p = p_next
    return strands


def gen_gather_guides(chart, root_info, flow, shape, anchors, n_pts, rng, macros):
    """Ordered finite-area root-to-tie-ring scalp gather (zero tie-point pinching or slerp singularities!)."""
    roots, rnrms = root_info["roots"], root_info["normals"]
    n_s, hu = len(roots), chart["hu"]
    tie = resolve_tie_anchor(chart, anchors, flow.get("to", "tie"))
    lift_hu = float(flow.get("lift", 0.025)) * float(macros.get("volume", 1.0))
    embed = float(shape.get("root_embed_hu", 0.008)) * hu
    max_len_hu = float(shape.get("length_hu", 0.50)) * float(macros.get("length", 1.0))
    stagger = float(shape.get("tip_stagger", 0.12))
    strands = np.zeros((n_s, n_pts, 3), dtype=np.float64)

    for i in range(n_s):
        p0_w = roots[i] - rnrms[i] * embed
        p0_loc = world_to_local(chart, p0_w[None, :])[0]
        u0 = p0_loc / max(float(np.linalg.norm(p0_loc)), 1e-6)
        rel_tie = p0_w - tie["pos"]
        ang_tie = math.atan2(float(np.dot(rel_tie, tie["up"])), float(np.dot(rel_tie, tie["right"])))
        ring_r = tie["radius"] * float(rng.uniform(0.55, 0.96))
        p_end_w = tie["pos"] + (math.cos(ang_tie) * tie["right"] + math.sin(ang_tie) * tie["up"]) * ring_r
        p_end_loc = world_to_local(chart, p_end_w[None, :])[0]
        u1 = p_end_loc / max(float(np.linalg.norm(p_end_loc)), 1e-8)

        dot_u = float(np.clip(np.dot(u0, u1), -1.0, 1.0))
        if dot_u < -0.78:
            mid = np.array([u0[0] * 0.5, u0[1] * 0.2, 0.95], dtype=np.float64)
            mid /= max(float(np.linalg.norm(mid)), 1e-8)
        else:
            mid = u0 + u1
            ml = float(np.linalg.norm(mid))
            mid = mid / ml if ml > 1e-6 else np.array([0.0, 0.0, 1.0])

        arc_est = math.acos(dot_u) * 0.45
        frac_max = min(1.0, (max_len_hu / max(arc_est, 1e-4)) * float(rng.uniform(1.0 - 0.5 * stagger, 1.0 + 0.35 * stagger)))
        pts = np.zeros((n_pts, 3), dtype=np.float64)
        for k in range(n_pts):
            t = (k / float(max(1, n_pts - 1))) * frac_max
            b = (1.0 - t) * (1.0 - t) * u0 + 2.0 * (1.0 - t) * t * mid + t * t * u1
            b /= max(float(np.linalg.norm(b)), 1e-8)
            az_b = math.degrees(math.atan2(b[0], b[1])) % 360.0
            el_b = math.degrees(math.asin(max(-1.0, min(1.0, b[2]))))
            r_surf = float(eval_chart_radius(chart, az_b, el_b))
            if k == 0:
                off = -embed
            else:
                bump = 0.012 * hu * math.sin(math.pi * min(1.0, t)) ** 1.6
                off = (lift_hu * hu) * math.sin(math.pi * 0.85 * t) + bump + (tie["offset_hu"] * hu) * (t ** 2.2)
            p_loc = b * (r_surf + off)
            if frac_max > 0.96 and t > 0.72:
                w_end = ((t - 0.72) / 0.28) ** 2
                p_loc = p_loc * (1.0 - w_end) + p_end_loc * w_end
            pts[k] = local_to_world(chart, p_loc[None, :])[0]
        strands[i] = _resample_polyline(pts, n_pts)
    return strands


def gen_tail_guides(chart, count, flow, shape, anchors, n_pts, rng, macros):
    """Sunflower-disk ponytail emission from tie anchor with blooming volume & cascading spine."""
    n_s, hu = max(4, int(count)), chart["hu"]
    tie = resolve_tie_anchor(chart, anchors, flow.get("from", "tie"))
    drop = float(flow.get("drop", 0.85))
    lift = float(flow.get("lift", 0.22)) * float(macros.get("volume", 1.0))
    base_len = float(shape.get("length_hu", 1.40)) * float(macros.get("length", 1.0)) * hu
    stagger = float(shape.get("tip_stagger", 0.28))
    bloom = float(shape.get("bloom", 0.20)) * float(macros.get("volume", 1.0)) * hu
    taper = float(shape.get("taper", 0.68))

    out_dir = tie["normal"] * 0.82 + chart["up"] * (0.28 + lift * 0.45)
    out_dir /= max(float(np.linalg.norm(out_dir)), 1e-8)
    down_w = -chart["up"]
    strands = np.zeros((n_s, n_pts, 3), dtype=np.float64)
    golden = 2.399963229728653

    for i in range(n_s):
        r_frac = math.sqrt((i + 0.5) / float(n_s))
        theta = i * golden + float(rng.uniform(-0.12, 0.12))
        rad_dir = math.cos(theta) * tie["right"] + math.sin(theta) * tie["up"]
        ds = (base_len * float(rng.uniform(1.0 - 0.55 * stagger, 1.0 + 0.40 * stagger))) / float(max(1, n_pts - 1))
        p = tie["pos"] + rad_dir * (tie["radius"] * 0.85 * r_frac)
        d_prev = out_dir + rad_dir * (0.18 * r_frac) + chart["up"] * (0.22 * math.sin(theta))
        d_prev /= max(float(np.linalg.norm(d_prev)), 1e-8)
        strands[i, 0] = p
        for k in range(1, n_pts):
            t = k / float(n_pts - 1)
            g_w = min(0.95, drop * (t ** 0.72) * 1.15)
            d_cur = (1.0 - g_w) * d_prev + g_w * down_w
            d_cur /= max(float(np.linalg.norm(d_cur)), 1e-8)
            bloom_prof = math.sin(math.pi * (t ** 0.78)) * (1.0 - taper * (t ** 1.7))
            p = p + d_cur * ds + rad_dir * (bloom * bloom_prof * r_frac * (1.6 / float(n_pts)))
            strands[i, k] = p
            d_prev = d_cur
    return strands, tie


def gen_radial_guides(chart, root_info, flow, shape, n_pts, rng, macros):
    """Lush elevation-tapered arching guides for tight curls, coils, and textured crops."""
    roots, rnrms = root_info["roots"], root_info["normals"]
    el_deg = root_info.get("el_deg", root_info.get("el", np.full(len(roots), 45.0, dtype=np.float64)))
    n_s, hu = len(roots), chart["hu"]
    lift = float(flow.get("lift", 0.20)) * float(macros.get("volume", 1.0))
    base_len = float(shape.get("length_hu", 0.18)) * float(macros.get("length", 1.0)) * hu
    stagger = float(shape.get("tip_stagger", 0.30))
    embed = float(shape.get("root_embed_hu", 0.008)) * hu
    down_w = -chart["up"]
    strands = np.zeros((n_s, n_pts, 3), dtype=np.float64)
    t_arr = np.linspace(0.0, 1.0, n_pts)

    for i in range(n_s):
        # Taper curls smoothly fuller on the high crown and shorter toward the fade sides/back.
        el_scale = float(np.clip((float(el_deg[i]) - 6.0) / 56.0, 0.38, 1.15))
        L = max(0.02 * hu, base_len * el_scale * float(rng.uniform(1.0 - 0.40 * stagger, 1.0 + 0.35 * stagger)))
        p0 = roots[i] - rnrms[i] * embed
        # Gentle organic arch forward/downward rather than spiky hedgehog rays.
        tang = down_w * 0.55 + chart["forward"] * (0.28 if float(el_deg[i]) > 35.0 else -0.12)
        tang -= float(np.dot(tang, rnrms[i])) * rnrms[i]
        tl = float(np.linalg.norm(tang))
        tang = tang / tl if tl > 1e-6 else down_w
        d0 = rnrms[i] * (0.58 + lift * 0.45) + tang * 0.48 + rng.normal(0.0, 0.09, size=3)
        d0 /= max(float(np.linalg.norm(d0)), 1e-8)
        arc_out = rnrms[i][None, :] * (0.18 * L * np.sin(math.pi * t_arr))[:, None]
        droop = (down_w * 0.32 + tang * 0.25)[None, :] * (L * (t_arr ** 1.65))[:, None]
        strands[i] = p0[None, :] + d0[None, :] * (0.78 * L * t_arr)[:, None] + arc_out + droop
    return strands
