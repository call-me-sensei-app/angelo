# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Switch dependency discovery and exact constancy proof for In-between on control rigs (doc/angelo/ai_motion.rst,
"In-between on a control rig").

Before baking, every animated input that can change how the body bones are solved in the mode held at the gap's start
must be proven to hold one exact value across ``[first, last]``:
* drivers and keyed settings on both playback owners (the rig Object and its Armature datablock, including ``data.``
  paths on the object), walked transitively through intermediate unkeyed helper properties and transform-reading
  drivers;
* genuinely inactive branches (zero-influence constraints and zero-weight Armature targets) are skipped so switches on
  inactive branches change freely;
* curves are proven flat only with exact equality on keys and level Bezier handles (no epsilon that could hide a
  thresholded driver flip such as ``v >= 0.5``), with explicit refusal for unproven interpolations, non-Constant
  extrapolation beyond curve ends, modifiers, or baked samples.
"""

import math
import re

import bpy

from .ui_text import n_

SCENE_INPUTS = n_("{name}'s drivers ({drivers}) read the scene or run a Python expression, which the in-between can't "
                  "measure its motion under: make them read the rig itself with a simple expression, or bake them into "
                  "keys, then try again")

_BONE = re.compile(r'^pose\.bones\["((?:[^"\\]|\\.)*)"\]')
_DATA_BONE = re.compile(r'^data\.bones\["((?:[^"\\]|\\.)*)"\]')
_SINGLE_QUOTE_SUB = re.compile(r"\['((?:[^'\\]|\\.)*)'\]")
_TRANSFORM = ("location", "rotation_quaternion", "rotation_euler", "rotation_axis_angle", "scale")
_OBJECT_TRANSFORM = _TRANSFORM + tuple("delta_" + t for t in _TRANSFORM)
_VEC3_ATTR = {"x": 0, "y": 1, "z": 2}
_QUAT_ATTR = {"w": 0, "x": 1, "y": 2, "z": 3}


def _norm_quotes(path):
    return _SINGLE_QUOTE_SUB.sub(lambda m: '["%s"]' % m.group(1).replace('"', '\\"'), path or "")


def _canon(owner, rig, path):
    """Canonical ``rig``-relative RNA path across both ``rig`` and ``rig.data``."""
    text = _norm_quotes(path)
    if not text:
        return ""
    if owner is rig.data:
        return ("data" + text) if text.startswith("[") else ("data." + text)
    if text.startswith("data.["):
        return "data" + text[5:]
    return text


def _split_index(path):
    """(base_path, index, has_explicit_index) from an RNA path with optional ``[i]`` or ``.x/.y/.z/.w``."""
    if path.endswith("]") and "[" in path and path[path.rfind("[") + 1:-1].isdigit():
        return path[:path.rfind("[")], int(path[path.rfind("[") + 1:-1]), True
    stem, dot, attr = path.rpartition(".")
    if dot and attr in _QUAT_ATTR:
        tail = stem.rsplit(".", 1)[-1]
        if tail.endswith("rotation_quaternion"):
            return stem, _QUAT_ATTR[attr], True
        if attr in _VEC3_ATTR and tail in ("location", "rotation_euler", "scale",
                                           "delta_location", "delta_rotation_euler", "delta_scale"):
            return stem, _VEC3_ATTR[attr], True
    return path, 0, False


def _bone_of(path):
    match = _BONE.match(path)
    if match is None:
        return None
    from .motion_control_rig import _unescape
    return _unescape(match.group(1)), path[match.end():].lstrip(".")


def _data_bone_of(path):
    match = _DATA_BONE.match(path)
    if match is None:
        return None
    from .motion_control_rig import _unescape
    return _unescape(match.group(1)), path[match.end():].lstrip(".")


def _curve_muted(curve):
    return bool(curve.mute or (curve.group is not None and curve.group.mute))


def _switch_curves(rig):
    """{(data path, index): curve} of ``rig``'s bottom layer, the one layer an in-between admits as playing."""
    from .motion_layers import base_bag
    bag = base_bag(rig)
    return {(c.data_path, c.array_index): c for c in (bag.fcurves if bag is not None else ()) if not _curve_muted(c)}


