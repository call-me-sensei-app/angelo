# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Full-body posing by role (``body_pose.pose_body``) on unlike humanoids, in a background Blender.

Two procedural humanoids (``qa_humanoid``: a T-pose adult with clavicles and no root, an A-pose smaller rig with a
root and other names), each with Euler-moded limbs. A right-hand target forward and down, past the arm's reach, with
the feet pinned (doc/angelo/rigging.rst, "Full-body pose"):

* the hand reaches the target (within 1% of the height) and the solver says it reached;
* both feet stay where they were (within 0.5% of the height) and the knees bend forward;
* the hips moved (the body took part), and the limbs kept their rotation modes;
* a target far out of reach is reported as not reached, with the distance left, and the feet still stay;
* balance: on that far reach, the body's centre of mass (segment masses by role, computed here from the posed
  bones) stays over the planted feet and toes, widened by 3% of the height, where without balance it lies far
  beyond them;
* limits: a hand target on its own shoulder, which folds the elbow past 150 degrees without limits, never folds it
  past 150 degrees with them (measured from the posed bones' heads);
* the operator (``angelo.pose_body``, the person's F3 entry and the agent's verb) poses exactly as the function does
  from the same start, using only the named targets, and reports it finished.

Run through ``run_native_suites.py --include test_blender_body_pose``; check ``body-pose.json`` for ``success``.
Expected to fail on 5fc885e: the module does not exist there; the balance and limit checks on 665ecd73b27; the
operator check on 86aeb2bfbcd.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import math
import tempfile
import traceback
from pathlib import Path

import addon_utils  # noqa: E402
import bpy  # noqa: E402
from mathutils import Vector  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-body-pose-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_STATE_DIR=str(OUT / "state"), ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
                  ANGELO_LIBRARY_DIR=str(OUT / "library"))
from angelo_agent import ui  # noqa: E402  (bundled add-on path)

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False
from qa_humanoid import humanoid  # noqa: E402

REPORT = OUT / "body-pose.json"
ROLES = ["Hips", "Spine", "Chest", "Neck", "Head", "Root"] + [
    side + part for side in ("Left", "Right")
    for part in ("Shoulder", "UpperArm", "LowerArm", "Hand", "UpperLeg", "LowerLeg", "Foot", "Toes")]
state = {"success": False, "checks": {}, "details": {}}


def check(name, value, detail=None):
    state["checks"][name] = bool(value)
    if detail is not None:
        state["details"][name] = detail


def head(obj, bone):
    bpy.context.view_layer.update()
    return obj.matrix_world @ obj.pose.bones[bone].head


# Segment masses as fractions of the body (de Leva 1996), at each segment's middle; a role to itself is a point.
MASSES = [("Hips", "Spine", 0.112), ("Spine", "Chest", 0.163), ("Chest", "Neck", 0.160), ("Head", "Head", 0.069)] + [
    (side + a, side + b, m) for side in ("Left", "Right") for a, b, m in (
        ("UpperArm", "LowerArm", 0.027), ("LowerArm", "Hand", 0.016), ("Hand", "Hand", 0.006),
        ("UpperLeg", "LowerLeg", 0.142), ("LowerLeg", "Foot", 0.043), ("Foot", "Toes", 0.014))]


