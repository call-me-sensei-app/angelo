# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A keyed Sky and Sun put on a scene (doc/angelo/sky_atmosphere.rst, "Keys"): ``sky_keys``' model keyed into the
scene's own World, haze and moon with ``sky_system``'s ownership, so a linked copy that keys never rewrites the
source's. Every key is linear."""

import json
import math

import bpy

from . import sky_animate, sky_keys, sky_nodes, sky_spec, sky_star, sky_sun_nodes, sky_system, sky_world_keys
from .sky_keys import expand, merge, samples


class _Keys:
    """Keys gathered per property and written once each: the first through ``keyframe_insert`` (Blender makes the
    Action, its slot and the F-Curve), the rest in bulk (``keyframe_points.add`` and ``foreach_set``), all linear. A
    hundred thousand keys one call each took 39 s; in bulk they take a fraction of a second (doc "Keys")."""

    def __init__(self):
        self.rows = {}

    def add(self, struct, prop, frame, value, index=-1):
        if index == -1 and hasattr(value, "__len__"):   # A vector or a quaternion: each component its curve.
            for component, part in enumerate(value):
                self.add(struct, prop, frame, part, component)
            return
        row = self.rows.setdefault((struct.id_data.session_uid, struct.path_from_id(prop), index),
                                   (struct, prop, index, {}))
        row[3][float(frame)] = float(value)

    def write(self):
        for struct, prop, index, points in self.rows.values():
            frames = sorted(points)
            _set(struct, prop, index, points[frames[0]])
            # In the sky's own channel group: on the World, the curves a later Apply removes (sky_world_keys).
            struct.keyframe_insert(prop, frame=frames[0], index=index, group=sky_world_keys.GROUP)
            curve = _curve(struct.id_data, struct.path_from_id(prop), max(index, 0))
            if curve is None:
                continue
            _bulk(curve, frames[1:], points)
            for point in curve.keyframe_points:
                point.interpolation = "LINEAR"
            curve.update()


def _bulk(curve, frames, points):
    """``frames`` keyed on ``curve`` at ``points[frame]`` in one call, whatever the curve held: a key it had at one of
    those frames is replaced, never doubled, and only the added keys' coordinates are written (a curve that already
    had keys took coordinates sized for a fresh one: "internal error setting the array", r8 of 27860b63ab8)."""
    keys = curve.keyframe_points
    wanted = set(frames)
    for i in reversed(range(len(keys))):
        if keys[i].co[0] in wanted:
            keys.remove(keys[i])
    if not frames:
        return
    before = len(keys)
    keys.add(len(frames))
    co = [0.0] * (2 * len(keys))
    keys.foreach_get("co", co)
    co[2 * before:] = [c for f in frames for c in (f, points[f])]
    keys.foreach_set("co", co)


def _set(target, path, index, value):
    if index >= 0:
        getattr(target, path)[index] = value
    else:
        setattr(target, path, value)


