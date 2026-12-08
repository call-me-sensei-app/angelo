# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Detail Kit frame kept by Blender in the cases one holder alone does not show (doc/angelo/detail_kit.rst,
"Native frame"). Background.

* Users of one mesh: Ctrl+A on two linked duplicates (either active), and on three turned users of a wall, keeps every
  user's panels. Apply Rotation with Isolate Users where Blender skips one selected user (a zero scale axis) changes
  nothing of that user; users of one mesh with different scales each follow the active one's matrix.
* A replaced mesh: a fresh mesh with the same positions, then Ctrl+A at once or after an evaluation; a replaced mesh,
  then a script's own Mesh.transform apply that moves its vertices.
* Checked late (the handler away while the edits run, as during a person's modal operation): Ctrl+A and then a
  scale, a turn or a mesh edit of the same object; Apply Rotation then Apply Scale on a turned, scaled plane. Each ends
  as the same steps checked one at a time. A script's apply and a Ctrl+A whose factors do not commute, in both orders.
* Copies from a donor the kit never saw: a donor whose panels were added while the handler was away, and a donor
  linked from another file with a record older than the revision; Ctrl+L twice, the target rescaled between. A panels
  copy applied away and Duplicate Modifier into its freed name keeps the surviving frame.
* A mesh-only edit on a strongly nonuniform holder changes no frame; a copied Bevel changes nothing; a holder that
  loses its panels keeps no bookkeeping. A zero-scale Ctrl+A leaves the frames and a valid one after it is followed.
* Ctrl+A not yet checked when the file is saved, its mesh renamed, duplicated, or appended into a file holding the
  mesh's name: the world shape is kept.

Writes detail-evidence-cases.json under ANGELO_QA_DIR.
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

from angelo_agent import detail_frame, detail_ui  # noqa: E402
from detail_evidence_support import (  # noqa: E402
    REPORT, RAISED, acknowledged, apply, axes_are, check, check_now, cube, described, fresh, handler_away, height,
    plane, same_world, selected, world_points)

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-detail-evidence-cases"))
OUT.mkdir(parents=True, exist_ok=True)


def shared_mesh():
    for active_first, recipient_first in ((True, False), (False, False), (True, True)):
        fresh()
        deck = plane(scale=(1.0, 1.0, 2.0))
        detail_ui.apply_panels(bpy.context, deck, RAISED)
        twin = deck.copy()   # A linked duplicate: the same mesh, its own record.
        twin.location.x = 4.0
        bpy.context.scene.collection.objects.link(twin)
        bpy.context.view_layer.update()
        before = (height(deck), height(twin))
        active = deck if active_first else twin
        users = [twin, deck] if recipient_first else [active, twin if active is deck else deck]
        with bpy.context.temp_override(active_object=active, object=active, selected_objects=users,
                                       selected_editable_objects=users):   # The recipient may precede the active one.
            done = bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
        bpy.context.view_layer.update()
        after = (height(deck), height(twin))
        check("shared_mesh_apply_keeps_both_users_panels_%s%s" % ("deck_active" if active_first else "twin_active",
                                                                  "_recipient_first" if recipient_first else ""),
              "FINISHED" in done and deck.data == twin.data and np.allclose(before, after, rtol=1e-5)
              and acknowledged(deck) and acknowledged(twin), (before, after))

    # Held out: three users of a wall, each turned about Z, Apply Rotation and Scale.
    fresh()
    wall = plane(rotation=(math.pi / 2, 0.0, 0.0), scale=(1.5, 0.6, 3.0))
    detail_ui.apply_panels(bpy.context, wall, RAISED)
    users = [wall]
    for index in (1, 2):
        user = wall.copy()
        user.location.x, user.rotation_euler.z = 5.0 * index, 0.6 * index
        bpy.context.scene.collection.objects.link(user)
        users.append(user)
    bpy.context.view_layer.update()
    before = [world_points(user) for user in users]
    with selected(*users):
        bpy.ops.object.transform_apply(location=False, rotation=True, scale=True)
    bpy.context.view_layer.update()
    check("shared_wall_apply_keeps_every_users_shape", all(same_world(b, world_points(u)) for b, u in zip(before, users)),
          [described(b, world_points(u)) for b, u in zip(before, users)])


def replaced_mesh():
    for label, evaluate_between in (("then_apply_at_once", False), ("then_apply_later", True)):
        fresh()
        deck = plane()
        detail_ui.apply_panels(bpy.context, deck, RAISED)
        bpy.context.view_layer.update()
        expected = 2.0 * height(deck)   # At scale (1, 1, 2), measured without evaluating the replacement.
        fresh_mesh = bpy.data.meshes.new("Replacement")
        fresh_mesh.from_pydata([tuple(v.co) for v in deck.data.vertices], [],
                               [tuple(p.vertices) for p in deck.data.polygons])
        deck.data = fresh_mesh   # The same positions and count: the samples and axes all match.
        deck.scale = (1.0, 1.0, 2.0)
        if evaluate_between:
            bpy.context.view_layer.update()
        apply(deck, scale=True)
        bpy.context.view_layer.update()
        check("replaced_mesh_%s_keeps_the_panels_height" % label, abs(height(deck) - expected) <= 1e-5 * expected
              and acknowledged(deck), (expected, height(deck)))

    # Held out: a replaced mesh, then a script's own Mesh.transform apply that moves its vertices (the samples).
    fresh()
    deck = plane(rotation=(0.0, 0.0, 0.4))
    detail_ui.apply_panels(bpy.context, deck, RAISED)
    bpy.context.view_layer.update()
    deck.data = deck.data.copy()
    bpy.context.view_layer.update()
    deck.scale = (0.5, 1.0, 1.0)   # Within its plane: a flat mesh's samples verify only that.
    bpy.context.view_layer.update()
    before = world_points(deck)
    kept = [detail_frame._axes(mod) for mod in detail_frame.frame_mods(deck)]
    deck.data.transform(deck.matrix_basis)
    deck.matrix_basis = Matrix.Identity(4)
    bpy.context.view_layer.update()
    check("replaced_mesh_then_a_script_apply_keeps_the_frame_and_is_reported", all(
        np.allclose(detail_frame._axes(mod), axes) for mod, axes in zip(detail_frame.frame_mods(deck), kept))
        and (deck.session_uid, detail_frame.APPLY_SEEN) in detail_frame._state["logged"], before[1])


def checked_late():
    """Each sequence once with the check held to the end and once checked after every step: the same result."""
    def apply_then(change):
        return lambda deck: (apply(deck, scale=True), change(deck))
    sequences = (
        ("apply_then_a_scale", (1.0, 1.0, 2.0), (0.0, 0.0, 0.0), apply_then(lambda d: setattr(d, "scale", (1, 1, 3)))),
        ("apply_then_a_turn", (1.0, 1.0, 2.0), (0.0, 0.0, 0.0),
         apply_then(lambda d: setattr(d.rotation_euler, "z", 0.7))),
        ("apply_then_a_mesh_edit", (1.0, 1.0, 2.0), (0.0, 0.0, 0.0),
         apply_then(lambda d: d.data.transform(Matrix.Scale(1.5, 4)))),
        ("apply_rotation_then_scale", (1.0, 2.0, 1.0), (0.5, 0.0, 0.3),
         lambda d: (apply(d, rotation=True), apply(d, scale=True))))
    for label, scale, rotation, steps in sequences:
        shapes = []
        for late in (True, False):
            fresh()
            deck = plane(scale=scale, rotation=rotation)
            detail_ui.apply_panels(bpy.context, deck, RAISED)
            bpy.context.view_layer.update()
            if late:
                handler_away(lambda: steps(deck))
                check_now(deck)
            else:
                steps(deck)
                bpy.context.view_layer.update()
            shapes.append(world_points(deck))
        check("checked_late_%s_matches_each_step_checked" % label, same_world(*shapes), described(*shapes))


def legacy_donors():
    def copy_twice(donor, target, label):
        for round_ in (1, 2):
            with selected(donor, target):
                bpy.ops.object.make_links_data(type="MODIFIERS")
            bpy.context.view_layer.update()
            if round_ == 1:
                target.scale = (3.0, 3.0, 3.0)
                bpy.context.view_layer.update()
        mods = detail_frame.frame_mods(target)
        check("%s_second_copy_takes_the_targets_axes" % label, axes_are(target, mods) and acknowledged(target),
              [detail_frame._axes(mod).round(3).tolist() for mod in mods])

    def strip(obj):   # As a file saved by v12: a record without the mesh it was taken from.
        seen = json.loads(obj[detail_frame.SEEN])
        seen.pop("m", None)
        obj[detail_frame.SEEN] = json.dumps(seen)

    # A donor whose panels were added while the handler was away: never enrolled.
    fresh()
    donor = cube()
    handler_away(lambda: detail_ui.apply_panels(bpy.context, donor, RAISED))
    for key in (detail_frame.SEEN, detail_frame.BASIS):   # Add records at once: unrecord.
        donor.pop(key, None)
    copy_twice(donor, cube(location=(6.0, 0.0, 0.0)), "unenrolled_donor")

    # A donor linked from another file, saved with a record older than the evidence.
    fresh()
    donor = cube()
    donor.name = "Legacy donor"
    detail_ui.apply_panels(bpy.context, donor, RAISED)
    bpy.context.view_layer.update()
    strip(donor)
    seen = json.loads(donor[detail_frame.SEEN])
    seen.pop("e", None)
    donor[detail_frame.SEEN] = json.dumps(seen)
    library = Path(OUT, "legacy-donor.blend")
    bpy.ops.wm.save_as_mainfile(filepath=str(library), copy=True)
    fresh()
    with bpy.data.libraries.load(str(library), link=True) as (data_from, data_to):
        data_to.objects = ["Legacy donor"]
    linked = data_to.objects[0]
    bpy.context.scene.collection.objects.link(linked)
    bpy.context.view_layer.update()
    copy_twice(linked, cube(location=(6.0, 0.0, 0.0)), "linked_legacy_donor")


def nonuniform_edits():
    for label, scale, edit in (("z_on_a_100_to_0_0001_holder", (100.0, 1.0, 0.0001), Matrix.Scale(2.0, 4, (0, 0, 1))),
                               ("x_on_a_0_01_to_50_holder", (0.01, 50.0, 1.0), Matrix.Scale(3.0, 4, (1, 0, 0)))):
        fresh()
        deck = plane(scale=scale)
        detail_ui.apply_panels(bpy.context, deck, RAISED)
        bpy.context.view_layer.update()
        kept = [detail_frame._axes(mod) for mod in detail_frame.frame_mods(deck)]
        deck.data.transform(edit)   # The matrix stays: an edit of the mesh.
        bpy.context.view_layer.update()
        mods = detail_frame.frame_mods(deck)
        check("mesh_only_%s_changes_no_frame" % label, len(mods) == len(kept) and all(
            np.allclose(detail_frame._axes(mod), axes) for mod, axes in zip(mods, kept)) and acknowledged(deck),
            [detail_frame._axes(mod).round(4).tolist() for mod in mods])


def copy_scope():
    fresh()
    donor = cube()
    receipt = detail_ui.apply_panels(bpy.context, donor, RAISED)
    bevel = donor.modifiers.new("Bevel", "BEVEL")
    plain = cube(location=(6.0, 0.0, 0.0))
    with selected(donor, plain):
        bpy.ops.object.modifier_copy_to_selected(modifier=bevel.name)
    bpy.context.view_layer.update()
    check("a_copied_bevel_changes_nothing", detail_frame.SEEN not in plain and "Bevel" in plain.modifiers)
    with selected(donor):
        bpy.ops.object.modifier_remove(modifier=receipt["modifier"])
    bpy.context.view_layer.update()
    check("a_holder_without_panels_keeps_no_evidence", not any(
        key in donor for key in (detail_frame.SEEN, detail_frame.BASIS)),
          sorted(donor.keys()))


def saved_pending():
    fresh()
    deck = plane(scale=(1.0, 1.0, 2.0))
    deck.name = "Saved deck"
    detail_ui.apply_panels(bpy.context, deck, RAISED)
    bpy.context.view_layer.update()
    before = height(deck)
    path = Path(OUT, "pending-evidence.blend")
    handler_away(lambda: apply(deck, scale=True),
                 lambda: bpy.ops.wm.save_as_mainfile(filepath=str(path), copy=True))
    bpy.ops.wm.open_mainfile(filepath=str(path))
    deck = bpy.data.objects["Saved deck"]
    pending = not acknowledged(deck)   # Unless opening the file already evaluated it.
    check_now(deck)
    check("evidence_pending_at_save_is_followed_after_open", abs(height(deck) - before) <= 1e-5 * before
          and acknowledged(deck), {"before": before, "after": height(deck), "pending_at_open": pending})


def isolated_users():
    """Apply Rotation with Isolate Users on two of three users of one mesh, the second with a zero scale axis: Blender
    would skip it while it isolates the selection, so the shared bake is refused whole with nothing changed; users of
    different scales each get the active one's matrix."""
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
    flat, other = users[1], users[2]
    flat_mesh = flat.data
    kept_axes = [detail_frame._axes(mod) for mod in detail_frame.frame_mods(flat)]
    before = world_points(first), world_points(other)
    try:
        with selected(first, flat):
            done = str(bpy.ops.object.transform_apply(location=False, rotation=True, scale=False,
                                                      isolate_users=True))
    except RuntimeError as error:   # Blender's own "Cannot apply to a multi user" report.
        done = str(error)
    bpy.context.view_layer.update()
    check("isolated_apply_with_a_user_it_would_skip_is_refused", "multi user" in done
          and first.data == flat_mesh and abs(first.rotation_euler.z - 0.5) < 1e-6, done)
    check("isolated_apply_corrects_no_skipped_user", flat.data == flat_mesh
          and all(np.allclose(detail_frame._axes(mod), axes) for mod, axes in zip(detail_frame.frame_mods(flat),
                                                                                     kept_axes)))
    check("isolated_apply_keeps_the_active_and_the_unselected_users", same_world(before[0], world_points(first))
          and same_world(before[1], world_points(other)), (described(before[0], world_points(first)),
                                                           described(before[1], world_points(other))))

    fresh()
    first = plane(scale=(1.0, 1.0, 2.0))
    detail_ui.apply_panels(bpy.context, first, RAISED)
    second = first.copy()
    second.location.x, second.scale = 5.0, (1.0, 1.0, 3.0)
    bpy.context.scene.collection.objects.link(second)
    bpy.context.view_layer.update()
    olds = [[detail_frame._axes(mod) for mod in detail_frame.frame_mods(user)] for user in (first, second)]
    with selected(first, second):
        bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    bpy.context.view_layer.update()
    moved = np.linalg.inv(np.diag([1.0, 1.0, 2.0]))   # The active user's scale went into the shared mesh.
    check("users_of_different_scales_each_follow_the_shared_move", all(
        np.allclose(detail_frame._axes(mod), axes @ moved, atol=1e-6)
        for user, axes_list in zip((first, second), olds)
        for mod, axes in zip(detail_frame.frame_mods(user), axes_list)) and first.data == second.data)


def singular_history():
    """A zero-scale Ctrl+A leaves the frames (nothing can follow it) and a valid one after it is followed."""
    fresh()
    deck = plane(scale=(1.0, 1.0, 2.0))
    detail_ui.apply_panels(bpy.context, deck, RAISED)
    bpy.context.view_layer.update()
    deck.scale = (1.0, 1.0, 0.0)
    bpy.context.view_layer.update()
    apply(deck, scale=True)   # Singular: its panels cannot be followed.
    bpy.context.view_layer.update()
    deck.scale = (1.0, 1.0, 2.0)
    bpy.context.view_layer.update()
    before = world_points(deck)
    apply(deck, scale=True)
    bpy.context.view_layer.update()
    check("after_a_zero_scale_apply_a_valid_apply_keeps_the_world_shape", same_world(before, world_points(deck)),
          described(before, world_points(deck)))


def mixed_order():
    """A script's apply (by Mesh.transform) and a Ctrl+A whose factors do not commute, in both orders, each step
    evaluated: the script's step is reported and changes no frame, Ctrl+A's step corrects it by exactly its own
    matrix, and the record ends consistent."""
    def data_scale(deck):
        deck.data.transform(Matrix.Diagonal((*deck.scale, 1.0)))
        deck.scale = (1.0, 1.0, 1.0)

    def data_rotation(deck):
        deck.data.transform(deck.rotation_euler.to_matrix().to_4x4())
        deck.rotation_euler = (0.0, 0.0, 0.0)
    for label, script_first in (("data_scale_then_ctrl_a_rotation", True), ("ctrl_a_scale_then_data_rotation", False)):
        fresh()
        deck = cube(rotation=(0.5, 0.0, 0.3), scale=(1.0, 2.5, 0.4))
        detail_ui.apply_panels(bpy.context, deck, RAISED)
        bpy.context.view_layer.update()
        frame = detail_frame._axes(detail_frame.frame_mods(deck)[0])
        if script_first:
            data_scale(deck)
            bpy.context.view_layer.update()
            native = np.array(deck.rotation_euler.to_matrix())   # Ctrl+A Rotation's matrix at that point.
            apply(deck, rotation=True)
        else:
            native = np.diag(list(deck.scale))
            apply(deck, scale=True)
            bpy.context.view_layer.update()
            data_rotation(deck)
        bpy.context.view_layer.update()
        check("%s_follows_only_ctrl_a" % label, np.allclose(
            detail_frame._axes(detail_frame.frame_mods(deck)[0]), frame @ np.linalg.inv(native), atol=1e-5)
            and (deck.session_uid, detail_frame.APPLY_SEEN) in detail_frame._state["logged"] and acknowledged(deck),
            detail_frame._axes(detail_frame.frame_mods(deck)[0]).round(4).tolist())


def pending_mesh_evidence():
    """Ctrl+A on a flat plane not yet checked when its mesh is renamed, duplicated with its object, or appended into
    a file holding a mesh of the same name: Blender kept the frame at the Apply, so each copy holds it."""
    def data_apply(deck):
        apply(deck, scale=True)

    fresh()
    deck = plane(scale=(1.0, 1.0, 2.0))
    detail_ui.apply_panels(bpy.context, deck, RAISED)
    bpy.context.view_layer.update()
    before = world_points(deck)
    handler_away(lambda: data_apply(deck), lambda: setattr(deck.data, "name", "Renamed deck"))
    check_now(deck)
    check("an_apply_then_a_rename_keeps_the_world_shape", same_world(before, world_points(deck)),
          described(before, world_points(deck)))

    fresh()
    deck = plane(scale=(1.0, 1.0, 2.0))
    detail_ui.apply_panels(bpy.context, deck, RAISED)
    bpy.context.view_layer.update()
    before = world_points(deck)

    def duplicate():
        with selected(deck):
            bpy.ops.object.duplicate()
    handler_away(lambda: data_apply(deck), duplicate)
    twin = next(obj for obj in bpy.data.objects if obj.type == "MESH" and obj != deck)
    check_now(deck, twin)
    check("an_apply_then_a_duplicate_keeps_both_world_shapes", twin.data != deck.data and same_world(before, world_points(deck))
          and same_world(before, world_points(twin)), described(before, world_points(twin)))

    fresh()
    deck = plane(scale=(1.0, 1.0, 2.0))
    deck.name, deck.data.name = "Appended deck", "Deck mesh"
    detail_ui.apply_panels(bpy.context, deck, RAISED)
    bpy.context.view_layer.update()
    before = world_points(deck)
    group_name = detail_frame.frame_mods(deck)[0].node_group.name
    library = Path(OUT, "pending-mesh.blend")
    handler_away(lambda: data_apply(deck),
                 lambda: bpy.ops.wm.save_as_mainfile(filepath=str(library), copy=True))
    fresh()
    bpy.data.meshes.new("Deck mesh")   # The names the appended mesh and panels group must give up.
    bpy.data.node_groups.new(group_name, "GeometryNodeTree")
    with bpy.data.libraries.load(str(library), link=False) as (data_from, data_to):
        data_to.objects = ["Appended deck"]
    appended = data_to.objects[0]
    bpy.context.scene.collection.objects.link(appended)
    check_now(appended)
    renamed = appended.data.name != "Deck mesh" and detail_frame.frame_mods(appended)[0].node_group.name != group_name
    check("an_apply_then_an_append_with_mesh_and_group_name_collisions_keeps_the_world_shape", renamed
          and same_world(before, world_points(appended)) and acknowledged(appended),
          described(before, world_points(appended)))


def copied_then_applied():
    """With the check away: a panels copy put into a stack that holds panels, Apply Modifier on the copy, and Duplicate
    Modifier on the surviving panels into the freed name. The duplicate keeps the surviving modifier's frame."""
    fresh()
    donor = cube()
    receipt = detail_ui.apply_panels(bpy.context, donor, RAISED)
    target = cube(location=(6.0, 0.0, 0.0))
    detail_ui.apply_panels(bpy.context, target, RAISED)
    target.scale = (2.0, 1.0, 1.0)   # Its own panels keep their frame of Add; a copy would take these axes.
    bpy.context.view_layer.update()
    own = detail_frame.frame_mods(target)[0]
    kept = detail_frame._axes(own)

    def copy_apply_duplicate():
        with selected(donor, target):
            bpy.ops.object.modifier_copy_to_selected(modifier=receipt["modifier"])
        copy = target.modifiers[-1]
        with bpy.context.temp_override(active_object=target, object=target):
            bpy.ops.object.modifier_apply(modifier=copy.name)
            bpy.ops.object.modifier_copy(modifier=own.name)
    handler_away(copy_apply_duplicate)
    check_now(target)
    mods = detail_frame.frame_mods(target)
    check("a_duplicate_into_a_freed_name_keeps_the_surviving_frame", len(mods) == 2 and all(
        np.allclose(detail_frame._axes(mod), kept, atol=1e-6) for mod in mods) and acknowledged(target),
        [detail_frame._axes(mod).round(3).tolist() for mod in mods])


def main():
    try:
        if not hasattr(bpy.types, "ANGELO_OT_detail_panels"):
            detail_ui.register()   # The add-on is not enabled in a factory-startup background run.
        for phase in (shared_mesh, replaced_mesh, checked_late, legacy_donors, nonuniform_edits, copy_scope,
                      saved_pending, isolated_users, singular_history, mixed_order, pending_mesh_evidence,
                      copied_then_applied):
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
    (OUT / "detail-evidence-cases.json").write_text(json.dumps(REPORT, indent=1, default=float), encoding="utf-8")
    print("ANGELO_DETAIL_EVIDENCE_CASES", "PASS" if REPORT["success"] else "FAIL", REPORT.get("failed_checks"))
    sys.exit(0 if REPORT["success"] else 1)


main()
