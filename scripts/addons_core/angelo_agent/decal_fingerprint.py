# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fingerprints of what Angelo's decal code made, so it can tell "as made" from "changed by the person" (doc/angelo/
decals.rst, "Baking decals down"): a material's viewport values and node tree (every input, output and setting, nested
struct settings such as a colour ramp or a curve mapping, muted links, group contents), an image's size, source,
colour space, alpha and packed bytes. Bake outputs and library images count by their marks, other datablocks by name
(a rename reads as a change: never reused on a guess). Also a host's slot layout (``layout``). Split from
decal_bake_records for the repo's 500 lines."""

from collections import OrderedDict
import hashlib
import zlib

import bpy
import numpy as np

from .id_session import original_uid
from .native_fingerprint import bridge

BAKED_BY = "angelo_decal_baked_by"
ROLE = "angelo_decal_baked_role"
_NOT_SHAPE = {"name", "label", "location", "width", "height", "select", "hide", "show_options", "show_preview",
              "show_texture", "use_custom_color", "color", "parent", "rna_type", "dimensions", "warning_propagation"}


def _value(value):
    if isinstance(value, str):
        return value
    try:
        return tuple(round(v, 5) if isinstance(v, float) else v for v in value)
    except TypeError:
        return round(value, 5) if isinstance(value, float) else value


def layout(host):
    """The host's slots as faces use them: each slot's link, the face count, and a digest of which faces (each by its
    vertices, so sorting the faces never changes it) use which slot (moving a slot up or down renumbers them)."""
    mesh = host.data
    count = len(mesh.polygons)
    used, starts, totals = (np.empty(count, dtype=np.int64) for _ in range(3))
    mesh.polygons.foreach_get("material_index", used)
    mesh.polygons.foreach_get("loop_start", starts)
    mesh.polygons.foreach_get("loop_total", totals)
    corners = np.empty(len(mesh.loops), dtype=np.int64)
    mesh.loops.foreach_get("vertex_index", corners)
    if count:
        order = np.argsort(starts, kind="stable")   # reduceat needs the faces in corner order.
        lo = np.minimum.reduceat(corners, starts[order])
        hi = np.maximum.reduceat(corners, starts[order])
        total = np.add.reduceat(corners, starts[order])
        squares = np.add.reduceat(corners * corners, starts[order])
        with np.errstate(over="ignore"):   # Each face's hash, then summed: order-free (a face sort leaves it
            mix = np.zeros(count, dtype=np.uint64)   # as it was), and no sort of a million rows (linear time).
            for column, prime in ((lo, 0x9E3779B97F4A7C15), (hi, 0xC2B2AE3D27D4EB4F), (total, 0x165667B19E3779F9),
                                  (squares, 0xD6E8FEB86659FD93), (totals[order], 0xFF51AFD7ED558CCD),
                                  (used[order], 0xC4CEB9FE1A85EC53)):
                mix = (mix ^ (column.astype(np.uint64) * np.uint64(prime))) * np.uint64(0x100000001B3)
                mix ^= mix >> np.uint64(29)
            digest = "%016x%016x" % (int(mix.sum(dtype=np.uint64)), int((mix * mix).sum(dtype=np.uint64)))
    else:
        digest = "-"
    return "%s|%d|%s" % (",".join(slot.link for slot in host.material_slots), count, digest)


def _same_layout(recorded, now):
    """Whether the recorded layout still holds: True, False (slots moved, added or relinked), or None when it cannot
    be verified (the face count changed: which slot each face uses cannot be compared), which refuses too."""
    if not recorded:
        return True   # A record from before this check.
    links, faces, _ = recorded.split("|")
    now_links, now_faces, _ = now.split("|")
    if links != now_links:
        return False
    if len(recorded.split("|")[2]) != len(now.split("|")[2]):
        return (recorded == now) if faces == now_faces else None   # Recorded with the older digest: compare as it.
    return True if recorded == now else None   # Faces or which faces use which slot changed: not verifiable.


_SIMPLE = {'BOOLEAN', 'INT', 'FLOAT', 'STRING', 'ENUM'}


def _struct(value, depth=0):
    """A setting held in a struct of its own (a colour ramp, a curve mapping with its black level and extension, an
    image user), every simple value and nested struct of it, a few levels deep; datablocks are left to the caller."""
    if value is None or isinstance(value, bpy.types.ID):
        return None
    if depth > 3:
        return type(value).__name__
    out = [type(value).__name__]
    for prop in value.bl_rna.properties:
        if prop.identifier == "rna_type":
            continue
        try:
            item = getattr(value, prop.identifier)
        except (AttributeError, TypeError, RuntimeError):
            continue
        if prop.type in _SIMPLE:
            if prop.is_readonly:   # Computed by Blender (a modifier's execution time), not a setting.
                continue
            out.append((prop.identifier, tuple(sorted(item)) if prop.type == 'ENUM' and prop.is_enum_flag
                        else _value(item)))
        elif prop.type == 'COLLECTION':
            out.append((prop.identifier, tuple(_struct(entry, depth + 1) for entry in item)))
        elif prop.type == 'POINTER':
            out.append((prop.identifier, _struct(item, depth + 1)))
    return tuple(out)


