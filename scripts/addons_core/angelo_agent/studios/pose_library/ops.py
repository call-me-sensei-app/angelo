# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender operators & kernels for Visual Pose/Clip Library, CoM & Support Polygon HUD & Secondary Overlap."""

import math
import time

import bpy
from mathutils import Euler, Quaternion, Vector

from ...action_budget import _update_stage
from ...studio_command_palette import resolve_project_output_dir
from ...ui_shell.receipts import make_error_receipt, make_success_receipt
from ...v300_path_guard import require_write_path
from .store import PoseClipLibrary, mirror_bone_name, resolve_cross_rig_bone, slerp_quat

# Anatomical segment mass fractions (Dempster/Winter biomechanics table) matched by bone substring.
_BONE_MASS_HINTS = (
    ("pelvis", 0.142), ("hips", 0.142),
    ("spine", 0.130), ("chest", 0.216), ("torso", 0.216),
    ("neck", 0.015), ("head", 0.081),
    # Specific forearm/lowerarm MUST come before generic "arm"!
    ("forearm", 0.016), ("lowerarm", 0.016), ("lower_arm", 0.016),
    ("upper_arm", 0.028), ("upperarm", 0.028), ("arm", 0.028),
    ("hand", 0.006),
    ("thigh", 0.100), ("upleg", 0.100),
    ("shin", 0.046), ("calf", 0.046), ("lowerleg", 0.046),
    ("foot", 0.014), ("toe", 0.003),
)


def _maybe_update_stage(context):
    if hasattr(context, "track_id") or getattr(context, "is_live_card", False):
        _update_stage(context)
    elif hasattr(context, "view_layer") and context.view_layer is not None:
        context.view_layer.update()


def _resolve_armature(context, name=None):
    scene = context.scene
    if name:
        obj = getattr(context, "objects", {}).get(name) or scene.objects.get(name)
        return obj if (obj is not None and obj.type == "ARMATURE") else None
    act = getattr(bpy.context, "active_object", None)
    if act is not None and act.type == "ARMATURE" and act.name in scene.objects:
        return act
    return next((o for o in scene.objects if o.type == "ARMATURE"), None)


def _is_pose_bone_selected(pb):
    """Blender 5.x moved bone selection onto PoseBone.select (falling back to Bone.select on older builds)."""
    if hasattr(pb, "select"):
        return bool(pb.select)
    return bool(getattr(getattr(pb, "bone", None), "select", False))


def _rot_data_path(pb):
    mode = getattr(pb, "rotation_mode", "QUATERNION")
    if mode == "QUATERNION":
        return "rotation_quaternion"
    if mode == "AXIS_ANGLE":
        return "rotation_axis_angle"
    return "rotation_euler"


def _pb_quat(pb):
    mode = pb.rotation_mode
    if mode == "QUATERNION":
        q = pb.rotation_quaternion
        return (float(q.w), float(q.x), float(q.y), float(q.z))
    if mode == "AXIS_ANGLE":
        ang, ax, ay, az = (float(v) for v in pb.rotation_axis_angle)
        axis = Vector((ax, ay, az))
        q = Quaternion(axis.normalized(), ang) if axis.length > 1e-6 else Quaternion((1.0, 0.0, 0.0, 0.0))
        return (float(q.w), float(q.x), float(q.y), float(q.z))
    q = pb.rotation_euler.to_quaternion()
    return (float(q.w), float(q.x), float(q.y), float(q.z))


def _set_pb_quat(pb, q_tuple):
    q = Quaternion(q_tuple).normalized()
    mode = pb.rotation_mode
    if mode == "QUATERNION":
        pb.rotation_quaternion = q
    elif mode == "AXIS_ANGLE":
        axis, ang = q.to_axis_angle()
        pb.rotation_axis_angle = (float(ang), float(axis.x), float(axis.y), float(axis.z))
    else:
        pb.rotation_euler = q.to_euler(mode)


