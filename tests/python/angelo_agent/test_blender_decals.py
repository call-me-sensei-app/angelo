# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Decals in Blender (decal, doc/angelo/decals.rst): conforming, shading, layers, following, the agent's route, bake.

Run by ``run_native_suites.py --include test_blender_decals`` (BACKGROUND). Proves, measured on the result:

* hosts of different kinds: a flat plane, a smooth cylinder's side, a rotated non-uniformly scaled sphere, a
  two-material box with a UV map and a colour attribute, and two held-out hosts never used while the feature was
  built (Suzanne and a torus): every decal sits on its surface (lift within the band), shades like it (normals
  within 2 degrees), covers its footprint, and leaves the host as it was;
* the host's corner data carried: UV map names and values, the colour attribute, the material slots and indices;
* an edge overhang reported (coverage), two overlapping decals on separate layers;
* following: moving a decal re-conforms it at its new place; a host's edit re-conforms its decals;
* materials: Cycles renders a sticker, a relief and a rust patch visibly different from the bare host where they
  are and identical beside them;
* the agent's route: ``angelo.decal_place`` run without drawing from words, three copies along a surface, its facts
  and checks on each decal, and a refusal that makes nothing;
* bake-down: base colour, ORM and normal images in the host's UVs differ under the decals and match the host's own
  colour elsewhere, decals hidden; unbake restores;
* recorded: milliseconds to place one decal on hosts of 1,280 to 327,680 triangles.

No provider, account, network or GPU. Writes results.json under ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import math
import time
import traceback
from pathlib import Path

import bmesh
import bpy
import numpy as np
from mathutils import Euler, Matrix

assert bpy.app.background and "--factory-startup" in sys.argv
OUT = Path(os.environ["ANGELO_QA_DIR"])
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_DISABLE_DEFAULT_CHAT="1", ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
                  ANGELO_STATE_DIR=str(OUT / "state"))
from angelo_agent import decal, decal_geometry as geo, decal_props, decal_spec  # noqa: E402

if not hasattr(bpy.types.Object, "angelo_decal"):   # The add-on is not enabled in a factory-startup background run.
    from angelo_agent import decal_tool
    decal_props.register()
    decal_tool.register()

from decals_suite_support import check, facts_ok, fresh, host_state, mesh_object, place, report  # noqa: E402
from decals_suite_support import follows_after_file_open  # noqa: E402
import decals_suite_bake  # noqa: E402  (bake-down, and that a refused or cancelled bake changes nothing)


def hosts():
    fresh()
    plane = mesh_object("Plate", lambda bm: bmesh.ops.create_grid(bm, x_segments=4, y_segments=4, size=1.0))
    before = host_state(plane)
    sticker = place(plane, decal="warning_sign", size=[0.4, 0.4])[0]
    facts_ok("flat_plate", sticker, coverage=0.99)
    check("host_unchanged_by_a_decal", host_state(plane) == before)
    check("decal_parented_without_moving", sticker.parent == plane and
          np.allclose(np.array(sticker.matrix_world)[:3, 3], (0, 0, 0), atol=1e-6))
    check("decal_casts_no_shadow", not sticker.visible_shadow)

    can = mesh_object("Can", lambda bm: bmesh.ops.create_cone(bm, cap_ends=True, segments=48, radius1=0.4,
                                                                radius2=0.4, depth=1.2), smooth=True)
    label = place(can, decal="voltage sign", towards=[0, -1, 0], size=[0.45, 0.45])[0]
    facts = facts_ok("curved_side", label)
    check("wraps_round_the_curve", facts["faces"] > 8)

    turned = Matrix.LocRotScale((1, 2, 3), Euler((0.4, -0.7, 1.1)), (2.0, 1.0, 0.5))
    ball = mesh_object("Ball", lambda bm: bmesh.ops.create_uvsphere(bm, u_segments=32, v_segments=16, radius=1),
                       turned, smooth=True)
    facts_ok("rotated_scaled_host", place(ball, decal="rivet", towards=[0.3, -1, 0.2], size=[0.3, 0.3])[0])

    for name, build in (("Suzanne", lambda bm: bmesh.ops.create_monkey(bm)),
                        ("Torus", lambda bm: _torus(bm))):   # Held out: never used while the feature was built.
        host = mesh_object(name, build, smooth=True)
        for index, (item, towards) in enumerate((("panel_inset", (0, -1, 0.2)), ("scuffs", (0.6, -0.4, 0.5)),
                                                 ("hazard_stripes", (0, 0, 1)))):
            made = place(host, decal=item, towards=list(towards), size=[0.25, 0.25 / decal_spec.BY_ID[item].aspect])
            facts_ok("held_out_%s_%d" % (name.lower(), index), made[0], coverage=0.5)


