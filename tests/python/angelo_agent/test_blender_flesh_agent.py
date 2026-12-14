# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Flesh (2.3.0) as the agent reaches it, in the compiled app without a window (doc/angelo/flesh.rst, "The agent").

* A Flesh modifier added without measuring the body (the Add Modifier menu, a script, a typed edit) deforms as one
  whose body was measured: the modifier measures it from the rest shape itself.
* Native programs add Flesh with a nested collider, then configure and clear it using fresh object revisions.
  The committed pointer is the scene collection, and Strength 0 still pushes out. Out-of-scene links, pending
  membership edits, stale previews, oversized evaluated colliders and excessive contact checks are refused.
* A posed body set up by the Flesh operator stays editable, including clearing or removing a parented collider.
  Private collection ownership follows each modifier. Scene membership, Add Rest Position and Simplify fence commits.

Report: ``results.json``.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import math
import tempfile
import traceback
from contextlib import contextmanager
from functools import partial
from pathlib import Path

import bpy
import bmesh
import numpy as np
from mathutils.bvhtree import BVHTree

assert bpy.app.background
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-flesh-agent"))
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


def bent_tube(name):
    """A tube bent 100 degrees by a two-bone armature (the background suite's own case)."""
    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    rings, segments, radius = 60, 32, 0.1
    rows = [[bm.verts.new((radius * math.cos(2 * math.pi * s / segments), radius * math.sin(2 * math.pi * s / segments),
                           -0.5 + r / rings)) for s in range(segments)] for r in range(rings + 1)]
    for r in range(rings):
        for s in range(segments):
            bm.faces.new((rows[r][s], rows[r][(s + 1) % segments], rows[r + 1][(s + 1) % segments], rows[r + 1][s]))
    bm.faces.new(list(reversed(rows[0])))
    bm.faces.new(rows[-1])
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    data = bpy.data.armatures.new(name + " Rig")
    rig = bpy.data.objects.new(data.name, data)
    bpy.context.scene.collection.objects.link(rig)
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode='EDIT')
    lower, upper = data.edit_bones.new("Lower"), data.edit_bones.new("Upper")
    lower.head, lower.tail = (0, 0, -0.5), (0, 0, 0)
    upper.head, upper.tail, upper.parent, upper.use_connect = (0, 0, 0), (0, 0, 0.5), lower, True
    bpy.ops.object.mode_set(mode='OBJECT')
    groups = obj.vertex_groups.new(name="Lower"), obj.vertex_groups.new(name="Upper")
    for vertex in mesh.vertices:
        t = min(1.0, max(0.0, (vertex.co.z + 0.08) / 0.16))
        t = t * t * (3 - 2 * t)
        groups[0].add([vertex.index], 1 - t, 'REPLACE')
        groups[1].add([vertex.index], t, 'REPLACE')
    obj.modifiers.new("Armature", 'ARMATURE').object = rig
    rig.pose.bones["Upper"].rotation_mode = 'XYZ'
    rig.pose.bones["Upper"].rotation_euler = (math.radians(100), 0, 0)
    return obj


def positions(obj, depsgraph=None):
    depsgraph = depsgraph or bpy.context.evaluated_depsgraph_get()
    mesh = obj.evaluated_get(depsgraph).to_mesh()
    co = np.empty(len(mesh.vertices) * 3)
    mesh.vertices.foreach_get("co", co)
    obj.evaluated_get(depsgraph).to_mesh_clear()
    return co.reshape(-1, 3)


def unmeasured_case():
    """The same bend with the body measured by the setup and with a modifier that measures it itself."""
    reset()
    measured, unmeasured = bent_tube("Measured"), bent_tube("Unmeasured")
    check("setup_runs", bpy.ops.angelo.flesh(body=measured.name, colliders="[]", card=False) == {'FINISHED'})
    modifier = unmeasured.modifiers.new("Flesh", 'FLESH')
    modifier.smooth_iterations = next(m for m in measured.modifiers if m.type == 'FLESH').smooth_iterations
    check("unmeasured_has_no_attribute", "flesh_thickness" not in unmeasured.data.attributes)
    bpy.context.view_layer.update()
    flesh = {}
    for obj in (measured, unmeasured):
        on = positions(obj)
        next(m for m in obj.modifiers if m.type == 'FLESH').show_viewport = False
        bpy.context.view_layer.update()
        flesh[obj.name] = on - positions(obj)
    a, b = flesh["Measured"], flesh["Unmeasured"]
    largest = float(np.linalg.norm(a, axis=1).max())
    difference = float(np.linalg.norm(a - b, axis=1).max())
    check("unmeasured_moves_the_joint", float(np.linalg.norm(b, axis=1).max()) > 0.5 * largest,
          [largest, float(np.linalg.norm(b, axis=1).max())])
    check("unmeasured_matches_measured", difference <= 0.05 * largest, [largest, difference])


def sphere(collection, name, radius, segments=32, rings=16):
    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=segments, v_segments=rings, radius=radius)
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    collection.objects.link(obj)
    return obj


def contacts(body, ball, depsgraph):
    from mathutils import Vector

    co = positions(body, depsgraph)
    co = (np.array(body.matrix_world) @ np.c_[co, np.ones(len(co))].T).T[:, :3]
    tree = BVHTree.FromObject(ball, depsgraph)
    to_ball = ball.matrix_world.inverted()
    inside = 0
    for point in co.tolist():
        local = to_ball @ Vector(point)
        hit = tree.find_nearest(local)
        if hit[0] is not None and (local - hit[0]).dot(hit[1]) < -1e-4:
            inside += 1
    return inside


def settle(job):
    for _ in range(200):
        result = job.poll()
        if result.get("ready_to_commit") or result.get("final"):
            return result
    raise AssertionError("Native Flesh program did not settle")


def flesh_operation(target, kind="modifier_add", *, name="Flesh", **settings):
    key = "name" if kind == "modifier_add" else "modifier"
    return {"kind": kind, "target": target, "parameters": {"type": "FLESH", key: name, "settings": settings}}


@contextmanager
def typed_programs(window, body, *, reads=()):
    from angelo_agent import native_programs as native
    from program_qa_helpers import args_for, commit_operator

    def begin(*operations, mode="APPLY", write=None):
        writes = [body] if write is None else []
        program = args_for(window, list(operations), writes=writes, reads=reads, mode=mode)
        if write is not None:
            program["write_set"] = [write]
        job = native.begin(window, "angelo_scene_program", program)
        return job, settle(job)

    def commit(job):
        status = bpy.ops.angelo.program_qa_commit("EXEC_DEFAULT", True, program_id=job.id)
        observed[job.id] = {key: job.result.get(key) for key in ("status", "error_code", "error")}
        return status

    commit_type = commit_operator(report)
    bpy.utils.register_class(commit_type)
    try:
        yield begin, commit
    finally:
        native.cleanup_all()
        bpy.utils.unregister_class(commit_type)


