# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Every site that bakes a matrix into mesh data keeps the faces facing out, and refuses a flat matrix, in a real
background Blender (``mesh_transform``).

``Mesh.transform``/``BMesh.transform`` keep each face's corner order, so baking a mirroring matrix (negative
determinant) left the faces inside out once the object's matrix no longer carried the mirror (found in the 2.2.0
final audit: collision hulls under a mirrored mesh rendered and exported inside out, mirrored GLB parts of a placed
character turned the covered-vertex ray casts and the outside-only Shrinkwrap around). For each site, under
matrices of unlike kinds (none tuned to one case):

* positive controls: a turned, unevenly scaled matrix, and a two-axis flip (a rotation, determinant +1);
* mirrors: one axis, all three axes, and a turned, unevenly scaled mirror;
* a flat matrix (a zero scale): refused with nothing changed, or (where the site has a fallback) handled;
* a decal projected onto the host, then mirrored by its own scale (faces written into its mirrored space); more
  decal hosts and saved decals: test_blender_decal_mirrored_host.

The orientation is measured from the object's own triangles, never through the code under test: their world-space
signed volume times the sign of the object's determinant, since Blender's viewport, Cycles and glTF (whose node
determinant sets the winding) draw a mirrored object's faces by its local winding. Positive: facing out. For a
baked result (identity matrix) and a BVH or Shrinkwrap target read in world space, that is the world winding.

Run through ``run_native_suites.py --include test_blender_mirrored_bakes``; check ``mirrored-bakes.json`` for
``success``. Expected to fail on 6434e7ca097 (the mirrored cases come back inside out, the flat ones raise a bare
``ValueError`` or crush the mesh).
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import math
import struct
import tempfile
import traceback
from pathlib import Path

import addon_utils  # noqa: E402
import bmesh  # noqa: E402
import bpy  # noqa: E402
from mathutils import Matrix, Vector  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-mirrored-bakes-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_STATE_DIR=str(OUT / "state"), ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
                  ANGELO_LIBRARY_DIR=str(OUT / "library"))
from angelo_agent import ui  # noqa: E402  (bundled add-on path)

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False

REPORT = OUT / "mirrored-bakes.json"
state = {"success": False, "checks": {}, "volumes": {}}

PLACE = Matrix.Translation((0.7, -1.3, 0.4))
TURN = Matrix.Rotation(0.6, 4, 'Z') @ Matrix.Rotation(0.3, 4, 'X')
MATRICES = {   # name -> (matrix, mirrors)
    "turned_scaled": (PLACE @ TURN @ Matrix.Diagonal((1.5, 1.0, 0.7, 1.0)), False),
    "two_axis_flip": (PLACE @ Matrix.Diagonal((-1.0, -1.0, 1.0, 1.0)), False),
    "mirror_x": (PLACE @ Matrix.Diagonal((-1.0, 1.0, 1.0, 1.0)), True),
    "mirror_xyz": (PLACE @ Matrix.Diagonal((-1.0, -1.0, -1.0, 1.0)), True),
    "turned_scaled_mirror": (PLACE @ TURN @ Matrix.Diagonal((1.2, -0.8, 1.0, 1.0)), True),
}
FLAT = PLACE @ Matrix.Diagonal((1.0, 0.0, 1.0, 1.0))
SITES = ("collider_convex", "collider_decompose", "compose_part", "compose_parented", "studio_shape",
         "world_volume", "world_volume_room", "decal", "decal_mirrored")
# Every site under every matrix, and the checks in flat_cases.
EXPECTED = len(SITES) * len(MATRICES) + 21


def check(name, value):
    state["checks"][name] = bool(value)


def ell(name, matrix=None, inward=False):
    """A closed L-shaped prism wound outward (``inward``: a room's inside), linked to the scene."""
    outline = [(0, 0), (2, 0), (2, 0.6), (0.6, 0.6), (0.6, 2), (0, 2)]
    bm = bmesh.new()
    bottom = [bm.verts.new((x, y, 0)) for x, y in outline]
    face = bm.faces.new(bottom)
    extruded = bmesh.ops.extrude_face_region(bm, geom=[face])
    top = [e for e in extruded["geom"] if isinstance(e, bmesh.types.BMVert)]
    bmesh.ops.translate(bm, verts=top, vec=(0, 0, 0.8))
    bm.normal_update()
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    if inward:
        bmesh.ops.reverse_faces(bm, faces=bm.faces)
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    if matrix is not None:
        obj.matrix_world = matrix
    return obj


