# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""How far Blender's own frame keeping reaches (doc/angelo/detail_kit.rst, "Native frame"). Background.

Blender changes a panels frame at the moment it makes the change and changes the add-on's record with it, so the
check finds them consistent; the check's own rules decide only what Blender did not do itself:

* A Copy to Selected onto a bare target scaled 3x before any check (and after a save and reopen): the copy keeps the
  axes of its moment. Ctrl+A then a data-API panels modifier: the first keeps Blender's axes, the second is enrolled
  with the object's at its assignment. A copy then a script's own apply: reported, every frame kept.
* (1000, 1, 0.0005) applied on a plane: the relief kept, the axes corrected; a location-only Apply moves the record
  with the bake and no frame.
* Ctrl+A, the modifier removed and another group's panels added under its name (Blender gives it the same uid):
  nothing inherited. Ctrl+A then Duplicate Modifier: both keep the applied frame. A copy onto a target a constraint
  turns takes its evaluated axes.
* Affect Only Origins (Clear Rotation, Clear Scale on a flat plane) keeps the world shape. A held copy onto a
  constrained target (its evaluated axes at the copy) then Apply Scale keeps the copy's shape. A turn after Add, then
  Ctrl+A Scale and a group rename. A holder 100 km from its parent's origin scaled while one sampled vertex moves: an
  edit. Data-API panels beside a recorded sibling take the object's axes at assignment; on a turned object, its
  evaluated pose. A copy onto a zero-scale axis is refused before anything copies.

Writes detail-frame-native.json under ANGELO_QA_DIR.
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
from mathutils import Matrix

from angelo_agent import detail_frame, detail_ui  # noqa: E402
from detail_evidence_support import (  # noqa: E402
    REPORT, RAISED, acknowledged, apply, check, check_now, cube, fresh, handler_away, height, plane, same_world,
    selected, world_points)

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-detail-frame-native"))
OUT.mkdir(parents=True, exist_ok=True)


def axes_of(obj):
    return [detail_frame._axes(mod).round(4).tolist() for mod in detail_frame.frame_mods(obj)]


def copy_onto_a_bare_target():
    for reopen in (False, True):
        fresh()
        donor = cube()
        receipt = detail_ui.apply_panels(bpy.context, donor, RAISED)
        bare = cube(location=(6.0, 0.0, 0.0))
        bare.name = "Bare target"
        path = Path(OUT, "copied-bare.blend")

        def copy_then_scale():
            with selected(donor, bare):
                bpy.ops.object.modifier_copy_to_selected(modifier=receipt["modifier"])
            bare.scale = (3.0, 3.0, 3.0)
        actions = [copy_then_scale]
        if reopen:
            actions.append(lambda: bpy.ops.wm.save_as_mainfile(filepath=str(path), copy=True))
        handler_away(*actions)
        if reopen:
            bpy.ops.wm.open_mainfile(filepath=str(path))
            bare = bpy.data.objects["Bare target"]
        check_now(bare)
        mods = detail_frame.frame_mods(bare)
        suffix = "_after_reopen" if reopen else ""
        check("a_copy_onto_a_bare_target_scaled_before_any_check_keeps_its_frame" + suffix,
              len(mods) == 1 and np.allclose(detail_frame._axes(mods[0]), np.eye(3), atol=1e-6)
              and acknowledged(bare), axes_of(bare))