def _snapshot_pose_bones(arm_obj, bone_filter=None, selected_only=False):
    filt = set(bone_filter or ())
    out = {}
    for pb in arm_obj.pose.bones:
        if filt and pb.name not in filt:
            continue
        if selected_only and not _is_pose_bone_selected(pb):
            continue
        out[pb.name] = {
            "loc": [round(float(v), 5) for v in pb.location],
            "rot_q": [round(float(v), 5) for v in _pb_quat(pb)],
            "scale": [round(float(v), 5) for v in pb.scale],
        }
    return out


def _bone_mass_weight(name):
    low = str(name or "").lower()
    for sub, w in _BONE_MASS_HINTS:
        if sub in low:
            return w
    return 0.015


def _convex_hull_2d(pts):
    """Andrew's monotone chain 2D convex hull returning CCW list of (x, y)."""
    uniq = sorted({(round(float(x), 5), round(float(y), 5)) for x, y in pts})
    if len(uniq) <= 2:
        return uniq

    def _cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower = []
    for p in uniq:
        while len(lower) >= 2 and _cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    upper = []
    for p in reversed(uniq):
        while len(upper) >= 2 and _cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    return lower[:-1] + upper[:-1]


def _point_in_convex_polygon_2d(px, py, hull):
    if len(hull) < 3:
        if not hull:
            return False, -1.0
        dmin = min(math.hypot(px - hx, py - hy) for hx, hy in hull)
        return dmin < 0.08, 0.08 - dmin
    min_signed = 1e9
    for i in range(len(hull)):
        x0, y0 = hull[i]
        x1, y1 = hull[(i + 1) % len(hull)]
        ex, ey = x1 - x0, y1 - y0
        elen = max(1e-6, math.hypot(ex, ey))
        # Signed distance to inward-facing left normal of CCW edge
        sd = ((px - x0) * (-ey) + (py - y0) * ex) / elen
        min_signed = min(min_signed, sd)
    return (min_signed >= 0.0), min_signed


