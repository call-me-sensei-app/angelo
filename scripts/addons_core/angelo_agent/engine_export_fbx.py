# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""AnimationStack identities and target order from the binary FBX writer's file."""

import os
import struct
from collections import defaultdict
from dataclasses import dataclass


@dataclass(frozen=True)
class Stack:
    name: str
    layer: str
    targets: tuple
    keyed: tuple


@dataclass(frozen=True)
class Target:
    kind: str
    names: tuple


_OBJECTS = {b"AnimationStack", b"AnimationLayer", b"AnimationCurveNode", b"AnimationCurve",
            b"Model", b"NodeAttribute", b"Geometry", b"Deformer", b"Material"}
_TRANSFORM = {b"Lcl Translation", b"Lcl Rotation", b"Lcl Scaling"}
_FOCUS = {b"FocalLength", b"FocusDistance"}


def _nodes(file, limit, header):
    while file.tell() < limit:
        end, count, name = header(file.read)
        if not end:
            break
        if not file.tell() <= end <= limit:
            raise ValueError("Invalid FBX evidence boundary")
        yield name, count, end
        file.seek(end)


def _read(file, end, size):
    if file.tell() + size > end or len(data := file.read(size)) != size:
        raise ValueError("Truncated FBX evidence")
    return data


def _int64(file, end):
    if _read(file, end, 1) != b"L":
        raise ValueError("Invalid FBX object identifier")
    return struct.unpack("<q", _read(file, end, 8))[0]


def _text(file, end):
    if _read(file, end, 1) != b"S":
        raise ValueError("Invalid FBX evidence name")
    size = struct.unpack("<I", _read(file, end, 4))[0]
    if size > 4096:  # An export's identifiers are Blender ID names, sometimes joined.
        raise ValueError("Oversized FBX evidence name")
    return _read(file, end, size)


def _tables(path):
    # Read only headers and connections. Geometry, image bytes and curve arrays stay with the importer.
    from io_scene_fbx import parse_fbx
    objects, links = {}, defaultdict(list)
    with open(path, "rb") as file:
        if file.read(len(parse_fbx._HEAD_MAGIC)) != parse_fbx._HEAD_MAGIC:
            raise ValueError("The FBX take evidence requires a binary export")
        version = parse_fbx.read_uint(file.read)
        header = parse_fbx.read_elem_start32 if version < 7500 else parse_fbx.read_elem_start64
        for node, _, end in _nodes(file, os.fstat(file.fileno()).st_size, header):
            if node == b"Objects":
                for tag, count, stop in _nodes(file, end, header):
                    if tag in _OBJECTS and count == 3:
                        identity = _int64(file, stop)
                        name = _text(file, stop).partition(b"\x00\x01")[0].decode("utf-8")
                        objects[identity] = (tag, name, _text(file, stop))
            elif node == b"Connections":
                for tag, count, stop in _nodes(file, end, header):
                    if tag == b"C" and count in {3, 4}:
                        relation = _text(file, stop)
                        source, target = _int64(file, stop), _int64(file, stop)
                        prop = _text(file, stop) if count == 4 else b""
                        links[source].append((relation, target, prop))
    return objects, links


def _models(identity, parents, objects, tag, subtype=None):
    """The models instancing a data target, or the armature model that owns a limb."""
    pending, visited, names = [identity], set(), []
    while pending:
        target = pending.pop()
        if target in visited or target not in objects:
            continue
        visited.add(target)
        kind, name, variant = objects[target]
        if kind == tag and variant != subtype:
            names.append(name)
        else:
            links = parents.get(target, ())
            if kind == b"Model":  # A bone also connects to skin clusters, which are not its parent models.
                links = [parent for parent in links if objects.get(parent, (None,))[0] == b"Model"]
            pending.extend(reversed(links))
    return tuple(names)


def _target(identity, prop, objects, parents):
    if identity not in objects:
        return None
    tag, name, _ = objects[identity]
    if prop in _TRANSFORM and tag == b"Model":
        return Target("OBJECT", _models(identity, parents, objects, b"Model", b"LimbNode"))
    if prop in _FOCUS and tag == b"NodeAttribute":
        return Target("CAMERA", _models(identity, parents, objects, b"Model"))
    if prop == b"DeformPercent" and tag == b"Deformer":
        return Target("KEY", _models(identity, parents, objects, b"Model"))
    if prop == b"DiffuseColor" and tag == b"Material":
        return Target("MATERIAL", (name,))
    return None


def stacks(path):
    """One layer per stack, with owners in the Python importer's first-connection order."""
    objects, links = _tables(path)
    parents = {identity: [target for kind, target, _ in entries if kind == b"OO"]
               for identity, entries in links.items()}
    keyed = {target for identity, entries in links.items()
             if objects.get(identity, (None,))[0] == b"AnimationCurve"
             for kind, target, _ in entries if kind == b"OP"}
    layers, targets, animated = defaultdict(list), defaultdict(dict), defaultdict(dict)
    for identity, (kind, name, _) in objects.items():
        if kind == b"AnimationLayer":
            for stack in parents.get(identity, ()):
                layers[stack].append((identity, name))
        if kind != b"AnimationCurveNode":
            continue
        for relation, target, prop in links.get(identity, ()):
            if relation != b"OP" or (owner := _target(target, prop, objects, parents)) is None:
                continue
            for layer in parents.get(identity, ()):
                targets[layer][owner] = None
                if identity in keyed:
                    animated[layer][owner] = None
    result = {}
    for identity, (kind, name, _) in objects.items():
        if kind != b"AnimationStack":
            continue
        if name in result or len(layers[identity]) != 1:
            raise ValueError("Ambiguous FBX animation stack")
        layer, layer_name = layers[identity][0]
        result[name] = Stack(name, layer_name, tuple(targets[layer]), tuple(animated[layer]))
    return result
