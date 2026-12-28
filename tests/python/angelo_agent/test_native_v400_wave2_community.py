# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Comprehensive host unit & fail-closed PREVIEW security contract tests for Angelo v4.0.0 Wave 2 (all 11 features)."""

import suite_isolation  # noqa: F401

import ctypes
import math
from pathlib import Path
import struct
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock
import wave

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import action_catalog, action_signature_card, action_v400_registry as v4r, agent_catalog_readonly, feature_guide, routing, v300_ext_commit_hooks  # noqa: E402
from angelo_agent.refusal_codes import RefusalError  # noqa: E402
from angelo_agent.studios._shared.image_io import probe_image_header  # noqa: E402
from angelo_agent.studios.audio_spectrum.decode import MAX_AUDIO_DURATION_S, decode_audio_mono, detect_audio_format_magic  # noqa: E402
from angelo_agent.studios.audio_spectrum.stft import MAX_FRAMES, analyze_audio_spectrum, band_index_for_frequency  # noqa: E402
from angelo_agent.studios.avatar_opt.atlas import composite_atlas_canvas, pack_rects_no_rotation  # noqa: E402
from angelo_agent.studios.avatar_opt.occlusion import erode_face_mask_by_rings  # noqa: E402
from angelo_agent.studios.avatar_opt.rank import estimate_texture_vram_mb, evaluate_avatar_rank  # noqa: E402
from angelo_agent.studios.camera_studio.exposure import compute_ev100, compute_level_verticals, kelvin_to_linear_rgb  # noqa: E402
from angelo_agent.studios.camera_studio.relight import estimate_light_from_pixels, estimate_light_from_shadow_cue  # noqa: E402
from angelo_agent.studios.camera_studio.rigs import simulate_lazy_follow_spring, synthesize_handheld_shake  # noqa: E402
from angelo_agent.studios.camera_studio.solve import solve_perspective_camera  # noqa: E402
from angelo_agent.studios.game_ready.cage import compute_safe_cage_vertices  # noqa: E402
from angelo_agent.studios.game_ready.channels import pack_engine_channels  # noqa: E402
from angelo_agent.studios.game_ready.delight import delight_surface_samples  # noqa: E402
from angelo_agent.studios.hard_surface.ops import compute_top_level_roots  # noqa: E402
from angelo_agent.studios.material_manager.signature import compute_material_signature, plan_duplicate_consolidation  # noqa: E402
from angelo_agent.studios.motion_paths.path_math import (  # noqa: E402
    compute_arc_metrics,
    even_arc_length_reparameterize,
    even_arc_length_sample_dense,
    normalize_3d_handle_times,
    retime_frame_numbers,
    smooth_spatial_arc,
)
from angelo_agent.studios.print_prep.maker.mechanisms import (  # noqa: E402
    build_cantilever_snap_fit_mesh_data,
    build_gridfinity_baseplate_mesh_data,
    build_gridfinity_bin_mesh_data,
    build_living_hinge_mesh_data,
    evaluate_living_hinge_strain,
    evaluate_snap_fit_strain,
)
from angelo_agent.studios.print_prep.maker.threads import (  # noqa: E402
    build_insert_pocket_mesh_data,
    build_threaded_bolt_mesh_data,
    build_threaded_nut_mesh_data,
    get_fastener_spec,
)
from angelo_agent.studios.product_viz.dieline import (  # noqa: E402
    build_bottle_lathe_mesh_data,
    build_box_dieline_panels,
    build_pouch_mesh_data,
    compute_crease_fold_angle,
    compute_exploded_offsets,
)
from angelo_agent.studios.render_queue.process import (  # noqa: E402
    build_sanitized_worker_env,
    build_worker_command,
    configure_kernel32_job_api,
)
from angelo_agent.studios.render_queue.state import (  # noqa: E402
    RenderQueueStore,
    generate_review_sheet_html,
    read_progress_jsonl,
    safe_job_paths,
)
from angelo_agent.ui_shell import projections as ui_proj  # noqa: E402


def _project_pt(pt_w, R_c2w, cam_pos, f_px, cx, cy):
    p_c = R_c2w.T @ (np.asarray(pt_w, dtype=np.float64) - np.asarray(cam_pos, dtype=np.float64))
    u = cx + f_px * (p_c[0] / (-p_c[2]))
    v = cy - f_px * (p_c[1] / (-p_c[2]))
    return [float(u), float(v)]


def _write_test_wav(path, samples_f32, sr=22050):
    pcm = np.clip(samples_f32 * 32767.0, -32768, 32767).astype("<i2")
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


class TestCameraStudioMath(unittest.TestCase):
    def test_2pt_and_3pt_perspective_solver_and_shadow_cue_relight(self):
        # Ground-truth camera: 1920x1080, 35mm lens on 36mm sensor, yaw +28 deg, pitch -18 deg (3pt perspective)
        w, h, sw, focal_true = 1920.0, 1080.0, 36.0, 35.0
        f_px = focal_true * w / sw
        cx, cy = 980.0, 520.0
        rx, ry, rz = math.radians(72.0), 0.0, math.radians(28.0)
        Rx = np.array([[1, 0, 0], [0, math.cos(rx), -math.sin(rx)], [0, math.sin(rx), math.cos(rx)]])
        Rz = np.array([[math.cos(rz), -math.sin(rz), 0], [math.sin(rz), math.cos(rz), 0], [0, 0, 1]])
        R_c2w = Rz @ Rx
        cam_pos = np.array([0.0, 0.0, 2.0])

        # Project a 3D wireframe box sitting on floor z=0 in front of camera
        fwd = R_c2w @ np.array([0.0, 0.0, -1.0])
        c0 = np.array([fwd[0] * 5.0, fwd[1] * 5.0, 0.0])
        corners = {
            (dx, dy, dz): c0 + np.array([dx * 1.5, dy * 1.5, dz * 1.5])
            for dx in (0, 1) for dy in (0, 1) for dz in (0, 1)
        }
        lines = [
            {"axis": "X", "p0": _project_pt(corners[(0, 0, 0)], R_c2w, cam_pos, f_px, cx, cy),
             "p1": _project_pt(corners[(1, 0, 0)], R_c2w, cam_pos, f_px, cx, cy)},
            {"axis": "X", "p0": _project_pt(corners[(0, 1, 1)], R_c2w, cam_pos, f_px, cx, cy),
             "p1": _project_pt(corners[(1, 1, 1)], R_c2w, cam_pos, f_px, cx, cy)},
            {"axis": "Y", "p0": _project_pt(corners[(0, 0, 0)], R_c2w, cam_pos, f_px, cx, cy),
             "p1": _project_pt(corners[(0, 1, 0)], R_c2w, cam_pos, f_px, cx, cy)},
            {"axis": "Y", "p0": _project_pt(corners[(1, 0, 1)], R_c2w, cam_pos, f_px, cx, cy),
             "p1": _project_pt(corners[(1, 1, 1)], R_c2w, cam_pos, f_px, cx, cy)},
            {"axis": "Z", "p0": _project_pt(corners[(0, 0, 0)], R_c2w, cam_pos, f_px, cx, cy),
             "p1": _project_pt(corners[(0, 0, 1)], R_c2w, cam_pos, f_px, cx, cy)},
            {"axis": "Z", "p0": _project_pt(corners[(1, 1, 0)], R_c2w, cam_pos, f_px, cx, cy),
             "p1": _project_pt(corners[(1, 1, 1)], R_c2w, cam_pos, f_px, cx, cy)},
        ]
        ref = {
            "p0": _project_pt(corners[(0, 0, 0)], R_c2w, cam_pos, f_px, cx, cy),
            "p1": _project_pt(corners[(0, 0, 1)], R_c2w, cam_pos, f_px, cx, cy),
            "length_m": 1.5, "axis": "Z",
        }
        sol = solve_perspective_camera(lines, w, h, sensor_width_mm=sw, camera_height_m=1.0, reference=ref)
        self.assertEqual(sol["mode"], "3PT")
        self.assertAlmostEqual(sol["focal_mm"], focal_true, delta=0.5)
        self.assertLess(sol["rms_px"], 0.15)
        self.assertTrue(sol["scale_calibrated"])
        self.assertAlmostEqual(sol["camera_location"][2], 2.0, delta=0.05)

        # Shadow cue relight: vertical 1.5m pole casting shadow from known sun vector (+0.6, -0.4, +0.6928)
        sun_true = np.array([0.6, -0.4, 0.69282032])
        sun_true /= np.linalg.norm(sun_true)
        p_base = corners[(0, 0, 0)]
        p_top = corners[(0, 0, 1)]
        p_tip = p_top - sun_true * (p_top[2] / sun_true[2])
        cue = {
            "base": _project_pt(p_base, R_c2w, cam_pos, f_px, cx, cy),
            "top": _project_pt(p_top, R_c2w, cam_pos, f_px, cx, cy),
            "tip": _project_pt(p_tip, R_c2w, cam_pos, f_px, cx, cy),
            "lit_rgb": [0.9, 0.86, 0.8], "shadow_rgb": [0.25, 0.3, 0.4],
        }
        rel = estimate_light_from_shadow_cue(cue, sol)
        self.assertEqual(rel["confidence"], "HIGH")
        self.assertGreater(float(np.dot(rel["to_sun_world"], sun_true)), 0.99)

        # Pixel fallback must explicitly warn LOW confidence
        px_est = estimate_light_from_pixels(np.ones((32, 32, 4), dtype=np.float32) * 0.5)
        self.assertEqual(px_est["confidence"], "LOW")
        self.assertTrue(px_est["warnings"])

    def test_physical_camera_ev_kelvin_tilt_shift_and_rigs(self):
        # Sunny 16 rule: f/16, 1/100s, ISO 100 => EV100 = log2(256 * 100) ≈ 14.6439
        ev = compute_ev100(16.0, 1.0 / 100.0, 100.0)
        self.assertAlmostEqual(ev, math.log2(25600.0), places=4)
        warm = kelvin_to_linear_rgb(2700.0)
        cool = kelvin_to_linear_rgb(9000.0)
        self.assertGreater(warm[0], warm[2])
        self.assertGreater(cool[2], cool[0])
        lvl = compute_level_verticals([math.radians(102.0), math.radians(3.0), 0.5], 36.0, 36.0)
        self.assertAlmostEqual(lvl["leveled_euler_rad"][0], 0.5 * math.pi, places=5)
        self.assertAlmostEqual(lvl["shift_y"], math.tan(math.radians(12.0)), places=4)
        with self.assertRaises(ValueError):
            compute_level_verticals([math.radians(160.0), 0.0, 0.0], 36.0, 36.0, max_pitch_deg=55.0)
        pts = np.column_stack([np.linspace(0.0, 5.0, 20), np.zeros(20), np.zeros(20)])
        spr = simulate_lazy_follow_spring(pts, fps=24.0)
        self.assertEqual(spr.shape, (20, 3))
        self.assertLess(spr[-1, 0], pts[-1, 0])  # lags smoothly behind target
        loc, rot = synthesize_handheld_shake(24, amplitude_m=0.03, rot_deg=1.0, seed=7)
        self.assertLessEqual(float(np.max(np.abs(loc))), 0.031)
        self.assertLessEqual(float(np.max(np.abs(rot))), math.radians(1.05))


