# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Scatter's foliage paint brush in the running app (doc/angelo/scatter.rst, "Paint"), by program.

Background, on two unrelated scenes (a hillside terrain with a boulder on it; a rotated, scaled and moved system on a
small plinth). Through ``angelo.scatter_paint`` (the agent's path) and ``scatter_paint.stroke``: a stroke places
points on any mesh under it (a boulder that is not the surface), each an instance of its layer carrying its asset by
weight, its alignment and its scale; no two instances, painted or procedural, closer than the sum of their radii; the
procedural layers keep clear of painted points; strength 0 places nothing and the same seed repeats a stroke; the
slope and height limits hold; Erase takes only points inside the brush and of its layer (or every layer); Smooth
thins clumps; painted points survive a save and reload; a moved, turned and scaled system paints where the surface
is; a system the brush cannot paint is refused saying the fix. Timings: a dab and a stroke's start beside 100,000
painted points, and evaluating the system then. Writes scatter-paint.json under ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import math
import tempfile
import time
import traceback
from pathlib import Path

import bpy
import numpy as np

from angelo_agent import scatter_nodes, scatter_ops, scatter_paint, scatter_spec, scatter_system  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-scatter-paint"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = {"phase": "start", "success": False, "checks": {}, "details": {}, "facts": {}}


def write_report():
    (OUT / "scatter-paint.json").write_text(json.dumps(REPORT, indent=1, default=float), encoding="utf-8")


def check(name, passed, detail=""):
    REPORT["checks"][name] = bool(passed)
    REPORT["details"][name] = detail


def facts(made):
    bpy.context.view_layer.update()
    return scatter_system.facts(made, bpy.context.evaluated_depsgraph_get())


def paint(made, path, **options):
    """``angelo.scatter_paint`` by program on ``made``; its receipt (None when refused)."""
    options.setdefault("radius", 1.5)
    options.setdefault("strength", 1.0)
    result = bpy.ops.angelo.scatter_paint("EXEC_DEFAULT", system=made.name, path=json.dumps(path), **options)
    return json.loads(made["angelo_scatter_paint"]) if result == {"FINISHED"} else None


def painted(made):
    """The system's painted points: world positions and their layers."""
    mesh = made.data
    count = len(mesh.vertices)
    co = np.zeros(count * 3)
    mesh.vertices.foreach_get("co", co)
    layer = np.zeros(count, dtype=np.int32)
    if count:
        mesh.attributes[scatter_nodes.LAYER_ATTRIBUTE].data.foreach_get("value", layer)
    world = np.c_[co.reshape(-1, 3), np.ones(count)] @ np.array(made.matrix_world).T
    return world[:, :3], layer


def spacing(made, radii):
    """The closest pair of instances over their radii; ``facts`` reads positions in the system's own space, where
    the radii are measured."""
    got = facts(made)
    return scatter_system.min_spacing(got["positions"], got["layer"], radii), got


def instanced(made):
    """Whether every painted point has an instance at its place (in the system's space) of its own layer."""
    got = facts(made)
    co = np.zeros(len(made.data.vertices) * 3)
    made.data.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3)
    _world, layer = painted(made)
    for point, own in zip(co, layer):
        near = np.linalg.norm(got["positions"] - point, axis=1) < 1e-4
        if not (near & (got["layer"] == own)).any():
            return False
    return len(co) > 0


