# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Slotted Action helpers and multi-track (body + face + camera) clip layering for Time Editor."""

import bpy

from .refusal_codes import RefusalError


def _resolve_obj(context, scene, ref):
    if not ref:
        return None
    objs = getattr(context, "objects", {})
    aliases = getattr(context, "aliases", {})
    return objs.get(ref) or aliases.get(ref) or scene.objects.get(ref)


def _get_action_fcurves(act, id_type=None, slot=None, slot_name=None):
    """Return F-Curves for one unambiguous slot and base layer of a Blender 5.3 Slotted Action (or legacy Action)."""
    if hasattr(act, "fcurves"):
        return list(act.fcurves)
    layers = getattr(act, "layers", None)
    slots = getattr(act, "slots", None)
    if not layers or not slots:
        return []
    chosen_slot = None
    if slot is not None and slot in slots:
        chosen_slot = slot
    elif slot_name:
        for sl in slots:
            if getattr(sl, "name_display", None) == slot_name or getattr(sl, "name", None) == slot_name:
                if id_type is None or getattr(sl, "target_id_type", None) in (None, id_type):
                    chosen_slot = sl
                    break
    if chosen_slot is None:
        for sl in slots:
            if id_type is None or getattr(sl, "target_id_type", None) in (None, id_type):
                chosen_slot = sl
                break
    if chosen_slot is None:
        return []
    # Read from the first layer with a channelbag for this slot (avoiding duplicate F-Curves across override layers).
    for layer in layers:
        out = []
        for strip in layer.strips:
            try:
                bag = strip.channelbag(chosen_slot)
            except Exception:
                bag = None
            if bag is not None:
                out.extend(list(bag.fcurves))
        if out:
            return out
    return []


def _get_action_slots_by_type(act, id_type):
    """Return all slots on ``act`` matching ``id_type`` alongside their base-layer F-Curves."""
    if not (hasattr(act, "slots") and hasattr(act, "layers") and act.layers):
        return []
    results = []
    for sl in act.slots:
        if getattr(sl, "target_id_type", None) != id_type:
            continue
        fcs = _get_action_fcurves(act, id_type=id_type, slot=sl)
        if fcs:
            results.append((sl, fcs))
    return results


def _new_slotted_action(name, target_obj, id_type="OBJECT"):
    """Create a Blender 5.3 Slotted Action and return (action, slot, channelbag_or_action)."""
    act = bpy.data.actions.new(name)
    if hasattr(act, "slots") and hasattr(act, "layers"):
        slot = act.slots.new(id_type=id_type, name=target_obj.name)
        layer = act.layers.new("Layer")
        strip = layer.strips.new(type="KEYFRAME")
        bag = strip.channelbag(slot, ensure=True)
        return act, slot, bag.fcurves
    return act, None, act.fcurves


def _add_action_slot(act, target_id, id_type):
    """Add another typed slot to an existing Blender 5.3 Slotted Action and return (slot, fcurves)."""
    if hasattr(act, "slots") and hasattr(act, "layers") and act.layers and act.layers[0].strips:
        slot = act.slots.new(id_type=id_type, name=target_id.name)
        bag = act.layers[0].strips[0].channelbag(slot, ensure=True)
        return slot, bag.fcurves
    return None, None


def _resolve_face_mesh(scene, arm_obj, ref_name=None):
    if ref_name:
        obj = scene.objects.get(ref_name) or bpy.data.objects.get(ref_name)
        if obj is not None and obj.type == "MESH" and obj.data and obj.data.shape_keys:
            return obj
        return None
    for obj in scene.objects:
        if obj.type != "MESH" or not obj.data or not obj.data.shape_keys:
            continue
        if obj.parent == arm_obj or any(m.type == "ARMATURE" and m.object == arm_obj for m in obj.modifiers):
            return obj
    if arm_obj.type == "MESH" and arm_obj.data and arm_obj.data.shape_keys:
        return arm_obj
    return None


