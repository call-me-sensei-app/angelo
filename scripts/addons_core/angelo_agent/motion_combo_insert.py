# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Key one additional pose on a copy of a connected take. Preserve other gaps, including generated keys."""

from . import motion_combo_spec as spec, motion_layers, motion_seam


def source(runner):
    """Validate the selected take and the proposed split against the action, including its holds."""
    uid, slot, index = runner.insertion
    ad = runner.target.animation_data
    if not ad or not ad.action or ad.action.session_uid != uid or not ad.action_slot or ad.action_slot_handle != slot:
        raise ValueError("the selected take changed")
    old = spec.saved(ad.action)
    if not old or old["effects"] or runner.combo["effects"] or old["start"] != runner.start_frame:
        raise ValueError("reload the pose take before inserting a pose")
    poses = old["poses"]
    poses[index:index + 1] = spec.split(poses, old["start"], index, runner.times[index][0])
    if list(spec.timing(poses, old["start"])) != runner.times:
        raise ValueError("the timing changed while inserting a pose")
    return ad.action


def _key(curve, frame, value, discrete, style):
    from .motion_combo import _INTERPOLATION
    point = curve.keyframe_points.insert(frame, value, options={'FAST'})
    point.interpolation = 'CONSTANT' if discrete else _INTERPOLATION[style]
    if point.interpolation == 'BEZIER':
        point.handle_left_type = point.handle_right_type = 'AUTO_CLAMPED'
    elif style == 'EASE' and not discrete:
        point.easing = 'EASE_IN_OUT'


def _insert(curve, bounds, value, base, discrete, style):
    first, frame, last = bounds
    motion_seam.refuse_modifiers(curve)
    if curve.sampled_points:
        raise ValueError("convert baked samples to keyframes before inserting a pose")
    if curve.keyframe_points:
        outside = motion_seam.Exterior(curve, first, last)
        ends = [(f, curve.evaluate(f)) for f in (first, last)]
        pts, xs, order = motion_seam._curve_times(curve)
        missing = [(f, v) for f, v in ends if motion_seam._key_at(pts, xs, order, f) is None]
    else:
        outside, missing = None, [(first, base), (last, base)]
    for f, v in missing:
        _key(curve, f, v, discrete, style)
    _key(curve, frame, value, discrete, style)
    curve.update()
    if outside:
        outside.restore()
        outside.check()


def write(runner, snapshots):
    """Use the same work scene, action ownership, stale checks and Undo step as Connect Poses."""
    from . import motion_job_safety as safety
    from .job_motion_between import _refuse_nla
    original = source(runner)
    _refuse_nla(runner.target, runner.name)
    if motion_layers.absolute_refused(runner.target):
        raise ValueError("the connected take must play on its base layer")
    _, slot, index = runner.insertion
    bounds = runner.times[index - 1][1], runner.times[index][0], runner.times[index + 1][0]
    first, frame, last = bounds
    style = runner.combo["poses"][index]["ease"]
    base, capture = snapshots[index - 1], snapshots[index]
    action = runner.work.adopt(safety.own_copy(original))
    motion_layers.bind_slot(runner.copy.animation_data_create(), action, slot)
    bag = motion_layers.base_bag(runner.copy, ensure=True)
    curves = {(c.data_path, c.array_index): c for c in bag.fcurves}
    count = 0
    for path, (bone, values, discrete) in capture.channels.items():
        initial = base.channels[path][1]
        if path.endswith(".rotation_quaternion") and None not in values:
            reference = tuple(curves[path, i].evaluate(frame) if (path, i) in curves else v
                              for i, v in enumerate(initial))
            values = spec.continuous([reference, values])[-1]
        for axis, value in enumerate(values):
            key = (path, axis)
            curve = curves.get(key)
            if value is None or (curve is None and initial[axis] == value):
                continue
            motion_layers.refuse_muted_base(bag, curves, {key: (bone, None, None, None)})
            if curve is None:
                group = bag.groups.get(bone) or bag.groups.new(bone)
                curve = bag.fcurves.new(path, index=axis)
                curve.group = group
            _insert(curve, bounds, value, initial[axis], discrete, style)
            if discrete:
                curve.update_autoflags(runner.copy)
            count += 1
        yield
    if not count:
        raise ValueError("the pose has no editable controls")
    action.pose_markers.new("Pose F %d" % frame).frame = frame
    old_seed = spec.gap_seed_key(first, last)
    if old_seed in action:
        del action[old_seed]
    runner.copy.update_tag(refresh={'OBJECT'})
    return action, count
