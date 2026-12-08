# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Bake Autofocus: the focus of every frame in a range as Focus Distance keyframes (doc/angelo/camera_look.rst, "Bake
Autofocus").

``angelo.camera_autofocus_bake`` samples the frames in order in a temporary graph of the view layer, natively
(``Scene.angelo_autofocus_sample``): for each sample the scene's frame, sub-frame and marker camera are set to the
sample's, as a render sets them, and put back before the sampler returns, so the playhead, the scene camera and every
original value (unkeyed edits included) end as they were; nothing is written back to original data (an image's first
read initializes what Blender's always does: doc, stated limits). It eases the focus between subjects by the camera's
rack time with the native rule (``Camera.angelo_autofocus_rack``), and keys the focus distance at exactly each frame's
animation time, staged natively outside the file under a handle (``Camera.angelo_autofocus_stage``: a copy of the
camera's Focus Distance curve in its assigned slot (camera data without an action is refused: Key Focus Distance and
Bake keys it first); keys in time order, one pass, never merged with another key, ``look_autofocus_keys``; no tag),
which no script can reach as data and which is freed natively on any refusal (``Camera.angelo_autofocus_discard``). It
checks that each key plays its distance there (``Camera.angelo_autofocus_evaluate``), then samples the camera again
with the keys in place under the action playback will use (the sampler's ``staged``: swapped natively into the
camera's own Focus Distance curve, made for the check if missing; no tag, all put back): every frame must play its key
with the following off, so anything else that sets the focus fails the bake. Only then are the keys published, last,
in one native step after the following is turned off (``Camera.angelo_autofocus_publish``): swapped into the camera's
own curve (made there when its slot has none).

Before anything changes it refuses what it could not reproduce or keep in charge: keys that could not be written or
would not play (the same conservative text rule as Off, ``look_autofocus_anim``), frame-change callbacks that playback
runs and the sampler does not, or that say playback would differ now (``render_extensions.frame_change_refusals``),
and, at the native entry, simulations, stage scenes and a render or job that could change a scene meanwhile. A refusal
or failure at any step, publication included, changes nothing anywhere beyond the doc's stated limits (an image's
first read, a relations rebuild's RNA checks, the operator call's refresh) and tags no graph before publication. It
works in Object Mode, where its step can be undone (with Global Undo on); a script
asks for that step as for any operator, ``bpy.ops.angelo.camera_autofocus_bake("EXEC_DEFAULT", True)``. The guarantee
covers the operator's own work (``execute``): calling it through ``bpy.ops`` first refreshes the active graph, as
every Blender operator call does.
"""

import bpy

from . import look_autofocus_keys as keys
from .look_autofocus import NOT_EDITABLE, AutofocusError, mode_of, resolve_camera
from .look_autofocus_anim import AUTOFOCUS, FOCUS_DISTANCE, naming
from .ui_text import iface_, n_

BAKE_TITLE = n_("Bake Autofocus")
BAKE_WHY = n_("Writes the focus of every frame in the range as focus distance keyframes, then stops following")
FOCUS_CURVE = "dof.focus_distance"   # The RNA path Bake keys, on the camera data.

NOTHING_TO_BAKE = n_("Nothing to bake: autofocus and the focus object are off")
BAD_RANGE = n_("The bake's last frame comes before its first")
SHARED_DATA = n_("{camera} shares its camera data with other objects: make it single-user before baking its focus")
DRIVEN = n_("A driver sets {camera}'s focus: remove it before baking")
LOCKED = n_("{camera}'s Focus Distance curve is locked")
ANIMATED_FOLLOW = n_("{camera}'s autofocus is animated: remove that animation before baking")
NLA = n_("{camera}'s camera data has NLA tracks: bake into its action without them")
FOCUS_ELSEWHERE = n_("{camera}'s object animates its Focus Distance: remove that animation before baking")
KEY_FAILED = n_("A key could not be written at frame {frame}: {camera} is as it was")
SHARED_ACTION = n_("{camera}'s animation slot is shared with other data: give it its own before baking")
MUTED = n_("{camera}'s Focus Distance curve is muted")
MANY_CURVES = n_("{camera}'s Focus Distance has more than one curve, or one with an array index: keep a single curve "
                 "before baking")
NO_SLOT = n_("{camera}'s camera data has an action but no slot assigned: assign one, or remove the action, "
             "before baking")
LAYERED = n_("Bake keys into {camera}'s camera data action only when it has a single animation layer that plays "
             "(not muted, influence above 0) with a single strip: change its layers first")
SAMPLED = n_("{camera}'s Focus Distance curve is baked to samples: convert it to keyframes before baking")
HANDLERS = n_("Playback runs frame-change handlers that Bake cannot run ({handlers}): turn off their add-on or "
              "script while baking")
# The native admission's refusals (``Scene.angelo_autofocus_admission``), by its code.
ADMISSION = {
    "NOT_IN_LAYER": n_("{camera} is not in this view layer's scene: show it before baking its focus"),
    "SIMULATION": n_("Bake does not sample {objects} (simulations and particles, baked or not, rigid bodies, "
                     "simulation and bake nodes): live autofocus still focuses them in every render"),
    "STAGE": n_("Bake does not sample a scene that evaluates an agent's stage scene"),
    "BUSY": n_("A render or another job is running: bake once it ends"),
    "IMAGE": n_("Bake cannot sample while {objects} have unsaved pixels or packed files that do not match the image: "
                "save or repack them first"),
}
PLAYS_ELSEWHERE = n_("Something besides {camera}'s keys sets its focus at frame {frame} (a driver or animation on "
                     "another data-block): {camera}'s keys and focus settings are as they were")
TOO_CLOSE = n_("Time Remapping puts frames {frame} and {next} at or within 0.01 frames of each other, too close for "
                "separate keys: bake with less remapping")
KEY_AT_EDGE = n_("{camera} has a Focus Distance key at or within 0.01 frames of the bake's key at frame {frame}, "
                 "which Angelo would merge with it: move that key or bake a range that keeps clear of it")
BAKE_FAILED = n_("Bake could not finish ({reason}): {camera}'s keys and focus settings are as they were")
OBJECT_MODE = n_("Bake works in Object Mode, where it can be undone: switch to Object Mode first")
NATIVE_REFUSAL = n_("Bake could not sample {camera}: {reason}")
FIRST_BAKE = n_("{camera} has no action yet: Bake keys into an existing one. Key Focus Distance and Bake keys it at "
                "this frame first, then bakes, as one undo step")



def _plays_as_keyed(action):
    """Whether ``action`` has one place for Bake's keys that plays them as keyed: no layer yet (Bake makes one), or a
    single layer that evaluates (not muted, influence above 0) with at most one strip. With several layers (Animation
    Layers, ``anim_layers``) which curve plays and which one Bake would key could differ; a muted or zero-influence
    layer would take keys that never show. The native check (``camera_autofocus_stage.cc``, ``plays_as_keyed``)
    also refuses a strip that does not cover every frame or is offset in time, which Python cannot read."""
    layers = action.layers
    if len(layers) == 0:
        return True
    layer = layers[0]
    # "not <= 0" as the native check and evaluate_action read it, so a non-finite influence is judged alike.
    return len(layers) == 1 and len(layer.strips) <= 1 and not layer.mute and not layer.influence <= 0.0


def _has_nla(data):
    animation = data.animation_data
    return animation is not None and len(animation.nla_tracks) > 0


def preflight(camera):
    """Refuses a bake whose keys could not be written or would not be in charge, before anything changes. Reads the
    original data only, by text (``look_autofocus_anim``): nothing is resolved, so no add-on getter runs."""
    data = camera.data
    if mode_of(camera) == "OFF":
        raise AutofocusError(NOTHING_TO_BAKE)
    animation = data.animation_data
    action = animation.action if animation is not None else None
    if (not data.is_editable or data.override_library is not None
            or (action is not None and (not action.is_editable or action.override_library is not None))
            or (animation is not None and animation.is_property_readonly("action"))):
        raise AutofocusError(NOT_EDITABLE, camera=camera.name)
    slot = animation.action_slot if action is not None else None
    if action is not None and slot is None:
        # Rebinding such an action on a failure would let Blender pick and retype one of its slots.
        raise AutofocusError(NO_SLOT, camera=camera.name)
    if action is not None and not _plays_as_keyed(action):   # One destination that plays (native too).
        raise AutofocusError(LAYERED, camera=camera.name)
    if slot is not None and (any(user != data for user in slot.users()) or _parked_elsewhere(action, slot)):
        raise AutofocusError(SHARED_ACTION, camera=camera.name)
    if data.users - int(data.use_fake_user) > 1:
        raise AutofocusError(SHARED_DATA, camera=camera.name)
    if next(naming(camera, AUTOFOCUS), None) is not None:   # It would turn following back on over the keys.
        raise AutofocusError(ANIMATED_FOLLOW, camera=camera.name)
    focus = list(naming(camera, FOCUS_DISTANCE))   # Any spelling, index or state, on the data or the object.
    if any(place == "driver" for _owner, place, _curve in focus):
        raise AutofocusError(DRIVEN, camera=camera.name)
    if any(owner != data for owner, _place, _curve in focus):
        raise AutofocusError(FOCUS_ELSEWHERE, camera=camera.name)
    if _has_nla(data) or any(place != "action" for _owner, place, _curve in focus):
        raise AutofocusError(NLA, camera=camera.name)
    if len(focus) > 1 or any(curve.data_path != FOCUS_CURVE or curve.array_index != 0 for _o, _p, curve in focus):
        raise AutofocusError(MANY_CURVES, camera=camera.name)
    curve = focus[0][2] if focus else None
    if curve is not None and (curve.lock or (curve.group is not None and curve.group.lock)):
        raise AutofocusError(LOCKED, camera=camera.name)
    if curve is not None and (curve.mute or (curve.group is not None and curve.group.mute)):
        raise AutofocusError(MUTED, camera=camera.name)
    if curve is not None and len(curve.sampled_points) > 0:
        raise AutofocusError(SAMPLED, camera=camera.name)


def check_request(scene, view_layer, camera, frame_start, frame_end):
    """Every refusal a bake can tell before it samples, reading original data (the native admission builds a graph:
    the doc's stated limits), the first bake's last: what the Bake card, Bake and Key Focus Distance and Bake share,
    so a request Bake would refuse anyway is never offered a key nor keyed."""
    preflight(camera)
    if frame_end < frame_start:
        raise AutofocusError(BAD_RANGE)
    _handlers(scene)
    _admit(scene, view_layer, camera)
    animation = camera.data.animation_data
    if animation is None or animation.action is None:   # Coordinator ruling 2026-12-03: Bake keys into an existing
        raise AutofocusError(FIRST_BAKE, camera=camera.name)   # action only (doc, "The first bake").


def _animation_holders():
    """Every data-block of the file with animation data, embedded node trees included."""
    for name in dir(bpy.data):
        collection = getattr(bpy.data, name, None)
        if not isinstance(collection, bpy.types.bpy_prop_collection) or name == "all_ids":
            continue
        for owner in collection:
            for holder in (owner, getattr(owner, "node_tree", None)):
                animation = getattr(holder, "animation_data", None) if holder is not None else None
                if animation is not None:
                    yield holder, animation


def _parked_elsewhere(action, slot):
    """Whether NLA Tweak Mode parked an assignment of ``action``'s ``slot`` anywhere (it comes back when Tweak Mode
    ends, and the slot's user list leaves it out)."""
    return any(animation.action_tweak_storage == action and animation.action_slot_handle_tweak_storage == slot.handle
               for _holder, animation in _animation_holders())


def _handlers(scene):
    """Frame-change callbacks playback runs that the sampler cannot reproduce, or that say playback would differ now."""
    from .render_extensions import frame_change_refusals
    labels, reason = frame_change_refusals(scene)
    if labels:
        raise AutofocusError(HANDLERS, handlers=", ".join(labels[:4]) + (" ..." if len(labels) > 4 else ""))
    if reason is not None:
        message, fields = reason
        raise AutofocusError(message, **fields)


def _admit(scene, view_layer, camera):
    """The native admission (the sampler enforces it again itself): refuses by code, naming the objects."""
    try:
        code, names = scene.angelo_autofocus_admission(view_layer, camera)
    except RuntimeError as error:   # A native refusal (a stage scene): said as a refusal, its reason kept.
        raise AutofocusError(NATIVE_REFUSAL, camera=camera.name, reason=str(error).strip()) from None
    if code == "OK":
        return
    listed = [name for name in names.split("\n") if name]
    objects = ", ".join(listed[:8]) + (" ..." if len(listed) > 8 else "")
    raise AutofocusError(ADMISSION.get(code, ADMISSION["NOT_IN_LAYER"]), camera=camera.name, objects=objects)


def _sample(scene, view_layer, camera, frames, staged=0):
    """``(distances, following, rack_times, times)`` of ``frames`` from the native sampler, nothing published, with
    the camera's staged keys bound natively when ``staged`` names them (their handle); its refusal, if any, is
    reported as it gave it."""
    extra = {"staged": staged} if staged else {}
    try:
        distances, following, rack_times, times = scene.angelo_autofocus_sample(view_layer, camera, frames, **extra)
    except RuntimeError as error:
        raise AutofocusError(NATIVE_REFUSAL, camera=camera.name, reason=str(error).strip()) from None
    if len(distances) != len(frames):
        raise AutofocusError(NATIVE_REFUSAL, camera=camera.name, reason="no samples")
    return list(distances), list(following), list(rack_times), list(times)


class _Destination:
    """Where a bake writes. The keys are staged natively outside the file under a handle (``Camera.
    angelo_autofocus_stage``: a copy of the camera's Focus Distance curve in its assigned slot), made, keyed and
    freed without a tag and never given to Python as data, so a bake refused at any step before publication changes
    nothing on the file or any graph beyond the doc's stated limits. The camera is checked with those keys in place
    under the action playback will use (the sampler's ``staged``). Only then are they published, in one native
    step: swapped into the camera's own curve (its action stays the one assigned: identity, users and every
    reference kept; the curve made there when the slot has none); the following is turned off first. ``publish``
    puts back everything it changed if it fails; ``discard`` frees the staged keys unless they were published."""

    def __init__(self, data):
        self.data = data
        animation = data.animation_data
        self.action = animation.action if animation is not None else None
        self.slot = animation.action_slot if animation is not None else None
        self.handle = 0
        self.published = False

    def kept(self):
        """The camera's Focus Distance keys now (preflight left at most one such curve, in its own slot)."""
        if self.action is None:
            return []
        from bpy_extras import anim_utils
        bag = anim_utils.action_get_channelbag_for_slot(self.action, self.slot)
        curve = bag.fcurves.find(FOCUS_CURVE) if bag is not None else None
        return keys.snapshot(curve) if curve is not None else []

    def open(self, times, values):
        """Stages the keys; the time of the first key that could not be written as asked (None when all were)."""
        self.handle, failed, failed_time = _stage(self.data, times, values)
        return failed_time if failed else None

    def plays(self, times):
        """What the staged curve plays at each time (its own evaluation, modifiers included)."""
        return list(self.data.angelo_autofocus_evaluate(self.handle, times))

    def discard(self):
        """The staged keys freed natively, no tag (published ones belong to the camera now)."""
        if self.handle and not self.published:
            self.data.angelo_autofocus_discard(self.handle)
        self.handle = 0

    def publish(self):
        """The verified keys given to the camera and its following turned off; on a failure the focus settings are put
        back. The keys go last, in one native step that either completes or changes nothing (``_publish_keys``): into
        the camera's own Focus Distance curve (made there, with any layer, strip and channelbag it needs, when its slot
        has none). Nothing that can fail comes after it. It tags the camera's action as any key edit does (doc: stated
        limits)."""
        dof = self.data.dof
        following = (dof.use_autofocus, dof.focus_object)
        try:
            dof.use_autofocus = False
            dof.focus_object = None
            if not _publish_keys(self.data, self.handle):   # Last: completes, or changes nothing.
                raise RuntimeError("publication refused")
            self.published = True
        except BaseException:
            dof.use_autofocus, dof.focus_object = following
            raise


def _stage(data, times, values):
    """``(handle, failed, failed time)``: the keys staged natively outside the file (kept apart so a test can make
    staging fail)."""
    return data.angelo_autofocus_stage(times, values)


def _publish_keys(data, handle):
    """The staged keys published in one native step: whether they were (kept apart so a test can make the
    publication fail)."""
    return data.angelo_autofocus_publish(handle)


def _frame_of(time, frames, times):
    """The scene frame whose key sits at animation ``time`` (the nearest one), for a report."""
    return min(zip(frames, times), key=lambda pair: abs(pair[1] - time))[0]


def _plays(played, distance):
    return abs(played - distance) <= 1e-4 * max(distance, 1.0)


def bake(scene, view_layer, camera, frame_start, frame_end):
    """Keys the focus of frames ``frame_start``..``frame_end`` and stops following; returns the number of keys. The
    frames are sampled in order natively (the module docstring); the first is settled, each later one follows the one
    before with that frame's rack time over the timeline's seconds per frame. The keys go at each frame's animation
    time (after Time Remapping), staged natively outside the file; every key must play its distance there (the
    curve's own evaluation, modifiers included), and the camera checked with the keys in place must play every key
    with the following off, before anything is published (``_Destination``). A refusal or failure at any step before
    publication changes nothing beyond the doc's stated limits (the staged keys are freed natively, no tag); a failed
    publication puts back what it wrote."""
    check_request(scene, view_layer, camera, frame_start, frame_end)
    data = camera.data
    seconds = scene.render.fps_base / max(scene.render.fps, 1)   # Timeline seconds per scene frame.
    frames = list(range(frame_start, frame_end + 1))
    targets, _following, rack_times, times = _sample(scene, view_layer, camera, [float(frame) for frame in frames])
    destination = _Destination(data)
    kept = destination.kept()
    collision = keys.collision(kept, times)   # Keys Blender would merge on its next update of the curve: refused.
    if collision is not None and collision[0] == "frames":
        raise AutofocusError(TOO_CLOSE, frame=frames[collision[1] - 1], next=frames[collision[1]])
    if collision is not None:
        raise AutofocusError(KEY_AT_EDGE, frame=frames[collision[1]], camera=camera.name)
    distances, previous = [], None
    for target, rack_time in zip(targets, rack_times):   # Each frame's own rack time: it may be animated.
        previous = target if previous is None else data.angelo_autofocus_rack(previous, target, seconds,
                                                                              rack_time=rack_time)
        distances.append(previous)
    try:
        try:
            differs = destination.open(times, distances)
        except RuntimeError as error:   # Refused natively at staging (a strip Python cannot read, say): its reason,
            reason = str(error).strip()   # without the level Blender puts first, in English or translated.
            for label in {"Error", bpy.app.translations.pgettext_rpt("Error")}:
                reason = reason.removeprefix(label + ":").strip()
            reason = reason.rstrip(".")
            raise AutofocusError(BAKE_FAILED, reason=reason, camera=camera.name) from None
        if differs is not None:
            raise AutofocusError(KEY_FAILED, code="FAILED", frame=_frame_of(differs, frames, times),
                                 camera=camera.name)
        for number, value, distance in zip(frames, destination.plays(times), distances):   # What the curve plays.
            if not _plays(max(value, 0.0), distance):   # Focus Distance's hard minimum, as animation writes it.
                raise AutofocusError(KEY_FAILED, code="FAILED", frame=number, camera=camera.name)
        # The camera sampled with the staged keys bound natively (nothing published): every frame must play its key
        # with the following off, whatever else animates it.
        played, following, _rack, _times = _sample(scene, view_layer, camera, [float(frame) for frame in frames],
                                                   staged=destination.handle)
        for number, distance, plays, follows in zip(frames, distances, played, following):
            if follows or not _plays(plays, distance):
                raise AutofocusError(PLAYS_ELSEWHERE, code="FAILED", frame=number, camera=camera.name)
        destination.publish()
    finally:
        destination.discard()   # The staged keys go, whatever happened, unless they were published.
    return len(distances)


class _BakeRange:
    """The camera and range both operators take."""
    camera: bpy.props.StringProperty(name="Camera", default="", options={"SKIP_SAVE"},
                                     description="The camera (empty: the scene's)")
    camera_session_uid: bpy.props.IntProperty(name="Camera Identity", default=0, options={"SKIP_SAVE", "HIDDEN"},
                                              description="The camera by session id (the panel's: wins over Camera)")
    use_scene_range: bpy.props.BoolProperty(name="Scene Range", default=True,
                                            description="Bake the scene's frame range instead of Start to End")
    frame_start: bpy.props.IntProperty(name="Start", default=1, min=-1048574, max=1048574, description="First frame")
    frame_end: bpy.props.IntProperty(name="End", default=250, min=-1048574, max=1048574, description="Last frame")

    @classmethod
    def poll(cls, context):
        return context.scene is not None

    def _range(self, scene):
        return (scene.frame_start, scene.frame_end) if self.use_scene_range else (self.frame_start, self.frame_end)

    def _forward(self):
        return {"camera": self.camera, "camera_session_uid": self.camera_session_uid,
                "use_scene_range": self.use_scene_range, "frame_start": self.frame_start, "frame_end": self.frame_end}


class ANGELO_OT_camera_autofocus_bake(_BakeRange, bpy.types.Operator):
    bl_idname = "angelo.camera_autofocus_bake"
    bl_label = BAKE_TITLE
    bl_description = BAKE_WHY
    bl_options = {"REGISTER", "UNDO"}

    def invoke(self, context, event):
        """From the interface, a first bake's refusal is a card carrying Key Focus Distance and Bake."""
        scene = context.scene
        try:
            camera = resolve_camera(scene, self.camera, self.camera_session_uid)
            if context.mode == "OBJECT":
                check_request(scene, context.view_layer, camera, *self._range(scene))
        except AutofocusError as error:
            if error.template != FIRST_BAKE:
                return self.execute(context)   # Its own refusal, said as Bake says it.
            text = error.display()
        else:
            return self.execute(context)
        # The card names the camera it resolved and its button keys that one (by session id), whatever becomes the
        # scene's camera meanwhile; the button checks the request again when pressed.
        forward = dict(self._forward(), camera="", camera_session_uid=camera.session_uid, from_card=True)

        def card(menu, _context):
            import textwrap
            for line in textwrap.wrap(text, 64):
                menu.layout.label(text=line, translate=False)
            from .look_autofocus_first_key import KEY_AND_BAKE_TITLE
            button = menu.layout.operator("angelo.camera_autofocus_key_and_bake", text=iface_(KEY_AND_BAKE_TITLE),
                                          translate=False, icon="KEYFRAME")
            for name, value in forward.items():
                setattr(button, name, value)
        context.window_manager.popup_menu(card, title=iface_(BAKE_TITLE), icon="INFO")
        return {"CANCELLED"}

    def execute(self, context):
        scene = context.scene
        start, end = self._range(scene)
        camera = None
        try:
            if context.mode != "OBJECT":
                raise AutofocusError(OBJECT_MODE)
            camera = resolve_camera(scene, self.camera, self.camera_session_uid)
            count = bake(scene, context.view_layer, camera, start, end)
        except AutofocusError as error:
            self.report({"ERROR"}, error.display())
            return {"CANCELLED"}
        except Exception as error:   # Rolled back by bake(); said as a refusal, not a traceback.
            self.report({"ERROR"}, AutofocusError(BAKE_FAILED, reason=type(error).__name__,
                                                  camera=camera.name if camera is not None else
                                                  (self.camera or "?")).display())
            return {"CANCELLED"}
        self.report({"INFO"}, iface_("Baked the focus of frames {start} to {end} on {camera}", start=start,
                                     end=start + count - 1, camera=camera.name))
        return {"FINISHED"}


CLASSES = (ANGELO_OT_camera_autofocus_bake,)   # Key Focus Distance and Bake: look_autofocus_first_key.