def _torus(bm):
    """Blender's own torus (Add > Mesh > Torus's defaults), turned to face -Y."""
    bpy.ops.mesh.primitive_torus_add(rotation=(math.pi / 2, 0, 0))
    added = bpy.context.active_object
    added.data.transform(added.matrix_world)
    bm.from_mesh(added.data)
    bpy.data.objects.remove(added)


def carried_data():
    fresh()
    box = mesh_object("Crate", lambda bm: bmesh.ops.create_cube(bm, size=1.0))
    mesh = box.data
    uv = mesh.uv_layers.new(name="Atlas")
    values = np.array([(i % 7) / 7 for i in range(len(mesh.loops) * 2)], dtype=np.float32)
    uv.data.foreach_set("uv", values)
    colour = mesh.color_attributes.new("Dirt", 'FLOAT_COLOR', 'POINT')
    colour.data.foreach_set("color", np.tile((0.2, 0.4, 0.6, 1.0), len(mesh.vertices)).astype(np.float32))
    for name in ("Paint", "Steel"):
        material = bpy.data.materials.new(name)
        box.data.materials.append(material)
    mesh.polygons.foreach_set("material_index", np.array([i % 2 for i in range(len(mesh.polygons))], dtype=np.int32))
    mesh.update()
    bpy.context.view_layer.update()
    made = place(box, decal="panel_line", towards=[0, -1, 0], size=[0.8, 0.1])[0]
    check("carries_uv_map_names", "Atlas" in made.data.uv_layers and "Angelo Decal" in made.data.uv_layers)
    check("carries_colour_attribute", "Dirt" in made.data.color_attributes and np.allclose(
        [made.data.color_attributes["Dirt"].data[0].color[k] for k in range(3)], (0.2, 0.4, 0.6), atol=1e-5))
    check("one_slot_per_host_material", len(made.data.materials) == 2 and all(
        material["angelo_decal_key"].startswith("host|") for material in made.data.materials))
    face_index = next(i for i, p in enumerate(box.data.polygons) if p.normal.y < -0.9)
    expected = box.data.polygons[face_index].material_index
    check("material_index_from_host_face", {p.material_index for p in made.data.polygons} == {expected})
    facts_ok("box_side", made)

    corner = place(box, decal="panel_inset", towards=[0, -1, 0], offset=[0.45, 0.0], size=[0.4, 0.4])[0]
    check("overhang_reported", 0.5 < corner.angelo_decal.coverage < 0.8, coverage=corner.angelo_decal.coverage)
    over = place(box, decal="rivet", towards=[0, -1, 0], size=[0.3, 0.3])[0]
    check("overlap_takes_a_new_layer", over.angelo_decal.layer > made.angelo_decal.layer and
          over.angelo_decal.offset > made.angelo_decal.offset)


