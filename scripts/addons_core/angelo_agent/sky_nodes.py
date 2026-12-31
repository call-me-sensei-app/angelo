# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Sky and Sun's node graphs, written by code from resolved values (``sky_spec.resolve``;
doc/angelo/sky_atmosphere.rst).

* ``build_world(world, sky)``: Blender's Sky Texture (multiple scattering, the sun's disc on) feeding the Background,
  and with clouds the ``Angelo Clouds`` group between them. Every node is a shader node Cycles and EEVEE both evaluate,
  so the sky, its clouds and the light they give are the same in both engines.
* The cloud layer is a flat deck at a stated altitude seen from the ground: each view direction meets the deck at
  ``direction * altitude / z``; fractal noise there, thresholded by the cover, gives the cloud's density; the horizon
  fades it out where the deck would be seen edge-on. Clouds are lit by the sky itself: the sky's radiance just beside
  the sun (a second Sky Texture looking at the sun with its disc off) through a Henyey-Greenstein forward-scattering
  lobe, plus the zenith's brightness as ambient light. Where a cloud covers the sun's disc, the disc is hidden in the
  background and in the light it casts (Cycles samples the world as drawn; EEVEE extracts its sun from it).
* ``build_haze(...)``: a homogeneous scattering layer (Volume Scatter) in a box from the ground to the layer's height,
  with Koschmieder's extinction for the stated visibility, so distance fades to the sky's colour (aerial perspective)
  and fog sits on the ground while the sky above stays visible.

