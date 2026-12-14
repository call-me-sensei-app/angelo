# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Single-digit kinematics, unclip backoff and progressive joint bisection for prop grabs.

Pure NumPy helper module backing ``hand_prop_pose``: deforms only the active digit's
vertices (bit-for-bit identical to full ``hand_pose.Posed``, side-effect-free on the
shared matrix buffer) so coarse sweeps and 0.15-degree bisection run in milliseconds
while honouring every Blender bone inheritance flag (``hand_inherit``).
"""

import math

import numpy as np

from . import hand_contact as C, hand_inherit as I
from .hand_rig import AXES, clamp, forward_kinematics, joint_rotation
from .hand_skin import PALM

COARSE_STEP = 4.0          # degrees per coarse sweep step
THIN_PROP_STEP = 1.5       # finer coarse step for thin sheets/rods to prevent tunneling
BISECT_TOL = 0.15          # degrees bisection stopping precision
SD_TOL = 0.008             # finger radii tolerance around target clearance
CONTACT_BAND = 0.18        # finger radii above target clearance still counted as contacting
PINCH_RELAX = {"middle": (35.0, 45.0, 30.0), "ring": (45.0, 60.0, 40.0), "little": (50.0, 65.0, 45.0)}
SURFACE_MISS_FLEX = (12.0, 10.0, 6.0)


class DigitDeformer:
    """Fast single-digit FK + LBS evaluator producing bit-for-bit identical vertex positions to ``Posed``."""

    def __init__(self, solver, prop_contact):
        self.solver = solver
        self.skel = solver.skel
        self.hand = solver.hand
        self.skin = solver.skin
        self.frames = solver.frames
        self.base_posed = solver.rest.posed
        self.inv_rest = np.linalg.inv(self.skel.rest)
        self._posed_buf = self.base_posed.copy()
        self.palm_surface = solver.contact.surface(solver.rest.positions, PALM)
        self.chains = {}
        self.skin_slices = {}
        self.seg_local = {}
        for k, digit in enumerate(self.hand.digits):
            sub = set(self.skel.subtree(digit.joints[0]))
            self.chains[k] = [b for b in self.skel.order if b in sub]
            verts = prop_contact.digit_vertices[k]
            self.skin_slices[k] = self._slice_skin(verts)
            if len(verts):
                pos_map = {int(v): i for i, v in enumerate(verts)}
                self.seg_local[k] = np.array(
                    [pos_map[int(v)] for v in solver.contact.segment_vertices[k] if int(v) in pos_map],
                    dtype=np.int64,
                )
            else:
                self.seg_local[k] = np.zeros(0, dtype=np.int64)

    def has_skin(self, digit_index):
        """Whether ``digit_index`` owns at least one measurable skin vertex."""
        return self.skin_slices[digit_index] is not None

    def _slice_skin(self, vertices):
        skin = self.skin
        n_v = len(vertices)
        if not n_v:
            return None
        local = np.full(len(skin.rest), -1, dtype=np.int64)
        local[vertices] = np.arange(n_v, dtype=np.int64)
        at = local[skin.vertex]
        keep = at >= 0
        b = skin.bone[keep]
        w = skin.weight[keep]
        at_k = at[keep]
        uniq_b, local_b = np.unique(b, return_inverse=True)
        rest_sub = skin.rest[vertices]
        pts4 = np.concatenate([skin.rest[skin.vertex[keep]], np.ones((len(at_k), 1))], axis=1)
        totals = skin.total[vertices]
        weighted = totals > 1e-6
        return (n_v, rest_sub, uniq_b, local_b, w, at_k, pts4, totals, weighted)

    def sync(self, angles):
        """Refresh the shared posed-matrix buffer for all committed digit angles."""
        rels = {j: joint_rotation(self.frames[j], *a) for j, a in angles.items()}
        self._posed_buf = forward_kinematics(self.skel, self.hand.bone, rels)

    def _eval_chain(self, chain, angles):
        skel, buf, frames = self.skel, self._posed_buf, self.frames
        for b in chain:
            p = skel.parents[b]
            basis = skel.basis[b]
            if b in angles:
                rel = joint_rotation(frames[b], *angles[b])
                rot = I.basis_for(skel, b, rel, buf[p])
                basis = I._with_rotation(basis, rot)
            buf[b] = I.pose_matrix(skel, b, buf[p], basis)

    def deform(self, digit_index, angles):
        """Return posed armature-space positions (m, 3) of ``digit_index``'s skin vertices (side-effect-free)."""
        self.solver.evaluations += 1
        sl = self.skin_slices[digit_index]
        if sl is None:
            return np.zeros((0, 3), dtype=np.float64)
        chain = self.chains[digit_index]
        saved = self._posed_buf[chain].copy()
        try:
            self._eval_chain(chain, angles)
            n_v, rest_sub, uniq_b, local_b, w, at_k, pts4, totals, weighted = sl
            deform_m = self._posed_buf[uniq_b] @ self.inv_rest[uniq_b]
            moved = np.einsum("kij,kj->ki", deform_m[local_b, :3, :], pts4) * w[:, None]
            out = np.zeros((n_v, 3), dtype=np.float64)
            np.add.at(out, at_k, moved)
            res = rest_sub.copy()
            res[weighted] = out[weighted] / totals[weighted, None]
            return res
        finally:
            self._posed_buf[chain] = saved

    def bone_probes(self, digit_index, angles):
        """Return two distinct armature-space probe points (mid-joint/midpoint, tip) using exact ``hand_inherit`` FK."""
        joints = self.hand.digits[digit_index].joints
        chain = self.chains[digit_index]
        saved = self._posed_buf[chain].copy()
        try:
            self._eval_chain(chain, angles)
            j_last = joints[-1]
            tail4 = np.append(self.skel.tails[j_last], 1.0)
            p_tip = (self._posed_buf[j_last] @ self.inv_rest[j_last] @ tail4)[:3]
            if len(joints) >= 3:
                p_mid = self._posed_buf[j_last][:3, 3].copy()
            else:
                # 2-bone (or 1-bone) digit: use midpoint of last phalanx so the two probes stay distinct.
                p_mid = 0.5 * (self._posed_buf[j_last][:3, 3] + p_tip)
            return p_mid, p_tip
        finally:
            self._posed_buf[chain] = saved

    def palm_depth(self, pts_digit, digit_index):
        """Palm penetration depth (finger radii) for middle/distal segments of ``digit_index``."""
        loc = self.seg_local[digit_index]
        if len(loc) < 3 or not len(self.palm_surface.triangles):
            return 0.0
        pts = pts_digit[loc]
        r = self.solver.r
        hits, normals, idx = self.palm_surface.nearest(pts, C.REACH * r)
        found = idx >= 0
        if not found.any():
            return 0.0
        diff = pts[found] - hits[found]
        behind = (diff * normals[found]).sum(axis=1) < 0.0
        if not behind.any():
            return 0.0
        d = np.linalg.norm(diff[behind], axis=1) / r
        inside = d[d < C.WRONG_SIDE]
        return float(np.sort(inside)[-3]) if len(inside) >= 3 else 0.0


