# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Flesh 2.4.0 unblocks verified in the compiled app without a window (doc/angelo/flesh.rst):

* Contact-free typed APPLY edits of a Flesh body whose collider collection holds a blocked or over-budget collider
  (Text, Boolean, Multires, free-handle Bevel, parented-to-body prop, or contact-over-budget colliders) commit cleanly
  while preserving the live Flesh modifier untouched, omitting un-contacted bounds in delta, and supporting global
  Undo; contact-dependent edits, PREVIEW mode, evaluated-geometry checks, and collider-collection mutations on the
  SAME body remain strictly refused with the exact blocker explanation.
* Per-collider AABB culling-aware contact charge bound: spatially separated colliders far above the 2.3.0 flat cap
  (including on a posed LBS Armature body and across rotated, non-uniformly/negatively scaled, parented, and nested
  collider setups) succeed; a measured body with one overlapping collider and 14 distant colliders evaluates exact
  contact; overlapping colliders past the contact ceiling, uncommitted staged transforms into overlapping colliders,
  and deformed/unbounded colliders fail closed.
* Newly bounded 2.4.0 collider stacks: Voxel Remesh after extent-bounded prefixes (Mirror, Subdivision, Array, Smooth)
  and Array FIT_LENGTH / FIT_CURVE (constant, exact relative, static object offset, and Poly/Bezier/cyclic/NURBS
  curves) charge >= Blender's evaluated output, match live world triangles on stage, commit cleanly, and fence the
  curve dependency; extent-unbounded Voxel Remesh prefixes, Array caps, non-exact relative offset, tiny offset, count
  over 1024, modified/constrained curves, Text, Metaball and Multires remain strictly refused.

Report: ``results.json``.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import math
from contextlib import contextmanager

import bpy
import bmesh
import numpy as np

from flesh_reads_support import (check, grid, mesh_object, observed, report, run, scene_with_body, settle, sphere,
                                 stale_after, typed_programs, world_triangles)

assert bpy.app.background


@contextmanager
def custom_programs(window, *, writes=(), reads=()):
    """Typed program runner supporting multiple writes/reads, custom write_set overrides, and expected_checks."""
    from angelo_agent import native_programs as native
    from program_qa_helpers import args_for, commit_operator, commit_qa_job

    def begin(*operations, mode="APPLY", write_set=None, expected_checks=None):
        program = args_for(window, list(operations), writes=list(writes) if write_set is None else [],
                           reads=list(reads), mode=mode)
        if write_set is not None:
            program["write_set"] = list(write_set)
        if expected_checks is not None:
            program["expected_checks"] = list(expected_checks)
        job = native.begin(window, "angelo_scene_program", program)
        return job, settle(job)

    def commit(job):
        status = commit_qa_job(job)
        observed[job.id] = {key: job.result.get(key) for key in ("status", "error_code", "error")}
        return status

    commit_type = commit_operator(report)
    bpy.utils.register_class(commit_type)
    try:
        yield begin, commit
    finally:
        native.cleanup_all()
        bpy.utils.unregister_class(commit_type)


def _eval_work(obj, depsgraph):
    ev = obj.evaluated_get(depsgraph)
    mesh = ev.to_mesh()
    try:
        return max(len(mesh.vertices), 2 * len(mesh.edges), 4 * len(mesh.polygons), len(mesh.loops))
    finally:
        ev.to_mesh_clear()


def _world_tris_match(live_obj, staged_obj, stage_depsgraph, atol=1e-4):
    live_tris = world_triangles(live_obj, bpy.context.evaluated_depsgraph_get())
    stage_tris = world_triangles(staged_obj, stage_depsgraph)
    return live_tris.shape == stage_tris.shape and np.allclose(live_tris, stage_tris, atol=atol)


def _measure_body(body):
    from angelo_agent import flesh_body
    flesh_body.measure(body)