def centre_outside(obj, names, height):
    """How far the centre of mass lies beyond the feet seen from above (the hull of both feet and toes, where a
    standing body's weight rests), less 3% of the height."""
    pts = {r: head(obj, names[r]) for r in names if names[r] in obj.pose.bones}
    total = sum(m for _, _, m in MASSES)
    c = sum(((pts[a] + pts[b]) * (m / 2.0) for a, b, m in MASSES), Vector()) / total
    support = sorted({(round(pts[r].x, 9), round(pts[r].y, 9)) for r in pts
                      if r.endswith("Foot") or r.endswith("Toes")})

    def turn(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    hull = []
    for half in (support, support[::-1]):   # Andrew's monotone chain.
        chain = []
        for q in half:
            while len(chain) >= 2 and turn(chain[-2], chain[-1], q) <= 0:
                chain.pop()
            chain.append(q)
        hull += chain[:-1]
    q = (c.x, c.y)
    if len(hull) >= 3 and all(turn(a, b, q) >= 0 for a, b in zip(hull, hull[1:] + hull[:1])):
        return 0.0

    def to_edge(a, b):
        ab = (b[0] - a[0], b[1] - a[1])
        t = max(0.0, min(1.0, ((q[0] - a[0]) * ab[0] + (q[1] - a[1]) * ab[1]) / max(ab[0] ** 2 + ab[1] ** 2, 1e-18)))
        return math.hypot(q[0] - a[0] - t * ab[0], q[1] - a[1] - t * ab[1])
    gap = min(to_edge(a, b) for a, b in zip(hull, hull[1:] + hull[:1]))
    return max(0.0, gap - 0.03 * height)


def fold(obj, names, side):
    """The elbow's fold in degrees: 0 straight, 180 the forearm back along the upper arm."""
    s, e, w = (head(obj, names[side + r]) for r in ("UpperArm", "LowerArm", "Hand"))
    return math.degrees((e - s).angle(w - e))


def case(label, names, height, drop, clavicles, root):
    from angelo_agent import body_pose
    obj = humanoid(label, names, height, drop, clavicles=clavicles, root=root)
    for role in ROLES:
        if role in names and names[role] in obj.pose.bones and ("Arm" in role or "Leg" in role):
            obj.pose.bones[names[role]].rotation_mode = 'XYZ'
    feet = {side: head(obj, names[side + "Foot"]) for side in ("Left", "Right")}
    hips = head(obj, names["Hips"])
    knee_rest = head(obj, names["LeftLowerLeg"])
    hand = head(obj, names["RightHand"])
    target = hand + Vector((0.1, -0.25, -0.35)) * height
    solved = body_pose.pose_body(obj, {"RightHand": tuple(target)})
    body_pose.apply(obj, solved)
    reach = (head(obj, names["RightHand"]) - target).length
    moved = max((head(obj, names[s + "Foot"]) - feet[s]).length for s in feet)
    knee_forward = -(head(obj, names["LeftLowerLeg"]) - knee_rest).y
    modes = all(obj.pose.bones[names[r]].rotation_mode == 'XYZ' for r in ROLES
                if ("Arm" in r or "Leg" in r) and r in names)
    check("%s_hand_reaches" % label, solved["reached"] and reach < 0.01 * height, {"reach": round(reach, 4)})
    check("%s_feet_stay_knees_forward" % label, moved < 0.005 * height and knee_forward > -1e-4,
          {"feet_moved": round(moved, 4), "knee_forward": round(knee_forward, 4)})
    check("%s_body_took_part_modes_kept" % label, (head(obj, names["Hips"]) - hips).length > 1e-3 * height and modes)
    before = {pb.name: pb.matrix_basis.copy() for pb in obj.pose.bones}

    def restore():
        for pb in obj.pose.bones:
            pb.matrix_basis = before[pb.name]
    far = body_pose.pose_body(obj, {"RightHand": tuple(target + Vector((0, -5.0 * height, 0)))})
    body_pose.apply(obj, far)
    moved = max((head(obj, names[s + "Foot"]) - feet[s]).length for s in feet)
    check("%s_out_of_reach_reported" % label, not far["reached"] and far["errors"]["RightHand"] > height
          and moved < 0.005 * height, {"left": round(far["errors"]["RightHand"], 3)})
    outside = centre_outside(obj, names, height)
    restore()   # The same start for the pose without balance.
    loose = body_pose.pose_body(obj, {"RightHand": tuple(target + Vector((0, -5.0 * height, 0)))}, balance=False)
    body_pose.apply(obj, loose)
    loose_outside = centre_outside(obj, names, height)
    check("%s_balance_keeps_the_centre_over_the_feet" % label, outside <= 1e-3 * height < 0.01 * height < loose_outside,
          {"outside": round(outside, 4), "without_balance": round(loose_outside, 4)})
    restore()
    shoulder = head(obj, names["RightUpperArm"])   # The hand back on its own shoulder: past an elbow's range.
    free = body_pose.pose_body(obj, {"RightHand": tuple(shoulder)}, limits=False)
    body_pose.apply(obj, free)
    free_fold = fold(obj, names, "Right")
    restore()
    back = body_pose.pose_body(obj, {"RightHand": tuple(shoulder)})
    body_pose.apply(obj, back)
    check("%s_elbow_within_its_range" % label, free_fold > 150.5 and fold(obj, names, "Right") <= 150.0 + 0.5,
          {"fold": round(fold(obj, names, "Right"), 2), "without_limits": round(free_fold, 2),
           "left": round(back["errors"]["RightHand"], 4)})
    restore()
    aim = head(obj, names["RightHand"]) + Vector((0.05, -0.1, 0.1)) * height
    by_function = body_pose.pose_body(obj, {"RightHand": tuple(aim)})
    body_pose.apply(obj, by_function)
    expected = {r: head(obj, names[r]) for r in ("RightHand", "LeftHand", "Hips", "Head")}
    restore()
    done = bpy.ops.angelo.pose_body(armature=obj.name, targets={'RIGHT_HAND'}, right_hand=tuple(aim),
                                    left_hand=(0.0, 0.0, 9.0 * height))   # Not named in targets: ignored.
    off = max((head(obj, names[r]) - p).length for r, p in expected.items())
    check("%s_operator_poses_by_role" % label, done == {'FINISHED'} and off < 1e-5 * height, {"off": off})


def basis(obj):
    return {pb.name: [round(v, 9) for row in pb.matrix_basis for v in row] for pb in obj.pose.bones}


def priced(rig, aim):
    """An agent's Pose Body through a rig's own controls is priced before any work (``rig_drive.seconds``) and
    refused past one turn: with each evaluation made to cost a whole turn (any probe is then past it, whatever the
    rig's size), the rig is left as it was."""
    from angelo_agent import grant_guard, rig_drive, wrapped_op_budget
    before = basis(rig)
    real = rig_drive.evaluation_seconds
    rig_drive.evaluation_seconds = lambda target, trials=3: wrapped_op_budget.TURN_BUDGET_S
    try:
        with grant_guard.agent_script():
            try:
                bpy.ops.angelo.pose_body(armature=rig.name, targets={'RIGHT_HAND'}, right_hand=tuple(aim))
                said = "ran"
            except RuntimeError as error:
                said = str(error).strip()[:200]
    finally:
        rig_drive.evaluation_seconds = real
    check("agents_pose_through_controls_priced_and_refused_past_a_turn",
          "s, more than one turn" in said and basis(rig) == before,
          {"said": said, "untouched": basis(rig) == before, "budget_s": wrapped_op_budget.TURN_BUDGET_S})


def priced_after_probing(rig, aim):
    """Priced again once the controls are known (``rig_drive.priced``: the probing measured plus the writes), as
    retargeting is: with the writes made to cost a whole turn (the estimate before probing stays the rig's own, under
    it), an agent's Pose Body is refused after probing and the rig is left as it was, any switch put back."""
    from angelo_agent import grant_guard, rig_drive, wrapped_op_budget
    before = basis(rig)
    props = rig_drive.kept_properties(rig)
    real = rig_drive.write_seconds
    rig_drive.write_seconds = lambda target, posed, frame_count, evaluation: wrapped_op_budget.TURN_BUDGET_S
    try:
        with grant_guard.agent_script():
            try:
                bpy.ops.angelo.pose_body(armature=rig.name, targets={'RIGHT_HAND'}, right_hand=tuple(aim))
                said = "ran"
            except RuntimeError as error:
                said = str(error).strip()[:200]
    finally:
        rig_drive.write_seconds = real
    check("agents_pose_priced_again_once_controls_known",
          "s, more than one turn" in said and basis(rig) == before and rig_drive.kept_properties(rig) == props,
          {"said": said, "untouched": basis(rig) == before})


def driven_cases():
    """Role bones that constraints drive: Angelo's IK controls and a rig's own FK controls are posed through; a rig
    whose own constraint no control moves is refused."""
    from angelo_agent import body_pose, ik_controls
    height = 1.8
    names = {r: "k_" + r for r in ROLES}
    obj = humanoid("WithIK", names, height, 0, clavicles=True, root=False)
    ik_controls.add_ik_controls(obj)
    feet = {side: head(obj, names[side + "Foot"]) for side in ("Left", "Right")}
    aim = head(obj, names["RightHand"]) + Vector((0.05, -0.2, 0.15)) * height   # Within the arm's reach.
    done = bpy.ops.angelo.pose_body(armature=obj.name, targets={'RIGHT_HAND'}, right_hand=tuple(aim))
    reach = (head(obj, names["RightHand"]) - aim).length
    on = [round(c.influence, 6) for limb in ik_controls.limbs(obj) for c in ik_controls.switches(obj, limb)]
    moved = max((head(obj, names[s + "Foot"]) - feet[s]).length for s in feet)
    check("ik_controls_hand_reaches_through_them", done == {'FINISHED'} and reach < 0.01 * height
          and on and all(i == 1.0 for i in on) and moved < 0.005 * height,
          {"reach": round(reach, 4), "influences": on, "feet_moved": round(moved, 4)})
    measure = getattr(body_pose, "left", None)
    left = measure(obj, {"RightHand": tuple(aim)}) if measure else {}
    check("report_is_measured", "RightHand" in left and abs(left["RightHand"] - reach) < 1e-6,
          {"left": left, "reach": reach})

    names = {r: "f_" + r for r in ROLES}
    rig = humanoid("OwnFK", names, height, 0, clavicles=True, root=False)
    arm = [names[r] for r in ("RightUpperArm", "RightLowerArm", "RightHand")]
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode='EDIT')
    edit = rig.data.edit_bones
    parent = edit[arm[0]].parent
    for name in arm:   # The rig's own FK chain beside the arm; the arm copies it.
        bone = edit.new("CTL_" + name)
        bone.head, bone.tail, bone.roll = edit[name].head.copy(), edit[name].tail.copy(), edit[name].roll
        bone.parent, bone.use_deform = parent, False
        parent = bone
    bpy.ops.object.mode_set(mode='OBJECT')
    for name in arm:
        copy = rig.pose.bones[name].constraints.new('COPY_TRANSFORMS')
        copy.target, copy.subtarget = rig, "CTL_" + name
    bpy.context.view_layer.update()
    before = basis(rig)
    feet = {side: head(rig, names[side + "Foot"]) for side in ("Left", "Right")}
    aim = head(rig, names["RightHand"]) + Vector((0.05, -0.2, 0.15)) * height
    done = bpy.ops.angelo.pose_body(armature=rig.name, targets={'RIGHT_HAND'}, right_hand=tuple(aim))
    reach = (head(rig, names["RightHand"]) - aim).length
    after = basis(rig)
    moved = max((head(rig, names[s + "Foot"]) - feet[s]).length for s in feet)
    check("rig_own_controls_posed_through", done == {'FINISHED'} and reach < 0.01 * height
          and all(after[n] == before[n] for n in arm) and any(after["CTL_" + n] != before["CTL_" + n] for n in arm)
          and moved < 0.005 * height,
          {"reach": round(reach, 4), "feet_moved": round(moved, 4),
           "controls_moved": [n for n in arm if after["CTL_" + n] != before["CTL_" + n]]})
    priced(rig, head(rig, names["RightHand"]) + Vector((-0.05, -0.15, 0.1)) * height)
    priced_after_probing(rig, head(rig, names["RightHand"]) + Vector((-0.05, -0.15, 0.1)) * height)
    # Codex r26 SHOULD 1 + r27 SHOULD 2: driven agent pricing includes worst-case retry passes plus explicit
    # non-level updates (snap, read-back, restore), and pose_price prices driven rigs while returning 0.0 on plain.
    from angelo_agent import body_pose_turn, rig_drive, rigging_wrapped_ops
    plain_price = rigging_wrapped_ops.pose_price({"target": obj, "parameters": {"targets": ["RIGHT_HAND"]}})
    driven_1 = rigging_wrapped_ops.pose_price({"target": rig, "parameters": {"targets": ["RIGHT_HAND"], "pin_feet": False}})
    driven_3 = rigging_wrapped_ops.pose_price({"target": rig, "parameters": {"targets": ["RIGHT_HAND"], "pin_feet": True}})
    seen_passes = []
    real_ws = rig_drive.write_seconds
    def spy_ws(target, posed, frame_count, evaluation):
        seen_passes.append(frame_count)
        return real_ws(target, posed, frame_count, evaluation)
    rig_drive.write_seconds = spy_ws
    try:
        from angelo_agent import grant_guard
        with grant_guard.agent_script():
            bpy.ops.angelo.pose_body(armature=rig.name, targets={'RIGHT_HAND'},
                                     right_hand=tuple(head(rig, names["RightHand"])), pin_feet=False)
            bpy.ops.angelo.pose_body(armature=rig.name, targets={'RIGHT_HAND'},
                                     right_hand=tuple(head(rig, names["RightHand"])), pin_feet=True)
    finally:
        rig_drive.write_seconds = real_ws
    check("driven_pricing_accounts_for_retry_passes",
          plain_price == 0.0 and driven_1 > 0.0 and driven_3 > 0.0
          and body_pose_turn.write_budget(1) == (2, 2) and body_pose_turn.write_budget(3) == (3, 3)
          and body_pose_turn.write_budget(1, snapped=True) == (2, 10)
          and body_pose_turn.write_budget(3, snapped=True) == (3, 15)
          and body_pose_turn.write_budget(1, snapped=True, keyed=True) == (2, 12)
          and seen_passes == [2, 3],
          {"plain_price": plain_price, "driven_1": round(driven_1, 5), "driven_3": round(driven_3, 5),
           "seen_passes": seen_passes})

    # Codex r27 SHOULD 2: mixed driven + Angelo-IK rig explicitly prices snap, read-back, and restore updates and
    # validates the direct agent guard near the turn budget (24 updates for 7 write levels, not 21).
    from angelo_agent import wrapped_op_budget
    m_names = {r: "mb_" + r for r in ROLES}
    mixed_b = humanoid("MixedBudget", m_names, height, 0, clavicles=True, root=False)
    hc = chain_beside(mixed_b, [m_names["Head"]], "CTL_")[0]
    c_hc = mixed_b.pose.bones[m_names["Head"]].constraints.new('COPY_TRANSFORMS')
    c_hc.target, c_hc.subtarget = mixed_b, hc
    ik_controls.add_ik_controls(mixed_b)
    hold_b = bpy.data.objects.new("MixedBudgetHold", None)
    bpy.context.scene.collection.objects.link(hold_b)
    hold_b.location = head(mixed_b, m_names["RightHand"])
    anchor_b = mixed_b.pose.bones[m_names["RightHand"]].constraints.new('COPY_LOCATION')
    anchor_b.target = hold_b
    bpy.context.view_layer.update()
    orig_mb = body_pose_turn.snapshot(mixed_b)
    aim_mb = head(mixed_b, m_names["RightHand"]) + Vector((0.0, -0.1, 0.1)) * height
    solved_mb = body_pose.pose_body(mixed_b, {"RightHand": tuple(aim_mb)}, False, limits=False, balance=False)
    drive_mb, _ = body_pose._controls(mixed_b, list(solved_mb["desired"]), 1, snapped=True, keyed=False)
    L_mb = rig_drive.levels(mixed_b, {drive_mb.get(n, n) for n in solved_mb["desired"]})
    passes_mb, extra_mb = body_pose_turn.write_budget(1, snapped=True, keyed=False)
    budgeted_updates = L_mb * passes_mb + extra_mb
    actual_updates = [0]
    r_upd, r_ik, r_eff = rig_drive._update, ik_controls.set_ik_fk, body_pose._effectors_on_targets
    r_te, r_res = body_pose_turn.target_errors, body_pose_turn.restore
    def count_upd():
        actual_updates[0] += 1
        return r_upd()
    def count_ik(*a, **kw):
        actual_updates[0] += 1
        return r_ik(*a, **kw)
    def count_eff(*a, **kw):
        actual_updates[0] += 2
        return r_eff(*a, **kw)
    def count_te(o, s, update=True):
        if update:
            actual_updates[0] += 1
        return r_te(o, s, update=update)
    def count_res(o, saved):
        actual_updates[0] += 1
        return r_res(o, saved)
    rig_drive._update, ik_controls.set_ik_fk = count_upd, count_ik
    body_pose._effectors_on_targets = count_eff
    body_pose_turn.target_errors, body_pose_turn.restore = count_te, count_res
    try:
        # Run apply without probing (probing was counted separately; measure post-probe write/snap/read-back/restore).
        real_ctl = body_pose._controls
        body_pose._controls = lambda o, n, ac=1, sn=False, ky=False: (drive_mb, {})
        try:
            body_pose.apply(mixed_b, solved_mb)
        finally:
            body_pose._controls = real_ctl
    finally:
        rig_drive._update, ik_controls.set_ik_fk = r_upd, r_ik
        body_pose._effectors_on_targets = r_eff
        body_pose_turn.target_errors, body_pose_turn.restore = r_te, r_res
    # Near-budget guard test on mixed rig (remove world anchor & restore clean rest pose so admitted call reaches):
    mixed_b.pose.bones[m_names["RightHand"]].constraints.remove(anchor_b)
    body_pose_turn.restore(mixed_b, orig_mb)
    before_mb = basis(mixed_b)
    real_es = rig_drive.evaluation_seconds
    # Choose eval so 3*L (=21) would fit, while actual budgeted (probes + 2*L + extra >= 24) exceeds TURN_BUDGET_S.
    rig_drive.evaluation_seconds = lambda target, trials=3: wrapped_op_budget.TURN_BUDGET_S / (3 * L_mb + 1.5)
    try:
        with grant_guard.agent_script():
            try:
                bpy.ops.angelo.pose_body(armature=mixed_b.name, targets={'RIGHT_HAND'},
                                         right_hand=tuple(aim_mb), pin_feet=False, limits=False, balance=False)
                refused_msg = "ran"
            except RuntimeError as error:
                refused_msg = str(error).strip()[:200]
        untouched_mb = basis(mixed_b) == before_mb
        # Now just under budget: admitted and reaches!
        rig_drive.evaluation_seconds = lambda target, trials=3: wrapped_op_budget.TURN_BUDGET_S / (budgeted_updates + 20.0)
        with grant_guard.agent_script():
            admitted = bpy.ops.angelo.pose_body(armature=mixed_b.name, targets={'RIGHT_HAND'},
                                                right_hand=tuple(aim_mb), pin_feet=False, limits=False, balance=False)
        reach_mb = (head(mixed_b, m_names["RightHand"]) - aim_mb).length
        # Compare pose_price with IK on vs switched to FK (must strictly include snap/read-back extra):
        rig_drive.evaluation_seconds = lambda target, trials=3: 0.01
        price_ik = rigging_wrapped_ops.pose_price({"target": mixed_b,
                                                   "parameters": {"targets": ["RIGHT_HAND"], "pin_feet": False}})
        ik_controls.set_ik_fk(mixed_b, 'FK', snap=False)
        price_fk = rigging_wrapped_ops.pose_price({"target": mixed_b,
                                                   "parameters": {"targets": ["RIGHT_HAND"], "pin_feet": False}})
    finally:
        rig_drive.evaluation_seconds = real_es
    check("mixed_rig_budget_and_update_count",
          actual_updates[0] == budgeted_updates == 24 and L_mb == 7
          and "s, more than one turn" in refused_msg and untouched_mb
          and admitted == {'FINISHED'} and reach_mb < 1e-3 and price_ik > price_fk,
          {"L": L_mb, "actual_updates": actual_updates[0], "budgeted_updates": budgeted_updates,
           "refused_msg": refused_msg, "untouched": untouched_mb, "reach": round(reach_mb, 5),
           "price_ik": round(price_ik, 5), "price_fk": round(price_fk, 5)})

    # Codex r27 SHOULD 1: conflicting reaches over a scaled shared Chest exercise live -> R1 -> hybrid -> restore live.
    from mathutils import Matrix
    c_names = {r: "cf_" + r for r in ROLES}
    conf = humanoid("ConflictChest", c_names, height, 0, clavicles=True, root=False)
    c_hc_b = chain_beside(conf, [c_names["Head"]], "CTL_")[0]
    cc = conf.pose.bones[c_names["Head"]].constraints.new('COPY_TRANSFORMS')
    cc.target, cc.subtarget = conf, c_hc_b
    conf.pose.bones[c_names["Chest"]].scale = (1.0, 1.0, 1.08)
    for role in ("RightUpperArm", "RightLowerArm"):
        conf.data.bones[c_names[role]].inherit_scale = 'FIX_SHEAR'
    lu_c = conf.pose.bones[c_names["LeftUpperArm"]]
    lu_c.rotation_mode, lu_c.rotation_euler = 'XYZ', (0.0, 0.0, math.radians(90.0))
    bpy.context.view_layer.update()
    ru_h, rh_h = head(conf, c_names["RightUpperArm"]), head(conf, c_names["RightHand"])
    aim_cr = ru_h + (Matrix.Rotation(math.radians(-35.0), 3, 'Z') @ (rh_h - ru_h))
    aim_cl = head(conf, c_names["LeftHand"])
    c_trace = []
    real_te2 = body_pose_turn.target_errors
    def spy_te2(o, s, update=True):
        errs, erig = real_te2(o, s, update=update)
        c_trace.append({k: round(v, 6) for k, v in errs.items()})
        return errs, erig
    body_pose_turn.target_errors = spy_te2
    try:
        s_conf = body_pose.pose_body(conf, {"RightHand": tuple(aim_cr), "LeftHand": tuple(aim_cl)},
                                     False, limits=False, balance=False)
        body_pose.apply(conf, s_conf)
    finally:
        body_pose_turn.target_errors = real_te2
    rh_n, lh_n = c_names["RightHand"], c_names["LeftHand"]
    check("conflicting_reaches_shared_ancestor_limit",
          len(c_trace) == 3
          and c_trace[0][rh_n] > 5e-3 and c_trace[0][lh_n] < 1e-3
          and c_trace[1][rh_n] < 1e-4 and c_trace[1][lh_n] > 1e-2
          and c_trace[2][rh_n] > 5e-4 and c_trace[2][lh_n] < 1e-3
          and abs(conf.pose.bones[c_names["Chest"]].scale.z - 1.08) < 1e-4
          and s_conf["evaluated_errors"][lh_n] < 1e-3 and s_conf["evaluated_errors"][rh_n] > 5e-3,
          {"trace": c_trace, "final": {k: round(v, 6) for k, v in s_conf["evaluated_errors"].items()},
           "chest_scale": [round(v, 4) for v in conf.pose.bones[c_names["Chest"]].scale]})

    names = {r: "d_" + r for r in ROLES}
    own = humanoid("OwnControls", names, height, 0, clavicles=True, root=False)
    follow = own.pose.bones[names["RightLowerArm"]].constraints.new('COPY_ROTATION')
    follow.target, follow.subtarget = own, names["Chest"]   # The rig's own control drives the forearm.
    bpy.context.view_layer.update()
    before = basis(own)
    aim = head(own, names["RightHand"]) + Vector((0.05, -0.2, 0.15)) * height
    try:
        done, said = bpy.ops.angelo.pose_body(armature=own.name, targets={'RIGHT_HAND'}, right_hand=tuple(aim)), ""
    except RuntimeError as error:
        done, said = {'CANCELLED'}, str(error)
    check("rig_own_controls_refused_and_untouched", done == {'CANCELLED'} and names["RightLowerArm"] in said
          and basis(own) == before, {"result": sorted(done), "said": said})


