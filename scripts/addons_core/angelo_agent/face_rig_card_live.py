# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Face Expressions card's Live part (``face_rig_card``; doc/angelo/face_expressions.rst, "Live"): a recorded take
to import, or which app (its default port) and Go Live; while live, the stream's state. Split from the card (500-line
rule); the card calls ``draw`` and ``act``.
"""

from . import card_kit as kit, face_rig_live as live, face_rig_stream as stream
from .ui_text import iface_, n_, plural_

WARN, ERROR, INFO = "warn", "error", "info"   # i18n: notice kinds (ui_kit_status), never shown
STABILIZE_FACE = n_("Stabilize Face")
TOGGLE_RAW = n_("Raw | Smooth")
REVERT_RAW = n_("Revert Raw")
STAB_DONE = n_("Stabilized {channels} channels (-{pct:.1f}% jitter)")
STAB_SAME = n_("Already stabilized with current settings.")
STAB_RAW_PREVIEW = n_("Previewing raw face take.")
STAB_SMOOTH_PREVIEW = n_("Previewing stabilized face take.")
STAB_REVERTED = n_("Reverted face animation to raw.")
CAPTURE = n_("Import Capture")
FULL = n_("The recording is full (an hour): later frames are not kept. Press Stop and Key.")
LIVE_TITLE = n_("Live face capture")
LIVE_ABOUT = n_("Stream facial tracking from Live Link Face, iFacialMocap / MeowFace, VMC / OSC, OpenSeeFace, "
                "or Rokoko Studio Live (use VRM Sandbox for full-body retargeting).")
GO_LIVE, STOP_LIVE = n_("Go Live"), n_("Stop Live")
RECORD, STOP_RECORD = n_("Record"), n_("Stop and Key")
RECORD_WAITS = n_("Record starts once tracking frames arrive.")
COPY, COPIED = n_("Copy"), n_("Copied")
OTHER_SENDER = n_("Another device is sending too")
OTHER_SENDER_WHY = n_("Frames from {sender} are left out: this face follows {pinned}.")
USE_OTHER = n_("Use This Device")
STOPPED = n_("Live stopped")
STOPPED_WHY = n_("The receiver ended. Press Stop Live, then Go Live again.")
WAITING = n_("Waiting for tracking stream")
WAITING_WHY = n_("In your tracking app, set the target to {address}, port {port}.")
RECEIVING = n_("{frames} from {app} at {sender}")
QUIET = n_("The tracking stream paused")
QUIET_WHY = n_("Check the app is still streaming and reachable. Nothing is lost: the face keeps its last frame.")
RECORDING, LIVE = n_("Recording: {seconds} s"), n_("Live")
STREAMS = {"Live Link Face": "Live Link Face",   # i18n: app names, untranslated
           "OpenSeeFace": "OpenSeeFace",         # i18n: app name, untranslated
           "Rokoko": "Rokoko Studio Live",       # i18n: app name, untranslated
           "text": n_("a name-value stream"), "JSON": n_("a JSON stream"), "OSC": n_("an OSC stream")}
UNREADABLE = n_("{packets} could not be read")
QUIET_AFTER = 1.5   # Seconds without a frame before the phone counts as gone quiet.


def draw(card, b, face, board):
    """The capture part: a recorded take to import, or which app (its default port) and Go Live; while live, the
    stream's state."""
    b.gap(16)
    b.paragraph(iface_(LIVE_TITLE), 14, kit.TEXT)
    receiver = live.receiver()
    if receiver is None:
        b.paragraph(iface_(LIVE_ABOUT), 12.5, kit.MUTED)
        b.gap(8)
        b.segmented("port", [(str(port), name) for port, name in live.APPS], str(card.port))
        if live.error():
            b.gap(8)
            b.notice(ERROR, live.error())
        b.gap(10)   # The next step is the primary one: the board first, then going live.
        b.buttons([("capture", None, iface_(CAPTURE), "secondary", True),
                   ("live", None, iface_(GO_LIVE), "primary" if board else "secondary", True)])
        try:
            from .studios.mocap_studio.blender.apply import inspect_face_smoothing_state
            fst = inspect_face_smoothing_state(face)
        except Exception:
            fst = None
        if fst and fst.get("has_animation"):
            b.gap(6)
            row = [("face_stabilize", None, iface_(STABILIZE_FACE), "secondary", True)]
            if fst.get("can_toggle"):
                row.append(("face_toggle_raw", None, iface_(TOGGLE_RAW), "secondary", True))
            if fst.get("can_revert"):
                row.append(("face_revert_raw", None, iface_(REVERT_RAW), "secondary", True))
            b.buttons(row)
        stab_note = getattr(card, "stabilize_note", "")
        if stab_note:
            b.gap(6)
            b.notice(INFO, stab_note)
        return
    state = receiver.status()
    b.gap(6)
    if not state.get("running", True):
        b.notice(ERROR, iface_(STOPPED), iface_(STOPPED_WHY))
    elif state["packets"] == 0:
        where = ", ".join(stream.addresses()) or "—"
        target = "%s:%s" % (where, state["port"])   # i18n: an address and port, untranslated
        b.notice(INFO, iface_(WAITING), iface_(WAITING_WHY, address=where, port=state["port"]),
                 actions=[("copy", target, iface_(COPIED if card.copied else COPY), "secondary")])
        b.paragraph(iface_(RECORD_WAITS), 12.5, kit.MUTED)
    elif state["since"] is not None and state["since"] > QUIET_AFTER:
        b.notice(WARN, iface_(QUIET), iface_(QUIET_WHY))
    else:
        b.chip("running", iface_(RECORDING, seconds="%.1f" % state["seconds"]) if state["recording"]
               else iface_(LIVE))
        b.gap(6)
        b.paragraph(iface_(RECEIVING, frames=plural_(state["packets"], "{count} frame", "{count} frames"),
                           app=iface_(STREAMS[state["format"]]) if state["format"] in STREAMS else "—",
                           sender=state["sender"] or "—"), 13, kit.TEXT)
    if state.get("full"):
        b.gap(6)
        b.notice(WARN, iface_(FULL))
    if state.get("other"):
        b.gap(6)
        b.notice(WARN, iface_(OTHER_SENDER), iface_(OTHER_SENDER_WHY, sender=state["other"],
                                                     pinned=state.get("pinned") or "—"),
                 actions=[("switch", state["other"], iface_(USE_OTHER), "secondary")])
    if state["unreadable"]:
        b.paragraph(iface_(UNREADABLE, packets=plural_(state["unreadable"], "{count} packet", "{count} packets")),
                    12.5, kit.MUTED)

