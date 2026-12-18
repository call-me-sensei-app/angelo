# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Scene timing, active-slot location F-Curve lookup, and 3D Bezier handle projection helpers for Motion Trails."""

try:
    import bpy
except ImportError:
    bpy = None

from . import animator_path_timing_math as ptm, animator_sliders_core as sl_core, animator_tools_math as tmath


def _scene_fps(scene):
    render = getattr(scene, "render", None)
    fps = float(getattr(render, "fps", 24.0) or 24.0)
    fps_base = float(getattr(render, "fps_base", 1.0) or 1.0)
    return max(1e-3, fps / max(1e-6, fps_base))


def _scene_unit_scale(scene):
    us = getattr(scene, "unit_settings", None)
    scale = float(getattr(us, "scale_length", 1.0) or 1.0)
    return max(1e-9, scale)


def _restore_scene_frame(scene, orig_frame, orig_subframe, view_layer=None):
    try:
        scene.frame_set(int(orig_frame), subframe=float(orig_subframe))
    except TypeError:
        scene.frame_set(int(orig_frame))
    if view_layer is not None:
        view_layer.update()


def _escape_bone_rna_path(bone_name, prop):
    esc = bpy.utils.escape_identifier(bone_name) if (bpy is not None and hasattr(bpy.utils, "escape_identifier")) else str(bone_name).replace("\\", "\\\\").replace('"', '\\"')
    return f'pose.bones["{esc}"].{prop}'


def _strict_active_slot_fcurves(target_obj):
    """Return F-Curves strictly on ``target_obj``'s active Blender 5.3 layer & assigned slot (never another slot)."""
    if target_obj is None:
        return []
    ad = getattr(target_obj, "animation_data", None)
    if ad is None or ad.action is None:
        return []
    try:
        from . import anim_channels
        bag = anim_channels.channelbag(target_obj, ensure=False)
        if bag is not None and hasattr(bag, "fcurves"):
            return list(bag.fcurves)
        # If the action uses Blender 5.3 layers/slots and the assigned slot has no channelbag, it is genuinely empty.
        if getattr(ad.action, "layers", None) is not None and len(ad.action.layers) > 0:
            if getattr(ad, "action_slot", None) is not None:
                return []
    except Exception:
        pass
    return list(sl_core._active_slot_fcurves(target_obj))


def _active_location_fcurves(target_obj, bone_name="", *, include_locked=False):
    """Return ``{0: fc_x, 1: fc_y, 2: fc_z}`` for ``target_obj``'s active slot location channels."""
    if target_obj is None:
        return {}
    is_bone = target_obj.type == "ARMATURE" and bool(bone_name) and bone_name in target_obj.pose.bones
    if is_bone and target_obj.pose.bones[bone_name].bone.use_connect:
        return {}
    want_dp = _escape_bone_rna_path(bone_name, "location") if is_bone else "location"
    out = {}
    for fc in _strict_active_slot_fcurves(target_obj):
        if (fc.data_path or "") != want_dp:
            continue
        if not include_locked and (getattr(fc, "lock", False) or getattr(fc, "mute", False)):
            continue
        idx = int(fc.array_index)
        if 0 <= idx <= 2:
            out[idx] = fc
    return out


def _location_basis_to_world_3x3(target_obj, bone_name=""):
    """Return 3x3 matrix mapping local ``location`` delta to world-space delta at the current evaluated frame."""
    is_bone = target_obj.type == "ARMATURE" and bool(bone_name) and bone_name in target_obj.pose.bones
    if is_bone:
        pbone = target_obj.pose.bones[bone_name]
        w_mat = target_obj.matrix_world @ pbone.matrix
        b_mat = pbone.matrix_basis
    else:
        w_mat = target_obj.matrix_world
        b_mat = target_obj.matrix_basis
    m = (w_mat @ b_mat.inverted_safe()).to_3x3()
    return (
        (float(m[0][0]), float(m[0][1]), float(m[0][2])),
        (float(m[1][0]), float(m[1][1]), float(m[1][2])),
        (float(m[2][0]), float(m[2][1]), float(m[2][2])),
    )


def _index_fcurve_keys(fcurve):
    """Pre-index ``fcurve.keyframe_points`` by rounded integer frame for O(1) lookup."""
    by_frame = {}
    for i, kp in enumerate(fcurve.keyframe_points):
        kf = int(round(float(kp.co.x)))
        prev = by_frame.get(kf)
        if prev is None or abs(float(kp.co.x) - kf) < abs(float(prev[1].co.x) - kf):
            by_frame[kf] = (i, kp)
    return by_frame


def _find_keyframe_index(fcurve, frame, tol=0.25):
    best_i, best_d = None, float(tol) + 1e-6
    for i, kp in enumerate(fcurve.keyframe_points):
        d = abs(float(kp.co.x) - float(frame))
        if d <= best_d:
            best_i, best_d = i, d
    return best_i


