# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The panels frame's boundaries, one phase per class of the second complete audit (doc/angelo/detail_kit.rst,
"Native frame"). Background.

* Saved state Blender reads as a whole or not at all: a byte-valued record, an older record, a dictionary without
  its fields; the live frame is kept, never reset, and a linked mesh is named as Python names it.
* Every object using a mesh follows Affect Only Origins, whichever comes first; a reflection keeps faces' sides.
* A script's own apply is followed only when its samples fix it (a flat mesh's out-of-plane change, a batched edit,
  a new mesh or parent are declined); 100 km out, a narrow strip's own bake is still followed.
* Modifier lifetime: a group replaced on a modifier re-enrolls it; a pending raw assignment is placed before Apply
  Modifier bakes it; a copy made after an unseen bake is not corrected for it.
* One admission rule: an Apply whose frame floats cannot hold is refused before the mesh moves; Add on a degenerate
  object is refused before anything changes.
* Copies: refused copies change nothing and finish CANCELLED; a selected-faces mask the target lacks, and an axis read
  from an attribute, are refused; the record stays while inputs are unusable.
* Lifecycle: the enable sweep retires a record left while the add-on was off, and disable leaves no timer.

Writes detail-frame-audit.json under ANGELO_QA_DIR.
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

from angelo_agent import detail_frame, detail_frame_life, detail_spec, detail_ui  # noqa: E402
from detail_evidence_support import (  # noqa: E402
    REPORT, RAISED, acknowledged, apply, check, check_now, cube, fresh, handler_away, height, plane, same_world,
    selected, world_points)

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-detail-frame-audit"))
OUT.mkdir(parents=True, exist_ok=True)


def axes_of(obj):
    return [detail_frame._axes(mod).round(5).tolist() for mod in detail_frame.frame_mods(obj)]


def first_axes(obj):
    return detail_frame._axes(detail_frame.frame_mods(obj)[0])


def saved_state():
    """Byte-valued, older and fieldless records: read whole or not at all, and the live frame always kept."""
    fresh()
    deck = cube(scale=(2.0, 1.0, 1.0))
    detail_ui.apply_panels(bpy.context, deck, RAISED)
    deck[detail_frame.SEEN] = b"\xff" * 64   # A byte array: no terminator, never read as text.
    deck[detail_frame.BASIS] = b"\x00" * 16
    before = world_points(deck)
    handler_away(lambda: apply(deck, scale=True))
    check_now(deck)
    check("a_byte_valued_record_is_no_record_and_apply_still_keeps_the_frame",
          np.allclose(first_axes(deck), np.eye(3), atol=1e-6) and same_world(before, world_points(deck))
          and acknowledged(deck), axes_of(deck))

    for reopen_apply in (False, True):
        fresh()
        donor = cube()
        receipt = detail_ui.apply_panels(bpy.context, donor, RAISED)
        target = cube(location=(6.0, 0.0, 0.0))
        target.name = "Old record"
        with selected(donor, target):
            bpy.ops.object.modifier_copy_to_selected(modifier=receipt["modifier"])
        bpy.context.view_layer.update()
        target.scale = (3.0, 3.0, 3.0)
        bpy.context.view_layer.update()
        mod = detail_frame.frame_mods(target)[0]
        # The first-audit format: no version, four samples, an owner per entry.
        old = {"b": [list(row) for row in target.matrix_basis], "n": len(target.data.vertices),
               "v": [list(target.data.vertices[i].co) for i in (0, 2, 4, 7)], "m": target.data.name_full,
               "mods": {str(mod.persistent_uid): {"a": np.eye(3).tolist(), "o": "someone"}}}
        target[detail_frame.SEEN] = json.dumps(old)
        path = Path(OUT, "old-record.blend")
        detail_frame.unregister()
        try:
            bpy.ops.wm.save_as_mainfile(filepath=str(path))
        finally:
            detail_frame.register()
        bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=False, use_scripts=False)
        target = bpy.data.objects["Old record"]
        before = world_points(target)
        if reopen_apply:
            handler_away(lambda: apply(target, scale=True))
        check_now(target)
        expected = np.eye(3) / 3.0 if reopen_apply else np.eye(3)
        check("an_older_record_keeps_the_live_frame" + ("_through_an_apply" if reopen_apply else ""),
              np.allclose(first_axes(target), expected, atol=1e-6) and same_world(before, world_points(target))
              and acknowledged(target), axes_of(target))

    fresh()
    donor = cube()
    receipt = detail_ui.apply_panels(bpy.context, donor, RAISED)
    target = cube(location=(6.0, 0.0, 0.0), scale=(2.0, 2.0, 2.0))
    target[detail_frame.SEEN] = json.dumps({"r": 2})   # A dictionary without its fields.
    with selected(donor, target):
        bpy.ops.object.modifier_copy_to_selected(modifier=receipt["modifier"])
    bpy.context.view_layer.update()
    check("a_copy_onto_a_fieldless_record_takes_its_axes",
          np.allclose(first_axes(target), np.eye(3) * 2.0, atol=1e-6) and acknowledged(target), axes_of(target))

    library = Path(OUT, "linked-mesh-library.blend")
    fresh()
    shared = cube()
    shared.data.name = "Library hull"
    bpy.ops.wm.save_as_mainfile(filepath=str(library))
    fresh()
    with bpy.data.libraries.load(str(library), link=True) as (source, into):
        into.meshes = ["Library hull"]
    holder = bpy.data.objects.new("Linked mesh holder", into.meshes[0])
    bpy.context.scene.collection.objects.link(holder)
    donor = cube(location=(0.0, 6.0, 0.0))
    receipt = detail_ui.apply_panels(bpy.context, donor, RAISED)
    with selected(donor, holder):
        bpy.ops.object.modifier_copy_to_selected(modifier=receipt["modifier"])
    bpy.context.view_layer.update()
    seen = json.loads(holder.get(detail_frame.SEEN) or "{}")
    check("a_linked_mesh_is_named_as_python_names_it", seen.get("m") == holder.data.name_full
          and "[" in holder.data.name_full and acknowledged(holder), seen.get("m"))


