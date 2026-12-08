# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A multi-user Apply Transform with panels on the shared mesh (doc/angelo/detail_kit.rst, "Native frame"): applied
when every other user keeps its shape and place in real arithmetic (BKE_object_angelo_frame_shared_apply_keeps),
refused when Blender's compensation would move one. Background.

* Refused: users turned apart (a quarter turn; half and a twelfth of a degree on a 100 m wall), a flat user whose
  relief would grow, a scale moved onto another axis by an axis-cycling turn (the review's 1/16384 under a 64x
  parent; held out, 1/4096 by a quarter turn about X), a zero Delta Scale axis.
* Applied (exact up to float rounding): users apart at 200 m, a common scale of 128, under a parent 20 m out (with
  and without Keep Transform), under a turned scaled Keep Transform parent, parents scaled 8 and 1/8, Apply All under
  two turned parents and of users differing by scale, a recipient carrying Delta Location (the review's) or Delta
  Rotation (held out), an axis-angle recipient.
* Refused as Blender would carry them out: a parent inverse left by a deleted Keep Transform parent (Location; held
  out, Apply All under a turned one), a rotation its mode cannot keep (a 2^-13 axis angle; an Euler next to gimbal
  lock), an active user under a parent flattened to zero.

Writes detail-shared-apply.json under ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import traceback
from pathlib import Path

import bpy

from angelo_agent import detail_frame, detail_ui  # noqa: E402
from detail_evidence_support import (  # noqa: E402
    REPORT, RAISED, acknowledged, check, cube, fresh, plane, same_world, selected, world_points)

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-detail-shared-apply"))
OUT.mkdir(parents=True, exist_ok=True)


def axes_of(obj):
    return [detail_frame._axes(mod).round(5).tolist() for mod in detail_frame.frame_mods(obj)]


def positions(obj):
    return [tuple(v.co) for v in obj.data.vertices]


def empty(name, location=(0.0, 0.0, 0.0), scale=1.0):
    obj = bpy.data.objects.new(name, None)
    bpy.context.scene.collection.objects.link(obj)
    obj.location, obj.scale = location, (scale,) * 3
    bpy.context.view_layer.update()
    return obj


def attempt(users, **channels):
    try:
        with selected(*users):
            return str(bpy.ops.object.transform_apply(**channels))
    except RuntimeError as error:   # Blender's own "Cannot apply to a multi user" report.
        return str(error)


def refused_channels(label, active, other, **channels):
    mesh, before, kept = positions(active), world_points(other), (tuple(other.scale), tuple(other.location))
    done = attempt((active, other), **channels)
    bpy.context.view_layer.update()
    check("a_shared_apply_that_would_move_a_user_is_refused_" + label, "FINISHED" not in done
          and positions(active) == mesh and same_world(before, world_points(other))
          and (tuple(other.scale), tuple(other.location)) == kept, done)


def channel_cases():
    """The review of 42ac20e827f: a scale moved onto another axis is refused however the parents scale the
    computation; Delta Location (and, held out, Delta Rotation) on the recipient is applied; a zero Delta Scale axis
    is refused."""
    fresh()
    parent = empty("Sixty-four", scale=64.0)
    active = cube()
    detail_ui.apply_panels(bpy.context, active, RAISED)
    other = active.copy()
    bpy.context.scene.collection.objects.link(other)
    active.parent, active.scale = parent, (1.0 / 64.0,) * 3
    active.rotation_mode, active.rotation_quaternion = "QUATERNION", (0.5, 0.5, 0.5, 0.5)   # X -> Y -> Z -> X
    other.location, other.scale = (5.0, 0.0, 0.0), (1.0, 1.0, 1.0 + 2.0 ** -14)
    bpy.context.view_layer.update()
    refused_channels("a_scale_cycled_onto_another_axis_under_a_64x_parent", active, other,
                     location=False, rotation=True, scale=False)
    fresh()
    active = cube(rotation=(1.5707963267948966, 0.0, 0.0))
    detail_ui.apply_panels(bpy.context, active, RAISED)
    other = active.copy()
    bpy.context.scene.collection.objects.link(other)
    other.location, other.rotation_euler, other.scale = (4.0, 0.0, 0.0), (0.0, 0.0, 0.0), (1.0, 1.0 + 1.0 / 4096, 1.0)
    bpy.context.view_layer.update()
    refused_channels("a_scale_moved_by_a_quarter_turn", active, other, location=False, rotation=True, scale=False)
    fresh()
    active = cube(rotation=(0.0, 0.7853981633974483, 0.0))
    detail_ui.apply_panels(bpy.context, active, RAISED)
    other = active.copy()
    bpy.context.scene.collection.objects.link(other)
    other.location, other.rotation_euler, other.delta_scale = (4.0, 0.0, 0.0), (0.0, 0.0, 0.0), (1.0, 1.0, 0.0)
    bpy.context.view_layer.update()
    refused_channels("a_zero_delta_scale_axis", active, other, location=True, rotation=True, scale=True)
    # An axis Blender's float decomposition would zero (its square under normalize_v3's cutoff): refused.
    fresh()
    active = cube(scale=(2.0, 2.0, 2.0))
    detail_ui.apply_panels(bpy.context, active, RAISED)
    other = active.copy()
    bpy.context.scene.collection.objects.link(other)
    other.location, other.scale = (4.0, 0.0, 0.0), (2.0 ** -58, 1.0, 1.0)
    bpy.context.view_layer.update()
    refused_channels("an_axis_too_short_for_blenders_float_length", active, other,
                     location=False, rotation=False, scale=True)
    # Delta Location under parents scaled 1/8 and 8 (the review's), and held out, Delta Rotation with Apply All.
    fresh()
    small, large = empty("Eighth", scale=0.125), empty("Eight", location=(0.0, 20.0, 0.0), scale=8.0)
    active = cube(location=(0.01, 0.0, 0.0))
    detail_ui.apply_panels(bpy.context, active, RAISED)
    other = active.copy()
    bpy.context.scene.collection.objects.link(other)
    active.parent, other.parent = small, large
    other.location, other.delta_location = (-16.0, 0.0, 0.0), (16.0, 0.0, 0.0)
    applied_pair("a_recipient_with_delta_location_under_parents_scaled_8_and_an_eighth", active, other,
                 location=True, rotation=False, scale=False)
    fresh()
    active = cube(rotation=(0.0, 0.0, 0.7), scale=(1.5, 1.5, 1.5))
    detail_ui.apply_panels(bpy.context, active, RAISED)
    other = active.copy()
    bpy.context.scene.collection.objects.link(other)
    other.location, other.rotation_euler, other.scale = (-3.0, 2.0, 0.5), (0.0, 0.2, 0.0), (0.5, 0.5, 0.5)
    other.delta_rotation_euler = (0.4, 0.0, 0.0)
    applied_pair("apply_all_with_a_recipient_carrying_delta_rotation", active, other,
                 location=True, rotation=True, scale=True)


def written_back_cases():
    """The review of d483249e3f2: Blender's Apply multiplies a parent inverse left behind by a deleted Keep Transform
    parent, and writes the new rotation through the user's rotation mode; a shared Apply Blender would carry out with
    either effect moving a user is refused, an ordinary one in the same modes applied."""
    fresh()
    active = cube(location=(2.0, 0.0, 0.0))
    detail_ui.apply_panels(bpy.context, active, RAISED)
    other = active.copy()
    bpy.context.scene.collection.objects.link(other)
    other.location.x = 10.0
    holder = empty("Deleted parent", location=(5.0, 0.0, 0.0))
    active.parent, active.matrix_parent_inverse = holder, holder.matrix_world.inverted()
    bpy.data.objects.remove(holder)   # Deleting the parent leaves the stored parent inverse behind.
    bpy.context.view_layer.update()
    check("a_deleted_parent_leaves_its_inverse", active.parent is None
          and abs(active.matrix_parent_inverse.translation.x + 5.0) < 1e-6, list(active.matrix_parent_inverse))
    refused_channels("a_parent_inverse_left_by_a_deleted_parent", active, other,
                     location=True, rotation=False, scale=False)
    fresh()
    active = cube(location=(1.0, 2.0, 0.0), scale=(1.5, 1.5, 1.5))
    detail_ui.apply_panels(bpy.context, active, RAISED)
    other = active.copy()
    bpy.context.scene.collection.objects.link(other)
    other.location, other.scale = (-4.0, 1.0, 0.0), (1.0, 1.0, 1.0)
    holder = empty("Turned parent", location=(-3.0, 7.0, 1.0))
    holder.rotation_euler = (0.0, 0.0, 0.6)
    bpy.context.view_layer.update()
    active.parent, active.matrix_parent_inverse = holder, holder.matrix_world.inverted()
    bpy.data.objects.remove(holder)
    refused_channels("apply_all_with_a_turned_parents_inverse_left_behind", active, other,
                     location=True, rotation=True, scale=True)
    # Rotation modes: a 2^-13 axis angle (its cosine rounds to 1) and an Euler next to gimbal lock lose their angle.
    for label, setup in (("a_tiny_axis_angle", lambda o: (setattr(o, "rotation_mode", "AXIS_ANGLE"),
                                                         setattr(o, "rotation_axis_angle", (2.0 ** -13, 0.0, 0.0, 1.0)))),
                         ("an_euler_next_to_gimbal_lock", lambda o: setattr(o, "rotation_euler",
                                                                            (0.0, 1.5707788, 1.5707963267948966)))):
        fresh()
        active = cube(scale=(2.0, 2.0, 2.0))
        detail_ui.apply_panels(bpy.context, active, RAISED)
        other = active.copy()
        bpy.context.scene.collection.objects.link(other)
        other.location, other.scale = (5.0, 0.0, 0.0), (1.0, 1.0, 1.0)
        setup(other)
        bpy.context.view_layer.update()
        refused_channels("a_rotation_its_mode_cannot_keep_" + label, active, other,
                         location=True, rotation=True, scale=True)
    fresh()
    active = cube(scale=(2.0, 2.0, 2.0))
    detail_ui.apply_panels(bpy.context, active, RAISED)
    other = active.copy()
    bpy.context.scene.collection.objects.link(other)
    other.location, other.scale, other.rotation_mode = (5.0, 0.0, 0.0), (1.0, 1.0, 1.0), "AXIS_ANGLE"
    other.rotation_axis_angle = (0.6, 0.3, 0.2, 0.9)
    applied_pair("apply_all_with_an_axis_angle_recipient", active, other, location=True, rotation=True, scale=True)
    # A sheared parent inverse left behind (an inner Empty deleted under a scaled, turned outer one): Blender hands its
    # rotation converter the normalized columns, not the nearest rotation. Axis angle: it would turn the recipient
    # about 1.74 degrees, refused; quaternion with columns that stay unskewed: exact, applied (the review's two).
    for label, mode, outer_scale, outer_turn, expect in (
            ("axis_angle_turned_by_a_sheared_inverse", "AXIS_ANGLE", (1.0, 17.0 / 16.0, 1.0), "z45", False),
            ("quaternion_under_an_unskewed_sheared_inverse", "QUATERNION", (-1.0, -1.0, 0.25), "z_to_111", True)):
        fresh()
        from mathutils import Euler, Quaternion, Vector
        outer = empty("Outer")
        outer.scale = outer_scale
        outer.rotation_mode = "QUATERNION"
        turn = (Euler((0.0, 0.0, 0.7853981633974483)).to_quaternion() if outer_turn == "z45"
                else Vector((0.0, 0.0, 1.0)).rotation_difference(Vector((1.0, 1.0, 1.0))))
        outer.rotation_quaternion = turn
        inner = empty("Inner")
        inner.rotation_mode = "QUATERNION"
        inner.rotation_quaternion = turn.inverted()
        inner.parent = outer
        bpy.context.view_layer.update()
        active = cube()
        detail_ui.apply_panels(bpy.context, active, RAISED)
        other = active.copy()
        bpy.context.scene.collection.objects.link(other)
        other.location.x = 4.0
        for user in (active, other):
            user.rotation_mode = mode
            if mode == "AXIS_ANGLE":   # Both users turned 180 degrees about Z, in their own mode.
                user.rotation_axis_angle = (3.141592653589793, 0.0, 0.0, 1.0)
            else:
                user.rotation_quaternion = (0.0, 0.0, 0.0, 1.0)
        bpy.context.view_layer.update()
        active.parent, active.matrix_parent_inverse = inner, inner.matrix_world.inverted()
        bpy.data.objects.remove(inner)
        bpy.context.view_layer.update()
        if expect:
            applied_pair(label, active, other, location=False, rotation=True, scale=False)
        else:
            refused_channels(label, active, other, location=False, rotation=True, scale=False)
    # A singular active parent (scaled to zero after the panels were added): Blender's inverse fails, refused.
    fresh()
    holder = empty("Flattened parent")
    active = cube()
    detail_ui.apply_panels(bpy.context, active, RAISED)
    other = active.copy()
    bpy.context.scene.collection.objects.link(other)
    other.location.x = 4.0
    active.parent = holder
    holder.scale.x = 0.0
    bpy.context.view_layer.update()
    refused_channels("an_active_user_under_a_flattened_parent", active, other,
                     location=True, rotation=True, scale=True)


def applied_pair(label, active, other, **channels):
    bpy.context.view_layer.update()
    shapes = [world_points(user) for user in (active, other)]
    done = attempt((active, other), **channels)
    bpy.context.view_layer.update()
    check("a_shared_apply_exact_up_to_rounding_is_applied_" + label, "FINISHED" in done and all(
        same_world(shape, world_points(user), tolerance=1e-4) for shape, user in zip(shapes, (active, other)))
          and acknowledged(other), done)


def turned_shared_users():
    """Two users of one mesh, the active one turned (90 degrees, and half a degree on a 100 m wall) and scaled
    (2, 1, 1), the other at rest, Apply Scale: Blender would compensate the other from the active one's matrix and
    move it (by about 11 mm on the wall), so the shared bake is refused."""
    for label, turn, size in (("a_quarter_turn", 1.5707963267948966, 1.0), ("half_a_degree_on_a_wall", 0.0087266, 50.0),
                              ("a_twelfth_of_a_degree_on_a_wall", 0.0013963, 50.0)):
        refused_turned(label, turn, size)
    # Users that differ only by location: Blender's compensation is exact up to rounding (5 um at 200 m): applied.
    fresh()
    active = cube(location=(200.0, 0.0, 0.0))
    detail_ui.apply_panels(bpy.context, active, RAISED)
    other = active.copy()
    bpy.context.scene.collection.objects.link(other)
    other.location.x = 0.01
    bpy.context.view_layer.update()
    before = world_points(other)
    with selected(active, other):
        done = str(bpy.ops.object.transform_apply(location=True, rotation=False, scale=False))
    bpy.context.view_layer.update()
    # The baked mesh now sits 200 m out in its own coordinates: a few float ulps there (about 15 um each).
    check("a_shared_apply_location_of_users_apart_is_applied", "FINISHED" in done
          and same_world(before, world_points(other), tolerance=1e-4) and acknowledged(other), done)
    refused_relief()
    # Held out (none of these shapes was used to build the rule): exactly compensable shared applies whose rounding
    # happens at a world scale larger than the mesh-local bake: a common scale of 128, a common parent 20 m out, and
    # Apply All of users that differ only by scale. Each is applied with both users' world shapes kept.
    applied_shared("a_common_scale_of_128", dict(location=True, rotation=False, scale=False),
                   ((20.0, 0.0, 0.0), (128.0,) * 3), ((0.01, 0.0, 0.0), (128.0,) * 3))
    applied_shared("users_under_a_parent_20_m_out", dict(location=True, rotation=False, scale=False),
                   ((0.125, 0.0, 0.0), (1.0,) * 3), ((0.01, 0.0, 0.0), (1.0,) * 3), parent_at=(20.0, 0.0, 0.0))
    applied_shared("apply_all_of_users_differing_by_scale", dict(location=True, rotation=True, scale=True),
                   ((1.01, 0.0, 0.0), (1.0,) * 3), ((1.01, 0.0, 0.0), (64.0,) * 3))
    # Parented with Keep Transform (a parent inverse): Blender adds the parent's location and its inverse's in
    # separate products, so the rounding happens at the parent's distance.
    applied_shared("users_parented_with_keep_transform_20_m_out", dict(location=True, rotation=False, scale=False),
                   ((0.125, 0.0, 0.0), (1.0,) * 3), ((0.01, 0.0, 0.0), (1.0,) * 3), parent_at=(20.0, 0.0, 0.0),
                   keep_transform=True)
    applied_shared("users_under_a_turned_scaled_keep_transform_parent", dict(location=True, rotation=False, scale=False),
                   ((0.3, -0.2, 0.05), (1.0,) * 3), ((-0.7, 0.4, 0.0), (1.0,) * 3), parent_at=(-37.0, 12.5, 3.0),
                   keep_transform=True, parent_turn=(0.0, 0.0, 0.7), parent_scale=3.0)
    # Different parents whose scales multiply up inside the compensation (8 and 1/8: +1,280 m and -1,280 m cancel in
    # it), and held out, a turned active under one turned parent and the recipient under another, Apply All.
    applied_shared("users_under_parents_scaled_8_and_an_eighth", dict(location=True, rotation=False, scale=False),
                   ((0.125, 0.0, 0.0), (0.125,) * 3), ((0.00625, 0.0, 0.0), (1.0,) * 3), parent_at=(20.0, 0.0, 0.0),
                   keep_transform=True, other_parent=((0.0, 0.0, 0.0), None, 8.0))
    applied_shared("apply_all_under_two_turned_parents", dict(location=True, rotation=True, scale=True),
                   ((2.0, -1.0, 0.5), (1.5,) * 3), ((-3.0, 4.0, 1.0), (0.75,) * 3), parent_at=(60.0, -25.0, 4.0),
                   parent_turn=(0.3, 0.0, 1.1), parent_scale=0.5,
                   other_parent=((-140.0, 33.0, -8.0), (0.0, 0.9, -0.4), 4.0))


def applied_shared(label, channels, active_at, other_at, parent_at=None, keep_transform=False, parent_turn=None,
                   parent_scale=1.0, other_parent=None):
    """Two users of one mesh (Panels on the active one), each at (location, scale); under one parent at ``parent_at``
    (Keep Transform or not), or the other user under its own ``other_parent`` = (location, turn, uniform scale), made
    with an identity parent inverse. The shared Apply is exact up to rounding: applied, both world shapes kept."""
    fresh()
    active = cube(location=active_at[0], scale=active_at[1])
    detail_ui.apply_panels(bpy.context, active, RAISED)
    other = active.copy()
    bpy.context.scene.collection.objects.link(other)
    other.location, other.scale = other_at
    if parent_at is not None:
        parent = bpy.data.objects.new("Shared parent", None)
        bpy.context.scene.collection.objects.link(parent)
        parent.location, parent.scale = parent_at, (parent_scale,) * 3
        if parent_turn is not None:
            parent.rotation_euler = parent_turn
        bpy.context.view_layer.update()
        for user in (active, other) if other_parent is None else (active,):
            user.parent = parent
            if keep_transform:   # As Object (Keep Transform): the world stays, the inverse holds the parent.
                user.matrix_parent_inverse = parent.matrix_world.inverted()
    if other_parent is not None:
        second = bpy.data.objects.new("Other parent", None)
        bpy.context.scene.collection.objects.link(second)
        second.location, second.scale = other_parent[0], (other_parent[2],) * 3
        if other_parent[1] is not None:
            second.rotation_euler = other_parent[1]
        bpy.context.view_layer.update()
        other.parent = second
    bpy.context.view_layer.update()
    shapes = [world_points(user) for user in (active, other)]
    with selected(active, other):
        done = str(bpy.ops.object.transform_apply(**channels))
    bpy.context.view_layer.update()
    check("a_shared_apply_exact_up_to_rounding_is_applied_" + label, "FINISHED" in done and all(
        same_world(shape, world_points(user), tolerance=1e-4) for shape, user in zip(shapes, (active, other)))
          and acknowledged(other), done)


def refused_relief():
    """Two users of a flat mesh: the recipient holds raised panels at a thin Z scale (0.002); the active one is scaled
    (1, 1, 2) and turned a twentieth of a degree about Y. Every mesh corner would stay put (the mesh is flat), but the
    recipient's reconstructed Z scale would grow by a third, and the panels' relief with it: refused."""
    fresh()
    active = plane(rotation=(0.0, 0.00087266, 0.0), scale=(1.0, 1.0, 2.0))
    other = active.copy()
    bpy.context.scene.collection.objects.link(other)
    other.location.x, other.rotation_euler, other.scale = 4.0, (0.0, 0.0, 0.0), (1.0, 1.0, 0.002)
    bpy.context.view_layer.update()
    detail_ui.apply_panels(bpy.context, other, RAISED)
    bpy.context.view_layer.update()
    mesh, before = positions(active), world_points(other)
    try:
        with selected(active, other):
            done = str(bpy.ops.object.transform_apply(location=False, rotation=False, scale=True))
    except RuntimeError as error:
        done = str(error)
    bpy.context.view_layer.update()
    check("a_shared_apply_that_would_change_a_flat_users_relief_is_refused", "multi user" in done
          and positions(active) == mesh and same_world(before, world_points(other))
          and abs(other.scale.z - 0.002) < 1e-9, done)


def refused_turned(label, turn, size):
    fresh()
    bpy.ops.mesh.primitive_cube_add(size=2.0 * size)
    active = bpy.context.active_object
    active.rotation_euler, active.scale = (0.0, 0.0, turn), (2.0, 1.0, 1.0)
    bpy.context.view_layer.update()
    detail_ui.apply_panels(bpy.context, active, {**RAISED, "panel_size": 0.5 * size})
    other = active.copy()
    bpy.context.scene.collection.objects.link(other)
    other.location.x, other.rotation_euler, other.scale = 6.0 * size, (0.0, 0.0, 0.0), (1.0, 1.0, 1.0)
    bpy.context.view_layer.update()
    mesh, before = positions(active), world_points(other)
    try:
        with selected(active, other):
            done = str(bpy.ops.object.transform_apply(location=False, rotation=False, scale=True))
    except RuntimeError as error:
        done = str(error)
    bpy.context.view_layer.update()
    check("a_shared_apply_that_would_move_a_differently_turned_user_is_refused_" + label, "multi user" in done
          and positions(active) == mesh and same_world(before, world_points(other)), done)



def main():
    try:
        if not hasattr(bpy.types, "ANGELO_OT_detail_panels"):
            detail_ui.register()   # The add-on is not enabled in a factory-startup background run.
        for phase in (turned_shared_users, channel_cases, written_back_cases):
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
    (OUT / "detail-shared-apply.json").write_text(json.dumps(REPORT, indent=1, default=float), encoding="utf-8")
    print("ANGELO_DETAIL_SHARED_APPLY", "PASS" if REPORT["success"] else "FAIL", REPORT.get("failed_checks"))
    sys.exit(0 if REPORT["success"] else 1)


main()
