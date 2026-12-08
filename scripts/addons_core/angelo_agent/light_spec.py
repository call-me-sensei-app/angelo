# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Light Place, Light Rig and the light list's models (doc/angelo/light_tools.rst), pure Python: no Blender.

* **Placing by a point on a surface** (``place``): HIGHLIGHT puts the light on the mirror direction of the viewer's ray
  about the surface normal, so its reflection (the highlight) sits on the point as the viewer sees it; DIRECT puts it on
  the normal, facing the point square on; SHADOW puts it on the line from the point through the shadow caster, so the
  caster's shadow falls on the point. Each aims the light at what it lights.
* **Power for a stated irradiance** (``energy_for``): Blender gives point and spot lights in watts radiated in every
  direction (irradiance P / (4 pi d^2) on axis), area lights in watts from one face of a Lambertian emitter
  (P / (pi d^2) on axis for a source small against its distance) and sun lights directly in W/m^2. Moving a light
  keeps the light falling on its target when the power scales with the squared distance (``keep_irradiance``).
* **Rig roles** (``ROLES``): key, fill, rim, back and top around a subject as the camera sees it, by azimuth from the
  camera's side, elevation, stops against the key and the source's angular size (softness).
* **Stops**: one stop is twice the power.

Vectors are 3-tuples; angles are degrees unless a name says radians.
"""

import math

from . import read_only

MODES = ("HIGHLIGHT", "DIRECT", "SHADOW")
LIGHT_TYPES = ("AREA", "POINT", "SPOT", "SUN")
# role: (azimuth from the camera's side towards the light's side, degrees; elevation; stops against the key;
#        angular size of the source seen from the subject, degrees). The side (LEFT or RIGHT, as the camera sees it)
#        alone says which side of the camera the light is on: an azimuth never carries a side of its own.
ROLES = {
    "KEY": (40.0, 35.0, 0.0, 30.0),      # Rembrandt-like: the classic portrait and product key.
    "FILL": (55.0, 10.0, -1.5, 50.0),    # Opposite the key (its usual side is the key's other one), low and broad.
    "RIM": (145.0, 25.0, 0.5, 15.0),     # Behind and to one side: a bright edge along the silhouette.
    "BACK": (180.0, 50.0, 0.0, 20.0),    # Behind and above: separates the subject from the background.
    "TOP": (0.0, 85.0, -1.0, 60.0),      # From above: an overhead soft box.
}
ROLE_ORDER = ("KEY", "FILL", "RIM", "BACK", "TOP")
DEFAULT_SIDE = {"KEY": "RIGHT", "FILL": "LEFT", "RIM": "LEFT", "BACK": "RIGHT", "TOP": "RIGHT"}
KEY_IRRADIANCE = 3.0      # W/m^2 on the subject from the key: Blender's Sun at strength 3 renders a well-lit grey.
DISTANCE_FACTOR = 3.0     # A rig light sits this many subject radii from the subject's centre.
MIN_DISTANCE = 1e-3
TEMPERATURES = (1900, 2700, 3200, 4300, 5600, 6500, 8000)   # Kelvin: candle, household, tungsten, ... shade.


class LightError(ValueError):
    """A refusal. ``template`` (marked with ``n_``) and ``fields``: the message to show translated (``rpt_``); the
    error's own text is it filled in English, what the agent reads."""

    def __init__(self, message, code="VALIDATION", template=None, fields=None):
        self.code, self.template, self.fields = code, template, dict(fields or {})
        super().__init__(message)


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _add(a, b, k=1.0):
    return (a[0] + k * b[0], a[1] + k * b[1], a[2] + k * b[2])


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def normalized(v):
    length = math.sqrt(_dot(v, v))
    if length < 1e-12:
        raise LightError("a direction has no length")
    return (v[0] / length, v[1] / length, v[2] / length)


def reflect(direction, normal):
    """``direction`` mirrored about the plane with ``normal`` (both unit)."""
    return _add(direction, normal, -2.0 * _dot(direction, normal))


