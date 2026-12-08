# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The panels frame at Blender's operation boundaries, one phase per class of the third complete audit
(doc/angelo/detail_kit.rst, "Native frame"). Background.

* Apply Scale on a selected parent and its child: each bake is planned with the matrix it uses, after the parent's.
* Multi-user Apply where a user would be skipped (a zero scale axis, active or not): refused before anything changes.
* (A shared Apply that would move a user: test_blender_detail_shared_apply.)
* Affect Only Origins through a lost axis: the step is not followed, so the mesh and frames stay where they were;
  two users of one mesh scaled apart: the same; a valid step keeps the world shape (Cancel: the GUI suite).
* Convert refused on one of two pending frames: neither object changes.
* Convert to Mesh and Visual Geometry to Objects on a pending raw assignment: placed first, as Apply Modifier is.
* Copies onto an object of another type are refused.

Writes detail-frame-boundaries.json under ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import traceback
from pathlib import Path

import bpy
import numpy as np

from angelo_agent import detail_frame, detail_ui  # noqa: E402
from detail_evidence_support import (  # noqa: E402
    REPORT, RAISED, acknowledged, check, cube, fresh, handler_away, height, plane, same_world, selected,
    world_points)

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-detail-frame-boundaries"))
OUT.mkdir(parents=True, exist_ok=True)


def axes_of(obj):
    return [detail_frame._axes(mod).round(5).tolist() for mod in detail_frame.frame_mods(obj)]


def positions(obj):
    return [tuple(v.co) for v in obj.data.vertices]


def parent_and_child():
    """Separate meshes, parent at Z scale 2 and child at Z scale 3, both selected for Apply Scale: the child's bake
    is planned from its channels after the parent's Apply changed them."""
    fresh()
    parent = cube(scale=(1.0, 1.0, 2.0))
    parent.name = "Parent"
    child = plane(location=(0.0, 0.0, 3.0), scale=(1.0, 1.0, 3.0))
    child.name = "Child"
    child.parent = parent
    bpy.context.view_layer.update()
    detail_ui.apply_panels(bpy.context, child, RAISED)
    bpy.context.view_layer.update()
    before, relief = world_points(child), height(child)
    with selected(parent, child):
        done = bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    bpy.context.view_layer.update()
    check("apply_scale_on_a_parent_and_its_child_keeps_the_childs_world_shape", "FINISHED" in done
          and same_world(before, world_points(child)) and abs(height(child) - relief) <= 1e-5 * relief
          and acknowledged(child), {"done": str(done), "axes": axes_of(child)})


def skipped_users():
    """Three users of one mesh all selected; one has a zero scale axis, so Apply Rotation would skip it while the
    active user rotates the mesh under it: refused with nothing changed, the singular user active or not."""
    for label, singular_active in (("a_user", False), ("the_active_user", True)):
        fresh()
        first = plane(rotation=(0.0, 0.0, 0.5))
        detail_ui.apply_panels(bpy.context, first, RAISED)
        users = [first]
        for index, scale in ((1, (1.0, 0.0, 1.0)), (2, (1.0, 1.0, 1.0))):
            user = first.copy()
            user.location.x, user.scale = 5.0 * index, scale
            bpy.context.scene.collection.objects.link(user)
            users.append(user)
        bpy.context.view_layer.update()
        mesh, kept = positions(first), [axes_of(user) for user in users]
        order = (users[1], users[0], users[2]) if singular_active else tuple(users)
        try:
            with selected(*order):
                done = str(bpy.ops.object.transform_apply(location=False, rotation=True, scale=False))
        except RuntimeError as error:   # Blender's own "Cannot apply to a multi user" report.
            done = str(error)
        bpy.context.view_layer.update()
        check("multi_user_apply_skipping_%s_is_refused_before_anything_changes" % label,
              "FINISHED" not in done and positions(first) == mesh and [axes_of(user) for user in users] == kept
              and abs(first.rotation_euler.z - 0.5) < 1e-6, done)


