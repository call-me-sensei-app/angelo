# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Flesh (2.3.0) in the compiled app, without a window: the Flesh modifier's measured properties (doc/angelo/flesh.rst).

Generic cases whose behaviour is known in kind, never one production asset: a tube bent by a two-bone armature (the
inside of the bend swells, the ends never move, a straight tube is untouched, more volume than skinning alone), the
same tube at a tenth of the size and at twice the density (the same result in proportion), the same evaluation twice
(identical), a sphere pressed into it (nothing left inside, a bulge ring around the dent, Bulge 0 gives no ring), a
thin plate pushed through it (no point left on the plate's far side), a garment layer of the same mesh pressed onto a
seat over the skin (never pushed through it), a vertex group at 0 (nothing moves), placement
after the Armature and before a Subdivision Surface, the colliders' collection surviving save/reload. Then every
bundled single-mesh body (stylized male and female), rigged by ``flesh_fixture_rig`` and posed sitting on a seat with a
hand-sized ellipsoid on a thigh: nothing left inside the colliders, finite and bounded displacement, no more than a
quarter more crossing faces than skinning alone. Report: ``results.json`` (observed values included).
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

import flesh_fixture_rig as rigging  # noqa: E402

assert bpy.app.background
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-flesh"))
OUT.mkdir(parents=True, exist_ok=True)
report = {"checks": {}, "observed": {}, "binary": bpy.app.binary_path, "success": False}
checks, observed = report["checks"], report["observed"]
BODIES = ("body_male_stylized.blend", "body_female_stylized.blend")


def check(name, value, detail=None):
    checks[name] = bool(value)
    if detail is not None:
        observed[name] = detail


def reset():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    import addon_utils
    addon_utils.enable("angelo_agent", default_set=True)


def tube(name="Tube", radius=0.1, length=1.0, rings=60, segments=32, scale=1.0, caps=True):
    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    rows = []
    for r in range(rings + 1):
        z = (-length / 2 + length * r / rings) * scale
        rows.append([bm.verts.new((radius * scale * math.cos(2 * math.pi * s / segments),
                                   radius * scale * math.sin(2 * math.pi * s / segments), z))
                     for s in range(segments)])
    for r in range(rings):
        for s in range(segments):
            bm.faces.new((rows[r][s], rows[r][(s + 1) % segments], rows[r + 1][(s + 1) % segments], rows[r + 1][s]))
    if caps:   # An open tube is a garment's sleeve or hem.
        bm.faces.new(list(reversed(rows[0])))
        bm.faces.new(rows[-1])
    bm.normal_update()
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    for polygon in mesh.polygons:
        polygon.use_smooth = True
    return obj


def two_bone_rig(obj, length=1.0, scale=1.0):
    data = bpy.data.armatures.new(obj.name + " Rig")
    rig = bpy.data.objects.new(data.name, data)
    bpy.context.scene.collection.objects.link(rig)
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode='EDIT')
    lower = data.edit_bones.new("Lower")
    lower.head, lower.tail = (0, 0, -length / 2 * scale), (0, 0, 0)
    upper = data.edit_bones.new("Upper")
    upper.head, upper.tail = (0, 0, 0), (0, 0, length / 2 * scale)
    upper.parent, upper.use_connect = lower, True
    bpy.ops.object.mode_set(mode='OBJECT')
    lower_group, upper_group = obj.vertex_groups.new(name="Lower"), obj.vertex_groups.new(name="Upper")
    for vertex in obj.data.vertices:
        t = min(1.0, max(0.0, (vertex.co.z / scale + 0.08) / 0.16))
        t = t * t * (3 - 2 * t)
        lower_group.add([vertex.index], 1 - t, 'REPLACE')
        upper_group.add([vertex.index], t, 'REPLACE')
    modifier = obj.modifiers.new("Armature", 'ARMATURE')
    modifier.object = rig
    rig.pose.bones["Upper"].rotation_mode = 'XYZ'
    return rig


def evaluated(obj):
    depsgraph = bpy.context.evaluated_depsgraph_get()
    mesh = obj.evaluated_get(depsgraph).to_mesh()
    co = np.empty(len(mesh.vertices) * 3)
    mesh.vertices.foreach_get("co", co)
    bm = bmesh.new()
    bm.from_mesh(mesh)
    volume = bm.calc_volume(signed=True)
    bm.free()
    obj.evaluated_get(depsgraph).to_mesh_clear()
    return co.reshape(-1, 3), volume


