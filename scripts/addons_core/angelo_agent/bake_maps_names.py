# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Names in a texture set: high-to-low pairs read from object names, and the material ID colours. Pure.

Contract: doc/angelo/long_jobs.rst, "Many pieces high to low" and "Mesh maps". The Bake Maps card pairs the
selection by name (``pair_by_name``); a material ID map gives each material the colour ``id_colours`` names.
"""

import re

from .bake_maps_spec import MAX_PAIRS


# Names that mark a high-to-low pair (``pair_by_name``): a low or high word after or before the name, set off by a
# space, '_', '.' or '-' ("Crate_low", "crate.high", "hp-Crate"), or a capitalised word ending a name ("CrateLow").
_LOW, _HIGH = r"low|lo|lp|lowpoly|low_poly", r"high|hi|hp|highpoly|high_poly"
_SUFFIX = re.compile(r"^(?P<base>.+?)[ _.\-](?P<word>%s|%s)$" % (_LOW, _HIGH), re.IGNORECASE)
_PREFIX = re.compile(r"^(?P<word>%s|%s)[ _.\-](?P<base>.+)$" % (_LOW, _HIGH), re.IGNORECASE)
_CAMEL = re.compile(r"^(?P<base>.*[a-z0-9])(?P<word>Low|High|LP|HP|Lowpoly|Highpoly)$")
_COPY = re.compile(r"\.\d{3,}$")   # Blender's ".001" on a duplicate's name.


def _role(name):
    """``(base, "low" | "high" | None)`` of an object name."""
    plain = _COPY.sub("", name)
    for pattern in (_SUFFIX, _PREFIX, _CAMEL):
        found = pattern.match(plain)
        if found:
            word = found.group("word").lower()
            return found.group("base").strip(" _.-").lower(), "low" if re.fullmatch(_LOW, word) else "high"
    return plain.strip().lower(), None


def pair_by_name(names, max_sources=8):
    """High-to-low pairs read from the names of ``names``: ``[(low, [highs])]`` in their order, or None unless every
    name falls in a pair. A pair is one low object (named low, or the one plain name of the group) and 1 to
    ``max_sources`` high ones of the same base name ("Crate_low" with "Crate_high" and "Crate_high.001"; "Crate"
    with "Crate_hp")."""
    groups = {}
    for name in names:
        base, role = _role(name)
        groups.setdefault(base, []).append((name, role))
    pairs = []
    for members in groups.values():
        highs = [name for name, role in members if role == "high"]
        lows = [name for name, role in members if role == "low"] or [name for name, role in members if role is None]
        if len(lows) != 1 or not 1 <= len(highs) <= max_sources or len(lows) + len(highs) != len(members):
            return None
        pairs.append((lows[0], highs))
    order = {name: index for index, name in enumerate(names)}
    return sorted(pairs, key=lambda pair: order[pair[0]]) if 1 <= len(pairs) <= MAX_PAIRS else None


def id_colours(keys):
    """``(linear, hexes)`` per material key: hues spaced by the golden angle so neighbours in
    the list differ most, saturation and value varied in short cycles, so the colours stay apart for any number of
    materials. ``linear`` is what the Emit bake emits, so the sRGB file holds the very colour ``hexes`` names."""
    import colorsys
    linear, hexes = {}, {}
    for index, key in enumerate(keys):
        hue = (index * 0.6180339887498949) % 1.0
        srgb = colorsys.hsv_to_rgb(hue, 0.6 if index % 3 == 2 else 0.9, 1.0 if index % 2 == 0 else 0.7)
        codes = tuple(round(channel * 255) for channel in srgb)
        linear[key] = tuple(_linear(code / 255) for code in codes)
        hexes[key] = "#%02X%02X%02X" % codes
    return linear, hexes


def _linear(channel):
    """The sRGB transfer undone, as the PNG writer applies it to colour files (bake_maps_encode.srgb_encode)."""
    return channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4


def material_ids(plans):
    """Linear colours by session UID for Emit, with each sRGB colour's identity and label at admission."""
    names = {material.session_uid: material.name_full for plan in plans for material in plan.graph_materials}
    # Keep the palette's name order stable across sessions, even though its lookup keys are session-local.
    ids, hexes = id_colours(sorted(names, key=lambda uid: (names[uid], uid)))
    for plan in plans:
        if "MATERIAL_ID" in plan.channels:
            plan.mesh["ids"] = ids
    return [{"material_uid": uid, "material": names[uid], "color": colour} for uid, colour in hexes.items()]


def palette_labels(palette):
    """The start palette, with current labels when the same materials still exist."""
    from .card_identity import lookup

    materials = lookup("materials", {row["material_uid"]: row["material"] for row in palette})
    return [dict(row, current_material=materials[uid].name_full) if (uid := row["material_uid"]) in materials
            else dict(row) for row in palette]


def selection(scope):
    """``(objects, active)``: the selected meshes (objects, held by identity: ``card_identity``), active first when it
    is one of them, of the launch's one scene (``card_scene.Scope``)."""
    meshes = [obj for obj in scope.selected() if obj.type == 'MESH']
    active = scope.active() if scope.active() is not None and scope.active() in meshes else None
    if active:
        meshes.remove(active)
        meshes.insert(0, active)
    return meshes, active