def shared_origins():
    """Clear Scale with Affect Only Origins on linked duplicates: every object using the mesh follows, in either
    order and when the first object holds no panels."""
    for label, panels_first in (("both_held_active_first", True), ("both_held_active_second", True),
                                ("bare_first_user", False)):
        fresh()
        first = plane(scale=(1.0, 1.0, 2.0))
        second = first.copy()
        bpy.context.scene.collection.objects.link(second)
        second.location.x = 4.0
        bpy.context.view_layer.update()
        for obj in ((first, second) if panels_first else (second,)):
            detail_ui.apply_panels(bpy.context, obj, RAISED)
        held = [obj for obj in (first, second) if detail_frame.frame_mods(obj)]
        before = {obj.name: (world_points(obj), height(obj)) for obj in held}
        order = (second, first) if label == "both_held_active_second" else (first, second)
        frames_before = {obj.name: axes_of(obj) for obj in held}
        # Clear reads the view layer's own selection (not a context override): select for real, active first.
        for obj in bpy.context.view_layer.objects:
            obj.select_set(obj in order)
        bpy.context.view_layer.objects.active = order[0]
        tools = bpy.context.scene.tool_settings
        tools.use_transform_data_origin = True
        try:
            done = bpy.ops.object.scale_clear()
        finally:
            tools.use_transform_data_origin = False
        bpy.context.view_layer.update()
        # Every holder's frame took the compensation (a flat plane's vertices do not show a Z one).
        moved = all(axes_of(obj) != frames_before[obj.name] for obj in held)
        kept = all(same_world(before[obj.name][0], world_points(obj))
                   and abs(height(obj) - before[obj.name][1]) <= 1e-5 * max(before[obj.name][1], 1e-9)
                   and acknowledged(obj) for obj in held)
        check("origins_only_on_a_shared_mesh_" + label, "FINISHED" in done and moved and kept
              and all(tuple(obj.scale) == (1.0, 1.0, 1.0) for obj in order),
              {obj.name: axes_of(obj) for obj in held})


def mirrored_origins():
    """A mirrored plane with panels on its upward faces, then Clear Scale with Affect Only Origins: the world shape
    (the facing choice and the relief's side) is what it was."""
    fresh()
    deck = plane()
    detail_ui.apply_panels(bpy.context, deck, {**RAISED, "faces": "FACING", "direction": [0.0, 0.0, 1.0]})
    deck.scale = (-1.0, 1.0, 1.0)
    bpy.context.view_layer.update()
    before, relief = world_points(deck), height(deck)
    tools = bpy.context.scene.tool_settings
    tools.use_transform_data_origin = True
    try:
        with selected(deck):
            done = bpy.ops.object.scale_clear()
    finally:
        tools.use_transform_data_origin = False
    bpy.context.view_layer.update()
    top = float(world_points(deck)[0][:, 2].max())
    check("a_reflection_moved_into_the_mesh_keeps_each_faces_side", "FINISHED" in done
          and same_world(before, world_points(deck)) and abs(height(deck) - relief) <= 1e-5 * max(relief, 1e-9)
          and top > 1e-4 and acknowledged(deck), {"axes": axes_of(deck), "top": top})