def _all_switch_curves(rig):
    """{(canonical path, index): [(is_data, playing curve)]} across both ``rig`` (bottom layer) and ``rig.data`` (every
    playing layer), skipping muted curves and muted groups."""
    from .motion_layers import base_bag, playing_curves
    out = {}
    bag = base_bag(rig)
    for c in (bag.fcurves if bag is not None else ()):
        if not _curve_muted(c):
            out.setdefault((_canon(rig, rig, c.data_path), c.array_index), []).append((False, c))
    for c in playing_curves(rig.data):
        if not _curve_muted(c):
            out.setdefault((_canon(rig.data, rig, c.data_path), c.array_index), []).append((True, c))
    return out


def _constraint_input_active(evaluated, bone_name, rest):
    """Whether constraint channel ``rest`` (starting with ``constraints[``) on reached ``bone_name`` (or the rig
    object when None) matters in ``evaluated``: the constraint's own ``influence``, ``enabled`` and ``mute`` always
    count; other settings (including Armature ``targets[...].weight``, even when starting at zero) count only while
    the containing constraint can play."""
    from .motion_world import _subscripts
    subs = _subscripts(rest)
    if not subs or subs[0][1] != "constraints":
        return True
    end = subs[0][0]
    setting = rest[end + 1:].strip(".")
    if setting in ("influence", "enabled", "mute"):
        return True
    if evaluated is None or (bone_name is not None and bone_name not in evaluated.pose.bones):
        return True
    prefix = ('pose.bones["%s"].' % bpy.utils.escape_identifier(bone_name)) if bone_name is not None else ""
    try:
        con = evaluated.path_resolve(prefix + rest[:end + 1])
    except ValueError:
        return True
    return bool(con.enabled and con.influence > 0.0)


def _bone_inputs(curves, bones, written, evaluated=None):
    """Keyed solver channels placing ``bones`` or setting their active constraints / Armature Bone RNA properties
    (custom properties on PoseBones or Armature Bones are never direct inputs; they are followed only from solver
    driver reads)."""
    out = set()
    for path, index in curves:
        found = _bone_of(path)
        if found is not None and found[0] in bones:
            if found[1].startswith("constraints["):
                if _constraint_input_active(evaluated, found[0], found[1]):
                    out.add((path, index))
            elif found[1] in _TRANSFORM and found[0] not in written:
                out.add((path, index))
            continue
        dfound = _data_bone_of(path)
        if dfound is not None and dfound[0] in bones and dfound[1] and not dfound[1].startswith("["):
            out.add((path, index))
    return out


def _placing(evaluated, bone, space):
    """Bones whose channels place ``bone`` as a driver reads it in ``space``."""
    from .motion_control_rig import _closure, _deps
    if space == 'TRANSFORM_SPACE':
        return {bone}
    if space == 'WORLD_SPACE':
        return {bone} | {b for b, _ in _closure(evaluated, bone)[0]}
    pb = evaluated.pose.bones[bone]
    out = {bone}
    for other in _deps(pb)[0]:
        if (pb.parent is None or other != pb.parent.name) and other in evaluated.pose.bones:
            out |= {other} | {b for b, _ in _closure(evaluated, other)[0]}
    return out


def _driver_index(rig):
    """All active drivers across ``rig`` and ``rig.data``, indexed by canonical target key and path."""
    items, by_key, by_path = [], {}, {}
    for owner in (rig, rig.data):
        ad = owner.animation_data
        for driver in (ad.drivers if ad is not None else ()):
            if driver.mute:
                continue
            cpath = _canon(owner, rig, driver.data_path)
            entry = (owner, driver, cpath, driver.array_index)
            items.append(entry)
            by_key.setdefault((cpath, driver.array_index), []).append(entry)
            by_path.setdefault(cpath, []).append(entry)
    return items, by_key, by_path


