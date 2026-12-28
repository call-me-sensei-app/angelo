# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host-side unit, protocol, numerical, security, 3-OS parity & UI tests for Angelo v4.0.0 MoCap Studio."""

from __future__ import annotations

import json
import math
from pathlib import Path
import sys
import tempfile
import unittest
import urllib.error
import urllib.request

import numpy as np

_ADDONS_CORE = Path(__file__).resolve().parents[3] / "scripts" / "addons_core"
if str(_ADDONS_CORE) not in sys.path:
    sys.path.insert(0, str(_ADDONS_CORE))

from angelo_agent import action_v400_registry, mocap_backends, mocap_retarget
from angelo_agent.studios.manifest import V400_STUDIO_EXTENSIONS
from angelo_agent.studios.mocap_studio.capture.cameras import (
    classify_windows_camera_error,
    list_linux_v4l_cameras,
    parse_macos_camera_profiler_json,
    parse_windows_camera_json,
)
from angelo_agent.studios.mocap_studio.capture.gate import CaptureGate, GrantDeniedError
from angelo_agent.studios.mocap_studio.capture.pairing import create_pairing_session
from angelo_agent.studios.mocap_studio.capture.qr import encode_qr_matrix, qr_to_ascii, qr_to_svg
from angelo_agent.studios.mocap_studio.capture.server import CompanionServer
from angelo_agent.studios.mocap_studio.capture.worker.video_worker import extract_video_motion
from angelo_agent.studios.mocap_studio.formats.c3d import (
    PROC_DEC,
    PROC_INTEL,
    PROC_SGI,
    dec_bytes_to_float,
    float_to_dec_bytes,
    read_c3d,
    write_c3d,
)
from angelo_agent.studios.mocap_studio.protocols.capfile import CapFileWriter, read_capfile
from angelo_agent.studios.mocap_studio.protocols.lz4 import LZ4Error, compress_frame, decompress_block, decompress_frame
from angelo_agent.studios.mocap_studio.protocols.mocopi import MocopiDecoder, encode_mocopi_frame, encode_mocopi_skdf
from angelo_agent.studios.mocap_studio.protocols.natnet import NatNetDecoder, encode_natnet_frame
from angelo_agent.studios.mocap_studio.protocols.types import (
    BASIS_MIRRORED_LH_YUP,
    BASIS_UNITY_LH_YUP,
    BASIS_XSENS_ZUP,
    convert_point_to_blender,
    convert_quat_to_blender,
)
from angelo_agent.studios.mocap_studio.protocols.vrc_trackers import VrcTrackerDecoder, encode_osc_tracker_msg
from angelo_agent.studios.mocap_studio.protocols.xsens_mvn import XsensMvnDecoder, encode_xsens_mxtp02
from angelo_agent.studios.mocap_studio.protocols.xxh32 import xxh32
from angelo_agent.studios.mocap_studio.solve.balance import apply_xcom_balance_pass
from angelo_agent.studios.mocap_studio.solve.clocksync import (
    audio_clap_offset_seconds,
    fit_ntp_clock_model,
    resample_tracks_to_common_time,
)
from angelo_agent.studios.mocap_studio.solve.contacts import (
    detect_surface_contacts,
    heel_to_toe_pivot_ankle,
    pin_limb_contacts,
)
from angelo_agent.studios.mocap_studio.solve.filters import (
    LiveOneEuroFilter,
    one_euro_positions,
    one_euro_quaternions,
    savgol_quaternions,
    unwrap_euler_curves,
)
from angelo_agent.studios.mocap_studio.solve.ik import (
    soft_clamp_distance,
    solve_trackers_full_body,
    solve_two_bone_ik,
)
from angelo_agent.studios.mocap_studio.solve.interact import (
    apply_calibration_offset,
    compute_calibration_offsets,
    mirror_quaternion_clip,
    solve_two_character_contact,
    solve_two_handed_prop_pin,
)
from angelo_agent.studios.mocap_studio.solve.lift import (
    lift_mediapipe_holistic_sequence,
    track_multi_actor_detections,
)
from angelo_agent.studios.mocap_studio.solve.loop import build_seamless_loop, quintic_inertialize_vector
from angelo_agent.studios.mocap_studio.solve.markers import fill_marker_gaps, solve_markers_to_skeleton
from angelo_agent.studios.mocap_studio.solve.quat import ensure_continuity, q_mul, q_rotate_vec, q_to_matrix, rotvec_to_q
from angelo_agent.studios.mocap_studio.solve.repair import detect_quaternion_pops, repair_quaternion_clip
from angelo_agent.studios.mocap_studio.solve.triangulate import CameraView, triangulate_sequence