def apply(scene, request, today=None):
    """Put the keyed sky ``request`` (``keys``, or ``key`` added to the scene's) on ``scene``; returns the receipt.
    SkyError on a refused request, before anything changes."""
    focus = request.get("key")   # The key this call adds: the receipt describes it.
    if "key" in request:
        request = merge(sky_system.state(scene).get("request"), request)
    keyed = []
    for frame, key_request in expand(request):
        sky = sky_spec.resolve(key_request, today=today)
        keyed.append((frame, sky, sky_system._stored(key_request, sky)))
    stored = dict(request, keys=[dict(r, frame=f) for f, _s, r in keyed])
    skies = [sky for _f, sky, _r in keyed]
    notes = []
    every = samples(keyed, notes)
    kept, users, shown, made_before, world = sky_system.begin(scene, keyed=True)   # Every Apply's first steps.
    night_layer = any(s["night"] > 0 and s.get("moon") for _f, s, _k in every)
    layers = {"clouds": any(s["clouds"] > 0 for s in skies)}
    first = skies[0]
    if night_layer and not first.get("moon"):   # The night layer is built from a sample that has the moon.
        first = dict(first, moon=next(s for _f, s, _k in every if s.get("moon"))["moon"])
    sky_nodes.build_world(world, first, night_layer, layers, scene=scene)
    sky_system.show(scene, world, shown, made_before, users, kept)
    moon = sky_system._moon_light(scene, max((s for _f, s, _k in every), key=sky_system._moon_energy))
    sky_system._point(scene, sky_system.MOON_REF, moon)
    unit = sky_system._unit(scene)
    haze = None
    if any(s["haze"] is not None for s in skies):
        tallest = max((s["haze"] for s in skies if s["haze"] is not None), key=lambda h: h["height"])
        ground, reach = sky_system._extent(scene)
        radius = min(max(reach * sky_system.HAZE_REACH, sky_system.MIN_HAZE_RADIUS / unit),
                     sky_system.MAX_HAZE_RADIUS / unit)
        haze = sky_system._own(scene, sky_nodes.build_haze(scene, tallest, ground, radius, unit))
        haze["_angelo_sky_haze_top"] = tallest["height"]
        sky_system._point(scene, sky_system.HAZE_REF, haze)
        sky_system._reach_haze(scene, haze, kept)
        scene.eevee.volumetric_end = max(kept["previous_volumetric_end"], _volume_reach(scene, haze, radius))
        scene.eevee.volumetric_sample_distribution = max(kept.get("previous_volumetric_distribution", 0.8),
                                                         sky_system.HAZE_DISTRIBUTION)
    else:
        scene.eevee.volumetric_end = kept["previous_volumetric_end"]
        scene.eevee.volumetric_sample_distribution = kept.get("previous_volumetric_distribution",
                                                              scene.eevee.volumetric_sample_distribution)
    _key_all(scene, world, haze, moon, keyed, every, unit)
    sky_world_keys.record(world)   # What it keyed, checked by the next Apply (sky_world_keys.guard).
    scene.frame_set(scene.frame_current)   # The keyed values at the current frame, as a render sees them.
    kept["request"] = stored
    kept.pop("unshown", None)
    if notes:   # Kept with the timeline: facts, the wrapped receipt, the card and the operator say so.
        kept["unshown"] = [list(note) for note in notes]
    scene[sky_system.STATE] = json.dumps(kept, sort_keys=True)
    receipt = sky_system.facts(scene)
    # ``shown``: the key this call added, else the one the current frame shows (the last at or before it, else the
    # first), every value from that key; the rest of the receipt is what the scene shows at its current frame.
    at = focus if focus is not None else scene.frame_current
    frame, key = ([(f, s) for f, s, _r in keyed if f <= at] or [(keyed[0][0], keyed[0][1])])[-1]
    receipt["shown"] = sky_spec.shown(key, frame)
    if notes:
        receipt["unshown"] = [list(note) for note in notes]
    receipt["keys"] = [{"frame": f, "time": s.get("time"), "date": s.get("date"), "local_date": s.get("local_date"),
                        "place": s.get("place"),
                        "elevation": round(s["elevation"], 3), "azimuth": round(s["azimuth"], 3)}
                       for f, s, _r in keyed]
    return receipt