def place(mode, point, normal, distance, viewer=None, caster=None):
    """``(location, target)`` for a light ``distance`` from what it lights. HIGHLIGHT needs the viewer's position,
    SHADOW the caster's centre (the light then sits ``distance`` from the caster)."""
    if mode not in MODES:
        raise LightError("mode is one of %s" % ", ".join(MODES))
    if not distance > MIN_DISTANCE:
        raise LightError("distance is more than %g" % MIN_DISTANCE)
    normal = normalized(normal)
    if mode == "DIRECT":
        if viewer is not None and _dot(_sub(point, viewer), normal) > 0.0:   # A face seen from behind (a room's wall
            normal = (-normal[0], -normal[1], -normal[2])   # modelled outward, a one-sided ground): the viewer's side.
        return _add(point, normal, distance), tuple(point)
    if mode == "HIGHLIGHT":
        if viewer is None:
            raise LightError("a highlight is placed for a viewer: the camera or the view")
        towards = normalized(_sub(point, viewer))
        if _dot(towards, normal) > 0.0:   # The viewer sees the back of this face: mirror on the side it sees.
            normal = (-normal[0], -normal[1], -normal[2])
        return _add(point, reflect(towards, normal), distance), tuple(point)
    if caster is None:
        raise LightError("a shadow needs something to cast it: select the object first")
    away = _sub(caster, point)
    if _dot(away, away) < 1e-12:
        raise LightError("the shadow's point is the caster's centre: pick a point on the surface it should fall on")
    return _add(caster, normalized(away), distance), tuple(caster)


def aim_basis(location, target, up=(0.0, 0.0, 1.0)):
    """The light's axes (x, y, z) as columns with -z towards ``target`` and y as near ``up`` as it can be."""
    z = normalized(_sub(location, target))   # A light shines along its -Z.
    if abs(_dot(z, up)) > 0.999:
        up = (0.0, 1.0, 0.0)
    x = normalized(_cross(up, z))
    return x, _cross(z, x), z


def energy_for(light_type, irradiance, distance):
    """The power (watts; a sun's strength in W/m^2) giving ``irradiance`` W/m^2 on axis at ``distance`` metres."""
    if light_type == "SUN":
        return irradiance
    if light_type == "AREA":
        return irradiance * math.pi * distance * distance
    if light_type in {"POINT", "SPOT"}:
        return irradiance * 4.0 * math.pi * distance * distance
    raise LightError("light type is one of %s" % ", ".join(LIGHT_TYPES))


def irradiance_of(light_type, energy, distance):
    """``energy_for``'s inverse: the on-axis irradiance at ``distance``."""
    return energy / energy_for(light_type, 1.0, distance) if light_type != "SUN" else energy


def keep_irradiance(energy, old_distance, new_distance):
    """The power that keeps the light on the target the same after a move (inverse square)."""
    return energy * (new_distance / old_distance) ** 2


def stops(energy, count):
    return energy * 2.0 ** count


def size_for(angle, distance):
    """A source's width seen at ``angle`` degrees from ``distance`` away."""
    return 2.0 * distance * math.tan(math.radians(angle) / 2.0)


def rig_location(role, side, centre, radius, camera, distance=None):
    """``(location, distance)`` for ``role`` around a subject at ``centre`` with bounding radius ``radius``, seen from
    ``camera`` (a position). Azimuth turns about the world's up axis from the camera's side of the subject."""
    if role not in ROLES:
        raise LightError("role is one of %s" % ", ".join(ROLE_ORDER))
    if side not in {"LEFT", "RIGHT"}:
        raise LightError("side is LEFT or RIGHT, as the camera sees it")
    azimuth, elevation, _stops, _angle = ROLES[role]
    if side == "LEFT":
        azimuth = -azimuth
    distance = distance or max(radius * DISTANCE_FACTOR, MIN_DISTANCE * 10)
    toward_camera = _sub(camera, centre)
    flat = (toward_camera[0], toward_camera[1], 0.0)
    if _dot(flat, flat) < 1e-12:   # Camera straight above: take its side as -Y.
        flat = (0.0, -1.0, 0.0)
    front = normalized(flat)
    right = (-front[1], front[0], 0.0)   # The camera's right: its view direction (-front) x up.
    a, e = math.radians(azimuth), math.radians(elevation)
    horizontal = _add((front[0] * math.cos(a), front[1] * math.cos(a), 0.0), right, math.sin(a))
    direction = (horizontal[0] * math.cos(e), horizontal[1] * math.cos(e), math.sin(e))
    return _add(centre, direction, distance), distance


def rig_light(role, side, centre, radius, camera, key_irradiance=KEY_IRRADIANCE, light_type="AREA", distance=None):
    """Everything one rig light needs: ``{"role", "side", "location", "target", "distance", "energy", "size",
    "light_type", "irradiance"}``."""
    if not key_irradiance > 0:
        raise LightError("key_irradiance is more than 0 W/m^2")
    location, distance = rig_location(role, side, centre, radius, camera, distance)
    _azimuth, _elevation, role_stops, angle = ROLES[role]
    irradiance = key_irradiance * 2.0 ** role_stops
    return {"role": role, "side": side, "location": location, "target": tuple(centre), "distance": distance,
            "energy": energy_for(light_type, irradiance, distance), "size": size_for(angle, distance),
            "light_type": light_type, "irradiance": irradiance}


# The functions above read these as registered, read only (read_only.seal).
read_only.seal(globals(), "ROLES", "DEFAULT_SIDE")
