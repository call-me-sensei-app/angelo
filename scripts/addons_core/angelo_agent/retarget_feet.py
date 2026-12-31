# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Foot and toe planting for retargeting (doc/angelo/rigging.rst, "Retargeting").

Each source foot contact stretch holds the target foot effector at one place on the world floor (in the travelling
frame when the clip plays in place), locking both horizontal XY and vertical floor clearance (ankle/toe rest height)
with smoothstep boundary ramping so contact transitions never snap. When the source armature carries model contact
labels (``motion_clip.build_source``), those labels drive the planted stretches directly; otherwise an FPS-invariant,
floor-anchored kinematic detector serves as fallback. Where toes stand still while the ankle lifts (heel-off or
toe-first landing), each toe-only stretch holds the toe ball anchored to its hand-off with the ankle stretch.
"""

import json
import math

from mathutils import Vector

CONTACT_HEIGHT = 0.03       # Fraction of source height above rest floor height for kinematic fallback.
CONTACT_SPEED = 0.006       # Legacy per-frame speed constant (24 fps).
CONTACT_SPEED_S = 0.14      # Heights per second: FPS-invariant horizontal speed threshold for kinematic fallback.
RAMP_SECONDS = 0.20         # Seconds of smoothstep ease-in/ease-out around contact boundaries (~6 frames at 30 fps).
MAX_HIP_DROP_SHARE = 0.08   # Maximum vertical hip reachability drop as a fraction of target height.


def _smoothstep(t):
    t = 0.0 if t <= 0.0 else (1.0 if t >= 1.0 else t)
    return t * t * (3.0 - 2.0 * t)


def read_clip_contacts(source):
    """Embedded model contact metadata written by ``motion_clip.build_source``, or None."""
    if source is None or getattr(source, "data", None) is None:
        return None
    raw = source.data.get("angelo_clip_contacts")
    if not raw or not isinstance(raw, str):
        return None
    try:
        meta = json.loads(raw)
    except ValueError:
        return None
    if isinstance(meta, dict) and isinstance(meta.get("joints"), dict):
        return meta
    return None


def clip_contact_runs(clip_meta, joint_name, frame_list):
    """Contact frame runs (length >= 2) for ``joint_name`` from model contact metadata, or None if unavailable."""
    if not clip_meta or joint_name not in clip_meta.get("joints", ()):
        return None
    segs = clip_meta["joints"][joint_name]
    total = int(clip_meta.get("frames") or 0)
    clip_fps = float(clip_meta.get("fps") or 30.0)
    scene_fps = float(clip_meta.get("scene_fps") or clip_fps)
    start = float(clip_meta["start"]) if clip_meta.get("start") is not None else 1.0
    if total <= 0 or clip_fps <= 0.0 or scene_fps <= 0.0:
        return None
    active = set()
    for a, b in segs:
        active.update(range(int(a), int(b) + 1))
    runs, run = [], []
    for frame in frame_list:
        idx = max(0, min(total - 1, int(round((frame - start) * clip_fps / scene_fps))))
        if idx in active:
            run.append(frame)
        elif run:
            if len(run) >= 2:
                runs.append(run)
            run = []
    if len(run) >= 2:
        runs.append(run)
    return runs


def contacts(positions, height, floor, frame_list, fps=None, rest_z=None):
    """Kinematic fallback: frames where a source foot joint (world ``positions`` per frame) is near the floor and
    still, as runs of at least two frames. FPS-invariant via ``CONTACT_SPEED_S`` and anchored to ``rest_z``/``floor``
    so jumping/airborne feet are never falsely planted."""
    if not positions or len(frame_list) < 2:
        return []
    rate = float(fps) if fps and fps > 0.0 else 30.0
    low = min(p.z for p in positions.values())
    if rest_z is not None:
        z_limit = rest_z + CONTACT_HEIGHT * height
    else:
        z_limit = min(low, floor + 0.12 * height) + CONTACT_HEIGHT * height
    on = set()
    for prev, frame in zip(frame_list, frame_list[1:]):
        dt = max(abs(frame - prev) / rate, 1e-6)
        step = (positions[frame] - positions[prev]).xy.length
        if positions[frame].z <= z_limit and positions[prev].z <= z_limit and step <= CONTACT_SPEED_S * height * dt:
            on.update((prev, frame))
    runs, run = [], []
    for frame in frame_list:
        if frame in on:
            run.append(frame)
        elif run:
            if len(run) >= 2:
                runs.append(run)
            run = []
    if len(run) >= 2:
        runs.append(run)
    return runs


def _shift_on_floor(at, frame, delta_w, t_inv3):
    """Move effector ``at[frame]`` horizontally in world space (legacy helper kept for direct callers)."""
    flat = Vector((delta_w.x, delta_w.y, 0.0))
    m = at[frame].copy()
    m.translation += t_inv3 @ flat
    at[frame] = m


def _ramp_shifts(shifts, frame_list, ramp):
    """Ease planted shifts smoothly into/out of unplanted neighbor frames using C1 smoothstep."""
    if not shifts or ramp <= 0:
        return dict(shifts)
    n = len(frame_list)
    planted_idx = [i for i, f in enumerate(frame_list) if f in shifts]
    if not planted_idx:
        return {}
    prev_of = [None] * n
    next_of = [None] * n
    last_p = None
    for i in range(n):
        if frame_list[i] in shifts:
            last_p = i
        else:
            prev_of[i] = last_p
    next_p = None
    for i in range(n - 1, -1, -1):
        if frame_list[i] in shifts:
            next_p = i
        else:
            next_of[i] = next_p
    out = dict(shifts)
    for i, frame in enumerate(frame_list):
        if frame in shifts:
            continue
        p_i, n_i = prev_of[i], next_of[i]
        w_p = _smoothstep(1.0 - (i - p_i) / (ramp + 1.0)) if p_i is not None and (i - p_i) <= ramp else 0.0
        w_n = _smoothstep(1.0 - (n_i - i) / (ramp + 1.0)) if n_i is not None and (n_i - i) <= ramp else 0.0
        tot = w_p + w_n
        if tot <= 0.0:
            continue
        if tot > 1.0:
            w_p /= tot
            w_n /= tot
        blend = Vector()
        if w_p > 0.0:
            blend += shifts[frame_list[p_i]] * w_p
        if w_n > 0.0:
            blend += shifts[frame_list[n_i]] * w_n
        out[frame] = blend
    return out


def _toe_shifts(at, target, end, toes, removed, ankle_runs, toe_runs, shifts, ankle_rest_z, toe_rest_z,
                lock_z=True, surface=None, s_floor=0.0, preserve_elevation=False):
    """Compute world-space 3D shifts for toe-only contact sub-stretches; mutates ``shifts``, returns stretch count."""
    bones = target.data.bones
    t_world = target.matrix_world
    offset = bones[end].matrix_local.inverted() @ bones[toes].head_local
    held_frames = {f for run in ankle_runs for f in run}
    count = 0
    for run in toe_runs:
        if all(f in held_frames for f in run):
            continue
        raw_ball = {f: t_world @ (at[f] @ offset) + removed[f] for f in run}
        adj_ball = {f: raw_ball[f] + shifts.get(f, Vector()) for f in run}
        run_surf_z = None
        if surface is not None and run:
            mid_ball = sum((raw_ball[f] for f in run), Vector()) / len(run)
            try:
                hit = surface((mid_ball.x, mid_ball.y, mid_ball.z), (0.0, 0.0, 1.0), 0.45)
                if hit is not None:
                    run_surf_z = float(hit[0][2])
            except Exception:
                run_surf_z = None
        i = 0
        while i < len(run):
            if run[i] in held_frames:
                i += 1
                continue
            j = i
            while j < len(run) and run[j] not in held_frames:
                j += 1
            sub = run[i:j]
            left = run[i - 1] if i > 0 else None
            right = run[j] if j < len(run) else None
            if left is None and right is None:
                held_xy = sum((raw_ball[f] for f in sub), Vector()) / len(sub)
            for f in sub:
                if left is not None and right is not None:
                    span = float(right - left)
                    w = _smoothstep((f - left) / span) if span else 0.5
                    anchor = adj_ball[left].lerp(adj_ball[right], w)
                elif left is not None:
                    anchor = adj_ball[left]
                elif right is not None:
                    anchor = adj_ball[right]
                else:
                    anchor = held_xy
                if lock_z:
                    z_toe = (t_world @ (at[f] @ offset)).z
                    z_ankle = (t_world @ at[f].translation).z
                    if run_surf_z is not None:
                        t_z = run_surf_z + (toe_rest_z - s_floor)
                        a_z = run_surf_z + (ankle_rest_z - s_floor)
                        dz = max(t_z - z_toe, a_z - z_ankle)
                    elif preserve_elevation:
                        dz = anchor.z - raw_ball[f].z
                    else:
                        dz = max(toe_rest_z - z_toe, ankle_rest_z - z_ankle)
                else:
                    dz = 0.0
                shifts[f] = Vector((anchor.x - raw_ball[f].x, anchor.y - raw_ball[f].y, dz))
            i = j
        count += 1
    return count


def _smooth_drops(raw_drop, frame_list, max_drop, ramp):
    """Smooth required hip drops across frames while never under-shooting any planted frame's reachability need."""
    if not raw_drop:
        return {}
    vals = [min(raw_drop.get(f, 0.0), max_drop) for f in frame_list]
    if not any(v > 1e-6 for v in vals):
        return {}
    w = max(1, min(ramp, 3))
    n = len(vals)
    peak = [max(vals[max(0, i - w):min(n, i + w + 1)]) for i in range(n)]
    smooth = [sum(peak[max(0, i - w):min(n, i + w + 1)]) / (min(n, i + w + 1) - max(0, i - w)) for i in range(n)]
    return {frame_list[i]: max(vals[i], smooth[i]) for i in range(n) if max(vals[i], smooth[i]) > 1e-6}