The look constants below are stated, scene-independent choices, never tuned to a scene.
"""

import hashlib
import math

import bpy

from . import sky_night, sky_sun_nodes
from .sky_world_keys import WIND_DRIFT_PROP  # noqa: F401  (defined in host-safe sky_world_keys; re-exported here)

WORLD_NAME = "Angelo Sky"
SKY_NODE, SUN_SKY_NODE, ZENITH_SKY_NODE = "Angelo Sky", "Angelo Sky at Sun", "Angelo Sky at Zenith"
CLOUD_GROUP, CLOUD_NODE = "Angelo Clouds", "Angelo Clouds"
HAZE_OBJECT, HAZE_MATERIAL = "Angelo Haze", "Angelo Haze"
NIGHT_GROUP, NIGHT_NODE = "Angelo Night Sky", "Angelo Night Sky"
# On a sky World, the node groups its sky made, by pointer, each with a print of what it built (``_print``): never
# found by name or by a mark on the group, which a copy would carry too. Each World's own, so a sky built on another
# scene's World never rewrites or empties this one's (gap-sky-220 found it: a second scene's apply removed the first's
# groups by name, its clouds and stars gone and their keys with them). The pointer is a user, so a group the World made
# stays in a saved file while the World does. When the World is rebuilt or removed, a group it leaves with no user goes
# only while it is still what the sky built; any other (the person's, an edit, a copy Remap Users put in the record)
# is kept for the file with a Fake User (``release``, ``settle_released``). Residual, by the coordinator's decision on
# the review of aa1179b1679: an unedited copy Remap Users put in the record is the sky's own (nothing persistent tells
# it apart; no content is lost, the sky builds the same group again).
GROUP_REFS = {"clouds": "_angelo_sky_cloud_group", "night": "_angelo_sky_night_group"}
PRINT_SUFFIX = "_print"
# A node's properties that change with looking at it, arranging it or the language it was made in (Translate New
# Names gives new nodes names in the interface language), never with what it computes.
_VIEW_PROPS = frozenset(("name", "select", "location", "location_absolute", "width", "height", "dimensions", "hide",
                         "show_options", "show_preview", "show_texture", "is_active_output"))
SUN_DIRECTION, MOON_DIRECTION = "Angelo Sun Direction", "Angelo Moon Direction"
SKY_NODES = (SKY_NODE, SUN_SKY_NODE, ZENITH_SKY_NODE)   # Every Sky Texture: one sun and one star, drawn alike.
DAYLIGHT_NODE = "Angelo Daylight"   # The sky's Background: its strength is the exposure times the star's irradiance.
# The night layer is a second Background at strength 1, added to the daylight one (whose strength scales the sky):
# its radiances are absolute, in the units of sky_spec.DAYLIGHT_STRENGTH's 3 W/m^2 day.
STAR_SCALE = 420.0          # Voronoi cells across the sky's unit sphere: a few thousand stars above the horizon.
STAR_SIZE = 0.12            # A star's radius in cell units (about 0.016 degrees): a pixel or less at HD and 50 mm.
STAR_RADIANCE = 2.5         # The brightest star's radiance; a cell's random colour to the 4th power dims most.
MOON_RADIANCE = 0.9         # The full moon's disc: bright against the night sky, below the day sky.
EARTHSHINE = 0.02           # The dark limb lit by the Earth, as a share of the lit side.
CLOUD_PHASE_G = 0.55        # Forward scattering of cloud droplets (Henyey-Greenstein asymmetry): bright silver edges.
CLOUD_SUN = 0.35            # The share of the sun-side sky's radiance a cloud scatters towards the viewer.
CLOUD_AMBIENT = 1.0         # Skylight on the cloud, as the zenith's brightness (grey: many scatterings whiten it).
CLOUD_SELF_SHADOW = 0.6     # Thick cores are darker: the sun term falls by this share at full density.
CLOUD_SPREAD = 0.25         # Noise threshold travel: cover 0 puts it at 0.5 + spread (none), cover 1 at 0.5 - spread.
CLOUD_SOFTNESS = 0.06       # Width of a cloud's edge, in noise units.
CLOUD_CLEAR_FADE = 0.02    # Cover below this fades to none: cover 0 is clear wherever the noise peaks.
CLOUD_HORIZON = 0.08        # The deck fades out below this sine of elevation (about 4.6 degrees).
HAZE_ANISOTROPY = 0.6       # Aerosol haze scatters forward: a glow towards the sun.
FOG_ANISOTROPY = 0.3        # Fog droplets are larger but the layer is optically thick: flatter.
# EEVEE lights a volume from the world through an approximation that rings for any forward-scattering phase: a coloured
# ring at a fixed angle around the sun, its radius following the anisotropy (measured on Mesa; none at 0, none in
# Cycles). The haze gives EEVEE its own isotropic output; Cycles (and any other engine) keeps the forward glow.
# Metres the haze box reaches below the scene's lowest point. A floor exactly on the ground (the lowest point of most
# scenes) is coplanar with it: on a large ground float precision then decides which side of the floor a shadow ray
# starts, and Cycles' volume bookkeeping put a hard-edged black region on a 1.2 km plane (2.2.0 showcase). Below the
# ground the haze is never seen.
HAZE_SINK = 10.0


class _Tree:
    """Adds nodes left to right and links sockets by name."""

    def __init__(self, tree):
        self.tree, self.x = tree, -1400.0

    def node(self, idname, inputs=None, name=None, **props):
        node = self.tree.nodes.new(idname)
        if name:
            node.name = node.label = name
        for key, value in props.items():
            setattr(node, key, value)
        node.location = (self.x, 0.0)
        self.x += 180.0
        for key, value in (inputs or {}).items():
            self.set(node, key, value)
        return node

    @staticmethod
    def socket(sockets, key):
        if isinstance(key, int):
            return [s for s in sockets if s.enabled][key]
        enabled = [s for s in sockets if (s.identifier == key or s.name == key) and s.enabled]
        return enabled[0] if enabled else sockets[key]

    def set(self, node, key, value):
        target = self.socket(node.inputs, key)
        if isinstance(value, bpy.types.NodeSocket):
            self.tree.links.new(value, target)
        else:
            target.default_value = value

    def out(self, node, key=0):
        return self.socket(node.outputs, key)

    def math(self, operation, a, b=0.0, clamp=False):
        node = self.node("ShaderNodeMath", operation=operation, use_clamp=clamp)
        self.set(node, 0, a)
        if sum(s.enabled for s in node.inputs) > 1:
            self.set(node, 1, b)
        return self.out(node)

    def vmath(self, operation, a, b=None, scale=None, output=0):
        node = self.node("ShaderNodeVectorMath", operation=operation)
        self.set(node, 0, a)
        if b is not None:
            self.set(node, 1, b)
        if scale is not None:
            self.set(node, "Scale", scale)
        return self.out(node, output)

    def smooth(self, value, low, high):
        node = self.node("ShaderNodeMapRange", interpolation_type="SMOOTHSTEP", clamp=True)
        self.set(node, "From Min", low)
        self.set(node, "From Max", high)
        self.set(node, "Value", value)
        return self.out(node, "Result")

    def mix(self, factor, a, b, blend="MIX"):
        node = self.node("ShaderNodeMix", data_type="RGBA", blend_type=blend)
        self.set(node, "Factor_Float", factor)
        self.set(node, "A_Color", a)
        self.set(node, "B_Color", b)
        return self.out(node, "Result_Color")


def _sky(t, name, sky, disc, vector=None):
    star = sky["star"]
    # The star is the Sky Texture's own (Angelo's sun_temperature and limb_darkening): its spectrum lights the sky and
    # the disc, which darkens to its limb by the star's coefficient (intern/sky sky_nishita.h).
    node = t.node("ShaderNodeTexSky", name=name, sky_type="MULTIPLE_SCATTERING", sun_disc=disc,
                  sun_elevation=math.radians(sky["apparent_elevation"]), sun_rotation=sky["rotation"],
                  sun_intensity=star["disc_intensity"], sun_size=math.radians(star["angle"]),
                  aerosol_density=sky["aerosols"], sun_temperature=star["temperature"],
                  limb_darkening=star["limb_darkening"])
    if vector is not None:
        t.set(node, "Vector", vector)
    return node


def _new_group(name):
    return bpy.data.node_groups.new(name, "ShaderNodeTree")


def sky_groups(world):
    """The node groups ``world``'s sky recorded (``GROUP_REFS``), each once. Never a group by its name."""
    if world is None:
        return []
    groups = []
    for key in GROUP_REFS.values():
        group = world.get(key)
        if isinstance(group, bpy.types.ShaderNodeTree) and group not in groups:
            groups.append(group)
    return groups