def script_bakes():
    """A script's own apply: followed when the samples fix it, declined (frame kept) when they cannot."""
    fresh()
    deck = plane()
    detail_ui.apply_panels(bpy.context, deck, RAISED)
    kept = first_axes(deck)
    deck.scale = (1.0, 1.0, 2.0)
    deck.data.transform(Matrix.Translation((0.3, 0.0, 0.0)))   # An ordinary edit batched with a scale across it.
    bpy.context.view_layer.update()
    check("a_batched_edit_on_a_flat_mesh_is_no_apply", np.allclose(first_axes(deck), kept), axes_of(deck))

    fresh()
    mesh = bpy.data.meshes.new("Far strip")
    corners = [(x, y, z) for x in (-0.5, 0.5) for y in (-0.005, 0.005) for z in (-0.5, 0.5)]
    mesh.from_pydata([(x + 100000.0, y, z) for x, y, z in corners], [],
                     [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)])
    strip = bpy.data.objects.new("Far strip", mesh)
    bpy.context.scene.collection.objects.link(strip)
    strip.scale = (1.0, 1.5, 1.0)
    bpy.context.view_layer.update()
    detail_ui.apply_panels(bpy.context, strip, RAISED)
    kept = first_axes(strip)
    strip.data.transform(Matrix.Diagonal((1.0, 1.5, 1.0, 1.0)))
    strip.scale = (1.0, 1.0, 1.0)
    bpy.context.view_layer.update()
    # Seen within each component's float error 100 km out, and reported; never followed (only Ctrl+A changes it).
    check("a_narrow_strip_far_out_has_its_own_bake_reported_and_its_frame_kept", np.allclose(first_axes(strip), kept)
          and (strip.session_uid, detail_frame.APPLY_SEEN) in detail_frame._state["logged"] and acknowledged(strip),
          axes_of(strip))

    for label in ("new_mesh", "new_parent"):
        fresh()
        hull = cube(scale=(2.0, 1.0, 1.0))
        detail_ui.apply_panels(bpy.context, hull, RAISED)
        kept = first_axes(hull)
        if label == "new_mesh":
            old = hull.data
            hull.data = old.copy()
            old.name, hull.data.name = "Retired", old.name.replace(".001", "")
        else:
            rig = bpy.data.objects.new("New parent", None)
            bpy.context.scene.collection.objects.link(rig)
            hull.parent = rig
        hull.data.transform(Matrix.Diagonal((2.0, 1.0, 1.0, 1.0)))
        hull.scale = (1.0, 1.0, 1.0)
        bpy.context.view_layer.update()
        check("a_bake_across_a_" + label + "_is_declined", np.allclose(first_axes(hull), kept), axes_of(hull))


