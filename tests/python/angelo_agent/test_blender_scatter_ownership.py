# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Wind and Make Editable keep to what they own, in the background (doc/angelo/scatter.rst, "Wind", "Make Editable").

Each case on its own small scene: wind Off with its modifier renamed, or with its group replaced by the person's (that
group stays, the wind's own goes); Off refused once the scatter is editable, so Bring Back still gives the wind back;
a scatter kept out of renders makes objects and wind kept out of renders; Bring Back gives each modifier's switches
back to that modifier, renamed or not, never to another given its name; a holder empty something else uses stays; the
card's confirmation covers only the count it showed; a deleted or retyped wind input refuses before anything is read
or written; a driver with Use Self and an asset that is also a distance rule's target with a render-only modifier
are refused.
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

from angelo_agent import scatter_realize, scatter_spec, scatter_system, scatter_ui, scatter_wind  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-scatter-ownership"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = {"phase": "start", "success": False, "checks": {}, "details": {}, "facts": {}}


def check(name, passed, detail=""):
    REPORT["checks"][name] = bool(passed)
    REPORT["details"][name] = detail


def scene(**layer):
    """A small terrain and a cone, scattered; returns (system, ground, cone)."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=20, y_subdivisions=20, size=10.0)
    ground = bpy.context.active_object
    ground.name = "Ground"
    bpy.ops.mesh.primitive_cone_add(radius1=0.2, depth=0.6, location=(0, 0, -30))
    cone = bpy.context.active_object
    cone.name = "Cone"
    spec = dict({"name": "Cones", "assets": [{"object": "Cone"}], "density": 1.0}, **layer)
    bpy.context.view_layer.objects.active = ground
    receipt = scatter_ui.apply(bpy.context, ground, scatter_spec.check_layers([spec]))
    return bpy.data.objects[receipt["object"]], ground, cone


def refused(name, call, words=""):
    try:
        call()
    except scatter_spec.ScatterError as error:
        check(name, words in str(error), str(error))
        return
    check(name, False, "not refused")


def wind_cases():
    system, _ground, _cone = scene()
    wind = scatter_wind.apply(bpy.context, system, strength=7.0)
    wind_obj = bpy.data.objects[wind["wind"]]
    scatter_wind.modifier(wind_obj).name = "Renamed by the person"
    scatter_wind.apply(bpy.context, system, strength=0.0)
    check("off_finds_a_renamed_wind_modifier", wind["wind"] not in bpy.data.objects and not system.hide_viewport)

    wind = scatter_wind.apply(bpy.context, system, strength=7.0)
    wind_obj = bpy.data.objects[wind["wind"]]
    own = scatter_wind.modifier(wind_obj).node_group.name
    theirs = bpy.data.node_groups.new("Their Wind", "GeometryNodeTree")
    scatter_wind.modifier(wind_obj).node_group = theirs
    refused("a_swapped_wind_group_refuses_changes", lambda: scatter_wind.apply(bpy.context, system, strength=3.0),
            "wind node group was changed")
    scatter_wind.apply(bpy.context, system, strength=0.0)
    check("off_keeps_the_persons_group_and_removes_its_own", "Their Wind" in bpy.data.node_groups
          and own not in bpy.data.node_groups and wind["wind"] not in bpy.data.objects)

    wind = scatter_wind.apply(bpy.context, system, strength=7.0)
    wind_obj = bpy.data.objects[wind["wind"]]
    group = scatter_wind.modifier(wind_obj).node_group
    frequency = next(item for item in group.interface.items_tree if getattr(item, "name", "") == "Frequency")
    group.interface.remove(frequency)
    refused("a_deleted_wind_input_refuses_reading", lambda: scatter_wind.settings(wind_obj, system),
            "wind node group was changed")
    before = scatter_wind.get_input(wind_obj, "Strength")
    refused("a_deleted_wind_input_refuses_writing", lambda: scatter_wind.apply(bpy.context, system, strength=12.0))
    check("a_refused_write_changes_nothing", abs(scatter_wind.get_input(wind_obj, "Strength") - before) < 1e-6)


def editable_cases():
    system, _ground, _cone = scene()
    scatter_wind.apply(bpy.context, system, strength=7.0)
    wind_name = scatter_wind.wind_of(system).name
    counted = scatter_realize.count(bpy.context, system)[0]   # Read twice in a row while the wind hides it.
    receipt = scatter_realize.realize(bpy.context, system, confirm=True)
    check("a_scatter_under_wind_reads_the_same_twice", receipt["objects"] == counted > 0, str(counted))
    refused("off_is_refused_while_editable", lambda: scatter_wind.apply(bpy.context, system, strength=0.0),
            "made editable")
    scatter_realize.restore(bpy.context, system)
    wind_obj = bpy.data.objects.get(wind_name)
    check("bring_back_gives_the_wind_back", wind_obj is not None and not wind_obj.hide_viewport
          and system.hide_viewport and scatter_wind.wind_of(system) == wind_obj)

    # Kept out of renders: the objects and a new wind are kept out of renders too.
    system, _ground, _cone = scene()
    system.hide_render = True
    receipt = scatter_realize.realize(bpy.context, system, confirm=True)
    made = [obj for obj in bpy.data.objects if obj.get(scatter_realize.SOURCE["system"]) == system]
    check("objects_of_an_unrendered_scatter_stay_unrendered", made and all(obj.hide_render for obj in made),
          "%d objects" % receipt["objects"])
    scatter_realize.restore(bpy.context, system)
    wind = scatter_wind.apply(bpy.context, system, strength=7.0)
    check("wind_of_an_unrendered_scatter_stays_unrendered", bpy.data.objects[wind["wind"]].hide_render)

    # Switches go back to the modifier they came from, by its identity, not its name.
    system, _ground, _cone = scene()
    extra = system.modifiers.new("Extra", "NODES")
    passing = bpy.data.node_groups.new("Extra", "GeometryNodeTree")   # Passes the scatter's geometry through.
    passing.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    passing.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    passing.links.new(passing.nodes.new("NodeGroupInput").outputs[0], passing.nodes.new("NodeGroupOutput").inputs[0])
    extra.node_group = passing
    scatter_realize.realize(bpy.context, system, confirm=True)
    extra.name = "Extra Renamed"
    impostor = system.modifiers.new("Extra", "NODES")
    impostor.show_viewport = impostor.show_render = False
    scatter_realize.restore(bpy.context, system)
    check("switches_return_to_their_own_modifier", extra.show_viewport and extra.show_render
          and not impostor.show_viewport and not impostor.show_render)

    # A holder empty (a skewing scale) that the person's constraint targets stays.
    system, _ground, _cone = scene()
    system.scale, system.rotation_euler = (2.0, 1.0, 1.0), (0.0, 0.0, math.radians(30))
    bpy.context.view_layer.update()
    receipt = scatter_realize.realize(bpy.context, system, confirm=True)
    holder = bpy.data.objects.get(receipt["parent"] or "")
    follower = bpy.data.objects.new("Follower", None)
    bpy.context.scene.collection.objects.link(follower)
    follower.constraints.new("COPY_LOCATION").target = holder
    scatter_realize.restore(bpy.context, system)
    check("a_holder_in_use_stays", holder is not None and receipt["parent"] in bpy.data.objects,
          str(receipt["parent"]))

    # The card's confirmation covers only the count it showed.
    system, _ground, _cone = scene()
    total, _estimate = scatter_realize.count(bpy.context, system)
    threshold = scatter_spec.ASK_ABOVE
    scatter_spec.ASK_ABOVE = 1
    try:
        refused("a_confirmation_for_fewer_objects_asks_again",
                lambda: scatter_realize.realize(bpy.context, system, confirm=total - 1), "objects take about")
        receipt = scatter_realize.realize(bpy.context, system, confirm=total)
        check("a_confirmation_for_the_count_shown_makes_them", receipt["objects"] == total)
    finally:
        scatter_spec.ASK_ABOVE = threshold


def copy_cases():
    system, _ground, cone = scene()
    data = cone.animation_data_create()
    driven = cone.modifiers.new("Shell", "SOLIDIFY")   # Its thickness driven by where the cone itself is.
    curve = data.drivers.new('modifiers["Shell"].thickness')
    curve.driver.type, curve.driver.use_self = "SCRIPTED", True
    curve.driver.expression = "0.1 + abs(self.location.x)"
    refused("a_use_self_driver_is_refused", lambda: scatter_realize.realize(bpy.context, system, confirm=True),
            "reads where the object is")
    cone.modifiers.remove(driven)

    # An asset that is also a distance rule's target, with a modifier on in renders only: refused.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=20, y_subdivisions=20, size=10.0)
    ground = bpy.context.active_object
    bpy.ops.mesh.primitive_cube_add(size=0.3, location=(2, 2, 0))
    cube = bpy.context.active_object
    cube.name = "Rock"
    spec = {"name": "Rocks", "assets": [{"object": "Rock"}], "density": 1.0,
            "rules": {"distance": {"objects": ["Rock"], "keep_away": 0.5}}}
    bpy.context.view_layer.objects.active = ground
    system = bpy.data.objects[scatter_ui.apply(bpy.context, ground, scatter_spec.check_layers([spec]))["object"]]
    displace = cube.modifiers.new("Bulge", "DISPLACE")
    displace.show_viewport, displace.show_render = False, True
    refused("an_asset_read_by_a_rule_counts_for_renders",
            lambda: scatter_realize.realize(bpy.context, system, confirm=True), "renders")


def passing_group(name):
    group = bpy.data.node_groups.new(name, "GeometryNodeTree")
    group.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    group.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    return group, group.nodes.new("NodeGroupInput"), group.nodes.new("NodeGroupOutput")


def recovery_cases():
    # A render-only modifier elsewhere in the system's stack can move its instances in renders: refused.
    system, _ground, _cone = scene()
    group, given, out = passing_group("Lift")
    lift = group.nodes.new("GeometryNodeTranslateInstances")
    lift.inputs["Translation"].default_value = (0.0, 0.0, 3.0)
    group.links.new(given.outputs[0], lift.inputs["Instances"])
    group.links.new(lift.outputs[0], out.inputs[0])
    extra = system.modifiers.new("Lift", "NODES")
    extra.node_group, extra.show_viewport = group, False
    refused("a_render_only_modifier_on_the_system_is_refused",
            lambda: scatter_realize.realize(bpy.context, system, confirm=True), "renders")

    # A mesh the surface instances is realized and placed on: a render-only modifier on it is refused.
    system, ground, _cone = scene()
    bpy.ops.mesh.primitive_plane_add(size=4.0, location=(0, 0, -50))
    tile = bpy.context.active_object
    tile.modifiers.new("Bump", "DISPLACE").show_viewport = False
    group, given, out = passing_group("Tiles")
    info = group.nodes.new("GeometryNodeObjectInfo")
    info.inputs["Object"].default_value, info.inputs["As Instance"].default_value = tile, True
    join = group.nodes.new("GeometryNodeJoinGeometry")
    group.links.new(given.outputs[0], join.inputs[0])
    group.links.new(info.outputs["Geometry"], join.inputs[0])
    group.links.new(join.outputs[0], out.inputs[0])
    ground.modifiers.new("Tiles", "NODES").node_group = group
    refused("a_render_only_modifier_on_an_instanced_surface_part_is_refused",
            lambda: scatter_realize.realize(bpy.context, system, confirm=True), "renders")

    # Its wind deleted while editable: Bring Back shows the scatter again instead of leaving nothing drawn.
    system, _ground, _cone = scene()
    scatter_wind.apply(bpy.context, system, strength=7.0)
    receipt = scatter_realize.realize(bpy.context, system, confirm=True)
    bpy.data.objects.remove(scatter_wind._linked(system, scatter_wind.WIND_LINK))
    scatter_realize.restore(bpy.context, system)
    made = [obj for obj in bpy.data.objects if obj.get(scatter_realize.SOURCE["system"]) == system]
    check("bring_back_after_its_wind_was_deleted_shows_the_scatter",
          not made and not system.hide_viewport and not system.hide_render
          and scatter_system.modifier(system).show_viewport, "%d objects made" % receipt["objects"])

    # A layer collection an Empty instances stays, with the Empty still instancing it.
    system, _ground, _cone = scene()
    receipt = scatter_realize.realize(bpy.context, system, confirm=True)
    layer = scatter_realize.realized_collection(system).children[0]
    viewer = bpy.data.objects.new("Viewer", None)
    viewer.instance_type, viewer.instance_collection = "COLLECTION", layer
    bpy.context.scene.collection.objects.link(viewer)
    name = layer.name
    scatter_realize.restore(bpy.context, system)
    check("a_layer_collection_in_use_stays", name in bpy.data.collections
          and viewer.instance_collection is bpy.data.collections.get(name))

    # The person's own mesh given to the wind object stays when the wind goes.
    system, _ground, _cone = scene()
    wind = bpy.data.objects[scatter_wind.apply(bpy.context, system, strength=7.0)["wind"]]
    theirs = bpy.data.meshes.new("Their Mesh")
    wind.data = theirs
    scatter_wind.apply(bpy.context, system, strength=0.0)
    check("off_keeps_a_mesh_the_person_gave_the_wind", "Their Mesh" in bpy.data.meshes)

    # The copies take what draws the scatter now: its wind kept out of renders and hidden by its eye.
    system, _ground, _cone = scene()
    wind = bpy.data.objects[scatter_wind.apply(bpy.context, system, strength=7.0)["wind"]]
    wind.hide_render = True
    wind.hide_set(True)
    scatter_realize.realize(bpy.context, system, confirm=True)
    made = [obj for obj in bpy.data.objects if obj.get(scatter_realize.SOURCE["system"]) == system]
    check("copies_take_the_winds_render_switch_and_eye",
          made and all(obj.hide_render and obj.hide_get() for obj in made), "%d objects" % len(made))

    # A layer kept whole in renders (an asset with a render-only modifier) under render culling: Make Editable makes
    # every instance of it, as renders do (an unculled pass for that layer), never the viewport-culled set.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=20, y_subdivisions=20, size=10.0)
    ground = bpy.context.active_object
    bpy.ops.mesh.primitive_cube_add(size=0.3, location=(0, 0, -30))
    rock = bpy.context.active_object
    rock.name = "Row Rock"
    rock.modifiers.new("Row", "ARRAY").show_viewport = False
    camera = bpy.data.objects.new("Camera", bpy.data.cameras.new("Camera"))
    bpy.context.scene.collection.objects.link(camera)
    bpy.context.scene.camera = camera
    bpy.context.view_layer.objects.active = ground
    system = bpy.data.objects[scatter_ui.apply(bpy.context, ground, scatter_spec.check_layers(
        [{"name": "Rows", "assets": [{"object": "Row Rock"}], "density": 1.0}]), cull_render=True)["object"]]
    camera.rotation_euler = (math.radians(180), 0.0, 0.0)   # Looking away: culling would drop every instance.
    scatter_system.set_inputs(system, {"Cull Render": False})
    whole = scatter_realize.count(bpy.context, system)[0]
    scatter_system.set_inputs(system, {"Cull Render": True})
    made = scatter_realize.realize(bpy.context, system, confirm=True)["objects"]
    check("a_layer_kept_whole_in_renders_is_made_whole_under_render_culling", made == whole > 0,
          "%d made, %d unculled" % (made, whole))

    # Every input it reads is checked first: a renamed Seed is refused, not a KeyError.
    system, _ground, _cone = scene()
    group = scatter_system.modifier(system).node_group
    next(item for item in group.interface.items_tree if getattr(item, "name", "") == "Seed").name = "Seed Renamed"
    refused("a_renamed_seed_is_refused", lambda: scatter_realize.realize(bpy.context, system, confirm=True), "Seed")

    # Viewport Display reading an attribute: the copies are the whole render set all the same.
    system, _ground, _cone = scene()
    full = scatter_realize.count(bpy.context, system)[0]
    mod = scatter_system.modifier(system)
    holder = getattr(mod.properties.inputs, scatter_system._identifier(mod.node_group, "Viewport Display"))
    holder.type, holder.attribute_name = "ATTRIBUTE", "no_such_attribute"
    counted = scatter_realize.count(bpy.context, system)[0]
    check("an_input_reading_an_attribute_still_counts_the_render_set",
          counted == full > 0 and holder.type == "ATTRIBUTE" and holder.attribute_name == "no_such_attribute",
          "%d of %d" % (counted, full))


def operator_cases():
    system, _ground, _cone = scene()
    wind = bpy.data.objects[scatter_wind.apply(bpy.context, system, strength=7.0)["wind"]]
    group = scatter_wind.modifier(wind).node_group
    group.interface.remove(next(item for item in group.interface.items_tree
                                if getattr(item, "name", "") == "Frequency"))
    result = bpy.ops.angelo.scatter_wind("INVOKE_DEFAULT", system=system.name, strength=0.0)
    check("explicit_off_works_on_a_changed_wind", result == {"FINISHED"} and scatter_wind.wind_of(system) is None,
          str(result))
    try:   # Through the operator, where a JSON null used to read as "sway not given".
        result = bpy.ops.angelo.scatter_wind(system=system.name, strength=5.0, sway="null")
    except RuntimeError as error:   # An operator's error report raises in the background.
        result = str(error)
    check("a_null_sway_is_refused", result != {"FINISHED"} and scatter_wind.wind_of(system) is None, str(result))
    refused("a_huge_value_is_refused", lambda: scatter_wind.check(strength=10 ** 400), "must be a number")


def binding_cases():
    # Another modifier on the system reads an object As Instance and moves the scatter by its realized size: that
    # object's render-only modifier counts (only the scatter's own asset slots are drawn-only).
    system, _ground, _cone = scene()
    bpy.ops.mesh.primitive_cube_add(size=0.5, location=(0, 0, -60))
    aux = bpy.context.active_object
    aux.modifiers.new("Row", "ARRAY").show_viewport = False
    group, given, out = passing_group("Shift By")
    info = group.nodes.new("GeometryNodeObjectInfo")
    info.inputs["Object"].default_value, info.inputs["As Instance"].default_value = aux, True
    real = group.nodes.new("GeometryNodeRealizeInstances")
    box = group.nodes.new("GeometryNodeBoundBox")
    move = group.nodes.new("GeometryNodeTranslateInstances")
    group.links.new(info.outputs["Geometry"], real.inputs[0])
    group.links.new(real.outputs[0], box.inputs[0])
    group.links.new(box.outputs["Max"], move.inputs["Translation"])
    group.links.new(given.outputs[0], move.inputs["Instances"])
    group.links.new(move.outputs[0], out.inputs[0])
    system.modifiers.new("Shift By", "NODES").node_group = group
    refused("an_object_another_modifier_reads_as_instance_counts", lambda: scatter_realize.realize(
        bpy.context, system, confirm=True), "renders")

    # The wind's System input cleared while editable: Bring Back shows the scatter (nothing else draws it).
    system, _ground, _cone = scene()
    wind = bpy.data.objects[scatter_wind.apply(bpy.context, system, strength=7.0)["wind"]]
    scatter_realize.realize(bpy.context, system, confirm=True)
    scatter_wind._value(wind, wind[scatter_wind.INPUT_IDS]["System"]).value = None
    scatter_realize.restore(bpy.context, system)
    check("bring_back_shows_the_scatter_when_its_wind_reads_nothing", not system.hide_viewport
          and not system.hide_render)

    # The objects' collection linked by the person under a collection of theirs stays, with that link.
    system, _ground, _cone = scene()
    scatter_realize.realize(bpy.context, system, confirm=True)
    made = scatter_realize.realized_collection(system)
    theirs = bpy.data.collections.new("Their Shelf")
    bpy.context.scene.collection.children.link(theirs)
    theirs.children.link(made)
    name = made.name
    scatter_realize.restore(bpy.context, system)
    check("a_collection_the_person_linked_elsewhere_stays", name in bpy.data.collections
          and bpy.data.collections[name].name in theirs.children)

    # A wind whose group was cleared: Off still removes it.
    system, _ground, _cone = scene()
    wind = bpy.data.objects[scatter_wind.apply(bpy.context, system, strength=7.0)["wind"]]
    name = wind.name
    scatter_wind.modifier(wind).node_group = None
    scatter_wind.apply(bpy.context, system, strength=0.0)
    check("off_removes_a_wind_whose_group_was_cleared", name not in bpy.data.objects and not system.hide_viewport)

    # The wind's modifier off in renders: what draws renders nothing, and so do the copies.
    system, _ground, _cone = scene()
    wind = bpy.data.objects[scatter_wind.apply(bpy.context, system, strength=7.0)["wind"]]
    scatter_wind.modifier(wind).show_render = False
    scatter_realize.realize(bpy.context, system, confirm=True)
    made = [obj for obj in bpy.data.objects if obj.get(scatter_realize.SOURCE["system"]) == system]
    check("copies_take_the_drawing_modifiers_render_switch", made and all(obj.hide_render for obj in made))

    # Cull Render bound to an attribute (absent: false) while its literal is true: renders keep everything, and so
    # does Make Editable.
    system, _ground, _cone = scene()
    full = scatter_realize.count(bpy.context, system)[0]
    camera = bpy.data.objects.new("Away", bpy.data.cameras.new("Away"))
    bpy.context.scene.collection.objects.link(camera)
    camera.rotation_euler = (math.radians(180), 0.0, 0.0)   # Looking up, away from the ground.
    scatter_system.set_culling(system, bpy.context.scene, camera, viewport=False, render=True, distance=0.0)
    mod = scatter_system.modifier(system)
    holder = getattr(mod.properties.inputs, scatter_system._identifier(mod.node_group, "Cull Render"))
    holder.type, holder.attribute_name = "ATTRIBUTE", "no_such_flag"
    counted = scatter_realize.count(bpy.context, system)[0]
    check("cull_render_bound_to_an_attribute_counts_as_renders_do", counted == full > 0, "%d of %d" % (counted, full))


def round6_cases():
    """Links by both ends, scenes, a mended wind, the source modifier's switches, Cull Render as renders read it."""
    # A layer collection moved under the scene and the emptied top collection deleted: the layer's new link is the
    # person's, so Bring Back keeps that collection (it no longer sits where Make Editable put it).
    system, _ground, _cone = scene()
    scatter_realize.realize(bpy.context, system, confirm=True)
    top = scatter_realize.realized_collection(system)
    layer = top.children[0]
    bpy.context.scene.collection.children.link(layer)
    top.children.unlink(layer)
    bpy.data.collections.remove(top)
    name = layer.name
    scatter_realize.restore(bpy.context, system)
    check("a_layer_collection_moved_by_the_person_stays", name in bpy.data.collections
          and bpy.data.collections[name] in bpy.context.scene.collection.children[:])

    # The wind moved while editable, to another scene or into a collection the view layer excludes: giving it back
    # would leave the scatter drawn nowhere there, so Bring Back refuses first, naming where, and nothing changes.
    for move in ("scene", "excluded"):
        system, _ground, _cone = scene()
        wind = bpy.data.objects[scatter_wind.apply(bpy.context, system, strength=7.0)["wind"]]
        scatter_realize.realize(bpy.context, system, confirm=True)
        made = [obj.name for obj in bpy.data.objects if obj.get(scatter_realize.SOURCE["system"]) == system]
        if move == "scene":
            home = bpy.data.scenes.new("Other").collection
        else:
            home = bpy.data.collections.new("Shelf")
            bpy.context.scene.collection.children.link(home)
            bpy.context.view_layer.layer_collection.children[home.name].exclude = True
        home.objects.link(wind)
        for old in list(wind.users_collection):
            if old != home:
                old.objects.unlink(wind)
        refused("bring_back_refuses_a_wind_moved_to_" + move.replace(" ", "_"),
                lambda: scatter_realize.restore(bpy.context, system), "view layers")
        check("a_refused_bring_back_changes_nothing_" + move, scatter_realize.record(system) is not None
              and system.hide_viewport and all(name in bpy.data.objects for name in made))
    # A wind elsewhere is not changed by a wind preset, nor followed by Make Editable: both refuse first.
    system, _ground, _cone = scene()
    wind = bpy.data.objects[scatter_wind.apply(bpy.context, system, strength=7.0)["wind"]]
    elsewhere = bpy.data.scenes.new("Elsewhere")
    elsewhere.collection.objects.link(wind)
    for old in list(wind.users_collection):
        if old != elsewhere.collection:
            old.objects.unlink(wind)
    strength = scatter_wind.settings(wind)["strength"]
    refused("a_wind_preset_refuses_a_wind_in_another_scene",
            lambda: scatter_wind.apply(bpy.context, system, strength=3.0), "Elsewhere")
    check("a_refused_wind_preset_changes_nothing", scatter_wind.settings(wind)["strength"] == strength)
    refused("make_editable_refuses_a_wind_in_another_scene",
            lambda: scatter_realize.realize(bpy.context, system, confirm=True), "Elsewhere")

    # The objects' collection also used elsewhere by the scene it was linked under (its rigid body world): that use
    # is one more user, so Bring Back keeps the collection.
    system, _ground, _cone = scene()
    scatter_realize.realize(bpy.context, system, confirm=True)
    top = scatter_realize.realized_collection(system)
    bpy.ops.rigidbody.world_add()
    bpy.context.scene.rigidbody_world.collection = top
    for child in list(top.children):
        bpy.data.collections.remove(child)
    name = top.name
    scatter_realize.restore(bpy.context, system)
    check("a_collection_the_scene_also_uses_stays", name in bpy.data.collections
          and bpy.context.scene.rigidbody_world.collection == bpy.data.collections.get(name))

    # Arrangements Bring Back cannot restore exactly are refused before anything changes, naming the cause: a
    # collection holding the scatter linked twice, the wind's collection disabled in renders where the scatter's is
    # not, and another wind object swaying it (the owned one deleted, a duplicate in another scene).
    def moved(system, wind, case):
        shelf = bpy.data.collections.new("Shelf")
        bpy.context.scene.collection.children.link(shelf)
        if case == "linked twice":
            box = bpy.data.collections.new("Box")
            bpy.context.scene.collection.children.link(box)
            box.children.link(shelf)
            movers = (system, wind)
        elif case == "render disabled":
            shelf.hide_render = True
            movers = (wind,)
        elif case == "split exclude and render":
            # The wind in two collections: one disabled in renders, the other excluded from the view layer. Each
            # mode alone sees it somewhere; the view layer renders it nowhere.
            shelf.hide_render = True
            aside = bpy.data.collections.new("Aside")
            bpy.context.scene.collection.children.link(aside)
            bpy.context.view_layer.layer_collection.children[aside.name].exclude = True
            for old in list(wind.users_collection):
                old.objects.unlink(wind)
            shelf.objects.link(wind)
            aside.objects.link(wind)
            return
        elif case == "one path render disabled":
            # The system also linked into the disabled collection, keeping its own link: it still renders through
            # that, while the wind, only there, does not.
            shelf.hide_render = True
            shelf.objects.link(system)
            for old in list(wind.users_collection):
                old.objects.unlink(wind)
            shelf.objects.link(wind)
            return
        else:
            duplicate = wind.copy()
            bpy.data.scenes.new("Other").collection.objects.link(duplicate)
            bpy.data.objects.remove(wind)
            return
        for obj in movers:
            for old in list(obj.users_collection):
                old.objects.unlink(obj)
            shelf.objects.link(obj)
    for case, words in (("linked twice", "more than one place"), ("render disabled", "not shown"),
                        ("another wind", "another wind object"), ("one path render disabled", "not shown"),
                        ("split exclude and render", "not shown")):
        system, _ground, _cone = scene()
        wind = bpy.data.objects[scatter_wind.apply(bpy.context, system, strength=7.0)["wind"]]
        scatter_realize.realize(bpy.context, system, confirm=True)
        made = [obj.name for obj in bpy.data.objects if obj.get(scatter_realize.SOURCE["system"]) == system]
        moved(system, wind, case)
        refused("bring_back_refuses_" + case.replace(" ", "_"), lambda: scatter_realize.restore(bpy.context, system),
                words)
        check("bring_back_changes_nothing_when_" + case.replace(" ", "_"), scatter_realize.record(system) is not None
              and all(name in bpy.data.objects for name in made))

    # Make Editable refuses up front what Bring Back could not undo exactly (a holding collection linked twice).
    system, _ground, _cone = scene()
    shelf = bpy.data.collections.new("Twice")
    bpy.context.scene.collection.children.link(shelf)
    box = bpy.data.collections.new("Box")
    bpy.context.scene.collection.children.link(box)
    box.children.link(shelf)
    for old in list(system.users_collection):
        old.objects.unlink(system)
    shelf.objects.link(system)
    before = len(bpy.data.objects)
    refused("make_editable_refuses_what_bring_back_could_not_undo",
            lambda: scatter_realize.realize(bpy.context, system, confirm=True), "made editable")
    check("a_refused_make_editable_makes_nothing", len(bpy.data.objects) == before)

    # An ordinary round trip deletes every object Make Editable made and leaves its collections, empty, for the
    # person (a file can reference a collection without a counted user, so none is deleted).
    system, _ground, _cone = scene()
    collections = set(bpy.data.collections)
    objects = set(bpy.data.objects)
    scatter_realize.realize(bpy.context, system, confirm=True)
    made_collections = set(bpy.data.collections) - collections   # The top one and every layer's.
    receipt = scatter_realize.restore(bpy.context, system)
    left = set(bpy.data.collections) - collections
    check("a_round_trip_deletes_its_objects_and_leaves_its_collections_empty",
          set(bpy.data.objects) == objects and len(made_collections) > 1 and left == made_collections
          and not any(c.all_objects for c in left), str(sorted(c.name for c in left)))
    # Its result names what it left and says it is safe to delete (the line the operator and the card show).
    from angelo_agent import scatter_restore
    line = scatter_restore.left_text(receipt)
    check("bring_back_names_what_it_left", sorted(receipt.get("left", [])) == sorted(c.name for c in left)
          and not receipt.get("holding") and all(c.name in line for c in left) and "safe to delete" in line, line)
    # A container still holding the person's own object is named as staying with it, never offered for deletion.
    system, _ground, cone = scene()
    scatter_realize.realize(bpy.context, system, confirm=True)
    layer = scatter_realize.realized_collection(system).children[0]
    mine = bpy.data.objects.new("My Rock", None)
    layer.objects.link(mine)
    held = scatter_realize.restore(bpy.context, system)
    line = scatter_restore.left_text(held)
    # The layer holds it and so, through it, does the top collection: both stay with it, and nothing is called safe
    # to delete.
    check("a_container_holding_the_persons_work_is_not_offered_for_deletion",
          sorted(held.get("holding", [])) == sorted([layer.name, "Scatter Objects"]) and not held.get("left")
          and mine.name in layer.objects and all(name in line for name in held["holding"])
          and "stay with what else is in them" in line and "safe to delete" not in line, "%s | %s" % (held, line))
    # Mixed, and a layer named "Holder" (its collection "Scatter Holder" shares the holder empty's name): each line
    # names its kind, so the collections, the top holding the empty and the layer the person's object, stay with
    # what is in them, and only the empty, childless, is said to be safe to delete.
    system, _ground, _cone = scene(name="Holder")
    system.scale, system.rotation_euler = (2.0, 1.0, 1.0), (0.0, 0.0, 0.5)
    bpy.context.view_layer.update()
    made = scatter_realize.realize(bpy.context, system, confirm=True)
    top = scatter_realize.realized_collection(system)
    layer = top.children[0]
    layer.objects.link(bpy.data.objects.new("My Stone", None))
    names = (top.name, layer.name, made.get("parent"))
    mixed = scatter_realize.restore(bpy.context, system)
    line = scatter_restore.left_text(mixed)
    check("a_mixed_receipt_names_each_container_by_kind",
          names[1] == names[2] == "Scatter Holder" and mixed.get("left") == []
          and sorted(mixed.get("holding", [])) == sorted(names[:2]) and mixed.get("holder") == names[2]
          and not mixed.get("holder_holds")
          and ("The collections %s, %s stay with what else is in them" % names[:2]) in line
          and ("The empty %s stays with nothing under it" % names[2]) in line
          and "collections %s" % names[2] not in line.split("stay, emptied")[0], "%s | %s" % (mixed, line))
    # A holder empty (a system scaled unevenly and turned, so objects hang under it) stays too, and is named.
    system, _ground, _cone = scene()
    system.scale, system.rotation_euler = (2.0, 1.0, 1.0), (0.0, 0.0, 0.5)
    bpy.context.view_layer.update()
    made = scatter_realize.realize(bpy.context, system, confirm=True)
    holder_name = made.get("parent")
    held = scatter_realize.restore(bpy.context, system)
    check("bring_back_leaves_the_holder_and_names_it", bool(holder_name) and holder_name in bpy.data.objects
          and held.get("holder") == holder_name and not held.get("holder_holds")
          and ("The empty %s stays with nothing under it" % holder_name) in scatter_restore.left_text(held),
          "%s %s" % (holder_name, held))

    # A driver in a material's node tree (embedded in the material, in no list of bpy.data) reads its property.
    system, _ground, _cone = scene()
    scatter_realize.realize(bpy.context, system, confirm=True)
    top = scatter_realize.realized_collection(system)
    for child in list(top.children):
        top.children.unlink(child)
    top["tint"] = 0.3
    shader = bpy.data.materials.new("Driven")
    shader.use_nodes = True
    value = shader.node_tree.nodes.new("ShaderNodeValue")
    var = value.outputs[0].driver_add("default_value").driver.variables.new()
    var.type = "SINGLE_PROP"
    var.targets[0].id_type = "COLLECTION"
    var.targets[0].id = top
    var.targets[0].data_path = '["tint"]'
    name = top.name
    scatter_realize.restore(bpy.context, system)
    check("a_collection_a_node_tree_driver_reads_stays", name in bpy.data.collections
          and var.targets[0].id == bpy.data.collections.get(name))

    # A driver whose target is the Scene and whose path reaches the collection (collection.children["..."]["p"]).
    system, _ground, _cone = scene()
    scatter_realize.realize(bpy.context, system, confirm=True)
    top = scatter_realize.realized_collection(system)
    for child in list(top.children):
        top.children.unlink(child)
    top["tint"] = 0.7
    reader = bpy.data.objects.new("Path Reader", None)
    bpy.context.scene.collection.objects.link(reader)
    reader["read"] = 0.0
    var = reader.driver_add('["read"]').driver.variables.new()
    var.type = "SINGLE_PROP"
    var.targets[0].id_type = "SCENE"
    var.targets[0].id = bpy.context.scene
    var.targets[0].data_path = 'collection.children["%s"]["tint"]' % top.name
    name = top.name
    scatter_realize.restore(bpy.context, system)
    check("a_collection_a_driver_path_reaches_stays", name in bpy.data.collections)

    # No custom property, a driver reading a plain setting of the collection through a path, its name holding an
    # escaped quote; and a context variable (active scene) naming it: each keeps the collection.
    for variant in ("rna path", "context", "index"):
        system, _ground, _cone = scene()
        scatter_realize.realize(bpy.context, system, confirm=True)
        top = scatter_realize.realized_collection(system)
        for child in list(top.children):
            top.children.unlink(child)
        top.name = 'Scatter 18" Objects'
        escaped = top.name.replace("\\", "\\\\").replace('"', '\\"')
        reader = bpy.data.objects.new("Plain Reader", None)
        bpy.context.scene.collection.objects.link(reader)
        reader["read"] = 0.0
        var = reader.driver_add('["read"]').driver.variables.new()
        if variant == "rna path":
            var.type = "SINGLE_PROP"
            var.targets[0].id_type = "SCENE"
            var.targets[0].id = bpy.context.scene
        else:
            var.type = "CONTEXT_PROP"
            var.targets[0].context_property = "ACTIVE_SCENE"
        var.targets[0].data_path = ('collection.children[0].hide_render' if variant == "index"
                                    else 'collection.children["%s"].hide_render' % escaped)
        name = top.name
        scatter_realize.restore(bpy.context, system)
        check("a_collection_a_driver_names_stays_" + variant.replace(" ", "_"), name in bpy.data.collections)

    # A custom property of any spelling (one starting with an underscore too) keeps the collection.
    system, _ground, _cone = scene()
    scatter_realize.realize(bpy.context, system, confirm=True)
    top = scatter_realize.realized_collection(system)
    for child in list(top.children):
        top.children.unlink(child)
    top["_tint"] = 1.0
    name = top.name
    scatter_realize.restore(bpy.context, system)
    check("a_collection_with_any_custom_property_stays", name in bpy.data.collections)

    # By Blender's own visibility rules: a wind left in an excluded parent while the system's child collection is
    # included again, and a wind in a collection whose eye is closed in the view layer, are refused first.
    for case in ("excluded parent", "closed eye"):
        system, _ground, _cone = scene()
        wind = bpy.data.objects[scatter_wind.apply(bpy.context, system, strength=7.0)["wind"]]
        parent = bpy.data.collections.new("Parent")
        bpy.context.scene.collection.children.link(parent)
        child = bpy.data.collections.new("Child")
        parent.children.link(child)
        for obj in (system, wind):
            for old in list(obj.users_collection):
                old.objects.unlink(obj)
            child.objects.link(obj)
        scatter_realize.realize(bpy.context, system, confirm=True)
        made = [obj.name for obj in bpy.data.objects if obj.get(scatter_realize.SOURCE["system"]) == system]
        top_layer = bpy.context.view_layer.layer_collection.children[parent.name]
        if case == "excluded parent":
            child.objects.unlink(wind)
            parent.objects.link(wind)
            top_layer.exclude = True
            top_layer.children[child.name].exclude = False
        else:
            sibling = bpy.data.collections.new("Sibling")
            parent.children.link(sibling)
            child.objects.unlink(wind)
            sibling.objects.link(wind)
            top_layer.children[sibling.name].hide_viewport = True
        try:
            scatter_realize.restore(bpy.context, system)
            refusal = ""
        except scatter_spec.ScatterError as error:
            refusal = str(error)
        check("bring_back_refuses_a_wind_" + case.replace(" ", "_"), bool(refusal) and scatter_realize.record(system)
              is not None and all(name in bpy.data.objects for name in made), refusal)

    # A driver on the scene the collection is linked under reads its property: kept, the target too.
    system, _ground, _cone = scene()
    scatter_realize.realize(bpy.context, system, confirm=True)
    top = scatter_realize.realized_collection(system)
    for child in list(top.children):
        top.children.unlink(child)
    top["pull"] = -9.8
    var = bpy.context.scene.driver_add("gravity", 2).driver.variables.new()
    var.type = "SINGLE_PROP"
    var.targets[0].id_type = "COLLECTION"
    var.targets[0].id = top
    var.targets[0].data_path = '["pull"]'
    name = top.name
    scatter_realize.restore(bpy.context, system)
    check("a_collection_a_scene_driver_reads_stays", name in bpy.data.collections
          and var.targets[0].id == bpy.data.collections.get(name))

    # A driver reading a property of the objects' collection: Blender does not count it as a user, but it is a use,
    # so Bring Back keeps the collection and the driver keeps its target.
    system, _ground, _cone = scene()
    scatter_realize.realize(bpy.context, system, confirm=True)
    top = scatter_realize.realized_collection(system)
    top["weight"] = 0.5
    reader = bpy.data.objects.new("Reader", None)
    bpy.context.scene.collection.objects.link(reader)
    reader["read"] = 0.0
    driver = reader.driver_add('["read"]').driver
    var = driver.variables.new()
    var.type = "SINGLE_PROP"
    var.targets[0].id_type = "COLLECTION"
    var.targets[0].id = top
    var.targets[0].data_path = '["weight"]'
    name = top.name
    scatter_realize.restore(bpy.context, system)
    check("a_collection_a_driver_reads_stays", name in bpy.data.collections
          and var.targets[0].id == bpy.data.collections.get(name))

    # The wind's System input cleared, Bring Back, then a preset: the mended wind draws again, so the system hides,
    # and Off gives back the visibility it had.
    system, _ground, _cone = scene()
    wind = bpy.data.objects[scatter_wind.apply(bpy.context, system, strength=7.0)["wind"]]
    scatter_realize.realize(bpy.context, system, confirm=True)
    scatter_wind._value(wind, wind[scatter_wind.INPUT_IDS]["System"]).value = None
    scatter_realize.restore(bpy.context, system)
    scatter_wind.apply(bpy.context, system, strength=4.0)
    mended = system.hide_viewport and system.hide_render and wind in scatter_wind.drawing(system)
    scatter_wind.apply(bpy.context, system, strength=0.0)
    check("a_mended_wind_hides_the_scatter_and_off_shows_it", mended and not system.hide_viewport
          and not system.hide_render)

    # The scatter modifier off in the viewport under wind: the wind draws nothing there, and neither do the copies.
    system, _ground, _cone = scene()
    scatter_wind.apply(bpy.context, system, strength=7.0)
    scatter_system.modifier(system).show_viewport = False
    scatter_realize.realize(bpy.context, system, confirm=True)
    made = [obj for obj in bpy.data.objects if obj.get(scatter_realize.SOURCE["system"]) == system]
    check("copies_take_the_scatter_modifiers_viewport_switch", made and all(obj.hide_viewport for obj in made)
          and not any(obj.hide_render for obj in made))

    # A render-only modifier added to an asset after scattering: the render culling decided at build is stale,
    # which the card says (scatter_system.render_stale), only while renders may cull.
    system, _ground, cone = scene()
    camera = bpy.data.objects.new("Away", bpy.data.cameras.new("Away"))
    bpy.context.scene.collection.objects.link(camera)
    scatter_system.set_culling(system, bpy.context.scene, camera, viewport=False, render=True, distance=0.0)
    fresh = scatter_system.render_stale(system)
    cone.modifiers.new("Row", "ARRAY").show_viewport = False
    stale = scatter_system.render_stale(system)
    scatter_system.set_culling(system, bpy.context.scene, camera, viewport=False, render=False, distance=0.0)
    check("a_render_only_modifier_added_later_marks_render_culling_stale",
          fresh == [] and stale == ["Cones"] and scatter_system.render_stale(system) == [],
          "%s then %s" % (fresh, stale))
    # The assets come from the group itself, so a renamed asset is still judged; an edited interface reads none.
    scatter_system.set_culling(system, bpy.context.scene, camera, viewport=False, render=True, distance=0.0)
    cone.name = "Renamed Cone"
    renamed = scatter_system.render_stale(system)
    socket = next(item for item in scatter_system.modifier(system).node_group.interface.items_tree
                  if getattr(item, "name", "") == "Cull Camera")
    socket.name = "Cull Cam"
    edited = scatter_system.render_stale(system)
    socket.name = "Cull Camera"
    check("render_staleness_survives_a_rename_and_an_edited_interface", renamed == ["Cones"] and edited == [],
          "renamed %s, edited %s" % (renamed, edited))

    # A layer renders keep whole, Cull Render's literal off but bound to an attribute: renders may cull, and keep that
    # layer whole, so Make Editable counts all of it; a group without the per-layer flags (a draft's) is refused.
    for stage in ("attribute", "no flags"):
        first, ground, cone = scene()
        bpy.data.objects.remove(first)
        cone.modifiers.new("Row", "ARRAY").show_viewport = False   # Renders differ: the layer is kept whole there.
        bpy.context.view_layer.objects.active = ground
        system = bpy.data.objects[scatter_ui.apply(bpy.context, ground, scatter_spec.check_layers(
            [{"name": "Cones", "assets": [{"object": "Cone"}], "density": 1.0}]))["object"]]
        camera = bpy.data.objects.new("Away", bpy.data.cameras.new("Away"))
        bpy.context.scene.collection.objects.link(camera)
        scatter_system.set_culling(system, bpy.context.scene, camera, viewport=False, render=False, distance=0.0)
        mod = scatter_system.modifier(system)
        holder = getattr(mod.properties.inputs, scatter_system._identifier(mod.node_group, "Cull Render"))
        holder.type, holder.attribute_name = "ATTRIBUTE", "cull_here"
        if stage == "attribute":
            camera.rotation_euler = (math.radians(180), 0.0, 0.0)   # Looking away from the ground.
            counted = scatter_realize.count(bpy.context, system)[0]
            holder.type = "VALUE"
            scatter_system.set_culling(system, bpy.context.scene, None, viewport=False, render=False, distance=0.0)
            unculled = scatter_realize.count(bpy.context, system)[0]
            check("cull_render_bound_to_an_attribute_keeps_a_render_kept_layer_whole", counted == unculled > 0,
                  "%d counted, %d unculled" % (counted, unculled))
        else:
            from angelo_agent import scatter_nodes
            del mod.node_group[scatter_nodes.RENDER_OPEN_PROPERTY]
            refused("a_group_without_render_flags_is_refused_when_renders_may_cull",
                    lambda: scatter_realize.count(bpy.context, system), "not built by an Angelo")


def main():
    try:
        if not hasattr(bpy.types, "ANGELO_OT_scatter_wind"):
            scatter_ui.register()   # The add-on is not enabled in a factory-startup background run.
        for phase, run in (("wind", wind_cases), ("editable", editable_cases), ("copies", copy_cases),
                           ("recovery", recovery_cases), ("operator", operator_cases), ("bindings", binding_cases),
                           ("round6", round6_cases)):
            REPORT["phase"] = phase
            run()
        REPORT["phase"] = "complete"
        REPORT["failed_checks"] = [name for name, passed in REPORT["checks"].items() if not passed]
        REPORT["success"] = bool(REPORT["checks"]) and not REPORT["failed_checks"]
    except Exception:
        REPORT["error"] = traceback.format_exc()
    (OUT / "scatter-ownership.json").write_text(json.dumps(REPORT, indent=1, default=float), encoding="utf-8")
    print("ANGELO_SCATTER_OWNERSHIP", "PASS" if REPORT["success"] else "FAIL")
    sys.exit(0 if REPORT["success"] else 1)


main()
