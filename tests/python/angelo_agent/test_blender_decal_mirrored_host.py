# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A decal lands on, and faces out of, the side of a mirrored host the scene shows; a decal saved before 2.3.0 on a
mirrored host keeps the side it was made on, in a real background Blender (``decal._project``).

Blender draws a mirrored object (negative determinant) by its faces' own winding, so their world-space winding points
in. Before 2.3.0 the decal projection read that world winding: on a mirrored host a placement found no face on the side
seen (a decal on a closed mesh came out empty) or sat on the faces pointing away, and a nearest-point placement faced
in. Now the host's faces are read as drawn. For hosts of unlike kinds (a flat grid seen along its normal, a closed
L-shaped prism seen from its side, a UV sphere placed at its nearest point, and two whose faces a modifier makes: a
cube under Subdivision placed at its nearest point, the prism's Mirror-modifier half seen from its side) under
one-axis, three-axis and turned, unevenly scaled mirrors, with unmirrored controls (a turned, unevenly scaled matrix
and a two-axis flip):

* the decal has faces, each facing the way the host's surface under it is shown, and its placement check measures a
  positive lift;
* its box faces the way the surface is shown where it sits: Blender's queries name a modifier's face by the original
  face (or -1), so the seat's normal must come from the face actually hit (``decal_surface``);
* a decal mirrored by its own scale and projected again still does.