def act(card, action, value, face, host):
    if action in ("face_stabilize", "face_toggle_raw", "face_revert_raw"):
        import bpy
        from .studios.mocap_studio.blender.apply import (
            clean_face_mesh_action,
            revert_face_to_raw,
            toggle_face_raw_preview,
        )
        scene = card._scene()
        card.stabilize_note = ""
        try:
            if action == "face_stabilize":
                res = clean_face_mesh_action(scene, face, preset="ADAPTIVE", strength=1.0, source="AUTO")
                if not res.get("has_animation"):
                    return str(res.get("error") or iface_("No animated face curves found to stabilize."))
                if res.get("already_smoothed"):
                    card.stabilize_note = iface_(STAB_SAME)
                    return ""
                try:
                    bpy.ops.ed.undo_push(message=iface_(STABILIZE_FACE))
                except RuntimeError:
                    pass
                card.stabilize_note = iface_(
                    STAB_DONE,
                    channels=int(res.get("channels_smoothed", 0)),
                    pct=max(0.0, float(res.get("jitter_reduction_pct", 0.0))),
                )
                return ""
            if action == "face_toggle_raw":
                t_res = toggle_face_raw_preview(face)
                if not t_res.get("ok"):
                    return str(t_res.get("error") or "")
                card.stabilize_note = iface_(STAB_RAW_PREVIEW if t_res.get("mode") == "RAW" else STAB_SMOOTH_PREVIEW)
                return ""
            rv = revert_face_to_raw(face)
            if not rv.get("ok"):
                return str(rv.get("error") or "")
            try:
                bpy.ops.ed.undo_push(message=iface_(REVERT_RAW))
            except RuntimeError:
                pass
            card.stabilize_note = iface_(STAB_REVERTED)
            return ""
        except Exception as exc:
            return str(exc)
    if action == "port":   # Another app: the last port's refusal no longer applies.
        card.port = int(value)
        live.forget_error()
        return ""
    if action == "live":   # The person's click opens the port (face_rig_live.start, a guarded entry).
        parts = card.part_objects()   # Held by identity (card_identity).
        live.start([face, *parts], card.port, scene=card._scene())
        return ""   # A refusal shows in the Live part (face_rig_live.error), once.
    if action == "live_stop":
        if live.receiver() is not None and live.receiver().status()["recording"]:
            refused = card._run(face, "record_stop", host)   # Stopping keys what was recorded first.
            if refused:   # Not keyed: it keeps recording, every frame kept, and says why (v11 break-it, SHOULD-2).
                return refused
        live.stop()   # Closing the port only narrows.
        return ""
    recording = live.receiver() is not None and live.receiver().status()["recording"]
    return card._run(face, "record_stop" if recording else "record", host)