class TestGameReadyAndAvatarMath(unittest.TestCase):
    def test_surface_sh_delighting_safe_cage_and_engine_channel_pack(self):
        # Generate sphere normals lit by strong directional key + ambient on uniform orange albedo
        rng = np.random.default_rng(7)
        nrm = rng.normal(size=(400, 3))
        nrm /= np.linalg.norm(nrm, axis=1, keepdims=True)
        light_dir = np.array([0.6, 0.3, 0.74])
        shading = 0.25 + 0.75 * np.maximum(0.0, nrm @ light_dir)
        true_alb = np.tile(np.array([[0.8, 0.4, 0.2]]), (400, 1))
        baked_rgb = np.clip(true_alb * shading[:, None], 0.0, 1.0)
        delighted, metrics = delight_surface_samples(baked_rgb, nrm, strength=0.9, min_r2=0.15)
        self.assertTrue(metrics["applied"])
        self.assertGreater(metrics["delight_r2"], 0.85)
        self.assertLess(float(np.std(delighted[:, 0])), float(np.std(baked_rgb[:, 0])) * 0.5)

        # Safe cage must cap at 0.45 * self_hit and produce 0 flipped triangles
        v = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], dtype=np.float64)
        n = np.array([[0, 0, 1], [0, 0, 1], [0, 0, 1]], dtype=np.float64)
        f = np.array([[0, 1, 2]], dtype=np.int32)
        cg, cm = compute_safe_cage_vertices(v, n, f, desired_dists=[0.5, 0.5, 0.5], self_hit_dists=[0.2, 0.2, 0.2])
        self.assertEqual(cm["flipped_tris_remaining"], 0)
        self.assertLessEqual(float(np.max(cg[:, 2])), 0.095)

        # Channel packing across Unreal, Unity HDRP/URP, Godot
        ao = np.full((8, 8), 0.8, dtype=np.float32)
        rgh = np.full((8, 8), 0.3, dtype=np.float32)
        mtl = np.full((8, 8), 0.9, dtype=np.float32)
        nrm_in = np.full((8, 8, 3), [0.5, 0.25, 1.0], dtype=np.float32)
        p_ue, n_ue, _ = pack_engine_channels("UNREAL", ao, rgh, mtl, normal_hw3=nrm_in)
        self.assertAlmostEqual(float(p_ue[0, 0, 0]), 0.8, places=4)   # AO
        self.assertAlmostEqual(float(p_ue[0, 0, 1]), 0.3, places=4)   # Roughness
        self.assertAlmostEqual(float(p_ue[0, 0, 2]), 0.9, places=4)   # Metallic
        self.assertAlmostEqual(float(n_ue[0, 0, 1]), 0.75, places=4)  # DirectX -Y flip!
        p_un, n_un, _ = pack_engine_channels("UNITY_URP", ao, rgh, mtl, normal_hw3=nrm_in)
        self.assertAlmostEqual(float(p_un[0, 0, 0]), 0.9, places=4)   # Metallic
        self.assertAlmostEqual(float(p_un[0, 0, 1]), 0.8, places=4)   # AO
        self.assertAlmostEqual(float(p_un[0, 0, 3]), 0.7, places=4)   # Smoothness = 1 - Roughness
        self.assertAlmostEqual(float(n_un[0, 0, 1]), 0.25, places=4)  # OpenGL +Y preserved!

    def test_avatar_erosion_non_rotating_atlas_and_rank(self):
        # Linear chain of 7 faces: all True except ends -> 2-ring erosion leaves only center face (index 3)
        adj = [{i - 1, i + 1} & set(range(7)) for i in range(7)]
        raw = np.array([False, True, True, True, True, True, False])
        er = erode_face_mask_by_rings(raw, adj, rings=2)
        self.assertEqual(list(np.nonzero(er)[0]), [3])

        items = [{"id": f"Mat_{i}", "w": 512, "h": 512} for i in range(10)]
        pls, util = pack_rects_no_rotation(items, atlas_size=2048, padding_px=4)
        self.assertEqual(len(pls), 10)
        self.assertTrue(all(not p["rotated"] for p in pls))
        self.assertGreater(util, 0.3)
        canvas = composite_atlas_canvas(pls, {"Mat_0": np.array([1.0, 0.0, 0.0, 1.0])}, atlas_size=256)
        self.assertEqual(canvas.shape, (256, 256, 4))

        rk = evaluate_avatar_rank({"tris": 18000, "material_slots": 6, "skinned_meshes": 2, "bones": 80, "vram_mb": 22.0}, "VRCHAT_QUEST")
        self.assertEqual(rk["rank"], "VERY_POOR")
        self.assertEqual(rk["limiting_metric"], "material_slots")
        self.assertIn("physbones", rk["not_evaluated"])
        # Default GPU VRAM estimate uses BC7/ASTC (~1 B/px + 1/3 mipmaps = 5.33 MB for 2048^2); uncompressed > 20 MB
        vram_bc7 = estimate_texture_vram_mb([(2048, 2048)])
        vram_raw = estimate_texture_vram_mb([(2048, 2048)], compressed=False)
        self.assertGreater(vram_bc7, 5.0)
        self.assertLess(vram_bc7, 6.0)
        self.assertGreater(vram_raw, 20.0)


