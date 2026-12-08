# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What a Flesh collider reads besides itself, in the compiled app without a window (doc/angelo/flesh.rst, "Limits").

* A texture a collider's Displace samples is part of the body's revision and of the commit fence: editing the same
  texture after an accepted preview refuses the commit, and the body keeps an exact revision.
* A Build collider in a retimed scene builds on the stage as Blender shows it, and a time-mapping change after an
  accepted preview refuses the commit.
* A linked mesh mirrored about a pivot no scene holds, and a library override, are colliders as Blender shows them.
* A body whose existing collider cannot be staged (a Text) refuses an ordinary transform, saying what unblocks it.
* What admission charges is at least what Blender builds for Remesh stacks, filled outlines and a Curve with bevel and
  taper objects (which the stage shows as Blender does); the reviews' oversized cases refuse before evaluation.
* A control rig a collider's deform rig follows through an Armature constraint's targets is a row of the body's
  revision: posing it changes the revision at the same frame.
* A target only a collider reads (a Shrinkwrap target) that becomes unreadable offers the Flesh assignment for
  detaching, so the agent can still clear or remove that Flesh.

Report: ``results.json``.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import tempfile
from pathlib import Path

import bpy
import bmesh
import numpy as np

from flesh_reads_support import (check, flesh_operation, grid, mesh_object, observed, run, scene_with_body, settle,
                                 sphere, stale_after, typed_programs, world_triangles)

assert bpy.app.background


def texture_case():
    """tk-flesh4 MUST 1."""
    from angelo_agent import native_programs as native, scene_queries as queries
    from angelo_agent.stage_links import REFERENCE
    from program_qa_helpers import no_stages
    window, live, body, contact, modifier = scene_with_body()
    plate = grid(contact, "Textured Plate")
    plate.location.z = 1.05
    clouds = bpy.data.textures.new("Plate Clouds", "CLOUDS")
    clouds.noise_scale = 0.3
    displace = plate.modifiers.new("Displace", "DISPLACE")
    displace.texture, displace.strength = clouds, 0.08
    window.view_layer.update()
    live_shape = world_triangles(plate)
    with typed_programs(window, body) as (begin, commit):
        job, ready = begin(modifier(colliders=contact.name))
        check("admits_a_textured_collider", ready.get("ready_to_commit"), ready)
        parity = False
        if ready.get("ready_to_commit"):
            with native.job_context(job.id) as stage:
                handle = queries.object_handle(body)
                copy, = [obj for obj in stage.objects[handle].modifiers["Flesh"].collection.objects
                         if obj.get(REFERENCE) == plate.session_uid]
                shape = world_triangles(copy, stage.view_layer.depsgraph)
                parity = shape.shape == live_shape.shape and bool(np.allclose(shape, live_shape, atol=1e-5))
            job.cancel()
        check("textured_collider_matches_the_live_world_triangles", parity)

        def edit_texture():
            clouds.noise_scale = 0.6

        moved = stale_after(window, begin, commit, modifier(colliders=contact.name), edit_texture)
        check("refuses_commit_after_the_colliders_texture_changes", moved == [["CANCELLED"], "STALE_DEPENDENCY"]
              and "Flesh" not in body.modifiers and no_stages(), moved)
        job, ready = begin(modifier(colliders=contact.name))
        committed = ready.get("ready_to_commit") and commit(job) == {"FINISHED"}
        revision = queries.object_revision(window, body) if committed else None
        clouds.noise_scale = 0.9
        window.view_layer.update()
        check("a_body_with_a_textured_collider_has_an_exact_revision_of_the_texture",
              committed and revision is not None and queries.object_revision(window, body) != revision,
              [ready.get("error"), revision])