def typed_case():
    reset()
    from angelo_agent import native_programs as native, scene_queries as queries
    from angelo_agent.action_budget import MAX_FLESH_CONTACT_CHECKS
    from angelo_agent.action_flesh_dependencies import (CONTACT_PASS_SCANS, EXIT_STEPS_PER_COLLIDER, EXIT_EXTRA_STEPS,
                                                        EXIT_SCANS_PER_STEP, FALLBACK_NEAREST_PER_COLLIDER,
                                                        FALLBACK_SCANS_PER_COLLIDER)
    from angelo_agent.action_schema_types import MAX_EVALUATED_VERTICES, MAX_SUBDIVISION_LEVELS
    from program_qa_helpers import no_stages

    window = bpy.context.window
    live = window.scene.collection
    body = sphere(live, "Body", 1.0, segments=64, rings=32)
    colliders, child = (bpy.data.collections.new(name) for name in ("Contact", "Nested contact"))
    live.children.link(colliders)
    colliders.children.link(child)
    ball = sphere(child, "Ball", 0.4)
    ball.location.z = 1.15
    material = bpy.data.materials.new("Shared Body and Collider Material")
    for obj in (body, ball):
        obj.data.materials.append(material)
    window.view_layer.update()
    body_handle = queries.object_handle(body)
    modifier = partial(flesh_operation, body_handle)

    def refused(name, *operations, code="VALIDATION", words):
        job, result = begin(*operations)
        check(name, result.get("error_code") == code and words in result.get("error", "") and no_stages(), result)
        if not job.closed:
            job.cancel()

    def stale_preview(name, mutate, *, inspect=None):
        _, preview = begin(modifier(colliders=colliders.name), mode="PREVIEW")
        assert preview.get("status") == "preview", preview
        if inspect is not None:
            with native.preview_context(preview["preview_id"], window=window) as stage:
                inspect(stage)
        accept = native.begin(window, "angelo_accept_preview", {"preview_id": preview["preview_id"]})
        ready = settle(accept)
        assert ready.get("ready_to_commit"), ready
        mutate()
        check(name, commit(accept) == {"CANCELLED"} and accept.result.get("error_code") == "STALE_DEPENDENCY"
              and "Flesh" not in body.modifiers and no_stages())

    with typed_programs(window, body) as (begin, commit):
        add = modifier(colliders=colliders.name, contact_bulge=0.8)
        before_revision = queries.object_revision(window, body)
        job, ready = begin(add)
        assert ready.get("ready_to_commit"), ready
        before_contact = contacts(body, ball, bpy.context.evaluated_depsgraph_get())
        with native.job_context(job.id) as stage:
            staged_body = stage.objects[body_handle]
            staged_ball, = staged_body.modifiers["Flesh"].collection.objects
            inside = contacts(staged_body, staged_ball, stage.view_layer.depsgraph)
            check("stage_evaluates_nested_contact", before_contact > 0 and inside == 0, [before_contact, inside])
        assert commit(job) == {"FINISHED"}, job.result
        flesh = body.modifiers["Flesh"]
        check("add_commits_original_pointer", flesh.collection == colliders
              and abs(flesh.contact_bulge - 0.8) < 1e-6 and set(child.objects) == {ball}
              and set(window.scene.objects) == {body, ball} and no_stages()
              and body.data.materials[0] == ball.data.materials[0] == material)
        check("fleshed_body_has_fresh_revision", queries.object_revision(window, body) != before_revision)

        job, ready = begin(modifier("modifier_configure", strength=0.0))
        assert ready.get("ready_to_commit"), ready
        assert commit(job) == {"FINISHED"}, job.result
        inside = contacts(body, ball, bpy.context.evaluated_depsgraph_get())
        check("configure_keeps_colliders_and_zero_strength_pushes_out", body.modifiers["Flesh"].collection == colliders
              and body.modifiers["Flesh"].strength == 0.0 and inside == 0, inside)

        # The collider is still in the scene, but its former scene root is no longer admissible.
        live.objects.link(ball)
        live.children.unlink(colliders)
        job, ready = begin(modifier("modifier_configure", colliders=None))
        assert ready.get("ready_to_commit"), ready
        assert commit(job) == {"FINISHED"}, job.result
        check("explicit_null_clears_unbound_pointer", body.modifiers["Flesh"].collection is None
              and set(child.objects) == {ball})
        live.children.link(colliders)

        remove = {"kind": "modifier_remove", "target": body_handle, "parameters": {"modifier": "Flesh"}}
        job, ready = begin(remove)
        assert ready.get("ready_to_commit"), ready
        assert commit(job) == {"FINISHED"}, job.result
        check("remove_after_clear", "Flesh" not in body.modifiers)

        refused("refuses_scene_collection", modifier(colliders="Scene Collection"), words="Scene Collection")
        refused("refuses_unknown_collection", modifier(colliders="Unknown Contact"), words="no local collection")
        create = {"kind": "collection_link", "target": body_handle,
                  "parameters": {"collection": "Future Contact", "create": True}}
        refused("refuses_same_program_collection", create, modifier(colliders="Future Contact"),
                words="Create it in an earlier program")
        link = {"kind": "collection_link", "target": "$temp", "parameters": {"collection": child.name}}
        primitive = {"kind": "create_primitive", "parameters": {"primitive": "CUBE", "alias": "temp"}}
        refused("refuses_pending_nested_membership", primitive, add, link, words="read-only")

        other = bpy.data.scenes.new("Other Scene")
        foreign = bpy.data.collections.new("Foreign Contact")
        other.collection.children.link(foreign)
        operand = sphere(foreign, "Other Ball", 0.6)
        refused("refuses_other_scene_collection", modifier(colliders=foreign.name), words="bound scene")
        boolean = ball.modifiers.new("Other Operand", 'BOOLEAN')
        boolean.object = operand
        refused("refuses_other_scene_operand", add, words="outside the bound scene")
        ball.modifiers.remove(boolean)

        stale_preview("refuses_preview_after_collection_unlink", lambda: live.children.unlink(colliders))
        live.children.link(colliders)
        stale_preview("refuses_preview_after_recursive_membership_change", lambda: child.objects.unlink(ball))
        child.objects.link(ball)

        subdiv = ball.modifiers.new("Contact Surface", 'SUBSURF')
        subdiv.levels = 1
        render = window.scene.render
        render.use_simplify = True
        render.simplify_subdivision = 0
        window.view_layer.update()
        live_cage = positions(ball)

        def inspect_capped_surface(stage):
            staged_ball, = stage.objects[body_handle].modifiers["Flesh"].collection.objects
            staged_cage = positions(staged_ball, stage.view_layer.depsgraph)
            check("staged_collider_matches_simplified_live_surface", np.array_equal(live_cage, staged_cage),
                  [len(live_cage), len(staged_cage)])

        stale_preview("refuses_preview_after_simplify_change", lambda: setattr(render, "simplify_subdivision", 1),
                      inspect=inspect_capped_surface)
        window.view_layer.update()
        check("simplify_change_refines_collider", len(positions(ball)) > len(live_cage))
        ball.modifiers.remove(subdiv)
        render.use_simplify = False

        small = bpy.data.collections.new("Many Small Colliders")
        live.children.link(small)
        body_work = max(len(body.data.vertices), 2 * len(body.data.edges), 4 * len(body.data.polygons), len(body.data.loops))

        def contact_work(count):
            steps = EXIT_STEPS_PER_COLLIDER * count + EXIT_EXTRA_STEPS
            return body_work * (CONTACT_PASS_SCANS * count + steps * EXIT_SCANS_PER_STEP * count
                                + count * (FALLBACK_NEAREST_PER_COLLIDER + FALLBACK_SCANS_PER_COLLIDER * count))

        def add_small_collider():
            index = len(small.objects)
            sphere(small, f"Small Collider {index}", 0.1, segments=8, rings=4).location.x = 3 + index

        while contact_work(len(small.objects) + 1) <= MAX_FLESH_CONTACT_CHECKS:
            add_small_collider()
        edge = len(small.objects)
        assert edge > 0
        small_edit = modifier(colliders=small.name)
        job, ready = begin(small_edit)
        check("admits_colliders_at_contact_budget_edge", ready.get("ready_to_commit"), [edge, contact_work(edge), ready])
        job.cancel()
        add_small_collider()
        assert body_work + sum(max(len(obj.data.vertices), 2 * len(obj.data.edges), 4 * len(obj.data.polygons),
                                   len(obj.data.loops)) for obj in small.objects) < MAX_EVALUATED_VERTICES
        assert contact_work(edge) <= MAX_FLESH_CONTACT_CHECKS < contact_work(edge + 1)
        refused("rejects_next_collider_by_contact_work", small_edit, code="LIMIT_EXCEEDED", words="FLESH contact")

        heavy_mesh = bpy.data.meshes.new("Collider Cage")
        bm = bmesh.new()
        bmesh.ops.create_grid(bm, x_segments=48, y_segments=48)
        bm.to_mesh(heavy_mesh)
        bm.free()
        heavy = bpy.data.objects.new("Subdivision Collider", heavy_mesh)
        child.objects.link(heavy)
        subdiv = heavy.modifiers.new("Subdivision", 'SUBSURF')
        subdiv.levels = MAX_SUBDIVISION_LEVELS
        subdiv.subdivision_type = 'SIMPLE'
        base_faces = len(heavy_mesh.polygons)
        assert base_faces * 4 < MAX_EVALUATED_VERTICES < base_faces * 4 ** (subdiv.levels + 1)
        refused("counts_evaluated_collider_faces", add, code="LIMIT_EXCEEDED", words="FLESH collider BVHs")
        check("refusals_leave_no_live_flesh", "Flesh" not in body.modifiers)

        # Reviews of 46484ba7a97 (MUST 2), a4ea29ae04e (MUST) and d8a439be85a: a still collider's bounded,
        # self-contained stack (an asymmetric half chair mirrored about its own origin, then a two-segment Bevel) that
        # presses into the body is charged both factors and admitted through the typed route; the stage evaluates the
        # same world-space triangles the live collider shows; the commit keeps the named collection, and the body is
        # observed again; a Bevel past the topology budget is refused before any stage.
        from angelo_agent.action_budget import bevel_factor, flesh_collider_work
        beveled = bpy.data.collections.new("Beveled Colliders")
        live.children.link(beveled)
        chair_mesh = bpy.data.meshes.new("Half Chair")
        bm = bmesh.new()
        bmesh.ops.create_cube(bm, size=0.3)
        bmesh.ops.translate(bm, vec=(0.16, 0.0, 0.0), verts=bm.verts)   # The +X half; Mirror makes the other.
        bm.verts.ensure_lookup_table()
        bm.verts[0].co.y += 0.08   # Asymmetric in Y and Z: a misplaced or unmirrored copy cannot match.
        bm.verts[1].co.z -= 0.05
        bm.to_mesh(chair_mesh)
        bm.free()
        chair = bpy.data.objects.new("Half Chair", chair_mesh)
        chair.location = (0.0, 0.25, 0.92)   # Presses into the top of the unit body.
        beveled.objects.link(chair)
        mirror = chair.modifiers.new("Mirror", 'MIRROR')
        mirror.use_axis = (True, False, False)
        bevel = chair.modifiers.new("Bevel", 'BEVEL')
        bevel.segments, bevel.width = 2, 0.02
        window.view_layer.update()

        def world_triangles(obj, depsgraph=None):
            depsgraph = depsgraph or bpy.context.evaluated_depsgraph_get()
            evaluated = obj.evaluated_get(depsgraph)
            mesh = evaluated.to_mesh()
            mesh.calc_loop_triangles()
            co = np.empty(len(mesh.vertices) * 3)
            mesh.vertices.foreach_get("co", co)
            tris = np.empty(len(mesh.loop_triangles) * 3, dtype=np.int64)
            mesh.loop_triangles.foreach_get("vertices", tris)
            matrix = np.array(evaluated.matrix_world)
            evaluated.to_mesh_clear()
            co = co.reshape(-1, 3) @ matrix[:3, :3].T + matrix[:3, 3]
            return co[tris.reshape(-1, 3)]

        live_triangles = world_triangles(chair)
        job, ready = begin(modifier(colliders=beveled.name))
        check("admits_a_mirrored_and_beveled_collider", ready.get("ready_to_commit"), ready)
        with native.job_context(job.id) as stage:
            staged_chair, = stage.objects[body_handle].modifiers["Flesh"].collection.objects
            staged = world_triangles(staged_chair, stage.view_layer.depsgraph)
            check("staged_collider_is_the_live_surface_in_world_space",
                  staged_chair != chair and staged.shape == live_triangles.shape
                  and len(live_triangles) > 2 * len(chair_mesh.polygons)
                  and np.allclose(staged, live_triangles, atol=1e-6), [staged.shape, live_triangles.shape])
        check("mirrored_and_beveled_collider_commits", commit(job) == {"FINISHED"}, observed.get(job.id))
        check("commit_keeps_the_named_collection", body.modifiers["Flesh"].collection == beveled
              and set(beveled.objects) == {chair} and no_stages())
        try:
            observed_again, refusal = queries.object_revision(window, body), None
        except Exception as error:   # noqa: BLE001  The check reports any refusal to observe.
            observed_again, refusal = None, repr(error)
        check("body_is_observed_again_with_the_stack", refusal is None and bool(observed_again), refusal)
        job, ready = begin({"kind": "modifier_remove", "target": body_handle, "parameters": {"modifier": "Flesh"}})
        assert ready.get("ready_to_commit"), ready
        assert commit(job) == {"FINISHED"}, job.result

        # Each admitted collider type's charge covers the mesh Blender evaluates (review of d8a439be85a, SHOULD).
        bench = bpy.data.collections.new("Charge Bench")   # Linked to no scene the body reads.
        window.scene.collection.children.link(bench)

        def bench_object(name, shape="cube"):
            mesh = bpy.data.meshes.new(name)
            bm = bmesh.new()
            if shape == "cube":
                bmesh.ops.create_cube(bm, size=0.2)
            elif shape in ("ring", "long_ring"):   # An edge loop a Screw revolves (the review's has 300 edges).
                bmesh.ops.create_circle(bm, cap_ends=False, segments=32 if shape == "ring" else 300, radius=0.1)
            elif shape == "cylinder":   # A capped 32-sided cylinder: two 32-gons Triangulate fans out.
                bmesh.ops.create_cone(bm, cap_ends=True, segments=32, radius1=0.1, radius2=0.1, depth=0.2)
            elif shape == "chain":   # A skin skeleton: four vertices, three edges.
                verts = [bm.verts.new((0.0, 0.0, 0.1 * i)) for i in range(4)]
                for a, b in zip(verts, verts[1:]):
                    bm.edges.new((a, b))
            else:   # A concave comb crossing x = 0 four times: a bisect splits it more than once.
                points = [(-1, 0), (1, 0), (1, 1), (-0.5, 1), (-0.5, 2), (1, 2), (1, 3), (-1, 3)]
                bm.faces.new([bm.verts.new((x * 0.1, y * 0.1, 0.0)) for x, y in points])
            bm.to_mesh(mesh)
            bm.free()
            obj = bpy.data.objects.new(name, mesh)
            obj.location.x = 6.0
            bench.objects.link(obj)
            return obj

        def configure(obj, kind, **values):
            mod = obj.modifiers.new(kind.title(), kind)
            for key, value in values.items():
                setattr(mod, key, value)
            return mod

        cases = {
            "subdivision": [("SUBSURF", {"levels": 2, "render_levels": 2})],
            "mirror_two_axes": [("MIRROR", {"use_axis": (True, True, False)})],
            "mirror_bisect_concave": [("MIRROR", {"use_axis": (True, False, False),
                                                  "use_bisect_axis": (True, False, False)})],
            "solidify": [("SOLIDIFY", {"thickness": 0.02})],
            "bevel_three": [("BEVEL", {"segments": 3, "width": 0.02})],
            "bevel_custom": [("BEVEL", {"segments": 4, "width": 0.02, "profile_type": 'CUSTOM'})],
            "array_five": [("ARRAY", {"count": 5})],
            "smooth": [("SMOOTH", {"iterations": 3})],
            "mirror_bevel_array": [("MIRROR", {"use_axis": (True, False, False)}),
                                   ("BEVEL", {"segments": 2, "width": 0.01}), ("ARRAY", {"count": 3})],
            # Option A step 2 (review of d8a439be85a, MUSTs 3-4): the kinds charged from Blender's output counts.
            "screw_ring": [("SCREW", {"steps": 24, "render_steps": 24, "iterations": 2})],
            "triangulate_cylinder": [("TRIANGULATE", {})],
            "wireframe_kept": [("WIREFRAME", {"use_replace": False})],
            "edge_split": [("EDGE_SPLIT", {"split_angle": 0.1})],
            "solidify_complex": [("SOLIDIFY", {"solidify_mode": 'NON_MANIFOLD', "thickness": 0.02})],
            "skin_chain": [("SKIN", {})],
            "remesh_voxel_first": [("REMESH", {"mode": 'VOXEL', "voxel_size": 0.02})],
            "remesh_octree_first": [("REMESH", {"mode": 'SHARP', "octree_depth": 4})],
            "wave": [("WAVE", {})],
        }
        shapes = {"concave": "comb", "screw": "ring", "triangulate": "cylinder", "skin": "chain"}
        charges = {}
        for name, stack in cases.items():
            obj = bench_object("Bench " + name, next((shape for key, shape in shapes.items() if key in name), "cube"))
            for kind, values in stack:
                configure(obj, kind, **values)
            window.view_layer.update()
            charged = flesh_collider_work([obj])[0]
            evaluated = flesh_collider_work([obj], bpy.context.evaluated_depsgraph_get())[0]
            charges[name] = (charged, evaluated)
            bench.objects.unlink(obj)
        check("each_admitted_type_is_charged_at_least_what_blender_builds",
              all(evaluated <= charged for charged, evaluated in charges.values()), charges)
        bpy.ops.surface.primitive_nurbs_surface_surface_add(location=(6.0, 2.0, 0.0))
        sheet = bpy.context.view_layer.objects.active
        for owner in list(sheet.users_collection):
            owner.objects.unlink(sheet)
        bench.objects.link(sheet)
        window.view_layer.update()
        try:
            surface_charge = (flesh_collider_work([sheet])[0],
                              flesh_collider_work([sheet], bpy.context.evaluated_depsgraph_get())[0])
        except Exception as error:   # noqa: BLE001  A surface built by data must still be charged.
            surface_charge = (None, repr(error))
        check("a_surface_is_charged_at_least_what_blender_builds",
              surface_charge[0] is not None and surface_charge[1] <= surface_charge[0], surface_charge)
        bench.objects.unlink(sheet)

        def over_budget(name, shape, kind, **values):   # The review's own cases: refused before evaluation.
            obj = bench_object(name, shape)
            configure(obj, kind, **values)
            try:
                flesh_collider_work([obj])
                code = None
            except Exception as error:   # noqa: BLE001
                code = getattr(error, "code", repr(error))
            bench.objects.unlink(obj)
            return code

        check("refuses_a_dense_screw_before_evaluation",
              over_budget("Dense Screw", "long_ring", 'SCREW', steps=512, render_steps=512) == "LIMIT_EXCEEDED")
        tiny = bench_object("Tiny Voxels")
        bench.objects.unlink(tiny)
        tiny.scale = (0.1, 0.1, 0.1)
        configure(tiny, 'REMESH', mode='VOXEL', voxel_size=0.0005)
        try:
            flesh_collider_work([tiny])
            tiny_code = None
        except Exception as error:   # noqa: BLE001
            tiny_code = getattr(error, "code", repr(error))
        check("refuses_a_fine_voxel_remesh_in_local_space", tiny_code == "LIMIT_EXCEEDED", tiny_code)

        # Inputs the private copy cannot reproduce or bound are refused through the typed route with a reason.
        out_of_scope = bpy.data.collections.new("Out of Scope Colliders")
        live.children.link(out_of_scope)
        pivot = bpy.data.objects.new("Pivot", None)
        pivot.location = (5.0, 0.0, 0.0)
        live.objects.link(pivot)

        def refuse_collider(name, setup, words):
            obj = bench_object(name)
            bench.objects.unlink(obj)
            out_of_scope.objects.link(obj)
            setup(obj)
            window.view_layer.update()
            refused("refuses_" + name, modifier(colliders=out_of_scope.name), code="UNSUPPORTED", words=words)
            out_of_scope.objects.unlink(obj)

        refuse_collider("multires_collider", lambda obj: configure(obj, 'MULTIRES'), "sculpt displacement")
        refuse_collider("remesh_after_displace", lambda obj: (configure(obj, 'DISPLACE'), configure(obj, 'REMESH')),
                        "Remesh after other modifiers")
        cap = bench_object("Cap")   # A mesh in the scene (bench), as an Array cap must be.
        refuse_collider("array_caps", lambda obj: setattr(configure(obj, 'ARRAY', count=2), "start_cap", cap),
                        "Array caps")
        for kind, data in (('FONT', bpy.data.curves.new("Sign", 'FONT')), ('META', bpy.data.metaballs.new("Blob"))):
            odd = bpy.data.objects.new(kind.title(), data)
            out_of_scope.objects.link(odd)
            refused("refuses_%s_collider" % kind.lower(), modifier(colliders=out_of_scope.name), code="UNSUPPORTED",
                    words="only meshes, curves and surfaces")
            out_of_scope.objects.unlink(odd)
        check("out_of_scope_refusals_leave_no_live_flesh", "Flesh" not in body.modifiers)

        # Option A (review of d8a439be85a, MUSTs 1-2): what a still collider reads besides itself (a Mirror's displaced
        # pivot, an Array's offset Empty) is staged as a private copy and relinked; the stage shows the live
        # world-space triangles; moving the pivot after an accepted preview refuses at commit. A modifier-free
        # beveled Curve is a collider too, evaluated as the mesh it becomes.
        pivoted = bpy.data.collections.new("Pivoted Colliders")
        live.children.link(pivoted)
        pivot.location, pivot.rotation_euler = (0.35, 0.3, 0.9), (0.0, 0.0, 0.4)
        offset = bpy.data.objects.new("Offset", None)
        offset.location = (0.2, 0.0, 0.0)
        live.objects.link(offset)
        mirrored = bench_object("Mirrored About Pivot")
        bench.objects.unlink(mirrored)
        pivoted.objects.link(mirrored)
        mirrored.location = (0.6, 0.1, 0.8)
        mirrored.data.vertices[0].co.z += 0.05   # Asymmetric: a mirror about the wrong pivot cannot match.
        configure(mirrored, 'MIRROR', mirror_object=pivot)
        arrayed = bench_object("Arrayed By Offset")
        bench.objects.unlink(arrayed)
        pivoted.objects.link(arrayed)
        arrayed.location = (-0.6, 0.0, 0.8)
        configure(arrayed, 'ARRAY', count=3, use_relative_offset=False, use_object_offset=True, offset_object=offset)
        rail = bpy.data.curves.new("Rail", 'CURVE')
        rail.dimensions, rail.bevel_depth, rail.bevel_resolution = '3D', 0.03, 2
        spline = rail.splines.new('POLY')
        spline.points.add(2)
        for point, co in zip(spline.points, ((-0.3, -0.6, 0.85, 1.0), (0.0, -0.7, 0.9, 1.0), (0.3, -0.6, 0.85, 1.0))):
            point.co = co
        rail_object = bpy.data.objects.new("Rail", rail)
        pivoted.objects.link(rail_object)
        window.view_layer.update()
        from angelo_agent.stage_links import REFERENCE
        live_shapes = {obj.session_uid: (obj.name, world_triangles(obj)) for obj in pivoted.objects}
        job, ready = begin(modifier(colliders=pivoted.name))
        check("admits_pivot_offset_and_curve_colliders", ready.get("ready_to_commit"), ready)
        parity, relinked = {"admitted": False}, False
        if ready.get("ready_to_commit"):   # A refusal is recorded above; the cases after this still run.
            with native.job_context(job.id) as stage:
                staged = {obj.get(REFERENCE): obj for obj in stage.objects[body_handle].modifiers["Flesh"].collection.objects}
                parity = {}
                for uid, (name, triangles) in live_shapes.items():
                    copy = staged.get(uid)
                    shape = world_triangles(copy, stage.view_layer.depsgraph) if copy is not None else None
                    parity[name] = (shape is not None and shape.shape == triangles.shape
                                    and len(triangles) > 0 and bool(np.allclose(shape, triangles, atol=1e-5)))
                staged_mirror, staged_array = staged[mirrored.session_uid], staged[arrayed.session_uid]
                relinked = (staged_mirror.modifiers["Mirror"].mirror_object not in (None, pivot)
                            and staged_array.modifiers["Array"].offset_object not in (None, offset))
            job.cancel()
        check("staged_dependencies_are_private_copies", relinked)
        check("pivot_offset_and_curve_colliders_match_the_live_world_triangles", all(parity.values()), parity)
        _, preview = begin(modifier(colliders=pivoted.name), mode="PREVIEW")
        moved = None
        if preview.get("status") == "preview":
            accept = native.begin(window, "angelo_accept_preview", {"preview_id": preview["preview_id"]})
            if settle(accept).get("ready_to_commit"):
                pivot.location.x += 0.1
                window.view_layer.update()
                moved = [sorted(commit(accept)), accept.result.get("error_code")]   # JSON: no sets in a detail.
        check("refuses_commit_after_the_pivot_moves", moved == [["CANCELLED"], "STALE_DEPENDENCY"]
              and "Flesh" not in body.modifiers and no_stages(), [moved, preview.get("error")])

        # Option A step 3 (Opus collider review B2-B4, B10): what a collider's evaluation reads, its parent chain,
        # constraint targets and deform targets, is copied with it; a collider linked from a library is read as
        # Blender shows it. Each matches the live world-space triangles; a moved parent after preview refuses commit.
        reading = bpy.data.collections.new("Reading Colliders")
        live.children.link(reading)
        chair_root = bpy.data.objects.new("Chair Root", None)
        chair_root.location, chair_root.rotation_euler = (0.0, -0.4, 0.85), (0.0, 0.3, 0.2)
        reading.objects.link(chair_root)   # An Empty member: no surface of its own.
        seat = bench_object("Seat")
        bench.objects.unlink(seat)
        reading.objects.link(seat)
        seat.parent, seat.location = chair_root, (0.1, 0.0, 0.0)
        followed = bpy.data.objects.new("Followed", None)
        followed.location = (0.4, 0.4, 0.9)
        live.objects.link(followed)
        follower = bench_object("Follower")
        bench.objects.unlink(follower)
        reading.objects.link(follower)
        follower.constraints.new('COPY_LOCATION').target = followed
        wrapped = bench_object("Wrapped")
        bench.objects.unlink(wrapped)
        reading.objects.link(wrapped)
        wrapped.location = (-0.4, 0.4, 0.9)
        surface_target = bench_object("Wrap Target")   # In the scene (bench), not a collider.
        surface_target.location = (-0.4, 0.4, 0.95)
        configure(wrapped, 'SHRINKWRAP', target=surface_target)
        cage_data = bpy.data.lattices.new("Cage")
        cage = bpy.data.objects.new("Cage", cage_data)
        cage.location, cage.scale = (0.4, -0.4, 0.9), (0.4, 0.4, 0.4)
        live.objects.link(cage)
        caged = bench_object("Caged")
        bench.objects.unlink(caged)
        reading.objects.link(caged)
        caged.location = (0.4, -0.4, 0.9)
        configure(caged, 'LATTICE', object=cage)
        library_path = Path(tempfile.mkdtemp()) / "props.blend"
        shelf = bench_object("Linked Shelf")
        bench.objects.unlink(shelf)
        bpy.data.libraries.write(str(library_path), {shelf})
        with bpy.data.libraries.load(str(library_path), link=True) as (_library_from, library_to):
            library_to.objects = ["Linked Shelf"]
        linked = library_to.objects[0]
        linked_ok = linked is not None and linked.library is not None
        if linked_ok:
            reading.objects.link(linked)
        window.view_layer.update()
        from angelo_agent.stage_links import REFERENCE
        surfaces = [obj for obj in reading.objects if obj.type == 'MESH']
        live_shapes = {obj.session_uid: (obj.name, world_triangles(obj)) for obj in surfaces}
        job, ready = begin(modifier(colliders=reading.name))
        check("admits_parented_constrained_deformed_and_linked_colliders", ready.get("ready_to_commit") and linked_ok,
              [ready, linked_ok])
        parity = {"admitted": False}
        if ready.get("ready_to_commit"):
            with native.job_context(job.id) as stage:
                staged = {obj.get(REFERENCE): obj for obj in stage.objects[body_handle].modifiers["Flesh"].collection.objects}
                parity = {}
                for uid, (name, triangles) in live_shapes.items():
                    copy = staged.get(uid)
                    shape = world_triangles(copy, stage.view_layer.depsgraph) if copy is not None else None
                    parity[name] = (shape is not None and shape.shape == triangles.shape and len(triangles) > 0
                                    and bool(np.allclose(shape, triangles, atol=1e-5)))
            job.cancel()
        check("reading_colliders_match_the_live_world_triangles", all(parity.values()), parity)
        _, preview = begin(modifier(colliders=reading.name), mode="PREVIEW")
        moved = None
        if preview.get("status") == "preview":
            accept = native.begin(window, "angelo_accept_preview", {"preview_id": preview["preview_id"]})
            if settle(accept).get("ready_to_commit"):
                chair_root.location.z += 0.05
                window.view_layer.update()
                moved = [sorted(commit(accept)), accept.result.get("error_code")]
        check("refuses_commit_after_a_colliders_parent_moves", moved == [["CANCELLED"], "STALE_DEPENDENCY"]
              and "Flesh" not in body.modifiers and no_stages(), [moved, preview.get("error")])

        dense_mesh = bpy.data.meshes.new("Dense Chair")
        bm = bmesh.new()
        bmesh.ops.create_grid(bm, x_segments=48, y_segments=48)
        bm.to_mesh(dense_mesh)
        bm.free()
        dense = bpy.data.objects.new("Dense Chair", dense_mesh)
        dense.location.x = -3.0
        beveled.objects.link(dense)
        dense_bevel = dense.modifiers.new("Bevel", 'BEVEL')
        dense_bevel.segments = 8
        assert 4 * len(dense_mesh.polygons) < MAX_EVALUATED_VERTICES < 4 * len(dense_mesh.polygons) * bevel_factor(8)
        refused("refuses_a_beveled_collider_over_budget", modifier(colliders=beveled.name), code="LIMIT_EXCEEDED",
                words="FLESH collider BVHs")
        check("bevel_refusal_leaves_no_live_flesh", "Flesh" not in body.modifiers)


