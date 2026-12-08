# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Blender suite: Hand Grab checks the grab on stacks that build geometry on the skin (the maintainer's 2.3.0
ruling: Mirror, Solidify, Geometry Nodes and instancing are checked, refused narrowly only where no displayed vertex
can be mapped to its source).

Run through the native runner, ``run_native_suites.py`` (entry in ``native_suite_manifest``). PARTS (default all):

* ``mirror``: a Mirror whose plane lies well clear of the hand: the grab finishes, measured independently on the
  hand's own side; a Mirror whose plane crosses the index finger shows a copy against the hand: refused naming it,
  the pose left as it was.
* ``array``: an Array whose next copy lies far away: finishes; with a Displace after it moving every copy 1.5 finger
  radii outward, the hand is still found (Codex stacks r1: it was lost and reported clear): the fatter hand is refused
  as inside the rod with its depth, or finishes with the clearance kept on the hand's own side; one whose copy lies 1.5 finger radii off the hand
  (past the own-copy reach, ``OWN_RADII``, but against the hand): refused by name; one 0.5 finger radii off is the
  hand's own surface: never certified with any of it inside the rod.
* ``solidify``: an inward Solidify shell: finishes, the shown surface keeping the clearance; an outward shell that
  makes the hand fatter than the rod's placement allows: refused as staying inside (the solve closes the fingers on
  the cage; the check sees the shell), the pose left as it was.
* ``curves``: a node group joining the skin with a curve far from the hand: the grab finishes (Blender wraps node curves
  as legacy curves in its instance iterator; the reader reads the evaluated geometry itself).
* ``empties``: a node group on the skin instancing an Empty whose own node group makes a cube, and a plain Empty:
  the cube is read where Blender's iterator shows it (Codex stacks r4: it was skipped), the plain Empty is nothing;
  with the Empty disabled in viewports Blender draws no cube, and nothing is read (r5).
* ``instancing``: object instancing on the skin (its vertices instancing a child) stays out of 2.3.0: refused naming
  the skin, the pose left as it was.
* ``nodes``: a node group that subdivides and triangulates the skin: finishes, measured independently.
* ``studs``: cubes instanced on every skin vertex (unrealized and realized): never certified with a stud inside the rod
  past the clearance, measured independently on the displayed studs.

Independent measurement: a temporary float attribute this test writes on the hand region's vertices (carried by the
modifiers) says which displayed vertex is the hand's, and the hand's own copy is told by which side of the copy's
plane or offset it lies on; depth against the rod with the solver's distance helper only. Never the add-on's own
classification. The report (``ANGELO_QA_DIR``/hand-grab-stacks-<part>.json) carries every trial's row.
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
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-hand-grab-stacks"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_DISABLE_DEFAULT_CHAT="1", ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
                  ANGELO_STATE_DIR=str(OUT / "state"))
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

import angelo_agent  # noqa: E402,F401
import hand_fixture_scenes as scenes  # noqa: E402
import hand_fixtures as F  # noqa: E402
import hand_grab_placements as G  # noqa: E402
from angelo_agent import hand_prop_contact as P  # noqa: E402
from angelo_agent.rig_read import Rig  # noqa: E402

CLEARANCE = 0.02
ALLOWED_R = 0.05 + 0.02 + 0.02   # hand_prop_settle.allowed_depth(CLEARANCE) plus a measuring tolerance (finger radii)
HAND = dict(side="Right", roll_seed=1)
PLACEMENT = (0.44, 0.39, 1.37)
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
    bpy.context.view_layer.update()
    rig = Rig.of(_Win(), arm, body, {})
    hs = rig.skins[0]
    verts, tris = G.prop_mesh("cylinder", rig.skeleton, hs.hand, hs, HAND.get("middle", 0.06), *PLACEMENT)
    return arm, body, hs, add_prop(arm, verts, tris)


