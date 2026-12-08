# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live face capture without Blender (doc/angelo/face_expressions.rst, "Live"): the packet readers for each format a
face-tracking app sends, the receiver over a real UDP socket on loopback, and a recording turned into a take.

Packets are built here from each format's own layout, never from the reader's code: Live Link Face's (a version
byte, two length-prefixed names, the frame time, a count byte, big-endian floats), text pairs, JSON and OSC (VMC
protocol) messages and bundles.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import json
import socket
import struct
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
sys.path.insert(0, str(HERE))
import host_waits  # noqa: E402
from blender_stand_in import StandIn  # noqa: E402
from angelo_agent import face_rig_capture as capture, face_rig_spec as spec, face_rig_stream as stream  # noqa: E402

# Live Link Face's value order as the app's own recorded CSV columns list them (ARKit's, jaw and mouth Right first).
ORDER = ("EyeBlinkLeft EyeLookDownLeft EyeLookInLeft EyeLookOutLeft EyeLookUpLeft EyeSquintLeft EyeWideLeft "
         "EyeBlinkRight EyeLookDownRight EyeLookInRight EyeLookOutRight EyeLookUpRight EyeSquintRight EyeWideRight "
         "JawForward JawRight JawLeft JawOpen MouthClose MouthFunnel MouthPucker MouthRight MouthLeft MouthSmileLeft "
         "MouthSmileRight MouthFrownLeft MouthFrownRight MouthDimpleLeft MouthDimpleRight MouthStretchLeft "
         "MouthStretchRight MouthRollLower MouthRollUpper MouthShrugLower MouthShrugUpper MouthPressLeft "
         "MouthPressRight MouthLowerDownLeft MouthLowerDownRight MouthUpperUpLeft MouthUpperUpRight BrowDownLeft "
         "BrowDownRight BrowInnerUp BrowOuterUpLeft BrowOuterUpRight CheekPuff CheekSquintLeft CheekSquintRight "
         "NoseSneerLeft NoseSneerRight TongueOut HeadYaw HeadPitch HeadRoll LeftEyeYaw LeftEyePitch LeftEyeRoll "
         "RightEyeYaw RightEyePitch RightEyeRoll").split()


def live_link(values, device="iPhone", subject="Face"):
    """A Live Link Face packet: {column name: value}; unnamed columns are 0."""
    floats = [values.get(name, 0.0) for name in ORDER]
    head = struct.pack(">B", 6)
    for text in (device, subject):
        raw = text.encode("utf-8")
        head += struct.pack(">I", len(raw)) + raw
    head += struct.pack(">ifii", 120, 0.25, 60, 1)
    return head + struct.pack(">B", len(floats)) + struct.pack(">%df" % len(floats), *floats)


def osc_string(text):
    raw = text.encode("utf-8") + b"\0"
    return raw + b"\0" * (-len(raw) % 4)


def osc(address, *args):
    tags = "," + "".join("s" if isinstance(a, str) else "f" for a in args)
    body = b"".join(osc_string(a) if isinstance(a, str) else struct.pack(">f", a) for a in args)
    return osc_string(address) + osc_string(tags) + body


def bundle(*messages):
    return b"#bundle\0" + b"\0" * 8 + b"".join(struct.pack(">i", len(m)) + m for m in messages)


