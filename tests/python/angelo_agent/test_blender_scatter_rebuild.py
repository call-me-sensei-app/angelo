# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Scatter's 2.2.0 placement fixes, in the background (doc/angelo/scatter.rst, "Validation").

Rebuild Scatter on groups 2.1 really built (``scatter_nodes_2_1``, the 2.1 builder Rebuild compares against): every
input kept (a camera, the largest seed), assets and rule objects followed by reference through renames and a name
taken over, a deleted dependency, an edited socket, two renamed assets, a current and a newer group refused with
nothing changed (its one Undo step is proven in test_blender_scatter_rebuild_undo and, by the card's button, in
test_blender_scatter_card). Seeds: pairs Blender's integer hash merged place apart. Camera culling: a box whose corner is in view is kept and one wholly outside is
culled, at the frame's sloping planes, with the system and the camera scaled. Spacing: every tilted instance's drawn
corners stay within its collision radius across the ground. Bounds: an Empty instancing a collection and a mesh whose
nodes instance beyond its vertices measure what they draw.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import math
import tempfile
import traceback
from pathlib import Path

import bpy
import numpy as np

from angelo_agent import scatter_nodes, scatter_nodes_2_1, scatter_spec, scatter_system  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-scatter-rebuild"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = {"phase": "start", "success": False, "checks": {}, "details": {}, "facts": {}}


def check(name, passed, detail=""):
    REPORT["checks"][name] = bool(passed)
    REPORT["details"][name] = detail


def scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=40, y_subdivisions=40, size=16.0)
    ground = bpy.context.active_object
    ground.name = "Ground"
    bpy.ops.mesh.primitive_cone_add(radius1=0.2, depth=0.8, location=(0, 0, -40))
    bush = bpy.context.active_object
    bush.name = "Bush"
    bpy.ops.mesh.primitive_cube_add(size=0.3, location=(2, 0, -40))
    stone = bpy.context.active_object
    stone.name = "Stone"
    bpy.ops.mesh.primitive_cylinder_add(radius=0.5, depth=1.0, location=(4.0, 4.0, 0.0))
    pond = bpy.context.active_object
    pond.name = "Pond"
    camera = bpy.data.objects.new("Camera", bpy.data.cameras.new("Camera"))
    bpy.context.scene.collection.objects.link(camera)
    camera.location = (-10.0, 0.0, 3.0)
    camera.rotation_euler = (math.radians(80), 0.0, math.radians(-90))
    bpy.context.scene.camera = camera
    bpy.context.view_layer.update()
    return ground, bush, stone, pond, camera


def instances(system):
    return scatter_system.facts(system, bpy.context.evaluated_depsgraph_get())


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


def group_objects(system):
    return {node.inputs["Object"].default_value.name for node in scatter_system.modifier(system).node_group.nodes
            if node.bl_idname == "GeometryNodeObjectInfo" and not node.inputs["Object"].is_linked
            and node.inputs["Object"].default_value is not None}


def holders(system):
    """Every modifier input as the modifier holds it, read directly by socket name (not through the code under test):
    {name: (value, type, attribute name)}, plus the system's keyed and driven paths."""
    mod = scatter_system.modifier(system)
    out = {}
    for item in mod.node_group.interface.items_tree:
        if item.item_type == "SOCKET" and item.in_out == "INPUT" and item.socket_type != "NodeSocketGeometry":
            holder = getattr(mod.properties.inputs, item.identifier)   # A Geometry input holds no value.
            value = holder.value
            value = tuple(value) if hasattr(value, "__len__") and not isinstance(value, str) else value
            out[item.name] = (value, getattr(holder, "type", None), getattr(holder, "attribute_name", None))
    data = system.animation_data
    paths = sorted(curve.data_path for curve in (data.drivers if data else ()))
    if data and data.action:
        paths += sorted(curve.data_path for layer in data.action.layers for strip in layer.strips
                        for bag in strip.channelbags for curve in bag.fcurves)
    return out, paths


def state(system):
    """Everything a failed rebuild must leave as it was: the group, every input as held, the keyed paths and the
    node groups."""
    return (scatter_system.modifier(system).node_group, holders(system),
            sorted(group.name for group in bpy.data.node_groups))


def refused(system, why):
    """Rebuild refuses, changing nothing."""
    before = state(system)
    try:
        scatter_system.rebuild(bpy.context, system)
        check("rebuild_refuses_" + why, False, "rebuilt")
    except scatter_spec.ScatterError as error:
        check("rebuild_refuses_" + why, state(system) == before, str(error))


def shares(system):
    """Each asset's share of the instances a system draws, by object."""
    counts = {}
    for inst in bpy.context.evaluated_depsgraph_get().object_instances:
        if inst.is_instance and inst.parent and inst.parent.original == system:
            key = inst.instance_object.original.as_pointer()
            counts[key] = counts.get(key, 0) + 1
    total = max(1, sum(counts.values()))
    return {key: value / total for key, value in counts.items()}, total


