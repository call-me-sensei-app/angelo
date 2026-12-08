# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Bake every map at once (``BAKE_MAPS``): the channels, the packing presets and the request's own fields. Pure.

Contract: doc/angelo/long_jobs.rst, "Texture sets". One job bakes every PBR
channel the target's materials use into a texture set of files in ``output``:
base colour, metallic, roughness, tangent normal, emission, alpha, ambient
occlusion and height. A packing preset decides which file holds which channel
(``files``); ``job_spec`` declares the fields in ``angelo_job_start`` and calls
``validate`` for this kind. What each channel reads from a node tree is
``bake_maps_graph``'s, how the arrays become files ``bake_maps_pack``'s.

Model-facing refusals are English.
"""

import re

from .refusal_codes import RefusalError
from .ui_text import n_
from . import bake_maps_extra as extra, read_only
from .bake_maps_pairs import MAX_PAIRS, check_pairs, pairs_schema  # noqa: F401  (job_spec reads them here)

KIND = "BAKE_MAPS"
# The mesh maps a texturing pass reads (a material ID per material, signed curvature, thickness, object-space
# normal): baked only when ``mesh_maps`` names them, besides the material's channels (``maps``, or every one the
# materials use), and always a file of their own, whatever the packing (``MESH_FILES``).
# The Principled BSDF's further layers (transmission, coat, sheen, specular, subsurface): what glTF's material
# extensions (KHR_materials_transmission, _clearcoat, _sheen, _specular) and engines' layered materials read. A
# material that uses one gets it as a file of its own (``LAYER_FILES``); none is in a packed preset's slots.
LAYERS = ("TRANSMISSION", "COAT", "COAT_ROUGHNESS", "SHEEN", "SPECULAR", "SUBSURFACE")
MATERIAL_CHANNELS = ("BASE_COLOR", "METALLIC", "ROUGHNESS", "NORMAL", "EMISSION", "ALPHA", "AO", "HEIGHT", *LAYERS)
MESH_CHANNELS = ("MATERIAL_ID", "CURVATURE", "THICKNESS", "OBJECT_NORMAL")
CHANNELS = (*MATERIAL_CHANNELS, *MESH_CHANNELS)
# How many components each channel's array keeps.
WIDTH = {"BASE_COLOR": 3, "METALLIC": 1, "ROUGHNESS": 1, "NORMAL": 3, "EMISSION": 3, "ALPHA": 1, "AO": 1, "HEIGHT": 1,
         "MATERIAL_ID": 3, "CURVATURE": 1, "THICKNESS": 1, "OBJECT_NORMAL": 3, **{layer: 1 for layer in LAYERS}}
# The value a slot gets when the channel was not baked: no occlusion, no metal, half rough, opaque; flat curvature,
# full thickness, no material.
DEFAULTS = {"AO": 1.0, "METALLIC": 0.0, "ROUGHNESS": 0.5, "ALPHA": 1.0, "HEIGHT": 0.5, "EMISSION": 0.0,
            "BASE_COLOR": 0.8, "NORMAL": 0.5, "MATERIAL_ID": 0.0, "CURVATURE": 0.5, "THICKNESS": 1.0,
            "OBJECT_NORMAL": 0.5, "TRANSMISSION": 0.0, "COAT": 0.0, "COAT_ROUGHNESS": 0.03, "SHEEN": 0.0,
            "SPECULAR": 0.5, "SUBSURFACE": 0.0}   # The layers' are the Principled BSDF's own defaults.
LAYER_FILES = {"TRANSMISSION": "Transmission", "COAT": "Coat", "COAT_ROUGHNESS": "CoatRoughness", "SHEEN": "Sheen",
               "SPECULAR": "Specular", "SUBSURFACE": "Subsurface"}
# Each mesh map's file: (name, colour). A material ID is stored with the sRGB transfer so its file holds the very
# colours the receipt lists (``facts["material_ids"]``); the others are data.
MESH_FILES = {"MATERIAL_ID": ("MaterialID", True), "CURVATURE": ("Curvature", False),
              "THICKNESS": ("Thickness", False), "OBJECT_NORMAL": ("ObjectNormal", False)}
# A channel whose material value is this constant everywhere carries nothing, so a separate map of it is not written.
UNUSED_WHEN = {"METALLIC": 0.0, "EMISSION": 0.0, "ALPHA": 1.0, "TRANSMISSION": 0.0, "COAT": 0.0, "SHEEN": 0.0,
               "SUBSURFACE": 0.0, "SPECULAR": 0.5}
# A high-to-low height's three bakes: where the sources' surface is, where the target's is, its normal there.
HIGH_POSITION, LOW_POSITION, LOW_NORMAL = "HIGH_POSITION", "LOW_POSITION", "LOW_NORMAL"
PACKINGS = ("SEPARATE", "ORM", "GLTF", "UNREAL", "UNITY")
FORMATS = {"PNG": ".png", "OPEN_EXR": ".exr"}
DEPTHS = (8, 16, 32)
# 16-bit by default where 8 bits band: a tangent normal and a height map.
DEEP_BY_DEFAULT = frozenset({"Normal", "Height", "ObjectNormal"})
DEFAULT_RESOLUTION = [2048, 2048]
DEFAULT_MARGIN, MAX_MARGIN = 16, 256
MAX_TARGETS = 16
# Samples per texel for the channels read from the material (antialiasing only; they hold no noise) and for AO.
DATA_SAMPLES, AO_SAMPLES = 8, 64
DEFAULT_MINUTES = 60
# The engines' own normal-map conventions: OpenGL (+Y) except Unreal (DirectX, -Y).
DIRECTX = frozenset({"UNREAL"})
# The packing each engine Angelo targets (engine_rules.TARGETS) reads from files dropped into its own material
# editor: Unreal's ORM with a DirectX normal, Unity's mask map, and glTF's occlusion/roughness/metallic order for
# Godot (StandardMaterial3D's ORM texture) and three.js. The engine links carry a glTF file instead, which holds
# only glTF's packing (export_baked.GLTF_PACKINGS), so a set sent through a link is baked as GLTF (``packing_for``).
ENGINE_PACKING = {"GODOT": "GLTF", "UNITY": "UNITY", "UNREAL": "UNREAL", "WEB": "GLTF"}
LINK_PACKING = "GLTF"
# The keys a job that chains a bake (Make game-ready) reads from its finished receipt (long_jobs.rst, "Baking as a
# step"); the receipt itself is the job's own, unchanged.
STEP_RECEIPT = ("outputs", "maps", "facts", "materials")


class BakeMapsError(RefusalError):
    partial_changes_possible = False


# object.bake refused to write an image the person (or a script) changed while it baked (resized, reloaded, painted,
# removed): nothing of that bake is published (a texture set's ``bake_maps_steps.StepRun.stale``, a bake job's
# ``job_bake_targets.refused``), and the Bake Maps card offers it again. Here, free of ``bpy``, for the card that reads
# it from a job's reason (``bake_maps_card_corner.retries``).
DESTINATION_CHANGED = n_("An image changed while it was baking, so nothing was written. Try again")


def width_of(channel):
    """Components a channel's array keeps: ``WIDTH``'s, or a lighting or node map's own (``bake_maps_extra``)."""
    return extra.width(channel) if extra.is_extra(channel) else WIDTH[channel]


