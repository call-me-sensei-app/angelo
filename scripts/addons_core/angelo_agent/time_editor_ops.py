# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Clip-Based Non-Linear Time Editor with Root-Motion Position/Yaw Alignment (Blender 5.3 Slotted Actions)."""

import math

import bpy

from .action_budget import _update_stage
from .refusal_codes import RefusalError
from .time_editor_layer import (  # noqa: F401
    _action_frame_range,
    _add_action_slot,
    _copy_fcurves_transformed,
    _execute_layer_clips,
    _get_action_fcurves,
    _get_action_slots_by_type,
    _new_slotted_action,
    _resolve_face_mesh,
    _resolve_obj,
)


def _eval_channels(fcurves, frame):
    return {(fc.data_path, fc.array_index): float(fc.evaluate(frame)) for fc in fcurves}


def _smoothstep(t):
    t = max(0.0, min(1.0, float(t)))
    return t * t * (3.0 - 2.0 * t)


def execute_time_editor_live(scene, arm_obj, p, undo_journal=None):
    """Run non-linear clip Time Editor (root-motion stitch, crossfade, time-warp, bake) on Blender 5.3 Actions."""
    op = p["operation"]
    act_a = bpy.data.actions.get(p["clip_a_action"])
    if act_a is None:
        raise RefusalError(f"time_editor_clips: clip_a_action '{p['clip_a_action']}' not found", code="VALIDATION")
    fc_a = _get_action_fcurves(act_a, id_type="OBJECT") or _get_action_fcurves(act_a)
    if not fc_a:
        raise RefusalError(f"time_editor_clips: clip_a_action '{act_a.name}' has no F-Curves", code="VALIDATION")

    if op == "LAYER_CLIPS":
        return _execute_layer_clips(scene, arm_obj, act_a, fc_a, p, undo_journal=undo_journal)

    act_b = None
    fc_b = []
    if op in {"STITCH_ROOT_MOTION", "CROSSFADE"}:
        act_b = bpy.data.actions.get(p.get("clip_b_action") or "")
        if act_b is None:
            raise RefusalError(f"time_editor_clips: clip_b_action '{p.get('clip_b_action')}' not found", code="VALIDATION")
        fc_b = _get_action_fcurves(act_b)
        if not fc_b:
            raise RefusalError(f"time_editor_clips: clip_b_action '{act_b.name}' has no F-Curves", code="VALIDATION")

    a0, a1 = _action_frame_range(act_a, fc_a)
    root_bone = p.get("root_bone") or "Root"
    root_loc_path = f'pose.bones["{root_bone}"].location'
    root_rot_path = f'pose.bones["{root_bone}"].rotation_euler'
    keys_a = {(fc.data_path, fc.array_index) for fc in fc_a}
    if (root_loc_path, 0) not in keys_a and ("location", 0) in keys_a:
        root_loc_path = "location"
        root_rot_path = "rotation_euler"

    samples = {}
    seam_error_mm = 0.0
    total_frames = 0

    if op == "TIME_WARP":
        spd = max(0.1, float(p["speed_scale"]))
        for fc in fc_a:
            key = (fc.data_path, fc.array_index)
            samples[key] = [(a0 + (kp.co.x - a0) / spd, float(kp.co.y)) for kp in fc.keyframe_points]
        total_frames = int(round((a1 - a0) / spd)) + 1

    elif op == "BAKE_TIMELINE":
        f0, f1 = int(round(a0)), int(round(a1))
        for f in range(f0, f1 + 1):
            for key, val in _eval_channels(fc_a, f).items():
                samples.setdefault(key, []).append((float(f), val))
        total_frames = f1 - f0 + 1

    else:
        b0, b1 = _action_frame_range(act_b, fc_b)
        dur_a = max(1, int(round(a1 - a0)))
        dur_b = max(1, int(round(b1 - b0)))
        blend = min(int(p["blend_frames"]), dur_a, dur_b)
        out_start = int(round(a0))
        b_start_global = out_start + dur_a - blend
        out_end = b_start_global + dur_b

        # Align B(b0) to A(a1 - blend) (actual blend entry!) to prevent root-motion 2x velocity lurch!
        t_align = a0 + (dur_a - blend)
        ev_a_align = _eval_channels(fc_a, t_align)
        ev_b_start = _eval_channels(fc_b, b0)
        align_root = op == "STITCH_ROOT_MOTION"
        ax_al = ev_a_align.get((root_loc_path, 0), 0.0)
        ay_al = ev_a_align.get((root_loc_path, 1), 0.0)
        az_al = ev_a_align.get((root_loc_path, 2), 0.0)
        ayaw_al = ev_a_align.get((root_rot_path, 2), 0.0)

        bx_0 = ev_b_start.get((root_loc_path, 0), 0.0)
        by_0 = ev_b_start.get((root_loc_path, 1), 0.0)
        bz_0 = ev_b_start.get((root_loc_path, 2), 0.0)
        byaw_0 = ev_b_start.get((root_rot_path, 2), 0.0)
        dyaw = (ayaw_al - byaw_0) if align_root else 0.0
        cos_y, sin_y = math.cos(dyaw), math.sin(dyaw)
        has_root_xy = any((root_loc_path, ax) in ev_b_start or (root_loc_path, ax) in keys_a for ax in (0, 1))

        def _eval_b_aligned(tb):
            ev = _eval_channels(fc_b, tb)
            if align_root:
                dx = ev.get((root_loc_path, 0), bx_0) - bx_0
                dy = ev.get((root_loc_path, 1), by_0) - by_0
                dz = ev.get((root_loc_path, 2), bz_0) - bz_0
                rx = ax_al + cos_y * dx - sin_y * dy
                ry = ay_al + sin_y * dx + cos_y * dy
                rz = az_al + dz
                # Unconditionally emit rotated (rx, ry) when root XY exists so single-axis clips rotate cleanly
                if has_root_xy:
                    ev[(root_loc_path, 0)] = rx
                    ev[(root_loc_path, 1)] = ry
                if (root_loc_path, 2) in ev or (root_loc_path, 2) in keys_a:
                    ev[(root_loc_path, 2)] = rz
                if (root_rot_path, 2) in ev:
                    ev[(root_rot_path, 2)] = ev[(root_rot_path, 2)] + dyaw
            return ev

        keys_b = {(fc.data_path, fc.array_index) for fc in fc_b}
        if align_root and has_root_xy:
            keys_b |= {(root_loc_path, 0), (root_loc_path, 1)}
        all_keys = sorted(keys_a | keys_b)
        quat_paths = sorted({dp for dp, _i in all_keys if dp.endswith(".rotation_quaternion")})
        quat_key_set = {(dp, i) for dp in quat_paths for i in range(4)}

        def _slerp_quat(qa, qb, alpha):
            dot = sum(qa[k] * qb[k] for k in range(4))
            if dot < 0.0:
                qb = [-v for v in qb]
                dot = -dot
            if dot > 0.9995:
                q = [qa[k] * (1.0 - alpha) + qb[k] * alpha for k in range(4)]
            else:
                th = math.acos(max(-1.0, min(1.0, dot)))
                s0, s1 = math.sin((1.0 - alpha) * th) / math.sin(th), math.sin(alpha * th) / math.sin(th)
                q = [qa[k] * s0 + qb[k] * s1 for k in range(4)]
            ln = math.sqrt(sum(v * v for v in q)) or 1.0
            return [v / ln for v in q]

        for f in range(out_start, out_end + 1):
            in_a = f <= out_start + dur_a
            in_b = (f >= b_start_global) if blend > 0 else (f > out_start + dur_a)
            ev_a = _eval_channels(fc_a, a0 + (f - out_start)) if in_a else None
            ev_b = _eval_b_aligned(b0 + (f - b_start_global)) if in_b else None
            if ev_a is not None and ev_b is not None:
                alpha = _smoothstep((f - b_start_global) / float(max(1, blend)))
                for qdp in quat_paths:
                    qa = [ev_a.get((qdp, i), 1.0 if i == 0 else 0.0) for i in range(4)]
                    qb = [ev_b.get((qdp, i), qa[i]) for i in range(4)]
                    q_out = _slerp_quat(qa, qb, alpha)
                    for i in range(4):
                        samples.setdefault((qdp, i), []).append((float(f), q_out[i]))
                for key in all_keys:
                    if key in quat_key_set:
                        continue
                    va = ev_a.get(key, ev_b.get(key, 0.0))
                    vb = ev_b.get(key, va)
                    if key[0].endswith(".rotation_euler"):
                        vb = va + ((vb - va + math.pi) % (2.0 * math.pi) - math.pi)
                    samples.setdefault(key, []).append((float(f), va * (1.0 - alpha) + vb * alpha))
            elif ev_a is not None:
                for key in all_keys:
                    if key in ev_a:
                        samples.setdefault(key, []).append((float(f), ev_a[key]))
            elif ev_b is not None:
                for key in all_keys:
                    if key in ev_b:
                        samples.setdefault(key, []).append((float(f), ev_b[key]))
        total_frames = out_end - out_start + 1

        # Measure real stitched seam error at the actual blend-entry boundary between emitted samples & A(t_align)
        emitted_at_seam = [
            dict(samples.get((root_loc_path, ax), ())).get(float(b_start_global), ev_a_align.get((root_loc_path, ax), 0.0))
            for ax in range(3)
        ]
        ev_b0_al = _eval_b_aligned(b0)
        target_b0 = [ev_b0_al.get((root_loc_path, ax), emitted_at_seam[ax]) for ax in range(3)]
        seam_d = math.sqrt(sum((emitted_at_seam[ax] - target_b0[ax]) ** 2 for ax in range(3)))
        seam_error_mm = round(seam_d * 1000.0, 4)

    out_name = p.get("output_action") or "Angelo_StitchedAction"
    out_act, out_slot, out_fcurves = _new_slotted_action(out_name, arm_obj)
    for (dp, idx), pts in samples.items():
        fc = out_fcurves.new(data_path=dp, index=idx)
        fc.keyframe_points.add(len(pts))
        if pts:
            fc.keyframe_points.foreach_set("co", [v for pair in pts for v in pair])
            for kp in fc.keyframe_points:
                kp.interpolation = "LINEAR"
        fc.update()

    had_ad = arm_obj.animation_data is not None
    ad = arm_obj.animation_data or arm_obj.animation_data_create()
    prev_act = ad.action
    prev_slot = getattr(ad, "action_slot", None)
    ad.action = out_act
    if out_slot is not None and hasattr(ad, "action_slot"):
        ad.action_slot = out_slot

    created_track_name = None
    if act_b is not None:
        trk = ad.nla_tracks.new()
        trk.name = f"Angelo_TimeEditor_{out_name}"
        created_track_name = trk.name
        trk.mute = True
        try:
            s_a = trk.strips.new(act_a.name, int(round(a0)), act_a)
            s_a.blend_type = "REPLACE"
            b0_g = int(round(a1)) - min(int(p["blend_frames"]), max(0, int(a1 - a0)))
            s_b = trk.strips.new(act_b.name, max(int(s_a.frame_end) + 1, b0_g), act_b)
            s_b.blend_type = "REPLACE"
        except Exception:
            pass

    if undo_journal is not None:
        arm_nm = arm_obj.name
        prev_act_nm = prev_act.name if prev_act is not None else None
        prev_slot_id = getattr(prev_slot, "identifier", None) if prev_slot is not None else None
        out_act_nm = out_act.name
        def _rb_te(nm=arm_nm, had=had_ad, pan=prev_act_nm, psi=prev_slot_id, oan=out_act_nm, tn=created_track_name):
            o = bpy.data.objects.get(nm)
            if o is not None:
                if not had:
                    o.animation_data_clear()
                elif o.animation_data is not None:
                    if tn:
                        tr = o.animation_data.nla_tracks.get(tn)
                        if tr is not None:
                            o.animation_data.nla_tracks.remove(tr)
                    pa = bpy.data.actions.get(pan) if pan else None
                    o.animation_data.action = pa
                    if pa is not None and psi and hasattr(o.animation_data, "action_slot") and hasattr(pa, "slots"):
                        try:
                            o.animation_data.action_slot = pa.slots.get(psi)
                        except Exception:
                            pass
            oa = bpy.data.actions.get(oan)
            if oa is not None:
                bpy.data.actions.remove(oa, do_unlink=True)
        undo_journal.append(_rb_te)

    return {
        "operation": op,
        "output_action": out_act.name,
        "channel_count": len(samples),
        "total_frames": total_frames,
        "seam_error_mm": seam_error_mm,
        "nla_track": created_track_name,
    }