def _plain(value):
    """``value`` as plain Python, every float exactly as Blender stores it (never rounded: any stored edit counts)."""
    if isinstance(value, (set, frozenset)):
        return tuple(sorted(value))
    if hasattr(value, "__len__") and not isinstance(value, str):
        return tuple(_plain(item) for item in value)
    return value


_SETTINGS = {}   # Each type's settings (``_print``), read from its RNA once.
_NO_SKIP = frozenset(("select",))   # An interface item's name is its socket's: an edit.
_BUILT = {}   # Each kind's print as this build of the add-on makes it, once one is made in this session.


def _settings(item, skip=_VIEW_PROPS):
    """Every editable setting of ``item`` (a node, an interface socket), as values, ``skip`` left out."""
    key = (item.bl_rna.identifier, skip)
    names = _SETTINGS.get(key)
    if names is None:
        names = _SETTINGS[key] = tuple(
            prop.identifier for prop in item.bl_rna.properties if not prop.is_readonly
            and prop.type not in {"POINTER", "COLLECTION"} and prop.identifier not in skip)
    return [_plain(getattr(item, name)) for name in names]


def _animated(group):
    """Whether ``group`` animates anything (an action, a driver, an NLA track): the sky never animates inside its
    groups (its keys are on the World's own nodes), so any of these is the person's."""
    data = group.animation_data
    return data is not None and bool(data.action or len(data.drivers) or len(data.nla_tracks))


