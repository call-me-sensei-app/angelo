# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Wind on a scatter system: a seeded sway with no keyframes (doc/angelo/scatter.rst, "Wind").

Wind is its own object, ``<system> Wind``, at the world origin, with one Geometry Nodes modifier running a new
``Angelo Scatter Wind`` group that reads the system's instances (an Object input) and leans each one about its ground
point. The system keeps its placement and is hidden in the viewport and renders while the wind object shows its
instances. The split is for speed: a group that reads the scene time is evaluated again on every frame, and in the
system's own group that would redo the whole Poisson-disk placement each frame (about 20 ms a frame for 70,000
instances on a bare terrain on the build VM, more with rules); the wind group only rotates instances (about 0.5 ms).

The lean of an instance at position ``p`` and time ``t`` (seconds, the Scene Time node, so no keyframes) is
``strength * sway(layer) * (0.55 + 0.35 sin(w + 0.5 a) + 0.10 sin(2.3 w + b))`` with ``w = 2 pi (f t - d.p / g)``:
a gust wave of frequency ``f`` travelling along the wind's direction ``d`` with gust fronts ``g`` apart, and ``a``
and ``b`` each instance's own random phases (from Seed). The lean stays between 10% and 100% of the strength, always
with the wind, about the horizontal axis across it. Strength 0 passes the instances through unchanged. Every engine
renders the same pose, since the pose is geometry made for the frame.