def rebuild(ground, bush, stone, pond, camera):
    from angelo_agent import scatter_rebuild
    layers = [{"name": "Brush", "assets": [{"object": "Bush", "weight": 3}, {"object": "Stone", "weight": 1}],
               "density": 0.6, "seed": 7, "rules": {"distance": {"objects": ["Pond"], "keep_away": 1.0}}},
              {"name": "Pebbles", "assets": [{"object": "Stone"}], "density": 0.4, "seed": 2 ** 31 - 1}]
    top = 2 ** 31 - 1
    old = legacy(ground, layers, [[bush, stone], [stone]], **{"Seed": top, "Cull Camera": camera,
                                                             "Cull Distance": 30.0, "Viewport Display": 0.5})
    check("a_2_1_group_is_outdated", scatter_system.outdated(old))
    # Renamed, and another object given the old name: the group's own object stays the asset.
    bush.name = "Bush Original"
    bpy.ops.mesh.primitive_cube_add(size=5.0, location=(0, 0, -80))
    impostor = bpy.context.active_object
    impostor.name = "Bush"
    pond.name = "Pond Renamed"   # Renamed with its name left free: followed, not reported gone.
    old_group = scatter_system.modifier(old).node_group.name
    receipt = scatter_system.rebuild(bpy.context, old)
    kept = {name: scatter_system.get_input(old, name) for name in ("Seed", "Cull Camera", "Cull Distance",
                                                                    "Viewport Display", "Surface")}
    saved = json.loads(old[scatter_system.LAYERS_PROPERTY])
    check("rebuild_keeps_every_input", kept["Seed"] == top and kept["Cull Camera"] == camera
          and abs(kept["Cull Distance"] - 30.0) < 1e-6 and abs(kept["Viewport Display"] - 0.5) < 1e-6
          and kept["Surface"] == ground and not scatter_system.outdated(old)
          and old_group not in bpy.data.node_groups, str(kept))
    objects = group_objects(old)
    check("rebuild_follows_objects_not_names", "Bush Original" in objects and impostor.name not in objects
          and "Pond Renamed" in objects and saved[0]["assets"][0]["object"] == "Bush Original"
          and saved[0]["rules"]["distance"]["objects"] == ["Pond Renamed"], "%s / %s" % (sorted(objects), receipt))
    check("rebuilt_places", instances(old)["instances"] > 0)
    refused(old, "a_current_group")
    scatter_system.modifier(old).node_group[scatter_nodes.VERSION_PROPERTY] = scatter_nodes.VERSION + 1
    refused(old, "a_newer_group")
    scatter_system.modifier(old).node_group[scatter_nodes.VERSION_PROPERTY] = -1
    refused(old, "an_unknown_version")
    bpy.data.objects.remove(old)
    bpy.data.objects.remove(impostor)
    bush.name, pond.name = "Bush", "Pond"
    # Two assets that swapped names: each weight stays with its object (9 to 1).
    swap_layers = [{"name": "Swap", "assets": [{"object": "Bush", "weight": 9}, {"object": "Stone", "weight": 1}],
                    "density": 2.0, "seed": 3}]
    swapped = legacy(ground, swap_layers, [[bush, stone]])
    bush.name, stone.name = "Swap Temp", "Bush"
    bush.name = "Stone"
    scatter_system.rebuild(bpy.context, swapped)
    share, total = shares(swapped)
    check("swapped_names_keep_each_weight", total > 100 and abs(share.get(bush.as_pointer(), 0) - 0.9) < 0.05,
          "%.3f of %d to the weight-9 asset" % (share.get(bush.as_pointer(), 0), total))
    bpy.data.objects.remove(swapped)
    bush.name, stone.name = "Swap Temp", "Stone"
    bush.name = "Bush"
    # A distance rule's object deleted: refused before any group is made.
    spare = pond.copy()
    spare.data = pond.data.copy()
    spare.name = "Spare Pond"
    bpy.context.scene.collection.objects.link(spare)
    layers[0]["rules"]["distance"]["objects"] = ["Spare Pond"]
    gone = legacy(ground, layers, [[bush, stone], [stone]])
    bpy.data.objects.remove(spare)
    refused(gone, "a_deleted_rule_object")
    bpy.data.objects.remove(gone)
    layers[0]["rules"]["distance"]["objects"] = ["Pond"]
    # Edited interfaces: Seed changed to text, a second Seed added, Seed removed.
    for why, edit in (("an_edited_socket", "retype"), ("a_doubled_socket", "double"), ("a_removed_socket", "remove")):
        edited = legacy(ground, layers, [[bush, stone], [stone]])
        group = scatter_system.modifier(edited).node_group
        seed = next(item for item in group.interface.items_tree if getattr(item, "name", "") == "Seed")
        if edit == "retype":
            seed.socket_type = "NodeSocketString"
        elif edit == "double":
            group.interface.new_socket("Seed", in_out="INPUT", socket_type="NodeSocketString")
        else:
            group.interface.remove(seed)
        refused(edited, why)
        bpy.data.objects.remove(edited)
    # A loop of two Delete Geometry nodes upstream of a layer's points: refused, not followed forever.
    looped = legacy(ground, layers, [[bush, stone], [stone]])
    group = scatter_system.modifier(looped).node_group
    placing = next(node for node in group.nodes if node.bl_idname == "GeometryNodeInstanceOnPoints")
    first, second = (group.nodes.new("GeometryNodeDeleteGeometry") for _ in range(2))
    group.links.new(first.outputs["Geometry"], second.inputs["Geometry"])
    group.links.new(second.outputs["Geometry"], first.inputs["Geometry"])
    group.links.new(first.outputs["Geometry"], placing.inputs["Points"])
    refused(looped, "a_loop")
    bpy.data.objects.remove(looped)
    # Saved weights a new scatter would refuse (one never drawn): refused as a new scatter's are.
    tiny = legacy(ground, layers, [[bush, stone], [stone]])
    saved = json.loads(tiny[scatter_system.LAYERS_PROPERTY])
    saved[0]["assets"][1]["weight"] = 1e-20
    tiny[scatter_system.LAYERS_PROPERTY] = json.dumps(saved)
    refused(tiny, "an_undrawable_weight")
    bpy.data.objects.remove(tiny)
    # A failure while building (after the new group is made) and after the swap: everything as it was.
    for why, module, name in (("a_failure_while_building", scatter_nodes, "_layer"),
                              ("a_failure_after_the_swap", scatter_rebuild, "_set_holder")):   # Only after it.
        failing = legacy(ground, layers, [[bush, stone], [stone]], Seed=77, **{"Cull Camera": camera})
        real = getattr(module, name)
        calls = []

        def broken(*args, real=real, calls=calls, **kwargs):
            calls.append(1)   # The first call fails; any later one (the rollback's own) works.
            if len(calls) == 1:
                raise RuntimeError("injected")
            return real(*args, **kwargs)
        setattr(module, name, broken)
        try:
            refused(failing, why)
        finally:
            setattr(module, name, real)
        bpy.data.objects.remove(failing)
    # The surface deleted: refused, not rebuilt into a group that places nothing.
    lone = ground.copy()
    lone.data = ground.data.copy()
    bpy.context.scene.collection.objects.link(lone)
    orphan = legacy(lone, layers, [[bush, stone], [stone]])
    bpy.data.objects.remove(lone)
    refused(orphan, "a_deleted_surface")
    bpy.data.objects.remove(orphan)
    # Edited groups: a node group node added (a subgroup could change what it computes) and an extra input.
    for why in ("a_subgroup", "an_extra_input"):
        edited = legacy(ground, layers, [[bush, stone], [stone]])
        group = scatter_system.modifier(edited).node_group
        if why == "a_subgroup":
            inner = bpy.data.node_groups.new("Edited Helper", "GeometryNodeTree")
            group.nodes.new("GeometryNodeGroup").node_tree = inner
        else:
            group.interface.new_socket("Extra", in_out="INPUT", socket_type="NodeSocketFloat")
        refused(edited, why)
        bpy.data.objects.remove(edited)
    # Keyed and attribute-reading inputs follow their sockets by name into today's group (Viewport Display keyed;
    # Density Scale reading an attribute), and a failure after a partial input write leaves them as they were.
    keyed = legacy(ground, layers, [[bush, stone], [stone]])
    mod = scatter_system.modifier(keyed)
    ids = {item.name: item.identifier for item in mod.node_group.interface.items_tree
           if item.item_type == "SOCKET" and item.in_out == "INPUT"}
    display = getattr(mod.properties.inputs, ids["Viewport Display"])
    for frame, value in ((1, 0.3), (10, 0.8)):
        display.value = value
        display.keyframe_insert("value", frame=frame)
    density = getattr(mod.properties.inputs, ids["Density Scale"])
    kinds = [item.identifier for item in density.bl_rna.properties["type"].enum_items]
    attribute_kind = next(kind for kind in kinds if kind != density.type)
    density.type, density.attribute_name = attribute_kind, "density_mask"
    real = scatter_rebuild._set_holder
    calls = []

    def flaky(*args):
        calls.append(1)
        if len(calls) == 3:
            raise RuntimeError("injected after two inputs")
        return real(*args)
    scatter_rebuild._set_holder = flaky
    try:
        refused(keyed, "a_failure_after_a_partial_write")
    finally:
        scatter_rebuild._set_holder = real
    scatter_system.rebuild(bpy.context, keyed)
    now, paths = holders(keyed)
    new_id = next(item.identifier for item in scatter_system.modifier(keyed).node_group.interface.items_tree
                  if getattr(item, "name", "") == "Viewport Display")
    bpy.context.scene.frame_set(10)
    check("rebuild_moves_keys_and_attribute_inputs_by_name",
          now["Density Scale"][1:] == (attribute_kind, "density_mask")
          and any(".%s.value" % new_id in path for path in paths)
          and abs(scatter_system.get_input(keyed, "Viewport Display") - 0.8) < 1e-5,
          "%s %s" % (now["Density Scale"], paths))
    bpy.context.scene.frame_set(1)
    bpy.data.objects.remove(keyed)
    # Rebuild Scatter from the active object (its one Undo step: test_blender_scatter_rebuild_undo and the GUI suite,
    # test_blender_scatter_card).
    run = legacy(ground, layers, [[bush, stone], [stone]], Seed=99)
    for obj in bpy.context.view_layer.objects:
        obj.select_set(False)
    bpy.context.view_layer.objects.active = run
    result = bpy.ops.angelo.scatter_rebuild("EXEC_DEFAULT")
    check("rebuild_operator_runs", result == {"FINISHED"} and not scatter_system.outdated(run)
          and scatter_system.get_input(run, "Seed") == 99, str(result))
    bpy.data.objects.remove(run)


