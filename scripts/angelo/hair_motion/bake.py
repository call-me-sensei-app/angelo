# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Offline experimental bake from a motion.json. Run in a fresh background Angelo process."""

import hashlib
import json
from pathlib import Path
import sys
import tempfile
import time

import bpy
from mathutils.bvhtree import BVHTree
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from hair_motion.dynamics import Bundle, Section, bend_sequence, deform, length, wall_rows  # noqa: E402
from hair_motion import contact, folds  # noqa: E402
from hair_motion.neighbors import separate  # noqa: E402
from hair_motion.recipe import read_recipe  # noqa: E402


def _mesh(scene, name):
    obj = scene.objects.get(name)
    if obj is None or obj.type != 'MESH' or not obj.data.vertices:
        raise ValueError(f"Missing or empty mesh {name!r}")
    return obj


def _rigid(head, scale):
    matrix = np.array(head.matrix_world, dtype=float)
    rot = matrix[:3, :3]
    if (not np.isfinite(matrix).all() or not np.allclose(rot.T @ rot, np.eye(3), atol=1e-5)
            or np.linalg.det(rot) < 0):
        raise ValueError("The head transform must be rigid with unit scale")
    matrix[:3, 3] *= scale
    return matrix


def _trajectory(scene, head, locks, colliders, spec, scale):
    count = spec["substeps"]
    transforms = []
    initial = None
    objects = locks + colliders
    changing = set()
    for obj in colliders:
        if obj.modifiers or obj.data.shape_keys or obj.data.animation_data:
            changing.add(obj.name)
    for i in range((spec["frames"] - 1) * count + 1):
        frame, part = divmod(i, count)
        scene.frame_set(1 + frame, subframe=part / count)
        transforms.append(_rigid(head, scale))
        if not part:
            inv = head.matrix_world.inverted()
            current = np.array([inv @ o.matrix_world for o in objects])
            if initial is None:
                initial = current
            else:
                for j in np.flatnonzero(np.max(np.abs(current - initial), axis=(1, 2)) > 1e-6):
                    obj = objects[j]
                    if j < len(locks):
                        raise ValueError(f"{obj.name} moves relative to the head at frame {frame+1}")
                    changing.add(obj.name)
    scene.frame_set(1)
    return np.array(transforms), changing


def _surface(objects, inv, scale):
    if not objects:
        return None
    pts, faces = [], []
    deps = bpy.context.evaluated_depsgraph_get()
    for obj in objects:
        evaluated = obj.evaluated_get(deps)
        transform = inv @ evaluated.matrix_world
        base = len(pts)
        pts.extend((transform @ v.co) * scale for v in evaluated.data.vertices)
        faces.extend([i + base for i in face.vertices] for face in evaluated.data.polygons)
    if not faces:
        raise ValueError("No faces on the collider meshes")
    return BVHTree.FromPolygons(pts, faces)


def _indices(obj):
    attr = obj.data.attributes.get("angelo_hair_row")
    if attr is not None:
        if attr.data_type != 'INT' or attr.domain != 'POINT':
            raise ValueError(f"{obj.name} needs a point-domain integer angelo_hair_row attribute")
        values = np.empty(len(obj.data.vertices), dtype=np.int32)
        attr.data.foreach_get("value", values)
        return values
    raw = obj.get("angelo_hair_wall_meta")
    if not isinstance(raw, str):
        raise ValueError(f"{obj.name} has no row indices or Angelo wall metadata")
    meta = json.loads(raw)
    if not isinstance(meta, dict):
        raise ValueError(f"{obj.name} has invalid hair wall metadata")
    return wall_rows(meta, len(obj.data.vertices))