def add_prop(arm, verts, tris, name="Rod"):
    world = np.array(arm.matrix_world)
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata((verts @ world[:3, :3].T + world[:3, 3]).tolist(), [], tris.tolist())
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    bpy.context.view_layer.update()
    return obj


def pose_key(arm):
    return [tuple(round(v, 6) for v in pb.matrix_basis.to_quaternion()) for pb in arm.pose.bones]


def rest(arm):
    for pb in arm.pose.bones:
        pb.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
        pb.rotation_euler = (0.0, 0.0, 0.0)
    bpy.context.view_layer.update()


def grab(arm, prop):
    bpy.ops.object.select_all(action="DESELECT")
    arm.select_set(True)
    prop.select_set(True)
    bpy.context.view_layer.objects.active = arm
    with bpy.context.temp_override(window=window, active_object=arm, object=arm, selected_objects=[arm, prop]):
        try:
            return sorted(bpy.ops.angelo.hand_grab_prop(mode="WRAP", hand_side="RIGHT", clearance=CLEARANCE)), ""
        except RuntimeError as error:
            return ["CANCELLED"], str(error)[-900:]


def frame(arm, body, hs):
    """(index finger centre, across unit, normal unit) in world space, from the hand's own skin and frame."""
    k = next(i for i, d in enumerate(hs.hand.digits) if d.role == "index")
    centre, along, n, across = G.hand_frame(Rig.of(_Win(), arm, body, {}).skeleton, hs.hand)
    world = np.array(arm.matrix_world)
    index = hs.skin.rest[hs.part_vertices(k)].mean(axis=0)
    to = lambda v: world[:3, :3] @ v
    return world[:3, :3] @ index + world[:3, 3], to(across) / np.linalg.norm(to(across)), to(n) / np.linalg.norm(to(n))


def probe(arm, body, hs):
    """World positions of the displayed vertices with any share of the hand's region (a float attribute this test
    writes, carried and blended by the modifiers), and what the skin instances (world vertices)."""
    attribute = body.data.attributes.new("hg_stack_probe", "FLOAT", "POINT")
    marks = np.zeros(len(body.data.vertices))
    marks[hs.mesh_index[hs.region]] = 1.0
    attribute.data.foreach_set("value", marks)
    body.data.update()
    bpy.context.view_layer.update()
    deps = bpy.context.evaluated_depsgraph_get()
    ev = body.evaluated_get(deps).to_mesh()
    co = np.array([v.co for v in ev.vertices]).reshape(-1, 3)
    values = ev.attributes.get("hg_stack_probe")
    hand = np.array([d.value for d in values.data]) > 1e-6 if values is not None else np.zeros(len(co), dtype=bool)
    body.evaluated_get(deps).to_mesh_clear()
    instanced = []
    for inst in deps.object_instances:
        if inst.is_instance and inst.parent is not None and inst.parent.original == body and inst.object.type == "MESH":
            m = np.array(inst.matrix_world)
            instanced.append(np.array([v.co for v in inst.object.data.vertices]) @ m[:3, :3].T + m[:3, 3])
    body.data.attributes.remove(body.data.attributes["hg_stack_probe"])
    body.data.update()
    bpy.context.view_layer.update()
    world = np.array(body.matrix_world)
    shown = (co @ world[:3, :3].T + world[:3, 3])[hand]
    return shown, (np.concatenate(instanced) if instanced else np.zeros((0, 3)))


def depth_r(arm, prop, hs, points_world):
    """The deepest of ``points_world`` inside the rod, in finger radii (0 when none is inside)."""
    if not len(points_world):
        return 0.0
    inv = np.linalg.inv(np.array(arm.matrix_world))
    to_rod = inv @ np.array(prop.matrix_world)
    co = np.array([v.co for v in prop.data.vertices]) @ to_rod[:3, :3].T + to_rod[:3, 3]
    prop.data.calc_loop_triangles()
    surf = P.PropSurface([(co, np.array([t.vertices[:] for t in prop.data.loop_triangles]))], strict=True)
    pts = points_world @ inv[:3, :3].T + inv[:3, 3]
    sd, _, _ = surf.signed_distance(pts, reach=10.0 * hs.finger_radius, max_back_depth=10.0 * hs.finger_radius)
    sd = sd[np.isfinite(sd)]
    return max(0.0, -float(sd.min())) / hs.finger_radius if len(sd) else 0.0


