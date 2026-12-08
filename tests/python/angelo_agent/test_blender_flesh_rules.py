# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Flesh's rules for what it reads and what it may change, in the compiled app without a window (doc/angelo/flesh.rst,
"What Flesh reads" and "What Flesh changes"). Each check is a class the first reviews of the 2.2.0 head found, on
generic shapes (tubes, spheres, boxes, a plane), never a production asset:

* The modifier: a stored thickness that is not finite, negative or of another type never reaches a position; a loose
  vertex never moves (it is no skin); a point inside one collider and nearer another's
  surface (a seat and a hand overlapping) leaves both; a flat collider (a floor plane) presses too; a modifier that
  reorders vertices before Flesh is refused instead of read against the wrong rest shape; Apply with Subdivision after
  Flesh applies Flesh; a collider deleted from the scene, or in another scene, no longer presses; a collider collection
  holding the body works; a collider in Edit Mode still presses; a named vertex group with no weights is none of the
  body (all of it, inverted).
* The add-on: a scene collection the modifier was pointed at, and a collection two bodies share, are never changed
  (the body gets its own); a collider that reads the body back is refused, a prop parented to the body is not; a body
  Flesh may not write to (a foreign flesh_* attribute, Edit Mode) refuses before anything is written, for every body
  of the click; setup run again keeps the strain smoothing; names that are not names are refused; an edit that
  changes nothing makes no Undo step and no collection; the card's source follows its bodies by identity.
Report: ``results.json`` (observed values included).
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
import bmesh
import numpy as np
from mathutils.bvhtree import BVHTree

assert bpy.app.background
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-flesh-rules"))
OUT.mkdir(parents=True, exist_ok=True)
report = {"checks": {}, "observed": {}, "binary": bpy.app.binary_path, "success": False}
checks, observed = report["checks"], report["observed"]


def check(name, value, detail=None):
    checks[name] = bool(value)
    if detail is not None:
        observed[name] = detail


def reset():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    import addon_utils
    addon_utils.enable("angelo_agent", default_set=True)


def link(obj, scene=None):
    (scene or bpy.context.scene).collection.objects.link(obj)
    return obj


def tube(name="Tube", radius=0.1, length=1.0, rings=40, segments=24):
    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    rows = [[bm.verts.new((radius * math.cos(2 * math.pi * s / segments), radius * math.sin(2 * math.pi * s / segments),
                           -length / 2 + length * r / rings)) for s in range(segments)] for r in range(rings + 1)]
    for r in range(rings):
        for s in range(segments):
            bm.faces.new((rows[r][s], rows[r][(s + 1) % segments], rows[r + 1][(s + 1) % segments], rows[r + 1][s]))
    bm.faces.new(list(reversed(rows[0])))
    bm.faces.new(rows[-1])
    bm.normal_update()
    bm.to_mesh(mesh)
    bm.free()
    return link(bpy.data.objects.new(name, mesh))


def sphere(name, center, radius):
    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=24, v_segments=12, radius=radius)
    bm.to_mesh(mesh)
    bm.free()
    obj = link(bpy.data.objects.new(name, mesh))
    obj.location = center
    return obj


def box(name, center, size):
    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    bm.to_mesh(mesh)
    bm.free()
    obj = link(bpy.data.objects.new(name, mesh))
    obj.location, obj.scale = center, size
    return obj


def plane(name, z, size=2.0):
    mesh = bpy.data.meshes.new(name)
    h = size / 2
    mesh.from_pydata([(-h, -h, z), (h, -h, z), (h, h, z), (-h, h, z)], [], [(0, 1, 2, 3)])
    return link(bpy.data.objects.new(name, mesh))


def rigged(obj):
    data = bpy.data.armatures.new(obj.name + " Rig")
    rig = link(bpy.data.objects.new(data.name, data))
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode='EDIT')
    lower = data.edit_bones.new("Lower")
    lower.head, lower.tail = (0, 0, -0.5), (0, 0, 0)
    upper = data.edit_bones.new("Upper")
    upper.head, upper.tail, upper.parent, upper.use_connect = (0, 0, 0), (0, 0, 0.5), lower, True
    bpy.ops.object.mode_set(mode='OBJECT')
    groups = obj.vertex_groups.new(name="Lower"), obj.vertex_groups.new(name="Upper")
    for vertex in obj.data.vertices:
        t = min(1.0, max(0.0, (vertex.co.z + 0.08) / 0.16))
        t = t * t * (3 - 2 * t)
        groups[0].add([vertex.index], 1 - t, 'REPLACE')
        groups[1].add([vertex.index], t, 'REPLACE')
    obj.modifiers.new("Armature", 'ARMATURE').object = rig
    rig.pose.bones["Upper"].rotation_mode = 'XYZ'
    return rig


def bend(rig, degrees):
    rig.pose.bones["Upper"].rotation_euler = (math.radians(degrees), 0, 0)
    bpy.context.view_layer.update()


