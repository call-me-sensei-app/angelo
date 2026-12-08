# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Light Place, Light Rig and the light list on a scene (doc/angelo/light_tools.rst).

``place`` moves and aims a light by a point on a surface (``light_spec.place``); ``surface_point`` finds the point of
an object its viewer sees at the object's middle, for a call without one. ``rig`` puts role lights (key, fill, rim,
back, top) around a subject as the camera sees it, one light per role and side (applying a role again moves that
light). ``lights`` lists every light and the World for the light list, and ``adjust`` turns one on or off, solos it,
changes its power in stops or its colour temperature. Solo keeps which lights were on (``SOLO``) and puts them back.
"""

import math

import bpy
from mathutils import Matrix, Vector

from . import light_owner, light_spec
from .ui_text import n_

ROLE = "angelo_light_role"     # Object property on a rig light: "KEY/RIGHT".
TARGET = "angelo_light_target"  # Object property on a placed or rig light: the point it was aimed at.
# Scene property while a light is solo: {"light": the solo light, "lights": [{"object", "hide_render", "hide_viewport"}
# for every light the scene had]}, by pointer (a rename keeps it), each light's two flags kept apart.
SOLO = "angelo_light_solo"
NAMES = {"KEY": "Key Light", "FILL": "Fill Light", "RIM": "Rim Light", "BACK": "Back Light", "TOP": "Top Light"}


class LightError(light_spec.LightError):
    pass


def aim(obj, location, target):
    """Put ``obj`` at ``location`` with its -Z towards ``target`` (and +Y up as far as it can be)."""
    x, y, z = light_spec.aim_basis(tuple(location), tuple(target))
    basis = Matrix((x, y, z)).transposed()
    scale = obj.matrix_world.to_scale()
    obj.matrix_world = Matrix.LocRotScale(Vector(location), basis.to_quaternion(), scale)
    obj[TARGET] = [float(v) for v in target]


def rig_facts(scene):
    """For every light Angelo aimed: ``{"light", "role", "aim_error" (degrees between its -Z and the line to its
    target), "distance", "irradiance" (W/m^2 on its target, on axis)}``; ``role`` is None for a placed light."""
    facts = []
    for obj in scene.objects:
        if obj.type != "LIGHT" or TARGET not in obj:
            continue
        location = obj.matrix_world.translation
        towards = Vector(tuple(obj[TARGET])) - location
        axis = -(obj.matrix_world.to_3x3().normalized() @ Vector((0.0, 0.0, 1.0)))
        error = math.degrees(axis.angle(towards)) if towards.length > 1e-9 else 0.0
        distance = towards.length
        facts.append({"light": obj.name, "role": (obj.get(ROLE) or "/").split("/")[0] or None,
                      "aim_error": round(error, 5), "distance": round(distance, 5),
                      "irradiance": round(light_spec.irradiance_of(obj.data.type, obj.data.energy,
                                                                   max(distance, 1e-6)), 6)})
    return facts


def new_light(scene, light_type="AREA", name="Light", size=None, made=None):
    """A new light of ``light_type`` in ``scene``'s root collection; added to the list ``made`` (a rig's, for its
    rollback) before it is linked. If any step fails (Blender refusing the link in a linked scene, say), whatever it
    made leaves the file and the list again before the failure is raised."""
    data = obj = None
    try:
        data = bpy.data.lights.new(name, light_type)
        if size is not None:
            _set_size(data, size)
        obj = bpy.data.objects.new(name, data)
        if made is not None:
            made.append(obj)
        scene.collection.objects.link(obj)
    except BaseException:
        if obj is not None:
            if made is not None and any(o == obj for o in made):
                made.remove(obj)
            bpy.data.objects.remove(obj)
        if data is not None:
            bpy.data.lights.remove(data)
        raise
    return obj


def _set_size(data, size):
    if data.type == "AREA":
        data.size = size
        data.size_y = size
    elif data.type in {"POINT", "SPOT"}:
        data.shadow_soft_size = size / 2.0
    elif data.type == "SUN":
        data.angle = min(math.pi, max(0.0, size))


def size_of(data):
    if data.type == "AREA":
        return data.size
    if data.type in {"POINT", "SPOT"}:
        return data.shadow_soft_size * 2.0
    return data.angle


def scale_size(data, factor):
    _set_size(data, size_of(data) * factor)


def selectable(obj):
    """Place targets are what the person can pick: never a layer they cannot select (the haze box)."""
    return not obj.hide_select


def ray_hit(scene, depsgraph, origin, direction, skip=()):
    """(object, location, normal) of the first selectable surface on the ray, or None."""
    origin, direction = Vector(origin), Vector(direction).normalized()
    for _ in range(8):
        found, location, normal, _index, obj, _matrix = scene.ray_cast(depsgraph, origin, direction)
        if not found:
            return None
        if selectable(obj) and obj.name not in skip:
            return obj, location, normal
        origin = location + direction * 1e-4
    return None


def surface_point(scene, depsgraph, obj, viewer):
    """The point of ``obj`` the viewer sees towards its bounding-box centre, with its normal."""
    corners = [obj.matrix_world @ Vector(c) for c in obj.bound_box]
    centre = sum(corners, Vector()) / 8.0
    hit = ray_hit(scene, depsgraph, viewer, centre - Vector(viewer))
    if hit is None or hit[0].name != obj.name:
        found, location, normal, _index = obj.evaluated_get(depsgraph).closest_point_on_mesh(
            obj.matrix_world.inverted() @ Vector(viewer))
        if not found:
            raise LightError("%s has no surface to light" % obj.name, code="UNSUPPORTED")
        world = obj.matrix_world
        return world @ location, (world.to_3x3().inverted().transposed() @ normal).normalized()
    return hit[1], hit[2]


def bounds(objects):
    """(centre, radius) of the objects' world bounding boxes."""
    corners = [obj.matrix_world @ Vector(c) for obj in objects for c in obj.bound_box]
    if not corners:
        raise LightError("nothing to light: select the subject or name it", code="VALIDATION")
    low = Vector(tuple(min(c[i] for c in corners) for i in range(3)))
    high = Vector(tuple(max(c[i] for c in corners) for i in range(3)))
    return (low + high) / 2.0, max((high - low).length / 2.0, 1e-3)


