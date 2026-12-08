# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""Hooks and the shaded preview / Insert Detail surface. A Hook moves its vertices only by object⁻¹ · target ·
inverse, so a Hook at rest (as bound) leaves any geometry in place: the card's private preview and an inserted
detail stay faithful, while a moved Hook (object or bone target) changes what is drawn and is refused."""

import bmesh
import bpy
from mathutils import Matrix, Vector

from angelo_agent import bevel_edit_view
from angelo_agent.bevel_edit_revision import hooks_at_rest


class _Launch:
    def shading_available(self):
        return True


def _hooked(t, target_kind, moved, origin=(1.0, 2.0, 0.5), move=(0.25, 0.0, 0.0), scale=1.0):
    t.fresh()
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    mesh = bpy.data.meshes.new("Hooked box")
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new("Hooked box", mesh)
    scale = (scale,) * 3 if isinstance(scale, float) else scale
    obj.matrix_world = Matrix.Translation(origin) @ Matrix.Rotation(0.4, 4, 'Z') @ Matrix.Diagonal((*scale, 1.0))
    bpy.context.scene.collection.objects.link(obj)
    hook = obj.modifiers.new("Rail Hook", 'HOOK')
    if target_kind == "bone":
        armature = bpy.data.objects.new("Rig", bpy.data.armatures.new("Rig"))
        bpy.context.scene.collection.objects.link(armature)
        bpy.context.view_layer.objects.active = armature
        bpy.ops.object.mode_set(mode='EDIT')
        bone = armature.data.edit_bones.new("Handle")
        bone.head, bone.tail = (0.0, 0.0, 0.0), (0.0, 0.0, 1.0)
        bpy.ops.object.mode_set(mode='OBJECT')
        hook.object, hook.subtarget = armature, "Handle"
    else:
        handle = bpy.data.objects.new("Handle", None)
        bpy.context.scene.collection.objects.link(handle)
        handle.matrix_world = Matrix.Translation((3.0, -1.0, 2.0))
        hook.object = handle
    bpy.context.view_layer.update()
    # As Blender's own Assign/Reset: the inverse brings the target's current placement back to the object.
    world = hook.object.matrix_world
    if hook.subtarget:
        world = world @ hook.object.pose.bones[hook.subtarget].matrix
    hook.matrix_inverse = world.inverted() @ obj.matrix_world
    hook.vertex_indices_set([0])
    if moved:
        if hook.subtarget:
            hook.object.pose.bones[hook.subtarget].location = (0.0, 0.3, 0.0)
        else:
            hook.object.location += Vector(move)
    bpy.context.view_layer.update()
    return obj, hook


def _rest_noise(obj, hook):
    """Per mesh axis, how far Blender's float32 Hook composition may move a vertex at rest: the mesh's own spacing,
    or four float32 spacings of the world terms (the object's and target's placements and the offset between them)
    carried into that axis by the object's inverse, whichever is larger."""
    spacing = 2.0 ** -23
    size = max(abs(c) for vert in obj.data.vertices for c in vert.co)
    own = obj.matrix_world
    world = hook.object.matrix_world
    if hook.subtarget:
        world = world @ hook.object.pose.bones[hook.subtarget].matrix
    terms = [max(1.0, abs(own[k][3]), abs(world[k][3]), abs(own[k][3] - world[k][3])) for k in range(3)]
    to_local = own.inverted_safe().to_3x3()
    return [max(16 * spacing * size, 4 * spacing * sum(abs(to_local[i][k]) * terms[k] for k in range(3)))
            for i in range(3)]


def hooks(t):
    # A far mesh, a same-axis or cross-axis move and an unapplied scale all count as moving when Blender moves the
    # bound vertex, and as at rest when it doesn't (moves below a world placement's float32 spacing are a
    # documented limit).
    cases = (("object", (1.0, 2.0, 0.5), (0.25, 0.0, 0.0), 1.0), ("bone", (1.0, 2.0, 0.5), (0.25, 0.0, 0.0), 1.0),
             ("far_object_same_axis", (1e5, 0.0, 0.0), (0.0625, 0.0, 0.0), 1.0),
             ("far_object_cross_axis", (1e5, 0.0, 0.0), (0.0, 0.0625, 0.0), 1.0),
             # Far along X, a small Y move: X's magnitude must not loosen the Y bound (review round 12).
             ("far_object_small_cross_axis", (1e5, 0.0, 0.0), (0.0, 0.04, 0.0), 1.0),
             ("scaled_object", (1.0, 2.0, 0.5), (0.0, 0.0, 0.01), 0.05),
             ("thin_panel_y_move", (16.0, 0.0, 0.0), (0.0, 2.0 ** -8, 0.0), (1.0, 1.0, 2.0 ** -10)))
    for label, origin, move, scale in cases:
        for moved in (False, True):
            obj, hook = _hooked(t, "bone" if label == "bone" else "object", moved, origin, move, scale)
            evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).data.vertices[0].co
            # What Blender's own evaluation does to the bound vertex, per mesh axis. Even at rest Blender composes
            # object⁻¹ · target · inverse in float32, so the world terms' roundoff reaches each mesh axis through the
            # object's inverse (×20 at an unapplied 0.05 scale): a bound in the mesh's own spacing alone flips with the
            # platform's rounding (fused multiply-add on arm64). Moves beyond that floor are real.
            bound = _rest_noise(obj, hook)
            moved_by = [abs(a - b) for a, b in zip(evaluated, obj.data.vertices[0].co)]
            margin = max(d / b for d, b in zip(moved_by, bound))
            displaced = margin > 1.0
            refusal = bevel_edit_view.preview_refusal(obj, _Launch())
            expected = bevel_edit_view.UNSUPPORTED_MODIFIERS if displaced else ""
            if moved and not displaced:
                expected = None   # A move Blender itself does not resolve: no claim either way.
            name = f"{label}_hook_{'moved' if moved else 'at_rest'}"
            t.check("preview_admission_" + name, (displaced or not moved) and refusal == expected and
                    hooks_at_rest(obj) == (not displaced), displaced=displaced, refusal=refusal, expected=expected)
            if moved:
                # Every case's move is one Blender resolves: the floor must stay below it, or the check claims nothing.
                t.check(f"preview_admission_{label}_hook_move_above_rest_noise", margin > 1.0, margin=margin,
                        bound=max(bound))
            if moved and label == "scaled_object":
                # The 0.01 world move is 0.2 mesh units at a 0.05 scale; the floor is about 4e-5 of those.
                t.check("preview_admission_scaled_object_rest_noise_far_below_move", max(bound) < 1e-3 * 0.2,
                        bound=max(bound), moved_by=max(moved_by))