def card_collection_case():
    reset()
    from angelo_agent import flesh_body, native_programs as native, scene_queries as queries
    from program_qa_helpers import no_stages

    window = bpy.context.window
    master = window.scene.collection
    body = bent_tube("Card Body")
    rig = body.modifiers["Armature"].object
    ball = sphere(master, "Card Collider", 0.08)
    ball.location = (0.12, 0.0, -0.25)

    def setup():
        assert bpy.ops.angelo.flesh(body=body.name, colliders=json.dumps([ball.name]), card=False) == {"FINISHED"}
        window.view_layer.update()
        return flesh_body.flesh_modifier(body)

    flesh = setup()
    private = flesh.collection
    check("card_setup_makes_owned_unlinked_collection", flesh_body.owns(body, private) and private not in master.children[:])
    child = bpy.data.collections.new("Nested Private Colliders")
    private.children.link(child)
    child.objects.link(ball)
    private.objects.unlink(ball)
    target = queries.object_handle(body)
    configure = partial(flesh_operation, target, "modifier_configure", name=flesh.name)
    remove = {"kind": "modifier_remove", "target": target, "parameters": {"modifier": flesh.name}}

    def revisions():
        current = queries.object_revision(window, body)
        for coverage in ("PAGE", "SCENE"):
            found, = queries.execute(window, "angelo_scene_search", {"types": ["MESH"], "query": body.name,
                                                                     "coverage": coverage})["objects"]
            assert found["object_revision"] == current, (coverage, found)
        return current

    with typed_programs(window, body, reads=[rig]) as (begin, commit):
        job, ready = begin(configure(strength=0.5))
        assert ready.get("ready_to_commit"), ready
        with native.job_context(job.id) as stage:
            staged_collection = stage.objects[target].modifiers[flesh.name].collection
            staged_ball, = staged_collection.objects
            check("card_colliders_are_private_stage_meshes", staged_collection != private and staged_ball != ball
                  and staged_ball in stage.scene.objects[:])
        assert commit(job) == {"FINISHED"}, job.result
        check("card_collection_can_be_configured", flesh.collection == private and flesh_body.owns(body, private)
              and flesh.strength == 0.5 and set(child.objects) == {ball} and no_stages())

        bpy.ops.object.select_all(action='DESELECT')
        ball.select_set(True)
        window.view_layer.objects.active = ball
        before = revisions()
        _, preview = begin(configure(strength=0.25), mode="PREVIEW")
        assert preview.get("status") == "preview", preview
        accept = native.begin(window, "angelo_accept_preview", {"preview_id": preview["preview_id"]})
        assert settle(accept).get("ready_to_commit"), accept.result
        assert bpy.ops.object.delete(use_global=False) == {"FINISHED"}
        window.view_layer.update()
        check("delete_only_removes_scene_membership", set(child.objects) == {ball} and ball not in window.scene.objects[:])
        check("delete_changes_exact_flesh_revision", revisions() != before)
        check("refuses_card_preview_after_delete", commit(accept) == {"CANCELLED"}
              and accept.result.get("error_code") == "STALE_DEPENDENCY" and flesh.strength == 0.5 and no_stages(),
              accept.result)

        after_delete = revisions()
        unrelated = ball.modifiers.new("Off-scene Array", 'ARRAY')
        check("off_scene_geometry_is_outside_flesh_revision", revisions() == after_delete)
        job, ready = begin(configure(collider_influence=0.5))
        assert ready.get("ready_to_commit"), ready
        with native.job_context(job.id) as stage:
            check("deleted_collider_is_absent_from_stage", not stage.objects[target].modifiers[flesh.name].collection.objects)
        assert commit(job) == {"FINISHED"}, job.result
        ball.modifiers.remove(unrelated)

        job, ready = begin(configure(colliders=None))
        assert ready.get("ready_to_commit"), ready
        assert commit(job) == {"FINISHED"}, job.result
        check("card_collection_clears_with_null", flesh.collection is None and no_stages())

        last = tuple(mod.name for mod in body.modifiers)
        assert last[-1] == flesh.name and not flesh.use_pin_to_last
        before_pin = revisions()
        flesh.use_pin_to_last = True
        check("pin_to_last_changes_collider_free_revision", revisions() != before_pin
              and tuple(mod.name for mod in body.modifiers) == last)

        master.objects.link(ball)
        restored = setup().collection
        assert flesh_body.owns(body, restored)
        restored.use_fake_user = True  # A second user makes the unattached collection ineligible to bind.
        refused, result = begin(configure(strength=0.25))
        check("an_unowned_unlinked_collection_cannot_be_retained", result.get("error_code") == "VALIDATION" and no_stages(), result)
        if not refused.closed:
            refused.cancel()
        job, ready = begin(remove)
        assert ready.get("ready_to_commit"), ready
        assert commit(job) == {"FINISHED"}, job.result
        check("remove_detaches_unbound_card_collection", flesh_body.flesh_modifier(body) is None
              and set(restored.objects) == {ball} and no_stages())