def seeds(ground, bush):
    def placed(system_seed, layer_seed):
        system, _radii = scatter_system.create(bpy.context, ground, scatter_spec.check_layers([
            {"name": "L", "assets": [{"object": "Bush"}], "density": 0.8, "seed": layer_seed}]), [[bush]])
        scatter_system.set_inputs(system, {"Seed": system_seed})
        positions = instances(system)["positions"]
        bpy.data.objects.remove(system)
        return positions
    pairs = {"system_5840_75987": ((5840, 0), (75987, 0)), "layer_132101_154354": ((0, 132101), (0, 154354)),
             "top_neighbours": ((2 ** 31 - 2, 5), (2 ** 31 - 1, 5))}
    for name, (a, b) in pairs.items():
        one, two = placed(*a), placed(*b)
        same = len(one) == len(two) and np.allclose(np.sort(one, axis=0), np.sort(two, axis=0))
        check("seeds_place_apart_" + name, len(one) > 10 and not same, "%d and %d points" % (len(one), len(two)))
    # Weights far below a float step but equal: normalised before they reach the nodes, so each draws half.
    tiny, _radii = scatter_system.create(bpy.context, ground, scatter_spec.check_layers([
        {"name": "Tiny", "assets": [{"object": "Bush", "weight": 1e-50}, {"object": "Stone", "weight": 1e-50}],
         "density": 2.0}]), [[bush, bpy.data.objects["Stone"]]])
    share, total = shares(tiny)
    check("tiny_equal_weights_draw_evenly", total > 100 and abs(share.get(bush.as_pointer(), 0) - 0.5) < 0.08,
          "%.3f of %d" % (share.get(bush.as_pointer(), 0), total))
    bpy.data.objects.remove(tiny)
    offsets = {scatter_nodes.offset(seed, tag) for seed in (0, 1, 2 ** 31 - 1) for tag in range(64)}
    check("offsets_one_to_one", len(offsets) == 3 * 64 and all(0 <= value < 2 ** 31 for value in offsets))


