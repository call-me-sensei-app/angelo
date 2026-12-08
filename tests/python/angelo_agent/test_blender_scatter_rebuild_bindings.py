# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What Rebuild Scatter admits and what it carries over, in the background (doc/angelo/scatter.rst, "The system").

Each case on a fresh 2.1 group (``scatter_nodes_2_1``, as 2.1's builder makes it): an unlinked value changed and a
node muted are refused with nothing changed; every node renamed (as Blender names them in another interface
language) is admitted; a driver on another object reading an input is re-pathed and still reads it after the
rebuild, as is a key in an NLA strip; a driver reading an input today's group no longer has is refused; a distance
rule listing one object twice and an action with a fake user are admitted; a surface whose nodes make more candidate
points than a new scatter allows is refused.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import traceback
from pathlib import Path

import bpy

from angelo_agent import scatter_nodes, scatter_nodes_2_1, scatter_spec, scatter_system  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-scatter-rebuild-bindings"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = {"phase": "start", "success": False, "checks": {}, "details": {}, "facts": {}}
PATH = 'modifiers["%s"].properties.inputs.%s.value'


def check(name, passed, detail=""):
    REPORT["checks"][name] = bool(passed)
    REPORT["details"][name] = detail


def scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=20, y_subdivisions=20, size=10.0)
    ground = bpy.context.active_object
    ground.name = "Ground"
    bpy.ops.mesh.primitive_cone_add(radius1=0.2, depth=0.6, location=(0, 0, -30))
    cone = bpy.context.active_object
    cone.name = "Cone"
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(2, 2, 0))
    bpy.context.active_object.name = "Pond"
    return ground, cone


def legacy(ground, layers, assets, **inputs):
    """A system whose group 2.1's builder made, as a 2.1 file holds it."""
    checked = scatter_spec.check_layers(layers)
    system, radii = scatter_system.create(bpy.context, ground, checked, assets)
    new = scatter_system.modifier(system).node_group
    system.modifiers.remove(scatter_system.modifier(system))   # As 2.1 made it: inputs from 2.1's own group.
    mod = system.modifiers.new(scatter_system.MODIFIER, "NODES")
    mod.node_group = scatter_nodes_2_1.build(checked, assets, radii, name=scatter_nodes.GROUP_NAME)
    bpy.data.node_groups.remove(new)
    scatter_system.set_inputs(system, dict({"Surface": ground}, **inputs))
    return system


def one_layer(ground, cone, **rules):
    return legacy(ground, [{"name": "Cones", "assets": [{"object": cone.name}], "density": 1.0, "rules": rules}],
                  [[cone]], **{"Viewport Display": 0.5})


def identifier(system, name):
    group = scatter_system.modifier(system).node_group
    return next(item.identifier for item in group.interface.items_tree
                if item.item_type == "SOCKET" and item.in_out == "INPUT" and item.name == name)


def state(system):
    mod = scatter_system.modifier(system)
    return mod.node_group, sorted(group.name for group in bpy.data.node_groups)


def refused(name, system, words=""):
    before = state(system)
    try:
        scatter_system.rebuild(bpy.context, system)
        check(name, False, "rebuilt")
    except scatter_spec.ScatterError as error:
        check(name, state(system) == before and words in str(error), str(error))


def reader_of(system, name, input_name):
    """An Empty whose X location a driver sets from ``system``'s input ``input_name``."""
    reader = bpy.data.objects.new(name, None)
    bpy.context.scene.collection.objects.link(reader)
    driver = reader.driver_add("location", 0).driver
    driver.type = "AVERAGE"
    variable = driver.variables.new()
    variable.type = "SINGLE_PROP"
    variable.targets[0].id = system
    variable.targets[0].data_path = PATH % (scatter_system.MODIFIER, identifier(system, input_name))
    return reader, variable


