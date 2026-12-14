# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Skinned-mesh finger-to-prop collision and grab solver (pure NumPy, no Blender).

Built directly on Angelo's anatomical hand rig (``hand_rig``), linear-blend skinning
(``hand_skin``), self-contact measurement (``hand_contact``) and exact pseudo-normal
prop signed distance (``hand_prop_contact``). Supports ``WRAP``, ``RESOLVE`` and
``RELEASE`` modes, grip styles (``AUTO``, ``POWER``, ``PINCH``, ``SURFACE``),
thumb CMC temporal hints (``warm_cmc``), digit filtering that preserves inactive
digits at their live pose, and rollback-safe self-collision separation.
"""

import math
import time

import numpy as np

from . import hand_prop_contact as P, hand_prop_digits as D, hand_prop_settle as Z, hand_prop_thumb as T
from .hand_math import Budget, HandError
from .hand_pose import MAX_SECONDS, Solver
from .hand_rig import clamp, euler_xyz, outside

DEFAULT_CLEARANCE = 0.02   # finger radii outside prop surface
_STOP_PRIORITY = ("budget", "no_skin", "still_penetrating", "prop", "palm", "self",
                  "resolved", "clear", "released")


def _active_digit_indices(hand, digits_filter):
    if digits_filter is None:
        return list(range(len(hand.digits)))
    available = {d.role for d in hand.digits}
    missing = [str(role) for role in digits_filter if str(role).lower() not in available]
    if missing:
        raise HandError(
            "Hand %r does not have requested digit(s): %s (available: %s)"
            % (hand.name[:64], ", ".join(missing), ", ".join(d.role for d in hand.digits))
        )
    wanted = {str(role).lower() for role in digits_filter}
    return [k for k, d in enumerate(hand.digits) if d.role in wanted]


def solve_hand_grab(hand_skin, prop_surface, *, mode="WRAP", grip_style="AUTO", start_from="REST",
                    digits=None, clearance=DEFAULT_CLEARANCE, spread_to_fit=True, open_factor=1.0,
                    limits=None, initial_angles=None, warm_cmc=None, exclude_rest_inside=False,
                    budget=None, max_curl=None, armature_handle=None, open_shell_thickness=None):
    """Solve a hand-to-prop finger pose for one ``HandSkin`` within the clearance asked for (its verdict says when not)."""
    started = time.perf_counter()
    solver = Solver(hand_skin, limits, budget or Budget(MAX_SECONDS))
    hand, skel = solver.hand, solver.skel
    prop_contact = P.PropContact(
        hand_skin, prop_surface,
        exclude_rest_inside=exclude_rest_inside,
        rest_positions=solver.rest.positions,
        open_shell_thickness=open_shell_thickness,
    )
    active = _active_digit_indices(hand, digits)
    active_set = set(active)
    # Limits run from the rig's rest pose: a rest pose that already curls the fingers may still open them straight.
    opened_rest_curl = Z.widen_for_rest_curl(solver, limits) if mode in ("WRAP", "RESOLVE") else {}
    active_joints = {j for k in active for j in hand.digits[k].joints}
    target_sd = float(clearance)

    # Always read the live pose first so inactive digits stay at their exact live unclamped angles,
    # and RESOLVE / RELEASE / start_from="CURRENT" never get overwritten by warm-start state.
    live_angles = solver.current_angles()
    angles, clamped = {}, {}
    for k, digit in enumerate(hand.digits):
        for j in digit.joints:
            if k not in active_set:
                angles[j] = live_angles[j]
                continue
            if mode in ("RESOLVE", "RELEASE") or start_from == "CURRENT":
                raw = live_angles[j]
            elif initial_angles is not None:
                raw = tuple(initial_angles.get(j, (0.0, 0.0, 0.0)))
            else:
                raw = (0.0, 0.0, 0.0)
            clamped_a = clamp(raw, solver.limits[j])
            if outside(raw, solver.limits[j]):
                clamped[skel.names[j][:64]] = {
                    "asked": [round(v, 1) for v in raw],
                    "set": [round(v, 1) for v in clamped_a],
                }
            angles[j] = clamped_a

    start_angles = dict(angles)
    deformer = D.DigitDeformer(solver, prop_contact)
    deformer.sync(angles)
    joint_stops = {k: ["untouched"] * len(hand.digits[k].joints) for k in range(len(hand.digits))}

    if mode == "RELEASE":
        factor = min(max(float(open_factor), 0.0), 1.0)
        for k in active:
            if solver.out_of_time("releasing digits"):
                joint_stops[k] = ["budget"] * len(hand.digits[k].joints)
                continue
            for j in hand.digits[k].joints:
                a = angles[j]
                angles[j] = clamp((a[0] * (1.0 - factor), a[1] * (1.0 - factor), a[2] * (1.0 - factor)),
                                  solver.limits[j])
            joint_stops[k] = ["released"] * len(hand.digits[k].joints)
        deformer.sync(angles)
    elif mode == "RESOLVE":
        for k in active:
            if solver.out_of_time("resolving collisions"):
                joint_stops[k] = ["budget"] * len(hand.digits[k].joints)
                continue
            status = D.unclip_digit(solver, deformer, prop_contact, k, angles, target_sd)
            deformer.sync(angles)
            joint_stops[k] = [status] * len(hand.digits[k].joints)
    else:
        for k in active:
            if solver.out_of_time("unclipping digits"):
                joint_stops[k] = ["budget"] * len(hand.digits[k].joints)
                continue
            u_st = D.unclip_digit(solver, deformer, prop_contact, k, angles, target_sd)
            deformer.sync(angles)
            if u_st == "budget":
                joint_stops[k] = ["budget"] * len(hand.digits[k].joints)
        for k in active:
            if hand.digits[k].role == "thumb":
                continue
            if solver.out_of_time("wrapping fingers") or "budget" in joint_stops[k]:
                joint_stops[k] = ["budget"] * len(hand.digits[k].joints)
                continue
            joint_stops[k] = D.wrap_finger(
                solver, deformer, prop_contact, k, angles, target_sd,
                grip_style, spread_to_fit, max_curl,
            )
            deformer.sync(angles)
        if 0 in active_set:
            if solver.out_of_time("wrapping thumb") or "budget" in joint_stops[0]:
                joint_stops[0] = ["budget"] * len(hand.digits[0].joints)
            else:
                cmc_hint = warm_cmc
                if cmc_hint is None and initial_angles is not None and hand.thumb.joints:
                    if hand.thumb.joints[0] in initial_angles:
                        cmc_hint = tuple(initial_angles[hand.thumb.joints[0]])
                joint_stops[0] = T.wrap_thumb(
                    solver, deformer, prop_contact, angles, target_sd, grip_style, max_curl, cmc_hint,
                )
                deformer.sync(angles)
                # PINCH co-optimization: if the index blocked the thumb before prop contact, try solving thumb first
                # (with index briefly clear) and re-wrapping index onto the opposing side of the prop.
                if grip_style == "PINCH" and 1 in active_set and not solver.out_of_time("co-optimizing pinch"):
                    sd_t, _, _ = D.digit_sd(deformer, prop_contact, 0, angles)
                    sd_i, _, _ = D.digit_sd(deformer, prop_contact, 1, angles)
                    if not (math.isfinite(sd_t) and sd_t <= target_sd + D.CONTACT_BAND):
                        saved_angles, saved_stops = dict(angles), {k: list(v) for k, v in joint_stops.items()}
                        _, idx_tip = deformer.bone_probes(1, angles)
                        alt = dict(angles)
                        for j in hand.digits[0].joints:
                            alt[j] = start_angles[j]
                        for j in hand.digits[1].joints:
                            alt[j] = start_angles[j]
                        j_idx0 = hand.digits[1].joints[0]
                        D.set_joint(alt, j_idx0, 1, max(solver.limits[j_idx0]["spread"][0], -10.0), solver.limits)
                        deformer.sync(alt)
                        alt_t_stops = T.wrap_thumb(
                            solver, deformer, prop_contact, alt, target_sd, grip_style, max_curl, cmc_hint,
                            ignore_fingers=(1,), finger_tip_target=idx_tip,
                        )
                        deformer.sync(alt)
                        alt_i_stops = D.wrap_finger(
                            solver, deformer, prop_contact, 1, alt, target_sd, grip_style, spread_to_fit, max_curl,
                        )
                        deformer.sync(alt)
                        sd_t2, _, _ = D.digit_sd(deformer, prop_contact, 0, alt)
                        sd_i2, _, _ = D.digit_sd(deformer, prop_contact, 1, alt)
                        hit1 = int(math.isfinite(sd_t) and sd_t <= target_sd + D.CONTACT_BAND) + int(
                            math.isfinite(sd_i) and sd_i <= target_sd + D.CONTACT_BAND)
                        hit2 = int(math.isfinite(sd_t2) and sd_t2 <= target_sd + D.CONTACT_BAND) + int(
                            math.isfinite(sd_i2) and sd_i2 <= target_sd + D.CONTACT_BAND)
                        if hit2 > hit1 or (hit2 == hit1 and (sd_t2 + sd_i2) < (sd_t + sd_i) - 0.1):
                            angles.update(alt)
                            joint_stops[0], joint_stops[1] = alt_t_stops, alt_i_stops
                            deformer.sync(angles)
                        else:
                            angles.update(saved_angles)
                            joint_stops.update(saved_stops)
                            deformer.sync(angles)
        if not solver.out_of_time("separating fingers"):
            T.separate_self_collisions(solver, deformer, prop_contact, active, angles, target_sd)
    if mode in ("WRAP", "RESOLVE"):
        # The sweeps stop on a contact distance that passes over one stray vertex: no active digit's deepest vertex
        # is left past the clearance where opening it can help.
        # A settled digit may then press a neighbour: separate again (rollback-safe), and settle what that pushed in.
        allowed = Z.allowed_depth(target_sd)
        for settle_pass in range(2):
            moved = False
            for k in active:
                if "budget" in joint_stops[k] or "no_skin" in joint_stops[k] or solver.out_of_time("settling digits"):
                    continue
                before = {j: angles[j] for j in hand.digits[k].joints}
                if Z.settle_digit(solver, deformer, prop_contact, k, angles, allowed, start_angles) <= allowed:
                    joint_stops[k] = ["resolved" if s == "still_penetrating" else s for s in joint_stops[k]]
                moved = moved or any(angles[j] != a for j, a in before.items())
                deformer.sync(angles)
            if not moved or settle_pass or mode != "WRAP" or solver.out_of_time("separating fingers"):
                break
            T.separate_self_collisions(solver, deformer, prop_contact, active, angles, target_sd)

    # Preserve exact live unclamped angles on inactive digits; clamp only active digits.
    final = {
        j: (clamp(angles[j], solver.limits[j]) if j in active_joints else live_angles[j])
        for j in solver.joints
    }
    posed = solver.pose(final)
    prop_report = prop_contact.measure_hand(posed.positions)
    self_report = solver.report(posed)
    palm_report = dict(self_report["fingertips_in_palm_finger_radii"])
    palm_report["thumb"] = round(solver.contact.palm_depth(posed.positions, posed.posed, 0), 3)

    digit_summaries, contacted_digits = [], []
    max_pen, robust_max_pen, min_gap = 0.0, 0.0, np.inf
    for k, digit in enumerate(hand.digits):
        pr = prop_report[k]
        gap_r = pr["gap_finger_radii"]
        exact_depth_r = pr["max_vertex_depth_finger_radii"]
        robust_depth_r = pr["depth_finger_radii"]
        sd_r = pr["contact_sd_radii"]
        stops = list(joint_stops[k])
        still_pen = (
            "still_penetrating" in stops
            or (k in active_set and mode in ("WRAP", "RESOLVE")
                and math.isfinite(sd_r) and sd_r < target_sd - 0.15 and exact_depth_r > 0.15)
        )
        if still_pen and "still_penetrating" not in stops and "budget" not in stops and "no_skin" not in stops:
            stops[-1] = "still_penetrating"
        contacted = bool(
            math.isfinite(sd_r) and sd_r <= target_sd + D.CONTACT_BAND
            and not still_pen and "no_skin" not in stops and "budget" not in stops
        )
        if contacted and k in active_set:
            contacted_digits.append(digit.role)
        if k in active_set:
            max_pen = max(max_pen, exact_depth_r)
            robust_max_pen = max(robust_max_pen, robust_depth_r)
            if math.isfinite(gap_r):
                min_gap = min(min_gap, gap_r)
        primary_stop = next(
            (s for s in _STOP_PRIORITY if s in stops),
            stops[-1] if stops else "untouched",
        )
        digit_summaries.append({
            "role": digit.role,
            "active": k in active_set,
            "contacted": contacted,
            "gap_finger_radii": None if not math.isfinite(gap_r) else round(gap_r, 4),
            "depth_finger_radii": round(exact_depth_r, 4),
            "robust_depth_finger_radii": round(robust_depth_r, 4),
            "gap_meters": None if not math.isfinite(pr["gap_meters"]) else round(pr["gap_meters"], 5),
            "depth_meters": round(pr["depth_meters"], 5),
            "stopped_by": primary_stop,
            "joint_stops": stops,
            "phalanges": pr["phalanges"],
            "angles": {skel.names[j][:64]: [round(v, 1) for v in final[j]] for j in digit.joints},
        })

    complete = solver.ran_out is None and not any("budget" in joint_stops[k] for k in active)
    palm = Z.palm_depth(prop_contact, hand_skin, posed.positions) if mode in ("WRAP", "RESOLVE") else (0.0, 0.0)
    raw = {hand.digits[k].role: prop_report[k]["max_vertex_depth_finger_radii"] for k in active}
    status, past_clearance = Z.verdict(mode, digit_summaries, target_sd, palm, raw, grip_style=grip_style)
    written_joints = [
        j for k in active
        if "no_skin" not in joint_stops[k] and "budget" not in joint_stops[k]
        for j in hand.digits[k].joints
    ]
    operations = [
        {"kind": "bone_set", "target": armature_handle,
         "parameters": {"bone": skel.names[j], "rotation": [round(v, 6) for v in euler_xyz(posed.bases[j])]}}
        for j in written_joints
    ] if complete and status == "clear" else []
    outside_active = {
        skel.names[j]: self_report["outside_limits"][skel.names[j]]
        for j in active_joints if skel.names[j] in self_report["outside_limits"]
    }
    return {
        "hand": hand.name[:64],
        "mode": mode,
        "grip_style": grip_style,
        "angles": final,
        "posed": posed,
        "operations": operations,
        "written_joints": written_joints,
        "digits": digit_summaries,
        "contacted_digits": contacted_digits,
        "max_penetration_finger_radii": round(max_pen, 4),
        "robust_max_penetration_finger_radii": round(robust_max_pen, 4),
        "min_gap_finger_radii": None if not math.isfinite(min_gap) else round(min_gap, 4),
        "clamped_to_limits": clamped,
        "outside_limits": outside_active,
        "finger_self_contacts": self_report["contacts"],
        "fingertips_in_palm_finger_radii": palm_report,
        "evaluations": solver.evaluations,
        "complete": complete,
        "status": status,
        "palm_depth_finger_radii": round(palm[0], 4),
        "past_clearance": past_clearance,
        "opened_rest_curl": opened_rest_curl,
        "budget": solver.budget_log(),
        "seconds": round(time.perf_counter() - started, 4),
        "solver": solver,
        "contact": prop_contact,
    }