def hillside():
    """Scene one: a terrain rising at 30 degrees where y > 0 (flat elsewhere), a boulder on the flat."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=60, y_subdivisions=60, size=30.0)
    ground = bpy.context.active_object
    ground.name = "Hillside"
    for vertex in ground.data.vertices:
        vertex.co.z = max(0.0, vertex.co.y) * math.tan(math.radians(30.0))
    bpy.ops.mesh.primitive_cube_add(size=4.0, location=(-8.0, -8.0, 2.0))
    boulder = bpy.context.active_object
    boulder.name = "Boulder"
    assets = []
    for name, size, z in (("Fern", 0.6, -50.0), ("Shrub", 1.0, -60.0), ("Stone", 0.4, -70.0)):
        bpy.ops.mesh.primitive_ico_sphere_add(radius=size / 2.0, location=(0.0, 0.0, z))
        bpy.context.active_object.name = name
        assets.append(bpy.context.active_object)
    bpy.context.view_layer.update()
    return ground, boulder, assets


def layers():
    return scatter_spec.check_layers([
        {"name": "Ferns", "assets": [{"object": "Fern", "weight": 1.0}, {"object": "Shrub", "weight": 3.0}],
         "density": 2.0, "seed": 3, "transform": {"align": 1.0, "scale": [0.9, 1.1]}},
        {"name": "Stones", "assets": [{"object": "Stone"}], "density": 1.5, "seed": 5}])


def placement(ground, boulder, fern, shrub, stone):
    made, radii = scatter_system.create(bpy.context, ground, layers(), [[fern, shrub], [stone]])
    before = facts(made)
    check("a_new_system_has_no_painted_points", len(made.data.vertices) == 0 and before["instances"] > 0,
          "%d procedural instances" % before["instances"])
    # On the boulder's top (not the surface), straight down.
    receipt = paint(made, [[-9.0, -9.0, 10.0], [-7.0, -7.0, 10.0]], radius=1.2, seed=1)
    points, layer = painted(made)
    on_top = np.abs(points[:, 2] - 4.0) < 1e-3
    check("paints_any_mesh_under_the_stroke", receipt is not None and receipt["placed"] > 0 and on_top.all(),
          "%s placed, %d on the boulder's top" % (receipt and receipt["placed"], on_top.sum()))
    # A long stroke over the flat and the slope.
    receipt = paint(made, [[-12.0, 6.0, 20.0], [12.0, 6.0, 20.0], [12.0, -4.0, 20.0]], radius=2.0, seed=2)
    after = facts(made)
    added = after["instances"] - before["instances"]
    ratio, _got = spacing(made, radii)
    check("painted_points_are_instances", receipt["placed"] > 0 and instanced(made),
          "%d placed; instances %+d (procedural ones near them give way)" % (receipt["placed"], added))
    check("spacing_across_painted_and_procedural", ratio >= 1.0 - scatter_ops.SPACING_TOLERANCE, round(ratio, 4))
    # Assets by weight (1:3) among the painted points' instances: read the mesh's asset indices.
    asset = np.zeros(len(made.data.vertices), dtype=np.int32)
    made.data.attributes[scatter_nodes.ASSET_ATTRIBUTE].data.foreach_get("value", asset)
    share = float((asset == 1).mean())
    check("assets_by_weight", 0.6 <= share <= 0.9, "%.2f of the painted points are the weight-3 asset" % share)
    # Align 1: each painted point's Z axis is the surface's normal (the slope's, 30 degrees, where y > 0.5).
    rotation = np.zeros(len(made.data.vertices) * 4)
    made.data.attributes[scatter_nodes.ROTATION_ATTRIBUTE].data.foreach_get("value", rotation)
    w, x, y, z = rotation.reshape(-1, 4).T
    up_z = 1.0 - 2.0 * (x * x + y * y)   # The rotated Z axis's z: cos of its tilt.
    points, layer = painted(made)
    slope_points = points[:, 1] > 0.5
    tilt = np.degrees(np.arccos(np.clip(up_z[slope_points], -1.0, 1.0)))
    check("aligned_to_the_surface", slope_points.any() and np.abs(tilt - 30.0).max() < 0.5,
          "tilt %.2f to %.2f degrees" % (tilt.min(), tilt.max()) if slope_points.any() else "none on the slope")
    # Review r3 SHOULD 8: tiny equal weights (1e-50, same fixture as test_blender_scatter_rebuild) must normalize
    # before narrowing to float32 so Paint draws both assets evenly instead of underflowing to 0.0f.
    tiny, _tiny_radii = scatter_system.create(bpy.context, ground, scatter_spec.check_layers([
        {"name": "Tiny", "assets": [{"object": "Fern", "weight": 1e-50}, {"object": "Shrub", "weight": 1e-50}],
         "density": 3.0, "seed": 7}]), [[fern, shrub]])
    scatter_system.set_inputs(tiny, {"Density Scale": 0.0})
    paint(tiny, [[-12.0, -10.0, 20.0], [12.0, -10.0, 20.0], [12.0, -4.0, 20.0], [-12.0, -4.0, 20.0]],
          radius=2.5, seed=19)
    tiny_asset = np.zeros(len(tiny.data.vertices), dtype=np.int32)
    if len(tiny_asset):
        tiny.data.attributes[scatter_nodes.ASSET_ATTRIBUTE].data.foreach_get("value", tiny_asset)
    tiny_share = float((tiny_asset == 1).mean()) if len(tiny_asset) else 0.0
    check("tiny_equal_weights_draw_evenly", len(tiny_asset) >= 40 and 0.3 <= tiny_share <= 0.7,
          "%.2f of %d painted points are asset 1" % (tiny_share, len(tiny_asset)))
    bpy.data.objects.remove(tiny)
    return made, radii


def limits_and_strength(made, radii):
    count = len(made.data.vertices)
    paint(made, [[6.0, 10.0, 30.0]], radius=3.0, strength=0.0, seed=3)
    check("strength_zero_places_nothing", len(made.data.vertices) == count)
    paint(made, [[0.0, 10.0, 30.0]], radius=3.0, slope_max=20.0, seed=4)   # The 30 degree slope.
    check("slope_limit_holds", len(made.data.vertices) == count, "%d placed" % (len(made.data.vertices) - count))
    paint(made, [[6.0, -10.0, 30.0]], radius=3.0, use_height=True, height_min=1.0, height_max=50.0, seed=5)
    check("height_limit_holds", len(made.data.vertices) == count, "%d placed" % (len(made.data.vertices) - count))
    # The same stroke with the same seed on the same points repeats exactly (on a copy of the system).
    twin = made.copy()
    twin.data = made.data.copy()
    bpy.context.scene.collection.objects.link(twin)
    a = paint(made, [[-3.0, -12.0, 30.0], [3.0, -12.0, 30.0]], radius=1.5, layer="Stones", seed=9)
    b = paint(twin, [[-3.0, -12.0, 30.0], [3.0, -12.0, 30.0]], radius=1.5, layer="Stones", seed=9)
    check("same_seed_same_stroke", a["placed"] == b["placed"] > 0 and np.allclose(painted(made)[0], painted(twin)[0]),
          "%d and %d" % (a["placed"], b["placed"]))
    bpy.data.objects.remove(twin)


def erase_and_smooth(made, radii):
    points, layer = painted(made)
    centre = np.array((0.0, 6.0, 6.0 * math.tan(math.radians(30.0))))   # Where the stroke's ray meets the slope.
    inside = np.linalg.norm(points - centre, axis=1) < 1.95
    ferns = int((inside & (layer == 0)).sum())
    stones_before = int((layer == 1).sum())
    receipt = paint(made, [[0.0, 6.0, 30.0]], mode="ERASE", radius=2.0, hardness=1.0, seed=6)
    points_after, layer_after = painted(made)
    left = np.linalg.norm(points_after - centre, axis=1) < 1.95
    check("erase_takes_the_layers_points_inside", receipt["removed"] >= ferns > 0
          and not (left & (layer_after == 0)).any() and int((layer_after == 1).sum()) == stones_before,
          "%d removed of %d inside" % (receipt["removed"], ferns))
    receipt = paint(made, [[-3.0, -12.0, 30.0], [3.0, -12.0, 30.0]], mode="ERASE", radius=1.5, hardness=1.0,
                    every_layer=True, seed=7)
    check("erase_every_layer", receipt["removed"] > 0 and receipt["painted"]["Stones"] < stones_before,
          "%d removed" % receipt["removed"])
    # A dense patch then Smooth at a wide relax: fewer points, none removed outside the brush.
    paint(made, [[8.0, -12.0, 30.0], [12.0, -12.0, 30.0]], radius=2.0, seed=8)
    before = len(made.data.vertices)
    receipt = paint(made, [[10.0, -12.0, 30.0]], mode="SMOOTH", radius=3.0, relax=3.0, hardness=1.0, seed=8)
    check("smooth_thins_clumps", receipt["removed"] > 0 and len(made.data.vertices) == before - receipt["removed"],
          "%d removed" % receipt["removed"])
    ratio, _got = spacing(made, radii)
    check("spacing_after_every_stroke", ratio >= 1.0 - scatter_ops.SPACING_TOLERANCE, round(ratio, 4))


def save_and_reload(name):
    made = bpy.data.objects[name]
    count, instances = len(made.data.vertices), facts(made)["instances"]
    path = str(OUT / "scatter-paint.blend")
    bpy.ops.wm.save_as_mainfile(filepath=path, copy=True)
    bpy.ops.wm.open_mainfile(filepath=path)
    again = bpy.data.objects[name]
    check("painted_points_survive_a_reload", len(again.data.vertices) == count
          and facts(again)["instances"] == instances, "%d points, %d instances" % (count, instances))


def plinth():
    """Scene two: a small plinth, the system turned, scaled and moved (it paints in its own space)."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.mesh.primitive_cylinder_add(radius=3.0, depth=1.0, location=(20.0, -5.0, 0.5))
    top = bpy.context.active_object
    top.name = "Plinth"
    bpy.ops.mesh.primitive_cone_add(radius1=0.3, depth=0.8, location=(0.0, 0.0, -30.0))
    bpy.context.active_object.name = "Reed"
    reed = bpy.context.active_object
    made, radii = scatter_system.create(bpy.context, top, scatter_spec.check_layers([
        {"name": "Reeds", "assets": [{"object": "Reed"}], "density": 4.0, "seed": 1}]), [[reed]])
    from mathutils import Matrix
    made.matrix_world = Matrix.Translation((2.0, 1.0, 0.5)) @ Matrix.Rotation(0.7, 4, "Z") @ Matrix.Scale(2.0, 4)
    bpy.context.view_layer.update()
    receipt = paint(made, [[18.5, -5.5, 5.0], [21.5, -4.5, 5.0]], radius=1.2, seed=11)
    points, _layer = painted(made)
    on_top = (np.abs(points[:, 2] - 1.0) < 1e-3) & (np.linalg.norm(points[:, :2] - (20.0, -5.0), axis=1) <= 3.0)
    got = facts(made)
    check("moved_system_paints_where_the_surface_is", receipt["placed"] > 0 and on_top.all() and instanced(made),
          "%d placed, %d on the plinth" % (receipt["placed"], on_top.sum()))
    ratio = scatter_system.min_spacing(got["positions"], got["layer"], radii)   # The system's own space.
    check("moved_system_spacing", ratio >= 1.0 - scatter_ops.SPACING_TOLERANCE, round(ratio, 4))
    return made