def culling():
    """Points on a thin strip at a chosen depth and side, instancing a box: kept while any of the box can be in
    view (the review's case: tangent 1, the box's centre at x 11.2 and depth 10, its corner at x 10.5 and depth 10.7
    inside the frame)."""
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0, 0, -50))
    box = bpy.context.active_object
    box.name = "Box"
    for vertex in box.data.vertices:   # Half-sizes 0.7, 0.05 and 0.7 in its own space.
        vertex.co = [math.copysign(half, value) for half, value in zip((0.7, 0.05, 0.7), vertex.co)]
    camera = bpy.data.objects.new("Probe Camera", bpy.data.cameras.new("Probe Camera"))
    bpy.context.scene.collection.objects.link(camera)   # At the origin, looking down -Z.
    render = bpy.context.scene.render
    resolution = render.resolution_x, render.resolution_y
    render.resolution_x = render.resolution_y = 1000   # Square, an 18 mm lens on a 36 mm sensor: tangent 1.
    camera.data.sensor_width, camera.data.sensor_fit, camera.data.lens = 36.0, "HORIZONTAL", 18.0

    def kept(x, system_scale=1.0, camera_scale=1.0, lens=None, start_lens=18.0):
        # A strip 1 cm wide across X and 16 m along Y (well inside the view's Y planes): its points sit at x.
        bpy.ops.mesh.primitive_plane_add(size=1.0, location=(x, 0.0, -10.0))
        patch = bpy.context.active_object
        patch.scale = (0.01, 16.0, 1.0)
        system, _radii = scatter_system.create(bpy.context, patch, scatter_spec.check_layers([
            {"name": "One", "assets": [{"object": "Box"}], "density": 100.0, "spacing": 1.0,
             "transform": {"yaw": False, "scale": [1.0, 1.0]}}]), [[box]])
        system.scale = (system_scale,) * 3
        camera.scale = (camera_scale,) * 3
        camera.data.lens = start_lens
        bpy.context.view_layer.update()
        scatter_system.set_culling(system, bpy.context.scene, camera, viewport=True, render=True, distance=0.0)
        count = instances(system)["instances"]
        if lens is not None:   # The camera changed after culling was set: the group reads its frame anew.
            camera.data.lens = lens
            bpy.context.view_layer.update()
            count = instances(system)["instances"]
            camera.data.lens = 18.0
        for obj in (system, patch):
            bpy.data.objects.remove(obj)
        return count
    cases = {"corner_in_view": (kept(11.2), 1), "wholly_outside": (kept(12.6), 0),
             "scaled_system_corner_in_view": (kept(12.6, system_scale=2.0), 1),
             "scaled_camera_changes_nothing": (kept(11.2, camera_scale=3.0), 1),
             "scaled_camera_outside": (kept(12.6, camera_scale=3.0), 0),
             # Set up with a 100 mm lens (x 3 at depth 10 is outside), then widened to 18 mm: now in view.
             "a_lens_widened_after_setup": (kept(3.0, lens=18.0, start_lens=100.0), 1),
             "a_lens_narrowed_after_setup": (kept(3.0, lens=100.0), 0)}
    for name, (got, wanted) in cases.items():   # Wanted: some kept (1) or none (0).
        check("culling_" + name, (got > 0) == bool(wanted), "%d kept" % got)
    render.resolution_x, render.resolution_y = resolution
    bpy.data.objects.remove(camera)
    bpy.data.objects.remove(box)


