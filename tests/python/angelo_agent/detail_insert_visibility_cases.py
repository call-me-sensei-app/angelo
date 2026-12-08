# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""Insert Detail with a hidden detail. Hidden with an eye or disabled in viewports (its own or a collection's),
the detail is read where it really is, its visibility is left as it was, and only exclusion from the view layer
refuses, naming the collection to include.

The detail's transform is changed after it is hidden, so a placement read from a stale matrix would miss the
surface (a viewport-disabled object is not evaluated by the viewport's depsgraph at all)."""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

from unittest.mock import patch

import bmesh
import bpy
from mathutils import Matrix

from angelo_agent import detail_insert as insert, detail_insert_tool
from test_blender_detail_insert import _assert_cancelled, box_detail, check, from_bm, fresh, run

FAR = Matrix.Translation((6.0, 0.0, 0.0))
SPOT = (0.12, -0.1, 0.46)   # The box detail spans z 0.46..0.58 here, through the plate's top at z 0.5.


def _plate():
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Diagonal((2.0, 2.0, 1.0, 1.0)))
    return from_bm("Plate", bm)


def _own_collection(obj, name):
    owner = bpy.data.collections.new(name)
    bpy.context.scene.collection.children.link(owner)
    bpy.context.scene.collection.objects.unlink(obj)
    owner.objects.link(obj)
    return owner


def _layer_collection(collection, node=None):
    node = node or bpy.context.view_layer.layer_collection
    if node.collection == collection:
        return node
    return next((found for child in node.children if (found := _layer_collection(collection, child))), None)


def _visibility(obj, owner):
    layer = bpy.context.view_layer
    in_layer = layer.objects.get(obj.name) == obj
    state = {"hide": obj.hide_get() if in_layer else None, "hide_viewport": obj.hide_viewport}
    if owner is not None:
        node = _layer_collection(owner)
        state.update(collection_hide_viewport=owner.hide_viewport, layer_hide=node.hide_viewport, exclude=node.exclude)
    return state


def _hide(state, source):
    """Hide ``source`` one way, then move it: a viewport-disabled object keeps its old matrix."""
    owner = parent = None
    if state == "eye":
        source.hide_set(True)
    elif state == "disabled in viewports":
        source.hide_viewport = True
    elif state == "collection disabled in viewports":
        owner = _own_collection(source, "Hidden kit")
        owner.hide_viewport = True
    elif state == "collection hidden in the layer":
        owner = _own_collection(source, "Eye-hidden kit")
        _layer_collection(owner).hide_viewport = True
    else:   # A disabled parent carries it: both move after hiding, the parent's placement is read too.
        parent = bpy.data.objects.new("Kit rig", None)
        bpy.context.scene.collection.objects.link(parent)
        parent.matrix_world = FAR
        source.parent, source.matrix_parent_inverse = parent, FAR.inverted()
        bpy.context.view_layer.update()
        parent.hide_viewport = source.hide_viewport = True
        parent.location = (0.0, 0.0, 0.0)
        source.matrix_parent_inverse = Matrix()
    source.location = SPOT
    return owner


def _top_where_placed(target):
    """The result's vertices above the plate, all within the detail's footprint at ``SPOT``."""
    above = [vertex.co for vertex in target.data.vertices if vertex.co.z > 0.5 + 1e-4]
    inside = all(abs(co.x - SPOT[0]) < 0.2 + 1e-4 and abs(co.y - SPOT[1]) < 0.125 + 1e-4 for co in above)
    return bool(above) and inside and max(co.z for co in above) > 0.57, len(above)


def hidden_sources():
    states = ("eye", "disabled in viewports", "collection disabled in viewports", "collection hidden in the layer",
              "parent disabled in viewports")
    for state in states:
        for conform, keep in ((False, False), (True, True)):
            fresh()
            for collection in list(bpy.data.collections):
                bpy.data.collections.remove(collection)
            target = _plate()
            source = box_detail("Hidden detail", FAR)
            bpy.context.view_layer.update()
            owner = _hide(state, source)
            before = _visibility(source, owner)
            # By name: a hidden detail is picked in the Detail field (or by the agent), not in the viewport.
            status, facts = run(target, source, detail=source.name, conform=conform, keep_detail=keep)
            placed, count = _top_where_placed(target)
            label = state.replace(" ", "_") + ("_follow_keep" if keep else "_plain")
            kept = keep and bpy.data.objects.get("Hidden detail") == source
            after = _visibility(source, owner) if kept else None
            # Already hidden in this layer, a retained detail keeps every visibility setting exactly as it was.
            expected = before if kept else None
            check("hidden_source_inserts_where_it_is_" + label,
                  status == {'FINISHED'} and placed and (not keep or after == expected) and
                  (keep or bpy.data.objects.get("Hidden detail") is None),
                  status=sorted(status), facts=facts, vertices_above=count, before=before, after=after)


