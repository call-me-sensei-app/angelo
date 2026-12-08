# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Key Focus Distance and Bake: the one-click way on from a first bake's refusal (doc/angelo/camera_look.rst, "The
first bake"). Bake keys into an existing action only (coordinator ruling 2026-12-03); camera data without one is
refused with a card carrying this operator. Every refusal Bake can tell before sampling (``check_request``) is told
before the key, which then keys nothing. The key goes into an action and a camera slot made for that camera data
alone (``FirstKey``).

One click is one action (coordinator ruling 2026-12-03, B): the operator keys and bakes synchronously, one native
Undo step (Blender's own for an Undo operator; never a step pushed from here, review r31), so one Undo takes the key
and the bake back. A refusal of the bake after the key records in that step the edits that survived the key's
refresh (the key, unless a handler took it away), and its report names the kept key only while it is still there; one
Undo reverts those recorded edits. Scripts and the agent call the same operator inside their own step: standalone, a
late refusal raises with what survived; when the refusal escapes an approved script, the runner attempts recovery and
its receipt says what it restored (doc/angelo/camera_look.rst)."""

import bpy

from . import live_target
from .look_autofocus import AutofocusError, resolve_camera
from .look_autofocus_bake import (BAKE_FAILED, FIRST_BAKE, FOCUS_CURVE, KEY_FAILED, OBJECT_MODE, _BakeRange, bake,
                                  check_request)
from .ui_text import iface_, n_

KEY_AND_BAKE_TITLE = n_("Key Focus Distance and Bake")
KEY_AND_BAKE_WHY = n_("Keys the camera's Focus Distance at the current frame, then bakes its autofocus, as one undo "
                      "step")
KEY_KEPT = n_("{reason}. The Focus Distance key you asked for stays at frame {frame}: undo it if you do not want it")
HAS_ACTION = n_("{camera} already has an action: Bake keys into it without a first key")
NO_UNDO = n_("Key Focus Distance and Bake needs Undo to take its key and bake back (\"Global Undo\" on, \"Undo Steps\" "
             "above zero): nothing was keyed")
MOVED = n_("Something changed {camera}'s animation or the view layer as its first key was made: nothing was baked")


def playhead(scene):
    """The scene's playhead for a report: its frame, with any sub-frame shown to six decimal places."""
    if scene.frame_subframe == 0.0:
        return str(scene.frame_current)
    return f"{scene.frame_current + scene.frame_subframe:.6f}".rstrip("0").rstrip(".")


def _focus_keys(action, slot):
    """``(curve, key)`` for each of ``action``'s Focus Distance keys for ``slot``, on every layer and strip: a handler
    may add a layer as the key appears, and the key stays on its own layer, not the active one (review r41 MUST 2)."""
    from .look_autofocus_anim import _slot_curves
    return [(curve, point) for curve in _slot_curves(action, slot.handle)
            if curve.data_path == FOCUS_CURVE and curve.array_index == 0 for point in curve.keyframe_points]


def _key_times(action, slot):
    """The times of ``action``'s Focus Distance keys for ``slot`` on every layer and strip, as Blender stores them."""
    return [point.co.x for _curve, point in _focus_keys(action, slot)]


def _key_mark(point):
    """What "the key you asked for stays" promises, as the person can check it: a Focus Distance key at exactly the
    time Blender stored and with the value keyed (the distance in focus then), in the action and slot it went to, on
    any layer. Not which allocation holds it: a key with that time and value is the key asked for, whether a handler
    left it alone or re-made it identically (review r42/r43: provenance would rest on addresses Blender reuses, and
    would deny a key the person can see); a key moved or given another value, however little, is not."""
    return point.co.x, point.co.y


def _keyed_at(data, action, slot, time):
    """The stored time of the Focus Distance key Blender wrote at animation ``time`` in ``action``'s ``slot``,
    assigned to the camera data, or None."""
    animation = data.animation_data
    if animation is None or animation.action != action or animation.action_slot != slot:
        return None
    return next((x for x in _key_times(action, slot) if abs(x - time) < 1e-4), None)


def _insert_key(data, time):
    """Blender's own key of Focus Distance at animation ``time``: whether it says it wrote one (kept apart so a test
    can make keying fail)."""
    try:
        return bool(data.dof.keyframe_insert("focus_distance", frame=time))
    except Exception:   # A refusal raised by the keying itself: no key, taken back as any other failure.
        return False


class FirstKey:
    """The first Focus Distance key of camera data without an action, at the playhead's animation time (``Scene.
    frame_current_final``: its sub-frame and Time Remapping included, where playback reads it), in an action and a
    camera slot made for this camera data alone and assigned to it before keying (review r30 MUST 1: Blender's own
    keying would adopt a related data-block's action, such as the camera object's, and the slot its data last used,
    which another camera may share), named as Blender names a new data action and slot (``DATA_("%sAction")``; the
    slot after the one the data remembers, else the data). ``playhead`` is what reports give. A key Blender does not
    write raises, with everything the attempt made taken back."""

    def __init__(self, scene, camera):
        data = self.data = camera.data
        self.had_animation = data.animation_data is not None
        self.remembered = data.animation_data.last_slot_identifier if self.had_animation else ""
        self.playhead = playhead(scene)
        time = self.time = scene.frame_current_final
        self.data_uid = data.session_uid
        name = bpy.app.translations.pgettext_data("%sAction")
        self.action = bpy.data.actions.new(name=name % data.name if "%s" in name else data.name + "Action")
        try:
            self.slot = self.action.slots.new(id_type="CAMERA", name=self.remembered[2:] or data.name)
            animation = data.animation_data_create()
            animation.action = self.action
            animation.action_slot = self.slot
            # The key's time as Blender stored it: what "the key stays" is checked against, exactly (review r35).
            self.stored = _keyed_at(data, self.action, self.slot, time) if _insert_key(data, time) else None
            made = self.stored is not None
            # The key's mark, read where Blender stored it (the only Focus Distance key of a new action and slot).
            self.mark = next((_key_mark(point) for _curve, point in _focus_keys(self.action, self.slot)
                              if point.co.x == self.stored), None) if made else None
        except Exception:
            made = False
        if not made:
            self.take_back()
            raise AutofocusError(KEY_FAILED, code="FAILED", frame=self.playhead, camera=camera.name)
        # Its destination by identities that outlive any Python reference (review r34 MUST 1: an RNA comparison
        # can accept a new slot at a reused address): the data's and the action's session ids, the slot's handle.
        self.action_uid, self.slot_handle = self.action.session_uid, self.slot.handle

    def _live(self, camera):
        """``(action, slot)`` the key went to, as ``camera`` holds them now (the same data, action and slot, by
        identity), or None when anything of that changed or is gone."""
        try:
            animation = camera.data.animation_data
            action = animation.action if animation is not None else None
            if camera.data.session_uid != self.data_uid or action is None or action.session_uid != self.action_uid \
                    or animation.action_slot_handle != self.slot_handle:
                return None
            slot = next((slot for slot in action.slots if slot.handle == self.slot_handle), None)
            return (action, slot) if slot is not None else None
        except (ReferenceError, AttributeError):
            return None

    def bound(self, camera):
        """Whether ``camera`` still holds the destination the key went to: the bake writes to and checks only that."""
        return self._live(camera) is not None

    def held(self, camera):
        """Whether the key asked for is still there: its destination bound and, on any layer of it, a Focus Distance
        key with the key's mark (``_key_mark``: the exact stored time and the value keyed). What a refusal after keying
        may say stays; a key moved or given another value, however little, is not it."""
        live = self._live(camera)
        try:
            return live is not None and self.mark is not None \
                and any(_key_mark(point) == self.mark for _curve, point in _focus_keys(*live))
        except (ReferenceError, AttributeError):
            return False

    def take_back(self):
        """The camera data's animation as it was: the action made for the key unassigned and removed, the slot its
        animation data last remembered put back, animation data made for the key cleared."""
        animation = self.data.animation_data
        if animation is not None and animation.action == self.action:
            animation.action = None
        if self.action is not None:
            bpy.data.actions.remove(self.action)
        self.action = None
        if not self.had_animation:
            if self.data.animation_data is not None:
                self.data.animation_data_clear()
        elif self.data.animation_data is not None:
            self.data.animation_data.last_slot_identifier = self.remembered


def _current(context, scene, view_layer):
    """Whether the context still shows the bound ``scene`` and ``view_layer``, by identities never reused (the scene's
    session id, the layer's lifetime marker; never an address a new layer may take: review r35)."""
    try:
        return context.scene.session_uid == scene.session_uid and \
            context.view_layer.angelo_lifetime == view_layer.angelo_lifetime
    except (ReferenceError, AttributeError):
        return False


def _first_bake(context, operator):
    """The camera of a sound first-bake request, or the refusal: Object Mode, a camera, every refusal Bake tells before
    sampling, and camera data without an action (with one, Bake keys into it directly)."""
    scene = context.scene
    if context.mode != "OBJECT":
        raise AutofocusError(OBJECT_MODE)
    camera = resolve_camera(scene, operator.camera, operator.camera_session_uid)
    try:
        check_request(scene, context.view_layer, camera, *operator._range(scene))
    except AutofocusError as error:
        if error.template != FIRST_BAKE:
            raise
        return camera
    raise AutofocusError(HAS_ACTION, camera=camera.name)


class ANGELO_OT_camera_autofocus_key_and_bake(_BakeRange, bpy.types.Operator):
    """Keys Focus Distance at the playhead, then runs Bake as usual (the camera then has an action, so this is an
    ordinary bake), as one Undo step. A refusal Bake tells before sampling keys nothing; a refusal of the bake after
    the key keeps in that step what survived the key's refresh, and says whether the key the person asked for stays."""
    bl_idname = "angelo.camera_autofocus_key_and_bake"
    bl_label = KEY_AND_BAKE_TITLE
    bl_description = KEY_AND_BAKE_WHY
    bl_options = {"REGISTER", "UNDO"}
    # The card's button: an interface click, whose one Undo step must be recordable before anything is keyed.
    from_card: bpy.props.BoolProperty(options={"SKIP_SAVE", "HIDDEN"})

    def execute(self, context):
        # The scene, view layer and range the request is checked against, keyed in, refreshed and sampled in: bound
        # once (review r34 MUST 2: a handler switching the window's view layer as the key appears).
        scene, view_layer = context.scene, context.view_layer
        scene_live, layer_live = live_target.scene_ref(scene), live_target.view_layer_ref(view_layer)
        start, end = self._range(scene)
        edit = context.preferences.edit
        try:
            camera = _first_bake(context, self)
            if self.from_card and (not edit.use_global_undo or edit.undo_steps < 1):   # Review r33 MUST 2.
                raise AutofocusError(NO_UNDO)
            name = camera.name   # Read now: a handler below may retire it.
            key = FirstKey(scene, camera)
        except AutofocusError as error:
            self.report({"ERROR"}, error.display())
            return {"CANCELLED"}
        try:
            # The key evaluated as the person's own key is (review r32 MUST 4): what reacts to it (a depsgraph handler
            # moving a focus target, say) does so before the bake samples, as before a Bake pressed after it. What
            # reacts must leave the destination and the view layer as they were (review r33/r34): else nothing bakes.
            view_layer.update()   # A handler removing its layer or scene meanwhile: the doc's stated limits.
            scene, view_layer = scene_live(), layer_live()   # Re-resolved by identity, never by address.
            if scene is None or view_layer is None or not _current(context, scene, view_layer) \
                    or not key.bound(camera):
                self._kept(AutofocusError(MOVED, camera=name).display(), key, camera)
                return {"FINISHED"}
            count = bake(scene, view_layer, camera, start, end)
        except AutofocusError as error:   # The key stays, as asked, in this operator's step.
            self._kept(error.display(), key, camera)
            return {"FINISHED"}
        except Exception as error:   # Rolled back by bake(); the key stays, as asked.
            self._kept(AutofocusError(BAKE_FAILED, reason=type(error).__name__, camera=name).display(), key, camera)
            return {"FINISHED"}
        self.report({"INFO"}, iface_("Baked the focus of frames {start} to {end} on {camera}", start=start,
                                     end=start + count - 1, camera=name))
        return {"FINISHED"}

    def _kept(self, reason, key, camera):
        """A refusal after the key: what changed stays in this step; the message says the key stays only when it is
        still there (``FirstKey.held``: a handler may have taken its action or slot away)."""
        self.report({"ERROR"}, iface_(KEY_KEPT, reason=reason.rstrip("."), frame=key.playhead) if key.held(camera)
                    else reason)


CLASSES = (ANGELO_OT_camera_autofocus_key_and_bake,)
