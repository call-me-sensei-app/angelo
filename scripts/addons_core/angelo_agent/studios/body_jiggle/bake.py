# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native Blender 5.3 F-curve baker for Mesh mode (Empty Action) & Bone mode (Action OFFSET layer + leaf bones)."""

import math
import numpy as np

try:
    import bpy
    from mathutils import Euler, Matrix, Quaternion, Vector
except ImportError:  # Host unit tests outside Blender.
    bpy = None
    Euler = Matrix = Quaternion = Vector = None

from ... import anim_layers
from ...refusal_codes import RefusalError
from .solver import reduce_keyframes
from .spec import (
    JIGGLE_LAYER_NAME,
    JIGGLE_MESH_ACTION_SUFFIX,
    REGION_KEYS,
    REGION_SPECS,
    _MAX_BAKE_KEYS,
)


def _anchor_rest_matrix_bl(region):
    ax_x = region["axis_x_world"]
    ax_y = region["axis_y_world"]
    ax_z = region["axis_z_world"]
    base = region["base_world"]
    return Matrix((
        (float(ax_x[0]), float(ax_y[0]), float(ax_z[0]), float(base[0])),
        (float(ax_x[1]), float(ax_y[1]), float(ax_z[1]), float(base[1])),
        (float(ax_x[2]), float(ax_y[2]), float(ax_z[2]), float(base[2])),
        (0.0, 0.0, 0.0, 1.0),
    ))


def _write_curve_keys(bag, data_path, array_index, frames, values, *, group_name="", cut_set=(), tol=1e-4):
    """Replace or create one F-curve in ``bag`` with thinned keyframes and CONSTANT handles at cuts."""
    existing = next((c for c in bag.fcurves if c.data_path == data_path and c.array_index == array_index), None)
    if existing is not None:
        bag.fcurves.remove(existing)
    kept, is_const = reduce_keyframes(frames, values, tol=tol, cut_indices=cut_set)
    if not kept:
        return 0
    if is_const and len(frames) > 0:
        # Write single keyframe at start so neutral/constant channels don't burn key budget
        kept = [0]
    fc = bag.fcurves.new(data_path=data_path, index=int(array_index), group_name=group_name or "")
    kps = fc.keyframe_points
    kps.add(len(kept))
    # Only the pre-cut key holds CONSTANT so it never blends across the cut; the post-cut key interpolates LINEARly.
    pre_cut_frames = {int(frames[c - 1]) for c in cut_set if 1 <= int(c) < len(frames)}
    for k_idx, sample_i in enumerate(kept):
        fr = float(frames[sample_i])
        val = float(values[sample_i])
        kp = kps[k_idx]
        kp.co = (fr, val)
        if int(frames[sample_i]) in pre_cut_frames:
            kp.interpolation = "CONSTANT"
        else:
            kp.interpolation = "LINEAR"
    fc.update()
    return len(kept)


def _adaptive_tol(n_regions, n_frames):
    """Choose keyframe reduction tolerance so total baked keys stay cleanly below _MAX_BAKE_KEYS."""
    raw_est = max(1, n_regions) * 10 * max(1, n_frames)
    if raw_est <= _MAX_BAKE_KEYS:
        return 1e-4
    ratio = raw_est / float(_MAX_BAKE_KEYS)
    return min(2e-3, 1e-4 * (ratio ** 1.25))


def _estimate_total_keys(curves_spec, frames, tol):
    total = 0
    for _dp, _ax, vals, cuts, mult in curves_spec:
        kept, is_const = reduce_keyframes(frames, vals, tol=tol * mult, cut_indices=cuts)
        total += 1 if (is_const and len(frames) > 0) else len(kept)
    return total


def _fit_tol_to_key_cap(curves_spec, frames, init_tol):
    """Escalate tolerance if needed so total baked keys respect _MAX_BAKE_KEYS."""
    tol = float(init_tol)
    for _ in range(6):
        if _estimate_total_keys(curves_spec, frames, tol) <= _MAX_BAKE_KEYS:
            break
        tol = min(0.05, tol * 2.0)
    return tol