def plant_steps(foot_at, s_roles, s_height, s_floor, frame_list, feet, controls, effector_at, removed, target,
                t_roles=None, clip_contacts=None, fps=None, s_joint=None, hip_at=None, hips_drop=None, surface=None,
                preserve_elevation=False):
    """Hold each foot effector at one world-floor or terrain place (XY and vertical clearance) per source contact
    stretch with smoothstep boundary ramping, then hold toe-only stretches anchored to hand-offs; optionally populates
    ``hips_drop`` ({frame: meters}) when hips sit above reachable leg length for planted feet. Returns stretches planted."""
    t_world = target.matrix_world
    t_inv3 = t_world.inverted().to_3x3()
    bones = target.data.bones
    rate = float(fps) if fps and fps > 0.0 else 30.0
    ramp = max(2, min(6, int(round(RAMP_SECONDS * rate))))
    deform_bones = [b for b in bones if b.use_deform] or list(bones)
    zs = [z for b in deform_bones for z in ((t_world @ b.head_local).z, (t_world @ b.tail_local).z)]
    t_height = max(max(zs) - min(zs), 1e-6) if zs else 1.7
    t_floor_z = min(zs) if zs else 0.0
    planted = 0
    raw_drop = {}
    for limb in controls:
        side = feet.get(limb["end"])
        if side is None or ("%sFoot" % side) not in s_roles:
            continue
        at = effector_at[limb["effector"]]
        s_foot = s_roles[side + "Foot"]
        s_foot_rest_z = s_joint[s_foot][0].z if s_joint and s_foot in s_joint else None
        ankle_runs = clip_contact_runs(clip_contacts, s_foot, frame_list)
        has_model_contacts = ankle_runs is not None
        if ankle_runs is None:
            ankle_runs = contacts(foot_at[s_foot], s_height, s_floor, frame_list, fps=rate, rest_z=s_foot_rest_z)
        end = limb["end"]
        toes = t_roles.get(side + "Toes") if t_roles else None
        has_toes = bool(toes and (side + "Toes") in s_roles and toes in bones)
        ankle_rest_z = (t_world @ bones[end].head_local).z
        toe_rest_z = (t_world @ bones[toes].head_local).z if has_toes else ankle_rest_z
        ankle_clearance = ankle_rest_z - t_floor_z
        toe_clearance = toe_rest_z - t_floor_z
        offset = bones[end].matrix_local.inverted() @ bones[toes].head_local if has_toes else None

        # Auto-preserve multi-elevation authored stair/platform runs even when surface hits miss analytic platforms
        multi_elev = bool(preserve_elevation)
        if not multi_elev and len(ankle_runs) >= 2:
            run_zs = [sum((t_world @ at[f].translation).z for f in r) / len(r) for r in ankle_runs]
            if (max(run_zs) - min(run_zs)) > 0.08:
                multi_elev = True

        shifts = {}
        for run in ankle_runs:
            at_w = {f: t_world @ at[f].translation + removed[f] for f in run}
            held_w = sum(at_w.values(), Vector()) / len(run)
            surf_z = None
            if surface is not None:
                try:
                    hit = surface((held_w.x, held_w.y, held_w.z), (0.0, 0.0, 1.0), 0.35 * max(0.3, s_height * 0.5))
                    if hit is not None:
                        surf_z = float(hit[0][2])
                except Exception:
                    surf_z = None
            for f in run:
                if has_model_contacts or surf_z is not None:
                    z_ankle = (t_world @ at[f].translation).z
                    if surf_z is not None:
                        target_z = surf_z + ankle_clearance
                        toe_floor_z = surf_z + toe_clearance
                    elif multi_elev:
                        target_z = held_w.z
                        toe_floor_z = held_w.z - (ankle_rest_z - toe_rest_z)
                    else:
                        target_z = ankle_rest_z
                        toe_floor_z = toe_rest_z
                    dz = target_z - z_ankle
                    if has_toes:
                        z_toe = (t_world @ (at[f] @ offset)).z
                        dz = max(dz, toe_floor_z - z_toe)
                else:
                    dz = 0.0
                shifts[f] = Vector((held_w.x - at_w[f].x, held_w.y - at_w[f].y, dz))
            planted += 1
            yield
        if has_toes:
            s_toes = s_roles[side + "Toes"]
            s_toes_rest_z = s_joint[s_toes][0].z if s_joint and s_toes in s_joint else None
            toe_runs = clip_contact_runs(clip_contacts, s_toes, frame_list)
            toe_labelled = toe_runs is not None
            if toe_runs is None:
                toe_runs = contacts(foot_at[s_toes], s_height, s_floor, frame_list, fps=rate, rest_z=s_toes_rest_z)
            planted += _toe_shifts(
                at, target, end, toes, removed, ankle_runs, toe_runs, shifts,
                ankle_rest_z, toe_rest_z, lock_z=has_model_contacts or toe_labelled,
                surface=surface, s_floor=t_floor_z, preserve_elevation=multi_elev,
            )
            yield
        ramped = _ramp_shifts(shifts, frame_list, ramp)
        for f, delta_w in ramped.items():
            m = at[f].copy()
            m.translation += t_inv3 @ delta_w
            at[f] = m
        if has_model_contacts and hip_at and hips_drop is not None and limb["effector"] in hip_at:
            u_rest = t_world @ bones[limb["upper"]].head_local
            l_rest = t_world @ bones[limb["lower"]].head_local
            e_rest = t_world @ bones[end].head_local
            leg_len = (l_rest - u_rest).length + (e_rest - l_rest).length
            rest_chord = (e_rest - u_rest).length
            max_reach = max(rest_chord, 0.998 * leg_len)
            for f in shifts:
                hip_w = t_world @ hip_at[limb["effector"]][f]
                eff_w = t_world @ at[f].translation
                d_xy = math.hypot(eff_w.x - hip_w.x, eff_w.y - hip_w.y)
                max_dz = math.sqrt(max(0.0, max_reach * max_reach - d_xy * d_xy))
                need = (hip_w.z - eff_w.z) - max_dz
                if need > 0.002:
                    raw_drop[f] = max(raw_drop.get(f, 0.0), need)
    if hips_drop is not None and raw_drop:
        hips_drop.update(_smooth_drops(raw_drop, frame_list, MAX_HIP_DROP_SHARE * t_height, ramp))
    return planted


