# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Sky and Sun applied to a scene and taken off again (doc/angelo/sky_atmosphere.rst).

``apply`` resolves the request (``sky_spec.resolve``), writes the sky into the scene's own ``Angelo Sky`` World (the
person's World is never edited: it is kept and put back by ``clear``), turns on EEVEE's sun extraction with shadows so
EEVEE lights with the same sun Cycles samples from the sky, and with haze builds the haze layer (``sky_nodes``) over
the scene's extent and makes EEVEE's volume range reach it. What it changed is kept on the scene: values as JSON
(``STATE``), and the datablocks as ID pointers (``REFS``), never names. The person's World is held by a pointer, a real
user, so a .blend saved with the sky on (or during the card's preview) keeps it even when the scene was its only user
(review of cbb6b98cdbb, MUST-2: a name kept nothing alive, Blender left the World out of the file, Take Off found
nothing). ``facts`` reads the result back for the agent's checks.

Each made World, haze and moon points to the scene that made it (``OWNER``). A scene rewrites or removes one only when
it owns it and nothing else uses it, by Blender's own user map (``_user_map``: another scene's World, root collection
or World Override, a collection, an instance, a Geometry Nodes Object Info, any ID); otherwise it stops using it and
makes its own. So a linked scene copy, which shares the World and objects and copies the scene's properties, never
rewrites or removes the source's sky, nor the source the copy's (review of cbb6b98cdbb, MUST-3).