def flesh_of(obj):
    return next(m for m in obj.modifiers if m.type == 'FLESH')


def with_and_without(obj):
    """(skinning alone, with flesh) evaluated positions and volumes."""
    modifier = flesh_of(obj)
    modifier.show_viewport = False
    bpy.context.view_layer.update()
    plain = evaluated(obj)
    modifier.show_viewport = True
    bpy.context.view_layer.update()
    return plain, evaluated(obj)


def setup(obj, colliders=()):
    result = bpy.ops.angelo.flesh(body=obj.name, colliders=json.dumps([c.name for c in colliders]), card=False)
    return result == {'FINISHED'}


def bend(rig, degrees):
    rig.pose.bones["Upper"].rotation_euler = (math.radians(degrees), 0, 0)
    bpy.context.view_layer.update()


def collider_tree(obj):
    """(BVH tree, bounds) of a collider's evaluated surface in world space."""
    depsgraph = bpy.context.evaluated_depsgraph_get()
    mesh = obj.evaluated_get(depsgraph).to_mesh()
    world = np.array(obj.matrix_world)
    co = np.empty(len(mesh.vertices) * 3)
    mesh.vertices.foreach_get("co", co)
    co = (world @ np.c_[co.reshape(-1, 3), np.ones(len(mesh.vertices))].T).T[:, :3]
    polygons = [tuple(p.vertices) for p in mesh.polygons]
    obj.evaluated_get(depsgraph).to_mesh_clear()
    return BVHTree.FromPolygons(co.tolist(), polygons, all_triangles=False), (co.min(axis=0), co.max(axis=0))


def inside_count(points, collider, tolerance):
    """Points deeper than ``tolerance`` inside a closed collider: within its bounds, and its nearest surface faces
    away from them (outside the bounds, a point level with a face's plane can read as just inside it)."""
    tree, (low, high) = collider
    count = 0
    inside_box = np.all((points > low - tolerance) & (points < high + tolerance), axis=1)
    for p in points[inside_box].tolist():
        found = tree.find_nearest(p)
        if found[0] is not None and np.dot(np.array(p) - np.array(found[0]), np.array(found[1])) < -tolerance:
            count += 1
    return count