def time_mapping_case():
    """tk-flesh4 MUST 4: a Build collider at frame 60 (start 1, length 100) in a scene that maps 100 frames to 200
    builds the faces of scene time 30, as Blender shows it; the stage shows the same, and a mapping change after an
    accepted preview refuses the commit."""
    from angelo_agent import native_programs as native, scene_queries as queries
    from angelo_agent.stage_links import REFERENCE
    from program_qa_helpers import no_stages
    window, live, body, contact, modifier = scene_with_body()
    scene = window.scene
    scene.render.frame_map_old, scene.render.frame_map_new = 100, 200
    scene.frame_set(60)
    plate = grid(contact, "Building Plate", cuts=20)
    plate.location.z = 1.05
    build = plate.modifiers.new("Build", "BUILD")
    build.frame_start, build.frame_duration = 1, 100
    window.view_layer.update()
    live_shape = world_triangles(plate)
    faces = len(plate.data.polygons) * 2
    with typed_programs(window, body) as (begin, commit):
        job, ready = begin(modifier(colliders=contact.name))
        check("admits_a_build_collider_in_a_retimed_scene", ready.get("ready_to_commit"), ready)
        staged = None
        if ready.get("ready_to_commit"):
            with native.job_context(job.id) as stage:
                handle = queries.object_handle(body)
                copy, = [obj for obj in stage.objects[handle].modifiers["Flesh"].collection.objects
                         if obj.get(REFERENCE) == plate.session_uid]
                staged = world_triangles(copy, stage.view_layer.depsgraph)
            job.cancel()
        check("build_collider_builds_as_the_retimed_scene_shows_it",
              staged is not None and staged.shape == live_shape.shape and bool(np.allclose(staged, live_shape))
              and 0 < len(live_shape) < 0.5 * faces, [None if staged is None else len(staged), len(live_shape), faces])

        def remap():
            scene.render.frame_map_new = 100

        moved = stale_after(window, begin, commit, modifier(colliders=contact.name), remap)
        check("refuses_commit_after_the_time_mapping_changes", moved == [["CANCELLED"], "STALE_DEPENDENCY"]
              and "Flesh" not in body.modifiers and no_stages(), moved)


def library_case():
    """tk-flesh4 MUST 5: a linked mesh mirrored about a linked pivot that no scene holds (Blender builds it through
    the Mirror's link), and a real library override, are colliders that match the live world-space triangles; the
    override's link to what it overrides is provenance, never staged or required in the scene."""
    from angelo_agent import native_programs as native, scene_queries as queries
    from angelo_agent.stage_links import REFERENCE
    window, live, body, contact, modifier = scene_with_body()
    path = Path(tempfile.mkdtemp()) / "props.blend"
    pivot = bpy.data.objects.new("Linked Pivot", None)
    pivot.location = (0.3, 0.1, 0.0)
    mirrored = grid(live, "Linked Mirrored", size=0.2, cuts=3)
    mirrored.location = (0.5, 0.0, 1.05)
    mirrored.data.vertices[0].co.z += 0.03   # Asymmetric: a mirror about another pivot cannot match.
    mirrored.modifiers.new("Mirror", "MIRROR").mirror_object = pivot
    shelf = grid(live, "Overridden Shelf", size=0.2, cuts=3)
    shelf.location = (-0.5, 0.0, 1.05)
    bpy.data.libraries.write(str(path), {mirrored, shelf, pivot})
    for obj in (mirrored, shelf, pivot):
        bpy.data.objects.remove(obj)
    with bpy.data.libraries.load(str(path), link=True) as (_library_from, library_to):
        library_to.objects = ["Linked Mirrored", "Overridden Shelf"]
    linked, reference = library_to.objects
    override = None
    if reference is not None:   # Blender overrides only what a scene uses; the remap moves that use to the override.
        contact.objects.link(reference)
        override = reference.override_create(remap_local_usages=True)
    ready_parts = (linked is not None and linked.library is not None and override is not None
                   and override.override_library is not None and override in contact.objects[:]
                   and reference not in contact.objects[:])
    if ready_parts:   # Moved: a copy of what it overrides would sit elsewhere (review tk-flesh6 SHOULD 5).
        override.location.x -= 0.15
        pivoted = bpy.data.collections.new("Pivoted")
        live.children.link(pivoted)
        pivoted.objects.link(linked)
    window.view_layer.update()
    pivot_scenes = None
    if linked is not None:
        mirror_pivot = linked.modifiers["Mirror"].mirror_object
        pivot_scenes = None if mirror_pivot is None else len(mirror_pivot.users_scene)
    check("library_fixture_has_a_no_scene_pivot_and_an_override", ready_parts and pivot_scenes == 0,
          [ready_parts, pivot_scenes])
    if not ready_parts:
        return
    with typed_programs(window, body) as (begin, commit):
        # Each admits on its own: the linked collider with its no-scene pivot, and the override.
        for label, collection, collider in (("a_linked_collider_with_a_no_scene_pivot", pivoted, linked),
                                            ("a_library_override_collider", contact, override)):
            triangles = world_triangles(collider)
            job, ready = begin(modifier(colliders=collection.name))
            check("admits_" + label, ready.get("ready_to_commit"), ready)
            parity = False
            if ready.get("ready_to_commit"):
                with native.job_context(job.id) as stage:
                    handle = queries.object_handle(body)
                    staged = {obj.get(REFERENCE): obj
                              for obj in stage.objects[handle].modifiers["Flesh"].collection.objects}
                    copy = staged.get(collider.session_uid)
                    shape = world_triangles(copy, stage.view_layer.depsgraph) if copy is not None else None
                    parity = (shape is not None and shape.shape == triangles.shape and len(triangles) > 0
                              and bool(np.allclose(shape, triangles, atol=1e-5)))
                job.cancel()
            check(label + "_matches_the_live_world_triangles", parity)


