# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fixtures for test_blender_look_legacy_camera: scenes and cameras, a legacy look (a current look stripped to the
record 2.1.0 wrote: no token, marks or ledger), where its camera goes, and the states compared."""

import json

import bpy

from angelo_agent import look_nodes, look_system

THEIRS = (7, 1.3)   # The person's bokeh before the look (Vintage writes other blades).
VINTAGE_BLADES = 6   # What Vintage writes: another camera holding exactly this shows a wrong restore.


def fresh():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.resolution_x, scene.render.resolution_y = 64, 36
    return scene


def add_camera(scene, name, active=True, blades=THEIRS[0]):
    camera = bpy.data.objects.new(name, bpy.data.cameras.new(name))
    scene.collection.objects.link(camera)
    if active:
        scene.camera = camera
    camera.data.lens = 40.0
    camera.data.dof.focus_distance = 3.0
    camera.data.dof.aperture_blades, camera.data.dof.aperture_ratio = blades, THEIRS[1]
    return camera


def other_state(blades=VINTAGE_BLADES):
    """Another camera as add_camera(blades=...) made it, untouched."""
    return {"lens": 40.0, "drivers": [], "bokeh": (blades, THEIRS[1]), "marks": []}


def legacy_look(scene, camera, preset="VINTAGE"):
    """A look as 2.1.0 saved it: no token, marks or ledger, the node named NODE_NAME, the record's bokeh and white
    balance snapshots and the camera's name."""
    look_system.apply(scene, camera, preset, breathing=0.15)
    state = json.loads(scene[look_system.STATE])
    for key in (look_system.LENS_DRIVER, look_system.OWNER, "angelo_look_writes"):
        camera.data.pop(key, None)
    ours = next(n for n in scene.compositing_node_group.nodes if n.get(look_nodes.MARK))
    ours.pop(look_nodes.MARK), ours.node_tree.pop(look_nodes.MARK)
    was = {key: item["was"] for key, item in state["writes"].items()}
    record = {"preset": preset, "stages": state["stages"], "camera": camera.name, "breathing": 0.15,
              "aperture": [was.get("dof.aperture_blades", 7), 0.0, was.get("dof.aperture_ratio", 1.3)]}
    if "view.use_white_balance" in was:
        record["white_balance"] = [was["view.use_white_balance"], was["view.white_balance_temperature"],
                                   was["view.white_balance_tint"]]
    scene[look_system.STATE] = json.dumps(record)


def alive(block):
    try:
        return block is not None and block.name is not None
    except ReferenceError:   # Removed from the file.
        return False


def camera_state(camera):
    return data_state(camera.data) if alive(camera) else None


def data_state(data):
    if not alive(data):
        return None
    drivers = [d.data_path for d in (data.animation_data.drivers if data.animation_data else ())]
    marks = sorted(k for k in data.keys() if k.startswith("angelo_look_lens"))
    return {"lens": round(data.lens, 4), "drivers": drivers,
            "bokeh": (data.dof.aperture_blades, round(data.dof.aperture_ratio, 4)), "marks": marks}


def scene_state(scene):
    group = scene.compositing_node_group
    nodes = sorted(n.name for n in group.nodes if n.name.startswith(look_nodes.NODE_NAME)) if group else []
    view = scene.view_settings
    return {"look_nodes": nodes, "white": [view.use_white_balance, round(view.white_balance_temperature, 2),
                                           round(view.white_balance_tint, 2)],
            "record": look_system.STATE in scene}


Host = type("Host", (), {"window": lambda self: None, "redraw": lambda self: None, "close": lambda self, why: None})


def renamed(scene, camera):
    camera.name, camera.data.name = "Hero", "Hero Data"
    return camera


def other_camera(scene, camera):
    return add_camera(scene, "Camera.B", blades=VINTAGE_BLADES)


def deleted(scene, camera):
    other = add_camera(scene, "Camera.B", blades=VINTAGE_BLADES)
    camera.data.use_fake_user = True   # Its data kept (a fake user, or Undo): the look's driver on it must go.
    bpy.data.objects.remove(camera)
    return other


def elsewhere(scene, camera):
    """The look's camera now only in another scene; the scene's camera is another."""
    other_scene = bpy.data.scenes.new("Other")
    other_scene.collection.objects.link(camera)
    scene.collection.objects.unlink(camera)
    return add_camera(scene, "Camera.B", blades=VINTAGE_BLADES)