def place(light, mode, point, normal, distance, viewer=None, caster=None, keep=True):
    """Move and aim ``light`` (an object) by a surface point; returns the receipt. ``keep``: the power follows the
    squared distance so the light on its target stays the same."""
    if light.type != "LIGHT":
        raise LightError("%s is not a light" % light.name)
    old_target = None
    location, target = light_spec.place(mode, tuple(point), tuple(normal), distance,
                                        tuple(viewer) if viewer is not None else None,
                                        tuple(caster) if caster is not None else None)
    if keep and light.data.type != "SUN":
        old_target = (light.matrix_world.translation - Vector(target)).length
        if old_target > light_spec.MIN_DISTANCE:
            light.data.energy = light_spec.keep_irradiance(light.data.energy, old_target, distance)
    aim(light, location, target)
    return {"light": light.name, "mode": mode, "location": [round(v, 5) for v in location],
            "target": [round(v, 5) for v in target], "distance": round(distance, 5),
            "energy": round(light.data.energy, 4)}


def rig(scene, roles, subjects, camera_position, key_irradiance=light_spec.KEY_IRRADIANCE, light_type="AREA",
        temperature=None):
    """Role lights around ``subjects`` seen from ``camera_position``; ``roles`` is ``[(role, side), ...]``, each
    role and side once (a repeat is the same light). Returns the receipt: one entry per light with its name, role,
    side, energy and irradiance on the subject.

    All or nothing: every light the rig would write or replace is checked first (``light_owner``); new lights are
    made and every role light set while the lights it replaces are still in place, and only then do those leave this
    scene together (put back if Blender refuses one), so a failure while placing never takes a light out of its
    collections (which would remake its place in each view layer). Any failure puts everything back (``_state`` /
    ``_restore``) before it is raised."""
    light_owner.guard(scene)   # An add-on property shadowing a name the rig reads: refused before reading it.
    centre, radius = bounds(subjects)
    specs, tags = [], set()
    for role, side in roles:
        spec = light_spec.rig_light(role, side or light_spec.DEFAULT_SIDE[role], tuple(centre), radius,
                                    tuple(camera_position), key_irradiance, light_type)
        tag = "%s/%s" % (spec["role"], spec["side"])
        if tag in tags:
            continue
        tags.add(tag)
        obj = next((o for o in scene.objects if o.type == "LIGHT" and o.get(ROLE) == tag), None)
        if obj is None:
            light_owner.from_background(scene, tag, ROLE)   # Shown here from the background set: that scene's.
        else:
            light_owner.writable(obj)
            if obj.data.type != light_type:
                light_owner.replaceable(scene, obj)
        specs.append((role, spec, tag, obj))
    olds = [obj for _role, _spec, _tag, obj in specs if obj is not None and obj.data.type != light_type]
    state = _state(scene, [obj for _role, _spec, _tag, obj in specs if obj is not None])
    done, created = [], []   # Kept before anything changes: every link out and light made is in one as it happens.
    try:
        made, replaced = _place(scene, specs, olds, light_type, temperature, created)
        light_owner.take_out(scene, olds, done)   # Last: until here no light has left a collection.
    except BaseException:
        _restore(scene, state, done, created)
        raise
    for old_name, old, new in replaced:
        light_owner.release(scene, old)
        if old_name not in bpy.data.objects:
            new.name = new.data.name = old_name   # The old one has left the file: its name is free.
    return {"subject_centre": [round(v, 4) for v in centre], "subject_radius": round(radius, 4),
            "lights": [{"light": obj.name, "role": role, "side": spec["side"], "type": light_type,
                        "energy": round(spec["energy"], 4), "irradiance": round(spec["irradiance"], 4),
                        "distance": round(spec["distance"], 4)} for role, spec, obj in made]}


