# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The agent's ``sky``, ``light_rig``, ``light_place`` and ``light_adjust`` operations, declared for Angelo's shared
typed-operation pattern (``wrapped_ops``; the agent-verbs design, Part E). Plain data and pure checks: the shared
runner (not built yet, doc/angelo/wrapped_ops.rst) runs each operator with ``EXEC_DEFAULT`` on the program's stage and
passes ``checks`` and ``receipt`` its snapshots. Until it lands the agent reaches the same operators through
``angelo_execute_python`` (the feature guide's ``sky`` and ``light_tools`` entries). Contracts:
doc/angelo/sky_atmosphere.rst and doc/angelo/light_tools.rst.

Snapshot shapes these functions read: ``{"sky": sky_system.facts(scene), "worlds": [names]}`` for ``sky``;
``{"lights": light_system.lights(scene), "rig": light_system.rig_facts(scene)}`` for the light operations, where a
rig or placed light's facts are ``{"light", "role", "aim_error", "irradiance", "distance"}`` (degrees between its -Z
and the line to its target; W/m^2 on its target on axis).
"""

import math

from . import sky_looks, sky_spec, sky_star

AIM_TOLERANCE = 0.05          # Degrees.
ELEVATION_TOLERANCE = 0.01    # Degrees between the sun drawn and asked: the sky node stores float32 radians.
IRRADIANCE_TOLERANCE = 1e-3   # Relative.

_CLOUDS = list(sky_spec.CLOUD_ORDER)
_HAZE = list(sky_spec.HAZE_ORDER)
_MOMENTS = list(sky_spec.MOMENT_ORDER)

SKY_PARAMETERS = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "city": {"type": "string", "maxLength": 64, "default": "",
                 "description": "A large city by English name (sky_places); empty: latitude and longitude"},
        "latitude": {"type": "number", "minimum": -90, "maximum": 90, "default": 45.0},
        "longitude": {"type": "number", "minimum": -180, "maximum": 180, "default": 0.0},
        "timezone": {"type": "string", "maxLength": 64, "default": "",
                     "description": "IANA zone for latitude/longitude (Asia/Tokyo); empty: nearest whole hour"},
        "date": {"type": "string", "maxLength": 10, "default": "", "description": "YYYY-MM-DD; empty: today"},
        "moment": {"enum": _MOMENTS, "default": "GOLDEN_HOUR",
                   "description": "When the sun reaches the moment's height (time wins when given)"},
        "time": {"type": "string", "maxLength": 5, "default": "", "description": "HH:MM local clock time"},
        "clouds": {"enum": _CLOUDS, "default": "CLEAR", "description": "Cover in eighths of the sky (oktas)"},
        "haze": {"enum": _HAZE, "default": "CLEAR", "description": "LIGHT 20 km ... FOG 0.3 km visibility"},
        "visibility": {"type": "number", "minimum": 0, "maximum": 300, "default": 0.0,
                       "description": "Kilometres over the haze's own (0: the haze's)"},
        "north": {"type": "number", "minimum": -360, "maximum": 360, "default": 0.0,
                  "description": "Degrees clockwise from +Y to north"},
        "night": {"enum": ["AUTO", "OFF"], "default": "AUTO",
                  "description": "AUTO: stars, the moon for the date and its light as night falls"},
        "moonlight": {"type": "number", "minimum": -10, "maximum": 10, "default": 0.0,
                      "description": "Stops over Angelo's moonlight (a full moon lights at 0.3 W/m^2)"},
        "animate_to": {"type": "string", "maxLength": 32, "default": "",
                       "description": "A later time (HH:MM) or moment the same day: the sky runs to it over the "
                                      "frames"},
        "frame_start": {"type": "integer", "minimum": 0, "maximum": 1048574, "default": 0,
                        "description": "With animate_to (0: the scene's first frame)"},
        "frame_end": {"type": "integer", "minimum": 0, "maximum": 1048574, "default": 0,
                      "description": "With animate_to (0: the scene's last frame)"},
        "look": {"enum": ["NONE"] + list(sky_looks.LOOK_ORDER), "default": "NONE",
                 "description": "A named weather (clouds, haze, aerosols); clouds or haze other than CLEAR replace "
                                "its part"},
        "aerosols": {"type": "number", "minimum": -1, "maximum": 10, "default": -1.0,
                     "description": "Air's dust and droplets 0-10: 1 Blender's urban air, less cleaner and bluer "
                                    "(-1: the look's, else 1)"},
        "star": {"enum": list(sky_star.STAR_ORDER), "default": "SUN",
                 "description": "The star that lights the sky; others are at the sun's irradiance"},
        "sun_temperature": {"type": "number", "minimum": 0, "maximum": 12000, "default": 0.0,
                            "description": "Kelvin 1500-12000 (0: the star's)"},
        "sun_irradiance": {"type": "number", "minimum": 0, "maximum": 100000, "default": 0.0,
                           "description": "W/m^2 above the air (0: the sun's 1361)"},
        "limb_darkening": {"type": "number", "minimum": -1, "maximum": 1, "default": -1.0,
                           "description": "Linear limb-darkening coefficient 0-1 (-1: the star's)"},
        "ice_halo": {"type": "number", "minimum": 0, "maximum": 1, "default": 0.0,
                     "description": "22-degree atmospheric ice-crystal halo, parhelia & sun pillar (0-1)"},
        "key": {"type": "boolean", "default": False,
                "description": "Add this sky as a key at key_frame; the sky animates between its keys"},
        "key_frame": {"type": "integer", "minimum": -1048574, "maximum": 1048574, "default": 0,
                      "description": "With key (0: the current frame)"},
        "clear": {"type": "boolean", "default": False, "description": "Take the sky off: the scene's World back"},
    },
}

RIG_PARAMETERS = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "roles": {"type": "array", "items": {"enum": ["KEY", "FILL", "RIM", "BACK", "TOP"]}, "minItems": 1,
                  "uniqueItems": True, "default": ["KEY", "FILL", "RIM"]},
        "side": {"enum": ["AUTO", "LEFT", "RIGHT"], "default": "AUTO",
                 "description": "As the camera sees it: the key's side (fill and rim opposite), or a lone role's"},
        "light_type": {"enum": ["AREA", "SPOT", "POINT"], "default": "AREA"},
        "subjects": {"type": "array", "maxItems": 64, "default": [],
                     "items": {"type": "string", "minLength": 1, "maxLength": 63,
                               "handle": {"object_type": None, "role": "read"}},
                     "description": "Objects to light (empty: the selection, else every visible mesh)"},
        "key_irradiance": {"type": "number", "exclusiveMinimum": 0, "maximum": 10000, "default": 3.0,
                           "description": "W/m^2 the key gives the subject; other roles are in stops from it"},
        "temperature": {"type": "number", "minimum": 0, "maximum": 20000, "default": 0.0,
                        "description": "Kelvin for every rig light (0: white)"},
    },
}

PLACE_PARAMETERS = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "mode": {"enum": ["HIGHLIGHT", "DIRECT", "SHADOW"], "default": "HIGHLIGHT",
                 "description": "Its highlight on the point as the camera sees it, square on, or a shadow there"},
        "light": {"type": "string", "maxLength": 63, "default": "", "handle": {"object_type": "LIGHT",
                                                                               "role": "write"},
                  "description": "The light to move (empty: the active light, or a new area light)"},
        "object": {"type": "string", "maxLength": 63, "default": "", "handle": {"object_type": None, "role": "read"},
                   "description": "What to light: its point the camera sees at its middle"},
        "point": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3,
                  "default": [0.0, 0.0, 0.0]},
        "normal": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3,
                   "default": [0.0, 0.0, 0.0], "description": "With point instead of object"},
        "distance": {"type": "number", "minimum": 0, "maximum": 100000, "default": 0.0,
                     "description": "From the point (0: as now, 3 for a new light)"},
        "keep_light": {"type": "boolean", "default": True, "description": "Power follows the squared distance"},
        "caster": {"type": "string", "maxLength": 63, "default": "", "handle": {"object_type": None, "role": "read"},
                   "description": "SHADOW: the object casting it (empty: the selection)"},
    },
}

ADJUST_PARAMETERS = {
    "type": "object", "additionalProperties": False, "required": ["light", "action"],
    "properties": {
        "light": {"type": "string", "minLength": 1, "maxLength": 63, "description": "A light, or the World's name"},
        "action": {"enum": ["ON", "OFF", "SOLO", "STOPS", "TEMPERATURE", "USE"],
                   "description": "USE: light names a World in the file, which becomes the scene's"},
        "value": {"type": "number", "minimum": -20000, "maximum": 20000, "default": 0.0,
                  "description": "STOPS: stops; TEMPERATURE: Kelvin (0: its own colour)"},
    },
}
SHAPE_PARAMETERS = {
    "type": "object", "additionalProperties": False, "required": ["light"],
    "properties": {
        "light": {"type": "string", "minLength": 1, "maxLength": 63,
                  "handle": {"object_type": "LIGHT", "role": "write"}},
        "gobo": {"enum": ["NONE", "WINDOW", "BLINDS", "LEAVES", "DAPPLE", "BREAKUP"], "default": "NONE",
                 "description": "A pattern card in front of the light: its shadow shapes the light in every engine"},
        "ies": {"enum": ["NONE", "DOWNLIGHT", "NARROW", "BATWING", "FLOOD"], "default": "NONE",
                "description": "An analytic IES profile (Cycles only; EEVEE draws the light unshaped)"},
    },
}
JSON_PARAMETERS = {"light_rig": ("subjects",)}   # Reach the operator as a JSON string.
SET_PARAMETERS = {"light_rig": ("roles",)}   # Reach the operator as an enum set (ENUM_FLAG).


def _flat_request(parameters, key=False):
    """The request the operator's flat fields make (as ``sky_ui.request_from``); ``key``: as a key, its look and star
    stated in full."""
    p = dict(SKY_PARAMETERS["properties"])
    values = {name: parameters.get(name, spec["default"]) for name, spec in p.items()}
    place = {"city": values["city"]} if values["city"] else {"latitude": values["latitude"],
                                                             "longitude": values["longitude"]}
    if not values["city"] and values["timezone"]:
        place["timezone"] = values["timezone"]
    request = {"place": place, "north": values["north"]}
    request.update(sky_spec.weather_fields(values))
    if values["date"]:
        request["date"] = values["date"]
    request.update({"time": values["time"]} if values["time"] else {"moment": values["moment"]})
    if key:
        request.update(look=values["look"], star=values["star"])
    return request


def _expected_sky(parameters):
    """The sky the parameters ask for, resolved (pure)."""
    return sky_spec.resolve(_flat_request(parameters))


def _expected_key(parameters, before, after):
    """For a key: the key the call asked for, added to the keys the scene had BEFORE it (their defaults inherited, as
    ``sky_keys.merge`` and ``expand`` give it), resolved; and its frame. SkyError when that key cannot be resolved."""
    from . import sky_keys
    frame = parameters.get("key_frame") or after.get("frame_current")
    merged = sky_keys.merge(before.get("keyed_request"), dict(_flat_request(parameters, key=True), key=frame))
    return sky_spec.resolve(dict(sky_keys.expand(merged))[frame]), frame


def _run_as_asked(parameters, sky, before):
    """For Through the Day: (elevation, rotation, where) of the run's first sun as drawn, or (None, None, why) when
    the run drawn is not the one asked: its first and last keys at the asked whole frames (0: the scene's range before
    the call, as the operator took it; keys are stored as floats, so compared as the nearest frame), and its last sun
    the asked end's (a run left from an earlier call fails)."""
    from . import sky_animate
    start, end = sky.get("animated_start") or {}, sky.get("animated_end") or {}
    first, last = before.get("frame_range") or (None, None)   # Never the after snapshot's: a bake may move it.
    frames = [parameters.get("frame_start") or first, parameters.get("frame_end") or last]
    if None in frames or not start or not end:
        return None, None, " (no run drawn)"
    request = dict(_flat_request(parameters), animate={"to": parameters["animate_to"], "frames": frames})
    run = sky_animate.samples(request)
    f0, f1, s1 = frames[0], frames[1], run[-1][1]
    drawn = tuple(round(value) if isinstance(value, (int, float)) else value
                  for value in (start.get("frame"), end.get("frame")))
    ends = drawn == (f0, f1)
    last_sun = end.get("sun_elevation") is not None and end.get("sun_rotation") is not None and _sun_apart(
        end["sun_elevation"], end["sun_rotation"], s1) <= ELEVATION_TOLERANCE
    if not (ends and last_sun):
        return None, None, " (the run drawn: frames %s to %s, last sun %s; asked frames %s to %s)" % (
            start.get("frame"), end.get("frame"), end.get("sun_elevation"), f0, f1)
    return start.get("sun_elevation"), start.get("sun_rotation"), " at frame %s, the run's first" % f0


