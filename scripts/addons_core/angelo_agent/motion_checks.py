# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What generated motion did on the person's character, measured (doc/angelo/ai_motion.rst, "Checks").

After a clip is retargeted, the result states, from the character's own evaluated bones (not the model's skeleton):

* ``foot_slide``: while a foot is on the ground (the clip's own contact labels, carried to the scene's frames), how
  far it drifts along the ground from where it landed: the worst stretch and the sum over stretches, in meters and as
  a share of the character's height. Planted feet that skate are the most visible flaw of generated motion.
* ``ground``: how far any foot or toe joint goes below the height it has when the character stands flat on the floor
  (``penetration``), and how far a foot labelled on the ground floats above that height (``float``, the median over
  its contact frames), in meters. The floor is the character's rest floor (its lowest joint at
  rest, world space) unless the caller names one.
* ``path`` (when a path was asked for): how far the hips' ground track stays from it (mean and worst) and how far the
  motion ends from the path's end, in meters, plus ``followed`` (bool, under ``PATH_TOLERANCE`` of the height).
* ``reach`` (when places were to be reached as segments end): for each, how far the hips are from it at that
  segment's last frame, ``ok`` under ``REACH_TOLERANCE`` of the height.
* ``frames``, ``seconds`` and ``travel`` (meters the hips cover along the ground).

Each check has ``ok`` (bool) against a stated bound so the agent can read it; the bounds are shares of the
character's height, so a child and a giant are judged alike. The measuring is pure numpy (``measure``); ``sample``
reads the positions from Blender.
"""

import math

import numpy as np

from . import animator_leg_antipop_math as leg_antipop_math, timer_jobs

SLIDE_TOLERANCE = 0.03      # Worst stretch a planted foot may slide, share of the character's height.
GROUND_TOLERANCE = 0.02     # Penetration or floating allowed, share of the height.
PATH_TOLERANCE = 0.08       # Mean distance of the hips' track from the path, share of the height.
REACH_TOLERANCE = 0.15      # How far from a place the hips may stop when a segment ends, share of the height.


def _runs(flags):
    """Index runs where ``flags`` is true, each at least two frames."""
    runs, start = [], None
    for i, on in enumerate(list(flags) + [False]):
        if on and start is None:
            start = i
        elif not on and start is not None:
            if i - start >= 2:
                runs.append((start, i))
            start = None
    return runs


def _point_to_polyline(points, path):
    """Each 2D point's distance to the polyline ``path`` [M, 2]."""
    if len(path) == 1:
        return np.linalg.norm(points - path[0], axis=1)
    a, b = path[:-1], path[1:]
    ab = b - a
    length2 = np.maximum((ab * ab).sum(axis=1), 1e-12)
    t = np.clip(((points[:, None, :] - a[None]) * ab[None]).sum(axis=2) / length2[None], 0.0, 1.0)
    nearest = a[None] + t[..., None] * ab[None]
    return np.linalg.norm(points[:, None, :] - nearest, axis=2).min(axis=1)


def knee_pop_metrics(leg_tracks, fps=30.0, ext_threshold=0.985, hyper_threshold=0.995, snap_deg_threshold=2.5):
    """Evaluate straight-leg hyperextension and knee-pop spikes across frames (shared with ``anim_leg_antipop``)."""
    metrics = leg_antipop_math.detect_knee_pops(
        leg_tracks,
        fps=fps,
        ext_threshold=ext_threshold,
        hyper_threshold=hyper_threshold,
        snap_deg_threshold=snap_deg_threshold,
    )
    metrics["ok"] = (metrics["pop_frames"] == 0 and metrics["hyperextended_frames"] == 0)
    return metrics


