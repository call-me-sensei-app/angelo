# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Humanoid IK control rig setup, role queries, pole placement and calibration helpers."""

import math

import bpy
from mathutils import Quaternion, Vector

from .game_rig import role_map
from .rig_edit import RigError, edit_bones, new_bone, top_above

MARK, FOR, KIND = "angelo_ik_control", "angelo_ik_for", "angelo_ik_kind"
UPPER, LOWER, MECHANISM = "angelo_ik_upper", "angelo_ik_lower", "angelo_ik_mechanism"
_IK_CON, _ROT_CON, _FOLLOW_CON = "Angelo IK", "Angelo IK Rotation", "Angelo IK Follow"
OURS = (_IK_CON, _ROT_CON, _FOLLOW_CON)
LIMBS = (("UpperLeg", "LowerLeg", "Foot", 1.0), ("UpperArm", "LowerArm", "Hand", -1.0))
SEED_DEGREES = 1.0   # The mechanism's starting bend: Blender's IK can't shorten a perfectly straight chain.
MAX_BAKE_FRAMES = 50000


def set_bone_visible(obj, name, visible):
    """Set visibility in BOTH Pose/Object Mode (``PoseBone.hide``, Blender 5.x) and Edit Mode (``Bone.hide``)."""
    hide = not bool(visible)
    changed = False
    pb = obj.pose.bones.get(name) if obj.pose is not None else None
    if pb is not None and hasattr(pb, "hide"):
        pb.hide = hide
        changed = True
    db = obj.data.bones.get(name) if obj.data is not None else None
    if db is not None and hasattr(db, "hide"):
        db.hide = hide
        changed = True
    return changed


def is_bone_hidden(obj, name):
    """Return True when ``name`` is hidden in Pose/Object Mode (Blender 5.x ``PoseBone.hide``)."""
    pb = obj.pose.bones.get(name) if obj.pose is not None else None
    if pb is not None and hasattr(pb, "hide"):
        return bool(pb.hide)
    db = obj.data.bones.get(name) if obj.data is not None else None
    return bool(db.hide) if db is not None and hasattr(db, "hide") else False


def _signed_angle(a, b, normal):
    """The angle from ``a`` to ``b`` about ``normal`` (Blender's pole-angle convention)."""
    angle = a.angle(b)
    return -angle if normal.dot(a.cross(b)) > 0 else angle


def driven(obj, names):
    """The bones in ``names`` with a constraint or driver that is not Angelo's (``add_ik_controls`` and Pose Body
    check them: the rig's own controls drive them)."""
    from . import ik_soft, rig_twist_pose   # Its posing twist limit only holds a turn: the bone still takes IK.
    posing = rig_twist_pose.owned(obj)
    ours_twist = [c for _pb, c in posing]
    own_ik_paths = {c.path_from_id() for c in own_constraints(obj, tips=True)}
    own_driver_paths = (
        {c.path_from_id(prop) for c in ours_twist for prop, _, _, _ in rig_twist_pose.DRIVEN}
        | ik_soft.soft_ik_driver_paths(obj)
    )
    out = [
        n for n in names
        if any(
            c.path_from_id() not in own_ik_paths and not any(c == o for o in ours_twist)
            for c in obj.pose.bones[n].constraints
        )
    ]
    drivers = obj.animation_data.drivers if obj.animation_data else ()
    for fcurve in drivers:
        if fcurve.data_path in own_driver_paths:
            continue
        for n in names:
            escaped = bpy.utils.escape_identifier(n)
            if (fcurve.data_path.startswith('pose.bones["%s"]' % escaped)
                    or fcurve.data_path.startswith('pose.bones["%s"]' % n)) and n not in out:
                out.append(n)
    return out


_driven = driven


def limbs(obj):
    """[{end, lower, upper, effector, pole}] for each limb with Angelo's IK on it."""
    out = []
    for bone in obj.data.bones:
        if bone.get(KIND) != "effector":
            continue
        end, upper, lower = bone.get(FOR), bone.get(UPPER), bone.get(LOWER)
        if not all(n in obj.pose.bones for n in (end, upper, lower)):
            continue
        if obj.pose.bones[end].constraints.get(_ROT_CON) is None:
            continue
        pole = next((b.name for b in obj.data.bones if b.get(KIND) == "pole" and b.get(FOR) == end), None)
        out.append({"end": end, "lower": lower, "upper": upper, "effector": bone.name, "pole": pole})
    return out