def set_joint(angles, joint, axis_idx, value, limits):
    a = list(angles[joint])
    a[axis_idx] = value
    angles[joint] = clamp(tuple(a), limits[joint])


def digit_sd(deformer, prop_contact, digit_index, angles, subset_local=None):
    pts = deformer.deform(digit_index, angles)
    if not len(pts):
        return np.inf, 0.0, pts
    sb_mask = prop_contact.digit_self_body_mask[digit_index]
    if subset_local is not None:
        q_pts = pts[subset_local]
        q_mask = sb_mask[subset_local]
    else:
        q_pts = pts
        q_mask = sb_mask
    m = prop_contact.measure_points(q_pts, self_body_mask=q_mask)
    return m["contact_sd_radii"], m["max_vertex_depth_radii"], pts


def _bisect_clear(solver, deformer, prop_contact, digit_index, angles, joint, axis_i, bad, good, target_sd):
    trial = dict(angles)
    limits = solver.limits
    while abs(good - bad) > BISECT_TOL and not solver.out_of_time("unclipping digits"):
        mid = 0.5 * (bad + good)
        set_joint(trial, joint, axis_i, mid, limits)
        sd_m, _, _ = digit_sd(deformer, prop_contact, digit_index, trial)
        if sd_m >= target_sd - SD_TOL:
            good = mid
        else:
            bad = mid
    set_joint(angles, joint, axis_i, good, limits)