def _is_seed_driver(cpath, reached, evaluated=None):
    """Whether a driver on ``cpath`` directly affects the solve of ``reached`` bones (custom properties on PoseBones
    or Armature Bones are never seeds: they are followed only when an active solver driver reads them)."""
    found = _bone_of(cpath)
    if found is not None:
        if found[0] not in reached or not found[1] or found[1].startswith("["):
            return False
        if found[1].startswith("constraints["):
            return _constraint_input_active(evaluated, found[0], found[1])
        return True
    dfound = _data_bone_of(cpath)
    if dfound is not None:
        return dfound[0] in reached and bool(dfound[1]) and not dfound[1].startswith("[")
    if cpath.startswith("constraints["):
        return _constraint_input_active(evaluated, None, cpath)
    return cpath in _OBJECT_TRANSFORM or cpath == "data.pose_position"


def _same_id(target_id, ref):
    return target_id is not None and getattr(target_id, "original", target_id) == getattr(ref, "original", ref)


def _variable_deps(rig, evaluated, variable, curves, written, items, by_key, by_path):
    """(keyed channels added, upstream driver entries to follow) for one driver variable."""
    channels, upstream = set(), []
    targets = variable.targets[:1] if variable.type == 'SINGLE_PROP' else variable.targets
    for target in targets:
        tid = target.id
        owner = rig if _same_id(tid, rig) else rig.data if _same_id(tid, rig.data) else None
        if owner is None:
            continue
        if variable.type == 'SINGLE_PROP':
            raw = target.data_path or ""
            if not raw:
                continue
            cpath, idx, has_idx = _split_index(_canon(owner, rig, raw))
            found = _bone_of(cpath)
            if found is not None and found[0] in written and found[1] in _TRANSFORM:
                continue
            if has_idx:
                channels.add((cpath, idx))
                upstream.extend(by_key.get((cpath, idx), ()))
            else:
                matched = [(p, i) for p, i in curves if p == cpath]
                channels.update(matched or [(cpath, 0)])
                upstream.extend(by_path.get(cpath, ()))
            continue
        if owner is not rig:
            continue
        space = getattr(target, "transform_space", 'WORLD_SPACE')
        bone = getattr(target, "bone_target", "")
        if bone and bone in evaluated.pose.bones:
            placing = _placing(evaluated, bone, space)
            channels |= _bone_inputs(curves, placing, written, evaluated)
            for entry in items:
                f = _bone_of(entry[2])
                if f is not None and f[0] in placing and (
                        (f[1].startswith("constraints[") and _constraint_input_active(evaluated, f[0], f[1]))
                        or (f[1] in _TRANSFORM and f[0] not in written)):
                    upstream.append(entry)
                else:
                    df = _data_bone_of(entry[2])
                    if df is not None and df[0] in placing and df[1] and not df[1].startswith("["):
                        upstream.append(entry)
        if space == 'WORLD_SPACE' or not bone:
            channels |= {(p, i) for p, i in curves if p in _OBJECT_TRANSFORM or (
                p.startswith("constraints[") and _constraint_input_active(evaluated, None, p))}
            upstream.extend(e for e in items if e[2] in _OBJECT_TRANSFORM or (
                e[2].startswith("constraints[") and _constraint_input_active(evaluated, None, e[2])))
    return channels, upstream