def edits(ground, cone):
    system = one_layer(ground, cone)
    group = scatter_system.modifier(system).node_group
    distribute = next(node for node in group.nodes if node.bl_idname == "GeometryNodeDistributePointsOnFaces")
    distribute.inputs["Density Max"].default_value += 2.0   # Not a size 2.1 baked: an edit Rebuild would undo.
    refused("an_edited_unlinked_value_is_refused", system, "edited")
    bpy.data.objects.remove(system)

    system = one_layer(ground, cone)
    group = scatter_system.modifier(system).node_group
    next(node for node in group.nodes if node.bl_idname == "GeometryNodeDistributePointsOnFaces").mute = True
    refused("a_muted_node_is_refused", system, "edited")
    bpy.data.objects.remove(system)

    system = one_layer(ground, cone)
    for index, node in enumerate(scatter_system.modifier(system).node_group.nodes):
        node.name = "Knoten %d" % index   # As Blender names new nodes in another interface language.
    try:
        scatter_system.rebuild(bpy.context, system)
        check("renamed_nodes_are_admitted", not scatter_system.outdated(system))
    except scatter_spec.ScatterError as error:
        check("renamed_nodes_are_admitted", False, str(error))
    bpy.data.objects.remove(system)


def bindings(ground, cone):
    system = one_layer(ground, cone)
    reader, variable = reader_of(system, "Reader", "Viewport Display")
    system.animation_data_create()
    track = system.animation_data.nla_tracks.new()
    old_display = identifier(system, "Viewport Display")
    mod = scatter_system.modifier(system)
    holder = getattr(mod.properties.inputs, old_display)
    holder.value = 0.25
    system.keyframe_insert(PATH % (scatter_system.MODIFIER, old_display), frame=1)
    action = system.animation_data.action
    system.animation_data.action = None
    track.strips.new("Keys", 1, action)   # The key now lives in an NLA strip, not the active action.
    holder.value = 0.5
    scatter_system.rebuild(bpy.context, system)
    new_display = identifier(system, "Viewport Display")
    bpy.context.scene.frame_set(1)   # The NLA key (0.25) drives the input, and the reader reads it.
    bpy.context.view_layer.update()
    paths = [curve.data_path for layer in action.layers for strip in layer.strips for bag in strip.channelbags
             for curve in bag.fcurves]
    check("a_driver_on_another_object_follows_the_input",
          variable.targets[0].data_path == PATH % (scatter_system.MODIFIER, new_display)
          and abs(reader.location.x - 0.25) < 1e-5, "%s -> %.3f" % (variable.targets[0].data_path, reader.location.x))
    check("a_key_in_an_nla_strip_follows_the_input", paths == [PATH % (scatter_system.MODIFIER, new_display)],
          str(paths))
    for obj in (system, reader):
        bpy.data.objects.remove(obj)

    system = one_layer(ground, cone)
    reader, _variable = reader_of(system, "Gone Reader", "Cull Tan X")
    refused("a_driver_reading_a_dropped_input_is_refused", system, "Cull Tan X")
    for obj in (system, reader):
        bpy.data.objects.remove(obj)


def contained(ground, cone):
    system = one_layer(ground, cone)
    group = scatter_system.modifier(system).node_group
    distribute = next(node for node in group.nodes if node.bl_idname == "GeometryNodeDistributePointsOnFaces")
    distribute.inputs["Density Max"].keyframe_insert("default_value", frame=1)   # Keyed at the value 2.1 set.
    refused("an_animated_2_1_group_is_refused", system, "animation")
    bpy.data.objects.remove(system)

    system = one_layer(ground, cone)
    system.animation_data_create()
    system.keyframe_insert("location", frame=1)
    action = system.animation_data.action
    system.animation_data.action = None
    strip = system.animation_data.nla_tracks.new().strips.new("Move", 1, action)
    strip.select = True
    system.animation_data.use_tweak_mode = True
    refused("animation_in_tweak_mode_is_refused", system, "tweak mode")
    system.animation_data.use_tweak_mode = False
    bpy.data.objects.remove(system)

    system = one_layer(ground, cone)
    system.scale = (0.0, 1.0, 1.0)
    bpy.context.view_layer.update()
    refused("a_system_scaled_flat_is_refused", system, "scaled to nothing")
    bpy.data.objects.remove(system)


