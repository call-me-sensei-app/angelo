# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What a prop grab may open and what it may claim (pure NumPy, no Blender).

* **Opening room** (``widen_for_rest_curl``): joint limits are measured from the rig's rest pose (``hand_rig``), so a
  rig whose rest pose already curls its fingers (a sculpted figure rigged where it stands) could never open them: a
  prop through the curled fingers stayed inside. A grab may open each finger joint as far as straight with the
  segment before it, the rest curl measured from the bones themselves; the curl limit is unchanged and joints the
  person limited are left as given.
* **Settling** (``settle_digit``): the sweeps stop on a contact distance that ignores one stray vertex on a dense
  mesh; before the result is read, each active digit whose deepest vertex is past the allowed depth moves the least
  it can toward a pose where none is: opened (its flexes at their open ends, its spread tried), else the pose it
  started from, else (a finger) curled as far as its joints go without sinking into the palm.
* **Verdict** (``verdict``): ``clear`` when every active digit, and the palm against an external prop, is within
  the clearance asked for; ``penetrating`` with each part's remaining depth when one is not; ``missed`` for a wrap
  that touched nothing. Only ``clear`` is offered as a pose to apply.
"""

import math

import numpy as np

from . import hand_contact as C, hand_prop_digits as D
from .hand_skin import PALM

PEN_TOL = 0.05          # finger radii past the clearance still within it (the solver's own bisection precision)
OPEN_TOL = 0.01         # share of the opening bisected to
SPREAD_SAMPLES = 9


def _unit(v):
    n = float(np.linalg.norm(v))
    return v / n if n > 1e-12 else None


def rest_curl(hand, joint_pos, digit, frame):
    """Degrees the digit's joint ``joint_pos`` is curled at rest, measured in its own flex plane (``frame``, the
    joint's ``hand_rig.Frame``: flex turns toward ``frame.r``) from straight with the segment before it (the
    metacarpal, or the hand's length for the first joint); 0 when it lies straight or bends back, or the bones give
    no direction."""
    skel = hand.skeleton
    j = digit.joints[joint_pos]
    own = _unit(skel.tails[j] - skel.heads[j])
    if joint_pos > 0:
        p = digit.joints[joint_pos - 1]
        before = _unit(skel.tails[p] - skel.heads[p])
    elif getattr(digit, "metacarpal", None) is not None:
        m = digit.metacarpal
        before = _unit(skel.tails[m] - skel.heads[m])
    else:
        before = _unit(skel.heads[j] - hand.wrist)
    if own is None or before is None:
        return 0.0
    # Both segments projected into the joint's flex plane (normal ``frame.k``): spread out of it is not curl.
    k = _unit(frame.k)
    if k is None:
        return 0.0
    own_p, before_p = _unit(own - k * float(own @ k)), _unit(before - k * float(before @ k))
    if own_p is None or before_p is None:
        return 0.0
    toward = _unit(np.cross(k, before_p))   # turning ``before_p`` about k toward the flex side (``frame.r``)
    if toward is None:
        return 0.0
    if float(toward @ frame.r) < 0.0:
        toward = -toward
    return max(0.0, math.degrees(math.atan2(float(own_p @ toward), float(own_p @ before_p))))


def widen_for_rest_curl(solver, overrides=None):
    """Let every finger joint the person did not limit open as far as straight: when straight (flex ``-curl`` from
    a curled rest) lies below its flex's open end, that end moves to it; nothing else changes. The thumb is left (its
    rest is a reach across the palm, and its frames turn toward the palm's centre). Returns {bone: new open end}."""
    hand, skel = solver.hand, solver.skel
    named = set((overrides or {}).keys())
    widened = {}
    for digit in hand.fingers:
        for i, j in enumerate(digit.joints):
            if skel.names[j] in named:
                continue
            straight = -rest_curl(hand, i, digit, solver.frames[j])
            lo, hi = solver.limits[j]["flex"]
            if straight < lo - 0.5:
                solver.limits[j] = dict(solver.limits[j], flex=(straight, hi))
                widened[skel.names[j]] = round(straight, 1)
    return widened


def _fits(deformer, prop_contact, k, angles):
    """(deepest vertex inside the prop in finger radii, whether the digit stays out of the palm) at ``angles``."""
    pts = deformer.deform(k, angles)
    if not len(pts):
        return 0.0, True
    depth = float(prop_contact.measure_points(pts, self_body_mask=prop_contact.digit_self_body_mask[k])[
        "max_vertex_depth_radii"])
    return depth, deformer.palm_depth(pts, k) < C.PALM_DEPTH


def digit_depth(deformer, prop_contact, k, angles):
    """The deepest vertex of digit ``k`` inside the prop at ``angles`` (finger radii, exact, 0 when none)."""
    pts = deformer.deform(k, angles)
    if not len(pts):
        return 0.0
    return float(prop_contact.measure_points(pts, self_body_mask=prop_contact.digit_self_body_mask[k])[
        "max_vertex_depth_radii"])