def default_of(channel):
    """A slot's value where the channel was not baked: ``DEFAULTS``', or a lighting or node map's own."""
    return extra.default(channel) if extra.is_extra(channel) else DEFAULTS[channel]


# Components of a file: (channel, index, transform), or a float for a slot nothing fills. A transform is "" (as
# baked), "invert" (1 - value: Unity's smoothness) or "flip" (1 - value: a DirectX normal's green).
def _rgb(channel, flip_green=False):
    return ((channel, 0, ""), (channel, 1, "flip" if flip_green else ""), (channel, 2, ""))


def _one(channel, transform=""):
    return ((channel, 0, transform),)


ORM_SLOTS = (("AO", 0, ""), ("ROUGHNESS", 0, ""), ("METALLIC", 0, ""))
# Unity's mask map (HDRP), which URP's metallic map reads too: R metallic, G occlusion, B detail mask, A smoothness.
UNITY_MASK = (("METALLIC", 0, ""), ("AO", 0, ""), 0.0, ("ROUGHNESS", 0, "invert"))
BASE_NAMES = {"ORM": "BaseColor", "GLTF": "BaseColor", "UNREAL": "BaseColor", "UNITY": "BaseMap"}
PACKED_NAMES = {"ORM": "ORM", "GLTF": "OcclusionRoughnessMetallic", "UNREAL": "ORM", "UNITY": "MaskMap"}