def _place(scene, specs, olds, light_type, temperature, created):
    """The rig's changes, the replaced lights still in place: new lights (each added to ``created`` as it is made),
    every role light's power, size, colour, aim and visibility, the Solo record. Returns (made, replaced)."""
    _settle_solo(scene, olds)   # A record whose light left the scene before this rig (never one this rig replaces).
    made, replaced = [], []
    for role, spec, tag, obj in specs:
        if obj is None or obj.data.type != light_type:
            old, obj = obj, new_light(scene, light_type, NAMES[role], made=created)
            if old is not None:   # Same role, another type: replaced in this scene; another scene keeps its own.
                _solo_moves(scene, old, obj)
                replaced.append((old.name, old, obj))
            obj[ROLE] = tag
            obj.visible_camera = False   # A rig's lamps light the shot; they are never in it (reflections keep them).
        obj.data.energy = spec["energy"]
        _set_size(obj.data, spec["size"] if light_type != "SUN" else math.radians(light_spec.ROLES[role][3]))
        if temperature is not None:
            obj.data.use_temperature, obj.data.temperature = True, temperature
        aim(obj, spec["location"], spec["target"])
        obj.hide_render = obj.hide_viewport = False
        _solo_join(scene, obj)   # While another light is solo, a rig light waits off (Unsolo turns it on).
        made.append((role, spec, obj))
    return made, replaced


# Each light type's own settings the rig writes (read only these: another type's names may be an add-on's).
_FIELDS = {"AREA": ("size", "size_y"), "POINT": ("shadow_soft_size",), "SPOT": ("shadow_soft_size",), "SUN": ("angle",)}
_COMMON = ("energy", "use_temperature", "temperature")
_ROTATION = {"QUATERNION": "rotation_quaternion", "AXIS_ANGLE": "rotation_axis_angle"}