def compute_com_and_support(scene, arm_obj, create_overlay_objects=True):
    """Compute anatomical Center-of-Mass (CoM) & foot-contact support polygon for ``arm_obj``."""
    mw = arm_obj.matrix_world
    weighted_sum = Vector((0.0, 0.0, 0.0))
    total_mass = 0.0
    foot_pts = []
    foot_candidates = []
    min_z = 1e9

    for pb in arm_obj.pose.bones:
        p_head = mw @ pb.head
        p_tail = mw @ pb.tail
        mid = 0.5 * (p_head + p_tail)
        m = _bone_mass_weight(pb.name)
        weighted_sum += mid * m
        total_mass += m
        min_z = min(min_z, float(p_head.z), float(p_tail.z))
        low = pb.name.lower()
        if any(tok in low for tok in ("foot", "toe", "ankle", "heel")):
            foot_candidates.append((min(float(p_head.z), float(p_tail.z)), (float(p_head.x), float(p_head.y)), (float(p_tail.x), float(p_tail.y))))

    com = (weighted_sum / total_mass) if total_mass > 1e-6 else mw.translation.copy()
    ground_z = min_z if min_z < 1e8 else 0.0
    # Exclude airborne / kicked feet (> 12 cm above lowest grounded contact) from the support polygon!
    if foot_candidates:
        min_foot_z = min(fc[0] for fc in foot_candidates)
        for fz, ph_xy, pt_xy in foot_candidates:
            if fz <= min_foot_z + 0.12:
                # Expand centerline bone segment to anatomical foot sole pad (heel behind ankle + lateral sole width)
                dx = pt_xy[0] - ph_xy[0]
                dy = pt_xy[1] - ph_xy[1]
                flen = math.hypot(dx, dy)
                if flen > 1e-4:
                    ux, uy = dx / flen, dy / flen
                    px, py = -uy * 0.044, ux * 0.044
                    hx, hy = ph_xy[0] - ux * 0.055, ph_xy[1] - uy * 0.055
                    tx, ty = pt_xy[0] + ux * 0.025, pt_xy[1] + uy * 0.025
                    foot_pts.extend([
                        (hx - px, hy - py), (hx + px, hy + py),
                        (tx - px, ty - py), (tx + px, ty + py),
                    ])
                else:
                    foot_pts.append(ph_xy)
                    foot_pts.append(pt_xy)
    if not foot_pts:
        # Fallback: lowest 2 bones define support footprint
        lowest = sorted(arm_obj.pose.bones, key=lambda b: float((mw @ b.tail).z))[:2]
        for pb in lowest:
            p = mw @ pb.tail
            foot_pts.extend([
                (float(p.x) - 0.06, float(p.y) - 0.10),
                (float(p.x) + 0.06, float(p.y) - 0.10),
                (float(p.x) + 0.06, float(p.y) + 0.10),
                (float(p.x) - 0.06, float(p.y) + 0.10),
            ])
    elif len(foot_pts) < 3:
        fx, fy = foot_pts[0]
        foot_pts = [(fx - 0.08, fy - 0.12), (fx + 0.08, fy - 0.12), (fx + 0.08, fy + 0.12), (fx - 0.08, fy + 0.12)]

    hull = _convex_hull_2d(foot_pts)
    balanced, margin_m = _point_in_convex_polygon_2d(float(com.x), float(com.y), hull)
    arm_obj["angelo_com_world"] = [round(float(com.x), 4), round(float(com.y), 4), round(float(com.z), 4)]
    arm_obj["angelo_com_balanced"] = bool(balanced)

    overlay_names = []
    if create_overlay_objects:
        com_name = f"{arm_obj.name}_CoM"
        com_obj = scene.objects.get(com_name)
        if com_obj is None:
            com_obj = bpy.data.objects.new(com_name, None)
            com_obj.empty_display_type = "SPHERE"
            com_obj.empty_display_size = 0.08
            scene.collection.objects.link(com_obj)
        com_obj.location = com
        overlay_names.append(com_obj.name)

        poly_name = f"{arm_obj.name}_SupportPoly"
        p_me = bpy.data.meshes.new(f"{poly_name}_Mesh")
        verts = [(x, y, ground_z) for x, y in hull]
        edges = [(i, (i + 1) % len(verts)) for i in range(len(verts))] if len(verts) >= 2 else []
        faces = [tuple(range(len(verts)))] if len(verts) >= 3 else []
        p_me.from_pydata(verts, edges, faces)
        p_me.update()
        old_poly = scene.objects.get(poly_name)
        if old_poly is not None:
            prev_me = old_poly.data
            old_poly.data = p_me
            if prev_me is not None and prev_me.users == 0:
                bpy.data.meshes.remove(prev_me)
            poly_obj = old_poly
        else:
            poly_obj = bpy.data.objects.new(poly_name, p_me)
            scene.collection.objects.link(poly_obj)
        overlay_names.append(poly_obj.name)

    return {
        "armature": arm_obj.name,
        "com_world": [round(float(com.x), 4), round(float(com.y), 4), round(float(com.z), 4)],
        "ground_z": round(float(ground_z), 4),
        "support_polygon_2d": [[round(x, 4), round(y, 4)] for x, y in hull],
        "is_balanced": bool(balanced),
        "balance_margin_m": round(float(margin_m), 4),
        "overlay_objects": overlay_names,
    }