def chain_beside(rig, bones, prefix, deform=False):
    """Non-deforming copies of ``bones`` (a chain, parents first) named ``prefix`` + bone, parented as a chain."""
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode='EDIT')
    edit = rig.data.edit_bones
    parent = edit[bones[0]].parent
    for name in bones:
        bone = edit.new(prefix + name)
        bone.head, bone.tail, bone.roll = edit[name].head.copy(), edit[name].tail.copy(), edit[name].roll
        bone.parent, bone.use_deform = parent, deform
        parent = bone
    bpy.ops.object.mode_set(mode='OBJECT')
    return [prefix + name for name in bones]


def drive_influence(rig, constraint, expression):
    """The constraint's influence driven by ``PROPS["IK_FK"]`` (a Rigify-style IK/FK switch), as ``expression``."""
    driver = constraint.driver_add("influence").driver
    driver.type, driver.expression = 'SCRIPTED', expression
    variable = driver.variables.new()
    variable.name, variable.type = "v", 'SINGLE_PROP'
    variable.targets[0].id, variable.targets[0].data_path = rig, 'pose.bones["PROPS"]["IK_FK"]'


def channels(obj, names):
    return {n: (tuple(obj.pose.bones[n].location), tuple(obj.pose.bones[n].rotation_euler),
                tuple(obj.pose.bones[n].rotation_quaternion), tuple(obj.pose.bones[n].scale)) for n in names}