def apply_then_a_data_api_modifier():
    fresh()
    other = cube(location=(0.0, 8.0, 0.0))
    detail_ui.apply_panels(bpy.context, other, RAISED)
    other_group = detail_frame.frame_mods(other)[0].node_group
    deck = cube(scale=(2.0, 1.0, 1.0))
    detail_ui.apply_panels(bpy.context, deck, RAISED)
    bpy.context.view_layer.update()

    def apply_then_add():
        apply(deck, scale=True)   # Blender: diag(2, 1, 1) D^-1 = the identity.
        deck.modifiers.new("Added panels", "NODES").node_group = other_group
        deck.scale = (1.0, 1.0, 3.0)
    handler_away(apply_then_add)
    check_now(deck)
    mods = detail_frame.frame_mods(deck)
    world = np.array(deck.matrix_world)[:3, :3]
    # Assigned after the Apply and before the scale: enrolled with the axes of that moment, as an Add would be.
    check("a_native_apply_and_a_data_api_modifier_enrolled_at_its_assignment", len(mods) == 2
          and np.allclose(detail_frame._axes(mods[0]), np.eye(3), atol=1e-6)
          and np.allclose(detail_frame._axes(mods[1]), np.eye(3), atol=1e-6)
          and not np.allclose(world, np.eye(3)) and acknowledged(deck), axes_of(deck))


def copy_then_a_script_apply():
    fresh()
    donor = cube()
    receipt = detail_ui.apply_panels(bpy.context, donor, RAISED)
    target = cube(location=(6.0, 0.0, 0.0))
    detail_ui.apply_panels(bpy.context, target, RAISED)   # Its own axes: the identity.
    target.scale = (2.0, 1.0, 1.0)
    bpy.context.view_layer.update()
    own = detail_frame.frame_mods(target)[0].persistent_uid

    def copy_then_script():
        with selected(donor, target):
            bpy.ops.object.modifier_copy_to_selected(modifier=receipt["modifier"])
        target.data.transform(target.matrix_basis)   # A script's apply: the vertices move, the matrix resets.
        target.matrix_basis = Matrix.Identity(4)
    handler_away(copy_then_script)
    check_now(target)
    mine = next(mod for mod in detail_frame.frame_mods(target) if mod.persistent_uid == own)
    # The script's own apply is reported, not followed: the target's own panels keep their frame; the copy, placed
    # before that apply, keeps the axes of its moment.
    check("a_script_apply_after_a_native_copy_keeps_every_frame_and_is_reported",
          np.allclose(detail_frame._axes(mine), np.eye(3), atol=1e-6)
          and (target.session_uid, detail_frame.APPLY_SEEN) in detail_frame._state["logged"], axes_of(target))


def nonuniform_apply():
    fresh()
    deck = plane()
    detail_ui.apply_panels(bpy.context, deck, RAISED)
    bpy.context.view_layer.update()
    deck.scale = (1000.0, 1.0, 0.0005)
    bpy.context.view_layer.update()
    before = world_points(deck)
    relief = float(np.ptp(before[0][:, 2]))
    apply(deck, scale=True)
    bpy.context.view_layer.update()
    after = world_points(deck)
    check("an_invertible_nonuniform_apply_keeps_the_relief_and_corrects_the_axes",
          before[1] == after[1] and abs(float(np.ptp(after[0][:, 2])) - relief) <= 1e-5 * max(relief, 1e-9)
          and np.allclose(detail_frame._axes(detail_frame.frame_mods(deck)[0]), np.diag([0.001, 1.0, 2000.0]),
                          rtol=1e-5) and acknowledged(deck), (relief, axes_of(deck)))
    deck.location = (3.0, 0.0, 0.0)
    bpy.context.view_layer.update()
    kept, result = axes_of(deck), {}

    def location_only():
        with selected(deck):
            result["done"] = bpy.ops.object.transform_apply(location=True, rotation=False, scale=False)
        result["axes"] = axes_of(deck)
        result["recorded"] = acknowledged(deck)   # Blender moved the record with the bake: already consistent.
    handler_away(location_only)
    check_now(deck)
    check("a_location_only_apply_keeps_the_frame_and_the_record_follows", "FINISHED" in result["done"]
          and result["axes"] == kept and result["recorded"] and tuple(deck.location) == (0.0, 0.0, 0.0)
          and acknowledged(deck), {key: str(value) for key, value in result.items()})


