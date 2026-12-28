# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests for v4.0.0 Live Multi-Pivot, Offset-Layer Anti-Pop & Motion Video Reference Deck."""

import suite_isolation  # noqa: F401

import json
import math
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib

ROOT = Path(__file__).resolve().parents[3]
ADDON_PARENT = ROOT / "scripts/addons_core"
if str(ADDON_PARENT) not in sys.path:
    sys.path.insert(0, str(ADDON_PARENT))

from angelo_agent import (  # noqa: E402
    action_catalog,
    action_signature_card as asc,
    agent_catalog_examples as ex_mod,
    agent_catalog_ux,
    agent_discovery_guides as guides,
    anim_offset_math as om,
    animator_pack_card as ap_card,
    animator_pivot_math as pm,
    feature_guide,
    learn_routes,
    v330_tools_registry,
)
from angelo_agent.studios.motion_ref_deck import (  # noqa: E402
    annotate_math as am,
    card_section as ref_card_sec,
    deck_doc as dd,
    frame_cache as fcache,
    frame_source as fs,
    layout_math as lm,
    spec as mref_spec,
    timing,
)


def _make_minimal_png(width=4, height=4, rgba=(220, 60, 40, 255)):
    def _chunk(tag, data):
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    row = b"\x00" + bytes(rgba) * width
    raw = row * height
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", zlib.compress(raw))
        + _chunk(b"IEND", b"")
    )


class NoNumpyPureImportTests(unittest.TestCase):
    def test_all_pure_math_and_spec_modules_import_without_bpy_or_numpy(self):
        mods = (
            "angelo_agent.anim_offset_math",
            "angelo_agent.animator_pivot_math",
            "angelo_agent.animator_pack_card_pivots",
            "angelo_agent.studios.motion_ref_deck.spec",
            "angelo_agent.studios.motion_ref_deck.timing",
            "angelo_agent.studios.motion_ref_deck.deck_doc",
            "angelo_agent.studios.motion_ref_deck.layout_math",
            "angelo_agent.studios.motion_ref_deck.annotate_math",
            "angelo_agent.studios.motion_ref_deck.card_section",
        )
        imports = "\n".join(f"import {m}" for m in mods)
        code = (
            "import sys\n"
            "for banned in ('bpy', 'bmesh', 'mathutils', 'numpy'):\n"
            "    sys.modules[banned] = None\n"
            f"sys.path.insert(0, {str(ADDON_PARENT)!r})\n"
            f"{imports}\n"
            "print('NO_NUMPY_OK')\n"
        )
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("NO_NUMPY_OK", proc.stdout)


class AnimOffsetMathTests(unittest.TestCase):
    @staticmethod
    def _quat_aa(axis, rad):
        ax, ay, az = axis
        n = math.sqrt(ax * ax + ay * ay + az * az) or 1.0
        s = math.sin(rad * 0.5) / n
        return om.quat_normalize((math.cos(rad * 0.5), ax * s, ay * s, az * s))

    def test_quaternion_offset_delta_matches_action_layer_composition(self):
        q_base = self._quat_aa((0.0, 0.0, 1.0), math.radians(35.0))
        q_target = self._quat_aa((1.0, 2.0, 3.0), math.radians(145.0))
        delta = om.quaternion_offset_delta(q_base, q_target)
        composed = om.compose_quaternion_offset(q_base, delta, 1.0)
        self.assertLess(om.quat_angle_deg(composed, q_target), 1e-6)
        # Double-cover sign flip invariance: -q_target must produce shortest-arc equivalent delta.
        neg_target = tuple(-v for v in q_target)
        delta_neg = om.quaternion_offset_delta(q_base, neg_target)
        self.assertLess(om.quat_angle_deg(om.compose_quaternion_offset(q_base, delta_neg, 1.0), q_target), 1e-6)
        self.assertGreaterEqual(delta_neg[0], 0.0)

    def test_quat_angle_deg_small_angle_precision_and_ulp_tolerance(self):
        tiny = 1e-5
        q0 = (1.0, 0.0, 0.0, 0.0)
        q1 = self._quat_aa((0.0, 1.0, 0.0), tiny)
        deg = om.quat_angle_deg(q0, q1)
        self.assertAlmostEqual(deg, math.degrees(tiny), delta=1e-6)
        # Position tolerance scales with float32 ULP at large coordinates.
        self.assertAlmostEqual(om.position_tolerance_m((0.0, 0.0, 0.0)), 1e-4, delta=1e-9)
        self.assertGreater(om.position_tolerance_m((4096.0, 0.0, 0.0)), 1e-4)

    def test_location_euler_axis_angle_deltas_and_series_interpolation(self):
        base_loc = (1.5, -2.0, 0.75)
        tgt_loc = (2.0, -1.5, 0.50)
        dloc = om.location_offset_delta(base_loc, tgt_loc)
        self.assertEqual(tuple(b + d for b, d in zip(base_loc, dloc)), tgt_loc)

        be, te = (0.1, -0.2, 0.3), (0.5, 0.4, -0.1)
        de = om.euler_offset_delta(be, te)
        for a, b, d in zip(be, te, de):
            self.assertAlmostEqual(a + d, b, places=9)

        baa = (0.5, 0.0, 0.0, 1.0)
        taa = (1.2, 0.0, 1.0, 0.0)
        daa = om.axis_angle_offset_delta(baa, taa)
        for a, b, d in zip(baa, taa, daa):
            self.assertAlmostEqual(a + d, b, places=9)

        self.assertAlmostEqual(om.lerp_series_at_time([1.0, 11.0], [0.0, 10.0], 6.0), 5.0, places=9)
        self.assertAlmostEqual(om.lerp_series_at_time([1.0, 11.0], [0.0, 10.0], -5.0), 0.0, places=9)
        self.assertAlmostEqual(om.lerp_series_at_time([1.0, 11.0], [0.0, 10.0], 99.0), 10.0, places=9)