def leading_detach_case():
    reset()
    from angelo_agent import native_programs as native, scene_queries as queries
    from program_qa_helpers import no_stages

    window = bpy.context.window
    body = bent_tube("Detach Body")
    rig = body.modifiers["Armature"].object
    prop = sphere(window.scene.collection, "Parented Prop", 0.08)
    prop.location = (0.12, 0.0, -0.25)
    prop.parent = body
    assert bpy.ops.angelo.flesh(body=body.name, colliders=json.dumps([prop.name]), card=False) == {"FINISHED"}
    flesh, = [mod for mod in body.modifiers if mod.type == "FLESH"]
    private = flesh.collection
    assert private is not None and set(private.objects) == {prop} and prop.parent_type == "OBJECT"
    first = body.modifiers.new("Joint Flesh", "FLESH")
    if body.modifiers.find(first.name) > body.modifiers.find(flesh.name):
        body.modifiers.move(body.modifiers.find(first.name), body.modifiers.find(flesh.name))
    subdiv = body.modifiers.new("After Flesh", "SUBSURF")
    subdiv.levels = subdiv.render_levels = 1
    assert list(body.modifiers)[1:] == [first, flesh, subdiv]
    render = window.scene.render
    render.simplify_subdivision, render.use_simplify = 0, True
    target, name = queries.object_handle(body), flesh.name
    configure = partial(flesh_operation, target, "modifier_configure", name=name)
    clear = configure(colliders=None)
    remove = {"kind": "modifier_remove", "target": target, "parameters": {"modifier": name}}

    def detach_write():
        window.view_layer.update()
        observation = queries.execute(window, "angelo_scene_object", {"object": target, "sections": ["MODIFIERS"]})
        assert observation["object_revision"] is None and "nested_dependency_configuration" in observation["revision_limitations"]
        proof = observation["flesh_detach"]
        assert proof["modifiers"] == [name], proof
        return {key: proof[key] for key in ("handle", "revision")}

    with typed_programs(window, body, reads=[rig]) as (begin, commit):
        prop.parent = None
        window.view_layer.update()
        job, ready = begin(configure(strength=0.75))
        assert ready.get("ready_to_commit"), ready
        check("second_flesh_retains_its_card_collection", commit(job) == {"FINISHED"}
              and flesh.collection == private and flesh.strength == 0.75 and first.collection is None and no_stages())

        prop.parent = body
        write = detach_write()
        _, result = begin(configure(strength=0.25), clear, write=write)
        check("scoped_revision_requires_leading_detach", result.get("error_code") == "UNSUPPORTED"
              and "nested_dependency_configuration" in result.get("error", "") and no_stages(), result)
        _, preview = begin(clear, mode="PREVIEW", write=write)
        assert preview.get("status") == "preview", preview
        with native.preview_context(preview["preview_id"], window=window) as stage:
            clone = stage.objects[target]
            check("leading_clear_stages_simplified_body", clone.modifiers[name].collection is None
                  and len(positions(clone, stage.view_layer.depsgraph)) == len(body.data.vertices))
        accept = native.begin(window, "angelo_accept_preview", {"preview_id": preview["preview_id"]})
        assert settle(accept).get("ready_to_commit"), accept.result
        render.simplify_subdivision = 1
        check("refuses_leading_clear_after_simplify_change", commit(accept) == {"CANCELLED"}
              and accept.result.get("error_code") == "STALE_DEPENDENCY" and flesh.collection == private and no_stages(),
              accept.result)
        job, ready = begin(clear, write=detach_write())
        assert ready.get("ready_to_commit"), ready
        prop.data.vertices[0].co.x += 0.01
        prop.data.update()
        check("leading_clear_detaches_parented_prop", commit(job) == {"FINISHED"}
              and flesh.collection is None and set(private.objects) == {prop} and prop.parent == body and no_stages())

        before = queries.object_revision(window, body)
        _, preview = begin(configure(strength=0.25), mode="PREVIEW")
        assert preview.get("status") == "preview", preview
        accept = native.begin(window, "angelo_accept_preview", {"preview_id": preview["preview_id"]})
        assert settle(accept).get("ready_to_commit"), accept.result
        body.add_rest_position_attribute = not body.add_rest_position_attribute
        changed = queries.object_revision(window, body) != before
        status = commit(accept)
        check("refuses_preview_after_add_rest_position_toggle", changed
              and status == {"CANCELLED"} and accept.result.get("error_code") == "STALE_REVISION"
              and flesh.strength == 0.75 and no_stages(), accept.result)

        flesh.collection = private
        job, ready = begin(remove, write=detach_write())
        assert ready.get("ready_to_commit"), ready
        check("leading_remove_detaches_parented_prop", commit(job) == {"FINISHED"}
              and name not in body.modifiers and first in list(body.modifiers) and set(private.objects) == {prop} and no_stages())