class Readers(unittest.TestCase):
    def test_live_link_face_names_every_shape_by_its_place(self):
        kind, values = stream.read_packet(live_link({"JawOpen": 0.6, "MouthRight": 0.3, "JawLeft": 0.2,
                                                     "TongueOut": 1.0, "HeadYaw": 0.9}))
        self.assertEqual(kind, "Live Link Face")
        self.assertEqual(len(values), 52)
        self.assertEqual(set(values), set(spec.SHAPES))   # Head and eye turns are not shapes.
        self.assertAlmostEqual(values["jawOpen"], 0.6, places=5)
        self.assertAlmostEqual(values["mouthRight"], 0.3, places=5)
        self.assertAlmostEqual(values["jawLeft"], 0.2, places=5)
        self.assertEqual(values["mouthLeft"], 0.0)
        self.assertEqual(values["tongueOut"], 1.0)

    def test_live_link_order_matches_arkit_names(self):
        self.assertEqual([spec.canonical(n) for n in ORDER[:52]], list(stream.LIVE_LINK))

    def test_text_pairs_in_percent_or_fractions(self):
        packet = b"mouthSmile_L-80|eyeBlink_R-100|jawOpen-5|=head#1.0,2.0,3.0|trackingStatus-1"
        kind, values = stream.read_packet(packet)
        self.assertEqual(kind, "text")
        self.assertEqual(values, {"mouthSmileLeft": 0.8, "eyeBlinkRight": 1.0, "jawOpen": 0.05})
        _kind, values = stream.read_packet(b"jawOpen=0.4|EyeBlinkLeft:0.25")
        self.assertEqual(values, {"jawOpen": 0.4, "eyeBlinkLeft": 0.25})

    def test_json_objects(self):
        kind, values = stream.read_packet(json.dumps({"blendshapes": {"JawOpen": 0.5, "cheekPuff": 2.0,
                                                                      "headYaw": 0.3}}).encode())
        self.assertEqual(kind, "JSON")
        self.assertEqual(values, {"jawOpen": 0.5, "cheekPuff": 1.0})

    def test_osc_messages_and_bundles(self):
        kind, values = stream.read_packet(bundle(osc("/VMC/Ext/Blend/Val", "JawOpen", 0.7),
                                                 osc("/VMC/Ext/Blend/Val", "eyeBlink_L", 0.2),
                                                 osc("/VMC/Ext/Blend/Apply")))
        self.assertEqual(kind, "OSC")
        self.assertAlmostEqual(values["jawOpen"], 0.7, places=5)
        self.assertAlmostEqual(values["eyeBlinkLeft"], 0.2, places=5)
        _kind, values = stream.read_packet(osc("/face/mouthPucker", 0.5))
        self.assertEqual(values, {"mouthPucker": 0.5})

    def test_unreadable_packets_are_never_guessed_at(self):
        for data in (b"", b"\x00\x01\x02", b"hello world", b"#bundle\0" + b"\0" * 8 + struct.pack(">i", 400),
                     b"{not json", json.dumps({"colour": 1}).encode(), live_link({})[:-3], b"\xff" * 70000):
            self.assertEqual(stream.read_packet(data), (None, None), data[:20])


class Receiving(unittest.TestCase):
    def test_a_real_socket_on_loopback(self):
        receiver = stream.Receiver(port=0, host="127.0.0.1")
        receiver.start()
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as phone:
                phone.sendto(live_link({"JawOpen": 0.25}), ("127.0.0.1", receiver.port))
                phone.sendto(b"garbage", ("127.0.0.1", receiver.port))
                phone.sendto(live_link({"JawOpen": 0.75}), ("127.0.0.1", receiver.port))
            host_waits.until(lambda: receiver.status()["packets"] >= 2, what="two face-tracking packets on loopback")
            frame, values = receiver.latest()
            state = receiver.status()
        finally:
            receiver.stop()
        self.assertEqual(frame, 2)
        self.assertAlmostEqual(values["jawOpen"], 0.75, places=5)
        self.assertEqual((state["packets"], state["unreadable"], state["format"], state["sender"]),
                         (2, 1, "Live Link Face", "127.0.0.1"))
        self.assertFalse(receiver.running)

    def test_a_port_in_use_is_refused(self):
        first = stream.Receiver(port=0, host="127.0.0.1")
        first.start()
        try:
            with self.assertRaises(OSError):
                stream.Receiver(port=first.port, host="127.0.0.1").start()
        finally:
            first.stop()

    def test_a_recording_becomes_a_take(self):
        receiver = stream.Receiver(port=0)
        receiver.accept(live_link({"JawOpen": 0.9}), now=0.0)   # Before the recording: not kept.
        receiver.record()
        for k in range(31):   # A second at 30 frames a second; blinks only from the tenth frame.
            values = {"JawOpen": k / 30.0}
            if k >= 10:
                values["EyeBlinkLeft"] = 1.0
            receiver.accept(json.dumps(values).encode(), now=10.0 + k / 30.0)
        receiver.accept(b"not a frame", now=12.0)
        self.assertTrue(receiver.status(now=11.0)["recording"])
        take = stream.take(receiver.stop_recording())
        self.assertFalse(receiver.status()["recording"])
        self.assertAlmostEqual(take.duration, 1.0, places=6)
        self.assertAlmostEqual(take.rate, 30.0, places=3)
        self.assertEqual(set(take.values), {"jawOpen", "eyeBlinkLeft"})
        self.assertAlmostEqual(float(take.values["jawOpen"][-1]), 1.0)
        self.assertEqual(float(take.values["eyeBlinkLeft"][0]), 1.0)   # Before it was sent: its first value.
        curves = capture.curves(take, 24.0, 5.0)
        frames, values = curves["jawOpen"]
        self.assertAlmostEqual(float(frames[0]), 5.0)
        self.assertAlmostEqual(float(frames[-1]), 29.0)
        self.assertAlmostEqual(float(values[-1]), 1.0, places=3)
        self.assertIsNone(stream.take([]))
        self.assertIsNone(stream.take([(1.0, {"jawOpen": 0.1}), (1.0, {"jawOpen": 0.2})]))