def _tree(tree, depth=0, hashes=None):
    """A node tree's nodes (every input, output and setting) and links, with any group's own tree inside it."""
    if tree is None:
        return ()
    hashes = {} if hashes is None else hashes
    parts = [_node_shape(node, depth, hashes) for node in sorted(tree.nodes, key=lambda node: node.name)]
    parts += sorted("%s.%s>%s.%s%s" % (link.from_node.name, link.from_socket.identifier, link.to_node.name,
                                       link.to_socket.identifier, " muted" if link.is_muted else "")
                    for link in tree.links)
    return tuple(parts)


def _deep_tree_digest(tree, depth, hashes):
    """Compress deep shared groups by content so a bake's fingerprint survives reopening."""
    uid = original_uid(tree)
    if uid not in hashes:
        hashes[uid] = ("cycle", tree.bl_idname, tree.name)
        parts = _tree(tree, depth, hashes)
        hashes[uid] = hashlib.sha1(repr(parts).encode()).hexdigest()
    return hashes[uid]


def _node_shape(node, depth, hashes):
    values = [repr(_value(getattr(socket, "default_value", None))) if not socket.is_linked else "-"
              for socket in node.inputs]
    values += [repr(_value(getattr(socket, "default_value", None))) for socket in node.outputs]   # An RGB node's.
    for prop in node.bl_rna.properties:   # Every setting of the node (a UV Map's uv_map, an image node's options).
        if prop.identifier in _NOT_SHAPE or (prop.is_readonly and prop.type != 'POINTER'):
            continue
        try:
            value = getattr(node, prop.identifier, None)
        except (AttributeError, TypeError, RuntimeError):
            continue
        if prop.type == 'POINTER':   # An output by its token and role (a swap shows), a library image by its mark,
            # anything else by its type: never a name or a session uid, which a rename or a reopen would change.
            if isinstance(value, bpy.types.NodeTree):   # A group: what is inside it (an edit there shows).
                content = (_tree(value, depth + 1, hashes) if depth < 4 else
                           ("deep", _deep_tree_digest(value, depth + 1, hashes)))
                value = ("group", value.name, content)
            elif isinstance(value, bpy.types.ID):   # An output by token and role, a library image by its mark,
                # anything else by name (a rename reads as a change: never reused on a guess).
                value = ((value.get(BAKED_BY), value.get(ROLE)) if value.get(BAKED_BY)
                         else (value.get("angelo_decal_library_image"), value.name)
                         if value.get("angelo_decal_library_image") else (type(value).__name__, value.name))
            else:
                value = _struct(value)
        elif prop.type == 'ENUM' and prop.is_enum_flag:
            value = sorted(value)
        values.append("%s=%r" % (prop.identifier, _value(value)))
    return "%s|%s|%s" % (node.bl_idname, node.name, values)


def _settings(block):
    """Every simple setting of the datablock itself (a material's backface culling for shadows too)."""
    values = []
    for prop in block.bl_rna.properties:
        if prop.type in _SIMPLE and not prop.identifier.startswith("paint_") and prop.identifier not in (
                "name", "name_full", "session_uid", "users", "is_evaluated", "is_runtime_data", "tag", "is_dirty",
                "preview_render_type", "use_fake_user"):   # Not what Blender moves itself (the active paint slot, a
            # preview) nor adoption (a fake user): settings the person edits.
            try:
                value = getattr(block, prop.identifier)
            except (AttributeError, TypeError, RuntimeError):
                continue
            values.append((prop.identifier, tuple(sorted(value)) if prop.type == 'ENUM' and prop.is_enum_flag
                           else _value(value)))
    return tuple(values)


def shape(block):
    """A fingerprint of an output as the bake left it: a material's nodes (every input and setting) and links; an
    image's size and packed bytes (None while it has unsaved edits)."""
    if isinstance(block, bpy.types.Image):   # How it samples too (colour space, alpha), not only its pixels.
        packed = block.packed_file
        return None if block.is_dirty or packed is None else "%s:%s:%s:%s:%08x" % (
            tuple(block.size), block.source, block.colorspace_settings.name, block.alpha_mode, zlib.crc32(packed.data))
    parts = [repr(_settings(block))]   # Its own settings (viewport values, culling, shadow, blend...).
    parts += list(_tree(getattr(block, "node_tree", None)))
    return hashlib.sha1("\n".join(map(str, parts)).encode()).hexdigest()



_PACKED_CACHE_LIMIT = 128
_packed_crcs = OrderedDict()


def packed_crc(image):
    """CRC of the first packed file, with the saved representation unchanged."""
    packed_token = getattr(bridge(), "packed_file_token", None)
    if packed_token is None:
        packed = image.packed_file
        return "%08x" % zlib.crc32(packed.data) if packed is not None else ""

    uid = int(image.session_uid)
    previous, crc = _packed_crcs.get(uid, (None, ""))
    token = packed_token(image, previous)
    if token is not None and token is previous:
        _packed_crcs.move_to_end(uid)
        return crc
    packed = image.packed_file
    crc = "%08x" % zlib.crc32(packed.data) if packed is not None else ""
    if token is not None:
        _packed_crcs[uid] = token, crc
        _packed_crcs.move_to_end(uid)
        if len(_packed_crcs) > _PACKED_CACHE_LIMIT:
            _packed_crcs.popitem(last=False)
    else:
        _packed_crcs.pop(uid, None)
    return crc