def _affecting_curves(rig, evaluated, body, written=()):
    """(canonical targets, curves_by_key) in a single playing-curve index pass."""
    from .motion_control_rig import _closure
    reached = set(body)
    for name in body:
        if name in evaluated.pose.bones:
            reached |= {b for b, _ in _closure(evaluated, name)[0]}
    curves = _all_switch_curves(rig)
    out = {(p, i) for p, i in _bone_inputs(curves, reached, written, evaluated)
           if ".constraints[" in p or p.startswith("data.bones[")}
    out |= {(p, i) for p, i in curves if p.startswith("constraints[") and _constraint_input_active(evaluated, None, p)}
    items, by_key, by_path = _driver_index(rig)
    queue = [e for e in items if _is_seed_driver(e[2], reached, evaluated)]
    seen = set()
    while queue:
        entry = queue.pop()
        token = (id(entry[0]), entry[1].data_path, entry[1].array_index)
        if token in seen:
            continue
        seen.add(token)
        for variable in entry[1].driver.variables:
            ch, up = _variable_deps(rig, evaluated, variable, curves, written, items, by_key, by_path)
            out |= ch
            queue.extend(up)
    return out, curves


def affecting(rig, evaluated, body, written=()):
    """Canonical ``(path, index)`` switch inputs that can change ``body`` bones in the solve evaluated on
    ``evaluated``, traced transitively across both ``rig`` and ``rig.data`` (excluding genuinely inactive branches)."""
    return _affecting_curves(rig, evaluated, body, written)[0]


def _flat(point, value, side):
    return getattr(point, "handle_" + side)[1] == value


def held(curve, first, last):
    """None when ``curve`` plays one exact value through ``[first, last]``, proven from its keys (no tolerance that a
    thresholded driver like ``v >= 0.5`` could cross): every overlapping segment is Constant, Linear or level Bezier
    with exact equal keys and handles, Constant extrapolation beyond curve ends, and no active modifiers or baked
    samples; else the first time where constancy cannot be proven."""
    import numpy as np
    if any(not m.mute for m in curve.modifiers) or len(curve.sampled_points):
        return round(float(first), 3)
    points = curve.keyframe_points
    count = len(points)
    if not count:
        return None
    times = np.empty(2 * count)
    points.foreach_get("co", times)
    times = times[0::2]
    order = np.argsort(times, kind="stable") if np.any(np.diff(times) < 0) else None
    if order is not None:
        times = times[order]

    def point(i):
        return points[int(order[i]) if order is not None else i]
    value = curve.evaluate(first)
    if curve.extrapolation != 'CONSTANT' and (first < times[0] or last > times[-1]):
        return round(float(max(first, min(times[-1], last))), 3)
    start = max(int(np.searchsorted(times, first, side="right")) - 1, 0)
    stop = min(int(np.searchsorted(times, last, side="left")), count - 1)
    for i in range(start, stop):
        a, b = point(i), point(i + 1)
        if b.co[0] <= first or a.co[0] >= last:
            continue
        level = a.co[1] == value and b.co[1] == value
        shape = a.interpolation in ('CONSTANT', 'LINEAR') or (
            a.interpolation == 'BEZIER' and _flat(a, value, "right") and _flat(b, value, "left"))
        if a.interpolation == 'CONSTANT':   # Plays a's value up to b: b's own value only from b on.
            level = a.co[1] == value and (b.co[0] > last or b.co[1] == value)
        if not (level and shape):
            step = a.interpolation == 'CONSTANT' and a.co[1] == value
            return round(b.co[0] if step else max(a.co[0], first), 3)
    return None


def _resolve_batch(rig, batch):
    """Resolve the ``(cpath, is_data, raw_path, index)`` channels in ``batch`` from the current playing channelbags
    via Blender's native ``fcurves.find`` (a C linear scan of each target channelbag per requested path, returning
    the first matching curve without rebuilding the Python playing-curve index)."""
    from .motion_layers import _playing_bags, base_bag
    rig_bag = base_bag(rig) if any(not s[1] for s in batch) else None
    data_bags = [bag for _, bag in _playing_bags(rig.data)] if any(s[1] for s in batch) else ()
    out = []
    for cpath, is_data, raw_path, idx in batch:
        bags = data_bags if is_data else ((rig_bag,) if rig_bag is not None else ())
        for bag in bags:
            curve = bag.fcurves.find(raw_path, index=idx)
            if curve is not None and not _curve_muted(curve):
                out.append((cpath, curve))
    return out