def unstageable_collider_case():
    """Review tk-flesh5 (decision S): a body whose existing collider the route cannot stage (a Text) refuses an
    ordinary transform, naming the collider, its reason and what unblocks it, and changes nothing; once that collider
    leaves the collection, the same transform commits with the original collection and members."""
    from angelo_agent import scene_queries as queries
    from program_qa_helpers import no_stages
    window, live, body, contact, modifier = scene_with_body()
    plate = grid(contact, "Seat Plate")
    plate.location.z = 1.05
    sign = bpy.data.objects.new("Sign", bpy.data.curves.new("Sign", "FONT"))
    contact.objects.link(sign)
    flesh = body.modifiers.new("Flesh", "FLESH")
    flesh.collection = contact
    window.view_layer.update()
    handle = queries.object_handle(body)
    move = {"kind": "transform", "target": handle, "parameters": {"location": [0.0, 0.0, 0.1]}}
    with typed_programs(window, body) as (begin, commit):
        job, result = begin(move)
        error = result.get("error") or ""
        check("an_unstageable_collider_refuses_a_transform_with_what_unblocks_it",
              result.get("error_code") == "UNSUPPORTED" and "Sign" in error and "remove that collider" in error
              and tuple(body.location) == (0.0, 0.0, 0.0) and no_stages(), result)
        if not job.closed:
            job.cancel()
        contact.objects.unlink(sign)
        job, ready = begin(move)
        moved = ready.get("ready_to_commit") and commit(job) == {"FINISHED"}
        check("the_transform_commits_once_the_collider_leaves",
              moved and abs(body.location.z - 0.1) < 1e-6 and flesh.collection == contact
              and set(contact.objects) == {plate} and no_stages(), ready)


