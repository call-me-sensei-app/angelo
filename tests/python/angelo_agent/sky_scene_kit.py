# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Sky and Sun scene-data suites' shared scene and readers (test_blender_sky_scene_data and
test_blender_sky_scene_users, split by the 500-line rule): the person's own World, what a sky made, a scene's snapshot,
a disk round trip and a scene copy. Runs inside Blender."""

import bpy

import sky_light_scenes as sl
from angelo_agent import sky_nodes, sky_system

NIGHT = {"place": {"city": "New York"}, "date": "2026-03-03", "time": "23:00", "haze": "FOG"}   # Moon and haze.
DAY = {"place": {"city": "Cape Town"}, "date": "2026-12-21", "moment": "NOON"}
COLOR, STRENGTH = (0.21, 0.32, 0.43, 1.0), 1.7


def own_world(scene, name="Studio Grey"):
    """The person's World: one user (this scene), no Fake User, its own nodes and a marked node."""
    world = bpy.data.worlds.new(name)
    world.use_nodes = True
    background = world.node_tree.nodes["Background"]
    background.inputs["Color"].default_value, background.inputs["Strength"].default_value = COLOR, STRENGTH
    world.node_tree.nodes.new("ShaderNodeValue").name = "Person's Mark"
    world.use_fake_user = False
    scene.world = world
    return world


def is_own(world, name="Studio Grey"):
    if world is None or world.name != name or world.node_tree is None:
        return False
    background = world.node_tree.nodes.get("Background")
    return (background is not None and "Person's Mark" in world.node_tree.nodes
            and all(abs(a - b) < 1e-6 for a, b in zip(background.inputs["Color"].default_value, COLOR))
            and abs(background.inputs["Strength"].default_value - STRENGTH) < 1e-6)


def made():
    """Every datablock a sky made, by kind."""
    return {"worlds": sorted(w.name for w in bpy.data.worlds if sky_system.OWNER in w),
            "objects": sorted(o.name for o in bpy.data.objects if sky_system.OWNER in o)}


def sun(scene):
    node = scene.world.node_tree.nodes.get(sky_nodes.SKY_NODE) if scene.world and scene.world.node_tree else None
    return round(node.sun_elevation, 6) if node is not None else None


def groups(world):
    """Each group node of ``world``: (node, its group's name, how many nodes the group holds)."""
    tree = world.node_tree if world is not None else None
    return sorted((n.name, n.node_tree.name if n.node_tree else None, len(n.node_tree.nodes) if n.node_tree else 0)
                  for n in (tree.nodes if tree is not None else ()) if n.type == "GROUP")


def snapshot(scene):
    """What another scene must never change: its World, that World's sun and node groups, its haze and moon, and their
    links."""
    facts = sky_system.facts(scene)
    return {"world": scene.world and scene.world.name, "sun": sun(scene), "applied": facts["applied"],
            "groups": groups(scene.world),
            "haze": (facts["haze"] or {}).get("object"), "moon": (facts["moon_light"] or {}).get("object"),
            "objects": sorted(o.name for o in scene.objects)}


def reopen(name):
    path = str(sl.OUT / name)
    bpy.ops.wm.save_as_mainfile(filepath=path)
    bpy.ops.wm.open_mainfile(filepath=path)
    return bpy.context.scene


def copy(scene, kind):
    names = {s.name for s in bpy.data.scenes}
    with bpy.context.temp_override(scene=scene):
        bpy.ops.scene.new(type=kind)
    return next(s for s in bpy.data.scenes if s.name not in names)


def nothing_made():
    return made() == {"worlds": [], "objects": []}


def picked(name):
    """A World the person adds and picks through Lights' World row: one user once picked, no Fake User."""
    world = bpy.data.worlds.new(name)
    world.use_fake_user = False
    return world