def following():
    fresh()
    plane = mesh_object("Ground", lambda bm: bmesh.ops.create_grid(bm, x_segments=8, y_segments=8, size=2.0))
    bump = plane.modifiers.new("Wave", 'DISPLACE')
    texture = bpy.data.textures.new("Bumps", 'CLOUDS')
    texture.noise_scale = 0.6
    bump.texture, bump.strength = texture, 0.0
    sub = plane.modifiers.new("Smooth", 'SUBSURF')
    sub.levels = 3
    bpy.context.view_layer.update()
    made = place(plane, decal="arrow", size=[0.6, 0.3])[0]
    first = len(made.data.vertices)
    made.matrix_world = Matrix.Translation((0.9, 0.2, 0.0)) @ made.matrix_world
    decal_props._dirty_decals.add(made.session_uid)
    decal_props._run()
    centre = np.array(made.matrix_world)[:3, 3]
    local = np.empty(len(made.data.vertices) * 3)
    made.data.vertices.foreach_get("co", local)
    world = local.reshape(-1, 3) @ np.array(made.matrix_world)[:3, :3].T + centre
    check("moved_decal_reconforms_there", np.allclose(world[:, :2].mean(axis=0), (0.9, 0.2), atol=0.05),
          mean=world[:, :2].mean(axis=0).tolist(), vertices=[first, len(made.data.vertices)])
    bump.strength = 0.3   # The host's surface changes under the decal.
    bpy.context.view_layer.update()
    decal_props._dirty_hosts.add(plane.session_uid)
    decal_props._run()
    facts_ok("follows_host_edit", made)


def render_difference(host, decal_obj, item):
    scene = bpy.context.scene
    scene.render.engine = 'CYCLES'
    scene.cycles.samples, scene.cycles.device = 4, 'CPU'
    scene.render.resolution_x = scene.render.resolution_y = 48
    camera = bpy.data.objects.new("Cam", bpy.data.cameras.new("Cam"))
    scene.collection.objects.link(camera)
    camera.location, camera.rotation_euler = (0, 0, 3), (0, 0, 0)
    camera.data.type, camera.data.ortho_scale = 'ORTHO', 1.2
    scene.camera = camera
    sun = bpy.data.objects.new("Sun", bpy.data.lights.new("Sun", 'SUN'))
    sun.rotation_euler = (0.6, 0.3, 0.0)
    scene.collection.objects.link(sun)
    path = str(OUT / ("render-%s.png" % item))

    def shot(show):
        decal_obj.hide_render = not show
        scene.render.filepath = path
        bpy.ops.render.render(write_still=True)
        image = bpy.data.images.load(path, check_existing=False)
        pixels = np.array(image.pixels[:]).reshape(48, 48, 4)
        bpy.data.images.remove(image)
        return pixels
    bare, with_decal = shot(False), shot(True)
    for obj in (camera, sun):
        bpy.data.objects.remove(obj)
    return bare, with_decal


def materials():
    for item, size in (("warning_sign", 0.5), ("hatch", 0.5), ("rust_patch", 0.5)):
        fresh()
        plane = mesh_object("Panel", lambda bm: bmesh.ops.create_grid(bm, x_segments=2, y_segments=2, size=1.0))
        material = bpy.data.materials.new("Grey paint")
        material.diffuse_color = (0.5, 0.5, 0.5, 1)
        plane.data.materials.append(material)
        made = place(plane, decal=item, size=[size, size])[0]
        image = bpy.data.images["Angelo Decal " + item]
        check("library_image_packed_%s" % item, image.packed_file is not None and max(image.pixels[:4000]) >= 0.0
              and np.array(image.pixels[:]).reshape(-1, 4)[:, 3].max() > 0.9)
        bare, shown = render_difference(plane, made, item)
        area, beside = shown[14:34, 14:34, :3].reshape(-1, 3), np.abs(bare - shown)[:6, :6].mean()
        host = bare[14:34, 14:34, :3].reshape(-1, 3)
        if item == "warning_sign":   # Yellow and black on grey: some texels clearly yellow.
            seen = np.mean((area[:, 0] > 0.45) & (area[:, 1] > 0.3) & (area[:, 2] < 0.6 * area[:, 0]))
        elif item == "hatch":        # Relief: the host's grey shaded more unevenly, never a dark or coloured patch.
            seen = float(area.std(axis=0).max() > 2 * host.std(axis=0).max() + 0.005
                         and abs(area.mean() - host.mean()) < 0.25 * host.mean()
                         and np.abs(area[:, 0] - area[:, 2]).max() < 0.05)
        else:                        # Rust: reddish brown where it shows.
            seen = np.mean((area[:, 0] > area[:, 2] * 1.4) & (area[:, 0] > 0.03))
        check("renders_%s" % item, seen > 0.05 and beside < 0.002, seen=float(seen), beside=float(beside))