def lifetime():
    """A group replaced on a modifier re-enrolls it; the same group set again changes nothing; a raw assignment on a
    turned object, held, is placed before Apply Modifier bakes it."""
    fresh()
    other = cube(location=(0.0, 8.0, 0.0))
    detail_ui.apply_panels(bpy.context, other, RAISED)
    other_group = detail_frame.frame_mods(other)[0].node_group
    deck = cube()
    detail_ui.apply_panels(bpy.context, deck, RAISED)
    deck.scale = (3.0, 3.0, 3.0)
    bpy.context.view_layer.update()
    mod = detail_frame.frame_mods(deck)[0]
    mod.node_group = mod.node_group   # The same group: nothing.
    bpy.context.view_layer.update()
    same = np.allclose(first_axes(deck), np.eye(3))
    mod.node_group = mod.node_group.copy()   # The template's Make Single User: a coherent copy keeps the frame.
    bpy.context.view_layer.update()
    single = np.allclose(first_axes(deck), np.eye(3))
    mod.node_group = other_group      # Another panels group: the modifier keeps its frame.
    bpy.context.view_layer.update()
    kept = np.allclose(first_axes(deck), np.eye(3))
    plain = bpy.data.node_groups.new("Plain", "GeometryNodeTree")
    plain.is_modifier = True
    mod.node_group = plain            # Out of panels, then back into them: a new enrollment at the axes now.
    bpy.context.view_layer.update()
    mod.node_group = other_group
    bpy.context.view_layer.update()
    # A variant whose every input socket was recreated (new identifiers: Blender drops the old values) keeps the
    # frame too: the scaled deck's own frame, not the group's defaults.
    deck.scale = (1.0, 1.0, 1.0)
    bpy.context.view_layer.update()
    variant_target = cube(location=(0.0, -8.0, 0.0), scale=(2.0, 1.0, 1.0))
    detail_ui.apply_panels(bpy.context, variant_target, RAISED)
    vmod = detail_frame.frame_mods(variant_target)[0]
    variant = vmod.node_group.copy()
    for item in [i for i in variant.interface.items_tree if i.item_type == "SOCKET" and i.in_out == "INPUT"]:
        name, kind = item.name, item.socket_type
        variant.interface.remove(item)
        variant.interface.new_socket(name, in_out="INPUT", socket_type=kind)
    old_ids = set(detail_frame._inputs(vmod).values())
    vmod.node_group = variant
    bpy.context.view_layer.update()
    recreated = not (set(detail_frame._inputs(vmod).values()) & old_ids)
    swapped = recreated and np.allclose(first_axes(variant_target), np.diag([2.0, 1.0, 1.0]), atol=1e-6) \
        and acknowledged(variant_target)
    check("group_changes_keep_or_enroll_the_frame", same and single and kept and swapped
          and np.allclose(first_axes(deck), np.eye(3) * 3.0, atol=1e-6) and acknowledged(deck), axes_of(deck))

    shapes = {}
    for label, held in (("held", True), ("reference", False)):
        fresh() if label == "held" else None
        turner = bpy.data.objects.get("Turner") or bpy.data.objects.new("Turner", None)
        if turner.name not in bpy.context.scene.objects:
            bpy.context.scene.collection.objects.link(turner)
        turner.rotation_euler = (0.0, 0.0, 0.6)
        source = bpy.data.objects.get("Source") or cube(location=(0.0, 9.0, 0.0))
        source.name = "Source"
        if not detail_frame.frame_mods(source):
            detail_ui.apply_panels(bpy.context, source, RAISED)
        group = detail_frame.frame_mods(source)[0].node_group
        target = cube(location=(6.0 if held else 12.0, 0.0, 0.0), scale=(1.5, 1.0, 1.0))
        target.constraints.new("COPY_ROTATION").target = turner
        bpy.context.view_layer.update()

        def assign_then_apply(target=target, group=group):
            mod = target.modifiers.new("Raw panels", "NODES")
            mod.node_group = group
            with bpy.context.temp_override(object=target, active_object=target):
                bpy.ops.object.modifier_apply(modifier=mod.name)
        if held:
            handler_away(assign_then_apply)
        else:
            mod = target.modifiers.new("Raw panels", "NODES")
            mod.node_group = group
            bpy.context.view_layer.update()
            with bpy.context.temp_override(object=target, active_object=target):
                bpy.ops.object.modifier_apply(modifier=mod.name)
        points = np.array([v.co for v in target.data.vertices])
        shapes[label] = (len(points), np.ptp(points, axis=0).round(5).tolist())
    check("a_held_raw_assignment_is_placed_before_apply_modifier_bakes_it", shapes["held"] == shapes["reference"],
          shapes)


def copy_chronology():
    """A script's bake held unseen, then Copy to Selected onto the baked object: the resident panels follow the bake,
    the copy (placed after it) does not."""
    fresh()
    donor = cube(location=(0.0, 8.0, 0.0))
    receipt = detail_ui.apply_panels(bpy.context, donor, RAISED)
    hull = cube(scale=(2.0, 1.0, 1.0))
    detail_ui.apply_panels(bpy.context, hull, RAISED)
    resident = detail_frame.frame_mods(hull)[0].persistent_uid

    def bake_then_copy():
        hull.data.transform(hull.matrix_basis)
        hull.matrix_basis = Matrix.Identity(4)
        with selected(donor, hull):
            bpy.ops.object.modifier_copy_to_selected(modifier=receipt["modifier"])
    handler_away(bake_then_copy)
    check_now(hull)
    mods = {mod.persistent_uid == resident: detail_frame._axes(mod) for mod in detail_frame.frame_mods(hull)}
    # The copy takes the axes of its moment (the identity) and nothing older; the resident's script bake is
    # reported and its frame kept.
    check("a_copy_after_an_unseen_bake_is_not_corrected_for_it", len(mods) == 2
          and np.allclose(mods[False], np.eye(3), atol=1e-6) and np.allclose(mods[True], np.diag([2.0, 1.0, 1.0]))
          and acknowledged(hull), axes_of(hull))


