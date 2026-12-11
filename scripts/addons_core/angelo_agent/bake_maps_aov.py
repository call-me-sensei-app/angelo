# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Single-session multi-AOV PBR baking and direct C++ low-poly geometry evaluation.

Bundles compatible PBR steps of a ``TargetPlan`` (``NORMAL`` + ``EMIT`` maps, plus high-to-low
``LOW_POSITION``/``LOW_NORMAL``) into ONE ``object.bake(..., angelo_passes=...)`` call and ONE Cycles
session, so depsgraph evaluation, BVH build, UV rasterization, high-to-low raycasting, shader evaluation
and margin computation all run once instead of once per map. Main thread only.
"""

import os

from . import bake_maps_emit as graph
from .bake_maps_nodes import EMITS as NODE
from .bake_maps_spec import HIGH_POSITION, LOW_NORMAL, LOW_POSITION

AOV_PREFIX = "__angelo_aov_"
LOW_GEOM_KEYS = frozenset({LOW_POSITION, LOW_NORMAL})


def enabled():
    """Whether single-session multi-AOV PBR bundling is active on this build."""
    if os.environ.get("ANGELO_BAKE_DISABLE_AOV"):
        return False
    from .bake_maps_steps import multi_pass
    try:
        return bool(multi_pass())
    except (AttributeError, RuntimeError):
        return False


def _has_node_map(step):
    """Node-map steps stay standalone so ``bake_maps_emit.check_wiring`` verifies them directly."""
    emits = step.emits
    if isinstance(emits, tuple) and emits and emits[0] == NODE:
        return True
    if isinstance(emits, tuple) and len(emits) == 2 and emits[0] == graph.PACK:
        return any(isinstance(k, str) and k.startswith(NODE + ":") for k in emits[1])
    return False


def _flatten_keys(members):
    keys = []
    for member in members:
        if isinstance(member.key, tuple):
            keys.extend(member.key)
        else:
            keys.append(member.key)
    return tuple(keys)


def _make_bundle(members):
    """Build a bundled ``Step`` from >=2 ordered member steps, or unwrap a single member."""
    from .bake_maps_plan import Step
    if len(members) == 1:
        return members[0]
    first = members[0]
    return Step(
        key=_flatten_keys(members),
        bake_type=first.bake_type,
        from_sources=first.from_sources,
        samples=first.samples,
        emits=None,
        bundle=tuple(members),
    )


def bundle_steps(steps, high_to_low, opaque_surface):
    """Collapse compatible PBR steps (same ``from_sources`` and ``samples``) into one multi-AOV step.

    When ``opaque_surface`` is True (no transparency or partial-weight closures), tangent-space ``NORMAL``
    becomes pass 0 with the original material output untouched and all compatible ``EMIT`` maps ride as
    ``ShaderNodeOutputAOV`` passes. Otherwise pass 0 is the first ``EMIT`` map and the remaining ``EMIT``
    maps ride as AOVs. For high-to-low height bakes, ``LOW_POSITION`` and ``LOW_NORMAL`` are absorbed as
    direct C++ geometry passes inside the same call.
    """
    if not enabled() or len(steps) < 2:
        return steps

    emit_indices = []
    normal_index = None
    low_geom_indices = []
    target_samples = None

    for idx, step in enumerate(steps):
        if step.bundle:
            continue
        if step.bake_type == "EMIT" and step.from_sources == high_to_low and step.key != graph.COVERAGE:
            if _has_node_map(step):
                continue
            if target_samples is None:
                target_samples = step.samples
            if step.samples == target_samples:
                emit_indices.append(idx)
        elif (opaque_surface and normal_index is None and step.bake_type == "NORMAL"
              and step.key == "NORMAL" and step.from_sources == high_to_low):
            if target_samples is None:
                target_samples = step.samples
            if step.samples == target_samples:
                normal_index = idx

    # Absorb LOW_POSITION / LOW_NORMAL into the high-to-low bundle when HIGH_POSITION is bundled.
    has_high_pos = any(steps[i].key == HIGH_POSITION for i in emit_indices)
    if high_to_low and has_high_pos:
        for idx, step in enumerate(steps):
            if not step.from_sources and step.bake_type == "EMIT" and step.key in LOW_GEOM_KEYS:
                low_geom_indices.append(idx)

    members = []
    if normal_index is not None:
        members.append(steps[normal_index])
    members.extend(steps[i] for i in emit_indices)
    members.extend(steps[i] for i in low_geom_indices)

    if len(members) < 2:
        return steps

    absorbed = set(emit_indices) | set(low_geom_indices)
    if normal_index is not None:
        absorbed.add(normal_index)
    insert_at = min(absorbed)

    bundled = _make_bundle(members)
    result = []
    for idx, step in enumerate(steps):
        if idx == insert_at:
            result.append(bundled)
        if idx not in absorbed:
            result.append(step)
    return result


def split_bundle(step):
    """Split a bundled step into two smaller steps when memory budgets are tight."""
    members = list(step.bundle)
    if len(members) <= 1:
        return members
    low_geom = [m for m in members if m.key in LOW_GEOM_KEYS]
    primary_and_aovs = [m for m in members if m.key not in LOW_GEOM_KEYS]
    if len(primary_and_aovs) <= 1:
        # Only primary + low_geom left: emit each standalone so memory drops to 1 image at a time.
        return members
    half = (len(primary_and_aovs) + 1) // 2
    left = primary_and_aovs[:half]
    right = primary_and_aovs[half:]
    if low_geom:
        if any(m.key == HIGH_POSITION for m in left):
            left.extend(low_geom)
        elif any(m.key == HIGH_POSITION for m in right):
            right.extend(low_geom)
        else:
            return [_make_bundle(left), _make_bundle(right), *low_geom]
    out = []
    for group in (left, right):
        # If a half became (HIGH_POSITION, LOW_POSITION, LOW_NORMAL), keep as bundle; if only LOW_GEOM, unwrap.
        if all(m.key in LOW_GEOM_KEYS for m in group):
            out.extend(group)
        else:
            out.append(_make_bundle(group))
    return out


def fit_batches(plans, size, image_format, gpu, memory, memory_needed, lights_type):
    """Split oversized ``LIGHTS`` or multi-AOV bundled steps until peak memory fits under ``memory``."""
    from .bake_maps_plan import Step
    needed = memory_needed(plans, size, image_format, gpu)
    while memory and needed > memory:
        batches = [(len(step.bundle) if getattr(step, "bundle", ()) else len(step.key), plan, index)
                   for plan in plans for index, step in enumerate(plan.steps)
                   if (step.bake_type == lights_type and len(step.key) > 1)
                   or len(getattr(step, "bundle", ())) > 1]
        if not batches:
            break
        _count, plan, index = max(batches, key=lambda found: found[0])
        step = plan.steps[index]
        if getattr(step, "bundle", ()):
            plan.steps[index:index + 1] = split_bundle(step)
        else:
            half = (len(step.key) + 1) // 2
            plan.steps[index:index + 1] = [Step(keys, lights_type, step.from_sources, step.samples)
                                           for keys in (step.key[:half], step.key[half:])]
        needed = memory_needed(plans, size, image_format, gpu)
    return needed


def bundle_kept(step, kept_single):
    """Total float32 components read back per texel across all members of ``step.bundle``."""
    return sum(kept_single(member) for member in step.bundle)


def bundle_passes(step):
    """Number of output images held simultaneously by a bundled step."""
    return len(step.bundle)


def _aov_pairs(members):
    """``[(aov_name, member_emits), ...]`` for all AOV members (indices >= 1 excluding low-poly geometry)."""
    pairs = []
    for idx, member in enumerate(members[1:]):
        if member.key not in LOW_GEOM_KEYS:
            pairs.append((f"{AOV_PREFIX}{idx}", member.emits))
    return pairs


def prepare_bundle_images(run, scratch_image):
    """Create scratch images for every additional member (indices >= 1) of a bundled step."""
    images = run.notes["images"]
    for _member in run.step.bundle[1:]:
        run.images.append(scratch_image(run.size, run.plan.tiles, records=images))


def prepare_bundle(run, ao):
    """Attach the temporary single-session multi-AOV node graph to every material the bundled step shades."""
    members = run.step.bundle
    primary_channel = members[0].emits if members[0].bake_type == "EMIT" else None
    aov_channels = _aov_pairs(members)
    if primary_channel is None and not aov_channels:
        return
    scene = run.scene
    for material in run.plan.step_materials(run.step):
        record = graph.new_record(material, scene)
        run.notes["graphs"].append(record)
        graph.emit_multi(material, primary_channel, aov_channels, record, ao, run.plan.mesh, scene=scene)


def passes_spec(run):
    """``object.bake`` ``angelo_passes`` string for a bundled step."""
    members = run.step.bundle
    lines = [f"{members[0].bake_type}\t\t{run.images[0].name}"]
    for idx, (member, image) in enumerate(zip(members[1:], run.images[1:])):
        if member.key == LOW_POSITION:
            lines.append(f"LOW_POSITION\t\t{image.name}")
        elif member.key == LOW_NORMAL:
            lines.append(f"LOW_NORMAL\t\t{image.name}")
        else:
            lines.append(f"AOV\t{AOV_PREFIX}{idx}\t{image.name}")
    return "\n".join(lines)


def read_bundle(run, width_of):
    """Read back every scratch image in ``run.images`` for a bundled step into ``{sum_key: [(tile, array)]}``."""
    arrays = {}
    for idx, (member, image) in enumerate(zip(run.step.bundle, run.images)):
        key = member.key
        geometry = (key in LOW_GEOM_KEYS or key == HIGH_POSITION
                    or (isinstance(member.emits, tuple) and member.emits[0] == "GEOMETRY"))
        packed = isinstance(key, tuple)
        width = 4 if geometry else 3 if packed else width_of(key)
        tiles = run._read_image(image, key, width, geometry=geometry, packed=packed, masks=(idx == 0))
        if packed:
            for part_idx, part in enumerate(key):
                arrays[part] = [(number, values[..., part_idx:part_idx + 1]) for number, values in tiles]
        else:
            arrays[key] = tiles
    return arrays