def frames(ground, bush):
    """Culling against cameras of every kind keeps every instance with a corner in the frame, judged by Blender's own
    projection (``world_to_camera_view``): a portrait render (AUTO fit), lens shift, an orthographic camera with a
    tiny clip start, a scaled camera, and a system sheared by a rotated child of a non-uniformly scaled parent."""
    from bpy_extras.object_utils import world_to_camera_view
    import mathutils
    scene = bpy.context.scene
    render = scene.render
    camera = bpy.data.objects.new("Frame Camera", bpy.data.cameras.new("Frame Camera"))
    scene.collection.objects.link(camera)
    layers = scatter_spec.check_layers([{"name": "F", "assets": [{"object": "Bush"}], "density": 3.0}])

    def drawn(system):
        out = []
        for inst in bpy.context.evaluated_depsgraph_get().object_instances:
            if inst.is_instance and inst.parent and inst.parent.original == system:
                matrix = np.array(inst.matrix_world)
                box = np.array([tuple(c) + (1.0,) for c in inst.instance_object.original.bound_box])
                out.append((tuple(np.round(matrix[:3, 3], 4)), (box @ matrix.T)[:, :3]))
        return out

    def run(name, setup):
        system, _radii = scatter_system.create(bpy.context, ground, layers, [[bush]])
        undo = setup(system)
        bpy.context.view_layer.update()
        scatter_system.set_culling(system, scene, camera, viewport=True, render=False, distance=0.0)
        kept = {position for position, _corners in drawn(system)}
        scatter_system.set_inputs(system, {"Cull Viewport": False})
        every = drawn(system)
        visible = 0
        missed = 0
        for position, corners in every:
            inside = False
            for corner in corners:
                x, y, z = world_to_camera_view(scene, camera, mathutils.Vector(corner))
                inside = inside or (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0 and z >= camera.data.clip_start)
            visible += inside
            missed += inside and position not in kept
        check("frame_keeps_the_view_" + name, missed == 0 and 0 < visible and len(kept) < len(every),
              "%d visible, %d culled although visible, %d of %d kept" % (visible, missed, len(kept), len(every)))
        bpy.data.objects.remove(system)
        if undo:
            undo()

    def reset():
        camera.location, camera.scale = (-12.0, 0.0, 3.0), (1.0, 1.0, 1.0)
        camera.rotation_euler = (math.radians(78), 0.0, math.radians(-90))
        camera.data.type, camera.data.shift_x, camera.data.shift_y = "PERSP", 0.0, 0.0
        camera.data.sensor_fit, camera.data.sensor_width, camera.data.lens = "AUTO", 36.0, 35.0
        camera.data.clip_start = 0.1
        render.resolution_x, render.resolution_y = 1920, 1080
    reset()
    run("landscape", lambda system: None)

    def portrait(system):
        render.resolution_x, render.resolution_y = 1000, 2000
        camera.data.lens = 18.0
        return reset
    run("portrait", portrait)

    def shift(system):
        camera.data.shift_x, camera.data.shift_y = 0.35, -0.2
        return reset
    run("lens_shift", shift)

    def ortho(system):
        camera.data.type, camera.data.ortho_scale, camera.data.clip_start = "ORTHO", 9.0, 0.001
        camera.location, camera.rotation_euler = (0.0, 0.0, 20.0), (0.0, 0.0, 0.0)   # Looking straight down.
        return reset
    run("orthographic", ortho)

    def scaled(system):
        camera.scale = (2.0, 0.5, 3.0)
        return reset
    run("scaled_camera", scaled)

    holder = bpy.data.objects.new("Stretch", None)
    scene.collection.objects.link(holder)

    def sheared(system):
        holder.scale = (1.0, 1.0, 2.0)
        system.parent = holder
        system.rotation_euler = (0.0, math.radians(45.0), 0.0)
        return reset
    run("sheared_system", sheared)

    def sheared_camera(system):
        holder.scale = (1.0, 1.0, 2.0)
        camera.parent = holder
        camera.rotation_euler = (math.radians(70), math.radians(25), math.radians(-90))

        def undo():
            camera.parent = None
            holder.scale = (1.0, 1.0, 1.0)
            reset()
        return undo
    run("sheared_camera", sheared_camera)
    bpy.data.objects.remove(holder)
    bpy.data.objects.remove(camera)


