# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shaping a light: gobos and IES profiles (doc/angelo/light_tools.rst, "Gobos and IES").

* **Gobos** are a pattern card in front of the light, real geometry that casts the pattern's shadow: a plane parented
  to the light on its axis, sized to the beam, with a cut-out material (opaque where the pattern blocks light) that
  casts shadows but is never seen by the camera or in reflections. Because it is geometry, EEVEE and Cycles render the
  same pattern (EEVEE ignores a light's own node textures). The patterns are Angelo's own, made from Blender's
  procedural textures: WINDOW (four panes and their frame), BLINDS (slats), LEAVES (foliage breakup), DAPPLE (light
  through a canopy) and BREAKUP (soft uneven light).
* **IES profiles** shape a light's distribution by angle, as a photometric file does. Angelo's profiles are written
  from analytic curves as IESNA LM-63 text inside the file (an IES Texture node in Internal mode), so nothing is
  loaded from disk: DOWNLIGHT (a cos^4 beam cut off at 35 degrees), NARROW (a Gaussian 8-degree beam), BATWING
  (peaking at 40 degrees off axis, for even wall and ceiling washes) and FLOOD (cosine to 75 degrees). Cycles renders
  IES profiles; EEVEE does not (it draws the light unshaped), and the result says so.
"""

import math

import bpy
from mathutils import Vector

from . import light_spec

GOBOS = ("NONE", "WINDOW", "BLINDS", "LEAVES", "DAPPLE", "BREAKUP")
PROFILES = ("NONE", "DOWNLIGHT", "NARROW", "BATWING", "FLOOD")
GOBO_SUFFIX = " Gobo"
GOBO_PROP = "angelo_gobo"           # On the light: the pattern in front of it.
IES_PROP = "angelo_ies"             # On the light: its profile.
GOBO_DISTANCE = 0.15                # The card's distance in front of the light, as a share of the light's distance
                                    # to what it lights (default 3 m when it has none): sharp enough, never touching.
VERTICAL_STEP = 2.5                 # Degrees between the IES profiles' vertical angles.
# WINDOW: the opening's half-width as a share of the card, well inside the beam (the card is 1.2 times the beam's
# width), so the light lands as a window, never as the beam's round edge; the cross bars' half-width.
WINDOW_HALF, WINDOW_BAR = 0.3, 0.012


def _profile(name, angle):
    """Relative candela at ``angle`` degrees off the light's axis."""
    if name == "DOWNLIGHT":
        return math.cos(math.radians(angle)) ** 4 * max(0.0, min(1.0, (35.0 - angle) / 5.0 + 1.0)) if angle < 40 \
            else 0.0
    if name == "NARROW":
        return math.exp(-0.5 * (angle / 8.0) ** 2)
    if name == "BATWING":
        return (0.35 + 0.65 * math.exp(-0.5 * ((angle - 40.0) / 14.0) ** 2)) if angle < 75 else 0.0
    if name == "FLOOD":
        return math.cos(math.radians(angle)) if angle < 75 else 0.0
    raise light_spec.LightError("profile is one of %s" % ", ".join(PROFILES))


def ies_text(name, peak_candela=1000.0):
    """The profile ``name`` as IESNA LM-63-2002 text: type C photometry, one horizontal angle (rotationally
    symmetric), vertical angles 0 to 180 degrees."""
    verticals = [i * VERTICAL_STEP for i in range(int(180.0 / VERTICAL_STEP) + 1)]
    candela = [peak_candela * _profile(name, v) for v in verticals]
    lines = ["IESNA:LM-63-2002", "[TEST] Angelo analytic profile", "[MANUFAC] Angelo", "[LUMCAT] " + name,
             "[LUMINAIRE] Analytic %s distribution" % name.lower(), "TILT=NONE",
             "1 -1 1 %d 1 1 2 0 0 0" % len(verticals), "1 1 100"]
    lines.append(" ".join("%g" % v for v in verticals))
    lines.append("0")
    lines.append(" ".join("%.3f" % c for c in candela))
    return "\n".join(lines) + "\n"


def _light(scene, name):
    """The light ``name`` names in ``scene``, or the object itself when given one (a card holding it)."""
    from .light_system import _held_light
    obj = _held_light(scene, name)
    if obj is None or obj.type != "LIGHT":
        raise light_spec.LightError("no light %r in this scene" % getattr(name, "name", name), code="NOT_FOUND")
    return obj


def _remove_gobo(light):
    for child in list(light.children):
        if child.get(GOBO_PROP):
            mesh, materials = child.data, [s.material for s in child.material_slots if s.material]
            bpy.data.objects.remove(child)
            if mesh.users == 0:
                bpy.data.meshes.remove(mesh)
            for material in materials:
                if material.users == 0:
                    bpy.data.materials.remove(material)
    light.pop(GOBO_PROP, None)


def _beam_size(light, distance):
    """The card's width so the beam passes through it with a margin."""
    data = light.data
    if data.type == "SPOT":
        return 2.4 * distance * math.tan(min(data.spot_size, math.radians(170)) / 2.0)
    if data.type == "AREA":
        return max(data.size, data.size_y if data.shape in {"RECTANGLE", "ELLIPSE"} else 0.0) + 2.0 * distance
    return 4.0 * distance   # A point light lights every way: the card covers a 126-degree cone.


def _pattern(t, uv, name):
    """Opacity (1 blocks light) of the pattern at ``uv`` in 0..1."""
    separate = t.node("ShaderNodeSeparateXYZ", {"Vector": uv})
    u, v = t.out(separate, "X"), t.out(separate, "Y")
    if name == "WINDOW":   # A window inside the beam: the wall around it and the cross bars block.
        blocked = []
        for coordinate in (u, v):
            offset = t.math("ABSOLUTE", t.math("SUBTRACT", coordinate, 0.5))
            blocked.append(t.math("GREATER_THAN", offset, WINDOW_HALF))     # The wall around the opening.
            blocked.append(t.math("LESS_THAN", offset, WINDOW_BAR))         # The cross bar through its middle.
        wall = t.math("MAXIMUM", blocked[0], blocked[2])
        bars = t.math("MAXIMUM", blocked[1], blocked[3])
        return t.math("MAXIMUM", wall, bars)
    if name == "BLINDS":
        return t.math("LESS_THAN", t.math("FRACT", t.math("MULTIPLY", v, 14.0)), 0.55)
    if name in {"LEAVES", "BREAKUP"}:
        noise = t.node("ShaderNodeTexNoise", {"Vector": uv, "Scale": 5.0 if name == "LEAVES" else 2.5,
                                              "Detail": 8.0 if name == "LEAVES" else 2.0, "Roughness": 0.6})
        low, high = (0.47, 0.53) if name == "LEAVES" else (0.3, 0.7)
        return t.smooth(t.out(noise, "Fac"), low, high)
    if name == "DAPPLE":   # Light through gaps in a canopy: round openings, the rest blocked.
        cells = t.node("ShaderNodeTexVoronoi", {"Vector": uv, "Scale": 7.0, "Randomness": 0.9}, feature="F1")
        return t.smooth(t.out(cells, "Distance"), 0.18, 0.26)
    raise light_spec.LightError("gobo is one of %s" % ", ".join(GOBOS))


def set_gobo(scene, light_name, gobo, distance=None):
    """Put ``gobo`` in front of the light (NONE takes it away). Returns the card's name or None."""
    from .sky_nodes import _Tree   # The same small node builder as the sky's.
    if gobo not in GOBOS:
        raise light_spec.LightError("gobo is one of %s" % ", ".join(GOBOS))
    light = _light(scene, light_name)
    if light.data.type == "SUN":
        raise light_spec.LightError("a sun lights from infinitely far: a gobo needs a point, spot or area light",
                                    code="UNSUPPORTED")
    _remove_gobo(light)
    if gobo == "NONE":
        return None
    target = light.get("angelo_light_target")
    reach = (light.matrix_world.translation - Vector(target)).length if target else 3.0
    offset = distance if distance is not None else max(GOBO_DISTANCE * reach, 0.05)
    size = _beam_size(light, offset)
    mesh = bpy.data.meshes.new(light.name + GOBO_SUFFIX)
    h = size / 2.0
    mesh.from_pydata([(-h, -h, 0.0), (h, -h, 0.0), (h, h, 0.0), (-h, h, 0.0)], [], [(0, 1, 2, 3)])
    mesh.uv_layers.new(name="UVMap")
    for loop, uv in zip(mesh.uv_layers[0].data, ((0, 0), (1, 0), (1, 1), (0, 1))):
        loop.uv = uv
    card = bpy.data.objects.new(light.name + GOBO_SUFFIX, mesh)
    for collection in light.users_collection:
        collection.objects.link(card)
    card.parent = light
    card.matrix_parent_inverse.identity()
    card.location = (0.0, 0.0, -offset)   # On the light's axis, in front of it (a light shines along its -Z).
    card[GOBO_PROP] = gobo
    for attribute in ("visible_camera", "visible_diffuse", "visible_glossy", "visible_transmission",
                      "visible_volume_scatter"):
        setattr(card, attribute, False)   # It only casts shadows.
    card.hide_select = True
    material = bpy.data.materials.new(card.name)
    material.use_nodes = True
    if hasattr(material, "use_transparent_shadow"):
        material.use_transparent_shadow = True   # EEVEE: the pattern's holes let light through.
    tree = material.node_tree
    tree.nodes.clear()
    t = _Tree(tree)
    uv = t.out(t.node("ShaderNodeTexCoord"), "UV")
    opacity = _pattern(t, uv, gobo)
    shader = t.node("ShaderNodeMixShader", {0: opacity, 1: t.out(t.node("ShaderNodeBsdfTransparent")),
                                            2: t.out(t.node("ShaderNodeBsdfDiffuse",
                                                            {"Color": (0.0, 0.0, 0.0, 1.0)}))})
    t.set(t.node("ShaderNodeOutputMaterial"), "Surface", t.out(shader))
    from . import material_display_sync
    material_display_sync.sync(material, material_display_sync.CREATED)   # Solid view's colour, as every new material.
    mesh.materials.append(material)
    light[GOBO_PROP] = gobo
    return card.name


def set_ies(scene, light_name, profile):
    """Shape the light by ``profile`` (NONE: its own distribution). Returns True when Cycles is needed to see it."""
    if profile not in PROFILES:
        raise light_spec.LightError("profile is one of %s" % ", ".join(PROFILES))
    light = _light(scene, light_name)
    data = light.data
    if data.type not in {"POINT", "SPOT", "AREA"}:
        raise light_spec.LightError("an IES profile shapes a point, spot or area light", code="UNSUPPORTED")
    text_name = "Angelo IES " + light.name
    if profile == "NONE":
        data.use_nodes = False
        light.pop(IES_PROP, None)
        text = bpy.data.texts.get(text_name)
        if text is not None and text.users == 0:
            bpy.data.texts.remove(text)
        return False
    text = bpy.data.texts.get(text_name) or bpy.data.texts.new(text_name)
    text.from_string(ies_text(profile))
    data.use_nodes = True
    tree = data.node_tree
    tree.nodes.clear()
    ies = tree.nodes.new("ShaderNodeTexIES")
    ies.mode, ies.ies = "INTERNAL", text
    emission = tree.nodes.new("ShaderNodeEmission")
    tree.links.new(ies.outputs["Fac"], emission.inputs["Strength"])
    output = tree.nodes.new("ShaderNodeOutputLight")
    tree.links.new(emission.outputs["Emission"], output.inputs["Surface"])
    light[IES_PROP] = profile
    return True
