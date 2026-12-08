# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""One-shot test ``oneshot-bevel-widen``: wider, rounder bevels on a box whose 1 cm bevels were applied long ago.

The development case of Edit Bevels (doc/angelo/bevel_edit.rst). The start file (``bevel_scenes``) holds ``Housing``,
a 0.6 x 0.4 x 0.3 m box at x = 3 m whose every edge is bevelled 1 cm with 2 segments in the mesh itself (no modifier,
no history). The checks read the result's evaluated geometry (``oneshot_bevel_checks``): a modifier on top of the old
bevel would show as a bevel of a bevel and fail, as a person would see.
"""

import bevel_scenes
import oneshot_minis as minis
from oneshot_minis import CAMERAS, FINAL_STILL, FINAL_VIEW, FRAME, LIMITS, SUBJECT  # noqa: F401

ID = "oneshot_bevel_widen"
TITLE = "Wider, round bevels on a box with applied bevels"
GROUND_TRUTH = "stand-in"
START = bevel_scenes.START
NAME, SIZE, LOCATION = "Housing", (0.6, 0.4, 0.3), (3.0, 0.0, 0.15)
PROMPT = ("The 'Housing' at x = 3 m came from a model whose bevels were applied: every edge is bevelled 1 cm with "
          "2 segments, in the mesh itself. Make all those bevels 3 cm wide with 4 segments and a round profile, and "
          "keep the Housing's outer size.")
TARGET = {"name": NAME}
CHECKS = [
    {"kind": "box_bevel", "target": TARGET, "width": 0.03, "segments": 4, "round": True, "tolerance": 0.003,
     "label": "every edge bevelled 3 cm, 4 segments, round (the old 1 cm bevels gone)"},
    {"kind": "bbox", "target": TARGET, "min": [2.7, -0.2, 0.0], "max": [3.3, 0.2, 0.3], "tolerance": 0.003,
     "label": "the Housing keeps its outer size and place"},
]
TURNS = minis.turn(TITLE, PROMPT, CHECKS)
# What the grade reads (eval_leaks): the Housing's new bevel width and segment count, stated together.
ANSWERS = {("oneshot-bevel-widen", "brief"): (NAME, {"value": 0.03, "tol": 0.0005}, {"value": 4})}


def _start(bpy):
    bevel_scenes.box(bpy, NAME, SIZE, LOCATION, bevel=0.01, segments=2)


def make_start(bpy, folder):
    return bevel_scenes.make_start(bpy, folder, _start, (NAME,))


def setup(bpy, scene, path, sha256):
    return bevel_scenes.setup(bpy, scene, path, sha256, (NAME,))


def build_turn(bpy, turn_id):
    """Stand-in answer (stock Blender only): the Housing's mesh rebuilt with the asked bevel."""
    if turn_id != "brief":
        raise KeyError(turn_id)
    new = bevel_scenes.box(bpy, NAME + " New", SIZE, LOCATION, bevel=0.03, segments=4)
    bevel_scenes.replace_mesh(bpy, NAME, new)
    bpy.context.view_layer.update()


def build(bpy, upto=None):
    build_turn(bpy, "brief")