def _sun_apart(elevation, rotation, expected):
    """Degrees between the sun drawn (elevation in degrees, rotation in radians) and the one asked: its direction,
    so a turn of the compass counts as much as a change of height."""
    drawn = sky_spec.sun_direction(elevation, math.degrees(rotation))
    asked = sky_spec.sun_direction(expected["apparent_elevation"], math.degrees(expected["rotation"]))
    return math.degrees(math.acos(max(-1.0, min(1.0, sum(a * b for a, b in zip(drawn, asked))))))


def sky_checks(parameters, before, after):
    sky = after.get("sky", {})
    kept = before.get("sky", {}).get("world")
    worlds = after.get("worlds", ())
    if parameters.get("clear"):
        return [{"name": "sky_off", "passed": not sky.get("applied"), "detail": "World: %s" % sky.get("world")}]
    elevation = sky.get("sun_elevation")
    haze = sky.get("haze")
    visibility = haze["visibility_km"] if haze else None
    star_temperature = sky.get("star_temperature")
    rotation = sky.get("sun_rotation")
    where = ""
    try:
        if parameters.get("key"):   # A key: what the World and haze draw at its frame, against the key as asked.
            expected, frame = _expected_key(parameters, before.get("sky", {}), sky)
            key = next((k for k in sky.get("keys") or () if k.get("frame") == frame), {})
            elevation, visibility = key.get("sun_elevation"), key.get("haze_visibility_km")
            rotation = key.get("sun_rotation")
            star_temperature = key.get("star_temperature")
            where = " at frame %s" % frame
        else:
            expected = _expected_sky(parameters)
            if parameters.get("animate_to"):   # Through the day: the run its animation draws, against the one asked.
                elevation, rotation, where = _run_as_asked(parameters, sky, before.get("sky", {}))
    except sky_spec.SkyError as error:   # The asked sky cannot be resolved: the operator refused it too.
        return [{"name": "sky_applied", "passed": False, "detail": "the asked sky cannot be resolved: %s" % error}]
    want_haze = expected["haze"]
    return [
        {"name": "sky_applied", "passed": bool(sky.get("applied")) and sky.get("sky_type") == "MULTIPLE_SCATTERING",
         "detail": "World %s" % sky.get("world")},
        {"name": "sun_where_asked", "passed": elevation is not None and rotation is not None
         and _sun_apart(elevation, rotation, expected) <= ELEVATION_TOLERANCE,
         "detail": "sun at %s degrees, rotation %s, asked %.3f and %.5f (%s %s)%s" % (
             elevation, rotation, expected["apparent_elevation"], expected["rotation"], expected.get("date"),
             expected.get("time"), where)},
        {"name": "eevee_matches_cycles", "passed": bool(sky.get("eevee_sun_shadow")) and bool(sky.get("sun_disc")),
         "detail": "EEVEE extracts the sky's sun with shadows; Cycles samples the same disc"},
        {"name": "haze_as_asked", "passed": (visibility is None) == (want_haze is None) and (
            visibility is None or abs(visibility - want_haze["visibility"]) <= 1e-3 * want_haze["visibility"]),
         "detail": "visibility %s km%s" % (visibility if visibility is not None else "unlimited", where)},
        {"name": "own_world_kept", "passed": kept is None or kept == sky.get("world") or kept in worlds,
         "detail": "the scene's own World is kept for Take Off"},
        {"name": "star_as_asked", "passed": star_temperature is not None
         and abs(star_temperature - expected["star"]["temperature"]) <= 0.5,
         "detail": "star at %s K, asked %g K%s" % (star_temperature, expected["star"]["temperature"], where)},
    ]