class LiveMenuAndCardSafetyTests(unittest.TestCase):
    """Live submenu, multi-scene Stop and Key, imported ARKit face eligibility, and card face switching."""

    def test_live_recording_survives_menu_repeated_start_and_uses_rpt_translation(self):
        with StandIn(("view3d_angelo_menu", "face_rig_live")) as modules:
            import bpy
            menu_mod = modules["view3d_angelo_menu"]
            live_mod = modules["face_rig_live"]
            setattr(bpy.types, "ANGELO_OT_face_card", object)
            setattr(bpy.types, "ANGELO_OT_face_live_record", object)

            receiver = stream.Receiver(port=0)
            self.assertTrue(receiver.record())
            for k in range(8):
                receiver.accept(json.dumps({"jawOpen": k / 7.0}).encode(), now=1.0 + k / 30.0)
            self.assertEqual(receiver.status()["recorded"], 8)
            live_mod._state.update(receiver=receiver, start_frame=12, scene_uid=7)

            # While recording, the Face submenu offers Stop and Key (action="STOP"), never Record (action="START").
            drawn_face = []

            class FakeLayout:
                operator_context = 'INVOKE_DEFAULT'

                def operator(self, idname, text="", translate=True):
                    props = SimpleNamespace()
                    drawn_face.append((idname, text, props))
                    return props

            face_menu = menu_mod.ANGELO_MT_view3d_face()
            face_menu.layout = FakeLayout()
            face_menu.draw(SimpleNamespace())
            rec_rows = [(text, props) for idname, text, props in drawn_face if idname == "angelo.face_live_record"]
            self.assertEqual(len(rec_rows), 1)
            self.assertEqual(rec_rows[0][0], "Stop and Key")
            self.assertEqual(rec_rows[0][1].action, "STOP")

            # Repeated Receiver.record() and angelo.face_live_record(action="START") preserve all 8 frames and use rpt_.
            self.assertFalse(receiver.record())
            reports = []
            rec_op = live_mod.ANGELO_OT_face_live_record()
            rec_op.action = "START"
            rec_op.report = lambda *args: reports.append(args)
            rec_ctx = SimpleNamespace(scene=SimpleNamespace(frame_current=99, session_uid=99))
            with mock.patch.object(live_mod, "rpt_", side_effect=lambda msg, **kw: f"[RPT]{msg}"):
                self.assertEqual(rec_op.execute(rec_ctx), {"FINISHED"})
            self.assertIn(({"INFO"}, "[RPT]Already recording live face capture"), reports)
            self.assertEqual(live_mod._state["start_frame"], 12)
            self.assertEqual(receiver.status()["recorded"], 8)

            # Calling face_rig_live.start() during active recording refuses cleanly and preserves the active take.
            fake_face = SimpleNamespace(type="MESH", data=SimpleNamespace(shape_keys=object()))
            err = live_mod.start.__wrapped__([fake_face], 11111) if hasattr(live_mod.start, "__wrapped__") else \
                live_mod.start([fake_face], 11111)
            self.assertTrue(err)
            self.assertIs(live_mod.receiver(), receiver)
            self.assertEqual(receiver.status()["recorded"], 8)

            take = stream.take(receiver.stop_recording())
            self.assertIsNotNone(take)
            self.assertEqual(len(take.times), 8)
            self.assertAlmostEqual(float(take.values["jawOpen"][-1]), 1.0, places=5)
            live_mod._state["receiver"] = None

    def test_two_successive_takes_stay_bound_to_live_scene_and_refuse_when_scene_gone(self):
        with StandIn(("face_rig_live", "face_rig_ops", "face_rig_card_live", "face_rig_blender",
                      "card_identity")) as modules:
            import bpy
            live_mod = modules["face_rig_live"]
            ops_mod = modules["face_rig_ops"]
            fb_mod = modules["face_rig_blender"]
            card_live_mod = modules["face_rig_card_live"]

            scene_24 = SimpleNamespace(session_uid=101, frame_current=10, frame_end=20,
                                       render=SimpleNamespace(fps=24, fps_base=1.0))
            scene_60 = SimpleNamespace(session_uid=202, frame_current=1, frame_end=10,
                                       render=SimpleNamespace(fps=60, fps_base=1.0))
            key_owner = SimpleNamespace(session_uid=303, id_type="KEY", as_pointer=lambda: 303)
            face_obj = SimpleNamespace(
                session_uid=404, type="MESH", name="Head", users_scene=(scene_24, scene_60),
                data=SimpleNamespace(shape_keys=key_owner),
            )
            bpy.data.scenes = [scene_24, scene_60]
            bpy.data.objects = [face_obj]
            bpy.data.shape_keys = [key_owner]

            # Launch Live through the real card_live.act -> face_rig_live.start path (only socket/timer stubbed).
            created = []

            def make_receiver(port):
                r = stream.Receiver(port=0)
                r.start = lambda: None
                r.stop = lambda: None
                created.append(r)
                return r

            card_stub = SimpleNamespace(port=11111, part_objects=lambda: [], _scene=lambda: scene_24)
            start_fn = live_mod.start.__wrapped__ if hasattr(live_mod.start, "__wrapped__") else live_mod.start
            with mock.patch.object(live_mod, "start", start_fn), \
                    mock.patch.object(card_live_mod.live, "start", start_fn), \
                    mock.patch.object(live_mod.stream, "Receiver", side_effect=make_receiver), \
                    mock.patch.object(ops_mod, "_paths", return_value=(key_owner, "KEY", {"jawOpen": "p"})), \
                    mock.patch.object(ops_mod, "_linked_action"), \
                    mock.patch.object(fb_mod, "check_writable"), \
                    mock.patch.object(bpy.app.timers, "register"):
                card_live_mod.act(card_stub, "live", None, face_obj, None)
            self.assertEqual(len(created), 1)
            receiver = created[0]
            self.assertEqual(live_mod._state["live_scene_uid"], 101)

            seen = []
            real_curves = live_mod.capture.curves

            def spy_curves(take, fps, start_frame, *args, **kwargs):
                seen.append((fps, start_frame))
                return real_curves(take, fps, start_frame, *args, **kwargs)

            def run_op(action, ctx_scene):
                op = live_mod.ANGELO_OT_face_live_record()
                op.action = action
                op.report = lambda *args: None
                with mock.patch.object(live_mod.capture, "curves", side_effect=spy_curves), \
                        mock.patch.object(ops_mod, "_linked_action"), \
                        mock.patch.object(ops_mod, "_write_curves", return_value=(1, 0, [])):
                    return op.execute(SimpleNamespace(scene=ctx_scene))

            # Take 1 triggered from the 60 fps window resolves scene_24 via real card_identity.find.
            self.assertEqual(run_op("START", scene_60), {"FINISHED"})
            for k in range(15):
                receiver.accept(json.dumps({"jawOpen": k / 14.0}).encode(), now=1.0 + k / 14.0)
            # If scene_24 is removed from bpy.data.scenes, Stop refuses BEFORE consuming the take.
            bpy.data.scenes = [scene_60]
            self.assertEqual(run_op("STOP", scene_60), {"CANCELLED"})
            self.assertTrue(receiver.status()["recording"])
            self.assertEqual(receiver.status()["recorded"], 15)
            # With scene_24 restored (Undo advances epoch), Take 1 keys at 24 fps, extends scene_24, clears scene_uid.
            bpy.data.scenes = [scene_24, scene_60]
            modules["card_identity"].stage_membership_changed()
            self.assertEqual(run_op("STOP", scene_60), {"FINISHED"})
            self.assertIsNone(live_mod._state["scene_uid"])
            self.assertEqual(seen[-1], (24.0, 10))
            self.assertEqual((scene_24.frame_end, scene_60.frame_end), (34, 10))

            # Take 2 from the 24 fps card resolves scene_24's new playhead (40) and 24 fps, never scene_60.
            scene_24.frame_current = 40
            self.assertEqual(run_op("START", scene_24), {"FINISHED"})
            for k in range(15):
                receiver.accept(json.dumps({"jawOpen": k / 14.0}).encode(), now=5.0 + k / 14.0)
            self.assertEqual(run_op("STOP", scene_24), {"FINISHED"})
            self.assertEqual(seen, [(24.0, 10), (24.0, 40)])
            self.assertEqual((scene_24.frame_end, scene_60.frame_end), (64, 10))

            # Two-arg start([face], port) fallback when face belongs only to scene_24 still keys onto scene_24.
            face_obj.users_scene = (scene_24,)
            scene_24.frame_current = 70
            with mock.patch.object(live_mod.stream, "Receiver", side_effect=make_receiver), \
                    mock.patch.object(ops_mod, "_paths", return_value=(key_owner, "KEY", {"jawOpen": "p"})), \
                    mock.patch.object(ops_mod, "_linked_action"), \
                    mock.patch.object(fb_mod, "check_writable"), \
                    mock.patch.object(bpy.app.timers, "register"):
                self.assertEqual(start_fn([face_obj], 11111), "")
            self.assertEqual(run_op("START", scene_60), {"FINISHED"})
            for k in range(15):
                created[-1].accept(json.dumps({"jawOpen": k / 14.0}).encode(), now=9.0 + k / 14.0)
            self.assertEqual(run_op("STOP", scene_60), {"FINISHED"})
            self.assertEqual(seen[-1], (24.0, 70))
            self.assertEqual((scene_24.frame_end, scene_60.frame_end), (94, 10))
            live_mod.stop()

    def test_face_card_go_live_tracks_parts_and_key_renames_and_rebinds_changed_parts(self):
        with StandIn(("face_rig_card", "face_rig_live")) as modules:
            card_mod = modules["face_rig_card"]
            live_mod = modules["face_rig_live"]
            live_mod._state["receiver"] = None

            def build_buttons(head, parts):
                drawn_buttons = []
                card = object.__new__(card_mod.FaceCard)
                card.error, card.confirm_find, card.large, card.port = "", False, None, 11111
                card._version, card.screen = 0, (0, 0, 0, 0)
                card.fold = SimpleNamespace(folded=False)
                card._face = lambda: head
                card._scene = lambda: SimpleNamespace()
                card.part_objects = lambda: list(parts)
                builder = SimpleNamespace(
                    y=0, s=1.0, pad=10, width=400,
                    icon=lambda *a, **k: None, paragraph=lambda *a, **k: None, gap=lambda *a, **k: None,
                    segmented=lambda *a, **k: None, notice=lambda *a, **k: None,
                    buttons=lambda items: drawn_buttons.extend(items),
                    collapse_button=lambda *a, **k: None, close_button=lambda *a, **k: None,
                )
                with mock.patch.object(card_mod.fb, "markers", return_value={}), \
                        mock.patch.object(card_mod.fb, "read_markers", return_value={}), \
                        mock.patch.object(card_mod.keep, "view_screen", return_value=(0, 0, 0, 0)), \
                        mock.patch.object(card_mod.kit, "Builder", return_value=builder):
                    ver = card.version()
                    card._build(None, 1.0, 800, None, folded=False)
                return ver, [action for action, *_ in drawn_buttons]

            # Unkeyed head + ARKit-keyed eye/mouth part shows Go Live.
            unkeyed_head = SimpleNamespace(type="MESH", name="Head", data=SimpleNamespace(shape_keys=None),
                                           get=lambda k, d=None: None)
            keyed_part = SimpleNamespace(
                type="MESH", name="MouthMesh",
                data=SimpleNamespace(shape_keys=SimpleNamespace(
                    key_blocks=[SimpleNamespace(name="Basis"), SimpleNamespace(name="jawOpen")],
                    get=lambda k, d=None: None,
                )),
                get=lambda k, d=None: None,
            )
            _, actions_with_part = build_buttons(unkeyed_head, [keyed_part])
            self.assertIn("live", actions_with_part)

            # Renaming a custom key to jawOpen invalidates version() and reveals Go Live.
            renamed_block = SimpleNamespace(name="CustomSmile")
            imported_head = SimpleNamespace(
                type="MESH", name="ImportedHead",
                data=SimpleNamespace(shape_keys=SimpleNamespace(
                    key_blocks=[SimpleNamespace(name="Basis"), renamed_block],
                    get=lambda k, d=None: None,
                )),
                get=lambda k, d=None: None,
            )
            v_before, actions_before = build_buttons(imported_head, [])
            self.assertNotIn("live", actions_before)
            renamed_block.name = "jawOpen"
            v_after, actions_after = build_buttons(imported_head, [])
            self.assertNotEqual(v_before, v_after)
            self.assertIn("live", actions_after)

            # Same head + changed parts: refuses while Live is active; replaces idle card; unfolds & refreshes same set.
            scene_a = SimpleNamespace(name="SceneA")
            face_a = SimpleNamespace(type="MESH", name="FaceA", session_uid=1)
            face_b = SimpleNamespace(type="MESH", name="FaceB", session_uid=2)
            part_1 = SimpleNamespace(type="MESH", name="Eye.L", session_uid=11)
            part_2 = SimpleNamespace(type="MESH", name="Teeth", session_uid=12)
            toggled, refreshed, closed, requested, reports = [], [], [], [], []
            fold_a = SimpleNamespace(folded=False, toggle=lambda: toggled.append(True))
            active_a = SimpleNamespace(_face=lambda: face_a, _scene=lambda: scene_a,
                                       part_objects=lambda: [part_1], fold=fold_a, _version=0)
            host_stub = SimpleNamespace(
                is_active=lambda kind: True, active_card=lambda: active_a,
                refresh=lambda kind: refreshed.append(kind), close=lambda how: closed.append(how),
                request=lambda c, scope=None: requested.append((c, scope)), pump=lambda fn: None,
            )

            def run_launcher(selected_face, selected_parts, active_override=None, selected_override=None):
                active = active_override if active_override is not None else selected_face
                selected = selected_override if selected_override is not None else [selected_face, *selected_parts]
                scope = SimpleNamespace(scene=scene_a, active=lambda: active,
                                        selected=lambda: selected, take=lambda objs: None)
                scene_stub = SimpleNamespace(resolve=lambda ctx: scope, Refused=RuntimeError)
                with mock.patch.dict(sys.modules, {"angelo_agent.card_host": host_stub,
                                                   "angelo_agent.card_scene": scene_stub}), \
                        mock.patch.object(card_mod.fb, "face_of_object", return_value=selected_face), \
                        mock.patch.object(card_mod, "FaceCard", side_effect=lambda f, p: ("FaceCard", f, list(p))):
                    op = card_mod.ANGELO_OT_face_card()
                    op.report = lambda *args: reports.append(args)
                    return op.execute(SimpleNamespace())

            # Same head & same parts (even unfolded): refreshes & bumps version without recreating.
            self.assertEqual(run_launcher(face_a, [part_1]), {"FINISHED"})
            self.assertEqual((active_a._version, refreshed, closed, requested), (1, ["face_expressions"], [], []))

            # Relaunching from a marker-only selection on the same head preserves bound parts ([part_1]).
            eye_marker = SimpleNamespace(type="EMPTY", name="Face_eye_L", parent=face_a,
                                         get=lambda k, d=None: "eye_left" if k == card_mod.fb.TAG else d)
            self.assertEqual(run_launcher(face_a, [], active_override=eye_marker, selected_override=[eye_marker]),
                             {"FINISHED"})
            self.assertEqual((active_a._version, closed, requested), (2, [], []))

            # Head + Shift-selected marker (explicitly deselecting part_1) rebinds idle card to head alone ([]).
            self.assertEqual(run_launcher(face_a, [], active_override=eye_marker,
                                          selected_override=[face_a, eye_marker]), {"FINISHED"})
            self.assertEqual(closed, ["replaced"])
            self.assertEqual(requested[-1][0], ("FaceCard", face_a, []))
            closed.clear()
            requested.clear()

            # Same head + different parts while Live is active: refuses and keeps active receiver/card.
            live_mod._state["receiver"] = stream.Receiver(port=0)
            self.assertEqual(run_launcher(face_a, [part_2]), {"CANCELLED"})
            self.assertEqual((closed, requested), ([], []))
            self.assertTrue(any("FaceA" in msg for _, msg in reports), reports)

            # Same head + different parts while Live is idle: replaces card with new parts.
            live_mod._state["receiver"] = None
            self.assertEqual(run_launcher(face_a, [part_2]), {"FINISHED"})
            self.assertEqual(closed, ["replaced"])
            self.assertEqual(requested[-1][0], ("FaceCard", face_a, [part_2]))

            # Different head while Live is idle: replaces card with FaceB.
            self.assertEqual(run_launcher(face_b, []), {"FINISHED"})
            self.assertEqual(requested[-1][0], ("FaceCard", face_b, []))


if __name__ == "__main__":
    unittest.main()