def tube_cases():
    reset()
    body = tube()
    rig = two_bone_rig(body)
    smooth = body.modifiers.new("Subdivision", 'SUBSURF')
    check("setup_runs", setup(body))
    names = [m.type for m in body.modifiers]
    check("placed_after_armature_before_subdivision", names == ['ARMATURE', 'FLESH', 'SUBSURF'], names)
    smooth.show_viewport = False
    thickness = np.empty(len(body.data.vertices))
    body.data.attributes["flesh_thickness"].data.foreach_get("value", thickness)
    check("thickness_is_the_diameter", abs(np.median(thickness) - 0.2) < 0.02, float(np.median(thickness)))

    bend(rig, 0)
    (plain, _), (fleshed, _) = with_and_without(body)
    check("straight_is_untouched", np.abs(fleshed - plain).max() < 1e-6, float(np.abs(fleshed - plain).max()))

    bend(rig, 100)
    (plain, plain_volume), (fleshed, flesh_volume) = with_and_without(body)
    moved = np.linalg.norm(fleshed - plain, axis=1)
    rest = np.empty(len(body.data.vertices) * 3)
    body.data.vertices.foreach_get("co", rest)
    rest = rest.reshape(-1, 3)
    far = np.abs(rest[:, 2]) > 0.35
    check("ends_never_move", moved[far].max() < 1e-6, float(moved[far].max()))
    # Visible at the defaults (the maintainer's bar, 2026-11-26): the joint moves a tenth of the tube's thickness
    # (0.2) or more, never past its radius (the push's own bound), and squashing adds flesh beside the crease without
    # inflating the limb (within 5% of skinning's volume).
    check("bend_moves_the_joint_visibly", moved.max() >= 0.1 * 0.2, float(moved.max()))
    check("bend_moves_no_point_past_its_radius", moved.max() <= 0.1 + 1e-4, float(moved.max()))
    check("defaults_add_flesh_within_five_percent", 1.0 < flesh_volume / plain_volume < 1.05,
          [plain_volume, flesh_volume])
    flesh_of(body).joint_tighten = 0.0
    (_, _), (_, bulge_volume) = with_and_without(body)
    flesh_of(body).joint_tighten = 0.3
    check("bulge_alone_adds_volume", bulge_volume > flesh_volume, [flesh_volume, bulge_volume])
    # Strength scales everything Flesh adds of its own: 0 moves nothing (no colliders yet), 2 moves more.
    flesh_of(body).strength = 0.0
    (_, _), (zero, _) = with_and_without(body)
    flesh_of(body).strength = 2.0
    (_, _), (strong, _) = with_and_without(body)
    flesh_of(body).strength = 1.0
    check("strength_zero_moves_nothing", np.abs(zero - plain).max() < 1e-6, float(np.abs(zero - plain).max()))
    strong_moved = np.linalg.norm(strong - plain, axis=1).max()
    check("strength_two_moves_more", strong_moved > 1.2 * moved.max(), [float(moved.max()), float(strong_moved)])
    again, _ = evaluated(body)
    check("deterministic", np.array_equal(again, fleshed))
    observed["tube_joint_max_move"] = float(moved.max())

    # The same at a tenth of the size and at twice the density: the same result in proportion.
    for label, kwargs, factor in (("small", {"scale": 0.1}, 0.1), ("dense", {"rings": 120, "segments": 64}, 1.0)):
        other = tube(name="Tube " + label, **kwargs)
        other_rig = two_bone_rig(other, scale=kwargs.get("scale", 1.0))
        setup(other)
        bend(other_rig, 100)
        (o_plain, _), (o_flesh, _) = with_and_without(other)
        ratio = np.linalg.norm(o_flesh - o_plain, axis=1).max() / (moved.max() * factor)
        check("same_in_proportion_" + label, 0.75 < ratio < 1.33, float(ratio))

    # Contact: a sphere pressed into the tube's side.
    bend(rig, 0)
    bpy.ops.mesh.primitive_uv_sphere_add(radius=0.08, location=(0.1 + 0.08 - 0.03, 0, 0.25), segments=48,
                                         ring_count=24)
    ball = bpy.context.object
    check("colliders_added", setup(body, [ball]))
    collection = flesh_of(body).collection
    check("collider_collection_holds_it", collection is not None and ball.name in collection.objects)
    (plain, plain_volume), (fleshed, flesh_volume) = with_and_without(body)
    tree = collider_tree(ball)
    before, after = inside_count(plain, tree, 1e-4), inside_count(fleshed, tree, 1e-4)
    check("contact_leaves_nothing_inside", before > 10 and after == 0, [before, after])
    radial = np.einsum("ij,ij->i", fleshed - plain, np.c_[plain[:, 0], plain[:, 1], np.zeros(len(plain))] /
                       np.maximum(np.linalg.norm(plain[:, :2], axis=1), 1e-9)[:, None])
    check("bulge_ring_rises", radial.max() > 0.0005, float(radial.max()))
    flesh_of(body).contact_bulge = 0.0
    (_, _), (no_ring, _) = with_and_without(body)
    radial0 = np.einsum("ij,ij->i", no_ring - plain, np.c_[plain[:, 0], plain[:, 1], np.zeros(len(plain))] /
                        np.maximum(np.linalg.norm(plain[:, :2], axis=1), 1e-9)[:, None])
    check("bulge_zero_gives_no_ring", radial0.max() < radial.max() * 0.2, float(radial0.max()))
    flesh_of(body).contact_bulge = 1.0
    # Collider Influence scales the dip and the ring: 0 only keeps the flesh out, 2 raises a taller ring.
    for influence in (0.0, 2.0):
        flesh_of(body).collider_influence = influence
        (_, _), (shaped, _) = with_and_without(body)
        rise = np.einsum("ij,ij->i", shaped - plain, np.c_[plain[:, 0], plain[:, 1], np.zeros(len(plain))] /
                         np.maximum(np.linalg.norm(plain[:, :2], axis=1), 1e-9)[:, None]).max()
        check("influence_%g_nothing_inside" % influence, inside_count(shaped, tree, 1e-4) == 0)
        if influence == 0.0:
            check("influence_zero_gives_no_ring", rise < radial.max() * 0.2, [float(rise), float(radial.max())])
        else:
            check("influence_two_raises_a_taller_ring", rise > 1.3 * radial.max(), [float(rise), float(radial.max())])
    flesh_of(body).collider_influence = 1.0

    # A thin plate pushed into the tube's side: nothing left inside it, nothing jumped across it.
    ball.location.x = 5.0
    bpy.ops.mesh.primitive_cube_add(size=1, location=(0.082, 0, -0.25))
    plate = bpy.context.object
    plate.scale = (0.006, 0.3, 0.1)
    bpy.ops.object.transform_apply(scale=True)
    bpy.ops.angelo.flesh_colliders(action='ADD', body=body.name, colliders=json.dumps([plate.name]))
    (plain, _), (fleshed, _) = with_and_without(body)
    tree = collider_tree(plate)
    before, after = inside_count(plain, tree, 1e-4), inside_count(fleshed, tree, 1e-4)
    in_span = (np.abs(plain[:, 1]) < 0.15) & (np.abs(plain[:, 2] + 0.25) < 0.05)
    across = int((in_span & (plain[:, 0] < 0.079) & (fleshed[:, 0] > 0.085)).sum())
    check("thin_collider_nothing_inside_nothing_across", before > 0 and after == 0 and across == 0,
          {"inside": [before, after], "jumped_across": across})

    # Firm everywhere: nothing moves.
    group = body.vertex_groups.new(name="firm")
    group.add(list(range(len(body.data.vertices))), 0.0, 'REPLACE')
    flesh_of(body).vertex_group = "firm"
    bend(rig, 100)
    (plain, _), (fleshed, _) = with_and_without(body)
    check("firm_group_moves_nothing", np.abs(fleshed - plain).max() < 1e-6, float(np.abs(fleshed - plain).max()))
    flesh_of(body).vertex_group = ""

    # Save and reload: the modifier and its colliders survive.
    path = str(OUT / "flesh.blend")
    bpy.ops.wm.save_as_mainfile(filepath=path)
    bpy.ops.wm.open_mainfile(filepath=path)
    reloaded = bpy.data.objects["Tube"]
    modifier = flesh_of(reloaded)
    check("reload_keeps_colliders", modifier.collection is not None and len(modifier.collection.objects) == 2,
          [o.name for o in modifier.collection.objects] if modifier.collection else None)
    # And they press after the reload: the evaluated body leaves each of them as before the save.
    (plain, _), (fleshed, _) = with_and_without(reloaded)
    trees = [collider_tree(o) for o in modifier.collection.objects]
    before = sum(inside_count(plain, tree, 1e-4) for tree in trees)
    after = sum(inside_count(fleshed, tree, 1e-4) for tree in trees)
    check("reload_contact_evaluates", before > 0 and after == 0, [before, after])
    bpy.ops.angelo.flesh_colliders(action='CLEAR', body="Tube")
    check("clear_removes_colliders", modifier.collection is None)   # Clear detaches the collection.