def never_evaluated_and_dependency_sources():
    """Disabled in viewports before any evaluation (no evaluated copy has ever existed), and disabled but already
    in the live graph as a dependency through animated visibility (its copy exists; its own evaluation must too)."""
    for case in ("never evaluated", "animated visibility"):
        fresh()
        for collection in list(bpy.data.collections):
            bpy.data.collections.remove(collection)
        target = _plate()
        source = box_detail("Hidden detail", Matrix.Translation(SPOT))
        source.hide_viewport = True   # Before any depsgraph update: its matrix_world is still the identity.
        if case == "animated visibility":
            source.keyframe_insert("hide_viewport", frame=1)
            source.location = (SPOT[0], SPOT[1], SPOT[2])
        bpy.context.view_layer.update()   # Its base exists now; the disabled object itself is still not evaluated.
        before = _visibility(source, None)
        status, facts = run(target, source, detail=source.name, conform=False, keep_detail=True)
        placed, count = _top_where_placed(target)
        check("hidden_source_inserts_where_it_is_" + case.replace(" ", "_"),
              status == {'FINISHED'} and placed and _visibility(source, None) == before,
              status=sorted(status), facts=facts, vertices_above=count, before=before,
              after=_visibility(source, None))


def rigid_body_scenes():
    """A detached read would build the scene's rigid-body world, whose point cache the evaluated scene shares: a
    detail disabled in viewports is refused there before any graph is built; a shown detail inserts as usual."""
    if not bpy.app.build_options.bullet:
        return   # A build without physics (the lite build) has no rigid-body world to protect.
    for shown in (False, True):
        fresh()
        target = _plate()
        source = box_detail("Detail", Matrix.Translation(SPOT))
        faller = box_detail("Faller", Matrix.Translation((4.0, 0.0, 3.0)))
        bpy.context.view_layer.objects.active = faller
        bpy.ops.rigidbody.world_add()
        bpy.ops.rigidbody.object_add()
        cache = bpy.context.scene.rigidbody_world.point_cache
        opening = (cache.frame_start, cache.frame_end, cache.is_baked, cache.is_outdated)
        source.hide_viewport = not shown
        if shown:
            status, facts = run(target, source, detail=source.name, conform=False)
            check("rigid_body_scene_inserts_a_shown_detail", status == {'FINISHED'}, status=sorted(status), facts=facts)
        else:
            _assert_cancelled("rigid_body_scene_refuses_a_disabled_detail", target, source, insert.RIGID_BODY_HIDDEN,
                              detail=source.name, conform=False)
        after = (cache.frame_start, cache.frame_end, cache.is_baked, cache.is_outdated)
        check("rigid_body_cache_untouched_" + ("shown" if shown else "disabled"), after == opening,
              opening=opening, after=after)
        bpy.ops.rigidbody.world_remove()