def plane_empty(name, at, axis):
    """An Empty whose X axis is ``axis`` (world) at ``at``: a Mirror's plane is its YZ plane."""
    empty = bpy.data.objects.new(name, None)
    bpy.context.scene.collection.objects.link(empty)
    x = np.asarray(axis, float)
    y = np.cross([0.0, 0.0, 1.0], x) if abs(x[2]) < 0.9 else np.cross([0.0, 1.0, 0.0], x)
    y /= np.linalg.norm(y)
    z = np.cross(x, y)
    m = np.eye(4)
    m[:3, 0], m[:3, 1], m[:3, 2], m[:3, 3] = x, y, z, at
    empty.matrix_world = Matrix(m.tolist())
    bpy.context.view_layer.update()
    return empty


def finished_and_clear(label, arm, body, hs, prop, own):
    """Grab; it must finish with the hand's own displayed copy (``own``: world points -> mask) within the clearance."""
    result, message = grab(arm, prop)
    shown, _ = probe(arm, body, hs)
    mine = shown[own(shown)] if len(shown) else shown
    depth = depth_r(arm, prop, hs, mine)
    report["rows"].append({"case": label, "result": result[0], "message": message, "depth_r": round(depth, 4),
                           "points": int(len(mine))})
    check(label + "_finishes", "FINISHED" in result, message)
    check(label + "_keeps_clearance", "FINISHED" not in result or depth <= ALLOWED_R, depth)
    rest(arm)


def refused_by_name(label, arm, prop, name):
    before = pose_key(arm)
    result, message = grab(arm, prop)
    report["rows"].append({"case": label, "result": result[0], "message": message})
    check(label + "_refused_by_name", "CANCELLED" in result and name in message, message)
    check(label + "_pose_kept", pose_key(arm) == before)
    rest(arm)


def mirror():
    arm, body, hs, prop = scene()
    index, across, _n = frame(arm, body, hs)
    r = hs.finger_radius
    far = index + across * 30.0 * r
    mod = body.modifiers.new("Mirrored", "MIRROR")
    mod.mirror_object = plane_empty("Plane far", far, across)
    finished_and_clear("mirror_far", arm, body, hs, prop, lambda p: (p - far) @ across < 0.0)
    mod.mirror_object = plane_empty("Plane through", index, across)
    refused_by_name("mirror_through_the_hand", arm, prop, "Mirrored")


def array():
    arm, body, hs, prop = scene()
    index, across, _n = frame(arm, body, hs)
    mod = body.modifiers.new("Arrayed", "ARRAY")
    mod.use_relative_offset, mod.use_constant_offset = False, True
    local = np.linalg.inv(np.array(body.matrix_world))[:3, :3] @ across
    span = 40.0 * hs.finger_radius
    mod.constant_offset_displace = tuple(local * span)
    finished_and_clear("array_far", arm, body, hs, prop, lambda p: (p - index) @ across < 0.5 * span)
    push = body.modifiers.new("Pushed", "DISPLACE")   # no texture: every vertex moves by strength along its normal
    push.strength = 1.5 * hs.finger_radius
    before = pose_key(arm)
    result, message = grab(arm, prop)
    shown, _ = probe(arm, body, hs)
    depth = depth_r(arm, prop, hs, shown[(shown - index) @ across < 0.5 * span])
    report["rows"].append({"case": "array_far_displaced", "result": result[0], "message": message,
                           "depth_r": round(depth, 4)})
    check("array_far_displaced_hand_found", ("CANCELLED" in result and "inside" in message and pose_key(arm) == before)
          or ("FINISHED" in result and depth <= ALLOWED_R), (result, message, depth))
    rest(arm)
    body.modifiers.remove(push)
    mod.constant_offset_displace = tuple(local * 1.5 * hs.finger_radius)   # against the hand, past its own reach
    refused_by_name("array_against_the_hand", arm, prop, "Arrayed")
    mod.constant_offset_displace = tuple(local * 0.5 * hs.finger_radius)   # within reach: the hand's own surface
    result, message = grab(arm, prop)
    shown, _ = probe(arm, body, hs)
    depth = depth_r(arm, prop, hs, shown)
    report["rows"].append({"case": "array_overlapping", "result": result[0], "message": message,
                           "depth_r": round(depth, 4)})
    check("array_overlapping_never_certified_inside", "FINISHED" not in result or depth <= ALLOWED_R, (result, depth))
    rest(arm)


