# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Motion-trail sampling, 3D Bezier handle & knot nudging, 3D Speed Ghost capture, and 2D Rig Picker data."""

try:
    import bpy
    from mathutils import Vector
except ImportError:
    bpy = Vector = None

from . import animator_path_timing_math as ptm, animator_sliders_core as sl_core, animator_tools_math as tmath  # noqa: F401
from .animator_pack_spec import RIG_PICKER_PROP, filter_bones_by_mask, project_rig_picker_layout  # noqa: F401
from .animator_trails_fcurves import (  # noqa: F401
    _active_location_fcurves, _collect_bezier_handles, _escape_bone_rna_path, _find_keyframe_index,
    _index_fcurve_keys, _location_basis_to_world_3x3, _restore_scene_frame, _scene_fps, _scene_unit_scale,
    _strict_active_slot_fcurves,
)
from .animator_trails_ghost_capture import (  # noqa: F401
    _ceil_stride, _inactive_ik_bones, _picker_bone_roles, _select_ghost_edges, build_rig_picker_data,
    capture_mesh_ghosts, read_rig_picker_data, read_rig_picker_mask, resolve_ghost_frame_list, select_picker_bone,
)


def sample_bone_motion_trail(
    scene, target_obj, bone_name="", frame_start=1, frame_end=24, view_layer=None, space="WORLD", camera_obj=None,
):
    """Sample world/camera-space 3D motion trail positions, physical m/s speeds, velocity colors, knots & Bezier handles."""
    if target_obj is None:
        raise ValueError("Motion trail requires a target object")
    vl = view_layer or scene.view_layers[0]
    orig_frame = int(scene.frame_current)
    orig_subframe = float(getattr(scene, "frame_subframe", 0.0))
    is_bone = target_obj.type == "ARMATURE" and bool(bone_name) and bone_name in target_obj.pose.bones
    space_u = str(space or "WORLD").upper()
    cam = camera_obj if camera_obj is not None else getattr(scene, "camera", None)
    if space_u == "CAMERA" and cam is None:
        raise ValueError("Camera-space motion arc requires an active scene camera")

    key_frames = set()
    loc_fcs = _active_location_fcurves(target_obj, bone_name=bone_name if is_bone else "")
    ad = getattr(target_obj, "animation_data", None)
    if ad is not None and ad.action is not None:
        bone_prefix = _escape_bone_rna_path(bone_name, "") if is_bone else ""
        for fc in _strict_active_slot_fcurves(target_obj):
            dp = fc.data_path or ""
            if (is_bone and dp.startswith(bone_prefix)) or (not is_bone and dp == "location"):
                for kp in fc.keyframe_points:
                    kf = int(round(float(kp.co.x)))
                    if int(frame_start) <= kf <= int(frame_end):
                        key_frames.add(kf)

    cam_now = cam.matrix_world.copy() if (space_u == "CAMERA" and cam is not None) else None
    cam_now_inv = cam_now.inverted_safe() if cam_now is not None else None
    samples = []
    world_samples = []
    frame_basis_3x3 = {}
    cam_invs = {}
    cam_disp_to_world = {}
    try:
        for f in range(int(frame_start), int(frame_end) + 1):
            scene.frame_set(f)
            vl.update()
            if is_bone:
                pbone = target_obj.pose.bones[bone_name]
                w_pos = (target_obj.matrix_world @ pbone.matrix).translation.copy()
            else:
                w_pos = target_obj.matrix_world.translation.copy()
            world_samples.append((f, (float(w_pos.x), float(w_pos.y), float(w_pos.z))))
            pos = w_pos
            if space_u == "CAMERA" and cam is not None and cam_now is not None:
                c_f = cam.matrix_world.copy()
                c_inv = c_f.inverted_safe()
                pos = cam_now @ (c_inv @ w_pos)
                if f in key_frames:
                    cam_invs[f] = c_inv
                    # Inverse linear map from displayed camera space back to world space at frame f.
                    m3_inv = (c_f @ cam_now_inv).to_3x3()
                    cam_disp_to_world[f] = (
                        (float(m3_inv[0][0]), float(m3_inv[0][1]), float(m3_inv[0][2])),
                        (float(m3_inv[1][0]), float(m3_inv[1][1]), float(m3_inv[1][2])),
                        (float(m3_inv[2][0]), float(m3_inv[2][1]), float(m3_inv[2][2])),
                    )
            samples.append((f, (float(pos.x), float(pos.y), float(pos.z))))
            if f in key_frames and loc_fcs:
                frame_basis_3x3[f] = _location_basis_to_world_3x3(target_obj, bone_name=bone_name if is_bone else "")
    finally:
        _restore_scene_frame(scene, orig_frame, orig_subframe, vl)

    fps = _scene_fps(scene)
    unit_scale = _scene_unit_scale(scene)
    speed_info = ptm.compute_frame_speeds_mps(world_samples, fps=fps, unit_scale=unit_scale)
    speeds_mps = speed_info["speeds_mps"]
    seg_speeds = speed_info["segment_speeds_mps"]
    s_min, s_max, s_avg = speed_info["min_mps"], speed_info["max_mps"], speed_info["avg_mps"]
    spd_by_frame = dict(speeds_mps)

    # Consistent physical-speed colors on both trail segments and badges.
    lines = []
    colors = []
    for idx in range(len(samples) - 1):
        lines.append(samples[idx][1])
        lines.append(samples[idx + 1][1])
        seg_s = seg_speeds[idx] if idx < len(seg_speeds) else s_avg
        col = ptm.velocity_rgba(seg_s, s_min, s_max, alpha=0.95, s_avg=s_avg)
        colors.append(col)
        colors.append(col)
    beads = [pos for _f, pos in samples]
    knots = [pos for f, pos in samples if f in key_frames]

    label_idxs = ptm.select_speed_label_indices(
        samples, speeds_mps, knot_frames=key_frames, max_labels=14, preserve_priority=True,
    )
    speed_labels = [
        {
            "frame": int(samples[i][0]),
            "pos": samples[i][1],
            "speed_mps": float(spd_by_frame.get(int(samples[i][0]), 0.0)),
            "is_knot": int(samples[i][0]) in key_frames,
            "color": ptm.velocity_rgba(
                spd_by_frame.get(int(samples[i][0]), 0.0), s_min, s_max, alpha=0.95, s_avg=s_avg,
            ),
        }
        for i in label_idxs
    ]

    sample_by_frame = dict(world_samples)
    sorted_frames = [f for f, _p in world_samples]
    trail_handles, handle_lines, handle_points = _collect_bezier_handles(
        loc_fcs, frame_basis_3x3, sample_by_frame, frame_start, frame_end, sorted_frames=sorted_frames,
    )
    if space_u == "CAMERA" and cam_now is not None and trail_handles:
        cam_handles, cam_hlines, cam_hpts = [], [], []
        disp_by_frame = dict(samples)
        for h in trail_handles:
            f = h["frame"]
            c_inv = cam_invs.get(f)
            kp_disp = disp_by_frame.get(f, h["knot_pos"])
            if c_inv is not None:
                hv = cam_now @ (c_inv @ Vector(h["handle_pos"]))
                dv = cam_now @ (c_inv @ Vector(h["display_pos"]))
                hp_disp = (float(hv.x), float(hv.y), float(hv.z))
                dp_disp = (float(dv.x), float(dv.y), float(dv.z))
            else:
                hp_disp = h["handle_pos"]
                dp_disp = h["display_pos"]
            cam_handles.append({
                **h,
                "knot_pos": kp_disp,
                "handle_pos": hp_disp,
                "display_pos": dp_disp,
            })
            if not h["collapsed"] or tmath._v_len(tmath._v_sub(dp_disp, kp_disp)) > 1e-5:
                cam_hlines.extend((kp_disp, dp_disp))
                cam_hpts.append(dp_disp)
        trail_handles, handle_lines, handle_points = cam_handles, cam_hlines, cam_hpts

    return {
        "target": target_obj.name,
        "bone_name": bone_name if is_bone else "",
        "space": space_u,
        "samples": samples,
        "world_samples": world_samples,
        "knot_frames": sorted(key_frames),
        "trail_lines": lines,
        "trail_colors": colors,
        "trail_beads": beads,
        "trail_knots": knots,
        "speeds_mps": speeds_mps,
        "speed_stats": {
            "min_mps": speed_info["min_mps"],
            "max_mps": speed_info["max_mps"],
            "avg_mps": speed_info["avg_mps"],
            "peak_frame": speed_info["peak_frame"],
            "total_distance_m": speed_info["total_distance_m"],
            "fps": speed_info["fps"],
            "unit_scale": speed_info["unit_scale"],
        },
        "speed_labels": speed_labels,
        "trail_handles": trail_handles,
        "trail_handle_lines": handle_lines,
        "trail_handle_points": handle_points,
        "cam_disp_to_world": cam_disp_to_world,
    }