def ordinary_program_case():
    """Any typed program on a body whose Flesh holds a colliders collection: the body's revision is exact (the
    collection by identity, its recursive members and their geometry as dependencies), never "Exact program revision
    unavailable ... modifier:FLESH" (R1/R2's earlier Flesh read the pointer as an unknown foreign ID). A direct member,
    held out: a nested collection, and an empty one."""
    reset()
    from angelo_agent import scene_queries as queries
    from program_qa_helpers import no_stages
    window = bpy.context.window
    live = window.scene.collection
    for label in ("direct", "nested", "empty"):
        body = sphere(live, "Body " + label, 1.0)
        colliders = bpy.data.collections.new("Contact " + label)
        live.children.link(colliders)
        if label == "direct":
            ball = sphere(colliders, "Ball " + label, 0.4)
        elif label == "nested":
            child = bpy.data.collections.new("Nested " + label)
            colliders.children.link(child)
            ball = sphere(child, "Ball " + label, 0.4)
        else:
            ball = None
        if ball is not None:
            ball.location.z = 1.15
        flesh = body.modifiers.new("Flesh", 'FLESH')
        flesh.collection = colliders
        window.view_layer.update()
        try:
            revision = queries.object_revision(window, body)
            refused = None
        except Exception as error:   # The refusal the earlier Flesh gave: recorded, the check fails.
            revision, refused = None, str(error)
        with typed_programs(window, body) as (begin, commit):
            move = {"kind": "transform", "target": queries.object_handle(body), "parameters": {"location": [0.5, 0, 0]}}
            job, ready = begin(move)
            status = commit(job) if ready.get("ready_to_commit") else None
        check("ordinary_program_on_flesh_body_" + label, revision is not None and status == {"FINISHED"}
              and abs(body.location.x - 0.5) < 1e-6 and flesh.collection == colliders and no_stages(),
              [refused, ready.get("error"), ready.get("error_code")])