def world_volume(obj):
    """Signed volume of ``obj``'s triangles as the scene shows them: positive when they face out (the world-space
    volume, its sign turned for a mirroring matrix, whose faces are drawn by their local winding)."""
    mesh = obj.data
    mesh.calc_loop_triangles()
    world = obj.matrix_world
    points = [world @ vertex.co for vertex in mesh.vertices]
    total = 0.0
    for triangle in mesh.loop_triangles:
        a, b, c = (points[i] for i in triangle.vertices)
        total += a.dot(b.cross(c))
    return (total / 6.0) * (-1.0 if world.to_3x3().determinant() < 0 else 1.0)


def local_volume(obj):
    """Signed volume of ``obj``'s triangles in its own space (positive: wound outward there)."""
    mesh = obj.data
    mesh.calc_loop_triangles()
    points = [vertex.co for vertex in mesh.vertices]
    return sum(points[a].dot(points[b].cross(points[c])) for a, b, c in
               (tri.vertices for tri in mesh.loop_triangles)) / 6.0


def outward(label, obj):
    volume = world_volume(obj)
    state["volumes"][label] = round(volume, 6)
    return volume > 1e-6


def fit_case(name, matrix, method):
    from angelo_agent import collision_fit
    obj = ell("Fit_%s_%s" % (method, name), matrix)
    hulls, _report = collision_fit.fit(obj, method, 8, 64)
    bpy.context.view_layer.update()   # The hulls' world matrices, inherited from the mesh they are parented to.
    inherited = all((h.matrix_world.to_3x3().determinant() < 0) == (matrix.to_3x3().determinant() < 0) for h in hulls)
    check("collider_%s:%s" % (method.lower(), name), hulls and inherited
          and all(outward("collider_%s:%s:%d" % (method.lower(), name, i), h) for i, h in enumerate(hulls)))


def compose_cases(name, matrix):
    from angelo_agent import character_compose
    part = ell("Part_" + name, matrix)
    expected = abs(world_volume(part))
    joined = character_compose._one_mesh(None, [part], "Composed " + name)
    check("compose_part:" + name, outward("compose_part:" + name, joined)
          and joined.matrix_world == Matrix.Identity(4) and abs(world_volume(joined) - expected) < 1e-4)
    # The mirror on a parent, as a GLB node tree carries it.
    parent = bpy.data.objects.new("Node_" + name, None)
    bpy.context.scene.collection.objects.link(parent)
    parent.matrix_world = matrix
    child = ell("Child_" + name)
    child.parent = parent
    bpy.context.view_layer.update()
    joined = character_compose._one_mesh(None, [child, parent], "Composed parented " + name)
    check("compose_parented:" + name, outward("compose_parented:" + name, joined) and joined.parent is None
          and joined.matrix_world == Matrix.Identity(4))


def studio_case(name, matrix):
    from angelo_agent import studio_assets_mesh
    obj = ell("Studio_" + name, matrix)
    one, _base, _low, _high = studio_assets_mesh.shape([obj])
    check("studio_shape:" + name, one is obj and outward("studio_shape:" + name, obj)
          and obj.matrix_world.to_3x3() == Matrix.Identity(3))   # Baked: only the base offset stays a move.


def volume_cases(name, matrix):
    from angelo_agent import script_kit_geometry
    solid, room = ell("Solid_" + name), ell("Room_" + name, inward=True)
    own = script_kit_geometry.world_volume(solid.data, None, signed=True)
    det = abs(matrix.to_3x3().determinant())
    measured = script_kit_geometry.world_volume(solid.data, matrix, signed=True)
    state["volumes"]["world_volume:" + name] = round(measured, 6)
    check("world_volume:" + name, own > 0 and abs(measured - own * det) < 1e-4)
    check("world_volume_room:" + name, script_kit_geometry.world_volume(room.data, matrix, signed=True) < 0)