# Custom packed files (``pack_files``): "Name:R,G,B[,A]", each component a channel ("AO"), one minus a channel
# ("1-ROUGHNESS", a smoothness), a colour channel's component ("BASE_COLOR.g") or a number from 0 to 1.
MAX_PACK_FILES = 8
_PACK_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,39}$")
_COMPONENT = re.compile(r"^(?P<invert>1-)?(?P<channel>[A-Z_]+)(?:\.(?P<part>[rgb]))?$")


def parse_pack(text):
    """``(name, slots)`` of one custom packed file, as ``files`` writes it; raises BakeMapsError naming the fix."""
    name, colon, body = str(text).partition(":")
    parts = [part.strip() for part in body.split(",")] if colon else []
    if not _PACK_NAME.match(name) or len(parts) not in (3, 4):
        raise _error("Each of pack_files is \"Name:R,G,B\" or \"Name:R,G,B,A\" (a name of letters, digits, _ and "
                     "-), for example \"Mask:METALLIC,AO,0,1-ROUGHNESS\"")
    slots = []
    for part in parts:
        try:
            value = float(part)
        except ValueError:
            value = None
        if value is not None:
            if not 0.0 <= value <= 1.0:
                raise _error("A number in pack_files is from 0 to 1 (%s)" % part)
            slots.append(value)
            continue
        found = _COMPONENT.match(part)
        channel = found.group("channel") if found else None
        if channel not in CHANNELS:
            raise _error("%s in pack_files is not a channel; use one of: %s" % (part, ", ".join(CHANNELS)))
        index = "rgb".index(found.group("part")) if found.group("part") else 0
        if index and WIDTH[channel] == 1:
            raise _error("%s has one component; leave out .%s" % (channel, found.group("part")))
        slots.append((channel, index, "invert" if found.group("invert") else ""))
    return name, tuple(slots)


def pack_channels(pack_files):
    """The channels custom packed files read (they are baked even when ``maps`` leaves them out)."""
    return [slot[0] for text in pack_files or () for slot in parse_pack(text)[1] if isinstance(slot, tuple)]


def files(packing, channels, custom=()):
    """The files a texture set of ``channels`` (the ones baked or filled) is written as: ``[(name, slots, colour)]``.

    ``colour`` files are stored with the sRGB transfer in 8- and 16-bit files (base colour, emission, material ID);
    every other file holds data as it is. With material channels, a packed preset writes its base colour and packed
    map, filling a slot nothing baked with ``DEFAULTS``. Mesh, lighting and node maps write their own files in every
    packing. A set with no planned channels writes only any explicit custom packs.
    """
    used = set(channels)
    alone = {channel for channel in used if channel in MESH_CHANNELS or extra.is_extra(channel)}
    material = _material_files(packing, used) if used - alone else []
    material += [(LAYER_FILES[layer], _one(layer), False) for layer in LAYERS if layer in used]
    material += [(name, slots, False) for name, slots in (parse_pack(text) for text in custom)]
    return material + [
        (MESH_FILES[channel][0], _rgb(channel) if WIDTH[channel] == 3 else _one(channel), MESH_FILES[channel][1])
        for channel in MESH_CHANNELS if channel in channels] + extra.files(channels)


