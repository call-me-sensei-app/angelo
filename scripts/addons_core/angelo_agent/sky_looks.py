# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Weather looks for Sky and Sun (doc/angelo/sky_atmosphere.rst, "Looks"), pure Python: no Blender.

A look is a named weather: cloud cover and the deck's height, haze or fog by visibility and layer height, and the
air's aerosols (the Sky Texture's aerosol density: 1 is Blender's default, urban air; less is cleaner, bluer air with a
smaller bright ring round the sun; more is whiter, dustier air). It never sets the place or the time, so any look goes
with any moment and place. Each value is a weather-report quantity stated here, not fitted to a scene. The request's
own fields win group by group: stating clouds (or the deck's height) replaces the look's clouds, stating haze,
visibility or the layer's height replaces its haze, stating aerosols its aerosols.
"""

from . import read_only

# name: fields of a sky_spec request.
LOOKS = {
    "CLEAR": {"clouds": "CLEAR", "haze": "LIGHT"},
    "CRISP": {"clouds": "FEW", "visibility": 60.0, "haze_height": 1000.0, "aerosols": 0.3},   # After rain.
    "FAIR": {"clouds": "FEW", "haze": "LIGHT"},                                               # Fair-weather cumulus.
    "PARTLY_CLOUDY": {"clouds": "SCATTERED", "haze": "LIGHT"},
    "OVERCAST": {"clouds": "OVERCAST", "cloud_altitude": 1000.0, "haze": "HAZY"},              # Low stratus deck.
    "SUMMER_HAZE": {"clouds": "FEW", "haze": "HAZY", "aerosols": 3.0},                       # Humid, milky air.
    "DUST": {"clouds": "CLEAR", "visibility": 4.0, "haze_height": 2000.0, "aerosols": 8.0},  # Desert dust.
    "MORNING_MIST": {"clouds": "CLEAR", "haze": "MIST"},
    "FOG": {"clouds": "BROKEN", "cloud_altitude": 1500.0, "haze": "FOG"},
    "STORM": {"clouds": "OVERCAST", "cloud_altitude": 800.0, "visibility": 3.0, "haze_height": 800.0,
              "aerosols": 2.0},
    "WHITEOUT": {"clouds": "OVERCAST", "cloud_altitude": 250.0, "visibility": 0.12, "haze_height": 180.0,
                 "aerosols": 6.0},
}
LOOK_ORDER = ("CLEAR", "CRISP", "FAIR", "PARTLY_CLOUDY", "OVERCAST", "SUMMER_HAZE", "DUST", "MORNING_MIST", "FOG",
              "STORM", "WHITEOUT")
# A request field stated replaces the look's whole group.
GROUPS = (("clouds", "cloud_altitude"), ("haze", "visibility", "haze_height"), ("aerosols",))


def expand(request, error):
    """``request`` with its ``look`` (if any) spelled out underneath its own fields; ``error`` is the refusal class."""
    if "look" not in request:
        return request
    look = request["look"]
    if look == "NONE":   # Stated: no look (a key that drops its defaults' look).
        return {key: value for key, value in request.items() if key != "look"}
    if not isinstance(look, str) or look not in LOOKS:
        raise error("look is one of %s" % ", ".join(LOOK_ORDER))
    result = {key: value for key, value in request.items() if key != "look"}
    for group in GROUPS:
        if not any(key in request for key in group):
            result.update({key: LOOKS[look][key] for key in group if key in LOOKS[look]})
    return result


read_only.seal(globals(), "LOOKS")
