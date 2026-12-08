# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live face capture in Blender (doc/angelo/face_expressions.rst, "Live"): real UDP packets on loopback, as a phone
app sends them, drive a synthetic face's expression keys, and its control board when it has one; a recording keys
one take from the frame it started on; a port already in use is refused with its number; opening a file closes the
port. Results in ``results.json``; no provider, account or outside network.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import socket
import time
import traceback
from pathlib import Path

import bpy
import numpy as np

assert bpy.app.background and "--factory-startup" in sys.argv
ROOT = Path(__file__).resolve().parents[3]
OUT = Path(os.environ["ANGELO_QA_DIR"])
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_DISABLE_DEFAULT_CHAT="1", ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
                  ANGELO_STATE_DIR=str(OUT / "state"))
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
import face_rig_heads as heads  # noqa: E402
from test_native_face_stream import live_link  # noqa: E402  (packets in Live Link Face's own layout)
from angelo_agent import face_rig_live as live  # noqa: E402

report = {"checks": {}, "observed": {}, "success": False}


def check(name, condition, **observed):
    report["checks"][name] = bool(condition)
    if observed:
        report["observed"][name] = observed


def fresh():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    from angelo_agent import face_rig_ui
    for cls in face_rig_ui.CLASSES:
        if not hasattr(bpy.types, cls.__name__):
            bpy.utils.register_class(cls)


def face_with_keys():
    pts, tris, _truth, _parts = heads.head()
    me = bpy.data.meshes.new("Face")
    me.from_pydata([tuple(p) for p in pts], [], [tuple(int(i) for i in t) for t in tris])
    face = bpy.data.objects.new("Face", me)
    bpy.context.scene.collection.objects.link(face)
    for obj in bpy.context.scene.objects:
        obj.select_set(obj is face)
    bpy.context.view_layer.objects.active = face
    assert bpy.ops.angelo.face_markers("EXEC_DEFAULT") == {"FINISHED"}
    face.select_set(True)
    bpy.context.view_layer.objects.active = face
    assert bpy.ops.angelo.face_expressions("EXEC_DEFAULT") == {"FINISHED"}
    face.select_set(True)
    bpy.context.view_layer.objects.active = face
    return face


def free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def send(port, *packets, pause=0.0):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as phone:
        for packet in packets:
            phone.sendto(packet, ("127.0.0.1", port))
            if pause:
                time.sleep(pause)


def arrived(count):
    """The packets the receiver has read, once ``count`` arrived (its own count is the signal)."""
    import host_waits
    host_waits.until(lambda: live.receiver().status()["packets"] >= count, what="%d face-tracking packets" % count)
    return live.receiver().status()["packets"]


def keys_follow_the_phone():
    fresh()
    live.register()
    face = face_with_keys()
    port = free_port()
    try:   # The operator's Start is the person's own grant: never from a script or a background session.
        refused = bpy.ops.angelo.face_live("EXEC_DEFAULT", action="START", port=port)
    except RuntimeError:
        refused = {"CANCELLED"}
    check("a_script_cannot_open_the_port", refused == {"CANCELLED"} and live.receiver() is None)
    failed = live.start([face], port)   # What the person's click on Go Live (or the operator, for them) runs.
    check("live_started", failed == "" and live.receiver() is not None and live.receiver().running, failed=failed)
    send(port, live_link({"JawOpen": 0.6, "EyeBlinkLeft": 0.3, "MouthRight": 0.2}))
    got = arrived(1)
    live._apply()
    blocks = face.data.shape_keys.key_blocks
    values = {n: round(blocks[n].value, 4) for n in ("jawOpen", "eyeBlinkLeft", "mouthRight", "mouthLeft")}
    check("keys_follow_the_phone", got == 1 and values == {"jawOpen": 0.6, "eyeBlinkLeft": 0.3, "mouthRight": 0.2,
                                                         "mouthLeft": 0.0}, values=values)
    bpy.context.scene.render.fps, bpy.context.scene.frame_current = 24, 10
    result = bpy.ops.angelo.face_live_record("EXEC_DEFAULT", action="START")
    packets = [json.dumps({"jawOpen": k / 30.0, "eyeBlink_L": 1.0}).encode() for k in range(31)]
    send(port, *packets, pause=1.0 / 30.0)
    arrived(32)
    result_stop = bpy.ops.angelo.face_live_record("EXEC_DEFAULT", action="STOP")
    animation = face.data.shape_keys.animation_data
    from bpy_extras import anim_utils
    bag = anim_utils.action_get_channelbag_for_slot(animation.action, animation.action_slot) if animation else None
    curve = bag.fcurves.find('key_blocks["jawOpen"].value') if bag else None
    first = curve.keyframe_points[0].co[0] if curve else None
    end = curve.evaluate(curve.keyframe_points[-1].co[0]) if curve else None
    check("recording_keys_a_take", result == result_stop == {"FINISHED"} and curve is not None and first == 10.0
          and end is not None and end > 0.9 and bag.fcurves.find('key_blocks["eyeBlinkLeft"].value') is not None,
          first=first, end=end, paths=sorted(c.data_path for c in bag.fcurves) if bag else None)
    held = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    held.bind(("0.0.0.0", free_port()))
    try:
        busy = held.getsockname()[1]
        message = live.start([face], busy)
        check("a_busy_port_is_refused", str(busy) in message and "Another app" in message
              and live.receiver() is None, message=message)
    finally:
        held.close()
    live.start([face], port)
    stopped = bpy.ops.angelo.face_live("EXEC_DEFAULT", action="STOP")   # Stopping only narrows: open to anything.
    reopened = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        reopened.bind(("0.0.0.0", port))
        closed = True
    except OSError:
        closed = False
    finally:
        reopened.close()
    check("stop_closes_the_port", stopped == {"FINISHED"} and closed and live.receiver() is None)


