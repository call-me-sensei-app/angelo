# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live face capture: a phone's face tracking on the chosen faces as it happens, and recorded to keys
(doc/angelo/face_expressions.rst, "Live").

``angelo.face_live`` opens a UDP port on this computer's local networks (``face_rig_stream.Receiver``) at the person's
click, and a timer on Blender's main thread puts each new frame's values on the faces chosen when it started: on their
control board when they have one (``face_rig_controls``), else on their expression shape keys by ARKit name in any
spelling, the same targets ``angelo.face_capture`` keys. ``angelo.face_live_record`` keeps the frames from its start
to its stop and keys them as one take (``face_rig_capture.curves``), from the frame it started on. The open port is
always shown on the Face Expressions card (started from F3, it opens the card), and closing the card, opening a
file, quitting or turning the add-on off closes it. The agent never opens it: listening on the network is the
person's own grant (grant_inventory: AUDIT).
"""

import errno
import time

import bpy

from . import edit_tool_hold, face_rig_capture as capture, face_rig_stream as stream, grant_guard, live_windows
from .display_text import Text
from .ui_text import iface_, n_, plural_, rpt_

STEP = 1.0 / 60.0       # Seconds between applying frames: a phone sends 30 or 60 a second.
SMOOTHING = 0.02        # Seconds: a recorded take's smoothing, as an imported take's default.
TAKE_TITLE = "Live take"   # i18n: an Action's name, Blender data
KEEPS_RECORDING = n_("The take could not be keyed, so it is still recording: {reason}")
LOST = n_("Live stopped, and its recording could not be keyed: {reason}")
STOPPED_KEYED = n_("Live stopped: {reason}. The take recorded so far was keyed.")
STOPPED_LOST = n_("Live stopped: {reason}. Its recording could not be keyed: {keying}")
APPS = (
    (stream.PORT, "Live Link Face"),  # i18n: app name, untranslated
    (49983, "iFacialMocap / MeowFace"),  # i18n: app names, untranslated
    (39539, "VMC / OSC"),  # i18n: protocol names, untranslated
    (11573, "OpenSeeFace"),  # i18n: app name, untranslated
    (14043, "Rokoko"),  # i18n: app name, untranslated
)

_state = {"receiver": None, "targets": (), "frame": 0, "start_frame": 1, "timer": False, "error": "", "drawn": 0.0}


def receiver():
    return _state["receiver"]


def error():
    return _state["error"]


def forget_error():
    _state["error"] = ""


def lost(reason):
    """Live closed with a recording that could not be keyed (the card closed, or a frame could not be put on): said
    where Live's state is read next, and in the console."""
    from .display_text import error_message
    _state["error"] = iface_(LOST, reason=error_message(reason))
    print("Angelo face capture:", _state["error"])   # i18n: the console log's prefix


def targets():
    """The faces Live drives, held by session id: a renamed face stays driven, and another object later given its
    old name is not."""
    held = set(_state["targets"])
    return [o for o in bpy.data.objects if o.session_uid in held]


def _chosen(context):
    found = [o for o in context.selected_objects if o.type == "MESH" and o.data.shape_keys is not None]
    active = context.active_object
    if active is not None and active not in found and active.type == "MESH" and active.data.shape_keys is not None:
        found.append(active)
    return found


def _resolve():
    """(owner, its Blender type, {shape: data path}) per board or shape-key block the chosen faces are driven by,
    checked now (``face_rig_ops._paths`` refuses another face's board)."""
    from . import face_rig_ops as ops   # Here: its file-browser operator is no class a stand-in Blender can build.
    owners = {}
    for obj in targets():
        if obj.data.shape_keys is not None:
            owner, kind, paths = ops._paths(obj)
            owners.setdefault(int(owner.session_uid), (owner, kind, paths))   # A board shared by many faces: once.
    return list(owners.values())


_GONE = "gone"   # A held owner that is not in the file: looked for again only after an undo, a redo or a load.


def _held(uid, kind):
    """The board or Key with session id ``uid``, looked up again (undo reads IDs into new memory; v11 break-it review,
    SHOULD-2), or None when it is gone. A miss is kept until the next undo or redo (``_forget_refs``), which can bring
    it back: never a scan of the file per frame (v12 delta check, N-a)."""
    found = _state.setdefault("refs", {}).get(uid)
    if found is _GONE:
        return None
    try:
        if found is not None and found.session_uid == uid:
            return found
    except ReferenceError:   # Freed by an undo or a delete: look it up by its id.
        pass
    data = bpy.data.objects if kind == "OBJECT" else bpy.data.shape_keys
    found = next((item for item in data if item.session_uid == uid), None)
    _state["refs"][uid] = _GONE if found is None else found
    return found


