# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""MikuMikuDance VMD / VPD motion importer and evaluated bake-to-VMD exporter. Main thread.

Coordinate & rotation convention (matches ``pmx_import.py``):
* MMD is left-handed, Y-up; Blender is right-handed, Z-up.
* Point/translation: ``(x_m, y_m, z_m) -> (x_m * scale, z_m * scale, y_m * scale)``;
  corresponding Bezier curves swap Y and Z: ``(interp[0], interp[2], interp[1])``.
* Quaternion (MMD XYZW -> Blender WXYZ armature-space delta):
  ``(qx, qy, qz, qw) -> Quaternion((qw, -qx, -qz, -qy))``.
* PoseBone local space: with rest rotation ``B = bone.matrix_local.to_3x3()``,
  ``R_local = B^-1 @ R_b @ B`` and ``t_local = B^-1 @ t_b``.
* Existing actions are preserved by stashing them onto muted NLA tracks (never orphaned),
  and each bone keeps its own ``rotation_mode`` (QUATERNION, AXIS_ANGLE, or Euler).
* Camera import builds a true YXZ orbit rig (Target Empty + child Camera with dedicated
  distance and FOV Bezier curves + orthographic support).
* Export uses lossless plateau pruning (preserving every hold and return to rest), exports
  IK enable/disable transitions, and verifies the written VMD on read-back.