def switched_rig_cases(height=1.8):
    """A Rigify-style switch (r1 review of 1cdeaa294f5): the arm follows an IK chain at IK_FK 0 and its FK controls at
    1, so probing must set the switch. An agent refused after probing leaves the switch, the evaluated arm and the
    controls' channels (an unwrapped 200 degree Euler) exactly as they were; the person's run reaches and names the
    switch with its bone."""
    from angelo_agent import body_pose, grant_guard, rig_drive, rig_edit, wrapped_op_budget
    names = {r: "w_" + r for r in ROLES}
    rig = humanoid("Switched", names, height, 0, clavicles=True, root=False)
    arm = [names[r] for r in ("RightUpperArm", "RightLowerArm", "RightHand")]
    fk, ik = chain_beside(rig, arm, "FK_"), chain_beside(rig, arm, "MCH_")
    bpy.ops.object.mode_set(mode='EDIT')
    props = rig.data.edit_bones.new("PROPS")
    props.head, props.tail, props.use_deform = (0.0, 0.0, -3.0 * height), (0.0, 0.1, -3.0 * height), False
    bpy.ops.object.mode_set(mode='OBJECT')
    rig.pose.bones["PROPS"]["IK_FK"] = 0.0
    rig.pose.bones["PROPS"].id_properties_ui("IK_FK").update(min=0.0, max=1.0)   # As Rigify's switch slider.
    anchor = bpy.data.objects.new("SwitchedAnchor", None)   # At the origin: its Child Of keeps each MCH bone in place.
    bpy.context.scene.collection.objects.link(anchor)
    for name in ik:
        pin = rig.pose.bones[name].constraints.new('CHILD_OF')
        pin.target = anchor
    for deformed, mch, control in zip(arm, ik, fk):
        follow_ik = rig.pose.bones[deformed].constraints.new('COPY_TRANSFORMS')
        follow_ik.target, follow_ik.subtarget = rig, mch
        drive_influence(rig, follow_ik, "1 - v")
        follow_fk = rig.pose.bones[deformed].constraints.new('COPY_TRANSFORMS')
        follow_fk.target, follow_fk.subtarget = rig, control
        drive_influence(rig, follow_fk, "v")
    rig.pose.bones[fk[0]].rotation_mode = 'XYZ'
    rig.pose.bones[fk[0]].rotation_euler = (0.0, math.radians(200.0), 0.0)   # Unwrapped: -160 is the same turn.
    bpy.context.view_layer.update()
    before = {n: rig.pose.bones[n].matrix.copy() for n in arm}
    kept = channels(rig, fk)
    aim = head(rig, names["RightHand"]) + Vector((0.05, -0.2, 0.15)) * height
    real = rig_drive.write_seconds
    rig_drive.write_seconds = lambda target, posed, frame_count, evaluation: wrapped_op_budget.TURN_BUDGET_S
    try:
        with grant_guard.agent_script():
            try:
                bpy.ops.angelo.pose_body(armature=rig.name, targets={'RIGHT_HAND'}, right_hand=tuple(aim))
                said = "ran"
            except RuntimeError as error:
                said = str(error).strip()[:200]
    finally:
        rig_drive.write_seconds = real
    bpy.context.view_layer.update()
    off = max(max(abs(x - y) for row_a, row_b in zip(rig.pose.bones[n].matrix, before[n]) for x, y in zip(row_a, row_b))
              for n in arm)
    check("refused_after_probing_puts_the_switch_and_channels_back",
          "s, more than one turn" in said and rig.pose.bones["PROPS"]["IK_FK"] == 0.0 and off < 1e-6
          and channels(rig, fk) == kept, {"said": said, "switch": rig.pose.bones["PROPS"]["IK_FK"], "arm_off": off,
                                          "channels_kept": channels(rig, fk) == kept})
    solved = body_pose.pose_body(rig, {"RightHand": tuple(aim)}, True)
    body_pose.apply(rig, solved)
    reach = (head(rig, names["RightHand"]) - aim).length
    said = rig_edit.switched_report(solved, "Posed")
    check("switch_set_reaches_and_is_named_with_its_bone", reach < 0.01 * height
          and rig.pose.bones["PROPS"]["IK_FK"] == 1.0 and "IK_FK (PROPS)" in said,
          {"reach": round(reach, 4), "said": said})


def keyed_and_kept_cases(height=1.8):
    """Keyed and authored state (r1 review): keys on a rig's own controls through Blender's keying on a rig with no
    action; a keyed pose on a half-IK Angelo limb keeps the blend; a stretched control keeps its scale; a rig with
    Angelo IK and its own torso control has both posed."""
    from angelo_agent import body_pose, ik_controls
    names = {r: "q_" + r for r in ROLES}
    rig = humanoid("KeyedOwn", names, height, 0, clavicles=True, root=False)
    arm = [names[r] for r in ("RightUpperArm", "RightLowerArm", "RightHand")]
    controls = chain_beside(rig, arm, "CTL_")
    for name, control in zip(arm, controls):
        copy = rig.pose.bones[name].constraints.new('COPY_TRANSFORMS')
        copy.target, copy.subtarget = rig, control
    rig.pose.bones[controls[0]].scale = (1.2, 1.2, 1.2)   # A stretched upper arm, as the person set it.
    bpy.context.view_layer.update()
    aim = tuple(head(rig, names["RightHand"]) + Vector((0.03, -0.1, 0.08)) * height)
    scene = bpy.context.scene
    try:
        solved = body_pose.pose_body(rig, {"RightHand": aim}, True, limits=False, balance=False)
        body_pose.apply(rig, solved, frame=12)
        said = ""
    except Exception as error:   # noqa: BLE001 - what this check looks for.
        said = str(error)[:300]
    from angelo_agent.anim_channels import channelbag
    bag = channelbag(rig)
    keyed = {fc.data_path.split('"')[1] for fc in (bag.fcurves if bag else ()) if fc.data_path.startswith("pose.bones")}
    check("own_controls_keyed_on_a_rig_with_no_action", not said and set(controls) & keyed and scene.frame_current != 12
          and all(abs(s - 1.2) < 1e-5 for s in rig.pose.bones[controls[0]].scale),
          {"said": said, "keyed": sorted(keyed), "scale": tuple(rig.pose.bones[controls[0]].scale)})

    names = {r: "h_" + r for r in ROLES}
    half = humanoid("HalfIK", names, height, 0, clavicles=True, root=False)
    ik_controls.add_ik_controls(half)
    for limb in ik_controls.limbs(half):
        for c in ik_controls.switches(half, limb):
            c.influence = 0.5
    aim = tuple(head(half, names["RightHand"]) + Vector((0.05, -0.2, 0.15)) * height)
    solved = body_pose.pose_body(half, {"RightHand": aim}, True)
    body_pose.apply(half, solved, frame=scene.frame_current)
    bpy.context.view_layer.update()
    blends = [round(c.influence, 6) for limb in ik_controls.limbs(half) for c in ik_controls.switches(half, limb)]
    bag = channelbag(half)
    influence_keys = [fc.data_path for fc in (bag.fcurves if bag else ()) if "influence" in fc.data_path]
    check("keyed_pose_keeps_an_ik_blend", blends and all(v == 0.5 for v in blends) and not influence_keys,
          {"influences": blends, "influence_keys": influence_keys})

    names = {r: "o_" + r for r in ROLES}   # r7 NIT: a foot held in IK to frame 10, FK from 11, a pose keyed at 15.
    hold = humanoid("IKHold", names, height, 0, clavicles=True, root=False)
    ik_controls.add_ik_controls(hold)
    foot = next(limb for limb in ik_controls.limbs(hold) if limb["end"] == names["LeftFoot"])
    scene.frame_set(1)
    ik_controls.set_ik_fk(hold, 'IK', ends=[foot["end"]], snap=True, frame=1)
    for frame in (1, 10):
        hold.pose.bones[foot["effector"]].keyframe_insert("location", frame=frame)
    scene.frame_set(11)
    ik_controls.set_ik_fk(hold, 'FK', ends=[foot["end"]], snap=True, frame=11)
    scene.frame_set(5)
    held = hold.pose.bones[foot["effector"]].matrix.copy()
    scene.frame_set(15)
    aim = tuple(head(hold, names["RightHand"]) + Vector((0.05, -0.2, 0.15)) * height)
    body_pose.apply(hold, body_pose.pose_body(hold, {"RightHand": aim}, True), frame=15)
    bag = channelbag(hold)
    late = sorted({k.co[0] for fc in (bag.fcurves if bag else ()) if foot["effector"] in fc.data_path
                   for k in fc.keyframe_points if k.co[0] > 11})
    scene.frame_set(5)
    drift = (hold.pose.bones[foot["effector"]].matrix.translation - held.translation).length
    check("keyed_pose_leaves_a_limb_switched_to_fk_unkeyed", not late and drift < 1e-5,
          {"later_effector_keys": late, "hold_drift": drift})
    scene.frame_set(1)

    names = {r: "m_" + r for r in ROLES}
    mixed = humanoid("Mixed", names, height, 0, clavicles=True, root=False)
    ik_controls.add_ik_controls(mixed)
    torso = chain_beside(mixed, [names["Chest"]], "CTL_")[0]
    copy = mixed.pose.bones[names["Chest"]].constraints.new('COPY_TRANSFORMS')
    copy.target, copy.subtarget = mixed, torso
    bpy.context.view_layer.update()
    aim = head(mixed, names["RightHand"]) + Vector((0.05, -0.2, 0.15)) * height
    solved = body_pose.pose_body(mixed, {"RightHand": tuple(aim)}, True)
    body_pose.apply(mixed, solved)
    reach = (head(mixed, names["RightHand"]) - aim).length
    from mathutils import Matrix
    from angelo_agent import retarget, rig_drive
    angelo = {limb[p] for limb in ik_controls.limbs(mixed) for p in ("effector", "pole") if limb[p]}
    probed = list(solved["desired"])
    managed = body_pose._managed(mixed, probed)
    found = rig_drive.controls(mixed, probed, height, managed, snapped=True)[0]   # Pose Body's: its snap poses them.
    baked = rig_drive.controls(mixed, probed, height, managed)[0]   # Retargeting's: R1's (Codex r23 MUST).
    wrist = next(limb["effector"] for limb in ik_controls.limbs(mixed) if limb["end"] == names["RightHand"])
    src = humanoid("MixedSrc", {r: "ms_" + r for r in ROLES}, height, 0, clavicles=True, root=False)
    src_hand = src.pose.bones["ms_RightHand"]
    src_hand.rotation_mode = 'QUATERNION'
    src.pose.bones["ms_Hips"].keyframe_insert("location", frame=1)
    src_hand.keyframe_insert("rotation_quaternion", frame=1)
    src_hand.rotation_quaternion = Matrix.Rotation(math.radians(45.0), 3, 'Z').to_quaternion()
    src.pose.bones["ms_Hips"].keyframe_insert("location", frame=2)
    src_hand.keyframe_insert("rotation_quaternion", frame=2)
    retarget.retarget(src, mixed, limbs='IK')
    scene.frame_set(1)
    wrist_f1 = _evaluated(mixed, names["RightHand"]).to_quaternion()
    scene.frame_set(2)
    wrist_f2 = _evaluated(mixed, names["RightHand"]).to_quaternion()
    src_f2 = _evaluated(src, "ms_RightHand").to_quaternion()
    wrist_turn = math.degrees(wrist_f1.rotation_difference(wrist_f2).angle)
    wrist_err = math.degrees(src_f2.rotation_difference(wrist_f2).angle)
    scene.frame_set(1)
    check("angelo_ik_and_own_controls_both_posed", reach < 0.01 * height and not angelo & set(found.values())
          and baked.get(names["RightHand"]) == wrist and abs(wrist_turn - 45.0) < 0.5 and wrist_err < 0.5,
          {"reach": round(reach, 4), "angelo_taken": sorted(angelo & set(found.values())),
           "retarget_right_hand": baked.get(names["RightHand"]), "wrist_effector": wrist,
           "baked_wrist_turn_deg": round(wrist_turn, 3), "baked_wrist_err_deg": round(wrist_err, 3)})