def _material_files(packing, used):
    out = []
    if packing == "SEPARATE":
        out.append(("BaseColor", _rgb("BASE_COLOR"), True))
        for channel, name in (("METALLIC", "Metallic"), ("ROUGHNESS", "Roughness")):
            if channel in used:
                out.append((name, _one(channel), False))
        if "NORMAL" in used:
            out.append(("Normal", _rgb("NORMAL"), False))
        if "EMISSION" in used:
            out.append(("Emission", _rgb("EMISSION"), True))
        for channel, name in (("ALPHA", "Alpha"), ("AO", "AO"), ("HEIGHT", "Height")):
            if channel in used:
                out.append((name, _one(channel), False))
        return out
    base = _rgb("BASE_COLOR") + ((("ALPHA", 0, ""),) if "ALPHA" in used else ())
    out.append((BASE_NAMES[packing], base, True))
    out.append((PACKED_NAMES[packing], UNITY_MASK if packing == "UNITY" else ORM_SLOTS, False))
    if "NORMAL" in used:
        out.append(("Normal", _rgb("NORMAL", flip_green=packing in DIRECTX), False))
    if "EMISSION" in used:
        out.append(("Emission", _rgb("EMISSION"), True))
    if "HEIGHT" in used:
        out.append(("Height", _one("HEIGHT"), False))
    return out


def slot_channels(packing):
    """The channels a packed preset's packed map reads (a bake fills them, else ``DEFAULTS``)."""
    if packing == "SEPARATE":
        return ()
    return tuple(slot[0] for slot in (UNITY_MASK if packing == "UNITY" else ORM_SLOTS) if isinstance(slot, tuple))


def packing_for(engine, link=False):
    """The packing a texture set for ``engine`` is baked with: the engine's own (``ENGINE_PACKING``), or glTF's when
    the set reaches the engine through an Angelo link (``link``). Raises ValueError for an engine Angelo does not
    target."""
    if engine not in ENGINE_PACKING:
        raise ValueError("engine must be one of: " + ", ".join(sorted(ENGINE_PACKING)))
    return LINK_PACKING if link else ENGINE_PACKING[engine]


def normal_convention(packing):
    """``DIRECTX`` (green down) for a packing whose engine reads normals that way, else ``OPENGL``."""
    return "DIRECTX" if packing in DIRECTX else "OPENGL"


def engine_step(target, engine, output, sources=None, link=False, resolution=None):
    """The ``angelo_job_start`` arguments of a bake step another job chains (Make game-ready): ``target``'s texture
    set for ``engine``, with the baked material, as ``validate_job`` accepts them. The step's result is the
    job's own receipt (``STEP_RECEIPT``)."""
    args = {"kind": KIND, "target": target, "output": output, "for_engine": engine, "material": True}
    if link:
        args["for_link"] = True
    if sources:
        args["sources"] = list(sources)
    if resolution is not None:
        args["resolution"] = [resolution, resolution]
    return args


def depth_of(name, request, channels=()):
    """A file's bit depth: the request's, else 8 (16 for a normal, height or lighting map) in PNG and 16 (half) in
    OpenEXR, but 32 (float) for a lighting or node map there: light and a node's values have no bound, and half
    floats end at 65,504 (a larger value would be written as infinity). ``channels``: what the file holds."""
    if "depth" in request:
        return request["depth"]
    lights = {extra.file_name(channel).lower() for channel in extra.light_channels(request)}
    held = [channel for channel in channels if extra.is_extra(channel)]
    if request.get("format", "PNG") == "OPEN_EXR":
        named = {item.get("name", "").lower() for item in request.get("node_maps", ())} | lights
        return 32 if held or name.lower() in named else 16
    # A lighting map is 16-bit too: light reaches above 1 and is stored over its range (bake_maps_pack.stored_range).
    light = name.lower() in lights or any(extra.parse(channel)[0] == extra.LIGHT for channel in held)
    return 16 if name in DEEP_BY_DEFAULT or light else 8