def _state(scene, lights):
    """What the rig may change, to put back if it fails part-way: each role light's settings (its type's own), its
    transform channels as set (never the evaluated matrix: a constraint would be baked in), aim target and tag, every
    scene light's visibility flags, the Solo record, and in every view layer of every scene holding one of those
    lights (a light can be in several scenes, one from a linked file too) the active object and each such light's eye
    and selection: a light the rig turns off or puts back loses its selection in each of them."""
    record = scene.get(SOLO)
    flags = [(o, o.hide_render, o.hide_viewport) for o in scene.objects if o.type == "LIGHT"]
    kept = []
    for o in lights:
        rotation = _ROTATION.get(o.rotation_mode, "rotation_euler")
        channels = (o.location[:], o.rotation_mode, rotation, getattr(o, rotation)[:], o.scale[:])
        settings = {key: getattr(o.data, key) for key in _COMMON + _FIELDS.get(o.data.type, ())}
        target = o.get(TARGET)
        kept.append((o, channels, o.visible_camera, o.get(ROLE), None if target is None else list(target), settings))
    watched = list(lights) + [o for o, _render, _viewport in flags if not any(o == light for light in lights)]
    holding = [scene] + [other for other in bpy.data.scenes if other != scene
                         and any(o == light for o in other.objects for light in watched)]
    layers = [(layer, light_owner.editable(held) and layer.objects.active,
               [(o, o.hide_get(view_layer=layer), o.select_get(view_layer=layer)) for o in watched])
              for held in holding for layer in held.view_layers]   # A new Base: eye, selection, active reset.
    return (record.to_dict() if hasattr(record, "to_dict") else record), flags, kept, layers


def _restore(scene, state, done, created):
    """Undo a rig that failed part-way: the lights it made leave the file, the replaced ones go back to their
    collections (at the end of each one's list: Blender cannot put a link back at its place), and every setting
    ``_state`` kept is put back."""
    record, flags, kept, layers = state
    for obj in created:
        data = obj.data
        bpy.data.objects.remove(obj)
        if data is not None and data.users == 0:
            bpy.data.lights.remove(data)
    for obj, collection in reversed(done):
        if not any(o == obj for o in collection.objects):
            collection.objects.link(obj)
    for obj, render, viewport in flags:
        obj.hide_render, obj.hide_viewport = render, viewport
    for obj, (location, mode, rotation, value, scale), camera, role, target, settings in kept:
        obj.location, obj.rotation_mode, obj.scale = location, mode, scale
        setattr(obj, rotation, value)
        obj.visible_camera = camera
        for key, kept_value in ((ROLE, role), (TARGET, target)):
            if kept_value is None:
                obj.pop(key, None)
            else:
                obj[key] = kept_value
        for key, value in settings.items():
            setattr(obj.data, key, value)
    for layer, active, bases in layers:
        layer.objects.active   # noqa: B018  The getter syncs the layer with its collections before it is read.
        for obj, hidden, selected in bases:
            if any(o == obj for o in layer.objects):
                obj.hide_set(hidden, view_layer=layer)
                obj.select_set(selected, view_layer=layer)
        if active is False:   # A linked file's scene: Blender keeps its active object as the file has it.
            continue
        if active is None or any(o == active for o in layer.objects):
            layer.objects.active = active
    if record is None:
        scene.pop(SOLO, None)
    else:
        scene[SOLO] = record


def _settle_solo(scene, replacing=()):
    """A Solo record whose solo light this scene no longer has (moved to another scene, deleted) is left: every light
    the scene still has gets its kept flags back, as Unsolo would, so nothing stays off with no Solo row to leave. A
    light the rig is replacing (``replacing``) is no departure, and its own flags are never touched (another scene
    may keep it)."""
    kept = solo_state(scene)
    light = kept.get("light")
    if not kept or (light is not None and (any(o == light for o in scene.objects)
                                           or any(o == light for o in replacing))):
        return
    for held, render, viewport in kept["lights"]:
        if held is not None and any(o == held for o in scene.objects) and not any(o == held for o in replacing):
            held.hide_render, held.hide_viewport = render, viewport
    del scene[SOLO]


