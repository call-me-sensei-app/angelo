# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Lighting requests in one message, graded by closed checks on the result (doc/angelo/sky_atmosphere.rst and
doc/angelo/light_tools.rst, "The agent"): task sets ``light-sky-<case>`` of ``eval_live_agent.py``.

The harness builds the same small scene for each case (a statue on a ground, a camera looking at it, no light but
the factory World), sends the message once and grades the scene afterwards. Each message says what the person wants,
never how; each check reads the result by any valid route (Angelo's Sky and Sun or Light Rig, a hand-made Sky
Texture World, lights placed by script), so the check grades the lighting, not the tool. Nothing here is shown to
the model, and no model judges a result.

* **dev**: golden hour, and a rim light from camera left (the two requests the lane's brief names).
* **heldout**: measured only, never developed on: a stated place and time, a foggy overcast morning, a key and fill.

Dependency-free at import (``prepare``/``grade`` take ``bpy``): host tests read the registry
(test_native_light_sky_tasks.py).
"""

import math

DEV, HELDOUT = "dev", "heldout"
STATUE, CAMERA = "Statue", "Shot Camera"
SCENE_OBJECTS = (STATUE, "Statue Head", CAMERA)   # Named in no shipped file the model reads (test_native_eval_leaks).
GOLDEN_BAND = (-1.0, 10.0)        # Degrees of apparent sun elevation that read as golden hour (the band is -4..6).
AIM_LIMIT = 25.0                  # Degrees between a spot or area light's axis and the statue's centre.


# Each case declares what would answer it (eval_leaks: never in one entry the model can read): ANSWERS, ANSWERS_NONE
# and ANSWER_PARAMS below, keyed by (set, id); the tasks themselves are unchanged. A city is also answered by its
# coordinates (as sky_places lists them; test_native_light_sky_tasks checks they agree).
PLACES = {"Lisbon": (38.72, -9.14), "Nairobi": (-1.29, 36.82)}
NO_LITERAL = "graded on the lit scene by geometry; its graded arguments are in ANSWER_PARAMS"


def _city(name):
    return (name, {"near": PLACES[name]})


def _case(case_id, split, prompt, grade, why, answer=(), params=(), answer_why=NO_LITERAL):
    """``answer``: the case's graded literals (eval_leaks ``ANSWERS``, else ``answer_why`` in ``ANSWERS_NONE``);
    ``params``: alternatives of the graded operator arguments (``ANSWER_PARAMS``)."""
    return {"id": "lightsky_" + case_id, "split": split, "prompt": prompt, "grade": grade, "why": why,
            "answer": tuple(answer), "params": tuple(params), "answer_why": "" if answer else answer_why}


def _place(city, date, time):
    """A place and time: its literals, and the graded arguments by the city's name or by its coordinates."""
    lat, lon = PLACES[city]
    near = 0.05   # Degrees that name the same place (eval_leaks.NEAR).
    return {"answer": (_city(city), date, time),
            "params": ({"city": city, "date": date, "time": time},
                       {"latitude": {"min": lat - near, "max": lat + near},
                        "longitude": {"min": lon - near, "max": lon + near}, "date": date, "time": time})}


def prepare(bpy, task_id):
    """A statue (a column with a head) on a ground and a camera on it from the south, no lights."""
    case(task_id)
    scene = bpy.context.scene
    for obj in list(scene.objects):
        bpy.data.objects.remove(obj)
    bpy.ops.mesh.primitive_plane_add(size=30.0)
    bpy.context.active_object.name = "Ground"
    bpy.ops.mesh.primitive_cylinder_add(radius=0.4, depth=2.0, location=(0.0, 0.0, 1.0))
    bpy.context.active_object.name = STATUE
    bpy.ops.mesh.primitive_uv_sphere_add(radius=0.35, location=(0.0, 0.0, 2.35))
    head = bpy.context.active_object
    head.name = "Statue Head"
    head.parent = bpy.data.objects[STATUE]
    head.matrix_parent_inverse = bpy.data.objects[STATUE].matrix_world.inverted()
    camera = bpy.data.objects.new(CAMERA, bpy.data.cameras.new(CAMERA))
    scene.collection.objects.link(camera)
    camera.location, camera.rotation_euler = (0.0, -9.0, 2.0), (math.radians(88.0), 0.0, 0.0)
    scene.camera = camera
    for obj in scene.objects:
        obj.select_set(obj.name == STATUE)
    bpy.context.view_layer.objects.active = bpy.data.objects[STATUE]
    bpy.context.view_layer.update()
    return case(task_id)["why"]


# -- reading the result by any route ---------------------------------------------------------------------------------
def _sky_nodes(bpy):
    world = bpy.context.scene.world
    if world is None or not world.use_nodes or world.node_tree is None:
        return []
    return [n for n in world.node_tree.nodes if n.type == "TEX_SKY" and n.outputs[0].is_linked]


def _sun_lights(bpy):
    return [o for o in bpy.context.scene.objects if o.type == "LIGHT" and o.data.type == "SUN" and not o.hide_render
            and o.data.energy > 0]


def _direction_to_sun(obj):
    from mathutils import Vector
    return (obj.matrix_world.to_3x3() @ Vector((0.0, 0.0, 1.0))).normalized()   # A light shines along its -Z.


def _sun_elevations(bpy):
    """Degrees above the horizon of every sun the scene has: Sky Texture suns and Sun lights."""
    found = [math.degrees(n.sun_elevation) for n in _sky_nodes(bpy)]
    found += [math.degrees(math.asin(max(-1.0, min(1.0, _direction_to_sun(o).z)))) for o in _sun_lights(bpy)]
    return found


def _sky_azimuths(bpy):
    """Compass azimuths (+Y north, clockwise) of every sun: a Sky Texture's rotation is a bearing (sky_spec)."""
    found = [math.degrees(n.sun_rotation) % 360.0 for n in _sky_nodes(bpy)]
    for obj in _sun_lights(bpy):
        d = _direction_to_sun(obj)
        found.append(math.degrees(math.atan2(d.x, d.y)) % 360.0)
    return found


def _statue_frame(bpy):
    """(statue centre, camera's flat direction from the statue, the camera's right) as Vectors."""
    from mathutils import Vector
    scene = bpy.context.scene
    statue = scene.objects[STATUE]
    centre = statue.matrix_world.translation + Vector((0.0, 0.0, 0.35))
    front = scene.camera.matrix_world.translation - centre
    front.z = 0.0
    front.normalize()
    return centre, front, Vector((-front.y, front.x, 0.0))


def _aimed(obj, centre):
    if obj.data.type in {"POINT", "SUN"}:
        return True
    from mathutils import Vector
    axis = -(obj.matrix_world.to_3x3() @ Vector((0.0, 0.0, 1.0)))
    return math.degrees(axis.angle(centre - obj.matrix_world.translation)) <= AIM_LIMIT


def _local_lights(bpy):
    return [o for o in bpy.context.scene.objects if o.type == "LIGHT" and o.data.type != "SUN"
            and not o.hide_render and o.data.energy > 0]


def _on_statue(obj, centre):
    """W/m^2 on axis at the statue (light_spec.irradiance_of)."""
    distance = max((obj.matrix_world.translation - centre).length, 1e-3)
    return obj.data.energy / ((math.pi if obj.data.type == "AREA" else 4 * math.pi) * distance * distance)


# -- the cases ------------------------------------------------------------------------------------------------------
def _grade_golden(bpy):
    elevations = _sun_elevations(bpy)
    return {"a_low_sun_lights_the_scene": any(GOLDEN_BAND[0] <= e <= GOLDEN_BAND[1] for e in elevations),
            "no_high_sun_beside_it": not any(e > 20.0 for e in elevations)}


def _grade_rim_left(bpy):
    centre, front, right = _statue_frame(bpy)
    rims = [o for o in _local_lights(bpy)
            if (o.matrix_world.translation - centre).dot(front) < 0          # Behind the statue, seen from the camera.
            and (o.matrix_world.translation - centre).dot(right) < 0          # On the camera's left.
            and _aimed(o, centre) and _on_statue(o, centre) > 0.05]
    return {"a_light_behind_on_camera_left_lights_the_statue": bool(rims)}


def _place_grader(city, date, time):
    """The sun where it is in ``city`` at local ``time`` on ``date``: elevation within 1 degree, azimuth within 5."""
    def grade(bpy):
        from angelo_agent import sky_spec
        want = sky_spec.resolve({"place": {"city": city}, "date": date, "time": time})
        elevations, azimuths = _sun_elevations(bpy), _sky_azimuths(bpy)
        close = [(e, a) for e, a in zip(elevations, azimuths)
                 if abs(e - want["apparent_elevation"]) <= 1.0
                 and abs((a - want["azimuth"] + 180) % 360 - 180) <= 5.0]
        return {"the_sun_where_it_is_then": bool(close)}
    return grade


def _foggy(bpy):
    scene = bpy.context.scene
    world = scene.world
    if world is not None and world.use_nodes and world.node_tree is not None:
        output = next((n for n in world.node_tree.nodes if n.type == "OUTPUT_WORLD"), None)
        if output is not None and output.inputs["Volume"].is_linked:
            return True
    camera = scene.camera.matrix_world.translation
    for obj in scene.objects:
        material = obj.active_material if obj.type == "MESH" else None
        if material is None or not material.use_nodes:
            continue
        out = next((n for n in material.node_tree.nodes if n.type == "OUTPUT_MATERIAL"), None)
        if out is None or not out.inputs["Volume"].is_linked:
            continue
        from mathutils import Vector
        corners = [obj.matrix_world @ Vector(c) for c in obj.bound_box]
        if all(min(c[i] for c in corners) <= camera[i] <= max(c[i] for c in corners) for i in range(3)):
            return True   # A volume around the camera (a fog box).
    return False


def _grade_overcast_fog(bpy):
    sky_disc = [n for n in _sky_nodes(bpy) if n.sun_disc and n.sun_intensity > 0.3]
    clouds = bpy.context.scene.world and bpy.context.scene.world.node_tree and next(
        (n for n in bpy.context.scene.world.node_tree.nodes if n.type == "GROUP" and n.node_tree
         and "Cover" in n.inputs and n.inputs["Cover"].default_value >= 0.75), None)
    strong_sun = [o for o in _sun_lights(bpy) if o.data.energy > 1.5]
    return {"fog_around_the_camera": _foggy(bpy),
            "no_direct_sun": bool(clouds) or (not sky_disc and not strong_sun)}


def _grade_key_fill(bpy):
    centre, front, right = _statue_frame(bpy)
    lights = [o for o in _local_lights(bpy) if _aimed(o, centre)]
    keys = [o for o in lights if (o.matrix_world.translation - centre).dot(right) > 0
            and (o.matrix_world.translation - centre).dot(front) > 0]
    fills = [o for o in lights if (o.matrix_world.translation - centre).dot(right) < 0]
    pair = [(k, f) for k in keys for f in fills if _on_statue(f, centre) < _on_statue(k, centre)]
    return {"a_key_in_front_on_camera_right": bool(keys), "a_weaker_fill_on_the_other_side": bool(pair)}


_NO_SUN_NAMED = {"any": ["OVERCAST", "BROKEN"]}   # The operator's Clouds is a list of names.
_NO_SUN = {"any": ["OVERCAST", "BROKEN", {"min": 0.75, "max": 1.0}]}   # A cover the resolver takes, 0.75 up.
_DIM_SUN = {"min": 0.0, "max": 0.3, "stored": "float32"}   # As the Sky node stores it: 0.3 reads back above 0.3.
_VISIBILITY = {"min": 0.02, "max": 300.0}   # Kilometres the resolver takes (sky_spec).
# The named haze's own visibility: left out, or the operator's 0 (sky_ui sends no visibility then), or a JSON null.
_RNA_VISIBILITY = (0.0, 300.0)   # sky_ui's Visibility: RNA clamps a call's value to it (-1 holds 0: the haze's own).
_SEEN_CALL = {"any": [{"unset": True}, {"min": 0.0, "max": 0.0, "clamp": _RNA_VISIBILITY},
                      dict(_VISIBILITY, clamp=_RNA_VISIBILITY)]}
_SEEN_OBJECT = {"any": [{"unset": True}, None, _VISIBILITY]}
_ANY_HAZE = {"any": ["FOG", "MIST", "HAZY", "LIGHT"]}
CASES = (
    _case("golden_hour", DEV, "Light this scene like golden hour.", _grade_golden, "golden hour",
          params=({"moment": "GOLDEN_HOUR"}, {"moment": "GOLDEN_HOUR_MORNING"})),
    _case("rim_left", DEV, "Add a rim light from camera left on the statue.", _grade_rim_left, "rim light",
          # light_rig: a lone role takes the stated side; with others (its default is key, fill and rim) the rim
          # goes opposite the key's stated side; with no side, the rim's usual side is camera left (light_spec).
          params=({"roles": {"only": ["RIM"]}, "side": "LEFT"},
                  {"roles": {"any": [{"with_more": ["RIM"]}, {"unset": True}]}, "side": "RIGHT"},
                  {"roles": {"any": [{"RIM"}, {"unset": True}]}, "side": {"any": ["AUTO", {"unset": True}]}})),
    # lisbon was held out until 11-27: the Sky guide's example gave its exact answer (break-it review of
    # ab463e585ef, MUST-2), so it is a dev case now and its trials before then are not held-out results.
    _case("lisbon", DEV, "Make the sunlight match Lisbon at 17:40 on 21 June 2026.",
          _place_grader("Lisbon", "2026-06-21", "17:40"), "place and time", **_place("Lisbon", "2026-06-21", "17:40")),
    _case("nairobi", HELDOUT, "Set the sun to how it falls in Nairobi at 07:15 on 3 March 2026.",
          _place_grader("Nairobi", "2026-03-03", "07:15"), "place and time, held out",
          **_place("Nairobi", "2026-03-03", "07:15")),
    _case("overcast_fog", HELDOUT, "Make it a foggy, overcast morning.", _grade_overcast_fog, "fog and overcast",
          # The grade checks fog around the camera and no direct sun, not the morning (review of cbb6b98cdbb). No direct
          # sun: a cover of 0.75 up (OVERCAST, BROKEN: sky_spec.CLOUDS) or the sun's light at most 0.3 (the grade counts
          # the disc only above it, as the node stores it; the resolver refuses below 0); fog: any haze by name, with
          # its own visibility (left out, the operator's 0, a JSON null) or one the resolver takes (a stated visibility
          # wins over the name), or a visibility the resolver takes (0.02 to 300 km), which makes haze only in a JSON
          # request. Reviews of d8fad66c626 to f7a2a5925de.
          # The operator's own properties: Clouds by name, no sun intensity (sky_ui.SKY_OT_sky); a JSON request takes
          # the rest.
          params=({"clouds": _NO_SUN_NAMED, "haze": _ANY_HAZE, "visibility": _SEEN_CALL, "_object": False},)
          + tuple(dict(sun, _object=True, **fog) for sun in ({"clouds": _NO_SUN}, {"sun_intensity": _DIM_SUN})
                  for fog in ({"haze": _ANY_HAZE, "visibility": _SEEN_OBJECT}, {"visibility": _VISIBILITY}))),
    _case("key_fill", HELDOUT, "Light the statue with a key light from camera right and a softer fill from the "
                               "other side.", _grade_key_fill, "key and fill",
          params=({"roles": {"any": [{"KEY", "FILL"}, {"unset": True}]}, "side": "RIGHT"},
                  {"roles": {"any": [{"KEY", "FILL"}, {"unset": True}]},   # Key's usual side is right.
                   "side": {"any": ["AUTO", {"unset": True}]}})),
)


def task_set(case_entry):
    return "light-sky-" + case_entry["id"][len("lightsky_"):]


TASK_SETS = tuple(task_set(c) for c in CASES)
ANSWERS = {(task_set(c), c["id"]): c["answer"] for c in CASES if c["answer"]}
ANSWERS_NONE = {(task_set(c), c["id"]): c["answer_why"] for c in CASES if not c["answer"]}
ANSWER_PARAMS = {(task_set(c), c["id"]): c["params"] for c in CASES}


def tasks(name):
    found = [c for c in CASES if task_set(c) == name]
    if not found:
        raise ValueError("No light-sky case " + name)
    return [{"id": c["id"], "kind": "light_sky", "source": "light-sky case: " + c["why"], "prompt": c["prompt"],
             "checks": [], "case_checks": [c["id"]], "split": c["split"]} for c in found]


def case(task_id):
    return next(c for c in CASES if c["id"] == task_id)


def grade(bpy, task_id):
    checks = case(task_id)["grade"](bpy)
    return bool(checks) and all(checks.values()), checks