def measure(feet, contacts, hips, height, floor, fps, path=None, clearance=None, knee_tracks=None,
            *, rest_feet=None, support_mode=None, garment_clearance=None, prop_checks=None):
    """The checks from arrays. ``feet``: {name: [T, 3]} world positions of the foot and toe joints; ``contacts``:
    {name: [T] bool} for the feet that have labels; ``hips`` [T, 3]; ``height`` and ``floor`` in meters; ``path``
    an optional [M, 2] (or [M, 3]) ground path; ``clearance`` {name: meters} each joint's height above the floor
    when the character stands at rest (an ankle is well above the floor even when the foot is flat on it)."""
    clearance = clearance or {}
    height = max(float(height), 1e-6)
    frames = len(hips)
    slide_worst, slide_total, worst_foot = 0.0, 0.0, None
    for name, on in contacts.items():
        p = np.asarray(feet[name])
        for start, end in _runs(on):
            # The farthest it drifts from where it landed: summed step lengths would count sub-millimetre
            # jitter over a long stance as sliding.
            moved = float(np.linalg.norm(p[start:end, :2] - p[start, :2], axis=1).max())
            slide_total += moved
            if moved > slide_worst:
                slide_worst, worst_foot = moved, name
    # Below the height it has standing flat (into the floor), and above it while labelled on the ground (floating).
    penetration = max([0.0] + [floor + clearance.get(name, 0.0) - float(np.asarray(p)[:, 2].min())
                               for name, p in feet.items()])
    floating = 0.0
    for name, on in contacts.items():
        z = np.asarray(feet[name])[np.asarray(on, dtype=bool), 2]
        if len(z):
            floating = max(floating, float(np.median(z)) - floor - clearance.get(name, 0.0))
    track = np.asarray(hips)[:, :2]
    travel = float(np.linalg.norm(np.diff(track, axis=0), axis=1).sum()) if frames > 1 else 0.0
    strip_duration = max(0, int(frames) - 1)
    endpoint_dur = round(strip_duration / float(fps), 6) if fps else None
    out = {
        "frames": int(frames),
        "sample_count": int(frames),
        "strip_duration": strip_duration,
        "seconds": round(strip_duration / float(fps), 3) if fps else None,
        "endpoint_duration": endpoint_dur,
        "last_frame_time": endpoint_dur,
        "travel": round(travel, 3),
        "foot_slide": {"worst": round(slide_worst, 4), "total": round(slide_total, 4), "foot": worst_foot,
                       "worst_share": round(slide_worst / height, 4), "bound_share": SLIDE_TOLERANCE,
                       "ok": slide_worst <= SLIDE_TOLERANCE * height, "labelled_feet": sorted(contacts)},
        "ground": {"penetration": round(penetration, 4), "float": round(max(floating, 0.0), 4),
                   "floor": round(float(floor), 4), "bound_share": GROUND_TOLERANCE,
                   "ok": penetration <= GROUND_TOLERANCE * height and floating <= GROUND_TOLERANCE * height},
    }
    if rest_feet:
        out["max_distance_from_rest_mm"] = {
            name: float(np.max(np.linalg.norm(np.asarray(feet[name]) - np.asarray(rest_feet[name]), axis=1)) * 1000.0)
            for name in feet if name in rest_feet and len(feet[name])
        }
    if support_mode is not None:
        out["support_mode"] = str(support_mode)
    if garment_clearance is not None:
        out["garment_clearance"] = garment_clearance
    if prop_checks is not None:
        out["prop_checks"] = prop_checks
    if path is not None and len(path):
        path2 = np.asarray(path, dtype=float)[:, :2]
        distance = _point_to_polyline(track, path2)
        end_gap = float(np.linalg.norm(track[-1] - path2[-1]))
        mean = float(distance.mean())
        out["path"] = {"mean": round(mean, 3), "worst": round(float(distance.max()), 3), "end_gap": round(end_gap, 3),
                       "bound_share": PATH_TOLERANCE, "followed": mean <= PATH_TOLERANCE * height,
                       "ok": mean <= PATH_TOLERANCE * height}
    if knee_tracks:
        out["knee_pop"] = knee_pop_metrics(knee_tracks, fps=fps or 30.0)
    return out


def reached(hips, frame_indices, points, height):
    """Where the hips are when each segment ends against the place it was to reach there: [{distance, ok}] in
    meters, ``ok`` under ``REACH_TOLERANCE`` of the height ("walk to the door": the door is where the walk ends)."""
    height = max(float(height), 1e-6)
    track = np.asarray(hips, dtype=float)[:, :2]
    out = []
    for frame, point in zip(frame_indices, points):
        at = track[min(max(int(frame), 0), len(track) - 1)]
        distance = float(np.linalg.norm(at - np.asarray(point, dtype=float)[:2]))
        out.append({"distance": round(distance, 3), "ok": distance <= REACH_TOLERANCE * height})
    return out


def contact_columns(source_roles, contact_joints, roles):
    """{role: column} of a clip's contact labels for each of ``roles`` (the target's foot and toe roles): the column
    named by the clip joint that plays that role on the source (``source_roles``: role -> joint name). By name, never
    by position: a clip may carry more columns (Kimodo's 77-joint skeleton adds the toe ends) in any order."""
    out = {}
    for role in roles:
        joint = source_roles.get(role)
        if joint in contact_joints:
            out[role] = list(contact_joints).index(joint)
    return out


def contacts_on_frames(clip_contacts, clip_fps, scene_fps, frames):
    """A clip's contact labels [T] resampled to ``frames`` scene frames (nearest clip frame), as bool [frames]."""
    clip_contacts = np.asarray(clip_contacts, dtype=bool)
    index = np.clip(np.rint(np.arange(frames) * clip_fps / scene_fps).astype(int), 0, len(clip_contacts) - 1)
    return clip_contacts[index]