Each layer has a ``Sway <layer>`` input (0 to 1, from the layer's ``wind``): 0 keeps a layer of stones still.
"""

import math

import bpy

from . import scatter_nodes, scatter_spec, scatter_system
from .ui_text import n_

MODIFIER = "Angelo Scatter Wind"   # i18n: the modifier's name, matched by code
GROUP_NAME = "Angelo Scatter Wind"   # i18n: the node group's name
SWAY = "Sway %s"   # i18n: a Geometry Nodes input's name per layer, like the system's own English input names
GUST = "Gust Size"   # i18n: an input name, matched by code
DIRECTION_RANGE = "direction (degrees around Z from +X)"   # i18n: a parameter name with its range
GUST_RANGE = "gust_size (scene units between gust fronts)"   # i18n: a parameter name with its range
SWAY_RANGE = "sway of %s"   # i18n: a parameter name
TAU = 2.0 * math.pi

# name: (socket type, subtype, default, min, max). Angles are stored in radians (shown in degrees); the operator
# and the agent's operation take degrees.
INPUTS = {
    "System": ("NodeSocketObject", None, None, None, None),
    "Strength": ("NodeSocketFloat", "ANGLE", math.radians(6.0), 0.0, math.radians(45.0)),   # Lean at a full gust.
    "Direction": ("NodeSocketFloat", "ANGLE", 0.0, -TAU, TAU),   # Where the wind blows to, around Z from +X.
    "Frequency": ("NodeSocketFloat", "NONE", 0.4, 0.0, 5.0),     # Gusts a second.
    "Gust Size": ("NodeSocketFloat", "DISTANCE", 8.0, 0.1, 1e4),  # Between gust fronts, in scene units.
    "Seed": ("NodeSocketInt", "NONE", 0, 0, 2 ** 31 - 1),
}
DEFAULTS = {"strength": 6.0, "direction": 0.0, "frequency": 0.4, "gust_size": 8.0, "seed": 0}


MAX_SOCKET_NAME = 63   # Bytes Blender keeps of a socket's name.


def _socket_name(text):
    """``text`` cut to what a socket's name holds, at a character boundary (a long layer name stays readable)."""
    data = text.encode("utf-8")[:MAX_SOCKET_NAME]
    return data.decode("utf-8", errors="ignore")


def _interface(tree, layers):
    """The group's inputs; returns their identifiers, ``{name: identifier}`` and ``"sway"``: one per layer in order.
    Everything later finds a socket by identifier, which a rename or a cut name never changes."""
    ids = {}
    for name, (kind, subtype, default, low, high) in INPUTS.items():
        socket = tree.interface.new_socket(name, in_out="INPUT", socket_type=kind)
        if subtype not in (None, "NONE"):
            socket.subtype = subtype
        if default is not None:
            socket.default_value = default
        if low is not None:
            socket.min_value, socket.max_value = low, high
        ids[name] = socket.identifier
    ids["sway"] = []
    for layer in layers:
        socket = tree.interface.new_socket(_socket_name(SWAY % layer["name"]), in_out="INPUT",
                                           socket_type="NodeSocketFloat")
        socket.subtype = "FACTOR"
        socket.default_value = layer.get("wind", scatter_spec.DEFAULT_WIND)
        socket.min_value, socket.max_value = 0.0, 1.0
        ids["sway"].append(socket.identifier)
    tree.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    return ids


def _by_id(node, identifier):
    return next(socket for socket in node.outputs if socket.identifier == identifier)


def _sway(t, inputs, ids):
    """The instance's layer's Sway input, by its ``angelo_layer``."""
    if len(ids["sway"]) == 1:
        return _by_id(inputs, ids["sway"][0])
    switch = t.node("GeometryNodeIndexSwitch", data_type="FLOAT")
    while len(switch.index_switch_items) < len(ids["sway"]):
        switch.index_switch_items.new()
    index = t.node("GeometryNodeInputNamedAttribute", {"Name": scatter_nodes.LAYER_ATTRIBUTE}, data_type="INT")
    t.set(switch, "Index", t.out(index, "Attribute"))
    for position, identifier in enumerate(ids["sway"]):
        t.set(switch, position + 1, _by_id(inputs, identifier))   # Index first, then one per layer.
    return t.out(switch)


def build(layers, name=GROUP_NAME):
    """A new wind group for a system with checked ``layers``; returns ``(group, input identifiers)``."""
    tree = bpy.data.node_groups.new(name, "GeometryNodeTree")
    ids = _interface(tree, layers)
    t = scatter_nodes._Tree(tree)
    inputs = t.node("NodeGroupInput")
    value = lambda name: _by_id(inputs, ids[name])   # noqa: E731
    system = t.out(t.node("GeometryNodeObjectInfo", {"Object": value("System")}, transform_space="RELATIVE"),
                   "Geometry")
    t.next_column()
    angle = value("Direction")
    cos, sin = t.math("COSINE", angle), t.math("SINE", angle)
    direction = t.out(t.node("ShaderNodeCombineXYZ", {"X": cos, "Y": sin, "Z": 0.0}))
    axis = t.out(t.node("ShaderNodeCombineXYZ", {"X": t.math("MULTIPLY", sin, -1.0), "Y": cos, "Z": 0.0}))
    position = t.out(t.node("GeometryNodeInputPosition"))
    along = t.node("ShaderNodeVectorMath", operation="DOT_PRODUCT")
    t.set(along, 0, position)
    t.set(along, 1, direction)
    fronts = t.math("DIVIDE", t.out(along, "Value"), t.math("MAXIMUM", value(GUST), 1e-3))
    seconds = t.out(t.node("GeometryNodeInputSceneTime"), "Seconds")
    wave = t.math("MULTIPLY", t.math("SUBTRACT", t.math("MULTIPLY", seconds, value("Frequency")), fronts), TAU)
    t.next_column()
    seed = value("Seed")
    phase_a = t.out(t.node("FunctionNodeRandomValue",
                              {"Min": 0.0, "Max": math.pi,
                               "Seed": scatter_nodes.seeded(t, seed, scatter_nodes.offset(0))}, data_type="FLOAT"))
    phase_b = t.out(t.node("FunctionNodeRandomValue",
                              {"Min": 0.0, "Max": TAU, "Seed": scatter_nodes.seeded(t, seed, scatter_nodes.offset(1))},
                              data_type="FLOAT"))
    gust = t.math("SINE", t.math("ADD", wave, phase_a))
    flutter = t.math("SINE", t.math("MULTIPLY_ADD", wave, 2.3, phase_b))
    lean = t.math("MULTIPLY_ADD", flutter, 0.10, t.math("MULTIPLY_ADD", gust, 0.35, 0.55))
    strength = value("Strength")
    tilt = t.math("MULTIPLY", t.math("MULTIPLY", strength, _sway(t, inputs, ids)), lean)
    t.next_column()
    rotation = t.out(t.node("FunctionNodeAxisAngleToRotation", {"Axis": axis, "Angle": tilt}))
    rotated = t.node("GeometryNodeRotateInstances", {"Instances": system, "Rotation": rotation,
                                                     "Pivot Point": position, "Local Space": False})
    still = t.compare("LESS_EQUAL", strength, 0.0)
    out = t.node("GeometryNodeSwitch", {"Switch": still, "False": t.out(rotated), "True": system},
                 input_type="GEOMETRY")
    output = t.node("NodeGroupOutput")
    tree.links.new(t.out(out), output.inputs[0])
    return tree, ids


# -- the wind object ------------------------------------------------------------------------------------------
# Rename-stable links both ways (ID properties, which Undo and saving keep): the system names its wind and the wind
# its system, so a duplicated wind object or a cleared System input never takes the system's wind over. SHOWN keeps the
# system's own visibility from before wind hid it, which Off puts back.
WIND_LINK = "angelo_scatter_wind"
SYSTEM_LINK = "angelo_scatter_wind_of"   # Never scatter_realize's keys: those are the system's own records.
SHOWN = "angelo_scatter_shown"           # On the system: its visibility before wind, kept until Off gives it back.
INPUT_IDS = "angelo_scatter_inputs_ids"  # On the wind: every input's identifier ({name: id}, "sway": [per layer]).
MODIFIER_UID = "angelo_scatter_wind_modifier"   # On the wind: its own modifier's persistent_uid (a rename keeps it).
OWN_GROUP = "angelo_scatter_wind_group"         # On the wind: the group it made, the only one Off may delete.
OWN_MESH = "angelo_scatter_wind_mesh"           # On the wind: the mesh it made, the only one Off may delete.

NOT_A_SYSTEM = n_("{name} is not a scatter system; make one active or name it")
LAYERS_CHANGED = n_("{system}'s layers changed after its wind was added; turn the wind off and on again")
WIND_EDITED = n_("{system}'s wind node group was changed; turn the wind off and on again")
EDITABLE = n_("{system} was made editable; its objects are placed by hand now, and wind moves only scattered "
              "instances")
OTHER_WIND = n_("{names} also sway {system}; delete them first, then turn the wind off")
NO_LAYER = n_("{system} has no layer named {names}")
OUT_OF_RANGE = n_("{what} must be a number from {low} to {high}")
SEED_WHOLE = n_("The wind seed must be a whole number from 0 to {high}")
SWAY_SHAPE = n_("Sway is given per layer: each layer's name with a value from 0 to 1")
WIND_PLACE = n_("{system}'s wind object is not in the same scenes and view layers as the scatter (it differs in "
                "{places}); put it where the scatter is, then try again")


def modifier(obj):
    """The wind modifier of ``obj``: the one it recorded (by ``persistent_uid``, which a rename keeps), else one named
    as the wind names it."""
    if obj is None or obj.type != "MESH":
        return None
    uid = obj.get(MODIFIER_UID)
    if isinstance(uid, int):
        mod = next((m for m in obj.modifiers if m.persistent_uid == uid), None)
    else:
        mod = obj.modifiers.get(MODIFIER)
    if mod is None or mod.type != "NODES" or mod.node_group is None:
        return None
    return mod


def _linked(obj, key):
    value = obj.get(key) if obj is not None else None
    return value if isinstance(value, bpy.types.Object) else None


def wind_of(system):
    """``system``'s own wind object (the one it links and that links it back), or None. Ownership is the two links,
    whatever state the wind's modifier is in, so Off and Bring Back still find a wind whose group was cleared."""
    wind = _linked(system, WIND_LINK)
    if wind is None or _linked(wind, SYSTEM_LINK) != system:
        return None
    return wind


def drawing(system, switched=True):
    """The objects whose wind actually draws ``system`` now: a wind modifier, on, whose System input holds it (the
    live binding, not the links, which survive a cleared input or a copy retargeted by hand). With ``switched``
    False, whatever its switches (Make Editable turns them off until Bring Back gives them back)."""
    out = []
    for obj in bpy.data.objects:
        mod = modifier(obj)
        record = obj.get(INPUT_IDS)
        identifier = record.get("System") if mod is not None and hasattr(record, "get") else None
        holder = getattr(mod.properties.inputs, identifier, None) if identifier else None
        if holder is not None and getattr(holder, "value", None) == system and \
                (not switched or mod.show_viewport or mod.show_render):
            out.append(obj)
    return out


def misplaced(system, wind):
    """Where ``wind`` and ``system`` are not in the same place: every ``"scene / view layer"`` in which one of them is
    in the view layer and the other is not (a different scene, or a collection excluded there). Wind draws the
    scatter only where it is, so Make Editable, Bring Back and a wind change each need it where the system is."""
    out = []
    for scene in bpy.data.scenes:
        for layer in scene.view_layers:
            included = presence(scene, layer)[0]
            if (system.as_pointer() in included) != (wind.as_pointer() in included):
                out.append("%s / %s" % (scene.name, layer.name))
    return out


def presence(scene, layer):
    """``(in the view layer, shown in its viewports, enabled in renders)``: sets of object pointers, by Blender's own
    rules (layer.cc, layer_collection_sync), read from the scene's collection tree (the layer's cached object list is
    stale after a scripted change) and the layer's collections per occurrence. An excluded collection keeps its own
    objects out but not its children's; a collection disabled in the viewport or in renders, and a view layer's
    hidden collection (the eye), restrict everything below them; an object counts where any occurrence does. A
    collection the view layer has no layer collection for yet (synced lazily) is neither excluded nor hidden."""
    included, viewport, render = set(), set(), set()

    def walk(collection, layer_collection, hide_view, hide_render, hide_eye):
        if layer_collection is None or not layer_collection.exclude:
            for obj in collection.objects:
                included.add(obj.as_pointer())
                if not hide_view and not hide_eye:
                    viewport.add(obj.as_pointer())
                if not hide_render:
                    render.add(obj.as_pointer())
        layers = list(layer_collection.children) if layer_collection is not None else []
        for child in collection.children:
            child_layer = next((lc for lc in layers if lc.collection == child), None)
            layers = [lc for lc in layers if lc is not child_layer]   # Each occurrence once.
            walk(child, child_layer, hide_view or child.hide_viewport, hide_render or child.hide_render,
                 hide_eye or bool(child_layer is not None and child_layer.hide_viewport))
    walk(scene.collection, layer.layer_collection, False, False, False)
    return included, viewport, render


def check_place(system, wind):
    """Refuses, before anything changes, when ``wind`` is not where ``system`` is (``misplaced``)."""
    places = misplaced(system, wind) if wind is not None else []
    if places:
        raise scatter_spec.refusal(WIND_PLACE, code="UNSUPPORTED", system=system.name, places=", ".join(places))


def readers(system):
    """Every object running the wind group on ``system`` (its own wind, and copies a person made of it)."""
    return [obj for obj in bpy.data.objects if modifier(obj) is not None and _linked(obj, SYSTEM_LINK) == system]


def system_of(obj):
    """The scatter system ``obj`` is, or whose wind object (or a copy of one) it is; None otherwise."""
    if obj is None:
        return None
    if scatter_system.modifier(obj) is not None and scatter_system.LAYERS_PROPERTY in obj:
        return obj
    linked = _linked(obj, SYSTEM_LINK)
    if modifier(obj) is not None and linked is not None and linked is not obj:
        return system_of(linked)
    return None


def _ids(system, wind):
    """The wind's input identifiers, every one still in its group and one Sway per current layer; refuses first."""
    record = wind.get(INPUT_IDS)
    mod = modifier(wind)
    if mod is None or mod.node_group != wind.get(OWN_GROUP, mod.node_group):   # Its group swapped for another.
        raise scatter_spec.refusal(WIND_EDITED, code="UNSUPPORTED", system=system.name)
    kinds = {item.identifier: item.socket_type for item in mod.node_group.interface.items_tree
             if item.item_type == "SOCKET" and item.in_out == "INPUT"}
    ids = {key: record[key] for key in record.keys()} if hasattr(record, "keys") else {}
    sway = list(ids.get("sway", ()))
    # Every input still there with the kind it was made as (a deleted or retyped one would take a value, or a
    # partial set of them, it cannot hold).
    if any(kinds.get(ids.get(name)) != spec[0] for name, spec in INPUTS.items()) \
            or any(kinds.get(ident) != "NodeSocketFloat" for ident in sway):
        raise scatter_spec.refusal(WIND_EDITED, code="UNSUPPORTED", system=system.name)
    if len(sway) != len(scatter_system._layers(system)):
        raise scatter_spec.refusal(LAYERS_CHANGED, code="UNSUPPORTED", system=system.name)
    ids["sway"] = sway
    return ids


def _value(wind, identifier):
    return getattr(modifier(wind).properties.inputs, identifier)


def get_input(wind, name):
    """A wind input's value by its name (``INPUTS``), found by the identifier recorded when it was made."""
    record = wind.get(INPUT_IDS)
    return _value(wind, record[name]).value


def set_input(wind, name, value):
    _value(wind, wind[INPUT_IDS][name]).value = value


def sway_of(system, wind):
    """``{layer name: sway}`` by the system's current layer names."""
    ids = _ids(system, wind)
    return {layer["name"]: _value(wind, ident).value for layer, ident in zip(scatter_system._layers(system),
                                                                             ids["sway"])}


def settings(wind, system=None):
    """The wind's values as the operator takes them (degrees); with ``system``, its inputs are checked first
    (``_ids``), so an edited wind refuses instead of reading a socket it no longer has."""
    if system is not None:
        _ids(system, wind)
    return {"strength": round(math.degrees(get_input(wind, "Strength")), 4),
            "direction": round(math.degrees(get_input(wind, "Direction")), 4),
            "frequency": get_input(wind, "Frequency"), "gust_size": get_input(wind, GUST),
            "seed": get_input(wind, "Seed")}


def _number(value, what, low, high):
    try:   # A whole number too large for a float overflows: out of range like any other.
        number = float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else math.nan
    except OverflowError:
        number = math.nan
    if not math.isfinite(number) or not low <= number <= high:
        raise scatter_spec.refusal(OUT_OF_RANGE, what=what, low="%g" % low, high="%g" % high)
    return number


def check(strength=None, direction=None, frequency=None, gust_size=None, seed=None, sway=None):
    """The given wind values checked (degrees for the angles); None leaves a value as it is."""
    out = {}
    if strength is not None:
        out["strength"] = _number(strength, "strength (degrees of lean)", 0.0, 45.0)   # i18n: a parameter name
    if direction is not None:
        out["direction"] = _number(direction, DIRECTION_RANGE, -360.0, 360.0)
    if frequency is not None:
        out["frequency"] = _number(frequency, "frequency (gusts a second)", 0.0, 5.0)   # i18n: a parameter name
    if gust_size is not None:
        out["gust_size"] = _number(gust_size, GUST_RANGE, 0.1, 1e4)
    if seed is not None:
        if isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed < 2 ** 31:
            raise scatter_spec.refusal(SEED_WHOLE, high=str(2 ** 31 - 1))
        out["seed"] = seed
    if sway is not None:
        if not isinstance(sway, dict):
            raise scatter_spec.refusal(SWAY_SHAPE)
        out["sway"] = {name: _number(value, SWAY_RANGE % name, 0.0, 1.0) for name, value in sway.items()}
    return out


def apply(context, system, strength=None, direction=None, frequency=None, gust_size=None, seed=None, sway=None):
    """Set ``system``'s wind; strength 0 removes it and gives the system back the visibility it had. Values left None
    keep the current wind's (the defaults for new wind). Every refusal comes before anything changes, and a new wind
    that fails is removed again. Returns the receipt."""
    if system_of(system) is not system:
        raise scatter_spec.refusal(NOT_A_SYSTEM, name=system.name)
    values = check(strength, direction, frequency, gust_size, seed, sway)
    if system.get(scatter_system.REALIZED):   # Off too: Bring Back gives the wind back as it was hidden with it.
        raise scatter_spec.refusal(EDITABLE, code="UNSUPPORTED", system=system.name)
    if values.get("strength") == 0.0:
        return off(system)
    layers = scatter_system._layers(system)
    names = [layer["name"] for layer in layers]
    unknown = sorted(set(values.get("sway", {})) - set(names))
    if unknown:
        raise scatter_spec.refusal(NO_LAYER, system=system.name, names=", ".join(unknown))
    wind = wind_of(system)
    created = wind is None
    check_place(system, wind)   # A wind elsewhere would be changed while the scatter it should sway stays still.
    if created:
        wind = _create(context, system, layers)
        values = dict(DEFAULTS, **values)
    try:
        ids = _ids(system, wind)
        _value(wind, ids["System"]).value = system   # Mends an input the person cleared.
        for key, name, scale in (("strength", "Strength", math.radians), ("direction", "Direction", math.radians),
                                 ("frequency", "Frequency", float), ("gust_size", GUST, float),
                                 ("seed", "Seed", int)):
            if key in values:
                _value(wind, ids[name]).value = scale(values[key])
        for layer, value in values.get("sway", {}).items():
            _value(wind, ids["sway"][names.index(layer)]).value = value
    except Exception:
        if created:
            remove(system, wind)
        raise
    if created or SHOWN not in system:
        # The wind draws the system from now on (new, or mended after Bring Back showed the system while its
        # System input was cleared): hide the system, keeping the visibility Off gives back.
        if wind in drawing(system):
            _hide_system(system)
    wind.update_tag()
    return {"system": system.name, "wind": wind.name, **settings(wind), "sway": sway_of(system, wind)}


def off(system):
    """No wind on ``system``: its wind object goes and the system gets back the visibility it had before wind, also
    when the wind object was deleted by hand. Refuses while another object still sways it (a copy of the wind)."""
    wind = wind_of(system)
    others = [obj for obj in readers(system) if obj != wind]
    if others:
        raise scatter_spec.refusal(OTHER_WIND, code="UNSUPPORTED", system=system.name,
                                   names=", ".join(sorted(obj.name for obj in others)))
    if wind is not None:
        remove(system, wind)
    _show_system(system)
    return {"system": system.name, "wind": None, "strength": 0.0}


def _create(context, system, layers):
    name = "%s Wind" % system.name   # i18n: an object's name, like the system's own "Scatter"
    group, ids = build(layers)
    wind = bpy.data.objects.new(name, bpy.data.meshes.new(name))
    try:
        for home in list(system.users_collection) or [context.scene.collection]:   # Shows wherever the system did.
            home.objects.link(wind)
        wind.matrix_world.identity()
        shown = list(system.get(SHOWN, [system.hide_viewport, system.hide_render]))
        wind.hide_viewport, wind.hide_render = bool(shown[0]), bool(shown[1])   # Seen and rendered as the system.
        context.view_layer.update()
        if system.name in context.view_layer.objects and wind.name in context.view_layer.objects:
            wind.hide_set(system.hide_get(view_layer=context.view_layer), view_layer=context.view_layer)
        mod = wind.modifiers.new(MODIFIER, "NODES")
        mod.node_group = group
        wind[MODIFIER_UID] = mod.persistent_uid
        wind[OWN_GROUP] = group
        wind[OWN_MESH] = wind.data
        wind[INPUT_IDS] = ids
        wind[SYSTEM_LINK] = system
        system[WIND_LINK] = wind
    except Exception:
        remove(system, wind)
        raise
    return wind


def _hide_system(system):
    if SHOWN not in system:   # Kept from the first wind until Off gives it back.
        system[SHOWN] = [bool(system.hide_viewport), bool(system.hide_render)]
    system.hide_viewport = system.hide_render = True   # Still evaluated: the wind object reads it.


def forget(system):
    """The system's wind is gone (deleted by hand): the system shows as it did before the wind, and its link goes."""
    _show_system(system)
    if WIND_LINK in system:
        del system[WIND_LINK]


def _show_system(system):
    if SHOWN in system:
        shown = list(system[SHOWN])
        system.hide_viewport, system.hide_render = bool(shown[0]), bool(shown[1])
        del system[SHOWN]


def remove(system, wind):
    """Delete a wind object with the group it made and its mesh (when nothing else uses them) and its link on the
    system. A group the person put on the modifier instead is never deleted."""
    group = wind.get(OWN_GROUP)
    group = group if isinstance(group, bpy.types.NodeTree) else None
    mesh = wind.get(OWN_MESH)   # Only the mesh it made: one the person gave the wind object instead stays.
    mesh = mesh if isinstance(mesh, bpy.types.Mesh) else None
    for key in (OWN_GROUP, OWN_MESH):
        if key in wind:
            del wind[key]   # Its own links would count as users.
    bpy.data.objects.remove(wind)
    if group is not None and group.users == 0:
        bpy.data.node_groups.remove(group)
    if mesh is not None and mesh.users == 0:
        bpy.data.meshes.remove(mesh)
    if WIND_LINK in system:
        del system[WIND_LINK]
