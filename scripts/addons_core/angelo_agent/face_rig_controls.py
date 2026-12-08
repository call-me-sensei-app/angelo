# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The face control board in Blender (doc/angelo/face_expressions.rst, "Controls"): ``angelo.face_controls``.

An armature beside the face, turned and sized with it (its units are the face's eye spacing), holds the board's
controls (``face_rig_board``) as bones an animator moves in Pose Mode within limits. Every ARKit key on the face and on
its eyeball, teeth and tongue meshes gets a driver: the board's terms plus the shape's capture value, a property of
the same name on the armature object that a recorded take keys (``angelo.face_capture`` sees the Key's
``angelo_face_controls`` and keys those properties instead of the keys, so hand animation adds to the take). The
expressions are Blender simple expressions, evaluated without Python, so a file from anyone runs them.

Ownership: the board is the one the face's Key points at (``angelo_face_controls``, a pointer a rename never breaks;
by its name only when no Key points at one), tagged ``angelo_face_board``. Added again, it is kept where the person
put it, its own control bones are rebuilt in place and any bone the person added stays, so its Action, hand animation
on the controls and every driver pointing at it survive. A key's driver is replaced only when it is this face's
board's (a variable reads that board, or the driver is the board's own whose board was deleted); a key the person or
another rig drives, a copy of the board included, keeps its driver, and the report and the record say how many.
"""

import bpy
import numpy as np
from mathutils import Matrix, Vector

from . import face_rig_blender as fb, face_rig_board as board, face_rig_frame, face_rig_spec as spec
from . import launch_view, scene_homes
from .display_text import Text, error_message
from .ui_text import iface_, n_, plural_

RANGE = 0.15          # Eye spacings: how far a control moves from its rest to full strength.
BONE = 0.05           # Eye spacings: a control bone's length.
SIDE = 2.6            # Eye spacings: the board sits this far to the character's right of the face's middle.
LINK = fb.LINK   # On each driven Key: its board.
BOARD = "angelo_face_board"   # On the board's armature object: Angelo's, to rebuild and to drive from.
SHAPES_COLLECTION = "Face Control Shapes"   # i18n: datablock name (scene data), never shown as chrome


def _shape(name, points):
    """A wire mesh for a custom bone shape (made once, kept out of the scene's view)."""
    found = bpy.data.objects.get(name)
    if found is not None and found.type == "MESH":
        return found
    me = bpy.data.meshes.new(name)
    me.from_pydata(points, [(i, (i + 1) % len(points)) for i in range(len(points))], [])
    obj = bpy.data.objects.new(name, me)
    collection = bpy.data.collections.get(SHAPES_COLLECTION) or bpy.data.collections.new(SHAPES_COLLECTION)
    if obj.name not in collection.objects:
        collection.objects.link(obj)
    return obj


def _shapes():
    circle = [(np.cos(a) * 0.35, 0.0, np.sin(a) * 0.35) for a in np.linspace(0, 2 * np.pi, 16, endpoint=False)]
    square = [(-1.0, 0.0, -1.0), (1.0, 0.0, -1.0), (1.0, 0.0, 1.0), (-1.0, 0.0, 1.0)]
    line = [(0.0, 0.0, -1.0), (0.08, 0.0, -1.0), (0.08, 0.0, 1.0), (0.0, 0.0, 1.0)]
    knob = _shape("FaceShape Knob", circle)   # i18n: datablock names (scene data)
    pad = _shape("FaceShape Pad", square)   # i18n: datablock name
    slider = _shape("FaceShape Slider", line)   # i18n: datablock name
    return knob, pad, slider


def faces_with_keys(context):
    head = fb.face_of(context)
    chosen = [o for o in context.selected_objects if o.type == "MESH"]
    if head is not None and head not in chosen:
        chosen.insert(0, head)
    return head, [o for o in chosen if o.data.shape_keys is not None and (o is head or fb.within(o, head)) and
                  any(spec.canonical(k.name) for k in o.data.shape_keys.key_blocks)]


def build(context, head, faces, landmarks):
    frame = face_rig_frame.Frame.from_landmarks(landmarks)
    # Board space: x the face's x, z its up, y backwards (Blender's front view looks along +Y); unit = eye spacing.
    axes = np.column_stack([frame.axes[0], -frame.axes[2], frame.axes[1]]) * frame.scale
    origin = frame.origin - SIDE * frame.scale * frame.axes[0]
    local = Matrix([[*axes[0], origin[0]], [*axes[1], origin[1]], [*axes[2], origin[2]], [0, 0, 0, 1]])
    name = head.name + " Face Controls"   # i18n: datablock name (scene data)
    arm = _board(head, faces)
    if arm is not None:   # Added again: where the person put it, its own bones rebuilt in place, theirs kept.
        if arm.data.users > 1:
            arm.data = arm.data.copy()
        data = arm.data
    else:
        data = bpy.data.armatures.new(name)
        arm = bpy.data.objects.new(name, data)
        arm[BOARD] = True
        # Beside the head in a collection only this scene holds, that can take a new object, else the scene's own:
        # never one another scene shares (scene_homes; W-20 r2 MUST-1).
        shown = scene_homes.included(context.view_layer)   # Made active there next (W-20 review r3 MUST-4).
        scene_homes.home(context.scene, head.users_collection, usable=lambda c: c.as_pointer() in shown) \
            .objects.link(arm)
        arm.matrix_world = head.matrix_world @ local
    # The capture values first, before anything evaluates the armature: a driver evaluated while the armature's
    # evaluated copy lacked them could not resolve its path, was marked invalid and stayed at 0 (background suite).
    for shape in spec.SHAPES:
        if shape not in arm:   # A rebuilt board keeps its capture values (a take keys them).
            arm[shape] = 0.0
        arm.id_properties_ui(shape).update(min=0.0, max=1.0, soft_min=0.0, soft_max=1.0)
    arm.update_tag()
    arm.show_in_front = True
    data.display_type = "WIRE"
    knob, pad, slider = _shapes()
    previous = context.view_layer.objects.active
    context.view_layer.objects.active = arm
    # Its own override: a caller's (the card's) names the face as active, and mode_set reads the context's object.
    override = {"active_object": arm, "object": arm, "selected_objects": [arm], "selected_editable_objects": [arm]}
    with context.temp_override(**override):
        bpy.ops.object.mode_set(mode="EDIT")
    for control, kind, (x, y) in board.CONTROLS:
        for bone_name in (control, "Frame." + control):
            bone = data.edit_bones.get(bone_name) or data.edit_bones.new(bone_name)   # Its pose channel kept.
            bone.parent = None
            bone.head = (x, 0.0, y)
            bone.tail = (x, 0.0, y + BONE)
            bone.roll = 0.0
            bone.use_deform = False
    with context.temp_override(**override):
        bpy.ops.object.mode_set(mode="POSE")
    for control, kind, _ in board.CONTROLS:
        pose = arm.pose.bones[control]
        pose.custom_shape = knob
        pose.custom_shape_scale_xyz = (RANGE / BONE * 0.5,) * 3
        pose.lock_location = (kind == board.SLIDER, False, True)
        pose.lock_rotation = (True, True, True)
        pose.lock_rotation_w = True
        pose.lock_scale = (True, True, True)
        for old in list(pose.constraints):   # A rebuilt board's pose keeps its channels' constraints by name.
            pose.constraints.remove(old)
        limit = pose.constraints.new("LIMIT_LOCATION")
        limit.owner_space = "LOCAL"
        limit.use_transform_limit = True
        for axis, span in (("x", 0.0 if kind == board.SLIDER else RANGE), ("y", RANGE), ("z", 0.0)):
            setattr(limit, "use_min_" + axis, True)
            setattr(limit, "use_max_" + axis, True)
            setattr(limit, "min_" + axis, -span)
            setattr(limit, "max_" + axis, span)
        frame_bone = arm.pose.bones["Frame." + control]
        frame_bone.custom_shape = pad if kind == board.PAD else slider
        frame_bone.custom_shape_scale_xyz = (RANGE / BONE,) * 3
        frame_bone.custom_shape_translation = (0.0, 0.0, 0.0)
        data.bones["Frame." + control].hide_select = True
    with context.temp_override(**override):
        bpy.ops.object.mode_set(mode="OBJECT")
    context.view_layer.objects.active = previous
    context.view_layer.update()   # The armature evaluated with its bones and capture values before any driver.
    # The Keys it drives: those it drove before and still drives, and this call's (v9 break-it review, S2: re-adding
    # with the head alone never drops the eyes; asked of the Key, so an Alt+D instance shares it).
    keys = [k for k in (fb.driven(arm) or ()) if k.get(LINK) == arm]
    keys += [face.data.shape_keys for face in faces if face.data.shape_keys is not None]
    arm[fb.SERVES] = {str(i): key for i, key in enumerate(dict.fromkeys(keys))}
    arm[fb.HEAD_KEY] = head.data.shape_keys
    driven = kept = 0
    for obj in faces:
        key = obj.data.shape_keys
        key[LINK] = arm
        for block in key.key_blocks:
            shape = spec.canonical(block.name)
            if shape is None:
                continue
            path = 'key_blocks["%s"].value' % bpy.utils.escape_identifier(block.name)   # i18n: an RNA data path
            existing = key.animation_data.drivers.find(path) if key.animation_data is not None else None
            if existing is not None and not _ours(existing, arm, obj):
                kept += 1   # Driven by the person's own rig (face bones, another tool): theirs.
                continue
            key.driver_remove(path)
            curve = key.driver_add(path)
            driver = curve.driver
            driver.type = "SCRIPTED"
            terms = board.TERMS[shape]
            cap = driver.variables.new()
            cap.name, cap.type = "cap", "SINGLE_PROP"
            cap.targets[0].id_type = "OBJECT"
            cap.targets[0].id = arm
            cap.targets[0].data_path = '["%s"]' % shape
            for k, (control, axis, _sign) in enumerate(terms):
                var = driver.variables.new()
                var.name, var.type = "v%d" % k, "TRANSFORMS"
                var.targets[0].id = arm
                var.targets[0].bone_target = control
                var.targets[0].transform_type = "LOC_X" if axis == "x" else "LOC_Y"
                var.targets[0].transform_space = "TRANSFORM_SPACE"   # With the limits applied.
            driver.expression = board.expression(terms, 1.0 / RANGE)
            driven += 1
    return arm, driven, kept


def _board(head, faces=()):
    """The board already made for ``head``: the one its (or a part's) Key points at when that board was made for it
    (``fb.serves``: a head copied alone still points at the original's board, and gets its own; v7 break-it review,
    S3), else one named for it that no other face's Key points at (N7); or None."""
    def board_(obj):
        return obj if isinstance(obj, bpy.types.Object) and obj.type == "ARMATURE" and obj.get(BOARD) else None
    for obj in (head, *faces):
        key = obj.data.shape_keys
        found = board_(key.get(LINK)) if key is not None else None
        if found is not None and fb.serves(found, head):
            return found
    named = board_(bpy.data.objects.get(head.name + " Face Controls"))
    if named is None or not fb.serves(named, head):
        return None
    mine = {o.data.as_pointer() for o in (head, *faces)}
    for key in bpy.data.shape_keys:
        if key.get(LINK) == named and key.user is not None and key.user.as_pointer() not in mine:
            return None   # Another face's board, found only by its old name.
    return named


def _ours(curve, arm, obj):
    """Whether a key's driver is this face's board's to replace (v7 break-it review, N8, S3): every variable reads
    ``arm``; or it is a board's own driver (its ``cap`` variable) whose targets are all gone (a deleted board) or are
    boards made for another face (a head copied alone). A driver with any variable reading anything else (the
    person's corrective on their jaw bone, a copy of the board) is the person's."""
    variables = list(curve.driver.variables)
    ids = [target.id for var in variables for target in var.targets]
    if ids and all(i == arm for i in ids if i is not None) and any(i is not None for i in ids):
        return True
    if not any(v.name == "cap" for v in variables):
        return False
    return all(i is None or (isinstance(i, bpy.types.Object) and i.get(BOARD) and not fb.serves(i, obj)) for i in ids)


class ANGELO_OT_face_controls(bpy.types.Operator):
    bl_idname = "angelo.face_controls"
    bl_label = n_("Add Face Controls")
    bl_description = n_("A board of controls beside the face that drive its expression keys; a recorded take adds "
                        "to them")
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT"

    def execute(self, context):
        head, faces = faces_with_keys(context)
        if head is None or head not in faces:
            self.report({"ERROR"}, iface_("Make the face's expressions first"))
            return {"CANCELLED"}
        try:   # Linked faces, keys or board are refused before anything is made (v5 break-it review, S4).
            old = _board(head, faces)
            fb.check_writable(list(faces) + ([old] if old is not None else []))
            # The board drives the faces' keys: a face, another object sharing a face's mesh and Key (Alt+D), or a
            # board another scene also shows would change there too; a board must be in this action's view layer,
            # where it is made active (W-20 review r1 MUST-4, r2 MUST-4).
            meshes = {face.data.as_pointer() for face in faces}
            fb.check_own(context.scene, [*(o for o in bpy.data.objects if o.data is not None
                                           and o.data.as_pointer() in meshes), old])
            if old is not None and not any(o == old for o in context.view_layer.objects):
                raise fb.FaceError(Text(launch_view.NOT_IN_LAYER, name=old.name, layer=context.view_layer.name))
        except fb.FaceError as error:
            self.report({"ERROR"}, error_message(error))
            return {"CANCELLED"}
        try:
            landmarks = spec.validate(fb.read_markers(head, context.scene))
        except ValueError as error:
            self.report({"ERROR"}, iface_("The face's markers are needed: {reason}", reason=error_message(error)))
            return {"CANCELLED"}
        arm, driven, kept = build(context, head, faces, landmarks)
        text = iface_("Face controls drive {keys} on {objects}", keys=plural_(driven, "{count} key", "{count} keys"),
                      objects=plural_(len(faces), "{count} object", "{count} objects"))
        if kept:
            text = iface_("{driven}; {keys} kept their own drivers", driven=text,
                          keys=plural_(kept, "{count} key", "{count} keys"))
        for obj in faces:
            obj.data.shape_keys["angelo_face_kept_drivers"] = kept
        self.report({"INFO"}, text)
        return {"FINISHED"}


@bpy.app.handlers.persistent
def _prune_boards(*_args):
    """Before a save: every board's lists without the Keys of deleted faces (``fb.prune``)."""
    for obj in bpy.data.objects:
        if obj.type == "ARMATURE" and obj.get(BOARD) and obj.library is None:
            fb.prune(obj)


CLASSES = (ANGELO_OT_face_controls,)


def register():
    if _prune_boards not in bpy.app.handlers.save_pre:
        bpy.app.handlers.save_pre.append(_prune_boards)


def unregister():
    if _prune_boards in bpy.app.handlers.save_pre:
        bpy.app.handlers.save_pre.remove(_prune_boards)