def limb_states(obj):
    """Live per-limb IK/FK summary at the current playhead for cards and diagnostics."""
    out = []
    roles = {}
    try:
        r, _, _ = role_map(obj)
        roles = {v: k for k, v in r.items()}
    except Exception:
        pass
    for limb in limbs(obj):
        sw = switches(obj, limb)
        infl = max((float(c.influence) for c in sw), default=0.0)
        role_name = roles.get(limb["end"], "")
        kind = "ARM" if "Hand" in role_name else ("LEG" if "Foot" in role_name else "LIMB")
        vis = not is_bone_hidden(obj, limb["effector"])
        out.append({
            "end": limb["end"],
            "role": role_name,
            "kind": kind,
            "mode": "IK" if infl > 0.5 else "FK",
            "influence": infl,
            "visible": vis,
            "effector": limb["effector"],
            "pole": limb["pole"],
        })
    return out


def mechanism(obj, limb):
    """(upper, lower, tip) names of the IK mechanism Angelo IK made for ``limb``, found by its marker
    (``angelo_ik_mechanism`` = the limb's end) and its chain (the tip hangs from the lower copy, the lower from the
    upper, the upper from outside), never by name: a long bone name is cut to Blender's limit when ``MCH_IK_`` is
    put before it (ai-motion r14 MUST 2). None unless exactly that chain of three is there."""
    marked = [b for b in obj.data.bones if b.get(MECHANISM) == limb["end"]]
    if len(marked) != 3:
        return None
    names = {b.name for b in marked}
    roots = [b for b in marked if b.parent is None or b.parent.name not in names]
    if len(roots) != 1:
        return None
    chain = roots
    for _ in range(2):
        children = [b for b in marked if b.parent is not None and b.parent.name == chain[-1].name]
        if len(children) != 1:
            return None
        chain.append(children[0])
    return tuple(b.name for b in chain)


def own_constraints(obj, tips=True):
    """The constraints Angelo IK installed on ``obj``, by where and how it puts them (never by name alone: a
    constraint of the person's may carry the name; ai-motion r13 MUST 1): on each limb, the upper and lower bones'
    Copy Transforms following their own mechanism bones (``mechanism``), the end's Copy Rotation from the effector,
    and, with ``tips``, the mechanism tip's IK to the effector with its pole on this rig. A list of the constraints.

    The IK/FK switch keys the first three, so an animated influence there is the switch's (checked by the
    In-between's switch check). Nothing of Angelo's animates the tip's IK: a scan for animated settings passes
    ``tips=False`` so a person's keyed tip influence still counts (r14 MUST 1)."""
    out = []
    pb = obj.pose.bones
    for limb in limbs(obj):
        made = mechanism(obj, limb)
        if made is None:
            continue
        for bone, copy in ((limb["upper"], made[0]), (limb["lower"], made[1])):
            c = pb[bone].constraints.get(_FOLLOW_CON)
            if c is not None and c.type == 'COPY_TRANSFORMS' and c.target == obj and c.subtarget == copy:
                out.append(c)
        c = pb[limb["end"]].constraints.get(_ROT_CON)
        if c is not None and c.type == 'COPY_ROTATION' and c.target == obj and c.subtarget == limb["effector"]:
            out.append(c)
        if not tips or made[2] not in pb:
            continue
        from . import ik_soft
        soft_info = ik_soft.resolve_soft_ik(obj, limb)
        valid_subtargets = {limb["effector"]}
        if soft_info is not None:
            valid_subtargets.add(soft_info["target"])
            out.extend(soft_info["constraints"])
        c = pb[made[2]].constraints.get(_IK_CON)
        if c is not None and c.type == 'IK' and c.target == obj and c.subtarget in valid_subtargets and \
                c.pole_target == (obj if limb["pole"] else None) and c.pole_subtarget == (limb["pole"] or ""):
            out.append(c)
    return out


def switches(obj, limb):
    """The constraints the IK/FK switch sets: the limb's upper and lower bones follow the IK mechanism, the end
    turns with the effector."""
    out = []
    for bone_name, cname in ((limb["upper"], _FOLLOW_CON), (limb["lower"], _FOLLOW_CON), (limb["end"], _ROT_CON)):
        pb = obj.pose.bones.get(bone_name)
        con = pb.constraints.get(cname) if pb is not None else None
        if con is not None:
            out.append(con)
    return out