def bake_mesh_mode_curves(arm_obj, proxies, solved_by_region, frames, *, setup_uid=""):
    """Key ``J`` Empties into a dedicated UID-tagged slotted Action (no layers needed)."""
    tag = str(setup_uid or "").strip()[:8]
    if tag:
        act_name = f"{arm_obj.name[:24]}_{tag}{JIGGLE_MESH_ACTION_SUFFIX}"[:63]
    else:
        act_name = f"{arm_obj.name[:32]}{JIGGLE_MESH_ACTION_SUFFIX}"[:63]
    act = bpy.data.actions.get(act_name)
    if act is None:
        act = bpy.data.actions.new(act_name)
    base_layer = anim_layers.ensure_base(act)

    per_region_curves = []
    all_specs = []
    for rkey, pair in proxies.items():
        sol = solved_by_region.get(rkey)
        if sol is None:
            continue
        emp_j = pair["jiggle"]
        locs = sol["loc"]
        quats = sol["quat_wxyz"]
        scales = sol["scale"]
        cuts = sol.get("cuts") or ()
        q_arr = np.array(quats, dtype=np.float64, copy=True)
        for i in range(1, len(q_arr)):
            if float(np.dot(q_arr[i - 1], q_arr[i])) < 0.0:
                q_arr[i] *= -1.0
        specs = []
        for ax in range(3):
            specs.append(("location", ax, locs[:, ax], cuts, 1.0))
        for ax in range(4):
            specs.append(("rotation_quaternion", ax, q_arr[:, ax], cuts, 0.5))
        for ax in range(3):
            specs.append(("scale", ax, scales[:, ax], cuts, 0.5))
        per_region_curves.append((emp_j, specs))
        all_specs.extend(specs)

    tol = _fit_tol_to_key_cap(all_specs, frames, _adaptive_tol(len(solved_by_region), len(frames)))
    total_keys = 0
    for emp_j, specs in per_region_curves:
        emp_j.rotation_mode = "QUATERNION"
        ad = emp_j.animation_data or emp_j.animation_data_create()
        ad.action = act
        slot = next((s for s in act.slots if s.name_display == emp_j.name and s.target_id_type == "OBJECT"), None)
        if slot is None:
            slot = act.slots.new("OBJECT", emp_j.name)
        ad.action_slot = slot
        bag = anim_layers.channelbag(act, base_layer, slot, ensure=True)
        for dp, ax, vals, cuts, mult in specs:
            total_keys += _write_curve_keys(bag, dp, ax, frames, vals, group_name=emp_j.name, cut_set=cuts, tol=tol * mult)

    return {"action": act.name, "keys_written": total_keys, "tolerance": tol}


def preflight_bone_mode(arm_obj, regions, existing_injected=()):
    """Run every Bone-mode refusal check BEFORE any bone injection, weight edit, or Action creation."""
    if arm_obj is None or arm_obj.type != "ARMATURE":
        raise RefusalError("Bone mode requires a valid armature.", code="VALIDATION", details={"reason": "NOT_FOUND"})
    if arm_obj.library is not None or arm_obj.data.library is not None:
        raise RefusalError(
            f"Armature '{arm_obj.name}' is linked from a read-only library; use mode='MESH' instead of 'BONE'.",
            code="READ_ONLY",
            details={"reason": "ARMATURE_LINKED"},
        )
    if arm_obj.data.users > 1:
        raise RefusalError(
            f"Armature data '{arm_obj.data.name}' is shared by {arm_obj.data.users} objects; "
            "make it single-user or use mode='MESH'.",
            code="VALIDATION",
            details={"reason": "SHARED_ARMATURE"},
        )
    ad = getattr(arm_obj, "animation_data", None)
    if ad is not None:
        if getattr(ad, "use_tweak_mode", False):
            raise RefusalError(
                f"Armature '{arm_obj.name}' is in NLA Tweak Mode; exit Tweak Mode before baking jiggle.",
                code="CHECK_FAILED",
                details={"reason": "TWEAK_MODE"},
            )
        if ad.action is not None and ad.action.library is not None:
            raise RefusalError(
                f"Action '{ad.action.name}' is linked from a read-only library; use mode='MESH' or make Action local.",
                code="READ_ONLY",
                details={"reason": "ACTION_LINKED"},
            )
    injected_set = set(existing_injected or ())
    for rkey in REGION_KEYS:
        reg = (regions or {}).get(rkey)
        if not reg or not reg.get("enabled", False):
            continue
        ex_b = reg.get("existing_bone")
        if ex_b and ex_b in arm_obj.pose.bones and ex_b not in injected_set:
            if arm_obj.pose.bones[ex_b].rotation_mode == "AXIS_ANGLE":
                raise RefusalError(
                    f"Bone '{ex_b}' uses AXIS_ANGLE rotation mode, which Body Jiggle refuses; switch to QUATERNION or XYZ.",
                    code="VALIDATION",
                    details={"reason": "AXIS_ANGLE"},
                )