def solidify():
    arm, body, hs, prop = scene()
    mod = body.modifiers.new("Thickened", "SOLIDIFY")
    mod.thickness, mod.offset = 0.3 * hs.finger_radius, -1.0   # inward: the shown outer surface is the skin
    finished_and_clear("solidify_inward", arm, body, hs, prop, lambda p: np.ones(len(p), dtype=bool))
    mod.offset = 1.0   # outward: a fatter hand than the rod's placement allows
    rest(arm)
    before = pose_key(arm)
    result, message = grab(arm, prop)
    report["rows"].append({"case": "solidify_outward", "result": result[0], "message": message})
    check("solidify_outward_refused_as_inside", "CANCELLED" in result and "inside" in message, message)
    check("solidify_outward_pose_kept", pose_key(arm) == before)
    rest(arm)


def curves():
    arm, body, hs, prop = scene()
    index, across, _n = frame(arm, body, hs)
    far = np.linalg.inv(np.array(body.matrix_world)) @ np.append(index + across * 40.0 * hs.finger_radius, 1.0)
    tree = bpy.data.node_groups.new("Strand", "GeometryNodeTree")
    tree.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    tree.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    gin, gout = tree.nodes.new("NodeGroupInput"), tree.nodes.new("NodeGroupOutput")
    line, join = tree.nodes.new("GeometryNodeCurvePrimitiveLine"), tree.nodes.new("GeometryNodeJoinGeometry")
    line.inputs["Start"].default_value = tuple(far[:3])
    line.inputs["End"].default_value = tuple(far[:3] + np.array([0.0, 0.0, 0.05]))
    tree.links.new(gin.outputs[0], join.inputs[0])
    tree.links.new(line.outputs[0], join.inputs[0])
    tree.links.new(join.outputs[0], gout.inputs[0])
    body.modifiers.new("Strand", "NODES").node_group = tree
    finished_and_clear("curves_far_from_the_hand", arm, body, hs, prop, lambda p: np.ones(len(p), dtype=bool))