def run_secondary_overlap_pass(scene, arm_obj, *, bone_filter=None, frame_start=1, frame_end=24, stiffness=0.35, damping=0.55, lag_frames=2.0):
    """Apply damped spring-oscillator follow-through & overlap onto animated bone chains."""
    f0 = int(frame_start)
    f1 = max(f0 + 1, int(frame_end))
    filt = set(bone_filter or ())
    if filt:
        targets = [pb for pb in arm_obj.pose.bones if pb.name in filt]
    else:
        # Exclude root/pelvis/hips bones by default so locomotion root never wobbles.
        _ROOT_TOKENS = ("root", "hips", "pelvis")
        targets = [
            pb for pb in arm_obj.pose.bones
            if pb.parent is not None and not any(tok in pb.name.lower() for tok in _ROOT_TOKENS)
        ] or list(arm_obj.pose.bones)
    if not targets:
        return {"bones_processed": 0, "keyframes_written": 0}

    # Sample original bone rotations across [f0..f1] with Euler continuity unwrap
    orig_frame = scene.frame_current
    samples = {pb.name: [] for pb in targets}
    try:
        for fr in range(f0, f1 + 1):
            scene.frame_set(fr)
            for pb in targets:
                e = Quaternion(_pb_quat(pb)).to_euler("XYZ")
                if samples[pb.name]:
                    e.make_compatible(samples[pb.name][-1])
                samples[pb.name].append(e)

        # Write damped spring overlap into a non-destructive NLA layer action so base hand-keyed animation stays intact!
        ad = arm_obj.animation_data or arm_obj.animation_data_create()
        base_action = ad.action
        overlap_act_name = f"{arm_obj.name}_Angelo_SecondaryOverlap"
        if base_action is not None and base_action.name != overlap_act_name:
            has_base_track = any(
                st.action == base_action for trk in ad.nla_tracks for st in trk.strips
            )
            if not has_base_track:
                b_trk = ad.nla_tracks.new()
                b_trk.name = "Angelo_BaseAnimation"
                try:
                    b_start = int(round(base_action.frame_range[0]))
                except Exception:
                    b_start = f0
                b_trk.strips.new(base_action.name, b_start, base_action)
        ov_act = bpy.data.actions.get(overlap_act_name) or bpy.data.actions.new(overlap_act_name)
        ad.action = ov_act

        # Spring-damper integration per bone (child bones get slightly larger lag for natural whip/overlap!)
        k_stiff = max(0.05, min(1.0, float(stiffness)))
        c_damp = max(0.05, min(1.0, float(damping)))
        written = 0
        for pb in targets:
            depth = 0
            par = pb.parent
            while par is not None:
                depth += 1
                par = par.parent
            eff_stiff = k_stiff / (1.0 + 0.15 * depth * max(0.25, float(lag_frames) * 0.25))
            e_list = samples[pb.name]
            cur = Vector((e_list[0].x, e_list[0].y, e_list[0].z))
            vel = Vector((0.0, 0.0, 0.0))
            filtered = []
            for target_e in e_list:
                tgt = Vector((target_e.x, target_e.y, target_e.z))
                acc = (tgt - cur) * eff_stiff - vel * c_damp
                vel += acc
                cur += vel
                filtered.append(Euler((cur.x, cur.y, cur.z), "XYZ"))
            dp = _rot_data_path(pb)
            for idx, fr in enumerate(range(f0, f1 + 1)):
                q = filtered[idx].to_quaternion()
                _set_pb_quat(pb, (q.w, q.x, q.y, q.z))
                pb.keyframe_insert(data_path=dp, frame=fr)
                written += 1

        # Push/refresh removable NLA strip for the secondary overlap action and restore base action cleanly
        ov_trk = next((t for t in ad.nla_tracks if t.name == "Angelo_SecondaryOverlap"), None)
        if ov_trk is None:
            ov_trk = ad.nla_tracks.new()
            ov_trk.name = "Angelo_SecondaryOverlap"
        for st in list(ov_trk.strips):
            ov_trk.strips.remove(st)
        ov_strip = ov_trk.strips.new("SecondaryOverlap", f0, ov_act)
        ov_strip.blend_type = "REPLACE"
        ad.action = base_action if (base_action is not None and base_action.name != overlap_act_name) else ov_act
    finally:
        scene.frame_set(orig_frame)
    return {
        "armature": arm_obj.name,
        "bones_processed": len(targets),
        "frames": f1 - f0 + 1,
        "keyframes_written": written,
        "nla_track": "Angelo_SecondaryOverlap",
        "overlap_action": overlap_act_name,
    }