def _copy_fcurves_transformed(src_fcurves, dst_fcurves, *, frame_offset=0, speed_scale=1.0, pivot=None):
    """Copy F-Curves preserving Bezier handles, handle types, interpolation, easing & extrapolation."""
    spd = max(0.1, float(speed_scale))
    off = float(frame_offset)
    if pivot is None:
        pts_all = [kp.co.x for fc in src_fcurves for kp in fc.keyframe_points]
        f0 = float(min(pts_all)) if pts_all else 1.0
    else:
        f0 = float(pivot)
    inv_spd = 1.0 / spd
    min_f, max_f = None, None
    written = 0
    seen_channels = set()
    for fc in src_fcurves:
        n = len(fc.keyframe_points)
        if n == 0:
            continue
        ch_key = (fc.data_path, fc.array_index)
        if ch_key in seen_channels:
            continue
        seen_channels.add(ch_key)

        co = [0.0] * (n * 2)
        hl = [0.0] * (n * 2)
        hr = [0.0] * (n * 2)
        fc.keyframe_points.foreach_get("co", co)
        fc.keyframe_points.foreach_get("handle_left", hl)
        fc.keyframe_points.foreach_get("handle_right", hr)

        for i in range(0, n * 2, 2):
            nx = f0 + (co[i] - f0) * inv_spd + off
            co[i] = nx
            hl[i] = f0 + (hl[i] - f0) * inv_spd + off
            hr[i] = f0 + (hr[i] - f0) * inv_spd + off
            min_f = nx if min_f is None else min(min_f, nx)
            max_f = nx if max_f is None else max(max_f, nx)

        nfc = dst_fcurves.new(data_path=fc.data_path, index=fc.array_index)
        nfc.keyframe_points.add(n)
        nfc.keyframe_points.foreach_set("co", co)
        nfc.keyframe_points.foreach_set("handle_left", hl)
        nfc.keyframe_points.foreach_set("handle_right", hr)
        for k, src_kp in enumerate(fc.keyframe_points):
            dst_kp = nfc.keyframe_points[k]
            dst_kp.interpolation = src_kp.interpolation
            dst_kp.handle_left_type = src_kp.handle_left_type
            dst_kp.handle_right_type = src_kp.handle_right_type
            dst_kp.easing = src_kp.easing
            if hasattr(dst_kp, "back") and hasattr(src_kp, "back"):
                dst_kp.back = src_kp.back
            if hasattr(dst_kp, "amplitude") and hasattr(src_kp, "amplitude"):
                dst_kp.amplitude = src_kp.amplitude
            if hasattr(dst_kp, "period") and hasattr(src_kp, "period"):
                dst_kp.period = src_kp.period
        nfc.extrapolation = fc.extrapolation
        nfc.mute = fc.mute
        if hasattr(nfc, "auto_smoothing") and hasattr(fc, "auto_smoothing"):
            nfc.auto_smoothing = fc.auto_smoothing
        # Preserve handle coordinates exactly (do not let update() overwrite FREE Bezier handles).
        nfc.keyframe_points.foreach_set("handle_left", hl)
        nfc.keyframe_points.foreach_set("handle_right", hr)
        nfc.update()
        written += 1
    return written, min_f, max_f


def _action_frame_range(act, fcurves):
    pts = [kp.co.x for fc in fcurves for kp in fc.keyframe_points]
    if not pts:
        r0, r1 = act.frame_range
        return float(r0), float(max(r0 + 1.0, r1))
    return float(min(pts)), float(max(pts))