def simulated_and_particle_details():
    """A detail with its own point cache (cloth, particles) is refused shown or hidden: the export re-runs its
    modifiers and a detached evaluation shares the cache. A hidden detail reading a cloth object through an Object
    Info node is refused before a detached graph evaluates that cloth. An authored tool setting naming the detail
    (sculpt gravity) keeps it, while particle edit's transient pointer does not."""
    for kind in ("cloth hidden", "cloth shown", "particles hidden", "particles shown"):
        fresh()
        target = _plate()
        source = box_detail("Simulated", Matrix.Translation(SPOT))
        if kind.startswith("cloth"):
            source.modifiers.new("Cloth", 'CLOTH')
        else:
            source.modifiers.new("Emitter", 'PARTICLE_SYSTEM')
            settings = source.particle_systems[0].settings
            settings.count, settings.render_type = 4, 'OBJECT'
            settings.instance_object = box_detail("Particle", Matrix.Translation((5.0, 0.0, 0.0)))
        source.hide_viewport = kind.endswith("hidden")
        _assert_cancelled("detail_" + kind.replace(" ", "_") + "_refuses", target, source, insert.SIMULATED,
                          detail=source.name, conform=False, keep_detail=True)

    # Dynamic Paint: a configured canvas steps whatever the panel shows; a brush a canvas consumes must be kept.
    fresh()
    target = _plate()
    source = box_detail("Canvas", Matrix.Translation(SPOT))
    paint = source.modifiers.new("Paint", 'DYNAMIC_PAINT')
    with bpy.context.temp_override(object=source, active_object=source):
        bpy.ops.dpaint.type_toggle(type='CANVAS')
    paint.ui_type = 'BRUSH'
    _assert_cancelled("configured_canvas_refuses_as_simulated", target, source, insert.SIMULATED,
                      detail=source.name, conform=False, keep_detail=True)
    fresh()
    target = _plate()
    canvas = box_detail("Wall canvas", Matrix.Translation((6.0, 0.0, 0.0)))
    canvas.modifiers.new("Paint", 'DYNAMIC_PAINT')
    with bpy.context.temp_override(object=canvas, active_object=canvas):
        bpy.ops.dpaint.type_toggle(type='CANVAS')
    source = box_detail("Brush", Matrix.Translation(SPOT))
    source.modifiers.new("Paint", 'DYNAMIC_PAINT')
    with bpy.context.temp_override(object=source, active_object=source):
        bpy.ops.dpaint.type_toggle(type='BRUSH')
    _assert_cancelled("brush_a_canvas_consumes_requires_keep", target, source, insert.KEEP_REQUIRED,
                      detail=source.name, conform=False)

    # A disabled Cloth modifier never runs: the detail inserts. A simulation zone steps on evaluation: refused.
    fresh()
    target = _plate()
    source = box_detail("Disabled cloth", Matrix.Translation(SPOT))
    source.modifiers.new("Cloth", 'CLOTH').show_viewport = False
    source.modifiers["Cloth"].show_render = False
    status, facts = run(target, source, detail=source.name, conform=False, keep_detail=True)
    check("detail_with_a_disabled_cloth_inserts", status == {'FINISHED'}, status=sorted(status), facts=facts)

    fresh()
    target = _plate()
    source = box_detail("Simulation zone", Matrix.Translation(SPOT))
    group = bpy.data.node_groups.new("Steps a simulation", 'GeometryNodeTree')
    for direction in ('INPUT', 'OUTPUT'):
        group.interface.new_socket(name="Geometry", in_out=direction, socket_type='NodeSocketGeometry')
    start, end = group.nodes.new('NodeGroupInput'), group.nodes.new('NodeGroupOutput')
    zone_in, zone_out = group.nodes.new('GeometryNodeSimulationInput'), group.nodes.new('GeometryNodeSimulationOutput')
    zone_in.pair_with_output(zone_out)
    group.links.new(start.outputs["Geometry"], zone_in.inputs[0])
    group.links.new(zone_in.outputs[1], zone_out.inputs[1])
    group.links.new(zone_out.outputs[0], end.inputs["Geometry"])
    source.modifiers.new("Simulates", 'NODES').node_group = group
    _assert_cancelled("detail_with_a_simulation_zone_refuses", target, source, insert.SIMULATED,
                      detail=source.name, conform=False, keep_detail=True)

    fresh()
    target = _plate()
    cloth = box_detail("Cloth source", Matrix.Translation((6.0, 0.0, 0.0)))
    cloth.modifiers.new("Cloth", 'CLOTH')
    source = box_detail("Reads the cloth", Matrix.Translation(SPOT))
    group = bpy.data.node_groups.new("Read a cloth", 'GeometryNodeTree')
    for direction in ('INPUT', 'OUTPUT'):
        group.interface.new_socket(name="Geometry", in_out=direction, socket_type='NodeSocketGeometry')
    start, end, info, join = (group.nodes.new(name) for name in ('NodeGroupInput', 'NodeGroupOutput',
                                                                 'GeometryNodeObjectInfo', 'GeometryNodeJoinGeometry'))
    info.inputs["Object"].default_value = cloth
    group.links.new(start.outputs["Geometry"], join.inputs["Geometry"])
    group.links.new(join.outputs["Geometry"], end.inputs["Geometry"])
    source.modifiers.new("Reads", 'NODES').node_group = group
    group.links.new(info.outputs["Geometry"], join.inputs["Geometry"])
    source.hide_viewport = True
    _assert_cancelled("hidden_detail_reading_a_cloth_refuses", target, source, insert.SIMULATION_HIDDEN,
                      detail=source.name, conform=False, keep_detail=True)

    fresh()
    target = _plate()
    source = box_detail("Gravity", Matrix.Translation(SPOT))
    bpy.context.scene.tool_settings.sculpt.gravity_object = source
    try:
        _assert_cancelled("authored_tool_setting_keeps_the_detail", target, source, insert.KEEP_REQUIRED,
                          detail=source.name, conform=False)
    finally:
        bpy.context.scene.tool_settings.sculpt.gravity_object = None