def _print(group):
    """What ``group`` computes, as a short digest: every editable setting of its interface (a socket's default and
    range included), each node's settings and inputs (never its name), its links, muted or not, between nodes in
    that order, and whether it animates anything (``_animated``)."""
    parts = [(item.item_type, _settings(item, _NO_SKIP)) for item in group.interface.items_tree]
    parts.append(_animated(group))
    nodes = sorted(((repr((node.bl_idname, _settings(node), [_plain(socket.default_value) for socket in node.inputs
                                                              if hasattr(socket, "default_value")])), node)
                    for node in group.nodes), key=lambda entry: entry[0])
    order = {node.as_pointer(): index for index, (_text, node) in enumerate(nodes)}
    parts.extend(text for text, _node in nodes)
    parts.extend(sorted((order[link.from_node.as_pointer()], link.from_socket.identifier,
                         order[link.to_node.as_pointer()], link.to_socket.identifier, link.is_muted)
                        for link in group.links))
    return hashlib.sha1(repr(parts).encode()).hexdigest()


def _record(world, kind, group, made=None):
    """Record ``group`` on ``world`` as its ``kind`` with its print (``made``: already known; a group just built is
    printed, and its print is this build's for the kind from now on)."""
    if made is None:
        made = _BUILT[kind] = _print(group)
    world[GROUP_REFS[kind]] = group
    world[GROUP_REFS[kind] + PRINT_SUFFIX] = made
    return group


def release(world):
    """Before ``world``'s nodes or the World itself go: ``(reusable, released)``. ``released``: each group they use
    or its record names, once, with whether it is still what the sky built (recorded, its print unchanged).
    ``reusable``: by kind, a recorded group still exactly what this build of the add-on makes. The record cleared."""
    if world is None:
        return {}, []
    built, recorded, reusable = set(), [], {}
    for kind, key in GROUP_REFS.items():
        group, made = world.get(key), world.get(key + PRINT_SUFFIX)
        if isinstance(group, bpy.types.ShaderNodeTree):
            recorded.append(group)   # Every recorded group is released, changed or not.
            if isinstance(made, str) and _print(group) == made:
                built.add(group.session_uid)
                if _BUILT.get(kind) == made:
                    reusable[kind] = group
        for name in (key, key + PRINT_SUFFIX):
            if name in world:
                del world[name]
    tree = world.node_tree
    used = [node.node_tree for node in tree.nodes if node.type == "GROUP" and node.node_tree] if tree else []
    released, seen = [], set()
    for group in recorded + used:
        if group.session_uid not in seen:
            seen.add(group.session_uid)
            released.append((group, group.session_uid in built))
    return reusable, released


def settle_released(released):
    """After the World let go (``release``): a group left with no user goes if it is still the sky's own build, and
    is otherwise kept with a Fake User, so a save keeps the person's work."""
    for group, built in released:
        try:
            if group.users:
                continue
        except ReferenceError:   # Removed already (two records naming one group).
            continue
        if built:
            bpy.data.node_groups.remove(group)
        else:
            group.use_fake_user = True