def origins(objects, active, scale_to):
    """Resize with Affect Only Origins on the view layer's real selection (transform reads the selected bases)."""
    for obj in bpy.context.view_layer.objects:
        obj.select_set(obj in objects)
    bpy.context.view_layer.objects.active = active
    tools = bpy.context.scene.tool_settings
    tools.use_transform_data_origin = True
    try:
        done = bpy.ops.transform.resize(value=scale_to)
    finally:
        tools.use_transform_data_origin = False
    bpy.context.view_layer.update()
    return done


def origins_steps():
    """Affect Only Origins through a lost axis keeps the last followed state; two users of one mesh scaled about
    their own origins (different compensations) are not followed either; a cancelled step restores exactly."""
    fresh()
    deck = cube(scale=(1.0, 1.0, 2.0))
    detail_ui.apply_panels(bpy.context, deck, RAISED)
    bpy.context.view_layer.update()
    mesh, kept, stamp = positions(deck), axes_of(deck), deck.get(detail_frame.SEEN)
    origins([deck], deck, (1.0, 1.0, 0.0))
    check("origins_through_a_lost_axis_leave_the_mesh_and_frames_alone", positions(deck) == mesh
          and axes_of(deck) == kept and deck.get(detail_frame.SEEN) == stamp, axes_of(deck))

    fresh()
    first = cube(scale=(1.0, 1.0, 2.0))
    detail_ui.apply_panels(bpy.context, first, RAISED)
    second = first.copy()
    bpy.context.scene.collection.objects.link(second)
    second.location.x, second.rotation_euler.x = 5.0, 0.7   # Turned: its compensation for a Z resize differs.
    bpy.context.view_layer.update()
    mesh, kept = positions(first), [axes_of(first), axes_of(second)]
    bpy.context.scene.tool_settings.transform_pivot_point = "INDIVIDUAL_ORIGINS"
    origins([first, second], first, (1.0, 1.0, 0.5))
    check("origins_on_users_needing_different_compensations_leave_the_shared_mesh_alone",
          positions(first) == mesh and [axes_of(first), axes_of(second)] == kept, [axes_of(first), axes_of(second)])

    fresh()
    deck = cube(scale=(1.0, 1.0, 2.0))
    detail_ui.apply_panels(bpy.context, deck, RAISED)
    bpy.context.view_layer.update()
    before, relief = world_points(deck), height(deck)
    origins([deck], deck, (1.0, 1.0, 0.5))
    check("an_admitted_origins_step_keeps_the_world_shape", same_world(before, world_points(deck))
          and abs(height(deck) - relief) <= 1e-5 * relief and acknowledged(deck), axes_of(deck))


def pending_consumers():
    """A raw assignment on a turned object, held, then Convert to Mesh or Visual Geometry to Objects: the pending
    frame is placed first, so the result is what the placed panels make (as with Apply Modifier)."""
    shapes = {}
    for label in ("convert", "visual_geometry", "reference"):
        fresh()
        turner = bpy.data.objects.new("Turner", None)
        bpy.context.scene.collection.objects.link(turner)
        turner.rotation_euler = (0.0, 0.0, 0.6)
        source = cube(location=(0.0, 9.0, 0.0))
        detail_ui.apply_panels(bpy.context, source, RAISED)
        group = detail_frame.frame_mods(source)[0].node_group
        target = cube(location=(6.0, 0.0, 0.0), scale=(1.5, 1.0, 1.0))
        target.name = "Target"
        target.constraints.new("COPY_ROTATION").target = turner
        bpy.context.view_layer.update()

        def assign():
            target.modifiers.new("Raw panels", "NODES").node_group = group
        existing = set(bpy.data.objects)
        if label == "reference":
            assign()
            bpy.context.view_layer.update()   # The add-on places it from the graph.
            with selected(target):
                bpy.ops.object.convert(target="MESH")
        else:
            def assign_then_consume():
                assign()
                with selected(target):
                    if label == "convert":
                        bpy.ops.object.convert(target="MESH")
                    else:
                        bpy.ops.object.visual_geometry_to_objects()
            handler_away(assign_then_consume)
        made = next(obj for obj in bpy.data.objects if obj not in existing and obj.type == "MESH") \
            if label == "visual_geometry" else bpy.data.objects["Target"]
        points = np.array([v.co for v in made.data.vertices]).round(4)
        shapes[label] = sorted(map(tuple, points.tolist()))   # The point set, not only its count and extent.
    unplaced = len(shapes["reference"]) == 8   # A cube's eight corners: no panels at all would also agree.
    check("pending_panels_are_placed_before_convert_and_visual_geometry", not unplaced
          and shapes["convert"] == shapes["reference"] and shapes["visual_geometry"] == shapes["reference"],
          {label: len(points) for label, points in shapes.items()})