def reused_uid():
    """Ctrl+A, then the panels modifier removed and another group's panels added under its name, before any check:
    the new modifier (it may take the removed one's uid) gets the object's own axes, not Blender's note."""
    fresh()
    other = cube(location=(0.0, 8.0, 0.0))
    detail_ui.apply_panels(bpy.context, other, RAISED)
    other_group = detail_frame.frame_mods(other)[0].node_group
    deck = cube(scale=(2.0, 1.0, 1.0))
    receipt = detail_ui.apply_panels(bpy.context, deck, RAISED)
    bpy.context.view_layer.update()
    uids = {}

    def apply_remove_add():
        apply(deck, scale=True)
        old = deck.modifiers[receipt["modifier"]]
        uids["old"] = old.persistent_uid
        deck.modifiers.remove(old)
        mod = deck.modifiers.new(receipt["modifier"], "NODES")
        mod.node_group = other_group
        uids["new"] = mod.persistent_uid
        deck.scale = (1.0, 1.0, 3.0)
    handler_away(apply_remove_add)
    check_now(deck)
    mods = detail_frame.frame_mods(deck)
    # The same uid (the scenario), and the replacement enrolled at its assignment: the identity after the Apply.
    check("a_replacement_modifier_inherits_no_native_write", uids["old"] == uids["new"] and len(mods) == 1
          and np.allclose(detail_frame._axes(mods[0]), np.eye(3), atol=1e-6) and acknowledged(deck),
          {"uids": uids, "axes": axes_of(deck)})


def duplicate_of_a_native_write():
    """A flat plane scaled in Z, then Ctrl+A and Duplicate Modifier before any check: both keep the applied frame."""
    fresh()
    deck = plane()
    receipt = detail_ui.apply_panels(bpy.context, deck, RAISED)
    deck.scale = (1.0, 1.0, 2.0)
    bpy.context.view_layer.update()

    def apply_then_duplicate():
        apply(deck, scale=True)
        with bpy.context.temp_override(active_object=deck, object=deck):
            bpy.ops.object.modifier_copy(modifier=receipt["modifier"])
    handler_away(apply_then_duplicate)
    check_now(deck)
    mods = detail_frame.frame_mods(deck)
    check("a_duplicate_of_a_native_write_keeps_the_applied_frame", len(mods) == 2 and all(
        np.allclose(detail_frame._axes(mod), np.diag([1.0, 1.0, 0.5]), atol=1e-6) for mod in mods)
        and acknowledged(deck), axes_of(deck))


def copy_onto_a_constrained_target():
    """Copy to Selected onto a target a constraint turns: Blender cannot place the copy from the target's own
    transform, so the check gives it the evaluated world axes."""
    fresh()
    donor = cube()
    receipt = detail_ui.apply_panels(bpy.context, donor, RAISED)
    driver = bpy.data.objects.new("Turner", None)
    bpy.context.scene.collection.objects.link(driver)
    driver.rotation_euler = (0.0, 0.0, 0.7)
    target = cube(location=(6.0, 0.0, 0.0), scale=(1.5, 1.0, 1.0))
    constraint = target.constraints.new("COPY_ROTATION")
    constraint.target = driver
    bpy.context.view_layer.update()
    with selected(donor, target):
        bpy.ops.object.modifier_copy_to_selected(modifier=receipt["modifier"])
    bpy.context.view_layer.update()
    world = np.array(target.matrix_world)[:3, :3]
    mods = detail_frame.frame_mods(target)
    check("a_copy_onto_a_constrained_target_takes_its_evaluated_axes", len(mods) == 1
          and np.allclose(detail_frame._axes(mods[0]), world, atol=1e-5)
          and not np.allclose(world, np.diag([1.5, 1.0, 1.0]), atol=1e-3) and acknowledged(target), axes_of(target))


