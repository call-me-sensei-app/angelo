# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The agent's ``pixel_art`` operation, declared for Angelo's shared typed-operation pattern (``wrapped_ops``;
doc/angelo/wrapped_ops.rst), and the checks the agent reads after it (doc/angelo/pixel_art.rst, "The agent").

Plain data and pure functions, no Blender: ``wrapped_ops.registry`` registers the declaration (listed in
``wrapped_op_modules.MODULES``). Until the shared runner lands, the agent runs ``angelo.pixel_art`` from a script
and reads ``WindowManager.angelo_pixel_art_receipt``: the same facts ``checks_from_facts`` judges, so the check is
one rule whichever path ran it.

Snapshot shape ``pixel_art_checks`` reads (revision 2's facts; adapted to the shared code's accessors when it lands):
``{"target": facts}`` with ``"base"`` counts (``vertices``, ``faces``...) before and after, and ``"pixel_art"``: the
dict ``pixel_art.facts`` returns.
"""

DENSITY_TOLERANCE = 0.05    # A face's px/m may differ from the target by 5% (island snap moves, never scales).
CORNER_TOLERANCE = 0.25     # With every corner snapped, faces stretch by up to half a texel each way.
STRETCH = 0.25              # A face's texels may be at most a quarter larger or smaller than the target (an unwrap of
                            # a curved surface stretches faces; the layout only sets each island's density).

PARAMETERS = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "density": {"type": "number", "minimum": 1.0, "maximum": 4096.0, "default": 32.0,
                    "description": "Texels per world Blender unit of base mesh surface, averaged per UV island"},
        "colours": {"type": "integer", "minimum": 2, "maximum": 256, "default": 32,
                    "description": "Colours in the palette built from the model's current look"},
        "palette": {"type": "string", "default": "",
                    "description": "Hex colours to use instead of building a palette, e.g. '#1b1b2f #e43f5a ...'"},
        "unwrap": {"enum": ["SMART", "SEAMS", "KEEP"], "default": "SMART"},
        "snap": {"enum": ["ISLANDS", "CORNERS", "NONE"], "default": "ISLANDS",
                 "description": "CORNERS puts every UV on a texel corner (boxy, low-poly models)"},
        "source": {"enum": ["LOOK", "BLANK"], "default": "LOOK",
                   "description": "LOOK bakes the current materials into the texture; BLANK starts from one colour"},
        "shading": {"enum": ["LIT", "FLAT"], "default": "LIT",
                    "description": "FLAT shows exactly the palette's colours, unlit"},
    },
}


def checks_from_facts(facts, target_density=None, colours=None, snap="ISLANDS", *, palette=""):
    """What the agent's verifier states about a set-up object, from ``pixel_art.facts``: one check per fact, each
    ``{"name", "passed", "detail"}``. Each island's px/m must sit on ``target_density`` (else on their mean), each
    face's within ``STRETCH`` of it. Count only colors read through the visible surface UVs."""
    image = facts.get("image")
    density = facts.get("density_px_per_m") or {}
    checks = [
        {"name": "has_pixel_uv_map", "passed": facts.get("uv_map") is not None,
         "detail": "surface UV map: %s" % (facts.get("uv_map") or "missing")},
        {"name": "has_texture", "passed": image is not None,
         "detail": "texture %s" % ("x".join(map(str, facts.get("size", ()))) or "missing")},
    ]
    if image is None:
        return checks
    checks.append({"name": "nearest_sampling", "passed": bool(facts.get("nearest")),
                   "detail": "the texture is sampled by nearest texel (Closest)"})
    checks.append({"name": "faces_in_texture", "passed": facts.get("faces_outside", 1) == 0,
                   "detail": "%d face(s) reach outside the texture" % facts.get("faces_outside", 0)})
    defects = sum(facts.get(key, 0) for key in ("collapsed_faces", "overlap_faces", "uv_stacks", "overlapping_texels"))
    checks.append({"name": "valid_uv_layout", "passed": defects == 0 and facts.get("texels_covered", 0) > 0,
                   "detail": "%d covered texels, %d UV defects" % (facts.get("texels_covered", 0), defects)})
    checks.append({"name": "visible_texels", "passed": facts.get("texels_painted", 0) > 0,
                   "detail": "%d opaque texels sampled on the surface" % facts.get("texels_painted", 0)})
    islands = facts.get("island_density_px_per_m") or {}
    low, high = islands.get("low", 0.0), islands.get("high", 0.0)
    slack = CORNER_TOLERANCE if snap == "CORNERS" else DENSITY_TOLERANCE
    target = target_density or islands.get("mean", 0.0)
    checks.append({"name": "even_texel_density",
                   "passed": target > 0 and target * (1 - slack) <= low and high <= target * (1 + slack),
                   "detail": "islands %.1f-%.1f px/m, target %.1f" % (low, high, target)})
    face_low, face_high = density.get("low", 0.0), density.get("high", 0.0)
    checks.append({"name": "texel_stretch",
                   "passed": target > 0 and target / (1 + STRETCH) <= face_low and face_high <= target * (1 + STRETCH),
                   "detail": "faces %.1f-%.1f px/m (the unwrap's stretch), target %.1f" % (face_low, face_high,
                                                                                         target)})
    used = facts.get("colours_used", 0)
    if palette:
        from . import pixel_art_math as pam
        allowed = {pam.to_hex(rgb) for rgb in pam.parse_hex(palette)}
        sampled = set(facts.get("sampled_colours", ()))
        checks.append({"name": "palette_limit", "passed": 0 < used == len(sampled) and sampled <= allowed,
                       "detail": "%d sampled colours, %d allowed colours" % (used, len(allowed))})
    elif colours:
        checks.append({"name": "palette_limit", "passed": 0 < used <= colours,
                       "detail": "%d colour(s) used, at most %d" % (used, colours)})
    return checks


