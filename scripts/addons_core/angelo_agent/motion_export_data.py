# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Extract motion from the evaluated rig, keeping the artist's editable timing and contact windows."""

from .engine_export_errors import ExportFailure
from . import motion_combo_spec as combo

MAX_TRANSFORMS = 250_000  # Each transform becomes seven JSON numbers in a game loader.
SIDES = ("Left", "Right")


def foot_pins(points, rest, legs, fps):
    """Per foot and frame, store a stationary ankle's anchor frame and its blend weight.

    Detect on the final take (including edited keys, short connectors and object travel).
    Restrict the entire window's displacement, so a slow slide cannot walk the anchor.
    """
    import numpy as np
    count = len(points)
    pins = np.zeros((count, 2, 2))
    ramp = max(1, round(.08 * fps))
    for side in range(2):
        hip, knee, foot = legs[3 * side:3 * side + 3]
        reach = np.linalg.norm(rest[hip] - rest[knee]) + np.linalg.norm(rest[knee] - rest[foot])
        if reach < 1.e-6:
            raise ExportFailure("motion_rig")
        ankle = points[:, foot]
        low = np.abs(ankle[:, 2] - rest[foot, 2]) < .035 * reach
        start = 0
        while start < count:
            if not low[start]:
                start += 1
                continue
            stop = start + 1
            while stop < count and low[stop] and np.linalg.norm(ankle[stop] - ankle[start]) < .002 * reach:
                stop += 1
            if stop - start < max(2, round(.04 * fps)):
                start += 1
                continue
            for frame in range(max(0, start - ramp), min(count, stop + ramp)):
                u = 1. - max(start - frame, frame - stop + 1, 0) / ramp
                weight = u * u * (3. - 2. * u)
                if weight > pins[frame, side, 1]:
                    pins[frame, side] = start, weight
            start = stop
    return pins.flatten().tolist()


def _skeleton(rig):
    from .game_rig import role_map
    from .skeleton_facts import FactsError
    try:
        roles = role_map(rig)[0]
        bones = sorted((b for b in rig.data.bones if b.use_deform), key=lambda b: len(b.parent_recursive))
        indices = {b.name: i for i, b in enumerate(bones)}
        hips = indices[roles["Hips"]]
        legs = [indices[roles[side + joint]] for side in SIDES for joint in ("UpperLeg", "LowerLeg", "Foot")]
    except (KeyError, FactsError) as error:
        raise ExportFailure("motion_rig") from error
    parents = [next((indices[b.name] for b in bone.parent_recursive if b.use_deform), -1) for bone in bones]
    for leg in (legs[:3], legs[3:]):
        for parent, child in zip(leg, leg[1:]):
            if bones[parent] not in bones[child].parent_recursive:
                raise ExportFailure("motion_rig")
    return bones, parents, hips, legs


def sample(context, target, selection_only):
    from .motion_workspace import Workspace, scene_fps
    rig = context.active_object
    if rig is None or (selection_only and not rig.select_get()):
        raise ExportFailure("motion_take")
    if rig.type == 'MESH':
        rig = rig.find_armature()
    if rig is None or rig.type != 'ARMATURE' or not rig.animation_data:
        raise ExportFailure("motion_take")
    action = rig.animation_data.action
    recipe = combo.saved(action)
    if not recipe:
        raise ExportFailure("motion_take")
    times = list(combo.timing(recipe["poses"], recipe["start"]))
    start, end = times[0][0], times[-1][1]
    frames = end - start + 1
    fps = scene_fps(context.scene)
    bones, parents, hips, legs = _skeleton(rig)
    if (not 0 < fps <= 1000 or frames > 10000 or len(bones) > 512 or frames * len(bones) > MAX_TRANSFORMS):
        raise ExportFailure("motion_size")
    ad = rig.animation_data
    if (rig.constraints or (rig.parent and (rig.parent.animation_data or rig.parent.constraints)) or
            (ad.use_nla and any(not track.mute and track.strips for track in ad.nla_tracks)) or
            any(getattr(c, "target", None) not in (None, rig) for p in rig.pose.bones for c in p.constraints)):
        raise ExportFailure("motion_rig")
    work = Workspace(context.scene)
    try:
        with work.override():
            reader = work.copy_reader_rig(rig)
            samples, rest, pins = _read(work.scene, reader, bones, start, frames, legs, fps, target)
    finally:
        work.close()
    return dict(version=1, engine=target, start=start, frames=frames, fps=fps,
                poses=[a - start for a, _ in times], releases=[b - start for _, b in times],
                easing=[p["ease"] for p in recipe["poses"]],
                bones=[b.name for b in bones], parents=parents, hips=hips, legs=legs,
                rest=rest, samples=samples, pins=pins)


def _read(scene, reader, bones, start, frames, legs, fps, target):
    import numpy as np
    from mathutils import Matrix
    # Source Z up. Positive lengths in metres for Unity/Godot, centimetres for Unreal.
    axes = Matrix({"UNITY": ((-1,0,0),(0,0,1),(0,-1,0)),
                   "GODOT": ((1,0,0),(0,0,1),(0,-1,0)),
                   "UNREAL": ((0,-1,0),(-1,0,0),(0,0,1))}[target])
    inverse = axes.transposed()
    scene.frame_set(start)
    base = reader.matrix_world.copy()
    scale = base.to_scale()
    if (min(scale) <= 1.e-6 or max(scale) - min(scale) > max(scale) * 1.e-5 or
            base.to_3x3().is_negative or not base.to_3x3().is_orthogonal_axis_vectors):
        raise ExportFailure("motion_rig")
    local = base.inverted()
    unit = scale.x * scene.unit_settings.scale_length * (100. if target == "UNREAL" else 1.)
    rest = np.array([tuple(b.head_local) for b in bones])
    binds = [b.matrix_local.to_3x3().transposed() for b in bones]
    pose = [reader.pose.bones[b.name] for b in bones]
    raw = np.empty((frames, len(bones), 7))
    for f in range(frames):
        scene.frame_set(start + f)
        obj = local @ reader.matrix_world
        for j, pb in enumerate(pose):
            matrix = obj @ pb.matrix
            rotation = matrix.to_3x3()
            if (rotation.is_negative or not rotation.is_orthogonal_axis_vectors or
                    any(abs(s - 1.) > .001 for s in rotation.to_scale())):
                raise ExportFailure("motion_rig")
            q = (axes @ rotation @ binds[j] @ inverse).to_quaternion()
            raw[f, j] = (*matrix.translation, q.x, q.y, q.z, q.w)
    if not np.isfinite(raw).all():
        raise ExportFailure("motion_rig")
    pins = foot_pins(raw[:, :, :3], rest, legs, fps)
    basis = np.array(axes) * unit
    raw[:, :, :3] = raw[:, :, :3] @ basis.T
    return raw.round(7).flatten().tolist(), (rest @ basis.T).round(7).flatten().tolist(), pins