def safe_stem(target_name):
    """An object name as a file-name stem: letters, digits, '-', '_' and '.' (others become '_'), at most 80."""
    return ("".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in target_name).strip("._") or "Object")[:80]


def stems(target_names):
    """One file-name stem per target, unique however a file system folds case: names that clean to the same stem
    ("Hull A", "Hull_A", "hull_a") get "-2", "-3" ... in their order."""
    taken, out = set(), []
    for name in target_names:
        base = safe_stem(name)
        stem, number = base, 1
        while stem.lower() in taken:
            number += 1
            stem = "%s-%d" % (base[:76], number)
        taken.add(stem.lower())
        out.append(stem)
    return out


def file_name(stem, name, extension, tile=None):
    """``<stem>_<Map>.png`` (``stems``), with the UDIM tile number before the extension: ``Crate_Normal.1002.png``."""
    return "%s_%s%s%s" % (stem, name, "" if tile is None else ".%d" % tile, extension)


def set_files(packing, extension, targets, custom=()):
    """Every file a set writes, ``[(stem, map, tile, file)]`` for ``targets`` ``[(stem, channels, tiles)]``; raises
    BakeMapsError when two would be the same file on a case-folding file system."""
    out, seen = [], {}
    for stem, channels, tiles in targets:
        for name, _slots, _colour in files(packing, channels, custom):
            for tile in tiles or [None]:
                path = file_name(stem, name, extension, tile)
                if path.lower() in seen:
                    raise BakeMapsError("Two maps would both be written as %s; rename one of the objects" % path,
                                        code="VALIDATION")
                seen[path.lower()] = path
                out.append((stem, name, tile, path))
    return out


def card_request(size, packing, image_format, margin, material, maps, deep, stem, mesh=(), atlas=False, pack=()):
    """The request the Bake Maps card's choices make: ``maps`` None for every map the materials use, ``mesh`` the
    mesh maps, ``deep`` for 16 bits in every PNG, ``stem`` the folder's object name (already safe as a file name),
    ``atlas`` one texture set for every object."""
    request = {"kind": KIND, "resolution": [size, size], "packing": packing, "format": image_format,
               "margin": margin, "material": material, "queue": True}
    if maps is not None:
        request["maps"] = [channel for channel in MATERIAL_CHANNELS if channel in maps]
    if mesh:
        request["mesh_maps"] = [channel for channel in MESH_CHANNELS if channel in mesh]
    if atlas:
        request["atlas"] = True
    if pack:
        request["pack_files"] = list(pack)
    if deep and image_format == "PNG":
        request["depth"] = 16
    request["output"] = "Texture sets/%s maps" % stem   # i18n: a workspace folder the agent reads, named in English
    return request


def _error(message):
    return BakeMapsError(message, code="VALIDATION")