def tilt(ground):
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0, 0, -60))
    post = bpy.context.active_object
    post.name = "Post"
    for vertex in post.data.vertices:   # 0.1 m square, 4 m tall, its origin at its foot.
        vertex.co = (vertex.co.x * 0.1, vertex.co.y * 0.1, (vertex.co.z + 0.5) * 4.0)
    bpy.context.view_layer.update()
    layers = scatter_spec.check_layers([{"name": "Posts", "assets": [{"object": "Post"}], "density": 0.5,
                                         "spacing": 1.0, "transform": {"tilt": 30.0, "scale": [1.0, 1.0]}}])
    system, radii = scatter_system.create(bpy.context, ground, layers, [[post]])
    geometry = system.evaluated_get(bpy.context.evaluated_depsgraph_get()).evaluated_geometry()
    cloud = geometry.instances_pointcloud()
    matrices = np.zeros(len(cloud.points) * 16)
    cloud.attributes["instance_transform"].data.foreach_get("value", matrices)
    matrices = matrices.reshape(-1, 4, 4).transpose(0, 2, 1)
    corners = np.array([tuple(c) + (1.0,) for c in post.bound_box])
    world = np.einsum("nij,kj->nki", matrices, corners)[..., :3]
    across = np.linalg.norm(world[..., :2] - matrices[:, None, :2, 3], axis=2).max()
    check("tilted_instances_stay_within_their_radius", len(matrices) > 5 and across <= radii[0] + 1e-5,
          "farthest corner %.3f across, radius %.3f" % (across, radii[0]))
    REPORT["facts"]["tilt_radius"] = radii[0]
    bpy.data.objects.remove(system)
    bpy.data.objects.remove(post)


def _segment_gap(p1, q1, p2, q2):
    """The closest distance between segments p1-q1 and p2-q2."""
    d1, d2, r = q1 - p1, q2 - p2, p1 - p2
    a, e, f, c, b = d1 @ d1, d2 @ d2, d2 @ r, d1 @ r, d1 @ d2
    den = a * e - b * b
    s = float(np.clip((b * f - c * e) / den, 0, 1)) if den > 1e-12 else 0.0
    t = (b * s + f) / e
    if t < 0:
        t, s = 0.0, float(np.clip(-c / a, 0, 1))
    elif t > 1:
        t, s = 1.0, float(np.clip((b - c) / a, 0, 1))
    return float(np.linalg.norm(p1 + d1 * s - (p2 + d2 * t)))