def rejected_batch():
    """Convert on two objects with pending panels, one placeable and one whose axis inputs are unusable: refused
    before either changes, the first still pending and unconverted."""
    fresh()
    turner = bpy.data.objects.new("Turner", None)
    bpy.context.scene.collection.objects.link(turner)
    turner.rotation_euler = (0.0, 0.0, 0.6)
    source = cube(location=(0.0, 9.0, 0.0))
    detail_ui.apply_panels(bpy.context, source, RAISED)
    group = detail_frame.frame_mods(source)[0].node_group
    broken = group.copy()
    targets = []
    for index, use in enumerate((group, broken)):
        target = cube(location=(6.0 * (index + 1), 0.0, 0.0), scale=(1.5, 1.0, 1.0))
        target.constraints.new("COPY_ROTATION").target = turner
        targets.append(target)
    bpy.context.view_layer.update()
    records = {}

    def assign_then_convert():
        for target, use in zip(targets, (group, broken)):
            target.modifiers.new("Raw panels", "NODES").node_group = use
        axis = next(item for item in broken.interface.items_tree if getattr(item, "name", "") == "Axis X")
        broken.interface.remove(axis)   # The second one's frame inputs are unusable now.
        bpy.context.view_layer.update()
        records["before"] = [target.get(detail_frame.SEEN) for target in targets]
        try:
            with selected(*targets):
                records["done"] = str(bpy.ops.object.convert(target="MESH"))
        except RuntimeError as error:
            records["done"] = str(error)
        records["after"] = [target.get(detail_frame.SEEN) for target in targets]
    handler_away(assign_then_convert)
    check("a_convert_refused_on_one_pending_frame_changes_no_object", "FINISHED" not in records["done"]
          and records["after"] == records["before"] and all(target.modifiers for target in targets)
          and any(entry.get("p") is True for entry in json.loads(records["after"][0] or "{}").get("mods", {}).values()),
          records["done"])


def pending_on_a_shared_mesh():
    """A raw assignment held on a turned user of a shared mesh, then Apply Modifier without Single User: Blender
    refuses the multi-user apply, and the pending frame is not placed before that refusal (nothing written)."""
    fresh()
    turner = bpy.data.objects.new("Turner", None)
    bpy.context.scene.collection.objects.link(turner)
    turner.rotation_euler = (0.0, 0.0, 0.6)
    source = cube(location=(0.0, 9.0, 0.0))
    detail_ui.apply_panels(bpy.context, source, RAISED)
    group = detail_frame.frame_mods(source)[0].node_group
    target = cube(location=(6.0, 0.0, 0.0), scale=(1.5, 1.0, 1.0))
    target.constraints.new("COPY_ROTATION").target = turner
    twin = target.copy()
    bpy.context.scene.collection.objects.link(twin)
    twin.location.x = 12.0
    bpy.context.view_layer.update()
    state = {}

    def assign_then_apply():
        mod = target.modifiers.new("Raw panels", "NODES")
        mod.node_group = group
        state["record"] = target.get(detail_frame.SEEN)
        state["axes"] = detail_frame._axes(mod).tolist()
        try:
            with bpy.context.temp_override(object=target, active_object=target):
                state["done"] = str(bpy.ops.object.modifier_apply(modifier=mod.name))
        except RuntimeError as error:
            state["done"] = str(error)
        state["record_after"] = target.get(detail_frame.SEEN)
        state["axes_after"] = detail_frame._axes(mod).tolist()
    handler_away(assign_then_apply)
    check("a_refused_shared_apply_modifier_writes_no_pending_frame", "multi-user" in state["done"]
          and state["record_after"] == state["record"] and state["axes_after"] == state["axes"]
          and target.data == twin.data, state["done"])


