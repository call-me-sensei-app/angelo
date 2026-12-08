# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A texture set's lighting maps (``light_maps``) and node maps (``node_maps``): their requests, channels and files.

Contract: doc/angelo/long_jobs.rst, "Lighting maps" and "Node maps". Besides the
material's own channels, a ``BAKE_MAPS`` set may hold:

* **Lighting maps**: Cycles' own Combined, Shadow, Diffuse, Glossy and
  Transmission bakes, each with the passes it reads (Direct, Indirect, Color;
  Combined: Direct, Indirect and the Diffuse, Glossy, Transmission and Emit
  contributions), handed to ``object.bake`` as its ``pass_filter``, never read
  from the scene's bake panel. One Cycles bake and one file each.
* **Node maps**: one shader node's output in a named material (a colour, value
  or vector socket), baked as emission through the same graph as the channels.

Each is a channel of its own, named by its request (``LIGHT:<MAP>:<PASS+PASS>``,
``NODE:<KIND>:<file name>``), so the planner, the writers, UDIM tiles, shared
sets and every refusal treat it as any other channel. Pure (no Blender).
Model-facing refusals are English.
"""

import re

from . import read_only

LIGHT = "LIGHT"
NODE = "NODE"
LIGHT_MAPS = ("COMBINED", "SHADOW", "DIFFUSE", "GLOSSY", "TRANSMISSION")
# The passes each map reads (Blender's pass_filter items), in this order; all of them by default, as Blender's own.
DIRECTIONS = ("DIRECT", "INDIRECT")
LIGHTING = (*DIRECTIONS, "COLOR")
CONTRIBUTIONS = ("DIFFUSE", "GLOSSY", "TRANSMISSION", "EMIT")
PASSES = {"COMBINED": (*DIRECTIONS, *CONTRIBUTIONS), "SHADOW": (), "DIFFUSE": LIGHTING,
          "GLOSSY": LIGHTING, "TRANSMISSION": LIGHTING}
ALL_PASSES = (*LIGHTING, *CONTRIBUTIONS)
LIGHT_FILES = {"COMBINED": "Combined", "SHADOW": "Shadow", "DIFFUSE": "DiffusePass", "GLOSSY": "GlossyPass",
               "TRANSMISSION": "TransmissionPass"}
PASS_FILES = {"DIRECT": "Direct", "INDIRECT": "Indirect", "COLOR": "Color", "DIFFUSE": "Diffuse",
              "GLOSSY": "Glossy", "TRANSMISSION": "Transmission", "EMIT": "Emit"}
# A node output's kind: its socket types, its components and whether its file holds a colour (sRGB in PNG).
NODE_KINDS = {"RGBA": "COLOR", "VALUE": "VALUE", "INT": "VALUE", "BOOLEAN": "VALUE", "VECTOR": "VECTOR"}
KIND_WIDTH = {"COLOR": 3, "VALUE": 1, "VECTOR": 3}
MAX_LIGHT_MAPS = MAX_NODE_MAPS = 8
# A lighting map's samples when neither the request nor the scene gives any (a script without a scene's Cycles).
LIGHT_SAMPLES = 128
MAX_NAME = 40
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,%d}$" % (MAX_NAME - 1))
_NOT_NAME = re.compile(r"[^A-Za-z0-9]")
MAX_DATA_NAME = 63   # Blender's longest datablock and node name, in bytes.


class ExtraError(ValueError):
    """A refusal of a light or node map (bake_maps_spec raises it as its own BakeMapsError)."""


# -- channels -------------------------------------------------------------------------------------------------------
def light_channel(name, passes=()):
    return "%s:%s:%s" % (LIGHT, name, "+".join(passes))


def node_channel(kind, name):
    return "%s:%s:%s" % (NODE, kind, name)


def is_extra(channel):
    return isinstance(channel, str) and channel.startswith((LIGHT + ":", NODE + ":"))


def parse(channel):
    """``("LIGHT", map, passes)`` or ``("NODE", kind, file name)``."""
    head, first, rest = channel.split(":", 2)
    if head == LIGHT:
        return head, first, tuple(part for part in rest.split("+") if part)
    return head, first, rest


def width(channel):
    head, first, _rest = parse(channel)
    if head == LIGHT:
        return 3   # A Shadow map too: Cycles' attenuation per channel (a coloured shadow), as its own bake writes.
    return KIND_WIDTH[first]


def default(channel):
    """The value of a texel no face covers (and of a slot nothing baked): lit for a shadow map, else 0."""
    head, first, _rest = parse(channel)
    return 1.0 if head == LIGHT and first == "SHADOW" else 0.0


def neutral(channel):
    return (default(channel),) * 3


def colour(channel):
    """Whether its file holds a colour (the sRGB transfer in PNG): light other than shadow, a colour output."""
    head, first, _rest = parse(channel)
    return first != "SHADOW" if head == LIGHT else first == "COLOR"


def file_name(channel):
    head, first, rest = parse(channel)
    if head == NODE:
        return rest
    suffix = "" if tuple(rest) == PASSES[first] else "".join(PASS_FILES[part] for part in rest)
    return LIGHT_FILES[first] + suffix


def files(channels):
    """``[(name, slots, colour)]`` of the extra channels among ``channels``, in their order (as bake_maps_spec)."""
    out = []
    for channel in channels:
        if is_extra(channel):
            slots = tuple((channel, index, "") for index in range(width(channel)))
            out.append((file_name(channel), slots, colour(channel)))
    return out


def pass_filter(channel):
    """``object.bake``'s ``pass_filter`` for a lighting map: its passes, or {"NONE"} for a shadow map."""
    _head, _name, passes = parse(channel)
    return set(passes) or {"NONE"}