def refusals(made):
    def refused(fix):
        before = len(made.data.vertices)
        try:
            result = bpy.ops.angelo.scatter_paint("EXEC_DEFAULT", system=made.name, path="[[20, -5, 5]]")
        except RuntimeError:   # The operator's ERROR report raises in a background call.
            result = {"CANCELLED"}
        fix()
        return result == {"CANCELLED"} and len(made.data.vertices) == before
    group = scatter_system.modifier(made).node_group
    version = group[scatter_nodes.VERSION_PROPERTY]
    del group[scatter_nodes.VERSION_PROPERTY]
    outdated = refused(lambda: group.__setitem__(scatter_nodes.VERSION_PROPERTY, version))
    group[scatter_nodes.VERSION_PROPERTY] = version + 1
    unknown = refused(lambda: group.__setitem__(scatter_nodes.VERSION_PROPERTY, version))
    made.data.edges.add(1)
    faces = refused(lambda: None)
    check("refuses_what_it_cannot_paint", outdated and unknown and faces, "outdated %s, unknown %s, edges %s" % (
        outdated, unknown, faces))
    try:
        scatter_paint.check(made)
        said = ""
    except scatter_spec.ScatterError as error:
        said = str(error)
    check("a_refusal_says_the_fix", "edges or faces" in said and "Edit Mode" in said, said)


def safety(made):
    """Review r1: erasing what Edit Mode's selection history names, a mesh with shape keys, Make Editable on a
    version 3 group, and a painted attribute of another type."""
    import bmesh
    from angelo_agent import scatter_realize
    path = [[18.5, -5.5, 5.0], [21.5, -4.5, 5.0]]
    bpy.context.view_layer.objects.active = made
    made.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    edit = bmesh.from_edit_mesh(made.data)
    edit.verts.ensure_lookup_table()
    edit.select_history.add(edit.verts[len(edit.verts) - 1])   # The highest point, saved in the history.
    bmesh.update_edit_mesh(made.data)
    bpy.ops.object.mode_set(mode="OBJECT")
    made.shape_key_add(name="Basis")
    erased = paint(made, path, mode="ERASE", radius=4.0, hardness=1.0, every_layer=True, seed=12)
    blocks = [len(block.data) for block in made.data.shape_keys.key_blocks]
    bpy.ops.object.mode_set(mode="EDIT")   # Read a stale history index and shorter key blocks: the app stopped.
    bpy.ops.object.mode_set(mode="OBJECT")
    check("erase_leaves_edit_mode_and_shape_keys_whole", erased and erased["removed"] > 0
          and blocks == [len(made.data.vertices)], "%s removed, blocks %s" % (erased and erased["removed"], blocks))
    placed = paint(made, path, seed=13)
    basis = np.array([key.co[:] for key in made.data.shape_keys.key_blocks[0].data])
    points = np.array([vertex.co[:] for vertex in made.data.vertices])
    check("painted_points_rest_in_the_shape_keys", placed and placed["placed"] > 0 and basis.shape == points.shape
          and np.allclose(basis, points), "%s placed" % (placed and placed["placed"]))
    made.shape_key_clear()
    group = scatter_system.modifier(made).node_group
    group[scatter_nodes.VERSION_PROPERTY] = 3   # As a 2.3.0 candidate saved it.
    receipt = scatter_realize.realize(bpy.context, made, confirm=True)
    scatter_realize.restore(bpy.context, made)
    group[scatter_nodes.VERSION_PROPERTY] = scatter_nodes.VERSION
    check("make_editable_reads_a_version_3_group", receipt["objects"] > 0, str(receipt.get("objects")))
    attributes = made.data.attributes
    attributes.remove(attributes["id"])
    attributes.new("id", "FLOAT", "POINT")
    before = len(made.data.vertices)
    try:
        refused = bpy.ops.angelo.scatter_paint("EXEC_DEFAULT", system=made.name, path=json.dumps(path),
                                               radius=1.2, strength=1.0, seed=14) == {"CANCELLED"}
    except RuntimeError:
        refused = True
    try:
        scatter_paint.check(made)
        said = ""
    except scatter_spec.ScatterError as error:
        said = str(error)
    refused = refused and "attribute named id" in said   # Review r2 SHOULD 5: said through the refusal path.
    check("a_painted_attribute_of_another_type_is_refused_first", refused and len(made.data.vertices) == before,
          "%d points before, %d after" % (before, len(made.data.vertices)))
    # Review r3 SHOULD 7: a vertex group named ``id`` (or ``angelo_scale``) is exposed as a point float by the
    # native accessor; preflight must refuse it through the localized path before any dab raises ValueError.
    attributes.remove(attributes["id"])
    vg_ok = True
    for vg_name in ("id", "angelo_scale"):
        group_entry = made.vertex_groups.new(name=vg_name)
        before_vg = len(made.data.vertices)
        try:
            vg_refused = bpy.ops.angelo.scatter_paint("EXEC_DEFAULT", system=made.name, path=json.dumps(path),
                                                      radius=1.2, strength=1.0, seed=15) == {"CANCELLED"}
        except RuntimeError:
            vg_refused = True
        try:
            scatter_paint.check(made)
            vg_said = ""
        except scatter_spec.ScatterError as error:
            vg_said = str(error)
        made.vertex_groups.remove(group_entry)
        vg_ok = vg_ok and vg_refused and ("attribute named " + vg_name in vg_said) \
            and len(made.data.vertices) == before_vg
    check("a_conflicting_vertex_group_is_refused_first", vg_ok)