def the_board_follows_the_phone():
    fresh()
    live.register()
    face = face_with_keys()
    assert bpy.ops.angelo.face_controls("EXEC_DEFAULT") == {"FINISHED"}
    from angelo_agent import face_rig_controls as fc
    board = face.data.shape_keys.get(fc.LINK)
    for obj in bpy.context.scene.objects:
        obj.select_set(obj is face)
    bpy.context.view_layer.objects.active = face
    port = free_port()
    live.start([face], port)
    depsgraph = bpy.context.evaluated_depsgraph_get()
    rest = np.array([v.co[:] for v in face.evaluated_get(depsgraph).to_mesh().vertices])
    send(port, b"jawOpen-50|mouthSmile_L-100")
    arrived(1)
    live._apply()
    bpy.context.view_layer.update()
    depsgraph = bpy.context.evaluated_depsgraph_get()
    moved = np.array([v.co[:] for v in face.evaluated_get(depsgraph).to_mesh().vertices])
    values = {n: round(float(board.get(n, -1.0)), 4) for n in ("jawOpen", "mouthSmileLeft")}
    check("the_board_follows_the_phone", values == {"jawOpen": 0.5, "mouthSmileLeft": 1.0}
          and float(np.abs(moved - rest).max()) > 1e-4, values=values, moved=float(np.abs(moved - rest).max()))
    bpy.ops.wm.read_factory_settings(use_empty=True)   # Opening a file closes the port.
    check("a_new_file_closes_the_port", live.receiver() is None)
    live.unregister()


def live_holds_its_faces():
    """A renamed face stays driven and an object later given its old name is not (held by session id); a frame that
    cannot be put on stops Live with a reason and Go Live starts again (the timer's flag is reset)."""
    fresh()
    live.register()
    face = face_with_keys()
    port = free_port()
    live.start([face], port)
    face.name = "Face Renamed"
    stranger = face.copy()
    stranger.data = face.data.copy()
    stranger.name = "Face"
    bpy.context.scene.collection.objects.link(stranger)
    before = round(stranger.data.shape_keys.key_blocks["jawOpen"].value, 4)
    send(port, json.dumps({"jawOpen": 0.7}).encode())
    arrived(1)
    live._apply()
    driven = round(face.data.shape_keys.key_blocks["jawOpen"].value, 4)
    other = round(stranger.data.shape_keys.key_blocks["jawOpen"].value, 4)
    check("renamed_face_still_driven", driven == 0.7 and other == before, driven=driven, other=other, before=before)
    real = live._put

    def failing(*_args):   # A refusal with its own sentence (a Text), as Angelo's own errors are: no traceback.
        from angelo_agent.display_text import Text
        raise ValueError(Text("This face's keys cannot be written"))
    live._put = failing
    try:
        send(port, json.dumps({"jawOpen": 0.2}).encode())
        arrived(2)
        returned = live._apply()
    finally:
        live._put = real
    check("a_failing_frame_stops_live", returned is None and live.receiver() is None and not live._state["timer"]
          and "Live stopped" in live.error(), error=live.error())
    again = live.start([face], port)
    check("go_live_starts_again", again == "" and live.receiver() is not None and live._state["timer"], again=again)
    live.stop()


try:
    keys_follow_the_phone()
    live_holds_its_faces()
    the_board_follows_the_phone()
    report["success"] = all(report["checks"].values()) and bool(report["checks"])
except Exception:
    report["error"] = traceback.format_exc()
    traceback.print_exc()
finally:
    live.stop()
    (OUT / "results.json").write_text(json.dumps(report, indent=2, default=str))
failed = sorted(name for name, passed in report["checks"].items() if not passed)
print("FACE_LIVE failed checks:", json.dumps(failed))
assert report["success"], failed or report.get("error")