What the person does while the sky is on wins (reviews of d8fad66c626 and b84e839c987): any World the scene shows
other than its sky's own (``chosen``: another World, a copy of the sky's, another scene's sky World) is the one Take
Off leaves and a new Apply keeps to put back; a made haze or moon anything but a scene uses (a collection of the
person's, an instance, a node) is theirs, left in place and never removed (``_let_go``). The render camera's own
clip end is kept on the camera itself (``CLIP_BASE``) once a sky stretches it, and each scene's sky records how far
it needs the camera to reach: the camera reaches the farthest any scene still needs, and gets its own value back when
none does (``_settle_clip``), whichever scene goes first.
"""

import json
import math

import bpy
from mathutils import Vector

from . import sky_animate, sky_night, sky_nodes, sky_spec, sky_sun_nodes
from .sky_clip import (CLIP_BASE, CLIP_SET, _reach_haze, _restore_clip,  # noqa: F401  (camera: sky_clip)
                       settle_clips)

STATE = "angelo_sky"                # Scene property: the applied request and the values it replaced, as JSON.
# Scene properties holding ID pointers, each a user of its datablock (leading underscore: out of Custom Properties).
WORLD_REF, PREVIOUS_REF = "_angelo_sky_world", "_angelo_sky_previous_world"   # The sky's World; the person's.
HAZE_REF, MOON_REF, CAMERA_REF = "_angelo_sky_haze", "_angelo_sky_moon", "_angelo_sky_camera"
REFS = (WORLD_REF, PREVIOUS_REF, HAZE_REF, MOON_REF, CAMERA_REF)
from .sky_world_keys import OWNER  # noqa: F401  (On a made World, haze or moon: owning scene ID pointer.)
MOON_LIGHT = "Angelo Moon"          # The moon's light: a Sun light both engines cast, made only when it shines.
CLOUD_MOON = 0.9                    # Full cloud cover takes this share of moonlight from the ground.
MIN_HAZE_RADIUS = 500.0             # Metres: the haze layer reaches at least this far around the scene ...
MAX_HAZE_RADIUS = 100000.0          # ... and at most this far.
HAZE_REACH = 4.0                    # Times the scene's own horizontal extent.
# EEVEE's volume slices crowd towards the camera as this rises. Over a haze layer hundreds of metres deep, EEVEE's
# default (0.8) put ten times Cycles' fog between the camera and a card 2 m away (near/far card 0.20 against 0.020);
# 0.95 brought it to 2.5x on Linux (Mesa) but left 3.9x on Apple's Metal GPU (M5 Max, 2.2.0 gap-sky-220). 0.98 gives
# 1.6x on Metal, the far card and the render time unchanged (64 samples; 0.99 only reaches 1.5x).
HAZE_DISTRIBUTION = 0.98
# A camera ray that its clip end stops inside the haze box loses the haze's glow: under the night sky a camera
# clipping at 1 km drew a black band along the horizon under a mist 2.4 km wide (2.2.0 showcase). So the render
# camera's clip end reaches this much past the box's farthest corner while the sky is on; Take Off puts it back.
CLIP_MARGIN = 1.05


class SkyError(sky_spec.SkyError):
    pass


# Keys only internal builds before 2.2.0's release wrote. Nothing that shipped wrote them (coordinator ruling, review of
# 963b06e355a). A state naming datablocks is ignored, never read as this build's, so no object or World is claimed by a
# name; a state that held its datablocks by pointer and only kept the camera's value on the scene is this build's,
# that one value left out (the camera keeps whatever reach it has).
_INTERNAL_KEYS = ("previous_world", "world", "haze", "moon")
_INTERNAL_DROPPED = ("previous_clip_end",)


def state(scene):
    """The scene's sky state, or {} (none; not a JSON object, a value written by something else; or an internal
    build's, ``_INTERNAL_KEYS``)."""
    try:
        value = json.loads(scene.get(STATE, "{}"))
    except (ValueError, TypeError):
        return {}
    if not isinstance(value, dict) or any(key in value for key in _INTERNAL_KEYS):
        return {}
    return {key: item for key, item in value.items() if key not in _INTERNAL_DROPPED}


def _unit(scene):
    settings = scene.unit_settings
    return settings.scale_length if settings.system != "NONE" and settings.scale_length > 0 else 1.0


def _extent(scene):
    """(lowest z, horizontal half-extent from the origin) over the scene's rendered geometry, in scene units; a made
    haze (``OWNER``) is never the scene's, and an object of the person's is, whatever its name."""
    low, reach = None, 0.0
    for obj in scene.objects:
        if OWNER in obj or obj.type not in {"MESH", "CURVE", "SURFACE", "META", "FONT", "CURVES", "POINTCLOUD",
                                                "VOLUME", "GREASEPENCIL"} or obj.hide_render:
            continue
        for corner in obj.bound_box:
            world = obj.matrix_world @ Vector(corner)
            low = world.z if low is None else min(low, world.z)
            reach = max(reach, abs(world.x), abs(world.y))
    return (0.0 if low is None else low), reach


def ref(holder, key):
    """The datablock an ID-pointer property of ``holder`` points to, or None."""
    value = holder.get(key) if holder is not None else None
    return value if isinstance(value, bpy.types.ID) else None


def _holds(objects, obj):
    """``obj`` itself (that ID, not only its name) is in ``objects``, a collection of objects. A name lookup finds the
    first object of that name, and a linked object of another library may share it: only then is every object
    compared, as Blender's own ``Object.users_scene`` compares them."""
    found = objects.get(obj.name)
    return found == obj or (found is not None and obj in objects[:])


def in_scene(scene, obj):
    """``obj`` itself is among ``scene``'s objects (any of its collections)."""
    return _holds(scene.objects, obj)


def _point(scene, key, datablock):
    if datablock is not None:
        scene[key] = datablock
    elif key in scene:
        del scene[key]


_UI_TYPES = ("Screen", "WindowManager", "WorkSpace")   # Interface references (a pinned editor): never a use.


def _user_map(scene):
    """Who uses each datablock this scene's sky made (its World, haze and moon), from Blender's own user map: a
    scene (through its World, its root collection, a view layer's World Override or an ID property), a collection,
    an object, a node group (a Geometry Nodes Object Info), any ID. One walk per Apply or Take Off."""
    made = [d for d in (ref(scene, WORLD_REF), ref(scene, HAZE_REF), ref(scene, MOON_REF)) if d is not None]
    found = bpy.data.user_map(subset=made) if made else {}
    return {d: {u for u in users if u != d and type(u).__name__ not in _UI_TYPES} for d, users in found.items()}


def _own_uses(scene, datablock):
    """How many users ``scene``'s own sky gives ``datablock``: its World slot or root collection link, and its sky
    pointers. Any more is a use of the scene's own beside the sky's (a view layer's World Override, another ID
    property), which Blender's user map reports as the same scene."""
    count = sum(1 for key in REFS if ref(scene, key) == datablock)
    if isinstance(datablock, bpy.types.World):
        count += scene.world == datablock
    elif _holds(scene.collection.objects, datablock):
        count += 1
    return count + bool(datablock.use_fake_user)


def _exclusive(scene, datablock, users):
    """``scene`` made ``datablock`` (``OWNER``) and nothing else uses it, in another datablock or in the scene beside
    its sky: only then may it rewrite or remove it."""
    return (datablock is not None and ref(datablock, OWNER) == scene and users.get(datablock, set()) <= {scene}
            and datablock.users <= _own_uses(scene, datablock))


def _own(scene, datablock):
    datablock[OWNER] = scene
    return datablock


def _let_go(scene, key, users):
    """Stop using the made object of ``key`` (haze, moon): removed when this scene made it and nothing else uses it;
    left in place when anything other than a scene uses it (a collection of the person's, an instance of one, a node,
    another object): it is the person's now; otherwise only taken out of this scene's root (a linked copy shares it),
    and removed once nothing uses it (a copy's stray duplicate)."""
    obj = ref(scene, key)
    _point(scene, key, None)
    if obj is None:
        return
    others = users.get(obj, set()) - {scene}
    if any(not isinstance(user, bpy.types.Scene) for user in others):
        return   # A collection of the person's, an instance, a node, another object: theirs now.
    if not (ref(obj, OWNER) == scene and not others and obj.users <= _own_uses(scene, obj)):
        # Another scene (a linked copy's root), or this scene beside its sky (another ID property), uses it.
        if _holds(scene.collection.objects, obj):
            scene.collection.objects.unlink(obj)
        if obj.users > 0:
            return
    data, materials = obj.data, [slot.material for slot in obj.material_slots if slot.material]
    bpy.data.objects.remove(obj)
    if data is not None and data.users == 0:
        bpy.data.meshes.remove(data) if isinstance(data, bpy.types.Mesh) else bpy.data.lights.remove(data)
    for material in materials:
        if material.users == 0:
            bpy.data.materials.remove(material)


def _moon_energy(sky):
    moon = sky.get("moon")
    return moon["irradiance"] * (1.0 - CLOUD_MOON * sky["clouds"]) if moon else 0.0


def _moon_light(scene, sky):
    """The moon's Sun light for ``sky``, or None when the moon does not light the scene (day, below the horizon)."""
    moon = sky.get("moon")
    energy = _moon_energy(sky)
    if energy <= 0.0:
        return None
    from . import light_system
    obj = _own(scene, light_system.new_light(scene, "SUN", MOON_LIGHT))
    obj.data.energy, obj.data.angle = energy, math.radians(sky_night.MOON_ANGLE)
    obj.data.use_temperature, obj.data.temperature = True, sky_night.MOON_TEMPERATURE
    light_system.aim(obj, tuple(10.0 * v for v in moon["direction"]), (0.0, 0.0, 0.0))
    return obj


def _animate(world, moon_obj, samples):
    """Key the sky at each sample's frame (sky_animate): the sun on every Sky Texture, the sun's and the moon's
    directions, the night's depth and the moon light's power and direction; linear between keys."""
    from . import light_system, sky_world_keys
    tree = world.node_tree
    sky_world_keys.own_tree_action(world)   # The tree keyed in an Action of its own, never a slot of the World's.
    preferences = bpy.context.preferences.edit
    kept_interpolation = preferences.keyframe_new_interpolation_type
    preferences.keyframe_new_interpolation_type = "LINEAR"
    try:
        rotations = sky_animate.unwrap([sky["rotation"] for _frame, sky in samples])
        previous = None
        for (frame, sky), rotation in zip(samples, rotations):
            # Every Sky Texture and the sun's direction from the same two angles (sky_sun_nodes.key_sun).
            sky_sun_nodes.key_sun(tree, math.radians(sky["apparent_elevation"]), rotation, frame)
            node = tree.nodes.get(sky_nodes.MOON_DIRECTION)
            vector = (sky.get("moon") or {}).get("direction")
            if node is not None and vector is not None:
                for socket, value in zip(node.inputs, vector):
                    socket.default_value = value
                    socket.keyframe_insert("default_value", frame=frame)
            night = tree.nodes.get(sky_nodes.NIGHT_NODE)
            if night is not None:
                night.inputs["Night"].default_value = sky_nodes.night_input(sky)
                night.inputs["Night"].keyframe_insert("default_value", frame=frame)
            if moon_obj is not None and sky.get("moon"):
                moon_obj.data.energy = _moon_energy(sky)
                moon_obj.data.keyframe_insert("energy", frame=frame)
                light_system.aim(moon_obj, tuple(10.0 * v for v in sky["moon"]["direction"]), (0.0, 0.0, 0.0))
                moon_obj.rotation_mode = "QUATERNION"
                quaternion = moon_obj.matrix_world.to_quaternion()
                if previous is not None and previous.dot(quaternion) < 0.0:
                    quaternion.negate()   # The same turn, on the near side: keys never spin the long way.
                moon_obj.rotation_quaternion = previous = quaternion
                moon_obj.keyframe_insert("rotation_quaternion", frame=frame)
    finally:
        preferences.keyframe_new_interpolation_type = kept_interpolation


def _drop_world(world):
    """Remove a sky World nothing uses any more, and then its node groups nothing else uses. A World carrying
    animation a person made (``sky_world_keys.deletable``) is never removed: it keeps a fake user, so it stays in the
    file under its name (r11: a key on a preview World's Mist Depth went with it)."""
    from . import sky_world_keys
    if world is not None and world.users == 0 and not sky_world_keys.deletable(world):
        world.use_fake_user = True
        print("Angelo: Sky and Sun kept the World %r: it holds animation of the person's" % world.name)
        return
    if world is not None and world.users == 0:
        released = sky_nodes.release(world)[1]
        bpy.data.worlds.remove(world)
        sky_nodes.settle_released(released)


def _world(scene, users):
    """This scene's own sky World: the one it made, when no other scene uses it, else a new one. A World it stops
    using is removed once nothing uses it."""
    world = ref(scene, WORLD_REF)
    if _exclusive(scene, world, users):
        return world
    _point(scene, WORLD_REF, None)
    _drop_world(world)
    world = _own(scene, bpy.data.worlds.new(sky_nodes.WORLD_NAME))
    _point(scene, WORLD_REF, world)
    return world


def chosen(scene):
    """The scene, its sky on, shows a World (or none) other than its sky's own: the person's pick (another World,
    a copy of the sky's, another scene's sky World), which Take Off leaves and a new Apply keeps to put back."""
    return bool(state(scene)) and scene.world != ref(scene, WORLD_REF)


def refusal(scene, removing=False):
    """Why putting ``scene`` back from a preview would refuse (a person's animation on the sky's World that Apply or
    removing it whole would change or lose); None when it can."""
    from . import sky_world_keys
    made = ref(scene, WORLD_REF)
    try:
        sky_world_keys.guard(made, SkyError)
        if removing and not sky_world_keys.deletable(made):
            raise SkyError(sky_world_keys.KEEPS)
    except SkyError as error:
        return str(error)
    return None


def _stored(request, sky):
    """The request as kept: with the date it resolved to when it names none, so a later day restores the same sky."""
    if "date" in request or "sun" in request or not sky.get("date"):
        return request
    return dict(request, date=sky["date"])


def begin(scene, keyed=False):
    """The first steps of every Apply, still or keyed (``sky_keyed.apply`` takes them here, so the two never drift):
    the scene's state (what to put back on the first, the person's pick since), Blender's user map, the World shown
    and the one this scene's sky made before, and the World to build (its own, or a new one), its node tree's earlier
    animation, its own keyed World channels and its wind drift cleared (``sky_world_keys``: only what the sky keyed,
    refused before anything changes when the World holds a person's animation it would have to change).
    Returns ``(kept, users, shown, made_before, world)``."""
    from . import sky_world_keys
    users = _user_map(scene)
    made = ref(scene, WORLD_REF)   # The World this Apply rebuilds: its own while nothing else uses it, else a new one.
    sky_world_keys.guard(made if _exclusive(scene, made, users) else None, SkyError, keyed)   # Before any change.
    scene.view_layers[0].update()   # World matrices of objects a script just made, for the scene's extent.
    kept = state(scene)
    if not kept:   # First application: what to put back.
        _point(scene, PREVIOUS_REF, scene.world)
        kept = {"previous_volumetric_end": scene.eevee.volumetric_end,
                "previous_volumetric_distribution": scene.eevee.volumetric_sample_distribution}
    elif chosen(scene):   # A World the person picked while the sky was on: what Take Off now puts back.
        _point(scene, PREVIOUS_REF, scene.world)
    shown, made_before = scene.world, ref(scene, WORLD_REF)
    world = _world(scene, users)
    sky_world_keys.drop_tree_action(world)   # An earlier day's keys: the tree's own Action, never the World's.
    sky_world_keys.drop_world_keys(world, keyed)   # A keyed sky's own World curves, never anything else on it,
    world.pop(sky_nodes.WIND_DRIFT_PROP, None)   # and its wind's drift.
    return kept, users, shown, made_before, world


def show(scene, world, shown, made_before, users, kept):
    """The built ``world`` on ``scene`` (EEVEE's extracted sun casting shadows), the sky World it showed before dropped
    once unused, and the made haze and moon let go (``_let_go``) with the camera's clip settled: the steps every
    Apply takes after building its World."""
    world.use_sun_shadow = True             # EEVEE: the extracted sun casts shadows like Cycles' sky sun.
    scene.world = world
    if shown is not None and shown != world and shown == made_before:
        _drop_world(shown)   # The sky World it showed (a linked copy's shared one, its maker gone or not), now unused.
    _let_go(scene, HAZE_REF, users)
    _restore_clip(scene, kept)
    _let_go(scene, MOON_REF, users)


def apply(scene, request, today=None):
    """Put the sky on ``scene``; returns the receipt (``facts`` plus how the time was found). SkyError on a refused
    request, before anything changes."""
    if "key" in request or "keys" in request:   # A keyed sky: every parameter animated (sky_keys).
        from . import sky_keyed
        return sky_keyed.apply(scene, request, today=today)
    samples = sky_animate.samples(request, today=today) if "animate" in request else None
    sky = samples[0][1] if samples else sky_spec.resolve(request, today=today)
    kept, users, shown, made_before, world = begin(scene)
    night_layer = any(s["night"] > 0 and s.get("moon") for _f, s in samples) if samples else None
    sky_nodes.build_world(world, sky, night_layer, scene=scene)
    world.sun_angle = math.radians(sky["star"]["angle"])   # The disc's angular diameter, as the Sky Texture draws it.
    show(scene, world, shown, made_before, users, kept)
    peak = max((s for _f, s in samples), key=_moon_energy) if samples else sky
    moon = _moon_light(scene, peak)
    if samples:
        _animate(world, moon, samples)
        scene.frame_set(scene.frame_current)   # The keyed values at the current frame, as a render sees them.
    from . import sky_world_keys
    sky_world_keys.record(world)   # What its animation is (still: the tree's own), checked by the next Apply.
    _point(scene, MOON_REF, moon)
    unit = _unit(scene)
    if sky["haze"] is not None:
        ground, reach = _extent(scene)
        radius = min(max(reach * HAZE_REACH, MIN_HAZE_RADIUS / unit), MAX_HAZE_RADIUS / unit)
        haze = _own(scene, sky_nodes.build_haze(scene, sky["haze"], ground, radius, unit))
        _point(scene, HAZE_REF, haze)
        _reach_haze(scene, haze, kept)
        camera_end = scene.camera.data.clip_end if scene.camera is not None and scene.camera.type == "CAMERA" else 0
        scene.eevee.volumetric_end = max(kept["previous_volumetric_end"],
                                         min(radius * 2.0, camera_end or radius * 2.0))
        scene.eevee.volumetric_sample_distribution = max(kept.get("previous_volumetric_distribution", 0.8),
                                                         HAZE_DISTRIBUTION)
    else:
        scene.eevee.volumetric_end = kept["previous_volumetric_end"]
        scene.eevee.volumetric_sample_distribution = kept.get("previous_volumetric_distribution",
                                                              scene.eevee.volumetric_sample_distribution)
    kept["request"] = _stored(request, sky)
    scene[STATE] = json.dumps(kept, sort_keys=True)
    receipt = facts(scene)
    receipt.update({key: sky[key] for key in ("place", "date", "local_date", "time", "moment", "utc_offset",
                                                "offset_from") if key in sky})
    receipt.update(elevation=round(sky["elevation"], 3), azimuth=round(sky["azimuth"], 3))
    receipt["shown"] = sky_spec.shown(sky, samples[0][0] if samples else None)   # One sky's values together.
    if samples:
        receipt["animate"] = {"frames": [samples[0][0], samples[-1][0]], "keys": len(samples),
                              "from": samples[0][1]["time"], "to": samples[-1][1]["time"]}
    if sky.get("offset_from") == "standard_time":
        receipt["note"] = "no time-zone database here: the zone's standard time was used, daylight saving left out"
    return receipt


def clear(scene):
    """Take the sky off: the person's World, EEVEE's volume range and camera clip end back, the haze layer gone.
    Returns facts."""
    kept = state(scene)
    if not kept:
        return facts(scene)
    users = _user_map(scene)
    previous = ref(scene, PREVIOUS_REF)
    world = ref(scene, WORLD_REF)
    if not chosen(scene):   # A World the person picked while the sky was on stays.
        scene.world = previous
    _point(scene, PREVIOUS_REF, None)
    _point(scene, WORLD_REF, None)
    _drop_world(world)   # Nothing else uses it: a linked copy's shared World, or another's World Override, stays.
    _let_go(scene, HAZE_REF, users)
    _restore_clip(scene, kept)
    _let_go(scene, MOON_REF, users)
    if "previous_volumetric_end" in kept:
        scene.eevee.volumetric_end = kept["previous_volumetric_end"]
    if "previous_volumetric_distribution" in kept:
        scene.eevee.volumetric_sample_distribution = kept["previous_volumetric_distribution"]
    del scene[STATE]
    return facts(scene)


def facts(scene):
    """What the scene's sky is now, read back from its data: ``{"applied", "world", "sun_elevation" (degrees,
    apparent), "sun_rotation", "sun_up", "clouds", "haze", "eevee_sun_shadow"}``. ``haze`` is None only without a haze
    object; otherwise ``{"object", "visibility_km", "eevee_volumetric_end"}``, ``visibility_km`` None exactly when the
    engine renders no haze at this frame (its chosen output scatters nothing, or a keyed sky's clear key)."""
    kept = state(scene)
    world = scene.world
    result = {"applied": bool(kept) and world is not None and world == ref(scene, WORLD_REF),
              "world": world.name if world else None, "clouds": 0.0, "haze": None}
    tree = world.node_tree if world is not None and world.use_nodes else None
    sky = tree.nodes.get(sky_nodes.SKY_NODE) if tree is not None else None
    if sky is not None and sky.type == "TEX_SKY":
        result.update(sky_type=sky.sky_type, sun_elevation=round(math.degrees(sky.sun_elevation), 3),
                      sun_rotation=round(sky.sun_rotation, 5), sun_up=sky.sun_elevation > 0.0,
                      sun_disc=bool(sky.sun_disc), eevee_sun_shadow=bool(world.use_sun_shadow))
        clouds = tree.nodes.get(sky_nodes.CLOUD_NODE)
        if clouds is not None:
            result["clouds"] = round(float(clouds.inputs["Cover"].default_value), 4)
    moon = ref(scene, MOON_REF)
    result["moon_light"] = {"object": moon.name, "irradiance": round(moon.data.energy, 5)} \
        if moon is not None and in_scene(scene, moon) else None
    night = tree.nodes.get(sky_nodes.NIGHT_NODE) if tree is not None else None
    result["night"] = round(float(night.inputs["Night"].default_value), 4) if night is not None else 0.0
    animation = tree.animation_data if tree is not None else None
    result["animated"] = bool(animation and animation.action)
    haze, node = haze_scatter(scene)   # Once per call: the frame's facts and every key's read this scatter.
    from . import sky_keyed
    result.update(sky_keyed.facts(scene, tree, node))
    if haze is not None:
        density = float(node.inputs["Density"].default_value) / _unit(scene) if node else 0.0
        result["haze"] = {"object": haze.name, "visibility_km": round(sky_spec.KOSCHMIEDER / density / 1000.0, 4)
                          if density > 0.0 else None, "eevee_volumetric_end": round(scene.eevee.volumetric_end, 3)}
    return result


def haze_scatter(scene):
    """``(haze object, the Volume Scatter the scene's engine renders it with)``: ``(None, None)`` when the scene holds
    no haze (its reference gone, or the object no longer in the scene); the scatter None when nothing renders (no
    material or node tree, or an output that scatters nothing). The one lookup the frame's facts and each key's read."""
    haze = ref(scene, HAZE_REF)
    if haze is None or not in_scene(scene, haze):   # That object: a linked one may share its name.
        return None, None
    material = haze.active_material   # A person may have removed it: nothing renders then.
    tree = material.node_tree if material is not None else None
    return haze, _rendered_scatter(tree, scene.render.engine) if tree is not None else None


def _live_volume(output):
    """The node feeding ``output``'s Volume through a link the renderers follow (valid, not muted), or None."""
    links = [link for link in output.inputs["Volume"].links if link.is_valid and not link.is_muted]
    return links[0].from_node if links else None


def _rendered_scatter(tree, engine):
    """The Volume Scatter the scene's engine renders the haze with, chosen as Blender chooses (node_shader_tree.cc,
    ``ntreeShaderOutputNode``): an output for that engine beats one for all, and between two of the same kind the
    active one wins; an output whose Volume is unlinked renders no haze (None). The haze has one output per engine
    (sky_nodes.build_haze), and a person may have edited either."""
    target = "EEVEE" if engine.startswith("BLENDER_EEVEE") else "CYCLES" if engine == "CYCLES" else None
    chosen = None
    for node in tree.nodes:
        if node.type != "OUTPUT_MATERIAL" or node.target not in {"ALL", target}:
            continue
        if chosen is None or (node.target == target and chosen.target == "ALL") or (
                node.target == chosen.target and node.is_active_output and not chosen.is_active_output):
            chosen = node
    node = _live_volume(chosen) if chosen is not None else None   # A muted or invalid link feeds nothing.
    return node if node is not None and node.type == "VOLUME_SCATTER" else None