def _solo_join(scene, obj):
    """While another light is solo in ``scene``, ``obj`` waits off, kept in the Solo record as on, so Unsolo turns
    it on; the solo light itself stays on."""
    kept = solo_state(scene)
    if kept.get("light") is None or kept["light"] == obj:
        return
    lights = [(light, render, viewport) for light, render, viewport in kept["lights"] if light != obj]
    lights.append((obj, False, False))
    scene[SOLO] = {"light": kept["light"], "lights": [{"object": light, "hide_render": render,
                                                       "hide_viewport": viewport}
                                                      for light, render, viewport in lights if light is not None]}
    _set_on(obj, False)


def _solo_moves(scene, old, new):
    """The scene's Solo record follows a light replaced by ``new``: the solo light if it was, its kept flags if
    any (the record never holds the old light, which can then leave the file)."""
    value = scene.get(SOLO)
    if not hasattr(value, "get") or isinstance(value, str):
        return
    if value.get("light") == old:
        value["light"] = new
    for entry in value.get("lights", ()):
        if hasattr(entry, "get") and entry.get("object") == old:
            entry["object"] = new


# -- the light list ------------------------------------------------------------------------------------------------
def _on(obj):
    return not (obj.hide_render or obj.hide_viewport)


def _set_on(obj, on):
    obj.hide_render = obj.hide_viewport = not on


def solo_state(scene):
    """``{"light": object, "lights": [(object, hide_render, hide_viewport)]}`` while a light is solo, else {} (a state
    of another shape, an internal build's text, is none)."""
    value = scene.get(SOLO)
    if not hasattr(value, "get") or isinstance(value, str):
        return {}
    lights = [(entry.get("object"), bool(entry.get("hide_render")), bool(entry.get("hide_viewport")))
              for entry in value.get("lights", ()) if hasattr(entry, "get")]
    return {"light": value.get("light"), "lights": lights}


def lights(scene):
    """Rows for the light list: every light object in the scene, then the World."""
    solo = solo_state(scene).get("light")
    rows = []
    for obj in sorted((o for o in scene.objects if o.type == "LIGHT"), key=lambda o: o.name.casefold()):
        data = obj.data
        colour = list(data.color)
        rows.append({"name": obj.name, "type": data.type, "energy": float(data.energy), "on": _on(obj),
                     "solo": solo is not None and obj == solo, "color": colour,
                     "temperature": float(data.temperature) if getattr(data, "use_temperature", False) else None,
                     "role": obj.get(ROLE), "gobo": obj.get("angelo_gobo"), "ies": obj.get("angelo_ies")})
    world = scene.world
    if world is not None:
        background = next((n for n in world.node_tree.nodes if n.type == "BACKGROUND"), None) \
            if world.use_nodes and world.node_tree else None
        rows.append({"name": world.name, "type": "WORLD", "on": True, "solo": False, "color": None,
                     "temperature": None, "role": None, "gobo": None, "ies": None,
                     "energy": float(background.inputs["Strength"].default_value) if background else None})
    return rows


def worlds():
    """Every World in the file, by name: what the Lights card's World row switches between."""
    return sorted((w.name for w in bpy.data.worlds), key=str.casefold)


KEYED_STRENGTH = n_("This World's strength is keyed or driven: change it at its keys")


def _animated(tree, socket):
    """Whether a curve, NLA strip or driver of ``tree`` writes ``socket``'s value, by what its path resolves to (any
    path that resolves is kept, named or indexed: never compared as text; review of 8fbef3be9bb)."""
    from .anim_channels import own_animated_paths
    paths = own_animated_paths(tree)   # Its own slot's curves and drivers, never another ID's (review r6).
    if "*" in paths:
        return True
    value = socket.path_resolve("default_value", False)   # A property wrapper: equal by owner and property.
    for path in paths:
        try:
            if tree.path_resolve(path, False) == value:
                return True
        except (ValueError, IndexError):   # A path that resolves to nothing animates nothing.
            continue
    return False


def _held_light(scene, name):
    """The light ``name`` names in ``scene``, or the object itself when given one (in that scene, by identity)."""
    if isinstance(name, str):
        return scene.objects.get(name)
    return name if name is not None and scene.objects.get(name.name) == name else None


