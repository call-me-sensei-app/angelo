# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""VMD morph/facial and YXZ orbit-camera track import helpers."""

import math

import bpy
from mathutils import Euler, Vector

from . import vmd_format
from .vmd_helpers import (
    VmdImportError,
    _add_slot_to_action,
    _adopt_action,
    _build_morph_lookup,
    _new_slotted_action_for_id,
    _write_fcurve_bulk,
    mmd_to_blender_vec,
)


def _mmd_camera_orbit_params(entry, scale):
    """Convert one VMD camera keyframe to orbit rig values: ``(target_loc, target_euler_yxz, cam_y, lens_mm, ortho_scale, ortho)``."""
    target = mmd_to_blender_vec(entry["location"], scale)
    rx, ry, rz = (float(entry["rotation"][0]), float(entry["rotation"][1]), float(entry["rotation"][2]))
    # Target Empty uses YXZ Euler (R_z(-ry) @ R_x(rx) @ R_y(-rz)):
    # child Camera sits at (0, dist * scale, 0) with local rotation (pi/2, 0, 0) looking along +Y.
    target_rot = Euler((rx, -rz, -ry), "YXZ")
    cam_y = float(entry["distance"]) * scale
    fov_deg = max(1.0, min(175.0, float(entry.get("fov", 30))))
    sensor_h = 24.0
    half_tan = math.tan(math.radians(fov_deg) * 0.5)
    lens_mm = sensor_h / (2.0 * half_tan)
    ortho_scale = max(0.01, abs(cam_y) * 2.0 * half_tan)
    return target, target_rot, cam_y, lens_mm, ortho_scale, bool(entry.get("orthographic", False))


def _mmd_camera_to_blender(entry, scale):
    """Convert one VMD camera keyframe directly into world camera ``(location, euler_yxz, lens_mm)``."""
    target, target_rot, cam_y, lens_mm, _os, _ortho = _mmd_camera_orbit_params(entry, scale)
    t_mat = target_rot.to_matrix()
    cam_loc = target + (t_mat @ Vector((0.0, cam_y, 0.0)))
    cam_rot_mat = t_mat @ Euler((math.pi * 0.5, 0.0, 0.0), "XYZ").to_matrix()
    return cam_loc, cam_rot_mat.to_euler("YXZ"), lens_mm


def _import_vmd_morphs(
    data, mesh_obj, stem, offset, time_scale, max_frame,
    created_actions, rollback_records, stashed_actions,
):
    morphs_matched = 0
    morphs_unmatched = set()
    face_action_name = None
    morph_lookup = _build_morph_lookup(mesh_obj)
    by_morph = {}
    for rec in data["morphs"]:
        raw_name = rec["name"]
        target_kb = morph_lookup.get(raw_name) or morph_lookup.get(raw_name.lower())
        if target_kb is None:
            morphs_unmatched.add(raw_name)
            continue
        by_morph.setdefault(target_kb, []).append(rec)

    if by_morph:
        sk = mesh_obj.data.shape_keys
        act_face, slot_face, fcs_face = _new_slotted_action_for_id(f"{stem}_Face", sk, "KEY")
        created_actions.append(act_face.name)
        face_action_name = act_face.name
        for kname, recs in by_morph.items():
            dedup = {}
            for r in recs:
                dedup[int(r["frame"])] = float(r["weight"])
            ordered = sorted(dedup.items())
            kb = sk.key_blocks.get(kname)
            pts = []
            for fr_raw, w in ordered:
                fr = float(fr_raw) * time_scale + offset
                max_frame = max(max_frame, int(round(fr)))
                val = max(-10.0, min(10.0, w))
                if kb is not None:
                    if val < kb.slider_min:
                        kb.slider_min = max(-10.0, val)
                    if val > kb.slider_max:
                        kb.slider_max = min(10.0, val)
                pts.append((fr, val))
            dp = f'key_blocks["{bpy.utils.escape_identifier(kname)}"].value'
            _write_fcurve_bulk(fcs_face, dp, 0, pts, curves=None, default_interp="LINEAR")
            morphs_matched += 1
        _adopt_action(
            sk, "KEY", act_face, slot_face,
            rollback_records=rollback_records, stashed=stashed_actions,
        )
    return face_action_name, morphs_matched, morphs_unmatched, max_frame


