# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Face Expressions' v11 break-it findings (doc/angelo/face_expressions.rst, "Live" and "Ownership"). Blender, no
viewport. Each check fails when its fix is reverted:

* SHOULD-2: Live survives an undo: frames keep reaching the face and Stop and Key keys the take (owners held by
  session id); the card's Stop Live keeps the take and the port when the take cannot be keyed; closing the card
  always closes the port and says the take was lost;
* SHOULD-5: a board never keeps its deleted head's Key in the saved file, and stays adoptable after the reopen;
* N4: a take onto a face whose board was deleted (its drivers still holding every shape) is refused, naming it.
* v12 delta check, N-a: a held board that is gone is not looked for again each frame, and an undo that brings it back
  drives it again; N-b: a frame that stops Live keeps its own cause in what is said, with whether the take was keyed
  (v13 delta check, N-3: never "was keyed" when no face was; N-4: the frames after a miss never look into the file).

Run by ``run_native_suites.py --include test_blender_face_safety`` (BACKGROUND). No provider, account or network.
Writes results.json under ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import traceback
from pathlib import Path

import bpy

assert bpy.app.background and "--factory-startup" in sys.argv
ROOT = Path(__file__).resolve().parents[3]
OUT = Path(os.environ["ANGELO_QA_DIR"])
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_DISABLE_DEFAULT_CHAT="1", ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
                  ANGELO_STATE_DIR=str(OUT / "state"))
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
import face_keys_parts as parts  # noqa: E402
from angelo_agent import (face_rig_blender as fb, face_rig_capture as capture, face_rig_controls as fc,  # noqa: E402
                          face_rig_live as live, face_rig_ops as ops)

report = {"checks": {}, "observed": {}, "binary": bpy.app.binary_path, "success": False}


def check(name, condition, **observed):
    report["checks"][name] = bool(condition)
    if observed:
        report["observed"][name] = observed


def feed(receiver, start, count):
    for k in range(count):
        receiver.accept(b"jawOpen=%f" % ((k % 20) / 20.0), now=start + k / 30.0)


def live_survives_an_undo():
    parts.fresh()
    face = parts.head()
    parts.make(face)
    bpy.ops.ed.undo_push(message="made")
    error = live.start([face], 0)
    receiver = live.receiver()
    receiver.record()
    feed(receiver, 100.0, 20)
    live._apply_frame()
    face.location.x += 0.1   # Something the person undoes while live.
    bpy.ops.ed.undo_push(message="moved")
    bpy.ops.ed.undo()
    feed(receiver, 101.0, 20)
    applied = live._apply_frame()   # The next frame after the undo: no stale reference.
    result = live.record_stop(bpy.context.scene)
    face = bpy.data.objects["Face"]
    undone = abs(face.location.x) < 1e-6   # The undo really ran: the move is gone.
    from bpy_extras import anim_utils
    animation = face.data.shape_keys.animation_data
    bag = anim_utils.action_get_channelbag_for_slot(animation.action, animation.action_slot) if animation else None
    keyed = bag is not None and bag.fcurves.find('key_blocks["jawOpen"].value') is not None
    check("live_survives_an_undo", undone and error == "" and applied == live.STEP and result is not None and keyed,
          undone=undone, applied=applied, result=str(result))
    live.stop()


def card_stop_paths_keep_or_say():
    from angelo_agent import face_rig_card as card_module, face_rig_card_live as card_live
    parts.fresh()
    face = parts.head()
    parts.make(face)
    card = card_module.FaceCard(face.name, [])
    live.start([face], 0)
    receiver = live.receiver()
    receiver.record()
    feed(receiver, 200.0, 20)
    card._run = lambda _face, operator, _host: "refused" if operator == "record_stop" else ""
    said = card_live.act(card, "live_stop", None, face, None)
    kept = live.receiver() is not None and live.receiver().status()["recording"]
    check("stop_live_keeps_an_unkeyed_take", said == "refused" and kept and live.receiver().status()["recorded"] == 20,
          said=said)
    real = ops._write_curves
    ops._write_curves = lambda *_a, **_k: (_ for _ in ()).throw(
        capture.CaptureError("Face's animation comes from a linked file: make it local first"))
    try:
        card.closed("closed")
    finally:
        ops._write_curves = real
    check("closing_the_card_closes_the_port", live.receiver() is None and "could not be keyed" in live.error(),
          error=live.error())
    live.forget_error()


class _CountingData:
    """``bpy.data`` that counts each look into its objects or Keys (what ``face_rig_live._held`` scans)."""

    def __init__(self, real):
        self.real, self.looks = real, 0

    def __getattr__(self, name):
        if name in ("objects", "shape_keys"):
            self.looks += 1
        return getattr(self.real, name)


class _Bpy:
    def __init__(self, real, data):
        self.real, self.data = real, data

    def __getattr__(self, name):
        return getattr(self.real, name)


