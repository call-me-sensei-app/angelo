# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender keeping the Detail Kit's frame itself (doc/angelo/detail_kit.rst, "Native frame").

Background. Two native edits leave the sampled vertices and the modifier's uid, owner and axes as they were, and the
frame must still follow:

* Apply Transform where no vertex moves: a flat mesh's scale or turn across its own plane (the review's XY plane at
  scale (1, 1, 2)), by Ctrl+A, through Undo and Redo; held out, a vertical wall, a plane turned on its edge and Apply
  All at a distance, and a script's ``Mesh.transform`` apply that moves the plane's vertices (the samples see it).
  ``Mesh.transform`` used as an edit (no matrix change) changes no frame.
* A repeated Copy Modifiers whose source axes equal the target's saved ones (both at unit scale, the target then
  scaled), through Undo and Redo; held out, a turned target, a target made by Duplicate (it shares the source's id),
  and a repeated Copy to Selected. Duplicate Modifier still keeps its frame; every record sees the revision there is.

And the native update query: moving thousands of unrelated objects hands Python no update at all, while a holder's
own move and its parent's do, and a script-assigned panels group on an unrecorded mesh is found. A holder that only
moved is settled by Blender (the check's quiet case) exactly as the Python check settles it, and anything the quiet
case does not cover (a vertex changed without a geometry update, a record with an unreadable entry) still reaches the
Python check. Every shape here is one the handler was not built on. Writes detail-evidence.json under ANGELO_QA_DIR.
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
from mathutils import Matrix

from angelo_agent import detail_evidence, detail_frame, detail_ui  # noqa: E402
from detail_evidence_support import (  # noqa: E402
    REPORT, RAISED, acknowledged, axes_are, check, cube, described, fresh, plane, same_world, selected, step,
    world_points)

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-detail-evidence"))
OUT.mkdir(parents=True, exist_ok=True)


def flat_apply():
    """Ctrl+A on flat meshes whose vertices do not move: the panels keep their world height, through Undo and Redo."""
    # The review's case: an XY plane at scale (1, 1, 2), Apply Scale.
    fresh()
    obj = plane(scale=(1.0, 1.0, 2.0))
    detail_ui.apply_panels(bpy.context, obj, RAISED)
    bpy.ops.ed.undo_push(message="Panels on a flat plane")
    name, before = obj.name, world_points(obj)
    vertices = [tuple(v.co) for v in obj.data.vertices]
    with selected(obj):
        applied = bpy.ops.object.transform_apply("EXEC_DEFAULT", True, location=False, rotation=False, scale=True)
    bpy.context.view_layer.update()
    after = world_points(obj)
    check("flat_apply_scale_moves_no_vertex", [tuple(v.co) for v in obj.data.vertices] == vertices
          and tuple(obj.scale) == (1.0, 1.0, 1.0), applied)
    check("flat_apply_scale_keeps_the_panels_height", "FINISHED" in applied and same_world(before, after),
          described(before, after))
    check("flat_apply_is_acknowledged", acknowledged(bpy.data.objects[name]))
    applied = bpy.data.objects[name]
    check("flat_apply_corrected_the_frame_natively", all(
        np.allclose(detail_frame._axes(mod), np.eye(3), atol=1e-6) for mod in detail_frame.frame_mods(applied)),
        [detail_frame._axes(mod).round(4).tolist() for mod in detail_frame.frame_mods(applied)])
    step(bpy.ops.ed.undo)
    undone = bpy.data.objects[name]
    check("flat_apply_undo_keeps_the_panels_height", tuple(undone.scale) == (1.0, 1.0, 2.0)
          and same_world(before, world_points(undone)), described(before, world_points(undone)))
    step(bpy.ops.ed.redo)
    redone = bpy.data.objects[name]
    check("flat_apply_redo_keeps_the_panels_height", tuple(redone.scale) == (1.0, 1.0, 1.0)
          and same_world(before, world_points(redone)), described(before, world_points(redone)))

    # Held out: a vertical wall scaled and turned across its plane, Apply Rotation and Scale; a plane turned on its
    # edge, Apply All far from the origin.
    for label, rotation, scale, location, parts in (
            ("a_wall", (math.pi / 2, 0.0, 0.7), (1.5, 0.6, 3.0), (0.0, 0.0, 0.0), {"rotation": True, "scale": True}),
            ("an_edge_turned_plane_far_out", (0.0, math.pi / 2, 0.0), (2.0, 0.5, 4.0), (400.0, -30.0, 2.0),
             {"location": True, "rotation": True, "scale": True})):
        fresh()
        obj = plane(rotation=rotation, scale=scale, location=location)
        detail_ui.apply_panels(bpy.context, obj, RAISED)
        before = world_points(obj)
        with selected(obj):
            bpy.ops.object.transform_apply(**{"location": False, **parts})
        bpy.context.view_layer.update()
        after = world_points(obj)
        check("flat_apply_on_%s_keeps_the_world_shape" % label, same_world(before, after), described(before, after))

    # Held out: a script's data-API apply on a flat plane (Mesh.transform, then the matrix reset), within its plane
    # and across it: reported, never followed (the frame stays); Ctrl+A above is the route that keeps the shape.
    for label, scale in (("within", (0.7, 1.3, 1.0)), ("across", (0.7, 1.3, 5.0))):
        fresh()
        obj = plane(scale=scale, rotation=(0.0, 0.0, 0.3))
        detail_ui.apply_panels(bpy.context, obj, RAISED)
        kept = detail_frame._axes(detail_frame.frame_mods(obj)[0])
        obj.data.transform(obj.matrix_basis)
        obj.matrix_basis = Matrix.Identity(4)
        bpy.context.view_layer.update()
        check("flat_data_api_apply_%s_its_plane_keeps_the_frame_and_is_reported" % label,
              np.allclose(detail_frame._axes(detail_frame.frame_mods(obj)[0]), kept)
              and (obj.session_uid, detail_frame.APPLY_SEEN) in detail_frame._state["logged"],
              detail_frame._axes(detail_frame.frame_mods(obj)[0]).round(3).tolist())

    # Held out: Ctrl+A and then a turn or a scale of the same object from one script, with no evaluation between,
    # ends as the same two steps evaluated one at a time.
    for label, then in (("a_turn", lambda o: setattr(o.rotation_euler, "z", o.rotation_euler.z + 0.5)),
                        ("a_scale", lambda o: setattr(o, "scale", (1.5, 0.8, 1.5)))):
        shapes = []
        for evaluate_between in (False, True):
            fresh()
            obj = plane(scale=(1.0, 1.0, 2.0), rotation=(0.0, 0.0, 0.2))
            detail_ui.apply_panels(bpy.context, obj, RAISED)
            bpy.context.view_layer.update()
            with selected(obj):
                bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
            if evaluate_between:
                bpy.context.view_layer.update()
            then(obj)
            bpy.context.view_layer.update()
            shapes.append(world_points(obj))
        check("flat_apply_then_%s_in_one_script_matches_two_evaluations" % label, same_world(*shapes),
              described(*shapes))

    # Mesh.transform as an edit (the matrix stays): the mesh grows, the frame does not change.
    fresh()
    obj = cube(scale=(2.0, 1.0, 1.0))
    detail_ui.apply_panels(bpy.context, obj, RAISED)
    kept = [detail_frame._axes(mod) for mod in detail_frame.frame_mods(obj)]
    obj.data.transform(Matrix.Scale(2.0, 4))
    bpy.context.view_layer.update()
    check("mesh_transform_as_an_edit_keeps_the_frame", all(
        np.allclose(detail_frame._axes(mod), axes) for mod, axes in zip(detail_frame.frame_mods(obj), kept))
        and acknowledged(obj), [detail_frame._axes(m).round(3).tolist()
                                                    for m in detail_frame.frame_mods(obj)])


def repeated_copies():
    """A second copy whose source axes equal the target's saved ones still takes the target's axes."""
    # The review's case: A and B at unit scale, Ctrl+L A -> B, B scaled 3x, Ctrl+L again; then Undo and Redo.
    fresh()
    source = cube()
    detail_ui.apply_panels(bpy.context, source, RAISED)
    target = cube(location=(6.0, 0.0, 0.0))
    with selected(source, target):
        bpy.ops.object.make_links_data(type="MODIFIERS")
    bpy.context.view_layer.update()
    check("first_copy_at_unit_scale_takes_the_target_axes", axes_are(target, detail_frame.frame_mods(target))
          and acknowledged(target))
    target.scale = (3.0, 3.0, 3.0)
    bpy.context.view_layer.update()
    bpy.ops.ed.undo_push(message="Before the second Copy Modifiers")
    name = target.name
    with selected(source, target):
        copied = bpy.ops.object.make_links_data("EXEC_DEFAULT", True, type="MODIFIERS")
    bpy.context.view_layer.update()
    check("second_copy_with_equal_axes_takes_the_target_axes", "FINISHED" in copied
          and axes_are(target, detail_frame.frame_mods(target)) and acknowledged(target),
          [detail_frame._axes(mod).round(3).tolist() for mod in detail_frame.frame_mods(target)])
    for label, action, expected in (("undo", bpy.ops.ed.undo, np.eye(3)),   # The first copy's frame, of Add.
                                    ("redo", bpy.ops.ed.redo, None)):           # The second copy's: now.
        step(action)
        target = bpy.data.objects[name]
        mods = detail_frame.frame_mods(target)
        right = axes_are(target, mods) if expected is None else bool(mods) and all(
            np.allclose(detail_frame._axes(mod), expected, atol=1e-6) for mod in mods)
        check("second_copy_%s_restores_its_frame" % label, right and acknowledged(target),
              [detail_frame._axes(mod).round(3).tolist() for mod in mods])

    # Held out: the target turned instead of scaled.
    fresh()
    source = cube()
    detail_ui.apply_panels(bpy.context, source, RAISED)
    target = cube(location=(0.0, 6.0, 0.0))
    for _ in range(2):
        with selected(source, target):
            bpy.ops.object.make_links_data(type="MODIFIERS")
        bpy.context.view_layer.update()
        target.rotation_euler = (0.4, 0.0, 1.1)
        bpy.context.view_layer.update()
    with selected(source, target):
        bpy.ops.object.make_links_data(type="MODIFIERS")
    bpy.context.view_layer.update()
    check("repeated_copy_onto_a_turned_target_takes_its_axes", axes_are(target, detail_frame.frame_mods(target)))

    # Held out: a target made by Duplicate shares the source's id, then is scaled; Ctrl+L from the source.
    fresh()
    source = cube()
    detail_ui.apply_panels(bpy.context, source, RAISED)
    with selected(source):
        bpy.ops.object.duplicate()
    twin = bpy.context.active_object
    twin.location.x, twin.scale = 5.0, (2.0, 2.0, 0.5)
    bpy.context.view_layer.update()
    shared = twin.get(detail_frame.SEEN) is not None   # Duplicate carries the record with the object.
    kept = np.allclose(detail_frame._axes(detail_frame.frame_mods(twin)[0]), np.eye(3), atol=1e-6)
    with selected(source, twin):
        bpy.ops.object.make_links_data(type="MODIFIERS")
    bpy.context.view_layer.update()
    check("duplicate_keeps_then_copy_onto_it_takes_its_axes", shared and kept
          and axes_are(twin, detail_frame.frame_mods(twin)) and acknowledged(twin))

    # Held out: Copy to Selected twice, the target rescaled between: the new copy takes the axes of now, the first
    # keeps its frame of Add.
    fresh()
    source = cube()
    receipt = detail_ui.apply_panels(bpy.context, source, RAISED)
    target = cube(location=(-6.0, 0.0, 0.0))
    with selected(source, target):
        bpy.ops.object.modifier_copy_to_selected(modifier=receipt["modifier"])
    bpy.context.view_layer.update()
    target.scale = (1.0, 4.0, 1.0)
    bpy.context.view_layer.update()
    with selected(source, target):
        bpy.ops.object.modifier_copy_to_selected(modifier=receipt["modifier"])
    bpy.context.view_layer.update()
    mods = detail_frame.frame_mods(target)
    check("repeated_copy_to_selected_frames_each_copy", len(mods) == 2
          and np.allclose(detail_frame._axes(mods[0]), np.eye(3), atol=1e-6) and axes_are(target, mods[1:])
          and acknowledged(target), [detail_frame._axes(mod).round(3).tolist() for mod in mods])

    # Duplicate Modifier on the scaled target: no mark, the same frame twice.
    first = mods[1]
    with bpy.context.temp_override(active_object=target, object=target):
        bpy.ops.object.modifier_copy(modifier=first.name)
    bpy.context.view_layer.update()
    pair = detail_frame.frame_mods(target)[1:]
    check("duplicate_modifier_is_not_marked", len(pair) == 2 and acknowledged(target) and all(
        np.allclose(detail_frame._axes(mod), detail_frame._axes(pair[0])) for mod in pair))


def native_updates():
    """Unrelated objects never reach Python; a holder's own move and its parent's do."""
    fresh()
    state = detail_frame._state
    native = detail_evidence.native_objects()
    check("native_update_query_is_present", native is not None)
    parent = bpy.data.objects.new("Holder parent", None)
    bpy.context.scene.collection.objects.link(parent)
    hull = cube(scale=(2.0, 1.0, 0.5))
    hull.parent = parent
    detail_ui.apply_panels(bpy.context, hull, RAISED)
    mesh = bpy.data.meshes.new("Unrelated mesh")
    others = [bpy.data.objects.new("Unrelated", mesh) for _ in range(3000)]
    for other in others:
        bpy.context.scene.collection.objects.link(other)
    bpy.context.view_layer.update()
    seen, visits, full = state["seen_updates"], state["visits"], state["full"]
    for other in others:
        other.location.z += 0.5
    bpy.context.view_layer.update()
    check("unrelated_bulk_move_reaches_no_python", state["seen_updates"] == seen and state["visits"] == visits
          and state["full"] == full, "updates %d, visits %d, full %d" % (
              state["seen_updates"] - seen, state["visits"] - visits, state["full"] - full))
    parent.location.x += 1.0
    bpy.context.view_layer.update()
    check("a_parents_move_reaches_its_holder", state["seen_updates"] > seen, state["seen_updates"] - seen)
    # A script gives an unrecorded mesh a panels group: found by its group on that geometry update and recorded,
    # though the bulk moves (transform only) never look through modifier stacks.
    bare = cube(location=(0.0, -8.0, 0.0))
    bare.modifiers.new("Script panels", "NODES").node_group = detail_frame.frame_mods(hull)[0].node_group
    bpy.context.view_layer.update()
    check("a_script_assigned_panels_group_is_found_and_recorded", detail_frame.SEEN in bare
          and axes_are(bare, detail_frame.frame_mods(bare)), sorted(bare.keys()))
    seen = state["seen_updates"]
    for other in others:
        other.location.y += 0.5
    bpy.context.view_layer.update()
    check("unrelated_bulk_move_still_reaches_no_python", state["seen_updates"] == seen, state["seen_updates"] - seen)
    before = world_points(hull)
    with selected(hull):
        bpy.ops.object.transform_apply(location=False, rotation=True, scale=True)
    bpy.context.view_layer.update()
    check("apply_on_a_parented_holder_keeps_the_world_shape", same_world(before, world_points(hull)),
          described(before, world_points(hull)))


def native_quiet():
    """Blender settles a holder that only moved as detail_frame._quiet does; anything else reaches Python."""
    fresh()
    state = detail_frame._state
    check("native_quiet_is_present", detail_evidence.native_quiet())
    hull = cube(scale=(1.5, 1.0, 0.5))
    detail_ui.apply_panels(bpy.context, hull, RAISED)
    bpy.context.view_layer.update()
    hull.location.z += 0.25   # Settled once (the Add's own record) before the arms are compared.
    bpy.context.view_layer.update()
    calls = [0]
    python_quiet = detail_frame._quiet

    def counted(*args):
        calls[0] += 1
        return python_quiet(*args)

    def kept():
        return tuple(hull[detail_frame.BASIS].to_list())

    def rows():
        return tuple(value for row in hull.matrix_basis[:3] for value in row)

    detail_frame._quiet = counted
    try:
        for arm in ("native", "python"):
            detail_evidence.python_walk[0] = arm == "python"
            record, visits, full, before = hull[detail_frame.SEEN], state["visits"], state["full"], calls[0]
            held = hull[detail_frame.BASIS]   # A reference kept across the move: the property is updated in place.
            hull.location.x += 0.75
            hull.rotation_euler.z += 0.3
            hull.scale.y *= 1.25
            bpy.context.view_layer.update()
            check("a_move_alone_follows_%s" % arm, kept() == rows() and tuple(held.to_list()) == rows()
                  and hull[detail_frame.SEEN] == record
                  and state["visits"] == visits + 1 and state["full"] == full
                  and detail_frame._bindings.get(hull.session_uid) == detail_frame._binding(hull)
                  and calls[0] - before == (1 if arm == "python" else 0),
                  (kept(), rows(), state["visits"] - visits, state["full"] - full, calls[0] - before))
        detail_evidence.python_walk[0] = False
        # A vertex changed by a script, then a move: the full check (the change arrives as a geometry update).
        coords = [0.0] * (3 * len(hull.data.vertices))
        hull.data.vertices.foreach_get("co", coords)
        coords[0] += 0.25
        hull.data.vertices.foreach_set("co", coords)
        full = state["full"]
        hull.location.y += 0.5
        bpy.context.view_layer.update()
        check("a_script_vertex_change_reaches_the_full_check", state["full"] == full + 1, state["full"] - full)
        # A record whose sampled positions no longer match the mesh (a property write: no update at all), then a
        # move alone: Blender's quiet case declines on the samples and Python's check decides.
        record = json.loads(hull[detail_frame.SEEN])
        record["v"][0][0] += 0.125
        hull[detail_frame.SEEN] = json.dumps(record)
        before, full = calls[0], state["full"]
        hull.location.y += 0.5
        bpy.context.view_layer.update()
        check("samples_that_no_longer_match_reach_the_python_check", calls[0] == before + 1
              and state["full"] == full + 1, (calls[0] - before, state["full"] - full))
        # A sample written as an integer past int64's range: Python reads its value, and so must Blender (never a
        # narrowed -1 that happens to match the mesh).
        record = json.loads(hull[detail_frame.SEEN])
        index = next((i for i, point in enumerate(record["v"]) if point[0] == -1.0), 0)
        record["v"][index][0] = 18446744073709551615
        hull[detail_frame.SEEN] = json.dumps(record)
        before, full = calls[0], state["full"]
        hull.location.y += 0.5
        bpy.context.view_layer.update()
        check("an_integer_past_int64_in_the_samples_reaches_the_python_check", calls[0] == before + 1
              and state["full"] == full + 1, (calls[0] - before, state["full"] - full))
        # A record with an unreadable entry is not whole: the full check rewrites it.
        record = json.loads(hull[detail_frame.SEEN])
        record["mods"]["not a uid"] = {"a": "unreadable"}
        hull[detail_frame.SEEN] = json.dumps(record)
        before, full = calls[0], state["full"]
        hull.location.y += 0.5
        bpy.context.view_layer.update()
        check("a_record_not_whole_reaches_the_python_check", calls[0] == before + 1 and state["full"] == full + 1
              and "not a uid" not in json.loads(hull[detail_frame.SEEN])["mods"],
              (calls[0] - before, state["full"] - full))
    finally:
        detail_frame._quiet = python_quiet
        detail_evidence.python_walk[0] = False


def main():
    try:
        if not hasattr(bpy.types, "ANGELO_OT_detail_panels"):
            detail_ui.register()   # The add-on is not enabled in a factory-startup background run.
        for phase in (flat_apply, repeated_copies, native_updates, native_quiet):
            REPORT["phase"] = phase.__name__
            try:
                phase()
            except Exception:
                check("phase_" + phase.__name__, False, traceback.format_exc())
        REPORT["phase"] = "complete"
        REPORT["failed_checks"] = [name for name, passed in REPORT["checks"].items() if not passed]
        REPORT["success"] = bool(REPORT["checks"]) and not REPORT["failed_checks"]
    except Exception:
        REPORT["error"] = traceback.format_exc()
    (OUT / "detail-evidence.json").write_text(json.dumps(REPORT, indent=1, default=float), encoding="utf-8")
    print("ANGELO_DETAIL_EVIDENCE", "PASS" if REPORT["success"] else "FAIL", REPORT.get("failed_checks"))
    sys.exit(0 if REPORT["success"] else 1)


main()