def sample(target, roles, frame_list):
    """World positions of the target's hips and its feet/toes joints at ``frame_list``: (hips [T, 3], {role: [T, 3]}).
    A foot role is the joint at the bone's head (the ankle); a toe role the toe bone's head (the ball)."""
    from .motion_steps import drain
    return drain(sample_steps(target, roles, frame_list))


def sample_steps(target, roles, frame_list, knee_tracks=None):
    """``sample`` as steps (motion_steps): one frame each. A rig only its action moves is read from its curves
    (rig_pose_write.PlainPoses); any other is evaluated frame by frame.

    When ``knee_tracks`` (a list) is supplied and the rig has leg chains, appends per-leg
    ``{name, hips, knees, ankles, upper_len, lower_len, frame_numbers}`` tracks so callers
    can pass them directly to ``measure(..., knee_tracks=knee_tracks)`` without a second pass.
    """
    import bpy
    from .rig_pose_write import PlainPoses
    scene, current = bpy.context.scene, bpy.context.scene.frame_current
    names = {role: roles[role] for role in ("LeftFoot", "RightFoot", "LeftToes", "RightToes") if role in roles}
    leg_chains = []
    if knee_tracks is not None:
        for side in ("Left", "Right"):
            u = roles.get(side + "UpperLeg")
            l = roles.get(side + "LowerLeg")
            f = roles.get(side + "Foot")
            if u and l and f and u in target.data.bones and l in target.data.bones and f in target.data.bones:
                leg_chains.append((side, u, l, f))
    leg_bufs = {side: ([], [], []) for side, _, _, _ in leg_chains}
    leg_lens = {}
    hips, feet = [], {role: [] for role in names}
    read = PlainPoses(target) if PlainPoses.plain(target) else None
    world = target.matrix_world.copy()
    db = target.data.bones
    try:
        for idx, frame in enumerate(frame_list):
            if read is not None:
                pose = read(frame)
                head = lambda bone: pose[bone].translation   # noqa: E731
            else:
                scene.frame_set(frame)
                # The active action can move the armature independently of its root bone.
                world = target.matrix_world.copy()
                head = lambda bone: target.pose.bones[bone].head   # noqa: E731
            if idx == 0 and leg_chains:
                mw3 = world.to_3x3()
                for side, u, l, f in leg_chains:
                    l1 = (mw3 @ (db[l].head_local - db[u].head_local)).length
                    l2 = (mw3 @ (db[f].head_local - db[l].head_local)).length
                    leg_lens[side] = (max(l1, 1e-6), max(l2, 1e-6))
            hips.append(tuple(world @ head(roles["Hips"])))
            for role, bone in names.items():
                feet[role].append(tuple(world @ head(bone)))
            for side, u, l, f in leg_chains:
                lh, lk, la = leg_bufs[side]
                lh.append(tuple(world @ head(u)))
                lk.append(tuple(world @ head(l)))
                la.append(tuple(world @ head(f)))
            yield
    finally:
        if not timer_jobs.leaving():   # A load or quit frees this with the file: touch nothing then.
            if read is None:
                scene.frame_set(current)
    if knee_tracks is not None and leg_chains:
        fnums = [int(f) for f in frame_list]
        for side, _, _, _ in leg_chains:
            lh, lk, la = leg_bufs[side]
            l1, l2 = leg_lens.get(side, (0.4, 0.4))
            knee_tracks.append({
                "name": side,
                "hips": lh,
                "knees": lk,
                "ankles": la,
                "upper_len": l1,
                "lower_len": l2,
                "frame_numbers": fnums,
            })
    return np.array(hips), {role: np.array(v) for role, v in feet.items()}


def rest_floor_and_height(target):
    """The target's rest floor (lowest deforming joint, world z) and height, meters."""
    world = target.matrix_world
    bones = [b for b in target.data.bones if b.use_deform] or list(target.data.bones)
    zs = [(world @ b.head_local).z for b in bones] + [(world @ b.tail_local).z for b in bones]
    return min(zs), max(max(zs) - min(zs), 1e-6)


def rest_clearance(target, roles, floor):
    """{role: meters} each foot and toe joint's height above ``floor`` with the target at rest, standing flat (the
    joint ``sample`` reads: the bone's head), so ``measure`` reports a foot into the floor, not one lower than where
    the motion's first frame happened to hold it (a raised heel at the start would read as sinking later)."""
    world = target.matrix_world
    return {role: float((world @ target.data.bones[name].head_local).z - floor)
            for role, name in roles.items() if role in ("LeftFoot", "RightFoot", "LeftToes", "RightToes")
            and name in target.data.bones}


def finite(report):
    """True when every number in a report is finite (a NaN from a broken rig must never read as a pass)."""
    def walk(v):
        if isinstance(v, dict):
            return all(walk(x) for x in v.values())
        if isinstance(v, (list, tuple)):
            return all(walk(x) for x in v)
        return not isinstance(v, float) or math.isfinite(v)
    return walk(report)
