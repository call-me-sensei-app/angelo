# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Edit Mode on an armature from a tool, and the rigging tools' shared errors (doc/angelo/rigging.rst).

``edit_bones(obj)`` enters Edit Mode on ``obj`` and puts everything back afterwards: the active object, the mode the
person was in, and the object's own hidden state. An armature hidden in the viewport is shown for the edit and hidden
again; one outside the view layer (an excluded collection) can't be edited, and the tool says so instead of raising.
"""

import contextlib

import bpy

from .ui_text import list_join, rpt_


class RigError(Exception):
    """``args[0]`` is a code; ``explain`` turns it into the translated message; ``args[1:]`` are names it lists."""


class Note(str):
    """A report line saying how a result was obtained, not what went wrong (``report_lines``)."""


def switched_report(solved, result):
    """``result`` naming the rig's own switches Pose Body set (an IK/FK switch to FK, ``solved["switched"]``) so its
    controls pose the body: they stay set, so the person is told whichever way the pose came out. Each as
    "property (bone)": a generated Rigify rig has one IK_FK per limb, told apart only by its bone."""
    if not solved.get("switched"):
        return result
    return rpt_("{result}; set {switches} so the rig's own controls pose the body", result=result,
                switches=list_join(sorted("%s (%s)" % (key, owner) for owner, key in solved["switched"])))


def report_lines(op, message):
    """Report ``message`` (a line, or a list of them) on operator ``op``: its notes (``Note``) and then its first other
    line as information, each further line as its own warning (sentences are never joined; Blender's banner shows the
    last report, so an actionable warning stays there, and with none the outcome line does)."""
    lines = message if isinstance(message, list) else [message]
    rest = [line for line in lines if not isinstance(line, Note)]
    for line in [line for line in lines if isinstance(line, Note)] + rest[:1]:
        op.report({'INFO'}, line)
    for line in rest[1:]:
        op.report({'WARNING'}, line)


def explain(error):
    code = error.args[0]
    names = ", ".join(str(n) for n in error.args[1:])
    if code == "step_failed":   # (step, Blender's own reason): the step by its translated name.
        from .rig_auto_skin import STEPS
        from .ui_text import iface_
        step = iface_(STEPS.get(str(error.args[1]), str(error.args[1]))) if len(error.args) > 1 else ""
        reason = str(error.args[2]) if len(error.args) > 2 else ""
        return (rpt_("The rig could not be built: {step} failed ({reason})", step=step, reason=reason) if reason
                else rpt_("The rig could not be built: {step} failed", step=step))
    messages = {
        "no_action": rpt_("The source armature plays no action"),
        "range_too_large": rpt_("The frame range is too large to bake in one pass (maximum 50,000 frames)"),
        "too_long": rpt_("Retargeting onto this rig would take about {names} s, more than one turn allows: retarget a "
                         "shorter clip, or ask the person to run Retarget animation themselves", names=names),
        "pose_too_long": rpt_("Posing this rig through its own controls would take about {names} s, more than one "
                              "turn allows: ask the person to run Pose Body themselves", names=names),
        "no_hips": rpt_("No hips were found on both rigs"),
        "twist_not_local": rpt_("{names} is linked from another file or is a library override: make it local to set "
                                "its twist limits", names=names),
        "twist_range": rpt_("A twist limit saved on these bones is not a usable range (both ends numbers, the rest "
                            "between them): fix it in the Twist Limits panel or Reset to a Body's Ranges ({names})",
                            names=names),
        "no_root": rpt_("There is no bone above the hips to carry root motion; use In Place"),
        "axis_angle_turn": rpt_("Turn cannot rewrite Axis Angle rotation: switch {names} to Quaternion or XYZ Euler "
                                "first", names=names),
        "source_no_slot": rpt_("The action {names} is linked from another file or is a library override and has no "
                               "slot for an armature, so it cannot be read without changing it there: make it local "
                               "first", names=names),
        "action_linked": rpt_("The action {names} is linked from another file or is a library override, so keys "
                              "written into it would be lost on reload: make it local first", names=names),
        "action_silent": rpt_("The action {names}'s bottom animation layer is muted or has no influence, so keys "
                              "written into it would not play: unmute it or raise its influence first", names=names),
        "action_sampled": rpt_("The action {names} has a curve baked to samples: convert it to keyframes first "
                               "(Graph Editor: Key > Samples to Keys)", names=names),
        "action_layered": rpt_("The action {names} plays from more than its bottom animation layer: merge its layers "
                               "first (Merge All in the Animation Layers panel)", names=names),
        "no_deform": rpt_("The control rig has no deforming bones"),
        "not_in_view_layer": rpt_("The armature is not in the view layer (its collection is excluded)"),
        "same_rig": rpt_("The source and the target are the same armature"),
        "multi_strip_track": rpt_("An NLA track holds several strips: bake or split it first ({names})", names=names),
        "not_local": rpt_("These are linked from another file or are library overrides, so the export cannot "
                          "stage them: make them local first ({names})", names=names),
        "hidden": rpt_("These are hidden or excluded from the view layer, so the file would miss them: show them first "
                       "({names})", names=names),
        "no_slot": rpt_("These clips have no action slot for the armature: assign one first ({names})", names=names),
        "constrained": rpt_("These bones are already driven by the rig's own controls; use its IK/FK switch "
                            "({names})", names=names),
        "no_limbs": rpt_("No arms or legs were found on this rig"),
        "scaled_flat": rpt_("This rig is scaled to zero along an axis, so it cannot be posed: give it a scale first"),
        "no_ik": rpt_("This rig has no IK controls; add them first"),
        "no_role": rpt_("These parts were not found on this rig ({names})", names=names),
        "no_mesh": rpt_("Select the character's mesh to rig"),
        "already_rigged": rpt_("This mesh already has an Armature modifier; remove it first"),
        "not_editable": rpt_("This mesh is linked from another file or is a library override, so it cannot be rigged "
                             "here: make it local first ({names})", names=names),
        "shared_mesh": rpt_("Other objects share this mesh's data, and rigging would change them too: make it single "
                            "user first (Object > Relations > Make Single User) ({names})", names=names),
        "parented_to_armature": rpt_("This mesh already follows the armature it is parented to: clear its parent "
                                     "first (Alt+P) ({names})", names=names),
        "parent_scaled": rpt_("The mesh's parent is scaled unevenly, which would shear the rig under it: apply its "
                              "scale first (Object > Apply > Scale) ({names})", names=names),
        "mesh_gone": rpt_("The mesh was removed while its markers were open, so nothing was rigged"),
        "moved": rpt_("Skinning would have moved the mesh from its place, so nothing was changed ({names})",
                      names=names),
        "no_rigify": rpt_("Rigify could not be turned on"),
        "rigify_off": rpt_("Rigify is off: turn it on in Preferences > Add-ons, or run Rig from Markers yourself (it turns "
                           "Rigify on for you)"),
        "review_first": rpt_("Rig from Markers builds only from markers the person has checked: propose them with "
                             "angelo.auto_rig_propose, then the person opens Rig from Markers to check them and build"),
        "markers_json": rpt_("markers is a JSON object of marker names to world positions [x, y, z]"),
        "markers_unknown": rpt_("These are not rig marker names: {names}", names=names),
        "markers_far": rpt_("These markers are far off the character (more than its height from it): {names}",
                            names=names),
        "markers_point": rpt_("These markers need a world position of three numbers [x, y, z]: {names}",
                              names=names),
        "no_character": rpt_("This mesh is too small or flat to find a character's joints in"),
        "not_standing": rpt_("This mesh is not shaped like a standing character (it is {names} of its height long "
                             "and stands on no legs): stand it upright on the floor, Z up (a Y-up import is lying "
                             "down), then try again", names=names),
        "no_landmarks": rpt_("These points were not found on the character; place them with the markers "
                             "({names})", names=names),
        "generate_failed": rpt_("Rigify could not build the rig: {names}", names=names),
        "unweighted": rpt_("Some of the mesh got no weights, even through a remeshed stand-in ({names} vertices)",
                           names=names),
    }
    return messages.get(code, rpt_("The rigs could not be paired"))


@contextlib.contextmanager
def edit_bones(obj):
    """Yield ``obj.data.edit_bones`` in Edit Mode; restore the active object, its mode and ``obj``'s visibility after
    (the person's Pose, Edit or Sculpt Mode on another object included). In a motion job's work scene
    (motion_workspace) only ``obj`` changes mode, and no undo step is pushed: an undo must never land in the middle
    of a job."""
    if bpy.context.scene.get("angelo_work_scene"):
        with _work_edit_bones(obj) as edit:
            yield edit
        return
    from .legacy_names import PROGRAM_STAGE, read_property
    if read_property(bpy.context.scene, PROGRAM_STAGE):   # The scene it runs in, never a saved marker elsewhere.
        # A program's private stage: Edit Mode there autosaves it and cannot commit (Codex r8 of Mac 2 audit PB-02).
        raise ValueError("a program cannot add or edit bones while it runs: "   # i18n: model-facing (wrapped bake)
                         "do it in a script of its own first")
    view_layer = bpy.context.view_layer
    if obj.name not in view_layer.objects:
        # The view layer lists an object linked a moment ago (a new collection) only once it resyncs; neither the
        # lookup nor iteration does that. Resync once, then an object still missing is truly excluded.
        view_layer.update()
        if obj.name not in view_layer.objects:
            raise RigError("not_in_view_layer")
    previous = view_layer.objects.active
    previous_mode = previous.mode if previous is not None else 'OBJECT'
    hidden, hidden_viewport = obj.hide_get(), obj.hide_viewport
    if previous is not None and previous_mode != 'OBJECT':
        with bpy.context.temp_override(active_object=previous, object=previous,
                                       edit_object=previous if previous_mode == 'EDIT' else None,
                                       selected_objects=[previous], selected_editable_objects=[previous]):
            bpy.ops.object.mode_set(mode='OBJECT')
    elif bpy.context.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    obj.hide_viewport = False
    obj.hide_set(False)
    if not obj.visible_get(view_layer=view_layer):
        obj.hide_set(hidden)
        obj.hide_viewport = hidden_viewport
        if previous is not None and previous_mode != 'OBJECT' and previous.visible_get(view_layer=view_layer):
            try:
                with bpy.context.temp_override(active_object=previous, object=previous,
                                               selected_objects=[previous], selected_editable_objects=[previous]):
                    bpy.ops.object.mode_set(mode=previous_mode)
            except RuntimeError:
                pass
        raise RigError("hidden", obj.name)
    view_layer.objects.active = obj
    try:
        with bpy.context.temp_override(active_object=obj, object=obj, selected_objects=[obj],
                                       selected_editable_objects=[obj]):
            bpy.ops.object.mode_set(mode='EDIT')
        yield obj.data.edit_bones
    finally:
        try:
            if obj.mode != 'OBJECT' or bpy.context.mode != 'OBJECT':
                with bpy.context.temp_override(active_object=obj, object=obj, edit_object=obj if obj.mode == 'EDIT' else None,
                                               selected_objects=[obj], selected_editable_objects=[obj]):
                    bpy.ops.object.mode_set(mode='OBJECT')
        except RuntimeError:
            pass
        obj.hide_set(hidden)
        obj.hide_viewport = hidden_viewport
        view_layer.objects.active = previous
        if previous is not None and previous_mode != 'OBJECT' and previous.visible_get(view_layer=view_layer):
            try:
                with bpy.context.temp_override(active_object=previous, object=previous,
                                               selected_objects=[previous], selected_editable_objects=[previous]):
                    bpy.ops.object.mode_set(mode=previous_mode)
            except RuntimeError:   # A mode the object can't re-enter now (it was removed meanwhile): stays out.
                pass


@contextlib.contextmanager
def _work_edit_bones(obj):
    """Edit Mode on an object of a work scene: the context names it alone (the person's active object and mode are
    another scene's), and the toggles push no undo step."""
    view_layer = bpy.context.view_layer
    view_layer.update()
    if obj.name not in view_layer.objects:
        raise RigError("not_in_view_layer")
    view_layer.objects.active = obj

    def mode_set(mode, editing):
        with bpy.context.temp_override(active_object=obj, object=obj, edit_object=obj if editing else None,
                                       selected_objects=[obj], selected_editable_objects=[obj]):
            bpy.ops.object.mode_set('EXEC_DEFAULT', False, mode=mode)
    mode_set('EDIT', False)
    try:
        yield obj.data.edit_bones
    finally:
        if obj.mode != 'OBJECT':
            mode_set('OBJECT', True)


def new_bone(edit, name, matrix, length):
    """A new edit bone at the armature-space ``matrix`` (head, axes, roll) with ``length``. The length comes first:
    a bone given a matrix while it has none loses its direction, and a length set after points it along +Z."""
    bone = edit.new(name)
    bone.head, bone.tail = (0.0, 0.0, 0.0), (0.0, max(length, 1e-4), 0.0)
    bone.matrix = matrix
    return bone


@contextlib.contextmanager
def nla_off(obj):
    """Evaluate ``obj``'s active action alone: NLA tracks off, then restored."""
    ad = obj.animation_data
    used = ad.use_nla if ad else None
    if ad:
        ad.use_nla = False
    try:
        yield
    finally:
        if ad:
            ad.use_nla = used


def scene_time(scene):
    """The scene's time as one number (the frame plus its subframe)."""
    return scene.frame_current + scene.frame_subframe


def set_time(scene, time):
    """Evaluate the scene at ``time`` (a whole or fractional frame, negative ones included): the frame its floor, the
    rest its subframe in [0, 1), as Blender takes them."""
    import math
    whole = math.floor(time)
    scene.frame_set(int(whole), subframe=float(time - whole))


def frames(action):
    start, end = action.frame_range
    return range(int(round(start)), int(round(end)) + 1)


def played_actions(obj):
    """The active action, then each NLA strip's action, once each."""
    ad = obj.animation_data
    if ad is None:
        return []
    out = [ad.action] if ad.action else []
    for track in ad.nla_tracks:
        out += [s.action for s in track.strips if s.action and s.action not in out]
    return out


def _from_library(action):
    """Whether ``action`` is linked from another file or is a library override: a slot made in it would be lost
    when the file is reopened (an override's slots are not overridable data)."""
    return action.library is not None or getattr(action, "override_library", None) is not None


def usable_slot(action):
    """The slot an armature object plays ``action`` with when none is assigned: an object slot, else an untyped one
    (a legacy Action's; Blender binds it to the object on assignment and keeps a linked one as it is), else None."""
    return (next((s for s in action.slots if s.target_id_type == 'OBJECT'), None)
            or next((s for s in action.slots if s.target_id_type == 'UNSPECIFIED'), None))


def check_sources(actions):
    """Refuse, before anything is made or assigned, a linked or overridden source action no armature slot can play:
    reading it would mean making a slot in library data (``source_no_slot``; W-10)."""
    for action in actions:
        if _from_library(action) and usable_slot(action) is None:
            raise RigError("source_no_slot", action.name)


def use_action(obj, action):
    """Make ``action`` the active one, with a slot for ``obj`` (``usable_slot``, else a new object slot). A new slot
    is made only in a local action: a library one with none is refused before the rig's action changes."""
    slot = usable_slot(action)
    if slot is None:
        check_sources([action])
    ad = obj.animation_data_create()
    ad.action = action
    if ad.action_slot is None:
        ad.action_slot = slot if slot else action.slots.new('OBJECT', obj.name)


def top_above(obj, bone_name):
    """The topmost bone above ``bone_name``, or None when it has no parent."""
    bone = obj.data.bones[bone_name]
    return bone.parent_recursive[-1].name if bone.parent_recursive else None