def _collect_bezier_handles(loc_fcs, frame_basis_3x3, sample_by_frame, frame_start, frame_end, sorted_frames=()):
    """Project editable 3D Bezier in/out tangent handles using exact Blender segment interpolation rules.

    Blender determines segment ``[i-1 -> i]`` interpolation from ``keys[i-1].interpolation`` and segment
    ``[i -> i+1]`` interpolation from ``keys[i].interpolation``.
    """
    if not loc_fcs:
        return [], [], []

    fs_i, fe_i = int(frame_start), int(frame_end)
    indexed = {}
    candidate_frames = set()
    for axis, fc in loc_fcs.items():
        kps = fc.keyframe_points
        n_kps = len(kps)
        idx_map = _index_fcurve_keys(fc)
        indexed[axis] = (kps, n_kps, idx_map)
        for ki, kp in enumerate(kps):
            kf = int(round(float(kp.co.x)))
            if not (fs_i <= kf <= fe_i):
                continue
            left_ok = ki > 0 and kps[ki - 1].interpolation == "BEZIER"
            right_ok = (ki + 1 < n_kps) and kp.interpolation == "BEZIER"
            if left_ok or right_ok:
                candidate_frames.add(kf)
    if not candidate_frames:
        return [], [], []

    frame_idx_map = {int(f): idx for idx, f in enumerate(sorted_frames)}

    def _neighbor_tangent(f, side):
        idx = frame_idx_map.get(f)
        p0 = sample_by_frame.get(f)
        if idx is None or p0 is None or len(sorted_frames) < 2:
            return (0.0, 0.0, 0.0)
        if side == "LEFT" and idx > 0:
            p_nb = sample_by_frame.get(sorted_frames[idx - 1])
        elif side == "RIGHT" and idx + 1 < len(sorted_frames):
            p_nb = sample_by_frame.get(sorted_frames[idx + 1])
        else:
            p_nb = None
        if p_nb is None:
            return (0.0, 0.0, 0.0)
        dv = tmath._v_sub(p_nb, p0)
        ln = tmath._v_len(dv)
        if ln < 1e-6:
            return (0.0, 0.0, 0.0)
        # Subtle visual stub (25% of adjacent frame step, capped at 0.25 m) for zero-length flat handles.
        return tmath._v_scale(dv, min(0.25, max(0.06, ln * 0.45)) / ln)

    handles = []
    handle_lines = []
    handle_points = []
    for f in sorted(candidate_frames):
        knot_w = sample_by_frame.get(f)
        m3 = frame_basis_3x3.get(f)
        if knot_w is None or m3 is None:
            continue

        knot_loc = [0.0, 0.0, 0.0]
        hl_loc = [0.0, 0.0, 0.0]
        hr_loc = [0.0, 0.0, 0.0]
        has_left = False
        has_right = False
        left_axes = []
        right_axes = []
        handle_type_l = "FREE"
        handle_type_r = "FREE"
        for axis in range(3):
            entry = indexed.get(axis)
            if entry is None:
                continue
            kps, n_kps, idx_map = entry
            hit = idx_map.get(f)
            if hit is not None:
                ki, kp = hit
                knot_loc[axis] = float(kp.co.y)
                hl_loc[axis] = float(kp.handle_left.y)
                hr_loc[axis] = float(kp.handle_right.y)
                if ki > 0 and kps[ki - 1].interpolation == "BEZIER":
                    has_left = True
                    left_axes.append(axis)
                    handle_type_l = str(kp.handle_left_type)
                if ki + 1 < n_kps and kp.interpolation == "BEZIER":
                    has_right = True
                    right_axes.append(axis)
                    handle_type_r = str(kp.handle_right_type)
            else:
                val = float(loc_fcs[axis].evaluate(f))
                knot_loc[axis] = hl_loc[axis] = hr_loc[axis] = val

        for side, enabled, h_loc, h_axes, h_type in (
            ("LEFT", has_left, tuple(hl_loc), tuple(left_axes), handle_type_l),
            ("RIGHT", has_right, tuple(hr_loc), tuple(right_axes), handle_type_r),
        ):
            if not enabled:
                continue
            hw = ptm.project_bezier_handle_world(tuple(knot_loc), h_loc, m3, knot_w)
            rel_len = tmath._v_len(tmath._v_sub(hw, knot_w))
            collapsed = rel_len < 1e-4
            disp_hw = tmath._v_add(knot_w, _neighbor_tangent(f, side)) if collapsed else hw
            handles.append({
                "frame": int(f),
                "side": side,
                "knot_pos": knot_w,
                "handle_pos": hw,
                "display_pos": disp_hw,
                "collapsed": collapsed,
                "axes": h_axes,
                "handle_type": h_type,
            })
            if not collapsed or tmath._v_len(tmath._v_sub(disp_hw, knot_w)) > 1e-5:
                handle_lines.append(knot_w)
                handle_lines.append(disp_hw)
                handle_points.append(disp_hw)
    return handles, handle_lines, handle_points