def writer_cases(height=1.8):
    """rig_drive.write as Pose Body's live edit uses it (live=True; Codex r2/r4 of the branch): a turn keeps a control's
    own local scale under a parent with non-uniform scale, the same turn written again changes nothing, and an Euler
    control keeps the triple nearest its last one. Retargeting's bake uses R1's writer (live=False)."""
    from mathutils import Euler, Matrix
    from angelo_agent import rig_drive
    names = {r: "s_" + r for r in ROLES}
    rig = humanoid("Writer", names, height, 0, clavicles=True, root=False)
    upper, lower = chain_beside(rig, [names["RightUpperArm"], names["RightLowerArm"]], "CTL_")
    rig.pose.bones[upper].scale = (2.0, 1.0, 1.0)   # The parent: non-uniform, inherited in full.
    pb = rig.pose.bones[lower]
    pb.rotation_mode, pb.scale = 'XYZ', (1.1, 1.1, 1.1)
    bpy.context.view_layer.update()
    turn = pb.matrix @ Matrix.Rotation(math.radians(45.0), 4, 'Z')
    lengths = []
    for _ in range(3):
        rig_drive.write(rig, {lower: ("rotation", turn)}, None, None, live=True)
        lengths.append(round(pb.matrix.to_3x3().col[1].length, 6))
    check("write_keeps_local_scale_under_a_nonuniform_parent",
          tuple(round(s, 6) for s in pb.scale) == (1.1, 1.1, 1.1) and len(set(lengths)) == 1,
          {"scale": tuple(pb.scale), "y_lengths": lengths})
    pb.scale = (1.0, 1.0, 1.0)
    rig.pose.bones[upper].scale = (1.0, 1.0, 1.0)
    pb.rotation_euler = Euler([math.radians(v) for v in (135.0, 30.0, 135.0)], 'XYZ')
    bpy.context.view_layer.update()
    before = tuple(pb.rotation_euler)
    small = pb.matrix @ Matrix.Rotation(math.radians(3.0), 4, 'X')
    rig_drive.write(rig, {lower: ("rotation", small)}, None, None, live=True)
    jump = max(abs(math.degrees(a - c)) for a, c in zip(pb.rotation_euler, before))
    check("write_keeps_euler_winding", jump < 10.0,
          {"before_deg": [round(math.degrees(v), 2) for v in before],
           "after_deg": [round(math.degrees(v), 2) for v in pb.rotation_euler]})


def retarget_root_case(height=1.8):
    """Retarget onto a rig whose switch probing would set refuses On the Root (no root above the hips) before any
    probe: the switch stays as the person left it (Codex r2 MUST 4)."""
    from angelo_agent import rig_edit, retarget
    rig = bpy.data.objects["Switched"]
    src = humanoid("RootSource", {r: "rs_" + r for r in ROLES}, height, 0, clavicles=True, root=False)
    src.pose.bones["rs_Hips"].keyframe_insert("location", frame=1)
    src.pose.bones["rs_Hips"].location.x = 0.1
    src.pose.bones["rs_Hips"].keyframe_insert("location", frame=2)
    rig.pose.bones["PROPS"]["IK_FK"] = 0.0
    rig.update_tag(refresh={'DATA'})
    bpy.context.view_layer.update()
    try:
        retarget.retarget(src, rig, root_motion='ROOT')
        said = "ran"
    except rig_edit.RigError as error:
        said = error.args[0]
    check("retarget_no_root_refused_before_any_switch", said == "no_root" and rig.pose.bones["PROPS"]["IK_FK"] == 0.0,
          {"said": said, "switch": rig.pose.bones["PROPS"]["IK_FK"]})


def unkeyed_edit_case(height=1.8):
    """A keyed Pose Body keys the pose the person sees, edits not yet keyed included (Codex r4 of 53fa26bd52a: reading
    the IK mode at the keyed frame evaluated the animation and wrote the curves' values over an unkeyed clavicle move).
    At the displayed frame and at another one, the clavicle's key holds the edited location."""
    from angelo_agent import body_pose, ik_controls
    from angelo_agent.anim_channels import channelbag
    scene, got = bpy.context.scene, {}
    for at in (1, 12):
        names = {r: "e%d_" % at + r for r in ROLES}
        rig = humanoid("Edited%d" % at, names, height, 0, clavicles=True, root=False)
        ik_controls.add_ik_controls(rig)
        for limb in ik_controls.limbs(rig):
            for c in ik_controls.switches(rig, limb):
                c.influence = 0.0
                c.keyframe_insert("influence", frame=1)
        clavicle = rig.pose.bones[names["RightShoulder"]]
        for frame in (1, 12):
            clavicle.keyframe_insert("location", frame=frame)
        scene.frame_set(1)
        clavicle.location.x += 0.05   # Unkeyed, Auto Keying off.
        edited = clavicle.location.x
        aim = head(rig, names["RightHand"]) + Vector((0.05, -0.2, 0.15)) * height
        solved = body_pose.pose_body(rig, {"RightHand": tuple(aim)}, True)
        body_pose.apply(rig, solved, frame=at)
        curve = channelbag(rig).fcurves.find('pose.bones["%s"].location' % names["RightShoulder"], index=0)
        got[at] = (round(edited, 6), round(curve.evaluate(at), 6))
    check("keyed_pose_keeps_unkeyed_edits", all(abs(a - b) < 1e-5 for a, b in got.values()), {"edited_vs_keyed": got})