def pixel_art_checks(parameters, before, after):
    """The turn's verifier after a ``pixel_art`` call (snapshot shape in the module's docstring)."""
    values = dict({name: field.get("default") for name, field in PARAMETERS["properties"].items()}, **parameters)
    counts = ("vertices", "edges", "faces", "triangles")
    old = {key: before["target"]["base"][key] for key in counts}
    new = {key: after["target"]["base"][key] for key in counts}
    return [{"name": "geometry_unchanged", "passed": old == new, "detail": "base geometry counts match"}] + \
        checks_from_facts(after["target"]["pixel_art"], values["density"], values["colours"], values["snap"],
                          palette=values["palette"])


def pixel_art_receipt(after):
    facts = after["target"]["pixel_art"]
    return {key: facts.get(key) for key in ("size", "island_density_px_per_m", "density_px_per_m", "colours_used",
                                            "texels_painted", "nearest")}


def colours_of(pixels):
    """The distinct colours (r, g, b floats) of the opaque texels of an (N, 4) array, darkest first: floats 0..1,
    or 8-bit values (the export's, read once and never as a float copy)."""
    import numpy as np   # Only the export reads pixels; the declaration above stays plain data.
    pixels = np.asarray(pixels)
    if pixels.dtype == np.uint8:
        seen = pixels[pixels[:, 3] > 127, :3].astype(np.int64)
    else:
        seen = np.round(pixels[pixels[:, 3] > 0.5, :3] * 255.0).astype(np.int64)
    keys = np.unique(seen[:, 0] << 16 | seen[:, 1] << 8 | seen[:, 2]) if len(seen) else np.zeros(0, np.int64)
    colours = [((k >> 16) / 255.0, ((k >> 8) & 255) / 255.0, (k & 255) / 255.0) for k in keys.tolist()]
    return sorted(colours, key=lambda c: 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2])


def gimp_palette(name, colours):
    """A palette as GIMP's .gpl text (one ``R G B name`` line per colour), which Aseprite, Krita and GIMP read."""
    safe = "".join(ch for ch in name if ch.isprintable() and ch not in "\r\n") or "Palette"
    lines = ["GIMP Palette", "Name: %s" % safe, "Columns: 8", "#"]
    for r, g, b in colours:
        rgb = tuple(int(round(min(max(c, 0.0), 1.0) * 255)) for c in (r, g, b))
        lines.append("%3d %3d %3d\t#%02x%02x%02x" % (rgb + rgb))
    return "\n".join(lines) + "\n"


WRAPPED_OPS = (
    dict(kind="pixel_art", operator="angelo.pixel_art", source="angelo", target="MESH", mode="OBJECT",
         parameters=PARAMETERS, map={name: name for name in PARAMETERS["properties"]},
         reads_only=False, creates=None,
         mutates=frozenset({"mesh", "materials", "scene"}),   # UVs and material slots; the paint canvas and palette.
         new_ids=frozenset({"IMAGE", "MATERIAL", "PALETTE"}),
         # Historical triangle bound from the earlier Linux setup benchmark. See "Cost" in pixel_art.rst
         # for the expanded benchmark needed before admitting this implementation to the shared runner.
         input_bound={"triangles": 81920},
         levers=("density",),   # Fewer texels per metre: a smaller texture to bake and reduce.
         checks=pixel_art_checks, receipt=pixel_art_receipt, guide="pixel_art"),
)