def _ortho_matrix(half_w, half_h, near_z, far_z):
    """Top-down orthographic projection mapping world (x, y, z) to NDC (near_z -> -1, far_z -> +1)."""
    mat = np.zeros((4, 4), dtype=np.float64)
    mat[0, 0], mat[1, 1] = 1.0 / half_w, 1.0 / half_h
    mat[2, 2], mat[2, 3] = 2.0 / (far_z - near_z), -(far_z + near_z) / (far_z - near_z)
    mat[3, 3] = 1.0
    return mat


def _brush_harness(system, region, scene, view_layer, layer_at=0):
    """Lightweight harness bound to ``ANGELO_OT_scatter_paint``'s real methods for live BG hand-brush tests."""
    from types import SimpleNamespace
    from angelo_agent import scatter_paint_ui
    cls = scatter_paint_ui.ANGELO_OT_scatter_paint

    class Harness:
        def __init__(self):
            self.system = system.name
            self.layer = ""
            self.system_uid = system.session_uid
            self.layer_at = layer_at
            self.stroke = None
            self.pointer = None
            self.last = None
            self.region_pointer = region.session_uid
            self.scene_uid = scene.session_uid
            self.view_layer_name = view_layer.name
            self.held_mode = None
            self.rng = np.random.default_rng(77)
            self.depsgraph = None
            self._handle = "bg_harness"
            self.reports = []

        def report(self, kind, message):
            self.reports.append((kind, message))

        def _teardown(self, context):
            if self._handle is None:
                return
            self._handle = None
            if self.stroke is not None:
                self.stroke.end()
                self.stroke = None
            scatter_paint_ui.painting[0] = max(0, scatter_paint_ui.painting[0] - 1)

    for name in ("_settings", "_system_now", "_layers", "_status", "_end", "_start_stroke", "_finish_stroke",
                 "_dab", "_dabs_to_pointer", "_key", "_context_gone", "modal"):
        setattr(Harness, name, cls.__dict__[name])
    scatter_paint_ui.painting[0] += 1
    return Harness(), SimpleNamespace