def audit_cases(height=1.8):
    """Mac 2 audit of the port: a rotated, unevenly scaled armature is posed without shearing its bones (PB-03), one
    scaled flat is refused, and a probe that fails partway leaves the rig's switch as it was (PB-04)."""
    from angelo_agent import body_pose, rig_drive, rig_edit, rig_pose_write
    names = {r: "x_" + r for r in ROLES}
    rig = humanoid("Sheared", names, height, 0, clavicles=True, root=False)
    rig.rotation_euler, rig.scale = (0.0, 0.0, math.radians(45.0)), (2.0, 1.0, 1.0)
    bpy.context.view_layer.update()
    aim = head(rig, names["RightHand"]) + rig.matrix_world.to_3x3() @ Vector((0.05, -0.2, 0.15)) * height / 2.0
    start = (head(rig, names["RightHand"]) - aim).length
    solved = body_pose.pose_body(rig, {"RightHand": tuple(aim)}, True)
    # The matrices the writer hands Blender (Codex r8 NIT: Blender's write decomposes them; a "turned" entry is the
    # world turn in armature space, sheared on this rig, and squared in the bone's own frame before it is handed
    # over) and the channels written, both unsheared.
    handed = list(rig_pose_write.chain(rig, solved["desired"]).values())
    body_pose.apply(rig, solved)

    def sheared(matrices):
        worst = 0.0
        for m in matrices:
            m = m.to_3x3()
            cols = [m.col[i].normalized() for i in range(3)]
            worst = max(worst, abs(cols[0].dot(cols[1])), abs(cols[1].dot(cols[2])), abs(cols[0].dot(cols[2])))
        return worst
    shear = {"handed": sheared(handed), "channels": sheared(pb.matrix_basis for pb in rig.pose.bones)}
    worst = max(shear.values())
    reach = (head(rig, names["RightHand"]) - aim).length
    said = {}
    for label, scale in (("y_zero", (1.0, 0.0, 1.0)), ("z_zero", (1.0, 1.0, 0.0)), ("tiny", (5e-5,) * 3)):
        flat = humanoid("Flat_" + label, {r: label + "_" + r for r in ROLES}, height, 0, clavicles=True, root=False)
        flat.scale = scale
        bpy.context.view_layer.update()
        if label == "tiny":   # A uniformly tiny rig is invertible: never called flat (Codex r8; roles aside).
            said[label] = "scaled_flat" if body_pose._flat(flat.matrix_world.to_3x3()) else "ran"
            continue
        try:   # Refused as flat before its roles are read (a zero height read as "no_role" before: Codex r8).
            body_pose.pose_body(flat, {"RightHand": tuple(head(flat, label + "_RightHand"))}, True)
            said[label] = "ran"
        except rig_edit.RigError as error:
            said[label] = error.args[0]
    # Reached, or the miss reported: the solver works in world space, so a link turned across the stretched axis
    # changes length (the stated limit, rigging.rst); never a claim it reached what it missed. Either way the hand
    # went most of the way, and the receipt's error is the one measured (Codex r10: a hand that never moved and
    # reported so passed before).
    told = solved.get("evaluated_errors", {}).get(names["RightHand"])
    placed = {**solved.get("goals", {}), **solved.get("pins", {})}   # The flag is the measured errors against the
    measured = [(rig.matrix_world @ rig.pose.bones[n].head - Vector(at)).length   # tolerance (Codex r11 NIT: a 2%
                for n, at in placed.items()]                                       # allowance let a miss pass).
    flag_true = all(e <= solved["tolerance"] + 1e-6 for e in measured)
    honest = solved.get("evaluated_reached") is flag_true and reach < 0.5 * start \
        and told is not None and abs(told - reach) < 1e-4
    check("audit_sheared_armature_posed_unsheared_flat_refused", worst < 1e-4 and honest
          and said == {"y_zero": "scaled_flat", "z_zero": "scaled_flat", "tiny": "ran"},
          {"shear": shear, "reach": round(reach, 4), "start": round(start, 4), "told": told,
           "reported_reached": solved.get("evaluated_reached"), "flat": said})
    kept = {}   # A shear the hips inherit stays when only the hips move (Codex r9 and r10 MUSTs): an armature of one
    for label, turn, scale in (("unit", 0.0, (1.0, 1.0, 1.0)),   # scale, one with float32 noise turned, and one
                               ("noisy", 30.0, (1.0, 1.00000024, 0.99999988)),   # unevenly scaled (no turn there).
                               ("uneven", 0.0, (1.25, 1.0, 1.0))):
        names = {r: "j" + label + "_" + r for r in ROLES}
        rig = humanoid("InheritedShear_" + label, names, height, 0, clavicles=True, root=True)
        rig.rotation_euler, rig.scale = (0.0, 0.0, math.radians(turn)), scale
        rig.pose.bones[names["Root"]].scale = (2.0, 1.0, 1.0)
        hips = rig.pose.bones[names["Hips"]]
        hips.rotation_mode = 'XYZ'
        hips.rotation_euler = (0.0, 0.0, math.radians(45.0))
        bpy.context.view_layer.update()
        channels_before = (tuple(hips.location), tuple(hips.rotation_euler), tuple(hips.scale))
        body_pose.apply(rig, body_pose.pose_body(rig, {"Hips": tuple(head(rig, names["Hips"]))}, False,
                                                 limits=False, balance=False))
        bpy.context.view_layer.update()
        after = (tuple(hips.location), tuple(hips.rotation_euler), tuple(hips.scale))
        kept[label] = max(abs(a - b) for x, y in zip(channels_before, after) for a, b in zip(x, y))
    check("audit_inherited_shear_kept", max(kept.values()) < 1e-4, kept)
    # A real hips turn under a scaled Root keeps the hips' own scale and mirror (Codex r11 MUST: a 1 cm foot lift on
    # an unevenly scaled armature squared the turn in the armature's space and the hips' local X scale became 1.46).
    # The case it was found on, and held out: an armature of one scale (the turn sheared their local values before),
    # a mirrored hips, and a turn about another axis on a turned armature.
    turned = {}
    for label, arm_scale, arm_turn, hips_scale, hips_turn in (
            ("uneven", (1.25, 1.0, 1.0), 0.0, (1.0, 1.0, 1.0), (0.0, 45.0, 0.0)),
            ("unit", (1.0, 1.0, 1.0), 0.0, (1.0, 1.0, 1.0), (0.0, 45.0, 0.0)),
            ("mirrored", (1.25, 1.0, 1.0), 0.0, (-1.0, 1.0, 1.0), (0.0, 45.0, 0.0)),
            ("turned", (1.0, 0.8, 1.3), 30.0, (1.1, 0.9, 1.0), (20.0, 0.0, 35.0))):
        names = {r: "t" + label + "_" + r for r in ROLES}
        rig = humanoid("TurnedShear_" + label, names, height, 0, clavicles=True, root=True)
        rig.rotation_euler, rig.scale = (0.0, 0.0, math.radians(arm_turn)), arm_scale
        rig.pose.bones[names["Root"]].scale = (2.0, 1.0, 1.0)
        hips = rig.pose.bones[names["Hips"]]
        hips.rotation_mode = 'XYZ'
        hips.rotation_euler = tuple(math.radians(a) for a in hips_turn)
        hips.scale = hips_scale
        bpy.context.view_layer.update()
        own_before = hips.matrix_basis.to_3x3()
        foot = head(rig, names["LeftFoot"]) + Vector((0.0, 0.0, 0.01))
        solved = body_pose.pose_body(rig, {"Hips": tuple(head(rig, names["Hips"])), "LeftFoot": tuple(foot)}, False,
                                     limits=False, balance=False)
        body_pose.apply(rig, solved)
        bpy.context.view_layer.update()
        own = hips.matrix_basis.to_3x3()
        sizes = [abs(own.col[i].length - own_before.col[i].length) for i in range(3)]
        cols = [own.col[i].normalized() for i in range(3)]
        shear = max(abs(cols[0].dot(cols[1])), abs(cols[1].dot(cols[2])), abs(cols[0].dot(cols[2])))
        moved = own_before.to_quaternion().rotation_difference(own.to_quaternion()).angle
        error = (head(rig, names["LeftFoot"]) - foot).length
        told = solved.get("evaluated_errors", {}).get(names["LeftFoot"])
        turned[label] = {"size": round(max(sizes), 6), "shear": round(shear, 6), "mirror_kept":
                         (own.determinant() < 0.0) == (own_before.determinant() < 0.0),
                         "turn_degrees": round(math.degrees(moved), 3), "foot_error": round(error, 5),
                         # The foot reached, or the miss reported as measured: the legs below an unevenly scaled
                         # parent are rotation-posed and do not carry its shear (rigging.rst's stated limit; the r11
                         # head misses these by 0.11 to 0.47 m too: VM probe 12-04).
                         "foot_honest": error <= solved["tolerance"] + 1e-6 or (solved.get("evaluated_reached") is False
                                                                 and told is not None and abs(told - error) < 1e-4)}
    check("audit_inherited_shear_kept_under_a_turn",
          all(t["size"] < 1e-4 and t["shear"] < 1e-4 and t["mirror_kept"] and t["turn_degrees"] > 0.05
              and t["foot_honest"] for t in turned.values()), turned)
    # Hips a control drives keep the CONTROL's own scale (Codex r12 MUST: the turn was squared in the deform bone's
    # frame and the control, under a parent scaled (2, 1, 1), was written a local X scale of 1.46), through the
    # operator, on the review's setup and held out with a two-axis control turn and an unevenly scaled armature.
    driven = {}
    for label, arm_scale, ctl_turn in (("review", (1.0, 1.0, 1.0), (0.0, 45.0, 0.0)),
                                       ("held_out", (1.2, 1.0, 0.9), (25.0, 0.0, 40.0))):
        names = {r: "c" + label + "_" + r for r in ROLES}
        rig = humanoid("DrivenHips_" + label, names, height, 0, clavicles=True, root=False)
        rig.scale = arm_scale
        bpy.context.view_layer.objects.active = rig
        bpy.ops.object.mode_set(mode='EDIT')
        edit = rig.data.edit_bones
        hips_edit, parent = edit[names["Hips"]], None
        for name in ("CTLP_" + label, "CTL_" + label):   # An aligned parent, then the pelvis control under it.
            bone = edit.new(name)
            bone.head, bone.tail, bone.roll = hips_edit.head.copy(), hips_edit.tail.copy(), hips_edit.roll
            bone.parent, bone.use_deform = parent, False
            parent = bone
        bpy.ops.object.mode_set(mode='OBJECT')
        copy = rig.pose.bones[names["Hips"]].constraints.new('COPY_TRANSFORMS')
        copy.target, copy.subtarget, copy.remove_target_shear = rig, "CTL_" + label, False
        rig.pose.bones["CTLP_" + label].scale = (2.0, 1.0, 1.0)
        control = rig.pose.bones["CTL_" + label]
        control.rotation_mode = 'XYZ'
        control.rotation_euler = tuple(math.radians(a) for a in ctl_turn)
        bpy.context.view_layer.update()
        scale_before = tuple(control.scale)
        aim = head(rig, names["Hips"]) + Vector((0.0, 0.0, 0.01))
        done = bpy.ops.angelo.pose_body(armature=rig.name, targets={'HIPS'}, hips=tuple(aim), pin_feet=False,
                                        limits=False)
        bpy.context.view_layer.update()
        driven[label] = {"done": sorted(done), "scale_before": scale_before,
                         "turn": tuple(round(math.degrees(a), 3) for a in control.rotation_euler),
                         "parent_scale": tuple(round(v, 5) for v in rig.pose.bones["CTLP_" + label].scale),
                         "scale": tuple(round(v, 5) for v in control.scale),
                         "reach": round((head(rig, names["Hips"]) - aim).length, 5)}
    check("audit_driven_hips_keep_the_controls_own_scale",
          all(d["done"] == ['FINISHED'] and max(abs(a - b) for a, b in zip(d["scale"], d["scale_before"])) < 1e-4
              and d["reach"] < 1e-3 * height for d in driven.values()), driven)
    names = {r: "k_" + r for r in ROLES}   # An authored hips scale stays (Codex r8 MUST: the turn kept it a rotation).
    rig = humanoid("ScaledHips", names, height, 0, clavicles=True, root=False)
    rig.pose.bones[names["Hips"]].scale = (1.2, 1.2, 1.2)
    bpy.context.view_layer.update()
    spine = head(rig, names["Spine"])
    body_pose.apply(rig, body_pose.pose_body(rig, {"Hips": tuple(head(rig, names["Hips"]))}, True))
    bpy.context.view_layer.update()
    kept = tuple(rig.pose.bones[names["Hips"]].scale)
    check("audit_authored_hips_scale_kept", all(abs(v - 1.2) < 1e-4 for v in kept)
          and (head(rig, names["Spine"]) - spine).length < 0.005 * height,
          {"scale": kept, "spine_moved": round((head(rig, names["Spine"]) - spine).length, 5)})
    scene = bpy.context.scene   # A program's stage never enters Edit Mode (Codex r8 SHOULD: the edit path guarded).
    scene["_angelo_program_stage"] = "audit"
    try:
        with rig_edit.edit_bones(rig):
            said = "entered"
    except ValueError as error:
        said = str(error)
    finally:
        del scene["_angelo_program_stage"]
    check("audit_program_stage_never_edits_bones", "cannot add or edit bones" in said and rig.mode != 'EDIT',
          {"said": said[:120], "mode": rig.mode})
    rig = bpy.data.objects["Switched"]
    rig.pose.bones["PROPS"]["IK_FK"] = 0.0
    rig.update_tag(refresh={'DATA'})
    bpy.context.view_layer.update()
    real = rig_drive._best
    before = {pb.name: pb.matrix.copy() for pb in rig.pose.bones}

    def failing(*args, **kwargs):   # Fails once the switch has really moved (Codex r8 NIT: not at its kept 0.0).
        if rig.pose.bones["PROPS"]["IK_FK"] == 1.0:
            raise RuntimeError("probe failed")
        return real(*args, **kwargs)
    rig_drive._best = failing
    try:
        rig_drive.controls(rig, [n for n in ("w_RightUpperArm", "w_RightLowerArm")], height)
        said = "ran"
    except RuntimeError as error:
        said = str(error)
    finally:
        rig_drive._best = real
    bpy.context.view_layer.update()
    moved = max(max(abs(a - b) for ra, rb in zip(rig.pose.bones[n].matrix, m) for a, b in zip(ra, rb))
                for n, m in before.items())   # The whole evaluated matrix, rotation and scale too (Codex r9 NIT).
    check("audit_failed_probe_puts_the_switch_back", said == "probe failed" and rig.pose.bones["PROPS"]["IK_FK"] == 0.0
          and moved < 1e-5, {"said": said, "switch": rig.pose.bones["PROPS"]["IK_FK"], "moved": moved})


def _bone_like(rig, name, like, parent=None, turn_x=0.0):
    """Edit Mode: a non-deform bone at ``like``'s rest head and length, its rest frame turned ``turn_x`` degrees about
    ``like``'s X axis."""
    from mathutils import Matrix
    edit = rig.data.edit_bones
    source = edit[like]
    bone = edit.new(name)
    bone.head, bone.tail, bone.roll = source.head.copy(), source.tail.copy(), source.roll
    if turn_x:
        frame = source.matrix.copy() @ Matrix.Rotation(math.radians(turn_x), 4, 'X')
        bone.matrix = frame
    bone.parent, bone.use_deform = (edit[parent] if parent else None), False
    return bone