def bounds_case():
    """tk-flesh4 MUSTs 2, 3 and 6: what admission charges before evaluation is at least what Blender builds, for the
    stacks it evaluates (a Remesh off in the viewport, a shape key under a first Voxel Remesh, an octree Remesh after
    a Mirror), filled 2D outlines (Sweep Line, and Delaunay over crossing strips), and a Curve with bevel and taper
    objects, which the stage shows as Blender does; the review's oversized cases refuse before evaluation."""
    from angelo_agent import native_programs as native, scene_queries as queries
    from angelo_agent.action_budget import flesh_collider_work
    from angelo_agent.refusal_codes import refusal_code
    from angelo_agent.stage_links import REFERENCE
    window, live, body, contact, modifier = scene_with_body()
    depsgraph = lambda: bpy.context.evaluated_depsgraph_get()

    def charges(obj):
        try:   # Before the graph evaluates it: what admission sees (review tk-flesh7 SHOULD).
            before = flesh_collider_work([obj])[0]
        except Exception as error:   # A refusal: its code.
            return refusal_code(error), None
        window.view_layer.update()
        return before, flesh_collider_work([obj], depsgraph())[0]

    def capped_sweep(name, count):
        """A 3D path along Z swept by a profile of crossing strips, Fill Caps on, Delaunay (review tk-flesh7 MUST 2)."""
        data = bpy.data.curves.new(name, "CURVE")
        data.dimensions, data.bevel_mode, data.bevel_object = "3D", "OBJECT", strips(name + " Profile", count, "CDT")
        data.use_fill_caps, data.fill_solver = True, "CDT"
        path = data.splines.new("POLY")
        path.points.add(1)
        path.points[0].co, path.points[1].co = (0, 0, 0, 1), (0, 0, 0.5, 1)
        obj = bpy.data.objects.new(name, data)
        live.objects.link(obj)
        return obj

    def strips(name, count, solver):
        data = bpy.data.curves.new(name, "CURVE")
        data.dimensions, data.fill_mode = "2D", "BOTH"
        data.fill_solver = solver
        if solver == "CDT":
            data.fill_rule = "NONZERO"
        for index in range(count):
            for vertical in (False, True):
                spline = data.splines.new("POLY")
                spline.points.add(3)
                low, high, at = -0.4, 0.4, -0.35 + 0.7 * index / max(1, count - 1)
                corners = ((low, at - .01), (high, at - .01), (high, at + .01), (low, at + .01))
                for point, (u, v) in zip(spline.points, corners):
                    point.co = (v, u, 0.0, 1.0) if vertical else (u, v, 0.0, 1.0)
                spline.use_cyclic_u = True
        obj = bpy.data.objects.new(name, data)
        live.objects.link(obj)
        return obj

    rows = {}
    proxy = grid(live, "Proxy", cuts=127)   # About 16,000 quads.
    hidden = proxy.modifiers.new("Remesh", "REMESH")
    hidden.mode, hidden.voxel_size, hidden.show_viewport = "VOXEL", 0.2, False
    proxy.modifiers.new("Subdivision", "SUBSURF").levels = 2
    rows["remesh_off_in_viewport"] = charges(proxy)
    keyed = sphere(live, "Keyed", 0.2)
    keyed.shape_key_add(name="Basis")
    swell = keyed.shape_key_add(name="Swell")
    for point in swell.data:
        point.co.x *= 3.0
    swell.value = 1.0
    keyed.modifiers.new("Remesh", "REMESH").voxel_size = 0.05
    rows["shape_key_under_voxel_remesh"] = charges(keyed)
    slider = mesh_object(live, "Slider", lambda bm: bmesh.ops.create_cube(bm, size=1.0))   # Review tk-flesh7 MUST 3.
    slider.shape_key_add(name="Basis")
    slide = slider.shape_key_add(name="Slide")
    for point in slide.data:
        point.co.x += 6.0
    slide.value = 1.0
    slider.modifiers.new("Remesh", "REMESH").voxel_size = 1 / 16
    rows["sliding_key_under_voxel_remesh"] = charges(slider)
    sharp = sphere(live, "Sharp", 0.2)   # Closed: dualcon builds no surface from an open sheet.
    sharp.location.x = 0.15
    sharp.modifiers.new("Mirror", "MIRROR")
    octree = sharp.modifiers.new("Remesh", "REMESH")
    octree.mode, octree.octree_depth = "SHARP", 4
    rows["octree_remesh_after_mirror"] = charges(sharp)
    rows["sweep_line_outline"] = charges(strips("Sweep", 3, "SWEEP_LINE"))
    rows["delaunay_small_grille"] = charges(strips("Small Grille", 3, "CDT"))
    rows["delaunay_review_grille"] = charges(strips("Grille", 32, "CDT"))
    rows["capped_crossing_profile"] = charges(capped_sweep("Small Sweep", 3))
    rows["capped_review_profile"] = charges(capped_sweep("Review Sweep", 32))
    observed["bounds"] = rows
    bounded = {name: isinstance(row[0], int) and bool(row[1]) and row[0] >= row[1] for name, row in rows.items()
               if name not in {"remesh_off_in_viewport", "delaunay_review_grille", "capped_review_profile"}}
    check("admission_charges_at_least_what_blender_builds", all(bounded.values()), bounded)
    check("the_reviews_oversized_colliders_refuse_before_evaluation",
          all(rows[name][0] == "LIMIT_EXCEEDED"
              for name in ("remesh_off_in_viewport", "delaunay_review_grille", "capped_review_profile")))

    profile = bpy.data.curves.new("Profile", "CURVE")
    outline = profile.splines.new("BEZIER")
    outline.bezier_points.add(3)
    for point, co in zip(outline.bezier_points, ((0.03, 0, 0), (0, 0.03, 0), (-0.03, 0, 0), (0, -0.03, 0))):
        point.co, point.handle_left_type, point.handle_right_type = co, "AUTO", "AUTO"
    outline.use_cyclic_u = True
    taper = bpy.data.curves.new("Taper", "CURVE")
    ramp = taper.splines.new("POLY")
    ramp.points.add(1)
    ramp.points[0].co, ramp.points[1].co = (0, 0.5, 0, 1), (1, 1.5, 0, 1)
    helpers = [bpy.data.objects.new(name, data) for name, data in (("Profile", profile), ("Taper", taper))]
    for helper in helpers:
        live.objects.link(helper)
    rail = bpy.data.curves.new("Rail", "CURVE")
    rail.dimensions, rail.bevel_mode = "3D", "OBJECT"
    rail.bevel_object, rail.taper_object = helpers
    path = rail.splines.new("POLY")
    path.points.add(2)
    for point, co in zip(path.points, ((-0.3, -0.6, 0.85, 1), (0, -0.7, 0.9, 1), (0.3, -0.6, 0.85, 1))):
        point.co = co
    rail_object = bpy.data.objects.new("Profiled Rail", rail)
    contact.objects.link(rail_object)
    before, after = charges(rail_object)
    check("a_profiled_tapered_curve_is_charged_at_least_what_blender_builds",
          isinstance(before, int) and after is not None and before >= after, [before, after])
    live_shape = world_triangles(rail_object)
    with typed_programs(window, body) as (begin, commit):
        job, ready = begin(modifier(colliders=contact.name))
        check("admits_a_curve_with_bevel_and_taper_objects", ready.get("ready_to_commit"), ready)
        parity = False
        if ready.get("ready_to_commit"):
            with native.job_context(job.id) as stage:
                handle = queries.object_handle(body)
                copy, = [obj for obj in stage.objects[handle].modifiers["Flesh"].collection.objects
                         if obj.get(REFERENCE) == rail_object.session_uid]
                shape = world_triangles(copy, stage.view_layer.depsgraph)
                parity = shape.shape == live_shape.shape and bool(np.allclose(shape, live_shape, atol=1e-5))
            job.cancel()
        check("profiled_tapered_curve_matches_the_live_world_triangles", parity and len(live_shape) > 0,
              len(live_shape))