def empties():
    arm, body, hs, prop = scene()

    def group(name, build):
        tree = bpy.data.node_groups.new(name, "GeometryNodeTree")
        tree.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
        tree.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
        build(tree, tree.nodes.new("NodeGroupInput"), tree.nodes.new("NodeGroupOutput"))
        return tree

    def cube_only(tree, gin, gout):
        cube = tree.nodes.new("GeometryNodeMeshCube")
        cube.inputs["Size"].default_value = (0.01, 0.02, 0.005)
        tree.links.new(cube.outputs["Mesh"], gout.inputs[0])
    maker = bpy.data.objects.new("Stud maker", None)
    bpy.context.scene.collection.objects.link(maker)
    maker.location = (0.3, 0.0, 0.0)
    maker.modifiers.new("Cube", "NODES").node_group = group("Cube", cube_only)
    plain = bpy.data.objects.new("Plain empty", None)
    bpy.context.scene.collection.objects.link(plain)

    def both(tree, gin, gout):
        join = tree.nodes.new("GeometryNodeJoinGeometry")
        tree.links.new(gin.outputs[0], join.inputs[0])
        for target in (maker, plain):
            info = tree.nodes.new("GeometryNodeObjectInfo")
            info.inputs["Object"].default_value, info.inputs["As Instance"].default_value = target, True
            tree.links.new(info.outputs["Geometry"], join.inputs[0])
        tree.links.new(join.outputs[0], gout.inputs[0])
    body.modifiers.new("Both", "NODES").node_group = group("Both", both)
    bpy.context.view_layer.update()
    from angelo_agent import hand_grab_displayed as HDS
    deps = bpy.context.evaluated_depsgraph_get()
    inv = np.linalg.inv(np.array(arm.matrix_world))
    mine = HDS.shown_besides(body, deps, inv)
    _, theirs = probe(arm, body, hs)
    theirs = theirs @ inv[:3, :3].T + inv[:3, 3]
    gap = None
    if len(mine) and len(theirs):
        gap = max(float(np.min(np.linalg.norm(theirs - p, axis=1))) for p in mine)
        gap = max(gap, max(float(np.min(np.linalg.norm(mine - p, axis=1))) for p in theirs))
    report["rows"].append({"case": "empties", "mine": int(len(mine)), "theirs": int(len(theirs)), "gap": gap})
    check("empty_generated_geometry_read_where_shown", len(mine) == len(theirs) == 8 and gap is not None
          and gap < 1e-6, (len(mine), len(theirs), gap))
    maker.hide_viewport = True   # Disable in Viewports: Blender makes no instances of it
    bpy.context.view_layer.update()
    deps = bpy.context.evaluated_depsgraph_get()
    mine = HDS.shown_besides(body, deps, inv)
    _, theirs = probe(arm, body, hs)
    report["rows"].append({"case": "empties_disabled", "mine": int(len(mine)), "theirs": int(len(theirs))})
    check("disabled_empty_draws_and_reads_nothing", len(mine) == len(theirs) == 0, (len(mine), len(theirs)))


def instancing():
    arm, body, hs, prop = scene()
    child = add_prop(arm, np.array([[0.0, 0.0, 0.0], [0.01, 0.0, 0.0], [0.0, 0.01, 0.0]]), np.array([[0, 1, 2]]),
                     name="Nail")
    child.parent = body
    body.instance_type = "VERTS"
    bpy.context.view_layer.update()
    refused_by_name("vertex_instancing_on_the_skin", arm, prop, "Body")


def nodes():
    arm, body, hs, prop = scene()
    tree = bpy.data.node_groups.new("Refine", "GeometryNodeTree")
    tree.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    tree.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    gin, gout = tree.nodes.new("NodeGroupInput"), tree.nodes.new("NodeGroupOutput")
    sub, tri = tree.nodes.new("GeometryNodeSubdivideMesh"), tree.nodes.new("GeometryNodeTriangulate")
    tree.links.new(gin.outputs[0], sub.inputs["Mesh"])
    tree.links.new(sub.outputs["Mesh"], tri.inputs["Mesh"])
    tree.links.new(tri.outputs["Mesh"], gout.inputs[0])
    body.modifiers.new("Refine", "NODES").node_group = tree
    finished_and_clear("nodes_subdivide_triangulate", arm, body, hs, prop, lambda p: np.ones(len(p), dtype=bool))