def body_case(file_name):
    reset()
    import flesh_scene   # Its scene builders serve any bundled body file.
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj)
    body = flesh_scene.load_body(file_name)
    rig = rigging.rig_body(body)
    flesh_scene.animate(rig)
    tag = Path(file_name).stem
    check(tag + "_setup_runs", setup(body))
    colliders = flesh_scene.colliders(body, rig)
    bpy.ops.angelo.flesh_colliders(action='ADD', body=body.name, colliders=json.dumps([c.name for c in colliders]))
    bpy.context.scene.frame_set(13)
    (plain, plain_volume), (fleshed, flesh_volume) = with_and_without(body)
    moved = np.linalg.norm(fleshed - plain, axis=1)
    thickness = np.empty(len(body.data.vertices))
    body.data.attributes["flesh_thickness"].data.foreach_get("value", thickness)
    check(tag + "_finite", bool(np.isfinite(fleshed).all()))
    check(tag + "_bounded", moved.max() <= thickness.max(), [float(moved.max()), float(thickness.max())])
    # Visible at the defaults: behind the knee and inside the elbow the flesh moves at least a tenth of the limb's
    # thickness there (the maintainer's bar, 2026-11-26; skinning-only differences of a few hundredths were invisible).
    world = rig.matrix_world
    for joint, bone in (("knee", "shin.L"), ("elbow", "forearm.L")):
        centre = np.array((world @ rig.pose.bones[bone].head)[:])
        distance = np.linalg.norm(plain - centre, axis=1)
        local = float(np.median(thickness[distance < np.percentile(distance, 1)]))
        near = distance < 1.5 * local
        check("%s_%s_visible" % (tag, joint), moved[near].max() >= 0.1 * local, [float(moved[near].max()), local])
    for collider in colliders:
        tree = collider_tree(collider)
        tolerance = 1e-4 * body.dimensions.z
        before, after = inside_count(plain, tree, tolerance), inside_count(fleshed, tree, tolerance)
        check("%s_%s_nothing_inside" % (tag, collider.name.lower()), before > 0 and after == 0, [before, after])
    polygons = [tuple(p.vertices) for p in body.data.polygons]

    def crossing(points):
        tree = BVHTree.FromPolygons(points.tolist(), polygons, all_triangles=False)
        sets = [set(p) for p in polygons]
        return len({f for a, b in tree.overlap(tree) if a < b and not (sets[a] & sets[b]) for f in (a, b)})

    # Joint swelling and contact together may cross no more than a tenth more faces than skinning alone does (the fold
    # limits, doc/angelo/flesh.rst Joints; the first design, a ray per point, left about 13% more at deep bends).
    plain_cross, flesh_cross = crossing(plain), crossing(fleshed)
    check(tag + "_crossings_within_a_tenth", flesh_cross <= 1.1 * max(plain_cross, 8), [plain_cross, flesh_cross])
    observed[tag + "_volume"] = [plain_volume, flesh_volume]
    observed[tag + "_max_move_over_height"] = float(moved.max() / body.dimensions.z)