def _owners():
    """What Live keys onto: decided at Start (v9 break-it review, N6: a check failing later never kills the timer),
    held by session id, never by a reference an undo frees (v11 break-it review, SHOULD-2)."""
    held = _state.get("owners")
    if held is None:
        return _resolve()
    found = [(_held(uid, kind), kind, paths) for uid, kind, paths in held]
    return [entry for entry in found if entry[0] is not None]


def _put(owner, kind, path, value):
    if kind == "OBJECT":   # A board's capture property: '["jawOpen"]'.
        owner[path[2:-2]] = value
    else:   # A shape key's strength: 'key_blocks["Name"].value'.
        owner.path_resolve(path.rsplit(".", 1)[0]).value = value


@edit_tool_hold.guarded   # Never under the person's own tool (a marker's drag): the next tick puts the frame on.
def _apply():
    """Puts the latest frame on the chosen faces; ends itself when the stream is closed. A frame that cannot be put
    on (a face made read-only, a library's data) stops Live and says why, and leaves Go Live able to start again
    (Blender drops a timer that raises: the flag must say so)."""
    try:
        return _apply_frame()
    except Exception as reason:
        keyed = failed = None
        try:   # A recording in progress is keyed first where it can be: stopping never drops it unsaid.
            if _state["receiver"] is not None and _state["receiver"].status()["recording"]:
                scene = recording_scene()   # Never the timer's context's scene (another window's, maybe).
                if scene is None:   # Said as the keying's cause (STOPPED_LOST), in the person's language.
                    from .card_scene import SCENE_GONE
                    raise RuntimeError(iface_(SCENE_GONE))
                keyed = record_stop(scene)
        except Exception as error_keying:
            failed = error_keying
        stop()
        _state["timer"] = False
        from .display_text import error_message
        why = error_message(reason)   # The first cause stays in what is said, whatever keying did (v12 delta, N-b).
        if failed is not None:
            _state["error"] = iface_(STOPPED_LOST, reason=why, keying=error_message(failed.__cause__ or failed))
            print("Angelo face capture:", _state["error"])   # i18n: the console log's prefix
        elif keyed is not None and keyed[1]:   # Only when a face was keyed (v13 delta check, N-3).
            _state["error"] = iface_(STOPPED_KEYED, reason=why)
        else:
            _state["error"] = iface_("Live stopped: {reason}", reason=why)
        return None


def _apply_frame():
    live = _state["receiver"]
    if live is None:
        _state["timer"] = False
        return None
    frame, values = live.latest()
    now = time.monotonic()
    fresh = frame != _state["frame"]
    if fresh:
        _state["frame"] = frame
        for owner, kind, paths in _owners():
            for shape, value in values.items():
                if shape in paths:
                    _put(owner, kind, paths[shape], value)
            owner.update_tag()
    # The views redraw for a new frame, and twice a second without one (the card says when the phone goes quiet).
    if fresh or now - _state.get("drawn", 0.0) >= 0.5:
        _state["drawn"] = now
        for window in live_windows.windows(bpy.context.window_manager):
            for area in live_windows.areas(window):
                if area.type == "VIEW_3D":
                    area.tag_redraw()
    return STEP


def stop():
    """Closes the port; a recording in progress is dropped (``record_stop`` keys it)."""
    live, _state["receiver"] = _state["receiver"], None
    if live is not None:
        live.stop()
    _state["targets"], _state["frame"], _state["owners"] = (), 0, None
    _state["scene_uid"], _state["live_scene_uid"] = None, None


def start(objects, port, scene=None):
    """Opens ``port`` for ``objects`` (those with shape keys are driven); returns an error message, or ''. The
    person's own grant: the card's Go Live and the operator's Start call it (refused while agent code runs)."""
    current = _state["receiver"]
    if current is not None and current.status().get("recording"):
        _state["error"] = iface_("Stop and key the current recording before starting Live again")
        return _state["error"]
    chosen = [o for o in objects if o.type == "MESH" and o.data.shape_keys is not None]
    if not chosen:
        _state["error"] = iface_("Select a face with expression shape keys first")
        return _state["error"]
    from . import face_rig_blender as fb, face_rig_ops as ops
    try:   # Linked faces, keys, boards or animation are refused before the port opens (v5 break-it review, S4).
        owners = [ops._paths(o)[0] for o in chosen]
        fb.check_writable(chosen + [o for o in owners if o.id_type == "OBJECT"])
        for owner in owners:
            ops._linked_action(owner)
    except (fb.FaceError, capture.CaptureError) as error:
        from .display_text import error_message
        _state["error"] = error_message(error)
        return _state["error"]
    stop()
    live = stream.Receiver(port)
    try:
        live.start()
    except OSError as reason:
        _state["error"] = port_error(port, reason)
        return _state["error"]
    _state.update(receiver=live, targets=tuple(o.session_uid for o in chosen), frame=0, error="", owners=None,
                  scene_uid=None, live_scene_uid=scene.session_uid if scene is not None else None)
    _state["owners"] = [(owner.session_uid, kind, paths) for owner, kind, paths in _resolve()]
    _state["refs"] = {}
    if not _state["timer"]:
        _state["timer"] = True
        bpy.app.timers.register(_apply, first_interval=STEP)
    return ""