class TestAudioRenderQueueMakerPackagingPathsAndMaterials(unittest.TestCase):
    def test_audio_magic_validation_stft_dual_window_and_onsets(self):
        with tempfile.TemporaryDirectory() as td:
            # Playlist renamed .mp3 MUST be rejected by magic-byte guard
            fake_mp3 = Path(td) / "evil.mp3"
            fake_mp3.write_text("#EXTM3U\n/etc/passwd\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                detect_audio_format_magic(fake_mp3)

            # Real WAV with 90 Hz bass bursts at 120 BPM (every 0.5s) + steady 4 kHz tone
            sr = 22050
            t = np.arange(sr * 2, dtype=np.float32) / float(sr)
            env = np.zeros_like(t)
            for beat_t in (0.25, 0.75, 1.25, 1.75):
                env += np.exp(-((t - beat_t) / 0.03) ** 2) * (t >= beat_t - 0.02)
            sig = 0.7 * env * np.sin(2.0 * math.pi * 90.0 * t) + 0.15 * np.sin(2.0 * math.pi * 4000.0 * t)
            wav_fp = Path(td) / "beat.wav"
            _write_test_wav(wav_fp, sig, sr=sr)

            sr_r, mono, backend = decode_audio_mono(wav_fp)
            self.assertEqual((sr_r, backend), (sr, "WAV_STDLIB"))
            # Default PER_BAND preserves treble visibility while raw_band_peaks preserves true bass-vs-mid ratio
            res = analyze_audio_spectrum(mono, sr_r, fps=24.0, frame_start=1, frame_end=48, bands=8)
            self.assertEqual(res["band_count"], 8)
            self.assertEqual(res["normalize_mode"], "PER_BAND")
            self.assertGreaterEqual(res["onset_count"], 2)
            b_low = band_index_for_frequency(90.0, res["band_edges_hz"])
            b_mid = band_index_for_frequency(900.0, res["band_edges_hz"])
            b_hi = band_index_for_frequency(4000.0, res["band_edges_hz"])
            self.assertGreater(res["raw_band_peaks"][b_low], res["raw_band_peaks"][b_mid] * 2.0)
            self.assertGreater(res["band_peaks"][b_hi], 0.8)  # 4 kHz tone NOT crushed by 90 Hz bass!
            res_glob = analyze_audio_spectrum(mono, sr_r, fps=24.0, frame_start=1, frame_end=48, bands=8, normalize_mode="GLOBAL")
            self.assertGreater(res_glob["band_peaks"][b_low], res_glob["band_peaks"][b_mid] * 2.0)

            # Parseval level continuity across the 350 Hz dual-window boundary (8192 low vs 2048 high)
            t1 = np.arange(sr, dtype=np.float32) / float(sr)
            sig_300 = 0.5 * np.sin(2.0 * math.pi * 300.0 * t1)
            sig_400 = 0.5 * np.sin(2.0 * math.pi * 400.0 * t1)
            r300 = analyze_audio_spectrum(sig_300, sr, fps=24.0, frame_start=1, frame_end=24, bands=8, normalize_mode="GLOBAL")
            r400 = analyze_audio_spectrum(sig_400, sr, fps=24.0, frame_start=1, frame_end=24, bands=8, normalize_mode="GLOBAL")
            p300 = max(r300["raw_band_peaks"])
            p400 = max(r400["raw_band_peaks"])
            self.assertAlmostEqual(p300, p400, delta=max(p300, p400) * 0.15)

            # Hard MAX_FRAMES DoS cap
            with self.assertRaises(ValueError):
                analyze_audio_spectrum(mono, sr_r, fps=24.0, frame_start=1, frame_end=MAX_FRAMES + 100, bands=8)

    def test_render_queue_store_env_sanitization_and_xss_escaped_html(self):
        env = build_sanitized_worker_env({
            "PATH": "/usr/bin", "ANTHROPIC_API_KEY": "secret", "ANGELO_TOKEN": "tok",
            "BLENDER_USER_CONFIG": "/x", "LD_LIBRARY_PATH": "/opt/lib", "VK_ICD_FILENAMES": "/etc/vk.json",
            "SYSTEMDRIVE": "C:", "PROGRAMDATA": "C:\\ProgramData", "NUMBER_OF_PROCESSORS": "16",
        })
        for keep_k in ("PATH", "BLENDER_USER_CONFIG", "LD_LIBRARY_PATH", "VK_ICD_FILENAMES", "SYSTEMDRIVE", "PROGRAMDATA", "NUMBER_OF_PROCESSORS"):
            self.assertIn(keep_k, env)
        self.assertNotIn("ANTHROPIC_API_KEY", env)
        self.assertNotIn("ANGELO_TOKEN", env)

        # Win64 Job Object ctypes signatures must explicitly use 64-bit-safe c_void_p HANDLEs (never truncated c_int)
        fake_k32 = SimpleNamespace(
            CreateJobObjectW=SimpleNamespace(),
            SetInformationJobObject=SimpleNamespace(),
            AssignProcessToJobObject=SimpleNamespace(),
            TerminateJobObject=SimpleNamespace(),
            CloseHandle=SimpleNamespace(),
        )
        configure_kernel32_job_api(fake_k32)
        self.assertIs(fake_k32.CreateJobObjectW.restype, ctypes.c_void_p)
        self.assertEqual(fake_k32.AssignProcessToJobObject.argtypes, [ctypes.c_void_p, ctypes.c_void_p])
        self.assertEqual(fake_k32.CloseHandle.argtypes, [ctypes.c_void_p])

        cmd = build_worker_command("/app/Angelo", "/p/scene.blend", "/p/worker.py", "/p/spec.json")
        self.assertIn("--disable-autoexec", cmd)
        self.assertIn("--offline-mode", cmd)
        self.assertIn("--background", cmd)

        with tempfile.TemporaryDirectory() as td:
            # Read-only store (create=False) MUST NOT create queue directory on disk
            ro_dir = Path(td) / "nonexistent_ro_queue"
            ro_st = RenderQueueStore(ro_dir, create=False)
            self.assertEqual(ro_st.summarize_jobs(), [])
            self.assertFalse(ro_dir.exists())

            # safe_job_paths rejects path traversal job IDs
            with self.assertRaises(ValueError):
                safe_job_paths(td, "../evil")

            st = RenderQueueStore(td)
            jp = safe_job_paths(td, "rq_1")
            jp["job_dir"].mkdir(parents=True, exist_ok=True)
            prog = jp["progress_path"]
            thumb_png = Path(td) / "f1.png"
            thumb_png.write_bytes(b"\x89PNG\r\n\x1a\n")
            st.add_job({
                "job_id": "rq_1", "label": "<script>alert(1)</script>", "state": "RUNNING",
                "scene_name": "Main", "camera_name": "Cam", "take_name": "Night",
                "frame_start": 1, "frame_end": 4, "frame_step": 1, "progress_path": "/etc/untrusted",
            })
            # ETA MUST be None until at least 1 non-skipped frame finishes
            s0 = st.summarize_jobs()[0]
            self.assertIsNone(s0["eta_s"])
            prog.write_text(
                f'{{"event":"frame_done","frame":1,"elapsed_s":0.01,"skipped":true,"image_path":"{thumb_png}"}}\n'
                f'{{"event":"frame_done","frame":2,"elapsed_s":2.5,"image_path":"{thumb_png}"}}\n',
                encoding="utf-8",
            )
            s1 = st.summarize_jobs()[0]
            self.assertEqual(s1["frames_done"], 2)
            # Skipped frame 1 excluded from avg_frame_s -> 2 remaining * 2.5s = 5.0s!
            self.assertAlmostEqual(s1["eta_s"], 5.0, places=2)
            html_fp = generate_review_sheet_html(st.summarize_jobs(), Path(td) / "review.html")
            txt = Path(html_fp).read_text(encoding="utf-8")
            self.assertNotIn("<script>alert(1)</script>", txt)
            self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", txt)
            self.assertIn('<img src="f1.png"', txt)

            # Corrupt queue.json MUST back up & raise ValueError (never silently reset to empty!)
            st.state_path.write_text("{corrupt json", encoding="utf-8")
            with self.assertRaises(ValueError):
                st.load()
            self.assertTrue(list(Path(td).glob("queue.json.corrupt.*")))

    def test_maker_kit_packaging_motion_paths_hardsurface_and_materials(self):
        # Maker kit: FDM M3 warns; M6 bolt & nut + Gridfinity 2x1x3u footprint exact 83.5x41.5mm
        sp_m3 = get_fastener_spec("M3", process="FDM")
        self.assertTrue(any(w["code"] == "FDM_SMALL_THREAD_WARN" for w in sp_m3["warnings"]))
        vb, fb, _ = build_threaded_bolt_mesh_data("M6", length_mm=16.0)
        vn, fn, _ = build_threaded_nut_mesh_data("M6")
        vi, fi, info_i = build_insert_pocket_mesh_data("M3")
        self.assertGreater(len(vb), 100)
        self.assertGreater(len(vn), 100)
        self.assertAlmostEqual(info_i["bore_mm"], 4.0, places=2)
        self.assertFalse(evaluate_snap_fit_strain(3.0, 3.0, 8.0, "PLA")["safe"])
        self.assertTrue(evaluate_snap_fit_strain(1.4, 1.0, 22.0, "PETG")["safe"])
        self.assertTrue(evaluate_living_hinge_strain(0.4, 3.0, "PP")["safe"])
        vs, fs, _ = build_cantilever_snap_fit_mesh_data()
        vh, fh, _ = build_living_hinge_mesh_data()
        vg, fg, info_g = build_gridfinity_bin_mesh_data(2, 1, 3, stacking_lip=True)
        vp, fp, info_p = build_gridfinity_baseplate_mesh_data(2, 2)
        self.assertEqual(info_g["footprint_mm"], [83.5, 41.5])
        self.assertAlmostEqual(info_g["total_height_mm"], 25.4, places=2)  # 21.0 + 4.4 lip above 7u!
        self.assertEqual(info_p["outer_mm"], [84.0, 84.0])

        # Packaging dieline & exploded offsets
        panels = build_box_dieline_panels("FEFCO_0201_RSC", [200, 120, 100], 2.0)
        self.assertGreaterEqual(len(panels), 12)
        self.assertAlmostEqual(compute_crease_fold_angle(0.0, 0.2, 0.8, 90.0), 0.0, places=5)
        self.assertAlmostEqual(compute_crease_fold_angle(1.0, 0.2, 0.8, 90.0), math.radians(90.0), places=5)
        vpo, fpo, _ = build_pouch_mesh_data([140, 70, 210], 1.0)
        vbo, fbo, _ = build_bottle_lathe_mesh_data([72, 72, 215])
        self.assertGreater(len(vpo), 100)
        self.assertGreater(len(vbo), 100)
        # Concentric parts must separate along +Z instead of producing zero vector!
        ex = compute_exploded_offsets([[0, 0, 0], [0, 0, 0]], mode="RADIAL", distance_m=0.5, factor=1.0)
        self.assertNotEqual(float(ex[0, 2]), float(ex[1, 2]))

        # Motion paths math
        jagged = np.array([[0, 0, 0], [1, 2, 0], [2, -1, 0], [3, 0, 0]], dtype=np.float64)
        sm = smooth_spatial_arc(jagged, strength=0.8, iterations=4, pin_endpoints=True)
        self.assertTrue(np.allclose(sm[0], jagged[0]) and np.allclose(sm[-1], jagged[-1]))
        self.assertLess(abs(sm[1, 1]), abs(jagged[1, 1]))
        ev_p = even_arc_length_reparameterize([[0, 0, 0], [0.1, 0, 0], [10, 0, 0]], [1, 5, 9])
        self.assertAlmostEqual(ev_p[1, 0], 5.0, places=3)
        rt = retime_frame_numbers([1, 10, 20], curve="REVERSE")
        self.assertEqual(rt, [20.0, 11.0, 1.0])
        tl, tr = normalize_3d_handle_times(10, 4, 19)
        self.assertAlmostEqual(tl, 8.0, places=4)
        self.assertAlmostEqual(tr, 13.0, places=4)

        # Hard-surface root filter prevents parent+child double move
        parent = SimpleNamespace(name="Parent", parent=None)
        child = SimpleNamespace(name="Child", parent=parent)
        self.assertEqual([o.name for o in compute_top_level_roots([parent, child])], ["Parent"])

        # Material structural duplicate planner: merges identical graphs, keeps different .001 separate, skips animated!
        def _fake_mat(name, col, animated=False):
            inp = SimpleNamespace(name="Base Color", is_linked=False, default_value=col)
            bsdf = SimpleNamespace(bl_idname="ShaderNodeBsdfPrincipled", type="BSDF_PRINCIPLED", inputs=[inp])
            lk = SimpleNamespace(from_node=bsdf, from_socket=SimpleNamespace(name="BSDF"))
            out_in = SimpleNamespace(name="Surface", is_linked=True, links=[lk])
            out_n = SimpleNamespace(bl_idname="ShaderNodeOutputMaterial", type="OUTPUT_MATERIAL", is_active_output=True, inputs=[out_in])
            nt = SimpleNamespace(nodes=[bsdf, out_n], animation_data=None)
            ad = SimpleNamespace(action="Act", drivers=[], nla_tracks=[]) if animated else None
            return SimpleNamespace(name=name, users=2, library=None, override_library=None, animation_data=ad,
                                   use_nodes=True, surface_render_method="DITHERED", use_backface_culling=False,
                                   pass_index=0, diffuse_color=col, node_tree=nt)

        m1 = _fake_mat("Metal", [0.8, 0.8, 0.8, 1.0])
        m2 = _fake_mat("Metal.001", [0.8, 0.8, 0.8, 1.0])
        m3 = _fake_mat("Metal.002", [0.1, 0.2, 0.9, 1.0])  # Different color: MUST NOT merge!
        m4 = _fake_mat("Metal.003", [0.8, 0.8, 0.8, 1.0], animated=True)  # Animated: MUST skip!
        grps, skipped, ph = plan_duplicate_consolidation([m1, m2, m3, m4])
        self.assertEqual(len(grps), 1)
        self.assertEqual((grps[0]["keep"], grps[0]["merge"]), ("Metal", ["Metal.001"]))
        self.assertTrue(any(s["material"] == "Metal.003" for s in skipped))
        self.assertEqual(len(ph), 16)


class TestWave2PreviewIsolationContract(unittest.TestCase):
    def test_every_wave2_mutating_op_is_queued_in_preview_with_zero_disk_or_scene_mutations(self):
        # Construct minimal StagedActionContext stub with one mesh + one camera
        mesh_obj = SimpleNamespace(name="HeroMesh", type="MESH", library=None, override_library=None, data=SimpleNamespace(name="HeroMesh", library=None))
        cutter_obj = SimpleNamespace(name="Cutter", type="MESH", library=None, override_library=None, data=SimpleNamespace(name="Cutter", library=None))
        cam_obj = SimpleNamespace(name="Camera", type="CAMERA", library=None, override_library=None, data=SimpleNamespace(name="Camera", library=None))
        scene = SimpleNamespace(objects={"HeroMesh": mesh_obj, "Cutter": cutter_obj, "Camera": cam_obj})

        ops_to_check = [
            ("camera_studio_ops", {"operation": "SET_EXPOSURE", "camera_object": "Camera", "fstop": 2.8}),
            ("camera_studio_ops", {"operation": "LEVEL_VERTICALS", "camera_object": "Camera"}),
            ("camera_studio_ops", {"operation": "RIG_ADD", "camera_object": "Camera", "rig_type": "TURNTABLE"}),
            ("render_queue_ops", {"operation": "ENQUEUE"}),
            ("render_queue_ops", {"operation": "START"}),
            ("game_ready_pipeline", {"operation": "RUN", "source": "HeroMesh"}),
            ("avatar_optimize_ops", {"operation": "APPLY_MASK", "body": "HeroMesh", "garments": ["Cutter"]}),
            ("avatar_optimize_ops", {"operation": "BUILD_ATLAS", "target_objects": ["HeroMesh"]}),
            ("audio_spectrum_ops", {"operation": "UNBIND", "target_object": "HeroMesh"}),
            ("motion_path_ops", {"operation": "SMOOTH_ARC", "target": "HeroMesh"}),
            ("product_viz_ops", {"operation": "CREATE_DIELINE", "template": "FEFCO_0201_RSC"}),
            ("product_viz_ops", {"operation": "EXPLODE", "target_objects": ["HeroMesh"]}),
            ("material_manager_ops", {"operation": "PURGE_SLOTS", "target_objects": ["HeroMesh"]}),
            ("print_prep_ops", {"operation": "THREADED_BOLT", "size": "M6"}),
            ("print_prep_ops", {"operation": "GRIDFINITY_BIN", "units": [2, 1, 3]}),
            ("dcc_parity_tools", {"operation": "CUTTER_ADD", "target_object": "HeroMesh", "cutter": "Cutter"}),
            ("dcc_parity_tools", {"operation": "MOVE_BY_BASEPOINT", "target_object": "HeroMesh", "source_point": [0, 0, 0], "target_point": [1, 0, 0]}),
        ]
        for kind, params in ops_to_check:
            ctx = SimpleNamespace(track_id=lambda _b: None, extras={}, scene=scene, objects=scene.objects, aliases={})
            rec = v4r.v400_apply_scene_or_create_kernel(ctx, {"kind": kind, "target": None, "parameters": params})
            self.assertTrue(rec["ok"], f"{kind} {params['operation']} failed PREVIEW: {rec}")
            self.assertEqual(rec["status"], "QUEUED")
            self.assertIsNone(rec["measured"])
            self.assertFalse(rec["scene_changed"])
            self.assertEqual(len(ctx.extras["v400_live_ops"]), 1)

        # Path escape in PREVIEW must fail closed!
        ctx_bad = SimpleNamespace(track_id=lambda _b: None, extras={}, scene=scene, objects=scene.objects, aliases={})
        with self.assertRaises(RefusalError):
            v4r.v400_apply_scene_or_create_kernel(ctx_bad, {
                "kind": "audio_spectrum_ops", "target": None,
                "parameters": {"operation": "BIND_FIELD", "audio_path": "/etc/passwd", "target_object": "HeroMesh"},
            })


def _count_non_manifold_edges(faces):
    from collections import Counter
    ec = Counter()
    for f in faces:
        n = len(f)
        for i in range(n):
            a, b = f[i], f[(i + 1) % n]
            ec[(a, b) if a < b else (b, a)] += 1
    return sum(1 for cnt in ec.values() if cnt != 2)


class TestWave2AuditRegressions(unittest.TestCase):
    """Comprehensive regression tests for all Neon XHigh & Opus 5.6 High audit findings."""

    def test_read_only_program_executes_v400_ops_with_zero_disk_writes(self):
        with tempfile.TemporaryDirectory() as td:
            ro_qdir = Path(td) / "should_not_be_created"
            class _CamData(SimpleNamespace):
                def __contains__(self, _k):
                    return False

                def get(self, _k, default=None):
                    return default

            cam_mw = SimpleNamespace(translation=(0.0, -5.0, 2.0), to_euler=lambda: (1.2, 0.0, 0.0))
            cam_obj = SimpleNamespace(
                name="HeroCam", type="CAMERA", parent=None, location=(0.0, -5.0, 2.0), rotation_euler=(1.2, 0.0, 0.0),
                matrix_world=cam_mw, data=_CamData(
                    lens=50.0, sensor_width=36.0, sensor_height=24.0, sensor_fit="AUTO", shift_x=0.0, shift_y=0.0,
                    dof=SimpleNamespace(use_dof=False, aperture_fstop=2.8, focus_distance=5.0, aperture_blades=0, aperture_ratio=1.0),
                ),
            )
            scene = SimpleNamespace(
                objects={"HeroCam": cam_obj},
                camera=cam_obj,
                render=SimpleNamespace(resolution_x=1920, resolution_y=1080, engine="CYCLES"),
                view_settings=SimpleNamespace(exposure=0.0, use_white_balance=False, white_balance_temperature=6500.0),
            )
            scn_h = "scn:" + "a" * 32 + ":0"
            cam_h = "obj:" + "b" * 32 + ":0"
            window = SimpleNamespace(scene=scene, view_layer=SimpleNamespace(objects=SimpleNamespace(active=cam_obj)))
            fake_sq = SimpleNamespace(resolve_object=lambda _w, h: cam_obj if h == cam_h else None)
            fake_bpy = SimpleNamespace(
                context=SimpleNamespace(scene=scene, view_layer=window.view_layer),
                data=SimpleNamespace(filepath="", objects=scene.objects),
            )
            fake_mu = SimpleNamespace(Vector=lambda v=(0, 0, 0): v, Matrix=SimpleNamespace(Identity=lambda _n: np.eye(4)), bvhtree=SimpleNamespace(BVHTree=object))
            with mock.patch.dict(sys.modules, {"angelo_agent.scene_queries": fake_sq, "bpy": fake_bpy, "bmesh": SimpleNamespace(), "mathutils": fake_mu, "mathutils.bvhtree": fake_mu.bvhtree}):
                out = agent_catalog_readonly.execute_read_only_program(window, {
                    "mode": "COMMIT",
                    "operations": [
                        {"kind": "render_queue_ops", "target": scn_h, "parameters": {"operation": "STATUS", "queue_dir": str(ro_qdir)}},
                        {"kind": "print_prep_ops", "target": scn_h, "parameters": {"operation": "FASTENER_SPEC", "size": "M6", "process": "FDM"}},
                        {"kind": "camera_studio_ops", "target": scn_h, "parameters": {"operation": "INSPECT", "camera_object": cam_h}},
                    ],
                })
            self.assertIsNotNone(out)
            self.assertTrue(out["success"])
            self.assertTrue(out["read_only"])
            self.assertFalse(out["scene_changed"])
            self.assertEqual(len(out["operation_results"]), 3)
            self.assertFalse(ro_qdir.exists(), "Read-only render_queue STATUS must never create queue_dir on disk!")
            self.assertEqual(out["operation_results"][1]["result"]["details"]["flank_angle_deg"], 60.0)
            self.assertTrue(out["operation_results"][2]["result"]["measured"]["has_camera"])
            self.assertEqual(out["operation_results"][2]["result"]["measured"]["camera"], "HeroCam")

    def test_stage_to_commit_resolves_all_wave2_aliases_and_honest_rollback_sentinel(self):
        class _FakeObj:
            def __init__(self, name, otype):
                self.name = name
                self.type = otype

            def select_get(self):
                return False

        cam = _FakeObj("RealCam", "CAMERA")
        hero = _FakeObj("RealHero", "MESH")
        gar = _FakeObj("RealJacket", "MESH")
        cut = _FakeObj("RealCutter", "MESH")
        mapping = {
            "$cam": cam, "$hero": hero, "$gar": gar, "$cut": cut,
            "scn:hero_1": hero, "scn:cam_1": cam,
        }
        ops_and_expected = [
            ({"kind": "camera_studio_ops", "target": None, "parameters": {"operation": "SET_EXPOSURE", "camera_object": "$cam"}}, ("camera_object", "RealCam")),
            ({"kind": "game_ready_pipeline", "target": None, "parameters": {"operation": "RUN", "source": "scn:hero_1"}}, ("source", "RealHero")),
            ({"kind": "avatar_optimize_ops", "target": None, "parameters": {"operation": "APPLY_MASK", "body": "$hero", "garments": ["$gar"]}}, ("garments", ["RealJacket"])),
            ({"kind": "dcc_parity_tools", "target": None, "parameters": {"operation": "CUTTER_ADD", "target_object": "$hero", "cutter": "$cut"}}, ("cutter", "RealCutter")),
            ({"kind": "motion_path_ops", "target": None, "parameters": {"operation": "SMOOTH_ARC", "target": "$hero"}}, ("target", "RealHero")),
            ({"kind": "product_viz_ops", "target": None, "parameters": {"operation": "EXPLODE", "target_objects": ["$hero", "$gar"]}}, ("target_objects", ["RealHero", "RealJacket"])),
            ({"kind": "audio_spectrum_ops", "target": None, "parameters": {"operation": "BAKE_FCURVES", "targets": [{"object_name": "$hero", "mode": "SCALE_Z"}]}}, ("targets", [{"object_name": "RealHero", "mode": "SCALE_Z"}])),
        ]
        for raw_op, (key, expected) in ops_and_expected:
            resolved = v4r.resolve_v400_operation_refs(raw_op, lambda ref: mapping.get(ref))
            self.assertEqual(resolved["parameters"][key], expected, f"Failed resolving {raw_op['kind']}.{key}")

        # Verify v300_ext_commit_hooks.apply_ext appends partial_changes_possible sentinel ONLY for in-place mutating ops (not pure adds)
        fake_scene = SimpleNamespace(objects=[hero, cam], view_layers=[SimpleNamespace(objects=SimpleNamespace(active=hero))])
        stage_inplace = SimpleNamespace(
            extras={"v400_live_ops": [{"operation": {"kind": "camera_studio_ops", "target": None, "parameters": {"operation": "SET_EXPOSURE", "camera_object": "$cam"}}}]},
            originals={},
            context=SimpleNamespace(aliases={"$cam": cam}),
        )
        uj_inplace = []
        with mock.patch.object(v4r, "dispatch_v400_live", return_value={"ok": True, "measured": {}}):
            v300_ext_commit_hooks.apply_ext(stage_inplace, fake_scene, lambda *_a, **_kw: None, undo_journal=uj_inplace)
        self.assertTrue(any(True for fn in uj_inplace if callable(fn)))
        with self.assertRaises(RuntimeError):
            for fn in uj_inplace:
                fn()

        stage_pure_add = SimpleNamespace(
            extras={"v400_live_ops": [{"operation": {"kind": "print_prep_ops", "target": None, "parameters": {"operation": "THREADED_BOLT", "size": "M6"}}}]},
            originals={},
            context=SimpleNamespace(aliases={}),
        )
        uj_pure_add = []
        with mock.patch.object(v4r, "dispatch_v400_live", return_value={"ok": True, "measured": {}}):
            v300_ext_commit_hooks.apply_ext(stage_pure_add, fake_scene, lambda *_a, **_kw: None, undo_journal=uj_pure_add)
        for fn in uj_pure_add:
            fn()  # Purely additive op rollback never raises partial-changes sentinel!

    def test_image_io_exr_large_header_tga_and_audio_stream_limit_dos(self):
        with tempfile.TemporaryDirectory() as td:
            # EXR missing dataWindow within 64 KB MUST raise ValueError (never silently return (0,0,"EXR")!)
            bad_exr = Path(td) / "missing_dw.exr"
            bad_exr.write_bytes(b"\x76\x2f\x31\x01\x02\x00\x00\x00" + b"X" * 5000)
            with self.assertRaises(ValueError):
                probe_image_header(bad_exr)

            # EXR with >4 KB metadata BEFORE an oversized 50000x50000 dataWindow MUST raise ValueError!
            big_exr = Path(td) / "oversize_dw.exr"
            dw = b"dataWindow\x00box2i\x00" + struct.pack("<iiiii", 16, 0, 0, 49999, 49999)
            big_exr.write_bytes(b"\x76\x2f\x31\x01\x02\x00\x00\x00" + b"\x00" * 5000 + dw)
            with self.assertRaises(ValueError):
                probe_image_header(big_exr)

            # Valid 18-byte TGA header parses accurately
            tga = Path(td) / "valid.tga"
            hdr = bytearray(18)
            hdr[2] = 2  # uncompressed true-color
            struct.pack_into("<HH", hdr, 12, 320, 240)
            hdr[16] = 24
            tga.write_bytes(bytes(hdr) + b"\x00" * 16)
            self.assertEqual(probe_image_header(tga), (320, 240, "TGA"))

            # Audio stream-limit DoS guard: when aud.Sound.length <= 0, .limit(0, MAX_AUDIO_DURATION_S+1) MUST run BEFORE .data()
            fake_ogg = Path(td) / "stream.ogg"
            fake_ogg.write_bytes(b"OggS" + b"\x00" * 64)
            calls = []

            class _FakeAudSound:
                length = 0  # Streaming/unknown length!
                specs = (22050, 1)

                def rechannel(self, _ch):
                    calls.append("rechannel")
                    return self

                def limit(self, a, b):
                    calls.append(("limit", a, b))
                    return self

                def data(self):
                    calls.append("data")
                    return np.zeros((22050, 1), dtype=np.float32)

            fake_aud = SimpleNamespace(Sound=lambda _p: _FakeAudSound())
            with mock.patch.dict(sys.modules, {"aud": fake_aud}):
                sr_o, mono_o, bk_o = decode_audio_mono(fake_ogg)
            self.assertEqual((sr_o, bk_o, len(mono_o)), (22050, "AUD_OGG", 22050))
            lim_idx = next(i for i, c in enumerate(calls) if isinstance(c, tuple) and c[0] == "limit")
            data_idx = calls.index("data")
            self.assertLess(lim_idx, data_idx, "aud.Sound.limit() MUST be called before .data()!")
            self.assertAlmostEqual(calls[lim_idx][2], MAX_AUDIO_DURATION_S + 1.0, places=2)

    def test_maker_kit_physical_clearance_manifold_threads_and_gridfinity(self):
        # 1. ISO M6 bolt & nut physical clearance + outward nut lead-in flare + 0 non-manifold edges
        clr = 0.25
        vb, fb, ib = build_threaded_bolt_mesh_data("M6", length_mm=16.0, clearance_mm=clr, mm_to_bu=1.0)
        vn, fn, inut = build_threaded_nut_mesh_data("M6", clearance_mm=clr, mm_to_bu=1.0)
        self.assertEqual(_count_non_manifold_edges(fb), 0)
        self.assertEqual(_count_non_manifold_edges(fn), 0)
        self.assertAlmostEqual(inut["flank_angle_deg"], 60.0, places=3)
        self.assertAlmostEqual(inut["per_part_radial_offset_mm"], clr * 0.25, places=4)
        # Check nut inner bore at z=0 and z=nut_h flares OUTWARD to r_in_maj (NOT inward to r_in_min!)
        vn_arr = np.asarray(vn, dtype=np.float64)
        nut_h = inut["nut_height_mm"]
        r_in_maj = 0.5 * 6.0 + 0.25 * clr
        for z_end in (0.0, nut_h):
            end_mask = np.abs(vn_arr[:, 2] - z_end) < 1e-3
            end_r = np.hypot(vn_arr[end_mask, 0], vn_arr[end_mask, 1])
            inner_r = float(np.min(end_r))
            self.assertAlmostEqual(inner_r, r_in_maj, delta=0.05, msg=f"Nut bore at z={z_end} must flare outward to {r_in_maj}!")
        # Bolt thread shaft max radius must clear nut thread bore min radius by exact diametral clearance!
        vb_arr = np.asarray(vb, dtype=np.float64)
        bolt_mid = vb_arr[(vb_arr[:, 2] > 4.0) & (vb_arr[:, 2] < 12.0)]
        bolt_max_r = float(np.max(np.hypot(bolt_mid[:, 0], bolt_mid[:, 1])))
        self.assertAlmostEqual(r_in_maj - bolt_max_r, 0.5 * clr, delta=0.03)

        # 2. Insert pocket refuses unvalidated M10-M20 without explicit bore_mm/depth_mm; chamfer=0 is manifold
        with self.assertRaises(ValueError):
            build_insert_pocket_mesh_data("M10")
        vi0, fi0, _ = build_insert_pocket_mesh_data("M3", chamfer_mm=0.0)
        self.assertEqual(_count_non_manifold_edges(fi0), 0)

        # 3. Cantilever snap-fit short beam (L=8, y=4) stays manifold & non-self-intersecting
        vs, fs, _ = build_cantilever_snap_fit_mesh_data(length_mm=8.0, deflection_mm=4.0, thickness_mm=2.0)
        self.assertEqual(_count_non_manifold_edges(fs), 0)

        # 4. Gridfinity 1x1x3 and 2x1x3 bins vs 2x2 baseplate: 0 non-manifold edges, real holes, positive physical clearance!
        vg1, fg1, ig1 = build_gridfinity_bin_mesh_data(1, 1, 3, magnet_holes=True, mm_to_bu=1.0)
        vg1_solid, fg1_solid, _ = build_gridfinity_bin_mesh_data(1, 1, 3, magnet_holes=False, mm_to_bu=1.0)
        vg2, fg2, ig2 = build_gridfinity_bin_mesh_data(2, 1, 3, magnet_holes=True, mm_to_bu=1.0)
        vp2, fp2, ip2 = build_gridfinity_baseplate_mesh_data(2, 2, with_screw_holes=True, mm_to_bu=1.0)
        vp2_plain, fp2_plain, _ = build_gridfinity_baseplate_mesh_data(2, 2, with_screw_holes=False, mm_to_bu=1.0)
        for nm, f_list in (("bin_1x1_mag", fg1), ("bin_2x1_mag", fg2), ("bp_2x2_screw", fp2), ("bp_2x2_plain", fp2_plain)):
            self.assertEqual(_count_non_manifold_edges(f_list), 0, f"{nm} must have 0 non-manifold edges!")
        self.assertGreater(len(fg1), len(fg1_solid), "magnet_holes=True must carve real pocket geometry!")
        self.assertGreater(len(fp2), len(fp2_plain), "with_screw_holes=True must carve real M3 screw holes!")
        # Verify physical radial clearance >= 0.20 mm at every socket Z height (0.0, 0.8, 2.6) and rim (4.65 -> 20.65 vs 20.90)
        b1 = np.asarray(vg1, dtype=np.float64)
        p2 = np.asarray(vp2_plain, dtype=np.float64)
        p2_c0 = p2 - np.array([-21.0, -21.0, 0.0])
        cell_mask = (np.abs(p2_c0[:, 0]) < 21.05) & (np.abs(p2_c0[:, 1]) < 21.05)
        p2_cell = p2_c0[cell_mask]
        for z_lvl in (0.0, 0.8, 2.6):
            b_slice = b1[np.abs(b1[:, 2] - z_lvl) < 0.15]
            p_slice = p2_cell[np.abs(p2_cell[:, 2] - z_lvl) < 0.15]
            self.assertGreater(len(b_slice), 4)
            self.assertGreater(len(p_slice), 4)
            bin_half_x = float(np.max(np.abs(b_slice[:, 0])))
            p_xwall = p_slice[(np.abs(p_slice[:, 1]) < 15.0) & (np.abs(p_slice[:, 0]) > 15.0) & (np.abs(p_slice[:, 0]) < 20.99)]
            socket_half_x = float(np.min(np.abs(p_xwall[:, 0])))
            self.assertGreaterEqual(socket_half_x - bin_half_x, 0.20, f"Gridfinity wall clearance violation at z={z_lvl}: bin={bin_half_x}, bp={socket_half_x}")
            b_diag = b_slice[(np.abs(b_slice[:, 0]) > 10.0) & (np.abs(np.abs(b_slice[:, 0]) - np.abs(b_slice[:, 1])) < 0.05)]
            p_diag = p_slice[(np.abs(p_slice[:, 0]) > 10.0) & (np.abs(np.abs(p_slice[:, 0]) - np.abs(p_slice[:, 1])) < 0.05) & (np.hypot(p_slice[:, 0], p_slice[:, 1]) < 28.0)]
            bin_r_corner = float(np.max(np.hypot(b_diag[:, 0], b_diag[:, 1])))
            bp_r_corner = float(np.min(np.hypot(p_diag[:, 0], p_diag[:, 1])))
            self.assertGreaterEqual(bp_r_corner - bin_r_corner, 0.20, f"Gridfinity 45-deg corner clearance violation at z={z_lvl}: bin={bin_r_corner}, bp={bp_r_corner}")
        # At baseplate top rim z=4.65 mm (20.90 mm opening), bin foot top at z=4.75 mm (20.65 mm) clears by +0.25 mm!
        p_rim = p2_cell[(np.abs(p2_cell[:, 2] - 4.65) < 0.05) & (np.abs(p2_cell[:, 1]) < 15.0) & (np.abs(p2_cell[:, 0]) > 15.0) & (np.abs(p2_cell[:, 0]) < 20.99)]
        b_foot_top = b1[(np.abs(b1[:, 2] - 4.75) < 0.05) & (np.abs(b1[:, 1]) < 15.0) & (np.abs(b1[:, 0]) < 20.70)]
        self.assertGreaterEqual(float(np.min(np.abs(p_rim[:, 0]))) - float(np.max(np.abs(b_foot_top[:, 0]))), 0.20)

    def test_packaging_dielines_motion_paths_cage_and_material_signature_sensitivity(self):
        # 1. TUCK_END_CARTON has single top/bottom lids + tuck tongues (zero coplanar colliding major flaps)
        tuck = build_box_dieline_panels("TUCK_END_CARTON", [90, 65, 150], 0.6)
        tuck_ids = {p["id"] for p in tuck}
        self.assertIn("Top_Tuck_Tongue", tuck_ids)
        self.assertIn("Bot_Tuck_Tongue", tuck_ids)
        self.assertEqual(len([p for p in tuck if "Lid" in p["id"]]), 2)

        # Bottle lathe seam-free per-loop UVs close cleanly to u=1.0 without backward wrap
        _vb, _fb, b_info = build_bottle_lathe_mesh_data([72, 72, 215], radial_segs=24)
        for fi in b_info["label_face_indices"]:
            us = [uv[0] for uv in b_info["face_uvs"][fi]]
            self.assertLess(max(us) - min(us), 0.1, "Bottle label face wrapped backward across UV seam!")
        self.assertAlmostEqual(max(uv[0] for fi in b_info["label_face_indices"] for uv in b_info["face_uvs"][fi]), 1.0, places=5)

        # HIERARCHICAL explode respects real tree depth
        ex_h = compute_exploded_offsets([[1, 0, 0], [1, 0, 0]], mode="HIERARCHICAL", distance_m=0.5, factor=1.0, depths=[0, 2])
        self.assertGreater(float(np.linalg.norm(ex_h[1])), float(np.linalg.norm(ex_h[0])) * 2.0)

        # 2. Motion paths: inverse easing direction + subframe non-inverting handles + ascending REVERSE speeds + speed cap
        rt_in = retime_frame_numbers([0, 50, 100], curve="EASE_IN")
        rt_out = retime_frame_numbers([0, 50, 100], curve="EASE_OUT")
        # EASE_IN = slow start (takes >50% of time to travel first 50% distance -> mid frame > 50!)
        self.assertGreater(rt_in[1], 65.0)
        # EASE_OUT = fast start (reaches 50% distance before frame 50 -> mid frame < 35!)
        self.assertLess(rt_out[1], 35.0)
        tl, tr = normalize_3d_handle_times(10.0, 9.6, 10.4)
        self.assertTrue(9.6 < tl < 10.0 < tr < 10.4)
        m_rev = compute_arc_metrics([[0, 0, 0], [1, 0, 0], [2, 0, 0]], [20.0, 10.0, 1.0])
        self.assertLess(m_rev["max_speed"], 1.0)
        m_cap = compute_arc_metrics(np.column_stack([np.linspace(0, 10, 300), np.zeros(300), np.zeros(300)]), np.arange(300), max_speeds_returned=64)
        self.assertEqual(len(m_cap["speeds"]), 64)
        # Dense Bezier even-arc sampling preserves curved arch instead of collapsing to linear chord
        ts = np.linspace(0.0, 1.0, 101)
        arch = np.column_stack([ts * 2.0, np.sin(ts * math.pi), np.zeros_like(ts)])
        ev_arch = even_arc_length_sample_dense(arch, ts * 20.0, [0.0, 10.0, 20.0])
        self.assertGreater(float(ev_arch[1, 1]), 0.95)

        # 3. Safe cage MUST re-clamp <= 0.45 * self_hit AFTER smoothing and survive degenerate zero-area triangles
        v = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 0]], dtype=np.float64)
        n = np.tile([[0, 0, 1]], (4, 1)).astype(np.float64)
        f = np.array([[0, 1, 2], [0, 3, 1]], dtype=np.int32)  # Face 1 is degenerate zero-area!
        cg, cm = compute_safe_cage_vertices(v, n, f, desired_dists=[0.5, 0.5, 0.5, 0.5], self_hit_dists=[0.1, 10.0, 10.0, 0.1])
        self.assertLessEqual(float(cg[0, 2]), 0.0451, "Post-smoothing safe cage violated 0.45 * self_hit!")
        self.assertEqual(cm["flipped_tris_remaining"], 0)

        # 4. Material signature sensitivity across every semantic property & GP skip
        class _FakeMat(SimpleNamespace):
            def __init__(self, custom_map=None, **kw):
                super().__init__(**kw)
                self._custom = dict(custom_map or {})

            def keys(self):
                return list(self._custom.keys())

            def __getitem__(self, k):
                return self._custom[k]

        def _mk_mat(name, *, mute=False, uv_map="UVMap", out_rgb=(0.5, 0.5, 0.5, 1.0), from_id="Result_Color", custom=None, gp=False):
            rgb_n = SimpleNamespace(bl_idname="ShaderNodeRGB", type="RGB", mute=mute, inputs=[], outputs=[SimpleNamespace(identifier="Color", name="Color", default_value=out_rgb)])
            uv_n = SimpleNamespace(bl_idname="ShaderNodeUVMap", type="UVMAP", mute=False, uv_map=uv_map, inputs=[], outputs=[SimpleNamespace(identifier="UV", name="UV")])
            lk1 = SimpleNamespace(from_node=rgb_n, from_socket=SimpleNamespace(identifier=from_id, name="Result"))
            lk2 = SimpleNamespace(from_node=uv_n, from_socket=SimpleNamespace(identifier="UV", name="UV"))
            bsdf = SimpleNamespace(bl_idname="ShaderNodeBsdfPrincipled", type="BSDF_PRINCIPLED", mute=False, inputs=[
                SimpleNamespace(identifier="Base Color", name="Base Color", is_linked=True, links=[lk1]),
                SimpleNamespace(identifier="Vector", name="Vector", is_linked=True, links=[lk2]),
            ], outputs=[])
            out_n = SimpleNamespace(bl_idname="ShaderNodeOutputMaterial", type="OUTPUT_MATERIAL", target="ALL", is_active_output=True, inputs=[
                SimpleNamespace(identifier="Surface", name="Surface", is_linked=True, links=[SimpleNamespace(from_node=bsdf, from_socket=SimpleNamespace(identifier="BSDF", name="BSDF"))])
            ], outputs=[])
            nt = SimpleNamespace(nodes=[rgb_n, uv_n, bsdf, out_n], animation_data=None)
            return _FakeMat(
                custom_map=custom,
                name=name, users=1, library=None, override_library=None, animation_data=None,
                is_grease_pencil=gp, asset_data=None, use_nodes=True, surface_render_method="DITHERED",
                displacement_method="BUMP", use_backface_culling=False, use_transparent_shadow=True,
                pass_index=0, diffuse_color=(0.8, 0.8, 0.8, 1.0), node_tree=nt,
            )

        base_sig, _ = compute_material_signature(_mk_mat("Base"))
        self.assertIsNotNone(base_sig)
        self.assertNotEqual(base_sig, compute_material_signature(_mk_mat("M_mute", mute=True))[0])
        self.assertNotEqual(base_sig, compute_material_signature(_mk_mat("M_uv", uv_map="UVMap_2"))[0])
        self.assertNotEqual(base_sig, compute_material_signature(_mk_mat("M_rgb", out_rgb=(0.9, 0.1, 0.1, 1.0)))[0])
        self.assertNotEqual(base_sig, compute_material_signature(_mk_mat("M_sock", from_id="Result_Float"))[0])
        self.assertNotEqual(base_sig, compute_material_signature(_mk_mat("M_prop", custom={"tag": "hero"}))[0])
        gp_sig, gp_reason = compute_material_signature(_mk_mat("GP", gp=True))
        self.assertIsNone(gp_sig)
        self.assertEqual(gp_reason, "grease_pencil_material")

    def test_wave2_discoverability_docs_toolset_and_card_target_tabs(self):
        wave2_kinds = (
            "camera_studio_ops", "render_queue_ops", "game_ready_pipeline",
            "avatar_optimize_ops", "audio_spectrum_ops", "motion_path_ops",
            "product_viz_ops", "material_manager_ops",
        )
        all_guide_text = "\n".join(f"{g.what} {g.agent}" for g in feature_guide.GUIDES)
        chooser_text = "\n".join(action_signature_card.TASK_VERB_CHOOSER)
        docs_rst = (ROOT / "doc/angelo/v400_studios.rst").read_text(encoding="utf-8")
        self.assertGreaterEqual(routing.TOOLSET_VERSION, 73)
        for kind in wave2_kinds:
            self.assertIn(kind, all_guide_text, f"{kind} missing from feature_guide.GUIDES")
            self.assertIn(kind, docs_rst, f"{kind} missing from doc/angelo/v400_studios.rst")
            self.assertIn(kind, chooser_text, f"{kind} missing from TASK_VERB_CHOOSER")
            dom = action_signature_card.classify_domain(kind)
            self.assertNotEqual(dom, "Scene, Pipeline & Utility", f"{kind} misclassified into generic domain!")

        # v400_read_only_target wired into action_catalog.written_references
        self.assertEqual(
            set(action_catalog.written_references({"kind": "print_prep_ops", "target": "scn:cube", "parameters": {"operation": "FASTENER_SPEC"}})),
            set(),
        )
        # V400_MIGRATOR_ENTRIES covers Wave 2 tools
        mig_terms = " ".join(
            str(e.get("concept", "")) + " " + " ".join(e.get("keywords", ())) + " " + str(e.get("angelo_path", ""))
            for e in ui_proj.V400_MIGRATOR_ENTRIES
        ).lower()
        for term in ("fspy", "gridfinity", "vrchat", "boxcutter"):
            self.assertIn(term, mig_terms)

        # All 9 host cards support select_target_tab()
        from angelo_agent import (
            animator_pack_card, arch_cad_card, char_studio_card, game_dev_card,
            light_mixer_card, mograph_fields_card, pbr_paint_card, pro_scene_card, takes_card,
        )
        for mod, cls_name, tab_in, attr, expected in (
            (light_mixer_card, "LightMixerCard", "camera", "active_tab", "CAMERA"),
            (takes_card, "TakesCard", "queue", "active_tab", "QUEUE"),
            (pbr_paint_card, "PbrPaintCard", "materials", "active_tab", "MATERIALS"),
            (game_dev_card, "GameDevCard", "cleanup", "tab", "VAT_CLEANUP"),
            (arch_cad_card, "ArchCadCard", "product", "tab", "PRODUCT"),
            (arch_cad_card, "ArchCadCard", "print_prep", "tab", "PRINT_PREP"),
            (pro_scene_card, "ProSceneCard", "parity", "parity_open", True),
            (char_studio_card, "CharStudioCard", "avatar", "avatar_open", True),
            (mograph_fields_card, "MoGraphFieldsCard", "sound", "audio_open", True),
            (animator_pack_card, "AnimatorPackCard", "trails", "trail_open", True),
        ):
            cls = getattr(mod, cls_name)
            self.assertTrue(hasattr(cls, "select_target_tab"), f"{cls_name} missing select_target_tab")
            fake_self = SimpleNamespace(
                tab="", active_tab="", parity_open=False, avatar_open=False, head_open=False,
                audio_open=False, trail_open=False, trail_tab="", pose_lib_open=False,
                open_choice=None, confirm_delete=None, _version=0,
            )
            cls.select_target_tab(fake_self, tab_in)
            self.assertEqual(getattr(fake_self, attr), expected, f"{cls_name}.select_target_tab({tab_in!r})")


if __name__ == "__main__":
    unittest.main()
