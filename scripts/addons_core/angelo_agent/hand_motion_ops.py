# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender 5.3 runtime & staged scene-program kernels for Pillar 13 Handcraft Hand Motion Library.

Reads any humanoid armature into ``hand_rig.Skeleton`` (supporting both direct deform rigs and
control rigs like Rigify via ``hand_grab_drive``), retargets any of the 64 bilateral 60 fps MIT
Handcraft animations (including synchronized 2-hand partner pairs), optionally settles contact
windows onto a scene prop via ``hand_grab_ops``, and writes to dedicated NLA tracks or a single
flattened export-ready Action.
"""

import math
from types import SimpleNamespace

import bpy
from mathutils import Matrix, Quaternion
import numpy as np

from . import (
    hand_grab_drive as hdrive,
    hand_motion_bank as bank,
    hand_motion_math as hmath,
    hand_motion_nla as hnla,
    hand_rig as HR,
    rig_drive,
)
from .action_budget import _update_stage
from .action_context import _readback
from .refusal_codes import RefusalError


def _require_editable_armature(obj, label):
    if obj is None or obj.type != "ARMATURE" or obj.data is None:
        raise RefusalError(f"{label} requires an ARMATURE object", code="VALIDATION")
    if obj.library or getattr(obj, "override_library", None) or obj.data.library or getattr(obj.data, "override_library", None):
        raise RefusalError(f"{label} cannot edit linked or library-override armature '{obj.name}'", code="UNSUPPORTED")
    if getattr(obj.data, "pose_position", "POSE") == "REST":
        raise RefusalError(f"{label} refuses armature '{obj.name}' while Pose Position is set to REST", code="VALIDATION")
    if abs(float(obj.matrix_world.determinant())) < 1e-12:
        raise RefusalError(f"{label} requires an invertible transform on '{obj.name}'", code="VALIDATION")


def _read_skeleton_from_armature(armature):
    """Build ``hand_rig.Skeleton`` from a Blender Armature without requiring a skinned mesh."""
    arm, pose = armature.data, armature.pose
    bones = list(arm.bones)
    if len(bones) > 1024:
        raise RefusalError("Armature exceeds 1024 bone budget", code="LIMIT_EXCEEDED")
    names = [b.name for b in bones]
    idx = {n: i for i, n in enumerate(names)}
    parents = [idx[b.parent.name] if b.parent is not None else -1 for b in bones]
    rest = np.array([np.array(b.matrix_local, dtype=np.float64) for b in bones], dtype=np.float64)
    tails = np.array([tuple(b.tail_local) for b in bones], dtype=np.float64)
    basis = np.array([np.array(pose.bones[n].matrix_basis, dtype=np.float64) for n in names], dtype=np.float64)
    posed = np.array([np.array(pose.bones[n].matrix, dtype=np.float64) for n in names], dtype=np.float64)
    deform = [bool(b.use_deform) for b in bones]
    inh_rot = [bool(b.use_inherit_rotation) for b in bones]
    inh_scl = [str(b.inherit_scale) for b in bones]
    loc_loc = [bool(b.use_local_location) for b in bones]
    conn = [bool(b.use_connect) for b in bones]
    rel_p = [bool(b.use_relative_parent) for b in bones]
    return HR.Skeleton(names, parents, rest, tails, basis, posed, deform,
                       inherit_rotation=inh_rot, inherit_scale=inh_scl,
                       local_location=loc_loc, connect=conn, relative_parent=rel_p)


def _classify_hand_side(hand):
    """Classify a detected ``hand_rig.Hand`` as ``'L'`` or ``'R'`` by name tokens or armature X."""
    low = hand.name.lower()
    if any(tok in low for tok in (".l", "_l", "-l", "left")):
        return "L"
    if any(tok in low for tok in (".r", "_r", "-r", "right")):
        return "R"
    return "L" if float(hand.wrist[0]) >= 0.0 else "R"


def _select_hands(skel, armature, *, side="BOTH", hand_bone=None, thumb_bone=None, palm_normal=None):
    """Detect target hands on ``skel`` and resolve palm normals cleanly."""
    try:
        hands = HR.find_hands(skel, hand=hand_bone, thumb=thumb_bone)
    except HR.HandError as exc:
        raise RefusalError(str(exc), code="VALIDATION") from exc
    if not hands:
        raise RefusalError(
            f"Armature '{armature.name}' has no detected hand (needs 3-6 digit chains of 2-3 deforming bones)",
            code="VALIDATION",
        )
    given = None
    if palm_normal is not None:
        wmat = np.array(armature.matrix_world, dtype=np.float64)
        local_n = np.linalg.inv(wmat[:3, :3]) @ np.asarray(palm_normal, dtype=np.float64)
        given = {h.name: local_n for h in hands}
    try:
        HR.set_palm_normals(hands, given)
    except HR.HandError as exc:
        raise RefusalError(str(exc), code="VALIDATION") from exc

    side_u = str(side or "BOTH").upper()
    tagged = [(_classify_hand_side(h), h) for h in hands]
    if side_u == "LEFT":
        picked = [(s, h) for s, h in tagged if s == "L"]
    elif side_u == "RIGHT":
        picked = [(s, h) for s, h in tagged if s == "R"]
    else:
        picked = tagged
    if not picked and len(tagged) == 1 and hand_bone:
        picked = [(("L" if side_u == "LEFT" else "R"), tagged[0][1])]
    if not picked:
        raise RefusalError(f"Armature '{armature.name}' has no {side_u} hand", code="VALIDATION")
    return picked


def _build_pad_compression_tracks(take, src_times_s, side_tag):
    """Build normalized [0, 1] fingertip pad compression tracks from contact windows (no bone scaling)."""
    contacts = take.get("contacts") or ()
    if not contacts:
        return {}
    rate = 60.0
    digits = ("index", "middle", "ring", "pinky", "thumb")
    tracks = {}
    for d in digits:
        vals = np.zeros(len(src_times_s), dtype=np.float64)
        for win in contacts:
            w_dig = str(win.get("digit", "")).lower()
            if w_dig and w_dig != d:
                continue
            t_first = float(win.get("first", 0)) / rate
            t_last = float(win.get("last", 0)) / rate
            ramp = 4.0 / rate
            for i, t in enumerate(src_times_s):
                if t_first <= t <= t_last:
                    edge_in = min(1.0, (t - t_first) / max(ramp, 1e-6))
                    edge_out = min(1.0, (t_last - t) / max(ramp, 1e-6))
                    vals[i] = max(vals[i], min(edge_in, edge_out))
        if float(vals.max()) > 1e-4:
            tracks[f"angelo_pad_{d}_{side_tag.lower()}"] = vals
    return tracks


def _solve_control_rig_quats(armature, skel, hand, retargeted, *, priced=False):
    """If deforming finger bones are driven by controls (e.g. Rigify), solve control bone rotations."""
    j_names = retargeted["joint_names"]
    driven = [n for n in j_names if rig_drive.driven(armature, n)]
    if not driven:
        # Direct deform rig: return basis_quats_wxyz keyed by deforming bone name.
        q_map = {}
        for ji, bn in enumerate(j_names):
            q_map[bn] = retargeted["basis_quats_wxyz"][:, ji, :]
        return q_map, None, 0.0

    scale = hdrive.hand_scale(hand)
    n_frames = retargeted["basis_quats_wxyz"].shape[0]
    drive = hdrive.controls_for(armature, j_names, priced=priced, scale=scale, frames=min(n_frames, 32), hands=1)

    # Save current pose channels before solving control orientations per frame.
    saved = {}
    for pb in armature.pose.bones:
        saved[pb.name] = (
            pb.rotation_mode, tuple(pb.rotation_quaternion), tuple(pb.rotation_euler),
            tuple(pb.rotation_axis_angle), tuple(pb.location), tuple(pb.scale),
        )
    ctrl_names = sorted(set(drive.values()))
    ctrl_quats = {cn: np.zeros((n_frames, 4), dtype=np.float64) for cn in ctrl_names}
    prev_q = {cn: None for cn in ctrl_names}
    max_off_deg = 0.0

    try:
        with hdrive._skin_held(armature):
            for fi in range(n_frames):
                posed_ns = SimpleNamespace(posed=retargeted["posed_matrices"][fi])
                hdrive.write(armature, skel, posed_ns, retargeted["joint_indices"], drive)
                for cn in ctrl_names:
                    pb = armature.pose.bones[cn]
                    if pb.rotation_mode == "QUATERNION":
                        q = np.array(pb.rotation_quaternion, dtype=np.float64)
                    else:
                        q = np.array(pb.rotation_euler.to_quaternion(), dtype=np.float64)
                    if prev_q[cn] is not None and float(np.dot(prev_q[cn], q)) < 0.0:
                        q = -q
                    ctrl_quats[cn][fi] = q
                    prev_q[cn] = q
                if fi in (0, n_frames // 2, n_frames - 1):
                    errs = hdrive.landed(armature, skel, posed_ns, retargeted["joint_indices"])
                    if errs:
                        max_off_deg = max(max_off_deg, max(errs.values()))
    finally:
        for bn, (rm, rq, re, ra, rl, rs) in saved.items():
            pb = armature.pose.bones.get(bn)
            if pb is not None:
                pb.rotation_mode = rm
                pb.rotation_quaternion, pb.rotation_euler, pb.rotation_axis_angle = rq, re, ra
                pb.location, pb.scale = rl, rs
        bpy.context.view_layer.update()

    # Also include any non-driven bones directly.
    for ji, bn in enumerate(j_names):
        if bn not in drive:
            ctrl_quats[bn] = retargeted["basis_quats_wxyz"][:, ji, :]
    return ctrl_quats, drive, round(float(max_off_deg), 2)


def run_hand_motion_catalog(params):
    """Read-only catalog query over the 64 MIT Handcraft bilateral animations."""
    try:
        return bank.search_catalog(
            query=params.get("query", ""),
            group=params.get("group", "ALL"),
            clip_id=params.get("clip_id"),
            loop_only=bool(params.get("loop_only", False)),
            with_contacts_only=bool(params.get("with_contacts_only", False)),
            limit=int(params.get("limit", 16)),
            offset=int(params.get("offset", 0)),
        )
    except KeyError as exc:
        raise RefusalError(str(exc), code="VALIDATION") from exc


def run_hand_motion_apply(scene, armature, params, *, settle_prop_obj=None, priced=False,
                          created_actions_out=None):
    """Apply a Handcraft animation onto ``armature`` (live execution or staged payload builder)."""
    _require_editable_armature(armature, "hand_motion_apply")
    try:
        lead_take = bank.resolve_take(params["clip_id"])
    except KeyError as exc:
        raise RefusalError(str(exc), code="VALIDATION") from exc

    skel = _read_skeleton_from_armature(armature)
    selected_hands = _select_hands(
        skel, armature,
        side=params.get("side", "BOTH"),
        hand_bone=params.get("hand_bone"),
        thumb_bone=params.get("thumb_bone"),
        palm_normal=params.get("palm_normal"),
    )

    scene_fps = float(scene.render.fps) / max(float(scene.render.fps_base), 1e-6)
    sync_mode = str(params.get("sync_mode", "PARTNER")).upper()
    partner_id = lead_take.get("partner") if (sync_mode == "PARTNER" and len(selected_hands) >= 2) else None
    include_wrist = bool(params.get("include_wrist", False))
    pad_keys = bool(params.get("pad_compression_keys", False))

    applied_sides = []
    all_strips = []
    all_actions = []
    masked_warnings = []
    min_frame = None
    max_frame = None

    for idx_h, (side_tag, hand) in enumerate(selected_hands):
        # For synchronized partner pairs (4 pairs in catalog), right hand leads, left takes partner.
        use_clip = lead_take["id"]
        if partner_id and side_tag == "L" and any(s == "R" for s, _ in selected_hands):
            use_clip = partner_id
        clip_data = bank.decode_take_side(use_clip, side_tag.lower())
        frames, src_times, f_quats, w_quats = bank.sample_clip_at_scene_frames(
            clip_data,
            scene_fps=scene_fps,
            start_frame=int(params.get("start_frame", 1)),
            speed=float(params.get("speed", 1.0)),
            loops=float(params.get("loops", 1.0)),
            trim_start_s=float(params.get("trim_start_s", 0.0)),
            trim_end_s=params.get("trim_end_s"),
        )
        src_rig = hmath.build_handcraft_source_hand(
            clip_data["bind_rot"], clip_data["bind_trans"], clip_data["distal_lengths_m"], side_tag.lower(),
        )
        retargeted = hmath.retarget_hand_motion(
            src_rig, hand, f_quats,
            strength=float(params.get("strength", 1.0)),
            compensate_rest_curl=bool(params.get("compensate_rest_curl", True)),
            clamp_to_limits=bool(params.get("clamp_to_limits", True)),
        )
        # Note: NLA strip blend_in/blend_out handles smooth entry/exit blending onto underlying body
        # animation without double-fading baked finger keys back toward rest pose.

        finger_map, ctrl_drive, ctrl_off_deg = _solve_control_rig_quats(
            armature, skel, hand, retargeted, priced=priced,
        )
        wrist_map = None
        wrist_clamped = 0.0
        if include_wrist:
            wq, wrist_clamped = hmath.retarget_wrist_deltas(
                src_rig, hand, w_quats,
                influence=float(params.get("wrist_influence", 0.65)),
                limit_deg=float(params.get("wrist_limit_deg", 55.0)),
            )
            wrist_target = ctrl_drive.get(hand.name, hand.name) if ctrl_drive else hand.name
            wrist_map = {wrist_target: wq}

        prop_tracks = _build_pad_compression_tracks(clip_data["take"], src_times, side_tag) if pad_keys else None

        nla_res = hnla.install_nla_hand_layer(
            armature,
            side_tag=side_tag,
            clip_id=use_clip,
            frames=frames,
            finger_quats_map=finger_map,
            wrist_quats_map=wrist_map,
            prop_tracks=prop_tracks,
            blend_in=int(params.get("blend_in_frames", 4)),
            blend_out=int(params.get("blend_out_frames", 4)),
            wrist_influence=float(params.get("wrist_influence", 0.65)),
            clear_existing=bool(params.get("clear_existing", False)),
            created_actions_out=created_actions_out,
        )
        all_actions.extend(nla_res["actions"])
        all_strips.extend(nla_res["strips"])
        masked_warnings.extend(nla_res["masked_by_active_action"])

        f0, f1 = int(frames[0]), int(frames[-1])
        min_frame = f0 if min_frame is None else min(min_frame, f0)
        max_frame = f1 if max_frame is None else max(max_frame, f1)
        applied_sides.append({
            "side": side_tag,
            "hand_bone": hand.name,
            "clip_id": use_clip,
            "frames": len(frames),
            "frame_start": f0,
            "frame_end": f1,
            "joint_count": len(finger_map),
            "control_rig": bool(ctrl_drive),
            "control_landed_off_deg": ctrl_off_deg,
            "max_clamped_deg": retargeted["max_clamped_deg"],
            "wrist_clamped_deg": wrist_clamped,
            "pad_tracks": sorted((prop_tracks or {}).keys()),
        })

    # Optional SDF prop-contact settle at mapped contact windows via existing hand_grab_ops.
    prop_settle_info = None
    if settle_prop_obj is not None:
        if settle_prop_obj.type != "MESH":
            raise RefusalError("hand_motion_apply settle_prop must be a MESH object", code="VALIDATION")
        prop_settle_info = _try_settle_contact_windows(
            scene, armature, settle_prop_obj, lead_take, min_frame or 1, max_frame or 2,
            clearance_mm=float(params.get("settle_clearance_mm", 1.0)),
            side=params.get("side", "BOTH"),
            speed=float(params.get("speed", 1.0)),
            scene_fps=scene_fps,
        )

    flattened_action = None
    if str(params.get("apply_mode", "NLA_LAYER")).upper() == "FLATTEN_ACTION" and min_frame is not None:
        f_act, _f_slot = hnla.flatten_armature_nla_to_action(
            scene, armature, frame_start=min_frame, frame_end=max_frame,
            action_name=params.get("flatten_action_name"),
            created_actions_out=created_actions_out,
        )
        all_actions.append(f_act)
        flattened_action = f_act.name

    return {
        "armature": armature.name,
        "clip_id": lead_take["id"],
        "label": lead_take["label"],
        "group": lead_take["group"],
        "apply_mode": str(params.get("apply_mode", "NLA_LAYER")).upper(),
        "scene_fps": round(scene_fps, 3),
        "frame_start": min_frame,
        "frame_end": max_frame,
        "sides": applied_sides,
        "strips": all_strips,
        "actions_created": [a.name for a in all_actions],
        "flattened_action": flattened_action,
        "masked_by_active_action": sorted(set(masked_warnings)),
        "prop_settle": prop_settle_info,
        "_created_action_blocks": all_actions,
    }


def _find_skinned_mesh_for_armature(scene, armature):
    """Locate the primary MESH deformed by ``armature`` inside ``scene``."""
    for o in scene.objects:
        if o.type != "MESH" or o.data is None:
            continue
        if o.parent == armature and o.parent_type == "ARMATURE":
            return o
        for m in o.modifiers:
            if m.type == "ARMATURE" and m.object == armature:
                return o
    return None


def _try_settle_contact_windows(scene, armature, prop_obj, take, f_start, f_end, *,
                                clearance_mm=1.0, side="BOTH", speed=1.0, scene_fps=24.0):
    """Settle & keyframe contact windows onto ``prop_obj`` via Angelo's ``hand_grab_ops.execute_grab``."""
    contacts = take.get("contacts") or ()
    if not contacts:
        return {"settled": False, "reason": "clip has no contact windows"}
    mesh_obj = _find_skinned_mesh_for_armature(scene, armature)
    if mesh_obj is None:
        return {"settled": False, "reason": f"armature '{armature.name}' has no skinned mesh in scene for SDF contact settle"}

    from . import hand_grab_ops as hgo

    # Map earliest..latest contact window from 60 fps source time into destination scene frames.
    src_first = min(int(c.get("first", 0)) for c in contacts)
    src_last = max(int(c.get("last", src_first)) for c in contacts)
    scale_f = float(scene_fps) / (60.0 * max(float(speed), 1e-4))
    wf0 = max(int(f_start), min(int(f_end), int(round(f_start + src_first * scale_f))))
    wf1 = max(wf0, min(int(f_end), int(round(f_start + src_last * scale_f))))
    step = max(1, (wf1 - wf0) // 4) if wf1 > wf0 else 1
    vlay = scene.view_layers[0] if len(scene.view_layers) else bpy.context.view_layer
    try:
        res = hgo.execute_grab(
            scene, vlay, armature, mesh_obj, [prop_obj],
            {
                "mode": "WRAP",
                "side": str(side or "BOTH").upper(),
                "start_from": "CURRENT",
                "clearance": float(clearance_mm) / 1000.0,
                "frame_start": wf0,
                "frame_end": wf1,
                "frame_step": step,
                "keyframe": True,
            },
        )
    except RefusalError as exc:
        return {"settled": False, "reason": str(exc)[:180], "window": [wf0, wf1]}
    return {
        "settled": True,
        "window": [wf0, wf1],
        "keyframed": True,
        "max_penetration_mm": float(res.get("max_penetration_mm", 0.0)),
    }


def apply_hand_motion_op(context, obj, operation):
    """Unified staged/live scene-program dispatcher for ``hand_motion_catalog`` & ``hand_motion_apply``."""
    kind = operation["kind"]
    p = operation["parameters"]
    if kind == "hand_motion_catalog":
        res = run_hand_motion_catalog(p)
        return {"kind": kind, "read_only": True, "hand_motion_catalog": res}

    arm = obj
    _require_editable_armature(arm, "hand_motion_apply")
    prop_obj = None
    if p.get("settle_prop") is not None:
        prop_obj = context.resolve(p["settle_prop"])
    is_staged = hasattr(context, "track_id") and hasattr(context, "extras")
    res = run_hand_motion_apply(context.scene, arm, p, settle_prop_obj=prop_obj, priced=is_staged)
    created_blocks = res.pop("_created_action_blocks", [])
    if is_staged:
        for act in created_blocks:
            context.track_id(act)
        context.extras.setdefault("v330_character_commits", []).append({
            "kind": "hand_motion_nla",
            "target": operation.get("target"),
            "params": dict(p),
            "settle_prop": p.get("settle_prop"),
            "staged_actions": [a.name for a in created_blocks],
        })
    _update_stage(context)
    return _readback(arm, operation, hand_motion=res)