def shown_normals(obj):
    """Each face's normal as the scene shows it (world winding, turned for a mirroring matrix)."""
    mesh = obj.data
    mesh.calc_loop_triangles()
    world = obj.matrix_world
    sign = -1.0 if world.to_3x3().determinant() < 0 else 1.0
    points = [world @ vertex.co for vertex in mesh.vertices]
    found = []
    for triangle in mesh.loop_triangles:
        a, b, c = (points[i] for i in triangle.vertices)
        normal = (b - a).cross(c - a) * sign
        if normal.length > 1e-12:   # A zero-area sliver (a clipped decal's edge) has no side.
            found.append(normal.normalized())
    return found


def decal_case(name, matrix):
    """A decal projected onto a plate under ``matrix`` faces out as the plate does, and one mirrored by its
    own scale and projected again does too (``decal._new_mesh_data`` writes world-space faces into its own space)."""
    from angelo_agent import decal_spec
    from angelo_agent import decal as decal_module
    mesh = bpy.data.meshes.new("Plate_" + name)
    bm = bmesh.new()
    bm.loops.layers.uv.new("UVMap")
    bmesh.ops.create_grid(bm, x_segments=4, y_segments=4, size=1.0, calc_uvs=True)
    bm.to_mesh(mesh)
    bm.free()
    plate = bpy.data.objects.new(mesh.name, mesh)
    bpy.context.scene.collection.objects.link(plate)
    plate.matrix_world = matrix
    bpy.context.view_layer.update()
    facing = shown_normals(plate)[0]
    spec = decal_spec.validate({"decal": "warning_sign", "towards": list(facing), "size": [0.4, 0.4]})
    made = [obj for obj, _ in decal_module.place(plate, spec) if obj is not None]
    bpy.context.view_layer.update()
    normals = shown_normals(made[0]) if made else []
    state["volumes"]["decal:" + name] = round(min((n.dot(facing) for n in normals), default=-2.0), 6)
    check("decal:" + name, normals and all(n.dot(facing) > 0.99 for n in normals))
    # Second case: placement cancels the host's mirror (the decal's parent inverse), so mirror the decal itself
    # along its width and project it again: its own space now mirrors; its faces and each corner's host UV hold.
    sticker = made[0] if made else None
    if sticker is not None:
        sticker.scale.x = -sticker.scale.x
        bpy.context.view_layer.update()
        decal_module.reproject(sticker)
        bpy.context.view_layer.update()
        normals = shown_normals(sticker)
        mirrored = sticker.matrix_world.to_3x3().determinant() < 0
    else:
        normals, mirrored = [], False
    check("decal_mirrored:" + name, mirrored and normals and all(n.dot(facing) > 0.99 for n in normals)
          and corners_carry_host_uv(sticker, plate))


def corners_carry_host_uv(sticker, plate):
    """Each decal corner's copy of the plate's UV is the plate's UV at that corner's place (the plate's UV is affine
    in its plane, fitted from its own corners), so a corner given another corner's data is caught."""
    import numpy as np
    layer = plate.data.uv_layers.active
    inverse = plate.matrix_world.inverted()
    rows = [(plate.data.vertices[loop.vertex_index].co.x, plate.data.vertices[loop.vertex_index].co.y, 1.0)
            for loop in plate.data.loops]
    uvs = [tuple(layer.data[loop.index].uv) for loop in plate.data.loops]
    fit, *_ = np.linalg.lstsq(np.array(rows), np.array(uvs), rcond=None)
    copied = sticker.data.uv_layers.get(layer.name)
    if copied is None or not len(sticker.data.loops):
        return False
    worst = 0.0
    for loop in sticker.data.loops:
        local = inverse @ (sticker.matrix_world @ sticker.data.vertices[loop.vertex_index].co)
        expected = np.array((local.x, local.y, 1.0)) @ fit
        worst = max(worst, float(np.abs(np.array(tuple(copied.data[loop.index].uv)) - expected).max()))
    state["volumes"]["decal_uv_error"] = max(state["volumes"].get("decal_uv_error", 0.0), round(worst, 6))
    return worst < 1e-3


