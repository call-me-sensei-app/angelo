# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Thumb CMC opposition wrap and rollback-safe self-collision separation (pure NumPy).

Helper module for ``hand_prop_pose`` keeping every module well under 500 lines:
- Exact ``hand_inherit`` FK probe ranking for thumb CMC candidates (clamped before pruning).
- Bidirectional thumb-vs-finger ``(0, k)`` and ``(k, 0)`` checks plus thumb-vs-palm check.
- Rollback-safe finger/thumb separation synchronizing ``DigitDeformer`` on every accepted move.
"""

import math

import numpy as np

from . import hand_contact as C, hand_prop_digits as D, hand_prop_settle as Z
from .hand_rig import clamp

SELF_SEP_STEP = 1.5        # degrees per self-collision separation step
SELF_SEP_MAX_STEPS = 20


def _thumb_finger_collision_checker(solver, deformer, fingers_posed, finger_surfaces, finger_axes,
                                    thumb_elig, finger_elig, thumb_tris_local):
    """Bidirectional thumb-vs-fixed-fingers ``(0, k)`` and ``(k, 0)`` self-collision predicate."""
    r = solver.r
    contact = solver.contact
    finger_aabbs = {}
    finger_pts = {}
    surf_aabbs = {
        k: (surf.positions.min(axis=0), surf.positions.max(axis=0))
        for k, surf in finger_surfaces.items() if len(surf.positions)
    }
    for k, loc_f in finger_elig.items():
        if len(loc_f):
            pts_f = fingers_posed.positions[loc_f]
            finger_pts[k] = pts_f
            finger_aabbs[k] = (pts_f.min(axis=0), pts_f.max(axis=0))

    def _tube_hit(pts_a, surface_b, axes_b, n_elig):
        hits, normals, idx = surface_b.nearest(pts_a, C.REACH * r)
        found = idx >= 0
        if not found.any():
            return False
        diff = pts_a[found] - hits[found]
        behind = (diff * normals[found]).sum(axis=1) < 0.0
        if not behind.any():
            return False
        p_b, h_b = pts_a[found][behind], hits[found][behind]
        in_tube = contact._axis_distance(p_b, axes_b) < contact._axis_distance(h_b, axes_b)
        if not in_tube.any():
            return False
        d = np.linalg.norm(p_b[in_tube] - h_b[in_tube], axis=1) / r
        d = d[d < C.WRONG_SIDE]
        if len(d) >= 3 and float(np.sort(d)[-3]) > C.SKIN_DEPTH:
            return True
        if len(d) and n_elig < 60 and float(np.max(d)) > C.SKIN_DEPTH * 1.4:
            return True
        return False

    def check(pts_thumb, trial):
        if not len(pts_thumb):
            return False, None
        t_min, t_max = pts_thumb.min(axis=0), pts_thumb.max(axis=0)
        pad = C.REACH * r
        # Forward (0, k): thumb vertices against fixed finger k skin (AABB-guarded).
        for k, surf in finger_surfaces.items():
            loc = thumb_elig[k]
            if not len(loc) or not len(surf.triangles):
                continue
            s_min, s_max = surf_aabbs[k]
            if not (np.all(s_min <= t_max + pad) and np.all(s_max >= t_min - pad)):
                continue
            if _tube_hit(pts_thumb[loc], surf, finger_axes[k], len(loc)):
                return True, "self"
        # Reverse (k, 0): fixed finger k vertices against moving thumb skin (AABB-guarded).
        if not len(thumb_tris_local):
            return False, None
        near_fingers = [
            k for k, (f_min, f_max) in finger_aabbs.items()
            if np.all(f_min <= t_max + pad) and np.all(f_max >= t_min - pad)
        ]
        if not near_fingers:
            return False, None
        thumb_surf = C.Surface(pts_thumb, thumb_tris_local)
        chain = deformer.chains[0]
        saved = deformer._posed_buf[chain].copy()
        try:
            deformer._eval_chain(chain, trial)
            thumb_axes = contact.axes(0, deformer._posed_buf)
        finally:
            deformer._posed_buf[chain] = saved
        for k in near_fingers:
            pts_f = finger_pts[k]
            if _tube_hit(pts_f, thumb_surf, thumb_axes, len(pts_f)):
                return True, "self"
        return False, None

    return check


def _rank_thumb_cmc(solver, deformer, prop_contact, angles, grip_style, warm_cmc, finger_tip_target=None):
    """Fast CMC grid scored by vectorized SDF queries using exact ``hand_inherit`` FK probe points."""
    hand, limits, r = solver.hand, solver.limits, solver.r
    thumb = hand.thumb.joints
    j0 = thumb[0]
    f_lo, f_hi = limits[j0]["flex"]
    s_lo, s_hi = limits[j0]["spread"]
    t_lo, t_hi = limits[j0]["twist"]
    f_start = max(f_lo, 0.0) if grip_style != "SURFACE" else f_lo
    s_start = max(s_lo, 5.0) if grip_style != "SURFACE" else s_lo
    flex_grid = np.linspace(f_start, f_hi, 5)
    spread_grid = np.linspace(s_start, s_hi, 6)
    if t_hi - t_lo > 2.0:
        lo_tw, hi_tw = max(t_lo, -20.0), min(t_hi, 20.0)
        twist_grid = np.linspace(lo_tw, hi_tw, 3) if hi_tw >= lo_tw else [0.5 * (t_lo + t_hi)]
    else:
        twist_grid = [0.5 * (t_lo + t_hi)]

    raw_cands = []
    if warm_cmc is not None:
        raw_cands.append(warm_cmc)
    raw_cands.append(angles[j0])
    for fl in flex_grid:
        for sp in spread_grid:
            for tw in twist_grid:
                raw_cands.append((float(fl), float(sp), float(tw)))
    cmc_cands, seen_c = [], set()
    for cand in raw_cands:
        cl = clamp(cand, limits[j0])
        key = (round(cl[0], 3), round(cl[1], 3), round(cl[2], 3))
        if key not in seen_c:
            seen_c.add(key)
            cmc_cands.append(cl)

    probe_pts = []
    trial = dict(angles)
    for idx_j in range(1, len(thumb)):
        trial[thumb[idx_j]] = clamp((20.0 if idx_j == 1 else 10.0, 0.0, 0.0), limits[thumb[idx_j]])
    for cand in cmc_cands:
        trial[j0] = cand
        p_mid, p_tip = deformer.bone_probes(0, trial)
        probe_pts.append(p_mid)
        probe_pts.append(p_tip)
    probe_arr = np.asarray(probe_pts, dtype=np.float64)
    tip_arr = probe_arr[1::2]
    if prop_contact.prop is not None and not prop_contact.prop.empty:
        sd_all, _, _ = prop_contact.prop.signed_distance(
            probe_arr, reach=prop_contact.reach_m, max_back_depth=prop_contact.max_back_m,
            open_shell_thickness=prop_contact.open_shell_m,
        )
        sd_pairs = (sd_all / r).reshape(len(cmc_cands), 2)
    else:
        sd_pairs = np.full((len(cmc_cands), 2), np.inf)

    def kin_score(idx):
        fl, sp, tw = cmc_cands[idx]
        d2, d3 = sd_pairs[idx]
        d_min = min(d2, d3)
        if not math.isfinite(d_min):
            dist_term = 50.0
        elif d_min < 0.0:
            dist_term = 25.0 + abs(d_min) * 10.0
        else:
            dist_term = abs(d_min - 1.0) + 0.35 * (d3 if math.isfinite(d3) else 10.0)
        if grip_style == "SURFACE":
            comfort = 0.04 * (abs(fl) + abs(sp) + abs(tw))
        else:
            comfort = (0.012 * abs(tw) + 0.05 * max(0.0, 2.0 - fl) + 0.08 * max(0.0, 12.0 - sp)
                       + 0.004 * abs(sp - 38.0) + 0.003 * abs(fl - 22.0))
        if grip_style == "PINCH" and finger_tip_target is not None:
            comfort += 0.55 * float(np.linalg.norm(tip_arr[idx] - finger_tip_target)) / max(r, 1e-9)
        if warm_cmc is not None and idx == 0:
            comfort -= 0.08
        return dist_term + comfort

    ranked = sorted(range(len(cmc_cands)), key=kin_score)
    seeds, seen = [], set()
    for idx in ranked:
        c = cmc_cands[idx]
        basin = (round(c[0] / 16.0), round(c[1] / 16.0))
        if basin in seen and len(seeds) >= 2:
            continue
        seen.add(basin)
        seeds.append(c)
        if len(seeds) >= 8:
            break
    return seeds


def wrap_thumb(solver, deformer, prop_contact, angles, target_sd, grip_style, max_curl, warm_cmc,
               ignore_fingers=None, finger_tip_target=None):
    """Optimize thumb CMC opposition + progressive MCP -> IP wrap with prop, palm and finger stops."""
    hand, limits = solver.hand, solver.limits
    thumb = hand.thumb.joints
    if not thumb:
        return []
    if not deformer.has_skin(0):
        return ["no_skin"] * len(thumb)
    if solver.out_of_time("wrapping thumb"):
        return ["budget"] * len(thumb)
    skip = set(ignore_fingers or ())
    finger_indices = [k for k in range(len(hand.digits)) if k != 0 and k not in skip]
    fingers_posed = solver.pose(angles)
    finger_surfaces = {k: solver.contact.surface(fingers_posed.positions, k) for k in finger_indices}
    finger_axes = {k: solver.contact.axes(k, fingers_posed.posed) for k in finger_indices}
    thumb_verts = prop_contact.digit_vertices[0]
    pos_map = {int(v): i for i, v in enumerate(thumb_verts)}
    thumb_elig = {
        k: np.array([pos_map[int(v)] for v in solver.contact.eligible(
            solver.rest.positions, solver.rest.posed, 0, k) if int(v) in pos_map], dtype=np.int64)
        for k in finger_indices
    }
    finger_elig = {
        k: solver.contact.eligible(solver.rest.positions, solver.rest.posed, k, 0)
        for k in finger_indices
    }
    t_raw = solver.contact.part_triangles[0]
    thumb_tris_local = np.array(
        [[pos_map[int(a)], pos_map[int(b)], pos_map[int(c)]]
         for a, b, c in t_raw.tolist() if int(a) in pos_map and int(b) in pos_map and int(c) in pos_map],
        dtype=np.int64,
    ).reshape(-1, 3)
    self_check = _thumb_finger_collision_checker(
        solver, deformer, fingers_posed, finger_surfaces, finger_axes,
        thumb_elig, finger_elig, thumb_tris_local,
    )
    if finger_tip_target is None and len(hand.digits) > 1 and 1 not in skip:
        _, finger_tip_target = deformer.bone_probes(1, angles)
    seeds = _rank_thumb_cmc(solver, deformer, prop_contact, angles, grip_style, warm_cmc, finger_tip_target)
    j0 = thumb[0]
    sb_mask0 = prop_contact.digit_self_body_mask[0]

    def eval_cmc(cmc_angle):
        trial = dict(angles)
        trial[j0] = clamp(cmc_angle, limits[j0])
        for j in thumb[1:]:
            trial[j] = (0.0, 0.0, 0.0)
        # Keep MCP/IP from hyperextending negatively during wrap unless needed to clear initial clip.
        saved_lo = {}
        if grip_style != "SURFACE":
            for j in thumb[1:]:
                lo_j, hi_j = limits[j]["flex"]
                if lo_j < 0.0:
                    saved_lo[j] = (lo_j, hi_j)
                    limits[j] = dict(limits[j], flex=(0.0, hi_j))
        try:
            u_st = D.unclip_digit(solver, deformer, prop_contact, 0, trial, target_sd)
            if u_st == "budget":
                return None
            stops = ["cmc"]
            for i in range(1, len(thumb)):
                if solver.out_of_time("wrapping thumb"):
                    stops.extend(["budget"] * (len(thumb) - len(stops)))
                    return None
                hi_f = limits[thumb[i]]["flex"][1]
                if max_curl is not None:
                    hi_f = min(hi_f, float(max_curl))
                st = D.sweep_joint(solver, deformer, prop_contact, 0, i, trial, target_sd,
                                   hi_f, extra_blocked=self_check, check_palm=True)
                stops.append(st)
                if st == "budget":
                    return None
        finally:
            for j, span in saved_lo.items():
                limits[j] = dict(limits[j], flex=span)
        pts = deformer.deform(0, trial)
        m = prop_contact.measure_points(pts, self_body_mask=sb_mask0)
        sd_prop = m["contact_sd_radii"]
        self_hit, _ = self_check(pts, trial)
        palm_d = deformer.palm_depth(pts, 0)
        palm_hit = palm_d >= C.PALM_DEPTH
        dist_loc = prop_contact.from_joint_vertices[0][-1]
        dist_sd = (prop_contact.measure_points(pts[dist_loc], self_body_mask=sb_mask0[dist_loc])["contact_sd_radii"]
                   if len(dist_loc) else sd_prop)
        gap = max(0.0, sd_prop - target_sd) if math.isfinite(sd_prop) else 50.0
        dist_gap = max(0.0, dist_sd - target_sd) if math.isfinite(dist_sd) else 50.0
        pen = max(0.0, target_sd - sd_prop) if math.isfinite(sd_prop) else 0.0
        infeasible = 0.0 if (not self_hit and not palm_hit and pen <= 0.05) else 200.0
        opp = Z.thumb_opposition_cost(solver, deformer, prop_contact, trial, grip_style, finger_tip_target)
        score = (infeasible + 100.0 * pen + (40.0 if self_hit else 0.0) + (60.0 * palm_d if palm_hit else 0.0)
                 + 4.0 * gap + 1.2 * dist_gap + opp)
        return score, trial, stops, m["max_vertex_depth_radii"], gap

    best = None
    for seed in seeds:
        if solver.out_of_time("wrapping thumb"):
            break
        res = eval_cmc(seed)
        if res is None:
            break
        if best is None or res[0] < best[0]:
            best = res
    if best is None:
        return ["budget"] * len(thumb)
    if (best[4] > D.CONTACT_BAND or best[0] > 1.2) and not solver.out_of_time("polishing thumb"):
        for step in (6.0, 2.5):
            for _ in range(3):
                improved = False
                base_cmc = best[1][j0]
                for ax in (0, 1):
                    for sign in (1.0, -1.0):
                        if solver.out_of_time("polishing thumb"):
                            break
                        cand = list(base_cmc)
                        cand[ax] += sign * step
                        cand_t = clamp(tuple(cand), limits[j0])
                        if cand_t == base_cmc:
                            continue
                        res = eval_cmc(cand_t)
                        if res is not None and res[0] < best[0] - 0.05:
                            best = res
                            improved = True
                if not improved or solver.out_of_time("polishing thumb"):
                    break
    for j in thumb:
        angles[j] = best[1][j]
    stops = list(best[2])
    if not solver.out_of_time("wrapping thumb"):
        sd_t, _, _ = D.digit_sd(deformer, prop_contact, 0, angles)
        if sd_t < target_sd - D.SD_TOL:
            u2 = D.unclip_digit(solver, deformer, prop_contact, 0, angles, target_sd)
            if u2 == "still_penetrating":
                stops[-1] = "still_penetrating"
            elif u2 == "budget":
                stops[-1] = "budget"
    return stops


def _unclip_flex_only(solver, deformer, prop_contact, digit_index, trial, target_sd):
    """Extend flex (distal -> proximal) to restore prop clearance without undoing spread separation."""
    sd, _, _ = D.digit_sd(deformer, prop_contact, digit_index, trial)
    if sd >= target_sd - D.SD_TOL:
        return True
    limits = solver.limits
    for j in reversed(solver.hand.digits[digit_index].joints):
        if solver.out_of_time("separating fingers"):
            return False
        lo = limits[j]["flex"][0]
        cur = trial[j][0]
        if cur <= lo + 1e-6:
            continue
        probe = dict(trial)
        D.set_joint(probe, j, 0, lo, limits)
        sd_lo, _, _ = D.digit_sd(deformer, prop_contact, digit_index, probe)
        if sd_lo >= target_sd - D.SD_TOL:
            D._bisect_clear(solver, deformer, prop_contact, digit_index, trial, j, 0, cur, lo, target_sd)
            return True
        if sd_lo > sd + 1e-6:
            D.set_joint(trial, j, 0, lo, limits)
            sd = sd_lo
    return sd >= target_sd - D.SD_TOL


def separate_self_collisions(solver, deformer, prop_contact, active_indices, angles, target_sd):
    """Rollback-safe separation of overlapping finger-finger and thumb-finger pairs."""
    hand, limits = solver.hand, solver.limits
    active_set = set(active_indices)
    fingers = [k for k in range(1, len(hand.digits))]
    adj_pairs = [(a, b) for a, b in zip(fingers, fingers[1:]) if a in active_set or b in active_set]
    thumb_pairs = [(0, k) for k in fingers if 0 in active_set or k in active_set]
    all_pairs = adj_pairs + thumb_pairs
    if not all_pairs:
        return
    deformer.sync(angles)
    posed = solver.pose(angles)

    def _pair_depth(p_pose, a, b):
        pm = solver.measure(p_pose, [(a, b), (b, a)])
        return max(pm[(a, b)][1], pm[(b, a)][1])

    def _prop_depth(p_pose, digit_ks):
        return max(prop_contact.measure_digit(p_pose.positions, k)["max_vertex_depth_radii"] for k in digit_ks)

    def _palm_max(p_pose, digit_ks):
        return max(solver.contact.palm_depth(p_pose.positions, p_pose.posed, k) for k in digit_ks)

    for a, b in adj_pairs:
        if solver.out_of_time("separating fingers"):
            break
        init_depth = _pair_depth(posed, a, b)
        if init_depth <= C.SKIN_DEPTH:
            continue
        ja, jb = hand.digits[a].joints[0], hand.digits[b].joints[0]
        base_prop = _prop_depth(posed, (a, b))
        base_palm = _palm_max(posed, (a, b))
        cur_angles = dict(angles)
        best_angles, best_posed, best_depth = None, posed, init_depth
        for _ in range(SELF_SEP_MAX_STEPS):
            if solver.out_of_time("separating fingers"):
                break
            trial = dict(cur_angles)
            moved = False
            if a in active_set and trial[ja][1] + SELF_SEP_STEP <= limits[ja]["spread"][1] + 1e-6:
                D.set_joint(trial, ja, 1, trial[ja][1] + SELF_SEP_STEP, limits)
                _unclip_flex_only(solver, deformer, prop_contact, a, trial, target_sd)
                moved = True
            if b in active_set and trial[jb][1] - SELF_SEP_STEP >= limits[jb]["spread"][0] - 1e-6:
                D.set_joint(trial, jb, 1, trial[jb][1] - SELF_SEP_STEP, limits)
                _unclip_flex_only(solver, deformer, prop_contact, b, trial, target_sd)
                moved = True
            if not moved:
                break
            cur_angles = trial
            trial_posed = solver.pose(trial)
            new_depth = _pair_depth(trial_posed, a, b)
            new_prop = _prop_depth(trial_posed, (a, b))
            new_palm = _palm_max(trial_posed, (a, b))
            safe = (new_prop <= max(base_prop, 0.04) + 0.015
                    and new_palm <= max(base_palm, C.PALM_DEPTH) + 0.015)
            if safe and new_depth < best_depth - 1e-4:
                best_angles, best_posed, best_depth = dict(trial), trial_posed, new_depth
                if best_depth <= C.SKIN_DEPTH:
                    break
        if best_angles is not None:
            angles.update(best_angles)
            deformer.sync(angles)
            posed = best_posed

    if thumb_pairs and not solver.out_of_time("separating thumb"):
        tm = solver.measure(posed, thumb_pairs + [(b, a) for a, b in thumb_pairs])
        init_worst = max(max(tm[(0, k)][1], tm[(k, 0)][1]) for _, k in thumb_pairs)
        if init_worst > C.SKIN_DEPTH:
            thumb = hand.thumb.joints
            cur_angles = dict(angles)
            cur_tm = tm
            best_angles, best_posed, best_worst = None, posed, init_worst
            base_prop_all = _prop_depth(posed, [0] + [k for _, k in thumb_pairs])
            base_palm_all = _palm_max(posed, [0] + [k for _, k in thumb_pairs])
            for _ in range(20):
                if solver.out_of_time("separating thumb"):
                    break
                trial = dict(cur_angles)
                touched = []
                if 0 in active_set:
                    changed = False
                    for j in reversed(thumb[1:]):
                        if trial[j][0] - 2.0 >= limits[j]["flex"][0]:
                            D.set_joint(trial, j, 0, trial[j][0] - 2.0, limits)
                            changed = True
                            break
                    if not changed and trial[thumb[0]][0] - 2.0 >= limits[thumb[0]]["flex"][0]:
                        D.set_joint(trial, thumb[0], 0, trial[thumb[0]][0] - 2.0, limits)
                        changed = True
                    if not changed:
                        break
                    _unclip_flex_only(solver, deformer, prop_contact, 0, trial, target_sd)
                    touched = [0]
                else:
                    offending = [k for _, k in thumb_pairs
                                 if k in active_set and max(cur_tm[(0, k)][1], cur_tm[(k, 0)][1]) > C.SKIN_DEPTH]
                    if not offending:
                        break
                    changed = False
                    for k in offending:
                        jk = hand.digits[k].joints[0]
                        if trial[jk][1] - SELF_SEP_STEP >= limits[jk]["spread"][0] - 1e-6:
                            D.set_joint(trial, jk, 1, trial[jk][1] - SELF_SEP_STEP, limits)
                            changed = True
                        else:
                            for j in reversed(hand.digits[k].joints):
                                if trial[j][0] - 2.0 >= limits[j]["flex"][0]:
                                    D.set_joint(trial, j, 0, trial[j][0] - 2.0, limits)
                                    changed = True
                                    break
                        _unclip_flex_only(solver, deformer, prop_contact, k, trial, target_sd)
                    if not changed:
                        break
                    touched = offending
                cur_angles = trial
                trial_posed = solver.pose(trial)
                tm_new = solver.measure(trial_posed, thumb_pairs + [(b, a) for a, b in thumb_pairs])
                cur_tm = tm_new
                new_worst = max(max(tm_new[(0, k)][1], tm_new[(k, 0)][1]) for _, k in thumb_pairs)
                new_prop = _prop_depth(trial_posed, touched)
                new_palm = _palm_max(trial_posed, touched)
                safe = (new_prop <= max(base_prop_all, 0.04) + 0.015
                        and new_palm <= max(base_palm_all, C.PALM_DEPTH) + 0.015)
                if safe and new_worst < best_worst - 1e-4:
                    best_angles, best_posed, best_worst = dict(trial), trial_posed, new_worst
                    if best_worst <= C.SKIN_DEPTH:
                        break
            if best_angles is not None:
                angles.update(best_angles)
                deformer.sync(angles)
                posed = best_posed