def positions(obj):
    depsgraph = bpy.context.evaluated_depsgraph_get()
    mesh = obj.evaluated_get(depsgraph).to_mesh()
    co = np.empty(len(mesh.vertices) * 3)
    mesh.vertices.foreach_get("co", co)
    obj.evaluated_get(depsgraph).to_mesh_clear()
    return (np.array(obj.matrix_world) @ np.c_[co.reshape(-1, 3), np.ones(len(co) // 3)].T).T[:, :3]


def flesh_of(obj):
    return next((m for m in obj.modifiers if m.type == 'FLESH'), None)


def plain_and_fleshed(obj):
    modifier = flesh_of(obj)
    modifier.show_viewport = False
    bpy.context.view_layer.update()
    plain = positions(obj)
    modifier.show_viewport = True
    bpy.context.view_layer.update()
    return plain, positions(obj)


def inside(points, obj, tolerance=1e-4):
    """How many world-space points lie inside closed mesh ``obj`` (its nearest face's side)."""
    depsgraph = bpy.context.evaluated_depsgraph_get()
    tree = BVHTree.FromObject(obj, depsgraph)
    to_local = np.array(obj.matrix_world.inverted())
    count = 0
    for p in points:
        local = to_local @ np.r_[p, 1.0]
        hit = tree.find_nearest(local[:3])
        if hit[0] is not None and (np.asarray(local[:3]) - np.asarray(hit[0])).dot(np.asarray(hit[1])) < -tolerance:
            count += 1
    return count


def call(operator, expect=None, **arguments):
    """An operator's result; a refusal (an ERROR report raises RuntimeError through bpy.ops) is CANCELLED, its
    message kept in the report. With ``expect``, a refusal whose message lacks it is a failure of its own (a poll or
    context error is not the refusal a check is about)."""
    try:
        return operator(**arguments)
    except RuntimeError as error:
        observed.setdefault("refusals", []).append(str(error))
        if expect is not None and expect not in str(error):
            return {'REFUSED_OTHERWISE'}
        return {'CANCELLED'}


def flesh(body, colliders=(), expect=None, **extra):
    return call(bpy.ops.angelo.flesh, expect=expect, body=json.dumps(body if isinstance(body, str) else [b.name for b in body])
                if not isinstance(body, bpy.types.Object) else body.name,
                colliders=json.dumps([c.name for c in colliders]), card=False, **extra)


def colliders_op(body, action, names):
    return call(bpy.ops.angelo.flesh_colliders, action=action, body=body.name, colliders=json.dumps(names))


def settle():
    """One ordinary update with Flesh on, nothing else (no timer, no retag): the objects whose geometry that update
    evaluated, by session UID (the graph's own updates; scene membership is the graph's, MOD_flesh)."""
    evaluated = set()

    def seen(_scene, depsgraph):
        for update in depsgraph.updates:
            if isinstance(update.id, bpy.types.Object) and update.is_updated_geometry:
                evaluated.add(update.id.original.session_uid)
    bpy.app.handlers.depsgraph_update_post.append(seen)
    try:
        bpy.context.view_layer.update()
    finally:
        bpy.app.handlers.depsgraph_update_post.remove(seen)
    return evaluated


# -- The modifier ----------------------------------------------------------------------------------------------------

def bad_thickness_case():
    reset()
    body = tube()
    rig = rigged(body)
    check("bad_thickness_setup", flesh(body) == {'FINISHED'})
    values = np.empty(len(body.data.vertices), dtype=np.float32)
    body.data.attributes["flesh_thickness"].data.foreach_get("value", values)
    values[::7], values[3::11] = np.nan, -1.0
    body.data.attributes["flesh_thickness"].data.foreach_set("value", values)
    bend(rig, 80)
    _, fleshed = plain_and_fleshed(body)
    check("nan_or_negative_thickness_stays_finite", bool(np.isfinite(fleshed).all()))
    # Another type under the same name is never read as Flesh's (it is measured instead).
    reset()
    body = tube()
    rig = rigged(body)
    body.data.attributes.new("flesh_thickness", 'INT', 'POINT')
    body.modifiers.new("Flesh", 'FLESH')
    bend(rig, 80)
    plain, fleshed = plain_and_fleshed(body)
    moved = np.linalg.norm(fleshed - plain, axis=1)
    check("other_type_thickness_measured_instead", bool(np.isfinite(fleshed).all()) and moved.max() > 0.01,
          float(moved.max()))


def overlap_case():
    """A seat and a hand overlapping on a tube: a point inside the seat can be nearer the hand's surface."""
    reset()
    body = tube(rings=60, segments=32)
    rigged(body)
    seat = box("Seat", (0.0, -0.12, 0.0), (0.3, 0.1, 0.6))
    hand = sphere("Hand", (0.0, -0.06, 0.05), 0.07)
    check("overlap_setup", flesh(body, [seat, hand]) == {'FINISHED'})
    plain, fleshed = plain_and_fleshed(body)
    before = inside(plain, seat) + inside(plain, hand)
    after_seat, after_hand = inside(fleshed, seat), inside(fleshed, hand)
    check("overlap_leaves_both_colliders", before > 0 and after_seat == 0 and after_hand == 0,
          [before, after_seat, after_hand])


def floor_case():
    """A floor pressed into a limb's side (a body lying on the ground), the fold rule on as by default. (Pressed
    end-on, a tube's end rows would fold onto its cap: the fold rule holds them, a stated limit.)"""
    reset()
    body = tube(rings=60, segments=32)
    rigged(body)
    floor = plane("Floor", 0.0, size=2.0)
    floor.rotation_euler = (math.radians(-90), 0, 0)   # Its normal along +y,
    floor.location.y = -0.08                           # 2 cm into the tube's side.
    check("floor_setup", flesh(body, [floor]) == {'FINISHED'})
    plain, fleshed = plain_and_fleshed(body)
    # Along the limb. The rows beside each end's n-gon cap (within two rows of it) would fold onto the cap when
    # flattened, and the fold rule holds them: the stated limit for a push through another part of the body.
    limb = np.abs(plain[:, 2]) < 0.5 - 2.5 / 60
    below = int(((plain[:, 1] < -0.08 - 1e-4) & limb).sum())
    after = int(((fleshed[:, 1] < -0.08 - 1e-4) & limb).sum())
    check("flat_collider_presses", below > 0 and after == 0, [below, after])


def loose_vertex_case():
    reset()
    body = tube()
    rigged(body)
    body.data.vertices.add(1)
    body.data.vertices[-1].co = (0.0, 0.0, 0.42)   # Loose, inside the ball below.
    body.data.update()
    ball = sphere("Ball", (0.0, 0.0, 0.42), 0.05)
    check("loose_vertex_setup", flesh(body, [ball]) == {'FINISHED'})
    plain, fleshed = plain_and_fleshed(body)
    check("loose_vertex_inside_a_collider_is_finite", bool(np.isfinite(fleshed).all()))
    # A vertex with no edge is no skin: it never moves (so reordering only loose vertices changes nothing).
    check("loose_vertex_never_moves", inside(plain[-1:], ball) == 1 and
          np.abs(fleshed[-1] - plain[-1]).max() < 1e-7)


def reorder_case():
    reset()
    body = tube()
    rig = rigged(body)
    group = bpy.data.node_groups.new("Reverse", 'GeometryNodeTree')
    group.interface.new_socket("Geometry", in_out='INPUT', socket_type='NodeSocketGeometry')
    group.interface.new_socket("Geometry", in_out='OUTPUT', socket_type='NodeSocketGeometry')
    nodes, links = group.nodes, group.links
    source, sink = nodes.new("NodeGroupInput"), nodes.new("NodeGroupOutput")
    sort, index, negate = nodes.new("GeometryNodeSortElements"), nodes.new("GeometryNodeInputIndex"), nodes.new(
        "ShaderNodeMath")
    negate.operation = 'MULTIPLY'
    negate.inputs[1].default_value = -1.0
    links.new(source.outputs[0], sort.inputs["Geometry"])
    links.new(index.outputs[0], negate.inputs[0])
    links.new(negate.outputs[0], sort.inputs["Sort Weight"])
    links.new(sort.outputs[0], sink.inputs[0])
    nodes_modifier = body.modifiers.new("Reverse", 'NODES')
    nodes_modifier.node_group = group
    body.modifiers.new("Flesh", 'FLESH')
    # Blender puts a new Flesh after the deform-only modifiers, before the sort: moved after it.
    body.modifiers.move([m.type for m in body.modifiers].index('FLESH'), len(body.modifiers) - 1)
    names = [m.type for m in body.modifiers]
    bend(rig, 80)
    plain, fleshed = plain_and_fleshed(body)
    check("reordered_vertices_never_read_against_the_wrong_rest", names[-1] == 'FLESH' and
          np.abs(fleshed - plain).max() < 1e-6, [names, float(np.abs(fleshed - plain).max())])
    body.add_rest_position_attribute = True   # The documented way: the rest shape travels with the vertices.
    plain, fleshed = plain_and_fleshed(body)
    check("reordered_with_add_rest_position_deforms", bool(np.isfinite(fleshed).all())
          and np.abs(fleshed - plain).max() > 1e-3, float(np.abs(fleshed - plain).max()))


def apply_case():
    """Apply Flesh with a Subdivision Surface after it applies Flesh (contact needs no pose)."""
    reset()
    body = tube(rings=60, segments=32)
    ball = sphere("Ball", (0.0, -0.1, 0.0), 0.06)
    flesh_modifier = body.modifiers.new("Flesh", 'FLESH')
    collection = bpy.data.collections.new("Colliders")
    collection.objects.link(ball)
    flesh_modifier.collection = collection
    body.modifiers.new("Subdivision", 'SUBSURF').levels = 1
    bpy.context.view_layer.update()
    before = inside([np.asarray(body.matrix_world @ v.co) for v in body.data.vertices], ball)
    bpy.context.view_layer.objects.active = body
    with bpy.context.temp_override(object=body, active_object=body):
        result = bpy.ops.object.modifier_apply(modifier=flesh_modifier.name)
    after = inside([np.asarray(body.matrix_world @ v.co) for v in body.data.vertices], ball)
    check("apply_with_subdivision_after_applies_flesh", result == {'FINISHED'} and before > 0 and after == 0,
          [list(result), before, after])


def apply_refusal_case():
    """Apply refuses a Flesh that is not first (before the single-user copy of a shared mesh) and one whose bake
    reports an error (a viewport-disabled Flesh has no cached error), for both Apply operators: the mesh, the modifier
    and the shape keys stay."""
    reset()
    body = tube()
    rigged(body)
    check("apply_refusal_setup", flesh(body) == {'FINISHED'})
    twin = link(body.copy())   # Shares the mesh.
    users = body.data.users
    co = np.empty(len(body.data.vertices) * 3)
    body.data.vertices.foreach_get("co", co)
    bpy.context.view_layer.objects.active = body
    with bpy.context.temp_override(object=body, active_object=body):
        result = call(bpy.ops.object.modifier_apply, expect="not first", modifier="Flesh", single_user=True)
    after = np.empty(len(body.data.vertices) * 3)
    body.data.vertices.foreach_get("co", after)
    check("apply_not_first_refused_before_single_user_copy", result == {'CANCELLED'} and flesh_of(body) is not None
          and body.data.users == users and twin.data == body.data and np.array_equal(co, after),
          [list(result), users, body.data.users])
    with bpy.context.temp_override(object=body, active_object=body):
        result = call(bpy.ops.object.modifier_apply_as_shapekey, expect="not first", modifier="Flesh")
    check("apply_as_shape_not_first_refused", result == {'CANCELLED'} and flesh_of(body) is not None
          and body.data.shape_keys is None, list(result))
    reset()
    body = tube()
    modifier = body.modifiers.new("Flesh", 'FLESH')   # First: no deform modifier before it.
    rest = body.data.attributes.new("rest_position", 'FLOAT_VECTOR', 'POINT')
    values = np.zeros(len(body.data.vertices) * 3, dtype=np.float32)
    body.data.vertices.foreach_get("co", values)
    values[5] = np.nan
    rest.data.foreach_set("vector", values)
    modifier.show_viewport = False   # No evaluation has cached the error.
    bpy.context.view_layer.update()
    bpy.context.view_layer.objects.active = body
    with bpy.context.temp_override(object=body, active_object=body):
        result = call(bpy.ops.object.modifier_apply, expect="not numbers", modifier="Flesh")
        shape = call(bpy.ops.object.modifier_apply_as_shapekey, expect="not numbers", modifier="Flesh")
    check("apply_refuses_the_bakes_own_error", result == {'CANCELLED'} and shape == {'CANCELLED'}
          and flesh_of(body) is not None and body.data.shape_keys is None, [list(result), list(shape)])
    # Shared, with Make Data Single User: the copy made for the Apply goes when its bake refuses.
    twin = link(body.copy())
    meshes, users = len(bpy.data.meshes), body.data.users
    with bpy.context.temp_override(object=body, active_object=body):
        result = call(bpy.ops.object.modifier_apply, expect="not numbers", modifier="Flesh", single_user=True)
    check("refused_bake_gives_the_shared_mesh_back", result == {'CANCELLED'} and twin.data == body.data
          and body.data.users == users and len(bpy.data.meshes) == meshes and flesh_of(body) is not None,
          [list(result), len(bpy.data.meshes) - meshes, body.data.users - users])


def keyed_shared_apply_case():
    """Apply with Make Data Single User on a shared mesh with shape keys refuses before the copy (r7): the mesh stays
    shared, no mesh, Key or Action is duplicated, and another mesh's texture space source still names it. For a valid
    first-in-stack Flesh, and (held out: the same admission serves every modifier) a Displace, and a disabled Armature
    (no rig object)."""
    for kind in ('FLESH', 'DISPLACE', 'ARMATURE'):
        reset()
        body = tube()
        ball = sphere("Ball", (0.0, -0.1, 0.0), 0.06)
        modifier = body.modifiers.new("Under Test", kind)
        if kind == 'FLESH':
            collection = bpy.data.collections.new("Colliders")
            collection.objects.link(ball)
            modifier.collection = collection
        body.shape_key_add(name="Basis")
        smile = body.shape_key_add(name="Smile")
        smile.value = 0.0
        smile.keyframe_insert("value", frame=1)
        smile.value = 1.0
        smile.keyframe_insert("value", frame=10)
        twin = link(body.copy())   # Shares the mesh.
        other = bpy.data.meshes.new("Other")
        other.texture_mesh = body.data
        bpy.context.view_layer.update()
        shared = body.data
        counts = (len(bpy.data.meshes), len(bpy.data.shape_keys), len(bpy.data.actions), shared.users)
        bpy.context.view_layer.objects.active = body
        message = "disabled" if kind == 'ARMATURE' else "shape keys"
        with bpy.context.temp_override(object=body, active_object=body):
            result = call(bpy.ops.object.modifier_apply, expect=message, modifier="Under Test", single_user=True)
        after = (len(bpy.data.meshes), len(bpy.data.shape_keys), len(bpy.data.actions), shared.users)
        check(f"keyed_shared_apply_refused_before_the_copy_{kind.lower()}",
              result == {'CANCELLED'} and body.data == shared and twin.data == shared and other.texture_mesh == shared
              and after == counts and body.modifiers.get("Under Test") is not None,
              [list(result), counts, after, body.data.name, getattr(other.texture_mesh, "name", None)])


def local_positions(obj):
    depsgraph = bpy.context.evaluated_depsgraph_get()
    mesh = obj.evaluated_get(depsgraph).to_mesh()
    co = np.empty(len(mesh.vertices) * 3)
    mesh.vertices.foreach_get("co", co)
    obj.evaluated_get(depsgraph).to_mesh_clear()
    return co.reshape(-1, 3)


def tiny_body_case():
    """Contact is the same at any body scale and place (r7, r8): a body scaled by 2^-60 is a valid basis whose float
    inverse underflows; the dent its collider makes, in the body's own space, matches the unit-scale dent, at the
    origin, and (held out) at world X = 1 turned 45 degrees about Z with the collider offset along world Y only (a
    representable float location), where composing the full inverse loses that offset against the body's
    translation; there a collider offset ten tube radii from the axis clears (a control of the clear state)."""
    dents = {}
    for scale, place in ((1.0, False), (2.0 ** -60, False), (2.0 ** -30, False), (1.0, True), (2.0 ** -60, True)):
        reset()
        body = tube(rings=60, segments=32)
        x = 1.0 if place else 0.0
        ball = sphere("Ball", (x, -0.1 * scale, 0.0), 0.06)
        ball.scale = (scale,) * 3
        body.scale = (scale,) * 3
        body.location = (x, 0.0, 0.0)
        if place:
            body.rotation_euler = ball.rotation_euler = (0.0, 0.0, math.radians(45.0))
        modifier = body.modifiers.new("Flesh", 'FLESH')
        collection = bpy.data.collections.new("Colliders")
        collection.objects.link(ball)
        modifier.collection = collection
        bpy.context.view_layer.update()
        modifier.show_viewport = False
        bpy.context.view_layer.update()
        plain = local_positions(body)
        modifier.show_viewport = True
        bpy.context.view_layer.update()
        dents[(scale, place)] = local_positions(body) - plain
        if place and scale != 1.0:
            ball.location = (x, -1.0 * scale, 0.0)
            bpy.context.view_layer.update()
            check("collider_off_the_surface_clears_a_tiny_body_away_from_the_origin",
                  np.abs(local_positions(body) - plain).max() < 1e-6,
                  float(np.abs(local_positions(body) - plain).max()))
    for key in ((2.0 ** -60, False), (2.0 ** -30, False), (2.0 ** -60, True)):
        unit = dents[(1.0, key[1])]
        check(f"tiny_body_dent_matches_unit_scale_{key[0]:g}_{key[1]}",
              np.abs(unit).max() > 1e-3 and np.abs(dents[key] - unit).max() < 1e-4,
              [float(np.abs(unit).max()), float(np.abs(dents[key] - unit).max())])


def graph_positions(obj):
    """World positions read from the view layer's graph as it stands: no refresh (a frame change's own result)."""
    depsgraph = bpy.context.view_layer.depsgraph
    mesh = obj.evaluated_get(depsgraph).to_mesh()
    co = np.empty(len(mesh.vertices) * 3)
    mesh.vertices.foreach_get("co", co)
    obj.evaluated_get(depsgraph).to_mesh_clear()
    return (np.array(obj.matrix_world) @ np.c_[co.reshape(-1, 3), np.ones(len(co) // 3)].T).T[:, :3]


def frame_change_case():
    """A static body (nothing animated) whose pressing collider is unlinked from the scene, kept in the modifier's
    collection, stops pressing at the next frame change alone (scene.frame_set runs frame_change_post, not
    depsgraph_update_post, and rebuilds the graph without the collider's edge); linked back, it presses again at the
    next one. Held out: the collider reaching the scene only through a child collection that is unlinked. Read from
    the graph right after each frame change. Then (r8) a body set up from a script and first evaluated by a frame
    change alone, with no other update: tracked from that frame on."""
    reset()
    body = tube(rings=60, segments=32)
    ball = sphere("Ball", (0.0, -0.1, 0.0), 0.06)
    modifier = body.modifiers.new("Flesh", 'FLESH')
    collection = bpy.data.collections.new("Colliders")
    collection.objects.link(ball)
    modifier.collection = collection
    bpy.context.view_layer.update()
    plain, fleshed = plain_and_fleshed(body)
    scene = bpy.context.scene
    scene.collection.objects.unlink(ball)
    scene.frame_set(scene.frame_current + 1)
    after = graph_positions(body)
    check("frame_change_stops_an_unlinked_collider", np.abs(fleshed - plain).max() > 1e-3
          and np.abs(after - plain).max() < 1e-6, float(np.abs(after - plain).max()))
    scene.collection.objects.link(ball)
    scene.frame_set(scene.frame_current + 1)
    after = graph_positions(body)
    check("frame_change_presses_a_relinked_collider", np.abs(after - fleshed).max() < 1e-6,
          float(np.abs(after - fleshed).max()))
    scene.collection.objects.unlink(ball)
    props = bpy.data.collections.new("Props")
    props.objects.link(ball)
    scene.collection.children.link(props)
    bpy.context.view_layer.update()
    pressing = np.abs(graph_positions(body) - plain).max() > 1e-3
    scene.collection.children.unlink(props)
    scene.frame_set(scene.frame_current + 1)
    after = graph_positions(body)
    check("frame_change_stops_a_collider_whose_child_collection_left", pressing
          and np.abs(after - plain).max() < 1e-6, float(np.abs(after - plain).max()))
    # Frame changes alone, from the first evaluation on.
    reset()
    scene = bpy.context.scene
    body = tube(rings=60, segments=32)
    ball = sphere("Ball", (0.0, -0.1, 0.0), 0.06)
    modifier = body.modifiers.new("Flesh", 'FLESH')
    collection = bpy.data.collections.new("Colliders")
    collection.objects.link(ball)
    modifier.collection = collection
    scene.frame_set(2)   # The body's first evaluation.
    dented = graph_positions(body)
    scene.collection.objects.unlink(ball)
    scene.frame_set(3)
    after = graph_positions(body)
    modifier.show_viewport = False
    bpy.context.view_layer.update()
    plain = graph_positions(body)
    check("body_first_evaluated_by_a_frame_change_is_tracked", np.abs(dented - plain).max() > 1e-3
          and np.abs(after - plain).max() < 1e-6,
          [float(np.abs(dented - plain).max()), float(np.abs(after - plain).max())])
    # The graph alone (Flesh keeps no Python handler for it): a collider unlinked from a child collection that stays
    # linked (the change reaching the master through its parents) stops pressing at the next frame change too.
    check("flesh_registers_no_update_handler", not any(
        getattr(f, "__module__", "").endswith(".flesh")
        for h in (bpy.app.handlers.depsgraph_update_post, bpy.app.handlers.frame_change_post) for f in h))
    body = tube(name="Graph Only", rings=60, segments=32)
    body.location = (3.0, 0.0, 0.0)
    ball = sphere("Graph Ball", (3.0, -0.1, 0.0), 0.06)
    modifier = body.modifiers.new("Flesh", 'FLESH')
    collection = bpy.data.collections.new("Graph Colliders")
    collection.objects.link(ball)
    modifier.collection = collection
    props = bpy.data.collections.new("Graph Props")
    scene.collection.children.link(props)
    props.objects.link(ball)
    scene.frame_set(4)
    dented = graph_positions(body)
    scene.collection.objects.unlink(ball)   # Still in the scene through Graph Props.
    scene.frame_set(5)
    still = graph_positions(body)
    props.objects.unlink(ball)   # Graph Props stays linked; the ball leaves the scene.
    scene.frame_set(6)
    after = graph_positions(body)
    modifier.show_viewport = False
    bpy.context.view_layer.update()
    plain = graph_positions(body)
    check("graph_alone_keeps_a_collider_still_in_the_scene", np.abs(still - dented).max() < 1e-6
          and np.abs(dented - plain).max() > 1e-3, float(np.abs(still - dented).max()))
    check("graph_alone_stops_a_collider_unlinked_from_a_linked_child", np.abs(after - plain).max() < 1e-6,
          float(np.abs(after - plain).max()))
    # The body leaving the input scene while a set scene still evaluates it: its last link in the scene removed, the
    # dent goes at that same update (the master collection's relation stands whether or not the body is in the scene).
    reset()
    scene = bpy.context.scene
    backdrop = bpy.data.scenes.new("Backdrop")
    scene.background_set = backdrop
    body = tube(name="Set Body", rings=60, segments=32)
    backdrop.collection.objects.link(body)
    ball = sphere("Set Ball", (0.0, -0.1, 0.0), 0.06)
    modifier = body.modifiers.new("Flesh", 'FLESH')
    collection = bpy.data.collections.new("Set Colliders")
    collection.objects.link(ball)
    modifier.collection = collection
    bpy.context.view_layer.update()
    dented = graph_positions(body)
    scene.collection.objects.unlink(body)   # Now evaluated through the set scene only.
    bpy.context.view_layer.update()
    evaluated = body.evaluated_get(bpy.context.view_layer.depsgraph)
    still_evaluated = evaluated is not body and evaluated.is_evaluated   # Still in the graph, through the set.
    after = graph_positions(body)
    modifier.show_viewport = False
    bpy.context.view_layer.update()
    plain = graph_positions(body)
    check("body_leaving_the_scene_stays_evaluated_through_the_set", still_evaluated)
    check("body_leaving_the_scene_through_a_set_loses_its_dent", np.abs(dented - plain).max() > 1e-3
          and np.abs(after - plain).max() < 1e-6,
          [float(np.abs(dented - plain).max()), float(np.abs(after - plain).max())])


def displace_eval_case():
    """Apply's admission before a single-user copy reads the evaluated modifier, as the Apply does (r8, r9): a shared
    mesh whose Displace strength is animated, in two scenes at different frames. Scene A's graph is evaluated first;
    scene B's evaluation then writes its own strength back to the original, while A's graph keeps A's. The pair is
    asserted before Apply. Applied in scene A: evaluated 1 (original 0) applies; evaluated 0 (original 1) is refused as
    disabled before any copy. Then the temporary graph of a hidden object and of a modifier off in the viewport, each
    with the original's strength opposite to the keys' at the scene's frame, both ways."""
    for evaluated, original in ((1.0, 0.0), (0.0, 1.0)):
        reset()
        first = bpy.context.scene
        body = tube()
        displace = body.modifiers.new("Displace", 'DISPLACE')
        displace.strength = 0.0
        displace.keyframe_insert("strength", frame=1)
        displace.strength = 1.0
        displace.keyframe_insert("strength", frame=10)
        twin = link(body.copy())
        second = bpy.data.scenes.new("Second")
        second.collection.objects.link(body)
        frames = {0.0: 1, 1.0: 10}
        first.frame_current, second.frame_current = frames[evaluated], frames[original]
        with bpy.context.temp_override(scene=first, view_layer=first.view_layers[0]):
            graph = bpy.context.evaluated_depsgraph_get()
        with bpy.context.temp_override(scene=second, view_layer=second.view_layers[0]):
            bpy.context.evaluated_depsgraph_get()   # Writes frame `original`'s strength back to the original.
        stamp = (displace.strength, body.evaluated_get(graph).modifiers["Displace"].strength)
        check(f"displace_strengths_split_{evaluated:g}", stamp == (original, evaluated), stamp)
        shared, meshes = body.data, len(bpy.data.meshes)
        with bpy.context.temp_override(scene=first, view_layer=first.view_layers[0], object=body,
                                       active_object=body):
            result = call(bpy.ops.object.modifier_apply, expect=None if evaluated else "disabled",
                          modifier="Displace", single_user=True)
        if evaluated:
            check("evaluated_enabled_displace_applies", result == {'FINISHED'} and twin.data == shared
                  and body.data != shared and body.modifiers.get("Displace") is None,
                  [list(result), stamp, observed.get("refusals", [])[-1:]])
        else:
            check("evaluated_disabled_displace_refused_before_the_copy", result == {'CANCELLED'}
                  and body.data == shared and len(bpy.data.meshes) == meshes
                  and body.modifiers.get("Displace") is not None, [list(result), stamp])
    # The temporary graph of a hidden object and of a modifier off in the viewport: it evaluates the animation at the
    # scene's frame, while the original holds the opposite strength (set after keying).
    for route in ('hidden', 'viewport_off'):
        for evaluated, original in ((1.0, 0.0), (0.0, 1.0)):
            reset()
            scene = bpy.context.scene
            body = tube()
            displace = body.modifiers.new("Displace", 'DISPLACE')
            displace.strength = 0.0
            displace.keyframe_insert("strength", frame=1)
            displace.strength = 1.0
            displace.keyframe_insert("strength", frame=10)
            twin = link(body.copy())
            if route == 'hidden':
                body.hide_viewport = True
            else:
                displace.show_viewport = False
            scene.frame_current = 10 if evaluated else 1
            bpy.context.view_layer.update()   # The main graph settled first: its animation evaluated at this frame.
            displace.strength = original   # The original only: the temporary graph evaluates the keys.
            shared, meshes = body.data, len(bpy.data.meshes)
            with bpy.context.temp_override(object=body, active_object=body):
                result = call(bpy.ops.object.modifier_apply, expect=None if evaluated else "disabled",
                              modifier="Displace", single_user=True)
            if evaluated:
                check(f"{route}_evaluated_enabled_displace_applies", result == {'FINISHED'} and twin.data == shared
                      and body.data != shared and body.modifiers.get("Displace") is None,
                      [list(result), observed.get("refusals", [])[-1:]])
            else:
                check(f"{route}_evaluated_disabled_displace_refused_before_the_copy", result == {'CANCELLED'}
                      and body.data == shared and len(bpy.data.meshes) == meshes, list(result))


def apply_time_and_scene_case():
    """Apply's temporary graph takes the scene's own time once (frame 1 with subframe 1.0 is time 2; a frame change at
    the combined frame would add the subframe again and sample time 3), and admission reads the evaluated scene (a
    keyed Simplify subdivision cap, the original's opposite), both ways, before any copy of a shared mesh."""
    for strength_at_2, expect in ((0.0, 'refused'), (1.0, 'applied')):
        reset()
        scene = bpy.context.scene
        body = tube()
        displace = body.modifiers.new("Displace", 'DISPLACE')
        displace.strength = strength_at_2
        displace.keyframe_insert("strength", frame=2)
        displace.strength = 1.0 - strength_at_2
        displace.keyframe_insert("strength", frame=3)
        displace.show_viewport = False   # The temporary graph.
        twin = link(body.copy())
        scene.frame_current = 1
        scene.frame_subframe = 1.0   # Stored as is (frame_set would carry it into frame 2, subframe 0).
        check(f"subframe_pair_stored_{strength_at_2:g}", (scene.frame_current, scene.frame_subframe) == (1, 1.0),
              (scene.frame_current, scene.frame_subframe))
        shared, meshes = body.data, len(bpy.data.meshes)
        with bpy.context.temp_override(object=body, active_object=body):
            result = call(bpy.ops.object.modifier_apply, expect="disabled" if expect == 'refused' else None,
                          modifier="Displace", single_user=True)
        if expect == 'refused':
            check("subframe_time_refuses_a_zero_strength_before_the_copy", result == {'CANCELLED'}
                  and body.data == shared and len(bpy.data.meshes) == meshes, list(result))
        else:
            check("subframe_time_applies_a_full_strength", result == {'FINISHED'} and twin.data == shared
                  and body.data != shared and body.modifiers.get("Displace") is None, list(result))
    for evaluated_cap, original_cap in ((0, 1), (1, 0)):
        reset()
        scene = bpy.context.scene
        scene.render.use_simplify = True
        scene.render.simplify_subdivision = evaluated_cap
        scene.render.keyframe_insert("simplify_subdivision", frame=1)
        bpy.context.view_layer.update()
        scene.render.simplify_subdivision = original_cap   # The original only; the scene's keys say otherwise.
        body = tube()
        subsurf = body.modifiers.new("Subdivision", 'SUBSURF')
        subsurf.levels = 1
        subsurf.show_viewport = False   # The temporary graph, evaluated with the scene's keyed cap.
        twin = link(body.copy())
        # The split the temporary graph sees: the original's cap against the keyed cap at the scene's frame (that graph
        # evaluates the scene's animation; the main graph keeps the copied original until time changes).
        from bpy_extras import anim_utils
        bag = anim_utils.action_get_channelbag_for_slot(scene.animation_data.action, scene.animation_data.action_slot)
        curve = next(c for c in bag.fcurves if c.data_path.endswith("simplify_subdivision"))
        split = (scene.render.simplify_subdivision, round(curve.evaluate(scene.frame_current)))
        check(f"simplify_caps_split_{evaluated_cap}", split == (original_cap, evaluated_cap), split)
        shared, meshes, faces = body.data, len(bpy.data.meshes), len(body.data.polygons)
        with bpy.context.temp_override(object=body, active_object=body):
            result = call(bpy.ops.object.modifier_apply, expect="disabled" if evaluated_cap == 0 else None,
                          modifier="Subdivision", single_user=True)
        if evaluated_cap == 0:
            check("simplify_capped_subdivision_refused_before_the_copy", result == {'CANCELLED'}
                  and body.data == shared and twin.data == shared and len(bpy.data.meshes) == meshes
                  and body.modifiers.get("Subdivision") is not None, [list(result), len(bpy.data.meshes) - meshes])
        else:
            check("simplify_allowed_subdivision_applies", result == {'FINISHED'} and twin.data == shared
                  and body.data != shared and len(body.data.polygons) > faces
                  and body.modifiers.get("Subdivision") is None, [list(result), len(body.data.polygons), faces])


def scene_case():
    reset()
    body = tube(rings=60, segments=32)
    rigged(body)
    ball = sphere("Ball", (0.0, -0.1, 0.0), 0.06)
    check("scene_setup", flesh(body, [ball]) == {'FINISHED'})
    plain, fleshed = plain_and_fleshed(body)
    check("scene_collider_presses", np.abs(fleshed - plain).max() > 1e-3)
    # Flesh stays enabled from here on: nothing but the change itself may make the body evaluate again.
    bpy.context.scene.collection.objects.unlink(ball)   # What Delete does to an object with another user.
    noticed = settle()
    check("delete_reevaluates_the_body_with_flesh_on", body.session_uid in noticed)
    check("deleted_collider_no_longer_presses", np.abs(graph_positions(body) - plain).max() < 1e-6,
          float(np.abs(graph_positions(body) - plain).max()))
    other = bpy.data.scenes.new("Other")
    other.collection.objects.link(ball)
    bpy.context.view_layer.update()
    plain, fleshed = plain_and_fleshed(body)
    check("collider_of_another_scene_does_not_press", np.abs(fleshed - plain).max() < 1e-6)
    from angelo_agent import flesh_body
    check("card_lists_only_colliders_in_the_scene", flesh_body.collider_names(body, bpy.context.scene) == ())
    other.collection.objects.unlink(ball)
    bpy.context.scene.collection.objects.link(ball)   # Undo of the Delete: it presses again.
    noticed = settle()
    check("relink_reevaluates_the_body_with_flesh_on", body.session_uid in noticed)
    check("collider_back_in_the_scene_presses_again", np.abs(graph_positions(body) - plain).max() > 1e-3)
    # The collection holding the body itself: no cycle, the body is never its own collider.
    flesh_of(body).collection.objects.link(body)
    bpy.context.view_layer.update()
    plain, fleshed = plain_and_fleshed(body)
    check("collection_holding_the_body_works", bool(np.isfinite(fleshed).all()) and inside(fleshed, ball) == 0)
    # A collider in Edit Mode still presses (its faces are in the edit-mode wrapper).
    flesh_of(body).collection.objects.unlink(body)
    bpy.context.view_layer.objects.active = ball
    ball.select_set(True)
    bpy.ops.object.mode_set(mode='EDIT')
    bpy.context.view_layer.update()
    plain, fleshed = plain_and_fleshed(body)
    bpy.ops.object.mode_set(mode='OBJECT')
    check("collider_in_edit_mode_presses", np.abs(fleshed - plain).max() > 1e-3)


def unlink_case():
    """With Flesh on and nothing but the change itself: a collider unlinked from the body's collection, or from a
    child collection of it, stops pressing at the next ordinary update (the graph re-evaluates the body when a listed
    collection's members change; no timer runs in a background script). And one Flesh modifier losing a collider
    another keeps re-evaluates the body (that collection's own hierarchy)."""
    reset()
    body = tube(rings=60, segments=32)
    rigged(body)
    ball = sphere("Ball", (0.0, -0.1, 0.0), 0.06)
    check("unlink_setup", flesh(body, [ball]) == {'FINISHED'})
    plain, fleshed = plain_and_fleshed(body)
    own = flesh_of(body).collection
    own.objects.unlink(ball)
    bpy.context.view_layer.update()
    check("unlinked_collider_stops_pressing", np.abs(fleshed - plain).max() > 1e-3
          and np.abs(positions(body) - plain).max() < 1e-6, float(np.abs(positions(body) - plain).max()))
    child = bpy.data.collections.new("Child")
    own.children.link(child)
    child.objects.link(ball)
    bpy.context.view_layer.update()
    check("child_linked_collider_presses", np.abs(positions(body) - plain).max() > 1e-3)
    child.objects.unlink(ball)
    bpy.context.view_layer.update()
    check("child_unlinked_collider_stops_pressing", np.abs(positions(body) - plain).max() < 1e-6)
    child.objects.link(ball)
    bpy.context.view_layer.update()
    pressing = np.abs(positions(body) - plain).max() > 1e-3
    own.children.unlink(child)   # The populated child collection itself.
    bpy.context.view_layer.update()
    check("unlinked_child_collection_stops_pressing", pressing and np.abs(positions(body) - plain).max() < 1e-6)
    # Two Flesh modifiers, the ball in both collections: unlinking it from the first only changes the first's set.
    own.objects.link(ball)
    second = body.modifiers.new("Flesh More", 'FLESH')
    keeps = bpy.data.collections.new("Keeps")
    keeps.objects.link(ball)
    second.collection = keeps
    settle()
    own.objects.unlink(ball)
    check("one_modifier_losing_a_shared_collider_reevaluates_the_body", body.session_uid in settle())


def type_change_case():
    """A pressing collider converted in place to a type with no surface (Convert > Point Cloud, Keep Original off):
    the same object stays in the collider collection but presses no more, after the operator's own update with Flesh
    on (Convert rebuilds relations, which tags the master collection's hierarchy, MOD_flesh), read from the graph."""
    reset()
    body = tube(rings=60, segments=32)
    rigged(body)
    ball = sphere("Ball", (0.0, -0.1, 0.0), 0.06)
    check("type_change_setup", flesh(body, [ball]) == {'FINISHED'})
    plain, fleshed = plain_and_fleshed(body)
    uid = ball.session_uid
    for obj in bpy.context.view_layer.objects:
        obj.select_set(obj == ball)
    bpy.context.view_layer.objects.active = ball
    with bpy.context.temp_override(active_object=ball, object=ball, selected_objects=[ball],
                                   selected_editable_objects=[ball]):
        bpy.ops.object.convert(target='POINTCLOUD', keep_original=False)   # Its own update evaluates the graph.
    converted = next((o for o in bpy.data.objects if o.session_uid == uid), None)
    kept = converted is not None and converted.name in flesh_of(body).collection.objects
    check("converted_collider_stops_pressing", np.abs(fleshed - plain).max() > 1e-3 and kept
          and converted.type == 'POINTCLOUD' and np.abs(graph_positions(body) - plain).max() < 1e-6,
          [getattr(converted, "type", None), kept, float(np.abs(graph_positions(body) - plain).max())])


def evaluation_count_case():
    """How many times each edit evaluates the Flesh body (graph updates that evaluated its geometry, counted per update,
    not per object, through the operator's own updates and the next ordinary one): an object linked anywhere, in the
    body's scene or another, at most once (measured: once; the relation to the scene's master collection that tracks
    collider membership, MOD_flesh, doc Limits); a collider linked to or unlinked from the body's collection, and
    Convert of a collider, at least once and at most twice (measured: once, once, twice)."""
    reset()
    body = tube(rings=60, segments=32)
    rigged(body)
    ball = sphere("Ball", (0.0, -0.1, 0.0), 0.06)
    check("evaluation_count_setup", flesh(body, [ball]) == {'FINISHED'})
    settle()
    uid = body.session_uid

    def evaluations(action):
        count = [0]

        def seen(_scene, depsgraph):
            count[0] += any(isinstance(u.id, bpy.types.Object) and u.is_updated_geometry
                            and u.id.original.session_uid == uid for u in depsgraph.updates)
        bpy.app.handlers.depsgraph_update_post.append(seen)
        try:
            action()
            bpy.context.view_layer.update()
        finally:
            bpy.app.handlers.depsgraph_update_post.remove(seen)
        return count[0]
    own = flesh_of(body).collection
    other = bpy.data.scenes.new("Elsewhere")
    stranger = bpy.data.objects.new("Stranger", bpy.data.meshes.new("Stranger"))
    counts = {"other_scene_link": evaluations(lambda: other.collection.objects.link(stranger))}
    neighbour = bpy.data.objects.new("Neighbour", bpy.data.meshes.new("Neighbour"))
    counts["scene_link"] = evaluations(lambda: bpy.context.scene.collection.objects.link(neighbour))
    extra = sphere("Extra", (0.0, 0.1, 0.0), 0.06)
    settle()
    counts["collider_link"] = evaluations(lambda: own.objects.link(extra))
    counts["collider_unlink"] = evaluations(lambda: own.objects.unlink(extra))
    for obj in bpy.context.view_layer.objects:
        obj.select_set(obj == ball)
    bpy.context.view_layer.objects.active = ball

    def convert():
        with bpy.context.temp_override(active_object=ball, object=ball, selected_objects=[ball],
                                       selected_editable_objects=[ball]):
            bpy.ops.object.convert(target='POINTCLOUD', keep_original=False)
    counts["convert"] = evaluations(convert)
    check("edit_evaluations_bounded", counts["other_scene_link"] <= 1 and counts["scene_link"] <= 1
          and all(1 <= counts[k] <= 2 for k in ("collider_link", "collider_unlink", "convert")), counts)


def degenerate_collider_case():
    """A collider scaled to zero (a transform with no inverse) presses nowhere, and placed where points leave a valid
    collider it does not hold them inside it."""
    reset()
    body = tube(rings=60, segments=32)
    rigged(body)
    ball = sphere("Ball", (0.0, -0.1, 0.0), 0.06)
    flat = box("Flat", (0.0, -0.04, 0.0), (0.0, 0.0, 0.0))   # At the ball's top, where its contact leaves.
    check("degenerate_setup", flesh(body, [ball, flat]) == {'FINISHED'} or flesh_of(body) is not None)
    if flat.name not in (flesh_of(body).collection.objects if flesh_of(body).collection else []):
        flesh_of(body).collection.objects.link(flat)   # Added by hand, whatever the setup's own refusal.
    plain, fleshed = plain_and_fleshed(body)
    check("zero_scale_collider_holds_nothing_inside", inside(plain, ball) > 0 and inside(fleshed, ball) == 0
          and bool(np.isfinite(fleshed).all()), [inside(plain, ball), inside(fleshed, ball)])


def union_case():
    """Two overlapping boxes under a tube, the second's top higher: a point in their overlap leaving the first by its
    top is still inside the second, and the way out goes on past both (the review's [-2, 1] / [-1, 2] case)."""
    reset()
    body = tube(rings=60, segments=32)
    rigged(body)
    first = box("First", (-0.1, -0.15, 0.0), (0.3, 0.2, 1.2))    # Top at y = -0.05.
    second = box("Second", (0.1, -0.13, 0.0), (0.3, 0.2, 1.2))   # Top at y = -0.03, overlapping for x in [-0.05, 0.05].
    check("union_setup", flesh(body, [first, second]) == {'FINISHED'})
    # The exit search alone: no ring, no fold rule (whose holds are checked on the bodies).
    flesh_of(body).collider_influence = 0.0
    flesh_of(body).use_crease_contact = False
    plain, fleshed = plain_and_fleshed(body)
    check("union_leaves_both", inside(plain, first) + inside(plain, second) > 0 and
          inside(fleshed, first) == 0 and inside(fleshed, second) == 0,
          [inside(plain, first), inside(plain, second), inside(fleshed, first), inside(fleshed, second)])


def slabs(name, spans):
    """One collider object of several closed slabs, each across the tube's lower side: y within each span."""
    import mathutils
    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    for low, high in spans:
        matrix = mathutils.Matrix.LocRotScale((0.0, (low + high) / 2, 0.0), None, (0.6, high - low, 0.4))
        bmesh.ops.create_cube(bm, size=1.0, matrix=matrix)
    bm.to_mesh(mesh)
    bm.free()
    return link(bpy.data.objects.new(name, mesh))


def inside_each(points, obj, tolerance=1e-4):
    """Per point, whether it lies inside closed mesh ``obj`` (its nearest face's side)."""
    depsgraph = bpy.context.evaluated_depsgraph_get()
    tree = BVHTree.FromObject(obj, depsgraph)
    to_local = np.array(obj.matrix_world.inverted())
    found = []
    for p in points:
        local = to_local @ np.r_[p, 1.0]
        hit = tree.find_nearest(local[:3])
        found.append(hit[0] is not None and
                     (np.asarray(local[:3]) - np.asarray(hit[0])).dot(np.asarray(hit[1])) < -tolerance)
    return np.array(found)


def interleaved_case():
    """Two colliders that interpenetrate, each of three slabs whose spans chain along the way out (eleven surfaces
    to cross against 2C + 2 = 6 steps): the stated limit. A point the steps cannot clear takes the nearest surface
    clear of the rest, else one that takes it into no collider it was not already inside, else it stays: no point
    ever ends inside a collider it was not inside before. Held out: not the review's numbers."""
    reset()
    body = tube(rings=60, segments=32)
    rigged(body)
    first = slabs("First", ((-0.25, -0.08), (-0.06, -0.03), (-0.01, 0.02)))
    second = slabs("Second", ((-0.09, -0.05), (-0.04, 0.0), (0.01, 0.05)))
    check("interleaved_setup", flesh(body, [first, second]) == {'FINISHED'})
    flesh_of(body).collider_influence = 0.0     # The way out alone:
    flesh_of(body).use_crease_contact = False   # no ring, no fold rule.
    plain, fleshed = plain_and_fleshed(body)
    entered = 0
    for collider in (first, second):
        entered += int((inside_each(fleshed, collider) & ~inside_each(plain, collider)).sum())
    moved = np.linalg.norm(fleshed - plain, axis=1)
    check("interleaved_colliders_never_take_a_point_inside", bool(np.isfinite(fleshed).all()) and moved.max() > 1e-3
          and entered == 0, [entered, float(moved.max())])


def footprint_case():
    """A small floor under part of a tube's end: points beside its edge, below its level, stay where they are."""
    reset()
    body = tube(rings=60, segments=32)
    rigged(body)
    floor = plane("Floor", -0.45, size=0.06)
    floor.location.x = 0.1   # Covers one side of the tube's end only.
    check("footprint_setup", flesh(body, [floor]) == {'FINISHED'})
    flesh_of(body).collider_influence = 0.0   # No ring rising beside the contact: only the push-out moves points.
    plain, fleshed = plain_and_fleshed(body)
    beside = (np.abs(plain[:, 0] - 0.1) > 0.035) & (plain[:, 2] < -0.45)
    moved = np.linalg.norm(fleshed - plain, axis=1)
    check("beside_a_flat_collider_nothing_moves", beside.any() and moved[beside].max() < 1e-6,
          float(moved[beside].max()) if beside.any() else None)


def tilted_floor_case():
    """A floor turned 45 degrees through a straight tube: its bounds have depth, but only points within half the local
    thickness behind the surface itself are pressed; deeper ones stay."""
    reset()
    body = tube(rings=60, segments=32)
    rigged(body)
    floor = plane("Floor", 0.0, size=0.6)
    floor.rotation_euler = (math.radians(45), 0, 0)
    check("tilted_setup", flesh(body, [floor]) == {'FINISHED'})
    flesh_of(body).collider_influence = 0.0   # Push-out only,
    flesh_of(body).use_crease_contact = False   # by the contact rule alone.
    plain, fleshed = plain_and_fleshed(body)
    import mathutils
    to_floor = np.array(floor.matrix_world.inverted())
    local = (to_floor @ np.c_[plain, np.ones(len(plain))].T).T[:, :3]   # In the floor's own space: z is behind.
    thickness = np.empty(len(plain), dtype=np.float32)
    body.data.attributes["flesh_thickness"].data.foreach_get("value", thickness)
    footprint = (np.abs(local[:, 0]) < 0.25) & (np.abs(local[:, 1]) < 0.25)
    deep = footprint & (local[:, 2] < -0.5 * thickness - 1e-3)
    shallow = footprint & (local[:, 2] < -1e-3) & (local[:, 2] > -0.5 * thickness + 1e-3)
    moved = np.linalg.norm(fleshed - plain, axis=1)
    check("tilted_floor_leaves_deep_points", deep.any() and moved[deep].max() < 1e-6,
          float(moved[deep].max()) if deep.any() else None)
    check("tilted_floor_presses_shallow_points", shallow.any() and moved[shallow].min() > 1e-4,
          float(moved[shallow].min()) if shallow.any() else None)
    del mathutils


def huge_thickness_case():
    """A finite but huge stored thickness (near FLT_MAX), with a loose vertex far away (2e19): held to the size of
    the skin (a loose point is none of it), so the result is the one an explicitly clamped thickness gives."""
    reset()
    body = tube()
    rigged(body)
    body.data.vertices.add(1)
    body.data.vertices[-1].co = (2.0e19, 0.0, 0.0)
    body.data.update()
    ball = sphere("Ball", (0.0, -0.1, 0.0), 0.06)
    check("huge_setup", flesh(body, [ball]) == {'FINISHED'})
    skin = np.array([v.co for v in body.data.vertices][:-1], dtype=np.float64)
    size = float(np.linalg.norm(skin.max(axis=0) - skin.min(axis=0)))
    values = np.full(len(body.data.vertices), 3.0e38, dtype=np.float32)   # Finite, near FLT_MAX.
    body.data.attributes["flesh_thickness"].data.foreach_set("value", values)
    _, huge = plain_and_fleshed(body)
    values[:] = np.float32(size)   # The control: the cap itself, stored.
    body.data.attributes["flesh_thickness"].data.foreach_set("value", values)
    plain, clamped = plain_and_fleshed(body)
    moved = np.linalg.norm(clamped - plain, axis=1)
    check("huge_thickness_is_held_to_the_skin_size", bool(np.isfinite(huge).all()) and moved.max() > 1e-3
          and np.abs(huge - clamped).max() < 1e-5, [float(moved.max()), float(np.abs(huge - clamped).max())])


def zero_thickness_case():
    """Points with no usable thickness inside a collider stay where they are; their valid neighbours move."""
    reset()
    body = tube(rings=60, segments=32)
    rigged(body)
    ball = sphere("Ball", (0.0, -0.1, 0.0), 0.06)
    check("zero_setup", flesh(body, [ball]) == {'FINISHED'})
    plain, _ = plain_and_fleshed(body)
    inner = np.array([inside([p], ball) == 1 for p in plain])
    zero = inner & (np.arange(len(plain)) % 2 == 0)
    values = np.empty(len(plain), dtype=np.float32)
    body.data.attributes["flesh_thickness"].data.foreach_get("value", values)
    values[zero] = 0.0
    body.data.attributes["flesh_thickness"].data.foreach_set("value", values)
    _, fleshed = plain_and_fleshed(body)
    moved = np.linalg.norm(fleshed - plain, axis=1)
    valid = inner & ~zero
    check("zero_thickness_stays_inside_while_neighbours_move", zero.any() and valid.any()
          and moved[zero].max() < 1e-7 and moved[valid].min() > 1e-4,
          [int(zero.sum()), float(moved[zero].max()), float(moved[valid].min())])


def half_thickness_boundary_case():
    """A tube's end ring exactly half its thickness behind a floor: admitted as contact and cleared by the same
    boundary (the review's z = -0.125 under a floor at 0 with thickness 0.25, here at the tube's end). Exact floats:
    the end ring at -0.5, the floor at -0.375, every thickness 0.25."""
    reset()
    body = tube(rings=40, segments=24)
    floor = plane("Floor", -0.375, size=2.0)
    modifier = body.modifiers.new("Flesh", 'FLESH')
    collection = bpy.data.collections.new("Floor")
    collection.objects.link(floor)
    modifier.collection = collection
    modifier.collider_influence = 0.0         # The push-out alone:
    modifier.use_crease_contact = False       # no ring, no fold rule (end-on, it holds the end rows: a stated limit).
    values = np.full(len(body.data.vertices), 0.25, dtype=np.float32)
    body.data.attributes.new("flesh_thickness", 'FLOAT', 'POINT').data.foreach_set("value", values)
    plain, fleshed = plain_and_fleshed(body)
    end = np.abs(plain[:, 2] + 0.5) < 1e-7
    below = plain[:, 2] < -0.375
    check("half_thickness_point_is_cleared", end.any() and fleshed[below, 2].min() >= -0.375 - 1e-6,
          [int(end.sum()), float(fleshed[end, 2].min()), float(fleshed[below, 2].min())])


def rest_nan_case():
    reset()
    body = tube()
    rig = rigged(body)
    check("rest_nan_setup", flesh(body) == {'FINISHED'})
    rest = body.data.attributes.new("rest_position", 'FLOAT_VECTOR', 'POINT')
    values = np.zeros(len(body.data.vertices) * 3, dtype=np.float32)
    body.data.vertices.foreach_get("co", values)
    values[5] = np.nan
    rest.data.foreach_set("vector", values)
    bend(rig, 80)
    plain, fleshed = plain_and_fleshed(body)
    check("nan_rest_leaves_the_mesh", np.abs(fleshed - plain).max() < 1e-6)
    body.data.attributes.remove(body.data.attributes["rest_position"])
    body.data.attributes.new("rest_position", 'FLOAT', 'POINT')   # Not a vector: never converted.
    plain, fleshed = plain_and_fleshed(body)
    check("scalar_rest_position_ignored", bool(np.isfinite(fleshed).all()) and np.abs(fleshed - plain).max() > 1e-3)


def vertex_group_case():
    reset()
    body = tube()
    rig = rigged(body)
    check("group_setup", flesh(body) == {'FINISHED'})
    body.vertex_groups.new(name="flesh_weight")   # Named, no weight anywhere.
    flesh_of(body).vertex_group = "flesh_weight"
    bend(rig, 80)
    plain, fleshed = plain_and_fleshed(body)
    check("empty_named_group_moves_nothing", np.abs(fleshed - plain).max() < 1e-6)
    flesh_of(body).invert_vertex_group = True
    plain, fleshed = plain_and_fleshed(body)
    check("empty_named_group_inverted_moves", np.abs(fleshed - plain).max() > 1e-3)


# -- The add-on ------------------------------------------------------------------------------------------------------

def collections_case():
    from angelo_agent import flesh_body
    reset()
    body = tube()
    rigged(body)
    ball, cube = sphere("Ball", (0, -0.1, 0), 0.05), box("Cube", (0, 0.1, 0.2), (0.05, 0.05, 0.05))
    check("collections_setup", flesh(body) == {'FINISHED'})
    props = bpy.data.collections.new("Props")   # A scene collection the agent or the person chose.
    bpy.context.scene.collection.children.link(props)
    props.objects.link(ball)
    props.objects.link(cube)
    flesh_of(body).collection = props
    check("scene_collection_remove", colliders_op(body, 'REMOVE', ["Ball"]) == {'FINISHED'})
    check("scene_collection_never_changed", set(o.name for o in props.objects) == {"Ball", "Cube"}
          and ball.name in bpy.context.scene.objects)
    check("body_gets_its_own_with_the_rest", flesh_of(body).collection != props and
          flesh_body.collider_names(body) == ("Cube",), flesh_body.collider_names(body))
    # Two bodies sharing one collection (a duplicate): an edit of one never changes the other's colliders.
    twin = body.copy()
    link(twin)
    check("duplicate_shares", flesh_of(twin).collection == flesh_of(body).collection)
    check("duplicate_add", colliders_op(twin, 'ADD', ["Ball"]) == {'FINISHED'})
    check("duplicate_original_unchanged", flesh_body.collider_names(body) == ("Cube",) and
          set(flesh_body.collider_names(twin)) == {"Cube", "Ball"},
          [flesh_body.collider_names(body), flesh_body.collider_names(twin)])
    # A collider reading the body back is refused; a prop parented to the body is not.
    other = tube("Other")
    other.location.x = 0.5
    rigged(other)
    check("other_setup", flesh(other, [body]) == {'FINISHED'})
    check("reciprocal_refused", colliders_op(body, 'ADD', ["Other"]) == {'CANCELLED'} and
          "Other" not in flesh_body.collider_names(body))
    check("nothing_new_cancels", colliders_op(body, 'ADD', ["Cube"]) == {'CANCELLED'})   # Cube is a collider already.
    prop = box("Prop", (0, -0.15, 0.1), (0.03, 0.03, 0.03))
    prop.parent = body
    check("parented_prop_allowed", colliders_op(body, 'ADD', ["Prop"]) == {'FINISHED'})
    follower = box("Follower", (0, 0.15, 0.1), (0.03, 0.03, 0.03))
    follower.constraints.new('COPY_LOCATION').target = body   # Its origin only: placement.
    check("origin_constraint_allowed", colliders_op(body, 'ADD', ["Follower"]) == {'FINISHED'})
    hub = bpy.data.objects.new("Hub", None)
    link(hub)
    hub.parent, hub.parent_type = body, 'VERTEX'
    hub.parent_vertices = (0, 0, 0)
    hung = box("Hung", (0, 0.2, -0.1), (0.03, 0.03, 0.03))
    hung.parent = hub   # Through an empty that follows the body's vertex: its shape.
    check("vertex_parent_chain_refused", colliders_op(body, 'ADD', ["Hung"]) == {'CANCELLED'})
    reader = box("Reader", (0, 0.25, -0.1), (0.03, 0.03, 0.03))
    group = bpy.data.node_groups.new("ReadBody", 'GeometryNodeTree')
    group.interface.new_socket("Geometry", in_out='INPUT', socket_type='NodeSocketGeometry')
    group.interface.new_socket("Geometry", in_out='OUTPUT', socket_type='NodeSocketGeometry')
    info = group.nodes.new("GeometryNodeObjectInfo")
    info.inputs["Object"].default_value = body   # A socket default, not a modifier input.
    join = group.nodes.new("GeometryNodeJoinGeometry")
    source, sink = group.nodes.new("NodeGroupInput"), group.nodes.new("NodeGroupOutput")
    group.links.new(source.outputs[0], join.inputs[0])
    group.links.new(info.outputs["Geometry"], join.inputs[0])
    group.links.new(join.outputs[0], sink.inputs[0])
    reader.modifiers.new("Read", 'NODES').node_group = group
    check("geometry_nodes_reader_refused", colliders_op(body, 'ADD', ["Reader"]) == {'CANCELLED'})
    wrapped = box("Wrapped", (0, 0.3, -0.1), (0.03, 0.03, 0.03))
    shrink = wrapped.constraints.new('SHRINKWRAP')
    shrink.target, shrink.mute = body, True   # Muted, yet Blender still builds its geometry relation.
    check("muted_shape_constraint_refused", colliders_op(body, 'ADD', ["Wrapped"]) == {'CANCELLED'})
    # Remove through a child collection too; Clear detaches whatever the collection held.
    child = bpy.data.collections.new("Child")
    flesh_of(body).collection.children.link(child)
    child.objects.link(cube)   # Cube now reached both directly and through the child.
    check("remove_reached_twice", colliders_op(body, 'REMOVE', ["Cube"]) == {'FINISHED'} and
          "Cube" not in flesh_body.collider_names(body), flesh_body.collider_names(body))
    only_body = bpy.data.collections.new("OnlyBody")
    only_body.objects.link(body)
    flesh_of(body).collection = only_body
    check("clear_detaches_any_collection", colliders_op(body, 'CLEAR', []) == {'FINISHED'} and
          flesh_of(body).collection is None and body.name in only_body.objects)
    # Nothing to change: no step, no collection.
    bare = tube("Bare")
    rigged(bare)
    flesh(bare)
    count = len(bpy.data.collections)
    check("empty_add_makes_no_collection", colliders_op(bare, 'ADD', ["Bare"]) == {'CANCELLED'} and
          len(bpy.data.collections) == count and flesh_of(bare).collection is None)


def preflight_case():
    reset()
    first, second = tube("First"), tube("Second")
    second.location.x = 0.5
    rigged(first)
    rigged(second)
    attribute = second.data.attributes.new("flesh_thickness", 'FLOAT', 'POINT')
    attribute.data.foreach_set("value", np.full(len(second.data.vertices), 7.0, dtype=np.float32))
    result = flesh([first, second], expect="flesh_thickness")
    values = np.empty(len(second.data.vertices), dtype=np.float32)
    second.data.attributes["flesh_thickness"].data.foreach_get("value", values)
    check("foreign_attribute_refused_before_any_write", result == {'CANCELLED'} and flesh_of(first) is None and
          flesh_of(second) is None and bool((values == 7.0).all()), list(result))
    reset()
    body = tube()
    rigged(body)
    bpy.context.view_layer.objects.active = body
    body.select_set(True)
    bpy.ops.object.mode_set(mode='EDIT')
    result = flesh(body, expect="Edit Mode")
    bpy.ops.object.mode_set(mode='OBJECT')
    check("edit_mode_body_refused", result == {'CANCELLED'} and flesh_of(body) is None, list(result))
    other = tube("Other")
    other.location.x = 0.5
    bpy.context.view_layer.objects.active = other
    for obj in bpy.context.view_layer.objects:
        obj.select_set(obj == other)
    bpy.ops.object.mode_set(mode='EDIT')   # Another mesh in Edit Mode: Undo would record that mesh's kind of step.
    result = flesh(body, expect="Edit Mode")
    bpy.ops.object.mode_set(mode='OBJECT')
    check("another_mesh_in_edit_mode_refused", result == {'CANCELLED'} and flesh_of(body) is None, list(result))
    bpy.ops.object.mode_set(mode='SCULPT')   # Any mode with its own Undo (Sculpt, Particle Edit, painting).
    result = flesh(body, expect="Object Mode")
    bpy.ops.object.mode_set(mode='OBJECT')
    check("another_mode_refused", result == {'CANCELLED'} and flesh_of(body) is None, list(result))
    # Run again: the person's strain smoothing stays; Measure Body sizes it again.
    check("rerun_setup", flesh(body) == {'FINISHED'})
    flesh_of(body).smooth_iterations = 6
    flesh(body)
    check("rerun_keeps_smoothing", flesh_of(body).smooth_iterations == 6)
    # Names that are not names.
    for given in ("42", '{"a": 1}', "[1, 2]", "[]"):
        check("not_names_refused_%s" % given.strip("[]{}\" :").replace(" ", "") or "empty",
              call(bpy.ops.angelo.flesh, body=given, card=False) == {'CANCELLED'})
    check("collider_op_empty_body_list",
          call(bpy.ops.angelo.flesh_colliders, action='ADD', body="[]") == {'CANCELLED'})


def mode_case():
    """Measure Body in Sculpt Mode on the body itself is refused (its Undo step would be the sculpt's), and the card's
    Remove checks every body first: a second body whose mesh is in Edit Mode through an object in another scene stops
    the whole Remove, names that object, and pushes no step."""
    from angelo_agent import flesh as flesh_ops
    reset()
    body = tube()
    rigged(body)
    check("mode_setup", flesh(body) == {'FINISHED'})
    values = np.empty(len(body.data.vertices), dtype=np.float32)
    body.data.attributes["flesh_thickness"].data.foreach_get("value", values)
    body.data.attributes["flesh_thickness"].data.foreach_set("value", values * 2.0)
    bpy.context.view_layer.objects.active = body
    for obj in bpy.context.view_layer.objects:
        obj.select_set(obj == body)
    bpy.ops.object.mode_set(mode='SCULPT')
    with bpy.context.temp_override(object=body, active_object=body):
        result = call(bpy.ops.angelo.flesh_measure, expect="Object Mode")
    bpy.ops.object.mode_set(mode='OBJECT')
    after = np.empty(len(body.data.vertices), dtype=np.float32)
    body.data.attributes["flesh_thickness"].data.foreach_get("value", after)
    check("measure_in_sculpt_mode_refused", result == {'CANCELLED'} and np.array_equal(after, values * 2.0),
          list(result))
    second = tube("Second")
    second.location.x = 0.5
    rigged(second)
    check("mode_second_setup", flesh(second) == {'FINISHED'})
    other = bpy.data.scenes.new("Elsewhere")
    editor = bpy.data.objects.new("Editor", second.data)   # Shares the second body's mesh, in another scene.
    other.collection.objects.link(editor)
    layer = other.view_layers[0]
    with bpy.context.temp_override(scene=other, view_layer=layer, object=editor, active_object=editor,
                                   selected_objects=[editor]):
        layer.objects.active = editor
        bpy.ops.object.mode_set(mode='EDIT')
    live = flesh_ops.Live([body, second], None, bpy.context.scene)
    pushed = []   # The Undo steps the card would push (recorded instead of pushed).
    saved = flesh_ops.undo_push
    flesh_ops.undo_push = lambda message, window=None: pushed.append(message)
    try:
        answer = live.apply("remove", None)
    finally:
        flesh_ops.undo_push = saved
    with bpy.context.temp_override(scene=other, view_layer=layer, object=editor, active_object=editor,
                                   selected_objects=[editor]):
        bpy.ops.object.mode_set(mode='OBJECT')
    check("card_remove_checks_every_body_first", answer is False and flesh_of(body) is not None
          and flesh_of(second) is not None and live.editing == "Editor" and not pushed,
          [answer, live.editing, pushed])
    # The window's view layer counts as well as the context's: undo_push pushes in the window, which shows its own
    # scene (a scene override's context shows another).
    import types
    other.collection.objects.link(body)   # The first body, also in the other scene, sculpted there,
    hidden = bpy.data.collections.new("Hidden Here")   # and here in a collection this view layer excludes.
    bpy.context.scene.collection.children.link(hidden)
    hidden.objects.link(body)
    bpy.context.scene.collection.objects.unlink(body)
    bpy.context.view_layer.layer_collection.children[hidden.name].exclude = True
    with bpy.context.temp_override(scene=other, view_layer=layer, object=body, active_object=body,
                                   selected_objects=[body]):
        layer.objects.active = body
        bpy.ops.object.mode_set(mode='SCULPT')
    check("the_windows_view_layer_counts", flesh_ops.editing(window=types.SimpleNamespace(view_layer=layer)) == body.name)
    context_sees = flesh_ops.editing()   # This view layer excludes the body: only the per-body check can stop it.
    live = flesh_ops.Live([body], None, bpy.context.scene)
    strength = flesh_of(body).strength
    answer = live.apply("strength", strength + 0.5)
    with bpy.context.temp_override(scene=other, view_layer=layer, object=body, active_object=body,
                                   selected_objects=[body]):
        bpy.ops.object.mode_set(mode='OBJECT')
    check("card_refuses_a_body_in_another_mode_elsewhere", answer is False and live.editing == body.name
          and flesh_of(body).strength == strength and body.name not in bpy.context.view_layer.objects
          and context_sees is None, [answer, live.editing, context_sees])


def implicit_camera_case():
    """An Object Solver reads the scene camera with no pointer of its own; a camera vertex-parented to the body makes
    the solver-constrained object read the body's shape: refused. Without the solver, the same object is accepted."""
    from angelo_agent import flesh_body
    reset()
    body = tube()
    rigged(body)
    check("camera_setup", flesh(body) == {'FINISHED'})
    camera = link(bpy.data.objects.new("Camera", bpy.data.cameras.new("Camera")))
    camera.parent, camera.parent_type = body, 'VERTEX'
    camera.parent_vertices = (0, 0, 0)
    bpy.context.scene.camera = camera
    solved = box("Solved", (0, 0.2, 0.0), (0.03, 0.03, 0.03))
    solved.constraints.new('OBJECT_SOLVER')
    plain_prop = box("Plain", (0, -0.2, 0.0), (0.03, 0.03, 0.03))
    check("solver_reading_the_scene_camera_refused", colliders_op(body, 'ADD', ["Solved"]) == {'CANCELLED'}
          and "Solved" not in flesh_body.collider_names(body))
    check("same_prop_without_solver_allowed", colliders_op(body, 'ADD', ["Plain"]) == {'FINISHED'})
    # Reached indirectly: the solver on a parent linked to no scene, which the graph still builds through its child
    # (and adds the scene camera's edge). Object Solver, and Follow Track on the active clip with a track named.
    for kind in ('OBJECT_SOLVER', 'FOLLOW_TRACK'):
        hub = bpy.data.objects.new("Hub " + kind, None)   # In no scene.
        constraint = hub.constraints.new(kind)
        if kind == 'FOLLOW_TRACK':
            constraint.use_active_clip, constraint.track = True, "Track"
        child = box("Child " + kind, (0, 0.3, 0.0), (0.03, 0.03, 0.03))
        child.parent = hub
        check("indirect_solver_reading_the_scene_camera_refused_" + kind.lower(),
              colliders_op(body, 'ADD', [child.name]) == {'CANCELLED'}
              and child.name not in flesh_body.collider_names(body))
    # The body in two scenes, the second's camera vertex-parented to it, the first's independent; a solver-constrained
    # prop in the first scene only is still refused (r8): linked into the second later, it would close the cycle there,
    # and nothing checks again then.
    first = bpy.context.scene
    second = bpy.data.scenes.new("Second")
    second.collection.objects.link(body)
    second.camera = camera
    first.camera = link(bpy.data.objects.new("Free Camera", bpy.data.cameras.new("Free Camera")))
    only_first = box("Only First", (0, 0.25, 0.0), (0.03, 0.03, 0.03))
    only_first.constraints.new('OBJECT_SOLVER')
    check("solver_refused_by_another_scene_of_the_body", colliders_op(body, 'ADD', ["Only First"]) == {'CANCELLED'}
          and "Only First" not in flesh_body.collider_names(body))


def flesh_body_names(body):
    from angelo_agent import flesh_body
    return flesh_body.collider_names(body)


def card_scene_case():
    """The card's Add Selected takes only objects in the card's scene, and a card whose scene is gone has no bodies."""
    from angelo_agent import flesh as flesh_ops
    reset()
    body = tube()
    rigged(body)
    check("card_scene_setup", flesh(body) == {'FINISHED'})
    there = bpy.data.scenes.new("There")
    there.collection.objects.link(body)
    here_only = box("Here Only", (0, 0.2, 0.0), (0.03, 0.03, 0.03))   # In the context's scene, not the card's.
    for obj in bpy.context.view_layer.objects:
        obj.select_set(obj == here_only)
    live = flesh_ops.Live([body], None, there)
    check("add_selected_skips_other_scenes", live.snapshot().selectable == (), live.snapshot().selectable)
    # Asked with no window showing its scene (a background script, a scene override, a timer): bound to the scene.
    from angelo_agent import card_host, card_scene
    asked = []
    saved = card_host.request, card_host.pump
    card_host.request = lambda card, scene=None: asked.append((card, scene))
    card_host.pump = lambda ready: False
    try:
        flesh_ops.open_card([body], None, there)
    finally:
        card_host.request, card_host.pump = saved
    queued = asked[0][0] if asked else None
    check("card_binds_the_scene_setup_wrote", len(asked) == 1 and asked[0][1] == there)
    card_scene.bind(queued, asked[0][1])
    bpy.data.scenes.remove(there)
    check("card_of_a_gone_scene_has_no_bodies", live.bodies() == [])
    check("queued_card_of_a_gone_scene_leaves_the_queue",
          not card_scene.can_show(queued, bpy.context.window_manager))
    # A stale row: its pair (body, collider) no longer holds once its body left the scene, and the next body that
    # shares the collider keeps it.
    first, second = tube("First"), tube("Second")
    second.location.x = 0.5
    rigged(first)
    rigged(second)
    shared = sphere("Shared", (0.0, -0.1, 0.0), 0.06)
    check("stale_pair_setup", flesh(first, [shared]) == {'FINISHED'} and flesh(second, [shared]) == {'FINISHED'})
    live = flesh_ops.Live([first, second], None, bpy.context.scene)
    row = (first.session_uid, shared.session_uid)
    bpy.context.scene.collection.objects.unlink(first)
    live.apply("drop_collider", row)
    check("stale_row_removes_nothing_from_the_next_body", "Shared" in flesh_body_names(second))


def one_scene_case():
    """W-20: the launcher writes only to bodies and colliders in its own scene."""
    reset()
    here, away = tube("Here"), tube("Away")
    rigged(here)
    rigged(away)
    other = bpy.data.scenes.new("Other")
    other.collection.objects.link(away)
    bpy.context.scene.collection.objects.unlink(away)
    check("body_of_another_scene_refused", flesh(away) == {'CANCELLED'} and flesh_of(away) is None)
    ball = sphere("Ball", (0.0, -0.1, 0.0), 0.06)
    other.collection.objects.link(ball)
    bpy.context.scene.collection.objects.unlink(ball)
    check("collider_of_another_scene_left_out", flesh(here, [ball]) == {'FINISHED'} and
          flesh_of(here).collection is None)


def card_identity_case():
    from angelo_agent import flesh as flesh_ops
    reset()
    body, other = tube("Body"), tube("Spare")
    other.location.x = 0.5
    rigged(body)
    rigged(other)
    check("identity_setup", flesh(body) == {'FINISHED'} and flesh(other) == {'FINISHED'})
    live = flesh_ops.Live([body], None, bpy.context.scene)
    body.name = "Renamed"
    other.name = "Body"   # Another fleshed body takes the card's body's old name.
    check("card_follows_a_rename", live.snapshot().bodies == ("Renamed",), live.snapshot().bodies)
    live.apply("remove", None)
    check("card_remove_touches_only_its_body", flesh_of(bpy.data.objects["Renamed"]) is None and
          flesh_of(bpy.data.objects["Body"]) is not None)
    # Show: bodies shown and hidden at once all take one state.
    a, b = tube("A"), tube("B")
    rigged(a)
    rigged(b)
    flesh([a, b])
    flesh_of(b).show_viewport = False
    flesh_ops.Live([a, b], None, bpy.context.scene).apply("show", None)
    check("show_sets_one_state", flesh_of(a).show_viewport == flesh_of(b).show_viewport)


def main():
    try:
        for case in (bad_thickness_case, overlap_case, floor_case, loose_vertex_case, reorder_case, apply_case,
                     apply_refusal_case, keyed_shared_apply_case, displace_eval_case, apply_time_and_scene_case,
                     tiny_body_case, frame_change_case,
                     scene_case, unlink_case, type_change_case, evaluation_count_case, degenerate_collider_case, union_case, interleaved_case, footprint_case, tilted_floor_case,
                     huge_thickness_case, zero_thickness_case, half_thickness_boundary_case, rest_nan_case,
                     vertex_group_case, collections_case, preflight_case, mode_case, implicit_camera_case,
                     card_scene_case, one_scene_case, card_identity_case):
            try:
                case()
            except Exception:
                checks[case.__name__ + "_ran"] = False
                observed[case.__name__ + "_ran"] = traceback.format_exc()
        report["success"] = bool(checks) and all(checks.values())
    except Exception:
        report["error"] = traceback.format_exc()
    (OUT / "results.json").write_text(json.dumps(report, indent=1))
    print("FLESH_RULES_RESULTS", json.dumps({"success": report["success"],
                                             "failed": [k for k, v in checks.items() if not v],
                                             "error": report.get("error")}), flush=True)


main()