def _key_all(scene, world, haze, moon, keyed, every, unit):
    from . import light_system
    keys = _Keys()
    tree = world.node_tree
    sky_world_keys.own_tree_action(world)   # The tree keyed in an Action of its own, never a slot of the World's.
    nodes = tree.nodes
    preferences = bpy.context.preferences.edit
    kept_interpolation = preferences.keyframe_new_interpolation_type
    preferences.keyframe_new_interpolation_type = "LINEAR"
    try:
        rotations = sky_animate.unwrap([sky["rotation"] for _f, sky, _k in every])
        previous = None
        for (frame, sky, is_key), rotation in sorted(zip(every, rotations), key=lambda item: item[0][0]):
            # The sun (its two angles: the disc and the direction agree) and what follows it, at every sample.
            sky_sun_nodes.key_sun(tree, math.radians(sky["apparent_elevation"]), rotation, frame, keys.add)
            node = nodes.get(sky_nodes.MOON_DIRECTION)
            vector = (sky.get("moon") or {}).get("direction")
            if node is not None and vector is not None:
                for socket, value in zip(node.inputs, vector):
                    keys.add(socket, "default_value", frame, value)
            night = nodes.get(sky_nodes.NIGHT_NODE)
            if night is not None:
                keys.add(night.inputs["Night"], "default_value", frame, sky_nodes.night_input(sky))
                # No moon at a sample (a directly stated sun): its disc is off there, never at a stale direction.
                keys.add(night.inputs["Moon"], "default_value", frame,
                     sky_nodes.MOON_RADIANCE * 2.0 ** sky["moonlight"] if sky.get("moon") else 0.0)
            if moon is not None:
                keys.add(moon.data, "energy", frame, sky_system._moon_energy(sky))
                if sky.get("moon"):
                    light_system.aim(moon, tuple(10.0 * v for v in sky["moon"]["direction"]), (0.0, 0.0, 0.0))
                    moon.rotation_mode = "QUATERNION"
                    quaternion = moon.matrix_world.to_quaternion()
                    if previous is not None and previous.dot(quaternion) < 0.0:
                        quaternion.negate()   # The same turn, on the near side: keys never spin the long way.
                    previous = quaternion
                    keys.add(moon, "rotation_quaternion", frame, tuple(quaternion))
        # Everything else, at the keys.
        heights = sky_keys.haze_heights([sky for _f, sky, _r in keyed]) if haze is not None else None
        for index, (frame, sky, _request) in enumerate(keyed):
            star = sky["star"]
            for name in sky_nodes.SKY_NODES:
                node = nodes.get(name)
                if node is not None:
                    keys.add(node, "sun_size", frame, math.radians(star["angle"]))
                    keys.add(node, "sun_temperature", frame, star["temperature"])
                    keys.add(node, "limb_darkening", frame, star["limb_darkening"])
                    keys.add(node, "aerosol_density", frame, sky["aerosols"])
            keys.add(nodes[sky_nodes.SKY_NODE], "sun_intensity", frame, star["disc_intensity"])
            keys.add(world, "sun_angle", frame, math.radians(star["angle"]))
            keys.add(nodes[sky_nodes.DAYLIGHT_NODE].inputs["Strength"], "default_value", frame,
                     sky_nodes.daylight_strength(sky))
            clouds = nodes.get(sky_nodes.CLOUD_NODE)
            if clouds is not None:
                for socket, value in (("Cover", sky["clouds"]), ("Altitude", sky["cloud_altitude"]),
                                      ("Scale", sky["cloud_scale"])):
                    keys.add(clouds.inputs[socket], "default_value", frame, value)
            if haze is not None:
                density = sky["haze"]["density"] * unit if sky["haze"] is not None else 0.0
                anisotropy = (sky_nodes.FOG_ANISOTROPY if sky["haze"] is not None and sky["haze"]["visibility"] < 1.0
                              else sky_nodes.HAZE_ANISOTROPY)
                # Every engine's own scatter (sky_nodes.build_haze: one output for all, EEVEE's own isotropic).
                for scatter, isotropic in _scatters(haze.active_material.node_tree):
                    keys.add(scatter.inputs["Density"], "default_value", frame, density)
                    if not isotropic:
                        keys.add(scatter.inputs["Anisotropy"], "default_value", frame, anisotropy)
                sink = sky_nodes.HAZE_SINK
                top = haze["_angelo_sky_haze_top"]
                keys.add(haze, "scale", frame, (heights[index] + sink) / (top + sink), index=2)
        keys.write()
        clouds = nodes.get(sky_nodes.CLOUD_NODE)
        if clouds is not None:
            _key_wind(scene, world, clouds, keyed)
    finally:
        preferences.keyframe_new_interpolation_type = kept_interpolation


