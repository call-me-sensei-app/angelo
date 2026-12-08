# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Detail Kit's frame in the running app (doc/angelo/detail_kit.rst, ``detail_frame``).

Background. The frame is frozen at Add: a mirrored object raises outward, a moved, turned or rescaled object keeps its
detail, and the group reads no transform of its own object. Apply Transform moves the transform into the mesh and the
frame follows, so the world shape stays: rotation and scale, a mirrored object, Apply All on a centimetre import and
far from the origin, the child of an animated parent after a frame change, and a data-API apply followed by a move in
the same script, or written as raw positions with no update tag. A modifier copied or linked from another object takes
its new object's axes, including a repeated copy, Undo and Redo, and a same-batch transfer. Duplicate Modifier keeps
the frame. A v10 record keeps its linked frame on reopen and a malformed record is repaired on Apply.
A worker thread (a preview job's graph) writes nothing. Apply on one of several paneled
objects, and after a rename. Round dimensions exactly at a size threshold keep their panels through Apply at many
turns. Every case is a held-out shape the handler was not built on. Writes detail-frame.json under ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import hashlib
import json
import tempfile
import threading
import traceback
import types
from pathlib import Path

import bpy
import numpy as np

from angelo_agent import detail_frame, detail_frame_life, detail_spec, detail_system, detail_ui, program_undo  # noqa: E402,E501
from angelo_agent.detail_frame_record import sample_indices  # noqa: E402
from benchmark_blender_detail_bounds import V11_WALK_FLOOR, V11_WALK_PER_HOLDER  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-detail-frame"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = {"phase": "start", "success": False, "checks": {}, "details": {}}
TOP = {"faces": "FACING", "direction": [0.0, 0.0, 1.0], "angle": 5.0, "raise_chance": 1.0, "recess_chance": 0.0,
       "panel_size": 0.5}


def check(name, passed, detail=""):
    REPORT["checks"][name] = bool(passed)
    REPORT["details"][name] = str(detail)


def fresh():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def evaluated(obj):
    """World positions, face count and the top faces' world corner lists of ``obj``'s evaluated mesh."""
    source = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mesh = source.to_mesh()
    try:
        co = detail_system._world_points(mesh, obj.matrix_world)
        role = detail_system._attribute(mesh, detail_spec.ROLE_ATTRIBUTE, "FACE")
        tops = [[co[v] for v in poly.vertices] for poly in mesh.polygons
                if role is not None and role[poly.index] == detail_spec.ROLES["top"]]
        return co, len(mesh.polygons), tops
    finally:
        source.to_mesh_clear()


def local_digest(obj):
    """The evaluated mesh in the object's own space: what the modifier made, wherever the object stands."""
    source = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mesh = source.to_mesh()
    try:
        co = np.zeros(len(mesh.vertices) * 3)
        mesh.vertices.foreach_get("co", co)
        return hashlib.sha256(np.round(co, 5).tobytes()).hexdigest() + ":%d" % len(mesh.polygons)
    finally:
        source.to_mesh_clear()


def world_shape(obj):
    co, faces, _ = evaluated(obj)
    return co, faces


def moved(before, after, shift=(0.0, 0.0, 0.0)):
    """How far ``after`` is from ``before`` moved by ``shift`` (inf when the counts differ)."""
    if before[1] != after[1] or before[0].shape != after[0].shape:
        return float("inf")
    return float(np.abs(before[0] + np.asarray(shift) - after[0]).max())


def same_world(before, after, shift=(0.0, 0.0, 0.0), tolerance=1e-4):
    return moved(before, after, shift) < tolerance


def described(before, after, shift=(0.0, 0.0, 0.0)):
    return "%d -> %d faces, max move %.6g" % (before[1], after[1], moved(before, after, shift))


def selected(*objects):
    return bpy.context.temp_override(active_object=objects[0], object=objects[0], selected_objects=list(objects),
                                     selected_editable_objects=list(objects))


def apply_transform(obj, location=False, **parts):
    with selected(obj):
        bpy.ops.object.transform_apply(location=location, **parts)
    bpy.context.view_layer.update()


def is_applied(obj, location=False):
    """The applied parts really moved into the mesh: no rotation or scale left (nor location, when applied)."""
    basis = np.array(obj.matrix_basis)
    return np.allclose(basis[:3, :3], np.eye(3), atol=1e-6) and (not location or np.allclose(basis[:3, 3], 0.0))


def axes_are(obj, mods):
    world = np.array(obj.matrix_world)[:3, :3]
    return bool(mods) and all(np.allclose(detail_frame._axes(mod), world, atol=1e-6) for mod in mods)


def cube(location=(0.0, 0.0, 0.0), scale=(1.0, 1.0, 1.0), rotation=(0.0, 0.0, 0.0)):
    bpy.ops.mesh.primitive_cube_add(size=2.0, location=location)
    obj = bpy.context.active_object
    obj.scale, obj.rotation_euler = scale, rotation
    bpy.context.view_layer.update()
    return obj


def outward_tops(obj):
    """Each panel top's rendered normal (its winding normal in world space, flipped on a mirrored object) points up."""
    _, _, tops = evaluated(obj)
    sign = 1.0 if np.linalg.det(np.array(obj.matrix_world)[:3, :3]) > 0 else -1.0
    ups = []
    for top in tops:
        points = np.array(top)
        normal = np.cross(points[1] - points[0], points[2] - points[0])
        ups.append(sign * normal[2] / max(np.linalg.norm(normal), 1e-12))
    return len(ups) > 0 and min(ups) > 0.9


def frozen():
    """A mirrored object keeps raises outward, a moved or turned object keeps its detail, no live transform."""
    fresh()
    left = cube(scale=(-1.0, 1.0, 1.0))   # A mirrored part.
    receipt = detail_ui.apply_panels(bpy.context, left, dict(TOP, greeble_chance=1.0))
    co, _, tops = evaluated(left)
    top = max(float(np.mean(np.array(t)[:, 2])) for t in tops) if tops else 0.0
    check("mirrored_raises_outward", receipt["bounds"][1][2] > 1.0 + 1e-4 and top > 1.0 + 1e-4
          and float(co[:, 2].max()) > 1.0 and float(co[:, 2].min()) >= -1.0 - 1e-4,
          "top %.4f, highest panel %.4f" % (receipt["bounds"][1][2], top))
    check("mirrored_tops_face_out", outward_tops(left))
    group = left.modifiers[receipt["modifier"]].node_group
    check("no_live_transform", not [n for n in group.nodes if n.bl_idname in {"GeometryNodeSelfObject",
                                                                              "GeometryNodeObjectInfo"}])
    before = local_digest(left)
    left.location, left.rotation_euler = (5.0, 2.0, 1.0), (0.3, 0.9, 0.2)
    left.scale = (-2.0, 1.0, 1.0)   # Moved, turned and scaled after Add: the same detail on the same faces.
    bpy.context.view_layer.update()
    check("moved_object_keeps_its_detail", local_digest(left) == before)


def applied():
    """Apply Transform by every route keeps the world shape."""
    for label, scale, rotation in (("scaled", (2.0, 1.0, 0.5), (0.0, 0.0, 0.6)), ("mirrored", (-1.0, 1.0, 1.0),
                                                                                (0.0, 0.0, 0.0))):
        fresh()
        obj = cube(scale=scale, rotation=rotation)
        detail_ui.apply_panels(bpy.context, obj, TOP)
        before = world_shape(obj)
        apply_transform(obj, rotation=True, scale=True)
        after = world_shape(obj)
        check("apply_%s_keeps_the_world_shape" % label, is_applied(obj) and same_world(before, after),
              described(before, after))
    for label, size, location, scale in (("an_import", 100.0, (3.0, 2.0, 1.0), 0.01),   # The doc's centimetre import.
                                         ("far_from_the_origin", 0.1, (300.0, 0.0, 0.0), 1.0),
                                         ("a_kilometre_out", 2.0, (2000.0, 0.0, 0.0), 1.0)):
        fresh()
        bpy.ops.mesh.primitive_plane_add(size=size, location=location, rotation=(0.0, 0.0, 0.4))
        plane = bpy.context.active_object
        plane.scale = (scale, scale, scale)
        bpy.context.view_layer.update()
        detail_ui.apply_panels(bpy.context, plane, {"panel_size": 0.1 * size * scale / 2.0, "greeble_chance": 1.0})
        before = world_shape(plane)
        apply_transform(plane, location=True, rotation=True, scale=True)   # Apply All, in float32.
        after = world_shape(plane)
        reach = max(float(np.abs(before[0]).max()), 1.0)
        check("apply_all_on_%s_keeps_the_world_shape" % label, is_applied(plane, location=True)
              and same_world(before, after, tolerance=1e-5 * reach),
              described(before, after))


def at_thresholds():
    """Round dimensions put a size test exactly on its threshold: a 2:1 top (the strip ratio), a 5:2 top (a strip
    count of 2.5) and, at Variation 0, faces exactly the panel size's square. Apply Transform at many turns leaves
    float noise there; the panels stay as they were (detail_spec.SIZE_SLACK)."""
    misses = []
    for label, scale in (("2:1", (2.0, 1.0, 0.5)), ("5:2", (2.5, 1.0, 0.5)), ("square", (1.0, 1.0, 0.5))):
        for step in range(12):
            fresh()
            obj = cube(scale=scale, rotation=(0.0, 0.0, 0.05 + 0.29 * step))
            detail_ui.apply_panels(bpy.context, obj, dict(TOP, variation=0.0, greeble_chance=0.0))
            before = world_shape(obj)
            apply_transform(obj, rotation=True, scale=True)
            after = world_shape(obj)
            if not (is_applied(obj) and same_world(before, after)):
                misses.append("%s turn %d: %s" % (label, step, described(before, after)))
    check("apply_at_a_size_threshold_keeps_the_panels", not misses, "; ".join(misses[:4]))


def parented():
    """The child of an animated parent, applied after a frame change; a data-API apply followed by a move."""
    fresh()
    parent = bpy.data.objects.new("Rig", None)
    bpy.context.scene.collection.objects.link(parent)
    for frame, angle in ((1, 0.0), (20, 1.2)):
        parent.rotation_euler = (0.0, 0.0, angle)
        parent.keyframe_insert("rotation_euler", frame=frame)
    bpy.context.scene.frame_set(1)
    hull = cube(location=(3.0, 0.0, 0.0), scale=(2.0, 1.0, 0.5))
    hull.parent = parent
    bpy.context.view_layer.update()
    detail_ui.apply_panels(bpy.context, hull, TOP)
    bpy.context.scene.frame_set(12)   # A frame change runs no update handler: the record still holds frame 1.
    before = world_shape(hull)
    apply_transform(hull, scale=True)
    after = world_shape(hull)
    check("child_of_an_animated_parent_applied_after_a_frame_change",
          np.allclose(hull.scale, 1.0) and same_world(before, after),
          described(before, after))

    # A script's own apply (Mesh.transform, or raw positions with no update tag) is reported, never followed: the
    # samples cannot tell it from an edit batched with a matching scale. The frame stays; Ctrl+A is the route.
    fresh()
    obj = cube(location=(1.0, 2.0, 0.5), scale=(3.0, 1.0, 1.0), rotation=(0.0, 0.0, 0.7))
    detail_ui.apply_panels(bpy.context, obj, TOP)
    kept = frames(obj)
    obj.data.transform(obj.matrix_basis)   # "Apply, then put it on the floor": no evaluation in between.
    obj.matrix_basis.identity()
    obj.location.z = 4.0
    bpy.context.view_layer.update()
    check("a_script_apply_then_a_move_keeps_the_frame_and_is_reported", frames(obj) == kept and reported(obj),
          frames(obj))

    fresh()
    obj = cube(location=(1.0, 2.0, 0.5), scale=(3.0, 1.0, 1.0), rotation=(0.0, 0.0, 0.7))
    untagged_apply(obj, "an_untagged_position_apply_keeps_the_frame_and_is_reported")

    mesh = bpy.data.meshes.new("Corner-origin quad")
    mesh.from_pydata([(0, 0, 0), (1, 0, 0), (1, 2, 0), (0, 2, 0)], [], [(0, 1, 2, 3)])
    for label, scale in (("within_its_plane", (2.3, 0.8, 1.0)), ("across_its_plane", (2.3, 0.8, 1.4))):
        quad = bpy.data.objects.new("Quad " + label, mesh.copy())
        bpy.context.scene.collection.objects.link(quad)
        quad.scale = scale
        bpy.context.view_layer.update()
        untagged_apply(quad, "an_untagged_flat_apply_%s_keeps_the_frame_and_is_reported" % label)


def frames(obj):
    return [detail_frame._axes(mod).round(6).tolist() for mod in detail_frame.frame_mods(obj)]


def reported(obj):
    return (obj.session_uid, detail_frame.APPLY_SEEN) in detail_frame._state["logged"]


def untagged_apply(obj, assertion):
    detail_ui.apply_panels(bpy.context, obj, TOP)
    kept = frames(obj)
    linear = np.array(obj.matrix_basis)[:3, :3]
    points = np.array([v.co for v in obj.data.vertices]) @ linear.T
    obj.data.vertices.foreach_set("co", points.astype(np.float32).ravel())
    obj.rotation_euler, obj.scale = (0.0, 0.0, 0.0), (1.0, 1.0, 1.0)
    bpy.context.view_layer.update()
    obj.data.update()   # Tagged later (a person's next edit, a save).
    bpy.context.view_layer.update()
    check(assertion, is_applied(obj) and frames(obj) == kept and reported(obj), frames(obj))


def copied():
    """Copy and Link Modifiers take the target's axes; Duplicate Modifier keeps the frame."""
    fresh()
    source = cube()
    receipt = detail_ui.apply_panels(bpy.context, source, {"panel_size": 0.5})
    target = cube(location=(5.0, 0.0, 0.0), scale=(3.0, 3.0, 3.0))
    with selected(source, target):
        bpy.ops.object.modifier_copy_to_selected(modifier=receipt["modifier"])
    bpy.context.view_layer.update()
    check("copied_modifier_takes_its_objects_axes", axes_are(target, detail_frame.frame_mods(target)),
          [detail_frame._axes(mod).round(3).tolist() for mod in detail_frame.frame_mods(target)])

    # Copy to Selected onto an object whose own panels modifier was removed: the record knew the uid.
    lost = cube(location=(-5.0, 0.0, 0.0), rotation=(0.0, 0.0, 0.9))
    gone = detail_ui.apply_panels(bpy.context, lost, {"panel_size": 0.5})
    lost.modifiers.remove(lost.modifiers[gone["modifier"]])
    bpy.context.view_layer.update()
    with selected(source, lost):
        bpy.ops.object.modifier_copy_to_selected(modifier=receipt["modifier"])
    bpy.context.view_layer.update()
    check("copy_onto_an_object_that_lost_its_panels", axes_are(lost, detail_frame.frame_mods(lost)),
          [detail_frame._axes(mod).round(3).tolist() for mod in detail_frame.frame_mods(lost)])

    # Ctrl+L onto an object that already has panels: the copy's uid is one the target has seen.
    fresh()
    source = cube()
    detail_ui.apply_panels(bpy.context, source, {"panel_size": 0.5})
    target = cube(location=(6.0, 0.0, 0.0), scale=(2.0, 2.0, 2.0), rotation=(0.0, 0.0, 1.5708))
    detail_ui.apply_panels(bpy.context, target, {"panel_size": 0.5})
    with selected(source, target):
        bpy.ops.object.make_links_data(type="MODIFIERS")
    bpy.context.view_layer.update()
    linked = detail_frame.frame_mods(target)
    check("linked_modifiers_take_their_objects_axes", axes_are(target, linked),
          [detail_frame._axes(mod).round(3).tolist() for mod in linked])

    # Duplicate Modifier after the object turned: the same detail twice, in the frame of Add.
    source.rotation_euler = (0.0, 0.0, 0.8)
    bpy.context.view_layer.update()
    first = detail_frame.frame_mods(source)[0]
    with bpy.context.temp_override(active_object=source, object=source):
        bpy.ops.object.modifier_copy(modifier=first.name)
    bpy.context.view_layer.update()
    pair = detail_frame.frame_mods(source)
    check("duplicate_modifier_keeps_its_frame", len(pair) == 2 and all(
        np.allclose(detail_frame._axes(mod), np.eye(3), atol=1e-6) for mod in pair),
        [detail_frame._axes(mod).round(3).tolist() for mod in pair])

    # Ctrl+L onto more objects than the old update walk could read: every target gets its own axes.
    fresh()
    source = cube()
    detail_ui.apply_panels(bpy.context, source, {"panel_size": 0.5})
    size = V11_WALK_FLOOR + V11_WALK_PER_HOLDER + 1  # One original holder.
    targets = [cube(location=(4.0 * i, 6.0, 0.0), rotation=(0.0, 0.0, 0.2 * i)) for i in range(1, size + 1)]
    bpy.context.view_layer.update()
    with selected(source, *targets):
        bpy.ops.object.make_links_data(type="MODIFIERS")
    bpy.context.view_layer.update()
    missed = [obj.name for obj in targets if not axes_are(obj, detail_frame.frame_mods(obj))]
    held = set(detail_frame.holders())
    check("links_onto_many_objects_at_once_take_their_axes", not missed
          and all(obj in held for obj in targets), missed)


def repeated_copy():
    fresh()
    program_undo.keep_background_document()
    bpy.context.preferences.edit.use_global_undo = True
    source = cube()
    detail_ui.apply_panels(bpy.context, source, TOP)
    target = cube(location=(6.0, 0.0, 0.0), scale=(3.0, 1.5, 2.0))
    with selected(source, target):
        bpy.ops.object.make_links_data(type="MODIFIERS")
    bpy.context.view_layer.update()
    check("first_copy_sets_target_axes", axes_are(target, detail_frame.frame_mods(target)))

    name = target.name
    marker = target.modifiers.new("Before second copy", "TRIANGULATE").name
    target.modifiers[marker].show_viewport = False
    bpy.context.view_layer.update()
    bpy.ops.ed.undo_push(message="Before second Copy Modifiers")
    with selected(source, target):
        copied = bpy.ops.object.make_links_data("EXEC_DEFAULT", True, type="MODIFIERS")
    bpy.context.view_layer.update()
    check("second_copy_keeps_target_axes", "FINISHED" in copied and marker not in target.modifiers
          and axes_are(target, detail_frame.frame_mods(target)), copied)
    for label, action, restored in (("undo", bpy.ops.ed.undo, True), ("redo", bpy.ops.ed.redo, False)):
        with bpy.context.temp_override(window=bpy.context.window_manager.windows[0]):
            stepped = action()
        bpy.context.view_layer.update()
        target = bpy.data.objects[name]
        check("second_copy_" + label + "_keeps_target_axes",
              "FINISHED" in stepped and (marker in target.modifiers) == restored
              and axes_are(target, detail_frame.frame_mods(target)), stepped)


def records():
    """A record deleted or replaced by hand keeps the object's own frames; a worker thread writes nothing."""
    fresh()
    obj = cube(scale=(2.0, 1.0, 1.0), rotation=(0.0, 0.0, 0.5))
    detail_ui.apply_panels(bpy.context, obj, TOP)
    kept = [detail_frame._axes(mod) for mod in detail_frame.frame_mods(obj)]
    for label, value in (("deleted", None), ("not_text", 5), ("not_json", "{"), ("bad_field", '{"b": 5, "mods": {}}')):
        if value is None:
            del obj[detail_frame.SEEN]
        else:
            obj[detail_frame.SEEN] = value
        obj.rotation_euler.z += 0.3
        bpy.context.view_layer.update()
        check("record_%s_by_hand_keeps_the_frame" % label, all(
            np.allclose(detail_frame._axes(mod), axes) for mod, axes in zip(detail_frame.frame_mods(obj), kept))
            and isinstance(obj.get(detail_frame.SEEN), str))

    stamp = obj.get(detail_frame.SEEN)
    obj.location.x += 1.0
    done = []
    graph = types.SimpleNamespace(updates=())   # A graph stand-in, so the thread guard is what refuses.
    thread = threading.Thread(target=lambda: done.append(detail_frame_life.on_update(bpy.context.scene, graph)))
    thread.start()
    thread.join()
    check("worker_thread_writes_nothing", done == [None] and obj.get(detail_frame.SEEN) == stamp)
    bpy.context.view_layer.update()
    malformed = json.loads(obj[detail_frame.SEEN])
    malformed["v"] = malformed["v"][:2]
    obj[detail_frame.SEEN] = json.dumps(malformed)
    # Bake before evaluating so an operator's pre-call refresh cannot repair the record first.
    obj.data.transform(obj.matrix_basis)
    obj.matrix_basis.identity()
    bpy.context.view_layer.update()
    repaired = json.loads(obj[detail_frame.SEEN])
    # Damaged samples are no evidence: the script's apply is not followed (the frames stay), the record is repaired.
    check("a_script_apply_over_damaged_samples_keeps_the_frame_and_repairs_the_record", is_applied(obj)
          and all(np.allclose(detail_frame._axes(mod), axes) for mod, axes in zip(detail_frame.frame_mods(obj), kept))
          and len(repaired["v"]) == len(sample_indices(len(obj.data.vertices))) and repaired["r"] == 2, repaired)


def legacy_record():
    fresh()
    source = cube()
    detail_ui.apply_panels(bpy.context, source, TOP)
    target = cube(location=(6.0, 0.0, 0.0), scale=(3.0, 2.0, 0.5))
    with selected(source, target):
        bpy.ops.object.make_links_data(type="MODIFIERS")
    bpy.context.view_layer.update()
    check("legacy_fixture_starts_with_target_axes", axes_are(target, detail_frame.frame_mods(target)))
    target.location.y += 4.0
    target.scale *= 1.5
    bpy.context.view_layer.update()
    mod = detail_frame.frame_mods(target)[0]
    axes = detail_frame._axes(mod)
    name, uid, path = target.name, str(mod.persistent_uid), OUT / "frame-v10.blend"
    seen = json.loads(target[detail_frame.SEEN])
    seen["b"] = [list(row) for row in target.matrix_basis]
    seen["mods"] = {key: entry["a"] for key, entry in seen["mods"].items()}
    target[detail_frame.SEEN] = json.dumps(seen)
    del target[detail_frame.BASIS]
    detail_frame.unregister()   # Save the old format itself; the reopened file must do the migration.
    try:
        bpy.ops.wm.save_as_mainfile(filepath=str(path))
    finally:
        detail_frame.register()
    bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=False, use_scripts=False)
    target = bpy.data.objects[name]
    target.location.x += 1.0   # Migrate on the first touch if the load did not evaluate this holder.
    bpy.context.view_layer.update()
    mod = detail_frame.frame_mods(target)[0]
    record = json.loads(target[detail_frame.SEEN])
    entry = record["mods"][uid]
    # An older record is no record of this schema: the live frame is kept (never reset) and written as version 2.
    check("an_older_record_keeps_the_live_frame_through_reopen", np.allclose(detail_frame._axes(mod), axes)
          and record.get("r") == 2 and isinstance(entry, dict) and np.allclose(entry["a"], axes), entry)


