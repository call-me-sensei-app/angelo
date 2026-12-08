# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""One-shot test ``oneshot-bevel-remove``: sharp edges again on a bracket whose chamfers were applied (held out).

Written before any live run and never used while Edit Bevels was built: an L-shaped bracket (``bevel_scenes``), so
convex and concave edges both, every edge chamfered 8 mm in the mesh itself. The checks (``oneshot_bevel_checks``):
every face on an axis plane again, the sharp bracket's size and volume (a concave chamfer adds material, a convex one
removes it), nothing open.
"""

import bevel_scenes
import oneshot_minis as minis
from oneshot_minis import CAMERAS, FINAL_STILL, FINAL_VIEW, FRAME, LIMITS, SUBJECT  # noqa: F401

ID = "oneshot_bevel_remove"
TITLE = "Sharp edges again on a bracket with applied chamfers"
GROUND_TRUTH = "stand-in"
START = bevel_scenes.START
NAME, LOCATION = "Bracket", (-3.0, 0.0, 0.0)
PROMPT = ("The 'Bracket' at x = -3 m has every edge chamfered, and the chamfers are part of its mesh. Make all its "
          "edges sharp again, as if it had never been chamfered, keeping its size.")
TARGET = {"name": NAME}
SIZE = (0.5, bevel_scenes.L_DEPTH, 0.4)
CHECKS = [
    {"kind": "sharp_prism", "target": TARGET, "size": list(SIZE), "volume": bevel_scenes.l_volume(),
     "max_degrees": 1.0, "volume_share": 0.01, "tolerance": 0.002,
     "label": "no chamfer left: every face flat on an axis, the sharp bracket's size and volume"},
    {"kind": "bbox", "target": TARGET, "min": [-3.0, -0.15, 0.0], "max": [-2.5, 0.15, 0.4], "tolerance": 0.003,
     "label": "the Bracket stays where it was"},
]
TURNS = minis.turn(TITLE, PROMPT, CHECKS)
# What the grade reads (eval_leaks): the sharp bracket's size, stated together with its name.
ANSWERS = {("oneshot-bevel-remove", "brief"): (NAME, {"vector": SIZE, "tol": 0.003, "any_order": True})}


def _start(bpy):
    bevel_scenes.l_bracket(bpy, NAME, LOCATION, chamfer=0.008)


def make_start(bpy, folder):
    return bevel_scenes.make_start(bpy, folder, _start, (NAME,))


def setup(bpy, scene, path, sha256):
    return bevel_scenes.setup(bpy, scene, path, sha256, (NAME,))


def build_turn(bpy, turn_id):
    """Stand-in answer (stock Blender only): the Bracket's mesh rebuilt sharp."""
    if turn_id != "brief":
        raise KeyError(turn_id)
    bevel_scenes.replace_mesh(bpy, NAME, bevel_scenes.l_bracket(bpy, NAME + " New", LOCATION))
    bpy.context.view_layer.update()


def build(bpy, upto=None):
    build_turn(bpy, "brief")