def held_miss_waits_for_an_undo():
    parts.fresh()
    live.register()
    face = parts.head()
    parts.make(face)
    parts.select(face)
    bpy.ops.angelo.face_controls("EXEC_DEFAULT")
    bpy.ops.ed.undo_push(message="board")
    live.start([bpy.data.objects[face.name]], 0)
    uid = next(u for u, kind, _paths in live._state["owners"] if kind == "OBJECT")
    face = bpy.data.objects[face.name]
    bpy.data.objects.remove(face.data.shape_keys[fc.LINK], do_unlink=True)
    bpy.ops.ed.undo_push(message="deleted")
    counting = _CountingData(bpy.data)
    live.bpy = _Bpy(bpy, counting)   # Counts every look into the file's objects and Keys from now on.
    try:
        gone = live._owners() == [] and live._state["refs"].get(uid) is live._GONE
        first = counting.looks
        still = all(live._owners() == [] for _frame in range(5))
        again = counting.looks - first   # v13 delta check, N-4: no frame after the miss looks again.
    finally:
        live.bpy = bpy
    bpy.ops.ed.undo()
    back = [kind for owner, kind, _paths in live._owners() if owner.session_uid == uid]
    check("held_miss_waits_for_an_undo", gone and first > 0 and still and again == 0 and back == ["OBJECT"],
          back=back, first=first, again=again)
    live.stop()
    live.unregister()


def failing_frame_says_both():
    from angelo_agent.display_text import Text
    said = {}
    for case in ("keyed", "lost", "none"):
        parts.fresh()
        face = parts.head()
        parts.make(face)
        live.start([face], 0)
        receiver = live.receiver()
        receiver.record()
        feed(receiver, 300.0, 20)
        live._apply_frame()
        feed(receiver, 301.0, 1)
        real_put, real_write = live._put, ops._write_curves
        live._put = lambda *_a: (_ for _ in ()).throw(ValueError(Text("This face's keys cannot be written")))
        if case == "lost":
            ops._write_curves = lambda *_a, **_k: (_ for _ in ()).throw(
                capture.CaptureError("Face's animation comes from a linked file: make it local first"))
        elif case == "none":   # Every shape is the person's own keys: nothing keyed, so nothing says it was.
            ops._write_curves = lambda *_a, **_k: (0, 0, ["jawOpen"])
        try:
            live._apply()
        finally:
            live._put, ops._write_curves = real_put, real_write
        said[case] = live.error()
        live.forget_error()
    first = all("cannot be written" in text for text in said.values())
    check("failing_frame_says_both", first and "was keyed" in said["keyed"]
          and "could not be keyed" in said["lost"] and "linked file" in said["lost"]
          and "keyed" not in said["none"], said=said)


def dead_head_key_not_kept():
    parts.fresh()
    fc.register()
    face, eye_l, eye_r = parts.head_with_eyes()
    parts.select(face, [eye_l, eye_r])
    bpy.ops.angelo.face_markers("EXEC_DEFAULT")
    parts.select(face, [eye_l, eye_r])
    bpy.ops.angelo.face_expressions("EXEC_DEFAULT")
    parts.select(face, [eye_l, eye_r])
    bpy.ops.angelo.face_controls("EXEC_DEFAULT")
    head_key = face.data.shape_keys.name
    bpy.data.objects.remove(face, do_unlink=True)
    path = str(Path(tempfile.mkdtemp()) / "dead_head.blend")
    bpy.ops.wm.save_as_mainfile(filepath=path)
    bpy.ops.wm.open_mainfile(filepath=path)
    board = next(o for o in bpy.data.objects if o.type == "ARMATURE" and o.get(fc.BOARD))
    keys = sorted(k.name for k in bpy.data.shape_keys)
    check("dead_head_key_not_kept", head_key not in keys and board.get(fb.HEAD_KEY) == "" and len(keys) == 2,
          keys=keys, head=str(board.get(fb.HEAD_KEY)))
    fc.unregister()


def deleted_board_refuses_a_take():
    parts.fresh()
    face = parts.head()
    parts.make(face)
    parts.select(face)
    bpy.ops.angelo.face_controls("EXEC_DEFAULT")
    bpy.data.objects.remove(face.data.shape_keys[fc.LINK], do_unlink=True)
    parts.select(face)
    take = parts.refused(bpy.ops.angelo.face_capture, filepath=parts.take_file(["jawOpen"]))
    check("deleted_board_refuses_a_take", take and "deleted" in take, take=take)


try:
    live_survives_an_undo()
    card_stop_paths_keep_or_say()
    dead_head_key_not_kept()
    deleted_board_refuses_a_take()
    held_miss_waits_for_an_undo()
    failing_frame_says_both()
    report["success"] = all(report["checks"].values()) and bool(report["checks"])
except Exception:
    report["error"] = traceback.format_exc()
    traceback.print_exc()
finally:
    (OUT / "results.json").write_text(json.dumps(report, indent=2, default=str))
failed = sorted(name for name, passed in report["checks"].items() if not passed)
print("FACE_SAFETY failed checks:", json.dumps(failed))
assert report["success"], failed or report.get("error")