def unclip_digit(solver, deformer, prop_contact, digit_index, angles, target_sd):
    """Minimally back out a penetrating digit until ``>= target_sd``.

    Returns one of ``"no_skin"``, ``"clear"``, ``"resolved"``, ``"still_penetrating"``, ``"budget"``.
    """
    if not deformer.has_skin(digit_index):
        return "no_skin"
    if solver.out_of_time("unclipping digits"):
        return "budget"
    digit = solver.hand.digits[digit_index]
    limits = solver.limits
    sd, _, _ = digit_sd(deformer, prop_contact, digit_index, angles)
    if sd >= target_sd - SD_TOL:
        return "clear"
    # Step 1: open/extend distal -> middle -> proximal joints (never curl further forward past current flex).
    for j in reversed(digit.joints):
        if solver.out_of_time("unclipping digits"):
            break
        lo = limits[j]["flex"][0]
        cur = angles[j][0]
        if cur <= lo + 1e-6:
            continue
        trial = dict(angles)
        set_joint(trial, j, 0, lo, limits)
        sd_lo, _, _ = digit_sd(deformer, prop_contact, digit_index, trial)
        if sd_lo >= target_sd - SD_TOL:
            _bisect_clear(solver, deformer, prop_contact, digit_index, angles, j, 0, cur, lo, target_sd)
            final_sd, _, _ = digit_sd(deformer, prop_contact, digit_index, angles)
            return "resolved" if final_sd >= target_sd - SD_TOL else ("budget" if solver.ran_out else "still_penetrating")
        best_flex, best_sd = cur, sd
        steps = max(4, int(math.ceil((cur - lo) / 8.0)))
        for s_i in range(steps + 1):
            if solver.out_of_time("unclipping digits"):
                break
            cand = lo + (cur - lo) * (s_i / steps)
            set_joint(trial, j, 0, cand, limits)
            sd_c, _, _ = digit_sd(deformer, prop_contact, digit_index, trial)
            if sd_c > best_sd + 1e-6:
                best_flex, best_sd = cand, sd_c
        if best_sd > sd + 1e-6:
            if best_sd >= target_sd - SD_TOL:
                _bisect_clear(solver, deformer, prop_contact, digit_index, angles, j, 0, cur, best_flex, target_sd)
                final_sd, _, _ = digit_sd(deformer, prop_contact, digit_index, angles)
                return ("resolved" if final_sd >= target_sd - SD_TOL
                        else ("budget" if solver.ran_out else "still_penetrating"))
            set_joint(angles, j, 0, best_flex, limits)
            sd = best_sd
    # Step 2: if still penetrating, try MCP/CMC spread (and twist for thumb).
    j0 = digit.joints[0]
    for axis_i in ((1, 2) if digit.role == "thumb" else (1,)):
        if sd >= target_sd - SD_TOL or solver.out_of_time("unclipping digits"):
            break
        lo, hi = limits[j0][AXES[axis_i]]
        if hi - lo <= 1e-6:
            continue
        cur = angles[j0][axis_i]
        trial = dict(angles)
        best_val, best_sd = cur, sd
        for val in np.linspace(lo, hi, 11):
            if solver.out_of_time("unclipping digits"):
                break
            set_joint(trial, j0, axis_i, float(val), limits)
            sd_c, _, _ = digit_sd(deformer, prop_contact, digit_index, trial)
            if sd_c >= target_sd - SD_TOL and (best_sd < target_sd - SD_TOL or abs(val - cur) < abs(best_val - cur)):
                best_val, best_sd = float(val), sd_c
            elif best_sd < target_sd - SD_TOL and sd_c > best_sd + 1e-6:
                best_val, best_sd = float(val), sd_c
        if best_sd >= target_sd - SD_TOL:
            _bisect_clear(solver, deformer, prop_contact, digit_index, angles, j0, axis_i, cur, best_val, target_sd)
            final_sd, _, _ = digit_sd(deformer, prop_contact, digit_index, angles)
            return "resolved" if final_sd >= target_sd - SD_TOL else ("budget" if solver.ran_out else "still_penetrating")
        if best_sd > sd + 1e-6:
            set_joint(angles, j0, axis_i, best_val, limits)
            sd = best_sd
    final_sd, _, _ = digit_sd(deformer, prop_contact, digit_index, angles)
    if final_sd >= target_sd - SD_TOL:
        return "resolved"
    return "budget" if solver.ran_out is not None else "still_penetrating"


