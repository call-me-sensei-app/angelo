# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The review rounds' cases for test_blender_look_legacy_camera, as rows: in each, Take Off and Apply over a look
saved before the look marked its pieces write no camera df60630 would not write, and keep every node df60630 kept."""

import json

import bpy

from angelo_agent import look_nodes, look_system
from look_legacy_fixture import (VINTAGE_BLADES, add_camera, camera_state, fresh, legacy_look, other_state,
                                 renamed, scene_state)

check = None   # Set by run(): the suite's check(name, passed, detail).


def regression_rows():
    """Review cases r1-r6 raised, as rows: which camera Take Off writes is df60630's rule in each."""
    scene = fresh()   # Outliner Remap Users: the look camera's data consolidated into another camera's.
    look_camera = add_camera(scene, "Camera")
    legacy_look(scene, look_camera)
    other = add_camera(scene, "Camera.B", blades=VINTAGE_BLADES)
    old = look_camera.data
    old.user_remap(other.data)
    before = camera_state(other)
    receipt = look_system.apply(scene, other, "CLEAN")
    check("row_remap_users_writes_no_camera", camera_state(other) == before, {"receipt": receipt})
    scene = fresh()   # One camera in two scenes, a legacy look in each, renamed: Take Off in one writes no camera.
    look_camera = add_camera(scene, "Camera")
    legacy_look(scene, look_camera)
    second = bpy.data.scenes.new("Second")
    second.collection.objects.link(look_camera)
    second[look_system.STATE] = scene[look_system.STATE]
    renamed(scene, look_camera)
    bpy.context.view_layer.update()
    before = camera_state(look_camera)
    receipt = look_system.apply(scene, look_camera, "CLEAN")
    check("row_shared_renamed_writes_no_camera", camera_state(look_camera) == before, {"receipt": receipt})
    scene = fresh()   # The agent naming the look's camera after it moved to another scene only.
    look_camera = add_camera(scene, "Camera")
    legacy_look(scene, look_camera)
    away = bpy.data.scenes.new("Away")
    away.collection.objects.link(look_camera)
    scene.collection.objects.unlink(look_camera)
    scene.camera = add_camera(scene, "Camera.B", blades=VINTAGE_BLADES)
    if not hasattr(bpy.types, "ANGELO_OT_camera_look"):
        from angelo_agent import look_ui
        look_ui.register()
    bpy.context.view_layer.update()
    before = camera_state(look_camera)
    result = bpy.ops.angelo.camera_look("EXEC_DEFAULT", preset="CLEAN", camera="Camera")
    check("row_operator_named_camera_elsewhere_writes_no_camera", camera_state(look_camera) == before,
          {"result": sorted(result), "after": camera_state(look_camera)})


def r8_rows():
    """Review round 8's cases, each as df60630 leaves it."""
    scene = fresh()   # A relabelled legacy node after a camera rename: kept.
    look_camera = add_camera(scene, "Camera")
    legacy_look(scene, look_camera)
    scene.compositing_node_group.nodes[look_nodes.NODE_NAME].label = "My grade"
    renamed(scene, look_camera)
    receipt = look_system.apply(scene, look_camera, "CLEAN")
    check("row_relabelled_after_rename_kept", scene_state(scene)["look_nodes"] == [look_nodes.NODE_NAME],
          {"receipt": receipt})
    scene = fresh()   # Renamed, a new camera given the old name: Apply over it refuses, the new camera untouched.
    look_camera = add_camera(scene, "Camera")
    legacy_look(scene, look_camera)
    renamed(scene, look_camera)
    newcomer = add_camera(scene, "Camera", blades=VINTAGE_BLADES)
    try:
        look_system.apply(scene, newcomer, "NOIR")
        refused = False
    except look_system.LookError:
        refused = True
    check("row_apply_over_reused_name_refused", refused and camera_state(newcomer) == other_state(), {})
    scene = fresh()   # A camera-only legacy look (no node): a new look on another camera goes on, one node.
    look_camera = add_camera(scene, "Camera")
    look_system.apply(scene, look_camera, "CLEAN", breathing=0.15)
    for key in (look_system.LENS_DRIVER, look_system.OWNER, "angelo_look_writes"):
        look_camera.data.pop(key, None)
    scene[look_system.STATE] = json.dumps({"preset": "CLEAN", "stages": {}, "camera": "Camera", "breathing": 0.15,
                                           "aperture": [7, 0.0, 1.3]})
    other = add_camera(scene, "Camera.B", blades=VINTAGE_BLADES)
    look_system.apply(scene, other, "NOIR")
    check("row_camera_only_switch_applies", scene_state(scene)["look_nodes"] == [look_nodes.NODE_NAME], {})


def r10_rows():
    """Review round 10's cases."""
    scene = fresh()   # Empty camera targets (camera deleted, file reopened) and a relabelled node: kept.
    legacy_look(scene, add_camera(scene, "Camera"))
    other = add_camera(scene, "Camera.B", blades=VINTAGE_BLADES)
    scene.compositing_node_group.nodes[look_nodes.NODE_NAME].label = "My grade"
    bpy.data.objects.remove(bpy.data.objects["Camera"])
    bpy.data.cameras.remove(bpy.data.cameras["Camera"])
    receipt = look_system.apply(scene, other, "CLEAN")
    check("row_empty_targets_relabelled_kept", scene_state(scene)["look_nodes"] == [look_nodes.NODE_NAME],
          {"receipt": receipt})


def r11_rows():
    """Review round 11's current-graph case: a node moved inside the look's group, the camera renamed: kept."""
    scene = fresh()
    look_camera = add_camera(scene, "Camera")
    legacy_look(scene, look_camera)
    inner = scene.compositing_node_group.nodes[look_nodes.NODE_NAME].node_tree.nodes
    next(n for n in inner if n.bl_idname not in {"NodeGroupInput", "NodeGroupOutput"}).location.y += 80.0
    renamed(scene, look_camera)
    receipt = look_system.apply(scene, look_camera, "CLEAN")
    check("row_inner_moved_after_rename_kept", scene_state(scene)["look_nodes"] == [look_nodes.NODE_NAME],
          {"receipt": receipt})
    scene = fresh()   # The current graph's group renamed by the person, the camera renamed: kept.
    look_camera = add_camera(scene, "Camera")
    legacy_look(scene, look_camera)
    scene.compositing_node_group.nodes[look_nodes.NODE_NAME].node_tree.name = "Angelo Look - Night"
    renamed(scene, look_camera)
    receipt = look_system.apply(scene, look_camera, "CLEAN")
    check("row_group_renamed_after_rename_kept", scene_state(scene)["look_nodes"] == [look_nodes.NODE_NAME],
          {"receipt": receipt})


def run(suite_check):
    global check
    check = suite_check
    for rows in (regression_rows, r8_rows, r10_rows, r11_rows):
        try:
            rows()
        except Exception:   # noqa: BLE001
            import traceback
            check("%s_ran" % rows.__name__, False, traceback.format_exc())