def clipping():
    """Review r2 MUST 3 & r3 MUST 1: synthetic clip-segment test plus live BG orthographic Alt+B clipped Erase
    and Smooth (centre ray advanced 80 m past near plane must keep cursor radius) and Material Preview / Rendered
    modes (unclipped geometry)."""
    from types import SimpleNamespace
    from angelo_agent import scatter_paint_ui

    class View:   # A RegionView3D's clipping region: inside where x > -1, x < 1, y > -1, y < 1 (planes (n, w)).
        use_clip_planes = True
        clip_planes = [(1, 0, 0, 1), (-1, 0, 0, 1), (0, 1, 0, 1), (0, -1, 0, 1), (0, 0, 0, 1), (0, 0, 0, 1)]
    origins = np.array([[-5.0, 0.0, 0.0], [0.0, 0.0, 0.0], [-5.0, 3.0, 0.0], [-5.0, 0.5, 0.0]])
    unit = np.array([[1.0, 0.0, 0.0], [1.0, 0.0, 0.0], [1.0, 0.0, 0.0], [1.0, 0.0, 0.0]])
    moved, left = scatter_paint_ui.clipped(View, origins, unit, np.array([10.0, 10.0, 10.0, 3.0]))
    expected_origins = [[-1.0, 0.0, 0.0], [0.0, 0.0, 0.0], None, None]
    ok = abs(left[0] - 2.0) < 1e-9 and np.allclose(moved[0], expected_origins[0]) and abs(left[1] - 1.0) < 1e-9 \
        and np.allclose(moved[1], expected_origins[1]) and left[2] == 0.0 and left[3] == 0.0
    View.use_clip_planes = False
    _same, whole = scatter_paint_ui.clipped(View, origins, unit, np.array([10.0, 10.0, 10.0, 3.0]))
    check("hand_rays_keep_to_the_clipping_region", ok and list(whole) == [10.0, 10.0, 10.0, 3.0],
          "%s / %s" % (np.round(left, 3).tolist(), np.round(moved, 3).tolist()))

    # Live BG scene: real SpaceView3D, real Scatter system and real native cast/erase/smooth/paint.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.mesh.primitive_plane_add(size=30.0)
    ground = bpy.context.active_object
    ground.name = "ClipGround"
    bpy.ops.mesh.primitive_ico_sphere_add(radius=0.2, location=(0.0, 0.0, -40.0))
    tuft = bpy.context.active_object
    tuft.name = "ClipTuft"
    made, _radii = scatter_system.create(bpy.context, ground, scatter_spec.check_layers([
        {"name": "Tufts", "assets": [{"object": "ClipTuft"}], "density": 4.0, "spacing": 0.6, "seed": 2}]), [[tuft]])
    scatter_system.set_inputs(made, {"Density Scale": 0.0})
    paint(made, [[-10.0, 0.0, 5.0], [10.0, 0.0, 5.0]], radius=2.5, strength=1.0, seed=41)
    bpy.context.view_layer.update()

    win = bpy.context.window_manager.windows[0]
    area = next(a for a in win.screen.areas if a.type == "VIEW_3D")
    space = area.spaces.active
    region = SimpleNamespace(type="WINDOW", x=0, y=0, width=1000, height=1000, as_pointer=lambda: 901, session_uid=901)
    # Top-down ortho (10 px/m, near z=100, far z=-100); Alt+B box enters at z=20 (80 m past near plane).
    planes = [(0.0, 0.0, -1.0, 20.0), (0.0, 0.0, 1.0, 20.0),
              (1.0, 0.0, 0.0, 12.0), (-1.0, 0.0, 0.0, 12.0), (0.0, 0.0, 0.0, 1.0), (0.0, 0.0, 0.0, 1.0)]
    view = SimpleNamespace(perspective_matrix=_ortho_matrix(50.0, 50.0, 100.0, -100.0),
                           use_clip_planes=True, clip_planes=planes)
    settings = bpy.context.window_manager.angelo_scatter_brush
    settings.radius, settings.strength, settings.hardness, settings.relax = 20, 1.0, 1.0, 3.0   # 20 px = 2.0 m.
    settings.every_layer = False
    space.shading.type = "SOLID"
    ctx = SimpleNamespace(scene=bpy.context.scene, view_layer=bpy.context.view_layer, area=area, region=region,
                          space_data=space, region_data=view, window_manager=bpy.context.window_manager,
                          workspace=win.workspace, evaluated_depsgraph_get=bpy.context.evaluated_depsgraph_get)

    # 1. Orthographic Alt+B clipped Erase at (0, 0, 0): clears inside 2 m, keeps everything beyond 2.2 m.
    before_pts, _ = painted(made)
    inside_erase = before_pts[np.linalg.norm(before_pts, axis=1) < 1.9]
    outside_erase = before_pts[np.linalg.norm(before_pts, axis=1) > 2.2]
    settings.mode = "ERASE"
    harness, _ = _brush_harness(made, region, bpy.context.scene, bpy.context.view_layer)
    harness.pointer = (500.0, 500.0)   # World (0, 0, 0).
    harness._start_stroke(ctx, SimpleNamespace(ctrl=False, shift=False))
    harness._end(ctx)
    after_erase, _ = painted(made)
    erase_left = int((np.linalg.norm(after_erase, axis=1) < 1.9).sum()) if len(after_erase) else 0
    erase_kept = len(outside_erase) > 0 and all((np.linalg.norm(after_erase - p, axis=1) < 1e-4).any()
                                                for p in outside_erase)
    check("clipped_ortho_erase_keeps_outside_points", len(inside_erase) > 0 and erase_left == 0 and erase_kept,
          "%d inside before, %d left, %d outside kept=%s" % (len(inside_erase), erase_left, len(outside_erase), erase_kept))

    # 2. Orthographic Alt+B clipped Smooth at (+6, 0, 0): thins near (+6, 0, 0), leaves (-6, 0, 0) untouched.
    before_smooth, _ = painted(made)
    near_smooth = before_smooth[np.linalg.norm(before_smooth - (6.0, 0.0, 0.0), axis=1) < 1.9]
    far_smooth = before_smooth[np.linalg.norm(before_smooth - (6.0, 0.0, 0.0), axis=1) > 2.2]
    settings.mode = "SMOOTH"
    harness, _ = _brush_harness(made, region, bpy.context.scene, bpy.context.view_layer)
    harness.pointer = (560.0, 500.0)   # World (+6, 0, 0).
    harness._start_stroke(ctx, SimpleNamespace(ctrl=False, shift=False))
    harness._end(ctx)
    after_smooth, _ = painted(made)
    near_after = after_smooth[np.linalg.norm(after_smooth - (6.0, 0.0, 0.0), axis=1) < 1.9]
    smooth_kept = len(far_smooth) > 0 and all((np.linalg.norm(after_smooth - p, axis=1) < 1e-4).any()
                                              for p in far_smooth)
    check("clipped_ortho_smooth_keeps_outside_points", len(near_after) < len(near_smooth) and smooth_kept,
          "inside %d->%d, outside %d kept=%s" % (len(near_smooth), len(near_after), len(far_smooth), smooth_kept))

    # 3. Effective clipping condition: Alt+B box narrowed to x in [-2, 2]; painting at x=+7 hits only in
    # MATERIAL and RENDERED (never SOLID or WIREFRAME).
    view.clip_planes = [(0.0, 0.0, -1.0, 20.0), (0.0, 0.0, 1.0, 20.0),
                        (1.0, 0.0, 0.0, 2.0), (-1.0, 0.0, 0.0, 2.0), (0.0, 0.0, 0.0, 1.0), (0.0, 0.0, 0.0, 1.0)]
    settings.mode = "PAINT"
    placed_by_mode = {}
    for shading in ("SOLID", "WIREFRAME", "MATERIAL", "RENDERED"):
        space.shading.type = shading
        made.data.clear_geometry()
        harness, _ = _brush_harness(made, region, bpy.context.scene, bpy.context.view_layer)
        harness.pointer = (570.0, 500.0)   # World (+7, 0, 0), outside [-2, 2].
        harness._start_stroke(ctx, SimpleNamespace(ctrl=False, shift=False))
        harness._end(ctx)
        placed_by_mode[shading] = len(made.data.vertices)
    space.shading.type = "SOLID"
    check("material_and_rendered_ignore_alt_b_clip_planes",
          placed_by_mode["SOLID"] == 0 and placed_by_mode["WIREFRAME"] == 0
          and placed_by_mode["MATERIAL"] > 0 and placed_by_mode["RENDERED"] > 0, str(placed_by_mode))

    # 4. Review E9 r2 MUST 2: Alt+B boundary overlapping the same brush radius — visible points are erased/smoothed
    # while clipped points on the hidden side survive intact after clearing Alt+B (both Erase and Smooth).
    def seed_points(target, pts):
        mesh = target.data
        mesh.clear_geometry()
        arr = np.asarray(pts, dtype=np.float32)
        mesh.vertices.add(len(arr))
        mesh.vertices.foreach_set("co", arr.ravel())
        for name, kind, vals in ((scatter_nodes.LAYER_ATTRIBUTE, "INT", np.zeros(len(arr), np.int32)),
                                 ("angelo_asset", "INT", np.zeros(len(arr), np.int32)),
                                 ("angelo_scale", "FLOAT", np.ones(len(arr), np.float32)),
                                 ("id", "INT", np.arange(len(arr), dtype=np.int32))):
            attr = mesh.attributes.get(name) or mesh.attributes.new(name, kind, "POINT")
            attr.data.foreach_set("value", vals)
        rot = mesh.attributes.get("angelo_rotation") or mesh.attributes.new("angelo_rotation", "QUATERNION", "POINT")
        rot.data.foreach_set("value", np.tile((1.0, 0.0, 0.0, 0.0), len(arr)).astype(np.float32))
        mesh.update()
        bpy.context.view_layer.update()

    # Clip keeps x > 0 (plane (1, 0, 0, 0)), hiding x <= 0. Dab at x = +0.5 with 20 px = 2.0 m radius covers
    # both visible points (+0.4, +0.55) and clipped points (-0.4, -0.55) inside the same 2.0 m radius.
    view.clip_planes = [(1.0, 0.0, 0.0, 0.0), (-1.0, 0.0, 0.0, 12.0),
                        (0.0, 0.0, -1.0, 20.0), (0.0, 0.0, 1.0, 20.0), (0.0, 0.0, 0.0, 1.0), (0.0, 0.0, 0.0, 1.0)]
    view.use_clip_planes = True
    space.shading.type = "SOLID"
    settings.radius, settings.strength, settings.hardness, settings.relax = 20, 1.0, 1.0, 3.0
    boundary_pts = [(0.4, 0.0, 0.0), (0.55, 0.0, 0.0), (-0.4, 0.0, 0.0), (-0.55, 0.0, 0.0)]

    seed_points(made, boundary_pts)
    settings.mode = "ERASE"
    harness, _ = _brush_harness(made, region, bpy.context.scene, bpy.context.view_layer)
    harness.pointer = (505.0, 500.0)   # World (+0.5, 0, 0), just inside x > 0 clip boundary.
    harness._start_stroke(ctx, SimpleNamespace(ctrl=False, shift=False))
    harness._end(ctx)
    view.use_clip_planes = False   # Clear Alt+B and inspect surviving points.
    after_clip_erase, _ = painted(made)
    erase_vis_gone = not any(p[0] > 0.0 for p in after_clip_erase)
    erase_clip_kept = len(after_clip_erase) == 2 and all(
        any(np.linalg.norm(after_clip_erase - q, axis=1) < 1e-4) for q in boundary_pts[2:])
    check("alt_b_boundary_erase_preserves_clipped_points", erase_vis_gone and erase_clip_kept,
          "remaining=%s" % np.round(after_clip_erase, 3).tolist())

    view.use_clip_planes = True
    seed_points(made, boundary_pts)
    settings.mode, settings.relax = "SMOOTH", 1.5   # reach ~0.50 m: pairs (0.15 m) crowded, gap across clip (0.80 m) clear.
    harness, _ = _brush_harness(made, region, bpy.context.scene, bpy.context.view_layer)
    harness.pointer = (505.0, 500.0)
    harness._start_stroke(ctx, SimpleNamespace(ctrl=False, shift=False))
    harness._end(ctx)
    view.use_clip_planes = False
    after_clip_smooth, _ = painted(made)
    smooth_vis_left = [p for p in after_clip_smooth if p[0] > 0.0]
    smooth_clip_kept = all(any(np.linalg.norm(after_clip_smooth - q, axis=1) < 1e-4) for q in boundary_pts[2:])
    check("alt_b_boundary_smooth_preserves_clipped_points", len(smooth_vis_left) == 1 and smooth_clip_kept,
          "remaining=%s" % np.round(after_clip_smooth, 3).tolist())

    # 5. Review E9 r2 MUST 1: 960 px wide, 50 mm perspective viewport (sensor 72 mm -> tan=0.72), Clip Start 1 m,
    # flat ground 1.1 m away, cursor at x=80, 400 px brush. Ground hit is (-0.66, 0, 0), brush world radius at
    # viewport depth is 0.66 m. A point 0.72 m away on the ground (+0.06, 0, 0) projects ~436 px from cursor
    # (outside the 400 px circle) and MUST survive; an inside point (-0.50, 0, 0) is erased. Also test a closer-depth
    # point (< 0.66 m in 3D) projecting outside the 400 px circle around viewport centre.
    W, H = 960, 540
    fx = 1.0 / 0.72
    fy = fx * (W / H)
    near_z, far_z = 1.0, 1000.0
    proj = np.array([
        [fx, 0.0, 0.0, 0.0],
        [0.0, fy, 0.0, 0.0],
        [0.0, 0.0, -(far_z + near_z) / (far_z - near_z), -2.0 * far_z * near_z / (far_z - near_z)],
        [0.0, 0.0, -1.0, 0.0],
    ], dtype=np.float64)
    vmat = np.eye(4, dtype=np.float64)
    vmat[2, 3] = -1.1
    pmat = proj @ vmat
    persp_region = SimpleNamespace(type="WINDOW", x=0, y=0, width=W, height=H, as_pointer=lambda: 902, session_uid=902)
    persp_view = SimpleNamespace(perspective_matrix=pmat, use_clip_planes=False, clip_planes=[(0, 0, 0, 0)] * 6)
    persp_ctx = SimpleNamespace(scene=bpy.context.scene, view_layer=bpy.context.view_layer, area=area,
                                region=persp_region, space_data=space, region_data=persp_view,
                                window_manager=bpy.context.window_manager, workspace=win.workspace,
                                evaluated_depsgraph_get=bpy.context.evaluated_depsgraph_get)
    inside_pt = (-0.50, 0.0, 0.0)
    outside_pt = (0.06, 0.0, 0.0)   # 0.72 m from (-0.66, 0, 0); projects ~436.36 px from x=80.
    seed_points(made, [inside_pt, outside_pt])
    settings.mode, settings.radius, settings.strength, settings.hardness = "ERASE", 400, 1.0, 1.0
    harness, _ = _brush_harness(made, persp_region, bpy.context.scene, bpy.context.view_layer)
    harness.pointer = (80.0, 270.0)
    harness._start_stroke(persp_ctx, SimpleNamespace(ctrl=False, shift=False))
    harness._end(persp_ctx)
    after_persp, _ = painted(made)
    persp_ok = len(after_persp) == 1 and np.linalg.norm(after_persp[0] - outside_pt) < 1e-4
    check("perspective_off_axis_erase_spares_outside_point", persp_ok,
          "remaining=%s" % np.round(after_persp, 3).tolist())

    # Closer-depth point within the 3D brush sphere (< 0.66 m from (0,0,0)) yet projecting > 400 px from (480, 270).
    near_z2 = 0.5
    proj2 = proj.copy()
    proj2[2, 2] = -(far_z + near_z2) / (far_z - near_z2)
    proj2[2, 3] = -2.0 * far_z * near_z2 / (far_z - near_z2)
    persp_view.perspective_matrix = proj2 @ vmat
    closer_outside = (0.55, 0.0, 0.30)   # 3D dist 0.626 m < 0.66 m; eye_z=-0.8 m -> projects ~458 px from centre!
    seed_points(made, [(0.0, 0.0, 0.0), closer_outside])
    harness, _ = _brush_harness(made, persp_region, bpy.context.scene, bpy.context.view_layer)
    harness.pointer = (480.0, 270.0)
    harness._start_stroke(persp_ctx, SimpleNamespace(ctrl=False, shift=False))
    harness._end(persp_ctx)
    after_closer, _ = painted(made)
    closer_ok = len(after_closer) == 1 and np.linalg.norm(after_closer[0] - closer_outside) < 1e-4
    check("perspective_screen_circle_spares_closer_outside_point", closer_ok,
          "remaining=%s" % np.round(after_closer, 3).tolist())

    # 6. Review E9 follow-up SHOULD 1: creating an Alt+B clip box clears unused depth plane slots 4..5
    # so stale Quad View Clip Contents planes cannot survive into Workbench alongside Alt+B's 4 planes.
    real_region = next(r for r in area.regions if r.type == "WINDOW")
    real_rv3d = space.region_3d
    space.shading.type = "SOLID"
    real_rv3d.use_clip_planes = False
    stale = [(1.0, 0.0, 0.0, 1.0), (-1.0, 0.0, 0.0, 1.0), (0.0, 1.0, 0.0, 1.0), (0.0, -1.0, 0.0, 1.0),
             (0.0, 0.0, 1.0, 2.5), (0.0, 0.0, -1.0, 2.5)]
    real_rv3d.clip_planes = stale
    with bpy.context.temp_override(window=win, area=area, region=real_region):
        res = bpy.ops.view3d.clip_border("EXEC_DEFAULT", xmin=10, xmax=110, ymin=10, ymax=110)
    tail_planes = np.array(real_rv3d.clip_planes, dtype=np.float64)[4:6]
    real_rv3d.use_clip_planes = False
    check("alt_b_clears_stale_quad_view_depth_planes",
          res == {"FINISHED"} and np.allclose(tail_planes, 0.0),
          "res=%s tail=%s" % (res, tail_planes.tolist()))