def sky_receipt(after):
    """What the scene shows at its current frame (``frame_current``), and a keyed sky's keys at their own frames."""
    sky = after.get("sky", {})
    return {key: sky.get(key) for key in ("world", "sun_elevation", "sun_rotation", "clouds", "haze", "frame_current",
                                          "keys", "unshown") if key in sky or key not in ("frame_current", "keys",
                                                                                           "unshown")}


def _light_checks(parameters, before, after, roles=None):
    rig = after.get("rig", [])
    if roles is not None:
        rig = [item for item in rig if item["role"] in roles]
    off_aim = [item["light"] for item in rig if item["aim_error"] > AIM_TOLERANCE]
    checks = [{"name": "aimed_at_target", "passed": bool(rig) and not off_aim,
               "detail": ("off target: " + ", ".join(off_aim)) if off_aim else "%d light(s) aimed" % len(rig)}]
    if roles is not None:
        missing = sorted(set(roles) - {item["role"] for item in rig})
        checks.append({"name": "every_role_placed", "passed": not missing,
                       "detail": ("missing: " + ", ".join(missing)) if missing else ", ".join(roles)})
        key = parameters.get("key_irradiance", 3.0)
        from .light_spec import ROLES
        wrong = [item["light"] for item in rig if abs(item["irradiance"] - key * 2 ** ROLES[item["role"]][2])
                 > IRRADIANCE_TOLERANCE * key * 2 ** ROLES[item["role"]][2]]
        checks.append({"name": "ratios_as_stated", "passed": not wrong,
                       "detail": ("not at its stops from the key: " + ", ".join(wrong)) if wrong
                       else "fill -1.5, rim +0.5, back 0, top -1 stops from the key"})
    return checks