Saved decals: a decal written the pre-2.3.0 way (the host's stored order, its box facing that side, no stamp) is saved,
the file reopened and the decal projected again, unchanged and then with a new Lift: it keeps its faces and their side
(an open grid from below; the same decal mirrored by its own scale; a closed prism's inside). Held out: a pre-2.3.0
decal on an unmirrored host whose host is then mirrored follows the side shown.

The placement check's lift comes from the triangles the decal's own patch can come from (its box's projection reads
them, in the order its mesh was read by), held out on three shapes: a pre-2.3.0 decal on a mirrored closed slab whose box
reaches both faces (the faces as drawn give the top, the stored order the bottom, where 2.2.0 put it) measures a
positive lift when opened and after its refit takes the top; a new decal over a small sheet facing away (which no
projection reads), nearer its patch than its lift, measures its true lift, never the sheet's negative side; so does
one under a triangle facing up just past its box's corner, which clipping leaves out.

The side is measured from the objects' own triangles, never through the code under test: world-space winding times
the sign of the object's determinant. Expected to fail on 78aae22ce3f (2.2.0): the mirrored placements come back
empty or facing in.

Run through ``run_native_suites.py --include test_blender_decal_mirrored_host``; check ``decal-mirrored-host.json``.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import traceback
from pathlib import Path

import addon_utils  # noqa: E402
import bmesh  # noqa: E402
import bpy  # noqa: E402
import numpy as np  # noqa: E402
import mathutils  # noqa: E402
from mathutils import Matrix, Vector  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-decal-mirrored-host-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_STATE_DIR=str(OUT / "state"), ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
                  ANGELO_LIBRARY_DIR=str(OUT / "library"))
from angelo_agent import ui  # noqa: E402  (bundled add-on path)

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False

from angelo_agent import decal, decal_geometry as geo, decal_props, decal_spec, decal_verify  # noqa: E402

REPORT = OUT / "decal-mirrored-host.json"
state = {"success": False, "checks": {}, "measured": {}}

PLACE = Matrix.Translation((0.7, -1.3, 0.4))
TURN = Matrix.Rotation(0.6, 4, 'Z') @ Matrix.Rotation(0.3, 4, 'X')
MATRICES = {   # name -> matrix
    "turned_scaled": PLACE @ TURN @ Matrix.Diagonal((1.5, 1.0, 0.7, 1.0)),
    "two_axis_flip": PLACE @ Matrix.Diagonal((-1.0, -1.0, 1.0, 1.0)),
    "mirror_x": PLACE @ Matrix.Diagonal((-1.0, 1.0, 1.0, 1.0)),
    "mirror_xyz": PLACE @ Matrix.Diagonal((-1.0, -1.0, -1.0, 1.0)),
    "turned_scaled_mirror": PLACE @ TURN @ Matrix.Diagonal((1.2, -0.8, 1.0, 1.0)),
}
HOSTS = ("grid", "prism", "sphere", "cube_subsurf", "prism_mirror_modifier", "plate_solidify", "plate_array")
SAVED = ("saved_grid_below", "saved_grid_below_mirrored_decal", "saved_prism_inside")
# Per matrix and host: placed, its box, the triangle a query names, mirrored decal; saved cases: kept + relifted each; held out: one.
EXPECTED = len(MATRICES) * len(HOSTS) * 4 + len(SAVED) * 2 + 2 + 4   # + held out + mirrored again + the lift's side.


def check(name, value):
    state["checks"][name] = bool(value)


def link(name, bm, matrix):
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    obj.matrix_world = matrix
    bpy.context.view_layer.update()
    return obj


def host(kind, name, matrix):
    bm = bmesh.new()
    bm.loops.layers.uv.new("UVMap")
    if kind == "grid":
        bmesh.ops.create_grid(bm, x_segments=4, y_segments=4, size=1.0, calc_uvs=True)
    elif kind == "sphere":
        bmesh.ops.create_uvsphere(bm, u_segments=24, v_segments=12, radius=1.0, calc_uvs=True)
    elif kind == "cube_subsurf":
        bmesh.ops.create_cube(bm, size=2.0, calc_uvs=True)
    elif kind == "slab":   # A closed slab 0.1 thick: a decal box 0.15 deep reaches both its faces.
        bmesh.ops.create_cube(bm, size=1.0, calc_uvs=True)
        bmesh.ops.scale(bm, vec=(1.0, 1.0, 0.1), verts=bm.verts)
    elif kind in ("plate_solidify", "plate_array"):
        bmesh.ops.create_grid(bm, x_segments=4, y_segments=4, size=1.0, calc_uvs=True)
    else:   # A closed L-shaped prism wound outward.
        outline = [(0, 0), (2, 0), (2, 0.6), (0.6, 0.6), (0.6, 2), (0, 2)]
        bottom = [bm.verts.new((x, y, 0.0)) for x, y in outline]
        top = [bm.verts.new((x, y, 1.0)) for x, y in outline]
        bm.faces.new(list(reversed(bottom)))
        bm.faces.new(top)
        for i in range(len(outline)):
            j = (i + 1) % len(outline)
            bm.faces.new((bottom[i], bottom[j], top[j], top[i]))
        bm.normal_update()   # New faces have no normals yet; recalc_face_normals reads them.
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    obj = link(kind.title() + "_" + name, bm, matrix)
    if kind == "grid":   # Both colour domains, distinct per vertex and corner, so a corner given another's shows.
        paint = obj.data.color_attributes.new("Paint", 'FLOAT_COLOR', 'POINT')
        for index, value in enumerate(paint.data):
            value.color = ((index * 0.37) % 1.0, (index * 0.11) % 1.0, 0.5, 1.0)
        wear = obj.data.color_attributes.new("Wear", 'BYTE_COLOR', 'CORNER')
        for index, value in enumerate(wear.data):
            value.color = (0.25, (index * 0.07) % 1.0, (index * 0.29) % 1.0, 1.0)
    # Faces a modifier makes: Blender's ray and nearest-point queries name them by the original face (or -1).
    if kind == "cube_subsurf":
        obj.modifiers.new("Subdivision", 'SUBSURF').levels = 2
    elif kind == "prism_mirror_modifier":
        obj.modifiers.new("Mirror", 'MIRROR').use_axis = (True, False, False)
    elif kind == "plate_solidify":   # A thin shell: its underside, made by the modifier, faces the other way.
        obj.modifiers.new("Solidify", 'SOLIDIFY').thickness = 0.01
    elif kind == "plate_array":   # Two same-facing copies 1 cm apart, both named by the original face.
        array = obj.modifiers.new("Array", 'ARRAY')
        array.count, array.use_relative_offset, array.use_constant_offset = 2, False, True
        array.constant_offset_displace = (0.0, 0.0, 0.01)   # Both under the decal's box; far past twice its lift.
    bpy.context.view_layer.update()
    return obj


def shown_normals(obj):
    """Each face's (centre, normal) as the scene shows it: world winding, turned for a mirroring matrix."""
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
            found.append(((a + b + c) / 3, normal.normalized()))
    return found


def host_shown_normal(obj, point):
    """The host's shown face normal at its surface point nearest ``point`` (world), from Blender's own query."""
    inverse = obj.matrix_world.inverted()
    found, _location, normal, _index = obj.closest_point_on_mesh(inverse @ point)
    shown = (obj.matrix_world.to_3x3().inverted().transposed() @ normal).normalized()
    return shown if found else None


def faces_out(sticker, plate, tolerance=0.9):
    """Whether every face of ``sticker`` faces the way ``plate`` is shown under it (and there is at least one)."""
    faces = shown_normals(sticker)
    worst = min((normal.dot(host_shown_normal(plate, centre)) for centre, normal in faces), default=-2.0)
    return faces and worst > tolerance, round(worst, 6)


def view_from(plate, kind):
    """A direction the person looks from: the shown normal of a face (grid: its top; prism: its long outer side,
    y = 0, the outermost face that way)."""
    local = {"prism": Vector((1.3, 0.0, 0.5)), "prism_mirror_modifier": Vector((-2.0, 0.3, 0.5)),
             "grid": Vector((0.1, 0.05, 0.0)),   # prism_mirror_modifier: only on the modifier's mirrored half.
             "plate_solidify": Vector((0.1, 0.05, -0.01)),   # Its underside (Solidify offsets inward, -1).
             "plate_array": Vector((0.1, 0.05, 0.01))}[kind]   # The upper copy's top.
    return host_shown_normal(plate, plate.matrix_world @ local)


def placed(kind, name, matrix):
    plate = host(kind, name, matrix)
    if kind in ("sphere", "cube_subsurf"):   # The nearest point, no viewing side (the agent's "at").
        # Deep inside one face of both the 24x12 UV sphere and the level-2 Subdivision cube: (0.3, 0.5, 0.81) * 1.25
        # landed strictly on the sphere's 60 deg meridian edge (a 9.16 deg dihedral tie between two valid faces).
        point = plate.matrix_world @ (Vector((0.2, 0.54, 0.82)).normalized() * 1.25)   # Just outside.
        spec = decal_spec.validate({"decal": "warning_sign", "at": list(point), "size": [0.3, 0.3]})
    else:
        normal = view_from(plate, kind)
        spec = decal_spec.validate({"decal": "warning_sign", "towards": list(normal), "size": [0.3, 0.3]})
    made = [obj for obj, _ in decal.place(plate, spec) if obj is not None]
    bpy.context.view_layer.update()
    sticker = made[0] if made else None
    label = "%s:%s" % (kind, name)
    ok, worst = faces_out(sticker, plate) if sticker is not None else (False, -2.0)
    lift = decal_verify.decal_facts(sticker)["lift_min"] if sticker is not None else None
    state["measured"][label] = {"worst_facing": worst, "lift_min": lift}
    check(label, ok and lift is not None and lift > 0)
    if sticker is None:
        check(label + ":box", False)
        check(label + ":mirrored_decal", False)
        return
    # Its box faces the way the surface is shown where it sits (the seat's normal came from the right triangle).
    seat = sticker.matrix_world.translation
    along = sticker.matrix_world.to_3x3().col[2].normalized().dot(host_shown_normal(plate, seat))
    state["measured"][label + ":box"] = round(along, 6)
    check(label + ":box", along > 0.99)
    # The triangle a ray query names is the one the hit lies on (Blender's own closest-point measure), not a copy or
    # another side Blender's face index also names.
    surface = decal.surface(plate)
    shown = host_shown_normal(plate, seat)
    found = surface.ray_cast(np.array(seat + shown * 0.5), np.array(-shown))
    gap = None
    if found is not None:
        corners = [Vector(corner) for corner in surface.triangles[found[2]]]
        gap = (mathutils.geometry.closest_point_on_tri(Vector(found[0]), *corners) - Vector(found[0])).length
    state["measured"][label + ":triangle"] = gap
    check(label + ":triangle", gap is not None and gap < 1e-5)
    sticker.scale.x = -sticker.scale.x   # Mirrored by its own scale, projected again: the same side.
    bpy.context.view_layer.update()
    decal.reproject(sticker)
    bpy.context.view_layer.update()
    ok, worst = faces_out(sticker, plate)
    state["measured"][label + ":mirrored_decal"] = worst
    check(label + ":mirrored_decal", ok and sticker.matrix_world.to_3x3().determinant() < 0)


def _baseline():
    """2.2.0's own decal module when ``ANGELO_BASELINE_ADDON`` names a 2.2.0 ``angelo_agent`` folder (loaded as a
    separate package, its ``__init__`` never run), else None."""
    folder = os.environ.get("ANGELO_BASELINE_ADDON")
    if not folder:
        return None
    import importlib
    import types
    package = types.ModuleType("angelo_agent_baseline")
    package.__path__ = [folder]
    sys.modules["angelo_agent_baseline"] = package
    module = importlib.import_module("angelo_agent_baseline.decal")
    state["baseline_writer"] = folder
    return module


BASELINE = _baseline()


def written_before_2_3_0(plate, point, facing, mirror_decal=False):
    """A decal as 2.2.0 wrote it on ``plate``: its box faces ``facing`` (``mirror_decal``: then mirrored across its
    width and projected again), no stamp (``decal.AS_DRAWN``), as in a file saved by 2.2.0. With
    ``ANGELO_BASELINE_ADDON``, 2.2.0's own code writes it; otherwise this code's stored-order path, which reproduces
    2.2.0's writer for a mirrored host (stored order, no corner reversal: ``decal._new_mesh_data`` at 78aae22ce3f)."""
    item = decal_spec.validate({"decal": "warning_sign", "towards": [0, 0, 1]})["items"][0]
    box = geo.box_matrix(np.array(point), geo.frame(None, np.array(facing)), (0.3, 0.3, 0.15))
    writer = BASELINE or decal
    obj = writer.make(plate, item, box, {})
    if mirror_decal:
        obj.scale.x = -obj.scale.x
        bpy.context.view_layer.update()
    if BASELINE is None:
        obj.angelo_decal[decal.AS_DRAWN] = 0
        decal.reproject(obj)
        del obj.angelo_decal[decal.AS_DRAWN]
    elif mirror_decal:
        BASELINE.reproject(obj)
    bpy.context.view_layer.update()
    return obj


def mesh_state(obj):
    """Its faces as the scene shows them: per face, in order, each corner's rounded world position, every UV map's
    and corner colour's value there, and its point colours; and each face's side."""
    world, mesh = obj.matrix_world, obj.data
    corners = [layer for layer in mesh.color_attributes if layer.domain == 'CORNER']
    points = [layer for layer in mesh.color_attributes if layer.domain == 'POINT']

    def corner(loop):
        index = mesh.loops[loop].vertex_index
        return (tuple(round(c, 5) for c in world @ mesh.vertices[index].co),
                tuple(tuple(round(c, 5) for c in layer.data[loop].uv) for layer in mesh.uv_layers),
                tuple(tuple(round(c, 5) for c in layer.data[loop].color) for layer in corners),
                tuple(tuple(round(c, 5) for c in layer.data[index].color) for layer in points))
    return sorted(tuple(corner(loop) for loop in polygon.loop_indices) for polygon in mesh.polygons), \
        [tuple(round(c, 4) for c in n) for _c, n in shown_normals(obj)]


def saved_cases():
    matrix = MATRICES["mirror_x"]
    grid = host("grid", "saved", matrix)
    below = -host_shown_normal(grid, grid.matrix_world.translation)
    plain = written_before_2_3_0(grid, grid.matrix_world @ Vector((0.2, -0.1, 0.0)), below)
    flipped = written_before_2_3_0(grid, grid.matrix_world @ Vector((-0.4, 0.3, 0.0)), below, mirror_decal=True)
    prism = host("prism", "saved", MATRICES["turned_scaled_mirror"])
    outer = prism.matrix_world @ Vector((1.3, 0.0, 0.5))
    inside = written_before_2_3_0(prism, outer, -host_shown_normal(prism, outer))
    # Held out: made the pre-2.3.0 way on an unmirrored host (where both orders agree), its host mirrored later.
    later = host("grid", "later", MATRICES["turned_scaled"])
    up = host_shown_normal(later, later.matrix_world.translation)
    moved = written_before_2_3_0(later, later.matrix_world @ Vector((0.1, 0.2, 0.0)), up)
    names = {"saved_grid_below": plain.name, "saved_grid_below_mirrored_decal": flipped.name,
             "saved_prism_inside": inside.name}
    bpy.context.view_layer.update()
    before = {label: mesh_state(bpy.data.objects[name]) for label, name in names.items()}
    names["held_out"] = moved.name
    path = OUT / "saved-before-2-3-0.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(path))
    bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=False)
    decal.forget()
    for label in SAVED:
        obj = bpy.data.objects[names[label]]
        kept = decal.AS_DRAWN not in obj.angelo_decal.keys()
        # Its placement check reads its lift from the side it was made on, before any refit too.
        opened_lift = decal_verify.decal_facts(obj)["lift_min"]
        lifted = (opened_lift or 0) > 0
        decal_props.refit(obj)   # The same inputs: nothing changes.
        bpy.context.view_layer.update()
        state["measured"][label + ":faces"] = len(obj.data.polygons)
        why = {"unstamped_when_opened": kept, "lift_min_when_opened": opened_lift, "faces": len(obj.data.polygons),
               "same_state": mesh_state(obj) == before[label], "same_sides": mesh_state(obj)[1] == before[label][1],
               "stamp_after": obj.angelo_decal.get(decal.AS_DRAWN)}
        state["measured"][label + ":why"] = why
        check(label + ":kept", kept and lifted and why["faces"] > 0 and why["same_state"] and why["stamp_after"] == 0)
        sides = mesh_state(obj)[1]
        obj.angelo_decal.offset = obj.angelo_decal.offset * 3   # A new Lift (the live refit's one way).
        decal_props.refit(obj)
        bpy.context.view_layer.update()
        facts = decal_verify.decal_facts(obj)
        state["measured"][label + ":relifted"] = {"faces": len(obj.data.polygons), "lift_min": facts["lift_min"],
                                                  "same_sides": mesh_state(obj)[1] == sides}
        check(label + ":relifted", len(obj.data.polygons) == state["measured"][label + ":faces"]
              and mesh_state(obj)[1] == sides and facts["lift_min"] > 0)
    # Its host unmirrored, then mirrored again: the recorded choice stays, and the decal comes back on its side.
    plain = bpy.data.objects[names["saved_grid_below"]]
    faces, sides = len(plain.data.polygons), mesh_state(plain)[1]
    for _turn in range(2):
        plain.angelo_decal.host.scale.x = -plain.angelo_decal.host.scale.x
        bpy.context.view_layer.update()
        decal_props.refit(plain)
        bpy.context.view_layer.update()
    check("saved_grid_below:mirrored_again", plain.angelo_decal.get(decal.AS_DRAWN) == 0
          and len(plain.data.polygons) == faces and mesh_state(plain)[1] == sides)
    moved = bpy.data.objects[names["held_out"]]
    plate = moved.angelo_decal.host
    plate.scale.x = -plate.scale.x
    bpy.context.view_layer.update()
    decal_props.refit(moved)
    bpy.context.view_layer.update()
    ok, worst = faces_out(moved, plate)
    state["measured"]["held_out"] = worst
    check("held_out:host_mirrored_later", ok and moved.angelo_decal.get(decal.AS_DRAWN) == 1)


