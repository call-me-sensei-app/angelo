# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Bounded local fingerprints for Hair Texture's own packed, single-view stills.

An image tag alone cannot make a material editable. Hash the layer history, the
packed source and any held pixels. Never load a path or trust a saved digest.
"""

import hashlib
import json

from .action_schema_types import _validate
from .hair_texture_spec import MAX_STATE, MAX_STRANDS, STACK, STACK_SCHEMA, TEXTURE, check_stack
from .scene_read_values import hash_value


def history(material, work):
    raw = material.get(STACK)
    if not isinstance(raw, str) or len(raw) > MAX_STATE:
        return None
    data = raw.encode("utf-8")
    work.take(packed=len(data))
    try:
        stack = _validate(json.loads(raw), STACK_SCHEMA, "hair texture")
        check_stack(stack["layers"], MAX_STRANDS)
    except (ValueError, RecursionError):
        return None
    tagged = [n for n in material.node_tree.nodes if n.type == "TEX_IMAGE" and n.get(TEXTURE)]
    if len(tagged) != 1 or tagged[0].get(TEXTURE) != stack["atlas_uv"]:
        return None
    return hashlib.sha256(data).hexdigest()


def atlas(node, work):
    image = node.image
    name = node.get(TEXTURE)
    if (not isinstance(name, str) or not 0 < len(name) <= 63
            or image.get(TEXTURE) is not True or image.library or image.override_library
            or image.source != "FILE" or image.type != "IMAGE" or image.use_multiview or image.is_multiview
            or image.is_dirty or len(image.packed_files) != 1):
        return None
    packed = image.packed_file
    if not packed or not 0 < packed.size <= 20 * 1024 * 1024:
        return None
    work.take(packed=packed.size)
    source = hashlib.sha256(packed.data).hexdigest()
    held = None
    if image.has_data:
        width, height = image.size
        if not (256 <= width == height <= 2048) or image.is_float or image.channels != 4:
            return None
        work.take(packed=width * height * 4)
        try:
            from _bpy import _angelo_digest
            rows = _angelo_digest.pixels(image, node.image_user, 1, [0], width * height * 4)
            if len(rows) != 1 or rows[0][1:5] != (width, height, 4, False) or not rows[0][5]:
                return None
            held = rows[0][5].hex()
        except (ImportError, AttributeError, OverflowError, RuntimeError, ValueError):
            return None
    return hash_value([name, source, held, image.colorspace_settings.name, image.alpha_mode])
