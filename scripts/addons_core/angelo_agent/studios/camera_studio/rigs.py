# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Non-destructive procedural camera rigs on parent empties (never overwrites camera's own animation channels)."""

from __future__ import annotations

import json
import math
import numpy as np

from .._shared.fcurve_io import remove_fcurve, write_fcurve_samples

RIG_META_PROP = "angelo_cam_rig_v1"
RIG_ORIG_STATE_PROP = "angelo_cam_rig_orig_v1"


def simulate_lazy_follow_spring(target_positions, *, fps=24.0, stiffness=12.0, damping=0.82, offset=(0.0, -4.0, 1.5)):
    """Pure-NumPy fixed-step damped spring integrator for deterministic Lazy-Follow camera paths."""
    targets = np.asarray(target_positions, dtype=np.float64)
    if targets.ndim != 2 or targets.shape[1] != 3 or len(targets) == 0:
        raise ValueError("target_positions must be non-empty (N, 3)")
    off = np.asarray(offset, dtype=np.float64)
    n = len(targets)
    dt = 1.0 / max(1.0, float(fps))
    substeps = 4
    h = dt / float(substeps)
    k = max(0.5, float(stiffness))
    c = 2.0 * math.sqrt(k) * max(0.05, min(0.99, float(damping)))
    pos = targets[0] + off
    vel = np.zeros(3, dtype=np.float64)
    out = np.zeros((n, 3), dtype=np.float64)
    out[0] = pos.copy()
    for i in range(1, n):
        goal = targets[i] + off
        for _ in range(substeps):
            acc = k * (goal - pos) - c * vel
            vel = vel + acc * h
            pos = pos + vel * h
        out[i] = pos.copy()
    return out


def synthesize_handheld_shake(n_frames, *, fps=24.0, amplitude_m=0.025, rot_deg=0.8, freq_hz=1.8, seed=42):
    """Pure-NumPy multi-octave smooth handheld micro-shake trajectories ``(loc_n3, rot_rad_n3)``."""
    rng = np.random.default_rng(int(seed))
    t = np.arange(max(1, int(n_frames)), dtype=np.float64) / max(1.0, float(fps))
    f0 = max(0.1, float(freq_hz))
    octaves = ((1.0, 1.0), (2.17, 0.45), (3.83, 0.2))
    loc = np.zeros((len(t), 3), dtype=np.float64)
    rot = np.zeros((len(t), 3), dtype=np.float64)
    for ax in range(3):
        for mult, wt in octaves:
            p1, p2 = float(rng.uniform(0.0, 2.0 * math.pi)), float(rng.uniform(0.0, 2.0 * math.pi))
            loc[:, ax] += wt * np.sin(2.0 * math.pi * f0 * mult * t + p1)
            rot[:, ax] += wt * np.sin(2.0 * math.pi * f0 * mult * 1.13 * t + p2)
    norm = sum(w for _, w in octaves)
    loc = (loc / norm) * float(amplitude_m)
    rot = (rot / norm) * math.radians(float(rot_deg))
    return loc, rot


def _find_rig_parent(cam_obj):
    cur = getattr(cam_obj, "parent", None)
    while cur is not None:
        if cur.get(RIG_META_PROP):
            return cur
        cur = getattr(cur, "parent", None)
    return None