def admitted(ground, cone):
    system = legacy(ground, [{"name": "Kept", "assets": [{"object": cone.name}], "density": 1.0,
                              "rules": {"distance": {"objects": ["Pond", "Pond"], "keep_away": 0.5}}}], [[cone]])
    try:
        scatter_system.rebuild(bpy.context, system)
        saved = json.loads(system[scatter_system.LAYERS_PROPERTY])
        check("a_rule_listing_one_object_twice_is_admitted",
              saved[0]["rules"]["distance"]["objects"] == ["Pond", "Pond"], str(saved[0]["rules"]))
    except scatter_spec.ScatterError as error:
        check("a_rule_listing_one_object_twice_is_admitted", False, str(error))
    bpy.data.objects.remove(system)

    system = one_layer(ground, cone)
    system.animation_data_create()
    system.keyframe_insert("location", frame=1)
    system.animation_data.action.use_fake_user = True
    try:
        scatter_system.rebuild(bpy.context, system)
        check("an_action_with_a_fake_user_is_admitted", True)
    except scatter_spec.ScatterError as error:
        check("an_action_with_a_fake_user_is_admitted", False, str(error))
    bpy.data.objects.remove(system)


def candidates(cone):
    """A 1 m2 plane whose nodes make 20,001 copies of itself: at 100 a square metre that is about two million
    candidates, which Rebuild refuses as a new scatter would."""
    bpy.ops.mesh.primitive_plane_add(size=1.0, location=(0, 0, 40))
    plane = bpy.context.active_object
    tree = bpy.data.node_groups.new("Copies", "GeometryNodeTree")
    tree.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    tree.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    nodes, links = tree.nodes, tree.links
    given, out = nodes.new("NodeGroupInput"), nodes.new("NodeGroupOutput")
    line = nodes.new("GeometryNodeMeshLine")
    line.inputs["Count"].default_value = 20001
    line.inputs["Offset"].default_value = (2.0, 0.0, 0.0)
    copies = nodes.new("GeometryNodeInstanceOnPoints")
    links.new(line.outputs[0], copies.inputs["Points"])
    links.new(given.outputs[0], copies.inputs["Instance"])
    links.new(copies.outputs[0], out.inputs[0])
    plane.modifiers.new("Copies", "NODES").node_group = tree
    bpy.context.view_layer.update()
    system = legacy(plane, [{"name": "Dense", "assets": [{"object": cone.name}], "density": 100.0}], [[cone]])
    refused("more_candidates_than_allowed_are_refused", system, "20")
    bpy.data.objects.remove(system)
    bpy.data.objects.remove(plane)


def main():
    try:
        if not hasattr(bpy.types, "ANGELO_OT_scatter_rebuild"):
            from angelo_agent import scatter_ui
            scatter_ui.register()   # The add-on is not enabled in a factory-startup background run.
        ground, cone = scene()
        for phase, run in (("edits", lambda: edits(ground, cone)), ("bindings", lambda: bindings(ground, cone)),
                           ("contained", lambda: contained(ground, cone)), ("admitted", lambda: admitted(ground, cone)),
                           ("candidates", lambda: candidates(cone))):
            REPORT["phase"] = phase
            run()
        REPORT["phase"] = "complete"
        REPORT["failed_checks"] = [name for name, passed in REPORT["checks"].items() if not passed]
        REPORT["success"] = bool(REPORT["checks"]) and not REPORT["failed_checks"]
    except Exception:
        REPORT["error"] = traceback.format_exc()
    (OUT / "scatter-rebuild-bindings.json").write_text(json.dumps(REPORT, indent=1, default=float), encoding="utf-8")
    print("ANGELO_SCATTER_REBUILD_BINDINGS", "PASS" if REPORT["success"] else "FAIL")
    sys.exit(0 if REPORT["success"] else 1)


main()
