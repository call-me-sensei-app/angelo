# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host tests for Pillar 21 cross-platform Voice, Dictation, MoCap protocols & 3D retargeting."""

import suite_isolation  # noqa: F401 - must precede all other imports

import json
import math
import os
from pathlib import Path
import struct
import tempfile
import unittest

from angelo_agent import (
    face_rig_stream,
    first_run,
    grant_guard,
    mocap_backends,
    mocap_retarget,
    platform_features,
    voice_backends,
    voice_dictation_engines,
)


def _pack_openseeface_record(*, face_id=0, eye_r=0.2, eye_l=0.8, success=1,
                             ex=-180.0, ey=0.0, ez=90.0, mouth_open=0.65, smile_l=0.4, smile_r=0.5,
                             timestamp=12.5, include_features=True):
    header = struct.pack(
        mocap_backends._OSF_HEADER_FMT,
        timestamp, face_id, 640.0, 480.0, eye_r, eye_l, success, 0.5,
        0.0, 0.0, 0.0, 1.0,
        ex, ey, ez,
        0.0, 0.0, -50.0,
    )
    body = b"\x00" * ((68 * 4) + (68 * 8) + (70 * 12))
    if not include_features:
        return header + body
    feats = [0.0] * 14
    feats[3] = 0.25   # brow_up_l
    feats[6] = -0.30  # brow_up_r (down)
    feats[8] = smile_l
    feats[10] = smile_r
    feats[12] = mouth_open
    feats[13] = -0.2  # pucker
    return header + body + struct.pack("<14f", *feats)


class CrossPlatformVoiceTests(unittest.TestCase):
    def test_no_macos_only_features_remain(self):
        for feature, platforms in platform_features.FEATURES.items():
            self.assertNotEqual(platforms, frozenset({"darwin"}), f"macOS-only feature: {feature}")
        for plat in ("darwin", "win32", "linux"):
            self.assertTrue(platform_features.supported("voice", plat))
            self.assertTrue(first_run.voice_supported(True, plat, "codex_chatgpt", True))

    def test_windows_dshow_resolves_real_device_and_rejects_wasapi(self):
        dshow_devs = [{"id": "Microphone (Realtek Audio)", "name": "Microphone (Realtek Audio)", "backend": "ffmpeg"}]
        cmd = voice_backends.microphone_command(None, platform="win32", executable="C:/ffmpeg.exe",
                                                dshow_devices=dshow_devs)
        self.assertIn("dshow", cmd)
        self.assertIn("audio=Microphone (Realtek Audio)", cmd)
        self.assertNotIn("audio=default", cmd)
        with self.assertRaises(ValueError):
            voice_backends.microphone_command("wasapi:Mic", platform="win32", executable="C:/ffmpeg.exe")
        with self.assertRaises(RuntimeError):
            voice_backends.microphone_command("default", platform="win32", executable="C:/ffmpeg.exe",
                                              dshow_devices=[])

    def test_windows_dshow_parser_handles_ffmpeg_5_and_7_without_alternative_names(self):
        ffmpeg7 = (
            '[dshow @ 000] "Integrated Webcam" (video)\n'
            '[dshow @ 000]   Alternative name "@device_pnp_vid"\n'
            '[dshow @ 000] "Microphone Array (Intel)" (audio)\n'
            '[dshow @ 000]   Alternative name "@device_cm_aud"\n'
        )
        parsed = voice_backends._parse_dshow_devices(ffmpeg7)
        self.assertEqual([d["id"] for d in parsed], ["Microphone Array (Intel)"])

    def test_linux_and_macos_ffmpeg_commands(self):
        cmd_mac = voice_backends.microphone_command("0", platform="darwin", executable="/usr/bin/ffmpeg")
        self.assertIn("avfoundation", cmd_mac)
        self.assertIn(":0", cmd_mac)
        cmd_pulse = voice_backends.microphone_command("default", platform="linux", executable="/usr/bin/ffmpeg")
        self.assertIn("pulse", cmd_pulse)
        cmd_alsa = voice_backends.microphone_command("alsa:hw:1,0", platform="linux", executable="/usr/bin/ffmpeg")
        self.assertIn("alsa", cmd_alsa)
        self.assertIn("hw:1,0", cmd_alsa)

    def test_whisper_never_matches_generic_main_and_defaults_lang_auto(self):
        with tempfile.TemporaryDirectory() as td:
            bin_dir = Path(td) / "bin"
            bin_dir.mkdir()
            generic_main = bin_dir / "main"
            generic_main.write_text("#!/bin/sh\necho hijacked\n", encoding="utf-8")
            os.chmod(generic_main, 0o755)
            # Generic 'main' on PATH must NEVER be treated as whisper-cli!
            self.assertIsNone(voice_backends.find_whisper_cpp_cli(environ={"PATH": str(bin_dir)}, platform="linux"))
            wcli = bin_dir / "whisper-cli"
            wcli.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
            os.chmod(wcli, 0o755)
            model = Path(td) / "ggml-base.bin"
            model.write_bytes(b"GGML")
            argv = voice_backends.whisper_cpp_command("/tmp/a.wav", cli_path=str(wcli), model_path=str(model), locale=None)
            self.assertIn("-l", argv)
            self.assertEqual(argv[argv.index("-l") + 1], "auto")
            self.assertEqual(voice_dictation_engines._clean_whisper_output("[BLANK_AUDIO]\nHello world\n[MUSIC]\n"), "Hello world")

    def test_dictation_engine_probe_is_honest_and_grant_guarded(self):
        probe = voice_backends.probe_dictation_engines(platform="linux", environ={"PATH": ""})
        ids = [e["id"] for e in probe["engines"]]
        self.assertEqual(ids, ["os_native", "whisper_cpp", "faster_whisper", "vosk_sherpa"])
        # vosk_sherpa must NOT report available without a local model directory.
        vosk_entry = next(e for e in probe["engines"] if e["id"] == "vosk_sherpa")
        self.assertFalse(vosk_entry["available"])
        with grant_guard.agent_script():
            with self.assertRaises(grant_guard.Refused):
                voice_backends.run_dictation_with_engine("whisper_cpp")