def approach_spread(solver, deformer, prop_contact, digit_index, angles, target_sd, grip_style="AUTO"):
    """Steer MCP spread: fan naturally around wide spherical props, or steer toward a narrow prop if spread=0 misses."""
    if not deformer.has_skin(digit_index):
        return
    digit = solver.hand.digits[digit_index]
    j0 = digit.joints[0]
    lo_s, hi_s = solver.limits[j0]["spread"]
    if hi_s - lo_s < 2.0:
        return
    hi_f = solver.limits[j0]["flex"][1]

    def probe(spread_val):
        trial = dict(angles)
        set_joint(trial, j0, 1, spread_val, solver.limits)
        best = np.inf
        for frac in (0.25, 0.5, 0.75, 1.0):
            if solver.out_of_time("aligning finger spread"):
                return best
            f0 = max(angles[j0][0], frac * hi_f)
            set_joint(trial, j0, 0, f0, solver.limits)
            if grip_style != "SURFACE" and len(digit.joints) >= 2:
                set_joint(trial, digit.joints[1], 0, max(angles[digit.joints[1]][0], 1.15 * f0), solver.limits)
            if grip_style != "SURFACE" and len(digit.joints) >= 3:
                set_joint(trial, digit.joints[2], 0, max(angles[digit.joints[2]][0], 0.75 * f0), solver.limits)
            sd, _, _ = digit_sd(deformer, prop_contact, digit_index, trial)
            if sd < best:
                best = sd
            if sd < target_sd:
                return best
        return best

    cur_s = angles[j0][1]
    prop = prop_contact.prop
    if grip_style in ("AUTO", "POWER") and prop is not None and not prop.empty:
        ext = prop.bbox_max - prop.bbox_min
        min_e, max_e = float(np.min(ext)), float(np.max(ext))
        if min_e >= 3.5 * solver.r and max_e / max(min_e, 1e-6) < 2.2:
            fan = {"index": 8.0, "middle": 0.0, "ring": -6.0, "little": -12.0}.get(digit.role, 0.0)
            fan_c = min(max(fan, lo_s), hi_s)
            if abs(fan_c - cur_s) > 0.5 and probe(fan_c) <= target_sd:
                set_joint(angles, j0, 1, fan_c, solver.limits)
                return
    base_best = probe(cur_s)
    if base_best <= target_sd:
        return
    candidates = sorted(
        [float(s) for s in np.linspace(lo_s, hi_s, 7) if abs(s - cur_s) > 0.5],
        key=lambda s: abs(s - cur_s),
    )
    best_s, best_d = cur_s, base_best
    for s_val in candidates:
        if solver.out_of_time("aligning finger spread"):
            break
        d = probe(s_val)
        if d < best_d - 0.15:
            best_s, best_d = s_val, d
            if d <= target_sd:
                break
    if best_s != cur_s:
        set_joint(angles, j0, 1, best_s, solver.limits)


