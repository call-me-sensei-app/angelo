# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""An in-between's end corrections faded as rotations, not as numbers (doc/angelo/ai_motion.rst, "In-between").

The merge meets the person's animation at both frames of the gap by fading each channel's difference there across it
(``job_motion_between._replace_inside``). For a location that is exact; for a rotation's components it is not: adding
a fading constant to a quaternion's four numbers, or to three Euler angles, is no rotation at all once the generated
rotation moves, and a control rig shows it. Its controls are redundant (a spine twist and the shoulders that undo it
place the same chest and arms), so the bake can reach the planted pose with a solution 30 degrees from the person's
on several controls at once; faded number by number, those offsets stop cancelling inside the gap (2.3.0 lane VM:
a generated Rigify rig's thighs 7 degrees and its knees 10 cm off the planted motion, played merged).

``fade`` corrects each rotation as one: at each end the correction is the rotation from the generated one to the
person's, in the bone's own frame (``generated @ correction == person's``); inside it is turned evenly from the first
end's to the last's (a slerp) and applied to the generated rotation at that frame. At both ends the person's rotation
comes out exactly. Quaternions keep one hemisphere from frame to frame; Euler angles stay continuous with the frame
before (``to_euler``'s compatible form), starting from the person's own value.
"""

import contextlib
import math

from mathutils import Euler, Quaternion

QUATERNION, EULER = "rotation_quaternion", "rotation_euler"
_EULER_MODES = frozenset({'XYZ', 'XZY', 'YXZ', 'YZX', 'ZXY', 'ZYX'})
_ROT_AXIS = {'ROT_X': 0, 'ROT_Y': 1, 'ROT_Z': 2}


def _raw_driven_readers(target):
    """{(data_path, index_or_None): owner_name} for every channel on ``target`` whose exterior branch/winding is read
    by an active (unmuted) driver on any datablock in the file: SINGLE_PROP raw reads, and TRANSFORMS rotation reads
    with Auto Euler compatibility (``fcurve_driver.cc`` calls ``compatible_eul`` against the authored Euler values)."""
    import bpy
    from .motion_between_switches import _norm_quotes, _split_index
    owners, seen = [], set()

    def add(item):
        if item is not None and id(item) not in seen:
            seen.add(id(item))
            owners.append(item)

    add(target)
    add(getattr(target, "data", None))
    try:
        users = bpy.data.user_map(subset=[target]).get(target, ())
    except (AttributeError, TypeError, RuntimeError):
        users = ()
    for user in users:
        add(user)
        for attr in ("node_tree", "shape_keys", "compositing_node_group"):
            add(getattr(user, attr, None))
    ref_orig = getattr(target, "original", target)
    out = {}
    for owner in owners:
        ad = getattr(owner, "animation_data", None)
        for driver in (ad.drivers if ad is not None else ()):
            if driver.mute:
                continue
            for variable in driver.driver.variables:
                if variable.type == 'SINGLE_PROP':
                    for ref in variable.targets[:1]:
                        if ref.id is None or getattr(ref.id, "original", ref.id) != ref_orig:
                            continue
                        raw = _norm_quotes(ref.data_path or "")
                        if not raw:
                            continue
                        base, idx, has_idx = _split_index(raw)
                        out.setdefault((base, idx if has_idx else None), getattr(owner, "name", "driver"))
                elif variable.type == 'TRANSFORMS':
                    for ref in variable.targets[:1]:
                        if ref.id is None or getattr(ref.id, "original", ref.id) != ref_orig:
                            continue
                        axis = _ROT_AXIS.get(getattr(ref, "transform_type", ""))
                        if axis is None or getattr(ref, "rotation_mode", "") != 'AUTO':
                            continue
                        bone = getattr(ref, "bone_target", "")
                        holder = target.pose.bones.get(bone) if bone else target
                        if holder is None or getattr(holder, "rotation_mode", "") not in _EULER_MODES:
                            continue
                        path = ('pose.bones["%s"].rotation_euler' % bpy.utils.escape_identifier(bone)
                                if bone else EULER)
                        out.setdefault((path, axis), getattr(owner, "name", "driver"))
    return out


def _raw_driven_paths(target):
    return {path for path, _ in _raw_driven_readers(target)}


def _raw_reader(raw_readers, path, index=None):
    if index is None:
        return raw_readers.get((path, None)) or next(
            (raw_readers[(path, i)] for i in range(4) if (path, i) in raw_readers), None)
    return raw_readers.get((path, index)) or raw_readers.get((path, None))


def refuse_shifted_readers(target, after_shift, last):
    """Refuse (ValueError) if any channel in ``after_shift`` (whole-turn Euler shift or quaternion tail negation) is
    read by an active (unmuted) SINGLE_PROP or Auto Euler TRANSFORMS rotation driver on any datablock."""
    if not after_shift:
        return
    raw_readers = _raw_driven_readers(target)
    if not raw_readers:
        return
    seen_quat = set()
    for (path, index), (delta, sign) in sorted(after_shift.items()):
        if path.endswith(QUATERNION):
            if sign < 0.0 and path not in seen_quat:
                seen_quat.add(path)
                reader = _raw_reader(raw_readers, path)
                if reader is not None:
                    raise ValueError("%s can't stay continuous at frame %s without negating its tail, which is read "
                                     "by a driver on %s; nothing changed" % (path, last, reader))
        elif delta:
            turns = round(delta / (2.0 * math.pi))
            if turns:
                reader = _raw_reader(raw_readers, path, index)
                if reader is not None:
                    raise ValueError("%s[%d] can't stay continuous at frame %s without shifting its tail by %+d "
                                     "turn(s), which is read by a driver on %s; nothing changed"
                                     % (path, index, last, turns, reader))


def _mode(target, data_path):
    """The rotation order a pose bone's or the object's Euler angles play in (its ``rotation_mode``), else XYZ."""
    owner_path = data_path.rpartition(".")[0]
    try:
        owner = target.path_resolve(owner_path) if owner_path else target
    except ValueError:
        return 'XYZ'
    mode = getattr(owner, "rotation_mode", 'XYZ')
    return mode if mode in _EULER_MODES else 'XYZ'


def _rotation(kind, values, mode):
    return Quaternion(values) if kind == QUATERNION else Euler(values, mode).to_quaternion()


def fade(target, inside, own, first, last):
    """{(data path, index): [(frame, value)]} in place of the linear fade, for every rotation whose components the
    generated action keys together inside the gap (``inside``: {(path, index): (group, [(frame, value)], value at
    first, value at last)}) and whose person's values at both ends are known (``own``: {(path, index): (at first, at
    last)}). Rotations keyed component by component at different frames keep the linear fade."""
    out = {}
    span = float(last - first)
    paths = {path for path, _ in inside if path.endswith((QUATERNION, EULER))}
    for path in sorted(paths):
        kind = QUATERNION if path.endswith(QUATERNION) else EULER
        keys = [(path, i) for i in range(4 if kind == QUATERNION else 3)]
        if not all(k in inside and own.get(k, (None, None))[0] is not None for k in keys):
            continue
        frames = [f for f, _ in inside[keys[0]][1]]
        values = [dict(inside[k][1]) for k in keys]
        if any(sorted(v) != sorted(frames) for v in values):
            continue
        mode = _mode(target, path) if kind == EULER else None
        generated = [_rotation(kind, [inside[k][2] for k in keys], mode),
                     _rotation(kind, [inside[k][3] for k in keys], mode)]
        mine = [_rotation(kind, [own[k][0] for k in keys], mode), _rotation(kind, [own[k][1] for k in keys], mode)]
        start, end = (g.inverted() @ m for g, m in zip(generated, mine))
        if start.dot(end) < 0.0:
            end.negate()
        previous = Quaternion([own[k][0] for k in keys]) if kind == QUATERNION else Euler(
            [own[k][0] for k in keys], mode)
        rows = {k: [] for k in keys}
        for frame in sorted(frames):
            u = (frame - first) / span
            w = u * u * (3.0 - 2.0 * u)
            turned = _rotation(kind, [v[frame] for v in values], mode) @ start.slerp(end, w)
            if kind == QUATERNION:
                if turned.dot(previous) < 0.0:
                    turned.negate()
                previous = turned
                parts = tuple(turned)
            else:
                previous = turned.to_euler(mode, previous)
                parts = tuple(previous)
            for k, part in zip(keys, parts):
                rows[k].append((frame, part))
        out.update(rows)
    return out


def continuous_merge(target, inside, own, first, last, fade_ends=True):
    """(interior_points, after_shift) for ``job_motion_between._replace_inside``:
    * ``interior_points``: {(path, index): [(frame, value)]} for rotation channels made continuous from ``own[first]``
      step-by-step across the gap (with rotation slerp fading when ``fade_ends`` is True, else baked values unwrapped
      to stay continuous from ``first``);
    * ``after_shift``: {(path, index): (delta, sign)} to apply at and after ``last`` (whole ``2*pi`` turns for Euler,
      ``-1`` on all four quaternion channels together) so the right join is continuous too without changing 3D exterior
      playback. Refuses (ValueError, naming the affected channel and driving datablock) when a required branch shift
      would alter a channel read by an active (unmuted) SINGLE_PROP driver or Auto Euler TRANSFORMS rotation driver on
      any datablock."""
    turned = fade(target, inside, own, first, last) if fade_ends else {}
    after_shift = {}
    paths = {path for path, _ in inside if path.endswith((QUATERNION, EULER))}
    for path in sorted(paths):
        if path.endswith(QUATERNION):
            keys = [(path, i) for i in range(4)]
            if not all(k in inside and own.get(k, (None, None))[0] is not None for k in keys):
                continue
            if all(k in turned for k in keys):
                prev = Quaternion([turned[k][-1][1] for k in keys])
            else:
                frames = sorted(f for f, _ in inside[keys[0]][1])
                values = [dict(inside[k][1]) for k in keys]
                if any(sorted(v) != frames for v in values):
                    continue
                prev = Quaternion([own[k][0] for k in keys])
                rows = {k: [] for k in keys}
                for frame in frames:
                    q = Quaternion([v[frame] for v in values])
                    if q.dot(prev) < 0.0:
                        q.negate()
                    prev = q
                    for k, part in zip(keys, tuple(q)):
                        rows[k].append((frame, part))
                if not fade_ends:
                    turned.update(rows)
            if prev.dot(Quaternion([own[k][1] for k in keys])) < 0.0:
                for k in keys:
                    after_shift[k] = (0.0, -1.0)
        else:
            for index in range(3):
                k = (path, index)
                if k not in inside or own.get(k, (None, None))[0] is None:
                    continue
                mine_first, mine_last = own[k]
                if k in turned:
                    prev = turned[k][-1][1]
                else:
                    prev = mine_first
                    rows = []
                    for frame, val in sorted(inside[k][1]):
                        cont = val + 2.0 * math.pi * round((prev - val) / (2.0 * math.pi))
                        rows.append((frame, cont))
                        prev = cont
                    if not fade_ends:
                        turned[k] = rows
                turns = round((prev - mine_last) / (2.0 * math.pi))
                if turns:
                    after_shift[k] = (2.0 * math.pi * turns, 1.0)
    refuse_shifted_readers(target, after_shift, last)
    return turned, after_shift


def _neighbor_keys(curve, first, last):
    """((prev_x, prev_y), (next_x, next_y)) immediately outside ``[first, last]`` in O(log N) via numpy."""
    import numpy as np
    pts = curve.keyframe_points
    count = len(pts)
    if not count:
        return None, None
    co = np.empty(2 * count)
    pts.foreach_get("co", co)
    xs, ys = co[0::2], co[1::2]
    order = np.argsort(xs, kind="stable") if np.any(np.diff(xs) < 0) else None
    if order is not None:
        xs, ys = xs[order], ys[order]
    i_prev = int(np.searchsorted(xs, first - 1e-6, side="left")) - 1
    i_next = int(np.searchsorted(xs, last + 1e-6, side="right"))
    prev_k = (float(xs[i_prev]), float(ys[i_prev])) if i_prev >= 0 else None
    next_k = (float(xs[i_next]), float(ys[i_next])) if i_next < count else None
    return prev_k, next_k


def normalize_baked_rotations_steps(copy, per_step=16):
    """Carry a continuous rotation representation across ``copy``'s baked rotation keys (same quaternion hemisphere,
    unwrapped Euler ``2*pi`` turns) before sampling seams. Steps: yields every ``per_step`` rotation groups."""
    import numpy as np
    from . import anim_channels
    gen_bag = anim_channels.channelbag(copy)
    if gen_bag is None:
        return
    curves = {(c.data_path, c.array_index): c for c in gen_bag.fcurves}
    step = 0
    for path in sorted({p for p, _ in curves if p.endswith(QUATERNION)}):
        keys = [(path, i) for i in range(4)]
        if not all(k in curves for k in keys):
            continue
        cs = [curves[k] for k in keys]
        count = len(cs[0].keyframe_points)
        if count < 2 or any(len(c.keyframe_points) != count for c in cs):
            continue
        cos = [np.empty(2 * count) for _ in cs]
        for c, arr in zip(cs, cos):
            c.keyframe_points.foreach_get("co", arr)
        xs = cos[0][0::2]
        if any(not np.allclose(arr[0::2], xs, atol=1e-4) for arr in cos[1:]):
            continue
        order = np.argsort(xs, kind="stable") if np.any(np.diff(xs) < 0) else None
        qs = np.stack([arr[1::2][order] if order is not None else arr[1::2] for arr in cos], axis=1)
        signs = np.ones(count)
        prev = qs[0]
        for i in range(1, count):
            if float(np.dot(prev, qs[i])) < 0.0:
                signs[i] = -1.0
                prev = -qs[i]
            else:
                prev = qs[i]
        if np.any(signs < 0.0):
            raw_signs = np.ones(count)
            if order is not None:
                raw_signs[order] = signs
            else:
                raw_signs = signs
            for c in cs:
                for attr in ("co", "handle_left", "handle_right"):
                    buf = np.empty(2 * count)
                    c.keyframe_points.foreach_get(attr, buf)
                    buf[1::2] *= raw_signs
                    c.keyframe_points.foreach_set(attr, buf)
                c.update()
        step += 1
        if step % per_step == 0:
            yield
    for key in sorted(k for k in curves if k[0].endswith(EULER)):
        c = curves[key]
        count = len(c.keyframe_points)
        if count < 2:
            continue
        co = np.empty(2 * count)
        c.keyframe_points.foreach_get("co", co)
        xs, ys = co[0::2], co[1::2]
        order = np.argsort(xs, kind="stable") if np.any(np.diff(xs) < 0) else None
        ys_ord = ys[order] if order is not None else ys
        deltas = np.zeros(count)
        prev = float(ys_ord[0])
        for i in range(1, count):
            turns = round((prev - float(ys_ord[i])) / (2.0 * math.pi))
            deltas[i] = 2.0 * math.pi * turns
            prev = float(ys_ord[i]) + deltas[i]
        if np.any(deltas != 0.0):
            raw_deltas = np.zeros(count)
            if order is not None:
                raw_deltas[order] = deltas
            else:
                raw_deltas = deltas
            for attr in ("co", "handle_left", "handle_right"):
                buf = np.empty(2 * count)
                c.keyframe_points.foreach_get(attr, buf)
                buf[1::2] += raw_deltas
                c.keyframe_points.foreach_set(attr, buf)
            c.update()
        step += 1
        if step % per_step == 0:
            yield


def _owned_base_bag(copy):
    """Bottom playing layer of ``copy``'s job-owned underlay Action (``motion_between_seam.person_under``), or None."""
    ad = copy.animation_data
    action = ad.action if ad is not None else None
    slot = ad.action_slot if ad is not None else None
    if action is None or slot is None or len(action.layers) < 2 or action.layers[0] == action.layers.active:
        return None
    strips = action.layers[0].strips
    return strips[0].channelbag(slot) if strips else None