def pole_place(limb, pose, pole_matrix, fallback_dir=None):
    """The pole's armature-space matrix for a limb posed as ``pose`` ({bone: armature-space matrix}): off the elbow or
    knee on the side the limb bends, half the limb's length out, so IK bends it the same way. A straight limb uses
    ``fallback_dir`` (carried from the previous frame or rest bend) when given, else keeps ``pole_matrix``."""
    mid, base = pose[limb["lower"]].translation, pose[limb["upper"]].translation
    tip = pose[limb["end"]].translation
    span = tip - base
    along = span.normalized() if span.length > 1e-9 else Vector((0.0, 0.0, -1.0))
    bend = (mid - base) - along * (mid - base).dot(along)
    out = pole_matrix.copy()
    half = ((mid - base).length + (tip - mid).length) * 0.5
    if bend.length > 5e-3 * max(span.length, 1e-9):
        out.translation = mid + bend.normalized() * half
    elif fallback_dir is not None:
        fb = fallback_dir - along * fallback_dir.dot(along)
        if fb.length > 1e-6:
            out.translation = mid + fb.normalized() * half
    return out


def _limb_bend_dir(limb, pose):
    """Return unit bend vector perpendicular to upper->end when clearly bent, else None."""
    mid, base, tip = pose[limb["lower"]].translation, pose[limb["upper"]].translation, pose[limb["end"]].translation
    span = tip - base
    if span.length <= 1e-9:
        return None
    along = span.normalized()
    bend = (mid - base) - along * (mid - base).dot(along)
    if bend.length > 5e-3 * span.length:
        return bend.normalized()
    return None


def _remove(obj, ends=None):
    from . import ik_soft
    ik_soft.remove_soft_ik(obj, ends=ends)
    target_ends = set(ends) if ends is not None else None
    own_paths = {c.path_from_id() for c in own_constraints(obj, tips=True)}
    if target_ends is None:
        for pb in obj.pose.bones:
            for constraint in [c for c in pb.constraints if c.path_from_id() in own_paths]:
                pb.constraints.remove(constraint)
        old = [b.name for b in obj.data.bones if b.get(MARK) or b.get(MECHANISM)]
    else:
        lim_by_end = {limb["end"]: limb for limb in limbs(obj) if limb["end"] in target_ends}
        for limb in lim_by_end.values():
            mech = mechanism(obj, limb) or ()
            for name in (limb["upper"], limb["lower"], limb["end"]) + tuple(mech):
                pb = obj.pose.bones.get(name)
                if pb is not None:
                    for constraint in [c for c in pb.constraints if c.path_from_id() in own_paths]:
                        pb.constraints.remove(constraint)
        old = [
            b.name for b in obj.data.bones
            if (b.get(MARK) and b.get(FOR) in target_ends) or (b.get(MECHANISM) in target_ends)
        ]
    if old:
        with edit_bones(obj) as edit:
            for name in old:
                if name in edit:
                    edit.remove(edit[name])


def _limb_chains(roles, limb="ALL"):
    selected_limbs = LIMBS
    if limb == "ARMS":
        selected_limbs = tuple(entry for entry in LIMBS if entry[2] == "Hand")
    elif limb == "LEGS":
        selected_limbs = tuple(entry for entry in LIMBS if entry[2] == "Foot")
    found = []
    for side in ("Left", "Right"):
        for upper, lower, end, bend_sign in selected_limbs:
            names = [roles.get(side + part) for part in (upper, lower, end)]
            if all(names):
                found.append((names, bend_sign))
    return found


def driven_limbs(obj):
    """The arm and leg bones (by role) that a constraint or driver other than Angelo's IK moves: keys written to them
    don't show (a Rigify or Auto-Rig Pro deform bone follows its control rig), and Angelo can't add IK to them."""
    return _driven(obj, [n for names, _ in _limb_chains(role_map(obj)[0]) for n in names])


def can_add(obj, limb="ALL"):
    """What ``add_ik_controls`` needs, read without changing anything: (roles, mapping, [(limb bone names, bend sign)]),
    or the refusal it would give (``RigError`` "no_limbs" or "constrained")."""
    roles, mapping, _ = role_map(obj)
    if limb == "AUTO":
        all_found = _limb_chains(roles, limb="ALL")
        if not all_found:
            raise RigError("no_limbs")
        free = [(names, sign) for names, sign in all_found if not _driven(obj, names)]
        if not free:
            all_driven = _driven(obj, [n for names, _ in all_found for n in names])
            raise RigError("constrained", *all_driven[:8])
        return roles, mapping, free
    found = _limb_chains(roles, limb=limb)
    if not found:
        raise RigError("no_limbs")
    driven_bones = _driven(obj, [n for names, _ in found for n in names])
    if driven_bones:
        raise RigError("constrained", *driven_bones[:8])
    return roles, mapping, found