def _curve(holder, path, index=0):
    from .anim_channels import channelbag
    bag = channelbag(holder)
    return bag.fcurves.find(path, index=index) if bag is not None else None


def _key_wind(scene, world, clouds, keyed):
    """The deck's drift: the wind's exact integral over frames (``sky_keys.wind_keys`` at one frame a second, metre-
    frames) as Bezier keys at the keys on the World's ``WIND_DRIFT_PROP``, extended linearly at the end winds; the
    deck's Offset.x is driven by it times ``fps_base / fps`` (a simple expression: no Python). The driver reads the
    World, never the node tree it drives (that would be a dependency cycle). So the drift is in the scene's frame rate
    whenever it plays, as a still sky's is, and a rebuild (Cancel, a recovered preview) at any rate draws the same.
    No wind at any key: no drift, no keys."""
    offset = clouds.inputs["Offset"]
    offset.driver_remove("default_value", 0)
    if not any(sky["wind"] for _f, sky, _r in keyed):
        return
    rows = sky_keys.wind_keys(keyed, 1.0)
    path = '["%s"]' % sky_nodes.WIND_DRIFT_PROP
    for frame, value, _slope in rows:
        world[sky_nodes.WIND_DRIFT_PROP] = value
        world.keyframe_insert(path, frame=frame, group=sky_world_keys.GROUP)
    curve = _curve(world, path)
    points = sorted(curve.keyframe_points, key=lambda p: p.co[0])
    for index, (point, (frame, value, slope)) in enumerate(zip(points, rows)):
        point.interpolation = "BEZIER"
        point.handle_left_type = point.handle_right_type = "FREE"
        left = (frame - rows[index - 1][0]) / 3.0 if index else 1.0
        right = (rows[index + 1][0] - frame) / 3.0 if index + 1 < len(rows) else 1.0
        point.handle_left = (frame - left, value - left * slope)
        point.handle_right = (frame + right, value + right * slope)
    curve.extrapolation = "LINEAR"
    driver = offset.driver_add("default_value", 0).driver
    driver.type = "SCRIPTED"
    sky_sun_nodes.frame_rate_variables(driver, scene)
    var = driver.variables.new()
    var.name, var.type = "drift", "SINGLE_PROP"
    var.targets[0].id_type, var.targets[0].id = "WORLD", world
    var.targets[0].data_path = path
    driver.expression = "drift * fps_base / fps"


def _volume_reach(scene, haze, radius):
    """EEVEE's volume range for the haze box: to its farthest corner from the render camera (and no farther than the
    camera sees), or the box's width without a camera."""
    camera = scene.camera
    if camera is None or camera.type != "CAMERA":   # Any view inside the box: its diagonal.
        top = max(vertex.co.z for vertex in haze.data.vertices)
        return math.sqrt(2.0 * (radius * 2.0) ** 2 + top ** 2)
    eye, origin = camera.matrix_world.translation, haze.location.copy()   # Made by data: unrotated, unscaled.
    far = max((origin + vertex.co - eye).length for vertex in haze.data.vertices)
    return min(far, camera.data.clip_end)


def _at(holder, path, frame, default=None):
    """The value ``holder``'s animation gives ``path`` at ``frame``, or ``default`` when it is not animated."""
    curve = _curve(holder, path) if holder is not None else None
    return default if curve is None else curve.evaluate(frame)


def _star_at(tree, frame):
    sky = tree.nodes.get(sky_nodes.SKY_NODE)
    if sky is None or sky.type != "TEX_SKY":
        return sky_star.SUN_TEMPERATURE
    return _at(tree, 'nodes["%s"].sun_temperature' % sky_nodes.SKY_NODE, frame, float(sky.sun_temperature))