def sleeve_case():
    """A sleeve over the bending tube, in the same mesh (a garment of a game character): the swelling flesh stays
    inside it. Faces of another piece are the other side too (MOD_flesh.cc several_pieces, the layer rule)."""
    reset()
    body = tube()
    sleeve = tube(name="Sleeve", radius=0.115, length=0.5, rings=24, segments=32)
    for obj in (body, sleeve):
        obj.select_set(True)
    bpy.context.view_layer.objects.active = body
    bpy.ops.object.join()
    rig = two_bone_rig(body)
    check("sleeve_setup_runs", setup(body))
    pieces = np.empty(len(body.data.vertices), dtype=np.int32)
    body.data.attributes["flesh_piece"].data.foreach_get("value", pieces)
    check("sleeve_pieces_measured", sorted(set(pieces.tolist())) == [0, 1], sorted(set(pieces.tolist())))
    bend(rig, 100)
    (plain, _), (fleshed, _) = with_and_without(body)
    polygons = [tuple(p.vertices) for p in body.data.polygons]
    sleeve_faces = {i for i, poly in enumerate(polygons) if pieces[poly[0]] != pieces[polygons[0][0]]}

    def between(points):
        tree = BVHTree.FromPolygons(points.tolist(), polygons, all_triangles=False)
        return len({(a, b) for a, b in tree.overlap(tree) if (a in sleeve_faces) != (b in sleeve_faces)})

    flesh_of(body).use_crease_contact = False
    (_, _), (unlimited, _) = with_and_without(body)
    flesh_of(body).use_crease_contact = True
    # Skinning alone already folds the inner side of a 100 degree bend (both pieces together); Flesh adds none, while
    # the same swelling without the fold limits pushes the flesh through the sleeve.
    plain_cross, flesh_cross, unlimited_cross = between(plain), between(fleshed), between(unlimited)
    check("sleeve_flesh_stays_inside", flesh_cross <= plain_cross, [plain_cross, flesh_cross])
    check("sleeve_needs_the_fold_limits", unlimited_cross > plain_cross + 50, [plain_cross, unlimited_cross])
    observed["sleeve_crossings"] = [plain_cross, flesh_cross, unlimited_cross]