def disabled_legacy_instancer():
    """Instancing on vertices is read from the object, not from a graph holding only the two operands."""
    fresh()
    target = _plate()
    source = box_detail("Instancer", Matrix.Translation(SPOT))
    child = box_detail("Instanced", Matrix.Translation(SPOT))
    child.parent, source.instance_type = source, 'VERTS'
    source.hide_viewport = True
    _assert_cancelled("disabled_vertex_instancer_refuses", target, source, insert.MIXED_GEOMETRY,
                      detail=source.name, conform=False, keep_detail=True)


def excluded_sources():
    fresh()
    for collection in list(bpy.data.collections):
        bpy.data.collections.remove(collection)
    # In two collections, one excluded: it still has a base, so it is no different from a shown detail.
    target = _plate()
    source = box_detail("Shared detail", Matrix.Translation(SPOT))
    owner = _own_collection(source, "Excluded copy")
    bpy.context.scene.collection.objects.link(source)
    _layer_collection(owner).exclude = True
    status, _facts = run(target, source, detail=source.name, conform=False)
    placed, count = _top_where_placed(target)
    check("detail_in_an_excluded_and_an_included_collection_inserts", status == {'FINISHED'} and placed,
          status=sorted(status), vertices_above=count)

    # Only excluded: refused, naming the collection to include (the outermost excluded one when nested).
    for nested in (False, True):
        for keep in (False, True):
            fresh()
            for collection in list(bpy.data.collections):
                bpy.data.collections.remove(collection)
            target = _plate()
            source = box_detail("Excluded detail", Matrix.Translation(SPOT))
            inner = _own_collection(source, "Bolts")
            excluded = inner
            if nested:
                outer = bpy.data.collections.new("Kit library")
                bpy.context.scene.collection.children.link(outer)
                bpy.context.scene.collection.children.unlink(inner)
                outer.children.link(inner)
                excluded = outer
            _layer_collection(excluded).exclude = True
            name = ("nested_" if nested else "") + ("keep" if keep else "remove")
            with patch.object(detail_insert_tool, "rpt_", wraps=detail_insert_tool.rpt_) as translate:
                _assert_cancelled("excluded_detail_refuses_" + name, target, source, insert.EXCLUDED,
                                  detail=source.name, conform=False, keep_detail=keep)
            fields = translate.call_args.kwargs if translate.called else None
            check("excluded_refusal_names_the_collection_" + name, fields == {"collections": f"'{excluded.name}'"},
                  fields=fields, expected=excluded.name)

    # Exclusion is kept per collection: with both a parent and its child excluded, both must be named; with two
    # blocked memberships, the one needing fewer inclusions is named.
    for layout in ("parent and child", "two memberships"):
        fresh()
        for collection in list(bpy.data.collections):
            bpy.data.collections.remove(collection)
        target = _plate()
        source = box_detail("Excluded detail", Matrix.Translation(SPOT))
        inner = _own_collection(source, "Bolts")
        outer = bpy.data.collections.new("Kit library")
        bpy.context.scene.collection.children.link(outer)
        bpy.context.scene.collection.children.unlink(inner)
        outer.children.link(inner)
        _layer_collection(inner).exclude = True
        _layer_collection(outer).exclude = True
        # Excluding the parent marked the child too; including the parent first is the step to take.
        expected = "'Kit library'"
        if layout == "two memberships":
            spare = bpy.data.collections.new("Spare parts")
            bpy.context.scene.collection.children.link(spare)
            spare.objects.link(source)
            _layer_collection(spare).exclude = True
            expected = "'Spare parts'"
        with patch.object(detail_insert_tool, "rpt_", wraps=detail_insert_tool.rpt_) as translate:
            _assert_cancelled("excluded_" + layout.replace(" ", "_") + "_refuses", target, source, insert.EXCLUDED,
                              detail=source.name, conform=False)
        fields = translate.call_args.kwargs if translate.called else None
        observed = fields.get("collections", "") if fields else ""
        # list_join may localize the separator; the names and their order are what must match.
        check("excluded_" + layout.replace(" ", "_") + "_names_what_to_include",
              [part.strip() for part in observed.replace("and", ",").split(",") if part.strip()] ==
              [part.strip() for part in expected.split(",")], fields=fields, expected=expected)


CASES = (hidden_sources, excluded_sources, never_evaluated_and_dependency_sources, rigid_body_scenes,
         disabled_legacy_instancer, simulated_and_particle_details)