def sweep_step(prop_contact, solver):
    prop = prop_contact.prop
    if prop is None or prop.empty:
        return COARSE_STEP
    if prop.has_open_external or prop.min_extent < 2.2 * solver.r:
        return THIN_PROP_STEP
    return COARSE_STEP


def sweep_joint(solver, deformer, prop_contact, digit_index, joint_pos, angles, target_sd,
                hi_flex, extra_blocked=None, check_palm=True, couple_dip=False):
    """Coarse forward sweep + bisection to 0.15 deg for one joint's flex. Returns ``stopped_by``."""
    if not deformer.has_skin(digit_index):
        return "no_skin"
    if solver.out_of_time("wrapping digits"):
        return "budget"
    digit = solver.hand.digits[digit_index]
    j = digit.joints[joint_pos]
    limits = solver.limits
    subset = None if joint_pos == 0 else prop_contact.from_joint_vertices[digit_index][joint_pos]
    sb_mask = prop_contact.digit_self_body_mask[digit_index]
    q_mask = sb_mask if subset is None else sb_mask[subset]
    cur = angles[j][0]
    hi_flex = min(hi_flex, limits[j]["flex"][1])
    if cur >= hi_flex - 1e-6:
        return "limit"
    j_dip = digit.joints[2] if (couple_dip and joint_pos == 1 and len(digit.joints) >= 3) else None
    dip_cur = angles[j_dip][0] if j_dip is not None else 0.0

    def _apply(trial, flex_val):
        set_joint(trial, j, 0, flex_val, limits)
        if j_dip is not None:
            set_joint(trial, j_dip, 0, max(dip_cur, min(0.67 * flex_val, limits[j_dip]["flex"][1])), limits)

    def evaluate(flex_val):
        trial = dict(angles)
        _apply(trial, flex_val)
        pts = deformer.deform(digit_index, trial)
        if not len(pts):
            return True, "no_skin"
        q_pts = pts if subset is None else pts[subset]
        sd = prop_contact.measure_points(q_pts, self_body_mask=q_mask)["contact_sd_radii"]
        if sd < target_sd:
            return True, "prop"
        if check_palm and deformer.palm_depth(pts, digit_index) >= C.PALM_DEPTH:
            return True, "palm"
        if extra_blocked is not None:
            hit, reason = extra_blocked(pts, trial)
            if hit:
                return True, reason
        return False, None

    step = sweep_step(prop_contact, solver)
    last_clear = cur
    first_blocked = None
    block_reason = None
    theta = cur
    timed_out = False
    while theta < hi_flex - 1e-6:
        if solver.out_of_time("wrapping digits"):
            timed_out = True
            break
        nxt = min(theta + step, hi_flex)
        blocked, reason = evaluate(nxt)
        if blocked:
            if reason == "no_skin":
                return "no_skin"
            first_blocked = nxt
            block_reason = reason
            break
        last_clear = nxt
        theta = nxt
    if first_blocked is None:
        if timed_out or theta < hi_flex - 1e-6:
            _apply(angles, last_clear)
            return "budget"
        _apply(angles, hi_flex)
        return "limit"
    lo, hi = last_clear, first_blocked
    while hi - lo > BISECT_TOL:
        if solver.out_of_time("wrapping digits"):
            _apply(angles, lo)
            return "budget"
        mid = 0.5 * (lo + hi)
        blocked, reason = evaluate(mid)
        if blocked:
            hi = mid
            block_reason = reason
        else:
            lo = mid
    _apply(angles, lo)
    return block_reason or "prop"