class Binding:
    def __init__(self, obj, inv, scale, surface):
        if (obj.library or obj.data.library or obj.data.users != 1 or obj.data.shape_keys
                or obj.modifiers or obj.data.is_editmode):
            raise ValueError(f"{obj.name} needs a local single-user mesh without modifiers or shape keys")
        self.obj = obj
        transform = np.array(inv @ obj.matrix_world)[:3] * scale
        self.origin = transform[:, 3]
        self.linear = transform[:, :3].T
        self.inverse = np.linalg.inv(transform[:, :3]).T
        co = np.empty(3 * len(obj.data.vertices), dtype=np.float32)
        obj.data.vertices.foreach_get("co", co)
        self.rest = co.reshape(-1, 3) @ transform[:, :3].T + self.origin
        self.section = Section(self.rest, _indices(obj))
        self.space = np.full(len(self.section.center), np.inf)
        self.faces = [tuple(p.vertices) for p in obj.data.polygons]
        if surface is not None:
            distances = np.array([surface.find_nearest(x)[3] for x in self.rest])
            np.minimum.at(self.space, self.section.row, distances)

    def stored(self, points, frame, ids):
        if frame == 1:
            return self.rest[ids]
        local = ((points[ids] - self.origin) @ self.inverse).astype(np.float32)
        return local @ self.linear + self.origin

    def linear_playback(self):
        # KEY_LINEAR controls shape interpolation. The time curves must
        # also be linear for all objects to traverse each interval in sync.
        from bpy_extras.anim_utils import action_get_channelbag_for_slot
        animation = self.obj.data.shape_keys.animation_data
        bag = action_get_channelbag_for_slot(animation.action, animation.action_slot)
        curve = bag.fcurves.find("eval_time")
        for key in curve.keyframe_points:
            key.interpolation = 'LINEAR'
        curve.update()

    def insert(self, points, frame):
        if frame == 1:
            key = self.obj.shape_key_add(name="Basis", from_mix=False)
            keys = self.obj.data.shape_keys
            keys.use_relative = False
        else:
            keys = self.obj.data.shape_keys
            previous = keys.key_blocks[-1].frame
            keys.eval_time = previous + 10.
            key = self.obj.shape_key_add(name=f"Motion {frame:03d}", from_mix=False)
            local = np.ascontiguousarray((points - self.origin) @ self.inverse, dtype=np.float32)
            key.points.foreach_set("co", local.ravel())
        key.interpolation = 'KEY_LINEAR'
        keys.eval_time = key.frame
        # Blender stores normalized key positions as floats. Key the actual sequence,
        # which can gradually depart from its nominal ten-unit spacing on long takes.
        if keys.eval_time != key.frame or (frame > 1 and key.frame <= previous):
            raise RuntimeError(f"Unexpected absolute key time for {self.obj.name} at frame {frame}")
        if not keys.keyframe_insert(data_path="eval_time", frame=frame):
            raise RuntimeError(f"Cannot key {self.obj.name} at frame {frame}")


def _tree(points, faces):
    return BVHTree.FromPolygons(points.tolist(), faces)


def _clear_contacts(scene, head, colliders, changing, scale, bindings, bundle, bends, rest_surface, compression):
    """Check the actual triangles and retry only touching clumps at a lower gain for the whole take."""
    if not colliders and not compression:
        return {}, {}, {}
    moving = [o for o in colliders if o.name in changing]
    fixed = [o for o in colliders if o.name not in changing]
    static = _surface(fixed, head.matrix_world.inverted(), scale) if moving else rest_surface
    gains = {}
    squeezes = {}
    active = np.arange(len(bindings))
    for attempt in range(9):
        hits = {}
        for frame, bend in enumerate(bends, 1):
            if moving:
                scene.frame_set(frame)
                dynamic = _surface(moving, head.matrix_world.inverted(), scale)
            else:
                dynamic = None
            turn = bundle.turns(bend[active], active)
            centers = deform(bundle.rest[active], turn)
            for j, i in enumerate(active):
                binding = bindings[i]
                name = binding.obj.name
                if name in hits:
                    continue
                points = binding.section.positions(centers[j], turn[j])
                tree = _tree(points, binding.faces)
                if compression:
                    try:
                        amount = folds.resolve(tree, binding.faces, points, binding.section.row,
                                               centers[j], compression, _tree)
                    except ValueError as exc:
                        raise ValueError(f"{name} at frame {frame}: {exc}") from exc
                    if amount is not None:
                        if frame == 1:
                            raise ValueError(f"Self-intersection at rest on {name}")
                        squeezes[frame, i] = amount
                        points = folds.compress(points, binding.section.row, centers[j], amount)
                        tree = _tree(points, binding.faces)
                if ((static is not None and tree.overlap(static))
                        or (dynamic is not None and tree.overlap(dynamic))):
                    hits[name] = frame
            if len(hits) == len(active):
                break
        if not hits or attempt == 8 or 1 in hits.values():
            break
        # A single gain preserves continuity and avoids an impact pop at the offending frame.
        active = np.array([i for i in active if bindings[i].obj.name in hits])
        # Recompute corrections on every frame of any lock whose pose changes.
        retry = set(active)
        squeezes = {key: value for key, value in squeezes.items() if key[1] not in retry}
        bends[:, active] *= .5
        for name in hits:
            gains[name] = gains.get(name, 1.) * .5
    scene.frame_set(1)
    return gains, hits, squeezes