def rig_checks(parameters, before, after):
    return _light_checks(parameters, before, after, roles=parameters.get("roles", ["KEY", "FILL", "RIM"]))


def place_checks(parameters, before, after):
    return _light_checks(parameters, before, after)


def adjust_checks(parameters, before, after):
    row = next((r for r in after.get("lights", ()) if r["name"] == parameters["light"]), None)
    action = parameters["action"]
    if action == "USE":
        world = next((r for r in after.get("lights", ()) if r["type"] == "WORLD"), None)
        return [{"name": "world_in_use", "passed": world is not None and world["name"] == parameters["light"],
                 "detail": "the scene's World: %s" % (world["name"] if world else None)}]
    passed = row is not None and {"ON": lambda: row["on"], "OFF": lambda: not row["on"],
                                  "SOLO": lambda: True, "STOPS": lambda: True,
                                  "TEMPERATURE": lambda: True}[action]()
    if action == "SOLO" and row is not None:
        others = [r for r in after["lights"] if r["type"] != "WORLD" and r["name"] != row["name"]]
        passed = (row["solo"] and row["on"] and not any(r["on"] for r in others)) or not row["solo"]
    return [{"name": "light_as_asked", "passed": passed, "detail": "%s: %s" % (parameters["light"], action)}]


def shape_checks(parameters, before, after):
    row = next((r for r in after.get("lights", ()) if r["name"] == parameters["light"]), None)
    gobo, ies = parameters.get("gobo", "NONE"), parameters.get("ies", "NONE")
    return [{"name": "gobo_as_asked", "passed": row is not None and (row.get("gobo") or "NONE") == gobo,
             "detail": "pattern %s" % (row or {}).get("gobo")},
            {"name": "ies_as_asked", "passed": row is not None and (row.get("ies") or "NONE") == ies,
             "detail": "profile %s (Cycles shows it)" % (row or {}).get("ies")}]


