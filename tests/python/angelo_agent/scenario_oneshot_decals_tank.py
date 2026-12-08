# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""One-shot test ``oneshot-decals-tank``: a tank with a sign facing the camera and a ring of rivets (held out).

Written before any run and never used while decals were built: a curved surface the agent makes itself, a sign that
must face the factory camera, and eight small overlays round the tank's middle (their bearings must go most of the
way round). Overlays are found by geometry (``oneshot_decal_checks``); the factory scene is kept.
"""

import oneshot_minis as minis
import scenario_oneshot_decals as decals
from oneshot_minis import CAMERAS, FINAL_STILL, FINAL_VIEW, FRAME, GROUND_TRUTH, SUBJECT  # noqa: F401

ID = "oneshot_decals_tank"
TITLE = "A tank with a high-voltage sign and a ring of rivets"
LIMITS = decals.LIMITS
PROMPT = ("Add a cylinder tank 1 m across and 2 m tall, standing on the ground at x = 3 m, y = 0. Put a high-voltage "
          "warning sign on the side that faces the camera, and a ring of eight rivets around the tank halfway up.")
TANK = {"near": [3.0, 0.0, 1.0]}
TOWARD_CAMERA = [minis.FACTORY_CAMERA[0] - 3.0, minis.FACTORY_CAMERA[1], minis.FACTORY_CAMERA[2] - 1.0]
CHECKS = [
    {"kind": "host_size", "host": TANK, "size": [1.0, 1.0, 2.0], "bottom": 0.0, "tolerance": 0.08,
     "label": "a tank 1 m across and 2 m tall standing on the ground at x = 3 m"},
    {"kind": "overlays", "host": TANK, "look": "colour", "facing": [TOWARD_CAMERA, 50.0], "count": [1, 4],
     "label": "a sign on the side that faces the camera"},
    {"kind": "overlays", "host": TANK, "max_size": 0.2, "height": [0.8, 1.2], "count": [8, 8], "spread_deg": 300.0,
     "label": "eight rivets round the tank halfway up"},
]
TURNS = minis.turn(TITLE, PROMPT, CHECKS)
# What would answer it (eval_leaks, benchmark integrity), together never in one entry the model reads: the graded tank
# by value, however written (reviews of d8fad66c626 and b84e839c987; coordinator ruling: values, not spellings). Its
# size: 1 m across (a radius or scale of 0.5, a diameter of 1, its dimensions in any order); its height 2 m (or the
# default cylinder's, 2 m); and where it stands, around the grade's probe (3, 0, 1): any centre within the widest
# passing radius, as a vector, an x and y pair, or coordinates assigned one at a time.
# The request's own words state all three ("1 m", "2 m", "x = 3 m"). The count of eight and the ring are left out: every
# complete answer states these three, and each part added would only narrow what the scan catches.
_SIZE = {"vector": (1.0, 1.0, 2.0), "tol": 0.08, "any_order": True}
_SCALE = {"vector": (0.5, 0.5, 1.0), "tol": 0.04}
# Where it stands: any centre within the widest passing radius (0.54 m: 1.08 m across) of the probe, at any height.
_AT = (0.55, 0.55, 1.0)
_WHERE = ({"vector": (3.0, 0.0, 1.0), "tol": _AT}, {"vector": (3.0, 0.0), "tol": _AT[:2]},
          {"vector": (3.0, 0.0), "tol": _AT[:2], "axes": ("x", "y"), "required": ("x",)})
# Or a cylinder sized in any way (radius, scale, dimensions) standing at its spot: the size by arithmetic across
# statements is no single value, the spot is (review of b0c9c65e20d).
ANSWERS = {("oneshot-decals-tank", "brief"): [
    (({"value": 0.5, "tol": 0.04}, {"value": 1.0, "tol": 0.08}, _SIZE, _SCALE),
     ({"value": 2.0, "tol": 0.16}, "primitive_cylinder_add", _SIZE, _SCALE), _WHERE),
    (("primitive_cylinder_add", "cylinder"), _WHERE, ("radius", "scale", "dimensions", "diameter"))]}


def build_turn(bpy, turn_id):
    """Stand-ins: the tank, a sign on its camera side, eight small patches round its middle."""
    import math
    import scenario_build_kit as kit
    if turn_id != "brief":
        raise KeyError(turn_id)
    segments, vertices, faces = 48, [], []
    for index in range(segments):
        angle = 2 * math.pi * index / segments
        for z in (0.0, 2.0):
            vertices.append((3.0 + 0.5 * math.cos(angle), 0.5 * math.sin(angle), z))
    for index in range(segments):
        a, b = 2 * index, 2 * ((index + 1) % segments)
        faces.append((a, b, b + 1, a + 1))
    faces += [tuple(range(0, 2 * segments, 2))[::-1], tuple(range(1, 2 * segments, 2))]
    kit.mesh_object(bpy, "Tank", vertices, faces)
    bearing = math.atan2(TOWARD_CAMERA[1], TOWARD_CAMERA[0])
    radius = 0.502
    sign = decals._overlay(bpy, "Sign", (0.3, 0.3), (3.0 + radius * math.cos(bearing), radius * math.sin(bearing), 1.4),
                           (math.pi / 2, 0.0, bearing + math.pi / 2), decals.sticker_material(bpy))
    sign.name = "Sign"
    rivet = decals.relief_material(bpy, "Stand-in Rivet")
    for index in range(8):
        angle = 2 * math.pi * index / 8
        decals._overlay(bpy, "Rivet %d" % index, (0.04, 0.04), (3.0 + radius * math.cos(angle), radius * math.sin(angle),
                                                                1.0), (math.pi / 2, 0.0, angle + math.pi / 2), rivet)
    bpy.context.view_layer.update()


def build(bpy, upto=None):
    build_turn(bpy, "brief")