def switch_change_steps(rig, evaluated, body, first, last, written=(), per_step=8):
    """``switch_change`` as steps (motion_steps): discovers affected inputs and their channel descriptors in one
    Python index pass while ``evaluated`` is valid, reuses the first batch directly, and resolves each resumed
    batch's requested paths via ``_resolve_batch`` (native ``fcurves.find`` linear scan per path) so no live FCurve
    wrapper crosses a yield and the Python curve index is never rebuilt."""
    targets, curves = _affecting_curves(rig, evaluated, body, written)
    specs, seen_specs, first_curves = [], set(), {}
    curve = None
    for key in sorted(targets):
        for is_data, curve in curves.get(key, ()):
            spec = (key[0], is_data, curve.data_path, curve.array_index)
            if spec not in seen_specs:
                seen_specs.add(spec)
                specs.append(spec)
            first_curves.setdefault(spec, []).append(curve)
    evaluated = curves = curve = None
    for start in range(0, len(specs), per_step):
        batch = specs[start:start + per_step]
        if start == 0:
            resolved = [(spec[0], curve) for spec in batch for curve in first_curves.get(spec, ())]
            first_curves = None
        else:
            resolved = _resolve_batch(rig, batch)
        for cpath, curve in resolved:
            time = held(curve, first, last)
            if time is not None:
                return cpath, time
        resolved = curve = None
        if start + per_step < len(specs):
            yield
    return None


def switch_change(rig, evaluated, body, first, last, written=()):
    """(the switch's canonical data path, the time) of the first switch input that can change the written bones and
    doesn't hold one exact value through ``[first, last]``, or None."""
    from .motion_steps import drain
    return drain(switch_change_steps(rig, evaluated, body, first, last, written))


def scene_inputs(rig):
    """Drivers of ``rig`` and its armature whose inputs the job's work scene can't reproduce."""
    found = []
    for owner in (rig, rig.data):
        for driver in (owner.animation_data.drivers if owner.animation_data else ()):
            python = driver.driver.type == 'SCRIPTED' and not driver.driver.is_simple_expression
            scene = python or any(variable.type == 'CONTEXT_PROP' or any(
                getattr(t, "id_type", None) == 'SCENE' or isinstance(t.id, bpy.types.Scene) for t in variable.targets)
                for variable in driver.driver.variables)
            if scene and driver.data_path not in found:
                found.append(driver.data_path)
    return found


def refuse_steps(runner, plan, per_step=8):
    """Rig-stage refusals on ``runner.target`` as steps: scene/Python drivers on any rig; on a control rig (``plan``),
    any switch input that can change the written bones, evaluated at the actual gap start ``first``."""
    from . import timer_jobs
    from .job_motion import refusal
    from .job_motion_between import SWITCHES
    first, last = runner.request["between"]
    found = scene_inputs(runner.target)
    if found:
        raise refusal(SCENE_INPUTS, "UNSUPPORTED", name=runner.name, drivers=", ".join(found[:3]))
    if plan is None:
        return
    from .motion_control_rig import _evaluate
    work = getattr(runner, "work", None)
    scene = work.scene if work is not None else bpy.context.scene
    probe_obj = runner.reader() if callable(getattr(runner, "reader", None)) else runner.copy
    current, sub = scene.frame_current, scene.frame_subframe
    try:
        scene.frame_set(int(first))
        found = yield from switch_change_steps(runner.target, _evaluate(probe_obj), set(plan.roles.values()),
                                               first, last, set(plan.order), per_step=per_step)
    finally:
        if not timer_jobs.leaving():
            restore_scene = work.scene if work is not None else scene
            if restore_scene is not None:
                restore_scene.frame_set(current, subframe=sub)
    if found is not None:
        raise refusal(SWITCHES, "VALIDATION", name=runner.name, channel=found[0], frame=found[1])


def refuse(runner, plan):
    """Synchronous ``refuse_steps`` (used at admission, hand-over, and tests)."""
    from .motion_steps import drain
    return drain(refuse_steps(runner, plan))