def _import_vmd_camera(
    context, scene, data, cam_obj, stem, scale, offset, time_scale, max_frame,
    set_active_camera, created_actions, created_objects, created_cameras,
    rollback_records, stashed_actions,
):
    cam_target_obj = None
    camera_action_name = None
    collection = context.collection or scene.collection
    use_orbit_rig = (cam_obj is None)
    if use_orbit_rig:
        cam_target_obj = bpy.data.objects.new(f"{stem}_CameraTarget", None)
        cam_target_obj.empty_display_type = "PLAIN_AXES"
        cam_target_obj.empty_display_size = 0.25
        cam_target_obj.rotation_mode = "YXZ"
        collection.objects.link(cam_target_obj)
        created_objects.append(cam_target_obj)

        cam_data = bpy.data.cameras.new(f"{stem}_CameraData")
        created_cameras.append(cam_data)
        cam_obj = bpy.data.objects.new(f"{stem}_Camera", cam_data)
        collection.objects.link(cam_obj)
        created_objects.append(cam_obj)
        cam_obj.parent = cam_target_obj
        cam_obj.rotation_mode = "XYZ"
        cam_obj.rotation_euler = (math.pi * 0.5, 0.0, 0.0)
        if scene.camera is None or set_active_camera:
            scene.camera = cam_obj
    elif cam_obj.type != "CAMERA":
        raise VmdImportError(f"Camera target '{cam_obj.name}' is not a CAMERA object.")

    cam_obj.data.sensor_fit = "VERTICAL"
    cam_obj.data.sensor_height = 24.0

    dedup_cam = {}
    for rec in data["cameras"]:
        dedup_cam[int(rec["frame"])] = rec
    ordered_cam = [dedup_cam[f] for f in sorted(dedup_cam)]
    any_ortho = any(bool(r.get("orthographic", False)) for r in ordered_cam)
    if any_ortho and all(bool(r.get("orthographic", False)) for r in ordered_cam):
        cam_obj.data.type = "ORTHO"
    else:
        cam_obj.data.type = "PERSP"

    if use_orbit_rig and cam_target_obj is not None:
        act_cam, slot_target, fcs_target = _new_slotted_action_for_id(f"{stem}_Camera", cam_target_obj, "OBJECT")
        created_actions.append(act_cam.name)
        camera_action_name = act_cam.name

        t_loc_pts = [[], [], []]
        t_rot_pts = [[], [], []]
        dist_pts = []
        lens_pts = []
        ortho_pts = []
        curves_loc = [[], [], []]
        curves_rot = []
        curves_dist = []
        curves_fov = []

        for rec in ordered_cam:
            fr = float(rec["frame"]) * time_scale + offset
            max_frame = max(max_frame, int(round(fr)))
            t_loc, t_rot, cam_y, lens_mm, o_scale, _ortho = _mmd_camera_orbit_params(rec, scale)
            interp = rec.get("interp") or vmd_format.DEFAULT_CAMERA_INTERP
            loc_interps = (interp[0], interp[2], interp[1])
            for ax in range(3):
                t_loc_pts[ax].append((fr, float(t_loc[ax])))
                t_rot_pts[ax].append((fr, float(t_rot[ax])))
                curves_loc[ax].append(loc_interps[ax])
            curves_rot.append(interp[3])
            dist_pts.append((fr, float(cam_y)))
            curves_dist.append(interp[4])
            lens_pts.append((fr, float(lens_mm)))
            ortho_pts.append((fr, float(o_scale)))
            curves_fov.append(interp[5])

        for ax in range(3):
            _write_fcurve_bulk(fcs_target, "location", ax, t_loc_pts[ax], curves=curves_loc[ax])
            _write_fcurve_bulk(fcs_target, "rotation_euler", ax, t_rot_pts[ax], curves=curves_rot)
        _adopt_action(
            cam_target_obj, "OBJECT", act_cam, slot_target,
            rollback_records=rollback_records, stashed=stashed_actions,
        )

        # Child camera distance slot (location Y = dist * scale with interp[4]!)
        slot_cam_obj, fcs_cam_obj = _add_slot_to_action(act_cam, cam_obj, "OBJECT")
        target_cam_act = act_cam
        if fcs_cam_obj is None:
            target_cam_act, slot_cam_obj, fcs_cam_obj = _new_slotted_action_for_id(f"{stem}_CameraDist", cam_obj, "OBJECT")
            created_actions.append(target_cam_act.name)
        _write_fcurve_bulk(fcs_cam_obj, "location", 1, dist_pts, curves=curves_dist)
        _adopt_action(
            cam_obj, "OBJECT", target_cam_act, slot_cam_obj,
            rollback_records=rollback_records, stashed=stashed_actions,
        )

        # Camera data slot (lens + ortho_scale)
        slot_cam_data, fcs_cam_data = _add_slot_to_action(act_cam, cam_obj.data, "CAMERA")
        target_cd_act = act_cam
        if fcs_cam_data is None:
            target_cd_act, slot_cam_data, fcs_cam_data = _new_slotted_action_for_id(f"{stem}_CameraLens", cam_obj.data, "CAMERA")
            created_actions.append(target_cd_act.name)
        _write_fcurve_bulk(fcs_cam_data, "lens", 0, lens_pts, curves=curves_fov)
        if any_ortho:
            _write_fcurve_bulk(fcs_cam_data, "ortho_scale", 0, ortho_pts, curves=curves_dist)
        _adopt_action(
            cam_obj.data, "CAMERA", target_cd_act, slot_cam_data,
            rollback_records=rollback_records, stashed=stashed_actions,
        )
    else:
        cam_obj.rotation_mode = "YXZ"
        act_cam, slot_cam, fcs_cam = _new_slotted_action_for_id(f"{stem}_Camera", cam_obj, "OBJECT")
        created_actions.append(act_cam.name)
        camera_action_name = act_cam.name
        loc_pts = [[], [], []]
        rot_pts = [[], [], []]
        lens_pts = []
        curves_loc = [[], [], []]
        curves_rot = []
        curves_fov = []
        for rec in ordered_cam:
            fr = float(rec["frame"]) * time_scale + offset
            max_frame = max(max_frame, int(round(fr)))
            c_loc, c_rot, c_lens = _mmd_camera_to_blender(rec, scale)
            interp = rec.get("interp") or vmd_format.DEFAULT_CAMERA_INTERP
            loc_interps = (interp[0], interp[2], interp[1])
            for ax in range(3):
                loc_pts[ax].append((fr, float(c_loc[ax])))
                rot_pts[ax].append((fr, float(c_rot[ax])))
                curves_loc[ax].append(loc_interps[ax])
            curves_rot.append(interp[3])
            curves_fov.append(interp[5])
            lens_pts.append((fr, float(c_lens)))
        for ax in range(3):
            _write_fcurve_bulk(fcs_cam, "location", ax, loc_pts[ax], curves=curves_loc[ax])
            _write_fcurve_bulk(fcs_cam, "rotation_euler", ax, rot_pts[ax], curves=curves_rot)
        slot_cd, fcs_cd = _add_slot_to_action(act_cam, cam_obj.data, "CAMERA")
        target_cd_act = act_cam
        if fcs_cd is None:
            target_cd_act, slot_cd, fcs_cd = _new_slotted_action_for_id(f"{stem}_CameraLens", cam_obj.data, "CAMERA")
            created_actions.append(target_cd_act.name)
        _write_fcurve_bulk(fcs_cd, "lens", 0, lens_pts, curves=curves_fov)
        _adopt_action(cam_obj.data, "CAMERA", target_cd_act, slot_cd, rollback_records=rollback_records, stashed=stashed_actions)
        _adopt_action(cam_obj, "OBJECT", act_cam, slot_cam, rollback_records=rollback_records, stashed=stashed_actions)

    return cam_obj, cam_target_obj, camera_action_name, len(ordered_cam), max_frame
