# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Blender suite: Hand Grab judges the mesh Blender displays, follows a prop's dependencies, winds the body once
and keys the layer that plays.

Run through the native runner, ``run_native_suites.py`` (entry in ``native_suite_manifest``). PARTS (default all):

* ``displayed``: a skinned metaball hand under Subdivision and a Displace (outward, none, inward) with rods at ordinary
  placements. Measured independently on the evaluated mesh (a float attribute this test writes on the hand region's
  vertices, carried and interpolated by the modifiers, says which displayed vertex is the hand's): every FINISHED grab keeps the clearance and touches the rod; a grab FINISHED with
  no displacement is refused once the displayed fingers swell into the rod, and a refused grab leaves the pose.
* ``follows``: the read-only solve's prop dependence (``hand_grab_drive._follows``): a prop that reads the armature
  through a Geometry Nodes Object Info node, a modifier input, an Empty hanging from a bone, a bone parent or an object
  parent counts as following; a plain prop, or one whose node group reads a plain object, does not.
* ``mirrored``: a mesh mirrored relative to its armature (mirrored data, negative object scale, the same shape in the
  world): the body as a collider still reads a point inside the forearm as inside, from the displayed body (Blender's
  evaluated triangles) and from the rig's model of it.
* ``instances``: a rod that is itself an instance collides as the rod does; Flesh is checked; the identity path's
  body collider is Blender's own tessellation. Stacks that build geometry on the skin: ``test_blender_hand_grab_stacks``.
* ``layers``: an Action whose only curves for the slot sit, muted, on a muted upper layer: keying writes the playing
  bottom layer and leaves the upper layer's curve as it was.
* ``replay``: what each route can reproduce (Codex r10): a rod drawn only as an emitter with Show Emitter off has no
  surface and is refused by name, with it on it grabs as the plain rod; a node group instancing a vertex instancer
  names that instancer; a Vertex Weight Mix before the Armature withholds the read-only solve; a staged grab names a
  baked Cloth that a Shrinkwrap prop reads; every Simplify setting (child particles too) is recorded and an animated
  one is refused, in an NLA strip too (Codex r11); a prop made only of Geometry Nodes instances with Show
  Instancer off grabs as the plain rod (Blender draws them); a disabled Armature modifier withholds the read-only
  solve; a simulated emitter on an object a prop's particles instance is named, a disabled scatter follows nothing,
  a rigid body is a simulation and a prop reached first for its placement is still walked for its shape (r12).

Found by Codex r5 on fix/v2.3.0-hand-grab-clearance; the cases are built from the rules, not from its examples.
The report (``ANGELO_QA_DIR``/hand-grab-displayed-<part>.json) carries every trial's row.
"""

import os, sys  # noqa: E401
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401

import json
import tempfile
import traceback
from pathlib import Path

import bpy
import numpy as np
from mathutils import Matrix

assert "--factory-startup" in sys.argv, "Use a disposable factory-startup instance"
ROOT = Path(__file__).resolve().parents[3]
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-hand-grab-displayed"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_DISABLE_DEFAULT_CHAT="1", ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
                  ANGELO_STATE_DIR=str(OUT / "state"))
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

import angelo_agent  # noqa: E402,F401
import hand_fixture_scenes as scenes  # noqa: E402
import hand_fixtures as F  # noqa: E402
import hand_grab_placements as G  # noqa: E402
from angelo_agent import hand_grab_displayed as HDS, hand_grab_drive as HD, hand_grab_read as R  # noqa: E402
from angelo_agent import hand_prop_contact as P  # noqa: E402
from angelo_agent.rig_read import Rig  # noqa: E402

CLEARANCE = 0.02
ALLOWED_R = 0.05 + 0.02   # hand_prop_settle.allowed_depth(CLEARANCE) plus a measuring tolerance (finger radii)
TOUCH_R = CLEARANCE + 0.18   # the contact band (hand_prop_digits.CONTACT_BAND) plus that tolerance
HAND = dict(side="Right", roll_seed=1)
PLACEMENTS = ((0.44, 0.39, 1.37), (0.33, 0.56, 1.88), (0.67, 0.22, 1.88), (0.56, 0.39, 1.37), (0.44, 0.56, 1.37))
report = {"checks": {}, "rows": [], "binary_path": bpy.app.binary_path, "version": bpy.app.version_string}
window = bpy.context.window_manager.windows[0]


def check(name, condition, detail=None):
    report["checks"][name] = bool(condition)
    if not condition:
        report.setdefault("failures", []).append({"check": name, "detail": str(detail)[-1500:]})


class _Win:
    scene = property(lambda self: bpy.context.scene)
    view_layer = property(lambda self: bpy.context.view_layer)


def scene():
    for collection in (bpy.data.objects, bpy.data.meshes, bpy.data.armatures, bpy.data.metaballs, bpy.data.actions,
                       bpy.data.node_groups):
        for item in list(collection):
            collection.remove(item)
    b = F.hand_bones(**HAND)
    arm = scenes._armature([b])
    body = scenes._metaball_hand(b, "Body", 0.0075, 0.024)
    bpy.ops.object.select_all(action="DESELECT")
    body.select_set(True)
    arm.select_set(True)
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.parent_set(type="ARMATURE_AUTO")
    return arm, body


def rest(arm):
    for pb in arm.pose.bones:
        pb.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
        pb.rotation_euler = (0.0, 0.0, 0.0)
    bpy.context.view_layer.update()


def pose_key(arm):
    return [tuple(round(v, 6) for v in pb.matrix_basis.to_quaternion()) for pb in arm.pose.bones]


def add_prop(arm, verts, tris, name="Rod"):
    world = np.array(arm.matrix_world)
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata((verts @ world[:3, :3].T + world[:3, 3]).tolist(), [], tris.tolist())
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    bpy.context.view_layer.update()
    return obj


def grab(arm, prop, **kw):
    bpy.ops.object.select_all(action="DESELECT")
    arm.select_set(True)
    prop.select_set(True)
    bpy.context.view_layer.objects.active = arm
    with bpy.context.temp_override(window=window, active_object=arm, object=arm, selected_objects=[arm, prop]):
        try:
            return sorted(bpy.ops.angelo.hand_grab_prop(mode="WRAP", hand_side="RIGHT", clearance=CLEARANCE, **kw)), ""
        except RuntimeError as error:
            return ["CANCELLED"], str(error)[-900:]


def displayed_hand(arm, body, hs):
    """The displayed vertices of ``hs``'s hand region (armature space), found by this test independently of the
    add-on's matching: a temporary float point attribute, 1 on the hand region's vertices and 0 elsewhere, which the
    modifiers carry and interpolate; a displayed vertex with any of it (a blend at the region's edge too) is the
    hand's."""
    attribute = body.data.attributes.new("hg_hand_probe", "FLOAT", "POINT")
    marks = np.zeros(len(body.data.vertices))
    marks[hs.mesh_index[hs.region]] = 1.0
    attribute.data.foreach_set("value", marks)
    body.data.update()
    bpy.context.view_layer.update()
    deps = bpy.context.evaluated_depsgraph_get()
    ev = body.evaluated_get(deps).to_mesh()
    co = np.array([v.co for v in ev.vertices])
    hand = np.array([d.value for d in ev.attributes["hg_hand_probe"].data]) > 1e-6
    body.evaluated_get(deps).to_mesh_clear()
    body.data.attributes.remove(body.data.attributes["hg_hand_probe"])
    body.data.update()
    bpy.context.view_layer.update()
    to_arm = np.linalg.inv(np.array(arm.matrix_world)) @ np.array(body.matrix_world)
    return (co @ to_arm[:3, :3].T + to_arm[:3, 3])[hand]


def prop_surface(arm, prop):
    inv = np.linalg.inv(np.array(arm.matrix_world)) @ np.array(prop.matrix_world)
    co = np.array([v.co for v in prop.data.vertices]) @ inv[:3, :3].T + inv[:3, 3]
    prop.data.calc_loop_triangles()
    return P.PropSurface([(co, np.array([t.vertices[:] for t in prop.data.loop_triangles]))], strict=True)


def displayed():
    arm, body = scene()
    body.modifiers.new("Subdivision", "SUBSURF").levels = 1
    displace = body.modifiers.new("Displace", "DISPLACE")
    displace.mid_level = 0.0
    bpy.context.view_layer.update()
    hs = Rig.of(_Win(), arm, body, {}).skins[0]
    r, middle = hs.finger_radius, HAND.get("middle", 0.06)
    outcome = {}
    for swell in (0.0, 1.0, -0.6):   # finger radii along the normals: none, into the rod, away from it
        displace.strength = swell * r
        for off, along, radius in PLACEMENTS:
            rest(arm)
            rig = Rig.of(_Win(), arm, body, {})
            verts, tris = G.prop_mesh("cylinder", rig.skeleton, hs.hand, rig.skins[0], middle, off, along, radius)
            prop = add_prop(arm, verts, tris)
            before = pose_key(arm)
            result, message = grab(arm, prop)
            sd, _, _ = prop_surface(arm, prop).signed_distance(displayed_hand(arm, body, hs))
            sd = sd[np.isfinite(sd)] / r
            depth, nearest = (max(0.0, -float(sd.min())), float(sd.min())) if len(sd) else (0.0, np.inf)
            tag = "%s_%s_%s_%s" % (swell, off, along, radius)
            finished = "FINISHED" in result
            outcome[(swell, off, along, radius)] = finished or message
            report["rows"].append({"swell_r": swell, "off": off, "along": along, "radius": radius,
                                   "result": result[0], "message": message, "displayed_depth_r": round(depth, 3),
                                   "displayed_nearest_r": round(nearest, 3)})
            if finished:
                check("finished_within_clearance_" + tag, depth <= ALLOWED_R, depth)
                check("finished_touches_" + tag, nearest <= TOUCH_R, nearest)
            else:
                check("refused_leaves_pose_" + tag, pose_key(arm) == before, message)
                check("refused_says_why_" + tag, "Hand grab" in message or "hand grab" in message, message)
            bpy.data.objects.remove(prop)
    plain = [k[1:] for k, done in outcome.items() if k[0] == 0.0 and done is True]
    check("a_displayed_clear_grab_commits", plain, outcome)
    check("swelling_into_the_rod_is_refused", any("inside" in str(outcome[(1.0,) + k]) for k in plain), outcome)
    check("shrinking_away_from_the_rod_is_not_a_wrap", any("no finger reached" in str(outcome[(-0.6,) + k])
                                                           for k in plain), outcome)


def follows():
    arm, body = scene()
    bone = next(b.name for b in arm.data.bones if b.use_deform)

    def cube(name):
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
        obj = bpy.data.objects.new(name, mesh)
        bpy.context.scene.collection.objects.link(obj)
        return obj

    def graph(obj, target=None, socket=False):
        tree = bpy.data.node_groups.new(obj.name + "G", "GeometryNodeTree")
        tree.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
        tree.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
        group_in, group_out = tree.nodes.new("NodeGroupInput"), tree.nodes.new("NodeGroupOutput")
        info, join = tree.nodes.new("GeometryNodeObjectInfo"), tree.nodes.new("GeometryNodeJoinGeometry")
        tree.links.new(group_in.outputs[0], join.inputs[0])
        tree.links.new(info.outputs["Geometry"], join.inputs[0])
        tree.links.new(join.outputs[0], group_out.inputs[0])
        mod = obj.modifiers.new("Nodes", "NODES")
        mod.node_group = tree
        if socket:
            item = tree.interface.new_socket("Source", in_out="INPUT", socket_type="NodeSocketObject")
            tree.links.new(group_in.outputs[item.identifier], info.inputs["Object"])
            getattr(mod.properties.inputs, item.identifier).value = target   # Blender 5.3 keeps inputs here
        else:
            info.inputs["Object"].default_value = target
        return obj

    plain = cube("Plain")
    on_object = cube("OnObject")
    on_object.parent = arm
    on_bone = cube("OnBone")
    on_bone.parent, on_bone.parent_type, on_bone.parent_bone = arm, "BONE", bone
    hanging = bpy.data.objects.new("Hanging", None)
    bpy.context.scene.collection.objects.link(hanging)
    hanging.parent, hanging.parent_type, hanging.parent_bone = arm, "BONE", bone
    bpy.context.view_layer.update()
    # An object parented to the armature object counts as following too: the shared walk reads every Object an object
    # points at (its parent among them) for its shape, so a read-only operation is withheld there (never offered
    # unchecked); hand_grab_prop checks it on the pose Blender shows instead.
    cases = {"plain": (plain, False), "parented_to_the_object": (on_object, True), "bone_parent": (on_bone, True),
             "node_reads_armature": (graph(cube("NodeArm"), arm), True),
             "node_input_reads_armature": (graph(cube("SocketArm"), arm, socket=True), True),
             "node_reads_bone_child": (graph(cube("NodeEmpty"), hanging), True),
             "node_reads_plain": (graph(cube("NodePlain"), plain), False)}
    for name, (obj, wanted) in cases.items():
        got = HD._follows(obj, arm)
        report["rows"].append({"case": name, "follows": got, "wanted": wanted})
        check("follows_" + name, got == wanted, got)


def _signed_volume(mesh):
    co = np.array([v.co for v in mesh.vertices])
    mesh.calc_loop_triangles()
    t = np.array([tri.vertices[:] for tri in mesh.loop_triangles])
    return float(np.einsum("ij,ij->i", co[t[:, 0]], np.cross(co[t[:, 1]], co[t[:, 2]])).sum()) / 6.0


def mirrored():
    found = {}
    for mirror in (False, True):
        arm, body = scene()
        outward = _signed_volume(body.data) > 0.0
        if mirror:   # the same shape drawn the same way in the world, mirrored relative to the armature
            body.data.transform(Matrix.Scale(-1.0, 4, (1.0, 0.0, 0.0)))
            body.scale.x *= -1.0
            if (_signed_volume(body.data) > 0.0) != outward:   # mirrored coordinates turned its faces inside out
                body.data.flip_normals()
        bpy.context.view_layer.update()   # a grab of the body itself is checked vertex for vertex (one rule)
        rig = Rig.of(_Win(), arm, body, {})
        hs = rig.skins[0]
        # A point inside the body outside the hand: the middle of the forearm's skin (a tube around its bone).
        arm_part = np.setdiff1d(np.arange(len(rig.skin.rest)), hs.mesh_index[hs.region])
        inside = rig.skin.rest[arm_part].mean(axis=0)[None]
        shown = HDS.read(_Win(), rig, triangles=True)
        deps = bpy.context.view_layer.depsgraph
        for how, extra in (("displayed", {"self_surface": (shown.points, shown.triangles, shown.region_mask(hs))}),
                           ("rig_model", {})):
            surf, is_self = R.read_prop_surface(deps, arm, [body], rig_mesh=body, hand_skin=hs, rig=rig, **extra)
            sd, _, _ = surf.signed_distance(inside)
            found[(mirror, how)] = float(sd[0])
            report["rows"].append({"mirrored": mirror, "read": how, "outward": outward, "arm_vertices": len(arm_part),
                                   "inside_sd": float(sd[0])})
            check("inside_reads_inside_%s_%s" % ("mirrored" if mirror else "plain", how), is_self and sd[0] < 0.0, sd)
    for how in ("displayed", "rig_model"):
        check("mirroring_changes_nothing_" + how, abs(found[(True, how)] - found[(False, how)]) < 1e-4, found)


def instances():
    """A rod that is itself an instance collides as the rod does; Flesh keeps the vertices; the identity path's body
    collider is Blender's own tessellation."""
    arm, body = scene()
    hs = Rig.of(_Win(), arm, body, {}).skins[0]
    r, middle = hs.finger_radius, HAND.get("middle", 0.06)
    placement = PLACEMENTS[0]

    def rod():
        rest(arm)
        rig = Rig.of(_Win(), arm, body, {})
        verts, tris = G.prop_mesh("cylinder", rig.skeleton, hs.hand, rig.skins[0], middle, *placement)
        return add_prop(arm, verts, tris)

    def graph(name, build):
        tree = bpy.data.node_groups.new(name, "GeometryNodeTree")
        tree.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
        tree.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
        build(tree, tree.nodes.new("NodeGroupInput"), tree.nodes.new("NodeGroupOutput"))
        return tree

    prop = rod()
    plain = grab(arm, prop)
    report["rows"].append({"case": "plain", "result": plain[0][0], "message": plain[1]})
    check("instances_plain_grab_finishes", "FINISHED" in plain[0], plain)
    bpy.data.objects.remove(prop)

    def as_instance(tree, group_in, group_out):
        node = tree.nodes.new("GeometryNodeGeometryToInstance")
        tree.links.new(group_in.outputs[0], node.inputs[0])
        tree.links.new(node.outputs[0], group_out.inputs[0])
    prop = rod()
    prop.modifiers.new("AsInstance", "NODES").node_group = graph("AsInstance", as_instance)
    bpy.context.view_layer.update()
    instanced = grab(arm, prop)
    report["rows"].append({"case": "instanced_rod", "result": instanced[0][0], "message": instanced[1]})
    check("instanced_rod_grabs_like_the_rod", instanced[0] == plain[0], (plain, instanced))
    bpy.data.objects.remove(prop)

    # A deform-only modifier of the fork's own (Flesh) keeps the vertices: checked like the plain hand, never refused.
    flesh = body.modifiers.new("Flesh", "FLESH")
    prop = rod()
    fleshed = grab(arm, prop)
    report["rows"].append({"case": "flesh", "result": fleshed[0][0], "message": fleshed[1]})
    check("flesh_is_checkable", "Flesh" not in fleshed[1] and ("FINISHED" in fleshed[0] or "Hand grab" in fleshed[1]),
          fleshed)
    bpy.data.objects.remove(prop)
    body.modifiers.remove(flesh)

    # The identity path's collider is Blender's own tessellation of the evaluated faces.
    bpy.context.view_layer.update()
    rig = Rig.of(_Win(), arm, body, {})
    shown = HDS.read(_Win(), rig, triangles=True)
    deps = bpy.context.evaluated_depsgraph_get()
    ev = body.evaluated_get(deps).to_mesh()
    ev.calc_loop_triangles()
    own = sorted(tuple(sorted(t.vertices[:])) for t in ev.loop_triangles)
    body.evaluated_get(deps).to_mesh_clear()
    mine = sorted(tuple(sorted(t)) for t in shown.triangles.tolist()) if shown.triangles is not None else None
    check("identity_triangles_are_blenders", shown.identity and mine == own,
          (shown.identity, shown.measured_on, None if mine is None else len(mine), len(own),
           [m.type for m in body.modifiers]))


def layers():
    arm, body = scene()
    rig = Rig.of(_Win(), arm, body, {})
    hs = rig.skins[0]
    verts, tris = G.prop_mesh("cylinder", rig.skeleton, hs.hand, hs, HAND.get("middle", 0.06), 0.44, 0.39, 1.37)
    prop = add_prop(arm, verts, tris)
    finger = rig.skeleton.names[hs.hand.fingers[0].joints[0]]
    path = 'pose.bones["%s"].rotation_quaternion' % finger
    action = bpy.data.actions.new("Layered")
    slot = action.slots.new(id_type="OBJECT", name=arm.name)
    bottom = action.layers.new("Base")
    bottom.strips.new(type="KEYFRAME")
    upper = action.layers.new("Upper")
    curve = upper.strips.new(type="KEYFRAME").channelbag(slot, ensure=True).fcurves.new(path, index=1)
    curve.keyframe_points.insert(1.0, 0.25)
    curve.mute, upper.mute = True, True
    anim = arm.animation_data_create()
    anim.action, anim.action_slot = action, slot
    result, message = grab(arm, prop, keyframe=True)
    report["rows"].append({"result": result[0], "message": message})
    check("layered_keys_written", "FINISHED" in result, message)
    bag = next((b for b in (s.channelbag(slot) for s in bottom.strips) if b is not None), None)
    check("keys_on_the_playing_layer", bag is not None and len(bag.fcurves) > 0, bag)
    check("upper_layer_curve_unchanged", curve.mute and len(curve.keyframe_points) == 1
          and abs(curve.keyframe_points[0].co.y - 0.25) < 1e-9, [tuple(k.co) for k in curve.keyframe_points])


def replay():
    from angelo_agent import hand_grab_ops, stage_time_map as T
    from angelo_agent.refusal_codes import RefusalError
    arm, body = scene()
    hs = Rig.of(_Win(), arm, body, {}).skins[0]
    rig = Rig.of(_Win(), arm, body, {})
    verts, tris = G.prop_mesh("cylinder", rig.skeleton, hs.hand, hs, HAND.get("middle", 0.06), *PLACEMENTS[0])

    def run(prop):
        try:
            hand_grab_ops.execute_grab(bpy.context.scene, bpy.context.view_layer, arm, body, [prop],
                                       {"mode": "WRAP", "side": "RIGHT", "clearance": CLEARANCE})
            return "FINISHED", {}
        except RefusalError as error:
            return str(error), dict(error.details or {})
        finally:
            rest(arm)

    # An emitter drawing nothing (Rendered, render type None) with Show Emitter off: Blender shows no surface.
    prop = add_prop(arm, verts, tris)
    prop.modifiers.new("Emitter", "PARTICLE_SYSTEM")
    settings = prop.particle_systems[0].settings
    settings.count, settings.display_method, settings.render_type = 4, "RENDER", "NONE"
    prop.show_instancer_for_viewport = False
    bpy.context.view_layer.update()
    hidden, details = run(prop)
    report["rows"].append({"case": "hidden_emitter", "message": hidden, "details": details})
    check("hidden_emitter_refused_by_name", details.get("blocker") == "hidden" and details.get("name") == "Rod",
          (hidden, details))
    prop.show_instancer_for_viewport = True
    bpy.context.view_layer.update()
    shown, _ = run(prop)
    check("shown_emitter_grabs", shown == "FINISHED", shown)
    bpy.data.objects.remove(prop)

    # A node group on the prop instancing an object that instances its children on its vertices: named.
    prop = add_prop(arm, verts, tris)
    holder = add_prop(arm, np.zeros((1, 3)), np.zeros((0, 3), dtype=np.int64), name="Holder")
    holder.instance_type = "VERTS"
    child = add_prop(arm, verts * 0.1, tris, name="Child")
    child.parent = holder
    tree = bpy.data.node_groups.new("Info", "GeometryNodeTree")
    tree.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    tree.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    gin, gout = tree.nodes.new("NodeGroupInput"), tree.nodes.new("NodeGroupOutput")
    info, join = tree.nodes.new("GeometryNodeObjectInfo"), tree.nodes.new("GeometryNodeJoinGeometry")
    info.inputs["Object"].default_value, info.inputs["As Instance"].default_value = holder, True
    tree.links.new(gin.outputs[0], join.inputs[0])
    tree.links.new(info.outputs["Geometry"], join.inputs[0])
    tree.links.new(join.outputs[0], gout.inputs[0])
    prop.modifiers.new("Info", "NODES").node_group = tree
    bpy.context.view_layer.update()
    nested, details = run(prop)
    report["rows"].append({"case": "nested_instancer", "message": nested, "details": details})
    check("nested_instancer_named", details.get("blocker") == "nested" and details.get("name") == "Holder",
          (nested, details))
    for obj in (prop, child, holder):
        bpy.data.objects.remove(obj)

    # A weight modifier before the Armature changes what it deforms: the read-only solve is withheld, naming it.
    prop = add_prop(arm, verts, tris)
    mix = body.modifiers.new("Mix", "VERTEX_WEIGHT_MIX")
    with bpy.context.temp_override(object=body):
        bpy.ops.object.modifier_move_to_index(modifier="Mix", index=0)
    withheld = HD.read_only_withheld(Rig.of(_Win(), arm, body, {}), 1, False, [prop])
    check("weights_before_armature_withhold_read_only", withheld and "Mix" in str(withheld[0]), withheld)
    body.modifiers.remove(mix)
    check("plain_stack_read_only_allowed", not HD.read_only_withheld(Rig.of(_Win(), arm, body, {}), 1, False, [prop]),
          [m.type for m in body.modifiers])

    # A Shrinkwrap prop reading a Cloth target: the staged copy would evaluate the Cloth from an empty cache.
    target = add_prop(arm, verts, tris, name="Draped")
    target.modifiers.new("Sim", "CLOTH")
    prop.modifiers.new("Wrap", "SHRINKWRAP").target = target
    found = HDS.staged_blocker([body, prop])
    check("staged_names_cached_target", found is not None and found[0].name == "Draped" and found[1].name == "Sim",
          found and (found[0].name, getattr(found[1], "name", None)))
    for obj in (prop, target):
        bpy.data.objects.remove(obj)

    # Geometry Nodes instances of a prop with Show Instancer off: Blender draws them, so they collide (Codex r11).
    tree = bpy.data.node_groups.new("AsInstance", "GeometryNodeTree")
    tree.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    tree.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    gin, gout = tree.nodes.new("NodeGroupInput"), tree.nodes.new("NodeGroupOutput")
    as_instance = tree.nodes.new("GeometryNodeGeometryToInstance")
    tree.links.new(gin.outputs[0], as_instance.inputs[0])
    tree.links.new(as_instance.outputs[0], gout.inputs[0])
    plain, _ = run(add_prop(arm, verts, tris, name="Plain"))
    bpy.data.objects.remove(bpy.data.objects["Plain"])
    prop = add_prop(arm, verts, tris)
    prop.modifiers.new("AsInstance", "NODES").node_group = tree
    prop.show_instancer_for_viewport = False
    bpy.context.view_layer.update()
    instanced, details = run(prop)
    report["rows"].append({"case": "instances_without_instancer", "message": instanced, "details": details})
    check("node_instances_collide_without_show_instancer", instanced == plain, (plain, instanced, details))

    # A simulated emitter on an object the prop's particles instance: the staged copy would lose its cache.
    source = add_prop(arm, verts * 0.2, tris, name="Instanced")
    source.modifiers.new("Spray", "PARTICLE_SYSTEM")
    emitter = add_prop(arm, verts, tris, name="Emitter")
    emitter.modifiers.new("Scatter", "PARTICLE_SYSTEM")
    scatter = emitter.particle_systems[0].settings
    scatter.type, scatter.render_type, scatter.instance_object = "HAIR", "OBJECT", source
    found = HDS.staged_blocker([body, emitter])
    check("staged_names_simulated_instance_source", found is not None and found[0].name == "Instanced"
          and found[1].name == "Spray", found and (found[0].name, getattr(found[1], "name", None)))
    for obj in (prop, source, emitter):
        bpy.data.objects.remove(obj)

    # Codex r12: a disabled scatter instances nothing (its source's Cloth never shows); a rigid body is a simulation;
    # a prop reached first for its placement only is still walked for its shape.
    source = add_prop(arm, verts * 0.2, tris, name="Instanced")
    source.modifiers.new("Sim", "CLOTH")
    emitter = add_prop(arm, verts, tris, name="Emitter")
    emitter.modifiers.new("Scatter", "PARTICLE_SYSTEM")
    scatter = emitter.particle_systems[0].settings
    scatter.type, scatter.render_type, scatter.instance_object = "HAIR", "OBJECT", source
    emitter.modifiers["Scatter"].show_viewport = False
    check("disabled_scatter_follows_nothing", HDS.staged_blocker([body, emitter]) is None,
          HDS.staged_blocker([body, emitter]))
    for obj in (source, emitter):
        bpy.data.objects.remove(obj)
    box = add_prop(arm, verts, tris, name="Falling")
    with bpy.context.temp_override(object=box, active_object=box, selected_objects=[box]):
        bpy.ops.rigidbody.object_add()
    found = HDS.staged_blocker([body, box])
    check("rigid_body_is_a_simulation", found is not None and found[0].name == "Falling" and found[1] is HDS.RIGID_BODY,
          found and found[0].name)
    if bpy.context.scene.rigidbody_world is not None:
        with bpy.context.temp_override(scene=bpy.context.scene):
            bpy.ops.rigidbody.world_remove()
    bpy.data.objects.remove(box)
    follower = add_prop(arm, verts, tris, name="Follower")
    leader = add_prop(arm, verts, tris, name="Leader")
    draped = add_prop(arm, verts, tris, name="Draped")
    draped.modifiers.new("Sim", "CLOTH")
    follower.constraints.new("COPY_LOCATION").target = leader   # reaches the leader for placement only
    leader.modifiers.new("Wrap", "SHRINKWRAP").target = draped
    found = HDS.staged_blocker([body, follower, leader])
    check("every_prop_walked_for_its_shape", found is not None and found[0].name == "Draped",
          found and found[0].name)
    for obj in (follower, leader, draped):
        bpy.data.objects.remove(obj)

    # A disabled Armature modifier: Blender leaves the skin in place, so the read-only solve is withheld.
    deform = next(m for m in body.modifiers if m.type == "ARMATURE")
    deform.show_viewport = False
    withheld = HD.read_only_withheld(Rig.of(_Win(), arm, body, {}), 1, False, [])
    deform.show_viewport = True
    check("disabled_armature_withholds_read_only", withheld and "off in the viewport" in str(withheld[0]), withheld)

    # Every Simplify setting as it takes effect; an animated one is refused.
    sc = bpy.context.scene
    sc.render.use_simplify = True
    settings_now = T.evaluation_settings(sc)
    check("simplify_child_particles_recorded", "simplify_child_particles" in settings_now
          and "simplify_subdivision" in settings_now, sorted(settings_now))
    sc.render.keyframe_insert("simplify_subdivision", frame=1)
    check("animated_simplify_found", T.animated_settings(sc) == ["render.simplify_subdivision"],
          T.animated_settings(sc))
    sc.animation_data_clear()
    # In an NLA strip (a meta strip's children: test_native_hand_grab_displayed, no NLA editor in background).
    sc.render.keyframe_insert("simplify_subdivision", frame=1)
    anim = sc.animation_data
    action = anim.action
    anim.action = None
    anim.nla_tracks.new().strips.new("A", 1, action)
    check("animated_simplify_found_in_nla", T.animated_settings(sc) == ["render.simplify_subdivision"],
          T.animated_settings(sc))
    sc.animation_data_clear()
    sc.render.use_simplify = False


def main(parts):
    parts = parts or ["displayed", "follows", "mirrored", "layers", "instances", "replay"]
    if not hasattr(bpy.types, "ANGELO_OT_hand_grab_prop"):
        angelo_agent.register()
    angelo_agent.ensure_deferred_registered(catch_errors=False)
    for part in parts:
        try:
            {"displayed": displayed, "follows": follows, "mirrored": mirrored, "layers": layers,
             "instances": instances, "replay": replay}[part]()
        except Exception:
            check("part_ran_" + part, False, traceback.format_exc())
    name = "hand-grab-displayed-all.json" if len(parts) > 1 else "hand-grab-displayed-%s.json" % parts[0]
    failed = [k for k, v in report["checks"].items() if not v]
    report["success"] = not failed
    (OUT / name).write_text(json.dumps(report, indent=1, default=str))
    print("HAND_GRAB_DISPLAYED", json.dumps({"checks": len(report["checks"]), "failed": failed[:40]}))
    sys.exit(1 if failed else 0)


main(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])