def adjust(scene, name, action, value=None):
    """One change to one light (or the World's strength): ON, OFF, SOLO (again: unsolo), STOPS (value: stops),
    TEMPERATURE (value: Kelvin, 0 turns it off); USE makes the World ``name`` the scene's. Returns the light's row
    (the World's for USE). ``name`` may be the light or World itself (a card holding it by identity), never then
    looked up by name."""
    if action == "USE":
        world = bpy.data.worlds.get(name)
        if world is None:
            raise LightError("no World %r in this file" % name, code="NOT_FOUND")
        scene.world = world
        return next(row for row in lights(scene) if row["type"] == "WORLD")
    if action == "STOPS" and scene.world is not None and (name == scene.world.name or name == scene.world):
        background = next((n for n in scene.world.node_tree.nodes if n.type == "BACKGROUND"), None)
        if background is None or background.inputs["Strength"].is_linked:
            raise LightError("this World's strength is not one value", code="UNSUPPORTED")
        if _animated(scene.world.node_tree, background.inputs["Strength"]):   # A keyed sky (sky_keyed) keys it.
            raise LightError("this World's strength is keyed or driven: change it at its keys", code="UNSUPPORTED",
                             template=KEYED_STRENGTH)
        background.inputs["Strength"].default_value *= 2.0 ** float(value)
        return next(row for row in lights(scene) if row["type"] == "WORLD")
    obj = _held_light(scene, name)
    if obj is None or obj.type != "LIGHT":
        raise LightError("no light %r in this scene" % getattr(name, "name", name), code="NOT_FOUND")
    if action not in {"ON", "OFF", "SOLO", "STOPS", "TEMPERATURE"}:
        raise LightError("action is ON, OFF, SOLO, STOPS, TEMPERATURE or USE")
    if action == "STOPS" and (not isinstance(value, (int, float)) or not -10 <= value <= 10):
        raise LightError("stops is a number from -10 to 10")
    if action == "TEMPERATURE" and value not in (0, None) and not (isinstance(value, (int, float))
                                                                   and 800 <= value <= 20000):
        raise LightError("temperature is 800 to 20000 Kelvin (0: the light's own colour)")
    _settle_solo(scene)   # Only once the change is valid: a refused one changes nothing.
    if action == "ON":
        _set_on(obj, True)
    elif action == "OFF":
        _set_on(obj, False)
    elif action == "SOLO":
        _solo(scene, obj)
    elif action == "STOPS":
        if not isinstance(value, (int, float)) or not -10 <= value <= 10:
            raise LightError("stops is a number from -10 to 10")
        obj.data.energy = light_spec.stops(obj.data.energy, float(value))
    elif action == "TEMPERATURE":
        if value in (0, None):
            obj.data.use_temperature = False
        elif isinstance(value, (int, float)) and 800 <= value <= 20000:
            obj.data.use_temperature, obj.data.temperature = True, float(value)
        else:
            raise LightError("temperature is 800 to 20000 Kelvin (0: the light's own colour)")
    else:
        raise LightError("action is ON, OFF, SOLO, STOPS, TEMPERATURE or USE")
    return next(row for row in lights(scene) if row["name"] == obj.name)


def _solo(scene, obj):
    kept = solo_state(scene)
    others = [o for o in scene.objects if o.type == "LIGHT"]
    if kept.get("light") is not None and kept["light"] == obj:   # Unsolo: every light back as it was.
        saved = [light for light, _render, _viewport in kept["lights"] if light is not None]
        for light, render, viewport in kept["lights"]:
            if light is not None and light in others:   # Only lights this scene still has.
                light.hide_render, light.hide_viewport = render, viewport
        for other in others:
            if other not in saved:   # Added while another was solo: on, as it came.
                _set_on(other, True)
        del scene[SOLO]
        return
    lights = kept.get("lights") or [(o, o.hide_render, o.hide_viewport) for o in others]
    scene[SOLO] = {"light": obj, "lights": [{"object": light, "hide_render": render, "hide_viewport": viewport}
                                            for light, render, viewport in lights if light is not None]}
    for other in others:
        _set_on(other, other == obj)