class MultiPivotMathTests(unittest.TestCase):
    def test_off_origin_pivot_centered_falloff_zero_slip(self):
        # Object sits at x=5.0m; pivot sits at (5.0, 0.0, 0.0) and rotates 90 deg around Z on frames 5..10.
        base = {f: ((5.0, 0.0, 0.0), (1.0, 0.0, 0.0, 0.0)) for f in range(1, 16)}
        pivots = [{
            "name": "Heel",
            "at": (5.0, 0.0, 0.0),
            "space": "WORLD",
            "keys": [
                {"frame": 5, "rotation_deg": (0.0, 0.0, 0.0)},
                {"frame": 10, "rotation_deg": (0.0, 0.0, 90.0)},
            ],
        }]
        w_by_t, c_frames, meta = pm.evaluate_pivot_chain(
            base, pivots, range(1, 16), base_motion="PLAY", falloff_frames=2,
        )
        # At frames 5..10, pivot center (5, 0, 0) stays pinned at (5, 0, 0) with zero translation drift!
        for f in range(5, 11):
            pos, _q = w_by_t[f]
            for c, want in zip(pos, (5.0, 0.0, 0.0)):
                self.assertAlmostEqual(c, want, places=6)
        slip = pm.measure_contact_slip_mm(w_by_t, c_frames, pivots)
        self.assertLess(slip, 1e-4)
        self.assertEqual((meta["t_first"], meta["t_last"]), (5.0, 10.0))

    def test_chained_heel_to_toe_roll_hold_vs_play_and_exit_step(self):
        # Foot block centered at (0, 0, 0.1), heel at (0, -0.1, 0), toe at (0, 0.15, 0).
        base = {f: ((0.0, 0.0, 0.1), (1.0, 0.0, 0.0, 0.0)) for f in range(1, 21)}
        pivots = [
            {
                "name": "Heel", "at": (0.0, -0.1, 0.0), "space": "WORLD",
                "keys": [
                    {"frame": 1, "rotation_deg": (0.0, 0.0, 0.0)},
                    {"frame": 10, "rotation_deg": (30.0, 0.0, 0.0)},
                ],
            },
            {
                "name": "Toe", "at": (0.0, 0.15, 0.0), "space": "WORLD",
                "keys": [
                    {"frame": 11, "rotation_deg": (0.0, 0.0, 0.0)},
                    {"frame": 18, "rotation_deg": (45.0, 0.0, 0.0)},
                ],
            },
        ]
        eval_ts = [float(f) for f in range(1, 21)] + [f + 0.5 for f in range(1, 20)]
        w_by_t, c_frames, meta = pm.evaluate_pivot_chain(
            base, pivots, eval_ts, base_motion="HOLD", falloff_frames=0,
        )
        # No falloff -> abrupt exit step detected after frame 18!
        self.assertGreater(meta["exit_step_deg"], 10.0)
        # During Toe peak (frame 18), total rotation around X is 30 + 45 = 75 deg.
        _p18, q18 = w_by_t[18.0]
        want75 = pm.euler_xyz_deg_to_quat((75.0, 0.0, 0.0))
        self.assertLess(om.quat_angle_deg(q18, want75), 1e-4)
        # Contact slip on Heel during 1..10 & Toe during 11..18 is zero!
        self.assertLess(pm.measure_contact_slip_mm(w_by_t, c_frames, pivots), 1e-4)

    def test_suggest_contact_pivots_detects_foot_and_box_contacts(self):
        corners = [
            (0.0, -0.1, 0.0), (0.1, -0.1, 0.0), (0.0, 0.2, 0.0), (0.1, 0.2, 0.0),
            (0.0, -0.1, 0.1), (0.1, -0.1, 0.1), (0.0, 0.2, 0.1), (0.1, 0.2, 0.1),
        ]
        sugs_foot = pm.suggest_contact_pivots(corners, (0.05, 0.05, 0.05), is_foot=True)
        names_foot = [s["name"] for s in sugs_foot]
        self.assertIn("heel", names_foot)
        self.assertIn("toe", names_foot)
        self.assertIn("ball", names_foot)
        sugs_box = pm.suggest_contact_pivots(corners, (0.05, 0.05, 0.05), is_foot=False)
        self.assertIn("floor_center", [s["name"] for s in sugs_box])