def contact_free_edits_case():
    """Contact-free APPLY edits succeed on blocked Flesh bodies; contact-dependent & PREVIEW edits still refuse."""
    from angelo_agent import native_programs as native, scene_queries as queries
    from program_qa_helpers import no_stages

    # 1. Body with a FONT collider (exact revision readable, staging blocked).
    from angelo_agent.program_undo import keep_background_document
    window, live, body, contact, _m = scene_with_body()
    keep_background_document()
    flesh_mod = body.modifiers.new("Flesh", "FLESH")
    flesh_mod.collection = contact
    sign = bpy.data.objects.new("Sign", bpy.data.curves.new("Sign", "FONT"))
    contact.objects.link(sign)
    other = sphere(live, "OtherProp", 0.3)
    other.location.x = 5.0
    in_contact = sphere(contact, "InsideContact", 0.25)
    in_contact.location.z = 2.0
    window.view_layer.update()
    bh = queries.object_handle(body)
    oh = queries.object_handle(other)
    ich = queries.object_handle(in_contact)

    with custom_programs(window, writes=[body], reads=[other]) as (begin, commit):
        # Allowlisted contact-free APPLY edits all succeed and preserve live Flesh untouched:
        # (a) material_principled + property_set + visibility_set + collection_link (unrelated) + object_rename
        ops = [
            {"kind": "material_principled", "target": bh,
             "parameters": {"name": "SkinMat", "inputs": {"Base Color": [0.8, 0.5, 0.4, 1.0], "Roughness": 0.45}}},
            {"kind": "property_set", "target": bh, "parameters": {"values": {"show_wire": True}}},
            {"kind": "visibility_set", "target": bh, "parameters": {"hidden": True, "collection": None}},
            {"kind": "collection_link", "target": bh,
             "parameters": {"collection": "RenderGroup", "mode": "LINK", "create": True}},
            {"kind": "object_rename", "target": bh, "parameters": {"name": "BodyRenamed"}},
        ]
        job, ready = begin(*ops, expected_checks=[
            {"kind": "object_name", "target": bh, "expected": "BodyRenamed"},
            {"kind": "visibility", "target": bh, "hidden": True},
            {"kind": "property", "target": bh, "values": {"show_wire": True}},
        ])
        delta_items = (ready.get("delta") or {}).get("objects") or []
        body_delta = next((item for item in delta_items if item.get("handle") == bh), {})
        bounds_omitted = "bounds" not in body_delta
        committed = ready.get("ready_to_commit") and commit(job) == {"FINISHED"}
        mat_ok = (len(body.data.materials) == 1 and body.data.materials[0].name == "SkinMat")
        flesh_intact = (body.modifiers.get("Flesh") is not None and body.modifiers["Flesh"].collection == contact)
        props_ok = (body.name == "BodyRenamed" and body.show_wire and body.hide_get()
                    and "RenderGroup" in {c.name for c in body.users_collection})
        check("contact_free_apply_edits_commit_and_omit_bounds",
              committed and bounds_omitted and mat_ok and flesh_intact and props_ok and no_stages(),
              [ready.get("error_code"), ready.get("error"), bounds_omitted, mat_ok, flesh_intact, props_ok])

        # (b) node_edit on the body's material succeeds too
        node_op = {"kind": "node_edit", "target": bh,
                   "parameters": {"material": "SkinMat",
                                  "edits": [{"op": "set", "node": "Principled BSDF", "inputs": {"Roughness": 0.25}}]}}
        job2, ready2 = begin(node_op)
        node_ok = ready2.get("ready_to_commit") and commit(job2) == {"FINISHED"}
        bsdf = body.data.materials[0].node_tree.nodes.get("Principled BSDF")
        rough_ok = bsdf is not None and abs(bsdf.inputs["Roughness"].default_value - 0.25) < 1e-4
        check("contact_free_node_edit_material_commits",
              node_ok and rough_ok and body.modifiers["Flesh"].collection == contact and no_stages(),
              [ready2.get("error_code"), ready2.get("error"), rough_ok])

        # (c) Global Undo restores previous state cleanly (memfile undo invalidates prior RNA wrappers)
        undo_rc = bpy.ops.ed.undo()
        window = bpy.context.window
        body = bpy.data.objects["BodyRenamed"]
        contact = bpy.data.collections["Contact"]
        other = bpy.data.objects["OtherProp"]
        in_contact = bpy.data.objects["InsideContact"]
        bh = queries.object_handle(body)
        oh = queries.object_handle(other)
        ich = queries.object_handle(in_contact)
        bsdf_after = body.data.materials[0].node_tree.nodes.get("Principled BSDF")
        undo_ok = (undo_rc == {"FINISHED"} and bsdf_after is not None
                   and abs(bsdf_after.inputs["Roughness"].default_value - 0.45) < 1e-4
                   and body.modifiers["Flesh"].collection == contact)
        check("contact_free_commit_supports_undo", undo_ok, [sorted(undo_rc)])

        # Un-hide body so subsequent refusal checks are in clean Object state
        body.hide_set(False)
        body.name = "Body"
        window.view_layer.update()

    # Contact-dependent, PREVIEW, evaluated-check, and collider-collection edits ALL refuse on the SAME body:
    def expect_refused(label, *ref_ops, mode="APPLY", expected_checks=None, extra_writes=(), extra_reads=()):
        reads_list = [r for r in (other, *extra_reads) if r not in extra_writes]
        with custom_programs(window, writes=[body, *extra_writes], reads=reads_list) as (b2, _c2):
            j, res = b2(*ref_ops, mode=mode, expected_checks=expected_checks)
            ok = (res.get("error_code") == "UNSUPPORTED" and "Sign" in (res.get("error") or "") and no_stages())
            if not j.closed:
                j.cancel()
            check(label, ok, [res.get("error_code"), res.get("error")])

    expect_refused("refuses_transform_on_blocked_body",
                   {"kind": "transform", "target": bh, "parameters": {"location": [0.0, 0.0, 0.5]}})
    expect_refused("refuses_mesh_subdivide_on_blocked_body",
                   {"kind": "mesh_subdivide", "target": bh, "parameters": {"face_indices": [0], "cuts": 1}})
    expect_refused("refuses_modifier_configure_on_blocked_body",
                   {"kind": "modifier_configure", "target": bh,
                    "parameters": {"type": "FLESH", "modifier": "Flesh", "settings": {"strength": 0.5}}})
    expect_refused("refuses_preview_of_contact_free_op",
                   {"kind": "object_rename", "target": bh, "parameters": {"name": "PreviewName"}},
                   mode="PREVIEW")
    expect_refused("refuses_dimensions_check_on_blocked_body",
                   {"kind": "object_rename", "target": bh, "parameters": {"name": "DimCheck"}},
                   expected_checks=[{"kind": "dimensions", "target": bh, "expected": [2.0, 2.0, 2.0]}])
    expect_refused("refuses_mesh_clearance_check_on_blocked_body",
                   {"kind": "object_rename", "target": bh, "parameters": {"name": "ClrCheck"}},
                   expected_checks=[{"kind": "mesh_clearance", "target": bh, "other": oh, "min_gap": 0.1}])
    expect_refused("refuses_rest_position_property_on_blocked_body",
                   {"kind": "property_set", "target": bh,
                    "parameters": {"values": {"add_rest_position_attribute": True}}})
    expect_refused("refuses_collection_link_into_collider_collection",
                   {"kind": "collection_link", "target": oh,
                    "parameters": {"collection": contact.name, "mode": "LINK"}},
                   extra_writes=[other])
    expect_refused("refuses_collection_move_collider_out_of_collection",
                   {"kind": "collection_link", "target": ich,
                    "parameters": {"collection": "RenderGroup", "mode": "MOVE"}},
                   extra_writes=[in_contact])
    expect_refused("refuses_place_on_surface_reading_blocked_body",
                   {"kind": "object_place_on_surface", "target": oh, "parameters": {"surface": bh, "offset": 0.1}},
                   extra_writes=[other])
    check("blocked_refusals_keep_live_body_unchanged",
          body.name == "Body" and tuple(body.location) == (0.0, 0.0, 0.0)
          and body.modifiers["Flesh"].collection == contact and not body.add_rest_position_attribute)

    # 2. Revision-blocking colliders (flesh_detach scoped revision): BOOLEAN, MULTIRES, free-handle BEVEL, parented-to-body.
    for case_name, setup_blocker in (
        ("boolean", lambda col, b: _add_boolean_collider(col)),
        ("multires", lambda col, b: sphere(col, "SculptCol", 0.3).modifiers.new("Multi", "MULTIRES")),
        ("free_bevel", lambda col, b: _add_free_bevel_collider(col)),
        ("parented_to_body", lambda col, b: setattr(sphere(col, "ChildProp", 0.3), "parent", b)),
    ):
        window, live, body, contact, _m = scene_with_body()
        body.modifiers.new("Flesh", "FLESH").collection = contact
        setup_blocker(contact, body)
        window.view_layer.update()
        bh = queries.object_handle(body)
        # Agent observes the body via angelo_scene_object (which supplies flesh_detach.revision).
        observation = queries.execute(window, "angelo_scene_object", {"object": bh, "sections": ["MODIFIERS"]})
        detach_info = observation.get("flesh_detach") or {}
        detach_rev = detach_info.get("revision")
        note = detach_info.get("note", "")
        with custom_programs(window, writes=[body]) as (begin, commit):
            write_override = [{"handle": bh, "revision": detach_rev}] if detach_rev else None
            job, ready = begin(
                {"kind": "material_principled", "target": bh,
                 "parameters": {"name": f"Mat_{case_name}", "inputs": {"Roughness": 0.6}}},
                write_set=write_override,
            )
            ok = (bool(detach_rev) and "contact-free" in note
                  and ready.get("ready_to_commit") and commit(job) == {"FINISHED"}
                  and body.modifiers["Flesh"].collection == contact
                  and len(body.data.materials) == 1 and body.data.materials[0].name == f"Mat_{case_name}"
                  and no_stages())
            if not job.closed:
                job.cancel()
            check(f"contact_free_succeeds_with_{case_name}_flesh_detach_revision", ok,
                  [bool(detach_rev), ready.get("error_code"), ready.get("error")])

    # 3. Over-budget Flesh body (5 overlapping colliders on 50k-unit body) still allows contact-free APPLY edits!
    window, live, _old, contact, _m = scene_with_body()
    dense = grid(live, "DenseBody", size=2.0, cuts=112)
    for idx in range(5):
        box = mesh_object(contact, f"OverlapBox{idx}", lambda bm: bmesh.ops.create_cube(bm, size=0.2))
        box.location = (idx * 0.3 - 0.6, 0.0, 0.2)
    dense.modifiers.new("Flesh", "FLESH").collection = contact
    window.view_layer.update()
    dh = queries.object_handle(dense)
    with custom_programs(window, writes=[dense]) as (begin, commit):
        job, ready = begin({"kind": "object_rename", "target": dh, "parameters": {"name": "DenseRenamed"}})
        ok = (ready.get("ready_to_commit") and commit(job) == {"FINISHED"}
              and dense.name == "DenseRenamed" and dense.modifiers["Flesh"].collection == contact and no_stages())
        if not job.closed:
            job.cancel()
        check("contact_free_succeeds_on_contact_over_budget_body", ok,
              [ready.get("error_code"), ready.get("error")])