def many():
    """Twenty paneled objects: an unrelated drag and a bulk move of unrelated objects run no full check; Apply on one
    of them keeps its world shape; renaming a panels group and File Revert keep the frame followed."""
    fresh()
    hulls = [cube(location=(4.0 * i, 0.0, 0.0), scale=(1.0 + i % 4, 1.0, 0.5), rotation=(0.0, 0.0, 0.3 * i))
             for i in range(20)]
    for hull in hulls:
        detail_ui.apply_panels(bpy.context, hull, TOP)
    mesh = bpy.data.meshes.new("Unrelated mesh")
    size = V11_WALK_PER_HOLDER * (len(hulls) + 1) + V11_WALK_FLOOR + 1  # Include the later transfer's donor.
    others = [bpy.data.objects.new("Unrelated", mesh) for _ in range(size)]
    for other in others:
        bpy.context.scene.collection.objects.link(other)
    bpy.context.view_layer.update()
    state = detail_frame._state
    full, reads, visits = state["full"], state["reads"], state["visits"]
    others[0].location.x += 1.0   # One unrelated drag step.
    bpy.context.view_layer.update()
    for other in others:          # Then more unrelated objects than the old walk cutoff.
        other.location.z += 0.5
    bpy.context.view_layer.update()
    check("unrelated_updates_run_no_full_check", state["full"] == full and state["reads"] == reads
          and state["visits"] == visits, "full checks %d, holder reads %d, holders looked at %d" % (
              state["full"] - full, state["reads"] - reads, state["visits"] - visits))

    source = hulls[0]
    donor, receiver = cube(), cube(scale=(2.0, 3.0, 1.0), rotation=(0.0, 0.0, 0.4))
    with selected(source, donor):
        bpy.ops.object.make_links_data(type="MODIFIERS")
    bpy.context.view_layer.update()
    mod = detail_frame.frame_mods(donor)[0]
    group, users, groups = mod.node_group, mod.node_group.users, len(bpy.data.node_groups)
    donor.modifiers.remove(mod)
    receiver.modifiers.new("Transferred panels", "NODES").node_group = group
    for other in others:
        other.location.x += 0.5
    bpy.context.view_layer.update()
    held = set(detail_frame.holders())
    check("same_count_transfer_follows_the_new_holder", group.users == users and len(bpy.data.node_groups) == groups
          and donor not in held and detail_frame.SEEN not in donor and receiver in held
          and detail_frame.SEEN in receiver and axes_are(receiver, detail_frame.frame_mods(receiver)),
          (users, group.users))
    full = state["full"]
    for hull in hulls:            # Every holder moved and turned: their meshes are unchanged, so no full check.
        hull.location.y += 1.0
        hull.rotation_euler.z += 0.1
    bpy.context.view_layer.update()
    check("moved_holders_run_no_full_check", state["full"] == full, "full checks %d" % (state["full"] - full))
    before = world_shape(hulls[2])
    apply_transform(hulls[2], rotation=True, scale=True)
    after = world_shape(hulls[2])
    check("apply_on_one_of_several_keeps_the_world_shape", is_applied(hulls[2]) and same_world(before, after),
          "%d holders; %s" % (len(detail_frame.holders()), described(before, after)))
    group = detail_frame.frame_mods(hulls[3])[0].node_group
    group.name = "Renamed Panels"
    bpy.context.view_layer.update()
    before = world_shape(hulls[3])
    apply_transform(hulls[3], rotation=True, scale=True)
    after = world_shape(hulls[3])
    check("apply_after_a_group_rename_keeps_the_world_shape", is_applied(hulls[3]) and same_world(before, after),
          described(before, after))
    name, path = hulls[1].name, OUT / "frame-revert.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(path))
    bpy.ops.wm.revert_mainfile()   # Every wrapper is new: the holders are read again.
    hull = bpy.data.objects[name]
    before = world_shape(hull)
    apply_transform(hull, rotation=True, scale=True)
    after = world_shape(hull)
    check("apply_after_file_revert_keeps_the_world_shape", is_applied(hull) and same_world(before, after),
          described(before, after))