def _enter_armature_edit_mode(arm_obj):
    """Safely unhide and enter Edit Mode on ``arm_obj``, returning restore token for ``_exit_armature_edit_mode``."""
    vl = bpy.context.view_layer
    prev_active = vl.objects.active
    prev_sel = [o for o in vl.objects if o.select_get()]
    prev_mode = prev_active.mode if prev_active is not None else "OBJECT"
    was_hide_vp = bool(arm_obj.hide_viewport)
    was_hide_get = bool(arm_obj.hide_get())
    if was_hide_vp:
        arm_obj.hide_viewport = False
    if was_hide_get:
        arm_obj.hide_set(False)
    if prev_active is not None and prev_mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    for o in vl.objects:
        o.select_set(o == arm_obj)
    vl.objects.active = arm_obj
    bpy.ops.object.mode_set(mode="EDIT")
    return (vl, prev_active, prev_sel, prev_mode, was_hide_vp, was_hide_get)


def _exit_armature_edit_mode(arm_obj, token):
    vl, prev_active, prev_sel, prev_mode, was_hide_vp, was_hide_get = token
    if arm_obj.mode != "OBJECT":
        try:
            bpy.ops.object.mode_set(mode="OBJECT")
        except RuntimeError:
            pass
    if was_hide_get:
        try:
            arm_obj.hide_set(True)
        except Exception:
            pass
    if was_hide_vp:
        try:
            arm_obj.hide_viewport = True
        except Exception:
            pass
    for o in vl.objects:
        try:
            o.select_set(o in prev_sel)
        except Exception:
            pass
    if prev_active is not None and prev_active.name in vl.objects:
        vl.objects.active = prev_active
        if prev_mode != "OBJECT":
            try:
                bpy.ops.object.mode_set(mode=prev_mode)
            except RuntimeError:
                pass