def wrap_finger(solver, deformer, prop_contact, digit_index, angles, target_sd,
                grip_style, spread_to_fit, max_curl, extra_blocked=None):
    """Physiologically coupled MCP -> PIP -> DIP wrap for one non-thumb finger."""
    from . import hand_prop_settle as Z
    digit = solver.hand.digits[digit_index]
    n_j = len(digit.joints)
    if not deformer.has_skin(digit_index):
        return ["no_skin"] * n_j
    if solver.out_of_time("wrapping fingers"):
        return ["budget"] * n_j
    if spread_to_fit:
        approach_spread(solver, deformer, prop_contact, digit_index, angles, target_sd, grip_style=grip_style)
    u_status = unclip_digit(solver, deformer, prop_contact, digit_index, angles, target_sd)
    if u_status == "budget":
        return ["budget"] * n_j
    his = []
    for i, j in enumerate(digit.joints):
        hi_f = solver.limits[j]["flex"][1]
        if max_curl is not None:
            hi_f = min(hi_f, float(max_curl))
        if grip_style == "PINCH" and digit.role in PINCH_RELAX and i < 3:
            hi_f = min(hi_f, PINCH_RELAX[digit.role][i])
        his.append(hi_f)
    if grip_style != "SURFACE" and n_j >= 2:
        Z.coupled_curl(solver, deformer, prop_contact, digit_index, angles, target_sd, his, extra_blocked=extra_blocked)
    joint_stops = []
    for i, j in enumerate(digit.joints):
        if solver.out_of_time("wrapping fingers"):
            joint_stops.extend(["budget"] * (n_j - len(joint_stops)))
            break
        hi_flex = his[i]
        if i == 2 and n_j >= 3:
            pip_f = angles[digit.joints[1]][0]
            hi_flex = min(hi_flex, max(12.0, 0.85 * pip_f + 10.0))
        if grip_style == "SURFACE" and i > 0:
            cap = max(14.0, angles[digit.joints[0]][0] + 12.0) if i == 1 else min(20.0, max(10.0, 0.75 * angles[digit.joints[1]][0] + 6.0))
            hi_flex = min(hi_flex, cap)
        stop = sweep_joint(solver, deformer, prop_contact, digit_index, i, angles, target_sd, hi_flex,
                           extra_blocked=extra_blocked, couple_dip=(i == 1 and grip_style != "SURFACE"))
        joint_stops.append(stop)
        if stop in ("budget", "no_skin"):
            joint_stops.extend([stop] * (n_j - len(joint_stops)))
            break
        if grip_style == "SURFACE" and i == 0 and stop == "prop" and n_j > 1:
            pts = deformer.deform(digit_index, angles)
            dist_local = prop_contact.from_joint_vertices[digit_index][-1]
            sb_mask = prop_contact.digit_self_body_mask[digit_index][dist_local]
            dist_sd = (prop_contact.measure_points(pts[dist_local], self_body_mask=sb_mask)["contact_sd_radii"]
                       if len(dist_local) else np.inf)
            if dist_sd <= target_sd + 0.28:
                joint_stops.extend(["surface_rest"] * (n_j - 1))
                break
    if "budget" not in joint_stops and "no_skin" not in joint_stops:
        if grip_style == "SURFACE" and all(s == "limit" for s in joint_stops):
            pts = deformer.deform(digit_index, angles)
            sb_mask = prop_contact.digit_self_body_mask[digit_index]
            if prop_contact.measure_points(pts, self_body_mask=sb_mask)["contact_sd_radii"] > target_sd + 0.5:
                for i, j in enumerate(digit.joints):
                    set_joint(angles, j, 0, SURFACE_MISS_FLEX[min(i, 2)], solver.limits)
                joint_stops = ["relaxed"] * n_j
        if not solver.out_of_time("wrapping fingers"):
            sd_full, _, _ = digit_sd(deformer, prop_contact, digit_index, angles)
            if sd_full < target_sd - SD_TOL:
                u2 = unclip_digit(solver, deformer, prop_contact, digit_index, angles, target_sd)
                if u2 == "still_penetrating":
                    joint_stops[-1] = "still_penetrating"
    return joint_stops