def _blend(angles, target, joints, t, limits):
    out = dict(angles)
    for j in joints:
        a, b = angles[j], target[j]
        for axis in range(3):
            D.set_joint(out, j, axis, a[axis] + (b[axis] - a[axis]) * t, limits)
    return out


def settle_digit(solver, deformer, prop_contact, k, angles, allowed, start=None):
    """Move digit ``k`` the least toward a pose that brings its deepest vertex within ``allowed`` finger radii and
    keeps it out of the palm: its flexes opened (the spread nearest its own that clears), else the pose it started
    from (``start``), else (a finger) curled to its limits. Returns its depth afterwards (``angles`` updated in place);
    without such a pose, the least deep one found is kept."""
    if not deformer.has_skin(k):
        return 0.0
    depth, palm_ok = _fits(deformer, prop_contact, k, angles)
    if depth <= allowed and palm_ok:
        return depth
    joints = solver.hand.digits[k].joints
    j0, limits = joints[0], solver.limits

    def better(found, trial):
        d, ok = _fits(deformer, prop_contact, k, trial)
        if ok and d < found[0] - 1e-6:
            return d, trial
        return found

    opened = dict(angles)
    for j in joints:
        D.set_joint(opened, j, 0, limits[j]["flex"][0], limits)
    best = better((np.inf, None), opened)
    lo, hi = limits[j0]["spread"]
    if best[0] > allowed and hi - lo > 1e-6:
        # Open, the digit still passes through: its spread may carry it past the prop's side (nearest spread first).
        for value in sorted(np.linspace(lo, hi, SPREAD_SAMPLES), key=lambda v: abs(v - angles[j0][1])):
            if solver.out_of_time("settling digits"):
                break
            trial = dict(opened)
            D.set_joint(trial, j0, 1, float(value), limits)
            best = better(best, trial)
            if best[0] <= allowed:
                break
    if best[0] > allowed and start is not None:
        began = dict(angles)
        began.update({j: start[j] for j in joints})
        best = better(best, began)
    if best[0] > allowed and solver.hand.digits[k].role != "thumb":
        # Opening cannot carry it out of the prop: curled as far as its joints go, it may pass beneath instead.
        closed = dict(angles)
        for j in joints:
            D.set_joint(closed, j, 0, limits[j]["flex"][1], limits)
        best = better(best, closed)
    if best[1] is None or best[0] > allowed:
        if best[1] is not None and (best[0] < depth or not palm_ok):
            angles.update({j: best[1][j] for j in joints})
            return best[0]
        return depth
    origin, target = dict(angles), best[1]
    lo_t, hi_t = 0.0, 1.0
    while hi_t - lo_t > OPEN_TOL and not solver.out_of_time("settling digits"):
        mid = 0.5 * (lo_t + hi_t)
        d, ok = _fits(deformer, prop_contact, k, _blend(origin, target, joints, mid, limits))
        if d <= allowed and ok:
            hi_t = mid
        else:
            lo_t = mid
    settled = _blend(origin, target, joints, hi_t, limits)
    angles.update({j: settled[j] for j in joints})
    return digit_depth(deformer, prop_contact, k, angles)


def allowed_depth(target_sd):
    """Finger radii a vertex may lie inside the prop for clearance ``target_sd`` (negative clearance allows that)."""
    return max(0.0, -float(target_sd)) + PEN_TOL


def palm_depth(prop_contact, hand_skin, positions):
    """(finger radii, metres) the palm's deepest vertex lies inside the external props at ``positions`` (self-body
    components are left out: the palm's rest contact with its own body is the body's)."""
    return palm_depth_points(prop_contact, positions[hand_skin.part_vertices(PALM)])


def palm_depth_points(prop_contact, points):
    """``palm_depth`` of the palm's ``points`` (armature space; displayed vertices of the palm's skin)."""
    prop = prop_contact.prop
    if prop is None or prop.empty or not len(points):
        return 0.0, 0.0
    sd, _, _ = prop.signed_distance(points, reach=prop_contact.reach_m,
                                    max_back_depth=prop_contact.max_back_m, exclude_self_body=True,
                                    open_shell_thickness=prop_contact.open_shell_m)
    sd = sd[np.isfinite(sd)]
    depth_m = max(0.0, -float(np.min(sd))) if len(sd) else 0.0
    return depth_m / prop_contact.r, depth_m