# -- requests -------------------------------------------------------------------------------------------------------
def _passes_ok(name, passes):
    if name == "COMBINED":
        # object.bake's bake_pass_filter_check accepts emission on its own.
        chosen = set(passes)
        return "EMIT" in chosen or (not chosen.isdisjoint(DIRECTIONS) and not chosen.isdisjoint(CONTRIBUTIONS))
    return bool(passes) or name == "SHADOW"


def check_light(items):
    """``light_maps`` checked: 1 to 8 ``{"map", "passes"?}``, each map with its passes once; canonical (every map
    with its passes in their order; a shadow map without). Raises ExtraError naming the fix."""
    if type(items) is not list or not 1 <= len(items) <= MAX_LIGHT_MAPS:
        raise ExtraError("light_maps lists 1 to %d {map, passes} objects" % MAX_LIGHT_MAPS)
    out, seen = [], set()
    for item in items:
        if type(item) is not dict or "map" not in item or set(item) - {"map", "passes"}:
            raise ExtraError("Each of light_maps is {map, passes (optional)}")
        name = item["map"]
        if name not in LIGHT_MAPS:
            raise ExtraError("A light map's map is one of: " + ", ".join(LIGHT_MAPS))
        allowed = PASSES[name]
        passes = item.get("passes", list(allowed))
        if type(passes) is not list or any(part not in allowed for part in passes) or len(set(passes)) != len(passes):
            if name == "SHADOW":
                raise ExtraError("A SHADOW light map takes no passes; leave passes out")
            raise ExtraError("%s's passes are from: %s, each once" % (name, ", ".join(allowed)))
        passes = [part for part in allowed if part in passes]
        if not _passes_ok(name, passes):
            raise ExtraError("COMBINED needs EMIT, or DIRECT or INDIRECT with one of DIFFUSE, GLOSSY or TRANSMISSION"
                             if name == "COMBINED" else "%s needs one of DIRECT, INDIRECT or COLOR" % name)
        key = (name, tuple(passes))
        if key in seen:
            raise ExtraError("light_maps names %s with those passes twice" % name)
        seen.add(key)
        out.append({"map": name, "passes": passes} if name != "SHADOW" else {"map": name})
    return out


def clean_name(text):
    """A default file name from a node's (and output's) name: letters and digits only, at most 40."""
    return _NOT_NAME.sub("", text or "")[:MAX_NAME]


def node_file(item, output_name, taken=()):
    """Use the explicit name or derive one from the resolved socket, avoiding the already folded names in ``taken``."""
    if "name" in item:
        return item["name"]
    base = (clean_name(item["node"]) + clean_name(output_name))[:MAX_NAME] or "Node"
    name, number = base, 1
    while name.casefold() in taken:
        suffix = "Node" if number == 1 else f"Node-{number}"
        name = base[:MAX_NAME - len(suffix)] + suffix
        number += 1
    return name