def broken():
    """A panels group whose Axis X input was removed: not held, and updates never read the holders again; a scene
    that is not the file's writes nothing."""
    fresh()
    obj = cube(scale=(2.0, 1.0, 1.0))
    detail_ui.apply_panels(bpy.context, obj, TOP)
    bpy.context.view_layer.update()
    group = detail_frame.frame_mods(obj)[0].node_group
    group.interface.remove(next(item for item in group.interface.items_tree if getattr(item, "name", "") == "Axis X"))
    bpy.context.view_layer.update()
    obj.data.vertices[0].co.x += 0.01   # A mesh change: the full check finds no readable frame and lets it go.
    obj.data.update()
    bpy.context.view_layer.update()
    reads = detail_frame._state["reads"]
    for step in range(3):
        obj.location.x += 1.0
        bpy.context.view_layer.update()
    extra_reads = detail_frame._state["reads"] - reads
    held = obj in detail_frame.holders()
    # Its saved state is kept while the frame inputs are unavailable (an interface edit may bring them back).
    check("unreadable_frame_is_not_read_on_every_update_and_keeps_its_record", extra_reads == 0 and not held
          and detail_frame.SEEN in obj, "holder reads %d, held %s" % (extra_reads, held))
    stub = types.SimpleNamespace(name=bpy.context.scene.name)   # Named like the file's scene, not the file's.
    stamp = obj.get(detail_frame.SEEN)
    obj.location.x += 1.0   # Unevaluated: a real update would refresh the record; the foreign scene must not.
    graph = types.SimpleNamespace(updates=())
    check("a_scene_not_of_the_file_writes_nothing", detail_frame_life.on_update(stub, graph) is None
          and obj.get(detail_frame.SEEN) == stamp)

    fresh()   # N1: A and B paneled at identity, B scaled (not applied), then Ctrl+L: B's copy takes B's axes.
    source = cube()
    detail_ui.apply_panels(bpy.context, source, {"panel_size": 0.5})
    target = cube(location=(6.0, 0.0, 0.0))
    detail_ui.apply_panels(bpy.context, target, {"panel_size": 0.5})
    target.scale = (3.0, 3.0, 3.0)
    bpy.context.view_layer.update()
    with selected(source, target):
        bpy.ops.object.make_links_data(type="MODIFIERS")
    bpy.context.view_layer.update()
    check("a_coinciding_copy_takes_its_objects_axes", axes_are(target, detail_frame.frame_mods(target)),
          [detail_frame._axes(mod).round(3).tolist() for mod in detail_frame.frame_mods(target)])