def add_ik_controls(obj, limb="ALL"):
    """Add (or replace) effectors, poles and IK on ``obj``'s limbs; returns the number of limbs controlled."""
    roles, mapping, found = can_add(obj, limb=limb)
    _remove(obj, ends=None if limb == "ALL" else [names[2] for names, _ in found])
    forward = Vector(mapping.forward) if mapping.forward is not None else Vector((0.0, -1.0, 0.0))
    forward_arm = (obj.matrix_world.inverted().to_3x3() @ forward).normalized()
    anchor = top_above(obj, roles["Hips"]) if "Hips" in roles else None
    hips = roles.get("Hips")
    made = []
    with edit_bones(obj) as edit:
        for (upper, lower, end), bend_sign in found:
            base, mid, tip = edit[upper].head.copy(), edit[lower].head.copy(), edit[end].head.copy()
            span = tip - base
            along = span.normalized()
            bend = (mid - base) - along * (mid - base).dot(along)
            if bend.length < 1e-4 * span.length:
                bend = forward_arm * bend_sign
            length = (mid - base).length + (tip - mid).length
            effector = new_bone(edit, "IK_" + end, edit[end].matrix.copy(), edit[end].length)
            pole = edit.new("Pole_" + lower)
            pole.head = mid + bend.normalized() * length * 0.5
            pole.tail = pole.head + Vector((0.0, 0.0, 0.05 * length))
            effector.parent = edit[anchor] if anchor else None
            pole.parent = edit[hips] if hips else effector.parent
            # The mechanism: exact rest copies of the limb's bones sized to the full joint-to-joint segment lengths
            # (hip->knee, knee->ankle; shoulder->elbow, elbow->wrist) so multi-segment deform rigs (e.g. 2-segment
            # Rigify game rigs) solve with true limb reach; connected when tails meet heads.
            u_span, l_span = mid - base, tip - mid
            u_axis = edit[upper].matrix.to_3x3().col[1].normalized()
            l_axis = edit[lower].matrix.to_3x3().col[1].normalized()
            cos_tol = math.cos(math.radians(10.0))
            u_len = u_span.length if u_span.length > 1e-6 and u_span.normalized().dot(u_axis) > cos_tol else edit[upper].length
            l_len = l_span.length if l_span.length > 1e-6 and l_span.normalized().dot(l_axis) > cos_tol else edit[lower].length
            m_upper = new_bone(edit, "MCH_IK_" + upper, edit[upper].matrix.copy(), u_len)
            m_lower = new_bone(edit, "MCH_IK_" + lower, edit[lower].matrix.copy(), l_len)
            m_tip = new_bone(edit, "MCH_IK_" + end, edit[end].matrix.copy(), edit[end].length)
            m_upper.parent, m_lower.parent, m_tip.parent = edit[upper].parent, m_upper, m_lower
            for bone in (effector, pole, m_upper, m_lower, m_tip):
                bone.use_deform = False
                bone.use_connect = False
            if (m_upper.tail - m_lower.head).length < 1e-3 * max(length, 1e-6):
                m_lower.use_connect = True
            if (m_lower.tail - m_tip.head).length < 1e-3 * max(length, 1e-6):
                m_tip.use_connect = True
            made.append((upper, lower, end, effector.name, pole.name, (m_upper.name, m_lower.name, m_tip.name),
                         (mid - base).cross(bend)))
    for upper, lower, end, effector, pole, mech, hinge_axis in made:
        for name, kind in ((effector, "effector"), (pole, "pole")):
            bone = obj.data.bones[name]
            bone[MARK], bone[FOR], bone[KIND] = True, end, kind
            set_bone_visible(obj, name, True)
        obj.data.bones[effector][UPPER], obj.data.bones[effector][LOWER] = upper, lower
        for name in mech:
            obj.data.bones[name][MECHANISM] = end
            set_bone_visible(obj, name, False)
        m_upper, m_lower, m_tip = mech
        base_bone, end_head = obj.data.bones[m_upper], obj.data.bones[m_tip].head_local
        pole_head = obj.data.bones[pole].head_local
        chain = end_head - base_bone.head_local
        projected = chain.cross(pole_head - base_bone.head_local).cross(base_bone.tail_local - base_bone.head_local)
        angle = _signed_angle(base_bone.x_axis, projected, base_bone.tail_local - base_bone.head_local)
        ik = obj.pose.bones[m_tip].constraints.new('IK')
        ik.name = _IK_CON
        ik.target, ik.subtarget = obj, effector
        ik.pole_target, ik.pole_subtarget, ik.pole_angle = obj, pole, angle
        # Without the tail, Blender's solver drops the owner and counts from its parent (iksolver_plugin.cc):
        # 2 is the mechanism's upper and lower bones, the chain the pole angle is solved for.
        ik.use_tail, ik.chain_count = False, 2
        seed = obj.pose.bones[m_lower]   # Its own bone: a starting bend toward the limb's bend side.
        axis = obj.data.bones[m_lower].matrix_local.inverted().to_3x3() @ hinge_axis
        seed.rotation_mode = 'QUATERNION'
        seed.rotation_quaternion = Quaternion(axis.normalized(), -math.radians(SEED_DEGREES)) \
            if axis.length > 1e-9 else Quaternion()
        for name, source in ((upper, m_upper), (lower, m_lower)):
            follow = obj.pose.bones[name].constraints.new('COPY_TRANSFORMS')
            follow.name = _FOLLOW_CON
            follow.target, follow.subtarget = obj, source
        rotation = obj.pose.bones[end].constraints.new('COPY_ROTATION')
        rotation.name = _ROT_CON
        rotation.target, rotation.subtarget = obj, effector
    _calibrate_poles(obj, [(effector, pole, mech) for _, _, _, effector, pole, mech, _ in made])
    return len(made)