def hem_case():
    """A garment layer of the same mesh pressed onto a collider with the skin under it (a robe's hem on a seat): the
    push out of the collider never carries the layer through the skin; without the fold rule the same press does
    (MOD_flesh.cc pass 3, #fold_caps). The skin itself still leaves the collider."""
    reset()
    body = tube()
    hem = tube(name="Hem", radius=0.112, length=0.5, rings=30, segments=32, caps=False)
    for obj in (body, hem):
        obj.select_set(True)
    bpy.context.view_layer.objects.active = body
    bpy.ops.object.join()
    two_bone_rig(body)
    # Its face at x = 0.06, deep into skin and hem. (At x = 0.09 the press is too shallow for the push to carry this
    # hem through the skin even without the rule: 0 crossings either way, so it proved nothing.)
    bpy.ops.mesh.primitive_cube_add(size=1, location=(0.56, 0, 0))
    seat = bpy.context.object
    seat.scale = (1.0, 0.6, 0.3)
    bpy.ops.object.transform_apply(scale=True)
    check("hem_setup_runs", setup(body, [seat]))
    polygons = [tuple(p.vertices) for p in body.data.polygons]
    count = len(polygons) - 30 * 32
    hem_faces = set(range(count, len(polygons)))   # Joined after the tube: the hem's faces come last.

    def between(points):
        tree = BVHTree.FromPolygons(points.tolist(), polygons, all_triangles=False)
        return len({(a, b) for a, b in tree.overlap(tree) if (a in hem_faces) != (b in hem_faces)})

    (plain, _), (fleshed, _) = with_and_without(body)
    flesh_of(body).use_crease_contact = False
    (_, _), (unlimited, _) = with_and_without(body)
    flesh_of(body).use_crease_contact = True
    skin = np.array([i for i, v in enumerate(body.data.vertices) if math.hypot(v.co.x, v.co.y) < 0.105])
    tree = collider_tree(seat)
    plain_cross, flesh_cross, unlimited_cross = between(plain), between(fleshed), between(unlimited)
    check("hem_stays_outside_the_skin", flesh_cross <= plain_cross, [plain_cross, flesh_cross])
    check("hem_needs_the_fold_rule", unlimited_cross > plain_cross, [plain_cross, unlimited_cross])
    check("hem_skin_leaves_the_seat", inside_count(plain[skin], tree, 1e-4) > 0 and
          inside_count(fleshed[skin], tree, 1e-4) == 0)
    observed["hem_crossings"] = [plain_cross, flesh_cross, unlimited_cross]


def ik_case():
    """Angelo's own IK controls on the rig: a foot effector raised bends the knee through IK, and the flesh follows."""
    reset()
    import flesh_scene
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj)
    body = flesh_scene.load_body(BODIES[0])
    rig = rigging.rig_body(body)
    check("ik_setup_runs", setup(body))
    check("ik_controls_added", bpy.ops.angelo.add_ik_controls(armature=rig.name) == {'FINISHED'})
    bpy.ops.angelo.set_ik_fk(armature=rig.name, mode='IK', limb='LEGS')
    effector = rig.pose.bones.get("IK_foot.L")
    check("ik_effector_found", effector is not None)
    if effector is None:
        return
    (plain_rest, _), (flesh_rest, _) = with_and_without(body)
    effector.location = (0.0, -0.25 * body.dimensions.z, 0.25 * body.dimensions.z)   # The foot up and forward.
    bpy.context.view_layer.update()
    (plain, _), (fleshed, _) = with_and_without(body)
    knee_moved = np.linalg.norm(plain - plain_rest, axis=1).max()
    flesh_moved = np.linalg.norm(fleshed - plain, axis=1)
    check("ik_pose_bends_the_leg", knee_moved > 0.05 * body.dimensions.z, float(knee_moved))
    check("ik_flesh_follows", flesh_moved.max() > 1e-3 * body.dimensions.z, float(flesh_moved.max()))
    check("ik_flesh_finite_and_bounded", bool(np.isfinite(fleshed).all()) and
          flesh_moved.max() < 0.25 * body.dimensions.z, float(flesh_moved.max()))