def coupled_curl(solver, deformer, prop_contact, digit_index, angles, target_sd, his, extra_blocked=None):
    """Natural anatomical 3-joint flexion cascade (MCP : PIP : DIP = 1 : 1.15 : 0.75) up to first contact."""
    digit = solver.hand.digits[digit_index]
    limits = solver.limits
    ratios = (1.0, 1.15, 0.75)
    base = [angles[j][0] for j in digit.joints]
    max_t = max((max(0.0, his[i] - base[i]) / ratios[min(i, 2)] for i in range(len(digit.joints))), default=0.0)
    if max_t <= 1e-6:
        return
    sb_mask = prop_contact.digit_self_body_mask[digit_index]

    def _set_t(trial, t):
        for i, j in enumerate(digit.joints):
            D.set_joint(trial, j, 0, min(base[i] + ratios[min(i, 2)] * t, his[i]), limits)

    def _blocked(t):
        trial = dict(angles)
        _set_t(trial, t)
        pts = deformer.deform(digit_index, trial)
        if not len(pts):
            return True
        if prop_contact.measure_points(pts, self_body_mask=sb_mask)["contact_sd_radii"] < target_sd:
            return True
        if deformer.palm_depth(pts, digit_index) >= C.PALM_DEPTH:
            return True
        return bool(extra_blocked is not None and extra_blocked(pts, trial)[0])

    step = D.sweep_step(prop_contact, solver)
    lo, hi = 0.0, None
    t = 0.0
    while t < max_t - 1e-6 and not solver.out_of_time("wrapping digits"):
        nxt = min(t + step, max_t)
        if _blocked(nxt):
            hi = nxt
            break
        lo, t = nxt, nxt
    if hi is None:
        _set_t(angles, lo)
        return
    while hi - lo > D.BISECT_TOL and not solver.out_of_time("wrapping digits"):
        mid = 0.5 * (lo + hi)
        if _blocked(mid):
            hi = mid
        else:
            lo = mid
    _set_t(angles, lo)


def thumb_opposition_cost(solver, deformer, prop_contact, trial, grip_style, finger_tip_target=None):
    """Anatomical opposition & anti-hitchhiker/anti-hyperextension penalty for thumb wrap scoring."""
    thumb = solver.hand.thumb.joints
    j0 = thumb[0]
    fl, sp, tw = trial[j0]
    # Penalize hyper-extended MCP/IP joints (< 0 deg) during wrapping.
    cost = 0.18 * sum(max(0.0, -trial[j][0]) for j in thumb[1:])
    if grip_style != "SURFACE":
        # Prevent backward hitchhiker CMC splay (negative flex / negative spread).
        cost += 0.08 * max(0.0, 2.0 - fl) + 0.12 * max(0.0, 12.0 - sp) + 0.01 * abs(tw)
    # Pad-normal opposition: reward thumb distal volar pad facing INTO the prop surface normal.
    chain = deformer.chains[0]
    saved = deformer._posed_buf[chain].copy()
    try:
        deformer._eval_chain(chain, trial)
        j_last = thumb[-1]
        tail4 = np.append(solver.skel.tails[j_last], 1.0)
        p_tip = (deformer._posed_buf[j_last] @ deformer.inv_rest[j_last] @ tail4)[:3]
        rot = deformer._posed_buf[j_last][:3, :3] @ deformer.inv_rest[j_last][:3, :3]
        pad_dir = rot @ solver.frames[j_last].r
        n_p = float(np.linalg.norm(pad_dir))
        if n_p > 1e-12:
            pad_dir = pad_dir / n_p
    finally:
        deformer._posed_buf[chain] = saved
    if prop_contact.prop is not None and not prop_contact.prop.empty and grip_style != "SURFACE":
        sd_tip, _, normals = prop_contact.prop.signed_distance(
            p_tip[None], reach=prop_contact.reach_m, max_back_depth=prop_contact.max_back_m,
            open_shell_thickness=prop_contact.open_shell_m,
        )
        if math.isfinite(float(sd_tip[0])) and float(np.linalg.norm(normals[0])) > 1e-6:
            prop_n = normals[0] / float(np.linalg.norm(normals[0]))
            align = float(pad_dir @ (-prop_n))
            cost += 1.6 * max(0.0, 0.35 - align)
    if grip_style == "PINCH" and finger_tip_target is not None:
        dist_r = float(np.linalg.norm(p_tip - finger_tip_target)) / max(solver.r, 1e-9)
        cost += 1.8 * max(0.0, dist_r - 2.6)
    return cost


def verdict(mode, digit_summaries, target_sd, palm=None, raw=None, grip_style=None):
    """(status, [{role, depth_finger_radii, depth_meters}] past the clearance) for a solved grab; ``palm`` is the
    palm's (depth_finger_radii, depth_meters), reported as role ``palm`` when past it. ``raw`` ({role: finger
    radii}) are the unrounded depths the decision uses when given (the summaries' are rounded for reading)."""
    allowed = allowed_depth(target_sd)
    raw = raw or {}
    past = [{"role": d["role"], "depth_finger_radii": d["depth_finger_radii"], "depth_meters": d["depth_meters"]}
            for d in digit_summaries if d["active"] and raw.get(d["role"], d["depth_finger_radii"]) > allowed]
    if palm is not None and palm[0] > allowed:
        past.append({"role": "palm", "depth_finger_radii": round(palm[0], 4), "depth_meters": round(palm[1], 5)})
    if mode in ("WRAP", "RESOLVE") and past:
        return "penetrating", past
    if mode == "WRAP" and not any(d["contacted"] for d in digit_summaries if d["active"]):
        return "missed", []
    if mode == "WRAP" and grip_style == "PINCH":
        by_role = {d["role"]: d for d in digit_summaries if d["active"]}
        if "thumb" in by_role and "index" in by_role:
            if not (by_role["thumb"]["contacted"] and by_role["index"]["contacted"]):
                return "missed", []
    return "clear", []
