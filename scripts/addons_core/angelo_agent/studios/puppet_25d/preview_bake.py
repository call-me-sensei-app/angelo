# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Turn-preview & damped spring-hair F-Curve baker for 2.5D Puppets and 2D-Look 3D Camera Cheats."""

from __future__ import annotations

import json
import math

import numpy as np

from .._shared.fcurve_io import write_fcurve_samples
from .camera_flatten_math import CAMERA_FLATTEN_META_PROP
from .layers_math import simulate_hair_spring_track
from .rig_helpers import (
    PUPPET_META_PROP,
    VIEW_CHEAT_META_PROP,
    ensure_scene_camera,
    resolve_puppet_root,
    safe_json_prop,
)


def bake_turn_preview(context, target_obj, params: dict) -> dict:
    """Bake multi-angle turn preview + damped spring hair sway (correct bone axes & non-destructive orbit camera)."""
    import bpy
    from mathutils import Vector

    scene = context.scene
    target_obj = resolve_puppet_root(scene, target_obj)
    fs = int(params.get("frame_start", 1))
    fe = int(params.get("frame_end", 96))
    if fe < fs:
        raise ValueError(f"BAKE_TURN_PREVIEW requires frame_end >= frame_start (got {fs}..{fe})")
    n = fe - fs + 1
    frames = np.arange(fs, fe + 1, dtype=np.float64)
    ts = (frames - fs) / max(float(fe - fs), 1.0)
    fps = float(getattr(scene.render, "fps", 24) or 24)
    mode = str(params.get("preview_mode") or "YAW_PITCH_SWEEP").upper()
    max_turn = math.radians(float(params["max_turn_deg"]) if params.get("max_turn_deg") is not None else 38.0)
    stiff = float(params.get("spring_stiffness", 14.0))
    damp = float(params.get("spring_damping", 0.32))

    if mode == "ORBIT_360":
        yaw = ts * 2.0 * math.pi
        pitch = 0.22 * np.sin(ts * 4.0 * math.pi)
    elif mode == "IDLE_SWAY":
        yaw = 0.28 * max_turn * np.sin(ts * 2.0 * math.pi)
        pitch = 0.16 * max_turn * np.sin(ts * 4.0 * math.pi + 0.5)
    else:
        yaw = max_turn * np.sin(ts * 2.0 * math.pi)
        pitch = 0.60 * max_turn * np.sin(ts * 4.0 * math.pi)

    baked_channels = []
    preview_cam_name = None
    meta_p = safe_json_prop(target_obj, PUPPET_META_PROP)
    if meta_p is not None and target_obj.type == "ARMATURE":
        action_name = f"{target_obj.name}_TurnPreview"
        pb_head = target_obj.pose.bones.get("Head")
        head_yaw = yaw * 0.45
        head_pitch = pitch * 0.35
        if pb_head is not None:
            pb_head.rotation_mode = "XYZ"
            # Head bone runs along +Z: bone-local Y (index 1) is yaw and X (index 0) is pitch.
            write_fcurve_samples(target_obj, 'pose.bones["Head"].rotation_euler', 1, list(zip(frames, head_yaw)),
                                 interpolation="BEZIER", action_name=action_name)
            write_fcurve_samples(target_obj, 'pose.bones["Head"].rotation_euler', 0, list(zip(frames, head_pitch)),
                                 interpolation="BEZIER", action_name=action_name)
            baked_channels.extend(["Head.rot_y", "Head.rot_x"])

        # Hanging hair bones run along -Z: local Z (index 2) is side pendulum sway; Bangs X (index 0) is pitch swing.
        for bname, gain, axis_i, drive_arr in (
            ("Bangs", 0.45, 0, head_pitch),
            ("SideHair_L", 0.65, 2, head_yaw),
            ("SideHair_R", 0.65, 2, head_yaw),
            ("BackHair", 0.85, 2, head_yaw),
        ):
            pb = target_obj.pose.bones.get(bname)
            if pb is None:
                continue
            pb.rotation_mode = "XYZ"
            sway = simulate_hair_spring_track(drive_arr, fps=fps, stiffness=stiff, damping=damp, lag_gain=gain)
            write_fcurve_samples(target_obj, f'pose.bones["{bname}"].rotation_euler', axis_i, list(zip(frames, sway)),
                                 interpolation="BEZIER", action_name=action_name)
            baked_channels.append(f"{bname}.spring")
        meta_p["preview_action"] = action_name
        target_obj[PUPPET_META_PROP] = json.dumps(meta_p)
    else:
        from .camera_flatten_ops import resolve_camera_flatten_primary
        meta_vc = safe_json_prop(target_obj, VIEW_CHEAT_META_PROP)
        fl_prim = resolve_camera_flatten_primary(scene, target_obj)
        meta_fl = safe_json_prop(fl_prim, CAMERA_FLATTEN_META_PROP) if fl_prim is not None else None
        if meta_vc is not None and isinstance(meta_vc.get("head_center"), list):
            center = target_obj.matrix_world @ Vector(meta_vc["head_center"])
            dist = max(0.65, max(meta_vc.get("head_radii") or [0.14]) * 4.8)
        elif meta_fl is not None and isinstance(meta_fl.get("head_center_world"), list):
            center = Vector(meta_fl["head_center_world"])
            dist = max(0.55, max(meta_fl.get("head_radii_world") or [0.14]) * 4.2)
        elif meta_fl is not None and isinstance(meta_fl.get("head_center"), list) and fl_prim is not None:
            center = fl_prim.matrix_world @ Vector(meta_fl["head_center"])
            dist = max(0.55, max(meta_fl.get("head_radii") or [0.14]) * 4.2)
        elif target_obj is not None:
            center = target_obj.matrix_world.translation.copy()
            dist = 1.6
        else:
            center = Vector((0.0, 0.0, 1.0))
            dist = 1.8

        # Dedicated non-destructive preview camera preserves the artist's main scene camera animation.
        if params.get("camera_object"):
            cam_obj, _ = ensure_scene_camera(scene, params["camera_object"], center, dist=dist)
        else:
            owner_nm = fl_prim.name if (meta_vc is None and fl_prim is not None) else (target_obj.name if target_obj else "Angelo")
            pname = f"{owner_nm[:48]}_PreviewCam"
            cam_obj = scene.objects.get(pname)
            if cam_obj is None:
                cam_obj = bpy.data.objects.new(pname, bpy.data.cameras.new(pname))
                if meta_fl is not None and meta_vc is None:
                    cam_obj.data.lens = 20.0  # Showcase wide-angle camera flattening clearly during orbit!
                scene.collection.objects.link(cam_obj)
            if meta_vc is not None:
                if "original_camera" not in meta_vc and meta_vc.get("camera_object") != cam_obj.name:
                    meta_vc["original_camera"] = meta_vc.get("camera_object")
                cam_ref = scene.objects.get(str(meta_vc.get("cam_ref") or ""))
                if cam_ref is not None:
                    tr = next((c for c in cam_ref.constraints if c.type == "TRACK_TO"), None)
                    if tr is not None:
                        tr.target = cam_obj
                meta_vc["preview_camera"] = cam_obj.name
                meta_vc["camera_object"] = cam_obj.name
                meta_vc["preview_action"] = f"{cam_obj.name}_2DCheatOrbit"
                target_obj[VIEW_CHEAT_META_PROP] = json.dumps(meta_vc)
            if meta_fl is not None and fl_prim is not None:
                if "original_camera" not in meta_fl and scene.camera is not None and scene.camera != cam_obj:
                    meta_fl["original_camera"] = scene.camera.name
                meta_fl["preview_camera"] = cam_obj.name
                meta_fl["preview_action"] = f"{cam_obj.name}_2DCheatOrbit"
                fl_prim[CAMERA_FLATTEN_META_PROP] = json.dumps(meta_fl)
                if meta_fl.get("use_active_camera", True):
                    scene.camera = cam_obj
        preview_cam_name = cam_obj.name
        xs, ys, zs, rxs, rzs = [], [], [], [], []
        for fr, yw, pt in zip(frames, yaw, pitch):
            xs.append((fr, float(center.x + dist * math.sin(yw) * math.cos(pt))))
            ys.append((fr, float(center.y - dist * math.cos(yw) * math.cos(pt))))
            zs.append((fr, float(center.z + dist * math.sin(pt))))
            rxs.append((fr, math.pi * 0.5 - pt))
            rzs.append((fr, yw))
        cam_obj.rotation_mode = "XYZ"
        act_nm = f"{cam_obj.name}_2DCheatOrbit"
        for dp, idx_c, pts in (("location", 0, xs), ("location", 1, ys), ("location", 2, zs), ("rotation_euler", 0, rxs), ("rotation_euler", 2, rzs)):
            write_fcurve_samples(cam_obj, dp, idx_c, pts, interpolation="BEZIER", action_name=act_nm)
        baked_channels.extend(["Camera.location", "Camera.rotation_euler"])

    scene.frame_start = min(scene.frame_start, fs)
    scene.frame_end = max(scene.frame_end, fe)
    return {
        "frame_start": fs, "frame_end": fe, "frames_baked": n,
        "preview_mode": mode, "baked_channels": baked_channels, "preview_camera": preview_cam_name,
    }