def aligned():
    """Posts aligned to ridges and valleys with no slope rule: with only their footprint as radius (as 2.1 spaced
    them) neighbours in a valley lean into each other; with the reach their lean allows (align times the surface's
    steepest face) no two cross."""
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=120, y_subdivisions=120, size=24, location=(0, 0, 0))
    wavy = bpy.context.active_object
    for vertex in wavy.data.vertices:
        vertex.co.z = 1.2 * math.sin(vertex.co.x * 0.8) + 0.6 * math.cos(vertex.co.y * 0.9)
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0, 0, -70))
    post = bpy.context.active_object
    post.name = "Aligned Post"
    for vertex in post.data.vertices:   # 12 cm square, 2 m tall, its origin at its foot.
        vertex.co = (vertex.co.x * 0.12, vertex.co.y * 0.12, (vertex.co.z + 0.5) * 2.0)
    bpy.context.view_layer.update()
    layer = scatter_spec.check_layers([{"name": "Posts", "assets": [{"object": post.name}], "density": 3.0,
                                        "transform": {"align": 1.0, "scale": [1.0, 1.0]}}])[0]
    slope = scatter_system.steepest_slope(wavy)
    radii = {"footprint": scatter_spec.origin_radius(scatter_system._corners(post), 1.0, layer["spacing"]),
             "lean": scatter_system.asset_radius([post], layer, slope)}
    found = {}
    for name, radius in radii.items():
        system, _radii = scatter_system.create(bpy.context, wavy, [layer], [[post]])
        mod = scatter_system.modifier(system)
        made = mod.node_group
        mod.node_group = scatter_nodes.build([layer], [[post]], [radius],
                                             extents=[scatter_system.asset_extent([post], layer)])
        bpy.data.node_groups.remove(made)
        scatter_system.set_inputs(system, {"Surface": wavy})
        geometry = system.evaluated_get(bpy.context.evaluated_depsgraph_get()).evaluated_geometry()
        cloud = geometry.instances_pointcloud()   # Held through ``geometry``, which owns it.
        matrices = np.zeros(len(cloud.points) * 16)
        cloud.attributes["instance_transform"].data.foreach_get("value", matrices)
        matrices = matrices.reshape(-1, 4, 4).transpose(0, 2, 1)
        base = matrices[:, :3, 3]
        top = base + matrices[:, :3, 2] * 2.0
        crossing = 0
        for i in range(len(base)):
            for j in np.nonzero(np.linalg.norm(base[i + 1:] - base[i], axis=1) < 5.0)[0] + i + 1:
                crossing += _segment_gap(base[i], top[i], base[j], top[j]) < 0.12
        found[name] = (len(base), crossing)
        bpy.data.objects.remove(system)
    check("aligned_footprint_spacing_lets_posts_cross", found["footprint"][1] > 0, str(found))
    check("aligned_lean_spacing_keeps_posts_apart", found["lean"][1] == 0 and found["lean"][0] > 20
          and 40.0 < slope < 60.0, "%s, steepest face %.1f degrees" % (found, slope))
    REPORT["facts"]["aligned_posts"] = {name: {"posts": count, "crossing_pairs": crossing}
                                        for name, (count, crossing) in found.items()}
    for obj in (wavy, post):
        bpy.data.objects.remove(obj)


def terrain(bush):
    """A surface whose own nodes output it as an instance 10 m down: its points are placed where that instance is
    (realized before sampling), and a camera looking at it there keeps them."""
    bpy.ops.mesh.primitive_plane_add(size=8.0, location=(0, 0, 0))
    plane = bpy.context.active_object
    tree = bpy.data.node_groups.new("Lowered", "GeometryNodeTree")
    tree.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    tree.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    given, out = tree.nodes.new("NodeGroupInput"), tree.nodes.new("NodeGroupOutput")
    pieces, move = tree.nodes.new("GeometryNodeGeometryToInstance"), tree.nodes.new("GeometryNodeTranslateInstances")
    move.inputs["Translation"].default_value = (0.0, 0.0, -10.0)
    tree.links.new(given.outputs[0], pieces.inputs[0])
    tree.links.new(pieces.outputs[0], move.inputs["Instances"])
    tree.links.new(move.outputs[0], out.inputs[0])
    plane.modifiers.new("Lowered", "NODES").node_group = tree
    camera = bpy.data.objects.new("Terrain Camera", bpy.data.cameras.new("Terrain Camera"))
    bpy.context.scene.collection.objects.link(camera)   # At the origin, looking down at the lowered plane.
    camera.data.clip_start = 0.5
    system, _radii = scatter_system.create(bpy.context, plane, scatter_spec.check_layers([
        {"name": "Low", "assets": [{"object": bush.name}], "density": 2.0}]), [[bush]])
    full = instances(system)
    scatter_system.set_culling(system, bpy.context.scene, camera, viewport=True, render=True, distance=0.0)
    kept = instances(system)
    check("an_instanced_surface_places_and_culls_where_it_is",
          full["instances"] > 10 and abs(float(full["positions"][:, 2].mean()) + 10.0) < 1e-3
          and kept["instances"] > 0, "%d placed at z %.2f, %d kept" % (
              full["instances"], float(full["positions"][:, 2].mean()) if full["instances"] else 0.0,
              kept["instances"]))
    for obj in (system, plane, camera):
        bpy.data.objects.remove(obj)


def custom_normals():
    """A flat plane whose custom normals tilt 45 degrees: aligned instances lean by those, so its steepest slope is
    45, not the 0 of its faces."""
    bpy.ops.mesh.primitive_plane_add(size=2.0, location=(0, 0, -30))
    flat = bpy.context.active_object
    tilted = (math.sin(math.radians(45)), 0.0, math.cos(math.radians(45)))
    flat.data.normals_split_custom_set([tilted] * len(flat.data.loops))
    bpy.context.view_layer.update()
    slope = scatter_system.steepest_slope(flat)
    check("custom_normals_bound_the_lean", abs(slope - 45.0) < 0.5, "%.2f degrees" % slope)
    bpy.data.objects.remove(flat)