def agent_route():
    fresh()
    wall = mesh_object("Wall", lambda bm: bmesh.ops.create_cube(bm, size=2.0))
    for obj in bpy.context.selected_objects:
        obj.select_set(False)
    wall.select_set(True)
    bpy.context.view_layer.objects.active = wall
    result = bpy.ops.angelo.decal_place("EXEC_DEFAULT", decal="hex bolts", towards=(0, -1, 0), size=(0.1, 0.1),
                                        offset=(0.0, 0.7), columns=3, spacing=(0.3, 0.0))
    decals = decal.decals_of(wall)
    stored = [json.loads(obj.angelo_decal.facts) for obj in decals]
    check("agent_places_three_bolts_from_words", result == {"FINISHED"} and len(decals) == 3 and
          all(obj.angelo_decal.item == "bolt_hex" for obj in decals))
    check("agent_reads_checks_on_each_decal", all(entry["checks"] and all(c["passed"] for c in entry["checks"])
                                                  for entry in stored),
          checks=[[c["name"] for c in entry["checks"] if not c["passed"]] for entry in stored])
    heights = sorted(round(np.array(obj.matrix_world)[2, 3], 4) for obj in decals)
    check("copies_in_a_row_up_the_wall", heights[0] == heights[-1] and abs(heights[0] - 0.7) < 1e-3, heights=heights)
    bpy.context.view_layer.objects.active = wall
    count = len(bpy.data.objects)
    try:   # A refusal is an ERROR report, which bpy.ops raises for a script: the agent reads its words.
        bpy.ops.angelo.decal_place("EXEC_DEFAULT", decal="a purple unicorn")
        words = ""
    except RuntimeError as error:
        words = str(error)
    check("refusal_makes_nothing", "no library decal matches" in words and len(bpy.data.objects) == count)


def stale_surfaces():
    """A surface read for a mesh no decal sits on yet (the hand tool's hover reads one; so does a refused placement)
    is read again after the mesh moves or is edited: the first decal fits the mesh where it is now (break-it M1,
    2026-11-27: it was clipped against the old triangles and came out empty). Moved, then edited in place (same
    vertex count), each through the depsgraph as a person's G or edit would."""
    fresh()
    slab = mesh_object("Slab", lambda bm: bmesh.ops.create_grid(bm, x_segments=8, y_segments=8, size=1.0))
    decal.surface(slab)   # As a hover over it reads it.
    slab.location = (0.0, 0.0, 0.6)
    bpy.context.view_layer.update()
    facts_ok("first_decal_after_a_move_fits_the_moved_mesh", place(slab, decal="panel_inset", size=[0.4, 0.4])[0])
    fresh()
    slab = mesh_object("Slab", lambda bm: bmesh.ops.create_grid(bm, x_segments=8, y_segments=8, size=1.0))
    decal.surface(slab)
    for vertex in slab.data.vertices:   # Edited in place: a ramp, the same vertices.
        vertex.co.z += 0.5 * vertex.co.x
    slab.data.update()
    bpy.context.view_layer.update()
    facts_ok("first_decal_after_an_edit_fits_the_edited_mesh", place(slab, decal="panel_inset", size=[0.3, 0.3])[0])
    # Held out (review N-1): changes the vertex count and transform never show, seen by the depsgraph watch alone.
    fresh()
    slab = mesh_object("Slab", lambda bm: bmesh.ops.create_grid(bm, x_segments=8, y_segments=8, size=1.0))
    slab.shape_key_add(name="Basis")
    lifted = slab.shape_key_add(name="Lift")
    for point in lifted.data:
        point.co.z += 0.4
    bpy.context.view_layer.update()
    decal.surface(slab)
    lifted.value = 1.0   # A shape key's value: the evaluated surface rises 0.4.
    bpy.context.view_layer.update()
    facts_ok("first_decal_after_a_shape_key_change_fits", place(slab, decal="panel_inset", size=[0.3, 0.3])[0])
    fresh()
    slab = mesh_object("Slab", lambda bm: bmesh.ops.create_grid(bm, x_segments=8, y_segments=8, size=1.0))
    push = slab.modifiers.new("Push", 'DISPLACE')   # No texture: every vertex moves along its normal.
    push.strength, push.show_viewport = 0.35, False
    bpy.context.view_layer.update()
    decal.surface(slab)
    push.show_viewport = True   # A modifier turned on.
    bpy.context.view_layer.update()
    facts_ok("first_decal_after_a_modifier_toggle_fits", place(slab, decal="panel_inset", size=[0.3, 0.3])[0])


