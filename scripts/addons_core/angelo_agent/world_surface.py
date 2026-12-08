# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What a World shows a camera: the Sky texture, or the flat colour, that reaches its active World Output.

A script that set ``sky_type = 'NISHITA'`` inside try/except failed silently on Blender 5.2, its fallback
left a flat grey background, and the reply still claimed a physical sky. A result that changes
the World therefore states what it shows (``shows``), read the way the renderer reads it, with the rules of
the benchmark grader's ``world_background`` (tests/python/angelo_agent):

* ``active_output``: the World Output the renderer evaluates (Blender's ``ntreeShaderOutputNode``): one
  targeting the scene's engine before one targeting all engines, the active one first;
* ``used_nodes``: the nodes its Surface reaches through links the renderer follows. A muted or invalid link,
  and a link into an unavailable socket, feed nothing; a muted node passes only its internal links;
* ``colour_family``: the grader's hue bands for a linear RGB colour.

``shows(world, engine)`` is one of:

* ``{"shows": "SKY", "sky": {"type", "sun_bearing_deg", "sun_elevation_deg", ...}}``: a Sky Texture reaches the
  Surface; ``sky`` holds its sun's direction and its settings as set (``world_light.sky``);
* ``{"shows": "COLOR", "color": [r, g, b], "family": ...}``: the Surface is a Background or Emission whose
  Color is unlinked or a plain RGB node, so every direction shows that colour;
* ``{"shows": "NODES", "color_from": [node labels]}``: other nodes drive the colour; it is not evaluated here
  (the grader evaluates it per direction);
* ``{"shows": "NOTHING"}``: nothing reaches the Surface (the background renders black), or there is no World.

``strength`` is added when the Background's Strength is a plain value. With the scene, ``shows`` adds its Sun
lights and the World's brightness (``world_light``). ``fingerprint`` is a digest of every node's settings and
exact input values, which links the renderer follows, node groups' graphs, the Sun lights and the view transform, for
telling whether a script changed what the World shows. Duck-typed bpy reads, no Blender imports: the module works on any object
with Blender's node attributes.
"""

import colorsys
import math
import struct

ENGINE_TARGETS = {"CYCLES": "CYCLES", "BLENDER_EEVEE": "EEVEE"}
SHADERS = frozenset({"BACKGROUND", "EMISSION"})
MAX_NODES = 256
MAX_LABELS = 6
# A Sky texture's settings (properties, not sockets), digested by name too: the module reads any object with Blender's
# node attributes, and one without RNA (``_settings`` reads nothing of it) still has its sun noticed.
SKY_PROPERTIES = ("sky_type", "sun_elevation", "sun_rotation", "sun_size", "sun_intensity", "sun_disc", "altitude", "air_density",
                  "aerosol_density", "ozone_density", "sun_direction", "turbidity", "ground_albedo")
SKY_AND_SUN_SKY = "Angelo Sky"   # sky_nodes.SKY_NODE (Blender-side; test_blender_sky_star_keys checks they agree).
SKY_AND_SUN_OWNER = "_angelo_sky_owner"   # sky_system.OWNER: on a World Sky and Sun made (checked there too).
SKY_AND_SUN_WORLD = "_angelo_sky_world"   # sky_system.WORLD_REF: on its scene, the World its sky is (checked too).


def colour_family(rgb):
    """``warm`` (orange/yellow/red), ``blue`` (cyan to blue), ``green``, ``grey`` or ``other`` (the grader's bands)."""
    r, g, b = (max(0.0, float(v)) for v in list(rgb)[:3])
    hue, saturation, value = colorsys.rgb_to_hsv(r, g, b)
    if saturation < 0.12 or value <= 0.0:
        return "grey"
    degrees = hue * 360
    if degrees < 70 or degrees >= 330:
        return "warm"
    if degrees < 165:
        return "green"
    if degrees < 260:
        return "blue"
    return "other"


def active_output(tree, engine=None):
    """The World Output the renderer evaluates, or None."""
    target = ENGINE_TARGETS.get(engine)
    outputs = [node for node in tree.nodes if node.type == "OUTPUT_WORLD"]
    exact = [node for node in outputs if target is not None and getattr(node, "target", "ALL") == target]
    pool = exact or [node for node in outputs if getattr(node, "target", "ALL") == "ALL"]
    if not pool and target is None:
        pool = outputs
    pool.sort(key=lambda node: not getattr(node, "is_active_output", False))
    return pool[0] if pool else None


def _feeds(tree):
    """The link feeding each input, keyed by (node name, socket identifier), as the renderer follows them."""
    feeds = {}
    for link in tree.links:
        if _follows(link):
            feeds.setdefault((link.to_node.name, link.to_socket.identifier), link)
    return feeds


def _follows(link):
    """Whether the renderer follows ``link``: not muted, valid, and into an available socket."""
    return not (getattr(link, "is_muted", False) or not getattr(link, "is_valid", True)
                or _native(link.to_socket, "is_unavailable"))


def _passed_inputs(node):
    if getattr(node, "mute", False):
        return [link.from_socket for link in getattr(node, "internal_links", ())]
    return list(node.inputs)


def used_nodes(tree, output, feeds=None):
    """Every node the output's Surface reaches through links the renderer follows, nearest first."""
    feeds = _feeds(tree) if feeds is None else feeds
    found, seen, frontier = [], set(), [(output.name, output.inputs["Surface"])]
    while frontier and len(found) < MAX_NODES:
        owner, socket = frontier.pop(0)
        link = feeds.get((owner, socket.identifier))
        if link is None or link.from_node.name in seen:
            continue
        node = link.from_node
        seen.add(node.name)
        found.append(node)
        frontier.extend((node.name, upstream) for upstream in _passed_inputs(node))
    return found


def _source(node, feeds, socket):
    """The node feeding ``socket`` of ``node`` past reroutes and muted nodes, or None."""
    for _ in range(MAX_NODES):
        link = feeds.get((node.name, socket.identifier))
        if link is None:
            return None
        node = link.from_node
        if node.type != "REROUTE" and not getattr(node, "mute", False):
            return node
        passed = _passed_inputs(node)
        if not passed:
            return None
        socket = passed[0]
    return None


def _value(socket):
    value = _native(socket, "default_value")
    try:
        return [round(float(v), 4) for v in value][:3]
    except TypeError:
        return round(float(value), 4) if isinstance(value, (int, float)) else None


def _label(node):
    return str(getattr(node, "label", "") or getattr(node, "name", "") or node.type)[:48]


def shows(world, engine=None, scene=None):
    """What ``world`` shows a camera (module docstring); with ``scene``, also its Sun lights and brightness.

    The Sky's sun bearing and settings are always read from its node (``world_light.sky``). ``scene`` adds what
    needs the live scene (``world_light``): the Sun lights that render beside it and, for a flat colour or a Sky
    the Background shows directly, the scene-linear colour and what the scene's view transform shows of it.
    """
    result, sky_node, direct = _shows(world, engine, scene)
    toward = None
    if sky_node is not None:
        from . import world_light
        result["sky"], toward = world_light.sky(sky_node)
    if scene is None:
        return result
    from . import world_light
    lights, more = world_light.sun_lights(scene, toward)
    if lights:
        result["sun_lights"] = lights
        if more:
            result["sun_lights_more"] = more
    if lights or sky_node is not None:
        result["directions"] = world_light.DIRECTIONS
    strength = result.get("strength")
    if isinstance(strength, float):
        if result["shows"] == "COLOR":
            samples = [("every direction", [round(value * strength, 5) for value in result["color"]])]
            result["brightness"] = world_light.brightness(scene, samples, "the flat colour times its strength")
        elif result["shows"] == "SKY" and direct:
            samples, reason = world_light.sky_samples(sky_node, strength)
            result["brightness"] = (world_light.brightness(
                scene, samples, "the measured default sky (world_light_table) times its strength")
                if samples else {"unread": reason})
    return result


def lighting(scene, view_layer=None):
    """What lights a render of ``scene``, compactly, for a RENDERED look's ``rendered.lighting``.

    The World as ``shows`` reads it (what it shows and its strength; a flat colour's value; a Sky's sun as bearing
    and elevation), the Sun lights that render (``world_light.sun_lights``, with ``from_sky_deg`` beside a Sky)
    and how many other lights render, by type; a light renders when its collection chain is neither excluded nor
    hidden for render in a used view layer and it is not hidden itself (``world_light.rendering``). Workbench
    lights with its own setting instead (``workbench_light``). Without it, models judged a dark
    or blue render without being told what lit it. No brightness: the picture shows that. Optional evidence: None
    when unreadable.
    """
    try:
        return _lighting(scene, view_layer)
    except (ReferenceError, RuntimeError, AttributeError, TypeError, ValueError, KeyError):
        return None


def _rendered_worlds(scene, view_layer):
    """The Worlds the render draws, one per distinct World: each rendered layer's World Override, else the scene's
    World (``view_layer`` alone when the scene renders it alone, else every used layer)."""
    if view_layer is not None and getattr(scene.render, "use_single_layer", False):
        layers = [view_layer]
    else:
        layers = [layer for layer in getattr(scene, "view_layers", ()) if getattr(layer, "use", True)]
    worlds = []
    for layer in layers or [None]:
        world = getattr(layer, "world_override", None) or getattr(scene, "world", None)
        if not any(world == other for other in worlds):
            worlds.append(world)
    return worlds


def _lighting(scene, view_layer):
    from . import world_light
    engine = getattr(getattr(scene, "render", None), "engine", None)
    if engine == "BLENDER_WORKBENCH":  # Its own studio, matcap or flat light: no scene light or World lights it.
        return {"workbench_light": str(scene.display.shading.light)}
    worlds = _rendered_worlds(scene, view_layer)
    if len(worlds) > 1:
        # Rendered layers with different World Overrides each draw their own World, so no one World's facts (what it
        # shows, its sky's sun, a Sun's angle from it) hold; the scene's lights still light every layer.
        result = {"shows": "PER_LAYER", "worlds": [None if world is None else str(world.name)[:64] for world in worlds]}
        sky_node = None
    else:
        shown, sky_node, _direct = _shows(worlds[0], engine, scene)
        result = {key: shown[key] for key in ("shows", "strength", "color") if key in shown}
    toward = None
    if sky_node is not None:
        sky, toward = world_light.sky(sky_node)
        result["sky_sun"] = {key[4:]: sky[key] for key in ("sun_bearing_deg", "sun_elevation_deg") if key in sky}
    rendered = world_light.rendering(scene, view_layer)  # The look's own layer when the scene renders one.
    lights, more = world_light.sun_lights(scene, toward, rendered)
    if lights:
        result["sun_lights"] = [{key: row[key] for key in ("name", "strength", "bearing_deg", "elevation_deg",
                                                            "from_sky_deg") if key in row} for row in lights]
        if more:
            result["sun_lights_more"] = more
    if lights or sky_node is not None:
        result["directions"] = world_light.DIRECTIONS
    others = {}
    for obj in getattr(scene, "objects", ()):
        kind = getattr(getattr(obj, "data", None), "type", None) if obj.type == "LIGHT" else None
        if kind not in (None, "SUN") and world_light.renders(obj, rendered):
            others[kind] = others.get(kind, 0) + 1
    if others:
        result["other_lights"] = others
    return result


def _shows(world, engine, scene=None):
    """``(shows, sky node or None, whether the Background's Color is that sky directly)``."""
    if world is None:
        return {"world": None, "shows": "NOTHING"}, None, False
    result = {"world": str(world.name)[:64]}
    tree = getattr(world, "node_tree", None)
    if tree is None:  # A World without a node graph renders its own colour.
        colour = [round(float(v), 4) for v in list(world.color)[:3]]
        return dict(result, shows="COLOR", color=colour, family=colour_family(colour), strength=1.0), None, False
    output = active_output(tree, engine)
    if output is None:
        return dict(result, shows="NOTHING"), None, False
    feeds = _feeds(tree)
    used = used_nodes(tree, output, feeds)
    if not used:
        return dict(result, shows="NOTHING"), None, False
    # Sky and Sun's own World (it marks the Worlds it makes) holds other Sky Textures (its clouds' lighting probes, a
    # disc-less copy): its sky is the one it names. Any other World, whatever its nodes are called: the first Sky
    # Texture reached, as neither a stored flag nor a name says what is seen.
    skies = [node for node in used if node.type == "TEX_SKY"]
    getter = getattr(world, "get", None)
    owner = getter(SKY_AND_SUN_OWNER) if callable(getter) else None
    # A sky's World: its owner's, or the scene's own (a linked copy shows the sky World it shares while the source
    # moves on). A copy of it keeps the mark but is the person's World: Sky and Sun lets it go.
    made = any(callable(getattr(holder, "get", None)) and holder.get(SKY_AND_SUN_WORLD) == world
               for holder in (owner, scene) if holder is not None)   # The source deleted: the observer's own.
    sky = next((node for node in skies if made and node.name == SKY_AND_SUN_SKY), skies[0] if skies else None)
    shader = _source(output, feeds, output.inputs["Surface"])
    if shader is not None and shader.type in SHADERS and not feeds.get((shader.name, shader.inputs["Strength"].identifier)):
        result["strength"] = _value(shader.inputs["Strength"])
    colour_node = _source(shader, feeds, shader.inputs["Color"]) if shader is not None and shader.type in SHADERS else None
    if sky is not None:
        # Nodes compared by name (unique in a tree): Blender hands out a new Python object per link read.
        return dict(result, shows="SKY"), sky, colour_node is not None and colour_node.name == sky.name
    if shader is not None and shader.type in SHADERS:
        colour = (_value(shader.inputs["Color"]) if colour_node is None else
                  _value(colour_node.outputs[0]) if colour_node.type == "RGB" else None)
        if colour is not None:
            return dict(result, shows="COLOR", color=colour, family=colour_family(colour)), None, False
    labels = [_label(node) for node in used if node.type not in ("REROUTE", "OUTPUT_WORLD")]
    return dict(result, shows="NODES", color_from=labels[:MAX_LABELS]), None, False


def fingerprint(scene):
    """What the scene's World can show, as plain values compared exactly (``changed``): its identity and colour, every
    node with its settings and input values, every link with whether the renderer follows it (``_follows``, as
    traversal reads it), node groups' graphs, the view transform and the Sun lights. Exact values, every node: a change
    anywhere in the graph counts. Never hashed: Python's numeric hash equates distinct floats (2**-61 and 1.0)."""
    world = getattr(scene, "world", None)
    engine = getattr(getattr(scene, "render", None), "engine", None)
    if world is None:
        return (engine, None)
    parts = [engine, world.name, tuple(_number(float(v)) for v in list(world.color)[:3])]
    tree = getattr(world, "node_tree", None)
    if tree is not None:
        parts.append(_graph(tree, set()))
    view = getattr(scene, "view_settings", None)  # How bright the World shows (world_light.brightness).
    parts.append(tuple(_plain(getattr(view, name, None), set(), 0)   # Floats by their bits, as everywhere.
                       for name in ("view_transform", "look", "exposure", "gamma")))
    parts.extend((obj.name, tuple(tuple(_number(float(v)) for v in row) for row in obj.matrix_world),
                  _number(float(getattr(obj.data, "energy", 0.0))), bool(getattr(obj, "hide_render", False)))
                 for obj in getattr(scene, "objects", ()) if obj.type == "LIGHT" and getattr(obj.data, "type", "") == "SUN")
    return tuple(parts)


def _number(value):
    """A float compared exactly: as itself, but a NaN (never equal to itself, and its sign and payload unseen by ``==``)
    and a signed zero (equal to the other) by their bits, so equality tells every stored value apart."""
    return ("bits", struct.pack("<d", value)) if value != value or value == 0.0 else value


def _graph(tree, seen):
    """``tree``'s nodes (name, type, mute, output flags, own settings, sockets with availability and exact values) and
    links (ends, and whether followed); ``seen``: node groups already digested (a group used twice, or itself)."""
    nodes = tuple((node.name, node.bl_idname, bool(_native(node, "mute")),
                   _native(node, "is_active_output"), _native(node, "target"), _settings(node, seen),
                   _plain(_native(node, "node_tree"), seen, 0),   # A group's graph, a custom group's inherited one too.
                   tuple(_plain(_native(node, name), seen, 0) for name in SKY_PROPERTIES) if node.type == "TEX_SKY"
                   else (),
                   _sockets(node.inputs, seen),
                   _sockets(getattr(node, "outputs", ()), seen))   # A Value or RGB node's value is its output's.
                  for node in tree.nodes)
    links = tuple((link.from_node.name, link.from_socket.identifier, link.to_node.name, link.to_socket.identifier,
                   bool(_native(link.from_socket, "is_unavailable")), _follows(link)) for link in tree.links)
    return nodes, links


_RNA = {}   # An RNA type (its Python class, or an object's own bl_rna) -> (native names, own settings, the key's owner).
_GENERATION = [None]   # The runtime RNA declaration epoch _RNA was read at.


def _settle_generation():
    """Forget every type's facts when an add-on has (un)registered a property or class since they were read
    (``_bpy._rna_declaration_generation``, the process-wide epoch: a removal and an addition that keep a type's
    property count are a change too), so a name the cache allowed before is never trusted after (reviews r6/r7 of
    the sky star). One call, no walk of a type's properties."""
    try:
        import _bpy
        generation = _bpy._rna_declaration_generation()
    except (ImportError, AttributeError):
        return   # A stand-in without the epoch: the property count decides (_rna_facts).
    if generation != _GENERATION[0]:
        _RNA.clear()
        _GENERATION[0] = generation


def _rna_facts(obj):
    """``(native, own, rna, count)`` for ``obj``'s RNA type, or None without RNA: ``native``, the property names whose
    definition Blender reads is its own (one an add-on re-registers over Blender's is the add-on's: reading it runs
    add-on code); ``own``, the native settings its type adds to its bases'. Kept per Python class, which is the RNA
    type's (an add-on reloaded and registered again defines new classes); other objects with Blender's attributes are
    told apart by their own bl_rna."""
    kind = type(obj)
    rna = getattr(obj, "bl_rna", None)
    if rna is None:
        return None
    key = kind if "bl_rna" in kind.__dict__ else id(rna)
    _settle_generation()
    facts = _RNA.get(key)
    count = len(rna.properties) if _GENERATION[0] is None else None   # Without the epoch (stand-ins): the count.
    if facts is None or facts[3] != count:
        props = list(rna.properties)
        # Blender reads the definition it finds first, the type's own before its bases' (RNA_struct_find_property),
        # and Struct.properties lists bases first: the last entry of a name is the one read. An add-on's property
        # on a base (NodeSocket.default_value) leaves a float socket's own definition, and its value, Blender's.
        found = {}
        for prop in props:
            found[prop.identifier] = bool(getattr(prop, "is_runtime", False))
        native = frozenset(name for name, runtime in found.items() if not runtime)
        # A setting the bases already have natively (a Node's name, mute) is shared, not the type's own; one an add-on
        # defines on a base (Node.clamp_result) leaves a Mix's own Clamp Result its own. Bases from the root down, so
        # the definition the nearest base reads is the one kept.
        chain, base = [], getattr(rna, "base", None)
        while base is not None:
            chain.append(base)
            base = getattr(base, "base", None)
        shared = {}
        for level in reversed(chain):
            for prop in level.properties:
                shared[prop.identifier] = bool(getattr(prop, "is_runtime", False))
        inherited = {name for name, runtime in shared.items() if not runtime}
        own = tuple(dict.fromkeys(prop.identifier for prop in props
                                  if prop.identifier in native and prop.identifier not in inherited))
        facts = _RNA[key] = (native, own, rna, count)   # The rna kept: an id is never reused while it is a key.
    return facts


def _native(obj, name):
    """``obj.name`` when only Blender defines it (never a property an add-on defines in Python, whose getter is add-on
    code, run outside the script's Undo step), else None; an object without RNA (the module's duck-typed contract) is
    read plainly."""
    facts = _rna_facts(obj)
    if facts is None:
        return _read(obj, name)
    return _read(obj, name) if name in facts[0] else None


def _sockets(sockets, seen):
    return tuple((socket.identifier, bool(_native(socket, "is_unavailable")),
                  _plain(_native(socket, "default_value"), seen, 0)) for socket in sockets)


STRUCT_DEPTH = 3     # Nested settings read: a Color Ramp's elements, a curve's points (every one).


def _settings(node, seen):
    """The values of every setting ``node``'s type adds to the shared Node ones (a Mix's ``data_type``,
    ``factor_mode``, ``blend_type`` and ``clamp_result``, MixRGB's ``use_clamp``, a Sky's sun, an image, a ramp):
    read from its RNA, so no node type's list is kept here. Settings an add-on defines in Python (``is_runtime``) are
    never read: their getters are add-on code, and the digest runs outside the script's Undo step."""
    facts = _rna_facts(node)
    if facts is None:
        return ()
    return tuple((name, _plain(_read(node, name), seen, STRUCT_DEPTH)) for name in facts[1])


def _read(owner, name):
    try:
        return getattr(owner, name, None)
    except (AttributeError, RuntimeError, ReferenceError, TypeError, ValueError):
        return None


def _plain(value, seen, depth):
    """``value`` as plain, hashable data: numbers exactly as stored (a threshold can turn the smallest change into a
    visible one), an ID by name and identity (a node group's graph too, each once), a struct's settings, every item
    of a collection."""
    if isinstance(value, float):
        return _number(value)
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, (set, frozenset)):
        return tuple(sorted(str(item) for item in value))
    rna = None if hasattr(value, "foreach_get") else getattr(value, "bl_rna", None)   # A collection: its items.
    if rna is not None:
        name = getattr(value, "name_full", None)
        if isinstance(name, str):   # An ID: by name; a node group's graph is part of what the World shows.
            # Its identity, not its name: a linked "Glow" from a library "LookDev" and a local "Glow [LookDev]" share
            # a full name.
            key = getattr(value, "session_uid", None) or name
            if hasattr(value, "nodes") and hasattr(value, "links") and key not in seen:
                seen.add(key)
                return ("ID", name, key, _graph(value, seen))
            return ("ID", name, key)
        if depth <= 0:
            return type(value).__name__
        native = _rna_facts(value)[0]
        return tuple((name, _plain(_read(value, name), seen, depth - 1))
                     for name in dict.fromkeys(prop.identifier for prop in rna.properties)
                     if name != "rna_type" and name in native)
    try:
        items = list(value)
    except TypeError:
        return type(value).__name__
    return tuple(_plain(item, seen, depth) for item in items)


def changed(scene, before):
    """``shows`` for the scene's World, with its lights and brightness, when its ``fingerprint`` differs from
    ``before``, else None."""
    if before is None or fingerprint(scene) == before:
        return None
    return shows(scene.world, getattr(getattr(scene, "render", None), "engine", None), scene)