def reopen():
    """A 2.1 scatter saved to a file and opened again rebuilds, keeping its Seed (the last phase: it replaces the
    file)."""
    ground = bpy.data.objects["Ground"]
    bush = bpy.data.objects["Bush"]
    saved = legacy(ground, [{"name": "Saved", "assets": [{"object": bush.name}], "density": 0.5, "seed": 9}],
                   [[bush]], Seed=1234)
    name = saved.name
    path = str(OUT / "scatter-2-1.blend")
    bpy.ops.wm.save_as_mainfile(filepath=path, copy=True)
    bpy.ops.wm.open_mainfile(filepath=path)
    opened = bpy.data.objects[name]
    receipt = scatter_system.rebuild(bpy.context, opened)
    check("a_saved_2_1_file_rebuilds", not scatter_system.outdated(opened)
          and scatter_system.get_input(opened, "Seed") == 1234 and instances(opened)["instances"] > 0, str(receipt))


def bounds():
    from angelo_agent import scatter_bounds
    kit = bpy.data.collections.new("Kit")
    bpy.context.scene.collection.children.link(kit)
    bpy.ops.mesh.primitive_cube_add(size=2.0, location=(3.0, 0.0, 1.0))
    cube = bpy.context.active_object
    for collection in cube.users_collection:
        collection.objects.unlink(cube)
    kit.objects.link(cube)
    kit.instance_offset = (1.0, 0.0, 0.0)
    empty = bpy.data.objects.new("Kit Empty", None)
    empty.instance_type, empty.instance_collection = "COLLECTION", kit
    bpy.context.scene.collection.objects.link(empty)
    bpy.context.view_layer.update()
    got = np.array(scatter_bounds.corners(empty) or [(0, 0, 0)])
    check("an_empty_measures_its_collection", np.allclose(got.min(axis=0), (1.0, -1.0, 0.0))
          and np.allclose(got.max(axis=0), (3.0, 1.0, 2.0)), str(got.min(axis=0)) + str(got.max(axis=0)))
    # A mesh whose Geometry Nodes instance the cube 5 m along X reaches that far.
    bpy.ops.mesh.primitive_plane_add(size=1.0, location=(0, 0, -90))
    host = bpy.context.active_object
    tree = bpy.data.node_groups.new("Reach", "GeometryNodeTree")
    tree.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    tree.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    nodes, links = tree.nodes, tree.links
    given, out = nodes.new("NodeGroupInput"), nodes.new("NodeGroupOutput")
    info = nodes.new("GeometryNodeObjectInfo")
    info.inputs["Object"].default_value, info.inputs["As Instance"].default_value = cube, True
    move = nodes.new("GeometryNodeTranslateInstances")
    move.inputs["Translation"].default_value = (5.0, 0.0, 0.0)
    join = nodes.new("GeometryNodeJoinGeometry")
    links.new(info.outputs["Geometry"], move.inputs["Instances"])
    links.new(move.outputs["Instances"], join.inputs["Geometry"])
    links.new(given.outputs[0], join.inputs["Geometry"])
    links.new(join.outputs["Geometry"], out.inputs[0])
    host.modifiers.new("Reach", "NODES").node_group = tree
    bpy.context.view_layer.update()
    reach = np.array(scatter_bounds.corners(host))
    check("nested_instances_count_in_the_bounds", reach[:, 0].max() >= 6.0 - 1e-5 and reach[:, 0].min() <= -0.5 + 1e-5,
          str(reach.min(axis=0)) + str(reach.max(axis=0)))
    nothing = bpy.data.objects.new("Nothing", None)
    bpy.context.scene.collection.objects.link(nothing)
    check("an_empty_with_nothing_has_no_bounds", scatter_bounds.corners(nothing) is None)
    for obj in (empty, host, nothing, cube):
        bpy.data.objects.remove(obj)


def main():
    try:
        if not hasattr(bpy.types, "ANGELO_OT_scatter_rebuild"):
            from angelo_agent import scatter_ui
            scatter_ui.register()   # The add-on is not enabled in a factory-startup background run.
        ground, bush, stone, pond, camera = scene()
        for phase, run in (("rebuild", lambda: rebuild(ground, bush, stone, pond, camera)),
                           ("seeds", lambda: seeds(ground, bush)), ("culling", culling),
                           ("frames", lambda: frames(ground, bush)),
                           ("tilt", lambda: tilt(ground)), ("aligned", aligned), ("bounds", bounds),
                           ("terrain", lambda: terrain(bush)), ("custom_normals", custom_normals),
                           ("reopen", reopen)):
            REPORT["phase"] = phase
            run()
        REPORT["phase"] = "complete"
        REPORT["failed_checks"] = [name for name, passed in REPORT["checks"].items() if not passed]
        REPORT["success"] = bool(REPORT["checks"]) and not REPORT["failed_checks"]
    except Exception:
        REPORT["error"] = traceback.format_exc()
    (OUT / "scatter-rebuild.json").write_text(json.dumps(REPORT, indent=1, default=float), encoding="utf-8")
    print("ANGELO_SCATTER_REBUILD", "PASS" if REPORT["success"] else "FAIL")
    sys.exit(0 if REPORT["success"] else 1)


main()