def _bake(scene, spec, options):
    head = scene.objects.get(spec["head"])
    if head is None:
        raise ValueError(f"Head {spec['head']!r} is missing")
    locks = [_mesh(scene, name) for name in options]
    colliders = [_mesh(scene, name) for name in spec["colliders"]]
    if sum(len(o.data.vertices) for o in locks) * spec["frames"] > 24_000_000:
        raise ValueError("Bake exceeds 24 million vertex samples. Reduce the range or selection")
    fps = scene.render.fps / scene.render.fps_base
    scale = scene.unit_settings.scale_length
    scene.frame_start, scene.frame_end = 1, spec["frames"]
    transforms, changing = _trajectory(scene, head, locks, colliders, spec, scale)
    inv = head.matrix_world.inverted()
    surface = _surface(colliders, inv, scale)
    bindings = [Binding(o, inv, scale, surface) for o in locks]
    bundle = Bundle([b.section.center for b in bindings], list(options.values()))
    radii = np.zeros(bundle.rest.shape[:2])
    distances = np.full_like(radii, np.inf)
    for i, b in enumerate(bindings):
        radii[i, :len(b.space)] = b.section.radius
        distances[i, :len(b.space)] = b.space
    bundle.protect(radii, distances, spec["clearance_mm"] / 1000.)
    tips = []
    error, drift = 0., 0.
    digest = hashlib.sha256()
    response = spec.get("response")
    frames = bend_sequence(bundle, transforms, fps, spec["wind_m_s"], spec["gravity_m_s2"],
                           spec["substeps"], response)
    print(f"Solving {len(bindings)} guides × {spec['frames']} frames", flush=True)
    bends = np.stack(list(frames))
    neighborhood = None
    if response and response["neighbor_strength"]:
        neighborhood = separate(bundle, bends, radii, response["neighbor_strength"])
    sweep = None
    if "strand_contact" in spec:
        print("Checking swept strand surfaces", flush=True)
        sweep, swept_report = contact.solve(bundle, bends, [b.section for b in bindings],
                                            [b.faces for b in bindings], spec["strand_contact"], fps)
    compression = spec.get("max_section_compression", 0.)
    gains, contacts, squeezes = _clear_contacts(scene, head, colliders, changing, scale, bindings,
                                               bundle, bends, surface, compression)
    if sweep is not None and gains and not contacts and len(bindings) > 1:
        held = [i for i, b in enumerate(bindings) if b.obj.name in gains]
        retry = contact.reconcile(sweep, bundle, bends, [b.section for b in bindings], held,
                                  spec["strand_contact"], fps)
        swept_report["body_retry"] = dict(held=held, **retry)
        if retry["projection"]:
            # Recompute folds and body checks after changes to neighbouring curves.
            more, contacts, squeezes = _clear_contacts(scene, head, colliders, changing, scale, bindings,
                                                       bundle, bends, surface, compression)
            gains.update(more)
    report = dict(frames=spec["frames"], fps=fps, locks=list(options), mesh_contacts=contacts,
                  animated_colliders=sorted(changing), contact_gains=gains,
                  bend_limits_deg=np.degrees(bundle.limit.flatten()).round(4).tolist())
    if sweep is not None:
        report["strand_contact"] = swept_report
    if neighborhood is not None:
        report["neighbor_projection"] = neighborhood
    if compression:
        report["section_corrections"] = [
            dict(frame=frame, lock=bindings[i].obj.name, fraction=float(amount.max()))
            for (frame, i), amount in sorted(squeezes.items())]
    if contacts:
        return report
    previous = None
    rest_lengths = length(np.diff(bundle.rest, axis=1))
    for frame, bend in enumerate(bends, 1):
        turns = bundle.turns(bend)
        centers = deform(bundle.rest, turns)
        stored = []
        error = max(error, np.abs(length(np.diff(centers, axis=1)) - rest_lengths).max())
        tips.append(((centers[:, -1] - bundle.rest[:, -1]) * 1000).round(5).tolist())
        for i, b in enumerate(bindings):
            points = b.section.positions(centers[i], turns[i])
            if (frame, i) in squeezes:
                points = folds.compress(points, b.section.row, centers[i], squeezes[frame, i])
            drift = max(drift, length((points - b.rest)[b.section.row == 0]).max())
            digest.update(points.astype("<f4").tobytes())
            b.insert(points, frame)
            if sweep is not None:
                stored.append(b.stored(points, frame, sweep.ids[i]))
        if sweep is not None:
            current = np.concatenate(stored)
            if previous is not None:
                failures = contact.check_interval(sweep, previous, current)
                if failures:
                    swept_report["unresolved"] = dict(frame=frame, pairs=[[int(i), int(j)] for i, j in failures])
                    return report
                swept_report["checked_intervals"] += 1
            previous = current
        if frame % 24 == 0:
            print(f"Completed {frame} frames", flush=True)
    if sweep is not None:
        for binding in bindings:
            binding.linear_playback()
    scene.frame_set(1)
    return dict(report, max_length_error_mm=float(error * 1000), max_root_drift_mm=float(drift * 1000),
                geometry_sha256=digest.hexdigest(), tip_offsets_mm=tips)


