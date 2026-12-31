# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Rig topology, IK/FK chain, and writable pelvis/effector resolution for Soft Leg Anti-Pop."""

from mathutils import Vector

from . import ik_controls, ik_soft, rig_pose_write
from .game_rig import role_map
from .refusal_codes import RefusalError
from .skeleton_facts import FactsError

_SIDES = ("Left", "Right")
_LOCATION_BLOCKERS = frozenset({"COPY_TRANSFORMS", "COPY_LOCATION", "CHILD_OF", "LIMIT_LOCATION"})
_CHAIN_FOLLOWERS = frozenset({"COPY_TRANSFORMS", "COPY_ROTATION"})
_MECH_PREFIXES = ("MCH-", "ORG-", "DEF-", "WGT-", "VIS-")


def _is_mech_or_hidden(armature, bone_name):
    db = armature.data.bones.get(bone_name)
    pb = armature.pose.bones.get(bone_name)
    if db is None or pb is None:
        return True
    if getattr(db, "hide", False) or getattr(pb, "hide", False):
        return True
    return bone_name.startswith(_MECH_PREFIXES)


def _is_ancestor(armature, ancestor_name, descendant_name):
    if not ancestor_name or not descendant_name:
        return False
    db = armature.data.bones.get(descendant_name)
    if db is None:
        return False
    return any(p.name == ancestor_name for p in db.parent_recursive)


def _is_ancestor_or_self(armature, ancestor_name, descendant_name):
    return ancestor_name == descendant_name or _is_ancestor(armature, ancestor_name, descendant_name)


def _location_blocker_reason(armature, bone_name, ignore_constraints=()):
    pb = armature.pose.bones.get(bone_name)
    db = armature.data.bones.get(bone_name)
    if pb is None or db is None:
        return f"bone {bone_name!r} not found"
    if db.use_connect:
        return f"bone {bone_name!r} is connected to its parent"
    if any(pb.lock_location):
        return f"bone {bone_name!r} has locked location channels"
    for con in pb.constraints:
        if con in ignore_constraints or con.mute or con.influence <= 1e-4:
            continue
        if con.type in _LOCATION_BLOCKERS:
            return f"bone {bone_name!r} is constrained by {con.name!r} ({con.type})"
    return None


def _has_location_blocker(armature, bone_name, ignore_constraints=()):
    return _location_blocker_reason(armature, bone_name, ignore_constraints=ignore_constraints) is not None


def _has_active_constraint(pb, ignore_constraints=()):
    return any(con not in ignore_constraints and not con.mute and con.influence > 1e-4 for con in pb.constraints)


def _fk_chain_bones(leg):
    """Return the writable FK bone triplet ``(fk_upper, fk_lower, fk_end)`` (never silently substituting deform bones)."""
    return (
        leg.get("fk_upper") or leg["upper"],
        leg.get("fk_lower") or leg["lower"],
        leg.get("fk_end") or leg["end"],
    )


def _pose_and_inv(armature, bone_name, world):
    """Return ``(world_matrix, parent_rest_world_inv)`` so ``inv @ new_world_pos`` gives ``bone.location``."""
    pb = armature.pose.bones[bone_name]
    mat_w = world @ pb.matrix
    if _has_active_constraint(pb):
        rest = rig_pose_write.rest_in_parent(pb.bone)
        parent_w = (world @ pb.parent.matrix @ rest) if pb.parent is not None else (world @ pb.bone.matrix_local)
        if abs(parent_w.determinant()) <= 1e-9:
            raise RefusalError(
                f"Control bone {bone_name!r} has a singular parent transform and cannot be compensated safely",
                code="UNSUPPORTED",
            )
        return mat_w, parent_w.inverted()
    if abs(mat_w.determinant()) <= 1e-9:
        raise RefusalError(
            f"Control bone {bone_name!r} has a singular transform (zero scale) and cannot be compensated safely",
            code="UNSUPPORTED",
        )
    return mat_w, pb.matrix_basis @ mat_w.inverted()


def _validate_armature_scale(world, armature_name):
    linear = world.to_3x3()
    if abs(linear.determinant()) <= 1e-9 or linear.is_negative:
        raise RefusalError(
            f"Armature {armature_name!r} has negative or singular object scale; apply object scale first",
            code="UNSUPPORTED",
        )
    scale = linear.to_scale()
    max_s, min_s = max(scale), min(scale)
    if min_s <= 1e-7 or (max_s - min_s) > max_s * 1e-3 or not linear.is_orthogonal_axis_vectors:
        raise RefusalError(
            f"Armature {armature_name!r} has non-uniform or sheared object scale; apply object scale first",
            code="UNSUPPORTED",
        )


