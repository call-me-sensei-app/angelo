# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What Scatter measures, in the background (doc/angelo/scatter.rst, "Layers and rules", "The system").

The steepest slope: a flat-shaded cube's sides pass a 89-91 degree rule at their corners and count as 90; a face with
a corner pointing down counts as any slope (180). The area: a plane whose nodes make 20,001 copies of itself counts
all of them, and a new scatter at 100 a square metre on it is refused before anything is made. A curve's size: a
Catmull-Rom curve that bows beyond its points is measured by where Blender draws it (its evaluated mesh). Culling: an
instance beyond the camera's clip end is culled and kept once the clip end reaches it; a camera switched to
panoramic keeps everything and back to perspective or orthographic culls again; an asset with a render-only
modifier keeps every instance in a render (read from the render's own depsgraph) while the viewport culls.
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

from angelo_agent import scatter_bounds, scatter_spec, scatter_system, scatter_ui  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-scatter-measure"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = {"phase": "start", "success": False, "checks": {}, "details": {}, "facts": {}}


def check(name, passed, detail=""):
    REPORT["checks"][name] = bool(passed)
    REPORT["details"][name] = detail


def fresh():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def node_tree(name):
    tree = bpy.data.node_groups.new(name, "GeometryNodeTree")
    tree.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    tree.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    return tree, tree.nodes.new("NodeGroupInput"), tree.nodes.new("NodeGroupOutput")


def slopes():
    fresh()
    bpy.ops.mesh.primitive_cube_add(size=2.0)
    cube = bpy.context.active_object
    cube.data.shade_flat()
    bpy.context.view_layer.update()
    slope = scatter_system.steepest_slope(cube, rule={"min": 89.0, "max": 91.0, "soft": 0.0})
    check("flat_sides_pass_a_steep_rule_at_their_corners", abs(slope - 90.0) < 0.5, "%.2f" % slope)
    bpy.ops.mesh.primitive_plane_add(size=2.0, location=(0, 0, 5))
    over = bpy.context.active_object
    down = (math.sin(math.radians(120)), 0.0, math.cos(math.radians(120)))
    across = (-math.sin(math.radians(120)), 0.0, math.cos(math.radians(120)))
    over.data.normals_split_custom_set([down, across, down, across])
    bpy.context.view_layer.update()
    slope = scatter_system.steepest_slope(over)
    check("a_face_with_a_corner_pointing_down_is_any_slope", slope == 180.0, "%.2f" % slope)
    bpy.ops.mesh.primitive_plane_add(size=2.0, location=(0, 0, 10))
    mirrored = bpy.context.active_object
    mirrored.scale = (-1.0, 1.0, 1.0)   # Its winding reversed: Blender's normals point down.
    bpy.context.view_layer.update()
    slope = scatter_system.steepest_slope(mirrored)
    check("a_mirrored_surface_counts_its_flipped_normals", slope == 180.0, "%.2f" % slope)
    # Custom normals do not follow the winding a mirror reverses: such a surface is not measured (any slope), never
    # judged as flipped (corners tilted 30 degrees read as 150, so a 0-45 rule saw no face and allowed no lean).
    bpy.ops.mesh.primitive_plane_add(size=2.0, location=(0, 0, 15))
    tilted = bpy.context.active_object
    tilt = (0.0, math.sin(math.radians(30)), math.cos(math.radians(30)))
    tilted.data.normals_split_custom_set([tilt] * 4)
    tilted.scale = (-1.0, 1.0, 1.0)
    bpy.context.view_layer.update()
    slope = scatter_system.steepest_slope(tilted, rule={"min": 0.0, "max": 45.0, "soft": 0.0})
    check("a_mirrored_surface_with_custom_normals_allows_any_lean", slope == 180.0, "%.2f" % slope)


def copies_plane():
    bpy.ops.mesh.primitive_plane_add(size=1.0)
    plane = bpy.context.active_object
    tree, given, out = node_tree("Copies")
    line = tree.nodes.new("GeometryNodeMeshLine")
    line.inputs["Count"].default_value = 20001
    line.inputs["Offset"].default_value = (2.0, 0.0, 0.0)
    copies = tree.nodes.new("GeometryNodeInstanceOnPoints")
    tree.links.new(line.outputs[0], copies.inputs["Points"])
    tree.links.new(given.outputs[0], copies.inputs["Instance"])
    tree.links.new(copies.outputs[0], out.inputs[0])
    plane.modifiers.new("Copies", "NODES").node_group = tree
    bpy.context.view_layer.update()
    return plane


def area():
    fresh()
    plane = copies_plane()
    measured = scatter_bounds.surface_area(plane)
    check("an_instanced_surface_counts_every_copy", abs(measured - 20001.0) < 1.0, "%.1f" % measured)
    bpy.ops.mesh.primitive_cone_add(radius1=0.1, depth=0.3, location=(0, 0, -20))
    cone = bpy.context.active_object
    before = len(bpy.data.objects)
    try:
        scatter_ui.apply(bpy.context, plane, scatter_spec.check_layers(
            [{"name": "Dense", "assets": [{"object": cone.name}], "density": 100.0}]))
        check("a_scatter_over_the_cap_on_copies_is_refused", False, "made")
    except scatter_spec.ScatterError as error:
        check("a_scatter_over_the_cap_on_copies_is_refused", len(bpy.data.objects) == before, str(error))


def empty_area():
    """A surface whose nodes instance an Empty that instances a collection holding a 20 m plane: its area counts."""
    fresh()
    kit = bpy.data.collections.new("Kit")
    bpy.context.scene.collection.children.link(kit)
    bpy.ops.mesh.primitive_plane_add(size=20.0, location=(0, 0, -60))
    big = bpy.context.active_object
    for collection in big.users_collection:
        collection.objects.unlink(big)
    kit.objects.link(big)
    holder = bpy.data.objects.new("Holder", None)
    holder.instance_type, holder.instance_collection = "COLLECTION", kit
    bpy.context.scene.collection.objects.link(holder)
    bpy.ops.mesh.primitive_plane_add(size=1.0)
    surface = bpy.context.active_object
    tree, given, out = node_tree("Holds")
    info = tree.nodes.new("GeometryNodeObjectInfo")
    info.inputs["Object"].default_value, info.inputs["As Instance"].default_value = holder, True
    join = tree.nodes.new("GeometryNodeJoinGeometry")
    tree.links.new(given.outputs[0], join.inputs[0])
    tree.links.new(info.outputs["Geometry"], join.inputs[0])
    tree.links.new(join.outputs[0], out.inputs[0])
    surface.modifiers.new("Holds", "NODES").node_group = tree
    bpy.context.view_layer.update()
    measured = scatter_bounds.surface_area(surface)
    check("an_empty_instancing_a_collection_counts_its_area", measured >= 401.0 - 1e-3, "%.1f" % measured)


def nodes_asset():
    """An asset with an ordinary Geometry Nodes modifier scatters (its inputs are read by identifier)."""
    fresh()
    bpy.ops.mesh.primitive_grid_add(size=4.0)
    ground = bpy.context.active_object
    bpy.ops.mesh.primitive_cube_add(size=0.2, location=(0, 0, -20))
    cube = bpy.context.active_object
    tree, given, out = node_tree("Pass")
    tree.links.new(given.outputs[0], out.inputs[0])
    cube.modifiers.new("Pass", "NODES").node_group = tree
    bpy.context.view_layer.objects.active = ground
    try:
        receipt = scatter_ui.apply(bpy.context, ground, scatter_spec.check_layers(
            [{"name": "Nodes", "assets": [{"object": cube.name}], "density": 2.0}]))
        check("an_asset_with_geometry_nodes_scatters", bool(receipt.get("object")))
    except Exception as error:   # noqa: BLE001  The crash this guards against.
        check("an_asset_with_geometry_nodes_scatters", False, repr(error))


def curve_bounds():
    """A Catmull-Rom curve through (0,0) (1,0) (1,1) (0,1) bows past x = 1 between its middle points."""
    fresh()
    curves = bpy.data.hair_curves.new("Bow")
    curves.add_curves([4])
    for point, co in zip(curves.points, ((0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0))):
        point.position = co
    bow = bpy.data.objects.new("Bow", curves)
    bpy.context.scene.collection.objects.link(bow)
    # Where Blender draws it: the curve's own evaluated mesh, read through Curve to Mesh.
    host = bpy.data.objects.new("Drawn", bpy.data.meshes.new("Drawn"))
    bpy.context.scene.collection.objects.link(host)
    tree, _given, out = node_tree("Drawn")
    info = tree.nodes.new("GeometryNodeObjectInfo")
    info.inputs["Object"].default_value = bow
    to_mesh = tree.nodes.new("GeometryNodeCurveToMesh")
    tree.links.new(info.outputs["Geometry"], to_mesh.inputs["Curve"])
    tree.links.new(to_mesh.outputs[0], out.inputs[0])
    host.modifiers.new("Drawn", "NODES").node_group = tree
    bpy.context.view_layer.update()
    drawn = host.evaluated_get(bpy.context.evaluated_depsgraph_get()).to_mesh()
    points = np.array([v.co[:] for v in drawn.vertices])
    host.evaluated_get(bpy.context.evaluated_depsgraph_get()).to_mesh_clear()
    box = np.array(scatter_bounds.corners(bow))
    inside = len(points) and (points >= box.min(axis=0) - 1e-5).all() and (points <= box.max(axis=0) + 1e-5).all()
    # Its radius bows the same way: 0.01, 1.01, 1.01, 0.01 reaches (-0.01 + 9.09 + 9.09 - 0.01) / 16 = 1.135 midway.
    straight = bpy.data.hair_curves.new("Strand")
    straight.add_curves([4])
    for index, (point, r) in enumerate(zip(straight.points, (0.01, 1.01, 1.01, 0.01))):
        point.position, point.radius = (index, 0, 0), r
    strand = bpy.data.objects.new("Strand", straight)
    bpy.context.scene.collection.objects.link(strand)
    bpy.context.view_layer.update()
    reach = np.array(scatter_bounds.corners(strand))
    check("a_curve_radius_is_measured_where_it_bows", reach[:, 1].max() >= 1.135 - 1e-6, str(reach.max(axis=0)))
    # A Bezier segment's radius goes from end to end, its handles carry none: x controls 1, 1, 0, 0 with radii 0.01
    # and 1.01 reach x + radius = 1.10375 at a quarter of the way.
    taper = bpy.data.hair_curves.new("Taper")
    taper.add_curves([2])
    taper.set_types(type="BEZIER")
    for point, (x, r) in zip(taper.points, ((1.0, 0.01), (0.0, 1.01))):
        point.position, point.radius = (x, 0, 0), r
    for side in ("handle_left", "handle_right"):   # Free handles, placed by hand below.
        if side not in taper.attributes:
            taper.attributes.new(side, "FLOAT_VECTOR", "POINT")
    taper.attributes["handle_right"].data[0].vector = (1.0, 0.0, 0.0)
    taper.attributes["handle_left"].data[1].vector = (0.0, 0.0, 0.0)
    taper.attributes["handle_left"].data[0].vector = (1.0, 0.0, 0.0)
    taper.attributes["handle_right"].data[1].vector = (0.0, 0.0, 0.0)
    tapered = bpy.data.objects.new("Taper", taper)
    bpy.context.scene.collection.objects.link(tapered)
    bpy.context.view_layer.update()
    lo, hi = scatter_bounds._drawn(taper)   # The helper itself: the object's native bounds would cover it anyway.
    check("a_tapered_bezier_is_measured_with_its_widest_radius", hi[0] >= 1.10375 - 1e-6, "%s..%s" % (lo, hi))
    check("a_curve_is_measured_where_it_is_drawn", inside and points[:, 0].max() > 1.05,
          "drawn x up to %.3f, box %s..%s" % (points[:, 0].max() if len(points) else 0, box.min(axis=0),
                                             box.max(axis=0)))


class RenderProbe(bpy.types.RenderEngine):
    """A render engine for this suite only: counts the system's instances in the depsgraph a render evaluates."""
    bl_idname = "ANGELO_TEST_SCATTER_MEASURE"
    bl_label = "Scatter Measure Probe"
    target, count = None, None

    def render(self, depsgraph):
        RenderProbe.count = sum(1 for inst in depsgraph.object_instances
                                if inst.is_instance and inst.parent and inst.parent.original.name == RenderProbe.target)
        render = depsgraph.scene.render
        result = self.begin_result(0, 0, max(1, render.resolution_x * render.resolution_percentage // 100),
                                   max(1, render.resolution_y * render.resolution_percentage // 100))
        self.end_result(result)


def rendered(system):
    sc = bpy.context.scene
    keep = sc.render.engine, sc.render.resolution_percentage
    RenderProbe.target, RenderProbe.count = system.name, None
    sc.render.engine, sc.render.resolution_percentage = RenderProbe.bl_idname, 1
    try:
        bpy.ops.render.render()
    finally:
        sc.render.engine, sc.render.resolution_percentage = keep
    return RenderProbe.count


def viewport_count(system):
    return scatter_system.facts(system, bpy.context.evaluated_depsgraph_get())["instances"]


def culling():
    fresh()
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=10, y_subdivisions=10, size=6.0, location=(0, 0, -30))
    ground = bpy.context.active_object
    bpy.ops.mesh.primitive_cube_add(size=0.2, location=(0, 0, 40))
    stone = bpy.context.active_object
    camera = bpy.data.objects.new("Camera", bpy.data.cameras.new("Camera"))   # At the origin, looking down.
    bpy.context.scene.collection.objects.link(camera)
    bpy.context.scene.camera = camera
    system, _radii = scatter_system.create(bpy.context, ground, scatter_spec.check_layers(
        [{"name": "Stones", "assets": [{"object": stone.name}], "density": 2.0}]), [[stone]])
    full = viewport_count(system)
    camera.data.clip_end = 10.0
    scatter_system.set_culling(system, bpy.context.scene, camera, viewport=True, render=True, distance=0.0)
    beyond = viewport_count(system)
    camera.data.clip_end = 100.0
    bpy.context.view_layer.update()
    within = viewport_count(system)
    check("instances_beyond_the_clip_end_are_culled", full > 10 and beyond == 0 and within > 0,
          "%d placed, %d kept at clip end 10, %d at 100" % (full, beyond, within))
    # The clip end is the camera's own: clip 0.01 to 1000 keeps an instance at 999.5 m.
    ground.location.z = -999.5
    camera.data.clip_start, camera.data.clip_end = 0.01, 1000.0
    bpy.context.view_layer.update()
    deep = viewport_count(system)
    check("the_clip_end_is_the_cameras_own_distance", deep > 0, "%d kept at 999.5 m" % deep)
    ground.location.z = -30.0
    camera.data.clip_start, camera.data.clip_end = 0.1, 100.0
    bpy.context.view_layer.update()
    # Scaled to nothing along an axis (a typed 0, a keyed scale crossing zero): it evaluates, places nothing, and
    # places again once scaled back (Distribute Points on Faces gives triangles of non-finite area no points).
    system.scale = (0.0, 1.0, 1.0)
    bpy.context.view_layer.update()
    flat = viewport_count(system)
    system.scale = (1.0, 1.0, 1.0)
    bpy.context.view_layer.update()
    check("a_system_scaled_flat_evaluates_and_places_nothing", flat == 0 and viewport_count(system) == within,
          "%d flat, %d back" % (flat, viewport_count(system)))
    # Looking away: the viewport culls everything, by the camera's kind read live. Panoramic sees all around.
    camera.rotation_euler = (math.radians(180), 0.0, 0.0)
    kinds = {}
    for kind in ("PERSP", "PANO", "ORTHO", "PERSP"):
        camera.data.type = kind
        bpy.context.view_layer.update()
        kinds.setdefault(kind, []).append(viewport_count(system))
    check("switching_the_camera_kind_culls_by_the_new_kind",
          kinds["PANO"] == [full] and kinds["PERSP"] == [0, 0] and kinds["ORTHO"] == [0], str(kinds))
    camera.data.type = "PERSP"
    bpy.context.view_layer.update()
    # Only an asset whose evaluation cannot depend on the mode is culled in renders: a plain mesh is; one with any
    # active modifier (even Blender's default Subdivision, which can overshoot on a limit surface), a modifier off
    # in both modes aside, is not; nor a collection instance of such an object (the rule follows what it instances).
    plain = scatter_system.render_open([[stone]])
    smooth = stone.modifiers.new("Smooth", "SUBSURF")
    subdivided = scatter_system.render_open([[stone]])
    smooth.show_viewport = smooth.show_render = False
    switched_off = scatter_system.render_open([[stone]])
    smooth.show_viewport = smooth.show_render = True
    holder = bpy.data.collections.new("Held")
    holder.objects.link(stone)
    instancer = bpy.data.objects.new("Instancer", None)
    instancer.instance_type, instancer.instance_collection = "COLLECTION", holder
    bpy.context.scene.collection.objects.link(instancer)
    through = scatter_system.render_open([[instancer]])
    stone.modifiers.remove(smooth)
    plain_through = scatter_system.render_open([[instancer]])
    holder.objects.unlink(stone)
    bpy.data.objects.remove(instancer)
    check("only_assets_that_cannot_differ_are_culled_in_renders",
          plain == [False] and subdivided == [True] and switched_off == [False] and through == [True]
          and plain_through == [False],
          "plain %s, subdivided %s, off in both %s, instanced %s/%s" % (plain, subdivided, switched_off, through,
                                                                       plain_through))
    # A render-only modifier on the asset keeps all of it in renders.
    plain = rendered(system)
    array = stone.modifiers.new("Row", "ARRAY")
    array.show_viewport = False
    bpy.data.objects.remove(system)   # Made again: whether renders cull is decided when the group is built.
    system, _radii = scatter_system.create(bpy.context, ground, scatter_spec.check_layers(
        [{"name": "Stones", "assets": [{"object": stone.name}], "density": 2.0}]), [[stone]])
    scatter_system.set_culling(system, bpy.context.scene, camera, viewport=True, render=True, distance=0.0)
    kept = rendered(system)
    check("an_asset_with_a_render_only_modifier_is_not_culled_in_renders",
          plain == 0 and viewport_count(system) == 0 and kept == full,
          "render kept %s without the modifier, %s of %d with it" % (plain, kept, full))


def sheared_depth():
    """An orthographic camera turned 45 degrees under a parent scaled unevenly sees along a sheared frame. Culling
    must keep every instance any part of which is in front of the far clip as Blender draws it (the camera's
    normalized matrix), judged here from the instances placed with culling off: none of those may be lost."""
    fresh()
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=40, y_subdivisions=40, size=40.0)
    ground = bpy.context.active_object
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0, 0, 60))
    post = bpy.context.active_object
    post.scale = (0.05, 0.05, 1.0)   # A thin upright post, 1 m tall from its centre (scale applied, origin kept).
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    rig = bpy.data.objects.new("Rig", None)
    rig.scale = (4.0, 1.0, 1.0)
    camera = bpy.data.objects.new("Camera", bpy.data.cameras.new("Camera"))
    camera.data.type, camera.data.ortho_scale = "ORTHO", 1000.0
    camera.data.clip_start, camera.data.clip_end = 0.1, 20.0
    camera.rotation_euler = (0.0, math.radians(45.0), 0.0)
    camera.parent = rig
    for obj in (rig, camera):
        bpy.context.scene.collection.objects.link(obj)
    bpy.context.scene.camera = camera
    system, _radii = scatter_system.create(bpy.context, ground, scatter_spec.check_layers(
        [{"name": "Posts", "assets": [{"object": post.name}], "density": 4.0}]), [[post]])
    bpy.context.view_layer.update()
    corners = np.array([(x, y, z, 1.0) for x in (-0.025, 0.025) for y in (-0.025, 0.025) for z in (-0.5, 0.5)])
    # Blender draws through the camera's normalized matrix: unit columns, the parent's shear kept.
    frame = np.array(camera.matrix_world)
    frame[:3, :3] /= np.linalg.norm(frame[:3, :3], axis=0)
    view = np.linalg.inv(frame)
    rig_heights = []
    lost = []
    for height in np.linspace(-22.0, -8.0, 15):   # The ground moved through the far clip.
        ground.location.z = height
        scatter_system.set_culling(system, bpy.context.scene, None, viewport=True, render=True, distance=0.0)
        bpy.context.view_layer.update()
        depsgraph = bpy.context.evaluated_depsgraph_get()
        placed = [np.array(inst.matrix_world) for inst in depsgraph.object_instances
                  if inst.is_instance and inst.parent and inst.parent.original == system]
        # Each instance by where it stands: culling removes points, never moves them.
        visible = np.array([m[:3, 3] for m in placed if ((view @ (m @ corners.T))[2] >= -camera.data.clip_end).any()])
        scatter_system.set_culling(system, bpy.context.scene, camera, viewport=True, render=True, distance=0.0)
        bpy.context.view_layer.update()
        kept = scatter_system.facts(system, bpy.context.evaluated_depsgraph_get())["positions"]
        missing = 0
        if len(visible):
            nearest = np.full(len(visible), np.inf)
            for start in range(0, len(kept), 512):   # Each visible one's nearest kept point, in batches.
                block = kept[start:start + 512]
                nearest = np.minimum(nearest, np.linalg.norm(visible[:, None] - block[None], axis=2).min(axis=1))
            missing = int((nearest > 1e-3).sum())
        seen = len(visible)
        rig_heights.append((float(height), len(placed), seen, len(kept)))
        if missing:
            lost.append((float(height), missing))
    # Every visible instance survives, by identity, and something out of view is removed (the test has teeth).
    check("a_sheared_camera_keeps_what_is_in_front_of_its_far_clip",
          not lost and any(0 < seen < placed for _h, placed, seen, _k in rig_heights)
          and any(kept < placed for _h, placed, _s, kept in rig_heights),
          "lost %s; per height (placed, in front, kept) %s" % (lost, rig_heights))


def main():
    try:
        bpy.utils.register_class(RenderProbe)
        for phase, run in (("slopes", slopes), ("area", area), ("empty_area", empty_area), ("nodes_asset", nodes_asset),
                           ("curve_bounds", curve_bounds),
                           ("culling", culling), ("sheared_depth", sheared_depth)):
            REPORT["phase"] = phase
            run()
        REPORT["phase"] = "complete"
        REPORT["failed_checks"] = [name for name, passed in REPORT["checks"].items() if not passed]
        REPORT["success"] = bool(REPORT["checks"]) and not REPORT["failed_checks"]
    except Exception:
        REPORT["error"] = traceback.format_exc()
    (OUT / "scatter-measure.json").write_text(json.dumps(REPORT, indent=1, default=float), encoding="utf-8")
    print("ANGELO_SCATTER_MEASURE", "PASS" if REPORT["success"] else "FAIL")
    sys.exit(0 if REPORT["success"] else 1)


main()