def inject_or_resolve_jiggle_bones(scene, arm_obj, regions, existing_injected=(), *, update_injected_positions=False):
    """Resolve existing breast/glute bones or inject/reposition unconnected deforming leaf bones in Edit Mode.

    Returns ``(region_to_bone, all_injected_names, newly_created_names, bone_info)``.
    """
    preflight_bone_mode(arm_obj, regions, existing_injected=existing_injected)

    arm_mw = arm_obj.matrix_world.copy()
    arm_inv = arm_mw.inverted()
    region_to_bone = {}
    need_edit = []
    newly_created = []
    injected_set = set(existing_injected or ())

    for rkey in REGION_KEYS:
        reg = regions.get(rkey)
        if not reg or not reg.get("enabled", False):
            continue
        ex_b = reg.get("existing_bone")
        default_b = REGION_SPECS[rkey]["bone_name"]
        if ex_b and ex_b in arm_obj.data.bones:
            region_to_bone[rkey] = ex_b
        elif default_b in arm_obj.data.bones:
            region_to_bone[rkey] = default_b
            injected_set.add(default_b)
            if update_injected_positions:
                need_edit.append((rkey, default_b, reg, False))
        else:
            region_to_bone[rkey] = default_b
            need_edit.append((rkey, default_b, reg, True))

    if need_edit:
        tok = _enter_armature_edit_mode(arm_obj)
        try:
            ebones = arm_obj.data.edit_bones
            for rkey, bname, reg, is_new in need_edit:
                eb = ebones.new(bname) if is_new else ebones.get(bname)
                if eb is None:
                    continue
                head_local = arm_inv @ Vector(reg["base_world"])
                tail_local = arm_inv @ Vector(reg["apex_world"])
                if (tail_local - head_local).length < 1e-4:
                    tail_local = head_local + Vector((0.0, -0.05 if "BREAST" in rkey else 0.05, 0.0))
                eb.head = head_local
                eb.tail = tail_local
                z_local = (arm_inv.to_3x3() @ Vector(reg["axis_z_world"])).normalized()
                eb.align_roll(z_local)
                eb.use_deform = True
                eb.use_connect = False
                anc_name = reg.get("anchor_bone") or ""
                if anc_name and anc_name in ebones:
                    eb.parent = ebones[anc_name]
                injected_set.add(bname)
                if is_new:
                    newly_created.append(bname)
        finally:
            _exit_armature_edit_mode(arm_obj, tok)

    bone_info = {}
    for rkey, bname in region_to_bone.items():
        reg = regions[rkey]
        b = arm_obj.data.bones[bname]
        pb = arm_obj.pose.bones[bname]
        reused = bname not in injected_set
        if not reused:
            pb.rotation_mode = "QUATERNION"
        if pb.rotation_mode == "AXIS_ANGLE":
            raise RefusalError(
                f"Bone '{bname}' uses AXIS_ANGLE rotation mode, which Body Jiggle refuses; switch to QUATERNION or XYZ.",
                code="VALIDATION",
                details={"reason": "AXIS_ANGLE"},
            )
        b_world_3 = (arm_mw @ b.matrix_local).to_3x3().normalized()
        a_world_3 = _anchor_rest_matrix_bl(reg).to_3x3().normalized()
        rel_3 = b_world_3.inverted() @ a_world_3
        aligned = all(max(abs(rel_3[r][c]) for r in range(3)) > 0.92 for c in range(3))
        bone_info[rkey] = {
            "bone_name": bname,
            "anchor_bone": b.parent.name if b.parent else (reg.get("anchor_bone") or ""),
            "reused": reused,
            "connected": bool(b.use_connect),
            "axes_aligned": bool(aligned),
            "rotation_mode": str(pb.rotation_mode),
        }

    return region_to_bone, sorted(injected_set), newly_created, bone_info


def _transform_trs_to_bone_space(arm_obj, bone_name, region, locs, quats, scales, *, allow_scale=True):
    """Map anchor-frame TRS into ``bone_name`` local pose-bone space: M_b = B_rest^-1 A_rest M_a A_rest^-1 B_rest."""
    b = arm_obj.data.bones[bone_name]
    b_rest = arm_obj.matrix_world @ b.matrix_local
    a_rest = _anchor_rest_matrix_bl(region)
    C = b_rest.inverted() @ a_rest
    C_inv = C.inverted()

    # Fast path when frames are virtually identical (all newly injected leaf bones!)
    diff = sum(abs(C[r][c] - (1.0 if r == c else 0.0)) for r in range(4) for c in range(4))
    if diff < 1e-4:
        return locs, quats, (scales if allow_scale else np.ones_like(scales))

    n = len(locs)
    out_loc = np.zeros((n, 3), dtype=np.float64)
    out_quat = np.zeros((n, 4), dtype=np.float64)
    out_scale = np.ones((n, 3), dtype=np.float64)
    for i in range(n):
        m_loc = Matrix.Translation(Vector(locs[i]))
        m_rot = Quaternion((float(quats[i, 0]), float(quats[i, 1]), float(quats[i, 2]), float(quats[i, 3]))).to_matrix().to_4x4()
        if allow_scale:
            m_sc = Matrix.Diagonal((float(scales[i, 0]), float(scales[i, 1]), float(scales[i, 2]), 1.0))
        else:
            m_sc = Matrix.Identity(4)
        m_a = m_loc @ m_rot @ m_sc
        m_b = C @ m_a @ C_inv
        t, q, s = m_b.decompose()
        out_loc[i] = (t.x, t.y, t.z)
        out_quat[i] = (q.w, q.x, q.y, q.z)
        out_scale[i] = (s.x, s.y, s.z) if allow_scale else (1.0, 1.0, 1.0)
    return out_loc, out_quat, out_scale