def deforming_host():
    """A decal on a host an armature bends: bound by Surface Deform it follows every frame (renders included) with
    no re-projection, sitting on the posed surface; a frame step flags nothing; a move at the new frame re-fits it
    to the pose shown there."""
    fresh()
    bpy.ops.mesh.primitive_cylinder_add(radius=0.3, depth=3.0, vertices=32, location=(0, 0, 1.5))
    tube = bpy.context.active_object
    bm = bmesh.new()
    bm.from_mesh(tube.data)
    upright = [e for e in bm.edges if abs(e.verts[0].co.z - e.verts[1].co.z) > 1.0]
    bmesh.ops.subdivide_edges(bm, edges=upright, cuts=12, use_grid_fill=False)   # Rings to bend along.
    bm.to_mesh(tube.data)
    bm.free()
    tube.data.shade_smooth()
    armature = bpy.data.armatures.new("Bend")
    rig = bpy.data.objects.new("Bend", armature)
    bpy.context.scene.collection.objects.link(rig)
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode='EDIT')
    lower = armature.edit_bones.new("Lower")
    lower.head, lower.tail = (0, 0, 0), (0, 0, 1.5)
    upper = armature.edit_bones.new("Upper")
    upper.head, upper.tail, upper.parent = (0, 0, 1.5), (0, 0, 3.0), lower
    bpy.ops.object.mode_set(mode='OBJECT')
    for obj in bpy.context.selected_objects:
        obj.select_set(False)
    tube.select_set(True)
    rig.select_set(True)
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.parent_set(type='ARMATURE_AUTO')
    scene = bpy.context.scene
    scene.frame_set(1)
    bpy.context.view_layer.update()
    made = place(tube, decal="warning_sign", towards=[0, -1, 0], offset=[0.0, 0.6], size=[0.3, 0.3])[0]
    check("deforming_host_binds_surface_deform", made.modifiers.get(decal.DEFORM_NAME) is not None and
          made.modifiers[decal.DEFORM_NAME].is_bound)
    pose = rig.pose.bones["Upper"]
    pose.rotation_mode = 'XYZ'
    pose.rotation_euler = (0.9, 0.0, 0.0)
    pose.keyframe_insert("rotation_euler", frame=10)
    pose.rotation_euler = (0.0, 0.0, 0.0)
    pose.keyframe_insert("rotation_euler", frame=1)
    decal_props._dirty_decals.clear()
    decal_props._dirty_hosts.clear()
    decal_props._frame[0] = 1
    scene.frame_set(10)
    depsgraph = bpy.context.evaluated_depsgraph_get()
    decal_props._flag(scene, depsgraph)
    check("a_frame_step_projects_nothing_again", not decal_props._dirty_hosts and not decal_props._dirty_decals,
          hosts=sorted(decal_props._dirty_hosts), decals=sorted(decal_props._dirty_decals))
    decal_props._run()
    from mathutils.bvhtree import BVHTree
    tree = BVHTree.FromObject(tube.evaluated_get(depsgraph), depsgraph)
    evaluated = made.evaluated_get(depsgraph)
    mesh = evaluated.to_mesh()
    to_tube = tube.matrix_world.inverted() @ made.matrix_world
    gaps = [tree.find_nearest(to_tube @ v.co)[3] for v in mesh.vertices]
    evaluated.to_mesh_clear()
    lift = made.angelo_decal.offset
    check("the_decal_follows_the_bent_surface", max(gaps) < 3 * lift and len(gaps) > 3,
          max_gap=max(gaps), lift=lift)