def apply_hips_drop_steps(target, hips_drop, hips_pose, hips_bone, hips_parent, t_hips, t_inv, drive, anchors_at,
                          controls, hip_at, limb_mids):
    """Apply smooth vertical hip reachability drops and keep pole anchors / limb caches aligned (steps)."""
    from mathutils import Matrix
    from . import rig_drive, rig_pose_write
    drop_keys = rig_pose_write.Keys(target)
    t_inv3 = t_inv.to_3x3()
    for frame, drop in hips_drop.items():
        d_arm = t_inv3 @ Vector((0.0, 0.0, -drop))
        h_mat, p_mat = hips_pose[frame]
        h_shifted = h_mat.copy()
        h_shifted.translation += d_arm
        des = {hips_bone: h_shifted}
        if hips_parent and p_mat is not None:
            des[hips_parent] = p_mat
        if drive:
            rig_drive.write(target, des, frame, drop_keys)
        else:
            rig_pose_write.write(target, des, frame, keyed={hips_bone}, keys=drop_keys)
        if t_hips in anchors_at[frame]:
            anchors_at[frame][t_hips] = Matrix.Translation(d_arm) @ anchors_at[frame][t_hips]
        for limb in controls:
            eff = limb["effector"]
            hip_at[eff][frame] += d_arm
            limb_mids[eff][frame] += d_arm
    yield from drop_keys.flush_steps()