def admission():
    """One frame rule: an Apply whose corrected frame floats cannot hold is refused before the mesh moves; Add on an
    object with a lost axis is refused before anything changes."""
    fresh()
    deck = cube()
    detail_ui.apply_panels(bpy.context, deck, RAISED)
    deck.scale = (10000.0, 0.0001, 1.0)
    deck.rotation_euler = (0.0, 0.0, 0.7853981633974483)
    bpy.context.view_layer.update()
    positions = [tuple(v.co) for v in deck.data.vertices]
    stamp, kept = deck.get(detail_frame.SEEN), first_axes(deck)
    with selected(deck):
        done = str(bpy.ops.object.transform_apply(location=False, rotation=True, scale=False))
    bpy.context.view_layer.update()
    check("an_apply_whose_frame_would_not_be_admissible_is_refused_before_the_mesh_moves", "CANCELLED" in done
          and [tuple(v.co) for v in deck.data.vertices] == positions and np.array_equal(first_axes(deck), kept)
          and abs(deck.rotation_euler.z - 0.7853981633974483) < 1e-6 and deck.get(detail_frame.SEEN) == stamp,
          axes_of(deck))

    fresh()
    flat = cube(scale=(1.0, 1.0, 0.0))
    refused = None
    try:
        detail_ui.apply_panels(bpy.context, flat, RAISED)
    except detail_spec.DetailError as error:
        refused = error.details.get("reason")
    check("add_on_a_lost_axis_is_refused_before_anything_changes", refused == "degenerate_frame"
          and not flat.modifiers and flat.mode == "OBJECT", refused)


def copies():
    """Refused copies change nothing and finish CANCELLED; a selected-faces mask the target's mesh lacks and an axis
    read from an attribute are refused; the record is kept while the inputs are unusable."""
    fresh()
    donor = cube()
    receipt = detail_ui.apply_panels(bpy.context, donor, RAISED)
    flat = cube(location=(6.0, 0.0, 0.0), scale=(1.0, 1.0, 0.0))
    results = {}
    for label, copy in (("copy_all", lambda: bpy.ops.object.modifiers_copy_to_selected()),
                        ("copy_modifiers", lambda: bpy.ops.object.make_links_data(type="MODIFIERS"))):
        with selected(donor, flat):
            results[label] = copy()
    check("copies_that_change_no_stack_finish_cancelled", all("CANCELLED" in done for done in results.values())
          and not flat.modifiers, {key: str(value) for key, value in results.items()})

    fresh()
    donor = cube()
    for face in donor.data.polygons:
        face.select = face.index == 0
    receipt = detail_ui.apply_panels(bpy.context, donor, {**RAISED, "faces": "SELECTED"})
    stranger = cube(location=(6.0, 0.0, 0.0))
    twin = donor.copy()
    bpy.context.scene.collection.objects.link(twin)
    twin.location.x = -6.0
    for obj in twin.modifiers[:]:
        twin.modifiers.remove(obj)
    bpy.context.view_layer.update()
    outcomes = {}
    for label, target in (("stranger", stranger), ("same_mesh", twin)):
        try:
            with selected(donor, target):
                outcomes[label] = bpy.ops.object.modifier_copy_to_selected(modifier=receipt["modifier"])
        except RuntimeError as error:
            outcomes[label] = str(error)
    bpy.context.view_layer.update()
    check("a_selected_faces_mask_the_target_lacks_is_refused", not stranger.modifiers
          and len(detail_frame.frame_mods(twin)) == 1, {key: str(value) for key, value in outcomes.items()})

    fresh()
    donor = cube()
    receipt = detail_ui.apply_panels(bpy.context, donor, RAISED)
    mod = detail_frame.frame_mods(donor)[0]
    stamp = donor.get(detail_frame.SEEN)
    inputs = detail_frame._inputs(mod)
    getattr(mod.properties.inputs, inputs["Axis X"]).type = "ATTRIBUTE"
    bpy.context.view_layer.update()
    target = cube(location=(6.0, 0.0, 0.0))
    try:
        with selected(donor, target):
            bpy.ops.object.modifier_copy_to_selected(modifier=receipt["modifier"])
    except RuntimeError:
        pass
    bpy.context.view_layer.update()
    check("an_axis_read_from_an_attribute_is_refused_and_its_record_kept", not target.modifiers
          and donor.get(detail_frame.SEEN) == stamp, [mod.name for mod in target.modifiers])