def studs():
    arm, body, hs, prop = scene()
    r = hs.finger_radius
    for realize in (False, True):
        tree = bpy.data.node_groups.new("Studs", "GeometryNodeTree")
        tree.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
        tree.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
        gin, gout = tree.nodes.new("NodeGroupInput"), tree.nodes.new("NodeGroupOutput")
        cube, place = tree.nodes.new("GeometryNodeMeshCube"), tree.nodes.new("GeometryNodeInstanceOnPoints")
        join = tree.nodes.new("GeometryNodeJoinGeometry")
        cube.inputs["Size"].default_value = (0.8 * r,) * 3
        place.inputs["Rotation"].default_value = (0.3, 0.2, 0.1)   # a rotated, unevenly scaled instance: the
        place.inputs["Scale"].default_value = (1.0, 1.6, 0.6)      # transform's layout shows in every point
        tree.links.new(gin.outputs[0], place.inputs["Points"])
        tree.links.new(cube.outputs["Mesh"], place.inputs["Instance"])
        out = place.outputs["Instances"]
        if realize:
            real = tree.nodes.new("GeometryNodeRealizeInstances")
            tree.links.new(out, real.inputs[0])
            out = real.outputs[0]
        tree.links.new(gin.outputs[0], join.inputs[0])
        tree.links.new(out, join.inputs[0])
        tree.links.new(join.outputs[0], gout.inputs[0])
        mod = body.modifiers.new("Studs", "NODES")
        mod.node_group = tree
        label = "studs_realized" if realize else "studs_instanced"
        result, message = grab(arm, prop)
        deps = bpy.context.evaluated_depsgraph_get()
        if realize:   # realized studs: every displayed vertex no probe marks (the cubes) is a stud
            ev = body.evaluated_get(deps).to_mesh()
            world = np.array(body.matrix_world)
            co = np.array([v.co for v in ev.vertices]) @ world[:3, :3].T + world[:3, 3]
            body.evaluated_get(deps).to_mesh_clear()
            stud_points = co[len(body.data.vertices):]
        else:
            _, stud_points = probe(arm, body, hs)
        depth = depth_r(arm, prop, hs, stud_points)
        report["rows"].append({"case": label, "result": result[0], "message": message, "stud_depth_r": round(depth, 4)})
        check(label + "_never_certified_inside", "FINISHED" not in result or depth <= ALLOWED_R, (result, depth))
        check(label + "_not_refused_as_a_blocker", "FINISHED" in result or "Studs" not in message, message)
        if not realize:   # the reader's points are Blender's own instances (its iterator, read here apart)
            from angelo_agent import hand_grab_displayed as HDS
            inv = np.linalg.inv(np.array(arm.matrix_world))
            mine = HDS.shown_besides(body, bpy.context.evaluated_depsgraph_get(), inv)
            theirs = stud_points @ inv[:3, :3].T + inv[:3, 3]
            def farthest(points, others):   # whole points: each one's distance to the nearest of the others
                from mathutils.kdtree import KDTree
                tree = KDTree(len(others))
                for i, point in enumerate(others):
                    tree.insert(point.tolist(), i)
                tree.balance()
                return max((tree.find(point.tolist())[2] for point in points), default=0.0)
            gap = max(farthest(mine, theirs), farthest(theirs, mine)) if len(mine) and len(theirs) else None
            check("studs_read_where_blender_shows_them", len(mine) == len(theirs) and gap is not None and gap < 1e-6,
                  (len(mine), len(theirs), gap))
        rest(arm)
        body.modifiers.remove(mod)


def main(parts):
    parts = parts or ["mirror", "array", "solidify", "nodes", "studs", "curves", "empties", "instancing"]
    if not hasattr(bpy.types, "ANGELO_OT_hand_grab_prop"):
        angelo_agent.register()
    angelo_agent.ensure_deferred_registered(catch_errors=False)
    for part in parts:
        try:
            {"mirror": mirror, "array": array, "solidify": solidify, "nodes": nodes, "studs": studs,
             "curves": curves, "empties": empties, "instancing": instancing}[part]()
        except Exception:
            check("part_ran_" + part, False, traceback.format_exc())
    name = "hand-grab-stacks-all.json" if len(parts) > 1 else "hand-grab-stacks-%s.json" % parts[0]
    failed = [k for k, v in report["checks"].items() if not v]
    report["success"] = not failed
    (OUT / name).write_text(json.dumps(report, indent=1, default=str))
    print("HAND_GRAB_STACKS", json.dumps({"checks": len(report["checks"]), "failed": failed[:40]}))
    sys.exit(1 if failed else 0)


main(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])