def update_planted_poles(controls, feet, frame_list, hip_at, limb_mids, limb_u_rot, effector_at, pole_rest, pole_at):
    """Recompute leg IK pole targets from the post-plant effectors and hips so poles never go stale."""
    from mathutils import Matrix
    from . import ik_controls
    for limb in controls:
        if limb["pole"] and limb["end"] in feet:
            eff, pole = limb["effector"], limb["pole"]
            for frame in frame_list:
                sub_pose = {
                    limb["upper"]: Matrix.Translation(hip_at[eff][frame]),
                    limb["lower"]: Matrix.Translation(limb_mids[eff][frame]),
                    limb["end"]: effector_at[eff][frame],
                }
                fb = limb_u_rot[eff][frame] @ pole_rest[pole]
                pole_at[pole][frame] = ik_controls.pole_place(limb, sub_pose, pole_at[pole][frame], fb)


def plant_toes(at, target, end, toes, removed, t_inv3, ankle_runs, toe_runs):
    """Legacy entry point: hold toe-only stretches horizontally anchored to hand-offs. Returns stretch count."""
    bones = target.data.bones
    t_world = target.matrix_world
    ankle_rest_z = (t_world @ bones[end].head_local).z
    toe_rest_z = (t_world @ bones[toes].head_local).z
    shifts = {}
    count = _toe_shifts(at, target, end, toes, removed, ankle_runs, toe_runs, shifts, ankle_rest_z, toe_rest_z)
    for f, delta_w in shifts.items():
        _shift_on_floor(at, f, delta_w, t_inv3)
    return count