def lift_side_cases():
    """The lift's sign from the decal's own patch's triangles (held out; decal.read_triangles)."""
    slab = host("slab", "both", MATRICES["mirror_x"])
    centre = slab.matrix_world.translation
    both = written_before_2_3_0(slab, centre, Vector((0.0, 0.0, 1.0)))
    bpy.context.view_layer.update()
    opened = decal_verify.decal_facts(both)["lift_min"]
    decal_props.refit(both)   # Unstamped: the faces as drawn give a patch (the top), so it takes them.
    bpy.context.view_layer.update()
    refit = decal_verify.decal_facts(both)["lift_min"]
    state["measured"]["slab_both_orders"] = {"opened": opened, "refit": refit,
                                             "stamp": both.angelo_decal.get(decal.AS_DRAWN)}
    check("slab_both_orders:opened", opened is not None and opened > 0.9)
    check("slab_both_orders:refit", refit is not None and refit > 0.9 and both.angelo_decal.get(decal.AS_DRAWN) == 1
          and faces_out(both, slab)[0])
    plate = host("grid", "sheet", PLACE)
    item = decal_spec.validate({"decal": "warning_sign", "towards": [0, 0, 1]})["items"][0]
    box = geo.box_matrix(np.array(plate.matrix_world.translation), geo.frame(None, np.array((0.0, 0.0, 1.0))),
                         (0.3, 0.3, 0.15))
    sticker = decal.make(plate, item, box, {})
    lift = sticker.angelo_decal.offset
    bm = bmesh.new()   # A small sheet facing away (-Z) halfway up the lift, over the patch's centre vertex.
    bm.from_mesh(plate.data)
    corners = [bm.verts.new((x, y, 0.5 * lift)) for x, y in ((-0.02, -0.02), (-0.02, 0.02), (0.02, 0.02),
                                                              (0.02, -0.02))]
    face = bm.faces.new(corners)
    face.normal_update()
    facing_away = face.normal.z < 0
    bm.to_mesh(plate.data)
    bm.free()
    plate.data.update()
    decal.forget()
    bpy.context.view_layer.update()
    measured = decal_verify.decal_facts(sticker)["lift_min"]
    state["measured"]["sheet_facing_away"] = {"lift_min": measured, "sheet_faces_away": facing_away}
    check("sheet_facing_away", facing_away and measured is not None and measured > 0.9)
    # A triangle facing up just past the box's corner (its bounds overlap the box; clipping leaves nothing of it), a
    # little above the lifted corner and nearer it than the surface under it: never the one the lift is read from.
    corner = host("grid", "corner", PLACE)
    sticker = decal.make(corner, item, box, {})
    sticker.angelo_decal.offset = 0.02
    decal.reproject(sticker)
    bpy.context.view_layer.update()
    bm = bmesh.new()
    bm.from_mesh(corner.data)
    edge = [bm.verts.new((x, y, 0.024)) for x, y in ((0.21, 0.10), (0.21, 0.21), (0.10, 0.21))]
    face = bm.faces.new(edge)
    face.normal_update()
    upward = face.normal.z > 0
    bm.to_mesh(corner.data)
    bm.free()
    corner.data.update()
    decal.forget()
    bpy.context.view_layer.update()
    measured = decal_verify.decal_facts(sticker)["lift_min"]
    state["measured"]["triangle_past_the_corner"] = {"lift_min": measured, "faces_up": upward}
    check("triangle_past_the_corner", upward and measured is not None and measured > 0.9)


def main():
    try:
        for name, matrix in MATRICES.items():
            for kind in HOSTS:
                placed(kind, name, matrix)
        saved_cases()
        lift_side_cases()
        state["success"] = len(state["checks"]) == EXPECTED and all(state["checks"].values())
    except Exception:
        state["error"] = traceback.format_exc()
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_DECAL_MIRRORED_HOST", json.dumps(
        {"success": state["success"], "checks": len(state["checks"]), "expected": EXPECTED,
         "failed": sorted(k for k, v in state["checks"].items() if not v)}), flush=True)
    sys.exit(0 if state["success"] else 1)


main()