def _scatters(tree):
    """``(scatter, isotropic)`` for each Volume Scatter a material output renders, once each: EEVEE's own output's
    stays isotropic (sky_nodes.build_haze)."""
    found = {}
    for node in tree.nodes:
        source = sky_system._live_volume(node) if node.type == "OUTPUT_MATERIAL" else None
        if source is not None:
            if source.type == "VOLUME_SCATTER":
                found[source.name] = (source, found.get(source.name, (None, True))[1] and node.target == "EEVEE")
    return list(found.values())


def _haze_at(scene, scatter, frame):
    """The haze's visibility (km) at ``frame`` from ``scatter``, the one the scene's engine renders
    (``sky_system.haze_scatter``, resolved once per facts call), or None where it is clear or nothing renders."""
    if scatter is None:
        return None
    density = scatter.inputs["Density"]   # Blender's own path to it: a node name is escaped there.
    density = _at(scatter.id_data, density.path_from_id("default_value"), frame,
                  float(density.default_value)) / sky_system._unit(scene)
    return round(sky_spec.KOSCHMIEDER / density / 1000.0, 4) if density > 0 else None


def facts(scene, tree, scatter):
    """What a keyed or starred sky adds to ``sky_system.facts`` (``scatter``: the haze's rendered Volume Scatter that
    ``sky_system.haze_scatter`` resolved, or None): ``star_temperature`` (K; the Sun's when the World has
    no star node), ``frame_current`` and, for a keyed sky, ``keyed_request`` (the whole request the scene keeps) and
    ``keys``: ``[{"frame", "sun_elevation", "star_temperature", "haze_visibility_km"}]``, what the World and the haze
    draw at each key's frame (their animation evaluated there)."""
    sky = tree.nodes.get(sky_nodes.SKY_NODE) if tree is not None else None
    result = {"star_temperature": sky_star.SUN_TEMPERATURE if sky is None or sky.type != "TEX_SKY"
              else round(float(sky.sun_temperature), 1), "frame_current": scene.frame_current}
    request = sky_system.state(scene).get("request") or {}
    curve = _curve(tree, 'nodes["%s"].sun_elevation' % sky_nodes.SKY_NODE) if tree is not None else None
    turn = _curve(tree, 'nodes["%s"].sun_rotation' % sky_nodes.SKY_NODE) if tree is not None else None
    if curve is not None and len(curve.keyframe_points):   # Animated (keys, Through the Day): its ends, as drawn.
        for name, frame in (("animated_start", min(point.co[0] for point in curve.keyframe_points)),
                            ("animated_end", max(point.co[0] for point in curve.keyframe_points))):
            result[name] = {"frame": frame, "sun_elevation": round(math.degrees(curve.evaluate(frame)), 3),
                            "sun_rotation": round(turn.evaluate(frame) % (2.0 * math.pi), 5) if turn else None}
    result["frame_range"] = [scene.frame_start, scene.frame_end]
    if not isinstance(request.get("keys"), list) or tree is None:
        return result
    keys = []
    for key in request["keys"]:
        frame = key.get("frame") if isinstance(key, dict) else None
        if isinstance(frame, int) and curve is not None:
            keys.append({"frame": frame, "sun_elevation": round(math.degrees(curve.evaluate(frame)), 3),
                         "sun_rotation": round(turn.evaluate(frame) % (2.0 * math.pi), 5) if turn else None,
                         "star_temperature": round(float(_star_at(tree, frame)), 1),
                         "haze_visibility_km": _haze_at(scene, scatter, frame)})
    result.update(keys=keys, keyed_request=request)
    unshown = sky_system.state(scene).get("unshown")
    if unshown:   # Spans whose sun moves faster than the samples written can show (sky_keys._unshown).
        result["unshown"] = unshown
    return result