def _clear_bone_curves_from_bag(bag, bone_names):
    """Remove all pose.bones[\"<bname>\"] curves from ``bag`` for disabled regions."""
    if bag is None or not bone_names:
        return
    prefixes = tuple(f'pose.bones["{bn}"].' for bn in bone_names if bn)
    if not prefixes:
        return
    for fc in list(bag.fcurves):
        if fc.data_path.startswith(prefixes):
            bag.fcurves.remove(fc)


def bake_bone_mode_layer(
    scene,
    arm_obj,
    regions,
    bone_info,
    solved_by_region,
    frames,
    *,
    amount=1.0,
    prev_bone_info=None,
    prev_saved_poses=None,
):
    """Write Bone-mode F-curves into an ``OFFSET`` layer ``Angelo_Jiggle`` with Base-layer anchors.

    ``amount`` is already applied in the solver; layer influence stays 1.0 (or 0.0 when amount == 0.0)
    so Mesh and Bone modes stay strictly linear and matched.
    """
    preflight_bone_mode(arm_obj, regions)

    action, slot = anim_layers.ensure_action(arm_obj)
    base_layer = anim_layers.ensure_base(action)
    prev_active = action.layers.active
    orig_frame = scene.frame_current
    orig_subframe = float(getattr(scene, "frame_subframe", 0.0))

    jiggle_layer = next((l for l in action.layers if l.name == JIGGLE_LAYER_NAME), None)
    if jiggle_layer is None:
        jiggle_layer = action.layers.new(JIGGLE_LAYER_NAME)
    jiggle_layer.mix_mode = "OFFSET"
    jiggle_layer.influence = 0.0 if float(amount) <= 0.0 else 1.0
    jiggle_layer.mute = False

    base_bag = anim_layers.channelbag(action, base_layer, slot, ensure=True)
    jig_bag = anim_layers.channelbag(action, jiggle_layer, slot, ensure=True)

    # Clear stale jiggle F-curves for any previously-active region that is now disabled!
    active_bnames = {bone_info[rk]["bone_name"] for rk in solved_by_region if rk in bone_info}
    stale_bnames = set()
    for rk, prev_info in (prev_bone_info or {}).items():
        bn = prev_info.get("bone_name")
        if bn and bn not in active_bnames:
            stale_bnames.add(bn)
    for rk in REGION_KEYS:
        if rk not in solved_by_region:
            stale_bnames.add(REGION_SPECS[rk]["bone_name"])
    _clear_bone_curves_from_bag(jig_bag, stale_bnames)
    for bn in stale_bnames:
        if bn in arm_obj.pose.bones:
            pb = arm_obj.pose.bones[bn]
            saved_p = (prev_saved_poses or {}).get(bn)
            if saved_p:
                pb.location = tuple(saved_p["loc"])
                pb.rotation_quaternion = tuple(saved_p["quat"])
                pb.rotation_euler = tuple(saved_p["euler"])
                pb.scale = tuple(saved_p["scale"])
            else:
                pb.location = (0.0, 0.0, 0.0)
                pb.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
                pb.rotation_euler = (0.0, 0.0, 0.0)
                pb.scale = (1.0, 1.0, 1.0)

    # Pre-transform all regions and fit tolerance to _MAX_BAKE_KEYS
    region_plans = []
    all_specs = []
    saved_reused_poses = dict(prev_saved_poses or {})
    for rkey, sol in solved_by_region.items():
        info = bone_info.get(rkey)
        if not info:
            continue
        bname = info["bone_name"]
        reg = regions[rkey]
        rot_mode = info["rotation_mode"]
        allow_scale = bool(info["axes_aligned"])
        allow_trans = not bool(info["connected"])

        # Capture unkeyed reused-bone pose once so Base anchor preserves artist pose instead of zeroing it
        if info.get("reused") and bname not in saved_reused_poses and bname in arm_obj.pose.bones:
            pb0 = arm_obj.pose.bones[bname]
            saved_reused_poses[bname] = {
                "loc": [float(x) for x in pb0.location],
                "quat": [float(x) for x in pb0.rotation_quaternion],
                "euler": [float(x) for x in pb0.rotation_euler],
                "scale": [float(x) for x in pb0.scale],
            }

        locs, quats, scales = _transform_trs_to_bone_space(
            arm_obj, bname, reg, sol["loc"], sol["quat_wxyz"], sol["scale"], allow_scale=allow_scale,
        )
        if not allow_trans:
            locs = np.zeros_like(locs)
        cuts = sol.get("cuts") or ()

        specs = []
        dp_loc = f'pose.bones["{bname}"].location'
        dp_scale = f'pose.bones["{bname}"].scale'
        if allow_trans:
            for ax in range(3):
                specs.append((dp_loc, ax, locs[:, ax], cuts, 1.0))
        if rot_mode == "QUATERNION":
            dp_rot = f'pose.bones["{bname}"].rotation_quaternion'
            q_arr = np.array(quats, dtype=np.float64, copy=True)
            for i in range(1, len(q_arr)):
                if float(np.dot(q_arr[i - 1], q_arr[i])) < 0.0:
                    q_arr[i] *= -1.0
            for ax in range(4):
                specs.append((dp_rot, ax, q_arr[:, ax], cuts, 0.5))
        else:
            dp_rot = f'pose.bones["{bname}"].rotation_euler'
            e_arr = np.zeros((len(quats), 3), dtype=np.float64)
            prev_e = None
            for i in range(len(quats)):
                q = Quaternion((float(quats[i, 0]), float(quats[i, 1]), float(quats[i, 2]), float(quats[i, 3])))
                e = q.to_euler(rot_mode)
                if prev_e is not None:
                    e.make_compatible(prev_e)
                prev_e = e.copy()
                e_arr[i] = (e.x, e.y, e.z)
            for ax in range(3):
                specs.append((dp_rot, ax, e_arr[:, ax], cuts, 0.5))
        if allow_scale:
            for ax in range(3):
                specs.append((dp_scale, ax, scales[:, ax], cuts, 0.5))

        region_plans.append((bname, info, allow_trans, allow_scale, rot_mode, specs))
        all_specs.extend(specs)

    tol = _fit_tol_to_key_cap(all_specs, frames, _adaptive_tol(len(solved_by_region), len(frames)))
    total_keys = 0
    base_anchors_added = []

    try:
        f0 = float(frames[0]) if frames else float(scene.frame_start)
        for bname, info, allow_trans, allow_scale, rot_mode, specs in region_plans:
            pose_ref = saved_reused_poses.get(bname) if info.get("reused") else None

            def _ensure_base_anchor(dp, idx_count, fallback_vals):
                for ai in range(idx_count):
                    has_curve = any(c.data_path == dp and c.array_index == ai for c in base_bag.fcurves)
                    if not has_curve:
                        fc = base_bag.fcurves.new(data_path=dp, index=ai, group_name=bname)
                        fc.keyframe_points.insert(f0, float(fallback_vals[ai]))
                        base_anchors_added.append((dp, ai))

            if allow_trans:
                _ensure_base_anchor(f'pose.bones["{bname}"].location', 3, pose_ref["loc"] if pose_ref else (0.0, 0.0, 0.0))
            if rot_mode == "QUATERNION":
                _ensure_base_anchor(f'pose.bones["{bname}"].rotation_quaternion', 4, pose_ref["quat"] if pose_ref else (1.0, 0.0, 0.0, 0.0))
            else:
                _ensure_base_anchor(f'pose.bones["{bname}"].rotation_euler', 3, pose_ref["euler"] if pose_ref else (0.0, 0.0, 0.0))
            if allow_scale:
                _ensure_base_anchor(f'pose.bones["{bname}"].scale', 3, pose_ref["scale"] if pose_ref else (1.0, 1.0, 1.0))

            for dp, ax, vals, cuts, mult in specs:
                total_keys += _write_curve_keys(jig_bag, dp, ax, frames, vals, group_name=bname, cut_set=cuts, tol=tol * mult)
    finally:
        if prev_active is not None:
            try:
                action.layers.active = prev_active
            except Exception:
                pass
        scene.frame_set(orig_frame, subframe=orig_subframe)

    return {
        "action": action.name,
        "slot": getattr(slot, "identifier", "") or "",
        "layer": jiggle_layer.name,
        "keys_written": total_keys,
        "base_anchors_added": base_anchors_added,
        "saved_reused_poses": saved_reused_poses,
        "tolerance": tol,
    }