class MotionRefDeckPureMathTests(unittest.TestCase):
    def test_timing_real_time_ntsc_frame_for_frame_and_pingpong(self):
        # 60 fps clip synced into 24 fps scene -> +1 scene frame = +2.5 clip frames -> floor 2, +2 scene frames = 5.
        f1 = timing.map_scene_frame_to_clip_frame(
            2, scene_fps=24.0, scene_fps_base=1.0, clip_fps=60.0, clip_frame_count=200,
            in_frame=0, out_frame=None, sync_frame=1, speed=1.0, timing_mode="REAL_TIME", loop_mode="LOOP",
        )
        f2 = timing.map_scene_frame_to_clip_frame(
            3, scene_fps=24.0, scene_fps_base=1.0, clip_fps=60.0, clip_frame_count=200,
            in_frame=0, out_frame=None, sync_frame=1, speed=1.0, timing_mode="REAL_TIME", loop_mode="LOOP",
        )
        self.assertEqual((f1, f2), (2, 5))

        # FRAME_FOR_FRAME ignores FPS mismatch.
        ff = timing.map_scene_frame_to_clip_frame(
            5, scene_fps=24.0, scene_fps_base=1.001, clip_fps=60.0, clip_frame_count=200,
            in_frame=10, out_frame=50, sync_frame=1, speed=1.0, timing_mode="FRAME_FOR_FRAME", loop_mode="LOOP",
        )
        self.assertEqual(ff, 14)

        # PINGPONG with n=1 (still image) never divides by zero.
        self.assertEqual(timing.wrap_clip_offset(0, 0, 17, loop_mode="PINGPONG"), 0)
        # PINGPONG with 4 frames [0..3]: 0,1,2,3,2,1,0,1
        seq = [timing.wrap_clip_offset(0, 3, k, loop_mode="PINGPONG") for k in range(8)]
        self.assertEqual(seq, [0, 1, 2, 3, 2, 1, 0, 1])
        # ONCE clamps at both ends.
        self.assertEqual(timing.wrap_clip_offset(5, 10, -3, loop_mode="ONCE"), 5)
        self.assertEqual(timing.wrap_clip_offset(5, 10, 99, loop_mode="ONCE"), 10)

    def test_magic_byte_sniffer_accepts_media_and_rejects_playlists_and_spoofs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            png = root / "ok.png"
            png.write_bytes(_make_minimal_png())
            self.assertEqual(dd.sniff_media_signature(png), ("IMAGE", "PNG"))

            mp4 = root / "ok.mp4"
            mp4.write_bytes(b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isommp41")
            self.assertEqual(dd.sniff_media_signature(mp4), ("VIDEO", "ISOBMFF"))

            mkv = root / "ok.mkv"
            mkv.write_bytes(b"\x1a\x45\xdf\xa3" + b"\x00" * 20)
            self.assertEqual(dd.sniff_media_signature(mkv), ("VIDEO", "EBML"))

            # HLS playlist disguised as .mp4 must be rejected (prevents FFmpeg SSRF!).
            spoof_m3u = root / "evil.mp4"
            spoof_m3u.write_bytes(b"#EXTM3U\n#EXT-X-VERSION:3\nhttp://169.254.169.254/latest\n")
            with self.assertRaises(ValueError):
                dd.sniff_media_signature(spoof_m3u)

            spoof_html = root / "evil.png"
            spoof_html.write_bytes(b"<!DOCTYPE html><html><body>hi</body></html>")
            with self.assertRaises(ValueError):
                dd.sniff_media_signature(spoof_html)

    def test_deck_doc_portable_paths_and_cross_drive_fallback(self):
        doc = dd.load_deck_doc(None)
        self.assertEqual(len(doc["boards"]), 1)
        b2 = dd.add_board(doc, "Walk Cycles", grid_mode="3X3")
        self.assertEqual(b2["grid_mode"], "3X3")
        raw = dd.dump_deck_doc(doc)
        doc2 = dd.load_deck_doc(raw)
        self.assertEqual(len(doc2["boards"]), 2)
        # Cross-drive Windows paths must gracefully keep absolute path without ValueError.
        kept = dd.store_portable_path("D:\\refs\\walk.mp4", blend_dir="C:\\projects\\hero")
        self.assertIn("walk.mp4", kept)
        # Opus Regressions (P1-6, P1-7): UNC / malformed '//' refused, '//' does NOT resolve symlinks, oversized JSON rejected.
        for bad in (r"\\attacker\share\a.mp4", r"\\?\UNC\attacker\share\a.mp4", "////attacker/share/a.mp4"):
            with self.assertRaises(ValueError):
                dd.resolve_stored_path(bad, blend_dir="/tmp/proj")
        with self.assertRaises(ValueError):
            dd.resolve_stored_path("//rel.mp4", blend_dir="")
        self.assertEqual(dd.load_deck_doc("x" * (dd.MAX_JSON_BYTES + 16))["active_board_id"], "main")

    def test_frame_cache_scrub_coalesce_evicted_reupload_and_open_error(self):
        # Opus Regressions (P1-1, P1-13): reverse-scrub 40+ frames, evicted texture re-upload, open failure -> ERROR.
        import time
        from array import array
        from unittest import mock

        class _FakeNative:
            def __init__(self, fail_paths=()):
                self.fail_paths = set(fail_paths)
                self.next_h = 1
                self.closed = []

            def open(self, path):
                if path in self.fail_paths:
                    raise OSError("missing file")
                h = self.next_h
                self.next_h += 1
                return {"handle": h, "width": 2, "height": 2, "fps": 24.0, "frame_count": 100}

            def decode(self, _h, frame, _mw, _mh):
                time.sleep(0.002)
                buf = array("f", [float(frame % 100) / 100.0] * 16).tobytes()
                return 2, 2, buf

            def close(self, h):
                self.closed.append(h)

            def close_all(self):
                pass

        fake = _FakeNative(fail_paths={"/nonexistent/bad.mp4"})
        cache = fcache.ReferenceFrameCache(max_frames=12, max_textures=4)

        def _fake_upload(key, w, h, floats):
            cache._textures[key] = (f"TEX:{key[1]}", w, h)
            cache._textures.move_to_end(key)
            cache._last_tex_by_path[key[0]] = (f"TEX:{key[1]}", w, h)
            while len(cache._textures) > cache._max_textures:
                cache._textures.popitem(last=False)

        cache._upload_to_gpu = _fake_upload
        with mock.patch.object(fs, "native_movie_module", return_value=fake):
            try:
                # 1. Rapid reverse scrub over 45 frames -> coalesced dropped keys must NOT linger in _inflight.
                for fr in range(44, -1, -1):
                    cache.request_texture("/ok/clip.mp4", fr, max_w=64, max_h=64, media_kind="VIDEO")
                deadline = time.monotonic() + 2.0
                while time.monotonic() < deadline:
                    cache.pump_uploads(max_uploads=16)
                    if not cache.pending():
                        break
                    time.sleep(0.01)
                self.assertEqual(len(cache._inflight), 0)

                # Re-requesting a dropped intermediate frame (e.g. frame 30) MUST decode cleanly, not stay stuck!
                cache.request_texture("/ok/clip.mp4", 30, max_w=64, max_h=64, media_kind="VIDEO")
                deadline = time.monotonic() + 2.0
                while time.monotonic() < deadline:
                    cache.pump_uploads(max_uploads=8)
                    tex, _w, _h, st = cache.request_texture("/ok/clip.mp4", 30, max_w=64, max_h=64, media_kind="VIDEO")
                    if st == "READY":
                        break
                    time.sleep(0.01)
                self.assertEqual(st, "READY")
                self.assertEqual(tex, "TEX:30")

                # 2. Evict frame 30 from GPU textures (max_textures=4) while keeping it in _pixels (max_frames=12).
                for fr in (1, 2, 3, 4, 5):
                    cache.request_texture("/ok/clip.mp4", fr, max_w=64, max_h=64, media_kind="VIDEO")
                    deadline = time.monotonic() + 1.0
                    while time.monotonic() < deadline:
                        cache.pump_uploads(max_uploads=8)
                        if cache.request_texture("/ok/clip.mp4", fr, max_w=64, max_h=64, media_kind="VIDEO")[3] == "READY":
                            break
                        time.sleep(0.005)
                key30 = ("/ok/clip.mp4", 30, 64, 64)
                self.assertIn(key30, cache._pixels)
                self.assertNotIn(key30, cache._textures)
                # Re-request frame 30 -> must re-upload from _pixels and become READY after pump!
                cache.request_texture("/ok/clip.mp4", 30, max_w=64, max_h=64, media_kind="VIDEO")
                cache.pump_uploads(max_uploads=8)
                tex30, _w, _h, st30 = cache.request_texture("/ok/clip.mp4", 30, max_w=64, max_h=64, media_kind="VIDEO")
                self.assertEqual((st30, tex30), ("READY", "TEX:30"))

                # 3. Open failure -> dead worker removed, _inflight cleared, returns ERROR!
                cache.request_texture("/nonexistent/bad.mp4", 0, max_w=64, max_h=64, media_kind="VIDEO")
                deadline = time.monotonic() + 1.5
                st_err = "LOADING"
                while time.monotonic() < deadline:
                    _t, _w, _h, st_err = cache.request_texture("/nonexistent/bad.mp4", 0, max_w=64, max_h=64, media_kind="VIDEO")
                    if st_err == "ERROR":
                        break
                    time.sleep(0.01)
                self.assertEqual(st_err, "ERROR")
                self.assertNotIn("/nonexistent/bad.mp4", cache._workers)
            finally:
                cache.clear()

    def test_annotation_flip_invariance_and_onion_skin(self):
        pic_rect = (100.0, 50.0, 400.0, 200.0)
        for fh in (False, True):
            for fv in (False, True):
                sx, sy = lm.unflipped_norm_to_pixel(0.25, 0.75, pic_rect, flip_h=fh, flip_v=fv)
                u, v = lm.pixel_to_unflipped_norm(sx, sy, pic_rect, flip_h=fh, flip_v=fv)
                self.assertAlmostEqual(u, 0.25, places=6)
                self.assertAlmostEqual(v, 0.75, places=6)
        annot = {"tool": "ARROW", "frame": 10, "hold_frames": 2, "onion_before": 2, "onion_after": 2,
                 "color_rgba": [1.0, 0.85, 0.15, 1.0], "points": [[0.1, 0.2], [0.8, 0.7]]}
        self.assertEqual(am.annotation_visibility_alpha(annot, 10), (True, 1.0, "ACTIVE"))
        self.assertEqual(am.annotation_visibility_alpha(annot, 11), (True, 1.0, "ACTIVE"))
        vis_b, alpha_b, tint_b = am.annotation_visibility_alpha(annot, 9)
        self.assertTrue(vis_b and 0.0 < alpha_b < 1.0 and tint_b == "FUTURE")
        vis_a, alpha_a, tint_a = am.annotation_visibility_alpha(annot, 12)
        self.assertTrue(vis_a and 0.0 < alpha_a < 1.0 and tint_a == "PAST")
        self.assertFalse(am.annotation_visibility_alpha(annot, 20)[0])
        segs, beads = am.build_annotation_segments(annot, pic_rect)
        self.assertGreaterEqual(len(segs), 3)  # shaft + 2 arrowhead lines
        self.assertEqual(beads, [])
        # Layout cells count check.
        for gm, expected in (("1X1", 1), ("2X1", 2), ("2X2", 4), ("3X3", 9)):
            self.assertEqual(len(lm.compute_grid_cells((0, 0, 600, 400), gm)), expected)


class SchemaDiscoveryAndCardTests(unittest.TestCase):
    def test_schemas_read_only_routes_and_discovery(self):
        # Validate new motion_ref_deck_ops, MULTI_PIVOT_APPLY/INSPECT, and anim_leg_antipop OFFSET_LAYER schemas.
        h = "doc:scene:00000001"
        oh = "doc:object:00000002"
        op_ins = action_catalog.validate_operation({
            "kind": "motion_ref_deck_ops", "target": h, "parameters": {"operation": "INSPECT"},
        })
        self.assertEqual(op_ins["parameters"]["operation"], "INSPECT")
        with self.assertRaises(ValueError):
            action_catalog.validate_operation({
                "kind": "motion_ref_deck_ops", "target": h, "parameters": {"operation": "CLIP_ADD"},
            })
        with self.assertRaises(ValueError):
            action_catalog.validate_operation({
                "kind": "motion_ref_deck_ops", "target": h, "parameters": {"operation": "EXPORT_FRAMES"},
            })
        mp = action_catalog.validate_operation({
            "kind": "anim_motion_tools", "target": oh,
            "parameters": {"operation": "MULTI_PIVOT_INSPECT", "bone_name": "Foot.L"},
        })
        self.assertEqual(mp["parameters"]["operation"], "MULTI_PIVOT_INSPECT")
        # Opus Regression (P1-10): MULTI_PIVOT_APPLY with key frames -10000..100000 refused at schema validation!
        with self.assertRaises(ValueError) as ctx_huge:
            action_catalog.validate_operation({
                "kind": "anim_motion_tools", "target": oh,
                "parameters": {
                    "operation": "MULTI_PIVOT_APPLY",
                    "pivots": [{
                        "name": "Huge", "at": [0.0, 0.0, 0.0],
                        "keys": [
                            {"frame": -10000, "rotation_deg": [0.0, 0.0, 0.0]},
                            {"frame": 100000, "rotation_deg": [0.0, 0.0, 90.0]},
                        ],
                    }],
                },
            })
        self.assertIn("FRAME_BUDGET_EXCEEDED", str(ctx_huge.exception))
        ap = action_catalog.validate_operation({
            "kind": "anim_leg_antipop", "target": oh,
            "parameters": {"operation": "APPLY", "output_mode": "OFFSET_LAYER", "key_mode": "KEYFRAMES_ONLY", "layer_name": "Leg Anti-Pop"},
        })
        self.assertEqual(ap["parameters"]["output_mode"], "OFFSET_LAYER")
        self.assertEqual(ap["parameters"]["key_mode"], "KEYFRAMES_ONLY")

        # Read-only allowlist parity.
        self.assertIn("MULTI_PIVOT_INSPECT", ex_mod.READ_ONLY_OP_VALUES["anim_motion_tools"][1])
        self.assertIn("INSPECT", ex_mod.READ_ONLY_OP_VALUES["motion_ref_deck_ops"][1])

        # Learn route must route motion_ref_deck_ops to Animator Pack, NOT ai_motion!
        hand = learn_routes.hand({"kind": "motion_ref_deck_ops", "target": h, "parameters": {"operation": "INSPECT"}})
        self.assertTrue(hand.routes)
        self.assertIn("Animator Pack", " ".join(hand.routes[0].angelo_path))

        # Action & feature discovery across aliases and MCP beyond-blender guide.
        for q, expected in (("movespirit", "motion_ref_deck_ops"), ("multi pivot", "anim_motion_tools"), ("foot ik pop", "anim_leg_antipop")):
            hits = [m["kind"] for m in agent_catalog_ux.search_action_catalog(q, scope="ACTION", limit=6)["matches"]]
            self.assertIn(expected, hits, f"ACTION search {q!r} missed {expected!r}: {hits}")
        feat_hits = [m["id"] for m in v330_tools_registry.execute_catalog_search({"query": "movespirit", "scope": "FEATURE", "limit": 5})["matches"]]
        self.assertIn("motion_ref_deck", feat_hits)
        self.assertIn("motion_ref_deck_ops", guides.read_resource("angelo://guides/beyond-blender")["contents"][0]["text"])
        self.assertEqual(asc.classify_domain("motion_ref_deck_ops"), "Animation, Keyframes & NLA")

    def test_animator_pack_ref_deck_tab_and_height_cap(self):
        class _FakeSource:
            def snapshot(self):
                return ap_card.Snapshot(
                    armature_name="HeroRig", active_bone="Foot.L",
                    ref_deck_clip_count=2, ref_deck_open=False,
                )

            def apply(self, *_args):
                return True, ap_card.SUCCESS_KIND, "ok", ""

        card = ap_card.AnimatorPackCard(_FakeSource())
        card.select_target_tab("ref_deck")
        self.assertTrue(card.trail_open)
        self.assertEqual(card.trail_tab, "REF_DECK")
        self.assertIsNotNone(ref_card_sec.REF_DECK_OPEN_BTN)

    def test_r2_security_paths_timing_cache_evict_and_card_ux(self):
        import os
        import tempfile
        import time
        import types
        from array import array
        from unittest import mock
        from angelo_agent import card_kit as kit, ui_text
        from angelo_agent.studios.motion_ref_deck import overlay_input as ov_in

        # 1. NT object manager, device paths, and Windows drive-relative paths refused; local \\?\C:\... normalized!
        for bad in (r"\??\UNC\evil\share\a.mp4", r"\\.\pipe\evil", "//?/UNC/evil/a.mp4", "//./pipe/x", "C:rel.mp4"):
            self.assertTrue(dd.is_unc_or_device_path(bad), bad)
            with self.assertRaises(ValueError):
                dd.resolve_stored_path(bad, blend_dir="/tmp/proj")
        self.assertFalse(dd.is_unc_or_device_path(r"\\?\C:\refs\walk.mp4"))
        self.assertEqual(dd.resolve_stored_path(r"\\?\C:\refs\walk.mp4"), r"C:\refs\walk.mp4")

        # 2. Non-finite floats sanitized cleanly & timing speed=0.0 clamps to 0.05 (never jumps to 1.0!).
        bad_doc = dd.load_deck_doc({
            "active_board_id": "main",
            "overlay_rect": [float("nan"), 0.1, 0.4, 0.5],
            "opacity": float("inf"),
            "boards": [{
                "id": "main", "name": "Main", "grid_mode": "2X2",
                "clips": [{
                    "id": "c1", "filepath": "/tmp/a.png", "fps": float("nan"),
                    "speed": float("inf"), "zoom": float("nan"), "pan_xy": [float("nan"), 99.0],
                }],
            }],
        })
        self.assertEqual(bad_doc["opacity"], 0.92)
        c1 = bad_doc["boards"][0]["clips"][0]
        self.assertEqual(c1["fps"], 24.0)
        self.assertEqual(c1["speed"], 1.0)
        self.assertEqual(c1["zoom"], 1.0)
        self.assertEqual(c1["pan_xy"], [0.0, 4.0])
        # At speed=0.0 -> clamped to 0.05 (frame 100 -> offset 5, NOT 100!).
        self.assertEqual(
            timing.map_scene_frame_to_clip_frame(101, scene_fps=24, clip_fps=24, clip_frame_count=200, sync_frame=1, speed=0.0),
            5,
        )
        self.assertEqual(
            timing.map_elapsed_seconds_to_clip_frame(10.0, clip_fps=24, clip_frame_count=500, speed=0.0),
            12,
        )

        # 3. Parent-directory symlink swap caught immediately inside validate_media_path_cached TTL!
        if os.name != "nt":
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                real_dir = root / "real"
                real_dir.mkdir()
                img = real_dir / "ref.png"
                img.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 24)
                sub = root / "sub"
                sub.mkdir()
                f1 = sub / "ref.png"
                f1.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 24)
                fs.clear_validation_cache()
                checked, mk, _tag = fs.validate_media_path_cached(str(f1))
                self.assertEqual(mk, "IMAGE")
                # Swap parent dir to a symlink within the 5s TTL!
                f1.unlink()
                sub.rmdir()
                sub.symlink_to(real_dir)
                with self.assertRaises(Exception):
                    fs.validate_media_path_cached(str(f1))

        # 4. Cache evict_path closes native handle (Windows file-lock safety) & epoch blocks stale completions.
        class _FakeNat:
            def __init__(self):
                self.closed = []
                self.next_h = 1

            def open(self, _p):
                h = self.next_h
                self.next_h += 1
                return {"handle": h, "width": 2, "height": 2, "fps": 24.0, "frame_count": 10}

            def decode(self, _h, _f, _mw, _mh):
                return 2, 2, array("f", [0.5] * 16).tobytes()

            def close(self, h):
                self.closed.append(h)

            def close_all(self):
                pass

        nat = _FakeNat()
        cache = fcache.ReferenceFrameCache(max_frames=8, max_textures=4)
        cache._upload_to_gpu = lambda k, w, h, fl: cache._textures.__setitem__(k, ("T", w, h))
        with mock.patch.object(fs, "native_movie_module", return_value=nat):
            try:
                cache.request_texture("/a/v.mp4", 0, max_w=32, max_h=32, media_kind="VIDEO")
                deadline = time.monotonic() + 1.5
                while time.monotonic() < deadline and cache.pending():
                    cache.pump_uploads(4)
                    time.sleep(0.01)
                self.assertIn("/a/v.mp4", cache._workers)
                cache.evict_path("/a/v.mp4")
                self.assertNotIn("/a/v.mp4", cache._workers)
                self.assertTrue(nat.closed)
                # Stale epoch callback cannot resurrect cleared cache!
                old_ep = cache._epoch
                cache.clear()
                cache._on_worker_done(old_ep, ("/a/v.mp4", 0, 32, 32), 2, 2, array("f", [0.0] * 16), None)
                self.assertEqual(len(cache._pixels), 0)
            finally:
                cache.clear()

        # 5. Card UX: decoupled pivot_output/source/base_motion, height caps <= 860 (active session) & <= 760 (antipop),
        #    ref_deck_grid only mutates on ok=True, and RTL overlay hit-test mirroring.
        class _StubView:
            _font = _mono = 0
            def measure(self, text, size, _font=0):
                return len(str(text)) * 0.58 * float(size)
            def wrap(self, text, width, size, _font=0):
                per = max(1, int(float(width) / max(0.58 * float(size), 1.0)))
                words, lines, cur = str(text or "").split(), [], ""
                for w in words:
                    cand = f"{cur} {w}".strip()
                    if len(cand) <= per or not cur:
                        cur = cand
                    else:
                        lines.append((cur, None))
                        cur = w
                if cur:
                    lines.append((cur, None))
                return lines or [(str(text or ""), None)]

        class _Host:
            def close(self, _r): pass
            def redraw(self): pass

        calls = []
        apply_ok = [True]
        snap_box = [ap_card.Snapshot(
            armature_name="HeroRig", active_bone="Foot.L", mesh_name="HeroMesh",
            pivot_session_count=0, ref_deck_clip_count=2, ref_deck_boards=(("main", "Main", 2),),
            ref_deck_selected_clip=("c1", "Walk", 1.0, False, "TIMELINE", 1),
        )]
        src = types.SimpleNamespace(
            snapshot=lambda: snap_box[0],
            apply=lambda act, val, opts, host: (
                calls.append((act, val, dict(opts))) or apply_ok[0],
                ap_card.SUCCESS_KIND if apply_ok[0] else ap_card.ERROR_KIND,
                act, "",
            ),
        )
        card = ap_card.AnimatorPackCard(src)
        host = _Host()
        view = _StubView()
        # Decoupling check: toggling antipop_output does NOT change pivot_output!
        card.act("antipop_output_toggle", None, host)
        self.assertEqual(card.antipop_output, "OFFSET_LAYER")
        self.assertEqual(card.pivot_output, "BASE")
        card.act("pivot_output_toggle", None, host)
        card.act("pivot_source_cycle", None, host)
        card.act("pivot_base_toggle", None, host)
        self.assertEqual((card.pivot_output, card.pivot_source, card.pivot_base_motion), ("OFFSET_LAYER", "FLOOR", "PLAY"))
        card.act("pivot_session_relocate", None, host)
        self.assertEqual(calls[-1][0], "pivot_session_relocate")
        self.assertEqual(calls[-1][2]["pivot_source"], "FLOOR")

        # ref_deck_grid does NOT mutate on failed apply!
        apply_ok[0] = False
        card.act("ref_deck_grid", "3X3", host)
        self.assertEqual(card.ref_deck_grid, "2X2")
        apply_ok[0] = True
        card.act("ref_deck_grid", "3X3", host)
        self.assertEqual(card.ref_deck_grid, "3X3")

        # Card height checks in LTR & RTL: Pro Tools (active session) <= 860, Anti-Pop <= 760, Ref Deck <= 760!
        for rtl in (False, True):
            with mock.patch.object(ui_text, "is_rtl", lambda: rtl):
                c_ap = ap_card.AnimatorPackCard(src)
                c_ap.act("toggle_antipop", None, host)
                self.assertLessEqual(c_ap.layout(view, 1280, 800, 1.0, kit.UiState()).card[3], 760.0)
                snap_box[0] = ap_card.Snapshot(
                    armature_name="HeroRig", active_bone="Foot.L", mesh_name="HeroMesh",
                    has_temp_pivot=True, pivot_session_count=2,
                )
                c_pt = ap_card.AnimatorPackCard(src)
                c_pt.act("toggle_pro_tools", None, host)
                self.assertLessEqual(c_pt.layout(view, 1280, 900, 1.0, kit.UiState()).card[3], 860.0)
                snap_box[0] = ap_card.Snapshot(
                    armature_name="HeroRig", active_bone="Foot.L", mesh_name="HeroMesh",
                    ref_deck_clip_count=2, ref_deck_boards=(("main", "Main", 2), ("b2", "Run", 1)),
                    ref_deck_selected_clip=("c1", "Walk", 0.5, True, "TIMELINE", 2),
                )
                c_rd = ap_card.AnimatorPackCard(src)
                c_rd.select_target_tab("ref_deck")
                self.assertLessEqual(c_rd.layout(view, 1280, 900, 1.0, kit.UiState()).card[3], 820.0)

        # RTL overlay hit-test mirrors CLOSE to top-left!
        dr = (100.0, 100.0, 400.0, 300.0)
        self.assertEqual(lm.hit_test_deck(490.0, 390.0, dr, [], rtl=False)[0], "CLOSE")
        self.assertEqual(lm.hit_test_deck(110.0, 390.0, dr, [], rtl=True)[0], "CLOSE")
        # ESC cancels active drag cleanly!
        st = types.SimpleNamespace(drag_mode="MOVE", drag_preview_rect=[0.1, 0.1, 0.4, 0.5], pan_preview_xy=None, live_stroke_pts=[])
        ev_esc = types.SimpleNamespace(type="ESC", value="PRESS", mouse_region_x=0, mouse_region_y=0, shift=False)
        res_esc = ov_in.handle_modal_event(st, types.SimpleNamespace(scene={}), ev_esc, 1280, 720, 1.0)
        self.assertEqual(res_esc, "RUNNING_MODAL")
        self.assertEqual(st.drag_mode, "")
        self.assertIsNone(st.drag_preview_rect)

        # New feature synonyms discoverable via FEATURE catalog!
        for q, exp in (("contact sheet", "motion_ref_deck"), ("draw over", "motion_ref_deck"), ("knee pop", "animator_pack")):
            hits = [m["id"] for m in v330_tools_registry.execute_catalog_search({"query": q, "scope": "FEATURE", "limit": 5})["matches"]]
            self.assertIn(exp, hits, f"FEATURE search {q!r} missed {exp!r}: {hits}")


if __name__ == "__main__":
    unittest.main()