def lights_receipt(after):
    return {"lights": [{k: r[k] for k in ("name", "type", "energy", "on", "solo")} for r in after.get("lights", ())]}


WRAPPED_OPS = (
    dict(kind="sky", operator="angelo.sky", source="angelo", target=None, mode="OBJECT",
         parameters=SKY_PARAMETERS, map={name: name for name in SKY_PARAMETERS["properties"]},
         reads_only=False, creates={"object"},   # The haze layer and the moon's light, when the sky has them.
         new_ids={"WORLD", "NODETREE", "MATERIAL", "MESH", "LIGHT", "ACTION"},
         mutates={"scene", "world", "world_nodes", "animation"},
         # The World's nodes and one haze box; a keyed sky's sun samples are bounded by sky_keys.MAX_SAMPLES (each
         # span its share) and its keys by MAX_KEYS. What grows is the scene's object count (the haze's reach reads
         # every bounding box; adding the box rebuilds the depsgraph), still or keyed alike. test_blender_sky_keys_bound
         # times the operator on the worst request (5,000 samples written, checked) at 2, 2,000 and 20,000 objects,
         # 20 trials each, with no sky on and over a keyed sky. Linux lane VM p95 (operator timings, 2026-11-30):
         # 0.76 / 0.88 / 2.50 s and 0.75 / 0.84 / 1.83 s. Mac 1: pending its billed slot. Windows joins the
         # release-wide measurement on the candidate's build (coordinator ruling 2026-11-30), so no bound yet.
         input_bound=None,
         checks=sky_checks, receipt=sky_receipt, guide="sky"),
    dict(kind="light_rig", operator="angelo.light_rig", source="angelo", target=None, mode="OBJECT",
         parameters=RIG_PARAMETERS, map={name: name for name in RIG_PARAMETERS["properties"]},
         reads_only=False, creates={"object"}, new_ids={"LIGHT"}, mutates={"light", "transforms", "properties"},
         input_bound=None,   # Bounding boxes only: the subject's geometry is never read.
         checks=rig_checks, receipt=lights_receipt, guide="light_tools"),
    dict(kind="light_place", operator="angelo.light_place", source="angelo", target=None, mode="OBJECT",
         parameters=PLACE_PARAMETERS, map={name: name for name in PLACE_PARAMETERS["properties"]},
         reads_only=False, creates={"object"}, new_ids={"LIGHT"}, mutates={"light", "transforms", "properties"},
         input_bound=None,   # One ray cast (or a closest-point query) on the lit object.
         checks=place_checks, receipt=lights_receipt, guide="light_tools"),
    dict(kind="light_adjust", operator="angelo.light_adjust", source="angelo", target=None, mode="OBJECT",
         parameters=ADJUST_PARAMETERS, map={name: name for name in ADJUST_PARAMETERS["properties"]},
         reads_only=False, creates=None, mutates={"light", "visibility", "world_nodes", "properties"},
         input_bound=None, checks=adjust_checks, receipt=lights_receipt, guide="light_tools"),
    dict(kind="light_shape", operator="angelo.light_shape", source="angelo", target=None, mode="OBJECT",
         parameters=SHAPE_PARAMETERS, map={name: name for name in SHAPE_PARAMETERS["properties"]},
         reads_only=False, creates={"object"}, new_ids={"MESH", "MATERIAL", "TEXT", "NODETREE"},
         mutates={"light", "properties"},
         input_bound=None,   # One card and one node tree, whatever the scene holds.
         checks=shape_checks, receipt=lights_receipt, guide="light_tools"),
)