def recording_scene():
    """The scene a recording keys into, by identity: the active take's scene, else the scene that launched Live, else
    the faces' own scene when they are in exactly one; None when that is gone or not one scene."""
    from .card_identity import find
    if _state.get("scene_uid") is not None:
        return find("scenes", _state["scene_uid"])
    if _state.get("live_scene_uid") is not None:
        return find("scenes", _state["live_scene_uid"])
    scenes = []
    for face in (find("objects", uid) for uid in _state["targets"]):
        scenes += [scene for scene in (face.users_scene if face is not None else ()) if scene not in scenes]
    return scenes[0] if len(scenes) == 1 else None


def port_error(port, reason):
    """What the person reads when ``port`` cannot be opened: what happened and what to do, never the system's words."""
    if reason.errno in (errno.EADDRINUSE, getattr(errno, "WSAEADDRINUSE", -1)):
        return iface_("Another app on this computer is already using port {port}. Close the other receiver, or set "
                      "another port in the phone app and here.", port=port)
    if reason.errno in (errno.EACCES, getattr(errno, "WSAEACCES", -1)):
        return iface_("This computer doesn't allow Angelo to listen on port {port}. Set another port in the phone "
                      "app and here.", port=port)
    from .display_text import error_message
    return iface_("Port {port} cannot be opened: {reason}", port=port, reason=error_message(reason))


def _target_scene(scene):
    """The scene a recording keys into: the active take's scene, else Live's bound scene (or the targets' sole scene
    when ``start`` was called without ``scene``), else ``scene``."""
    uid = _state.get("scene_uid")
    if uid is None:
        uid = _state.get("live_scene_uid")
    if uid is not None:
        if scene is not None and getattr(scene, "session_uid", None) == uid:
            return scene
        return recording_scene()
    return recording_scene() or scene


def record_stop(scene):
    """Keys the frames recorded since the recording started onto the chosen faces: (shapes keyed, objects, seconds,
    earlier take's curves replaced, shapes left to the person's own keys), or None when fewer than two frames
    arrived."""
    scene = _target_scene(scene)
    if scene is None:
        raise capture.CaptureError(Text(n_("The recording's scene is no longer open")))
    live = _state["receiver"]
    frames = live.stop_recording() if live is not None else None
    take = stream.take(frames) if frames is not None else None
    if take is None:
        _state["scene_uid"] = None
        return None
    from . import face_rig_ops as ops
    try:
        # A quiet stretch holds the face's last frame, as an imported take does (v9 break-it review, N4).
        take = capture.Take(*capture.hold_pauses(take.times, take.values), take.rate, take.ignored)
        fps = scene.render.fps / scene.render.fps_base
        curves = capture.curves(
            take, fps, _state["start_frame"], SMOOTHING, {shape: 1.0 for shape in take.values},
            smoothing_mode="ADAPTIVE",
        )
        owners = list(_owners())
        for owner, _kind, _paths in owners:   # Each one checked again before the first is written: an owner may
            ops._linked_action(owner)          # have gained a linked or layered Action while recording.
        plans = [ops._plan_write_curves(owner, paths, curves) for owner, _kind, paths in owners]
        if not any(writable for writable, _theirs in plans):
            theirs_all = sorted({shape for _w, shapes in plans for shape in shapes})
            raise capture.CaptureError(
                ops.kept_message(theirs_all) if theirs_all
                else Text(n_("None of the chosen faces has shape keys the recording names"))
            )
        results = [ops._write_curves(owner, kind, paths, curves, TAKE_TITLE) for owner, kind, paths in owners]
    except (capture.CaptureError, ReferenceError, RuntimeError, ValueError) as error:   # Kept, still recording, said (N6).
        live.resume(frames)
        from .display_text import error_message
        raise capture.CaptureError(Text(KEEPS_RECORDING, reason=error_message(error))) from error
    keyed = sum(count > 0 for count, _replaced, _theirs in results)
    theirs = sorted({shape for _count, _replaced, shapes in results for shape in shapes})
    last = _state["start_frame"] + int(round(take.duration * fps))
    if scene.frame_end < last:
        scene.frame_end = last
    _state["scene_uid"] = None
    return len(curves) - len(theirs), keyed, take.duration, sum(r for _count, r, _theirs in results), theirs