def nudge_motion_trail_bezier_handle(
    scene, target_obj, frame, side, delta_world_xyz, bone_name="", view_layer=None, aligned=False,
):
    """Edit a keyframe's 3D Bezier tangent handle (``LEFT`` or ``RIGHT``) directly in world space."""
    if target_obj is None:
        raise ValueError("Bezier handle editing requires a target object")
    side_u = str(side or "RIGHT").upper()
    if side_u not in ("LEFT", "RIGHT"):
        raise ValueError(f"Unsupported Bezier handle side: {side!r}")
    vl = view_layer or scene.view_layers[0]
    orig_frame = int(scene.frame_current)
    orig_subframe = float(getattr(scene, "frame_subframe", 0.0))
    is_bone = target_obj.type == "ARMATURE" and bool(bone_name) and bone_name in target_obj.pose.bones
    loc_fcs = _active_location_fcurves(target_obj, bone_name=bone_name if is_bone else "")
    if not loc_fcs:
        raise ValueError("Target has no unlocked editable location F-Curves for 3D Bezier handle editing")

    delta_w = (float(delta_world_xyz[0]), float(delta_world_xyz[1]), float(delta_world_xyz[2]))
    channels_updated = 0
    axes_without_key = []
    try:
        scene.frame_set(int(frame))
        vl.update()
        m3 = _location_basis_to_world_3x3(target_obj, bone_name=bone_name if is_bone else "")
        delta_loc = ptm.world_delta_to_local_3d(delta_w, m3)

        knot_loc = [0.0, 0.0, 0.0]
        handle_loc = [0.0, 0.0, 0.0]
        for axis in range(3):
            fc = loc_fcs.get(axis)
            if fc is None:
                axes_without_key.append(axis)
                continue
            kps = fc.keyframe_points
            ki = _find_keyframe_index(fc, frame)
            if ki is None:
                val = float(fc.evaluate(frame))
                knot_loc[axis] = handle_loc[axis] = val
                axes_without_key.append(axis)
                continue
            kp = kps[ki]
            knot_loc[axis] = float(kp.co.y)
            # Only mutate axes whose segment actually allows editing on this side.
            if side_u == "LEFT":
                if ki == 0:
                    handle_loc[axis] = float(kp.handle_left.y)
                    continue
                if kps[ki - 1].interpolation != "BEZIER":
                    if abs(delta_loc[axis]) <= 1e-8:
                        handle_loc[axis] = float(kp.handle_left.y)
                        continue
                    kps[ki - 1].interpolation = "BEZIER"
            else:
                if ki + 1 >= len(kps):
                    handle_loc[axis] = float(kp.handle_right.y)
                    continue
                if kp.interpolation != "BEZIER":
                    if abs(delta_loc[axis]) <= 1e-8:
                        handle_loc[axis] = float(kp.handle_right.y)
                        continue
                    kp.interpolation = "BEZIER"

            if abs(delta_loc[axis]) <= 1e-8:
                handle_loc[axis] = float(kp.handle_left.y if side_u == "LEFT" else kp.handle_right.y)
                continue

            hlx, hly = float(kp.handle_left.x), float(kp.handle_left.y)
            hrx, hry = float(kp.handle_right.x), float(kp.handle_right.y)
            orig_hlt = str(kp.handle_left_type)
            orig_hrt = str(kp.handle_right_type)

            # Freeze coordinates first before switching handle types so automatic handles never jump.
            kp.handle_left_type = "FREE"
            kp.handle_right_type = "FREE"
            kp.handle_left.x, kp.handle_left.y = hlx, hly
            kp.handle_right.x, kp.handle_right.y = hrx, hry

            if side_u == "LEFT":
                kp.handle_left.y = hly + delta_loc[axis]
                if aligned:
                    dx_l = abs(float(kp.co.x) - hlx)
                    dx_r = abs(hrx - float(kp.co.x))
                    if dx_l > 1e-4:
                        kp.handle_right.y = float(kp.co.y) - (kp.handle_left.y - float(kp.co.y)) * (dx_r / dx_l)
                    kp.handle_left_type = "ALIGNED"
                    kp.handle_right_type = "ALIGNED"
                else:
                    if orig_hrt in ("FREE", "ALIGNED", "VECTOR"):
                        kp.handle_right_type = orig_hrt
                handle_loc[axis] = float(kp.handle_left.y)
            else:
                kp.handle_right.y = hry + delta_loc[axis]
                if aligned:
                    dx_r = abs(hrx - float(kp.co.x))
                    dx_l = abs(float(kp.co.x) - hlx)
                    if dx_r > 1e-4:
                        kp.handle_left.y = float(kp.co.y) - (kp.handle_right.y - float(kp.co.y)) * (dx_l / dx_r)
                    kp.handle_left_type = "ALIGNED"
                    kp.handle_right_type = "ALIGNED"
                else:
                    if orig_hlt in ("FREE", "ALIGNED", "VECTOR"):
                        kp.handle_left_type = orig_hlt
                handle_loc[axis] = float(kp.handle_right.y)
            fc.update()
            channels_updated += 1

        if channels_updated == 0:
            raise ValueError(f"No editable Bezier location keyframe found at frame {int(frame)} ({side_u})")

        vl.update()
        if is_bone:
            kw = (target_obj.matrix_world @ target_obj.pose.bones[bone_name].matrix).translation
        else:
            kw = target_obj.matrix_world.translation
        new_hw = ptm.project_bezier_handle_world(
            tuple(knot_loc), tuple(handle_loc), m3, (float(kw.x), float(kw.y), float(kw.z)),
        )
    finally:
        _restore_scene_frame(scene, orig_frame, orig_subframe, vl)

    out = {
        "frame": int(frame),
        "side": side_u,
        "aligned": bool(aligned),
        "channels_updated": channels_updated,
        "new_handle_world_pos": [round(float(new_hw[0]), 5), round(float(new_hw[1]), 5), round(float(new_hw[2]), 5)],
    }
    if axes_without_key:
        out["axes_without_key"] = axes_without_key
    return out