def writer_frame_cases(height=1.8):
    """The hips squared in the frame of the writer that writes them (Codex r14 at max effort, both MUSTs), through the
    operator: a pelvis control copied in Local space with its rest turned 90 degrees (R1's rest-offset mapping reaches;
    a move by the hips' armature-space change missed by 14 mm), and directly written hips under a Root a Copy Scale
    scales (2, 1, 1), written by rig_drive because a wrist control is driven (squared against the unconstrained chain
    they took a local X scale of 1.46). Then a driven hips turn: the evaluated direction and roll plane are the
    solve's (the review's NIT: the earlier fixtures only lifted)."""
    from angelo_agent import body_pose
    from mathutils import Vector
    names = {r: "lc_" + r for r in ROLES}
    rig = humanoid("LocalCopy", names, height, 0, clavicles=True, root=False)
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode='EDIT')
    _bone_like(rig, "LCTL", names["Hips"], turn_x=90.0)
    bpy.ops.object.mode_set(mode='OBJECT')
    copy = rig.pose.bones[names["Hips"]].constraints.new('COPY_TRANSFORMS')
    copy.target, copy.subtarget, copy.owner_space, copy.target_space = rig, "LCTL", 'LOCAL', 'LOCAL'
    rig.pose.bones["LCTL"].location = (0.0, 0.01, 0.0)
    bpy.context.view_layer.update()
    aim = rig.matrix_world @ rig.data.bones[names["Hips"]].head_local
    done = bpy.ops.angelo.pose_body(armature=rig.name, targets={'HIPS'}, hips=tuple(aim), pin_feet=False,
                                    limits=False)
    bpy.context.view_layer.update()
    reach = (head(rig, names["Hips"]) - aim).length
    check("writer_local_space_control_reaches", done == {'FINISHED'} and reach < 1e-3 * height + 1e-6,
          {"reach": round(reach, 6)})

    names = {r: "cs_" + r for r in ROLES}
    rig = humanoid("CopyScaleRoot", names, height, 0, clavicles=True, root=True)
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode='EDIT')
    _bone_like(rig, "CS_SRC", names["Root"])
    _bone_like(rig, "CS_WRIST", names["RightHand"])
    bpy.ops.object.mode_set(mode='OBJECT')
    rig.pose.bones["CS_SRC"].scale = (2.0, 1.0, 1.0)
    scale_copy = rig.pose.bones[names["Root"]].constraints.new('COPY_SCALE')
    scale_copy.target, scale_copy.subtarget = rig, "CS_SRC"
    wrist = rig.pose.bones[names["RightHand"]].constraints.new('COPY_TRANSFORMS')
    wrist.target, wrist.subtarget = rig, "CS_WRIST"
    hips = rig.pose.bones[names["Hips"]]
    hips.rotation_mode = 'XYZ'
    hips.rotation_euler = (0.0, math.radians(45.0), 0.0)
    bpy.context.view_layer.update()
    aim = head(rig, names["Hips"]) + Vector((0.0, 0.0, 0.01))
    done = bpy.ops.angelo.pose_body(armature=rig.name, targets={'HIPS'}, hips=tuple(aim), pin_feet=False,
                                    limits=False)
    bpy.context.view_layer.update()
    kept = tuple(round(v, 5) for v in hips.scale)
    reach = (head(rig, names["Hips"]) - aim).length
    check("writer_copy_scale_parent_keeps_the_hips_scale", done == {'FINISHED'}
          and max(abs(v - 1.0) for v in kept) < 1e-4 and reach < 1e-3 * height + 1e-6,
          {"scale": kept, "reach": round(reach, 6), "root_channels": tuple(rig.pose.bones[names["Root"]].scale)})

    names = {r: "dt_" + r for r in ROLES}   # One pelvis control (a chain of controls is the stated probe limit), on an
    rig = humanoid("DrivenTurn", names, height, 0, clavicles=True, root=False)   # unevenly scaled, turned armature.
    rig.rotation_euler, rig.scale = (0.0, 0.0, math.radians(30.0)), (1.2, 1.0, 0.9)
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode='EDIT')
    _bone_like(rig, "DTC", names["Hips"])
    bpy.ops.object.mode_set(mode='OBJECT')
    copy = rig.pose.bones[names["Hips"]].constraints.new('COPY_TRANSFORMS')
    copy.target, copy.subtarget = rig, "DTC"
    bpy.context.view_layer.update()
    before = (rig.matrix_world @ rig.pose.bones[names["Hips"]].matrix).to_3x3().col[1].normalized()
    lean = head(rig, names["Head"]) + rig.matrix_world.to_3x3() @ Vector((0.0, -0.25, -0.05)) * height
    hips_at = head(rig, names["Hips"])
    solved = body_pose.pose_body(rig, {"Hips": tuple(hips_at), "Head": tuple(lean)}, False, limits=False,
                                 balance=False)   # The solve the operator makes (the same inputs), for its matrix.
    want = (rig.matrix_world @ solved["exact"][names["Hips"]]).to_3x3()
    done = bpy.ops.angelo.pose_body(armature=rig.name, targets={'HIPS', 'HEAD'}, hips=tuple(hips_at),
                                    head=tuple(lean), pin_feet=False, limits=False, balance=False)
    bpy.context.view_layer.update()
    got = (rig.matrix_world @ rig.pose.bones[names["Hips"]].matrix).to_3x3()
    direction = math.degrees(got.col[1].normalized().angle(want.col[1].normalized()))
    plane = want.col[1].cross(want.col[2]).normalized()
    roll_off = abs(got.col[2].normalized().dot(plane))
    turned = math.degrees(want.col[1].normalized().angle(before))
    check("writer_driven_hips_turn_keeps_direction_and_roll_plane",
          done == {'FINISHED'} and direction < 0.05 and roll_off < 1e-3 and turned > 1.0,
          {"direction_degrees": round(direction, 4), "roll_off": round(roll_off, 6), "hips_lean": round(turned, 3)})

    shear_held, mirrored, planted = r15_cases(height)
    check("writer_remove_target_shear_lift_keeps_the_roll", shear_held["turn_change_degrees"] < 0.05, shear_held)
    check("writer_mirrored_control_keeps_its_handedness", mirrored["axes_kept"] and mirrored["done"], mirrored)
    check("writer_planted_effector_stays_on_its_pin", planted["moved"] < 1e-4 and planted["done"], planted)
    r16 = r16_cases(height)
    check("r16_range_of_motion_holds_through_the_snap",
          r16["range"]["effector_off"] < 1e-4 and r16["range"]["hand_off"] < 0.005 * height, r16["range"])
    check("r16_dormant_fk_scale_moves_no_untargeted_hand", r16["dormant"]["done"]
          and r16["dormant"]["effector_moved"] < 1e-4 and r16["dormant"]["hand_moved"] < 1e-4, r16["dormant"])
    check("r16_keyed_effector_keeps_its_euler_winding", abs(r16["winding"]["keyed_degrees"] - 181.0) < 0.5,
          r16["winding"])
    check("r16_inactive_fk_stretch_keeps_the_wrist_on_target", all(
        got["done"] and got["fk"] == 1.0 and got["wrist_off"] < 1e-3 * height + 1e-6
        and all(abs(a - b) < 1e-4 for a, b in zip(got["forearm_size"], got["before"]))
        for got in r16["switch"].values()), r16["switch"])
    check("r16_inherit_scale_none_lift_keeps_the_roll", r16["inherit_none"]["done"]
          and r16["inherit_none"]["roll_change_degrees"] < 0.05, r16["inherit_none"])


def _chest_control(rig, names, control):
    """A rig's own chest control (Copy Transforms, rest-matched): Pose Body then writes through rig_drive."""
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode='EDIT')
    _bone_like(rig, control, names["Chest"], parent=names["Spine"])
    bpy.ops.object.mode_set(mode='OBJECT')
    copy = rig.pose.bones[names["Chest"]].constraints.new('COPY_TRANSFORMS')
    copy.target, copy.subtarget = rig, control
    bpy.context.view_layer.update()