class ANGELO_OT_face_live(bpy.types.Operator):
    bl_idname = "angelo.face_live"
    bl_label = n_("Live Face Capture")
    bl_description = n_("Drive the selected faces from a phone's face tracking on this computer's network, or stop")
    bl_options = {"REGISTER"}

    action: bpy.props.EnumProperty(items=(("START", n_("Start"), n_("Open the port and drive the selected faces")),
                                          ("STOP", n_("Stop"), n_("Close the port"))), default="START")
    port: bpy.props.IntProperty(name=n_("Port"), default=stream.PORT, min=1024, max=65535,
                                description=n_("The UDP port the phone app sends to"))

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT"

    def widens(self, context):
        return self.action == "START"   # Stopping only closes the port: open to anything.

    def execute(self, context):
        if self.action == "STOP":
            stop()
            self.report({"INFO"}, iface_("Live face capture stopped"))
            return {"FINISHED"}
        reason = start(_chosen(context), self.port, scene=context.scene)
        if reason:
            self.report({"ERROR"}, reason)
            return {"CANCELLED"}
        from . import card_host
        # The open port is always shown, and closes with its card (a background session has no card to show).
        if not bpy.app.background and not card_host.is_active("face_expressions"):
            bpy.ops.angelo.face_card("EXEC_DEFAULT")
        where = ", ".join(stream.addresses()) or iface_("this computer")
        self.report({"INFO"}, iface_("Listening for face tracking on {address}, port {port}", address=where,
                                     port=self.port))
        return {"FINISHED"}


class ANGELO_OT_face_live_record(bpy.types.Operator):
    bl_idname = "angelo.face_live_record"
    bl_label = n_("Record Live Face")
    bl_description = n_("Record the live face tracking, then key it onto the faces from the frame it started on")
    bl_options = {"REGISTER", "UNDO"}

    action: bpy.props.EnumProperty(items=(("START", n_("Record"), n_("Start keeping the frames that arrive")),
                                          ("STOP", n_("Stop and Key"), n_("Key the kept frames onto the faces"))),
                                   default="START")

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT" and _state["receiver"] is not None

    def execute(self, context):
        live = _state["receiver"]
        if self.action == "START":
            if live.status().get("recording"):
                self.report({"INFO"}, rpt_("Already recording live face capture"))
                return {"FINISHED"}
            _state["scene_uid"] = None   # Resolve fresh from Live's bound scene, never a prior take's scene.
            owner_scene = _target_scene(context.scene)
            if owner_scene is None:
                self.report({"ERROR"}, rpt_("The recording's scene is no longer open"))
                return {"CANCELLED"}
            if not live.record():
                self.report({"INFO"}, rpt_("Already recording live face capture"))
                return {"FINISHED"}
            _state["start_frame"] = owner_scene.frame_current
            _state["scene_uid"] = owner_scene.session_uid   # Where an error stop keys it (``recording_scene``).
            self.report({"INFO"}, rpt_("Recording from frame {frame}", frame=owner_scene.frame_current))
            return {"FINISHED"}
        target_scene = _target_scene(context.scene)
        if target_scene is None:
            self.report({"ERROR"}, rpt_("The recording's scene is no longer open"))
            return {"CANCELLED"}
        try:
            result = record_stop(target_scene)
        except capture.CaptureError as error:
            from .display_text import error_message
            self.report({"ERROR"}, error_message(error))
            return {"CANCELLED"}
        if result is None:
            self.report({"WARNING"}, iface_("Nothing was recorded: no face-tracking frames arrived"))
            return {"CANCELLED"}
        shapes, keyed, seconds, replaced, theirs = result
        from . import face_rig_ops as ops
        self.report({"WARNING"} if theirs else {"INFO"}, ops.keyed_message(shapes, keyed, seconds, replaced, theirs))
        return {"FINISHED"}


start = grant_guard.entry(start)   # Opening the port is the person's own grant: refused while agent code runs.
grant_guard.guard(ANGELO_OT_face_live)   # Only the person's click grants (grant_guard).


@bpy.app.handlers.persistent
def _on_load(*_args):
    stop()
    _state["error"] = ""


@bpy.app.handlers.persistent
def _forget_refs(*_args):   # An undo or redo reads IDs anew, and can bring back a deleted board or Key.
    _state["refs"] = {}


_UNDO = ("undo_post", "redo_post")


CLASSES = (ANGELO_OT_face_live, ANGELO_OT_face_live_record)


def register():
    if _on_load not in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.append(_on_load)
    for name in _UNDO:
        if _forget_refs not in getattr(bpy.app.handlers, name):
            getattr(bpy.app.handlers, name).append(_forget_refs)


def unregister():
    stop()
    if _on_load in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.remove(_on_load)
    for name in _UNDO:
        if _forget_refs in getattr(bpy.app.handlers, name):
            getattr(bpy.app.handlers, name).remove(_forget_refs)