def control_rig_case():
    """tk-flesh4 MUST 7 (and the rig member of MUST 5: an armature in the collider collection is no collider)."""
    from angelo_agent import scene_queries as queries
    window, live, body, contact, modifier = scene_with_body()

    def rig(name, collection):
        data = bpy.data.armatures.new(name)
        obj = bpy.data.objects.new(name, data)
        collection.objects.link(obj)
        bpy.context.view_layer.objects.active = obj
        bpy.ops.object.mode_set(mode="EDIT")
        bone = data.edit_bones.new("Bone")
        bone.head, bone.tail = (0.0, 0.0, 0.9), (0.0, 0.0, 1.3)
        bpy.ops.object.mode_set(mode="OBJECT")
        return obj

    deform = rig("Deform Rig", contact)   # A member: Flesh never presses with an armature.
    control = rig("Control Rig", live)
    plate = grid(contact, "Skinned Plate")
    plate.location.z = 1.05
    group = plate.vertex_groups.new(name="Bone")
    group.add(range(len(plate.data.vertices)), 1.0, "REPLACE")
    plate.modifiers.new("Armature", "ARMATURE").object = deform
    follow = deform.pose.bones["Bone"].constraints.new("ARMATURE")
    target = follow.targets.new()
    target.target, target.subtarget = control, "Bone"
    window.view_layer.update()
    with typed_programs(window, body) as (begin, commit):
        job, ready = begin(modifier(colliders=contact.name))
        committed = ready.get("ready_to_commit") and commit(job) == {"FINISHED"}
        check("admits_a_skinned_collider_with_its_rig_in_the_collection", committed, ready)
    before_shape = world_triangles(plate)
    before = queries.object_revision(window, body) if committed else None
    control.pose.bones["Bone"].location.x += 0.2
    window.view_layer.update()
    moved = not np.allclose(world_triangles(plate), before_shape)
    after = queries.object_revision(window, body) if committed else None
    check("posing_the_control_rig_changes_the_bodys_revision",
          before is not None and moved and after != before, [before, after, moved])


