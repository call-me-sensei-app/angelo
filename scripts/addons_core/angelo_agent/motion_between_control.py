# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The In-between on a control rig (IK, Rigify): what it is made under, and the merged action verified through the
rig's own solve (doc/angelo/ai_motion.rst, "In-between on a control rig").

The planted motion is met to the person's own poses at both ends in pose space (``motion_between_seam``), baked onto
the rig's controls (``motion_control_bake``) with the person's action playing underneath, and merged directly into a
copy of the person's action with rotation continuity preserved at both joins without changing exterior playback; the
person's other channels (a heel roll, a finger, a switch, animated scales) keep playing their own keys. The merged
action is judged by what the rig shows playing it at whole and affected fractional times (``verify_steps``, ``judge``)
against what the bake played, and at whole frames against the seamed reference as well: every body bone within its two
ends' turn, distance (share of height and world metres at that exact time), box residual, and scale, and every IK limb
within its ends' signed bend about its own axis. Anything beyond fails the job and changes nothing.

Before any of that (``refuse``, at the rig stage while the model runs; ``motion_between_switches``): no driver may read
the scene or run a Python expression, and every switch input that can change the body bones in the mode evaluated at
the gap's start (across both the rig Object and its Armature datablock, walked transitively through helper drivers,
skipping inactive branches) must be proven to hold one exact value through the gap.
"""

import math

import bpy

from . import timer_jobs
from .motion_between_switches import (   # noqa: F401 - re-exported switch API
    SCENE_INPUTS, _BONE, _OBJECT_TRANSFORM, _TRANSFORM, _bone_inputs, _bone_of, _placing, _switch_curves, affecting,
    held, refuse, refuse_steps, scene_inputs, switch_change,
)
from .motion_control_bake import (
    MATCH_DEG, MATCH_M, MATCH_SHARE, STRAIGHT, chain_errors, world,
)

SCORE_NAMES = ("turn", "distance (share)", "distance (world)", "box residual (share)", "box residual (world)", "scale",
               "limb bend")


def sample_times(first, last):
    """Sorted unique whole and affected fractional times across ``[first, last]``: every whole frame, quarters
    (0.25, 0.5, 0.75) on both seam segments and their handle-adjacent neighbours, and midpoints (0.5) on every
    remaining interior segment."""
    times = {float(f) for f in range(first, last + 1)}
    seam_starts = {first, last - 1}
    if last - first >= 2:
        seam_starts.update((first + 1, last - 2))
    for f in range(first, last):
        subs = (0.25, 0.5, 0.75) if f in seam_starts else (0.5,)
        for s in subs:
            t = f + s
            if first < t < last:
                times.add(round(float(t), 6))
    return sorted(times)


def body_bones(plan):
    """{bone: how it is judged} of the bones judged, each as the bake measures it (``motion_control_bake``): a handled
    role by its turn ("turn"), or by its direction ("swing") when its twist comes from another control; an IK limb by
    its end (a handle), its root bone's direction ("swing") and its middle joint's place ("place"), with the limb's
    bend in ``judge``."""
    out = {plan.roles[r]: "swing" if r in plan.swing_only else "turn" for r in plan.handles}
    for chain in plan.chains:
        upper, lower, end = (plan.roles[r] for r in chain)
        out.setdefault(upper, "swing")   # A handled role keeps the handle's measure.
        out.setdefault(end, "turn")
        out[lower] = "place"
    return out


def _reference_worst(plan, evaluated, wanted, frame):
    """(score, (bone, frame, scores)) when ``evaluated`` exceeds the match against seamed ``wanted`` on any handle or
    IK chain (including ill-conditioned knees and limb roots), else None."""
    from .motion_control_rig import _swing, _turn
    bones = evaluated.pose.bones
    reach = world(plan)
    worst, over = None, 1.0
    for role in plan.handles:
        name = plan.roles[role]
        got, want = bones[name].matrix, wanted[name]
        t = _swing(got, want) if role in plan.swing_only else _turn(got, want)
        d = got.translation - want.translation
        s = [t / MATCH_DEG, d.length / plan.height / MATCH_SHARE, reach.metres(d, frame) / MATCH_M, 0.0, 0.0, 0.0]
        if max(s) > over:
            over, worst = max(s), (name, float(frame), [round(v, 4) for v in s])
    for chain in plan.chains:
        ct, cs, cm = chain_errors(plan, evaluated, wanted, chain, frame)
        s = [0.0, cs / MATCH_SHARE, cm / MATCH_M, 0.0, 0.0, 0.0, ct / MATCH_DEG]
        if max(s) > over:
            over, worst = max(s), (plan.roles[chain[1]], float(frame), [round(v, 4) for v in s])
    return worst


def verify_steps(plan, reader, desired, first, last, work, reference=None):
    """``reader`` playing the merged action against what the bake played (``desired``) at every time in ``desired``
    within ``[first, last]`` (whole and affected fractional times; ``judge``), and against the seamed ``reference`` at
    whole frames when provided. Steps: one rig evaluation per time."""
    bones = body_bones(plan)
    chains = [tuple(plan.roles[r] for r in chain) for chain in plan.chains]
    scene = work.scene   # Found again after every step (never held across a yield: r5 MUST 5).
    current, sub = scene.frame_current, scene.frame_subframe
    times = sorted({float(first), float(last)} | {float(t) for t in desired if first <= t <= last})
    played, ref_worst = {}, None
    try:
        for time in times:
            whole = int(math.floor(time))
            work.scene.frame_set(whole, subframe=time - whole)
            evaluated = reader.evaluated_get(bpy.context.evaluated_depsgraph_get())
            wanted = desired[time]
            played[time] = _offsets(plan, evaluated, wanted, bones, chains)
            if reference is not None and abs(time - round(time)) < 1e-6:
                f = int(round(time))
                if f in reference:
                    found = _reference_worst(plan, evaluated, reference[f], f)
                    if found is not None and (ref_worst is None or max(found[2]) > max(ref_worst[2])):
                        ref_worst = found
            yield
    finally:
        if not timer_jobs.leaving():   # A load or quit frees the work scene with the file: touch nothing then.
            scene = work.scene
            if scene is not None:
                scene.frame_set(current, subframe=sub)
    result = judge(plan, played, first, last)
    if ref_worst is not None:
        was_ok = result["ok"]
        result["ok"] = False
        if was_ok or result["worst"] is None or max(ref_worst[2]) > max(result["worst"][2]):
            result["worst"] = ref_worst
            result["source"] = "seamed_reference"
    return result


def _offsets(plan, evaluated, wanted, bones, chains):
    """({bone: (turn degrees, offset in armature space, relative scale error)}, {limb middle: signed bend degrees
    about the limb's root-to-tip line from the wanted middle joint to the played one}) of one time."""
    from .motion_control_rig import _swing, _turn
    pose, out, bends = evaluated.pose.bones, {}, {}
    for name, how in bones.items():
        got, want = pose[name].matrix, wanted[name]
        turn = 0.0 if how == "place" else _swing(got, want) if how == "swing" else _turn(got, want)
        gs, ws = got.to_scale(), want.to_scale()
        scale = max(abs(g - w) / max(abs(w), 1.0) for g, w in zip(gs, ws))
        out[name] = (turn, got.translation - want.translation, scale)
    straight = STRAIGHT * plan.height
    for upper, lower, end in chains:
        bends[lower] = _bend(*(pose[n].matrix.translation for n in (upper, lower, end)),
                             *(wanted[n].translation for n in (upper, lower, end)), straight=straight)
    return out, bends


def _bend(root, middle, tip, want_root, want_middle, want_tip, straight=0.0):
    """Signed angle (degrees) from the wanted limb's plane to the played one's, each measured about its own
    root-to-tip axis and parallel-transported onto the played axis (a limb moved whole bends by 0). Returns 0 when
    either limb is degenerate or nearer its axis than ``straight`` (where positional checks govern)."""
    g_line, w_line = tip - root, want_tip - want_root
    if g_line.length < 1e-9 or w_line.length < 1e-9:
        return 0.0
    ga, wa = g_line.normalized(), w_line.normalized()
    u = (middle - root) - ga * (middle - root).dot(ga)
    w_off = (want_middle - want_root) - wa * (want_middle - want_root).dot(wa)
    v = wa.rotation_difference(ga) @ w_off
    floor = max(straight, 1e-9)
    if u.length < floor or v.length < floor:
        return 0.0
    return math.degrees(math.atan2(ga.dot(v.cross(u)), v.dot(u)))


def _metres(reach, d, time):
    """World metres of armature offset ``d`` at exact ``time`` (exact ``linear`` or evaluated/bounded ``World``)."""
    return reach.metres(d, time)


def judge(plan, played, first, last):
    """{ok, worst, inside, ends} from each time's per-bone offsets. Inside the gap, each bone may exceed its two ends'
    by no more than the match in turn, distance (share and world metres at that time), box residual (share and world),
    scale, and (for an IK limb's middle joint) signed bend."""
    from mathutils import Vector
    reach, height = world(plan), plan.height
    worst, over, inside, ends = None, -math.inf, [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]
    (start, start_bends), (stop, stop_bends) = played[float(first)], played[float(last)]
    for name in start:
        (t0, d0, s0), (t1, d1, s1) = start[name], stop[name]
        m0, m1 = _metres(reach, d0, first), _metres(reach, d1, last)
        ends = [max(ends[0], t0, t1), max(ends[1], d0.length / height, d1.length / height), max(ends[2], m0, m1)]
        for time, (bones, bends) in played.items():
            if time in (first, last):
                continue
            turn, d, scale = bones[name]
            residual = Vector([d[i] - min(max(d[i], min(d0[i], d1[i])), max(d0[i], d1[i])) for i in range(3)])
            metres = _metres(reach, d, time)
            scores = [(turn - max(t0, t1)) / MATCH_DEG,
                      (d.length - max(d0.length, d1.length)) / height / MATCH_SHARE,
                      (metres - max(m0, m1)) / MATCH_M,
                      residual.length / height / MATCH_SHARE,
                      _metres(reach, residual, time) / MATCH_M,
                      (scale - max(s0, s1)) / MATCH_SHARE]
            if name in bends and name in start_bends and name in stop_bends:
                b0, b1 = start_bends[name], stop_bends[name]
                scores.append(max(0.0, bends[name] - max(b0, b1), min(b0, b1) - bends[name]) / MATCH_DEG)
            inside = [max(inside[0], turn), max(inside[1], d.length / height), max(inside[2], metres)]
            score = max(scores)
            if score > over:
                worst, over = (name, round(time, 2), [round(v, 4) for v in scores]), score
    return {"ok": over <= 1.0, "worst": worst, "inside": [round(v, 5) for v in inside],
            "ends": [round(v, 5) for v in ends], "source": "merged_vs_bake"}


def failure_detail(control):
    """Actionable failure message naming the bone, frame, failing tolerance(s), and which comparison failed."""
    bone, frame, scores = control["worst"]
    idx = max(range(len(scores)), key=lambda i: scores[i])
    failed = [SCORE_NAMES[i] for i, v in enumerate(scores) if v > 1.0 and i < len(SCORE_NAMES)]
    which = ", ".join(failed) if failed else (SCORE_NAMES[idx] if idx < len(SCORE_NAMES) else "match")
    if control.get("source") == "seamed_reference":
        return ("the in-between didn't match the seamed reference once merged: at frame %s %s failed %s "
                "(%.1f times the match against the seamed reference)" % (frame, bone, which, scores[idx]))
    return ("the in-between didn't follow the baked controls once merged: at frame %s %s failed %s "
            "(%.1f times the match vs bake beyond its two ends)" % (frame, bone, which, scores[idx]))