def run(path, destination):
    start = time.perf_counter()
    path = Path(path).resolve(strict=True)
    with path.open("rb") as stream:
        raw = stream.read(1024 * 1024 + 1)
    spec, options = read_recipe(raw)
    source = (path.parent / spec["source_blend"]).resolve(strict=True)
    if source.parent != path.parent or not source.is_file():
        raise ValueError("The source must be a regular file alongside the recipe")
    if not bpy.app.background:
        raise RuntimeError("Run the motion experiment in a separate background process")
    if not Path(destination).is_dir():
        raise ValueError("Expected an existing output directory")
    loaded = bpy.ops.wm.open_mainfile(filepath=str(source), use_scripts=False, load_ui=False)
    if 'FINISHED' not in loaded:
        raise RuntimeError(f"Failed to open {source}")
    report = _bake(bpy.context.scene, spec, options)
    with source.open("rb") as stream:
        source_hash = hashlib.file_digest(stream, "sha256").hexdigest()
    report.update(recipe_sha256=hashlib.sha256(raw).hexdigest(), source=source.name, source_sha256=source_hash,
                  compute_seconds=round(time.perf_counter() - start, 3))
    output = Path(tempfile.mkdtemp(prefix="motion-", dir=destination))
    (output / "motion.json").write_bytes(raw)
    (output / "audit.json").write_text(json.dumps(report, allow_nan=False), encoding="utf-8")
    if report["mesh_contacts"]:
        raise ValueError(f"Hair crosses a collider. Review {output / 'audit.json'}")
    if "unresolved" in report.get("strand_contact", {}):
        raise ValueError(f"Strands crossed after final mesh corrections. Review {output / 'audit.json'}")
    for name, gain in report["contact_gains"].items():
        print(f"{name} retained {100*gain:.2f}% of its bend to prevent contact", flush=True)
    bpy.data.texts.new("Motion recipe.json").write(raw.decode("utf-8"))
    result = bpy.ops.wm.save_as_mainfile(filepath=str(output / "Motion.blend"), compress=True, check_existing=False)
    if 'FINISHED' not in result:
        raise RuntimeError(f"Failed to save motion bake in {output}")
    print(f"Motion result {output}", flush=True)
    return output


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("recipe", type=Path)
    parser.add_argument("destination", type=Path, help="Existing directory for a new motion-* folder")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    run(args.recipe, args.destination)