def _cloud_group():
    """The cloud deck as one shader group: Direction, Sky, Sun Sky, Zenith Sky, Sun Direction, Cover, Altitude, Scale,
    Offset in; Color out."""
    group = _new_group(CLOUD_GROUP)
    sockets = (("Direction", "NodeSocketVector"), ("Sky", "NodeSocketColor"), ("Sun Sky", "NodeSocketColor"),
               ("Zenith Sky", "NodeSocketColor"), ("Sun Direction", "NodeSocketVector"),
               ("Cover", "NodeSocketFloat"), ("Altitude", "NodeSocketFloat"), ("Scale", "NodeSocketFloat"),
               ("Offset", "NodeSocketVector"))
    for name, kind in sockets:
        group.interface.new_socket(name, in_out="INPUT", socket_type=kind)
    group.interface.new_socket("Color", in_out="OUTPUT", socket_type="NodeSocketColor")
    t = _Tree(group)
    inputs = t.node("NodeGroupInput")
    get = lambda name: t.out(inputs, name)   # noqa: E731
    split = t.node("ShaderNodeSeparateXYZ", {"Vector": get("Direction")})
    z = t.out(split, "Z")
    # The deck: where this direction meets the plane at Altitude, moved by the wind, in units of the cloud's size.
    reach = t.math("DIVIDE", get("Altitude"), t.math("MAXIMUM", z, 0.02))
    point = t.vmath("ADD", t.vmath("SCALE", get("Direction"), scale=reach), get("Offset"))
    on_deck = t.node("ShaderNodeSeparateXYZ", {"Vector": point})
    flat = t.node("ShaderNodeCombineXYZ", {"X": t.out(on_deck, "X"), "Y": t.out(on_deck, "Y")})
    uv = t.vmath("DIVIDE", t.out(flat), t.out(t.node("ShaderNodeCombineXYZ", {"X": get("Scale"), "Y": get("Scale"),
                                                                               "Z": 1.0})))
    noise = t.node("ShaderNodeTexNoise", {"Vector": uv, "Scale": 1.0, "Detail": 6.0, "Roughness": 0.55},
                   noise_dimensions="3D", normalize=True)
    threshold = t.math("SUBTRACT", 0.5 + CLOUD_SPREAD, t.math("MULTIPLY", get("Cover"), 2.0 * CLOUD_SPREAD))
    density = t.smooth(t.out(noise, "Fac"), t.math("SUBTRACT", threshold, CLOUD_SOFTNESS),
                       t.math("ADD", threshold, CLOUD_SOFTNESS))
    alpha = t.math("MULTIPLY", density, t.smooth(z, 0.0, CLOUD_HORIZON))
    # Cover 0 is a clear sky even where the noise peaks (a keyed sky keeps the deck while a key is clear). The fade
    # takes the lowest 2 % of cover (a tenth of FEW's 1.5 oktas), so every named cover draws as before.
    fade = t.math("MINIMUM", t.math("MULTIPLY", get("Cover"), 1.0 / CLOUD_CLEAR_FADE), 1.0)
    alpha = t.math("MULTIPLY", alpha, fade)
    # Light: Henyey-Greenstein relative to isotropic, (1 - g^2) / (1 + g^2 - 2 g cos)^1.5, times the sun-side sky.
    g = CLOUD_PHASE_G
    cosine = t.vmath("DOT_PRODUCT", get("Direction"), get("Sun Direction"), output="Value")
    base = t.math("SUBTRACT", 1.0 + g * g, t.math("MULTIPLY", cosine, 2.0 * g))
    phase = t.math("DIVIDE", 1.0 - g * g, t.math("POWER", base, 1.5))
    shade = t.math("MULTIPLY", t.math("SUBTRACT", 1.0, t.math("MULTIPLY", density, CLOUD_SELF_SHADOW)),
                   CLOUD_SUN)
    sun_light = t.mix(t.math("MULTIPLY", phase, shade), (0.0, 0.0, 0.0, 1.0), get("Sun Sky"))
    grey = t.out(t.node("ShaderNodeRGBToBW", {"Color": get("Zenith Sky")}))
    ambient = t.out(t.node("ShaderNodeCombineColor", {"Red": grey, "Green": grey, "Blue": grey}))
    ambient = t.mix(CLOUD_AMBIENT, (0.0, 0.0, 0.0, 1.0), ambient)
    cloud = t.mix(1.0, sun_light, ambient, blend="ADD")
    result = t.mix(alpha, get("Sky"), cloud)
    t.set(t.node("NodeGroupOutput"), "Color", result)
    return group