def singular_frame():
    """Axis inputs edited to a singular frame: the node passes its input through (no NaN position anywhere)."""
    fresh()
    deck = cube()
    detail_ui.apply_panels(bpy.context, deck, RAISED)
    mod = detail_frame.frame_mods(deck)[0]
    ids = detail_frame._inputs(mod)
    getattr(mod.properties.inputs, ids["Axis Z"]).value = (0.0, 0.0, 0.0)
    deck.update_tag()
    bpy.context.view_layer.update()
    points, faces = world_points(deck)
    check("a_singular_frame_passes_the_input_through_with_no_nan", np.isfinite(points).all() and faces == 6
          and len(points) == 8, (faces, len(points)))


def refused_bake_gives_back():
    """A held raw assignment on a turned single-user mesh with shape keys, then Apply Modifier: Blender refuses the
    bake (shape keys), and the pending frame placed for it goes back (sockets and record as they were)."""
    fresh()
    turner = bpy.data.objects.new("Turner", None)
    bpy.context.scene.collection.objects.link(turner)
    turner.rotation_euler = (0.0, 0.0, 0.6)
    source = cube(location=(0.0, 9.0, 0.0))
    detail_ui.apply_panels(bpy.context, source, RAISED)
    group = detail_frame.frame_mods(source)[0].node_group
    target = cube(location=(6.0, 0.0, 0.0), scale=(1.5, 1.0, 1.0))
    target.constraints.new("COPY_ROTATION").target = turner
    target.shape_key_add(name="Basis")
    bpy.context.view_layer.update()
    state = {}

    def assign_then_apply():
        mod = target.modifiers.new("Raw panels", "NODES")
        mod.node_group = group
        state["before"] = (target.get(detail_frame.SEEN), detail_frame._axes(mod).tolist())
        try:
            with bpy.context.temp_override(object=target, active_object=target):
                state["done"] = str(bpy.ops.object.modifier_apply(modifier=mod.name))
        except RuntimeError as error:
            state["done"] = str(error)
        state["after"] = (target.get(detail_frame.SEEN), detail_frame._axes(mod).tolist())
    handler_away(assign_then_apply)
    check("a_bake_refused_for_shape_keys_gives_the_pending_frame_back", "shape keys" in state["done"]
          and state["after"] == state["before"], state["done"])


def other_types():
    """A panels copy onto an object of another type (no frame is kept there) is refused before anything copies."""
    fresh()
    donor = cube()
    receipt = detail_ui.apply_panels(bpy.context, donor, RAISED)
    curves = bpy.data.objects.new("Curves", bpy.data.hair_curves.new("Curves"))
    bpy.context.scene.collection.objects.link(curves)
    bpy.context.view_layer.update()
    try:
        with selected(donor, curves):
            done = str(bpy.ops.object.modifier_copy_to_selected(modifier=receipt["modifier"]))
    except RuntimeError as error:
        done = str(error)
    check("a_panels_copy_onto_another_type_is_refused", not curves.modifiers, done)


def main():
    try:
        if not hasattr(bpy.types, "ANGELO_OT_detail_panels"):
            detail_ui.register()   # The add-on is not enabled in a factory-startup background run.
        for phase in (parent_and_child, skipped_users, origins_steps, pending_consumers,
                      rejected_batch, pending_on_a_shared_mesh, refused_bake_gives_back, singular_frame, other_types):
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
    (OUT / "detail-frame-boundaries.json").write_text(json.dumps(REPORT, indent=1, default=float), encoding="utf-8")
    print("ANGELO_DETAIL_FRAME_BOUNDARIES", "PASS" if REPORT["success"] else "FAIL", REPORT.get("failed_checks"))
    sys.exit(0 if REPORT["success"] else 1)


main()