class ProtocolsAndLZ4Tests(unittest.TestCase):
    def test_xxh32_official_vectors(self):
        # Official Yann Collet xxHash32 reference digests (seed=0)
        self.assertEqual(xxh32(b"", 0), 0x02CC5D05)
        self.assertEqual(xxh32(b"a", 0), 0x550D7456)
        self.assertEqual(xxh32(b"abc", 0), 0x32D153FF)
        self.assertEqual(xxh32(b"The quick brown fox jumps over the lazy dog", 0), 0xE85EA4DE)

    def test_lz4_frame_roundtrip_overlap_checksums_and_zipbomb_guard(self):
        payload = (b'{"scene":{"actors":[{"name":"Hero","face":{"jawOpen":42.5}}]}}' * 40) + b"A" * 500
        frame = compress_frame(payload, block_checksum=True, content_checksum=True, store_content_size=True)
        self.assertEqual(decompress_frame(frame), payload)
        # Built-in Rokoko v3 LZ4 unwrap works with ZERO external lz4 package
        unwrapped = mocap_retarget.unwrap_lz4_packet(frame)
        self.assertEqual(unwrapped, payload)

        # Overlapping RLE match copy (offset=1 repeating 100 bytes)
        # Token: lit_len=1 ('X'), match_len nibble=15 + ext 81 => 4+15+81=100 copies of 'X'
        blk = bytes([0x1F, ord("X"), 1, 0, 81])
        self.assertEqual(decompress_block(blk), b"X" * 101)

        # Zip-bomb cap must reject BEFORE expanding past max_output
        with self.assertRaises(LZ4Error):
            decompress_block(blk, max_output=50)
        with self.assertRaises(LZ4Error):
            decompress_frame(frame, max_output=128)

        # Corrupt header checksum rejected
        bad_hdr = bytearray(frame)
        bad_hdr[14] ^= 0xFF
        with self.assertRaises(LZ4Error):
            decompress_frame(bytes(bad_hdr))

    def test_basis_conversion_exact_for_proper_and_reflected_bases(self):
        q_src = rotvec_to_q(np.array((0.4, -0.7, 0.25), dtype=np.float64))
        p_src = np.array((0.3, 1.2, -0.5), dtype=np.float64)
        for basis in (BASIS_UNITY_LH_YUP, BASIS_XSENS_ZUP, BASIS_MIRRORED_LH_YUP):
            c_mat = np.asarray(basis, dtype=np.float64)
            q_b = np.asarray(convert_quat_to_blender(q_src, basis), dtype=np.float64)
            p_b = np.asarray(convert_point_to_blender(p_src, basis, scale=1.0), dtype=np.float64)
            # Invariant: R_b @ (C @ p) == C @ (R_src @ p)
            lhs = q_to_matrix(q_b) @ p_b
            rhs = c_mat @ (q_to_matrix(q_src) @ p_src)
            np.testing.assert_allclose(lhs, rhs, atol=1e-7)

    def test_xsens_mvn_multi_datagram_reassembly_and_cm_scaling(self):
        dec = XsensMvnDecoder(position_unit="auto")
        # Split 10 segments across 2 datagrams in centimetres (Z span 90 cm -> auto 0.01 scale)
        p1 = encode_xsens_mxtp02(
            {1: ((0.0, 0.0, 95.0), (1, 0, 0, 0)), 2: ((0.0, 0.0, 110.0), (1, 0, 0, 0))},
            sample_counter=42, datagram_index=0, is_last=False,
        )
        p2 = encode_xsens_mxtp02(
            {7: ((0.0, 0.0, 175.0), (1, 0, 0, 0)), 22: ((10.0, 0.0, 5.0), (1, 0, 0, 0))},
            sample_counter=42, datagram_index=1, is_last=True,
        )
        self.assertIsNone(dec.feed(p1, t_ns=100))
        pf = dec.feed(p2, t_ns=200)
        self.assertIsNotNone(pf)
        self.assertAlmostEqual(pf.scale, 0.01)
        pfb = pf.to_blender_space()
        self.assertIn("hips", pfb.joints)
        self.assertIn("head", pfb.joints)
        self.assertAlmostEqual(pfb.joints["head"].pos[2], 1.75, places=4)

    def test_natnet_41_skeleton_rigid_body_and_invalid_tracking_rejection(self):
        dec = NatNetDecoder(version=(4, 1))
        pkt = encode_natnet_frame(
            frame_num=7,
            rigid_bodies=[
                (10, (1.0, 2.0, 3.0), (0.0, 0.0, 0.0, 1.0), True),
                (11, (9.0, 9.0, 9.0), (0.0, 0.0, 0.0, 1.0), False),  # invalid -> ignored
            ],
            skeletons=[(1, [
                (1, (0.0, 1.0, 0.0), (0.0, 0.0, 0.0, 1.0), True),
                (5, (0.0, 1.7, 0.0), (0.0, 0.0, 0.0, 1.0), True),
                (9, (0.5, 1.2, 0.0), (0.0, 0.0, 0.0, 1.0), False),  # invalid -> ignored
            ])],
            version=(4, 1),
        )
        pf = dec.feed(pkt, t_ns=500)
        self.assertIsNotNone(pf)
        self.assertIn("rigid_body_10", pf.props)
        self.assertNotIn("rigid_body_11", pf.props)
        self.assertIn("hips", pf.joints)
        self.assertIn("head", pf.joints)
        self.assertNotIn("leftHand", pf.joints)

    def test_mocopi_holds_frames_until_skdf_and_bounds_chunks(self):
        dec = MocopiDecoder(require_skdf=True)
        fram = encode_mocopi_frame({0: ((0, 0, 0, 1), (0, 1.0, 0)), 10: ((0, 0, 0, 1), (0, 1.7, 0))}, frame_num=3)
        self.assertIsNone(dec.feed(fram, t_ns=100))
        skdf = encode_mocopi_skdf({0: -1, 10: 0})
        pf = dec.feed(skdf, t_ns=200)
        self.assertIsNotNone(pf)
        self.assertIn("hips", pf.joints)
        self.assertEqual(pf.frame_index, 3)
        # Overflowing chunk length must return None cleanly without crashing
        self.assertIsNone(dec.feed(b"\xff\xff\x00\x00headxxxx"))

    def test_vrc_osc_trackers_and_full_body_ik(self):
        dec = VrcTrackerDecoder()
        p_hip = encode_osc_tracker_msg("/tracking/trackers/1/position", [0.0, 0.95, 0.0])
        p_lf = encode_osc_tracker_msg("/tracking/trackers/3/position", [-0.15, 0.05, 0.1])
        dec.feed(p_hip, t_ns=10)
        pf = dec.feed(p_lf, t_ns=20)
        self.assertIsNotNone(pf)
        pfb = pf.to_blender_space()
        self.assertIn("hips", pfb.trackers)
        self.assertIn("leftFoot", pfb.trackers)
        rest = {
            "hips": np.array((0.0, 0.0, 0.95)),
            "spine": np.array((0.0, 0.0, 1.15)),
            "chest": np.array((0.0, 0.0, 1.38)),
            "head": np.array((0.0, 0.0, 1.65)),
            "leftUpperLeg": np.array((-0.1, 0.0, 0.90)),
            "leftLowerLeg": np.array((-0.1, 0.0, 0.48)),
            "leftFoot": np.array((-0.1, 0.0, 0.05)),
        }
        t_in = {k: (np.array(v.pos), np.array(v.quat_wxyz)) for k, v in pfb.trackers.items()}
        solved = solve_trackers_full_body(rest, t_in)
        self.assertLess(float(np.linalg.norm(solved["leftFoot"][0] - np.array(pfb.trackers["leftFoot"].pos))), 0.05)

    def test_capfile_record_and_replay_sha256(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "take01.amcap"
            with CapFileWriter(p, metadata={"protocol": "XSENS_MVN"}) as w:
                w.write(1000, "XSENS_MVN", b"pkt1", sender="127.0.0.1:9763")
                w.write(2000, "XSENS_MVN", b"pkt2", sender="127.0.0.1:9763")
            meta, pkts = read_capfile(p)
            self.assertEqual(meta["protocol"], "XSENS_MVN")
            self.assertEqual(len(pkts), 2)
            self.assertEqual(pkts[1].payload, b"pkt2")


class C3DAndMarkerSolverTests(unittest.TestCase):
    def test_c3d_intel_dec_sgi_tri_format_equivalence_and_rigid_gap_fill(self):
        # Verify DEC float round-trip accuracy
        for val in (0.0, 1.0, -123.456, 0.0025, 1750.5):
            self.assertAlmostEqual(dec_bytes_to_float(float_to_dec_bytes(val)), val, places=3)

        n_f = 40
        labels = ["LASI", "RASI", "LPSI", "RPSI"]
        base_local = np.array([
            (-0.12, -0.08, 0.0),
            (0.12, -0.08, 0.0),
            (-0.10, 0.09, 0.0),
            (0.10, 0.09, 0.0),
        ], dtype=np.float64)
        pts = np.zeros((n_f, 4, 3), dtype=np.float64)
        for f in range(n_f):
            ang = 0.04 * f
            r = q_to_matrix(rotvec_to_q(np.array((0.0, 0.0, ang))))
            trans = np.array((0.01 * f, 0.005 * f, 0.95), dtype=np.float64)
            pts[f] = (r @ base_local.T).T + trans[None, :]
        valid = np.ones((n_f, 4), dtype=bool)
        valid[12:18, 0] = False  # 6-frame occlusion on LASI

        decoded = {}
        with tempfile.TemporaryDirectory() as td:
            for proc in (PROC_INTEL, PROC_DEC, PROC_SGI):
                fp = Path(td) / f"trial_{proc}.c3d"
                write_c3d(fp, labels, pts, valid=valid, fps=60.0, processor=proc, units="mm", use_float=True)
                decoded[proc] = read_c3d(fp)

        # All three processor encodings must decode identically!
        for proc in (PROC_DEC, PROC_SGI):
            np.testing.assert_array_equal(decoded[PROC_INTEL].valid, decoded[proc].valid)
            np.testing.assert_allclose(
                decoded[PROC_INTEL].points[valid],
                decoded[proc].points[valid],
                atol=1e-4,
            )

        # Rigid-body Kabsch SVD gap-fill should recover occluded LASI to sub-millimetre accuracy
        filled, val_out, rep = fill_marker_gaps(
            decoded[PROC_INTEL].points, decoded[PROC_INTEL].valid,
            labels=labels, rigid_groups=[[0, 1, 2, 3]], fps=60.0,
        )
        self.assertEqual(rep.rigid_gaps_filled, 1)
        self.assertTrue(bool(np.all(val_out)))
        err_mm = float(np.max(np.linalg.norm(filled[12:18, 0] - pts[12:18, 0], axis=-1)) * 1000.0)
        self.assertLess(err_mm, 0.5)

        skel = solve_markers_to_skeleton(filled, val_out, labels)
        self.assertIn("hips", skel)


class MoCapDoctorMathTests(unittest.TestCase):
    def test_one_euro_savgol_and_limb_pop_preserves_kicks(self):
        rng = np.random.default_rng(7)
        n = 60
        t = np.linspace(0.0, 2.0, n)
        # Smooth continuous kick trajectory + tiny idle jitter
        rv_clean = np.stack((0.8 * np.sin(math.pi * t), np.zeros(n), np.zeros(n)), axis=-1)
        q_clean = ensure_continuity(rotvec_to_q(rv_clean))

        # No false positive pops on a fast continuous martial arts kick!
        kick_pops = detect_quaternion_pops(q_clean[:, None, :], fps=30.0)
        self.assertEqual(int(np.sum(kick_pops)), 0)

        # Inject a single-frame 110-deg occlusion pop at frame 25 -> must be caught & repaired
        q_popped = q_clean.copy()
        q_popped[25] = q_mul(q_popped[25], rotvec_to_q(np.array((math.radians(110.0), 0.0, 0.0))))
        q_rep, rep = repair_quaternion_clip(q_popped[:, None, :], fps=30.0)
        self.assertEqual(rep.pops_repaired, 1)
        err_at_25 = float(np.linalg.norm(q_rep[25, 0] - q_clean[25]))
        self.assertLess(err_at_25, 0.05)

        # Long gap (> 0.5 s at 30 fps = 20 frames) must be FLAGGED, not hallucinated
        valid = np.ones((n, 1), dtype=bool)
        valid[10:32, 0] = False
        _, rep_gap = repair_quaternion_clip(q_clean[:, None, :], valid=valid, fps=30.0, max_gap_s=0.5)
        self.assertEqual(len(rep_gap.flagged_long_gaps), 1)

        # Idle tremor damping by One-Euro & SavGol
        jitter = rng.normal(0.0, 0.04, size=(n, 1, 3))
        q_jit = ensure_continuity(rotvec_to_q(jitter))
        q_oe = one_euro_quaternions(q_jit, fps=30.0, min_cutoff_hz=1.0, beta=0.2)
        q_sg = savgol_quaternions(q_jit, window=7, polyorder=3)
        self.assertLess(float(np.std(q_oe[:, 0, 1])), 0.5 * float(np.std(q_jit[:, 0, 1])))
        self.assertLess(float(np.std(q_sg[:, 0, 1])), 0.7 * float(np.std(q_jit[:, 0, 1])))

        # Euler unwrapping removes 2*pi jump
        eul = np.zeros((10, 3), dtype=np.float64)
        eul[:, 0] = np.linspace(2.8, 3.8, 10)
        eul[5:, 0] -= 2.0 * math.pi
        unw = unwrap_euler_curves(eul)
        self.assertLess(float(np.max(np.abs(np.diff(unw[:, 0])))), 0.3)

    def test_soft_ik_heel_toe_pivot_and_multi_surface_pinning(self):
        # Soft reach clamping strictly below l1 + l2
        d_c, clamped = soft_clamp_distance(1.5, 0.45, 0.45, soft_ratio=0.03)
        self.assertTrue(clamped)
        self.assertLess(d_c, 0.90)

        # Heel-to-toe pivot hand-off has exact C0 continuity at switch frame
        n = 20
        fq = ensure_continuity(rotvec_to_q(np.stack((np.linspace(0.0, 0.5, n), np.zeros(n), np.zeros(n)), axis=-1)))
        ank = heel_to_toe_pivot_ankle(
            fq, np.array((0.0, 0.0, 0.0)),
            local_heel=np.array((0.0, 0.06, -0.06)),
            local_toe=np.array((0.0, -0.14, -0.06)),
            switch_frame=10, start_frame=0, end_frame=19,
        )
        # Check step size at transition 10->11 matches smooth neighboring steps (zero jump!)
        step_before = float(np.linalg.norm(ank[10] - ank[9]))
        step_at = float(np.linalg.norm(ank[11] - ank[10]))
        self.assertLess(abs(step_at - step_before), 0.01)

        # Sliding foot on a 15-deg ramp pinned to < 2 mm slide & < 2 mm penetration
        ramp_z = lambda x: 0.25 * x
        n_f = 30
        upper = np.tile(np.array((0.0, 0.0, 0.90)), (n_f, 1))
        mid = np.tile(np.array((0.0, -0.10, 0.48)), (n_f, 1))
        foot = np.zeros((n_f, 3), dtype=np.float64)
        for f in range(n_f):
            # Foot slides 40 mm along ramp during frames 5..24
            x = 0.002 * max(0, min(20, f - 5))
            foot[f] = (x, 0.0, ramp_z(x) + 0.01)

        def _ramp_surf(pt, _up, _max_up):
            z = ramp_z(pt[0])
            nrm = np.array((-0.25, 0.0, 1.0))
            nrm /= np.linalg.norm(nrm)
            return np.array((pt[0], pt[1], z)), nrm, {"object": "Ramp", "tri": 0, "bary": (1, 0, 0)}

        segs = detect_surface_contacts(foot, role="LeftFoot", fps=30.0, surface=_ramp_surf)
        self.assertTrue(len(segs) >= 1)
        _, _, met = pin_limb_contacts(upper, mid, foot, segs, fps=30.0)
        self.assertGreater(met["slide_before_mm"], 20.0)
        self.assertLess(met["slide_after_mm"], 2.0)
        self.assertLess(met["penetration_after_mm"], 2.0)

    def test_xcom_balance_loop_maker_props_interact_and_mirror(self):
        # XCoM shifts off-balance static hips back toward foot support polygon
        n = 20
        hips = np.tile(np.array((0.30, 0.0, 0.95)), (n, 1))
        lf = np.tile(np.array((-0.10, 0.0, 0.0)), (n, 1))
        rf = np.tile(np.array((0.10, 0.0, 0.0)), (n, 1))
        adj, met = apply_xcom_balance_pass(
            hips, {"hips": hips, "leftFoot": lf, "rightFoot": rf},
            np.ones(n, dtype=bool), np.ones(n, dtype=bool), fps=30.0, strength=0.8,
        )
        self.assertGreater(met["frames_corrected"], 0)
        self.assertLess(float(np.mean(adj[:, 0])), 0.25)

        # Quintic inertialization reaches exact 0 at t1 without overshoot
        dec = quintic_inertialize_vector(np.array((1.0,)), np.array((-0.5,)), 12, 1.0 / 30.0)
        self.assertAlmostEqual(float(dec[-1, 0]), 0.0, places=6)
        self.assertGreaterEqual(float(np.min(dec)), -1e-6)

        # Loop maker extracts clean periodic walk cycle with exact seam closure
        n_w = 80
        phase = np.linspace(0.0, 4.0 * math.pi, n_w)
        q_walk = np.zeros((n_w, 3, 4), dtype=np.float64)
        q_walk[:, 0, :] = rotvec_to_q(np.stack((np.zeros(n_w), np.zeros(n_w), np.full(n_w, 0.3)), axis=-1))
        q_walk[:, 1, :] = rotvec_to_q(np.stack((0.5 * np.sin(phase), np.zeros(n_w), np.zeros(n_w)), axis=-1))
        q_walk[:, 2, :] = rotvec_to_q(np.stack((-0.5 * np.sin(phase), np.zeros(n_w), np.zeros(n_w)), axis=-1))
        root_p = np.stack((0.03 * np.arange(n_w), -0.04 * np.arange(n_w), 0.95 + 0.03 * np.cos(2 * phase)), axis=-1)
        lr = build_seamless_loop(q_walk, root_p, fps=30.0, min_frames=24, blend_frames=8, straighten_heading=True)
        self.assertLess(lr.seam_pose_err_deg, 0.05)

        # Two-handed prop pinning & two-character handshake eliminate gap/drift (within arm reach)
        m_n = 10
        prop_p = np.tile(np.array((0.0, -0.32, 1.20)), (m_n, 1))
        prop_q = np.tile(np.array((1.0, 0.0, 0.0, 0.0)), (m_n, 1))
        ul = np.tile(np.array((0.20, 0.0, 1.40)), (m_n, 1))
        ml = np.tile(np.array((0.25, -0.20, 1.25)), (m_n, 1))
        hl = np.tile(np.array((0.18, -0.35, 1.10)), (m_n, 1))
        ur = np.tile(np.array((-0.20, 0.0, 1.40)), (m_n, 1))
        mr = np.tile(np.array((-0.25, -0.20, 1.25)), (m_n, 1))
        hr = np.tile(np.array((-0.18, -0.35, 1.10)), (m_n, 1))
        _, _, _, _, pmet = solve_two_handed_prop_pin(
            prop_p, prop_q, np.array((0.10, 0.0, 0.0)), np.array((-0.10, 0.0, 0.0)),
            ul, ml, hl, ur, mr, hr,
        )
        self.assertLess(pmet["max_wrist_drift_after_mm"], 2.0)

        # Partner B facing A from y=-0.62 reaching forward to y=-0.32 (real bent-elbow handshake gap ~65 mm -> closed < 2 mm)
        ub = np.tile(np.array((0.20, -0.62, 1.40)), (m_n, 1))
        mb = np.tile(np.array((0.26, -0.44, 1.24)), (m_n, 1))
        eb = np.tile(np.array((0.18, -0.32, 1.17)), (m_n, 1))
        _, _, _, _, cmet = solve_two_character_contact(ul, ml, hl, ub, mb, eb)
        self.assertGreater(cmet["max_contact_gap_before_mm"], 50.0)
        self.assertLess(cmet["max_contact_gap_after_mm"], 2.0)

        # Calibration round-trip & mirror swap
        q_src = rotvec_to_q(np.array((0.3, -0.2, 0.5)))
        q_tgt = rotvec_to_q(np.array((0.0, 0.1, 0.0)))
        offs = compute_calibration_offsets({"leftUpperArm": q_src}, {"leftUpperArm": q_tgt})
        aligned = apply_calibration_offset(q_src, offs["leftUpperArm"])
        np.testing.assert_allclose(np.abs(np.dot(aligned, q_tgt)), 1.0, atol=1e-6)

        mq, mrp = mirror_quaternion_clip({"leftUpperArm": q_walk[:, 1, :]}, root_p, axis="X")
        self.assertIn("rightUpperArm", mq)
        np.testing.assert_allclose(mrp[:, 0], -root_p[:, 0])


class MultiPhoneAndLiftTests(unittest.TestCase):
    def test_ntp_clock_drift_audio_clap_and_4cam_triangulation(self):
        # True phone clock: offset = +2.5 s, drift = +50 ppm over 600 s
        samples = []
        for k in range(20):
            t_client = float(k * 30.0)
            true_host = t_client + 2.5 + 50e-6 * t_client
            rtt = 0.004 if k % 4 != 0 else 0.080  # 25% Wi-Fi jitter spikes
            samples.append((t_client, true_host + 0.5 * rtt, true_host + 0.5 * rtt, t_client + rtt))
        cm = fit_ntp_clock_model(samples)
        self.assertAlmostEqual(cm.to_host_time(300.0), 300.0 + 2.5 + 50e-6 * 300.0, delta=0.001)
        self.assertAlmostEqual(cm.drift_ppm, 50.0, delta=3.0)

        # Audio clap lag recovery (0.05 s offset)
        sr = 16000
        a = np.zeros(sr, dtype=np.float64)
        b = np.zeros(sr, dtype=np.float64)
        a[4000:4050] = 1.0
        b[3200:3250] = 1.0  # b is 800 samples (0.05s) earlier -> lag +0.05s
        off_s, ratio = audio_clap_offset_seconds(a, b, sample_rate=sr)
        self.assertAlmostEqual(off_s, 0.05, delta=0.002)
        self.assertGreater(ratio, 5.0)

        # 4-camera triangulation with radial distortion + 1 bad outlier camera
        K = np.array(((800.0, 0.0, 640.0), (0.0, 800.0, 360.0), (0.0, 0.0, 1.0)), dtype=np.float64)
        cams = []
        for idx, ang_deg in enumerate((-60.0, -20.0, 20.0, 60.0)):
            ang = math.radians(ang_deg)
            pos = np.array((3.0 * math.sin(ang), -3.0 * math.cos(ang), 1.5))
            fwd = (np.array((0.0, 0.0, 1.0)) - pos)
            fwd /= np.linalg.norm(fwd)
            right = np.cross(fwd, np.array((0.0, 0.0, 1.0)))
            right /= np.linalg.norm(right)
            down = np.cross(fwd, right)
            R = np.vstack((right, down, fwd))
            t = -R @ pos
            cams.append(CameraView(f"phone_{idx}", K, R, t, dist=(-0.05, 0.01, 0.0, 0.0)))

        true_pts = np.array([[[0.2, 0.1, 1.1], [0.2, 0.1, 0.6]]], dtype=np.float64)  # (1, 2, 3)
        per_uv = np.zeros((4, 1, 2, 2), dtype=np.float64)
        per_cf = np.ones((4, 1, 2), dtype=np.float64)
        for ci, cam in enumerate(cams):
            for ji in range(2):
                xc = cam.R @ true_pts[0, ji] + cam.t
                xn, yn = xc[0] / xc[2], xc[1] / xc[2]
                r2 = xn * xn + yn * yn
                k1, k2 = cam.dist[0], cam.dist[1]
                rad = 1.0 + k1 * r2 + k2 * r2 * r2
                per_uv[ci, 0, ji] = (K[0, 0] * xn * rad + K[0, 2], K[1, 1] * yn * rad + K[1, 2])
        # Corrupt camera 3 joint 0 by +250 px outlier
        per_uv[3, 0, 0] += np.array((250.0, -180.0))

        solved_3d, val_3d, stats = triangulate_sequence(cams, per_uv, per_cf, bone_edges=[(0, 1)])
        self.assertTrue(bool(np.all(val_3d)))
        err_mm = float(np.max(np.linalg.norm(solved_3d - true_pts, axis=-1)) * 1000.0)
        self.assertLess(err_mm, 3.0)

    def test_mediapipe_holistic_lift_multi_actor_and_honest_missing_detector(self):
        # Build clean 33-pt MediaPipe standing pose (5 frames) + 21-pt hands
        pose = np.zeros((5, 33, 3), dtype=np.float64)
        pose[:, 23] = (0.10, -0.95, 0.0)   # leftHip (MP Y-down -> Z=+0.95)
        pose[:, 24] = (-0.10, -0.95, 0.0)  # rightHip
        pose[:, 11] = (0.18, -1.42, 0.0)   # leftShoulder
        pose[:, 12] = (-0.18, -1.42, 0.0)  # rightShoulder
        pose[:, 13] = (0.45, -1.42, 0.0)
        pose[:, 15] = (0.70, -1.42, 0.0)
        pose[:, 14] = (-0.45, -1.42, 0.0)
        pose[:, 16] = (-0.70, -1.42, 0.0)
        pose[:, 25] = (0.10, -0.50, 0.0)
        pose[:, 27] = (0.10, -0.05, 0.0)
        pose[:, 26] = (-0.10, -0.50, 0.0)
        pose[:, 28] = (-0.10, -0.05, 0.0)
        pose[:, 0] = (0.0, -1.68, -0.05)

        lh = np.zeros((5, 21, 3), dtype=np.float64)
        for i in range(1, 21):
            lh[:, i] = (0.02 * i, 0.0, 0.0)
        r_quats, root_p, _ = lift_mediapipe_holistic_sequence(pose, left_hand_21=lh, floor_z=0.0)
        self.assertIn("hips", r_quats)
        self.assertIn("leftIndexProximal", r_quats)
        self.assertAlmostEqual(float(root_p[0, 2]), 0.90, delta=0.15)

        # Multi-actor tracker preserves 2 identities across swapped list ordering
        a0 = np.zeros((3, 3))
        b0 = np.full((3, 3), 2.0)
        tracks = track_multi_actor_detections([[a0, b0], [b0 + 0.05, a0 + 0.05]], max_actors=2)
        self.assertEqual(len(tracks), 2)
        self.assertLess(float(np.linalg.norm(tracks[0][1][1][0] - (a0[0] + 0.05))), 1e-6)

        # Video file with no detector MUST raise DETECTOR_MISSING (never fake motion!)
        with tempfile.TemporaryDirectory() as td:
            fake_mp4 = Path(td) / "clip.mp4"
            fake_mp4.write_bytes(b"not-a-real-video")
            with self.assertRaises(RuntimeError) as ctx:
                extract_video_motion(fake_mp4, backend="RTMW3D_ONNX")
            self.assertTrue("DETECTOR_MISSING" in str(ctx.exception) or "not downloaded" in str(ctx.exception))


class SecurityParityAndCompanionServerTests(unittest.TestCase):
    def test_capture_gate_denies_without_grant_and_honors_constructor_injection(self):
        gate = CaptureGate()
        with self.assertRaises(GrantDeniedError):
            gate.require("udp_listen", interface="127.0.0.1", port=39539)
        grant = gate.mint_user_grant("udp_listen", interface="127.0.0.1", port=0, ttl_s=60.0)
        self.assertEqual(gate.require("udp_listen", interface="127.0.0.1", port=39539).grant_id, grant.grant_id)
        with self.assertRaises(GrantDeniedError):
            gate.require("remote_upload")

    def test_three_os_parity_on_every_mocap_capability(self):
        # Opus invariant: every OS (darwin, win32, linux) must have >= 1 ready webcam backend & all stream presets!
        for plat in ("darwin", "win32", "linux"):
            cat = mocap_backends.probe_mocap_backends(has_vision=(plat == "darwin"), platform=plat)
            ready_webcams = [b for b in cat["webcam_backends"] if b["available"]]
            self.assertGreaterEqual(len(ready_webcams), 1, f"{plat} has zero ready webcam backends")
            self.assertFalse(
                len(ready_webcams) == 1 and ready_webcams[0]["id"] == "apple_vision",
                "apple_vision must never be the sole webcam backend",
            )
            self.assertGreaterEqual(len(cat["stream_presets"]), 9)
            for sp in cat["stream_presets"]:
                self.assertIn(plat, sp["platforms"])

    def test_cross_platform_camera_parsers_and_windows_error_classifier(self):
        mac_json = json.dumps({"SPCameraDataType": [{"_name": "FaceTime HD", "spcamera_unique-id": "ABC-123"}]})
        mac_devs = parse_macos_camera_profiler_json(mac_json)
        self.assertEqual(mac_devs[0].persistent_id, "macos:ABC-123")

        win_json = json.dumps([{"FriendlyName": "Logi C920", "InstanceId": "USB\\VID_046D&PID_082D\\123"}])
        win_devs = parse_windows_camera_json(win_json)
        self.assertTrue(win_devs[0].persistent_id.startswith("win:USB\\"))
        self.assertEqual(classify_windows_camera_error("0x80070005 Access is denied"), "privacy_denied")
        self.assertEqual(classify_windows_camera_error("0xC00D3704 Camera already in use"), "in_use")

        with tempfile.TemporaryDirectory() as td:
            (Path(td) / "usb-Logitech_C920-video-index0").write_text("")
            (Path(td) / "usb-Logitech_C920-video-index1").write_text("")  # metadata node skipped!
            ldevs = list_linux_v4l_cameras(td, probe_ioctl=False)
            self.assertEqual(len(ldevs), 1)
            self.assertIn("index0", ldevs[0].persistent_id)

    def test_qr_encoder_and_companion_server_pairing_security(self):
        url = "https://192.168.1.25:8765/#mode=vcam&token=AbCdEfGhIjKlMnOpQrStUv"
        mat = encode_qr_matrix(url)
        self.assertGreaterEqual(len(mat), 29)
        self.assertIn("<svg", qr_to_svg(url))
        self.assertIn("█", qr_to_ascii(url))

        gate = CaptureGate()
        gate.mint_user_grant("camera", interface="127.0.0.1", port=0, ttl_s=60.0)
        srv = CompanionServer(host="127.0.0.1", port=0, use_tls=False, gate=gate, mode="vcam")
        info = srv.start()
        try:
            self.assertTrue(info["running"])
            base = info["base_url"]
            token = srv.pairing.pair_token

            # 1. DNS rebinding / bad Host header rejected with 403
            req_bad = urllib.request.Request(f"{base}/api/health", headers={"Host": "evil.example:80"})
            with self.assertRaises(urllib.error.HTTPError) as he:
                urllib.request.urlopen(req_bad, timeout=3)
            self.assertEqual(he.exception.code, 403)

            # 2. Single-use pair token succeeds ONCE, fails second time (403)
            req_pair = urllib.request.Request(
                f"{base}/api/pair",
                data=json.dumps({"token": token, "device_id": "iphone1"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req_pair, timeout=3) as resp:
                paired = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(paired["ok"])
            bearer = paired["bearer"]

            with self.assertRaises(urllib.error.HTTPError) as he2:
                urllib.request.urlopen(req_pair, timeout=3)
            self.assertEqual(he2.exception.code, 403)

            # 3. Authenticated VCam frame POST ingests pose cleanly
            req_frame = urllib.request.Request(
                f"{base}/api/frame",
                data=json.dumps({
                    "mode": "vcam",
                    "vcam": {"pos": [1.0, -2.0, 1.5], "quat_wxyz": [1, 0, 0, 0], "focal_mm": 50.0},
                }).encode("utf-8"),
                headers={"Content-Type": "application/json", "Authorization": f"Bearer {bearer}"},
            )
            with urllib.request.urlopen(req_frame, timeout=3) as resp:
                self.assertTrue(json.loads(resp.read().decode("utf-8"))["ok"])
            self.assertEqual(srv.latest_vcam()["focal_mm"], 50.0)
        finally:
            srv.stop()

    def test_manifest_registry_and_zero_net_new_cards(self):
        from angelo_agent import (
            agent_catalog_examples,
            animator_pack_card,
            card_kit as kit,
            light_mixer_card,
            ui_text,
        )
        from angelo_agent.action_catalog import catalog, validate_operation
        from unittest import mock
        import types

        ids = {d.id for d in V400_STUDIO_EXTENSIONS}
        self.assertIn("mocap_studio", ids)
        self.assertIn("phone_vcam", ids)
        self.assertIn("mocap_studio_ops", action_v400_registry.V400_SCHEMAS)
        self.assertIn("mocap_studio_ops", action_v400_registry.V400_SCENE_KINDS)

        # Catalog discovery & read-only classification
        self.assertTrue(agent_catalog_examples.is_read_only_operation({"kind": "mocap_studio_ops", "parameters": {"operation": "HELP"}}))
        self.assertTrue(agent_catalog_examples.is_read_only_operation({"kind": "mocap_studio_ops", "parameters": {"operation": "STATUS"}}))
        self.assertFalse(agent_catalog_examples.is_read_only_operation({"kind": "mocap_studio_ops", "parameters": {"operation": "CLEAN"}}))
        self.assertTrue(catalog("mocap_studio_ops"))
        validated = validate_operation({"kind": "mocap_studio_ops", "target": "scn:" + "a" * 32 + ":1", "parameters": {"operation": "HELP"}})
        self.assertEqual(validated["parameters"]["operation"], "HELP")
        validated_multi = validate_operation({
            "kind": "mocap_studio_ops",
            "target": "scn:" + "a" * 32 + ":1",
            "parameters": {
                "operation": "LIVE",
                "args": {
                    "action": "START",
                    "protocol": "XSENS_MVN",
                    "targets": ["HeroA", "HeroB"],
                    "actor_targets": {"xsens_0": "HeroA", "xsens_1": "HeroB"},
                },
            },
        })
        self.assertEqual(validated_multi["parameters"]["args"]["targets"], ["HeroA", "HeroB"])

        # Card layout LTR + RTL verification for AnimatorPackCard (MoCap tabs) and LightMixerCard (VCam tab)
        class _View:
            _font = _mono = 0
            def measure(self, text, size, _font=0):
                return len(str(text)) * 0.58 * float(size)
            def wrap(self, text, width, size, _font=0):
                raw = str(text or "")
                return [(raw, None)] if raw else []

        class _Host:
            def __init__(self):
                self.closed = None
                self.redraws = 0
            def close(self, reason):
                self.closed = reason
            def redraw(self):
                self.redraws += 1

        view = _View()
        calls = []
        ap_snap = animator_pack_card.Snapshot(armature_name="HeroRig", active_bone="Hips")
        ap_src = types.SimpleNamespace(
            snapshot=lambda: ap_snap,
            apply=lambda action, value, opts, host: (calls.append((action, value, opts)) or True, "success", action, ""),
        )
        ap_card = animator_pack_card.AnimatorPackCard(ap_src)
        host = _Host()
        for tab in ("mocap", "clean", "loops"):
            ap_card.select_target_tab(tab)
            self.assertTrue(ap_card.mocap_open)
            for rtl in (False, True):
                with mock.patch.object(ui_text, "is_rtl", lambda: rtl):
                    plan = ap_card.layout(view, 1280, 800, 1.0, kit.UiState())
                    self.assertGreater(plan.card[2], 200)
                    self.assertLessEqual(plan.card[3], 800)
        ap_card.act("mocap_protocol", "XSENS_MVN", host)
        ap_card.act("mocap_live_start", None, host)
        ap_card.act("mocap_clean_fix", None, host)
        ap_card.act("mocap_make_loop", None, host)
        self.assertEqual([c[0] for c in calls], ["mocap_live_start", "mocap_clean_fix", "mocap_make_loop"])
        self.assertEqual(calls[0][2]["mocap_protocol"], "XSENS_MVN")

        lm_calls = []
        lm_snap = light_mixer_card.Snapshot(
            channels=(light_mixer_card.MixerChannelItem("LG_Key", ev=0.0),),
            active_light="Key",
        )
        lm_src = types.SimpleNamespace(
            snapshot=lambda: lm_snap,
            apply=lambda action, value, opts, host: (lm_calls.append((action, value, opts)) or True, "success", action, ""),
        )
        lm_card = light_mixer_card.LightMixerCard(lm_src)
        lm_card.select_target_tab("vcam")
        self.assertEqual(lm_card.active_tab, "VCAM")
        for rtl in (False, True):
            with mock.patch.object(ui_text, "is_rtl", lambda: rtl):
                plan = lm_card.layout(view, 1280, 800, 1.0, kit.UiState())
                self.assertGreater(plan.card[2], 200)
                self.assertLessEqual(plan.card[3], 800)
        lm_card.act("vcam_start", None, host)
        lm_card.act("vcam_bake", None, host)
        lm_card.act("vcam_remove", None, host)
        self.assertEqual([c[0] for c in lm_calls], ["vcam_start", "vcam_bake", "vcam_remove"])

    def test_multi_person_protocols_companion_c3d_and_triangulation(self):
        from angelo_agent.studios.mocap_studio.blender.stage import decode_protocol_packets
        from angelo_agent.studios.mocap_studio.protocols.lz4 import compress_frame
        from angelo_agent.studios.mocap_studio.solve.markers import (
            solve_multi_actor_markers_to_skeletons,
            split_multi_actor_markers,
        )
        from angelo_agent.studios.mocap_studio.solve.triangulate import triangulate_multi_actor_sequence

        # 1. OptiTrack NatNet 4.1 multi-skeleton packet -> 2 distinct PoseFrames
        pkt_nn = encode_natnet_frame(
            frame_num=7,
            skeletons=[
                (101, [(1, (0.0, 1.0, 0.0), (0.0, 0.0, 0.0, 1.0), True)]),
                (202, [(1, (2.0, 1.0, 0.0), (0.0, 0.70710678, 0.0, 0.70710678), True)]),
            ],
        )
        nn_dec = NatNetDecoder()
        nn_frames = nn_dec.feed_multi(pkt_nn)
        self.assertEqual(len(nn_frames), 2)
        self.assertEqual([f.actor_id for f in nn_frames], ["natnet_skel_101", "natnet_skel_202"])
        self.assertAlmostEqual(nn_frames[1].joints["hips"].pos[0], 2.0, places=4)

        # 2. Rokoko v3 LZ4-compressed multi-actor JSON -> 2 distinct actors decoded via stage decoder
        rok_json = json.dumps({
            "version": 3,
            "scene": {
                "actors": [
                    {"name": "Alice", "body": {"hip": {"position": {"x": 0.0, "y": 1.0, "z": 0.0}, "rotation": {"x": 0.0, "y": 0.0, "z": 0.0, "w": 1.0}}}},
                    {"name": "Bob", "body": {"hip": {"position": {"x": 1.5, "y": 1.0, "z": 0.0}, "rotation": {"x": 0.0, "y": 0.7071, "z": 0.0, "w": 0.7071}}}},
                ],
            },
        }).encode("utf-8")
        rok_lz4 = compress_frame(rok_json)
        rok_frames = decode_protocol_packets("ROKOKO", rok_lz4, {})
        self.assertEqual([f.actor_id for f in rok_frames], ["Alice", "Bob"])

        # 3. CompanionServer multi-device pairing + multi-actor /api/frame
        gate = CaptureGate()
        gate.mint_user_grant("camera", interface="127.0.0.1", port=0, ttl_s=60.0)
        srv = CompanionServer(host="127.0.0.1", port=0, use_tls=False, gate=gate, mode="webcam")
        info = srv.start()
        try:
            base = info["base_url"]
            tok1 = srv.pairing.pair_token
            req1 = urllib.request.Request(
                f"{base}/api/pair",
                data=json.dumps({"token": tok1, "device_id": "phone_a"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req1, timeout=3) as resp:
                bearer = json.loads(resp.read().decode("utf-8"))["bearer"]
            # Mint a fresh single-use token for phone_b
            tok2 = srv.pairing.mint_additional_pair_token()
            req2 = urllib.request.Request(
                f"{base}/api/pair",
                data=json.dumps({"token": tok2, "device_id": "phone_b"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req2, timeout=3) as resp:
                self.assertTrue(json.loads(resp.read().decode("utf-8"))["ok"])
            self.assertEqual(set(srv.pairing.connected_devices.keys()), {"phone_a", "phone_b"})

            # Multi-actor POST /api/frame queues both actors
            req_multi = urllib.request.Request(
                f"{base}/api/frame",
                data=json.dumps({
                    "mode": "webcam",
                    "device_id": "cam_host",
                    "actors": [
                        {"actor_id": "person_0", "joints": {"hips": {"quat_wxyz": [1, 0, 0, 0], "pos": [0, 0, 1]}}},
                        {"actor_id": "person_1", "joints": {"hips": {"quat_wxyz": [0.7071, 0, 0, 0.7071], "pos": [1.5, 0, 1]}}},
                    ],
                }).encode("utf-8"),
                headers={"Content-Type": "application/json", "Authorization": f"Bearer {bearer}"},
            )
            with urllib.request.urlopen(req_multi, timeout=3) as resp:
                self.assertTrue(json.loads(resp.read().decode("utf-8"))["ok"])
            drained = srv.drain_poses()
            self.assertEqual([f.actor_id for f in drained], ["person_0", "person_1"])
        finally:
            srv.stop()

        # 4. Multi-actor C3D prefix grouping & independent skeleton solving
        labels = [
            "ActorA:LASI", "ActorA:RASI", "ActorA:LPSI", "ActorA:RPSI",
            "ActorB:LASI", "ActorB:RASI", "ActorB:LPSI", "ActorB:RPSI",
        ]
        groups = split_multi_actor_markers(labels)
        self.assertEqual(set(groups.keys()), {"ActorA", "ActorB"})
        n_f = 10
        base_a = np.array([(-0.1, -0.08, 0.95), (0.1, -0.08, 0.95), (-0.1, 0.08, 0.95), (0.1, 0.08, 0.95)])
        base_b = base_a + np.array((2.0, 0.0, 0.0))
        pts = np.zeros((n_f, 8, 3), dtype=np.float64)
        for fi in range(n_f):
            pts[fi, :4] = base_a + np.array((0.02 * fi, 0.0, 0.0))
            pts[fi, 4:] = base_b + np.array((-0.02 * fi, 0.0, 0.0))
        val = np.ones((n_f, 8), dtype=bool)
        solved_all = solve_multi_actor_markers_to_skeletons(pts, val, labels)
        self.assertEqual(set(solved_all.keys()), {"ActorA", "ActorB"})
        self.assertAlmostEqual(float(solved_all["ActorA"]["hips"][0][0, 0]), 0.0, delta=1e-4)
        self.assertAlmostEqual(float(solved_all["ActorB"]["hips"][0][0, 0]), 2.0, delta=1e-4)

        # 5. Multi-actor 4-camera triangulation
        K = np.array(((800.0, 0.0, 640.0), (0.0, 800.0, 360.0), (0.0, 0.0, 1.0)), dtype=np.float64)
        cams = []
        for idx, ang_deg in enumerate((-50.0, -15.0, 15.0, 50.0)):
            ang = math.radians(ang_deg)
            pos = np.array((4.0 * math.sin(ang), -4.0 * math.cos(ang), 1.6))
            fwd = (np.array((0.5, 0.0, 1.0)) - pos)
            fwd /= np.linalg.norm(fwd)
            right = np.cross(fwd, np.array((0.0, 0.0, 1.0)))
            right /= np.linalg.norm(right)
            down = np.cross(fwd, right)
            R = np.vstack((right, down, fwd))
            t = -R @ pos
            cams.append(CameraView(f"cam_{idx}", K, R, t))

        actors_true = {
            "p0": np.array([[[-0.5, 0.0, 1.0], [-0.5, 0.0, 0.5]]], dtype=np.float64),
            "p1": np.array([[[1.5, 0.2, 1.0], [1.5, 0.2, 0.5]]], dtype=np.float64),
        }
        actors_obs = {}
        for aid, gt in actors_true.items():
            uv = np.zeros((4, 1, 2, 2), dtype=np.float64)
            cf = np.ones((4, 1, 2), dtype=np.float64)
            for ci, cam in enumerate(cams):
                for ji in range(2):
                    xc = cam.R @ gt[0, ji] + cam.t
                    uv[ci, 0, ji] = (K[0, 0] * xc[0] / xc[2] + K[0, 2], K[1, 1] * xc[1] / xc[2] + K[1, 2])
            actors_obs[aid] = (uv, cf)
        tri = triangulate_multi_actor_sequence(cams, actors_obs)
        self.assertEqual(set(tri.keys()), {"p0", "p1"})
        for aid, gt in actors_true.items():
            err_mm = float(np.max(np.linalg.norm(tri[aid][0] - gt, axis=-1)) * 1000.0)
            self.assertLess(err_mm, 2.0)


class TestMultiCameraMultiPersonTTO(unittest.TestCase):
    """Comprehensive 13-invariant clean-room stress suite for multi-camera multi-person TTO."""

    @staticmethod
    def _make_K():
        return np.array(((900.0, 0.0, 640.0), (0.0, 900.0, 360.0), (0.0, 0.0, 1.0)), dtype=np.float64)

    @classmethod
    def _make_rig(cls, n_cams: int = 6, radius: float = 4.2):
        K = cls._make_K()
        cams = []
        for i in range(n_cams):
            ang = 2.0 * math.pi * i / n_cams + 0.17
            C = np.array((radius * math.cos(ang), radius * math.sin(ang), 1.65 + 0.25 * (i % 2)), dtype=np.float64)
            z = np.array((0.0, 0.0, 1.0), dtype=np.float64) - C
            z /= np.linalg.norm(z)
            x = np.cross(z, np.array((0.0, 0.0, 1.0), dtype=np.float64))
            x /= np.linalg.norm(x)
            y = np.cross(z, x)
            R = np.vstack((x, y, z))
            cams.append(CameraView(f"cam{i}", K.copy(), R, -R @ C))
        return cams

    @staticmethod
    def _make_mp33(center_xy, yaw: float, phase: float) -> np.ndarray:
        c, s = math.cos(yaw), math.sin(yaw)

        def rot(v):
            return np.array((c * v[0] - s * v[1] + center_xy[0], s * v[0] + c * v[1] + center_xy[1], v[2]), dtype=np.float64)

        sw = 0.18 * math.sin(phase)
        pts = np.zeros((33, 3), dtype=np.float64)
        for j in range(11):
            pts[j] = rot((0.02 * (j - 5), 0.05, 1.65 + 0.01 * (j % 3)))
        pts[11] = rot((-0.20, 0.0, 1.42))
        pts[12] = rot((0.20, 0.0, 1.42))
        pts[13] = rot((-0.32, sw, 1.15))
        pts[14] = rot((0.32, -sw, 1.15))
        pts[15] = rot((-0.35, 1.8 * sw, 0.90))
        pts[16] = rot((0.35, -1.8 * sw, 0.90))
        for j in (17, 19, 21):
            pts[j] = pts[15] + np.array((0.0, 0.03, -0.05))
        for j in (18, 20, 22):
            pts[j] = pts[16] + np.array((0.0, 0.03, -0.05))
        pts[23] = rot((-0.11, 0.0, 0.92))
        pts[24] = rot((0.11, 0.0, 0.92))
        pts[25] = rot((-0.12, -sw, 0.50))
        pts[26] = rot((0.12, sw, 0.50))
        pts[27] = rot((-0.12, -1.4 * sw, 0.08))
        pts[28] = rot((0.12, 1.4 * sw, 0.08))
        pts[29] = pts[27] + np.array((0.0, -0.04, -0.04))
        pts[30] = pts[28] + np.array((0.0, -0.04, -0.04))
        pts[31] = pts[27] + np.array((0.0, 0.12, -0.04))
        pts[32] = pts[28] + np.array((0.0, 0.12, -0.04))
        return pts

    def test_01_clean_room_hungarian_vs_bruteforce(self):
        import itertools
        from angelo_agent.studios.mocap_studio.solve.association import linear_sum_assignment

        rng = np.random.default_rng(7)
        for r, c in ((3, 3), (4, 4), (3, 5), (5, 3), (6, 6)):
            M = rng.uniform(0.0, 10.0, size=(r, c))
            M[0, 0] = np.inf
            ri, ci = linear_sum_assignment(M)
            got = sum(M[i, j] for i, j in zip(ri, ci))
            best = float("inf")
            if r <= c:
                for perm in itertools.permutations(range(c), r):
                    val = sum(M[i, perm[i]] for i in range(r))
                    if val < best:
                        best = val
            else:
                for perm in itertools.permutations(range(r), c):
                    val = sum(M[perm[j], j] for j in range(c))
                    if val < best:
                        best = val
            self.assertAlmostEqual(got, best, places=9)

    def test_02_analytical_jacobians_and_gauge_invariance(self):
        from angelo_agent.studios.mocap_studio.solve import association, tto_ba
        from angelo_agent.studios.mocap_studio.solve.triangulate import _project_undistorted_px

        K = self._make_K()
        R0 = tto_ba.so3_exp(np.array((0.15, -0.25, 0.08)))
        C0 = np.array((1.2, -0.8, -2.5))
        X0 = np.array((0.3, 0.4, 2.1))

        def proj(R, C, X):
            r, xc, z = tto_ba._compute_reproj_residuals(
                R[None], C[None], K[None], X[None],
                np.array([0]), np.array([0]), np.zeros((1, 2)),
            )
            return r[0], xc[0], z[0]

        _u0, xc0, z0 = proj(R0, C0, X0)
        inv_z = 1.0 / z0
        J_pi = np.array(((K[0, 0] * inv_z, 0.0, -K[0, 0] * xc0[0] * inv_z * inv_z),
                         (0.0, K[1, 1] * inv_z, -K[1, 1] * xc0[1] * inv_z * inv_z)))
        Jc = np.hstack((J_pi @ (-association.skew(xc0)), -(J_pi @ R0)))
        Jp = J_pi @ R0
        eps = 1e-7
        Jc_fd = np.zeros((2, 6))
        for i in range(3):
            dw = np.zeros(3); dw[i] = eps
            Jc_fd[:, i] = (proj(tto_ba.so3_exp(dw) @ R0, C0, X0)[0] - proj(tto_ba.so3_exp(-dw) @ R0, C0, X0)[0]) / (2 * eps)
            dC = np.zeros(3); dC[i] = eps
            Jc_fd[:, 3 + i] = (proj(R0, C0 + dC, X0)[0] - proj(R0, C0 - dC, X0)[0]) / (2 * eps)
        Jp_fd = np.zeros((2, 3))
        for i in range(3):
            dX = np.zeros(3); dX[i] = eps
            Jp_fd[:, i] = (proj(R0, C0, X0 + dX)[0] - proj(R0, C0, X0 - dX)[0]) / (2 * eps)
        self.assertLess(float(np.max(np.abs(Jc - Jc_fd))), 1e-5)
        self.assertLess(float(np.max(np.abs(Jp - Jp_fd))), 1e-5)

        # Similarity transform gauge invariance: scale + rotate + translate cameras & 3D points -> identical projections!
        cams = self._make_rig(4)
        rng = np.random.default_rng(11)
        X_pts = rng.uniform((-1.0, -1.0, 0.2), (1.0, 1.0, 1.8), size=(25, 3))
        s_sim = 2.35
        R_sim = tto_ba.so3_exp(np.array((0.4, -0.7, 0.9)))
        t_sim = np.array((3.1, -2.2, 1.4))
        cams_sim = []
        for cam in cams:
            C_s = s_sim * (R_sim @ cam.center_world) + t_sim
            R_s = cam.R @ R_sim.T
            cams_sim.append(CameraView(cam.cam_id, cam.K.copy(), R_s, -R_s @ C_s))
        X_sim = (s_sim * (R_sim @ X_pts.T).T) + t_sim[None, :]
        max_diff = 0.0
        for cam, cam_s in zip(cams, cams_sim):
            for p, ps in zip(X_pts, X_sim):
                u1, _ = _project_undistorted_px(cam, p)
                u2, _ = _project_undistorted_px(cam_s, ps)
                max_diff = max(max_diff, float(np.linalg.norm(u1 - u2)))
        self.assertLess(max_diff, 1e-9)

    def test_03_rough_extrinsics_6cam_3actor_recovery_and_corrupt_quarantine(self):
        from angelo_agent.studios.mocap_studio.solve import tto_ba, tto_pipeline
        from angelo_agent.studios.mocap_studio.solve.triangulate import _project_undistorted_px

        rng = np.random.default_rng(42)
        gt_cams = self._make_rig(6)
        n_frames = 30
        gt_actors = [
            np.stack([self._make_mp33((x0 + vx * f, y0 + vy * f), yaw + 0.01 * f, 0.25 * f + ai) for f in range(n_frames)], axis=0)
            for ai, (x0, y0, vx, vy, yaw) in enumerate([
                (-1.2, -0.6, 0.015, 0.005, 0.2),
                (0.0, 0.9, -0.01, -0.005, 2.2),
                (1.2, -0.3, -0.01, 0.01, -1.1),
            ])
        ]
        dbf = []
        for f in range(n_frames):
            f_cams = []
            for ci, cam in enumerate(gt_cams):
                dets = []
                for ai, pseq in enumerate(gt_actors):
                    if ai == 2 and ci >= 3:  # Partial visibility: P3 only seen by 3 of 6 cams
                        continue
                    uv = np.zeros((33, 2), dtype=np.float64)
                    cf = np.full(33, 0.92, dtype=np.float64)
                    for j in range(33):
                        if ci == 4:
                            uv[j] = rng.uniform(50.0, 900.0, size=2)
                        else:
                            p_uv, _ = _project_undistorted_px(cam, pseq[f, j])
                            uv[j] = p_uv + rng.normal(0.0, 1.5, size=2)
                    dets.append({"uv": uv, "conf": cf})
                rng.shuffle(dets)
                f_cams.append(dets)
            dbf.append(f_cams)

        noisy_cams = [gt_cams[0]]
        for cam in gt_cams[1:]:
            ax = rng.normal(size=3); ax /= np.linalg.norm(ax)
            ang = math.radians(float(rng.uniform(3.5, 8.0)))
            dC = rng.normal(size=3); dC = dC / np.linalg.norm(dC) * float(rng.uniform(0.10, 0.25))
            Rn = tto_ba.so3_exp(ax * ang) @ cam.R
            Cn = cam.center_world + dC
            noisy_cams.append(CameraView(cam.cam_id, cam.K.copy(), Rn, -Rn @ Cn))

        solved, ref_cams, rec = tto_pipeline.solve_multiview_multiperson_tto(
            noisy_cams, detections_by_frame=dbf, fps=30.0, trust="low", smoothing="balanced", time_budget_s=5.0,
        )
        self.assertEqual(len(solved), 3)
        self.assertLess(rec["reproj_px_after"]["median"], 2.25)
        self.assertGreater(rec["inlier_ratio_after"], 0.95)
        self.assertGreater(rec["tto"]["observability_min_eig"], 0.0)
        q_map = {q["cam_id"]: q["reason"] for q in rec["cameras"]["quarantined_cameras"]}
        self.assertEqual(q_map.get("cam4"), "CORRUPT")

        # Gauge-aligned relative camera pose errors < 0.5 deg and < 2.0 cm for all 5 non-corrupt cameras
        good_idx = [0, 1, 2, 3, 5]
        R_gt0, R_est0 = gt_cams[0].R, ref_cams[0].R
        C_gt0, C_est0 = gt_cams[0].center_world, ref_cams[0].center_world
        gt_rel = np.stack([R_gt0 @ (gt_cams[i].center_world - C_gt0) for i in good_idx])
        est_rel = np.stack([R_est0 @ (ref_cams[i].center_world - C_est0) for i in good_idx])
        scale_r = float(np.sum(gt_rel * est_rel) / max(1e-12, np.sum(est_rel * est_rel)))
        for i in good_idx[1:]:
            rot_err = math.degrees(float(np.linalg.norm(tto_ba.so3_log((ref_cams[i].R @ R_est0.T) @ (gt_cams[i].R @ R_gt0.T).T))))
            t_err_cm = float(np.linalg.norm(scale_r * (R_est0 @ (ref_cams[i].center_world - C_est0)) - R_gt0 @ (gt_cams[i].center_world - C_gt0))) * 100.0
            self.assertLess(rot_err, 0.5, f"cam{i} rot_err={rot_err:.3f}")
            self.assertLess(t_err_cm, 2.0, f"cam{i} trans_err={t_err_cm:.2f}")

    def test_04_partial_window_corruption_quarantine(self):
        from angelo_agent.studios.mocap_studio.solve import tto_pipeline
        from angelo_agent.studios.mocap_studio.solve.triangulate import _project_undistorted_px

        rng = np.random.default_rng(19)
        cams = self._make_rig(5)
        n_frames = 45
        gt = np.stack([self._make_mp33((0.02 * f - 0.4, 0.0, ), 0.1, 0.2 * f) for f in range(n_frames)], axis=0)
        uv = np.zeros((5, n_frames, 33, 2), dtype=np.float64)
        cf = np.full((5, n_frames, 33), 0.95, dtype=np.float64)
        for ci, cam in enumerate(cams):
            for f in range(n_frames):
                for j in range(33):
                    if ci == 4 and 15 <= f <= 29:
                        uv[ci, f, j] = rng.uniform(50.0, 900.0, size=2)
                    else:
                        p_uv, _ = _project_undistorted_px(cam, gt[f, j])
                        uv[ci, f, j] = p_uv + rng.normal(0.0, 1.0, size=2)
        solved, _ref, rec = tto_pipeline.solve_multiview_multiperson_tto(
            cams, pregrouped_actors={"A1": (uv, cf, None)}, fps=30.0, trust="high", refine_extrinsics=False, detect_sync=False,
        )
        q_rec = [q for q in rec["cameras"]["quarantined_cameras"] if q["cam_id"] == "cam4"]
        self.assertTrue(q_rec, rec["cameras"]["quarantined_cameras"])
        self.assertEqual(q_rec[0]["frames"], [[15, 29]])
        self.assertLess(rec["reproj_px_after"]["median"], 2.0)

    def test_05_desync_offset_recovery(self):
        from angelo_agent.studios.mocap_studio.solve import tto_ba
        from angelo_agent.studios.mocap_studio.solve.triangulate import _project_undistorted_px

        cams = self._make_rig(4)
        F_s, J_s = 40, 8
        X_sync = np.zeros((F_s, J_s, 3), dtype=np.float64)
        for f in range(F_s):
            for j in range(J_s):
                X_sync[f, j] = (0.6 * math.sin(0.2 * f + 0.1 * j), 0.5 * math.cos(0.17 * f), 0.5 + 0.15 * j)
        uv_s = np.zeros((4, F_s, J_s, 2), dtype=np.float64)
        cf_s = np.ones((4, F_s, J_s), dtype=np.float64)
        for c in range(4):
            for f in range(F_s):
                f_src = max(0, min(F_s - 1, f - 3)) if c == 3 else f
                for j in range(J_s):
                    uv_s[c, f, j], _ = _project_undistorted_px(cams[c], X_sync[f_src, j])
        _uv_al, _cf_al, sync_info = tto_ba.estimate_camera_sync_offsets(cams, uv_s, cf_s)
        self.assertEqual(list(sync_info.keys()), ["cam3"])
        self.assertEqual(sync_info["cam3"]["frames"], 3)
        self.assertAlmostEqual(sync_info["cam3"]["subframe"], 3.0, delta=0.25)

    def test_06_detection_order_shuffle_invariance_and_determinism(self):
        from angelo_agent.studios.mocap_studio.solve import tto_pipeline
        from angelo_agent.studios.mocap_studio.solve.triangulate import _project_undistorted_px

        cams = self._make_rig(4)
        n_frames = 12
        gt_actors = [
            np.stack([self._make_mp33((-0.9 + 0.01 * f, 0.0), 0.1, 0.2 * f) for f in range(n_frames)], axis=0),
            np.stack([self._make_mp33((0.9 - 0.01 * f, 0.2), -0.3, 0.2 * f + 1.0) for f in range(n_frames)], axis=0),
        ]

        def make_shuffled(seed_val):
            rng = np.random.default_rng(seed_val)
            dbf = []
            for f in range(n_frames):
                f_cams = []
                for cam in cams:
                    dets = []
                    for pseq in gt_actors:
                        uv = np.stack([_project_undistorted_px(cam, pseq[f, j])[0] for j in range(33)], axis=0)
                        dets.append({"uv": uv, "conf": np.full(33, 0.95)})
                    rng.shuffle(dets)
                    f_cams.append(dets)
                dbf.append(f_cams)
            return dbf

        s1, _c1, r1 = tto_pipeline.solve_multiview_multiperson_tto(cams, detections_by_frame=make_shuffled(101), fps=30.0, refine_extrinsics=False, seed=0)
        s2, _c2, r2 = tto_pipeline.solve_multiview_multiperson_tto(cams, detections_by_frame=make_shuffled(999), fps=30.0, refine_extrinsics=False, seed=0)
        self.assertEqual(list(s1.keys()), ["A1", "A2"])
        self.assertEqual(list(s2.keys()), ["A1", "A2"])
        for aid in ("A1", "A2"):
            self.assertLess(float(np.nanmax(np.abs(s1[aid][0] - s2[aid][0]))), 1e-10)
        self.assertEqual(r1["determinism"]["input_hash"], r2["determinism"]["input_hash"])

    def test_07_epipolar_ambiguity_2cam_vs_3cam(self):
        from angelo_agent.studios.mocap_studio.solve.association import match_detections_multiview_frame, prepare_detection
        from angelo_agent.studios.mocap_studio.solve.triangulate import _project_undistorted_px

        K = self._make_K()
        # cam0 and cam1 on X-axis at (-2, -4, 1.5) and (+2, -4, 1.5); both actors sit on the SAME horizontal epipolar plane z=1.5!
        def look_cam(cid, pos, target):
            z = np.asarray(target) - np.asarray(pos); z /= np.linalg.norm(z)
            x = np.cross(z, np.array((0.0, 0.0, 1.0))); x /= np.linalg.norm(x)
            y = np.cross(z, x); R = np.vstack((x, y, z))
            return CameraView(cid, K.copy(), R, -R @ np.asarray(pos))

        cam0 = look_cam("c0", (-2.0, -4.0, 1.2), (0.0, 0.0, 1.2))
        cam1 = look_cam("c1", (2.0, -4.0, 1.2), (0.0, 0.0, 1.2))
        cam2 = look_cam("c2", (0.0, -4.0, 3.6), (0.0, 0.0, 1.2))  # Out-of-plane 3rd camera breaks ambiguity!

        # Two identical-height actors offset purely along X (same epipolar line in cam0 & cam1)
        pA = self._make_mp33((-0.6, 0.0), 0.0, 0.0)
        pB = self._make_mp33((0.6, 0.0), 0.0, 0.0)

        def dets_for(cams_list):
            out = []
            for ci, cam in enumerate(cams_list):
                c_dets = []
                for di, pts in enumerate((pA, pB)):
                    uv = np.stack([_project_undistorted_px(cam, pts[j])[0] for j in range(33)], axis=0)
                    c_dets.append(prepare_detection(ci, di, cam, uv, np.full(33, 0.95)))
                out.append(c_dets)
            return out

        cl2, st2 = match_detections_multiview_frame([cam0, cam1], dets_for([cam0, cam1]), sigma_calib_px=2.0)
        self.assertGreater(st2["ambiguous_edges"], 0)
        self.assertEqual(len(cl2), 0)  # Ambiguous 2-view-only merges are forbidden (0 wrong merges!)

        cl3, st3 = match_detections_multiview_frame([cam0, cam1, cam2], dets_for([cam0, cam1, cam2]), sigma_calib_px=2.0)
        self.assertEqual(len(cl3), 2)  # 3rd non-coplanar view cleanly resolves both actors!

    def test_08_crossing_and_brief_occlusion_reid(self):
        from angelo_agent.studios.mocap_studio.solve import tto_pipeline
        from angelo_agent.studios.mocap_studio.solve.triangulate import _project_undistorted_px

        cams = self._make_rig(4)
        n_frames = 25
        # A1 moves left->right at y=-0.35; A2 moves right->left at y=+0.35 and disappears on frames 10..13 (4-frame occlusion)
        dbf = []
        for f in range(n_frames):
            p1 = self._make_mp33((-1.2 + 0.10 * f, -0.35), 0.0, 0.2 * f)
            p2 = self._make_mp33((1.2 - 0.10 * f, 0.35), math.pi, 0.2 * f + 0.5)
            f_cams = []
            for cam in cams:
                dets = [{"uv": np.stack([_project_undistorted_px(cam, p1[j])[0] for j in range(33)], axis=0), "conf": np.full(33, 0.95)}]
                if not (10 <= f <= 13):
                    dets.append({"uv": np.stack([_project_undistorted_px(cam, p2[j])[0] for j in range(33)], axis=0), "conf": np.full(33, 0.95)})
                f_cams.append(dets)
            dbf.append(f_cams)
        solved, _c, rec = tto_pipeline.solve_multiview_multiperson_tto(cams, detections_by_frame=dbf, fps=30.0, refine_extrinsics=False)
        self.assertEqual(list(solved.keys()), ["A1", "A2"])
        self.assertEqual(rec["association"]["id_switch_suspects"], 0)
        # Verify zero identity swap across crossing + 4-frame occlusion:
        # each actor keeps its constant Y lane and crosses cleanly from its start X to opposite end X!
        end_signs = set()
        for aid in ("A1", "A2"):
            xs = np.nanmean(solved[aid][0][:, :, 0], axis=1)
            ys = np.nanmean(solved[aid][0][:, :, 1], axis=1)
            self.assertLess(float(np.nanstd(ys)), 0.05)
            self.assertLess(float(xs[0] * xs[-1]), -0.8)  # crossed from -1.2 -> +1.2 or +1.2 -> -1.2
            end_signs.add(1 if xs[-1] > 0 else -1)
        self.assertEqual(end_signs, {-1, 1})

    def test_09_block_pentadiagonal_smoothing_invariants(self):
        from angelo_agent.studios.mocap_studio.solve import tto_smooth

        rng = np.random.default_rng(13)
        F_t = 20
        diag = np.zeros((1, F_t, 3, 3))
        sub1 = np.zeros((1, F_t - 1, 3, 3))
        sub2 = np.zeros((1, F_t - 2, 3, 3))
        rhs = rng.normal(size=(1, F_t, 3))
        M_dense = np.zeros((3 * F_t, 3 * F_t))
        for t in range(F_t):
            Q = rng.normal(size=(3, 3))
            L = Q.T @ Q + 0.5 * np.eye(3)
            diag[0, t] += L
            M_dense[3 * t:3 * t + 3, 3 * t:3 * t + 3] += L
        for t in range(1, F_t - 1):
            I3 = float(rng.uniform(0.5, 2.5)) * np.eye(3)
            for oi, ci in ((-1, 1.0), (0, -2.0), (1, 1.0)):
                for oj, cj in ((-1, 1.0), (0, -2.0), (1, 1.0)):
                    i, j = t + oi, t + oj
                    M_dense[3 * i:3 * i + 3, 3 * j:3 * j + 3] += ci * cj * I3
                    if i == j:
                        diag[0, i] += ci * cj * I3
                    elif i == j + 1:
                        sub1[0, j] += ci * cj * I3
                    elif i == j + 2:
                        sub2[0, j] += ci * cj * I3
        x_fast = tto_smooth.solve_block_pentadiagonal_3x3(diag, sub1, sub2, rhs)[0]
        x_dense = np.linalg.solve(M_dense, rhs[0].reshape(-1)).reshape(F_t, 3)
        self.assertLess(float(np.max(np.abs(x_fast - x_dense))), 1e-10)

        # Linear motion null space, 1-frame gap fill, >1.0s NaN gap, +30cm spike removal, 8 m/s punch velocity
        F, J, fps = 50, 33, 30.0
        t_arr = np.arange(F, dtype=np.float64) / fps
        X_lin = np.zeros((F, J, 3))
        for j in range(J):
            X_lin[:, j, 0] = 0.2 * j + 1.5 * t_arr
            X_lin[:, j, 1] = -0.3 + 0.7 * t_arr
            X_lin[:, j, 2] = 0.9 - 0.4 * t_arr
        Lam = np.broadcast_to(1e4 * np.eye(3), (F, J, 3, 3)).copy()
        val = np.ones((F, J), dtype=bool)
        X_sm, _, _ = tto_smooth.smooth_trajectory_block_pentadiagonal(X_lin, Lam, val, fps=fps)
        self.assertLess(float(np.max(np.abs(X_sm - X_lin))), 1e-9)

        # 1-frame gap exact + 35-frame (>1.0s) long gap left NaN
        val_g = val.copy(); val_g[10, 5] = False; val_g[8:43, 6] = False
        X_g = X_lin.copy(); X_g[10, 5] = np.nan; X_g[8:43, 6] = np.nan
        Lam_g = Lam.copy(); Lam_g[10, 5] = 0.0; Lam_g[8:43, 6] = 0.0
        X_go, val_go, _ = tto_smooth.smooth_trajectory_block_pentadiagonal(X_g, Lam_g, val_g, fps=fps)
        self.assertTrue(bool(val_go[10, 5]))
        self.assertLess(float(np.linalg.norm(X_go[10, 5] - X_lin[10, 5])), 1e-8)
        self.assertFalse(bool(np.any(val_go[8:43, 6])))
        self.assertTrue(bool(np.all(np.isnan(X_go[8:43, 6]))))

        # +30cm single-frame spike -> < 1cm residual
        X_spk = X_lin.copy(); X_spk[20, 11, 2] += 0.30
        X_so, _, st_s = tto_smooth.smooth_trajectory_block_pentadiagonal(X_spk, Lam, val, fps=fps)
        self.assertLess(float(np.linalg.norm(X_so[20, 11] - X_lin[20, 11])), 0.01)
        self.assertGreaterEqual(st_s["spikes_rejected"], 1)

        # 8 m/s wrist punch keeps >= 90% peak velocity
        X_p = np.zeros((30, J, 3))
        v_prof = 8.0 * np.exp(-0.5 * ((np.arange(30) - 15.0) / 2.2) ** 2)
        X_p[:, 15, 0] = np.cumsum(v_prof) / fps
        pv_in = float(np.max(np.linalg.norm(np.diff(X_p[:, 15], axis=0), axis=-1)) * fps)
        X_po, _, _ = tto_smooth.smooth_trajectory_block_pentadiagonal(X_p, Lam[:30], val[:30], fps=fps)
        pv_out = float(np.max(np.linalg.norm(np.diff(X_po[:, 15], axis=0), axis=-1)) * fps)
        self.assertGreaterEqual(pv_out / pv_in, 0.90)

    def test_10_capsule_anti_interpenetration_invariants(self):
        from angelo_agent.studios.mocap_studio.solve import capsules

        pts_a = np.stack([self._make_mp33((0.0, 0.0), 0.0, 0.0) for _ in range(8)], axis=0)
        pts_b = np.stack([self._make_mp33((0.18, 0.0), 0.0, 0.0) for _ in range(8)], axis=0)
        val_ab = {"A1": np.ones((8, 33), dtype=bool), "A2": np.ones((8, 33), dtype=bool)}

        # Non-exempt collision resolved <= 5mm with directional information mass split
        lam_a = np.broadcast_to(1000.0 * np.eye(3), (8, 33, 3, 3)).copy()
        lam_b = np.broadcast_to(10.0 * np.eye(3), (8, 33, 3, 3)).copy()
        out_c, st_c = capsules.resolve_multiperson_capsule_interpenetration(
            {"A1": pts_a, "A2": pts_b}, val_ab, actors_lambda={"A1": lam_a, "A2": lam_b}, iterations=10,
        )
        self.assertGreater(st_c["penetrations_before"], 0)
        self.assertEqual(st_c["penetrations_after"], 0)
        self.assertLessEqual(st_c["max_depth_cm_after"], 0.5)
        # Better-observed A1 moved much less than poorly-observed A2!
        move_a = float(np.mean(np.linalg.norm(out_c["A1"] - pts_a, axis=-1)))
        move_b = float(np.mean(np.linalg.norm(out_c["A2"] - pts_b, axis=-1)))
        self.assertLess(move_a, 0.05 * (move_a + move_b))

        # Explicit contact exemption -> bit-identical
        out_ex, _ = capsules.resolve_multiperson_capsule_interpenetration(
            {"A1": pts_a, "A2": pts_b}, val_ab, contact_anchors=[{"actor_a": "A1", "actor_b": "A2"}],
        )
        self.assertTrue(np.array_equal(out_ex["A1"], pts_a))
        self.assertTrue(np.array_equal(out_ex["A2"], pts_b))

        # Far-apart actors -> broadphase skip -> bit-identical
        pts_far = pts_b + np.array((4.0, 0.0, 0.0))
        out_far, st_far = capsules.resolve_multiperson_capsule_interpenetration({"A1": pts_a, "A2": pts_far}, val_ab)
        self.assertEqual(st_far["penetrations_before"], 0)
        self.assertTrue(np.array_equal(out_far["A1"], pts_a))
        self.assertTrue(np.array_equal(out_far["A2"], pts_far))

    def test_11_hard_safety_bound_rejects_40deg_delta(self):
        from angelo_agent.studios.mocap_studio.solve import tto_ba
        from angelo_agent.studios.mocap_studio.solve.triangulate import _project_undistorted_px

        rng = np.random.default_rng(23)
        gt_cams = self._make_rig(4)
        X_gt = rng.uniform((-1.0, -1.0, 0.2), (1.0, 1.0, 1.8), size=(50, 3))
        obs_pt = np.repeat(np.arange(50), 4)
        obs_cam = np.tile(np.arange(4), 50)
        obs_uv = np.stack([_project_undistorted_px(gt_cams[c], X_gt[p])[0] for p, c in zip(obs_pt, obs_cam)], axis=0)
        obs_w = np.full(len(obs_pt), 1.0 / 4.0)

        # Perturb cam3 by 40 degrees -> exceeds high/medium max_deg=15 deg -> must emit EXTRINSIC_DELTA_REJECTED & revert cam3!
        bad_cams = list(gt_cams)
        R_bad = tto_ba.so3_exp(np.array((0.0, math.radians(40.0), 0.0))) @ gt_cams[3].R
        bad_cams[3] = CameraView("cam3", gt_cams[3].K.copy(), R_bad, -R_bad @ gt_cams[3].center_world)
        ref_cams, _Xr, info = tto_ba.run_schur_tto_ba(
            bad_cams, X_gt.copy(), obs_pt, obs_cam, obs_uv, obs_w,
            prior_cameras=bad_cams, trust="low", robust_mode="gnc", max_iters=35,
        )
        warn_codes = [w["code"] for w in info["warnings"]]
        self.assertIn("EXTRINSIC_DELTA_REJECTED", warn_codes)
        # Reverted camera must stay at its prior (not silently clamped to 25 deg!)
        delta_deg = math.degrees(float(np.linalg.norm(tto_ba.so3_log(ref_cams[3].R @ bad_cams[3].R.T))))
        self.assertLess(delta_deg, 1e-6)

    def test_12_diagnose_mode_and_actor_height_scale(self):
        from angelo_agent.studios.mocap_studio.solve import tto_pipeline
        from angelo_agent.studios.mocap_studio.solve.triangulate import _project_undistorted_px

        cams = self._make_rig(4)
        n_frames = 10
        gt = np.stack([self._make_mp33((0.0, 0.0), 0.0, 0.2 * f) for f in range(n_frames)], axis=0)
        dbf = [
            [[{"uv": np.stack([_project_undistorted_px(cam, gt[f, j])[0] for j in range(33)], axis=0), "conf": np.full(33, 0.95)}] for cam in cams]
            for f in range(n_frames)
        ]
        _s_diag, _c_diag, rec_diag = tto_pipeline.solve_multiview_multiperson_tto(cams, detections_by_frame=dbf, fps=30.0, diagnose=True)
        self.assertTrue(rec_diag["diagnose_only"])
        self.assertIn("reproj_px_after", rec_diag)

        s_sc, _c_sc, rec_sc = tto_pipeline.solve_multiview_multiperson_tto(cams, detections_by_frame=dbf, fps=30.0, actor_height_m=1.80)
        self.assertEqual(rec_sc["cameras"]["scale_source"], "actor_height")
        self.assertAlmostEqual(rec_sc["per_actor"]["A1"]["height_m"], 1.80, delta=0.05)

    def test_13_commercial_safety_forbidden_dependency_audit(self):
        import ast

        solve_dir = Path(__file__).resolve().parents[3] / "scripts/addons_core/angelo_agent/studios/mocap_studio/solve"
        banned = {"scipy", "torch", "smpl", "smplx", "mamma", "cv2", "mediapipe"}
        for fname in ("association.py", "tto_ba.py", "tto_smooth.py", "capsules.py", "tto_pipeline.py"):
            tree = ast.parse((solve_dir / fname).read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        top = alias.name.split(".")[0].lower()
                        self.assertNotIn(top, banned, f"Forbidden import {top} in {fname}")
                elif isinstance(node, ast.ImportFrom) and node.module:
                    top = node.module.split(".")[0].lower()
                    self.assertNotIn(top, banned, f"Forbidden from-import {top} in {fname}")

    def test_14_reposed_camera_survives_s6_and_mid_take_bump_quarantined(self):
        from angelo_agent.studios.mocap_studio.solve import tto_ba, tto_pipeline
        from angelo_agent.studios.mocap_studio.solve.triangulate import _project_undistorted_px

        rng = np.random.default_rng(140)
        gt_cams = self._make_rig(5)

        # Part A: Whole-take misplaced cam4 (25 deg + 0.6 m -> exceeds medium trust 15 deg / 0.5 m)
        # Must be REPOSED and SURVIVE Stage S6 without reverting to broken init_cameras!
        n_f = 20
        gt_actor = np.stack([self._make_mp33((0.02 * f - 0.2, 0.1 * math.sin(0.2 * f)), 0.1 * f, 0.25 * f) for f in range(n_f)], axis=0)
        uv_a = np.zeros((5, n_f, 33, 2), dtype=np.float64)
        cf_a = np.full((5, n_f, 33), 0.95, dtype=np.float64)
        for ci, cam in enumerate(gt_cams):
            for f in range(n_f):
                for j in range(33):
                    uv_a[ci, f, j] = _project_undistorted_px(cam, gt_actor[f, j])[0] + rng.normal(0.0, 0.8, size=2)

        bad_cams = list(gt_cams)
        R_bad = tto_ba.so3_exp(np.array((0.0, math.radians(25.0), 0.0))) @ gt_cams[4].R
        C_bad = gt_cams[4].center_world + np.array((0.45, -0.35, 0.15))
        bad_cams[4] = CameraView("cam4", gt_cams[4].K.copy(), R_bad, -R_bad @ C_bad)

        _sol, ref_cams, rec = tto_pipeline.solve_multiview_multiperson_tto(
            bad_cams, pregrouped_actors={"A1": (uv_a, cf_a, None)},
            fps=30.0, trust="medium", refine_extrinsics=True, detect_sync=False, time_budget_s=5.0,
        )
        self.assertLess(rec["reproj_px_after"]["median"], 2.5, rec)
        # cam4 must stay near its true pose (NOT reverted back 25 deg by S6!)
        rot_err_deg = math.degrees(float(np.linalg.norm(tto_ba.so3_log(ref_cams[4].R @ gt_cams[4].R.T))))
        self.assertLess(rot_err_deg, 2.0, f"cam4 reverted or failed repose: rot_err={rot_err_deg:.2f} deg")

        # Part B: Mid-take camera bump at frame 18 (clean on 0..17, bumped 35 deg on 18..35)
        n_fb = 36
        gt_b = np.stack([self._make_mp33((0.015 * f - 0.25, 0.0), 0.05 * f, 0.2 * f) for f in range(n_fb)], axis=0)
        R_bump = tto_ba.so3_exp(np.array((0.0, math.radians(35.0), 0.0))) @ gt_cams[4].R
        cam4_bumped = CameraView("cam4", gt_cams[4].K.copy(), R_bump, -R_bump @ gt_cams[4].center_world)
        uv_b = np.zeros((5, n_fb, 33, 2), dtype=np.float64)
        cf_b = np.full((5, n_fb, 33), 0.95, dtype=np.float64)
        for ci, cam in enumerate(gt_cams):
            for f in range(n_fb):
                use_cam = cam4_bumped if (ci == 4 and f >= 18) else cam
                for j in range(33):
                    uv_b[ci, f, j] = _project_undistorted_px(use_cam, gt_b[f, j])[0] + rng.normal(0.0, 0.8, size=2)
        _sb, _rcb, rec_b = tto_pipeline.solve_multiview_multiperson_tto(
            gt_cams, pregrouped_actors={"A1": (uv_b, cf_b, None)},
            fps=30.0, trust="high", refine_extrinsics=True, detect_sync=False, time_budget_s=4.0,
        )
        q_b = [q for q in rec_b["cameras"]["quarantined_cameras"] if q["cam_id"] == "cam4"]
        self.assertTrue(q_b, rec_b["cameras"]["quarantined_cameras"])
        self.assertEqual(q_b[0]["reason"], "CORRUPT")
        self.assertLess(rec_b["reproj_px_after"]["median"], 2.0)

    def test_15_corrupt_cam0_does_not_corrupt_rig_in_s1(self):
        from angelo_agent.studios.mocap_studio.solve import tto_ba, tto_pipeline
        from angelo_agent.studios.mocap_studio.solve.triangulate import _project_undistorted_px

        rng = np.random.default_rng(155)
        gt_cams = self._make_rig(5)
        n_f = 14
        gt_a = np.stack([self._make_mp33((-0.4 + 0.02 * f, 0.1), 0.1, 0.25 * f) for f in range(n_f)], axis=0)
        dbf = []
        for f in range(n_f):
            fc = []
            for cam in gt_cams:
                uv = np.stack([_project_undistorted_px(cam, gt_a[f, j])[0] + rng.normal(0.0, 0.8, size=2) for j in range(33)], axis=0)
                fc.append([{"uv": uv, "conf": np.full(33, 0.95)}])
            dbf.append(fc)

        # Corrupt cam0 ITSELF by 45 deg + 1.2 m while cam1..cam4 remain calibrated!
        bad_cams = list(gt_cams)
        R_bad0 = tto_ba.so3_exp(np.array((math.radians(45.0), 0.0, 0.0))) @ gt_cams[0].R
        C_bad0 = gt_cams[0].center_world + np.array((0.8, -0.7, 0.5))
        bad_cams[0] = CameraView("cam0", gt_cams[0].K.copy(), R_bad0, -R_bad0 @ C_bad0)

        sol, _rc, rec = tto_pipeline.solve_multiview_multiperson_tto(
            bad_cams, detections_by_frame=dbf, fps=30.0, trust="low", refine_extrinsics=True, time_budget_s=5.0,
        )
        self.assertEqual(len(sol), 1)
        self.assertLess(rec["reproj_px_after"]["median"], 3.0, rec)

    def test_16_unobserved_active_camera_triggers_weakly_observed_warning(self):
        from angelo_agent.studios.mocap_studio.solve import tto_ba
        from angelo_agent.studios.mocap_studio.solve.triangulate import _project_undistorted_px

        rng = np.random.default_rng(166)
        cams = self._make_rig(4)
        X_gt = rng.uniform((-0.8, -0.8, 0.3), (0.8, 0.8, 1.7), size=(30, 3))
        # Observations ONLY from cams 0, 1, 2; cam3 has ZERO observations and is NOT excluded!
        obs_pt = np.repeat(np.arange(30), 3)
        obs_cam = np.tile(np.array([0, 1, 2]), 30)
        obs_uv = np.stack([_project_undistorted_px(cams[c], X_gt[p])[0] for p, c in zip(obs_pt, obs_cam)], axis=0)
        obs_w = np.full(len(obs_pt), 1.0 / 4.0)
        _rc, _Xr, info = tto_ba.run_schur_tto_ba(cams, X_gt.copy(), obs_pt, obs_cam, obs_uv, obs_w, max_iters=5)
        warn_codes = [w["code"] for w in info["warnings"]]
        self.assertIn("EXTRINSICS_WEAKLY_OBSERVED", warn_codes)
        self.assertLess(info["observability_min_eig"], 1e-2)

    def test_17_c3d_28marker_boundary_clocksync_single_obs_and_subframe_sync(self):
        from angelo_agent.studios.mocap_studio.solve import tto_ba
        from angelo_agent.studios.mocap_studio.solve.triangulate import _project_undistorted_px

        # 1. C3D 28-marker write/read across 512-byte parameter block boundary (Intel, DEC, SGI)
        n_m = 28
        labels = [f"Marker_{i:02d}" for i in range(n_m)]
        pts = np.zeros((6, n_m, 3), dtype=np.float64)
        for f in range(6):
            for m in range(n_m):
                pts[f, m] = (0.05 * m, -0.1 * f, 0.5 + 0.02 * m)
        with tempfile.TemporaryDirectory() as td:
            for proc in (PROC_INTEL, PROC_DEC, PROC_SGI):
                fp = Path(td) / f"b28_{proc}.c3d"
                write_c3d(fp, labels, pts, fps=60.0, processor=proc, units="mm", use_float=True)
                tr = read_c3d(fp)
                self.assertEqual(tr.labels, labels)
                self.assertEqual(tr.points.shape, (6, n_m, 3))
                np.testing.assert_allclose(tr.points, pts, atol=1e-3)

        # 2. clocksync single-observation joint + duplicate timestamps must not crash or NaN out
        ts = np.array([0.0, 0.0, 0.1, 0.2], dtype=np.float64)
        p2d = np.array([
            [[10.0, 20.0], [50.0, 60.0]],
            [[12.0, 22.0], [np.nan, np.nan]],
            [[20.0, 30.0], [np.nan, np.nan]],
            [[30.0, 40.0], [np.nan, np.nan]],
        ], dtype=np.float64)
        cf = np.array([[0.9, 0.9], [0.5, 0.0], [0.9, 0.0], [0.9, 0.0]], dtype=np.float64)
        out_p, out_c = resample_tracks_to_common_time(ts, p2d, cf, np.array([0.0, 0.05, 0.1]))
        np.testing.assert_allclose(out_p[0, 1], (50.0, 60.0))
        np.testing.assert_allclose(out_p[0, 0], (10.0, 20.0))
        self.assertGreater(out_c[0, 1], 0.8)

        # 3. Subframe sync recovery (2.5-frame shift on cam3 with sparse valid mask)
        cams = self._make_rig(4)
        F_s, J_s = 36, 6
        X_s = np.zeros((F_s, J_s, 3), dtype=np.float64)
        for f in range(F_s):
            for j in range(J_s):
                X_s[f, j] = (0.7 * math.sin(0.22 * f + 0.15 * j), 0.5 * math.cos(0.18 * f), 0.6 + 0.15 * j)
        uv_s = np.zeros((4, F_s, J_s, 2), dtype=np.float64)
        cf_s = np.ones((4, F_s, J_s), dtype=np.float64)
        for c in range(4):
            for f in range(F_s):
                if c == 3:
                    f_f = max(0.0, min(float(F_s - 1), float(f) - 2.5))
                    i0 = int(math.floor(f_f))
                    i1 = min(F_s - 1, i0 + 1)
                    a = f_f - i0
                    X_use = (1.0 - a) * X_s[i0] + a * X_s[i1]
                else:
                    X_use = X_s[f]
                for j in range(J_s):
                    uv_s[c, f, j], _ = _project_undistorted_px(cams[c], X_use[j])
        cf_s[3, 15, :] = 0.0  # Sparse invalid frame on cam3 must not corrupt interpolation
        uv_s[3, 15, :] = np.nan
        uv_al, cf_al, sinfo = tto_ba.estimate_camera_sync_offsets(cams, uv_s, cf_s)
        self.assertIn("cam3", sinfo)
        self.assertAlmostEqual(sinfo["cam3"]["subframe"], 2.5, delta=0.35)
        self.assertTrue(bool(np.all(np.isfinite(uv_al[3][cf_al[3] > 0.0]))))

    def test_18_security_hardening_gate_pairing_lan_and_readonly_matrix(self):
        from unittest import mock
        from angelo_agent import action_signature_card, agent_catalog_examples
        from angelo_agent.action_catalog import validate_operation
        from angelo_agent.studios.mocap_studio.capture import server as srv_mod

        # 1. CaptureGate: empty interface == wildcard 0.0.0.0; loopback grant MUST NOT satisfy empty interface!
        g = CaptureGate()
        g.mint_user_grant("udp_listen", interface="127.0.0.1", port=0, ttl_s=60.0)
        with self.assertRaises(GrantDeniedError):
            g.require("udp_listen", interface="", port=39539)
        g.mint_user_grant("udp_listen", interface="0.0.0.0", port=0, ttl_s=60.0)
        self.assertIsNotNone(g.require("udp_listen", interface="", port=39539))

        # 2. Per-device bearer tokens + independent revoke_device
        sess = create_pairing_session(["192.168.1.10"], 8765)
        tok_a = sess.exchange_pair_token(sess.pair_token, device_id="phone_a")
        t2 = sess.mint_additional_pair_token()
        tok_b = sess.exchange_pair_token(t2, device_id="phone_b")
        self.assertIsNotNone(tok_a)
        self.assertIsNotNone(tok_b)
        self.assertNotEqual(tok_a, tok_b)
        self.assertTrue(sess.revoke_device("phone_a"))
        self.assertFalse(sess.verify_bearer(tok_a))
        self.assertTrue(sess.verify_bearer(tok_b))

        # 3. CompanionServer 0.0.0.0 auto-discovers real LAN IPs (never 0.0.0.0) & fails closed without TLS
        g2 = CaptureGate()
        g2.mint_user_grant("lan_server", interface="0.0.0.0", port=0, ttl_s=60.0)
        srv = CompanionServer(host="0.0.0.0", port=0, use_tls=True, allow_insecure_lan=False, gate=g2)
        self.assertTrue(srv.lan_ips)
        self.assertNotIn("0.0.0.0", srv.lan_ips)
        with mock.patch.object(srv_mod, "generate_ephemeral_lan_tls", return_value=None):
            with self.assertRaises(RuntimeError):
                srv.start()

        # 4. Conditional read-only classification (both agent_catalog_examples & action_v400_registry) + domain
        ro_cases = [
            {"kind": "mocap_studio_ops", "parameters": {"operation": "TRIANGULATE", "args": {"diagnose": True}}},
            {"kind": "mocap_studio_ops", "parameters": {"operation": "CLEAN", "args": {"mode": "CHECK"}}},
            {"kind": "mocap_studio_ops", "parameters": {"operation": "CONTACTS", "args": {"mode": "DETECT"}}},
            {"kind": "mocap_studio_ops", "parameters": {"operation": "LIVE", "args": {"action": "STATUS"}}},
            {"kind": "mocap_studio_ops", "parameters": {"operation": "VCAM", "args": {"mode": "STATUS"}}},
            {"kind": "mocap_studio_ops", "parameters": {"operation": "LAYER", "args": {"mode": "LIST"}}},
        ]
        rw_cases = [
            {"kind": "mocap_studio_ops", "parameters": {"operation": "TRIANGULATE", "args": {"diagnose": False}}},
            {"kind": "mocap_studio_ops", "parameters": {"operation": "CLEAN", "args": {"mode": "FIX"}}},
            {"kind": "mocap_studio_ops", "parameters": {"operation": "CONTACTS", "args": {"mode": "PIN"}}},
            {"kind": "mocap_studio_ops", "parameters": {"operation": "LIVE", "args": {"action": "START"}}},
            {"kind": "mocap_studio_ops", "parameters": {"operation": "VCAM", "args": {"mode": "BAKE"}}},
            {"kind": "mocap_studio_ops", "parameters": {"operation": "LAYER", "args": {"mode": "CREATE_OFFSET"}}},
        ]
        for op_d in ro_cases:
            self.assertTrue(agent_catalog_examples.is_read_only_operation(op_d), op_d)
            self.assertTrue(action_v400_registry.v400_read_only_target(op_d), op_d)
        for op_d in rw_cases:
            self.assertFalse(agent_catalog_examples.is_read_only_operation(op_d), op_d)
            self.assertFalse(action_v400_registry.v400_read_only_target(op_d), op_d)
        self.assertEqual(action_signature_card.classify_domain("mocap_studio_ops"), "Animation, Keyframes & NLA")

        # 5. Schema accepts nullable optional args and 100-item contact_anchors frames list
        v_op = validate_operation({
            "kind": "mocap_studio_ops",
            "target": "scn:" + "a" * 32 + ":1",
            "parameters": {
                "operation": "TRIANGULATE",
                "args": {
                    "session_path": None,
                    "contact_anchors": [{"actor_a": "A1", "actor_b": "A2", "frames": list(range(100))}],
                },
            },
        })
        self.assertEqual(len(v_op["parameters"]["args"]["contact_anchors"][0]["frames"]), 100)

    def test_19_lift_preserves_calibrated_elevation_and_holds_missing_joints(self):
        # Actor standing on an elevated 0.8 m box in Blender space, with left elbow NaN on frames 2..4
        pose = np.stack([self._make_mp33((0.0, 0.0), 0.0, 0.0) for _ in range(5)], axis=0)
        pose[:, :, 2] += 0.80  # Elevated platform!
        val = np.ones((5, 33), dtype=bool)
        pose[2:5, 13] = np.nan
        val[2:5, 13] = False
        r_quats, root_p, _ = lift_mediapipe_holistic_sequence(pose, already_blender_space=True, valid=val)
        # Must preserve true elevated Z (~1.72 m), NOT collapse down to floor_z=0!
        self.assertGreater(float(root_p[0, 2]), 1.65)
        # Missing elbow on frames 2..4 must hold valid frame 1 rotation cleanly (no NaN, no origin snap!)
        np.testing.assert_allclose(r_quats["leftUpperArm"][2], r_quats["leftUpperArm"][1], atol=1e-6)
        self.assertTrue(bool(np.all(np.isfinite(r_quats["leftUpperArm"]))))

    def test_20_mono_pose_tracking_camera_root_and_rigid_clip_validation(self):
        from angelo_agent import motion_clip
        from angelo_agent.studios.mocap_studio.solve.mono_pose import (
            build_rigid_motion_clip,
            solve_camera_space_root,
            track_actors_image_space,
        )

        # 1. Unison dancers (identical poses, distinct torso color histograms) across 120 frames: ZERO swaps!
        hist_a = np.array([1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0], dtype=np.float64)
        hist_b = np.array([0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0], dtype=np.float64)
        base_img = np.full((33, 3), 0.5, dtype=np.float64)
        base_img[11] = (0.45, 0.35, 0.0)
        base_img[12] = (0.55, 0.35, 0.0)
        base_img[23] = (0.47, 0.55, 0.0)
        base_img[24] = (0.53, 0.55, 0.0)
        base_img[27] = (0.47, 0.85, 0.0)
        base_img[28] = (0.53, 0.85, 0.0)
        frames_dets = []
        for fi in range(120):
            dx = 0.05 * math.sin(fi * 0.1)
            p_left = base_img.copy()
            p_left[:, 0] -= 0.22 - dx
            p_right = base_img.copy()
            p_right[:, 0] += 0.22 + dx
            d_left = {"pose_img_33": p_left, "torso_hist": hist_a, "tag": "A"}
            d_right = {"pose_img_33": p_right, "torso_hist": hist_b, "tag": "B"}
            # Alternate detection listing order every frame to stress-test matcher!
            frames_dets.append([d_left, d_right] if fi % 2 == 0 else [d_right, d_left])
        tracks = track_actors_image_space(frames_dets, fps=30.0, max_actors=2)
        self.assertEqual(len(tracks), 2)
        self.assertEqual(len(tracks[0]), 120)
        self.assertEqual(len(tracks[1]), 120)
        self.assertTrue(all(d["tag"] == "A" for _f, d in tracks[0]))
        self.assertTrue(all(d["tag"] == "B" for _f, d in tracks[1]))

        # 2. Expired-track re-entry rejection: different-appearance person after >1.0s starts a new track!
        frames_re = []
        for fi in range(10):
            frames_re.append([{"pose_img_33": base_img.copy(), "torso_hist": hist_a, "tag": "A"}])
        for _ in range(35):  # > 1.0s gap at 30 fps -> track expires!
            frames_re.append([])
        for fi in range(10):
            frames_re.append([{"pose_img_33": base_img.copy(), "torso_hist": hist_b, "tag": "B"}])
        tracks_re = track_actors_image_space(frames_re, fps=30.0, max_actors=2, max_gap_s=1.0)
        self.assertEqual(len(tracks_re), 2)

        # 3. Camera-space root WLS+GN solve & moving-camera IN_PLACE guard
        n_f = 30
        pw = np.zeros((n_f, 33, 3), dtype=np.float64)
        pi = np.zeros((n_f, 33, 3), dtype=np.float64)
        f_px, cx, cy = 1000.0, 640.0, 360.0
        for fi in range(n_f):
            p_bl = self._make_mp33((0.0, 0.0), 0.0, 0.15 * fi)
            # Convert Blender Z-up -Y-fwd -> MediaPipe hip-centered Y-down +Z-away
            hips_bl = 0.5 * (p_bl[23] + p_bl[24])
            rel_bl = p_bl - hips_bl[None, :]
            pw_mp = np.stack((rel_bl[:, 0], -rel_bl[:, 2], -rel_bl[:, 1]), axis=-1)
            pw[fi] = pw_mp
            t_true = np.array((0.02 * fi, 0.0, 3.0 + 0.01 * fi), dtype=np.float64)
            cam_pts = pw_mp + t_true[None, :]
            pi[fi, :, 0] = (f_px * cam_pts[:, 0] / cam_pts[:, 2] + cx) / 1280.0
            pi[fi, :, 1] = (f_px * cam_pts[:, 1] / cam_pts[:, 2] + cy) / 720.0
        root_bl, meta = solve_camera_space_root(
            pw, pi, width=1280, height=720, fps=30.0, focal_px=f_px, actor_height_m=1.70,
        )
        self.assertEqual(root_bl.shape, (n_f, 3))
        self.assertTrue(bool(np.all(np.isfinite(root_bl))))
        # Background motion above threshold forces IN_PLACE with warning
        root_mv, meta_mv = solve_camera_space_root(
            pw, pi, width=1280, height=720, fps=30.0, focal_px=f_px, background_motion_px=12.0,
        )
        self.assertEqual(meta_mv["root_motion"], "IN_PLACE")
        self.assertIn("CAMERA_MOTION_DETECTED", meta_mv["warnings"])

        # 4. Rigid FK build_rigid_motion_clip passes motion_clip.from_data() with 0% bone stretch + BREAKDOWN mask
        vis = np.ones((n_f, 33), dtype=np.float64)
        vis[10:14, 15] = 0.0  # 4-frame left wrist dropout (<= 0.25s) -> interpolated BREAKDOWN
        hdr, arrs, _meta = build_rigid_motion_clip(
            pw, pose_img_33=pi, vis_33=vis, fps=30.0, width=1280, height=720,
        )
        mc = motion_clip.from_data(hdr, arrs)
        self.assertEqual(mc.fps, 30.0)
        self.assertEqual(mc.positions.shape[0], n_f)
        # Verify 0% bone stretch on thigh & upper arm across all frames
        j_idx = {nm: i for i, nm in enumerate(mc.joints)}
        for a, b in (("thigh.L", "shin.L"), ("upper_arm.L", "forearm.L")):
            lens = np.linalg.norm(mc.positions[:, j_idx[b]] - mc.positions[:, j_idx[a]], axis=-1)
            self.assertLess(float(np.max(lens) - np.min(lens)), 1e-4)
        self.assertTrue(bool(np.any(arrs["breakdown_mask"])))

    def test_21_face_fuse_convex_bound_and_face_router_nnls(self):
        from angelo_agent.studios.mocap_studio.solve.face_fuse import fuse_visual_and_audio_face
        from angelo_agent.studios.mocap_studio.blender.face_router import (
            lid_follow_from_gaze,
            solve_vrm_vowels_nnls,
        )

        rng = np.random.default_rng(9)
        n_f = 40
        vis_oxr = rng.uniform(0.0, 1.0, size=(n_f, 68)).astype(np.float32)
        aud_oxr = rng.uniform(0.0, 1.0, size=(n_f, 68)).astype(np.float32)
        conf = rng.uniform(0.0, 1.0, size=(n_f,)).astype(np.float32)
        closure = np.full((n_f,), 0.8, dtype=np.float32)
        fused = fuse_visual_and_audio_face(vis_oxr, conf, aud_oxr, audio_closure=closure)
        # Convex bound: fused mouth weights NEVER exceed max(visual, audio)
        self.assertTrue(bool(np.all(fused <= np.maximum(vis_oxr, aud_oxr) + 1e-5)))
        # Closure attenuation applies ONLY when conf < 0.6; check high-conf JawDrop equals exact convex blend!
        hi_c = conf >= 0.6
        if np.any(hi_c):
            from angelo_agent.studios.gnm_head.openxr_bridge import OPENXR_68_EXPRESSIONS
            jd_idx = OPENXR_68_EXPRESSIONS.index("JawDrop")
            expected_hi = conf[hi_c] * vis_oxr[hi_c, jd_idx] + (1.0 - conf[hi_c]) * aud_oxr[hi_c, jd_idx]
            np.testing.assert_allclose(fused[hi_c, jd_idx], expected_hi, atol=1e-5)
        # Tongue (indices 63..67) and eyes/brows strictly untouched by audio!
        np.testing.assert_allclose(fused[:, 63:68], vis_oxr[:, 63:68], atol=1e-6)
        np.testing.assert_allclose(fused[:, 0:4], vis_oxr[:, 0:4], atol=1e-6)

        # Joint box-constrained NNLS VRM vowel solver: pure jawOpen fires 'aa' cleanly, NOT all 5 vowels!
        v_aa = solve_vrm_vowels_nnls({"jawOpen": 0.85})
        self.assertGreater(v_aa["aa"], 0.50)
        for other in ("ih", "ou", "ee", "oh"):
            self.assertLess(v_aa[other], 0.25, (other, v_aa))
        # Blink fades analytic eyelid follow to zero when fully blinking
        lids_open = lid_follow_from_gaze(0.0, -0.4, 0.0, -0.4, blink_l=0.0, blink_r=0.0)
        lids_closed = lid_follow_from_gaze(0.0, -0.4, 0.0, -0.4, blink_l=1.0, blink_r=1.0)
        self.assertGreater(lids_open["EyesLookDownL"], 0.1)
        self.assertAlmostEqual(lids_closed["EyesLookDownL"], 0.0, places=6)

    def test_22_video_capture_3os_lockfiles_grants_offline_and_video_tab_ui(self):
        import os
        import types
        from unittest import mock
        from angelo_agent import (
            action_v400_registry,
            animator_pack_card,
            card_kit as kit,
            grant_guard,
            motion_engine,
            motion_models,
            motion_setup,
            ui_text,
        )
        from angelo_agent.studios.mocap_studio.spec import MOCAP_OP_HELP, MOCAP_STUDIO_OPS

        repo_root = Path(__file__).resolve().parents[3]
        # 1. All 3 OS video_capture lockfiles exist, pin sha256, include opencv-python-headless, and exclude bloat
        for os_tag in ("darwin", "win32", "linux"):
            lf = repo_root / "scripts/addons_core/angelo_agent" / f"motion_runtime_video_capture-{os_tag}.lock"
            self.assertTrue(lf.is_file(), f"Missing lockfile {lf.name}")
            txt = lf.read_text(encoding="utf-8")
            pkg_lines = "\n".join(ln for ln in txt.splitlines() if not ln.lstrip().startswith("#"))
            self.assertIn("opencv-python-headless==", pkg_lines, os_tag)
            self.assertIn("mediapipe==", pkg_lines, os_tag)
            self.assertIn("ai-edge-litert==", pkg_lines, os_tag)
            self.assertIn("--hash=sha256:", pkg_lines, os_tag)
            for banned in ("opencv-contrib-python", "jax==", "jaxlib==", "scipy==", "tensorflow=="):
                self.assertNotIn(banned, pkg_lines, f"Banned pkg {banned} found in {lf.name}")

        self.assertIn("gnm_body", motion_models.PACKS)
        self.assertIn("video_capture", motion_models.PACKS)

        # 2. Offline mode blocks motion_setup.begin cleanly
        with tempfile.TemporaryDirectory() as td, mock.patch.dict(os.environ, {"ANGELO_OFFLINE": "1"}):
            with self.assertRaises(Exception) as ctx:
                motion_setup.begin(Path(td), "video_capture", "video_capture", {"apache-2.0": True})
            self.assertIn("offline", str(ctx.exception).lower())

        # 3. action_v400_registry._raise_if_failed preserves GRANT_REQUIRED & PACK_REQUIRED metadata!
        from angelo_agent.refusal_codes import RefusalError
        for code, mapped in (
            ("GRANT_REQUIRED", "DECLINED"),
            ("PACK_REQUIRED", "UNSUPPORTED"),
            ("OFFLINE", "UNSUPPORTED"),
            ("PACK_TOPOLOGY_MISMATCH", "CHECK_FAILED"),
        ):
            rec = {
                "ok": False, "code": code, "message": f"Test {code}",
                "field": "pack", "suggested_call": {"kind": "gnm_head_studio"},
                "details": {"grant_request": {"request_id": "abc123", "grant_class": "model_download"}},
            }
            with self.assertRaises(RefusalError) as ctx:
                action_v400_registry._raise_if_failed("gnm_head_studio", {"kind": "gnm_head_studio", "parameters": {}}, rec)
            self.assertEqual(ctx.exception.code, mapped)
            self.assertEqual(ctx.exception.details["raw_code"], code)
            self.assertIn("grant_request", ctx.exception.details)
            self.assertIn("suggested_call", ctx.exception.details)

        # 4. CaptureGate.resolve_pending_request respects grant_guard & dismisses cleanly
        gate = CaptureGate()
        req = gate.request_from_agent("model_download", reason="Download Video Capture")
        self.assertEqual(len(gate.pending_requests()), 1)
        with mock.patch.object(grant_guard, "script_running", return_value=True):
            with self.assertRaises(GrantDeniedError):
                gate.resolve_pending_request(req["request_id"], approve=True)
        # Still pending after blocked script approval attempt!
        self.assertEqual(len(gate.pending_requests()), 1)
        with mock.patch.object(grant_guard, "script_running", return_value=False):
            g_ok = gate.resolve_pending_request(req["request_id"], approve=True)
        self.assertIsNotNone(g_ok)
        self.assertEqual(len(gate.pending_requests()), 0)

        # 5. AnimatorPackCard VIDEO tab renders cleanly in LTR + RTL with pending grant controls
        class _View:
            _font = _mono = 0
            def measure(self, text, size, _font=0):
                return len(str(text)) * 0.58 * float(size)
            def wrap(self, text, width, size, _font=0):
                raw = str(text or "")
                return [(raw, None)] if raw else []

        class _Host:
            def close(self, _r): pass
            def redraw(self): pass

        calls = []
        snap = animator_pack_card.Snapshot(
            armature_name="HeroRig",
            video_capture_ready=False,
            pending_mocap_grants=(("req1", "model_download", "Allow Video Capture download"),),
        )
        src = types.SimpleNamespace(
            snapshot=lambda: snap,
            apply=lambda action, value, opts, host: (calls.append((action, value, opts)) or True, "info", action, ""),
        )
        card = animator_pack_card.AnimatorPackCard(src)
        card.select_target_tab("video")
        self.assertTrue(card.mocap_open)
        self.assertEqual(card.mocap_tab, "VIDEO")
        for rtl in (False, True):
            with mock.patch.object(ui_text, "is_rtl", lambda: rtl):
                plan = card.layout(_View(), 1280, 900, 1.0, kit.UiState())
                self.assertGreater(plan.card[2], 200)
        card.act("toggle_mocap_vid_licence", None, _Host())
        card.act("mocap_vid_download", None, _Host())
        card.act("mocap_grant_approve", "req1", _Host())
        self.assertEqual([c[0] for c in calls], ["mocap_vid_download", "mocap_grant_approve"])

        # 6. motion_engine.Engine real video_capture_worker.py JSONL protocol round-trip
        self.assertIn("video_capture", motion_engine.WORKERS)
        eng = motion_engine.Engine(
            "video_capture",
            sys.executable,
            {"ANGELO_ADDONS_ROOT": str(repo_root / "scripts/addons_core")},
        )
        try:
            pong = eng.wait(eng.request("ping"), timeout=10.0)
            self.assertTrue(pong.get("ok"), pong)
            bad = eng.wait(eng.request("no_such_op"), timeout=10.0)
            self.assertFalse(bad.get("ok"), bad)
        finally:
            eng.stop()

        # 7. Parity: every MOCAP_STUDIO_OPS op appears in MOCAP_OP_HELP and native_coverage.rst
        cov_txt = (repo_root / "doc/angelo/native_coverage.rst").read_text(encoding="utf-8")
        for op_name in MOCAP_STUDIO_OPS:
            self.assertIn(op_name, MOCAP_OP_HELP, f"{op_name} missing from MOCAP_OP_HELP")
            self.assertIn(op_name, cov_txt, f"{op_name} missing from native_coverage.rst")

    def test_23_audit_regressions_pose_signs_audio_gate_probe_and_job_readonly(self):
        import inspect
        import wave
        from angelo_agent import action_v400_registry, agent_catalog_examples, grant_guard
        from angelo_agent.studios.mocap_studio.capture.gate import default_gate
        from angelo_agent.studios.mocap_studio.capture.worker.video_worker import probe_video_backends
        from angelo_agent.studios.mocap_studio.solve.face_fuse import decode_media_audio_mono, extract_audio_mouth_openxr
        from angelo_agent.studios.mocap_studio.solve.mono_pose import (
            CANONICAL_JOINTS,
            solve_full_body_rotations,
        )

        # 1. Elbow bend roll, palm normal, eye pitch sign, and collinear head orthonormality
        j_idx = {nm: i for i, nm in enumerate(CANONICAL_JOINTS)}
        pose = np.zeros((1, 33, 3), dtype=np.float64)
        # Upright torso in Blender space (+X left, -Y fwd, +Z up)
        pose[0, 23] = (0.10, 0.0, 0.95)
        pose[0, 24] = (-0.10, 0.0, 0.95)
        pose[0, 11] = (0.18, 0.0, 1.45)
        pose[0, 12] = (-0.18, 0.0, 1.45)
        # Left arm bent forward (-Y): shoulder (+0.18,0,1.45) -> elbow (+0.48,0,1.45) -> wrist (+0.48,-0.28,1.45)
        pose[0, 13] = (0.48, 0.0, 1.45)
        pose[0, 15] = (0.48, -0.28, 1.45)
        # Right arm bent forward (-Y)
        pose[0, 14] = (-0.48, 0.0, 1.45)
        pose[0, 16] = (-0.48, -0.28, 1.45)
        # Collinear nose/ears test (nose directly between ears -> fallback must remain orthonormal!)
        pose[0, 7] = (0.08, 0.0, 1.65)
        pose[0, 8] = (-0.08, 0.0, 1.65)
        pose[0, 0] = (0.05, 0.0, 1.65)
        # T-pose palm-down left & right hands (back of hand +Z, thumb/index forward -Y)
        lh = np.zeros((1, 21, 3), dtype=np.float64)
        lh[0, 0] = (0.0, 0.0, 0.0)
        lh[0, 9] = (0.08, 0.0, 0.0)
        lh[0, 5] = (0.07, -0.03, 0.0)
        lh[0, 17] = (0.07, 0.03, 0.0)
        rh = np.zeros((1, 21, 3), dtype=np.float64)
        rh[0, 0] = (0.0, 0.0, 0.0)
        rh[0, 9] = (-0.08, 0.0, 0.0)
        rh[0, 5] = (-0.07, -0.03, 0.0)
        rh[0, 17] = (-0.07, 0.03, 0.0)
        # Eye gaze: positive pitch (+0.3 rad) must look UP (+Z)
        gaze = np.array([[[0.0, 0.3], [0.0, 0.3]]], dtype=np.float64)
        R, _obs, _bd, _stats = solve_full_body_rotations(
            pose, left_hand_21=lh, right_hand_21=rh, gaze_yaw_pitch=gaze, already_blender_space=True,
        )
        # Upper arm world Z axis (column 2 of R) MUST stay pointing UP (+Z > 0.8), NOT flipped -Z!
        self.assertGreater(float(R[0, j_idx["upper_arm.L"], 2, 2]), 0.8)
        self.assertGreater(float(R[0, j_idx["upper_arm.R"], 2, 2]), 0.8)
        # Palm-down T-pose hands MUST stay right-side up (cos(30 deg A-pose)=0.866 > 0.8, NOT flipped -0.866!)
        self.assertGreater(float(R[0, j_idx["hand.L"], 2, 2]), 0.8)
        self.assertGreater(float(R[0, j_idx["hand.R"], 2, 2]), 0.8)
        # Positive gaze pitch rotates forward (0, -1, 0) UPWARD (+Z > 0.2)!
        eye_fwd = R[0, j_idx["eye.L"]] @ np.array((0.0, -1.0, 0.0))
        self.assertGreater(float(eye_fwd[2]), 0.25)
        # Collinear nose/ears produces strictly orthonormal head matrix (det = +1)
        Rh = R[0, j_idx["head"]]
        np.testing.assert_allclose(Rh.T @ Rh, np.eye(3), atol=1e-6)
        self.assertAlmostEqual(float(np.linalg.det(Rh)), 1.0, places=6)

        # 2. face_fuse handles audio shorter than video & decodes 24-bit PCM WAV cleanly
        short_audio = 0.5 * np.sin(2.0 * math.pi * 440.0 * np.arange(8000, dtype=np.float32) / 16000.0)
        oxr_a, cl_a = extract_audio_mouth_openxr(short_audio, 16000, fps=30.0, n_frames=60)
        self.assertEqual(oxr_a.shape, (60, 68))
        self.assertEqual(cl_a.shape, (60,))
        self.assertTrue(bool(np.all(np.isfinite(oxr_a))))
        with tempfile.TemporaryDirectory() as td:
            wav24 = Path(td) / "pcm24.wav"
            with wave.open(str(wav24), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(3)
                wf.setframerate(16000)
                # Write +0.5 full-scale (0x400000) and -0.5 full-scale (-0x400000 = 0xC00000)
                wf.writeframes(bytes([0x00, 0x00, 0x40, 0x00, 0x00, 0xC0]) * 200)
            dec = decode_media_audio_mono(wav24)
            self.assertIsNotNone(dec)
            sr24, s24, back24 = dec
            self.assertEqual((sr24, back24), (16000, "WAV_STDLIB"))
            self.assertAlmostEqual(float(s24[0]), 0.5, places=4)
            self.assertAlmostEqual(float(s24[1]), -0.5, places=4)

        # 3. CaptureGate removes verify_ui_guard bypass, hides _grants, and blocks inside_agent_code
        self.assertNotIn("verify_ui_guard", inspect.signature(CaptureGate.mint_user_grant).parameters)
        self.assertNotIn("verify_ui_guard", inspect.signature(CaptureGate.resolve_pending_request).parameters)
        self.assertFalse(hasattr(default_gate(), "_grants"))
        g_iso = CaptureGate()
        with grant_guard.agent_script():
            with self.assertRaises(GrantDeniedError):
                g_iso.mint_user_grant("model_download")

        # 4. probe_video_backends imports motion_models cleanly (relative import depth fixed!)
        vp = probe_video_backends(environ={})
        self.assertGreater(vp["video_capture_pack_bytes"], 100_000_000)

        # 5. JOB read-only classification: STATUS is read-only; CANCEL & cancel=True are NOT!
        job_ro = {"kind": "mocap_studio_ops", "parameters": {"operation": "JOB", "args": {"action": "STATUS"}}}
        job_c1 = {"kind": "mocap_studio_ops", "parameters": {"operation": "JOB", "args": {"action": "CANCEL"}}}
        job_c2 = {"kind": "mocap_studio_ops", "parameters": {"operation": "JOB", "args": {"cancel": True}}}
        self.assertTrue(action_v400_registry.v400_read_only_target(job_ro))
        self.assertFalse(action_v400_registry.v400_read_only_target(job_c1))
        self.assertFalse(action_v400_registry.v400_read_only_target(job_c2))
        self.assertFalse(agent_catalog_examples.is_read_only_operation(job_c1))

    def test_24_xhigh_audit_regressions_pose_glr_fuse_vrm_router_and_card_ux(self):
        import json as _json
        import struct
        import types
        from unittest import mock
        from angelo_agent import animator_pack_card, card_kit as kit, ui_text, vrm_sandbox
        from angelo_agent.studios.mocap_studio.blender.face_router import solve_vrm_expressions_from_openxr
        from angelo_agent.studios.mocap_studio.spec import validate_video_args
        from angelo_agent.studios.mocap_studio.solve.face_fuse import (
            extract_audio_mouth_openxr,
            fuse_visual_and_audio_face,
        )
        from angelo_agent.studios.mocap_studio.solve.face_glr import GLRHeadRig
        from angelo_agent.studios.mocap_studio.solve.mono_pose import (
            CANONICAL_JOINTS,
            CANONICAL_PARENTS,
            fill_rotation_gaps,
            solve_full_body_rotations,
            track_actors_image_space,
        )
        from angelo_agent.studios.gnm_head.openxr_bridge import OPENXR_68_EXPRESSIONS

        # 1. Opus P0-2: parent-relative fill_rotation_gaps tracks turning parent instead of freezing in world space
        n_f = 12
        n_j = len(CANONICAL_JOINTS)
        R = np.broadcast_to(np.eye(3, dtype=np.float64), (n_f, n_j, 3, 3)).copy()
        obs = np.zeros((n_f, n_j), dtype=bool)
        j_idx = {nm: i for i, nm in enumerate(CANONICAL_JOINTS)}
        # Hips + spine + chest + head turn 90 deg around Z; eyes & hands are unseen on ALL frames
        for t in range(n_f):
            ang = 0.5 * math.pi * (t / float(n_f - 1))
            ca, sa = math.cos(ang), math.sin(ang)
            Rz = np.array([[ca, -sa, 0.0], [sa, ca, 0.0], [0.0, 0.0, 1.0]], dtype=np.float64)
            for jn in ("hips", "spine", "spine.001", "spine.002", "neck", "head", "shoulder.L", "upper_arm.L", "forearm.L"):
                R[t, j_idx[jn]] = Rz
                obs[t, j_idx[jn]] = True
        R_filled, _bd = fill_rotation_gaps(R, obs)
        # Eye & hand at final frame must follow head / forearm yaw (90 deg), NOT stay at identity (0 deg)!
        for jn in ("eye.L", "eye.R", "hand.L", "thigh.L"):
            par = CANONICAL_PARENTS[j_idx[jn]]
            R_rel = R_filled[-1, par].T @ R_filled[-1, j_idx[jn]]
            np.testing.assert_allclose(R_rel, np.eye(3), atol=1e-6, err_msg=f"{jn} drifted relative to parent")

        # Waist-up shot (hips unseen, shoulders seen rotated 45 deg): chest & hips yaw derived from shoulders!
        pose_wu = np.zeros((1, 33, 3), dtype=np.float64)
        vis_wu = np.zeros((1, 33), dtype=np.float64)
        ca45, sa45 = math.cos(math.pi / 4.0), math.sin(math.pi / 4.0)
        Rz45 = np.array([[ca45, -sa45, 0.0], [sa45, ca45, 0.0], [0.0, 0.0, 1.0]], dtype=np.float64)
        pose_wu[0, 11] = Rz45 @ np.array((0.18, 0.0, 1.45))
        pose_wu[0, 12] = Rz45 @ np.array((-0.18, 0.0, 1.45))
        vis_wu[0, 11] = vis_wu[0, 12] = 0.95
        R_wu, obs_wu, _bd_wu, _st_wu = solve_full_body_rotations(
            pose_wu, pose_valid=(vis_wu > 0.5), already_blender_space=True,
        )
        self.assertTrue(bool(obs_wu[0, j_idx["hips"]]))
        self.assertTrue(bool(obs_wu[0, j_idx["spine.002"]]))
        np.testing.assert_allclose(R_wu[0, j_idx["hips"]], Rz45, atol=1e-5)

        # 2. Opus P0-3: 1-frame ghost does not steal actor 0; 1.2s occlusion stitches into 1 actor
        n_frames = 90
        fps = 30.0
        def _fake_det(x0, y0, x1, y1, hist_v):
            lm = np.zeros((33, 3), dtype=np.float64)
            cx = 0.5 * (x0 + x1)
            cy = 0.5 * (y0 + y1)
            lm[:, 0] = cx
            lm[:, 1] = cy
            lm[11] = (x0 + 0.25 * (x1 - x0), y0 + 0.22 * (y1 - y0), 0.0)
            lm[12] = (x1 - 0.25 * (x1 - x0), y0 + 0.22 * (y1 - y0), 0.0)
            lm[23] = (x0 + 0.30 * (x1 - x0), y0 + 0.55 * (y1 - y0), 0.0)
            lm[24] = (x1 - 0.30 * (x1 - x0), y0 + 0.55 * (y1 - y0), 0.0)
            lm[27] = (x0 + 0.30 * (x1 - x0), y1, 0.0)
            lm[28] = (x1 - 0.30 * (x1 - x0), y1, 0.0)
            return {
                "pose_img_33": lm,
                "bbox": (x0, y0, x1, y1),
                "torso_hist": np.asarray(hist_v, dtype=np.float64),
                "limb_ratios": np.array([1.0, 1.0, 1.0, 1.0], dtype=np.float64),
            }

        frames_dets = []
        for t in range(n_frames):
            dets = []
            # 1-frame phantom ghost at frame 0 far away
            if t == 0:
                dets.append(_fake_det(0.02, 0.02, 0.12, 0.30, [0.0, 1.0, 0.0, 0.0]))
            # Primary dancer present on frames 1..25 and 61..89 (36 frames = 1.20s occlusion gap!)
            if (1 <= t <= 25) or (61 <= t < n_frames):
                cx = 0.45 + 0.001 * t
                dets.append(_fake_det(cx, 0.10, cx + 0.20, 0.85, [1.0, 0.0, 0.0, 0.0]))
            frames_dets.append(dets)
        tracks = track_actors_image_space(frames_dets, max_actors=2, fps=fps)
        self.assertEqual(len(tracks), 1, "1-frame ghost dropped and 1.2s occlusion stitched into 1 dancer")
        self.assertGreaterEqual(len(tracks[0]), 50)

        # 3. Fast eye-only gaze Jacobian matches full finite-difference Jacobian to < 1e-5
        rng = np.random.default_rng(11)
        n_lm = 40
        mean_lm = np.zeros((n_lm, 3), dtype=np.float64)
        mean_lm[:, 0] = rng.uniform(-0.08, 0.08, size=n_lm)
        mean_lm[:, 1] = rng.uniform(-0.08, 0.08, size=n_lm)
        mean_lm[:, 2] = 0.05 + rng.uniform(-0.02, 0.02, size=n_lm)
        sw_l = np.zeros(n_lm, dtype=np.float64)
        sw_r = np.zeros(n_lm, dtype=np.float64)
        sw_l[0:8] = 1.0
        sw_r[8:16] = 1.0
        rig = GLRHeadRig(
            landmark_indices=np.arange(n_lm, dtype=np.int32),
            template_lm=mean_lm,
            id_basis_lm=rng.normal(0.0, 0.002, size=(4, n_lm, 3)),
            expr_basis_60_lm=rng.normal(0.0, 0.002, size=(60, n_lm, 3)),
            sw_left_eye=sw_l,
            sw_right_eye=sw_r,
            eye_center_l=np.array((-0.03, 0.02, 0.04)),
            eye_center_r=np.array((0.03, 0.02, 0.04)),
            tongue_mask=np.zeros(n_lm, dtype=bool),
            upper_lip_idx=np.array([16, 17], dtype=np.int32),
            lower_lip_idx=np.array([18, 19], dtype=np.int32),
        )
        beta0 = np.zeros(4)
        w0 = np.zeros(60)
        g0 = np.array([0.12, -0.08, -0.05, 0.09])
        rvec0 = np.array([0.05, -0.07, 0.03])
        tvec0 = np.array([0.0, 0.0, 0.85])
        f_px = 900.0
        uv_ref, _ = rig.project(rig.eval_local_landmarks(beta0, w0, g0), rvec0, tvec0, f_px, 640.0, 360.0)
        obs_uv = uv_ref + rng.normal(0.0, 0.25, size=uv_ref.shape)
        obs_sig = np.full(n_lm, 2.0, dtype=np.float64)
        lin = rig._linearize_frame(obs_uv, obs_sig, beta0, w0, g0, rvec0, tvec0, f_px, 640.0, 360.0,
                                   include_beta=False, include_focal=False)

        inv_g2 = 1.0 / (0.35 * 0.35)

        def _gaze_cost(gv):
            pred, _ = rig.project(rig.eval_local_landmarks(beta0, w0, gv), rvec0, tvec0, f_px, 640.0, 360.0)
            diff = (pred - obs_uv) / obs_sig[:, None]
            return 0.5 * float(np.sum(diff * diff)) + 0.5 * inv_g2 * float(np.dot(gv, gv))

        eps = 1e-6
        for k in range(4):
            e = np.zeros(4)
            e[k] = eps
            fd_g = (_gaze_cost(g0 + e) - _gaze_cost(g0 - e)) / (2.0 * eps)
            self.assertLess(abs(lin["g_l"][66 + k] - fd_g) / max(1.0, abs(fd_g)), 1e-5)

        # 4. face_fuse: steady music & closed-mouth high-confidence visual frame do NOT open jaw
        t_s = np.arange(16000, dtype=np.float32) / 16000.0
        steady_music = 0.6 * np.sin(2.0 * math.pi * 440.0 * t_s) + 0.3 * np.sin(2.0 * math.pi * 880.0 * t_s)
        a_oxr, _a_cl = extract_audio_mouth_openxr(steady_music, 16000, fps=30.0, n_frames=30)
        vis_closed = np.zeros((30, 68), dtype=np.float64)
        # Unseen face (c=0) -> default allow_unseen_face_audio=False must keep jaw at 0
        fused_unseen = fuse_visual_and_audio_face(vis_closed, np.zeros(30), np.full((30, 68), 0.8))
        self.assertLess(float(np.max(fused_unseen[:, OPENXR_68_EXPRESSIONS.index("JawDrop")])), 1e-6)
        # High-confidence closed mouth (c=0.9, vis_jaw=0.0) -> audio must not pry mouth open!
        fused_closed = fuse_visual_and_audio_face(vis_closed, np.full(30, 0.9), np.full((30, 68), 0.8))
        self.assertLess(float(np.max(fused_closed[:, OPENXR_68_EXPRESSIONS.index("JawDrop")])), 0.05)
        self.assertTrue(bool(np.all(np.isfinite(a_oxr))))

        # 5. face_router: closed-mouth smile yields 0.0 on all 5 VRM vowels & drives single dominant emotion
        smile_w = {"LipCornerPullerL": 0.9, "LipCornerPullerR": 0.9, "CheekRaiserL": 0.7, "CheekRaiserR": 0.7}
        vrm_smile = solve_vrm_expressions_from_openxr(smile_w)
        for vw in ("aa", "ih", "ou", "ee", "oh"):
            self.assertEqual(vrm_smile[vw], 0.0, f"Closed smile must not drive vowel {vw}")
        self.assertGreater(vrm_smile["happy"], 0.5)
        self.assertEqual(vrm_smile["relaxed"], 0.0, "Single dominant emotion only")

        # 6. vrm_sandbox: VRM 0.x GLB parses blendShapeMaster, secondaryAnimation (stiffiness) & colliders
        vrm0_json = {
            "asset": {"version": "2.0"},
            "nodes": [{"name": "Hips"}, {"name": "Head"}, {"name": "Hair_01"}, {"name": "Hair_02"}],
            "meshes": [{"name": "FaceMesh", "primitives": [{"extras": {"targetNames": ["Fcl_MTH_A", "Fcl_ALL_Joy"]}}]}],
            "extensions": {
                "VRM": {
                    "exporterVersion": "VRoidStudio",
                    "meta": {"title": "VRM0_Test", "author": "Test"},
                    "humanoid": {"humanBones": [{"bone": "hips", "node": 0}, {"bone": "head", "node": 1}]},
                    "blendShapeMaster": {
                        "blendShapeGroups": [
                            {"name": "A", "presetName": "a", "binds": [{"mesh": 0, "index": 0, "weight": 100}]},
                            {"name": "Joy", "presetName": "joy", "binds": [{"mesh": 0, "index": 1, "weight": 80}]},
                        ],
                    },
                    "secondaryAnimation": {
                        "boneGroups": [{
                            "comment": "Hair",
                            "stiffiness": 1.2,
                            "dragForce": 0.35,
                            "gravityPower": 0.4,
                            "gravityDir": {"x": 0.0, "y": -1.0, "z": 0.0},
                            "hitRadius": 0.025,
                            "bones": [2, 3],
                            "colliderGroups": [0],
                        }],
                        "colliderGroups": [{
                            "node": 1,
                            "colliders": [{"offset": {"x": 0.0, "y": 0.05, "z": 0.0}, "radius": 0.11}],
                        }],
                    },
                    "firstPerson": {
                        "lookAtTypeName": "Bone",
                        "lookAtHorizontalOuter": {"curve": [0, 0, 0, 1, 1, 1, 1, 0], "xRange": 90.0, "yRange": 12.0},
                    },
                },
            },
        }
        jb = _json.dumps(vrm0_json).encode("utf-8")
        jb += b" " * ((4 - len(jb) % 4) % 4)
        glb = struct.pack("<4sII", b"glTF", 2, 12 + 8 + len(jb)) + struct.pack("<I4s", len(jb), b"JSON") + jb
        parsed = vrm_sandbox.parse_vrm_metadata(glb)
        self.assertEqual(parsed["spec_version"], "0.0")
        self.assertEqual(parsed["expressions"]["aa"]["binds"][0]["shape_key"], "Fcl_MTH_A")
        self.assertAlmostEqual(parsed["expressions"]["happy"]["binds"][0]["weight"], 0.8, places=5)
        self.assertEqual(len(parsed["springs"]), 2)
        self.assertAlmostEqual(parsed["springs"][0]["joints"][0]["stiffness"], 1.2, places=5)
        self.assertEqual([s["joints"][0]["bone"] for s in parsed["springs"]], ["Hair_01", "Hair_02"])
        self.assertEqual(len(parsed["colliders"]), 1)
        self.assertEqual(parsed["colliders"][0]["bone"], "Head")
        self.assertAlmostEqual(parsed["look_at"]["h_outer"], 12.0, places=5)

        # 7. VIDEO unknown arg rejection & max_frames bounds & CaptureGate dedup
        bad_arg = validate_video_args({"filepath": "x.mp4", "gnm_previw": True})
        self.assertIsNotNone(bad_arg)
        self.assertEqual(bad_arg[0], "VALIDATION")
        self.assertIn("gnm_preview", bad_arg[1])

        bad_mf = validate_video_args({"filepath": "x.mp4", "max_frames": 99999})
        self.assertIsNotNone(bad_mf)
        self.assertEqual(bad_mf[0], "VALIDATION")
        self.assertEqual(bad_mf[2], "args.max_frames")
        self.assertIsNone(validate_video_args({"filepath": "x.mp4", "gnm_preview": True, "max_frames": 1800}))

        g = CaptureGate()
        r1 = g.request_from_agent("model_download", reason="First")
        r2 = g.request_from_agent("model_download", reason="Second")
        self.assertEqual(r1["request_id"], r2["request_id"])
        self.assertEqual(len(g.pending_requests()), 1)
        with self.assertRaises(ValueError):
            g.request_from_agent("not_a_real_grant")

        # 8. AnimatorPackCard Video tab: Retry after failed setup, animated flag without "…", (+N more) grants
        class _View:
            _font = _mono = 0
            def measure(self, text, size, _font=0):
                return len(str(text)) * 0.58 * float(size)
            def wrap(self, text, width, size, _font=0):
                raw = str(text or "")
                return [(raw, None)] if raw else []

        snap_fail = animator_pack_card.Snapshot(
            armature_name="HeroRig",
            video_capture_ready=False,
            video_setup_running=False,
            video_setup_failed=True,
            video_setup_status="Video Capture setup failed (network error)",
            video_last_result="Last capture: 60f @ 30fps -> HeroRig",
            video_face_mesh="HeroFace",
            gnm_body_ready=True,
            pending_mocap_grants=(
                ("req1", "model_download", "Allow Video Capture download"),
                ("req2", "camera", "Allow companion camera"),
            ),
        )
        src = types.SimpleNamespace(snapshot=lambda: snap_fail, apply=lambda *a, **k: (True, "info", "", ""))
        card = animator_pack_card.AnimatorPackCard(src)
        card.select_target_tab("video")
        card.mocap_vid_accept_licence = True
        card.version()
        self.assertFalse(card.animated)
        for rtl in (False, True):
            with mock.patch.object(ui_text, "is_rtl", lambda: rtl):
                plan = card.layout(_View(), 1280, 900, 1.0, kit.UiState())
                self.assertGreater(plan.card[2], 200)
                # Verify Retry Download button is present in plan.hits (only enabled buttons register hit rects!)
                dl_hits = [h for h in plan.hits if len(h) >= 2 and h[1] == "mocap_vid_download"]
                self.assertEqual(len(dl_hits), 1, "Retry Download button must stay clickable after failed setup")


if __name__ == "__main__":
    unittest.main()