def _night_group():
    """Stars and the moon: Direction, Moon Direction, Sun Direction, Night (0 day to 1 night), Moon (disc radiance)
    in; Color out. The moon's disc is a sphere seen from the Earth: each pixel's point on it gets a normal facing the
    viewer, lit where it faces the sun, so the phase draws its own terminator."""
    group = _new_group(NIGHT_GROUP)
    for name, kind in (("Direction", "NodeSocketVector"), ("Moon Direction", "NodeSocketVector"),
                       ("Sun Direction", "NodeSocketVector"), ("Night", "NodeSocketFloat"),
                       ("Moon", "NodeSocketFloat")):
        group.interface.new_socket(name, in_out="INPUT", socket_type=kind)
    group.interface.new_socket("Color", in_out="OUTPUT", socket_type="NodeSocketColor")
    t = _Tree(group)
    inputs = t.node("NodeGroupInput")
    get = lambda name: t.out(inputs, name)   # noqa: E731
    z = t.out(t.node("ShaderNodeSeparateXYZ", {"Vector": get("Direction")}), "Z")
    above = t.smooth(z, 0.0, 0.1)   # Stars fade into the horizon's thicker air.
    cells = t.node("ShaderNodeTexVoronoi", {"Vector": get("Direction"), "Scale": STAR_SCALE},
                   voronoi_dimensions="3D", feature="F1")
    point = t.math("SUBTRACT", 1.0, t.smooth(t.out(cells, "Distance"), 0.0, STAR_SIZE))
    brightness = t.math("POWER", t.out(t.node("ShaderNodeSeparateColor", {"Color": t.out(cells, "Color")}), "Red"),
                        4.0)
    stars = t.math("MULTIPLY", t.math("MULTIPLY", point, brightness), STAR_RADIANCE)
    stars = t.math("MULTIPLY", t.math("MULTIPLY", stars, above), get("Night"))
    # The moon: the view direction's offset from the moon's centre, in units of the disc's radius.
    radius = math.radians(sky_night.MOON_ANGLE / 2.0)
    along = t.vmath("DOT_PRODUCT", get("Direction"), get("Moon Direction"), output="Value")
    offset = t.vmath("SUBTRACT", get("Direction"), t.vmath("SCALE", get("Moon Direction"), scale=along))
    disc = t.vmath("SCALE", offset, scale=1.0 / math.sin(radius))
    r2 = t.vmath("DOT_PRODUCT", disc, disc, output="Value")
    inside = t.math("MULTIPLY", t.math("LESS_THAN", r2, 1.0), t.math("GREATER_THAN", along, 0.0))
    depth = t.math("SQRT", t.math("MAXIMUM", t.math("SUBTRACT", 1.0, r2), 0.0))
    normal = t.vmath("SUBTRACT", disc, t.vmath("SCALE", get("Moon Direction"), scale=depth))
    lit = t.math("MAXIMUM", t.vmath("DOT_PRODUCT", normal, get("Sun Direction"), output="Value"), EARTHSHINE)
    moon = t.math("MULTIPLY", t.math("MULTIPLY", inside, lit), get("Moon"))
    moon = t.math("MULTIPLY", t.math("MULTIPLY", moon, get("Night")), t.smooth(along, 0.0, 0.0001))
    glow = t.out(t.node("ShaderNodeCombineColor", {"Red": 0.95, "Green": 0.93, "Blue": 0.88}))   # Regolith grey.
    colour = t.mix(t.math("ADD", stars, moon), (0.0, 0.0, 0.0, 1.0), glow)
    t.set(t.node("NodeGroupOutput"), "Color", colour)
    return group