def validate(args, request, handle_check):
    """The BAKE_MAPS fields of ``args`` checked into ``request`` (``job_spec.validate_job`` did the shared ones).

    ``target`` (one object) or ``targets`` (several) name what is baked onto; ``sources`` makes it a high-to-low
    bake onto exactly one target; ``pairs`` bakes several targets each from its own sources (``check_pairs``).
    ``atlas`` writes every target into one texture set. ``handle_check(value, what)`` checks an object handle.
    """
    if "pairs" in args:
        if any(field in args for field in ("target", "targets", "sources", "cage")):
            raise _error("pairs names every target with its own sources; leave target, targets, sources and cage out")
        request["pairs"] = check_pairs(args["pairs"], handle_check)
        request.pop("target", None)
    elif ("target" in args) == ("targets" in args):
        raise _error("BAKE_MAPS needs target (one object), targets (several) or pairs (high to low), one of them")
    if "targets" in args:
        targets = args["targets"]
        if type(targets) is not list or not 1 <= len(targets) <= MAX_TARGETS:
            raise _error("targets lists 1 to %d observed object handles" % MAX_TARGETS)
        request["targets"] = [handle_check(item, "Each of targets") for item in targets]
        if len(set(request["targets"])) != len(targets):
            raise _error("targets names each object once")
        request.pop("target", None)
    # One target stays ``target``: the canonical request uses the agent's own names, so it validates again unchanged
    # (the executor and the job host each validate what the one before returned).
    aimed = request.get("targets") or [pair["target"] for pair in request.get("pairs", ())] or [request["target"]]
    if "sources" in args and len(aimed) != 1:
        raise _error("A bake from sources bakes onto exactly one target; pairs bakes several, each from its own")
    if "atlas" in args:
        if type(args["atlas"]) is not bool:
            raise _error("atlas must be true or false")
        if args["atlas"] and len(aimed) < 2:
            raise _error("atlas writes several targets into one texture set; name two or more")
        request["atlas"] = args["atlas"]
    if "mesh_maps" in args:
        mesh = args["mesh_maps"]
        if type(mesh) is not list or not mesh or any(item not in MESH_CHANNELS for item in mesh) \
                or len(set(mesh)) != len(mesh):
            raise _error("mesh_maps lists maps from: " + ", ".join(MESH_CHANNELS) + ", each once")
        request["mesh_maps"] = [channel for channel in MESH_CHANNELS if channel in mesh]
    if "pack_files" in args:
        pack = args["pack_files"]
        if type(pack) is not list or not 1 <= len(pack) <= MAX_PACK_FILES or any(type(t) is not str for t in pack):
            raise _error("pack_files lists 1 to %d custom packed files" % MAX_PACK_FILES)
        names = [parse_pack(text)[0].lower() for text in pack]
        if len(set(names)) != len(names):
            raise _error("pack_files names each file once")
        request["pack_files"] = [text.replace(" ", "") for text in pack]
    try:   # Lighting and node maps (bake_maps_extra), before maps: they make an empty maps list a whole set.
        for field, check in (("light_maps", extra.check_light), ("node_maps", extra.check_node)):
            if field in args:
                request[field] = check(args[field])
    except extra.ExtraError as error:
        raise _error(str(error)) from None
    if "maps" in args:
        maps = args["maps"]
        mesh_in_maps = [item for item in maps if item in MESH_CHANNELS] if type(maps) is list else []
        if mesh_in_maps:
            raise _error("%s: mesh maps go in mesh_maps, not maps" % ", ".join(mesh_in_maps))
        alone = {"mesh_maps", "light_maps", "node_maps"} & set(request)
        if type(maps) is not list or (not maps and not alone) \
                or any(item not in MATERIAL_CHANNELS for item in maps) or len(set(maps)) != len(maps):
            raise _error("maps lists channels from: " + ", ".join(MATERIAL_CHANNELS) + ", each once (empty only "
                         "with mesh_maps, light_maps or node_maps)")
        request["maps"] = [channel for channel in MATERIAL_CHANNELS if channel in maps]
    packing = args.get("packing", "SEPARATE")
    if packing not in PACKINGS:
        raise _error("packing must be one of: " + ", ".join(PACKINGS))
    if "for_link" in args:
        if type(args["for_link"]) is not bool:
            raise _error("for_link must be true or false")
        if "for_engine" not in args:
            raise _error("for_link needs for_engine (the engine the link sends to)")
    if "for_engine" in args:
        engine = args["for_engine"]
        if engine not in ENGINE_PACKING:
            raise _error("for_engine must be one of: " + ", ".join(sorted(ENGINE_PACKING)))
        link = args.get("for_link", False)
        wanted = packing_for(engine, link)
        if "packing" in args and packing != wanted:
            raise _error("for_engine %s%s bakes packing %s, not %s; leave packing out"
                         % (engine, " with for_link" if link else "", wanted, packing))
        request["for_engine"] = engine
        packing = wanted
        if "for_link" in args:
            request["for_link"] = link
    request["packing"] = packing
    own = {name.lower(): name for name, _slots, _colour in files(packing, CHANNELS)}   # Every file it may write.
    # A node map's name is never a file any packing writes: the baked material wires files by those names.
    roles = {name.lower(): name for each in PACKINGS for name, _slots, _colour in files(each, CHANNELS)}
    for name in extra.request_names(request).values():   # A lighting map's name is fixed and none of them.
        if name.lower() in roles:
            raise _error("%s is the name of a texture set's own %s map; give the node map another name"
                         % (name, roles[name.lower()]))
    own.update(extra.request_names(request))
    for text in request.get("pack_files", ()):
        name = parse_pack(text)[0]
        if name.lower() in own:
            raise _error("%s is already one of this texture set's files (packing %s); give the custom packed map "
                         "another name" % (own[name.lower()], packing))
    if "margin" in args:
        margin = args["margin"]
        if type(margin) is not int or not 0 <= margin <= MAX_MARGIN:
            raise _error("margin is a whole number of pixels from 0 to %d" % MAX_MARGIN)
        request["margin"] = margin
    image_format = request.setdefault("format", "PNG")
    if image_format not in FORMATS:
        raise _error("BAKE_MAPS writes PNG or OPEN_EXR files")
    if "depth" in args:
        depth = args["depth"]
        if type(depth) is not int or depth not in DEPTHS:
            raise _error("depth is 8, 16 or 32 bits")
        if (image_format == "PNG") != (depth in (8, 16)):
            raise _error("PNG files are 8 or 16 bits; OPEN_EXR files 16 (half) or 32 (float)")
        request["depth"] = depth
    if "material" in args:
        if type(args["material"]) is not bool:
            raise _error("material must be true or false")
        request["material"] = args["material"]
    request.setdefault("resolution", list(DEFAULT_RESOLUTION))
    if "output" not in request:
        raise _error("BAKE_MAPS needs output: a new workspace folder for the texture set")
    return request