def add_camera_rig(scene, cam_obj, params):
    """Create a managed parent-empty camera rig (LAZY_FOLLOW, HANDHELD, TARGET_SWITCH, TURNTABLE).

    Validates all inputs before mutating scene state, preserves existing camera parent & local transform
    for lossless RIG_REMOVE, avoids 180° Euler gimbal wrap, and evaluates world transforms cleanly.
    """
    import bpy
    from mathutils import Euler, Matrix, Vector

    rig_type = str(params.get("rig_type") or "LAZY_FOLLOW").upper()
    f0 = int(params.get("frame_start", scene.frame_start))
    f1 = max(f0 + 1, int(params.get("frame_end", scene.frame_end)))
    n_frames = f1 - f0 + 1
    fps = float(scene.render.fps) / max(1e-6, float(scene.render.fps_base))

    # Validate ALL inputs BEFORE mutating scene state
    target_name = params.get("target_object")
    target_obj = scene.objects.get(target_name) if target_name else None
    if target_name and target_obj is None:
        raise ValueError(f"Target object {target_name!r} not found in scene")
    if rig_type == "LAZY_FOLLOW" and target_obj is None:
        raise ValueError("LAZY_FOLLOW rig requires target_object in scene")
    t_names = []
    if rig_type == "TARGET_SWITCH":
        raw_names = list(params.get("target_objects") or ())
        if raw_names:
            missing = [n for n in raw_names if n not in scene.objects]
            if missing:
                raise ValueError(f"TARGET_SWITCH target_objects not found in scene: {missing}")
            t_names = raw_names
        elif target_obj is not None:
            t_names = [target_obj.name]
        if not t_names:
            raise ValueError("TARGET_SWITCH rig requires target_objects (or target_object) present in scene")

    # Reuse or create managed rig empty, preserving camera's original parent & world transform
    rig_empty = _find_rig_parent(cam_obj)
    if rig_empty is None:
        orig_parent = cam_obj.parent
        orig_world = cam_obj.matrix_world.copy()
        orig_state = {
            "orig_parent": orig_parent.name if orig_parent is not None else None,
            "orig_parent_type": str(cam_obj.parent_type),
            "orig_parent_bone": str(cam_obj.parent_bone),
            "orig_world": [list(row) for row in orig_world],
            "orig_loc": list(cam_obj.location),
            "orig_rot_mode": str(cam_obj.rotation_mode),
            "orig_rot_euler": list(cam_obj.rotation_euler),
            "orig_rot_quat": list(cam_obj.rotation_quaternion),
            "orig_parent_inv": [list(row) for row in cam_obj.matrix_parent_inverse],
        }
        rig_empty = bpy.data.objects.new(f"Angelo_CamRig_{cam_obj.name}", None)
        rig_empty.empty_display_type = "PLAIN_AXES"
        rig_empty.empty_display_size = 0.5
        scene.collection.objects.link(rig_empty)
        if orig_parent is not None:
            rig_empty.parent = orig_parent
            rig_empty.parent_type = cam_obj.parent_type
            rig_empty.parent_bone = cam_obj.parent_bone
            rig_empty.matrix_parent_inverse = orig_parent.matrix_world.inverted()
        rig_empty.matrix_world = orig_world.copy()
        cam_obj.parent = rig_empty
        cam_obj.parent_type = "OBJECT"
        cam_obj.matrix_parent_inverse = rig_empty.matrix_world.inverted()
        rig_empty[RIG_ORIG_STATE_PROP] = json.dumps(orig_state)
    else:
        # Reset rig_empty back to saved baseline pose so repeated runs never drift!
        orig_raw = rig_empty.get(RIG_ORIG_STATE_PROP)
        if orig_raw:
            try:
                orig_state = json.loads(orig_raw)
                rig_empty.matrix_world = Matrix(orig_state["orig_world"])
            except Exception:
                pass

    # Clean prior Angelo constraints and stale rig F-Curves on rig_empty
    for con in list(rig_empty.constraints):
        if con.name.startswith("Angelo_CamRig_"):
            rig_empty.constraints.remove(con)
    for dp in ("location", "rotation_euler"):
        remove_fcurve(rig_empty, dp)
    if getattr(rig_empty, "animation_data", None) and rig_empty.animation_data.action:
        from .._shared.fcurve_io import iter_fcurves
        for fc in list(iter_fcurves(rig_empty)):
            if fc.data_path.startswith('constraints["Angelo_CamRig_'):
                remove_fcurve(rig_empty, fc.data_path, fc.array_index)

    meta = {
        "rig_type": rig_type,
        "camera": cam_obj.name,
        "rig_empty": rig_empty.name,
        "frame_start": f0,
        "frame_end": f1,
        "target_object": target_obj.name if target_obj else None,
    }

    if rig_type == "HANDHELD":
        loc, rot = synthesize_handheld_shake(
            n_frames,
            fps=fps,
            amplitude_m=float(params.get("shake_amplitude_m", 0.025)),
            rot_deg=float(params.get("shake_rot_deg", 0.8)),
            freq_hz=float(params.get("shake_frequency_hz", 1.8)),
            seed=int(params.get("seed", 42)),
        )
        base_loc = tuple(rig_empty.location)
        base_rot = tuple(rig_empty.rotation_euler)
        frames = [f0 + i for i in range(n_frames)]
        for ax in range(3):
            write_fcurve_samples(
                rig_empty, "location", ax,
                [(fr, base_loc[ax] + float(loc[i, ax])) for i, fr in enumerate(frames)],
                interpolation="BEZIER", action_name=f"{rig_empty.name}_Handheld",
            )
            write_fcurve_samples(
                rig_empty, "rotation_euler", ax,
                [(fr, base_rot[ax] + float(rot[i, ax])) for i, fr in enumerate(frames)],
                interpolation="BEZIER", action_name=f"{rig_empty.name}_Handheld",
            )
        meta["keyframes_written"] = n_frames * 6

    elif rig_type == "TURNTABLE":
        center = Vector(target_obj.matrix_world.translation) if target_obj is not None else Vector((0.0, 0.0, 0.0))
        rad = float(params.get("orbit_radius_m", 4.0))
        height = float(params.get("orbit_height_m", 1.5))
        revs = float(params.get("orbit_revolutions", 1.0))
        # Position camera cleanly via matrix_parent_inverse relative to rig_empty at orbit start (non-destructive)
        start_pos = Vector((center.x, center.y - rad, center.z + height))
        start_quat = (center - start_pos).to_track_quat("-Z", "Y")
        start_mat = Matrix.Translation(start_pos) @ start_quat.to_matrix().to_4x4()
        rig_empty.matrix_world = start_mat
        cam_obj.matrix_parent_inverse = rig_empty.matrix_world.inverted() @ start_mat @ cam_obj.matrix_basis.inverted()
        frames = [f0 + i for i in range(n_frames)]
        xs, ys, zs, rxs, rys, rzs = [], [], [], [], [], []
        prev_eul = None
        for i, fr in enumerate(frames):
            u = float(i) / float(max(1, n_frames - 1))
            ang = 2.0 * math.pi * revs * u
            px = center.x + rad * math.sin(ang)
            py = center.y - rad * math.cos(ang)
            pz = center.z + height
            look = center - Vector((px, py, pz))
            quat = look.to_track_quat("-Z", "Y")
            eul = quat.to_euler("XYZ", prev_eul) if prev_eul is not None else quat.to_euler("XYZ")
            prev_eul = eul.copy()
            xs.append((fr, px)); ys.append((fr, py)); zs.append((fr, pz))
            rxs.append((fr, eul.x)); rys.append((fr, eul.y)); rzs.append((fr, eul.z))
        for ax, pts in enumerate((xs, ys, zs)):
            write_fcurve_samples(rig_empty, "location", ax, pts, interpolation="LINEAR", action_name=f"{rig_empty.name}_Turntable")
        for ax, pts in enumerate((rxs, rys, rzs)):
            write_fcurve_samples(rig_empty, "rotation_euler", ax, pts, interpolation="LINEAR", action_name=f"{rig_empty.name}_Turntable")
        meta["orbit_radius_m"] = rad
        meta["keyframes_written"] = n_frames * 6

    elif rig_type == "LAZY_FOLLOW":
        # Sample target's true evaluated world translation across frames (works for parented & constrained targets!)
        saved_frame = scene.frame_current
        tgt_pts = np.zeros((n_frames, 3), dtype=np.float64)
        try:
            for i in range(n_frames):
                scene.frame_set(f0 + i)
                wpos = target_obj.matrix_world.translation
                tgt_pts[i] = (float(wpos.x), float(wpos.y), float(wpos.z))
        finally:
            scene.frame_set(saved_frame)
        offset = tuple(Vector(rig_empty.matrix_world.translation) - Vector(tgt_pts[0]))
        smooth_pos = simulate_lazy_follow_spring(
            tgt_pts,
            fps=fps,
            stiffness=float(params.get("stiffness", 12.0)),
            damping=float(params.get("damping", 0.82)),
            offset=offset,
        )
        frames = [f0 + i for i in range(n_frames)]
        for ax in range(3):
            write_fcurve_samples(
                rig_empty, "location", ax,
                [(fr, float(smooth_pos[i, ax])) for i, fr in enumerate(frames)],
                interpolation="BEZIER", action_name=f"{rig_empty.name}_LazyFollow",
            )
        con = rig_empty.constraints.new("TRACK_TO")
        con.name = "Angelo_CamRig_TrackTarget"
        con.target = target_obj
        con.track_axis = "TRACK_NEGATIVE_Z"
        con.up_axis = "UP_Y"
        meta["keyframes_written"] = n_frames * 3

    elif rig_type == "TARGET_SWITCH":
        sw_frames = list(params.get("switch_frames") or [])
        if len(sw_frames) < len(t_names):
            step = max(1, (f1 - f0) // max(1, len(t_names)))
            sw_frames = [f0 + i * step for i in range(len(t_names))]
        blend_len = max(4, min(18, (f1 - f0) // max(2, len(t_names) * 4)))
        for idx, tname in enumerate(t_names):
            con = rig_empty.constraints.new("TRACK_TO")
            con.name = f"Angelo_CamRig_Switch_{idx:02d}"
            con.target = scene.objects[tname]
            con.track_axis = "TRACK_NEGATIVE_Z"
            con.up_axis = "UP_Y"
            con.influence = 1.0 if idx == 0 else 0.0
            dp = f'constraints["{con.name}"].influence'
            # Stacked Track-To evaluation: keep earlier constraint at 1.0 while later constraint fades 0 -> 1
            # so orientation blends cleanly between targets without dipping toward untracked rest rotation!
            if idx == 0:
                pts = [(f0, 1.0), (f1, 1.0)]
            else:
                s_cur = int(sw_frames[idx])
                pts = [(f0, 0.0), (max(f0, s_cur - blend_len), 0.0), (s_cur, 1.0), (f1, 1.0)]
            write_fcurve_samples(rig_empty, dp, 0, pts, interpolation="BEZIER", action_name=f"{rig_empty.name}_TargetSwitch")
        meta["targets"] = t_names
        meta["switch_frames"] = sw_frames[: len(t_names)]

    rig_empty[RIG_META_PROP] = json.dumps(meta)
    return meta


def bake_camera_rig(scene, cam_obj, params):
    """Bake active camera rig world transforms into standalone continuous keyframes on ``cam_obj`` and detach rig."""
    from mathutils import Euler

    rig_empty = _find_rig_parent(cam_obj)
    if rig_empty is None:
        add_camera_rig(scene, cam_obj, params)
        rig_empty = _find_rig_parent(cam_obj)
    f0 = int(params.get("frame_start", scene.frame_start))
    f1 = max(f0 + 1, int(params.get("frame_end", scene.frame_end)))
    frames = [f0 + i for i in range(f1 - f0 + 1)]
    saved_frame = scene.frame_current
    xs, ys, zs, rxs, rys, rzs = [], [], [], [], [], []
    prev_eul = None
    try:
        for fr in frames:
            scene.frame_set(fr)
            mw = cam_obj.matrix_world.copy()
            loc, quat, _scl = mw.decompose()
            eul = quat.to_euler("XYZ", prev_eul) if prev_eul is not None else quat.to_euler("XYZ")
            prev_eul = eul.copy()
            xs.append((fr, float(loc.x))); ys.append((fr, float(loc.y))); zs.append((fr, float(loc.z)))
            rxs.append((fr, float(eul.x))); rys.append((fr, float(eul.y))); rzs.append((fr, float(eul.z)))
    finally:
        scene.frame_set(saved_frame)

    # Detach rig cleanly, then write standalone continuous ChannelBag keys onto cam_obj
    remove_camera_rig(cam_obj, restore_original=False)
    cam_obj.rotation_mode = "XYZ"
    for ax, pts in enumerate((xs, ys, zs)):
        write_fcurve_samples(cam_obj, "location", ax, pts, interpolation="LINEAR", action_name=f"{cam_obj.name}_BakedRig")
    for ax, pts in enumerate((rxs, rys, rzs)):
        write_fcurve_samples(cam_obj, "rotation_euler", ax, pts, interpolation="LINEAR", action_name=f"{cam_obj.name}_BakedRig")
    return {
        "camera": cam_obj.name,
        "baked": True,
        "rig_detached": True,
        "frame_start": f0,
        "frame_end": f1,
        "keyframes_written": len(frames) * 6,
    }


def remove_camera_rig(cam_obj, *, restore_original=True):
    """Detach ``cam_obj`` (restoring its saved pre-rig parent/transform when available) and remove rig empty."""
    import bpy
    from mathutils import Matrix

    rig_empty = _find_rig_parent(cam_obj)
    if rig_empty is None:
        return {"removed": False, "camera": cam_obj.name}
    world_mat = cam_obj.matrix_world.copy()
    orig_raw = rig_empty.get(RIG_ORIG_STATE_PROP)
    restored = False
    if restore_original and orig_raw:
        try:
            st = json.loads(orig_raw)
            op_name = st.get("orig_parent")
            orig_parent = bpy.data.objects.get(op_name) if op_name else None
            cam_obj.parent = orig_parent
            cam_obj.parent_type = st.get("orig_parent_type", "OBJECT")
            if orig_parent is not None and st.get("orig_parent_bone"):
                cam_obj.parent_bone = st["orig_parent_bone"]
            cam_obj.matrix_parent_inverse = Matrix(st["orig_parent_inv"])
            cam_obj.location = tuple(st["orig_loc"])
            cam_obj.rotation_mode = st.get("orig_rot_mode", "XYZ")
            cam_obj.rotation_euler = tuple(st["orig_rot_euler"])
            if "orig_rot_quat" in st:
                cam_obj.rotation_quaternion = tuple(st["orig_rot_quat"])
            restored = True
        except Exception:
            restored = False
    if not restored:
        cam_obj.parent = None
        cam_obj.matrix_world = world_mat
    rig_name = rig_empty.name
    bpy.data.objects.remove(rig_empty, do_unlink=True)
    return {"removed": True, "camera": cam_obj.name, "removed_rig": rig_name, "restored_original_state": restored}