def nudge_motion_trail_keyframe(scene, target_obj, frame, delta_world_xyz, bone_name="", view_layer=None):
    """Directly edit a 3D motion-trail knot at ``frame`` by ``delta_world_xyz`` and re-key it (rotates parent for connected FK)."""
    vl = view_layer or scene.view_layers[0]
    orig_frame = int(scene.frame_current)
    orig_subframe = float(getattr(scene, "frame_subframe", 0.0))
    delta = Vector((float(delta_world_xyz[0]), float(delta_world_xyz[1]), float(delta_world_xyz[2])))
    rotated_parent = ""
    try:
        scene.frame_set(int(frame))
        vl.update()
        if target_obj.type == "ARMATURE" and bone_name and bone_name in target_obj.pose.bones:
            pbone = target_obj.pose.bones[bone_name]
            if pbone.bone.use_connect:
                parent = pbone.parent
                if parent is None:
                    raise ValueError(f"Connected bone {bone_name!r} has no parent bone to rotate")
                p_head_w = target_obj.matrix_world @ parent.head
                cur_w = target_obj.matrix_world @ pbone.head
                v0, v1 = cur_w - p_head_w, (cur_w + delta) - p_head_w
                if v0.length > 1e-6 and v1.length > 1e-6:
                    dq_w = v0.normalized().rotation_difference(v1.normalized())
                    rot_w = (target_obj.matrix_world @ parent.matrix).to_3x3()
                    q_loc = (rot_w.inverted_safe() @ dq_w.to_matrix() @ rot_w).to_quaternion()
                    from . import puppet_pose_helpers as _ph
                    _ph._write_local_quat(parent, _ph._read_local_quat(parent) @ q_loc)
                    vl.update()
                    rprop = (
                        "rotation_quaternion" if parent.rotation_mode == "QUATERNION"
                        else ("rotation_axis_angle" if parent.rotation_mode == "AXIS_ANGLE" else "rotation_euler")
                    )
                    parent.keyframe_insert(data_path=rprop, frame=int(frame))
                    rotated_parent = parent.name
                new_world = (target_obj.matrix_world @ pbone.matrix).translation.copy()
            else:
                world_mat = (target_obj.matrix_world @ pbone.matrix).copy()
                want_world = world_mat.copy()
                want_world.translation += delta
                pbone.matrix_basis = pbone.matrix_basis.copy() @ world_mat.inverted_safe() @ want_world
                vl.update()
                pbone.keyframe_insert(data_path="location", frame=int(frame))
                new_world = (target_obj.matrix_world @ pbone.matrix).translation.copy()
        else:
            m3 = _location_basis_to_world_3x3(target_obj)
            dloc = ptm.world_delta_to_local_3d((float(delta.x), float(delta.y), float(delta.z)), m3)
            target_obj.location = target_obj.location + Vector(dloc)
            vl.update()
            target_obj.keyframe_insert(data_path="location", frame=int(frame))
            new_world = target_obj.matrix_world.translation.copy()
    finally:
        _restore_scene_frame(scene, orig_frame, orig_subframe, vl)
    out = {
        "frame": int(frame),
        "new_world_pos": [round(float(new_world.x), 5), round(float(new_world.y), 5), round(float(new_world.z), 5)],
    }
    if rotated_parent:
        out["rotated_parent"] = rotated_parent
    return out