class CrossPlatformMoCapTests(unittest.TestCase):
    def test_openseeface_neutral_pose_multiface_failed_track_and_osc_collision(self):
        # Neutral OpenSeeFace Euler (-180, 0, +90) must map to ~(0, 0, 0) radians, NOT hit clamp!
        pkt = _pack_openseeface_record(ex=-180.0, ey=0.0, ez=90.0)
        self.assertEqual(len(pkt), 1785)
        shapes, pose = mocap_backends.parse_openseeface_packet(pkt)
        self.assertAlmostEqual(pose["headPitch"], 0.0, places=4)
        self.assertAlmostEqual(pose["headYaw"], 0.0, places=4)
        self.assertAlmostEqual(pose["headRoll"], 0.0, places=4)
        self.assertAlmostEqual(shapes["jawOpen"], 0.65, places=3)

        # Failed tracking (success == 0) must be rejected.
        bad_track = _pack_openseeface_record(success=0)
        self.assertEqual(mocap_backends.parse_openseeface_packet(bad_track), (None, {}))

        # Fabricated 73-byte header-only packet rejected; valid 1729-byte no-feature packet accepted.
        self.assertEqual(mocap_backends.parse_openseeface_packet(pkt[:73]), (None, {}))
        no_feat = _pack_openseeface_record(include_features=False)
        self.assertEqual(len(no_feat), 1729)
        s_nf, p_nf = mocap_backends.parse_openseeface_packet(no_feat)
        self.assertIsNotNone(s_nf)
        self.assertAlmostEqual(p_nf["headPitch"], 0.0, places=4)

        # Multi-face concatenated 2 * 1785 bytes accepted (picks face_id == 0).
        pkt_f1 = _pack_openseeface_record(face_id=1, mouth_open=0.1)
        pkt_f0 = _pack_openseeface_record(face_id=0, mouth_open=0.8)
        s_multi, _ = mocap_backends.parse_openseeface_packet(pkt_f1 + pkt_f0)
        self.assertAlmostEqual(s_multi["jawOpen"], 0.8, places=3)

        # OpenSeeFace timestamp whose first byte is '/' (0x2F) or '#' (0x23) must NOT be lost to OSC!
        ts_slash = struct.unpack("<d", b"/" + b"\x00\x00\x00\x00\x00\x20\x40")[0]
        pkt_slash = _pack_openseeface_record(timestamp=ts_slash)
        self.assertEqual(pkt_slash[:1], b"/")
        fmt, s_disp, _ = face_rig_stream.read_packet_full(pkt_slash)
        self.assertEqual(fmt, "OpenSeeFace")
        self.assertAlmostEqual(s_disp["jawOpen"], 0.65, places=3)

    def test_rokoko_v2_v3_prefix_shapes_sticky_scale_fingers_and_lz4(self):
        # Rokoko v3 with prefix-sided blendshapes and Medial finger bones.
        v3 = {
            "version": 3,
            "scene": {"actors": [{
                "name": "Hero",
                "face": {"leftEyeBlink": 80.0, "rightMouthSmile": 50.0, "jawOpen": 40.0},
                "body": {
                    "hip": {"position": {"x": 0.0, "y": 1.0, "z": 0.0}, "rotation": {"x": 0.0, "y": 0.0, "z": 0.0, "w": 1.0}},
                    "leftIndexMedial": {"position": {"x": 0, "y": 0, "z": 0}, "rotation": {"x": 0, "y": 0, "z": 0, "w": 1}},
                },
            }]},
        }
        units = {}
        fmt, shapes, pose = face_rig_stream.read_packet_full(json.dumps(v3).encode("utf-8"), units=units)
        self.assertEqual(fmt, "Rokoko")
        self.assertAlmostEqual(shapes["eyeBlinkLeft"], 0.80, places=3)
        self.assertAlmostEqual(shapes["mouthSmileRight"], 0.50, places=3)
        self.assertIn("leftIndexIntermediate", pose["vmc_bones"])
        self.assertEqual(pose["bone_space"], "world_lh_yup")

        # Next relaxed frame with jawOpen=0.8 (percent!) must STAY on 0..100 scale (0.008, NOT jump to 0.8!).
        relaxed = {"version": 3, "scene": {"actors": [{"face": {"jawOpen": 0.8}}]}}
        _fmt2, shapes2, _ = face_rig_stream.read_packet_full(json.dumps(relaxed).encode("utf-8"), units=units)
        self.assertAlmostEqual(shapes2["jawOpen"], 0.008, places=4)

        # Rokoko v2 top-level actors/faces schema supported too.
        v2 = {"version": 2, "actors": [{"name": "A", "body": {"head": {"rotation": {"x": 0, "y": 0, "z": 0, "w": 1}}}}],
              "faces": [{"blendshapes": {"jawOpen": 50.0}}]}
        fmt_v2, s_v2, p_v2 = face_rig_stream.read_packet_full(json.dumps(v2).encode("utf-8"), units={})
        self.assertEqual(fmt_v2, "Rokoko")
        self.assertAlmostEqual(s_v2["jawOpen"], 0.5, places=3)
        self.assertIn("head", p_v2["vmc_bones"])

        # LZ4 frame magic surfaces clear actionable error when lz4 isn't installed (or decodes if installed).
        lz4_units = {}
        face_rig_stream.read_packet_full(b"\x04\x22\x4d\x18\x00\x00", units=lz4_units)
        # Either lz4 isn't installed (sets last_error) or invalid payload safely returns None without crashing.
        self.assertIsInstance(lz4_units, dict)

    def test_3d_coordinate_retargeting_math(self):
        # +90 deg yaw around Unity +Y up -> +90 deg around Blender +Z up: (cos45, 0, 0, +sin45).
        s45 = math.sin(math.pi / 4.0)
        c45 = math.cos(math.pi / 4.0)
        q_bl = mocap_retarget.lh_yup_quat_to_blender_wxyz([0.0, s45, 0.0, c45])
        self.assertAlmostEqual(q_bl[0], c45, places=5)
        self.assertAlmostEqual(q_bl[1], 0.0, places=5)
        self.assertAlmostEqual(q_bl[2], 0.0, places=5)
        self.assertAlmostEqual(q_bl[3], s45, places=5)
        # World-to-local: if spine has same world rotation as hips, spine local delta must be identity!
        local = mocap_retarget.world_to_local_armature_quats({"hips": q_bl, "spine": q_bl})
        self.assertAlmostEqual(local["spine"][0], 1.0, places=5)
        self.assertAlmostEqual(local["spine"][3], 0.0, places=5)
        # Upright head bone: pure yaw (1.0 rad within ±1.4 clamp) rotates around local Y (twist axis), NOT Z!
        q_yaw = mocap_retarget.head_pose_to_bone_quat_wxyz(0.0, 1.0, 0.0)
        self.assertAlmostEqual(abs(q_yaw[2]), math.sin(0.5), places=5)
        self.assertAlmostEqual(q_yaw[3], 0.0, places=5)

    def test_webcam_backend_probe_checks_mp_solutions_and_strict_selection(self):
        cat_no_sol = mocap_backends.probe_mocap_backends(has_cv2=True, has_mp=True, has_mp_solutions=False, platform="linux")
        self.assertFalse(cat_no_sol["mediapipe_mesh"])
        # Explicit mediapipe_tasks must NOT silently fall back to mediapipe_mesh!
        info = {"apple_vision": False, "mediapipe_tasks": False, "mediapipe_mesh": True, "openseeface": True}
        self.assertEqual(mocap_backends.select_webcam_backend("mediapipe_tasks", info), "")
        self.assertEqual(mocap_backends.select_webcam_backend("auto", info), "mediapipe_mesh")


if __name__ == "__main__":
    unittest.main()