"""

import os

import bpy

from . import vmd_format
from .vmd_export import (  # noqa: F401
    _bone_sample_differs,
    _export_bone_name,
    _pmx_model_name,
    _prune_bone_samples,
    _prune_morph_samples,
    _verify_vmd_file,
    export_vmd_file,
)
from .vmd_helpers import (  # noqa: F401
    DEFAULT_SCALE,
    VMD_FPS,
    VmdImportError,
    _MMD_MORPH_FALLBACKS,
    _MMD_TO_ROLE,
    _TRUNK_COMPOSE_ORDER,
    _TRUNK_ORDER_INDEX,
    _add_slot_to_action,
    _adopt_action,
    _bone_evaluated_to_mmd,
    _build_bone_lookup,
    _build_morph_lookup,
    _check_not_tweak_mode,
    _compose_aliased_tracks,
    _mmd_pose_to_bone_local,
    _new_slotted_action_for_id,
    _precompute_bone_rest,
    _resolve_bound_mesh,
    _write_fcurve_bulk,
    blender_to_mmd_quat,
    blender_to_mmd_vec,
    mmd_to_blender_quat,
    mmd_to_blender_vec,
)
from .vmd_import_tracks import (  # noqa: F401
    _import_vmd_camera,
    _import_vmd_morphs,
    _mmd_camera_orbit_params,
    _mmd_camera_to_blender,
)


def import_vmd_file(
    context,
    filepath,
    *,
    armature=None,
    mesh=None,
    camera=None,
    scale=None,
    frame_offset=1,
    fps_mode="RAW_FRAMES",
    import_bones=True,
    import_morphs=True,
    import_camera=True,
    layer_in_time_editor=True,
    set_active_camera=False,
):
    """Import a ``.vmd`` or ``.vpd`` file onto ``armature`` / bound mesh / camera.

    Preserves prior actions by stashing them on muted NLA tracks, keeps each bone's existing
    ``rotation_mode``, composes aliased MMD trunk tracks on non-MMD rigs, builds a true YXZ
    orbit camera rig, and optionally layers body, face/lip, and camera clips into one
    synchronized multi-slot Time Editor Action via ``time_editor_ops``.
    """
    scene = context.scene
    try:
        data = vmd_format.read_file(filepath)
    except (OSError, vmd_format.VmdError) as error:
        raise VmdImportError(str(error)) from None

    arm_obj = armature
    if arm_obj is None:
        active = context.view_layer.objects.active
        if active and active.type == "ARMATURE":
            arm_obj = active
        elif active and active.type == "MESH":
            mod = next((m for m in active.modifiers if m.type == "ARMATURE" and m.object), None)
            arm_obj = mod.object if mod else None
        if arm_obj is None:
            arm_obj = next((o for o in context.selected_objects if o.type == "ARMATURE"), None)

    vmd_morph_names = {r["name"] for r in data["morphs"]} if data["morphs"] else None
    mesh_obj = _resolve_bound_mesh(scene, arm_obj, explicit_mesh=mesh, vmd_morph_names=vmd_morph_names)
    if mesh_obj is None:
        active = context.view_layer.objects.active
        if active and active.type == "MESH" and active.data and active.data.shape_keys:
            mesh_obj = active

    if scale is None or float(scale) <= 0.0:
        inferred = arm_obj.get("pmx_scale") if arm_obj is not None else None
        if inferred is None and mesh_obj is not None:
            inferred = mesh_obj.get("pmx_scale")
        scale = float(inferred) if inferred else DEFAULT_SCALE
    else:
        scale = float(scale)

    fps_choice = str(fps_mode or "RAW_FRAMES").upper()
    if fps_choice not in {"RAW_FRAMES", "RESAMPLE", "SET_30FPS"}:
        fps_choice = "RAW_FRAMES"
    prev_fps = int(scene.render.fps)
    prev_fps_base = float(scene.render.fps_base)
    if fps_choice == "SET_30FPS":
        scene.render.fps = 30
        scene.render.fps_base = 1.0
        time_scale = 1.0
    elif fps_choice == "RESAMPLE":
        scene_fps = float(scene.render.fps) / max(float(scene.render.fps_base), 1e-6)
        time_scale = scene_fps / VMD_FPS
    else:
        time_scale = 1.0

    # Preflight tweak-mode checks before mutating anything.
    if import_bones and (data["bones"] or data["properties"]) and arm_obj is not None:
        _check_not_tweak_mode(arm_obj)
    if import_morphs and data["morphs"] and mesh_obj is not None and mesh_obj.data.shape_keys is not None:
        _check_not_tweak_mode(mesh_obj.data.shape_keys)
    if import_camera and data["cameras"] and camera is not None:
        _check_not_tweak_mode(camera)
        _check_not_tweak_mode(camera.data)

    stem = os.path.splitext(os.path.basename(filepath))[0][:40] or "VMD"
    offset = int(frame_offset)
    max_frame = offset
    prev_scene_cam = scene.camera
    prev_frame_end = int(scene.frame_end)

    created_actions = []
    created_objects = []
    created_cameras = []
    rollback_records = []
    stashed_actions = []

    body_action_name = None
    face_action_name = None
    camera_action_name = None
    layered_action_name = None
    bones_matched = 0
    bones_unmatched = set()
    morphs_matched = 0
    morphs_unmatched = set()
    ik_keys_written = 0
    camera_keys_written = 0
    cam_obj = camera
    cam_target_obj = None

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
        for obj in reversed(created_objects):
            try:
                if obj.name in bpy.data.objects:
                    bpy.data.objects.remove(obj, do_unlink=True)
            except ReferenceError:
                pass
        for cd in reversed(created_cameras):
            try:
                if cd.name in bpy.data.cameras:
                    bpy.data.cameras.remove(cd, do_unlink=True)
            except ReferenceError:
                pass
        scene.camera = prev_scene_cam
        scene.frame_end = prev_frame_end
        scene.render.fps = prev_fps
        scene.render.fps_base = prev_fps_base

    try:
        # 1. Bone animation + IK on/off property frames (supports IK-property-only VMDs too!)
        if import_bones and (data["bones"] or data["properties"]) and arm_obj is not None:
            bone_lookup = _build_bone_lookup(arm_obj, scene=scene)
            by_bone_sources = {}
            for rec in data["bones"]:
                raw_name = rec["name"]
                target_bone = bone_lookup.get(raw_name) or bone_lookup.get(raw_name.lower())
                if target_bone is None:
                    bones_unmatched.add(raw_name)
                    continue
                by_bone_sources.setdefault(target_bone, {}).setdefault(raw_name, []).append(rec)

            # Collect IK property tracks before creating the action so we don't create empty actions.
            ik_tracks = {}
            if data["properties"]:
                subtarget_to_constraints = {}
                for pb in arm_obj.pose.bones:
                    for con in pb.constraints:
                        if con.type == "IK" and con.target == arm_obj and con.subtarget:
                            subtarget_to_constraints.setdefault(con.subtarget, []).append((pb.name, con.name))
                for prop in sorted(data["properties"], key=lambda p: p["frame"]):
                    fr = float(prop["frame"]) * time_scale + offset
                    max_frame = max(max_frame, int(round(fr)))
                    for st in prop["ik_states"]:
                        tb = bone_lookup.get(st["name"]) or bone_lookup.get(st["name"].lower())
                        if tb and tb in subtarget_to_constraints:
                            for owner_b, con_name in subtarget_to_constraints[tb]:
                                dp = (
                                    f'pose.bones["{bpy.utils.escape_identifier(owner_b)}"]'
                                    f'.constraints["{bpy.utils.escape_identifier(con_name)}"].influence'
                                )
                                ik_tracks.setdefault(dp, {})[fr] = 1.0 if st["enabled"] else 0.0

            if by_bone_sources or ik_tracks:
                act_body, slot_body, fcs_body = _new_slotted_action_for_id(f"{stem}_Body", arm_obj, "OBJECT")
                created_actions.append(act_body.name)
                body_action_name = act_body.name

                for bname, src_map in by_bone_sources.items():
                    dbone = arm_obj.data.bones.get(bname)
                    pbone = arm_obj.pose.bones.get(bname)
                    if dbone is None or pbone is None:
                        continue
                    if len(src_map) == 1:
                        recs = next(iter(src_map.values()))
                        dedup = {}
                        for r in recs:
                            dedup[int(r["frame"])] = r
                        ordered = [dedup[f] for f in sorted(dedup)]
                    else:
                        ordered = _compose_aliased_tracks(src_map)

                    rot_mode = pbone.rotation_mode
                    loc_pts = [[], [], []]
                    rot_count = 4 if rot_mode in ("QUATERNION", "AXIS_ANGLE") else 3
                    rot_pts = [[] for _ in range(rot_count)]
                    curves_xyz = [[], [], []]
                    curves_r = []
                    prev_q = None
                    prev_euler = None
                    prev_aa = None

                    for r in ordered:
                        fr = float(r["frame"]) * time_scale + offset
                        max_frame = max(max_frame, int(round(fr)))
                        t_loc, q_loc = _mmd_pose_to_bone_local(dbone, r["location"], r["rotation"], scale)
                        interp = r.get("interp") or vmd_format.DEFAULT_BONE_INTERP
                        # MMD (X, Y, Z) maps to Blender (X, Z, Y), so Bezier curves swap indices 1 and 2.
                        loc_interps = (interp[0], interp[2], interp[1])
                        for ax in range(3):
                            loc_pts[ax].append((fr, float(t_loc[ax])))
                            curves_xyz[ax].append(loc_interps[ax])
                        if rot_mode == "QUATERNION":
                            if prev_q is not None and prev_q.dot(q_loc) < 0.0:
                                q_loc = -q_loc
                            prev_q = q_loc
                            for qi in range(4):
                                rot_pts[qi].append((fr, float(q_loc[qi])))
                        elif rot_mode == "AXIS_ANGLE":
                            axis, ang = q_loc.to_axis_angle()
                            if prev_aa is not None and (prev_aa[1] * axis.x + prev_aa[2] * axis.y + prev_aa[3] * axis.z) < 0.0:
                                axis, ang = -axis, -ang
                            aa = (float(ang), float(axis.x), float(axis.y), float(axis.z))
                            prev_aa = aa
                            for qi in range(4):
                                rot_pts[qi].append((fr, aa[qi]))
                        else:
                            eul = q_loc.to_euler(rot_mode, prev_euler) if prev_euler is not None else q_loc.to_euler(rot_mode)
                            prev_euler = eul
                            for ei in range(3):
                                rot_pts[ei].append((fr, float(eul[ei])))
                        curves_r.append(interp[3])

                    esc_b = bpy.utils.escape_identifier(bname)
                    loc_path = f'pose.bones["{esc_b}"].location'
                    if rot_mode == "QUATERNION":
                        rot_path = f'pose.bones["{esc_b}"].rotation_quaternion'
                    elif rot_mode == "AXIS_ANGLE":
                        rot_path = f'pose.bones["{esc_b}"].rotation_axis_angle'
                    else:
                        rot_path = f'pose.bones["{esc_b}"].rotation_euler'

                    has_trans = any(abs(v) > 1e-6 for ax in range(3) for _, v in loc_pts[ax])
                    if has_trans:
                        for ax in range(3):
                            _write_fcurve_bulk(fcs_body, loc_path, ax, loc_pts[ax], curves=curves_xyz[ax])
                    for qi in range(rot_count):
                        _write_fcurve_bulk(fcs_body, rot_path, qi, rot_pts[qi], curves=curves_r)
                    bones_matched += 1

                for dp, fr_map in ik_tracks.items():
                    ordered_ik = sorted(fr_map.items())
                    # Prevent backward extrapolation of a late IK-disable key before its first keyframe.
                    if ordered_ik and ordered_ik[0][0] > float(offset) and ordered_ik[0][1] < 0.5:
                        ordered_ik.insert(0, (float(offset), 1.0))
                    _write_fcurve_bulk(fcs_body, dp, 0, ordered_ik, curves=None, default_interp="CONSTANT")
                    ik_keys_written += len(ordered_ik)

                _adopt_action(
                    arm_obj, "OBJECT", act_body, slot_body,
                    rollback_records=rollback_records, stashed=stashed_actions,
                )


        # 2. Morph / Facial / Lip-Sync animation
        if import_morphs and data["morphs"] and mesh_obj is not None and mesh_obj.data.shape_keys is not None:
            face_action_name, morphs_matched, morphs_unmatched, max_frame = _import_vmd_morphs(
                data, mesh_obj, stem, offset, time_scale, max_frame,
                created_actions, rollback_records, stashed_actions,
            )

        # 3. Camera animation (true YXZ orbit rig: Target Empty + child Camera unless explicit camera given)
        if import_camera and data["cameras"]:
            cam_obj, cam_target_obj, camera_action_name, camera_keys_written, max_frame = _import_vmd_camera(
                context, scene, data, cam_obj, stem, scale, offset, time_scale, max_frame,
                set_active_camera, created_actions, created_objects, created_cameras,
                rollback_records, stashed_actions,
            )

        # 4. Optional parallel Time Editor layering (body + face/lip + camera into unified multi-slot Slotted Action)
        if layer_in_time_editor and arm_obj is not None and body_action_name and (face_action_name or camera_action_name):
            from . import time_editor_ops

            te_res = time_editor_ops.execute_time_editor_live(
                scene,
                arm_obj,
                {
                    "operation": "LAYER_CLIPS",
                    "armature": arm_obj.name,
                    "clip_a_action": body_action_name,
                    "face_action": face_action_name,
                    "face_mesh": mesh_obj.name if mesh_obj is not None else None,
                    "face_frame_offset": 0,
                    "face_speed_scale": 1.0,
                    "camera_action": camera_action_name,
                    "camera_object": cam_obj.name if cam_obj is not None else None,
                    "camera_frame_offset": 0,
                    "camera_speed_scale": 1.0,
                    "speed_scale": 1.0,
                    "blend_frames": 0,
                    "root_bone": "Root",
                    "output_action": f"{stem}_TimeEditor",
                },
            )
            layered_action_name = te_res.get("output_action")

        if max_frame > scene.frame_end:
            scene.frame_end = int(max_frame)
    except Exception:
        _rollback()
        raise

    return {
        "model_name": data["model_name"],
        "armature": arm_obj.name if arm_obj is not None else None,
        "mesh": mesh_obj.name if mesh_obj is not None else None,
        "camera": cam_obj.name if (cam_obj is not None and camera_keys_written) else None,
        "camera_target": cam_target_obj.name if cam_target_obj is not None else None,
        "body_action": body_action_name,
        "face_action": face_action_name,
        "camera_action": camera_action_name,
        "layered_action": layered_action_name,
        "stashed_actions": stashed_actions,
        "bones_matched": bones_matched,
        "bones_unmatched": sorted(bones_unmatched)[:32],
        "bones_unmatched_count": len(bones_unmatched),
        "morphs_matched": morphs_matched,
        "morphs_unmatched": sorted(morphs_unmatched)[:32],
        "morphs_unmatched_count": len(morphs_unmatched),
        "ik_keys": ik_keys_written,
        "camera_keys": camera_keys_written,
        "frame_end": int(max_frame),
        "fps_mode": fps_choice,
        "scene_fps": round(float(scene.render.fps) / max(float(scene.render.fps_base), 1e-6), 3),
        "scale": scale,
    }