def origins_only():
    """Affect Only Origins: Clear Rotation and Clear Scale counter-transform the mesh (Blender's data-transform
    container); the panels keep their world shape, a flat plane's relief included."""
    for label, setup, clear in (
            ("clear_rotation", lambda d: setattr(d.rotation_euler, "z", 0.6), bpy.ops.object.rotation_clear),
            ("clear_scale_on_a_flat_plane", lambda d: setattr(d, "scale", (1.0, 1.0, 2.0)), bpy.ops.object.scale_clear)):
        fresh()
        deck = plane()
        detail_ui.apply_panels(bpy.context, deck, RAISED)
        setup(deck)
        bpy.context.view_layer.update()
        before, relief = world_points(deck), height(deck)
        tools = bpy.context.scene.tool_settings   # Read after the fresh file: the old one is gone.
        tools.use_transform_data_origin = True
        try:
            with selected(deck):
                done = clear()
        finally:
            tools.use_transform_data_origin = False
        bpy.context.view_layer.update()
        check("origins_only_%s_keeps_the_world_shape" % label, "FINISHED" in done and same_world(before, world_points(deck))
              and abs(height(deck) - relief) <= 1e-5 * max(relief, 1e-9) and acknowledged(deck), axes_of(deck))


def held_copy_then_apply():
    """With the check away: Copy to Selected onto a target a constraint turns, then Apply Scale on it. Blender placed
    the copy from the evaluated target and the Apply moved it: the world shape is what it was after the copy."""
    fresh()
    donor = cube()
    receipt = detail_ui.apply_panels(bpy.context, donor, RAISED)
    driver = bpy.data.objects.new("Turner", None)
    bpy.context.scene.collection.objects.link(driver)
    driver.rotation_euler = (0.0, 0.0, 0.7)
    target = cube(location=(6.0, 0.0, 0.0), scale=(1.0, 1.0, 2.0))
    target.constraints.new("COPY_ROTATION").target = driver
    bpy.context.view_layer.update()
    shapes = {}

    def copy_then_apply():
        with selected(donor, target):
            bpy.ops.object.modifier_copy_to_selected(modifier=receipt["modifier"])
        bpy.context.view_layer.update()
        shapes["copied"] = world_points(target)
        shapes["placed"] = np.allclose(detail_frame._axes(detail_frame.frame_mods(target)[0]),
                                       np.array(target.matrix_world)[:3, :3], atol=1e-5)
        apply(target, scale=True)
    handler_away(copy_then_apply)
    check_now(target)
    check("a_held_copy_onto_a_constrained_target_then_apply_keeps_the_copys_shape", shapes["placed"]
          and same_world(shapes["copied"], world_points(target)) and acknowledged(target), axes_of(target))


def renamed_group_and_far_edit():
    """Ctrl+A, then the panels group renamed, before any check: the frame is Blender's, whatever the name. A holder
    100 km from its parent's origin scaled while one sampled vertex moves 10 cm: an edit, not an apply."""
    fresh()
    deck = plane(scale=(1.0, 1.0, 2.0))
    detail_ui.apply_panels(bpy.context, deck, RAISED)
    deck.rotation_euler.z = 0.6   # Turned after Add: after Apply Scale its frame is no longer its world axes.
    bpy.context.view_layer.update()
    before = world_points(deck)

    def apply_then_rename():
        apply(deck, scale=True)
        detail_frame.frame_mods(deck)[0].node_group.name = "Renamed panels"
    handler_away(apply_then_rename)
    check_now(deck)
    turned = np.array(deck.matrix_world)[:3, :3]
    check("an_apply_then_a_group_rename_keeps_the_world_shape", same_world(before, world_points(deck))
          and not np.allclose(detail_frame._axes(detail_frame.frame_mods(deck)[0]), turned, atol=1e-3)
          and acknowledged(deck), axes_of(deck))

    fresh()
    deck = plane(location=(100000.0, 0.0, 0.0))
    detail_ui.apply_panels(bpy.context, deck, RAISED)
    bpy.context.view_layer.update()
    kept = axes_of(deck)
    deck.scale = (1.0, 1.0, 2.0)
    deck.data.vertices[0].co.x += 0.1
    deck.data.update()
    bpy.context.view_layer.update()
    check("a_far_holder_scaled_while_a_vertex_moves_is_no_apply", axes_of(deck) == kept, axes_of(deck))