def first_add_fence_case():
    """Add Rest Position is in every mesh's revision, so a program adding the first Flesh is fenced against it
    (Blender's generated rest_position would replace a stored one in what the new modifier reads): on a mesh with no
    modifiers (the native fast capture) and on an armature-deformed one (the exact capture). The flag changes between
    the preview's observation and its binding; the revision must change and the commit be refused."""
    reset()
    from angelo_agent import native_programs as native, scene_queries as queries
    from program_qa_helpers import no_stages
    window = bpy.context.window
    live = window.scene.collection
    contact = bpy.data.collections.new("Fence Contact")
    live.children.link(contact)
    ball = sphere(contact, "Fence Ball", 0.3)
    ball.location.z = 1.1
    plain_body = sphere(live, "Plain Body", 1.0)
    rigged_body = bent_tube("Rigged Body")
    rig = bpy.data.objects[rigged_body.name + " Rig"]
    window.view_layer.update()
    for label, body, reads in (("native_capture", plain_body, ()), ("exact_capture", rigged_body, [rig])):
        with typed_programs(window, body, reads=reads) as (begin, commit):
            before = queries.object_revision(window, body)
            _, preview = begin(flesh_operation(queries.object_handle(body), colliders=contact.name), mode="PREVIEW")
            assert preview.get("status") == "preview", preview
            accept = native.begin(window, "angelo_accept_preview", {"preview_id": preview["preview_id"]})
            assert settle(accept).get("ready_to_commit"), accept.result
            body.add_rest_position_attribute = not body.add_rest_position_attribute
            changed = queries.object_revision(window, body) != before
            status = commit(accept)
            check("first_add_fenced_against_add_rest_position_" + label, changed and status == {"CANCELLED"}
                  and accept.result.get("error_code") in {"STALE_REVISION", "STALE_DEPENDENCY"}
                  and "Flesh" not in body.modifiers and no_stages(), [changed, accept.result])


def main():
    try:
        unmeasured_case()
        typed_case()
        card_collection_case()
        leading_detach_case()
        first_add_fence_case()
        ordinary_program_case()
        report["success"] = bool(checks) and all(checks.values())
    except Exception:
        report["error"] = traceback.format_exc()
    (OUT / "results.json").write_text(json.dumps(report, indent=1))
    print("FLESH_AGENT_RESULTS", json.dumps({"success": report["success"],
                                             "failed": [k for k, v in checks.items() if not v],
                                             "error": report.get("error")}), flush=True)


main()