def flat_cases():
    """A zero scale: refused before anything changes, or (studio, volume) handled without crushing the mesh."""
    from angelo_agent import character_compose, collision_fit, mesh_transform, script_kit_geometry, studio_assets_mesh
    obj = ell("Flat_fit", FLAT)
    try:
        collision_fit.fit(obj, 'DECOMPOSE', 8, 64)
        refused = False
    except mesh_transform.SingularTransform:
        refused = True
    check("flat:fit_refused", refused and not obj.children)
    # A refusal keeps the hulls a mesh already has: checked before any is removed.
    kept = ell("Flat_kept")
    hulls, _report = collision_fit.fit(kept, 'CONVEX', 8, 64)
    kept.matrix_world = FLAT
    try:
        collision_fit.fit(kept, 'DECOMPOSE', 8, 64)
        refused = False
    except mesh_transform.SingularTransform:
        refused = True
    check("flat:refusal_keeps_hulls", refused and len(hulls) == 1 and len(kept.children) == 1)
    # A hull whose setup fails after its first collection link (a collection that refuses it) leaves nothing behind.
    class Refusing:
        class objects:
            @staticmethod
            def link(_obj):
                raise RuntimeError("this collection refuses the link")

    class StandIn:
        users_collection = (bpy.context.scene.collection, Refusing())
    before = (len(bpy.data.objects), len(bpy.data.meshes))
    stand_in_bm = bmesh.new()
    bmesh.ops.create_cube(stand_in_bm, size=1.0)
    try:
        collision_fit._collider(StandIn(), stand_in_bm, "Rollback_Hull_00", Matrix.Identity(4))
        rolled_back = False
    except RuntimeError:
        rolled_back = (len(bpy.data.objects), len(bpy.data.meshes)) == before
    finally:
        stand_in_bm.free()
    check("flat:failed_hull_leaves_nothing", rolled_back and "Rollback_Hull_00" not in bpy.data.objects)
    # A zero scale on a turned parent: the child's single-precision world matrix is flat with rounding noise.
    parent = bpy.data.objects.new("Flat_parent", None)
    bpy.context.scene.collection.objects.link(parent)
    parent.rotation_euler, parent.scale = (1.1, 0.0, 0.7), (1.0, 0.0, 1.0)   # A real zero scale channel.
    child = ell("Flat_child")
    child.rotation_euler, child.scale = (0.4, 0.9, 0.0), (1.3, 0.6, 2.0)   # Turned after it: no column stays zero.
    child.parent = parent
    bpy.context.view_layer.update()
    check("flat:composed_noise_is_flat", mesh_transform.collapsed(child))   # By structure, never by its numbers.
    chain = character_compose._one_mesh(None, [child, parent], "Flat chain")
    check("flat:composed_compose_flattens", chain.matrix_world == Matrix.Identity(4)
          and abs(world_volume(chain)) < 1e-6)
    # A thin but square basis, turned: its inverse is sound (axes nearly parallel), so it is never taken for flat.
    thin = PLACE @ Matrix.Rotation(math.pi / 4, 4, 'Z') @ Matrix.Diagonal((1.0, 2 ** -22, 1.0, 1.0))
    try:
        inverted = mesh_transform.inverse(thin)
    except mesh_transform.SingularTransform:
        inverted = None
    slab = ell("Thin_slab", thin)
    with bpy.context.temp_override(active_object=slab, object=slab, selected_objects=[slab]):
        available = bpy.ops.angelo.fit_collision.poll()
    hulls, _report = collision_fit.fit(slab, 'CONVEX', 8, 64) if available else ([], None)
    check("thin:turned_is_not_flat", inverted is not None and available and len(hulls) == 1)
    # A rotated child of a thin parent (normalized determinant about 5e-7): full rank, so hulls are fitted, and a
    # mirrored one's hulls face out.
    for label, scale in (("thin:rotated_child_of_thin_parent_fits", (1.0, 2 ** -22, 1.0)),
                         ("thin:mirrored_thin_child_hulls_face_out", (-1.0, 2 ** -22, 1.0))):
        thin_parent = bpy.data.objects.new("Thin_parent", None)
        bpy.context.scene.collection.objects.link(thin_parent)
        thin_parent.scale = scale
        thin_child = ell("Thin_child")
        thin_child.rotation_euler, thin_child.parent = (0.0, 0.0, math.pi / 4), thin_parent
        bpy.context.view_layer.update()
        hulls, _report = collision_fit.fit(thin_child, 'CONVEX', 8, 64)
        bpy.context.view_layer.update()
        # Drawn by its local winding (a mirrored parent): outward is a positive local volume; its world size is
        # the thin one, about 3.02 x 0.8 x 2**-22.
        check(label, not mesh_transform.collapsed(thin_child) and len(hulls) == 1
              and abs(local_volume(hulls[0]) - 2.416) < 0.05   # The L-prism's hull: 3.02 x 0.8, wound outward.
              and abs(abs(world_volume(hulls[0])) - 2.416 * 2 ** -22) < 0.05 * 2.416 * 2 ** -22)
    # A full-rank mirror, very uneven and turned: its signed volume keeps the mesh's own sign.
    mirrored_thin = Matrix.Diagonal((-1000.0, 0.00025, 1000.0, 1.0)) @ Matrix.Rotation(math.pi / 4, 4, 'Z')
    cube = ell("Thin_mirror_volume")
    own = script_kit_geometry.world_volume(cube.data, None, signed=True)
    measured = script_kit_geometry.world_volume(cube.data, mirrored_thin, signed=True)
    state["volumes"]["thin_mirror_volume"] = round(measured, 6)
    check("thin:mirrored_volume_keeps_sign", abs(measured - own * 250.0) < 1e-2 * own * 250.0)
    # A one-sided sheet in the plane a zero scale keeps (an XZ sheet under a parent scaled (1, 0, 1)), under turns
    # that leave rounding residue of either sign, nearly cancelling ones too: the flattened bake keeps its side.
    angle = struct.unpack("f", struct.pack("f", math.pi / 6))[0]
    for label, turns in (("flat:flattened_sheet_keeps_its_side", (math.pi / 6, math.pi / 6)),
                         ("flat:flattened_sheet_under_cancelling_turns", (angle, angle, -angle + 2 ** -24))):
        holders = []
        for depth, turn in enumerate(turns[:-1]):
            holder = bpy.data.objects.new("Sheet_holder", None)
            bpy.context.scene.collection.objects.link(holder)
            holder.rotation_euler, holder.parent = (0.0, 0.0, turn), holders[-1] if holders else None
            if depth == 0:
                holder.scale = (1.0, 0.0, 1.0)
            holders.append(holder)
        mesh = bpy.data.meshes.new("Sheet")
        mesh.from_pydata([(0, 0, 0), (1, 0, 0), (1, 0, 1), (0, 0, 1)], [], [(0, 1, 2, 3)])   # Faces -Y.
        sheet = bpy.data.objects.new("Sheet", mesh)
        bpy.context.scene.collection.objects.link(sheet)
        sheet.rotation_euler, sheet.parent = (0.0, 0.0, turns[-1]), holders[-1]
        bpy.context.view_layer.update()
        world = sheet.matrix_world.copy()
        points = [world @ vertex.co for vertex in mesh.vertices]
        before = (points[1] - points[0]).cross(points[3] - points[0]).normalized()   # Its side, the order kept.
        flattened = character_compose._one_mesh(None, [sheet] + holders, "Sheet placed")
        after = flattened.data.polygons[0].normal
        state["volumes"][label + ":determinant"] = world.to_3x3().determinant()
        check(label, before.length > 0.5 and after.dot(before) > 0.99)
    with bpy.context.temp_override(active_object=obj, object=obj, selected_objects=[obj]):
        unavailable = not bpy.ops.angelo.fit_collision.poll()   # Greyed out: no hulls to fit to a flat mesh.
    check("flat:operator_unavailable", unavailable and not obj.children)
    part = ell("Flat_part", FLAT)
    before = [tuple(v.co) for v in part.data.vertices]
    joined = character_compose._one_mesh(None, [part], "Flat composed")   # Flattened in place, as before: no refusal
    check("flat:compose_flattens", joined.matrix_world == Matrix.Identity(4)   # (nothing new to roll back).
          and all(abs(v.co.y - FLAT[1][3]) < 1e-5 for v in joined.data.vertices))
    studio = ell("Flat_studio", FLAT)
    one, _base, _low, _high = studio_assets_mesh.shape([studio])
    # As on 6434e7ca097: the single object stays the asset (its Object ID kept), flattened in place.
    check("flat:studio_flattened_as_before", one is studio and studio.matrix_world.to_3x3() == Matrix.Identity(3)
          and len({round(v.co.y, 5) for v in studio.data.vertices}) == 1)
    # A mirrored part with a shape key: evaluated from its unchanged Basis key, it keeps facing out (corner order kept).
    keyed = ell("Keyed_part", MATRICES["mirror_x"][0])
    keyed.shape_key_add(name="Basis")
    keyed.shape_key_add(name="Smile").value = 0.0
    placed = character_compose._one_mesh(None, [keyed], "Keyed placed")
    bpy.context.view_layer.update()
    evaluated = placed.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mesh = evaluated.to_mesh()
    try:
        mesh.calc_loop_triangles()
        points = [v.co.copy() for v in mesh.vertices]
        shown = sum(points[a].dot(points[b].cross(points[c])) for a, b, c in
                    (tri.vertices for tri in mesh.loop_triangles)) / 6.0
    finally:
        evaluated.to_mesh_clear()
    check("keys:mirrored_part_with_keys_faces_out", shown > 0.0)
    check("flat:volume_zero",
          abs(script_kit_geometry.world_volume(ell("Flat_volume").data, FLAT, signed=True)) < 1e-9)
    # Full rank, very uneven, then turned (a share near the flatness line): measured, never taken for flat.
    thin = Matrix.Diagonal((1000.0, 0.001, 1000.0, 1.0)) @ Matrix.Rotation(math.pi / 4, 4, 'Z')
    solid = ell("Thin_volume")
    own = script_kit_geometry.world_volume(solid.data, None, signed=True)
    measured = script_kit_geometry.world_volume(solid.data, thin, signed=True)
    state["volumes"]["thin_full_rank"] = round(measured, 6)
    check("flat:full_rank_thin_volume", abs(measured - own * 1000.0) < 1e-2 * own * 1000.0)
    # A cube parented to a bone whose pose scale is (0, 1, 1): collapsed in Pose Position (fitting is unavailable),
    # fitted in Rest Position, where Blender uses the bone's full rest matrix.
    armature_data = bpy.data.armatures.new("Bone_rig")
    rig = bpy.data.objects.new("Bone_rig", armature_data)
    bpy.context.scene.collection.objects.link(rig)
    bpy.context.view_layer.objects.active = rig
    rig.select_set(True)
    bpy.ops.object.mode_set(mode='EDIT')
    bone = armature_data.edit_bones.new("hold")
    bone.head, bone.tail = (0.0, 0.0, 0.0), (0.0, 0.0, 1.0)
    bpy.ops.object.mode_set(mode='OBJECT')
    rig.pose.bones["hold"].scale = (0.0, 1.0, 1.0)
    held = ell("Bone_held")
    held.parent, held.parent_type, held.parent_bone = rig, 'BONE', "hold"
    for label, position, expected in (("bone:pose_zero_collapses", 'POSE', True),
                                      ("bone:rest_position_fits", 'REST', False)):
        armature_data.pose_position = position
        bpy.context.view_layer.update()
        with bpy.context.temp_override(active_object=held, object=held, selected_objects=[held]):
            available = bpy.ops.angelo.fit_collision.poll()
        check(label, mesh_transform.collapsed(held) is expected and available is not expected)
    check("flat:helper_refuses", mesh_transform.collapsed(ell("Flat_helper", FLAT))
          and not mesh_transform.collapsed(ell("Millimetre", Matrix.Diagonal((1e-3, 1e-3, 1e-3, 1.0)))))
    try:
        mesh_transform.inverse(FLAT)
        refused = False
    except mesh_transform.SingularTransform:
        refused = True
    check("flat:inverse_refused", refused)


def main():
    try:
        for name, (matrix, _mirrors) in MATRICES.items():
            fit_case(name, matrix, 'CONVEX')
            fit_case(name, matrix, 'DECOMPOSE')
            compose_cases(name, matrix)
            studio_case(name, matrix)
            volume_cases(name, matrix)
            decal_case(name, matrix)
        flat_cases()
        state["success"] = len(state["checks"]) == EXPECTED and all(state["checks"].values())
    except Exception:
        state["error"] = traceback.format_exc()
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_MIRRORED_BAKES", json.dumps(
        {"success": state["success"], "checks": len(state["checks"]), "expected": EXPECTED,
         "failed": sorted(k for k, v in state["checks"].items() if not v)}), flush=True)
    sys.exit(0 if state["success"] else 1)


main()