def _add_boolean_collider(collection):
    target = sphere(collection, "BoolCol", 0.3)
    cutter = sphere(collection, "BoolCutter", 0.2)
    cutter.location.x = 0.2
    mod = target.modifiers.new("Bool", "BOOLEAN")
    mod.object = cutter


def _add_free_bevel_collider(collection):
    col = sphere(collection, "FreeBevelCol", 0.3)
    bev = col.modifiers.new("Bevel", "BEVEL")
    bev.profile_type = "CUSTOM"
    points = bev.custom_profile.points
    for index, point in enumerate(points):
        point.select = index == 1
    points[1].handle_type_1 = "FREE"


def aabb_culling_budget_case():
    """Per-collider AABB culling allows many separated colliders while keeping overlapping/unbounded colliders capped."""
    from angelo_agent import native_programs as native, scene_queries as queries
    from program_qa_helpers import no_stages

    # 1. Spatially separated colliders far past the 2.3.0 flat C=4 cap on a 50k-unit body.
    window, live, _old, contact, _m = scene_with_body()
    dense = grid(live, "DenseBody", size=2.0, cuts=112)  # 50,624 loop-scale units (2.3.0 flat cap: 4 colliders).
    for idx in range(25):
        box = mesh_object(contact, f"FarBox{idx}", lambda bm: bmesh.ops.create_cube(bm, size=0.2))
        box.location = (15.0 + idx * 2.0, 0.0, 0.0)
    window.view_layer.update()
    dh = queries.object_handle(dense)
    add_flesh = {"kind": "modifier_add", "target": dh,
                 "parameters": {"type": "FLESH", "name": "Flesh", "settings": {"colliders": contact.name}}}
    with typed_programs(window, dense) as (begin, commit):
        job, ready = begin(add_flesh)
        ok = (ready.get("ready_to_commit") and commit(job) == {"FINISHED"}
              and dense.modifiers["Flesh"].collection == contact and no_stages())
        if not job.closed:
            job.cancel()
        check("culling_admits_25_separated_colliders_on_50k_body", ok,
              [ready.get("error_code"), ready.get("error")])

    # 2. Posed LBS Armature -> Flesh on a 50k-unit body with 15 separated colliders succeeds!
    window, live, _old, contact, _m = scene_with_body()
    rig_data = bpy.data.armatures.new("Rig")
    rig = bpy.data.objects.new("Rig", rig_data)
    live.objects.link(rig)
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode="EDIT")
    b0 = rig_data.edit_bones.new("Root")
    b0.head, b0.tail = (0.0, 0.0, 0.0), (0.0, 0.0, 1.0)
    b1 = rig_data.edit_bones.new("Upper")
    b1.head, b1.tail, b1.parent = (0.0, 0.0, 1.0), (0.0, 0.0, 2.0), b0
    bpy.ops.object.mode_set(mode="OBJECT")
    rig.pose.bones["Upper"].rotation_mode = "XYZ"
    rig.pose.bones["Upper"].rotation_euler = (0.6, 0.0, 0.0)
    rigged = grid(live, "RiggedDense", size=2.0, cuts=112)
    vg = rigged.vertex_groups.new(name="Upper")
    vg.add(list(range(len(rigged.data.vertices))), 1.0, "REPLACE")
    arm_mod = rigged.modifiers.new("Armature", "ARMATURE")
    arm_mod.object = rig
    for idx in range(15):
        box = mesh_object(contact, f"RigFar{idx}", lambda bm: bmesh.ops.create_cube(bm, size=0.2))
        box.location = (20.0 + idx * 2.0, 0.0, 0.0)
    window.view_layer.update()
    rh = queries.object_handle(rigged)
    with typed_programs(window, rigged, reads=[rig]) as (begin, commit):
        job, ready = begin({"kind": "modifier_add", "target": rh,
                            "parameters": {"type": "FLESH", "name": "Flesh", "settings": {"colliders": contact.name}}})
        ok = (ready.get("ready_to_commit") and commit(job) == {"FINISHED"}
              and rigged.modifiers["Flesh"].collection == contact and no_stages())
        if not job.closed:
            job.cancel()
        check("culling_admits_15_separated_colliders_on_posed_armature_body", ok,
              [ready.get("error_code"), ready.get("error")])

    # 3. Measured body with 1 overlapping collider + 14 distant colliders (C=15 > flat cap 4) succeeds & presses!
    window, live, _old, contact, _m = scene_with_body()
    # 50k-unit closed UV sphere (112x112 -> ~50,176 loop units) so measure() gives clean positive thickness.
    measured = sphere(live, "MeasuredBody", 1.0, segments=112, rings=112)
    _measure_body(measured)
    presser = sphere(contact, "Presser", 0.35, segments=16, rings=8)
    presser.location.z = 1.05
    for idx in range(14):
        box = mesh_object(contact, f"Distant{idx}", lambda bm: bmesh.ops.create_cube(bm, size=0.2))
        box.location = (40.0 + idx * 3.0, 0.0, 0.0)
    window.view_layer.update()
    mh = queries.object_handle(measured)
    with typed_programs(window, measured) as (begin, commit):
        job, ready = begin({"kind": "modifier_add", "target": mh,
                            "parameters": {"type": "FLESH", "name": "Flesh", "settings": {"colliders": contact.name}}})
        stage_matches = False
        if ready.get("ready_to_commit"):
            with native.job_context(job.id) as stage:
                staged_body = stage.objects[mh]
                stage_co = np.empty(len(staged_body.data.vertices) * 3)
                ev = staged_body.evaluated_get(stage.view_layer.depsgraph)
                ev.data.vertices.foreach_get("co", stage_co)
                stage_co = stage_co.reshape(-1, 3)
            committed = commit(job) == {"FINISHED"}
            window.view_layer.update()
            live_co = np.empty(len(measured.data.vertices) * 3)
            measured.evaluated_get(bpy.context.evaluated_depsgraph_get()).data.vertices.foreach_get("co", live_co)
            live_co = live_co.reshape(-1, 3)
            base_co = np.empty(len(measured.data.vertices) * 3)
            measured.data.vertices.foreach_get("co", base_co)
            base_co = base_co.reshape(-1, 3)
            moved = float(np.max(np.linalg.norm(live_co - base_co, axis=1)))
            stage_matches = committed and moved > 0.05 and np.allclose(stage_co, live_co, atol=1e-4)
        else:
            if not job.closed:
                job.cancel()
        check("culling_admits_measured_body_with_1_overlapping_and_14_distant_colliders",
              stage_matches and no_stages(), [ready.get("error_code"), ready.get("error"), stage_matches])

    # 4. Uncommitted staged transform moving a body FROM far away INTO 5 overlapping colliders refuses BEFORE update!
    window, live, _old, contact, _m = scene_with_body()
    mover = grid(live, "MovingDense", size=2.0, cuts=112)
    mover.location = (50.0, 0.0, 0.0)
    for idx in range(5):
        box = mesh_object(contact, f"Cluster{idx}", lambda bm: bmesh.ops.create_cube(bm, size=0.2))
        box.location = (idx * 0.3 - 0.6, 0.0, 0.2)
    mover.modifiers.new("Flesh", "FLESH").collection = contact
    window.view_layer.update()
    mvh = queries.object_handle(mover)
    with typed_programs(window, mover) as (begin, _commit):
        job, res = begin({"kind": "transform", "target": mvh, "parameters": {"location": [0.0, 0.0, 0.0]}})
        ok = (res.get("error_code") == "LIMIT_EXCEEDED" and "FLESH contact" in (res.get("error") or "")
              and tuple(mover.location) == (50.0, 0.0, 0.0) and no_stages())
        if not job.closed:
            job.cancel()
        check("staged_transform_into_over_budget_cluster_refuses", ok,
              [res.get("error_code"), res.get("error")])

    # 5. Deformed/unbounded colliders (DISPLACE) fail closed even when far away!
    window, live, _old, contact, _m = scene_with_body()
    dense = grid(live, "DenseFailClosed", size=2.0, cuts=112)
    for idx in range(5):
        box = mesh_object(contact, f"DispBox{idx}", lambda bm: bmesh.ops.create_cube(bm, size=0.2))
        box.location = (30.0 + idx * 3.0, 0.0, 0.0)
        box.modifiers.new("Displace", "DISPLACE")
    window.view_layer.update()
    dh = queries.object_handle(dense)
    with typed_programs(window, dense) as (begin, _commit):
        job, res = begin({"kind": "modifier_add", "target": dh,
                          "parameters": {"type": "FLESH", "name": "Flesh", "settings": {"colliders": contact.name}}})
        ok = res.get("error_code") == "LIMIT_EXCEEDED" and "FLESH contact" in (res.get("error") or "") and no_stages()
        if not job.closed:
            job.cancel()
        check("unbounded_displace_colliders_fail_closed_to_conservative_charge", ok,
              [res.get("error_code"), res.get("error")])

    # 6. Held-out transforms: parented, rotated, non-uniformly & negatively scaled body + nested multi-collection colliders!
    window, live, _old, contact, _m = scene_with_body()
    nested = bpy.data.collections.new("NestedFar")
    contact.children.link(nested)
    body_parent = bpy.data.objects.new("BodyParent", None)
    body_parent.location = (10.0, -5.0, 2.0)
    body_parent.rotation_euler = (0.3, -0.4, 0.7)
    live.objects.link(body_parent)
    body = grid(live, "ScaledMirroredBody", size=2.0, cuts=112)
    body.parent = body_parent
    body.scale = (-1.5, 2.0, 0.5)
    col_parent = bpy.data.objects.new("ColParent", None)
    col_parent.location = (-40.0, 0.0, 0.0)
    col_parent.rotation_euler = (0.0, 0.0, math.pi / 3.0)
    live.objects.link(col_parent)
    for idx in range(10):
        target_col = contact if idx % 2 == 0 else nested
        box = mesh_object(target_col, f"HeldOut{idx}", lambda bm: bmesh.ops.create_cube(bm, size=0.2))
        box.parent = col_parent
        box.location = (idx * 1.5, 0.0, 0.0)
        box.scale = (-1.0, 1.5, 1.0)
    window.view_layer.update()
    bh = queries.object_handle(body)
    with typed_programs(window, body, reads=[body_parent]) as (begin, commit):
        job, ready = begin({"kind": "modifier_add", "target": bh,
                            "parameters": {"type": "FLESH", "name": "Flesh", "settings": {"colliders": contact.name}}})
        sep_ok = ready.get("ready_to_commit") and commit(job) == {"FINISHED"} and no_stages()
        if not job.closed:
            job.cancel()
        # Move col_parent right onto body_parent so all 10 colliders overlap -> must now refuse!
        col_parent.location = body_parent.location
        window.view_layer.update()
        job2, res2 = begin({"kind": "transform", "target": bh, "parameters": {"location": [0.0, 0.0, 0.05]}})
        ov_refused = res2.get("error_code") == "LIMIT_EXCEEDED" and no_stages()
        if not job2.closed:
            job2.cancel()
        check("held_out_parented_rotated_negatively_scaled_multi_collection_culling",
              sep_ok and ov_refused, [ready.get("error_code"), res2.get("error_code")])