def prepare_seam_neighbors_steps(copy, target, first, last, per_step=8):
    """Normalize ``copy``'s baked rotation sequences, then insert one continuous exterior neighbour key from the base
    layer on each side of ``[first, last]`` so ``AUTO_CLAMPED`` inner seam tangents match the merged curve's. Prefers
    ``copy``'s job-owned underlay layer (and never holds live ``target`` FCurve wrappers across yields).
    Steps: yields every ``per_step`` curves. Returns ``touched`` for ``restore_seam_neighbors_steps``."""
    from . import anim_channels, motion_layers
    yield from normalize_baked_rotations_steps(copy)
    gen_bag = anim_channels.channelbag(copy)
    owned_base = _owned_base_bag(copy)
    orig_bag = owned_base if owned_base is not None else motion_layers.base_bag(target)
    if gen_bag is None or orig_bag is None:
        return []
    gen_curves = {(c.data_path, c.array_index): c for c in gen_bag.fcurves}
    orig_curves = {(c.data_path, c.array_index): c for c in orig_bag.fcurves}
    quat_signs = {}
    for path in {p for p, _ in gen_curves if p.endswith(QUATERNION)}:
        keys = [(path, i) for i in range(4)]
        if all(k in gen_curves and k in orig_curves for k in keys):
            s0 = -1.0 if Quaternion([gen_curves[k].evaluate(first) for k in keys]).dot(
                Quaternion([orig_curves[k].evaluate(first) for k in keys])) < 0.0 else 1.0
            s1 = -1.0 if Quaternion([gen_curves[k].evaluate(last) for k in keys]).dot(
                Quaternion([orig_curves[k].evaluate(last) for k in keys])) < 0.0 else 1.0
            quat_signs[path] = (s0, s1)
    touched = []
    for count, (key, gc) in enumerate(gen_curves.items(), 1):
        if orig_curves is None:
            orig_bag = motion_layers.base_bag(target)
            orig_curves = {(c.data_path, c.array_index): c for c in orig_bag.fcurves} if orig_bag is not None else {}
        oc = orig_curves.get(key)
        if oc is not None:
            prev_k, next_k = _neighbor_keys(oc, first, last)
            if prev_k is not None or next_k is not None:
                path = key[0]
                if path in quat_signs:
                    s0, s1 = quat_signs[path]
                    d0 = d1 = 0.0
                elif path.endswith(EULER):
                    s0 = s1 = 1.0
                    d0 = 2.0 * math.pi * round((gc.evaluate(first) - oc.evaluate(first)) / (2.0 * math.pi))
                    d1 = 2.0 * math.pi * round((gc.evaluate(last) - oc.evaluate(last)) / (2.0 * math.pi))
                else:
                    s0 = s1 = 1.0
                    d0 = d1 = 0.0
                added = []
                if prev_k is not None:
                    gc.keyframe_points.insert(prev_k[0], s0 * prev_k[1] + d0, options={'FAST'})
                    added.append(prev_k[0])
                if next_k is not None:
                    gc.keyframe_points.insert(next_k[0], s1 * next_k[1] + d1, options={'FAST'})
                    added.append(next_k[0])
                for pt in gc.keyframe_points:
                    if any(abs(pt.co.x - ax) < 1e-4 for ax in added):
                        pt.handle_left_type = pt.handle_right_type = 'FREE'
                    elif prev_k is not None and abs(pt.co.x - first) < 1e-4:
                        pt.handle_left_type = 'FREE'
                    elif next_k is not None and abs(pt.co.x - last) < 1e-4:
                        pt.handle_right_type = 'FREE'
                gc.update()
                touched.append((gc, prev_k is not None, next_k is not None))
        if count % per_step == 0:
            if owned_base is None:
                orig_bag = orig_curves = oc = None
            yield
    return touched