def indirect_detach_case():
    """tk-flesh4 MUST 8."""
    from angelo_agent import scene_queries as queries
    from program_qa_helpers import no_stages
    window, live, body, contact, modifier = scene_with_body()
    plate = grid(contact, "Wrapped Plate")
    plate.location.z = 1.05
    target = sphere(live, "Wrap Target", 0.5)
    target.location.z = 1.2
    plate.modifiers.new("Shrinkwrap", "SHRINKWRAP").target = target
    window.view_layer.update()
    handle = queries.object_handle(body)

    def detach_write():
        window.view_layer.update()
        observation = queries.execute(window, "angelo_scene_object", {"object": handle, "sections": ["MODIFIERS"]})
        proof = observation.get("flesh_detach") or {}
        observed.setdefault("detach_observations", []).append(
            {key: observation.get(key) for key in ("object_revision", "revision_limitations", "flesh_detach")})
        return {key: proof[key] for key in ("handle", "revision")} if proof.get("modifiers") == ["Flesh"] else None

    with typed_programs(window, body) as (begin, commit):
        job, ready = begin(modifier(colliders=contact.name))
        committed = ready.get("ready_to_commit") and commit(job) == {"FINISHED"}
        check("admits_a_shrinkwrapped_collider", committed, ready)
        cutter = sphere(live, "Cutter", 0.2)
        cutter.location.z = 1.4
        target.modifiers.new("Boolean", "BOOLEAN").object = cutter
        flesh = body.modifiers.get("Flesh")
        write = detach_write()
        check("an_unreadable_shrinkwrap_target_offers_flesh_detach", committed and write is not None)
        cleared = removed = None
        if write is not None:
            clear = flesh_operation(handle, "modifier_configure", colliders=None)
            job, ready = begin(clear, write=write)
            cleared = ready.get("ready_to_commit") and commit(job) == {"FINISHED"} and flesh.collection is None
            flesh.collection = contact
            write = detach_write()
            remove = {"kind": "modifier_remove", "target": handle, "parameters": {"modifier": "Flesh"}}
            job, ready = begin(remove, write=write) if write is not None else (None, {})
            removed = ready.get("ready_to_commit") and commit(job) == {"FINISHED"} and "Flesh" not in body.modifiers
        check("flesh_clears_after_its_indirect_target_becomes_unreadable", cleared and no_stages())
        check("flesh_removes_after_its_indirect_target_becomes_unreadable", removed and no_stages())


run("angelo-flesh-reads", "FLESH_READS_RESULTS",
    (texture_case, time_mapping_case, library_case, unstageable_collider_case, bounds_case, control_rig_case,
     indirect_detach_case))