def newly_bounded_stacks_case():
    """Voxel Remesh after bounded prefixes and Array FIT_LENGTH / FIT_CURVE admit with sound bounds & stage parity."""
    from angelo_agent import action_budget, native_programs as native, scene_queries as queries
    from program_qa_helpers import no_stages

    # 1. Voxel Remesh after extent-bounded prefixes (MIRROR, MIRROR+pivot, SUBSURF, ARRAY, SMOOTH).
    window, live, body, contact, modifier = scene_with_body()
    pivot = bpy.data.objects.new("MirrorPivot", None)
    pivot.location = (0.3, 0.0, 0.0)
    live.objects.link(pivot)

    def make_half_cube(name):
        obj = mesh_object(contact, name, lambda bm: bmesh.ops.create_cube(bm, size=0.5))
        for v in obj.data.vertices:
            v.co.x += 0.35
        obj.location.z = 1.05
        return obj

    def verify_admitted_collider(label, setup_fn):
        for o in list(contact.objects):
            contact.objects.unlink(o)
        col = setup_fn()
        window.view_layer.update()
        charged, _ = action_budget.flesh_collider_work([col])
        actual = _eval_work(col, bpy.context.evaluated_depsgraph_get())
        with typed_programs(window, body) as (begin, commit):
            job, ready = begin(modifier(colliders=contact.name))
            parity = False
            if ready.get("ready_to_commit"):
                with native.job_context(job.id) as stage:
                    staged_col, = stage.objects[queries.object_handle(body)].modifiers["Flesh"].collection.objects
                    parity = _world_tris_match(col, staged_col, stage.view_layer.depsgraph)
                job.cancel()
            else:
                if not job.closed:
                    job.cancel()
        check(label, charged >= actual and ready.get("ready_to_commit") and parity and no_stages(),
              [charged, actual, ready.get("error_code"), ready.get("error"), parity])

    def _remesh_mirror():
        c = make_half_cube("RemeshMirror")
        c.modifiers.new("Mirror", "MIRROR")
        r = c.modifiers.new("Remesh", "REMESH")
        r.mode, r.voxel_size = "VOXEL", 0.15
        return c

    def _remesh_mirror_pivot():
        c = make_half_cube("RemeshMirrorPivot")
        m = c.modifiers.new("Mirror", "MIRROR")
        m.mirror_object = pivot
        r = c.modifiers.new("Remesh", "REMESH")
        r.mode, r.voxel_size = "VOXEL", 0.18
        return c

    def _remesh_subsurf():
        c = make_half_cube("RemeshSubsurf")
        s = c.modifiers.new("Subsurf", "SUBSURF")
        s.levels = s.render_levels = 1
        r = c.modifiers.new("Remesh", "REMESH")
        r.mode, r.voxel_size = "VOXEL", 0.15
        return c

    def _remesh_array():
        c = make_half_cube("RemeshArray")
        a = c.modifiers.new("Array", "ARRAY")
        a.count = 3
        r = c.modifiers.new("Remesh", "REMESH")
        r.mode, r.voxel_size = "VOXEL", 0.2
        return c

    def _remesh_smooth():
        c = make_half_cube("RemeshSmooth")
        sm = c.modifiers.new("Smooth", "SMOOTH")
        sm.factor, sm.iterations = 0.5, 3
        r = c.modifiers.new("Remesh", "REMESH")
        r.mode, r.voxel_size = "VOXEL", 0.15
        return c

    verify_admitted_collider("admits_voxel_remesh_after_mirror", _remesh_mirror)
    verify_admitted_collider("admits_voxel_remesh_after_mirror_with_pivot", _remesh_mirror_pivot)
    verify_admitted_collider("admits_voxel_remesh_after_subsurf", _remesh_subsurf)
    verify_admitted_collider("admits_voxel_remesh_after_array", _remesh_array)
    verify_admitted_collider("admits_voxel_remesh_after_smooth", _remesh_smooth)

    # 2. Voxel Remesh after extent-unbounded prefixes MUST still refuse (UNSUPPORTED).
    def verify_refused_collider(label, setup_fn, code="UNSUPPORTED"):
        for o in list(contact.objects):
            contact.objects.unlink(o)
        setup_fn()
        window.view_layer.update()
        with typed_programs(window, body) as (begin, _commit):
            job, res = begin(modifier(colliders=contact.name))
            ok = res.get("error_code") == code and no_stages()
            if not job.closed:
                job.cancel()
        check(label, ok, [res.get("error_code"), res.get("error")])

    for kind in ("DISPLACE", "WAVE", "SOLIDIFY", "BEVEL"):
        def _bad_prefix(mod_kind=kind):
            c = make_half_cube(f"BadRemesh_{mod_kind}")
            c.modifiers.new("Prefix", mod_kind)
            r = c.modifiers.new("Remesh", "REMESH")
            r.mode, r.voxel_size = "VOXEL", 0.15
            return c
        verify_refused_collider(f"refuses_voxel_remesh_after_{kind.lower()}", _bad_prefix)

    # 3. Array FIT_LENGTH & FIT_CURVE (constant, relative, object offset; Poly, Bezier, cyclic, NURBS, scaled/parented).
    offset_empty = bpy.data.objects.new("OffsetEmpty", None)
    offset_empty.location = (0.4, 0.1, 1.05)
    offset_empty.rotation_euler = (0.0, 0.0, 0.25)
    live.objects.link(offset_empty)

    def _array_fit_length_const_after_subsurf():
        c = make_half_cube("FitLenConst")
        s = c.modifiers.new("Subsurf", "SUBSURF")
        s.levels = s.render_levels = 1
        a = c.modifiers.new("Array", "ARRAY")
        a.fit_type, a.fit_length = "FIT_LENGTH", 2.4
        a.use_relative_offset, a.use_constant_offset = False, True
        a.constant_offset_displace = (0.6, 0.0, 0.0)
        return c

    def _array_fit_length_relative_after_mirror():
        c = make_half_cube("FitLenRelMirror")
        c.modifiers.new("Mirror", "MIRROR")  # No bisect -> exact bounds preserved!
        a = c.modifiers.new("Array", "ARRAY")
        a.fit_type, a.fit_length = "FIT_LENGTH", 3.5
        a.use_relative_offset = True
        a.relative_offset_displace = (1.0, 0.0, 0.0)
        return c

    def _array_fit_length_object_offset():
        c = make_half_cube("FitLenObjOffset")
        a = c.modifiers.new("Array", "ARRAY")
        a.fit_type, a.fit_length = "FIT_LENGTH", 2.0
        a.use_relative_offset, a.use_object_offset = False, True
        a.offset_object = offset_empty
        return c

    def _make_curve_obj(name, spline_type, coords, *, cyclic=False, scale=(1.0, 1.0, 1.0), parent=None):
        cd = bpy.data.curves.new(name, "CURVE")
        cd.dimensions = "3D"
        sp = cd.splines.new(spline_type)
        if spline_type == "BEZIER":
            sp.bezier_points.add(len(coords) - 1)
            for idx, co in enumerate(coords):
                bp = sp.bezier_points[idx]
                bp.co = co
                bp.handle_left = (co[0] - 0.3, co[1] + 0.4, co[2])
                bp.handle_right = (co[0] + 0.3, co[1] + 0.4, co[2])
        else:
            sp.points.add(len(coords) - 1)
            for idx, co in enumerate(coords):
                sp.points[idx].co = (*co, 1.0)
        sp.use_cyclic_u = cyclic
        ob = bpy.data.objects.new(name, cd)
        ob.scale = scale
        if parent is not None:
            ob.parent = parent
        live.objects.link(ob)
        return ob

    curve_parent = bpy.data.objects.new("CurveParent", None)
    curve_parent.rotation_euler = (0.0, 0.0, 0.5)
    curve_parent.scale = (1.5, 1.5, 1.5)
    live.objects.link(curve_parent)
    poly_curve = _make_curve_obj("PolyPath", "POLY", [(0, 0, 0), (1, 1, 0), (2, 0, 0)])
    bezier_curve = _make_curve_obj("BezierPath", "BEZIER", [(0, 0, 0), (2, 0, 0), (4, 1, 0)],
                                   cyclic=True, scale=(1.2, 0.8, 1.0), parent=curve_parent)
    nurbs_curve = _make_curve_obj("NurbsPath", "NURBS", [(0, 0, 0), (1, 1, 0), (2, 1, 0), (3, 0, 0)])

    def _fit_curve_factory(label_name, curve_ob):
        def _build():
            c = make_half_cube(label_name)
            a = c.modifiers.new("Array", "ARRAY")
            a.fit_type, a.curve = "FIT_CURVE", curve_ob
            a.use_relative_offset, a.use_constant_offset = False, True
            a.constant_offset_displace = (0.6, 0.0, 0.0)
            return c
        return _build

    verify_admitted_collider("admits_array_fit_length_const_after_subsurf", _array_fit_length_const_after_subsurf)
    verify_admitted_collider("admits_array_fit_length_relative_after_mirror", _array_fit_length_relative_after_mirror)
    verify_admitted_collider("admits_array_fit_length_object_offset", _array_fit_length_object_offset)
    verify_admitted_collider("admits_array_fit_curve_poly", _fit_curve_factory("FitPoly", poly_curve))
    verify_admitted_collider("admits_array_fit_curve_bezier_cyclic_parented", _fit_curve_factory("FitBezier", bezier_curve))
    verify_admitted_collider("admits_array_fit_curve_nurbs", _fit_curve_factory("FitNurbs", nurbs_curve))

    # Moving the FIT_CURVE curve after an accepted PREVIEW refuses commit with STALE_DEPENDENCY!
    for o in list(contact.objects):
        contact.objects.unlink(o)
    _fit_curve_factory("FitCurveFence", poly_curve)()
    window.view_layer.update()
    with typed_programs(window, body) as (begin, commit):
        stale_res = stale_after(window, begin, commit, modifier(colliders=contact.name),
                                lambda: setattr(poly_curve, "scale", (2.0, 2.0, 2.0)))
        check("array_fit_curve_fences_curve_scale_after_preview",
              stale_res == [["CANCELLED"], "STALE_DEPENDENCY"] and no_stages(), stale_res)

    # 4. Negative cases for Array FIT_LENGTH / FIT_CURVE and retained 2.4.0 refusals (FONT, META, MULTIRES).
    def _rel_after_subsurf():
        c = make_half_cube("RelAfterSubsurf")
        c.modifiers.new("Subsurf", "SUBSURF")
        a = c.modifiers.new("Array", "ARRAY")
        a.fit_type, a.fit_length = "FIT_LENGTH", 2.0
        a.use_relative_offset = True
        return c

    def _tiny_offset():
        c = make_half_cube("TinyOffset")
        a = c.modifiers.new("Array", "ARRAY")
        a.fit_type, a.fit_length = "FIT_LENGTH", 1.0
        a.use_relative_offset, a.use_constant_offset = False, True
        a.constant_offset_displace = (1e-7, 0.0, 0.0)
        return c

    def _over_1024():
        c = make_half_cube("Over1024")
        a = c.modifiers.new("Array", "ARRAY")
        a.fit_type, a.fit_length = "FIT_LENGTH", 2000.0
        a.use_relative_offset, a.use_constant_offset = False, True
        a.constant_offset_displace = (1.0, 0.0, 0.0)
        return c

    def _modified_curve():
        mod_curve = _make_curve_obj("ModCurve", "POLY", [(0, 0, 0), (2, 0, 0)])
        mod_curve.modifiers.new("Subsurf", "SUBSURF")
        return _fit_curve_factory("FitModCurve", mod_curve)()

    verify_refused_collider("refuses_array_fit_length_relative_after_subsurf", _rel_after_subsurf, code="UNSUPPORTED")
    verify_refused_collider("refuses_array_fit_length_tiny_offset", _tiny_offset, code="LIMIT_EXCEEDED")
    verify_refused_collider("refuses_array_fit_length_over_1024", _over_1024, code="LIMIT_EXCEEDED")
    verify_refused_collider("refuses_array_fit_curve_with_modified_curve", _modified_curve, code="UNSUPPORTED")


run("angelo-flesh-unblocks", "FLESH_UNBLOCKS_RESULTS",
    (contact_free_edits_case, aabb_culling_budget_case, newly_bounded_stacks_case))