def _trace_ik_constraint(armature, start_bone, max_hops=4, *, include_inactive=False):
    """Find an IK constraint on ``start_bone`` or upstream through Copy Transforms/Rotation drivers."""
    visited = set()
    queue = [start_bone]
    hops = 0
    while queue and hops <= max_hops:
        nxt = []
        for bname in queue:
            if bname in visited or bname not in armature.pose.bones:
                continue
            visited.add(bname)
            pb = armature.pose.bones[bname]
            for con in pb.constraints:
                if con.mute:
                    continue
                if not include_inactive and con.influence <= 0.5:
                    continue
                if con.type == "IK" and con.target == armature and con.subtarget in armature.pose.bones:
                    return bname, con
                if con.type in _CHAIN_FOLLOWERS and con.target == armature and con.subtarget in armature.pose.bones:
                    nxt.append(con.subtarget)
        queue = nxt
        hops += 1
    return None, None


def _trace_fk_writable_bone(armature, bone_name, max_hops=4, *, ignore_constraints=()):
    """Follow active Copy Transforms/Rotation drivers on an FK bone to find its writable control."""
    cur = bone_name
    visited = set()
    ignored = set(ignore_constraints or ())
    for _ in range(max_hops + 1):
        if not cur or cur in visited or cur not in armature.pose.bones:
            return None
        visited.add(cur)
        pb = armature.pose.bones[cur]
        followers = [
            con for con in pb.constraints
            if con not in ignored and not con.mute and con.influence > 0.5 and con.type in _CHAIN_FOLLOWERS
        ]
        if not followers:
            return None if any(pb.lock_rotation) else cur
        target_sub = next(
            (con.subtarget for con in followers if con.target == armature and con.subtarget in armature.pose.bones),
            None,
        )
        if target_sub is None or target_sub in visited:
            return None
        cur = target_sub
    return None


def _resolve_writable_pelvis(
    armature, bone_name, *, leg_uppers=(), trunk_bone=None, forbid_ancestors_of=(), ignore_constraints=(),
):
    """Resolve the best writable pelvis/COG control moving both legs (and trunk on MMD/Rigify)."""
    candidates = []
    visited = set()
    cur = bone_name
    for depth in range(8):
        if not cur or cur in visited or cur not in armature.pose.bones:
            break
        visited.add(cur)
        if not _has_location_blocker(armature, cur, ignore_constraints=ignore_constraints):
            if not any(_is_ancestor(armature, cur, eff) for eff in forbid_ancestors_of):
                moves_legs = all(_is_ancestor_or_self(armature, cur, u) for u in leg_uppers) if leg_uppers else True
                moves_trunk = (
                    _is_ancestor_or_self(armature, cur, trunk_bone)
                    if trunk_bone and trunk_bone in armature.data.bones
                    else True
                )
                visible_ctrl = not _is_mech_or_hidden(armature, cur)
                candidates.append((moves_legs, moves_trunk, visible_ctrl, -depth, cur))
        pb = armature.pose.bones[cur]
        followed = None
        for con in pb.constraints:
            if con in ignore_constraints or con.mute or con.influence <= 0.5:
                continue
            if con.type in ("COPY_TRANSFORMS", "COPY_LOCATION") and con.target == armature and con.subtarget:
                followed = con.subtarget
                break
        if followed and followed not in visited:
            cur = followed
            continue
        parent = armature.data.bones[cur].parent
        cur = parent.name if parent is not None else None
    if not candidates:
        return None
    candidates.sort(reverse=True)
    return candidates[0][4]


def _resolve_foot_effector(armature, raw_subtarget, hips_bone):
    """Resolve the visible artist-writable IK foot control owning an IK constraint subtarget."""
    candidates = []
    cur = raw_subtarget
    visited = set()
    for depth in range(6):
        if not cur or cur in visited or cur not in armature.pose.bones:
            break
        visited.add(cur)
        if not _has_location_blocker(armature, cur) and not _is_ancestor(armature, cur, hips_bone):
            candidates.append((not _is_mech_or_hidden(armature, cur), -depth, cur))
        parent = armature.data.bones[cur].parent
        cur = parent.name if parent is not None else None
    if candidates:
        candidates.sort(reverse=True)
        return candidates[0][2]
    return raw_subtarget if raw_subtarget in armature.pose.bones else None