def _about(a, b, axis):
    """The signed angle from ``a`` to ``b`` about ``axis``, of their parts square to it."""
    a = a - axis * a.dot(axis)
    b = b - axis * b.dot(axis)
    return math.atan2(axis.dot(a.cross(b)), a.dot(b))


def _calibrate_poles(obj, limbs_made):
    """Measure each limb's pole angle instead of predicting it: with every effector moved a fifth of the way toward
    its limb's root (so the limb bends), turn the pole angle by the angle between where the elbow or knee went and
    where the pole is, about the root-to-effector line; if that made it worse, turn the other way. The solver's
    frame and a rig's bone roll then never matter. Effectors go back after; the armature is shown meanwhile (a
    viewport-disabled object isn't evaluated)."""
    hidden, hidden_viewport = obj.hide_get(), obj.hide_viewport
    obj.hide_viewport = False
    obj.hide_set(False)
    view_layer = bpy.context.view_layer
    pb = obj.pose.bones
    from . import ik_soft
    saved = {eff: (pb[eff].location.copy(), pb[eff].rotation_quaternion.copy(), pb[eff].rotation_euler.copy())
             for eff, _, _ in limbs_made}
    saved_soft = {}
    for eff, _, _ in limbs_made:
        if ik_soft.PROP_STRENGTH in pb[eff]:
            saved_soft[eff] = float(pb[eff][ik_soft.PROP_STRENGTH])
            pb[eff][ik_soft.PROP_STRENGTH] = 0.0
    try:
        view_layer.update()
        for eff, _, (m_upper, _, m_tip) in limbs_made:
            m = pb[eff].matrix.copy()
            m.translation = m.translation + (pb[m_upper].head - pb[m_tip].head) * 0.2
            pb[eff].matrix = m
        view_layer.update()

        def errors():
            out = {}
            for eff, pole, (m_upper, m_lower, _) in limbs_made:
                root = pb[m_upper].head
                axis = (pb[eff].head - root).normalized()
                out[eff] = _about(pb[m_lower].head - root, pb[pole].head - root, axis)
            return out
        first = errors()
        iks = {eff: pb[m_tip].constraints[_IK_CON] for eff, _, (_, _, m_tip) in limbs_made}
        for eff, ik in iks.items():
            ik.pole_angle = _wrap(ik.pole_angle + first[eff])
        view_layer.update()
        second = errors()
        for eff, ik in iks.items():
            if abs(second[eff]) > 0.5 * abs(first[eff]):   # The solver turns the other way: undo and go back.
                ik.pole_angle = _wrap(ik.pole_angle - 2.0 * first[eff])
    finally:
        for eff, val in saved_soft.items():
            pb[eff][ik_soft.PROP_STRENGTH] = val
        for eff, (location, quaternion, euler) in saved.items():
            pb[eff].location, pb[eff].rotation_quaternion, pb[eff].rotation_euler = location, quaternion, euler
        obj.hide_set(hidden)
        obj.hide_viewport = hidden_viewport
        view_layer.update()


def _wrap(angle):
    return math.atan2(math.sin(angle), math.cos(angle))
