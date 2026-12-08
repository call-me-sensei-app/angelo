# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Sky and Sun through the day (doc/angelo/sky_atmosphere.rst, "Through the day"), pure Python: no Blender.

``animate`` in a request runs the sky from its time (or moment) to ``to`` (a time or a moment, later the same day)
over the scene frames ``frames`` ([first, last]): ``samples`` resolves the sky every ``step`` minutes (default 10,
and always the last minute), each mapped to a frame linearly in time. ``sky_system`` keys the sun, the moon, the
night and the moonlight at those frames with linear interpolation, the rotation unwrapped so a key never turns the
long way round. Ten minutes of sun is under 2.5 degrees of arc, so straight lines between keys stay within about a
hundredth of a degree of the true path.
"""

import datetime as _dt
import math

from . import sky_spec

MAX_SAMPLES = 1500   # One a minute over a whole day, at most.


def parse(value):
    """``{"to", "frames": [first, last], "step"}`` checked; SkyError otherwise."""
    if not isinstance(value, dict) or set(value) - {"to", "frames", "step"} or "to" not in value \
            or "frames" not in value:
        raise sky_spec.SkyError('animate is {"to": time or moment, "frames": [first, last], "step": minutes}')
    frames = value["frames"]
    if not (isinstance(frames, (list, tuple)) and len(frames) == 2 and all(isinstance(f, int) and not isinstance(
            f, bool) for f in frames) and frames[0] < frames[1]):
        raise sky_spec.SkyError("animate frames are two whole frame numbers, the first before the last")
    step = value.get("step", 10)
    if isinstance(step, bool) or not isinstance(step, (int, float)) or not 1 <= step <= 120:
        raise sky_spec.SkyError("animate step is 1 to 120 minutes")
    return {"to": value["to"], "frames": list(frames), "step": float(step)}


def samples(request, today=None):
    """``[(frame, sky)]`` from the request's time to ``animate.to``; the first is the request's own sky."""
    animate = parse(request["animate"])
    base = {key: value for key, value in request.items() if key != "animate"}
    if "sun" in base:
        raise sky_spec.SkyError("animate runs a place's day: give a place and a time or moment, not sun")
    start = sky_spec.resolve(base, today=today)
    end_request = {key: value for key, value in base.items() if key not in ("time", "moment")}
    end_request.update({"moment": animate["to"]} if animate["to"] in sky_spec.MOMENTS else {"time": animate["to"]})
    end = sky_spec.resolve(end_request, today=today)
    # In instants, never clock labels: a run may start before the date's midnight (MIDNIGHT is the sun's lowest as the
    # date begins, the previous evening's clock east of its zone's meridian) and still be later than it starts.
    t0, t1 = (_dt.datetime.fromisoformat(sky["utc"]) for sky in (start, end))
    span = (t1 - t0).total_seconds() / 60.0
    if span <= 0:
        raise sky_spec.SkyError("animate ends later than it starts (%s to %s)" % (start["time"], end["time"]))
    count = int(math.ceil(span / animate["step"]))
    if count + 1 > MAX_SAMPLES:
        raise sky_spec.SkyError("animate takes at most %d steps; make step longer" % MAX_SAMPLES)
    from . import sky_keys
    f0, f1 = animate["frames"]
    result = []
    for index in range(count + 1):
        minute = min(span, index * animate["step"])
        if index == 0 or minute >= span:
            sky = start if index == 0 else end
        else:   # The place's sun and moon at that instant (sky_keys.between: same place, its clock moving).
            sky = sky_keys.between(start, end, minute / span, base, end_request)
            sky.update(_clock(start, t0 + _dt.timedelta(minutes=minute)))
        result.append((f0 + (f1 - f0) * minute / span, sky))
    return result


def _clock(start, utc):
    """The place's clock at instant ``utc``: ``time``, ``local_date`` and ``utc_offset``, from its time zone where the
    platform has one (daylight saving changing within the run included), else the start's offset."""
    offset = start["utc_offset"]
    if start.get("timezone") and start.get("offset_from") == "timezone":   # No tz database: the start's offset.
        offset = sky_spec.zone_offset(start["timezone"], utc, offset)
    # The nearest minute, the clock and its date from it together (as ``sky_spec.resolve`` labels a moment).
    local = (utc + _dt.timedelta(hours=offset, seconds=30)).replace(second=0, microsecond=0)
    return {"time": "%02d:%02d" % (local.hour, local.minute), "local_date": local.date().isoformat(),
            "utc_offset": offset}


def unwrap(angles):
    """Radians made continuous: each differs from the one before by less than pi."""
    out = []
    for angle in angles:
        if out:
            angle += 2 * math.pi * round((out[-1] - angle) / (2 * math.pi))
        out.append(angle)
    return out