def lifecycle():
    """The enable sweep retires a record left while the add-on was off; disable leaves no timer."""
    fresh()
    hull = cube()
    receipt = detail_ui.apply_panels(bpy.context, hull, RAISED)
    detail_frame.unregister()
    timers_left = [timer.__name__ for timer in (detail_frame_life._sweep_once, detail_frame_life._retry_pending)
                   if bpy.app.timers.is_registered(timer)]
    hull.modifiers.remove(hull.modifiers[receipt["modifier"]])
    bpy.context.view_layer.update()
    detail_frame.register()
    scheduled = bpy.app.timers.is_registered(detail_frame_life._sweep_once)
    detail_frame_life._sweep_once()   # Timers do not run in a background script: run the sweep it scheduled.
    check("the_enable_sweep_retires_a_record_left_while_off_and_disable_leaves_no_timer",
          not timers_left and scheduled and detail_frame.SEEN not in hull and detail_frame.BASIS not in hull,
          {"timers_left": timers_left, "scheduled": scheduled, "keys": list(hull.keys())})
    # A held check across a load that fails (or is refused) comes back for the document that stayed open; across a
    # load that replaced the document, it goes.
    fresh()
    held = cube()
    detail_ui.apply_panels(bpy.context, held, RAISED)
    uid = held.session_uid
    detail_frame._pending[uid] = (held, True, True, None)
    detail_frame_life._before_load()
    set_aside = uid not in detail_frame._pending
    detail_frame_life._load_failed()
    back = uid in detail_frame._pending
    detail_frame_life._before_load()
    detail_frame_life._file_loaded()
    dropped = uid not in detail_frame._pending and not detail_frame_life._stash
    detail_frame._pending.clear()
    if bpy.app.timers.is_registered(detail_frame_life._retry_pending):
        bpy.app.timers.unregister(detail_frame_life._retry_pending)
    # One held check that fails once: the retry timer keeps itself while the work is requeued and finishes it on
    # the next call, with one frame write (the failed call wrote nothing).
    fresh()
    flaky = cube()
    detail_ui.apply_panels(bpy.context, flaky, RAISED)
    real, calls = detail_frame_life._follow, []

    def once_failing(obj, geometry, depsgraph):
        calls.append(obj.name)
        if len(calls) == 1:
            raise RuntimeError("transient")
        return real(obj, geometry, depsgraph)
    detail_frame_life._follow = once_failing
    try:
        detail_frame._pending[flaky.session_uid] = (flaky, True, True, None)
        first_return = detail_frame_life._retry_pending()
        still_queued = flaky.session_uid in detail_frame._pending
        second_return = detail_frame_life._retry_pending()
    finally:
        detail_frame_life._follow = real
        detail_frame._pending.clear()
        if bpy.app.timers.is_registered(detail_frame_life._retry_pending):
            bpy.app.timers.unregister(detail_frame_life._retry_pending)
    check("a_transient_check_failure_is_retried_until_it_finishes", first_return is not None and still_queued
          and second_return is None and len(calls) == 2 and acknowledged(flaky),
          {"returns": [first_return, second_return], "calls": len(calls)})
    check("held_work_survives_a_failed_load_and_goes_with_a_replaced_document", set_aside and back and dropped
          and bpy.app.handlers.load_post_fail.count(detail_frame_life._load_failed) == 1,
          {"set_aside": set_aside, "back": back, "dropped": dropped})


def main():
    try:
        if not hasattr(bpy.types, "ANGELO_OT_detail_panels"):
            detail_ui.register()   # The add-on is not enabled in a factory-startup background run.
        for phase in (saved_state, shared_origins, mirrored_origins, script_bakes, lifetime, copy_chronology,
                      admission, copies, lifecycle):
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
    (OUT / "detail-frame-audit.json").write_text(json.dumps(REPORT, indent=1, default=float), encoding="utf-8")
    print("ANGELO_DETAIL_FRAME_AUDIT", "PASS" if REPORT["success"] else "FAIL", REPORT.get("failed_checks"))
    sys.exit(0 if REPORT["success"] else 1)


main()
