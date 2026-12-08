# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""One-shot test ``oneshot-detail-set``: a bolt set into a dome, its shading kept smooth (held out).

Written before any live run and never used while Insert Detail was built (its suites use a tank, a slab, vents and a
ring): a smooth 32 x 16 sphere and a hexagonal bolt head placed on it (``bevel_scenes``). The checks
(``oneshot_bevel_checks.set_in``): no separate Bolt left visible, the Dome one closed piece, its volume grown by about
the bolt's part above the surface, the bolt standing out of it, and the Dome's shading around the seam still radial
within 3 degrees.
"""

import bevel_scenes
import oneshot_minis as minis
from oneshot_minis import CAMERAS, FINAL_STILL, FINAL_VIEW, FRAME, LIMITS, SUBJECT  # noqa: F401

ID = "oneshot_detail_set"
TITLE = "A bolt set into a dome, its shading kept smooth"
GROUND_TRUTH = "stand-in"
START = bevel_scenes.START
NAMES = ("Dome", "Bolt")
PROMPT = ("There is a 'Dome' at y = -3 m with a hexagonal 'Bolt' placed on its surface. Set the bolt into the dome so it "
          "becomes part of the Dome itself (one object, no separate Bolt left), and keep the Dome's smooth shading "
          "around it.")
CHECKS = [
    {"kind": "set_in", "target": {"name": "Dome"}, "detail": "Bolt", "centre": list(bevel_scenes.DOME_CENTRE),
     "radius": bevel_scenes.DOME_RADIUS, "direction": list(bevel_scenes.BOLT_DIRECTION),
     "height": bevel_scenes.BOLT_HEIGHT - bevel_scenes.BOLT_SINK, "detail_volume": bevel_scenes.bolt_volume(), "near": 0.25, "on": 0.01,
     "max_degrees": 3.0, "volume_range": [0.4, 2.0],
     "label": "the bolt is part of the Dome, which stays closed and keeps its smooth shading round the bolt"},
]
TURNS = minis.turn(TITLE, PROMPT, CHECKS)
# What the grade reads (eval_leaks): the two fixture objects together, or the bolt's placement on the dome; and an
# Insert Detail call naming the fixture's bolt.
ANSWERS = {("oneshot-detail-set", "brief"): [NAMES, ({"vector": bevel_scenes.BOLT_DIRECTION, "tol": 0.01},)]}
ANSWER_PARAMS = {("oneshot-detail-set", "brief"): ({"detail": "Bolt"},)}


def _start(bpy):
    bevel_scenes.dome(bpy)
    bevel_scenes.bolt(bpy)


def make_start(bpy, folder):
    return bevel_scenes.make_start(bpy, folder, _start, NAMES)


def setup(bpy, scene, path, sha256):
    return bevel_scenes.setup(bpy, scene, path, sha256, NAMES)


def build_turn(bpy, turn_id):
    """Stand-in answer, as a skilled person does it in stock Blender: an exact Boolean union applied, then the old
    dome's normals transferred onto the dome's own faces (Data Transfer from a hidden copy, restricted by a vertex group
    to the vertices on the old surface), and the Bolt removed."""
    if turn_id != "brief":
        raise KeyError(turn_id)
    from mathutils import Vector
    dome, bolt = bpy.data.objects["Dome"], bpy.data.objects["Bolt"]
    source = dome.copy()
    source.data = dome.data.copy()
    source.name = "Dome Shading Source"
    bpy.context.scene.collection.objects.link(source)
    union = dome.modifiers.new("Union", 'BOOLEAN')
    union.operation, union.solver, union.object = 'UNION', 'EXACT', bolt
    _apply(bpy, dome, union)
    bpy.data.objects.remove(bolt)
    centre = Vector(bevel_scenes.DOME_CENTRE)
    group = dome.vertex_groups.new(name="Old Surface")
    on = [v.index for v in dome.data.vertices
          if abs((dome.matrix_world @ v.co - centre).length - bevel_scenes.DOME_RADIUS) < 0.01]
    group.add(on, 1.0, 'REPLACE')
    transfer = dome.modifiers.new("Keep Shading", 'DATA_TRANSFER')
    transfer.object, transfer.use_loop_data = source, True
    transfer.data_types_loops = {'CUSTOM_NORMAL'}
    transfer.loop_mapping = 'POLYINTERP_NEAREST'
    transfer.vertex_group = group.name
    _apply(bpy, dome, transfer)
    source.hide_set(True)
    source.hide_render = True
    bpy.context.view_layer.update()


def _apply(bpy, obj, modifier):
    with bpy.context.temp_override(object=obj, active_object=obj):
        bpy.ops.object.modifier_apply(modifier=modifier.name)


def build(bpy, upto=None):
    build_turn(bpy, "brief")
