# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Frame-change cost of a layered Action, for an A/B against a build without animation layers
(doc/angelo/animation_layers.rst, "Cost"). Run inside the app:

    Angelo --background --factory-startup --python tests/python/angelo_agent/anim_layers_bench.py -- LAYERS OUT.json

A 60-bone armature keyed on location, quaternion rotation and scale (10 channels a bone, 3 keys each) in LAYERS
layers (Offset at 0.5 above the first; a build without layers takes 1). After a warm-up pass, 10 passes of 24 frame
changes; writes each pass's mean milliseconds per frame change.
"""

import json
import sys
import time

import bpy

layers, out = int(sys.argv[sys.argv.index("--") + 1]), sys.argv[sys.argv.index("--") + 2]
bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
data = bpy.data.armatures.new("Rig")
rig = bpy.data.objects.new("Rig", data)
scene.collection.objects.link(rig)
bpy.context.view_layer.objects.active = rig
bpy.ops.object.mode_set(mode="EDIT")
for index in range(60):
    bone = data.edit_bones.new("b%02d" % index)
    bone.head, bone.tail = (index * 0.1, 0, 0), (index * 0.1, 0, 0.1)
bpy.ops.object.mode_set(mode="OBJECT")
rig.animation_data_create()
action = bpy.data.actions.new("RigAction")
rig.animation_data.action = action
slot = rig.animation_data.action_slot or action.slots.new('OBJECT', "Rig")
rig.animation_data.action_slot = slot
for layer_index in range(layers):
    layer = action.layers.new("L%d" % layer_index)
    if layer_index:
        layer.mix_mode, layer.influence = 'OFFSET', 0.5
    bag = layer.strips.new(type='KEYFRAME').channelbag(slot, ensure=True)
    for index in range(60):
        for path, size in (("location", 3), ("rotation_quaternion", 4), ("scale", 3)):
            for element in range(size):
                curve = bag.fcurves.new('pose.bones["b%02d"].%s' % (index, path), index=element)
                for frame in (1, 12, 24):
                    curve.keyframe_points.insert(frame, (1.0 if path != "location" else 0.0) + 0.01 * frame)
for frame in range(1, 25):
    scene.frame_set(frame)
passes = []
for _ in range(10):
    start = time.perf_counter()
    for frame in range(1, 25):
        scene.frame_set(frame)
    passes.append((time.perf_counter() - start) / 24 * 1000)
open(out, "w").write(json.dumps({"layers": layers, "ms": passes}))