def scene_and_view_layer_switch():
    """Review r3 MUST 2: switching scenes or view layers in the same workspace (area & region retained) ends
    the brush and never writes points from the new terrain into the old system."""
    from types import SimpleNamespace
    from angelo_agent import scatter_paint_ui

    bpy.ops.wm.read_factory_settings(use_empty=True)
    win = bpy.context.window_manager.windows[0]
    area = next(a for a in win.screen.areas if a.type == "VIEW_3D")
    region = next(r for r in area.regions if r.type == "WINDOW")
    space = area.spaces.active
    scene_a, vl_a = win.scene, win.view_layer

    bpy.ops.mesh.primitive_plane_add(size=20.0, location=(0.0, 0.0, 0.0))
    ground_a = bpy.context.active_object
    bpy.ops.mesh.primitive_ico_sphere_add(radius=0.2, location=(0.0, 0.0, -40.0))
    tuft = bpy.context.active_object
    sub = bpy.data.collections.new("ScatterOnly")
    scene_a.collection.children.link(sub)
    made, _radii = scatter_system.create(bpy.context, ground_a, scatter_spec.check_layers([
        {"name": "Tufts", "assets": [{"object": tuft.name}], "density": 4.0, "seed": 1}]), [[tuft]], name="OldSystem")
    scatter_system.set_inputs(made, {"Density Scale": 0.0})
    for col in list(made.users_collection):
        col.objects.unlink(made)
    sub.objects.link(made)
    bpy.context.view_layer.update()
    before = len(made.data.vertices)

    # Create Scene B with its own terrain at z=5 and switch win.scene (Blender retains area & region pointers).
    scene_b = bpy.data.scenes.new("SceneB")
    mesh_b = bpy.data.meshes.new("TerrainB")
    mesh_b.from_pydata([(-10, -10, 5), (10, -10, 5), (10, 10, 5), (-10, 10, 5)], [], [(0, 1, 2, 3)])
    ground_b = bpy.data.objects.new("TerrainB", mesh_b)
    scene_b.collection.objects.link(ground_b)

    ortho = SimpleNamespace(perspective_matrix=_ortho_matrix(20.0, 20.0, 100.0, -100.0),
                            use_clip_planes=False, clip_planes=[(0, 0, 0, 0)] * 6)
    settings = bpy.context.window_manager.angelo_scatter_brush
    settings.mode, settings.radius, settings.strength = "PAINT", 40, 1.0

    # 1. Open brush on Scene A, switch window to Scene B (same area/region), send PRESS -> ends, 0 writes.
    harness, _ = _brush_harness(made, region, scene_a, vl_a)
    win.scene = scene_b
    bpy.context.view_layer.update()
    ctx_b = SimpleNamespace(scene=win.scene, view_layer=win.view_layer, area=area, region=region,
                            space_data=space, region_data=ortho, window_manager=bpy.context.window_manager,
                            workspace=win.workspace, evaluated_depsgraph_get=bpy.context.evaluated_depsgraph_get)
    press = SimpleNamespace(type="LEFTMOUSE", value="PRESS", mouse_x=region.x + region.width // 2,
                            mouse_y=region.y + region.height // 2, mouse_region_x=region.width // 2,
                            mouse_region_y=region.height // 2, ctrl=False, shift=False, alt=False, oskey=False)
    res_scene = harness.modal(ctx_b, press)
    started_scene = harness._start_stroke(ctx_b, press)
    try:
        exec_scene = bpy.ops.angelo.scatter_paint("EXEC_DEFAULT", system=made.name, path="[[0, 0, 20]]",
                                                  radius=2.0, strength=1.0) == {"CANCELLED"}
    except RuntimeError:
        exec_scene = True
    scene_ok = ("CANCELLED" in res_scene and not started_scene and exec_scene
                and scatter_paint_ui.painting[0] == 0 and len(made.data.vertices) == before)
    check("scene_switch_ends_brush_and_never_writes_old_system", scene_ok,
          "modal=%s start=%s exec_refused=%s verts=%d->%d" % (
              res_scene, started_scene, exec_scene, before, len(made.data.vertices)))

    # 2. Switch back to Scene A, add a second view layer excluding ``ScatterOnly``, switch to it -> ends, 0 writes.
    win.scene = scene_a
    vl_b = scene_a.view_layers.new("ExcludedLayer")
    vl_b.layer_collection.children["ScatterOnly"].exclude = True
    harness2, _ = _brush_harness(made, region, scene_a, vl_a)
    win.view_layer = vl_b
    bpy.context.view_layer.update()
    ctx_vl = SimpleNamespace(scene=win.scene, view_layer=win.view_layer, area=area, region=region,
                             space_data=space, region_data=ortho, window_manager=bpy.context.window_manager,
                             workspace=win.workspace, evaluated_depsgraph_get=bpy.context.evaluated_depsgraph_get)
    res_vl = harness2.modal(ctx_vl, press)
    started_vl = harness2._start_stroke(ctx_vl, press)
    vl_ok = ("CANCELLED" in res_vl and not started_vl
             and scatter_paint_ui.painting[0] == 0 and len(made.data.vertices) == before)
    check("view_layer_switch_ends_brush_and_never_writes_old_system", vl_ok,
          "modal=%s start=%s verts=%d->%d" % (res_vl, started_vl, before, len(made.data.vertices)))
    win.view_layer = vl_a
    bpy.data.scenes.remove(scene_b)


def timings():
    """A dab and a stroke's start beside 100,000 painted points, and the system's evaluation then. The system's
    surface is a small bed far away (its procedural layer places a handful), and the strokes paint a 200 m field
    (the brush paints any mesh), so the numbers are the brush's and the painted points'."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.mesh.primitive_plane_add(size=200.0)
    bpy.ops.mesh.primitive_plane_add(size=0.5, location=(0.0, 0.0, -100.0))
    bed = bpy.context.active_object
    bpy.ops.mesh.primitive_cube_add(size=0.2, location=(0, 0, -20))
    leaf = bpy.context.active_object
    made, _radii = scatter_system.create(bpy.context, bed, scatter_spec.check_layers([
        {"name": "Leaves", "assets": [{"object": leaf.name}], "density": 30.0, "seed": 1, "spacing": 0.5}],
        ), [[leaf]])
    rng = np.random.default_rng(1)
    target = 100_000
    strokes, started = [], time.perf_counter()
    while len(made.data.vertices) < target and len(strokes) < 40:   # Strokes across the field.
        y = rng.uniform(-95, 95)
        start = time.perf_counter()
        receipt = paint(made, [[-95.0, y, 5.0], [95.0, y, 5.0]], radius=4.0, strength=1.0,
                        seed=int(rng.integers(1 << 30)))
        strokes.append((round((time.perf_counter() - start) * 1e3), receipt and receipt["dabs"],
                        receipt and receipt["placed"]))
    fill_s = time.perf_counter() - started
    begin = []
    for _ in range(5):
        start = time.perf_counter()
        stroke = scatter_paint.Stroke(made, 0, 1)
        begin.append((time.perf_counter() - start) * 1e3)
        stroke.end()
    depsgraph = bpy.context.evaluated_depsgraph_get()
    dab, offered = [], []
    with scatter_paint.Stroke(made, 0, 2) as stroke:
        brush = scatter_paint.Brush(strength=1.0)
        for _ in range(20):
            count = max(stroke.samples(4.0, rng), 1)
            offsets, distance = scatter_paint.disc(count, rng)
            origins = np.c_[offsets * 4.0 + (rng.uniform(-90, 90), rng.uniform(-90, 90)), np.full(count, 5.0)]
            start = time.perf_counter()
            stroke.paint(bpy.context.scene, depsgraph, origins, np.tile((0.0, 0.0, -1.0), (count, 1)),
                         scatter_paint.falloff(distance, 0.5), brush)
            dab.append((time.perf_counter() - start) * 1e3)
            offered.append(count)
    made.update_tag()
    start = time.perf_counter()
    got = facts(made)
    evaluate = (time.perf_counter() - start) * 1e3
    REPORT["facts"]["timings"] = {"points": len(made.data.vertices), "fill_s": round(fill_s, 1),
                                  "strokes_ms_dabs_placed": strokes, "begin_ms": [round(v, 2) for v in begin],
                                  "dab_ms": [round(v, 2) for v in dab], "dab_samples": offered,
                                  "evaluate_ms": round(evaluate, 1), "instances": got["instances"]}
    check("reaches_100k_painted_points", len(made.data.vertices) >= target and got["instances"] >= target,
          "%d points, %d instances" % (len(made.data.vertices), got["instances"]))


def main():
    try:
        if not hasattr(bpy.types, "ANGELO_OT_scatter_paint"):
            from angelo_agent import scatter_paint_ui, scatter_ui
            scatter_ui.register()   # The add-on is not enabled in a factory-startup background run.
            scatter_paint_ui.register()
        REPORT["phase"] = "placement"
        ground, boulder, (fern, shrub, stone) = hillside()
        made, radii = placement(ground, boulder, fern, shrub, stone)
        REPORT["phase"] = "limits"
        limits_and_strength(made, radii)
        REPORT["phase"] = "erase"
        erase_and_smooth(made, radii)
        REPORT["phase"] = "reload"
        save_and_reload(made.name)
        REPORT["phase"] = "clipping"
        clipping()
        REPORT["phase"] = "scene_switch"
        scene_and_view_layer_switch()
        REPORT["phase"] = "safety"
        safety(plinth())
        REPORT["phase"] = "plinth"
        refusals(plinth())
        REPORT["phase"] = "timings"
        timings()
        REPORT["phase"] = "complete"
        REPORT["failed_checks"] = [name for name, passed in REPORT["checks"].items() if not passed]
        REPORT["success"] = bool(REPORT["checks"]) and not REPORT["failed_checks"]
    except Exception:
        REPORT["error"] = traceback.format_exc()
    write_report()
    print("ANGELO_SCATTER_PAINT", "PASS" if REPORT["success"] else "FAIL")
    sys.exit(0 if REPORT["success"] else 1)


main()
