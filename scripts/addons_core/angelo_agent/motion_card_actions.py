# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What the Motion from Words card's buttons do (motion_card): accept, read, download, edit steps, generate, stop.

Kept apart from the drawing so each stays readable. Generate goes through the agent's own admission
(``job_host._admit``, ``person=True``): the same refusals the agent gets, one queue, one Cancel.
"""

import time

import bpy

from . import ui_kit_field as field
from .card_identity import GONE


def act(card, action, value, host):
    if action == "accept":
        stamp = "%Y-%m-%dT%H:%M:%SZ"   # i18n: a timestamp format, recorded with the install, never shown
        card.accepted[value] = None if card.accepted.get(value) else time.strftime(stamp, time.gmtime())
    elif action == "read":
        from . import motion_models
        licence = motion_models.LICENCES.get(value)
        if licence is not None:
            bpy.ops.wm.url_open(url=licence.url)
    elif action == "download":
        _download(card, host)
    elif action == "remove_models":
        card.phase = "confirm_remove"
    elif action == "cancel_remove":
        card.phase = "compose"
    elif action == "remove_confirmed":
        _remove_models(card, host)
    elif action == "stop_download":
        if card.setup is not None:
            card.setup.stop()
    elif action == "field":
        for index, (fs, _) in enumerate(card.steps):
            fs.editing = str(index) == value
    elif action == "paste":
        if card.phase == "setup_local" and card.local_bundle_field.editing:
            field.paste(card.local_bundle_field, (bpy.context.window_manager.clipboard or "").strip())
            return
        editing = next((fs for fs, _ in card.steps if fs.editing), None)
        if editing is not None:
            from .job_motion_spec import MAX_TEXT
            field.paste(editing, (bpy.context.window_manager.clipboard or "").strip())
            editing.text = editing.text[:MAX_TEXT]   # The same limit typing keeps (motion_card.key_event).
    elif action.startswith("seconds:"):
        card.steps[int(action.split(":", 1)[1])][1] = int(value)
    elif action == "add":
        for fs, _ in card.steps:
            fs.editing = False
        card.steps.append([field.FieldState(text="", editing=True), 3])
    elif action == "remove":
        del card.steps[int(value)]
    elif action == "where":
        card._where_choice = value
    elif action == "root":
        card.root_motion = value
    elif action == "poses":
        card.keep_poses = not card.keep_poses
    elif action == "generate":
        _generate(card, host)
    elif action == "again":
        from . import card_scene, motion_card_extras
        motion_card_extras.restore_on_close(card)
        scene = card_scene.scene(card, host)
        if scene is not None and getattr(card, "start_frame", None) is not None:
            scene.frame_set(int(card.start_frame))
        card.seed, card.phase, card.error, card.apply_notice = card.seed + 1, "compose", "", ""
        card.playing = None
        card.comparing_previous = False
    elif action == "stop":
        from . import job_ui
        if card.job:
            job_ui.manager().cancel(card.job, by="person")
    else:
        from . import motion_card_extras
        motion_card_extras.handle_extra_action(card, action, value, host)


def _download(card, host):
    """The pack's models, then its engine's runtime, as one setup for the whole app (motion_setup); the card follows
    it as it redraws (MotionCard.version), closed and reopened included."""
    from . import motion_install, motion_setup
    base = motion_install.root()
    if base is None:
        return
    try:
        card.setup = motion_setup.begin(base, card.pack, card.engine, card.accepted)
    except motion_setup.Busy:
        card.phase, card.error = "download_failed", "busy"
        return
    except motion_install.InstallError as error:
        card.error = error.code
        return
    card.phase, card.error = "downloading", ""
    host.after(0.5, lambda: _redraw_while_setting_up(card, host))


def _redraw_while_setting_up(card, host):
    host.redraw()
    return 0.5 if card.phase == "downloading" else None


def generate_between(card, host):
    """The In-between card's Fill: a MOTION job with ``between`` through the agent's own admission."""
    from .scene_queries import object_handle
    rig = card.rig_object()   # Held by identity: never another object of its name.
    if rig is None:
        card.error = _gone(GONE, card.rig)
        return
    _submit(card, host, {"kind": "MOTION", "target": object_handle(rig), "seed": card.seed,
                         "between": [card.first, card.last]})


def _generate(card, host):
    from . import card_scene
    from .scene_queries import object_handle
    rig = card.rig_object()
    if rig is None:
        card.error = _gone(GONE, card.rig)
        return
    scene = card_scene.scene(card, host)
    if scene is not None and getattr(card, "start_frame", None) is None:
        card.start_frame = int(scene.frame_current)
    elif scene is not None and getattr(card, "start_frame", None) is not None:
        scene.frame_set(int(card.start_frame))
    card.apply_notice = ""
    arguments = {"kind": "MOTION", "target": object_handle(rig), "root_motion": card.root_motion, "seed": card.seed,
                 "segments": [{"text": fs.text.strip(), "seconds": seconds} for fs, seconds in card.steps]}
    if card.keep_poses:
        kept = card.pose_keys(rig)[3]
        if kept:
            arguments["poses"] = [{"frame": f, "keep": "body"} for f in kept]
    where = card.where_object()
    if where is None and card.where and card.where_choice() in {"path", "reach"}:
        card.error = _gone(GONE, card.where)   # Never a free motion under a card that showed a destination.
        return
    if where is not None and card.where_choice() == "path":
        arguments["path"] = object_handle(where)
    elif where is not None and card.where_choice() == "reach":
        arguments["reach"] = [{"segment": 0, "to": object_handle(where)}]
    _submit(card, host, arguments,
            start_snapshot=getattr(card, "start_pose_snap", None),
            end_snapshot=getattr(card, "end_pose_snap", None),
            preferred_engine=getattr(card, "engine", None))


def refusal_text(error):
    """A job refusal for the card: translated when the job worded it from a template (job_motion.refusal; or a
    receipt's ``refusal`` {template, fields}), else its text as the job wrote it."""
    if isinstance(error, dict):
        template, fields = error.get("template"), error.get("fields") or {}
    else:
        template, fields = getattr(error, "template", None), getattr(error, "fields", {})
    if template:
        from .ui_text import iface_
        return iface_(template, **fields)
    return str(error)


def _gone(template, name):
    from .ui_text import iface_
    return iface_(template, name=name)


def _submit(card, host, arguments, *, snapshots=None, insertion=None, start_snapshot=None, end_snapshot=None,
            preferred_engine=None):
    from . import job_host, job_ui, ui
    from .job_spec import JobRequestError
    controller, window = ui.get_controller(), host.window()
    try:
        request, runner = job_host._admit(controller, window, arguments, person=True)
        if snapshots is not None:
            # The animator's unkeyed inputs are local to this job, never serialized into a chat or job log.
            runner.captured = tuple(snapshots)
            runner.insertion = insertion
        if start_snapshot is not None:
            runner.start_snapshot = start_snapshot
        if end_snapshot is not None:
            runner.end_snapshot = end_snapshot
        if preferred_engine in ("kimodo", "kimodo_ggml"):
            runner.preferred_engine = preferred_engine
        record = job_ui.manager().submit(controller.state["id"], "", request, runner)
    except (JobRequestError, RuntimeError, ReferenceError) as error:
        card.error = refusal_text(error)   # The job's own refusal, with the fix, in the person's language.
        return
    card.job, card.record, card.phase, card.error = record["id"], record, "running", ""
    job_ui.redraw()
    host.after(0.5, lambda: _poll_job(card, host))


def _poll_job(card, host):
    from . import job_ui
    from .job_store import TERMINAL
    record = job_ui.manager().record(card.job) if card.job else None
    if record is None:
        return None
    card.record = record
    runner = job_ui.manager().runners.get(card.job)
    slices = getattr(runner, "apply_slices", None) if getattr(runner, "stage", "") == "apply" else None
    card.applying = round(slices.progress, 3) if slices is not None and not slices.done else None
    card._version += 1
    if record["status"] in TERMINAL:
        card.phase = "done" if record["status"] == "done" else "failed"
        if hasattr(card, "job_finished"):
            card.job_finished()
        host.redraw()
        return None
    host.redraw()
    return 0.5


def removal_busy(card):
    """Whether removing the models now would break something: a motion job (Motion from Words or In-between)
    queued or running in this Angelo, or the pack downloading here or in another Angelo window (its lock)."""
    from . import job_ui, motion_setup
    from .job_store import TERMINAL
    manager = job_ui.manager()
    for identity, runner in list(manager.runners.items()):
        record = manager.record(identity)
        if getattr(runner, "job_type", "") == "MOTION" and record is not None and record["status"] not in TERMINAL:
            return True
    if motion_setup.current(card.pack) is not None:
        return True
    return card.base is not None and motion_setup.held_elsewhere(card.base, card.pack)


def _remove_models(card, host):
    """The pack's models and its engine's runtime off this disk, on a worker thread (workers stopped here, on the
    main thread, first), then the machine checked again: the card offers the download anew (S15). Refused while
    ``removal_busy``."""
    import threading
    from . import motion_install, motion_runtime
    base = card.base
    if base is None or removal_busy(card):
        return
    card.phase = "removing"
    motion_runtime.stop_all()

    def run():
        from . import motion_ggml
        try:
            if card.pack == "kimodo_ggml":
                motion_ggml.remove_ggml(base)
            else:
                motion_runtime.remove(base, card.engine, stop=False)
                motion_install.remove(base, card.pack)
        finally:
            card._check()
    threading.Thread(target=run, daemon=True, name="angelo-motion-remove").start()
    host.after(0.5, lambda: _redraw_while_removing(card, host))


def _redraw_while_removing(card, host):
    host.redraw()
    return 0.5 if card.phase == "removing" else None