def _anatomical_foot_child(armature, lower_name, role_foot=None):
    """Find the anatomical foot bone attached at ``lower_name``'s tail (never the sole-pivoted IK controller)."""
    db = armature.data.bones
    if role_foot and role_foot in db and _is_ancestor(armature, lower_name, role_foot):
        return role_foot
    low_db = db[lower_name]
    best = None
    best_dist = 1e9
    for ch in low_db.children:
        d = (ch.head_local - low_db.tail_local).length
        if d < best_dist:
            best_dist, best = d, ch.name
    if best is not None and best_dist <= max(0.25 * low_db.length, 0.05):
        return best
    return None


def _resolve_chain_from_foot(armature, foot_name, role_foot=None):
    """Infer ``(upper, lower, end, end_is_lower_tail)`` from an explicit foot bone or foot IK effector."""
    if foot_name not in armature.pose.bones:
        return None
    for limb in ik_controls.limbs(armature):
        if limb["effector"] == foot_name or limb["end"] == foot_name:
            return limb["upper"], limb["lower"], limb["end"], False
    for pb in armature.pose.bones:
        for con in pb.constraints:
            if con.type == "IK" and not con.mute and con.influence > 0.5 and con.target == armature:
                sub = con.subtarget
                if sub == foot_name or (sub in armature.data.bones and _is_ancestor(armature, foot_name, sub)):
                    lower = pb.name if con.use_tail else (pb.parent.name if pb.parent else None)
                    if lower and armature.data.bones[lower].parent:
                        upper = armature.data.bones[lower].parent.name
                        if con.use_tail:
                            anat = _anatomical_foot_child(armature, lower, role_foot=role_foot)
                            return (upper, lower, anat, False) if anat is not None else (upper, lower, lower, True)
                        return upper, lower, pb.name, False
    db_end = armature.data.bones[foot_name]
    if db_end.parent is not None and db_end.parent.parent is not None:
        return db_end.parent.parent.name, db_end.parent.name, foot_name, False
    return None