def apply_pose_library_ops(context, operation):
    """Execute ``pose_library_ops`` native action."""
    t0 = time.perf_counter()
    p = operation["parameters"]
    op = str(p.get("operation") or "LIST").upper()
    scene = context.scene
    lib_dir = p.get("library_dir") or resolve_project_output_dir("Exports/PoseLibrary")
    lib = PoseClipLibrary(lib_dir)

    if op == "SEARCH_BANK":
        from .pose_bank_data import POSE_BANK_CATEGORIES, STARTER_POSE_BANK, category_counts, search_starter_poses

        matches = search_starter_poses(
            query=p.get("query") or "",
            category=p.get("category") or "",
            tags=p.get("tags") or (),
            duo_only=bool(p.get("duo_only", False)),
            limit=int(p.get("limit", 25)),
            random_seed=p.get("random_seed"),
        )
        return make_success_receipt(
            "pose_library_ops", scene_changed=False, undo_steps=0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            details={
                "total_bank_poses": len(STARTER_POSE_BANK),
                "categories": list(POSE_BANK_CATEGORIES),
                "category_counts": category_counts(),
                "match_count": len(matches),
                "matches": matches,
            },
        )

    if op == "LIST":
        entries = lib.list_entries()
        return make_success_receipt(
            "pose_library_ops", scene_changed=False, undo_steps=0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            details={"library_dir": str(lib.root), "entries": entries},
        )

    if op in {"DELETE", "SAVE_POSE", "SAVE_CLIP"} and getattr(context, "mode", None) == "PREVIEW":
        return make_error_receipt(
            "pose_library_ops", "PREVIEW_NO_DISK_MUTATION",
            f"Pose library operation {op} mutates files on disk and is blocked during PREVIEW mode.",
            field="operation",
        )

    if op == "DELETE":
        name = str(p.get("entry_name") or "").strip()
        if not name:
            return make_error_receipt("pose_library_ops", "MISSING_NAME", "DELETE requires entry_name.", field="entry_name")
        require_write_path(lib.root)
        ok = lib.delete(name)
        return make_success_receipt(
            "pose_library_ops", scene_changed=False, undo_steps=0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            details={"entry_name": name, "deleted": ok},
        )

    arm_obj = _resolve_armature(context, p.get("armature"))
    if arm_obj is None:
        return make_error_receipt("pose_library_ops", "MISSING_ARMATURE", "No Armature object found.", field="armature")

    if op == "INSPECT_POSE":
        from .pose_bank_apply import inspect_armature_pose_quality

        partner_obj = _resolve_armature(context, p.get("partner_armature")) if p.get("partner_armature") else None
        res = inspect_armature_pose_quality(
            scene, arm_obj,
            partner_armature=partner_obj,
            ground_z=float(p.get("ground_z", 0.0)),
            view_layer=getattr(context, "view_layer", None),
        )
        return make_success_receipt(
            "pose_library_ops", scene_changed=False, undo_steps=0,
            checks=[
                {"name": "rom_clean", "actual": res["rom_clean"], "passed": bool(res["rom_clean"])},
                {"name": "collision_free", "actual": res["total_collision_count"], "passed": res["total_collision_count"] == 0},
                {"name": "com_balanced", "actual": res["is_balanced"], "passed": True},
            ],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            details=res,
        )

    if op == "SET_LIMITS":
        from .pose_bank_apply import resolve_armature_roles
        from .pose_bank_guards import (
            clamp_armature_pose_rom,
            install_pose_rom_constraints,
            remove_pose_rom_constraints,
            resolve_armature_collisions,
            set_rom_constraints_muted,
        )

        vl = getattr(context, "view_layer", None)
        enable = bool(p.get("enable_limits", True))
        partner_obj = _resolve_armature(context, p.get("partner_armature")) if p.get("partner_armature") else None
        roles_a, _ = resolve_armature_roles(arm_obj)
        roles_b = resolve_armature_roles(partner_obj)[0] if (partner_obj is not None and partner_obj != arm_obj) else None
        if not enable:
            rem_a = remove_pose_rom_constraints(arm_obj)
            rem_b = remove_pose_rom_constraints(partner_obj) if partner_obj is not None else {"removed": 0}
            _maybe_update_stage(context)
            return make_success_receipt(
                "pose_library_ops", changed=[{"name": arm_obj.name, "type": "ARMATURE"}],
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
                details={"enabled": False, "removed": rem_a["removed"] + rem_b["removed"]},
            )
        set_rom_constraints_muted(arm_obj, True)
        if partner_obj is not None:
            set_rom_constraints_muted(partner_obj, True)
        try:
            clamped_a = clamp_armature_pose_rom(arm_obj, roles_a, view_layer=vl) if bool(p.get("enforce_limits", True)) else {}
            col_res = (
                resolve_armature_collisions(
                    scene, arm_obj, roles_a, partner_armature=partner_obj, partner_roles=roles_b, view_layer=vl,
                )
                if bool(p.get("avoid_collisions", True))
                else {"pushes": 0, "partner_shifted_mm": 0.0, "remaining_collisions": 0, "max_penetration_mm": 0.0}
            )
            if bool(p.get("enforce_limits", True)) and col_res["pushes"] > 0:
                clamped_a.update(clamp_armature_pose_rom(arm_obj, roles_a, view_layer=vl))
        finally:
            set_rom_constraints_muted(arm_obj, False)
            if partner_obj is not None:
                set_rom_constraints_muted(partner_obj, False)
        inst_a = install_pose_rom_constraints(arm_obj, roles_a)
        inst_b = install_pose_rom_constraints(partner_obj, roles_b) if (partner_obj is not None and roles_b) else {"installed": 0}
        _maybe_update_stage(context)
        changed = [{"name": arm_obj.name, "type": "ARMATURE"}]
        if partner_obj is not None and partner_obj != arm_obj:
            changed.append({"name": partner_obj.name, "type": "ARMATURE"})
        return make_success_receipt(
            "pose_library_ops", changed=changed,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            details={
                "enabled": True,
                "constraints_installed": inst_a["installed"] + inst_b["installed"],
                "rom_clamped_bones": clamped_a,
                **col_res,
            },
        )

    if op == "APPLY_BANK":
        from .pose_bank_apply import apply_starter_pose_to_scene
        from .pose_bank_data import get_starter_pose, search_starter_poses

        pid = str(p.get("pose_id") or "").strip().lower()
        if not pid and p.get("random_seed") is not None:
            cands = search_starter_poses(
                query=p.get("query") or "",
                category=p.get("category") or "",
                tags=p.get("tags") or (),
                duo_only=bool(p.get("duo_only", False)),
                limit=1,
                random_seed=p.get("random_seed"),
            )
            if cands:
                pid = cands[0]["pose_id"]
        if not pid or get_starter_pose(pid) is None:
            return make_error_receipt(
                "pose_library_ops", "MISSING_POSE_ID",
                f"Starter pose '{pid}' not found. Run operation='SEARCH_BANK' to browse all 84 starter poses.",
                field="pose_id",
            )
        partner_obj = _resolve_armature(context, p.get("partner_armature")) if p.get("partner_armature") else None
        if p.get("partner_armature") and partner_obj is None:
            return make_error_receipt(
                "pose_library_ops", "MISSING_ARMATURE",
                f"Partner armature '{p.get('partner_armature')}' not found.",
                field="partner_armature",
            )
        try:
            res = apply_starter_pose_to_scene(
                scene, arm_obj, pid,
                partner_armature=partner_obj,
                blend_factor=float(p.get("blend_factor", 1.0)),
                mirror=bool(p.get("mirror", False)),
                pose_scope=str(p.get("pose_scope") or "FULL").upper(),
                bone_filter=p.get("bone_filter") or None,
                apply_hands=bool(p.get("apply_hands", True)),
                lock_ground=bool(p.get("lock_ground", True)),
                ground_z=float(p.get("ground_z", 0.0)),
                position_partner=bool(p.get("position_partner", True)),
                enforce_limits=bool(p.get("enforce_limits", True)),
                avoid_collisions=bool(p.get("avoid_collisions", True)),
                install_constraints=bool(p.get("install_constraints", True)),
                keyframe=bool(p.get("keyframe", False)),
                view_layer=getattr(context, "view_layer", None),
            )
        except ValueError as exc:
            return make_error_receipt("pose_library_ops", "VALIDATION", str(exc), field="armature")
        _maybe_update_stage(context)
        changed = [{"name": arm_obj.name, "type": "ARMATURE"}]
        if partner_obj is not None and partner_obj != arm_obj:
            changed.append({"name": partner_obj.name, "type": "ARMATURE"})
        return make_success_receipt(
            "pose_library_ops", changed=changed,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            details=res,
        )

    if op == "SAVE_POSE":
        name = str(p.get("entry_name") or f"Pose_{scene.frame_current}")
        require_write_path(lib.root)
        sel_only = bool(p.get("selected_only", False))
        bones = _snapshot_pose_bones(arm_obj, p.get("bone_filter"), sel_only)
        if not bones:
            return make_error_receipt(
                "pose_library_ops", "NO_MATCHING_BONES",
                "No matching or selected pose bones found to save." if sel_only else "Armature has no pose bones to save.",
                field="selected_only" if sel_only else "armature",
            )
        entry = lib.save_entry(name, kind="POSE", bones=bones, tags=p.get("tags") or ())
        return make_success_receipt(
            "pose_library_ops", scene_changed=False, undo_steps=0,
            artifacts=[str(lib.path)],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            details={"entry_name": entry["name"], "bone_count": entry["bone_count"], "kind": "POSE"},
        )

    if op == "SAVE_CLIP":
        name = str(p.get("entry_name") or f"Clip_{p.get('frame_start', 1)}_{p.get('frame_end', 24)}")
        require_write_path(lib.root)
        sel_only = bool(p.get("selected_only", False))
        f0, f1 = int(p.get("frame_start", 1)), int(p.get("frame_end", 24))
        orig_f = scene.frame_current
        frames_data = []
        first_bones = {}
        try:
            for fr in range(f0, max(f0, f1) + 1):
                scene.frame_set(fr)
                snap = _snapshot_pose_bones(arm_obj, p.get("bone_filter"), sel_only)
                if not first_bones:
                    first_bones = snap
                frames_data.append({"frame": fr, "bones": snap})
        finally:
            scene.frame_set(orig_f)
        if not first_bones:
            return make_error_receipt(
                "pose_library_ops", "NO_MATCHING_BONES",
                "No matching or selected pose bones found to save clip.",
                field="selected_only" if sel_only else "armature",
            )
        entry = lib.save_entry(name, kind="CLIP", bones=first_bones, frames=frames_data, tags=p.get("tags") or ())
        return make_success_receipt(
            "pose_library_ops", scene_changed=False, undo_steps=0,
            artifacts=[str(lib.path)],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            details={"entry_name": entry["name"], "bone_count": entry["bone_count"], "frame_count": len(frames_data), "kind": "CLIP"},
        )

    if op == "APPLY_BLEND":
        name = str(p.get("entry_name") or "").strip()
        entry = lib.get(name)
        if entry is None:
            return make_error_receipt("pose_library_ops", "MISSING_ENTRY", f"Pose/clip '{name}' not found in library.", field="entry_name")
        blend = max(0.0, min(1.0, float(p.get("blend_factor", 1.0))))
        mirror = bool(p.get("mirror", False))
        sel_only = bool(p.get("selected_only", False))
        filt = set(p.get("bone_filter") or ())
        target_names = [pb.name for pb in arm_obj.pose.bones]

        def _apply_frame_bones(bdict, insert_key_frame=None):
            applied = 0
            for src_name, xform in bdict.items():
                lookup = mirror_bone_name(src_name) if mirror else src_name
                dst_name = resolve_cross_rig_bone(lookup, target_names)
                if dst_name is None:
                    continue
                if filt and dst_name not in filt:
                    continue
                pb = arm_obj.pose.bones[dst_name]
                if sel_only and not _is_pose_bone_selected(pb):
                    continue
                loc_t = list(xform["loc"])
                q_t = list(xform["rot_q"])
                sc_t = list(xform["scale"])
                if mirror:
                    loc_t[0] = -loc_t[0]
                    q_t[2], q_t[3] = -q_t[2], -q_t[3]  # Mirror Y/Z rotation axes cleanly
                pb.location = Vector(pb.location).lerp(Vector(loc_t), blend)
                pb.scale = Vector(pb.scale).lerp(Vector(sc_t), blend)
                _set_pb_quat(pb, slerp_quat(_pb_quat(pb), q_t, blend))
                if insert_key_frame is not None:
                    pb.keyframe_insert(data_path="location", frame=insert_key_frame)
                    pb.keyframe_insert(data_path=_rot_data_path(pb), frame=insert_key_frame)
                    pb.keyframe_insert(data_path="scale", frame=insert_key_frame)
                applied += 1
            return applied

        if entry["kind"] == "CLIP" and entry.get("frames"):
            total_applied = 0
            base_f = int(p.get("frame_start", scene.frame_current))
            f_off = entry["frames"][0]["frame"]
            orig_f = scene.frame_current
            try:
                for fd in entry["frames"]:
                    target_f = base_f + (fd["frame"] - f_off)
                    scene.frame_set(target_f)
                    total_applied += _apply_frame_bones(fd["bones"], insert_key_frame=target_f)
            finally:
                scene.frame_set(orig_f)
            if sel_only and total_applied == 0:
                return make_error_receipt("pose_library_ops", "NO_SELECTED_BONES", "selected_only=True matched 0 selected bones.", field="selected_only")
            _maybe_update_stage(context)
            return make_success_receipt(
                "pose_library_ops", changed=[{"name": arm_obj.name, "type": "ARMATURE"}],
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
                details={"entry_name": name, "kind": "CLIP", "blend_factor": blend, "mirror": mirror, "bone_keys_applied": total_applied},
            )

        applied = _apply_frame_bones(entry.get("bones") or {})
        if sel_only and applied == 0:
            return make_error_receipt("pose_library_ops", "NO_SELECTED_BONES", "selected_only=True matched 0 selected bones.", field="selected_only")
        _maybe_update_stage(context)
        return make_success_receipt(
            "pose_library_ops", changed=[{"name": arm_obj.name, "type": "ARMATURE"}],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            details={"entry_name": name, "kind": "POSE", "blend_factor": blend, "mirror": mirror, "bones_applied": applied},
        )

    if op == "COM_HUD":
        res = compute_com_and_support(scene, arm_obj, create_overlay_objects=bool(p.get("create_overlay_objects", True)))
        _maybe_update_stage(context)
        return make_success_receipt(
            "pose_library_ops", changed=[{"name": n, "type": "OBJECT"} for n in res["overlay_objects"]],
            checks=[{"name": "com_balanced", "actual": res["is_balanced"], "passed": True}],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0, details=res,
        )

    if op == "SECONDARY_OVERLAP":
        res = run_secondary_overlap_pass(
            scene, arm_obj,
            bone_filter=p.get("bone_filter") or None,
            frame_start=int(p.get("frame_start", 1)),
            frame_end=int(p.get("frame_end", 24)),
            stiffness=float(p.get("stiffness", 0.35)),
            damping=float(p.get("damping", 0.55)),
            lag_frames=float(p.get("lag_frames", 2.0)),
        )
        _maybe_update_stage(context)
        return make_success_receipt(
            "pose_library_ops", changed=[{"name": arm_obj.name, "type": "ARMATURE"}],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0, details=res,
        )

    return make_error_receipt("pose_library_ops", "UNSUPPORTED_OP", f"Unknown pose_library op: {op}", field="operation")