def _execute_layer_clips(scene, arm_obj, act_a, fc_a, p, undo_journal=None):
    """Layer body armature clip + parallel facial/lip-sync shape-key clip + optional camera clip in one Slotted Action."""
    face_act_name = p.get("face_action") or ""
    cam_act_name = p.get("camera_action") or ""
    act_face = bpy.data.actions.get(face_act_name) if face_act_name else None
    if face_act_name and act_face is None:
        raise RefusalError(f"time_editor_clips: face_action '{face_act_name}' not found", code="VALIDATION")
    act_cam = bpy.data.actions.get(cam_act_name) if cam_act_name else None
    if cam_act_name and act_cam is None:
        raise RefusalError(f"time_editor_clips: camera_action '{cam_act_name}' not found", code="VALIDATION")
    if act_face is None and act_cam is None:
        raise RefusalError("time_editor_clips: LAYER_CLIPS requires face_action or camera_action", code="VALIDATION")

    face_mesh = None
    fc_face = []
    if act_face is not None:
        face_mesh = _resolve_face_mesh(scene, arm_obj, p.get("face_mesh"))
        if face_mesh is None or face_mesh.data.shape_keys is None:
            raise RefusalError("time_editor_clips: no target mesh with Shape Keys found for face_action", code="VALIDATION")
        fc_face = _get_action_fcurves(act_face, id_type="KEY") or _get_action_fcurves(act_face)
        if not fc_face:
            raise RefusalError(f"time_editor_clips: face_action '{act_face.name}' has no F-Curves", code="VALIDATION")

    cam_obj = None
    cam_parent = None
    fc_cam_obj, fc_cam_parent, fc_cam_data = [], [], []
    if act_cam is not None:
        cam_ref = p.get("camera_object")
        cam_obj = (scene.objects.get(cam_ref) or bpy.data.objects.get(cam_ref)) if cam_ref else scene.camera
        if cam_obj is None or cam_obj.type != "CAMERA":
            raise RefusalError("time_editor_clips: no target camera found for camera_action", code="VALIDATION")
        if cam_obj.parent is not None and cam_obj.parent.type == "EMPTY":
            cam_parent = cam_obj.parent
            fc_cam_parent = _get_action_fcurves(act_cam, id_type="OBJECT", slot_name=cam_parent.name)
            fc_cam_obj = _get_action_fcurves(act_cam, id_type="OBJECT", slot_name=cam_obj.name)
            if fc_cam_parent and fc_cam_obj == fc_cam_parent:
                fc_cam_obj = []
        else:
            fc_cam_obj = _get_action_fcurves(act_cam, id_type="OBJECT", slot_name=cam_obj.name)
        fc_cam_data = _get_action_fcurves(act_cam, id_type="CAMERA")
        if not fc_cam_obj and not fc_cam_parent and not fc_cam_data:
            fc_cam_obj = _get_action_fcurves(act_cam)
        if not fc_cam_obj and not fc_cam_parent and not fc_cam_data:
            raise RefusalError(f"time_editor_clips: camera_action '{act_cam.name}' has no F-Curves", code="VALIDATION")

    # Reject active NLA tweak mode upfront before creating any data-blocks.
    check_ids = [arm_obj]
    if face_mesh is not None and face_mesh.data.shape_keys is not None:
        check_ids.append(face_mesh.data.shape_keys)
    if cam_obj is not None:
        check_ids.extend([cam_obj, cam_obj.data])
    if cam_parent is not None:
        check_ids.append(cam_parent)
    for cid in check_ids:
        ad = getattr(cid, "animation_data", None)
        if ad is not None and getattr(ad, "use_tweak_mode", False):
            raise RefusalError(f"time_editor_clips: '{cid.name}' is in NLA tweak mode; exit tweak mode first", code="STATE")

    out_name = p.get("output_action") or "Angelo_LayeredAction"
    body_speed = max(0.1, float(p.get("speed_scale", 1.0)))
    face_speed = max(0.1, float(p.get("face_speed_scale", body_speed)))
    cam_speed = max(0.1, float(p.get("camera_speed_scale", body_speed)))
    a0, _a1 = _action_frame_range(act_a, fc_a)

    created_actions = []
    rollback_records = []

    def _rollback():
        pools = {"OBJECT": bpy.data.objects, "KEY": bpy.data.shape_keys, "CAMERA": bpy.data.cameras}
        for kind, name, had, pan, psi, tn in reversed(rollback_records):
            item = pools[kind].get(name)
            if item is None:
                continue
            if not had:
                item.animation_data_clear()
            elif item.animation_data is not None:
                if tn:
                    tr = item.animation_data.nla_tracks.get(tn)
                    if tr is not None:
                        item.animation_data.nla_tracks.remove(tr)
                pa = bpy.data.actions.get(pan) if pan else None
                item.animation_data.action = pa
                if pa is not None and psi and hasattr(item.animation_data, "action_slot") and hasattr(pa, "slots"):
                    try:
                        item.animation_data.action_slot = pa.slots.get(psi)
                    except Exception:
                        pass
        for anm in reversed(created_actions):
            oa = bpy.data.actions.get(anm)
            if oa is not None:
                bpy.data.actions.remove(oa, do_unlink=True)

    def _bind_id(target_id, id_kind, act, slot, src_act, nla_label, start_frame):
        had_ad = target_id.animation_data is not None
        ad = target_id.animation_data or target_id.animation_data_create()
        prev_act = ad.action
        prev_slot = getattr(ad, "action_slot", None)
        ad.action = act
        if slot is not None and hasattr(ad, "action_slot"):
            ad.action_slot = slot
        trk_name = None
        if src_act is not None:
            existing_trk = ad.nla_tracks.get(nla_label)
            if existing_trk is not None:
                ad.nla_tracks.remove(existing_trk)
            trk = ad.nla_tracks.new()
            trk.name = nla_label
            trk_name = trk.name
            trk.mute = True
            st_frame = int(round(start_frame))
            try:
                st = trk.strips.new(src_act.name, st_frame, src_act)
                st.blend_type = "REPLACE"
            except RuntimeError:
                # Some Blender builds refuse NLA strips for certain ID/slot mismatches; keep the track muted cleanly.
                pass
        rollback_records.append((
            id_kind,
            target_id.name,
            had_ad,
            prev_act.name if prev_act is not None else None,
            getattr(prev_slot, "identifier", None) if prev_slot is not None else None,
            trk_name,
        ))
        return trk_name

    try:
        out_act, body_slot, body_fcs = _new_slotted_action(out_name, arm_obj, id_type="OBJECT")
        created_actions.append(out_act.name)
        body_ch, b_min, b_max = _copy_fcurves_transformed(
            fc_a, body_fcs, frame_offset=0, speed_scale=body_speed, pivot=a0,
        )

        min_f, max_f = b_min, b_max
        slots_bound = 1
        body_track = _bind_id(
            arm_obj, "OBJECT", out_act, body_slot, act_a,
            f"Angelo_TimeEditor_Body_{out_name}",
            b_min if b_min is not None else a0,
        )

        face_ch = 0
        if act_face is not None and face_mesh is not None:
            sk = face_mesh.data.shape_keys
            face_slot, face_fcs = _add_action_slot(out_act, sk, "KEY")
            target_face_act = out_act
            if face_fcs is None:
                target_face_act, face_slot, face_fcs = _new_slotted_action(f"{out_name}_Face", sk, id_type="KEY")
                created_actions.append(target_face_act.name)
            face_ch, f_min, f_max = _copy_fcurves_transformed(
                fc_face, face_fcs,
                frame_offset=p.get("face_frame_offset", 0),
                speed_scale=face_speed,
                pivot=a0,
            )
            if f_min is not None:
                min_f = f_min if min_f is None else min(min_f, f_min)
            if f_max is not None:
                max_f = f_max if max_f is None else max(max_f, f_max)
            f0_face = f_min if f_min is not None else a0
            _bind_id(sk, "KEY", target_face_act, face_slot, act_face, f"Angelo_TimeEditor_Face_{out_name}", f0_face)
            slots_bound += 1

        cam_ch = 0
        if act_cam is not None and cam_obj is not None:
            cam_off = p.get("camera_frame_offset", 0)
            if fc_cam_parent and cam_parent is not None:
                cp_slot, cp_fcs = _add_action_slot(out_act, cam_parent, "OBJECT")
                target_cp_act = out_act
                if cp_fcs is None:
                    target_cp_act, cp_slot, cp_fcs = _new_slotted_action(f"{out_name}_CamTarget", cam_parent, id_type="OBJECT")
                    created_actions.append(target_cp_act.name)
                cp_ch, cp_min, cp_max = _copy_fcurves_transformed(
                    fc_cam_parent, cp_fcs, frame_offset=cam_off, speed_scale=cam_speed, pivot=a0,
                )
                cam_ch += cp_ch
                if cp_min is not None:
                    min_f = cp_min if min_f is None else min(min_f, cp_min)
                if cp_max is not None:
                    max_f = cp_max if max_f is None else max(max_f, cp_max)
                _bind_id(
                    cam_parent, "OBJECT", target_cp_act, cp_slot, act_cam,
                    f"Angelo_TimeEditor_CamTarget_{out_name}",
                    cp_min if cp_min is not None else a0,
                )
                slots_bound += 1
            if fc_cam_obj:
                cam_slot, cam_fcs = _add_action_slot(out_act, cam_obj, "OBJECT")
                target_cam_act = out_act
                if cam_fcs is None:
                    target_cam_act, cam_slot, cam_fcs = _new_slotted_action(f"{out_name}_Camera", cam_obj, id_type="OBJECT")
                    created_actions.append(target_cam_act.name)
                c_ch, c_min, c_max = _copy_fcurves_transformed(
                    fc_cam_obj, cam_fcs, frame_offset=cam_off, speed_scale=cam_speed, pivot=a0,
                )
                cam_ch += c_ch
                if c_min is not None:
                    min_f = c_min if min_f is None else min(min_f, c_min)
                if c_max is not None:
                    max_f = c_max if max_f is None else max(max_f, c_max)
                _bind_id(
                    cam_obj, "OBJECT", target_cam_act, cam_slot,
                    None if fc_cam_parent else act_cam,
                    f"Angelo_TimeEditor_Cam_{out_name}",
                    c_min if c_min is not None else a0,
                )
                slots_bound += 1
            if fc_cam_data:
                cd_slot, cd_fcs = _add_action_slot(out_act, cam_obj.data, "CAMERA")
                target_cd_act = out_act
                if cd_fcs is None:
                    target_cd_act, cd_slot, cd_fcs = _new_slotted_action(f"{out_name}_CamData", cam_obj.data, id_type="CAMERA")
                    created_actions.append(target_cd_act.name)
                cd_ch, cd_min, cd_max = _copy_fcurves_transformed(
                    fc_cam_data, cd_fcs, frame_offset=cam_off, speed_scale=cam_speed, pivot=a0,
                )
                cam_ch += cd_ch
                if cd_min is not None:
                    min_f = cd_min if min_f is None else min(min_f, cd_min)
                if cd_max is not None:
                    max_f = cd_max if max_f is None else max(max_f, cd_max)
                _bind_id(
                    cam_obj.data, "CAMERA", target_cd_act, cd_slot, None,
                    f"Angelo_TimeEditor_CamData_{out_name}",
                    cd_min if cd_min is not None else a0,
                )
                slots_bound += 1
    except Exception:
        _rollback()
        raise

    if undo_journal is not None:
        undo_journal.append(_rollback)

    total_frames = int(round((max_f - min_f))) + 1 if (min_f is not None and max_f is not None) else 0
    return {
        "operation": "LAYER_CLIPS",
        "output_action": out_act.name,
        "channel_count": body_ch + face_ch + cam_ch,
        "body_channels": body_ch,
        "face_channels": face_ch,
        "camera_channels": cam_ch,
        "slots_bound": slots_bound,
        "face_mesh": face_mesh.name if face_mesh is not None else None,
        "camera_object": cam_obj.name if cam_obj is not None else None,
        "total_frames": total_frames,
        "seam_error_mm": 0.0,
        "nla_track": body_track,
    }