def build_world(world, sky, night_layer=None, layers=None, scene=None):
    """Replace ``world``'s nodes with the sky for ``sky`` (``sky_spec.resolve``'s result); returns the sky node.
    ``night_layer``: build the stars and moon even while ``sky`` is daylight (an animation into the night); by
    default only when it is night. ``layers`` ``{"clouds"}``: build the cloud deck even where ``sky`` needs none (a
    keyed sky whose other keys do); by default as ``sky`` needs it. The sun's and the
    moon's directions are one named Combine XYZ each (``SUN_DIRECTION``, ``MOON_DIRECTION``), so an animation keys
    them in one place."""
    layers = layers or {}
    with_clouds = layers.get("clouds", sky["clouds"] > 0.0)
    world.use_nodes = True
    tree = world.node_tree
    reusable, released = release(world)
    tree.nodes.clear()
    t = _Tree(tree)
    main = _sky(t, SKY_NODE, sky, True)
    colour = t.out(main)
    moon = sky.get("moon")
    night_layer = (moon is not None and sky["night"] > 0.0) if night_layer is None else (night_layer and moon)
    sun = None
    with_halo = float(sky.get("ice_halo", 0.0)) > 1e-4
    if with_clouds or night_layer or with_halo:
        sun = sky_sun_nodes.sun_direction(t, sky, SUN_DIRECTION)
    if with_clouds:
        direction = t.out(t.node("ShaderNodeTexCoord"), "Generated")
        at_sun = _sky(t, SUN_SKY_NODE, sky, False, sun)
        at_zenith = _sky(t, ZENITH_SKY_NODE, sky, False, t.out(t.node("ShaderNodeCombineXYZ", {"Z": 1.0})))
        node = t.node("ShaderNodeGroup", name=CLOUD_NODE)
        group = reusable.get("clouds")   # The sky's own, unchanged: used again, not built again.
        node.node_tree = _record(world, "clouds", group or _cloud_group(), _BUILT["clouds"] if group else None)
        for key, value in (("Direction", direction), ("Sky", colour), ("Sun Sky", t.out(at_sun)),
                           ("Zenith Sky", t.out(at_zenith)), ("Sun Direction", sun), ("Cover", sky["clouds"]),
                           ("Altitude", sky["cloud_altitude"]), ("Scale", sky["cloud_scale"])):
            t.set(node, key, value)
        if sky["wind"]:
            _drive_wind(node, sky["wind"], scene)
        colour = t.out(node)
    if with_halo:
        from . import sky_ice_halo
        h_node = t.node("ShaderNodeGroup", name=sky_ice_halo.ICE_HALO_NODE)
        h_group = reusable.get("ice_halo")
        h_node.node_tree = _record(world, "ice_halo", h_group or sky_ice_halo.build_ice_halo_group(), None)
        h_dir = t.out(t.node("ShaderNodeTexCoord"), "Generated")
        h_sun_sky = _sky(t, "Angelo Sky Halo Sun", sky, False, sun)
        for key, value in (("Direction", h_dir), ("Sun Direction", sun), ("Sun Sky", t.out(h_sun_sky)),
                           ("Strength", float(sky["ice_halo"])), ("Cloud Cover", float(sky["clouds"]))):
            t.set(h_node, key, value)
        colour = t.vmath("ADD", colour, t.out(h_node))
    background = t.node("ShaderNodeBackground", {"Color": colour, "Strength": daylight_strength(sky)},
                        name=DAYLIGHT_NODE)
    surface = t.out(background)
    if night_layer:
        node = t.node("ShaderNodeGroup", name=NIGHT_NODE)
        group = reusable.get("night")
        node.node_tree = _record(world, "night", group or _night_group(), _BUILT["night"] if group else None)
        moon_direction = t.node("ShaderNodeCombineXYZ", name=MOON_DIRECTION)
        for axis, value in zip("XYZ", moon["direction"]):
            t.set(moon_direction, axis, value)
        for key, value in (("Direction", t.out(t.node("ShaderNodeTexCoord"), "Generated")),
                           ("Moon Direction", t.out(moon_direction)), ("Sun Direction", sun),
                           ("Night", night_input(sky)), ("Moon", MOON_RADIANCE * 2.0 ** sky["moonlight"])):
            t.set(node, key, value)
        night = t.node("ShaderNodeBackground", {"Color": t.out(node), "Strength": 1.0})
        surface = t.out(t.node("ShaderNodeAddShader", {0: surface, 1: t.out(night)}))
    t.set(t.node("ShaderNodeOutputWorld"), "Surface", surface)
    settle_released(released)   # Once the new nodes use what they keep: the sky's own unused groups go, others stay.
    return main