def _resolve_leg_rig(
    armature, legs_scope="BOTH", pelvis_bone="", left_foot_bone="", right_foot_bone="", solve_mode="AUTO",
    limb_scope="LEGS",
):
    """Resolve pelvis control, leg/arm chains (marking selected), rig mode, Soft-IK metadata, and forward hint."""
    roles = {}
    forward_world = Vector((0.0, -1.0, 0.0))
    try:
        roles, mapping, _facts = role_map(armature)
        if getattr(mapping, "forward", None) is not None:
            forward_world = Vector(mapping.forward).normalized()
    except (FactsError, ValueError):
        roles = {}

    l_scope = str(limb_scope or "LEGS").upper()
    if l_scope not in ("LEGS", "ARMS", "ALL"):
        raise ValueError(f"Unsupported limb_scope {limb_scope!r}; expected 'LEGS', 'ARMS', or 'ALL'")

    selected_sides = set(_SIDES if legs_scope == "BOTH" else (("Left",) if legs_scope == "LEFT" else ("Right",)))
    explicit_feet = {"Left": str(left_foot_bone or "").strip(), "Right": str(right_foot_bone or "").strip()}
    angelo_limbs = ik_controls.limbs(armature)
    angelo_by_end = {limb["end"]: limb for limb in angelo_limbs}
    angelo_by_eff = {limb["effector"]: limb for limb in angelo_limbs}
    own_ik = set(ik_controls.own_constraints(armature, tips=True))
    db = armature.data.bones

    trunk_bone = roles.get("Spine") or roles.get("Chest") or roles.get("UpperChest")
    if not trunk_bone and "上半身" in db:
        trunk_bone = "上半身"

    limb_specs = []
    seen_lowers = {}
    target_kinds = (("LEG",) if l_scope == "LEGS" else (("ARM",) if l_scope == "ARMS" else ("LEG", "ARM")))

    for kind in target_kinds:
        role_triplet = ("UpperLeg", "LowerLeg", "Foot") if kind == "LEG" else ("UpperArm", "LowerArm", "Hand")
        for side in _SIDES:
            is_selected = side in selected_sides
            key = side if kind == "LEG" else f"{side}Arm"
            exp = explicit_feet[side] if kind == "LEG" else ""
            if exp:
                if exp not in armature.pose.bones:
                    raise ValueError(f"{side} foot bone {exp!r} not found on armature {armature.name!r}")
                chain = _resolve_chain_from_foot(armature, exp, role_foot=roles.get(side + "Foot"))
                if chain is None:
                    raise ValueError(f"Could not resolve a 2-bone leg chain from {exp!r} on {armature.name!r}")
                upper, lower, end, end_is_lower_tail = chain
            else:
                upper = roles.get(side + role_triplet[0])
                lower = roles.get(side + role_triplet[1])
                end = roles.get(side + role_triplet[2])
                end_is_lower_tail = False
                if not (upper and lower and end):
                    continue

            if lower in seen_lowers:
                if kind == "LEG":
                    raise ValueError(
                        f"Left and Right leg chains resolve to the same shin bone {lower!r}; "
                        "provide distinct left_foot_bone and right_foot_bone"
                    )
                continue
            seen_lowers[lower] = key

            angelo_limb = (angelo_by_eff.get(exp) if exp else None) or angelo_by_end.get(end)
            if angelo_limb is not None and angelo_limb["effector"] in armature.pose.bones:
                sw_cons = ik_controls.switches(armature, angelo_limb)
                infl = max((float(c.influence) for c in sw_cons if not c.mute), default=0.0)
                soft_info = ik_soft.resolve_soft_ik(armature, angelo_limb)
                ik_owner, ik_con = _trace_ik_constraint(armature, angelo_limb["lower"])
                # Always resolve FK writability too so mid-clip IK<->FK auto-segmentation can write FK spans.
                # Exclude Angelo's own IK follow constraints so tracing never walks into MCH/effector bones!
                u_fk = _trace_fk_writable_bone(armature, angelo_limb["upper"], ignore_constraints=own_ik)
                l_fk = _trace_fk_writable_bone(armature, angelo_limb["lower"], ignore_constraints=own_ik)
                e_fk = _trace_fk_writable_bone(armature, angelo_limb["end"], ignore_constraints=own_ik)
                # On Angelo IK rigs, deform bones follow MCH via Angelo IK Follow (in own_ik);
                # when switch influence == 0 they are directly writable unless rotation-locked or blocked by non-Angelo constraints.
                pb_u, pb_l, pb_e = armature.pose.bones[angelo_limb["upper"]], armature.pose.bones[angelo_limb["lower"]], armature.pose.bones[angelo_limb["end"]]
                fk_direct_ok = not (
                    any(pb_u.lock_rotation) or any(pb_l.lock_rotation) or any(pb_e.lock_rotation)
                    or _has_active_constraint(pb_u, ignore_constraints=own_ik)
                    or _has_active_constraint(pb_l, ignore_constraints=own_ik)
                    or _has_active_constraint(pb_e, ignore_constraints=own_ik)
                )
                fk_delegated_ok = bool(u_fk and l_fk and e_fk) and (
                    u_fk != angelo_limb["upper"] or l_fk != angelo_limb["lower"] or e_fk != angelo_limb["end"]
                )
                limb_specs.append({
                    "side": key, "anatomical_side": side, "kind": kind, "selected": is_selected,
                    "upper": angelo_limb["upper"], "lower": angelo_limb["lower"], "end": angelo_limb["end"],
                    "fk_upper": angelo_limb["upper"] if fk_direct_ok else (u_fk if fk_delegated_ok else angelo_limb["upper"]),
                    "fk_lower": angelo_limb["lower"] if fk_direct_ok else (l_fk if fk_delegated_ok else angelo_limb["lower"]),
                    "fk_end": angelo_limb["end"] if fk_direct_ok else (e_fk if fk_delegated_ok else angelo_limb["end"]),
                    "end_is_lower_tail": False,
                    "effector": angelo_limb["effector"],
                    "pole": angelo_limb.get("pole"),
                    "ik_owner": ik_owner,
                    "ik_con_name": ik_con.name if ik_con is not None else None,
                    # Raw controller reach MUST always read the artist's effector (never SoftTarget!).
                    "ik_subtarget": angelo_limb["effector"],
                    "soft_target": soft_info["target"] if soft_info is not None else None,
                    "soft_ik": soft_info,
                    "ik_head_tail": float(getattr(ik_con, "head_tail", 0.0)) if (ik_con is not None and soft_info is None) else 0.0,
                    "angelo_limb": angelo_limb,
                    "fk_constrained": not (fk_direct_ok or fk_delegated_ok),
                    "mode": "ANGELO_IK" if infl > 0.5 else "FK",
                })
                continue

            ik_owner, ik_con = _trace_ik_constraint(armature, lower, include_inactive=True)
            if ik_con is None and not end_is_lower_tail:
                ik_owner, ik_con = _trace_ik_constraint(armature, end, include_inactive=True)
            if ik_con is not None and ik_con not in own_ik:
                hips_ref = pelvis_bone.strip() or roles.get("Hips", "")
                eff = exp if exp else _resolve_foot_effector(armature, ik_con.subtarget, hips_ref)
                if eff and _has_location_blocker(armature, eff):
                    eff = _resolve_foot_effector(armature, eff, hips_ref)
                u_ctrl = _trace_fk_writable_bone(armature, upper)
                l_ctrl = _trace_fk_writable_bone(armature, lower)
                e_ctrl = None if end_is_lower_tail else _trace_fk_writable_bone(armature, end)
                fk_has_ctrls = (u_ctrl is not None and l_ctrl is not None and (end_is_lower_tail or e_ctrl is not None))
                # Preserve delegated FK control bones on switchable external IK rigs instead of substituting deform bones.
                fk_u = u_ctrl if fk_has_ctrls else upper
                fk_l = l_ctrl if fk_has_ctrls else lower
                fk_e = (e_ctrl if (fk_has_ctrls and e_ctrl) else end)
                fk_blocked = not fk_has_ctrls
                if not fk_blocked:
                    for fk_bn in (fk_u, fk_l) + (() if end_is_lower_tail else (fk_e,)):
                        pb_fk = armature.pose.bones[fk_bn]
                        if any(pb_fk.lock_rotation) or _has_active_constraint(pb_fk, ignore_constraints=(ik_con,)):
                            fk_blocked = True
                            break
                limb_specs.append({
                    "side": key, "anatomical_side": side, "kind": kind, "selected": is_selected,
                    "upper": upper, "lower": lower, "end": end,
                    "fk_upper": fk_u, "fk_lower": fk_l, "fk_end": fk_e,
                    "end_is_lower_tail": end_is_lower_tail,
                    "effector": eff,
                    "pole": ik_con.pole_subtarget if (ik_con.pole_target == armature and ik_con.pole_subtarget) else None,
                    "ik_owner": ik_owner, "ik_con_name": ik_con.name, "ik_subtarget": ik_con.subtarget,
                    "soft_target": None, "soft_ik": None,
                    "ik_head_tail": float(getattr(ik_con, "head_tail", 0.0)),
                    "angelo_limb": None,
                    "fk_constrained": fk_blocked,
                    "mode": "EXTERNAL_IK" if float(ik_con.influence) > 0.5 else "FK",
                })
                continue

            u_ctrl = _trace_fk_writable_bone(armature, upper)
            l_ctrl = _trace_fk_writable_bone(armature, lower)
            e_ctrl = None if end_is_lower_tail else _trace_fk_writable_bone(armature, end)
            fk_constrained = (u_ctrl is None or l_ctrl is None or (not end_is_lower_tail and e_ctrl is None))
            fk_delegated = (not fk_constrained) and (u_ctrl != upper or l_ctrl != lower or (e_ctrl and e_ctrl != end))
            res_u = u_ctrl if fk_delegated else upper
            res_l = l_ctrl if fk_delegated else lower
            res_e = e_ctrl if (fk_delegated and e_ctrl) else end
            if not fk_constrained:
                for fk_bn in (res_u, res_l) + (() if end_is_lower_tail else (res_e,)):
                    pb_fk = armature.pose.bones[fk_bn]
                    if any(pb_fk.lock_rotation) or _has_active_constraint(pb_fk):
                        fk_constrained = True
                        break
            limb_specs.append({
                "side": key, "anatomical_side": side, "kind": kind, "selected": is_selected,
                "upper": res_u, "lower": res_l, "end": res_e,
                "fk_upper": res_u, "fk_lower": res_l, "fk_end": res_e,
                "deform_upper": upper, "deform_lower": lower, "deform_end": end,
                "end_is_lower_tail": end_is_lower_tail, "effector": None, "pole": None,
                "ik_owner": None, "ik_con_name": None, "ik_subtarget": None, "soft_target": None, "soft_ik": None,
                "ik_head_tail": 0.0,
                "angelo_limb": None, "fk_constrained": fk_constrained, "mode": "FK",
            })

    selected_limbs = [lb for lb in limb_specs if lb["selected"]]
    if not selected_limbs:
        sample_bones = [b.name for b in list(armature.data.bones)[:10]]
        kind_label = "arm" if l_scope == "ARMS" else ("limb" if l_scope == "ALL" else "leg")
        raise ValueError(
            f"No humanoid {kind_label} chains found on armature {armature.name!r} "
            f"(bones include: {', '.join(sample_bones)}); "
            "provide pelvis_bone and left_foot_bone/right_foot_bone for custom rigs"
        )

    modes = {lb["mode"] for lb in selected_limbs}
    if modes == {"ANGELO_IK"}:
        rig_mode = "ANGELO_IK"
    elif "EXTERNAL_IK" in modes and "FK" not in modes:
        rig_mode = "EXTERNAL_IK"
    elif modes == {"FK"}:
        rig_mode = "FK"
    else:
        rig_mode = "MIXED"

    leg_only_specs = [lb for lb in limb_specs if lb["kind"] == "LEG"]
    selected_leg_only = [lb for lb in selected_limbs if lb["kind"] == "LEG"]
    needs_pelvis = bool(selected_leg_only) and (
        solve_mode != "SOFT_IK_EFFECTOR" or any(lb["mode"] == "FK" for lb in selected_leg_only)
    )
    eff_names = [lb["effector"] for lb in leg_only_specs if lb.get("effector")]
    leg_uppers = [lb["upper"] for lb in leg_only_specs]
    pelvis_override = str(pelvis_bone or "").strip()
    pelvis_ctrl = None

    if pelvis_override:
        if pelvis_override not in armature.pose.bones:
            raise ValueError(f"Pelvis bone {pelvis_override!r} not found on armature {armature.name!r}")
        if needs_pelvis:
            blocker = _location_blocker_reason(armature, pelvis_override, ignore_constraints=own_ik)
            if blocker:
                raise RefusalError(f"Explicit pelvis_bone cannot be translated: {blocker}", code="VALIDATION")
            bad_eff = next((e for e in eff_names if _is_ancestor(armature, pelvis_override, e)), None)
            if bad_eff is not None:
                raise RefusalError(
                    f"Explicit pelvis_bone {pelvis_override!r} is an ancestor of IK foot effector {bad_eff!r} "
                    "and would drag planted feet with the hips",
                    code="VALIDATION",
                )
        pelvis_ctrl = pelvis_override
    elif leg_only_specs:
        hips_candidate = roles.get("Hips")
        if not hips_candidate:
            parent_of_upper = db[selected_leg_only[0]["upper"]].parent if selected_leg_only else None
            hips_candidate = parent_of_upper.name if parent_of_upper is not None else None
        if hips_candidate:
            pelvis_ctrl = _resolve_writable_pelvis(
                armature, hips_candidate, leg_uppers=leg_uppers, trunk_bone=trunk_bone,
                forbid_ancestors_of=eff_names, ignore_constraints=own_ik,
            )
            if pelvis_ctrl is None and rig_mode == "FK" and not _has_location_blocker(armature, hips_candidate, ignore_constraints=own_ik):
                pelvis_ctrl = hips_candidate
        if needs_pelvis and pelvis_ctrl is None:
            reason = _location_blocker_reason(armature, hips_candidate, ignore_constraints=own_ik) if hips_candidate else "no pelvis/hips bone identified"
            raise RefusalError(
                f"Could not find a writable pelvis control bone on {armature.name!r} ({reason}); specify pelvis_bone explicitly",
                code="VALIDATION",
            )

    return {
        "rig_mode": rig_mode,
        "limb_scope": l_scope,
        "pelvis_ctrl": pelvis_ctrl,
        "hips_role": roles.get("Hips", pelvis_ctrl or ""),
        "legs": limb_specs,
        "selected_legs": selected_limbs,
        "forward_world": forward_world,
    }


def _legs_resolved_summary(rig_info):
    return {
        leg["side"]: {
            "kind": leg.get("kind", "LEG"),
            "upper": leg["upper"], "lower": leg["lower"], "end": leg["end"],
            "effector": leg.get("effector"), "pole": leg.get("pole"),
            "mode": leg["mode"], "selected": bool(leg["selected"]),
            "live_soft_ik": bool(leg.get("soft_ik") is not None and leg["soft_ik"].get("strength", 0.0) > 1e-4),
        }
        for leg in rig_info["legs"]
    }
