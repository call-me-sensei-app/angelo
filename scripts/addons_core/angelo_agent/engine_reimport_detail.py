# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The engine export's deeper re-import comparison: what ``engine_reimport`` doesn't read. Main thread.

``engine_reimport`` compares hierarchy, bounds, bones added or lost, skin influences, materials and colour spaces.
An engine export (``engine_export``) also needs the file to keep, per object:

* its world rotation and scale (axes and units: an exporter's axis conversion that doesn't round-trip turns or
  scales the object; bounds alone miss a turn of a symmetric object);
* each bone's rest place, direction and roll, and its parent;
* each mesh's vertex and corner counts, its UV maps, its corner normals (smoothing: hard edges lost or invented),
  its shape keys by name and how far each moves the mesh;
* its animation: how many clips arrived, each clip's length, and where every bone (or the object) is at evenly
  spaced points of each take, measured from the clip's own start (engines play a clip from its start
  and the exporters re-base clips to zero, so a clip that moved in time but plays the same is no finding).

``describe`` runs on the source before the export and on what arrived (``engine_reimport.read_back`` with
``describe=``), ``compare`` pairs them with ``engine_reimport.match``'s pairs. Lengths are in metres (the scene's
unit scale), so a file written in centimetres compares equal when its importer scales it back.
"""

import math
import os
from collections import defaultdict

from .engine_reimport import _finding, _metres, _stem

NORMAL_SAMPLE = 4000      # Corner normals compared per mesh (evenly spaced).
KEY_SAMPLE = 2000         # Vertices read per shape key for how far it moves the mesh.
POSE_FRAMES = 5           # Frames sampled across each take.
ROTATION_DEG = 0.5        # An object turned by more than this arrived on other axes.
SCALE_TOLERANCE = 0.01    # Relative scale difference.
BONE_DEG = 1.0            # A bone's direction or roll turned by more than this.
NORMAL_DEG = 5.0          # A corner normal turned by more than this changed its shading.
NORMAL_SHARE = 0.01       # ...on more than this share of the sampled corners is a smoothing finding.
POSE_SHARE = 0.005        # Posed bones within this share of the armature's size (and 1 mm) agree.
KEY_SHARE = 0.01          # A shape key's reach within 1 % (and 0.1 mm) agrees.


def _norm(vector):
    length = math.sqrt(sum(value * value for value in vector))
    return [value / length for value in vector] if length > 1e-12 else [0.0, 0.0, 0.0]


def _angle(a, b):
    return math.degrees(math.acos(max(-1.0, min(1.0, sum(x * y for x, y in zip(_norm(a), _norm(b)))))))


def _distance(a, b):
    return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b)))


def _quat_angle(a, b):
    return math.degrees(2.0 * math.acos(min(1.0, abs(sum(x * y for x, y in zip(a, b))))))


def _animated(obj):
    data = obj.animation_data
    return data is not None and (data.action is not None or len(data.nla_tracks) > 0)


def _moves(obj):
    while obj is not None:
        if _animated(obj):
            return True
        obj = obj.parent
    return False


def _armature(obj, metres):
    matrix = obj.matrix_world
    basis = matrix.to_3x3()
    bones = {}
    for bone in obj.data.bones:
        bones[bone.name] = {"head": [value * metres for value in matrix @ bone.head_local],
                            "y": _norm(basis @ (bone.tail_local - bone.head_local)),
                            "z": _norm(basis @ bone.z_axis),
                            "parent": bone.parent.name if bone.parent else None}
    return bones


def _mesh(obj, depsgraph):
    mesh = obj.data
    evaluated = obj.evaluated_get(depsgraph)
    data = evaluated.to_mesh()
    try:
        normals = data.corner_normals
        step = max(1, len(normals) // NORMAL_SAMPLE)
        sampled = [tuple(normals[index].vector) for index in range(0, len(normals), step)]
        counts = [len(data.vertices), len(data.loops)]
    finally:
        evaluated.to_mesh_clear()
    keys = {}
    if mesh.shape_keys is not None:
        reference = mesh.shape_keys.reference_key
        size = len(reference.data)
        step = max(1, size // KEY_SAMPLE)
        for block in mesh.shape_keys.key_blocks:
            if block == reference:
                continue
            keys[block.name] = max((((block.data[index].co - reference.data[index].co).length)
                                    for index in range(0, size, step)), default=0.0)
    return {"counts": counts, "uv_maps": len(mesh.uv_layers), "normals": sampled, "keys": keys}


def _deforming(objects):
    """The armatures that deform ``objects`` (their Armature modifiers'), and the armatures among them."""
    found = {obj.data for obj in objects if obj.type == "ARMATURE"}
    for obj in objects:
        for modifier in getattr(obj, "modifiers", ()):
            if modifier.type == "ARMATURE" and modifier.object is not None:
                found.add(modifier.object.data)
    return found


def describe(objects, scene, depsgraph):
    """{name: detail} of ``objects`` at the scene's current frame (lengths in metres); meshes in the rest pose (a
    file's normals arrive as custom normals, which a pose carries differently from recomputed ones: comparing posed
    meshes would report shading that is the same in the engine)."""
    armatures = _deforming(objects)
    kept = [(arm, arm.pose_position) for arm in armatures]
    for arm in armatures:
        arm.pose_position = "REST"
    try:
        if kept:
            depsgraph.update()
        return _describe(objects, scene, depsgraph)
    finally:
        for arm, position in kept:
            arm.pose_position = position
        if kept:
            depsgraph.update()


def _describe(objects, scene, depsgraph):
    metres = _metres(scene)
    out = {}
    for obj in objects:
        matrix = obj.matrix_world
        item = {"type": obj.type, "rotation": list(matrix.to_quaternion()), "scale": list(matrix.to_scale()),
                "moves": _moves(obj), "action": None}
        if obj.animation_data is not None and obj.animation_data.action is not None:
            action = obj.animation_data.action
            item["action"] = [action.name, round(action.frame_range[0], 2), round(action.frame_range[1], 2)]
        if obj.type == "ARMATURE":
            item["bones"] = _armature(obj, metres)
        elif obj.type == "MESH":
            item.update(_mesh(obj, depsgraph))
            item["keys"] = {name: reach * metres for name, reach in item["keys"].items()}
        out[obj.name] = item
    return out


def _transform(matrix, metres, position=None):
    if position is None:
        position = matrix.to_translation()
    result = (tuple(value * metres for value in position), tuple(matrix.to_quaternion().normalized()),
              tuple(matrix.to_scale()))
    if not all(math.isfinite(value) for channel in result for value in channel):
        raise ValueError("A sampled transform is not finite")
    return result


def sample_offsets(span, bake_step=None):
    """Sample the writer's grid from the exact take start, and reuse those offsets after re-basing."""
    low, high = span
    step = bake_step or 1.0
    count = max(0, math.ceil((math.nextafter(high, math.inf) - low) / step) - 1) if bake_step else round(high - low)
    return [step * math.floor(count * index / (POSE_FRAMES - 1) + 0.5) for index in range(POSE_FRAMES)]


def _pose_sample(obj, metres):
    matrix = obj.matrix_world
    sample = {"": _transform(matrix, metres)}
    if obj.type == "ARMATURE":
        # Compare deformation in world axes while allowing the importer to choose a rest bone frame.
        inverse = matrix.inverted_safe()
        for bone in obj.pose.bones:
            deformation = matrix @ bone.matrix @ bone.bone.matrix_local.inverted_safe() @ inverse
            sample[bone.name] = _transform(deformation, metres, matrix @ bone.head)
    return sample


def sample_poses(inventory, scene, offsets):
    """{object name: {take: sampled transforms}} evaluated with every slot of each requested take."""
    import bpy
    from io_scene_fbx.export_fbx_bin import TakeEvaluation
    metres, out, evaluation = _metres(scene), {}, None
    for name, samples in offsets.items():
        owners = inventory.bindings.get(name, {})
        objects = [owner for owner in owners if isinstance(owner, bpy.types.Object)]
        if not objects:
            continue
        if evaluation is None:
            evaluation = TakeEvaluation(scene)
        low, high = inventory.spans[name]
        series = {obj: {} for obj in objects}
        with evaluation.evaluate(owners):
            for index, offset in enumerate(samples):
                frame = low + offset
                whole = math.floor(frame)
                scene.frame_set(whole, subframe=frame - whole)
                for obj in objects:
                    series[obj][str(index)] = _pose_sample(obj, metres)
        for obj, poses in series.items():
            out.setdefault(obj.name, {})[name] = {"clip": name, "range": (low, high), "samples": poses}
    return out


def _transform_gap(expected, actual):
    pos, rotation, scale = expected
    got_pos, got_rotation, got_scale = actual
    scale_error = max(abs(b - a) / max(abs(a), abs(b), 1e-9) for a, b in zip(scale, got_scale))
    return _distance(pos, got_pos), _quat_angle(rotation, got_rotation), scale_error


def _travel(entry, tolerance):
    """Whether the recorded motion exceeds any position, rotation or scale tolerance."""
    samples = list(entry["samples"].values())
    first = samples[0]
    for sample in samples[1:]:
        for key in first.keys() & sample.keys():
            distance, degrees, scale = _transform_gap(first[key], sample[key])
            if distance > tolerance or degrees > (BONE_DEG if key else ROTATION_DEG) or scale > SCALE_TOLERANCE:
                return True
    return False


def _extent(bones):
    heads = [bone["head"] for bone in bones.values()]
    if not heads:
        return 0.0
    return max(max(head[axis] for head in heads) - min(head[axis] for head in heads) for axis in range(3))


def _object_findings(name, src, got):
    out = []
    if not src["moves"] and not got["moves"]:
        turned = _quat_angle(src["rotation"], got["rotation"])
        if turned > ROTATION_DEG:
            out.append(_finding("reimport_rotation", "warn", name, "%s reads back turned by %.1f degrees" % (
                name, turned), "the same world rotation", "%.1f degrees" % turned))
        # A light's or a camera's scale draws nothing (importers convert their axes and swap it freely).
        ratios = [] if src.get("type") in {"LIGHT", "CAMERA"} else [
            g / s for s, g in zip(src["scale"], got["scale"]) if abs(s) > 1e-9]
        if ratios and max(abs(ratio - 1.0) for ratio in ratios) > SCALE_TOLERANCE:
            out.append(_finding("reimport_scale", "warn", name, "%s reads back scaled by %s" % (
                name, ", ".join("%.3g" % ratio for ratio in ratios)), "scale 1 against the scene",
                ", ".join("%.3g" % ratio for ratio in ratios)))
    return out


def _bone_findings(name, src, got):
    out = []
    shared = [bone for bone in src if bone in got]
    if not shared:
        return out
    size = max(_extent(src), 1e-3)
    tolerance = max(0.001, POSE_SHARE * size)
    moved = [bone for bone in shared if _distance(src[bone]["head"], got[bone]["head"]) > tolerance]
    if moved:
        worst = max(_distance(src[bone]["head"], got[bone]["head"]) for bone in moved)
        out.append(_finding("reimport_bone_rest", "warn", name, "%s: %d bones rest elsewhere (up to %.3g m): %s" % (
            name, len(moved), worst, ", ".join(moved[:4])), "each bone's rest place", "%d moved" % len(moved)))
    turned = [bone for bone in shared if _angle(src[bone]["y"], got[bone]["y"]) > BONE_DEG
              or _angle(src[bone]["z"], got[bone]["z"]) > BONE_DEG]
    if turned:
        worst = max(max(_angle(src[b]["y"], got[b]["y"]), _angle(src[b]["z"], got[b]["z"])) for b in turned)
        out.append(_finding("reimport_bone_axes", "info", name, "%s: %d bones point or roll another way (up to %.0f "
                            "degrees): %s" % (name, len(turned), worst, ", ".join(turned[:4])),
                            "each bone's direction and roll", "%d turned" % len(turned)))
    reparented = [bone for bone in shared if src[bone]["parent"] != got[bone]["parent"]]
    if reparented:
        out.append(_finding("reimport_bone_parent", "warn", name, "%s: %d bones read back under another parent: %s" % (
            name, len(reparented), ", ".join(reparented[:4])), "each bone's parent", "%d" % len(reparented)))
    return out


def _mesh_findings(name, src, got):
    out = []
    if src["counts"] != got["counts"]:
        out.append(_finding("reimport_topology", "info", name, "%s: %d vertices and %d corners read back as %d and "
                            "%d" % (name, src["counts"][0], src["counts"][1], got["counts"][0], got["counts"][1]),
                            "the same vertices and corners", "%d, %d" % tuple(got["counts"])))
    elif src["normals"] and len(src["normals"]) == len(got["normals"]):
        angles = [_angle(a, b) for a, b in zip(src["normals"], got["normals"])]
        off = sum(1 for angle in angles if angle > NORMAL_DEG)
        if off > NORMAL_SHARE * len(angles):
            out.append(_finding("reimport_normals", "warn", name, "%s: %d of %d sampled corner normals turned (up to "
                                "%.0f degrees): its smoothing changed" % (name, off, len(angles), max(angles)),
                                "the same shading normals", "%d of %d turned" % (off, len(angles))))
    if src["uv_maps"] != got["uv_maps"]:
        out.append(_finding("reimport_uv_maps", "warn", name, "%s: %d UV maps read back as %d" % (
            name, src["uv_maps"], got["uv_maps"]), "%d UV maps" % src["uv_maps"], "%d" % got["uv_maps"]))
    lost = sorted(set(src["keys"]) - set(got["keys"]))
    if lost:
        out.append(_finding("reimport_shape_keys", "warn", name, "%s: %d shape keys didn't arrive: %s" % (
            name, len(lost), ", ".join(lost[:4])), "every shape key", "%d lost" % len(lost)))
    changed = sorted(key for key in src["keys"] if key in got["keys"] and abs(src["keys"][key] - got["keys"][key])
                     > max(0.0001, KEY_SHARE * src["keys"][key]))
    if changed:
        out.append(_finding("reimport_shape_key_reach", "warn", name, "%s: %d shape keys move the mesh by another "
                            "amount: %s" % (name, len(changed), ", ".join(changed[:4])),
                            "each shape key's reach", "%d changed" % len(changed)))
    return out


def _pose_findings(name, src, got, src_bones):
    if src is None:
        return []
    got = (got or {}).get(src["clip"])
    size = max(_extent(src_bones), 1e-3) if src_bones else 1.0
    tolerance = max(0.001, POSE_SHARE * size) if src_bones else 0.001
    if got is None:
        if not _travel(src, tolerance):
            return []   # A clip that moves nothing: an exporter may drop its constant curves.
        return [_finding("reimport_animation_lost", "warn", name, "%s's animation didn't arrive" % name,
                         "the clip that plays", "no animation")]
    out = []
    length, arrived = src["range"][1] - src["range"][0], got["range"][1] - got["range"][0]
    if abs(length - arrived) > 1.0:
        out.append(_finding("reimport_clip_length", "warn", name, "%s's clip lasts %.4g frames in the file, %.4g in "
                            "the scene" % (name, arrived, length), "%.4g frames" % length, "%.4g" % arrived))
    worst, where = 0.0, None
    for index, sample in src["samples"].items():
        there = got["samples"].get(index, {})
        for bone, transform in sample.items():
            if bone not in there:
                return out + [_finding("reimport_pose", "warn", name, "%s is missing a sampled pose for %s" %
                                       (name, bone or name), "a pose for every sample", "missing sample")]
            distance, degrees, scale = _transform_gap(transform, there[bone])
            angle_limit = BONE_DEG if bone else ROTATION_DEG
            score = max(distance / tolerance, degrees / angle_limit, scale / SCALE_TOLERANCE)
            if score > worst:
                worst, where = score, (int(index), bone or name, distance, degrees, scale)
    if worst > 1.0:
        index, label, distance, degrees, scale = where
        gap = "%.3g m, %.3g degrees, %.3g%% scale" % (distance, degrees, scale * 100)
        out.append(_finding("reimport_pose", "warn", name, "%s: %s differs %.0f%% into the clip (%s)" %
                            (name, label, index * 100 / (POSE_FRAMES - 1), gap),
                            "the same position, rotation and scale across the clip", gap))
    return out


def compare(pairs, source, arrived, source_poses, arrived_poses, source_actions, arrived_actions):
    """Findings for what arrived against the source. ``pairs``: {arrived name: source name}
    (``engine_reimport.match``); ``*_poses``: ``sample_poses``; ``*_actions``: [(name, start, end)] of the clips
    the export wrote (the scene's) and the ones in the file."""
    out = []
    for got_name, name in sorted(pairs.items(), key=lambda item: item[1]):
        src, got = source.get(name), arrived.get(got_name)
        if src is None or got is None:
            continue
        out.extend(_object_findings(name, src, got))
        if "bones" in src and "bones" in got:
            out.extend(_bone_findings(name, src["bones"], got["bones"]))
        if "counts" in src and "counts" in got:
            out.extend(_mesh_findings(name, src, got))
        for take in source_poses.get(name, {}).values():
            out.extend(_pose_findings(name, take, arrived_poses.get(got_name), src.get("bones")))
    missing = sorted(source_actions.keys() - arrived_actions.keys())
    if missing:
        out.append(_finding("reimport_clips", "warn", "", "Named clips without read-back evidence: %s" %
                            ", ".join(missing[:4]), "%d intended clips" % len(source_actions),
                            "%d missing" % len(missing)))
    for name in sorted(source_actions.keys() & arrived_actions.keys()):
        low, high = source_actions[name]
        got_low, got_high = arrived_actions[name]
        length, arrived_length = high - low, got_high - got_low
        if abs(length - arrived_length) > 1.0:
            out.append(_finding("reimport_clip_length", "warn", name,
                                "%s lasts %.4g frames in the file and %.4g in the scene" %
                                (name, arrived_length, length), "%.4g frames" % length, "%.4g" % arrived_length))
    return out


def _material_pairs(source, arrived, converted):
    """Pair materials independently of their images, preserving distinct numbered slots."""
    source, arrived = list(dict.fromkeys(filter(None, source))), dict.fromkeys(filter(None, arrived))
    paired = {}
    for name in source:
        alias = converted(name) if converted is not None else name
        if alias in arrived:
            paired[name] = alias
            del arrived[alias]
    wanted, got = defaultdict(list), defaultdict(list)
    for name in source:
        if name not in paired:
            wanted[_stem(converted(name) if converted is not None else name)].append(name)
    for name in arrived:
        got[_stem(name)].append(name)
    for stem, names in wanted.items():
        if len(names) == len(got[stem]):
            paired.update(zip(names, got[stem]))
    return paired


def _indexed(records, index):
    return records[index] if type(index) is int and 0 <= index < len(records) else {}


def glb_data_bindings(document):
    """Material inputs the GLB format binds to embedded data, independently of the packed image's name."""
    from .gltf_checks import is_data_uri, items
    textures, images, views = (items(document, field) for field in ("textures", "images", "bufferViews"))

    def embedded(info):
        texture = _indexed(textures, (info or {}).get("index"))
        extensions = texture.get("extensions") or {}
        sources = [texture.get("source")]
        sources.extend(extensions.get(kind, {}).get("source") for kind in ("EXT_texture_webp", "KHR_texture_basisu"))
        for index in sources:
            image = _indexed(images, index)
            view = _indexed(views, image.get("bufferView"))
            if view.get("byteLength", 0) > 0 or is_data_uri(image.get("uri")):
                return True
        return False

    covered = {}
    for material in items(document, "materials"):
        name = material.get("name")
        if not isinstance(name, str):
            continue
        bindings = set()
        pbr = material.get("pbrMetallicRoughness") or {}
        if embedded(pbr.get("metallicRoughnessTexture")):
            bindings.update(("ShaderNodeBsdfPrincipled.Metallic", "ShaderNodeBsdfPrincipled.Roughness"))
        if embedded(material.get("occlusionTexture")):
            bindings.add("ShaderNodeGroup.Occlusion")
        # Vertex-colour and UV variants can share a material name. They must all supply the claimed binding.
        covered[name] = bindings if name not in covered else bindings & covered[name]
    return covered


def media_findings(pairs, source, arrived, material_name=None, *, glb_bindings=None):
    """Each material input must have its own evidence of a linked image with bytes."""
    out = []
    glb_bindings = glb_bindings or {}
    for got, name in pairs.items():
        want, have = source[name], arrived[got]
        materials = _material_pairs(want["materials"], have["materials"], material_name)
        carried = defaultdict(list)
        for image in have["images"]:
            if image["payload"]:
                for binding in image["bindings"]:
                    carried[image["material"], binding].append(image)
        for image in want["images"]:
            for binding in image["bindings"]:
                candidates = carried[materials.get(image["material"]), binding]
                matches = [item for item in candidates if _image_names(item) & _image_names(image)]
                if matches:
                    matched = next((item for item in matches if item["file"] == image["file"]), matches[0])
                    candidates.remove(matched)
                    continue
                if candidates and binding in glb_bindings.get(image["material"], ()):
                    candidates.pop()   # The format can combine different source images into this binding.
                    continue
                label = image["file"] or image["name"]
                out.append(_finding("reimport_media_missing", "warn", label,
                                    "The file carries no texture bytes for %s on %s (%s, %s)" %
                                    (label, name, image["material"], binding),
                                    "texture data at the material binding", "missing texture data"))
    return out


def _image_names(image):
    return {image["name"], os.path.splitext(image["file"])[0]} - {""}