def r16_cases(height=1.8):
    """Codex r16 at max effort, each a regression from R1: (1) Range of Motion holds when the hand is asked to its own
    shoulder (the effector goes where the solve put the hand, not to the raw goal); (2) on a mixed rig a dormant FK
    forearm scale (1.2, under active IK) moves no untargeted hand; (3) a keyed effector keeps its Euler winding
    (+181 degrees, not -179); (4) a Rigify-style inactive FK forearm stretched 1.2 leaves the wrist on target; (5)
    a hips-only lift keeps the pelvis roll with Inherit Scale None under a Root scaled (1.04, 1, 1)."""
    from angelo_agent import body_pose, ik_controls
    from mathutils import Matrix, Vector
    out = {}
    names = {r: "rm_" + r for r in ROLES}
    rig = humanoid("RangeHeld", names, height, 0, clavicles=True, root=False)
    ik_controls.add_ik_controls(rig)
    bpy.context.view_layer.update()
    shoulder = head(rig, names["RightUpperArm"])
    solved = body_pose.pose_body(rig, {"RightHand": tuple(shoulder)}, False, limits=True, balance=False)
    body_pose.apply(rig, solved)
    end = Vector(solved["ends"][names["RightHand"]])
    limb = next(l for l in ik_controls.limbs(rig) if l["end"] == names["RightHand"])
    out["range"] = {"effector_off": round((_evaluated(rig, limb["effector"]).translation - end).length, 6),
                    "hand_off": round((head(rig, names["RightHand"]) - end).length, 5),
                    "asked_from_end": round((end - shoulder).length, 4)}
    names = {r: "md_" + r for r in ROLES}
    rig = humanoid("MixedDormant", names, height, 0, clavicles=True, root=False)
    _chest_control(rig, names, "MD_CHEST")
    ik_controls.add_ik_controls(rig)
    ik_controls.set_ik_fk(rig, 'FK')
    rig.pose.bones[names["RightLowerArm"]].scale = (1.2, 1.2, 1.2)
    ik_controls.set_ik_fk(rig, 'IK', snap=False)
    limb = next(l for l in ik_controls.limbs(rig) if l["end"] == names["RightHand"])
    effector, hand = _evaluated(rig, limb["effector"]).translation.copy(), head(rig, names["RightHand"])
    done = bpy.ops.angelo.pose_body(armature=rig.name, targets={'HIPS'}, hips=tuple(head(rig, names["Hips"])),
                                    pin_feet=False, limits=False, balance=False)
    out["dormant"] = {"done": done == {'FINISHED'},
                      "effector_moved": round((_evaluated(rig, limb["effector"]).translation - effector).length, 6),
                      "hand_moved": round((head(rig, names["RightHand"]) - hand).length, 6)}
    names = {r: "ew_" + r for r in ROLES}
    rig = humanoid("EulerWinding", names, height, 0, clavicles=True, root=False)
    ik_controls.add_ik_controls(rig)
    limb = next(l for l in ik_controls.limbs(rig) if l["end"] == names["RightHand"])
    pb = rig.pose.bones[limb["effector"]]
    pb.rotation_mode = 'XYZ'
    pb.rotation_euler = (0.0, 0.0, math.radians(181.0))
    pb.keyframe_insert("rotation_euler", frame=1)
    bpy.context.scene.frame_set(1)
    solved = body_pose.pose_body(rig, {"RightHand": tuple(head(rig, names["RightHand"]))}, False, limits=False,
                                 balance=False)
    body_pose.apply(rig, solved, frame=10)
    from angelo_agent.anim_channels import channelbag
    curve = channelbag(rig).fcurves.find('pose.bones["%s"].rotation_euler' % limb["effector"], index=2)
    out["winding"] = {"keyed_degrees": round(math.degrees(curve.evaluate(10)), 3)}
    names = {r: "sd_" + r for r in ROLES}
    rig = humanoid("SwitchDormant", names, height, 0, clavicles=True, root=False)
    arm = [names[r] for r in ("RightUpperArm", "RightLowerArm", "RightHand")]
    fk, ik = chain_beside(rig, arm, "SDF_"), chain_beside(rig, arm, "SDM_")
    bpy.ops.object.mode_set(mode='EDIT')
    props = rig.data.edit_bones.new("PROPS")
    props.head, props.tail, props.use_deform = (0.0, 0.0, -3.0 * height), (0.0, 0.1, -3.0 * height), False
    bpy.ops.object.mode_set(mode='OBJECT')
    rig.pose.bones["PROPS"]["IK_FK"] = 0.0
    rig.pose.bones["PROPS"].id_properties_ui("IK_FK").update(min=0.0, max=1.0)
    anchor = bpy.data.objects.new("SwitchDormantAnchor", None)   # Keeps the IK copies out of discovery (as
    bpy.context.scene.collection.objects.link(anchor)               # Switched), so the probe must reach FK
    for name in ik:                                                  # (Codex r17 NIT).
        rig.pose.bones[name].constraints.new('CHILD_OF').target = anchor
    for deformed, mch, control in zip(arm, ik, fk):
        follow_ik = rig.pose.bones[deformed].constraints.new('COPY_TRANSFORMS')
        follow_ik.target, follow_ik.subtarget = rig, mch
        drive_influence(rig, follow_ik, "1 - v")
        follow_fk = rig.pose.bones[deformed].constraints.new('COPY_TRANSFORMS')
        follow_fk.target, follow_fk.subtarget = rig, control
        drive_influence(rig, follow_fk, "v")
    out["switch"] = {}
    for kind, scale in (("stretch", (1.2, 1.2, 1.2)), ("width", (1.2, 1.0, 1.0))):   # Codex r16 MUST, r17 MUST.
        rig.pose.bones["PROPS"]["IK_FK"] = 0.0
        for control in fk:
            rig.pose.bones[control].matrix_basis = Matrix.Identity(4)
        rig.pose.bones[fk[1]].scale = scale   # The inactive FK forearm's scale (IK shows).
        bpy.context.view_layer.update()
        wrist = head(rig, names["RightHand"])
        sizes = [round(rig.pose.bones[arm[1]].matrix.col[i].length, 5) for i in range(3)]
        done = bpy.ops.angelo.pose_body(armature=rig.name, targets={'RIGHT_HAND'}, right_hand=tuple(wrist),
                                        pin_feet=False, limits=False, balance=False)
        bpy.context.view_layer.update()
        out["switch"][kind] = {
            "done": done == {'FINISHED'}, "fk": rig.pose.bones["PROPS"]["IK_FK"],
            "wrist_off": round((head(rig, names["RightHand"]) - wrist).length, 5),
            "forearm_size": [round(rig.pose.bones[arm[1]].matrix.col[i].length, 5) for i in range(3)],
            "before": sizes}
    names = {r: "in_" + r for r in ROLES}
    rig = humanoid("InheritNone", names, height, 0, clavicles=True, root=True)
    rig.data.bones[names["Hips"]].inherit_scale = 'NONE'
    rig.pose.bones[names["Root"]].scale = (1.04, 1.0, 1.0)
    hips = rig.pose.bones[names["Hips"]]
    hips.rotation_mode = 'QUATERNION'
    hips.rotation_quaternion = Matrix.Rotation(math.radians(45.0), 3, 'Y').to_quaternion()
    before = _evaluated(rig, names["Hips"]).to_quaternion()
    done = bpy.ops.angelo.pose_body(armature=rig.name, targets={'HIPS'},
                                    hips=tuple(head(rig, names["Hips"]) + Vector((0.0, 0.0, 0.01))),
                                    pin_feet=False, limits=False, balance=False)
    after = _evaluated(rig, names["Hips"]).to_quaternion()
    out["inherit_none"] = {"done": done == {'FINISHED'},
                           "roll_change_degrees": round(math.degrees(before.rotation_difference(after).angle), 4)}
    return out


def _evaluated(rig, name):
    bpy.context.view_layer.update()
    return rig.matrix_world @ rig.pose.bones[name].matrix


def r15_cases(height):
    """Codex r15 at max effort, through the operator: a hips-only lift keeps (1) the roll of hips a control drives with
    Remove Target Shear under a parent scaled (1.04, 1, 1) (R1's matrix through Blender's setter: squaring moved it
    1.1 degrees), (2) a wrist control mirrored (-1, 1, 1) as it was (restoring the scale alone flipped its axes), and
    (3) a planted foot's IK effector on its pin with a 1.2 FK shin (the snap read the longer FK leg)."""
    from angelo_agent import ik_controls
    from mathutils import Matrix, Vector
    names = {r: "rs_" + r for r in ROLES}
    rig = humanoid("RemoveShear", names, height, 0, clavicles=True, root=False)
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode='EDIT')
    _bone_like(rig, "RSP", names["Hips"])
    _bone_like(rig, "RSC", names["Hips"], parent="RSP")
    _bone_like(rig, "RSW", names["RightHand"], parent=names["RightLowerArm"])
    bpy.ops.object.mode_set(mode='OBJECT')
    copy = rig.pose.bones[names["Hips"]].constraints.new('COPY_TRANSFORMS')
    copy.target, copy.subtarget, copy.remove_target_shear = rig, "RSC", True
    wrist = rig.pose.bones[names["RightHand"]].constraints.new('COPY_TRANSFORMS')
    wrist.target, wrist.subtarget = rig, "RSW"
    rig.pose.bones["RSP"].scale = (1.04, 1.0, 1.0)
    control = rig.pose.bones["RSC"]
    control.rotation_mode = 'QUATERNION'
    control.rotation_quaternion = Matrix.Rotation(math.radians(45.0), 3, 'Y').to_quaternion()
    rig.pose.bones["RSW"].scale = (-1.0, 1.0, 1.0)
    before, hand = _evaluated(rig, names["Hips"]).to_quaternion(), _evaluated(rig, names["RightHand"]).to_3x3()
    aim = head(rig, names["Hips"]) + Vector((0.0, 0.0, 0.01))
    done = bpy.ops.angelo.pose_body(armature=rig.name, targets={'HIPS'}, hips=tuple(aim), pin_feet=False,
                                    limits=False)
    after, hand_after = _evaluated(rig, names["Hips"]).to_quaternion(), _evaluated(rig, names["RightHand"]).to_3x3()
    shear_held = {"done": done == {'FINISHED'}, "turn_change_degrees":
                  round(math.degrees(before.rotation_difference(after).angle), 4)}
    axes = [hand.col[i].normalized().dot(hand_after.col[i].normalized()) for i in range(3)]
    mirrored = {"done": done == {'FINISHED'}, "axes_kept": min(axes) > 0.999, "axis_dots": [round(a, 4) for a in axes],
                "scale": tuple(rig.pose.bones["RSW"].scale)}

    names = {r: "pe_" + r for r in ROLES}
    rig = humanoid("PlantedEffector", names, height, 0, clavicles=True, root=False)
    _chest_control(rig, names, "PE_CHEST")   # A control of the rig's own: written through rig_drive (Codex r16 NIT).
    ik_controls.add_ik_controls(rig)
    ik_controls.set_ik_fk(rig, 'FK')
    rig.pose.bones[names["LeftLowerLeg"]].scale = (1.2, 1.2, 1.2)
    ik_controls.set_ik_fk(rig, 'IK', snap=False)   # Keep Pose off: the effector stays where it was planted.
    limb = next(l for l in ik_controls.limbs(rig) if l["end"] == names["LeftFoot"])
    pin, foot = _evaluated(rig, limb["effector"]).translation.copy(), head(rig, names["LeftFoot"])
    done = bpy.ops.angelo.pose_body(armature=rig.name, targets={'HIPS'}, hips=tuple(head(rig, names["Hips"])),
                                    pin_feet=True, limits=False, balance=False)
    planted = {"done": done == {'FINISHED'},
               "moved": max(round((_evaluated(rig, limb["effector"]).translation - pin).length, 6),
                            round((head(rig, names["LeftFoot"]) - foot).length, 6))}
    return shear_held, mirrored, planted


def main():
    try:
        case("Adult", {r: "a_" + r for r in ROLES}, 1.8, 0, clavicles=True, root=False)
        case("Small", {r: "S." + r.lower() for r in ROLES}, 1.2, 40, clavicles=False, root=True)
        driven_cases()
        switched_rig_cases()
        keyed_and_kept_cases()
        writer_cases()
        retarget_root_case()
        unkeyed_edit_case()
        audit_cases()
        writer_frame_cases()
        state["success"] = len(state["checks"]) == 51 and all(state["checks"].values())
    except Exception:
        state["error"] = traceback.format_exc()
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_BODY_POSE", json.dumps(
        {"success": state["success"], "failed": sorted(k for k, v in state["checks"].items() if not v)}), flush=True)
    sys.exit(0 if state["success"] else 1)


main()
