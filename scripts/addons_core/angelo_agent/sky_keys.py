# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A keyed Sky and Sun: every parameter animated over the frames (doc/angelo/sky_atmosphere.rst, "Keys"). The model,
pure Python (no Blender); ``sky_keyed`` keys it into the scene.

A keyed sky is a request ``{"keys": [{"frame", ...a sky request}, ...], ...defaults}``: each key a whole sky at a
frame, the top-level fields the defaults every key starts from (a key that states a time, a moment or a sun replaces
the defaults' when; one that states a look replaces their weather, one that states a field of a weather group that
group). ``{"key": frame, ...a sky request}`` adds that sky
at that frame to the scene's keys (replacing a key already there); on a still sky it starts the keys. The scene keeps
the whole keyed request (``sky_system.STATE``), and the animation is rebuilt from it on the scene's own World, haze and
moon (``sky_system``'s ownership: a linked copy that keys never rewrites the source's), so Undo, a saved file, the
card's Cancel and Take Off treat a keyed sky as any other.

Between two keys the place, the clock and the scene's north move together: the instant (UTC) and the latitude and
longitude are interpolated and the sun and the moon are computed at samples at most ``ANGLE_STEP`` degrees of the
sun's or the moon's hour angle apart (the sun's turns with local solar time: the clock's change plus the longitude's,
so two keys at one instant on either side of noon still pass over it; the moon's lags it by ``LUNAR_DRIFT`` degrees an
hour), and of latitude or north, at most one sample a frame, so a key at 08:00 and one at 18:00 run the sun over noon
on its true path. A directly stated sun moves straight between its keys. The sun is keyed as its two angles only
(``sky_sun_nodes.key_sun``), so the disc and the direction the clouds and the night use always agree. Every other value
(clouds and their deck, haze or fog, aerosols, the exposure, the star, moonlight) is keyed at the keys, every key
linear. Wind drifts the deck by its exact integral: the drift is quadratic where the wind changes linearly, and a
cubic Bezier between two keys draws a quadratic exactly (``wind_keys``); it is keyed over frames and driven over the
scene's frame rate, so it plays in the rate of the moment, as a still sky's does. The work is bounded whatever the
keys: at most ``MAX_KEYS`` keys and ``MAX_SAMPLES`` samples; where the keys would want more samples (far apart in time
over many frames), each span gets its share of the budget, so a saved timeline always rebuilds (never refused), and
a span whose samples lie more than half a turn of the sun apart is reported (``_unshown``). Values Blender cannot
animate are taken as the largest any key needs: the haze box is built for the highest layer and scaled down per key,
the clouds and the stars exist when any key needs them.
"""

import datetime as _dt
import math

from . import sky_looks, sky_night, sky_spec

MAX_KEYS = 500
MAX_SAMPLES = 5000   # Sun and moon samples over all the keys (each keys about a dozen channels).
ANGLE_STEP = 2.5     # Degrees of hour angle, latitude or north between samples: ten minutes of sun.
LUNAR_DRIFT = 0.508  # Degrees an hour the moon's hour angle lags the sun's (its 12.19 degrees a day eastward).
TOLERANCE = 0.005    # Degrees the sun drawn between two samples may miss the true sun at their middle.
HALF_TURN = 180.0     # Degrees between two samples past which the motion between them is not shown (_unshown).
# Degrees: what floating-point subtraction adds to an angle stated in decimals (100.1 to 280.1 is 180.00000000000003);
# far below any turn a sample can show.
ANGLE_EPSILON = 1e-9
WHEN = ("time", "moment", "sun")
STAR = ("star", "sun_temperature", "limb_darkening")   # A key naming its star drops the defaults' (not the irradiance).
WEATHER = tuple(key for group in sky_looks.GROUPS for key in group)


def _frame(value):
    if isinstance(value, bool) or not isinstance(value, int) or not -1048574 <= value <= 1048574:
        raise sky_spec.SkyError("a key's frame is a whole frame number")
    return value


def merge(kept, request):
    """The keyed request after ``request`` (with ``key``) is added to ``kept`` (the request on the scene, or None)."""
    frame = _frame(request["key"])
    if "keys" in request or "animate" in request:
        raise sky_spec.SkyError("key adds one sky at a frame: leave out keys and animate")
    base = {name: value for name, value in request.items() if name != "key"}
    keyed = kept if isinstance(kept, dict) and isinstance(kept.get("keys"), list) else {"keys": []}
    keys = [k for k in keyed["keys"] if not (isinstance(k, dict) and k.get("frame") == frame)]
    return dict(keyed, keys=sorted(keys + [dict(base, frame=frame)], key=lambda k: k.get("frame", 0)))


def expand(request):
    """``[(frame, the key's whole sky request)]`` in frame order; SkyError on a malformed keyed request."""
    keys = request.get("keys")
    if not isinstance(keys, list) or not 1 <= len(keys) <= MAX_KEYS:
        raise sky_spec.SkyError("keys is a list of 1 to %d skies, each with its frame" % MAX_KEYS)
    if "animate" in request or "key" in request:
        raise sky_spec.SkyError("keys states every sky at its frame: leave out animate and key")
    defaults = {name: value for name, value in request.items() if name != "keys"}
    result, seen = [], set()
    for key in keys:
        if not isinstance(key, dict) or "frame" not in key:
            raise sky_spec.SkyError("each key is a sky request with its frame")
        frame = _frame(key["frame"])
        if frame in seen:
            raise sky_spec.SkyError("two keys at frame %d" % frame)
        seen.add(frame)
        own = {name: value for name, value in key.items() if name != "frame"}
        if "animate" in own or "keys" in own or "key" in own:
            raise sky_spec.SkyError("a key is one still sky: leave out animate, keys and key")
        base = dict(defaults)
        if any(name in own for name in WHEN):
            for name in WHEN:
                base.pop(name, None)
        if "sun" in own:
            for name in ("place", "date"):
                base.pop(name, None)
        if "look" in own:
            for name in WEATHER:
                base.pop(name, None)
        for group in sky_looks.GROUPS:   # A field of a weather group stated replaces the defaults' whole group
            if any(name in own for name in group):   # (Clear haze over default visibility: no visibility left).
                for name in group:
                    base.pop(name, None)
        if "star" in own or "sun_temperature" in own:
            for name in STAR:
                base.pop(name, None)
        base.update(own)
        result.append((frame, base))
    return sorted(result, key=lambda item: item[0])


def _lerp(a, b, t):
    return a + (b - a) * t


def between(a, b, t, request_a, request_b):
    """The sky a fraction ``t`` of the way from key sky ``a`` to ``b``: the sun (and moon) at the interpolated
    instant, place and north; the values a sun-dependent key needs (clouds, moonlight) interpolated."""
    utc = _dt.datetime.fromisoformat(a["utc"]) + (_dt.datetime.fromisoformat(b["utc"])
                                                  - _dt.datetime.fromisoformat(a["utc"])) * t
    latitude = _lerp(a["latitude"], b["latitude"], t)
    longitude = a["longitude"] + ((b["longitude"] - a["longitude"] + 180.0) % 360.0 - 180.0) * t
    longitude = (longitude + 180.0) % 360.0 - 180.0
    north = _lerp(a["north"], b["north"], t)
    sky = dict(a, clouds=_lerp(a["clouds"], b["clouds"], t), moonlight=_lerp(a["moonlight"], b["moonlight"], t))
    sky.update(sky_spec.sun_position(latitude, longitude, utc), north=north, utc=utc.isoformat(),
               latitude=latitude, longitude=longitude)
    sky["rotation"] = sky_spec.sky_rotation(sky["azimuth"], north)
    sky["direction"] = sky_spec.sun_direction(sky["apparent_elevation"], sky["azimuth"], north)
    auto = _lerp(*(0.0 if r.get("night") == "OFF" else 1.0 for r in (request_a, request_b)), t)
    sky["night"] = sky_night.night(sky["apparent_elevation"]) * auto
    moon = sky_night.moon_position(latitude, longitude, utc)
    moon["direction"] = sky_spec.sun_direction(moon["elevation"], moon["azimuth"], north)
    moon["irradiance"] = sky_night.moonlight(moon, sky["apparent_elevation"], sky["moonlight"]) \
        if sky["night"] > 0 else 0.0
    sky["moon"] = moon
    return sky


def samples(keyed, notes=None):
    """``[(frame, sky, is_key)]``: each key's sky, and between two place-and-time keys the sky at most ``ANGLE_STEP``
    degrees of sun or moon apart (``_count``), then bisected where the sun drawn between two samples (its two angles
    straight in between, as the keys are) is more than ``TOLERANCE`` from the true sun at their middle (a high noon's
    sharp peak, the azimuth's swing near the zenith), at most one sample a frame, within ``MAX_SAMPLES`` in all."""
    wanted = [_count(keyed[i], keyed[i + 1]) for i in range(len(keyed) - 1)]
    counts = _budget(wanted, len(keyed))
    spans = []
    for index in range(len(keyed) - 1):
        (frame, sky, request), (next_frame, other, other_request) = keyed[index], keyed[index + 1]
        # On whole frames (what a render draws): exact there, straight only between them.
        whole = sorted({round(frame + (next_frame - frame) * step / counts[index]) for step in range(1, counts[index])}
                       - {frame, next_frame}) if isinstance(frame, int) and isinstance(next_frame, int) else \
            [_lerp(frame, next_frame, step / counts[index]) for step in range(1, counts[index])]
        span = [((f - frame) / (next_frame - frame), f) for f in whole]
        span = [(t, f, between(sky, other, t, request, other_request)) for t, f in span]
        spans.append([(0.0, frame, sky)] + span + [(1.0, next_frame, other)])
    room = MAX_SAMPLES - len(keyed) - sum(len(span) - 2 for span in spans)
    for index, span in enumerate(spans):
        if room > 0 and "utc" in keyed[index][1] and "utc" in keyed[index + 1][1]:
            room = _refine(span, keyed[index], keyed[index + 1], room)
    if notes is not None:
        notes.extend(_unshown(keyed, spans))
    result = []
    for index, (frame, sky, _request) in enumerate(keyed):
        result.append((frame, sky, True))
        if index < len(spans):
            result.extend((f, s, False) for _t, f, s in spans[index][1:-1])
    return result


def _unshown(keyed, spans):
    """``[(first frame, last frame, degrees, why)]`` for each span between two keys where two neighbouring samples as
    written lie more than half a turn of the sun's (or the moon's) hour angle apart, so the motion between them is not
    shown: ``"frames"`` when even one frame is more than half a turn, else ``"samples"`` (``MAX_SAMPLES`` holds too
    few there). The turn runs evenly over the span's frames, so a gap's turn is the span's times its share of the
    frames, taken from the whole frames themselves (rounded fractions would put an exact half turn a frame over)."""
    found = []
    for index, span in enumerate(spans):
        turn, frames = _turn(keyed[index], keyed[index + 1]), keyed[index + 1][0] - keyed[index][0]
        widest = max(b[1] - a[1] for a, b in zip(span, span[1:])) * turn / max(frames, 1e-9)
        if widest > HALF_TURN + ANGLE_EPSILON:
            found.append((keyed[index][0], keyed[index + 1][0], round(turn), "frames"
                          if turn / max(frames, 1e-9) > HALF_TURN + ANGLE_EPSILON else "samples"))
    return found


def _drawn_error(first, second, middle, fraction):
    """Degrees between the true sun at ``middle`` and the one the keys draw there, ``fraction`` of the way from
    ``first`` to ``second``: its elevation and rotation each that far along (the rotation the short way round)."""
    elevation = math.radians(_lerp(first["apparent_elevation"], second["apparent_elevation"], fraction))
    turn = (second["rotation"] - first["rotation"] + math.pi) % (2.0 * math.pi) - math.pi
    rotation = first["rotation"] + turn * fraction
    drawn = (math.sin(rotation) * math.cos(elevation), math.cos(rotation) * math.cos(elevation), math.sin(elevation))
    true = (math.sin(middle["rotation"]) * math.cos(math.radians(middle["apparent_elevation"])),
            math.cos(middle["rotation"]) * math.cos(math.radians(middle["apparent_elevation"])),
            math.sin(math.radians(middle["apparent_elevation"])))
    return math.degrees(math.acos(max(-1.0, min(1.0, sum(a * b for a, b in zip(drawn, true))))))


def _refine(span, first, second, room):
    """Bisect ``span`` (``[(t, frame, sky)]`` from key ``first`` to ``second``) in place where the drawn sun misses the
    true one by more than ``TOLERANCE``, while samples stay at least a frame apart and ``room`` lasts; returns the
    room left."""
    (key_frame, sky, request), (next_frame, other, other_request) = first, second
    index = 0
    while index < len(span) - 1 and room > 0:
        (t0, f0, s0), (t1, f1, s1) = span[index], span[index + 1]
        middle_frame = math.floor((f0 + f1) / 2.0)   # A whole frame strictly between, when there is one.
        if f0 < middle_frame < f1:
            t = (middle_frame - key_frame) / (next_frame - key_frame)
            middle = between(sky, other, t, request, other_request)
            if _drawn_error(s0, s1, middle, (middle_frame - f0) / (f1 - f0)) > TOLERANCE:
                span.insert(index + 1, (t, middle_frame, middle))
                room -= 1
                continue   # Check the first half again.
        index += 1
    return room


def _turn(first, second):
    """Degrees the sun's or the moon's hour angle, the latitude or north moves between two keys (0 for a stated sun)."""
    (_f, sky, _r), (_n, other, _o) = first, second
    if "utc" not in sky or "utc" not in other:
        return 0.0
    minutes = (_dt.datetime.fromisoformat(other["utc"]) - _dt.datetime.fromisoformat(sky["utc"])).total_seconds() / 60
    turn = (other["longitude"] - sky["longitude"] + 180.0) % 360.0 - 180.0
    sun = minutes / 4.0 + turn                 # The sun's hour angle: 1 degree every 4 minutes of local solar time.
    moon = sun - LUNAR_DRIFT * minutes / 60.0  # The moon's lags it.
    return max(abs(sun), abs(moon), abs(other["latitude"] - sky["latitude"]), abs(other["north"] - sky["north"]))


def _count(first, second):
    """Samples between two keys (1: the keys alone): by the sun's and the moon's hour angles, latitude and north, at
    most one a frame."""
    (frame, sky, _r), (next_frame, other, _o) = first, second
    if "utc" not in sky or "utc" not in other:
        return 1   # A directly stated sun moves straight between its keys.
    angles = _turn(first, second)
    count, frames = int(math.ceil(angles / ANGLE_STEP)), next_frame - frame
    return max(1, int(frames) if 2 * count >= frames else count)   # Nearly every frame: every frame.


def _budget(counts, keys):
    """``counts`` cut to fit ``MAX_SAMPLES`` with the keys: spans that need little keep all they need, and the rest
    share what is left equally (water-filling), so one span far apart in time never starves the others."""
    room = MAX_SAMPLES - keys
    if sum(count - 1 for count in counts) <= room:
        return counts
    result, left = list(counts), room
    order = sorted(range(len(counts)), key=lambda index: counts[index])
    for place, index in enumerate(order):
        share = left // (len(order) - place)
        result[index] = 1 + min(counts[index] - 1, share)
        left -= result[index] - 1
    return result


def haze_heights(skies):
    """Each key's haze layer height: its own, or the nearest hazy key's (a clear key keeps its neighbour's)."""
    hazy = [(i, s["haze"]["height"]) for i, s in enumerate(skies) if s["haze"] is not None]
    return [s["haze"]["height"] if s["haze"] is not None else min(hazy, key=lambda h: abs(h[0] - i))[1]
            for i, s in enumerate(skies)]


def wind_keys(keys, fps):
    """``[(frame, offset, slope)]`` of the cloud deck's Offset.x at each key: minus the integral of the wind (linear
    between keys, metres a second) over the seconds, and its slope per frame there (minus the key's wind over the
    frame rate). Keyed as a cubic Bezier with handles a third of the way along each side at those slopes, it is the
    integral exactly (a quadratic between keys), and extended linearly at the first and last keys' winds."""
    result, position = [], 0.0
    for index, (frame, sky, _r) in enumerate(keys):
        if index:
            previous_frame, previous, _p = keys[index - 1]
            position += (previous["wind"] + sky["wind"]) / 2.0 * (frame - previous_frame) / fps
        result.append((frame, -position, -sky["wind"] / fps))
    return result