def check_node(items):
    """Check the node map fields and explicit names. Defaults are assigned to resolved sockets during planning."""
    if type(items) is not list or not 1 <= len(items) <= MAX_NODE_MAPS:
        raise ExtraError("node_maps lists 1 to %d {material, node, output, name} objects" % MAX_NODE_MAPS)
    out, names = [], set()
    for item in items:
        if type(item) is not dict or not {"material", "node"} <= set(item) \
                or set(item) - {"material", "node", "output", "name"}:
            raise ExtraError("Each of node_maps is {material, node, output (optional), name (optional)}")
        for field in ("material", "node", "output"):
            if field in item and (type(item[field]) is not str or not item[field]
                                  or len(item[field].encode("utf-8")) > MAX_DATA_NAME):
                raise ExtraError("A node map's %s is a name of 1 to %d bytes" % (field, MAX_DATA_NAME))
        checked = {field: item[field] for field in ("material", "node", "output") if field in item}
        if "name" in item:
            name = item["name"]
            if type(name) is not str or not NAME.fullmatch(name):
                raise ExtraError("A node map's name names its file: letters, digits, _ and - (at most %d), starting with a "
                                 "letter or digit" % MAX_NAME)
            if name.casefold() in names:
                raise ExtraError("node_maps writes two files named %s; give one a name" % name)
            names.add(name.casefold())
            checked["name"] = name
        out.append(checked)
    return out


def light_channels(request):
    return [light_channel(item["map"], item.get("passes", ())) for item in request.get("light_maps", ())]


def _light_names(request):
    return {name.casefold(): name for name in map(file_name, light_channels(request))}


def _name_clash(name, clash):
    return "Node map name %s conflicts with map file %s; give the node map another name" % (name, clash)


def request_names(request):
    """Names known before planning, keyed by folded spelling for ``bake_maps_spec.validate``."""
    names = _light_names(request)
    for item in request.get("node_maps", ()):
        if "name" in item:
            name = item["name"]
            key = name.casefold()
            if key in names:
                from .bake_maps_spec import BakeMapsError   # This check runs outside the spec's ExtraError handler.
                raise BakeMapsError(_name_clash(name, names[key]), code="VALIDATION")
            names[key] = name
    return names


def node_files(request, output_names):
    """Assign filenames in request order, reserving every explicit name before allocating defaults."""
    from . import bake_maps_spec as spec

    taken = {name.casefold(): name for packing in spec.PACKINGS
             for name, _slots, _colour in spec.files(packing, spec.CHANNELS)}
    taken.update(_light_names(request))
    for packed in request.get("pack_files", ()):
        name, _slots = spec.parse_pack(packed)
        taken[name.casefold()] = name
    items = request.get("node_maps", ())
    for item in items:
        if "name" in item:
            name = item["name"]
            key = name.casefold()
            if key in taken:
                raise ExtraError(_name_clash(name, taken[key]))
            taken[key] = name
    names = []
    for item, output_name in zip(items, output_names, strict=True):
        name = node_file(item, output_name, taken)
        taken[name.casefold()] = name
        names.append(name)
    return names


def order(channels):
    """The extra channels among ``channels`` in their first order, once each."""
    out = []
    for channel in channels:
        if is_extra(channel) and channel not in out:
            out.append(channel)
    return out


# What angelo_job_start declares (bake_maps_spec.SCHEMA): every request carries it, so only the fields' shapes.
# check_node also accepts an explicit file name. The declaration uses the default assigned at admission.
SCHEMA = {
    "light_maps": {"type": "array", "items": {"type": "object", "properties": {
        "map": {"type": "string", "enum": list(LIGHT_MAPS)},
        "passes": {"type": "array", "items": {"type": "string", "enum": list(ALL_PASSES)}}},
        "required": ["map"], "additionalProperties": False}},
    "node_maps": {"type": "array", "items": {"type": "object", "properties": {
        "material": {"type": "string"}, "node": {"type": "string"}, "output": {"type": "string"}},
        "required": ["material", "node"], "additionalProperties": False}},
}
# The schema names the maps and passes; this says only what it cannot: passes default to all, a node by name. The
# finer pass rules are refused with their fix (check_light), never a wrong map, so they are not declared.
DESCRIPTION = "light_maps: Passes default to all. SHADOW none, COMBINED no COLOR. node_maps: shader node outputs. "

# Its checks read these as registered, read only (read_only.seal), as bake_maps_spec's.
read_only.seal(globals(), 'PASSES', 'LIGHT_FILES', 'PASS_FILES', 'NODE_KINDS', 'KIND_WIDTH')