# What angelo_job_start declares to the model: every request carries it, so only what an agent needs. The Bake
# Maps card's own choices (a chosen list of maps, the margin, 16 bits for every map, separate sets for several
# targets in one job) are fields the validator accepts (``FIELDS``) but the declaration leaves out: an agent bakes
# several separate objects as one job each, and one map with BAKE_TEXTURE. Declared: ``mesh_maps``, which nothing else
# bakes, and ``pairs``, ``targets`` (with ``atlas`` only: job_spec) and ``atlas``: a set of high-to-low pieces, or
# one shared texture set of objects baked from their own surfaces, which separate jobs can't make.
SCHEMA = {
    "packing": {"type": "string", "enum": list(PACKINGS)},
    "for_engine": {"type": "string", "enum": sorted(ENGINE_PACKING)},
    "for_link": {"type": "boolean"},
    "material": {"type": "boolean"},
    "mesh_maps": {"type": "array", "items": {"type": "string", "enum": list(MESH_CHANNELS)}},
    "atlas": {"type": "boolean"},
    "pack_files": {"type": "array", "items": {"type": "string"}},
    **extra.SCHEMA,
}


CARD_FIELDS = frozenset({"maps", "margin", "depth"})   # job_spec.validate_job(..., person=True) only.
FIELDS = frozenset({"target", "targets", "sources", "cage", "extrusion", "ray_distance", "output", "resolution",
                    "samples", "format", "pairs", *SCHEMA})
DESCRIPTION = ("BAKE_MAPS bakes a texture set: every PBR map the materials use, as files in output. for_engine "
               "sets that engine's packing (for_link: glTF's, which its link sends). " + extra.DESCRIPTION)

# The validators above read these as registered, read only (read_only.seal; the tools' schemas keep the originals).
read_only.seal(globals(), 'BASE_NAMES', 'PACKED_NAMES', 'DEFAULT_RESOLUTION', 'FORMATS', 'ENGINE_PACKING', 'MESH_FILES',
               'WIDTH', 'LAYER_FILES', 'DEFAULTS')