def daylight_strength(sky):
    """The sky's Background strength: the exposure (``strength``) times the star's irradiance over the Sun's."""
    return sky["strength"] * sky["star"]["strength_scale"]


def night_input(sky):
    """The night layer's Night input: the night's depth, hidden by cloud cover."""
    return sky["night"] * (1.0 - sky["clouds"])


def _drive_wind(node, speed, scene=None):
    """The deck drifts east at ``speed`` metres a second: Offset.x follows the frame in the frame rate of ``scene``,
    the scene the sky is for (never whichever scene the window shows; ``fps / fps_base``: 29.97 is 30000/1001), a
    simple expression: no Python."""
    curve = node.inputs["Offset"].driver_add("default_value", 0)
    driver = curve.driver
    driver.type = "SCRIPTED"
    sky_sun_nodes.frame_rate_variables(driver, scene or bpy.context.scene)
    # The deck moves east: the sample point moves west.
    driver.expression = "-frame * fps_base / fps * %r" % float(speed)


def build_haze(scene, haze, ground, radius, unit):
    """The haze box: ``haze`` is ``sky_spec.haze``'s result, ``ground`` the lowest point in scene units, ``radius`` the
    half-width covered in scene units and ``unit`` metres per scene unit. Its floor is ``HAZE_SINK`` below the ground,
    never on it. Returns the object."""
    sink = HAZE_SINK / unit
    height = haze["height"] / unit + sink   # The top stays at the layer's height above the ground.
    mesh = bpy.data.meshes.new(HAZE_OBJECT)
    corners = [(x * radius, y * radius, z * height) for z in (0.0, 1.0) for y in (-1.0, 1.0) for x in (-1.0, 1.0)]
    faces = [(0, 2, 3, 1), (4, 5, 7, 6), (0, 1, 5, 4), (2, 6, 7, 3), (0, 4, 6, 2), (1, 3, 7, 5)]
    mesh.from_pydata(corners, [], faces)
    mesh.update()
    obj = bpy.data.objects.new(HAZE_OBJECT, mesh)
    obj.location = (0.0, 0.0, ground - sink)
    obj.hide_select = True   # It surrounds the scene: clicks must reach what is inside.
    obj.display_type = "BOUNDS"   # Its light dims the sun through it too (shadow rays see the volume): fog is darker.
    scene.collection.objects.link(obj)
    material = bpy.data.materials.new(HAZE_MATERIAL)
    material.use_nodes = True
    tree = material.node_tree
    tree.nodes.clear()
    t = _Tree(tree)
    anisotropy = FOG_ANISOTROPY if haze["visibility"] < 1.0 else HAZE_ANISOTROPY
    for target, g in (("ALL", anisotropy), ("EEVEE", 0.0)):   # An exact target wins: EEVEE's own output, isotropic.
        scatter = t.node("ShaderNodeVolumeScatter", {"Color": (1.0, 1.0, 1.0, 1.0),
                                                     "Density": haze["density"] * unit, "Anisotropy": g})
        t.set(t.node("ShaderNodeOutputMaterial", target=target), "Volume", t.out(scatter))
    from . import material_display_sync
    material_display_sync.sync(material, material_display_sync.CREATED)   # Solid view's colour, as every new material.
    obj.data.materials.append(material)
    return obj