def robustness():
    """The classes reviewers find: a host deleted under its decal, a new object given a deleted host's name, a renamed
    host, decals and hosts linked from a library, a pass on a huge host slowing the live re-fit instead of the UI."""
    import tempfile
    fresh()
    box = mesh_object("Box", lambda bm: bmesh.ops.create_cube(bm, size=1.0))
    first = place(box, decal="rivet", towards=[0, -1, 0], size=[0.2, 0.2])[0]
    bpy.data.objects.remove(box)
    decal_props._dirty_decals.add(first.session_uid)
    decal_props._run()   # Its host is gone: nothing raises, its mesh stays.
    check("deleted_host_leaves_the_decal_as_it_was", first.angelo_decal.host is None and len(first.data.polygons) > 0)
    decal_props.stale()
    other = mesh_object("Box", lambda bm: bmesh.ops.create_cube(bm, size=1.0), Matrix.Translation((5.0, 0.0, 0.0)))
    second = place(other, decal="rivet", towards=[0, -1, 0], size=[0.2, 0.2])[0]
    facts_ok("same_name_new_host_is_read_afresh", second)
    other.name = "Crate renamed"
    check("renamed_host_stays_watched", other.session_uid in decal_props.hosts())

    folder = Path(tempfile.mkdtemp(prefix="decal-lib-"))
    library = folder / "kit.blend"
    bpy.data.libraries.write(str(library), {other, second}, fake_user=True)
    fresh()
    with bpy.data.libraries.load(str(library), link=True) as (source, target):
        target.objects = list(source.objects)
    for obj in target.objects:
        bpy.context.scene.collection.objects.link(obj)
    bpy.context.view_layer.update()
    linked_host = next(o for o in target.objects if not o.angelo_decal.is_decal)
    linked_decal = next(o for o in target.objects if o.angelo_decal.is_decal)
    before = len(linked_decal.data.vertices)
    decal_props._dirty_decals.add(linked_decal.session_uid)
    decal_props._dirty_hosts.add(linked_host.session_uid)
    decal_props._run()
    check("a_linked_decal_is_left_as_its_file_has_it", not decal_props.editable(linked_decal) and
          len(linked_decal.data.vertices) == before)
    local = place(linked_host, decal="hazard stripes", towards=[0, -1, 0], size=[0.6, 0.15])[0]
    check("a_local_decal_sits_on_a_linked_host", local.library is None and local.angelo_decal.host == linked_host)
    facts_ok("decal_on_linked_host", local, coverage=0.5)

    fresh()
    ball = mesh_object("Huge", lambda bm: bmesh.ops.create_icosphere(bm, subdivisions=8, radius=1), smooth=True)
    big = place(ball, decal="warning_sign", towards=[0, -1, 0], size=[0.4, 0.4])[0]
    big.matrix_world = Matrix.Translation((0.0, 0.0, 0.05)) @ big.matrix_world
    decal_props._dirty_decals.add(big.session_uid)
    decal_props._run()
    took, interval = decal_props._took[0], decal_props._interval[0]
    check("a_slow_pass_spaces_the_next_one", abs(interval - max(decal_props.INTERVAL, took / decal_props.BUSY_SHARE
                                                                      - took)) < 1e-9, took=took, interval=interval)
    decal_props._interval[0] = decal_props.INTERVAL