def data_api_modifiers():
    """A panels modifier added through the data API is enrolled with its object's axes: beside a recorded sibling of
    the same group (at its assignment), and on a turned object (its evaluated pose, once a graph places it)."""
    fresh()
    donor = cube()
    receipt = detail_ui.apply_panels(bpy.context, donor, RAISED)
    target = cube(location=(6.0, 0.0, 0.0))
    with selected(donor, target):
        bpy.ops.object.modifier_copy_to_selected(modifier=receipt["modifier"])
    bpy.context.view_layer.update()
    target.scale = (3.0, 3.0, 3.0)
    bpy.context.view_layer.update()
    group = detail_frame.frame_mods(target)[0].node_group
    target.modifiers.new("Script panels", "NODES").node_group = group
    bpy.context.view_layer.update()
    mods = detail_frame.frame_mods(target)
    check("a_data_api_panels_beside_a_recorded_sibling_takes_the_objects_axes", len(mods) == 2
          and np.allclose(detail_frame._axes(mods[0]), np.eye(3), atol=1e-6)
          and np.allclose(detail_frame._axes(mods[1]), np.diag([3.0, 3.0, 3.0]), atol=1e-6), axes_of(target))

    driver = bpy.data.objects.new("Turner", None)
    bpy.context.scene.collection.objects.link(driver)
    driver.rotation_euler = (0.0, 0.0, 0.7)
    turned = cube(location=(0.0, 6.0, 0.0), scale=(2.0, 1.0, 1.0))
    turned.constraints.new("COPY_ROTATION").target = driver
    bpy.context.view_layer.update()
    turned.modifiers.new("Raw panels", "NODES").node_group = group   # Pending: no static placement.
    bpy.context.view_layer.update()
    mods = detail_frame.frame_mods(turned)
    world = np.array(turned.matrix_world)[:3, :3]
    check("a_data_api_panels_on_a_turned_object_takes_its_evaluated_axes", len(mods) == 1
          and np.allclose(detail_frame._axes(mods[0]), world, atol=1e-5)
          and not np.allclose(world, np.diag([2.0, 1.0, 1.0]), atol=1e-3) and acknowledged(turned), axes_of(turned))


def refused_copies():
    """A copy Blender cannot place is refused before anything is copied: onto a zero-scale axis."""
    fresh()
    donor = cube()
    receipt = detail_ui.apply_panels(bpy.context, donor, RAISED)
    flat = cube(location=(6.0, 0.0, 0.0), scale=(1.0, 1.0, 0.0))
    refusals = []
    for copy in (lambda: bpy.ops.object.modifier_copy_to_selected(modifier=receipt["modifier"]),
                 lambda: bpy.ops.object.make_links_data(type="MODIFIERS")):
        try:
            with selected(donor, flat):
                copy()
        except RuntimeError as error:   # Blender's own "not copied to any objects": the refusal reported.
            refusals.append(str(error))
    bpy.context.view_layer.update()
    check("copies_onto_a_zero_scale_axis_are_refused", not detail_frame.frame_mods(flat) and not flat.modifiers,
          {"modifiers": [mod.name for mod in flat.modifiers], "reports": refusals})


def main():
    try:
        if not hasattr(bpy.types, "ANGELO_OT_detail_panels"):
            detail_ui.register()   # The add-on is not enabled in a factory-startup background run.
        for phase in (copy_onto_a_bare_target, apply_then_a_data_api_modifier, copy_then_a_script_apply,
                      nonuniform_apply, reused_uid, duplicate_of_a_native_write, copy_onto_a_constrained_target,
                      origins_only, held_copy_then_apply, renamed_group_and_far_edit, data_api_modifiers,
                      refused_copies):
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
    (OUT / "detail-frame-native.json").write_text(json.dumps(REPORT, indent=1, default=float), encoding="utf-8")
    print("ANGELO_DETAIL_FRAME_NATIVE", "PASS" if REPORT["success"] else "FAIL", REPORT.get("failed_checks"))
    sys.exit(0 if REPORT["success"] else 1)


main()