def no_panels():
    """A file without the kit pays one node-group count per update: no object is looked at, the groups are read again
    only when their count changes, and the first panels group made is found on the next update."""
    fresh()
    for index in range(40):
        bpy.data.node_groups.new("Unrelated %d" % index, "GeometryNodeTree")
    mesh = bpy.data.meshes.new("Unrelated mesh")
    others = [bpy.data.objects.new("Unrelated", mesh) for _ in range(300)]
    for other in others:
        bpy.context.scene.collection.objects.link(other)
    bpy.context.view_layer.update()
    state = detail_frame._state
    scans, visits, full = state["scans"], state["visits"], state["full"]
    for step in range(3):
        for other in others:
            other.location.z += 0.5
        bpy.context.view_layer.update()
    check("a_file_without_panels_looks_at_nothing", state["scans"] == scans and state["visits"] == visits
          and state["full"] == full, "group scans %d, holders %d, full checks %d" % (
              state["scans"] - scans, state["visits"] - visits, state["full"] - full))
    hull = cube(scale=(2.0, 1.0, 0.5))
    detail_ui.apply_panels(bpy.context, hull, TOP)
    bpy.context.view_layer.update()
    before = world_shape(hull)
    apply_transform(hull, scale=True)
    after = world_shape(hull)
    check("first_panels_in_a_file_are_followed", is_applied(hull) and same_world(before, after),
          described(before, after))


def main():
    try:
        if not hasattr(bpy.types, "ANGELO_OT_detail_panels"):
            detail_ui.register()   # The add-on is not enabled in a factory-startup background run.
        for phase in (no_panels, frozen, applied, at_thresholds, parented, copied, repeated_copy, records, legacy_record,
                      many, broken):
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
    (OUT / "detail-frame.json").write_text(json.dumps(REPORT, indent=1, default=float), encoding="utf-8")
    print("ANGELO_DETAIL_FRAME", "PASS" if REPORT["success"] else "FAIL", REPORT.get("failed_checks"))
    sys.exit(0 if REPORT["success"] else 1)


main()