def restore_seam_neighbors_steps(touched, first, last, per_step=8):
    """Remove temporary exterior neighbour keys inserted by ``prepare_seam_neighbors_steps``."""
    from . import timer_jobs
    if timer_jobs.leaving():
        return
    for count, (gc, had_prev, had_next) in enumerate(touched, 1):
        for pt in reversed([k for k in gc.keyframe_points if k.co.x < first - 1e-6 or k.co.x > last + 1e-6]):
            gc.keyframe_points.remove(pt, fast=True)
        for pt in gc.keyframe_points:
            if had_prev and abs(pt.co.x - first) < 1e-4:
                pt.handle_left_type = 'AUTO_CLAMPED'
            elif had_next and abs(pt.co.x - last) < 1e-4:
                pt.handle_right_type = 'AUTO_CLAMPED'
        gc.update()
        if count % per_step == 0:
            yield


@contextlib.contextmanager
def seam_neighbors(copy, target, first, last):
    """Synchronous context-manager wrapper around ``prepare_seam_neighbors_steps`` / ``restore_seam_neighbors_steps``."""
    from .motion_steps import drain
    touched = drain(prepare_seam_neighbors_steps(copy, target, first, last))
    try:
        yield
    finally:
        drain(restore_seam_neighbors_steps(touched, first, last))