def oneshot_grading():
    """The decal one-shot tests' closed checks (oneshot_decal_checks): each passes on its stand-in and on Angelo's own
    decals placed as an agent would, and fails on the scene as it starts."""
    import math
    import scenario_checks
    import scenario_oneshot_decals as crate_test
    import scenario_oneshot_decals_tank as tank_test

    def factory():
        fresh()
        bpy.ops.mesh.primitive_cube_add(size=2.0)
        bpy.context.active_object.name = "Cube"
        bpy.context.view_layer.update()

    def graded(module):
        result = scenario_checks.evaluate(bpy, bpy.context.scene, module.CHECKS)
        return result["passed"], result["total"], [r["label"] for r in result["results"] if not r["passed"]]

    for module in (crate_test, tank_test):
        name = module.ID
        factory()
        passed, total, failed = graded(module)
        check(name + "_fails_on_the_start_scene", passed < total, failed=failed)
        factory()
        module.build(bpy)
        passed, total, failed = graded(module)
        check(name + "_passes_on_its_stand_in", passed == total, failed=failed)
    factory()
    cube = bpy.data.objects["Cube"]
    place(cube, decal="warning sticker", towards=[0, -1, 0], size=[0.6, 0.6])
    place(cube, decal="panel line", towards=[0, 0, 1], size=[1.6, 0.2])
    passed, total, failed = graded(crate_test)
    check("oneshot_decals_passes_on_angelo_decals", passed == total, failed=failed)
    factory()
    bpy.ops.mesh.primitive_cylinder_add(radius=0.5, depth=2.0, location=(3.0, 0.0, 1.0), vertices=48)
    tank = bpy.context.active_object
    tank.data.shade_smooth()
    bpy.context.view_layer.update()
    toward = tank_test.TOWARD_CAMERA
    place(tank, decal="high voltage sign", towards=[toward[0], toward[1], 0.0], size=[0.35, 0.35])
    for index in range(8):
        angle = 2 * math.pi * index / 8
        place(tank, decal="rivet", towards=[math.cos(angle), math.sin(angle), 0.0], size=[0.06, 0.06])
    passed, total, failed = graded(tank_test)
    check("oneshot_decals_tank_passes_on_angelo_decals", passed == total, failed=failed)


def timings():
    for subdivisions in (3, 5, 7, 8):   # 1,280 to 327,680 triangles.
        fresh()
        ball = mesh_object("Ball", lambda bm: bmesh.ops.create_icosphere(bm, subdivisions=subdivisions, radius=1),
                           smooth=True)
        start = time.perf_counter()
        made = place(ball, decal="warning_sign", size=[0.4, 0.4], towards=[0.2, -1, 0.3])[0]
        placed = time.perf_counter()
        made.matrix_world = Matrix.Translation((0.0, 0.0, 0.05)) @ made.matrix_world
        decal.reproject(made)
        again = time.perf_counter()
        report["observed"]["timing_%d_tris" % (20 * 4 ** (subdivisions - 1))] = {
            "place_ms": round((placed - start) * 1000, 2), "reproject_ms": round((again - placed) * 1000, 2),
            "decal_faces": len(made.data.polygons)}


try:
    hosts()
    carried_data()
    following()
    agent_route()
    decals_suite_bake.bake_down()
    decals_suite_bake.bake_leaves_the_scene_as_it_was()
    stale_surfaces()
    materials()
    oneshot_grading()
    deforming_host()
    robustness()
    timings()
    follows_after_file_open(OUT)   # Last: it opens a file.
    check("geometry_module_is_pure", "bpy" not in geo.__dict__)
    report["success"] = all(report["checks"].values()) and bool(report["checks"])
except Exception:
    report["error"] = traceback.format_exc()
    traceback.print_exc()
finally:
    (OUT / "results.json").write_text(json.dumps(report, indent=2, default=str))
failed = sorted(name for name, passed in report["checks"].items() if not passed)
print("DECALS failed checks:", json.dumps(failed))
print("DECALS observed:", json.dumps(report["observed"], default=str)[:6000])
assert report["success"], failed or report.get("error")
