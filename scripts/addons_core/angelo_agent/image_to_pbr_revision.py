# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Bounded local fingerprints for Image to PBR's own packed, single-view texture maps.

Mirrors ``hair_texture_revision``: hashes the persisted recipe JSON, the packed PNG/EXR bytes,
and C++ ``_angelo_digest.pixels`` held buffers so meshes with Image-to-PBR materials stay exact-
revision editable in subsequent ``angelo_scene_program`` calls (RETUNE, INSPECT, transforms).
"""

import hashlib
import json

from .char_studio_spec import TEXTILE_PROP
from .hair_card_studio_spec import HAIR_CARD_ATLAS_PROP
from .image_to_pbr_spec import IMAGE_TO_PBR_PROP
from .scene_read_values import hash_value

_OWNED_PROPS = ("angelo_i2pbr_img", "angelo_hc_atlas_img")
_SLOT_PROPS = ("angelo_i2pbr_slot", "angelo_hc_slot")
_RECIPE_PROPS = (IMAGE_TO_PBR_PROP, TEXTILE_PROP, HAIR_CARD_ATLAS_PROP)
_MAX_RECIPE_BYTES = 16384
_MAX_PACKED_BYTES = 32 * 1024 * 1024


def recipe_digest(material, work):
    """Hash every Image-to-PBR / Garment Textile recipe JSON present on ``material``, or return None."""
    chunks = []
    for key in _RECIPE_PROPS:
        raw = material.get(key)
        if not isinstance(raw, str):
            continue
        if len(raw) > _MAX_RECIPE_BYTES:
            return None
        data = raw.encode("utf-8")
        work.take(packed=len(data))
        try:
            parsed = json.loads(raw)
            if not isinstance(parsed, dict) or "maps" not in parsed:
                return None
        except ValueError:
            return None
        chunks.append(f"{key}:".encode("utf-8") + data)
    if not chunks:
        return None
    return hashlib.sha256(b"\x00".join(chunks)).hexdigest()


def map_image_digest(node, work):
    """Hash one Image-to-PBR packed image node (packed bytes + held C++ pixels) cleanly."""
    image = node.image
    if (image is None or not any(image.get(k) is True for k in _OWNED_PROPS)
            or image.library or getattr(image, "override_library", None)
            or image.source not in ("FILE", "GENERATED") or image.type != "IMAGE"
            or image.use_multiview or image.is_multiview or image.is_dirty
            or len(image.packed_files) != 1):
        return None
    packed = image.packed_file
    if not packed or not 0 < packed.size <= _MAX_PACKED_BYTES:
        return None
    work.take(packed=packed.size)
    source = hashlib.sha256(packed.data).hexdigest()
    slot = next((str(node.get(k)) for k in _SLOT_PROPS if node.get(k)), "")
    # Since image.is_dirty is strictly False and packed_files has 1 entry, the packed bytes are the
    # exact canonical pixel source (invariant to Blender's lazy RAM ibuf decode cache!).
    return hash_value([slot, source, int(image.size[0]), int(image.size[1]), bool(image.is_float), image.colorspace_settings.name, image.alpha_mode])