def apply_time_editor_clips(context, operation):
    """Run clip-based non-linear Time Editor (queued on PREVIEW, executed on APPLY)."""
    p = operation["parameters"]
    scene = context.scene
    arm = _resolve_obj(context, scene, p["armature"])
    if arm is None:
        raise RefusalError(f"time_editor_clips: armature/object '{p['armature']}' not found", code="VALIDATION")
    if bpy.data.actions.get(p["clip_a_action"]) is None:
        raise RefusalError(f"time_editor_clips: clip_a_action '{p['clip_a_action']}' not found", code="VALIDATION")
    if p["operation"] in {"STITCH_ROOT_MOTION", "CROSSFADE"} and bpy.data.actions.get(p.get("clip_b_action") or "") is None:
        raise RefusalError(f"time_editor_clips: clip_b_action '{p.get('clip_b_action')}' not found", code="VALIDATION")
    if p["operation"] == "LAYER_CLIPS":
        fa = p.get("face_action") or ""
        ca = p.get("camera_action") or ""
        if not fa and not ca:
            raise RefusalError("time_editor_clips: LAYER_CLIPS requires face_action or camera_action", code="VALIDATION")
        if fa and bpy.data.actions.get(fa) is None:
            raise RefusalError(f"time_editor_clips: face_action '{fa}' not found", code="VALIDATION")
        if ca and bpy.data.actions.get(ca) is None:
            raise RefusalError(f"time_editor_clips: camera_action '{ca}' not found", code="VALIDATION")
        if p.get("face_mesh") and _resolve_obj(context, scene, p["face_mesh"]) is None:
            raise RefusalError(f"time_editor_clips: face_mesh '{p['face_mesh']}' not found", code="VALIDATION")
        if p.get("camera_object") and _resolve_obj(context, scene, p["camera_object"]) is None:
            raise RefusalError(f"time_editor_clips: camera_object '{p['camera_object']}' not found", code="VALIDATION")
    if hasattr(context, "track_id") and hasattr(context, "extras"):
        context.extras.setdefault("v300_time_editor", []).append(dict(p))
        _update_stage(context)
        return {"planned": True, "operation": p["operation"], "output_action": p["output_action"]}
    live_p = dict(p)
    if live_p.get("face_mesh"):
        fm = _resolve_obj(context, scene, live_p["face_mesh"])
        if fm is not None:
            live_p["face_mesh"] = fm.name
    if live_p.get("camera_object"):
        co = _resolve_obj(context, scene, live_p["camera_object"])
        if co is not None:
            live_p["camera_object"] = co.name
    res = execute_time_editor_live(scene, arm, live_p)
    _update_stage(context)
    return res