def remove_bone_mode_artifacts(arm_obj, state, *, delete_injected_bones=True):
    """Remove this rig's slot curves from Angelo_Jiggle layer (multi-slot safe), Base anchors & injected bones."""
    if arm_obj is None or arm_obj.type != "ARMATURE":
        return
    st = state or {}
    ad = getattr(arm_obj, "animation_data", None)

    # Prefer the exact Action & slot recorded in state; fall back to current animation_data.
    act = None
    if st.get("bone_action"):
        act = bpy.data.actions.get(st["bone_action"])
    if act is None and ad is not None:
        act = getattr(ad, "action", None)

    slot = None
    if act is not None:
        slot_id = st.get("bone_slot") or ""
        if slot_id:
            slot = next((s for s in act.slots if getattr(s, "identifier", "") == slot_id), None)
        if slot is None and ad is not None and ad.action == act:
            slot = getattr(ad, "action_slot", None)

    if act is not None and act.library is None:
        j_lay = next((l for l in act.layers if l.name == JIGGLE_LAYER_NAME), None)
        if j_lay is not None:
            if slot is not None and len(j_lay.strips) > 0:
                # Only remove this slot's channelbag so other characters sharing a multi-slot Action stay intact!
                j_bag = anim_layers.channelbag(act, j_lay, slot, ensure=False)
                if j_bag is not None:
                    for fc in list(j_bag.fcurves):
                        j_bag.fcurves.remove(fc)
                other_has_curves = any(
                    len(anim_layers.channelbag(act, j_lay, s, ensure=False).fcurves) > 0
                    for s in act.slots
                    if s != slot and anim_layers.channelbag(act, j_lay, s, ensure=False) is not None
                )
                if not other_has_curves:
                    act.layers.remove(j_lay)
            else:
                act.layers.remove(j_lay)
        # Clean up any Base anchor curves we inserted on this slot
        added_anchors = st.get("base_anchors_added") or ()
        if added_anchors and len(act.layers) > 0 and slot is not None:
            base_bag = anim_layers.channelbag(act, act.layers[0], slot, ensure=False)
            if base_bag is not None:
                anchor_set = {(dp, int(ai)) for dp, ai in added_anchors}
                for fc in list(base_bag.fcurves):
                    if (fc.data_path, fc.array_index) in anchor_set:
                        base_bag.fcurves.remove(fc)

    # Restore unkeyed poses on reused bones (or reset injected bones to identity)
    saved_poses = st.get("saved_reused_poses") or {}
    for rkey, info in (st.get("bone_info") or {}).items():
        bname = info.get("bone_name")
        if bname and bname in arm_obj.pose.bones:
            pb = arm_obj.pose.bones[bname]
            sp = saved_poses.get(bname)
            if sp:
                pb.location = tuple(sp["loc"])
                pb.rotation_quaternion = tuple(sp["quat"])
                pb.rotation_euler = tuple(sp["euler"])
                pb.scale = tuple(sp["scale"])
            else:
                pb.location = (0.0, 0.0, 0.0)
                pb.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
                pb.rotation_euler = (0.0, 0.0, 0.0)
                pb.scale = (1.0, 1.0, 1.0)

    # Remove injected leaf bones (unless caller kept them because a weight backup was unresolved)
    if delete_injected_bones:
        injected = [b for b in (st.get("injected_bones") or ()) if b in arm_obj.data.bones]
        if injected and arm_obj.library is None and arm_obj.data.library is None:
            tok = _enter_armature_edit_mode(arm_obj)
            try:
                ebones = arm_obj.data.edit_bones
                for bname in injected:
                    eb = ebones.get(bname)
                    if eb is not None:
                        ebones.remove(eb)
            finally:
                _exit_armature_edit_mode(arm_obj, tok)