def wrap_360_strap_case():
    """P0-4: A 360-degree wrapping strap around a limb must indent symmetrically in all quadrants with zero shear."""
    reset()
    body = tube(radius=0.10, length=1.0, rings=60, segments=32)
    two_bone_rig(body)
    # Closed 360-degree torus band around z=0 indented 10mm into the r=0.10 tube
    bpy.ops.mesh.primitive_torus_add(
        major_radius=0.097, minor_radius=0.012, major_segments=48, minor_segments=12, location=(0.0, 0.0, 0.0),
    )
    strap = bpy.context.object
    strap.scale = (1.0, 1.0, 2.2)
    bpy.ops.object.transform_apply(scale=True)
    check("wrap_360_setup_runs", setup(body, [strap]))
    (plain, _), (fleshed, _) = with_and_without(body)
    tree = collider_tree(strap)
    before, after = inside_count(plain, tree, 1e-4), inside_count(fleshed, tree, 1e-4)
    check("wrap_360_nothing_inside", before > 20 and after == 0, [before, after])
    in_band = np.abs(plain[:, 2]) < 0.020
    rad_u = plain[in_band, :2] / np.maximum(np.linalg.norm(plain[in_band, :2], axis=1, keepdims=True), 1e-9)
    rad_disp = np.sum((fleshed[in_band, :2] - plain[in_band, :2]) * rad_u, axis=1)
    angles = np.degrees(np.arctan2(plain[in_band, 1], plain[in_band, 0]))
    q_means = [
        float(rad_disp[(angles >= -45) & (angles < 45)].mean()),
        float(rad_disp[(angles >= 45) & (angles < 135)].mean()),
        float(rad_disp[(angles >= -135) & (angles < -45)].mean()),
        float(rad_disp[(angles >= 135) | (angles < -135)].mean()),
    ]
    max_disp = float(np.linalg.norm(fleshed - plain, axis=1).max())
    check(
        "wrap_360_symmetric_inward_no_shear",
        all(m < -0.004 for m in q_means) and float(rad_disp.max()) < 0.002 and max_disp < 0.018,
        {"q_means": [round(m, 5) for m in q_means], "max_out": round(float(rad_disp.max()), 5), "max_disp": round(max_disp, 5)},
    )


def cavity_cheek_case():
    """P0-5: A head with an inner mouth/cavity shell 4mm behind the cheek keeps solid thickness and responds to strength."""
    from mathutils import Matrix
    reset()
    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=32, v_segments=16, radius=0.10)
    # Inner mouth cavity sphere placed 4mm behind the front (-Y) cheek with inward-facing normals (cavity wall)
    ret = bmesh.ops.create_uvsphere(bm, u_segments=16, v_segments=10, radius=0.045, matrix=Matrix.Translation((0.0, -0.051, 0.0)))
    cav_verts = set(ret["verts"])
    cav_faces = [f for f in bm.faces if all(v in cav_verts for v in f.verts)]
    bmesh.ops.reverse_faces(bm, faces=cav_faces)
    bm.normal_update()
    mesh = bpy.data.meshes.new("HollowHead")
    bm.to_mesh(mesh)
    bm.free()
    head = bpy.data.objects.new("HollowHead", mesh)
    bpy.context.scene.collection.objects.link(head)
    two_bone_rig(head, length=0.20)
    bpy.ops.mesh.primitive_uv_sphere_add(radius=0.024, location=(0.0, -0.110, 0.0), segments=24, ring_count=12)
    finger = bpy.context.object
    check("cavity_cheek_setup_runs", setup(head, [finger]))
    th = np.empty(len(head.data.vertices))
    head.data.attributes["flesh_thickness"].data.foreach_get("value", th)
    front_m = np.array([v.co.length > 0.095 and v.co.y < -0.085 and abs(v.co.x) < 0.03 and abs(v.co.z) < 0.03 for v in head.data.vertices])
    cheek_th = float(np.median(th[front_m]))
    check("cavity_cheek_thickness_not_collapsed", cheek_th > 0.05, round(cheek_th, 4))
    (plain, _), (f_def, _) = with_and_without(head)
    flesh_of(head).strength = 2.0
    flesh_of(head).collider_influence = 2.0
    (_, _), (f_str, _) = with_and_without(head)
    ring_m = np.array([v.co.length > 0.095 and v.co.y < -0.05 and 0.024 < math.hypot(v.co.x, v.co.z) < 0.085 for v in head.data.vertices])
    def_ring = float(np.linalg.norm(f_def[ring_m] - plain[ring_m], axis=1).max())
    str_ring = float(np.linalg.norm(f_str[ring_m] - plain[ring_m], axis=1).max())
    check("cavity_cheek_bulge_and_strength_responsive", def_ring > 2e-4 and str_ring > 2.0 * def_ring,
          [round(def_ring, 5), round(str_ring, 5)])


def main():
    try:
        tube_cases()
        sleeve_case()
        hem_case()
        wrap_360_strap_case()
        cavity_cheek_case()
        ik_case()
        for file_name in BODIES:
            body_case(file_name)
        report["success"] = bool(checks) and all(checks.values())
    except Exception:
        report["error"] = traceback.format_exc()
    (OUT / "results.json").write_text(json.dumps(report, indent=1))
    print("FLESH_RESULTS", json.dumps({"success": report["success"],
                                       "failed": [k for k, v in checks.items() if not v],
                                       "error": report.get("error")}), flush=True)


main()
